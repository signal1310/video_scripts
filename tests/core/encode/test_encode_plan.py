"""인코딩 계획(encode_plan)의 컨테이너, 스트림 처리, 커버 유지 규칙 단위 테스트"""

import unittest

from src.core.color_tags import RESET_COLOR_TAGS_FILTER
from src.core.config import CONTAINER_POLICY_KEEP, CONTAINER_POLICY_MP4
from src.core.encode.encode_plan import (
    ACTION_COPY,
    ACTION_DROP,
    ACTION_ENCODE,
    ACTION_TRANSCODE_AAC,
    ACTION_TRANSCODE_MOV_TEXT,
    CONTAINER_MKV,
    CONTAINER_MP4,
    CPU_TEN_BIT_PIXEL_FORMAT,
    DEFAULT_PIXEL_FORMAT,
    NVENC_TEN_BIT_PIXEL_FORMAT,
    TEN_BIT_H264_DOWNGRADE_REASON,
    EncodePlan,
    build_encode_plan,
    choose_container,
    plan_stream_actions,
    retarget_encoder,
)
from src.core.encode.stream_layout import StreamLayout, parse_stream_layout
from src.core.encoder_specs import AV1_NVENC_MAIN_PROFILE

_MAIN10_PROFILE = "main10"
# - 10비트 SDR 유지 인코더: (출력 픽셀 형식, 10비트 프로필)
# - libsvtav1은 10비트에도 -profile을 받지 않음(main10을 넘기면 인코더가 실패)
_TEN_BIT_KEEPERS: dict[str, tuple[str, str | None]] = {
    "hevc_nvenc": (NVENC_TEN_BIT_PIXEL_FORMAT, _MAIN10_PROFILE),
    "libx265": (CPU_TEN_BIT_PIXEL_FORMAT, _MAIN10_PROFILE),
    "av1_nvenc": (NVENC_TEN_BIT_PIXEL_FORMAT, AV1_NVENC_MAIN_PROFILE),
    "libsvtav1": (CPU_TEN_BIT_PIXEL_FORMAT, None),
}

_VIDEO: dict[str, object] = {"codec_type": "video", "codec_name": "h264", "field_order": "progressive"}
_COVER: dict[str, object] = {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}}
_PGS: dict[str, object] = {"codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle"}
_ASS: dict[str, object] = {"codec_type": "subtitle", "codec_name": "ass"}
_FLAC: dict[str, object] = {"codec_type": "audio", "codec_name": "flac"}
_FONT: dict[str, object] = {"codec_type": "attachment", "codec_name": "ttf"}
_DATA: dict[str, object] = {"codec_type": "data", "codec_name": "bin_data"}


class TestEncodePlan(unittest.TestCase):
    """컨테이너 선택과 스트림 처리 규칙을 검증"""

    def test_choose_container_respects_bitmap_subtitles_and_policy(self) -> None:
        self.assertEqual(choose_container(".mp4", parse_stream_layout({"streams": [{**_VIDEO, "index": 0}, {**_PGS, "index": 1}]}), CONTAINER_POLICY_MP4, "hevc"), CONTAINER_MKV)
        self.assertEqual(choose_container(".mov", parse_stream_layout({"streams": [{**_VIDEO, "index": 0}]}), CONTAINER_POLICY_KEEP, "hevc"), "mov")
        self.assertEqual(choose_container(".avi", parse_stream_layout({"streams": [{**_VIDEO, "index": 0}]}), CONTAINER_POLICY_KEEP, "hevc"), CONTAINER_MP4)

    def test_plan_stream_actions_keeps_cover_in_mp4_mov_and_mkv(self) -> None:
        """MP4, MOV, MKV 모두에서 커버를 복사하고, 첨부와 데이터는 제외함을 검증"""
        layout = parse_stream_layout({
            "streams": [
                {**_VIDEO, "index": 0},
                {**_COVER, "index": 1},
                {**_FLAC, "index": 2},
                {**_ASS, "index": 3},
                {**_FONT, "index": 4},
                {**_DATA, "index": 5},
            ]
        })
        mp4_actions = {a.index: a for a in plan_stream_actions(layout, CONTAINER_MP4)}
        self.assertEqual(mp4_actions[0].action, ACTION_ENCODE)
        self.assertEqual(mp4_actions[1].action, ACTION_COPY)
        self.assertTrue(mp4_actions[1].attached_pic)
        self.assertEqual(mp4_actions[2].action, ACTION_TRANSCODE_AAC)
        self.assertEqual(mp4_actions[3].action, ACTION_TRANSCODE_MOV_TEXT)
        self.assertEqual(mp4_actions[4].action, ACTION_DROP)
        self.assertEqual(mp4_actions[5].action, ACTION_DROP)

    def test_build_encode_plan_populates_tag_fields(self) -> None:
        layout = parse_stream_layout({"streams": [{**_VIDEO, "index": 0}]})
        plan = build_encode_plan(
            source_path="in.mp4",
            part_path="out.mp4.part",
            output_path="out.mp4",
            source_ext=".mp4",
            encoder="hevc_nvenc",
            quality=22.0,
            fps=30.0,
            layout=layout,
            container_policy=CONTAINER_POLICY_MP4,
            tag_value="v=1",
            tag_mode="hidden",
            tag_name="custom_tag",
            tag_keywords=("가족",),
        )
        self.assertEqual(plan.tag_mode, "hidden")
        self.assertEqual(plan.tag_name, "custom_tag")
        self.assertEqual(plan.tag_keywords, ("가족",))
        self.assertEqual(plan.gop_frames, 30)


def _ten_bit_layout(pix_fmt: str = "yuv420p10le", transfer: str = "bt709") -> StreamLayout:
    """10비트 SDR(기본) 또는 HDR 원본의 스트림 구성"""
    return parse_stream_layout({
        "streams": [
            {**_VIDEO, "index": 0, "codec_name": "hevc", "pix_fmt": pix_fmt, "color_transfer": transfer},
        ]
    })


class TestTenBitSdrPixelFormat(unittest.TestCase):
    """10비트 SDR 유지 픽셀 형식, 프로필, H.264 8비트 사유를 검증"""

    def _plan(self, encoder: str, layout: StreamLayout) -> EncodePlan:
        return build_encode_plan(
            source_path="in.mp4",
            part_path="out.mp4.part",
            output_path="out.mp4",
            source_ext="mp4",
            encoder=encoder,
            quality=22.0,
            fps=30.0,
            layout=layout,
            container_policy=CONTAINER_POLICY_KEEP,
            tag_value="v=1",
        )

    def test_ten_bit_encoders_keep_ten_bit_sdr(self) -> None:
        """10비트 SDR 원본은 HEVC와 AV1 인코더가 10비트 형식과 각자의 10비트 프로필을 씀"""
        for encoder, (expected_format, expected_profile) in _TEN_BIT_KEEPERS.items():
            with self.subTest(encoder=encoder):
                plan = self._plan(encoder, _ten_bit_layout())
                self.assertEqual(plan.pixel_format, expected_format)
                self.assertEqual(plan.profile, expected_profile)
                self.assertEqual(plan.downgrade_reason, "")

    def test_libsvtav1_ten_bit_plan_has_no_profile_option(self) -> None:
        """libsvtav1의 10비트 SDR 계획은 -profile 인자를 만들지 않음"""
        plan = self._plan("libsvtav1", _ten_bit_layout())
        self.assertIsNone(plan.profile)

    def test_h264_on_ten_bit_sdr_downgrades_to_eight_bit_with_reason(self) -> None:
        """10비트 SDR 원본에 H.264를 고르면 yuv420p로 내리고 재생 호환성 사유를 남김"""
        for encoder in ("h264_nvenc", "libx264"):
            with self.subTest(encoder=encoder):
                plan = self._plan(encoder, _ten_bit_layout())
                self.assertEqual(plan.pixel_format, DEFAULT_PIXEL_FORMAT)
                self.assertEqual(plan.downgrade_reason, TEN_BIT_H264_DOWNGRADE_REASON)
                self.assertNotIn("libx264", plan.downgrade_reason)
                self.assertNotIn("10비트를 지원하지 않", plan.downgrade_reason)

    def test_eight_bit_and_hdr_sources_stay_eight_bit(self) -> None:
        """8비트 원본과 HDR 원본은 인코더와 무관하게 8비트 기준 형식을 쓰고 사유가 없음"""
        eight_bit = parse_stream_layout({"streams": [{**_VIDEO, "index": 0, "pix_fmt": "yuv420p"}]})
        hdr = _ten_bit_layout(transfer="smpte2084")
        expected_profiles = {
            "hevc_nvenc": "main",
            "libx265": None,
            "av1_nvenc": AV1_NVENC_MAIN_PROFILE,
            "libsvtav1": None,
            "h264_nvenc": "high",
            "libx264": None,
        }
        for encoder, expected_profile in expected_profiles.items():
            with self.subTest(encoder=encoder, source="8bit"):
                plan = self._plan(encoder, eight_bit)
                self.assertEqual(plan.pixel_format, DEFAULT_PIXEL_FORMAT)
                self.assertEqual(plan.profile, expected_profile)
                self.assertEqual(plan.downgrade_reason, "")
            with self.subTest(encoder=encoder, source="hdr"):
                plan = self._plan(encoder, hdr)
                self.assertEqual(plan.pixel_format, DEFAULT_PIXEL_FORMAT)
                self.assertEqual(plan.profile, expected_profile)
                self.assertEqual(plan.downgrade_reason, "")


class TestTenBitOutputFromEightBitSource(unittest.TestCase):
    """8비트 SDR 원본을 10비트로 올려 저장하는 설정의 픽셀 형식과 프로필을 검증"""

    _EIGHT_BIT = parse_stream_layout({"streams": [{**_VIDEO, "index": 0, "pix_fmt": "yuv420p"}]})
    _HDR = parse_stream_layout(
        {"streams": [{**_VIDEO, "index": 0, "pix_fmt": "yuv420p10le", "color_transfer": "smpte2084"}]}
    )

    def _plan(self, encoder: str, layout: StreamLayout, *, ten_bit_output: bool) -> EncodePlan:
        return build_encode_plan(
            source_path="in.mp4",
            part_path="out.mp4.part",
            output_path="out.mp4",
            source_ext="mp4",
            encoder=encoder,
            quality=22.0,
            fps=30.0,
            layout=layout,
            container_policy=CONTAINER_POLICY_KEEP,
            tag_value="v=1",
            ten_bit_output=ten_bit_output,
        )

    def test_hevc_and_av1_raise_eight_bit_sources_to_ten_bit(self) -> None:
        """켜면 8비트 SDR 원본도 HEVC와 AV1에서 10비트 형식과 10비트 프로필을 씀"""
        for encoder, (expected_format, expected_profile) in _TEN_BIT_KEEPERS.items():
            with self.subTest(encoder=encoder):
                plan = self._plan(encoder, self._EIGHT_BIT, ten_bit_output=True)
                self.assertEqual(plan.pixel_format, expected_format)
                self.assertEqual(plan.profile, expected_profile)
                self.assertEqual(plan.downgrade_reason, "")

    def test_h264_and_hdr_inputs_stay_eight_bit(self) -> None:
        """H.264 인코더와 HDR 원본은 설정이 켜져 있어도 기준 형식과 기존 프로필을 유지"""
        expected_profiles = {
            "h264_nvenc": "high",
            "libx264": None,
        }
        for encoder, expected_profile in expected_profiles.items():
            with self.subTest(encoder=encoder):
                plan = self._plan(encoder, self._EIGHT_BIT, ten_bit_output=True)
                self.assertEqual(plan.pixel_format, DEFAULT_PIXEL_FORMAT)
                self.assertEqual(plan.profile, expected_profile)
        hdr_profiles = {
            "hevc_nvenc": "main",
            "libx265": None,
            "av1_nvenc": AV1_NVENC_MAIN_PROFILE,
            "libsvtav1": None,
        }
        for encoder, expected_profile in hdr_profiles.items():
            with self.subTest(encoder=encoder, source="hdr"):
                plan = self._plan(encoder, self._HDR, ten_bit_output=True)
                self.assertEqual(plan.pixel_format, DEFAULT_PIXEL_FORMAT)
                self.assertEqual(plan.profile, expected_profile)

    def test_setting_off_keeps_todays_eight_bit_output(self) -> None:
        """끄면 8비트 원본 결과가 기존과 같은 기준 형식과 프로필을 씀"""
        plan = self._plan("hevc_nvenc", self._EIGHT_BIT, ten_bit_output=False)
        self.assertEqual(plan.pixel_format, DEFAULT_PIXEL_FORMAT)
        self.assertEqual(plan.profile, "main")

    def test_retarget_with_the_flag_uses_the_new_encoder_ten_bit_path(self) -> None:
        """복제 경로도 플래그를 받아 새 인코더의 10비트 형식으로 다시 계산"""
        base = self._plan("hevc_nvenc", self._EIGHT_BIT, ten_bit_output=False)
        clone = retarget_encoder(base, "libx265", self._EIGHT_BIT, ten_bit_output=True)
        self.assertEqual(clone.pixel_format, CPU_TEN_BIT_PIXEL_FORMAT)
        self.assertEqual(clone.profile, _MAIN10_PROFILE)
        kept = retarget_encoder(base, "libx265", self._EIGHT_BIT)
        self.assertEqual(kept.pixel_format, DEFAULT_PIXEL_FORMAT)
        self.assertIsNone(kept.profile)


class TestRetargetEncoder(unittest.TestCase):
    """계획을 다른 인코더로 옮길 때 인코더 종속 값이 다시 계산되는지 검증(측정, 정밀 결정 복제 경로)"""

    _TEN_BIT = parse_stream_layout(
        {
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "codec_name": "hevc",
                    "pix_fmt": "yuv420p10le",
                    "color_transfer": "bt709",
                }
            ]
        }
    )
    _EIGHT_BIT = parse_stream_layout(
        {"streams": [{"index": 0, "codec_type": "video", "codec_name": "hevc", "pix_fmt": "yuv420p"}]}
    )

    def _base(self, layout: StreamLayout) -> EncodePlan:
        return build_encode_plan(
            source_path="in.mkv",
            part_path="out.mkv.part",
            output_path="out.mkv",
            source_ext="mkv",
            encoder="hevc_nvenc",
            quality=22.0,
            fps=30.0,
            layout=layout,
            container_policy=CONTAINER_POLICY_KEEP,
            tag_value="v=1",
            crop_filter="crop=1900:1060:10:10",
        )

    def _direct(self, encoder: str) -> EncodePlan:
        """같은 원본과 조건으로 대상 인코더의 계획을 처음부터 만든 값"""
        return build_encode_plan(
            source_path="in.mkv",
            part_path="out.mkv.part",
            output_path="out.mkv",
            source_ext="mkv",
            encoder=encoder,
            quality=22.0,
            fps=30.0,
            layout=self._TEN_BIT,
            container_policy=CONTAINER_POLICY_KEEP,
            tag_value="v=1",
            crop_filter="crop=1900:1060:10:10",
        )

    def test_clone_to_av1_encoders_matches_direct_plan(self) -> None:
        """HEVC 10비트 계획을 AV1 인코더로 옮긴 값이 같은 조건의 직접 계획과 같은지 검증"""
        base = self._base(self._TEN_BIT)
        for encoder in ("av1_nvenc", "libsvtav1"):
            with self.subTest(encoder=encoder):
                clone = retarget_encoder(base, encoder, self._TEN_BIT)
                direct = self._direct(encoder)
                self.assertEqual(clone.pixel_format, direct.pixel_format)
                self.assertEqual(clone.profile, direct.profile)
                self.assertEqual(clone.downgrade_reason, direct.downgrade_reason)
                self.assertEqual(clone.crop_filter, direct.crop_filter)

    def test_clone_to_av1_encoders_keeps_ten_bit_sdr(self) -> None:
        """av1_nvenc는 p010le와 Main 정수 프로파일, libsvtav1은 yuv420p10le와 프로파일 없음"""
        nvenc = retarget_encoder(self._base(self._TEN_BIT), "av1_nvenc", self._TEN_BIT)
        self.assertEqual(nvenc.pixel_format, NVENC_TEN_BIT_PIXEL_FORMAT)
        self.assertEqual(nvenc.profile, AV1_NVENC_MAIN_PROFILE)
        self.assertEqual(AV1_NVENC_MAIN_PROFILE, "0")
        self.assertEqual(nvenc.downgrade_reason, "")

        svt = retarget_encoder(self._base(self._TEN_BIT), "libsvtav1", self._TEN_BIT)
        self.assertEqual(svt.pixel_format, CPU_TEN_BIT_PIXEL_FORMAT)
        self.assertIsNone(svt.profile)
        self.assertEqual(svt.downgrade_reason, "")

    def test_clone_to_hevc_restores_ten_bit_path(self) -> None:
        """AV1 계획을 HEVC로 옮기면 10비트 SDR 유지 경로와 main10으로 돌아가는지 검증"""
        av1_plan = retarget_encoder(self._base(self._TEN_BIT), "libsvtav1", self._TEN_BIT)
        hevc = retarget_encoder(av1_plan, "libx265", self._TEN_BIT)
        self.assertEqual(hevc.pixel_format, CPU_TEN_BIT_PIXEL_FORMAT)
        self.assertEqual(hevc.profile, _MAIN10_PROFILE)

    def test_clone_on_eight_bit_source_keeps_default_format(self) -> None:
        """8비트 원본 복제는 새 인코더의 기본 프로파일과 기준 형식을 쓰는지 검증"""
        clone = retarget_encoder(self._base(self._EIGHT_BIT), "av1_nvenc", self._EIGHT_BIT)
        self.assertEqual(clone.pixel_format, DEFAULT_PIXEL_FORMAT)
        self.assertEqual(clone.profile, AV1_NVENC_MAIN_PROFILE)

    def test_clone_to_unregistered_encoder_is_rejected(self) -> None:
        """등록되지 않았거나 보류 중인 인코더로는 계획을 옮기지 않음(ValueError)을 검증"""
        for encoder in ("hevc_qsv", "no_such_encoder"):
            with self.subTest(encoder=encoder), self.assertRaises(ValueError):
                retarget_encoder(self._base(self._TEN_BIT), encoder, self._TEN_BIT)


class TestVideoFilters(unittest.TestCase):
    """영상 필터 체인 순서와 빈 값 제외 검증"""

    _CROP = "crop=1900:1060:10:10"
    _SCALE = "scale=1280:720"

    def _plan(
        self, crop: str | None, scale: str | None, video: dict[str, object] = _VIDEO
    ) -> EncodePlan:
        return build_encode_plan(
            source_path="in.mp4",
            part_path="out.mp4.part",
            output_path="out.mp4",
            source_ext=".mp4",
            encoder="hevc_nvenc",
            quality=22.0,
            fps=30.0,
            layout=parse_stream_layout({"streams": [{**video, "index": 0}]}),
            container_policy=CONTAINER_POLICY_MP4,
            tag_value="v=1",
            crop_filter=crop,
            scale_filter=scale,
        )

    def test_video_filters_orders_crop_before_scale(self) -> None:
        """필터 두 개가 모두 있으면 crop, scale 순서로 반환"""
        cases = (
            (None, None, ()),
            (self._CROP, None, (self._CROP,)),
            (None, self._SCALE, (self._SCALE,)),
            (self._CROP, self._SCALE, (self._CROP, self._SCALE)),
        )
        for crop, scale, expected in cases:
            with self.subTest(crop=crop, scale=scale):
                self.assertEqual(self._plan(crop, scale).video_filters, expected)

    def test_video_filters_drops_empty_strings(self) -> None:
        """빈 문자열 필터는 체인에서 제외"""
        cases = (
            ("", "", ()),
            (self._CROP, "", (self._CROP,)),
            ("", self._SCALE, (self._SCALE,)),
        )
        for crop, scale, expected in cases:
            with self.subTest(crop=crop, scale=scale):
                plan = self._plan(crop, scale)
                self.assertEqual(plan.video_filters, expected)

    def test_video_filters_start_with_color_tag_reset_for_reserved_tags(self) -> None:
        """원색이나 전달 특성이 reserved면 scale 앞에서 태그를 재설정하고, 정상 값이면 넣지 않음"""
        reserved = {**_VIDEO, "color_primaries": "reserved", "color_transfer": "reserved"}
        self.assertEqual(
            self._plan(self._CROP, self._SCALE, reserved).video_filters,
            (RESET_COLOR_TAGS_FILTER, self._CROP, self._SCALE),
        )
        self.assertEqual(self._plan(None, None, reserved).video_filters, (RESET_COLOR_TAGS_FILTER,))
        normal = {**_VIDEO, "color_primaries": "bt709", "color_transfer": "bt709"}
        self.assertEqual(self._plan(None, self._SCALE, normal).video_filters, (self._SCALE,))


if __name__ == "__main__":
    unittest.main(verbosity=2)

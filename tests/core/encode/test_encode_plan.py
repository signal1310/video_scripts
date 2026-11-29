"""인코딩 계획(encode_plan)의 컨테이너, 스트림 처리, 커버 유지 규칙 단위 테스트"""

import unittest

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
    TEN_BIT_PROFILE,
    EncodePlan,
    build_encode_plan,
    choose_container,
    plan_stream_actions,
)
from src.core.encode.stream_layout import StreamLayout, parse_stream_layout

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
    """10비트 SDR 유지(결정 27) 픽셀 형식, 프로필, H.264 8비트 사유를 검증"""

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

    def test_hevc_encoders_keep_ten_bit_sdr_with_main10(self) -> None:
        """10비트 SDR 원본은 hevc_nvenc가 p010le, libx265가 yuv420p10le를 쓰고 프로필은 main10"""
        for encoder, expected in (
            ("hevc_nvenc", NVENC_TEN_BIT_PIXEL_FORMAT),
            ("libx265", CPU_TEN_BIT_PIXEL_FORMAT),
        ):
            with self.subTest(encoder=encoder):
                plan = self._plan(encoder, _ten_bit_layout())
                self.assertEqual(plan.pixel_format, expected)
                self.assertEqual(plan.profile, TEN_BIT_PROFILE)
                self.assertEqual(plan.downgrade_reason, "")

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
        expected_profiles = {"hevc_nvenc": "main", "libx265": None, "h264_nvenc": "high", "libx264": None}
        for encoder, expected_profile in expected_profiles.items():
            with self.subTest(encoder=encoder, source="8bit"):
                plan = self._plan(encoder, eight_bit)
                self.assertEqual(plan.pixel_format, DEFAULT_PIXEL_FORMAT)
                self.assertEqual(plan.downgrade_reason, "")
            with self.subTest(encoder=encoder, source="hdr"):
                plan = self._plan(encoder, hdr)
                self.assertEqual(plan.pixel_format, DEFAULT_PIXEL_FORMAT)
                self.assertEqual(plan.profile, expected_profile)
                self.assertEqual(plan.downgrade_reason, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)

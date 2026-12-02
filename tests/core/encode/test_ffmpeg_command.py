"""FFmpeg 명령 인자 생성(ffmpeg_command)의 기록 방식 3종과 컨테이너 3종 조합 단위 테스트"""

import unittest
from typing import Any

from src.core.config import CONTAINER_POLICY_KEEP
from src.core.encode.encode_plan import CONTAINER_MP4, build_encode_plan
from src.core.encode.ffmpeg_command import (
    build_ffmpeg_args,
    build_sample_ffmpeg_args,
    format_command_line,
    summarize_video_args,
)
from src.core.encode.stream_layout import parse_stream_layout
from src.core.encode_tag import ENCODE_TAG_MODE_HIDDEN, ENCODE_TAG_MODE_OFF, ENCODE_TAG_MODE_VISIBLE

_LAYOUT = parse_stream_layout({"streams": [{"index": 0, "codec_type": "video", "codec_name": "h264"}]})


def _make_plan(ext: str, mode: str, keywords: tuple[str, ...], detail: str) -> list[str]:
    plan = build_encode_plan(
        source_path=f"in{ext}",
        part_path=f"out{ext}.part",
        output_path=f"out{ext}",
        source_ext=ext,
        encoder="libx264",
        quality=23.0,
        fps=30.0,
        layout=_LAYOUT,
        container_policy=CONTAINER_POLICY_KEEP,
        tag_value=detail,
        tag_mode=mode,
        tag_keywords=keywords,
    )
    return build_ffmpeg_args(plan, "ffmpeg")


class TestFfmpegTagArguments(unittest.TestCase):
    """기록 방식 3종 x 컨테이너 3종(MP4, MOV, MKV)의 FFmpeg 메타데이터 인자를 검증"""

    def test_mp4_and_mov_never_use_metadata_tags_flag_or_write_xtra_keys(self) -> None:
        """MP4와 MOV는 +use_metadata_tags와 키워드, 상세 값을 FFmpeg에 넘기지 않고 옛 표식만 지움"""
        for ext in (".mp4", ".mov"):
            for mode in (ENCODE_TAG_MODE_VISIBLE, ENCODE_TAG_MODE_HIDDEN, ENCODE_TAG_MODE_OFF):
                with self.subTest(ext=ext, mode=mode):
                    args = _make_plan(ext, mode, ("kw", "re_encoded"), "v=1;enc=libx264")
                    self.assertNotIn("-movflags", args)
                    self.assertNotIn("+use_metadata_tags", args)
                    self.assertIn("video_scripts_encode=", args)
                    self.assertFalse(any(a.startswith("KEYWORDS=") for a in args))
                    self.assertFalse(any(a.startswith("VIDEO_SCRIPTS_ENCODE=") for a in args))

    def test_mkv_writes_keywords_always_and_detail_except_off(self) -> None:
        """MKV는 항상 옛 표식을 지우고 KEYWORDS를 쓰며, 상세 값은 off일 때만 생략함을 검증"""
        vis = _make_plan(".mkv", ENCODE_TAG_MODE_VISIBLE, ("여행", "re_encoded"), "v=1;enc=libx264")
        self.assertIn("video_scripts_encode=", vis)
        self.assertIn("KEYWORDS=여행;re_encoded", vis)
        self.assertIn("VIDEO_SCRIPTS_ENCODE=v=1;enc=libx264", vis)

        hid = _make_plan(".mkv", ENCODE_TAG_MODE_HIDDEN, ("여행",), "v=1;enc=libx264")
        self.assertIn("video_scripts_encode=", hid)
        self.assertIn("KEYWORDS=여행", hid)
        self.assertIn("VIDEO_SCRIPTS_ENCODE=v=1;enc=libx264", hid)

        off = _make_plan(".mkv", ENCODE_TAG_MODE_OFF, (), "")
        self.assertIn("video_scripts_encode=", off)
        self.assertIn("KEYWORDS=", off)
        self.assertFalse(any(a.startswith("VIDEO_SCRIPTS_ENCODE=") for a in off))

    def test_quality_value_is_mapped_to_encoder_scale(self) -> None:
        """기준 척도 품질값이 인코더 척도 매핑을 거쳐 FFmpeg 인자로 나가는지 검증"""
        layout = parse_stream_layout({"streams": [{"index": 0, "codec_type": "video", "codec_name": "h264"}]})
        for encoder, expected in (("libx265", "18.3"), ("libx264", "19.4"), ("h264_nvenc", "23.4")):
            with self.subTest(encoder=encoder):
                plan = build_encode_plan(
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
                args = build_ffmpeg_args(plan, "ffmpeg")
                self.assertIn(expected, args)

    def test_build_sample_ffmpeg_args_reuses_builder_with_video_only_and_seek(self) -> None:
        """샘플 인자 빌더가 본 인코딩 인자를 재사용하고 주 영상만 -ss/-t 구간으로 자르는지 검증"""
        layout = parse_stream_layout(
            {
                "streams": [
                    {"index": 0, "codec_type": "video", "codec_name": "h264"},
                    {"index": 1, "codec_type": "audio", "codec_name": "aac"},
                ]
            }
        )
        plan = build_encode_plan(
            source_path="in.mkv",
            part_path="out.mkv.part",
            output_path="out.mkv",
            source_ext=".mkv",
            encoder="hevc_nvenc",
            quality=22.0,
            fps=30.0,
            layout=layout,
            container_policy=CONTAINER_POLICY_KEEP,
            tag_value="v=1",
        )
        args = build_sample_ffmpeg_args(
            plan, start_sec=12.5, duration_sec=2.0, part_path="seg.mp4", quality=24.3
        )
        self.assertIn("-ss", args)
        self.assertIn("12.500", args)
        self.assertIn("-t", args)
        self.assertIn("2.000", args)
        self.assertIn("24.3", args)
        self.assertEqual(args.count("-map"), 1)
        self.assertNotIn("0:1", args)
        self.assertEqual(args[-1], "seg.mp4")

    def test_crop_only_and_crop_then_scale_filter_order(self) -> None:
        """잘라내기만 있을 때와 축소가 함께 있을 때 crop, scale 순서로 필터를 구성하는지 검증"""
        crop = "crop=1600:1000:260:40"
        scale = "scale=1280:720:flags=lanczos"
        for crop_filter, scale_filter, expected in (
            (None, None, None),
            (crop, None, crop),
            (None, scale, scale),
            (crop, scale, f"{crop},{scale}"),
        ):
            with self.subTest(expected=expected):
                plan = build_encode_plan(
                    source_path="in.mp4",
                    part_path="out.mp4.part",
                    output_path="out.mp4",
                    source_ext="mp4",
                    encoder="libx264",
                    quality=22.0,
                    fps=30.0,
                    layout=_LAYOUT,
                    container_policy=CONTAINER_POLICY_KEEP,
                    tag_value="v=1",
                    crop_filter=crop_filter,
                    scale_filter=scale_filter,
                )
                args = build_ffmpeg_args(plan, "ffmpeg")
                if expected is None:
                    self.assertFalse(any(arg.startswith("-filter:v") for arg in args))
                else:
                    self.assertEqual(args[args.index("-filter:v:0") + 1], expected)

    def test_sample_encoding_keeps_crop_before_scale(self) -> None:
        """샘플 인코딩도 본 인코딩 빌더를 재사용해 crop, scale 순서를 유지하는지 검증"""
        plan = build_encode_plan(
            source_path="in.mp4",
            part_path="out.mp4.part",
            output_path="out.mp4",
            source_ext="mp4",
            encoder="hevc_nvenc",
            quality=22.0,
            fps=30.0,
            layout=_LAYOUT,
            container_policy=CONTAINER_POLICY_KEEP,
            tag_value="v=1",
            crop_filter="crop=1600:1000:260:40",
            scale_filter="scale=1280:720:flags=lanczos",
        )
        args = build_sample_ffmpeg_args(
            plan, start_sec=1.0, duration_sec=2.0, part_path="seg.mp4", quality=22.0
        )
        self.assertIn("crop=1600:1000:260:40,scale=1280:720:flags=lanczos", args)


class TestCommandLineFormatting(unittest.TestCase):
    """표시용 명령줄 인용과 영상 인자 요약 검증"""

    def test_plain_arguments_are_joined_without_quotes(self):
        """공백이나 특수 문자가 없는 인자는 그대로 이어 붙임"""
        line = format_command_line(["ffmpeg", "-hide_banner", "-i", "clip.mp4"])
        self.assertEqual(line, "ffmpeg -hide_banner -i clip.mp4")

    def test_arguments_with_spaces_are_quoted(self):
        """공백이 든 경로는 큰따옴표로 감쌈"""
        line = format_command_line(["ffmpeg", "-i", "C:\\my dir\\clip one.mp4"])
        self.assertEqual(line, 'ffmpeg -i "C:\\my dir\\clip one.mp4"')

    def test_metadata_value_with_special_chars_is_quoted(self):
        """등호, 세미콜론이 든 메타데이터 값도 인용해 붙여 넣기 실행에서 한 인자로 유지"""
        line = format_command_line(["-metadata", "video_scripts_encode="])
        self.assertEqual(line, '-metadata "video_scripts_encode="')

    def test_inner_quotes_are_escaped_for_create_process(self):
        """내부 큰따옴표는 역슬래시로 이스케이프해 한 인자로 유지"""
        self.assertEqual(format_command_line(['a"b']), '"a\\"b"')

    def test_trailing_backslashes_before_closing_quote_are_doubled(self):
        """닫는 따옴표 앞의 역슬래시는 두 번 써서 인자 끝을 삼키지 않게 함"""
        self.assertEqual(format_command_line(["C:\\dir with space\\"]), '"C:\\dir with space\\\\"')

    def test_empty_argument_becomes_empty_quotes(self):
        """빈 인자는 큰따옴표 한 쌍으로 표시"""
        self.assertEqual(format_command_line(["ffmpeg", ""]), 'ffmpeg ""')


class TestVideoArgsSummary(unittest.TestCase):
    """요약이 실제 FFmpeg 인자 빌더 결과에서 나오는지 검증"""

    def _plan(self, **overrides: Any):
        fields: dict[str, Any] = {
            "source_path": "in.mp4",
            "part_path": "out.mp4.part",
            "output_path": "out.mp4",
            "source_ext": "mp4",
            "encoder": "libx264",
            "quality": 23.0,
            "fps": 30.0,
            "layout": _LAYOUT,
            "container_policy": CONTAINER_POLICY_KEEP,
            "tag_value": "v=1",
        }
        fields.update(overrides)
        return build_encode_plan(**fields)

    def test_summary_uses_encoder_quality_and_gop_from_built_args(self):
        """인코더, 품질 옵션 이름, 품질값, 키프레임 간격이 실제 인자에서 그대로 나옴"""
        plan = self._plan(encoder="hevc_nvenc", quality=22.0)
        summary = summarize_video_args(plan)
        args = build_ffmpeg_args(plan)
        quality = args[args.index("-cq:v:0") + 1]
        self.assertEqual(summary, f"hevc_nvenc cq {quality} / g 30")

    def test_summary_includes_filter_and_maxrate(self):
        """필터는 체인 그대로, 최대 비트레이트는 kbps 값이 붙어 나옴"""
        plan = self._plan(
            encoder="hevc_nvenc",
            crop_filter="crop=1600:1000:260:40",
            scale_filter="scale=1280:720:flags=lanczos",
            maxrate_kbps=2300,
        )
        summary = summarize_video_args(plan)
        self.assertIn("crop=1600:1000:260:40,scale=1280:720:flags=lanczos", summary)
        self.assertIn("hevc_nvenc cq", summary)
        self.assertIn("maxrate 2300k", summary)
        self.assertIn("g 30", summary)

    def test_summary_without_filter_or_maxrate_skips_those_parts(self):
        """필터와 최대 비트레이트가 없으면 요약에도 들어가지 않음"""
        summary = summarize_video_args(self._plan())
        self.assertNotIn("maxrate", summary)
        self.assertNotIn("scale=", summary)


class TestTenBitSdrCommandArguments(unittest.TestCase):
    """10비트 SDR 유지 경로의 본 인코딩, 샘플 인코딩 인자 검증(결정 27)

    - 디코딩 -> 필터(자르기, 축소) -> 인코딩 구간에 8비트 형식이 나오지 않아야 함
    """

    def _plan(self, encoder: str, *, crop: str | None = None, scale: str | None = None) -> list[str]:
        layout = parse_stream_layout({
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "codec_name": "hevc",
                    "pix_fmt": "yuv420p10le",
                    "color_transfer": "bt709",
                },
            ]
        })
        plan = build_encode_plan(
            source_path="in.mkv",
            part_path="out.mkv.part",
            output_path="out.mkv",
            source_ext="mkv",
            encoder=encoder,
            quality=23.0,
            fps=30.0,
            layout=layout,
            container_policy=CONTAINER_POLICY_KEEP,
            tag_value="v=1",
            crop_filter=crop,
            scale_filter=scale,
        )
        return build_ffmpeg_args(plan, "ffmpeg")

    def test_hevc_encoders_use_ten_bit_pixel_format_and_profile_on_full_encode(self) -> None:
        """본 인코딩은 hevc_nvenc가 p010le, libx265가 yuv420p10le와 main10을 씀"""
        for encoder, pixel_format in (
            ("hevc_nvenc", "p010le"),
            ("libx265", "yuv420p10le"),
        ):
            with self.subTest(encoder=encoder):
                args = self._plan(encoder)
                self.assertEqual(args[args.index("-c:v:0") + 1], encoder)
                self.assertEqual(args[args.index("-pix_fmt:v:0") + 1], pixel_format)
                self.assertEqual(args[args.index("-profile:v:0") + 1], "main10")
                self.assertNotIn("yuv420p", args)

    def test_crop_only_scale_only_and_crop_with_scale_keep_ten_bit_input(self) -> None:
        """자르기만, 축소만, 자르기와 축소 모두에서 필터 체인과 10비트 인자가 유지됨"""
        crop = "crop=1900:1060:10:10"
        scale = "scale=1280:720:flags=bicubic"
        for encoder, pixel_format in (("hevc_nvenc", "p010le"), ("libx265", "yuv420p10le")):
            for crop_filter, scale_filter, expected_chain in (
                (crop, None, crop),
                (None, scale, scale),
                (crop, scale, f"{crop},{scale}"),
            ):
                with self.subTest(encoder=encoder, chain=expected_chain):
                    args = self._plan(encoder, crop=crop_filter, scale=scale_filter)
                    index = args.index("-filter:v:0")
                    self.assertEqual(args[index + 1], expected_chain)
                    # 형식 변환 필터(format=...)로 중간에 내리지 않음
                    self.assertNotIn("format=", args[index + 1])
                    self.assertEqual(args[args.index("-pix_fmt:v:0") + 1], pixel_format)
                    self.assertEqual(args[args.index("-profile:v:0") + 1], "main10")


class TestTenBitSdrSampleAndDowngradeArguments(unittest.TestCase):
    """샘플 인코딩 경로의 10비트 인자와 H.264, HDR 8비트 경로 검증(결정 27)"""

    @staticmethod
    def _layout(transfer: str = "bt709") -> Any:
        return parse_stream_layout({
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "codec_name": "hevc",
                    "pix_fmt": "yuv420p10le",
                    "color_transfer": transfer,
                },
            ]
        })

    def _args(self, encoder: str, *, transfer: str = "bt709") -> list[str]:
        plan = build_encode_plan(
            source_path="in.mkv",
            part_path="out.mkv.part",
            output_path="out.mkv",
            source_ext="mkv",
            encoder=encoder,
            quality=23.0,
            fps=30.0,
            layout=self._layout(transfer),
            container_policy=CONTAINER_POLICY_KEEP,
            tag_value="v=1",
            crop_filter="crop=1900:1060:10:10",
            scale_filter="scale=1280:720:flags=bicubic",
        )
        return build_ffmpeg_args(plan, "ffmpeg")

    def test_sampled_encode_path_reuses_ten_bit_arguments(self) -> None:
        """샘플 구간 인코딩도 같은 빌더를 쓰므로 10비트 형식, 프로필, 필터가 그대로 이어짐"""
        for encoder, pixel_format in (("hevc_nvenc", "p010le"), ("libx265", "yuv420p10le")):
            with self.subTest(encoder=encoder):
                plan = build_encode_plan(
                    source_path="in.mkv",
                    part_path="out.mkv.part",
                    output_path="out.mkv",
                    source_ext="mkv",
                    encoder=encoder,
                    quality=23.0,
                    fps=30.0,
                    layout=self._layout(),
                    container_policy=CONTAINER_POLICY_KEEP,
                    tag_value="v=1",
                    crop_filter="crop=1900:1060:10:10",
                    scale_filter="scale=1280:720:flags=bicubic",
                )
                args = build_sample_ffmpeg_args(
                    plan, start_sec=10.0, duration_sec=6.0, part_path="seg.mp4", quality=23.0
                )
                self.assertEqual(args[args.index("-c:v:0") + 1], encoder)
                self.assertEqual(args[args.index("-pix_fmt:v:0") + 1], pixel_format)
                self.assertEqual(args[args.index("-profile:v:0") + 1], "main10")
                self.assertEqual(
                    args[args.index("-filter:v:0") + 1],
                    "crop=1900:1060:10:10,scale=1280:720:flags=bicubic",
                )

    def test_h264_on_ten_bit_sdr_writes_eight_bit_format(self) -> None:
        """10비트 SDR 원본에 H.264를 고르면 yuv420p를 쓰고 main10을 쓰지 않음"""
        for encoder, profile in (("h264_nvenc", "high"), ("libx264", None)):
            with self.subTest(encoder=encoder):
                args = self._args(encoder)
                self.assertEqual(args[args.index("-pix_fmt:v:0") + 1], "yuv420p")
                if profile is None:
                    self.assertNotIn("-profile:v:0", args)
                else:
                    self.assertEqual(args[args.index("-profile:v:0") + 1], profile)

    def test_hdr_source_keeps_eight_bit_arguments(self) -> None:
        """HDR 원본은 10비트 판정이어도 8비트 기준 형식을 쓰고 main10을 쓰지 않음"""
        args = self._args("hevc_nvenc", transfer="smpte2084")
        self.assertEqual(args[args.index("-pix_fmt:v:0") + 1], "yuv420p")
        self.assertEqual(args[args.index("-profile:v:0") + 1], "main")


class TestAv1EncoderArguments(unittest.TestCase):
    """AV1 인코더 선택지의 본 인코딩, 샘플 인코딩 인자와 Main 정수 프로파일 검증(결정 22, 12.25절 200)"""

    _LAYOUT = parse_stream_layout(
        {"streams": [{"index": 0, "codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p"}]}
    )

    def _plan(self, encoder: str, *, layout: Any = None, quality: float = 22.0):
        return build_encode_plan(
            source_path="in.mp4",
            part_path="out.mp4.part",
            output_path="out.mp4",
            source_ext="mp4",
            encoder=encoder,
            quality=quality,
            fps=30.0,
            layout=self._LAYOUT if layout is None else layout,
            container_policy=CONTAINER_POLICY_KEEP,
            tag_value="v=1",
        )

    def test_libsvtav1_uses_preset_four_and_measured_crf(self) -> None:
        """libsvtav1 본 인코딩이 프리셋 4와 q22 -> CRF 11, q26 -> CRF 20을 쓰는지 검증"""
        for quality, expected_crf in ((22.0, "11"), (26.0, "20")):
            with self.subTest(quality=quality):
                args = build_ffmpeg_args(self._plan("libsvtav1", quality=quality), "ffmpeg")
                self.assertEqual(args[args.index("-c:v:0") + 1], "libsvtav1")
                self.assertEqual(args[args.index("-preset:v:0") + 1], "4")
                self.assertEqual(args[args.index("-crf:v:0") + 1], expected_crf)
                self.assertEqual(args[args.index("-pix_fmt:v:0") + 1], "yuv420p")
                self.assertNotIn("-profile:v:0", args)

    def test_av1_nvenc_writes_numeric_main_profile(self) -> None:
        """av1_nvenc 본 인코딩이 Main을 정수 0으로 지정하고 NVENC 기본 인자를 쓰는지 검증"""
        args = build_ffmpeg_args(self._plan("av1_nvenc"), "ffmpeg")
        self.assertEqual(args[args.index("-c:v:0") + 1], "av1_nvenc")
        self.assertEqual(args[args.index("-profile:v:0") + 1], "0")
        self.assertEqual(args[args.index("-preset:v:0") + 1], "p4")
        self.assertEqual(args[args.index("-cq:v:0") + 1], "22.0")

    def test_sample_arguments_reuse_av1_profile_and_quality(self) -> None:
        """샘플 인코딩도 같은 빌더를 써서 AV1 프로파일과 정수 CRF를 그대로 쓰는지 검증"""
        plan = self._plan("av1_nvenc")
        sample = build_sample_ffmpeg_args(
            plan, start_sec=10.0, duration_sec=6.0, part_path="seg.mp4", quality=22.0
        )
        self.assertEqual(sample[sample.index("-c:v:0") + 1], "av1_nvenc")
        self.assertEqual(sample[sample.index("-profile:v:0") + 1], "0")

        svt_plan = self._plan("libsvtav1", quality=26.0)
        svt_sample = build_sample_ffmpeg_args(
            svt_plan, start_sec=10.0, duration_sec=6.0, part_path="seg.mp4", quality=26.0
        )
        self.assertEqual(svt_sample[svt_sample.index("-preset:v:0") + 1], "4")
        self.assertEqual(svt_sample[svt_sample.index("-crf:v:0") + 1], "20")

    def test_av1_containers_and_audio_compatibility(self) -> None:
        """AV1은 MP4와 MKV를 유지하고 오디오 규칙이 컨테이너를 따르는지 검증"""
        for encoder in ("av1_nvenc", "libsvtav1"):
            with self.subTest(encoder=encoder):
                self.assertEqual(self._plan(encoder).container, CONTAINER_MP4)
                mkv_plan = build_encode_plan(
                    source_path="in.mkv",
                    part_path="out.mkv.part",
                    output_path="out.mkv",
                    source_ext="mkv",
                    encoder=encoder,
                    quality=22.0,
                    fps=30.0,
                    layout=parse_stream_layout(
                        {
                            "streams": [
                                {"index": 0, "codec_type": "video", "codec_name": "hevc"},
                                {"index": 1, "codec_type": "audio", "codec_name": "flac"},
                            ]
                        }
                    ),
                    container_policy=CONTAINER_POLICY_KEEP,
                    tag_value="v=1",
                )
                self.assertEqual(mkv_plan.container, "mkv")
                self.assertEqual(mkv_plan.streams[1].action, "copy")

    def test_ten_bit_sdr_policy_keeps_ten_bit_for_hevc_and_av1(self) -> None:
        """10비트 SDR 원본은 HEVC와 AV1 모두 10비트를 유지하고, libsvtav1은 프로필을 붙이지 않음"""
        ten_bit = parse_stream_layout(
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
        expected = {"av1_nvenc": "p010le", "libsvtav1": "yuv420p10le"}
        for encoder, pixel_format in expected.items():
            with self.subTest(encoder=encoder):
                plan = self._plan(encoder, layout=ten_bit)
                self.assertEqual(plan.pixel_format, pixel_format)
                self.assertEqual(plan.downgrade_reason, "")
        self.assertEqual(self._plan("av1_nvenc", layout=ten_bit).profile, "0")
        self.assertIsNone(self._plan("libsvtav1", layout=ten_bit).profile)
        self.assertEqual(self._plan("hevc_nvenc", layout=ten_bit).pixel_format, "p010le")


if __name__ == "__main__":
    unittest.main(verbosity=2)

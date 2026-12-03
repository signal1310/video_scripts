"""정책 측정 도구 검증: 캐시 키 구성, 두 번째 실행 무프로세스, 시간 예산, 판정 키

- 실제 FFmpeg를 시작하지 않고 가짜 실행기로 파일만 만들거나 MD5 줄을 돌려줌
"""

import json
import shutil
import subprocess
import tempfile
import time
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from unittest import mock

from scripts import measure_policy
from scripts.frame_analysis_common import ClipFacts, Env
from scripts.measure_policy import (
    RunResult,
    Tool,
    Variant,
    baseline_neg,
    cache_key,
    cambi_delta,
    clip_selection,
    has_failures,
    kbps_of,
    metric_filter,
    parse_variant,
    parse_xpsnr_y,
    row_failed,
    run_curve,
    run_noop,
    run_summary,
    same_as_base,
    segment_bounds,
    select_clips,
    valid_point_count,
    xpsnr_filter,
)
from scripts.policy_metrics import merge_records, row_identity

from src.core.encode.stream_layout import KIND_VIDEO, StreamInfo, StreamLayout
from src.core.models import VideoProps

SIZE_BYTES: int = 100


def make_facts(path: Path) -> ClipFacts:
    """ffprobe 없이 만든 최소 클립 정보"""
    props = VideoProps(
        filename=path.name,
        width=1920,
        height=1080,
        rotate_type=0,
        fps=30.0,
        vid_kbps=5000,
        aud_kbps=128,
        vid_size_MB=10.0,
        duration=20.0,
        codec="hevc",
    )
    return ClipFacts(index=0, path=path, props=props, layout=StreamLayout(streams=()))


def make_sized_facts(path: Path, *, width: int, height: int, ten_bit: bool) -> ClipFacts:
    """실제 합성 클립 크기와 정밀도에 맞춘 클립 정보(지표 실행용)"""
    props = VideoProps(
        filename=path.name,
        width=width,
        height=height,
        rotate_type=0,
        fps=24.0,
        vid_kbps=500,
        aud_kbps=128,
        vid_size_MB=1.0,
        duration=0.5,
        codec="h264",
    )
    pix_fmt = "yuv420p10le" if ten_bit else "yuv420p"
    video = StreamInfo(
        index=0,
        kind=KIND_VIDEO,
        codec_name="h264",
        pix_fmt=pix_fmt,
        bits_per_raw_sample=10 if ten_bit else 8,
    )
    return ClipFacts(index=0, path=path, props=props, layout=StreamLayout(streams=(video,)))


class FakeRunner:
    """인코딩 대상 경로를 만들고 MD5 줄과 패킷 크기, 지표 출력을 돌려주는 가짜 실행기

    - 인코딩 횟수가 늘수록 패킷 합과 VMAF-NEG가 커져 곡선이 4점 이상 유효
    - `metric_failure`면 libvmaf 로그를 만들지 않아 지표 실패를 흉내냄
    """

    def __init__(
        self, duration_sec: float = 20.0, *, metric_failure: bool = False, packets: str | None = None
    ) -> None:
        self.calls: list[list[str]] = []
        self.duration_sec: float = duration_sec
        self.metric_failure: bool = metric_failure
        self.packets: str | None = packets
        self.encodes: int = 0

    def __call__(self, args: list[str], work_dir: Path) -> RunResult:
        self.calls.append(args)
        if args[0] == "ffprobe":
            if "format=duration" in args:
                return RunResult(0, f"{self.duration_sec}\n", "", 0.1)
            if "packet=size" in args:
                return RunResult(0, self.packets or f"{100000 * max(self.encodes, 1)}\n", "", 0.1)
            return RunResult(1, "", "unknown probe", 0.1)
        if "md5" in args:
            return RunResult(0, "MD5=deadbeef\n", "", 0.1)
        if args[0] == "ffmpeg":
            joined = " ".join(args)
            if "libvmaf" in joined:
                if self.metric_failure:
                    return RunResult(0, "", "", 0.2)
                Path(work_dir, "curve_vmaf.json").write_text(self.vmaf_log(), encoding="utf-8")
                return RunResult(0, "", "", 0.2)
            if "xpsnr" in joined:
                return RunResult(0, "", XPSNR_LINE, 0.2)
            return RunResult(0, "", "", 0.1)
        self.encodes += 1
        Path(args[0]).write_bytes(b"0" * SIZE_BYTES)
        return RunResult(0, "", "", 1.0)

    def vmaf_log(self) -> str:
        """인코딩 횟수에 따라 좋아지는 libvmaf 로그"""
        neg = 70.0 + 5.0 * self.encodes
        return (
            f'{{"frames": [{{"metrics": {{"vmaf": {neg:.1f}}}}}, {{"metrics": {{"vmaf": {neg + 1.0:.1f}}}}}],'
            f' "pooled_metrics": {{"vmaf": {{"mean": {neg + 0.5:.1f}}}, "neg": {{"mean": {neg:.1f}}},'
            ' "cambi": {"mean": 0.9}, "float_ssim": {"mean": 0.97}}}'
        )


# - 지표 실행 성공을 흉내내는 XPSNR stderr
XPSNR_LINE: str = (
    "[Parsed_xpsnr_2 @ 000001] XPSNR  y: 37.0957  u: 35.1426  v: 35.2600  (minimum: 35.1426)\n"
)


class XpsnrControlRunner(FakeRunner):
    """XPSNR 실행 결과를 테스트에서 바꿀 수 있는 실행기(VMAF는 그대로 성공)"""

    xpsnr_returncode: int = 0
    xpsnr_stderr: str = XPSNR_LINE

    def __call__(self, args: list[str], work_dir: Path) -> RunResult:
        if "xpsnr" in " ".join(args):
            self.calls.append(args)
            return RunResult(self.xpsnr_returncode, "", self.xpsnr_stderr, 0.2)
        return super().__call__(args, work_dir)


class FakeTool(Tool):
    """계획 빌더 대신 출력 경로만 인자로 넘기는 도구"""

    def _encode_args(
        self,
        facts: ClipFacts,
        encoder: str,
        quality: float,
        options: Sequence[tuple[str, str]],
        out_path: Path,
        *,
        start_sec: float = 10.0,
        duration_sec: float = 6.0,
    ) -> list[str]:
        return [str(out_path), f"start={start_sec}", f"duration={duration_sec}"]


def build_tool(
    out_dir: Path,
    runner: FakeRunner,
    *,
    max_minutes: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> FakeTool:
    """임시 클립과 가짜 실행기로 도구 구성(기준 구간과 클립 로드는 대체)"""
    env = Env(clips_dir=out_dir, out_dir=out_dir, ffmpeg="ffmpeg", ffprobe="ffprobe")
    return FakeTool(
        env,
        runner=runner,
        ffmpeg_version="ffmpeg version test",
        max_minutes=max_minutes,
        clock=clock,
        reference_provider=lambda facts, start, duration: out_dir / "ref.mkv",
        load_clip=lambda path, index: make_facts(path),
    )


class SelectionTests(unittest.TestCase):
    """4.1절 배정 표본은 이름 경계를 지키고 `--clips`는 접두사로 고르는지"""

    def _clips(self, directory: Path) -> None:
        for name in ("video1_4k24.mp4", "video10_phone.mp4", "video11.mp4", "video12.mp4", "video15.mp4"):
            (directory / name).write_bytes(b"0" * 4)

    def test_assignment_does_not_match_longer_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self._clips(directory)
            env = Env(clips_dir=directory, out_dir=directory, ffmpeg="ffmpeg", ffprobe="ffprobe")
            selected = select_clips(env, ("video1",), exact=True)
            self.assertEqual([path.name for path in selected], ["video1_4k24.mp4"])

    def test_tune_and_holdout_sets_are_disjoint_and_skip_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self._clips(directory)
            env = Env(clips_dir=directory, out_dir=directory, ffmpeg="ffmpeg", ffprobe="ffprobe")
            tune = [path.name for path in clip_selection(env, "tune", ())]
            holdout = [path.name for path in clip_selection(env, "holdout", ())]
            self.assertEqual(tune, ["video10_phone.mp4", "video1_4k24.mp4"])
            self.assertEqual(holdout, ["video11.mp4", "video15.mp4"])
            self.assertNotIn("video12.mp4", tune + holdout)

    def test_user_clips_keep_prefix_matching(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self._clips(directory)
            env = Env(clips_dir=directory, out_dir=directory, ffmpeg="ffmpeg", ffprobe="ffprobe")
            selected = [path.name for path in clip_selection(env, "tune", ("video1",))]
            expected = ["video10_phone.mp4", "video11.mp4", "video12.mp4", "video15.mp4", "video1_4k24.mp4"]
            self.assertEqual(selected, expected)


class ArgsAndOutDirTests(unittest.TestCase):
    """변형 옵션 이름을 출력 영상 플래그로 맞추고 상대 출력 폴더를 절대 경로로 푸는지"""

    def test_variant_flag_is_qualified_before_setting(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            args_in = measure_policy.parse_args(
                ["curve", "--clips-dir", str(directory), "--out-dir", str(directory / "out")]
            )
            with mock.patch.object(measure_policy, "ffmpeg_version_line", return_value="ffmpeg test"):
                tool = measure_policy.build_tool(args_in)
            product = ["ffmpeg", "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4"]
            with mock.patch.object(
                measure_policy, "build_sample_ffmpeg_args", return_value=list(product)
            ), mock.patch.object(tool.env, "plan", return_value=object()):
                args = tool._encode_args(
                    make_facts(clip), "hevc_nvenc", 22.0, (("-preset", "p7"),), directory / "o.mp4"
                )
            self.assertNotIn("-preset", args)
            self.assertEqual(args[args.index("-preset:v:0") + 1], "p7")

    def test_option_flag_keeps_existing_video_selector(self) -> None:
        self.assertEqual(measure_policy.video_option_flag("-preset"), "-preset:v:0")
        self.assertEqual(measure_policy.video_option_flag("-preset:v:0"), "-preset:v:0")
        self.assertEqual(measure_policy.video_option_flag("-preset:v"), "-preset:v")

    def test_relative_out_dir_is_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            expected = (directory / "out").resolve()
            args = measure_policy.parse_args(
                ["curve", "--clips-dir", str(directory), "--out-dir", str(directory / "out")]
            )
            with mock.patch.object(measure_policy, "ffmpeg_version_line", return_value="ffmpeg test"):
                tool = measure_policy.build_tool(args)
            self.assertTrue(tool.env.out_dir.is_absolute())
            self.assertEqual(tool.env.out_dir, expected)

    def test_encode_passes_absolute_output_path_to_ffmpeg(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "video7.mp4").write_bytes(b"0" * 10)
            seen: list[list[str]] = []

            def capture(args: list[str], work_dir: Path) -> RunResult:
                seen.append(args)
                return RunResult(0, "", "", 0.1)

            args = measure_policy.parse_args(
                ["curve", "--clips-dir", str(directory), "--out-dir", str(directory / "out")]
            )
            with mock.patch.object(measure_policy, "ffmpeg_version_line", return_value="ffmpeg test"):
                tool = measure_policy.build_tool(args)
            tool._runner = capture
            with mock.patch.object(
                measure_policy,
                "build_sample_ffmpeg_args",
                side_effect=lambda plan, **kwargs: ["ffmpeg", kwargs["part_path"]],
            ), mock.patch.object(tool.env, "plan", return_value=object()):
                tool.encode(make_facts(directory / "video7.mp4"), "hevc_nvenc", 22.0, (), out_name="o.mp4")
            self.assertEqual(seen, [["ffmpeg", str(directory.resolve() / "out" / "o.mp4")]])


class SegmentTests(unittest.TestCase):
    """4.1절 구간 보정과 4.2절 패킷 합 기준 크기"""

    def test_bounds_follow_duration(self) -> None:
        self.assertEqual(segment_bounds(None), (10.0, 6.0))
        self.assertEqual(segment_bounds(20.0), (10.0, 6.0))
        self.assertEqual(segment_bounds(12.0), (6.0, 6.0))
        self.assertEqual(segment_bounds(4.0), (0.0, 4.0))

    def test_kbps_uses_packet_sum_and_real_duration(self) -> None:
        self.assertEqual(kbps_of(750_000, 6.0), 1000.0)
        self.assertEqual(kbps_of(750_000, 3.0), 2000.0)
        self.assertIsNone(kbps_of(0, 6.0))

    def test_short_clip_start_is_clamped_and_kbps_not_understated(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            # - 12초 클립: 10초 지점이 아니라 6초 지점에서 6초를 재야 함
            runner = FakeRunner(duration_sec=12.0, packets="750000\n")
            tool = build_tool(directory, runner)
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(22.0,))
            self.assertEqual(records[0]["kbps"], 1000.0)
            encode_call = next(call for call in runner.calls if call[0] != "ffprobe" and call[0] != "ffmpeg")
            self.assertIn("start=6.0", encode_call)
            self.assertIn("duration=6.0", encode_call)

    def test_container_bytes_are_not_used(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            # - 출력 파일은 SIZE_BYTES이지만 패킷 합은 750000바이트: 파일 크기가 아니라 패킷 합을 씀
            runner = FakeRunner(packets="250000\n250000\n250000\n")
            tool = build_tool(directory, runner)
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(22.0,))
            self.assertEqual(records[0]["kbps"], 1000.0)

    def test_cache_key_follows_segment_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as temp_long, tempfile.TemporaryDirectory() as temp_short:
            long_dir = Path(temp_long)
            short_dir = Path(temp_short)
            (long_dir / "video7.mp4").write_bytes(b"0" * 10)
            (short_dir / "video7.mp4").write_bytes(b"0" * 10)
            long_key = build_tool(long_dir, FakeRunner(duration_sec=20.0)).key(
                long_dir / "video7.mp4", "hevc_nvenc", 22.0, (), "curve"
            )
            short_key = build_tool(short_dir, FakeRunner(duration_sec=12.0)).key(
                short_dir / "video7.mp4", "hevc_nvenc", 22.0, (), "curve"
            )
            self.assertNotEqual(long_key, short_key)
            self.assertIn("|6.000|6.000|", short_key)


class MetricTests(unittest.TestCase):
    """4.3절 CAMBI/하위 5% 보간과 실제 FFmpeg XPSNR 출력 해석"""

    def test_metric_filter_escapes_model_separator_once(self) -> None:
        graph = metric_filter("vmaf_v0.6.1", "out.json")
        self.assertIn("version=vmaf_v0.6.1\\:name=vmaf", graph)
        self.assertNotIn("\\\\:", graph)
        self.assertIn("feature='name=cambi|name=float_ssim'", graph)

    def test_metric_filter_matches_geometry_without_extra_filters_by_default(self) -> None:
        graph = metric_filter("vmaf_v0.6.1", "out.json")
        self.assertNotIn("scale=", graph)
        self.assertNotIn("format=", graph)

    def test_metric_filter_scales_both_streams_to_source_geometry(self) -> None:
        graph = metric_filter("vmaf_v0.6.1", "out.json", width=3840, height=2160)
        self.assertIn("[0:v]scale=3840:2160:flags=bicubic,settb=AVTB", graph)
        self.assertIn("[1:v]scale=3840:2160:flags=bicubic,settb=AVTB", graph)

    def test_metric_filter_converts_both_streams_to_ten_bit(self) -> None:
        graph = metric_filter("vmaf_v0.6.1", "out.json", ten_bit=True)
        self.assertIn("[0:v]format=yuv420p10le,settb=AVTB", graph)
        self.assertIn("[1:v]format=yuv420p10le,settb=AVTB", graph)

    def test_metric_filter_orders_geometry_before_precision(self) -> None:
        graph = metric_filter("vmaf_v0.6.1", "out.json", width=1920, height=1080, ten_bit=True)
        self.assertIn("[0:v]scale=1920:1080:flags=bicubic,format=yuv420p10le,settb=AVTB", graph)

    def test_xpsnr_line_with_two_spaces_is_parsed(self) -> None:
        text = (
            "frame= 180 fps=0.0 q=-0.0 size=N/A time=00:00:06.00 bitrate=N/A speed=1.2x\n"
            "[Parsed_xpsnr_2 @ 000001] XPSNR  y: 37.0957  u: 35.1426  v: 35.2600  (minimum: 35.1426)\n"
        )
        self.assertAlmostEqual(parse_xpsnr_y(text) or 0.0, 37.0957, places=4)

    def test_xpsnr_missing_line_is_none(self) -> None:
        self.assertIsNone(parse_xpsnr_y("Error reinitializing filters\n"))

    def test_xpsnr_graph_has_no_setpts(self) -> None:
        self.assertNotIn("setpts", xpsnr_filter())

    def test_xpsnr_graph_matches_geometry_and_precision(self) -> None:
        graph = xpsnr_filter(width=3840, height=2160, ten_bit=True)
        self.assertIn("[0:v]scale=3840:2160:flags=bicubic,format=yuv420p10le,settb=AVTB[d]", graph)
        self.assertIn("[1:v]scale=3840:2160:flags=bicubic,format=yuv420p10le,settb=AVTB[r]", graph)
        self.assertNotIn("setpts", graph)

    def test_cambi_delta_sees_a_regression(self) -> None:
        base_rows = [
            {"neg": 70.0, "cambi": 0.5},
            {"neg": 80.0, "cambi": 0.8},
            {"neg": 88.0, "cambi": 1.2},
        ]
        # - 같은 VMAF-NEG에서 CAMBI가 0.9 높은 후보
        cand_rows = [
            {"neg": 70.0, "cambi": 1.4},
            {"neg": 80.0, "cambi": 1.7},
            {"neg": 88.0, "cambi": 2.1},
        ]
        self.assertAlmostEqual(cambi_delta(base_rows, cand_rows) or 0.0, 0.9, places=6)

    def test_cambi_delta_interpolates_between_qualities(self) -> None:
        base_rows = [{"neg": 70.0, "cambi": 1.0}, {"neg": 90.0, "cambi": 2.0}]
        cand_rows = [{"neg": 80.0, "cambi": 3.0}, {"neg": 100.0, "cambi": 4.0}]
        # - 70은 후보 범위(80~100) 밖이라 건너뛰고, 90에서 후보 3.5 대 현행 2.0
        self.assertAlmostEqual(cambi_delta(base_rows, cand_rows) or 0.0, 1.5, places=6)

    def test_cambi_delta_needs_two_points(self) -> None:
        self.assertIsNone(cambi_delta([{"neg": 80.0, "cambi": 1.0}], [{"neg": 80.0, "cambi": 2.0}]))

    def test_cambi_delta_uses_baseline_quality_anchor(self) -> None:
        base_rows = [
            {"quality": 18.0, "neg": 70.0, "cambi": 0.4},
            {"quality": 22.0, "neg": 80.0, "cambi": 0.8},
            {"quality": 26.0, "neg": 88.0, "cambi": 1.2},
        ]
        cand_rows = [
            {"quality": 18.0, "neg": 72.0, "cambi": 1.3},
            {"quality": 22.0, "neg": 82.0, "cambi": 1.7},
            {"quality": 26.0, "neg": 90.0, "cambi": 2.1},
        ]
        anchor = baseline_neg(base_rows)
        self.assertAlmostEqual(anchor or 0.0, 80.0, places=6)
        # - 현행 22의 VMAF-NEG(80)에서 후보 CAMBI는 1.62, 현행은 0.8
        self.assertAlmostEqual(cambi_delta(base_rows, cand_rows, anchor_neg=anchor) or 0.0, 0.82, places=6)


class CacheKeyTests(unittest.TestCase):
    """캐시 키가 나열한 모든 부분에 반응하는지"""

    def test_every_listed_part_changes_the_key(self) -> None:
        base = cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7")
        variants = {
            "clip": cache_key("10:video8", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7"),
            "size": cache_key("10:video7", 1001, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7"),
            "start": cache_key("10:video7", 1000, 11.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7"),
            "duration": cache_key("10:video7", 1000, 10.0, 7.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7"),
            "encoder": cache_key("10:video7", 1000, 10.0, 6.0, "libx265", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7"),
            "options": cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p6"),), 22.0, "ffmpeg 7"),
            "quality": cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 26.0, "ffmpeg 7"),
            "version": cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 8"),
        }
        for name, key in variants.items():
            self.assertNotEqual(base, key, name)

    def test_identical_parts_give_identical_key(self) -> None:
        first = cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7")
        second = cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7")
        self.assertEqual(first, second)


class RowIdentityTests(unittest.TestCase):
    """이어 쓰기 신원: 명령별로 한 행씩 남는 모드가 서로 덮어쓰지 않는지"""

    def test_decode_rows_are_identified_by_clip(self) -> None:
        rows = [
            {"clip": "video7", "hw_md5": "a", "sw_md5": "a", "equal": True, "hw_sec": 1.0, "sw_sec": 2.0},
            {"clip": "video4", "hw_md5": "b", "sw_md5": "b", "equal": True, "hw_sec": 1.0, "sw_sec": 2.0},
        ]
        merged = merge_records(Path("decode.json"), rows)
        self.assertEqual(sorted(row["clip"] for row in merged), ["video4", "video7"])

    def test_constants_rows_are_identified_by_encoder(self) -> None:
        rows = [
            {"encoder": "hevc_nvenc", "k": 5.8},
            {"encoder": "libx265", "k": 5.7},
        ]
        merged = merge_records(Path("constants.json"), rows)
        self.assertEqual(sorted(row["encoder"] for row in merged), ["hevc_nvenc", "libx265"])

    def test_curve_and_summary_identity_unchanged(self) -> None:
        curve = {"clip": "video7", "encoder": "hevc_nvenc", "variant": "p5", "quality": 22.0}
        summary = {"variant": "p5", "verdict": "ADOPT"}
        self.assertEqual(row_identity(curve), ("video7", "hevc_nvenc", "p5", 22.0))
        self.assertEqual(row_identity(summary), ("p5",))

    def test_resume_merge_keeps_previous_rows_and_overwrites_matching(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp, "decode.json")
            output.write_text(
                json.dumps(
                    [
                        {"clip": "video7", "hw_md5": "old", "sw_md5": "old", "equal": True, "hw_sec": 1.0, "sw_sec": 1.0},
                        {"clip": "video4", "hw_md5": "keep", "sw_md5": "keep", "equal": True, "hw_sec": 1.0, "sw_sec": 1.0},
                    ]
                ),
                encoding="utf-8",
            )
            new_row = {"clip": "video7", "hw_md5": "new", "sw_md5": "new", "equal": True, "hw_sec": 2.0, "sw_sec": 2.0}
            merged = merge_records(output, [new_row])
            by_clip = {row["clip"]: row for row in merged}
            self.assertEqual(len(merged), 2)
            self.assertEqual(by_clip["video7"]["hw_md5"], "new")
            self.assertEqual(by_clip["video4"]["hw_md5"], "keep")


class VariantParseTests(unittest.TestCase):
    """변형 표기 해석"""

    def test_name_only_means_current_arguments(self) -> None:
        self.assertEqual(parse_variant("current=").options, ())

    def test_options_are_sorted(self) -> None:
        variant = parse_variant("p5=-preset=p5,-tune=hq")
        self.assertEqual(variant.name, "p5")
        self.assertEqual(variant.options, (("-preset", "p5"), ("-tune", "hq")))


class CurveRunTests(unittest.TestCase):
    """두 번째 실행은 프로세스를 시작하지 않고 시간 예산 0은 아무것도 시작하지 않음"""

    def test_second_run_starts_no_process(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            runner = FakeRunner()
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            first = run_curve(
                build_tool(directory, runner), encoder="hevc_nvenc", variants=[variant], clips=(clip,)
            )
            first_calls = len(runner.calls)
            self.assertGreater(first_calls, 0)
            self.assertEqual(len(first), 8)
            second = run_curve(
                build_tool(directory, runner), encoder="hevc_nvenc", variants=[variant], clips=(clip,)
            )
            self.assertEqual(len(runner.calls), first_calls)
            self.assertEqual(len(second), 8)

    def test_zero_budget_starts_no_encode(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            runner = FakeRunner()
            tool = build_tool(directory, runner, max_minutes=0.0)
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,))
            self.assertEqual(records, [])
            self.assertEqual([call for call in runner.calls if call[0] != "ffprobe"], [])
            self.assertTrue(tool.stopped)

    def test_no_budget_runs_every_point_however_long_it_takes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            ticks = iter(range(0, 10**9, 10**6))
            tool = build_tool(directory, FakeRunner(), clock=lambda: float(next(ticks)))
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,))
            self.assertFalse(tool.exhausted())
            self.assertFalse(tool.stopped)
            self.assertEqual(len(records), 8)

    def test_budget_stops_before_next_encode_once_elapsed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            now = [0.0]
            tool = build_tool(directory, FakeRunner(), max_minutes=1.0, clock=lambda: now[0])
            self.assertFalse(tool.exhausted())
            now[0] = 60.0
            self.assertTrue(tool.exhausted())
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,))
            self.assertEqual(records, [])
            self.assertTrue(tool.stopped)

    def test_row_holds_section_keys(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            tool = build_tool(directory, FakeRunner())
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(
                tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(22.0,)
            )
            self.assertEqual(
                set(records[0]),
                {
                    "clip", "encoder", "variant", "quality", "kbps", "vmaf", "neg",
                    "vmaf_low5", "xpsnr_y", "ssim", "cambi", "encode_sec", "exit_code", "stderr_tail",
                },
            )


class NoopRunTests(unittest.TestCase):
    """noop이 현행과 MD5를 비교하는지"""

    def test_same_md5_marks_same_as_base(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            tool = build_tool(directory, FakeRunner())
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_noop(tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,))
            self.assertTrue(records)
            self.assertTrue(all(row["same_as_base"] for row in records))
            self.assertEqual(
                set(records[0]),
                {"clip", "encoder", "variant", "quality", "md5", "exit_code", "stderr_tail", "same_as_base"},
            )


class FailureAndResumeTests(unittest.TestCase):
    """실패한 측정은 캐시하지 않고 종료 코드로 알리며, 이어 쓰기가 이전 행을 지우지 않는지"""

    def test_metric_failure_marks_row_and_stays_uncached(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            failing = FakeRunner(metric_failure=True)
            tool = build_tool(directory, failing)
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(
                tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(22.0,)
            )
            self.assertTrue(any(row_failed(row) for row in records))
            self.assertEqual(records[0]["exit_code"], 1)
            self.assertTrue(has_failures(records))
            cached = [key for key in tool.env.cache._data if "curve" in key]
            self.assertEqual(cached, [])
            # - 다시 실행하면 실패한 점을 재시도함
            retry_calls = len(failing.calls)
            run_curve(tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(22.0,))
            self.assertGreater(len(failing.calls), retry_calls)

    def test_row_missing_aux_metric_is_failed(self) -> None:
        row: dict[str, object] = {
            "exit_code": 0, "kbps": 900.0, "vmaf": 90.0, "neg": 85.0,
            "vmaf_low5": 80.0, "xpsnr_y": None, "ssim": 0.97, "cambi": 0.9,
        }
        # - VMAF-NEG만 있으면 성공이 아니라 실패: 보조 지표가 빠진 행을 캐시하면 ADOPT 근거가 사라짐
        self.assertTrue(row_failed(row))
        row["xpsnr_y"] = 37.0
        self.assertFalse(row_failed(row))

    def test_xpsnr_process_failure_marks_row_and_stays_uncached(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            runner = XpsnrControlRunner()
            runner.xpsnr_returncode = 1
            runner.xpsnr_stderr = "Error reinitializing filters"
            tool = build_tool(directory, runner)
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(
                tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(22.0,)
            )
            self.assertTrue(records)
            self.assertTrue(all(row_failed(row) for row in records))
            self.assertEqual(records[0]["exit_code"], measure_policy.EXIT_FAIL)
            # - 실패한 명령의 stderr를 남겨 다음 실행에서 원인을 볼 수 있게 함
            self.assertIn("Error reinitializing filters", records[0]["stderr_tail"])
            self.assertEqual([key for key in tool.env.cache._data if "curve" in key], [])

    def test_xpsnr_without_value_marks_row_and_stays_uncached(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            runner = XpsnrControlRunner()
            # - 종료 코드는 0이지만 XPSNR 값이 없는 출력(지표 누락)도 실패로 봄
            runner.xpsnr_stderr = "Error reinitializing filters"
            tool = build_tool(directory, runner)
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(
                tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(22.0,)
            )
            self.assertTrue(records)
            self.assertTrue(all(row_failed(row) for row in records))
            self.assertIn("xpsnr_y", records[0]["stderr_tail"])
            self.assertIn("Error reinitializing filters", records[0]["stderr_tail"])
            self.assertEqual([key for key in tool.env.cache._data if "curve" in key], [])

    def test_successful_retry_after_xpsnr_failure_is_cached(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            runner = XpsnrControlRunner()
            runner.xpsnr_returncode = 1
            runner.xpsnr_stderr = "Error reinitializing filters"
            tool = build_tool(directory, runner)
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            first = run_curve(
                tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(22.0,)
            )
            self.assertTrue(has_failures(first))
            self.assertEqual([key for key in tool.env.cache._data if "curve" in key], [])
            # - XPSNR이 정상으로 돌아오면 같은 점을 다시 재서 완전한 행을 캐시함
            runner.xpsnr_returncode = 0
            runner.xpsnr_stderr = XPSNR_LINE
            second = run_curve(
                tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(22.0,)
            )
            self.assertFalse(has_failures(second))
            self.assertTrue(all(row["xpsnr_y"] is not None for row in second))
            self.assertNotEqual([key for key in tool.env.cache._data if "curve" in key], [])

    def test_failed_noop_hashes_are_not_equal(self) -> None:
        self.assertIsNone(same_as_base({"md5": None, "exit_code": 1}, {"md5": None, "exit_code": 1}))
        self.assertIsNone(same_as_base({"md5": "abc", "exit_code": 1}, {"md5": "abc", "exit_code": 0}))
        self.assertTrue(same_as_base({"md5": "abc", "exit_code": 0}, {"md5": "abc", "exit_code": 0}))


class MainExitTests(unittest.TestCase):
    """`main`이 실패를 종료 코드 1로 알리고 이어 쓰기가 이전 행을 지우지 않는지"""

    def _run_main(self, directory: Path, runner: FakeRunner, extra: list[str]) -> int:
        with mock.patch.object(measure_policy, "subprocess_runner", runner), mock.patch.object(
            measure_policy, "ffmpeg_version_line", return_value="ffmpeg test"
        ), mock.patch.object(measure_policy.Tool, "_encode_args", FakeTool._encode_args), mock.patch.object(
            measure_policy.Tool, "load", lambda self, path, index: make_facts(path)
        ), mock.patch.object(
            measure_policy.Tool, "reference", lambda self, facts, start, duration: Path(self.env.out_dir, "ref.mkv")
        ):
            return measure_policy.main(
                [
                    "curve",
                    "--clips-dir",
                    str(directory),
                    "--out-dir",
                    str(directory),
                    "--clips",
                    "video7",
                    "--variant",
                    "p5=-preset=p5",
                    *extra,
                ]
            )

    def test_failure_exit_code_is_one(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "video7.mp4").write_bytes(b"0" * 10)
            self.assertEqual(self._run_main(directory, FakeRunner(metric_failure=True), []), measure_policy.EXIT_FAIL)

    def test_success_exit_code_is_zero(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "video7.mp4").write_bytes(b"0" * 10)
            self.assertEqual(self._run_main(directory, FakeRunner(), []), measure_policy.EXIT_OK)

    def test_max_minutes_defaults_to_no_limit(self) -> None:
        args = measure_policy.parse_args(["curve", "--clips-dir", "a", "--out-dir", "b"])
        self.assertIsNone(args.max_minutes)
        given = measure_policy.parse_args(["curve", "--clips-dir", "a", "--out-dir", "b", "--max-minutes", "0"])
        self.assertEqual(given.max_minutes, 0.0)

    def test_resume_keeps_previous_rows_when_budget_zero(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "video7.mp4").write_bytes(b"0" * 10)
            output = directory / "curve.json"
            previous = [
                {"clip": "video7", "encoder": "hevc_nvenc", "variant": "p5", "quality": 22.0, "kbps": 900.0}
            ]
            output.write_text(json.dumps(previous), encoding="utf-8")
            code = self._run_main(directory, FakeRunner(), ["--max-minutes", "0"])
            self.assertEqual(code, measure_policy.EXIT_TIME_LEFT)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), previous)


class CurveExtensionTests(unittest.TestCase):
    """4.2절: 유효점이 4개가 안 되면 34, 38을 차례로 더하는지"""

    def test_valid_point_count_ignores_saturated_points(self) -> None:
        rows = [
            {"kbps": 1000.0, "neg": 82.0},
            {"kbps": 1200.0, "neg": 82.0},
            {"kbps": 1400.0, "neg": 82.0},
            {"kbps": 1600.0, "neg": 82.0},
        ]
        self.assertEqual(valid_point_count(rows), 1)

    def test_curve_measuring_adds_extension_points_when_saturated(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            tool = build_tool(directory, FlatMetricRunner())
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(
                tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(18.0, 22.0)
            )
            qualities = sorted(row["quality"] for row in records if row["variant"] == "p5")
            self.assertEqual(qualities, [18.0, 22.0, 34.0, 38.0])

    def test_curve_measuring_stops_extension_when_four_points_valid(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            tool = build_tool(directory, FakeRunner())
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            records = run_curve(
                tool, encoder="hevc_nvenc", variants=[variant], clips=(clip,), qualities=(18.0, 22.0, 26.0, 30.0)
            )
            qualities = sorted(row["quality"] for row in records if row["variant"] == "p5")
            self.assertEqual(qualities, [18.0, 22.0, 26.0, 30.0])


class FlatMetricRunner(FakeRunner):
    """비트레이트만 오르고 화질이 같은 포화 곡선을 흉내내는 실행기"""

    def vmaf_log(self) -> str:
        return (
            '{"frames": [{"metrics": {"vmaf": 82.0}}, {"metrics": {"vmaf": 82.0}}],'
            ' "pooled_metrics": {"vmaf": {"mean": 82.0}, "neg": {"mean": 82.0},'
            ' "cambi": {"mean": 0.9}, "float_ssim": {"mean": 0.97}}}'
        )


class SummaryTests(unittest.TestCase):
    """curve 캐시 행에서 판정 요약 키를 만드는지"""

    def test_summary_reads_cache_without_process(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            tune = directory / "video7.mp4"
            tune.write_bytes(b"0" * 10)
            holdout = directory / "video15.mp4"
            holdout.write_bytes(b"0" * 10)
            runner = FakeRunner()
            tool = build_tool(directory, runner)
            base = Variant("current", ())
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            qualities = (18.0, 22.0, 26.0, 30.0)
            for path in (tune, holdout):
                for quality in qualities:
                    base_row = {"kbps": 1000.0 + quality, "neg": 80.0 + quality / 10, "encode_sec": 1.0}
                    cand_row = {"kbps": (1000.0 + quality) * 0.9, "neg": 80.0 + quality / 10, "encode_sec": 1.2}
                    tool.env.cache.put(tool.key(path, "hevc_nvenc", quality, base.options, "curve"), base_row)
                    tool.env.cache.put(tool.key(path, "hevc_nvenc", quality, variant.options, "curve"), cand_row)
            runner.calls.clear()
            records = run_summary(
                tool,
                encoder="hevc_nvenc",
                variants=[variant],
                clips_tune=(tune,),
                clips_holdout=(holdout,),
                qualities=qualities,
            )
            self.assertEqual(runner.calls, [])
            self.assertEqual(len(records), 1)
            self.assertEqual(
                set(records[0]),
                {"variant", "per_clip", "median_bd_rate", "worst", "time_ratio", "verdict", "reason"},
            )
            self.assertLess(records[0]["median_bd_rate"], -3.0)
            self.assertEqual(records[0]["verdict"], "ADOPT")

    def _fill_curve(self, tool: Tool, path: Path, base: Variant, variant: Variant, qualities: Sequence[float]) -> None:
        for quality in qualities:
            base_row = {"kbps": 1000.0 + quality, "neg": 80.0 + quality / 10, "encode_sec": 1.0}
            cand_row = {"kbps": (1000.0 + quality) * 0.9, "neg": 80.0 + quality / 10, "encode_sec": 1.2}
            tool.env.cache.put(tool.key(path, "hevc_nvenc", quality, base.options, "curve"), base_row)
            tool.env.cache.put(tool.key(path, "hevc_nvenc", quality, variant.options, "curve"), cand_row)

    def test_missing_assigned_clips_cannot_become_adopt(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            present = directory / "video7.mp4"
            present.write_bytes(b"0" * 10)
            tool = build_tool(directory, FakeRunner())
            base = Variant("current", ())
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            qualities = (18.0, 22.0, 26.0, 30.0)
            self._fill_curve(tool, present, base, variant, qualities)
            # - 배정 11개 중 1개만 측정: 명시 배정(11)을 넘기면 ADOPT가 아니라 KEEP
            records = run_summary(
                tool,
                encoder="hevc_nvenc",
                variants=[variant],
                clips_tune=(present,),
                clips_holdout=(),
                qualities=qualities,
                tune_allocated=len(measure_policy.TUNE_CLIPS),
            )
            self.assertEqual(records[0]["verdict"], "KEEP")
            self.assertEqual(records[0]["reason"], "sample-shortage")

    def test_explicit_clips_use_requested_allocation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            present = directory / "video7.mp4"
            present.write_bytes(b"0" * 10)
            tool = build_tool(directory, FakeRunner())
            base = Variant("current", ())
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            self._fill_curve(tool, present, base, variant, (18.0, 22.0, 26.0, 30.0))
            # - 사용자가 video7 하나만 요청했으면 분모도 1이라 ADOPT
            records = run_summary(
                tool,
                encoder="hevc_nvenc",
                variants=[variant],
                clips_tune=(present,),
                clips_holdout=(),
                tune_allocated=measure_policy.tune_allocation(("video7",)),
            )
            self.assertEqual(records[0]["verdict"], "ADOPT")


class AllocationTests(unittest.TestCase):
    """커버리지 분모가 4.1절 배정과 `--clips` 요청을 따르는지"""

    def test_default_allocation_is_full_tune_set(self) -> None:
        self.assertEqual(measure_policy.tune_allocation(()), len(measure_policy.TUNE_CLIPS))

    def test_assigned_prefix_counts_missing_files(self) -> None:
        self.assertEqual(measure_policy.tune_allocation(("video7",)), 1)
        self.assertEqual(measure_policy.tune_allocation(("video7", "video9")), 2)
        # - 파일 이름 접두사이므로 video1은 video1, video10, video13, video14, video16, video17을 가리킴
        self.assertEqual(measure_policy.tune_allocation(("video1",)), 6)
        self.assertEqual(measure_policy.tune_allocation(("video1_4k24",)), 1)

    def test_unassigned_prefix_counts_as_one_clip(self) -> None:
        self.assertEqual(measure_policy.tune_allocation(("custom_clip",)), 1)


class SummaryExtensionTests(unittest.TestCase):
    """4.2절: 현행과 후보가 각자 부족한 만큼 34, 38을 읽는지"""

    def _put(self, tool: Tool, path: Path, variant: Variant, quality: float, kbps: float, neg: float, seconds: float) -> None:
        row = {"quality": quality, "kbps": kbps, "neg": neg, "encode_sec": seconds}
        tool.env.cache.put(tool.key(path, "hevc_nvenc", quality, variant.options, "curve"), row)

    def _populate_base(self, tool: Tool, path: Path, base: Variant) -> None:
        # - 현행은 26, 30에서 화질이 눌려 유효점이 2개뿐이라 34, 38이 있어야 4점이 됨
        for quality, kbps, neg in ((18.0, 700.0, 78.0), (22.0, 900.0, 82.0), (26.0, 1100.0, 82.0), (30.0, 1300.0, 82.0)):
            self._put(tool, path, base, quality, kbps, neg, 1.0)
        self._put(tool, path, base, 34.0, 2000.0, 90.0, 1.0)
        self._put(tool, path, base, 38.0, 5000.0, 97.0, 1.0)

    def test_baseline_needing_extensions_reads_them_when_candidate_has_four(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            path = directory / "video7.mp4"
            path.write_bytes(b"0" * 10)
            tool = build_tool(directory, FakeRunner())
            base = Variant("current", ())
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            self._populate_base(tool, path, base)
            # - 후보는 격자 4점이 모두 유효: 옛 코드는 여기서 멈춰 현행 34, 38을 읽지 않았음
            for quality, kbps, neg in ((18.0, 630.0, 78.0), (22.0, 810.0, 82.0), (26.0, 1040.0, 86.0), (30.0, 1300.0, 90.0)):
                self._put(tool, path, variant, quality, kbps, neg, 2.0)
            row = measure_policy.summarize_variant(tool, path, "hevc_nvenc", variant, base, (18.0, 22.0, 26.0, 30.0))
            self.assertIsNotNone(row["bd_rate"])
            self.assertAlmostEqual(row["base_seconds"], 6.0, places=6)
            self.assertAlmostEqual(row["candidate_seconds"], 8.0, places=6)
            self.assertEqual(row["measured"], 4)

    def test_candidate_needing_extensions_reads_them_when_baseline_has_four(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            path = directory / "video7.mp4"
            path.write_bytes(b"0" * 10)
            tool = build_tool(directory, FakeRunner())
            base = Variant("current", ())
            variant = Variant("p5", (("-preset:v:0", "p5"),))
            for quality, kbps, neg in ((18.0, 700.0, 78.0), (22.0, 900.0, 82.0), (26.0, 1100.0, 86.0), (30.0, 1300.0, 90.0)):
                self._put(tool, path, base, quality, kbps, neg, 1.0)
            for quality, kbps, neg in ((18.0, 630.0, 78.0), (22.0, 810.0, 82.0), (26.0, 990.0, 82.0), (30.0, 1170.0, 82.0)):
                self._put(tool, path, variant, quality, kbps, neg, 2.0)
            self._put(tool, path, variant, 34.0, 1800.0, 90.0, 2.0)
            self._put(tool, path, variant, 38.0, 4500.0, 97.0, 2.0)
            row = measure_policy.summarize_variant(tool, path, "hevc_nvenc", variant, base, (18.0, 22.0, 26.0, 30.0))
            self.assertIsNotNone(row["bd_rate"])
            self.assertEqual(row["measured"], 6)
            self.assertAlmostEqual(row["candidate_seconds"], 12.0, places=6)
            self.assertAlmostEqual(row["base_seconds"], 4.0, places=6)


class SyntheticGeometryTests(unittest.TestCase):
    """축소 변형과 10비트 원본에서 지표가 같은 크기와 정밀도로 도는지(짧은 합성 픽스처)"""

    def setUp(self) -> None:
        if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
            self.skipTest("ffmpeg/ffprobe가 없어 실제 지표 실행을 건너뜀")
        self._temp = tempfile.TemporaryDirectory()
        self.directory = Path(self._temp.name)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def _make_clip(self, name: str, size: str, pix_fmt: str) -> Path:
        """짧은 합성 원본(0.5초, 테스트 패턴)"""
        path = self.directory / name
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi",
                "-i", f"testsrc2=size={size}:rate=24:duration=0.5",
                "-pix_fmt", pix_fmt, "-c:v", "libx264", "-crf", "18", str(path),
            ],
            check=True,
        )
        return path

    def _distort(self, source: Path, name: str, size: str, pix_fmt: str) -> Path:
        """축소/재인코딩한 왜곡 스트림"""
        path = self.directory / name
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y", "-i", str(source),
                "-vf", f"scale={size}:flags=bicubic", "-pix_fmt", pix_fmt,
                "-c:v", "libx264", "-crf", "28", str(path),
            ],
            check=True,
        )
        return path

    def _tool(self) -> Tool:
        env = Env(clips_dir=self.directory, out_dir=self.directory, ffmpeg="ffmpeg", ffprobe="ffprobe")
        return Tool(env, runner=measure_policy.subprocess_runner, ffmpeg_version="ffmpeg test")

    def test_downscaled_variant_gets_metrics_at_reference_geometry(self) -> None:
        source = self._make_clip("src8.mp4", "320x180", "yuv420p")
        distorted = self._distort(source, "dist8.mp4", "160x90", "yuv420p")
        facts = make_sized_facts(source, width=320, height=180, ten_bit=False)
        metrics, ok, detail = measure_policy.measure_curve_metrics(self._tool(), distorted, source, facts)
        self.assertTrue(ok, detail)
        self.assertIsNotNone(metrics.neg)
        self.assertIsNotNone(metrics.xpsnr_y)

    def test_ten_bit_variant_compares_at_ten_bit_precision(self) -> None:
        source = self._make_clip("src10.mp4", "320x180", "yuv420p10le")
        distorted = self._distort(source, "dist10.mp4", "160x90", "yuv420p10le")
        facts = make_sized_facts(source, width=320, height=180, ten_bit=True)
        metrics, ok, detail = measure_policy.measure_curve_metrics(self._tool(), distorted, source, facts)
        self.assertTrue(ok, detail)
        self.assertIsNotNone(metrics.neg)
        self.assertIsNotNone(metrics.vmaf)

    def test_mismatched_geometry_without_alignment_fails(self) -> None:
        # - 같은 픽스처에서 크기 맞춤 없이 돌리면 libvmaf가 실패함을 확인(회귀의 근거)
        source = self._make_clip("src_bad.mp4", "320x180", "yuv420p")
        distorted = self._distort(source, "dist_bad.mp4", "160x90", "yuv420p")
        result = self._tool().run(
            [
                "ffmpeg", "-hide_banner", "-nostdin", "-y", "-i", str(distorted), "-i", str(source),
                "-lavfi", metric_filter("vmaf_v0.6.1", "bad.json"), "-f", "null", "-",
            ]
        )
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()

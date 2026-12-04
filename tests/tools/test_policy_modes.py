"""정책 측정 도구의 나머지 하위 명령 검증: 변형 인자, 결과 행 키, 캐시 공유

- 실제 FFmpeg를 시작하지 않고 가짜 실행기로 파일만 만들거나 명령 출력을 돌려줌
- `curve`와 명령별 캐시 키(purpose)가 겹치지 않아 같은 변형이 섞이지 않는지 함께 봄
"""

import json
import re
import tempfile
import time
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

from scripts import measure_policy, policy_modes
from scripts.frame_analysis_common import ClipFacts, Env
from scripts.measure_5d_quality import SEGMENT_SEC
from scripts.measure_policy import RunResult, Tool
from scripts.policy_cache import CACHE_SCHEMA
from scripts.policy_modes import CURVE_KEYS

from src.core.encode.stream_layout import KIND_VIDEO, StreamInfo, StreamLayout
from src.core.encoder_specs import resolve_level_cap_kbps
from src.core.evaluation.quality_metrics import calc_optimal_pair
from src.core.evaluation.size_estimator import estimate_after_size_mb, estimate_video_stream_mb
from src.core.models import VideoProps
from src.core.quality_target import corrected_target_kbps, general_maxrate_kbps
from src.core.resolution_tiers import RESOLUTION_TIER_BY_KEY

DURATION_SEC: float = 20.0
FPS: float = 30.0
TIMESTAMP_RE: re.Pattern[str] = re.compile(r"q([0-9.]+)")
ENCODED_QUALITY_RE: re.Pattern[str] = re.compile(r"_q([0-9.]+)\.mp4$")
KEYFRAME_TIMES: str = "0.000000,K\n1.000000,_\n2.000000,K\n2.500000,_\n4.500000,K\n"
XPSNR_LINE: str = "[Parsed_xpsnr_2 @ 000001] XPSNR  y: 37.0957  u: 35.1426  v: 35.2600  (minimum: 35.1426)\n"
# - ffprobe `stream=extradata -show_data` 16진 덤프. hvcC 첫 두 바이트 01(버전) 01(profile/tier)이라 main 티어
MAIN_EXTRADATA: str = (
    "extradata=\n"
    "00000000: 0101 6000 0000 9000 0000 0000 3cf0 00fc  ..`.........<...\n"
    "00000010: fdf8 f800 000f 0420 0001 0018 4001 0c01  ....... ....@...\n"
)
# - 두 번째 바이트 21은 general_tier_flag 1(high 티어)
HIGH_EXTRADATA: str = (
    "extradata=\n"
    "00000000: 0121 6000 0000 9000 0000 0000 3cf0 00fc  .!`.........<...\n"
    "00000010: fdf8 f800 000f 0420 0001 0018 4001 0c01  ....... ....@...\n"
)


def make_facts(path: Path, *, fps: float = FPS, keyframe_interval: float | None = 2.0) -> ClipFacts:
    """ffprobe 없이 만든 클립 정보(용량 모델과 gop 프레임 수 계산용)"""
    props = VideoProps(
        filename=path.name,
        width=1920,
        height=1080,
        rotate_type=0,
        fps=fps,
        vid_kbps=5000,
        aud_kbps=128,
        vid_size_MB=10.0,
        duration=DURATION_SEC,
        codec="hevc",
        keyframe_interval=keyframe_interval,
    )
    video = StreamInfo(index=0, kind=KIND_VIDEO, codec_name="hevc", pix_fmt="yuv420p", bits_per_raw_sample=8)
    return ClipFacts(index=0, path=path, props=props, layout=StreamLayout(streams=(video,)))


def make_cover_facts(path: Path) -> ClipFacts:
    """커버 아트(첨부 이미지)가 첫 영상 스트림이고 실제 영상이 그 뒤에 있는 클립 정보"""
    base = make_facts(path)
    cover = StreamInfo(index=0, kind=KIND_VIDEO, codec_name="mjpeg", is_attached_pic=True)
    video = StreamInfo(index=1, kind=KIND_VIDEO, codec_name="hevc", pix_fmt="yuv420p", bits_per_raw_sample=8)
    return ClipFacts(index=base.index, path=base.path, props=base.props, layout=StreamLayout(streams=(cover, video)))


class FakeRunner:
    """인코딩 결과 파일과 명령별 출력을 돌려주는 가짜 실행기

    - 인코딩 파일 이름의 품질값으로 패킷 크기를 정해 K와 크기 계수를 계산할 수 있게 함
    - 마지막 인코딩 파일 이름을 기억해 `packet=size` 조회에 같은 값을 돌려줌
    """

    def __init__(self, *, packets: str | None = None, extradata: str = MAIN_EXTRADATA, fail_encode: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.packets: str | None = packets
        self.extradata: str = extradata
        self.fail_encode: bool = fail_encode
        self.last_name: str = ""
        self.encodes: int = 0

    def __call__(self, args: list[str], work_dir: Path) -> RunResult:
        self.calls.append(args)
        if args[0] == "ffprobe":
            return self._probe(args)
        if args[0] == "ffmpeg":
            return self._ffmpeg(args, work_dir)
        self.encodes += 1
        if self.fail_encode:
            return RunResult(1, "", "encoder failed", 1.0)
        Path(args[0]).write_bytes(b"0" * 64)
        self.last_name = Path(args[0]).name
        return RunResult(0, "", "", 1.0)

    def _probe(self, args: list[str]) -> RunResult:
        if "format=duration" in args:
            return RunResult(0, f"{DURATION_SEC}\n", "", 0.1)
        if "packet=size" in args:
            return RunResult(0, self.packets or f"{self.packet_size()}\n", "", 0.1)
        if "packet=pts_time,flags" in args:
            return RunResult(0, KEYFRAME_TIMES, "", 0.1)
        if "stream=codec_name,level" in args:
            return RunResult(0, "hevc\n153\n", "", 0.1)
        if "stream=extradata" in args:
            return RunResult(0, self.extradata, "", 0.1)
        return RunResult(1, "", "unknown probe", 0.1)

    def packet_size(self) -> int:
        """인코딩 품질값에 따라 줄어드는 패킷 합(품질값이 커지면 작아짐)"""
        match = ENCODED_QUALITY_RE.search(self.last_name)
        quality = float(match.group(1)) if match else 22.0
        return round(10_000_000 * 2.0 ** (-quality / 5.8))

    def _ffmpeg(self, args: list[str], work_dir: Path) -> RunResult:
        joined = " ".join(args)
        if "libvmaf" in joined:
            Path(work_dir, measure_policy.LOG_NAME_CURVE).write_text(self.vmaf_log(), encoding="utf-8")
            return RunResult(0, "", "", 0.2)
        if "xpsnr" in joined:
            return RunResult(0, "", XPSNR_LINE, 0.2)
        if "md5" in args:
            return RunResult(0, "MD5=deadbeef\n", "", 0.3)
        return RunResult(0, "", "", 0.1)

    def vmaf_log(self) -> str:
        """인코딩 횟수에 따라 좋아지는 libvmaf 로그"""
        neg = 70.0 + 5.0 * self.encodes
        return (
            f'{{"frames": [{{"metrics": {{"vmaf": {neg:.1f}}}}}, {{"metrics": {{"vmaf": {neg + 1.0:.1f}}}}}],'
            f' "pooled_metrics": {{"vmaf": {{"mean": {neg + 0.5:.1f}}}, "neg": {{"mean": {neg:.1f}}},'
            ' "cambi": {"mean": 0.9}, "float_ssim": {"mean": 0.97}}}'
        )


class RecordingTool(Tool):
    """계획 빌더 대신 출력 경로만 넘기고 (인코더, 품질값, 변형 옵션)을 기록하는 도구"""

    def __init__(self, env: Env, *, record: list[tuple[str, float, tuple[tuple[str, str], ...]]], **kwargs: object) -> None:
        super().__init__(env, **kwargs)  # type: ignore[arg-type]
        self._record: list[tuple[str, float, tuple[tuple[str, str], ...]]] = record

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
        self._record.append((encoder, quality, tuple(options)))
        return [str(out_path), f"start={start_sec}", f"duration={duration_sec}"]


def build_tool(
    out_dir: Path,
    runner: FakeRunner,
    *,
    fps: float = FPS,
    record: list[tuple[str, float, tuple[tuple[str, str], ...]]] | None = None,
) -> RecordingTool:
    """임시 클립과 가짜 실행기로 도구 구성(기준 구간과 클립 로드는 대체)"""
    env = Env(clips_dir=out_dir, out_dir=out_dir, ffmpeg="ffmpeg", ffprobe="ffprobe")
    return RecordingTool(
        env,
        runner=runner,
        ffmpeg_version="ffmpeg version test",
        max_minutes=None,
        clock=time.monotonic,
        reference_provider=lambda facts, start, duration: out_dir / "ref.mkv",
        load_clip=lambda path, index: make_facts(path, fps=fps),
        record=[] if record is None else record,
    )


def real_tool(out_dir: Path) -> Tool:
    """제품 계획 빌더를 그대로 쓰는 도구(제품 인자 검증용)"""
    env = Env(clips_dir=out_dir, out_dir=out_dir, ffmpeg="ffmpeg", ffprobe="ffprobe")
    return Tool(env, runner=FakeRunner(), ffmpeg_version="ffmpeg version test", max_minutes=None)


def make_clip(directory: Path, name: str = "video7.mp4") -> Path:
    """임시 폴더에 만든 빈 클립 파일"""
    path = directory / name
    path.write_bytes(b"0" * 10)
    return path


class GopTests(unittest.TestCase):
    """4.4절 gop: `-g` 값과 결과 행 키, 최대 키프레임 간격"""

    def test_variant_sets_one_and_two_second_gop(self) -> None:
        rows = policy_modes.gop_variants(30.0)
        self.assertEqual([row.gop_sec for row in rows], [1.0, 2.0])
        self.assertEqual([dict(row.variant.options)["-g"] for row in rows], ["30", "60"])

    def test_gop_frames_rounds_and_keeps_minimum_one(self) -> None:
        self.assertEqual(policy_modes.gop_frames(23.976, 1.0), 24)
        self.assertEqual(policy_modes.gop_frames(0.5, 1.0), 1)

    def test_row_keys_follow_spec_and_gap_is_measured(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            record: list[tuple[str, float, tuple[tuple[str, str], ...]]] = []
            tool = build_tool(directory, FakeRunner(), record=record)
            records = policy_modes.run_gop(tool, encoder="hevc_nvenc", clips=(clip,))
            self.assertEqual(len(records), 2)
            # - 4.4절 gop 키를 모두 담고, 실패 판정과 이어 쓰기를 위해 곡선 키도 함께 남김
            self.assertLessEqual(
                {"clip", "gop_sec", "kbps", "neg", "max_keyframe_gap_sec"}, set(records[0])
            )
            self.assertEqual([row["gop_sec"] for row in records], [1.0, 2.0])
            # - 키프레임 시각 0, 2, 4.5의 최대 간격은 2.5초
            self.assertAlmostEqual(records[0]["max_keyframe_gap_sec"], 2.5, places=3)
            self.assertEqual([options for _e, _q, options in record], [(("-g", "30"),), (("-g", "60"),)])

    def test_keyframe_gap_needs_two_keyframes(self) -> None:
        self.assertIsNone(policy_modes.max_keyframe_gap([(0.0, True), (1.0, False)]))


class TenbitTests(unittest.TestCase):
    """4.4절 tenbit: 8비트 원본의 8비트/10비트 인코딩과 지표 10비트 비교"""

    def test_variant_pixel_format_follows_encoder_family(self) -> None:
        gpu = {row.variant.name: dict(row.variant.options)["-pix_fmt"] for row in policy_modes.tenbit_variants("hevc_nvenc")}
        cpu = {row.variant.name: dict(row.variant.options)["-pix_fmt"] for row in policy_modes.tenbit_variants("libx265")}
        self.assertEqual(gpu["8bit"], "yuv420p")
        self.assertEqual(gpu["10bit"], "p010le")
        self.assertEqual(cpu["10bit"], "yuv420p10le")

    def test_ten_bit_variant_adds_profiled_when_spec_has_one(self) -> None:
        rows = {row.variant.name: dict(row.variant.options) for row in policy_modes.tenbit_variants("hevc_nvenc")}
        self.assertEqual(rows["10bit"]["-profile"], "main10")
        self.assertNotIn("-profile", rows["8bit"])

    def test_row_keys_add_pix_fmt_to_curve_keys(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            record: list[tuple[str, float, tuple[tuple[str, str], ...]]] = []
            runner = FakeRunner()
            tool = build_tool(directory, runner, record=record)
            records = policy_modes.run_tenbit(tool, encoder="hevc_nvenc", clips=(clip,))
            self.assertTrue(records)
            self.assertEqual(set(records[0]), {*CURVE_KEYS, "pix_fmt"})
            self.assertEqual({row["pix_fmt"] for row in records}, {"yuv420p", "p010le"})
            # - 8비트 출력도 10비트 정밀도로 맞춰 지표를 잼
            metric_calls = [call for call in runner.calls if "libvmaf" in " ".join(call)]
            self.assertTrue(metric_calls)
            self.assertIn("format=yuv420p10le", " ".join(metric_calls[0]))


class LevelTests(unittest.TestCase):
    """4.4절 level: 현행과 `-maxrate` 3안, 코딩 레벨/티어 열"""

    def test_variants_cover_current_and_three_maxrates(self) -> None:
        rows = policy_modes.level_variants()
        self.assertEqual([row.variant.name for row in rows], ["current", "60M", "80M", "120M"])
        self.assertEqual(
            [dict(row.variant.options).get("-maxrate") for row in rows],
            [None, "60000k", "80000k", "120000k"],
        )

    def test_row_keys_add_level_columns(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            records = policy_modes.run_level(tool, encoder="hevc_nvenc", clips=(clip,))
            self.assertEqual(len(records), 4)
            self.assertEqual(
                set(records[0]),
                {*CURVE_KEYS, "maxrate_kbps", "level", "tier", "avg_over_maxrate"},
            )
            self.assertEqual(records[0]["maxrate_kbps"], None)
            self.assertEqual(records[1]["maxrate_kbps"], 60_000)
            self.assertEqual(records[0]["level"], "5.1")
            self.assertEqual(records[0]["tier"], "main")
            self.assertIsNone(records[0]["avg_over_maxrate"])
            self.assertIsNotNone(records[1]["avg_over_maxrate"])

    def test_failed_point_keeps_row_with_null_level_columns(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner(fail_encode=True))
            records = policy_modes.run_level(tool, encoder="hevc_nvenc", clips=(clip,))
            # - extra 콜백을 부르지 않은 실패 점도 예외 없이 행을 남김
            self.assertEqual(len(records), 4)
            self.assertIsNone(records[0]["level"])
            self.assertIsNone(records[0]["tier"])
            self.assertEqual(records[0]["exit_code"], 1)
            self.assertEqual(records[1]["maxrate_kbps"], 60_000)

    def test_tier_reads_hvc_config_tier_bit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            main_tool = build_tool(directory, FakeRunner())
            high_tool = build_tool(directory, FakeRunner(extradata=HIGH_EXTRADATA))
            self.assertEqual(policy_modes.probe_tier(main_tool, clip), "main")
            self.assertEqual(policy_modes.probe_tier(high_tool, clip), "high")

    def test_tier_is_none_without_hevc_config_header(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner(extradata="extradata=\n"))
            self.assertIsNone(policy_modes.probe_tier(tool, clip))

    def test_tier_reads_header_even_when_trace_log_would_be_truncated(self) -> None:
        # - 실제 파일의 trace 로그는 30만 자가 넘어 실행기 보관 한도(4000자)를 넘김. extradata 덤프는 첫 줄에 헤더를 담음
        long_dump = HIGH_EXTRADATA + "".join(
            f"{offset:08x}: 0000 0000 0000 0000 0000 0000 0000 0000  ................\n"
            for offset in range(0x20, 0x4000, 0x10)
        )
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner(extradata=long_dump))
            self.assertEqual(policy_modes.probe_tier(tool, clip), "high")

    def test_average_over_maxrate_needs_both_values(self) -> None:
        self.assertIsNone(policy_modes.average_over_maxrate(1200.0, None))
        self.assertIsNone(policy_modes.average_over_maxrate(None, 60_000))
        self.assertAlmostEqual(policy_modes.average_over_maxrate(90_000.0, 60_000) or 0.0, 1.5, places=3)

        self.assertAlmostEqual(
            policy_modes.max_keyframe_gap([(0.0, True), (1.0, False), (2.0, True)]) or 0.0, 2.0, places=3
        )

    def test_packet_times_skips_unparsable_lines(self) -> None:
        entries = policy_modes.parse_packet_times("0.0,K\n\nbad,line\n1.5,_\n")
        self.assertEqual(entries, [(0.0, True), (1.5, False)])



class ScaleTests(unittest.TestCase):
    """4.4절 scale: 스케일러 3안, accurate_rnd, 연속 배율, 최대 비트레이트 3안"""

    def test_scale_expression_appends_accurate_rnd(self) -> None:
        self.assertEqual(policy_modes.scale_expression(1920, 1080, "bicubic"), "scale=1920:1080:flags=bicubic")
        self.assertEqual(
            policy_modes.scale_expression(1920, 1080, "bicubic+accurate_rnd"),
            "scale=1920:1080:flags=bicubic+accurate_rnd",
        )

    def test_variants_include_scalers_accurate_and_maxrate_rules(self) -> None:
        facts = make_facts(Path("video4.mp4"))
        config = policy_modes.config_for("hevc_nvenc")
        rows = policy_modes.scale_variants(facts, config, "hevc_nvenc")
        names = [row.variant.name for row in rows]
        self.assertIn("scale_bicubic", names)
        self.assertIn("scale_lanczos", names)
        self.assertIn("scale_spline", names)
        self.assertIn("scale_bicubic+accurate_rnd", names)
        self.assertEqual(
            {row.maxrate_rule for row in rows if row.variant.name.startswith("maxrate_")},
            {"current", "tier", "formula"},
        )

    def test_maxrate_targets_are_computed_from_output_size(self) -> None:
        facts = make_4k_facts(Path("video10.mp4"))
        config = policy_modes.config_for("libx265")
        rules = policy_modes.maxrate_rules(facts, config, "libx265")
        # - 제품과 같이 1080p 출력 속성으로 최적 비트레이트를 계산(원본 4K 속성이면 대상이 더 큼)
        fit = policy_modes.calc_scaled_dimensions(3840, 2160, RESOLUTION_TIER_BY_KEY["1080p"])
        self.assertEqual(fit, (1920, 1080))
        _src, target = calc_optimal_pair(policy_modes.output_props(facts, fit), config)
        expected_formula = general_maxrate_kbps(corrected_target_kbps(float(target), "libx265"), None)
        expected_current = general_maxrate_kbps(
            corrected_target_kbps(float(target), "libx265"), RESOLUTION_TIER_BY_KEY["1080p"].max_bitrate_kbps
        )
        self.assertEqual(rules["formula"], expected_formula)
        self.assertEqual(rules["current"], expected_current)
        # - 3840x2160 원본을 1920x1080으로 줄이면 일반화 식 상한은 9000kbps
        self.assertEqual(rules["formula"], 9000)
        self.assertLess(rules["formula"], general_maxrate_kbps(
            corrected_target_kbps(float(calc_optimal_pair(facts.props, config)[1]), "libx265"), None
        ))

    def test_maxrate_variant_args_carry_product_cap_and_bufsize(self) -> None:
        facts = make_4k_facts(Path("video10.mp4"))
        config = policy_modes.config_for("libx265")
        rules = policy_modes.maxrate_rules(facts, config, "libx265")
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            tool = real_tool(directory)
            options = (
                ("-filter", policy_modes.scale_expression(1920, 1080, "bicubic")),
                ("-maxrate", f"{rules['formula']}k"),
            )
            args = tool._encode_args(facts, "libx265", 22.0, options, directory / "o.mp4")
            self.assertEqual(args[args.index("-maxrate:v:0") + 1], f"{rules['formula']}k")
            # - CPU 인코더는 제품과 같이 최대 비트레이트의 2배 bufsize가 붙음
            self.assertEqual(args[args.index("-bufsize:v:0") + 1], f"{rules['formula'] * 2}k")

    def test_nvenc_maxrate_variant_has_no_bufsize(self) -> None:
        facts = make_4k_facts(Path("video10.mp4"))
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            tool = real_tool(directory)
            args = tool._encode_args(facts, "hevc_nvenc", 22.0, (("-maxrate", "9000k"),), directory / "o.mp4")
            self.assertEqual(args[args.index("-maxrate:v:0") + 1], "9000k")
            self.assertNotIn("-bufsize:v:0", args)

    def test_row_keys_add_output_size_scaler_and_rule(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            # - 4K 원본이라 1080p 축소 변형이 만들어짐
            clip = make_clip(directory, "video4.mp4")
            record: list[tuple[str, float, tuple[tuple[str, str], ...]]] = []
            tool = build_tool(directory, FakeRunner(), record=record)
            tool._load_clip = lambda path, index: make_4k_facts(path)
            records = policy_modes.run_scale(tool, encoder="hevc_nvenc", clips=(clip,))
            self.assertTrue(records)
            self.assertEqual(set(records[0]), {*CURVE_KEYS, "output_size", "scaler", "maxrate_rule"})
            self.assertEqual(records[0]["output_size"], [1920, 1080])
            self.assertEqual(records[0]["scaler"], "bicubic")
            self.assertEqual(records[0]["maxrate_rule"], "current")


class DecodeTests(unittest.TestCase):
    """4.4절 decode: 하드웨어/소프트웨어 디코딩 화소 MD5 일치와 시간"""

    def test_decode_args_toggle_hwaccel(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            path = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            hw = policy_modes.decode_args(tool, path, hardware=True)
            sw = policy_modes.decode_args(tool, path, hardware=False)
            self.assertIn("-hwaccel", hw)
            self.assertNotIn("-hwaccel", sw)
            self.assertEqual(hw[hw.index("-f") + 1], "md5")

    def test_decode_args_use_ten_bit_pixel_format(self) -> None:
        # - 4.2절 디코더 일치 명령은 양쪽을 yuv420p10le로 맞춤(10비트 표본의 하위 비트 보존)
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            path = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            for hardware in (True, False):
                args = policy_modes.decode_args(tool, path, hardware=hardware)
                self.assertEqual(args[args.index("-pix_fmt") + 1], "yuv420p10le")

    def test_decode_args_pick_the_primary_video_stream(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            path = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            args = policy_modes.decode_args(tool, path, hardware=False, video_index=1)
            self.assertEqual(args[args.index("-map") + 1], "0:1")

    def test_decode_run_maps_real_video_when_cover_art_comes_first(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            runner = FakeRunner()
            tool = build_tool(directory, runner)
            # - 커버 아트(v:0)가 앞에 있는 클립 정보를 돌려주도록 클립 로드를 바꿈
            tool._load_clip = lambda _path, _index: make_cover_facts(clip)
            policy_modes.run_decode(tool, clips=(clip,))
            md5_calls = [call for call in runner.calls if "md5" in call]
            self.assertEqual(len(md5_calls), 2)
            self.assertTrue(all(call[call.index("-map") + 1] == "0:1" for call in md5_calls))

    def test_row_keys_and_equal_flag(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            records = policy_modes.run_decode(tool, clips=(clip,))
            self.assertEqual(len(records), 1)
            self.assertEqual(set(records[0]), {"clip", "hw_md5", "sw_md5", "equal", "hw_sec", "sw_sec"})
            self.assertTrue(records[0]["equal"])
            self.assertEqual(records[0]["hw_md5"], "deadbeef")

    def test_decode_failure_leaves_md5_none(self) -> None:
        class FailingRunner(FakeRunner):
            def _ffmpeg(self, args: list[str], work_dir: Path) -> RunResult:
                if "md5" in args:
                    return RunResult(1, "", "boom", 0.1)
                return super()._ffmpeg(args, work_dir)

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FailingRunner())
            records = policy_modes.run_decode(tool, clips=(clip,))
            self.assertIsNone(records[0]["hw_md5"])
            self.assertIsNone(records[0]["equal"])

    def test_missing_hardware_md5_is_a_failure(self) -> None:
        class HardwareMissingRunner(FakeRunner):
            def _ffmpeg(self, args: list[str], work_dir: Path) -> RunResult:
                if "md5" in args and "-hwaccel" in args:
                    return RunResult(1, "", "no hw decoder", 0.1)
                return super()._ffmpeg(args, work_dir)

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, HardwareMissingRunner())
            records = policy_modes.run_decode(tool, clips=(clip,))
            self.assertTrue(measure_policy.row_failed(records[0]))

    def test_unequal_md5_is_a_measured_mismatch_not_a_failure(self) -> None:
        class DifferingRunner(FakeRunner):
            def _ffmpeg(self, args: list[str], work_dir: Path) -> RunResult:
                if "md5" in args:
                    digest = "hwmismatch" if "-hwaccel" in args else "swdigest"
                    return RunResult(0, f"MD5={digest}\n", "", 0.1)
                return super()._ffmpeg(args, work_dir)

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, DifferingRunner())
            records = policy_modes.run_decode(tool, clips=(clip,))
            self.assertFalse(records[0]["equal"])
            self.assertFalse(measure_policy.row_failed(records[0]))
            self.assertFalse(measure_policy.has_failures(records))

    def test_exhausted_budget_stops_before_any_decode(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            runner = FakeRunner()
            tool = build_tool(directory, runner)
            tool._deadline = time.monotonic() - 1.0
            records = policy_modes.run_decode(tool, clips=(clip,))
            self.assertEqual(records, [])
            self.assertTrue(tool.stopped)
            self.assertEqual([call for call in runner.calls if "md5" in call], [])

    def test_exhausted_budget_after_budget_zero_starts_no_hardware_decode(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            runner = FakeRunner()
            tool = build_tool(directory, runner)
            tool._deadline = time.monotonic()
            records = policy_modes.run_decode(tool, clips=(clip,))
            self.assertEqual(records, [])
            self.assertTrue(tool.stopped)
            self.assertEqual(runner.calls, [])


def make_4k_facts(path: Path) -> ClipFacts:
    """4K 원본 클립 정보(축소 변형 생성용)"""
    base = make_facts(path)
    props = VideoProps(
        filename=path.name,
        width=3840,
        height=2160,
        rotate_type=0,
        fps=FPS,
        vid_kbps=40_000,
        aud_kbps=128,
        vid_size_MB=200.0,
        duration=DURATION_SEC,
        codec="hevc",
        keyframe_interval=2.0,
    )
    return ClipFacts(index=base.index, path=base.path, props=props, layout=base.layout)



class ConstantsTests(unittest.TestCase):
    """4.4절 constants: 측정 변형의 K, 크기 계수와 기존 상수의 출처 표시"""

    def test_row_keys_and_k_uses_quality_probe(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            records = policy_modes.run_constants(tool, encoder="hevc_nvenc", clips=(clip,))
            self.assertEqual(len(records), 1)
            row = records[0]
            self.assertEqual(
                set(row),
                {
                    "encoder",
                    "measured_variant",
                    "k",
                    "mapping",
                    "mapping_source",
                    "size_factor",
                    "keyframe_increase",
                    "keyframe_increase_source",
                    "clips",
                    "residuals",
                },
            )
            self.assertEqual(row["encoder"], "hevc_nvenc")
            self.assertEqual(row["clips"], ["video7"])
            self.assertIsNotNone(row["k"])
            # - 기준 인코더(hevc_nvenc)는 품질 매핑이 없어 None, 출처도 없음
            self.assertIsNone(row["mapping"])
            self.assertIsNone(row["mapping_source"])
            self.assertIsNotNone(row["size_factor"])
            self.assertIsNotNone(row["keyframe_increase"])
            self.assertEqual(row["measured_variant"], "current")

    def test_non_refitted_values_are_labelled(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            record: list[tuple[str, float, tuple[tuple[str, str], ...]]] = []
            tool = build_tool(directory, FakeRunner(), record=record)
            records = policy_modes.run_constants(tool, encoder="libx265", clips=(clip,))
            row = records[0]
            # - 매핑과 키프레임 증가율은 기존 상수/모델 값이라 다시 맞추지 않았음을 표시
            self.assertEqual(row["mapping"], {"slope": 0.43, "offset": 8.8})
            self.assertEqual(row["mapping_source"], policy_modes.MAPPING_SOURCE_EXISTING)
            self.assertEqual(row["keyframe_increase_source"], policy_modes.KEYFRAME_SOURCE_MODEL)

    def test_candidate_variant_is_measured(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            record: list[tuple[str, float, tuple[tuple[str, str], ...]]] = []
            tool = build_tool(directory, FakeRunner(), record=record)
            candidate = policy_modes.Variant("p5", (("-preset:v:0", "p5"),))
            records = policy_modes.run_constants(tool, encoder="hevc_nvenc", clips=(clip,), variants=(candidate,))
            self.assertEqual(records[0]["measured_variant"], "p5")
            # - 모든 측정이 후보 변형 인자로 돌았는지
            self.assertTrue(record)
            self.assertTrue(all(options == candidate.options for _encoder, _quality, options in record))

    def test_k_matches_quality_probe_fit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            runner = FakeRunner()
            tool = build_tool(directory, runner)
            records = policy_modes.run_constants(tool, encoder="hevc_nvenc", clips=(clip,))
            # - 가짜 인코더 크기는 quality_size_factor와 같은 2^(-q/K) 꼴이므로 기울기 K가 복원됨
            self.assertAlmostEqual(records[0]["k"] or 0.0, 5.8, places=1)

    def test_mapping_is_encoder_specific(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            records = policy_modes.run_constants(tool, encoder="libx265", clips=(clip,))
            self.assertEqual(records[0]["mapping"], {"slope": 0.43, "offset": 8.8})


class ShortDurRunner(FakeRunner):
    """짧은 클립(3초) 길이를 돌려주는 실행기"""

    def _probe(self, args: list[str]) -> RunResult:
        if "format=duration" in args:
            return RunResult(0, "3.0\n", "", 0.1)
        return super()._probe(args)


class BaselineTests(unittest.TestCase):
    """4.4절 baseline: 현행 인자 전 표본 곡선과 예상 용량 오차"""

    def test_predicted_segment_mb_scales_with_row_quality(self) -> None:
        facts = make_4k_facts(Path("video10.mp4"))
        config = policy_modes.config_for("hevc_nvenc")
        low = policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc", quality=22.0)
        high = policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc", quality=30.0)
        # - 품질값이 높을수록(저화질) 예상이 작음: q22 고정 예상과 섞이지 않음
        self.assertGreater(low, high)
        self.assertAlmostEqual(
            policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc"),
            low,
            places=9,
        )

    def test_predicted_segment_mb_scales_with_segment_duration(self) -> None:
        facts = make_facts(Path("video7.mp4"))
        config = policy_modes.config_for("hevc_nvenc")
        six = policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc", quality=22.0, duration_sec=SEGMENT_SEC)
        three = policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc", quality=22.0, duration_sec=3.0)
        self.assertAlmostEqual(three, six / 2.0, places=9)

    def test_baseline_expected_mb_follows_each_row(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, ShortDurRunner())
            records = policy_modes.run_baseline(tool, encoder="hevc_nvenc", clips=(clip,), qualities=(18.0, 30.0))
            # - 3초 구간: 짧은 클립은 실제 구간 길이로, 행마다 그 품질값으로 예상해야 함
            by_quality = {row["quality"]: row for row in records}
            self.assertGreater(by_quality[18.0]["expected_mb"], by_quality[30.0]["expected_mb"])
            facts = make_facts(clip)
            config = policy_modes.config_for("hevc_nvenc")
            expected = policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc", quality=18.0, duration_sec=3.0)
            self.assertAlmostEqual(by_quality[18.0]["expected_mb"], round(expected, 3), places=3)

    def test_row_keys_add_expected_actual_ratio(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            records = policy_modes.run_baseline(tool, encoder="hevc_nvenc", clips=(clip,))
            self.assertTrue(records)
            self.assertEqual(set(records[0]), {*CURVE_KEYS, "expected_mb", "actual_mb", "ratio"})
            self.assertGreater(records[0]["expected_mb"] or 0.0, 0.0)
            self.assertGreater(records[0]["actual_mb"] or 0.0, 0.0)
            self.assertGreater(records[0]["ratio"] or 0.0, 0.0)

    def test_baseline_rows_carry_requested_qualities_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            records = policy_modes.run_baseline(
                tool, encoder="hevc_nvenc", clips=(clip,), qualities=(34.0, 38.0)
            )
            self.assertEqual(sorted(row["quality"] for row in records), [34.0, 38.0])
            self.assertNotIn(22.0, {row["quality"] for row in records})
            row = records[0]
            # - 행마다 그 품질값의 지표와 크기, 예상/실제 비율을 함께 남김
            for field in ("vmaf", "neg", "ssim", "xpsnr_y", "cambi", "kbps", "expected_mb", "actual_mb", "ratio"):
                self.assertIsNotNone(row[field], field)
            self.assertAlmostEqual(
                row["ratio"] or 0.0, round((row["actual_mb"] or 0.0) / (row["expected_mb"] or 1.0), 3), places=3
            )

    def test_baseline_quality_values_do_not_share_cache_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            records = policy_modes.run_baseline(
                tool, encoder="hevc_nvenc", clips=(clip,), qualities=(34.0, 38.0)
            )
            self.assertEqual(len(records), 2)
            self.assertNotEqual(records[0]["kbps"], records[1]["kbps"])
            self.assertNotEqual(
                tool.key(clip, "hevc_nvenc", 34.0, (), "curve"),
                tool.key(clip, "hevc_nvenc", 38.0, (), "curve"),
            )

    def test_predicted_segment_mb_uses_model_function(self) -> None:
        facts = make_facts(Path("video7.mp4"))
        config = policy_modes.config_for("hevc_nvenc")
        with mock.patch.object(
            policy_modes, "estimate_after_size_mb", return_value=10.0
        ) as patched:
            value = policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc")
        patched.assert_called_once()
        self.assertGreater(value, 0.0)
        kwargs = patched.call_args.kwargs
        # - 판정 엔진처럼 인코더 보정을 넘기고, 1080p30 원본(5000kbps 대 기준 2333kbps)은 과화질 구간이라 원본 크기 상한
        self.assertEqual(kwargs["encoder"], "hevc_nvenc")
        self.assertEqual(kwargs["cap_at_original"], True)
        self.assertAlmostEqual(kwargs["source_ratio"], facts.props.vid_kbps / 2333, places=3)

    def test_predicted_segment_mb_uses_level_cap_for_4k60(self) -> None:
        facts = make_4k_facts(Path("video10.mp4"))
        config = policy_modes.config_for("hevc_nvenc")
        with mock.patch.object(policy_modes, "estimate_after_size_mb", return_value=10.0) as patched:
            policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc")
        # - 4K30 NVENC 자동 레벨 상한은 25000kbps(제품 resolve_level_cap_kbps와 같은 값)
        self.assertEqual(patched.call_args.kwargs["max_video_kbps"], 25_000)

    def test_predicted_segment_mb_has_no_level_cap_without_auto_level(self) -> None:
        facts = make_4k_facts(Path("video10.mp4"))
        config = policy_modes.config_for("libx265")
        with mock.patch.object(policy_modes, "estimate_after_size_mb", return_value=10.0) as patched:
            policy_modes.predicted_segment_mb(facts, config, "libx265")
        self.assertIsNone(patched.call_args.kwargs["max_video_kbps"])

    def test_predicted_segment_mb_caps_at_original_only_for_over_zone(self) -> None:
        # - 원본 비트레이트가 최적 비트레이트보다 낮은 표본(저화질 구간)은 원본 크기로 제한하지 않음
        base = make_facts(Path("video7.mp4"))
        low_props = VideoProps(
            filename=base.props.filename,
            width=1920,
            height=1080,
            rotate_type=0,
            fps=FPS,
            vid_kbps=800,
            aud_kbps=128,
            vid_size_MB=10.0,
            duration=DURATION_SEC,
            codec="hevc",
            keyframe_interval=2.0,
        )
        low = ClipFacts(index=base.index, path=base.path, props=low_props, layout=base.layout)
        config = policy_modes.config_for("hevc_nvenc")
        with mock.patch.object(policy_modes, "estimate_after_size_mb", return_value=10.0) as patched:
            policy_modes.predicted_segment_mb(low, config, "hevc_nvenc")
        self.assertEqual(patched.call_args.kwargs["cap_at_original"], False)

    def test_maxrate_limited_prediction_matches_product_argument_set(self) -> None:
        # - 제품 예상과 같은 인자를 넘기면 같은 값이 나옴(수준 상한 25000kbps로 묶이는 4K30 표본)
        facts = make_4k_facts(Path("video10.mp4"))
        config = policy_modes.config_for("hevc_nvenc")
        source_kbps, target_kbps = calc_optimal_pair(facts.props, config)
        source_ratio = facts.props.vid_kbps / source_kbps
        target_ratio = facts.props.vid_kbps / target_kbps
        product_mb = estimate_after_size_mb(
            facts.props,
            target_ratio,
            config.thresholds.keyframe_1s_increase_rate,
            cap_at_original=True,
            source_ratio=source_ratio,
            codec_weight_ratio=1.0,
            base_fps=config.bitrate_model.base_fps,
            max_video_kbps=resolve_level_cap_kbps("hevc_nvenc", 3840, 2160, FPS),
            encoder="hevc_nvenc",
        )
        stream_mb = estimate_video_stream_mb(facts.props)
        expected = max(0.0, product_mb - (facts.props.vid_size_MB - stream_mb)) * SEGMENT_SEC / facts.props.duration
        actual = policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc")
        self.assertAlmostEqual(actual, expected, places=6)

    def test_level_cap_limits_prediction_when_it_binds(self) -> None:
        # - 상한이 실제로 걸리는 값이면 제품 모델이 그 상한만큼 예상을 낮춤(상한 인자 전달을 값으로 확인)
        facts = make_4k_facts(Path("video10.mp4"))
        config = policy_modes.config_for("hevc_nvenc")
        uncapped = policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc")
        with mock.patch.object(policy_modes, "resolve_level_cap_kbps", return_value=500):
            capped = policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc")
        self.assertLess(capped, uncapped)

    def test_cap_at_original_limits_prediction_to_original_size(self) -> None:
        # - 과화질 구간이면 제품 모델이 원본 크기로 제한하므로 6초 예상이 원본 영상 스트림 구간을 넘지 않음
        facts = make_facts(Path("video10.mp4"))
        config = policy_modes.config_for("hevc_nvenc")
        predicted = policy_modes.predicted_segment_mb(facts, config, "hevc_nvenc")
        original_segment = estimate_video_stream_mb(facts.props) * SEGMENT_SEC / facts.props.duration
        self.assertLessEqual(predicted, original_segment + 1e-9)

    def test_zero_duration_returns_zero_prediction(self) -> None:
        facts = make_facts(Path("video7.mp4"))
        zero = ClipFacts(
            index=facts.index,
            path=facts.path,
            props=VideoProps(
                filename=facts.props.filename, width=1920, height=1080, rotate_type=0, fps=FPS,
                vid_kbps=5000, aud_kbps=128, vid_size_MB=10.0, duration=0.0, codec="hevc",
            ),
            layout=facts.layout,
        )
        self.assertEqual(policy_modes.predicted_segment_mb(zero, policy_modes.config_for("hevc_nvenc"), None), 0.0)



def plain_encode_args(
    self: Tool,
    facts: ClipFacts,
    encoder: str,
    quality: float,
    options: Sequence[tuple[str, str]],
    out_path: Path,
    *,
    start_sec: float = 10.0,
    duration_sec: float = 6.0,
) -> list[str]:
    """기록 없이 출력 경로만 만드는 인자 빌더(`main` 통합 테스트용)"""
    return [str(out_path), f"start={start_sec}", f"duration={duration_sec}"]


class DispatchTests(unittest.TestCase):
    """`main`이 새 하위 명령을 받아 결과 파일을 남기고 기존 캐시 공유를 지키는지"""

    def _run_main(self, directory: Path, command: str, runner: FakeRunner, extra: list[str] | None = None) -> int:
        with mock.patch.object(measure_policy, "subprocess_runner", runner), mock.patch.object(
            measure_policy, "ffmpeg_version_line", return_value="ffmpeg test"
        ), mock.patch.object(
            measure_policy.Tool, "_encode_args", plain_encode_args
        ), mock.patch.object(
            measure_policy.Tool, "load", lambda self, path, index: make_facts(path)
        ), mock.patch.object(
            measure_policy.Tool, "reference", lambda self, facts, start, duration: Path(self.env.out_dir, "ref.mkv")
        ):
            return measure_policy.main(
                [
                    command,
                    "--clips-dir",
                    str(directory),
                    "--out-dir",
                    str(directory),
                    "--clips",
                    "video7",
                    *(extra or []),
                ]
            )

    def test_all_new_commands_exit_zero_and_write_result(self) -> None:
        for command in ("gop", "tenbit", "level", "scale", "decode", "constants", "baseline"):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as temp:
                directory = Path(temp)
                make_clip(directory)
                code = self._run_main(directory, command, FakeRunner())
                self.assertEqual(code, measure_policy.EXIT_OK)
                output = directory / f"{command}.json"
                self.assertTrue(output.is_file(), command)
                self.assertIsInstance(json.loads(output.read_text(encoding="utf-8")), list)

    def test_command_choices_include_every_mode(self) -> None:
        for command in ("noop", "curve", "summary", "gop", "tenbit", "level", "scale", "decode", "constants", "baseline"):
            args = measure_policy.parse_args([command, "--clips-dir", "a", "--out-dir", "b"])
            self.assertEqual(args.command, command)

    def test_constants_dispatch_passes_the_candidate_variant(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            make_clip(directory)
            record: list[tuple[str, float, tuple[tuple[str, str], ...]]] = []
            runner = FakeRunner()
            tool = build_tool(directory, runner, record=record)
            rows = policy_modes.dispatch(
                tool,
                command="constants",
                encoder="hevc_nvenc",
                variants=(policy_modes.Variant("p5", (("-preset:v:0", "p5"),)),),
                clip_prefixes=("video7",),
                set_name="tune",
            )
            self.assertEqual(rows[0]["measured_variant"], "p5")
            self.assertTrue(record)
            self.assertTrue(all(options == (("-preset:v:0", "p5"),) for _encoder, _quality, options in record))

    def test_constants_output_labels_non_refitted_values(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            make_clip(directory)
            rows = policy_modes.dispatch(
                build_tool(directory, FakeRunner()),
                command="constants",
                encoder="libx265",
                variants=(),
                clip_prefixes=("video7",),
                set_name="tune",
            )
            row = rows[0]
            self.assertEqual(row["mapping_source"], policy_modes.MAPPING_SOURCE_EXISTING)
            self.assertEqual(row["keyframe_increase_source"], policy_modes.KEYFRAME_SOURCE_MODEL)

    def test_baseline_dispatch_passes_qualities_list(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            with mock.patch.object(policy_modes, "run_baseline", return_value=[]) as patched:
                policy_modes.dispatch(
                    tool,
                    command="baseline",
                    encoder="hevc_nvenc",
                    variants=(),
                    clip_prefixes=("video7",),
                    set_name="tune",
                    qualities=(34.0, 38.0, 42.0),
                )
            self.assertEqual(patched.call_args.kwargs["qualities"], (34.0, 38.0, 42.0))

    def test_baseline_dispatch_defaults_to_quality_grid(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            with mock.patch.object(policy_modes, "run_baseline", return_value=[]) as patched:
                policy_modes.dispatch(
                    tool,
                    command="baseline",
                    encoder="hevc_nvenc",
                    variants=(),
                    clip_prefixes=("video7",),
                    set_name="tune",
                )
            self.assertEqual(patched.call_args.kwargs["qualities"], measure_policy.QUALITY_GRID)

    def test_each_mode_uses_its_own_cache_namespace(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = make_clip(directory)
            tool = build_tool(directory, FakeRunner())
            curve_key = tool.key(clip, "hevc_nvenc", 22.0, (), "curve")
            gop_key = tool.key(clip, "hevc_nvenc", 22.0, (("-g", "30"),), "gop")
            self.assertNotEqual(curve_key, gop_key)
            self.assertTrue(curve_key.startswith(f"{CACHE_SCHEMA}|curve:video7|"))
            self.assertTrue(gop_key.startswith(f"{CACHE_SCHEMA}|gop:video7|"))


if __name__ == "__main__":
    unittest.main()


"""정책 측정 도구: 옵션 효과 걸러내기(noop), 화질 곡선(curve), 판정 요약(summary)

- 제품 인자는 `build_encode_plan`(`Env.plan`)과 `build_sample_ffmpeg_args`로만 만들고 변형은 그 목록을 고침
- 곡선과 소요 시간을 캐시에 남겨 같은 명령을 다시 실행하면 인코딩을 건너뜀
- 기본은 시간 제한 없이 끝까지 실행하고, `--max-minutes`를 주면 다음 인코딩 전에 멈추고 종료 코드 3을 돌려줘 이어서 실행할 수 있게 함
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.frame_analysis_common import (  # noqa: E402
    STDERR_KEEP_CHARS,
    Cache,
    ClipFacts,
    Env,
)
from scripts.measure_5d_quality import (  # noqa: E402
    SEGMENT_SEC,
    SEGMENT_START_SEC,
    drop_overwrite_flags,
    set_video_option,
)
from scripts.policy_bdrate import MIN_POINTS, bd_rate, clean_points, decide  # noqa: E402
from scripts.policy_cache import cache_key, ffmpeg_version_line, sample_args_signature  # noqa: E402
from scripts.policy_metrics import (  # noqa: E402
    FAILURE_TAIL_CHARS,
    REQUIRED_METRIC_FIELDS,
    CurveMetrics,
    baseline_neg,
    cambi_delta,
    kbps_of,
    median_bd_rate,
    merge_records,
    metric_failure_detail,
    metric_filter,
    missing_metric_detail,
    missing_metrics,
    paired_time_seconds,
    parse_curve_log,
    parse_md5_line,
    parse_packet_bytes,
    parse_xpsnr_y,
    point_measured,
    points,
    segment_bounds,
    time_ratio_of,
    worst_of,
    xpsnr_filter,
)
from scripts.policy_reference import reference_provider  # noqa: E402

from src.core.encode.ffmpeg_command import build_sample_ffmpeg_args  # noqa: E402
from src.core.quality_probe import vmaf_model_for  # noqa: E402

EXIT_OK: int = 0
EXIT_FAIL: int = 1
EXIT_TIME_LEFT: int = 3
QUALITY_GRID: tuple[float, ...] = (18.0, 22.0, 26.0, 30.0)
EXTENSION_QUALITIES: tuple[float, ...] = (34.0, 38.0)
NOOP_QUALITIES: tuple[float, ...] = (22.0, 30.0)
QUALITY_MIN: float = 0.0
QUALITY_MAX: float = 63.0
BASE_VARIANT_NAME: str = "current"
SECONDS_PER_MINUTE: float = 60.0
LOG_NAME_CURVE: str = "curve_vmaf.json"
DURATION_CACHE_PREFIX: str = "duration"
CACHE_FIELD_DURATION: str = "duration"
CACHE_FIELD_SOURCE_MTIME_NS: str = "source_mtime_ns"


@dataclass(frozen=True, slots=True)
class Variant:
    """변형 이름과 바꿀 옵션(이름 없는 변형은 현행 인자 그대로)"""

    name: str
    options: tuple[tuple[str, str], ...]

def parse_variant(text: str) -> Variant:
    """`이름=옵션=값,옵션=값` 표기를 변형으로 해석. `이름=`은 현행"""
    name, _, option_text = text.partition("=")
    if not name.strip():
        raise ValueError(f"변형 이름이 비었습니다: {text}")
    options: list[tuple[str, str]] = []
    for chunk in option_text.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        option, _, value = chunk.partition("=")
        if not option.strip():
            raise ValueError(f"옵션 이름이 비었습니다: {text}")
        options.append((option.strip(), value.strip()))
    return Variant(name.strip(), tuple(sorted(options)))


def parse_qualities(command: str, text: str | None) -> tuple[float, ...] | None:
    """`--qualities` 값을 품질값 목록으로 해석(하위 명령별 허용 여부 포함)

    - baseline만 임의 품질값을 받음: 다른 명령의 품질 집합은 판정 규칙이 고정함
    - 값은 0..63 유한값, 중복 없이 오름차순이어야 함
    """
    if text is None:
        return None
    if command != "baseline":
        raise ValueError(f"--qualities는 baseline 명령에서만 쓸 수 있습니다: {command}")
    values: list[float] = []
    for chunk in text.split(","):
        chunk = chunk.strip()
        if not chunk:
            raise ValueError(f"품질값이 비었습니다: {text}")
        try:
            value = float(chunk)
        except ValueError:
            raise ValueError(f"품질값이 숫자가 아닙니다: {chunk}") from None
        if not math.isfinite(value):
            raise ValueError(f"품질값이 유한값이 아닙니다: {chunk}")
        if not QUALITY_MIN <= value <= QUALITY_MAX:
            raise ValueError(f"품질값은 {QUALITY_MIN:g}에서 {QUALITY_MAX:g} 사이여야 합니다: {chunk}")
        values.append(value)
    if len(set(values)) != len(values):
        raise ValueError(f"품질값이 중복됩니다: {text}")
    if values != sorted(values):
        raise ValueError(f"품질값은 오름차순이어야 합니다: {text}")
    return tuple(values)


@dataclass(frozen=True, slots=True)
class RunResult:
    """외부 명령 한 번의 결과(표준 출력과 오류를 모두 담음)"""

    returncode: int
    stdout: str
    stderr: str
    seconds: float


Runner = Callable[[list[str], Path], RunResult]


def subprocess_runner(args: list[str], work_dir: Path) -> RunResult:
    """실제 외부 프로세스를 실행하는 기본 실행기"""
    started = time.monotonic()
    completed = subprocess.run(
        args,
        cwd=str(work_dir),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
    )
    return RunResult(
        completed.returncode,
        completed.stdout.decode("utf-8", errors="replace"),
        completed.stderr.decode("utf-8", errors="replace")[-STDERR_KEEP_CHARS:],
        time.monotonic() - started,
    )


def maxrate_option(options: Sequence[tuple[str, str]]) -> int | None:
    """변형 옵션의 `-maxrate` 값을 kbps 정수로(없으면 None)"""
    for name, value in options:
        if name == "-maxrate":
            text = value.removesuffix("k")
            try:
                return int(text)
            except ValueError:
                return None
    return None


class Tool:
    """측정 환경, 실행기, 시간 예산을 묶은 도구

    - 인코딩 인자는 제품 계획(env.plan)과 `build_sample_ffmpeg_args`로만 만들고 변형은 옵션만 덮어씀
    - `max_minutes`가 없으면 시간 제한이 없고, 있으면 예산을 넘은 뒤 다음 인코딩을 시작하지 않고 `stopped`를 세움
    """

    def __init__(
        self,
        env: Env,
        *,
        runner: Runner,
        ffmpeg_version: str,
        clock: Callable[[], float] = time.monotonic,
        max_minutes: float | None = None,
        reference_provider: Callable[[ClipFacts, float, float], Path | None] | None = None,
        load_clip: Callable[[Path, int], ClipFacts] | None = None,
    ) -> None:
        self.env: Env = env
        self.ffmpeg_version: str = ffmpeg_version
        self._runner: Runner = runner
        self._clock: Callable[[], float] = clock
        self._deadline: float | None = None if max_minutes is None else clock() + max_minutes * SECONDS_PER_MINUTE
        self._reference_provider: Callable[[ClipFacts, float, float], Path | None] = (
            reference_provider
            if reference_provider is not None
            else lambda facts, start, duration: env.reference_segment(facts, start, duration)
        )
        self._load_clip: Callable[[Path, int], ClipFacts] = load_clip if load_clip is not None else env.load
        self.stopped: bool = False
        self._signatures: dict[tuple[str, float], str] = {}

    def exhausted(self) -> bool:
        """시간 예산을 다 썼는지 여부(다음 인코딩을 시작하면 안 되는 상태, 예산이 없으면 항상 거짓)"""
        return self._deadline is not None and self._clock() >= self._deadline

    def load(self, path: Path, index: int) -> ClipFacts:
        """클립 정보 로드(캐시 적중 시에는 부르지 않음)"""
        return self._load_clip(path, index)

    def reference(self, facts: ClipFacts, start_sec: float, duration_sec: float) -> Path | None:
        """지표 비교 기준 구간 경로"""
        return self._reference_provider(facts, start_sec, duration_sec)

    def encode(
        self,
        facts: ClipFacts,
        encoder: str,
        quality: float,
        options: Sequence[tuple[str, str]],
        *,
        out_name: str,
        start_sec: float = SEGMENT_START_SEC,
        duration_sec: float = SEGMENT_SEC,
    ) -> RunResult:
        """변형 옵션을 적용한 샘플 인코딩 실행(출력 파일은 지우고 다시 씀)"""
        out_path = Path(self.env.out_dir, out_name)
        out_path.unlink(missing_ok=True)
        args = self._encode_args(
            facts, encoder, quality, options, out_path, start_sec=start_sec, duration_sec=duration_sec
        )
        return self._runner(drop_overwrite_flags(args), Path(self.env.out_dir))

    def _encode_args(
        self,
        facts: ClipFacts,
        encoder: str,
        quality: float,
        options: Sequence[tuple[str, str]],
        out_path: Path,
        *,
        start_sec: float = SEGMENT_START_SEC,
        duration_sec: float = SEGMENT_SEC,
    ) -> list[str]:
        """제품 계획과 샘플 인자 빌더로 만든 뒤 변형 옵션만 덮어쓴 인자 목록

        - `-maxrate` 변형은 계획의 최대 비트레이트로 넣어 제품과 같이 CPU에 2배 bufsize가 붙게 함
        """
        plan = self.env.plan(facts, encoder, quality)
        maxrate_kbps = maxrate_option(options)
        if maxrate_kbps is not None and maxrate_kbps > 0:
            plan = replace(plan, maxrate_kbps=maxrate_kbps)
        args = build_sample_ffmpeg_args(
            plan,
            start_sec=start_sec,
            duration_sec=duration_sec,
            part_path=str(out_path),
            quality=quality,
            ffmpeg_executable=self.env.ffmpeg,
        )
        for name, value in options:
            set_video_option(args, video_option_flag(name), value)
        return args


    def run(self, args: list[str]) -> RunResult:
        """임의의 외부 명령 실행(지표, 패킷 MD5)"""
        return self._runner(args, Path(self.env.out_dir))

    def signature(self, encoder: str, quality: float) -> str:
        """제품 샘플 인자 서명(같은 도구 실행 안에서 한 번만 계산)"""
        cache_key_pair = (encoder, quality)
        cached = self._signatures.get(cache_key_pair)
        if cached is None:
            cached = sample_args_signature(self.env, encoder, quality)
            self._signatures[cache_key_pair] = cached
        return cached

    def key(
        self,
        path: Path,
        encoder: str,
        quality: float,
        options: Sequence[tuple[str, str]],
        purpose: str = "curve",
    ) -> str:
        """측정 한 건의 캐시 키. 클립 파일을 읽지 않으므로 캐시 적중 시 클립 로드를 건너뛸 수 있음"""
        start_sec, duration_sec = self.segment(path)
        return cache_key(
            f"{purpose}:{path.stem}",
            path.stat().st_size,
            start_sec,
            duration_sec,
            encoder,
            options,
            quality,
            self.ffmpeg_version,
            self.signature(encoder, quality),
        )

    def duration(self, path: Path) -> float | None:
        """클립 길이(초). 길이 캐시에 있으면 ffprobe를 시작하지 않음"""
        stat = path.stat()
        key = "|".join((DURATION_CACHE_PREFIX, path.stem, str(stat.st_size), self.ffmpeg_version.strip()))
        hit = cached_row(self.env.cache, key, stat.st_mtime_ns)
        cached = hit.get(CACHE_FIELD_DURATION) if hit is not None else None
        if isinstance(cached, (int, float)):
            return float(cached)
        result = self.run(
            [
                self.env.ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                str(path),
            ]
        )
        try:
            seconds = float(result.stdout.strip())
        except ValueError:
            return None
        if result.returncode != 0 or seconds <= 0:
            return None
        store_row(self.env.cache, key, {CACHE_FIELD_DURATION: seconds}, stat.st_mtime_ns)
        return seconds

    def segment(self, path: Path) -> tuple[float, float]:
        """클립 길이에 맞춘 구간 시작과 길이(4.1절)"""
        return segment_bounds(self.duration(path))



def video_option_flag(name: str) -> str:
    """변형 옵션 이름을 출력 영상 순번이 붙은 FFmpeg 플래그로 만듦"""
    return name if ":v" in name else f"{name}:v:0"


def video_packet_bytes(tool: Tool, path: Path) -> int:
    """출력 파일의 주 영상 스트림(v:0) 패킷 크기 합(4.2절 크기)"""
    result = tool.run(
        [
            tool.env.ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "packet=size",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ]
    )
    if result.returncode != 0:
        return 0
    return parse_packet_bytes(result.stdout)


def measure_curve_point(
    tool: Tool,
    facts: ClipFacts,
    encoder: str,
    variant: Variant,
    quality: float,
    reference: Path | None,
    *,
    start_sec: float,
    duration_sec: float,
    extra: Callable[[Path], dict[str, Any]] | None = None,
    ten_bit: bool | None = None,
) -> dict[str, Any]:
    """변형 x 품질값 한 점의 크기, 지표, 소요 시간 기록

    - `extra`는 결과 파일이 남아 있을 때만 불러 추가 열(키프레임 간격, 레벨 등)을 붙임
    - `ten_bit`은 지표 비교 정밀도를 강제할 때 씀(8비트 원본의 10비트 출력 비교)
    """
    out_name = f"{facts.index}_{variant.name}_q{quality:g}.mp4"
    out_path = Path(tool.env.out_dir, out_name)
    row: dict[str, Any] = {
        "clip": facts.label,
        "encoder": encoder,
        "variant": variant.name,
        "quality": quality,
    }
    result = tool.encode(
        facts, encoder, quality, variant.options, out_name=out_name, start_sec=start_sec, duration_sec=duration_sec
    )
    size = video_packet_bytes(tool, out_path) if result.returncode == 0 and out_path.exists() else 0
    row["kbps"] = kbps_of(size, duration_sec)
    row["encode_sec"] = round(result.seconds, 2)
    row["exit_code"] = result.returncode
    if size <= 0 or reference is None:
        row["stderr_tail"] = result.stderr[-FAILURE_TAIL_CHARS:]
        row.update(CurveMetrics().as_fields())
        return row
    if extra is not None:
        row.update(extra(out_path))
    metrics, ok, detail = measure_curve_metrics(tool, out_path, reference, facts, ten_bit=ten_bit)
    row.update(metrics.as_fields())
    row["stderr_tail"] = "" if ok else detail
    if not ok:
        row["exit_code"] = EXIT_FAIL
    out_path.unlink(missing_ok=True)
    return row


def measure_curve_metrics(
    tool: Tool, distorted: Path, reference: Path, facts: ClipFacts, *, ten_bit: bool | None = None
) -> tuple[CurveMetrics, bool, str]:
    """한 점의 주/보조 지표를 VMAF 로그 한 번과 XPSNR 한 번으로 잼

    - 축소 변형도 비교할 수 있게 두 스트림을 원본(기준 구간) 크기로 맞춤(4.2절)
    - 10비트 표본은 양쪽을 `yuv420p10le`로 맞춰 정밀도를 지킴(`ten_bit`을 주면 그 값을 씀)
    - VMAF나 XPSNR 명령이 실패했거나 필수 지표가 하나라도 없으면 실패로 봄(불완전한 행을 캐시하지 않기 위함)
    - 실패하면 세 번째 값에 실패한 명령의 stderr 요약을 담아 원인을 남김
    """
    model = vmaf_model_for(facts.props.width, facts.props.height)
    width: int = facts.props.width
    height: int = facts.props.height
    depth: bool = facts.layout.is_10bit if ten_bit is None else ten_bit
    log_path = Path(tool.env.out_dir, LOG_NAME_CURVE)
    log_path.unlink(missing_ok=True)
    base = parse_curve_log("")
    vmaf_result = tool.run(
        [
            tool.env.ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-i",
            str(distorted),
            "-i",
            str(reference),
            "-lavfi",
            metric_filter(model, LOG_NAME_CURVE, width=width, height=height, ten_bit=depth),
            "-f",
            "null",
            "-",
        ]
    )
    if log_path.exists():
        base = parse_curve_log(log_path.read_text(encoding="utf-8", errors="replace"))
    xpsnr = tool.run(
        [
            tool.env.ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-i",
            str(distorted),
            "-i",
            str(reference),
            "-lavfi",
            xpsnr_filter(width=width, height=height, ten_bit=depth),
            "-f",
            "null",
            "-",
        ]
    )
    xpsnr_y = parse_xpsnr_y(xpsnr.stderr)
    metrics = CurveMetrics(
        vmaf=base.vmaf,
        neg=base.neg,
        vmaf_low5=base.vmaf_low5,
        xpsnr_y=xpsnr_y,
        ssim=base.ssim,
        cambi=base.cambi,
    )
    missing = missing_metrics(metrics)
    if vmaf_result.returncode != 0:
        return metrics, False, metric_failure_detail("vmaf 실행 실패", vmaf_result.stderr)
    if xpsnr.returncode != 0:
        return metrics, False, metric_failure_detail("xpsnr 실행 실패", xpsnr.stderr)
    if missing:
        source = xpsnr.stderr if "xpsnr_y" in missing else vmaf_result.stderr
        return metrics, False, missing_metric_detail("지표", source, missing)
    return metrics, True, ""


def measure_md5(
    tool: Tool,
    facts: ClipFacts,
    encoder: str,
    variant: Variant,
    quality: float,
    *,
    start_sec: float,
    duration_sec: float,
) -> dict[str, Any]:
    """변형 x 품질값 한 점의 패킷 MD5와 종료 코드"""
    out_name = f"{facts.index}_md5_{variant.name}_q{quality:g}.mp4"
    out_path = Path(tool.env.out_dir, out_name)
    result = tool.encode(
        facts, encoder, quality, variant.options, out_name=out_name, start_sec=start_sec, duration_sec=duration_sec
    )
    row: dict[str, Any] = {
        "clip": facts.label,
        "encoder": encoder,
        "variant": variant.name,
        "quality": quality,
        "md5": None,
        "exit_code": result.returncode,
        "stderr_tail": result.stderr[-FAILURE_TAIL_CHARS:],
    }
    if result.returncode != 0 or not out_path.exists():
        return row
    digest = tool.run(
        [
            tool.env.ffmpeg,
            "-v",
            "error",
            "-i",
            str(out_path),
            "-map",
            "0:v:0",
            "-c",
            "copy",
            "-f",
            "md5",
            "-",
        ]
    )
    out_path.unlink(missing_ok=True)
    row["md5"] = parse_md5_line(digest.stdout)
    if digest.returncode != 0:
        row["exit_code"] = digest.returncode
        row["stderr_tail"] = digest.stderr[-FAILURE_TAIL_CHARS:]
    return row


def base_variant(variants: Sequence[Variant]) -> Variant:
    """현행 기준 변형(옵션이 없는 첫 변형, 없으면 `current`)"""
    for variant in variants:
        if not variant.options:
            return variant
    return Variant(BASE_VARIANT_NAME, ())


def same_as_base(row: dict[str, Any], base_row: dict[str, Any]) -> bool | None:
    """후보 MD5가 현행과 같은지. 한쪽이라도 MD5가 없거나 종료 코드가 0이 아니면 판단하지 않음"""
    md5 = row.get("md5")
    base_md5 = base_row.get("md5")
    if not md5 or not base_md5:
        return None
    if row_failed(row) or row_failed(base_row):
        return None
    return md5 == base_md5


def row_failed(row: dict[str, Any]) -> bool:
    """행이 실패인지(종료 코드가 0이 아니거나 필수 지표 또는 MD5가 없음)

    - decode 행은 두 MD5가 모두 있어야 성공. MD5가 같지 않은 것은 측정 결과이지 실행 실패가 아님
    """
    code = row.get("exit_code")
    if isinstance(code, int) and code != EXIT_OK:
        return True
    if "hw_md5" in row or "sw_md5" in row:
        return row.get("hw_md5") is None or row.get("sw_md5") is None
    if "md5" in row:
        return row.get("md5") is None
    if "neg" in row:
        return any(row.get(name) is None for name in REQUIRED_METRIC_FIELDS)
    return False


def has_failures(rows: Sequence[dict[str, Any]]) -> bool:
    """행 목록에 실패가 하나라도 있는지"""
    return any(row_failed(row) for row in rows)


def cached_row(cache: Cache, key: str, mtime_ns: int) -> dict[str, Any] | None:
    """캐시 항목 반환. 원본 수정 시각이 다른 항목은 없는 것으로 봄(필드 없는 옛 항목은 그대로 인정)"""
    hit = cache.get(key)
    if hit is None:
        return None
    stored = hit.get(CACHE_FIELD_SOURCE_MTIME_NS)
    if isinstance(stored, int) and stored != mtime_ns:
        return None
    return {name: value for name, value in hit.items() if name != CACHE_FIELD_SOURCE_MTIME_NS}


def store_row(cache: Cache, key: str, row: dict[str, Any], mtime_ns: int) -> None:
    """측정 기록에 원본 수정 시각을 붙여 저장"""
    cache.put(key, {**row, CACHE_FIELD_SOURCE_MTIME_NS: mtime_ns})


def cached_measure(cache: Cache, key: str, factory: Callable[[], dict[str, Any]], *, mtime_ns: int) -> dict[str, Any]:
    """성공한 측정만 캐시에 남김(실패한 측정과 원본이 바뀐 항목은 다음 실행에서 다시 시도)"""
    hit = cached_row(cache, key, mtime_ns)
    if hit is not None:
        print(f"cache {key}", flush=True)
        return hit
    row = factory()
    if not row_failed(row):
        store_row(cache, key, row, mtime_ns)
    return row


class LazyClip:
    """캐시 적중 시 클립 로드와 기준 구간 생성까지 미루는 지연 홀더

    - `cached_measure`가 측정 팩토리를 부르지 않을 때 ffprobe 실행과 기준 인코딩을 피함
    """

    def __init__(self, tool: Tool, path: Path, index: int) -> None:
        self._tool: Tool = tool
        self._path: Path = path
        self._index: int = index
        self._facts: ClipFacts | None = None
        self._reference: Path | None = None
        self._reference_ready: bool = False

    def segment(self) -> tuple[float, float]:
        """클립 길이에 맞춘 구간 시작과 길이"""
        return self._tool.segment(self._path)

    def facts(self) -> ClipFacts:
        """클립 정보(첫 호출에서 한 번만 로드)"""
        if self._facts is None:
            self._facts = self._tool.load(self._path, self._index)
        return self._facts

    def reference(self) -> Path | None:
        """지표 비교 기준 구간(첫 호출에서 한 번만 생성)"""
        if not self._reference_ready:
            start_sec, duration_sec = self.segment()
            self._reference = self._tool.reference(self.facts(), start_sec, duration_sec)
            self._reference_ready = True
        return self._reference


def run_noop(
    tool: Tool,
    *,
    encoder: str,
    variants: Sequence[Variant],
    clips: Sequence[Path],
) -> list[dict[str, Any]]:
    """변형 x 품질값마다 패킷 MD5를 현행과 비교(4.4절 noop)"""
    base = base_variant(variants)
    candidates = [variant for variant in variants if variant.options]
    records: list[dict[str, Any]] = []
    for index, path in enumerate(clips):
        clip = LazyClip(tool, path, 100 + index)
        start_sec, duration_sec = clip.segment()
        mtime_ns = path.stat().st_mtime_ns
        for quality in NOOP_QUALITIES:
            base_key = tool.key(path, encoder, quality, base.options, "noop")
            if cached_row(tool.env.cache, base_key, mtime_ns) is None and tool.exhausted():
                tool.stopped = True
                return records
            base_row = cached_measure(
                tool.env.cache,
                base_key,
                lambda q=quality, c=clip, s=start_sec, d=duration_sec: measure_md5(
                    tool, c.facts(), encoder, base, q, start_sec=s, duration_sec=d
                ),
                mtime_ns=mtime_ns,
            )
            for variant in candidates:
                key = tool.key(path, encoder, quality, variant.options, "noop")
                if cached_row(tool.env.cache, key, mtime_ns) is None and tool.exhausted():
                    tool.stopped = True
                    return records
                row = cached_measure(
                    tool.env.cache,
                    key,
                    lambda v=variant, q=quality, c=clip, s=start_sec, d=duration_sec: measure_md5(
                        tool, c.facts(), encoder, v, q, start_sec=s, duration_sec=d
                    ),
                    mtime_ns=mtime_ns,
                )
                records.append({**row, "same_as_base": same_as_base(row, base_row)})
    return records


def curve_variants(variants: Sequence[Variant]) -> list[Variant]:
    """곡선을 재는 변형 순서(현행 변형을 먼저)"""
    base = base_variant(variants)
    return [base, *[variant for variant in variants if variant.options]]


def run_curve(
    tool: Tool,
    *,
    encoder: str,
    variants: Sequence[Variant],
    clips: Sequence[Path],
    qualities: Sequence[float] = QUALITY_GRID,
) -> list[dict[str, Any]]:
    """변형 x 품질값 격자의 크기, 지표, 시간(4.4절 curve)

    - 유효점이 4.2절 기준(4개)에 못 미치면 34, 38을 차례로 더함
    - 시간이 다하면 다음 인코딩 전에 멈춤
    """
    records: list[dict[str, Any]] = []
    for index, path in enumerate(clips):
        clip = LazyClip(tool, path, 100 + index)
        start_sec, duration_sec = clip.segment()
        for variant in curve_variants(variants):
            variant_rows = run_curve_variant(
                tool,
                clip=clip,
                path=path,
                encoder=encoder,
                variant=variant,
                start_sec=start_sec,
                duration_sec=duration_sec,
                qualities=qualities,
            )
            records.extend(variant_rows)
            if tool.stopped:
                return records
    return records


def valid_point_count(rows: Sequence[dict[str, Any]]) -> int:
    """BD-Rate에 쓸 수 있는 유효점(모든 필수 지표가 있고 두 축이 모두 증가) 수

    - 지표가 실패한 행은 캐시에 남지 않으므로, 확장 판단에서도 성공점만 세야 요약과 점 수가 맞음
    """
    measured = [row for row in rows if point_measured(row)]
    return len(clean_points(points(measured)))


def run_curve_variant(
    tool: Tool,
    *,
    clip: LazyClip,
    path: Path,
    encoder: str,
    variant: Variant,
    start_sec: float,
    duration_sec: float,
    qualities: Sequence[float],
) -> list[dict[str, Any]]:
    """한 변형의 격자를 재고, 유효점이 4개가 안 되면 34, 38을 차례로 더함"""
    grid = list(qualities)
    records: list[dict[str, Any]] = []
    for quality in grid:
        row = measure_cached_point(
            tool, clip, path, encoder, variant, quality, start_sec=start_sec, duration_sec=duration_sec
        )
        if row is None:
            return records
        records.append(row)
    for extra in EXTENSION_QUALITIES:
        if valid_point_count(records) >= MIN_POINTS:
            return records
        row = measure_cached_point(
            tool, clip, path, encoder, variant, extra, start_sec=start_sec, duration_sec=duration_sec
        )
        if row is None:
            return records
        records.append(row)
    return records


def measure_cached_point(
    tool: Tool,
    clip: LazyClip,
    path: Path,
    encoder: str,
    variant: Variant,
    quality: float,
    *,
    start_sec: float,
    duration_sec: float,
) -> dict[str, Any] | None:
    """캐시에 없으면 한 점을 재고, 시간 예산이 없으면 None(멈춤 표시)"""
    key = tool.key(path, encoder, quality, variant.options, "curve")
    mtime_ns = path.stat().st_mtime_ns
    if cached_row(tool.env.cache, key, mtime_ns) is None and tool.exhausted():
        tool.stopped = True
        return None
    return cached_measure(
        tool.env.cache,
        key,
        lambda: measure_curve_point(
            tool,
            clip.facts(),
            encoder,
            variant,
            quality,
            clip.reference(),
            start_sec=start_sec,
            duration_sec=duration_sec,
        ),
        mtime_ns=mtime_ns,
    )



def curve_row(tool: Tool, path: Path, encoder: str, variant: Variant, quality: float) -> dict[str, Any] | None:
    """캐시에서 곡선 한 점을 읽음(측정하지 않음)"""
    key = tool.key(path, encoder, quality, variant.options, "curve")
    return cached_row(tool.env.cache, key, path.stat().st_mtime_ns)


def curve_rows_with_extensions(
    tool: Tool,
    path: Path,
    encoder: str,
    variant: Variant,
    qualities: Sequence[float],
) -> list[dict[str, Any]]:
    """한 변형의 곡선 행. 유효점이 4개 미만이면 34, 38을 차례로 더함(4.2절)

    - 현행과 후보를 따로 늘림: 한쪽만 포화로 모자라도 다른 쪽 격자점을 버리지 않음
    - 유효점 판정은 실행 시점 확장과 같은 `point_measured` 기준(모든 필수 지표가 있는 점)을 씀
    """
    rows = [
        row
        for q in qualities
        if (row := curve_row(tool, path, encoder, variant, q)) is not None and point_measured(row)
    ]
    for extra in EXTENSION_QUALITIES:
        if valid_point_count(rows) >= MIN_POINTS:
            break
        extra_row = curve_row(tool, path, encoder, variant, extra)
        if extra_row is not None and point_measured(extra_row):
            rows.append(extra_row)
    return rows


def summarize_variant(
    tool: Tool,
    path: Path,
    encoder: str,
    variant: Variant,
    base: Variant,
    qualities: Sequence[float],
) -> dict[str, Any]:
    """표본 하나의 BD-Rate와 보조 지표, 시간 비율

    - 현행과 후보가 각자 부족한 만큼 34, 38로 늘린 점을 캐시에서 읽음
    - 시간은 양쪽 모두 측정된 품질값에서만 더함(한쪽만 늘린 점은 두 합에서 모두 뺌)
    """
    base_rows = curve_rows_with_extensions(tool, path, encoder, base, qualities)
    cand_rows = curve_rows_with_extensions(tool, path, encoder, variant, qualities)
    base_seconds, cand_seconds = paired_time_seconds(base_rows, cand_rows)
    anchor = baseline_neg(base_rows)
    return {
        "clip": path.stem,
        "bd_rate": bd_rate(points(base_rows), points(cand_rows)),
        "xpsnr": bd_rate(points(base_rows, "xpsnr_y"), points(cand_rows, "xpsnr_y")),
        "ssim": bd_rate(points(base_rows, "ssim"), points(cand_rows, "ssim")),
        "cambi": cambi_delta(base_rows, cand_rows, anchor_neg=anchor),
        "vmaf_low5": cambi_delta(base_rows, cand_rows, key="vmaf_low5", anchor_neg=anchor),
        "base_seconds": base_seconds,
        "candidate_seconds": cand_seconds,
        "measured": len(cand_rows),
    }


def run_summary(
    tool: Tool,
    *,
    encoder: str,
    variants: Sequence[Variant],
    clips_tune: Sequence[Path],
    clips_holdout: Sequence[Path],
    qualities: Sequence[float] = QUALITY_GRID,
    tune_allocated: int | None = None,
) -> list[dict[str, Any]]:
    """`curve` 캐시 행에서 표본별 BD-Rate, 중앙값, 시간 비율, 판정(4.4절 summary)

    - `tune_allocated`는 조정용 배정 표본 수. 폴더에 없는 표본도 분모에 넣어 커버리지를 낮춤
    """
    base = base_variant(variants)
    candidates = [variant for variant in variants if variant.options]
    records: list[dict[str, Any]] = []
    for variant in candidates:
        tune_rows = [summarize_variant(tool, path, encoder, variant, base, qualities) for path in clips_tune]
        holdout_rows = [summarize_variant(tool, path, encoder, variant, base, qualities) for path in clips_holdout]
        time_ratio = time_ratio_of(tune_rows)
        verdict, reason = decide(tune_rows, holdout_rows, time_ratio, allocated_tune=tune_allocated)
        records.append(
            {
                "variant": variant.name,
                "per_clip": tune_rows,
                "median_bd_rate": median_bd_rate(tune_rows),
                "worst": worst_of(holdout_rows),
                "time_ratio": round(time_ratio, 3),
                "verdict": verdict,
                "reason": reason,
            }
        )
    return records


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """명령줄 인자 해석(4.4절 공통 인자와 하위 명령)"""
    parser = argparse.ArgumentParser(description="정책 측정 도구(noop, curve, summary, gop, tenbit, level, scale, decode, constants, baseline)")
    parser.add_argument(
        "command",
        choices=("noop", "curve", "summary", "gop", "tenbit", "level", "scale", "decode", "constants", "baseline"),
    )
    parser.add_argument("--clips-dir", type=Path, required=True, help="실측 클립 폴더(읽기만 함)")
    parser.add_argument("--out-dir", type=Path, required=True, help="출력 폴더(임시)")
    parser.add_argument("--set", dest="set_name", choices=("tune", "holdout"), default="tune")
    parser.add_argument("--clips", default="", help="쉼표 구분 표본 접두사")
    parser.add_argument("--encoder", default="hevc_nvenc", help="인코더 이름")
    parser.add_argument("--max-minutes", type=float, default=None, help="이어 하기 시간 예산(분, 없으면 제한 없이 끝까지)")
    parser.add_argument("--variant", action="append", default=[], help="이름=옵션=값,옵션=값")
    parser.add_argument(
        "--qualities",
        default=None,
        help="baseline 품질값 목록(쉼표 구분, 예: 34,38,42). 없으면 기본 격자",
    )
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg 실행 파일")
    parser.add_argument("--ffprobe", default="ffprobe", help="ffprobe 실행 파일")
    return parser.parse_args(argv)


def build_tool(args: argparse.Namespace) -> Tool:
    """인자에서 측정 환경과 도구를 구성"""
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    env = Env(clips_dir=args.clips_dir, out_dir=out_dir, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    return Tool(
        env,
        runner=subprocess_runner,
        ffmpeg_version=ffmpeg_version_line(args.ffmpeg),
        max_minutes=args.max_minutes,
        reference_provider=reference_provider(env),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 진입점. 시간 때문에 남으면 3, 실패하면 1

    - 하위 명령 실행기는 `policy_modes`에 있음. 그 모듈이 이 모듈을 기반으로 하므로
      모듈 수준에서 가져오면 순환 참조가 되어 호출할 때 가져옴
    """
    from importlib import import_module

    dispatch = import_module("scripts.policy_modes").dispatch
    args = parse_args(argv)
    if not args.clips_dir.is_dir():
        print(f"클립 폴더가 없습니다: {args.clips_dir}", file=sys.stderr)
        return EXIT_FAIL
    try:
        variants = [parse_variant(text) for text in args.variant]
        qualities = parse_qualities(args.command, args.qualities)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return EXIT_FAIL
    tool = build_tool(args)
    clips = tuple(part.strip() for part in args.clips.split(",") if part.strip())
    records = dispatch(
        tool, command=args.command, encoder=args.encoder,
        variants=variants, clip_prefixes=clips, set_name=args.set_name,
        qualities=qualities,
    )
    output = Path(tool.env.out_dir, f"{args.command}.json")
    merged = merge_records(output, records)
    if records or merged:
        output.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"결과 저장: {output}")
    if tool.stopped:
        return EXIT_TIME_LEFT
    return EXIT_FAIL if has_failures(records) else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

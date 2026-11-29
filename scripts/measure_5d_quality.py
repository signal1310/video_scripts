"""5d-1 스케일러, 연속 배율, 10-bit SDR, AV1, 레벨 사전 실측 스크립트

- 클립 폴더와 출력 폴더는 인자로만 받고 `_ref`는 읽기만 함
- 세그먼트 인코딩은 제품 인자(`build_encode_plan`, `build_sample_ffmpeg_args`)를 재사용
- 왕복 비교는 6초 구간을 무손실로 뽑은 기준 파일에 `scale` 왕복과 지표 필터를 한 번에 적용(결정 19)
- 일반화 `maxrate`는 켜지 않아 스케일러의 크기와 화질 영향만 봄
- 레벨 모드는 `scripts/measure_5d_level.py`가, 10-bit 모드는 `scripts/measure_5d_tenbit.py`가, AV1 비교는 `scripts/measure_5d_av1.py`가 맡고, 이 모듈은 그 세 모드가 쓰는 변형 인자와 지표 헬퍼를 제공
- 사용 예(경로는 모두 인자로 받음):
  python -I -X utf8 scripts/measure_5d_quality.py --clips-dir <클립 폴더> --mode scaler
  python -I -X utf8 scripts/measure_5d_quality.py --clips-dir <클립 폴더> --mode continuous
  python -I -X utf8 scripts/measure_5d_quality.py --clips-dir <클립 폴더> --mode tenbit
  python -I -X utf8 scripts/measure_5d_quality.py --clips-dir <클립 폴더> --mode av1
  python -I -X utf8 scripts/measure_5d_quality.py --clips-dir <클립 폴더> --mode level
  python -I -X utf8 scripts/measure_5d_quality.py --mode tenbit --summary <요약 폴더>
  python -I -X utf8 scripts/measure_5d_quality.py --cleanup
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import Any

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.frame_analysis_common import (  # noqa: E402
    Cache,
    ClipFacts,
    Env,
    MetricValue,
    read_metric_log,
)

from src.core.config import CONTAINER_POLICY_MP4, ClassifierConfig  # noqa: E402
from src.core.encode.encode_plan import build_encode_plan  # noqa: E402
from src.core.encode.ffmpeg_command import build_sample_ffmpeg_args  # noqa: E402
from src.core.evaluation.downscale_resolver import (  # noqa: E402
    _select_bitrate_fit_tier,  # pyright: ignore[reportPrivateUsage]
    select_output_candidate,
)
from src.core.evaluation.quality_metrics import calc_optimal_pair  # noqa: E402
from src.core.quality_probe import (  # noqa: E402
    LOG_NAME_SSIM,
    LOG_NAME_VMAF,
    METRIC_INPUT_LABELS,
    METRIC_SSIM,
    METRIC_VMAF,
    build_metric_filter,
    build_segment_metric_filter,
    vmaf_model_for,
)
from src.core.resolution_tiers import (  # noqa: E402
    MIN_DOWNSCALE_AREA_RATIO,
    OUTPUT_DIM_ALIGN,
    RESOLUTION_TIER_BY_KEY,
    ResolutionTier,
    build_scale_expression,
    calc_scaled_dimensions,
    is_meaningful_downscale,
    orientation_of,
    scale_filter,
)

ENCODER: str = "hevc_nvenc"
SEGMENT_START_SEC: float = 10.0
SEGMENT_SEC: float = 6.0
CROP_DETECT_SEC: float = 2.0
# - 왕복 복원은 두 실험에서 같은 방식으로 고정해 두 값의 차이를 인코더 손실만 남김
UPSCALE_ALGORITHM: str = "bicubic"
SCALER_QUALITIES: tuple[float, ...] = (22.0, 26.0)
SCALER_ALGORITHMS: tuple[str, ...] = ("bicubic", "lanczos", "spline")
SCALER_CLIPS: tuple[tuple[str, str], ...] = (
    ("video1", "1080p"),
    ("video4", "1080p"),
    ("video10_normal_phone", "1080p"),
    ("video7", "720p"),
    ("video13_animation", "720p"),
)
CONTINUOUS_QUALITY: float = 22.0
FOUR_K_MIN_LONG_SIDE: int = 3840
FULL_HD_MIN_LONG_SIDE: int = 1920
# - 최대 해상도 기준 표는 1080p 상한에서 비 16:9, 여백 표본의 출력 크기 차이를 봄
MAX_RESOLUTION_BASES: tuple[str, ...] = ("short_side", "pixel_area", "box")
MAX_RESOLUTION_BASIS_TIER: str = "1080p"
MAX_RESOLUTION_BASIS_SAMPLES: tuple[tuple[str, int, int], ...] = (
    ("video2_3840x1920", 3840, 1920),
    ("video5_active_1216x2160", 1216, 2160),
    ("synthetic_2560x1080", 2560, 1080),
)
PIXEL_AREA_SCALE_DENOMINATOR: int = 10_000
CONTINUOUS_ENCODE_CLIPS_4K: tuple[str, ...] = ("video1", "video4")
CONTINUOUS_ENCODE_CLIPS_1080P: tuple[str, ...] = ("video7", "video13_animation")
FAILURE_TAIL_CHARS: int = 400
BYTES_PER_MB: float = 1024.0 * 1024.0
# - 비교 변형 인자에서 빌드가 넣는 덮어쓰기 방지 플래그. 다시 쓰는 비교 행은 이 플래그를 뺌
VARIANT_DROP_FLAGS: tuple[str, ...] = ("-n",)
# - 빌드가 출력 경로가 붙은 지점을 `-pix_fmt out.mp4`로 써서 지우므로, 지워졌을 때 포맷/필터 값을 붙이는 위치
# - 필터가 없어 `-filter:v:0`이 사라진 축소 없는 행은 컨테이너 태그 옵션 앞에 넣음
VARIANT_INSERT_AHEAD: tuple[str, ...] = ("-filter:v:0", "-tag:v:0")
VARIANT_FLAG_INTERFACES: dict[str, str] = {"-pix_fmt:v:0": "pix_fmt", "-filter:v:0": "scale"}
# - 10-bit 모드: 10비트 SDR 표본 하나에서 8비트/10비트와 원본/720p 축소를 같은 조건으로 비교
TENBIT_CLIP: str = "video16_hevc_10bit_sdr"
TENBIT_QUALITIES: tuple[float, ...] = (22.0, 26.0)
TENBIT_PROFILE: str = "main10"
TENBIT_ALT_ENCODERS: tuple[str, ...] = ("h264_nvenc", "libx264")
AV1_ENCODER_NAME: str = "libsvtav1"
# - mode별 run_* 함수를 가진 지연 임포트 모듈
AUX_MODE_MODULES: dict[str, str] = {
    "level": "scripts.measure_5d_level",
    "tenbit": "scripts.measure_5d_tenbit",
    "av1": "scripts.measure_5d_av1",
}


def build_variant_args(
    env: Env,
    facts: ClipFacts,
    variant: dict[str, Any],
    *,
    out_name: str,
    start_sec: float = SEGMENT_START_SEC,
    duration_sec: float = SEGMENT_SEC,
) -> list[str]:
    """10-bit/AV1 비교 변형 하나의 제품 인자(출력 경로만 바꾼 사본)

    - `pixel_format`, `profile`, `preset`은 비교 조건을 한 자리로 좁히려고 덮어쓰는 값이며 None이면 제품 인자 그대로
    - AV1 인코더는 제품 선택지에서 아직 꺼져 있어 계획 빌더가 거부하므로, 계획은 기준 HEVC로 만들고 인코더 이름만 바꿈
    """
    plan = build_encode_plan(
        source_path=str(facts.path),
        part_path="unused.mp4",
        output_path="unused.mp4",
        source_ext=facts.path.suffix.lower().lstrip("."),
        encoder=ENCODER if str(variant["encoder"]) == AV1_ENCODER_NAME else str(variant["encoder"]),
        quality=float(variant["quality"]),
        fps=facts.props.fps,
        layout=facts.layout,
        container_policy=CONTAINER_POLICY_MP4,
        tag_value="",
        output_size=variant["output_size"],
        scale_filter=variant["scale_expr"],
    )
    if variant["encoder"] != plan.encoder:
        plan = replace(plan, encoder=str(variant["encoder"]))
    if variant["pixel_format"] is not None:
        plan = replace(plan, pixel_format=str(variant["pixel_format"]))
    args = build_sample_ffmpeg_args(
        plan,
        start_sec=start_sec,
        duration_sec=duration_sec,
        part_path=str(Path(env.out_dir, out_name)),
        quality=float(variant["quality"]),
        ffmpeg_executable=env.ffmpeg,
    )
    if variant["profile"] is not None:
        set_video_option(args, "-profile:v:0", str(variant["profile"]))
    if variant["preset"] is not None:
        set_video_option(args, "-preset:v:0", str(variant["preset"]))
    return args


def set_video_option(args: list[str], flag: str, value: str) -> None:
    """출력 영상 옵션 값 하나를 바꾸고, 없던 옵션이면 인코더 이름 바로 뒤에 넣음"""
    if flag in args:
        args[args.index(flag) + 1] = value
        return
    codec_index = args.index("-c:v:0")
    args[codec_index + 2 : codec_index + 2] = [flag, value]


def run_capture(args: list[str], work_dir: Path) -> tuple[int, str]:
    """표준 오류를 자르지 않고 모두 받는 실행기(형식 협상 줄 확인용)"""
    completed = subprocess.run(
        args,
        cwd=str(work_dir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        check=False,
    )
    return completed.returncode, completed.stderr.decode("utf-8", errors="replace")


def probe_video(env: Env, path: Path) -> dict[str, Any]:
    """ffprobe로 픽셀 형식, 프로파일, 원시 비트 수 확인"""
    args = [
        env.ffprobe,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=pix_fmt,profile,bits_per_raw_sample",
        "-of",
        "json",
        str(path),
    ]
    completed = subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False
    )
    try:
        data: object = json.loads(completed.stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return {"pix_fmt": None, "profile": None, "raw_bits": None}
    streams = data.get("streams") if isinstance(data, dict) else None
    stream = streams[0] if isinstance(streams, list) and streams else None
    if not isinstance(stream, dict):
        return {"pix_fmt": None, "profile": None, "raw_bits": None}
    return {
        "pix_fmt": stream.get("pix_fmt"),
        "profile": stream.get("profile"),
        "raw_bits": stream.get("bits_per_raw_sample"),
    }


def encode_variant(
    env: Env,
    facts: ClipFacts,
    variant: dict[str, Any],
    *,
    out_name: str,
    start_sec: float = SEGMENT_START_SEC,
    duration_sec: float = SEGMENT_SEC,
) -> tuple[Path, int, float, int, str]:
    """비교 변형 하나를 제품 인자 사본으로 인코딩하고 출력 경로, 크기, 소요, 종료 코드, 오류 꼬리 반환

    - 출력 파일은 기존 것이 있으면 지우고, 실패해도 남은 부분 파일 크기를 0으로 봄
    - 덮어쓰기 방지 플래그를 떼는 것은 호출자가 출력 옵션 복원과 함께 맡음
    """
    out_path = Path(env.out_dir, out_name)
    out_path.unlink(missing_ok=True)
    args = build_variant_args(env, facts, variant, out_name=out_name, start_sec=start_sec, duration_sec=duration_sec)
    outcome = env.encode_runner(drop_overwrite_flags(args), str(env.out_dir))
    size = out_path.stat().st_size if outcome.returncode == 0 and out_path.exists() else 0
    return out_path, size, outcome.seconds, outcome.returncode, outcome.stderr[-FAILURE_TAIL_CHARS:]


def drop_overwrite_flags(args: list[str]) -> list[str]:
    """제품 인자 사본에서 덮어쓰기 방지 플래그(`-n`)를 뺀 목록

    - 변형 비교는 같은 이름의 출력 파일을 다시 쓰므로 `-n`이 있으면 두 번째 실행부터 실패함
    """
    return [argument for argument in args if argument not in VARIANT_DROP_FLAGS]


def restore_output_option_args(args: list[str], variant: dict[str, Any]) -> list[str]:
    """빌드가 지운 출력 경로 옵션(`-pix_fmt`, `-filter:v:0`)을 다시 붙인 인자 사본

    - 출력 경로가 붙은 옵션은 빌드가 지우므로, 다음 옵션 자리 바로 앞에 포맷과 축소 필터를 넣어 순서를 지킴
    """
    restored = list(args)
    for flag, interface in VARIANT_FLAG_INTERFACES.items():
        value = variant["pixel_format"] if interface == "pix_fmt" else variant["scale_expr"]
        if value is None or flag in restored:
            continue
        index = next(index for index, argument in enumerate(restored) if argument in VARIANT_INSERT_AHEAD)
        restored[index:index] = [flag, str(value)]
    return restored


def measure_file_metric(
    env: Env,
    *,
    distorted: Path,
    reference: Path,
    metric: str,
    model: str,
    upscale_size: tuple[int, int] | None,
) -> MetricValue:
    """인코딩 결과를 기준 해상도로 되돌려 기준 파일과 비교"""
    log_name = LOG_NAME_VMAF if metric == METRIC_VMAF else LOG_NAME_SSIM
    log_path = Path(env.out_dir, log_name)
    log_path.unlink(missing_ok=True)
    args = [
        env.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i",
        str(distorted),
        "-i",
        str(reference),
        "-lavfi",
        build_segment_metric_filter(
            metric,
            model=model,
            log_name=log_name,
            upscale_size=upscale_size,
            algorithm=UPSCALE_ALGORITHM,
        ),
        "-f",
        "null",
        "-",
    ]
    outcome = env.metric_runner(args, str(env.out_dir))
    return read_metric_log(log_path, metric, outcome)


def measure_scale_only(
    env: Env,
    *,
    reference: Path,
    output_size: tuple[int, int],
    source_size: tuple[int, int],
    algorithm: str,
    metric: str,
    model: str,
) -> MetricValue:
    """인코딩 없이 축소와 복원만 적용한 왕복 지표(스케일러 손실 분리)"""
    log_name = LOG_NAME_VMAF if metric == METRIC_VMAF else LOG_NAME_SSIM
    log_path = Path(env.out_dir, log_name)
    log_path.unlink(missing_ok=True)
    downscale = scale_filter(str(output_size[0]), str(output_size[1]), algorithm)
    upscale = scale_filter(str(source_size[0]), str(source_size[1]), UPSCALE_ALGORITHM)
    # - 지표 필터의 기본 입력 레이블을 축소, 복원을 거친 레이블로 바꿈
    metric_part = build_metric_filter(metric, model=model, log_name=log_name).replace(
        METRIC_INPUT_LABELS, "[sc][ref]", 1
    )
    args = [
        env.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i",
        str(reference),
        "-lavfi",
        f"[0:v]split=2[ref][dist];[dist]{downscale},{upscale}[sc];{metric_part}",
        "-f",
        "null",
        "-",
    ]
    outcome = env.metric_runner(args, str(env.out_dir))
    return read_metric_log(log_path, metric, outcome)


def measure_metrics(runner: Callable[[str], MetricValue], model: str) -> dict[str, Any]:
    """VMAF와 SSIM을 차례로 재고 점수, dB, 실패 코드만 남김"""
    values: dict[str, Any] = {}
    for metric in (METRIC_VMAF, METRIC_SSIM):
        measured = runner(metric)
        values[metric] = measured.score
        if metric == METRIC_SSIM:
            values["ssim_db"] = measured.db
        values[f"{metric}_returncode"] = measured.returncode
    values["model"] = model
    return values


def cached_row(cache: Cache, key: str, factory: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """캐시에 없는 측정만 실행하고 결과 기록 반환"""
    hit = cache.get(key)
    if hit is not None:
        print(f"cache {key}", flush=True)
        return hit
    row = factory()
    cache.put(key, row)
    return row


def size_fields(size_bytes: int) -> dict[str, Any]:
    """바이트 크기를 MB와 kbps로 환산"""
    if size_bytes <= 0:
        return {"bytes": 0, "mb": None, "kbps": None}
    return {
        "bytes": size_bytes,
        "mb": round(size_bytes / BYTES_PER_MB, 2),
        "kbps": round(size_bytes * 8 / SEGMENT_SEC / 1000, 1),
    }


def measure_scaler_row(
    env: Env,
    facts: ClipFacts,
    *,
    quality: float,
    algorithm: str,
    tier_key: str,
    reference: Path | None,
) -> dict[str, Any]:
    """알고리즘 하나의 축소 인코딩 한 행(크기, VMAF, SSIM, 소요)"""
    tier = RESOLUTION_TIER_BY_KEY[tier_key]
    out_w, out_h = calc_scaled_dimensions(facts.props.width, facts.props.height, tier)
    source_size = (facts.props.width, facts.props.height)
    row: dict[str, Any] = {
        "clip": facts.label,
        "source_size": list(source_size),
        "quality": quality,
        "algorithm": algorithm,
        "tier": tier_key,
        "output_size": [out_w, out_h],
    }
    if reference is None:
        row["error"] = "reference"
        return row
    out_name = f"{facts.index}_scaler_q{quality:g}_{algorithm}.mp4"
    _path, size, seconds, returncode, stderr = encode_variant(
        env,
        facts,
        {
            "encoder": ENCODER,
            "quality": quality,
            "scale_expr": build_scale_expression(tier, algorithm),
            "output_size": (out_w, out_h),
            "pixel_format": None,
            "profile": None,
            "preset": None,
        },
        out_name=out_name,
    )
    row.update(size_fields(size))
    row["seconds"] = round(seconds, 2)
    row["returncode"] = returncode
    if size <= 0:
        row["error"] = stderr
        return row
    model = vmaf_model_for(facts.props.width, facts.props.height)
    distorted = Path(env.out_dir, out_name)
    row.update(
        measure_metrics(
            lambda metric: measure_file_metric(
                env,
                distorted=distorted,
                reference=reference,
                metric=metric,
                model=model,
                upscale_size=source_size,
            ),
            model,
        )
    )
    print(
        f"scaler {facts.label} q{quality:g} {algorithm} {out_w}x{out_h} "
        f"mb={row['mb']} kbps={row['kbps']} vmaf={row['vmaf']} ssim={row['ssim']}",
        flush=True,
    )
    distorted.unlink(missing_ok=True)
    return row


def measure_scale_only_row(
    env: Env,
    facts: ClipFacts,
    *,
    algorithm: str,
    tier_key: str,
    reference: Path | None,
) -> dict[str, Any]:
    """인코딩 없는 축소 왕복 한 행"""
    tier = RESOLUTION_TIER_BY_KEY[tier_key]
    out_w, out_h = calc_scaled_dimensions(facts.props.width, facts.props.height, tier)
    source_size = (facts.props.width, facts.props.height)
    row: dict[str, Any] = {
        "clip": facts.label,
        "source_size": list(source_size),
        "algorithm": algorithm,
        "tier": tier_key,
        "output_size": [out_w, out_h],
    }
    if reference is None:
        row["error"] = "reference"
        return row
    model = vmaf_model_for(facts.props.width, facts.props.height)
    row.update(
        measure_metrics(
            lambda metric: measure_scale_only(
                env,
                reference=reference,
                output_size=(out_w, out_h),
                source_size=source_size,
                algorithm=algorithm,
                metric=metric,
                model=model,
            ),
            model,
        )
    )
    print(
        f"roundtrip {facts.label} {algorithm} {out_w}x{out_h} vmaf={row['vmaf']} ssim={row['ssim']}",
        flush=True,
    )
    return row


def cleanup_clip_files(env: Env, facts: ClipFacts) -> None:
    """클립 하나의 측정 결과와 기준 파일 제거"""
    for prefix in (f"{facts.index}_", f"ref_{facts.label}_"):
        for path in Path(env.out_dir).iterdir():
            if path.is_file() and path.name.startswith(prefix):
                path.unlink(missing_ok=True)


def run_scaler(env: Env) -> dict[str, Any]:
    """클립별 3개 알고리즘 인코딩과 축소 왕복 비교"""
    records: list[dict[str, Any]] = []
    for index, (name, tier_key) in enumerate(SCALER_CLIPS):
        paths = env.select((name,), 1)
        if not paths:
            records.append({"clip": name, "error": "clip"})
            continue
        facts = env.load(paths[0], 100 + index)
        reference = env.reference_segment(facts, SEGMENT_START_SEC, SEGMENT_SEC)
        for algorithm in SCALER_ALGORITHMS:
            records.append(
                cached_row(
                    env.cache,
                    f"scaler|{facts.label}|roundtrip-{algorithm}-{tier_key}",
                    lambda facts=facts, algorithm=algorithm, tier_key=tier_key, reference=reference: (
                        measure_scale_only_row(env, facts, algorithm=algorithm, tier_key=tier_key, reference=reference)
                    ),
                )
            )
            for quality in SCALER_QUALITIES:
                records.append(
                    cached_row(
                        env.cache,
                        f"scaler|{facts.label}|q{quality:g}-{algorithm}-{tier_key}",
                        lambda facts=facts, quality=quality, algorithm=algorithm, tier_key=tier_key, reference=reference: (
                            measure_scaler_row(
                                env,
                                facts,
                                quality=quality,
                                algorithm=algorithm,
                                tier_key=tier_key,
                                reference=reference,
                            )
                        ),
                    )
                )
        cleanup_clip_files(env, facts)
    return {"records": records}


def continuous_dimensions(
    width: int,
    height: int,
    source_ratio: float,
    alpha: float,
    low_ratio: float,
) -> tuple[float, tuple[int, int]] | None:
    """결정 5 연속 배율 s와 4배수 내림 출력 크기. 축소가 아니면 None

    - 저화질 원본(r_src < r_low)만 축소 대상이며, 배율이 1 이상이면 축소하지 않음
    - width, height는 결정 5와 결정 20의 기준인 활성 화면 크기를 넘김
    """
    if source_ratio <= 0 or low_ratio <= 0 or alpha <= 0:
        return None
    scale = (source_ratio / low_ratio) ** (1.0 / (2.0 * alpha))
    if scale >= 1.0:
        return None
    out_w = (Fraction(width) * Fraction(scale) // OUTPUT_DIM_ALIGN) * OUTPUT_DIM_ALIGN
    out_h = (Fraction(height) * Fraction(scale) // OUTPUT_DIM_ALIGN) * OUTPUT_DIM_ALIGN
    if out_w <= 0 or out_h <= 0:
        return None
    return scale, (int(out_w), int(out_h))


def align_down(width: int, height: int, scale: Fraction) -> tuple[int, int]:
    """배율을 적용한 크기를 4배수로 내림(제품 `calc_scaled_dimensions`와 같은 규칙)"""
    out_w = (Fraction(width) * scale // OUTPUT_DIM_ALIGN) * OUTPUT_DIM_ALIGN
    out_h = (Fraction(height) * scale // OUTPUT_DIM_ALIGN) * OUTPUT_DIM_ALIGN
    return int(out_w), int(out_h)


def max_resolution_dimensions(width: int, height: int, tier: ResolutionTier, basis: str) -> tuple[int, int]:
    """최대 해상도 기준 하나(`short_side`, `pixel_area`, `box`)로 규격 상한에 맞춘 출력 크기

    - 확대는 하지 않고 4배수로 내림
    - `pixel_area`는 규격의 짧은 변 x 긴 변 화소 수를 상한으로 두고 제곱근 배율을 씀(면적만 같은 축소)
    """
    if basis == "short_side":
        short = min(width, height)
        scale = Fraction(1) if short <= tier.short_side else Fraction(tier.short_side, short)
    elif basis == "pixel_area":
        cap_pixels = tier.short_side * tier.long_side
        pixels = width * height
        ratio = 1.0 if pixels <= cap_pixels else math.sqrt(cap_pixels / pixels)
        scale = Fraction(ratio).limit_denominator(PIXEL_AREA_SCALE_DENOMINATOR)
    elif basis == "box":
        box_w, box_h = tier.box(orientation_of(width, height))
        scale = min(Fraction(1), Fraction(box_w, width), Fraction(box_h, height))
    else:
        raise ValueError(f"알 수 없는 최대 해상도 기준: {basis}")
    return align_down(width, height, scale)


def basis_rows(samples: tuple[tuple[str, int, int], ...]) -> list[dict[str, Any]]:
    """표본 크기별 최대 해상도 기준 세 가지의 1080p 상한 출력 크기와 면적 비(순수 계산)"""
    tier = RESOLUTION_TIER_BY_KEY[MAX_RESOLUTION_BASIS_TIER]
    rows: list[dict[str, Any]] = []
    for name, width, height in samples:
        row: dict[str, Any] = {"sample": name, "size": [width, height], "tier": tier.key}
        for basis in MAX_RESOLUTION_BASES:
            size = max_resolution_dimensions(width, height, tier, basis)
            row[basis] = {"size": list(size), "area_ratio": round(size[0] * size[1] / (width * height), 4)}
        rows.append(row)
    return rows


def guard_blocks(width: int, height: int, output_size: tuple[int, int]) -> bool:
    """미세 축소 가드(95%)가 막는 크기인지, 제품 판정과 같은 정확 산술로 계산"""
    return Fraction(output_size[0] * output_size[1]) > MIN_DOWNSCALE_AREA_RATIO * width * height


def describe_clip(env: Env, facts: ClipFacts, config: ClassifierConfig) -> dict[str, Any]:
    """활성 화면 기준 연속 배율 크기와 비트레이트 맞춤 고정 규격 크기 비교

    - 비율, 출력 크기, 가드를 모두 활성 화면 크기(M2)로 계산해 기준을 섞지 않음
    - 제품 결과(`today_size`)는 판정이 고른 후보의 실제 출력 크기(연속 배율 포함)를 그대로 씀
    - 고정 규격 비교(`fit_size`)는 제품의 고정 규격 선택기만 써서 최대 해상도 후보와 연속 배율 후보를 섞지 않음
    - 연속 축소는 저화질(r_src < r_low) 후보에서만 비트레이트 맞춤 고정 규격(`fit_tier`)과 비교함
    """
    crop = env.cropdetect(facts, SEGMENT_START_SEC, CROP_DETECT_SEC)
    active_w = crop[0] if crop is not None else facts.props.width
    active_h = crop[1] if crop is not None else facts.props.height
    active = replace(facts.props, width=active_w, height=active_h)
    source_opt, _target_opt = calc_optimal_pair(active, config)
    source_ratio = facts.props.vid_kbps / source_opt if source_opt > 0 else 0.0
    low_ratio = config.thresholds.low_bitrate_ratio
    row: dict[str, Any] = {
        "clip": facts.label,
        "source_size": [facts.props.width, facts.props.height],
        "active_size": [active_w, active_h],
        "crop": list(crop) if crop is not None else None,
        "vid_kbps": facts.props.vid_kbps,
        "source_opt_kbps": source_opt,
        "source_ratio": round(source_ratio, 3),
        "low_bitrate": source_ratio < low_ratio,
        "continuous_scale": None,
        "continuous_size": None,
        "continuous_blocked": False,
    }
    continuous = continuous_dimensions(
        active_w,
        active_h,
        source_ratio,
        config.bitrate_model.area_scaling_exponent,
        low_ratio,
    )
    if continuous is not None:
        scale, size = continuous
        row["continuous_scale"] = round(scale, 4)
        row["continuous_size"] = list(size)
        row["continuous_blocked"] = guard_blocks(active_w, active_h, size)
    default_candidate = select_output_candidate(active, config, source_ratio)
    row["today_tier"] = None
    row["today_size"] = None
    if default_candidate is not None:
        row["today_tier"] = default_candidate.tier.key
        row["today_size"] = list(default_candidate.output_size)
    # - 비교 대상은 제품 기본값에서 비트레이트 맞춤을 켰을 때 고르는 고정 규격. 연속 배율 후보는 넣지 않음
    fit_config = replace(config, encode=replace(config.encode, auto_downscale_by_bitrate=True))
    fit_tier = _select_bitrate_fit_tier(active, fit_config, source_ratio)
    row["fit_tier"] = None
    row["fit_size"] = None
    row["fit_meaningful"] = False
    if fit_tier is not None:
        row["fit_tier"] = fit_tier.key
        row["fit_size"] = list(calc_scaled_dimensions(active_w, active_h, fit_tier))
        row["fit_meaningful"] = is_meaningful_downscale(active_w, active_h, fit_tier)
    row["continuous_vs_fit"] = continuous_vs_fit(row)
    print(
        f"clip {facts.label} {facts.props.width}x{facts.props.height} active={active_w}x{active_h} "
        f"r={row['source_ratio']} low={row['low_bitrate']} s={row['continuous_scale']} "
        f"size={row['continuous_size']} blocked={row['continuous_blocked']} today={row['today_tier']} "
        f"fit={row['fit_tier']} {row['continuous_vs_fit']}",
        flush=True,
    )
    return row


def continuous_vs_fit(row: dict[str, Any]) -> str:
    """연속 크기와 비트레이트 맞춤 고정 규격 크기의 비교 판정

    - 저화질 후보가 아니면 연속 축소 자체가 없으므로 비교하지 않음
    - 비트레이트 맞춤이 의미 있는 규격을 고르지 않으면 비교할 고정 크기가 없음
    """
    if not row["low_bitrate"]:
        return "not-low-bitrate"
    if row["continuous_size"] is None:
        return "continuous-none"
    if row["continuous_blocked"]:
        return "guard-blocked"
    if row["fit_size"] is None or not row["fit_meaningful"]:
        return "fit-none"
    continuous_area = row["continuous_size"][0] * row["continuous_size"][1]
    fit_area = row["fit_size"][0] * row["fit_size"][1]
    if continuous_area > fit_area:
        return "fit-smaller"
    if continuous_area < fit_area:
        return "continuous-smaller"
    return "same-size"


def measure_continuous_row(
    env: Env,
    facts: ClipFacts,
    *,
    variant: str,
    output_size: tuple[int, int] | None,
    reference: Path | None,
) -> dict[str, Any]:
    """연속 크기 또는 고정 규격 크기 하나를 인코딩하고 지표 기록"""
    source_size = (facts.props.width, facts.props.height)
    size_pair = output_size if output_size is not None else source_size
    row: dict[str, Any] = {
        "clip": facts.label,
        "variant": variant,
        "output_size": list(size_pair),
        "quality": CONTINUOUS_QUALITY,
    }
    if reference is None:
        row["error"] = "reference"
        return row
    scale_expr = None
    if size_pair != source_size:
        scale_expr = scale_filter(str(size_pair[0]), str(size_pair[1]), "bicubic")
    out_name = f"{facts.index}_cont_{variant}.mp4"
    _path, size, seconds, returncode, stderr = encode_variant(
        env,
        facts,
        {
            "encoder": ENCODER,
            "quality": CONTINUOUS_QUALITY,
            "scale_expr": scale_expr,
            "output_size": output_size,
            "pixel_format": None,
            "profile": None,
            "preset": None,
        },
        out_name=out_name,
    )
    row.update(size_fields(size))
    row["seconds"] = round(seconds, 2)
    row["returncode"] = returncode
    if size <= 0:
        row["error"] = stderr
        return row
    model = vmaf_model_for(facts.props.width, facts.props.height)
    distorted = Path(env.out_dir, out_name)
    row.update(
        measure_metrics(
            lambda metric: measure_file_metric(
                env,
                distorted=distorted,
                reference=reference,
                metric=metric,
                model=model,
                upscale_size=None if size_pair == source_size else source_size,
            ),
            model,
        )
    )
    print(
        f"continuous {facts.label} {variant} {row['output_size']} mb={row['mb']} "
        f"kbps={row['kbps']} vmaf={row['vmaf']} ssim={row['ssim']}",
        flush=True,
    )
    distorted.unlink(missing_ok=True)
    return row


def pick_encode_clips(rows: list[dict[str, Any]]) -> list[str]:
    """연속 크기와 비트레이트 맞춤 고정 규격 크기를 함께 인코딩할 클립 선정

    - 연속 축소가 나오는 저화질 클립을 먼저 넣고, 비교할 고정 규격이 있는 클립으로 4K 2개, 1080p 2개를 채움
    - 연속 식이 축소를 내놓지 않는 클립도 고정 규격 비교를 위해 넣음(연속 식의 판정 자체가 기록 대상)
    """
    long_side = {row["clip"]: max(row["source_size"]) for row in rows}
    eligible = [row["clip"] for row in rows if row.get("fit_size") is not None and row["clip"] in long_side]
    continuous = [
        row["clip"] for row in rows if row.get("continuous_size") is not None and not row["continuous_blocked"]
    ]
    four_k = tuple(name for name in eligible if long_side[name] >= FOUR_K_MIN_LONG_SIDE)
    full_hd = tuple(name for name in eligible if FULL_HD_MIN_LONG_SIDE <= long_side[name] < FOUR_K_MIN_LONG_SIDE)
    picked: list[str] = []
    for group in (tuple(continuous) + CONTINUOUS_ENCODE_CLIPS_4K + four_k, CONTINUOUS_ENCODE_CLIPS_1080P + full_hd):
        for name in group[:2]:
            if name in eligible and name not in picked:
                picked.append(name)
    return picked


def run_continuous(env: Env) -> dict[str, Any]:
    """전체 클립의 연속 배율 크기와 가드 영향, 고른 클립의 두 크기 인코딩"""
    config = ClassifierConfig()
    records: list[dict[str, Any]] = []
    for index, path in enumerate(env.select(())):
        facts = env.load(path, 200 + index)
        records.append(
            cached_row(
                env.cache,
                f"continuous|{facts.label}|describe",
                lambda facts=facts: describe_clip(env, facts, config),
            )
        )
    picked = pick_encode_clips(records)
    print(f"continuous encode clips={picked}", flush=True)
    encodes: list[dict[str, Any]] = []
    for index, name in enumerate(picked):
        paths = env.select((name,), 1)
        row = next(item for item in records if item["clip"] == name)
        if not paths:
            encodes.append({"clip": name, "error": "clip"})
            continue
        facts = env.load(paths[0], 300 + index)
        reference = env.reference_segment(facts, SEGMENT_START_SEC, SEGMENT_SEC)
        variants: tuple[tuple[str, tuple[int, int] | None], ...] = (
            ("continuous", tuple(row["continuous_size"]) if row["continuous_size"] else None),
            ("fit", tuple(row["fit_size"]) if row["fit_size"] else None),
        )
        for variant, size in variants:
            encodes.append(
                cached_row(
                    env.cache,
                    f"continuous|{facts.label}|encode-{variant}",
                    lambda facts=facts, variant=variant, size=size, reference=reference: measure_continuous_row(
                        env, facts, variant=variant, output_size=size, reference=reference
                    ),
                )
            )
        cleanup_clip_files(env, facts)
    candidates = [row["clip"] for row in records if row.get("continuous_size") is not None]
    blocked = [row["clip"] for row in records if row.get("continuous_blocked")]
    comparisons = {row["clip"]: row["continuous_vs_fit"] for row in records if row["low_bitrate"]}
    print(
        f"continuous candidates={len(candidates)} blocked={len(blocked)} {blocked} low={comparisons}",
        flush=True,
    )
    return {
        "clips": records,
        "encodes": encodes,
        "candidates": candidates,
        "blocked": blocked,
        "low_bitrate_comparisons": comparisons,
        "max_resolution_basis": basis_rows(MAX_RESOLUTION_BASIS_SAMPLES),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """명령줄 인자 해석("모두"는 스케일러, 연속 배율, 10-bit, AV1, 레벨 순서)"""
    parser = argparse.ArgumentParser(description="5d-1 스케일러, 연속 배율, 10-bit, AV1, 레벨 사전 실측")
    parser.add_argument("--clips-dir", type=Path, default=None, help="실측 클립 폴더(읽기만 함)")
    parser.add_argument("--out-dir", type=Path, default=None, help="출력 폴더(기본 시스템 임시 폴더)")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg 실행 파일")
    parser.add_argument("--ffprobe", default="ffprobe", help="ffprobe 실행 파일")
    parser.add_argument("--mode", choices=("scaler", "continuous", "tenbit", "av1", "level", "all"), default="all")
    parser.add_argument("--cleanup", action="store_true", help="출력 폴더를 지우고 끝냄")
    return parser.parse_args(argv)


def default_out_dir() -> Path:
    """시스템 임시 폴더 아래 기본 출력 경로"""
    return Path(tempfile.gettempdir(), "video_scripts_5d1_measure")


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점"""
    args = parse_args(argv)
    out_dir: Path = args.out_dir if args.out_dir is not None else default_out_dir()
    if args.cleanup:
        shutil.rmtree(out_dir, ignore_errors=True)
        print(f"정리 완료: {out_dir}")
        return 0
    if args.clips_dir is None:
        print("--clips-dir이 필요합니다", file=sys.stderr)
        return 2
    if not args.clips_dir.is_dir():
        print(f"클립 폴더가 없습니다: {args.clips_dir}", file=sys.stderr)
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    env = Env(clips_dir=args.clips_dir, out_dir=out_dir, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    modes = ("scaler", "continuous") if args.mode == "all" else (args.mode,)
    summary: dict[str, Any] = {}
    for mode in modes:
        if mode == "scaler":
            summary[mode] = run_scaler(env)
        elif mode == "continuous":
            summary[mode] = run_continuous(env)
        else:
            # - 지연 임포트: 한 모드만 돌릴 때 다른 모드용 임포트 비용을 피하고, 새 모듈이 이 모듈을 임포트하는 단방향을 유지
            module = importlib.import_module(AUX_MODE_MODULES[mode])
            run_mode: Callable[[Env], dict[str, Any]] = getattr(module, f"run_{mode}")
            summary[mode] = run_mode(env)
    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"요약 저장: {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

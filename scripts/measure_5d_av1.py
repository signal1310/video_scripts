"""AV1 활성화 판단용 사전 실측(5d-1)

- 같은 구간을 HEVC(`hevc_nvenc`)와 SVT-AV1 두 프리셋으로 재어 크기, VMAF, SSIM, 소요를 견줌
- 12.25가 권장한 프리셋 4(medium)에서 12.16/12.17 상수(`K`, 같은 VMAF 매핑, 크기 보정 계수)를 다시 잼
- 제품 인자 사본은 10-bit 비교와 같은 변형 인자 빌더를 쓰고 프리셋만 덮어써 제품 경로와 가까운 조건을 씀
- `av1_nvenc`는 제품 시험 함수(`run_encoder_trial`)로 이 PC에서 쓸 수 있는지 판정하고 실패 문구를 남김
- 클립 폴더는 인자로만 받아 읽기만 하며 출력은 `--out-dir`(기본 시스템 임시 폴더) 아래에만 씀
- 사용 예(경로는 모두 인자로 받음):
  python -I -X utf8 scripts/measure_5d_av1.py --clips-dir <클립 폴더>
  python -I -X utf8 scripts/measure_5d_av1.py --summary <크기 분석 output 폴더>/summary.json
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.frame_analysis_common import (  # noqa: E402
    CACHE_NAME,
    ClipFacts,
    Env,
)
from scripts.measure_5d_quality import (  # noqa: E402
    BYTES_PER_MB,
    ENCODER,
    FAILURE_TAIL_CHARS,
    SEGMENT_SEC,
    SEGMENT_START_SEC,
    build_variant_args,
    cached_row,
    drop_overwrite_flags,
    encode_variant,
    measure_file_metric,
    probe_video,
    run_capture,
    set_video_option,
)

from src.core.config import ClassifierConfig  # noqa: E402
from src.core.encode.encoder_trial import run_encoder_trial, run_trial_process  # noqa: E402
from src.core.encoder_specs import get_encode_codec_family  # noqa: E402
from src.core.evaluation.evaluator import VideoEvaluator  # noqa: E402
from src.core.evaluation.quality_metrics import calc_optimal_pair  # noqa: E402
from src.core.evaluation.size_estimator import estimate_after_size_mb, estimate_video_stream_mb  # noqa: E402
from src.core.quality_probe import (  # noqa: E402
    LOG_NAME_SSIM,
    LOG_NAME_VMAF,
    METRIC_SSIM,
    METRIC_VMAF,
    fit_quality_slope_k,
    median_size_ratio,
    vmaf_model_for,
)

AV1_ENCODER: str = "libsvtav1"
# - 12.17절 같은 VMAF 탐색과 같은 720p 표본 두 개, 10초 지점 6초 구간
AV1_CLIPS: tuple[str, ...] = ("video7", "video13_animation")
AV1_QUALITIES: tuple[float, ...] = (22.0, 26.0)
# - 프리셋 숫자가 클수록 빠른 SVT-AV1 프리셋 두 단계
AV1_PRESETS: tuple[int, ...] = (4, 8)
AV1_PRESET_LABELS: dict[int, str] = {4: "medium", 8: "faster"}
AV1_PIXEL_FORMAT: str = "yuv420p"
AV1_FORMAT_TRIAL_SEC: float = 2.0
AV1_NVENC_TRIAL_SEC: str = "6.000"
# - 이 PC에서 AV1 하드웨어 인코더가 실패할 때 나오는 문구(빌드 장치 탐색 실패)
AV1_NVENC_FAILURE_MARKERS: tuple[str, ...] = (
    "No capable devices found",
    "Codec not supported",
    "Could not open encoder",
)
AV1_SUMMARY_NAME: str = "av1.json"
HEVC_VARIANT: str = "hevc"
# - 12.25가 권장한 SVT 프리셋 4(medium)에서 12.16/12.17 상수를 다시 잼
PRESET4: int = 4
# - 프리셋 4 곡선 표본 CRF. hevc q18~q30을 12.17 매핑으로 옮긴 6.5~21.5를 덮고,
#   현행 매핑의 q22/q26 대응 CRF(12, 17)를 그대로 포함해 오차를 실제 측정값으로 봄
PRESET4_GRID: tuple[float, ...] = (7.0, 12.0, 17.0, 22.0, 27.0)
# - 12.16 크기 보정 계수 표본(1080p 이하 6개)
SIZE_FACTOR_CLIPS: tuple[str, ...] = ("video7", "video13_animation", "video14", "video15", "video16", "video17")
# - 비교 기준이 되는 제품 상수(12.16/12.17, `src/core/quality_target.py`)
CURRENT_K: float = 12.9
CURRENT_SIZE_FACTOR: float = 2.32
CURRENT_MAPPING: tuple[float, float] = (1.25, -16.0)
# - 같은 VMAF 매핑 재적합은 기준 품질값 22와 26 두 점으로 함(12.17과 같은 방식)
MAPPING_QUALITIES: tuple[float, ...] = (22.0, 26.0)
# - VMAF 오차가 이 값을 넘으면 매핑을 다시 맞출 근거로 봄
VMAF_ERROR_LIMIT: float = 0.5
# - 긴 측정을 여러 호출로 나눠 돌릴 때 쓰는 시간 예산(초). 비었으면 제한 없음
BUDGET_ENV_NAME: str = "MEASURE_5D_AV1_BUDGET_SEC"
_STARTED_AT: float = time.monotonic()


class BudgetReached(RuntimeError):
    """시간 예산을 넘어 새 측정을 시작하지 않는다는 신호"""


def budget_exhausted() -> bool:
    """환경 변수로 받은 시간 예산을 모두 썼는지 확인"""
    raw = os.environ.get(BUDGET_ENV_NAME, "")
    if not raw.isdigit():
        return False
    return time.monotonic() - _STARTED_AT >= float(raw)


def build_av1_variant(
    variant_name: str,
    encoder: str,
    quality: float,
    preset: int | None = None,
) -> dict[str, Any]:
    """비교 변형 하나를 변형 인자 사전으로 만듦(축소와 10비트는 걸지 않음)

    - HEVC 기준 행도 같은 변형 인자 빌더를 써서 컨테이너, GOP, 색 정보 인자가 같음
    """
    return {
        "variant": variant_name,
        "encoder": encoder,
        "quality": quality,
        "preset": preset,
        "output_size": None,
        "scale_expr": None,
        "pixel_format": AV1_PIXEL_FORMAT,
        "profile": None,
    }


def av1_variants() -> list[dict[str, Any]]:
    """품질값 22/26 x (HEVC 기준, SVT-AV1 프리셋 4, 8) 조합"""
    variants: list[dict[str, Any]] = []
    for quality in AV1_QUALITIES:
        variants.append(build_av1_variant(HEVC_VARIANT, ENCODER, quality))
        variants.extend(build_av1_variant(f"av1_p{preset}", AV1_ENCODER, quality, preset) for preset in AV1_PRESETS)
    return variants


def av1_key(variant: dict[str, Any]) -> str:
    """변형 하나의 캐시 키(비교 이름, 품질값)"""
    return f"{variant['variant']}|q{variant['quality']:g}"


def av1_out_name(variant: dict[str, Any]) -> str:
    """변형 하나의 출력 파일 이름"""
    return f"av1_{variant['variant']}_q{variant['quality']:g}.mp4"


def measure_row(env: Env, facts: ClipFacts, variant: dict[str, Any], reference: Path) -> dict[str, Any]:
    """AV1 비교 변형 하나(인코딩, 크기, 소요, VMAF, SSIM, 출력 형식)"""
    out_name = av1_out_name(variant)
    out_path, size, seconds, returncode, error = encode_variant(env, facts, variant, out_name=out_name)
    row: dict[str, Any] = {
        "variant": variant["variant"],
        "encoder": variant["encoder"],
        "preset": variant["preset"],
        "quality": variant["quality"],
        "bytes": size,
        "mb": round(size / BYTES_PER_MB, 3) if size > 0 else None,
        "seconds": round(seconds, 2),
        "returncode": returncode,
    }
    if size <= 0:
        row["error"] = error
        return row
    row["probe"] = probe_video(env, out_path)
    model = vmaf_model_for(facts.props.width, facts.props.height)
    for metric in (METRIC_VMAF, METRIC_SSIM):
        measured = measure_file_metric(
            env,
            distorted=out_path,
            reference=reference,
            metric=metric,
            model=model,
            upscale_size=None,
        )
        row[metric] = measured.score
        row[f"{metric}_returncode"] = measured.returncode
    print(
        f"av1 {facts.label} {variant['variant']} q{variant['quality']:g} mb={row['mb']} "
        f"vmaf={row.get('vmaf')} ssim={row.get('ssim')} seconds={row['seconds']}",
        flush=True,
    )
    out_path.unlink(missing_ok=True)
    return row


def encoder_trials(env: Env) -> list[dict[str, Any]]:
    """AV1 인코더 두 종을 제품 시험 함수로 판정하고, 실패하면 원인 문구를 남김

    - 앱이 쓰는 `run_encoder_trial`을 그대로 불러 이 PC의 가용 여부를 제품과 같은 기준으로 봄
    """
    rows: list[dict[str, Any]] = []
    for encoder in ("av1_nvenc", AV1_ENCODER):
        result = run_encoder_trial(env.ffmpeg, encoder, run_trial_process)
        row: dict[str, Any] = {"encoder": encoder, "usable": result.usable, "reason": result.reason}
        if not result.usable:
            probe_args = [
                env.ffmpeg,
                "-hide_banner",
                "-nostdin",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=1280x720:rate=30",
                "-frames:v",
                "2",
                "-c:v",
                encoder,
                "-pix_fmt",
                AV1_PIXEL_FORMAT,
                "-f",
                "null",
                "-",
            ]
            _code, text = run_capture(probe_args, Path(env.out_dir))
            row["failure_marker"] = next((marker for marker in AV1_NVENC_FAILURE_MARKERS if marker in text), None)
            row["error"] = text.strip()[-FAILURE_TAIL_CHARS:]
        rows.append(row)
        print(f"av1 trial {encoder} usable={row['usable']} marker={row.get('failure_marker')}", flush=True)
    return rows


def format_trial(env: Env, facts: ClipFacts) -> dict[str, Any]:
    """AV1 제품 인자 사본으로 짧은 구간을 인코딩해 이 원본에서 실제로 되는지 확인"""
    out_name = "av1_format_trial.mp4"
    out_path = Path(env.out_dir, out_name)
    out_path.unlink(missing_ok=True)
    variant = build_av1_variant("format", AV1_ENCODER, AV1_QUALITIES[0], AV1_PRESETS[0])
    args = build_variant_args(env, facts, variant, out_name=out_name, duration_sec=AV1_FORMAT_TRIAL_SEC)
    code, text = run_capture(drop_overwrite_flags(args), Path(env.out_dir))
    row: dict[str, Any] = {"encoder": AV1_ENCODER, "preset": AV1_PRESETS[0], "returncode": code}
    if code == 0 and out_path.is_file():
        row["probe"] = probe_video(env, out_path)
        row["mb"] = round(out_path.stat().st_size / BYTES_PER_MB, 3)
    else:
        row["error"] = text.strip()[-FAILURE_TAIL_CHARS:]
    out_path.unlink(missing_ok=True)
    print(f"av1 format {AV1_ENCODER} returncode={code} probe={row.get('probe')}", flush=True)
    return row


def compare_row(row: dict[str, Any]) -> dict[str, Any]:
    """요약 파일 한 줄(변형 이름, 인코더, 프리셋, 품질값, 크기 MB, VMAF, SSIM, 소요 초)"""
    return {
        "variant": row["variant"],
        "encoder": row["encoder"],
        "preset": row["preset"],
        "quality": row["quality"],
        "mb": row.get("mb"),
        "vmaf": row.get("vmaf"),
        "ssim": row.get("ssim"),
        "seconds": row.get("seconds"),
    }


def summarize_clip(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """HEVC 기준 행 대비 AV1 프리셋의 크기 배율과 VMAF 차이(품질값마다)"""
    pairs: list[dict[str, Any]] = []
    for quality in AV1_QUALITIES:
        by_variant = {row["variant"]: row for row in rows if row["quality"] == quality}
        base = by_variant.get(HEVC_VARIANT)
        if base is None or base.get("mb") is None:
            continue
        for preset in AV1_PRESETS:
            row = by_variant.get(f"av1_p{preset}")
            if row is None or row.get("mb") is None:
                continue
            pairs.append(
                {
                    "quality": quality,
                    "preset": preset,
                    "size_ratio": round(float(row["mb"]) / float(base["mb"]), 3),
                    "vmaf_delta": round(float(row["vmaf"]) - float(base["vmaf"]), 2),
                }
            )
    return pairs


def average_pairs(clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """품질값, 프리셋별 크기 배율과 VMAF 차이의 클립 평균"""
    seen = {(pair["quality"], pair["preset"]) for clip in clips for pair in clip["summary"]}
    averages: list[dict[str, Any]] = []
    for quality, preset in sorted(seen):
        pairs = [
            pair for clip in clips for pair in clip["summary"] if (pair["quality"], pair["preset"]) == (quality, preset)
        ]
        averages.append(
            {
                "quality": quality,
                "preset": preset,
                "size_ratio": round(sum(pair["size_ratio"] for pair in pairs) / len(pairs), 3),
                "vmaf_delta": round(sum(pair["vmaf_delta"] for pair in pairs) / len(pairs), 2),
            }
        )
    return averages


def preset4_variant(quality: float) -> dict[str, Any]:
    """프리셋 4(medium) AV1 비교 변형 하나"""
    return build_av1_variant(f"av1_p{PRESET4}", AV1_ENCODER, quality, PRESET4)


def encode_crf(
    env: Env,
    facts: ClipFacts,
    *,
    crf: int,
    out_name: str,
) -> tuple[Path, int, float, int, str]:
    """`libsvtav1` 프리셋 4에서 CRF 하나를 제품 인자 사본으로 인코딩

    - 제품 매핑을 거치지 않고 CRF 값을 직접 넣어 곡선의 한 점을 고정함
    - 나머지 인자(컨테이너, GOP, 색 정보, 픽셀 형식)는 제품과 같음
    """
    out_path = Path(env.out_dir, out_name)
    out_path.unlink(missing_ok=True)
    variant = preset4_variant(0.0)
    args = build_variant_args(env, facts, variant, out_name=out_name)
    set_video_option(args, "-crf:v:0", str(crf))
    outcome = env.encode_runner(drop_overwrite_flags(args), str(env.out_dir))
    size = out_path.stat().st_size if outcome.returncode == 0 and out_path.exists() else 0
    return out_path, size, outcome.seconds, outcome.returncode, outcome.stderr[-FAILURE_TAIL_CHARS:]


def measure_crf_row(env: Env, facts: ClipFacts, reference: Path, *, crf: int) -> dict[str, Any]:
    """프리셋 4 CRF 한 점의 크기와 VMAF

    - 기존 AV1 비교 표에서 같은 CRF를 이미 잰 행(현행 매핑의 q22/q26)이 있으면 그 값을 그대로 씀
    - 그 밖에는 캐시에 남은 값이 있으면 재사용하고, 없으면 새로 잼
    """
    hit = _existing_crf_row(env, facts, crf)
    if hit is not None:
        print(f"reuse av1p4 {facts.label} crf={crf} from AV1 표", flush=True)
        return hit
    key = f"av1p4|{facts.label}|crf{crf}"
    cached = env.cache.get(key)
    if cached is not None:
        print(f"cache {key}", flush=True)
        return cached
    if budget_exhausted():
        raise BudgetReached(key)
    out_name = f"p4_{facts.index}_crf{crf}.mp4"
    row = measure_crf(env, facts, reference, crf=crf, out_name=out_name)
    env.cache.put(key, row)
    print(f"av1 p4 {facts.label} crf={crf} mb={row.get('mb')} vmaf={row.get('vmaf')}", flush=True)
    return row


def _existing_crf_row(env: Env, facts: ClipFacts, crf: int) -> dict[str, Any] | None:
    """현행 매핑이 같은 CRF로 옮기는 기준 품질값의 AV1 비교 행(있으면 캐시에서 그대로 씀)"""
    slope, offset = CURRENT_MAPPING
    for quality in MAPPING_QUALITIES:
        if int(quality * slope + offset + 0.5) != crf:
            continue
        variant = build_av1_variant(f"av1_p{PRESET4}", AV1_ENCODER, quality, PRESET4)
        cached = env.cache.get(f"av1|{facts.label}|{av1_key(variant)}")
        if cached is not None and cached.get("bytes"):
            return {**cached, "crf": crf, "preset": PRESET4}
    return None


def measure_crf(
    env: Env,
    facts: ClipFacts,
    reference: Path,
    *,
    crf: int,
    out_name: str,
) -> dict[str, Any]:
    """프리셋 4 CRF 한 점을 인코딩하고 크기와 VMAF를 잰 뒤 출력 파일을 지움"""
    out_path, size, seconds, returncode, error = encode_crf(env, facts, crf=crf, out_name=out_name)
    row: dict[str, Any] = {
        "encoder": AV1_ENCODER,
        "preset": PRESET4,
        "crf": crf,
        "bytes": size,
        "mb": round(size / BYTES_PER_MB, 3) if size > 0 else None,
        "seconds": round(seconds, 2),
        "returncode": returncode,
    }
    if size <= 0:
        row["error"] = error
        return row
    measured = measure_file_metric(
        env,
        distorted=out_path,
        reference=reference,
        metric=METRIC_VMAF,
        model=vmaf_model_for(facts.props.width, facts.props.height),
        upscale_size=None,
    )
    row["vmaf"] = measured.score
    row["vmaf_returncode"] = measured.returncode
    out_path.unlink(missing_ok=True)
    return row
def preset4_curve(env: Env, facts: ClipFacts, reference: Path) -> dict[str, Any]:
    """프리셋 4 CRF 표본 곡선(크기와 VMAF)과 기울기 K(12.16 `libsvtav1` 12.9 대조)"""
    rows = [measure_crf_row(env, facts, reference, crf=int(crf)) for crf in PRESET4_GRID]
    points = [(float(row["crf"]), float(row["bytes"])) for row in rows if row.get("bytes")]
    k = fit_quality_slope_k(points)
    curve: dict[str, Any] = {
        "clip": facts.label,
        "points": [
            {"crf": row["crf"], "mb": row.get("mb"), "vmaf": None if row.get("vmaf") is None else round(float(row["vmaf"]), 2)}
            for row in rows
        ],
        "k": None if k is None else round(k, 3),
    }
    print(f"av1 p4 curve {facts.label} k={curve['k']}", flush=True)
    return curve


def interpolate_crf(points: list[tuple[float, float]], target: float) -> float | None:
    """(CRF, VMAF) 점들에서 목표 VMAF를 내는 CRF를 이웃 두 점 선형 보간으로 구함

    - 목표를 사이에 두는 쌍이 없으면 목표와 가장 가까운 점의 CRF를 씀
    """
    scored = sorted((crf, vmaf) for crf, vmaf in points)
    for (crf_low, vmaf_low), (crf_high, vmaf_high) in itertools.pairwise(scored):
        if vmaf_low > vmaf_high and vmaf_low >= target >= vmaf_high:
            return crf_low + (vmaf_low - target) / (vmaf_low - vmaf_high) * (crf_high - crf_low)
    if not scored:
        return None
    return min(scored, key=lambda item: abs(item[1] - target))[0]


def preset4_mapping(env: Env, facts: ClipFacts, reference: Path, curve: dict[str, Any]) -> dict[str, Any]:
    """기준 q22/q26에서 같은 VMAF 프리셋 4 CRF와 선형 매핑 재적합(12.17 식 대조)

    - 현행 매핑이 내놓는 CRF(12, 17)는 곡선 표본에 있어 실제 측정 VMAF로 오차를 봄
    - 재적합 CRF는 곡선 보간값이라 추가 인코딩이 없음
    """
    slope, offset = CURRENT_MAPPING
    scored = [
        (float(point["crf"]), float(point["vmaf"]))
        for point in curve["points"]
        if point.get("vmaf") is not None
    ]
    by_crf = {int(crf): vmaf for crf, vmaf in scored}
    rows: list[dict[str, Any]] = []
    for quality in MAPPING_QUALITIES:
        baseline_vmaf = hevc_baseline_row(env, facts, reference, quality).get("vmaf")
        current_crf = int(quality * slope + offset + 0.5)
        row: dict[str, Any] = {
            "quality": quality,
            "hevc_vmaf": None if baseline_vmaf is None else round(float(baseline_vmaf), 2),
            "current_crf": current_crf,
            "current_vmaf": None if current_crf not in by_crf else round(by_crf[current_crf], 2),
        }
        if baseline_vmaf is not None and current_crf in by_crf:
            row["current_error"] = by_crf[current_crf] - float(baseline_vmaf)
        if baseline_vmaf is not None:
            fitted = interpolate_crf(scored, float(baseline_vmaf))
            row["fitted_crf"] = None if fitted is None else round(fitted, 2)
        rows.append(row)
        print(f"av1 p4 map {facts.label} q{quality:g} {row}", flush=True)
    fitted_pairs = [(float(row["quality"]), float(row["fitted_crf"])) for row in rows if row.get("fitted_crf") is not None]
    refit: dict[str, float] | None = None
    if len(fitted_pairs) == len(MAPPING_QUALITIES) and fitted_pairs[1][0] != fitted_pairs[0][0]:
        refit_slope = (fitted_pairs[1][1] - fitted_pairs[0][1]) / (fitted_pairs[1][0] - fitted_pairs[0][0])
        refit = {
            "slope": round(refit_slope, 3),
            "offset": round(fitted_pairs[0][1] - refit_slope * fitted_pairs[0][0], 3),
        }
    errors = [abs(float(row["current_error"])) for row in rows if row.get("current_error") is not None]
    return {
        "clip": facts.label,
        "rows": rows,
        "current_mapping": {"slope": CURRENT_MAPPING[0], "offset": CURRENT_MAPPING[1]},
        "max_current_error": max(errors) if errors else None,
        "refit": refit,
    }


def hevc_baseline_row(env: Env, facts: ClipFacts, reference: Path, quality: float) -> dict[str, Any]:
    """기준 `hevc_nvenc` 행(12.25 AV1 표와 같은 캐시 키라 이미 잰 값이 있으면 재사용)"""
    variant = build_av1_variant(HEVC_VARIANT, ENCODER, quality)
    return cached_row(
        env.cache,
        f"av1|{facts.label}|{av1_key(variant)}",
        lambda: measure_row(env, facts, variant, reference),
    )


def preset4_mapping_crf(mapping: dict[str, float], quality: float) -> int:
    """프리셋 4 매핑으로 기준 품질값을 CRF로 옮김(정수 척도 반올림은 제품과 같게)"""
    return int(float(mapping["slope"]) * quality + float(mapping["offset"]) + 0.5)


def predicted_segment_stream_mb(facts: ClipFacts, config: ClassifierConfig) -> tuple[float, bool]:
    """인코더 크기 보정을 넣지 않은 모델 예측 영상 스트림 용량(6초 구간)과 인코딩 대상 여부

    - `estimate_after_size_mb`에 `encoder=None`을 주어 보정 계수가 빠진 예측을 만들고,
      실제/예측 비율이 곧 `ENCODER_SIZE_FACTORS` 측정값이 되게 함
    """
    source_kbps, target_kbps = calc_optimal_pair(facts.props, config)
    source_ratio = facts.props.vid_kbps / source_kbps if source_kbps > 0 else 0.0
    target_ratio = facts.props.vid_kbps / target_kbps if target_kbps > 0 else 0.0
    source_weight = config.get_codec_weight(facts.props.codec)
    target_weight = config.get_codec_weight(get_encode_codec_family(config.encode.encode_codec))
    stream_mb = estimate_video_stream_mb(facts.props)
    other_mb = facts.props.vid_size_MB - stream_mb
    after_mb = estimate_after_size_mb(
        facts.props,
        target_ratio,
        config.thresholds.keyframe_1s_increase_rate,
        cap_at_original=False,
        source_ratio=source_ratio,
        codec_weight_ratio=target_weight / source_weight if source_weight > 0 else 1.0,
        base_fps=config.bitrate_model.base_fps,
        encoder=None,
    )
    if facts.props.duration <= 0:
        return 0.0, False
    segment_mb = max(0.0, after_mb - other_mb) * SEGMENT_SEC / facts.props.duration
    evaluation = VideoEvaluator.evaluate_video(facts.props, config)
    return segment_mb, evaluation.is_encode_target


def verify_preset4_mapping(env: Env, mapping: dict[str, float]) -> list[dict[str, Any]]:
    """재적합 식을 제품 정수 CRF로 적용해 두 기준점의 VMAF 오차를 다시 측정"""
    rows: list[dict[str, Any]] = []
    for index, path in enumerate(env.select(AV1_CLIPS, len(AV1_CLIPS))):
        facts = env.load(path, 800 + index)
        reference = env.reference_segment(facts, SEGMENT_START_SEC, SEGMENT_SEC)
        if reference is None:
            rows.append({"clip": facts.label, "error": "reference"})
            continue
        for quality in MAPPING_QUALITIES:
            crf = preset4_mapping_crf(mapping, quality)
            actual = measure_crf_row(env, facts, reference, crf=crf).get("vmaf")
            target = hevc_baseline_row(env, facts, reference, quality).get("vmaf")
            rows.append({
                "clip": facts.label,
                "quality": quality,
                "crf": crf,
                "vmaf": actual,
                "target_vmaf": target,
                "vmaf_error": None if actual is None or target is None else round(actual - target, 6),
            })
        reference.unlink(missing_ok=True)
    return rows



def preset4_size_factor(env: Env, mapping: dict[str, float]) -> dict[str, Any]:
    """1080p 이하 6클립의 6초 구간 실제/모델 예측 비율(12.16 `libsvtav1` 2.32 대조)"""
    base = ClassifierConfig()
    config = replace(base, encode=replace(base.encode, encode_codec=AV1_ENCODER))
    rows: list[dict[str, Any]] = []
    actual_pair: list[float] = []
    predicted_pair: list[float] = []
    target_actual: list[float] = []
    target_predicted: list[float] = []
    crf = preset4_mapping_crf(mapping, MAPPING_QUALITIES[0])
    for index, name in enumerate(SIZE_FACTOR_CLIPS):
        paths = env.select((name,), 1)
        if not paths:
            rows.append({"clip": name, "error": "clip"})
            continue
        facts = env.load(paths[0], 900 + index)
        reference = env.reference_segment(facts, SEGMENT_START_SEC, SEGMENT_SEC)
        if reference is None:
            rows.append({"clip": facts.label, "error": "reference"})
            continue
        measured = measure_crf_row(env, facts, reference, crf=crf)
        actual_bytes = float(measured.get("bytes") or 0)
        predicted_mb, is_target = predicted_segment_stream_mb(facts, config)
        row: dict[str, Any] = {
            "clip": facts.label,
            "size": [facts.props.width, facts.props.height],
            "crf": crf,
            "actual_mb": measured.get("mb"),
            "predicted_mb": round(predicted_mb, 3) if predicted_mb > 0 else None,
            "is_encode_target": is_target,
        }
        if actual_bytes > 0 and predicted_mb > 0:
            actual_pair.append(actual_bytes)
            predicted_pair.append(predicted_mb * BYTES_PER_MB)
            row["ratio"] = round(actual_bytes / (predicted_mb * BYTES_PER_MB), 3)
            if is_target:
                target_actual.append(actual_bytes)
                target_predicted.append(predicted_mb * BYTES_PER_MB)
        rows.append(row)
        print(f"av1 p4 size {facts.label} {row}", flush=True)
    median = median_size_ratio(actual_pair, predicted_pair)
    target_median = median_size_ratio(target_actual, target_predicted)
    print(
        f"av1 p4 size factor median={median} target_median={target_median} current={CURRENT_SIZE_FACTOR}", flush=True
    )
    return {
        "rows": rows,
        "clip_count": len(actual_pair),
        "median_ratio": None if median is None else round(median, 3),
        "target_count": len(target_actual),
        "target_median_ratio": None if target_median is None else round(target_median, 3),
        "current_factor": CURRENT_SIZE_FACTOR,
    }


def run_av1(env: Env) -> dict[str, Any]:
    """AV1 인코더 가용 시험, 형식 확인, 2클립 x 품질값 22/26 x 프리셋 2종 비교, 프리셋 4 상수 재확인

    - 시간 예산을 넘으면 그때까지의 측정을 캐시에 남기고 `budget_reached`로 표시해 끝냄(다음 실행이 이어서 잼)
    """
    trials = encoder_trials(env)
    clips: list[dict[str, Any]] = []
    slopes: list[dict[str, Any]] = []
    mappings: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "segment_start_sec": SEGMENT_START_SEC,
        "segment_sec": SEGMENT_SEC,
        "presets": {str(preset): AV1_PRESET_LABELS[preset] for preset in AV1_PRESETS},
        "trials": trials,
        "clips": clips,
        "slopes": slopes,
        "mappings": mappings,
        "budget_reached": False,
    }
    try:
        for index, path in enumerate(env.select(AV1_CLIPS, len(AV1_CLIPS))):
            facts = env.load(path, 700 + index)
            reference = env.reference_segment(facts, SEGMENT_START_SEC, SEGMENT_SEC)
            if reference is None:
                clips.append({"clip": facts.label, "error": "reference"})
                continue
            rows: list[dict[str, Any]] = []
            for variant in av1_variants():
                rows.append(
                    cached_row(
                        env.cache,
                        f"av1|{facts.label}|{av1_key(variant)}",
                        lambda variant=variant, facts=facts, reference=reference: measure_row(
                            env, facts, variant, reference
                        ),
                    )
                )
            clips.append(
                {
                    "clip": facts.label,
                    "source_size": [facts.props.width, facts.props.height],
                    "format": format_trial(env, facts),
                    "rows": [compare_row(row) for row in rows],
                    "summary": summarize_clip(rows),
                }
            )
            slopes.append(preset4_curve(env, facts, reference))
            mappings.append(preset4_mapping(env, facts, reference, slopes[-1]))
            reference.unlink(missing_ok=True)
        mapping = choose_mapping(mappings)
        result["preset4_mapping_verification"] = verify_preset4_mapping(env, mapping)
        result["preset4_size_factor"] = preset4_size_factor(env, mapping)
        result["preset4_constants"] = summarize_preset4(slopes, mappings, result["preset4_size_factor"])
    except BudgetReached as stop:
        result["budget_reached"] = True
        print(f"av1 budget reached next={stop}", flush=True)
    result["averages"] = average_pairs(clips)
    if not clips or not all(row["mb"] is not None for clip in clips for row in clip["rows"]):
        print("av1 rows incomplete", flush=True)
    summary_path = Path(env.out_dir, AV1_SUMMARY_NAME)
    summary_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"av1 summary {summary_path}", flush=True)
    return result


def choose_mapping(mappings: list[dict[str, Any]]) -> dict[str, float]:
    """크기 보정 측정에 쓸 매핑. 현행 매핑의 VMAF 오차가 한계 이내면 현행을 그대로 씀

    - 오차가 한계를 넘을 때만 클립별 재적합(기울기, 절편) 중앙값으로 바꿈
    - 두 기준점만으로 재적합하면 곡선 중간의 완만함 때문에 기울기가 과대해지므로, 오차가 작을 때는 쓰지 않음
    """
    errors = [abs(float(row["max_current_error"])) for row in mappings if row.get("max_current_error") is not None]
    if not errors or max(errors) <= VMAF_ERROR_LIMIT:
        return {"slope": CURRENT_MAPPING[0], "offset": CURRENT_MAPPING[1]}
    slopes = [float(row["refit"]["slope"]) for row in mappings if row.get("refit") is not None]
    offsets = [float(row["refit"]["offset"]) for row in mappings if row.get("refit") is not None]
    if not slopes or not offsets:
        return {"slope": CURRENT_MAPPING[0], "offset": CURRENT_MAPPING[1]}
    return {"slope": round(statistics.median(slopes), 3), "offset": round(statistics.median(offsets), 3)}


def summarize_preset4(
    slopes: list[dict[str, Any]],
    mappings: list[dict[str, Any]],
    size_factor: dict[str, Any],
) -> dict[str, Any]:
    """프리셋 4 상수 재확인의 요약(현행 값과 측정 중앙값)"""
    k_values = [float(row["k"]) for row in slopes if row.get("k") is not None]
    errors = [float(row["max_current_error"]) for row in mappings if row.get("max_current_error") is not None]
    mapping = choose_mapping(mappings)
    median_factor = size_factor.get("median_ratio")
    return {
        "preset": PRESET4,
        "preset_label": AV1_PRESET_LABELS[PRESET4],
        "k": {
            "current": CURRENT_K,
            "clips": {row["clip"]: row.get("k") for row in slopes},
            "median": round(statistics.median(k_values), 3) if k_values else None,
        },
        "mapping": {
            "current": {"slope": CURRENT_MAPPING[0], "offset": CURRENT_MAPPING[1]},
            "refit": mapping,
            "max_current_vmaf_error": round(max(errors), 6) if errors else None,
            "error_limit": VMAF_ERROR_LIMIT,
            "refit_needed": bool(errors) and max(errors) > VMAF_ERROR_LIMIT,
        },
        "size_factor": {
            "current": CURRENT_SIZE_FACTOR,
            "measured_median": median_factor,
            "target_median": size_factor.get("target_median_ratio"),
        },
    }


def merge_summary(out_dir: Path, target: Path | None) -> int:
    """측정 파일과 지표 로그, 캐시를 요약 폴더로 옮김"""
    source = Path(out_dir, AV1_SUMMARY_NAME)
    if not source.is_file():
        print(f"측정 파일이 없습니다: {source}", file=sys.stderr)
        return 2
    if target is None:
        return 0
    target.mkdir(parents=True, exist_ok=True)
    for name in (AV1_SUMMARY_NAME, LOG_NAME_VMAF, LOG_NAME_SSIM, CACHE_NAME):
        path = Path(out_dir, name)
        if path.is_file():
            shutil.move(str(path), str(Path(target, name)))
    print(f"요약 옮김: {target}")
    return 0


def default_out_dir() -> Path:
    """시스템 임시 폴더 아래 기본 출력 경로"""
    return Path(tempfile.gettempdir(), "video_scripts_5d1_av1")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """명령줄 인자 해석(`--clips-dir` 없이 `--summary`만 주면 측정 파일을 옮김)"""
    parser = argparse.ArgumentParser(description="5d-1 AV1 사전 실측")
    parser.add_argument("--clips-dir", type=Path, default=None, help="실측 클립 폴더(읽기만 함)")
    parser.add_argument("--out-dir", type=Path, default=None, help="출력 폴더(기본 시스템 임시 폴더)")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg 실행 파일")
    parser.add_argument("--ffprobe", default="ffprobe", help="ffprobe 실행 파일")
    parser.add_argument("--summary", type=Path, default=None, help="완료된 측정 파일을 옮길 요약 폴더")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점"""
    args = parse_args(argv)
    out_dir: Path = args.out_dir if args.out_dir is not None else default_out_dir()
    if args.clips_dir is None:
        return merge_summary(out_dir, args.summary)
    if not args.clips_dir.is_dir():
        print(f"클립 폴더가 없습니다: {args.clips_dir}", file=sys.stderr)
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    env = Env(clips_dir=args.clips_dir, out_dir=out_dir, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    run_av1(env)
    return merge_summary(out_dir, args.summary)


if __name__ == "__main__":
    sys.exit(main())

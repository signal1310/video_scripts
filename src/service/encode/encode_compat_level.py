"""호환성 기준이 레벨 6.2 + 품질값 보정일 때, 자동 설정과 같은 출력 크기가 되는 품질값을 찾는 서비스

- 자동 설정과 6.2 설정의 대표 구간 샘플 크기를 재고, 영상별 크기 비(5.78 x log2)로 품질값 오프셋을 정함
- 오프셋을 적용한 품질값이 2% 허용 오차에 들 때까지 최대 3회 다시 잼(12.25절 탐색 상한)
- 샘플 일부라도 실패하거나 취소되면 크기 비를 믿지 않고 기준 품질값을 그대로 씀
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass, replace

from src.core.compat_level import (
    COMPAT_LEVEL_AUTO,
    COMPAT_REFINE_MAX_STEPS,
    format_compat_adjustment,
    is_l62,
    is_size_matched,
    model_size_after_quality,
    next_compat_quality,
)
from src.core.encode.encode_plan import EncodePlan
from src.core.encode.ffmpeg_command import build_sample_ffmpeg_args
from src.core.encode.quality_tuning import sample_segments
from src.core.encoder_specs import get_encoder_spec
from src.core.quality_target import QUALITY_DECIMAL_PLACES
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_ports import ProcessFactory
from src.service.encode.encode_sample_engine import run_sample_pass

COMPAT_TEMP_PREFIX: str = "d5d6_compat_"


@dataclass(frozen=True, slots=True)
class CompatTuneResult:
    """같은 크기에 맞춘 품질값과 근거가 된 크기 측정값

    - projected_size는 기준 품질값의 6.2 측정 크기를 판정 예상 용량 모델의 용량 계수로 고른 품질값까지
      옮긴 예상 크기이며, 보정이 모델과 같은 방향으로 수렴하는지 확인하는 값
    """

    quality: float
    auto_size: float
    l62_size: float
    refine_steps: int
    matched: bool
    projected_size: float
    reason: str


# - 같은 계획에서 호환성 기준과 품질값만 바꾼 샘플 크기(바이트)를 재는 함수
SizeMeasure = Callable[[EncodePlan, float], int | None]


def _measure_or_none(measure: SizeMeasure, plan: EncodePlan, quality: float) -> int | None:
    """샘플 측정값이 0 이하이면 측정 실패로 봄"""
    size = measure(plan, quality)
    return size if size is not None and size > 0 else None


def _result(
    *,
    baseline_quality: float,
    quality: float,
    auto_size: int,
    l62_size: int,
    base_l62_size: int,
    steps: int,
    encoder: str,
) -> CompatTuneResult:
    """측정값과 고른 품질값으로 결과를 만들고, 기준과 같으면 사유를 비움"""
    return CompatTuneResult(
        quality=quality,
        auto_size=float(auto_size),
        l62_size=float(l62_size),
        refine_steps=steps,
        matched=is_size_matched(l62_size, auto_size),
        projected_size=model_size_after_quality(
            float(base_l62_size), quality - baseline_quality, encoder
        ),
        reason=(
            format_compat_adjustment(baseline_quality, quality)
            if quality != baseline_quality
            else ""
        ),
    )


def run_compat_tune(
    *,
    plan: EncodePlan,
    measure: SizeMeasure,
    baseline_quality: float,
) -> CompatTuneResult | None:
    """레벨 6.2에서 자동 설정 크기에 맞는 품질값을 찾음. 보정이 필요 없으면 None

    - 자동과 6.2 샘플 중 하나라도 실패하면 None이고 호출자는 기준 품질값을 그대로 씀
    - 2% 허용 오차에 들면 멈추고, 아니면 오프셋만큼 움직여 최대 3회 다시 잼
    - 품질값 눈금과 범위는 목표 인코더 정의를 따름
    """
    if not is_l62(plan.compat_level):
        return None
    spec = get_encoder_spec(plan.encoder)
    if spec is None:
        return None
    auto_size = _measure_or_none(measure, replace(plan, compat_level=COMPAT_LEVEL_AUTO), baseline_quality)
    if auto_size is None:
        return None
    quality = baseline_quality
    base_l62_size = _measure_or_none(measure, plan, quality)
    if base_l62_size is None:
        return None
    l62_size = base_l62_size
    steps = 0
    while steps <= COMPAT_REFINE_MAX_STEPS and not is_size_matched(l62_size, auto_size):
        if steps == COMPAT_REFINE_MAX_STEPS:
            break
        next_quality = next_compat_quality(
            current_quality=quality,
            measured_size=l62_size,
            auto_size=auto_size,
            quality_min=spec.quality_min,
            quality_max=spec.quality_max,
            integer_scale=spec.integer_scale,
        )
        if next_quality is None:
            break
        quality = round(next_quality, QUALITY_DECIMAL_PLACES)
        steps += 1
        refined = _measure_or_none(measure, plan, quality)
        if refined is None:
            return None
        l62_size = refined
    return _result(
        baseline_quality=baseline_quality,
        quality=quality,
        auto_size=auto_size,
        l62_size=l62_size,
        base_l62_size=base_l62_size,
        steps=steps,
        encoder=plan.encoder,
    )


def sample_size_measure(
    *,
    batch_id: int,
    source_path: str,
    duration_sec: float,
    ffmpeg_exec: str,
    process_factory: ProcessFactory,
    abort: threading.Event,
    control: PauseControl | None = None,
    process_priority: str | None = None,
) -> SizeMeasure:
    """대표 구간 샘플(결정 33 기본 5지점 x 2초)의 출력 바이트 합계를 재는 함수를 만듦

    - 계획의 호환성 기준과 품질값만 바꿔 같은 샘플 엔진과 본 인코딩 인자로 잼
    - 구간 일부라도 실패하거나 취소되면 크기 비를 믿을 수 없어 None
    - process_priority를 주면 호환성 샘플도 본 인코딩과 같은 우선순위로 시작
    """
    segments = sample_segments(duration_sec)

    def measure(plan: EncodePlan, quality: float) -> int | None:
        if abort.is_set() or not segments:
            return None
        outcome = run_sample_pass(
            batch_id=batch_id,
            source_path=source_path,
            plan=plan,
            ffmpeg_exec=ffmpeg_exec,
            process_factory=process_factory,
            abort=abort,
            segments=segments,
            quality=quality,
            build_args=build_sample_ffmpeg_args,
            control=control,
            temp_prefix=COMPAT_TEMP_PREFIX,
            process_priority=process_priority,
        )
        if outcome.cancelled or outcome.succeeded_segments == 0:
            return None
        if outcome.succeeded_segments < outcome.segment_count:
            return None
        return outcome.total_bytes

    return measure


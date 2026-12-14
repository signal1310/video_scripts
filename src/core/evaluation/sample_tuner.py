"""품질값 정밀 결정의 이진 탐색과 축소 후보 비교 순수 규칙(결정 18)

- 프로브 측정(샘플 인코딩, VMAF/SSIM)은 서비스 계층(`sample_probe_measurement`)이 맡고 이 모듈은 판정만 함
- 품질값이 높을수록(저비트레이트) 화질이 떨어지는 단조 관계를 전제로, 목표를 통과하는 가장 높은 값 탐색
- 기준값은 화질 분석 왕복 측정과 같은 정의(`quality_target`)를 씀
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from src.core.quality_target import (
    PROTECT_CQ_DELTA_MAX,
    ROUNDTRIP_SSIM_THRESHOLD,
    ROUNDTRIP_VMAF_THRESHOLD,
    TUNE_TIME_BUDGET_SEC,
    encoder_quality_scale,
    format_cq_value,
    protect_cq_upper_bound,
    snap_quality,
)

# - 결과 캐시 무효화 판. 판정 규칙이나 탐색 방식이 바뀌면 올림
# - 판 3: 지표 모델을 계획 출력 크기가 아니라 크롭 뒤 기준 크기에서 고르고 축소 샘플을 기준 크기로 되돌림
# - 판 4: 캐시 키를 경로와 수정 시각에서 내용 키(크기, 지문)로 바꿔 파일을 옮기거나 이름을 바꿔도 재사용
# - 판 5: 정수 척도 인코더의 품질값 눈금을 인코더 척도 1눈금으로 바꿔 옛 판이 건너뛴 눈금을 다시 잼
# - 판 6: 캐시 키에 탐색 폭, 프로브 상한, 지표 유무, 대표 구간, 비교 후보 품질값을 넣고 원본을 재지 못한 비교는 판정을 미룸
# - 판 7: 게이트 프로브를 먼저 재 탐색 순서가 달라지고, VMAF 지표가 프레임 표본화로 같은 품질값에서 다른 점수를 냄
SAMPLE_TUNER_VERSION: int = 7
# - 결정 18: 영상당 3~4회 샘플 인코딩을 넘기지 않음. 게이트 프로브는 이 상한에 넣지 않음
TUNE_MAX_PROBES: int = 4
# - 게이트 프로브까지 더한 영상 한 개의 최대 프로브 수. 진행 표시의 전체 값
TUNE_PROGRESS_TOTAL: int = TUNE_MAX_PROBES + 1
# - 영상 한 개 정밀 결정에 쓸 실행 시간 예산(초). 정의는 `quality_target`이 단일 기준이며 여기서 재노출
# - 제한 시간을 넘긴 탐색은 그때까지의 결과로 멈춤
# - 인코더 품질 눈금. 정수 척도 인코더는 인코더 척도 1눈금(기준 척도 1/scale), 소수 첫째 자리 인코더는 0.1(`snap_quality`와 같은 규칙)
QUALITY_GRANULARITY_INTEGER: float = 1.0
QUALITY_GRANULARITY_DECIMAL: float = 0.1
# - 6a-2 설정/화면이 그대로 쓰는 사유 코드. 문구는 서비스와 화면이 고름
REASON_CONVERGED: str = "converged"
REASON_FALLBACK_BASELINE: str = "fallback_baseline"
REASON_UNMEASURABLE: str = "unmeasurable"
# - 측정 불가 사유의 원인 코드. 기록에 남겨 나중에 왜 측정하지 못했는지 밝힘
CAUSE_SEGMENTS_FAILED: str = "segments_failed"
CAUSE_TIME_BUDGET: str = "time_budget"
CAUSE_CANCELLED: str = "cancelled"
CAUSE_NO_METRIC: str = "no_metric"
CAUSE_MEASURE_ERROR: str = "measure_error"
CAUSE_NO_SEGMENTS: str = "no_segments"
CAUSE_REFERENCE_SIZE_UNKNOWN: str = "reference_size_unknown"
# - 축소 후보 비교 판정 코드(`compare_downscale` 반환값). 작업 JSON과 사유 문구가 같은 값을 씀
COMPARE_CANDIDATE_FAILED: str = "candidate_failed"
COMPARE_CANDIDATE_ONLY_PASS: str = "candidate_only_pass"
COMPARE_CANDIDATE_SMALLER: str = "candidate_smaller"
COMPARE_ORIGINAL_NOT_LARGER: str = "original_not_larger"
# - 확정 해상도 선택. 작업 JSON에 그대로 남겨 이어서 인코딩할 때 비교를 다시 하지 않음
DECISION_KEEP_ORIGINAL: str = "original"
DECISION_KEEP_DOWNSCALE: str = "downscale"
# - 축소 후보가 이기는 비교 사유. 나머지 사유는 원본 해상도 유지
_DOWNSCALE_WIN_REASONS: frozenset[str] = frozenset({COMPARE_CANDIDATE_ONLY_PASS, COMPARE_CANDIDATE_SMALLER})


def quality_granularity(integer_scale: bool, encoder: str | None = None) -> float:
    """인코더 척도에 따른 품질값 최소 간격 반환

    - 정수 척도 인코더는 인코더 척도 1눈금이 기준 척도에서 `1 / scale` 간격이므로 그 값을 씀
    """
    if not integer_scale:
        return QUALITY_GRANULARITY_DECIMAL
    scale = encoder_quality_scale(encoder)
    return QUALITY_GRANULARITY_INTEGER if scale <= 0 else QUALITY_GRANULARITY_INTEGER / scale


@dataclass(frozen=True, slots=True)
class QualityProbe:
    """품질값 하나에서 잰 표본: VMAF, SSIM, 그 품질값의 비트레이트(kbps), 측정 불가 원인 코드"""

    quality: float
    vmaf: float | None = None
    ssim: float | None = None
    bitrate_kbps: float = 0.0
    cause: str = ""

    @property
    def measurable(self) -> bool:
        """VMAF나 SSIM 중 하나라도 측정되었는지"""
        return self.vmaf is not None or self.ssim is not None


@dataclass(frozen=True, slots=True)
class TuneTarget:
    """목표 화질 기준. 기본값은 화질 분석 왕복 측정과 같은 상수"""

    vmaf_min: float = ROUNDTRIP_VMAF_THRESHOLD
    ssim_min: float = ROUNDTRIP_SSIM_THRESHOLD

    @property
    def cache_key(self) -> str:
        """캐시 키에 넣을 기준 문자열. 같은 의미의 값이 같은 키가 되게 자릿수를 고정"""
        return f"{self.vmaf_min:.3f}/{self.ssim_min:.6f}"


@dataclass(frozen=True, slots=True)
class TuneResult:
    """탐색 결과: 고른 품질값, 잰 프로브 목록, 수렴 여부, 사유 코드와 측정 불가 원인 코드"""

    best_quality: float
    probes: tuple[QualityProbe, ...]
    converged: bool
    reason: str
    cause: str = ""

    @property
    def best_probe(self) -> QualityProbe | None:
        """고른 품질값의 프로브. 그 값으로 잰 표본이 없으면 None"""
        for probe in reversed(self.probes):
            if probe.quality == self.best_quality:
                return probe
        return None


@dataclass(frozen=True, slots=True)
class DownscaleComparison:
    """축소 후보와 원본 규격의 비교 판정 결과"""

    use_downscale: bool
    candidate_probe: QualityProbe
    original_probe: QualityProbe
    reason: str = field(default="")

    @property
    def cause(self) -> str:
        """측정 불가 판정의 원인 코드. 측정한 비교는 빈 문자열"""
        return self.original_probe.cause or self.candidate_probe.cause


def probe_passes(probe: QualityProbe | None, target: TuneTarget) -> bool:
    """프로브가 목표를 넘었는지 판정. SSIM은 항상, VMAF는 있을 때만 기준을 넘어야 함

    - 두 점수가 모두 없으면 판정할 수 없으므로 거짓(실패)으로 봄
    """
    if probe is None or not probe.measurable:
        return False
    if probe.ssim is not None and probe.ssim < target.ssim_min:
        return False
    if probe.vmaf is None:
        return probe.ssim is not None
    return probe.vmaf >= target.vmaf_min


def tune_bounds(baseline_quality: float, *, delta_max: float = PROTECT_CQ_DELTA_MAX) -> tuple[float, float]:
    """탐색 구간 반환: 기준 품질값부터 품질값 자동 조절 한도까지

    - 저화질 보호가 허용하는 폭을 넘지 않게 하려고 상한을 자동 조절 한도로 둠
    - 자동 조절 한도는 절대 상한 40을 넘지 않음
    """
    return (baseline_quality, protect_cq_upper_bound(baseline_quality, delta_max))


def _measure_safely(
    measure: Callable[[float], QualityProbe | None],
    quality: float,
) -> QualityProbe:
    """측정 함수를 호출하고 실패를 점수 없는 프로브로 바꿈

    - 샘플 인코딩 프로세스 실패처럼 측정 함수가 예외를 던지는 경우를 탐색 중단 없이 처리
    - 예외나 빈 결과는 원인 코드를 함께 담아 나중에 기록에서 이유를 밝힘
    """
    try:
        probe = measure(quality)
    except Exception:
        probe = None
    if probe is None:
        return QualityProbe(quality=quality, cause=CAUSE_MEASURE_ERROR)
    return QualityProbe(
        quality=quality,
        vmaf=probe.vmaf,
        ssim=probe.ssim,
        bitrate_kbps=probe.bitrate_kbps,
        cause=probe.cause,
    )


def gate_quality(
    low: float,
    high: float,
    *,
    max_probes: int = TUNE_MAX_PROBES,
    integer_scale: bool = False,
    encoder: str | None = None,
) -> float:
    """모든 프로브가 실패할 때 이진 탐색이 `max_probes` 안에 닿는 가장 낮은 품질값

    - 실패하면 상한이 그 후보로 내려오는 탐색 규칙을 그대로 따라 마지막 후보를 구함
    - 이 값이 통과하지 못하면 같은 상한 안의 탐색도 어떤 값을 통과시키지 못하므로 한 번만 재고 끝냄
    """
    low_bound, high_bound = (low, high) if high >= low else (high, low)
    granularity = quality_granularity(integer_scale, encoder)

    def _snap(value: float) -> float:
        return snap_quality(
            value, q_min=low_bound, q_max=high_bound, integer_scale=integer_scale, encoder=encoder
        )

    lo = low_bound
    hi = high_bound
    seen: set[float] = set()
    candidate = _snap((lo + hi) / 2.0)
    last = candidate
    while candidate not in seen and len(seen) < max_probes:
        seen.add(candidate)
        last = candidate
        hi = candidate
        if hi - lo < granularity:
            break
        candidate = _snap((lo + hi) / 2.0)
    return last


def search_quality(
    measure: Callable[[float], QualityProbe | None],
    low: float,
    high: float,
    target: TuneTarget | None = None,
    *,
    max_probes: int = TUNE_MAX_PROBES,
    integer_scale: bool = False,
    encoder: str | None = None,
    max_elapsed_sec: float | None = TUNE_TIME_BUDGET_SEC,
    clock: Callable[[], float] = time.monotonic,
) -> TuneResult:
    """목표를 통과하는 가장 높은 품질값을 이진 탐색으로 찾음

    - 모든 프로브가 실패할 때의 최저 후보를 게이트로 먼저 재고, 통과하지 못하면 탐색 없이 기준 품질값으로 되돌림
    - 게이트가 통과하면 주어진 구간의 중간부터 이진 탐색하며, 게이트 값과 같은 후보는 다시 재지 않고 그 결과를 씀
    - 통과하면 아래 경계를, 실패하면 위 경계를 옮기며 통과한 최고값만 후보로 남겨 실패한 값을 돌려주지 않음
    - 프로브 수 상한이나 인코더 눈금 미만 구간에서 멈추고, 아무 값도 통과하지 못하면 기준 품질값으로 되돌림
    - 정수 척도 인코더는 인코더 척도 1눈금 단위로만 시험해 실제 인자와 같은 품질값을 잼
    - `max_elapsed_sec` 예산을 넘겼거나 남은 예산이 직전 프로브 소요 시간보다 짧으면 다음 프로브를 시작하지 않고
      그때까지의 결과로 멈춤. 게이트 값은 프로브 수 상한에 넣지 않으므로 영상 하나가 `max_probes + 1`회까지 잼
    """
    resolved_target = target if target is not None else TuneTarget()
    low_bound, high_bound = (low, high) if high >= low else (high, low)
    granularity = quality_granularity(integer_scale, encoder)
    probes: list[QualityProbe] = []
    seen: set[float] = set()
    started_at = clock()
    last_probe_sec: float | None = None

    def _snap(value: float) -> float:
        return snap_quality(value, q_min=low_bound, q_max=high_bound, integer_scale=integer_scale, encoder=encoder)

    def _budget_spent() -> bool:
        return max_elapsed_sec is not None and clock() - started_at >= max_elapsed_sec

    def _too_late_for_next_probe() -> bool:
        """다음 프로브를 끝낼 시간이 남았는지. 직전 프로브보다 짧으면 끝내지 못할 프로브를 시작하지 않음"""
        if last_probe_sec is None or max_elapsed_sec is None:
            return _budget_spent()
        remaining = max_elapsed_sec - (clock() - started_at)
        return remaining <= 0 or remaining < last_probe_sec

    def _run_probe(quality: float) -> QualityProbe:
        nonlocal last_probe_sec
        seen.add(quality)
        probe_started = clock()
        probe = _measure_safely(measure, quality)
        last_probe_sec = clock() - probe_started
        probes.append(probe)
        return probe

    lo = low_bound
    hi = high_bound
    # - 상한이 아직 시험되지 않았으면 통과 직후 상한을 바로 재서 구간 전체가 통과할 때 2회로 끝냄
    ceiling_untested = True
    jump_to_ceiling = False
    best_pass: float | None = None
    candidate = _snap((lo + hi) / 2.0)
    if not _too_late_for_next_probe():
        gate_probe = _run_probe(
            gate_quality(
                low_bound, high_bound, max_probes=max_probes, integer_scale=integer_scale, encoder=encoder
            )
        )
        if probe_passes(gate_probe, resolved_target):
            # - 게이트가 통과했으므로 예산이 탐색을 끊어도 이 값은 잃지 않음
            best_pass = gate_probe.quality
        else:
            reason = REASON_FALLBACK_BASELINE if gate_probe.measurable else REASON_UNMEASURABLE
            cause = "" if gate_probe.measurable else (gate_probe.cause or CAUSE_NO_METRIC)
            return TuneResult(best_quality=low_bound, probes=tuple(probes), converged=False, reason=reason, cause=cause)
    bisection_probes = 0
    while candidate not in seen and bisection_probes < max_probes:
        # - 예산을 넘겼거나 남은 시간이 직전 프로브보다 짧으면 새 프로브를 시작하지 않고, 이미 통과한 값이 있으면 그 값을 남김
        if _too_late_for_next_probe():
            break
        probe = _run_probe(candidate)
        bisection_probes += 1
        if probe_passes(probe, resolved_target):
            best_pass = candidate
            lo = candidate
            jump_to_ceiling = ceiling_untested
        else:
            hi = candidate
            ceiling_untested = False
            jump_to_ceiling = False
        if hi - lo < granularity:
            break
        candidate = _snap(hi) if jump_to_ceiling else _snap((lo + hi) / 2.0)

    measured = [probe for probe in probes if probe.measurable]
    if best_pass is None:
        reason = REASON_FALLBACK_BASELINE if measured else REASON_UNMEASURABLE
        # - 프로브를 하나도 시작하지 못한 경우는 시간 예산이 탐색을 막은 것
        return TuneResult(
            best_quality=low_bound,
            probes=tuple(probes),
            converged=False,
            reason=reason,
            cause="" if measured else CAUSE_TIME_BUDGET,
        )
    return TuneResult(best_quality=best_pass, probes=tuple(probes), converged=True, reason=REASON_CONVERGED)


def compare_downscale(
    candidate_probe: QualityProbe,
    original_probe: QualityProbe,
    target: TuneTarget | None = None,
) -> DownscaleComparison:
    """축소 후보와 원본 규격 중 목표를 넘으면서 비트레이트가 낮은 쪽을 고름

    - 축소 후보나 원본 중 하나라도 화질을 재지 못했으면 판정 불가로 원본 해상도를 유지
    - 축소 후보가 목표를 못 넘으면 원본 유지, 후보만 넘으면 축소
    - 둘 다 넘으면 비트레이트가 낮은 쪽을 고르고, 같으면 해상도를 지키려고 원본 유지
    """
    resolved_target = target if target is not None else TuneTarget()
    # - 원본을 재지 못했으면 후보 통과만으로 축소를 고르면 안 되므로, 판정 불가로 원본 해상도를 유지
    if not original_probe.measurable or not candidate_probe.measurable:
        return DownscaleComparison(False, candidate_probe, original_probe, REASON_UNMEASURABLE)
    candidate_passes = probe_passes(candidate_probe, resolved_target)
    if not candidate_passes:
        return DownscaleComparison(False, candidate_probe, original_probe, COMPARE_CANDIDATE_FAILED)
    if not probe_passes(original_probe, resolved_target):
        return DownscaleComparison(True, candidate_probe, original_probe, COMPARE_CANDIDATE_ONLY_PASS)
    if candidate_probe.bitrate_kbps < original_probe.bitrate_kbps:
        return DownscaleComparison(True, candidate_probe, original_probe, COMPARE_CANDIDATE_SMALLER)
    return DownscaleComparison(False, candidate_probe, original_probe, COMPARE_ORIGINAL_NOT_LARGER)


def format_comparison_reason(comparison: DownscaleComparison) -> str:
    """축소 후보 비교 결과를 사유 한 줄로 바꿈

    - 축소를 유지하면 원본 규격 대비 비트레이트 차이를 함께 적어 판단 근거를 남김
    """
    if comparison.reason == REASON_UNMEASURABLE:
        return "품질값 정밀 결정: 원본 해상도 유지 (화질 측정 불가)"
    if not comparison.use_downscale:
        return (
            "품질값 정밀 결정: 원본 해상도 유지 (축소 시 화질 기준 미달)"
            if comparison.reason == COMPARE_CANDIDATE_FAILED
            else "품질값 정밀 결정: 원본 해상도 유지 (축소 이득 없음)"
        )
    saving = relative_bitrate_saving_percent(comparison)
    if comparison.reason == COMPARE_CANDIDATE_ONLY_PASS:
        return "품질값 정밀 결정: 축소 유지 (원본 해상도는 화질 기준 미달)"
    return f"품질값 정밀 결정: 축소 유지 (원본 해상도 대비 {saving}% 작음)"


def relative_bitrate_saving_percent(comparison: DownscaleComparison) -> int:
    """축소 후보가 원본 규격보다 작은 비트레이트 비율(%). 원본 비트레이트를 모르면 0"""
    original = comparison.original_probe.bitrate_kbps
    if original <= 0:
        return 0
    ratio = 1.0 - comparison.candidate_probe.bitrate_kbps / original
    return max(0, round(ratio * 100))


def format_result_reason(result: TuneResult) -> str:
    """탐색 결과를 사유 한 줄로 바꿈. 6a-2 화면과 표시가 같은 표현을 쓰도록 한 곳에 둠

    - 측정한 프로브가 VMAF 없이 SSIM만으로 판정됐으면 사유 괄호에 SSIM 대체를 덧붙여 지표를 밝힘
    """
    value = format_cq_value(result.best_quality)
    note = ", SSIM 대체" if _decided_by_ssim_only(result) else ""
    if result.reason == REASON_UNMEASURABLE:
        return f"품질값 {value} 유지 (화질 측정 불가)"
    if result.reason == REASON_FALLBACK_BASELINE:
        return f"품질값 {value} 유지 (기준 미달{note})"
    return f"품질값 {value} 확인 (정밀 시험 {len(result.probes)}회{note})"


def _decided_by_ssim_only(result: TuneResult) -> bool:
    """판정이 VMAF 없이 SSIM만으로 이뤄졌는지

    - 고른 품질값의 프로브가 VMAF 없이 SSIM만으로 판정됐으면 SSIM 대체로 판정한 것
    - 그 값으로 잰 프로브가 없으면(기준 품질값으로 되돌린 결과) 측정한 프로브가 모두 SSIM만일 때만 참
    - 지표를 잴 수 없는 프로브(점수 없음)는 세지 않음
    """
    if result.reason == REASON_UNMEASURABLE:
        return False
    best = result.best_probe
    if best is not None and best.measurable:
        return best.vmaf is None and best.ssim is not None
    measured = [probe for probe in result.probes if probe.measurable]
    return bool(measured) and all(probe.vmaf is None and probe.ssim is not None for probe in measured)


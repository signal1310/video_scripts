"""인코딩 실행 전 품질값 정밀 결정 단계(결정 18, 6a-2/6a-3)

- 대상 선택은 순수 규칙(`core.precise_tune_policy.should_precise_tune`)이 배치를 만들 때 정함
- 이 모듈은 실행만 맡고, 구간 표본 측정은 `sample_probe_measurement`, 탐색과 결과 캐시는 `sample_tuner_service`를 그대로 씀
- 축소 후보는 같은 구간 표본으로 [원본(크롭) + 보호 품질값]을 한 번 더 재서 원본 규격 유지 여부를 정함
- 진행은 사전 예측과 같은 단계 이벤트로 보내 화면이 정밀 결정 차례를 함께 표시
- 취소되면 `TuneResult.converged`가 거짓이므로 호출자가 계획한 품질값을 그대로 씀
"""

import dataclasses
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from src.core.encode.encode_plan import EncodePlan
from src.core.evaluation.sample_tuner import (
    DECISION_KEEP_DOWNSCALE,
    DECISION_KEEP_ORIGINAL,
    REASON_UNMEASURABLE,
    TUNE_PROGRESS_TOTAL,
    DownscaleComparison,
    QualityProbe,
    TuneResult,
    TuneTarget,
    format_comparison_reason,
    format_result_reason,
)
from src.core.precise_tune_policy import (
    original_resolution_maxrate_kbps,
    should_compare_downscale,
)
from src.core.quality_target import TUNE_TIME_BUDGET_SEC, format_cq_value
from src.service.encode.encode_events import (
    EVENT_PHASE,
    PHASE_PRECISE_TUNE,
    EncodeEvent,
    EventSink,
    TuningPhase,
)
from src.service.encode.encode_job import EncodeJob
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_ports import ProcessFactory
from src.service.encode.encode_trace import EV_END, trace, trace_stage
from src.service.encode.sample_tuner_service import (
    CompareRequest,
    ProbeOptions,
    SampleTunerCache,
    TuneJob,
    TuneOptions,
    TuneRequest,
    compare_downscale_cached,
    open_default_cache,
    tune_quality_cached,
    tuning_black_ratios,
    tuning_segments,
)

# - 주입한 탐색 함수의 서명. 기본값은 캐시를 먼저 확인하는 서비스 진입점
TuneCall = Callable[..., TuneResult]
# - 주입한 축소 비교 함수의 서명. 기본값은 캐시를 먼저 확인하는 서비스 진입점
CompareCall = Callable[..., DownscaleComparison]
# - 주입한 검은 구간 비율 스캔 함수의 서명. (원본 경로, 길이) -> 대표 구간별 검은 비율
BlackRatioScan = Callable[[str, float], tuple[float, ...] | None]


def original_resolution_plan(plan: EncodePlan, job: EncodeJob, maxrate_kbps: int | None) -> EncodePlan:
    """축소 계획에서 scale과 축소 상한을 빼고 원본(크롭) 해상도 계획으로 바꿈

    - crop은 그대로 남겨 잘라내기 확정 영상의 구도를 유지
    - 원본 화소 크기를 모르면 출력 크기를 비우고 scale만 빼서 원본 프레임을 그대로 씀
    """
    width, height = job.source_width or 0, job.source_height or 0
    return dataclasses.replace(
        plan,
        output_size=(width, height) if width > 0 and height > 0 else None,
        scale_filter=None,
        maxrate_kbps=maxrate_kbps,
    )


def replace_downscale_with_original(
    job: EncodeJob,
    plan: EncodePlan,
    maxrate_kbps: int | None,
) -> tuple[EncodeJob, EncodePlan]:
    """원본 해상도 옵션이 이겼을 때 작업과 계획을 원본 규격으로 바꿔 돌려줌

    - 사전 예측과 사후 게이트가 쓰는 목표 비트레이트도 원본 해상도 기준 값으로 함께 바꿈
    - 확정 결과를 작업에 남겨 이어서 인코딩할 때 같은 비교를 반복하지 않음
    """
    original_target = job.original_target_kbps
    new_plan = original_resolution_plan(plan, job, maxrate_kbps)
    new_job = dataclasses.replace(
        job,
        output_size=new_plan.output_size,
        scale_filter=None,
        maxrate_kbps=maxrate_kbps,
        corrected_target_kbps=original_target if original_target is not None else job.corrected_target_kbps,
        downscale_decision=DECISION_KEEP_ORIGINAL,
    )
    return new_job, new_plan


def precise_phase_event(
    batch_id: int,
    source_path: str,
    *,
    probe_index: int,
    probe_total: int,
    previous_quality: float,
    current_quality: float = 0.0,
    reason: str = "",
    resolution: str = "",
) -> EncodeEvent:
    """품질값 정밀 결정 단계 이벤트. current_quality는 탐색이 끝난 뒤 확정 값만 담음"""
    return EncodeEvent(
        kind=EVENT_PHASE,
        batch_id=batch_id,
        source_path=source_path,
        phase=TuningPhase(
            stage=PHASE_PRECISE_TUNE,
            baseline_quality=previous_quality,
            previous_quality=previous_quality,
            current_quality=current_quality,
            probe_index=probe_index,
            probe_total=probe_total,
            precise_quality=current_quality if current_quality > 0 else None,
            precise_reason=reason,
            precise_resolution=resolution,
        ),
    )


@dataclass(frozen=True, slots=True)
class PreciseTuneOutcome:
    """정밀 결정 결과와 인코딩 계획에 반영할 품질값, 해상도 판정, 결과 사유 줄

    - decision이 DECISION_KEEP_ORIGINAL이면 호출자가 출력 해상도와 최대 비트레이트를 원본 규격으로 바꿈
    - maxrate_kbps는 원본 규격에서 적용할 최대 비트레이트(상한이 없으면 None)
    - comparison_cause는 측정 불가로 끝난 축소 비교의 원인 코드이며, 측정했거나 비교하지 않았으면 빈 문자열
    - 탐색 자체의 원인 코드는 result.cause에 있음
    """

    result: TuneResult
    previous_quality: float
    adopted_quality: float
    reason: str
    decision: str = ""
    maxrate_kbps: int | None = None
    comparison_cause: str = ""


class PreciseQualityTuner:
    """영상 한 개의 정밀 결정을 실행하고 확정 품질값을 돌려줌

    - 캐시를 먼저 확인하는 서비스 진입점을 그대로 쓰므로 같은 계획의 재실행은 샘플 인코딩을 건너뜀
    - 취소되면 결과를 그대로 돌려주고 호출자가 계획 품질값을 유지하게 함
    """

    def __init__(
        self,
        *,
        ffmpeg_exec: str,
        process_factory: ProcessFactory,
        abort: threading.Event,
        control: PauseControl | None = None,
        emit: EventSink | None = None,
        cache: SampleTunerCache | None = None,
        tune: TuneCall | None = None,
        compare: CompareCall | None = None,
        delta_max: float | None = None,
        process_priority: str | None = None,
        scan_black_ratios: BlackRatioScan | None = None,
        target: TuneTarget | None = None,
        time_budget_sec: float = TUNE_TIME_BUDGET_SEC,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ffmpeg: str = ffmpeg_exec
        self._factory: ProcessFactory = process_factory
        self._abort: threading.Event = abort
        self._control: PauseControl | None = control
        self._emit: EventSink | None = emit
        self._cache: SampleTunerCache = cache if cache is not None else open_default_cache()
        self._tune: TuneCall = tune if tune is not None else tune_quality_cached
        self._compare: CompareCall = compare if compare is not None else compare_downscale_cached
        self._delta_max: float | None = delta_max
        self._priority: str | None = process_priority
        # - 영상 한 개 정밀 탐색의 최대 경과 시간. 넘기면 그때까지의 결과로 멈춤
        self._time_budget_sec: float = time_budget_sec
        # - 배치 설정의 화질 기준을 그대로 써서 정밀 탐색과 축소 비교가 같은 목표로 판정하게 함
        self._target: TuneTarget = target if target is not None else TuneTarget()
        self._scan_black_ratios: BlackRatioScan = (
            scan_black_ratios if scan_black_ratios is not None else self._default_black_ratios
        )
        # - 검은 구간 단계의 소요 시간도 호출자가 주입한 시계로 재 가짜 시계 테스트와 일치시킴
        self._clock: Callable[[], float] = clock

    def _default_black_ratios(self, source_path: str, duration_sec: float) -> tuple[float, ...] | None:
        """기본 검은 구간 비율 스캔. 원본이 없거나 취소됐으면 None"""
        return tuning_black_ratios(source_path, duration_sec, ffmpeg_exec=self._ffmpeg, cancel_event=self._abort)

    def __call__(self, batch_id: int, job: EncodeJob, plan: EncodePlan) -> PreciseTuneOutcome | None:
        """정밀 결정을 실행. 취소로 중단했으면 None"""
        source = job.source_path
        previous_quality = job.quality
        tune_job = TuneJob(
            source_path=source,
            source_size=job.source_size,
            source_mtime_ns=job.source_mtime_ns,
            source_duration_sec=job.source_duration_sec,
            encoder=plan.encoder,
            baseline_quality=job.quality if job.baseline_quality is None else job.baseline_quality,
            width=job.source_width or 0,
            height=job.source_height or 0,
        )
        self._notify(batch_id, source, previous_quality, 0, TUNE_PROGRESS_TOTAL)
        with trace_stage(batch_id, job.filename, "black_scan", clock=self._clock) as stage:
            black_ratios = self._scan_black_ratios(source, job.source_duration_sec)
            kept = tuning_segments(job.source_duration_sec, black_ratios)
            stage.add(ratios=",".join(f"{ratio:.2f}" for ratio in black_ratios or ()),
                      segments=len(kept),
                      dropped=len(tuning_segments(job.source_duration_sec)) - len(kept))

        def _on_probe(index: int, total: int, _quality: float) -> None:
            self._notify(batch_id, source, previous_quality, index, total)

        result = self._tune(
            request=TuneRequest(job=tune_job, plan=plan),
            options=TuneOptions(
                ffmpeg_exec=self._ffmpeg,
                process_factory=self._factory,
                cancel_event=self._abort,
                target=self._target,
                on_probe=_on_probe,
                control=self._control,
                batch_id=batch_id,
                delta_max=self._delta_max,
                black_ratios=black_ratios,
                process_priority=self._priority,
                max_elapsed_sec=self._time_budget_sec,
            ),
            cache=self._cache,
        )
        if self._abort.is_set():
            return None
        adopted = result.best_quality if result.converged else previous_quality
        detail = format_result_reason(result)
        decision = ""
        maxrate_kbps: int | None = None
        comparison_note = ""
        comparison_cause = ""
        if should_compare_downscale(
            job.precise_tune,
            job.manual_downscale,
            plan.output_size is not None,
            bool(job.downscale_decision),
        ):
            comparison = self._compare_resolution(job, plan, tune_job, result, adopted, black_ratios, batch_id)
            if self._abort.is_set():
                return None
            if comparison is not None:
                trace(batch_id, job.filename, "downscale_decision", event=EV_END,
                      candidate_quality=comparison.candidate_probe.quality,
                      candidate_vmaf=comparison.candidate_probe.vmaf,
                      candidate_kbps=comparison.candidate_probe.bitrate_kbps,
                      original_quality=comparison.original_probe.quality,
                      original_vmaf=comparison.original_probe.vmaf,
                      original_kbps=comparison.original_probe.bitrate_kbps,
                      use_downscale=comparison.use_downscale, reason=comparison.reason)
                comparison_note = format_comparison_reason(comparison)
                if comparison.reason == REASON_UNMEASURABLE:
                    # - 원본 규격을 재지 못해 승자를 정할 수 없으면 계획한 축소 옵션과 확정 품질값을 그대로 둠
                    comparison_cause = comparison.cause
                elif comparison.use_downscale:
                    decision = DECISION_KEEP_DOWNSCALE
                else:
                    decision = DECISION_KEEP_ORIGINAL
                    # - 원본 규격이 이기면 그 옵션으로 잰 보호 품질값을 확정 값으로 쓰고, 탐색 값 상세는 뺌
                    adopted = comparison.original_probe.quality
                    detail = ""
                    maxrate_kbps = original_resolution_maxrate_kbps(
                        job.original_target_kbps,
                        job.source_width or 0,
                        job.source_height or 0,
                    )
        reason = self._compose_reason(previous_quality, adopted, detail, comparison_note)
        self._notify(
            batch_id, source, previous_quality, len(result.probes), TUNE_PROGRESS_TOTAL,
            current_quality=adopted, reason=reason, resolution=decision,
        )
        return PreciseTuneOutcome(
            result=result,
            previous_quality=previous_quality,
            adopted_quality=adopted,
            reason=reason,
            decision=decision,
            maxrate_kbps=maxrate_kbps,
            comparison_cause=comparison_cause,
        )

    @staticmethod
    def _compose_reason(previous_quality: float, adopted: float, detail: str, comparison_note: str) -> str:
        """확정 품질값 이동과 탐색 상세, 해상도 판정 사유를 한 줄로 엮음

        - 값이 바뀌면 `이전 -> 확정`을 앞에 두고, 그대로면 확정 값을 밝히는 탐색 상세로 시작
        - 원본 규격이 이겨 탐색 값을 버린 경우에는 탐색 상세 대신 해상도 판정 사유만 남김
        """
        parts: list[str] = []
        if adopted != previous_quality:
            parts.append(f"품질값 정밀 결정: {format_cq_value(previous_quality)} -> {format_cq_value(adopted)}")
            if detail:
                parts.append(detail)
        else:
            parts.append(detail)
        if comparison_note:
            parts.append(comparison_note)
        return " / ".join(part for part in parts if part)

    def _compare_resolution(
        self,
        job: EncodeJob,
        plan: EncodePlan,
        tune_job: TuneJob,
        result: TuneResult,
        adopted: float,
        black_ratios: tuple[float, ...] | None,
        batch_id: int,
    ) -> DownscaleComparison | None:
        """축소 후보와 원본 규격을 같은 구간 표본으로 비교. 비교할 근거가 없으면 None

        - 원본 옵션은 crop만 남기고 scale과 축소 상한을 뺀 계획이며, 품질값은 판정이 정한 보호 값
        - 축소 옵션은 기준 품질값으로 되돌려 원본(크롭) 크기로 되돌린 표본끼리 같은 기준에서 비교
        - 탐색이 이미 잰 프로브는 그 품질값이 축소 기준 품질값과 같을 때만 재사용하고, 다르면 다시 잼
        - 정밀 탐색이 값을 정하지 못했으면(미수렴, 측정 불가) 비교도 근거가 없으므로 계획을 그대로 둠
        - 탐색과 같은 검은 구간 비율을 넘겨 두 측정이 같은 대표 구간을 쓰게 함
        """
        if not result.converged:
            return None
        probe = result.best_probe or QualityProbe(quality=adopted)
        if not probe.measurable:
            return None
        original_plan = original_resolution_plan(
            plan,
            job,
            original_resolution_maxrate_kbps(
                job.original_target_kbps,
                job.source_width or 0,
                job.source_height or 0,
            ),
        )
        candidate_quality = tune_job.baseline_quality
        reusable = probe if probe.quality == candidate_quality else None
        return self._compare(
            request=CompareRequest(
                job=tune_job,
                original_plan=original_plan,
                candidate_plan=plan,
                original_quality=job.original_quality if job.original_quality is not None else job.quality,
                candidate_quality=candidate_quality,
                candidate_probe=reusable,
            ),
            options=ProbeOptions(
                process_factory=self._factory,
                ffmpeg_exec=self._ffmpeg,
                cancel_event=self._abort,
                target=self._target,
                black_ratios=black_ratios,
                process_priority=self._priority,
                batch_id=batch_id,
            ),
            cache=self._cache,
        )

    def _notify(
        self,
        batch_id: int,
        source: str,
        previous_quality: float,
        index: int,
        total: int,
        *,
        current_quality: float = 0.0,
        reason: str = "",
        resolution: str = "",
    ) -> None:
        """진행 표시 이벤트 전달. 화면이 없으면 아무것도 하지 않음"""
        if self._emit is None:
            return
        self._emit(
            precise_phase_event(
                batch_id,
                source,
                probe_index=index,
                probe_total=total,
                previous_quality=previous_quality,
                current_quality=current_quality,
                reason=reason,
                resolution=resolution,
            )
        )

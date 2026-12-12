"""본 인코딩 전 화질 결정 단계: 정밀 결정 적용, 사전 크기 예측, 완료 결과 사유 반영

- 정밀 결정 결과를 작업과 계획에 반영하고, 해상도 판정을 작업 기록에 남김
- 절약 목적이면 샘플 크기를 예측해 폐기 기준을 넘으면 본 인코딩 없이 폐기
- 사전 예측으로 올린 품질값과 정밀 결정 사유를 완료한 인코딩 시도의 사유 줄에 반영
- 실행기 상태를 직접 읽지 않고, 추적, 기록, 이벤트, 프로세스 실행기를 인자로 받음
"""

import dataclasses
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from src.core.encode.encode_decision import (
    CAUSE_SIZE_EXCEEDS,
    CAUSE_SIZE_INCOMPLETE,
    CAUSE_SIZE_OK,
    METRIC_NONE,
    METRIC_SSIM,
    METRIC_VMAF,
    RESULT_DISCARD,
    RESULT_FAIL,
    RESULT_OK,
    RESULT_SKIP,
    STAGE_QUALITY_TRIAL,
    STAGE_SIZE_TRIAL,
    DecisionRecord,
    DecisionValue,
    decision,
)
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.encode_plan import EncodePlan
from src.core.encode.encode_state import EncodeState
from src.core.encode.ffmpeg_command import build_sample_ffmpeg_args
from src.core.encode.quality_tuning import format_saving_adjustment
from src.core.encode.stream_layout import StreamLayout
from src.core.encode_tag import with_tag_quality
from src.core.evaluation.sample_tuner import DECISION_KEEP_DOWNSCALE, DECISION_KEEP_ORIGINAL
from src.service.encode.encode_events import EventSink, main_phase_event
from src.service.encode.encode_job import EncodeJob
from src.service.encode.encode_outcome import EncodeAttempt, ItemOutcome
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_ports import ProcessFactory
from src.service.encode.encode_precise_tune import (
    PreciseTuneOutcome,
    replace_downscale_with_original,
)
from src.service.encode.encode_reasons import SAMPLE_PREDICT_REASON, join_reasons
from src.service.encode.encode_sample_predict import SampleSizePrediction, predict_saving_size
from src.service.encode.encode_trace import ItemTrace


class PreciseTuner(Protocol):
    """정밀 결정 실행기 인터페이스. 단위 테스트가 가짜 구현을 넣을 수 있게 함"""

    def __call__(
        self, batch_id: int, job: EncodeJob, plan: EncodePlan
    ) -> PreciseTuneOutcome | None:
        """품질값 정밀 결정을 실행. 취소로 중단했으면 None"""
        ...


# - 정밀 결정 실행기 공급자. 캐시 연결은 정밀 결정 대상일 때만 열도록 호출 시점에 만듦
TunerProvider = Callable[[], PreciseTuner]


@dataclass(frozen=True, slots=True)
class QualityStageResult:
    """화질 결정 단계를 통과한 작업과 계획, 완료 결과에 반영할 품질값, 결정 기록

    - sampled_bytes는 예측이 성공 구간을 모두 채웠을 때의 예측 전체 크기
    - base_quality는 사전 예측 조정 전 작업 품질값이며, 조정 사유 줄의 시작 값
    """

    job: EncodeJob
    plan: EncodePlan
    base_quality: float
    sampled_bytes: int | None = None
    adjusted_quality: float | None = None
    precise_quality: float | None = None
    precise_reason: str = ""
    decisions: tuple[DecisionRecord, ...] = ()


def run_quality_stage(
    *,
    batch_id: int,
    job: EncodeJob,
    plan: EncodePlan,
    layout: StreamLayout,
    trace: ItemTrace,
    tuner: TunerProvider,
    ffmpeg_exec: str,
    process_factory: ProcessFactory,
    abort: threading.Event,
    control: PauseControl,
    emit: EventSink,
    discard_factor: float,
    delta_max: float,
    process_priority: str | None,
    record_plan: Callable[[EncodeJob], None],
) -> QualityStageResult | ItemOutcome:
    """본 인코딩 전 화질 결정을 실행. 취소와 폐기는 ItemOutcome으로 돌려줌

    - 정밀 결정이 없으면 계획한 품질값을 그대로 씀
    - 폐기 기준을 넘은 절약 목적 항목은 샘플 예측 크기를 담은 폐기 결과를 돌려줌
    """
    source = job.source_path
    decisions: list[DecisionRecord] = []
    sampled_bytes: int | None = None
    adjusted_quality: float | None = None
    precise_quality: float | None = None
    precise_reason = ""
    precise_previous: float | None = None
    precise_resolution = ""
    base_quality = job.quality
    if job.purpose is GatePurpose.SAVING and job.precise_tune:
        with trace.stage("precise_tune", quality=job.quality) as stage:
            tuned = tuner()(batch_id, job, plan)
            if tuned is None:
                stage.add(end="cancel")
                return ItemOutcome(EncodeState.PENDING)
            stage.add(adopted=tuned.adopted_quality, previous=tuned.previous_quality,
                      decision=tuned.decision, probes=len(tuned.result.probes),
                      converged=tuned.result.converged, reason=tuned.reason)
            decisions.append(_quality_trial_record(tuned))
            precise_previous = tuned.previous_quality
            if tuned.adopted_quality != tuned.previous_quality:
                # - 정밀 결정이 고른 값은 이어지는 사전 예측과 본 인코딩에 그대로 씀
                #   처리 표식 태그의 q도 실제 인코딩 품질값과 맞춰야 이력과 어긋나지 않음
                precise_quality = tuned.adopted_quality
                job = dataclasses.replace(job, quality=precise_quality)
                plan = dataclasses.replace(
                    plan,
                    quality=precise_quality,
                    tag_value=with_tag_quality(plan.tag_value, precise_quality),
                )
                base_quality = precise_quality
            precise_reason = tuned.reason
            precise_resolution = tuned.decision
            if tuned.decision == DECISION_KEEP_ORIGINAL:
                # - 축소 후보가 원본 규격에 밀리면 출력 크기를 원본(크롭)으로 되돌리고 scale을 뺌
                #   최대 비트레이트는 원본 화소 크기가 담기는 규격 상한으로 다시 계산
                job, plan = replace_downscale_with_original(job, plan, tuned.maxrate_kbps)
            elif tuned.decision == DECISION_KEEP_DOWNSCALE:
                job = dataclasses.replace(job, downscale_decision=DECISION_KEEP_DOWNSCALE)
            if tuned.decision:
                # - 확정한 해상도 판정을 작업 기록에 남겨 이어서 인코딩할 때 같은 비교를 반복하지 않음
                record_plan(job)
    if job.purpose is GatePurpose.SAVING:
        with trace.stage("size_predict") as stage:
            prediction = predict_saving_size(
                batch_id=batch_id, job=job, plan=plan, layout=layout, ffmpeg_exec=ffmpeg_exec,
                process_factory=process_factory, abort=abort, build_args=build_sample_ffmpeg_args,
                control=control, emit=emit, discard_factor=discard_factor,
                delta_max=delta_max, process_priority=process_priority,
            )
            if prediction is None:
                stage.add(end="cancel")
                return ItemOutcome(EncodeState.PENDING)
            decisions.append(_size_trial_record(prediction, job.quality, discard_factor))
            stage.add(segments=prediction.succeeded_segments, total_segments=prediction.total_segments,
                      predicted_bytes=prediction.predicted_total_bytes,
                      ratio=prediction.predicted_total_bytes / job.source_size if job.source_size else None,
                      discard_factor=discard_factor,
                      adjusted=prediction.adjusted_quality, exceeds=prediction.exceeds_original)
            if prediction.succeeded_segments == prediction.total_segments > 0:
                sampled_bytes = prediction.predicted_total_bytes
            if prediction.exceeds_original:
                stage.add(end="skip", reason=SAMPLE_PREDICT_REASON)
                return ItemOutcome(
                    EncodeState.DISCARDED, SAMPLE_PREDICT_REASON,
                    sample_predicted_bytes=sampled_bytes, decisions=tuple(decisions),
                )
            pre_adjust_quality = job.quality
            if prediction.adjusted_quality is not None:
                # - 추가 샘플 없이 예측 비트레이트로 올린 품질값을 본 인코딩 계획에 반영
                #   처리 표식 태그의 q도 올린 품질값으로 맞춰 실제 인코딩과 이력에 남게 함
                adjusted_quality = prediction.adjusted_quality
                job = dataclasses.replace(job, quality=adjusted_quality)
                plan = dataclasses.replace(
                    plan,
                    quality=adjusted_quality,
                    tag_value=with_tag_quality(plan.tag_value, adjusted_quality),
                )
            emit(main_phase_event(
                batch_id, source, pre_adjust_quality, adjusted_quality=adjusted_quality,
                precise_quality=precise_quality, precise_reason=precise_reason,
                previous_quality=precise_previous, precise_resolution=precise_resolution,
                maxrate_kbps=plan.maxrate_kbps,
            ))
    return QualityStageResult(
        job=job,
        plan=plan,
        base_quality=base_quality,
        sampled_bytes=sampled_bytes,
        adjusted_quality=adjusted_quality,
        precise_quality=precise_quality,
        precise_reason=precise_reason,
        decisions=tuple(decisions),
    )


def _quality_trial_record(tuned: PreciseTuneOutcome) -> DecisionRecord:
    """정밀 결정 결과를 화질 시험 기록으로 바꿈. 프로브 수와 수렴 여부, 쓴 지표와 최고 점수, 축소 판정을 담음

    - 측정 불가로 끝났으면 분류 사유 대신 그 원인 코드를 남겨 나중에 이유를 확인할 수 있게 함
    - 축소 비교만 측정 불가로 끝났으면 탐색 결과와 별도로 그 원인을 comparison_cause에 담음
    """
    best = tuned.result.best_probe
    values: dict[str, DecisionValue] = {
        "previous_quality": tuned.previous_quality,
        "adopted_quality": tuned.adopted_quality,
        "probes": len(tuned.result.probes),
        "converged": tuned.result.converged,
        "metric": METRIC_NONE,
    }
    if best is not None and best.vmaf is not None:
        values["metric"] = METRIC_VMAF
        values["best_vmaf"] = best.vmaf
    elif best is not None and best.ssim is not None:
        values["metric"] = METRIC_SSIM
        values["best_ssim"] = best.ssim
    if tuned.decision:
        values["downscale"] = tuned.decision
    if tuned.comparison_cause:
        values["comparison_cause"] = tuned.comparison_cause
    cause = tuned.result.cause or tuned.result.reason
    return decision(STAGE_QUALITY_TRIAL, RESULT_OK if tuned.result.converged else RESULT_FAIL, cause, values)


def _size_trial_record(
    prediction: SampleSizePrediction, quality_before: float, discard_factor: float
) -> DecisionRecord:
    """사전 크기 예측 결과를 크기 시험 기록으로 바꿈

    - 성공 구간이 모자란 예측은 자체 원인 코드로 남겨 판단 근거가 부족했음을 밝힘
    - 성공 구간을 모두 채운 예측만 전체 크기와 원본 대비 배수를 담고, 불완전 예측은 재지 않은 값을 빼 둠
    - 폐기 배수와 조정 전후 품질값을 담음
    """
    complete = prediction.total_segments > 0 and prediction.succeeded_segments == prediction.total_segments
    values: dict[str, DecisionValue] = {
        "succeeded_segments": prediction.succeeded_segments,
        "total_segments": prediction.total_segments,
        "discard_factor": discard_factor,
        "quality_before": quality_before,
    }
    if complete:
        values["predicted_bytes"] = prediction.predicted_total_bytes
        if prediction.source_size_bytes > 0:
            values["ratio"] = prediction.predicted_total_bytes / prediction.source_size_bytes
    if prediction.adjusted_quality is not None:
        values["quality_after"] = prediction.adjusted_quality
    if not complete:
        return decision(STAGE_SIZE_TRIAL, RESULT_SKIP, CAUSE_SIZE_INCOMPLETE, values)
    if prediction.exceeds_original:
        return decision(STAGE_SIZE_TRIAL, RESULT_DISCARD, CAUSE_SIZE_EXCEEDS, values)
    return decision(STAGE_SIZE_TRIAL, RESULT_OK, CAUSE_SIZE_OK, values)


def apply_tuning_to_attempt(attempt: EncodeAttempt, stage: QualityStageResult) -> EncodeAttempt:
    """완료한 인코딩 시도에 예측 크기와 품질값 조정, 판정 사유를 반영

    - 정밀 결정과 사전 예측 조정이 모두 있으면 두 문구를 함께 남겨 판단 근거를 잃지 않게 함
    """
    if stage.sampled_bytes is not None:
        attempt = dataclasses.replace(attempt, sample_predicted_bytes=stage.sampled_bytes)
    if stage.adjusted_quality is not None:
        adjust_reason = format_saving_adjustment(stage.base_quality, stage.adjusted_quality)
        return dataclasses.replace(
            attempt,
            tuned_quality=stage.adjusted_quality,
            tuning_reason=join_reasons(stage.precise_reason, adjust_reason),
        )
    if stage.precise_quality is not None:
        # - 정밀 결정만 적용한 경우에도 결과 목록 사유 줄에 그 값을 남김
        return dataclasses.replace(
            attempt,
            tuned_quality=stage.precise_quality,
            tuning_reason=stage.precise_reason,
        )
    if stage.precise_reason:
        # - 정밀 결정이 계획한 품질값을 그대로 확인한 경우에도 판정 근거와 해상도 선택을 사유 줄에 남김
        return dataclasses.replace(attempt, tuning_reason=stage.precise_reason)
    return attempt

"""항목 단위 인코딩 실행: 사전 검사, 결과 경로 계획, 본 인코딩과 CPU 재시도, 항목 마무리

- 영상별 추적 상태와 조기 중단 기록, 이번 배치가 고른 결과 경로를 이 클래스가 소유
- 결과 경로 예약은 실행기당 하나인 ResultPathClaims를 생성자로 받아 씀
- 조기 중단 감시는 영상 하나를 인코딩할 때마다 새로 만들고, 그 감시가 중단 요청 수락 여부를 소유
"""

import dataclasses
import logging
import os
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import psutil

from src.core.command_history import STAGE_MAIN_ENCODE, command_scope
from src.core.config import RESULT_POLICY_ARCHIVE
from src.core.encode.encode_decision import (
    CAUSE_ARCHIVE_EXISTS,
    CAUSE_DECODE_FALLBACK,
    CAUSE_ENCODE_FAILED,
    CAUSE_INTERLACED,
    CAUSE_NAME_EXISTS,
    CAUSE_NO_DISK_SPACE,
    CAUSE_NO_PRIMARY_VIDEO,
    CAUSE_PART_LEFT,
    CAUSE_PATH_IN_USE,
    CAUSE_QUALITY_TUNED,
    CAUSE_SOURCE_CHANGED,
    RESULT_FAIL,
    RESULT_OK,
    RESULT_RETRY,
    RESULT_SKIP,
    STAGE_PRECHECK,
    STAGE_QUALITY_TRIAL,
    DecisionRecord,
    decision,
    main_encode_early_stop,
)
from src.core.encode.encode_decision import STAGE_MAIN_ENCODE as DECISION_MAIN_ENCODE
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.encode_paths import archive_path_of, part_path_of, path_key, resolve_output_path
from src.core.encode.encode_plan import DecodeMode, EncodePlan, choose_container
from src.core.encode.encode_process import ProcessOutcome
from src.core.encode.encode_progress import EarlyStopHit
from src.core.encode.encode_progress_series import (
    ProgressSeries,
    ProgressSeriesCollector,
    series_to_json,
)
from src.core.encode.encode_snapshot import snapshot_json
from src.core.encode.encode_state import EncodeState
from src.core.encode.ffmpeg_command import (
    HW_DECODE_SOURCE_CODECS,
    build_ffmpeg_args,
    build_sample_ffmpeg_args,
)
from src.core.encode.stream_layout import StreamLayout, parse_stream_layout
from src.core.encoder_specs import get_encode_codec_family
from src.core.evaluation.sample_tuner import TuneTarget
from src.service.encode import encode_reasons as reasons
from src.service.encode.encode_early_stop import EarlyStopWatch
from src.service.encode.encode_events import EVENT_STATE, EncodeEvent, EventSink, ProgressRelay
from src.service.encode.encode_history import EncodeHistory, ItemRow, utc_now_iso
from src.service.encode.encode_job import EncodeJob, EncodeSettings, job_to_json
from src.service.encode.encode_outcome import (
    EncodeAttempt,
    ItemOutcome,
    build_finish_fields,
    outcome_with_tuning,
)
from src.service.encode.encode_output_history import EncodeOutputHistory, query_known_tag_names
from src.service.encode.encode_path_claims import ResultPathClaims
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_ports import (
    LAYOUT_PROBE_ARGS,
    RECOVERABLE_ERRORS,
    ProbeFn,
    ProcessFactory,
    UpdateFields,
)
from src.service.encode.encode_precise_tune import PreciseQualityTuner
from src.service.encode.encode_quality_stage import apply_tuning_to_attempt, run_quality_stage
from src.service.encode.encode_quality_tuner import RetryWatch, tune_and_encode
from src.service.encode.encode_tag_io import build_tagged_plan
from src.service.encode.encode_trace import (
    EV_END,
    EV_INFO,
    ItemTrace,
    ProgressTrace,
    identity_of,
    item_start_fields,
    register_content_token,
    size_text,
    trace,
)

logger = logging.getLogger(__name__)
DISK_SPACE_RATIO: float = 1.1


class GatePlacementPort(Protocol):
    """사후 검증과 결과 배치 단계의 좁은 인터페이스"""

    def gate_and_place(
        self,
        *,
        batch_id: int,
        job: EncodeJob,
        plan: EncodePlan,
        attempt: EncodeAttempt,
        source_rating: int | None,
        decisions: list[DecisionRecord],
        trace_log: ItemTrace,
    ) -> ItemOutcome:
        """사후 검증을 통과하면 배치한 결과 상태를 돌려줌"""
        ...


@dataclass(frozen=True, slots=True)
class ItemExecutorDeps:
    """항목 실행에 필요한 실행기 의존성. 영상 간에 공유하는 상태는 실행기가 만들어 넘김"""

    history: EncodeHistory
    settings: EncodeSettings
    output_history: EncodeOutputHistory
    claims: ResultPathClaims
    abort: threading.Event
    control: PauseControl
    emit: EventSink
    update: UpdateFields
    environment: Callable[[], str]
    gate: GatePlacementPort
    remove_part: Callable[[str], None]
    forget_analysis_row: Callable[[EncodeJob], None]
    clear_encode_designation: Callable[[EncodeJob], None]
    probe: ProbeFn
    process_factory: ProcessFactory
    ffmpeg_exec: str
    clock: Callable[[], float]
    stop_requested: Callable[[], bool]


def _decided(outcome: ItemOutcome, decisions: list[DecisionRecord]) -> ItemOutcome:
    """항목 결과에 이번 시도의 결정 기록을 붙여 반환"""
    return dataclasses.replace(outcome, decisions=tuple(decisions))


class ItemExecutor:
    """항목 하나를 사전 검사부터 인코딩, 결과 배치까지 실행하고 마무리 기록을 남김

    - 워커 스레드에서만 실행하므로 화면 객체에 접근하지 않음
    - 추적 상태, 조기 중단 기록, 이번 배치의 결과 경로 표시를 잠금으로 보호
    """

    def __init__(self, deps: ItemExecutorDeps) -> None:
        self._deps: ItemExecutorDeps = deps
        self._lock: threading.Lock = threading.Lock()
        # - 항목별 추적 상태(시작 시각, 단계 소요). 본 인코딩 시작 줄이 앞 단계 누적 시간을 함께 적게 함
        self._traces: dict[str, ItemTrace] = {}
        self._early_stops: dict[str, EarlyStopHit] = {}
        # - 덮어쓰기 정책에서 이번 배치가 이미 고른 결과 경로. 같은 경로를 고른 다른 항목은 번호로 물러남
        self._written_lock: threading.Lock = threading.Lock()
        self._batch_written: set[str] = set()
        # - 항목 실행 중 본 인코딩과 정밀 결정이 함께 쓰는 실제 실행 파일 경로
        self._tuner_override: PreciseQualityTuner | None = None
        self._tuner: PreciseQualityTuner | None = None

    def set_precise_tuner(self, tuner: PreciseQualityTuner) -> None:
        """품질값 정밀 결정 실행기를 바꿔 끼움(단위 테스트가 실제 샘플 인코딩 없이 검증)"""
        self._tuner_override = tuner

    def _precise_tuner(self) -> PreciseQualityTuner:
        """정밀 결정 실행기를 처음 쓸 때 만들어 재사용. 캐시 연결은 이때 한 번만 엶"""
        deps = self._deps
        if self._tuner_override is not None:
            return self._tuner_override
        if self._tuner is None:
            self._tuner = PreciseQualityTuner(
                ffmpeg_exec=deps.ffmpeg_exec,
                process_factory=deps.process_factory,
                abort=deps.abort,
                control=deps.control,
                emit=deps.emit,
                delta_max=deps.settings.protect_cq_delta_max,
                process_priority=deps.settings.process_priority,
                target=TuneTarget(
                    vmaf_min=deps.settings.roundtrip_vmaf_threshold,
                    ssim_min=deps.settings.roundtrip_ssim_threshold,
                ),
                time_budget_sec=deps.settings.precise_tune_time_budget_sec,
                clock=deps.clock,
            )
        return self._tuner

    def process(self, batch_id: int, row: ItemRow, job: EncodeJob) -> bool:
        """항목 하나를 실행. 현재 영상 후 중지 때문에 시작하지 않았으면 참을 돌려줌"""
        deps = self._deps
        if deps.abort.is_set():
            return False
        if deps.stop_requested():
            return True
        register_content_token(batch_id, row.source_path, job.filename, job.source_size)
        deps.update(batch_id, row.source_path, {
            "state": EncodeState.RUNNING, "started_at": utc_now_iso(), "reason": "",
            # - 다시 실행할 항목은 이전 시도의 스냅샷과 환경 값을 남기지 않음
            "source_info_json": None, "result_info_json": None, "environment_json": None,
        })
        # - 이번 시도가 진행 값을 만들지 못해도 이전 시도의 시계열이 남지 않게 먼저 지움
        deps.history.delete_progress_series(batch_id, row.source_path)
        try:
            decisions: list[DecisionRecord] = []
            try:
                outcome = self._encode_item(batch_id, job, decisions)
            except RECOVERABLE_ERRORS as error:
                if deps.abort.is_set():
                    outcome = ItemOutcome(EncodeState.PENDING)
                else:
                    logger.warning("인코딩 항목 처리 중 오류: %s (%s)", row.source_path, error)
                    outcome = _decided(ItemOutcome(EncodeState.FAILED, reasons.processing_error(error)), decisions)
            self._finish(batch_id, row, job, outcome)
        finally:
            deps.claims.release(job.source_path)
        return False

    def _finish(self, batch_id: int, row: ItemRow, job: EncodeJob, outcome: ItemOutcome) -> None:
        deps = self._deps
        deps.history.update_item(batch_id, row.source_path, build_finish_fields(outcome, utc_now_iso()))
        if outcome.state in (EncodeState.PENDING, EncodeState.SKIPPED):
            # - 중지나 건너뜀으로 끝난 시도의 부분 시계열은 다음 실행까지 남기지 않음
            deps.history.delete_progress_series(batch_id, row.source_path)
        deps.emit(EncodeEvent(EVENT_STATE, batch_id, row.source_path, state=outcome.state, reason=outcome.reason))
        with self._lock:
            state = self._traces.pop(job.source_path, None)
        if state is not None:
            state.end(end=outcome.state.value, reason=outcome.reason,
                      output_bytes=outcome.output_size, source_bytes=job.source_size)
        if outcome.state is EncodeState.DONE:
            deps.forget_analysis_row(job)
            deps.clear_encode_designation(job)

    def _encode_item(self, batch_id: int, job: EncodeJob, decisions: list[DecisionRecord]) -> ItemOutcome:
        deps = self._deps
        source = job.source_path
        self._item_trace(batch_id, job).start(**item_start_fields(
            path=source, purpose=job.purpose.value, quality=job.quality,
            fps=job.fps,
            baseline_quality=job.baseline_quality, precise_tune=job.precise_tune,
            duration_sec=job.source_duration_sec, source_bytes=job.source_size,
            source_width=job.source_width, source_height=job.source_height, output_size=job.output_size,
            scale_filter=job.scale_filter, crop_filter=job.crop_filter, maxrate_kbps=job.maxrate_kbps,
            target_kbps=job.corrected_target_kbps, manual_downscale=job.manual_downscale,
            downscale_decision=job.downscale_decision, designation=job.encode_designation))
        with self._item_trace(batch_id, job).stage("precheck", check="source_changed") as stage:
            if not self._unchanged(job):
                stage.add(end="skip", reason=reasons.SOURCE_CHANGED)
                decisions.append(decision(STAGE_PRECHECK, RESULT_SKIP, CAUSE_SOURCE_CHANGED))
                return _decided(ItemOutcome(EncodeState.SKIPPED, reasons.SOURCE_CHANGED), decisions)
        free_bytes = shutil.disk_usage(os.path.dirname(source)).free
        need_bytes = job.source_size * DISK_SPACE_RATIO
        with self._item_trace(batch_id, job).stage(
            "precheck", check="disk_space", free_bytes=free_bytes, need_bytes=round(need_bytes)
        ) as stage:
            if free_bytes < need_bytes:
                stage.add(end="skip", reason=reasons.NO_DISK_SPACE)
                decisions.append(decision(
                    STAGE_PRECHECK, RESULT_SKIP, CAUSE_NO_DISK_SPACE,
                    {"free_bytes": free_bytes, "need_bytes": round(need_bytes)},
                ))
                return _decided(ItemOutcome(EncodeState.SKIPPED, reasons.NO_DISK_SPACE), decisions)
        with self._item_trace(batch_id, job).stage("layout_probe") as stage:
            probe = deps.probe(source, LAYOUT_PROBE_ARGS, deps.abort)
            layout = parse_stream_layout(probe)
            # - 원본은 보관 폴더 정리나 사용자의 이동, 삭제로 나중에 바뀔 수 있어 지금 값을 남김
            deps.update(batch_id, source, {
                "source_info_json": snapshot_json(probe), "environment_json": deps.environment(),
            })
            primary = layout.primary_video
            stage.add(streams=len(layout.streams), interlace=False if primary is None else primary.is_interlaced)
            if primary is None:
                stage.add(end="fail", reason=reasons.NO_PRIMARY_VIDEO)
                decisions.append(decision(
                    STAGE_PRECHECK, RESULT_FAIL, CAUSE_NO_PRIMARY_VIDEO, {"streams": len(layout.streams)}
                ))
                return _decided(ItemOutcome(EncodeState.FAILED, reasons.NO_PRIMARY_VIDEO), decisions)
            if primary.is_interlaced:
                stage.add(end="skip", reason=reasons.INTERLACED)
                decisions.append(decision(STAGE_PRECHECK, RESULT_SKIP, CAUSE_INTERLACED))
                return _decided(ItemOutcome(EncodeState.SKIPPED, reasons.INTERLACED), decisions)
        planned = self._plan(batch_id, job, layout, decisions)
        if isinstance(planned, ItemOutcome):
            return _decided(planned, decisions)
        plan, source_rating = planned
        stage_result = run_quality_stage(
            batch_id=batch_id, job=job, plan=plan, layout=layout, trace=self._item_trace(batch_id, job),
            tuner=self._precise_tuner, ffmpeg_exec=deps.ffmpeg_exec, process_factory=deps.process_factory,
            abort=deps.abort, control=deps.control, emit=deps.emit,
            discard_factor=deps.settings.sample_saving_discard_factor,
            delta_max=deps.settings.protect_cq_delta_max,
            process_priority=deps.settings.process_priority,
            record_plan=lambda active: deps.update(batch_id, source, {"plan_json": job_to_json(active)}),
        )

        if isinstance(stage_result, ItemOutcome):
            decisions.extend(stage_result.decisions)
            return _decided(stage_result, decisions)
        decisions.extend(stage_result.decisions)
        job, plan = stage_result.job, stage_result.plan
        if job.purpose in (GatePurpose.TRANSFORM, GatePurpose.KEYFRAME_FIX, GatePurpose.COMPAT):
            # - 변환 우선, 키프레임 교정, 호환 인코딩은 크기를 지키는 것이 목적이 아니므로
            #   품질 자동 조정 시험으로 결과가 원본 목표를 넘지 않게 맞춘 뒤 인코딩
            with self._item_trace(batch_id, job).stage(
                "quality_tune", purpose=job.purpose.value, quality=job.quality
            ) as stage:
                trial_start = len(decisions)
                plan, attempt = tune_and_encode(
                    batch_id=batch_id, job=job, plan=plan, layout=layout, ffmpeg_exec=deps.ffmpeg_exec,
                    process_factory=deps.process_factory, abort=deps.abort, emit=deps.emit,
                    build_args=build_sample_ffmpeg_args,
                    run_main=lambda active, watch: self._encode_with_fallback(
                        batch_id, job, active, sink_override=watch, decisions=decisions),
                    cancel_for_retry=lambda: deps.control.cancel_if_running(job.source_path, lambda: None),
                    remove_part=deps.remove_part, control=deps.control,
                    quality_delta_max=deps.settings.protect_cq_delta_max,
                    process_priority=deps.settings.process_priority)
                stage.add(end="cancel" if attempt.cancelled else "ok",
                          chosen=plan.quality, retries=attempt.tune_retry_count)
                decisions.insert(trial_start, decision(
                    STAGE_QUALITY_TRIAL,
                    RESULT_FAIL if attempt.cancelled else RESULT_OK,
                    CAUSE_QUALITY_TUNED,
                    {"purpose": job.purpose.value, "quality": plan.quality, "retries": attempt.tune_retry_count},
                ))
        else:
            attempt = self._encode_with_fallback(batch_id, job, plan, decisions=decisions)
        attempt = apply_tuning_to_attempt(attempt, stage_result)
        if attempt.cancelled or deps.abort.is_set():
            deps.remove_part(plan.part_path)
            return ItemOutcome(EncodeState.PENDING)
        if attempt.early_stop is not None:
            deps.remove_part(plan.part_path)
            return _decided(ItemOutcome(EncodeState.DISCARDED, reasons.EARLY_STOP_REASON,
                                        early_stop=attempt.early_stop,
                                        sample_predicted_bytes=stage_result.sampled_bytes), decisions)
        if attempt.failure is not None:
            deps.remove_part(plan.part_path)
            return _decided(outcome_with_tuning(attempt.failure, attempt), decisions)
        return _decided(deps.gate.gate_and_place(
            batch_id=batch_id, job=job, plan=plan, attempt=attempt,
            source_rating=source_rating, decisions=decisions, trace_log=self._item_trace(batch_id, job),
        ), decisions)

    def _plan(
        self, batch_id: int, job: EncodeJob, layout: StreamLayout, decisions: list[DecisionRecord]
    ) -> tuple[EncodePlan, int | None] | ItemOutcome:
        """결과 경로와 인코딩 계획을 만든다. 같은 이름 건너뜀이나 기록 충돌이면 ItemOutcome을 돌려줌"""
        deps = self._deps
        settings = deps.settings
        source = job.source_path
        container = choose_container(
            job.source_ext, layout, settings.container_policy, get_encode_codec_family(settings.encoder)
        )
        final = self._choose_output_path(job, container)
        if final is None:
            trace(batch_id, job.filename, "precheck", event=EV_END, check="name_conflict",
                  end="skip", reason=reasons.NAME_EXISTS)
            decisions.append(decision(STAGE_PRECHECK, RESULT_SKIP, CAUSE_NAME_EXISTS))
            return ItemOutcome(EncodeState.SKIPPED, reasons.NAME_EXISTS)
        archive: str | None = None
        if settings.result_policy == RESULT_POLICY_ARCHIVE:
            archive = archive_path_of(source, settings.archive_dirname)
            if os.path.exists(archive):
                trace(batch_id, job.filename, "precheck", event=EV_END, check="archive",
                      end="fail", archive_path=archive, reason=reasons.ARCHIVE_EXISTS)
                decisions.append(decision(STAGE_PRECHECK, RESULT_FAIL, CAUSE_ARCHIVE_EXISTS))
                return ItemOutcome(EncodeState.FAILED, reasons.ARCHIVE_EXISTS)
        part = part_path_of(final)
        claim_paths: list[str] = [final, part, source]
        if archive is not None:
            claim_paths.append(archive)
        # - 같은 경로를 고른 다른 항목이 먼저 임시 파일을 쓰기 시작했더라도 경로 충돌로 건너뛰게 예약을 먼저 확인
        if not deps.claims.claim(source, claim_paths):
            trace(batch_id, job.filename, "precheck", event=EV_END, check="claim",
                  end="skip", output_path=final, reason=reasons.PATH_IN_USE)
            decisions.append(decision(STAGE_PRECHECK, RESULT_SKIP, CAUSE_PATH_IN_USE))
            return ItemOutcome(EncodeState.SKIPPED, reasons.PATH_IN_USE)
        if os.path.exists(part):
            # - 같은 자리의 임시 파일은 이 실행이 만든 파일이 아니므로 임시 파일 경로는 기록하지 않고 결과 경로만 남김
            deps.update(batch_id, source, {"output_path": final})
            trace(batch_id, job.filename, "precheck", event=EV_END, check="part_file",
                  end="fail", part_path=part, reason=reasons.PART_LEFT)
            decisions.append(decision(STAGE_PRECHECK, RESULT_FAIL, CAUSE_PART_LEFT))
            return ItemOutcome(EncodeState.FAILED, reasons.PART_LEFT)
        trace(batch_id, job.filename, "precheck", event=EV_END, check="output_path",
              end="ok", output_path=final, container=container, archive_path=archive)
        plan, source_rating = build_tagged_plan(
            job=job, settings=settings, part_path=part, output_path=final, layout=layout,
            known_tag_names=query_known_tag_names(deps.output_history),
        )
        deps.update(batch_id, source, {"part_path": part, "output_path": final, "archive_path": archive})
        trace(batch_id, job.filename, "plan", event=EV_INFO,
              output_path=final, part_path=part, container=plan.container, encoder=plan.encoder,
              quality=plan.quality, output_size=size_text(plan.output_size), scale_filter=plan.scale_filter,
              crop_filter=plan.crop_filter, maxrate=plan.maxrate_kbps, decode=plan.decode_mode.value,
              source_codec=plan.source_codec, pixel_format=plan.pixel_format, profile=plan.profile)
        return plan, source_rating

    def _choose_output_path(self, job: EncodeJob, container: str) -> str | None:
        """같은 이름 처리 정책으로 결과 경로를 고르고 이번 배치가 고른 경로로 표시

        - 경로를 고르는 동안 잠금을 잡아 두 항목이 같은 결과 경로를 동시에 고르지 않게 함
        - 덮어쓰기 정책은 이번 배치가 이미 고른 경로에 덮어쓰지 않고 번호 규칙으로 물러남
        """
        settings = self._deps.settings
        with self._written_lock:
            final = resolve_output_path(
                source_path=job.source_path,
                root_dir=job.root_dir,
                output_dirname=settings.output_dirname,
                container=container,
                name_conflict=settings.name_conflict,
                result_policy=settings.result_policy,
                batch_dirname=settings.batch_dirname,
                exists=os.path.exists,
                reserved=self._batch_written,
            )
            if final is not None:
                self._batch_written.add(path_key(final))
            return final

    def _encode_with_fallback(
        self,
        batch_id: int,
        job: EncodeJob,
        plan: EncodePlan,
        *,
        sink_override: RetryWatch | None = None,
        decisions: list[DecisionRecord] | None = None,
    ) -> EncodeAttempt:
        """인코딩을 실행하고, 하드웨어 디코딩 실패는 CPU 디코딩으로 한 번 더 시도"""
        deps = self._deps
        decisions = decisions if decisions is not None else []
        margin = deps.settings.early_stop_margin
        first = self._run_ffmpeg(batch_id, job, plan, sink_override=sink_override)
        early = self._take_early_stop(job.source_path)
        if early is not None:
            # - 중단 요청이 수락됐어도 종료 코드 0이면 결과가 완성된 것이므로 일반 사후 검증으로 보냄
            if first.returncode == 0:
                decisions.append(decision(DECISION_MAIN_ENCODE, RESULT_OK))
                return EncodeAttempt()
            decisions.append(main_encode_early_stop(early, margin))
            return EncodeAttempt(early_stop=early)
        if first.cancelled:
            return EncodeAttempt(cancelled=True)
        if first.returncode == 0:
            decisions.append(decision(DECISION_MAIN_ENCODE, RESULT_OK))
            return EncodeAttempt()
        hw_source = plan.source_codec.lower() in HW_DECODE_SOURCE_CODECS
        first_code = first.returncode if first.returncode is not None else -1
        if not (hw_source and plan.decode_mode is DecodeMode.AUTO) or deps.abort.is_set():
            decisions.append(decision(
                DECISION_MAIN_ENCODE, RESULT_FAIL, CAUSE_ENCODE_FAILED,
                {"returncode": first_code, "decode_retry": False},
            ))
            return EncodeAttempt(failure=ItemOutcome(
                EncodeState.FAILED, reasons.encode_failed(first.returncode), "\n".join(first.stderr_tail),
            ))
        deps.remove_part(plan.part_path)
        decisions.append(decision(DECISION_MAIN_ENCODE, RESULT_RETRY, CAUSE_DECODE_FALLBACK,
                                  {"first_returncode": first_code}))
        trace(batch_id, job.filename, "decode_fallback", event=EV_END, end="retry",
              source_codec=plan.source_codec, first_code=first.returncode)
        retry = self._run_ffmpeg(
            batch_id, job, dataclasses.replace(plan, decode_mode=DecodeMode.CPU_ONLY), sink_override=sink_override
        )
        early = self._take_early_stop(job.source_path)
        if early is not None:
            # - CPU 재시도도 첫 시도와 같은 규칙으로: 종료 코드 0이면 결과가 완성된 것이므로 일반 사후 검증으로 보냄
            if retry.returncode == 0:
                decisions.append(decision(DECISION_MAIN_ENCODE, RESULT_OK))
                return EncodeAttempt(decode_retry=True)
            decisions.append(main_encode_early_stop(early, margin))
            return EncodeAttempt(decode_retry=True, early_stop=early)
        if retry.cancelled:
            return EncodeAttempt(cancelled=True)
        if retry.returncode == 0:
            decisions.append(decision(DECISION_MAIN_ENCODE, RESULT_OK))
            return EncodeAttempt(decode_retry=True)
        retry_code = retry.returncode if retry.returncode is not None else -1
        decisions.append(decision(
            DECISION_MAIN_ENCODE, RESULT_FAIL, CAUSE_ENCODE_FAILED,
            {"returncode": retry_code, "decode_retry": True},
        ))
        return EncodeAttempt(
            decode_retry=True,
            failure=ItemOutcome(EncodeState.FAILED, reasons.encode_retry_failed(retry.returncode),
                                "\n".join(retry.stderr_tail)),
        )


    def _run_ffmpeg(
        self, batch_id: int, job: EncodeJob, plan: EncodePlan, *, sink_override: RetryWatch | None = None
    ) -> ProcessOutcome:
        deps = self._deps
        key = job.source_path
        sink: EventSink = deps.emit if sink_override is None else sink_override
        if job.purpose is GatePurpose.SAVING:
            sink = EarlyStopWatch.for_job(
                forward=deps.emit, job=job,
                request_stop=lambda hit: self._request_early_stop(batch_id, key, hit),
                margin=deps.settings.early_stop_margin)
        series = ProgressSeriesCollector(job.source_duration_sec)
        relay = ProgressRelay(
            emit=ProgressTrace(batch_id, job.filename, clock=deps.clock).wrap(sink),
            batch_id=batch_id, source_path=key, duration_sec=job.source_duration_sec,
            elapsed=lambda: deps.control.elapsed(key), clock=deps.clock,
            series=series)
        os.makedirs(os.path.dirname(plan.part_path), exist_ok=True)
        args = build_ffmpeg_args(plan, deps.ffmpeg_exec)
        self._item_trace(batch_id, job).main_start(
            quality=plan.quality, output_size=plan.output_size, scale_filter=plan.scale_filter,
            maxrate_kbps=plan.maxrate_kbps, decode_mode=plan.decode_mode.value, encoder=plan.encoder)
        process = deps.process_factory(args, relay.feed)
        if not deps.control.launch(key, batch_id, process):
            self._store_progress_series(batch_id, key, series.build())
            return ProcessOutcome(returncode=None, cancelled=True, stderr_tail=())
        try:
            process.set_priority(deps.settings.process_priority)
        except (OSError, psutil.Error) as error:
            logger.warning("인코딩 프로세스 우선순위를 바꾸지 못했습니다: %s", error)
            trace(batch_id, job.filename, "priority", event=EV_END, end="fail",
                  priority=deps.settings.process_priority)
        else:
            trace(batch_id, job.filename, "priority", event=EV_END, end="ok",
                  priority=deps.settings.process_priority)
        try:
            with command_scope(
                STAGE_MAIN_ENCODE, args, target=key, source_path=key
            ) as handle:
                outcome = process.wait()
                handle.exit_code = None if outcome.cancelled else outcome.returncode
            return outcome
        finally:
            deps.control.release(key)
            self._store_progress_series(batch_id, key, series.build())

    def _item_trace(self, batch_id: int, job: EncodeJob) -> ItemTrace:
        """항목 추적 상태. 시작 줄을 아직 쓰지 않았으면 만들어 0초부터 잼"""
        with self._lock:
            state = self._traces.get(job.source_path)
            if state is None:
                state = ItemTrace(batch_id, job.filename, clock=self._deps.clock)
                self._traces[job.source_path] = state
            return state

    def _store_progress_series(self, batch_id: int, source_path: str, series: ProgressSeries) -> None:
        """본 인코딩 한 번의 진행 시계열을 저장하고, 만들 점이 없으면 이전 값을 지움"""
        history = self._deps.history
        if series.is_empty:
            history.delete_progress_series(batch_id, source_path)
        else:
            history.set_progress_series(batch_id, source_path, series_to_json(series))

    def _unchanged(self, job: EncodeJob) -> bool:
        try:
            stat = os.stat(job.source_path)
        except OSError:
            return False
        return stat.st_size == job.source_size and stat.st_mtime_ns == job.source_mtime_ns

    def _request_early_stop(self, batch_id: int, key: str, hit: EarlyStopHit) -> bool:
        """절약 목적 항목 하나만 조기 중단 요청. 일시중지, 즉시 중지 중이거나 실행 중이 아니면 거부(False)"""
        return self._deps.control.cancel_if_running(
            key, lambda: self._record_early_stop(batch_id, key, hit)
        )

    def _record_early_stop(self, batch_id: int, key: str, hit: EarlyStopHit) -> None:
        with self._lock:
            self._early_stops[key] = hit
        trace(batch_id, identity_of(key), "early_stop", event=EV_END, end="stop",
              progress=hit.progress, estimate_bytes=hit.estimate_bytes,
              margin=self._deps.settings.early_stop_margin)

    def _take_early_stop(self, key: str) -> EarlyStopHit | None:
        """항목의 조기 중단 기록을 꺼냄. 기록이 없으면 None"""
        with self._lock:
            return self._early_stops.pop(key, None)


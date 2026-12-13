"""인코딩 배치 실행 서비스: 대상 검사, 인코딩, 사후 게이트, 결과 배치, 기록 갱신

- 항목은 동시 실행 수만큼 워커 스레드에서 처리하며, 워커는 화면 객체에 접근하지 않음
- 상태와 진행 변화는 on_event 콜백으로 전달하고, 호출자가 화면 스레드로 옮김
- FFmpeg 프로세스, ffprobe 실행, 분석 캐시 저장소는 주입 가능. 단위 테스트는 가짜 구현을 씀
- 입력과 직렬화는 encode_job, 결과 배치는 encode_placement, 재개 준비는 encode_resume에 둠
"""

import dataclasses
import logging
import os
import shutil
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor

import psutil

from src.core.analysis.prober import resolve_ffprobe_executable
from src.core.analysis.volume_identity import volume_location
from src.core.command_history import STAGE_MAIN_ENCODE, command_scope
from src.core.config import RESULT_POLICY_ARCHIVE, RESULT_POLICY_REPLACE, RESULT_POLICY_SEPARATE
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
    CAUSE_PLACED,
    CAUSE_QUALITY_TUNED,
    CAUSE_REPLACE_PENDING,
    CAUSE_SOURCE_CHANGED,
    CAUSE_SOURCE_CONTENT_CHANGED,
    CAUSE_TAG_WRITE_FAILED,
    CAUSE_TRANSFORM_SURGE,
    RESULT_FAIL,
    RESULT_OK,
    RESULT_PENDING,
    RESULT_RETRY,
    RESULT_SKIP,
    STAGE_PLACEMENT,
    STAGE_POST_CHECK,
    STAGE_PRECHECK,
    STAGE_QUALITY_TRIAL,
    DecisionRecord,
    appended_decisions_json,
    decision,
    gate_result,
    gate_values,
    main_encode_early_stop,
)
from src.core.encode.encode_decision import (
    STAGE_MAIN_ENCODE as DECISION_MAIN_ENCODE,
)
from src.core.encode.encode_gate import GatePurpose, GateVerdict, OutputSummary, judge_result, summarize_probe
from src.core.encode.encode_paths import archive_path_of, part_path_of, path_key, resolve_output_path
from src.core.encode.encode_plan import ACTION_DROP, DecodeMode, EncodePlan, choose_container
from src.core.encode.encode_process import ProcessOutcome
from src.core.encode.encode_progress import EarlyStopHit
from src.core.encode.encode_progress_series import (
    ProgressSeries,
    ProgressSeriesCollector,
    series_to_json,
)
from src.core.encode.encode_snapshot import environment_json, snapshot_json
from src.core.encode.encode_state import UNFINISHED_STATES, EncodeState
from src.core.encode.ffmpeg_command import (
    HW_DECODE_SOURCE_CODECS,
    build_ffmpeg_args,
    build_sample_ffmpeg_args,
    resolve_ffmpeg_executable,
)
from src.core.encode.power_state import prevent_sleep
from src.core.encode.stream_layout import StreamLayout, parse_stream_layout
from src.core.encoder_specs import get_encode_codec_family
from src.core.evaluation.sample_tuner import SAMPLE_TUNER_VERSION, TuneTarget
from src.core.exceptions import DomainInterruptedError, DomainRuntimeError, DomainTimeoutError
from src.service.analysis_store import AnalysisStore, compute_fingerprint, root_scope_key, scope_matches
from src.service.encode import encode_reasons as reasons
from src.service.encode import encode_replace_pending as replace_pending
from src.service.encode.encode_early_stop import EarlyStopWatch
from src.service.encode.encode_events import EVENT_LONG_PAUSE, EVENT_STATE, EncodeEvent, EventSink, ProgressRelay
from src.service.encode.encode_history import EncodeHistory, ItemRow, utc_now_iso
from src.service.encode.encode_job import EncodeJob, EncodeSettings, job_from_json, job_to_json, resolve_workers
from src.service.encode.encode_outcome import EncodeAttempt, ItemOutcome, build_finish_fields, outcome_with_tuning
from src.service.encode.encode_output_history import EncodeOutputHistory, query_known_tag_names, record_done_output
from src.service.encode.encode_path_claims import ResultPathClaims
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_placement import place_result
from src.service.encode.encode_ports import ProbeFn, ProcessFactory, default_probe, default_process_factory
from src.service.encode.encode_precise_tune import PreciseQualityTuner
from src.service.encode.encode_quality_stage import apply_tuning_to_attempt, run_quality_stage
from src.service.encode.encode_quality_tuner import RetryWatch, tune_and_encode
from src.service.encode.encode_reasons import join_reasons
from src.service.encode.encode_tag_io import build_tagged_plan, merge_mp4_output_tags, write_result_tags
from src.service.encode.encode_trace import (
    BATCH_SCOPE,
    EV_END,
    EV_INFO,
    ItemTrace,
    ProgressTrace,
    identity_of,
    item_start_fields,
    register_content_token,
    size_text,
    trace,
    trace_batch_end,
    trace_batch_start,
    trace_stage,
)

logger = logging.getLogger(__name__)
DISK_SPACE_RATIO: float = 1.1
LAYOUT_PROBE_ARGS: tuple[str, ...] = ("-show_streams", "-show_format", "-show_chapters")
RECOVERABLE_ERRORS: tuple[type[Exception], ...] = (
    DomainRuntimeError,
    DomainTimeoutError,
    DomainInterruptedError,
    OSError,
    ValueError,
)


def _expected_stream_count(plan: EncodePlan) -> int:
    return sum(1 for action in plan.streams if action.action != ACTION_DROP)


def _decided(outcome: ItemOutcome, decisions: list[DecisionRecord]) -> ItemOutcome:
    """항목 결과에 이번 시도의 결정 기록을 붙여 반환"""
    return dataclasses.replace(outcome, decisions=tuple(decisions))


class EncodeRunner:
    """배치 하나의 대기 항목을 실행하고 결과를 배치한 뒤 기록을 갱신

    - run은 호출한 스레드를 점유하므로 화면에서는 워커 스레드에서 호출
    - pause_all, resume_all, cancel_all, request_stop_after_current는 다른 스레드에서 호출 가능
    """

    def __init__(
        self,
        history: EncodeHistory,
        settings: EncodeSettings,
        *,
        probe: ProbeFn | None = None,
        process_factory: ProcessFactory | None = None,
        on_event: EventSink | None = None,
        store: AnalysisStore | None = None,
        output_history: EncodeOutputHistory | None = None,
        cpu_count: int | None = None,
        clock: Callable[[], float] = time.monotonic,
        ffmpeg_version: Callable[[str], str] | None = None,
    ) -> None:
        self._history: EncodeHistory = history
        self._owns_output_history: bool = output_history is None
        self._output_history: EncodeOutputHistory = output_history or EncodeOutputHistory(history.db_path)
        self._settings: EncodeSettings = settings
        self._ffmpeg: str = resolve_ffmpeg_executable(settings.ffmpeg_path)
        self._probe: ProbeFn = probe if probe is not None else default_probe(resolve_ffprobe_executable(settings.ffprobe_path))
        self._factory: ProcessFactory = process_factory if process_factory is not None else default_process_factory
        self._on_event: EventSink | None = on_event
        self._store: AnalysisStore | None = store
        self._cpu_count: int = cpu_count if cpu_count is not None else (os.cpu_count() or 1)
        self._clock: Callable[[], float] = clock
        # - 실행 환경 값은 재현성 기록용이라 FFmpeg 버전 확인이 실패해도 인코딩을 막지 않음
        self._version_probe: Callable[[str], str] | None = ffmpeg_version
        self._environment_json: str = ""
        self._environment_ready: bool = False
        self._lock: threading.Lock = threading.Lock()
        # - 덮어쓰기 정책에서 이번 배치가 이미 고른 결과 경로. 같은 경로를 고른 다른 항목은 번호로 물러남
        self._written_lock: threading.Lock = threading.Lock()
        self._batch_written: set[str] = set()
        self._abort: threading.Event = threading.Event()
        self._stop_requested: bool = False
        self._control: PauseControl = PauseControl(abort=self._abort, clock=clock, notify=self._notify_long_pause)
        self._claims: ResultPathClaims = ResultPathClaims()
        self._early_stops: dict[str, EarlyStopHit] = {}
        # - 항목별 추적 상태(시작 시각, 단계 소요). 본 인코딩 시작 줄이 앞 단계 누적 시간을 함께 적게 함
        self._traces: dict[str, ItemTrace] = {}
        # - 화면 스레드에서 부르는 제어 줄이 배치 번호를 적을 수 있게 마지막으로 실행한 배치를 기억
        self._batch_id: int = 0
        self._tuner_override: PreciseQualityTuner | None = None
        self._tuner: PreciseQualityTuner | None = None

    def set_precise_tuner(self, tuner: PreciseQualityTuner) -> None:
        """품질값 정밀 결정 실행기를 바꿔 끼움(단위 테스트가 실제 샘플 인코딩 없이 검증)"""
        self._tuner_override = tuner

    def _precise_tuner(self) -> PreciseQualityTuner:
        """정밀 결정 실행기를 처음 쓸 때 만들어 재사용. 캐시 연결은 이때 한 번만 엶"""
        if self._tuner_override is not None:
            return self._tuner_override
        if self._tuner is None:
            self._tuner = PreciseQualityTuner(
                ffmpeg_exec=self._ffmpeg,
                process_factory=self._factory,
                abort=self._abort,
                control=self._control,
                emit=self._emit,
                delta_max=self._settings.protect_cq_delta_max,
                process_priority=self._settings.process_priority,
                target=TuneTarget(
                    vmaf_min=self._settings.roundtrip_vmaf_threshold,
                    ssim_min=self._settings.roundtrip_ssim_threshold,
                ),
                time_budget_sec=self._settings.precise_tune_time_budget_sec,
                clock=self._clock,
            )
        return self._tuner

    def close_output_history(self) -> None:
        """결과 이력 DB의 현재 스레드 연결을 닫음. 배치 밖에서 항목을 배치한 뒤 호출자의 정리용"""
        self._output_history.close_output_history()

    def _environment(self) -> str:
        """이 실행기의 환경 값 JSON. FFmpeg 버전은 실행기마다 한 번만 확인"""
        if not self._environment_ready:
            self._environment_ready = True
            self._environment_json = environment_json(
                self._ffmpeg_version(), self._settings.encoder, SAMPLE_TUNER_VERSION
            )
        return self._environment_json

    def _ffmpeg_version(self) -> str:
        """FFmpeg 버전 문자열. 확인 함수가 없거나 실패하면 빈 문자열"""
        if self._version_probe is None:
            return ""
        try:
            return self._version_probe(self._ffmpeg)
        except Exception as error:  # - 기록용 값이라 확인 실패가 배치를 멈추지 않게 함
            logger.warning("FFmpeg 버전을 확인하지 못했습니다: %s", error)
            return ""

    def run(self, batch_id: int) -> None:
        """배치의 대기 항목을 동시 실행하고, 중지하지 않았다면 교체 대기 항목을 다시 시도한 뒤 끝난 배치를 닫음"""
        started = self._clock()
        self._batch_id = batch_id
        settings = self._settings
        self._environment()
        try:
            rows = self._history.list_items(batch_id)
            # - 이어서 실행한 배치는 이미 진행한 항목이 있으므로 시작 줄에서 함께 밝혀 소요 시간을 읽을 수 있게 함
            resumed = any(row.state is not EncodeState.PENDING for row in rows)
            workers = resolve_workers(settings, self._cpu_count)
            trace_batch_start(
                batch_id, encoder=settings.encoder, workers=workers,
                speed_factor=settings.encode_speed_factor,
                precise_mode=settings.precise_quality_mode, vmaf_min=settings.roundtrip_vmaf_threshold,
                ssim_min=settings.roundtrip_ssim_threshold, delta_max=settings.protect_cq_delta_max,
                budget_sec=settings.precise_tune_time_budget_sec, early_margin=settings.early_stop_margin,
                result_policy=settings.result_policy, name_conflict=settings.name_conflict,
                priority=settings.process_priority, targets=len(rows), resumed=resumed)
            with prevent_sleep(self._settings.prevent_sleep):
                with trace_stage(batch_id, BATCH_SCOPE, "content_check", clock=self._clock) as stage:
                    stage.add(dropped=self._drop_content_changed(batch_id))
                with ThreadPoolExecutor(workers) as pool:
                    self._run_pending(pool, batch_id)
                if not self._abort.is_set():
                    self.retry_replace_pending(batch_id, automatic=True)
                if not any(row.state in UNFINISHED_STATES for row in self._history.list_items(batch_id)):
                    self._history.close_batch(batch_id)
        finally:
            self._control.finish()
            if self._owns_output_history:
                self._output_history.close()
            self._trace_batch_end(batch_id, started)

    def _trace_batch_end(self, batch_id: int, started: float) -> None:
        """배치 끝 줄: 전체 소요, 종료 사유, 최종 상태별 항목 수"""
        try:
            counts: dict[str, int] = {}
            for row in self._history.list_items(batch_id):
                counts[row.state.value] = counts.get(row.state.value, 0) + 1
        except Exception:
            # - 기록 읽기가 실패해도 추적 줄 때문에 원래 예외를 가리지 않음
            return
        end = "cancel" if self._abort.is_set() else ("stop_after_current" if self._stop_requested else "ok")
        trace_batch_end(batch_id, sec=self._clock() - started, end=end, counts=counts)

    def _drop_content_changed(self, batch_id: int) -> int:
        """배치 시작 전에 대상 원본의 내용 지문을 다시 재어, 저장된 지문과 다르면 그 영상을 배치에서 뺌

        - 스캔은 위치, 이름, 크기, 수정 시각만 보므로 같은 크기와 수정 시각으로 내용이 바뀐 파일을 걸러 내지 못함
        - 바뀐 영상은 저장된 분석과 영상별 지정을 쓰지 않도록 캐시를 지우고 건너뜀(다시 분석해야 함)
        - 뺀 영상 수를 돌려줘 배치 시작 추적 줄이 확인 결과를 남기게 함
        """
        if self._store is None:
            return 0
        dropped = 0
        for row in self._history.list_items(batch_id):
            if row.state is not EncodeState.PENDING:
                continue
            job = job_from_json(row.plan_json)
            current = self._current_fingerprint(job)
            if current is not None:
                register_content_token(batch_id, job.source_path, job.filename, job.source_size, fingerprint=current)
            stored = self._stored_fingerprint(job)
            if stored is None or current == stored:
                continue
            self._forget_analysis_row(job)
            location = volume_location(job.source_path)
            self._store.remove_locations([(location.volume_id, location.volume_path)])
            self._update(batch_id, row.source_path, {
                "state": EncodeState.SKIPPED, "reason": reasons.SOURCE_CONTENT_CHANGED, "ended_at": utc_now_iso(),
                "decisions_json": appended_decisions_json(
                    row.decisions_json, decision(STAGE_PRECHECK, RESULT_SKIP, CAUSE_SOURCE_CONTENT_CHANGED)),
            })
            trace(batch_id, identity_of(row.source_path), "content_check", event=EV_END, end="skip",
                  reason=reasons.SOURCE_CONTENT_CHANGED)
            dropped += 1
        return dropped

    def _stored_fingerprint(self, job: EncodeJob) -> str | None:
        """저장된 분석 캐시가 이 원본에 대해 기록한 내용 지문(위치 행 우선, 없으면 같은 범위의 이름 키)"""
        assert self._store is not None
        location = volume_location(job.source_path)
        records = self._store.fetch_locations([(location.volume_id, location.volume_path)])
        if records:
            return records[0].fingerprint
        scope = root_scope_key(job.root_dir)
        for entry in self._store.fetch_by_names([job.filename]):
            if entry.key != (job.filename, job.source_size, job.source_mtime_ns):
                continue
            if not entry.root_scope or scope_matches(entry.root_scope, scope):
                return entry.fingerprint
        return None

    def _current_fingerprint(self, job: EncodeJob) -> str | None:
        """지금 원본 파일의 내용 지문(읽지 못하면 None)"""
        try:
            return compute_fingerprint(job.source_path, job.source_size)
        except OSError:
            return None

    def _run_pending(self, pool: ThreadPoolExecutor, batch_id: int) -> None:
        """대기 항목을 풀에 넣어 실행. 현재 영상 후 중지 때문에 시작하지 못한 항목은 예약이 풀리면 같은 배치에서 다시 넣음"""
        pending = [row for row in self._history.list_items(batch_id) if row.state is EncodeState.PENDING]
        while pending and not self._abort.is_set() and not self._stop_requested:
            futures = [(row, pool.submit(self._process_item, batch_id, row, job_from_json(row.plan_json))) for row in pending]
            pending = [row for row, future in futures if future.result()]

    def request_stop_after_current(self) -> None:
        """진행 중인 항목은 끝내고 새 항목은 시작하지 않음(현재 영상 후 중지)"""
        with self._lock:
            self._stop_requested = True
        trace(self._batch_id, BATCH_SCOPE, "control", action="stop_after_current")

    def cancel_stop_after_current(self) -> None:
        """현재 영상 후 중지 예약을 취소해, 아직 시작하지 않은 항목부터 다시 시작하게 함"""
        with self._lock:
            self._stop_requested = False
        trace(self._batch_id, BATCH_SCOPE, "control", action="cancel_stop_after_current")

    def cancel_all(self) -> None:
        """진행 중인 프로세스를 종료하고 해당 항목은 대기로 되돌림(즉시 중지)"""
        trace(self._batch_id, BATCH_SCOPE, "control", action="cancel_all")
        self._abort.set()
        self._control.cancel_all()

    def pause_all(self) -> None:
        """진행 중인 모든 프로세스를 일시중지하고 장시간 안내 타이머를 시작(일시중지 제어는 encode_pause가 맡음)"""
        trace(self._batch_id, BATCH_SCOPE, "control", action="pause_all")
        self._control.pause_all()

    def pause_one(self, source: str) -> bool:
        """실행 중인 영상 하나만 일시중지하고, 멈춘 시간이 기준을 넘으면 안내 이벤트를 보냄. 적용하면 참"""
        applied = self._control.pause_one(source)
        trace(self._batch_id, identity_of(source), "control", action="pause_one", applied=applied)
        return applied

    def resume_one(self, source: str) -> bool:
        """개별 일시중지한 영상 하나를 다시 실행. 전체 일시중지 중이거나 해당 항목이 없으면 거짓"""
        applied = self._control.resume_one(source)
        trace(self._batch_id, identity_of(source), "control", action="resume_one", applied=applied)
        return applied

    def cancel_one(self, source: str) -> None:
        """실행 중인 영상 하나를 즉시 중지해 대기로 되돌리고, 나머지 항목은 계속 진행"""
        trace(self._batch_id, identity_of(source), "control", action="cancel_one")
        self._control.cancel_one(source)

    def resume_all(self) -> None:
        """일시중지한 프로세스를 모두 다시 실행. 전체 일시중지 뒤에는 개별 일시중지 항목도 함께 실행"""
        trace(self._batch_id, BATCH_SCOPE, "control", action="resume_all")
        self._control.resume_all()

    def check_long_pause(self) -> None:
        """현재 일시중지 지속 시간이 안내 기준을 넘은 항목마다 안내 이벤트를 보냄(결정 16)"""
        self._control.check_long_pause()

    def _notify_long_pause(self, batch_id: int, source: str) -> None:
        self._emit(EncodeEvent(kind=EVENT_LONG_PAUSE, batch_id=batch_id, source_path=source))

    def _process_item(self, batch_id: int, row: ItemRow, job: EncodeJob) -> bool:
        """항목 하나를 실행. 현재 영상 후 중지 때문에 시작하지 않았으면 참을 돌려줌"""
        if self._abort.is_set():
            return False
        if self._stop_requested:
            return True
        register_content_token(batch_id, row.source_path, job.filename, job.source_size)
        self._update(batch_id, row.source_path, {
            "state": EncodeState.RUNNING, "started_at": utc_now_iso(), "reason": "",
            # - 다시 실행할 항목은 이전 시도의 스냅샷과 환경 값을 남기지 않음
            "source_info_json": None, "result_info_json": None, "environment_json": None,
        })
        # - 이번 시도가 진행 값을 만들지 못해도 이전 시도의 시계열이 남지 않게 먼저 지움
        self._history.delete_progress_series(batch_id, row.source_path)
        try:
            decisions: list[DecisionRecord] = []
            try:
                outcome = self._encode_item(batch_id, job, decisions)
            except RECOVERABLE_ERRORS as error:
                if self._abort.is_set():
                    outcome = ItemOutcome(EncodeState.PENDING)
                else:
                    logger.warning("인코딩 항목 처리 중 오류: %s (%s)", row.source_path, error)
                    outcome = _decided(ItemOutcome(EncodeState.FAILED, reasons.processing_error(error)), decisions)
            self._finish(batch_id, row, job, outcome)
        finally:
            self._claims.release(job.source_path)
        return False

    def _encode_item(self, batch_id: int, job: EncodeJob, decisions: list[DecisionRecord]) -> ItemOutcome:
        source = job.source_path
        self._item_trace(job).start(**item_start_fields(
            path=source, purpose=job.purpose.value, quality=job.quality,
            fps=job.fps,
            baseline_quality=job.baseline_quality, precise_tune=job.precise_tune,
            duration_sec=job.source_duration_sec, source_bytes=job.source_size,
            source_width=job.source_width, source_height=job.source_height, output_size=job.output_size,
            scale_filter=job.scale_filter, crop_filter=job.crop_filter, maxrate_kbps=job.maxrate_kbps,
            target_kbps=job.corrected_target_kbps, manual_downscale=job.manual_downscale,
            downscale_decision=job.downscale_decision, designation=job.encode_designation))
        with self._item_trace(job).stage("precheck", check="source_changed") as stage:
            if not self._unchanged(job):
                stage.add(end="skip", reason=reasons.SOURCE_CHANGED)
                decisions.append(decision(STAGE_PRECHECK, RESULT_SKIP, CAUSE_SOURCE_CHANGED))
                return _decided(ItemOutcome(EncodeState.SKIPPED, reasons.SOURCE_CHANGED), decisions)
        free_bytes = shutil.disk_usage(os.path.dirname(source)).free
        need_bytes = job.source_size * DISK_SPACE_RATIO
        with self._item_trace(job).stage(
            "precheck", check="disk_space", free_bytes=free_bytes, need_bytes=round(need_bytes)
        ) as stage:
            if free_bytes < need_bytes:
                stage.add(end="skip", reason=reasons.NO_DISK_SPACE)
                decisions.append(decision(
                    STAGE_PRECHECK, RESULT_SKIP, CAUSE_NO_DISK_SPACE,
                    {"free_bytes": free_bytes, "need_bytes": round(need_bytes)},
                ))
                return _decided(ItemOutcome(EncodeState.SKIPPED, reasons.NO_DISK_SPACE), decisions)
        with self._item_trace(job).stage("layout_probe") as stage:
            probe = self._probe(source, LAYOUT_PROBE_ARGS, self._abort)
            layout = parse_stream_layout(probe)
            # - 원본은 보관 폴더 정리나 사용자의 이동, 삭제로 나중에 바뀔 수 있어 지금 값을 남김
            self._update(batch_id, source, {
                "source_info_json": snapshot_json(probe), "environment_json": self._environment(),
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
            batch_id=batch_id, job=job, plan=plan, layout=layout, trace=self._item_trace(job),
            tuner=self._precise_tuner, ffmpeg_exec=self._ffmpeg, process_factory=self._factory,
            abort=self._abort, control=self._control, emit=self._emit,
            discard_factor=self._settings.sample_saving_discard_factor,
            delta_max=self._settings.protect_cq_delta_max,
            process_priority=self._settings.process_priority,
            record_plan=lambda active: self._update(batch_id, source, {"plan_json": job_to_json(active)}),
        )
        if isinstance(stage_result, ItemOutcome):
            decisions.extend(stage_result.decisions)
            return _decided(stage_result, decisions)
        decisions.extend(stage_result.decisions)
        job, plan = stage_result.job, stage_result.plan
        if job.purpose in (GatePurpose.TRANSFORM, GatePurpose.KEYFRAME_FIX, GatePurpose.COMPAT):
            # - 변환 우선, 키프레임 교정, 호환 인코딩은 크기를 지키는 것이 목적이 아니므로
            #   결정 33 품질 시험으로 결과가 원본 목표를 넘지 않게 맞춘 뒤 인코딩
            with self._item_trace(job).stage("quality_tune", purpose=job.purpose.value, quality=job.quality) as stage:
                trial_start = len(decisions)
                plan, attempt = tune_and_encode(
                    batch_id=batch_id, job=job, plan=plan, layout=layout, ffmpeg_exec=self._ffmpeg,
                    process_factory=self._factory, abort=self._abort, emit=self._emit, build_args=build_sample_ffmpeg_args,
                    run_main=lambda active, watch: self._encode_with_fallback(
                        batch_id, job, active, sink_override=watch, decisions=decisions),
                    cancel_for_retry=lambda: self._control.cancel_if_running(job.source_path, lambda: None),
                    remove_part=self._remove_part, control=self._control,
                    quality_delta_max=self._settings.protect_cq_delta_max,
                    process_priority=self._settings.process_priority)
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
        if attempt.cancelled or self._abort.is_set():
            self._remove_part(plan.part_path)
            return ItemOutcome(EncodeState.PENDING)
        if attempt.early_stop is not None:
            self._remove_part(plan.part_path)
            return _decided(ItemOutcome(EncodeState.DISCARDED, reasons.EARLY_STOP_REASON,
                                        early_stop=attempt.early_stop,
                                        sample_predicted_bytes=stage_result.sampled_bytes), decisions)
        if attempt.failure is not None:
            self._remove_part(plan.part_path)
            return _decided(outcome_with_tuning(attempt.failure, attempt), decisions)
        return _decided(self._gate_and_place(batch_id, job, plan, attempt, source_rating, decisions), decisions)

    def _plan(
        self, batch_id: int, job: EncodeJob, layout: StreamLayout, decisions: list[DecisionRecord]
    ) -> tuple[EncodePlan, int | None] | ItemOutcome:
        """결과 경로와 인코딩 계획을 만든다. 같은 이름 건너뜀이나 기록 충돌이면 ItemOutcome을 돌려줌"""
        settings = self._settings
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
        if os.path.exists(part):
            # - 같은 자리의 임시 파일은 이 실행이 만든 파일이 아니므로 임시 파일 경로는 기록하지 않고 결과 경로만 남김
            self._update(batch_id, source, {"output_path": final})
            trace(batch_id, job.filename, "precheck", event=EV_END, check="part_file",
                  end="fail", part_path=part, reason=reasons.PART_LEFT)
            decisions.append(decision(STAGE_PRECHECK, RESULT_FAIL, CAUSE_PART_LEFT))
            return ItemOutcome(EncodeState.FAILED, reasons.PART_LEFT)
        if not self._claims.claim(source, (final, part)):
            trace(batch_id, job.filename, "precheck", event=EV_END, check="claim",
                  end="skip", output_path=final, reason=reasons.PATH_IN_USE)
            decisions.append(decision(STAGE_PRECHECK, RESULT_SKIP, CAUSE_PATH_IN_USE))
            return ItemOutcome(EncodeState.SKIPPED, reasons.PATH_IN_USE)
        trace(batch_id, job.filename, "precheck", event=EV_END, check="output_path",
              end="ok", output_path=final, container=container, archive_path=archive)
        plan, source_rating = build_tagged_plan(
            job=job, settings=settings, part_path=part, output_path=final, layout=layout,
            known_tag_names=query_known_tag_names(self._output_history),
        )
        self._update(batch_id, source, {"part_path": part, "output_path": final, "archive_path": archive})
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
        settings = self._settings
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
        """인코딩을 실행하고, 하드웨어 디코딩 실패는 CPU 디코딩으로 한 번 더 시도(결정 14)"""
        decisions = decisions if decisions is not None else []
        margin = self._settings.early_stop_margin
        first = self._run_ffmpeg(batch_id, job, plan, sink_override=sink_override)
        early = self._take_early_stop(job.source_path)
        if early is not None:
            # - 중단 요청이 수락됐어도 종료 코드 0이면 결과가 완성된 것이므로 일반 사후 게이트로 보냄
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
        if not (hw_source and plan.decode_mode is DecodeMode.AUTO) or self._abort.is_set():
            decisions.append(decision(
                DECISION_MAIN_ENCODE, RESULT_FAIL, CAUSE_ENCODE_FAILED,
                {"returncode": first_code, "decode_retry": False},
            ))
            return EncodeAttempt(failure=ItemOutcome(
                EncodeState.FAILED, reasons.encode_failed(first.returncode), "\n".join(first.stderr_tail),
            ))
        self._remove_part(plan.part_path)
        decisions.append(decision(DECISION_MAIN_ENCODE, RESULT_RETRY, CAUSE_DECODE_FALLBACK,
                                  {"first_returncode": first_code}))
        trace(batch_id, job.filename, "decode_fallback", event=EV_END, end="retry",
              source_codec=plan.source_codec, first_code=first.returncode)
        retry = self._run_ffmpeg(
            batch_id, job, dataclasses.replace(plan, decode_mode=DecodeMode.CPU_ONLY), sink_override=sink_override
        )
        early = self._take_early_stop(job.source_path)
        if early is not None:
            # - CPU 재시도도 첫 시도와 같은 규칙으로: 종료 코드 0이면 결과가 완성된 것이므로 일반 사후 게이트로 보냄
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
        key = job.source_path
        sink: EventSink = self._emit if sink_override is None else sink_override
        if job.purpose is GatePurpose.SAVING:
            sink = EarlyStopWatch.for_job(
                forward=self._emit, job=job,
                request_stop=lambda hit: self._request_early_stop(key, hit),
                margin=self._settings.early_stop_margin)
        series = ProgressSeriesCollector(job.source_duration_sec)
        relay = ProgressRelay(
            emit=ProgressTrace(batch_id, job.filename, clock=self._clock).wrap(sink),
            batch_id=batch_id, source_path=key, duration_sec=job.source_duration_sec,
            elapsed=lambda: self._control.elapsed(key), clock=self._clock,
            series=series)
        os.makedirs(os.path.dirname(plan.part_path), exist_ok=True)
        args = build_ffmpeg_args(plan, self._ffmpeg)
        self._item_trace(job).main_start(
            quality=plan.quality, output_size=plan.output_size, scale_filter=plan.scale_filter,
            maxrate_kbps=plan.maxrate_kbps, decode_mode=plan.decode_mode.value, encoder=plan.encoder)
        process = self._factory(args, relay.feed)
        if not self._control.launch(key, batch_id, process):
            self._store_progress_series(batch_id, key, series.build())
            return ProcessOutcome(returncode=None, cancelled=True, stderr_tail=())
        try:
            process.set_priority(self._settings.process_priority)
        except (OSError, psutil.Error) as error:
            logger.warning("인코딩 프로세스 우선순위를 바꾸지 못했습니다: %s", error)
            trace(batch_id, job.filename, "priority", event=EV_END, end="fail", priority=self._settings.process_priority)
        else:
            trace(batch_id, job.filename, "priority", event=EV_END, end="ok", priority=self._settings.process_priority)
        try:
            with command_scope(
                STAGE_MAIN_ENCODE, args, target=key, source_path=key
            ) as handle:
                outcome = process.wait()
                handle.exit_code = None if outcome.cancelled else outcome.returncode
            return outcome
        finally:
            self._control.release(key)
            self._store_progress_series(batch_id, key, series.build())

    def _gate_and_place(
        self,
        batch_id: int,
        job: EncodeJob,
        plan: EncodePlan,
        attempt: EncodeAttempt,
        source_rating: int | None = None,
        decisions: list[DecisionRecord] | None = None,
    ) -> ItemOutcome:
        """사후 게이트를 통과하면 배치하고, 아니면 결과를 지우고 판정에 맞는 상태를 돌려줌"""
        records = decisions if decisions is not None else []
        part = plan.part_path
        try:
            with self._item_trace(job).stage("tag_write") as stage:
                tag_exempt, tag_notice = write_result_tags(plan, source_rating=source_rating)
                stage.add(exempt=tag_exempt, notice=tag_notice)
        except RECOVERABLE_ERRORS as error:
            logger.warning("결과 태그 기록 실패: %s (%s)", part, error)
            self._remove_part(part)
            records.append(decision(STAGE_POST_CHECK, RESULT_FAIL, CAUSE_TAG_WRITE_FAILED))
            return ItemOutcome(EncodeState.FAILED, reasons.tag_write_failed(error), decode_retry=attempt.decode_retry)
        with self._item_trace(job).stage("output_probe", container=plan.container) as stage:
            output, info_json = self._probe_output(part, plan.container)
            output_bytes = os.path.getsize(part) if os.path.exists(part) else 0
            # - 결과 스냅샷은 배치나 폐기로 파일이 사라지기 전에 읽은 값을 남김
            if info_json is not None:
                self._update(batch_id, job.source_path, {"result_info_json": info_json})
            stage.add(streams=None if output is None else output.stream_count, bytes=output_bytes)
        verdict = judge_result(
            output=output,
            expected_stream_count=_expected_stream_count(plan),
            source_duration_sec=job.source_duration_sec,
            source_size_bytes=job.source_size,
            output_size_bytes=output_bytes,
            purpose=job.purpose,
            tag_mode=plan.tag_mode,
            tag_name=plan.tag_name,
            tag_exempt=tag_exempt,
        )
        trace(self._batch_id, job.filename, "gate", event=EV_END, verdict=verdict.value,
              purpose=job.purpose.value, output_bytes=output_bytes, source_bytes=job.source_size,
              ratio=output_bytes / job.source_size if job.source_size else None,
              streams=None if output is None else output.stream_count,
              expected=_expected_stream_count(plan), tag_exempt=tag_exempt)
        records.append(decision(STAGE_POST_CHECK, gate_result(verdict), verdict.value, gate_values(
            source_size=job.source_size, output_bytes=output_bytes,
            stream_count=None if output is None else output.stream_count,
            expected_streams=_expected_stream_count(plan), tag_exempt=tag_exempt)))
        if verdict is GateVerdict.PASS:
            # - 태그 미기록 안내와 품질값 조정 사유를 함께 남겨, 한쪽 문구가 다른 쪽을 지우지 않게 함
            done_reason = join_reasons(attempt.tuning_reason, tag_notice)
            if plan.downgrade_reason:
                # - 10비트 원본을 8비트로 저장한 사유를 결과 사유에 남김(결정 27)
                done_reason = join_reasons(plan.downgrade_reason, done_reason)
            surge = self._transform_surge_reason(job, output_bytes)
            if surge is not None:
                return outcome_with_tuning(
                    self._place(job, plan, attempt.decode_retry, join_reasons(done_reason, surge), records), attempt)
            return outcome_with_tuning(self._place(job, plan, attempt.decode_retry, done_reason, records), attempt)
        if verdict is GateVerdict.PASS_SURGE:
            # - 원본 교체는 결과가 상한을 넘었으므로 원본을 건드리지 않고 교체 대기로 남겨 사용자가 판단하게 함
            #   (강제 교체는 기존 교체 대기 재시도 경로를 그대로 씀)
            surge_reason = reasons.transform_surge_reason(output_bytes, job.source_size)
            if self._settings.result_policy == RESULT_POLICY_REPLACE:
                records.append(decision(STAGE_PLACEMENT, RESULT_PENDING, CAUSE_TRANSFORM_SURGE))
                return outcome_with_tuning(ItemOutcome(
                    EncodeState.REPLACE_PENDING,
                    surge_reason,
                    decode_retry=attempt.decode_retry,
                    output_size=output_bytes), attempt)
            # - 원본을 남기는 모드는 배치해도 되돌릴 수 있으므로 완료로 두고 사유에 급증 폭을 남김
            # - 급증 사유를 앞에 두어 `is_transform_surge_reason`(접두사 판정)이 다른 사유가 붙어도 참이 되게 함
            reason = join_reasons(
                surge_reason, plan.downgrade_reason, attempt.tuning_reason, tag_notice)
            return outcome_with_tuning(self._place(job, plan, attempt.decode_retry, reason, records), attempt)
        self._remove_part(part)
        state, reason = reasons.gate_failure(verdict)
        # - 폐기 항목은 지운 결과 크기를 기록해 원본보다 얼마나 컸는지 결과 목록에 보임
        measured = output_bytes if state is EncodeState.DISCARDED else None
        return outcome_with_tuning(
            ItemOutcome(state, reason, decode_retry=attempt.decode_retry, output_size=measured), attempt
        )

    def _transform_surge_reason(self, job: EncodeJob, output_bytes: int) -> str | None:
        """변환 우선 결과가 원본보다 커졌지만 급증 상한 안이면 그 폭을 사유로 남김(제안 2.3절 2단계)

        - 변환 우선 목적만 해당. 절약 목적은 사전 예측과 사후 게이트가 커진 결과를 이미 막고,
          키프레임 교정과 호환 인코딩은 증가를 원래 수용하며 사유가 따로 있음
        - 원본보다 크지 않으면 None
        """
        if job.purpose is not GatePurpose.TRANSFORM or output_bytes <= job.source_size:
            return None
        return reasons.transform_priority_reason(output_bytes, job.source_size)

    def _probe_output(self, part: str, container: str) -> tuple[OutputSummary | None, str | None]:
        """결과 파일 probe 요약과 저장용 스냅샷 JSON. 검사에 실패하면 둘 다 None"""
        try:
            probe = self._probe(part, LAYOUT_PROBE_ARGS, self._abort)
            return merge_mp4_output_tags(part, container, summarize_probe(probe)), snapshot_json(probe)
        except RECOVERABLE_ERRORS as error:
            logger.warning("결과 파일 검사 실패: %s (%s)", part, error)
            return None, None

    def _place(
        self, job: EncodeJob, plan: EncodePlan, decode_retry: bool, reason: str, decisions: list[DecisionRecord]
    ) -> ItemOutcome:
        with self._item_trace(job).stage("placement", target=plan.output_path) as stage:
            # - 배치 전에 결과 크기를 재 둬야, 임시 파일이 사라진 재시도가 최종 경로의 파일을 결과로 확인할 수 있음
            part_size = os.path.getsize(plan.part_path) if os.path.exists(plan.part_path) else None
            try:
                self._move_into_place(job, plan.part_path, plan.output_path)
            except OSError as error:
                stage.add(end="fail", reason=reasons.replace_pending(error))
                decisions.append(decision(STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING))
                return ItemOutcome(
                    EncodeState.REPLACE_PENDING, reasons.replace_pending(error),
                    decode_retry=decode_retry, output_size=part_size,
                )
            record_done_output(
                self._output_history, output_path=plan.output_path, encoder=plan.encoder,
                quality=plan.quality, tag_mode=plan.tag_mode, tag_name=plan.tag_name)
            output_size = os.path.getsize(plan.output_path)
        decisions.append(decision(STAGE_PLACEMENT, RESULT_OK, CAUSE_PLACED))
        return ItemOutcome(EncodeState.DONE, reason=reason, decode_retry=decode_retry, output_size=output_size)

    def _move_into_place(
        self, job: EncodeJob, part: str, final: str, expected_size: int | None = None
    ) -> None:
        """결과 임시 파일을 최종 경로로 배치(덮어쓰기 없음, 실패 시 원본 되돌림은 encode_placement가 담당)"""
        place_result(
            source=job.source_path, part=part, final=final,
            archive_dirname=self._settings.archive_dirname, policy=self._settings.result_policy,
            mtime_ns=job.source_mtime_ns, name_conflict=self._settings.name_conflict,
            expected_size=expected_size)

    def retry_replace_pending(
        self, batch_id: int, only_source: str | None = None, *, automatic: bool = False
    ) -> None:
        """교체 대기 항목을 한 번 더 배치(실행은 encode_replace_pending에 위임)"""
        replace_pending.retry_replace_pending(
            self._replace_pending_deps(), batch_id, only_source, automatic=automatic
        )

    def forfeit_replace_pending(self, batch_id: int, source_path: str) -> bool:
        """교체 대기 항목을 실패로 바꿔 더 시도하지 않음(실행은 encode_replace_pending에 위임)"""
        return replace_pending.forfeit_replace_pending(self._replace_pending_deps(), batch_id, source_path)

    def _replace_pending_deps(self) -> replace_pending.ReplacePendingContext:
        """교체 대기 처리에 넘길 실행기 의존성 묶음"""
        return replace_pending.ReplacePendingContext(
            history=self._history,
            settings=self._settings,
            output_history=self._output_history,
            owns_output_history=self._owns_output_history,
            move_into_place=self._move_into_place,
            update=self._update,
            forget_analysis_row=self._forget_analysis_row,
            clear_encode_designation=self._clear_encode_designation,
            remove_part=self._remove_part,
        )

    def replace_designated_pending(self, batch_id: int, source_path: str) -> bool:
        """사용자가 그대로 교체를 고른 교체 대기 항목을 배치(실행은 encode_replace_pending에 위임)"""
        return replace_pending.replace_designated_pending(self._replace_pending_deps(), batch_id, source_path)

    def discard_replace_pending(self, batch_id: int, source_path: str) -> tuple[bool, str]:
        """사용자가 폐기를 고른 교체 대기 항목의 임시 결과를 지움(실행은 encode_replace_pending에 위임)"""
        return replace_pending.discard_replace_pending(self._replace_pending_deps(), batch_id, source_path)

    def _finish(self, batch_id: int, row: ItemRow, job: EncodeJob, outcome: ItemOutcome) -> None:
        self._history.update_item(batch_id, row.source_path, build_finish_fields(outcome, utc_now_iso()))
        self._emit(EncodeEvent(EVENT_STATE, batch_id, row.source_path, state=outcome.state, reason=outcome.reason))
        with self._lock:
            state = self._traces.pop(job.source_path, None)
        if state is not None:
            state.end(end=outcome.state.value, reason=outcome.reason,
                      output_bytes=outcome.output_size, source_bytes=job.source_size)
        if outcome.state is EncodeState.DONE:
            self._forget_analysis_row(job)
            self._clear_encode_designation(job)

    def _clear_encode_designation(self, job: EncodeJob) -> None:
        """인코딩 지정 영상이 결과를 배치해 완료되면 지정을 해제(제안 2.2절)

        - 원본 교체, 원본 보관 후 교체 모드는 결과가 원본을 대체하므로 2중 재압축을 막으려면 항상 해제
        - 별도 폴더에 저장 모드는 설정을 켠 경우에만 유지하고, 꺼진 기본값에서는 해제
        - 출력 해상도 직접 지정과 크기 조절 방식 지정을 함께 해제해, 남은 행이 다음 스캔에서
          낡은 지정으로 쌓이지 않게 함
        """
        if not job.encode_designation:
            return
        keep = (
            self._settings.result_policy == RESULT_POLICY_SEPARATE
            and self._settings.keep_encode_designation_separate
        )
        if keep:
            return
        if self._store is None:
            return
        self._store.clear_manual_targets([job.root_dir], [job.filename])
        self._store.clear_scale_algorithms([job.root_dir], [job.filename])

    def _forget_analysis_row(self, job: EncodeJob) -> None:
        """원본 행을 분석 캐시에서 지워 다음 분석이 결과 파일을 새로 읽게 함

        - 저장 범위를 함께 넘겨 같은 이름, 크기, 수정 시각의 다른 작업 폴더 행은 남김
        """
        if self._store is not None:
            self._store.apply([(job.filename, job.source_size, job.source_mtime_ns)], [], job.root_dir)

    def _item_trace(self, job: EncodeJob) -> ItemTrace:
        """항목 추적 상태. 시작 줄을 아직 쓰지 않았으면 만들어 0초부터 잼"""
        with self._lock:
            state = self._traces.get(job.source_path)
            if state is None:
                state = ItemTrace(self._batch_id, job.filename, clock=self._clock)
                self._traces[job.source_path] = state
            return state

    def _store_progress_series(self, batch_id: int, source_path: str, series: ProgressSeries) -> None:
        """본 인코딩 한 번의 진행 시계열을 저장하고, 만들 점이 없으면 이전 값을 지움"""
        if series.is_empty:
            self._history.delete_progress_series(batch_id, source_path)
        else:
            self._history.set_progress_series(batch_id, source_path, series_to_json(series))

    def _update(self, batch_id: int, source_path: str, fields: Mapping[str, object]) -> None:
        self._history.update_item(batch_id, source_path, fields)
        if isinstance(state := fields.get("state"), EncodeState):
            self._emit(EncodeEvent(EVENT_STATE, batch_id, source_path, state=state))

    def _emit(self, event: EncodeEvent) -> None:
        if self._on_event is not None:
            self._on_event(event)

    def _unchanged(self, job: EncodeJob) -> bool:
        try:
            stat = os.stat(job.source_path)
        except OSError:
            return False
        return stat.st_size == job.source_size and stat.st_mtime_ns == job.source_mtime_ns

    def _request_early_stop(self, key: str, hit: EarlyStopHit) -> bool:
        """절약 목적 항목 하나만 조기 중단 요청. 일시중지, 즉시 중지 중이거나 실행 중이 아니면 거부(False)"""
        return self._control.cancel_if_running(key, lambda: self._record_early_stop(key, hit))

    def _record_early_stop(self, key: str, hit: EarlyStopHit) -> None:
        with self._lock:
            self._early_stops[key] = hit
        trace(self._batch_id, identity_of(key), "early_stop", event=EV_END, end="stop",
              progress=hit.progress, estimate_bytes=hit.estimate_bytes,
              margin=self._settings.early_stop_margin)

    def _take_early_stop(self, key: str) -> EarlyStopHit | None:
        """항목의 조기 중단 기록을 꺼냄. 기록이 없으면 None"""
        with self._lock:
            return self._early_stops.pop(key, None)

    def _remove_part(self, part: str) -> None:
        if part and os.path.exists(part):
            os.remove(part)



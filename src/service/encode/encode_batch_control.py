"""배치 실행 제어: 대기 항목 순회, 일시중지/중지 명령, 배치 시작 원본 지문 검사

- 즉시 중지 이벤트, 현재 영상 후 중지 표시, 실행 중인 배치 번호를 이 클래스가 소유
- 일시중지와 장시간 안내는 PauseControl이 맡고, 이 클래스가 만들어 수명을 함께 관리
- 항목 실행은 process_item 콜백으로 넘겨 받아 워커 풀에서 부름
"""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

from src.core.analysis.file_fingerprint import compute_fingerprint
from src.core.analysis.volume_identity import volume_location
from src.core.encode.encode_decision import (
    CAUSE_SOURCE_CONTENT_CHANGED,
    RESULT_SKIP,
    STAGE_PRECHECK,
    appended_decisions_json,
    decision,
)
from src.core.encode.encode_state import UNFINISHED_STATES, EncodeState
from src.core.encode.power_state import prevent_sleep
from src.service.analysis_probe_repository import root_scope_key, scope_matches
from src.service.analysis_store import AnalysisStore
from src.service.encode import encode_reasons as reasons
from src.service.encode.encode_events import EVENT_LONG_PAUSE, EncodeEvent, EventSink
from src.service.encode.encode_history import EncodeHistory, ItemRow, utc_now_iso
from src.service.encode.encode_job import EncodeJob, EncodeSettings, job_from_json, resolve_workers
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_ports import UpdateFields
from src.service.encode.encode_result_coordination import ResultActionCoordinator
from src.service.encode.encode_trace import (
    BATCH_SCOPE,
    EV_END,
    identity_of,
    register_content_token,
    register_identity,
    trace,
    trace_batch_end,
    trace_batch_start,
    trace_stage,
)

ProcessItem = Callable[[int, ItemRow, EncodeJob], bool]


class RetryReplacePending(Protocol):
    """배치 끝 자동 교체 대기 재시도 호출 계약(EncodeRunner.retry_replace_pending과 같은 시그니처)"""

    def __call__(
        self, batch_id: int, only_source: str | None = None, *, automatic: bool = False
    ) -> bool:
        """교체 대기 항목을 한 번 더 배치. 행을 바꿨으면 참"""
        ...


class BatchControl:
    """배치 한 번의 실행 루프와 중지/일시중지 상태를 소유

    - run은 호출한 스레드를 점유하므로 화면에서는 워커 스레드에서 호출
    - 제어 명령은 다른 스레드에서 호출 가능하며 중지 표시는 잠금 안에서만 바꿈
    - 실행 중인 배치 번호는 run이 시작할 때 잠금 없이 한 번만 바꾸고 그 뒤로는 읽기만 함
    """

    def __init__(
        self,
        *,
        history: EncodeHistory,
        settings: EncodeSettings,
        store: AnalysisStore | None,
        cpu_count: int,
        clock: Callable[[], float],
        emit: EventSink,
        update: UpdateFields,
        environment: Callable[[], str],
        forget_analysis_row: Callable[[EncodeJob], None],
        coordination: ResultActionCoordinator | None = None,
    ) -> None:
        self._history: EncodeHistory = history
        self._coordination: ResultActionCoordinator = (
            coordination if coordination is not None else ResultActionCoordinator()
        )
        self._settings: EncodeSettings = settings
        self._store: AnalysisStore | None = store
        self._cpu_count: int = cpu_count
        self._clock: Callable[[], float] = clock
        self._emit: EventSink = emit
        self._update: UpdateFields = update
        self._environment: Callable[[], str] = environment
        self._forget_analysis_row: Callable[[EncodeJob], None] = forget_analysis_row
        self._lock: threading.Lock = threading.Lock()
        self._stop_requested: bool = False
        self._batch_id: int = 0
        # - 항목 실행기와 튜너가 같은 중지 이벤트와 일시중지 제어를 봄
        self.abort: threading.Event = threading.Event()
        self.control: PauseControl = PauseControl(
            abort=self.abort, clock=clock, notify=self._notify_long_pause
        )

    def run(
        self,
        batch_id: int,
        *,
        process_item: ProcessItem,
        retry_replace_pending: RetryReplacePending,
        close_output_history: Callable[[], None],
    ) -> None:
        """배치의 대기 항목을 동시 실행하고, 중지하지 않았다면 교체 대기 항목을 다시 시도한 뒤 끝난 배치를 닫음"""
        started = self._clock()
        self._batch_id = batch_id
        settings = self._settings
        # - 실행 환경 값은 배치 시작 줄 전에 준비해 두어 항목별 추적이 같은 값을 씀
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
            with prevent_sleep(settings.prevent_sleep):
                with trace_stage(batch_id, BATCH_SCOPE, "content_check", clock=self._clock) as stage:
                    stage.add(dropped=self._drop_content_changed(batch_id))
                with ThreadPoolExecutor(workers) as pool:
                    self._run_pending(pool, batch_id, process_item)
                # - 배치 끝 정리는 사용자 동작을 먼저 받지 않고 기다린 뒤 최신 상태로 자동 재시도를 판단함
                self._coordination.stop_accepting_user_actions()
                self._coordination.wait_for_user_actions()
                if not self.abort.is_set():
                    retry_replace_pending(batch_id, automatic=True)
                if not any(row.state in UNFINISHED_STATES for row in self._history.list_items(batch_id)):
                    self._history.close_batch(batch_id)
        finally:
            # - 분리 전 순서 그대로: 일시중지 정리를 마친 뒤 결과 이력 연결을 닫고 마지막으로 배치 끝 줄을 남김
            self.control.finish()
            close_output_history()
            self._coordination.resume_accepting_user_actions()
            self._trace_batch_end(batch_id, started)

    def stop_requested(self) -> bool:
        """현재 영상 후 중지 표시가 켜져 있는지"""
        with self._lock:
            return self._stop_requested

    def _run_pending(self, pool: ThreadPoolExecutor, batch_id: int, process_item: ProcessItem) -> None:
        """대기 항목을 풀에 넣어 실행. 현재 영상 후 중지 때문에 시작하지 못한 항목은 예약이 풀리면 같은 배치에서 다시 넣음"""
        pending = [row for row in self._history.list_items(batch_id) if row.state is EncodeState.PENDING]
        while pending and not self.abort.is_set() and not self.stop_requested():
            futures = []
            for row in pending:
                job = job_from_json(row.plan_json)
                register_identity(job.source_path, job.filename, batch_id)
                futures.append((row, pool.submit(process_item, batch_id, row, job)))
            pending = [row for row, future in futures if future.result()]

    def _trace_batch_end(self, batch_id: int, started: float) -> None:
        """배치 끝 줄: 전체 소요, 종료 사유, 최종 상태별 항목 수"""
        try:
            counts: dict[str, int] = {}
            for row in self._history.list_items(batch_id):
                counts[row.state.value] = counts.get(row.state.value, 0) + 1
        except Exception:
            # - 기록 읽기가 실패해도 추적 줄 때문에 원래 예외를 가리지 않음
            return
        end = "cancel" if self.abort.is_set() else ("stop_after_current" if self.stop_requested() else "ok")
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
            register_identity(job.source_path, job.filename, batch_id)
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
            self._history.delete_progress_series(batch_id, row.source_path)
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
        self.abort.set()
        self.control.cancel_all()

    def pause_all(self) -> None:
        """진행 중인 모든 프로세스를 일시중지하고 장시간 안내 타이머를 시작"""
        trace(self._batch_id, BATCH_SCOPE, "control", action="pause_all")
        self.control.pause_all()

    def pause_one(self, source: str) -> bool:
        """실행 중인 영상 하나만 일시중지하고, 멈춘 시간이 기준을 넘으면 안내 이벤트를 보냄. 적용하면 참"""
        applied = self.control.pause_one(source)
        trace(self._batch_id, identity_of(source), "control", action="pause_one", applied=applied)
        return applied

    def resume_one(self, source: str) -> bool:
        """개별 일시중지한 영상 하나를 다시 실행. 전체 일시중지 중이거나 해당 항목이 없으면 거짓"""
        applied = self.control.resume_one(source)
        trace(self._batch_id, identity_of(source), "control", action="resume_one", applied=applied)
        return applied

    def cancel_one(self, source: str) -> None:
        """실행 중인 영상 하나를 즉시 중지해 대기로 되돌리고, 나머지 항목은 계속 진행"""
        trace(self._batch_id, identity_of(source), "control", action="cancel_one")
        self.control.cancel_one(source)

    def resume_all(self) -> None:
        """일시중지한 프로세스를 모두 다시 실행. 전체 일시중지 뒤에는 개별 일시중지 항목도 함께 실행"""
        trace(self._batch_id, BATCH_SCOPE, "control", action="resume_all")
        self.control.resume_all()

    def check_long_pause(self) -> None:
        """현재 일시중지 지속 시간이 안내 기준을 넘은 항목마다 장시간 일시중지 안내 이벤트를 보냄"""
        self.control.check_long_pause()

    def _notify_long_pause(self, batch_id: int, source: str) -> None:
        self._emit(EncodeEvent(kind=EVENT_LONG_PAUSE, batch_id=batch_id, source_path=source))


"""캐시 재평가를 백그라운드 스레드에서 실행하고 최신 요청의 결과만 GUI 스레드에서 적용하는 모듈"""

import logging
import threading
from collections.abc import Callable

from PyQt6.QtCore import QObject, pyqtSignal

from src.core.models import SummaryReport

_logger = logging.getLogger(__name__)

ProgressReporter = Callable[[int, int], None]
JobBuilder = Callable[[ProgressReporter], "Callable[[], SummaryReport] | None"]


def _no_progress(done: int, total: int) -> None:
    """진행 표시를 쓰지 않는 요청에 넘기는 빈 보고기"""


class RequestProgress:
    """한 번의 재평가 요청에 묶인 진행 보고기

    - 작업 스레드에서 호출되며, 그 요청이 최신이 아니게 되었거나 닫혔으면 보고를 버림
    - 실제 콜백 호출은 시그널로 GUI 스레드에서 이루어지므로 워커가 Qt 객체를 만지지 않음
    """

    def __init__(
        self,
        seq: int,
        emit: Callable[[int, int, int], None],
        is_live: Callable[[int], bool],
    ) -> None:
        self._seq = seq
        self._emit = emit
        self._is_live = is_live
        self._closed: bool = False

    def __call__(self, done: int, total: int) -> None:
        """최신 요청일 때만 (세대, 완료 수, 전체 수)를 시그널로 넘김"""
        if self._closed or not self._is_live(self._seq):
            return
        self._emit(self._seq, done, total)

    def close(self) -> None:
        """완료, 취소, 대체된 요청의 남은 진행 보고를 버리도록 닫음"""
        self._closed = True


def _close_progress(progress: RequestProgress | None) -> None:
    """진행 보고기가 있으면 닫아 이후 보고를 버림"""
    if progress is not None:
        progress.close()


class ReportEvaluator(QObject):
    """재평가 작업을 스레드에서 돌리고, 더 늦게 요청된 작업이 끝나면 앞선 결과는 버림

    - 제출마다 스레드를 만들면 슬라이더를 빠르게 움직일 때 수십 개가 DB 잠금과 GIL을 두고 경합함
    - 워커는 하나만 두고 진행 중에 들어온 요청은 최신 하나로 덮어써 다음 차례에 이어서 실행함
    - 워커 스레드는 Qt 객체에 접근하지 않고 결과와 진행을 시그널로만 넘김
    """

    _ready = pyqtSignal(int, object)
    _progress = pyqtSignal(int, int, int)
    _dropped = pyqtSignal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._latest: int = 0
        self._pending: tuple[int, Callable[[], SummaryReport]] | None = None
        self._pending_progress: RequestProgress | None = None
        self._on_done: Callable[[SummaryReport], None] | None = None
        self._on_dropped: Callable[[], None] | None = None
        self._progress_cb: Callable[[int, int], None] | None = None
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self._closed: bool = False
        self._active_cancel: threading.Event | None = None
        self._active_progress: RequestProgress | None = None
        self._ready.connect(self._on_ready)
        self._progress.connect(self._on_progress)
        self._dropped.connect(self._on_dropped_signal)

    @property
    def pending(self) -> bool:
        """결과 적용을 기다리는 재평가 요청이 있으면 True"""
        with self._lock:
            return self._on_done is not None

    def submit(
        self,
        job: Callable[[], SummaryReport],
        on_done: Callable[[SummaryReport], None],
        cancel_event: threading.Event | None = None,
    ) -> bool:
        """진행 표시 없이 작업을 예약하고, 완료 시 최신 요청이면 on_done에 결과를 전달"""
        return self._submit(lambda _progress: job, on_done, cancel_event, None, None, None)

    def submit_with_progress(
        self,
        build_job: JobBuilder,
        on_done: Callable[[SummaryReport], None],
        cancel_event: threading.Event | None = None,
        on_progress: Callable[[int, int], None] | None = None,
        on_dropped: Callable[[], None] | None = None,
        on_start: Callable[[], None] | None = None,
    ) -> bool:
        """진행 보고기로 작업을 만드는 제출. build_job은 GUI 스레드에서 진행 보고기를 받아 작업을 만듦

        - 실행할 것이 없으면(None) 대기 표시 없이 False를 돌려줘 호출자가 바로 완료 처리를 하게 함
        - on_progress는 이 요청이 최신일 때만 (완료 수, 전체 수)로 호출되고, 대체되거나 취소된 요청의 진행은 버림
        - on_dropped는 결과를 적용하지 않고 끝난 마지막 요청(취소, 실패)에만 불려 진행 표시를 되돌릴 때 씀
        - on_start는 작업과 진행 표시가 확정된 뒤 워커 시작 직전에 불려, 닫힌 창의 위젯을 건드리지 않게 함
        """
        return self._submit(build_job, on_done, cancel_event, on_progress, on_dropped, on_start)

    def _submit(
        self,
        build_job: JobBuilder,
        on_done: Callable[[SummaryReport], None],
        cancel_event: threading.Event | None,
        on_progress: Callable[[int, int], None] | None,
        on_dropped: Callable[[], None] | None,
        on_start: Callable[[], None] | None,
    ) -> bool:
        """작업을 백그라운드에서 예약하고, 완료 시 최신 요청이면 on_done에 결과를 전달

        - 진행 중인 작업이 있으면 그 작업의 cancel_event를 설정해 곧바로 다음 작업으로 넘어감
        - 닫혔거나 만들 작업이 없으면 on_start를 부르지 않고 False를 돌려줘, 파괴된 위젯을 건드리지 않게 함
        """
        with self._lock:
            if self._closed:
                return False
            self._latest += 1
            seq = self._latest
            progress = (
                RequestProgress(seq, self._progress.emit, self._is_live)
                if on_progress is not None
                else None
            )
            job = build_job(progress) if progress is not None else build_job(_no_progress)
            if job is None:
                # - 캐시가 사라져 작업을 만들지 못해도 앞선 요청을 정리해야 진행 표시와 대기 상태가 남지 않음
                started = False
                stale_progress, self._pending_progress = self._pending_progress, None
                active_progress, self._active_progress = self._active_progress, None
                active_cancel, self._active_cancel = self._active_cancel, None
                prev_dropped, self._on_dropped = self._on_dropped, None
                self._pending = None
                self._on_done = None
                self._progress_cb = None
                worker = None
            else:
                started = True
                prev_dropped = None
                # - 아직 실행 전이던 앞선 요청의 진행 보고기는 결과를 쓰지 않으므로 닫음
                stale_progress, self._pending_progress = self._pending_progress, progress
                self._pending = (seq, job)
                self._on_done = on_done
                self._on_dropped = on_dropped
                self._progress_cb = on_progress
                if self._worker is None:
                    active_cancel = None
                    active_progress = None
                    self._active_cancel = cancel_event
                    self._active_progress = None
                    worker = threading.Thread(target=self._drain, daemon=True)
                    self._worker = worker
                else:
                    # - 대체된 작업은 결과를 쓰지 않으므로 오래 걸리는 평가를 계속 두지 않음
                    active_cancel, self._active_cancel = self._active_cancel, cancel_event
                    active_progress, self._active_progress = self._active_progress, None
                    worker = None
        if stale_progress is not None:
            stale_progress.close()
        if active_progress is not None:
            active_progress.close()
        if active_cancel is not None:
            active_cancel.set()
        if prev_dropped is not None:
            prev_dropped()
        if not started:
            return False
        try:
            if on_start is not None:
                on_start()
            if worker is not None:
                worker.start()
        except BaseException:
            self._discard_failed_submit(worker)
            raise
        return True

    def _discard_failed_submit(self, worker: threading.Thread | None) -> None:
        """진행 표시 시작이나 워커 시작이 실패하면 예약 상태를 비우고 미시작 워커를 내려놓음

        - 시작하지 않은 스레드가 남으면 이후 submit이 새 워커를 만들지 않아 결과가 오지 않고, shutdown은 시작 전 스레드를 join하다 실패함
        - 예약이 남으면 다음 작업이 돌기 전까지 pending이 참으로 남음
        """
        with self._lock:
            if worker is not None and self._worker is worker:
                self._worker = None
            self._pending = None
            self._pending_progress = None
            self._active_cancel = None
            self._active_progress = None
            self._on_done = None
            self._on_dropped = None
            self._progress_cb = None

    def shutdown(self) -> None:
        """창 종료 때 진행 중 작업을 취소하고 끝난 뒤 결과는 버림

        - 작업이 분석 DB 연결을 쥐고 있으므로, 반환 뒤에야 창이 닫은 저장소를 다시 여는 일이 없음
        - 취소 이벤트를 설정해 대량 평가가 끝날 때까지 창 닫기가 기다리지 않게 함
        """
        with self._lock:
            self._closed = True
            self._pending = None
            self._pending_progress = None
            self._on_done = None
            self._progress_cb = None
            cancel_event = self._active_cancel
            self._active_cancel = None
            active_progress, self._active_progress = self._active_progress, None
            worker = self._worker
        if active_progress is not None:
            active_progress.close()
        if cancel_event is not None:
            cancel_event.set()
        if worker is not None:
            worker.join()

    def _is_live(self, seq: int) -> bool:
        """해당 세대가 아직 최신 요청인지 확인(작업 스레드에서 호출)"""
        with self._lock:
            return not self._closed and seq == self._latest

    def _drain(self) -> None:
        """예약된 작업을 하나씩 이어서 실행하고, 남은 요청이 없어지면 워커를 끝냄

        - 대기 슬롯을 비우는 것과 워커를 내려놓는 것을 같은 잠금 안에서 처리해, submit이 워커를 두 개 만들지 않음
        """
        while True:
            with self._lock:
                if self._pending is None:
                    self._worker = None
                    self._active_cancel = None
                    self._active_progress = None
                    return
                seq, job = self._pending
                self._pending = None
                active_progress, self._pending_progress = self._pending_progress, None
                self._active_progress = active_progress
            try:
                report = job()
            except InterruptedError:
                # - 취소는 실패가 아니므로 기록하지 않고 다음 요청으로 넘어감
                _close_progress(active_progress)
                with self._lock:
                    is_last = seq == self._latest
                    if is_last:
                        self._on_done = None
                        self._progress_cb = None
                if is_last:
                    self._dropped.emit(seq)
                continue
            except Exception:
                _logger.exception("캐시 재평가 작업 실패")
                _close_progress(active_progress)
                with self._lock:
                    # - 실패한 요청이 마지막이면 대기 표시를 남기지 않음
                    is_last = seq == self._latest
                    if is_last:
                        self._on_done = None
                        self._progress_cb = None
                if is_last:
                    self._dropped.emit(seq)
                continue
            _close_progress(active_progress)
            self._ready.emit(seq, report)

    def _on_progress(self, seq: int, done: int, total: int) -> None:
        """최신 요청의 진행만 GUI 스레드에서 콜백으로 전달"""
        with self._lock:
            if self._closed or seq != self._latest:
                return
            callback = self._progress_cb
        if callback is not None:
            callback(done, total)

    def _on_dropped_signal(self, seq: int) -> None:
        """결과를 적용하지 않고 끝난 마지막 요청의 정리 콜백을 GUI 스레드에서 호출"""
        with self._lock:
            if self._closed or seq != self._latest:
                return
            callback = self._on_dropped
        if callback is not None:
            callback()

    def _on_ready(self, seq: int, report: object) -> None:
        with self._lock:
            if self._closed or seq != self._latest or not isinstance(report, SummaryReport):
                return
            callback, self._on_done = self._on_done, None
            self._on_dropped = None
        if callback is not None:
            callback(report)

"""캐시 재평가를 백그라운드 스레드에서 실행하고 최신 요청의 결과만 GUI 스레드에서 적용하는 모듈"""

import logging
import threading
from collections.abc import Callable

from PyQt6.QtCore import QObject, pyqtSignal

from src.core.models import SummaryReport

_logger = logging.getLogger(__name__)


class ReportEvaluator(QObject):
    """재평가 작업을 스레드에서 돌리고, 더 늦게 요청된 작업이 끝나면 앞선 결과는 버림

    - 제출마다 스레드를 만들면 슬라이더를 빠르게 움직일 때 수십 개가 DB 잠금과 GIL을 두고 경합함
    - 워커는 하나만 두고 진행 중에 들어온 요청은 최신 하나로 덮어써 다음 차례에 이어서 실행함
    - 워커 스레드는 Qt 객체에 접근하지 않고 결과를 시그널로만 넘김
    """

    _ready = pyqtSignal(int, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._latest: int = 0
        self._pending: tuple[int, Callable[[], SummaryReport]] | None = None
        self._on_done: Callable[[SummaryReport], None] | None = None
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self._closed: bool = False
        self._ready.connect(self._on_ready)

    @property
    def pending(self) -> bool:
        """결과 적용을 기다리는 재평가 요청이 있으면 True"""
        with self._lock:
            return self._on_done is not None

    def submit(
        self,
        job: Callable[[], SummaryReport],
        on_done: Callable[[SummaryReport], None],
    ) -> None:
        """작업을 백그라운드에서 예약하고, 완료 시 최신 요청이면 on_done에 결과를 전달"""
        with self._lock:
            if self._closed:
                return
            self._latest += 1
            self._pending = (self._latest, job)
            self._on_done = on_done
            if self._worker is not None:
                return
            worker = threading.Thread(target=self._drain, daemon=True)
            self._worker = worker
        worker.start()

    def shutdown(self) -> None:
        """창 종료 때 진행 중 작업을 기다리고 결과는 버림

        - 작업이 분석 DB 연결을 쥐고 있으므로, 반환 뒤에야 창이 닫은 저장소를 다시 여는 일이 없음
        - 작업 시간만큼 창 닫기가 기다림
        """
        with self._lock:
            self._closed = True
            self._pending = None
            self._on_done = None
            worker = self._worker
        if worker is not None:
            worker.join()

    def _drain(self) -> None:
        """예약된 작업을 하나씩 이어서 실행하고, 남은 요청이 없어지면 워커를 끝냄

        - 대기 슬롯을 비우는 것과 워커를 내려놓는 것을 같은 잠금 안에서 처리해, submit이 워커를 두 개 만들지 않음
        """
        while True:
            with self._lock:
                if self._pending is None:
                    self._worker = None
                    return
                seq, job = self._pending
                self._pending = None
            try:
                report = job()
            except Exception:
                _logger.exception("캐시 재평가 작업 실패")
                with self._lock:
                    # - 실패한 요청이 마지막이면 대기 표시를 남기지 않음
                    if seq == self._latest:
                        self._on_done = None
                continue
            self._ready.emit(seq, report)

    def _on_ready(self, seq: int, report: object) -> None:
        with self._lock:
            if self._closed or seq != self._latest or not isinstance(report, SummaryReport):
                return
            callback, self._on_done = self._on_done, None
        if callback is not None:
            callback(report)

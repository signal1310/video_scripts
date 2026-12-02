"""시작 시 이전 분석 결과를 백그라운드 스레드에서 읽어 첫 화면 표시를 막지 않는 모듈

- 워커 스레드는 Qt 객체에 접근하지 않고, 진행 수와 결과를 시그널로만 넘김
- 취소 요청은 이벤트로 받아 묶음 경계에서 멈추고 결과 없음으로 전달
"""

import logging
import threading
import time
from collections.abc import Collection

from PyQt6.QtCore import QObject, pyqtSignal

from src.service.analysis_probe import StoredRows, load_stored_rows
from src.service.analysis_store import open_default_store

_logger = logging.getLogger(__name__)


class RestoreModeResolver(QObject):
    """작업 폴더 파일 목록과 분석 DB를 워커 스레드에서 읽어 표시용 결과를 GUI 스레드로 전달

    - resolved는 복원할 행이 없거나 취소되었으면 None
    - progress는 (확인한 파일 수, 전체 파일 수). 총계는 목록을 나열한 뒤 확정되므로 진행률을 확정값으로 계산할 수 있음
    """

    resolved = pyqtSignal(object)
    progress = pyqtSignal(int, int)
    # - 워커 스레드가 세대 번호를 실어 보내고 GUI 스레드 슬롯이 현재 세대만 공개 시그널로 넘김
    _raw_resolved = pyqtSignal(int, object)
    _raw_progress = pyqtSignal(int, int, int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._cancel: threading.Event = threading.Event()
        self._generation: int = 0
        self._raw_resolved.connect(self._forward_resolved)
        self._raw_progress.connect(self._forward_progress)

    def start(
        self,
        root_dir: str,
        *,
        recursive: bool,
        excluded_dirnames: Collection[str] = (),
    ) -> None:
        """호출 시점의 설정 값으로 판정을 백그라운드에서 시작

        - 앞선 판정이 남아 있으면 먼저 취소하고, 세대를 올려 늦게 도착한 이전 스캔의 진행/결과를 버림
        """
        self._cancel.set()
        self._generation += 1
        cancel = threading.Event()
        self._cancel = cancel
        threading.Thread(
            target=self._run,
            args=(root_dir, recursive, tuple(excluded_dirnames), cancel, self._generation),
            name="restore-resolver",
            daemon=True,
        ).start()

    def cancel(self) -> None:
        """진행 중인 판정을 취소(다음 묶음 경계에서 멈춤)

        세대는 올리지 않아 취소로 끝난 판정의 결과 없음 알림은 그대로 전달
        """
        self._cancel.set()

    def invalidate(self) -> None:
        """폴더 전환처럼 앞선 판정의 결과가 더 이상 필요 없을 때 그 판정을 버림

        - 세대를 올려 이미 떠난 워커의 늦은 진행/결과가 공개 시그널로 새지 않게 함
        - 수동 취소와 달리 결과 없음 알림도 전달하지 않음
        """
        self._cancel.set()
        self._generation += 1

    def _forward_progress(self, generation: int, done: int, total: int) -> None:
        """현재 세대의 진행만 공개 시그널로 전달"""
        if generation != self._generation or self._cancel.is_set():
            return
        self.progress.emit(done, total)

    def _forward_resolved(self, generation: int, result: object) -> None:
        """현재 세대의 결과만 공개 시그널로 전달"""
        if generation != self._generation:
            return
        self.resolved.emit(result)

    def _run(
        self,
        root_dir: str,
        recursive: bool,
        excluded_dirnames: tuple[str, ...],
        cancel: threading.Event,
        generation: int,
    ) -> None:
        started = time.monotonic()
        _logger.info("이전 분석 결과 판정 시작")
        result: StoredRows | None
        try:
            store = open_default_store()
            try:
                result = load_stored_rows(
                    store,
                    root_dir,
                    recursive=recursive,
                    excluded_dirnames=excluded_dirnames,
                    on_progress=lambda done, total: self._raw_progress.emit(
                        generation, done, total
                    ),
                    is_cancelled=cancel.is_set,
                )
            finally:
                store.close()
        except Exception:
            _logger.exception("이전 분석 결과 복원 판정에 실패했습니다")
            result = None
        if cancel.is_set():
            _logger.info("이전 분석 결과 복원 판정을 취소했습니다")
            result = None
        else:
            _logger.info("이전 분석 결과 복원 판정 완료(소요 %.1f초)", time.monotonic() - started)
        self._raw_resolved.emit(generation, result if result is not None and result.rows else None)

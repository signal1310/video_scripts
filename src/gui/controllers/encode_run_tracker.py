"""인코딩 실행 이벤트를 배치 상태 저장소, 진행 창의 행, 이력 결과로 옮기는 모듈

- 실행 컨트롤러의 상태, 배치 종료, 일시중지, 교체 대기 재시도 신호를 받아 저장소와 화면을 갱신
- 창과 저장소는 소유하지 않고 호출자가 넘긴 접근자로만 다룸(수명과 종료 순서는 조정자의 소유)
- 배치 종료 훅은 상태 정리가 끝난 뒤 한 번 부르도록 여기서 보관
"""

import logging
import os
from collections.abc import Callable
from typing import Protocol

from src.core.diagnostics.events import ACTION_FINISH, CATEGORY_ENCODE, describe_task
from src.core.encode.encode_batch_book import EncodeBatchBook, status_label
from src.core.encode.encode_progress import LONG_RUN_NOTICE_SEC
from src.core.encode.encode_state import EncodeState
from src.gui.controllers.encode_completion import CompletionFlow
from src.gui.controllers.encode_result_feed import SHOWN_STATES, ResultFeed
from src.gui.controllers.encode_worker import BatchFinished
from src.gui.diagnostics_qt import note_event
from src.gui.encode.encode_progress_card import LONG_PAUSE_CAUSE
from src.service.encode.encode_events import EVENT_LONG_PAUSE, EVENT_STATE, EncodeEvent
from src.service.encode.encode_history import EncodeHistory
from src.service.encode.encode_job import EncodeSettings

logger = logging.getLogger(__name__)

LONG_PAUSE_MINUTES: int = int(LONG_RUN_NOTICE_SEC // 60)
# - 사용자 동작 기록에 남길 배치 작업 이름. 시작과 종료가 같은 이름을 씀
ENCODE_LABEL: str = "인코딩 배치"
LONG_PAUSE_LOG_TEMPLATE: str = (
    "인코딩 장시간 일시중지: {name}, {minutes}분을 넘게 멈춰 있습니다. " + LONG_PAUSE_CAUSE + " 오래 멈출 때는 현재 영상 후 중지를 권장합니다."
)
RETRY_ERROR_TEXT: str = "교체 대기를 다시 시도하는 중 오류가 나 중단했습니다. 결과 목록에서 상태를 확인해 주세요. 오류: {error}"


class ProgressWindowAccess(Protocol):
    """추적기가 진행 창에 요청하는 조작"""

    def set_start_available(self, available: bool) -> None:
        """새 인코딩 대상이 있는지 시작 버튼에 반영"""
        ...

    def set_close_pending(self, pending: bool) -> None:
        """배치가 끝난 뒤 창을 닫을 예정인지 배너에 반영"""
        ...

    def refresh_rows(self) -> None:
        """이력에서 다시 읽은 항목 상태로 행을 다시 그림"""
        ...


class EncodeRunTracker:
    """인코딩 실행 이벤트를 배치 상태 저장소, 진행 창의 행, 결과 목록으로 옮기는 협력 객체

    - 창, 저장소, 실행 컨트롤러를 소유하지 않고 접근자로만 다룸
    - 종료 예약은 조정자가 들고 있고, 배치 종료 때 소비 여부만 확인함
    """

    def __init__(
        self,
        book: EncodeBatchBook,
        history: EncodeHistory,
        results: ResultFeed,
        completion: CompletionFlow,
        request_manual_reload: Callable[[], None],
        progress_window: Callable[[], ProgressWindowAccess],
        existing_progress_window: Callable[[], ProgressWindowAccess | None],
        has_new_targets: Callable[[], bool],
        get_batch_id: Callable[[], int | None],
        get_batch_settings: Callable[[], EncodeSettings | None],
        notify_changed: Callable[[], None],
        notify_book_changed: Callable[[], None],
        notify_retry_error: Callable[[str], None],
        consume_close_pending: Callable[[], bool],
        on_ready_to_close: Callable[[], object],
        is_interrupted: Callable[[], bool],
    ) -> None:
        self._book: EncodeBatchBook = book
        self._history: EncodeHistory = history
        self._results: ResultFeed = results
        self._completion: CompletionFlow = completion
        self._request_manual_reload: Callable[[], None] = request_manual_reload
        self._progress_window: Callable[[], ProgressWindowAccess] = progress_window
        self._existing_progress_window: Callable[[], ProgressWindowAccess | None] = existing_progress_window
        self._has_new_targets: Callable[[], bool] = has_new_targets
        self._get_batch_id: Callable[[], int | None] = get_batch_id
        self._get_batch_settings: Callable[[], EncodeSettings | None] = get_batch_settings
        self._notify_changed: Callable[[], None] = notify_changed
        self._notify_book_changed: Callable[[], None] = notify_book_changed
        self._notify_retry_error: Callable[[str], None] = notify_retry_error
        self._consume_close_pending: Callable[[], bool] = consume_close_pending
        self._on_ready_to_close: Callable[[], object] = on_ready_to_close
        self._is_interrupted: Callable[[], bool] = is_interrupted
        self._batch_finished_cb: Callable[[object], None] | None = None

    def attach_batch_finished(self, on_batch_finished: Callable[[object], None]) -> None:
        """배치가 끝나 상태 정리가 끝난 뒤 부를 함수를 등록"""
        self._batch_finished_cb = on_batch_finished

    def on_event(self, event: object) -> None:
        """실행 컨트롤러의 이벤트를 항목 상태, 결과 목록, 장시간 일시중지 기록으로 옮김"""
        if not isinstance(event, EncodeEvent):
            return
        if event.kind == EVENT_STATE and event.state is not None:
            self._book.apply(event.source_path, event.state, event.reason)
            reason_part = f", 사유: {event.reason}" if event.reason else ""
            logger.info(
                "인코딩 상태: %s, %s%s",
                os.path.basename(event.source_path),
                status_label(event.state, self._book.paused),
                reason_part,
            )
            if event.state in SHOWN_STATES:
                self._results.record(event.batch_id, event.source_path)
            if event.state is EncodeState.DONE:
                # - 실행기가 지운 인코딩 지정이 메모리에 남아 다음 저장 때 되살아나지 않도록 DB에서 다시 읽음
                # - 읽기는 워커 스레드가 맡고, 읽은 결과를 적용하거나 읽기에 실패한 뒤에 화면 갱신을 알려 화면 스레드를 막지 않음
                self._request_manual_reload()
            self._notify_book_changed()
        elif event.kind == EVENT_LONG_PAUSE:
            logger.info(
                LONG_PAUSE_LOG_TEMPLATE.format(name=os.path.basename(event.source_path), minutes=LONG_PAUSE_MINUTES)
            )

    def on_batch_finished(self, finished: object) -> None:
        """배치가 끝나면 일시중지를 풀고, 종료 예약, 외부 변경 점검 재개, 완료 후 동작을 이어 감"""
        self._book.set_paused(False)
        logger.info("인코딩 배치 종료: %d/%d개 처리", self._book.processed(), self._book.total())
        note_event(CATEGORY_ENCODE, describe_task(ENCODE_LABEL, ACTION_FINISH))
        self._notify_changed()
        self._notify_book_changed()
        window = self._existing_progress_window()
        if window is not None:
            window.set_start_available(self._has_new_targets())
        if self._consume_close_pending():
            if window is not None:
                window.set_close_pending(False)
            self._on_ready_to_close()
            return
        # - 인코딩 중 막아 둔 외부 변경 점검을 배치가 끝난 뒤 한 번 다시 실행
        if self._batch_finished_cb is not None:
            self._batch_finished_cb(finished)
        batch_settings = self._get_batch_settings()
        if (
            isinstance(finished, BatchFinished)
            and not finished.error
            and not self._is_interrupted()
            and batch_settings is not None
        ):
            self._completion.start(batch_settings.after_complete)

    def refresh_batch_rows(self, batch_id: int) -> None:
        """기록 DB를 다시 읽어 상태 저장소, 결과 목록, 진행 창의 행을 맞춤. 이벤트 없이 바뀐 교체 대기 결과에 씀"""
        for row in self._history.list_items(batch_id):
            self._book.apply(row.source_path, row.state, row.reason)
            if row.state in SHOWN_STATES:
                self._results.record(batch_id, row.source_path)
        self._progress_window().refresh_rows()
        self._notify_book_changed()

    def on_replace_retry_finished(self, error: str) -> None:
        """교체 대기 재시도가 끝나면 행을 다시 읽고, 실패 사유가 있으면 안내"""
        batch_id = self._get_batch_id()
        if batch_id is not None:
            self.refresh_batch_rows(batch_id)
        if error:
            self._notify_retry_error(RETRY_ERROR_TEXT.format(error=error))

    def on_pause_changed(self, paused: bool) -> None:
        """전체 일시중지 전환을 항목 표시에 반영"""
        self._book.set_paused(paused)
        self._notify_book_changed()

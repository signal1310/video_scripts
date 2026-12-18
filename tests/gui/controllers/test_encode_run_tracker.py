"""인코딩 실행 추적기 검증: 배치 종료 알림과 완료 동작, 이력 재읽기, 일시중지 전환, 상태 이벤트와 재시도 안내

- 진행 창, 결과 목록, 완료 흐름은 호출을 기록하는 대역으로 바꿔 실제 창과 FFmpeg에 닿지 않음
- 이력은 넘긴 배치 번호만 기록하는 대역을 씀
"""

import unittest
from typing import cast
from unittest import mock

from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.encode.encode_state import EncodeState
from src.gui.controllers.encode_run_tracker import RETRY_ERROR_TEXT, EncodeRunTracker
from src.gui.controllers.encode_worker import BatchFinished
from src.service.encode.encode_events import EVENT_LONG_PAUSE, EVENT_PROGRESS, EVENT_STATE, EncodeEvent
from src.service.encode.encode_history import ItemRow
from src.service.encode.encode_job import EncodeSettings

_PATH: str = "C:/work/a.mp4"
_BATCH_ID: int = 7


class _RecordingWindow:
    """진행 창 대역. 추적기가 요청한 조작만 기록"""

    def __init__(self) -> None:
        self.start_available: list[bool] = []
        self.close_pending: list[bool] = []
        self.refreshes: int = 0

    def set_start_available(self, available: bool) -> None:
        self.start_available.append(available)

    def set_close_pending(self, pending: bool) -> None:
        self.close_pending.append(pending)

    def refresh_rows(self) -> None:
        self.refreshes += 1


def _row(state: EncodeState) -> ItemRow:
    """이력 재읽기 대역이 돌려줄 항목 한 행"""
    return ItemRow(
        batch_id=_BATCH_ID,
        source_path=_PATH,
        source_size=2000,
        source_mtime_ns=1,
        plan_json="{}",
        state=state,
        reason="",
        part_path=None,
        output_path=None,
        archive_path=None,
        started_at=None,
        ended_at=None,
        output_size=None,
        decode_retry=False,
        stderr_tail="",
    )


class EncodeRunTrackerTests(unittest.TestCase):
    """실행 이벤트가 상태 저장소, 결과 목록, 진행 창으로 한 번씩 전달되는지 검증"""

    def setUp(self) -> None:
        self.book = EncodeBatchBook()
        self.history = mock.Mock()
        self.history.list_items.return_value = []
        self.results = mock.Mock()
        self.completion = mock.Mock()
        self.window = _RecordingWindow()
        self.reloads: int = 0
        self.changed: int = 0
        self.book_changes: int = 0
        self.notices: list[str] = []
        self.close_pending: bool = False
        self.ready_to_close: int = 0
        self.batch_id: int | None = _BATCH_ID
        self.batch_settings: EncodeSettings | None = None
        self.interrupted: bool = False
        self.finished_calls: list[object] = []
        self.new_targets: bool = True
        self.tracker = EncodeRunTracker(
            book=self.book,
            history=self.history,
            results=self.results,
            completion=self.completion,
            request_manual_reload=self._request_reload,
            progress_window=self._window,
            existing_progress_window=self._window,
            has_new_targets=lambda: self.new_targets,
            get_batch_id=lambda: self.batch_id,
            get_batch_settings=lambda: self.batch_settings,
            notify_changed=self._notify_changed,
            notify_book_changed=self._notify_book_changed,
            notify_retry_error=self.notices.append,
            consume_close_pending=self._consume_close_pending,
            on_ready_to_close=self._ready,
            is_interrupted=lambda: self.interrupted,
        )

    def _window(self) -> _RecordingWindow:
        return self.window

    def _request_reload(self) -> None:
        self.reloads += 1

    def _notify_changed(self) -> None:
        self.changed += 1

    def _notify_book_changed(self) -> None:
        self.book_changes += 1

    def _consume_close_pending(self) -> bool:
        pending = self.close_pending
        self.close_pending = False
        return pending

    def _ready(self) -> object:
        self.ready_to_close += 1
        return None

    def test_batch_finished_notifies_the_registered_hook_once(self) -> None:
        """배치 종료 이벤트가 등록한 배치 완료 훅을 한 번 부르는지 검증"""
        self.tracker.attach_batch_finished(self.finished_calls.append)
        self.tracker.on_batch_finished(None)
        self.assertEqual(self.finished_calls, [None])

    def test_batch_finished_clears_the_pause_and_reports_the_state_change(self) -> None:
        """배치가 끝나면 일시중지를 풀고 상태 변경을 한 번 알리며 새 대상 여부를 창에 넘기는지 검증"""
        self.book.start([_PATH])
        self.book.set_paused(True)
        self.tracker.on_batch_finished(None)
        self.assertFalse(self.book.paused)
        self.assertEqual((self.changed, self.book_changes), (1, 1))
        self.assertEqual(self.window.start_available, [True])

    def test_close_pending_finishes_without_the_hook_or_completion(self) -> None:
        """종료를 예약한 배치가 끝나면 창의 예약 표시를 지우고 닫기를 요청하며 나머지 동작은 건너뛰는지 검증"""
        self.close_pending = True
        self.batch_settings = cast("EncodeSettings", mock.Mock(after_complete="sleep"))
        self.tracker.attach_batch_finished(self.finished_calls.append)
        self.tracker.on_batch_finished(BatchFinished(batch_id=_BATCH_ID, error=""))
        self.assertEqual(self.ready_to_close, 1)
        self.assertEqual(self.window.close_pending, [False])
        self.assertEqual(self.finished_calls, [])
        self.completion.start.assert_not_called()

    def test_completion_flow_runs_only_for_a_clean_finished_batch(self) -> None:
        """오류나 즉시 중지가 없고 배치 설정이 있으면 완료 후 동작을 넘기고, 예외 경우에는 실행하지 않는지 검증"""
        self.batch_settings = cast("EncodeSettings", mock.Mock(after_complete="sleep"))
        self.tracker.on_batch_finished(BatchFinished(batch_id=_BATCH_ID, error=""))
        self.completion.start.assert_called_once_with("sleep")
        self.completion.start.reset_mock()
        self.tracker.on_batch_finished(BatchFinished(batch_id=_BATCH_ID, error="boom"))
        self.tracker.on_batch_finished(None)
        self.interrupted = True
        self.tracker.on_batch_finished(BatchFinished(batch_id=_BATCH_ID, error=""))
        self.completion.start.assert_not_called()

    def test_row_refresh_updates_the_book_and_the_result_list_for_the_batch(self) -> None:
        """이력 재읽기가 넘긴 배치 번호의 행으로 상태 저장소, 결과 목록, 진행 창을 맞추는지 검증"""
        self.book.start([_PATH])
        self.history.list_items.return_value = [_row(EncodeState.DONE)]
        self.tracker.refresh_batch_rows(_BATCH_ID)
        self.history.list_items.assert_called_once_with(_BATCH_ID)
        self.assertEqual(self.book.state_of(_PATH), EncodeState.DONE)
        self.results.record.assert_called_once_with(_BATCH_ID, _PATH)
        self.assertEqual((self.window.refreshes, self.book_changes), (1, 1))

    def test_pause_change_reaches_the_book_once(self) -> None:
        """일시중지 전환 한 번이 상태 저장소에 한 번 반영되고 상태 변경 안내도 한 번인지 검증"""
        self.book.start([_PATH])
        self.tracker.on_pause_changed(True)
        self.assertTrue(self.book.paused)
        self.assertEqual(self.book_changes, 1)
        self.tracker.on_pause_changed(False)
        self.assertFalse(self.book.paused)
        self.assertEqual(self.book_changes, 2)

    def test_state_event_updates_the_book_the_results_and_the_manual_reload(self) -> None:
        """완료 상태 이벤트가 항목 상태, 결과 목록, 인코딩 지정 재읽기를 차례로 요청하는지 검증"""
        self.book.start([_PATH])
        self.tracker.on_event(EncodeEvent(EVENT_STATE, _BATCH_ID, _PATH, state=EncodeState.DONE))
        self.assertEqual(self.book.state_of(_PATH), EncodeState.DONE)
        self.results.record.assert_called_once_with(_BATCH_ID, _PATH)
        self.assertEqual((self.reloads, self.book_changes), (1, 1))

    def test_progress_event_changes_nothing_and_foreign_objects_are_ignored(self) -> None:
        """진행 이벤트와 이벤트가 아닌 값은 상태 저장소와 결과 목록을 건드리지 않는지 검증"""
        self.book.start([_PATH])
        self.tracker.on_event(EncodeEvent(EVENT_PROGRESS, _BATCH_ID, _PATH))
        self.tracker.on_event("상태 이벤트 아님")
        self.assertEqual(self.book.state_of(_PATH), EncodeState.PENDING)
        self.results.record.assert_not_called()
        self.assertEqual((self.reloads, self.book_changes), (0, 0))

    def test_long_pause_event_is_logged_once_with_the_file_name(self) -> None:
        """장시간 일시중지 이벤트는 파일 이름과 안내를 담은 INFO 로그 한 줄을 남기는지 검증"""
        with self.assertLogs("src.gui.controllers.encode_run_tracker", level="INFO") as logs:
            self.tracker.on_event(EncodeEvent(EVENT_LONG_PAUSE, _BATCH_ID, _PATH))
        self.assertEqual(len(logs.output), 1)
        self.assertIn("인코딩 장시간 일시중지: a.mp4", logs.output[0])

    def test_replace_retry_finished_refreshes_only_a_started_batch(self) -> None:
        """배치를 시작하지 않았으면 재읽기 없이 끝나고, 시작했으면 현재 배치 행을 다시 읽는지 검증"""
        self.batch_id = None
        self.tracker.on_replace_retry_finished("")
        self.history.list_items.assert_not_called()
        self.batch_id = _BATCH_ID
        self.book.start([_PATH])
        self.history.list_items.return_value = [_row(EncodeState.REPLACE_PENDING)]
        self.tracker.on_replace_retry_finished("")
        self.history.list_items.assert_called_once_with(_BATCH_ID)
        self.assertEqual(self.book.state_of(_PATH), EncodeState.REPLACE_PENDING)
        self.assertEqual(self.notices, [])

    def test_replace_retry_failure_shows_the_reason(self) -> None:
        """교체 대기 재시도가 오류로 끝나면 그 사유를 담은 안내를 한 번 요청하는지 검증"""
        self.tracker.on_replace_retry_finished("공유 위반")
        self.assertEqual(self.notices, [RETRY_ERROR_TEXT.format(error="공유 위반")])
        self.assertIn("공유 위반", self.notices[0])

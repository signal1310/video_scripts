"""인코딩 실행 추적기 검증: 배치 종료 알림과 완료 동작, 이력 재읽기, 일시중지 전환, 상태 이벤트와 재시도 안내

- 진행 창, 결과 목록, 완료 흐름은 호출을 기록하는 대역으로 바꿔 실제 창과 FFmpeg에 닿지 않음
- 이력은 넘긴 배치 번호만 기록하는 대역을 씀
"""

import unittest
from typing import cast
from unittest import mock

from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.encode.encode_state import EncodeState
from src.gui.controllers.encode_controller import ResultAction, ResultActionCompletion
from src.gui.controllers.encode_run_tracker import (
    LONG_PAUSE_MINUTES,
    REPLACE_RETRY_FAILED_POINTER_TEXT,
    REPLACE_RETRY_FAILED_TEXT,
    RESULT_ACTION_BLOCKED_TEXT,
    RESULT_ACTION_ERROR_TEXT,
    RESULT_ACTION_STATE_TEXT,
    EncodeRunTracker,
)
from src.gui.controllers.encode_worker import BatchFinished
from src.service.encode import encode_reasons as reasons
from src.service.encode.encode_events import EVENT_LONG_PAUSE, EVENT_PROGRESS, EVENT_STATE, EncodeEvent
from src.service.encode.encode_history import ItemRow
from src.service.encode.encode_job import EncodeSettings

_PATH: str = "C:/work/a.mp4"
_OTHER: str = "C:/work/b.mp4"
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


def _row(state: EncodeState, source_path: str = _PATH, reason: str = "") -> ItemRow:
    """이력 재읽기 대역이 돌려줄 항목 한 행"""
    return ItemRow(
        batch_id=_BATCH_ID,
        source_path=source_path,
        source_size=2000,
        source_mtime_ns=1,
        plan_json="{}",
        state=state,
        reason=reason,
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

    def test_batch_finish_reloads_rows_and_shows_the_retry_failure_notice(self) -> None:
        """배치가 정상 종료되면 기록에서 행을 다시 읽어 사유를 맞추고, 자동 재시도 실패를 안내"""
        self.book.start([_PATH])
        reason = reasons.replace_pending(OSError("공유 위반"))
        self.book.apply(_PATH, EncodeState.REPLACE_PENDING, reason)
        self.history.list_items.return_value = [
            _row(EncodeState.REPLACE_PENDING, _PATH, reason=reason)
        ]
        self.tracker.on_batch_finished(BatchFinished(batch_id=_BATCH_ID, error=""))
        self.assertEqual(self.book.state_of(_PATH), EncodeState.REPLACE_PENDING)
        self.assertEqual(self.book.reason_of(_PATH), reason)
        self.results.record.assert_called_once_with(_BATCH_ID, _PATH)
        self.assertEqual(self.window.refreshes, 1)
        self.assertEqual(
            self.notices,
            [REPLACE_RETRY_FAILED_TEXT.format(count=1, reason=reason)],
        )
        self.assertIn("공유 위반", self.notices[0])
        self.assertIn("1개", self.notices[0])

    def test_batch_finish_ignores_clean_success_surge_rows_and_interrupted_batches(self) -> None:
        """완료, 급증 보류, 중지된 배치는 행을 다시 읽되 자동 재시도 실패 안내를 띄우지 않음"""
        failure_reason = reasons.replace_pending(OSError("공유 위반"))
        surge_reason = reasons.transform_surge_reason(2000, 1000)
        cases = (
            (BatchFinished(batch_id=_BATCH_ID, error=""), _row(EncodeState.DONE), False, []),
            (
                BatchFinished(batch_id=_BATCH_ID, error=""),
                _row(EncodeState.REPLACE_PENDING, _PATH, reason=surge_reason),
                False,
                [],
            ),
            (
                BatchFinished(batch_id=_BATCH_ID, error=""),
                _row(EncodeState.REPLACE_PENDING, _PATH, reason=failure_reason),
                True,
                [],
            ),
            (
                BatchFinished(batch_id=_BATCH_ID, error="boom"),
                _row(EncodeState.REPLACE_PENDING, _PATH, reason=failure_reason),
                False,
                [],
            ),
        )
        for finished, row, interrupted, expected in cases:
            with self.subTest(state=row.state, reason=row.reason, interrupted=interrupted, finished=finished):
                self.book.start([_PATH])
                self.history.list_items.return_value = [row]
                self.notices = []
                self.interrupted = interrupted
                self.tracker.on_batch_finished(finished)
                self.assertEqual(self.book.reason_of(_PATH), row.reason)
                self.assertEqual(self.notices, expected)

    def test_batch_finish_points_to_the_result_tab_when_failure_reasons_differ(self) -> None:
        """배치 끝 자동 재시도 실패 사유가 여럿이면 남은 수와 결과 탭 안내를 보여 줌"""
        reasons_list = (
            reasons.replace_pending(OSError("공유 위반")),
            reasons.replace_pending(OSError("접근 거부")),
        )
        self.book.start([_PATH, _OTHER])
        self.history.list_items.return_value = [
            _row(EncodeState.REPLACE_PENDING, _PATH, reason=reasons_list[0]),
            _row(EncodeState.REPLACE_PENDING, _OTHER, reason=reasons_list[1]),
        ]
        self.tracker.on_batch_finished(BatchFinished(batch_id=_BATCH_ID, error=""))
        self.assertEqual(
            self.notices,
            [REPLACE_RETRY_FAILED_POINTER_TEXT.format(count=2)],
        )
        self.assertIn("결과 탭", self.notices[0])
        self.assertIn("2개", self.notices[0])

    def test_batch_finish_refreshes_existing_window_without_creating_a_missing_one(self) -> None:
        """배치 종료는 이미 있는 진행 창만 갱신하고, 만들지 않은 진행 창을 새로 만들지 않음"""
        self.history.list_items.return_value = [_row(EncodeState.DONE)]
        self.book.start([_PATH])
        self.tracker.on_batch_finished(BatchFinished(batch_id=_BATCH_ID, error=""))
        self.assertEqual(self.window.refreshes, 1)

        book = EncodeBatchBook()
        book.start([_PATH])
        history = mock.Mock()
        history.list_items.return_value = [_row(EncodeState.DONE)]
        results = mock.Mock()

        def fail_if_created() -> _RecordingWindow:
            self.fail("진행 창을 새로 만들면 안 됩니다")

        tracker = EncodeRunTracker(
            book=book,
            history=history,
            results=results,
            completion=mock.Mock(),
            request_manual_reload=lambda: None,
            progress_window=fail_if_created,
            existing_progress_window=lambda: None,
            has_new_targets=lambda: False,
            get_batch_id=lambda: _BATCH_ID,
            get_batch_settings=lambda: None,
            notify_changed=lambda: None,
            notify_book_changed=lambda: None,
            notify_retry_error=self.notices.append,
            consume_close_pending=lambda: False,
            on_ready_to_close=lambda: None,
            is_interrupted=lambda: False,
        )
        tracker.on_batch_finished(BatchFinished(batch_id=_BATCH_ID, error=""))
        self.assertEqual(book.state_of(_PATH), EncodeState.DONE)
        self.assertEqual(self.notices, [])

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
        self.assertIn(f"{LONG_PAUSE_MINUTES}분을 넘게 멈춰 있습니다.", logs.output[0])

    def test_result_action_updates_only_the_affected_row_and_keeps_other_pause_markers(self) -> None:
        """수동 동작 완료는 영향 행만 갱신해 다른 영상의 개별 일시중지 표시가 남는지 검증"""
        self.book.start([_PATH, _OTHER])
        self.book.set_item_paused(_OTHER, True)
        self.history.get_item.return_value = _row(EncodeState.DONE)
        completion = ResultActionCompletion(ResultAction.DESIGNATE, _BATCH_ID, _PATH, changed=True)
        self.tracker.on_result_action_finished(completion)
        self.history.get_item.assert_called_once_with(_BATCH_ID, _PATH)
        self.assertEqual(self.book.state_of(_PATH), EncodeState.DONE)
        self.assertTrue(self.book.is_item_paused(_OTHER))
        self.results.record.assert_called_once_with(_BATCH_ID, _PATH)
        self.assertEqual((self.reloads, self.book_changes, self.window.refreshes), (1, 1, 1))

    def test_manual_replace_success_requests_the_designation_reload(self) -> None:
        """별도 실행기로 완료한 그대로 교체와 재시도가 완료로 끝나면 지정 재읽기를 요청"""
        self.book.start([_PATH])
        self.history.get_item.return_value = _row(EncodeState.DONE)
        for action in (ResultAction.DESIGNATE, ResultAction.RETRY):
            with self.subTest(action=action):
                before = self.reloads
                self.tracker.on_result_action_finished(
                    ResultActionCompletion(action, _BATCH_ID, _PATH, changed=True)
                )
                self.assertEqual(self.reloads, before + 1)

    def test_result_action_without_a_source_refreshes_all_rows(self) -> None:
        """행을 지정하지 않은 전체 재시도는 기존 배치 행 전체를 다시 읽음"""
        self.book.start([_PATH])
        self.history.list_items.return_value = [_row(EncodeState.REPLACE_PENDING)]
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.RETRY, _BATCH_ID, None, changed=True)
        )
        self.history.list_items.assert_called_once_with(_BATCH_ID)
        self.assertEqual(self.book.state_of(_PATH), EncodeState.REPLACE_PENDING)

    def test_batch_wide_retry_with_a_done_row_requests_the_designation_reload(self) -> None:
        """행을 지정하지 않은 전체 재시도로 완료 행이 생기면 지정 재적재를 요청"""
        self.book.start([_PATH])
        self.history.list_items.return_value = [_row(EncodeState.DONE)]
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.RETRY, _BATCH_ID, None, changed=True)
        )
        self.assertEqual(self.reloads, 1)

    def test_result_action_from_another_batch_does_not_touch_the_active_book(self) -> None:
        """활성 배치가 아닌 늦은 완료는 상태 저장소와 진행 창을 덮지 않고 안전한 갱신과 오류 안내만 처리"""
        self.book.start([_PATH])
        self.batch_id = _BATCH_ID + 1
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.RETRY, _BATCH_ID, _PATH, changed=True)
        )
        self.history.get_item.assert_not_called()
        self.assertEqual(self.book.state_of(_PATH), EncodeState.PENDING)
        self.assertEqual((self.window.refreshes, self.book_changes, self.results.record.call_count), (0, 0, 0))
        self.assertEqual(self.reloads, 1)
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.DISCARD, _BATCH_ID, _PATH, failure="삭제 실패")
        )
        self.assertEqual(self.notices[-1], "삭제 실패")
        self.assertEqual(self.window.refreshes, 0)

    def test_manual_retry_failure_refreshes_the_row_and_shows_the_same_reason_notice(self) -> None:
        """수동 다시 시도가 같은 사유로 또 실패해도 행을 다시 읽어 사유를 맞추고 실패 안내를 띄움"""
        reason = reasons.replace_pending(OSError("공유 위반"))
        self.book.start([_PATH])
        self.book.apply(_PATH, EncodeState.REPLACE_PENDING, reason)
        self.history.get_item.return_value = _row(EncodeState.REPLACE_PENDING, _PATH, reason=reason)
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.RETRY, _BATCH_ID, _PATH, changed=True)
        )
        self.assertEqual(self.book.state_of(_PATH), EncodeState.REPLACE_PENDING)
        self.assertEqual(self.book.reason_of(_PATH), reason)
        self.results.record.assert_called_once_with(_BATCH_ID, _PATH)
        self.assertEqual(self.window.refreshes, 1)
        self.assertEqual(
            self.notices,
            [REPLACE_RETRY_FAILED_TEXT.format(count=1, reason=reason)],
        )
        self.assertIn("공유 위반", self.notices[0])
        self.assertIn("1개", self.notices[0])

    def test_refused_manual_retry_with_an_old_failure_reason_shows_the_blocked_notice(self) -> None:
        """행이나 경로 예약이 거부되어 바뀐 것이 없으면 이전 실패 사유 대신 막힘 안내를 띄움"""
        reason = reasons.replace_pending(OSError("공유 위반"))
        self.book.start([_PATH])
        self.history.get_item.return_value = _row(EncodeState.REPLACE_PENDING, _PATH, reason=reason)
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.RETRY, _BATCH_ID, _PATH, changed=False)
        )
        self.assertEqual(self.notices, [RESULT_ACTION_BLOCKED_TEXT])
        self.assertEqual(self.book.reason_of(_PATH), reason)

    def test_manual_retry_failure_on_a_surge_row_still_shows_the_notice(self) -> None:
        """사용자가 급증 보류 행을 직접 다시 시도해 실패하면 급증 표식이 남아도 실패를 안내"""
        reason = (
            reasons.transform_surge_reason(2000, 1000)
            + " / "
            + reasons.replace_pending(OSError("공유 위반"))
        )
        self.book.start([_PATH])
        self.history.get_item.return_value = _row(EncodeState.REPLACE_PENDING, _PATH, reason=reason)
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.RETRY, _BATCH_ID, _PATH, changed=True)
        )
        self.assertEqual(self.book.reason_of(_PATH), reason)
        self.assertEqual(
            self.notices,
            [REPLACE_RETRY_FAILED_TEXT.format(count=1, reason=reason)],
        )
        self.assertIn("공유 위반", self.notices[0])

    def test_batch_wide_retry_failure_points_to_the_result_tab_for_multiple_reasons(self) -> None:
        """행을 지정하지 않은 전체 다시 시도가 여러 사유로 실패하면 남은 수와 결과 탭 안내를 보여 줌"""
        self.book.start([_PATH, _OTHER])
        self.history.list_items.return_value = [
            _row(EncodeState.REPLACE_PENDING, _PATH, reason="교체 대기: 공유 위반"),
            _row(EncodeState.REPLACE_PENDING, _OTHER, reason="교체 대기: 접근 거부"),
        ]
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.RETRY, _BATCH_ID, None, changed=True)
        )
        self.assertEqual(
            self.notices,
            [REPLACE_RETRY_FAILED_POINTER_TEXT.format(count=2)],
        )
        self.assertIn("결과 탭", self.notices[0])

    def test_retry_unexpected_exception_keeps_the_error_notice(self) -> None:
        """예상하지 못한 예외는 남은 교체 대기 사유가 있어도 일반 오류 안내 문구를 씀"""
        self.book.start([_PATH])
        self.history.get_item.return_value = _row(
            EncodeState.REPLACE_PENDING, _PATH, reason="교체 대기: 공유 위반"
        )
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.RETRY, _BATCH_ID, _PATH, changed=True, error="공유 위반")
        )
        self.assertEqual(self.notices, [RESULT_ACTION_ERROR_TEXT.format(error="공유 위반")])

    def test_result_action_error_and_failure_are_reported(self) -> None:
        """동작의 예외와 파일 삭제 실패 사유를 각각 한 번씩 안내"""
        self.book.start([_PATH])
        self.history.get_item.return_value = _row(EncodeState.REPLACE_PENDING)
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.FORFEIT, _BATCH_ID, _PATH, error="공유 위반")
        )
        self.assertEqual(self.notices, [RESULT_ACTION_ERROR_TEXT.format(error="공유 위반")])
        self.tracker.on_result_action_finished(
            ResultActionCompletion(ResultAction.DISCARD, _BATCH_ID, _PATH, failure="삭제 실패")
        )
        self.assertEqual(self.notices[-1], "삭제 실패")

    def test_result_action_race_shows_the_actual_state(self) -> None:
        """확인 뒤 자동 재시도가 먼저 끝나 동작이 바뀌지 않으면 최신 상태를 안내"""
        self.book.start([_PATH])
        self.history.get_item.return_value = _row(EncodeState.DONE)
        for action in (ResultAction.FORFEIT, ResultAction.RETRY):
            with self.subTest(action=action):
                self.tracker.on_result_action_finished(
                    ResultActionCompletion(action, _BATCH_ID, _PATH, changed=False)
                )
                self.assertEqual(self.notices[-1], RESULT_ACTION_STATE_TEXT.format(status="완료"))
        self.assertEqual(self.book.state_of(_PATH), EncodeState.DONE)

    def test_result_action_pending_row_explains_the_blocked_attempt(self) -> None:
        """행이 교체 대기로 남아 있으면 경로 충돌이나 행 예약 거부를 막힘 안내로 설명"""
        self.book.start([_PATH])
        self.history.get_item.return_value = _row(EncodeState.REPLACE_PENDING)
        cases = (
            ResultActionCompletion(ResultAction.FORFEIT, _BATCH_ID, _PATH, changed=False),
            ResultActionCompletion(ResultAction.RETRY, _BATCH_ID, _PATH, changed=False),
            ResultActionCompletion(ResultAction.DESIGNATE, _BATCH_ID, _PATH, changed=False, blocked=True),
        )
        for completion in cases:
            with self.subTest(action=completion.action, blocked=completion.blocked):
                self.tracker.on_result_action_finished(completion)
                self.assertEqual(self.notices[-1], RESULT_ACTION_BLOCKED_TEXT)

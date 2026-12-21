"""인코딩 컨트롤러 검증: 배치 시작과 대상 없음, 워커 실행과 큐 배출, 제어 전달, 중복 시작 거부, 예외 종료"""

import json
import os
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.config import RESULT_POLICY_SEPARATE, ClassifierConfig
from src.core.encode.encode_state import EncodeState
from src.core.models import VideoEvaluation
from src.gui.controllers.encode_controller import (
    REPLACE_FAILED_TEXT,
    EncodeController,
    ResultAction,
    ResultActionCompletion,
    ResultActionRequest,
    ResultActionWorker,
    _discard_event,
    _QueuedResultAction,
    execute_result_action,
    make_encode_runner,
    replace_failed_text,
)
from src.gui.controllers.encode_worker import BatchFinished, QueueSink
from src.service.encode.encode_events import EVENT_STATE, EncodeEvent
from src.service.encode.encode_history import EncodeHistory
from src.service.encode.encode_job import EncodeSettings
from src.service.encode.encode_replace_pending import DesignateOutcome, DesignateStatus
from src.service.encode.encode_result_coordination import ResultActionCoordinator
from src.service.encode.encode_service import EncodeRunner
from tests._factories import make_eval, make_video

_APP = QApplication.instance() or QApplication([])
_WAIT_SEC: float = 5.0
_SOURCE_NAME: str = "a.mp4"
# - 종료 정리가 재시도 워커를 기다리는지 보려고 재시도 본문을 풀어 주는 지연. 종료는 이 지연 전에 복귀하면 안 됨
_RETRY_RELEASE_DELAY_SEC: float = 0.2


def _wait(predicate: Callable[[], bool], timeout_sec: float = _WAIT_SEC) -> bool:
    """신호가 전달되도록 이벤트를 처리하며 조건이 참이 될 때까지 기다림"""
    end = time.monotonic() + timeout_sec
    while not predicate():
        if time.monotonic() > end:
            return False
        _APP.processEvents()
        time.sleep(0.01)
    return True


_RETRY_ERROR_TEXT: str = "재시도 실패"


class _FakeRunner:
    """실제 인코딩 없이 상태 이벤트를 보내고, 제어 호출을 기록하는 실행기"""

    def __init__(self, sink: QueueSink, *, gate: threading.Event | None = None, error: str | None = None) -> None:
        self._sink: QueueSink = sink
        self._gate: threading.Event | None = gate
        self._error: str | None = error
        self.calls: list[str] = []
        self.accept: bool = True

    def run(self, batch_id: int) -> None:
        if self._gate is not None:
            self._gate.wait(_WAIT_SEC)
        self._sink(EncodeEvent(EVENT_STATE, batch_id, _SOURCE_NAME, state=EncodeState.DONE))
        if self._error is not None:
            raise RuntimeError(self._error)

    def pause_all(self) -> None:
        self.calls.append("pause")

    def resume_all(self) -> None:
        self.calls.append("resume")

    def cancel_all(self) -> None:
        self.calls.append("cancel")

    def retry_replace_pending(self, batch_id: int, only_source: str | None = None) -> bool:
        self.calls.append(f"retry:{only_source}")
        return True

    def forfeit_replace_pending(self, batch_id: int, source_path: str) -> bool:
        self.calls.append(f"forfeit:{source_path}")
        return True

    def replace_designated_pending(self, batch_id: int, source_path: str) -> DesignateOutcome:
        self.calls.append(f"replace:{source_path}")
        return DesignateOutcome.PLACED

    def discard_replace_pending(self, batch_id: int, source_path: str) -> tuple[bool, str]:
        self.calls.append(f"discard:{source_path}")
        return True, ""

    def request_stop_after_current(self) -> None:
        self.calls.append("stop")

    def cancel_stop_after_current(self) -> None:
        self.calls.append("cancel_stop")

    def pause_one(self, source: str) -> bool:
        self.calls.append(f"pause_one:{source}")
        return self.accept

    def resume_one(self, source: str) -> bool:
        self.calls.append(f"resume_one:{source}")
        return self.accept

    def cancel_one(self, source: str) -> None:
        self.calls.append(f"cancel_one:{source}")


class EncodeControllerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root: str = self._tmp.name
        self.history = EncodeHistory(os.path.join(self.root, "video_cache.sqlite3"), sleep=lambda _s: None)
        with open(os.path.join(self.root, _SOURCE_NAME), "wb") as handle:
            handle.write(b"source")
        self.runners: list[_FakeRunner] = []
        self.gate = threading.Event()
        self.finished: list[object] = []
        self.events: list[object] = []

    def tearDown(self) -> None:
        self.gate.set()
        self.history.close()
        self._tmp.cleanup()

    def _controller(self, *, gate: threading.Event | None = None, error: str | None = None) -> EncodeController:
        def make(_settings: EncodeSettings, sink: QueueSink) -> _FakeRunner:
            runner = _FakeRunner(sink, gate=gate, error=error)
            self.runners.append(runner)
            return runner

        controller = EncodeController(self.history, make_runner=make)
        controller.event_received.connect(self.events.append)
        controller.batch_finished.connect(self.finished.append)
        return controller

    def test_item_controls_reach_the_runner_and_signal_only_applied_pause_changes(self) -> None:
        """개별 제어가 실행기에 전달되고, 실행기가 적용한 일시중지 변화만 신호로 나오는지 검증"""
        controller = self._controller(gate=self.gate)
        changes: list[tuple[str, bool]] = []
        controller.item_pause_changed.connect(lambda path, paused: changes.append((path, paused)))
        controller.start(ClassifierConfig(), self._target(), self.root, self.root)
        runner = self.runners[0]
        controller.pause_one(_SOURCE_NAME)
        controller.resume_one(_SOURCE_NAME)
        controller.cancel_one(_SOURCE_NAME)
        runner.accept = False
        controller.pause_one(_SOURCE_NAME)
        self.assertEqual(changes, [(_SOURCE_NAME, True), (_SOURCE_NAME, False)])
        self.assertEqual(
            runner.calls,
            [
                f"pause_one:{_SOURCE_NAME}",
                f"resume_one:{_SOURCE_NAME}",
                f"cancel_one:{_SOURCE_NAME}",
                f"pause_one:{_SOURCE_NAME}",
            ],
        )
        # - 워커 스레드가 살아 있는 채로 컨트롤러가 지워지면 Qt가 프로세스를 끝내므로 먼저 정리
        self.gate.set()
        controller.shutdown()

    def test_item_controls_do_nothing_before_a_batch_runs(self) -> None:
        """배치 전에는 개별 제어가 실행기 없이 무시되고 신호도 나오지 않는지 검증"""
        controller = self._controller()
        changes: list[tuple[str, bool]] = []
        controller.item_pause_changed.connect(lambda path, paused: changes.append((path, paused)))
        controller.pause_one(_SOURCE_NAME)
        controller.resume_one(_SOURCE_NAME)
        controller.cancel_one(_SOURCE_NAME)
        self.assertEqual(changes, [])

    def _target(self) -> list[VideoEvaluation]:
        return [make_eval(video=make_video(filename=_SOURCE_NAME))]

    def test_start_without_targets_records_nothing(self) -> None:
        """대상 판정이 없으면 배치를 만들지 않고 실행 중 상태로 바뀌지 않음"""
        controller = self._controller()

        batch_id = controller.start(ClassifierConfig(), [], self.root, self.root)

        self.assertIsNone(batch_id)
        self.assertFalse(controller.is_running)
        self.assertEqual(self.history.list_open_batches(), [])

    def test_batch_runs_in_worker_and_events_reach_the_screen_thread(self) -> None:
        """워커가 보낸 이벤트와 종료 항목이 화면 스레드의 타이머를 거쳐 신호로 전달됨"""
        controller = self._controller()

        batch_id = controller.start(ClassifierConfig(), self._target(), self.root, self.root)

        self.assertIsNotNone(batch_id)
        self.assertTrue(_wait(lambda: len(self.finished) == 1))
        self.assertEqual(self.finished, [BatchFinished(batch_id or 0, "")])
        self.assertEqual(len(self.events), 1)
        event = self.events[0]
        assert isinstance(event, EncodeEvent)
        self.assertIs(event.state, EncodeState.DONE)
        self.assertFalse(controller.is_running)

    def test_controls_forward_to_runner_and_second_start_is_refused(self) -> None:
        """실행 중에는 제어 호출이 실행기에 전달되고, 다시 시작하면 거부됨. 끝난 뒤에는 전달되지 않음"""
        controller = self._controller(gate=self.gate)
        controller.start(ClassifierConfig(), self._target(), self.root, self.root)
        self.assertTrue(controller.is_running)

        with self.assertRaises(RuntimeError):
            controller.start(ClassifierConfig(), self._target(), self.root, self.root)
        controller.pause_all()
        controller.resume_all()
        controller.cancel_all()
        controller.request_stop_after_current()
        controller.cancel_stop_after_current()
        self.gate.set()
        self.assertTrue(_wait(lambda: len(self.finished) == 1))
        controller.pause_all()

        self.assertEqual(self.runners[0].calls, ["pause", "resume", "cancel", "stop", "cancel_stop"])
        self.assertFalse(controller.is_running)

    def test_pause_signal_is_sent_only_while_a_batch_runs(self) -> None:
        """일시중지와 재개 상태 신호가 실행 중에만 나가고 실행 전 호출은 무시되는지 검증"""
        changes: list[bool] = []
        controller = self._controller(gate=self.gate)
        controller.pause_changed.connect(changes.append)
        controller.pause_all()
        self.assertEqual(changes, [])

        controller.start(ClassifierConfig(), self._target(), self.root, self.root)
        controller.pause_all()
        controller.resume_all()
        self.gate.set()
        self.assertTrue(_wait(lambda: len(self.finished) == 1))
        self.assertEqual(changes, [True, False])

    def test_start_carries_configured_baseline_quality_into_jobs(self) -> None:
        """시작 시 설정의 화질 기준값이 기록된 작업에 담기는지 검증"""
        controller = self._controller()
        config = ClassifierConfig()
        config.encode.baseline_cq = 20.0
        config.encode.encode_codec = "hevc_nvenc"

        batch_id = controller.start(config, self._target(), self.root, self.root)

        assert batch_id is not None
        self.assertTrue(_wait(lambda: len(self.finished) == 1))
        stored = json.loads(self.history.list_items(batch_id)[0].plan_json)
        self.assertEqual(stored["baseline_quality"], 20.0)
        self.assertEqual(stored["quality"], 22.0)

    def test_start_decides_one_batch_folder_and_avoids_an_existing_name(self) -> None:
        """배치 시작 때 폴더 이름을 한 번 정해 기록하고, 이미 있는 폴더 이름이면 _2를 붙임"""
        controller = self._controller(gate=self.gate)
        config = ClassifierConfig()
        config.execution.result_policy = RESULT_POLICY_SEPARATE
        config.execution.batch_subdir = True
        folder = "2026-12-11_1430_hevc_cq22"
        os.makedirs(os.path.join(self.root, "_인코딩결과", folder))

        with mock.patch(
            "src.service.encode.encode_job.batch_subdir_for", return_value=folder
        ):
            batch_id = controller.start(config, self._target(), self.root, self.root)

        assert batch_id is not None
        stored = json.loads(self.history.list_open_batches()[0].settings_json)
        self.assertEqual(stored["batch_dirname"], folder + "_2")
        self.assertEqual(stored["name_conflict"], "skip")
        self.gate.set()
        controller.shutdown()

    def test_runner_exception_is_reported_in_finished_item(self) -> None:
        """실행기가 예외로 끝나면 종료 항목의 오류 문자열로 전달되고 실행 상태는 풀림"""
        controller = self._controller(error="저장 공간 부족")

        with self.assertLogs("src.gui.controllers.encode_worker", level="ERROR"):
            controller.start(ClassifierConfig(), self._target(), self.root, self.root)
            self.assertTrue(_wait(lambda: len(self.finished) == 1))
        finished = self.finished[0]
        assert isinstance(finished, BatchFinished)
        self.assertEqual(finished.error, "저장 공간 부족")
        self.assertFalse(controller.is_running)

    def test_default_runner_factory_builds_encode_runner_without_running(self) -> None:
        """기본 실행기는 설정 사본으로 만들며 실행은 하지 않음"""
        settings = EncodeSettings.from_config(ClassifierConfig())

        runner = make_encode_runner(self.history, None, settings, self.events.append)

        self.assertIsInstance(runner, EncodeRunner)
        self.assertEqual(self.history.list_open_batches(), [])


    def test_shutdown_cancels_a_started_batch_and_is_a_no_op_when_idle(self) -> None:
        """창 종료 정리가 실행 중 배치에 취소를 보내고 워커를 기다려 실행 중 상태를 풀며, 대기 중에는 아무것도 하지 않는지 검증"""
        controller = self._controller(gate=self.gate)
        controller.shutdown()
        self.assertFalse(controller.is_running)
        controller.start(ClassifierConfig(), self._target(), self.root, self.root)
        self.gate.set()
        controller.shutdown()
        self.assertFalse(controller.is_running)
        self.assertIn("cancel", self.runners[0].calls)

class ResumeRetryForfeitTests(unittest.TestCase):
    """이어서 실행, 교체 대기 사용자 동작의 결과 워커 전달, 중지 요청의 정상 종료 판정"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.history = EncodeHistory(os.path.join(self._tmp.name, "video_cache.sqlite3"), sleep=lambda _s: None)
        self.addCleanup(self.history.close)
        self.runners: list[_FakeRunner] = []
        self.batch_gate = threading.Event()
        self.addCleanup(self.batch_gate.set)

        def make(_settings: EncodeSettings, sink: QueueSink) -> _FakeRunner:
            runner = _FakeRunner(sink, gate=self.batch_gate if sink is not _discard_event else None)
            self.runners.append(runner)
            return runner

        self.controller = EncodeController(self.history, make_runner=make)
        self.addCleanup(self.controller.shutdown)
        self.settings = EncodeSettings.from_config(ClassifierConfig())
        self.completions: list[ResultActionCompletion] = []
        self.finished: list[object] = []
        self.controller.result_action_finished.connect(lambda completion: self.completions.append(completion))
        self.controller.batch_finished.connect(self.finished.append)

    def _wait_completions(self, count: int) -> None:
        self.assertTrue(_wait(lambda: len(self.completions) >= count))

    def test_interrupted_follows_stop_and_cancel_requests(self) -> None:
        """현재 영상 후 중지 요청은 예약 취소로 풀리고, 즉시 중지는 되돌려지지 않음"""
        self.controller.resume(1, self.settings)
        self.assertFalse(self.controller.interrupted)
        self.controller.request_stop_after_current()
        self.assertTrue(self.controller.interrupted)
        self.controller.cancel_stop_after_current()
        self.assertFalse(self.controller.interrupted)
        self.controller.cancel_all()
        self.assertTrue(self.controller.interrupted)
        self.batch_gate.set()
        self.assertTrue(_wait(lambda: not self.controller.is_running))

    def test_event_sink_for_side_runners_is_discarded(self) -> None:
        """재시도와 포기 전용 실행기의 이벤트는 화면에 보내지 않고 버림"""
        _discard_event(EncodeEvent(EVENT_STATE, 1, _SOURCE_NAME, state=EncodeState.DONE))

    def test_execute_result_action_dispatches_all_four_actions_without_a_thread(self) -> None:
        """결과 워커 본문은 스레드 밖에서 실행해 네 동작을 실행기의 해당 메서드로 넘기는지 검증"""
        requests = (
            (ResultAction.RETRY, "retry:a.mp4"),
            (ResultAction.FORFEIT, "forfeit:a.mp4"),
            (ResultAction.DESIGNATE, "replace:a.mp4"),
            (ResultAction.DISCARD, "discard:a.mp4"),
        )
        for action, expected in requests:
            with self.subTest(action=action):
                runner = _FakeRunner(_discard_event)
                completion = execute_result_action(
                    runner, ResultActionRequest(action, 1, self.settings, "a.mp4")
                )
                self.assertEqual(runner.calls, [expected])
                self.assertIs(completion.action, action)
                self.assertTrue(completion.changed)

    def test_result_action_worker_body_processes_queued_actions_without_a_thread(self) -> None:
        """결과 워커 본문은 스레드 밖에서 직접 실행해 큐의 동작을 처리하고 종료 표식에서 끝남"""
        runner = _FakeRunner(_discard_event)
        coordination = ResultActionCoordinator()
        worker = ResultActionWorker(lambda _settings, _sink: runner, coordination)
        completions: list[ResultActionCompletion] = []
        worker.action_finished.connect(completions.append)
        decision = coordination.accept_user_action(1, "a.mp4")
        assert decision.grant is not None
        request = ResultActionRequest(ResultAction.FORFEIT, 1, self.settings, "a.mp4")
        worker._queue.put(_QueuedResultAction(request, decision.grant))
        worker._queue.put(None)
        worker.run()
        self.assertEqual(runner.calls, ["forfeit:a.mp4"])
        self.assertEqual(len(completions), 1)
        self.assertIs(completions[0].action, ResultAction.FORFEIT)
        self.assertFalse(coordination.has_pending_user_actions())

    def test_execute_result_action_reports_unchanged_retry_and_blocked_designate(self) -> None:
        """재시도가 행을 바꾸지 않았거나 그대로 교체가 막히면 완료 결과에 그 사실을 담음"""
        runner = _FakeRunner(_discard_event)
        with mock.patch.object(runner, "retry_replace_pending", return_value=False):
            retry = execute_result_action(
                runner, ResultActionRequest(ResultAction.RETRY, 1, self.settings, "a.mp4")
            )
        self.assertFalse(retry.changed)
        with mock.patch.object(
            runner, "replace_designated_pending", return_value=DesignateOutcome.BLOCKED
        ):
            blocked = execute_result_action(
                runner, ResultActionRequest(ResultAction.DESIGNATE, 1, self.settings, "a.mp4")
            )
        self.assertFalse(blocked.changed)
        self.assertTrue(blocked.blocked)
        reason = "교체 대기: 공유 위반"
        with mock.patch.object(
            runner,
            "replace_designated_pending",
            return_value=DesignateOutcome(DesignateStatus.FAILED, reason),
        ):
            failed = execute_result_action(
                runner, ResultActionRequest(ResultAction.DESIGNATE, 1, self.settings, "a.mp4")
            )
        self.assertFalse(failed.changed)
        self.assertFalse(failed.blocked)
        self.assertIn(REPLACE_FAILED_TEXT, failed.failure)
        self.assertIn(reason, failed.failure)
        self.assertEqual(replace_failed_text(""), REPLACE_FAILED_TEXT)

    def test_forfeit_designate_discard_and_retry_run_off_the_gui_thread(self) -> None:
        """네 동작이 모두 결과 워커에서 실행되고 완료 신호로 돌아옴"""
        actions = (
            (self.controller.forfeit_replace, ResultAction.FORFEIT, "forfeit:a.mp4"),
            (self.controller.replace_designated, ResultAction.DESIGNATE, "replace:a.mp4"),
            (self.controller.discard_replace, ResultAction.DISCARD, "discard:a.mp4"),
            (self.controller.retry_replace, ResultAction.RETRY, "retry:a.mp4"),
        )
        for call, action, expected in actions:
            with self.subTest(action=action):
                before = len(self.completions)
                accepted = call(1, self.settings, "a.mp4")
                if isinstance(accepted, tuple):
                    self.assertTrue(accepted[0])
                else:
                    self.assertTrue(accepted)
                self._wait_completions(before + 1)
                completion = self.completions[-1]
                self.assertIs(completion.action, action)
                self.assertIn(expected, self.runners[-1].calls)

    def test_actions_are_accepted_and_finish_while_a_batch_runs(self) -> None:
        """배치가 실행 중이어도 교체 대기 동작이 접수되어 배치를 기다리지 않고 끝남"""
        self.controller.resume(1, self.settings)
        self.assertTrue(self.controller.is_running)
        self.assertTrue(self.controller.forfeit_replace(1, self.settings, "a.mp4"))
        self.assertTrue(self.controller.retry_replace(1, self.settings, "b.mp4"))
        self._wait_completions(2)
        self.assertTrue(self.controller.is_running)
        self.assertEqual(
            [completion.action for completion in self.completions],
            [ResultAction.FORFEIT, ResultAction.RETRY],
        )
        self.assertFalse(self.controller.interrupted)
        self.batch_gate.set()
        self.assertTrue(_wait(lambda: not self.controller.is_running))

    def test_is_retrying_stays_true_until_the_gui_completion_handler_runs(self) -> None:
        """동작 본문과 접수 해제가 끝나도 화면 완료 처리가 남아 있는 동안은 실행 중으로 봄"""
        runner = _FakeRunner(_discard_event)
        self.controller._make_runner = lambda _settings, _sink: runner
        self.assertTrue(self.controller.retry_replace(1, self.settings, "a.mp4"))
        end = time.monotonic() + _WAIT_SEC
        while self.controller._coordination.has_pending_user_actions():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.005)
        self.assertTrue(self.controller.is_retrying)
        self._wait_completions(1)
        self.assertFalse(self.controller.is_retrying)

    def test_retry_row_failure_returns_a_normal_completion_without_an_error(self) -> None:
        """행 이동 실패는 예외가 아니므로 결과 워커가 오류 문구 없이 변경 사실만 담아 돌려줌"""
        runner = _FakeRunner(_discard_event)
        with mock.patch.object(runner, "retry_replace_pending", return_value=True):
            completion = execute_result_action(
                runner, ResultActionRequest(ResultAction.RETRY, 1, self.settings, "a.mp4")
            )
        self.assertTrue(completion.changed)
        self.assertEqual((completion.failure, completion.error, completion.blocked), ("", "", False))

    def test_failed_retry_sends_its_error_text_with_the_finished_signal(self) -> None:
        """재시도가 예상하지 못한 예외로 중단되면 끝 신호는 나가고, 신호 인자로 오류 문구가 전달되는지 검증"""
        with mock.patch.object(_FakeRunner, "retry_replace_pending", side_effect=RuntimeError(_RETRY_ERROR_TEXT)):
            self.assertTrue(self.controller.retry_replace(1, self.settings, "a.mp4"))
            self._wait_completions(1)
        self.assertEqual(self.completions[0].error, _RETRY_ERROR_TEXT)

    def test_same_row_duplicate_action_is_rejected_with_a_second_notice(self) -> None:
        """같은 행의 동작이 결과 워커에서 처리 중이면 다시 시도, 포기, 그대로 교체, 폐기를 거부"""
        runner = _FakeRunner(_discard_event)
        entered = threading.Event()
        release = threading.Event()

        def blocked_retry(_batch_id: int, _only_source: str | None = None) -> None:
            entered.set()
            release.wait(_WAIT_SEC)

        self.controller._make_runner = lambda _settings, _sink: runner
        with mock.patch.object(runner, "retry_replace_pending", side_effect=blocked_retry):
            self.assertTrue(self.controller.retry_replace(1, self.settings, "a.mp4"))
            self.assertTrue(entered.wait(_WAIT_SEC))
            self.assertFalse(self.controller.forfeit_replace(1, self.settings, "a.mp4"))
            self.assertFalse(self.controller.retry_replace(1, self.settings, "a.mp4"))
            self.assertFalse(self.controller.replace_designated(1, self.settings, "a.mp4"))
            self.assertEqual(self.controller.discard_replace(1, self.settings, "a.mp4"), (False, ""))
            # - 다른 행의 동작은 같은 행 중복과 별개로 접수됨
            self.assertTrue(self.controller.retry_replace(1, self.settings, "b.mp4"))
            release.set()
            self._wait_completions(2)

    def test_replace_and_discard_are_accepted_during_a_running_batch(self) -> None:
        """배치 실행 중에도 그대로 교체와 폐기가 접수되어 거부되지 않음"""
        self.controller.resume(1, self.settings)
        self.assertTrue(self.controller.is_running)
        self.assertTrue(self.controller.replace_designated(1, self.settings, "a.mp4"))
        self.assertEqual(self.controller.discard_replace(1, self.settings, "b.mp4"), (True, ""))
        self._wait_completions(2)
        self.batch_gate.set()
        self.assertTrue(_wait(lambda: not self.controller.is_running))

    def test_shutdown_waits_for_a_result_action_worker_finishing(self) -> None:
        """결과 워커가 도는 중에는 실행 중으로 보지 않지만, 종료 정리는 그 워커가 끝날 때까지 기다림

        - 고정 시간을 기다려 종료 스레드의 생존을 보는 대신, 동작 본문이 끝났다는 표식이
          `shutdown` 복귀 뒤에 서 있는지로 기다림을 확인
        """
        runner = _FakeRunner(_discard_event)
        gate = threading.Event()
        finished = threading.Event()

        def blocked_retry(_batch_id: int, _only_source: str | None = None) -> None:
            gate.wait(_WAIT_SEC)
            finished.set()

        with mock.patch.object(runner, "retry_replace_pending", side_effect=blocked_retry):
            self.controller._make_runner = lambda _settings, _sink: runner
            self.assertTrue(self.controller.retry_replace(1, self.settings, "a.mp4"))
            self.assertFalse(self.controller.is_running)
            self.assertTrue(self.controller.is_retrying)
            threading.Timer(_RETRY_RELEASE_DELAY_SEC, gate.set).start()
            self.controller.shutdown()
        self.assertTrue(finished.is_set())
        self.assertIsNone(self.controller._result_worker)
        self.assertFalse(self.controller.is_retrying)
        self.assertEqual(self.completions, [])

    def test_a_late_result_signal_after_shutdown_is_ignored(self) -> None:
        """종료 정리로 결과 워커를 비운 뒤 늦게 온 완료 신호는 화면 신호를 또 보내지 않음"""
        runner = _FakeRunner(_discard_event)
        self.controller._make_runner = lambda _settings, _sink: runner
        self.assertTrue(self.controller.retry_replace(1, self.settings, "a.mp4"))
        self._wait_completions(1)
        completion = self.completions[0]
        self.controller.shutdown()
        self.controller._on_result_action_finished(completion)
        self.assertEqual(len(self.completions), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

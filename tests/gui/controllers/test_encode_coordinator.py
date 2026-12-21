"""인코딩 소유자의 시작 상태 계산, 확인 창 수락과 거절, 미리 보기 연결, 메뉴 콜백 연결, 창 종료 정리를 검증

- FFmpeg 확인, 인코더 시험, 확인 창, 배치 시작은 모두 가짜로 바꿔 실제 FFmpeg와 사용자 data 폴더에 닿지 않음
"""

import dataclasses
import json
import os
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from typing import Any, cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import QApplication, QListWidget, QWidget

from src.core import encoder_specs
from src.core.config import (
    NAME_CONFLICT_OVERWRITE,
    RESULT_POLICY_ARCHIVE,
    RESULT_POLICY_REPLACE,
    RESULT_POLICY_SEPARATE,
    ClassifierConfig,
)
from src.core.diagnostics.encode_trace_log import (
    install_encode_trace_log,
    remove_encode_trace_log,
)
from src.core.diagnostics.encode_trace_tokens import (
    TraceTokenRegistry,
    trace_token_of,
)
from src.core.encode.encode_batch_book import (
    CHIP_STATE_FINISHED,
    CHIP_STATE_PAUSED,
    CHIP_STATE_RUNNING,
)
from src.core.encode.encode_close import CloseChoice
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.encode_start_state import (
    ANALYSIS_BUSY_TEXT,
    BATCH_FINISHED_TEXT,
    ENCODER_CHECKING_TEXT,
    NO_TARGET_TEXT,
)
from src.core.encode.encode_state import EncodeState
from src.core.encode.encoder_trial import NOT_LISTED_REASON, EncoderTrialCache
from src.core.encode.ffmpeg_capability import FfmpegCapability
from src.core.models import VideoEvaluation
from src.core.quality_target import BASELINE_CQ_DEFAULT
from src.core.smart_action import SmartAction
from src.core.workspace_paths import resolve_source_filepath
from src.gui.controllers import encode_coordinator as coordinator_module
from src.gui.controllers import encode_item_actions as item_actions_module
from src.gui.controllers import encode_resume_prompt as prompt_module
from src.gui.controllers import encode_run_tracker as tracker_module
from src.gui.controllers import encode_start_planner as planner_module
from src.gui.controllers import encode_window_wiring as wiring_module
from src.gui.controllers.encode_completion import CompletionFlow
from src.gui.controllers.encode_controller import (
    REPLACE_FAILED_TEXT,
    ControllableRunner,
    EncodeController,
    ResultAction,
    ResultActionCompletion,
    replace_failed_text,
)
from src.gui.controllers.encode_coordinator import EncodeCoordinator
from src.gui.controllers.encode_start_planner import EncodeStartPlanner
from src.gui.controllers.encode_window_wiring import CompareOpener
from src.gui.controllers.encode_worker import BatchFinished
from src.gui.controllers.manual_target_reload import ManualTargetMaps, ManualTargetReloader
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.encode.encode_progress_window import EncodeProgressWindow
from src.gui.encode.encode_resume_dialogs import ResumeChoice
from src.gui.preview.preview_controller import PreviewController
from src.gui.widgets.header_bar import HeaderBar
from src.service.analysis_store import (
    AnalysisStore,
    load_manual_target_store,
    load_scale_algorithm_store,
    save_manual_target_store,
)
from src.service.encode import encode_trace
from src.service.encode.encode_batch_control import BatchControl
from src.service.encode.encode_events import EVENT_LONG_PAUSE, EVENT_PROGRESS, EVENT_STATE, EncodeEvent
from src.service.encode.encode_history import EncodeHistory, ItemRow, NewItem
from src.service.encode.encode_job import EncodeJob, EncodeSettings, job_to_json, resolve_workers
from src.service.encode.encode_reasons import PART_LEFT, RESUME_ARGS_CHANGED
from src.service.encode.encode_trace import (
    TraceIdentityRegistry,
    identity_of,
    register_content_token,
    trace_batch_start,
)
from tests._factories import make_eval, make_video
from tests._gui_helpers import GuiTestCase, isolate_app_state, make_menu_callbacks
from tests.gui.controllers._encode_test_helpers import sync_cache

_APP = QApplication.instance() or QApplication([])
_WAIT_SEC: float = 5.0
_CODEC: str = "libx264"


def _process_events(seconds: float) -> None:
    """이벤트 루프를 잠깐 돌려 다른 스레드의 신호 전달을 기다림"""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _APP.processEvents()
        time.sleep(0.01)


def _find_progress_window() -> EncodeProgressWindow | None:
    """앱의 최상위 위젯에서 인코딩 진행 창을 찾음. 아직 만들어지지 않았으면 None

    - 진행 창은 메인 창의 자식이 아닌 독립 창이므로 소유자의 비공개 필드 대신 화면에서 찾음
    - 테스트 기반 클래스가 테스트마다 새 최상위 위젯을 지우므로 앞선 테스트의 창은 남지 않음
    - `QApplication.instance()`의 반환 타입이 `QCoreApplication`일 수 있어 앱 종류를 먼저 확인함
    """
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return None
    for widget in app.topLevelWidgets():
        if isinstance(widget, EncodeProgressWindow):
            return widget
    return None


class _BlockingRetryRunner:
    """교체 대기 재시도가 관문에서 멈추는 실행기. 시작, 종료 정리 대기를 검증할 때 씀"""

    def __init__(self, gate: threading.Event) -> None:
        self._gate: threading.Event = gate
        self.retried: list[tuple[int, str | None]] = []

    def retry_replace_pending(self, batch_id: int, only_source: str | None = None) -> bool:
        self.retried.append((batch_id, only_source))
        self._gate.wait(_WAIT_SEC)
        return True

_USABLE = FfmpegCapability("ffmpeg", "ffmpeg version 6.1", (6, 1), encoders=frozenset({_CODEC}), usable=True)
_UNUSABLE = FfmpegCapability("ffmpeg", "", None, usable=False, reason="찾을 수 없음")


def _report(root: str, evaluations: list[VideoEvaluation]) -> Any:
    report = mock.Mock()
    report.root_dir = root
    report.evaluations = evaluations
    return report


def _recording_opener(calls: list[tuple[str, object]]) -> CompareOpener:
    """비교 열기 요청을 기록하는 CompareOpener 대역"""

    def open_compare(source: str, *, owner: QWidget | None = None) -> None:
        calls.append((source, owner))

    return open_compare



def _plan_job(path: str) -> EncodeJob:
    """이력 행의 계획 입력으로 쓸 작업 하나"""
    return EncodeJob(
        filename=os.path.basename(path),
        root_dir=os.path.dirname(path),
        source_path=path,
        source_size=2000,
        source_mtime_ns=1,
        source_duration_sec=60.0,
        source_ext="mp4",
        fps=30.0,
        quality=22.0,
        purpose=GatePurpose.SAVING,
        output_size=None,
        scale_filter=None,
        maxrate_kbps=None,
    )


class _RecordingReloader:
    """완료 이벤트마다 지정 맵 다시 읽기 요청을 기록하는 대역. 실제 스레드나 DB를 만들지 않음"""

    def __init__(self) -> None:
        self.requests: int = 0
        self.closed: int = 0

    def request(self) -> None:
        self.requests += 1

    def close(self) -> None:
        self.closed += 1


class EncodeCoordinatorTests(GuiTestCase):
    """소유자 하나의 시작 흐름과 정리 동작을 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.config = ClassifierConfig()
        self.config.encode.encode_codec = _CODEC
        self.session = mock.Mock()
        self.session.state.to_classifier_config.return_value = self.config
        self.busy = False
        self.preview = mock.Mock(spec=PreviewController)
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.capability = _USABLE
        self.trial = sync_cache()
        self.probe_calls: list[str] = []
        self.stores: list[AnalysisStore] = []
        self.histories: list[EncodeHistory] = []
        self.controllers: list[EncodeController] = []

        def make_store() -> AnalysisStore:
            # - 소유자가 연 기본 저장소를 테스트가 공개 메서드로 다루도록 보관
            store = AnalysisStore(os.path.join(self.root, "video_cache.sqlite3"))
            self.stores.append(store)
            return store

        def make_history(db_path: str) -> EncodeHistory:
            # - 소유자가 쓸 이력 저장소를 같은 DB 경로로 만들어 테스트가 미리 행을 넣을 수 있게 함
            history = EncodeHistory(db_path)
            self.histories.append(history)
            return history

        self._patch("src.gui.controllers.encode_coordinator.open_default_store", make_store)
        self._patch("src.gui.controllers.encode_coordinator.EncodeHistory", make_history)
        self._patch("src.gui.controllers.encode_coordinator.EncodeController", self._make_controller)
        self._patch("src.gui.controllers.encode_start_planner.SHARED_ENCODER_TRIAL_CACHE", self.trial)
        self._patch("src.gui.controllers.encode_start_planner.probe_ffmpeg_capability", self._probe)
        self.ready_to_close: int = 0
        self.reloader = _RecordingReloader()
        created_actions: list[item_actions_module.EncodeItemActions] = []
        self.created_actions: list[item_actions_module.EncodeItemActions] = created_actions

        def make_item_actions(*args: Any) -> item_actions_module.EncodeItemActions:
            # - 소유자가 만든 항목 조작 대상을 테스트가 공개 메서드로 부를 수 있게 보관
            actions = item_actions_module.EncodeItemActions(*args)
            created_actions.append(actions)
            return actions

        self._patch("src.gui.controllers.encode_coordinator.EncodeItemActions", make_item_actions)
        self.coordinator = EncodeCoordinator(
            self.parent,
            self.session,
            lambda: self.busy,
            self.preview,
            self._on_ready_to_close,
            manual_reload=cast("Any", self.reloader),
        )
        self.controller: EncodeController = self.controllers[0]
        self.history: EncodeHistory = self.histories[0]
        self.store: AnalysisStore = self.stores[0]
        self.items: item_actions_module.EncodeItemActions = created_actions[0]
        self.report: Any = _report(self.root, [make_eval(make_video(filename="a.mp4"))])
        self.coordinator.attach_menu(
            make_menu_callbacks(),
            get_report=lambda: self.report,
            open_settings=self._open_settings,
            on_changed=self._on_changed,
        )
        self.opened_settings: int = 0
        self.changed_count: int = 0
        self.addCleanup(self.coordinator.close)

    def _patch(self, target: str, replacement: Any) -> None:
        patcher = mock.patch(target, replacement)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make_controller(self, *args: Any, **kwargs: Any) -> EncodeController:
        """소유자가 만든 실행 컨트롤러를 테스트가 공개 신호로 부를 수 있게 보관"""
        controller = EncodeController(*args, **kwargs)
        self.controllers.append(controller)
        return controller

    def _probe(self, path: str) -> FfmpegCapability:
        self.probe_calls.append(path)
        return self.capability

    def _open_settings(self) -> None:
        self.opened_settings += 1

    def _on_changed(self) -> None:
        self.changed_count += 1

    def _on_ready_to_close(self) -> None:
        self.ready_to_close += 1

    def _events(self, parent: QWidget | None = None) -> EncodeController:
        """소유자가 창 아래에 자식으로 등록한 실행 컨트롤러. 공개 신호를 그대로 보내는 데 씀"""
        controller = (self.parent if parent is None else parent).findChild(EncodeController)
        assert controller is not None
        return controller

    def _coordinator_with_reload(
        self, session: Any, reloader: ManualTargetReloader
    ) -> tuple[EncodeCoordinator, EncodeController]:
        """지정 재읽기 조율자를 생성자로 받은 소유자를 새 창 아래에 만들어 그 실행 컨트롤러와 함께 돌려줌"""
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        coordinator = EncodeCoordinator(
            parent,
            session,
            lambda: self.busy,
            self.preview,
            self._on_ready_to_close,
            manual_reload=reloader,
        )
        self.addCleanup(coordinator.close)
        return coordinator, self._events(parent)

    def test_done_event_requests_a_manual_target_reload(self) -> None:
        """완료 이벤트가 실행기가 지운 인코딩 지정을 다시 읽도록 재읽기 요청을 한 번 보내는지 검증"""
        self._events().event_received.emit(EncodeEvent(EVENT_STATE, 1, "C:/work/a.mp4", state=EncodeState.DONE))
        self.assertEqual(self.reloader.requests, 1)

    def test_done_event_is_refreshed_even_when_the_reload_read_fails(self) -> None:
        """다시 읽기가 실패해도 완료 이벤트가 메뉴와 헤더의 인코딩 상태 갱신을 알리는지 검증"""
        session = mock.Mock()
        session.state.ui.manual_target_tiers = {}
        session.state.ui.scale_algorithms = {}

        def failing() -> ManualTargetMaps:
            raise RuntimeError("DB 잠금")

        reloader = ManualTargetReloader(
            session,
            on_applied=self._on_changed,
            read_maps=failing,
            start_background=lambda run: run(),
        )
        self.addCleanup(reloader.close)
        _coordinator, controller = self._coordinator_with_reload(session, reloader)
        with self.assertLogs("src.gui.controllers.manual_target_reload", level="ERROR"):
            controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, "C:/work/a.mp4", state=EncodeState.DONE))
        self.assertEqual(self.changed_count, 1)

    def test_done_reload_keeps_a_cleared_designation_from_being_saved_back(self) -> None:
        """완료 뒤 실제 세션과 임시 기본 DB로 다시 읽으면 실행기가 지운 지정이 다음 저장에서 되살아나지 않는지 검증"""
        isolate_app_state(self, self.root)
        save_manual_target_store({"root": {"a.mp4": "encode"}})
        session = SessionCoordinator(None, "")
        self.addCleanup(session.close)

        def read() -> ManualTargetMaps:
            # - 실행기가 그 영상의 지정을 DB에서 지운 뒤의 상태를 흉내 냄
            save_manual_target_store({})
            return load_manual_target_store({}), load_scale_algorithm_store()

        reloader = ManualTargetReloader(
            session,
            on_applied=self._on_changed,
            read_maps=read,
            start_background=lambda run: run(),
        )
        self.addCleanup(reloader.close)
        _coordinator, controller = self._coordinator_with_reload(session, reloader)
        controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, "C:/work/a.mp4", state=EncodeState.DONE))
        self.assertEqual(session.state.ui.manual_target_tiers, {})
        self.assertEqual(load_manual_target_store({}), {})
        self.assertEqual(self.changed_count, 1)
        # - 완료 뒤 다른 영상의 지정을 저장해도 지워진 지정이 DB에 되살아나지 않아야 함
        session.state.ui.manual_target_tiers = {"root": {"b.mp4": "720p"}}
        session.persist()
        self.assertEqual(load_manual_target_store({}), {"root": {"b.mp4": "720p"}})

    def test_other_states_do_not_request_a_reload(self) -> None:
        """완료가 아닌 상태 이벤트는 지정 맵을 다시 읽지 않는지 검증"""
        for state in (EncodeState.RUNNING, EncodeState.FAILED, EncodeState.DISCARDED):
            with self.subTest(state=state):
                self._events().event_received.emit(EncodeEvent(EVENT_STATE, 1, "C:/work/a.mp4", state=state))
        self.assertEqual(self.reloader.requests, 0)

    def test_close_stops_pending_reloads_so_no_result_reaches_the_closed_session(self) -> None:
        """창을 닫을 때 재읽기 조율자도 닫아 남은 결과가 닫힌 세션에 적용되지 않게 하는지 검증"""
        self.coordinator.close()
        self.assertEqual(self.reloader.closed, 1)


    def test_not_running_before_any_start(self) -> None:
        """시작 전에는 실행 중이 아닌지 검증"""
        self.assertFalse(self.coordinator.is_running)

    def test_scale_algorithm_for_uses_the_classifier_designation(self) -> None:
        """영상별 크기 조절 방식 지정이 있으면 그 값을, 없으면 전역 설정을 쓰는지 검증"""
        self.session.classifier = mock.Mock()
        self.session.classifier.effective_scale_algorithm.return_value = "lanczos"
        self.assertEqual(self.coordinator.scale_algorithm_for("a.mp4"), "lanczos")
        self.session.classifier = None
        self.assertEqual(
            self.coordinator.scale_algorithm_for("a.mp4"), self.config.encode.scale_algorithm
        )

    def test_ready_state_enables_the_start_item(self) -> None:
        """대상, FFmpeg, 인코더가 모두 갖춰지면 시작 항목이 활성인지 검증"""
        state = self.coordinator.start_state()
        self.assertTrue(state.enabled)
        self.assertEqual(state.reason, "")

    def test_no_report_or_no_target_gives_the_no_target_reason(self) -> None:
        """판정 결과가 없거나 대상이 없으면 대상 없음 사유를 주는지 검증"""
        self.report = None
        self.assertEqual(self.coordinator.start_state().reason, NO_TARGET_TEXT)
        self.report = _report(self.root, [make_eval(make_video(filename="b.mp4"), smart_action=SmartAction.PASS_OPTIMAL)])
        self.assertEqual(self.coordinator.start_state().reason, NO_TARGET_TEXT)

    def test_busy_analysis_blocks_the_start_item(self) -> None:
        """분석 중이면 분석 사유로 막히는지 검증"""
        self.busy = True
        self.assertEqual(self.coordinator.start_state().reason, ANALYSIS_BUSY_TEXT)

    def test_finished_batch_without_targets_keeps_the_start_item_enabled(self) -> None:
        """배치를 마친 뒤 남은 대상이 없어도 결과를 확인할 수 있게 시작 항목이 활성인지 검증"""
        self.report = _report(
            self.root, [make_eval(make_video(filename="b.mp4"), smart_action=SmartAction.PASS_OPTIMAL)]
        )
        self.coordinator.book.start([resolve_source_filepath(self.root, "a.mp4")])
        state = self.coordinator.start_state()
        self.assertTrue(state.enabled)
        self.assertEqual(state.reason, BATCH_FINISHED_TEXT)
        self.assertFalse(state.pending)

    def test_missing_encoder_in_listing_blocks_with_the_listing_reason(self) -> None:
        """목표 인코딩 방식이 FFmpeg 인코더 목록에 없으면 목록 사유로 막히는지 검증"""
        self.config.encode.encode_codec = "av1_nvenc"
        state = self.coordinator.start_state()
        self.assertEqual(state.reason, NOT_LISTED_REASON)

    def test_pending_trial_reports_checking_and_asks_for_recheck(self) -> None:
        """인코더 시험이 끝나지 않으면 확인하는 중 문구이고 다시 확인이 필요하다고 알리는지 검증"""
        pending = EncoderTrialCache(runner=lambda _command, _timeout: 0, spawn=lambda _task: None)
        with mock.patch.object(planner_module, "SHARED_ENCODER_TRIAL_CACHE", pending):
            state = self.coordinator.start_state()
        self.assertEqual(state.reason, ENCODER_CHECKING_TEXT)
        self.assertTrue(state.pending)

    def test_unusable_ffmpeg_blocks_the_start_item(self) -> None:
        """FFmpeg를 쓸 수 없으면 FFmpeg 사유로 막히는지 검증"""
        self.capability = _UNUSABLE
        self.assertIn("찾을 수 없음", self.coordinator.start_state().reason)

    def test_ffmpeg_is_probed_once_per_path(self) -> None:
        """같은 경로의 FFmpeg는 상태를 여러 번 계산해도 한 번만 확인하고, 경로가 바뀌면 다시 확인하는지 검증"""
        self.coordinator.start_state()
        self.coordinator.start_state()
        self.assertEqual(self.probe_calls, [""])
        self.config.execution.ffmpeg_path = "tools/ffmpeg.exe"
        self.coordinator.start_state()
        self.assertEqual(self.probe_calls, ["", "tools/ffmpeg.exe"])

    def test_menu_start_does_nothing_while_analysis_is_busy(self) -> None:
        """분석 중이면 인코딩 창을 열지 않는지 검증"""
        self.busy = True
        self.coordinator.start_from_menu()
        self.assertIsNone(_find_progress_window())

    def test_menu_start_opens_the_window_with_the_summary_plan(self) -> None:
        """시작 항목이 확인 창 없이 인코딩 창을 열고 요약 탭에 브리핑을 채우는지 검증"""
        self.coordinator.start_from_menu()
        window = _find_progress_window()
        assert window is not None
        self.assertTrue(window.isVisible())
        self.assertEqual(window._summary.target_text, "1개")
        self.assertEqual(window._pending.count(), 1)
        self.assertEqual(self.changed_count, 1)

    def test_start_button_starts_the_batch_and_reports_the_change(self) -> None:
        """창의 시작 버튼이 판정 결과로 배치를 시작하고 상태 변경과 대기열을 알리는지 검증"""
        self.coordinator.start_from_menu()
        window = _find_progress_window()
        assert window is not None
        with mock.patch.object(EncodeController, "start", return_value=1) as start:
            window._start_new_batch()
        start.assert_called_once()
        config, evaluations, root_spec, root_dir = start.call_args.args
        self.assertIs(config, self.config)
        self.assertEqual(root_spec, self.root)
        self.assertEqual(root_dir, self.root)
        self.assertEqual(len(evaluations), 1)
        self.assertTrue(window.isVisible())
        self.assertEqual(self.changed_count, 2)

    def test_start_and_finish_note_the_encode_batch_in_breadcrumbs(self) -> None:
        """인코딩 배치 시작과 종료가 인코딩 분류로 기록되는지 검증"""
        self.coordinator.start_from_menu()
        window = _find_progress_window()
        assert window is not None
        with (
            mock.patch.object(EncodeController, "start", return_value=1),
            mock.patch.object(coordinator_module, "note_event") as start_noted,
            mock.patch.object(tracker_module, "note_event") as finish_noted,
        ):
            window._start_new_batch()
            self._events().batch_finished.emit(None)
        self.assertEqual(
            [call.args for call in start_noted.call_args_list], [("인코딩", "인코딩 배치 시작")]
        )
        self.assertEqual(
            [call.args for call in finish_noted.call_args_list], [("인코딩", "인코딩 배치 완료")]
        )

    def test_start_button_excludes_unchecked_targets(self) -> None:
        """시작 전 대기열에서 체크를 해제한 영상은 배치 대상에서 빠지는지 검증"""
        path = resolve_source_filepath(self.root, "a.mp4")
        with (
            mock.patch.object(wiring_module, "EncodeProgressWindow") as window_class,
            mock.patch.object(EncodeController, "start", return_value=1) as start,
        ):
            self.coordinator.start_from_menu()
            start_from_window = window_class.call_args.kwargs["start_requested"]
            start_from_window(frozenset({path}))
        start.assert_not_called()

    def test_start_button_explains_why_the_batch_cannot_start(self) -> None:
        """창의 시작 버튼이 분석 중 등으로 막히면 사유를 안내하는지 검증"""
        self.busy = True
        self.coordinator.start_from_menu()
        self.assertIsNone(_find_progress_window())
        with (
            mock.patch.object(wiring_module, "EncodeProgressWindow") as window_class,
            mock.patch.object(coordinator_module, "notify_text") as notify,
        ):
            self.coordinator.open_progress_window()
            start_from_window = window_class.call_args.kwargs["start_requested"]
            start_from_window(frozenset())
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[1], ANALYSIS_BUSY_TEXT)

    def test_finished_batch_shows_a_new_brief_when_targets_remain(self) -> None:
        """배치를 마친 뒤에도 새 대상이 있으면 기존 창에 새 브리핑을 채워 요약 탭을 엶"""
        self.coordinator.book.start([resolve_source_filepath(self.root, "a.mp4")])
        self.coordinator.start_from_menu()
        window = _find_progress_window()
        assert window is not None
        self.assertTrue(window.isVisible())
        self.assertEqual(window._summary.target_text, "1개")
        self.assertEqual(window._pending.count(), 1)
        self.assertEqual(self.changed_count, 1)

    def test_finished_batch_without_new_targets_reopens_the_window(self) -> None:
        """새 대상이 없고 완료된 배치만 있으면 기존 창을 전면에 보여 주고 시작 버튼을 막음"""
        self.report = _report(
            self.root, [make_eval(make_video(filename="b.mp4"), smart_action=SmartAction.PASS_OPTIMAL)]
        )
        self.coordinator.book.start([resolve_source_filepath(self.root, "a.mp4")])
        self.coordinator.start_from_menu()
        window = _find_progress_window()
        assert window is not None
        self.assertTrue(window.isVisible())
        self.assertFalse(window._start_btn.isEnabled())
        self.assertEqual(window._start_btn.toolTip(), "인코딩할 영상이 선택되지 않았습니다.")
        self.assertEqual(self.changed_count, 0)

    def test_start_from_window_confirms_replace_with_the_current_settings(self) -> None:
        """창을 연 뒤 설정이 원본 교체로 바뀌어도 시작 시점 설정과 포함 대상 수로 다시 확인"""
        self.coordinator.start_from_menu()
        window = _find_progress_window()
        assert window is not None
        self.config.execution.result_policy = RESULT_POLICY_REPLACE
        with (
            mock.patch.object(EncodeController, "start", return_value=1) as start,
            mock.patch.object(EncodeProgressWindow, "confirm_replace", return_value=False) as confirm,
        ):
            window._start_new_batch()
        confirm.assert_called_once_with(1)
        start.assert_not_called()
        with (
            mock.patch.object(EncodeController, "start", return_value=1) as start,
            mock.patch.object(EncodeProgressWindow, "confirm_replace", return_value=True),
        ):
            window._start_new_batch()
        start.assert_called_once()

    def test_start_from_window_confirms_replace_after_a_resumed_batch(self) -> None:
        """이어서 하기로 브리핑이 없어진 창에서도 시작 시점 설정이 원본 교체면 확인을 거침"""
        self.coordinator.open_progress_window()
        window = _find_progress_window()
        assert window is not None
        window.set_resumed()
        self.config.execution.result_policy = RESULT_POLICY_REPLACE
        with (
            mock.patch.object(EncodeController, "start", return_value=1) as start,
            mock.patch.object(EncodeProgressWindow, "confirm_replace", return_value=False) as confirm,
        ):
            window._start_new_batch()
        confirm.assert_called_once_with(1)
        start.assert_not_called()

    def test_start_from_window_confirms_separate_overwrite(self) -> None:
        """별도 폴더 + 덮어쓰기면 시작 시점에 기존 결과 교체를 다시 확인하고, 취소하면 시작하지 않음"""
        self.coordinator.start_from_menu()
        window = _find_progress_window()
        assert window is not None
        self.config.execution.result_policy = RESULT_POLICY_SEPARATE
        self.config.execution.name_conflict = NAME_CONFLICT_OVERWRITE
        with (
            mock.patch.object(EncodeController, "start", return_value=1) as start,
            mock.patch.object(EncodeProgressWindow, "confirm_separate_overwrite", return_value=False) as confirm,
        ):
            window._start_new_batch()
        confirm.assert_called_once_with(1)
        start.assert_not_called()
        with (
            mock.patch.object(EncodeController, "start", return_value=1) as start,
            mock.patch.object(EncodeProgressWindow, "confirm_separate_overwrite", return_value=True) as confirm,
        ):
            window._start_new_batch()
        confirm.assert_called_once_with(1)
        start.assert_called_once()

    def test_start_from_window_keeps_the_batch_folder_in_the_batch_settings(self) -> None:
        """별도 폴더 + 배치별 하위 폴더면 브리핑과 시작이 같은 하위 폴더 이름을 쓰는지 검증"""
        folder = "2026-12-11_1430_hevc_cq22"
        self.config.execution.result_policy = RESULT_POLICY_SEPARATE
        self.config.execution.batch_subdir = True
        with mock.patch("src.service.encode.encode_job.batch_subdir_for", return_value=folder):
            self.coordinator.start_from_menu()
            window = _find_progress_window()
            assert window is not None
            with mock.patch.object(EncodeController, "start", return_value=1) as start:
                window._start_new_batch()
        planned = start.call_args.kwargs["settings"]
        self.assertEqual(planned.batch_dirname, folder)
        source = resolve_source_filepath(self.root, "a.mp4")
        with mock.patch.object(EncodeController, "retry_replace") as retry:
            self.items.retry_replace(source)
        retry.assert_called_once()
        batch_id, retained = retry.call_args.args[:2]
        self.assertEqual(batch_id, 1)
        self.assertIs(retained, planned)
        self.assertEqual(retained.batch_dirname, folder)
        assert window._summary._plan is not None
        self.assertEqual(window._summary._plan.settings.batch_dirname, folder)

    def test_start_from_window_skips_the_overwrite_confirm_for_other_policies(self) -> None:
        """원본 교체나 다른 같은 이름 처리 정책에서는 덮어쓰기 확인을 띄우지 않음"""
        self.coordinator.start_from_menu()
        window = _find_progress_window()
        assert window is not None
        for policy in (RESULT_POLICY_ARCHIVE, RESULT_POLICY_REPLACE):
            with self.subTest(policy=policy):
                self.config.execution.result_policy = policy
                self.config.execution.name_conflict = NAME_CONFLICT_OVERWRITE
                with (
                    mock.patch.object(EncodeController, "start", return_value=1),
                    mock.patch.object(EncodeProgressWindow, "confirm_replace", return_value=False),
                    mock.patch.object(EncodeProgressWindow, "confirm_separate_overwrite") as confirm,
                ):
                    window._start_new_batch()
                confirm.assert_not_called()

    def test_start_button_leaves_the_excluded_targets_out_of_the_plan(self) -> None:
        """시작 전 대기열에서 체크를 푼 영상은 배치 계획과 요약 브리핑에서 함께 빠짐"""
        self.report = _report(
            self.root, [make_eval(make_video(filename="a.mp4")), make_eval(make_video(filename="b.mp4"))]
        )
        self.coordinator.start_from_menu()
        window = _find_progress_window()
        assert window is not None
        pending_list = window._pending.findChild(QListWidget, "EncodePendingList")
        assert pending_list is not None
        item = pending_list.item(1)
        assert item is not None
        item.setCheckState(Qt.CheckState.Unchecked)
        self.assertEqual(window._summary.target_text, "1/2개")
        with mock.patch.object(EncodeController, "start", return_value=1) as start:
            window._start_btn.click()
        start.assert_called_once()
        evaluations = start.call_args.args[1]
        self.assertEqual([ev.video.filename for ev in evaluations], ["a.mp4"])
        self.assertEqual(window._summary.target_text, "1개")
        summary_plan = window._summary._plan
        assert summary_plan is not None
        self.assertEqual([ev.video.filename for ev in summary_plan.evaluations], ["a.mp4"])

    def test_window_menu_item_is_connected_and_opens_the_window(self) -> None:
        """메뉴 창 열기 콜백이 배치 시작 여부와 무관하게 진행 창을 여는지 검증"""
        callbacks = make_menu_callbacks()
        self.coordinator.attach_menu(
            callbacks, get_report=lambda: self.report, open_settings=self._open_settings, on_changed=self._on_changed
        )
        assert callbacks.on_start_encode is not None
        self.assertFalse(self.coordinator.has_encode_batch())
        self._start_with_views()
        self.assertTrue(self.coordinator.has_encode_batch())
        window = _find_progress_window()
        assert window is not None
        window.hide()
        callbacks.on_start_encode()
        self.assertTrue(window.isVisible())

    def test_menu_callbacks_are_connected_to_the_coordinator(self) -> None:
        """메뉴 연결이 시작, 설정 콜백과 상태 조회 함수를 소유자에 묶는지 검증"""
        callbacks = make_menu_callbacks()
        self.coordinator.attach_menu(
            callbacks, get_report=lambda: self.report, open_settings=self._open_settings, on_changed=self._on_changed
        )
        assert callbacks.on_start_encode is not None
        assert callbacks.on_open_encode_settings is not None
        assert callbacks.get_encode_state is not None
        callbacks.on_open_encode_settings()
        self.assertEqual(self.opened_settings, 1)
        self.assertTrue(callbacks.get_encode_state().enabled)

    def test_batch_finish_reports_the_state_change_to_the_menu(self) -> None:
        """배치가 끝나 종료 항목이 오면 시작 항목 상태 갱신을 알리는지 검증"""
        self._events().batch_finished.emit(None)
        self.assertEqual(self.changed_count, 1)

    def test_batch_finished_hook_runs_after_the_batch_state_is_cleared(self) -> None:
        """배치 완료 훅은 상태 정리가 끝난 뒤 한 번 불리고 실행 중 여부는 이미 거짓인지 검증"""
        calls: list[object] = []

        def record(finished: object) -> None:
            calls.append((finished, self.coordinator.is_running))

        self.coordinator.attach_batch_finished(record)
        self._events().batch_finished.emit(None)
        self.assertEqual(calls, [(None, False)])

    def test_close_shuts_down_the_controller_and_releases_stores(self) -> None:
        """창 종료 때 실행 컨트롤러를 정리하고 이력과 분석 DB 연결을 닫는지 검증"""
        with mock.patch.object(EncodeController, "shutdown") as shutdown:
            self.coordinator.close()
        shutdown.assert_called_once()

    def test_close_hides_the_independent_progress_window_so_the_app_can_exit(self) -> None:
        """메인 창의 자식이 아닌 진행 창이 떠 있어도 종료 때 숨겨서 앱이 끝날 수 있게 함"""
        self.coordinator.open_progress_window()
        window = _find_progress_window()
        assert window is not None
        self.assertTrue(window.isVisible())
        self.coordinator.close()
        self.assertFalse(window.isVisible())

    def test_idle_close_hides_the_progress_window_without_asking(self) -> None:
        """배치가 없을 때 메인 창 닫기 요청은 확인 없이 바로 닫고, 떠 있던 인코딩 창도 함께 숨김"""
        self.coordinator.open_progress_window()
        window = _find_progress_window()
        assert window is not None
        event = self._close_event()
        self.assertTrue(window.isVisible())
        with mock.patch.object(coordinator_module, "ask_close") as ask:
            self.assertTrue(self.coordinator.can_close(event))
            ask.assert_not_called()
        self.coordinator.close()
        self.assertFalse(window.isVisible())
        self.assertTrue(window.isHidden())

    def test_chip_status_reports_running_and_paused_from_book_and_controller(self) -> None:
        """칩 상태가 실행 여부와 일시중지에 따라 running, paused, finished로 바뀌는지 검증"""
        self._start_with_views()
        path = resolve_source_filepath(self.root, "a.mp4")
        with mock.patch.object(EncodeController, "is_running", new_callable=mock.PropertyMock) as running:
            running.return_value = True
            self.assertEqual(self.coordinator.chip_status().state, CHIP_STATE_RUNNING)
            self._events().pause_changed.emit(True)
            self.assertEqual(self.coordinator.chip_status().state, CHIP_STATE_PAUSED)
        self.assertEqual(self.coordinator.chip_status().state, CHIP_STATE_FINISHED)
        self.assertEqual(self.coordinator.book.state_of(path), EncodeState.PENDING)

    def test_window_title_gets_the_percent_prefix_while_running_and_restores(self) -> None:
        """진행 중에는 창 제목 앞에 퍼센트가 붙고, 완료 뒤에는 기본 제목으로 돌아오는지 검증"""
        self.parent.setWindowTitle("기본 제목")
        self._start_with_views()
        path = resolve_source_filepath(self.root, "a.mp4")
        with mock.patch.object(EncodeController, "is_running", new_callable=mock.PropertyMock) as running:
            running.return_value = True
            self._events().event_received.emit(EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.DONE))
            self.assertEqual(self.parent.windowTitle(), "[100%] 기본 제목")
        self._events().event_received.emit(EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.FAILED))
        self.assertEqual(self.parent.windowTitle(), "기본 제목")

    def test_header_button_status_follows_the_batch(self) -> None:
        """헤더 인코딩 버튼의 상태가 배치 상태와 함께 켜지고 꺼지는지 검증"""
        header = mock.Mock(spec=HeaderBar)
        self.coordinator.attach_menu(
            make_menu_callbacks(),
            get_report=lambda: self.report,
            open_settings=self._open_settings,
            on_changed=self._on_changed,
            header_bar=header,
        )
        self._start_with_views()
        with mock.patch.object(EncodeController, "is_running", new_callable=mock.PropertyMock) as running:
            running.return_value = True
            self._events().pause_changed.emit(False)
            status = header.set_encode_status.call_args.args[0]
            self.assertEqual(status.state, CHIP_STATE_RUNNING)
        self._events().pause_changed.emit(False)
        status = header.set_encode_status.call_args.args[0]
        self.assertNotEqual(status.state, CHIP_STATE_RUNNING)

    def test_start_state_feeds_the_target_count_to_the_header_badge(self) -> None:
        """시작 항목 상태를 계산할 때 그 계산에 쓴 대상 수를 시작 항목 상태 계산 뒤 헤더 배지로 넘기는지 검증"""
        header = mock.Mock(spec=HeaderBar)
        self.coordinator.attach_menu(
            make_menu_callbacks(),
            get_report=lambda: self.report,
            open_settings=self._open_settings,
            on_changed=self._on_changed,
            header_bar=header,
        )
        order: list[str] = []
        original_check = EncodeStartPlanner.check
        header.set_encode_target_count.side_effect = lambda _count: order.append("badge")

        def tracked_check(
            planner: EncodeStartPlanner,
            encode_running: bool,
            has_batch: bool,
            *,
            on_target_count: Callable[[int], None] | None = None,
        ) -> tuple[Any, int]:
            order.append("check")
            return original_check(
                planner, encode_running, has_batch, on_target_count=on_target_count
            )

        with mock.patch.object(EncodeStartPlanner, "check", tracked_check):
            self.coordinator.start_state()
        expected = header.set_encode_target_count.call_args.args[0]
        self.assertEqual(expected, 1)
        header.set_encode_target_count.assert_called_with(expected)
        self.assertEqual(order, ["check", "badge"])

    def test_header_badge_gets_the_new_target_count_when_the_encoder_trial_raises(self) -> None:
        """인코더 시험이 예외를 내도 계산한 대상 수를 헤더 배지에 넘기는지 검증"""
        header = mock.Mock(spec=HeaderBar)
        self.coordinator.attach_menu(
            make_menu_callbacks(),
            get_report=lambda: self.report,
            open_settings=self._open_settings,
            on_changed=self._on_changed,
            header_bar=header,
        )
        header.set_encode_target_count.reset_mock()
        self.report = _report(
            self.root,
            [make_eval(make_video(filename="a.mp4")), make_eval(make_video(filename="b.mp4"))],
        )
        with (
            mock.patch.object(planner_module, "check_encoder", side_effect=RuntimeError("시험 실패")),
            self.assertRaises(RuntimeError),
        ):
            self.coordinator.start_state()
        header.set_encode_target_count.assert_called_once_with(2)

    def _start_with_views(self) -> tuple[mock.Mock, mock.Mock, str]:
        """배치를 시작하고 표와 하단 칩 함수를 연결한 뒤 대상 경로를 돌려줌"""
        book_sink = mock.Mock()
        status_sink = mock.Mock()
        self.coordinator.attach_view(book_sink, status_sink)
        path = resolve_source_filepath(self.root, "a.mp4")
        self.coordinator.start_from_menu()
        window = _find_progress_window()
        assert window is not None
        with mock.patch.object(EncodeController, "start", return_value=1):
            window._start_new_batch()
        return book_sink, status_sink, path

    def test_accepted_start_marks_targets_pending_and_shows_the_chip(self) -> None:
        """시작하면 대상 항목을 대기로 두고 표와 하단 칩에 상태를 넘기는지 검증"""
        book_sink, status_sink, path = self._start_with_views()
        self.assertEqual(self.coordinator.book.state_of(path), EncodeState.PENDING)
        book_sink.assert_called_with(self.coordinator.book)
        status = status_sink.call_args.args[0]
        self.assertEqual(status.state, CHIP_STATE_FINISHED)
        self.assertEqual((status.done, status.total, status.percent), (0, 1, 0))

    def test_state_event_updates_the_book_and_the_chip(self) -> None:
        """상태 이벤트가 항목 상태와 처리 수, 하단 칩 상태를 갱신하고 진행 이벤트는 상태를 바꾸지 않는지 검증"""
        _book_sink, status_sink, path = self._start_with_views()
        self._events().event_received.emit(EncodeEvent(EVENT_PROGRESS, 1, path))
        self.assertEqual(self.coordinator.book.state_of(path), EncodeState.PENDING)
        self._events().event_received.emit(EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.DONE))
        self.assertEqual(self.coordinator.book.state_of(path), EncodeState.DONE)
        status = status_sink.call_args.args[0]
        self.assertEqual((status.done, status.total, status.percent), (1, 1, 100))

    def test_done_event_hands_the_output_path_and_size_to_the_progress_window(self) -> None:
        """완료 이벤트가 이력 행을 한 번 읽어 결과 경로와 원본, 결과 크기를 진행 창에 넘기는지 검증"""
        _book_sink, _summary_sink, path = self._start_with_views()
        output = os.path.join(self.root, "out", "a.mp4")
        row = ItemRow(
            batch_id=1,
            source_path=path,
            source_size=2000,
            source_mtime_ns=1,
            plan_json=job_to_json(_plan_job(path)),
            state=EncodeState.DONE,
            reason="",
            part_path=None,
            output_path=output,
            archive_path=None,
            started_at=None,
            ended_at=None,
            output_size=800,
            decode_retry=False,
            stderr_tail="",
        )
        with (
            mock.patch.object(EncodeHistory, "get_item", return_value=row),
            mock.patch.object(EncodeProgressWindow, "set_result") as set_result,
        ):
            self._events().event_received.emit(EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.DONE))
        result = set_result.call_args.args[0]
        self.assertEqual((result.source_bytes, result.output_bytes, result.output_path), (2000, 800, output))
        self.assertIsNone(result.expected_delta_mb)

    def test_progress_window_main_table_action_uses_the_attached_host_and_refresh_counts(self) -> None:
        """진행 창의 표 아이콘 동작이 연결한 표 호스트와 개수 갱신 함수로 메인 표 임시 보기를 여는지 검증"""
        host = mock.Mock()
        refresh = mock.Mock()
        self.coordinator.attach_view(mock.Mock(), mock.Mock(), host=host, refresh_counts=refresh)
        self.coordinator.book.start([resolve_source_filepath(self.root, "a.mp4")])
        self.coordinator.open_progress_window()
        window = self._window()
        with mock.patch.object(wiring_module, "BatchViewCoordinator") as view_class:
            window._show_in_table_requested()
        view_class.assert_called_once_with(self.parent, host, self.session, refresh)
        view_class.return_value.show.assert_called_once_with(self.coordinator.book)

    def test_open_progress_window_shows_it_and_item_pause_reaches_the_book(self) -> None:
        """진행 창을 열면 보이고, 항목 일시중지 신호가 상태 저장소의 진행 중 표기에 반영되는지 검증"""
        _book_sink, _summary_sink, path = self._start_with_views()
        self.coordinator.open_progress_window()
        window = _find_progress_window()
        self.assertIsNotNone(window)
        self.assertTrue(window is not None and window.isVisible())
        self._events().event_received.emit(EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.RUNNING))
        self._events().item_pause_changed.emit(path, True)
        self.assertTrue(self.coordinator.book.is_item_paused(path))
        self.assertEqual(self.coordinator.book.label_of(path), "진행 중 (일시중지)")

    def test_pause_change_is_shown_on_running_items_and_cleared_when_the_batch_ends(self) -> None:
        """일시중지 전환이 진행 중 항목에 표시되고, 배치가 끝나면 일시중지가 풀리는지 검증"""
        book_sink, _summary_sink, path = self._start_with_views()
        self._events().event_received.emit(EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.RUNNING))
        self._events().pause_changed.emit(True)
        self.assertEqual(self.coordinator.book.label_of(path), "진행 중 (일시중지)")
        book_sink.assert_called_with(self.coordinator.book)
        self._events().batch_finished.emit(None)
        self.assertEqual(self.coordinator.book.label_of(path), "진행 중")
        self.assertFalse(self.coordinator.book.paused)

    def test_state_event_is_logged_with_file_name_label_and_reason(self) -> None:
        """상태 이벤트가 파일 이름, 상태 표기, 결과 사유와 함께 INFO 로그로 남는지 검증"""
        _book_sink, _summary_sink, path = self._start_with_views()
        with self.assertLogs(tracker_module.logger, level="INFO") as logs:
            self._events().event_received.emit(
                EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.DISCARDED, reason="결과가 원본보다 큼")
            )
        self.assertEqual(
            logs.output,
            ["INFO:src.gui.controllers.encode_run_tracker:인코딩 상태: a.mp4, 결과 폐기, 사유: 결과가 원본보다 큼"],
        )

    def test_batch_start_and_end_are_logged_with_target_and_processed_counts(self) -> None:
        """배치 시작은 대상 수, 종료는 처리 수를 INFO 로그로 남기는지 검증"""
        with self.assertLogs(coordinator_module.logger, level="INFO") as start_logs:
            _book_sink, _summary_sink, path = self._start_with_views()
        with self.assertLogs(tracker_module.logger, level="INFO") as end_logs:
            self._events().event_received.emit(EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.DONE))
            self._events().batch_finished.emit(None)
        self.assertIn("INFO:src.gui.controllers.encode_coordinator:인코딩 배치 시작: 대상 1개", start_logs.output)
        self.assertEqual(end_logs.output[-1], "INFO:src.gui.controllers.encode_run_tracker:인코딩 배치 종료: 1/1개 처리")

    def _close_event(self) -> QCloseEvent:
        return QCloseEvent()

    def _window(self) -> EncodeProgressWindow:
        window = _find_progress_window()
        if window is None:
            self.fail("진행 창이 아직 만들어지지 않았습니다")
        return window

    def test_closing_when_nothing_runs_closes_at_once(self) -> None:
        """인코딩 중이 아니면 확인 없이 바로 닫을 수 있는지 검증"""
        event = self._close_event()
        self.assertTrue(self.coordinator.can_close(event))
        self.assertEqual(self.ready_to_close, 0)

    def test_immediate_choice_cancels_the_batch_and_closes_when_it_ends(self) -> None:
        """즉시 중지 후 종료는 전체 중지를 부르고, 배치가 끝난 뒤에야 닫기를 다시 요청하는지 검증"""
        event = self._close_event()
        with (
            mock.patch.object(EncodeController, "is_running", new_callable=mock.PropertyMock, return_value=True),
            mock.patch.object(coordinator_module, "ask_close", return_value=CloseChoice.IMMEDIATE),
            mock.patch.object(EncodeController, "cancel_all") as cancel_all,
        ):
            self.assertFalse(self.coordinator.can_close(event))
            self.assertFalse(event.isAccepted())
            cancel_all.assert_called_once()
            self.assertEqual(self.ready_to_close, 0)
            with mock.patch.object(EncodeController, "is_running", new_callable=mock.PropertyMock, return_value=False):
                self._events().batch_finished.emit(None)
        self.assertEqual(self.ready_to_close, 1)

    def test_keep_choice_ignores_the_close_and_asks_again_next_time(self) -> None:
        """계속을 고르면 아무 것도 바꾸지 않고 닫기를 무시하며, 다음 닫기에서 다시 묻는지 검증"""
        with (
            mock.patch.object(EncodeController, "is_running", new_callable=mock.PropertyMock, return_value=True),
            mock.patch.object(coordinator_module, "ask_close", return_value=CloseChoice.KEEP) as ask,
            mock.patch.object(EncodeController, "cancel_all") as cancel_all,
            mock.patch.object(EncodeController, "request_stop_after_current") as stop_after,
        ):
            self.assertFalse(self.coordinator.can_close(self._close_event()))
            self.assertFalse(self.coordinator.can_close(self._close_event()))
            self.assertEqual(ask.call_count, 2)
            cancel_all.assert_not_called()
            stop_after.assert_not_called()

    def test_after_current_choice_reserves_the_stop_and_waits_without_asking_again(self) -> None:
        """현재 영상 후 중지하고 종료는 예약하고 진행 창에 배너를 띄우며, 예약 뒤에는 다시 묻지 않는지 검증"""
        with (
            mock.patch.object(EncodeController, "is_running", new_callable=mock.PropertyMock, return_value=True),
            mock.patch.object(coordinator_module, "ask_close", return_value=CloseChoice.AFTER_CURRENT) as ask,
            mock.patch.object(EncodeController, "request_stop_after_current") as stop_after,
        ):
            self.assertFalse(self.coordinator.can_close(self._close_event()))
            stop_after.assert_called_once()
            self.assertFalse(self._window().isHidden())
            self.assertFalse(self._window()._banner.isHidden())
            self.assertFalse(self.coordinator.can_close(self._close_event()))
            ask.assert_called_once()

    def test_cancelling_the_reservation_restores_the_stop_after_state_and_hides_the_banner(self) -> None:
        """종료 예약 취소는 현재 영상 후 중지를 풀고 배너를 숨기며, 배치는 닫히지 않고 계속되는지 검증"""
        with (
            mock.patch.object(EncodeController, "is_running", new_callable=mock.PropertyMock, return_value=True),
            mock.patch.object(coordinator_module, "ask_close", return_value=CloseChoice.AFTER_CURRENT),
            mock.patch.object(EncodeController, "request_stop_after_current"),
            mock.patch.object(EncodeController, "cancel_stop_after_current") as cancel_stop,
        ):
            self.coordinator.can_close(self._close_event())
            self._window().close_cancel_requested.emit()
        cancel_stop.assert_called_once()
        self.assertTrue(self._window()._banner.isHidden())
        self.assertEqual(self.ready_to_close, 0)

    def test_is_busy_includes_a_running_replace_retry_worker(self) -> None:
        """배치가 없어도 교체 대기 재시도가 돌면 is_busy만 참이고 is_running은 거짓인지 검증"""
        gate = threading.Event()
        runner = _BlockingRetryRunner(gate)
        self.controller._make_runner = lambda _settings, _sink: cast("ControllableRunner", runner)
        try:
            self.assertTrue(
                self.controller.retry_replace(1, EncodeSettings.from_config(self.config), "a.mp4")
            )
            self.assertFalse(self.coordinator.is_running)
            self.assertTrue(self.coordinator.is_busy)
        finally:
            gate.set()
            self.controller.shutdown()
        self.assertFalse(self.coordinator.is_busy)

    def test_close_waits_for_a_replace_retry_before_closing_the_databases(self) -> None:
        """교체 대기 재시도가 남은 채 창을 닫으면, 그 워커가 끝날 때까지 이력과 분석 DB를 닫지 않음"""
        gate = threading.Event()
        runner = _BlockingRetryRunner(gate)
        self.controller._make_runner = lambda _settings, _sink: cast("ControllableRunner", runner)
        self.assertTrue(
            self.controller.retry_replace(1, EncodeSettings.from_config(self.config), "a.mp4")
        )
        self.assertFalse(self.coordinator.is_running)
        result_worker = self.controller._result_worker
        self.assertIsNotNone(result_worker)
        closes: list[str] = []
        with (
            mock.patch.object(self.history, "close", side_effect=lambda: closes.append("history")),
            mock.patch.object(self.store, "close", side_effect=lambda: closes.append("store")),
        ):
            closer = threading.Thread(target=self.coordinator.close)
            closer.start()
            _process_events(0.05)
            self.assertEqual(closes, [])
            self.assertTrue(closer.is_alive())
            self.assertTrue(result_worker is not None and result_worker.isRunning())
            gate.set()
            closer.join(_WAIT_SEC)
        self.assertFalse(closer.is_alive())
        self.assertEqual(closes, ["history", "store"])
        self.assertEqual(runner.retried, [(1, "a.mp4")])

    def test_normal_finish_hands_the_batch_action_to_the_completion_flow(self) -> None:
        """정상 종료한 배치의 완료 후 동작을 카운트다운 흐름에 넘김"""
        self.config.execution.after_complete = "sleep"
        self._start_with_views()
        with (
            mock.patch.object(EncodeController, "interrupted", new_callable=mock.PropertyMock, return_value=False),
            mock.patch.object(CompletionFlow, "start") as start,
        ):
            self._events().batch_finished.emit(BatchFinished(batch_id=1, error=""))
        start.assert_called_once_with("sleep")

    def test_interrupted_or_failed_batches_start_no_completion_action(self) -> None:
        """즉시 중지나 현재 영상 후 중지, 실행 오류로 끝난 배치는 완료 후 동작을 실행하지 않음"""
        self.config.execution.after_complete = "shutdown"
        self._start_with_views()
        with mock.patch.object(CompletionFlow, "start") as start:
            with mock.patch.object(EncodeController, "interrupted", new_callable=mock.PropertyMock, return_value=True):
                self._events().batch_finished.emit(BatchFinished(batch_id=1, error=""))
            with mock.patch.object(EncodeController, "interrupted", new_callable=mock.PropertyMock, return_value=False):
                self._events().batch_finished.emit(BatchFinished(batch_id=1, error="boom"))
        start.assert_not_called()

    def test_long_pause_event_writes_one_work_log_line_with_the_file_name(self) -> None:
        """장시간 일시중지 이벤트는 작업 기록에 파일 이름과 상수에서 조립한 기준 시간 안내를 한 줄 남김"""
        self._start_with_views()
        path = resolve_source_filepath(self.root, "a.mp4")
        with self.assertLogs(tracker_module.logger, level="INFO") as logs:
            self._events().event_received.emit(EncodeEvent(EVENT_LONG_PAUSE, 1, path))
        self.assertEqual(len(logs.output), 1)
        self.assertIn(
            f"인코딩 장시간 일시중지: a.mp4, {tracker_module.LONG_PAUSE_MINUTES}분을 넘게 멈춰 있습니다.",
            logs.output[0],
        )

    def test_retry_without_a_batch_does_nothing_and_forfeit_needs_confirmation(self) -> None:
        """배치가 없으면 재시도와 포기 모두 아무 일도 하지 않고, 포기는 확인 창을 거쳐야 함"""
        path = resolve_source_filepath(self.root, "a.mp4")
        with (
            mock.patch.object(EncodeController, "retry_replace") as retry,
            mock.patch.object(item_actions_module, "ask_forfeit") as ask,
        ):
            self.items.retry_replace(path)
            self.items.forfeit_replace(path)
            retry.assert_not_called()
            ask.assert_not_called()
        self._start_with_views()
        with (
            mock.patch.object(item_actions_module, "ask_forfeit", return_value=False) as ask,
            mock.patch.object(EncodeController, "forfeit_replace") as forfeit,
        ):
            self.items.forfeit_replace(path)
            ask.assert_called_once()
            forfeit.assert_not_called()

    def test_busy_retry_and_forfeit_tell_the_user_the_row_is_already_busy(self) -> None:
        """같은 행의 다른 동작이나 마무리 때문에 재시도와 포기를 받지 못하면 그 사실을 안내"""
        self._start_with_views()
        path = resolve_source_filepath(self.root, "a.mp4")
        with (
            mock.patch.object(EncodeController, "retry_replace", return_value=False),
            mock.patch.object(EncodeController, "forfeit_replace", return_value=False),
            mock.patch.object(item_actions_module, "ask_forfeit", return_value=True),
            mock.patch.object(item_actions_module.QMessageBox, "information") as notice,
        ):
            self.items.retry_replace(path)
            self.items.forfeit_replace(path)
        self.assertEqual(notice.call_count, 2)
        self.assertIn(item_actions_module.RETRY_BUSY_TEXT, notice.call_args_list[0].args)

    def test_discard_replace_needs_confirmation_and_submits_without_waiting_for_refresh(self) -> None:
        """폐기는 확인 창을 거쳐야 하고, 접수만 하며 행 갱신은 결과 신호가 맡음"""
        self._start_with_views()
        path = resolve_source_filepath(self.root, "a.mp4")
        with (
            mock.patch.object(item_actions_module, "ask_discard_replace", return_value=False) as ask,
            mock.patch.object(EncodeController, "discard_replace") as discard,
        ):
            self.items.discard_replace(path)
            ask.assert_called_once()
            discard.assert_not_called()
        with (
            mock.patch.object(item_actions_module, "ask_discard_replace", return_value=True),
            mock.patch.object(EncodeController, "discard_replace", return_value=(True, "")) as discard,
            mock.patch.object(EncodeProgressWindow, "refresh_rows") as refresh,
        ):
            self.items.discard_replace(path)
        discard.assert_called_once()
        refresh.assert_not_called()

    def test_failed_discard_notice_arrives_through_the_result_action_signal(self) -> None:
        """결과 워커가 임시 파일 삭제 실패를 알리면 진행 창 안내 창으로 사유를 보여 줌"""
        _book_sink, _status_sink, path = self._start_with_views()
        row = mock.Mock(
            state=EncodeState.REPLACE_PENDING,
            source_path=path,
            reason="",
            part_path=None,
            output_path=None,
            output_size=None,
            archive_path=None,
            plan_json=job_to_json(_plan_job(path)),
            source_size=2000,
            decode_retry=False,
        )
        with (
            mock.patch.object(self.history, "get_item", return_value=row),
            mock.patch.object(EncodeProgressWindow, "refresh_rows"),
            mock.patch.object(item_actions_module.QMessageBox, "information") as notice,
        ):
            self._events().result_action_finished.emit(
                ResultActionCompletion(
                    ResultAction.DISCARD,
                    1,
                    path,
                    failure="임시 결과 파일을 삭제하지 못했습니다: 공유 위반",
                )
            )
        self.assertIn("공유 위반", notice.call_args.args[2])

    def test_failed_designate_notice_shows_failure_text_and_reason_and_refreshes_rows(self) -> None:
        """그대로 교체가 파일 이동에 실패하면 실패 문구와 사유를 안내하고 진행 창 행을 갱신"""
        _book_sink, _status_sink, path = self._start_with_views()
        reason = "교체 대기: 공유 위반"
        row = mock.Mock(
            state=EncodeState.REPLACE_PENDING,
            source_path=path,
            reason=reason,
            part_path=None,
            output_path=None,
            output_size=None,
            archive_path=None,
            plan_json=job_to_json(_plan_job(path)),
            source_size=2000,
            decode_retry=False,
        )
        with (
            mock.patch.object(self.history, "get_item", return_value=row),
            mock.patch.object(EncodeProgressWindow, "refresh_rows") as refresh,
            mock.patch.object(item_actions_module.QMessageBox, "information") as notice,
        ):
            self._events().result_action_finished.emit(
                ResultActionCompletion(
                    ResultAction.DESIGNATE, 1, path, failure=replace_failed_text(reason)
                )
            )
        refresh.assert_called_once()
        text = notice.call_args.args[2]
        self.assertIn(REPLACE_FAILED_TEXT, text)
        self.assertIn(reason, text)

    def test_replace_designated_needs_confirmation_and_submits_without_waiting_for_refresh(self) -> None:
        """그대로 교체는 그대로 교체 확인 창을 거쳐 접수하고, 행 갱신은 결과 신호가 맡음"""
        self._start_with_views()
        path = resolve_source_filepath(self.root, "a.mp4")
        with (
            mock.patch.object(
                item_actions_module, "ask_replace_designated", return_value=False
            ) as ask,
            mock.patch.object(EncodeController, "replace_designated") as replace,
        ):
            self.items.replace_designated(path)
            ask.assert_called_once()
            replace.assert_not_called()
        with (
            mock.patch.object(
                item_actions_module, "ask_replace_designated", return_value=True
            ),
            mock.patch.object(EncodeController, "replace_designated", return_value=True) as replace,
            mock.patch.object(EncodeProgressWindow, "refresh_rows") as refresh,
        ):
            self.items.replace_designated(path)
        replace.assert_called_once()
        refresh.assert_not_called()

    def test_media_actions_open_or_preview_existing_files_and_warn_when_missing(self) -> None:
        """진행 창의 열기와 미리 보기는 파일이 있을 때만 실행하고, 없으면 안내"""
        existing = os.path.join(self.root, "present.mp4")
        with open(existing, "wb") as handle:
            handle.write(b"x")
        missing = os.path.join(self.root, "missing.mp4")
        with (
            mock.patch.object(item_actions_module.QMessageBox, "information") as notice,
            mock.patch("os.startfile", create=True) as start,
        ):
            self.items.open_file(existing)
            self.items.open_file(missing)
            self.items.preview_file(existing)
            self.items.preview_file(missing)
        start.assert_called_once_with(existing)
        self.preview.preview_path.assert_called_once_with(existing, owner=_find_progress_window())
        self.assertEqual(notice.call_count, 2)

    def test_compare_files_from_the_progress_window_passes_the_window_as_owner(self) -> None:
        """진행 창의 전후 비교 요청이 미리 보기 창의 소유자로 진행 창을 넘기는지 검증"""
        calls: list[tuple[str, object]] = []
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        coordinator = EncodeCoordinator(
            parent,
            self.session,
            lambda: self.busy,
            self.preview,
            self._on_ready_to_close,
            compare_files=_recording_opener(calls),
            manual_reload=cast("Any", self.reloader),
        )
        self.addCleanup(coordinator.close)
        coordinator.open_progress_window()
        self.created_actions[-1].compare_files("C:/work/a.mp4")
        self.assertEqual(calls, [("C:/work/a.mp4", _find_progress_window())])

    def test_compare_files_without_an_opener_does_nothing(self) -> None:
        """비교 열기 함수가 없으면 진행 창 비교 요청이 조용히 끝나는지 검증"""
        self.items.compare_files("C:/work/a.mp4")
        self.assertIsNone(_find_progress_window())

    def test_result_action_finished_signal_refreshes_the_affected_row(self) -> None:
        """결과 워커 동작이 끝나 신호를 보내면 영향 행을 다시 읽어 진행 창을 갱신"""
        _book_sink, _status_sink, path = self._start_with_views()
        row = mock.Mock(
            state=EncodeState.REPLACE_PENDING,
            source_path=path,
            reason="",
            part_path=None,
            output_path=None,
            output_size=None,
            archive_path=None,
            plan_json=job_to_json(_plan_job(path)),
            source_size=2000,
            decode_retry=False,
        )
        with (
            mock.patch.object(self.history, "get_item", return_value=row) as get_item,
            mock.patch.object(EncodeProgressWindow, "refresh_rows") as refresh,
        ):
            self._events().result_action_finished.emit(
                ResultActionCompletion(ResultAction.RETRY, 1, path, changed=True)
            )
        get_item.assert_any_call(1, path)
        refresh.assert_called_once()

    def test_confirmed_forfeit_submits_to_the_result_worker_without_immediate_refresh(self) -> None:
        """교체 포기를 확인하면 결과 워커에 접수하고 행 갱신은 완료 신호가 맡음"""
        self._start_with_views()
        path = resolve_source_filepath(self.root, "a.mp4")
        with (
            mock.patch.object(item_actions_module, "ask_forfeit", return_value=True),
            mock.patch.object(EncodeController, "forfeit_replace", return_value=True) as forfeit,
            mock.patch.object(EncodeProgressWindow, "refresh_rows") as refresh,
        ):
            self.items.forfeit_replace(path)
        forfeit.assert_called_once()
        refresh.assert_not_called()

    def _resumable_batch(self, root: str, name: str) -> int:
        """이어서 인코딩 대상 배치 하나를 기록 DB에 만듦"""
        source = os.path.join(root, name)
        settings_json = EncodeSettings.from_config(self.config).to_json()
        return self.history.create_batch(
            root, settings_json, [NewItem(source, 4, 1, job_to_json(_plan_job(source)))]
        )

    def test_resume_is_asked_once_per_batch_in_the_same_folder(self) -> None:
        """다른 폴더의 배치는 묻지 않고, 같은 폴더의 배치는 나중에를 골라도 같은 실행 안에서 다시 묻지 않음"""
        other = os.path.join(self.root, "other")
        os.makedirs(other)
        self._resumable_batch(self.root, "a.mp4")
        with mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.LATER) as ask:
            self.coordinator.check_resume(other)
            self.coordinator.check_resume(self.root)
            self.coordinator.check_resume(self.root)
        ask.assert_called_once()

    def test_several_open_batches_in_a_folder_prompt_only_once_per_run(self) -> None:
        """열린 배치가 여럿이어도 한 실행에서는 한 번만 묻고, 이어 하지 않음 뒤에도 다음 배치를 이어서 묻지 않음"""
        self._resumable_batch(self.root, "a.mp4")
        self._resumable_batch(self.root, "b.mp4")
        with mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.DISCARD) as ask:
            self.coordinator.check_resume(self.root)
        ask.assert_called_once()
        self.assertEqual(len(self.history.list_open_batches()), 1)

    def test_several_open_batches_in_a_folder_ask_about_the_most_recent_one(self) -> None:
        """열린 배치가 여럿이면 가장 최근 배치를 묻고, 그 배치를 이어 하지 않음으로 닫아도 같은 실행에서 다시 묻지 않음"""
        self._resumable_batch(self.root, "a.mp4")
        newest = self._resumable_batch(self.root, "b.mp4")
        with (
            mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.DISCARD) as ask,
            mock.patch.object(coordinator_module.LeftoverCleanup, "discard_batch") as discard,
        ):
            self.coordinator.check_resume(self.root)
            self.coordinator.check_resume(self.root)
        ask.assert_called_once()
        discard.assert_called_once_with(newest)

    def test_previous_discard_of_an_unchanged_source_is_not_a_target_again(self) -> None:
        """이전에 결과 폐기된 원본이 그대로면 인코딩 대상에서 빼고, 원본이 바뀌면 다시 대상으로 넣음"""
        source = os.path.join(self.root, "a.mp4")
        with open(source, "wb") as handle:
            handle.write(b"source")
        stat = os.stat(source)
        settings = EncodeSettings.from_config(self.session.state.to_classifier_config())
        plan = json.dumps({"quality": BASELINE_CQ_DEFAULT})
        batch_id = self.history.create_batch(
            self.root, settings.to_json(), [NewItem(source, stat.st_size, stat.st_mtime_ns, plan)]
        )
        self.history.update_item(batch_id, source, {"state": EncodeState.DISCARDED})
        self.assertFalse(self.coordinator.start_state().enabled)
        os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
        self.assertTrue(self.coordinator.start_state().enabled)

    def test_progress_window_is_an_independent_nonmodal_window_like_the_settings_dialog(self) -> None:
        """진행 창은 메인 창의 자식이 아닌 독립 창이고 비모달이어야 함. 설정 창과 같은 방식"""
        self.coordinator.open_progress_window()
        window = _find_progress_window()
        assert window is not None
        self.assertIsNone(window.parentWidget())
        self.assertEqual(window.windowModality(), Qt.WindowModality.NonModal)
        self.assertTrue(window.windowFlags() & Qt.WindowType.Window)

    def test_discarded_row_shows_its_estimate_and_size_in_the_result_list(self) -> None:
        """조기 중단으로 폐기된 항목은 기록된 추정 크기를 결과 목록의 크기 변화 칸에 씀"""
        batch_id = self._resumable_batch(self.root, "d.mp4")
        source = os.path.join(self.root, "d.mp4")
        self.coordinator.book.start([source])
        self.history.update_item(
            batch_id,
            source,
            {"state": EncodeState.DISCARDED, "reason": "진행 중 중단, 예상 크기가 원본보다 큼", "early_stop_estimate_bytes": 150},
        )
        self._events().event_received.emit(EncodeEvent(EVENT_STATE, batch_id, source, state=EncodeState.DISCARDED))
        window = _find_progress_window()
        assert window is not None
        results = window._results
        self.assertIn("추정", results.size_text(0))

    def test_discard_closes_the_batch_and_keeps_its_files(self) -> None:
        """이어 하지 않음을 고르면 배치를 닫고 목록에서 뺌"""
        self._resumable_batch(self.root, "b.mp4")
        with mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.DISCARD):
            self.coordinator.check_resume(self.root)
        self.assertEqual(self.history.list_open_batches(), [])

    def test_resume_hands_the_batch_to_the_controller_with_its_saved_settings(self) -> None:
        """이어서 인코딩을 고르면 저장된 설정으로 배치를 실행기에 넘기고 진행 창을 연다"""
        batch_id = self._resumable_batch(self.root, "c.mp4")
        with (
            mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.RESUME),
            mock.patch.object(EncodeController, "resume") as resume,
        ):
            self.coordinator.check_resume(self.root)
        resume.assert_called_once()
        self.assertEqual(resume.call_args.args[0], batch_id)
        self.assertEqual(resume.call_args.args[1].encoder, EncodeSettings.from_config(self.config).encoder)
        self.assertIsNotNone(_find_progress_window())

    def test_resume_registers_batch_identities_before_the_worker_starts_and_next_batch_releases_them(self) -> None:
        """앱을 새로 시작해 신원 표가 비어 있어도 작업 스레드 전에 이어서 배치 항목의 신원을 배치 번호와 함께 등록해 개별 제어 줄이 항목과 같은 내용 토큰을 쓰는지 검증"""
        folder = os.path.join(self.root, "sub")
        os.makedirs(folder)
        logicals = ["sub/one.mp4", "sub/two.mp4"]
        sources = [os.path.join(folder, name) for name in ("one.mp4", "two.mp4")]
        items: list[NewItem] = []
        for index, (source, logical) in enumerate(zip(sources, logicals, strict=True)):
            with open(source, "wb") as handle:
                handle.write(f"resume-bytes-{index}".encode())
            stat = os.stat(source)
            job = dataclasses.replace(
                _plan_job(source),
                filename=logical,
                source_size=stat.st_size,
                source_mtime_ns=stat.st_mtime_ns,
            )
            items.append(NewItem(source, stat.st_size, stat.st_mtime_ns, job_to_json(job)))
        settings = EncodeSettings.from_config(self.config)
        batch_id = self.history.create_batch(self.root, settings.to_json(), items)
        registry = TraceIdentityRegistry()
        tokens = TraceTokenRegistry()
        with (
            mock.patch.object(encode_trace, "_IDENTITIES", registry),
            mock.patch("src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", tokens),
            mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.RESUME),
            mock.patch.object(EncodeController, "resume") as resume,
            tempfile.TemporaryDirectory() as trace_dir,
        ):
            self.coordinator.check_resume(self.root)
            resume.assert_called_once()
            for source, logical in zip(sources, logicals, strict=True):
                self.assertEqual(identity_of(source), logical)
                self.assertIn(source, registry)
            session = install_encode_trace_log(trace_dir)
            try:
                expected: list[str] = []
                for source, logical in zip(sources, logicals, strict=True):
                    register_content_token(batch_id, source, logical, os.path.getsize(source))
                    token = trace_token_of(batch_id, logical)
                    assert token is not None
                    expected.append(token)
                control = BatchControl(
                    history=self.history,
                    settings=settings,
                    store=None,
                    cpu_count=1,
                    clock=time.monotonic,
                    emit=lambda _event: None,
                    update=lambda _batch_id, _source, _fields: None,
                    environment=lambda: "",
                    forget_analysis_row=lambda _job: None,
                )
                control._batch_id = batch_id
                control.pause_one(sources[0])
                control.cancel_one(sources[1])
                with open(session.path, encoding="utf-8") as handle:
                    lines = handle.read().splitlines()
                control_lines = [line for line in lines if "stage=control" in line]
                self.assertEqual(len(control_lines), 2)
                self.assertIn(f'v="{expected[0]}"', control_lines[0])
                self.assertIn("action=pause_one", control_lines[0])
                self.assertIn(f'v="{expected[1]}"', control_lines[1])
                self.assertIn("action=cancel_one", control_lines[1])
                trace_batch_start(
                    batch_id + 1,
                    encoder=settings.encoder,
                    workers=1,
                    speed_factor=settings.encode_speed_factor,
                    precise_mode=settings.precise_quality_mode,
                    vmaf_min=settings.roundtrip_vmaf_threshold,
                    ssim_min=settings.roundtrip_ssim_threshold,
                    delta_max=settings.protect_cq_delta_max,
                    budget_sec=settings.precise_tune_time_budget_sec,
                    early_margin=settings.early_stop_margin,
                    result_policy=settings.result_policy,
                    name_conflict=settings.name_conflict,
                    priority=settings.process_priority,
                    targets=0,
                    resumed=False,
                )
            finally:
                remove_encode_trace_log(session)
            for source in sources:
                self.assertNotIn(source, registry)
                self.assertEqual(identity_of(source), os.path.basename(source))

    def test_batch_info_values_are_pinned_for_new_and_resumed_batches(self) -> None:
        """새 배치와 이어서 인코딩한 배치가 진행 창에 같은 기준으로 계산한 배치 정보를 넘기는지 검증"""
        settings = EncodeSettings.from_config(self.config)
        workers = resolve_workers(settings, os.cpu_count() or 1)
        with (
            mock.patch.object(wiring_module, "EncodeProgressWindow") as window_class,
            mock.patch.object(EncodeController, "start", return_value=7),
        ):
            self.coordinator.start_from_menu()
            window_class.call_args.kwargs["start_requested"](frozenset())
            new_info = window_class.return_value.start_batch.call_args.args[1]
            batch_id = self._resumable_batch(self.root, "c.mp4")
            with (
                mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.RESUME),
                mock.patch.object(EncodeController, "resume"),
            ):
                self.coordinator.check_resume(self.root)
            resumed_info = window_class.return_value.start_batch.call_args.args[1]
        for info, expected_batch_id in ((new_info, 7), (resumed_info, batch_id)):
            with self.subTest(batch_id=expected_batch_id):
                self.assertEqual(info.total, 1)
                self.assertTrue(info.single_panel)
                self.assertEqual(info.encoder_label, encoder_specs.get_encode_codec_label(settings.encoder))
                self.assertEqual(info.batch_id, expected_batch_id)
                self.assertEqual(info.workers, workers)
                self.assertEqual(info.tune_budget_sec, settings.precise_tune_time_budget_sec)

    def test_resume_passes_the_stored_args_revision_and_skips_an_older_batch(self) -> None:
        """저장된 설정의 인자 판을 넘겨, 옛 판 배치의 대기 항목은 이어서 인코딩하지 않고 제외"""
        batch_id = self._resumable_batch(self.root, "old.mp4")
        with (
            mock.patch.object(encoder_specs, "ENCODE_ARGS_REVISION", 1),
            mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.RESUME) as ask,
            mock.patch.object(EncodeController, "resume"),
        ):
            self.coordinator.check_resume(self.root)
        count = ask.call_args.args[1]
        self.assertEqual((count.resumable, count.excluded), (0, 1))
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.SKIPPED)
        self.assertEqual(item.reason, RESUME_ARGS_CHANGED)

    def test_deferred_resume_skips_a_folder_that_the_user_already_left(self) -> None:
        """분석 중 미뤄 둔 이어서 인코딩 확인은 그사이 작업 폴더가 바뀌었으면 옛 폴더 배치를 묻지 않음"""
        self._resumable_batch(self.root, "a.mp4")
        other = os.path.join(self.root, "other")
        os.makedirs(other)
        self.busy = True
        self.session.load.current_root_dir.return_value = self.root
        deferred: list[Any] = []
        with (
            mock.patch.object(
                prompt_module,
                "call_later",
                side_effect=lambda _owner, _delay, callback: deferred.append(callback),
            ),
            mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.LATER) as ask,
        ):
            self.coordinator.check_resume(self.root)
            self.assertEqual(len(deferred), 1)
            self.busy = False
            self.session.load.current_root_dir.return_value = other
            deferred[0]()
            ask.assert_not_called()
            self.session.load.current_root_dir.return_value = self.root
            self.coordinator.check_resume(self.root)
        ask.assert_called_once()

    def test_resume_cleanup_choice_opens_the_cleanup_and_asks_the_same_batch_again(self) -> None:
        """이어서 인코딩 확인에서 정리를 고르면 정리 창을 연 뒤 같은 배치를 다시 묻는다"""
        self._resumable_batch(self.root, "f.mp4")
        with (
            mock.patch.object(prompt_module, "ask_resume", side_effect=[ResumeChoice.CLEANUP, ResumeChoice.LATER]) as ask,
            mock.patch.object(coordinator_module.LeftoverCleanup, "open") as opened,
        ):
            self.coordinator.check_resume(self.root)
        self.assertEqual(ask.call_count, 2)
        opened.assert_called_once()

    def test_trash_leftover_asks_only_for_part_left_rows_and_uses_the_planned_part(self) -> None:
        """임시 파일 때문에 실패한 행만 정리 흐름으로 넘기고, 그 행이 쓰려던 임시 파일 경로를 넘김"""
        planned = os.path.join(self.root, "_인코딩결과", "g.mp4")
        source = self._resume_with_row("g.mp4", {"state": EncodeState.FAILED, "reason": PART_LEFT, "output_path": planned})
        with mock.patch.object(coordinator_module.LeftoverCleanup, "trash_part") as trash:
            self.items.trash_leftover(source)
        trash.assert_called_once_with(planned + ".part")
        other = self._resume_with_row("h.mp4", {"state": EncodeState.FAILED, "reason": "다른 실패", "output_path": planned})
        with mock.patch.object(coordinator_module.LeftoverCleanup, "trash_part") as trash:
            self.items.trash_leftover(other)
        trash.assert_not_called()

    def _batch_at(self, root_spec: str, name: str) -> int:
        """여러 작업 폴더를 세미콜론으로 이은 배치를 기록 DB에 만듦. 항목 경로는 첫 폴더 아래"""
        first = root_spec.split(";")[0]
        source = os.path.join(first, name)
        settings_json = EncodeSettings.from_config(self.config).to_json()
        return self.history.create_batch(
            root_spec, settings_json, [NewItem(source, 4, 1, job_to_json(_plan_job(source)))]
        )

    def _resume_with_row(self, name: str, fields: dict[str, object]) -> str:
        """배치를 만들고 항목 행을 주어진 값으로 바꾼 뒤 이어서 인코딩으로 연다. 항목의 원본 경로를 돌려줌"""
        source = os.path.join(self.root, name)
        batch_id = self._resumable_batch(self.root, name)
        self.history.update_item(batch_id, source, fields)
        with (
            mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.RESUME),
            mock.patch.object(EncodeController, "resume"),
        ):
            self.coordinator.check_resume(self.root)
        return source

    def test_resume_into_a_fresh_book_fills_its_items_and_the_result_list(self) -> None:
        """앱을 새로 띄운 빈 상태 저장소에서 이어 하면 배치 항목이 대상 수와 상태에 들어가고, 교체 대기 행이 결과 목록에 나오는지 검증"""
        output = os.path.join(self.root, "_인코딩결과", "e.mp4")
        os.makedirs(os.path.dirname(output))
        with open(output + ".part", "wb") as handle:
            handle.write(b"partial")
        source = self._resume_with_row(
            "e.mp4",
            {"state": EncodeState.REPLACE_PENDING, "reason": "교체 실패", "part_path": output + ".part", "output_path": output, "output_size": 7},
        )
        self.assertEqual(self.coordinator.book.total(), 1)
        self.assertIs(self.coordinator.book.state_of(source), EncodeState.REPLACE_PENDING)
        window = _find_progress_window()
        assert window is not None
        self.assertEqual(window._results.row_count(), 1)

    def test_resume_asks_for_a_batch_whose_folders_all_lie_inside_a_wider_working_folder(self) -> None:
        """작업 폴더를 더 넓게 열어도 배치의 모든 폴더가 그 안에 있으면 같은 폴더로 보고 묻는지 검증"""
        first = os.path.join(self.root, "first")
        second = os.path.join(self.root, "second")
        self._batch_at(f"{first};{second}", "f.mp4")
        with mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.LATER) as ask:
            self.coordinator.check_resume(self.root)
        ask.assert_called_once()

    def test_unrecorded_parts_are_listed_from_every_folder_of_a_batch(self) -> None:
        """여러 폴더 배치의 기록 밖 임시 파일은 두 번째 폴더에 있어도 안내 목록에 들어가는지 검증"""
        first = os.path.join(self.root, "first")
        second = os.path.join(self.root, "second")
        os.makedirs(second)
        stray = os.path.join(second, "stray.mp4.part")
        upper = os.path.join(second, "upper.mp4.PART")
        for path in (stray, upper):
            with open(path, "wb") as handle:
                handle.write(b"x")
        self._batch_at(f"{first};{second}", "g.mp4")
        with mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.LATER) as ask:
            self.coordinator.check_resume(self.root)
        self.assertEqual(ask.call_args.args[2], sorted([stray, upper]))

    def test_reveal_leftover_selects_the_recorded_part_of_a_replace_pending_row(self) -> None:
        """교체 대기 행의 더블클릭은 원본이 아니라 그 결과 임시 파일을 탐색기에서 선택"""
        output = os.path.join(self.root, "_인코딩결과", "h.mp4")
        os.makedirs(os.path.dirname(output))
        source = self._resume_with_row(
            "h.mp4", {"state": EncodeState.REPLACE_PENDING, "reason": "교체 실패", "part_path": output + ".part", "output_path": output}
        )
        with mock.patch.object(item_actions_module, "reveal_path", return_value=True) as reveal:
            self.assertTrue(self.items.reveal_leftover(source))
        reveal.assert_called_once_with(output + ".part")

    def test_reveal_leftover_uses_the_planned_part_of_a_part_left_failure(self) -> None:
        """임시 파일 때문에 실패한 행은 기록된 결과 경로에 붙은 임시 파일을 선택"""
        planned = os.path.join(self.root, "_인코딩결과", "i.mp4")
        source = self._resume_with_row("i.mp4", {"state": EncodeState.FAILED, "reason": PART_LEFT, "output_path": planned})
        with mock.patch.object(item_actions_module, "reveal_path", return_value=True) as reveal:
            self.assertTrue(self.items.reveal_leftover(source))
        reveal.assert_called_once_with(planned + ".part")

    def test_reveal_leftover_is_false_for_done_rows_so_their_result_opens(self) -> None:
        """완료 행은 임시 파일이 없으므로 위치 선택을 하지 않고 거짓을 돌려줘 결과 파일 열기로 넘어감"""
        output = os.path.join(self.root, "_인코딩결과", "j.mp4")
        source = self._resume_with_row("j.mp4", {"state": EncodeState.DONE, "output_path": output, "part_path": None})
        with mock.patch.object(item_actions_module, "reveal_path") as reveal:
            self.assertFalse(self.items.reveal_leftover(source))
        reveal.assert_not_called()

    def test_reveal_leftover_says_the_file_is_missing_when_the_part_is_gone(self) -> None:
        """임시 파일이 이미 없으면 파일 없음 안내를 띄움"""
        output = os.path.join(self.root, "_인코딩결과", "k.mp4")
        source = self._resume_with_row("k.mp4", {"state": EncodeState.REPLACE_PENDING, "part_path": output + ".part", "output_path": output})
        with (
            mock.patch.object(item_actions_module, "reveal_path", return_value=False),
            mock.patch.object(item_actions_module.QMessageBox, "information") as notice,
        ):
            self.assertTrue(self.items.reveal_leftover(source))
        notice.assert_called_once()

    def _done_row(self, path: str, output: str) -> ItemRow:
        """완료 상태 이벤트가 결과로 읽을 이력 행 하나"""
        return ItemRow(
            batch_id=1,
            source_path=path,
            source_size=2000,
            source_mtime_ns=1,
            plan_json=job_to_json(_plan_job(path)),
            state=EncodeState.DONE,
            reason="",
            part_path=None,
            output_path=output,
            archive_path=None,
            started_at=None,
            ended_at=None,
            output_size=800,
            decode_retry=False,
            stderr_tail="",
        )

    def test_event_signal_updates_the_state_store_before_the_window_result(self) -> None:
        """이벤트 신호가 상태 저장소를 먼저 갱신하고 이력 행을 읽은 뒤 진행 창 결과를 넘기는지 검증"""
        _book_sink, _summary_sink, path = self._start_with_views()
        row = self._done_row(path, os.path.join(self.root, "out", "a.mp4"))
        order: list[str] = []
        book = self.coordinator.book
        original_apply = book.apply

        def record_apply(source: str, state: EncodeState, reason: str = "") -> None:
            order.append("state_store")
            original_apply(source, state, reason)

        def read_row(_batch_id: int, _source_path: str) -> ItemRow:
            order.append("history")
            return row

        def show_result(_result: object) -> None:
            order.append("window")

        with (
            mock.patch.object(book, "apply", side_effect=record_apply),
            mock.patch.object(EncodeHistory, "get_item", side_effect=read_row),
            mock.patch.object(EncodeProgressWindow, "set_result", side_effect=show_result),
        ):
            self._events().event_received.emit(
                EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.DONE)
            )
        self.assertEqual(order, ["state_store", "history", "window"])

    def test_reserved_close_asks_once_when_the_batch_finishes_and_skips_the_hook(self) -> None:
        """종료를 예약하면 배치 종료 신호가 닫기 요청을 한 번만 보내고, 끝난 배치 훅은 부르지 않는지 검증"""
        finished_calls: list[object] = []
        self.coordinator.attach_batch_finished(finished_calls.append)
        with (
            mock.patch.object(EncodeController, "is_running", new_callable=mock.PropertyMock, return_value=True),
            mock.patch.object(coordinator_module, "ask_close", return_value=CloseChoice.AFTER_CURRENT),
            mock.patch.object(EncodeController, "request_stop_after_current"),
        ):
            self.assertFalse(self.coordinator.can_close(self._close_event()))
            self.assertEqual(self.ready_to_close, 0)
            self._events().batch_finished.emit(BatchFinished(batch_id=1, error=""))
            self.assertEqual(self.ready_to_close, 1)
        self.assertEqual(self.ready_to_close, 1)
        self.assertEqual(finished_calls, [])


    def test_done_event_from_the_signal_records_a_result_and_one_reload_request(self) -> None:
        """완료 상태 이벤트가 이력 행을 한 번 읽어 결과를 기록하고 지정 맵 재읽기를 한 번 요청하는지 검증"""
        _book_sink, _summary_sink, path = self._start_with_views()
        row = self._done_row(path, os.path.join(self.root, "out", "a.mp4"))
        with (
            mock.patch.object(EncodeHistory, "get_item", return_value=row) as get_item,
            mock.patch.object(EncodeProgressWindow, "set_result") as set_result,
        ):
            self._events().event_received.emit(
                EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.DONE)
            )
        self.assertEqual(self.reloader.requests, 1)
        self.assertEqual(get_item.call_count, 1)
        set_result.assert_called_once()

    def test_deferred_resume_check_is_owned_by_the_main_window(self) -> None:
        """분석이 바쁠 때 미룬 이어서 인코딩 확인의 지연 호출 소유자가 메인 창인지 검증"""
        self.busy = True
        scheduled: list[tuple[object, int]] = []
        with mock.patch.object(
            prompt_module,
            "call_later",
            side_effect=lambda owner, delay, _callback: scheduled.append((owner, delay)),
        ):
            self.coordinator.check_resume(self.root)
        self.assertEqual(len(scheduled), 1)
        owner, delay = scheduled[0]
        self.assertIs(owner, self.parent)
        self.assertIsNot(owner, self.coordinator)
        self.assertEqual(delay, prompt_module.RESUME_RETRY_MS)


if __name__ == "__main__":
    unittest.main(verbosity=2)

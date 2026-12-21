"""메인 창의 작은 동작 함수(검색 포커스, 폴더 추가, 미리 보기 설정 반영, 작업 취소, CSV 내보내기, 예상 문구)를 검증"""

import contextlib
import logging
import os
import tempfile
import threading
import unittest
from collections.abc import Generator
from contextlib import ExitStack
from dataclasses import fields
from typing import Any
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QCloseEvent, QKeyEvent
from PyQt6.QtWidgets import QApplication

from src.core.config import ClassifierConfig
from src.core.logging_setup import APP_LOGGER_NAME
from src.core.models import SummaryReport
from src.gui import main_window as main_window_module
from src.gui import window_composition as window_composition_module
from src.gui.controllers.dialog_coordinator import DialogCoordinator
from src.gui.controllers.encode_coordinator import EncodeCoordinator
from src.gui.controllers.external_resync import ExternalResyncCoordinator
from src.gui.controllers.frame_analysis_controller import FrameAnalysisController
from src.gui.controllers.frame_compare_controller import FrameCompareController
from src.gui.controllers.report_evaluator import ReportEvaluator
from src.gui.controllers.restore_flow import RestoreFlow
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.controllers.session_persistence import SessionPersistence
from src.gui.controllers.session_reevaluation import CachedReevaluation
from src.gui.controllers.shortcuts_controller import ShortcutsController
from src.gui.controllers.task_runner import TaskRunner
from src.gui.dialogs.log_dialog import LogTab
from src.gui.logging_bridge import GuiLogBridge
from src.gui.main_window import MainWindow
from src.gui.preview.preview_controller import PreviewController
from src.gui.settings.settings_dialog import SettingsDialog
from src.gui.table.table_context_menu import apply_scale_algorithm
from src.gui.table.table_model import VideoTableModel
from src.gui.table.table_tooltips import scale_override_for
from src.gui.window_composition import WindowCallbackBindings, build_window_callbacks
from src.gui.window_layout import MainWindowCallbacks
from src.service.analysis_store import AnalysisStore
from src.service.session import ClassifierSession
from tests._factories import make_report
from tests._gui_helpers import GuiTestCase, isolate_app_state

_APP = QApplication.instance() or QApplication([])
_WAIT_SEC: float = 5.0
_RELEASE_DELAY_SEC: float = 0.05


class MainWindowActionTests(GuiTestCase):
    """메인 창 동작 함수가 연결된 위젯과 세션, 대화상자에 올바른 호출을 하는지 검증"""

    def setUp(self) -> None:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        isolate_app_state(self, work.name)
        os.makedirs(os.path.join(work.name, "data"))
        store = AnalysisStore(os.path.join(work.name, "data", "analysis.sqlite3"))
        classifier = ClassifierSession(root_dir=work.name, config=ClassifierConfig(), store=store)
        self.window = MainWindow(classifier=classifier)
        self.addCleanup(self.window.close)

    def test_external_resync_uses_the_encode_batch_state(self) -> None:
        """외부 변경 점검이 인코딩 배치 실행 여부를 그대로 읽는지 검증"""
        self.assertFalse(self.window._external_resync._is_encoding())
        with mock.patch.object(
            EncodeCoordinator, "is_running", new_callable=mock.PropertyMock, return_value=True
        ):
            self.assertTrue(self.window._external_resync._is_encoding())

    def test_encode_batch_end_restarts_the_external_resync_check(self) -> None:
        """인코딩 배치 완료가 외부 변경 점검의 즉시 재확인으로 이어지는지 검증"""
        with mock.patch.object(EncodeCoordinator, "attach_batch_finished") as attach:
            window = MainWindow()
        self.addCleanup(window.close)
        on_batch_finished = attach.call_args.args[0]
        self.assertEqual(on_batch_finished, window._external_resync.on_encode_finished)
        with mock.patch.object(window._external_resync, "request") as request:
            on_batch_finished(None)
        request.assert_called_once_with(immediate=True)

    def test_focus_search_moves_focus_and_selects_the_search_text(self) -> None:
        """검색 포커스 동작이 검색 입력의 글을 전체 선택하는지 검증"""
        self.window.filter_bar.search_edit.setText("clip")
        self.window._focus_search()
        self.assertEqual(self.window.filter_bar.search_edit.selectedText(), "clip")

    def test_add_directory_menu_passes_the_chosen_folder_on(self) -> None:
        """작업 폴더 추가 동작이 고른 폴더를 추가 함수에 넘기는지 검증"""
        with (
            mock.patch("src.gui.main_window.browse_directory", return_value="D:/extra") as browse,
            mock.patch.object(self.window, "add_working_directory") as add,
        ):
            self.window._on_add_dir()
        browse.assert_called_once()
        add.assert_called_once_with("D:/extra")

    def test_add_directory_cancelled_by_user_adds_nothing(self) -> None:
        """작업 폴더 추가 대화상자를 취소하면 추가 함수를 부르지 않는지 검증"""
        with (
            mock.patch("src.gui.main_window.browse_directory", return_value=""),
            mock.patch.object(self.window, "add_working_directory") as add,
        ):
            self.window._on_add_dir()
        add.assert_not_called()

    def test_add_working_directory_resets_view_only_when_session_changed(self) -> None:
        """폴더 추가가 세션에서 바뀌었을 때만 분석 뷰를 초기화하고 복원을 시작하는지 검증"""
        with (
            mock.patch.object(self.window._session, "add_directory", return_value=False),
            mock.patch.object(self.window, "_clear_analysis_view") as clear,
        ):
            self.window.add_working_directory("D:/extra")
        clear.assert_not_called()
        with (
            mock.patch.object(self.window._session, "add_directory", return_value=True),
            mock.patch.object(self.window, "_clear_analysis_view") as clear,
            mock.patch.object(self.window._restore_flow, "start") as restore,
        ):
            self.window.add_working_directory("D:/extra")
        clear.assert_called_once()
        restore.assert_called_once()

    def test_add_working_directory_notes_the_folder_change(self) -> None:
        """폴더 추가가 성공하면 폴더 분류로 변경 기록을 남기는지 검증"""
        with (
            mock.patch.object(self.window._session, "add_directory", return_value=True),
            mock.patch.object(self.window, "_clear_analysis_view"),
            mock.patch.object(self.window._restore_flow, "start"),
            mock.patch.object(self.window, "_current_root_dir", return_value="C:/media/movies"),
            mock.patch("src.gui.main_window.note_event") as noted,
        ):
            self.window.add_working_directory("D:/extra")
        self.assertEqual(noted.call_args.args, ("작업 폴더", "변경: movies"))

    def test_set_working_directory_notes_the_change_only_when_the_folder_changed(self) -> None:
        """작업 폴더 전환이 실제로 바뀐 경우에만 폴더 변경을 남기는지 검증"""
        with (
            mock.patch.object(self.window._session, "switch_directory", return_value=False),
            mock.patch("src.gui.main_window.note_event") as unchanged,
        ):
            self.window.set_working_directory("C:/media")
        unchanged.assert_not_called()
        with (
            mock.patch.object(self.window._session, "switch_directory", return_value=True),
            mock.patch.object(self.window, "_clear_analysis_view"),
            mock.patch.object(self.window._restore_flow, "start"),
            mock.patch.object(self.window, "_current_root_dir", return_value="D:/clips"),
            mock.patch("src.gui.main_window.note_event") as changed,
        ):
            self.window.set_working_directory("D:/clips")
        self.assertEqual(changed.call_args.args, ("작업 폴더", "변경: clips"))

    def test_refresh_current_folder_requests_an_immediate_resync(self) -> None:
        """새로고침 요청이 현재 작업 폴더를 즉시 다시 읽도록 점검을 요청하는지 검증"""
        with (
            mock.patch.object(self.window, "_current_root_dir", return_value="C:/media"),
            mock.patch.object(self.window._external_resync, "request") as request,
            mock.patch.object(self.window, "set_status_text") as status,
        ):
            self.window.refresh_current_folder()
        request.assert_called_once_with(immediate=True)
        status.assert_not_called()

    def test_refresh_without_a_folder_only_shows_a_status_note(self) -> None:
        """작업 폴더가 없으면 점검을 요청하지 않고 안내만 남기는지 검증"""
        with (
            mock.patch.object(self.window, "_current_root_dir", return_value=""),
            mock.patch.object(self.window._external_resync, "request") as request,
            mock.patch.object(self.window, "set_status_text") as status,
        ):
            self.window.refresh_current_folder()
        request.assert_not_called()
        self.assertIn("작업 폴더", status.call_args.args[0])

    def test_refresh_button_click_goes_through_the_refresh_slot(self) -> None:
        """헤더 새로고침 버튼과 단축키 명령이 같은 다시 읽기 동작으로 이어지는지 검증"""
        with (
            mock.patch.object(self.window._external_resync, "request") as request,
            mock.patch.object(self.window, "set_busy_state"),
        ):
            self.window.header_bar.btn_refresh.click()
            self.assertEqual(self.window.shortcuts.effective_shortcuts["file.refresh"], "Ctrl+R")
            self.assertTrue(self.window.shortcuts.trigger_command_for_key("Ctrl+R"))
        self.assertEqual(request.call_args_list, [mock.call(immediate=True)] * 2)

    def test_recursive_toggle_resets_view_only_when_scan_changed(self) -> None:
        """하위 폴더 포함 전환이 스캔 설정을 바꿨을 때만 분석 뷰를 초기화하는지 검증"""
        with (
            mock.patch.object(self.window._session, "set_recursive_scan", return_value=False),
            mock.patch.object(self.window, "_clear_analysis_view") as clear,
        ):
            self.window._on_recursive_toggled(True)
        clear.assert_not_called()
        with (
            mock.patch.object(self.window._session, "set_recursive_scan", return_value=True),
            mock.patch.object(self.window, "_clear_analysis_view") as clear,
            mock.patch.object(self.window._restore_flow, "start"),
        ):
            self.window._on_recursive_toggled(True)
        clear.assert_called_once()

    def test_preview_audio_change_is_saved_in_the_session_state(self) -> None:
        """미리 보기 창의 음량과 음소거 변경이 세션 상태에 저장되는지 검증"""
        self.window.settings_change.on_preview_audio_changed(40, True)
        ui = self.window._session.state.ui
        self.assertEqual((ui.preview_volume, ui.preview_muted), (40, True))

    def test_preview_rate_change_is_saved_in_the_session_state(self) -> None:
        """미리 보기 창의 배속 변경이 세션 상태에 저장되는지 검증"""
        self.window.settings_change.on_preview_rate_changed(1.5)
        self.assertEqual(self.window._session.state.ui.preview_playback_rate, 1.5)

    def test_preview_settings_change_schedules_a_delayed_save(self) -> None:
        """미리 보기 설정 변경이 지연 저장으로 예약되는지 검증"""
        with mock.patch.object(self.window._session.persistence, "schedule_preview_persist") as schedule:
            self.window.settings_change.on_preview_settings_changed()
        schedule.assert_called_once()

    def test_scale_algorithm_change_reloads_the_frame_analysis_cache(self) -> None:
        """방식 지정 요청이 화질 분석 컨트롤러의 캐시 재적재로 이어지는지 창 배선까지 확인"""
        from tests._factories import make_eval, make_video

        with (
            mock.patch.object(CachedReevaluation, "submit"),
            mock.patch.object(self.window.frame_analysis, "reload_cached") as reloaded,
        ):
            self.window.manual_targets.request_scale_algorithm(
                [make_eval(video=make_video(filename="a.mp4"))], "lanczos"
            )
        reloaded.assert_called_once_with()

    def test_close_event_clears_the_scale_algorithm_registrations(self) -> None:
        """창을 닫으면 표 툴팁과 우클릭 메뉴가 쓰는 전역 등록이 비워지는지 검증"""
        classifier = self.window._session.classifier
        assert classifier is not None
        classifier.set_scale_algorithm(["a.mp4"], "lanczos")
        self.assertEqual(scale_override_for("a.mp4"), "lanczos")

        self.window.close()

        self.assertIsNone(scale_override_for("a.mp4"))
        self.assertEqual(apply_scale_algorithm([], "area"), 0)

    def test_analysis_estimate_is_empty_without_a_classifier(self) -> None:
        """분류 세션이 없으면 분석 예상 문구가 빈 문자열인지 검증"""
        with mock.patch.object(self.window._session.load, "classifier", None):
            self.assertEqual(self.window.frame_analysis.analysis_estimate_text("fast"), "")

    def test_analysis_estimate_with_a_classifier_is_text(self) -> None:
        """분류 세션이 있으면 분석 예상 문구를 문자열로 돌려주고 화질 분석은 대상 수를 쓰는지 검증"""
        self.assertIsInstance(
            self.window.frame_analysis.analysis_estimate_text("full"), str
        )
        self.assertEqual(self.window.frame_analysis.analysis_estimate_text("frame"), "")
        self.window._current_report = make_report([])
        self.assertEqual(self.window.frame_analysis.analysis_estimate_text("frame"), "대상 0개")
        provider = self.window.header_bar.split_analyze._estimate_provider
        assert provider is not None
        self.assertIs(getattr(provider, "__self__", None), self.window.frame_analysis)

    def test_header_frame_button_runs_frame_mode_once(self) -> None:
        """상단 화질 분석 버튼을 눌러도 이중 연결 없이 _start가 한 번만 실행되는지 검증"""
        from tests._factories import make_eval, make_video

        self.window._current_report = make_report(
            [make_eval(video=make_video(filename="a.mp4", keyframe_interval=1.0))]
        )
        self.window.header_bar.split_analyze.set_mode("frame")
        with mock.patch.object(self.window.frame_analysis, "_start") as start_mock:
            self.window.header_bar.split_analyze.btn_main.click()
        start_mock.assert_called_once()

    def test_apply_report_refreshes_the_encode_state_immediately(self) -> None:
        """분석 결과를 표에 반영하면 인코딩 메뉴를 열지 않아도 시작 상태와 대상 수를 다시 계산하는지 검증"""
        from tests._factories import make_eval, make_video

        report = make_report(
            [
                make_eval(video=make_video(filename="a.mp4")),
                make_eval(video=make_video(filename="b.mp4")),
            ],
            root_dir=self.window._current_root_dir(),
        )
        with mock.patch.object(self.window.menu, "refresh_encode_state") as refresh:
            self.window.apply_report(report)
        refresh.assert_called_once_with()
        # - 메뉴 새로고침이 헤더 버튼 배지까지 갱신하는지 실제 경로로 확인
        self.window.menu.refresh_encode_state()
        self.assertEqual(self.window.header_bar.btn_encode_start.badge.count, 2)

    def test_cancelled_chained_analysis_clears_pending_followup(self) -> None:
        """연속 분석이 폴더 미선택 등으로 시작되지 않으면 예약된 후속 단계가 비워지는지 검증"""
        with (
            mock.patch.object(self.window, "_current_root_dir", return_value=""),
            mock.patch("src.gui.main_window.browse_directory", return_value=""),
        ):
            self.window.frame_analysis.run_frame_mode()
        self.assertEqual(self.window.frame_analysis._pending_followup, "")

    def test_work_busy_covers_analysis_frame_analysis_and_encoding(self) -> None:
        """직접 지정 잠금 판정이 일반 분석, 화질 분석, 인코딩 배치 실행을 모두 포함하는지 검증"""
        with (
            mock.patch.object(self.window._tasks, "is_running", return_value=False),
            mock.patch.object(
                type(self.window.frame_analysis),
                "is_running",
                new_callable=mock.PropertyMock,
                return_value=False,
            ),
            mock.patch.object(
                EncodeCoordinator, "is_running", new_callable=mock.PropertyMock, return_value=False
            ),
        ):
            self.assertFalse(self.window._is_work_busy())
        with mock.patch.object(self.window._tasks, "is_running", return_value=True):
            self.assertTrue(self.window._is_work_busy())
        with (
            mock.patch.object(self.window._tasks, "is_running", return_value=False),
            mock.patch.object(
                type(self.window.frame_analysis),
                "is_running",
                new_callable=mock.PropertyMock,
                return_value=True,
            ),
        ):
            self.assertTrue(self.window._is_work_busy())
        with (
            mock.patch.object(self.window._tasks, "is_running", return_value=False),
            mock.patch.object(
                EncodeCoordinator, "is_running", new_callable=mock.PropertyMock, return_value=True
            ),
        ):
            self.assertTrue(self.window._is_work_busy())

    def test_shared_work_busy_predicate_is_wired_to_targets_table_and_menu(self) -> None:
        """공용 작업 상태 판정이 직접 지정 컨트롤러, 행 우클릭 메뉴 공급자, 메뉴바 조회에 같은 함수로 연결되는지 검증"""
        from src.gui.table import table_context_menu

        expected = self.window._is_work_busy
        self.assertEqual(self.window.manual_targets._host.is_busy, expected)
        self.assertEqual(self.window.shortcuts._host.is_busy, expected)
        self.assertEqual(table_context_menu._busy_provider, expected)
        self.assertEqual(self.window.menu._callbacks.get_manual_target_busy, expected)

    def test_analysis_busy_covers_metadata_and_frame_analysis(self) -> None:
        """인코딩 시작을 막는 판정이 메타데이터 분석과 화질 분석 실행을 모두 포함하는지 검증"""
        with mock.patch.object(self.window._tasks, "is_running", return_value=False):
            self.assertFalse(self.window._is_analysis_busy())
        with mock.patch.object(self.window._tasks, "is_running", return_value=True):
            self.assertTrue(self.window._is_analysis_busy())
        with (
            mock.patch.object(self.window._tasks, "is_running", return_value=False),
            mock.patch.object(
                type(self.window.frame_analysis),
                "is_running",
                new_callable=mock.PropertyMock,
                return_value=True,
            ),
        ):
            self.assertTrue(self.window._is_analysis_busy())

    def test_running_encode_batch_keeps_the_start_item_enabled_during_frame_analysis(self) -> None:
        """인코딩 배치 중 화질 분석이 겹쳐도 시작 상태가 진행 안내를 유지하는지 검증"""
        from src.core.encode.encode_start_state import (
            ENCODE_RUNNING_TEXT,
            evaluate_start_state,
        )
        from src.core.encode.encoder_trial import EncoderTrialResult
        from src.core.encode.ffmpeg_capability import FfmpegCapability

        with (
            mock.patch.object(self.window._tasks, "is_running", return_value=False),
            mock.patch.object(
                type(self.window.frame_analysis),
                "is_running",
                new_callable=mock.PropertyMock,
                return_value=True,
            ),
            mock.patch.object(
                EncodeCoordinator, "is_running", new_callable=mock.PropertyMock, return_value=True
            ),
        ):
            self.assertFalse(self.window._is_analysis_busy())
            state = evaluate_start_state(
                analysis_busy=self.window._is_analysis_busy(),
                encode_running=True,
                has_targets=True,
                capability=FfmpegCapability("ffmpeg", "", (6, 1), usable=True),
                encoder=EncoderTrialResult("libx264", usable=True, reason=""),
            )
        self.assertTrue(state.enabled)
        self.assertEqual(state.reason, ENCODE_RUNNING_TEXT)

    def test_close_cancels_the_external_resync_and_the_restore_flow(self) -> None:
        """창을 닫을 때 외부 변경 점검과 이전 결과 판정도 함께 멈추는지 검증"""
        with (
            mock.patch.object(self.window._external_resync, "reset") as reset_resync,
            mock.patch.object(self.window._restore_flow, "cancel") as cancel_restore,
        ):
            self.window.close()
        reset_resync.assert_called_once()
        cancel_restore.assert_called_once()

    def test_cancel_active_task_stops_the_worker_and_the_restore_flow(self) -> None:
        """작업 취소가 백그라운드 작업과 이전 결과 판정 중단을 함께 요청하는지 검증"""
        with (
            mock.patch.object(self.window._tasks, "cancel") as cancel_task,
            mock.patch.object(self.window._restore_flow, "cancel") as cancel_restore,
        ):
            self.window.cancel_active_task()
        cancel_task.assert_called_once()
        cancel_restore.assert_called_once()

    def test_cancel_active_task_stops_a_running_frame_analysis_first(self) -> None:
        """화질 분석이 도는 중이면 헤더 중단과 Esc가 화질 분석만 취소하는지 검증"""
        with (
            mock.patch.object(
                type(self.window.frame_analysis),
                "is_running",
                new_callable=mock.PropertyMock,
                return_value=True,
            ),
            mock.patch.object(self.window.frame_analysis, "cancel") as cancel_frame,
            mock.patch.object(self.window._tasks, "cancel") as cancel_task,
        ):
            self.window.cancel_active_task()
        cancel_frame.assert_called_once()
        cancel_task.assert_not_called()

    def test_escape_cancels_a_running_frame_analysis(self) -> None:
        """일반 분석 없이 화질 분석만 도는 중에도 Esc가 중단 요청을 보내는지 검증"""
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        with (
            mock.patch.object(
                type(self.window.frame_analysis),
                "is_running",
                new_callable=mock.PropertyMock,
                return_value=True,
            ),
            mock.patch.object(self.window, "cancel_active_task") as cancel,
        ):
            self.window.keyPressEvent(event)
        cancel.assert_called_once()
        self.assertTrue(event.isAccepted())

    def test_start_analyze_is_blocked_while_frame_analysis_runs(self) -> None:
        """화질 분석이 진행 중이면 일반 분석을 시작하지 않고 진행 사유를 알리는지 검증"""
        from src.gui.menus.menu_bar import FRAME_ANALYSIS_RUNNING_TEXT

        with (
            mock.patch.object(
                type(self.window.frame_analysis),
                "is_running",
                new_callable=mock.PropertyMock,
                return_value=True,
            ),
            mock.patch.object(self.window._tasks, "start_analyze") as start,
        ):
            self.window.start_analyze()
        start.assert_not_called()
        self.assertEqual(self.window.footer_bar.lbl_status.text(), FRAME_ANALYSIS_RUNNING_TEXT)

    def test_clear_analysis_view_cancels_a_running_frame_analysis(self) -> None:
        """분석 뷰를 비울 때 진행 중인 화질 분석을 자동으로 취소하는지 검증"""
        with (
            mock.patch.object(
                type(self.window.frame_analysis),
                "is_running",
                new_callable=mock.PropertyMock,
                return_value=True,
            ),
            mock.patch.object(self.window.frame_analysis, "cancel") as cancel,
        ):
            self.window._clear_analysis_view()
        cancel.assert_called_once()

    def test_csv_export_opens_the_export_tab_of_the_log_window(self) -> None:
        """CSV 내보내기 동작이 작업 기록 창의 내보내기 탭을 여는지 검증"""
        with mock.patch.object(self.window, "show_log_dialog") as show:
            self.window.export_csv()
        show.assert_called_once_with(LogTab.EXPORT)

    def test_settings_menu_actions_resolve_open_settings_when_triggered(self) -> None:
        """단축키와 인코딩 설정 메뉴가 생성 뒤 교체한 open_settings를 실행 시점에 조회하는지 검증"""
        opened: list[int | None] = []
        self.window.open_settings = lambda *, active_tab=None: opened.append(active_tab)
        self.window.menu.act_open_shortcuts.trigger()
        self.window.menu.act_open_encode_settings.trigger()
        self.assertEqual(opened, [SettingsDialog.TAB_SHORTCUTS, SettingsDialog.TAB_EXECUTION])

    def test_close_waits_for_a_running_reevaluation_before_returning(self) -> None:
        """창을 닫을 때 진행 중인 재평가가 끝난 뒤 반환해, 분석 DB 연결이 닫힌 뒤 다시 열려 남지 않는지 검증"""
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        def job() -> SummaryReport:
            entered.set()
            release.wait(_WAIT_SEC)
            finished.set()
            return make_report([])

        self.window._evaluator.submit(job, lambda _report: None)
        self.assertTrue(entered.wait(_WAIT_SEC))
        threading.Timer(_RELEASE_DELAY_SEC, release.set).start()
        self.window.close()
        self.assertTrue(finished.is_set())


_STARTUP_EVENTS: tuple[str, ...] = (
    "session.apply_initial_theme",
    "log.attach",
    "encode.attach_view",
    "shortcuts.apply_shortcuts",
    "layout.restore",
    "table_display.attach",
    "frame_analysis.attach",
    "preview.attach_crop_edit",
    "session.restore_pending_selection",
    "session.sync_widgets",
    "app.install_event_filter",
)
_SHUTDOWN_EVENTS: tuple[str, ...] = (
    "app.remove_event_filter",
    "theme.disconnect",
    "session.save_window_layout",
    "external_resync.reset",
    "restore.cancel",
    "tasks.shutdown",
    "preview.close_windows",
    "frame_analysis.shutdown",
    "frame_compare.shutdown",
    "encode.close",
    "evaluator.shutdown",
    "session.close",
    "provider.scale_override",
    "provider.scale_applier",
    "provider.busy",
    "log.detach",
    "dialogs.close_all",
)


def _record_calls(events: list[str], label: str, original: Any) -> Any:
    """원래 구현을 실행하면서 호출 순서만 기록하는 래퍼"""

    def recording(*args: Any, **kwargs: Any) -> Any:
        events.append(label)
        return original(*args, **kwargs)

    return recording


class _SignalDisconnectRecorder:
    """테마 시그널의 연결 해제를 기록하고 원래 시그널에 그대로 위임"""

    def __init__(self, signal: Any, events: list[str]) -> None:
        self._signal = signal
        self._events = events

    def disconnect(self, slot: Any) -> Any:
        self._events.append("theme.disconnect")
        return self._signal.disconnect(slot)


class WindowCallbackBindingsTests(unittest.TestCase):
    """창 쪽 콜백 바인딩이 메인 창 콜백 묶음과 같은 공용 필드를 쓰는지 검증"""

    def test_every_binding_field_reaches_built_callbacks(self) -> None:
        """모든 바인딩 필드가 같은 객체로 조립된 콜백 묶음에 전달되는지 검증"""
        values: dict[str, Any] = {
            field.name: mock.Mock(name=field.name)
            for field in fields(WindowCallbackBindings)
        }
        bindings = WindowCallbackBindings(**values)
        callbacks = build_window_callbacks(
            bindings,
            header_bar_provider=mock.Mock,
            filter_bar_provider=mock.Mock,
        )
        for field_name, value in values.items():
            self.assertIs(getattr(callbacks, field_name), value, field_name)

    def test_binding_and_callback_field_sets_stay_in_sync(self) -> None:
        """파생 콜백을 뺀 두 필드 집합이 어긋나지 않는지 검증"""
        binding_names = {field.name for field in fields(WindowCallbackBindings)}
        callback_names = {field.name for field in fields(MainWindowCallbacks)}
        derived_names = {
            "on_open_explorer",
            "on_append_exception",
            "on_append_exceptions",
            "on_remove_exceptions",
        }
        self.assertEqual(callback_names - derived_names, binding_names)


class MainWindowLifecycleTraceTests(GuiTestCase):
    """메인 창 생성과 종료에서 협력 객체 호출 순서와 연결 수명을 검증"""

    def _isolated_root(self) -> str:
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        isolate_app_state(self, root.name)
        return root.name

    def _spy_class_method(
        self, stack: ExitStack, cls: type[Any], name: str, events: list[str], label: str
    ) -> None:
        stack.enter_context(
            mock.patch.object(cls, name, new=_record_calls(events, label, getattr(cls, name)))
        )

    def _spy_module_function(
        self, stack: ExitStack, name: str, events: list[str], label: str
    ) -> None:
        stack.enter_context(
            mock.patch(
                f"src.gui.main_window.{name}",
                new=_record_calls(events, label, getattr(main_window_module, name)),
            )
        )

    def _spy_composition_function(
        self, stack: ExitStack, name: str, events: list[str], label: str
    ) -> None:
        stack.enter_context(
            mock.patch(
                f"src.gui.window_composition.{name}",
                new=_record_calls(events, label, getattr(window_composition_module, name)),
            )
        )

    @contextlib.contextmanager
    def _theme_disconnect_spy(
        self, window: MainWindow, events: list[str]
    ) -> Generator[None]:
        manager = window._theme_mgr
        signal = manager.theme_changed
        with mock.patch.object(manager, "theme_changed", _SignalDisconnectRecorder(signal, events)):
            yield

    def _spy_shutdown(self, stack: ExitStack, window: MainWindow, events: list[str]) -> None:
        for cls, name, label in (
            (SessionPersistence, "save_window_state", "session.save_window_layout"),
            (ExternalResyncCoordinator, "reset", "external_resync.reset"),
            (RestoreFlow, "cancel", "restore.cancel"),
            (TaskRunner, "shutdown", "tasks.shutdown"),
            (PreviewController, "close_windows", "preview.close_windows"),
            (FrameAnalysisController, "shutdown", "frame_analysis.shutdown"),
            (FrameCompareController, "shutdown", "frame_compare.shutdown"),
            (EncodeCoordinator, "close", "encode.close"),
            (ReportEvaluator, "shutdown", "evaluator.shutdown"),
            (SessionCoordinator, "close", "session.close"),
            (GuiLogBridge, "detach", "log.detach"),
            (DialogCoordinator, "close_all", "dialogs.close_all"),
        ):
            self._spy_class_method(stack, cls, name, events, label)
        for name, label in (
            ("set_scale_override_provider", "provider.scale_override"),
            ("set_scale_algorithm_applier", "provider.scale_applier"),
            ("set_busy_provider", "provider.busy"),
        ):
            self._spy_composition_function(stack, name, events, label)
        original_remove = QApplication.removeEventFilter

        def record_remove(app_self: QApplication, watched: Any) -> Any:
            if isinstance(watched, MainWindow):
                events.append("app.remove_event_filter")
            return original_remove(app_self, watched)

        stack.enter_context(
            mock.patch.object(QApplication, "removeEventFilter", new=record_remove)
        )

    def test_constructor_side_effects_run_in_startup_order(self) -> None:
        """생성 중 협력 객체 부작용이 세션, 로그, 인코딩, 단축키, 복원, 화면 연결, 필터 순서로 실행되는지 검증"""
        self._isolated_root()
        events: list[str] = []
        with ExitStack() as stack:
            self._spy_class_method(
                stack, SessionCoordinator, "apply_initial_theme", events, "session.apply_initial_theme"
            )
            self._spy_class_method(stack, GuiLogBridge, "attach", events, "log.attach")
            self._spy_class_method(
                stack, EncodeCoordinator, "attach_view", events, "encode.attach_view"
            )
            self._spy_class_method(
                stack, ShortcutsController, "apply_shortcuts", events, "shortcuts.apply_shortcuts"
            )
            self._spy_module_function(stack, "restore_window_ui_state", events, "layout.restore")
            self._spy_module_function(stack, "attach_table_display", events, "table_display.attach")
            self._spy_module_function(stack, "attach_frame_analysis", events, "frame_analysis.attach")
            self._spy_class_method(
                stack, PreviewController, "attach_crop_edit", events, "preview.attach_crop_edit"
            )
            self._spy_class_method(
                stack,
                SessionPersistence,
                "restore_pending_selection",
                events,
                "session.restore_pending_selection",
            )
            self._spy_class_method(
                stack, SessionCoordinator, "sync_to_widgets", events, "session.sync_widgets"
            )
            original_install = QApplication.installEventFilter

            def record_install(app_self: QApplication, watched: Any) -> Any:
                if isinstance(watched, MainWindow):
                    events.append("app.install_event_filter")
                return original_install(app_self, watched)

            stack.enter_context(
                mock.patch.object(QApplication, "installEventFilter", new=record_install)
            )
            window = MainWindow()
        self.addCleanup(window.close)
        self.assertEqual(events, list(_STARTUP_EVENTS))

    def test_constructor_schedules_startup_calls_without_running_them(self) -> None:
        """생성자가 네 지연 호출을 등록 순서대로 예약만 하고, 실행하면 각 효과가 한 번씩 같은 순서와 인자로 나는지 검증"""
        self._isolated_root()
        recorded: list[tuple[object, int, Any]] = []
        events: list[str] = []

        def fake_call_later(owner: object, delay: int, callback: Any) -> None:
            recorded.append((owner, delay, callback))

        def record(label: str) -> mock.Mock:
            return mock.Mock(side_effect=lambda *_args, **_kwargs: events.append(label))

        with ExitStack() as stack:
            stack.enter_context(
                mock.patch("src.gui.window_composition.call_later", new=fake_call_later)
            )
            stack.enter_context(
                mock.patch.object(RestoreFlow, "start", new=record("restore.start"))
            )
            window = MainWindow()
            self.addCleanup(window.close)
            config = mock.Mock()
            stack.enter_context(
                mock.patch.object(window, "_current_root_dir", return_value="C:/media")
            )
            stack.enter_context(
                mock.patch.object(window, "_effective_config", return_value=config)
            )
            resume = record("encode.check_resume")
            focus = record("table.focus")
            prewarm = record("settings.prewarm")
            stack.enter_context(
                mock.patch.object(window._encode, "check_resume", new=resume)
            )
            stack.enter_context(
                mock.patch.object(window.table_view, "setFocus", new=focus)
            )
            stack.enter_context(
                mock.patch.object(window.dialogs, "prewarm_settings_dialog", new=prewarm)
            )
            self.assertEqual(events, [])
            self.assertEqual([own for own, _, _ in recorded], [window] * len(recorded))
            self.assertEqual([delay for _, delay, _ in recorded], [0, 0, 0, 1000])
            for _, _, callback in recorded:
                callback()
        self.assertEqual(
            events,
            ["restore.start", "encode.check_resume", "table.focus", "settings.prewarm"],
        )
        resume.assert_called_once_with("C:/media")
        focus.assert_called_once_with(Qt.FocusReason.OtherFocusReason)
        prewarm.assert_called_once_with(config, "C:/media", app_state=window._app_state)

    def test_refused_close_runs_no_shutdown_steps(self) -> None:
        """종료를 거부하면 저장, 연결 해제, 정리를 하나도 실행하지 않고 창을 유지하는지 검증"""
        self._isolated_root()
        window = MainWindow()
        self.addCleanup(window.close)
        window.show()
        QApplication.processEvents()
        events: list[str] = []

        def reject(event: QCloseEvent) -> bool:
            event.ignore()
            return False

        with ExitStack() as stack:
            self._spy_shutdown(stack, window, events)
            with (
                self._theme_disconnect_spy(window, events),
                mock.patch.object(window._encode, "can_close", side_effect=reject),
            ):
                window.close()
        self.assertEqual(events, [])
        self.assertTrue(window.isVisible())
        self.assertTrue(window._bindings.app_filter_installed)
        self.assertTrue(window._bindings.theme_signal_connected)

    def test_refuse_then_accept_close_runs_shutdown_steps_once(self) -> None:
        """거부 뒤 다시 승인한 종료가 정리 단계를 한 번만 실행하는지 검증"""
        self._isolated_root()
        window = MainWindow()
        self.addCleanup(window.close)
        window.show()
        QApplication.processEvents()
        events: list[str] = []

        def reject(event: QCloseEvent) -> bool:
            event.ignore()
            return False

        with ExitStack() as stack:
            self._spy_shutdown(stack, window, events)
            with self._theme_disconnect_spy(window, events):
                with mock.patch.object(window._encode, "can_close", side_effect=reject):
                    window.close()
                self.assertEqual(events, [])
                with mock.patch.object(window._encode, "can_close", return_value=True):
                    window.close()
        self.assertEqual(events, list(_SHUTDOWN_EVENTS))
        self.assertFalse(window.isVisible())

    def test_accepted_close_runs_shutdown_steps_in_order(self) -> None:
        """승인한 종료가 저장, 작업 중단, 자원 정리, 연결 해제 순서로 실행되고 창을 숨기는지 검증"""
        self._isolated_root()
        window = MainWindow()
        self.addCleanup(window.close)
        window.show()
        window.table_view.setColumnWidth(VideoTableModel.COL_REASON, 2000)
        QApplication.processEvents()
        bar = window.table_view.horizontalScrollBar()
        assert bar is not None
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(35)
        events: list[str] = []
        with ExitStack() as stack:
            self._spy_shutdown(stack, window, events)
            with self._theme_disconnect_spy(window, events):
                window.close()
        self.assertEqual(events, list(_SHUTDOWN_EVENTS))
        self.assertFalse(window.isVisible())
        self.assertEqual(window._app_state.ui.layout.table_left_scroll, 35)

    def test_submit_after_close_does_not_touch_the_progress_widgets(self) -> None:
        """창을 닫은 뒤 늦게 들어온 재평가 요청이 위젯을 켜지 않고 on_done만 부르는지 검증"""
        self._isolated_root()
        window = MainWindow()
        self.addCleanup(window.close)
        window.show()
        QApplication.processEvents()
        window.close()
        classifier = mock.Mock()
        classifier.cached_report_job.return_value = lambda: make_report([])
        applied: list[SummaryReport] = []
        done: list[bool] = []

        with mock.patch.object(window._session.load, "classifier", classifier):
            request = CachedReevaluation(
                window._session.classifier,
                applied.append,
                lambda: done.append(True),
                dashboard=window.dashboard,
                footer_bar=window.footer_bar,
            )
            progress = request.submit(window._evaluator)

        self.assertIsNone(progress)
        self.assertEqual(done, [True])
        self.assertEqual(applied, [])
        self.assertFalse(window.dashboard.card_files.reevaluating)
        self.assertEqual(window.footer_bar.lbl_status.text(), "")
        classifier.cached_report_job.assert_not_called()

    def test_second_accepted_close_does_not_repeat_shutdown_steps(self) -> None:
        """승인 뒤 다시 close를 불러도 종료 단계를 한 번만 실행하는지 검증"""
        self._isolated_root()
        window = MainWindow()
        self.addCleanup(window.close)
        window.show()
        QApplication.processEvents()
        events: list[str] = []
        with ExitStack() as stack:
            self._spy_shutdown(stack, window, events)
            with self._theme_disconnect_spy(window, events):
                window.close()
                window.close()
        self.assertEqual(events, list(_SHUTDOWN_EVENTS))
        self.assertFalse(window.isVisible())

    def test_reopened_window_reacts_to_theme_and_log_once(self) -> None:
        """앞 창을 닫은 뒤 새 창이 로그와 테마 변경에 한 번씩만 반응하는지 검증"""
        self._isolated_root()
        app_logger = logging.getLogger(APP_LOGGER_NAME)
        baseline = len(app_logger.handlers)
        with (
            mock.patch.object(RestoreFlow, "start"),
            mock.patch.object(EncodeCoordinator, "check_resume"),
        ):
            first = MainWindow()
            self.addCleanup(first.close)
            first.show()
            first.close()
            self.assertEqual(len(app_logger.handlers), baseline)
            with mock.patch.object(DialogCoordinator, "append_log") as append_log:
                second = MainWindow()
                self.addCleanup(second.close)
                append_log.reset_mock()
                app_logger.info("재개방 로그 확인")
                QApplication.processEvents()
                self.assertEqual(append_log.call_count, 1)
        self.assertEqual(len(app_logger.handlers), baseline + 1)
        original_mode = second._theme_mgr.mode
        with (
            mock.patch.object(first, "setStyleSheet") as previous_style,
            mock.patch.object(second, "setStyleSheet") as current_style,
        ):
            second._theme_mgr.set_mode("dark" if original_mode != "dark" else "light")
        self.assertEqual(previous_style.call_count, 0)
        self.assertEqual(current_style.call_count, 1)
        second._theme_mgr.set_mode(original_mode)

    def test_escape_without_frame_analysis_cancels_tasks_and_restore(self) -> None:
        """화질 분석이 없을 때 Esc가 일반 작업과 복원 판정 중단을 함께 요청하는지 검증"""
        self._isolated_root()
        window = MainWindow()
        self.addCleanup(window.close)
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        with (
            mock.patch.object(window._tasks, "is_running", return_value=True),
            mock.patch.object(window._tasks, "cancel") as cancel_task,
            mock.patch.object(window._restore_flow, "cancel") as cancel_restore,
        ):
            window.keyPressEvent(event)
        cancel_task.assert_called_once()
        cancel_restore.assert_called_once()
        self.assertTrue(event.isAccepted())


if __name__ == "__main__":
    unittest.main(verbosity=2)

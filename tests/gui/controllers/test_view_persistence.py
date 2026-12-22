"""창과 표의 표시 상태 저장이 임시 배치 보기 중 평소 보기를 덮지 않는지 검증"""

import os
import tempfile
import unittest
from collections.abc import Callable
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMainWindow

from src.core.config import ClassifierConfig
from src.core.messages import ColumnId
from src.core.models import SummaryReport
from src.core.settings.app_state import AppState, load_app_state, save_app_state
from src.core.settings.state_codec import filter_state_from_dict, filter_state_to_dict
from src.core.settings.ui_state import (
    GROUP_BY_FOLDER,
    GROUP_BY_NONE,
    ColumnFilterSnapshot,
    UiFilterState,
    UiState,
)
from src.core.smart_action import SmartAction
from src.gui.controllers import session_persistence as persistence_module
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.main_window import MainWindow
from src.gui.table.column_filters import ColumnFilterRule
from src.gui.table.column_layout_state import decode_column_layouts
from src.gui.table.frame_analysis_columns import ACTIVE_FRAME_COLUMN, ACTIVE_FRAME_HDR_TEXT
from src.gui.table.table_grouping import filename_at_row
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from src.gui.window_layout import restore_window_ui_state
from src.service.analysis_store import (
    load_table_selection,
    load_table_view_state,
    save_table_view_state,
)
from src.service.analysis_table_records import (
    VIEW_STATE_CHIP_FILTERS_KEY,
    VIEW_STATE_FOCUS_FILENAME_KEY,
    VIEW_STATE_TOP_FILENAME_KEY,
    VIEW_STATE_VIEW_FILTERS_KEY,
)
from src.service.session import normalize_root_key
from tests._factories import make_eval, make_report, make_video
from tests._gui_helpers import GuiTestCase, isolate_app_state, wait_until
from tests._gui_window_base import GuiWindowTestCase
from tests._session_helpers import build_session

_TABLE_STATE_LOGGER: str = "src.gui.table.table_state_sync"

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest 함수를 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_mouse_click: Callable[..., None] = QTest.mouseClick


class _SearchEdit:
    """검색어 입력 대역"""

    def text(self) -> str:
        """현재 검색어"""
        return ""


class _FilterBar:
    """저장 전에 입력 중 검색어를 확정하는 필터 바 대역"""

    def __init__(self) -> None:
        self.flush_count = 0
        self.search_edit = _SearchEdit()
        self.review_filter_enabled = False
        self.vary_filter_enabled = False

    def flush_pending(self) -> None:
        """확정 횟수 기록"""
        self.flush_count += 1

    def chip_filters_for_snapshot(self) -> tuple[bool, bool]:
        """저장 스냅샷용 두 칩 켜짐 반환"""
        return (self.review_filter_enabled, self.vary_filter_enabled)


class _WindowWithFilterBar(QMainWindow):
    """필터 바 대역을 가진 메인 창 대역"""

    def __init__(self) -> None:
        super().__init__()
        self.filter_bar = _FilterBar()


def _report(root_dir: str) -> SummaryReport:
    evaluations = [
        make_eval(video=make_video(filename="a.mp4")),
        make_eval(video=make_video(filename="b.mp4")),
    ]
    return make_report(evaluations, root_dir=root_dir)


class SaveWindowStateTests(GuiTestCase):
    """공개 저장 진입점이 임시 보기와 평소 보기를 구분해 표시 필드를 기록하는지 검증"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        isolate_app_state(self, self.root)
        self.window = _WindowWithFilterBar()
        self.window.resize(640, 480)
        self.window.show()
        self.addCleanup(self.window.close)
        self.table = self._table(self.window)
        self.session = SessionCoordinator(None, "")
        self.addCleanup(self.session.close)

    def _table(self, window: QMainWindow) -> VideoTableView:
        table = VideoTableView(parent=window)
        table.resize(500, 300)
        table.show()
        self.addCleanup(table.close)
        table.table_model.set_data_source(
            [make_eval(video=make_video(filename="a.mp4")), make_eval(video=make_video(filename="b.mp4"))],
            root_dir=self.root,
        )
        _APP.processEvents()
        return table

    def _scroll_table(self, value: int) -> int:
        """열 폭을 넓혀 가로 스크롤 범위를 만든 뒤 지정 위치로 옮기고 실제 값을 반환"""
        header = self.table.horizontalHeader()
        assert header is not None
        for col in range(header.count()):
            self.table.setColumnWidth(col, 400)
        _APP.processEvents()
        bar = self.table.horizontalScrollBar()
        assert bar is not None
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(min(value, bar.maximum()))
        return bar.value()

    def test_temporary_view_saves_only_window_geometry(self) -> None:
        """임시 보기 중에는 지오메트리만 쓰고 프리셋 배치, 시작 위치, 스크롤, 현재 파일, 선택은 저장하지 않음"""
        self.session.set_view_override(True)
        self.session.state.ui.layout.table_top_filename = "kept.mp4"
        self.session.state.ui.layout.table_top_row = 7
        self.session.state.ui.layout.table_header_state = "kept-header"
        self.session.state.ui.layout.table_left_scroll = 123
        self.session.state.ui.layout.table_current_filename = "kept-current.mp4"
        self.table.setColumnHidden(VideoTableModel.COL_CODEC, True)
        self.table.select_filenames({"a.mp4"})
        self.table.set_current_row(1)
        moved = self._scroll_table(50)
        self.assertNotEqual(moved, 123)

        self.session.persistence.save_window_state(self.window, self.table, report=_report(self.root))

        state = load_app_state()
        self.assertTrue(state.ui.layout.window_geometry)
        self.assertEqual(state.ui.layout.table_top_filename, "kept.mp4")
        self.assertEqual(state.ui.layout.table_top_row, 7)
        self.assertEqual(state.ui.layout.table_header_state, "kept-header")
        self.assertEqual(state.ui.layout.table_left_scroll, 123)
        self.assertEqual(state.ui.layout.table_current_filename, "kept-current.mp4")
        self.assertEqual(self.window.filter_bar.flush_count, 1)
        root_key = normalize_root_key(self.root)
        self.assertEqual(load_table_selection(root_key), set())
        self.assertEqual(load_table_view_state(root_key), {})
        self.session.persistence.save_current_view_state(_report(self.root), self.table)
        self.assertEqual(load_table_view_state(root_key), {})

    def test_ordinary_view_saves_layout_position_and_selection(self) -> None:
        """평소 보기에서는 프리셋 배치, 맨 위 행, 스크롤, 현재 파일, 선택을 모두 저장"""
        self.table.select_filenames({"a.mp4"})
        self.table.set_current_row(1)
        expected_scroll = self._scroll_table(120)
        self.assertGreater(expected_scroll, 0)
        report = _report(self.root)

        self.session.persistence.save_window_state(self.window, self.table, report=report)

        state = load_app_state()
        self.assertTrue(state.ui.layout.window_geometry)
        self.assertIn(state.ui.layout.table_top_filename, {"a.mp4", "b.mp4"})
        self.assertGreaterEqual(state.ui.layout.table_top_row, 0)
        self.assertEqual(state.ui.layout.table_left_scroll, expected_scroll)
        self.assertEqual(state.ui.layout.table_current_filename, "b.mp4")
        self.assertEqual(self.window.filter_bar.flush_count, 1)
        root_key = normalize_root_key(self.root)
        self.assertEqual(load_table_selection(root_key), {"a.mp4"})
        view_state = load_table_view_state(root_key)
        self.assertEqual(view_state[VIEW_STATE_TOP_FILENAME_KEY], state.ui.layout.table_top_filename)
        self.assertEqual(view_state[VIEW_STATE_FOCUS_FILENAME_KEY], "b.mp4")

    def test_collapsed_groups_keep_previous_current_filename(self) -> None:
        """모든 그룹이 접힌 채 저장해도 기존 현재 파일명을 유지하고 가로 스크롤은 기록"""
        self.table.group_model.set_group_by(GROUP_BY_FOLDER)
        self.table.group_model.collapse_all_groups()
        _APP.processEvents()
        row_count = self.table.group_model.rowCount()
        self.assertGreater(row_count, 0)
        self.assertTrue(
            all(self.table.group_model.is_group_row(row) for row in range(row_count))
        )
        self.session.state.ui.layout.table_current_filename = "kept.mp4"
        expected_scroll = self._scroll_table(80)
        self.assertGreater(expected_scroll, 0)

        self.session.persistence.save_window_state(self.window, self.table, report=_report(self.root))

        state = load_app_state()
        self.assertEqual(state.ui.layout.table_current_filename, "kept.mp4")
        self.assertEqual(state.ui.layout.table_left_scroll, expected_scroll)

    def test_collapsed_groups_save_focused_filename_when_focus_changed_in_session(self) -> None:
        """포커스가 바뀐 뒤 모든 그룹을 접고 저장해도 설정과 폴더 기록에 그 파일명이 남음"""
        root_key = normalize_root_key(self.root)
        self.assertEqual(load_table_view_state(root_key), {})
        self.assertEqual(load_app_state().ui.layout.table_current_filename, "")
        self.table.set_current_row(1)
        _APP.processEvents()
        self.assertEqual(self.table.focused_video_filename, "b.mp4")
        self.table.group_model.set_group_by(GROUP_BY_FOLDER)
        self.table.group_model.collapse_all_groups()
        _APP.processEvents()
        row_count = self.table.group_model.rowCount()
        self.assertGreater(row_count, 0)
        self.assertTrue(
            all(self.table.group_model.is_group_row(row) for row in range(row_count))
        )

        self.session.persistence.save_window_state(self.window, self.table, report=_report(self.root))

        self.assertEqual(load_app_state().ui.layout.table_current_filename, "b.mp4")
        self.assertEqual(load_table_view_state(root_key)[VIEW_STATE_FOCUS_FILENAME_KEY], "b.mp4")

    def test_clicked_row_focus_survives_collapse_and_save(self) -> None:
        """저장된 포커스가 없는 폴더에서 왼쪽 클릭한 행을 접은 뒤 저장해도 포커스 파일명이 남음을 검증"""
        root_key = normalize_root_key(self.root)
        self.assertEqual(load_table_view_state(root_key), {})
        viewport = self.table.viewport()
        assert viewport is not None
        rect = self.table.visualRect(self.table.group_model.index(1, 0))
        _send_mouse_click(viewport, Qt.MouseButton.LeftButton, pos=rect.center())
        _APP.processEvents()
        self.assertEqual(self.table.focused_video_filename, "b.mp4")
        self.table.group_model.set_group_by(GROUP_BY_FOLDER)
        self.table.group_model.collapse_all_groups()
        _APP.processEvents()

        self.session.persistence.save_window_state(self.window, self.table, report=_report(self.root))

        self.assertEqual(load_app_state().ui.layout.table_current_filename, "b.mp4")
        self.assertEqual(load_table_view_state(root_key)[VIEW_STATE_FOCUS_FILENAME_KEY], "b.mp4")

    def test_collapsed_groups_without_observed_focus_keep_saved_focus_record(self) -> None:
        """로드 뒤 포커스를 본 적 없이 모든 그룹을 접고 저장하면 이전에 저장한 포커스를 유지"""
        root_key = normalize_root_key(self.root)
        save_table_view_state(root_key, {VIEW_STATE_FOCUS_FILENAME_KEY: "older.mp4"})
        self.session.state.ui.layout.table_current_filename = "older.mp4"
        self.table.group_model.set_group_by(GROUP_BY_FOLDER)
        self.table.group_model.collapse_all_groups()
        _APP.processEvents()
        self.assertEqual(self.table.focused_video_filename, "")

        self.session.persistence.save_window_state(self.window, self.table, report=_report(self.root))

        self.assertEqual(load_app_state().ui.layout.table_current_filename, "older.mp4")
        self.assertEqual(load_table_view_state(root_key)[VIEW_STATE_FOCUS_FILENAME_KEY], "older.mp4")

    def test_preset_columns_round_trip_through_the_saved_state(self) -> None:
        """바꾼 열 순서와 프리셋 배치가 저장되고 새 표에 같은 순서로 복원되는지 검증"""
        header = self.table.filter_header
        header.layout_edit_started.emit()
        header.moveSection(header.visualIndex(VideoTableModel.COL_REASON), 1)
        header.layout_edit_finished.emit()
        self.session.persistence.save_window_state(self.window, self.table)

        state = load_app_state()
        saved = decode_column_layouts(state.ui.layout.table_header_state)
        assert saved is not None
        self.assertEqual(saved[ColumnId.REASON].order, 1)
        self.assertIn(state.ui.layout.column_preset, state.ui.layout.column_preset_layouts)

        window = QMainWindow()
        self.addCleanup(window.close)
        table = VideoTableView(parent=window)
        self.addCleanup(table.close)
        restore_window_ui_state(window, state.ui.layout, table)
        self.assertEqual(table.filter_header.visualIndex(VideoTableModel.COL_REASON), 1)
        self.assertEqual(table.filter_header.visualIndex(VideoTableModel.COL_NAME), 0)

    def test_empty_table_keeps_the_previous_top_position(self) -> None:
        """빈 표를 저장하면 맨 위 행이 없으므로 이전에 저장한 시작 위치를 유지"""
        self.session.state.ui.layout.table_top_filename = "older.mp4"
        self.session.state.ui.layout.table_top_row = 12
        self.table.table_model.set_data_source([])
        _APP.processEvents()

        self.session.persistence.save_window_state(self.window, self.table)

        state = load_app_state()
        self.assertEqual(state.ui.layout.table_top_filename, "older.mp4")
        self.assertEqual(state.ui.layout.table_top_row, 12)

    def test_restore_table_state_retries_cleaned_record_write_after_failure(self) -> None:
        """복원 중 사라진 열 필터를 정리한 저장이 실패하면 dirty로 남아 다음 persist에서 다시 기록"""
        key = normalize_root_key(self.root)
        stale = UiFilterState(
            columns={
                "action": ColumnFilterSnapshot(selected_values=("품질 23.9 인코딩",))
            }
        )
        save_table_view_state(
            key,
            {
                VIEW_STATE_VIEW_FILTERS_KEY: filter_state_to_dict(stale),
                VIEW_STATE_CHIP_FILTERS_KEY: {"review": False, "vary": False},
            },
        )
        self.session.persistence.load_folder_view_state(self.root)
        with mock.patch.object(
            persistence_module, "save_table_view_state", return_value=False
        ) as failing:
            self.session.persistence.restore_table_state(
                self.table.proxy_model, self.table
            )
        failing.assert_called_once()
        self.assertTrue(self.session.persistence._view_state_dirty)
        self.assertEqual(self.session.view_filters.columns, {})
        still_stale = filter_state_from_dict(
            load_table_view_state(key)[VIEW_STATE_VIEW_FILTERS_KEY]
        )
        self.assertIn("action", still_stale.columns)

        with mock.patch.object(
            persistence_module, "save_table_view_state", wraps=save_table_view_state
        ) as writer:
            self.session.persistence.persist()
        writer.assert_called_once()
        self.assertFalse(self.session.persistence._view_state_dirty)
        cleaned = filter_state_from_dict(
            load_table_view_state(key)[VIEW_STATE_VIEW_FILTERS_KEY]
        )
        self.assertEqual(cleaned.columns, {})


def _many_report(root_dir: str, prefix: str, count: int = 60) -> SummaryReport:
    """세로 스크롤이 생길 만큼 많은 행을 가진 요약 리포트"""
    evaluations = [
        make_eval(video=make_video(filename=f"{prefix}{index:03d}.mp4"))
        for index in range(count)
    ]
    return make_report(evaluations, root_dir=root_dir)


class FolderSwitchViewStateTests(GuiWindowTestCase):
    """폴더 전환에서 맨 위 행과 포커스 행을 폴더별로 저장하고 복원하는지 검증"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        isolate_app_state(self, self.root)
        self.dir_a = os.path.join(self.root, "a")
        self.dir_b = os.path.join(self.root, "b")
        os.makedirs(self.dir_a)
        os.makedirs(self.dir_b)

    def _open_window(self) -> MainWindow:
        mw = MainWindow(classifier=build_session(root_dir=self.dir_a))
        self.addCleanup(mw.close)
        mw.resize(1000, 600)
        mw.show()
        return mw

    def _load_report(self, mw: MainWindow, report: SummaryReport) -> None:
        mw.apply_report(report)
        view = mw.table_view
        expected = len(report.evaluations)
        self.assertTrue(
            wait_until(lambda: view.proxy_model.rowCount() == expected, timeout_ms=1000),
            f"행 수가 {expected}가 아님: {view.proxy_model.rowCount()}",
        )
        bar = view.verticalScrollBar()
        assert bar is not None
        self.assertTrue(wait_until(lambda: bar.maximum() > 0, timeout_ms=1000))

    def test_switch_a_b_a_restores_top_and_focus_while_b_starts_at_top(self) -> None:
        """A에서 스크롤과 포커스를 둔 채 B로 갔다가 A로 돌아오면 A의 위치가 복원되고 B는 맨 위에서 시작"""
        report_a = _many_report(self.dir_a, "a")
        report_b = _many_report(self.dir_b, "b")
        mw = self._open_window()
        self._load_report(mw, report_a)
        view = mw.table_view
        view.set_current_row(35)
        _APP.processEvents()
        self.assertEqual(filename_at_row(view, view.currentIndex().row()), "a035.mp4")
        view.scrollTo(view.group_model.index(20, 0), view.ScrollHint.PositionAtTop)
        self.assertTrue(wait_until(lambda: view.rowAt(0) == 20, timeout_ms=1000))
        self.assertEqual(view.top_visible_row_key(), ("a020.mp4", 20))

        mw.set_working_directory(self.dir_b)
        self._load_report(mw, report_b)
        self.assertEqual(load_table_view_state(normalize_root_key(self.dir_a))[VIEW_STATE_TOP_FILENAME_KEY], "a020.mp4")
        self.assertEqual(load_table_view_state(normalize_root_key(self.dir_a))[VIEW_STATE_FOCUS_FILENAME_KEY], "a035.mp4")
        self.assertTrue(
            wait_until(lambda: view.rowAt(0) == 0, timeout_ms=1000),
            f"B의 맨 위 행이 0이 아님: {view.rowAt(0)}",
        )
        top_b = view.top_visible_row_key()
        assert top_b is not None
        self.assertEqual(top_b[0], "b000.mp4")

        mw.set_working_directory(self.dir_a)
        self._load_report(mw, report_a)
        self.assertTrue(
            wait_until(lambda: view.rowAt(0) == 20, timeout_ms=1000),
            f"A의 맨 위 행이 20이 아님: {view.rowAt(0)}",
        )
        self.assertEqual(view.top_visible_row_key(), ("a020.mp4", 20))
        self.assertTrue(
            wait_until(
                lambda: filename_at_row(view, view.currentIndex().row()) == "a035.mp4",
                timeout_ms=1000,
            ),
            f"A의 포커스 행이 a035.mp4가 아님: {filename_at_row(view, view.currentIndex().row())}",
        )

    def test_missing_saved_filenames_fall_back_to_top_without_error(self) -> None:
        """저장한 맨 위/포커스 파일명이 사라졌으면 오류 없이 맨 위 행과 포커스로 대체"""
        save_table_view_state(
            normalize_root_key(self.dir_a),
            {
                VIEW_STATE_TOP_FILENAME_KEY: "renamed.mp4",
                VIEW_STATE_FOCUS_FILENAME_KEY: "deleted.mp4",
            },
        )
        report = _many_report(self.dir_a, "v", 30)
        coordinator = SessionCoordinator(None, "")
        self.addCleanup(coordinator.close)
        view = VideoTableView()
        view.resize(600, 300)
        view.show()
        self.addCleanup(view.close)
        coordinator.persistence.restore_pending_view_state(self.dir_a, view)
        view.table_model.set_data_source(report.evaluations, root_dir=self.dir_a)
        _APP.processEvents()
        self.assertTrue(wait_until(lambda: view.rowAt(0) == 0, timeout_ms=1000))
        self.assertEqual(filename_at_row(view, view.rowAt(0)), "v000.mp4")
        self.assertTrue(
            wait_until(
                lambda: filename_at_row(view, view.currentIndex().row()) == "v000.mp4",
                timeout_ms=1000,
            )
        )


def _grouped_report(root_dir: str, group_a: str, group_b: str) -> SummaryReport:
    """폴더 묶기와 접힘을 확인할 두 그룹짜리 요약 리포트"""
    evaluations = [
        make_eval(video=make_video(filename=f"{group_a}/one.mp4", codec="h264")),
        make_eval(video=make_video(filename=f"{group_a}/two.mp4", codec="h264")),
        make_eval(video=make_video(filename=f"{group_b}/three.mp4", codec="hevc")),
        make_eval(video=make_video(filename=f"{group_b}/four.mp4", codec="hevc")),
    ]
    return make_report(evaluations, root_dir=root_dir)


class ViewFilterResetTests(GuiTestCase):
    """실제 세션과 샌드박스 저장소로 현재 폴더 보기 필터 초기화를 검증"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        isolate_app_state(self, self.root)
        self.dir_a = os.path.join(self.root, "a")
        os.makedirs(self.dir_a)

    def _configured_coordinator(self) -> SessionCoordinator:
        """현재 폴더의 필터, 정렬, 묶기, 칩을 채운 실제 세션 조율자"""
        coordinator = SessionCoordinator(None, "")
        self.addCleanup(coordinator.close)
        coordinator.persistence.load_folder_view_state(self.dir_a)
        filters = coordinator.view_filters
        filters.search = "mp4"
        filters.columns = {"codec": ColumnFilterSnapshot(selected_values=("h264",))}
        filters.sort_keys = [("name", False)]
        filters.group_by = GROUP_BY_FOLDER
        filters.collapsed_groups = {GROUP_BY_FOLDER: ["a"]}
        coordinator.persistence.sync_chip_filters(review=True, vary=True)
        return coordinator

    def _assert_reset_record(self, coordinator: SessionCoordinator) -> None:
        """초기화된 상태와 폴더 레코드가 모두 기본값인지 검증"""
        coordinator.persistence.flush_folder_view_state()
        self.assertEqual(coordinator.view_filters, UiFilterState())
        record = load_table_view_state(normalize_root_key(self.dir_a))
        self.assertEqual(
            filter_state_from_dict(record[VIEW_STATE_VIEW_FILTERS_KEY]), UiFilterState()
        )
        self.assertEqual(record[VIEW_STATE_CHIP_FILTERS_KEY], {"review": False, "vary": False})

    def test_coordinator_reset_view_filters_clears_real_session_state(self) -> None:
        """SessionCoordinator.reset_view_filters가 실제 영속화 객체의 현재 폴더 상태를 비움"""
        coordinator = self._configured_coordinator()
        coordinator.reset_view_filters()
        self._assert_reset_record(coordinator)

    def test_persistence_reset_view_filters_clears_real_session_state(self) -> None:
        """SessionPersistence.reset_view_filters가 실제 저장소에 기본값을 기록"""
        coordinator = self._configured_coordinator()
        coordinator.persistence.reset_view_filters()
        self._assert_reset_record(coordinator)

    def test_reset_current_folder_view_state_retries_write_after_failure(self) -> None:
        """현재 폴더 보기 상태 초기화 저장이 실패하면 dirty로 남아 다음 flush에서 다시 기록"""
        coordinator = self._configured_coordinator()
        persistence = coordinator.persistence
        persistence.persist_folder_view_state()
        key = normalize_root_key(self.dir_a)
        with mock.patch.object(
            persistence_module, "save_table_view_state", return_value=False
        ) as failing:
            persistence.reset_current_folder_view_state()
        failing.assert_called_once()
        self.assertTrue(persistence._view_state_dirty)
        stale = filter_state_from_dict(
            load_table_view_state(key)[VIEW_STATE_VIEW_FILTERS_KEY]
        )
        self.assertEqual(stale.search, "mp4")

        with mock.patch.object(
            persistence_module, "save_table_view_state", wraps=save_table_view_state
        ) as writer:
            persistence.flush_folder_view_state()
        writer.assert_called_once()
        self.assertFalse(persistence._view_state_dirty)
        record = load_table_view_state(key)
        self.assertEqual(
            filter_state_from_dict(record[VIEW_STATE_VIEW_FILTERS_KEY]), UiFilterState()
        )
        self.assertEqual(record[VIEW_STATE_CHIP_FILTERS_KEY], {"review": False, "vary": False})

    def test_legacy_filters_stay_until_migration_write_succeeds(self) -> None:
        """옛 필터 마이그레이션 저장이 실패하면 옛 필터를 남기고 다음 저장에서 다시 기록"""
        legacy = UiFilterState(search="mp4")
        save_app_state(AppState(ui=UiState(filters=legacy)))
        coordinator = SessionCoordinator(None, "")
        self.addCleanup(coordinator.close)
        persistence = coordinator.persistence
        with mock.patch.object(
            persistence_module, "save_table_view_state", return_value=False
        ):
            persistence.load_folder_view_state(self.dir_a)
        self.assertEqual(coordinator.state.ui.filters.search, "mp4")
        key = normalize_root_key(self.dir_a)
        self.assertEqual(load_table_view_state(key), {})

        with mock.patch.object(
            persistence_module, "save_table_view_state", wraps=save_table_view_state
        ) as writer:
            persistence.persist()

        writer.assert_called_once()
        self.assertEqual(coordinator.state.ui.filters, UiFilterState())
        record = load_table_view_state(key)
        self.assertEqual(
            filter_state_from_dict(record[VIEW_STATE_VIEW_FILTERS_KEY]).search, "mp4"
        )


class FolderViewStateFilterTests(GuiWindowTestCase):
    """폴더 전환, 앱 재시작, 업그레이드 승계에서 보기 필터 상태 레코드가 폴더별로 복원되는지 검증"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        isolate_app_state(self, self.root)
        self.dir_a = os.path.join(self.root, "a")
        self.dir_b = os.path.join(self.root, "b")
        os.makedirs(self.dir_a)
        os.makedirs(self.dir_b)
        self.report_a = _grouped_report(self.dir_a, "a", "b")
        self.report_b = _grouped_report(self.dir_b, "x", "y")

    def _open_window(self, root_dir: str) -> MainWindow:
        mw = MainWindow(classifier=build_session(root_dir=root_dir))
        self.addCleanup(mw.close)
        mw.resize(1000, 600)
        mw.show()
        return mw

    def _load(self, mw: MainWindow, report: SummaryReport) -> None:
        mw.apply_report(report)
        # - 화질 분석 캐시 워커가 시험용 표시 집합을 빈 값으로 덮지 않게 멈춤
        mw.frame_analysis._cache.cancel()
        _APP.processEvents()
        expected = len(report.evaluations)
        self.assertTrue(
            wait_until(lambda: mw.table_model.rowCount() == expected, timeout_ms=1000),
            f"행 수가 {expected}가 아님: {mw.table_model.rowCount()}",
        )

    def _configure_view_a(self, mw: MainWindow) -> ColumnFilterRule:
        mw.table_model.apply_frame_snapshot(review_flagged=["a/one.mp4"])
        mw.proxy_model.sort(VideoTableModel.COL_BITRATE, Qt.SortOrder.AscendingOrder)
        mw.proxy_model.sort(VideoTableModel.COL_NAME, Qt.SortOrder.DescendingOrder)
        mw.filter_bar.search_edit.setText("mp4")
        mw.filter_bar.flush_pending()
        rule = ColumnFilterRule(selected_values=frozenset({"h264"}))
        mw.proxy_model.set_column_filter(VideoTableModel.COL_CODEC, rule)
        grouping = mw.table_display.row_grouping
        assert grouping is not None
        grouping.apply_group_by(GROUP_BY_FOLDER)
        mw.filter_bar.set_review_flagged_count(1)
        mw.filter_bar.btn_review_filter.click()
        _APP.processEvents()
        mw.table_view.group_model.toggle_group(0)
        self.assertEqual(mw.table_view.group_model.collapsed_labels, ["a"])
        mw.proxy_model.add_sticky({"a/one.mp4": "manual"})
        self.assertEqual(mw.proxy_model.sticky_acknowledged(), {"a/one.mp4": "manual"})
        return rule

    def _assert_a_restored(self, mw: MainWindow, rule: ColumnFilterRule) -> None:
        self.assertTrue(
            wait_until(
                lambda: mw.table_view.group_model.collapsed_labels == ["a"],
                timeout_ms=1000,
            ),
            f"접힌 그룹이 복원되지 않음: {mw.table_view.group_model.collapsed_labels}",
        )
        self.assertEqual(
            mw.proxy_model.sort_stack,
            [
                (VideoTableModel.COL_NAME, Qt.SortOrder.DescendingOrder),
                (VideoTableModel.COL_BITRATE, Qt.SortOrder.AscendingOrder),
            ],
        )
        self.assertEqual(mw.filter_bar.search_edit.text(), "mp4")
        self.assertEqual(mw.proxy_model.search_text, "mp4")
        self.assertEqual(mw.proxy_model.get_column_filter(VideoTableModel.COL_CODEC), rule)
        grouping = mw.table_display.row_grouping
        assert grouping is not None
        self.assertEqual(grouping.group_by, GROUP_BY_FOLDER)
        self.assertTrue(mw.filter_bar.review_filter_enabled)
        self.assertTrue(mw.proxy_model.review_only)
        self.assertFalse(mw.proxy_model.vary_only)
        self.assertEqual(mw.proxy_model.sticky_acknowledged(), {})

    def _assert_defaults(self, mw: MainWindow) -> None:
        self.assertEqual(mw.proxy_model.sort_stack, [])
        self.assertEqual(mw.filter_bar.search_edit.text(), "")
        self.assertEqual(mw.proxy_model.search_text, "")
        self.assertEqual(mw.proxy_model.active_column_filter_count(), 0)
        grouping = mw.table_display.row_grouping
        assert grouping is not None
        self.assertEqual(grouping.group_by, GROUP_BY_NONE)
        self.assertEqual(mw.table_view.group_model.collapsed_labels, [])
        self.assertFalse(mw.filter_bar.review_filter_enabled)
        self.assertFalse(mw.filter_bar.vary_filter_enabled)
        self.assertFalse(mw.proxy_model.review_only)
        self.assertFalse(mw.proxy_model.vary_only)

    def test_switch_a_b_a_restores_all_view_filter_state_without_pins(self) -> None:
        """A의 정렬, 검색, 열 필터, 묶기/접힘, 칩이 B 기본값을 거쳐 A로 돌아올 때 복원되고 고정은 풀림"""
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)
        rule = self._configure_view_a(mw)
        self.assertEqual(mw.proxy_model.sticky_acknowledged(), {"a/one.mp4": "manual"})

        mw.set_working_directory(self.dir_b)
        self._load(mw, self.report_b)
        self._assert_defaults(mw)
        self.assertEqual(mw.proxy_model.sticky_acknowledged(), {})

        mw.set_working_directory(self.dir_a)
        self._load(mw, self.report_a)
        mw.table_model.apply_frame_snapshot(review_flagged=["a/one.mp4"])
        mw.filter_bar.set_review_flagged_count(1)
        _APP.processEvents()
        self._assert_a_restored(mw, rule)

    def test_leaving_collapsed_groups_keeps_focus_record_and_expand_restores_focus(self) -> None:
        """모든 그룹을 접은 채 폴더를 떠나도 포커스 기록이 남고 펼치면 저장한 영상으로 바로 포커스가 감"""
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)
        view = mw.table_view
        grouping = mw.table_display.row_grouping
        assert grouping is not None
        grouping.apply_group_by(GROUP_BY_FOLDER)
        _APP.processEvents()
        focus_row = next(
            row
            for row in range(view.group_model.rowCount())
            if filename_at_row(view, row) == "a/two.mp4"
        )
        view.set_current_row(focus_row)
        _APP.processEvents()
        self.assertEqual(filename_at_row(view, view.currentIndex().row()), "a/two.mp4")
        key_a = normalize_root_key(self.dir_a)

        mw.set_working_directory(self.dir_b)
        self._load(mw, self.report_b)
        mw.set_working_directory(self.dir_a)
        self._load(mw, self.report_a)
        self.assertTrue(
            wait_until(lambda: view.group_model.group_by == GROUP_BY_FOLDER, timeout_ms=1000)
        )
        self.assertTrue(
            wait_until(
                lambda: filename_at_row(view, view.currentIndex().row()) == "a/two.mp4",
                timeout_ms=1000,
            )
        )

        view.group_model.collapse_all_groups()
        _APP.processEvents()
        self.assertTrue(
            all(
                view.group_model.is_group_row(row)
                for row in range(view.group_model.rowCount())
            )
        )
        self.assertIsNotNone(view.top_visible_row_key())
        mw.set_working_directory(self.dir_b)
        self._load(mw, self.report_b)
        self.assertEqual(
            load_table_view_state(key_a)[VIEW_STATE_FOCUS_FILENAME_KEY], "a/two.mp4"
        )

        mw.set_working_directory(self.dir_a)
        self._load(mw, self.report_a)
        self.assertTrue(
            wait_until(
                lambda: view.group_model.collapsed_labels == ["a", "b"],
                timeout_ms=1000,
            )
        )
        self.assertFalse(view.group_model.is_group_index(view.currentIndex()))
        view.group_model.expand_all_groups()
        self.assertEqual(
            filename_at_row(view, view.currentIndex().row()), "a/two.mp4"
        )

    def test_close_with_all_groups_collapsed_persists_latest_focused_filename(self) -> None:
        """비첫 영상에 포커스를 둔 뒤 모든 그룹을 접고 창을 닫아도 설정과 폴더 기록에 포커스가 남음"""
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)
        view = mw.table_view
        key_a = normalize_root_key(self.dir_a)
        grouping = mw.table_display.row_grouping
        assert grouping is not None
        grouping.apply_group_by(GROUP_BY_FOLDER)
        _APP.processEvents()
        focus_row = next(
            row
            for row in range(view.group_model.rowCount())
            if filename_at_row(view, row) == "a/two.mp4"
        )
        view.set_current_row(focus_row)
        _APP.processEvents()
        self.assertEqual(view.focused_video_filename, "a/two.mp4")
        view.group_model.collapse_all_groups()
        _APP.processEvents()
        self.assertTrue(
            all(
                view.group_model.is_group_row(row)
                for row in range(view.group_model.rowCount())
            )
        )

        mw.close()
        _APP.processEvents()

        self.assertEqual(load_app_state().ui.layout.table_current_filename, "a/two.mp4")
        self.assertEqual(load_table_view_state(key_a)[VIEW_STATE_FOCUS_FILENAME_KEY], "a/two.mp4")

    def test_first_seen_folder_starts_from_defaults(self) -> None:
        """처음 여는 폴더는 저장된 레코드가 없어 모두 기본값으로 시작"""
        mw = self._open_window(self.dir_b)
        self._load(mw, self.report_b)
        self._assert_defaults(mw)

    def test_leaving_configured_folder_shows_defaults_on_new_folder(self) -> None:
        """필터를 걸어 둔 폴더 A를 떠나 처음 보는 폴더 B로 가면 B는 기본값으로 시작하고 기록도 만들지 않음"""
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)
        self._configure_view_a(mw)

        mw.set_working_directory(self.dir_b)
        self._load(mw, self.report_b)

        self._assert_defaults(mw)
        self.assertEqual(load_table_view_state(normalize_root_key(self.dir_b)), {})

    def test_full_settings_reset_writes_defaults_for_current_folder(self) -> None:
        """전체 초기화가 현재 폴더의 보기 필터 상태를 기본값으로 비우고 레코드에도 기본값을 기록"""
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)
        self._configure_view_a(mw)
        mw._session.persistence.snapshot_folder_view_state(
            mw.filter_bar, mw.proxy_model, mw.table_view
        )
        mw._session.persistence.flush_folder_view_state()
        key_a = normalize_root_key(self.dir_a)
        saved = load_table_view_state(key_a)
        self.assertNotEqual(
            filter_state_from_dict(saved[VIEW_STATE_VIEW_FILTERS_KEY]), UiFilterState()
        )

        mw.settings_change.on_settings_reset(AppState())
        _APP.processEvents()

        record = load_table_view_state(key_a)
        self.assertEqual(
            filter_state_from_dict(record[VIEW_STATE_VIEW_FILTERS_KEY]), UiFilterState()
        )
        self.assertEqual(record[VIEW_STATE_CHIP_FILTERS_KEY], {"review": False, "vary": False})
        self._assert_defaults(mw)

    def test_stale_saved_column_value_is_dropped_with_notice_and_record_cleaned(self) -> None:
        """사라진 열 필터 값은 A 진입 때 앱 재시작과 같은 안내로 버리고 레코드를 고쳐 다시 안내하지 않음"""
        key_a = normalize_root_key(self.dir_a)
        stale = UiFilterState(
            columns={
                "action": ColumnFilterSnapshot(selected_values=("품질 23.9 인코딩",))
            }
        )
        save_table_view_state(
            key_a,
            {
                VIEW_STATE_VIEW_FILTERS_KEY: filter_state_to_dict(stale),
                VIEW_STATE_CHIP_FILTERS_KEY: {"review": False, "vary": False},
            },
        )
        mw = self._open_window(self.dir_b)
        self._load(mw, self.report_b)

        with self.assertLogs(_TABLE_STATE_LOGGER, level="INFO") as logs:
            mw.set_working_directory(self.dir_a)
            self._load(mw, self.report_a)
        self.assertIn("권장 처리", logs.output[0])
        self.assertEqual(mw.proxy_model.active_column_filter_count(), 0)
        cleaned = filter_state_from_dict(
            load_table_view_state(key_a)[VIEW_STATE_VIEW_FILTERS_KEY]
        )
        self.assertEqual(cleaned.columns, {})

        mw.set_working_directory(self.dir_b)
        self._load(mw, self.report_b)
        with self.assertNoLogs(_TABLE_STATE_LOGGER, level="INFO"):
            mw.set_working_directory(self.dir_a)
            self._load(mw, self.report_a)

    def test_active_frame_hdr_filter_survives_folder_round_trip(self) -> None:
        """HDR만 고른 활성 화면 필터가 A -> B -> A 전환 뒤에도 유지되는지 검증"""
        report_a = make_report(
            [
                make_eval(video=make_video(filename="hdr.mp4"), smart_action=SmartAction.PASS_HDR),
                make_eval(video=make_video(filename="plain.mp4")),
            ],
            root_dir=self.dir_a,
        )
        mw = self._open_window(self.dir_a)
        self._load(mw, report_a)
        rule = ColumnFilterRule(selected_values=frozenset({ACTIVE_FRAME_HDR_TEXT}))
        mw.proxy_model.set_column_filter(ACTIVE_FRAME_COLUMN, rule)
        _APP.processEvents()
        self.assertEqual(mw.proxy_model.rowCount(), 1)

        mw.set_working_directory(self.dir_b)
        self._load(mw, self.report_b)
        mw.set_working_directory(self.dir_a)
        self._load(mw, report_a)

        self.assertEqual(mw.proxy_model.get_column_filter(ACTIVE_FRAME_COLUMN), rule)
        self.assertEqual(mw.proxy_model.rowCount(), 1)

    def test_restart_restores_current_folder_record(self) -> None:
        """앱을 다시 열어도 현재 폴더의 레코드에서 정렬, 검색, 열 필터, 묶기/접힘, 칩을 복원"""
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)
        rule = self._configure_view_a(mw)
        mw.close()
        _APP.processEvents()

        restarted = self._open_window(self.dir_a)
        self._load(restarted, self.report_a)
        restarted.table_model.apply_frame_snapshot(review_flagged=["a/one.mp4"])
        restarted.filter_bar.set_review_flagged_count(1)
        _APP.processEvents()
        self._assert_a_restored(restarted, rule)

    def test_legacy_app_state_filters_migrate_once_to_current_folder(self) -> None:
        """설정 파일에만 있던 옛 필터 상태가 현재 폴더 레코드로 한 번 옮겨지고 다른 폴더로 번지지 않음"""
        legacy = UiFilterState(
            search="mp4",
            columns={"codec": ColumnFilterSnapshot(selected_values=("h264",))},
            sort_keys=[("name", False)],
            group_by=GROUP_BY_FOLDER,
            collapsed_groups={GROUP_BY_FOLDER: ["a"]},
        )
        save_app_state(AppState(ui=UiState(filters=legacy)))
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)
        self.assertEqual(mw.filter_bar.search_edit.text(), "mp4")
        self.assertEqual(
            mw.proxy_model.get_column_filter(VideoTableModel.COL_CODEC),
            ColumnFilterRule(selected_values=frozenset({"h264"})),
        )
        self.assertEqual(
            mw.proxy_model.sort_stack,
            [(VideoTableModel.COL_NAME, Qt.SortOrder.DescendingOrder)],
        )
        grouping = mw.table_display.row_grouping
        assert grouping is not None
        self.assertEqual(grouping.group_by, GROUP_BY_FOLDER)
        self.assertTrue(
            wait_until(
                lambda: mw.table_view.group_model.collapsed_labels == ["a"],
                timeout_ms=1000,
            )
        )
        key_a = normalize_root_key(self.dir_a)
        record = load_table_view_state(key_a)
        migrated = filter_state_from_dict(record[VIEW_STATE_VIEW_FILTERS_KEY])
        self.assertEqual(migrated.search, "mp4")
        self.assertEqual(
            migrated.columns,
            {"codec": ColumnFilterSnapshot(selected_values=("h264",))},
        )
        self.assertEqual(record[VIEW_STATE_CHIP_FILTERS_KEY], {"review": False, "vary": False})

        mw.set_working_directory(self.dir_b)
        self._load(mw, self.report_b)
        self._assert_defaults(mw)
        mw.set_working_directory(self.dir_a)
        self._load(mw, self.report_a)
        self.assertEqual(mw.filter_bar.search_edit.text(), "mp4")
        self.assertEqual(load_app_state().ui.filters.search, "")
        mw.close()
        _APP.processEvents()
        self.assertEqual(load_app_state().ui.filters.search, "")

        save_app_state(AppState(ui=UiState(filters=UiFilterState(search="other"))))
        reopened = self._open_window(self.dir_a)
        self._load(reopened, self.report_a)
        self.assertEqual(reopened.filter_bar.search_edit.text(), "mp4")
        self.assertEqual(load_table_view_state(key_a), record)

    def test_full_settings_reset_without_folder_discards_legacy_filters(self) -> None:
        """폴더 없는 업그레이드 시작에서 전체 초기화 뒤 폴더를 고르면 초기화 전 옛 필터가 옮겨지지 않음"""
        save_app_state(AppState(ui=UiState(filters=UiFilterState(search="mp4"))))
        mw = MainWindow()
        self.addCleanup(mw.close)

        mw.settings_change.on_settings_reset(AppState())
        _APP.processEvents()
        mw.set_working_directory(self.dir_a)
        self._load(mw, self.report_a)

        self.assertEqual(mw.filter_bar.search_edit.text(), "")
        self.assertEqual(load_table_view_state(normalize_root_key(self.dir_a)), {})

    def test_unpicked_legacy_filters_survive_exit_until_first_folder_migration(self) -> None:
        """폴더 없는 업그레이드 시작에서 앱을 닫아도 옛 필터가 설정에 남아 다음 첫 폴더로 옮겨짐"""
        save_app_state(AppState(ui=UiState(filters=UiFilterState(search="mp4"))))
        first = MainWindow()
        self.addCleanup(first.close)
        first._session.persist()
        self.assertEqual(load_app_state().ui.filters.search, "mp4")
        first.close()
        _APP.processEvents()
        self.assertEqual(load_app_state().ui.filters.search, "mp4")

        reopened = self._open_window(self.dir_a)
        self._load(reopened, self.report_a)
        self.assertEqual(reopened.filter_bar.search_edit.text(), "mp4")
        record = load_table_view_state(normalize_root_key(self.dir_a))
        self.assertEqual(
            filter_state_from_dict(record[VIEW_STATE_VIEW_FILTERS_KEY]).search, "mp4"
        )

    def test_restored_chip_clears_when_view_state_restores_without_report(self) -> None:
        """분석 리포트가 비워진 채 폴더 보기 상태만 복원돼도 켜 둔 칩은 대상 수 규칙에 맞춰 꺼짐"""
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)
        self._configure_view_a(mw)
        self.assertIsNotNone(mw.current_report)

        mw._clear_analysis_view()
        self.assertIsNone(mw.current_report)
        self.assertTrue(mw.filter_bar.review_filter_enabled)
        mw.frame_analysis.reload_cached()
        _APP.processEvents()

        self.assertFalse(mw.filter_bar.review_filter_enabled)
        self.assertTrue(mw.filter_bar.btn_review_filter.isHidden())
        self.assertFalse(mw.proxy_model.review_only)
        self.assertFalse(mw.proxy_model.vary_only)

    def test_restored_chip_clears_at_startup_without_stored_analysis(self) -> None:
        """시작 폴더에 저장한 칩이 켜져 있어도 복원할 분석 결과가 없으면 칩을 꺼 둠"""
        save_table_view_state(
            normalize_root_key(self.dir_a),
            {
                VIEW_STATE_VIEW_FILTERS_KEY: filter_state_to_dict(UiFilterState()),
                VIEW_STATE_CHIP_FILTERS_KEY: {"review": True, "vary": True},
            },
        )
        mw = self._open_window(self.dir_a)
        self.assertTrue(
            wait_until(lambda: not mw.filter_bar.review_filter_enabled, timeout_ms=1000)
        )
        self.assertIsNone(mw.current_report)
        self.assertFalse(mw.filter_bar.vary_filter_enabled)
        self.assertFalse(mw.proxy_model.review_only)
        self.assertFalse(mw.proxy_model.vary_only)

    def test_no_report_folder_switch_clears_saved_chips_and_proxy_filters(self) -> None:
        """분석 결과가 없는 폴더로 전환하면 저장된 칩 켜짐이 대상 수 0 규칙으로 꺼지고 프록시도 풀림"""
        key_b = normalize_root_key(self.dir_b)
        save_table_view_state(
            key_b,
            {
                VIEW_STATE_VIEW_FILTERS_KEY: filter_state_to_dict(UiFilterState()),
                VIEW_STATE_CHIP_FILTERS_KEY: {"review": True, "vary": True},
            },
        )
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)

        mw.set_working_directory(self.dir_b)
        _APP.processEvents()

        self.assertIsNone(mw.current_report)
        self.assertFalse(mw.filter_bar.review_filter_enabled)
        self.assertFalse(mw.filter_bar.vary_filter_enabled)
        self.assertTrue(mw.filter_bar.btn_review_filter.isHidden())
        self.assertTrue(mw.filter_bar.btn_vary_filter.isHidden())
        self.assertFalse(mw.proxy_model.review_only)
        self.assertFalse(mw.proxy_model.vary_only)

    def test_leaving_folder_before_counts_keeps_saved_chip_flags_in_record(self) -> None:
        """대상 수가 오기 전에 폴더를 떠나도 복원 중인 칩 켜짐이 기록에서 False로 덮이지 않음"""
        key_a = normalize_root_key(self.dir_a)
        save_table_view_state(
            key_a,
            {
                VIEW_STATE_VIEW_FILTERS_KEY: filter_state_to_dict(UiFilterState()),
                VIEW_STATE_CHIP_FILTERS_KEY: {"review": True, "vary": True},
            },
        )
        mw = self._open_window(self.dir_a)
        self.assertEqual(mw.filter_bar.chip_filters_for_snapshot(), (True, True))

        mw.set_working_directory(self.dir_b)
        _APP.processEvents()

        record = load_table_view_state(key_a)
        self.assertEqual(record[VIEW_STATE_CHIP_FILTERS_KEY], {"review": True, "vary": True})

    def test_apply_settings_root_change_clears_restored_chips_without_report(self) -> None:
        """apply_settings로 작업 폴더를 바꾸면 복원 흐름을 시작하고 리포트가 없으면 칩을 꺼 둠"""
        key_b = normalize_root_key(self.dir_b)
        save_table_view_state(
            key_b,
            {
                VIEW_STATE_VIEW_FILTERS_KEY: filter_state_to_dict(UiFilterState()),
                VIEW_STATE_CHIP_FILTERS_KEY: {"review": True, "vary": True},
            },
        )
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)

        mw.settings_change.apply_settings(ClassifierConfig(), self.dir_b)
        _APP.processEvents()

        self.assertEqual(os.path.normcase(mw._current_root_dir()), os.path.normcase(self.dir_b))
        self.assertIsNone(mw.current_report)
        self.assertFalse(mw.filter_bar.review_filter_enabled)
        self.assertFalse(mw.filter_bar.vary_filter_enabled)
        self.assertTrue(mw.filter_bar.btn_review_filter.isHidden())
        self.assertTrue(mw.filter_bar.btn_vary_filter.isHidden())
        self.assertFalse(mw.proxy_model.review_only)
        self.assertFalse(mw.proxy_model.vary_only)

    def test_view_override_never_reads_or_writes_record(self) -> None:
        """인코딩 임시 보기 중에는 검색, 필터, 정렬, 묶기, 칩, 저장 호출이 폴더 레코드를 읽거나 쓰지 않음"""
        mw = self._open_window(self.dir_a)
        self._load(mw, self.report_a)
        mw.filter_bar.search_edit.setText("base")
        mw.filter_bar.flush_pending()
        mw.proxy_model.sort(VideoTableModel.COL_NAME, Qt.SortOrder.DescendingOrder)
        mw._session.persist()
        key_a = normalize_root_key(self.dir_a)
        baseline = load_table_view_state(key_a)
        self.assertIn(VIEW_STATE_VIEW_FILTERS_KEY, baseline)

        mw._session.set_view_override(True)
        with (
            mock.patch.object(
                persistence_module,
                "save_table_view_state",
                side_effect=AssertionError("임시 보기 중 레코드 쓰기"),
            ),
            mock.patch.object(
                persistence_module,
                "load_table_view_state",
                side_effect=AssertionError("임시 보기 중 레코드 읽기"),
            ),
        ):
            mw.filter_bar.search_edit.setText("temp")
            mw.filter_bar.flush_pending()
            mw.proxy_model.set_column_filter(
                VideoTableModel.COL_CODEC,
                ColumnFilterRule(selected_values=frozenset({"h264"})),
            )
            mw.proxy_model.sort(VideoTableModel.COL_BITRATE, Qt.SortOrder.AscendingOrder)
            mw.filter_bar.chip_filters_changed.emit(True, False)
            grouping = mw.table_display.row_grouping
            assert grouping is not None
            grouping.apply_group_by(GROUP_BY_FOLDER)
            mw.table_view.group_model.toggle_group(0)
            mw._session.persist()
            mw._session.persistence.snapshot_folder_view_state(
                mw.filter_bar, mw.proxy_model, mw.table_view
            )
            mw._session.persistence.flush_folder_view_state()
            mw._session.persistence.load_folder_view_state(self.dir_b)
        mw._session.set_view_override(False)

        self.assertEqual(load_table_view_state(key_a), baseline)
        self.assertEqual(mw._session.view_filters.search, "base")
        self.assertEqual(mw._session.view_filters.columns, {})
        self.assertEqual(
            mw._session.view_filters.sort_keys,
            [("name", False)],
        )


if __name__ == "__main__":
    unittest.main()


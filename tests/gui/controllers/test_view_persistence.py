"""창과 표의 표시 상태 저장이 임시 배치 보기 중 평소 보기를 덮지 않는지 검증"""

import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMainWindow

from src.core.messages import ColumnId
from src.core.models import SummaryReport
from src.core.settings.app_state import load_app_state
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.table.column_layout_state import decode_column_layouts
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from src.gui.window_layout import restore_window_ui_state
from src.service.analysis_store import load_table_selection
from src.service.session import normalize_root_key
from tests._factories import make_eval, make_report, make_video
from tests._gui_helpers import GuiTestCase, isolate_app_state

_APP = QApplication.instance() or QApplication([])


class _FilterBar:
    """저장 전에 입력 중 검색어를 확정하는 필터 바 대역"""

    def __init__(self) -> None:
        self.flush_count = 0

    def flush_pending(self) -> None:
        """확정 횟수 기록"""
        self.flush_count += 1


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
        self.assertEqual(load_table_selection(normalize_root_key(self.root)), set())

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
        self.assertEqual(load_table_selection(normalize_root_key(self.root)), {"a.mp4"})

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


if __name__ == "__main__":
    unittest.main()


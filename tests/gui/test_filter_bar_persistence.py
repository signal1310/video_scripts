"""저장한 필터 바 상태(검색어, 예외 규칙, 열 필터)가 새 창에서 같은 순서로 복원되는지 검증"""

import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.gui.main_window import MainWindow
from src.gui.table.column_filters import TEXT_MODE_CONTAINS, ColumnFilterRule
from src.gui.table.table_model import VideoTableModel
from src.service.cache import DEFAULT_CACHE_REGISTRY, TableCache
from tests._gui_helpers import isolate_app_state
from tests._gui_window_base import GuiWindowTestCase, settle_reevaluation
from tests._session_helpers import build_session

_APP = QApplication.instance() or QApplication([])


class FilterBarPersistenceTests(GuiWindowTestCase):
    """임시 설정 폴더에 저장한 필터 상태가 새 창에서 유지되는지 검증"""

    def test_filters_survive_save_and_new_window_load_in_order(self) -> None:
        """검색어 앞뒤 공백, 활성/비활성 예외 규칙 순서, 열 필터 두 개가 복원됨"""
        state_root = tempfile.TemporaryDirectory()
        work = tempfile.TemporaryDirectory()
        self.addCleanup(state_root.cleanup)
        self.addCleanup(work.cleanup)
        isolate_app_state(self, state_root.name)
        DEFAULT_CACHE_REGISTRY.put(
            work.name, TableCache(work.name, list(self.videos), include_keyframe=True)
        )
        clf = build_session(root_dir=work.name)
        mw = MainWindow(classifier=clf)
        self.addCleanup(mw.close)
        mw.apply_report(clf.get_summary_report(ensure_keyframe=False))

        mw.filter_bar.search_edit.setText("  spaced  ")
        mw.filter_bar.flush_pending()
        active = ["@hevc", "v.duration < 10", "@av1"]
        disabled = ["@old", "@legacy"]
        mw.filter_bar.set_exception_tokens(active)
        mw._session.apply_exception_editor_result(
            mw.filter_bar.get_exception_tokens(), (active, disabled), mw.filter_bar
        )
        settle_reevaluation(mw)

        name_rule = ColumnFilterRule(text_query="alp", text_mode=TEXT_MODE_CONTAINS)
        codec_rule = ColumnFilterRule(selected_values=frozenset({"h264"}))
        mw.proxy_model.set_column_filter(VideoTableModel.COL_NAME, name_rule)
        mw.proxy_model.set_column_filter(VideoTableModel.COL_CODEC, codec_rule)
        mw._session.sync_column_filters(mw.proxy_model)
        mw._session.persist()

        restarted = MainWindow(classifier=build_session(root_dir=work.name))
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.filter_bar.search_edit.text(), "  spaced  ")
        self.assertEqual(restarted.filter_bar.get_exception_tokens(), active)
        self.assertEqual(restarted._session.state.ui.disabled_exception_tokens, disabled)
        self.assertIn("비활성 규칙: 2개", restarted.header_bar.btn_edit_exceptions.toolTip())
        self.assertEqual(restarted.proxy_model.active_column_filter_count(), 2)
        self.assertEqual(
            restarted.proxy_model.get_column_filter(VideoTableModel.COL_NAME), name_rule
        )
        self.assertEqual(
            restarted.proxy_model.get_column_filter(VideoTableModel.COL_CODEC), codec_rule
        )
        # - 앞뒤 공백은 화면과 집계에서 그대로 유지되고 표시할 때만 다듬음
        self.assertEqual(
            restarted.filter_bar.btn_reset_filters.toolTip().splitlines()[2],
            "- 검색어: spaced",
        )


if __name__ == "__main__":
    unittest.main()

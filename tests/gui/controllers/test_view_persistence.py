"""창과 표의 표시 상태 저장이 임시 배치 보기 중 평소 보기를 덮지 않는지 검증"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.core.settings.state_codec import AppState
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.controllers.view_persistence import save_window_state

_PATCH_PREFIX = "src.gui.controllers.view_persistence."


class SaveWindowStateTests(unittest.TestCase):
    """저장 함수가 임시 보기와 평소 보기를 구분해 표시 필드를 기록하는지 검증"""

    def _session(self, *, override: bool) -> SessionCoordinator:
        session = SessionCoordinator.__new__(SessionCoordinator)
        session.state = AppState()
        session._view_override = override
        session.persist = mock.Mock()
        session.save_current_selection = mock.Mock()
        return session

    def _save(self, session: SessionCoordinator) -> None:
        window = mock.Mock()
        window.filter_bar = mock.Mock()
        table_view = mock.Mock()
        table_view.top_visible_row_key.return_value = ("a.mp4", 0)
        with (
            mock.patch(_PATCH_PREFIX + "export_window_ui_state", return_value=("geom", "cols")),
            mock.patch(_PATCH_PREFIX + "export_top_area_collapsed", return_value=False),
            mock.patch(_PATCH_PREFIX + "store_preset_layout") as store_preset,
            mock.patch(_PATCH_PREFIX + "capture_viewport_state", return_value=(5, "a.mp4")),
            mock.patch.object(session, "save_current_selection") as save_selection,
        ):
            save_window_state(session, window, table_view, report=None)
        self._store_preset = store_preset
        self._save_selection = save_selection

    def test_temporary_view_saves_only_window_geometry(self) -> None:
        """임시 보기 중에는 지오메트리만 쓰고 프리셋 배치, 시작 위치, 선택은 저장하지 않음"""
        session = self._session(override=True)
        self._save(session)
        self._store_preset.assert_not_called()
        self._save_selection.assert_not_called()
        self.assertEqual(session.state.ui.layout.window_geometry, "geom")
        persist = session.persist
        assert isinstance(persist, mock.Mock)
        persist.assert_called_once()

    def test_ordinary_view_saves_layout_position_and_selection(self) -> None:
        """평소 보기에서는 프리셋 배치, 맨 위 행, 스크롤, 선택을 모두 저장"""
        session = self._session(override=False)
        self._save(session)
        self._store_preset.assert_called_once()
        self._save_selection.assert_called_once()
        self.assertEqual(session.state.ui.layout.table_top_filename, "a.mp4")
        self.assertEqual(session.state.ui.layout.table_top_row, 0)
        self.assertEqual(session.state.ui.layout.table_left_scroll, 5)
        self.assertEqual(session.state.ui.layout.table_current_filename, "a.mp4")


if __name__ == "__main__":
    unittest.main()

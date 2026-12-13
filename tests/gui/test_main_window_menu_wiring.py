"""파일 메뉴의 메뉴 전용 명령이 실제 창 동작으로 연결되는지 검증"""

import unittest
from unittest.mock import patch

from tests._gui_window_base import GuiWindowTestCase


class MenuOnlyCommandWiringTests(GuiWindowTestCase):
    """메뉴 액션 트리거가 새로고침, 전후 비교, 위치 열기 동작을 실행하는지 검증"""

    def test_refresh_action_requests_an_immediate_resync(self) -> None:
        """현재 작업 폴더 새로고침 메뉴가 즉시 폴더 재점검을 요청하는지 검증"""
        mw, _ = self._loaded_window(with_report=False)
        with patch.object(mw._external_resync, "request") as request:
            mw.menu.act_refresh.trigger()
        request.assert_called_once_with(immediate=True)

    def test_compare_action_toggles_the_compare_view(self) -> None:
        """전후 비교 전환 메뉴가 미리 보기 컨트롤러의 비교 전환을 한 번 부르는지 검증"""
        mw, _ = self._loaded_window()
        mw.table_view.selectRow(0)
        self.assertTrue(mw.menu.act_compare.isEnabled())
        with patch.object(mw._preview, "toggle_compare") as toggle:
            mw.menu.act_compare.trigger()
        toggle.assert_called_once_with()

    def test_reveal_action_reveals_the_selected_file(self) -> None:
        """탐색기에서 위치 열기 메뉴가 선택 행의 파일 위치 열기를 실행하는지 검증"""
        mw, _ = self._loaded_window()
        mw.table_view.selectRow(0)
        self.assertTrue(mw.menu.act_reveal_selected.isEnabled())
        with patch(
            "src.gui.table.video_table_view.reveal_video_file", return_value=True
        ) as reveal:
            mw.menu.act_reveal_selected.trigger()
        reveal.assert_called_once()
        self.assertEqual(
            reveal.call_args[0][1].video.filename,
            mw.table_view.get_selected_evaluations()[0].video.filename,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

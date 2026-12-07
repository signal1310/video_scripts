"""메뉴 전용 명령 배선(현재 작업 폴더 새로고침, 화질 비교 전환) 검증"""

import unittest

from src.gui.main_window_menu_wiring import wire_menu_only_callbacks
from tests._gui_helpers import make_menu_callbacks


class MenuOnlyCallbackWiringTests(unittest.TestCase):
    """메뉴 전용 명령이 같은 동작에 연결되는지 검증"""

    def test_wiring_connects_both_menu_only_commands(self) -> None:
        """새로고침과 화질 비교 콜백이 각각 넘긴 동작을 부르는지 검증"""
        callbacks = make_menu_callbacks()
        refreshed: list[str] = []
        toggled: list[str] = []
        wire_menu_only_callbacks(
            callbacks, lambda: refreshed.append("refresh"), lambda: toggled.append("toggle")
        )
        assert callbacks.on_refresh_folder is not None
        assert callbacks.on_compare_selected is not None
        callbacks.on_refresh_folder()
        callbacks.on_compare_selected()
        self.assertEqual(refreshed, ["refresh"])
        self.assertEqual(toggled, ["toggle"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

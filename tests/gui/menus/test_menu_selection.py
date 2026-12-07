"""인코딩 메뉴에 붙는 직접 지정 항목(출력 해상도, 크기 조절 방식, 모두 해제) 구성과 콜백 연결 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMainWindow

from src.gui.menus.manual_target_menu import (
    MANUAL_TARGET_CLEAR_ALL_LABEL,
    MANUAL_TARGET_MENU_TITLE,
)
from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_encode import build_encode_menu
from src.gui.menus.menu_selection import build_selection_actions
from src.gui.menus.scale_algorithm_menu import SCALE_ALGORITHM_MENU_TITLE
from tests._gui_helpers import make_menu_callbacks, menu_bar_of

_APP = QApplication.instance() or QApplication([])


class SelectionActionsTests(unittest.TestCase):
    """직접 지정 항목의 순서와 콜백 연결을 검증"""

    def setUp(self) -> None:
        self.window = QMainWindow()
        self.addCleanup(self.window.deleteLater)
        self.callbacks = make_menu_callbacks()
        self.ctx = MenuContext(self.window)
        self.encode = build_encode_menu(
            self.ctx, menu_bar_of(self.window), self.callbacks
        )
        self.actions = build_selection_actions(
            self.ctx, self.encode.menu, self.callbacks, lambda: None, lambda: None
        )
        self.menu_texts = [a.text() for a in self.encode.menu.actions() if not a.isSeparator()]

    def test_manual_target_and_scale_algorithm_submenus_are_adjacent(self) -> None:
        """크기 조절 방식 지정이 출력 해상도 지정 바로 아래에 붙는지 검증"""
        self.assertIn(SCALE_ALGORITHM_MENU_TITLE, self.menu_texts)
        index = self.menu_texts.index(SCALE_ALGORITHM_MENU_TITLE)
        self.assertEqual(self.menu_texts[index - 1], MANUAL_TARGET_MENU_TITLE)

    def test_clear_all_sits_below_both_submenus_and_outside_them(self) -> None:
        """직접 지정 모두 해제가 두 하위 메뉴 밖 인코딩 메뉴의 그 아래로 붙는지 검증"""
        index = self.menu_texts.index(MANUAL_TARGET_CLEAR_ALL_LABEL)
        self.assertEqual(self.menu_texts[index - 1], SCALE_ALGORITHM_MENU_TITLE)
        manual_submenu = self.actions.manual_target_menu
        self.assertNotIn(
            MANUAL_TARGET_CLEAR_ALL_LABEL, [a.text() for a in manual_submenu.actions()]
        )
        scale_submenu = self.actions.scale_algorithm_menu
        self.assertNotIn(
            MANUAL_TARGET_CLEAR_ALL_LABEL, [a.text() for a in scale_submenu.actions()]
        )

    def test_clear_all_action_calls_its_callback(self) -> None:
        """직접 지정 모두 해제 항목이 콜백을 호출하는지 검증"""
        cleared: list[bool] = []
        self.callbacks.on_clear_manual_targets = lambda: cleared.append(True)
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        ctx = MenuContext(window)
        encode = build_encode_menu(ctx, menu_bar_of(window), self.callbacks)
        actions = build_selection_actions(
            ctx, encode.menu, self.callbacks, lambda: None, lambda: None
        )
        actions.act_clear_manual_targets.trigger()
        self.assertEqual(cleared, [True])

    def test_preview_settings_and_copy_items_left_the_edit_menu(self) -> None:
        """미리 보기 설정과 복사, 예외 규칙 항목이 이 모듈에서 빠졌는지 검증"""
        self.assertFalse(hasattr(self.actions, "act_preview_settings"))
        self.assertFalse(hasattr(self.actions, "act_copy_names"))
        self.assertFalse(hasattr(self.actions, "act_add_exception"))

    def test_submenu_refill_signals_are_connected(self) -> None:
        """두 하위 메뉴가 열릴 때 호출자가 항목을 다시 채우도록 신호가 연결되는지 검증"""
        seen: list[str] = []
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        ctx = MenuContext(window)
        encode = build_encode_menu(ctx, menu_bar_of(window), self.callbacks)
        actions = build_selection_actions(
            ctx,
            encode.menu,
            self.callbacks,
            lambda: seen.append("manual"),
            lambda: seen.append("scale"),
        )
        actions.manual_target_menu.aboutToShow.emit()
        actions.scale_algorithm_menu.aboutToShow.emit()
        self.assertEqual(seen, ["manual", "scale"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""메뉴 맨 위 줄바꿈 설명 줄의 폭, 스타일, 체크 표시와 키보드 이동 검증"""

import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPalette
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QMainWindow, QMenu, QWidgetAction

from src.gui.constants import MENU_INTRO_LABEL_NAME, MENU_INTRO_MIN_WIDTH_PX
from src.gui.menus.manual_target_menu import (
    MANUAL_TARGET_MENU_TIP,
    fill_manual_target_menu,
)
from src.gui.menus.menu_base import add_menu_intro
from src.gui.menus.scale_algorithm_menu import (
    SCALE_ALGORITHM_MENU_TIP,
    fill_scale_algorithm_menu,
)
from src.gui.styles.menu_indicators import apply_menu_check_indicators
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.stylesheet import build_menu_qss, build_stylesheet
from tests._factories import make_eval
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])
# - 메뉴 테두리와 안쪽 여백이 더해져 생기는 폭 차이 허용치
_MENU_CHROME_PX = 16
# - PyQt6 스텁이 QTest.keyClick을 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_key_click: Callable[..., None] = QTest.keyClick


def _fill_manual(menu: QMenu, *, intro_tip: str = "") -> None:
    fill_manual_target_menu(
        menu,
        [make_eval()],
        lambda _value: None,
        on_apply_candidates=lambda: None,
        include_encode_designation=False,
        note_encode_replacement=True,
        intro_tip=intro_tip,
    )


def _fill_scale(menu: QMenu, *, intro_tip: str = "") -> None:
    fill_scale_algorithm_menu(
        menu,
        [make_eval()],
        lambda _value: None,
        override_of=lambda _name: None,
        intro_tip=intro_tip,
    )


class MenuIntroTests(GuiTestCase):
    """설명 줄이 비활성 위젯 액션이고 긴 문구가 메뉴 폭을 늘리지 않으며 테마를 따르는지 검증"""

    def test_intro_is_disabled_widget_action_with_text_and_separator(self) -> None:
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        text = "아주 긴 설명 문구입니다. " * 4
        add_menu_intro(menu, text)
        actions = menu.actions()
        intro = actions[0]
        self.assertIsInstance(intro, QWidgetAction)
        assert isinstance(intro, QWidgetAction)
        self.assertEqual(intro.text(), text)
        self.assertFalse(intro.isEnabled())
        self.assertFalse(intro.isCheckable())
        self.assertTrue(actions[1].isSeparator())
        widget = intro.defaultWidget()
        self.assertIsInstance(widget, QLabel)
        label = widget
        assert isinstance(label, QLabel)
        self.assertEqual(label.objectName(), MENU_INTRO_LABEL_NAME)
        self.assertEqual(label.text(), text)
        self.assertTrue(label.wordWrap())
        self.assertEqual(label.width(), MENU_INTRO_MIN_WIDTH_PX)

    def test_intro_wraps_without_widening_submenus(self) -> None:
        cases = (
            ("manual", _fill_manual, MANUAL_TARGET_MENU_TIP),
            ("scale", _fill_scale, SCALE_ALGORITHM_MENU_TIP),
        )
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            for name, fill, tip in cases:
                with self.subTest(theme=palette.name, menu=name):
                    plain = QMenu()
                    self.addCleanup(plain.deleteLater)
                    plain.setStyleSheet(build_stylesheet(palette))
                    fill(plain)
                    plain.adjustSize()

                    wrapped = QMenu()
                    self.addCleanup(wrapped.deleteLater)
                    wrapped.setStyleSheet(build_stylesheet(palette))
                    fill(wrapped, intro_tip=tip)
                    wrapped.adjustSize()

                    intro = wrapped.actions()[0]
                    assert isinstance(intro, QWidgetAction)
                    label = intro.defaultWidget()
                    assert isinstance(label, QLabel)
                    width_without = plain.sizeHint().width()
                    width_with = wrapped.sizeHint().width()
                    self.assertLessEqual(
                        abs(width_with - width_without), MENU_INTRO_MIN_WIDTH_PX
                    )
                    self.assertLessEqual(
                        width_with,
                        max(width_without, MENU_INTRO_MIN_WIDTH_PX)
                        + _MENU_CHROME_PX,
                    )
                    self.assertGreater(
                        label.height(), label.fontMetrics().lineSpacing() * 2
                    )

    def test_label_uses_muted_palette_and_follows_theme_change(self) -> None:
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        menu = QMenu(window)
        self.addCleanup(menu.close)
        add_menu_intro(menu, MANUAL_TARGET_MENU_TIP)
        window.setStyleSheet(build_stylesheet(LIGHT_PALETTE))
        menu.show()
        _APP.processEvents()
        intro_action = menu.actions()[0]
        assert isinstance(intro_action, QWidgetAction)
        label = intro_action.defaultWidget()
        assert isinstance(label, QLabel)
        color_role = QPalette.ColorRole.WindowText
        self.assertEqual(
            label.palette().color(color_role).name(),
            LIGHT_PALETTE.text_muted.lower(),
        )
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=palette.name):
                window.setStyleSheet(build_stylesheet(palette))
                _APP.processEvents()
                self.assertEqual(
                    label.palette().color(color_role).name(),
                    palette.text_muted.lower(),
                )
                self.assertIn(
                    f"QLabel#{MENU_INTRO_LABEL_NAME}",
                    build_menu_qss(palette),
                )

    def test_check_indicators_and_keyboard_navigation_skip_the_intro(self) -> None:
        palette = DARK_PALETTE
        menu = QMenu()
        self.addCleanup(menu.close)
        _fill_manual(menu, intro_tip=MANUAL_TARGET_MENU_TIP)
        menu.setStyleSheet(build_stylesheet(palette))
        intro = menu.actions()[0]
        self.assertIsInstance(intro, QWidgetAction)
        self.assertFalse(intro.isEnabled())
        checkable = next(action for action in menu.actions() if action.isCheckable())
        checkable.setChecked(True)
        apply_menu_check_indicators(menu, palette)
        self.assertFalse(intro.isEnabled())
        self.assertFalse(checkable.icon().isNull())
        enabled = [
            action
            for action in menu.actions()
            if action.isEnabled() and not action.isSeparator()
        ]
        self.assertNotIn(intro, enabled)
        menu.show()
        _APP.processEvents()
        _send_key_click(menu, Qt.Key.Key_Down)
        _APP.processEvents()
        self.assertIs(menu.activeAction(), enabled[0])
        _send_key_click(menu, Qt.Key.Key_Down)
        _APP.processEvents()
        self.assertIs(menu.activeAction(), enabled[1])
        _send_key_click(menu, Qt.Key.Key_Up)
        _APP.processEvents()
        self.assertIs(menu.activeAction(), enabled[0])


if __name__ == "__main__":
    unittest.main()

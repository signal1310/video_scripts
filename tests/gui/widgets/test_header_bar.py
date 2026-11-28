"""헤더 바 예외 규칙 버튼의 배지 폭, 테마 유지, 단축키 지우기 동작 검증"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.gui.constants import TOOLBAR_ICON_BTN_SIZE
from src.gui.styles.icons import get_icon
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.widgets.filter_bar_chips import count_badge_style
from src.gui.widgets.header_bar import _EXCEPTION_ICON_SIZE_PX, HeaderBar
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


class TestHeaderExceptionBadge(GuiTestCase):
    """예외 규칙 버튼의 배지 배치와 아이콘 테마, 단축키 표기 동작 검증"""

    def _shown_header(self) -> HeaderBar:
        """보여 준 헤더 바를 만들어 정리를 등록하고 반환"""
        header = HeaderBar()
        self.addCleanup(header.close)
        header.show()
        _APP.processEvents()
        return header

    def test_exception_badge_widens_button_so_two_digit_count_is_not_clipped(self) -> None:
        """활성 규칙이 10개를 넘으면 예외 규칙 버튼이 넓어져 배지와 아이콘이 잘리지 않는지 검증"""
        header = self._shown_header()
        self.assertEqual(header.btn_edit_exceptions.width(), TOOLBAR_ICON_BTN_SIZE)

        header.set_exception_count(12)
        _APP.processEvents()
        button = header.btn_edit_exceptions
        badge = header._exception_badge
        self.assertTrue(badge.isVisible())
        self.assertEqual(badge.count, 12)
        self.assertGreater(button.width(), TOOLBAR_ICON_BTN_SIZE)
        self.assertGreaterEqual(badge.x(), 0)
        self.assertLessEqual(badge.x() + badge.width(), button.width())
        self.assertLessEqual(button.iconSize().width(), button.width())

        header.set_exception_count(0)
        _APP.processEvents()
        self.assertEqual(button.width(), TOOLBAR_ICON_BTN_SIZE)
        self.assertFalse(badge.isVisible())

    def test_exception_badge_keeps_the_applied_theme_after_count_changes(self) -> None:
        """테마를 적용한 뒤 규칙 수가 바뀌어도 아이콘과 배지 색이 그 테마를 따르는지 검증"""
        header = self._shown_header()
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            header.apply_theme(palette)
            header.set_exception_count(7)
            _APP.processEvents()
            pad = header._exception_icon_pad
            self.assertGreater(pad, 0)
            self.assertEqual(
                header.btn_edit_exceptions.icon().pixmap(
                    _EXCEPTION_ICON_SIZE_PX + pad, _EXCEPTION_ICON_SIZE_PX
                ).toImage(),
                get_icon(
                    "list-x",
                    palette=palette,
                    size=_EXCEPTION_ICON_SIZE_PX,
                    pad_right=pad,
                ).pixmap(_EXCEPTION_ICON_SIZE_PX + pad, _EXCEPTION_ICON_SIZE_PX).toImage(),
            )
            self.assertEqual(
                header._exception_badge.styleSheet(), count_badge_style(palette, "clear")
            )

            header.set_exception_count(0)
            _APP.processEvents()
            self.assertEqual(header.btn_edit_exceptions.width(), TOOLBAR_ICON_BTN_SIZE)
            self.assertEqual(
                header.btn_edit_exceptions.icon().pixmap(
                    _EXCEPTION_ICON_SIZE_PX, _EXCEPTION_ICON_SIZE_PX
                ).toImage(),
                get_icon(
                    "list-x", palette=palette, size=_EXCEPTION_ICON_SIZE_PX
                ).pixmap(_EXCEPTION_ICON_SIZE_PX, _EXCEPTION_ICON_SIZE_PX).toImage(),
            )

    def test_cleared_exception_shortcut_removes_tooltip_suffix(self) -> None:
        """예외 규칙 단축키를 지우면 버튼 툴팁에서 단축키 표기가 사라지는지 검증"""
        header = HeaderBar()
        self.addCleanup(header.close)
        header.update_shortcut_tooltips(
            cancel_key="Esc", collapse_key="F9", exception_key="Ctrl+Shift+E"
        )
        self.assertIn("(Ctrl+Shift+E)", header.btn_edit_exceptions.toolTip())

        header.update_shortcut_tooltips(cancel_key="Esc", collapse_key="F9", exception_key="")
        self.assertNotIn("Ctrl+Shift+E", header.btn_edit_exceptions.toolTip())
        # - 단축키를 넘기지 않은 호출은 기존 표기를 유지
        header.update_shortcut_tooltips(cancel_key="Esc", collapse_key="F9")
        self.assertNotIn("Ctrl+Shift+E", header.btn_edit_exceptions.toolTip())


if __name__ == "__main__":
    unittest.main()

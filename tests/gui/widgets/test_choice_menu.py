"""한 항목 선택 스크롤 메뉴의 행 수 제한, 스크롤, 선택, 행 모양을 검증하는 테스트"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from collections.abc import Callable
from unittest import mock

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QColor, QMouseEvent, QPalette, QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

from src.gui.styles.choice_marker import CHOICE_BAR_HEIGHT_PX, choice_bar_rect
from src.gui.styles.icons import get_active_palette
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.stylesheet import build_stylesheet
from src.gui.widgets.choice_menu import (
    CHOICE_MENU_MAX_VISIBLE_ROWS,
    ChoiceListMenu,
    ChoiceListWidget,
    ChoiceMenuEntry,
)
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest 정적 메서드를 인스턴스 메서드로 선언해 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_key_click: Callable[..., None] = QTest.keyClick
_send_mouse_click: Callable[..., None] = QTest.mouseClick


def _accents() -> QColor:
    """앱 팔레트의 `Accent` 역할 색"""
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    return app.palette().color(QPalette.ColorRole.Accent)


def _entries(count: int) -> list[ChoiceMenuEntry]:
    """1부터 세는 값을 가진 항목 목록"""
    return [ChoiceMenuEntry(f"{index + 1}배", float(index + 1)) for index in range(count)]


class ChoiceListMenuTests(GuiTestCase):
    """스크롤 목록 메뉴가 행 수를 제한하고 고른 값을 표시하는지 검증"""

    def _menu(self, count: int = 20) -> ChoiceListMenu:
        """스타일을 적용한 메뉴를 만들어 정리를 등록하고 반환"""
        host = QWidget()
        self.addCleanup(host.deleteLater)
        menu = ChoiceListMenu(host)
        self.addCleanup(menu.close)
        menu.setStyleSheet(build_stylesheet(DARK_PALETTE))
        menu.set_entries(_entries(count))
        return menu

    def _open(self, menu: ChoiceListMenu) -> ChoiceListWidget:
        """메뉴를 띄워 목록 배치를 확정하고 목록 위젯을 반환"""
        host = menu.parentWidget()
        assert host is not None
        menu.popup(host.mapToGlobal(QPoint(0, 0)))
        _APP.processEvents()
        return menu.list_widget

    def test_popup_height_is_bounded_to_eight_rows(self) -> None:
        """항목이 20개여도 목록이 최대 8행 높이로만 열리는지 검증"""
        menu = self._menu(20)
        choices = self._open(menu)
        self.assertEqual(CHOICE_MENU_MAX_VISIBLE_ROWS, 8)
        self.assertEqual(choices.count(), 20)
        self.assertEqual(choices.height(), CHOICE_MENU_MAX_VISIBLE_ROWS * choices.row_height())
        self.assertLessEqual(menu.height(), choices.height() + 12)

    def test_scrollbar_range_allows_moving_through_all_rows(self) -> None:
        """세로 스크롤 막대가 보이고 이동 범위가 있는지 검증"""
        menu = self._menu(20)
        choices = self._open(menu)
        bar = choices.verticalScrollBar()
        assert bar is not None
        self.assertTrue(bar.isVisible())
        self.assertGreater(bar.maximum(), 0)

    def test_current_row_is_inside_the_viewport_on_open(self) -> None:
        """처음과 마지막 값을 고른 채 열어도 그 행이 목록 안에 보이는지 검증"""
        for value in (1.0, 20.0):
            with self.subTest(value=value):
                menu = self._menu(20)
                menu.set_current_value(value)
                choices = self._open(menu)
                row = choices.chosen_row
                item = choices.item(row)
                assert item is not None
                rect = choices.visualItemRect(item)
                viewport = choices.viewport()
                assert viewport is not None
                self.assertEqual(choices.currentRow(), row)
                self.assertTrue(viewport.rect().contains(rect.center()), rect)
                menu.close()

    def test_arrow_and_page_keys_move_the_cursor_and_scroll(self) -> None:
        """방향키와 PageDown이 목록 커서를 옮기고 스크롤을 움직이는지 검증"""
        menu = self._menu(20)
        menu.set_current_value(1.0)
        choices = self._open(menu)
        _send_key_click(menu, Qt.Key.Key_Down)
        self.assertEqual(choices.currentRow(), 1)
        _send_key_click(menu, Qt.Key.Key_PageDown)
        self.assertEqual(choices.currentRow(), 1 + CHOICE_MENU_MAX_VISIBLE_ROWS)
        bar = choices.verticalScrollBar()
        assert bar is not None
        self.assertGreater(bar.value(), 0)
        _send_key_click(menu, Qt.Key.Key_Up)
        self.assertEqual(choices.currentRow(), CHOICE_MENU_MAX_VISIBLE_ROWS)

    def test_wheel_scrolls_the_list(self) -> None:
        """목록 위 휠이 세로 스크롤을 움직이는지 검증"""
        menu = self._menu(20)
        choices = self._open(menu)
        bar = choices.verticalScrollBar()
        assert bar is not None
        before = bar.value()
        choices.scroll_rows(3)
        self.assertGreater(bar.value(), before)

    def test_pointer_and_wheel_events_scroll_and_track_hover(self) -> None:
        """휠 사건이 스크롤을 움직이고 마우스 이동, 이탈이 호버 행을 갱신하는지 검증"""
        menu = self._menu(20)
        choices = self._open(menu)
        bar = choices.verticalScrollBar()
        assert bar is not None
        wheel = QWheelEvent(
            QPointF(10, 10),
            QPointF(10, 10),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        before = bar.value()
        choices.wheelEvent(wheel)
        self.assertGreater(bar.value(), before)
        menu_before = bar.value()
        menu.wheelEvent(wheel)
        self.assertGreater(bar.value(), menu_before)

        item = choices.item(3)
        assert item is not None
        center = QPointF(choices.visualItemRect(item).center())
        move = QMouseEvent(
            QEvent.Type.MouseMove,
            center,
            center,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        choices.mouseMoveEvent(move)
        self.assertEqual(choices.hover_row, 3)
        choices.leaveEvent(QEvent(QEvent.Type.Leave))
        self.assertEqual(choices.hover_row, -1)

    def test_enter_activates_the_current_row_and_closes(self) -> None:
        """Enter가 커서 행의 값을 한 번 알리고 메뉴를 닫는지 검증"""
        menu = self._menu(20)
        chosen: list[object] = []
        menu.value_activated.connect(chosen.append)
        menu.set_current_value(1.0)
        choices = self._open(menu)
        _send_key_click(menu, Qt.Key.Key_Down)
        _send_key_click(menu, Qt.Key.Key_Return)
        _APP.processEvents()
        self.assertEqual(chosen, [2.0])
        self.assertFalse(menu.isVisible())
        self.assertEqual(choices.chosen_row, 1)

    def test_click_activates_the_clicked_row_once(self) -> None:
        """클릭한 행의 값을 한 번 알리고 메뉴를 닫는지 검증"""
        menu = self._menu(20)
        chosen: list[object] = []
        menu.value_activated.connect(chosen.append)
        choices = self._open(menu)
        item = choices.item(4)
        assert item is not None
        viewport = choices.viewport()
        assert viewport is not None
        _send_mouse_click(
            viewport,
            Qt.MouseButton.LeftButton,
            pos=choices.visualItemRect(item).center(),
        )
        _APP.processEvents()
        self.assertEqual(chosen, [5.0])
        self.assertFalse(menu.isVisible())

    def test_chosen_row_shows_the_bar_and_hover_background(self) -> None:
        """고른 행에 왼쪽 막대와 `bg_hover` 배경을, 커서 행에는 배경만 그리는지 검증"""
        menu = self._menu(20)
        menu.set_current_value(1.0)
        choices = self._open(menu)
        choices.set_chosen_row(0)
        choices.move_cursor(2)
        _APP.processEvents()
        viewport = choices.viewport()
        assert viewport is not None
        image = viewport.grab().toImage()
        chosen_item = choices.item(0)
        cursor_item = choices.item(2)
        assert chosen_item is not None and cursor_item is not None
        chosen_rect = choices.visualItemRect(chosen_item)
        cursor_rect = choices.visualItemRect(cursor_item)
        hover = QColor(get_active_palette().bg_hover)
        right_x = chosen_rect.right() - 14
        self.assertEqual(
            image.pixelColor(right_x, chosen_rect.center().y()).name(), hover.name()
        )
        self.assertEqual(
            image.pixelColor(right_x, cursor_rect.center().y()).name(), hover.name()
        )
        bar = choice_bar_rect(chosen_rect.adjusted(1, 1, -1, -1))
        accent = _accents()
        accent_pixels = sum(
            1
            for x in range(bar.left(), bar.right() + 1)
            for y in range(chosen_rect.top(), chosen_rect.top() + CHOICE_BAR_HEIGHT_PX + 4)
            if abs(image.pixelColor(x, y).red() - accent.red()) < 12
            and abs(image.pixelColor(x, y).green() - accent.green()) < 12
            and abs(image.pixelColor(x, y).blue() - accent.blue()) < 12
        )
        self.assertGreater(accent_pixels, 0)

    def test_rows_follow_the_active_theme_tokens(self) -> None:
        """다크와 라이트 팔레트 모두 고른 행 배경과 글자 색을 그 팔레트 토큰으로 그리는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=palette.name), mock.patch(
                "src.gui.widgets.choice_menu.get_active_palette",
                return_value=palette,
            ):
                menu = self._menu(20)
                menu.setStyleSheet(build_stylesheet(palette))
                menu.set_current_value(1.0)
                choices = self._open(menu)
                choices.set_chosen_row(0)
                _APP.processEvents()
                viewport = choices.viewport()
                assert viewport is not None
                image = viewport.grab().toImage()
                item = choices.item(0)
                assert item is not None
                rect = choices.visualItemRect(item)
                self.assertEqual(
                    image.pixelColor(rect.right() - 14, rect.center().y()).name(),
                    QColor(palette.bg_hover).name(),
                )
                menu.close()

    def test_current_value_round_trips(self) -> None:
        """값을 고르면 그 값이 현재 값으로 남는지 검증"""
        menu = self._menu(4)
        self.assertIsNone(menu.current_value())
        menu.set_current_value(3.0)
        self.assertEqual(menu.current_value(), 3.0)
        menu.activate_row(0)
        self.assertEqual(menu.current_value(), 1.0)

    def test_popup_width_fits_measured_label_width(self) -> None:
        """목록 기본 sizeHint(256px)에 끌려 넓어지지 않고 항목 글자 폭에 맞춰 열리는지 검증"""
        short_menu = self._menu(20)
        short_list = self._open(short_menu)
        self.assertLess(short_list.width(), 160)
        self.assertLess(short_menu.width(), 180)
        short_menu.close()

        wide_menu = self._menu(2)
        wide_menu.set_entries(
            [
                ChoiceMenuEntry("짧음", 1.0),
                ChoiceMenuEntry("아주 긴 항목 이름 테스트 문구입니다", 2.0),
            ]
        )
        wide_list = self._open(wide_menu)
        self.assertGreater(wide_list.width(), short_list.width())
        wide_menu.close()


if __name__ == "__main__":
    unittest.main()

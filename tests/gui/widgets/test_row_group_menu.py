"""행 묶기 드롭다운 행의 체크 표시, 이름, 오른쪽 알약 배지와 테마 반영 검증"""

from __future__ import annotations

import os
import re
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QMenu, QPushButton, QWidget

from src.gui.styles.choice_marker import choice_bar_rect
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE, ThemePalette
from src.gui.styles.stylesheet import build_stylesheet
from src.gui.widgets.filter_bar import FilterTuningBar
from src.gui.widgets.filter_bar_chips import FilterBarCountBadge
from src.gui.widgets.row_group_menu import (
    ROW_GROUP_BADGE_GAP_PX,
    ROW_GROUP_CARET_RESERVE_PX,
    ROW_GROUP_TAIL_SLOT_PX,
    RowGroupButton,
    RowGroupMenuEntry,
    RowGroupMenuRow,
    build_row_group_action,
    build_row_group_menu,
    place_row_group_button_badge,
    row_group_action_row,
    row_group_button_padding_style,
    set_highlighted_action,
)
from tests._gui_helpers import (
    GuiTestCase,
    button_menu,
    button_menu_action,
    button_menu_actions,
    filter_bar_badge,
    wait_until,
)

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest 정적 메서드를 인스턴스 메서드로 선언해 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_key_click: Callable[..., None] = QTest.keyClick
_send_mouse_click: Callable[..., None] = QTest.mouseClick


def _bar_accent_count(row: RowGroupMenuRow, palette: ThemePalette) -> int:
    """행 왼쪽 막대 자리에서 기대 팔레트의 강조색 픽셀 수를 셈"""
    accent = QColor(palette.accent_blue)
    image = row.grab().toImage()
    bar = choice_bar_rect(row.rect())
    return sum(
        1
        for x in range(bar.left(), bar.right() + 1)
        for y in range(bar.top(), bar.bottom() + 1)
        if abs(image.pixelColor(x, y).red() - accent.red()) < 12
        and abs(image.pixelColor(x, y).green() - accent.green()) < 12
        and abs(image.pixelColor(x, y).blue() - accent.blue()) < 12
        and image.pixelColor(x, y).alpha() > 100
    )


def _tail_slot(row: RowGroupMenuRow) -> QWidget:
    """행 오른쪽의 체크 표시/알약 슬롯 위젯을 반환"""
    slot = row.findChild(QWidget, "RowGroupMenuTail")
    assert slot is not None
    return slot


def _name_label(row: RowGroupMenuRow) -> QLabel:
    """행 안의 이름 라벨을 반환"""
    label = row.findChild(QLabel, "RowGroupMenuName")
    assert label is not None
    return label


def _row_top_center_color(row: RowGroupMenuRow) -> QColor:
    """행 위쪽 가운데 픽셀 색. 이름과 알약이 닿지 않는 자리라 배경색을 읽을 수 있음"""
    image = row.grab().toImage()
    return image.pixelColor(image.width() // 2, 2)


class TestRowGroupMenuRow(GuiTestCase):
    """묶기 메뉴 행이 이름과 오른쪽 알약만 그리고 체크, 강조, 테마를 따르는지 검증"""

    def _menu(self, palette: ThemePalette = DARK_PALETTE) -> QMenu:
        """스타일시트를 적용한 빈 메뉴를 만들어 정리를 등록하고 반환"""
        menu = QMenu()
        menu.setStyleSheet(build_stylesheet(palette))
        self.addCleanup(menu.close)
        return menu

    def test_row_draws_only_the_name(self) -> None:
        """행 이름에 개수가 섞이지 않고 오른쪽 알약이 그 개수를 따로 보이는지 검증"""
        menu = self._menu()
        action = build_row_group_action(
            menu, RowGroupMenuEntry("코덱", "column:4", count=12), DARK_PALETTE
        )
        menu.addAction(action)
        row = row_group_action_row(action)
        assert row is not None
        self.assertEqual(action.text(), "코덱")
        self.assertEqual(row.name_text, "코덱")
        self.assertFalse(row.badge.isHidden())
        self.assertEqual(row.badge.count, 12)
        self.assertEqual(row.objectName(), "RowGroupMenuRow")

    def test_zero_count_hides_the_badge(self) -> None:
        """그룹 수가 0인 항목은 알약을 숨기고 이름만 남기는지 검증"""
        menu = self._menu()
        action = build_row_group_action(
            menu, RowGroupMenuEntry("폴더", "folder", count=0), DARK_PALETTE
        )
        menu.addAction(action)
        row = row_group_action_row(action)
        assert row is not None
        self.assertTrue(row.badge.isHidden())
        self.assertEqual(row.badge.count, 0)

        row.set_count(4)
        self.assertFalse(row.badge.isHidden())
        self.assertEqual(row.badge.count, 4)

    def test_badge_sits_in_the_right_edge_slot_for_different_name_lengths(self) -> None:
        """이름 길이가 달라도 알약이 행 오른쪽 고정 폭 슬롯 안에 놓이는지 검증"""
        menu = self._menu()
        menu.addAction(
            build_row_group_action(menu, RowGroupMenuEntry("짧음", "a", count=3), DARK_PALETTE)
        )
        menu.addAction(
            build_row_group_action(
                menu, RowGroupMenuEntry("아주 긴 범주형 열 이름", "b", count=7), DARK_PALETTE
            )
        )
        menu.show()
        _APP.processEvents()
        short_row = row_group_action_row(menu.actions()[0])
        long_row = row_group_action_row(menu.actions()[1])
        assert short_row is not None and long_row is not None
        for row in (short_row, long_row):
            layout = row.layout()
            assert layout is not None
            right_end = row.width() - layout.contentsMargins().right()
            slot = _tail_slot(row)
            self.assertEqual(slot.x() + slot.width(), right_end)
            self.assertGreaterEqual(slot.width(), ROW_GROUP_TAIL_SLOT_PX)
            badge_center = row.badge.mapTo(row, QPoint(0, 0)).x() + row.badge.width() / 2
            slot_center = slot.x() + slot.width() / 2
            self.assertAlmostEqual(badge_center, slot_center, delta=1)
        # - 행 폭이 같으므로 이름 길이와 관계없이 알약이 같은 자리에 붙음
        self.assertEqual(short_row.badge.x(), long_row.badge.x())

    def test_checked_row_shows_the_bar_and_its_count_pill(self) -> None:
        """선택한 행이 왼쪽 막대와 개수 알약을 함께 보이는지 검증"""
        menu = self._menu()
        action = build_row_group_action(
            menu, RowGroupMenuEntry("폴더", "folder", count=5, checked=True), DARK_PALETTE
        )
        menu.addAction(action)
        menu.show()
        _APP.processEvents()
        row = row_group_action_row(action)
        assert row is not None

        self.assertTrue(row.checked)
        self.assertFalse(row.badge.isHidden())
        self.assertEqual(row.badge.count, 5)
        self.assertGreater(_bar_accent_count(row, DARK_PALETTE), 0)

    def test_unchecked_row_keeps_its_count_pill_without_a_bar(self) -> None:
        """선택하지 않은 행은 왼쪽 막대 없이 개수 알약만 보이는지 검증"""
        menu = self._menu()
        action = build_row_group_action(
            menu, RowGroupMenuEntry("코덱", "column:4", count=5), DARK_PALETTE
        )
        menu.addAction(action)
        menu.show()
        _APP.processEvents()
        row = row_group_action_row(action)
        assert row is not None

        self.assertFalse(row.badge.isHidden())
        self.assertEqual(row.badge.count, 5)
        self.assertFalse(row.checked)
        self.assertEqual(_bar_accent_count(row, DARK_PALETTE), 0)

    def test_checked_none_row_shows_the_bar_without_a_pill(self) -> None:
        """개수가 없는 없음 행을 선택해도 왼쪽 막대를 보이고 알약은 숨기는지 검증"""
        menu = self._menu()
        action = build_row_group_action(
            menu, RowGroupMenuEntry("없음", "", checked=True), DARK_PALETTE
        )
        menu.addAction(action)
        menu.show()
        _APP.processEvents()
        row = row_group_action_row(action)
        assert row is not None

        self.assertTrue(row.checked)
        self.assertTrue(row.badge.isHidden())
        self.assertGreater(_bar_accent_count(row, DARK_PALETTE), 0)
        self.assertEqual(_tail_slot(row).width(), ROW_GROUP_TAIL_SLOT_PX)

    def test_menu_rows_share_the_widest_tail_slot(self) -> None:
        """그룹 수가 7과 128인 행이 같은 슬롯 폭을 쓰고, 띄운 채 수가 늘면 함께 넓어지는지 검증"""
        menu = self._menu()
        actions = build_row_group_menu(
            menu,
            options=[("folder", "폴더"), ("column:4", "코덱")],
            counts={"folder": 7, "column:4": 128},
            group_by="folder",
            palette=DARK_PALETTE,
            on_select=lambda _key: None,
            on_expand=lambda: None,
            on_collapse=lambda: None,
        )
        menu.show()
        _APP.processEvents()
        selected = row_group_action_row(actions.options["folder"])
        wide = row_group_action_row(actions.options["column:4"])
        assert selected is not None and wide is not None
        widest = wide.pill_width
        self.assertGreater(widest, ROW_GROUP_TAIL_SLOT_PX)
        self.assertTrue(selected.checked)
        self.assertEqual(selected.tail_slot_width, widest)
        # - 선택한 행의 알약과 다른 행의 알약이 같은 세로줄에 놓임
        selected_pill_x = selected.badge.mapTo(selected, selected.badge.rect().center()).x()
        pill_x = wide.badge.mapTo(wide, wide.badge.rect().center()).x()
        self.assertLessEqual(abs(selected_pill_x - pill_x), 1)
        self.assertEqual(wide.tail_slot_width, widest)

        selected.set_count(1280)
        _APP.processEvents()
        widened = selected.pill_width
        self.assertGreater(widened, widest)
        self.assertEqual(selected.tail_slot_width, widened)
        self.assertEqual(wide.tail_slot_width, widened)

    def test_command_rows_start_at_the_same_left_as_names(self) -> None:
        """펼치기, 접기 명령 행이 다른 이름과 같은 왼쪽 자리에서 시작하는지 검증"""
        menu = self._menu()
        option = build_row_group_action(
            menu, RowGroupMenuEntry("폴더", "folder", count=2), DARK_PALETTE
        )
        command = build_row_group_action(
            menu, RowGroupMenuEntry("모든 그룹 접기", "collapse", checkable=False), DARK_PALETTE
        )
        menu.addAction(option)
        menu.addAction(command)
        menu.show()
        _APP.processEvents()
        option_row = row_group_action_row(option)
        command_row = row_group_action_row(command)
        assert option_row is not None and command_row is not None

        self.assertEqual(_name_label(option_row).x(), _name_label(command_row).x())
        self.assertEqual(_tail_slot(option_row).width(), _tail_slot(command_row).width())
        self.assertTrue(command_row.badge.isHidden())

    def test_checked_row_shows_a_bar_and_clears_it_when_unchecked(self) -> None:
        """선택된 항목만 왼쪽 막대를 그리고 선택이 풀리면 지우는지 검증"""
        menu = self._menu()
        action = build_row_group_action(
            menu, RowGroupMenuEntry("폴더", "folder", checked=True), DARK_PALETTE
        )
        menu.addAction(action)
        menu.show()
        _APP.processEvents()
        row = row_group_action_row(action)
        assert row is not None
        self.assertTrue(row.checked)
        self.assertGreater(_bar_accent_count(row, DARK_PALETTE), 0)

        action.setChecked(False)
        _APP.processEvents()
        self.assertFalse(row.checked)
        self.assertEqual(_bar_accent_count(row, DARK_PALETTE), 0)

    def test_selection_change_moves_the_bar_and_keeps_the_pill(self) -> None:
        """선택이 옮겨 가면 막대도 옮겨 가고 각 행의 개수 알약은 그대로인지 검증"""
        menu = self._menu()
        first = build_row_group_action(
            menu, RowGroupMenuEntry("폴더", "folder", count=2, checked=True), DARK_PALETTE
        )
        second = build_row_group_action(
            menu, RowGroupMenuEntry("코덱", "column:4", count=9), DARK_PALETTE
        )
        menu.addAction(first)
        menu.addAction(second)
        menu.show()
        _APP.processEvents()
        first_row = row_group_action_row(first)
        second_row = row_group_action_row(second)
        assert first_row is not None and second_row is not None
        self.assertTrue(first_row.checked)
        self.assertFalse(second_row.checked)

        first.setChecked(False)
        second.setChecked(True)
        _APP.processEvents()

        self.assertFalse(first_row.checked)
        self.assertTrue(second_row.checked)
        self.assertFalse(first_row.badge.isHidden())
        self.assertEqual(first_row.badge.count, 2)
        self.assertFalse(second_row.badge.isHidden())
        self.assertEqual(second_row.badge.count, 9)
        self.assertEqual(_bar_accent_count(first_row, DARK_PALETTE), 0)
        self.assertGreater(_bar_accent_count(second_row, DARK_PALETTE), 0)

    def test_checked_row_name_keeps_plain_colour_and_weight(self) -> None:
        """선택한 행 이름이 액센트 색이나 굵은 글씨가 아닌 보통 글자인지 검증"""
        qss = build_stylesheet(DARK_PALETTE)
        self.assertNotIn("rowSelected", qss)
        self.assertIsNone(
            re.search(
                r'QWidget#RowGroupMenuRow QLabel#RowGroupMenuName\[rowSelected="true"\]',
                qss,
            )
        )
        checked_rule = re.search(
            r'QWidget#RowGroupMenuRow\[checked="true"\] \{(.*?)\}',
            qss,
            re.S,
        )
        assert checked_rule is not None
        self.assertIn(f"background-color: {DARK_PALETTE.bg_hover};", checked_rule.group(1))

        menu = self._menu()
        option = build_row_group_action(
            menu, RowGroupMenuEntry("폴더", "folder", count=3, checked=True), DARK_PALETTE
        )
        other = build_row_group_action(
            menu, RowGroupMenuEntry("코덱", "column:4", count=3), DARK_PALETTE
        )
        menu.addAction(option)
        menu.addAction(other)
        menu.show()
        _APP.processEvents()
        row = row_group_action_row(option)
        other_row = row_group_action_row(other)
        assert row is not None and other_row is not None
        self.assertEqual(
            _name_label(row).font().weight(), _name_label(other_row).font().weight()
        )
        self.assertLessEqual(_name_label(row).font().weight(), 400)

    def test_disabled_command_row_follows_the_action(self) -> None:
        """꺼진 명령은 행도 꺼져 보이게 그리고 켜면 함께 풀리는지 검증"""
        menu = self._menu()
        entry = RowGroupMenuEntry("모든 그룹 접기", "collapse", checkable=False, enabled=False)
        action = build_row_group_action(menu, entry, DARK_PALETTE)
        menu.addAction(action)
        row = row_group_action_row(action)
        assert row is not None
        self.assertFalse(action.isEnabled())
        self.assertFalse(row.isEnabled())

        action.setEnabled(True)
        self.assertTrue(row.isEnabled())

    def test_highlighted_row_uses_the_hover_background_and_keeps_the_bar(self) -> None:
        """메뉴가 가리키는 행만 `bg_hover`로 칠하고 고른 행의 막대는 움직이지 않는지 검증"""
        menu = self._menu()
        checked = build_row_group_action(
            menu, RowGroupMenuEntry("폴더", "folder", count=2, checked=True), DARK_PALETTE
        )
        second = build_row_group_action(
            menu, RowGroupMenuEntry("코덱", "column:4", count=5), DARK_PALETTE
        )
        menu.addAction(checked)
        menu.addAction(second)
        menu.show()
        _APP.processEvents()

        set_highlighted_action(menu, second)
        _APP.processEvents()
        checked_row = row_group_action_row(checked)
        second_row = row_group_action_row(second)
        assert checked_row is not None and second_row is not None
        self.assertFalse(checked_row.highlighted)
        self.assertTrue(second_row.highlighted)
        self.assertEqual(
            _row_top_center_color(second_row).name(), DARK_PALETTE.bg_hover.lower()
        )
        self.assertEqual(
            _row_top_center_color(checked_row).name(), DARK_PALETTE.bg_hover.lower()
        )
        # - 막대는 강조가 옮겨 가도 고른 행에 남음
        self.assertGreater(_bar_accent_count(checked_row, DARK_PALETTE), 0)
        self.assertEqual(_bar_accent_count(second_row, DARK_PALETTE), 0)

        set_highlighted_action(menu, None)
        self.assertFalse(second_row.highlighted)
        self.assertNotEqual(
            _row_top_center_color(second_row).name(), DARK_PALETTE.bg_hover.lower()
        )
        self.assertGreater(_bar_accent_count(checked_row, DARK_PALETTE), 0)

    def test_checked_row_follows_dark_and_light_tokens(self) -> None:
        """다크와 라이트 스타일시트 모두 고른 행을 그 팔레트 `bg_hover` 배경과 막대로 그리는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=palette.name):
                menu = self._menu(palette)
                action = build_row_group_action(
                    menu,
                    RowGroupMenuEntry("폴더", "folder", count=3, checked=True),
                    palette,
                )
                menu.addAction(action)
                menu.show()
                _APP.processEvents()
                row = row_group_action_row(action)
                assert row is not None
                self.assertEqual(
                    _row_top_center_color(row).name(), palette.bg_hover.lower()
                )
                self.assertGreater(_bar_accent_count(row, palette), 0)
                menu.close()

    def test_apply_theme_recolors_the_badge(self) -> None:
        """테마를 바꾸면 행 알약 배지가 새 팔레트 토큰으로 다시 칠해지는지 검증"""
        menu = self._menu()
        action = build_row_group_action(
            menu, RowGroupMenuEntry("폴더", "folder", count=4), DARK_PALETTE
        )
        menu.addAction(action)
        row = row_group_action_row(action)
        assert row is not None
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            row.apply_theme(palette)
            self.assertIn(palette.bg_elevated, row.badge.styleSheet())
            self.assertIn(palette.text_secondary, row.badge.styleSheet())


class TestRowGroupMenuInFilterBar(GuiTestCase):
    """필터 바 그룹 드롭다운이 행 배지, 강조, 클릭 동작을 그대로 살리는지 검증"""

    def _bar(self) -> FilterTuningBar:
        """묶기 항목과 그룹 수를 채운 필터 바를 만들어 정리를 등록하고 반환"""
        bar = FilterTuningBar()
        self.addCleanup(bar.close)
        bar.set_row_group_options([("folder", "폴더"), ("column:4", "코덱")])
        bar.set_row_group_counts({"folder": 2, "column:4": 0})
        return bar

    def test_menu_rows_keep_plain_action_text(self) -> None:
        """메뉴 동작 글자가 이름뿐이라 hovered 시그널과 접근성 이름이 개수를 섞지 않는지 검증"""
        bar = self._bar()
        actions = button_menu_actions(bar.btn_row_group)
        self.assertEqual(
            [act.text() for act in actions if act.text()],
            ["없음", "폴더", "코덱", "모든 그룹 펼치기", "모든 그룹 접기"],
        )
        # - 옵션 세 개와 명령 두 개는 체크 가능 여부로 나뉘고 그 사이에 구분선 하나
        self.assertEqual(
            [act.isSeparator() for act in actions],
            [False, False, False, True, False, False],
        )
        self.assertEqual(
            [act.text() for act in actions if act.isCheckable()], ["없음", "폴더", "코덱"]
        )
        self.assertEqual(
            [act.text() for act in actions if not act.isCheckable() and not act.isSeparator()],
            ["모든 그룹 펼치기", "모든 그룹 접기"],
        )

    def test_hovered_signal_highlights_exactly_one_row(self) -> None:
        """메뉴 hovered 시그널이 그 항목 행만 강조하고 닫으면 지우는지 검증"""
        bar = self._bar()
        menu = button_menu(bar.btn_row_group)
        menu.hovered.emit(button_menu_action(bar.btn_row_group, "폴더"))
        folder_row = row_group_action_row(button_menu_action(bar.btn_row_group, "폴더"))
        codec_row = row_group_action_row(button_menu_action(bar.btn_row_group, "코덱"))
        none_row = row_group_action_row(button_menu_action(bar.btn_row_group, "없음"))
        assert folder_row is not None and codec_row is not None and none_row is not None
        self.assertTrue(folder_row.highlighted)
        self.assertFalse(codec_row.highlighted)
        self.assertFalse(none_row.highlighted)

        menu.aboutToHide.emit()
        self.assertFalse(folder_row.highlighted)

    def test_keyboard_navigation_highlights_the_active_row(self) -> None:
        """키보드로 항목을 옮기면 그 행이 강조되고 클릭으로 기존 동작이 실행되는지 검증"""
        bar = self._bar()
        selected: list[str] = []
        bar.row_group_selected.connect(selected.append)
        menu = button_menu(bar.btn_row_group)
        self.addCleanup(menu.close)
        menu.popup(bar.mapToGlobal(bar.rect().bottomLeft()))
        _APP.processEvents()
        self.assertTrue(wait_until(menu.isVisible))

        _send_key_click(menu, Qt.Key.Key_Down)
        _APP.processEvents()
        active = menu.activeAction()
        assert active is not None
        row = row_group_action_row(active)
        assert row is not None
        self.assertTrue(row.highlighted)

        geometry = menu.actionGeometry(active)
        _send_mouse_click(menu, Qt.MouseButton.LeftButton, pos=geometry.center())
        _APP.processEvents()
        self.assertFalse(menu.isVisible())
        # - 마우스 이동 없이 첫 항목(`없음`)이 선택돼 빈 키가 나가고 메뉴가 닫힘
        self.assertEqual(selected, [""])

    def test_button_padding_style_reserves_the_badge_spot(self) -> None:
        """그룹 버튼 오른쪽 여백이 알약 몫만큼만 잡히고 0이면 비는지 검증"""
        self.assertEqual(row_group_button_padding_style(0), "")
        style = row_group_button_padding_style(30)
        self.assertIn("QPushButton#RowGroupButton", style)
        self.assertIn("padding-right: 30px;", style)

    def test_button_badge_is_hidden_without_a_group(self) -> None:
        """그룹을 고르지 않았을 때 그룹 버튼 알약이 숨고 여백도 남지 않는지 검증"""
        bar = self._bar()
        badge = filter_bar_badge(bar.btn_row_group)
        self.assertTrue(badge.isHidden())
        self.assertEqual(bar.btn_row_group.styleSheet(), "")
        self.assertEqual(bar.btn_row_group.text(), "그룹: 없음")

        bar.set_row_group("folder", label="폴더", count=3)
        self.assertFalse(badge.isHidden())
        self.assertEqual(badge.count, 3)

    def test_place_badge_keeps_it_inside_the_button(self) -> None:
        """알약 배지가 버튼 오른쪽 캐럿 앞에 놓여 밖으로 나가지 않는지 검증"""
        button = QPushButton("그룹: 폴더")
        button.setObjectName("RowGroupButton")
        self.addCleanup(button.close)
        button.resize(160, 28)
        badge = FilterBarCountBadge(button)
        badge.set_count(4)
        badge.setVisible(True)
        place_row_group_button_badge(button, badge)
        self.assertGreaterEqual(badge.x(), 0)
        self.assertLessEqual(badge.x() + badge.width(), button.width())
        self.assertEqual(
            badge.x(),
            button.width() - ROW_GROUP_CARET_RESERVE_PX - ROW_GROUP_BADGE_GAP_PX - badge.width(),
        )
        self.assertEqual(badge.y(), (button.height() - badge.height()) // 2)


class TestRowGroupButton(GuiTestCase):
    """그룹 버튼이 메뉴 수명, 선택 발행, 알약 배치를 스스로 지키는지 검증"""

    def _button(self) -> RowGroupButton:
        """묶기 항목과 그룹 수를 채운 그룹 버튼을 만들어 정리를 등록하고 반환"""
        button = RowGroupButton(None, palette=DARK_PALETTE)
        button.set_options([("folder", "폴더"), ("column:4", "코덱")])
        button.set_counts({"folder": 2, "column:4": 0})
        self.addCleanup(button.close)
        return button

    def test_open_menu_keeps_actions_until_reopened(self) -> None:
        """메뉴가 열려 있는 동안 바꾼 옵션은 열린 메뉴에 반영하지 않고, 다시 열 때 새 항목으로 다시 만드는지 검증"""
        button = self._button()
        menu = button_menu(button)
        self.addCleanup(menu.close)
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
        self.assertTrue(wait_until(menu.isVisible))
        before = list(menu.actions())

        button.set_options([("folder", "폴더"), ("column:2", "해상도")])
        self.assertEqual(list(menu.actions()), before)

        menu.close()
        _APP.processEvents()
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
        self.assertTrue(wait_until(menu.isVisible))
        texts = [action.text() for action in menu.actions() if action.text()]
        self.assertEqual(
            texts,
            ["없음", "폴더", "해상도", "모든 그룹 펼치기", "모든 그룹 접기"],
        )
        self.assertNotIn("코덱", texts)

    def test_action_survives_its_own_trigger(self) -> None:
        """선택 처리 중 옵션과 선택을 다시 반영해도 실행한 항목이 살아 있고 한 번만 알리는지 검증"""
        button = self._button()
        target = button_menu_action(button, "코덱")
        seen: list[tuple[bool, str, str]] = []

        def on_selected(key: str) -> None:
            button.set_options([("folder", "폴더"), ("column:4", "코덱")])
            button.set_selection(key, label="코덱", count=3)
            seen.append((target.isChecked(), button.text(), button.selection_text))

        button.selected.connect(on_selected)
        target.trigger()

        self.assertEqual(seen, [(True, "그룹: 코덱", "그룹: 코덱 (3)")])
        self.assertIn("코덱", [action.text() for action in button_menu_actions(button)])
        self.assertTrue(target.isChecked())

    def test_opening_slot_counts_land_in_the_same_opening(self) -> None:
        """열기 직전 슬롯이 공급한 개수가 같은 열기에서 만든 행의 알약으로 보이는지 검증"""
        button = self._button()
        openings: list[int] = []

        def on_opening() -> None:
            openings.append(1)
            button.set_counts({"folder": 4, "column:4": 7})

        button.menu_opening.connect(on_opening)
        button_menu(button).aboutToShow.emit()

        self.assertEqual(len(openings), 1)
        rows = [
            row_group_action_row(action)
            for action in button_menu_actions(button)
            if action.text() in ("폴더", "코덱")
        ]
        self.assertEqual(
            [(row.badge.count if row is not None else None, row.badge.isHidden() if row is not None else None) for row in rows],
            [(4, False), (7, False)],
        )

    def test_badge_stays_left_of_the_caret_after_resize(self) -> None:
        """버튼 폭이 바뀌면 알약이 캐럿 앞 자리로 다시 붙는지 검증"""
        button = self._button()
        button.show()
        _APP.processEvents()
        button.set_selection("folder", label="폴더", count=5)
        badge = filter_bar_badge(button)
        self.assertFalse(badge.isHidden())

        button.resize(220, 30)
        _APP.processEvents()

        self.assertEqual(
            badge.x(),
            220 - ROW_GROUP_CARET_RESERVE_PX - ROW_GROUP_BADGE_GAP_PX - badge.width(),
        )
        self.assertEqual(badge.y(), (30 - badge.height()) // 2)


if __name__ == "__main__":
    unittest.main()

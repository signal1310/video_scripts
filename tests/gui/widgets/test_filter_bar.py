"""좁은 창에서 필터 바 버튼이 단계별로 아이콘만 남는지, 아이콘 전용 버튼이 글자를 갖지 않는지 검증"""

from __future__ import annotations

import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton, QSizePolicy, QWidget

from src.gui.constants import CORNER_RADIUS_MEDIUM_PX
from src.gui.styles.icons import get_active_palette, get_icon
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.widgets.filter_bar import (
    COLLAPSE_LEVEL_CHIPS,
    COLLAPSE_LEVEL_DROPDOWNS,
    COLLAPSE_LEVEL_FULL,
    COMPACT_BUTTON_TEXT,
    COMPACT_TOOLTIP,
    REVIEW_CHIP_LABEL,
    ROW_GROUP_TOOLTIP,
    SEARCH_COMPACT_MIN_WIDTH_PX,
    SEARCH_MIN_WIDTH_PX,
    VARY_CHIP_LABEL,
    FilterTuningBar,
)
from src.gui.widgets.filter_bar_chips import (
    CHIP_REVIEW,
    CHIP_VARY,
    COUNT_BADGE_OFFSET_PX,
    REVIEW_CHIP_TOOLTIP,
    VARY_CHIP_TOOLTIP,
    count_badge_style,
)
from src.gui.widgets.header_bar import EXCEPTION_BUTTON_TEXT, HeaderBar
from src.gui.widgets.row_group_menu import (
    ROW_GROUP_BADGE_GAP_PX,
    ROW_GROUP_CARET_RESERVE_PX,
    ROW_GROUP_TEXT_GAP_PX,
    row_group_action_row,
)
from tests._gui_helpers import GuiTestCase, button_menu_action, filter_bar_badge

_APP = QApplication.instance() or QApplication([])

# - 접힘 대상 네 버튼을 접힘 단계 순서대로 나열한 (속성 이름, 단계)
COLLAPSE_STEPS: tuple[tuple[str, int], ...] = (
    ("btn_review_filter", COLLAPSE_LEVEL_CHIPS),
    ("btn_vary_filter", COLLAPSE_LEVEL_CHIPS),
    ("btn_column_preset", COLLAPSE_LEVEL_DROPDOWNS),
    ("btn_row_group", COLLAPSE_LEVEL_DROPDOWNS),
)
# - 창 폭과 무관하게 늘 아이콘만 보이는 필터 바 버튼
ICON_ONLY_BUTTONS: tuple[str, ...] = ("btn_compact",)
COLLAPSE_LEVELS: list[int] = [COLLAPSE_LEVEL_FULL, COLLAPSE_LEVEL_CHIPS, COLLAPSE_LEVEL_DROPDOWNS]
WIDE_WIDTH_PX: int = 1400
# - 접힘 단계별로 그 단계가 실제 적용되는 폭을 찾을 때 내려가는 범위
PROBE_WIDTHS_PX: range = range(WIDE_WIDTH_PX, 480, -10)
CLIPPING_WIDTHS_PX: range = range(1500, 520, -20)
# - PyQt6 스텁이 QTest.mouseMove를 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_mouse_move: Callable[..., None] = QTest.mouseMove


def _make_bar() -> FilterTuningBar:
    """접힘 대상 버튼이 모두 보이는 상태의 필터 바를 만들어 반환"""
    bar = FilterTuningBar()
    # - 예외 규칙 버튼은 헤더 바가 소유하므로 바를 부모로 두어 정리도 함께 되게 함
    header = HeaderBar(parent=bar)
    bar.attach_exception_button(header)
    bar.set_any_filter_active(True)
    bar.set_active_column_filter_count(2)
    bar.set_review_flagged_count(3)
    bar.set_vary_flagged_count(1)
    bar.set_exception_tokens(["alpha", "beta"])
    bar.set_row_group("column:4", label="코덱", count=12)
    return bar


def _exception_header(bar: FilterTuningBar) -> HeaderBar:
    """필터 바에 연결된 헤더 바를 반환(예외 규칙 버튼이 그곳에 있음)"""
    header = bar.findChild(HeaderBar)
    if not isinstance(header, HeaderBar):
        raise AssertionError("필터 바에 연결된 헤더 바가 없음")
    return header


def _button_center_color(button: QPushButton) -> QColor:
    """버튼 위쪽 가운데 픽셀 색. 아이콘과 글자가 닿지 않는 자리라 배경색을 읽을 수 있음"""
    image = button.grab().toImage()
    return image.pixelColor(image.width() // 2, 6)


def _chip_row_colors(bar: QWidget, button: QPushButton) -> set[str]:
    """부모 위에 그린 칩의 세로 가운데 줄 색 집합. 칩 배경과 테두리, 글자색을 함께 읽음"""
    image = bar.grab().toImage()
    origin = button.mapTo(bar, QPoint(0, 0))
    y = origin.y() + button.height() // 2
    return {
        image.pixelColor(x, y).name().lower()
        for x in range(origin.x(), origin.x() + button.width())
    }


class TestFilterBarCollapse(GuiTestCase):
    """필터 바의 폭에 따른 단계별 접힘, 접근성 이름, 툴팁, 잘림 여부를 검증"""

    def _shown_bar(self, width: int = WIDE_WIDTH_PX) -> FilterTuningBar:
        """지정 폭으로 보여 준 필터 바를 만들어 정리를 등록하고 반환"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.show()
        bar.resize(width, 44)
        _APP.processEvents()
        return bar

    def test_wide_width_keeps_every_full_label(self) -> None:
        """넓은 폭에서도 아이콘 전용 버튼은 글자가 없고, 나머지는 지금처럼 전체 문구를 보이는지 검증"""
        bar = self._shown_bar()
        header = _exception_header(bar)
        self.assertEqual(bar.collapse_level, COLLAPSE_LEVEL_FULL)
        self.assertEqual(bar.btn_compact.text(), "")
        self.assertEqual(header.btn_edit_exceptions.text(), "")
        self.assertEqual(bar.btn_reset_filters.text(), "")
        self.assertEqual(bar.btn_review_filter.text(), f"{REVIEW_CHIP_LABEL} 3")
        self.assertEqual(bar.btn_vary_filter.text(), f"{VARY_CHIP_LABEL} 1")
        self.assertEqual(bar.btn_column_preset.text(), "열: 기본")
        # - 그룹 수는 글자가 아니라 알약 배지로만 보임
        self.assertEqual(bar.btn_row_group.text(), "그룹: 코덱")
        row_group_badge = filter_bar_badge(bar.btn_row_group)
        self.assertTrue(row_group_badge.isVisible())
        self.assertEqual(row_group_badge.count, 12)
        self.assertEqual(filter_bar_badge(bar.btn_reset_filters).count, 2)
        self.assertFalse(filter_bar_badge(bar.btn_vary_filter).isVisible())
        # - 예외 규칙 개수는 넓은 폭에서도 배지로 보임
        self.assertTrue(header._exception_badge.isVisible())
        self.assertEqual(header._exception_badge.count, 2)

    def test_level_grows_as_the_bar_narrows(self) -> None:
        """폭을 줄이면 접힘 단계가 0에서 2까지 차례로 올라가는지 검증"""
        bar = self._shown_bar()
        levels: list[int] = []
        for width in range(WIDE_WIDTH_PX, 500, -20):
            bar.resize(width, 44)
            _APP.processEvents()
            if not levels or levels[-1] != bar.collapse_level:
                levels.append(bar.collapse_level)
        self.assertEqual(levels, COLLAPSE_LEVELS)

    def _level_widths(self, bar: FilterTuningBar) -> dict[int, int]:
        """각 접힘 단계가 처음 나타나는 폭을 폭을 줄여 가며 찾아 반환"""
        widths: dict[int, int] = {}
        for width in PROBE_WIDTHS_PX:
            bar.resize(width, 44)
            _APP.processEvents()
            widths.setdefault(bar.collapse_level, width)
        self.assertEqual(sorted(widths), COLLAPSE_LEVELS)
        return widths

    def _at_level(self, bar: FilterTuningBar, level: int) -> None:
        """지정 단계가 적용되는 폭으로 필터 바를 맞춤"""
        width = self._level_widths(bar)[level]
        bar.resize(width, 44)
        _APP.processEvents()
        self.assertEqual(bar.collapse_level, level)

    def test_each_step_collapses_only_its_buttons(self) -> None:
        """각 단계에서 그 단계까지의 버튼만 글자가 비고, 나머지는 전체 문구를 유지하는지 검증"""
        bar = self._shown_bar()
        full_labels = {name: getattr(bar, name).text() for name, _step in COLLAPSE_STEPS}
        widths = self._level_widths(bar)
        for level in sorted(widths):
            bar.resize(widths[level], 44)
            _APP.processEvents()
            self.assertEqual(bar.collapse_level, level)
            for name, step in COLLAPSE_STEPS:
                button = getattr(bar, name)
                if step <= level:
                    self.assertEqual(button.text(), "", f"{name} at level {level}")
                else:
                    self.assertEqual(button.text(), full_labels[name], f"{name} at level {level}")

    def test_collapsed_buttons_keep_accessible_name_and_tooltip(self) -> None:
        """접힌 버튼도 전체 이름을 접근성 이름으로 유지하고 툴팁이 비지 않는지 검증"""
        bar = self._shown_bar(width=620)
        header = _exception_header(bar)
        self.assertEqual(bar.collapse_level, COLLAPSE_LEVEL_DROPDOWNS)
        self.assertEqual(bar.btn_compact.accessibleName(), COMPACT_BUTTON_TEXT)
        self.assertEqual(header.btn_edit_exceptions.accessibleName(), EXCEPTION_BUTTON_TEXT)
        self.assertEqual(bar.btn_reset_filters.accessibleName(), "필터 초기화")
        self.assertEqual(bar.btn_review_filter.accessibleName(), REVIEW_CHIP_LABEL)
        self.assertEqual(bar.btn_vary_filter.accessibleName(), VARY_CHIP_LABEL)
        self.assertEqual(bar.btn_column_preset.accessibleName(), "열: 기본")
        self.assertEqual(bar.btn_row_group.accessibleName(), "그룹: 코덱")
        for name, _step in COLLAPSE_STEPS:
            self.assertTrue(getattr(bar, name).toolTip(), name)
        for name in ICON_ONLY_BUTTONS:
            self.assertTrue(getattr(bar, name).toolTip(), name)
        self.assertTrue(bar.btn_reset_filters.toolTip())

    def test_column_preset_dropdown_shows_action_tooltips(self) -> None:
        """필터 바 열 프리셋 드롭다운 메뉴가 항목 툴팁을 표시하도록 켜져 있는지 검증"""
        bar = self._shown_bar()
        menu = bar.btn_column_preset.menu()
        self.assertIsNotNone(menu)
        assert menu is not None
        self.assertTrue(menu.toolTipsVisible())
        actions = [action for action in menu.actions() if not action.isSeparator()]
        self.assertTrue(actions)
        self.assertTrue(all(action.toolTip().strip() for action in actions))

    def test_dropdown_tooltips_carry_the_current_value(self) -> None:
        """접힌 열, 그룹 드롭다운 툴팁에 지금 값이 붙고 넓은 폭에서는 원래 툴팁만 남는지 검증"""
        bar = self._shown_bar(width=620)
        self.assertIn("열: 기본", bar.btn_column_preset.toolTip())
        self.assertIn("그룹: 코덱 (12)", bar.btn_row_group.toolTip())
        self.assertIn(ROW_GROUP_TOOLTIP, bar.btn_row_group.toolTip())

        bar.resize(WIDE_WIDTH_PX, 44)
        _APP.processEvents()
        self.assertEqual(bar.collapse_level, COLLAPSE_LEVEL_FULL)
        self.assertNotIn("현재 값", bar.btn_column_preset.toolTip())
        self.assertEqual(bar.btn_row_group.toolTip(), ROW_GROUP_TOOLTIP)
        self.assertEqual(bar.btn_review_filter.toolTip(), REVIEW_CHIP_TOOLTIP)
        self.assertEqual(bar.btn_vary_filter.toolTip(), VARY_CHIP_TOOLTIP)

    def test_chip_badges_show_the_count_only_while_collapsed(self) -> None:
        """통합 초기화 배지는 늘 총 개수를 보이고, 두 필터 칩은 접힌 동안에만 개수를 보이는지 검증"""
        bar = self._shown_bar()
        # - 칩은 켜야 세므로 지금은 열 필터 2개만 활성
        reset_badge = filter_bar_badge(bar.btn_reset_filters)
        review_badge = filter_bar_badge(bar.btn_review_filter)
        vary_badge = filter_bar_badge(bar.btn_vary_filter)
        self.assertEqual(reset_badge.count, 2)
        self._at_level(bar, COLLAPSE_LEVEL_CHIPS)
        self.assertTrue(review_badge.isVisible())
        self.assertTrue(vary_badge.isVisible())
        self.assertEqual(review_badge.count, 3)
        self.assertEqual(vary_badge.count, 1)

        bar.set_active_column_filter_count(3)
        _APP.processEvents()
        self.assertEqual(reset_badge.count, 3)

        bar.set_active_column_filter_count(0)
        _APP.processEvents()
        self.assertEqual(reset_badge.count, 0)

        bar.resize(WIDE_WIDTH_PX, 44)
        _APP.processEvents()
        self.assertFalse(review_badge.isVisible())
        self.assertFalse(vary_badge.isVisible())

    def test_search_keeps_its_minimum_width_until_the_last_step(self) -> None:
        """검색창이 마지막 단계 전까지 기본 최소 폭을 지키고 마지막에만 더 줄어드는지 검증"""
        bar = self._shown_bar()
        self._at_level(bar, COLLAPSE_LEVEL_CHIPS)
        self.assertEqual(bar.search_edit.minimumWidth(), SEARCH_MIN_WIDTH_PX)

        self._at_level(bar, COLLAPSE_LEVEL_DROPDOWNS)
        self.assertEqual(bar.search_edit.minimumWidth(), SEARCH_COMPACT_MIN_WIDTH_PX)

    def test_longer_exception_label_recollapses_at_the_wide_boundary(self) -> None:
        """넓은 단계 경계 폭에서 예외 규칙 개수가 늘어도 버튼이 다시 접히지 않고 배지로만 보이는지 검증"""
        bar = self._shown_bar()
        boundary = WIDE_WIDTH_PX
        for width in PROBE_WIDTHS_PX:
            bar.resize(width, 44)
            _APP.processEvents()
            if bar.collapse_level != 0:
                break
            boundary = width
        bar.resize(boundary, 44)
        _APP.processEvents()
        self.assertEqual(bar.collapse_level, 0)
        bar.set_disabled_exception_count(3)
        _APP.processEvents()
        button = _exception_header(bar).btn_edit_exceptions
        self.assertEqual(button.text(), "")
        self.assertEqual(bar.collapse_level, COLLAPSE_LEVEL_FULL)
        self.assertIn("비활성 규칙: 3개", button.toolTip())

    def test_no_button_text_is_wider_than_its_geometry(self) -> None:
        """어느 폭에서도 글자가 남아 있는 버튼의 폭이 sizeHint보다 작지 않은지 검증"""
        bar = self._shown_bar()
        clipped: list[str] = []
        for width in CLIPPING_WIDTHS_PX:
            bar.resize(width, 44)
            _APP.processEvents()
            for name, _step in COLLAPSE_STEPS:
                button = getattr(bar, name)
                if button.text() and button.geometry().width() < button.sizeHint().width():
                    clipped.append(f"{name}@{width}")
        self.assertEqual(clipped, [])

    def test_minimum_size_allows_collapsing_into_a_narrow_window(self) -> None:
        """최소 크기가 모든 글자를 편 폭이 아니라 가장 깊이 접힌 폭이라 좁은 창에서도 잘리지 않는지 검증"""
        bar = self._shown_bar()
        full_requirement = bar._collapse.required_width()
        self.assertEqual(bar.collapse_level, COLLAPSE_LEVEL_FULL)
        self.assertLess(bar.minimumSizeHint().width(), full_requirement)
        self.assertLess(bar.minimumSizeHint().width(), 700)

    def test_widening_restores_the_full_labels(self) -> None:
        """좁혔다가 다시 넓히면 모든 버튼이 전체 문구로 돌아오는지 검증"""
        bar = self._shown_bar()
        bar = self._shown_bar(width=560)
        _APP.processEvents()
        self.assertGreaterEqual(bar.collapse_level, COLLAPSE_LEVEL_CHIPS)
        self.assertEqual(bar.btn_column_preset.text(), "")

        bar.resize(WIDE_WIDTH_PX, 44)
        _APP.processEvents()
        self.assertEqual(bar.collapse_level, COLLAPSE_LEVEL_FULL)
        self.assertEqual(bar.btn_column_preset.text(), "열: 기본")
        self.assertEqual(bar.btn_row_group.text(), "그룹: 코덱")
        self.assertEqual(bar.btn_compact.text(), "")

    def test_labels_follow_later_state_changes(self) -> None:
        """접힌 뒤 프리셋, 그룹, 규칙 수가 바뀌어도 다시 펼치면 새 문구와 배지가 나오는지 검증"""
        bar = self._shown_bar(width=620)
        bar.set_column_preset("quality")
        bar.set_row_group("folder", label="폴더", count=4)
        bar.set_exception_tokens(["a", "b", "c"])
        _APP.processEvents()
        header = _exception_header(bar)
        self.assertEqual(bar.btn_column_preset.text(), "")
        self.assertEqual(bar.btn_row_group.text(), "")
        self.assertEqual(header.btn_edit_exceptions.text(), "")
        self.assertEqual(header._exception_badge.count, 3)
        self.assertIn("열: 화질, 해상도", bar.btn_column_preset.toolTip())
        self.assertIn("그룹: 폴더 (4)", bar.btn_row_group.toolTip())

        bar.resize(WIDE_WIDTH_PX, 44)
        _APP.processEvents()
        self.assertEqual(bar.btn_column_preset.text(), "열: 화질, 해상도")
        self.assertEqual(bar.btn_row_group.text(), "그룹: 폴더")
        self.assertEqual(filter_bar_badge(bar.btn_row_group).count, 4)
        self.assertEqual(header.btn_edit_exceptions.text(), "")
        self.assertEqual(header._exception_badge.count, 3)

    def test_flat_button_states_use_palette_tokens(self) -> None:
        """필터 바 버튼이 두 테마에서 쉼은 투명, 호버는 bg_hover로 그려지고 통합 초기화만 강조 배색을 쓰는지 검증"""
        from src.gui.styles.stylesheet import build_stylesheet

        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            bar = _make_bar()
            self.addCleanup(bar.close)
            bar.setStyleSheet(build_stylesheet(palette))
            bar.show()
            bar.resize(WIDE_WIDTH_PX, 44)
            _APP.processEvents()

            button = bar.btn_column_preset
            self.assertEqual(bar.collapse_level, COLLAPSE_LEVEL_FULL)
            # - 쉼 상태 배경은 투명이라 따로 칠하지 않고 부모 필터 바의 카드 배경이 그대로 보임
            rest = _button_center_color(button)
            self.assertEqual((rest.alpha(), rest.name()), (0, "#000000"))

            _send_mouse_move(bar.search_edit, QPoint(4, 4))
            _APP.processEvents()
            _send_mouse_move(button, QPoint(button.width() // 2, button.height() // 2))
            _APP.processEvents()
            self.assertEqual(_button_center_color(button).name(), palette.bg_hover.lower())

            # - 통합 초기화 버튼은 쉼에도 은은한 파란 강조 배경을 유지
            _send_mouse_move(bar.search_edit, QPoint(4, 4))
            _APP.processEvents()
            image = bar.btn_reset_filters.grab().toImage()
            self.assertEqual(
                image.pixelColor(5, image.height() // 2).name(), palette.bg_selected.lower()
            )
            bar.hide()

    def test_reset_button_qss_uses_bg_selected_and_fg_accent(self) -> None:
        """통합 초기화 버튼 QSS가 두 테마에서 bg_selected와 fg_accent 토큰을 쓰는지 검증"""
        from src.gui.styles.stylesheet import build_stylesheet

        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            qss = build_stylesheet(palette)
            rule = (
                "QFrame#FilterBar QPushButton#ClearAllFiltersButton {\n"
                f"    background-color: {palette.bg_selected};\n"
                f"    color: {palette.fg_accent};\n"
                "    border: 1px solid transparent;\n"
                f"    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;\n"
            )
            self.assertIn(rule, qss)
            self.assertNotIn("ClearColumnFiltersButton", qss)

    def test_reset_button_sits_between_search_and_margin_chips(self) -> None:
        """통합 초기화 버튼이 검색창 바로 뒤, 두 여백 칩 앞에 놓여 필터가 켜져도 칩이 밀리지 않는지 검증"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        layout = bar.layout()
        assert layout is not None
        order: list[QWidget] = []
        for index in range(layout.count()):
            item = layout.itemAt(index)
            widget = item.widget() if item is not None else None
            if widget is not None:
                order.append(widget)
        reset_at = order.index(bar.btn_reset_filters)
        self.assertIs(order[reset_at - 1], bar.search_edit)
        self.assertIs(order[reset_at + 1], bar.btn_review_filter)
        self.assertIs(order[reset_at + 2], bar.btn_vary_filter)

    def test_reset_button_is_a_flat_icon_with_total_count_badge(self) -> None:
        """통합 초기화 버튼이 글자 없는 정사각 아이콘 버튼이고 총 활성 필터 수를 배지로 보이는지 검증"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.btn_review_filter.click()
        bar.btn_vary_filter.click()
        button = bar.btn_reset_filters
        self.assertEqual(button.text(), "")
        self.assertEqual(button.accessibleName(), "필터 초기화")
        self.assertEqual(button.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Fixed)
        self.assertEqual(button.width(), button.height())
        self.assertFalse(button.icon().isNull())
        self.assertEqual(filter_bar_badge(button).count, 4)
        self.assertIn("적용 중인 필터 (4개)", button.toolTip())
        self.assertIn("여백 확인 필요", button.toolTip())
        self.assertIn("구간별 여백 차이", button.toolTip())
        self.assertIn("열 필터 2개", button.toolTip())
        self.assertIn("클릭하면 검색어와 모든 필터를 초기화합니다.", button.toolTip())

        # - 검색어가 있으면 1을 더하고, 필터가 하나도 없으면 숨김
        bar.search_edit.setText("clip")
        _APP.processEvents()
        self.assertEqual(filter_bar_badge(button).count, 5)
        bar.search_edit.clear()
        bar.set_active_column_filter_count(0)
        bar.clear_chip_filters()
        bar.set_any_filter_active(False)
        _APP.processEvents()
        self.assertTrue(button.isHidden())
        self.assertEqual(filter_bar_badge(button).count, 0)

    def test_whitespace_only_search_hides_reset_button_and_counts_zero(self) -> None:
        """공백만 입력한 검색어는 활성 필터로 세지 않고 초기화 버튼도 숨기는지 검증"""
        bar = self._shown_bar()
        button = bar.btn_reset_filters
        badge = filter_bar_badge(button)
        bar.search_edit.setText("   ")
        _APP.processEvents()
        # - 칩이 꺼져 있으므로 열 필터 2개만 남음
        self.assertEqual(badge.count, 2)
        self.assertTrue(badge.isVisible())
        self.assertEqual(
            button.toolTip().splitlines(),
            [
                "필터 초기화",
                "적용 중인 필터 (2개)",
                "- 열 필터 2개",
                "클릭하면 검색어와 모든 필터를 초기화합니다.",
            ],
        )

        # - 다른 필터가 없으면 프록시 상태만 참이어도 배지가 0이라 버튼을 숨김
        bar.set_active_column_filter_count(0)
        bar.clear_chip_filters()
        bar.set_any_filter_active(True)
        _APP.processEvents()
        self.assertEqual(badge.count, 0)
        self.assertFalse(badge.isVisible())
        self.assertTrue(button.isHidden())
        self.assertEqual(
            button.toolTip().splitlines(),
            ["필터 초기화", "클릭하면 검색어와 모든 필터를 초기화합니다."],
        )

        bar.search_edit.setText("  clip  ")
        _APP.processEvents()
        self.assertEqual(badge.count, 1)
        self.assertFalse(button.isHidden())
        # - 앞뒤 공백은 툴팁의 검색어 표기에서도 제거하고, 검색어가 목록의 첫 줄
        self.assertEqual(
            button.toolTip().splitlines(),
            [
                "필터 초기화",
                "적용 중인 필터 (1개)",
                "- 검색어: clip",
                "클릭하면 검색어와 모든 필터를 초기화합니다.",
            ],
        )

    def test_filter_bar_buttons_only_take_keyboard_tab_focus(self) -> None:
        """필터 바 버튼이 마우스 클릭이나 가로 스크롤로 포커스 테두리를 남기지 않도록 탭 포커스만 받는지 검증"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        buttons = bar.findChildren(QPushButton)
        self.assertTrue(buttons)
        for button in buttons:
            with self.subTest(button=button.objectName() or button.accessibleName()):
                self.assertEqual(button.focusPolicy(), Qt.FocusPolicy.TabFocus)

    def test_chip_border_and_fill_survive_the_flat_button_rule(self) -> None:
        """여백 확인 칩이 미선택 시 투명 배경과 경고색 테두리, 선택 시 경고색 배경을 유지하는지 검증"""
        from src.gui.styles.stylesheet import build_stylesheet

        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            bar = _make_bar()
            self.addCleanup(bar.close)
            bar.setStyleSheet(build_stylesheet(palette))
            bar.show()
            bar.resize(WIDE_WIDTH_PX, 44)
            _APP.processEvents()
            unfilled = _chip_row_colors(bar, bar.btn_review_filter)
            self.assertIn(palette.badge_pending[1].lower(), unfilled)
            self.assertNotIn(palette.badge_pending[0].lower(), unfilled)
            bar.btn_review_filter.setChecked(True)
            _APP.processEvents()
            filled = _chip_row_colors(bar, bar.btn_review_filter)
            self.assertIn(palette.badge_pending[0].lower(), filled)
            self.assertIn(palette.badge_pending[1].lower(), filled)

    def test_vary_chip_border_and_fill_use_the_taupe_tokens(self) -> None:
        """구간별 여백 차이 칩이 미선택 시 투명 배경, 선택 시 갈색 팔레트 토큰 배경과 테두리를 쓰는지 검증"""
        from src.gui.styles.stylesheet import build_stylesheet

        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            bar = _make_bar()
            self.addCleanup(bar.close)
            bar.setStyleSheet(build_stylesheet(palette))
            bar.show()
            bar.resize(WIDE_WIDTH_PX, 44)
            _APP.processEvents()
            unfilled = _chip_row_colors(bar, bar.btn_vary_filter)
            self.assertIn(palette.badge_vary[1].lower(), unfilled)
            self.assertNotIn(palette.badge_vary[0].lower(), unfilled)
            bar.btn_vary_filter.setChecked(True)
            _APP.processEvents()
            filled = _chip_row_colors(bar, bar.btn_vary_filter)
            self.assertIn(palette.badge_vary[0].lower(), filled)
            self.assertIn(palette.badge_vary[1].lower(), filled)

    def test_vary_chip_count_visibility_and_collapse(self) -> None:
        """구간별 여백 차이 칩이 개수 0이면 숨고, 개수가 있으면 접힘 때 배지로만 남는지 검증"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        self.addCleanup(bar.hide)
        self.assertEqual(bar.btn_vary_filter.text(), f"{VARY_CHIP_LABEL} 1")
        self.assertEqual(bar.btn_vary_filter.accessibleName(), VARY_CHIP_LABEL)
        self.assertEqual(bar.btn_vary_filter.objectName(), "VaryFilterChip")

        bar.show()
        self._at_level(bar, COLLAPSE_LEVEL_CHIPS)
        self.assertEqual(bar.btn_vary_filter.text(), "")
        vary_badge = filter_bar_badge(bar.btn_vary_filter)
        self.assertTrue(vary_badge.isVisible())
        self.assertEqual(vary_badge.count, 1)

        bar.set_vary_flagged_count(0)
        self.assertTrue(bar.btn_vary_filter.isHidden())

        bar.set_vary_flagged_count(2)
        self.assertFalse(bar.btn_vary_filter.isHidden())
        self._at_level(bar, COLLAPSE_LEVEL_FULL)
        self.assertEqual(bar.btn_vary_filter.text(), f"{VARY_CHIP_LABEL} 2")

    def test_pinned_active_chip_stays_visible_and_checked_at_zero_count(self) -> None:
        """고정 행이 남아 활성 칩의 개수가 0이 되면 버튼을 유지하고 직접 끌 수 있는지 검증"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_vary_flagged_count(1)
        bar.btn_vary_filter.click()
        events: list[tuple[bool, bool]] = []
        bar.chip_filters_changed.connect(lambda review, vary: events.append((review, vary)))

        bar.set_vary_flagged_count(0, pinned=True)
        self.assertFalse(bar.btn_vary_filter.isHidden())
        self.assertTrue(bar.vary_filter_enabled)
        self.assertEqual(bar.btn_vary_filter.text(), f"{VARY_CHIP_LABEL} 0")

        bar.btn_vary_filter.click()
        self.assertEqual(events, [(False, False)])
        self.assertTrue(bar.btn_vary_filter.isHidden())

    def test_setting_both_counts_together_emits_once_when_both_chips_clear(self) -> None:
        """두 칩의 대상 수가 함께 0이 되면 칩 시그널을 한 번만 내보내는지 검증"""
        bar = FilterTuningBar()
        self.addCleanup(bar.close)
        bar.set_flagged_counts(review=1, vary=1)
        bar.btn_review_filter.click()
        bar.btn_vary_filter.click()
        events: list[tuple[bool, bool]] = []
        bar.chip_filters_changed.connect(lambda review, vary: events.append((review, vary)))

        bar.set_flagged_counts(review=0, vary=0)

        self.assertEqual(events, [(False, False)])
        self.assertFalse(bar.review_filter_enabled)
        self.assertFalse(bar.vary_filter_enabled)

    def test_chip_filters_changed_reports_both_chips(self) -> None:
        """두 칩 중 하나를 눌러도 두 칩의 켜짐 상태가 한 번에 알려지는지 검증"""
        bar = FilterTuningBar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(1)
        bar.set_vary_flagged_count(1)
        events: list[tuple[bool, bool]] = []
        bar.chip_filters_changed.connect(lambda review, vary: events.append((review, vary)))

        bar.btn_vary_filter.click()
        bar.btn_review_filter.click()
        self.assertEqual(events, [(False, True), (True, True)])

        # - 초기화는 시그널 없이 두 칩을 함께 끔
        bar.clear_chip_filters()
        self.assertFalse(bar.review_filter_enabled)
        self.assertFalse(bar.vary_filter_enabled)
        self.assertEqual(events, [(False, True), (True, True)])

    def test_chip_badge_styles_use_their_own_palette_tokens(self) -> None:
        """두 칩 접힘 배지가 각자의 팔레트 토큰을 쓰는지 검증"""
        review_css = count_badge_style(DARK_PALETTE, CHIP_REVIEW)
        vary_css = count_badge_style(DARK_PALETTE, CHIP_VARY)
        clear_css = count_badge_style(DARK_PALETTE, "clear")
        self.assertIn(DARK_PALETTE.badge_pending[2], review_css)
        self.assertIn(DARK_PALETTE.badge_vary[2], vary_css)
        self.assertIn(DARK_PALETTE.action_primary_bg, clear_css)
        self.assertIn(f"padding: 0px {2}px;", review_css)

    def test_compact_button_swaps_icon_and_is_not_checkable(self) -> None:
        """좁게 보기 버튼이 체크 상태 없이 클릭마다 아이콘을 바꾸고 상태와 시그널을 알리는지 검증"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        button = bar.btn_compact
        self.assertFalse(button.isCheckable())
        self.assertFalse(bar.is_compact())
        self.assertEqual(button.accessibleName(), COMPACT_BUTTON_TEXT)
        self.assertEqual(button.toolTip(), COMPACT_TOOLTIP)
        self.assertEqual(
            button.icon().pixmap(14, 14).toImage(),
            get_icon("minimize-2", palette=get_active_palette(), size=14).pixmap(14, 14).toImage(),
        )

        toggles: list[bool] = []
        bar.compact_toggled.connect(toggles.append)
        button.click()
        self.assertTrue(bar.is_compact())
        self.assertEqual(button.accessibleName(), "좁게 보기 해제")
        self.assertEqual(button.toolTip(), "표의 행 간격을 기본 크기로 되돌립니다.")
        self.assertEqual(
            button.icon().pixmap(14, 14).toImage(),
            get_icon("maximize-2", palette=get_active_palette(), size=14).pixmap(14, 14).toImage(),
        )

        button.click()
        self.assertFalse(bar.is_compact())
        self.assertEqual(toggles, [True, False])
        # - 저장값 복원은 시그널 없이 모양만 맞춤
        bar.set_compact(True)
        self.assertTrue(bar.is_compact())
        self.assertEqual(toggles, [True, False])

    def test_auto_fit_and_compact_share_the_same_box(self) -> None:
        """모든 열 너비 맞춤과 좁게 보기 버튼이 같은 정사각 크기로 그려지는지 검증"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.show()
        bar.resize(WIDE_WIDTH_PX, 44)
        _APP.processEvents()
        self.assertEqual(bar.btn_auto_fit.width(), bar.btn_compact.width())
        self.assertEqual(bar.btn_auto_fit.height(), bar.btn_compact.height())
        self.assertEqual(bar.btn_auto_fit.width(), bar.btn_auto_fit.height())
        self.assertEqual(bar.btn_auto_fit.width(), bar.btn_reset_filters.width())

    def test_hidden_before_show_keeps_full_labels(self) -> None:
        """화면에 보이기 전에는 폭과 무관하게 모든 문구를 그대로 두는지 검증"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.resize(520, 44)
        self.assertFalse(bar.isVisible())
        self.assertEqual(bar.collapse_level, COLLAPSE_LEVEL_FULL)
        self.assertEqual(bar.btn_compact.text(), "")
        self.assertEqual(bar.btn_column_preset.text(), "열: 기본")

    def test_icon_only_buttons_never_show_text_at_any_width(self) -> None:
        """좁게 보기 버튼과 헤더 바의 예외 규칙 버튼이 어떤 폭에서도 글자 없이 아이콘만 보이는지 검증"""
        bar = self._shown_bar()
        header = _exception_header(bar)
        for width in (WIDE_WIDTH_PX, 900, 700, 620, 520):
            bar.resize(width, 44)
            _APP.processEvents()
            for name in ICON_ONLY_BUTTONS:
                button = getattr(bar, name)
                self.assertEqual(button.text(), "", f"{name}@{width}")
                self.assertFalse(button.icon().isNull(), f"{name}@{width}")
                self.assertGreaterEqual(button.width(), button.iconSize().width(), f"{name}@{width}")
        self.assertEqual(bar.btn_compact.accessibleName(), COMPACT_BUTTON_TEXT)
        self.assertEqual(header.btn_edit_exceptions.text(), "")
        self.assertEqual(header.btn_edit_exceptions.accessibleName(), EXCEPTION_BUTTON_TEXT)

    def test_exception_badge_follows_the_active_rule_count(self) -> None:
        """예외 규칙 배지가 활성 규칙이 있을 때만 보이고 개수를 따르며, 다 지우면 숨는지 검증"""
        bar = self._shown_bar()
        header = _exception_header(bar)
        self.assertTrue(header._exception_badge.isVisible())
        self.assertEqual(header._exception_badge.count, 2)

        bar.set_exception_tokens(["only"])
        _APP.processEvents()
        self.assertTrue(header._exception_badge.isVisible())
        self.assertEqual(header._exception_badge.count, 1)
        self.assertIn("활성 규칙 (1개): only", header.btn_edit_exceptions.toolTip())

        bar.set_exception_tokens([])
        _APP.processEvents()
        self.assertFalse(header._exception_badge.isVisible())
        self.assertEqual(header._exception_badge.count, 0)

        # - 비활성 규칙만 있어도 활성 수가 0이라 배지는 숨기고 툴팁에만 알림
        bar.set_disabled_exception_count(2)
        _APP.processEvents()
        self.assertFalse(header._exception_badge.isVisible())
        self.assertIn("비활성 규칙: 2개", header.btn_edit_exceptions.toolTip())

    def test_header_exception_button_sits_right_of_recursive(self) -> None:
        """예외 규칙 버튼이 헤더 바에서 `하위 폴더 포함` 바로 오른쪽의 독립 버튼으로 놓이는지 검증"""
        header = HeaderBar()
        self.addCleanup(header.close)
        layout = header.layout()
        assert layout is not None
        order: list[QWidget] = []
        for index in range(layout.count()):
            item = layout.itemAt(index)
            widget = item.widget() if item is not None else None
            if widget is not None:
                order.append(widget)
        recursive_at = order.index(header.btn_recursive)
        self.assertIs(order[recursive_at + 1], header.btn_edit_exceptions)
        # - `하위 폴더 포함`과 같은 아이콘 버튼 스타일을 쓰도록 같은 오브젝트 이름을 유지
        self.assertEqual(
            header.btn_edit_exceptions.objectName(), header.btn_recursive.objectName()
        )
        self.assertEqual(
            header.btn_edit_exceptions.size(), header.btn_recursive.size()
        )

    def test_header_exception_button_tooltip_follows_shortcut_and_rules(self) -> None:
        """헤더 바 예외 규칙 버튼 툴팁이 단축키와 규칙 수에 맞춰 다시 쓰이는지 검증"""
        header = HeaderBar()
        self.addCleanup(header.close)
        header.set_exception_shortcut("Ctrl+Shift+E")
        self.assertIn("(Ctrl+Shift+E)", header.btn_edit_exceptions.toolTip())

        header.set_exception_tokens(["alpha", "beta", "gamma", "delta", "epsilon", "zeta"])
        self.assertEqual(header._exception_badge.count, 6)
        self.assertIn("활성 규칙 (6개)", header.btn_edit_exceptions.toolTip())
        self.assertIn("외 1개", header.btn_edit_exceptions.toolTip())

        header.set_disabled_exception_count(2)
        self.assertIn("비활성 규칙: 2개", header.btn_edit_exceptions.toolTip())

    def test_filter_bar_owns_no_exception_controls(self) -> None:
        """필터 바가 예외 규칙 버튼과 두 번째 구분선을 더 이상 갖지 않는지 검증"""
        bar = self._shown_bar()
        self.assertFalse(hasattr(bar, "btn_edit_exceptions"))
        self.assertFalse(hasattr(bar, "_exceptions_divider"))
        layout = bar.layout()
        assert layout is not None
        widgets: list[QWidget] = []
        for index in range(layout.count()):
            item = layout.itemAt(index)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widgets.append(widget)
        self.assertEqual(widgets.count(bar._row_divider), 1)
        self.assertEqual(
            [widget.objectName() for widget in widgets].count("ToolbarDivider"), 1
        )

    def test_chip_resize_repositions_the_badge(self) -> None:
        """개수 배지를 겹쳐 둔 버튼 폭이 바뀌면 배지를 다시 붙이는지 검증"""
        bar = self._shown_bar(width=620)
        header = _exception_header(bar)
        event = QEvent(QEvent.Type.Resize)
        bar.btn_reset_filters.resize(80, 22)
        self.assertFalse(bar.eventFilter(bar.btn_reset_filters, event))
        # - 고정 크기 버튼이라 resize는 무시되고 실제 폭을 기준으로 배지를 다시 붙임
        reset_badge = filter_bar_badge(bar.btn_reset_filters)
        self.assertEqual(
            reset_badge.x(),
            bar.btn_reset_filters.width() - reset_badge.width() - COUNT_BADGE_OFFSET_PX,
        )
        self.assertFalse(bar.eventFilter(bar.btn_review_filter, event))
        self.assertFalse(header.eventFilter(header.btn_edit_exceptions, event))
        badge = header._exception_badge
        self.assertGreaterEqual(badge.x(), 0)
        self.assertLessEqual(badge.x() + badge.width(), header.btn_edit_exceptions.width())
        self.assertFalse(bar.eventFilter(bar.search_edit, event))

    def test_group_button_badge_sits_left_of_the_caret(self) -> None:
        """그룹 버튼이 글자에 개수를 섞지 않고 캐럿 앞 알약으로 그룹 수를 보이는지 검증"""
        bar = self._shown_bar()
        button = bar.btn_row_group
        badge = filter_bar_badge(button)
        self.assertEqual(button.text(), "그룹: 코덱")
        self.assertTrue(badge.isVisible())
        self.assertEqual(badge.count, 12)
        # - 알약 자리만큼 오른쪽 여백을 비워 캐럿과 겹치지 않게 함
        pad = badge.width() + ROW_GROUP_BADGE_GAP_PX + ROW_GROUP_TEXT_GAP_PX
        self.assertGreater(pad, 0)
        self.assertIn(f"padding-right: {pad}px;", button.styleSheet())
        self.assertLessEqual(badge.x() + badge.width(), button.width())
        self.assertGreaterEqual(badge.x(), 0)
        self.assertEqual(
            badge.x(),
            max(
                0,
                button.width() - ROW_GROUP_CARET_RESERVE_PX - ROW_GROUP_BADGE_GAP_PX - badge.width(),
            ),
        )
        self.assertEqual(badge.y(), (button.height() - badge.height()) // 2)

        bar.set_row_group("", label="", count=0)
        _APP.processEvents()
        self.assertEqual(button.text(), "그룹: 없음")
        self.assertFalse(badge.isVisible())
        self.assertEqual(button.styleSheet(), "")

    def test_group_badge_and_rows_use_palette_tokens_on_theme_change(self) -> None:
        """테마를 바꾸면 그룹 알약과 드롭다운 행 이름, 배지 색이 새 팔레트 토큰을 따르는지 검증"""
        bar = self._shown_bar()
        bar.set_row_group_options([("folder", "폴더")])
        bar.set_row_group_counts({"folder": 2})
        badge = filter_bar_badge(bar.btn_row_group)
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            bar.apply_theme(palette)
            self.assertIn(palette.bg_elevated, badge.styleSheet())
            self.assertIn(palette.text_secondary, badge.styleSheet())
            row = row_group_action_row(button_menu_action(bar.btn_row_group, "폴더"))
            assert row is not None
            self.assertIn(palette.bg_elevated, row.badge.styleSheet())
            self.assertIn(palette.text_secondary, row.badge.styleSheet())

        """테마를 바꾸면 접힌 상태를 유지한 채 아이콘과 배지 색이 새 팔레트를 따르는지 검증"""
        bar = self._shown_bar()
        self._at_level(bar, COLLAPSE_LEVEL_CHIPS)
        header = _exception_header(bar)
        reset_badge = filter_bar_badge(bar.btn_reset_filters)
        review_badge = filter_bar_badge(bar.btn_review_filter)
        vary_badge = filter_bar_badge(bar.btn_vary_filter)
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            bar.apply_theme(palette)
            header.apply_theme(palette)
            self.assertFalse(bar.btn_column_preset.icon().isNull())
            self.assertFalse(bar.btn_reset_filters.icon().isNull())
            self.assertIn(palette.action_primary_bg, reset_badge.styleSheet())
            self.assertIn(palette.badge_pending[2], review_badge.styleSheet())
            self.assertIn(palette.badge_vary[2], vary_badge.styleSheet())
            self.assertIn(palette.action_primary_bg, header._exception_badge.styleSheet())
            self.assertEqual(header.btn_edit_exceptions.text(), "")
        self.assertEqual(bar.collapse_level, COLLAPSE_LEVEL_CHIPS)


if __name__ == "__main__":
    unittest.main()

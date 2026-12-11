"""전체 QSS 조립, 동적 상태 속성 설정 및 조각 간 objectName 중복 금지를 검증하는 테스트"""

import re
import unittest

from PyQt6.QtWidgets import QApplication, QLineEdit

from src.gui.constants import CORNER_RADIUS_SMALL_PX, ROW_GROUP_SELECTED_NAME_WEIGHT
from src.gui.dialogs.encode_progress_layout import build_progress_window_qss
from src.gui.styles.menu_indicators import (
    MENU_DROPDOWN_PROPERTY,
    MENU_DROPDOWN_VALUE,
)
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.qss_dialogs import build_dialogs_qss
from src.gui.styles.qss_preview import build_preview_qss
from src.gui.styles.qss_table import build_table_qss
from src.gui.styles.qss_widgets import build_widgets_qss
from src.gui.styles.stylesheet import (
    CHECKBOX_INDICATOR_RADIUS_PX,
    MENU_DROPDOWN_ITEM_PADDING_RIGHT_PX,
    MENU_ITEM_PADDING_LEFT_PX,
    _build_common_qss,
    build_menu_qss,
    build_stylesheet,
    set_state_property,
)
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


class TestStylesheet(GuiTestCase):
    """QSS 조립과 상태 속성, 조각 간 objectName 분리 무결성을 검증"""

    def test_build_stylesheet_dark_and_light_exclude_dead_selectors(self) -> None:
        """다크, 라이트 팔레트에서 QSS가 생성되고 제거된 죽은 선택자가 없음을 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            self.assertIn("QMainWindow, QDialog", qss)
            self.assertIn("QPushButton#PrimaryButton", qss)
            self.assertNotIn("AppTitle", qss)
            self.assertNotIn("SuccessButton", qss)

    def test_global_push_button_rule_has_no_focus_outline(self) -> None:
        """다크, 라이트 모두 공통 QPushButton 규칙이 포커스 사각형을 그리지 않도록 outline을 끄는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            block = re.search(r"(?m)^QPushButton \{(.*?)\}", qss, re.S)
            self.assertIsNotNone(block)
            assert block is not None
            self.assertIn("outline: none;", block.group(1))

    def test_checkbox_indicator_uses_two_px_radius(self) -> None:
        """체크박스 표시가 메뉴 체크 상자와 같은 2px 둥글기를 쓰는지 검증

        - 크기와 색은 그대로 두고 모서리 둥글기만 명명 상수 값으로 바뀜
        """
        self.assertEqual(CHECKBOX_INDICATOR_RADIUS_PX, 2)
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            block = self._qss_block(qss, "QCheckBox::indicator")
            self.assertIn(f"border-radius: {CHECKBOX_INDICATOR_RADIUS_PX}px;", block)
            self.assertIn("width: 16px;", block)
            self.assertIn("height: 16px;", block)
            self.assertIn(f"border: 1px solid {palette.border_focus};", block)
            self.assertIn(f"background-color: {palette.bg_input};", block)

    def test_set_state_property_updates_boolean_property(self) -> None:
        """set_state_property가 QSS 동적 속성 문자열을 true/false로 설정함을 검증"""
        edit = QLineEdit()
        set_state_property(edit, "invalid", True)
        self.assertEqual(edit.property("invalid"), "true")
        set_state_property(edit, "invalid", False)
        self.assertEqual(edit.property("invalid"), "false")

    def test_filter_chips_are_transparent_until_checked(self) -> None:
        """검토, 구간 필터 칩이 미선택 시 투명 배경과 1px 테두리, 선택 시 색 배경을 쓰는지 검증"""
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            qss = build_widgets_qss(palette)
            cases = (
                ("ReviewFilterChip", palette.badge_pending[0], palette.badge_pending[1]),
                ("VaryFilterChip", palette.badge_vary[0], palette.badge_vary[2]),
            )
            for object_name, checked_bg, checked_border in cases:
                selector = f"QFrame#FilterBar QPushButton#{object_name}"
                base = self._qss_block(qss, selector)
                self.assertIn("background-color: transparent;", base)
                self.assertIn("border: 1px solid", base)
                checked = self._qss_block(qss, f"{selector}:checked")
                self.assertIn(f"background-color: {checked_bg};", checked)
                self.assertIn(f"border: 1px solid {checked_border};", checked)
                self.assertNotIn("2px", checked)

    def test_path_autocomplete_keycap_uses_palette_tokens(self) -> None:
        """경로 자동완성 하단 키캡이 두 테마 모두 팔레트 토큰으로 스타일링되는지 검증"""
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            qss = build_widgets_qss(palette)
            block = self._qss_block(qss, "QLabel#PathAutocompleteKeycap")
            self.assertIn(f"background-color: {palette.btn_bg};", block)
            self.assertIn(f"color: {palette.text_secondary};", block)
            self.assertIn(f"border: 1px solid {palette.btn_border};", block)
            self.assertIn(f"border-right: 1px solid {palette.border_focus};", block)
            self.assertIn(f"border-bottom: 2px solid {palette.border_focus};", block)
            self.assertIn(f"border-radius: {CORNER_RADIUS_SMALL_PX}px;", block)
            self.assertIn("padding: 0px 3px;", block)
            self.assertIn("font-size: 7.5pt;", block)

    def test_path_autocomplete_footer_text_matches_the_keycap_type(self) -> None:
        """하단 개수, 행동 설명 글씨가 키캡과 같은 작은 크기로 그려지는지 검증"""
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            block = self._qss_block(_build_common_qss(palette), "QLabel#PathAutocompleteFooter")
            self.assertIn("font-size: 7.5pt;", block)

    @staticmethod
    def _qss_block(qss: str, selector: str) -> str:
        """지정 선택자의 QSS 선언 블록 본문을 반환"""
        match = re.search(re.escape(selector) + r" \{(.*?)\}", qss, re.S)
        assert match is not None
        return match.group(1)

    def test_menu_items_use_one_icon_column_without_a_check_slot(self) -> None:
        """체크 표시 자리를 따로 비우지 않고 모든 행이 같은 아이콘 칸을 쓰는지 검증

        - 체크 상태는 아이콘 칸 그림(QIcon On 상태)으로 그리므로 항목 여백 규칙이 하나뿐임
        """
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            self.assertNotIn("hasCheckable", qss)
            self.assertNotIn("hasIcons", qss)
            self.assertNotIn("check-menu", qss)
            self.assertNotIn("32px", qss)
            checked = self._qss_block(qss, "QMenu::item:checked")
            self.assertIn(f"color: {palette.accent_blue};", checked)
            self.assertIn(f"font-weight: {ROW_GROUP_SELECTED_NAME_WEIGHT};", checked)
            self.assertNotIn("background-image", checked)
            self.assertIn(
                f"padding: 6px 20px 6px {MENU_ITEM_PADDING_LEFT_PX}px;",
                self._qss_block(qss, "QMenu::item"),
            )
            self.assertIn("background-color: transparent;", self._qss_block(qss, "QMenu::item:disabled"))
            self.assertIn("background-color:", self._qss_block(qss, "QMenu::item:selected"))

    def test_progress_window_reuses_the_common_menu_rules(self) -> None:
        """진행 창 QSS가 공통 시트와 같은 메뉴 규칙을 한 곳에서 가져오는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            menu_qss = build_menu_qss(palette)
            self.assertIn("QMenu::item:selected", menu_qss)
            self.assertIn(menu_qss, build_stylesheet(palette))
            self.assertIn(menu_qss, build_progress_window_qss(palette))

    def test_menu_indicator_is_collapsed_so_icons_keep_the_check_column(self) -> None:
        """체크 표시를 아이콘 칸 그림으로 그리므로 indicator 폭이 0으로 접혀 중복이 없는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            indicator = self._qss_block(qss, "QMenu::indicator")
            self.assertIn("width: 0px;", indicator)
            self.assertIn("height: 0px;", indicator)
            self.assertIn("left: 8px;", self._qss_block(qss, "QMenu::icon"))

    def test_button_dropdowns_use_the_hover_background_for_both_states(self) -> None:
        """버튼 드롭다운 항목이 고른 행과 마우스 행 모두 `bg_hover` 배경과 보통 글자를 쓰는지 검증

        - 체크 자리 여백 규칙은 없어야 하며, 앱 공통 체크 강조색과 굵은 글자는 드롭다운에 적용되지 않음
        """
        selector = f'QMenu[{MENU_DROPDOWN_PROPERTY}="{MENU_DROPDOWN_VALUE}"]'
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            checked = self._qss_block(qss, f"{selector}::item:checked")
            self.assertIn(f"background-color: {palette.bg_hover};", checked)
            self.assertIn(f"color: {palette.text_primary};", checked)
            self.assertIn("font-weight: 400;", checked)
            self.assertNotIn(palette.accent_blue, checked)
            selected = self._qss_block(qss, f"{selector}::item:selected")
            self.assertIn(f"background-color: {palette.bg_hover};", selected)
            self.assertNotIn(palette.bg_selected, selected)
            self.assertNotIn("menuCheckSide", qss)
            self.assertIn(f"padding-right: {MENU_DROPDOWN_ITEM_PADDING_RIGHT_PX}px;", self._qss_block(qss, f"{selector}::item"))

    def test_no_object_name_selector_is_shared_between_qss_fragments(self) -> None:
        """동일한 objectName 선택자가 둘 이상의 QSS 조각 모듈에 중복 배치되지 않음을 검증"""
        fragments = {
            "common": _build_common_qss(DARK_PALETTE),
            "widgets": build_widgets_qss(DARK_PALETTE),
            "table": build_table_qss(DARK_PALETTE),
            "preview": build_preview_qss(DARK_PALETTE),
            "dialogs": build_dialogs_qss(DARK_PALETTE),
        }
        seen_in: dict[str, set[str]] = {}
        for name, qss in fragments.items():
            # 16진수 색상(#rrggbb)을 피하기 위해 선택자 구문(타입#이름)만 추출
            for obj_name in re.findall(r"[A-Za-z0-9_]+#([A-Za-z0-9_]+)", qss):
                seen_in.setdefault(obj_name, set()).add(name)
        duplicated = {k: sorted(v) for k, v in seen_in.items() if len(v) > 1}
        self.assertEqual(duplicated, {})


if __name__ == "__main__":
    unittest.main()

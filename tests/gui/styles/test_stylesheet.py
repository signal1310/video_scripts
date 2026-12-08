"""전체 QSS 조립, 동적 상태 속성 설정 및 조각 간 objectName 중복 금지를 검증하는 테스트"""

import re
import unittest
from unittest import mock

from PyQt6.QtGui import QAction, QColor
from PyQt6.QtWidgets import QApplication, QLineEdit, QMenu

from src.gui.styles.icons import MENU_CHECK_MARK_PX, get_icon
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.qss_dialogs import build_dialogs_qss
from src.gui.styles.qss_preview import build_preview_qss
from src.gui.styles.qss_table import build_table_qss
from src.gui.styles.qss_widgets import build_widgets_qss
from src.gui.styles.stylesheet import (
    MENU_CHECK_LEFT_PAD_ICON_PX,
    MENU_HAS_CHECKABLE_PROPERTY,
    MENU_HAS_ICONS_PROPERTY,
    _build_common_qss,
    apply_menu_check_slot,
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
            self.assertIn("border-radius: 3px;", block)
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

    def test_menu_check_mark_uses_themed_image_rule(self) -> None:
        """빌드한 스타일시트의 메뉴 체크 표시가 다크, 라이트 모두 테마 SVG 배경 이미지를 참조하는지 검증

        - 체크할 항목이 없는 메뉴는 자리를 비우지 않으므로 체크 그림 규칙은 체크 가능 메뉴 선택자에만 있음
        """
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            base = self._qss_block(qss, "QMenu::item:checked")
            self.assertIn("background-position: left center;", base)
            self.assertIn("background-repeat: no-repeat;", base)
            self.assertNotIn("background-image", base)
            checked_selector = 'QMenu[hasCheckable="true"]::item:checked'
            checked = self._qss_block(qss, checked_selector)
            self.assertIn("background-image: url(", checked)
            self.assertIn(f"-{MENU_CHECK_MARK_PX}px-{palette.name}.svg", checked)
            # - 선택 배경과 비활성 상태에서도 체크 표시가 유지되어야 함
            for selector in (
                'QMenu[hasCheckable="true"]::item:checked:selected',
                'QMenu[hasCheckable="true"]::item:checked:disabled',
            ):
                self.assertIn("background-image: url(", self._qss_block(qss, selector))
            self.assertIn(
                "check-menu-muted",
                self._qss_block(qss, 'QMenu[hasCheckable="true"]::item:checked:disabled'),
            )
            self.assertIn(
                f"-{MENU_CHECK_MARK_PX}px-{palette.name}.svg",
                self._qss_block(qss, 'QMenu[hasCheckable="true"]::item:checked:disabled'),
            )

    def test_menu_indicator_is_collapsed_so_icons_keep_the_check_column(self) -> None:
        """아이콘이 있는 행에서 Qt가 indicator를 그리지 않으므로 indicator 폭이 0으로 접혀 중복이 없는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            indicator = self._qss_block(qss, "QMenu::indicator")
            self.assertIn("width: 0px;", indicator)
            self.assertIn("height: 0px;", indicator)
            # - 아이콘 칸은 원래 자리를 쓰고, 체크 표시 자리는 체크 가능 메뉴의 항목 여백으로만 비움
            self.assertIn("left: 8px;", self._qss_block(qss, "QMenu::icon"))
            self.assertIn("padding: 6px 20px 6px 10px;", self._qss_block(qss, "QMenu::item"))
            self.assertIn(
                "padding: 6px 20px 6px 32px;",
                self._qss_block(qss, 'QMenu[hasCheckable="true"]::item'),
            )

    def test_menu_check_slot_rules_apply_only_to_checkable_menus(self) -> None:
        """체크 표시 자리 여백과 아이콘 행 그림 규칙이 속성 선택자 아래에만 있는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            slot_item = self._qss_block(
                qss, f'QMenu[{MENU_HAS_CHECKABLE_PROPERTY}="true"]::item'
            )
            self.assertIn("padding: 6px 20px 6px 32px;", slot_item)
            for state in (":checked", ":checked:selected"):
                selector = (
                    f'QMenu[{MENU_HAS_CHECKABLE_PROPERTY}="true"]'
                    f'[{MENU_HAS_ICONS_PROPERTY}="true"]::item{state}'
                )
                self.assertIn(
                    f"check-menu-icon-l{MENU_CHECK_LEFT_PAD_ICON_PX}px-",
                    self._qss_block(qss, selector),
                )

    def test_apply_menu_check_slot_sets_properties_from_menu_actions(self) -> None:
        """메뉴 내용에 따라 체크 자리 속성이 정해지고 두 번째 호출은 다시 적용하지 않는지 검증"""
        cases = (
            ("plain", False, False),
            ("checkable", True, False),
            ("icon", False, True),
            ("both", True, True),
        )
        for name, checkable, with_icon in cases:
            with self.subTest(case=name):
                menu = QMenu()
                self.addCleanup(menu.close)
                action = QAction("항목", menu)
                action.setCheckable(checkable)
                if with_icon:
                    action.setIcon(get_icon("encode-clapper", palette=DARK_PALETTE, size=14))
                menu.addAction(action)

                apply_menu_check_slot(menu)
                self.assertEqual(
                    menu.property(MENU_HAS_CHECKABLE_PROPERTY),
                    "true" if checkable else "false",
                )
                self.assertEqual(
                    menu.property(MENU_HAS_ICONS_PROPERTY),
                    "true" if with_icon else "false",
                )

                # - 두 번째 호출은 이미 맞는 속성을 다시 심지 않음
                with mock.patch(
                    "src.gui.styles.stylesheet.set_state_property"
                ) as set_property:
                    apply_menu_check_slot(menu)
                set_property.assert_not_called()

    def test_menu_check_mark_renders_on_icon_row_and_plain_row(self) -> None:
        """실제 메뉴를 그려 아이콘 있는 체크 항목과 없는 체크 항목 모두 체크 표시 픽셀이 있는지 검증

        - 오프스크린 캡처라 글자는 판단하지 않고, 체크 표시 색 픽셀 수만 셈
        - 아이콘이 있는 행은 Qt가 체크 표시 자리에 아이콘을 그려 indicator를 그리지 않으므로 이 검사가 회귀를 잡음
        """
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=palette.name):
                menu = QMenu()
                self.addCleanup(menu.close)
                menu.setStyleSheet(build_stylesheet(palette))
                with_icon = QAction("인코딩 지정", menu)
                with_icon.setCheckable(True)
                with_icon.setChecked(True)
                with_icon.setIcon(get_icon("encode-clapper", palette=palette, size=14))
                menu.addAction(with_icon)
                plain = QAction("인코딩 제외", menu)
                plain.setCheckable(True)
                plain.setChecked(True)
                menu.addAction(plain)
                menu.adjustSize()
                menu.show()
                _APP.processEvents()

                image = menu.grab().toImage()
                accent = QColor(palette.accent_blue)
                row_height = image.height() // 2
                for index, name in ((0, "아이콘 행"), (1, "무아이콘 행")):
                    top = index * row_height
                    marks = 0
                    for x in range(min(60, image.width())):
                        for y in range(top, min(top + row_height, image.height())):
                            pixel = image.pixelColor(x, y)
                            if (
                                abs(pixel.red() - accent.red()) < 40
                                and abs(pixel.green() - accent.green()) < 40
                                and abs(pixel.blue() - accent.blue()) < 40
                            ):
                                marks += 1
                    self.assertGreater(marks, 10, f"{palette.name}: {name} 체크 표시 픽셀 누락")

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

"""전체 QSS 조립, 동적 상태 속성 설정 및 조각 간 objectName 중복 금지를 검증하는 테스트"""

import re
import unittest

from PyQt6.QtGui import QAction, QColor
from PyQt6.QtWidgets import QApplication, QLineEdit, QMenu

from src.gui.styles.icons import MENU_CHECK_MARK_PX, get_icon
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.qss_dialogs import build_dialogs_qss
from src.gui.styles.qss_preview import build_preview_qss
from src.gui.styles.qss_table import build_table_qss
from src.gui.styles.qss_widgets import build_widgets_qss
from src.gui.styles.stylesheet import _build_common_qss, build_stylesheet, set_state_property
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
        """빌드한 스타일시트의 메뉴 체크 표시가 다크, 라이트 모두 테마 SVG 배경 이미지를 참조하는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            checked = self._qss_block(qss, "QMenu::item:checked")
            self.assertIn("background-image: url(", checked)
            self.assertIn(f"check-menu-{MENU_CHECK_MARK_PX}px-{palette.name}.svg", checked)
            self.assertIn("background-position: left center;", checked)
            self.assertIn("background-repeat: no-repeat;", checked)
            # - 선택 배경과 비활성 상태에서도 체크 표시가 유지되어야 함
            for selector in ("QMenu::item:checked:selected", "QMenu::item:checked:disabled"):
                self.assertIn("background-image: url(", self._qss_block(qss, selector))
            self.assertIn(
                f"check-menu-muted-{MENU_CHECK_MARK_PX}px-{palette.name}.svg",
                self._qss_block(qss, "QMenu::item:checked:disabled"),
            )

    def test_menu_indicator_is_collapsed_so_icons_keep_the_check_column(self) -> None:
        """아이콘이 있는 행에서 Qt가 indicator를 그리지 않으므로 indicator 폭이 0으로 접혀 중복이 없는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            indicator = self._qss_block(qss, "QMenu::indicator")
            self.assertIn("width: 0px;", indicator)
            self.assertIn("height: 0px;", indicator)
            # - 아이콘 자리(26px)와 체크 표시 자리(padding-left 42px)가 겹치지 않아야 함
            self.assertIn("left: 26px;", self._qss_block(qss, "QMenu::icon"))
            self.assertIn("padding: 6px 20px 6px 42px;", self._qss_block(qss, "QMenu::item"))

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

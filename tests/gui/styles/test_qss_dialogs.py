"""설정, 도움말, 공용 대화상자 영역 QSS 조각 생성 검증 테스트"""

import unittest

from src.gui.constants import CORNER_RADIUS_LARGE_PX
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.qss_dialogs import (
    DISCARD_FIELD_LABEL_OBJECT,
    DISCARD_FIELD_VALUE_OBJECT,
    DISCARD_STAGE_CHIP_OBJECT,
    build_dialogs_qss,
    build_discard_panel_qss,
)


class TestQssDialogs(unittest.TestCase):
    """양쪽 팔레트에서 대화상자 전용 QSS와 대표 선택자가 생성되는지 검증"""

    def test_discard_panel_qss_uses_palette_tokens_only(self) -> None:
        """결과 폐기 펼침 패널 QSS가 양쪽 팔레트 토큰만 쓰고 현재 단계 강조 선택자를 두는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_discard_panel_qss(palette)
            self.assertIn("QFrame#EncodeDiscardPanel", qss)
            self.assertIn(f"QLabel#{DISCARD_STAGE_CHIP_OBJECT}", qss)
            self.assertIn(f'QLabel#{DISCARD_STAGE_CHIP_OBJECT}[current="true"]', qss)
            self.assertIn(f"QLabel#{DISCARD_FIELD_LABEL_OBJECT}", qss)
            self.assertIn(f"QLabel#{DISCARD_FIELD_VALUE_OBJECT}", qss)
            self.assertIn(palette.bg_elevated, qss)
            self.assertIn(palette.fg_accent, qss)
            self.assertIn(palette.action_primary_border, qss)

    def test_build_dialogs_qss_for_both_palettes(self) -> None:
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_dialogs_qss(palette)
            for selector in (
                "QDialog#SettingsDialog",
                "QTabWidget#SettingsTabs",
                "QFrame#ExceptionRulesPopoverCard",
                "QFrame#ExceptionComposerBar",
                "QFrame#ExceptionComposerBox",
                "QLineEdit#ExceptionComposerInput",
                "QPushButton#ExceptionAddButton",
                "QPushButton#ExceptionMasterChip",
                "QCheckBox#ExceptionRuleSwitch",
                "QPushButton#ExceptionDeleteButton",
                "QTextBrowser#HelpViewer",
                "QFrame#SettingsCard",
                "QFrame#TwistieHeader",
                "QLabel#EncodeBriefCaption",
                "QLabel#EncodeBriefValue",
                "QLabel#EncodeBriefLine",
            ):
                self.assertIn(selector, qss)

    def test_popover_qss_uses_palette_accent_tokens(self) -> None:
        """팝오버 QSS가 IndianRed 팔레트 토큰만 쓰고 하드코딩 색을 두지 않는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_dialogs_qss(palette)
            self.assertIn(palette.exception_accent, qss)
            self.assertIn(palette.exception_border, qss)
            self.assertIn(palette.exception_expr_fg, qss)
        dark_qss = build_dialogs_qss(DARK_PALETTE)
        light_qss = build_dialogs_qss(LIGHT_PALETTE)
        self.assertIn(DARK_PALETTE.exception_soft, dark_qss)
        self.assertNotIn(LIGHT_PALETTE.exception_soft, dark_qss)
        self.assertIn(LIGHT_PALETTE.exception_soft, light_qss)
        self.assertNotIn(DARK_PALETTE.exception_soft, light_qss)

    def test_popover_keeps_red_fill_for_controls_only(self) -> None:
        """팝오버의 넓은 영역(입력부 배경)은 빨강 강조를 쓰지 않고 컨트롤과 상태 표시에만 쓰는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_dialogs_qss(palette)
            composer = qss.split("QFrame#ExceptionComposerBar {", 1)[1].split("}", 1)[0]
            self.assertIn(f"background-color: {palette.bg_table_alt};", composer)
            self.assertNotIn(palette.exception_soft, composer)
            card = qss.split("QFrame#ExceptionRulesPopoverCard {", 1)[1].split("}", 1)[0]
            self.assertNotIn(palette.exception_soft, card)
            # - 입력부 띠는 카드 위쪽에 붙어 있으므로 위 모서리가 카드와 같아야 함
            radius = card.split("border-radius: ", 1)[1].split(";", 1)[0]
            self.assertIn(f"border-top-left-radius: {radius};", composer)
            self.assertIn(f"border-top-right-radius: {radius};", composer)

    def test_composer_box_wraps_borderless_input_with_palette_tokens(self) -> None:
        """입력 상자 테두리, 안쪽 입력 칸, 비활성 추가 버튼 색이 팔레트 토큰을 쓰는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_dialogs_qss(palette)
            box = qss.split("QFrame#ExceptionComposerBox {", 1)[1].split("}", 1)[0]
            self.assertIn(f"background-color: {palette.bg_input};", box)
            self.assertIn(f"border: 1px solid {palette.border_subtle};", box)
            self.assertIn(f"border-radius: {CORNER_RADIUS_LARGE_PX}px;", box)
            focused = qss.split('QFrame#ExceptionComposerBox[focused="true"] {', 1)[1]
            self.assertIn(f"border-color: {palette.exception_accent};", focused.split("}", 1)[0])
            invalid = qss.split('QFrame#ExceptionComposerBox[invalid="true"] {', 1)[1]
            self.assertIn(f"border-color: {palette.fg_ratio_over};", invalid.split("}", 1)[0])
            input_qss = qss.split("QLineEdit#ExceptionComposerInput {", 1)[1].split("}", 1)[0]
            self.assertIn("background-color: transparent;", input_qss)
            self.assertIn("border: none;", input_qss)
            disabled = qss.split("QPushButton#ExceptionAddButton:disabled {", 1)[1].split(
                "}", 1
            )[0]
            self.assertIn(f"background-color: {palette.btn_bg};", disabled)
            self.assertIn(f"border-color: {palette.btn_border};", disabled)

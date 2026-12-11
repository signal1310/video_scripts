"""설정(gui/settings), 도움말(gui/help), 공용 대화상자(gui/dialogs) 전용 QSS 규칙 생성 모듈"""

from src.gui.constants import (
    CORNER_RADIUS_LARGE_PX,
    CORNER_RADIUS_MEDIUM_PX,
    CORNER_RADIUS_SMALL_PX,
    FONT_STACK_MONO,
    FONT_STACK_UI,
)
from src.gui.styles.palettes import ThemePalette

# - 결과 폐기 펼침 패널의 위젯 이름. 패널 모듈과 QSS 선택자가 같은 이름을 씀
DISCARD_STAGE_CHIP_OBJECT: str = "EncodeDiscardStageChip"
DISCARD_FIELD_LABEL_OBJECT: str = "EncodeDiscardFieldLabel"
DISCARD_FIELD_VALUE_OBJECT: str = "EncodeDiscardFieldValue"


def build_dialogs_qss(p: ThemePalette) -> str:
    """전달된 팔레트로 설정, 도움말, 작업 기록, 예외 규칙 대화상자 QSS 문자열 반환"""
    return f"""
QLabel#ErrorHintLabel {{
    font-size: 8.5pt;
    font-weight: 600;
    color: {p.fg_ratio_over};
    padding-left: 2px;
}}
QLabel#WarningHintLabel {{
    font-size: 8.5pt;
    font-weight: 600;
    color: {p.fg_maxrate_warn};
    padding-left: 2px;
}}
QFrame#EncodeWarningBox {{
    background-color: {p.bg_card};
    border: 1px solid {p.fg_maxrate_warn};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
}}
QFrame#EncodeBriefCard {{
    background-color: {p.bg_card};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QLabel#EncodeBriefCaption {{
    color: {p.text_muted};
}}
QLabel#EncodeBriefValue {{
    color: {p.text_primary};
    font-weight: 600;
}}
QLabel#EncodeBriefLine {{
    color: {p.text_muted};
}}
QLabel#EncodeBriefSummary {{
    color: {p.text_secondary};
}}
QFrame#EncodeBriefChip {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
}}
QLabel#EncodeBriefChipCount {{
    color: {p.text_secondary};
}}
QLabel#EncodeBriefChipWarn {{
    color: {p.fg_maxrate_warn};
}}
QLabel#EncodeSummarySubtitle {{
    color: {p.text_muted};
}}
QLabel#EncodeSummaryBadge {{
    background-color: {p.bg_selected};
    color: {p.fg_accent};
    border: 1px solid {p.action_primary_border};
    /* - 높이 18px 알약 배지라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 9px;
    padding: 1px 8px;
    font-weight: 600;
}}
QLabel#EncodeSummaryLive {{
    color: {p.text_secondary};
}}
QFrame#EncodeAttentionBanner {{
    background-color: {p.bg_card};
    border: 1px solid {p.fg_maxrate_warn};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
}}
QTreeWidget#EncodeImpactTree::item:selected,
QTreeWidget#EncodeImpactTree::item:selected:!active {{
    background-color: {p.bg_selected};
    color: {p.text_primary};
}}
QFrame#ExceptionRulesPopoverCard {{
    background-color: {p.bg_card};
    border: 1px solid {p.exception_border};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
}}
QFrame#ExceptionComposerBar {{
    background-color: {p.bg_table_alt};
    border: none;
    border-bottom: 1px solid {p.border_subtle};
    border-top-left-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    border-top-right-radius: {CORNER_RADIUS_MEDIUM_PX}px;
}}
QFrame#ExceptionComposerBox {{
    background-color: {p.bg_input};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QFrame#ExceptionComposerBox[focused="true"] {{
    border-color: {p.exception_accent};
}}
QFrame#ExceptionComposerBox[invalid="true"] {{
    border-color: {p.fg_ratio_over};
}}
QLineEdit#ExceptionComposerInput {{
    background-color: transparent;
    color: {p.text_primary};
    border: none;
    padding: 4px 0px;
    min-height: 22px;
    selection-background-color: {p.input_selection_bg};
    selection-color: {p.text_primary};
}}
QPushButton#ExceptionAddButton {{
    background-color: {p.exception_accent};
    border: 1px solid {p.exception_accent};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 0px;
    min-height: 26px;
}}
QPushButton#ExceptionAddButton:hover {{
    background-color: {p.exception_accent_hover};
    border-color: {p.exception_accent_hover};
}}
QPushButton#ExceptionAddButton:disabled {{
    background-color: {p.btn_bg};
    border-color: {p.btn_border};
}}
QLabel#ExceptionMatchPill {{
    background-color: {p.exception_soft};
    color: {p.exception_fg};
    border: 1px solid {p.exception_border};
    /* - 높이 18px 알약이라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 9px;
    padding: 1px 8px;
    font-size: 8pt;
    font-weight: 700;
}}
QLabel#ExceptionPillLabel {{
    color: {p.text_muted};
    font-size: 8.5pt;
}}
QLabel#ExceptionErrorLabel {{
    color: {p.fg_ratio_over};
    font-size: 8.5pt;
    font-weight: 600;
    padding-left: 2px;
}}
QFrame#ExceptionListStrip {{
    background-color: transparent;
    border: none;
    border-bottom: 1px solid {p.border_subtle};
}}
QPushButton#ExceptionMasterChip {{
    background-color: transparent;
    color: {p.text_secondary};
    border: 1px solid {p.border_subtle};
    /* - 높이 22px 알약 칩이라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 10px;
    padding: 1px 10px;
    font-size: 8.5pt;
    font-weight: 600;
    min-height: 20px;
}}
QPushButton#ExceptionMasterChip:hover {{
    background-color: {p.bg_hover};
    color: {p.text_primary};
}}
QPushButton#ExceptionMasterChip[allOn="true"] {{
    background-color: {p.exception_soft};
    border-color: {p.exception_border};
    color: {p.exception_fg};
}}
QPushButton#ExceptionMasterChip:disabled {{
    color: {p.text_muted};
    border-color: {p.border_subtle};
}}
QLabel#ExceptionUnionPill {{
    background-color: {p.bg_elevated};
    color: {p.text_secondary};
    /* - 높이 18px 알약이라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 9px;
    padding: 1px 9px;
    font-size: 8.5pt;
    font-weight: 600;
}}
QLabel#ExceptionUnionPill[hasHits="true"] {{
    background-color: {p.exception_soft};
    color: {p.exception_fg};
    border: 1px solid {p.exception_border};
}}
QFrame#ExceptionStripDivider {{
    background-color: {p.border_subtle};
    border: none;
}}
QPushButton#ExceptionMiniButton {{
    background-color: transparent;
    border: none;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 0px;
    min-height: 22px;
}}
QPushButton#ExceptionMiniButton:hover {{
    background-color: {p.bg_hover};
}}
QPushButton#ExceptionMiniButton:disabled {{
    background-color: transparent;
}}
QFrame#ExceptionRuleRow {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
}}
QFrame#ExceptionRuleRow:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border_subtle};
}}
QCheckBox#ExceptionRuleSwitch {{
    spacing: 0px;
    background: transparent;
}}
QLabel#ExceptionModePill {{
    background-color: {p.bg_elevated};
    color: {p.text_muted};
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 1px 5px;
    font-size: 7.5pt;
    font-weight: 700;
}}
QLabel#ExceptionModePill[mode="expr"] {{
    background-color: {p.exception_soft};
    color: {p.exception_expr_fg};
    border: 1px solid {p.exception_border};
}}
QLabel#ExceptionRuleText {{
    color: {p.text_primary};
    font-size: 9.5pt;
    padding: 2px 5px;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
}}
QLabel#ExceptionRuleText:hover {{
    background-color: {p.bg_elevated};
}}
QLabel#ExceptionRuleText[mode="expr"] {{
    font-family: {FONT_STACK_MONO};
    font-size: 9pt;
    color: {p.exception_expr_fg};
}}
QFrame#ExceptionRuleRow[rowDisabled="true"] QLabel#ExceptionRuleText,
QFrame#ExceptionRuleRow[rowDisabled="true"] QLabel#ExceptionModePill {{
    color: {p.text_muted};
}}
QLineEdit#ExceptionInlineEdit {{
    background-color: {p.bg_input};
    color: {p.text_primary};
    border: 1px solid {p.exception_accent};
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 2px 6px;
    font-size: 9.5pt;
}}
QLabel#ExceptionMatchBadge {{
    background-color: {p.bg_elevated};
    color: {p.text_secondary};
    /* - 높이 18px 알약 배지라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 9px;
    padding: 1px 8px;
    font-size: 8pt;
    font-weight: 600;
}}
QLabel#ExceptionMatchBadge[hasHits="true"] {{
    background-color: {p.exception_soft};
    color: {p.exception_fg};
}}
QPushButton#ExceptionDeleteButton {{
    background-color: transparent;
    border: none;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 0px;
    min-height: 20px;
}}
QPushButton#ExceptionDeleteButton:hover {{
    background-color: {p.bg_elevated};
}}
QLabel#ExceptionEmptyLabel {{
    color: {p.text_muted};
    font-size: 8.5pt;
}}
QFrame#ExceptionHelperTabBar {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
}}
QPushButton#ExceptionHelperTab {{
    background-color: transparent;
    color: {p.text_muted};
    border: none;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 2px 9px;
    font-size: 8.5pt;
    font-weight: 600;
    min-height: 18px;
}}
QPushButton#ExceptionHelperTab:hover {{
    color: {p.text_primary};
}}
QPushButton#ExceptionHelperTab:checked {{
    background-color: {p.bg_card};
    color: {p.exception_fg};
    border: 1px solid {p.exception_border};
}}
QLabel#ExceptionHelperHint {{
    color: {p.text_muted};
    font-size: 8pt;
}}
QPushButton#ExceptionHelperChip {{
    background-color: {p.bg_card};
    color: {p.text_secondary};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 2px 8px;
    font-size: 8.5pt;
    min-height: 18px;
}}
QPushButton#ExceptionHelperChip:hover {{
    background-color: {p.exception_soft};
    border-color: {p.exception_border};
    color: {p.exception_fg};
}}
QPushButton#ExceptionHelperChip[mono="true"] {{
    font-family: {FONT_STACK_MONO};
    font-size: 8pt;
}}
QFrame#ExceptionCompletionCard {{
    background-color: {p.bg_card};
    border: 1px solid {p.border_focus};
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QFrame#ExceptionCompletionRow {{
    border: 1px solid transparent;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
}}
QFrame#ExceptionCompletionRow:hover {{
    background-color: {p.bg_hover};
}}
QFrame#ExceptionCompletionRow[selected="true"] {{
    background-color: {p.exception_soft};
    border-color: {p.exception_border};
}}
QLabel#ExceptionCompletionBadge {{
    background-color: {p.bg_elevated};
    color: {p.text_muted};
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 1px 5px;
    font-size: 7.5pt;
    font-weight: 700;
}}
QLabel#ExceptionCompletionBadge[kind="method"] {{
    background-color: {p.exception_soft};
    color: {p.exception_expr_fg};
}}
QLabel#ExceptionCompletionLabel {{
    color: {p.text_primary};
    font-family: {FONT_STACK_MONO};
    font-size: 8.5pt;
    font-weight: 600;
}}
QLabel#ExceptionCompletionHint {{
    color: {p.text_muted};
    font-size: 8pt;
}}
QFrame#ExceptionCompletionFooter {{
    background-color: transparent;
    border: none;
    border-top: 1px solid {p.border_subtle};
}}
QLabel#ExceptionCompletionFooterText {{
    color: {p.text_muted};
    font-size: 8pt;
}}
QLabel#ExceptionCompletionKeycap {{
    background-color: {p.bg_elevated};
    color: {p.text_secondary};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 0px 4px;
    font-size: 7.5pt;
}}
QPlainTextEdit#LogViewer, QTextBrowser#HelpViewer {{
    background-color: {p.bg_input};
    color: {p.text_primary};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 8px;
}}
QPlainTextEdit#LogViewer {{
    font-family: {FONT_STACK_MONO};
    font-size: 9pt;
}}
QTextBrowser#HelpViewer {{
    font-family: {FONT_STACK_UI};
    font-size: 11pt;
    padding: 14px 16px;
}}
QDialog#SettingsDialog {{
    background-color: {p.bg_card};
}}
QTabWidget#SettingsTabs {{
    background-color: {p.bg_card};
}}
QTabWidget#SettingsTabs::pane {{
    border: none;
    background-color: {p.bg_card};
}}
QTabWidget#SettingsTabs::tab-bar {{
    left: 0px;
    background-color: {p.bg_card};
}}
QTabWidget#SettingsTabs QTabBar {{
    background-color: {p.bg_card};
    qproperty-drawBase: 0;
}}
QTabWidget#SettingsTabs QTabBar::tab {{
    background-color: {p.bg_card};
    color: {p.text_secondary};
    border: none;
    border-bottom: 2px solid transparent;
    padding: 6px 12px;
    font-size: 9.5pt;
    font-weight: 600;
}}
QTabWidget#SettingsTabs QTabBar::tab:hover {{
    color: {p.text_primary};
}}
QTabWidget#SettingsTabs QTabBar::tab:selected {{
    color: {p.accent_blue};
    border-bottom: 2px solid {p.accent_blue};
}}
QPushButton#InlineResetButton {{
    background-color: {p.bg_elevated};
    color: {p.text_secondary};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 2px 8px;
    font-size: 8.5pt;
    font-weight: 500;
    min-height: 22px;
}}
QPushButton#InlineResetButton:hover {{
    background-color: {p.bg_hover};
    color: {p.text_primary};
    border-color: {p.border_focus};
}}
QPushButton#InlineResetButton:disabled {{
    background-color: transparent;
    color: {p.text_muted};
    border-color: {p.border_subtle};
}}
QPushButton#ShortcutCaptureButton {{
    background-color: transparent;
    color: {p.accent_blue};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 2px 10px;
    font-size: 9pt;
    font-weight: 500;
    min-width: 112px;
    min-height: 22px;
}}
QPushButton#ShortcutCaptureButton:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border_focus};
}}
QPushButton#ShortcutCaptureButton:focus, QPushButton#ShortcutCaptureButton[capturing="true"] {{
    border-color: {p.accent_blue};
}}
QLabel#GroupHeaderSubtitle {{
    font-size: 8.5pt;
    color: {p.text_secondary};
}}
QFrame#SettingsCardBox {{
    background-color: {p.bg_card};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QFrame#SettingsCard {{
    background-color: transparent;
    border: none;
    border-bottom: 1px solid {p.border_subtle};
    padding: 1px 2px;
}}
QFrame#SettingsCard:hover {{
    background-color: {p.bg_hover};
}}
QFrame#SettingsCard[is_first_row="true"] {{
    border-top-left-radius: {CORNER_RADIUS_LARGE_PX}px;
    border-top-right-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QFrame#SettingsCard[is_last_row="true"] {{
    border-bottom: none;
    border-bottom-left-radius: {CORNER_RADIUS_LARGE_PX}px;
    border-bottom-right-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QFrame#SettingsCard[is_first_row="true"][is_last_row="true"] {{
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QFrame#TwistieHeader {{
    background-color: transparent;
    border: none;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 3px 6px;
}}
QFrame#TwistieHeader:hover {{
    background-color: {p.bg_hover};
}}
QFrame#TwistieHeader:focus {{
    border: 1px solid {p.accent_blue};
}}
QLabel#TwistieTitle {{
    font-size: 10pt;
    font-weight: 700;
    color: {p.text_primary};
}}
QLabel#TwistieSubtitle {{
    font-size: 8.5pt;
    color: {p.text_secondary};
}}
QLabel#TwistieSummary {{
    font-size: 8.5pt;
    color: {p.text_secondary};
}}
QLabel#SettingTitle {{
    font-size: 9.5pt;
    font-weight: 500;
    color: {p.text_primary};
}}
QLabel#SettingDesc {{
    font-size: 8.5pt;
    color: {p.text_secondary};
}}
QLabel#TunerHintLabel {{
    font-size: 8.5pt;
    color: {p.text_secondary};
    padding-left: 2px;
}}
QFrame#BitrateExplainerBox {{
    background-color: {p.card_highlight_bg};
    border: 1px solid {p.card_highlight_border};
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
    margin-top: 4px;
    margin-bottom: 4px;
}}
QLabel#BitrateExplainerHeader {{
    font-size: 8.5pt;
    font-weight: 600;
    color: {p.card_highlight_val};
}}
QLabel#BitrateExplainerText {{
    font-size: 8.5pt;
    color: {p.text_secondary};
}}
QLabel#BitrateExplainerListHeading {{
    font-size: 8pt;
    color: {p.text_muted};
}}
QLabel#BitrateExplainerEncoderList {{
    font-size: 8pt;
    color: {p.text_secondary};
}}
QFrame#IntentGuideBox {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
    margin-top: 4px;
    margin-bottom: 6px;
}}
QLabel#IntentGuideTitle {{
    font-size: 8.5pt;
    color: {p.text_secondary};
}}
QLabel#IntentGoalLabel {{
    font-size: 9pt;
    font-weight: 700;
    color: {p.text_primary};
}}
QLabel#IntentHowLabel {{
    font-size: 8.5pt;
    color: {p.text_secondary};
}}
QPushButton#IntentActionButton {{
    background-color: {p.btn_bg};
    color: {p.text_primary};
    border: 1px solid {p.btn_border};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 2px 10px;
    font-size: 8.5pt;
    font-weight: 600;
    min-height: 20px;
}}
QPushButton#IntentActionButton:hover {{
    background-color: {p.btn_hover};
}}
QLabel#HintExampleLabel {{
    font-size: 8.5pt;
    font-weight: 600;
    color: {p.accent_blue};
    padding-left: 2px;
}}
QFrame#SettingsHintBar {{
    background-color: transparent;
    border: none;
}}
QPushButton#ResetButton {{
    background-color: transparent;
    border: none;
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 0px;
}}
QPushButton#ResetButton:hover {{
    background-color: {p.bg_hover};
}}
QWidget#SettingsSidebar {{
    background-color: {p.bg_card};
    border: none;
    border-right: 1px solid {p.border_subtle};
    border-radius: 0px;
}}
QFrame#SettingsHeaderDivider {{
    background-color: {p.border_subtle};
    border: none;
}}
QToolButton#SettingsNavButton, QToolButton#SettingsNavResults {{
    background-color: transparent;
    color: {p.text_secondary};
    border: 1px solid transparent;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 6px 8px;
    font-size: 9.5pt;
    font-weight: 600;
    text-align: left;
}}
QToolButton#SettingsNavButton:hover, QToolButton#SettingsNavResults:hover {{
    background-color: {p.bg_hover};
    color: {p.text_primary};
}}
QToolButton#SettingsNavButton:checked, QToolButton#SettingsNavResults:checked {{
    background-color: {p.bg_selected};
    color: {p.fg_accent};
    border: 1px solid {p.action_primary_border};
}}
QToolButton#SettingsNavToggle {{
    background-color: transparent;
    border: none;
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 4px;
}}
QToolButton#SettingsNavToggle:hover {{
    background-color: {p.bg_hover};
}}
QLabel#SettingsNavBadge {{
    background-color: {p.bg_elevated};
    color: {p.text_secondary};
    /* - 높이 18px 알약 배지라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 9px;
    font-size: 8pt;
    font-weight: 700;
    padding: 0px 6px;
}}
QPushButton#DataCleanupPresetPill {{
    background-color: transparent;
    color: {p.text_secondary};
    border: 1px solid {p.btn_border};
    /* - 높이 24px 알약 버튼이라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 9pt;
    font-weight: 600;
}}
QPushButton#DataCleanupPresetPill:hover {{
    background-color: {p.bg_hover};
    color: {p.text_primary};
}}
QPushButton#DataCleanupPresetPill[presetWarning="true"] {{
    color: {p.badge_pending[1]};
    border: 1px solid {p.badge_pending[2]};
}}
QPushButton#DataCleanupPresetPill[presetWarning="true"]:hover {{
    background-color: {p.bg_hover};
    color: {p.badge_pending[1]};
}}
QPushButton#DataCleanupPresetPill[presetActive="true"] {{
    background-color: {p.bg_selected};
    color: {p.text_primary};
    border: 1px solid {p.accent_blue};
}}
QPushButton#DataCleanupPresetPill[presetWarning="true"][presetActive="true"] {{
    background-color: {p.badge_pending[0]};
    color: {p.badge_pending[1]};
    border: 1px solid {p.badge_pending[2]};
}}
QLineEdit#SettingsSearchEdit {{
    background-color: {p.bg_input};
    color: {p.text_primary};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 3px 8px;
    min-height: 20px;
}}
QLineEdit#SettingsSearchEdit:focus {{
    border-color: {p.border_focus};
}}
QPushButton#IconToggleButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 0px;
}}
QPushButton#IconToggleButton:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border_subtle};
}}
QPushButton#IconToggleButton:checked {{
    background-color: {p.bg_selected};
    border-color: {p.action_primary_border};
}}
QPushButton#HelpIconButton {{
    background-color: transparent;
    border: none;
    /* - 한 변 20px 원형 아이콘 버튼이라 반지름을 10px로 고정(둥글기 눈금 밖) */
    border-radius: 10px;
    padding: 0px;
}}
QPushButton#HelpIconButton:hover {{
    background-color: {p.bg_hover};
}}
QPushButton#HelpLinkButton {{
    background-color: transparent;
    color: {p.accent_blue};
    border: none;
    padding: 2px 4px;
    font-size: 9pt;
    font-weight: 600;
}}
QPushButton#HelpLinkButton:hover {{
    color: {p.text_primary};
}}
QPushButton#FfmpegStatusBadge {{
    background-color: {p.bg_elevated};
    color: {p.text_secondary};
    border: 1px solid {p.border_subtle};
    /* - 높이 22px 알약 버튼이라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 11px;
    padding: 2px 10px;
    font-size: 9pt;
    font-weight: 600;
}}
QPushButton#FfmpegStatusBadge:hover {{
    background-color: {p.bg_hover};
    color: {p.text_primary};
}}
QPushButton#FfmpegStatusBadge[statusKind="ok"] {{
    color: {p.fg_saved_pos};
    border-color: {p.fg_saved_pos};
}}
QPushButton#FfmpegStatusBadge[statusKind="error"] {{
    color: {p.fg_danger};
    border-color: {p.fg_danger};
}}
QPushButton#SettingsResultButton {{
    background-color: {p.bg_card};
    color: {p.text_primary};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 6px 10px;
    text-align: left;
    font-size: 9.5pt;
}}
QPushButton#SettingsResultButton:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border_focus};
}}
"""


def build_discard_panel_qss(p: ThemePalette) -> str:
    """결과 목록의 결과 폐기 펼침 패널 QSS 문자열 반환. 단계 칩은 지금 단계만 강조"""
    return f"""
QFrame#EncodeDiscardPanel {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
}}
QLabel#{DISCARD_STAGE_CHIP_OBJECT} {{
    background-color: {p.bg_input};
    color: {p.text_muted};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 1px 8px;
}}
QLabel#{DISCARD_STAGE_CHIP_OBJECT}[current="true"] {{
    background-color: {p.bg_selected};
    color: {p.fg_accent};
    border: 1px solid {p.action_primary_border};
    font-weight: 600;
}}
QLabel#{DISCARD_FIELD_LABEL_OBJECT} {{
    color: {p.text_muted};
    background: transparent;
    border: none;
}}
QLabel#{DISCARD_FIELD_VALUE_OBJECT} {{
    color: {p.text_primary};
    background: transparent;
    border: none;
}}
"""

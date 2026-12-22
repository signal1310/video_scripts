"""GUI 범용 위젯(gui/widgets)과 메인 창(gui/) 직속 위젯 전용 QSS 규칙 생성 모듈"""

from src.gui.constants import (
    CORNER_RADIUS_LARGE_PX,
    CORNER_RADIUS_MEDIUM_PX,
    CORNER_RADIUS_SMALL_PX,
    CORNER_RADIUS_SMALLEST_PX,
    FOLDER_NAME_FONT_PT,
    FOLDER_NAME_PAD_X_PX,
)
from src.gui.styles.palettes import ThemePalette


def build_widgets_qss(p: ThemePalette) -> str:
    """전달된 팔레트로 범용 위젯 및 메인 창 직속 위젯 QSS 문자열 반환"""
    return f"""
QFrame#HeaderBar, QFrame#TopAreaTabStrip, QFrame#FilterBar, QFrame#FooterBar, QFrame#BentoCard {{
    background-color: {p.bg_card};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QFrame#BentoCardHighlight {{
    background-color: {p.card_highlight_bg};
    border: 1px solid {p.card_highlight_border};
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QFrame#DropOverlay {{
    background-color: {p.drop_overlay_bg};
    border: 2px dashed {p.accent_blue};
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QFrame#CrashNoticeBar {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.accent_orange};
    border-radius: {CORNER_RADIUS_LARGE_PX}px;
}}
QLabel#CrashNoticeText {{
    color: {p.text_primary};
    font-size: 9pt;
}}
QLabel#DropOverlayTitle {{
    font-size: 13pt;
    font-weight: 700;
    color: {p.text_primary};
    background-color: transparent;
}}
QLabel#DropOverlayDesc {{
    font-size: 9.5pt;
    color: {p.text_secondary};
    background-color: transparent;
}}
QLabel#CardValue {{
    font-size: 15pt;
    font-weight: 700;
    color: {p.text_primary};
}}
QLabel#CardValueHighlight {{
    font-size: 15pt;
    font-weight: 700;
    color: {p.card_highlight_val};
}}
QLabel#CardCalcBadge {{
    font-size: 8pt;
    font-weight: 700;
    color: {p.accent_blue};
    background-color: {p.subtitle_bg};
    border: 1px solid {p.subtitle_border};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 0px 6px;
}}
QLabel#SettingUnitChip {{
    font-size: 8pt;
    font-weight: 600;
    color: {p.subtitle_text};
    background-color: {p.subtitle_bg};
    border: 1px solid {p.subtitle_border};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 1px 7px;
}}
QLabel#SettingUnitChip[chipKind="quality"] {{
    color: {p.badge_low[1]};
    background-color: {p.badge_low[0]};
    border: 1px solid {p.badge_low[2]};
}}
QLabel#SettingUnitChip[chipKind="output"] {{
    color: {p.badge_pending[1]};
    background-color: {p.badge_pending[0]};
    border: 1px solid {p.badge_pending[2]};
}}
QLabel#SettingUnitChip[chipKind="codec"] {{
    color: {p.badge_optimal[1]};
    background-color: {p.badge_optimal[0]};
    border: 1px solid {p.badge_optimal[2]};
}}
QLineEdit[invalid="true"] {{
    border: 1px solid {p.action_danger_border};
}}
QFrame#CustomSpinBox {{
    background-color: {p.bg_input};
    border: 1px solid {p.border_subtle};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 1px 3px 1px 6px;
    min-height: 24px;
}}
QFrame#CustomSpinBox:focus-within {{
    border: 1px solid {p.border_focus};
}}
QLineEdit#CustomSpinBoxEdit {{
    background-color: transparent;
    color: {p.text_primary};
    border: none;
    padding: 0px;
    font-size: 9.5pt;
    font-weight: 500;
}}
QLabel#SpinSuffix, QLabel#SpinPrefix {{
    font-size: 8.5pt;
    color: {p.text_secondary};
    padding-left: 2px;
    padding-right: 2px;
}}
QPushButton#SpinStepUp, QPushButton#SpinStepDown {{
    background-color: transparent;
    border: none;
    border-radius: {CORNER_RADIUS_SMALLEST_PX}px;
    padding: 0px;
    margin: 0px;
    min-width: 18px;
    max-width: 18px;
    min-height: 11px;
    max-height: 13px;
}}
QPushButton#SpinStepUp:hover, QPushButton#SpinStepDown:hover {{
    background-color: {p.bg_hover};
}}
QPushButton#SpinStepUp:pressed, QPushButton#SpinStepDown:pressed {{
    background-color: {p.bg_selected};
}}
QPushButton#SplitMainButton, QPushButton#SplitArrowButton {{
    background-color: {p.action_primary_bg};
    color: {p.text_on_accent};
    border: 1px solid {p.action_primary_border};
}}
QPushButton#SplitMainButton:hover, QPushButton#SplitArrowButton:hover {{
    background-color: {p.action_primary_hover};
}}
QPushButton#SplitMainButton {{
    border-right: none;
    border-top-left-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    border-bottom-left-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
    padding: 6px 14px;
    font-weight: 600;
    min-height: 22px;
}}
QPushButton#SplitMainButton:disabled {{
    background-color: {p.bg_elevated};
    color: {p.text_muted};
    border-color: {p.border_subtle};
}}
QPushButton#SplitArrowButton {{
    border-left: 1px solid {p.split_divider};
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    border-top-right-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    border-bottom-right-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 6px 0px;
    min-height: 22px;
}}
QPushButton#SplitArrowButton:disabled {{
    background-color: {p.bg_elevated};
    color: {p.text_muted};
    border-color: {p.border_subtle};
}}
QFrame#ActionSegment {{
    background-color: {p.btn_bg};
    border: 1px solid {p.btn_border};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
}}
QPushButton#SegmentButton {{
    background-color: transparent;
    border: none;
    border-radius: 0px;
    padding: 0px;
    min-height: 0px;
}}
QPushButton#SegmentButton:hover {{
    background-color: {p.bg_hover};
}}
QPushButton#SegmentButton:pressed {{
    background-color: {p.bg_selected};
}}
QPushButton#SegmentButton:disabled {{
    background-color: transparent;
}}
QFrame#SegmentDivider {{
    background-color: {p.btn_border};
}}
QPushButton#TransparentIconButton {{
    background-color: transparent;
    border: none;
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 0px;
    min-height: 0px;
}}
QPushButton#TransparentIconButton:hover {{
    background-color: {p.bg_hover};
}}
QPushButton#TransparentIconButton:pressed {{
    background-color: {p.bg_selected};
}}
QPushButton#TransparentIconButton:disabled {{
    background-color: transparent;
}}
QPushButton#DangerButton {{
    background-color: {p.action_danger_bg};
    color: {p.text_on_accent};
    border: 1px solid {p.action_danger_border};
}}
QPushButton#DangerButton:hover {{
    background-color: {p.action_danger_hover};
}}
QPushButton#AnalyzeModeItem {{
    background-color: transparent;
    color: {p.text_primary};
    border: none;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 6px 14px 6px 10px;
    text-align: left;
}}
QPushButton#AnalyzeModeItem:hover {{
    background-color: transparent;
}}
QPushButton#AnalyzeModeItem:focus {{
    border: 1px solid {p.border_focus};
    padding: 5px 13px 5px 9px;
}}
QFrame#AnalyzeModeRow {{
    background-color: transparent;
    border: none;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
}}
QFrame#AnalyzeModeRow:hover {{
    background-color: {p.bg_selected};
}}
QFrame#AnalyzeFrameGroup {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
}}
QFrame#AnalyzeFrameGroup[selected="true"] {{
    background-color: {p.bg_selected};
    border: 1px solid {p.action_primary_border};
}}
QFrame#AnalyzeFrameGroup[selected="true"] QFrame#AnalyzeModeRow:hover {{
    background-color: transparent;
}}
QPushButton#FolderNameButton {{
    background-color: transparent;
    color: {p.text_primary};
    border: none;
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 4px {FOLDER_NAME_PAD_X_PX}px;
    font-size: {FOLDER_NAME_FONT_PT}pt;
    font-weight: 700;
    text-align: left;
}}
QPushButton#FolderNameButton:hover {{
    background-color: {p.bg_hover};
}}
QPushButton#FolderNameButton:disabled {{
    color: {p.text_muted};
}}
QPushButton#TopAreaTab {{
    background-color: transparent;
    color: {p.text_secondary};
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 0px 12px;
    font-weight: 600;
}}
QPushButton#TopAreaTab:hover {{
    background-color: {p.bg_hover};
    color: {p.text_primary};
    border-bottom-color: {p.text_muted};
}}
QPushButton#TopAreaTab:checked, QPushButton#TopAreaTab:checked:hover {{
    color: {p.accent_blue};
    border-bottom-color: {p.accent_blue};
}}
QFrame#ToolbarDivider {{
    background-color: {p.border_subtle};
    border: none;
    max-width: 1px;
    min-width: 1px;
}}
QFrame#EncodeFooterChip {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.border_subtle};
    /* - 높이 22px 알약이라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 11px;
}}
QFrame#EncodeFooterChip QProgressBar {{
    min-height: 6px;
    max-height: 6px;
}}
QFrame#EncodeFooterChip[chipState="running"] {{
    background-color: {p.bg_selected};
    border: 1px solid {p.action_primary_border};
}}
QFrame#EncodeFooterChip[chipState="paused"] {{
    background-color: {p.badge_pending[0]};
    border: 1px solid {p.badge_pending[2]};
}}
QFrame#EncodeFooterChip[chipState="finished"] {{
    background-color: {p.bg_elevated};
    border: 1px solid {p.btn_border};
}}
QLabel#EncodeFooterChipText {{
    background-color: transparent;
    color: {p.text_secondary};
    font-size: 8.5pt;
    font-weight: 600;
}}
QFrame#EncodeFooterChip[chipState="running"] QLabel#EncodeFooterChipText {{
    color: {p.text_primary};
}}
QFrame#EncodeFooterChip[chipState="paused"] QLabel#EncodeFooterChipText {{
    color: {p.badge_pending[1]};
}}
QLabel#PathAutocompleteKeycap {{
    background-color: {p.btn_bg};
    color: {p.text_secondary};
    border: 1px solid {p.btn_border};
    border-right: 1px solid {p.border_focus};
    border-bottom: 2px solid {p.border_focus};
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 0px 3px;
    font-size: 7.5pt;
    font-weight: 600;
}}
QFrame#FilterBar QPushButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    outline: none;
}}
QFrame#FilterBar QPushButton:hover {{
    background-color: {p.bg_hover};
}}
QFrame#FilterBar QPushButton:focus {{
    border: 1px solid {p.border_focus};
}}
QFrame#FilterBar QPushButton:checked {{
    background-color: {p.bg_selected};
    border: 1px solid {p.action_primary_border};
}}
QFrame#FilterBar QPushButton:pressed {{
    background-color: {p.bg_selected};
}}
QFrame#FilterBar QPushButton#ClearAllFiltersButton {{
    background-color: {p.bg_selected};
    color: {p.fg_accent};
    border: 1px solid transparent;
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 0px;
}}
QFrame#FilterBar QPushButton#ClearAllFiltersButton:hover {{
    background-color: {p.bg_hover};
}}
QFrame#FilterBar QPushButton#ReviewFilterChip {{
    background-color: transparent;
    color: {p.badge_pending[1]};
    border: 1px solid {p.badge_pending[1]};
    /* - 높이 24px 알약 칩이라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 12px;
    padding: 2px 10px;
    font-size: 8.5pt;
    font-weight: 600;
    min-height: 20px;
}}
QFrame#FilterBar QPushButton#ReviewFilterChip:hover {{
    background-color: {p.bg_hover};
}}
QFrame#FilterBar QPushButton#ReviewFilterChip:checked {{
    background-color: {p.badge_pending[0]};
    color: {p.badge_pending[1]};
    border: 1px solid {p.badge_pending[1]};
}}
QFrame#FilterBar QPushButton#VaryFilterChip {{
    background-color: transparent;
    color: {p.badge_vary[1]};
    border: 1px solid {p.badge_vary[1]};
    /* - 높이 24px 알약 칩이라 반지름이 높이의 절반(둥글기 눈금 밖) */
    border-radius: 12px;
    padding: 2px 10px;
    font-size: 8.5pt;
    font-weight: 600;
    min-height: 20px;
}}
QFrame#FilterBar QPushButton#VaryFilterChip:hover {{
    background-color: {p.bg_hover};
}}
QFrame#FilterBar QPushButton#VaryFilterChip:checked {{
    background-color: {p.badge_vary[0]};
    color: {p.badge_vary[1]};
    border: 1px solid {p.badge_vary[2]};
}}
QWidget#RowGroupMenuRow {{
    background-color: transparent;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
}}
QWidget#RowGroupMenuRow[highlighted="true"] {{
    background-color: {p.bg_hover};
}}
QWidget#RowGroupMenuRow[checked="true"] {{
    background-color: {p.bg_hover};
}}
QLabel#RowGroupMenuName {{
    background-color: transparent;
    color: {p.text_primary};
    font-size: 9pt;
}}
QWidget#RowGroupMenuRow:disabled QLabel#RowGroupMenuName {{
    color: {p.text_muted};
}}
"""

"""전후 비교 뷰의 다크 시네마 스타일 시트

- 하단 재생 바와 공용 미리 보기 규칙은 부모 창이 `build_preview_qss`로 적용하므로, 이 모듈은 상단 바, 캔버스, 오버레이, 알약만 더함
- 라이트, 다크 테마와 무관하게 미리 보기와 같은 영상 팔레트 토큰으로 칠함
- 배치와 문구는 `frame_compare_layout.py`, 상단 바는 `frame_compare_top_bar.py`가 맡음
"""

from __future__ import annotations

from src.gui.constants import CORNER_RADIUS_MEDIUM_PX, CORNER_RADIUS_SMALL_PX
from src.gui.styles.palettes import ThemePalette

_RADII = f"{CORNER_RADIUS_MEDIUM_PX}px"
# - 전후 비교 로딩 알약은 높이 26px의 절반에 맞춘 눈금 밖 값
_PILL_RADII = "10px"
# - 점수 칩은 단위 칩과 같은 보통 단계
_CHIP_RADII = f"{CORNER_RADIUS_MEDIUM_PX}px"
# - 전환 묶음 안 버튼은 목록 항목과 같은 작게 단계
_SMALL_RADII = f"{CORNER_RADIUS_SMALL_PX}px"


def build_compare_qss(palette: ThemePalette) -> str:
    """미리 보기 QSS 위에 더하는 전후 비교 전용 규칙"""
    return f"""
QWidget#CompareTopBar {{
    background: {palette.media_bg}; border-bottom: 1px solid {palette.media_track};
}}
QWidget#CompareTopBar[overlay="true"] {{
    background: {palette.media_panel_bg}; border: 1px solid {palette.media_track};
    border-radius: {_RADII};
}}
QWidget#CompareStageWrap {{ background: {palette.media_bg}; }}
QWidget#CompareStageWrap[stagebg="gray"] {{ background: {palette.media_stage_gray}; }}
QWidget#CompareStageWrap[stagebg="white"] {{ background: {palette.media_stage_white}; }}
QLabel#CompareFileName {{ color: {palette.media_fg}; font-weight: 600; }}
QLabel#CompareMetaText {{ color: {palette.media_muted}; }}
QLabel#CompareMetaSeparator {{ color: {palette.media_track}; }}
QLabel#CompareScoreChip {{
    background: {palette.media_track}; color: {palette.media_fg};
    border-radius: {_CHIP_RADII}; padding: 2px 8px; font-weight: 600;
}}
QSpinBox#CompareZoomInput {{
    color: {palette.media_fg}; border: 1px solid {palette.media_track};
    border-radius: {_RADII}; padding: 0px; background: {palette.media_overlay_bg};
    min-height: 22px;
}}
QSpinBox#CompareZoomInput:focus {{ border-color: {palette.action_primary_bg}; }}
QSpinBox#CompareZoomInput::up-button, QSpinBox#CompareZoomInput::down-button {{
    width: 0px; border: none;
}}
QSpinBox#CompareZoomInput::up-arrow, QSpinBox#CompareZoomInput::down-arrow {{
    image: none; width: 0px; height: 0px;
}}
QSpinBox#CompareZoomInput QLineEdit {{
    border: none; padding: 0px 8px; min-height: 0px; background: transparent;
    color: {palette.media_fg};
}}
QSpinBox#CompareZoomInput QLineEdit:focus {{ border: none; }}
QToolButton#CompareTargetButton, QToolButton#CompareCollapseButton {{
    color: {palette.media_fg}; background: {palette.media_overlay_bg};
    border: 1px solid {palette.media_track}; border-radius: {_RADII}; padding: 4px 8px;
}}
QToolButton#CompareCollapseButton {{ padding: 0px; }}
QToolButton#CompareTargetButton:hover, QToolButton#CompareCollapseButton:hover {{
    background: {palette.media_track};
}}
QToolButton#CompareTargetButton::menu-indicator {{ image: none; width: 0px; }}
QToolButton#CompareOutputButton {{
    color: {palette.media_fg}; background: {palette.media_overlay_bg};
    border: 1px solid {palette.action_primary_border}; border-radius: {_RADII}; padding: 4px 8px;
}}
QToolButton#CompareOutputButton:hover {{ background: {palette.media_track}; }}
QToolButton#CompareOutputButton::menu-indicator {{ image: none; width: 0px; }}
QToolButton#CompareOutputButton:disabled {{ color: {palette.media_muted}; }}
QToolButton#CompareApplyOutputButton {{
    color: {palette.media_fg}; background: {palette.media_overlay_bg};
    border: 1px solid {palette.media_track}; border-radius: {_RADII}; padding: 0px;
}}
QToolButton#CompareApplyOutputButton:hover {{ background: {palette.media_track}; }}
QToolButton#CompareApplyOutputButton:disabled {{
    background: transparent; border: 1px solid {palette.media_track};
}}
QToolButton#CompareMagnifyButton {{
    color: {palette.media_fg}; background: {palette.media_overlay_bg};
    border: 1px solid {palette.media_track}; border-radius: {_RADII}; padding: 0px;
}}
QToolButton#CompareMagnifyButton:hover {{ background: {palette.media_track}; }}
QToolButton#CompareMagnifyButton::menu-indicator {{ image: none; width: 0px; }}
QFrame#CompareZoomGroup {{
    background: {palette.media_overlay_bg}; border: 1px solid {palette.media_track};
    border-radius: {_RADII};
}}
QFrame#CompareZoomGroup QWidget#CompareSegmented {{
    background: transparent; border: none;
}}
QFrame#CompareZoomGroup QSpinBox#CompareZoomInput {{
    background: transparent; border: none;
}}
QFrame#CompareZoomGroup QSpinBox#CompareZoomInput:focus {{
    border: none; border-bottom: 1px solid {palette.media_fg};
}}
QFrame#CompareZoomGroup QToolButton#CompareMagnifyButton {{
    background: transparent; border: none;
}}
QFrame#CompareZoomGroup QFrame#CompareZoomSeparator {{ background: {palette.media_track}; border: none; }}
QWidget#CompareSegmented {{
    background: {palette.media_overlay_bg}; border: 1px solid {palette.media_track};
    border-radius: {_RADII};
}}
QWidget#CompareSegmented QToolButton {{
    border: 0; background: transparent; color: {palette.media_muted};
    border-radius: {_SMALL_RADII}; padding: 3px 3px;
}}
QWidget#CompareSegmented QToolButton:hover {{ background: {palette.media_track}; color: {palette.media_fg}; }}
QWidget#CompareSegmented QToolButton:checked {{
    background: {palette.action_primary_bg}; color: {palette.media_fg}; font-weight: 600;
}}
QWidget#CompareOverlay {{ background: {palette.media_bg}; border: 1px solid {palette.media_track}; }}
QLabel#CompareOverlayTitle {{ color: {palette.media_fg}; font-weight: 700; }}
QLabel#CompareOverlayBody {{ color: {palette.media_muted}; }}
QLabel#CompareLoadingPill {{
    background: {palette.media_overlay_bg}; color: {palette.media_fg};
    border-radius: {_PILL_RADII}; padding: 4px 12px; font-weight: 600;
}}
"""

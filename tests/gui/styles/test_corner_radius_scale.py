"""모서리 둥글기 눈금 검증: 앱 스타일시트와 대화상자 로컬 스타일시트의 모든 border-radius 값 확인"""

import re
import unittest

from src.gui.compare.frame_compare_canvas import LABEL_RADIUS_PX
from src.gui.compare.frame_compare_styles import build_compare_qss
from src.gui.constants import (
    CORNER_RADIUS_LARGE_PX,
    CORNER_RADIUS_MEDIUM_PX,
    CORNER_RADIUS_SMALL_PX,
    CORNER_RADIUS_SMALLEST_PX,
)
from src.gui.encode.encode_attention_box import _box_style
from src.gui.encode.encode_pending_list import LIST_RADIUS_PX
from src.gui.encode.encode_progress_card import CARD_BAR_RADIUS_PX, bar_style
from src.gui.encode.encode_progress_chips import (
    CHIP_RADIUS_PX,
    SEGMENT_CHIP_RADIUS_PX,
    SEGMENT_RADIUS_PX,
    _chip_style,
)
from src.gui.encode.encode_progress_layout import (
    CAPSULE_BUTTON_RADIUS_PX,
    CAPSULE_RADIUS_PX,
    build_progress_window_qss,
)
from src.gui.encode.encode_progress_panels import BADGE_RADIUS_PX as RESULT_BADGE_RADIUS_PX
from src.gui.encode.encode_progress_panels import ROW_RADIUS_PX
from src.gui.encode.encode_summary_brief import _settings_chip_style
from src.gui.encode.encode_summary_cards import CARD_RADIUS_PX
from src.gui.preview.shortcut_guide_popover import build_guide_qss
from src.gui.styles.menu_indicators import MENU_BOX_RADIUS_PX, MENU_HIGHLIGHT_RADIUS_PX
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.qss_dialogs import build_discard_panel_qss
from src.gui.styles.stylesheet import CHECKBOX_INDICATOR_RADIUS_PX, build_stylesheet
from src.gui.widgets.filter_bar_chips import BADGE_RADIUS_PX as FILTER_BADGE_RADIUS_PX
from src.gui.widgets.header_encode_button import _BORDER_RADIUS_PX

_SCALE_RADII_PX: frozenset[int] = frozenset(
    {CORNER_RADIUS_SMALLEST_PX, CORNER_RADIUS_SMALL_PX, CORNER_RADIUS_MEDIUM_PX, CORNER_RADIUS_LARGE_PX}
)
# - 알약과 원형은 반지름이 위젯 높이의 절반이라 크기에 따라 정해져 눈금 밖 값을 씀
#   5: 미리 보기 재생 바 손잡이(지름 10px)
#   7: 필터 바 개수 배지(높이 14px)
#   8: 기본 슬라이더 손잡이(지름 18px)
#   9: 상태, 단위, 설정 배지(높이 18px)
#   10: 알약 칩(높이 20~24px), 전후 비교 로딩 알약, 한 변 20px 원형 도움말 버튼
#   11: 아래쪽 진행 칩과 ffmpeg 배지(높이 22px)
#   12: 필터 칩(높이 24px), 알약 안 버튼(높이 26px)
#   13: 미리 보기 원형 버튼(한 변 26px)
#   14: 진행 창 조작 알약(높이 28px)
_PILL_RADII_PX: frozenset[int] = frozenset({5, 7, 8, 9, 10, 11, 12, 13, 14})
# - 0px은 둥글기를 없애는 값이라 눈금과 무관하게 그대로 둠
_ALLOWED_RADII_PX: frozenset[int] = _SCALE_RADII_PX | _PILL_RADII_PX | {0}

_RADIUS_PATTERN = re.compile(
    r"border(?:-(?:top|bottom)-(?:left|right))?-radius:\s*([0-9]+)px"
)


class TestCornerRadiusScale(unittest.TestCase):
    """QSS의 모든 모서리 둥글기 값이 눈금 단계나 알약/원형 값인지 검증"""

    def test_built_stylesheet_uses_only_scale_or_pill_radii(self) -> None:
        """다크와 라이트 앱 스타일시트의 border-radius 값이 정해진 집합 안에 있는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            self._assert_allowed(build_stylesheet(palette), f"{palette.name} 앱 스타일시트")

    def test_dialog_local_stylesheets_use_only_scale_or_pill_radii(self) -> None:
        """실행 중 앱 없이 팔레트만으로 만드는 대화상자 로컬 스타일시트의 값 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            sheets = {
                "진행 창": build_progress_window_qss(palette),
                "결과 폐기 패널": build_discard_panel_qss(palette),
                "전후 비교": build_compare_qss(palette),
                "단축키 안내": build_guide_qss(palette),
                "인코딩 필터 칩": _chip_style(palette, "QPushButton#EncodeFilterChip", ""),
                "설정 요약 칩": _settings_chip_style(palette),
                "주의 상자": _box_style(palette),
                "진행 막대": bar_style(palette, pre_encode=False),
            }
            for name, sheet in sheets.items():
                self._assert_allowed(sheet, f"{palette.name} {name}")

    def test_radius_constants_follow_the_scale(self) -> None:
        """부품별 반지름 상수가 눈금 단계나 알약 값을 그대로 쓰는지 검증"""
        scale_cases = (
            (CHECKBOX_INDICATOR_RADIUS_PX, CORNER_RADIUS_SMALLEST_PX),
            (MENU_BOX_RADIUS_PX, CORNER_RADIUS_SMALLEST_PX),
            (CARD_BAR_RADIUS_PX, CORNER_RADIUS_SMALLEST_PX),
            (MENU_HIGHLIGHT_RADIUS_PX, CORNER_RADIUS_SMALLEST_PX),
            (SEGMENT_CHIP_RADIUS_PX, CORNER_RADIUS_SMALL_PX),
            (LIST_RADIUS_PX, CORNER_RADIUS_MEDIUM_PX),
            (CHIP_RADIUS_PX, CORNER_RADIUS_MEDIUM_PX),
            (SEGMENT_RADIUS_PX, CORNER_RADIUS_MEDIUM_PX),
            (LABEL_RADIUS_PX, CORNER_RADIUS_MEDIUM_PX),
            (ROW_RADIUS_PX, CORNER_RADIUS_LARGE_PX),
            (CARD_RADIUS_PX, CORNER_RADIUS_LARGE_PX),
            (_BORDER_RADIUS_PX, CORNER_RADIUS_MEDIUM_PX),
        )
        for actual, expected in scale_cases:
            self.assertEqual(actual, expected)
        pill_cases = (
            RESULT_BADGE_RADIUS_PX,
            FILTER_BADGE_RADIUS_PX,
            CAPSULE_RADIUS_PX,
            CAPSULE_BUTTON_RADIUS_PX,
        )
        for value in pill_cases:
            self.assertIn(value, _PILL_RADII_PX)

    def _assert_allowed(self, sheet: str, label: str) -> None:
        """스타일시트의 모든 border-radius 값이 허용 집합 안에 있는지 확인"""
        values = {int(match) for match in _RADIUS_PATTERN.findall(sheet)}
        self.assertTrue(values, label)
        self.assertEqual(values - _ALLOWED_RADII_PX, set(), label)


if __name__ == "__main__":
    unittest.main(verbosity=2)

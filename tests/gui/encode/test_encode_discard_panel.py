"""결과 폐기 펼침 패널(encode_discard_panel) 검증: 단계 칩 강조, 격자 값, 팔레트 색"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QLabel

from src.core.encode.encode_discard_detail import (
    OUTCOME_BASE_TEXT,
    STAGE_EARLY_STOP,
    STAGE_ORDER,
    DiscardReasons,
    discard_detail,
)
from src.core.encode.encode_progress_values import DiscardRow
from src.gui.encode.encode_discard_panel import DiscardDetailPanel
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.qss_dialogs import DISCARD_STAGE_CHIP_OBJECT

_APP = QApplication.instance() or QApplication([])
MB_BYTES: int = 1024 * 1024
REASONS = DiscardReasons(early_stop="진행 중 중단, 예상 크기가 원본보다 큼")


def _detail(estimated: bool = True):
    row = DiscardRow("a.mp4", 100 * MB_BYTES, 60 * MB_BYTES, 130 * MB_BYTES, estimated)
    return discard_detail(row, REASONS.early_stop, REASONS)


class DiscardDetailPanelTests(unittest.TestCase):
    """패널이 단계 칩과 이름/값 격자를 채우고, 팔레트 토큰으로 칠하는지"""

    def setUp(self) -> None:
        self.panel = DiscardDetailPanel(_detail())
        self.addCleanup(self.panel.deleteLater)

    def test_every_stage_has_a_chip_and_only_the_current_one_is_marked(self) -> None:
        """단계 칩 세 개가 순서대로 놓이고 지금 단계만 강조 속성이 참"""
        chips = self.panel.stage_chips()
        self.assertEqual([chip.text() for chip in chips], list(STAGE_ORDER))
        marked = [chip.text() for chip in chips if chip.property("current") == "true"]
        self.assertEqual(marked, [STAGE_EARLY_STOP])
        self.assertEqual(self.panel.current_stage(), STAGE_EARLY_STOP)

    def test_chips_explain_the_stage_in_their_tooltip(self) -> None:
        """단계 칩마다 그 단계가 무엇인지 툴팁으로 풀어 줌"""
        for chip in self.panel.stage_chips():
            self.assertTrue(chip.toolTip())

    def test_grid_shows_the_numbers_and_the_follow_up_lines(self) -> None:
        """원본, 판정 예상, 잰 크기, 그 뒤, 해볼 수 있는 것이 격자에 채워짐"""
        self.assertEqual(self.panel.value_text("원본 크기"), "100.0 MB")
        self.assertEqual(self.panel.value_text("판정 예상"), "60.0 MB")
        self.assertEqual(self.panel.value_text("추정"), "130.0 MB, 원본보다 30.0 MB 큼")
        self.assertTrue(self.panel.value_text("그 뒤"))
        self.assertTrue(self.panel.value_text("해볼 수 있는 것"))
        self.assertEqual(self.panel.value_text("없는 이름"), "")

    def test_field_labels_are_muted_and_values_use_palette_tokens(self) -> None:
        """이름과 값, 패널 바탕이 팔레트 토큰으로 칠해짐"""
        self.panel.apply_palette(LIGHT_PALETTE)
        sheet = self.panel.styleSheet()
        self.assertIn(LIGHT_PALETTE.bg_elevated, sheet)
        self.assertIn(LIGHT_PALETTE.text_muted, sheet)
        self.assertIn(LIGHT_PALETTE.fg_accent, sheet)
        values = self.panel.findChildren(QLabel, "EncodeDiscardFieldValue")
        self.assertIn(f"color: {LIGHT_PALETTE.text_primary}", values[0].styleSheet())

    def test_dark_palette_uses_its_own_tokens(self) -> None:
        """다크 팔레트로 바꾸면 다크 토큰으로 다시 칠함"""
        self.panel.apply_palette(DARK_PALETTE)
        self.assertIn(DARK_PALETTE.bg_elevated, self.panel.styleSheet())

    def test_chip_object_name_matches_the_qss_selector(self) -> None:
        """단계 칩 이름이 QSS 선택자와 같아 규칙이 적용됨"""
        chips = self.panel.findChildren(QLabel, DISCARD_STAGE_CHIP_OBJECT)
        self.assertEqual(len(chips), 3)

    def test_user_discard_panel_hides_the_hint_and_next_run_sentence(self) -> None:
        """사용자가 직접 폐기한 행은 그 뒤에 원본 보존 문장만 남기고 해볼 수 있는 것을 빼며 격자 줄도 줄어듦"""
        row = DiscardRow(
            "a.mp4", 100 * MB_BYTES, 60 * MB_BYTES, 130 * MB_BYTES, True, user_discarded=True
        )
        detail = discard_detail(row, REASONS.early_stop, REASONS)
        panel = DiscardDetailPanel(detail)
        self.addCleanup(panel.deleteLater)
        self.assertEqual(panel.value_text("해볼 수 있는 것"), "")
        self.assertEqual(panel.value_text("그 뒤"), OUTCOME_BASE_TEXT)
        self.assertEqual(len(panel.findChildren(QLabel, "EncodeDiscardFieldValue")), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)

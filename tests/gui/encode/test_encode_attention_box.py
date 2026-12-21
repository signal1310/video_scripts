"""완료 요약 탭 주의 상자(encode_attention_box) 위젯 검증: 줄 채우기, 상태별 배지, 버튼 시그널, 테마"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.encode.encode_batch_book import (
    STATUS_DISCARDED,
    STATUS_FAILED,
    STATUS_REPLACE_PENDING,
)
from src.core.encode.encode_state import EncodeState
from src.core.encode.encode_summary import AttentionBox, AttentionItem, attention_box
from src.gui.encode.encode_attention_box import (
    BADGE_OBJECT,
    ROW_BUTTON_NAME,
    AttentionItemsBox,
    status_color,
)
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE

_APP = QApplication.instance() or QApplication([])

_STATE_BY_STATUS: dict[str, EncodeState] = {
    STATUS_DISCARDED: EncodeState.DISCARDED,
    STATUS_FAILED: EncodeState.FAILED,
    STATUS_REPLACE_PENDING: EncodeState.REPLACE_PENDING,
}


def _box(count: int, status: str = STATUS_FAILED) -> AttentionBox:
    """상태가 같은 항목 count개의 상자 값"""
    return attention_box([(f"v{index}.mp4", _STATE_BY_STATUS[status], "오류") for index in range(count)])


class AttentionBoxWidgetTests(unittest.TestCase):
    """주의 상자가 값에 맞춰 줄을 채우고, 버튼이 결과 탭 이동 신호를 보내는지 검증"""

    def setUp(self) -> None:
        self.box = AttentionItemsBox()
        self.addCleanup(self.box.deleteLater)
        self.statuses: list[str] = []
        self.results: list[str] = []
        self.box.status_requested.connect(self.statuses.append)
        self.box.results_requested.connect(lambda: self.results.append("results"))

    def test_no_items_hides_the_whole_box(self) -> None:
        """항목이 없으면 상자를 숨기고 줄도 채우지 않음"""
        self.box.set_box(_box(0))
        self.assertTrue(self.box.isHidden())
        self.assertEqual(self.box.item_count(), 0)

    def test_three_items_fill_three_rows_and_hide_the_more_row(self) -> None:
        """세 항목은 세 줄을 채우고 외 N개 줄은 숨김"""
        self.box.set_box(_box(3))
        self.assertFalse(self.box.isHidden())
        self.assertEqual(self.box.item_count(), 3)
        self.assertTrue(self.box.more_row.isHidden())
        self.assertEqual([row.name.text() for row in self.box.rows], ["v0.mp4", "v1.mp4", "v2.mp4"])

    def test_five_items_keep_three_rows_and_show_the_more_row(self) -> None:
        """다섯 항목은 세 줄만 보이고 외 2개 줄이 결과 탭으로 안내함"""
        self.box.set_box(_box(5))
        self.assertEqual(self.box.item_count(), 3)
        self.assertFalse(self.box.more_row.isHidden())
        self.assertEqual(self.box.more_label.text(), "외 2개")
        self.box.more_button.click()
        self.assertEqual(self.results, ["results"])

    def test_row_button_emits_its_status(self) -> None:
        """줄 버튼은 그 줄의 상태 표기를 실어 결과 탭 필터로 넘김"""
        for status in (STATUS_DISCARDED, STATUS_FAILED, STATUS_REPLACE_PENDING):
            with self.subTest(status=status):
                self.statuses.clear()
                self.box.set_box(_box(1, status))
                self.assertEqual(self.box.rows[0].badge.text(), status)
                self.box.rows[0].button.click()
                self.assertEqual(self.statuses, [status])

    def test_empty_row_button_does_nothing(self) -> None:
        """값이 없는 줄의 버튼은 상태를 보내지 않음"""
        self.box.set_box(_box(1))
        self.box.rows[1].button.click()
        self.assertEqual(self.statuses, [])

    def test_status_badges_use_the_state_colors_and_theming_repaints_them(self) -> None:
        """상태 배지는 폴더 토큰 색을 쓰고, 테마를 적용하면 다시 칠함"""
        self.assertEqual(status_color(DARK_PALETTE, STATUS_DISCARDED), DARK_PALETTE.fg_ratio_over)
        self.assertEqual(status_color(DARK_PALETTE, STATUS_FAILED), DARK_PALETTE.fg_danger)
        self.assertEqual(status_color(DARK_PALETTE, STATUS_REPLACE_PENDING), DARK_PALETTE.fg_maxrate_warn)
        self.assertEqual(status_color(DARK_PALETTE, "알 수 없음"), DARK_PALETTE.text_secondary)
        self.box.set_box(_box(1, STATUS_DISCARDED))
        self.box.apply_palette(DARK_PALETTE)
        self.assertIn(DARK_PALETTE.fg_ratio_over, self.box.rows[0].styleSheet())
        self.assertIn(DARK_PALETTE.fg_maxrate_warn, self.box.styleSheet())
        self.assertFalse(self.box.icon.pixmap().isNull())
        # - 상태가 바뀌면 이미 받은 팔레트로 배지 색을 다시 칠함
        self.box.set_box(_box(1, STATUS_FAILED))
        self.assertIn(DARK_PALETTE.fg_danger, self.box.rows[0].styleSheet())
        self.box.apply_palette(LIGHT_PALETTE)
        self.assertIn(LIGHT_PALETTE.fg_danger, self.box.rows[0].styleSheet())
        self.assertEqual(self.box.rows[0].badge.objectName(), BADGE_OBJECT)

    def test_row_button_has_the_accessible_name_and_tooltip(self) -> None:
        """줄 버튼과 외 N개 버튼은 같은 접근성 이름과 각자의 툴팁을 제공"""
        row = self.box.rows[0]
        self.assertEqual(row.button.accessibleName(), ROW_BUTTON_NAME)
        self.assertEqual(row.button.accessibleName(), "결과 탭 열기")
        self.assertTrue(row.button.toolTip())
        self.assertEqual(self.box.more_button.accessibleName(), ROW_BUTTON_NAME)
        self.assertTrue(self.box.more_button.toolTip())
        self.assertNotEqual(row.button.toolTip(), self.box.more_button.toolTip())

    def test_row_tooltip_carries_the_status_name_and_reason(self) -> None:
        """줄 툴팁은 상태, 이름, 한 줄 사유를 함께 담음"""
        item = AttentionItem(status=STATUS_FAILED, name="b.mp4", reason="인코딩 실패(종료 코드 1)", source_path="b.mp4")
        self.box.set_box(AttentionBox(title="주의가 필요한 영상 1개", items=(item,), total=1))
        self.assertIn("실패: b.mp4", self.box.rows[0].toolTip())
        self.assertIn("인코딩 실패", self.box.rows[0].toolTip())


if __name__ == "__main__":
    unittest.main(verbosity=2)

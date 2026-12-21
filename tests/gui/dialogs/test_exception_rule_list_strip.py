"""예외 규칙 팝오버 목록 조작 줄 위젯의 표시 상태와 요청 신호 테스트"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.gui.dialogs.exception_rule_list_strip import ExceptionRuleListStrip
from src.gui.dialogs.exception_rules_support import RuleListState
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


class ExceptionRuleListStripTests(GuiTestCase):
    """목록 조작 줄이 상태별 문구와 가능 여부를 맞추고 클릭을 요청 신호로 올리는지 검증"""

    def make_strip(self) -> ExceptionRuleListStrip:
        strip = ExceptionRuleListStrip()
        self.addCleanup(strip.deleteLater)
        return strip

    def test_refresh_matches_empty_all_enabled_partly_disabled_and_busy(self) -> None:
        strip = self.make_strip()
        empty = RuleListState([], [])
        strip.refresh(empty)
        self.assertEqual(strip.master_chip.text(), "모두 켜기")
        self.assertEqual(strip.master_chip.toolTip(), "모든 예외 규칙을 한 번에 켭니다.")
        self.assertFalse(strip.master_chip.isEnabled())
        self.assertEqual(strip.master_chip.property("allOn"), "false")
        self.assertEqual(strip.union_pill.text(), "0개 제외")
        self.assertEqual(strip.union_pill.property("hasHits"), "false")
        self.assertFalse(strip.btn_clear.isEnabled())
        self.assertFalse(strip.btn_undo.isEnabled())
        self.assertFalse(strip.btn_redo.isEnabled())

        all_on = RuleListState(["sample", "other"], [])
        strip.refresh(all_on)
        self.assertEqual(strip.master_chip.text(), "모두 끄기")
        self.assertEqual(strip.master_chip.toolTip(), "모든 예외 규칙을 한 번에 끕니다.")
        self.assertTrue(strip.master_chip.isEnabled())
        self.assertEqual(strip.master_chip.property("allOn"), "true")
        self.assertTrue(strip.btn_clear.isEnabled())
        self.assertFalse(strip.btn_undo.isEnabled())
        self.assertFalse(strip.btn_redo.isEnabled())

        partly = RuleListState(["sample"], ["off"])
        strip.refresh(partly)
        self.assertEqual(strip.master_chip.text(), "모두 켜기")
        self.assertEqual(strip.master_chip.toolTip(), "모든 예외 규칙을 한 번에 켭니다.")
        self.assertTrue(strip.master_chip.isEnabled())
        self.assertEqual(strip.master_chip.property("allOn"), "false")
        self.assertTrue(strip.btn_clear.isEnabled())

        partly.clear()
        strip.refresh(partly)
        self.assertTrue(strip.btn_undo.isEnabled())
        self.assertFalse(strip.btn_redo.isEnabled())
        strip.refresh(partly, busy=True)
        self.assertEqual(strip.master_chip.text(), "모두 켜기")
        self.assertFalse(strip.master_chip.isEnabled())
        self.assertFalse(strip.btn_clear.isEnabled())
        self.assertFalse(strip.btn_undo.isEnabled())
        self.assertFalse(strip.btn_redo.isEnabled())

    def test_undo_and_clear_buttons_use_the_standard_undo_term(self) -> None:
        """되돌리기와 모두 삭제 버튼의 접근성 이름과 툴팁이 표준어 되돌리기를 쓰는지 검증"""
        strip = self.make_strip()
        self.assertEqual(strip.btn_undo.accessibleName(), "되돌리기")
        self.assertEqual(strip.btn_undo.toolTip(), "되돌리기 (Ctrl+Z)")
        self.assertEqual(strip.btn_clear.accessibleName(), "모두 삭제")
        self.assertEqual(
            strip.btn_clear.toolTip(),
            "모든 예외 규칙을 삭제합니다. 되돌리기로 복원할 수 있습니다.",
        )

    def test_buttons_emit_request_signals(self) -> None:
        strip = self.make_strip()
        state = RuleListState(["sample"])
        state.add("other")
        strip.refresh(state)
        requests: list[str] = []
        strip.master_toggle_requested.connect(lambda: requests.append("master"))
        strip.clear_requested.connect(lambda: requests.append("clear"))
        strip.undo_requested.connect(lambda: requests.append("undo"))
        strip.redo_requested.connect(lambda: requests.append("redo"))
        strip.master_chip.click()
        strip.btn_clear.click()
        strip.btn_undo.click()
        state.undo()
        strip.refresh(state)
        self.assertTrue(strip.btn_redo.isEnabled())
        strip.btn_redo.click()
        self.assertEqual(requests, ["master", "clear", "undo", "redo"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

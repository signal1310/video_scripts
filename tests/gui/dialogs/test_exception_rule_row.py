"""예외 규칙 줄 위젯의 가로 스위치, 포커스 정책, 인라인 편집, 삭제 아이콘 테스트"""

import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from src.gui.dialogs import exception_rule_row as module
from src.gui.dialogs.exception_rule_row import ClickableLabel, RuleRow, RuleSwitch
from src.gui.dialogs.exception_rules_support import RuleEntry
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from tests._gui_helpers import GuiTestCase, activate_and_focus

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest.mouseClick을 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_mouse_click: Callable[..., None] = QTest.mouseClick
_send_key: Callable[..., None] = QTest.keyClick


class RuleSwitchTests(GuiTestCase):
    """가로 스위치의 모양, 포커스 정책, 접근성 상태 검증"""

    def test_switch_is_wide_checkable_and_checked_state_follows_button(self) -> None:
        switch = RuleSwitch(True, LIGHT_PALETTE)
        self.addCleanup(switch.deleteLater)
        self.assertEqual(switch.objectName(), "ExceptionRuleSwitch")
        self.assertEqual(switch.accessibleName(), module.SWITCH_ACCESSIBLE_NAME)
        self.assertEqual(switch.toolTip(), module.SWITCH_TOOLTIP)
        self.assertEqual(module.SWITCH_TOOLTIP, "예외 규칙 사용")
        self.assertTrue(switch.isCheckable())
        self.assertTrue(switch.isChecked())
        self.assertEqual(switch.size(), switch.sizeHint())
        self.assertGreater(switch.width(), switch.height())
        self.assertEqual(
            switch.sizeHint().width() - 2 * module.SWITCH_FOCUS_RING_PX,
            module.SWITCH_TRACK_WIDTH_PX,
        )

    def test_switch_takes_focus_and_toggles_with_space(self) -> None:
        """스위치가 키보드 포커스를 받아 Tab으로 이동하고 Space로 전환되는지 검증"""
        switch = RuleSwitch(True, LIGHT_PALETTE)
        self.addCleanup(switch.deleteLater)
        switch.show()
        _APP.processEvents()
        self.assertEqual(switch.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        self.assertTrue(activate_and_focus(switch))
        _send_key(switch, Qt.Key.Key_Space)
        self.assertFalse(switch.isChecked())
        self.assertFalse(switch.grab().isNull())

    def test_clicking_either_end_of_the_drawn_track_toggles_the_switch(self) -> None:
        switch = RuleSwitch(False, LIGHT_PALETTE)
        self.addCleanup(switch.deleteLater)
        switch.show()
        _APP.processEvents()
        y = switch.height() // 2
        for x, checked in ((switch.width() - 5, True), (5, False)):
            _send_mouse_click(switch, Qt.MouseButton.LeftButton, pos=QPoint(x, y))
            self.assertEqual(switch.isChecked(), checked)

    def test_hover_and_palette_updates_repaint(self) -> None:
        switch = RuleSwitch(False, LIGHT_PALETTE)
        self.addCleanup(switch.deleteLater)
        switch.show()
        QApplication.sendEvent(switch, QEvent(QEvent.Type.Enter))
        self.assertTrue(switch._hovered)
        QApplication.sendEvent(switch, QEvent(QEvent.Type.Leave))
        self.assertFalse(switch._hovered)
        switch.set_palette_colors(DARK_PALETTE)
        self.assertEqual(switch._palette, DARK_PALETTE)

    def test_switch_paints_in_both_themes(self) -> None:
        switch = RuleSwitch(True, LIGHT_PALETTE)
        self.addCleanup(switch.deleteLater)
        switch.show()
        _APP.processEvents()
        self.assertFalse(switch.grab().isNull())
        switch.set_palette_colors(DARK_PALETTE)
        _APP.processEvents()
        self.assertFalse(switch.grab().isNull())


class ClickableLabelTests(GuiTestCase):
    """문구 라벨이 왼쪽 클릭만 편집 요청으로 바꾸는지 검증"""

    def test_left_click_emits_once_and_other_buttons_do_not(self) -> None:
        label = ClickableLabel("sample")
        self.addCleanup(label.deleteLater)
        label.show()
        _APP.processEvents()
        clicks: list[int] = []
        label.clicked.connect(lambda: clicks.append(1))
        _send_mouse_click(label, Qt.MouseButton.RightButton)
        self.assertEqual(clicks, [])
        _send_mouse_click(label, Qt.MouseButton.LeftButton)
        self.assertEqual(clicks, [1])


class RuleRowTests(GuiTestCase):
    """줄 하나의 켜짐 반영, 인라인 편집, 삭제 신호 검증"""

    def make_row(self, token: str = "sample", enabled: bool = True) -> RuleRow:
        row = RuleRow(0, RuleEntry(token, enabled), 2, LIGHT_PALETTE)
        self.addCleanup(row.deleteLater)
        return row

    def test_row_exposes_switch_badge_and_delete_accessible_name(self) -> None:
        row = self.make_row()
        row.show()
        _APP.processEvents()
        self.assertEqual(row.objectName(), "ExceptionRuleRow")
        self.assertTrue(row.switch.isChecked())
        self.assertEqual(row.badge.text(), "2개")
        self.assertEqual(row.btn_delete.accessibleName(), module.DELETE_ACCESSIBLE_NAME)
        self.assertEqual(row.btn_delete.toolTip(), module.DELETE_TOOLTIP)
        self.assertEqual(module.DELETE_TOOLTIP, "규칙 삭제")

    def test_toggling_switch_updates_entry_and_emits(self) -> None:
        row = self.make_row()
        events: list[tuple[int, bool]] = []
        row.toggled.connect(lambda index, value: events.append((index, value)))
        row.switch.setChecked(False)
        self.assertFalse(row.entry.enabled)
        self.assertEqual(events, [(0, False)])
        self.assertEqual(row.property("rowDisabled"), "true")

    def test_inline_edit_commit_and_cancel_paths(self) -> None:
        row = self.make_row()
        row.show()
        _APP.processEvents()
        committed: list[tuple[int, str]] = []
        cancelled: list[int] = []
        row.edit_committed.connect(lambda index, text: committed.append((index, text)))
        row.edit_cancelled.connect(cancelled.append)
        row.begin_edit()
        self.assertTrue(row.is_editing)
        edit = row.inline_edit
        assert edit is not None
        edit.setText("other")
        row.commit_edit()
        self.assertFalse(row.is_editing)
        self.assertEqual(committed, [(0, "other")])
        row.begin_edit()
        row.cancel_edit()
        self.assertFalse(row.is_editing)
        self.assertEqual(cancelled, [0])
        row.cancel_edit()
        self.assertEqual(cancelled, [0])

    def test_stale_focus_callback_is_ignored(self) -> None:
        """편집을 닫은 뒤 예약된 포커스 호출이 와도 조용히 넘기는지 검증"""
        row = self.make_row()
        row._focus_edit()
        self.assertFalse(row.is_editing)

    def test_delete_button_emits_requested_index(self) -> None:
        row = self.make_row()
        requested: list[int] = []
        row.delete_requested.connect(requested.append)
        row.btn_delete.click()
        self.assertEqual(requested, [0])

    def test_set_busy_locks_controls_and_blocks_signals(self) -> None:
        row = self.make_row()
        row.show()
        _APP.processEvents()
        events: list[object] = []
        row.toggled.connect(lambda index, value: events.append(("toggle", index, value)))
        row.edit_requested.connect(lambda index: events.append(("edit", index)))
        row.delete_requested.connect(lambda index: events.append(("delete", index)))
        row.edit_committed.connect(lambda index, text: events.append(("commit", index, text)))
        row.edit_cancelled.connect(lambda index: events.append(("cancel", index)))
        row.begin_edit()
        row.set_busy(True)
        self.assertFalse(row.is_editing)
        self.assertFalse(row.switch.isEnabled())
        self.assertFalse(row.text.isEnabled())
        self.assertFalse(row.btn_delete.isEnabled())
        row.switch.setChecked(False)
        self.assertTrue(row.switch.isChecked())
        self.assertTrue(row.entry.enabled)
        row.text.clicked.emit()
        row.btn_delete.click()
        row.begin_edit()
        self.assertFalse(row.is_editing)
        row.commit_edit()
        row.cancel_edit()
        self.assertEqual(events, [])
        row.set_busy(False)
        self.assertTrue(row.switch.isEnabled())
        self.assertTrue(row.text.isEnabled())
        self.assertTrue(row.btn_delete.isEnabled())
        row.switch.setChecked(False)
        self.assertEqual(row.property("rowDisabled"), "true")
        self.assertEqual(events, [("toggle", 0, False)])

    def test_set_busy_false_restores_disabled_entry_state(self) -> None:
        row = self.make_row(enabled=False)
        row.set_busy(True)
        row.switch.setChecked(True)
        self.assertFalse(row.switch.isChecked())
        row.set_busy(False)
        self.assertFalse(row.switch.isChecked())
        self.assertFalse(row.entry.enabled)
        self.assertEqual(row.property("rowDisabled"), "true")

    def test_delete_icon_repaints_on_hover_and_theme_change(self) -> None:
        row = self.make_row()
        row.show()
        _APP.processEvents()
        QApplication.sendEvent(row.btn_delete, QEvent(QEvent.Type.Enter))
        QApplication.sendEvent(row.btn_delete, QEvent(QEvent.Type.Leave))
        row.refresh_icons(DARK_PALETTE)
        self.assertEqual(row._palette, DARK_PALETTE)
        self.assertFalse(row.btn_delete.icon().isNull())


if __name__ == "__main__":
    unittest.main(verbosity=2)

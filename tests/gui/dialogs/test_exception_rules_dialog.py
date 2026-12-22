"""예외 규칙 팝오버의 실시간 적용, 인라인 편집, 전체 토글, 매칭 수, 되돌리기 테스트"""

import os
import unittest
from collections.abc import Callable, Sequence
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

from src.core.models import VideoProps
from src.gui.dialogs import exception_rule_list_strip as strip_module
from src.gui.dialogs import exception_rules_dialog as module
from src.gui.dialogs.exception_rule_helpers import (
    TAB_ATTRIBUTES,
    TAB_EXAMPLES,
    TAB_FUNCTIONS,
    TAB_METHODS,
)
from src.gui.dialogs.exception_rules_dialog import ExceptionRulesDialog
from src.gui.styles.icons import get_active_palette, get_icon
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.widgets import floating_popup as popup_module
from tests._gui_helpers import GuiTestCase, activate_and_focus, release_key, wait_until
from tests.gui.dialogs.test_exception_rules_support import make_video, make_videos

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest.mouseClick을 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_mouse_click: Callable[..., None] = QTest.mouseClick
_send_key_clicks: Callable[..., None] = QTest.keyClicks
_send_key_click: Callable[..., None] = QTest.keyClick


class ExceptionRulesPopoverTests(GuiTestCase):
    """헤더 바 아래에 붙는 실시간 예외 규칙 팝오버 동작 검증"""

    def make_popover(
        self,
        active: Sequence[str] = ("sample",),
        disabled: Sequence[str] = (),
        videos: Sequence[VideoProps] | None = None,
    ) -> ExceptionRulesDialog:
        dlg = ExceptionRulesDialog(
            list(active),
            list(disabled),
            videos=make_videos() if videos is None else videos,
        )
        self.addCleanup(dlg.close)
        return dlg

    def test_popover_is_frameless_popup_with_fixed_width(self) -> None:
        dlg = self.make_popover()
        self.assertTrue(dlg.windowFlags() & Qt.WindowType.Popup)
        self.assertTrue(dlg.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertEqual(dlg.width(), 520)
        self.assertFalse(hasattr(dlg, "btn_apply"))
        self.assertFalse(hasattr(dlg, "btn_cancel"))

    def test_realtime_add_emits_rules_applied(self) -> None:
        dlg = self.make_popover()
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        self.assertEqual(dlg.btn_add.accessibleName(), "예외 규칙 추가")
        self.assertEqual(dlg.btn_add.toolTip(), "예외 규칙 추가 (Enter)")
        dlg.input_rule.setText("v.duration < 10")
        self.assertTrue(dlg.btn_add.isEnabled())
        dlg.btn_add.click()
        self.assertEqual(applied[-1], (["sample", "v.duration < 10"], []))
        self.assertEqual(dlg.input_rule.text(), "")

    def test_invalid_input_shows_error_and_disables_add(self) -> None:
        dlg = self.make_popover()
        dlg.input_rule.setText("v.duration <")
        self.assertFalse(dlg.btn_add.isEnabled())
        self.assertFalse(dlg.lbl_error.isHidden())
        self.assertIn("예외 규칙 오류", dlg.lbl_error.text())
        dlg.input_rule.setText("sample")
        self.assertFalse(dlg.btn_add.isEnabled())
        self.assertIn("이미 동일한 예외 규칙", dlg.lbl_error.text())

    def test_composer_box_wraps_input_pill_and_add_button(self) -> None:
        """입력 칸, 매칭 알약, 추가 버튼이 테두리 상자 안에 함께 들어 있는지 검증"""
        dlg = self.make_popover()
        box = dlg._composer_box
        self.assertEqual(box.objectName(), "ExceptionComposerBox")
        self.assertTrue(box.testAttribute(Qt.WidgetAttribute.WA_StyledBackground))
        for widget in (dlg.input_rule, dlg.match_pill, dlg.btn_add):
            self.assertIs(widget.parentWidget(), box)
        self.assertIs(box.parentWidget(), dlg._composer_bar)

    def test_composer_box_focus_and_invalid_states_follow_input(self) -> None:
        """입력 포커스와 오류 상태가 테두리 상자의 동적 속성으로 반영되는지 검증

        - 포커스 이벤트는 창 활성화와 이벤트 처리 뒤에 도착하므로 조건이 될 때까지 기다림
        """
        dlg = self.make_popover()
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        self.assertEqual(dlg._composer_box.property("invalid"), "false")
        self.assertTrue(activate_and_focus(dlg.input_rule))
        self.assertTrue(wait_until(lambda: dlg._composer_box.property("focused") == "true"))
        dlg.input_rule.setText("v.duration <")
        self.assertEqual(dlg._composer_box.property("invalid"), "true")
        dlg.input_rule.setText("")
        self.assertEqual(dlg._composer_box.property("invalid"), "false")
        dlg.input_rule.clearFocus()
        self.assertTrue(wait_until(lambda: dlg._composer_box.property("focused") == "false"))

    def test_add_button_icon_uses_muted_color_when_disabled(self) -> None:
        """추가 버튼 아이콘이 비활성일 때 흐린 글자색, 활성일 때 강조 글자색으로 그려지는지 검증"""
        dlg = self.make_popover(active=())
        palette = get_active_palette()
        muted = get_icon(
            "corner-down-left", color=palette.text_muted, size=module._ICON_SIZE_PX, pad_right=0
        )
        on_accent = get_icon(
            "corner-down-left",
            color=palette.text_on_accent,
            size=module._ICON_SIZE_PX,
            pad_right=0,
        )
        self.assertFalse(dlg.btn_add.isEnabled())
        self.assertEqual(
            dlg.btn_add.icon().pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
            muted.pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
        )
        dlg.input_rule.setText("v.duration < 10")
        self.assertTrue(dlg.btn_add.isEnabled())
        self.assertEqual(
            dlg.btn_add.icon().pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
            on_accent.pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
        )
        dlg.apply_theme(LIGHT_PALETTE)
        self.assertTrue(dlg.btn_add.isEnabled())
        light_on_accent = get_icon(
            "corner-down-left",
            color=LIGHT_PALETTE.text_on_accent,
            size=module._ICON_SIZE_PX,
            pad_right=0,
        )
        self.assertEqual(
            dlg.btn_add.icon().pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
            light_on_accent.pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
        )

    def test_live_match_preview_and_per_rule_counts(self) -> None:
        dlg = self.make_popover(active=("sample", 'v.codec == "hevc"'))
        self.assertEqual([row.badge.text() for row in dlg.rule_rows()], ["2개", "1개"])
        self.assertEqual(dlg.list_strip.union_pill.text(), "3개 제외")
        dlg.input_rule.setText("v.duration < 10")
        self.assertFalse(dlg.match_pill.isHidden())
        self.assertEqual(dlg.match_pill.text(), "2개 매칭")

    def test_single_click_enters_inline_edit_and_commit_updates(self) -> None:
        dlg = self.make_popover()
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        row = dlg.rule_rows()[0]
        self.assertFalse(row.is_editing)
        _send_mouse_click(row.text, Qt.MouseButton.LeftButton)
        self.assertTrue(row.is_editing)
        self.assertIsNotNone(row.inline_edit)
        edit = row.inline_edit
        assert edit is not None
        edit.setText("other")
        edit.returnPressed.emit()
        self.assertFalse(row.is_editing)
        self.assertEqual(applied[-1], (["other"], []))
        self.assertEqual(dlg.rule_rows()[0].text.text(), "other")

    def test_deleting_duplicate_refreshes_composer_state(self) -> None:
        """중복 문구를 입력한 채 그 규칙 줄을 지우면 미리 보기와 추가 버튼이 살아나고, 되돌리면 다시 막히는지 검증"""
        dlg = self.make_popover(active=("sample", "other"))
        dlg.input_rule.setText("sample")
        self.assertFalse(dlg.btn_add.isEnabled())
        self.assertTrue(dlg.match_pill.isHidden())
        self.assertIn("이미 동일한 예외 규칙", dlg.lbl_error.text())

        dlg.rule_rows()[0].btn_delete.click()
        self.assertTrue(dlg.btn_add.isEnabled())
        self.assertFalse(dlg.match_pill.isHidden())
        self.assertEqual(dlg.match_pill.text(), "2개 매칭")
        self.assertTrue(dlg.lbl_error.isHidden())

        self.assertTrue(dlg.undo())
        self.assertFalse(dlg.btn_add.isEnabled())
        self.assertTrue(dlg.match_pill.isHidden())
        self.assertIn("이미 동일한 예외 규칙이 등록되어 있습니다: 'sample'", dlg.lbl_error.text())

        self.assertTrue(dlg.redo())
        self.assertTrue(dlg.btn_add.isEnabled())

    def test_sync_tokens_refreshes_composer_duplicate_state(self) -> None:
        """외부 동기화로 중복 규칙이 생기거나 사라지면 입력의 중복 안내와 추가 버튼도 함께 맞춤"""
        dlg = self.make_popover(active=("other",))
        dlg.input_rule.setText("sample")
        self.assertTrue(dlg.btn_add.isEnabled())

        dlg.sync_tokens(["sample", "other"], [])
        self.assertFalse(dlg.btn_add.isEnabled())
        self.assertIn("이미 동일한 예외 규칙", dlg.lbl_error.text())

        dlg.sync_tokens(["other"], [])
        self.assertTrue(dlg.btn_add.isEnabled())
        self.assertTrue(dlg.lbl_error.isHidden())

    def test_inline_edit_duplicate_keeps_original(self) -> None:
        dlg = self.make_popover(active=("sample", "other"))
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        row = dlg.rule_rows()[0]
        row.text.clicked.emit()
        edit = row.inline_edit
        assert edit is not None
        edit.setText("other")
        edit.returnPressed.emit()
        self.assertEqual(applied, [])
        self.assertEqual(dlg.get_tokens()[0], ["sample", "other"])
        self.assertIn("이미 동일한 예외 규칙", dlg.lbl_error.text())

    def test_escape_cancels_inline_edit_without_emitting(self) -> None:
        dlg = self.make_popover()
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        dlg.show_clamped_at(QPoint(0, 0))
        row = dlg.rule_rows()[0]
        row.text.clicked.emit()
        event = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        )
        self.assertTrue(dlg.eventFilter(dlg, event))
        self.assertTrue(dlg.isVisible())
        self.assertEqual(applied, [])
        self.assertEqual(dlg.get_tokens()[0], ["sample"])

    def test_delete_button_removes_rule_immediately(self) -> None:
        dlg = self.make_popover(active=("sample", "other"))
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        row = dlg.rule_rows()[0]
        self.assertEqual(row.btn_delete.accessibleName(), "규칙 삭제")
        self.assertEqual(row.btn_delete.toolTip(), "규칙 삭제")
        row.btn_delete.click()
        self.assertEqual(applied[-1], (["other"], []))
        self.assertEqual(len(dlg.rule_rows()), 1)

    def test_tri_state_master_toggle(self) -> None:
        dlg = self.make_popover(active=("sample", "other"))
        self.assertEqual(dlg.list_strip.master_chip.text(), "모두 끄기")
        active_before = dlg.get_tokens()[0]
        dlg.list_strip.master_chip.click()
        self.assertEqual(dlg.get_tokens(), ([], list(active_before)))
        self.assertEqual(dlg.list_strip.master_chip.text(), "모두 켜기")
        self.assertEqual(dlg.list_strip.union_pill.text(), "0개 제외")
        dlg.list_strip.master_chip.click()
        self.assertEqual(dlg.get_tokens()[0], list(active_before))
        self.assertEqual(dlg.list_strip.master_chip.text(), "모두 끄기")

    def test_master_toggle_disabled_when_empty(self) -> None:
        dlg = self.make_popover(active=())
        self.assertFalse(dlg.list_strip.master_chip.isEnabled())
        self.assertEqual(dlg.list_strip.union_pill.text(), "0개 제외")

    def test_row_switch_toggle_emits(self) -> None:
        dlg = self.make_popover()
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        dlg.rule_rows()[0].switch.setChecked(False)
        self.assertEqual(applied[-1], ([], ["sample"]))

    def test_row_switch_is_horizontal_checkable_and_keyboard_focusable(self) -> None:
        """줄 스위치가 가로 트랙 위젯이고 키보드 포커스를 받아 Space로 전환되는지 검증"""
        dlg = self.make_popover()
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        switch = dlg.rule_rows()[0].switch
        self.assertTrue(switch.isCheckable())
        self.assertTrue(switch.isChecked())
        self.assertEqual(switch.accessibleName(), "예외 규칙 사용")
        self.assertEqual(switch.toolTip(), "예외 규칙 사용")
        self.assertEqual(switch.focusPolicy(), Qt.FocusPolicy.StrongFocus)
        self.assertGreater(switch.width(), switch.height())
        self.assertTrue(activate_and_focus(switch))
        self.assertEqual(dlg.get_tokens(), (["sample"], []))
        switch.setChecked(False)
        self.assertEqual(dlg.get_tokens(), ([], ["sample"]))
        self.assertTrue(wait_until(lambda: dlg.rule_rows()[0].switch.isVisible()))

    def test_clear_all_is_one_undoable_operation(self) -> None:
        """모두 삭제가 확인을 거쳐 한 번의 기록으로 동작하고 되돌리기 한 번에 켜짐 상태와 순서까지 복원하는지 검증"""
        dlg = self.make_popover(active=("a", "b"), disabled=("c",))
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        self.assertEqual(dlg.list_strip.btn_clear.accessibleName(), "모두 삭제")
        self.assertTrue(dlg.list_strip.btn_clear.isEnabled())
        with mock.patch.object(
            module.QMessageBox, "question", return_value=module.QMessageBox.StandardButton.Yes
        ) as asked:
            dlg.list_strip.btn_clear.click()
        asked.assert_called_once()
        self.assertEqual(asked.call_args.args[1], "예외 규칙 모두 삭제")
        self.assertIn("등록된 예외 규칙 3개를 모두 삭제할까요?", asked.call_args.args[2])
        self.assertIn("되돌리기(Ctrl+Z)로 복원할 수 있습니다.", asked.call_args.args[2])
        self.assertEqual(applied[-1], ([], []))
        self.assertEqual(dlg.rule_rows(), [])
        self.assertFalse(dlg.list_strip.btn_clear.isEnabled())
        self.assertTrue(dlg.list_strip.btn_undo.isEnabled())
        self.assertTrue(dlg.undo())
        self.assertEqual(dlg.get_tokens(), (["a", "b"], ["c"]))
        self.assertEqual([row.entry.token for row in dlg.rule_rows()], ["a", "b", "c"])
        self.assertEqual([row.switch.isChecked() for row in dlg.rule_rows()], [True, True, False])
        self.assertTrue(dlg.list_strip.btn_clear.isEnabled())
        self.assertTrue(dlg.redo())
        self.assertEqual(dlg.get_tokens(), ([], []))
        self.assertFalse(dlg.list_strip.btn_clear.isEnabled())

    def test_clear_button_uses_trash_icon(self) -> None:
        """모두 삭제 버튼이 헤더의 예외 규칙 버튼과 겹치지 않는 쓰레기통 아이콘을 쓰는지 검증"""
        dlg = self.make_popover(active=("a",))
        self.assertEqual(dlg.list_strip.btn_clear.property("iconName"), "trash")
        self.assertFalse(dlg.list_strip.btn_clear.icon().isNull())

    def test_clear_button_keeps_rules_when_confirmation_is_declined(self) -> None:
        """모두 삭제 확인에서 아니오를 고르면 규칙과 되돌리기 기록이 그대로인지 검증"""
        dlg = self.make_popover(active=("a", "b"), disabled=("c",))
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        with mock.patch.object(
            module.QMessageBox, "question", return_value=module.QMessageBox.StandardButton.No
        ):
            dlg.list_strip.btn_clear.click()
        self.assertEqual(applied, [])
        self.assertEqual(dlg.get_tokens(), (["a", "b"], ["c"]))
        self.assertEqual(len(dlg.rule_rows()), 3)
        self.assertFalse(dlg.list_strip.btn_undo.isEnabled())

    def test_clear_confirmation_reshows_popover_closed_by_modal(self) -> None:
        """확인 대화상자가 팝업을 닫아 버려도 삭제를 취소하면 같은 자리에 다시 띄우는지 검증"""
        dlg = self.make_popover(active=("a", "b"))
        dlg.show_clamped_at(QPoint(40, 40))
        _APP.processEvents()
        self.assertTrue(dlg.isVisible())
        origin = dlg.mapToGlobal(QPoint(0, 0))

        def closed_by_modal(*_args: object, **_kwargs: object) -> object:
            dlg.close()
            return module.QMessageBox.StandardButton.No

        with mock.patch.object(module.QMessageBox, "question", side_effect=closed_by_modal):
            dlg.list_strip.btn_clear.click()
        _APP.processEvents()
        self.assertTrue(dlg.isVisible())
        self.assertEqual(dlg.get_tokens(), (["a", "b"], []))
        self.assertEqual(dlg.mapToGlobal(QPoint(0, 0)), origin)

    def test_clear_all_ignored_when_empty_or_busy(self) -> None:
        dlg = self.make_popover(active=())
        self.assertFalse(dlg.clear_all())
        dlg = self.make_popover(active=("a",))
        dlg.set_busy(True)
        self.assertFalse(dlg.clear_all())
        self.assertEqual(dlg.get_tokens(), (["a"], []))


    def test_undo_redo_with_focused_empty_composer(self) -> None:
        dlg = self.make_popover(active=())
        dlg.show_clamped_at(QPoint(0, 0))
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        dlg.add_rule("sample")
        dlg.input_rule.clear()
        self.assertTrue(activate_and_focus(dlg.input_rule))
        event = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier
        )
        self.assertTrue(dlg.eventFilter(dlg.input_rule, event))
        self.assertEqual(applied[-1], ([], []))
        self.assertTrue(dlg.redo())
        self.assertEqual(applied[-1], (["sample"], []))

    def test_undo_redo_persist_across_reopen(self) -> None:
        dlg = self.make_popover(active=())
        dlg.add_rule("sample")
        dlg.close()
        self.assertEqual(dlg.get_tokens(), (["sample"], []))
        self.assertTrue(dlg.undo())
        self.assertEqual(dlg.get_tokens(), ([], []))
        self.assertTrue(dlg.redo())
        self.assertEqual(dlg.get_tokens(), (["sample"], []))

    def test_ctrl_z_ignored_when_composer_has_text(self) -> None:
        """입력에 글자가 있으면 규칙 되돌리기 대신 위젯 자체 되돌리기를 씀"""
        dlg = self.make_popover()
        dlg.show_clamped_at(QPoint(0, 0))
        dlg.add_rule("other")
        dlg.input_rule.setText("sam")
        dlg.input_rule.setFocus()
        tokens_before = dlg.get_tokens()
        event = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier
        )
        self.assertFalse(dlg.eventFilter(dlg.input_rule, event))
        self.assertEqual(dlg.get_tokens(), tokens_before)

    def test_ctrl_y_key_routes_to_rule_redo(self) -> None:
        dlg = self.make_popover(active=())
        dlg.show_clamped_at(QPoint(0, 0))
        dlg.add_rule("sample")
        dlg.undo()
        dlg.input_rule.clear()
        dlg.input_rule.setFocus()
        event = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier
        )
        self.assertTrue(dlg.eventFilter(dlg.input_rule, event))
        self.assertEqual(dlg.get_tokens(), (["sample"], []))

    def test_escape_closes_popover_when_not_editing(self) -> None:
        dlg = self.make_popover()
        dlg.show_clamped_at(QPoint(0, 0))
        self.assertTrue(dlg.isVisible())
        event = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        )
        self.assertTrue(dlg.eventFilter(dlg, event))
        _APP.processEvents()
        self.assertFalse(dlg.isVisible())

    def test_theme_switch_updates_popover_colors(self) -> None:
        dlg = self.make_popover()
        dlg.apply_theme(LIGHT_PALETTE)
        light_qss = dlg.styleSheet()
        self.assertIn(LIGHT_PALETTE.exception_accent, light_qss)
        self.assertIn(LIGHT_PALETTE.exception_soft, light_qss)
        dlg.apply_theme(DARK_PALETTE)
        dark_qss = dlg.styleSheet()
        self.assertIn(DARK_PALETTE.exception_accent, dark_qss)
        self.assertIn(DARK_PALETTE.exception_border, dark_qss)
        self.assertNotIn(LIGHT_PALETTE.exception_soft, dark_qss)

    def test_theme_palettes_define_required_accent_tokens(self) -> None:
        self.assertEqual(LIGHT_PALETTE.exception_accent, "#CD5C5C")
        self.assertEqual(LIGHT_PALETTE.exception_accent_hover, "#B84A4A")
        self.assertEqual(LIGHT_PALETTE.exception_soft, "#FDF2F2")
        self.assertEqual(LIGHT_PALETTE.exception_border, "#F2C9C9")
        self.assertEqual(LIGHT_PALETTE.exception_expr_fg, "#A94444")
        self.assertEqual(DARK_PALETTE.exception_accent, "#DC7676")
        self.assertEqual(DARK_PALETTE.exception_accent_hover, "#CD5C5C")
        self.assertEqual(DARK_PALETTE.exception_soft, "rgba(205, 92, 92, 43)")
        self.assertEqual(DARK_PALETTE.exception_border, "rgba(220, 118, 118, 87)")
        self.assertEqual(DARK_PALETTE.exception_expr_fg, "#E69595")

    def test_sync_tokens_refreshes_rows_without_emitting(self) -> None:
        dlg = self.make_popover()
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        dlg.sync_tokens(["new_a", "new_b"], ["off_c"])
        self.assertEqual(applied, [])
        self.assertEqual(
            [row.entry.token for row in dlg.rule_rows()], ["new_a", "new_b", "off_c"]
        )
        self.assertEqual(
            [row.switch.isChecked() for row in dlg.rule_rows()], [True, True, False]
        )

    def test_busy_blocks_input_and_toggles(self) -> None:
        dlg = self.make_popover(active=("sample",))
        dlg.set_busy(True)
        self.assertFalse(dlg.input_rule.isEnabled())
        self.assertFalse(dlg.list_strip.master_chip.isEnabled())
        self.assertFalse(dlg.undo())
        dlg.set_busy(False)
        self.assertTrue(dlg.input_rule.isEnabled())

    def test_busy_locks_rows_and_restores_current_state_on_unbusy(self) -> None:
        dlg = self.make_popover(active=("sample", "other"), disabled=("off",))
        dlg.input_rule.setText("v.duration < 10")
        dlg.set_busy(True)
        rows = dlg.rule_rows()
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertFalse(row.switch.isEnabled())
            self.assertFalse(row.text.isEnabled())
            self.assertFalse(row.btn_delete.isEnabled())
        self.assertFalse(dlg.input_rule.isEnabled())
        self.assertFalse(dlg.btn_add.isEnabled())
        self.assertFalse(dlg.list_strip.btn_clear.isEnabled())
        self.assertFalse(dlg.list_strip.master_chip.isEnabled())
        dlg.set_busy(False)
        for row in rows:
            self.assertTrue(row.switch.isEnabled())
            self.assertTrue(row.text.isEnabled())
            self.assertTrue(row.btn_delete.isEnabled())
        self.assertEqual([row.switch.isChecked() for row in rows], [True, True, False])
        self.assertEqual(
            [row.property("rowDisabled") for row in rows], ["false", "false", "true"]
        )
        self.assertTrue(dlg.input_rule.isEnabled())
        self.assertTrue(dlg.btn_add.isEnabled())
        self.assertTrue(dlg.list_strip.btn_clear.isEnabled())
        self.assertTrue(dlg.list_strip.master_chip.isEnabled())

    def test_busy_blocks_direct_row_signals_and_public_mutations(self) -> None:
        dlg = self.make_popover(active=("sample", "other"))
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        self.assertTrue(dlg.add_rule("third"))
        self.assertTrue(dlg.undo())
        applied.clear()
        tokens_before = dlg.get_tokens()
        dlg.set_busy(True)
        row = dlg.rule_rows()[0]
        row.switch.setChecked(False)
        row.text.clicked.emit()
        row.btn_delete.click()
        row.toggled.emit(0, False)
        row.edit_requested.emit(0)
        row.delete_requested.emit(0)
        dlg._on_row_toggled(0, False)
        dlg._on_row_delete(0)
        dlg._on_row_edit_requested(0)
        dlg._on_row_edit_committed(0, "changed")
        dlg._apply_row_edit(0, "changed")
        self.assertFalse(dlg.add_rule("fourth"))
        self.assertFalse(dlg.remove_rule(0))
        self.assertFalse(dlg.clear_all())
        dlg.set_all_enabled(False)
        self.assertFalse(dlg.undo())
        self.assertFalse(dlg.redo())
        self.assertEqual(dlg.get_tokens(), tokens_before)
        self.assertEqual(len(dlg.rule_rows()), 2)
        self.assertFalse(any(row.is_editing for row in dlg.rule_rows()))
        self.assertEqual(applied, [])

    def test_busy_cancels_open_inline_edit_without_emitting(self) -> None:
        dlg = self.make_popover(active=("sample", "other"))
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        row = dlg.rule_rows()[0]
        row.text.clicked.emit()
        self.assertTrue(row.is_editing)
        edit = row.inline_edit
        assert edit is not None
        edit.setText("changed")
        dlg.set_busy(True)
        self.assertFalse(dlg.rule_rows()[0].is_editing)
        self.assertEqual(dlg.get_tokens(), (["sample", "other"], []))
        edit.returnPressed.emit()
        self.assertEqual(applied, [])
        self.assertEqual(dlg.get_tokens(), (["sample", "other"], []))
        dlg.set_busy(False)
        self.assertFalse(dlg.rule_rows()[0].text.isHidden())

    def test_rows_rebuilt_while_busy_stay_locked(self) -> None:
        dlg = self.make_popover(active=("sample",))
        dlg.set_busy(True)
        dlg.sync_tokens(["new_a"], ["new_b"])
        rows = dlg.rule_rows()
        self.assertEqual([row.entry.token for row in rows], ["new_a", "new_b"])
        for row in rows:
            self.assertFalse(row.switch.isEnabled())
            self.assertFalse(row.text.isEnabled())
            self.assertFalse(row.btn_delete.isEnabled())
        dlg.set_busy(False)
        self.assertTrue(all(row.switch.isEnabled() for row in rows))
        self.assertEqual([row.switch.isChecked() for row in rows], [True, False])

    def test_helper_strip_lives_in_composer_with_four_tabs(self) -> None:
        dlg = self.make_popover()
        self.assertEqual(dlg.helper_strip.tab_labels(), ["예시", "속성", "메서드", "함수"])
        self.assertEqual(dlg.helper_strip.active_tab, TAB_EXAMPLES)
        self.assertEqual(len(dlg.helper_strip.chip_texts()), 10)
        for tab in (TAB_ATTRIBUTES, TAB_METHODS, TAB_FUNCTIONS, TAB_EXAMPLES):
            dlg.helper_strip.tab_button(tab).click()
            self.assertEqual(dlg.helper_strip.active_tab, tab)
            self.assertTrue(dlg.helper_strip.chip_texts())

    def test_helper_example_fills_composer_and_enables_add(self) -> None:
        dlg = self.make_popover(active=())
        dlg.show_clamped_at(QPoint(0, 0))
        chip = next(
            chip for chip in dlg.helper_strip.chips() if chip.text() == "10초 미만"
        )
        chip.click()
        self.assertEqual(dlg.input_rule.text(), "v.duration < 10")
        self.assertTrue(dlg.btn_add.isEnabled())
        self.assertEqual(dlg.match_pill.text(), "2개 매칭")

    def test_typing_v_dot_opens_completer_and_escape_keeps_popover(self) -> None:
        dlg = self.make_popover(active=())
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        dlg.input_rule.setText("v.")
        dlg.input_rule.setCursorPosition(2)
        self.assertTrue(wait_until(lambda: dlg.completer.is_open))
        event = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        )
        self.assertTrue(dlg.eventFilter(dlg, event))
        self.assertFalse(dlg.completer.is_open)
        self.assertTrue(dlg.isVisible())

    def test_completer_does_not_overlap_input_and_stays_inside_popover(self) -> None:
        """규칙이 없거나 둘인 팝오버에서 자동완성 목록이 입력 칸과 겹치지 않고 팝오버 안에 머무는지 검증"""
        for active in ((), ("sample", "v.duration < 10")):
            with self.subTest(active=active):
                dlg = self.make_popover(active=active)
                dlg.show_clamped_at(QPoint(0, 0))
                _APP.processEvents()
                dlg.input_rule.setText("v.")
                dlg.input_rule.setCursorPosition(2)
                completer = dlg.completer
                self.assertTrue(wait_until(lambda c=completer: c.is_open))
                _APP.processEvents()

                popup = completer.popup
                popup_rect = QRect(popup.mapTo(dlg, QPoint(0, 0)), popup.size())
                edit_rect = QRect(dlg.input_rule.mapTo(dlg, QPoint(0, 0)), dlg.input_rule.size())
                self.assertFalse(popup_rect.intersects(edit_rect))
                self.assertTrue(dlg.rect().contains(popup_rect))

    def test_completer_tab_acceptance_does_not_add_rule(self) -> None:
        dlg = self.make_popover(active=())
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        dlg.input_rule.setText("v.fil")
        dlg.input_rule.setCursorPosition(5)
        self.assertTrue(wait_until(lambda: dlg.completer.is_open))
        self.assertTrue(
            dlg.completer.eventFilter(
                dlg.input_rule,
                QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier
                ),
            )
        )
        self.assertEqual(dlg.input_rule.text(), "v.filename")
        self.assertEqual(applied, [])

    def test_acceptance_enter_keeps_popover_open(self) -> None:
        dlg = self.make_popover(active=())
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        dlg.input_rule.setText("v.")
        dlg.input_rule.setCursorPosition(2)
        self.assertTrue(wait_until(lambda: dlg.completer.is_open))
        self.assertTrue(
            dlg.completer.eventFilter(
                dlg.input_rule,
                QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier
                ),
            )
        )
        self.assertTrue(dlg.isVisible())
        self.assertEqual(dlg.input_rule.text(), "v.aspect_ratio")
    def _assert_matches_reopened(self, dlg: ExceptionRulesDialog, host: QWidget) -> None:
        """지금 목록으로 다시 연 팝오버의 높이와 목록 높이를 기준으로 삼음"""
        rows = dlg.rule_rows()
        reference = ExceptionRulesDialog(
            [row.entry.token for row in rows],
            [row.entry.token for row in rows if not row.entry.enabled],
            parent=host,
            videos=make_videos(),
        )
        self.addCleanup(reference.close)
        reference.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        self.assertEqual(dlg.scroll_area.height(), reference.scroll_area.height())
        self.assertEqual(dlg.height(), reference.height())

    def _make_host(self, width: int = 900, height: int = 700) -> QWidget:
        """앵커로 쓰는 호스트 창을 띄우고 테스트 뒤 정리"""
        host = QWidget()
        host.setGeometry(100, 100, width, height)
        host.show()
        self.addCleanup(host.deleteLater)
        _APP.processEvents()
        return host

    def test_adding_rules_grows_the_open_popover_like_reopening(self) -> None:
        """규칙 0개로 연 팝오버에서 11개를 더하면 닫았다 열지 않아도 높이가 늘어나는지 검증"""
        host = self._make_host()
        dlg = ExceptionRulesDialog([], [], parent=host, videos=make_videos())
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        initial_height = dlg.height()
        for index in range(11):
            self.assertTrue(dlg.add_rule(f"rule{index}"))
        _APP.processEvents()
        self.assertGreater(dlg.height(), initial_height)
        self.assertGreater(dlg.scroll_area.height(), module._MIN_LIST_HEIGHT_PX)
        self._assert_matches_reopened(dlg, host)

    def test_removing_clearing_undo_and_redo_resize_the_open_popover(self) -> None:
        """표시 중 규칙 삭제, 모두 삭제, 되돌리기, 다시 실행이 높이에 바로 반영되는지 검증"""
        host = self._make_host()
        dlg = ExceptionRulesDialog(
            [f"rule{index}" for index in range(11)], [], parent=host, videos=make_videos()
        )
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        full_height = dlg.height()
        self.assertGreater(dlg.scroll_area.height(), module._MIN_LIST_HEIGHT_PX)

        self.assertTrue(dlg.remove_rule(10))
        _APP.processEvents()
        self.assertLess(dlg.height(), full_height)
        self._assert_matches_reopened(dlg, host)

        smaller = dlg.height()
        self.assertTrue(dlg.clear_all())
        _APP.processEvents()
        self.assertLess(dlg.height(), smaller)
        self._assert_matches_reopened(dlg, host)

        self.assertTrue(dlg.undo())
        _APP.processEvents()
        self.assertEqual(dlg.height(), smaller)
        self._assert_matches_reopened(dlg, host)

        self.assertTrue(dlg.redo())
        _APP.processEvents()
        self.assertLess(dlg.height(), smaller)
        self._assert_matches_reopened(dlg, host)

        self.assertTrue(dlg.undo())
        self.assertTrue(dlg.undo())
        _APP.processEvents()
        self.assertEqual(dlg.height(), full_height)
        self._assert_matches_reopened(dlg, host)

    def test_row_edit_commit_resizes_the_open_popover(self) -> None:
        """인라인 편집 확정이 오류 안내를 띄우면 표시 중 팝오버 높이가 따라 바뀌는지 검증"""
        host = self._make_host()
        dlg = ExceptionRulesDialog(["sample", "other"], [], parent=host, videos=make_videos())
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        clean_height = dlg.height()
        self.assertTrue(dlg.lbl_error.isHidden())

        dlg._on_row_edit_committed(0, "other")
        _APP.processEvents()
        self.assertEqual(dlg.get_tokens()[0], ["sample", "other"])
        self.assertFalse(dlg.lbl_error.isHidden())
        self.assertGreater(dlg.height(), clean_height)
        self.assertTrue(dlg.input_rule.isVisible())
        self.assertEqual(self._outside_host(dlg, host), 0)

        dlg._on_row_edit_committed(0, "sample_renamed")
        _APP.processEvents()
        self.assertEqual(dlg.get_tokens()[0], ["sample_renamed", "other"])
        self.assertEqual(dlg.height(), clean_height)

    def test_sync_tokens_resizes_the_open_popover(self) -> None:
        """외부 동기화로 목록이 늘거나 줄면 표시 중 높이가 다시 맞춰지는지 검증"""
        host = self._make_host()
        dlg = ExceptionRulesDialog([], [], parent=host, videos=make_videos())
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        initial_height = dlg.height()
        dlg.sync_tokens([f"rule{index}" for index in range(11)], [])
        _APP.processEvents()
        self.assertGreater(dlg.height(), initial_height)
        self._assert_matches_reopened(dlg, host)

        grown = dlg.height()
        dlg.sync_tokens([], [])
        _APP.processEvents()
        self.assertLess(dlg.height(), grown)
        self._assert_matches_reopened(dlg, host)

    def test_error_label_toggles_bounds_without_clipping_controls(self) -> None:
        """오류 안내가 나타나고 사라질 때 표시 중 팝오버 높이가 따라 바뀌는지 검증"""
        host = self._make_host()
        dlg = ExceptionRulesDialog(["sample"], [], parent=host, videos=make_videos())
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        clean_height = dlg.height()
        self.assertTrue(dlg.lbl_error.isHidden())

        dlg._show_error("예외 규칙 오류: " + "아주 긴 오류 문구입니다. " * 4)
        _APP.processEvents()
        self.assertFalse(dlg.lbl_error.isHidden())
        self.assertGreater(dlg.height(), clean_height)
        self.assertTrue(dlg.input_rule.isVisible())
        self.assertTrue(dlg.btn_add.isVisible())
        error_bottom = dlg.lbl_error.mapTo(dlg, dlg.lbl_error.rect().bottomLeft()).y()
        self.assertLessEqual(error_bottom, dlg.height())
        self.assertEqual(self._outside_host(dlg, host), 0)

        dlg._show_error("")
        _APP.processEvents()
        self.assertTrue(dlg.lbl_error.isHidden())
        self.assertEqual(dlg.height(), clean_height)
        self.assertTrue(dlg.input_rule.isVisible())

    def test_helper_tab_switch_on_visible_popover_keeps_full_helper_height(self) -> None:
        """표시 중 도우미 탭을 바꾸면 칩 줄이 35px로 접히지 않고 탭과 칩이 모두 보이는지 검증"""
        host = self._make_host()
        dlg = ExceptionRulesDialog(["sample"], [], parent=host, videos=make_videos())
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        for tab in (TAB_ATTRIBUTES, TAB_METHODS, TAB_FUNCTIONS, TAB_EXAMPLES):
            with self.subTest(tab=tab):
                dlg.helper_strip.tab_button(tab).click()
                _APP.processEvents()
                self.assertTrue(dlg.isVisible())
                scrollbar = dlg._helper_scroll.verticalScrollBar()
                self.assertIsNotNone(scrollbar)
                assert scrollbar is not None
                self.assertFalse(scrollbar.isVisible())
                helper_layout = dlg.helper_strip.layout()
                assert helper_layout is not None
                needed = helper_layout.totalHeightForWidth(
                    dlg._helper_scroll.contentsRect().width()
                )
                self.assertGreaterEqual(dlg._helper_scroll.height(), needed)
                self.assertGreater(
                    dlg._helper_scroll.height(),
                    dlg.helper_strip.tab_button(TAB_ATTRIBUTES).sizeHint().height(),
                )
                for button in (
                    dlg.helper_strip.tab_button(key)
                    for key in (TAB_EXAMPLES, TAB_ATTRIBUTES, TAB_METHODS, TAB_FUNCTIONS)
                ):
                    self.assertTrue(button.isVisible())
                    bottom = button.mapTo(dlg._helper_scroll, button.rect().bottomLeft()).y()
                    self.assertLessEqual(bottom, dlg._helper_scroll.height())
                for chip in dlg.helper_strip.chips():
                    self.assertTrue(chip.isVisible())
                    bottom = chip.mapTo(dlg._helper_scroll, chip.rect().bottomLeft()).y()
                    self.assertLessEqual(bottom, dlg._helper_scroll.height())
                self.assertEqual(self._outside_host(dlg, host), 0)

    def test_rule_change_recomputes_bounds_once_per_cycle(self) -> None:
        """규칙 한 번 변경에서 팝오버 경계를 두 번 다시 잡지 않는지 검증

        - 다시 그리기와 입력 상태 갱신이 각각 경계를 요청하므로 묶지 않으면 한 번에 두 번 잡음
        """
        host = self._make_host()
        dlg = ExceptionRulesDialog([], [], parent=host, videos=make_videos())
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        calls: list[int] = []
        original = dlg._update_bounds

        def counted() -> None:
            calls.append(1)
            original()

        dlg._update_bounds = counted
        dlg.add_rule("v.duration < 10")
        _APP.processEvents()
        self.assertEqual(len(calls), 1)

        calls.clear()
        dlg._on_row_edit_committed(0, "other")
        _APP.processEvents()
        self.assertEqual(len(calls), 1)

    def test_short_host_clamps_the_grown_list_and_keeps_input_usable(self) -> None:
        """낮은 창에서 규칙을 더해도 목록이 창 안쪽으로 잘리고 입력 칸을 계속 쓸 수 있는지 검증"""
        host = self._make_host(900, 420)
        dlg = ExceptionRulesDialog([], [], parent=host, videos=make_videos())
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        initial_height = dlg.height()
        for index in range(11):
            self.assertTrue(dlg.add_rule(f"rule{index}"))
        self.assertTrue(
            wait_until(
                lambda: dlg.height() > initial_height
                and dlg.height() <= host.height()
                and self._outside_host(dlg, host) == 0
            )
        )
        self.assertGreater(dlg.height(), initial_height)
        self.assertLessEqual(dlg.height(), host.height())
        self.assertLessEqual(dlg.scroll_area.height(), module._LIST_MAX_HEIGHT_PX)
        self.assertGreaterEqual(dlg.scroll_area.height(), module._MIN_LIST_HEIGHT_PX)
        self.assertEqual(self._outside_host(dlg, host), 0)
        self.assertTrue(dlg.input_rule.isVisible())
        self.assertTrue(dlg.btn_add.isVisible())
        self.assertTrue(dlg.list_strip.master_chip.isVisible())
        self.assertTrue(activate_and_focus(dlg.input_rule))
        self.assertEqual(dlg.input_rule.text(), "")

    def test_consecutive_shrinks_reduce_the_list_height(self) -> None:
        """한 번 재배치에 목록이 줄어든 뒤 더 줄이면 남은 높이로 한 번 더 줄어드는지 검증

        - 목록이 상한보다 길어야(`_LIST_MAX_HEIGHT_PX`) 줄어드는 차이를 볼 수 있으므로 규칙을 많이 둠
        """
        dlg = self.make_popover(active=tuple(f"rule{index}" for index in range(12)))
        dlg.show()
        _APP.processEvents()
        self.assertGreater(dlg.scroll_area.height(), module._MIN_LIST_HEIGHT_PX * 2)
        dlg._fit_height(module._NO_LIST_LIMIT_PX)
        full_height = dlg.height()
        dlg._fit_height(full_height - 40)
        _APP.processEvents()
        first = dlg.scroll_area.height()
        self.assertLess(first, module._LIST_MAX_HEIGHT_PX)
        self.assertLessEqual(dlg.height(), full_height - 40)
        dlg._fit_height(dlg._fixed_height() + module._MIN_LIST_HEIGHT_PX)
        _APP.processEvents()
        self.assertLess(dlg.scroll_area.height(), first)
        self.assertGreaterEqual(dlg.scroll_area.height(), module._MIN_LIST_HEIGHT_PX)
        self.assertLess(dlg.height(), full_height - 40)
        dlg._fit_height(full_height)
        _APP.processEvents()
        self.assertEqual(dlg.height(), full_height)
        self.assertTrue(dlg.input_rule.isVisible())
        self.assertTrue(dlg.btn_add.isVisible())
        self.assertTrue(dlg.list_strip.master_chip.isVisible())
        self.assertEqual(len(dlg.rule_rows()), 12)

    def test_tight_host_window_keeps_the_popover_inside_it(self) -> None:
        """호스트 창이 낮으면 앵커를 따라갈 때 창 안쪽 높이로 팝업을 줄이고, 창이 높아지면 다시 펼치는지 검증"""
        host = QWidget()
        host.setGeometry(100, 100, 900, 420)
        host.show()
        self.addCleanup(host.deleteLater)
        _APP.processEvents()
        dlg = ExceptionRulesDialog(
            [f"rule{index}" for index in range(12)],
            [],
            parent=host,
            videos=make_videos(),
        )
        self.addCleanup(dlg.close)
        full_height = dlg.sizeHint().height()
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        self.assertTrue(wait_until(lambda: dlg.height() <= host.height()))
        self.assertLessEqual(dlg.height(), host.height())
        self.assertLess(dlg.scroll_area.height(), module._LIST_MAX_HEIGHT_PX)
        self.assertLess(dlg.height(), full_height)
        self.assertTrue(dlg.input_rule.isVisible())
        self.assertTrue(dlg.list_strip.btn_undo.isVisible())
        clamped_height = dlg.height()
        host.resize(900, 900)
        _APP.processEvents()
        dlg._update_bounds()
        self.assertGreater(dlg.height(), clamped_height)
        self.assertGreater(dlg.scroll_area.height(), clamped_height - full_height + module._LIST_MAX_HEIGHT_PX)
        dlg._fit_height(10)
        self.assertLessEqual(dlg.height(), host.height())
        self.assertEqual(dlg.scroll_area.height(), 0)
        self.assertTrue(dlg.input_rule.isVisible())
        self.assertTrue(dlg.list_strip.btn_undo.isVisible())

    def test_helper_tabs_stay_inside_a_short_host(self) -> None:
        host = QWidget()
        host.setGeometry(100, 100, 650, 300)
        host.show()
        self.addCleanup(host.deleteLater)
        _APP.processEvents()
        dlg = ExceptionRulesDialog(
            [f"rule{index}" for index in range(12)], [], parent=host, videos=make_videos()
        )
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        for tab in (TAB_ATTRIBUTES, TAB_METHODS, TAB_FUNCTIONS, TAB_EXAMPLES):
            with self.subTest(tab=tab):
                dlg.helper_strip.tab_button(tab).click()
                _APP.processEvents()
                self.assertTrue(dlg.isVisible())
                self.assertEqual(self._outside_host(dlg, host), 0)

    def test_tiny_host_window_opens_without_recursion(self) -> None:
        """낮은 창에서도 재귀 없이 팝오버를 창 안에 열어 조작부가 보이는지 검증

        - 크기 변경 이벤트에서 다시 맞추면 목록 상한이 늘었다 줄었다 반복하며 프로세스가 죽었음
        """
        host = QWidget()
        host.setGeometry(100, 100, 900, 300)
        host.show()
        self.addCleanup(host.deleteLater)
        _APP.processEvents()
        dlg = ExceptionRulesDialog(
            [f"rule{index}" for index in range(12)], [], parent=host, videos=make_videos()
        )
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        self.assertTrue(dlg.isVisible())
        self.assertGreater(dlg.scroll_area.height(), 0)
        self.assertLessEqual(dlg.scroll_area.height(), module._MIN_LIST_HEIGHT_PX)
        self.assertEqual(self._outside_host(dlg, host), 0)
        self.assertTrue(dlg.input_rule.isVisible())
        self.assertTrue(dlg.btn_add.isVisible())
        self.assertTrue(dlg.list_strip.master_chip.isVisible())
        self.assertEqual(len(dlg.rule_rows()), 12)

    def test_host_shrink_and_grow_keep_the_popover_inside_without_recursion(self) -> None:
        """호스트 창 900x420에서 900x300으로 줄였다가 다시 키워도 재귀 없이 경계에 맞추는지 검증

        - 창 안쪽 높이가 팝업 최소 높이보다 낮으면 목록을 최소 높이까지만 줄이고, 남는 차이만큼만 창 밖으로 남음
        """
        host = QWidget()
        host.setGeometry(100, 100, 900, 420)
        host.show()
        self.addCleanup(host.deleteLater)
        _APP.processEvents()
        dlg = ExceptionRulesDialog(
            [f"rule{index}" for index in range(12)], [], parent=host, videos=make_videos()
        )
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(20, 60)))
        self.assertTrue(
            wait_until(lambda: self._outside_host(dlg, host) == 0 and dlg.height() <= host.height())
        )
        self.assertEqual(self._outside_host(dlg, host), 0)
        self.assertLessEqual(dlg.height(), host.height())

        host.resize(900, 300)

        def shrunk_to_the_tight_host() -> bool:
            if self._outside_host(dlg, host) != 0:
                return False
            scroll = dlg.scroll_area.height()
            return 0 < scroll <= module._MIN_LIST_HEIGHT_PX

        self.assertTrue(wait_until(shrunk_to_the_tight_host))
        self.assertGreater(dlg.scroll_area.height(), 0)
        self.assertLessEqual(dlg.scroll_area.height(), module._MIN_LIST_HEIGHT_PX)
        self.assertEqual(self._outside_host(dlg, host), 0)
        shrunk = dlg.height()

        host.resize(900, 900)

        def grown_back() -> bool:
            if self._outside_host(dlg, host) != 0:
                return False
            return dlg.height() > shrunk and dlg.height() == dlg.sizeHint().height()

        self.assertTrue(wait_until(grown_back))
        self.assertGreater(dlg.height(), shrunk)
        self.assertEqual(dlg.height(), dlg.sizeHint().height())
        self.assertLessEqual(dlg.height(), host.height())
        self.assertEqual(self._outside_host(dlg, host), 0)
        self.assertTrue(dlg.input_rule.isVisible())
        self.assertTrue(dlg.list_strip.btn_undo.isVisible())
        self.assertEqual(len(dlg.rule_rows()), 12)

    def test_switching_rows_commits_draft_and_keeps_single_editor(self) -> None:
        """한 줄을 편집하다 다른 줄을 누르면 기존 초안이 확정되고 새 줄만 편집되는지 검증

        - 실제 마우스 클릭과 키 입력으로 확인해 새 줄의 입력 칸이 글자를 받는지 봄
        """
        dlg = self.make_popover(active=("sample", "other"))
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        first = dlg.rule_rows()[0]
        _send_mouse_click(first.text, Qt.MouseButton.LeftButton)
        _APP.processEvents()
        edit = first.inline_edit
        assert edit is not None
        _send_key_clicks(edit, "_x")
        self.assertEqual(edit.text(), "_x")
        _send_mouse_click(dlg.rule_rows()[1].text, Qt.MouseButton.LeftButton)
        _APP.processEvents()
        self.assertEqual(dlg.get_tokens()[0], ["_x", "other"])
        rows = dlg.rule_rows()
        self.assertEqual([row.is_editing for row in rows], [False, True])
        new_edit = rows[1].inline_edit
        assert new_edit is not None
        self.assertEqual(new_edit.text(), "other")
        self.assertTrue(new_edit.hasFocus())
        self.assertEqual(len([row for row in rows if row.inline_edit is not None]), 1)
        _send_key_clicks(new_edit, "_y")
        self.assertEqual(new_edit.text(), "_y")

    def test_switching_rows_with_invalid_draft_keeps_original_rule(self) -> None:
        """잘못된 초안을 둔 채 다른 줄을 누르면 검증으로 원래 규칙을 유지하고 새 줄만 편집하는지 검증"""
        dlg = self.make_popover(active=("sample", "other"))
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        first = dlg.rule_rows()[0]
        _send_mouse_click(first.text, Qt.MouseButton.LeftButton)
        _APP.processEvents()
        edit = first.inline_edit
        assert edit is not None
        edit.setText("other")
        # - 마우스로 포커스를 옮기기 전에도 열려 있던 초안을 확정해야 함
        dlg.rule_rows()[1].text.clicked.emit()
        _APP.processEvents()
        self.assertEqual(dlg.get_tokens()[0], ["sample", "other"])
        self.assertIn("이미 동일한 예외 규칙", dlg.lbl_error.text())
        rows = dlg.rule_rows()
        self.assertEqual([row.is_editing for row in rows], [False, True])
        self.assertEqual(len([row for row in rows if row.inline_edit is not None]), 1)
        new_edit = rows[1].inline_edit
        assert new_edit is not None
        self.assertTrue(new_edit.hasFocus())

    def test_clicking_same_row_keeps_the_open_editor(self) -> None:
        """같은 줄을 다시 눌러도 입력 칸이 새로 생기지 않고 초안이 유지되는지 검증"""
        dlg = self.make_popover(active=("sample",))
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        row = dlg.rule_rows()[0]
        row.text.clicked.emit()
        _APP.processEvents()
        edit = row.inline_edit
        assert edit is not None
        edit.setText("draft")
        dlg.rule_rows()[0].text.clicked.emit()
        _APP.processEvents()
        self.assertEqual(dlg.rule_rows()[0].inline_edit, edit)
        self.assertEqual(edit.text(), "draft")
        self.assertTrue(edit.hasFocus())
        self.assertEqual(dlg.get_tokens()[0], ["sample"])

    def test_escape_after_switching_rows_cancels_only_the_new_editor(self) -> None:
        """줄을 바꾼 뒤 Esc를 누르면 새 줄 편집만 취소되고 확정한 초안은 남는지 검증

        - 새 줄 입력 칸의 포커스는 마우스 처리 뒤 예약 호출로 잡히므로 키 입력 전에 조건을 기다림
        """
        dlg = self.make_popover(active=("sample", "other"))
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        _send_mouse_click(dlg.rule_rows()[0].text, Qt.MouseButton.LeftButton)
        _APP.processEvents()
        first_edit = dlg.rule_rows()[0].inline_edit
        assert first_edit is not None
        first_edit.setText("sample_x")
        _send_mouse_click(dlg.rule_rows()[1].text, Qt.MouseButton.LeftButton)
        _APP.processEvents()
        second_edit = dlg.rule_rows()[1].inline_edit
        assert second_edit is not None
        self.assertTrue(wait_until(second_edit.hasFocus))
        _send_key_clicks(second_edit, "_y")
        self.assertEqual(second_edit.text(), "_y")
        event = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        )
        self.assertTrue(dlg.eventFilter(dlg, event))
        self.assertTrue(dlg.isVisible())
        self.assertEqual(dlg.get_tokens()[0], ["sample_x", "other"])
        self.assertEqual([row.is_editing for row in dlg.rule_rows()], [False, False])

    def test_delete_then_click_row_opens_fresh_editor(self) -> None:
        """편집 중인 줄을 지운 뒤 남은 줄을 누르면 새 편집이 한 번만 열리는지 검증"""
        dlg = self.make_popover(active=("sample", "other"))
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        _send_mouse_click(dlg.rule_rows()[0].text, Qt.MouseButton.LeftButton)
        _APP.processEvents()
        dlg.rule_rows()[0].btn_delete.click()
        self.assertEqual(dlg.get_tokens()[0], ["other"])
        _send_mouse_click(dlg.rule_rows()[0].text, Qt.MouseButton.LeftButton)
        _APP.processEvents()
        rows = dlg.rule_rows()
        self.assertEqual([row.is_editing for row in rows], [True])
        edit = rows[0].inline_edit
        assert edit is not None
        self.assertTrue(edit.hasFocus())

    def test_list_shows_more_rows_before_scrolling(self) -> None:
        """규칙이 많을 때 목록이 스크롤 전에 여러 줄을 보여 주도록 상한을 넉넉히 두는지 검증"""
        dlg = self.make_popover(active=tuple(f"rule{index}" for index in range(30)))
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        self.assertGreaterEqual(dlg.scroll_area.height(), module._MIN_LIST_HEIGHT_PX)
        self.assertLessEqual(dlg.scroll_area.height(), module._LIST_MAX_HEIGHT_PX)
        row_height = dlg.rule_rows()[0].sizeHint().height()
        self.assertGreaterEqual(dlg.scroll_area.height() // row_height, 8)
        scrollbar = dlg.scroll_area.verticalScrollBar()
        self.assertIsNotNone(scrollbar)
        assert scrollbar is not None
        self.assertTrue(scrollbar.isVisible())
        self.assertGreater(dlg._rows_host.sizeHint().height(), dlg.scroll_area.height())

    def test_narrow_host_keeps_the_popover_inside_the_window_width(self) -> None:
        """호스트 창이 기본 폭보다 좁으면 팝오버 폭도 줄여 창 밖으로 넘지 않는지 검증"""
        host = QWidget()
        host.setGeometry(100, 100, 300, 600)
        host.show()
        self.addCleanup(host.deleteLater)
        _APP.processEvents()
        dlg = ExceptionRulesDialog(["long_rule_" * 14, "b"], ["c"], parent=host, videos=make_videos())
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(10, 40)))
        self.assertTrue(wait_until(lambda: dlg.width() < 520 and dlg.width() <= host.width()))
        self.assertLess(dlg.width(), 520)
        self.assertLessEqual(dlg.width(), host.width())
        host_right = host.mapToGlobal(QPoint(host.width() - 1, 0)).x()
        self.assertTrue(wait_until(lambda: dlg.mapToGlobal(QPoint(dlg.width() - 1, 0)).x() <= host_right))
        right = dlg.mapToGlobal(QPoint(dlg.width() - 1, 0)).x()
        self.assertLessEqual(right, host_right)
        self.assertEqual(dlg.input_rule.width() > 0, True)
        self.assertTrue(dlg.list_strip.btn_clear.isVisible())
        row = dlg.rule_rows()[0]
        self.assertTrue(row.switch.isVisible())
        viewport = dlg.scroll_area.viewport()
        assert viewport is not None
        delete_right = row.btn_delete.mapToGlobal(QPoint(row.btn_delete.width() - 1, 0)).x()
        viewport_right = viewport.mapToGlobal(QPoint(viewport.width() - 1, 0)).x()
        self.assertLessEqual(delete_right, viewport_right)

    def _outside_host(self, dlg: ExceptionRulesDialog, host: QWidget) -> int:
        """팝오버가 호스트 창 안쪽 아래 끝을 넘은 픽셀 수. 넘지 않으면 0"""
        bottom = dlg.mapToGlobal(QPoint(0, dlg.height() - 1)).y()
        host_bottom = host.mapToGlobal(QPoint(0, host.height() - 1)).y()
        return max(0, bottom - host_bottom)

    def test_outside_press_closes_popover(self) -> None:
        """규칙 조작을 추가한 뒤에도 팝업 바깥 클릭 처리로 닫히는지 검증

        - 이 팝업은 Qt Popup 창이라 실제 바깥 클릭은 Qt가 먼저 닫으므로, 공용 기반의 바깥 클릭 처리를 직접 확인함
        """
        dlg = self.make_popover(active=("sample", "other"))
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(1, 1),
            QPointF(6000, 6000),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        with (
            mock.patch.object(popup_module.QApplication, "widgetAt", return_value=None),
            mock.patch.object(dlg, "_has_active_child_popup", return_value=False),
        ):
            consumed = dlg.eventFilter(dlg, press)
        _APP.processEvents()
        self.assertFalse(consumed)
        self.assertFalse(dlg.isVisible())

    def test_dismissal_still_works_after_the_clamp(self) -> None:
        dlg = self.make_popover(active=("sample",))
        dlg.show()
        dlg._fit_height(dlg._fixed_height() + module._MIN_LIST_HEIGHT_PX)
        _APP.processEvents()
        self.assertTrue(dlg.isVisible())
        escape = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        self.assertTrue(dlg.eventFilter(dlg, escape))
        self.assertFalse(dlg.isVisible())

    def test_case_insensitive_duplicates_are_rejected_in_input_and_inline_edit(self) -> None:
        """대소문자만 다른 규칙을 입력이나 인라인 편집으로 추가하면 거절되는지 검증"""
        dlg = self.make_popover(active=("Sample", "BETA"), disabled=("gamma",))
        for text in ("sample", "beta", "GAMMA"):
            with self.subTest(text=text):
                dlg.input_rule.setText(text)
                self.assertFalse(dlg.btn_add.isEnabled())
                self.assertIn(f"'{text}'", dlg.lbl_error.text())
        dlg.input_rule.setText("delta")
        self.assertTrue(dlg.btn_add.isEnabled())
        self.assertTrue(dlg.lbl_error.isHidden())

        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        row = dlg.rule_rows()[0]
        row.text.clicked.emit()
        edit = row.inline_edit
        assert edit is not None
        edit.setText("BETA")
        edit.returnPressed.emit()
        self.assertEqual(applied, [])
        self.assertEqual(dlg.get_tokens(), (["Sample", "BETA"], ["gamma"]))
        self.assertIn("'BETA'", dlg.lbl_error.text())

    def test_native_text_undo_keeps_rules_untouched(self) -> None:
        """입력에 글자가 있으면 Ctrl+Z가 위젯 텍스트만 되돌리고 규칙은 그대로인지 실제 입력으로 검증"""
        dlg = self.make_popover(active=())
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        self.assertTrue(dlg.add_rule("other"))
        self.assertTrue(activate_and_focus(dlg.input_rule))
        _send_key_clicks(dlg.input_rule, "sam")
        self.assertEqual(dlg.input_rule.text(), "sam")
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        _send_key_click(dlg.input_rule, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        release_key(dlg.input_rule, Qt.Key.Key_Control)
        self.assertEqual(dlg.input_rule.text(), "")
        self.assertEqual(applied, [])
        self.assertEqual(dlg.get_tokens(), (["other"], []))

    def test_undo_after_external_sync_returns_to_pre_edit_snapshot(self) -> None:
        """외부 동기화는 기록을 남기지 않고, 그 뒤 undo가 마지막 편집 직전으로, redo가 동기화 목록으로 돌아가는지 검증"""
        dlg = self.make_popover(active=("sample",))
        self.assertTrue(dlg.add_rule("other"))
        dlg.sync_tokens(["x", "y"], ["z"])
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        self.assertTrue(dlg.undo())
        self.assertEqual(dlg.get_tokens(), (["sample"], []))
        self.assertEqual(applied, [(["sample"], [])])
        self.assertTrue(dlg.redo())
        self.assertEqual(dlg.get_tokens(), (["x", "y"], ["z"]))
        self.assertEqual(applied[-1], (["x", "y"], ["z"]))

    def test_set_videos_recounts_rows_and_union_without_emitting(self) -> None:
        """영상 목록 교체가 행별 배지와 합집합 알약을 다시 세고 적용 신호는 보내지 않는지 검증"""
        dlg = self.make_popover(active=("sample", 'v.codec == "hevc"'))
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        dlg.set_videos(
            [make_video("sample_x.mp4", 3.0), make_video("hevc_x.mp4", 50.0, codec="hevc")]
        )
        self.assertEqual([row.badge.text() for row in dlg.rule_rows()], ["1개", "1개"])
        self.assertEqual(dlg.list_strip.union_pill.text(), "2개 제외")
        self.assertEqual(applied, [])

    def test_strip_buttons_click_through_to_dialog_commands(self) -> None:
        """조작 줄 버튼 클릭이 신호를 거쳐 기존 명령 처리로 이어지고 변경마다 적용 신호가 한 번씩 나는지 검증"""
        dlg = self.make_popover(active=("sample",))
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        self.assertTrue(dlg.add_rule("other"))
        self.assertEqual(
            applied, [(["sample", "other"], [])]
        )
        applied.clear()
        strip = dlg.list_strip

        self.assertTrue(strip.btn_undo.isEnabled())
        strip.btn_undo.click()
        self.assertEqual(dlg.get_tokens(), (["sample"], []))
        self.assertEqual(applied, [(["sample"], [])])
        self.assertFalse(strip.btn_undo.isEnabled())
        self.assertTrue(strip.btn_redo.isEnabled())

        strip.btn_redo.click()
        self.assertEqual(dlg.get_tokens(), (["sample", "other"], []))
        self.assertEqual(applied, [(["sample"], []), (["sample", "other"], [])])
        self.assertTrue(strip.btn_undo.isEnabled())
        self.assertFalse(strip.btn_redo.isEnabled())

        strip.master_chip.click()
        self.assertEqual(dlg.get_tokens(), ([], ["sample", "other"]))
        self.assertEqual(len(applied), 3)
        self.assertEqual(strip.master_chip.text(), "모두 켜기")
        self.assertEqual(strip.union_pill.text(), "0개 제외")
        strip.master_chip.click()
        self.assertEqual(dlg.get_tokens(), (["sample", "other"], []))
        self.assertEqual(len(applied), 4)
        self.assertEqual(strip.master_chip.text(), "모두 끄기")

        with mock.patch.object(
            module.QMessageBox, "question", return_value=module.QMessageBox.StandardButton.Yes
        ):
            strip.btn_clear.click()
        self.assertEqual(dlg.get_tokens(), ([], []))
        self.assertEqual(len(applied), 5)
        self.assertEqual(applied[-1], ([], []))
        self.assertFalse(strip.btn_clear.isEnabled())
        self.assertTrue(strip.btn_undo.isEnabled())
        strip.btn_undo.click()
        self.assertEqual(dlg.get_tokens(), (["sample", "other"], []))
        self.assertEqual(len(applied), 6)

    def test_delete_confirmation_accept_and_reject_through_strip(self) -> None:
        """조작 줄 삭제 버튼의 확인 대화상자 승인, 거절과 팝오버 위치 복원을 검증"""
        dlg = self.make_popover(active=("a", "b"))
        dlg.show_clamped_at(QPoint(40, 40))
        _APP.processEvents()
        origin = dlg.mapToGlobal(QPoint(0, 0))
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        with mock.patch.object(
            module.QMessageBox, "question", return_value=module.QMessageBox.StandardButton.No
        ):
            dlg.list_strip.btn_clear.click()
        _APP.processEvents()
        self.assertEqual(applied, [])
        self.assertEqual(dlg.get_tokens(), (["a", "b"], []))
        self.assertEqual(len(dlg.rule_rows()), 2)
        self.assertTrue(dlg.isVisible())
        self.assertEqual(dlg.mapToGlobal(QPoint(0, 0)), origin)
        self.assertTrue(dlg.list_strip.btn_clear.isEnabled())
        self.assertFalse(dlg.list_strip.btn_undo.isEnabled())

        def closed_by_modal(*_args: object, **_kwargs: object) -> object:
            dlg.close()
            return module.QMessageBox.StandardButton.Yes

        with mock.patch.object(module.QMessageBox, "question", side_effect=closed_by_modal):
            dlg.list_strip.btn_clear.click()
        _APP.processEvents()
        self.assertEqual(applied, [([], [])])
        self.assertEqual(dlg.get_tokens(), ([], []))
        self.assertEqual(dlg.rule_rows(), [])
        self.assertTrue(dlg.isVisible())
        self.assertEqual(dlg.mapToGlobal(QPoint(0, 0)), origin)
        self.assertFalse(dlg.list_strip.btn_clear.isEnabled())
        self.assertTrue(dlg.list_strip.btn_undo.isEnabled())

    def test_theme_switch_refreshes_strip_icons(self) -> None:
        """테마 전환 시 조작 줄 버튼 아이콘이 가능 상태별 팔레트 색으로 다시 칠해지는지 검증"""
        dlg = self.make_popover(active=("sample",))
        strip = dlg.list_strip
        with mock.patch.object(strip_module, "get_active_palette", return_value=LIGHT_PALETTE):
            dlg.apply_theme(LIGHT_PALETTE)
        enabled_light = get_icon(
            "trash",
            color=LIGHT_PALETTE.text_secondary,
            size=module._ICON_SIZE_PX,
            pad_right=0,
        )
        disabled_light = get_icon(
            "undo-2",
            color=LIGHT_PALETTE.text_muted,
            size=module._ICON_SIZE_PX,
            pad_right=0,
        )
        self.assertEqual(
            strip.btn_clear.icon().pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
            enabled_light.pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
        )
        self.assertEqual(
            strip.btn_undo.icon().pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
            disabled_light.pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
        )
        self.assertTrue(dlg.add_rule("other"))
        with mock.patch.object(strip_module, "get_active_palette", return_value=DARK_PALETTE):
            dlg.apply_theme(DARK_PALETTE)
        enabled_dark = get_icon(
            "undo-2",
            color=DARK_PALETTE.text_secondary,
            size=module._ICON_SIZE_PX,
            pad_right=0,
        )
        self.assertEqual(
            strip.btn_undo.icon().pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
            enabled_dark.pixmap(module._ICON_SIZE_PX, module._ICON_SIZE_PX).toImage(),
        )

    def test_strip_controls_fit_small_host_window(self) -> None:
        """좁고 낮은 창에서도 조작 줄의 토글, 알약, 삭제, 되돌리기 버튼이 모두 보이고 팝오버 안에 들어오는지 검증"""
        host = self._make_host(300, 420)
        dlg = ExceptionRulesDialog(["sample", "other"], ["off"], parent=host, videos=make_videos())
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(10, 40)))
        self.assertTrue(
            wait_until(lambda: dlg.isVisible() and dlg.width() <= host.width())
        )
        _APP.processEvents()
        strip = dlg.list_strip
        self.assertTrue(strip.isVisible())
        dialog_right = dlg.mapToGlobal(QPoint(dlg.width() - 1, 0)).x()
        dialog_bottom = dlg.mapToGlobal(QPoint(0, dlg.height() - 1)).y()
        for widget in (
            strip.master_chip,
            strip.union_pill,
            strip.btn_clear,
            strip.btn_undo,
            strip.btn_redo,
        ):
            self.assertTrue(widget.isVisible())
            self.assertGreater(widget.width(), 0)
            self.assertLessEqual(
                widget.mapToGlobal(QPoint(widget.width() - 1, 0)).x(), dialog_right
            )
            self.assertLessEqual(
                widget.mapToGlobal(QPoint(0, widget.height() - 1)).y(), dialog_bottom
            )
        self.assertEqual(self._outside_host(dlg, host), 0)

    def test_clear_confirmation_in_narrow_anchor_keeps_the_popover_inside(self) -> None:
        """좁은 앵커에서 모두 삭제 확인을 거절하거나 승인해도 팝업이 다시 뜨고 창 안 폭을 지키는지 검증"""
        host = QWidget()
        host.setGeometry(100, 100, 300, 600)
        host.show()
        self.addCleanup(host.deleteLater)
        _APP.processEvents()
        dlg = ExceptionRulesDialog(["a", "b"], [], parent=host, videos=make_videos())
        self.addCleanup(dlg.close)
        dlg.show_anchored(lambda: host.mapToGlobal(QPoint(10, 40)))
        self.assertTrue(wait_until(lambda: dlg.width() <= host.width()))
        host_right = host.mapToGlobal(QPoint(host.width() - 1, 0)).x()

        def closed_by_modal(answer: module.QMessageBox.StandardButton) -> Callable[..., object]:
            def answer_and_close(*_args: object, **_kwargs: object) -> object:
                dlg.close()
                return answer

            return answer_and_close

        with mock.patch.object(
            module.QMessageBox,
            "question",
            side_effect=closed_by_modal(module.QMessageBox.StandardButton.No),
        ):
            dlg.list_strip.btn_clear.click()
        _APP.processEvents()
        self.assertTrue(dlg.isVisible())
        self.assertEqual(dlg.get_tokens(), (["a", "b"], []))

        with mock.patch.object(
            module.QMessageBox,
            "question",
            side_effect=closed_by_modal(module.QMessageBox.StandardButton.Yes),
        ):
            dlg.list_strip.btn_clear.click()
        self.assertTrue(wait_until(lambda: dlg.isVisible() and not dlg.get_tokens()[0]))
        self.assertEqual(dlg.get_tokens(), ([], []))
        self.assertLessEqual(dlg.width(), host.width())
        self.assertLessEqual(dlg.mapToGlobal(QPoint(dlg.width() - 1, 0)).x(), host_right)


if __name__ == "__main__":
    unittest.main(verbosity=2)


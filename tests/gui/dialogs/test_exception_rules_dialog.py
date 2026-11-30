"""예외 규칙 팝오버의 실시간 적용, 인라인 편집, 전체 토글, 매칭 수, 되돌리기 테스트"""

import os
import unittest
from collections.abc import Callable, Sequence
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

from src.core.models import VideoProps
from src.gui.dialogs import exception_rules_dialog as module
from src.gui.dialogs.exception_rule_helpers import (
    TAB_ATTRIBUTES,
    TAB_EXAMPLES,
    TAB_FUNCTIONS,
    TAB_METHODS,
)
from src.gui.dialogs.exception_rules_dialog import ExceptionRulesDialog
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.widgets import floating_popup as popup_module
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest.mouseClick을 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_mouse_click: Callable[..., None] = QTest.mouseClick
_send_key_clicks: Callable[..., None] = QTest.keyClicks
_send_key_click: Callable[..., None] = QTest.keyClick


def make_video(filename: str, duration: float, codec: str = "h264") -> VideoProps:
    """팝오버 매칭 수 검증용 최소 영상"""
    return VideoProps(
        filename=filename,
        width=1920,
        height=1080,
        rotate_type=0,
        fps=30.0,
        vid_kbps=5000,
        aud_kbps=128,
        vid_size_MB=50.0,
        duration=duration,
        codec=codec,
        keyframe_interval=1.0,
    )


def make_videos() -> list[VideoProps]:
    """규칙마다 매칭 수가 다르게 나오는 영상 세 개"""
    return [
        make_video("sample_a.mp4", 8.0),
        make_video("sample_b.mp4", 30.0),
        make_video("other.mp4", 5.0, codec="hevc"),
    ]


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

    def test_live_match_preview_and_per_rule_counts(self) -> None:
        dlg = self.make_popover(active=("sample", 'v.codec == "hevc"'))
        self.assertEqual([row.badge.text() for row in dlg.rule_rows()], ["2개", "1개"])
        self.assertEqual(dlg.union_pill.text(), "3개 제외")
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
        row.btn_delete.click()
        self.assertEqual(applied[-1], (["other"], []))
        self.assertEqual(len(dlg.rule_rows()), 1)

    def test_tri_state_master_toggle(self) -> None:
        dlg = self.make_popover(active=("sample", "other"))
        self.assertEqual(dlg.master_chip.text(), "모두 끄기")
        active_before = dlg.get_tokens()[0]
        dlg.master_chip.click()
        self.assertEqual(dlg.get_tokens(), ([], list(active_before)))
        self.assertEqual(dlg.master_chip.text(), "모두 켜기")
        self.assertEqual(dlg.union_pill.text(), "0개 제외")
        dlg.master_chip.click()
        self.assertEqual(dlg.get_tokens()[0], list(active_before))
        self.assertEqual(dlg.master_chip.text(), "모두 끄기")

    def test_master_toggle_disabled_when_empty(self) -> None:
        dlg = self.make_popover(active=())
        self.assertFalse(dlg.master_chip.isEnabled())
        self.assertEqual(dlg.union_pill.text(), "0개 제외")

    def test_row_switch_toggle_emits(self) -> None:
        dlg = self.make_popover()
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        dlg.rule_rows()[0].switch.setChecked(False)
        self.assertEqual(applied[-1], ([], ["sample"]))

    def test_row_switch_is_horizontal_checkable_with_keyboard(self) -> None:
        """줄 스위치가 가로 트랙 위젯이고 Space, Enter로 전환되며 확인 상태를 노출하는지 검증"""
        dlg = self.make_popover()
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        switch = dlg.rule_rows()[0].switch
        self.assertTrue(switch.isCheckable())
        self.assertTrue(switch.isChecked())
        self.assertEqual(switch.accessibleName(), "예외 규칙 사용")
        self.assertGreater(switch.width(), switch.height())
        switch.setFocus()
        _APP.processEvents()
        _send_key_click(switch, Qt.Key.Key_Space)
        self.assertFalse(switch.isChecked())
        self.assertEqual(dlg.get_tokens(), ([], ["sample"]))
        _send_key_click(switch, Qt.Key.Key_Return)
        self.assertTrue(switch.isChecked())
        self.assertEqual(dlg.get_tokens(), (["sample"], []))
        _APP.processEvents()
        self.assertTrue(dlg.rule_rows()[0].switch.isVisible())

    def test_clear_all_is_one_undoable_operation(self) -> None:
        """모두 삭제가 한 번의 기록으로 동작하고 실행 취소 한 번에 켜짐 상태와 순서까지 복원하는지 검증"""
        dlg = self.make_popover(active=("a", "b"), disabled=("c",))
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        self.assertEqual(dlg.btn_clear.accessibleName(), "모두 삭제")
        self.assertTrue(dlg.btn_clear.isEnabled())
        dlg.btn_clear.click()
        self.assertEqual(applied[-1], ([], []))
        self.assertEqual(dlg.rule_rows(), [])
        self.assertFalse(dlg.btn_clear.isEnabled())
        self.assertTrue(dlg.btn_undo.isEnabled())
        self.assertTrue(dlg.undo())
        self.assertEqual(dlg.get_tokens(), (["a", "b"], ["c"]))
        self.assertEqual([row.entry.token for row in dlg.rule_rows()], ["a", "b", "c"])
        self.assertEqual([row.switch.isChecked() for row in dlg.rule_rows()], [True, True, False])
        self.assertTrue(dlg.btn_clear.isEnabled())
        self.assertTrue(dlg.redo())
        self.assertEqual(dlg.get_tokens(), ([], []))
        self.assertFalse(dlg.btn_clear.isEnabled())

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
        dlg.input_rule.setFocus()
        self.assertTrue(dlg.input_rule.hasFocus())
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
        self.assertFalse(dlg.master_chip.isEnabled())
        self.assertFalse(dlg.undo())
        dlg.set_busy(False)
        self.assertTrue(dlg.input_rule.isEnabled())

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
        _APP.processEvents()
        self.assertTrue(dlg.completer.is_open)
        event = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        )
        self.assertTrue(dlg.eventFilter(dlg, event))
        self.assertFalse(dlg.completer.is_open)
        self.assertTrue(dlg.isVisible())

    def test_completer_tab_acceptance_does_not_add_rule(self) -> None:
        dlg = self.make_popover(active=())
        dlg.show_clamped_at(QPoint(0, 0))
        _APP.processEvents()
        applied: list[tuple[list[str], list[str]]] = []
        dlg.rules_applied.connect(lambda a, b: applied.append((a, b)))
        dlg.input_rule.setText("v.fil")
        dlg.input_rule.setCursorPosition(5)
        _APP.processEvents()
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
        _APP.processEvents()
        self.assertTrue(dlg.completer.is_open)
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
        self.assertTrue(dlg.master_chip.isVisible())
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
        _APP.processEvents()
        self.assertLessEqual(dlg.height(), host.height())
        self.assertLess(dlg.scroll_area.height(), module._LIST_MAX_HEIGHT_PX)
        self.assertLess(dlg.height(), full_height)
        self.assertTrue(dlg.input_rule.isVisible())
        self.assertTrue(dlg.btn_undo.isVisible())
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
        self.assertTrue(dlg.btn_undo.isVisible())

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
        self.assertTrue(dlg.master_chip.isVisible())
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
        _APP.processEvents()
        self.assertEqual(self._outside_host(dlg, host), 0)
        self.assertLessEqual(dlg.height(), host.height())

        host.resize(900, 300)
        _APP.processEvents()
        self.assertGreater(dlg.scroll_area.height(), 0)
        self.assertLessEqual(dlg.scroll_area.height(), module._MIN_LIST_HEIGHT_PX)
        self.assertEqual(self._outside_host(dlg, host), 0)
        shrunk = dlg.height()

        host.resize(900, 900)
        _APP.processEvents()
        self.assertGreater(dlg.height(), shrunk)
        self.assertEqual(dlg.height(), dlg.sizeHint().height())
        self.assertLessEqual(dlg.height(), host.height())
        self.assertEqual(self._outside_host(dlg, host), 0)
        self.assertTrue(dlg.input_rule.isVisible())
        self.assertTrue(dlg.btn_undo.isVisible())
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
        """줄을 바꾼 뒤 Esc를 누르면 새 줄 편집만 취소되고 확정한 초안은 남는지 검증"""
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
        _APP.processEvents()
        self.assertLess(dlg.width(), 520)
        self.assertLessEqual(dlg.width(), host.width())
        right = dlg.mapToGlobal(QPoint(dlg.width() - 1, 0)).x()
        host_right = host.mapToGlobal(QPoint(host.width() - 1, 0)).x()
        self.assertLessEqual(right, host_right)
        self.assertEqual(dlg.input_rule.width() > 0, True)
        self.assertTrue(dlg.btn_clear.isVisible())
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



if __name__ == "__main__":
    unittest.main(verbosity=2)


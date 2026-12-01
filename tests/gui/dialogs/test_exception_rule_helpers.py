"""예외 규칙 도우미 탭 칩 줄과 삽입 규칙 테스트"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

from src.core.evaluation.exception_rules import get_exception_syntax_reference
from src.gui.dialogs.exception_rule_helpers import (
    HELPER_EXAMPLES,
    TAB_ATTRIBUTES,
    TAB_EXAMPLES,
    TAB_FUNCTIONS,
    TAB_HINTS,
    TAB_METHODS,
    ExceptionHelperStrip,
    apply_attribute,
    apply_builtin,
    apply_method,
    attribute_names,
    function_names,
    insert_attribute,
    insert_builtin,
    insert_method,
    method_cursor_offset,
    method_names,
    string_method_call,
)
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


class InsertRuleTests(unittest.TestCase):
    """입력 글자와 커서만 다루는 삽입 함수 검증"""

    def test_insert_attribute_adds_space_only_when_needed(self) -> None:
        self.assertEqual(insert_attribute("", 0, 0, "fps"), ("v.fps", 5))
        self.assertEqual(
            insert_attribute("v.duration < 10 ", 16, 16, "fps"),
            ("v.duration < 10 v.fps", 21),
        )
        self.assertEqual(insert_attribute("min(", 4, 4, "width"), ("min(v.width", 11))
        self.assertEqual(insert_attribute("a b", 2, 3, "fps"), ("a v.fps", 7))

    def test_insert_method_does_not_double_dot(self) -> None:
        self.assertEqual(insert_method("v.filename", 10, 10, "lower"), ("v.filename.lower()", 18))
        self.assertEqual(insert_method("v.filename.", 11, 11, "lower"), ("v.filename.lower()", 18))
        self.assertEqual(
            insert_method("v.filename.", 11, 11, "startswith"),
            ('v.filename.startswith("")', 23),
        )
        self.assertEqual(method_cursor_offset("startswith"), -2)
        self.assertEqual(method_cursor_offset("lower"), 0)

    def test_string_method_call_marks_argument_methods(self) -> None:
        self.assertEqual(string_method_call("startswith"), 'startswith("")')
        self.assertEqual(string_method_call("upper"), "upper()")

    def test_insert_builtin_wraps_selection_or_places_cursor(self) -> None:
        self.assertEqual(insert_builtin("v.filename > 80", 0, 10, "len"), ("len(v.filename) > 80", 15))
        self.assertEqual(insert_builtin("", 0, 0, "len"), ("len()", 4))
        self.assertEqual(insert_builtin("x", 1, 1, "abs"), ("x", 1))

    def test_insertion_preserves_identifier_and_string_boundaries(self) -> None:
        self.assertEqual(insert_attribute("v.filename", 3, 3, "fps"), ("v.filename", 3))
        self.assertEqual(insert_builtin("v.filename", 0, 0, "len"), ("v.filename", 0))
        text = 'v.filename"'
        self.assertEqual(insert_method(text, 10, 10, "lower"), (text, 10))

    def test_reference_lists_drive_names(self) -> None:
        attrs, funcs, methods = get_exception_syntax_reference()
        self.assertEqual(attribute_names(), attrs)
        self.assertEqual(function_names(), funcs)
        self.assertEqual(method_names(), methods)
        self.assertEqual((len(attrs), len(funcs), len(methods)), (12, 5, 9))


def _click_chip_named(strip: ExceptionHelperStrip, text: str) -> None:
    """표시 문구가 같은 칩을 눌러 클릭 처리기를 실행"""
    for chip in strip.chips():
        if chip.text() == text:
            chip.click()
            return
    raise AssertionError(f"칩을 찾지 못했습니다: {text}")


def _tooltip_for(strip: ExceptionHelperStrip, text: str) -> str:
    """표시 문구가 같은 칩의 툴팁"""
    for chip in strip.chips():
        if chip.text() == text:
            return chip.toolTip()
    raise AssertionError(f"칩을 찾지 못했습니다: {text}")


class HelperStripTests(GuiTestCase):
    """4탭 칩 줄의 탭 전환, 칩 삽입, 커서 위치 검증"""

    def make_strip(self) -> tuple[QWidget, QLineEdit, ExceptionHelperStrip]:
        host = QWidget()
        self.addCleanup(host.deleteLater)
        edit = QLineEdit(host)
        strip = ExceptionHelperStrip(edit, host)
        self.addCleanup(strip.deleteLater)
        return host, edit, strip

    def test_default_example_tab_lists_ten_examples(self) -> None:
        _host, _edit, strip = self.make_strip()
        self.assertEqual(strip.tab_labels(), ["예시", "속성", "메서드", "함수"])
        self.assertEqual(strip.active_tab, TAB_EXAMPLES)
        self.assertEqual(strip.hint_text, TAB_HINTS[TAB_EXAMPLES])
        self.assertEqual(strip.chip_texts(), [example.label for example in HELPER_EXAMPLES])
        self.assertEqual(len(strip.chip_texts()), 10)
        self.assertTrue(all(chip.toolTip() for chip in strip.chips()))
        self.assertTrue(strip.tab_button(TAB_EXAMPLES).isChecked())

    def test_attribute_tab_uses_reference_names_and_inserts_at_cursor(self) -> None:
        _host, edit, strip = self.make_strip()
        strip.tab_button(TAB_ATTRIBUTES).click()
        self.assertEqual(strip.active_tab, TAB_ATTRIBUTES)
        self.assertEqual(strip.hint_text, TAB_HINTS[TAB_ATTRIBUTES])
        self.assertEqual(strip.chip_texts(), [f"v.{name}" for name in attribute_names()])
        self.assertFalse(strip.tab_button(TAB_EXAMPLES).isChecked())
        edit.setText("v.duration < 10")
        edit.setCursorPosition(len("v.duration < 10"))
        _click_chip_named(strip, "v.aspect_ratio")
        self.assertEqual(edit.text(), "v.duration < 10 v.aspect_ratio")
        self.assertEqual(edit.cursorPosition(), len("v.duration < 10 v.aspect_ratio"))
        self.assertIn("화면 비율", _tooltip_for(strip, "v.aspect_ratio"))

    def test_blocked_chip_explains_why_input_stays_unchanged(self) -> None:
        _host, edit, strip = self.make_strip()
        strip.set_tab(TAB_ATTRIBUTES)
        edit.setText("v.filename")
        edit.setCursorPosition(3)
        _click_chip_named(strip, "v.fps")
        self.assertEqual(edit.text(), "v.filename")
        self.assertEqual(edit.cursorPosition(), 3)
        self.assertIn("넣을 수 없습니다", strip.hint_text)

    def test_method_tab_inserts_call_and_cursor_inside_quotes(self) -> None:
        _host, edit, strip = self.make_strip()
        strip.set_tab(TAB_METHODS)
        self.assertEqual(strip.hint_text, TAB_HINTS[TAB_METHODS])
        self.assertEqual(strip.chip_texts(), [f".{string_method_call(name)}" for name in method_names()])
        edit.setText("v.filename")
        edit.setCursorPosition(len("v.filename"))
        _click_chip_named(strip, '.startswith("")')
        self.assertEqual(edit.text(), 'v.filename.startswith("")')
        self.assertEqual(edit.cursorPosition(), len('v.filename.startswith("'))
        self.assertIn("시작", _tooltip_for(strip, '.startswith("")'))
        edit.setCursorPosition(len(edit.text()))
        _click_chip_named(strip, ".upper()")
        self.assertEqual(edit.text(), 'v.filename.startswith("")')
        edit.setText("v.filename.lower()")
        _click_chip_named(strip, ".upper()")
        self.assertEqual(edit.text(), "v.filename.lower().upper()")

    def test_function_tab_wraps_selection_or_places_cursor_in_parens(self) -> None:
        _host, edit, strip = self.make_strip()
        strip.set_tab(TAB_FUNCTIONS)
        self.assertEqual(strip.hint_text, TAB_HINTS[TAB_FUNCTIONS])
        self.assertEqual(strip.chip_texts(), [f"{name}()" for name in function_names()])
        edit.setText("v.filename")
        edit.setSelection(0, len("v.filename"))
        _click_chip_named(strip, "len()")
        self.assertEqual(edit.text(), "len(v.filename)")
        self.assertEqual(edit.cursorPosition(), len("len(v.filename)"))
        edit.setText("")
        _click_chip_named(strip, "round()")
        self.assertEqual(edit.text(), "round()")
        self.assertEqual(edit.cursorPosition(), len("round("))
        self.assertIn("반올림", _tooltip_for(strip, "round()"))

    def test_example_click_fills_input_and_moves_cursor(self) -> None:
        _host, edit, strip = self.make_strip()
        edit.setText("old")
        _click_chip_named(strip, "HEVC/AV1")
        example = next(item for item in HELPER_EXAMPLES if item.label == "HEVC/AV1")
        self.assertEqual(edit.text(), example.expression)
        self.assertEqual(edit.cursorPosition(), len(example.expression))

    def test_switching_tab_on_visible_strip_shows_new_chips_with_real_height(self) -> None:
        """보이는 칩 줄에서 탭을 바꾸면 새 칩이 그 자리에서 보이고 줄바꿈 높이가 바로 반영되는지 검증

        - 숨은 채 만든 칩은 흐름 배치의 크기 힌트가 0이라 다음 이벤트 처리 전까지 탭 줄 높이만 남음
        - 팝오버는 탭 변경 신호를 받은 그 자리에서 높이를 재므로 지연 반영으로는 칩 줄이 잘림
        """
        host = QWidget()
        self.addCleanup(host.deleteLater)
        host.resize(470, 260)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        edit = QLineEdit(host)
        strip = ExceptionHelperStrip(edit, host)
        layout.addWidget(strip)
        host.show()
        _APP.processEvents()

        strip.set_tab(TAB_ATTRIBUTES)

        chips = strip.chips()
        self.assertTrue(chips)
        self.assertTrue(all(chip.isVisible() for chip in chips))
        tab_height = strip.tab_button(TAB_ATTRIBUTES).sizeHint().height()
        self.assertGreater(strip.sizeHint().height(), tab_height)
        self.assertGreater(strip._chip_host.minimumHeight(), 0)

    def test_apply_helpers_reject_names_outside_reference(self) -> None:
        _host, edit, _strip = self.make_strip()
        with self.assertRaises(ValueError):
            apply_attribute(edit, "not_an_attribute")
        with self.assertRaises(ValueError):
            apply_method(edit, "split")
        with self.assertRaises(ValueError):
            apply_builtin(edit, "sum")
        apply_method(edit, "lower")
        self.assertEqual(edit.text(), "")
        _APP.processEvents()


if __name__ == "__main__":
    unittest.main(verbosity=2)

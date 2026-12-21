"""예외 규칙 자동완성 드롭다운 문맥 판별, 삽입, 키 조작 테스트"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit, QWidget

from src.core.evaluation.exception_rules import get_exception_syntax_reference
from src.gui.dialogs.exception_rule_completer import (
    KIND_ATTRIBUTE,
    KIND_METHOD,
    ExceptionRuleCompleter,
    apply_completion,
    completion_items,
    find_completion_context,
)
from src.gui.dialogs.exception_rule_helpers import (
    ATTRIBUTE_HINTS,
    METHOD_HINTS,
    attribute_names,
    method_names,
)
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])

_ATTR_NAMES, _FUNC_NAMES, _METHOD_NAMES = get_exception_syntax_reference()


def _items_for(text: str) -> list[str]:
    """글자 끝 커서 기준 제안 표시 문구 목록"""
    context = find_completion_context(text, len(text))
    if context is None:
        return []
    return [item.label for item in completion_items(context)]


def _key(key: Qt.Key) -> QKeyEvent:
    """수식어 없는 키 입력 이벤트"""
    return QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)


def _press(widget: QWidget) -> None:
    """위젯 중앙에 왼쪽 마우스 누름 이벤트를 전달"""
    center = widget.rect().center()
    button = Qt.MouseButton.LeftButton
    event = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(center),
        QPointF(widget.mapToGlobal(center)),
        button,
        button,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(widget, event)


class CompletionContextTests(unittest.TestCase):
    """문맥 판별과 제안 목록 검증"""

    def test_attribute_context_requires_dot_after_v(self) -> None:
        self.assertEqual(_items_for("v."), [f"v.{name}" for name in attribute_names()])
        self.assertEqual(_items_for("v.dur"), ["v.duration"])
        self.assertEqual(_items_for("v.fil"), ["v.filename"])
        self.assertEqual(_items_for("v.dur < 10"), [])
        self.assertEqual(_items_for("dev.mp4"), [])
        self.assertEqual(_items_for("sample"), [])

    def test_attribute_items_carry_kind_and_korean_hint(self) -> None:
        context = find_completion_context("v.fil", 5)
        assert context is not None
        self.assertEqual(context.kind, KIND_ATTRIBUTE)
        self.assertEqual(context.prefix, "fil")
        item = completion_items(context)[0]
        self.assertEqual(item.kind, KIND_ATTRIBUTE)
        self.assertEqual(item.label, "v.filename")
        self.assertEqual(item.hint, ATTRIBUTE_HINTS["filename"])
        self.assertEqual(item.insert, "filename")

    def test_method_context_after_string_attribute(self) -> None:
        all_calls = [f'.{name}("")' if name in ("startswith", "endswith") else f".{name}()" for name in _METHOD_NAMES]
        self.assertEqual(_items_for("v.filename."), all_calls)
        self.assertEqual(_items_for("v.codec.sta"), ['.startswith("")'])
        self.assertEqual(_items_for("v.filename.lower()."), all_calls)
        self.assertEqual(_items_for("v.filename.lower"), [".lower()"])
        self.assertEqual(_items_for("v.width.lower"), [])

    def test_method_items_place_cursor_inside_quotes(self) -> None:
        context = find_completion_context("v.filename.en", len("v.filename.en"))
        assert context is not None
        self.assertEqual(context.kind, KIND_METHOD)
        item = completion_items(context)[0]
        self.assertEqual(item.label, '.endswith("")')
        self.assertEqual(item.hint, METHOD_HINTS["endswith"])
        text, cursor = apply_completion("v.filename.en", context, item)
        self.assertEqual(text, 'v.filename.endswith("")')
        self.assertEqual(cursor, len('v.filename.endswith("'))

    def test_method_context_ignores_plain_attribute_chain(self) -> None:
        self.assertEqual(_items_for("v.width."), [])
        self.assertEqual(len(method_names()), len(_METHOD_NAMES))

    def test_apply_completion_replaces_only_prefix(self) -> None:
        context = find_completion_context("v.dur < 10", 5)
        assert context is not None
        item = completion_items(context)[0]
        text, cursor = apply_completion("v.dur < 10", context, item)
        self.assertEqual(text, "v.duration < 10")
        self.assertEqual(cursor, len("v.duration"))

    def test_attribute_middle_caret_replaces_token_suffix(self) -> None:
        """커서가 접두어 토큰 중간에 있어도 오른쪽 남은 토큰을 먹고 뒤 문맥은 남김"""
        source = "v.duration < 10"
        cursor = len("v.du")
        context = find_completion_context(source, cursor)
        assert context is not None
        self.assertEqual(context.kind, KIND_ATTRIBUTE)
        self.assertEqual(context.prefix, "du")
        self.assertEqual(context.replace_start, 2)
        self.assertEqual(context.replace_end, len("v.duration"))
        item = completion_items(context)[0]
        self.assertEqual(item.label, "v.duration")
        text, position = apply_completion(source, context, item)
        self.assertEqual(text, "v.duration < 10")
        self.assertEqual(position, len("v.duration"))

    def test_attribute_middle_caret_keeps_non_word_suffix(self) -> None:
        source = "(v.duration)"
        context = find_completion_context(source, len("(v.du"))
        assert context is not None
        item = completion_items(context)[0]
        text, position = apply_completion(source, context, item)
        self.assertEqual(text, "(v.duration)")
        self.assertEqual(position, len("(v.duration"))

    def test_method_middle_caret_replaces_suffix_and_places_caret_inside_quotes(self) -> None:
        source = "v.filename.endX and v.width < 5"
        context = find_completion_context(source, len("v.filename.en"))
        assert context is not None
        self.assertEqual(context.kind, KIND_METHOD)
        self.assertEqual(context.prefix, "en")
        item = completion_items(context)[0]
        self.assertEqual(item.label, '.endswith("")')
        text, position = apply_completion(source, context, item)
        self.assertEqual(text, 'v.filename.endswith("") and v.width < 5')
        self.assertEqual(position, len('v.filename.endswith("'))

    def test_chained_method_middle_caret_replaces_suffix(self) -> None:
        source = "v.filename.lower().starX and v.width < 5"
        context = find_completion_context(source, len("v.filename.lower().st"))
        assert context is not None
        self.assertEqual(context.kind, KIND_METHOD)
        self.assertEqual(context.prefix, "st")
        item = completion_items(context)[0]
        self.assertEqual(item.label, '.startswith("")')
        text, position = apply_completion(source, context, item)
        self.assertEqual(text, 'v.filename.lower().startswith("") and v.width < 5')
        self.assertEqual(position, len('v.filename.lower().startswith("'))


class CompleterWidgetTests(GuiTestCase):
    """드롭다운 표시와 키, 마우스 확정 검증"""

    def make_completer(self) -> tuple[QWidget, QLineEdit, ExceptionRuleCompleter]:
        host = QWidget()
        self.addCleanup(host.deleteLater)
        edit = QLineEdit(host)
        completer = ExceptionRuleCompleter(edit, host)
        self.addCleanup(completer.close)
        host.show()
        return host, edit, completer

    def type_text(self, edit: QLineEdit, text: str) -> None:
        """글자를 넣고 커서를 끝에 둔 뒤 이벤트를 처리"""
        edit.setText(text)
        edit.setCursorPosition(len(text))
        _APP.processEvents()

    def test_typing_v_opens_attribute_dropdown(self) -> None:
        _host, edit, completer = self.make_completer()
        self.type_text(edit, "v.")
        self.assertTrue(completer.is_open)
        self.assertEqual(
            [row.item.label for row in completer.popup.rows],
            [f"v.{name}" for name in attribute_names()],
        )
        self.assertEqual(completer.popup.selected_index, 0)
        self.assertEqual(completer.popup.rows[0].badge.text(), KIND_ATTRIBUTE)

    def test_popup_click_keeps_context_and_row_click_applies_item(self) -> None:
        _host, edit, completer = self.make_completer()
        self.type_text(edit, "v.dur")
        self.assertEqual(completer.context, find_completion_context("v.dur", len("v.dur")))
        _press(completer.popup)
        self.assertTrue(completer.is_open)
        self.assertEqual(edit.text(), "v.dur")
        _press(completer.popup.rows[0])
        self.assertEqual(edit.text(), "v.duration")
        self.assertIsNone(completer.context)

    def test_typing_method_prefix_filters_rows(self) -> None:
        _host, edit, completer = self.make_completer()
        self.type_text(edit, "v.filename.")
        self.assertTrue(completer.is_open)
        self.assertEqual(completer.popup.rows[0].item.kind, KIND_METHOD)
        self.assertEqual(completer.popup.rows[0].badge.text(), KIND_METHOD)
        self.type_text(edit, "v.filename.sta")
        self.assertEqual([row.item.label for row in completer.popup.rows], ['.startswith("")'])

    def test_navigation_and_tab_accepts_selected_item(self) -> None:
        _host, edit, completer = self.make_completer()
        self.type_text(edit, "v.")
        self.assertTrue(completer.eventFilter(edit, _key(Qt.Key.Key_Down)))
        self.assertEqual(completer.popup.selected_index, 1)
        self.assertTrue(completer.eventFilter(edit, _key(Qt.Key.Key_Up)))
        self.assertEqual(completer.popup.selected_index, 0)
        self.assertTrue(completer.eventFilter(edit, _key(Qt.Key.Key_Tab)))
        self.assertEqual(edit.text(), "v.aspect_ratio")
        self.assertEqual(edit.cursorPosition(), len("v.aspect_ratio"))
        self.assertFalse(completer.is_open)

    def test_navigation_wraps_at_ends(self) -> None:
        _host, edit, completer = self.make_completer()
        self.type_text(edit, "v.")
        self.assertTrue(completer.eventFilter(edit, _key(Qt.Key.Key_Up)))
        self.assertEqual(completer.popup.selected_index, len(attribute_names()) - 1)
        self.assertTrue(completer.eventFilter(edit, _key(Qt.Key.Key_Down)))
        self.assertEqual(completer.popup.selected_index, 0)

    def test_enter_accepts_without_submitting_rule(self) -> None:
        _host, edit, completer = self.make_completer()
        submitted: list[int] = []
        edit.returnPressed.connect(lambda: submitted.append(1))
        self.type_text(edit, "v.fil")
        self.assertTrue(completer.eventFilter(edit, _key(Qt.Key.Key_Return)))
        self.assertEqual(edit.text(), "v.filename")
        self.assertEqual(submitted, [])
        self.assertFalse(completer.is_open)

    def test_escape_closes_only_dropdown(self) -> None:
        host, edit, completer = self.make_completer()
        self.type_text(edit, "v.")
        self.assertTrue(completer.is_open)
        self.assertTrue(completer.eventFilter(edit, _key(Qt.Key.Key_Escape)))
        self.assertFalse(completer.is_open)
        self.assertTrue(host.isVisible())
        self.assertTrue(edit.isVisible())

    def test_mouse_click_accepts_row(self) -> None:
        _host, edit, completer = self.make_completer()
        self.type_text(edit, "v.filename.")
        row = next(row for row in completer.popup.rows if row.item.label == '.endswith("")')
        row.clicked.emit(row.index)
        self.assertEqual(edit.text(), 'v.filename.endswith("")')
        self.assertEqual(edit.cursorPosition(), len('v.filename.endswith("'))
        self.assertFalse(completer.is_open)

    def test_accepting_with_caret_in_middle_of_attribute_token_keeps_suffix(self) -> None:
        _host, edit, completer = self.make_completer()
        edit.setText("v.duration < 10")
        edit.setCursorPosition(len("v.du"))
        _APP.processEvents()
        self.assertTrue(completer.is_open)
        self.assertTrue(completer.accept_current())
        self.assertEqual(edit.text(), "v.duration < 10")
        self.assertEqual(edit.cursorPosition(), len("v.duration"))
        self.assertFalse(completer.is_open)

    def test_accepting_with_caret_in_middle_of_chained_method_token_keeps_suffix(self) -> None:
        _host, edit, completer = self.make_completer()
        edit.setText("v.filename.lower().endX and v.width < 5")
        edit.setCursorPosition(len("v.filename.lower().en"))
        _APP.processEvents()
        self.assertTrue(completer.is_open)
        self.assertEqual([row.item.label for row in completer.popup.rows], ['.endswith("")'])
        self.assertTrue(completer.eventFilter(edit, _key(Qt.Key.Key_Tab)))
        self.assertEqual(edit.text(), 'v.filename.lower().endswith("") and v.width < 5')
        self.assertEqual(edit.cursorPosition(), len('v.filename.lower().endswith("'))

    def test_leaving_context_closes_dropdown(self) -> None:
        _host, edit, completer = self.make_completer()
        self.type_text(edit, "v.")
        self.assertTrue(completer.is_open)
        self.type_text(edit, "v.duration < 10")
        self.assertFalse(completer.is_open)

    def test_footer_lists_key_hints(self) -> None:
        _host, edit, completer = self.make_completer()
        self.type_text(edit, "v.")
        texts = [label.text() for label in completer.popup.findChildren(QLabel)]
        self.assertIn("↑", texts)
        self.assertIn("↓", texts)
        self.assertIn("Tab", texts)
        self.assertIn("Enter", texts)
        self.assertIn("Esc", texts)
        self.assertIn("이동", texts)
        self.assertIn("선택", texts)
        self.assertIn("닫기", texts)


if __name__ == "__main__":
    unittest.main(verbosity=2)

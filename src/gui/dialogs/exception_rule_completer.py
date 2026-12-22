"""예외 규칙 입력 칸의 문맥 자동완성 드롭다운 모듈

- `v.` 뒤에서는 허용 속성, 문자열 속성이나 메서드 호출 뒤에서는 허용 문자열 메서드를 제안함
- 목록 이름은 `get_exception_syntax_reference()`에서 그대로 가져오고, 삽입 규칙은 도우미 칩과 같은 함수를 씀
- 드롭다운은 팝오버 안쪽 위젯으로 띄워 부모 팝오버를 닫지 않고, 키 입력은 입력 칸의 이벤트 필터가 맡음
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from PyQt6.QtCore import QEvent, QObject, QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from src.gui.dialogs.exception_rule_helpers import (
    ATTRIBUTE_HINTS,
    METHOD_HINTS,
    STRING_ATTRIBUTES,
    attribute_names,
    method_cursor_offset,
    method_names,
    string_method_call,
)

KIND_ATTRIBUTE: str = "속성"
KIND_METHOD: str = "메서드"
# - 점 뒤 접두어가 없어도 바로 목록을 띄우므로 빈 접두어를 허용함
_ATTR_CONTEXT_PATTERN: re.Pattern[str] = re.compile(r"(?<![\w.])v\.([A-Za-z_]\w*)?$")
# - 문자열 속성(v.filename 등)이나 메서드 호출(v.filename.lower() 등) 뒤의 점을 메서드 문맥으로 봄
_CHAINED_HEAD: str = "|".join([rf"v\.(?:{'|'.join(sorted(STRING_ATTRIBUTES))})", r"\.[A-Za-z_]\w*\([^)]*\)"])
_CHAINED_CONTEXT_PATTERN: re.Pattern[str] = re.compile(rf"(?:{_CHAINED_HEAD})\.([A-Za-z_]\w*)?$")
KEY_HINT_GROUPS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("↑", "↓"), "이동"),
    (("Tab", "Enter"), "선택"),
    (("Esc",), "닫기"),
)
_MENU_GAP_PX: int = 2
_MENU_MIN_WIDTH_PX: int = 240
_MENU_MAX_WIDTH_PX: int = 460
_LIST_MAX_HEIGHT_PX: int = 232
_ROW_MARGINS: tuple[int, int, int, int] = (6, 4, 8, 4)
_ROW_HEIGHT_PX: int = 26
_FOOTER_HEIGHT_PX: int = 22
# - 공간이 좁아도 한 번에 보여 줄 최소 줄 수와 메뉴 테두리 두께
_MIN_VISIBLE_ROWS: int = 2
_MENU_BORDER_PX: int = 2
_ROW_SPACING_PX: int = 7
_MENU_PADDING_PX: int = 4
_KEYCAP_GAP_PX: int = 3
_KEY_GROUP_GAP_PX: int = 8


@dataclass(frozen=True)
class CompletionItem:
    """드롭다운 한 줄: 종류 배지, 표시 문구, 설명, 점 뒤에 넣을 문구, 커서 보정"""

    kind: str
    label: str
    hint: str
    insert: str
    cursor_offset: int = 0


@dataclass(frozen=True)
class CompletionContext:
    """완성 대상 문맥: 종류, 점 뒤 접두어, 접두어가 시작하는 위치, 오른쪽 토큰 끝"""

    kind: str
    prefix: str
    replace_start: int
    replace_end: int


def _word_end(text: str, cursor: int) -> int:
    """커서 뒤로 이어지는 ASCII 단어 문자 토큰의 끝 위치"""
    end = cursor
    while end < len(text):
        char = text[end]
        if char.isascii() and (char.isalnum() or char == "_"):
            end += 1
            continue
        break
    return end


def find_completion_context(text: str, cursor: int) -> CompletionContext | None:
    """커서 앞 문구로 속성, 메서드 완성 문맥을 판별. 문맥이 아니면 None

    - `v.filename.lower().`처럼 문자열 속성이나 메서드 호출 뒤의 점도 메서드 문맥으로 봄
    - 커서 오른쪽에 같은 토큰이 이어지면 바꿀 범위에 포함해 남은 접미어를 남기지 않음
    """
    before = text[:cursor]
    replace_end = _word_end(text, cursor)
    chained = _CHAINED_CONTEXT_PATTERN.search(before)
    if chained is not None:
        prefix = chained.group(1) or ""
        return CompletionContext(KIND_METHOD, prefix, cursor - len(prefix), replace_end)
    attr = _ATTR_CONTEXT_PATTERN.search(before)
    if attr is not None:
        prefix = attr.group(1) or ""
        return CompletionContext(KIND_ATTRIBUTE, prefix, cursor - len(prefix), replace_end)
    return None


def completion_items(context: CompletionContext) -> tuple[CompletionItem, ...]:
    """문맥에 맞는 제안 목록. 접두어로 시작하는 이름만 남김"""
    lowered = context.prefix.lower()
    if context.kind == KIND_ATTRIBUTE:
        return tuple(
            CompletionItem(KIND_ATTRIBUTE, f"v.{name}", ATTRIBUTE_HINTS.get(name, name), name)
            for name in attribute_names()
            if name.lower().startswith(lowered)
        )
    return tuple(
        CompletionItem(
            KIND_METHOD,
            f".{string_method_call(name)}",
            METHOD_HINTS.get(name, name),
            string_method_call(name),
            method_cursor_offset(name),
        )
        for name in method_names()
        if name.lower().startswith(lowered)
    )


def apply_completion(text: str, context: CompletionContext, item: CompletionItem) -> tuple[str, int]:
    """바뀔 토큰 범위를 제안 문구로 바꾼 글자와 커서 위치. 인자 메서드는 따옴표 안으로 커서를 옮김"""
    replaced = f"{text[: context.replace_start]}{item.insert}{text[context.replace_end:]}"
    return replaced, context.replace_start + len(item.insert) + item.cursor_offset


class ExceptionCompletionRow(QFrame):
    """드롭다운 한 줄. 종류 배지, 문구, 설명을 한 줄에 담고 클릭을 알림"""

    clicked = pyqtSignal(int)

    def __init__(self, index: int, item: CompletionItem, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ExceptionCompletionRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(item.hint)
        self._index = index
        self._item = item
        self.badge = QLabel(item.kind, self)
        self.badge.setObjectName("ExceptionCompletionBadge")
        self.badge.setProperty("kind", "method" if item.kind == KIND_METHOD else "attr")
        self.label = QLabel(item.label, self)
        self.label.setObjectName("ExceptionCompletionLabel")
        self.hint = QLabel(item.hint, self)
        self.hint.setObjectName("ExceptionCompletionHint")
        self.setFixedHeight(_ROW_HEIGHT_PX)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(*_ROW_MARGINS)
        layout.setSpacing(_ROW_SPACING_PX)
        layout.addWidget(self.badge)
        layout.addWidget(self.label)
        layout.addStretch(1)
        layout.addWidget(self.hint)

    @property
    def item(self) -> CompletionItem:
        """이 줄이 제안하는 항목"""
        return self._item

    @property
    def index(self) -> int:
        """드롭다운 안에서의 순번"""
        return self._index

    def set_selected(self, selected: bool) -> None:
        """선택 표시를 QSS 동적 속성으로 바꿈"""
        self.setProperty("selected", "true" if selected else "false")
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)

    def mousePressEvent(self, a0: QMouseEvent | None) -> None:
        """줄 클릭은 그 항목 선택으로 알림"""
        if a0 is not None and a0.button() == Qt.MouseButton.LeftButton:
            a0.accept()
            self.clicked.emit(self._index)
            return
        super().mousePressEvent(a0)


class ExceptionCompletionPopup(QFrame):
    """입력 칸 바로 아래에 붙는 자동완성 드롭다운

    - 부모 팝오버의 자식 위젯으로 띄워 바깥 클릭 판정과 Esc 처리를 팝오버가 그대로 맡게 함
    - 목록은 일반 프레임과 라벨로 그려 별도 창과 포커스를 쓰지 않음
    """

    item_clicked = pyqtSignal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("ExceptionCompletionMenu")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._card = QFrame(self)
        self._card.setObjectName("ExceptionCompletionCard")
        self._card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._card)
        body = QVBoxLayout(self._card)
        body.setContentsMargins(_MENU_PADDING_PX, _MENU_PADDING_PX, _MENU_PADDING_PX, 0)
        body.setSpacing(0)
        self._list_host = QWidget(self._card)
        self._list_layout = QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(0)
        self._list_layout.addStretch(1)
        self._scroll = QScrollArea(self._card)
        self._scroll.setObjectName("ExceptionCompletionScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setMaximumHeight(_LIST_MAX_HEIGHT_PX)
        self._scroll.setWidget(self._list_host)
        body.addWidget(self._scroll)
        self._footer = self._build_footer()
        body.addWidget(self._footer)
        self._rows: list[ExceptionCompletionRow] = []
        self._selected = -1
        self.hide()

    @property
    def rows(self) -> list[ExceptionCompletionRow]:
        """지금 그려 둔 제안 줄 목록"""
        return list(self._rows)

    @property
    def selected_index(self) -> int:
        """지금 선택한 줄 번호. 없으면 -1"""
        return self._selected

    def selected_item(self) -> CompletionItem | None:
        """지금 선택한 제안. 없으면 None"""
        if 0 <= self._selected < len(self._rows):
            return self._rows[self._selected].item
        return None

    def show_items(self, items: Sequence[CompletionItem], anchor: QWidget) -> None:
        """제안 목록을 다시 그리고 앵커 입력 칸 아래에 맞춰 표시"""
        self._clear_rows()
        for index, item in enumerate(items):
            row = ExceptionCompletionRow(index, item, self._list_host)
            row.clicked.connect(self.item_clicked.emit)
            self._list_layout.insertWidget(self._list_layout.count() - 1, row)
            self._rows.append(row)
        self._selected = 0
        self._list_host.setMinimumHeight(len(self._rows) * _ROW_HEIGHT_PX)
        self._sync_selection()
        self._place(anchor)
        self.show()
        self._place(anchor)

    def move_selection(self, delta: int) -> None:
        """선택을 delta만큼 옮김. 처음이면 진행 방향 끝에서 시작하고 양 끝에서 돌아감"""
        count = len(self._rows)
        if count == 0:
            return
        if self._selected < 0:
            self._selected = 0 if delta > 0 else count - 1
        else:
            self._selected = (self._selected + delta) % count
        self._sync_selection()

    def select(self, index: int) -> None:
        """번호의 줄을 선택"""
        if 0 <= index < len(self._rows):
            self._selected = index
            self._sync_selection()

    def _build_footer(self) -> QWidget:
        """키 안내를 담은 하단 줄"""
        footer = QFrame(self._card)
        footer.setObjectName("ExceptionCompletionFooter")
        footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        footer.setFixedHeight(_FOOTER_HEIGHT_PX)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(_KEYCAP_GAP_PX)
        for index, (keys, action) in enumerate(KEY_HINT_GROUPS):
            # - 키 묶음 사이만 넓혀 묶음 안의 키캡은 붙여 보이게 함
            if index:
                layout.addSpacing(_KEY_GROUP_GAP_PX)
            for key in keys:
                layout.addWidget(self._keycap(key, footer))
            label = QLabel(action, footer)
            label.setObjectName("ExceptionCompletionFooterText")
            layout.addWidget(label)
        layout.addStretch(1)
        return footer

    def _keycap(self, text: str, parent: QWidget) -> QLabel:
        """하단 키 안내에 쓰는 키캡 배지"""
        keycap = QLabel(text, parent)
        keycap.setObjectName("ExceptionCompletionKeycap")
        keycap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        return keycap

    def _clear_rows(self) -> None:
        """그려 둔 제안 줄을 걷어냄"""
        for row in self._rows:
            self._list_layout.removeWidget(row)
            row.hide()
            row.deleteLater()
        self._rows = []
        self._selected = -1
        bar = self._scroll.verticalScrollBar()
        if bar is not None:
            bar.setValue(0)

    def _sync_selection(self) -> None:
        """모든 줄의 선택 표시와 스크롤 위치를 지금 선택에 맞춤"""
        for index, row in enumerate(self._rows):
            selected = index == self._selected
            row.set_selected(selected)
            if selected:
                self._scroll.ensureWidgetVisible(row, 0, 0)

    def _place(self, anchor: QWidget) -> None:
        """앵커 입력 칸과 겹치지 않게 남은 공간이 큰 쪽에 폭과 높이를 맞춰 놓음

        - 표시 직전에는 레이아웃 크기 힌트가 아직 0에 가까우므로 줄 수로 높이를 직접 정함
        - 남은 공간이 모자라면 목록 높이만 줄여 스크롤로 보여 주고, 두 줄 이상은 보이게 함
        """
        parent = self.parentWidget()
        width = max(min(anchor.width(), _MENU_MAX_WIDTH_PX), _MENU_MIN_WIDTH_PX)
        content_list_height = min(len(self._rows) * _ROW_HEIGHT_PX, _LIST_MAX_HEIGHT_PX)
        chrome_height = _FOOTER_HEIGHT_PX + _MENU_PADDING_PX * 2 + _MENU_BORDER_PX
        minimum_list_height = min(content_list_height, _ROW_HEIGHT_PX * _MIN_VISIBLE_ROWS)
        top_left = anchor.mapTo(parent, QPoint(0, 0)) if parent is not None else QPoint(0, 0)
        anchor_bottom = top_left.y() + anchor.height()
        x = top_left.x()
        place_below = True
        if parent is None:
            list_height = content_list_height
        else:
            x = min(x, max(0, parent.width() - width))
            space_below = max(0, parent.height() - anchor_bottom - _MENU_GAP_PX)
            space_above = max(0, top_left.y() - _MENU_GAP_PX)
            place_below = space_below >= space_above
            available = space_below if place_below else space_above
            list_height = max(minimum_list_height, min(content_list_height, available - chrome_height))
        height = list_height + chrome_height
        y = anchor_bottom + _MENU_GAP_PX if place_below else max(0, top_left.y() - _MENU_GAP_PX - height)
        self._scroll.setMaximumHeight(list_height)
        self.setFixedSize(width, height)
        self.move(QPoint(max(0, x), y))
        self.raise_()

    def mousePressEvent(self, a0: QMouseEvent | None) -> None:
        """드롭다운 안쪽 클릭이 팝오버 바깥 클릭으로 번지지 않게 소비"""
        if a0 is not None:
            a0.accept()
            return
        super().mousePressEvent(a0)


class ExceptionRuleCompleter(QObject):
    """예외 규칙 입력 칸의 자동완성 조율

    - 글자나 커서가 바뀔 때마다 문맥을 다시 보고 목록을 열거나 닫음
    - Up/Down 이동, Tab/Enter 확정, Esc 닫기는 입력 칸의 이벤트 필터가 처리
    """

    def __init__(self, edit: QLineEdit, host: QWidget, parent: QObject | None = None) -> None:
        super().__init__(parent if parent is not None else edit)
        self._edit = edit
        self._popup = ExceptionCompletionPopup(host)
        self._context: CompletionContext | None = None
        self._suppress = False
        self._popup.item_clicked.connect(self._accept_index)
        edit.textChanged.connect(self._refresh)
        edit.cursorPositionChanged.connect(self._on_cursor_moved)
        edit.installEventFilter(self)

    @property
    def popup(self) -> ExceptionCompletionPopup:
        """자동완성 드롭다운"""
        return self._popup

    @property
    def is_open(self) -> bool:
        """드롭다운이 열려 있는지"""
        return self._popup.isVisible()

    @property
    def context(self) -> CompletionContext | None:
        """지금 반영 중인 문맥"""
        return self._context

    def close(self) -> None:
        """드롭다운을 닫고 문맥을 비움"""
        self._context = None
        self._popup.hide()

    def accept_current(self) -> bool:
        """지금 선택한 제안을 넣고 True 반환. 고른 항목이 없으면 False"""
        item = self._popup.selected_item()
        if item is None or self._context is None:
            return False
        self._apply(item, self._context)
        return True

    def move_selection(self, delta: int) -> None:
        """선택을 delta만큼 옮김"""
        self._popup.move_selection(delta)

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """드롭다운이 열린 동안 이동, 확정, 닫기 키를 가로챔"""
        if a0 is not self._edit or a1 is None or not self.is_open:
            return False
        if a1.type() != QEvent.Type.KeyPress or not isinstance(a1, QKeyEvent):
            return False
        key = a1.key()
        if key == Qt.Key.Key_Up:
            self.move_selection(-1)
            return True
        if key == Qt.Key.Key_Down:
            self.move_selection(1)
            return True
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # - Enter는 규칙 확정이 아니라 제안 확정으로만 쓰고, 규칙 추가는 다음 Enter에 맡김
            return self.accept_current()
        if key == Qt.Key.Key_Escape:
            self.close()
            return True
        return False

    def _refresh(self, _text: str) -> None:
        """지금 글자와 커서 위치로 문맥과 목록을 다시 맞춤"""
        self.update()

    def _on_cursor_moved(self, _old: int, _new: int) -> None:
        """커서가 옮겨지면 문맥을 다시 봄"""
        self.update()

    def update(self) -> None:
        """문맥을 다시 계산해 목록을 열거나 닫음"""
        if self._suppress:
            return
        context = find_completion_context(self._edit.text(), self._edit.cursorPosition())
        if context is None:
            self.close()
            return
        items = completion_items(context)
        if not items:
            self.close()
            return
        self._context = context
        self._popup.show_items(items, self._edit)

    def _accept_index(self, index: int) -> None:
        """마우스로 고른 줄을 확정"""
        self._popup.select(index)
        self.accept_current()

    def _apply(self, item: CompletionItem, context: CompletionContext) -> None:
        """제안을 글자에 반영하고 커서를 옮긴 뒤 드롭다운을 닫음

        - 글자를 바꾸면 textChanged가 다시 불리므로 반영하는 동안은 문맥 갱신을 멈춤
        """
        text, cursor = apply_completion(self._edit.text(), context, item)
        self.close()
        self._suppress = True
        try:
            self._edit.setText(text)
            self._edit.setCursorPosition(min(cursor, len(text)))
        finally:
            self._suppress = False
        self._edit.setFocus()


__all__ = [
    "KIND_ATTRIBUTE",
    "KIND_METHOD",
    "CompletionContext",
    "CompletionItem",
    "ExceptionCompletionPopup",
    "ExceptionCompletionRow",
    "ExceptionRuleCompleter",
    "apply_completion",
    "completion_items",
    "find_completion_context",
]

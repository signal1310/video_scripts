"""예외 규칙 팝오버 입력 칸의 4탭 도우미 칩 줄과 삽입 규칙 모듈

- 탭은 예시, 속성, 메서드, 함수 네 가지이며 칩 이름은 `get_exception_syntax_reference()`에서 그대로 가져옴
- 삽입은 입력 칸의 글자, 선택 범위, 커서 위치만 다루는 순수 함수로 두어 팝오버 없이 검증할 수 있음
- 예시는 입력 칸을 통째로 채우고, 나머지 탭은 커서 위치에 끼워 넣거나 선택 영역을 감쌈
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.core.evaluation.exception_rules import get_exception_syntax_reference
from src.gui.dialogs.encode_flow_layout import FlowLayout

TAB_EXAMPLES: str = "examples"
TAB_ATTRIBUTES: str = "attributes"
TAB_METHODS: str = "methods"
TAB_FUNCTIONS: str = "functions"
# - 탭 순서, 표시 이름, 오른쪽 안내 문구
TAB_SPECS: tuple[tuple[str, str, str], ...] = (
    (TAB_EXAMPLES, "예시", "클릭해서 예시 채우기"),
    (TAB_ATTRIBUTES, "속성", "커서 위치에 v.속성 삽입"),
    (TAB_METHODS, "메서드", "문자열 속성 뒤에 .메서드 삽입"),
    (TAB_FUNCTIONS, "함수", "선택 영역 감싸기 또는 괄호 안 커서 배치"),
)
TAB_HINTS: dict[str, str] = {key: hint for key, _label, hint in TAB_SPECS}

# - 인자 없는 메서드는 괄호만, 인자 메서드는 빈 따옴표를 넣고 커서를 그 안에 둠
ARGUMENT_METHODS: frozenset[str] = frozenset({"startswith", "endswith"})
ARGUMENT_METHOD_CURSOR_OFFSET: int = -2
# - 점 표기를 이어 붙일 수 있는 문자열 속성. 메서드 자동완성의 시작점
STRING_ATTRIBUTES: frozenset[str] = frozenset({"filename", "codec"})

ATTRIBUTE_HINTS: dict[str, str] = {
    "aspect_ratio": "화면 비율 (실수)",
    "aud_kbps": "오디오 비트레이트, kbps (정수)",
    "codec": "비디오 코덱 (문자열)",
    "duration": "영상 길이, 초 (실수)",
    "filename": "파일명 (문자열)",
    "fps": "초당 프레임 수 (실수)",
    "height": "세로 해상도 (정수)",
    "keyframe_interval": "키프레임 간격, 초 (실수)",
    "rotate_type": "회전 유형 (정수)",
    "vid_kbps": "비디오 비트레이트, kbps (정수)",
    "vid_size_MB": "파일 크기, MB (실수)",
    "width": "가로 해상도 (정수)",
}
METHOD_HINTS: dict[str, str] = {
    "endswith": "지정 문자로 끝나는지 확인합니다. 비교할 문자열을 따옴표 안에 입력합니다.",
    "isdigit": "숫자로만 이루어졌는지 확인합니다.",
    "isnumeric": "수치 문자로만 이루어졌는지 확인합니다.",
    "lower": "모두 소문자로 바꿉니다.",
    "lstrip": "왼쪽 공백을 지웁니다.",
    "rstrip": "오른쪽 공백을 지웁니다.",
    "startswith": "지정 문자로 시작하는지 확인합니다. 비교할 문자열을 따옴표 안에 입력합니다.",
    "strip": "양쪽 공백을 지웁니다.",
    "upper": "모두 대문자로 바꿉니다.",
}
FUNCTION_HINTS: dict[str, str] = {
    "abs": "절댓값을 구합니다.",
    "len": "문자열이나 목록의 길이를 구합니다.",
    "max": "인자 중 가장 큰 값을 구합니다. 인자는 쉼표로 나열합니다.",
    "min": "인자 중 가장 작은 값을 구합니다. 인자는 쉼표로 나열합니다.",
    "round": "반올림한 값을 구합니다.",
}

_TAB_ROW_GAP_PX: int = 7
_TAB_ROW_SPACING_PX: int = 8
_TAB_BAR_MARGINS: tuple[int, int, int, int] = (2, 2, 2, 2)
_TAB_BUTTON_GAP_PX: int = 2
_CHIP_GAP_PX: int = 5
# - 배치 전 폭을 알 수 없을 때 줄바꿈 높이를 계산할 기준 폭
_CHIP_FALLBACK_WIDTH_PX: int = 470


@dataclass(frozen=True)
class ExampleChip:
    """예시 탭 칩 하나의 이름, 채울 표현식, 설명"""

    label: str
    expression: str
    hint: str


HELPER_EXAMPLES: tuple[ExampleChip, ...] = (
    ExampleChip("단어 포함", "sample", "sample : 파일명에 sample이 들어간 영상을 제외합니다."),
    ExampleChip("10초 미만", "v.duration < 10", "v.duration < 10 : 길이가 10초 미만인 영상을 제외합니다."),
    ExampleChip(
        "20MB 미만",
        "v.vid_size_MB < 20",
        "v.vid_size_MB < 20 : 파일 크기가 20MB 미만인 영상을 제외합니다.",
    ),
    ExampleChip(
        "HEVC/AV1",
        'v.codec in ("hevc", "av1")',
        'v.codec in ("hevc", "av1") : 나열한 코덱의 영상을 제외합니다.',
    ),
    ExampleChip(
        "1분 미만 60fps",
        "v.duration < 60 and v.fps >= 60",
        "v.duration < 60 and v.fps >= 60 : 두 조건을 and로 함께 겁니다.",
    ),
    ExampleChip(
        ".mkv 끝남",
        'v.filename.lower().endswith(".mkv")',
        'v.filename.lower().endswith(".mkv") : 확장자가 .mkv인 영상을 제외합니다.',
    ),
    ExampleChip(
        "raw_ 시작",
        'v.filename.startswith("raw_")',
        'v.filename.startswith("raw_") : 파일명이 raw_로 시작하는 영상을 제외합니다.',
    ),
    ExampleChip(
        "긴 파일명",
        "len(v.filename) > 80",
        "len(v.filename) > 80 : 파일명이 80자보다 긴 영상을 제외합니다.",
    ),
    ExampleChip(
        "단변 720p 이하",
        "min(v.width, v.height) <= 720",
        "min(v.width, v.height) <= 720 : 가로, 세로 중 짧은 변이 720 이하인 영상을 제외합니다.",
    ),
    ExampleChip(
        "람다식",
        "lambda x: round(x.fps) == 24",
        "lambda x: round(x.fps) == 24 : 영상 하나를 인자로 받는 람다 조건식입니다.",
    ),
)


def string_method_call(method: str) -> str:
    """메서드 호출 표기. 인자 메서드는 빈 따옴표를 함께 넣음"""
    return f'{method}("")' if method in ARGUMENT_METHODS else f"{method}()"


def method_cursor_offset(method: str) -> int:
    """메서드 삽입 뒤 커서를 옮길 거리. 인자 메서드는 따옴표 안으로 들어감"""
    return ARGUMENT_METHOD_CURSOR_OFFSET if method in ARGUMENT_METHODS else 0


# - 닫히지 않은 따옴표도 문자열 끝까지의 삽입을 막음
_INSERT_TOKENS = re.compile(r"""'(?:\\.|[^'\\])*(?:'|$)|"(?:\\.|[^"\\])*(?:"|$)|\w+""")
_STRING_RECEIVER = re.compile(
    rf"(?<![\w.])v\.(?:{'|'.join(sorted(STRING_ATTRIBUTES))})(?:\.(?:lower|lstrip|rstrip|strip|upper)\(\))*$"
)
_CLOSED_STRING_TOKEN = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*" """.rstrip())


def _splits_token(text: str, position: int) -> bool:
    """커서가 이름이나 문자열 토큰을 가르는지 판정"""
    return any(
        match.start() < position < match.end()
        or (
            match.end() == position == len(text)
            and match[0][0] in ("'", '"')
            and _CLOSED_STRING_TOKEN.fullmatch(match[0]) is None
        )
        for match in _INSERT_TOKENS.finditer(text)
    )


def _touches_value(text: str, position: int) -> bool:
    """커서 앞뒤의 값과 삽입할 토큰이 연달아 붙는지 판정"""
    return any(
        char.isalnum() or char in "_.'\""
        for char in (text[position - 1 : position] if position > 0 else "", text[position : position + 1])
        if char
    )


def insert_attribute(text: str, start: int, end: int, attribute: str) -> tuple[str, int]:
    """선택 범위를 `v.속성`으로 바꾸고 커서를 그 뒤에 둠

    - 앞에 글자가 붙어 있으면 토큰이 이어 붙지 않도록 공백을 하나 넣음
    """
    if _splits_token(text, start) or _splits_token(text, end):
        return text, start
    before = text[:start]
    after = text[end:]
    pad = " " if before and not before[-1].isspace() and before[-1] not in "(" else ""
    piece = f"{pad}v.{attribute}"
    return f"{before}{piece}{after}", len(before) + len(piece)


def insert_method(text: str, start: int, end: int, method: str) -> tuple[str, int]:
    """선택 범위를 `.메서드()`로 바꾸고 커서를 괄호 안이나 뒤에 둠

    - 앞이 이미 점으로 끝나면 점을 겹쳐 붙이지 않음
    """
    before = text[:start]
    after = text[end:]
    receiver = before.removesuffix(".")
    if (
        _splits_token(text, start)
        or _splits_token(text, end)
        or not _STRING_RECEIVER.search(receiver)
        or (after and (after[0].isalnum() or after[0] in "_'\""))
    ):
        return text, start
    dot = "" if before.endswith(".") else "."
    piece = f"{dot}{string_method_call(method)}"
    cursor = len(before) + len(piece) + method_cursor_offset(method)
    return f"{before}{piece}{after}", cursor


def insert_builtin(text: str, start: int, end: int, function: str) -> tuple[str, int]:
    """선택 범위를 `함수(선택)`으로 감싸고, 선택이 없으면 괄호 안에 커서를 둠"""
    before = text[:start]
    if _splits_token(text, start) or _splits_token(text, end) or (start == end and _touches_value(text, start)):
        return text, start
    selected = text[start:end]
    after = text[end:]
    piece = f"{function}({selected})"
    cursor = len(before) + len(piece) if selected else len(before) + len(function) + 1
    return f"{before}{piece}{after}", cursor


def attribute_names() -> tuple[str, ...]:
    """허용 속성 이름 목록"""
    return get_exception_syntax_reference()[0]


def method_names() -> tuple[str, ...]:
    """허용 문자열 메서드 이름 목록"""
    return get_exception_syntax_reference()[2]


def function_names() -> tuple[str, ...]:
    """허용 내장 함수 이름 목록"""
    return get_exception_syntax_reference()[1]


def _require_allowed(name: str, allowed: Sequence[str]) -> None:
    """허용 목록에 없는 이름이면 잘못된 호출로 봄"""
    if name not in allowed:
        raise ValueError(f"허용하지 않는 용어입니다: {name}")


def _set_text_and_cursor(edit: QLineEdit, text: str, cursor: int) -> None:
    """입력 칸 문구와 커서를 맞추고 포커스를 줌"""
    if text == edit.text():
        return
    edit.setText(text)
    edit.setCursorPosition(min(cursor, len(text)))
    edit.setFocus()


def apply_attribute(edit: QLineEdit, attribute: str) -> None:
    """입력 칸 커서 위치에 `v.속성`을 넣고 커서를 그 뒤로 옮김"""
    _require_allowed(attribute, attribute_names())
    selection = edit.selectedText()
    start = edit.selectionStart() if selection else edit.cursorPosition()
    text, cursor = insert_attribute(edit.text(), start, start + len(selection), attribute)
    _set_text_and_cursor(edit, text, cursor)


def apply_method(edit: QLineEdit, method: str) -> None:
    """입력 칸 커서 위치에 `.메서드()`를 넣고 커서를 그 안이나 뒤로 옮김"""
    _require_allowed(method, method_names())
    selection = edit.selectedText()
    start = edit.selectionStart() if selection else edit.cursorPosition()
    text, cursor = insert_method(edit.text(), start, start + len(selection), method)
    _set_text_and_cursor(edit, text, cursor)


def apply_builtin(edit: QLineEdit, function: str) -> None:
    """선택 영역을 `함수(선택)`으로 감싸거나 괄호 안에 커서를 둠"""
    _require_allowed(function, function_names())
    selection = edit.selectedText()
    start = edit.selectionStart() if selection else edit.cursorPosition()
    text, cursor = insert_builtin(edit.text(), start, start + len(selection), function)
    _set_text_and_cursor(edit, text, cursor)


class ExceptionHelperStrip(QWidget):
    """입력 칸 아래에 붙는 4탭 도우미 칩 줄

    - 탭을 바꾸면 칩 줄만 다시 그리고 오른쪽 안내 문구를 그 탭에 맞춤
    - 칩 클릭은 입력 칸을 직접 고쳐 팝오버의 실시간 검증이 그대로 이어짐
    """

    tab_changed = pyqtSignal(str)

    def __init__(self, edit: QLineEdit, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._edit = edit
        self._active_tab = TAB_EXAMPLES
        self._tab_buttons: dict[str, QPushButton] = {}
        self._chips: list[QPushButton] = []
        self.lbl_hint = QLabel(TAB_HINTS[TAB_EXAMPLES], self)
        self.lbl_hint.setObjectName("ExceptionHelperHint")
        self.lbl_hint.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._chip_host = QWidget(self)
        self._chip_layout = FlowLayout(self._chip_host, spacing=_CHIP_GAP_PX)
        self._chip_layout.setContentsMargins(0, 0, 0, 0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(_TAB_ROW_GAP_PX)
        layout.addLayout(self._build_tab_row())
        layout.addWidget(self._chip_host)
        self.set_tab(TAB_EXAMPLES)

    @property
    def active_tab(self) -> str:
        """지금 보이는 탭 키"""
        return self._active_tab

    @property
    def hint_text(self) -> str:
        """오른쪽 안내 문구"""
        return self.lbl_hint.text()

    def tab_button(self, tab: str) -> QPushButton:
        """탭 키에 해당하는 버튼"""
        return self._tab_buttons[tab]

    def tab_labels(self) -> list[str]:
        """탭 표시 이름 목록"""
        return [button.text() for button in self._tab_buttons.values()]

    def chip_texts(self) -> list[str]:
        """지금 탭의 칩 표시 문구 목록"""
        return [chip.text() for chip in self._chips]

    def chips(self) -> list[QPushButton]:
        """지금 탭의 칩 목록"""
        return list(self._chips)

    def set_tab(self, tab: str) -> None:
        """탭을 골라 칩 줄과 안내 문구를 다시 그림"""
        button = self._tab_buttons.get(tab)
        if button is None:
            return
        self._active_tab = tab
        button.setChecked(True)
        self.lbl_hint.setText(TAB_HINTS[tab])
        self._rebuild_chips()
        self.tab_changed.emit(tab)

    def _build_tab_row(self) -> QHBoxLayout:
        """왼쪽 탭 막대와 오른쪽 안내 문구를 한 줄로 묶음"""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(_TAB_ROW_SPACING_PX)
        bar = QFrame(self)
        bar.setObjectName("ExceptionHelperTabBar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(*_TAB_BAR_MARGINS)
        bar_layout.setSpacing(_TAB_BUTTON_GAP_PX)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, label, _hint in TAB_SPECS:
            button = QPushButton(label, bar)
            button.setObjectName("ExceptionHelperTab")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, k=key: self.set_tab(k))
            group.addButton(button)
            self._tab_buttons[key] = button
            bar_layout.addWidget(button)
        row.addWidget(bar)
        row.addStretch(1)
        row.addWidget(self.lbl_hint)
        return row

    def _rebuild_chips(self) -> None:
        """지금 탭의 칩을 모두 지우고 새로 그림"""
        while self._chip_layout.count():
            item = self._chip_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._chips = []
        for label, tooltip, handler in self._chip_specs():
            chip = QPushButton(label, self._chip_host)
            chip.setObjectName("ExceptionHelperChip")
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setToolTip(tooltip)
            chip.setProperty("mono", "false" if self._active_tab == TAB_EXAMPLES else "true")
            chip.clicked.connect(lambda checked=False, action=handler: self._activate_chip(checked, action))
            self._chip_layout.addWidget(chip)
            self._chips.append(chip)
        # - 표시 중 새로 만든 칩은 스스로 숨은 상태라 흐름 배치가 빈 칸으로 보고 높이를 0으로 냄
        #   (탭을 바꾸면 이전 탭 높이만 남아 칩 줄이 잘림)
        if self._chip_host.isVisible():
            for chip in self._chips:
                chip.show()
        self._sync_chip_height()

    def _activate_chip(self, checked: bool, action: Callable[[bool], None]) -> None:
        """삽입이 보류되면 기존 안내 줄에 이유 표시"""
        before = self._edit.text()
        action(checked)
        hint = TAB_HINTS[self._active_tab]
        if self._active_tab != TAB_EXAMPLES and self._edit.text() == before:
            hint = "현재 커서나 선택 영역에는 넣을 수 없습니다."
        self.lbl_hint.setText(hint)

    def _chip_wrap_width(self) -> int:
        """칩 줄이 쓸 수 있는 폭. 아직 배치 전이면 입력 칸 폭을 기준으로 씀"""
        host_width = self._chip_host.width()
        if host_width > 0:
            return host_width
        return self._edit.width() if self._edit.width() > 0 else _CHIP_FALLBACK_WIDTH_PX

    def _sync_chip_height(self) -> None:
        """칩 줄의 줄바꿈 높이를 칩 컨테이너 최소 높이로 고정

        - 흐름 배치는 높이를 폭에서 계산하므로, 자리 배치 전에는 이전 높이가 남지 않게 직접 정함
        """
        height = self._chip_layout.heightForWidth(self._chip_wrap_width())
        self._chip_host.setMinimumHeight(height)

    def resizeEvent(self, a0: QResizeEvent | None) -> None:
        """폭이 바뀌면 칩 줄 높이를 다시 계산"""
        super().resizeEvent(a0)
        self._sync_chip_height()

    def _chip_specs(self) -> list[tuple[str, str, Callable[[bool], None]]]:
        """지금 탭의 (표시 문구, 툴팁, 클릭 처리) 목록

        - 버튼 클릭 신호는 켜짐 여부를 인자로 넘기므로 처리기는 그 인자를 받음
        """
        if self._active_tab == TAB_EXAMPLES:
            return [
                (
                    example.label,
                    f"{example.hint} 클릭하면 이 예시로 입력 칸을 채웁니다.",
                    lambda _checked=False, e=example: self._fill_example(e),
                )
                for example in HELPER_EXAMPLES
            ]
        if self._active_tab == TAB_ATTRIBUTES:
            return [
                (
                    f"v.{name}",
                    f"{ATTRIBUTE_HINTS.get(name, name)} 클릭하면 커서 위치에 삽입합니다.",
                    lambda _checked=False, n=name: apply_attribute(self._edit, n),
                )
                for name in attribute_names()
            ]
        if self._active_tab == TAB_METHODS:
            return [
                (
                    f".{string_method_call(name)}",
                    f"{METHOD_HINTS.get(name, name)} 클릭하면 커서 위치에 삽입합니다.",
                    lambda _checked=False, n=name: apply_method(self._edit, n),
                )
                for name in method_names()
            ]
        return [
            (
                f"{name}()",
                f"{FUNCTION_HINTS.get(name, name)} 클릭하면 선택 영역을 감쌉니다.",
                lambda _checked=False, n=name: apply_builtin(self._edit, n),
            )
            for name in function_names()
        ]

    def _fill_example(self, example: ExampleChip) -> None:
        """예시 표현식으로 입력 칸을 채우고 커서를 끝에 둠"""
        self._edit.setText(example.expression)
        self._edit.setCursorPosition(len(example.expression))
        self._edit.setFocus()


__all__ = [
    "ARGUMENT_METHODS",
    "ATTRIBUTE_HINTS",
    "FUNCTION_HINTS",
    "HELPER_EXAMPLES",
    "METHOD_HINTS",
    "STRING_ATTRIBUTES",
    "TAB_ATTRIBUTES",
    "TAB_EXAMPLES",
    "TAB_FUNCTIONS",
    "TAB_HINTS",
    "TAB_METHODS",
    "TAB_SPECS",
    "ExampleChip",
    "ExceptionHelperStrip",
    "apply_attribute",
    "apply_builtin",
    "apply_method",
    "attribute_names",
    "function_names",
    "insert_attribute",
    "insert_builtin",
    "insert_method",
    "method_cursor_offset",
    "method_names",
    "string_method_call",
]

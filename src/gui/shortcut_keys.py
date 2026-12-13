"""누른 키와 설정 단축키를 비교하는 공용 유틸

- 비교 화면, 미리 보기, 인코딩 창이 같은 방식으로 키 후보를 뽑고 설정 단축키와 맞춤
- 설정을 비웠으면 어떤 키도 해당하지 않음
"""

from __future__ import annotations

from collections.abc import Mapping

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent, QKeySequence

from src.core.settings.shortcuts import COMPARE_ACTION_ID, normalize_shortcut

_SHIFT_SPACE: str = "Shift+Space"
_SHIFT_SPACE_IGNORED_MODIFIERS: Qt.KeyboardModifier = (
    Qt.KeyboardModifier.KeypadModifier | Qt.KeyboardModifier.GroupSwitchModifier
)


def pressed_candidates(event: QKeyEvent) -> tuple[str, ...]:
    """키 사건이 낼 수 있는 단축키 표기 후보, Shift 기호와 넘패드 변형 포함"""
    text = normalize_shortcut(QKeySequence(event.keyCombination()).toString())
    candidates: list[str] = [text] if text else []
    key = event.key()
    modifiers = event.modifiers()
    shifted = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
    if key in (Qt.Key.Key_Equal, Qt.Key.Key_Plus):
        candidates += ["=", "+"]
        if shifted:
            candidates.append("Shift+=")
    if key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
        candidates += ["-", "_"]
        if shifted:
            candidates.append("Shift+-")
    if key == Qt.Key.Key_Space and is_shift_space(modifiers):
        candidates.append(_SHIFT_SPACE)
    return tuple(dict.fromkeys(item for item in candidates if item))


def compare_shortcut_pressed(event: QKeyEvent, shortcuts: Mapping[str, str]) -> bool:
    """전후 비교 전환 단축키 입력인지, 설정을 비웠으면 어떤 키도 해당하지 않음

    - 넘패드와 그룹 전환 보조 플래그가 붙어도 같은 키로 판정
    """
    configured = normalize_shortcut(shortcuts.get(COMPARE_ACTION_ID, ""))
    return bool(configured) and configured in pressed_candidates(event)


def is_shift_space(modifiers: Qt.KeyboardModifier) -> bool:
    """Shift만 눌린 Space인지, 넘패드와 그룹 전환 보조 플래그는 무시"""
    if not modifiers & Qt.KeyboardModifier.ShiftModifier:
        return False
    others = modifiers & ~(Qt.KeyboardModifier.ShiftModifier | _SHIFT_SPACE_IGNORED_MODIFIERS)
    return not others

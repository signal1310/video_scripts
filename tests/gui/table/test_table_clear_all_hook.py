"""표 우클릭 메뉴의 직접 지정 모두 해제 배관(처리 함수, 표시 단축키) 검증"""

import os
import unittest

from PyQt6.QtWidgets import QApplication, QWidget

from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.gui.table.table_clear_all_hook import ClearAllHook, clear_all_hook_of

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = QApplication.instance() or QApplication([])


class ClearAllHookTests(unittest.TestCase):
    """배관의 기본 단축키, 처리 함수 등록과 실행, 표별 분리를 검증"""

    def test_default_shortcut_and_key_update(self) -> None:
        """기본 표시 단축키는 직접 지정 모두 해제 명령의 기본값이고, 갱신하면 그 값을 따름을 검증"""
        hook = ClearAllHook()
        self.assertEqual(hook.shortcut_key, DEFAULT_SHORTCUTS["manual_target.clear_all"])
        hook.set_shortcut_key("Ctrl+K")
        self.assertEqual(hook.shortcut_key, "Ctrl+K")

    def test_trigger_runs_the_registered_handler_once(self) -> None:
        """등록한 처리 함수가 trigger 한 번에 한 번 실행되고 실행 여부를 참으로 돌려줌을 검증"""
        hook = ClearAllHook()
        calls: list[str] = []
        hook.set_handler(lambda: calls.append("clear"))
        self.assertTrue(hook.trigger())
        self.assertEqual(calls, ["clear"])

    def test_trigger_without_handler_does_nothing(self) -> None:
        """처리 함수를 등록하기 전에는 trigger가 아무것도 하지 않고 거짓을 돌려줌을 검증"""
        hook = ClearAllHook()
        self.assertIsNone(hook.handler)
        self.assertFalse(hook.trigger())
        hook.set_handler(lambda: None)
        hook.set_handler(None)
        self.assertFalse(hook.trigger())

    def test_hook_is_per_view_and_reused(self) -> None:
        """표마다 다른 배관을 쓰고 같은 표에는 같은 배관을 돌려주어 설정이 섞이지 않음을 검증"""
        first = QWidget()
        second = QWidget()
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        hook = clear_all_hook_of(first)
        self.assertIs(clear_all_hook_of(first), hook)
        other = clear_all_hook_of(second)
        self.assertIsNot(other, hook)
        hook.set_shortcut_key("Ctrl+K")
        self.assertEqual(other.shortcut_key, DEFAULT_SHORTCUTS["manual_target.clear_all"])


if __name__ == "__main__":
    unittest.main()

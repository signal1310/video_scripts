"""인코딩 메뉴의 창 열기 항목, 단축키 유지, 상태 반영과 콜백 연결 검증"""

import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QKeySequence
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget

from src.core.encode.encode_start_state import ENCODE_RUNNING_TEXT, StartState
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS, SHORTCUT_SPEC_BY_ID
from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_encode import (
    ENCODE_MENU_TITLE,
    OPEN_WINDOW_TEXT,
    START_DESCRIPTION,
    apply_start_state,
    build_encode_menu,
)
from tests._gui_helpers import make_menu_callbacks, menu_bar_of, release_modifier_keys

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest 정적 함수 형식 검사에서 실패하므로(tests/_gui_helpers.py와 같은 방식) 호출 가능한 형태로 받음
_send_key_sequence: Callable[..., None] = QTest.keySequence
_wait_for_active: Callable[..., bool] = QTest.qWaitForWindowActive


class EncodeMenuTests(unittest.TestCase):
    """인코딩 메뉴 조립과 시작 항목 상태 반영을 검증"""

    def setUp(self) -> None:
        self.window = QMainWindow()
        self.addCleanup(self.window.deleteLater)
        self.started: list[str] = []
        self.callbacks = make_menu_callbacks()
        self.callbacks.on_start_encode = lambda: self.started.append("start")
        self.callbacks.on_open_encode_settings = lambda: self.started.append("settings")
        self.ctx = MenuContext(self.window)
        self.menu = build_encode_menu(self.ctx, menu_bar_of(self.window), self.callbacks)

    def test_menu_title_and_items_are_in_order(self) -> None:
        """인코딩 메뉴가 창 열기 하나와 구분선만 두는지 검증"""
        titles = [action.text() for action in menu_bar_of(self.window).actions()]
        self.assertIn(ENCODE_MENU_TITLE, titles)
        actions = self.menu.menu.actions()
        self.assertEqual([a.text() for a in actions if not a.isSeparator()], [OPEN_WINDOW_TEXT])
        self.assertEqual(len(actions), 2)
        self.assertIs(actions[0], self.menu.act_start)
        self.assertTrue(actions[1].isSeparator())

    def test_removed_items_are_gone_from_the_menu(self) -> None:
        """인코딩 설정과 중복 데이터 정리 항목이 메뉴에서 빠졌는지 검증"""
        texts = [action.text() for action in self.menu.menu.actions()]
        self.assertNotIn("인코딩 설정...", texts)
        self.assertNotIn("데이터 정리 및 초기화...", texts)

    def test_settings_command_stays_as_a_menu_less_action(self) -> None:
        """인코딩 설정이 메뉴에 없어도 같은 명령 ID와 콜백으로 남는지 검증"""
        self.assertIs(self.ctx.actions["encode.open_settings"], self.menu.act_settings)
        self.menu.act_settings.trigger()
        self.assertEqual(self.started, ["settings"])

    def test_window_item_opens_the_window_under_the_start_shortcut(self) -> None:
        """창 열기 항목이 encode.start와 Ctrl+G 하나로만 연결되는지 검증"""
        self.assertEqual(OPEN_WINDOW_TEXT, "인코딩 창 열기")
        self.assertIs(self.ctx.actions["encode.start"], self.menu.act_start)
        self.assertEqual(DEFAULT_SHORTCUTS["encode.start"], "Ctrl+G")

    def test_duplicate_progress_item_and_shortcut_are_gone(self) -> None:
        """중복 진행 창 항목과 Ctrl+Shift+G 단축키가 카탈로그에서 사라졌는지 검증"""
        self.assertEqual(
            [a.text() for a in self.menu.menu.actions()].count("인코딩 진행 창 열기"), 0
        )
        self.assertNotIn("encode.open_progress", SHORTCUT_SPEC_BY_ID)
        self.assertNotIn("Ctrl+Shift+G", DEFAULT_SHORTCUTS.values())

    def test_tooltips_are_visible_for_disabled_reasons(self) -> None:
        """비활성 사유를 툴팁으로 보이도록 메뉴의 툴팁 표시가 켜져 있는지 검증"""
        self.assertTrue(self.menu.menu.toolTipsVisible())

    def test_disabled_state_shows_the_reason_in_tooltip_and_status_tip(self) -> None:
        """비활성 상태는 사유를 툴팁과 상태 표시줄 문구로 같이 보이는지 검증"""
        apply_start_state(
            self.menu.act_start, StartState(enabled=False, reason=ENCODE_RUNNING_TEXT, pending=False)
        )
        self.assertFalse(self.menu.act_start.isEnabled())
        self.assertEqual(self.menu.act_start.toolTip(), ENCODE_RUNNING_TEXT)
        self.assertEqual(self.menu.act_start.statusTip(), ENCODE_RUNNING_TEXT)

    def test_enabled_state_shows_the_description(self) -> None:
        """활성 상태는 기능 설명을 툴팁과 상태 표시줄 문구로 보이는지 검증"""
        apply_start_state(
            self.menu.act_start, StartState(enabled=True, reason="", pending=False)
        )
        self.assertTrue(self.menu.act_start.isEnabled())
        self.assertEqual(self.menu.act_start.statusTip(), START_DESCRIPTION)

    def test_triggering_the_window_item_calls_its_callback(self) -> None:
        """창 열기 항목을 실행하면 그 콜백이 호출되는지 검증"""
        self.menu.act_start.trigger()
        self.assertEqual(self.started, ["start"])

    def test_window_shortcut_opens_the_window_while_running(self) -> None:
        """진행 중에도 Ctrl+G가 창 열기 콜백을 부르는지 검증"""
        target = QWidget()
        self.addCleanup(target.deleteLater)
        self.addCleanup(release_modifier_keys)
        key = DEFAULT_SHORTCUTS["encode.start"]
        target.show()
        target.activateWindow()
        _wait_for_active(target)
        target.addAction(self.menu.act_start)
        self.menu.act_start.setShortcut(QKeySequence(key))
        apply_start_state(
            self.menu.act_start, StartState(enabled=True, reason=ENCODE_RUNNING_TEXT, pending=False)
        )
        _send_key_sequence(target, key)
        self.assertEqual(self.started, ["start"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

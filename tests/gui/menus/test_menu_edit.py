"""편집 메뉴의 항목 순서와 메뉴에서 빠진 설정 항목의 단축키 유지 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMainWindow

from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_edit import build_edit_menu
from tests._gui_helpers import make_menu_callbacks, menu_bar_of

_APP = QApplication.instance() or QApplication([])
_SEPARATOR: str = "---"


class EditMenuTests(unittest.TestCase):
    """편집 메뉴 구성과 메뉴에서 뺀 명령의 액션 유지를 검증"""

    def setUp(self) -> None:
        self.window = QMainWindow()
        self.addCleanup(self.window.deleteLater)
        self.fired: list[str] = []
        callbacks = make_menu_callbacks()
        callbacks.on_focus_search = lambda: self.fired.append("search")
        callbacks.on_undo = lambda: self.fired.append("undo")
        callbacks.on_copy_selected_names = lambda: self.fired.append("copy")
        callbacks.on_open_exception_editor = lambda: self.fired.append("exceptions")
        self.ctx = MenuContext(self.window)
        self.menu = build_edit_menu(self.ctx, menu_bar_of(self.window), callbacks)

    def _items(self) -> list[str]:
        """구분선을 표식으로 바꾼 편집 메뉴 항목 문구 목록"""
        return [
            _SEPARATOR if action.isSeparator() else action.text()
            for action in self.menu.menu.actions()
        ]

    def test_items_are_in_the_approved_order(self) -> None:
        """편집 메뉴가 정한 순서와 구분선대로 조립되는지 검증"""
        self.assertEqual(
            self._items(),
            [
                "되돌리기",
                "다시 실행",
                "이전 선택 복원",
                "선택 복원 되돌리기",
                _SEPARATOR,
                "검색창으로 이동",
                _SEPARATOR,
                "선택 파일명 복사",
                "선택 전체 경로 복사",
                _SEPARATOR,
                "예외 규칙...",
                "선택 항목 예외 규칙에 추가",
                "선택 항목 예외 규칙에서 제거",
            ],
        )

    def test_settings_and_filter_entries_are_gone(self) -> None:
        """설정 항목과 필터 초기화가 편집 메뉴에서 빠졌는지 검증"""
        for removed in (
            "필터 초기화",
            "환경 설정...",
            "판별 기준 조정...",
            "단축키 설정...",
            "미리 보기 설정...",
            "출력 해상도 지정",
            "크기 조절 방식 지정",
            "직접 지정 모두 해제",
        ):
            with self.subTest(removed=removed):
                self.assertNotIn(removed, self._items())

    def test_menu_less_commands_keep_their_action_and_id(self) -> None:
        """메뉴에서 뺀 판별 기준 조정과 단축키 설정이 같은 명령 ID의 액션으로 남는지 검증"""
        self.assertIs(self.ctx.actions["edit.open_tuner"], self.menu.act_open_tuner)
        self.assertIs(self.ctx.actions["edit.open_shortcuts"], self.menu.act_open_shortcuts)
        texts = [action.text() for action in self.menu.menu.actions()]
        self.assertNotIn("판별 기준 조정...", texts)
        self.assertNotIn("단축키 설정...", texts)

    def test_remaining_items_call_their_callbacks(self) -> None:
        """되돌리기, 검색, 복사, 예외 규칙 항목이 각 콜백을 부르는지 검증"""
        self.menu.act_undo.trigger()
        self.menu.act_focus_search.trigger()
        self.menu.act_copy_names.trigger()
        self.menu.act_exception_editor.trigger()
        self.assertEqual(self.fired, ["undo", "search", "copy", "exceptions"])

    def test_history_descriptions_match_the_shared_shortcuts(self) -> None:
        """되돌리기와 다시 실행, 선택 복원 항목이 단축키와 공유하는 짧은 설명을 쓰는지 검증"""
        from src.core.settings.shortcuts import (
            REDO_DESCRIPTION,
            REDO_SELECTION_DESCRIPTION,
            RESTORE_SELECTION_DESCRIPTION,
            UNDO_DESCRIPTION,
        )

        for action, expected in (
            (self.menu.act_undo, UNDO_DESCRIPTION),
            (self.menu.act_redo, REDO_DESCRIPTION),
            (self.menu.act_restore_selection, RESTORE_SELECTION_DESCRIPTION),
            (self.menu.act_redo_selection, REDO_SELECTION_DESCRIPTION),
        ):
            with self.subTest(action=action.text()):
                self.assertEqual(action.statusTip(), expected)
                self.assertEqual(action.toolTip(), expected)
        self.assertEqual(self.menu.act_undo.toolTip(), "직전에 기록된 변경을 취소합니다.")

    def test_copy_and_exception_actions_are_registered_under_shortcut_ids(self) -> None:
        """복사와 예외 규칙 추가, 제거 항목이 기존 단축키 명령 ID로 등록되는지 검증"""
        self.assertIs(self.ctx.actions["classify.copy_names"], self.menu.act_copy_names)
        self.assertIs(self.ctx.actions["classify.copy_paths"], self.menu.act_copy_paths)
        self.assertIs(self.ctx.actions["classify.add_exception"], self.menu.act_add_exception)
        self.assertIs(
            self.ctx.actions["classify.remove_exception"], self.menu.act_remove_exception
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

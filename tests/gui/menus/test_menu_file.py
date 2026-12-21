"""파일 메뉴의 항목 순서, 선택 영상 조작, 설정 항목 콜백 연결 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMainWindow, QMenu

from src.core.settings.shortcuts import COMPARE_MENU_TEXT
from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_file import (
    DATA_CLEANUP_DESCRIPTION,
    DATA_CLEANUP_TEXT,
    SETTINGS_TEXT,
    build_file_menu,
)
from tests._gui_helpers import make_menu_callbacks, menu_bar_of

_APP = QApplication.instance() or QApplication([])
_SEPARATOR: str = "---"
_RECENT_MENU_TEXT: str = "최근 작업 폴더"


class FileMenuStructureTests(unittest.TestCase):
    """파일 메뉴 항목의 순서와 구분선, 이동, 신규 항목을 검증"""

    def setUp(self) -> None:
        self.window = QMainWindow()
        self.addCleanup(self.window.deleteLater)
        self.fired: list[str] = []
        callbacks = make_menu_callbacks()
        callbacks.on_refresh_folder = lambda: self.fired.append("refresh")
        callbacks.on_compare_selected = lambda: self.fired.append("compare")
        callbacks.on_open_settings = lambda: self.fired.append("settings")
        callbacks.on_play_selected = lambda: self.fired.append("play")
        callbacks.on_preview_selected = lambda: self.fired.append("preview")
        callbacks.on_reveal_selected = lambda: self.fired.append("reveal")
        self.ctx = MenuContext(self.window)
        self.menu = build_file_menu(self.ctx, menu_bar_of(self.window), callbacks)
        file_menu = menu_bar_of(self.window).actions()[0].menu()
        assert file_menu is not None
        self.file_menu: QMenu = file_menu

    def _items(self) -> list[str]:
        """구분선을 표식으로 바꾼 파일 메뉴 항목 문구 목록"""
        return [
            _SEPARATOR if action.isSeparator() else action.text()
            for action in self.file_menu.actions()
        ]

    def test_items_are_in_the_approved_order(self) -> None:
        """파일 메뉴가 정한 순서와 구분선대로 조립되는지 검증"""
        self.assertEqual(
            self._items(),
            [
                "작업 폴더 선택...",
                "작업 폴더 추가...",
                _RECENT_MENU_TEXT,
                "현재 작업 폴더 새로고침",
                "탐색기에서 작업 폴더 열기",
                _SEPARATOR,
                "선택 영상 재생",
                "미리 보기",
                COMPARE_MENU_TEXT,
                "탐색기에서 위치 열기",
                _SEPARATOR,
                "CSV 파일로 내보내기...",
                _SEPARATOR,
                SETTINGS_TEXT,
                "미리 보기 설정...",
                DATA_CLEANUP_TEXT,
                _SEPARATOR,
                "종료",
            ],
        )

    def test_shortcut_ids_are_kept_for_the_new_and_moved_items(self) -> None:
        """새 항목과 옮긴 항목이 기존 명령 ID로 등록되는지 검증"""
        self.assertIs(self.ctx.actions["file.refresh"], self.menu.act_refresh)
        self.assertIs(self.ctx.actions["classify.compare_selected"], self.menu.act_compare)
        self.assertIs(self.ctx.actions["edit.open_settings"], self.menu.act_open_settings)
        self.assertIs(
            self.ctx.actions["classify.preview_settings"], self.menu.act_preview_settings
        )

    def test_new_and_moved_items_call_their_callbacks(self) -> None:
        """새로고침, 전후 비교, 설정, 선택 영상 항목이 각 콜백을 부르는지 검증"""
        self.menu.act_refresh.trigger()
        self.menu.act_compare.trigger()
        self.menu.act_open_settings.trigger()
        self.menu.act_play_selected.trigger()
        self.menu.act_preview_selected.trigger()
        self.menu.act_reveal_selected.trigger()
        self.assertEqual(
            self.fired, ["refresh", "compare", "settings", "play", "preview", "reveal"]
        )

    def test_compare_item_shares_the_row_menu_label(self) -> None:
        """전후 비교 항목이 표 우클릭 메뉴와 같은 이름, 설명을 쓰는지 검증"""
        self.assertEqual(self.menu.act_compare.text(), COMPARE_MENU_TEXT)
        self.assertEqual(
            self.menu.act_compare.statusTip(),
            "현재 영상의 전후 비교 창을 열거나 미리 보기로 전환합니다.",
        )

    def test_preview_settings_item_uses_the_preview_window_description(self) -> None:
        """미리 보기 설정 항목 설명이 설정 패널이 아니라 미리 보기 창 표시 방식을 가리키는지 검증"""
        self.assertEqual(
            self.menu.act_preview_settings.statusTip(),
            "미리 보기 창의 표시 방식을 설정합니다.",
        )

    def test_settings_item_is_the_environment_settings_entry(self) -> None:
        """설정 항목이 마지막 탭에서 열리는 환경 설정 명령 하나로 모였는지 검증"""
        self.assertEqual(self.menu.act_open_settings.text(), "설정...")
        self.assertIs(self.menu.act_open_settings, self.ctx.actions["edit.open_settings"])
        for removed in ("환경 설정...", "판별 기준 조정...", "단축키 설정..."):
            with self.subTest(removed=removed):
                self.assertNotIn(removed, self._items())

    def test_data_cleanup_item_keeps_its_label_and_description(self) -> None:
        """데이터 정리 항목 문구와 상태 안내가 그대로 유지되는지 검증"""
        self.assertEqual(self.menu.act_open_data_cleanup.text(), DATA_CLEANUP_TEXT)
        self.assertEqual(self.menu.act_open_data_cleanup.statusTip(), DATA_CLEANUP_DESCRIPTION)

    def test_menu_items_are_not_duplicated(self) -> None:
        """각 항목 문구가 메뉴에 한 번만 올라가는지 검증"""
        texts = [action.text() for action in self.file_menu.actions() if not action.isSeparator()]
        self.assertEqual(len(texts), len(set(texts)))


if __name__ == "__main__":
    unittest.main(verbosity=2)

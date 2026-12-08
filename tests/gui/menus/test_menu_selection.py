"""인코딩 메뉴에 붙는 직접 지정 항목(출력 해상도, 크기 조절 방식, 모두 해제) 구성과 콜백 연결 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMainWindow

from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY, ENCODE_EXCLUDE_KEY
from src.gui.menus.manual_target_menu import (
    ENCODE_DESIGNATION_LABEL,
    ENCODE_EXCLUDE_LABEL,
    MANUAL_TARGET_AUTO_LABEL,
    MANUAL_TARGET_CLEAR_ALL_LABEL,
    MANUAL_TARGET_MENU_TIP,
    MANUAL_TARGET_MENU_TITLE,
    fill_manual_target_menu,
)
from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_encode import build_encode_menu
from src.gui.menus.menu_selection import (
    build_selection_actions,
    sync_encode_designation_actions,
)
from src.gui.menus.scale_algorithm_menu import SCALE_ALGORITHM_MENU_TITLE
from tests._factories import make_eval
from tests._gui_helpers import make_menu_callbacks, menu_bar_of

_APP = QApplication.instance() or QApplication([])


class SelectionActionsTests(unittest.TestCase):
    """직접 지정 항목의 순서와 콜백 연결을 검증"""

    def setUp(self) -> None:
        self.window = QMainWindow()
        self.addCleanup(self.window.deleteLater)
        self.callbacks = make_menu_callbacks()
        self.ctx = MenuContext(self.window)
        self.encode = build_encode_menu(
            self.ctx, menu_bar_of(self.window), self.callbacks
        )
        self.actions = build_selection_actions(
            self.ctx, self.encode.menu, self.callbacks, lambda: None, lambda: None
        )
        self.menu_texts = [a.text() for a in self.encode.menu.actions() if not a.isSeparator()]

    def test_encode_designation_items_sit_above_the_resolution_submenu(self) -> None:
        """인코딩 지정, 인코딩 제외가 해상도 하위 메뉴 앞의 최상위 항목으로 붙는지 검증"""
        self.assertIn(ENCODE_DESIGNATION_LABEL, self.menu_texts)
        self.assertIn(ENCODE_EXCLUDE_LABEL, self.menu_texts)
        submenu_index = self.menu_texts.index(MANUAL_TARGET_MENU_TITLE)
        self.assertEqual(
            self.menu_texts[submenu_index - 2 : submenu_index],
            [ENCODE_DESIGNATION_LABEL, ENCODE_EXCLUDE_LABEL],
        )
        # - 최상위 항목이므로 하위 메뉴 객체가 아니라 체크 가능한 액션
        self.assertTrue(self.actions.encode_designation_actions[ENCODE_DESIGNATION_KEY].isCheckable())
        self.assertIsNone(self.actions.encode_designation_actions[ENCODE_EXCLUDE_KEY].menu())

    def test_resolution_submenu_has_no_encode_designation_items(self) -> None:
        """해상도 하위 메뉴가 인코딩 지정, 인코딩 제외를 더 이상 담지 않는지 검증"""
        fill_manual_target_menu(
            self.actions.manual_target_menu,
            [make_eval()],
            lambda _value: None,
            include_encode_designation=False,
            note_encode_replacement=True,
        )
        texts = [
            action.text() for action in self.actions.manual_target_menu.actions()
            if not action.isSeparator()
        ]
        self.assertNotIn(ENCODE_DESIGNATION_LABEL, texts)
        self.assertNotIn(ENCODE_EXCLUDE_LABEL, texts)
        self.assertIn(MANUAL_TARGET_AUTO_LABEL, texts)
        # - 하위 메뉴 항목 툴팁으로 해상도 선택이 두 지정을 대체한다는 안내를 보여 줌
        submenu_action = self.actions.manual_target_menu.menuAction()
        assert submenu_action is not None
        self.assertEqual(submenu_action.toolTip(), MANUAL_TARGET_MENU_TIP)

    def test_encode_designation_items_call_the_manual_target_callback(self) -> None:
        """두 최상위 항목이 해상도 지정과 같은 on_set_manual_target 콜백으로 값을 넘기는지 검증"""
        chosen: list[str | None] = []
        self.callbacks.on_set_manual_target = chosen.append
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        ctx = MenuContext(window)
        encode = build_encode_menu(ctx, menu_bar_of(window), self.callbacks)
        actions = build_selection_actions(
            ctx, encode.menu, self.callbacks, lambda: None, lambda: None
        )
        actions.encode_designation_actions[ENCODE_DESIGNATION_KEY].trigger()
        actions.encode_designation_actions[ENCODE_EXCLUDE_KEY].trigger()
        self.assertEqual(chosen, [ENCODE_DESIGNATION_KEY, ENCODE_EXCLUDE_KEY])

    def test_sync_follows_the_selected_rows_value(self) -> None:
        """선택 행이 모두 같은 값이면 그 최상위 항목만 체크되고, 섞이면 둘 다 해제되는지 검증"""
        designated = make_eval(manual_target=ENCODE_DESIGNATION_KEY)
        sync_encode_designation_actions(
            self.actions.encode_designation_actions,
            [designated],
            shortcuts={},
        )
        self.assertTrue(
            self.actions.encode_designation_actions[ENCODE_DESIGNATION_KEY].isChecked()
        )
        self.assertFalse(
            self.actions.encode_designation_actions[ENCODE_EXCLUDE_KEY].isChecked()
        )
        sync_encode_designation_actions(
            self.actions.encode_designation_actions,
            [designated, make_eval()],
            shortcuts={},
        )
        self.assertFalse(
            any(a.isChecked() for a in self.actions.encode_designation_actions.values())
        )

    def test_encode_designation_menu_bar_actions_keep_labels_and_icons(self) -> None:
        """메뉴 막대의 두 항목이 체크 가능한 문구와 테마 아이콘 등록을 그대로 유지하는지 검증

        - 메뉴 막대 아이콘은 창 생성 뒤 테마 적용 단계에서 등록 목록으로 입히므로 등록 상태를 확인
        """
        for value, label, icon_name in (
            (ENCODE_DESIGNATION_KEY, ENCODE_DESIGNATION_LABEL, "encode-clapper"),
            (ENCODE_EXCLUDE_KEY, ENCODE_EXCLUDE_LABEL, "ban"),
        ):
            action = self.actions.encode_designation_actions[value]
            self.assertEqual(action.text(), label)
            self.assertTrue(action.isCheckable())
            self.assertIn((action, icon_name), self.ctx.icon_targets)

    def test_sync_shows_the_assigned_shortcut_key(self) -> None:
        """단축키를 배정하면 두 최상위 항목 문구에 탭 뒤 키가 붙는지 검증"""
        sync_encode_designation_actions(
            self.actions.encode_designation_actions,
            [make_eval()],
            shortcuts={"manual_target.encode": "Ctrl+Alt+E"},
        )
        self.assertEqual(
            self.actions.encode_designation_actions[ENCODE_DESIGNATION_KEY].text(),
            f"{ENCODE_DESIGNATION_LABEL}\tCtrl+Alt+E",
        )

    def test_manual_target_and_scale_algorithm_submenus_are_adjacent(self) -> None:
        """크기 조절 방식 지정이 출력 해상도 지정 바로 아래에 붙는지 검증"""
        self.assertIn(SCALE_ALGORITHM_MENU_TITLE, self.menu_texts)
        index = self.menu_texts.index(SCALE_ALGORITHM_MENU_TITLE)
        self.assertEqual(self.menu_texts[index - 1], MANUAL_TARGET_MENU_TITLE)

    def test_clear_all_sits_below_both_submenus_and_outside_them(self) -> None:
        """직접 지정 모두 해제가 두 하위 메뉴 밖 인코딩 메뉴의 그 아래로 붙는지 검증"""
        index = self.menu_texts.index(MANUAL_TARGET_CLEAR_ALL_LABEL)
        self.assertEqual(self.menu_texts[index - 1], SCALE_ALGORITHM_MENU_TITLE)
        manual_submenu = self.actions.manual_target_menu
        self.assertNotIn(
            MANUAL_TARGET_CLEAR_ALL_LABEL, [a.text() for a in manual_submenu.actions()]
        )
        scale_submenu = self.actions.scale_algorithm_menu
        self.assertNotIn(
            MANUAL_TARGET_CLEAR_ALL_LABEL, [a.text() for a in scale_submenu.actions()]
        )

    def test_clear_all_action_calls_its_callback(self) -> None:
        """직접 지정 모두 해제 항목이 콜백을 호출하는지 검증"""
        cleared: list[bool] = []
        self.callbacks.on_clear_manual_targets = lambda: cleared.append(True)
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        ctx = MenuContext(window)
        encode = build_encode_menu(ctx, menu_bar_of(window), self.callbacks)
        actions = build_selection_actions(
            ctx, encode.menu, self.callbacks, lambda: None, lambda: None
        )
        actions.act_clear_manual_targets.trigger()
        self.assertEqual(cleared, [True])

    def test_preview_settings_and_copy_items_left_the_edit_menu(self) -> None:
        """미리 보기 설정과 복사, 예외 규칙 항목이 이 모듈에서 빠졌는지 검증"""
        self.assertFalse(hasattr(self.actions, "act_preview_settings"))
        self.assertFalse(hasattr(self.actions, "act_copy_names"))
        self.assertFalse(hasattr(self.actions, "act_add_exception"))

    def test_submenu_refill_signals_are_connected(self) -> None:
        """두 하위 메뉴가 열릴 때 호출자가 항목을 다시 채우도록 신호가 연결되는지 검증"""
        seen: list[str] = []
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        ctx = MenuContext(window)
        encode = build_encode_menu(ctx, menu_bar_of(window), self.callbacks)
        actions = build_selection_actions(
            ctx,
            encode.menu,
            self.callbacks,
            lambda: seen.append("manual"),
            lambda: seen.append("scale"),
        )
        actions.manual_target_menu.aboutToShow.emit()
        actions.scale_algorithm_menu.aboutToShow.emit()
        self.assertEqual(seen, ["manual", "scale"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

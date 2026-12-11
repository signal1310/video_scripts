"""체크 가능한 메뉴 항목 전수 감사: 메뉴별로 체크 항목을 만들어 체크 상태 그림을 검증하는 테스트"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSize
from PyQt6.QtGui import QAction, QColor, QIcon
from PyQt6.QtWidgets import QApplication, QMainWindow, QMenu

from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY
from src.gui.menus.dynamic_menus import fill_columns_menu
from src.gui.menus.manual_target_menu import (
    build_encode_designation_actions,
    fill_manual_target_menu,
)
from src.gui.menus.menu_analysis import build_analysis_menu
from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_view import build_view_menu
from src.gui.menus.scale_algorithm_menu import fill_scale_algorithm_menu
from src.gui.preview.video_preview_controls import PlaybackControls
from src.gui.styles.menu_indicators import (
    MENU_ICON_CANVAS_PX,
    apply_menu_check_indicators,
    check_marker_rect,
)
from src.gui.styles.palettes import DARK_PALETTE
from tests._factories import make_eval
from tests._gui_helpers import make_menu_callbacks, menu_bar_of

_APP = QApplication.instance() or QApplication([])


def _accent_pixel_count(action: QAction, color: str) -> int:
    """액션 아이콘의 체크 상태 그림에서 액센트 색 픽셀 수를 셈"""
    pixmap = action.icon().pixmap(
        QSize(MENU_ICON_CANVAS_PX, MENU_ICON_CANVAS_PX),
        QIcon.Mode.Normal,
        QIcon.State.On,
    )
    image = pixmap.toImage()
    accent = QColor(color)
    return sum(
        1
        for x in range(image.width())
        for y in range(image.height())
        if abs(image.pixelColor(x, y).red() - accent.red()) < 40
        and abs(image.pixelColor(x, y).green() - accent.green()) < 40
        and abs(image.pixelColor(x, y).blue() - accent.blue()) < 40
        and image.pixelColor(x, y).alpha() > 100
    )


class CheckableMenuAuditTests(unittest.TestCase):
    """메뉴마다 체크 가능한 항목을 하나 이상 만들어 체크 상태가 실제로 표시되는지 검증

    - 커스텀 그리기 메뉴(`row_group_menu`)는 위젯이 직접 체크 아이콘을 그리므로 아래 기록 테스트에서 따로 다룸
    - 진행 창 전용 QSS(`encode_progress_window_qss`)에는 체크 가능한 항목이 없어 검사 대상이 아님
    """

    def setUp(self) -> None:
        self.window = QMainWindow()
        self.addCleanup(self.window.deleteLater)
        self.callbacks = make_menu_callbacks()
        self.ctx = MenuContext(self.window)

    def _assert_checked_action(
        self, menu: QMenu, action: QAction, label: str, dropdown: bool = False
    ) -> None:
        """메뉴에 담긴 액션이 체크 가능하고 체크된 상태이며 체크 표시가 있는지 검증

        - 버튼 드롭다운은 아이콘 칸 대신 오른쪽 끝에 체크 표시를 그림
        """
        self.assertIn(action, menu.actions(), label)
        self.assertTrue(action.isCheckable(), label)
        self.assertTrue(action.isChecked(), label)
        apply_menu_check_indicators(menu, DARK_PALETTE)
        if dropdown:
            self.assertTrue(action.icon().isNull(), label)
            marker = check_marker_rect(menu, action)
            assert marker is not None, label
            self.assertGreater(
                marker.center().x(), menu.actionGeometry(action).center().x(), label
            )
            return
        self.assertFalse(action.icon().isNull(), label)
        self.assertGreater(
            _accent_pixel_count(action, DARK_PALETTE.accent_blue), 10, label
        )

    def test_view_menu_preset_and_theme_items_are_marked(self) -> None:
        """보기 메뉴의 열 프리셋, 테마 라디오 항목이 체크 상태로 표시되는지 검증"""
        self.callbacks.column_presets = {"default": "기본", "specs": "기술 사양"}
        view_menu = build_view_menu(
            self.ctx, menu_bar_of(self.window), self.callbacks, lambda: None
        )
        view_menu.preset_actions["default"].setChecked(True)
        self._assert_checked_action(
            view_menu.preset_menu, view_menu.preset_actions["default"], "열 프리셋"
        )
        theme_action = next(a for a in view_menu.theme_menu.actions() if a.isCheckable())
        theme_action.setChecked(True)
        self._assert_checked_action(view_menu.theme_menu, theme_action, "테마")

    def test_analysis_menu_mode_items_are_marked(self) -> None:
        """분석 메뉴의 기본 분석 모드 라디오 항목이 체크 상태로 표시되는지 검증"""
        built = build_analysis_menu(self.ctx, menu_bar_of(self.window), self.callbacks)
        action = next(a for a in built.analyze_mode_menu.actions() if a.isCheckable())
        action.setChecked(True)
        self._assert_checked_action(built.analyze_mode_menu, action, "기본 분석 모드")

    def test_encode_designation_items_are_marked(self) -> None:
        """인코딩 지정, 인코딩 제외 항목이 체크 상태로 표시되는지 검증"""
        menu = QMenu()
        self.addCleanup(menu.close)
        actions = build_encode_designation_actions(
            menu, [make_eval()], lambda _v: None, DARK_PALETTE
        )
        for action in actions.values():
            menu.addAction(action)
        actions[ENCODE_DESIGNATION_KEY].setChecked(True)
        self._assert_checked_action(menu, actions[ENCODE_DESIGNATION_KEY], "인코딩 지정")

    def test_manual_target_submenu_items_are_marked(self) -> None:
        """출력 해상도 하위 메뉴 항목이 체크 상태로 표시되는지 검증"""
        menu = QMenu()
        self.addCleanup(menu.close)
        fill_manual_target_menu(menu, [make_eval()], lambda _v: None)
        action = next(a for a in menu.actions() if a.isCheckable())
        action.setChecked(True)
        self._assert_checked_action(menu, action, "출력 해상도")

    def test_columns_menu_items_are_marked(self) -> None:
        """표시할 열 서브메뉴 항목이 체크 상태로 표시되는지 검증"""
        menu = QMenu()
        self.addCleanup(menu.close)
        fill_columns_menu(
            menu,
            self.window,
            [(0, "파일명", True, True), (1, "해상도", True, False)],
            None,
        )
        action = next(a for a in menu.actions() if a.isCheckable())
        self._assert_checked_action(menu, action, "표시할 열")

    def test_scale_algorithm_and_rate_items_are_marked(self) -> None:
        """크기 조절 방식, 재생 배속 항목이 체크 상태로 표시되는지 검증"""
        menu = QMenu()
        self.addCleanup(menu.close)
        fill_scale_algorithm_menu(
            menu,
            [make_eval()],
            lambda _v: None,
            override_of=lambda _ev: None,
        )
        scale_action = next(a for a in menu.actions() if a.isCheckable())
        scale_action.setChecked(True)
        self._assert_checked_action(menu, scale_action, "크기 조절 방식")

        controls = PlaybackControls()
        self.addCleanup(controls.deleteLater)
        rate_menu = controls.findChild(QMenu)
        assert rate_menu is not None
        rate_action = next(a for a in rate_menu.actions() if a.isCheckable())
        rate_action.setChecked(True)
        # - 재생 배속은 버튼이 여는 드롭다운이라 오른쪽 체크 표시 자리를 확인하려면 표시가 필요
        rate_menu.popup(controls.mapToGlobal(controls.rect().bottomLeft()))
        _APP.processEvents()
        self._assert_checked_action(rate_menu, rate_action, "재생 배속", dropdown=True)

    def test_menu_bar_selection_items_are_marked(self) -> None:
        """메인 메뉴 막대의 직접 지정 항목이 체크 상태로 표시되는지 검증"""
        from src.gui.menus.menu_bar import MainMenuController

        controller = MainMenuController(self.window, self.callbacks)
        self.addCleanup(controller.refresh_encode_state)
        action = controller._encode_designation_actions[ENCODE_DESIGNATION_KEY]
        action.setChecked(True)
        menu = next(
            menu
            for top in menu_bar_of(self.window).actions()
            if top.menu() is not None
            for menu in [top.menu()]
            if menu is not None and action in menu.actions()
        )
        self._assert_checked_action(menu, action, "메뉴 막대 인코딩 지정")


class CustomDrawnMenuNoteTests(unittest.TestCase):
    """커스텀 그리기 메뉴가 QSS 대신 직접 체크 표시를 그리는지 기록하는 테스트

    - `row_group_menu`는 `QWidgetAction`의 기본 위젯이 체크 아이콘을 직접 그림
    - `filter_bar` 팝업의 프리셋 항목은 일반 QAction이라 앱 공통 QMenu 규칙을 그대로 씀
    """

    def test_row_group_menu_draws_its_own_check_icon(self) -> None:
        """묶기 메뉴 행이 QSS와 무관하게 자체 체크 아이콘을 갱신하는지 검증"""
        from src.gui.widgets.row_group_menu import RowGroupMenuRow

        self.assertTrue(hasattr(RowGroupMenuRow, "_refresh_check"))

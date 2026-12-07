"""선택 영상 직접 지정(출력 해상도, 크기 조절 방식)과 모두 해제 항목을 인코딩 메뉴에 조립하는 모듈"""

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QMenu

from src.gui.menus.manual_target_menu import (
    MANUAL_TARGET_CLEAR_ALL_LABEL,
    MANUAL_TARGET_CLEAR_ALL_TIP,
    MANUAL_TARGET_MENU_TITLE,
)
from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_callbacks import MenuBarCallbacks
from src.gui.menus.scale_algorithm_menu import SCALE_ALGORITHM_MENU_TITLE


@dataclass(frozen=True)
class SelectionActions:
    """직접 지정 항목이 만든 액션과 서브메뉴 두 개"""

    manual_target_menu: QMenu
    scale_algorithm_menu: QMenu
    act_clear_manual_targets: QAction


def build_selection_actions(
    ctx: MenuContext,
    menu: QMenu,
    callbacks: MenuBarCallbacks,
    on_manual_target_about_to_show: Callable[[], None],
    on_scale_algorithm_about_to_show: Callable[[], None],
) -> SelectionActions:
    """직접 지정 항목을 주어진 메뉴 끝에 추가하며, 서브메뉴는 열릴 때마다 호출자가 채움"""
    manual_target_menu = menu.addMenu(MANUAL_TARGET_MENU_TITLE)
    assert manual_target_menu is not None
    manual_target_menu.aboutToShow.connect(on_manual_target_about_to_show)
    ctx.register_icon(manual_target_menu, "monitor")
    scale_algorithm_menu = menu.addMenu(SCALE_ALGORITHM_MENU_TITLE)
    assert scale_algorithm_menu is not None
    scale_algorithm_menu.aboutToShow.connect(on_scale_algorithm_about_to_show)
    ctx.register_icon(scale_algorithm_menu, "sliders")
    # - 두 하위 메뉴 밖에 두어 이름과 위치가 출력 해상도뿐 아니라 세 지정을 모두 해제함을 드러냄
    act_clear_manual_targets = ctx.create_action(
        MANUAL_TARGET_CLEAR_ALL_LABEL,
        callbacks.on_clear_manual_targets,
        action_id="manual_target.clear_all",
        icon_name="x",
        status_tip=MANUAL_TARGET_CLEAR_ALL_TIP,
    )
    menu.addAction(act_clear_manual_targets)
    return SelectionActions(
        manual_target_menu=manual_target_menu,
        scale_algorithm_menu=scale_algorithm_menu,
        act_clear_manual_targets=act_clear_manual_targets,
    )


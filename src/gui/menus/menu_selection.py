"""선택 영상 직접 지정(인코딩 지정, 인코딩 제외, 출력 해상도, 크기 조절 방식)과 모두 해제 항목을 인코딩 메뉴에 조립하는 모듈"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QMenu

from src.core.config import RESULT_POLICY_ARCHIVE
from src.core.models import VideoEvaluation
from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY, ENCODE_EXCLUDE_KEY
from src.gui.menus.manual_target_menu import (
    ENCODE_DESIGNATION_LABEL,
    ENCODE_EXCLUDE_LABEL,
    ENCODE_EXCLUDE_TIP,
    MANUAL_TARGET_CLEAR_ALL_LABEL,
    MANUAL_TARGET_CLEAR_ALL_TIP,
    MANUAL_TARGET_MENU_TIP,
    MANUAL_TARGET_MENU_TITLE,
    apply_encode_designation_action,
    encode_designation_options,
    encode_designation_tip,
    manual_target_action_id,
)
from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_callbacks import MenuBarCallbacks
from src.gui.menus.scale_algorithm_menu import SCALE_ALGORITHM_MENU_TITLE


@dataclass(frozen=True)
class SelectionActions:
    """직접 지정 항목이 만든 액션과 서브메뉴 두 개

    - encode_designation은 인코딩 지정, 인코딩 제외 최상위 액션. 해상도 하위 메뉴 앞에 같은 높이로 둠
    """

    manual_target_menu: QMenu
    scale_algorithm_menu: QMenu
    act_clear_manual_targets: QAction
    encode_designation_actions: dict[str, QAction]


def _encode_designation_slot(callbacks: MenuBarCallbacks, value: str) -> Callable[[], None]:
    """인코딩 지정, 인코딩 제외 항목이 실행할 콜백. 반환값은 쓰지 않으므로 None으로 맞춤"""

    def run() -> None:
        callbacks.on_set_manual_target(value)

    return run


def _encode_designation_action(
    ctx: MenuContext,
    callbacks: MenuBarCallbacks,
    *,
    value: str,
    label: str,
    tip: str,
    action_id: str,
) -> QAction:
    """인코딩 지정, 인코딩 제외 최상위 체크 액션 생성. 실행은 컨트롤러의 단일 진입점을 거침"""
    act = ctx.create_action(
        label,
        _encode_designation_slot(callbacks, value),
        action_id=action_id,
        icon_name="encode-clapper" if value == ENCODE_DESIGNATION_KEY else "ban",
        status_tip=tip,
    )
    act.setCheckable(True)
    return act


def build_selection_actions(
    ctx: MenuContext,
    menu: QMenu,
    callbacks: MenuBarCallbacks,
    on_manual_target_about_to_show: Callable[[], None],
    on_scale_algorithm_about_to_show: Callable[[], None],
    *,
    result_policy: str = RESULT_POLICY_ARCHIVE,
) -> SelectionActions:
    """직접 지정 항목을 주어진 메뉴 끝에 추가하며, 서브메뉴는 열릴 때마다 호출자가 채움

    - 인코딩 지정, 인코딩 제외는 해상도 하위 메뉴 안이 아니라 그 앞 같은 높이의 항목으로 둠
    - 메뉴는 이미 창 열기와 직접 지정을 가르는 구분선을 담고 있으므로 앞에 구분선을 더 넣지 않고,
      두 값이 영상 하나에 하나만 저장되므로 해상도 하위 메뉴 앞에만 구분선을 하나 둠
    """
    encode_action = _encode_designation_action(
        ctx,
        callbacks,
        value=ENCODE_DESIGNATION_KEY,
        label=ENCODE_DESIGNATION_LABEL,
        tip=encode_designation_tip(result_policy),
        action_id=manual_target_action_id(ENCODE_DESIGNATION_KEY),
    )
    exclude_action = _encode_designation_action(
        ctx,
        callbacks,
        value=ENCODE_EXCLUDE_KEY,
        label=ENCODE_EXCLUDE_LABEL,
        tip=ENCODE_EXCLUDE_TIP,
        action_id=manual_target_action_id(ENCODE_EXCLUDE_KEY),
    )
    menu.addAction(encode_action)
    menu.addAction(exclude_action)
    menu.addSeparator()
    manual_target_menu = menu.addMenu(MANUAL_TARGET_MENU_TITLE)
    assert manual_target_menu is not None
    manual_target_menu.aboutToShow.connect(on_manual_target_about_to_show)
    manual_target_menu.setToolTipsVisible(True)
    # - 하위 메뉴 자체의 안내는 메뉴가 아니라 그 메뉴 항목 액션의 툴팁으로 보여야 호버에서 읽힘
    menu_action = manual_target_menu.menuAction()
    assert menu_action is not None
    menu_action.setToolTip(MANUAL_TARGET_MENU_TIP)
    menu_action.setStatusTip(MANUAL_TARGET_MENU_TIP)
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
        encode_designation_actions={
            ENCODE_DESIGNATION_KEY: encode_action,
            ENCODE_EXCLUDE_KEY: exclude_action,
        },
    )


def sync_encode_designation_actions(
    actions: dict[str, QAction],
    evals: Sequence[VideoEvaluation],
    *,
    shortcuts: Mapping[str, str],
    blocked_reason: str = "",
    result_policy: str = RESULT_POLICY_ARCHIVE,
) -> None:
    """메뉴를 열 때 선택 행의 직접 지정 값과 단축키 표시에 맞춰 두 최상위 항목 상태를 갱신

    - blocked_reason은 선택과 별개로 막는 사유(작업 중)로, 있으면 두 항목을 비활성으로 두고 그 사유를 툴팁에 씀
    """
    for option in encode_designation_options(evals):
        assert option.value is not None
        apply_encode_designation_action(
            actions[option.value],
            option,
            shortcuts.get(manual_target_action_id(option.value), ""),
            blocked_reason=blocked_reason,
            result_policy=result_policy,
        )


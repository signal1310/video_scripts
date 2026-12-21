"""영상별 크기 조절 방식 지정 하위 메뉴의 항목 상태 규칙과 메뉴 구성 모듈"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import QMenu

from src.core.models import VideoEvaluation
from src.core.resolution_tiers import SCALE_ALGORITHM_BY_VALUE, SCALE_ALGORITHMS
from src.gui.menus.manual_target_menu import menu_text
from src.gui.menus.menu_base import add_menu_intro

SCALE_ALGORITHM_MENU_TITLE: str = "크기 조절 방식 지정"
SCALE_ALGORITHM_MENU_TIP: str = (
    "크기 조절 방식을 선택하면 이 영상에만 적용되며 자동은 지정을 해제해 설정의 방식을 따릅니다."
)
SCALE_ALGORITHM_GROUP_NAME: str = "ScaleAlgorithmActionGroup"
SCALE_ALGORITHM_AUTO_LABEL: str = "자동"
SCALE_ALGORITHM_AUTO_TIP: str = "설정의 크기 조절 방식을 따릅니다."

OverrideLookup = Callable[[str], "str | None"]


@dataclass(frozen=True, slots=True)
class ScaleAlgorithmOption:
    """크기 조절 방식 메뉴 항목 하나의 값, 표시 문구, 체크 상태와 툴팁"""

    value: str | None
    label: str
    checked: bool
    tooltip: str


def scale_algorithm_action_id(value: str | None) -> str:
    """지정 값을 단축키 명령 ID로 변환하며 자동 해제는 None으로 표현"""
    if value is None:
        return "scale_algorithm.auto"
    return f"scale_algorithm.{value}"


def scale_algorithm_label(value: str | None) -> str:
    """지정 값의 표시 문구, 자동은 None으로 표현하고 표시 이름은 규격 정의를 그대로 씀"""
    if value is None:
        return SCALE_ALGORITHM_AUTO_LABEL
    algorithm = SCALE_ALGORITHM_BY_VALUE.get(value)
    return algorithm.label if algorithm is not None else value


def scale_algorithm_history_label(value: str | None, count: int) -> str:
    """되돌리기 스택에 표시할 크기 조절 방식 지정 단계 라벨, 적용한 영상 수를 함께 표시"""
    return f"{SCALE_ALGORITHM_MENU_TITLE} ({scale_algorithm_label(value)}, {count}개)"


def _common_value(
    evals: Sequence[VideoEvaluation], override_of: OverrideLookup
) -> tuple[bool, str | None]:
    """선택 행이 모두 같은 지정 값을 쓰는지와 그 값. 지정이 하나도 없으면 (False, None)"""
    values = [override_of(ev.video.filename) for ev in evals]
    if not values or any(value != values[0] for value in values):
        return (False, None)
    return (True, values[0])


def build_scale_algorithm_options(
    evals: Sequence[VideoEvaluation], override_of: OverrideLookup
) -> list[ScaleAlgorithmOption]:
    """선택 행 기준으로 자동과 보간 방식 항목의 체크 상태를 계산

    - 선택 행이 모두 같은 지정을 쓰면 그 항목만 체크하고, 섞여 있으면 모두 해제
    - 지정이 없는 행만 있으면 자동을 체크(설정의 전역 방식을 따름)
    """
    common, value = _common_value(evals, override_of)
    options = [
        ScaleAlgorithmOption(
            None, SCALE_ALGORITHM_AUTO_LABEL, common and value is None, SCALE_ALGORITHM_AUTO_TIP
        )
    ]
    for algorithm in SCALE_ALGORITHMS:
        options.append(
            ScaleAlgorithmOption(
                algorithm.value, algorithm.label, common and value == algorithm.value, algorithm.tooltip
            )
        )
    return options


def fill_scale_algorithm_menu(
    menu: QMenu,
    evals: Sequence[VideoEvaluation],
    on_select: Callable[[str | None], object],
    *,
    override_of: OverrideLookup,
    shortcuts: Mapping[str, str] | None = None,
    intro_tip: str = "",
    blocked_reason: str = "",
) -> None:
    """하위 메뉴 항목을 다시 구성하고, 단축키가 있으면 항목 오른쪽에 표시

    - intro_tip이 비어 있지 않으면 맨 위에 클릭되지 않는 설명 줄과 구분선을 둠
    - blocked_reason이 비어 있지 않으면 모든 항목을 비활성으로 두고 그 사유를 툴팁으로 보여 줌
    """
    menu.clear()
    if intro_tip:
        add_menu_intro(menu, intro_tip)
    keys: Mapping[str, str] = shortcuts or {}
    # - 하나만 고르는 항목이므로, 다시 채울 때도 같은 배타 그룹을 재사용
    group = menu.findChild(QActionGroup, SCALE_ALGORITHM_GROUP_NAME)
    if group is None:
        group = QActionGroup(menu)
        group.setObjectName(SCALE_ALGORITHM_GROUP_NAME)
        group.setExclusive(True)
    for option in build_scale_algorithm_options(evals, override_of):
        act = QAction(
            menu_text(option.label, keys.get(scale_algorithm_action_id(option.value), "")), menu
        )
        act.setCheckable(True)
        act.setChecked(option.checked)
        # - 선택한 영상이 없으면 눌러도 적용할 대상이 없으므로 출력 해상도 지정 메뉴처럼 항목을 비활성
        act.setEnabled(bool(evals) and not blocked_reason)
        tip = blocked_reason or option.tooltip
        act.setToolTip(tip)
        act.setStatusTip(tip)
        act.triggered.connect(lambda _checked=False, v=option.value: on_select(v))
        group.addAction(act)
        menu.addAction(act)

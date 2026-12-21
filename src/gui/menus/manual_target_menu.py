"""영상별 직접 지정(인코딩 지정, 인코딩 제외, 출력 해상도) 항목 상태 규칙과 메뉴 구성 모듈"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import QMenu

from src.core.config import RESULT_POLICY_ARCHIVE, RESULT_POLICY_REPLACE
from src.core.encode.encode_summary import transform_surge_percent
from src.core.models import VideoEvaluation
from src.core.resolution_tiers import (
    BITRATE_FIT_KEY,
    ENCODE_DESIGNATION_KEY,
    ENCODE_DESIGNATION_KEYS,
    ENCODE_EXCLUDE_KEY,
    KEEP_RESOLUTION_KEY,
    RESOLUTION_TIER_BY_KEY,
    RESOLUTION_TIERS,
    Orientation,
    ResolutionTier,
    is_meaningful_downscale,
)
from src.core.settings.shortcuts import ENCODE_DESIGNATION_TIP_BASE
from src.core.smart_action import SmartAction
from src.gui.menus.menu_base import add_menu_intro
from src.gui.styles.icons import get_icon
from src.gui.styles.palettes import ThemePalette

MANUAL_TARGET_MENU_TITLE: str = "출력 해상도 지정"
MANUAL_TARGET_GROUP_NAME: str = "ManualTargetActionGroup"
MANUAL_TARGET_AUTO_LABEL: str = "자동"
MANUAL_TARGET_KEEP_LABEL: str = "축소 안 함"
MANUAL_TARGET_BITRATE_FIT_LABEL: str = "비트레이트 맞춤"
# - 설정과 무관하게 이 영상에만 비트레이트 맞춤 축소를 적용한다는 안내
MANUAL_TARGET_BITRATE_FIT_TIP: str = (
    "비트레이트가 낮은 영상을 현재 비트레이트에 맞는 크기로 줄입니다. "
    "비트레이트 맞춤 축소 설정이 꺼져 있어도 이 영상에는 적용합니다."
)
MANUAL_TARGET_BITRATE_FIT_NONE_TIP: str = (
    "선택한 영상 중 비트레이트에 맞춰 줄일 수 있는 영상이 없습니다."
)
# - 해상도 선택이 인코딩 지정/제외를 대체한다는 하위 메뉴 안내. 하위 메뉴 제목 툴팁과 `자동` 항목 툴팁에 함께 둠
MANUAL_TARGET_MENU_TIP: str = (
    "출력 해상도를 선택하면 인코딩 지정과 인코딩 제외가 해제되고, 자동은 모두 해제합니다."
)
ENCODE_DESIGNATION_LABEL: str = "인코딩 지정"
ENCODE_DESIGNATION_REPLACE_TIP_TEMPLATE: str = (
    " 원본 용량보다 {percent}% 넘게 커지면 교체 대기로 보류합니다."
)
ENCODE_EXCLUDE_LABEL: str = "인코딩 제외"
ENCODE_EXCLUDE_TIP: str = (
    "자동 판정과 관계없이 이 영상을 인코딩 대상에서 빼고 원본을 보존합니다. 다시 누르면 해제됩니다."
)
MANUAL_TARGET_BUSY_TIP: str = "작업 중에는 직접 지정을 변경할 수 없습니다."
MANUAL_TARGET_CLEAR_ALL_LABEL: str = "직접 지정 모두 해제"
MANUAL_TARGET_CLEAR_ALL_TIP: str = (
    "출력 해상도, 크기 조절 방식, 인코딩 지정, 인코딩 제외를 모두 해제합니다."
)
FRAME_CANDIDATES_LABEL: str = "화질 분석 후보 적용"
FRAME_CANDIDATE_SUFFIX: str = " (축소 후보)"
FRAME_CANDIDATES_TIP: str = (
    "화질 분석에서 축소 후보가 있는 영상의 출력 해상도를 후보 규격으로 지정합니다. "
    "후보가 없거나 예외 규칙, HDR 영상은 건너뜁니다."
)
_SEPARATOR_BEFORE_VALUE: str = RESOLUTION_TIERS[-1].key
_MENU_ICON_SIZE: int = 14
# - 메뉴 막대 항목(menu_selection)과 같은 아이콘을 씀. 인코딩 지정은 단축키 그룹 `encode_designation`과 같은 아이콘
_DESIGNATION_ICONS: dict[str, str] = {
    ENCODE_DESIGNATION_KEY: "encode-clapper",
    ENCODE_EXCLUDE_KEY: "ban",
}
_EXCEPTION_BLOCK_TEXT: str = "예외 규칙 대상이라 처리하지 않습니다."
_HDR_BLOCK_TEXT: str = "HDR 영상은 색 정보 보호를 위해 처리하지 않습니다."
_NO_MEANINGFUL_DOWNSCALE_TEXT: str = "선택한 영상 중 이 규격으로 의미 있게 축소되는 영상이 없습니다."
_BLOCKED_ACTIONS: frozenset[SmartAction] = frozenset(
    {SmartAction.PASS_EXCEPTION, SmartAction.PASS_HDR}
)


def encode_designation_tip(result_policy: str) -> str:
    """인코딩 지정 툴팁. 원본 교체 저장 모드일 때만 급증 보류 기준을 덧붙임"""
    if result_policy != RESULT_POLICY_REPLACE:
        return ENCODE_DESIGNATION_TIP_BASE
    return ENCODE_DESIGNATION_TIP_BASE + ENCODE_DESIGNATION_REPLACE_TIP_TEMPLATE.format(
        percent=transform_surge_percent()
    )


@dataclass(frozen=True, slots=True)
class ManualTargetOption:
    """직접 지정 메뉴 항목 하나의 값, 표시 문구, 활성, 체크 상태와 비활성 사유"""

    value: str | None
    label: str
    enabled: bool
    checked: bool
    tooltip: str


def is_manual_target_blocked(ev: VideoEvaluation) -> bool:
    """예외 규칙, HDR 보존 행은 출력 해상도 판정 대상이 아니므로 규격 지정을 저장하지 않음"""
    return ev.smart_action in _BLOCKED_ACTIONS


def _all_checked(evals: Sequence[VideoEvaluation], value: str | None) -> bool:
    """행이 있고 모두 같은 직접 지정 값일 때만 체크 표시"""
    return bool(evals) and all(ev.manual_target == value for ev in evals)


def _blocked_tooltip(blocked: Sequence[VideoEvaluation]) -> str:
    """보존 대상만 선택했을 때 규격 항목을 비활성화하는 사유, 예외 규칙이 하나라도 있으면 예외 문구 우선"""
    if any(ev.smart_action == SmartAction.PASS_EXCEPTION for ev in blocked):
        return _EXCEPTION_BLOCK_TEXT
    return _HDR_BLOCK_TEXT


def manual_target_action_id(value: str | None) -> str:
    """직접 지정 값을 단축키 명령 ID로 변환하며 자동 해제는 None으로 표현"""
    if value is None:
        return "manual_target.auto"
    if value == KEEP_RESOLUTION_KEY:
        return "manual_target.keep"
    if value == ENCODE_DESIGNATION_KEY:
        return "manual_target.encode"
    return f"manual_target.{value}"


def tier_menu_label(tier: ResolutionTier) -> str:
    """규격 항목 표시 문구, 가로형 기준 박스 크기를 괄호로 덧붙임"""
    box_w, box_h = tier.box(Orientation.LANDSCAPE)
    return f"{tier.display} ({box_w}x{box_h})"


def manual_target_label(value: str | None) -> str:
    """직접 지정 값의 표시 문구, 자동은 None으로 표현"""
    if value is None:
        return MANUAL_TARGET_AUTO_LABEL
    if value == KEEP_RESOLUTION_KEY:
        return MANUAL_TARGET_KEEP_LABEL
    if value == BITRATE_FIT_KEY:
        return MANUAL_TARGET_BITRATE_FIT_LABEL
    if value == ENCODE_DESIGNATION_KEY:
        return ENCODE_DESIGNATION_LABEL
    if value == ENCODE_EXCLUDE_KEY:
        return ENCODE_EXCLUDE_LABEL
    tier = RESOLUTION_TIER_BY_KEY.get(value)
    return tier.display if tier is not None else value


def _manual_target_size(ev: VideoEvaluation) -> tuple[int, int]:
    """규격 판별에 쓰는 활성 화면 크기, 전체 프레임 영상은 원본 크기"""
    frame = ev.active_frame
    return (ev.video.width, ev.video.height) if frame is None else (frame.width, frame.height)


def build_manual_target_options(evals: Sequence[VideoEvaluation]) -> list[ManualTargetOption]:
    """선택 행 기준으로 자동, 축소 안 함, 규격 항목의 활성, 체크, 비활성 사유를 계산

    - 보존 대상(예외 규칙, HDR)만 선택했으면 인코딩 지정, 인코딩 제외, 축소 안 함과 규격 항목을 모두 비활성화
    - 그 규격으로 의미 있게 축소되는 보존 대상이 아닌 행이 하나도 없으면 그 규격 항목만 비활성화
    - 자동은 설정 해제 용도이므로 행이 있으면 항상 활성화
    - 인코딩 지정, 인코딩 제외는 보존 대상이 아닌 행에 판정과 관계없이 지정하고, 선택 행이 모두 그 값이면 체크
    - 규격 판별은 is_meaningful_downscale을 그대로 사용하되 잘라내기 확정 영상은 활성 화면 크기로 판정
    """
    if not evals:
        return [
            ManualTargetOption(ENCODE_DESIGNATION_KEY, ENCODE_DESIGNATION_LABEL, False, False, ""),
            ManualTargetOption(ENCODE_EXCLUDE_KEY, ENCODE_EXCLUDE_LABEL, False, False, ""),
            ManualTargetOption(None, MANUAL_TARGET_AUTO_LABEL, False, False, ""),
            ManualTargetOption(KEEP_RESOLUTION_KEY, MANUAL_TARGET_KEEP_LABEL, False, False, ""),
            ManualTargetOption(BITRATE_FIT_KEY, MANUAL_TARGET_BITRATE_FIT_LABEL, False, False, ""),
            *(
                ManualTargetOption(tier.key, tier_menu_label(tier), False, False, "")
                for tier in reversed(RESOLUTION_TIERS)
            ),
        ]
    blocked = [ev for ev in evals if is_manual_target_blocked(ev)]
    open_evals = [ev for ev in evals if not is_manual_target_blocked(ev)]
    all_blocked_tooltip = _blocked_tooltip(blocked) if not open_evals else ""
    # - 보존 행은 지정 값을 받지 않으므로 체크 기준에서 제외. "자동"은 보존 행의 옛 값도 풀 수 있어 전체 기준이 필요하면 전체, 보존 행만 있으면 전체를 기준으로 함
    auto_basis = open_evals or list(evals)
    options = [
        ManualTargetOption(
            ENCODE_DESIGNATION_KEY,
            ENCODE_DESIGNATION_LABEL,
            bool(open_evals),
            _all_checked(open_evals, ENCODE_DESIGNATION_KEY),
            all_blocked_tooltip,
        ),
        ManualTargetOption(
            ENCODE_EXCLUDE_KEY,
            ENCODE_EXCLUDE_LABEL,
            bool(open_evals),
            _all_checked(open_evals, ENCODE_EXCLUDE_KEY),
            all_blocked_tooltip,
        ),
        ManualTargetOption(None, MANUAL_TARGET_AUTO_LABEL, True, _all_checked(auto_basis, None), ""),
        ManualTargetOption(
            KEEP_RESOLUTION_KEY,
            MANUAL_TARGET_KEEP_LABEL,
            bool(open_evals),
            _all_checked(open_evals, KEEP_RESOLUTION_KEY),
            all_blocked_tooltip,
        ),
    ]
    # - 비트레이트 맞춤은 후보가 있는 행에만 열고, 후보가 있으면 설정과 무관하게 적용됨을 툴팁으로 알림
    has_bitrate_fit = any(ev.bitrate_fit_available for ev in open_evals)
    if has_bitrate_fit:
        bitrate_fit_tip = MANUAL_TARGET_BITRATE_FIT_TIP
    elif open_evals:
        bitrate_fit_tip = MANUAL_TARGET_BITRATE_FIT_NONE_TIP
    else:
        bitrate_fit_tip = all_blocked_tooltip
    options.append(
        ManualTargetOption(
            BITRATE_FIT_KEY,
            MANUAL_TARGET_BITRATE_FIT_LABEL,
            has_bitrate_fit,
            _all_checked(open_evals, BITRATE_FIT_KEY),
            bitrate_fit_tip,
        )
    )
    for tier in reversed(RESOLUTION_TIERS):
        has_meaningful = any(
            is_meaningful_downscale(*_manual_target_size(ev), tier) for ev in open_evals
        )
        if has_meaningful:
            tooltip = ""
        elif open_evals:
            tooltip = _NO_MEANINGFUL_DOWNSCALE_TEXT
        else:
            tooltip = all_blocked_tooltip
        options.append(
            ManualTargetOption(
                tier.key,
                tier_menu_label(tier),
                has_meaningful,
                _all_checked(open_evals, tier.key),
                tooltip,
            )
        )
    return options


def menu_text(label: str, shortcut_key: str) -> str:
    """단축키가 있으면 탭 뒤에 붙여 메뉴 우측에 표시, 표시 전용이며 실제 바인딩은 컨트롤러가 담당"""
    return f"{label}\t{shortcut_key}" if shortcut_key else label


def _action_tip(
    option: ManualTargetOption, *, note_replacement: bool, result_policy: str
) -> str:
    """항목 툴팁: 인코딩 지정/제외는 승인 문구, 해상도를 다루는 메뉴의 `자동`에는 대체 안내를 함께 둠

    - note_replacement가 참이면 해상도 선택이 인코딩 지정/제외를 풀어 낸다는 안내를 `자동` 항목에 붙임
    """
    if option.value == ENCODE_DESIGNATION_KEY:
        return encode_designation_tip(result_policy)
    if option.value == ENCODE_EXCLUDE_KEY:
        return ENCODE_EXCLUDE_TIP
    if note_replacement and option.value is None:
        return MANUAL_TARGET_MENU_TIP
    return option.tooltip


def encode_designation_options(evals: Sequence[VideoEvaluation]) -> list[ManualTargetOption]:
    """최상위 항목으로 둘 인코딩 지정, 인코딩 제외의 활성, 체크, 툴팁을 선택 행 기준으로 계산

    - 하위 메뉴와 같은 build_manual_target_options를 그대로 써서 두 진입점의 상태가 어긋나지 않게 함
    """
    options = {option.value: option for option in build_manual_target_options(evals)}
    return [options[value] for value in ENCODE_DESIGNATION_KEYS]


def apply_encode_designation_action(
    action: QAction,
    option: ManualTargetOption,
    shortcut_key: str,
    *,
    blocked_reason: str = "",
    result_policy: str = RESULT_POLICY_ARCHIVE,
) -> None:
    """최상위 인코딩 지정, 인코딩 제외 항목의 문구, 체크, 활성, 툴팁을 option 값으로 맞춤

    - 메뉴를 열 때마다 상태만 갱신하므로 단축키 바인딩이 걸린 액션을 다시 만들지 않음
    - blocked_reason은 선택과 별개로 막는 사유(작업 중)이며, 있으면 선택과 관계없이 비활성으로 두고 그 사유를 툴팁으로 보여 줌
    """
    tip = blocked_reason or _action_tip(
        option, note_replacement=True, result_policy=result_policy
    )
    action.setText(menu_text(option.label, shortcut_key))
    action.setChecked(option.checked)
    action.setEnabled(option.enabled and not blocked_reason)
    action.setToolTip(tip)
    action.setStatusTip(tip)


def build_encode_designation_actions(
    menu: QMenu,
    evals: Sequence[VideoEvaluation],
    on_select: Callable[[str | None], object],
    palette: ThemePalette,
    *,
    shortcuts: Mapping[str, str] | None = None,
    blocked_reason: str = "",
    result_policy: str = RESULT_POLICY_ARCHIVE,
) -> dict[str, QAction]:
    """행 우클릭 메뉴에 둘 인코딩 지정, 인코딩 제외 최상위 체크 항목을 만들어 값별로 반환

    - 두 값은 영상 하나에 하나만 저장되므로 하위 메뉴가 아니라 같은 높이의 체크 항목으로 둠
    - 실행은 컨트롤러의 request 토글을 그대로 거치므로 하위 메뉴 항목과 같은 진입점을 씀
    - 아이콘은 팔레트를 받아 테마를 따르고, 체크 표시는 Qt 기본 표시를 그대로 씀
    - blocked_reason(작업 중)이 있으면 선택과 관계없이 두 항목을 비활성으로 두고 그 사유를 툴팁에 씀
    """
    keys = shortcuts or {}
    actions: dict[str, QAction] = {}
    for option in encode_designation_options(evals):
        assert option.value is not None
        act = QAction(get_icon(_DESIGNATION_ICONS[option.value], palette=palette, size=_MENU_ICON_SIZE), "", menu)
        act.setCheckable(True)
        apply_encode_designation_action(
            act,
            option,
            keys.get(manual_target_action_id(option.value), ""),
            blocked_reason=blocked_reason,
            result_policy=result_policy,
        )
        act.triggered.connect(lambda _checked=False, v=option.value: on_select(v))
        actions[option.value] = act
    return actions


def fill_manual_target_menu(
    menu: QMenu,
    evals: Sequence[VideoEvaluation],
    on_select: Callable[[str | None], object],
    *,
    on_clear_all: Callable[[], None] | None = None,
    on_apply_candidates: Callable[[], None] | None = None,
    shortcuts: Mapping[str, str] | None = None,
    candidate_tier: str | None = None,
    include_encode_designation: bool = True,
    hide_bitrate_fit: bool = False,
    note_encode_replacement: bool = False,
    intro_tip: str = "",
    blocked_reason: str = "",
    result_policy: str = RESULT_POLICY_ARCHIVE,
) -> None:
    """하위 메뉴 항목을 다시 구성하고, 화질 분석 후보 적용과 전체 해제 항목은 지정 시에만 추가

    - candidate_tier는 화질 분석 축소 후보 규격으로, 그 항목에 (축소 후보) 표기를 덧붙임
    - include_encode_designation이 거짓이면 `인코딩 지정`, `인코딩 제외` 항목을 빼고, 그 값으로 지정된 행은 자동으로 봄
      (전후 비교 창의 출력 드롭다운은 해상도만 다루므로 인코딩 지정과 제외를 보이지 않음)
    - hide_bitrate_fit이 참이면 고정 규격만 보이는 메뉴이므로 `비트레이트 맞춤` 항목을 빼고, 그 값으로 지정된 행은 자동으로 봄
    - note_encode_replacement가 참이면 인코딩 지정/제외가 하위 메뉴 밖에 있을 때 `자동` 툴팁으로 대체 관계를 알림
    - intro_tip이 비어 있지 않으면 맨 위에 클릭되지 않는 설명 줄과 구분선을 둠
    - 구분선은 항목 위치가 아니라 값으로 정해, 인코딩 지정/제외를 빼도 규격 묶음 앞에 한 번만 들어감
    - blocked_reason이 비어 있지 않으면 선택과 관계없이 모든 실행 항목을 비활성으로 두고 그 사유를 툴팁으로 보여 줌
    """
    menu.clear()
    if intro_tip:
        add_menu_intro(menu, intro_tip)
    keys: Mapping[str, str] = shortcuts or {}
    hidden_values = () if include_encode_designation else ENCODE_DESIGNATION_KEYS
    if hidden_values:
        evals = [
            replace(ev, manual_target=None) if ev.manual_target in hidden_values else ev
            for ev in evals
        ]
    if hide_bitrate_fit:
        evals = [
            replace(ev, manual_target=None) if ev.manual_target == BITRATE_FIT_KEY else ev
            for ev in evals
        ]
    # - 해상도 항목은 하나만 고르므로, 다시 채울 때도 같은 배타 그룹을 재사용
    group = menu.findChild(QActionGroup, MANUAL_TARGET_GROUP_NAME)
    if group is None:
        group = QActionGroup(menu)
        group.setObjectName(MANUAL_TARGET_GROUP_NAME)
        group.setExclusive(True)
    for option in build_manual_target_options(evals):
        if option.value in hidden_values:
            continue
        if hide_bitrate_fit and option.value == BITRATE_FIT_KEY:
            continue
        if option.value == _SEPARATOR_BEFORE_VALUE:
            menu.addSeparator()
        shortcut_key = keys.get(manual_target_action_id(option.value), "")
        label = option.label
        if candidate_tier is not None and option.value == candidate_tier:
            label += FRAME_CANDIDATE_SUFFIX
        act = QAction(menu_text(label, shortcut_key), menu)
        act.setCheckable(True)
        act.setChecked(option.checked)
        act.setEnabled(option.enabled and not blocked_reason)
        # - 인코딩 지정, 제외는 켜고 끄는 항목이라 배타 그룹에 넣지 않음
        if option.value not in ENCODE_DESIGNATION_KEYS:
            group.addAction(act)
        tip = blocked_reason or _action_tip(
            option,
            note_replacement=note_encode_replacement,
            result_policy=result_policy,
        )
        if tip:
            act.setToolTip(tip)
            act.setStatusTip(tip)
        act.triggered.connect(lambda _checked=False, v=option.value: on_select(v))
        menu.addAction(act)
    if on_apply_candidates is not None:
        menu.addSeparator()
        apply_act = QAction(FRAME_CANDIDATES_LABEL, menu)
        apply_tip = blocked_reason or FRAME_CANDIDATES_TIP
        apply_act.setEnabled(not blocked_reason)
        apply_act.setToolTip(apply_tip)
        apply_act.setStatusTip(apply_tip)
        apply_act.triggered.connect(lambda _checked=False: on_apply_candidates())
        menu.addAction(apply_act)
    if on_clear_all is not None:
        menu.addSeparator()
        clear_act = QAction(
            menu_text(MANUAL_TARGET_CLEAR_ALL_LABEL, keys.get("manual_target.clear_all", "")),
            menu,
        )
        # - 하위 메뉴 안에서는 해상도만 지우는 것으로 읽히므로 편집 메뉴와 우클릭 메뉴는
        #   이 항목을 두 하위 메뉴 옆에 두고, 단축키 팝업만 이 자리를 그대로 씀
        clear_tip = blocked_reason or MANUAL_TARGET_CLEAR_ALL_TIP
        clear_act.setEnabled(not blocked_reason)
        clear_act.setToolTip(clear_tip)
        clear_act.setStatusTip(clear_tip)
        clear_act.triggered.connect(lambda _checked=False: on_clear_all())
        menu.addAction(clear_act)

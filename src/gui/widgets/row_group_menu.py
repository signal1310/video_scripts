"""행 묶기 드롭다운 항목의 이름과 오른쪽 개수 알약 슬롯, 고른 값 왼쪽 막대를 그리는 모듈

- 메뉴 항목을 `QWidgetAction` 기본 위젯으로 만들어 오른쪽 슬롯을 정렬함
- 행 위젯은 마우스를 통과시켜 클릭, 키보드 이동, 비활성 건너뛰기를 `QMenu`가 그대로 처리하게 함
- 항목 글자에는 이름만 넣어 메뉴 hovered 시그널과 접근성 이름에 개수가 섞이지 않게 함
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QPainter, QPaintEvent, QResizeEvent
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QWidget,
    QWidgetAction,
)

from src.gui.styles.choice_marker import paint_choice_bar
from src.gui.styles.icons import get_active_palette
from src.gui.styles.palettes import ThemePalette
from src.gui.widgets.filter_bar_chips import FilterBarCountBadge, muted_count_badge_style

NONE_LABEL: str = "없음"
EXPAND_ALL_LABEL: str = "모든 그룹 펼치기"
COLLAPSE_ALL_LABEL: str = "모든 그룹 접기"
GROUP_BUTTON_PREFIX: str = "그룹: "

# - 이름 오른쪽에 두는 고정 폭 슬롯의 최소 폭. 모든 행의 개수 알약을 같은 자리에 넣어
#   선택이 바뀌어도 이름 시작 자리와 행 폭이 그대로임. 한 메뉴의 모든 행은 그 메뉴에서 가장 넓은
#   알약 폭(최소 이 값)을 함께 써서 자리 폭이 갈리지 않게 함
ROW_GROUP_TAIL_SLOT_PX: int = 26
ROW_GROUP_ROW_PAD_X_PX: int = 10
ROW_GROUP_ROW_PAD_Y_PX: int = 4
ROW_GROUP_ROW_SPACING_PX: int = 6
# - 알약을 숨긴 행도 같은 높이를 유지해 메뉴 항목 높이가 들쭉날쭉하지 않게 함
ROW_GROUP_ROW_HEIGHT_PX: int = 22
# - 그룹 버튼 오른쪽 캐럿이 차지하는 폭과, 이름/알약/캐럿 사이에 남기는 여백
ROW_GROUP_CARET_RESERVE_PX: int = 18
ROW_GROUP_BADGE_GAP_PX: int = 4
# - 글자 잉크가 알약에 닿지 않도록 오른쪽 여백에 더 두는 폭
ROW_GROUP_TEXT_GAP_PX: int = 6


@dataclass(frozen=True)
class RowGroupMenuEntry:
    """묶기 메뉴 한 항목의 이름, 키, 그룹 수, 선택, 사용 가능 여부"""

    label: str
    key: str = ""
    count: int = 0
    checkable: bool = True
    checked: bool = False
    enabled: bool = True


class RowGroupMenuRow(QWidget):
    """이름과 오른쪽 개수 알약을 한 줄로 그리고, 고른 행은 왼쪽 막대로 표시하는 메뉴 항목 행

    - 선택과 강조 배경은 동적 속성으로 칠해 메뉴 hovered 시그널을 따름
    - 꺼진 명령은 글자색만 흐리게 해 클릭할 수 없음을 알림
    """

    def __init__(
        self,
        entry: RowGroupMenuEntry,
        parent: QWidget | None = None,
        palette: ThemePalette | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("RowGroupMenuRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # - 행이 마우스를 받으면 메뉴의 hovered 처리와 클릭 실행이 끊기므로 통과시킴
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QHBoxLayout(self)
        margins = (
            ROW_GROUP_ROW_PAD_X_PX,
            ROW_GROUP_ROW_PAD_Y_PX,
            ROW_GROUP_ROW_PAD_X_PX,
            ROW_GROUP_ROW_PAD_Y_PX,
        )
        layout.setContentsMargins(*margins)
        layout.setSpacing(ROW_GROUP_ROW_SPACING_PX)
        self._name = QLabel(entry.label, self)
        self._name.setObjectName("RowGroupMenuName")
        self._tail = QWidget(self)
        self._tail.setObjectName("RowGroupMenuTail")
        self._tail.setFixedWidth(ROW_GROUP_TAIL_SLOT_PX)
        self._tail.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        tail_layout = QHBoxLayout(self._tail)
        tail_layout.setContentsMargins(0, 0, 0, 0)
        tail_layout.setSpacing(0)
        self._badge = FilterBarCountBadge(self._tail)
        # - 슬롯 폭이 알약 폭보다 넓을 때 여백을 양쪽 늘림이 나눠 가져 알약이 슬롯 가운데에 놓임
        tail_layout.addStretch(1)
        tail_layout.addWidget(self._badge, 0, Qt.AlignmentFlag.AlignCenter)
        tail_layout.addStretch(1)
        layout.addWidget(self._name, 1)
        layout.addWidget(self._tail)
        self.setMinimumHeight(ROW_GROUP_ROW_HEIGHT_PX)
        self._checked: bool = False
        self._count: int = 0
        self._highlighted: bool = False
        self._palette: ThemePalette = palette if palette is not None else get_active_palette()
        self.setEnabled(entry.enabled)
        self.set_checked(entry.checked)
        # - 알약 폭은 배지 글꼴이 정해진 뒤에 재야 테마를 적용할 때 폭이 바뀌지 않음
        self.apply_theme(self._palette)
        self.set_count(entry.count)

    @property
    def name_text(self) -> str:
        """행에 그려진 항목 이름"""
        return self._name.text()

    @property
    def badge(self) -> FilterBarCountBadge:
        """오른쪽 개수 알약 배지"""
        return self._badge

    @property
    def pill_width(self) -> int:
        """이 행 개수 알약이 차지하는 폭"""
        return self._badge.width()

    @property
    def tail_slot_width(self) -> int:
        """행 오른쪽 알약 슬롯에 적용한 폭"""
        return self._tail.width()

    @property
    def checked(self) -> bool:
        """고른 값 막대가 그려져 있는지"""
        return self._checked

    @property
    def highlighted(self) -> bool:
        """메뉴에서 강조 중인 행인지"""
        return self._highlighted

    def set_checked(self, checked: bool) -> None:
        """고른 행은 배경을 마우스 행과 같게 칠하고 왼쪽에 막대를 그림"""
        if checked == self._checked:
            return
        self._checked = checked
        self.setProperty("checked", checked)
        self._repolish()
        self.update()

    def set_count(self, count: int) -> None:
        """그룹 수를 오른쪽 슬롯 알약에 담고, 알약 폭에 맞춰 같은 메뉴의 모든 행 슬롯 폭도 다시 맞춤"""
        self._count = max(0, count)
        self._badge.set_count(self._count)
        self._sync_tail_slot()
        self._refresh_tail()

    def set_tail_slot_width(self, width_px: int) -> None:
        """행 오른쪽 슬롯 폭을 고정해 다른 행과 같은 자리를 쓰게 함"""
        self._tail.setFixedWidth(max(ROW_GROUP_TAIL_SLOT_PX, width_px))

    def set_highlighted(self, highlighted: bool) -> None:
        """메뉴에서 강조 중인 행만 마우스 배경으로 칠함"""
        if highlighted == self._highlighted:
            return
        self._highlighted = highlighted
        self.setProperty("highlighted", highlighted)
        self._repolish()
        self.update()

    def apply_theme(self, palette: ThemePalette) -> None:
        """알약 배지 색을 팔레트 토큰으로 다시 칠함

        - 이름과 배경 색은 앱 스타일시트의 `RowGroupMenuRow` 규칙이 맡음
        """
        self._palette = palette
        self._badge.setStyleSheet(muted_count_badge_style(palette))

    def paintEvent(self, a0: QPaintEvent | None) -> None:
        """배경을 그린 뒤 고른 행 왼쪽에 막대를 그림"""
        super().paintEvent(a0)
        if not self._checked:
            return
        painter = QPainter(self)
        paint_choice_bar(painter, self.rect(), self._palette)

    def _sync_tail_slot(self) -> None:
        """이 행과 같은 메뉴의 행들이 가장 넓은 알약 폭을 함께 쓰도록 슬롯 폭을 맞춤"""
        menu = owning_menu(self)
        rows = menu_rows(menu) if menu is not None else []
        if self not in rows:
            rows.append(self)
        _apply_tail_slot(rows)

    def _refresh_tail(self) -> None:
        """그룹 수가 있는 행만 오른쪽 알약을 보이게 함"""
        self._badge.setVisible(self._count > 0)

    def _repolish(self) -> None:
        """바뀐 속성으로 스타일시트를 다시 적용해 배경을 칠함"""
        style = self.style()
        if style is None:
            return
        style.unpolish(self)
        style.polish(self)


def owning_menu(row: RowGroupMenuRow) -> QMenu | None:
    """행을 담은 메뉴를 찾아 반환. 메뉴에 담기지 않았으면 None

    - 팝업한 메뉴는 기본 위젯을 안쪽 컨테이너로 옮기므로 부모를 거슬러 메뉴를 찾음
    """
    parent = row.parentWidget()
    while parent is not None:
        if isinstance(parent, QMenu):
            return parent
        parent = parent.parentWidget()
    return None


def menu_rows(menu: QMenu) -> list[RowGroupMenuRow]:
    """메뉴에 담긴 모든 묶기 행을 담은 목록"""
    rows: list[RowGroupMenuRow] = []
    for action in menu.actions():
        row = row_group_action_row(action)
        if row is not None:
            rows.append(row)
    return rows


def _apply_tail_slot(rows: list[RowGroupMenuRow]) -> int:
    """주어진 행 모두에 그중 가장 넓은 알약 폭(최소 `ROW_GROUP_TAIL_SLOT_PX`)을 슬롯 폭으로 적용

    - 반환값은 적용한 슬롯 폭
    """
    slot_px = max([ROW_GROUP_TAIL_SLOT_PX, *(row.pill_width for row in rows)])
    for row in rows:
        row.set_tail_slot_width(slot_px)
    return slot_px


def sync_row_group_tail_slots(menu: QMenu) -> int:
    """메뉴의 모든 행 오른쪽 슬롯 폭을 그 메뉴에서 가장 넓은 알약 폭으로 맞춤

    - 반환값은 적용한 슬롯 폭
    """
    return _apply_tail_slot(menu_rows(menu))


def build_row_group_action(
    menu: QMenu, entry: RowGroupMenuEntry, palette: ThemePalette
) -> QWidgetAction:
    """묶기 메뉴 항목 하나를 체크, 이름, 개수 알약 행으로 만들어 반환

    - 항목 글자는 이름만 두어 hovered 시그널과 접근성 이름이 이름 그대로 유지됨
    - 체크와 사용 가능 상태가 나중에 바뀌어도 행 표시가 함께 따라감
    """
    action = QWidgetAction(menu)
    action.setText(entry.label)
    action.setCheckable(entry.checkable)
    action.setChecked(entry.checked)
    action.setEnabled(entry.enabled)
    row = RowGroupMenuRow(entry, menu, palette=palette)
    action.setDefaultWidget(row)

    def _on_toggled(checked: bool) -> None:
        row.set_checked(checked)

    def _on_changed() -> None:
        row.setEnabled(action.isEnabled())

    action.toggled.connect(_on_toggled)
    action.changed.connect(_on_changed)
    return action


def row_group_action_row(action: QAction) -> RowGroupMenuRow | None:
    """메뉴 항목의 기본 위젯이 묶기 행이면 그 행을 반환"""
    if not isinstance(action, QWidgetAction):
        return None
    widget = action.defaultWidget()
    return widget if isinstance(widget, RowGroupMenuRow) else None


def apply_row_group_menu_theme(menu: QMenu, palette: ThemePalette) -> None:
    """메뉴에 담긴 모든 묶기 행의 알약 색을 새 팔레트로 다시 칠함"""
    for action in menu.actions():
        row = row_group_action_row(action)
        if row is not None:
            row.apply_theme(palette)


def set_highlighted_action(menu: QMenu, action: QAction | None) -> None:
    """메뉴에서 강조 중인 항목의 행만 선택 배경으로 바꿈"""
    for candidate in menu.actions():
        row = row_group_action_row(candidate)
        if row is not None:
            row.set_highlighted(candidate is action)


@dataclass(frozen=True)
class RowGroupMenuActions:
    """묶기 메뉴를 다시 만들 때 만든 항목 묶음"""

    options: dict[str, QAction]
    expand: QAction
    collapse: QAction
    exclusive: QActionGroup


def build_row_group_menu(
    menu: QMenu,
    *,
    options: list[tuple[str, str]],
    counts: dict[str, int],
    group_by: str,
    palette: ThemePalette,
    on_select: Callable[[str], None],
    on_expand: Callable[[], None],
    on_collapse: Callable[[], None],
) -> RowGroupMenuActions:
    """없음, 폴더, 범주형 열과 펼치기, 접기 항목으로 묶기 메뉴를 다시 채움

    - 항목 이름 오른쪽 슬롯에는 그룹 수 알약을 붙이고, 고른 항목은 왼쪽 막대로 표시함
    - 한 메뉴의 모든 행은 가장 넓은 알약 폭만큼의 같은 슬롯 폭을 써서 선택이 바뀌어도 자리가 그대로임
    - 그룹을 고르지 않았으면 펼치기, 접기 명령은 꺼 둠
    """
    exclusive = QActionGroup(menu)
    exclusive.setExclusive(True)
    entries = [RowGroupMenuEntry(NONE_LABEL, "", checked=not group_by)]
    for key, label in options:
        entries.append(
            RowGroupMenuEntry(label, key, count=counts.get(key, 0), checked=key == group_by)
        )
    created: dict[str, QAction] = {}
    for entry in entries:
        action = build_row_group_action(menu, entry, palette)
        action.triggered.connect(lambda _checked=False, k=entry.key: on_select(k))
        exclusive.addAction(action)
        menu.addAction(action)
        created[entry.key] = action
    menu.addSeparator()
    commands_enabled = bool(group_by)
    expand = build_row_group_action(
        menu,
        RowGroupMenuEntry(EXPAND_ALL_LABEL, checkable=False, enabled=commands_enabled),
        palette,
    )
    expand.triggered.connect(lambda _checked=False: on_expand())
    menu.addAction(expand)
    collapse = build_row_group_action(
        menu,
        RowGroupMenuEntry(COLLAPSE_ALL_LABEL, checkable=False, enabled=commands_enabled),
        palette,
    )
    collapse.triggered.connect(lambda _checked=False: on_collapse())
    menu.addAction(collapse)
    sync_row_group_tail_slots(menu)
    return RowGroupMenuActions(created, expand, collapse, exclusive)


def row_group_button_padding_style(pad_px: int) -> str:
    """그룹 버튼 글자 뒤에 알약 자리를 비우는 오른쪽 여백 QSS. 0이면 빈 문자열

    - 여백은 알약 폭에 양쪽 간격을 더해 잡고, 글자는 남은 칸 가운데에 그려져 알약과 겹치지 않음
    """
    if pad_px <= 0:
        return ""
    return f"QPushButton#RowGroupButton {{ padding-right: {pad_px}px; }}"


def apply_row_group_button_badge(
    button: QPushButton, badge: FilterBarCountBadge, count: int
) -> int:
    """그룹 버튼 알약에 그룹 수를 넣고, 알약 자리만큼 오른쪽 여백을 확보한 뒤 캐럿 앞에 붙임

    - 반환값은 지금 적용한 오른쪽 여백으로, 같은 값을 다시 쓰지 않게 호출자가 기억함
    - `padding-right`를 늘리면 캐럿이 왼쪽으로 밀리므로 알약을 그 앞에 놓음
    """
    badge.set_count(count)
    show = count > 0
    badge.setVisible(show)
    pad = badge.width() + ROW_GROUP_BADGE_GAP_PX + ROW_GROUP_TEXT_GAP_PX if show else 0
    button.setStyleSheet(row_group_button_padding_style(pad))
    place_row_group_button_badge(button, badge)
    return pad


def place_row_group_button_badge(button: QPushButton, badge: FilterBarCountBadge) -> None:
    """알약 배지를 버튼 오른쪽 캐럿 바로 앞에 붙임"""
    if badge.isHidden():
        return
    x = button.width() - ROW_GROUP_CARET_RESERVE_PX - ROW_GROUP_BADGE_GAP_PX - badge.width()
    badge.move(max(0, x), (button.height() - badge.height()) // 2)

class RowGroupButton(QPushButton):
    """행 묶기 메뉴, 항목별 그룹 수, 현재 선택, 버튼 알약을 스스로 소유하는 드롭다운 버튼

    - 메뉴 항목과 그룹 수는 이 버튼이 유지하고, 바깥에는 열기 직전/선택/펼치기/접기만 시그널로 알림
    - 선택 처리 중에는 메뉴를 다시 만들지 않아 실행 중인 항목이 사라지지 않게 함
    - 접힘 단계에 따른 글자와 접근성 이름은 부모가 정하므로 전체 문구만 제공
    """

    # - 메뉴를 열기 직전 알림. 그룹 수를 처음 열 때 한 번만 다시 세도록 조율자가 받음
    menu_opening = pyqtSignal()
    selected = pyqtSignal(str)
    expand_all_requested = pyqtSignal()
    collapse_all_requested = pyqtSignal()

    def __init__(
        self,
        parent: QWidget | None,
        *,
        options: list[tuple[str, str]],
        counts: dict[str, int],
        group_by: str,
        label: str,
        count: int,
        palette: ThemePalette,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("RowGroupButton")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._options: list[tuple[str, str]] = list(options)
        self._counts: dict[str, int] = dict(counts)
        self._group_by: str = group_by
        self._label: str = label if group_by else NONE_LABEL
        self._count: int = count if group_by else 0
        self._actions: RowGroupMenuActions | None = None
        self._emitting: bool = False
        self._palette: ThemePalette = palette
        self._badge_pad: int = 0
        self._menu = QMenu(self)
        self._menu.setToolTipsVisible(True)
        self._menu.aboutToShow.connect(self._on_menu_opening)
        self._menu.hovered.connect(self._on_menu_hovered)
        self._menu.aboutToHide.connect(self._on_menu_closed)
        self.setMenu(self._menu)
        # - 그룹 수는 글자 대신 캐럿 앞 알약으로 보여 주고, 알약 몫만큼 오른쪽 여백을 비움
        self._badge = FilterBarCountBadge(self)
        self.setText(self.full_label)
        if self._options:
            self._rebuild_menu()

    @property
    def full_label(self) -> str:
        """접힘 단계와 관계없이 보여 줄 전체 문구"""
        return f"{GROUP_BUTTON_PREFIX}{self._label}"

    @property
    def selection_text(self) -> str:
        """접힌 버튼 툴팁에 덧붙일 현재 선택과 그룹 수"""
        if not self._group_by:
            return f"{GROUP_BUTTON_PREFIX}{NONE_LABEL}"
        return f"{GROUP_BUTTON_PREFIX}{self._label} ({self._count})"

    def set_options(self, options: list[tuple[str, str]]) -> None:
        """메뉴에 넣을 (키, 이름) 목록을 바꾸고 다시 만듦"""
        self._options = list(options)
        self._rebuild_menu()

    def set_counts(self, counts: dict[str, int]) -> None:
        """항목별 그룹 수를 바꾸고, 이미 만든 행이 있으면 오른쪽 알약만 고침

        - 0인 항목은 알약을 숨겨 아직 그룹이 없다는 사실을 이름만으로 보여 줌
        """
        self._counts = dict(counts)
        actions = self._actions
        if actions is None:
            return
        for key, action in actions.options.items():
            if not key:
                continue
            row = row_group_action_row(action)
            if row is not None:
                row.set_count(self._counts.get(key, 0))

    def set_selection(self, group_by: str, *, label: str, count: int) -> None:
        """지금 적용 중인 묶기 키를 글자, 알약 배지, 메뉴 체크에 시그널 없이 반영

        - 메뉴 항목은 지우지 않고 체크 상태만 바꿔 실행 중인 triggered 처리 중 동작이 사라지지 않게 함
        - 그룹 수는 글자가 아니라 캐럿 앞 알약으로 보여 주어 드롭다운 항목과 같은 모양을 씀
        """
        self._group_by = group_by
        self._label = label if group_by else NONE_LABEL
        self._count = count if group_by else 0
        self.setText(self.full_label)
        self.refresh_badge()
        self._sync_checks()

    def refresh_badge(self) -> None:
        """알약 개수와 오른쪽 여백이 그대로면 스타일시트를 다시 쓰지 않고 위치만 맞춤

        - 접힘 판단처럼 자주 부르는 곳에서 QSS 재적용을 반복하지 않기 위함
        """
        same_count = self._badge.count == self._count
        pad = (
            self._badge.width() + ROW_GROUP_BADGE_GAP_PX + ROW_GROUP_TEXT_GAP_PX
            if self._count
            else 0
        )
        if same_count and pad == self._badge_pad:
            place_row_group_button_badge(self, self._badge)
            return
        self._badge_pad = apply_row_group_button_badge(self, self._badge, self._count)

    def apply_theme(self, palette: ThemePalette) -> None:
        """버튼 알약과 메뉴 항목 행을 새 팔레트 색으로 다시 칠함"""
        self._palette = palette
        self._badge.setStyleSheet(muted_count_badge_style(palette))
        apply_row_group_menu_theme(self._menu, palette)

    def resizeEvent(self, a0: QResizeEvent | None) -> None:
        """폭이 바뀌면 알약 배지를 캐럿 앞에 다시 붙임"""
        super().resizeEvent(a0)
        place_row_group_button_badge(self, self._badge)

    def _on_menu_opening(self) -> None:
        """메뉴를 열기 직전에 알리고 기억해 둔 옵션과 수로 항목을 채움"""
        self.menu_opening.emit()
        self._rebuild_menu()

    def _on_menu_hovered(self, action: QAction | None) -> None:
        """메뉴에서 가리키는 항목의 행만 선택 배경으로 칠함(마우스와 키보드 이동 공통)"""
        set_highlighted_action(self._menu, action)

    def _on_menu_closed(self) -> None:
        """메뉴를 닫으면 강조 배경을 지워 다음에 열 때 남지 않게 함"""
        set_highlighted_action(self._menu, None)

    def _on_action_selected(self, group_by: str) -> None:
        """메뉴에서 고른 묶기 키를 알림, 알림 처리 중에는 메뉴를 다시 만들지 않음

        - 선택 슬롯이 동기적으로 옵션과 선택을 다시 반영하므로 발행 전체를 가드로 감쌈
        """
        self._emitting = True
        try:
            self.selected.emit(group_by)
        finally:
            self._emitting = False

    def _rebuild_menu(self) -> None:
        """없음, 폴더, 범주형 열과 펼치기, 접기 항목으로 메뉴를 다시 채움

        - 열린 메뉴나 실행 중인 동작을 지우면 triggered 처리 중 객체가 사라지므로 다음에 열 때 다시 만듦
        """
        if self._menu.isVisible() or self._emitting:
            return
        self._menu.clear()
        self._actions = build_row_group_menu(
            self._menu,
            options=self._options,
            counts=self._counts,
            group_by=self._group_by,
            palette=self._palette,
            on_select=self._on_action_selected,
            on_expand=self.expand_all_requested.emit,
            on_collapse=self.collapse_all_requested.emit,
        )

    def _sync_checks(self) -> None:
        """지금 묶기 키에 맞춰 메뉴 체크와 그룹 전체 명령 활성 상태만 바꿈"""
        actions = self._actions
        if actions is None:
            return
        for key, action in actions.options.items():
            action.setChecked(key == self._group_by)
        enabled = bool(self._group_by)
        actions.expand.setEnabled(enabled)
        actions.collapse.setEnabled(enabled)


__all__ = [
    "COLLAPSE_ALL_LABEL",
    "EXPAND_ALL_LABEL",
    "GROUP_BUTTON_PREFIX",
    "NONE_LABEL",
    "ROW_GROUP_BADGE_GAP_PX",
    "ROW_GROUP_CARET_RESERVE_PX",
    "ROW_GROUP_TEXT_GAP_PX",
    "RowGroupButton",
    "RowGroupMenuActions",
    "RowGroupMenuEntry",
    "RowGroupMenuRow",
    "apply_row_group_button_badge",
    "apply_row_group_menu_theme",
    "build_row_group_action",
    "build_row_group_menu",
    "menu_rows",
    "owning_menu",
    "place_row_group_button_badge",
    "row_group_action_row",
    "row_group_button_padding_style",
    "set_highlighted_action",
    "sync_row_group_tail_slots",
]

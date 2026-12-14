"""검색 필터, 열 필터 해제 및 예외 규칙 목록 진입 컨트롤 바 위젯 모듈"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QObject, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QActionGroup,
    QResizeEvent,
    QShowEvent,
)
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from src.gui.constants import (
    COLUMN_PRESETS,
    PRESET_CUSTOM,
    PRESET_DEFAULT,
    clear_radio_checks,
    preset_label,
)
from src.gui.styles.icons import (
    create_icon_button,
    get_active_palette,
    get_icon,
    set_button_icon,
)
from src.gui.styles.palettes import ThemePalette
from src.gui.theme import ThemeAwareMixin
from src.gui.widgets.filter_bar_chips import (
    CHIP_REVIEW,
    CHIP_SPECS,
    CHIP_VARY,
    COUNT_BADGE_OFFSET_PX,
    REVIEW_CHIP_LABEL,
    REVIEW_CHIP_TOOLTIP,
    VARY_CHIP_LABEL,
    VARY_CHIP_TOOLTIP,
    FilterBarCountBadge,
    count_badge_style,
)
from src.gui.widgets.row_group_menu import RowGroupButton

__all__ = ["FilterTuningBar"]

if TYPE_CHECKING:
    from src.gui.widgets.header_bar import HeaderBar

COLUMN_PRESET_PREFIX: str = "열: "
COMPACT_BUTTON_TEXT: str = "좁게 보기"
RESET_BUTTON_TEXT: str = "필터 초기화"
RESET_TOOLTIP_HINT: str = "클릭하면 검색어와 모든 필터를 초기화합니다."
BAR_CONTROL_SIZE_PX: int = 32
SHRINKABLE_BUTTON_MIN_WIDTH_PX: int = 44
AUTO_FIT_LABEL: str = "모든 열 너비 맞춤"
AUTO_FIT_TOOLTIP: str = "모든 열 너비를 셀 값에 맞춥니다."
SEARCH_DEBOUNCE_MS: int = 150
COMPACT_TOOLTIP: str = "셀 여백과 행 높이를 줄여 한 화면에 더 많은 영상을 표시합니다."
COMPACT_EXIT_LABEL: str = "기본 크기로 보기"
COMPACT_EXIT_TOOLTIP: str = "표 행 높이와 여백을 기본 크기로 되돌립니다."
COMPACT_ICON_ON: str = "maximize-2"
COMPACT_ICON_OFF: str = "minimize-2"
ROW_GROUP_TOOLTIP: str = "영상을 폴더나 범주형 열 값으로 묶어 접을 수 있는 그룹 머리글을 표시합니다."
COLUMN_PRESET_TOOLTIP_TEMPLATE: str = "표에 표시할 열 묶음을 고릅니다. {labels} 중에서 선택합니다."
# - 좁은 창 단계별 접힘: 1단계 필터 초기화/칩, 2단계 열/그룹 드롭다운. 좁게 보기와 예외 규칙은 늘 아이콘만 씀
COLLAPSE_LEVEL_FULL: int = 0
COLLAPSE_LEVEL_CHIPS: int = 1
COLLAPSE_LEVEL_DROPDOWNS: int = 2
# - 1단계에서 검색창은 기본 최소 폭을 지키고, 2단계에서 모두 접힌 뒤에야 더 줄어듦
SEARCH_MIN_WIDTH_PX: int = 220
SEARCH_COMPACT_MIN_WIDTH_PX: int = 140
# - 글자 폭 합계가 가용 폭과 같아지는 경계에서 잘리지 않도록 남기는 여유
COLLAPSE_SAFETY_MARGIN_PX: int = 6
BAR_ICON_SIZE_PX: int = 14
CURRENT_VALUE_TOOLTIP_TEMPLATE: str = "{base}\n현재 값: {value}"


@dataclass(slots=True)
class _FilterBarState:
    """필터 총 개수, 칩 대상 수, 예외 규칙 토큰을 위젯 밖에서 집계하는 상태

    - 검색 원문과 두 칩의 체크 값은 Qt 컨트롤이 소유하므로 계산할 때 인자로 받음
    - 토큰은 순서와 중복을 보존하고 앞뒤 공백과 빈 항목만 걷어냄
    """

    active_tokens: list[str] = field(default_factory=list)
    disabled_count: int = 0
    review_count: int = 0
    vary_count: int = 0
    column_filter_count: int = 0
    any_filter_active: bool = False

    def set_exception_tokens(self, tokens: list[str]) -> None:
        """예외 규칙 토큰 목록을 정규화해 저장"""
        self.active_tokens = [tok.strip() for tok in tokens if tok.strip()]

    def exception_tokens(self) -> list[str]:
        """현재 등록된 예외 규칙 토큰 복사본을 순서대로 반환"""
        return list(self.active_tokens)

    def set_review_count(self, count: int) -> None:
        """여백 확인 필요 대상 수를 0 이상으로 저장"""
        self.review_count = max(0, count)

    def set_vary_count(self, count: int) -> None:
        """구간별 여백 차이 대상 수를 0 이상으로 저장"""
        self.vary_count = max(0, count)

    def set_column_filter_count(self, count: int) -> None:
        """활성 열 필터 수를 0 이상으로 저장"""
        self.column_filter_count = max(0, count)

    def set_disabled_count(self, count: int) -> None:
        """비활성 예외 규칙 수를 0 이상으로 저장"""
        self.disabled_count = max(0, count)

    def restored_chip_checks(self, *, review: bool, vary: bool) -> tuple[bool, bool]:
        """복원할 두 칩의 켜짐. 대상이 없는 칩은 켜지 않음"""
        return review and self.review_count > 0, vary and self.vary_count > 0

    def active_filter_count(self, search_text: str, *, review: bool, vary: bool) -> int:
        """검색어, 켜진 칩, 열 필터를 모두 더한 활성 필터 수"""
        count = self.column_filter_count
        if review:
            count += 1
        if vary:
            count += 1
        if search_text.strip():
            count += 1
        return count

    def active_filter_labels(self, search_text: str, *, review: bool, vary: bool) -> list[str]:
        """툴팁에 나열할 활성 필터 이름. 열 필터는 걸린 개수만 알림"""
        labels: list[str] = []
        search = search_text.strip()
        if search:
            labels.append(f"검색어: {search}")
        if self.column_filter_count > 0:
            labels.append(f"열 필터 {self.column_filter_count}개")
        if review:
            labels.append(REVIEW_CHIP_LABEL)
        if vary:
            labels.append(VARY_CHIP_LABEL)
        return labels


class FilterTuningBar(QFrame, ThemeAwareMixin):
    """검색어 입력과 열 필터, 두 여백 칩, 보기 컨트롤을 한 줄에 놓는 필터 바 위젯"""

    filter_changed = pyqtSignal()
    reset_filters_requested = pyqtSignal()
    exceptions_changed = pyqtSignal()
    clear_column_filters_requested = pyqtSignal()
    # - 열 프리셋 키, 1회 크기 맞춤 요청, 좁게 보기 켜짐 여부
    column_preset_selected = pyqtSignal(str)
    auto_fit_requested = pyqtSignal()
    compact_toggled = pyqtSignal(bool)
    # - 행 묶기 키(빈 문자열은 없음), 모든 그룹 펼치기/접기 요청
    row_group_selected = pyqtSignal(str)
    # - 행 묶기 메뉴를 열기 직전 알림. 그룹 수를 처음 열 때 한 번만 다시 세도록 조율자가 받음
    row_group_menu_opening = pyqtSignal()
    expand_all_groups_requested = pyqtSignal()
    collapse_all_groups_requested = pyqtSignal()
    # - 두 필터 칩(여백 확인 필요, 구간별 여백 차이)의 켜짐 상태를 한 번에 알림
    chip_filters_changed = pyqtSignal(bool, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FilterBar")
        self._state = _FilterBarState()
        self._updating: bool = False
        self._compact_mode: bool = False
        # - 예외 규칙 버튼은 헤더 바가 소유하므로 규칙 상태를 넘길 대상만 보관
        self._exception_button_host: HeaderBar | None = None
        # - 접힘 단계(0..3)와 재진입 방지, 프리셋 키는 접힌 뒤 툴팁에 다시 쓰기 위해 기억
        self._collapse_level: int = COLLAPSE_LEVEL_FULL
        self._evaluating_collapse: bool = False
        self._preset_key: str = PRESET_DEFAULT
        self._palette: ThemePalette = get_active_palette()
        # - 버튼별 전체 문구와 접힌 칩 배지 폭 기준을 기억했다가 접힘 단계에 맞춰 씀
        self._full_labels: dict[QPushButton, str] = {}
        self._chip_base_widths: dict[QPushButton, int] = {}
        # - 가장 깊이 접었을 때 필요한 폭. minimumSizeHint가 이 값을 최소 폭으로 알림
        self._minimal_width: int = 0
        self._measuring_minimum: bool = False
        # - 위젯을 만드는 중에 레이아웃이 최소 크기를 물을 수 있으므로 준비 전에는 기본 힌트를 씀
        self._collapse_ready: bool = False
        self._accessible_names: dict[QPushButton, str] = {}
        self._icon_specs: dict[QPushButton, tuple[str, int]] = {}
        self._icon_pads: dict[QPushButton, int] = {}
        self._preset_base_tooltip: str = ""

        self._row_layout = self._build_row_layout()
        self.search_edit, self._action_search, self._search_timer = self._build_search_controls()
        self.btn_reset_filters, self._reset_filters_badge = self._build_reset_button()
        self.btn_clear_col_filters = self._build_clear_columns_button()
        self.btn_review_filter, self._review_filter_badge = self._create_chip(CHIP_SPECS[0])
        self.btn_vary_filter, self._vary_filter_badge = self._create_chip(CHIP_SPECS[1])
        self._row_divider = self._build_divider()
        (
            self.btn_column_preset,
            self._preset_group,
            self._preset_actions,
        ) = self._build_preset_button()
        self.btn_row_group = self._build_row_group_button()
        self.btn_auto_fit = self._build_auto_fit_button()
        self.btn_compact = self._build_compact_button()
        self._populate_row()
        self._connect_controls()
        self._bind_initial_appearance()
        # - 마우스 클릭과 가로 스크롤이 버튼에 포커스 테두리를 남기지 않도록 탭 이동만 허용
        for button in self.findChildren(QPushButton):
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        # - 여기서부터 접힘 판단이 유효해져 최소 크기 질의가 접힌 폭 기준으로 답해짐
        self._collapse_ready = True
        self.init_theme_listener()

    def _build_row_layout(self) -> QHBoxLayout:
        """한 줄 배치용 레이아웃을 만들고 최소 폭 제약을 풂"""
        row = QHBoxLayout(self)
        # - 레이아웃이 위젯 최소 폭을 모든 글자 폭으로 고정하면 접힐 폭까지 줄어들 수 없으므로 해제
        row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(8)
        return row

    def _build_search_controls(self) -> tuple[QLineEdit, QAction | None, QTimer]:
        """검색 편집기, 앞쪽 아이콘 액션, 입력을 묶어 알리는 단발 타이머를 만듦"""
        search_edit = QLineEdit()
        action_search = search_edit.addAction(
            get_icon("search", palette=get_active_palette(), size=14, pad_right=7),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        search_edit.setPlaceholderText("파일명, 코덱, 권장 처리, 판정 사유 실시간 검색...")
        search_edit.setClearButtonEnabled(True)
        search_edit.setMinimumWidth(SEARCH_MIN_WIDTH_PX)
        # - 글자를 칠 때마다 전체 표를 다시 거르면 묶기에서 멈추므로 입력이 잠깐 멈춘 뒤 한 번만 알림
        search_timer = QTimer(self)
        search_timer.setSingleShot(True)
        search_timer.setInterval(SEARCH_DEBOUNCE_MS)
        return search_edit, action_search, search_timer

    def _build_reset_button(self) -> tuple[QPushButton, FilterBarCountBadge]:
        """검색창 오른쪽의 통합 초기화 버튼과 그 개수 배지를 만듦"""
        button = QPushButton("", self)
        button.setObjectName("ClearAllFiltersButton")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAccessibleName(RESET_BUTTON_TEXT)
        button.setFixedSize(BAR_CONTROL_SIZE_PX, BAR_CONTROL_SIZE_PX)
        button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        button.setVisible(False)
        badge = FilterBarCountBadge(button)
        set_button_icon(button, "rotate-ccw", color=get_active_palette().accent_blue, size=BAR_ICON_SIZE_PX)
        return button, badge

    def _build_clear_columns_button(self) -> QPushButton:
        """열 필터 일괄 해제 요청을 받기 위해 숨긴 채로만 남기는 버튼을 만듦"""
        # - 열 필터 일괄 해제는 통합 초기화 버튼에 흡수됨. 시그널 소비자를 위해 위젯은 숨긴 채로만 남김
        button = QPushButton("", self)
        button.setObjectName("ClearColumnFiltersButton")
        button.setVisible(False)
        return button

    def _build_divider(self) -> QFrame:
        """칩과 드롭다운 사이를 나누는 세로 구분선을 만듦"""
        divider = QFrame(self)
        divider.setObjectName("ToolbarDivider")
        divider.setFixedSize(1, 20)
        return divider

    def _build_preset_button(self) -> tuple[QPushButton, QActionGroup, dict[str, QAction]]:
        """열 프리셋 드롭다운 버튼과 독점 메뉴 항목을 만듦"""
        button = QPushButton(f"{COLUMN_PRESET_PREFIX}{preset_label(PRESET_DEFAULT)}", self)
        button.setObjectName("ColumnPresetButton")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        menu = QMenu(button)
        group = QActionGroup(menu)
        group.setExclusive(True)
        actions: dict[str, QAction] = {}
        for preset_key, label in COLUMN_PRESETS.items():
            act = QAction(label, menu)
            act.setCheckable(True)
            act.setChecked(preset_key == PRESET_DEFAULT)
            group.addAction(act)
            menu.addAction(act)
            actions[preset_key] = act
        button.setMenu(menu)
        # - 선호 폭은 글자 폭을 따르되, 좁은 창에서는 44px까지만 줄어 창 최소 폭을 밀어내지 않게 함
        button.setMinimumWidth(SHRINKABLE_BUTTON_MIN_WIDTH_PX)
        button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        button.setToolTip(
            COLUMN_PRESET_TOOLTIP_TEMPLATE.format(labels=", ".join(f"'{label}'" for label in COLUMN_PRESETS.values()))
        )
        set_button_icon(button, "eye", palette=get_active_palette(), size=14, pad_right=6)
        return button, group, actions

    def _build_row_group_button(self) -> RowGroupButton:
        """행 묶기 드롭다운 버튼을 만듦"""
        button = RowGroupButton(self, palette=self._palette)
        button.setToolTip(ROW_GROUP_TOOLTIP)
        # - 범주형 열 이름이 길어도 좁은 창에서 최소 폭까지만 줄어들게 함
        button.setMinimumWidth(SHRINKABLE_BUTTON_MIN_WIDTH_PX)
        button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        set_button_icon(button, "folder-tree", palette=get_active_palette(), size=14, pad_right=6)
        return button

    def _build_auto_fit_button(self) -> QPushButton:
        """모든 열 너비 맞춤 요청을 보내는 아이콘 버튼을 만듦"""
        button = create_icon_button(
            self,
            AUTO_FIT_TOOLTIP,
            self.auto_fit_requested.emit,
            accessible_name=AUTO_FIT_LABEL,
            fixed_size=BAR_CONTROL_SIZE_PX,
        )
        set_button_icon(button, "fit-columns-width", palette=get_active_palette(), size=14, pad_right=0)
        return button

    def _build_compact_button(self) -> QPushButton:
        """좁게 보기 전환용 아이콘 버튼을 만듦. 초기 아이콘은 아이콘 사양을 잡은 뒤에 그림"""
        button = QPushButton("", self)
        button.setObjectName("CompactTableButton")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFixedSize(BAR_CONTROL_SIZE_PX, BAR_CONTROL_SIZE_PX)
        # - 기능 이름은 접근성 이름과 툴팁으로만 알리고 버튼에는 아이콘만 그림
        button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        return button

    def _populate_row(self) -> None:
        """한 줄에 놓는 위젯을 기존 순서대로 배치"""
        row = self._row_layout
        row.addWidget(self.search_edit, stretch=1)
        row.addWidget(self.btn_reset_filters)
        row.addWidget(self.btn_review_filter)
        row.addWidget(self.btn_vary_filter)
        row.addWidget(self._row_divider)
        row.addWidget(self.btn_column_preset)
        row.addWidget(self.btn_row_group)
        row.addWidget(self.btn_auto_fit)
        row.addWidget(self.btn_compact)

    def _connect_controls(self) -> None:
        """생성 때 자동으로 연결되지 않은 컨트롤 신호를 각 슬롯에 연결

        - 아이콘 버튼과 메뉴 항목은 생성 함수가 이미 연결하므로 여기서 다시 연결하지 않음
        """
        self._search_timer.timeout.connect(self._emit_filter_changed)
        self.search_edit.textChanged.connect(self._on_search_text_changed)
        self.btn_reset_filters.clicked.connect(self.reset_filters_requested.emit)
        self.btn_clear_col_filters.clicked.connect(self.clear_column_filters_requested.emit)
        self.btn_review_filter.toggled.connect(self._on_chip_toggled)
        self.btn_vary_filter.toggled.connect(self._on_chip_toggled)
        for preset_key, action in self._preset_actions.items():
            action.triggered.connect(lambda _checked=False, key=preset_key: self._on_preset_action(key))
        self.btn_row_group.menu_opening.connect(self.row_group_menu_opening.emit)
        self.btn_row_group.selected.connect(self.row_group_selected.emit)
        self.btn_row_group.expand_all_requested.connect(self.expand_all_groups_requested.emit)
        self.btn_row_group.collapse_all_requested.connect(self.collapse_all_groups_requested.emit)
        self.btn_compact.clicked.connect(self._on_compact_clicked)

    def _bind_initial_appearance(self) -> None:
        """접힘 문구, 접근성 이름, 아이콘 사양, 초기 집계와 이벤트 필터를 바인딩"""
        # - 칩은 글자에 개수가 붙어도 접근성 이름은 이름 그대로 유지
        self._accessible_names = {
            self.btn_review_filter: REVIEW_CHIP_LABEL,
            self.btn_vary_filter: VARY_CHIP_LABEL,
        }
        # - 좁게 보기와 초기화는 늘 아이콘만 쓰므로 접힐 문구가 없음
        self._full_labels = {
            self.btn_column_preset: self.btn_column_preset.text(),
            self.btn_row_group: self.btn_row_group.full_label,
        }
        for button, text in self._full_labels.items():
            button.setAccessibleName(text)
        self._icon_specs = {
            self.btn_column_preset: ("eye", 6),
            self.btn_row_group: ("folder-tree", 6),
            self.btn_auto_fit: ("fit-columns-width", 0),
            self.btn_compact: ("minimize-2", 0),
            self.btn_review_filter: ("alert-triangle", 0),
            self.btn_vary_filter: ("margins-vary", 0),
        }
        self._icon_pads = {button: pad for button, (_name, pad) in self._icon_specs.items()}
        self._preset_base_tooltip = self.btn_column_preset.toolTip()
        # - 아이콘 사양을 먼저 잡은 뒤에야 좁게 보기 초기 아이콘을 그릴 수 있음
        self._apply_compact_appearance()
        self._refresh_reset_button()
        for chip in (self.btn_reset_filters, self.btn_review_filter, self.btn_vary_filter):
            chip.installEventFilter(self)

    def _create_chip(
        self, spec: tuple[str, str, str, str, str, str]
    ) -> tuple[QPushButton, FilterBarCountBadge]:
        """칩 명세로 누름 상태 칩과 그 개수 배지를 만듦

        - 아이콘은 테마 반영 때 `_icon_specs`로 함께 다시 그림
        """
        _key, object_name, label, tooltip, _icon, _badge_tone = spec
        button = QPushButton("", self)
        button.setObjectName(object_name)
        button.setCheckable(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(tooltip)
        button.setAccessibleName(label)
        button.setVisible(False)
        return button, FilterBarCountBadge(button)

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """개수 배지를 겹쳐 둔 버튼의 폭이 바뀌면 배지 위치를 다시 잡음"""
        if a1 is not None and a1.type() == QEvent.Type.Resize:
            if a0 is self.btn_reset_filters:
                self._place_badge(self.btn_reset_filters, self._reset_filters_badge)
            elif a0 is self.btn_review_filter:
                self._place_badge(self.btn_review_filter, self._review_filter_badge)
            elif a0 is self.btn_vary_filter:
                self._place_badge(self.btn_vary_filter, self._vary_filter_badge)
        return super().eventFilter(a0, a1)

    def minimumSizeHint(self) -> QSize:
        """가장 깊은 단계까지 접혔을 때 필요한 폭을 최소 크기로 알려 창이 그만큼 좁아질 수 있게 함

        - 기본 최소 힌트는 모든 글자를 펼친 폭이라, 그대로 두면 창이 좁아지기 전에 막혀 접힘이 일어나지 않음
        """
        if not self._collapse_ready:
            return super().minimumSizeHint()
        if self._minimal_width <= 0 and not self._measuring_minimum:
            self._measuring_minimum = True
            try:
                self._update_minimal_width()
            finally:
                self._measuring_minimum = False
        hint = super().minimumSizeHint()
        width = self._minimal_width if self._minimal_width > 0 else hint.width()
        return QSize(width, hint.height())

    def resizeEvent(self, a0: QResizeEvent | None) -> None:
        """폭이 바뀔 때마다 단계별 접힘을 다시 판단"""
        super().resizeEvent(a0)
        self._evaluate_collapse()

    def showEvent(self, a0: QShowEvent | None) -> None:
        """처음 보이거나 다시 보일 때 지금 폭 기준으로 접힘 단계를 다시 판단"""
        super().showEvent(a0)
        self._evaluate_collapse()

    @property
    def collapse_level(self) -> int:
        """지금 적용된 접힘 단계(0이면 모든 글자 표시)"""
        return self._collapse_level

    def _collapse_step_for(self, button: QPushButton) -> int:
        """그 버튼이 아이콘만 남는 접힘 단계. 접힘 대상이 아니면 단계 밖 값"""
        steps: dict[QPushButton, int] = {
            self.btn_review_filter: COLLAPSE_LEVEL_CHIPS,
            self.btn_vary_filter: COLLAPSE_LEVEL_CHIPS,
            self.btn_column_preset: COLLAPSE_LEVEL_DROPDOWNS,
            self.btn_row_group: COLLAPSE_LEVEL_DROPDOWNS,
        }
        return steps.get(button, COLLAPSE_LEVEL_DROPDOWNS + 1)

    def _set_button_label(self, button: QPushButton, text: str) -> None:
        """전체 문구를 기억하고, 지금 단계가 이 버튼을 접었다면 빈 글자로 그림"""
        self._full_labels[button] = text
        button.setAccessibleName(self._accessible_names.get(button, text))
        self._sync_button_label(button)

    def _sync_button_label(self, button: QPushButton) -> None:
        """접힘 단계에 맞춰 이 버튼의 글자를 전체 문구 또는 빈 값으로 맞춤"""
        full = self._full_labels.get(button, "")
        collapsed = self._collapse_level >= self._collapse_step_for(button)
        button.setText("" if collapsed else full)

    def _row_widgets(self) -> list[QWidget]:
        """한 줄에 놓인 위젯을 줄 순서대로 반환"""
        return [
            self.search_edit,
            self.btn_reset_filters,
            self.btn_review_filter,
            self.btn_vary_filter,
            self._row_divider,
            self.btn_column_preset,
            self.btn_row_group,
            self.btn_auto_fit,
            self.btn_compact,
        ]

    def _required_width(self) -> int:
        """지금 표시 중인 위젯을 글자 잘림 없이 한 줄에 놓는 데 필요한 폭

        - 검색창은 늘어나는 칸이라 최소 폭을 기준으로 함
        - 나머지는 전체 글자 폭과 최소 폭 중 큰 값으로 계산
        """
        widgets = [widget for widget in self._row_widgets() if not widget.isHidden()]
        if not widgets:
            return 0
        total = 0
        for widget in widgets:
            if widget is self.search_edit:
                total += self.search_edit.minimumWidth()
                continue
            total += max(widget.sizeHint().width(), widget.minimumWidth())
        margins = self._row_layout.contentsMargins()
        total += self._row_layout.spacing() * (len(widgets) - 1)
        total += margins.left() + margins.right()
        return total

    def _evaluate_collapse(self) -> None:
        """폭에 맞는 가장 얕은 접힘 단계를 골라 적용

        - 화면에 보이기 전에는 폭이 실제 창 폭이 아니므로 모든 글자를 그대로 둠
        - 단계마다 필요한 폭을 다시 계산해, 그 단계로도 넘치면 다음 단계로 넘어감
        """
        if self._evaluating_collapse:
            return
        if not self.isVisible():
            self._apply_collapse_parts(COLLAPSE_LEVEL_FULL)
            return
        self._evaluating_collapse = True
        try:
            # - 창이 좁아질 수 있는 하한은 가장 깊이 접었을 때 필요한 폭이어야 함
            self._update_minimal_width()
            available = self.width() - COLLAPSE_SAFETY_MARGIN_PX
            level = COLLAPSE_LEVEL_DROPDOWNS
            for candidate in range(COLLAPSE_LEVEL_FULL, COLLAPSE_LEVEL_DROPDOWNS + 1):
                self._apply_collapse_parts(candidate)
                level = candidate
                if self._required_width() <= available:
                    break
            self._apply_collapse_parts(level)
        finally:
            self._evaluating_collapse = False

    def _update_minimal_width(self) -> None:
        """가장 깊이 접었을 때 필요한 폭을 다시 계산하고 원래 표시 단계로 되돌림"""
        previous = self._collapse_level
        self._apply_collapse_parts(COLLAPSE_LEVEL_DROPDOWNS)
        minimal = self._required_width()
        self._apply_collapse_parts(previous)
        if minimal == self._minimal_width:
            return
        self._minimal_width = minimal
        self.updateGeometry()

    def _apply_collapse_parts(self, level: int) -> None:
        """단계에 맞춰 버튼 글자, 검색창 최소 폭, 개수 배지, 아이콘 여백을 맞춤"""
        self._collapse_level = level
        for button in self._full_labels:
            self._sync_button_label(button)
        self.search_edit.setMinimumWidth(
            SEARCH_COMPACT_MIN_WIDTH_PX if level >= COLLAPSE_LEVEL_DROPDOWNS else SEARCH_MIN_WIDTH_PX
        )
        chips_collapsed = level >= COLLAPSE_LEVEL_CHIPS
        self._update_badge(
            self.btn_review_filter,
            self._review_filter_badge,
            self._state.review_count,
            chips_collapsed,
        )
        self._update_badge(
            self.btn_vary_filter,
            self._vary_filter_badge,
            self._state.vary_count,
            chips_collapsed,
        )
        self._sync_icon_padding()
        self.btn_row_group.refresh_badge()
        self._refresh_collapsed_tooltips()

    def _sync_icon_padding(self) -> None:
        """아이콘 여백이 필요한 버튼만 다시 그려 잦은 폭 변경에서 SVG 렌더링을 반복하지 않음"""
        for button, (name, pad_right) in self._icon_specs.items():
            target = 0 if self._is_collapsed(button) else pad_right
            if self._icon_pads.get(button) == target:
                continue
            self._icon_pads[button] = target
            set_button_icon(button, name, palette=self._palette, size=14, pad_right=target)

    def _is_collapsed(self, button: QPushButton) -> bool:
        """이 버튼이 지금 단계에서 글자 없이 아이콘만 보이는지"""
        return self._collapse_level >= self._collapse_step_for(button)

    def _update_badge(
        self,
        button: QPushButton,
        badge: FilterBarCountBadge,
        count: int,
        collapsed: bool,
    ) -> None:
        """개수가 있고 칩이 접힌 동안에만 버튼 오른쪽 위 배지를 보임

        - 배지가 아이콘을 덮지 않도록 그만큼 버튼 최소 폭을 늘리고, 펼치면 되돌림
        """
        badge.set_count(count)
        show_badge = collapsed and count > 0 and not button.isHidden()
        badge.setVisible(show_badge)
        if show_badge and button not in self._chip_base_widths:
            # - 글자를 비운 상태의 폭은 아이콘과 좌우 여백만 담으므로 배지 폭을 더할 기준으로 씀
            self._chip_base_widths[button] = button.sizeHint().width()
        base = self._chip_base_widths.get(button, 0)
        button.setMinimumWidth(base + badge.width() if show_badge else 0)
        self._place_badge(button, badge)

    def _place_badge(self, button: QPushButton, badge: FilterBarCountBadge) -> None:
        """배지를 버튼 오른쪽 위 모서리에 붙임"""
        if badge.isHidden():
            return
        x = max(0, button.width() - badge.width() - COUNT_BADGE_OFFSET_PX)
        badge.move(x, COUNT_BADGE_OFFSET_PX)

    def _refresh_collapsed_tooltips(self) -> None:
        """접힌 버튼의 툴팁에 지금 값을 덧붙여 글자 없이도 현재 상태를 알 수 있게 함"""
        self.btn_column_preset.setToolTip(
            self._tooltip_with_value(
                self._preset_base_tooltip,
                f"{COLUMN_PRESET_PREFIX}{preset_label(self._preset_key)}",
                COLLAPSE_LEVEL_DROPDOWNS,
            )
        )
        self.btn_row_group.setToolTip(
            self._tooltip_with_value(
                ROW_GROUP_TOOLTIP, self.btn_row_group.selection_text, COLLAPSE_LEVEL_DROPDOWNS
            )
        )
        self.btn_review_filter.setToolTip(
            self._tooltip_with_value(
                REVIEW_CHIP_TOOLTIP,
                f"{REVIEW_CHIP_LABEL} {self._state.review_count}",
                COLLAPSE_LEVEL_CHIPS,
            )
        )
        self.btn_vary_filter.setToolTip(
            self._tooltip_with_value(
                VARY_CHIP_TOOLTIP,
                f"{VARY_CHIP_LABEL} {self._state.vary_count}",
                COLLAPSE_LEVEL_CHIPS,
            )
        )

    def _tooltip_with_value(self, base: str, value: str, step: int) -> str:
        """이 버튼이 접힌 단계면 기본 툴팁 아래에 현재 값을 덧붙임"""
        if self._collapse_level < step:
            return base
        return CURRENT_VALUE_TOOLTIP_TEMPLATE.format(base=base, value=value)

    def set_any_filter_active(self, active: bool) -> None:
        """활성화된 필터 존재 여부에 따라 전체 필터 초기화 버튼 노출 갱신"""
        self._state.any_filter_active = active
        self._refresh_reset_button()

    def _refresh_reset_button(self) -> None:
        """통합 초기화 버튼의 노출, 총 개수 배지, 활성 필터 나열 툴팁을 한 번에 맞춤"""
        review = self.btn_review_filter.isChecked()
        vary = self.btn_vary_filter.isChecked()
        search = self.search_edit.text()
        count = self._state.active_filter_count(search, review=review, vary=vary)
        self.btn_reset_filters.setVisible(self._state.any_filter_active and count > 0)
        self._reset_filters_badge.set_count(count)
        self._reset_filters_badge.setVisible(count > 0)
        self._place_badge(self.btn_reset_filters, self._reset_filters_badge)
        labels = self._state.active_filter_labels(search, review=review, vary=vary)
        lines = [RESET_BUTTON_TEXT]
        if labels:
            lines.append(f"적용 중인 필터 ({count}개)")
            lines.extend(f"- {label}" for label in labels)
        lines.append(RESET_TOOLTIP_HINT)
        self.btn_reset_filters.setToolTip("\n".join(lines))
        self._evaluate_collapse()

    def set_review_flagged_count(self, count: int) -> None:
        """여백 확인 필요 영상 수를 칩 라벨에 반영하고, 0이면 칩을 숨김

        - 개수가 0이 되면 켜져 있던 필터도 함께 풀어 빈 표가 남지 않게 함
        - 0이 아닌 동안에는 칩이 필터 해제 뒤에도 남아 다시 켤 수 있음
        """
        self._state.set_review_count(count)
        self._apply_chip_visibility(
            self.btn_review_filter, REVIEW_CHIP_LABEL, self._state.review_count
        )

    def set_vary_flagged_count(self, count: int) -> None:
        """구간별 여백 차이 영상 수를 칩 라벨에 반영하고, 0이면 칩을 숨김"""
        self._state.set_vary_count(count)
        self._apply_chip_visibility(
            self.btn_vary_filter, VARY_CHIP_LABEL, self._state.vary_count
        )

    def _apply_chip_visibility(self, button: QPushButton, label: str, count: int) -> None:
        """칩 개수 문구와 노출을 맞추고, 0이면 켜짐을 먼저 풀어 프록시 필터도 함께 풀리게 함"""
        if count <= 0:
            button.setChecked(False)
            button.setVisible(False)
            self._evaluate_collapse()
            return
        self._set_button_label(button, f"{label} {count}")
        button.setVisible(True)
        self._evaluate_collapse()

    @property
    def review_filter_enabled(self) -> bool:
        """여백 확인 필요 칩이 켜져 있는지 반환"""
        return self.btn_review_filter.isChecked()

    @property
    def vary_filter_enabled(self) -> bool:
        """구간별 여백 차이 칩이 켜져 있는지 반환"""
        return self.btn_vary_filter.isChecked()

    def clear_chip_filters(self) -> None:
        """필터 초기화에서 두 칩을 시그널 없이 끔(칩은 개수가 있는 동안 남음)"""
        self._updating = True
        try:
            self.btn_review_filter.setChecked(False)
            self.btn_vary_filter.setChecked(False)
        finally:
            self._updating = False
        self._refresh_reset_button()

    def set_chip_filters(self, *, review: bool, vary: bool) -> None:
        """두 칩의 켜짐 상태를 시그널 없이 반영. 개수가 없는 칩은 켜지 않음"""
        review_checked, vary_checked = self._state.restored_chip_checks(review=review, vary=vary)
        self._updating = True
        try:
            self.btn_review_filter.setChecked(review_checked)
            self.btn_vary_filter.setChecked(vary_checked)
        finally:
            self._updating = False
        self._refresh_reset_button()

    def _on_chip_toggled(self, _checked: bool) -> None:
        """칩 변화를 복원 중이 아닐 때만 두 칩 상태를 한 번에 알림"""
        if not self._updating:
            self._refresh_reset_button()
            self.chip_filters_changed.emit(
                self.btn_review_filter.isChecked(), self.btn_vary_filter.isChecked()
            )

    def _on_preset_action(self, preset_key: str) -> None:
        """프리셋 메뉴 항목 선택을 라벨에 반영하고 시그널로 알림"""
        self.set_column_preset(preset_key)
        self.column_preset_selected.emit(preset_key)

    def set_column_preset(self, preset_key: str) -> None:
        """현재 열 프리셋을 드롭다운 라벨과 체크 표시에 시그널 없이 반영

        - 사용자 지정처럼 메뉴에 없는 키는 어느 항목도 선택하지 않고 라벨만 바꿈
        """
        self._preset_key = preset_key
        self._set_button_label(self.btn_column_preset, f"{COLUMN_PRESET_PREFIX}{preset_label(preset_key)}")
        selected = self._preset_actions.get(preset_key)
        if selected is not None:
            selected.setChecked(True)
            self._evaluate_collapse()
            return
        if preset_key == PRESET_CUSTOM:
            clear_radio_checks(self._preset_group, self._preset_actions.values())
        self._evaluate_collapse()

    def set_row_group_options(self, options: list[tuple[str, str]]) -> None:
        """행 묶기 메뉴에 넣을 (키, 이름) 목록을 그룹 버튼에 반영"""
        self.btn_row_group.set_options(options)

    def set_row_group_counts(self, counts: dict[str, int]) -> None:
        """행 묶기 메뉴 항목별 그룹 수를 그룹 버튼에 반영

        - 항목이 이미 있으면 메뉴를 다시 만들지 않고 오른쪽 알약만 고침
        """
        self.btn_row_group.set_counts(counts)

    def set_row_group(self, group_by: str, *, label: str, count: int) -> None:
        """지금 적용 중인 묶기 키를 버튼 글자, 알약 배지, 메뉴 체크에 시그널 없이 반영

        - 버튼이 가진 전체 문구를 폭 캐시에 넣어야 접힘 단계 판단이 같은 폭으로 이어짐
        """
        self.btn_row_group.set_selection(group_by, label=label, count=count)
        self._set_button_label(self.btn_row_group, self.btn_row_group.full_label)
        self._evaluate_collapse()

    def set_compact(self, enabled: bool) -> None:
        """좁게 보기 상태를 시그널 없이 저장값에 맞추고 아이콘, 툴팁, 접근성 이름을 갱신"""
        self._compact_mode = bool(enabled)
        self._apply_compact_appearance()

    def _on_compact_clicked(self) -> None:
        """좁게 보기를 뒤집어 아이콘을 바꾸고 바뀐 상태를 알림"""
        self._compact_mode = not self._compact_mode
        self._apply_compact_appearance()
        if not self._updating:
            self.compact_toggled.emit(self._compact_mode)

    def _apply_compact_appearance(self) -> None:
        """좁게 보기 상태에 맞춰 아이콘, 접근성 이름, 툴팁을 함께 바꿈

        - 켜짐이면 누르면 기본 크기로 돌아간다는 뜻의 `maximize-2`
        - 꺼짐이면 누르면 좁게 보는 상태가 된다는 뜻의 `minimize-2`
        """
        if self._compact_mode:
            icon_name, label, tooltip = COMPACT_ICON_ON, COMPACT_EXIT_LABEL, COMPACT_EXIT_TOOLTIP
        else:
            icon_name, label, tooltip = COMPACT_ICON_OFF, COMPACT_BUTTON_TEXT, COMPACT_TOOLTIP
        set_button_icon(self.btn_compact, icon_name, palette=self._palette, size=14, pad_right=0)
        # - 테마가 바뀔 때 같은 아이콘을 다시 그리도록 이름도 지금 상태로 맞춤
        self._icon_specs[self.btn_compact] = (icon_name, 0)
        self.btn_compact.setAccessibleName(label)
        self.btn_compact.setToolTip(tooltip)

    def is_compact(self) -> bool:
        """좁게 보기 상태인지 반환"""
        return self._compact_mode

    def _on_search_text_changed(self, text: str) -> None:
        """검색어 입력 변화를 묶어 알림, 입력이 비면 기다리지 않고 바로 알림"""
        self._refresh_reset_button()
        if not text:
            self._emit_filter_changed()
            return
        self._search_timer.start()

    def _emit_filter_changed(self) -> None:
        """대기 중인 검색어 타이머를 끝내고 필터 변경을 한 번 알림"""
        self._search_timer.stop()
        self.filter_changed.emit()

    def flush_pending(self) -> None:
        """대기 중인 검색어 반영이 있으면 기다리지 않고 지금 알림"""
        if not self._search_timer.isActive():
            return
        self._emit_filter_changed()

    def attach_exception_button(self, header_bar: HeaderBar) -> None:
        """예외 규칙 버튼을 헤더 바에 두고, 이 바가 가진 규칙 상태를 그 버튼으로 넘김

        - 버튼은 대상 범위 설정인 `하위 폴더 포함` 옆에 있어야 해서 헤더 바가 소유
        - 규칙 목록과 비활성 수는 저장/복원 경로가 이 바를 거치므로 여기서 받아 전달
        """
        self._exception_button_host = header_bar
        self._refresh_exception_button()

    def _refresh_exception_button(self) -> None:
        """예외 규칙 버튼 툴팁과 배지를 지금 규칙 목록에 맞춤"""
        host = self._exception_button_host
        if host is None:
            return
        host.set_exception_tokens(self._state.exception_tokens())
        host.set_disabled_exception_count(self._state.disabled_count)

    def set_active_column_filter_count(self, count: int) -> None:
        """활성화된 열 헤더 동적 필터 개수를 통합 초기화 버튼의 총 개수와 툴팁에 반영

        - 열 필터 전용 해제 버튼은 더 이상 보이지 않으므로 숨김 상태만 유지
        """
        self._state.set_column_filter_count(count)
        self.btn_clear_col_filters.setVisible(False)
        self._refresh_reset_button()

    def set_column_filter_count(self, count: int) -> None:
        """열 헤더 필터 개수를 통합 초기화 배지와 툴팁에 반영"""
        self.set_active_column_filter_count(count)

    def set_disabled_exception_count(self, count: int) -> None:
        """비활성화된 예외 규칙 건수를 예외 규칙 버튼 라벨, 툴팁에 반영"""
        self._state.set_disabled_count(count)
        self._refresh_exception_button()
        self._evaluate_collapse()

    def get_exception_tokens(self) -> list[str]:
        """현재 등록된 활성 예외 규칙 토큰 리스트 복사본을 순서대로 반환"""
        return self._state.exception_tokens()

    def set_exception_tokens(self, tokens: list[str]) -> None:
        """활성 예외 규칙 토큰 목록을 갱신하고 변경 시그널을 발행"""
        self._state.set_exception_tokens(tokens)
        self._refresh_exception_button()
        self._evaluate_collapse()
        if not self._updating:
            self.exceptions_changed.emit()

    def sync_filter_state(
        self,
        *,
        search: str,
        exception_tokens: list[str],
    ) -> None:
        """저장된 검색, 예외 규칙 상태를 툴바 컨트롤에 시그널 없이 반영"""
        self._search_timer.stop()
        self._updating = True
        try:
            self.search_edit.blockSignals(True)
            try:
                self.search_edit.setText(search)
            finally:
                self.search_edit.blockSignals(False)
            self._state.set_exception_tokens(exception_tokens)
            self._refresh_exception_button()
        finally:
            self._updating = False
        self._refresh_reset_button()

    def apply_theme(self, palette: ThemePalette) -> None:
        """활성 테마 팔레트에 맞춰 검색창 및 툴바 버튼 아이콘 색상을 갱신"""
        self._palette = palette
        if self._action_search is not None:
            self._action_search.setIcon(get_icon("search", palette=palette, size=14, pad_right=7))
        for button, (name, pad_right) in self._icon_specs.items():
            set_button_icon(
                button,
                name,
                palette=palette,
                size=14,
                pad_right=0 if self._is_collapsed(button) else pad_right,
            )
        # - 예외 규칙 아이콘은 헤더 바가 배지 자리까지 스스로 관리
        set_button_icon(
            self.btn_reset_filters,
            "rotate-ccw",
            color=palette.accent_blue,
            size=BAR_ICON_SIZE_PX,
        )
        self._style_count_badges(palette)
        self.btn_row_group.apply_theme(palette)

    def _style_count_badges(self, palette: ThemePalette) -> None:
        """개수 배지를 현재 테마 팔레트 색으로 다시 칠함"""
        self._reset_filters_badge.setStyleSheet(count_badge_style(palette, "clear"))
        self._review_filter_badge.setStyleSheet(count_badge_style(palette, CHIP_REVIEW))
        self._vary_filter_badge.setStyleSheet(count_badge_style(palette, CHIP_VARY))

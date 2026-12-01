"""헤더 바 예외 규칙 버튼 아래에 붙는 실시간 예외 규칙 편집 팝오버 모듈

- 입력, 토글, 편집, 삭제, 되돌리기마다 `rules_applied`를 바로 보내 적용 버튼이 없음
- 규칙별, 합집합 매칭 수는 지금 표에 불러온 영상 목록으로 계산함
- 되돌리기 기록은 창을 닫아도 세션 동안 유지되도록 팝오버 인스턴스가 들고 있음
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PyQt6.QtCore import QEvent, QObject, QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.core.evaluation.exception_rules import validate_exception_token
from src.core.models import VideoProps
from src.gui.dialogs.exception_rule_completer import ExceptionRuleCompleter
from src.gui.dialogs.exception_rule_helpers import ExceptionHelperStrip
from src.gui.dialogs.exception_rule_row import RuleRow
from src.gui.dialogs.exception_rules_support import (
    MatchCounter,
    RuleEntry,
    RuleHistory,
    normalize_tokens,
    with_enabled,
)
from src.gui.styles.icons import get_active_palette, set_button_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.styles.stylesheet import build_stylesheet, set_state_property
from src.gui.theme import ThemeAwareMixin
from src.gui.widgets.floating_popup import (
    FLOATING_POPUP_SCREEN_MARGIN,
    AnchorPointProvider,
    FloatingPopupFrame,
    inherit_stays_on_top,
)

# - 팝오버 폭은 프로토타입 v11의 520px를 그대로 씀
POPOVER_WIDTH_PX: int = 520
# - 창이 기본 폭보다 좁을 때 줄일 수 있는 최소 폭. 이보다 좁은 창에서는 조작부를 유지하려고 창 밖으로 조금 넘겨도 둠
_MIN_POPOVER_WIDTH_PX: int = 240
_CARD_PADDING_PX: int = 0
_COMPOSER_MARGINS: tuple[int, int, int, int] = (14, 12, 14, 10)
# - 입력 상자 안쪽 여백. 입력 칸 테두리를 상자가 대신 그리므로 왼쪽을 넉넉히 둠
_COMPOSER_BOX_MARGINS: tuple[int, int, int, int] = (11, 3, 4, 3)
_STRIP_MARGINS: tuple[int, int, int, int] = (12, 6, 10, 6)
_LIST_MARGINS: tuple[int, int, int, int] = (8, 6, 8, 8)
_ADD_BUTTON_SIZE: int = 28
_MINI_BUTTON_SIZE: int = 24
_ICON_SIZE_PX: int = 14
_ROW_SPACING_PX: int = 8
_LIST_MAX_HEIGHT_PX: int = 380
# - 창이 낮아도 규칙 한 줄과 스크롤 막대는 보이도록 남기는 목록 높이. 스크롤 영역은 이보다 짧아지지 않음
_MIN_LIST_HEIGHT_PX: int = 96
# - 창이 낮아도 도우미 탭 줄과 칩 한 줄은 보이도록 남기는 도우미 영역 높이. 더 좁아지면 칩 줄이 스크롤됨
_MIN_HELPER_HEIGHT_PX: int = 60
# - 경계 없이 이 팝업의 가장 큰 높이를 잴 때 쓰는 목록 상한(사실상 해제)
_NO_LIST_LIMIT_PX: int = 100_000
_DIVIDER_WIDTH_PX: int = 1
_DIVIDER_HEIGHT_PX: int = 14
_ROW_GAP_PX: int = 2

COMPOSER_PLACEHOLDER: str = "제외할 단어나 조건식 입력..."
_ADD_TOOLTIP: str = "예외 규칙을 추가합니다. (Enter)"
_ADD_ACCESSIBLE_NAME: str = "예외 규칙 추가"
_UNDO_TOOLTIP: str = "실행 취소 (Ctrl+Z)"
_REDO_TOOLTIP: str = "다시 실행 (Ctrl+Y)"
_UNDO_ACCESSIBLE_NAME: str = "실행 취소"
_REDO_ACCESSIBLE_NAME: str = "다시 실행"
CLEAR_ACCESSIBLE_NAME: str = "모두 삭제"
_CLEAR_TOOLTIP: str = "모든 예외 규칙을 삭제합니다. 실행 취소로 복원할 수 있습니다."
_CLEAR_CONFIRM_TITLE: str = "예외 규칙 모두 삭제"
_CLEAR_CONFIRM_TEMPLATE: str = (
    "등록된 예외 규칙 {n}개를 모두 삭제할까요?\n실행 취소(Ctrl+Z)로 복원할 수 있습니다."
)
MASTER_ON_LABEL: str = "모두 끄기"
MASTER_OFF_LABEL: str = "모두 켜기"
_MASTER_TOOLTIP_ALL_ON: str = "모든 예외 규칙을 한 번에 끕니다."
_MASTER_TOOLTIP_HAS_OFF: str = "모든 예외 규칙을 한 번에 켭니다."
_MATCH_PILL_TEMPLATE: str = "{n}개 매칭"
UNION_PILL_TEMPLATE: str = "{n}개 제외"
_EMPTY_LABEL_TEXT: str = "아직 등록한 예외 규칙이 없습니다."
_DUPLICATE_ERROR: str = "이미 동일한 예외 규칙이 등록되어 있습니다: '{token}'"


class _HintScrollArea(QScrollArea):
    """크기 힌트를 지정 함수가 내는 스크롤 영역

    - `QScrollArea.sizeHint`는 내용과 무관한 고정값이라 목록이나 칩 줄 높이 계산에 쓸 수 없음
    """

    def __init__(self, hint_provider: Callable[[], int], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hint_provider = hint_provider

    def sizeHint(self) -> QSize:
        """폭은 기본 힌트를, 높이는 지정 함수 값을 씀"""
        base = super().sizeHint()
        return QSize(base.width(), self._hint_provider())


class ExceptionRulesDialog(FloatingPopupFrame, ThemeAwareMixin):
    """헤더 바 예외 규칙 버튼 아래에 붙는 실시간 예외 규칙 편집 팝오버"""

    rules_applied = pyqtSignal(list, list)

    def __init__(
        self,
        active_tokens: list[str],
        disabled_tokens: list[str] | None = None,
        parent: QWidget | None = None,
        *,
        videos: Sequence[VideoProps] = (),
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            inherit_stays_on_top(
                parent,
                Qt.WindowType.Popup
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.NoDropShadowWindowHint,
            )
        )
        self.setObjectName("ExceptionRulesPopover")
        self.setFixedWidth(POPOVER_WIDTH_PX)
        self._busy: bool = False
        self._editing_index: int | None = None
        # - 내용 변경 한 묶음에서 팝오버 경계는 마지막에 한 번만 다시 잡음
        self._bounds_depth: int = 0
        self._bounds_pending: bool = False
        self._entries: tuple[RuleEntry, ...] = normalize_tokens(
            active_tokens, disabled_tokens or []
        )
        self._history = RuleHistory()
        self._counter = MatchCounter(videos)

        card, body = self._build_card("ExceptionRulesPopoverCard", _CARD_PADDING_PX)
        self._card = card
        body.setSpacing(0)
        self._build_composer(body)
        self._build_list_strip(body)
        self._build_rule_area(body)

        self._rebuild_rows()
        self._on_input_changed("")
        self.init_theme_listener()

    # ----- 구성 -----
    def _build_composer(self, body: QVBoxLayout) -> None:
        """문구 입력, 실시간 매칭 알약, 아이콘 추가 버튼, 오류 안내를 한 영역에 모음"""
        bar = QFrame(self._card)
        bar.setObjectName("ExceptionComposerBar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # - 남는 높이가 입력부가 아니라 규칙 목록으로 가도록 높이를 내용 힌트에 묶음
        bar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._composer_bar = bar
        outer = QVBoxLayout(bar)
        outer.setContentsMargins(*_COMPOSER_MARGINS)
        outer.setSpacing(4)
        box = QFrame(bar)
        box.setObjectName("ExceptionComposerBox")
        box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # - 입력 칸 둘레 테두리와 여백은 상자 프레임이 그리므로 안쪽 줄에는 여백을 두지 않음
        box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._composer_box = box
        row = QHBoxLayout(box)
        row.setContentsMargins(*_COMPOSER_BOX_MARGINS)
        row.setSpacing(_ROW_SPACING_PX)
        self.input_rule = QLineEdit(box)
        self.input_rule.setObjectName("ExceptionComposerInput")
        self.input_rule.setPlaceholderText(COMPOSER_PLACEHOLDER)
        self.input_rule.setAccessibleName("예외 규칙 입력")
        self.input_rule.textChanged.connect(self._on_input_changed)
        self.input_rule.returnPressed.connect(self._on_add_clicked)
        self.input_rule.installEventFilter(self)
        self.match_pill = QLabel("", box)
        self.match_pill.setObjectName("ExceptionMatchPill")
        self.match_pill.setToolTip("입력한 규칙에 해당하는 영상 수입니다.")
        self.match_pill.setVisible(False)
        self.btn_add = QPushButton(box)
        self.btn_add.setObjectName("ExceptionAddButton")
        self.btn_add.setFixedSize(_ADD_BUTTON_SIZE, _ADD_BUTTON_SIZE)
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add.setToolTip(_ADD_TOOLTIP)
        self.btn_add.setAccessibleName(_ADD_ACCESSIBLE_NAME)
        self._set_add_enabled(False)
        self.btn_add.clicked.connect(self._on_add_clicked)
        row.addWidget(self.input_rule, stretch=1)
        row.addWidget(self.match_pill)
        row.addWidget(self.btn_add)
        outer.addWidget(box)
        self.lbl_error = QLabel("", bar)
        self.lbl_error.setObjectName("ExceptionErrorLabel")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setVisible(False)
        outer.addWidget(self.lbl_error)
        self.helper_strip = ExceptionHelperStrip(self.input_rule, bar)
        self.helper_strip.tab_changed.connect(self._on_helper_tab_changed)
        self._helper_scroll = self._build_helper_scroll(bar)
        outer.addWidget(self._helper_scroll)
        self.completer = ExceptionRuleCompleter(self.input_rule, self._card, self)
        body.addWidget(bar)

    def _build_helper_scroll(self, parent: QWidget) -> QScrollArea:
        """도우미 탭과 칩 줄을 담는 스크롤 영역

        - 창이 낮아 칩 줄이 다 들어가지 않으면 이 영역만 스크롤되고 입력 칸과 추가 버튼은 그대로 보임
        - 가로 스크롤은 막고 칩은 폭에 맞춰 줄바꿈하므로 세로 스크롤만 필요함
        """
        area = _HintScrollArea(self._helper_hint_height, parent)
        area.setObjectName("ExceptionHelperScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        area.setWidget(self.helper_strip)
        return area

    def _helper_hint_height(self) -> int:
        """도우미 영역 높이 힌트. 고정 높이를 정했으면 그 값, 아니면 칩 줄이 요구하는 높이"""
        scroll = getattr(self, "_helper_scroll", None)
        if scroll is not None and scroll.minimumHeight() == scroll.maximumHeight():
            return scroll.minimumHeight()
        layout = self.helper_strip.layout()
        viewport = None if scroll is None else scroll.viewport()
        width = 0 if viewport is None else viewport.width()
        if layout is not None and layout.hasHeightForWidth() and width > 0:
            return layout.totalHeightForWidth(width)
        return self.helper_strip.sizeHint().height()

    def _on_helper_tab_changed(self, _tab: str) -> None:
        """도우미 탭마다 칩 줄 높이가 달라지므로 표시 중이면 팝오버 높이를 내용에 다시 맞춤

        - 표시 전에는 칩 줄 레이아웃 요청이 아직 큐에 있어 높이 힌트가 이전 탭 값이므로 먼저 처리함
        """
        if not self.isVisible():
            return
        self._update_bounds()

    def _request_bounds(self) -> None:
        """규칙 줄이나 오류 안내가 바뀌었으니 표시 중이면 팝오버 경계를 다시 잡게 예약

        - 한 번의 상태 변경이 여러 경로로 이 함수를 불러도 경계는 마지막에 한 번만 다시 잡음
        """
        if not self.isVisible():
            return
        if self._bounds_depth:
            self._bounds_pending = True
            return
        self._update_bounds()

    def _begin_bounds_batch(self) -> None:
        """내용 변경 묶음 시작. 묶음 안의 경계 요청은 마지막 한 번으로 합침"""
        self._bounds_depth += 1

    def _end_bounds_batch(self) -> None:
        """내용 변경 묶음 끝. 묶는 동안 들어온 경계 요청이 있으면 지금 한 번 다시 잡음"""
        self._bounds_depth = max(0, self._bounds_depth - 1)
        if self._bounds_depth or not self._bounds_pending:
            return
        self._bounds_pending = False
        self._request_bounds()

    def _update_bounds(self) -> None:
        """내용 높이와 지금 앵커 창 안쪽 높이 중 작은 쪽으로 높이를 다시 잡음

        - 화면, 창 크기 변경 뒤처럼 경계가 달라졌을 때만 부르고, 크기 변경 이벤트에서는 부르지 않음
        """
        if not self.reposition_to_anchor():
            self._fit_height(_NO_LIST_LIMIT_PX)

    def _helper_content_width(self) -> int:
        """도우미 칩 줄이 쓸 수 있는 폭. 세로 스크롤 막대 폭은 빼지 않음

        - `viewport()` 폭을 쓰면 지난번 세로 스크롤 막대가 잡아 둔 폭만큼 좁아져
          칩 줄이 필요 이상으로 줄바꿈되고, 그 높이가 다시 스크롤 막대를 부름
        """
        width = self._helper_scroll.contentsRect().width()
        return width if width > 0 else self._helper_scroll.width()

    def _fit_height(self, height_limit: int) -> None:
        """경계 높이에 맞춰 높이를 줄이고 도우미 칩 줄, 규칙 목록을 차례로 스크롤되게 함

        - 입력부와 목록 줄 버튼은 그대로 두고 도우미 영역과 규칙 목록만 스크롤되게 해 조작부가 경계 밖으로 나가지 않게 함
        - 목록을 다 줄여도 목록 밖 높이가 경계를 넘으면 도우미 영역을 최소 높이까지 줄여 경계 안에 들게 함
        - 목록 상한을 먼저 풀어 목록 밖 높이를 재고, 상한만 바꿔 창 높이를 직접 정함
        - 팝업 높이를 바꾸는 유일한 자리이며, 크기 변경 이벤트에서 다시 부르지 않아 재귀하지 않음
        """
        QApplication.sendPostedEvents(None, int(QEvent.Type.LayoutRequest))
        self.setFixedWidth(self._fit_width())
        QApplication.sendPostedEvents(None, int(QEvent.Type.LayoutRequest))
        self._helper_scroll.setFixedHeight(0)
        self.scroll_area.setMaximumHeight(0)
        self._activate_layout()
        chrome_height = self._layout_total()
        helper_layout = self.helper_strip.layout()
        helper_width = self._helper_content_width()
        helper_height = self.helper_strip.sizeHint().height()
        if helper_layout is not None and helper_layout.hasHeightForWidth():
            helper_height = helper_layout.totalHeightForWidth(helper_width)
        self.scroll_area.setMaximumHeight(_NO_LIST_LIMIT_PX)
        self._activate_layout()
        content_list_height = self._content_list_height()
        limit = min(height_limit, self._bound_height())
        available = max(0, height_limit - chrome_height)
        helper_height = min(helper_height, available, max(_MIN_HELPER_HEIGHT_PX, limit - chrome_height))
        self._helper_scroll.setFixedHeight(helper_height)
        self._activate_layout()
        fixed_height = chrome_height + helper_height
        available = max(0, height_limit - fixed_height)
        list_height = min(content_list_height, available, max(_MIN_LIST_HEIGHT_PX, limit - fixed_height))
        self.scroll_area.setMaximumHeight(list_height)
        self._activate_layout()
        self.resize(self.width(), fixed_height + list_height)

    def _fit_width(self) -> int:
        """앵커 창 안쪽과 화면 가용 폭에 맞춘 팝업 폭

        - 창이 기본 폭보다 좁으면 가로로 잘리지 않도록 창 안쪽 폭까지 줄이고, 최소 폭 아래로는 줄이지 않음
        - 폭을 먼저 정해야 도우미 칩 줄바꿈과 목록 높이 계산이 지금 폭을 따름
        """
        limit = POPOVER_WIDTH_PX
        screen = QApplication.screenAt(self.mapToGlobal(QPoint(0, 0))) or QApplication.primaryScreen()
        if screen is not None:
            limit = min(
                limit,
                screen.availableGeometry().width() - 2 * FLOATING_POPUP_SCREEN_MARGIN,
            )
        window = self._window_rect()
        if window.isValid():
            limit = min(limit, window.width() - 2 * FLOATING_POPUP_SCREEN_MARGIN)
        return max(limit, _MIN_POPOVER_WIDTH_PX)

    def _layout_total(self) -> int:
        """지금 상한에서 카드 레이아웃이 요구하는 전체 높이"""
        layout = self._card.layout()
        return 0 if layout is None else layout.totalSizeHint().height()

    def _activate_layout(self) -> None:
        """규칙 목록 상한과 폭 변경을 바깥, 카드, 입력부 레이아웃 크기에 지금 반영

        - 바깥 레이아웃을 맞추지 않으면 폭을 바꿔도 카드와 그 자식 폭이 이전 값이라
          칩 줄 높이와 목록 밖 높이를 잘못 잼
        """
        outer = self.layout()
        if outer is not None:
            outer.activate()
        for widget in (self._card, self._composer_bar):
            layout = widget.layout()
            if layout is not None:
                layout.activate()
        helper_layout = self.helper_strip.layout()
        if helper_layout is not None:
            helper_layout.activate()

    def sizeHint(self) -> QSize:
        """목록 상한과 관계없이 내용으로 정해지는 높이를 내는 크기 힌트

        - 기본 크기 힌트는 지금 크기에서 줄이지 않는 크기를 따르므로, 팝업을 여는 쪽이 경계를 계산할 때
          이미 상한에 맞춰 줄어 있으면 내용보다 작은 높이를 받아 경계를 넘음
        - 목록은 상한과 실제 내용 높이 중 작은 쪽까지만 늘어나므로 같은 기준으로 더함
        """
        hint = super().sizeHint()
        list_height = self._content_list_height()
        return QSize(hint.width(), self._fixed_height() + list_height)

    def _fixed_height(self) -> int:
        """규칙 목록 밖 입력부, 목록 줄, 여백이 차지하는 높이"""
        return self._layout_height()

    def _content_list_height(self) -> int:
        """규칙 목록이 내용만으로 차지하는 높이. 상한을 넘지 않음

        - `QScrollArea.sizeHint`는 내용과 무관한 기본값을 내므로 안쪽 규칙 줄 위젯의 힌트를 씀
        """
        return min(self._rows_host.sizeHint().height(), _LIST_MAX_HEIGHT_PX)

    def _layout_height(self) -> int:
        """지금 내용의 레이아웃 전체 높이에서 규칙 목록이 차지하는 높이를 뺀 목록 밖 높이

        - 레이아웃 전체 힌트에는 목록이 지금 상한까지만 반영되므로 같은 기준으로 빼야 함
        """
        layout = self._card.layout()
        if layout is None:
            return 0
        list_height = min(self._content_list_height(), self.scroll_area.maximumHeight())
        return layout.totalSizeHint().height() - list_height

    def _bound_height(self) -> int:
        """앵커를 따라갈 때 팝업을 두어야 하는 높이. 앵커 창 안쪽 높이, 추적 중이 아니면 화면 가용 영역 높이

        - 앵커 버튼 아래로 여는 만큼 앵커 위쪽 높이를 빼서 팝업 아래 끝이 창 안쪽을 넘지 않게 함
        """
        window = self._window_rect()
        if not window.isValid():
            screen = QApplication.screenAt(self.mapToGlobal(QPoint(0, 0))) or QApplication.primaryScreen()
            if screen is None:
                return self.height()
            return screen.availableGeometry().height() - 2 * FLOATING_POPUP_SCREEN_MARGIN
        point = self._anchor_provider() if self._anchor_provider is not None else None
        if point is None:
            return window.height()
        return window.bottom() - point.y() + 1

    def _build_list_strip(self, body: QVBoxLayout) -> None:
        """전체 토글 칩, 합집합 제외 알약, 구분선, 되돌리기와 다시 실행을 한 줄에 모음"""
        strip = QFrame(self._card)
        strip.setObjectName("ExceptionListStrip")
        strip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        strip.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QHBoxLayout(strip)
        layout.setContentsMargins(*_STRIP_MARGINS)
        layout.setSpacing(6)
        self.master_chip = QPushButton(MASTER_OFF_LABEL, strip)
        self.master_chip.setObjectName("ExceptionMasterChip")
        self.master_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.master_chip.setToolTip(_MASTER_TOOLTIP_HAS_OFF)
        self.master_chip.clicked.connect(self._on_master_clicked)
        self.union_pill = QLabel(UNION_PILL_TEMPLATE.format(n=0), strip)
        self.union_pill.setObjectName("ExceptionUnionPill")
        self.union_pill.setToolTip("켜진 예외 규칙에 해당해 대상에서 빠지는 영상 수입니다.")
        divider = QFrame(strip)
        divider.setObjectName("ExceptionStripDivider")
        divider.setFixedSize(_DIVIDER_WIDTH_PX, _DIVIDER_HEIGHT_PX)
        self.btn_clear = self._make_mini_button(
            strip, "trash", _CLEAR_TOOLTIP, CLEAR_ACCESSIBLE_NAME, self._on_clear_clicked
        )
        self.btn_undo = self._make_mini_button(
            strip, "undo-2", _UNDO_TOOLTIP, _UNDO_ACCESSIBLE_NAME, self.undo
        )
        self.btn_redo = self._make_mini_button(
            strip, "redo-2", _REDO_TOOLTIP, _REDO_ACCESSIBLE_NAME, self.redo
        )
        layout.addWidget(self.master_chip)
        layout.addStretch(1)
        layout.addWidget(self.union_pill)
        layout.addWidget(divider)
        layout.addWidget(self.btn_clear)
        layout.addWidget(self.btn_undo)
        layout.addWidget(self.btn_redo)
        body.addWidget(strip)

    def _make_mini_button(
        self,
        parent: QWidget,
        icon_name: str,
        tooltip: str,
        accessible_name: str,
        on_click: Callable[[], object],
    ) -> QPushButton:
        """아이콘만 든 작은 스트립 버튼 생성"""
        button = QPushButton(parent)
        button.setObjectName("ExceptionMiniButton")
        button.setProperty("iconName", icon_name)
        button.setFixedSize(_MINI_BUTTON_SIZE, _MINI_BUTTON_SIZE)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(tooltip)
        button.setAccessibleName(accessible_name)
        button.clicked.connect(lambda: on_click())
        return button

    def _build_rule_area(self, body: QVBoxLayout) -> None:
        """규칙 줄을 담는 스크롤 영역과 빈 목록 안내"""
        self.scroll_area = _HintScrollArea(self._content_list_height, self._card)
        self.scroll_area.setObjectName("ExceptionRuleScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setMaximumHeight(_LIST_MAX_HEIGHT_PX)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._rows_host = QWidget(self.scroll_area)
        self._rows_host.setObjectName("ExceptionRowsHost")
        self._rows_layout = QVBoxLayout(self._rows_host)
        self._rows_layout.setContentsMargins(*_LIST_MARGINS)
        self._rows_layout.setSpacing(_ROW_GAP_PX)
        self._empty_label = QLabel(_EMPTY_LABEL_TEXT, self._rows_host)
        self._empty_label.setObjectName("ExceptionEmptyLabel")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._rows_layout.addWidget(self._empty_label)
        self._rows_layout.addStretch(1)
        self.scroll_area.setWidget(self._rows_host)
        body.addWidget(self.scroll_area)

    # ----- 목록 구성 -----
    def rule_rows(self) -> list[RuleRow]:
        """지금 그려진 규칙 줄 목록"""
        rows: list[RuleRow] = []
        for index in range(self._rows_layout.count()):
            item = self._rows_layout.itemAt(index)
            widget = item.widget() if item is not None else None
            if isinstance(widget, RuleRow):
                rows.append(widget)
        return rows

    def _clear_rows(self) -> None:
        """지금 그려 둔 규칙 줄을 레이아웃에서 걷어냄"""
        self._editing_index = None
        for row in self.rule_rows():
            self._rows_layout.removeWidget(row)
            row.hide()
            row.deleteLater()

    def _rebuild_rows(self) -> None:
        """규칙 목록과 매칭 수를 다시 그려 표시를 지금 상태에 맞춤"""
        palette = get_active_palette()
        self._clear_rows()
        for index, entry in enumerate(self._entries):
            row = RuleRow(
                index, entry, self._counter.count_for(entry.token), palette, self._rows_host
            )
            row.toggled.connect(self._on_row_toggled)
            row.edit_requested.connect(self._on_row_edit_requested)
            row.delete_requested.connect(self._on_row_delete)
            row.edit_committed.connect(self._on_row_edit_committed)
            row.edit_cancelled.connect(self._on_row_edit_cancelled)
            self._rows_layout.insertWidget(self._rows_layout.count() - 1, row)
        # - 표시 중 새로 만든 줄은 스스로 숨은 상태라 목록 컨테이너 크기 힌트에 들어가지 않음
        #   (규칙을 더해도 목록 높이가 그대로라 팝오버가 한 줄 높이에 머묾)
        if self._rows_host.isVisible():
            for row in self.rule_rows():
                row.show()
        self._empty_label.setVisible(not self._entries)
        self._refresh_strip()
        self._request_bounds()

    def _refresh_strip(self) -> None:
        """전체 토글 칩 문구, 합집합 제외 알약, 지우기, 되돌리기와 다시 실행 가능 상태를 맞춤"""
        count = len(self._entries)
        all_on = count > 0 and all(entry.enabled for entry in self._entries)
        self.master_chip.setText(MASTER_ON_LABEL if all_on else MASTER_OFF_LABEL)
        self.master_chip.setToolTip(_MASTER_TOOLTIP_ALL_ON if all_on else _MASTER_TOOLTIP_HAS_OFF)
        self.master_chip.setEnabled(count > 0 and not self._busy)
        set_state_property(self.master_chip, "allOn", all_on)
        excluded = self._counter.union_count(self._entries)
        self.union_pill.setText(UNION_PILL_TEMPLATE.format(n=excluded))
        set_state_property(self.union_pill, "hasHits", excluded > 0)
        self.btn_clear.setEnabled(count > 0 and not self._busy)
        self.btn_undo.setEnabled(self._history.can_undo and not self._busy)
        self.btn_redo.setEnabled(self._history.can_redo and not self._busy)
        self._paint_strip_icons()

    def _paint_strip_icons(self) -> None:
        """지우기, 되돌리기, 다시 실행 버튼 아이콘 색을 가능 상태에 맞춰 갱신"""
        palette = get_active_palette()
        for button in (self.btn_clear, self.btn_undo, self.btn_redo):
            name = button.property("iconName")
            color = palette.text_secondary if button.isEnabled() else palette.text_muted
            set_button_icon(button, str(name), color=color, size=_ICON_SIZE_PX, pad_right=0)

    # ----- 상태 변경 -----
    def _apply_entries(self, entries: Sequence[RuleEntry], *, record: bool = True) -> None:
        """바뀐 규칙 목록을 반영해 다시 그리고 적용 결과를 즉시 알림

        - 다시 그리기와 입력 상태 갱신이 각각 경계를 요청해도 한 번만 다시 잡도록 묶음
        """
        self._begin_bounds_batch()
        try:
            if record:
                self._history.record(self._entries)
            self._entries = tuple(entries)
            self._rebuild_rows()
            self._refresh_composer()
        finally:
            self._end_bounds_batch()
        self._emit_applied()

    def _emit_applied(self) -> None:
        """켜진 규칙과 꺼진 규칙 목록을 지금 바로 알림"""
        self.rules_applied.emit(
            [entry.token for entry in self._entries if entry.enabled],
            [entry.token for entry in self._entries if not entry.enabled],
        )

    def get_tokens(self) -> tuple[list[str], list[str]]:
        """현재 목록의 (활성 규칙 목록, 비활성 규칙 목록)"""
        return (
            [entry.token for entry in self._entries if entry.enabled],
            [entry.token for entry in self._entries if not entry.enabled],
        )

    def set_videos(self, videos: Sequence[VideoProps]) -> None:
        """매칭 수를 셀 영상 목록을 바꾸고 표시를 갱신"""
        self._counter.set_videos(videos)
        self._begin_bounds_batch()
        try:
            self._rebuild_rows()
            self._on_input_changed(self.input_rule.text())
        finally:
            self._end_bounds_batch()

    def sync_tokens(
        self,
        active_tokens: list[str],
        disabled_tokens: list[str] | None = None,
    ) -> None:
        """외부 예외 규칙으로 목록을 맞춤. 되돌리기 기록은 세션 동안 유지"""
        self._begin_bounds_batch()
        try:
            self._entries = normalize_tokens(active_tokens, disabled_tokens or [])
            self._rebuild_rows()
            self._refresh_composer()
        finally:
            self._end_bounds_batch()

    def set_busy(self, busy: bool) -> None:
        """백그라운드 작업 중에는 입력과 규칙 변경을 잠금"""
        self._busy = busy
        self.input_rule.setEnabled(not busy)
        self.helper_strip.setEnabled(not busy)
        self._set_add_enabled(not busy and self._can_add(self.input_rule.text()))
        self._refresh_strip()


    # ----- 입력 영역 -----
    def _validate_input(self, text: str) -> str | None:
        """입력 문구의 오류 문구. 비었으면 None, 중복과 구문 오류를 차례로 봄"""
        clean = text.strip()
        if not clean:
            return None
        lowered = clean.lower()
        if any(entry.token.lower() == lowered for entry in self._entries):
            return _DUPLICATE_ERROR.format(token=clean)
        _, err = validate_exception_token(clean)
        return f"예외 규칙 오류: {err}" if err else None

    def _can_add(self, text: str) -> bool:
        """지금 추가할 수 있는 입력인지"""
        return bool(text.strip()) and self._validate_input(text) is None

    def _refresh_composer(self) -> None:
        """규칙 목록이 바뀐 뒤에도 입력 문구의 중복, 구문 오류와 추가 버튼 상태를 다시 맞춤"""
        self._on_input_changed(self.input_rule.text())

    def _on_input_changed(self, text: str) -> None:
        """입력이 바뀌면 매칭 미리 보기, 오류 안내, 추가 버튼 상태를 함께 갱신"""
        clean = text.strip()
        error = self._validate_input(text)
        self._set_add_enabled(not self._busy and self._can_add(text))
        set_state_property(self._composer_box, "invalid", bool(clean) and error is not None)
        if clean and error is None:
            matches = self._counter.count_for(clean)
            self.match_pill.setText(_MATCH_PILL_TEMPLATE.format(n=matches))
            self.match_pill.setVisible(True)
        else:
            self.match_pill.setVisible(False)
        self._show_error(error or "")

    def _set_add_enabled(self, enabled: bool) -> None:
        """추가 버튼 가능 상태를 바꾸고 가능 여부에 맞는 아이콘 색을 다시 칠함"""
        self.btn_add.setEnabled(enabled)
        self._paint_add_icon()

    def _paint_add_icon(self, palette: ThemePalette | None = None) -> None:
        """추가 버튼 아이콘을 팔레트 강조 글자색 또는 흐린 글자색으로 칠함

        - 비활성 상태는 QSS가 옅은 회색 배경을 칠하므로 흰 아이콘이 묻히지 않도록 흐린 글자색을 씀
        """
        colors = get_active_palette() if palette is None else palette
        set_button_icon(
            self.btn_add,
            "corner-down-left",
            color=colors.text_on_accent if self.btn_add.isEnabled() else colors.text_muted,
            size=_ICON_SIZE_PX,
            pad_right=0,
        )

    def _show_error(self, message: str) -> None:
        """오류 안내 라벨 표시를 맞춤. 빈 문구면 숨김

        - 안내 줄이 나타나거나 사라지면 입력부 높이가 바뀌므로 표시 중이면 팝오버 경계도 다시 잡음
        - 같은 문구를 다시 넣는 경우에는 높이가 그대로라 경계를 다시 잡지 않음
        """
        if message:
            changed = self.lbl_error.isHidden() or self.lbl_error.text() != message
            self.lbl_error.setText(message)
            self.lbl_error.setVisible(True)
        else:
            changed = not self.lbl_error.isHidden()
            self.lbl_error.clear()
            self.lbl_error.setVisible(False)
        if changed:
            self._request_bounds()

    def _on_add_clicked(self) -> None:
        if self._busy:
            return
        if self.add_rule(self.input_rule.text(), enabled=True):
            self.input_rule.clear()
            self.input_rule.setFocus()

    def add_rule(self, token: str, *, enabled: bool = True) -> bool:
        """새 규칙을 검증해 목록 끝에 추가하고 성공 여부를 반환"""
        clean = token.strip()
        if not clean:
            self._show_error("추가할 예외 규칙(단어 또는 조건식)을 입력해 주세요.")
            return False
        error = self._validate_input(clean)
        if error is not None:
            self._show_error(error)
            return False
        self._apply_entries([*self._entries, RuleEntry(clean, enabled)])
        return True

    def remove_rule(self, index: int) -> bool:
        """지정 위치의 규칙을 삭제"""
        if not 0 <= index < len(self._entries):
            return False
        entries = list(self._entries)
        del entries[index]
        self._apply_entries(entries)
        return True

    def set_all_enabled(self, enabled: bool) -> None:
        """모든 규칙의 켜짐 상태를 일괄 전환"""
        if not self._entries:
            return
        if all(entry.enabled == enabled for entry in self._entries):
            return
        self._apply_entries([with_enabled(entry, enabled) for entry in self._entries])

    def clear_all(self) -> bool:
        """모든 규칙을 한 번의 변경으로 지움. 실행 취소 한 번으로 켜짐 상태와 순서까지 되돌아감"""
        if self._busy or not self._entries:
            return False
        self._apply_entries([])
        return True

    def _on_clear_clicked(self) -> None:
        """모두 삭제 전에 확인을 받고, 확인 대화상자가 닫아 버린 팝업은 이어서 다시 띄움

        - 확인 대화상자로 팝업이 비활성 상태가 되면 닫히므로, 삭제 여부와 관계없이
          사용자가 같은 자리에서 계속 편집하도록 닫히기 전 위치나 앵커로 다시 표시함
        """
        if self._busy or not self._entries:
            return
        was_visible = self.isVisible()
        anchor = self._anchor_provider
        origin = self.mapToGlobal(QPoint(0, 0))
        answer = QMessageBox.question(
            self,
            _CLEAR_CONFIRM_TITLE,
            _CLEAR_CONFIRM_TEMPLATE.format(n=len(self._entries)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.clear_all()
        if was_visible and not self.isVisible():
            self._restore_after_confirm(anchor, origin)

    def _restore_after_confirm(
        self, anchor: AnchorPointProvider | None, origin: QPoint
    ) -> None:
        """확인 대화상자가 닫아 버린 팝업을 닫히기 전 자리에 다시 띄움

        - 앵커 추적이 남아 있으면 그대로 붙여 창 이동도 계속 따라가고,
          아니면 닫히기 전 전역 위치로 다시 열어 화면 맥락을 유지함
        """
        if anchor is not None:
            self.show_anchored(anchor)
        else:
            self.show_clamped_at(origin)

    def _on_master_clicked(self) -> None:
        all_on = bool(self._entries) and all(entry.enabled for entry in self._entries)
        self.set_all_enabled(not all_on)

    # ----- 줄 조작 -----
    def _on_row_toggled(self, index: int, enabled: bool) -> None:
        if not 0 <= index < len(self._entries):
            return
        entries = list(self._entries)
        entries[index] = with_enabled(entries[index], enabled)
        self._apply_entries(entries)

    def _on_row_delete(self, index: int) -> None:
        self.remove_rule(index)

    def _editing_row(self) -> RuleRow | None:
        """지금 인라인 편집 중인 줄. 편집 중이 아니면 None"""
        index = self._editing_index
        if index is None:
            return None
        rows = self.rule_rows()
        if not 0 <= index < len(rows):
            return None
        row = rows[index]
        return row if row.is_editing else None

    def _commit_inline_edit(self) -> None:
        """열린 인라인 편집을 기존 확정 경로로 한 번 마침

        - 빈 문구, 중복, 구문 오류면 기존 확정 처리대로 원래 문구를 유지함
        """
        row = self._editing_row()
        if row is not None:
            row.commit_edit()

    def _on_row_edit_requested(self, index: int) -> None:
        """한 번에 한 줄만 편집하도록 열린 편집을 정리한 뒤 요청한 줄을 엶

        - 같은 줄을 다시 누르면 열린 입력 칸에 포커스만 되돌림
        - 다른 줄을 누르면 열린 편집을 확정해 반영한 뒤, 다시 그린 줄에서 새 편집을 엶
        - 확정이 목록을 다시 그리므로 새 줄은 확정 뒤에 다시 찾음
        """
        editing = self._editing_row()
        if editing is not None:
            if self._editing_index == index:
                editing.focus_edit()
                return
            self._commit_inline_edit()
        rows = self.rule_rows()
        if not 0 <= index < len(rows):
            return
        self._editing_index = index
        rows[index].begin_edit()

    def _on_row_edit_cancelled(self, index: int) -> None:
        """취소된 줄이 지금 선택된 편집 줄일 때만 선택을 비움"""
        if self._editing_index == index:
            self._editing_index = None

    def _on_row_edit_committed(self, index: int, text: str) -> None:
        """인라인 편집 확정. 중복이나 구문 오류면 원래 문구로 되돌림

        - 다시 그리기와 오류 안내가 각각 경계를 요청해도 확정 한 번에 한 번만 다시 잡게 묶음
        """
        self._editing_index = None
        self._begin_bounds_batch()
        try:
            self._apply_row_edit(index, text)
        finally:
            self._end_bounds_batch()

    def _apply_row_edit(self, index: int, text: str) -> None:
        """확정한 문구를 검증해 반영하고, 반영하지 못하면 원래 문구로 다시 그림"""
        if not 0 <= index < len(self._entries):
            self._rebuild_rows()
            return
        current = self._entries[index]
        clean = text.strip()
        if not clean or clean == current.token:
            self._rebuild_rows()
            return
        lowered = clean.lower()
        duplicate = any(
            position != index and entry.token.lower() == lowered
            for position, entry in enumerate(self._entries)
        )
        if duplicate:
            self._rebuild_rows()
            self._show_error(_DUPLICATE_ERROR.format(token=clean))
            return
        _, err = validate_exception_token(clean)
        if err:
            self._rebuild_rows()
            self._show_error(f"예외 규칙 오류: {err}")
            return
        entries = list(self._entries)
        entries[index] = RuleEntry(clean, current.enabled)
        self._apply_entries(entries)

    def cancel_inline_edit(self) -> bool:
        """인라인 편집 중이면 그 편집만 취소하고 True 반환"""
        index = self._editing_index
        if index is None:
            return False
        self._editing_index = None
        rows = self.rule_rows()
        if 0 <= index < len(rows):
            rows[index].cancel_edit()
        return True

    # ----- 되돌리기 -----
    def undo(self) -> bool:
        """바로 앞 규칙 목록으로 되돌리고 적용 결과를 즉시 알림"""
        if self._busy:
            return False
        previous = self._history.undo(self._entries)
        if previous is None:
            return False
        self._begin_bounds_batch()
        try:
            self._entries = previous
            self._rebuild_rows()
            self._refresh_composer()
        finally:
            self._end_bounds_batch()
        self._emit_applied()
        return True

    def redo(self) -> bool:
        """되돌린 규칙 목록을 다시 적용하고 결과를 즉시 알림"""
        if self._busy:
            return False
        restored = self._history.redo(self._entries)
        if restored is None:
            return False
        self._begin_bounds_batch()
        try:
            self._entries = restored
            self._rebuild_rows()
            self._refresh_composer()
        finally:
            self._end_bounds_batch()
        self._emit_applied()
        return True


    # ----- 키 입력과 테마 -----
    def _allows_native_text_undo(self) -> bool:
        """문구 입력에 글자가 있거나 줄 편집 중이면 그 위젯의 자체 되돌리기를 쓰게 함"""
        return self._editing_index is not None or (
            self.input_rule.hasFocus() and bool(self.input_rule.text())
        )

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """Esc로 줄 편집만 먼저 취소하고, Ctrl+Z, Ctrl+Y를 규칙 되돌리기로 연결

        - 입력에 글자가 있거나 줄을 편집하는 동안에는 원래 위젯의 텍스트 되돌리기를 그대로 씀
        - 입력 칸의 포커스가 드나들면 그 둘레 상자 테두리 강조를 함께 맞춤
        """
        if a0 is self.input_rule and a1 is not None:
            if a1.type() == QEvent.Type.FocusIn:
                set_state_property(self._composer_box, "focused", True)
            elif a1.type() == QEvent.Type.FocusOut:
                set_state_property(self._composer_box, "focused", False)
        if (
            a1 is not None
            and a1.type() == QEvent.Type.KeyPress
            and isinstance(a1, QKeyEvent)
            and self.isVisible()
        ):
            key = a1.key()
            modifiers = a1.modifiers()
            if key == Qt.Key.Key_Escape:
                if self.completer.is_open:
                    self.completer.close()
                    return True
                if self.cancel_inline_edit():
                    return True
                self.close()
                return True
            control = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
            shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
            if (
                control
                and key in (Qt.Key.Key_Z, Qt.Key.Key_Y)
                and not self._allows_native_text_undo()
            ):
                if key == Qt.Key.Key_Y or shift:
                    self.redo()
                else:
                    self.undo()
                return True
        return super().eventFilter(a0, a1)

    def apply_theme(self, palette: ThemePalette) -> None:
        """활성 테마 팔레트로 팝오버 스타일시트와 아이콘 색을 갱신"""
        self.setStyleSheet(build_stylesheet(palette))
        self._paint_add_icon(palette)
        self._paint_strip_icons()
        for row in self.rule_rows():
            row.refresh_icons(palette)


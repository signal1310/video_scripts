"""예외 규칙 팝오버 목록 위 조작 줄 위젯 모듈

- 전체 토글 칩, 합집합 제외 알약, 모두 삭제, 되돌리기, 다시 실행을 한 줄에 모음
- 버튼 클릭은 요청 신호로 올려보내고 규칙 목록 명령은 팝오버가 처리함
- 표시 문구, 가능 상태, 아이콘 색은 `refresh`와 `refresh_icons`에서 지금 상태에 맞춤
"""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from src.gui.dialogs.exception_rules_support import RuleListState
from src.gui.styles.icons import get_active_palette, set_button_icon
from src.gui.styles.stylesheet import set_state_property

_STRIP_MARGINS: tuple[int, int, int, int] = (12, 6, 10, 6)
_MINI_BUTTON_SIZE: int = 24
ICON_SIZE_PX: int = 14
_DIVIDER_WIDTH_PX: int = 1
_DIVIDER_HEIGHT_PX: int = 14

_UNDO_TOOLTIP: str = "실행 취소 (Ctrl+Z)"
_REDO_TOOLTIP: str = "다시 실행 (Ctrl+Y)"
_UNDO_ACCESSIBLE_NAME: str = "실행 취소"
_REDO_ACCESSIBLE_NAME: str = "다시 실행"
CLEAR_ACCESSIBLE_NAME: str = "모두 삭제"
_CLEAR_TOOLTIP: str = "모든 예외 규칙을 삭제합니다. 실행 취소로 복원할 수 있습니다."
MASTER_ON_LABEL: str = "모두 끄기"
MASTER_OFF_LABEL: str = "모두 켜기"
_MASTER_TOOLTIP_ALL_ON: str = "모든 예외 규칙을 한 번에 끕니다."
_MASTER_TOOLTIP_HAS_OFF: str = "모든 예외 규칙을 한 번에 켭니다."
UNION_PILL_TEMPLATE: str = "{n}개 제외"


class ExceptionRuleListStrip(QFrame):
    """규칙 목록 위의 전체 토글, 합집합 수, 삭제, 되돌리기 조작 줄"""

    master_toggle_requested = pyqtSignal()
    clear_requested = pyqtSignal()
    undo_requested = pyqtSignal()
    redo_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ExceptionListStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(*_STRIP_MARGINS)
        layout.setSpacing(6)
        self.master_chip = QPushButton(MASTER_OFF_LABEL, self)
        self.master_chip.setObjectName("ExceptionMasterChip")
        self.master_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.master_chip.setToolTip(_MASTER_TOOLTIP_HAS_OFF)
        self.master_chip.clicked.connect(lambda: self.master_toggle_requested.emit())
        self.union_pill = QLabel(UNION_PILL_TEMPLATE.format(n=0), self)
        self.union_pill.setObjectName("ExceptionUnionPill")
        self.union_pill.setToolTip("켜진 예외 규칙에 해당해 대상에서 빠지는 영상 수입니다.")
        divider = QFrame(self)
        divider.setObjectName("ExceptionStripDivider")
        divider.setFixedSize(_DIVIDER_WIDTH_PX, _DIVIDER_HEIGHT_PX)
        self.btn_clear = self._make_mini_button(
            "trash", _CLEAR_TOOLTIP, CLEAR_ACCESSIBLE_NAME, self.clear_requested.emit
        )
        self.btn_undo = self._make_mini_button(
            "undo-2", _UNDO_TOOLTIP, _UNDO_ACCESSIBLE_NAME, self.undo_requested.emit
        )
        self.btn_redo = self._make_mini_button(
            "redo-2", _REDO_TOOLTIP, _REDO_ACCESSIBLE_NAME, self.redo_requested.emit
        )
        layout.addWidget(self.master_chip)
        layout.addStretch(1)
        layout.addWidget(self.union_pill)
        layout.addWidget(divider)
        layout.addWidget(self.btn_clear)
        layout.addWidget(self.btn_undo)
        layout.addWidget(self.btn_redo)

    def _make_mini_button(
        self,
        icon_name: str,
        tooltip: str,
        accessible_name: str,
        on_click: Callable[[], object],
    ) -> QPushButton:
        """아이콘만 든 작은 조작 줄 버튼 생성"""
        button = QPushButton(self)
        button.setObjectName("ExceptionMiniButton")
        button.setProperty("iconName", icon_name)
        button.setFixedSize(_MINI_BUTTON_SIZE, _MINI_BUTTON_SIZE)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(tooltip)
        button.setAccessibleName(accessible_name)
        button.clicked.connect(lambda: on_click())
        return button

    def refresh(self, state: RuleListState, *, busy: bool = False) -> None:
        """전체 토글 칩 문구, 합집합 제외 알약, 지우기, 되돌리기와 다시 실행 가능 상태를 맞춤"""
        count = len(state.entries)
        all_on = state.all_enabled
        self.master_chip.setText(MASTER_ON_LABEL if all_on else MASTER_OFF_LABEL)
        self.master_chip.setToolTip(_MASTER_TOOLTIP_ALL_ON if all_on else _MASTER_TOOLTIP_HAS_OFF)
        self.master_chip.setEnabled(count > 0 and not busy)
        set_state_property(self.master_chip, "allOn", all_on)
        excluded = state.union_count()
        self.union_pill.setText(UNION_PILL_TEMPLATE.format(n=excluded))
        set_state_property(self.union_pill, "hasHits", excluded > 0)
        self.btn_clear.setEnabled(count > 0 and not busy)
        self.btn_undo.setEnabled(state.can_undo and not busy)
        self.btn_redo.setEnabled(state.can_redo and not busy)
        self.refresh_icons()

    def refresh_icons(self) -> None:
        """지우기, 되돌리기, 다시 실행 버튼 아이콘 색을 가능 상태에 맞춰 갱신"""
        palette = get_active_palette()
        for button in (self.btn_clear, self.btn_undo, self.btn_redo):
            name = button.property("iconName")
            color = palette.text_secondary if button.isEnabled() else palette.text_muted
            set_button_icon(button, str(name), color=color, size=ICON_SIZE_PX, pad_right=0)

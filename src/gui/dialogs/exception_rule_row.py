"""예외 규칙 팝오버의 규칙 줄, 가로 스위치, 클릭 편집 라벨 모듈

- 줄 하나의 켜짐 스위치, 모드 표기, 문구, 매칭 배지, 삭제 버튼 배치를 담당
- 스위치는 트랙과 손잡이를 직접 그려 가로 on/off 모양을 내고 확인 상태를 접근성 트리에 노출
- 팝오버 본체는 이 모듈의 `RuleRow`만 만들어 쓰고 편집 확정과 적용은 신호로 받음
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, QPoint, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QEnterEvent,
    QFocusEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from src.gui.constants import call_later
from src.gui.dialogs.exception_rules_support import RuleEntry, with_enabled
from src.gui.styles.icons import set_button_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.styles.stylesheet import set_state_property, set_state_value
from src.gui.widgets.floating_popup import is_widget_alive

ROW_MARGINS: tuple[int, int, int, int] = (6, 3, 4, 3)
ROW_SPACING_PX: int = 8
DELETE_BUTTON_SIZE: int = 22
DELETE_ICON_SIZE_PX: int = 12
DELETE_ACCESSIBLE_NAME: str = "규칙 삭제"
DELETE_TOOLTIP: str = DELETE_ACCESSIBLE_NAME
SWITCH_ACCESSIBLE_NAME: str = "예외 규칙 사용"
SWITCH_TOOLTIP: str = SWITCH_ACCESSIBLE_NAME
ROW_BADGE_TEMPLATE: str = "{n}개"
# - 가로 스위치 트랙 크기. 테두리 여백만큼 트랙을 안쪽에 그려 위젯 크기에 여백을 더함
SWITCH_TRACK_WIDTH_PX: int = 30
SWITCH_TRACK_HEIGHT_PX: int = 17
SWITCH_FOCUS_RING_PX: int = 2
SWITCH_KNOB_DIAMETER_PX: int = 11
SWITCH_KNOB_INSET_PX: int = 3
SWITCH_TOTAL_WIDTH_PX: int = SWITCH_TRACK_WIDTH_PX + 2 * SWITCH_FOCUS_RING_PX
SWITCH_TOTAL_HEIGHT_PX: int = SWITCH_TRACK_HEIGHT_PX + 2 * SWITCH_FOCUS_RING_PX
SWITCH_DISABLED_OPACITY: float = 0.45


class RuleSwitch(QCheckBox):
    """가로 on/off 스위치. 트랙과 손잡이를 직접 그리고 마우스 클릭이나 키보드로 전환함

    - QCheckBox를 써서 접근성 트리에 확인 상태(checked)와 켜기/끄기 역할이 그대로 노출됨
    - 지표를 직접 그리므로 QSS의 지표 규칙을 쓰지 않음
    - 포커스를 받아 Tab으로 이동해 Space, Enter로 전환할 수 있고, 포커스가 있으면 테두리를 그림
    """

    def __init__(self, checked: bool, palette: ThemePalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ExceptionRuleSwitch")
        self.setChecked(checked)
        self.setAccessibleName(SWITCH_ACCESSIBLE_NAME)
        self.setToolTip(SWITCH_TOOLTIP)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(SWITCH_TOTAL_WIDTH_PX, SWITCH_TOTAL_HEIGHT_PX)
        self._palette = palette
        self._hovered = False

    def set_palette_colors(self, palette: ThemePalette) -> None:
        """테마 팔레트를 바꾸고 다시 그림"""
        self._palette = palette
        self.update()

    def hitButton(self, pos: QPoint) -> bool:
        """직접 그린 스위치 전체를 클릭 대상으로 씀"""
        return self.rect().contains(pos)

    def enterEvent(self, a0: QEnterEvent | None) -> None:
        """마우스가 올라오면 트랙 색을 진하게 그림"""
        self._hovered = True
        self.update()
        super().enterEvent(a0)

    def leaveEvent(self, a0: QEvent | None) -> None:
        """마우스가 나가면 트랙 색 강조를 풂"""
        self._hovered = False
        self.update()
        super().leaveEvent(a0)

    def focusInEvent(self, a0: QFocusEvent | None) -> None:
        """포커스를 받으면 테두리를 그리도록 다시 그림"""
        super().focusInEvent(a0)
        self.update()

    def focusOutEvent(self, a0: QFocusEvent | None) -> None:
        """포커스를 잃으면 테두리를 지우도록 다시 그림"""
        super().focusOutEvent(a0)
        self.update()

    def sizeHint(self) -> QSize:
        """스위치 고정 크기"""
        return QSize(SWITCH_TOTAL_WIDTH_PX, SWITCH_TOTAL_HEIGHT_PX)

    def _paint_focus_ring(self, painter: QPainter) -> None:
        """포커스가 있으면 스위치 둘레에 강조 테두리를 그림"""
        if not self.hasFocus():
            return
        pen = QPen(QColor(self._palette.accent_blue))
        pen.setWidth(SWITCH_FOCUS_RING_PX)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        inset = SWITCH_FOCUS_RING_PX / 2
        painter.drawRoundedRect(
            QRectF(
                inset,
                inset,
                SWITCH_TOTAL_WIDTH_PX - SWITCH_FOCUS_RING_PX,
                SWITCH_TOTAL_HEIGHT_PX - SWITCH_FOCUS_RING_PX,
            ),
            SWITCH_TOTAL_HEIGHT_PX / 2,
            SWITCH_TOTAL_HEIGHT_PX / 2,
        )

    def paintEvent(self, a0: QPaintEvent | None) -> None:
        """트랙과 손잡이를 그리고 포커스가 있으면 테두리를 그림"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ring = SWITCH_FOCUS_RING_PX
        track = QRectF(
            ring,
            ring + (SWITCH_TOTAL_HEIGHT_PX - 2 * ring - SWITCH_TRACK_HEIGHT_PX) / 2,
            SWITCH_TRACK_WIDTH_PX,
            SWITCH_TRACK_HEIGHT_PX,
        )
        if not self.isEnabled():
            painter.setOpacity(SWITCH_DISABLED_OPACITY)
        if self.isChecked():
            track_color = QColor(self._palette.exception_accent)
        elif self._hovered:
            track_color = QColor(self._palette.text_muted)
        else:
            track_color = QColor(self._palette.border_focus)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        radius = track.height() / 2
        painter.drawRoundedRect(track, radius, radius)
        knob_x = (
            track.right() - SWITCH_KNOB_INSET_PX - SWITCH_KNOB_DIAMETER_PX
            if self.isChecked()
            else track.left() + SWITCH_KNOB_INSET_PX
        )
        knob_y = track.top() + (track.height() - SWITCH_KNOB_DIAMETER_PX) / 2
        painter.setBrush(QColor(self._palette.text_on_accent))
        painter.drawEllipse(
            QRectF(knob_x, knob_y, SWITCH_KNOB_DIAMETER_PX, SWITCH_KNOB_DIAMETER_PX)
        )
        painter.setOpacity(1.0)
        self._paint_focus_ring(painter)
        painter.end()


class ClickableLabel(QLabel):
    """한 번 클릭하면 규칙 편집을 시작하는 문구 라벨"""

    clicked = pyqtSignal()

    def mousePressEvent(self, a0: QMouseEvent | None) -> None:
        """왼쪽 클릭을 편집 요청으로 보내고 나머지는 기본 처리"""
        if a0 is not None and a0.button() == Qt.MouseButton.LeftButton:
            a0.accept()
            if self.isEnabled():
                self.clicked.emit()
            return
        super().mousePressEvent(a0)


class RuleRow(QFrame):
    """규칙 한 줄. 켜짐 스위치, 모드 표기, 문구, 매칭 배지, 삭제 버튼을 담음"""

    toggled = pyqtSignal(int, bool)
    edit_requested = pyqtSignal(int)
    delete_requested = pyqtSignal(int)
    edit_committed = pyqtSignal(int, str)
    edit_cancelled = pyqtSignal(int)

    def __init__(
        self,
        index: int,
        entry: RuleEntry,
        matches: int,
        palette: ThemePalette,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ExceptionRuleRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._index = index
        self._entry = entry
        self._edit: QLineEdit | None = None
        self._busy: bool = False
        self._palette = palette

        layout = QHBoxLayout(self)
        layout.setContentsMargins(*ROW_MARGINS)
        layout.setSpacing(ROW_SPACING_PX)

        self.switch = RuleSwitch(entry.enabled, palette, self)
        self.switch.toggled.connect(self._on_toggled)

        self.mode_pill = QLabel(entry.mode_label, self)
        self.mode_pill.setObjectName("ExceptionModePill")
        set_state_value(self.mode_pill, "mode", entry.mode)

        self.text = ClickableLabel(entry.token, self)
        self.text.setObjectName("ExceptionRuleText")
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.text.setToolTip("한 번 클릭하면 규칙을 바로 고칠 수 있습니다.")
        self.text.setCursor(Qt.CursorShape.IBeamCursor)
        set_state_value(self.text, "mode", entry.mode)
        self.text.clicked.connect(self._request_edit)

        self.badge = QLabel(ROW_BADGE_TEMPLATE.format(n=matches), self)
        self.badge.setObjectName("ExceptionMatchBadge")
        self.badge.setToolTip("이 규칙에 해당하는 영상 수입니다.")
        set_state_property(self.badge, "hasHits", matches > 0)

        self.btn_delete = QPushButton(self)
        self.btn_delete.setObjectName("ExceptionDeleteButton")
        self.btn_delete.setFixedSize(DELETE_BUTTON_SIZE, DELETE_BUTTON_SIZE)
        self.btn_delete.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_delete.setToolTip(DELETE_TOOLTIP)
        self.btn_delete.setAccessibleName(DELETE_ACCESSIBLE_NAME)
        self.btn_delete.clicked.connect(self._request_delete)
        self.btn_delete.installEventFilter(self)

        layout.addWidget(self.switch)
        layout.addWidget(self.mode_pill)
        layout.addWidget(self.text, stretch=1)
        layout.addWidget(self.badge)
        layout.addWidget(self.btn_delete)

        self.refresh_icons(palette)
        self._sync_disabled_look()

    @property
    def entry(self) -> RuleEntry:
        """이 줄이 보여 주는 규칙"""
        return self._entry

    @property
    def is_editing(self) -> bool:
        """인라인 편집 중인지"""
        return self._edit is not None

    @property
    def inline_edit(self) -> QLineEdit | None:
        """지금 열린 인라인 입력 칸. 편집 중이 아니면 None"""
        return self._edit

    def set_busy(self, busy: bool) -> None:
        """백그라운드 작업 중에는 줄 조작부를 잠그고, 풀 때 현재 규칙 상태로 되돌림

        - 잠그는 순간 열린 인라인 편집은 신호 없이 닫아 늦은 확정이 적용되지 않게 함
        """
        self._busy = busy
        if busy and self._edit is not None:
            self._remove_edit()
        self.switch.setEnabled(not busy)
        self.text.setEnabled(not busy)
        self.btn_delete.setEnabled(not busy)
        if not busy:
            self.switch.blockSignals(True)
            self.switch.setChecked(self._entry.enabled)
            self.switch.blockSignals(False)
        self._sync_disabled_look()

    def begin_edit(self) -> None:
        """문구 자리에 인라인 입력 칸을 열고 전체 선택해 바로 고치게 함"""
        if self._edit is not None or self._busy:
            return
        edit = QLineEdit(self._entry.token, self)
        edit.setObjectName("ExceptionInlineEdit")
        edit.setToolTip("Enter로 확정하고 Esc로 취소합니다. 다른 곳을 누르면 확정됩니다.")
        layout = self.layout()
        if not isinstance(layout, QHBoxLayout):
            edit.deleteLater()
            return
        layout.insertWidget(2, edit, stretch=1)
        self.text.setVisible(False)
        self.badge.setVisible(False)
        self._edit = edit
        edit.returnPressed.connect(self._commit)
        edit.editingFinished.connect(self._commit)
        self._schedule_focus()

    def commit_edit(self) -> None:
        """인라인 입력 칸을 기존 확정 경로로 마침

        - 확정 검증과 반영 판단은 입력 칸의 editingFinished 경로와 같은 `_commit`을 씀
        """
        self._commit()

    def focus_edit(self) -> None:
        """편집 중인 입력 칸에 다시 포커스를 두고 전체 선택"""
        if self._edit is not None:
            self._schedule_focus()

    def _schedule_focus(self) -> None:
        """포커스를 다음 이벤트 처리로 미뤄 입력 칸에 둠

        - 이벤트 처리 중에 setFocus를 부르면 이어지는 마우스 처리에서 스크롤 영역이 포커스를 가져가
          글자를 입력할 수 없으므로, 그 처리가 끝난 뒤에 다시 잡음
        """
        call_later(self, 0, self._focus_edit)

    def _focus_edit(self) -> None:
        """지금 열린 입력 칸에 포커스를 두고 전체 선택

        - 목록을 다시 그려 입력 칸이 지워진 뒤 예약된 호출이 와도 안전하게 넘김
        """
        edit = self._edit
        if edit is None or self._busy or not is_widget_alive(edit):
            return
        edit.setFocus()
        edit.selectAll()

    def cancel_edit(self) -> None:
        """인라인 입력 칸을 닫고 원래 문구를 되돌림"""
        if self._edit is None:
            return
        self._remove_edit()
        if not self._busy:
            self.edit_cancelled.emit(self._index)

    def _remove_edit(self) -> None:
        edit = self._edit
        if edit is None:
            return
        self._edit = None
        layout = self.layout()
        if layout is not None:
            layout.removeWidget(edit)
        edit.deleteLater()
        self.text.setVisible(True)
        self.badge.setVisible(True)

    def _commit(self) -> None:
        edit = self._edit
        if edit is None:
            return
        if self._busy:
            self._remove_edit()
            return
        text = edit.text()
        self._remove_edit()
        self.edit_committed.emit(self._index, text)

    def _request_edit(self) -> None:
        if not self._busy:
            self.edit_requested.emit(self._index)

    def _request_delete(self) -> None:
        if not self._busy:
            self.delete_requested.emit(self._index)

    def _on_toggled(self, checked: bool) -> None:
        if self._busy:
            self.switch.blockSignals(True)
            self.switch.setChecked(self._entry.enabled)
            self.switch.blockSignals(False)
            return
        self._entry = with_enabled(self._entry, checked)
        self._sync_disabled_look()
        self.toggled.emit(self._index, checked)

    def _sync_disabled_look(self) -> None:
        set_state_property(self, "rowDisabled", not self._entry.enabled)

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """삭제 버튼에 마우스가 올라가면 x 아이콘을 위험 색으로 바꿈"""
        if a0 is self.btn_delete and a1 is not None:
            if a1.type() == QEvent.Type.Enter:
                self._paint_delete_icon(self._palette.fg_ratio_over)
            elif a1.type() == QEvent.Type.Leave:
                self._paint_delete_icon(self._palette.text_muted)
        return super().eventFilter(a0, a1)

    def _paint_delete_icon(self, color: str) -> None:
        set_button_icon(self.btn_delete, "x", color=color, size=DELETE_ICON_SIZE_PX, pad_right=0)

    def refresh_icons(self, palette: ThemePalette) -> None:
        """테마 팔레트에 맞춰 삭제 아이콘과 스위치 색을 갱신"""
        self._palette = palette
        self._paint_delete_icon(palette.text_muted)
        self.switch.set_palette_colors(palette)

"""한 항목만 고르는 스크롤 목록을 담은 드롭다운 메뉴 모듈

- 메뉴 항목을 `QWidgetAction` 기본 위젯인 목록으로 만들어 행 수를 제한하고 세로 스크롤 막대를 둠
- 목록 행은 고른 값 왼쪽 막대와 마우스, 키보드 커서 배경을 직접 그림
- 메뉴가 방향키와 Enter를 받아 목록 커서를 옮기고 고른 값을 알림
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import QEvent, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFontMetrics,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QShowEvent,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
    QWidgetAction,
)

from src.gui.constants import CORNER_RADIUS_SMALL_PX
from src.gui.styles.choice_marker import paint_choice_bar
from src.gui.styles.icons import get_active_palette

# - 목록에 한 번에 보이는 최대 행 수. 넘는 항목은 세로 스크롤 막대로 이동
CHOICE_MENU_MAX_VISIBLE_ROWS: int = 8
# - 행 안쪽 위아래, 글자 왼쪽과 오른쪽 여백
CHOICE_MENU_ROW_PADDING_Y_PX: int = 5
CHOICE_MENU_TEXT_LEFT_PX: int = 10
CHOICE_MENU_TEXT_RIGHT_PX: int = 16
# - 스크롤 막대 폭. 공통 QSS의 세로 스크롤 막대 폭과 맞춤
CHOICE_MENU_SCROLLBAR_WIDTH_PX: int = 10


@dataclass(frozen=True)
class ChoiceMenuEntry:
    """목록 한 항목의 표시 글자와 값"""

    label: str
    value: Any


class _ChoiceRowDelegate(QStyledItemDelegate):
    """고른 값 막대와 커서 배경, 보통 글자로 목록 행을 그리는 델리게이트"""

    def __init__(self, host: ChoiceListWidget) -> None:
        super().__init__(host)
        self._host = host

    def sizeHint(self, option: QStyleOptionViewItem, index: Any) -> QSize:
        """행 높이를 글자 높이와 위아래 여백으로 정함"""
        metrics = QFontMetrics(option.font)
        return QSize(0, metrics.height() + 2 * CHOICE_MENU_ROW_PADDING_Y_PX)

    def paint(self, painter: QPainter | None, option: QStyleOptionViewItem, index: Any) -> None:
        """행 배경, 고른 값 막대, 글자를 그림"""
        if painter is None:
            return
        palette = get_active_palette()
        row = index.row()
        rect = option.rect.adjusted(1, 1, -1, -1)
        cursor_here = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver) or (
            self._host.hover_row == row
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if row == self._host.chosen_row or cursor_here or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(palette.bg_hover))
            painter.drawRoundedRect(
                QRectF(rect), CORNER_RADIUS_SMALL_PX, CORNER_RADIUS_SMALL_PX
            )
        if row == self._host.chosen_row:
            paint_choice_bar(painter, rect, palette)
        text_rect = rect.adjusted(
            CHOICE_MENU_TEXT_LEFT_PX, 0, -CHOICE_MENU_TEXT_RIGHT_PX, 0
        )
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        color = palette.text_primary if enabled else palette.text_muted
        painter.setPen(QColor(color))
        painter.setFont(option.font)
        painter.drawText(
            text_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            str(index.data(Qt.ItemDataRole.DisplayRole) or ""),
        )
        painter.restore()


class ChoiceListWidget(QListWidget):
    """고른 값과 커서, 마우스 위치를 스스로 그리는 한 항목 선택 목록"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ChoiceMenuList")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(True)
        viewport = self.viewport()
        assert viewport is not None
        viewport.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setUniformItemSizes(True)
        self.setItemDelegate(_ChoiceRowDelegate(self))
        self._chosen_row: int = -1
        self._hover_row: int = -1

    @property
    def chosen_row(self) -> int:
        """고른 값 행 번호. 없으면 -1"""
        return self._chosen_row

    @property
    def hover_row(self) -> int:
        """마우스가 올라간 행 번호. 없으면 -1"""
        return self._hover_row

    def row_height(self) -> int:
        """행 하나의 높이"""
        return self.fontMetrics().height() + 2 * CHOICE_MENU_ROW_PADDING_Y_PX

    def set_entries(self, entries: Sequence[ChoiceMenuEntry], width_px: int) -> None:
        """목록을 다시 채우고 최대 표시 행 수 높이로 고정"""
        self.blockSignals(True)
        self.clear()
        for entry in entries:
            item = QListWidgetItem(entry.label)
            item.setData(Qt.ItemDataRole.UserRole, entry.value)
            self.addItem(item)
        self.blockSignals(False)
        rows = max(1, min(len(entries), CHOICE_MENU_MAX_VISIBLE_ROWS))
        self.setFixedHeight(rows * self.row_height())
        self.setFixedWidth(width_px)
        self.set_chosen_row(-1)
        self._hover_row = -1

    def set_chosen_row(self, row: int) -> None:
        """고른 값 행을 바꾸고 다시 그림"""
        self._chosen_row = row
        self._refresh_rows()

    def _refresh_rows(self) -> None:
        """목록 행 그림을 다시 그림"""
        viewport = self.viewport()
        assert viewport is not None
        viewport.update()

    def move_cursor(self, row: int) -> None:
        """키보드 커서를 지정 행으로 옮기고 보이게 스크롤"""
        count = self.count()
        if count == 0:
            return
        row = max(0, min(count - 1, row))
        self.setCurrentRow(row)
        item = self.item(row)
        if item is not None:
            self.scrollToItem(item, QAbstractItemView.ScrollHint.EnsureVisible)

    def scroll_rows(self, rows: int) -> None:
        """세로 스크롤을 행 단위로 옮김"""
        bar = self.verticalScrollBar()
        assert bar is not None
        bar.setValue(bar.value() + rows * self.row_height())

    def wheelEvent(self, a0: QWheelEvent | None) -> None:
        """휠 한 칸을 행 두 개만큼 스크롤"""
        if a0 is None:
            return
        delta = a0.angleDelta().y()
        if delta > 0:
            self.scroll_rows(-2)
        elif delta < 0:
            self.scroll_rows(2)
        a0.accept()

    def mouseMoveEvent(self, a0: QMouseEvent | None) -> None:
        """마우스가 올라간 행을 기억해 그 행만 배경을 칠함"""
        if a0 is None:
            return
        row = self.indexAt(a0.position().toPoint()).row()
        if row != self._hover_row:
            self._hover_row = row
            self._refresh_rows()
        super().mouseMoveEvent(a0)

    def leaveEvent(self, a0: QEvent | None) -> None:
        """마우스가 목록을 벗어나면 호버 행을 지움"""
        self._hover_row = -1
        self._refresh_rows()
        super().leaveEvent(a0)


class ChoiceListMenu(QMenu):
    """목록 위젯을 담아 스크롤되는 한 항목 선택 드롭다운 메뉴"""

    value_activated = pyqtSignal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._entries: list[ChoiceMenuEntry] = []
        self._list = ChoiceListWidget(self)
        action = QWidgetAction(self)
        action.setDefaultWidget(self._list)
        self.addAction(action)
        self._list.itemClicked.connect(self._on_item_clicked)
        self.aboutToShow.connect(self._sync_on_open)

    @property
    def list_widget(self) -> ChoiceListWidget:
        """메뉴에 담긴 스크롤 목록"""
        return self._list

    def set_entries(self, entries: Sequence[ChoiceMenuEntry]) -> None:
        """표시할 항목을 다시 채우고 표시 글자에 맞춰 폭을 정함"""
        self._entries = list(entries)
        metrics = self.fontMetrics()
        text_width = max(
            (metrics.horizontalAdvance(entry.label) for entry in self._entries),
            default=0,
        )
        width = (
            text_width
            + CHOICE_MENU_TEXT_LEFT_PX
            + CHOICE_MENU_TEXT_RIGHT_PX
            + CHOICE_MENU_SCROLLBAR_WIDTH_PX
            + 2
        )
        self._list.set_entries(self._entries, width)
        self.adjustSize()

    def current_value(self) -> Any:
        """지금 고른 값. 고른 값이 없으면 None"""
        row = self._list.chosen_row
        if 0 <= row < len(self._entries):
            return self._entries[row].value
        return None

    def set_current_value(self, value: Any) -> None:
        """값에 해당하는 행을 고른 값으로 표시하고 커서도 그 행에 둠"""
        row = next(
            (index for index, entry in enumerate(self._entries) if entry.value == value),
            -1,
        )
        self._list.set_chosen_row(row)
        if row >= 0:
            self._list.move_cursor(row)

    def activate_row(self, row: int) -> None:
        """행을 골라 값을 알리고 메뉴를 닫음"""
        if not 0 <= row < len(self._entries):
            return
        self._list.set_chosen_row(row)
        value = self._entries[row].value
        self.value_activated.emit(value)
        self.close()

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        """클릭한 행을 고름"""
        self.activate_row(self._list.row(item))

    def _sync_on_open(self) -> None:
        """열 때 고른 값 행으로 커서를 두고 그 행이 보이게 스크롤"""
        row = self._list.chosen_row
        if row >= 0:
            self._list.move_cursor(row)

    def showEvent(self, a0: QShowEvent | None) -> None:
        """표시 뒤 고른 값 행을 다시 한 번 보이게 함"""
        super().showEvent(a0)
        self._sync_on_open()

    def keyPressEvent(self, a0: QKeyEvent | None) -> None:
        """방향키, PageUp/PageDown은 목록 커서를 옮기고 Enter는 고른 행을 실행"""
        if a0 is None:
            return
        key = a0.key()
        row = self._list.currentRow()
        if key == Qt.Key.Key_Down:
            self._list.move_cursor(row + 1)
        elif key == Qt.Key.Key_Up:
            self._list.move_cursor(row - 1)
        elif key == Qt.Key.Key_PageDown:
            self._list.move_cursor(row + CHOICE_MENU_MAX_VISIBLE_ROWS)
        elif key == Qt.Key.Key_PageUp:
            self._list.move_cursor(row - CHOICE_MENU_MAX_VISIBLE_ROWS)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if 0 <= row < self._list.count():
                self.activate_row(row)
            else:
                super().keyPressEvent(a0)
                return
        else:
            super().keyPressEvent(a0)
            return
        a0.accept()

    def wheelEvent(self, a0: QWheelEvent | None) -> None:
        """메뉴 여백 위 휠도 목록을 스크롤"""
        if a0 is None:
            return
        delta = a0.angleDelta().y()
        if delta > 0:
            self._list.scroll_rows(-2)
        elif delta < 0:
            self._list.scroll_rows(2)
        a0.accept()


__all__ = [
    "CHOICE_MENU_MAX_VISIBLE_ROWS",
    "CHOICE_MENU_ROW_PADDING_Y_PX",
    "CHOICE_MENU_SCROLLBAR_WIDTH_PX",
    "CHOICE_MENU_TEXT_LEFT_PX",
    "CHOICE_MENU_TEXT_RIGHT_PX",
    "ChoiceListMenu",
    "ChoiceListWidget",
    "ChoiceMenuEntry",
]

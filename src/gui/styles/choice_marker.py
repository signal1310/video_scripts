"""드롭다운에서 고른 값 행 왼쪽에 두는 강조 막대를 그리는 모듈"""

from PyQt6.QtCore import QRect, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPalette
from PyQt6.QtWidgets import QApplication

# - 고른 값 행 왼쪽에 두는 세로 막대의 폭, 높이, 행 배경 안쪽 여백
CHOICE_BAR_WIDTH_PX: int = 2
CHOICE_BAR_HEIGHT_PX: int = 16
CHOICE_BAR_INSET_PX: int = 1
# - 2px 폭 막대의 양 끝을 둥글게 깎는 반지름
CHOICE_BAR_RADIUS_PX: float = 1.0


def choice_bar_rect(row_rect: QRect) -> QRect:
    """행 사각형 안에서 세로 가운데에 놓이는 막대 자리"""
    y = row_rect.top() + (row_rect.height() - CHOICE_BAR_HEIGHT_PX) // 2
    return QRect(
        row_rect.left() + CHOICE_BAR_INSET_PX,
        y,
        CHOICE_BAR_WIDTH_PX,
        CHOICE_BAR_HEIGHT_PX,
    )


def choice_bar_color() -> QColor:
    """고른 값 표시 막대 색

    - 네이티브 콤보 팝업과 같은 팔레트 `Accent` 역할을 써 시스템 강조색을 따름
    """
    return QApplication.palette().color(QPalette.ColorRole.Accent)


def paint_choice_bar(painter: QPainter, row_rect: QRect) -> None:
    """행 사각형 기준으로 양 끝이 둥근 막대를 그림"""
    rect = QRectF(choice_bar_rect(row_rect))
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(choice_bar_color())
    painter.drawRoundedRect(rect, CHOICE_BAR_RADIUS_PX, CHOICE_BAR_RADIUS_PX)
    painter.restore()


__all__ = [
    "CHOICE_BAR_HEIGHT_PX",
    "CHOICE_BAR_INSET_PX",
    "CHOICE_BAR_RADIUS_PX",
    "CHOICE_BAR_WIDTH_PX",
    "choice_bar_color",
    "choice_bar_rect",
    "paint_choice_bar",
]

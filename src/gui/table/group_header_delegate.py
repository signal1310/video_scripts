"""그룹 머리글 행을 그리는 델리게이트와 머리글 판정 역할 값

- 파일명 델리게이트를 상속해 영상 행의 인코딩 진행 띠와 자르기 동작을 그대로 유지
- 델리게이트와 역할 값만 쓰는 쪽이 그룹 프록시 모듈을 가져오지 않아도 되게 분리
- 색과 글꼴은 행마다 만들지 않고 델리게이트 수명 동안 캐시
"""

from __future__ import annotations

from PyQt6.QtCore import QModelIndex, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QPainter
from PyQt6.QtWidgets import QStyle, QStyleOptionViewItem, QWidget

from src.gui.constants import FONT_TABLE_BADGE_PT, FONT_UI_FAMILY
from src.gui.styles.icons import get_icon
from src.gui.table.delegates import NameAccentDelegate
from src.gui.theme import ThemeManager

__all__ = [
    "CHEVRON_SIZE_PX",
    "GROUP_EXPANDED_ROLE",
    "GROUP_HEADER_ROLE",
    "HEADER_BORDER_PX",
    "HEADER_FONT_PT",
    "HEADER_ICON_GAP_PX",
    "HEADER_PADDING_X_PX",
    "GroupHeaderDelegate",
]

HEADER_FONT_PT: int = FONT_TABLE_BADGE_PT
CHEVRON_SIZE_PX: int = 12
HEADER_PADDING_X_PX: int = 10
HEADER_ICON_GAP_PX: int = 6
HEADER_BORDER_PX: int = 1
GROUP_HEADER_ROLE: int = int(Qt.ItemDataRole.UserRole) + 30
GROUP_EXPANDED_ROLE: int = int(Qt.ItemDataRole.UserRole) + 31


class GroupHeaderDelegate(NameAccentDelegate):
    """그룹 머리글 행을 테마 색 접기 표시와 굵은 이름으로 그리는 델리게이트

    - 파일명 델리게이트를 상속해 영상 행의 인코딩 진행 띠와 자르기 동작을 그대로 유지
    - 머리글 행에는 선택 배경과 포커스 테두리를 쓰지 않음
    """

    def __init__(self, view: QWidget) -> None:
        super().__init__(view)
        self._font = QFont(FONT_UI_FAMILY, HEADER_FONT_PT, QFont.Weight.Bold)
        self._color_cache: dict[str, QColor] = {}

    def _color(self, hex_str: str) -> QColor:
        color = self._color_cache.get(hex_str)
        if color is None:
            color = QColor(hex_str)
            self._color_cache[hex_str] = color
        return color

    def _is_header(self, index: QModelIndex) -> bool:
        return bool(index.data(GROUP_HEADER_ROLE))

    def paint(
        self,
        painter: QPainter | None,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        """머리글이면 접기 표시와 이름을, 영상 행이면 파일명 델리게이트에 위임"""
        if painter is None:
            return
        if not self._is_header(index):
            super().paint(painter, option, index)
            return
        palette = ThemeManager().current_palette
        painter.save()
        painter.fillRect(option.rect, self._color(palette.subtitle_bg))
        painter.fillRect(
            option.rect.left(),
            option.rect.bottom(),
            option.rect.width(),
            HEADER_BORDER_PX,
            self._color(palette.border_subtle),
        )
        expanded = bool(index.data(GROUP_EXPANDED_ROLE))
        icon = get_icon(
            "chevron-down" if expanded else "chevron-right",
            palette=palette,
            size=CHEVRON_SIZE_PX,
        )
        rect = option.rect
        icon_x = rect.left() + HEADER_PADDING_X_PX
        icon.paint(
            painter,
            QRectF(
                float(icon_x),
                float(rect.center().y() - CHEVRON_SIZE_PX // 2),
                float(CHEVRON_SIZE_PX),
                float(CHEVRON_SIZE_PX),
            ).toRect(),
        )
        painter.setFont(self._font)
        painter.setPen(self._color(palette.subtitle_text))
        text = index.data(Qt.ItemDataRole.DisplayRole)
        painter.drawText(
            rect.adjusted(
                icon_x - rect.left() + CHEVRON_SIZE_PX + HEADER_ICON_GAP_PX,
                0,
                -HEADER_PADDING_X_PX,
                0,
            ),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            "" if text is None else str(text),
        )
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        """머리글은 글꼴 높이에 위아래 여백을 더한 높이를 요청"""
        if not self._is_header(index):
            return super().sizeHint(option, index)
        return QSize(option.rect.width(), option.fontMetrics.height() + HEADER_PADDING_X_PX)

    def initStyleOption(self, option: QStyleOptionViewItem | None, index: QModelIndex) -> None:
        """머리글 행에서는 선택, 포커스 상태를 지워 배경 강조를 막음"""
        super().initStyleOption(option, index)
        if option is not None and self._is_header(index):
            option.state &= ~QStyle.StateFlag.State_Selected
            option.state &= ~QStyle.StateFlag.State_HasFocus

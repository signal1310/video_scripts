"""폭이 모자랄 때 글자를 말줄임으로 줄여 보여 주는 누름 버튼 모듈"""

import math

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QFontMetricsF, QIcon, QResizeEvent, QShowEvent
from PyQt6.QtWidgets import QPushButton, QSizePolicy, QStyle, QStyleOptionButton, QWidget

# - 아이콘과 글자 사이 기본 여백(스타일이 정하지 않을 때 씀)
_ICON_TEXT_GAP_PX: int = 4
# - 글꼴 실측 폭의 올림과 말줄임 판정 반올림 차이를 흡수하는 여유
_TEXT_WIDTH_MARGIN_PX: int = 1


class ElidingPushButton(QPushButton):
    """폭에 맞춰 글자를 말줄임으로 줄여 보여 주는 누름 버튼

    - 말줄임 전 원본 문구를 보관하고, 폭이 바뀔 때마다 그 폭에 맞춰 다시 줄임
    - 말줄임이 일어나면 원본 문구를 툴팁 앞에 붙여 전체 내용을 읽을 수 있게 함
    - 권장 폭은 원본 문구 기준으로 두어, 줄인 문구 때문에 버튼이 다시 좁아지는 일을 막음
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._full_text: str = text
        self._base_tooltip: str = ""
        self.setSizePolicy(QSizePolicy.Policy.Preferred, self.sizePolicy().verticalPolicy())
        self._apply_text()

    @property
    def full_text(self) -> str:
        """말줄임 전 원본 문구"""
        return self._full_text

    def set_full_text(self, text: str) -> None:
        """말줄임 전 원본 문구를 지정하고 지금 폭에 맞춰 다시 그림"""
        changed = text != self._full_text
        self._full_text = text
        self._apply_text()
        if changed:
            self.updateGeometry()

    def set_tooltip_text(self, tooltip: str) -> None:
        """말줄임 전 툴팁 내용을 지정. 말줄임 중이면 원본 문구를 앞에 붙여 보여 줌"""
        self._base_tooltip = tooltip
        self._apply_tooltip()

    def sizeHint(self) -> QSize:
        """권장 폭은 줄이지 않은 원본 문구 기준. 줄인 문구 폭을 권장 폭으로 쓰면 폭이 계속 줄어듦"""
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = self._full_text
        metrics = QFontMetricsF(self.font())
        text_width = math.ceil(metrics.horizontalAdvance(self._full_text)) + _TEXT_WIDTH_MARGIN_PX
        if not self.icon().isNull():
            # - 스타일이 아이콘 폭을 글자 폭에 더하지 않으므로 직접 넣어 전체 문구가 들어갈 폭을 구함
            text_width += self.iconSize().width() + _ICON_TEXT_GAP_PX
        text_size = QSize(text_width, self.fontMetrics().height())
        style = self.style()
        if style is None:
            return text_size
        return style.sizeFromContents(
            QStyle.ContentsType.CT_PushButton, option, text_size, self
        )

    def minimumSizeHint(self) -> QSize:
        """최소 폭은 비워 두어 좁은 자리에서도 잘리지 않고 말줄임으로 줄어들게 함"""
        return QSize(0, super().minimumSizeHint().height())

    def setIcon(self, icon: QIcon) -> None:
        """아이콘을 바꾸면 아이콘이 차지하는 폭도 달라지므로 글자를 다시 줄임"""
        super().setIcon(icon)
        self._apply_text()

    def resizeEvent(self, a0: QResizeEvent | None) -> None:
        """폭이 바뀌면 지금 폭에 맞춰 글자를 다시 줄임"""
        super().resizeEvent(a0)
        self._apply_text()

    def showEvent(self, a0: QShowEvent | None) -> None:
        """창에 처음 나타날 때 실제 배치 폭으로 다시 줄임

        - 레이아웃 없이 띄운 버튼은 처음 폭이 기본값이라 나타나는 순간 다시 계산해야 함
        """
        super().showEvent(a0)
        self._apply_text()

    def refresh_text(self) -> None:
        """스타일이나 아이콘이 바뀌어 글자 영역이 달라졌을 때 지금 폭에 맞춰 다시 줄임"""
        self._apply_text()

    def _text_area_width(self) -> int:
        """아이콘과 안쪽 여백을 뺀 글자 영역 폭"""
        option = QStyleOptionButton()
        self.initStyleOption(option)
        style = self.style()
        contents = (
            style.subElementRect(QStyle.SubElement.SE_PushButtonContents, option, self)
            if style is not None
            else self.contentsRect()
        )
        width = contents.width()
        if not self.icon().isNull():
            width -= self.iconSize().width() + _ICON_TEXT_GAP_PX
        return max(width, 0)

    def _apply_text(self) -> None:
        """지금 폭에 맞춰 문구를 말줄임으로 줄이고, 줄었으면 툴팁을 다시 맞춤"""
        elided = self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, self._text_area_width()
        )
        super().setText(elided)
        self._apply_tooltip()

    def _apply_tooltip(self) -> None:
        """말줄임 중이면 원본 문구를 툴팁 앞에 붙임"""
        if self.text() != self._full_text and self._full_text:
            super().setToolTip(f"{self._full_text}\n\n{self._base_tooltip}")
            return
        super().setToolTip(self._base_tooltip)

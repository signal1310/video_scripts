"""드롭다운 버튼 하나에 흐린 라벨과 세로 구분선, 현재 값을 담는 위젯 모듈"""

from PyQt6.QtCore import QEvent, QSize, Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from src.gui.styles.palettes import ThemePalette

# - 아이콘과 글자 사이, 라벨과 구분선 사이, 구분선과 값 사이의 간격
GAP_PX: int = 6
# - 자식 줄의 바깥 여백. 화면 QSS가 버튼 테두리 안쪽 여백을 따로 정하므로 둘이 겹쳐 적용됨
PADDING_X_PX: int = 8
PADDING_Y_PX: int = 4
DIVIDER_WIDTH_PX: int = 1
NAME_OBJECT: str = "LabelValueName"
VALUE_OBJECT: str = "LabelValueValue"
DIVIDER_OBJECT: str = "LabelValueDivider"


class LabelValueButton(QToolButton):
    """누르면 메뉴가 열리는 버튼에 흐린 라벨, 세로 구분선, 현재 값을 한 줄로 담음

    - 버튼 하나는 글자색을 하나만 가질 수 있어 라벨과 값을 자식 라벨로 나눠 칠함
    - 자식 위젯은 마우스 사건을 통과시켜 버튼 클릭, 호버, 눌림 표시를 그대로 유지
    - 아이콘도 자식 라벨로 그리므로 버튼은 글자 없는 모양을 쓰고, `setIcon`은 받은
      아이콘을 그 자식 라벨에 그려 테마 코드가 같은 호출을 쓰게 함
    - 라벨과 값의 색은 화면 QSS가 물려 주는 글자색을 덮어써야 하므로 자식 위젯마다
      팔레트 토큰으로 직접 지정함
    """

    def __init__(
        self,
        label: str,
        *,
        icon_size: int,
        min_height: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._palette: ThemePalette | None = None
        self._icon_size = icon_size
        self._min_height = min_height
        self._icon = QIcon()

        row = QHBoxLayout(self)
        row.setContentsMargins(PADDING_X_PX, PADDING_Y_PX, PADDING_X_PX, PADDING_Y_PX)
        row.setSpacing(GAP_PX)
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(icon_size, icon_size)
        self.name_label = QLabel(label, self)
        self.name_label.setObjectName(NAME_OBJECT)
        self.divider = QFrame(self)
        self.divider.setObjectName(DIVIDER_OBJECT)
        self.divider.setFixedWidth(DIVIDER_WIDTH_PX)
        self.value_label = QLabel("", self)
        self.value_label.setObjectName(VALUE_OBJECT)
        for child in (self.icon_label, self.name_label, self.divider, self.value_label):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(self.icon_label)
        row.addWidget(self.name_label)
        row.addWidget(self.divider)
        row.addWidget(self.value_label, stretch=1)

    def set_value_text(self, text: str) -> None:
        """현재 값만 바꿈, 라벨과 구분선은 그대로 둠"""
        self.value_label.setText(text)
        self.updateGeometry()

    def apply_palette(self, palette: ThemePalette) -> None:
        """라벨은 흐린 색, 값은 본문 색, 구분선은 경계선 색으로 칠함"""
        self._palette = palette
        self._apply_colors()

    def sizeHint(self) -> QSize:
        """자식 위젯을 담은 줄의 권장 크기를 버튼 크기로 씀

        - 높이는 줄 높이와 최소 높이 중 큰 값을 써서 같은 줄의 아이콘 버튼과 높이를 맞춤
        """
        layout = self.layout()
        if layout is None:
            return super().sizeHint()
        hint = layout.sizeHint()
        return QSize(hint.width(), max(hint.height(), self._min_height))

    def minimumSizeHint(self) -> QSize:
        """줄어들지 않고 권장 크기를 최소 크기로 요구

        - 라벨과 값이 가운데에서 잘리지 않게 하고, 좁은 창의 부족분은 같은 줄의 늘어나는 메타 영역이 맡음
        """
        return self.sizeHint()

    def setIcon(self, icon: QIcon) -> None:
        """받은 아이콘을 버튼과 자식 라벨에 함께 넘겨 그리기와 조회를 맞춤"""
        super().setIcon(icon)
        self._icon = icon
        self._paint_icon()

    def _paint_icon(self) -> None:
        """활성 상태에 맞는 모드로 아이콘을 자식 라벨에 다시 그림

        - 아이콘을 자식 라벨로 그리면 버튼의 비활성 회색 처리가 적용되지 않으므로 모드를 직접 고름
        """
        mode = QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled
        self.icon_label.setPixmap(self._icon.pixmap(self._icon_size, self._icon_size, mode))

    def changeEvent(self, e: QEvent | None) -> None:
        """활성 상태가 바뀌면 값의 글자색과 아이콘을 다시 맞춤"""
        super().changeEvent(e)
        if e is not None and e.type() == QEvent.Type.EnabledChange:
            self._apply_colors()
            self._paint_icon()

    def _apply_colors(self) -> None:
        """지금 팔레트와 활성 상태로 자식 위젯의 색을 다시 칠함

        - 비활성 상태의 값도 흐린 색으로 낮춰 눌러도 바뀌지 않음을 색으로도 알림
        """
        if self._palette is None:
            return
        palette = self._palette
        value_color = palette.media_fg if self.isEnabled() else palette.media_muted
        self.name_label.setStyleSheet(f"color: {palette.media_muted};")
        self.value_label.setStyleSheet(f"color: {value_color};")
        self.divider.setStyleSheet(
            f"background: {palette.media_track}; border: none; min-width: {DIVIDER_WIDTH_PX}px;"
        )

"""클릭, 키보드 토글을 지원하는 접이식 아코디언 섹션 위젯 모듈"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from src.gui.styles.icons import get_active_palette, get_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.theme import ThemeAwareMixin

# - 요약 문장을 제목과 같은 왼쪽 선에 맞추는 들여쓰기(화살표 16px + 간격 6px)
SUMMARY_INDENT: int = 22


class TwistieHeader(QFrame):
    """마우스 클릭 및 키보드(Space, Enter) 포커스 선택을 지원하는 헤더 프레임

    - 접근성 이름으로 이 헤더가 섹션을 접고 펴는 역할임을 알림
    - 키를 누르고 있을 때 반복되는 자동 반복 입력은 한 번만 처리
    """

    clicked = pyqtSignal()

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TwistieHeader")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"{title} 펼치기")

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        """좌클릭 시 섹션 토글 시그널 방출"""
        if event is None:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        """Space/Enter 키 입력 시 섹션 토글 시그널 방출, 토글 키의 자동 반복 입력은 무시

        - 화살표, PageDown 같은 이동 키의 자동 반복은 그대로 넘겨 스크롤과 포커스 이동을 살림
        """
        if event is None:
            return
        toggle_keys = (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if event.isAutoRepeat() and event.key() in toggle_keys:
            event.accept()
            return
        if event.key() in toggle_keys:
            self.clicked.emit()
        super().keyPressEvent(event)


class CollapsibleSection(QWidget, ThemeAwareMixin):
    """클릭하여 본문 영역을 접거나 펼칠 수 있는 섹션 위젯"""

    toggled = pyqtSignal(bool)

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        is_expanded: bool = False,
        parent: QWidget | None = None,
        *,
        summary: str = "",
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._subtitle = subtitle
        self._summary = summary
        self._is_expanded = is_expanded
        self.lbl_summary: QLabel | None = None

        self._init_ui()
        self.init_theme_listener()

    def _init_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(4)

        # 1. 헤더 (화살표 아이콘 + 제목 + 설명 문구, 제목 아래 요약 문장)
        self.header = TwistieHeader(self._title, self)
        header_layout = QVBoxLayout(self.header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(0)
        self._header_layout = header_layout

        h_layout = QHBoxLayout()
        h_layout.setContentsMargins(4, 4, 6, 4)
        h_layout.setSpacing(6)

        self.lbl_chevron = QLabel(self.header)
        self.lbl_chevron.setFixedSize(16, 16)
        self.lbl_chevron.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        h_layout.addWidget(self.lbl_chevron)

        self.lbl_title = QLabel(self._title, self.header)
        self.lbl_title.setObjectName("TwistieTitle")
        self.lbl_title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        h_layout.addWidget(self.lbl_title)

        if self._subtitle:
            self.lbl_sub = QLabel(self._subtitle, self.header)
            self.lbl_sub.setObjectName("TwistieSubtitle")
            self.lbl_sub.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            h_layout.addWidget(self.lbl_sub)

        h_layout.addStretch(1)
        header_layout.addLayout(h_layout)

        # - 요약 문장은 본문이 아니라 헤더에 두어 접힌 상태에서도 구역 내용을 읽을 수 있게 함
        if self._summary:
            self.lbl_summary = self._build_summary_label(self._summary)
            header_layout.addWidget(self.lbl_summary)

        self.header.clicked.connect(self.toggle)
        root_layout.addWidget(self.header)

        # 2. 본문 컨테이너
        self.content_widget = QWidget(self)
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(0, 4, 0, 2)
        self.content_layout.setSpacing(9)
        root_layout.addWidget(self.content_widget)

        self.set_expanded(self._is_expanded)
        self._update_icons(get_active_palette())

    def _build_summary_label(self, text: str) -> QLabel:
        """헤더 요약 문장 라벨 생성(줄바꿈 허용, 말줄임 없음, 툴팁에 전문)

        - 요약은 제목 아래에서 제목과 같은 왼쪽 선에 서도록 들여씀
        """
        label = QLabel(text, self.header)
        label.setObjectName("TwistieSummary")
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        # - 좁은 폭에서도 잘리지 않게 줄바꿈을 허용하고, 마우스 이벤트는 헤더 클릭으로 넘김
        label.setWordWrap(True)
        label.setContentsMargins(SUMMARY_INDENT, 0, 6, 4)
        label.setToolTip(text)
        return label

    def set_header_tooltip(self, text: str) -> None:
        """헤더에 마우스를 올렸을 때 보여 줄 설명 문구를 지정

        - 헤더 안의 라벨은 마우스 이벤트를 헤더로 넘기므로 툴팁은 헤더에 둠
        """
        self.header.setToolTip(text)

    def set_summary(self, text: str) -> None:
        """헤더 요약 문장을 바꾸고, 라벨이 없으면 만들어 붙임(빈 문구면 숨김)"""
        self._summary = text
        if self.lbl_summary is None:
            if not text:
                return
            self.lbl_summary = self._build_summary_label(text)
            self._header_layout.addWidget(self.lbl_summary)
            return
        self.lbl_summary.setText(text)
        self.lbl_summary.setToolTip(text)
        self.lbl_summary.setVisible(bool(text))

    def toggle(self) -> None:
        """현재 접힘/펼침 상태를 반전 전환"""
        self.set_expanded(not self._is_expanded)

    def set_expanded(self, expanded: bool) -> None:
        """섹션 본문 펼침/접힘 상태 지정 및 화살표 아이콘과 접근성 이름 갱신"""
        self._is_expanded = expanded
        self.content_widget.setVisible(expanded)
        self.header.setAccessibleName(f"{self._title} {'접기' if expanded else '펼치기'}")
        self._update_icons(get_active_palette())
        self.toggled.emit(expanded)

    def is_expanded(self) -> bool:
        """현재 섹션 펼침 상태 여부 반환"""
        return self._is_expanded

    def add_widget(self, widget: QWidget) -> None:
        """접이식 본문 레이아웃에 하위 위젯 추가"""
        self.content_layout.addWidget(widget)

    def _update_icons(self, palette: ThemePalette) -> None:
        icon_name = "chevron-down" if self._is_expanded else "chevron-right"
        color = palette.text_primary if self._is_expanded else palette.text_secondary
        self.lbl_chevron.setPixmap(
            get_icon(icon_name, color=color, size=15).pixmap(16, 16)
        )

    def apply_theme(self, palette: ThemePalette) -> None:
        """활성 테마 팔레트 기반 헤더 화살표 아이콘 갱신"""
        self._update_icons(palette)

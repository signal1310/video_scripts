"""메인 표 바로 위에 놓는 이번 배치 보기 안내 막대

- 표시 중인 배치 영상 수와 지금 상태별 개수를 한 줄로 보여 주고, 닫기 단추로 이전 보기를 복원
- 상단 접이식 영역과 필터 바 바깥에 두어 상단 영역을 접어도 항상 보임
"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QWidget

from src.gui.constants import CORNER_RADIUS_SMALL_PX
from src.gui.styles.icons import create_icon_button, set_button_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.theme import ThemeAwareMixin

BANNER_OBJECT_NAME: str = "BatchViewBanner"
BANNER_TITLE_OBJECT_NAME: str = "BatchViewBannerTitle"
BANNER_SUMMARY_OBJECT_NAME: str = "BatchViewBannerSummary"
BANNER_TITLE_TEMPLATE: str = "이번 배치 영상 {count}개만 표시 중"
BANNER_SUMMARY_TOOLTIP: str = "이번 배치 영상의 상태별 개수입니다."
RESTORE_NAME: str = "이전 보기 복원"
RESTORE_TIP: str = "이번 배치 보기를 닫고 이전 열, 정렬, 필터, 선택과 스크롤 위치를 되돌립니다."
BANNER_ICON_BUTTON_PX: int = 24
BANNER_ICON_SIZE_PX: int = 14
BANNER_MARGIN_X_PX: int = 10
BANNER_MARGIN_Y_PX: int = 6
BANNER_SPACING_PX: int = 10
BANNER_RADIUS_PX: int = CORNER_RADIUS_SMALL_PX


class BatchViewBanner(QFrame, ThemeAwareMixin):
    """이번 배치 임시 보기의 제목, 상태 요약, 복원 단추를 한 줄에 담는 막대"""

    restore_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(BANNER_OBJECT_NAME)
        # - 한 줄 높이만 쓰고 남는 세로 공간은 표가 받도록 최대 높이를 내용에 맞춤
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        row = QHBoxLayout(self)
        row.setContentsMargins(BANNER_MARGIN_X_PX, BANNER_MARGIN_Y_PX, BANNER_MARGIN_X_PX, BANNER_MARGIN_Y_PX)
        row.setSpacing(BANNER_SPACING_PX)
        self._title = QLabel(self)
        self._title.setObjectName(BANNER_TITLE_OBJECT_NAME)
        self._summary = QLabel(self)
        self._summary.setObjectName(BANNER_SUMMARY_OBJECT_NAME)
        self._summary.setToolTip(BANNER_SUMMARY_TOOLTIP)
        self.restore_button = create_icon_button(
            self,
            RESTORE_TIP,
            self.restore_requested.emit,
            accessible_name=RESTORE_NAME,
            fixed_size=BANNER_ICON_BUTTON_PX,
            object_name="BatchViewRestoreButton",
        )
        self.restore_button.setCursor(Qt.CursorShape.PointingHandCursor)
        row.addWidget(self._title)
        row.addWidget(self._summary)
        row.addStretch(1)
        row.addWidget(self.restore_button)
        # - 보기 전환 때만 보이므로 처음에는 숨긴 채로 만들어 배치 전 빈 줄을 남기지 않음
        self.hide()
        self.init_theme_listener()

    def set_summary(self, total: int, summary: str) -> None:
        """배치 전체 개수와 상태별 개수 문구를 갱신. 요약이 비면 두 번째 칸을 감춤"""
        self._title.setText(BANNER_TITLE_TEMPLATE.format(count=total))
        self._summary.setText(summary)
        self._summary.setVisible(bool(summary))

    def apply_theme(self, palette: ThemePalette) -> None:
        """테마 토큰으로 막대 배경, 테두리, 글자색과 닫기 아이콘 색을 맞춤"""
        self.setStyleSheet(
            f"""
QFrame#{BANNER_OBJECT_NAME} {{
    background: {palette.bg_elevated};
    border: 1px solid {palette.accent_blue};
    border-radius: {BANNER_RADIUS_PX}px;
}}
QLabel#{BANNER_TITLE_OBJECT_NAME} {{
    color: {palette.text_primary};
    font-weight: 600;
}}
QLabel#{BANNER_SUMMARY_OBJECT_NAME} {{
    color: {palette.fg_accent};
}}
QPushButton#BatchViewRestoreButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 0px;
}}
QPushButton#BatchViewRestoreButton:hover {{
    background: {palette.bg_hover};
    border: 1px solid {palette.border_subtle};
}}
"""
        )
        set_button_icon(
            self.restore_button,
            "x",
            palette=palette,
            size=BANNER_ICON_SIZE_PX,
            pad_right=0,
        )


__all__ = ["RESTORE_NAME", "RESTORE_TIP", "BatchViewBanner"]

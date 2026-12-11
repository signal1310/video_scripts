"""완료 요약 탭의 주의 상자: 항목마다 상태 배지, 영상 이름, 한 줄 사유, 결과 탭으로 가는 버튼

- 값은 core의 encode_summary.attention_box가 만들고, 이 모듈은 줄 배치와 색만 맡음
- 줄 위젯은 상한(ATTENTION_ROW_LIMIT)만큼 미리 만들어 두고 채워 쓰므로 갱신마다 위젯을 새로 만들지 않음
- 버튼은 아이콘만 두고 기능 이름은 접근성 이름과 툴팁으로 제공
- 색은 팔레트 토큰만 씀. 화면 스레드에서만 쓴다
"""

from collections.abc import Callable

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from src.core.encode.encode_batch_book import STATUS_DISCARDED, STATUS_FAILED, STATUS_REPLACE_PENDING
from src.core.encode.encode_summary import ATTENTION_ROW_LIMIT, AttentionBox, AttentionItem
from src.gui.constants import CORNER_RADIUS_MEDIUM_PX
from src.gui.styles.icons import create_icon_button, get_icon, set_button_icon
from src.gui.styles.palettes import ThemePalette

BOX_OBJECT: str = "EncodeAttentionBox"
TITLE_OBJECT: str = "EncodeAttentionTitle"
BADGE_OBJECT: str = "EncodeAttentionBadge"
NAME_OBJECT: str = "EncodeAttentionName"
REASON_OBJECT: str = "EncodeAttentionReason"
MORE_OBJECT: str = "EncodeAttentionMore"
ROW_BUTTON_NAME: str = "결과 탭에서 보기"
ROW_BUTTON_TIP: str = "결과 탭으로 이동해 이 영상을 확인합니다."
MORE_BUTTON_TIP: str = "결과 탭으로 이동해 남은 항목을 확인합니다."
ROW_ICON: str = "file-text"
WARNING_ICON: str = "alert-triangle"
ICON_SIZE_PX: int = 16
ROW_BUTTON_PX: int = 24
BOX_MARGIN_H_PX: int = 10
BOX_MARGIN_V_PX: int = 6
BOX_SPACING_PX: int = 4
ROW_SPACING_PX: int = 8
TEXT_SPACING_PX: int = 0
# - 상태별 배지 글자색 팔레트 필드. 팔레트가 정한 값만 씀
STATUS_COLOR_FIELDS: dict[str, str] = {
    STATUS_DISCARDED: "fg_ratio_over",
    STATUS_FAILED: "fg_danger",
    STATUS_REPLACE_PENDING: "fg_maxrate_warn",
}


def status_color(palette: ThemePalette, status: str) -> str:
    """상태 배지 글자색 토큰 값. 모르는 상태는 보조 글자색"""
    field = STATUS_COLOR_FIELDS.get(status, "")
    return getattr(palette, field) if field else palette.text_secondary


class AttentionRow(QFrame):
    """주의 항목 한 줄: 상태 배지, 이름과 한 줄 사유, 결과 탭으로 가는 아이콘 버튼"""

    def __init__(self, parent: QWidget, on_open: Callable[[str], None]) -> None:
        super().__init__(parent)
        self._status: str = ""
        self._on_open: Callable[[str], None] = on_open
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(ROW_SPACING_PX)
        self.badge = QLabel(self)
        self.badge.setObjectName(BADGE_OBJECT)
        self.name = QLabel(self)
        self.name.setObjectName(NAME_OBJECT)
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.reason = QLabel(self)
        self.reason.setObjectName(REASON_OBJECT)
        self.reason.setTextFormat(Qt.TextFormat.PlainText)
        self.reason.setWordWrap(True)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(TEXT_SPACING_PX)
        text.addWidget(self.name)
        text.addWidget(self.reason)
        self.button = create_icon_button(
            self,
            ROW_BUTTON_TIP,
            self._open,
            accessible_name=ROW_BUTTON_NAME,
            fixed_size=ROW_BUTTON_PX,
        )
        set_button_icon(self.button, ROW_ICON, pad_right=0)
        row.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(text, 1)
        row.addWidget(self.button, 0, Qt.AlignmentFlag.AlignTop)
        self.setVisible(False)

    def set_item(self, item: AttentionItem) -> None:
        """줄 값을 채우고 이름과 사유를 함께 담은 툴팁을 둠"""
        self._status = item.status
        self.badge.setText(item.status)
        self.name.setText(item.name)
        self.reason.setText(item.reason)
        tip = f"{item.status}: {item.name}"
        if item.reason:
            tip = f"{tip}\n{item.reason}"
        for widget in (self, self.badge, self.name, self.reason):
            widget.setToolTip(tip)
        self.setVisible(True)

    def status(self) -> str:
        """지금 채워진 항목의 상태 표기. 빈 줄이면 빈 문자열"""
        return self._status

    def _open(self) -> None:
        """줄 버튼: 그 상태로 결과 탭을 열도록 호출자에게 알림"""
        if self._status:
            self._on_open(self._status)


class AttentionItemsBox(QFrame):
    """주의가 필요한 항목을 줄마다 보여 주는 상자. 남는 항목은 외 N개 줄로 결과 탭에 맡김"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(BOX_OBJECT)
        self._palette: ThemePalette | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(BOX_MARGIN_H_PX, BOX_MARGIN_V_PX, BOX_MARGIN_H_PX, BOX_MARGIN_V_PX)
        column.setSpacing(BOX_SPACING_PX)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(BOX_SPACING_PX)
        self.icon = QLabel(self)
        self.icon.setFixedSize(ICON_SIZE_PX, ICON_SIZE_PX)
        self.title = QLabel(self)
        self.title.setObjectName(TITLE_OBJECT)
        self.title.setWordWrap(True)
        head.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(self.title, 1)
        column.addLayout(head)
        self.rows: list[AttentionRow] = [AttentionRow(self, self._open_status) for _index in range(ATTENTION_ROW_LIMIT)]
        for row in self.rows:
            column.addWidget(row)
        self.more_row = QWidget(self)
        self.more_row.setObjectName(MORE_OBJECT)
        more = QHBoxLayout(self.more_row)
        more.setContentsMargins(0, 0, 0, 0)
        more.setSpacing(ROW_SPACING_PX)
        self.more_label = QLabel(self.more_row)
        self.more_button = create_icon_button(
            self.more_row,
            MORE_BUTTON_TIP,
            self.results_requested.emit,
            accessible_name=ROW_BUTTON_NAME,
            fixed_size=ROW_BUTTON_PX,
        )
        set_button_icon(self.more_button, ROW_ICON, pad_right=0)
        more.addWidget(self.more_label, 1)
        more.addWidget(self.more_button, 0)
        self.more_row.setVisible(False)
        column.addWidget(self.more_row)
        self.setVisible(False)

    status_requested = pyqtSignal(str)
    results_requested = pyqtSignal()

    def set_box(self, box: AttentionBox) -> None:
        """상자 값을 채우고, 항목이 없으면 상자 전체를 숨김

        - 팔레트를 이미 받았으면 줄 상태가 바뀐 만큼 배지 색을 다시 칠함
        """
        self.title.setText(box.title)
        for index, row in enumerate(self.rows):
            if index < len(box.items):
                row.set_item(box.items[index])
            else:
                row.setVisible(False)
        self.more_label.setText(box.more_text)
        self.more_row.setVisible(bool(box.more_text))
        self.setVisible(box.total > 0)
        if self._palette is not None:
            self._paint_rows(self._palette)

    def item_count(self) -> int:
        """지금 값이 채워진 줄 수"""
        return sum(1 for row in self.rows if not row.isHidden())

    def apply_palette(self, palette: ThemePalette) -> None:
        """팔레트 토큰으로 경고 아이콘, 상태 배지, 줄 글자, 버튼 아이콘을 칠함"""
        self._palette = palette
        icon = get_icon(WARNING_ICON, color=palette.fg_maxrate_warn, size=ICON_SIZE_PX)
        self.icon.setPixmap(icon.pixmap(ICON_SIZE_PX, ICON_SIZE_PX))
        self.setStyleSheet(_box_style(palette))
        self.title.setStyleSheet(f"color: {palette.fg_maxrate_warn}; font-weight: 600;")
        self._paint_rows(palette)
        self.more_label.setStyleSheet(f"color: {palette.text_secondary};")
        set_button_icon(self.more_button, ROW_ICON, palette=palette, size=ICON_SIZE_PX, pad_right=0)

    def _paint_rows(self, palette: ThemePalette) -> None:
        """줄마다 상태 배지와 글자색, 줄 버튼 아이콘을 팔레트 토큰으로 칠함"""
        for row in self.rows:
            row.setStyleSheet(_row_style(palette, row.status()))
            set_button_icon(row.button, ROW_ICON, palette=palette, size=ICON_SIZE_PX, pad_right=0)

    def _open_status(self, status: str) -> None:
        """줄 버튼이 고른 상태를 그대로 내보내 결과 탭 필터로 잇게 함"""
        self.status_requested.emit(status)


def _box_style(palette: ThemePalette) -> str:
    """상자 테두리와 바탕. 경고색 테두리로 주의 영역임을 알림"""
    return (
        f"QFrame#{BOX_OBJECT} {{ background-color: {palette.bg_card};"
        f" border: 1px solid {palette.fg_maxrate_warn}; border-radius: {CORNER_RADIUS_MEDIUM_PX}px; }}"
    )


def _row_style(palette: ThemePalette, status: str) -> str:
    """줄 안 배지, 이름, 사유의 글자색. 배지는 상태별 토큰을 씀"""
    return (
        f"QLabel#{BADGE_OBJECT} {{ color: {status_color(palette, status)}; font-weight: 600; }}"
        f"QLabel#{NAME_OBJECT} {{ color: {palette.text_primary}; font-weight: 600; }}"
        f"QLabel#{REASON_OBJECT} {{ color: {palette.text_secondary}; }}"
    )

"""요약 탭 카드가 함께 쓰는 순 절약 타일과 완료 성적 카드, 공용 치수

- 시작 전 브리핑 카드는 `encode_summary_brief`가 맡고, 두 카드가 같은 강조 타일 모양과 팔레트 칠을 공유
- 개체 이름은 스타일시트 선택자(`EncodeBrief*`)를 그대로 씀
"""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from src.core.encode.encode_progress_view import speed_text
from src.core.encode.encode_summary import delta_text, final_speed_text
from src.gui.constants import CORNER_RADIUS_LARGE_PX
from src.gui.styles.palettes import ThemePalette

CARD_RADIUS_PX: int = CORNER_RADIUS_LARGE_PX
CARD_MARGIN_H_PX: int = 10
CARD_MARGIN_V_PX: int = 8
CARD_SPACING_PX: int = 6
TILE_MARGIN_H_PX: int = 14
TILE_MARGIN_V_PX: int = 6
CONTENT_SPACING_PX: int = 12
NET_VALUE_PX: int = 20
BUTTON_PX: int = 28
FINAL_NET_SAVED_CAPTION: str = "최종 순 절약"


class NetSavedTile(QFrame):
    """순 절약 강조 타일. 작은 이름과 큰 굵은 값을 가운데에 두고 값 색만 스스로 칠함"""

    def __init__(self, parent: QWidget, *, caption: str, tip: str) -> None:
        super().__init__(parent)
        self.setObjectName("EncodeBriefTile")
        self.setToolTip(tip)
        column = QVBoxLayout(self)
        column.setContentsMargins(TILE_MARGIN_H_PX, TILE_MARGIN_V_PX, TILE_MARGIN_H_PX, TILE_MARGIN_V_PX)
        column.setSpacing(0)
        self.caption_label = QLabel(caption, self)
        self.caption_label.setObjectName("EncodeBriefCaption")
        self.caption_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.value_label = QLabel(self)
        self.value_label.setObjectName("EncodeBriefValue")
        self.value_label.setWordWrap(True)
        font = QFont(self.value_label.font())
        font.setPixelSize(NET_VALUE_PX)
        font.setBold(True)
        self.value_label.setFont(font)
        for label in (self.caption_label, self.value_label):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setToolTip(tip)
        column.addWidget(self.caption_label, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.value_label, 0, Qt.AlignmentFlag.AlignHCenter)
        self._palette: ThemePalette | None = None
        self._grew: bool = False

    def set_grew(self, grew: bool) -> None:
        """값이 늘어남이면 주의색, 줄어듦이면 절약색으로 기억해 다시 칠함"""
        self._grew = grew
        self._paint()

    def apply_theme(self, palette: ThemePalette) -> None:
        """팔레트 토큰을 받아 지금 값 성격에 맞는 색으로 칠함"""
        self._palette = palette
        self._paint()

    def _paint(self) -> None:
        """팔레트가 있을 때만 값 글자 색을 칠함"""
        palette = self._palette
        if palette is None:
            return
        color = palette.fg_maxrate_warn if self._grew else palette.fg_saved_pos
        self.value_label.setStyleSheet(f"color: {color};")


def secondary_line(parent: QWidget, tip: str) -> QLabel:
    """타일 옆 보조 줄. 좁은 폭에서 줄바꿈해 가로 스크롤을 만들지 않음"""
    label = QLabel(parent)
    label.setObjectName("EncodeBriefLine")
    label.setWordWrap(True)
    label.setToolTip(tip)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


RESULT_NET_TIP: str = "인코딩을 마친 영상에서 실제로 줄어든 용량입니다. 음수는 오히려 늘어남을 뜻합니다."
RESULT_SIZE_TIP: str = "인코딩을 마친 영상의 원본 용량 합계와 결과 용량 합계입니다."
RESULT_COMPARE_TIP: str = (
    "판정 단계에서 예상한 절약과 마친 뒤 실제로 줄어든 양을 견줍니다. "
    "실제가 예상보다 크면 처음 판정보다 더 많이 줄었다는 뜻입니다."
)
RESULT_SPEED_TIP: str = "배치 전체를 시작한 뒤 흐른 시간과, 처리한 영상 길이를 그 시간으로 나눈 평균 배속입니다."


class EncodeResultCard(QFrame):
    """완료 성적 카드: 최종 순 절약 타일 하나와, 용량 변화 줄과 속도 줄을 나란히 둠

    - 시작 때 카드의 큰 타일을 그대로 써서 완료 뒤 화면 맨 위에 결과를 세움
    - 완료 갱신이 다시 와도 값과 툴팁만 다시 쓰고 표시 여부는 조율자가 정함
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("EncodeBriefCard")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        row = QHBoxLayout(self)
        row.setContentsMargins(CARD_MARGIN_H_PX, CARD_MARGIN_V_PX, CARD_MARGIN_H_PX, CARD_MARGIN_V_PX)
        row.setSpacing(CONTENT_SPACING_PX)
        self.tile = NetSavedTile(self, caption=FINAL_NET_SAVED_CAPTION, tip=RESULT_NET_TIP)
        self.net_caption = self.tile.caption_label
        self.net_value = self.tile.value_label
        lines = QVBoxLayout()
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(2)
        self.size_line: QLabel = secondary_line(self, RESULT_COMPARE_TIP)
        self.speed_line: QLabel = secondary_line(self, RESULT_SPEED_TIP)
        self.size_line.setToolTip(f"{RESULT_SIZE_TIP}\n{RESULT_COMPARE_TIP}")
        lines.addStretch(1)
        lines.addWidget(self.size_line)
        lines.addWidget(self.speed_line)
        lines.addStretch(1)
        row.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addLayout(lines, 1)
        self.setVisible(False)

    def set_values(
        self, *, size_change: str, elapsed_text: str, average_speed: float | None, comparison: str
    ) -> None:
        """용량 변화 줄과 그 툴팁, 평균 배속 줄을 채움"""
        self.size_line.setText(size_change)
        self.size_line.setToolTip(f"{RESULT_SIZE_TIP}\n{RESULT_COMPARE_TIP}\n{comparison}")
        self.speed_line.setText(final_speed_text(elapsed_text, speed_text(average_speed)))

    def show_final_net(self, delta_mb: float, *, grew: bool) -> None:
        """타일 이름과 값을 최종 순 절약으로 바꿈"""
        self.net_caption.setText(FINAL_NET_SAVED_CAPTION)
        self.net_value.setText(delta_text(delta_mb))
        self.tile.set_grew(grew)

    def reset_net(self) -> None:
        """완료 결과가 없는 새 배치에서 타일을 값 없는 최종 이름으로 되돌림"""
        self.net_caption.setText(FINAL_NET_SAVED_CAPTION)
        self.net_value.setText("")
        self.tile.set_grew(False)

    def apply_theme(self, palette: ThemePalette) -> None:
        """순 절약 값 색을 팔레트 토큰으로 다시 칠함"""
        self.tile.apply_theme(palette)

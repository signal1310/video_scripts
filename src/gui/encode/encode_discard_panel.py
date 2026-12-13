"""결과 폐기 행의 펼침 패널: 단계 칩 줄과 이름/값 격자

- 값 문구와 툴팁은 core의 결과 폐기 상세가 만들고, 이 모듈은 배치와 색만 맡음
- 색은 팔레트 토큰만 씀. 단계 칩은 지금 단계를 강조 표시함
- 화면 스레드에서만 쓴다
"""

from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from src.core.encode.encode_discard_detail import STAGE_ORDER, STAGE_TIPS, DetailField, DiscardDetail, detail_fields
from src.gui.styles.palettes import ThemePalette
from src.gui.styles.qss_dialogs import (
    DISCARD_FIELD_LABEL_OBJECT,
    DISCARD_FIELD_VALUE_OBJECT,
    DISCARD_STAGE_CHIP_OBJECT,
    build_discard_panel_qss,
)

PANEL_MARGIN_PX: int = 8
PANEL_GAP_PX: int = 4
LABEL_COLUMN_PX: int = 96
CHIP_CURRENT_PROPERTY: str = "current"
PANEL_OBJECT: str = "EncodeDiscardPanel"


class DiscardDetailPanel(QFrame):
    """결과 폐기 한 줄의 내막: 단계 칩 세 개와 원본, 판정 예상, 잰 크기, 그 뒤, 해볼 수 있는 것 격자"""

    def __init__(self, detail: DiscardDetail, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(PANEL_OBJECT)
        self._detail: DiscardDetail = detail
        self._stages: list[QLabel] = []
        self._values: dict[str, QLabel] = {}
        column = QVBoxLayout(self)
        column.setContentsMargins(PANEL_MARGIN_PX, PANEL_MARGIN_PX, PANEL_MARGIN_PX, PANEL_MARGIN_PX)
        column.setSpacing(PANEL_GAP_PX)
        column.addLayout(self._stage_row(detail))
        column.addLayout(self._field_grid(detail))
        self.setToolTip("\n".join(field.value for field in detail_fields(detail)))

    def _stage_row(self, detail: DiscardDetail) -> QHBoxLayout:
        """단계 칩을 순서대로 놓고 지금 단계를 강조"""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(PANEL_GAP_PX)
        for stage in STAGE_ORDER:
            chip = QLabel(stage, self)
            chip.setObjectName(DISCARD_STAGE_CHIP_OBJECT)
            chip.setProperty(CHIP_CURRENT_PROPERTY, "true" if stage == detail.stage else "false")
            chip.setToolTip(STAGE_TIPS[stage])
            self._stages.append(chip)
            row.addWidget(chip)
        row.addStretch(1)
        return row

    def _field_grid(self, detail: DiscardDetail) -> QGridLayout:
        """이름과 값을 두 열 격자로 쌓음. 이름 열은 가장 긴 이름에 맞춰 한 줄로 두고 값은 줄바꿈함"""
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(PANEL_GAP_PX * 2)
        grid.setVerticalSpacing(PANEL_GAP_PX)
        fields = detail_fields(detail)
        labels = [self._field_label(field) for field in fields]
        grid.setColumnMinimumWidth(
            0, max([LABEL_COLUMN_PX, *(label.sizeHint().width() for label in labels)]) + PANEL_GAP_PX
        )
        grid.setColumnStretch(1, 1)
        for row, (label, field) in enumerate(zip(labels, fields, strict=True)):
            grid.addWidget(label, row, 0)
            grid.addWidget(self._field_value(field), row, 1)
        return grid

    def _field_label(self, field: DetailField) -> QLabel:
        label = QLabel(field.label, self)
        label.setObjectName(DISCARD_FIELD_LABEL_OBJECT)
        label.setToolTip(field.label_tip or field.value)
        return label

    def _field_value(self, field: DetailField) -> QLabel:
        value = QLabel(field.value, self)
        value.setObjectName(DISCARD_FIELD_VALUE_OBJECT)
        value.setWordWrap(True)
        if field.label_tip:
            value.setToolTip(field.label_tip)
        self._values[field.label] = value
        return value

    def stage_chips(self) -> list[QLabel]:
        """단계 칩 세 개(순서대로)"""
        return list(self._stages)

    def current_stage(self) -> str:
        """강조 표시한 단계 이름"""
        return self._detail.stage

    def value_text(self, label: str) -> str:
        """격자에서 이름이 같은 값. 없는 이름이면 빈 문자열"""
        widget = self._values.get(label)
        return "" if widget is None else widget.text()

    def apply_palette(self, palette: ThemePalette) -> None:
        """팔레트 토큰으로 패널 바탕과 글자, 단계 칩을 칠함"""
        self.setStyleSheet(build_discard_panel_qss(palette))
        for value in self._values.values():
            value.setStyleSheet(f"color: {palette.text_primary};")

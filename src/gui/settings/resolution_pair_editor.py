"""기준 영상 구역의 해상도 한 행(너비, 높이 두 스핀을 한 줄에 묶는 복합 입력) 모듈

- 저장은 기존 두 설정 키(너비, 높이)로 그대로 나누어 하고, 화면에서만 한 행으로 보여 줌
- 값 위젯은 너비 스핀이며, 높이 스핀 값을 담는 캐리어 행을 화면 밖에 두어 저장, 복원 경로를 그대로 태움
"""

from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from src.core.config import BitrateModelConfig
from src.gui.settings.baseline_bitrate_link import (
    BASE_HEIGHT_ROW_KEY,
    BASE_WIDTH_ROW_KEY,
)
from src.gui.settings.setting_row import (
    SettingRow,
    resolve_field_bounds,
    resolve_field_default,
)
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox

# - 해상도 값의 최대 자릿수(너비 320~7680, 높이 240~4320). 입력란 글자가 잘리지 않게 이 폭을 담아 고정 폭을 정함
RESOLUTION_VALUE_MAX_DIGITS: int = 4
# - 값을 담은 입력란에 더하는 여백(좌우 여백, 커서 자리)
RESOLUTION_EDIT_PADDING: int = 8
# - 너비와 높이 사이에 두는 구분 글자
RESOLUTION_SEPARATOR: str = "x"
# - 화면에 넣지 않고 높이 값만 담는 캐리어 행의 설정 키. 판별 기준 패널 검색 목록에서 제외
RESOLUTION_CARRIER_KEYS: frozenset[str] = frozenset({BASE_HEIGHT_ROW_KEY})


def _fit_value_width(spin: CustomIntegerSpinBox) -> None:
    """네 자리 해상도 값이 입력란에 다 보이도록 스핀 고정 폭을 값 폭 기준으로 맞춤

    - 입력란 최소 폭을 글자 폭으로 먼저 잡아야 스핀 최소 크기 힌트에 값 폭이 반영됨
    - 고정 폭은 그 최소 크기 힌트를 그대로 써서 같은 글꼴에서 항상 같은 폭이 나오게 함
    """
    digit_advance = spin.edit.fontMetrics().horizontalAdvance("0")
    spin.edit.setMinimumWidth(
        digit_advance * RESOLUTION_VALUE_MAX_DIGITS + RESOLUTION_EDIT_PADDING
    )
    spin.setFixedWidth(spin.minimumSizeHint().width())


def _make_resolution_spin(
    default_val: int, minimum: int, maximum: int
) -> CustomIntegerSpinBox:
    """해상도 입력용 정수 스핀 생성(단위 접미사 px 포함, 값 폭에 맞춘 고정 폭)"""
    spin = CustomIntegerSpinBox(
        minimum=minimum,
        maximum=maximum,
        step=10,
        value=default_val,
        wheel_requires_focus=True,
    )
    spin.setSuffix(" px")
    _fit_value_width(spin)
    return spin


class ResolutionPairEditor(QWidget):
    """너비, 높이 스핀과 그 사이 구분 글자를 한 줄에 묶는 복합 입력 위젯

    - 두 스핀을 한 줄에 고정 폭으로 두어 행 폭이 좁아져도 서로 다른 줄로 갈라지지 않게 함
    - 복합 위젯 자체의 크기 힌트가 두 스핀 너비의 합이라 제목 줄바꿈 판단도 이 위젯을 기준으로 함
    """

    def __init__(
        self,
        width_spin: CustomIntegerSpinBox,
        height_spin: CustomIntegerSpinBox,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.width_spin = width_spin
        self.height_spin = height_spin
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(width_spin)
        separator = QLabel(RESOLUTION_SEPARATOR, self)
        separator.setObjectName("TwistieSubtitle")
        layout.addWidget(separator)
        layout.addWidget(height_spin)


class ResolutionSettingRow(SettingRow):
    """해상도 너비, 높이를 한 행에서 함께 받는 설정 행

    - 값 위젯은 너비 스핀이며, 높이가 바뀌어도 같은 행의 값 변경으로 알려 저장 경로가 한 번 돌게 함
    - 기본값 복원과 기본값 비교는 두 스핀을 함께 봄
    """

    def __init__(self, title: str, desc: str) -> None:
        width_default = int(resolve_field_default(BitrateModelConfig, "base_width"))
        height_default = int(resolve_field_default(BitrateModelConfig, "base_height"))
        width_min, width_max = resolve_field_bounds(BitrateModelConfig, "base_width")
        height_min, height_max = resolve_field_bounds(BitrateModelConfig, "base_height")
        self.width_default = width_default
        self.height_default = height_default
        self.width_spin = _make_resolution_spin(width_default, int(width_min), int(width_max))
        self.height_spin = _make_resolution_spin(
            height_default, int(height_min), int(height_max)
        )
        pair = ResolutionPairEditor(self.width_spin, self.height_spin)
        super().__init__(
            key=BASE_WIDTH_ROW_KEY,
            title=title,
            desc=desc,
            editor=pair,
            default_val=width_default,
            unit="px",
            on_reset=self.reset_pair,
            value_widget=self.width_spin,
        )
        # - 좁은 폭에서 제목이 입력 옆에 들어가지 않으면 제목을 윗줄로 올려 복합 입력을 쪼개지 않음
        self.enable_stacked_title()
        self.height_spin.valueChanged.connect(self._on_height_changed)

    def reset_pair(self) -> None:
        """너비와 높이를 각자 기본값으로 되돌림

        - 되돌리는 동안에는 스핀 신호를 막아 행 값 변경을 복원 처리에서 한 번만 알림
        """
        for spin in (self.width_spin, self.height_spin):
            blocked = spin.blockSignals(True)
            try:
                spin.setValue(
                    self.width_default if spin is self.width_spin else self.height_default
                )
            finally:
                spin.blockSignals(blocked)

    def _on_height_changed(self, _value: int) -> None:
        """높이 스핀이 바뀌면 행 값 변경으로 알리고 복원 버튼 상태를 다시 맞춤"""
        self._update_reset_button_state()
        self.value_changed.emit()

    def is_default_value(self) -> bool:
        """너비와 높이가 모두 기본값인지 확인"""
        return (
            self.width_spin.value() == self.width_default
            and self.height_spin.value() == self.height_default
        )


class ResolutionCarrierRow(SettingRow):
    """화면에 넣지 않고 높이 값만 담는 캐리어 행

    - 높이 스핀은 해상도 행의 복합 입력 안에 있어 이 행의 배치에는 넣지 않음
    - 저장, 복원이 이 행의 값 위젯을 읽고 쓰므로 높이 키의 기존 경로가 그대로 유지됨
    - 숨김 위젯은 배치에서 자리를 차지하지 않으므로 구역 안에 두어도 화면은 그대로임
    """

    def __init__(self, height_spin: CustomIntegerSpinBox, title: str, desc: str) -> None:
        self.height_spin = height_spin
        super().__init__(
            key=BASE_HEIGHT_ROW_KEY,
            title=title,
            desc=desc,
            editor=QWidget(),
            default_val=int(resolve_field_default(BitrateModelConfig, "base_height")),
            unit="px",
            value_widget=height_spin,
        )
        self.setVisible(False)

    def _connect_editor_signals(self) -> None:
        """캐리어 행은 값 변경을 직접 알리지 않음

        - 높이 스핀의 변경은 해상도 행이 같은 행 변경으로 알리므로, 여기서 또 알리면 저장이 두 번 돎
        """


def make_resolution_row(
    rows: dict[str, SettingRow],
    layout: QVBoxLayout,
    title: str,
    desc: str,
    height_desc: str,
) -> ResolutionSettingRow:
    """해상도 한 행을 만들어 등록하고, 높이 값을 담는 캐리어 행도 함께 등록

    - 캐리어 행은 숨김 상태로 같은 구역에 넣어 높이 키의 저장, 복원 경로와 설명을 유지함
    """
    row = ResolutionSettingRow(title, desc)
    carry = ResolutionCarrierRow(row.height_spin, title, height_desc)
    rows[BASE_WIDTH_ROW_KEY] = row
    rows[BASE_HEIGHT_ROW_KEY] = carry
    layout.addWidget(row)
    layout.addWidget(carry)
    return row

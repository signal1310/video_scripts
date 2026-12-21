"""환경설정 다이얼로그 내 단일 설정 행과 값 위젯 조립 모듈"""

from collections.abc import Callable
from dataclasses import MISSING, fields
from typing import Any, Protocol

from PyQt6.QtCore import QMargins, Qt, pyqtSignal
from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from src.gui.settings.setting_controls import (
    RESET_ACCESSIBLE_NAME,
    ScrollSafeComboBox,
    ScrollSafeDoubleSpinBox,
    apply_row_reset_icon,
    build_row_reset_button,
    format_setting_tooltip,
)
from src.gui.styles.palettes import ThemePalette
from src.gui.styles.stylesheet import set_state_value
from src.gui.theme import ThemeAwareMixin
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox

# - 저장 값이 배수인 설정을 퍼센트로 보여 줄 때 쓰는 배율
PERCENT_SCALE: int = 100
# - 선택 목록 콤보박스 최소 너비와 여유(가장 긴 항목이 잘리지 않게)
COMBO_MIN_WIDTH: int = 145
COMBO_WIDTH_PADDING: int = 10
# - 제목과 입력 컨트롤 사이 간격, 입력 컨트롤과 복원 버튼 사이 간격
_TITLE_CTRL_SPACING: int = 6
_CTRL_SPACING: int = 4
# - 한 줄 제목 최소 폭 계산에서 sizeHint와 실제 배치 폭 차이를 흡수하는 여유
_TITLE_INLINE_WIDTH_GUARD: int = 8
# - 제목 오른쪽 단위 칩과 제목 사이 간격
_CHIP_SPACING: int = 7
# - 단위 칩의 종류를 담는 동적 속성 이름. 팔레트 토큰별 색 규칙을 고르는 데 씀
CHIP_KIND_PROPERTY: str = "chipKind"
CHIP_KIND_QUALITY: str = "quality"
CHIP_KIND_OUTPUT: str = "output"
# - 목표 비트레이트 행의 칩만 기준 코덱에 따라 이름이 바뀌므로 색 종류를 따로 둠
CHIP_KIND_CODEC: str = "codec"
# - 종류별 칩 툴팁. 칩 문구가 무엇의 단위인지 풀어 쓰며, 어느 행의 칩인지와 무관하게 같은 문장을 씀
CHIP_TOOLTIPS: dict[str, str] = {
    CHIP_KIND_QUALITY: (
        "인코더의 화질 눈금입니다. 낮을수록 고화질이며, kbps가 아니라 화질을 고르는 값입니다."
    ),
    CHIP_KIND_OUTPUT: (
        "선택한 인코더가 기준 영상을 인코딩했을 때 나올 것으로 예상하는 kbps입니다. "
        "인코더마다 같은 화질에서도 값이 다릅니다."
    ),
    CHIP_KIND_CODEC: (
        "기준 영상이 이 화질을 내기에 충분하다고 보는 비트레이트를 고른 코덱 단위로 환산한 값입니다. "
        "저화질/과화질 판정에 쓰는 계산 기준이며 인코더가 실제로 내는 값이 아닙니다."
    ),
}


class SettingRow(QFrame, ThemeAwareMixin):
    """단일 설정 항목을 나타내는 행 위젯"""

    value_changed = pyqtSignal()

    def __init__(
        self,
        key: str,
        title: str,
        desc: str,
        editor: QWidget,
        default_val: Any,
        unit: str = "",
        on_reset: Callable[[], None] | None = None,
        value_widget: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsCard")
        self.key = key
        self.title = title
        self.desc = desc
        self.editor = editor
        self._value_widget: QWidget = value_widget if value_widget is not None else editor
        self.default_val = default_val
        self.on_reset_custom = on_reset

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(10, 5, 8, 5)
        outer_layout.setSpacing(3)

        top_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(_TITLE_CTRL_SPACING)
        self._top_layout = top_layout

        # 1. 좌측 설정 제목 및 툴팁
        self.lbl_title = QLabel(title, self)
        self.lbl_title.setObjectName("SettingTitle")
        # - 큰 글꼴에서도 행이 가로로 넘치지 않게 제목 줄바꿈을 허용
        self.lbl_title.setWordWrap(True)

        # - 제목과 칩을 한 묶음으로 두어 좁은 폭에서도 제목만 줄바꿈되고 칩은 잘리지 않게 함
        self._title_box = QWidget(self)
        title_row = QHBoxLayout(self._title_box)
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(_CHIP_SPACING)
        title_row.addWidget(self.lbl_title, 1)
        self.chip_label = QLabel("", self._title_box)
        self.chip_label.setObjectName("SettingUnitChip")
        self.chip_label.setVisible(False)
        # - 제목이 여러 줄로 늘어나도 칩은 행 값 입력칸과 같은 높이에 서도록 세로 중앙에 맞춤
        title_row.addWidget(self.chip_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self._default_text: str = (
            f"{default_val}{(' ' + unit) if unit else ''}"
            if default_val is not None and str(default_val) != ""
            else ""
        )
        # - 표시 전용 행은 설정 키가 없으므로 툴팁에 키 줄을 넣지 않음
        self._tooltip_includes_key: bool = True
        self._apply_tooltip()

        # 2. 우측 입력 컨트롤 및 기본값 복원 버튼
        self._ctrl_box = QWidget(self)
        ctrl_row = QHBoxLayout(self._ctrl_box)
        ctrl_row.setContentsMargins(0, 0, 0, 0)
        ctrl_row.setSpacing(_CTRL_SPACING)
        # - 앞쪽 늘림이 남는 폭을 먹어, 두 줄 배치에서 컨트롤 영역이 행 전체 폭을 써도 입력과 복원 버튼이 오른쪽 끝에 붙게 함
        ctrl_row.addStretch(1)
        ctrl_row.addWidget(editor)

        self.btn_reset: QPushButton = build_row_reset_button(
            tooltip=f"이 항목을 기본값({default_val})으로 복원합니다.",
            on_clicked=self.reset_to_default,
            parent=self,
            accessible_name=RESET_ACCESSIBLE_NAME,
        )
        ctrl_row.addWidget(self.btn_reset)

        self._title_inline: bool = True
        self._stack_title_if_narrow: bool = False
        self._lock_title_inline: bool = False
        top_layout.addWidget(self._title_box, 1)
        top_layout.addWidget(self._ctrl_box)
        outer_layout.addLayout(top_layout)

        self.lbl_hint = QLabel(desc, self)
        self.lbl_hint.setObjectName("SettingDesc")
        self.lbl_hint.setWordWrap(True)
        outer_layout.addWidget(self.lbl_hint)
        self.lbl_hint.setVisible(bool(desc))
        self._hint_on: bool = True

        # - 입력값이 조정되었을 때만 잠깐 덧붙이는 안내 줄. 문구가 없으면 자리를 차지하지 않음
        self.lbl_notice = QLabel("", self)
        self.lbl_notice.setObjectName("TunerHintLabel")
        self.lbl_notice.setWordWrap(True)
        outer_layout.addWidget(self.lbl_notice)
        self.lbl_notice.setVisible(False)

        self._connect_editor_signals()
        self._update_reset_button_state()
        self.init_theme_listener()

    def set_chip(self, text: str, tooltip: str = "", kind: str = "") -> None:
        """제목 오른쪽 단위 칩 문구와 툴팁을 바꿈. 빈 문구면 칩을 숨김

        - 칩은 값의 단위를 알리는 표시라 쉬운 설명 설정과 무관하게 항상 보임
        - kind는 팔레트 토큰으로 칩 색을 고르는 동적 속성 값
        """
        self.chip_label.setText(text)
        self.chip_label.setToolTip(tooltip)
        if kind:
            set_state_value(self.chip_label, CHIP_KIND_PROPERTY, kind)
        self.chip_label.setVisible(bool(text))

    def set_hint_visible(self, visible: bool) -> None:
        """인라인 설정 설명 라벨 표시 여부를 전환"""
        self._hint_on = bool(visible)
        self.lbl_hint.setVisible(bool(visible and self.desc))

    def set_notice(self, text: str) -> None:
        """입력값이 조정되었다는 인라인 안내 문구를 바꾸고, 빈 문구면 줄을 숨김

        - 쉬운 설명 표시 설정과 무관하게 항상 보이는 보정 안내라 lbl_hint와 따로 둠
        """
        self.lbl_notice.setText(text)
        self.lbl_notice.setVisible(bool(text))

    @property
    def value_widget(self) -> QWidget:
        """값을 읽고 쓰는 실제 입력 위젯 반환(행 단위 저장, 복원에 사용)"""
        return self._value_widget

    def set_default_text(self, default_text: str) -> None:
        """툴팁에 보이는 기본값 표기를 바꿈(화면 단위로 환산한 문구 등)

        - `set_desc`가 설명을 다시 만들 때도 이 표기를 쓰도록 행에 보관함
        """
        self._default_text = default_text
        self._apply_tooltip()

    def set_desc(self, desc: str, *, include_setting_key: bool = True) -> None:
        """설명 문장과 툴팁을 바꿈. 다른 설정에 따라 설명이 달라지는 행에 쓰며 쉬운 설명 표시 상태는 유지

        - 표시 전용 행처럼 설정 키가 없는 행은 include_setting_key를 False로 두어 툴팁에 키를 넣지 않음
        """
        self.desc = desc
        self._tooltip_includes_key = include_setting_key
        self.lbl_hint.setText(desc)
        self.lbl_hint.setVisible(bool(self._hint_on and desc))
        self._apply_tooltip()

    def _apply_tooltip(self) -> None:
        full_tooltip = format_setting_tooltip(
            self.desc,
            self._default_text,
            setting_key=self.key if self._tooltip_includes_key else "",
        )
        if full_tooltip:
            self.setToolTip(full_tooltip)
            self.lbl_title.setToolTip(full_tooltip)

    def enable_stacked_title(self) -> None:
        """폭이 부족하면 제목을 입력 컨트롤 윗줄에 두도록 설정"""
        self._stack_title_if_narrow = True
        self._apply_title_placement(inline=self._title_fits_inline())

    def lock_title_inline(self) -> None:
        """좁은 폭에서도 제목과 컨트롤을 한 줄에 두도록 필요한 최소 폭을 행에 지정"""
        self._lock_title_inline = True
        self._apply_inline_min_width()

    def _apply_inline_min_width(self) -> None:
        """현재 글꼴과 컨트롤 폭 기준으로 한 줄 배치에 필요한 최소 폭을 갱신

        - 복원 버튼은 숨겨졌을 때도 자리를 차지하므로 버튼이 보이는 경우의 폭을 기준으로 함
        - 테마 글꼴이 적용된 뒤 크기를 다시 재도록 배치 변경 때마다 호출함
        """
        layout = self.layout()
        margins = layout.contentsMargins() if layout is not None else QMargins()
        title_width = self.lbl_title.fontMetrics().horizontalAdvance(self.lbl_title.text())
        controls_width = max(
            self._ctrl_box.sizeHint().width(),
            self.editor.sizeHint().width() + _CTRL_SPACING + self.btn_reset.sizeHint().width(),
        )
        required = (
            margins.left() + margins.right() + controls_width + _TITLE_CTRL_SPACING + title_width
            + _TITLE_INLINE_WIDTH_GUARD
        )
        if required > self.minimumWidth():
            self.setMinimumWidth(required)

    def _title_fits_inline(self) -> bool:
        """제목과 칩이 입력 컨트롤 옆 한 줄에 들어가는지 여부. 한 줄에 못 넣으면 제목을 컨트롤 위 줄로 올림

        - 줄바꿈 라벨과 그 묶음 위젯의 sizeHint는 이미 배치된 폭에 눌린 값이라, 줄바꿈 전 자연 폭을 글꼴 측정으로 구함
        - 칩은 줄바꿈하지 않으므로 sizeHint 폭을 그대로 더함
        """
        layout = self.layout()
        margins = layout.contentsMargins() if layout is not None else QMargins()
        spare = self.width() - margins.left() - margins.right() - self._ctrl_box.sizeHint().width()
        title_width = self.lbl_title.fontMetrics().horizontalAdvance(self.lbl_title.text())
        if self.chip_label.isVisibleTo(self):
            title_width += _CHIP_SPACING + self.chip_label.sizeHint().width()
        return title_width <= spare - _TITLE_CTRL_SPACING

    def _apply_title_placement(self, *, inline: bool) -> None:
        """제목과 컨트롤을 한 줄에 둘지, 제목을 위 줄에 두고 컨트롤을 아래 줄에 둘지 정함

        - 한 줄 배치는 제목을 왼쪽에 두고 컨트롤을 오른쪽에 붙이며, 두 줄 배치는 제목만 위 줄 왼쪽에 두고 컨트롤은 아래 줄 오른쪽 끝에 붙임
        """
        if self._title_inline is inline:
            return
        self._title_inline = inline
        direction = QBoxLayout.Direction.LeftToRight if inline else QBoxLayout.Direction.TopToBottom
        self._top_layout.setDirection(direction)
        # - 한 줄일 때만 제목이 남는 가로 폭을 채우고, 두 줄일 때는 제목 높이가 늘어나지 않게 함
        self._top_layout.setStretch(0, 1 if inline else 0)
        self._top_layout.invalidate()

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        """행 폭에 제목이 한 줄로 들어가지 않으면 제목을 컨트롤 위 줄로 올려 짧은 여러 줄로 쪼개지지 않게 함"""
        super().resizeEvent(event)
        if self._lock_title_inline:
            self._apply_inline_min_width()
        if self._stack_title_if_narrow:
            self._apply_title_placement(inline=self._title_fits_inline())

    def _resolve_line_edit(self) -> QLineEdit | None:
        """직접 QLineEdit이거나 내부에 QLineEdit을 포함한 에디터에서 텍스트 위젯을 반환"""
        target = self._value_widget
        if isinstance(target, QLineEdit):
            return target
        if isinstance(target, (QSpinBox, CustomIntegerSpinBox, QDoubleSpinBox, QComboBox)):
            return None
        return target.findChild(QLineEdit)

    def _connect_editor_signals(self) -> None:
        """에디터 위젯 타입에 따라 리셋 버튼 상태 동기화 및 저장 시그널을 연결"""
        target = self._value_widget
        if isinstance(target, (QSpinBox, CustomIntegerSpinBox, QDoubleSpinBox)):
            target.valueChanged.connect(self._on_editor_changed)
            return
        if isinstance(target, QComboBox):
            target.currentIndexChanged.connect(self._on_editor_changed)
            return
        line_edit = self._resolve_line_edit()
        if line_edit is not None:
            line_edit.textChanged.connect(self._on_text_changed)
            line_edit.editingFinished.connect(self._on_editor_changed)

    def is_default_value(self) -> bool:
        """현재 입력값이 기본값과 일치하는지 여부를 확인"""
        if self.default_val is None:
            return True
        target = self._value_widget
        if isinstance(target, (QSpinBox, CustomIntegerSpinBox)):
            try:
                return int(target.value()) == int(self.default_val)
            except Exception:
                return False
        if isinstance(target, QDoubleSpinBox):
            try:
                return abs(float(target.value()) - float(self.default_val)) < 1e-4
            except Exception:
                return False
        if isinstance(target, QComboBox):
            return str(target.currentData()) == str(self.default_val)
        line_edit = self._resolve_line_edit()
        if line_edit is not None:
            return line_edit.text().strip() == str(self.default_val).strip()
        return False

    def _update_reset_button_state(self) -> None:
        """현재 값이 기본값과 다르면 리셋 버튼을 표시하고, 기본값이면 숨김 처리"""
        is_default = self.is_default_value()
        self.btn_reset.setVisible(not is_default)
        self.btn_reset.setEnabled(not is_default)

    def _on_text_changed(self, _text: str = "") -> None:
        """텍스트 입력 중 기본값 복원 버튼의 표시 상태만 즉시 갱신"""
        self._update_reset_button_state()

    def _on_editor_changed(self, *args: Any) -> None:
        self._update_reset_button_state()
        self.value_changed.emit()

    def apply_theme(self, palette: ThemePalette) -> None:
        """활성 테마 팔레트에 맞춰 리셋 버튼 아이콘을 갱신"""
        apply_row_reset_icon(self.btn_reset, palette)

    def reset_to_default(self) -> None:
        """해당 항목의 입력 필드를 기본값으로 복원"""
        target = self._value_widget
        if self.on_reset_custom is not None:
            self.on_reset_custom()
        elif isinstance(target, (QSpinBox, CustomIntegerSpinBox)):
            target.setValue(int(self.default_val))
        elif isinstance(target, QDoubleSpinBox):
            target.setValue(float(self.default_val))
        elif isinstance(target, QLineEdit):
            target.setText(str(self.default_val))
        elif isinstance(target, QComboBox):
            idx = target.findData(self.default_val)
            if idx >= 0:
                target.setCurrentIndex(idx)

        self._update_reset_button_state()
        if isinstance(target, QLineEdit) or self.on_reset_custom is not None:
            self.value_changed.emit()


class _RowContainer(Protocol):
    def add_row(self, row_widget: QWidget) -> None: ...


def _register_setting_row(
    rows: dict[str, SettingRow],
    container: QVBoxLayout | _RowContainer,
    key: str,
    title: str,
    desc: str,
    editor: QWidget,
    default_val: Any,
    unit: str = "",
) -> None:
    """SettingRow를 조립하여 설정 사전과 부모 카드/레이아웃에 등록"""
    row = SettingRow(
        key=key,
        title=title,
        desc=desc,
        editor=editor,
        default_val=default_val,
        unit=unit,
    )
    rows[key] = row
    if isinstance(container, QVBoxLayout):
        container.addWidget(row)
    else:
        container.add_row(row)


def resolve_field_default(section_cls: type[Any], field_name: str) -> Any:
    """데이터클래스 필드의 기본값 메타데이터를 조회해 반환"""
    for f in fields(section_cls):
        if f.name == field_name:
            if f.default is not MISSING:
                return f.default
            if f.default_factory is not MISSING:
                return f.default_factory()
            break
    raise KeyError(f"{section_cls.__name__}.{field_name} 기본값을 찾을 수 없습니다")


def resolve_field_bounds(
    section_cls: type[Any], field_name: str
) -> tuple[float, float]:
    """데이터클래스 필드의 허용 범위(bounds) 메타데이터를 조회해 반환"""
    for f in fields(section_cls):
        if f.name == field_name:
            bounds = f.metadata.get("bounds")
            if isinstance(bounds, tuple) and len(bounds) == 2:
                return (float(bounds[0]), float(bounds[1]))
            break
    raise KeyError(f"{section_cls.__name__}.{field_name} 범위 메타데이터가 없습니다")


def make_int_spin_row(
    rows: dict[str, SettingRow],
    layout: QVBoxLayout | _RowContainer,
    section_cls: type[Any],
    field_name: str,
    title: str,
    desc: str,
    step: int,
    unit: str = "",
    *,
    row_key: str | None = None,
) -> CustomIntegerSpinBox:
    """데이터클래스 메타데이터(기본값, 범위)로 정수형 스핀박스 SettingRow를 생성, 등록"""
    default_val = int(resolve_field_default(section_cls, field_name))
    min_val, max_val = resolve_field_bounds(section_cls, field_name)
    spin = CustomIntegerSpinBox(
        minimum=int(min_val),
        maximum=int(max_val),
        step=step,
        value=default_val,
        wheel_requires_focus=True,
    )
    if unit:
        spin.setSuffix(f" {unit}")
    spin.setFixedWidth(108)
    _register_setting_row(
        rows,
        layout,
        row_key or field_name,
        title,
        desc,
        spin,
        default_val,
        unit=unit,
    )
    return spin


def make_float_spin_row(
    rows: dict[str, SettingRow],
    layout: QVBoxLayout | _RowContainer,
    section_cls: type[Any],
    field_name: str,
    title: str,
    desc: str,
    step: float,
    decimals: int = 2,
    unit: str = "",
    *,
    row_key: str | None = None,
) -> QDoubleSpinBox:
    """데이터클래스 메타데이터(기본값, 범위)로 실수형 스핀박스 SettingRow를 생성, 등록"""
    default_val = float(resolve_field_default(section_cls, field_name))
    min_val, max_val = resolve_field_bounds(section_cls, field_name)
    spin = ScrollSafeDoubleSpinBox()
    spin.setRange(min_val, max_val)
    spin.setSingleStep(step)
    spin.setDecimals(decimals)
    spin.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    if unit:
        spin.setSuffix(f" {unit}")
    spin.setFixedWidth(108)
    _register_setting_row(
        rows,
        layout,
        row_key or field_name,
        title,
        desc,
        spin,
        default_val,
        unit=unit,
    )
    return spin


def make_percent_row(
    rows: dict[str, SettingRow],
    layout: QVBoxLayout | _RowContainer,
    section_cls: type[Any],
    field_name: str,
    title: str,
    desc: str,
    step_percent: float,
    *,
    row_key: str | None = None,
) -> QDoubleSpinBox:
    """저장 값이 배수인 설정을 퍼센트로 보여 주는 스핀박스 SettingRow를 생성, 등록

    - 저장 값 1.05는 105 %로 보여 주고, 값을 읽을 때 100으로 나눠 배수로 되돌림
    """
    default_ratio = float(resolve_field_default(section_cls, field_name))
    min_ratio, max_ratio = resolve_field_bounds(section_cls, field_name)
    spin = ScrollSafeDoubleSpinBox()
    spin.setRange(round(min_ratio * PERCENT_SCALE), round(max_ratio * PERCENT_SCALE))
    spin.setSingleStep(step_percent)
    spin.setDecimals(0)
    spin.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    spin.setSuffix(" %")
    spin.setFixedWidth(108)
    # - 저장 값은 배수, 화면 값은 퍼센트이므로 변환 배율을 위젯에 붙여 두어 읽기, 쓰기가 같은 규칙을 씀
    spin.setProperty("settingScale", PERCENT_SCALE)
    _register_setting_row(
        rows,
        layout,
        row_key or field_name,
        title,
        desc,
        spin,
        round(default_ratio * PERCENT_SCALE),
        unit="%",
    )
    return spin


def make_text_row(
    rows: dict[str, SettingRow],
    layout: QVBoxLayout | _RowContainer,
    section_cls: type[Any],
    field_name: str,
    title: str,
    desc: str,
    width: int = 172,
    *,
    row_key: str | None = None,
) -> QLineEdit:
    """데이터클래스 메타데이터 기본값으로 문자열 QLineEdit SettingRow를 생성, 등록"""
    default_val = str(resolve_field_default(section_cls, field_name))
    edit = QLineEdit()
    edit.setFixedWidth(width)
    _register_setting_row(
        rows,
        layout,
        row_key or field_name,
        title,
        desc,
        edit,
        default_val,
    )
    return edit


def make_combo_row(
    rows: dict[str, SettingRow],
    layout: QVBoxLayout | _RowContainer,
    section_cls: type[Any],
    field_name: str,
    title: str,
    desc: str,
    choices: tuple[tuple[str, Any], ...],
    *,
    row_key: str | None = None,
) -> QComboBox:
    """데이터클래스 메타데이터 기본값으로 선택형 QComboBox SettingRow를 생성, 등록"""
    default_val = resolve_field_default(section_cls, field_name)
    combo = ScrollSafeComboBox()
    for label, val in choices:
        combo.addItem(label, val)
    fit_combo_width(combo)
    _register_setting_row(
        rows,
        layout,
        row_key or field_name,
        title,
        desc,
        combo,
        default_val,
    )
    return combo


def fill_combo(combo: QComboBox, choices: tuple[tuple[str, Any], ...], selected: Any) -> None:
    """선택 목록을 통째로 바꾸고 지정 값을 다시 고름. 목록에 없으면 첫 항목을 고름"""
    combo.blockSignals(True)
    try:
        combo.clear()
        for label, val in choices:
            combo.addItem(label, val)
        index = combo.findData(selected)
        combo.setCurrentIndex(index if index >= 0 else 0)
        fit_combo_width(combo)
    finally:
        combo.blockSignals(False)


def fit_combo_width(combo: QComboBox) -> None:
    """선택 목록 길이가 바뀌어도 가장 긴 항목이 잘리지 않게 콤보박스 너비를 다시 맞춤"""
    combo.setFixedWidth(max(COMBO_MIN_WIDTH, combo.sizeHint().width() + COMBO_WIDTH_PADDING))

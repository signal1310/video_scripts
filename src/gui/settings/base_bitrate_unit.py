"""비트레이트 기준점 카드 `기준 영상` 구역의 표시 단위와 요약 문장 계산 모듈

- 저장 값은 코덱 중립 단위이고 화면에는 기준 코덱 단위로 환산한 값을 보여 줌
- 요약 문장은 구역 헤더에 두어 접힌 상태에서도 기준 영상의 값을 한 줄로 읽게 함
"""

import math
from collections.abc import Callable
from typing import cast

from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QComboBox, QDoubleSpinBox, QHBoxLayout, QWidget

from src.core.config import BASE_CODEC_CHOICES, BitrateModelConfig, ClassifierConfig, CodecWeightsConfig
from src.core.evaluation.quality_metrics import reference_codec_weight
from src.core.quality_target import (
    REFERENCE_CQ,
    base_kbps_from_codec_unit,
    format_cq_value,
    reference_kbps_in_codec_unit,
)
from src.gui.settings.baseline_bitrate_link import (
    BASE_CODEC_ROW_KEY,
    BASE_FPS_ROW_KEY,
    BASE_HEIGHT_ROW_KEY,
    BASE_TARGET_KBPS_ROW_KEY,
    BASE_WIDTH_ROW_KEY,
    round_display_kbps,
)
from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.setting_row import (
    CHIP_KIND_CODEC,
    CHIP_TOOLTIPS,
    SettingRow,
    resolve_field_bounds,
    resolve_field_default,
)
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox

# - 목표 비트레이트 입력 칸의 고정 폭. 다른 비트레이트 행과 같은 폭으로 맞춤
TARGET_KBPS_SPIN_WIDTH: int = 108
# - 행의 증감 단위. 열 단위로 손보기 좋은 kbps
TARGET_KBPS_STEP: int = 50
# - 정수 반올림의 경계값. 코덱 단위 왕복에서 0.5는 위로 붙여 표시 단위 규칙과 맞춤
_KBPS_ROUND_HALF: float = 0.5


def codec_label(codec: str) -> str:
    """기준 코덱 값에 대응하는 화면 표기 이름 반환(목록에 없으면 값 그대로)"""
    for label, value in BASE_CODEC_CHOICES:
        if value == codec:
            return label
    return codec


def codec_unit_kbps(stored_kbps: float, codec_weight: float) -> int:
    """코덱 중립 단위의 목표 비트레이트를 기준 코덱 단위의 표시 kbps로 환산

    - 화면에 보여 주는 값이라 예상 출력 비트레이트와 같은 표시 단위 배수로 올림 방향 반올림해,
      같은 저장 값이 항상 같은 정수로 보이게 함(파이썬 round의 짝수 반올림을 쓰지 않음)
    """
    return round_display_kbps(reference_kbps_in_codec_unit(stored_kbps, codec_weight))


def base_target_display_kbps(cfg: ClassifierConfig) -> int:
    """설정 화면의 목표 비트레이트 행에 보이는 값(기준 코덱 단위 환산)"""
    weight = reference_codec_weight(cfg.codec_weights, cfg.bitrate_model.base_codec)
    return codec_unit_kbps(cfg.bitrate_model.base_target_kbps, weight)


def codec_unit_chip_text(codec: str) -> str:
    """목표 비트레이트 행의 단위 칩 문구(`{코덱 이름} 환산`)"""
    return f"{codec_label(codec)} 환산"


def codec_unit_roundtrip_notice(typed_kbps: int, shown_kbps: int, chip_text: str) -> str:
    """직접 입력한 코덱 단위 값이 저장 왕복에서 달라졌을 때만 보여 줄 안내 문구

    - 왕복해도 같은 값이면 빈 문자열
    """
    if typed_kbps == shown_kbps:
        return ""
    return (
        f"입력하신 {typed_kbps:,} kbps는 {chip_text} 값으로 저장했다가 다시 환산하면 "
        f"{shown_kbps:,} kbps가 되므로 {shown_kbps:,} kbps로 맞췄습니다."
    )


def nearest_kbps(value: float) -> int:
    """코덱 단위에서 되돌린 소수 kbps를 표시 단위 규칙과 같은 위쪽 반올림으로 정수화"""
    return math.floor(value + _KBPS_ROUND_HALF)


def reference_summary_text(*, codec: str, width: int, height: int, fps: float, kbps: int) -> str:
    """기준 영상의 코덱, 해상도, FPS와 목표 비트레이트를 한 문장으로 요약

    - 화질 기준값은 코어 기준 상수(REFERENCE_CQ)를 그대로 담아 어떤 기준값에서 잰 값인지 밝힘
    """
    return (
        f"{codec_label(codec)} {width}x{height}, {fps:g}fps, "
        f"화질 기준값 {format_cq_value(REFERENCE_CQ)}에서 {kbps:,} kbps"
    )


class CodecUnitSpinEditor(QWidget):
    """코덱 단위 표시 스핀을 감싸는 편집 위젯

    - 코덱 단위를 알리는 칩은 행 제목 오른쪽(`SettingRow.chip_label`)에 두어 제목과 함께 읽히게 함
    """

    def __init__(self, display_spin: CustomIntegerSpinBox, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.display_spin = display_spin
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(display_spin)


class BaseTargetKbpsRow(SettingRow):
    """목표 비트레이트 행. 화면은 코덱 단위 스핀, 저장 값은 화면에 없는 코덱 중립 스핀

    - 저장 값 경로(저장, 복원, 기본값 비교)는 저장 스핀을 쓰므로 기존 설정 키와 값의 뜻이 그대로임
    - 저장 스핀은 배치에 넣지 않고 값만 담아, 화면에는 코덱 단위 스핀 하나만 보이게 함
    """

    def __init__(self, title: str, desc: str, *, codec: str) -> None:
        default_kbps = int(resolve_field_default(BitrateModelConfig, "base_target_kbps"))
        min_kbps, max_kbps = resolve_field_bounds(BitrateModelConfig, "base_target_kbps")
        self.stored_spin = CustomIntegerSpinBox(
            minimum=int(min_kbps),
            maximum=int(max_kbps),
            step=TARGET_KBPS_STEP,
            value=default_kbps,
            wheel_requires_focus=True,
            lenient_input=True,
        )
        self.display_spin = CustomIntegerSpinBox(
            minimum=0,
            maximum=1,
            step=TARGET_KBPS_STEP,
            value=0,
            wheel_requires_focus=True,
            lenient_input=True,
        )
        self.display_spin.setSuffix(" kbps")
        self.display_spin.setFixedWidth(TARGET_KBPS_SPIN_WIDTH)
        # - 코덱 단위 칩은 행 제목 오른쪽에 두어 제목과 함께 읽히게 함
        self.editor_widget = CodecUnitSpinEditor(self.display_spin)
        super().__init__(
            key=BASE_TARGET_KBPS_ROW_KEY,
            title=title,
            desc=desc,
            editor=self.editor_widget,
            default_val=default_kbps,
            unit="kbps",
            value_widget=self.stored_spin,
        )
        # - 첫 화면에도 고른 기준 코덱 단위가 제목 옆에 보이게 함
        self.set_chip(codec_unit_chip_text(codec), CHIP_TOOLTIPS[CHIP_KIND_CODEC], CHIP_KIND_CODEC)

    def set_codec_default_display(self, default_text: str) -> None:
        """복원 버튼과 툴팁에 보이는 기본값 표기를 화면 코덱 단위 문구로 바꿈

        - 화면은 코덱 단위로 환산해 보여 주므로 기본값도 같은 단위로 읽히게 함
        - 복원에 쓰는 `default_val`은 코덱 중립 저장 단위 그대로 둠
        """
        self.btn_reset.setToolTip(f"이 항목을 기본값({default_text})으로 복원합니다.")
        # - 행에 보관해 이후 `set_desc`가 설명을 다시 만들어도 이 표기를 유지함
        self.set_default_text(default_text)


class BaseBitrateCodecLink(QObject):
    """저장 스핀(코덱 중립)과 화면 스핀(코덱 단위)을 맞추는 조정자

    - 코덱이나 코덱 가중치가 바뀌면 저장 값은 그대로 두고 단위 칩과 표시만 다시 환산
    - 화면 스핀에 직접 입력하면 코덱 중립 값으로 되돌려 저장하고, 왕복에서 값이 달라지면 그 사실을 알림
    - 프로그램이 표시를 채우는 동안에는 시그널을 막아 되돌이 갱신과 저장 중복을 막음
    """

    def __init__(
        self,
        row: BaseTargetKbpsRow,
        *,
        codec_provider: Callable[[], str],
        codec_weights_provider: Callable[[], CodecWeightsConfig],
        notice_provider: Callable[[str], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent if parent is not None else row)
        self._row = row
        self._codec_provider = codec_provider
        self._codec_weights_provider = codec_weights_provider
        # - 행 아래 인라인 안내 줄에 보정 문구를 넘기는 콜백. 없으면 안내하지 않음
        self._notice_provider = notice_provider
        self._codec: str = ""
        self._weight: float = 1.0
        self._syncing: bool = False
        # - 사용자가 입력 중인 글자. 프로그램이 표시를 다시 채울 때 이 글자를 지우지 않도록 보관
        self._pending_text: str | None = None
        # - 마지막으로 확정해 화면에 보여 준 표시 값. 입력 중에는 스핀 값이 자릿수마다 잘리므로 증감 기준으로 씀
        self._confirmed_shown: int = 0
        row.stored_spin.valueChanged.connect(self._on_stored_changed)
        row.display_spin.valueChanged.connect(self._on_display_changed)
        row.display_spin.edit.textEdited.connect(self._on_display_text_edited)
        row.display_spin.edit.editingFinished.connect(self._on_display_edit_finished)
        # - 화살표, 휠, 키 증감은 입력 중인 글자를 버리고 표시 단위 그대로 한 단계 움직임
        row.display_spin.set_step_handler(self._on_step_requested)
        self.refresh()

    @property
    def display_spin(self) -> CustomIntegerSpinBox:
        """코덱 단위 표시 스핀 반환"""
        return self._row.display_spin

    @property
    def chip_text(self) -> str:
        """현재 단위 칩 문구 반환"""
        return self._row.chip_label.text()

    def refresh(self) -> None:
        """현재 코덱과 가중치로 단위 칩 문구, 기본값 표기, 표시 허용 범위와 표시 값을 다시 맞춤

        - 코덱이 바뀌면 기본값도 새 코덱 단위로 환산해 보여 주어 화면 눈금과 같은 단위로 읽히게 함
        - 입력을 확정해 남겨 둔 왕복 보정 안내는 이전 코덱 기준이라 지움
        """
        codec = self._codec_provider()
        weight = reference_codec_weight(self._codec_weights_provider(), codec)
        self._codec = codec
        self._weight = weight
        chip_text = codec_unit_chip_text(codec)
        self._row.set_chip(chip_text, CHIP_TOOLTIPS[CHIP_KIND_CODEC], CHIP_KIND_CODEC)
        self._row.set_codec_default_display(
            f"{codec_unit_kbps(self._row.default_val, weight):,} kbps, {chip_text}"
        )
        self._apply_display(codec_unit_kbps(self._row.stored_spin.value(), weight), chip_text)
        self._set_notice("")

    def _set_notice(self, text: str) -> None:
        """인라인 안내 문구를 바꿈(콜백이 없으면 아무것도 하지 않음)"""
        if self._notice_provider is not None:
            self._notice_provider(text)

    def _display_bounds(self) -> tuple[int, int]:
        """저장 허용 범위를 코덱 단위 표시 범위로 환산"""
        low = round_display_kbps(self._row.stored_spin.minimum() * self._weight)
        high = round_display_kbps(self._row.stored_spin.maximum() * self._weight)
        return (low, max(high, low))

    def _is_typing(self) -> bool:
        """사용자가 직접 입력했지만 아직 확정하지 않은 글자가 있는지 반환

        - 프로그램이 값을 다시 채우면 편집란이 확정 상태로 바뀌므로, 직접 입력 여부를 따로 기록해 둠
        """
        return self._pending_text is not None or self._row.display_spin.edit.isModified()

    def _apply_display(self, shown: int, chip_text: str) -> None:
        """표시 스핀의 허용 범위와 값을 채움(시그널 차단, 재진입 무시)

        - 입력 중인 글자는 지우지 않고 허용 범위만 다시 잡아, 자릿수마다 글이 지워지지 않게 함
        """
        previous = self._syncing
        self._syncing = True
        try:
            low, high = self._display_bounds()
            typing = self._is_typing()
            clamped = min(max(shown, low), high)
            # - 증감 기준 값은 지금 코덱의 확정 표시 값이라, 입력 중이어도 새 환산 값으로 옮겨 둠
            self._confirmed_shown = clamped
            blocked = self._row.display_spin.blockSignals(True)
            try:
                self._row.display_spin.setRange(low, high, preserve_text=typing)
                if not typing:
                    self._row.display_spin.setValue(clamped)
            finally:
                self._row.display_spin.blockSignals(blocked)
            self._row.display_spin.setToolTip(
                f"목표 비트레이트를 {chip_text} 단위로 보여 줍니다. "
                "저장되는 값은 코덱과 무관한 기준 단위이며, 여기서 바꾼 값은 그 기준 단위로 환산해 저장합니다."
            )
        finally:
            self._syncing = previous

    def _on_stored_changed(self, stored: int) -> None:
        """저장 값이 바뀌면(설정 복원 포함) 같은 저장 값을 코덱 단위로 다시 표시

        - 저장 값이 프로그램 밖에서 바뀌면 앞서 남긴 왕복 보정 안내는 더 이상 그 값과 무관하므로 지움
        """
        if self._syncing:
            return
        self._set_notice("")
        self._apply_display(codec_unit_kbps(stored, self._weight), codec_unit_chip_text(self._codec))

    def _on_display_text_edited(self, text: str) -> None:
        """직접 입력한 글자를 기록해 두어, 프로그램이 표시를 다시 채울 때 그 글자를 지우지 않게 함"""
        self._pending_text = text

    def _on_display_edit_finished(self) -> None:
        """직접 입력이 끝나면 확정된 값을 코덱 중립 저장 값으로 반영(입력 중에는 연동을 미룸)

        - 입력란 글자는 스핀박스가 확정하면서 허용 범위로 자른 값으로 다시 쓰므로, 사용자가 실제로
          입력한 글자는 버리기 전에 따로 붙잡아 보정 안내에 씀
        - 입력한 값이 이미 화면에 있던 확정 값과 같으면(포커스만 옮긴 경우 포함) 저장 값을 건드리지 않고
          표시만 되돌려, 코덱 환산 왕복에서 값이 저절로 흔들리지 않게 함
        """
        typed_text = self._pending_text
        self._pending_text = None
        self._row.display_spin.edit.setModified(False)
        typed = self._typed_kbps(typed_text)
        if typed == self._confirmed_shown:
            self._apply_display(self._confirmed_shown, codec_unit_chip_text(self._codec))
            self._set_notice("")
            return
        self._commit_display(typed)

    def _typed_kbps(self, typed_text: str | None) -> int:
        """확정 시점에 사용자가 입력한 kbps. 숫자가 아니면 스핀 값으로 대신함"""
        if typed_text is not None and typed_text.strip().isdigit():
            return int(typed_text.strip())
        return self._row.display_spin.value()

    def _on_display_changed(self, shown: int) -> None:
        """화살표, 휠, 키 증감으로 표시 값이 바뀌면 코덱 중립 값으로 되돌려 저장

        - 키보드로 입력하는 도중에는 자릿수마다 범위 보정과 표시 재작성이 일어나 입력을 방해하므로
          입력이 확정될 때까지 미룸
        """
        if self._syncing:
            return
        if self._is_typing():
            return
        self._commit_display(shown)

    def _on_step_requested(self, steps: int) -> None:
        """표시 스핀의 화살표, 휠, 키 증감을 표시 단위 한 단계로 옮김

        - 입력 중이던 글자는 버리고 확정 값에서 한 단계 움직임
        - 한계에 닿으면 값이 그대로라 아무 일도 하지 않고 안내도 남기지 않음
        """
        if self._syncing:
            return
        self._pending_text = None
        self._row.display_spin.edit.setModified(False)
        low, high = self._display_bounds()
        current = self._confirmed_shown
        target = min(max(current + steps * TARGET_KBPS_STEP, low), high)
        if target == current:
            return
        self._commit_display(target, announce=False)

    def _commit_display(self, shown: int, *, announce: bool = True) -> None:
        """표시 단위로 입력한 값을 코덱 중립 값으로 되돌려 저장하고 왕복 결과를 화면에 맞춤

        - 저장 왕복에서 표시 값이 달라지면(코덱 가중치 때문에 소수가 생기는 경우) 그 사실을 알림
        - 화살표, 휠, 키 증감은 표시 단위에서 이미 한 단계씩 움직인 값이라 따로 안내하지 않음
        """
        chip_text = codec_unit_chip_text(self._codec)
        stored = nearest_kbps(base_kbps_from_codec_unit(float(shown), self._weight))
        stored = min(max(stored, self._row.stored_spin.minimum()), self._row.stored_spin.maximum())
        previous = self._syncing
        self._syncing = True
        try:
            self._row.stored_spin.setValue(stored)
        finally:
            self._syncing = previous
        reshown = codec_unit_kbps(self._row.stored_spin.value(), self._weight)
        self._apply_display(reshown, chip_text)
        self._set_notice(
            codec_unit_roundtrip_notice(shown, reshown, chip_text) if announce else ""
        )


class BaseReferenceSummary(QObject):
    """기준 영상 구역의 값이 바뀔 때 헤더 요약 문장을 다시 만드는 조정자

    - 값은 행 입력 위젯에서 읽으므로 설정 저장 전에도 화면에 보이는 값을 그대로 요약함
    """

    def __init__(
        self,
        section: CollapsibleSection,
        rows: dict[str, SettingRow],
        *,
        codec_weights_provider: Callable[[], CodecWeightsConfig],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent if parent is not None else section)
        self._section = section
        self._rows = rows
        # - 코덱 가중치는 이 구역 밖 설정이라 공급자로 받아 요약할 때마다 새 값을 씀
        self._codec_weights_provider = codec_weights_provider
        for key in (
            BASE_CODEC_ROW_KEY,
            BASE_WIDTH_ROW_KEY,
            BASE_HEIGHT_ROW_KEY,
            BASE_FPS_ROW_KEY,
            BASE_TARGET_KBPS_ROW_KEY,
        ):
            rows[key].value_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        """현재 행 입력값과 코덱 가중치로 헤더 요약 문장을 다시 만듦"""
        codec = self._codec()
        weight = reference_codec_weight(self._codec_weights_provider(), codec)
        self._section.set_summary(
            reference_summary_text(
                codec=codec,
                width=self._int_value(BASE_WIDTH_ROW_KEY),
                height=self._int_value(BASE_HEIGHT_ROW_KEY),
                fps=self._float_value(BASE_FPS_ROW_KEY),
                kbps=codec_unit_kbps(self._int_value(BASE_TARGET_KBPS_ROW_KEY), weight),
            )
        )

    def _codec(self) -> str:
        combo = cast("QComboBox", self._rows[BASE_CODEC_ROW_KEY].value_widget)
        return str(combo.currentData())

    def _int_value(self, key: str) -> int:
        return int(cast("CustomIntegerSpinBox", self._rows[key].value_widget).value())

    def _float_value(self, key: str) -> float:
        return float(cast("QDoubleSpinBox", self._rows[key].value_widget).value())

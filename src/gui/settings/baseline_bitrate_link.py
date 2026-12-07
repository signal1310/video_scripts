"""화질 기준값 행과 예상 출력 비트레이트 행의 양방향 동기화 모듈

- 저장되는 값은 화질 기준값 하나이며, 예상 출력 비트레이트는 같은 값을 720p 30fps 기준 영상의
  kbps로 보여 주는 표시 값
- 환산 수학은 `src.core.quality_target`의 순수 함수를 그대로 쓰고 이 모듈은 표시와 눈금 맞춤만 담당
"""

import math
from collections.abc import Callable

from PyQt6.QtWidgets import QDoubleSpinBox

from src.core.quality_target import (
    BASELINE_CQ_MAX,
    BASELINE_CQ_MIN,
    REFERENCE_OUTPUT_TARGET_KBPS,
    expected_output_kbps_for_quality,
    quality_for_expected_output_kbps,
)
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox

# - 화질 기준값 행과 예상 출력 비트레이트 행의 등록 키. 비트레이트 행은 설정 필드가 아닌 표시 전용 행
BASELINE_CQ_ROW_KEY: str = "analysis.encode.baseline_cq"
EXPECTED_BITRATE_ROW_KEY: str = "ui.expected_output_kbps"
BASE_TARGET_KBPS_ROW_KEY: str = "analysis.bitrate_model.base_target_kbps"
BASE_WIDTH_ROW_KEY: str = "analysis.bitrate_model.base_width"
BASE_HEIGHT_ROW_KEY: str = "analysis.bitrate_model.base_height"
BASE_FPS_ROW_KEY: str = "analysis.bitrate_model.base_fps"
BASE_CODEC_ROW_KEY: str = "analysis.bitrate_model.base_codec"
# - 화질 기준값 행의 증감 단위(낮출수록 고화질). hevc_nvenc 실측에서 0.25 단위까지 결과가 갈림
QUALITY_STEP: float = 0.25
# - 예상 출력 비트레이트 표시와 허용 범위를 맞추는 단위(kbps)
BITRATE_DISPLAY_KBPS: int = 10


def format_kbps(kbps: int) -> str:
    """비트레이트 정수를 천 단위 쉼표가 있는 kbps 문자열로 표기"""
    return f"{kbps:,} kbps"


def format_range(low: int, high: int) -> str:
    """허용 범위 두 끝을 `{하한}~{상한} kbps` 형태로 표기"""
    return f"{low:,}~{high:,} kbps"


def round_display_kbps(kbps: float) -> int:
    """예상 출력 비트레이트를 표시 단위(BITRATE_DISPLAY_KBPS)의 가장 가까운 배수로 반올림

    - 반올림 방향을 위로 고정해 1005처럼 정확히 중간인 값도 위 배수로 붙임
    """
    return math.floor(kbps / BITRATE_DISPLAY_KBPS + 0.5) * BITRATE_DISPLAY_KBPS


def round_range_low_kbps(kbps: float) -> int:
    """허용 범위의 하한을 표시 단위로 올려 범위 안쪽으로 맞춤(화면에 보이는 끝값을 그대로 받게 함)"""
    return math.ceil(kbps / BITRATE_DISPLAY_KBPS) * BITRATE_DISPLAY_KBPS


def round_range_high_kbps(kbps: float) -> int:
    """허용 범위의 상한을 표시 단위로 내려 범위 안쪽으로 맞춤(화면에 보이는 끝값을 그대로 받게 함)"""
    return math.floor(kbps / BITRATE_DISPLAY_KBPS) * BITRATE_DISPLAY_KBPS


def range_notice(low: int, high: int) -> str:
    """현재 인코더에서 입력할 수 있는 예상 출력 비트레이트 범위 안내 문구 반환"""
    return (
        "현재 목표 인코딩 방식에서 입력할 수 있는 범위는 "
        f"{format_range(low, high)}입니다."
    )


def input_correction_notice(typed: int, low: int, high: int, shown: int) -> str:
    """직접 입력한 값이 범위 밖이거나 눈금에 맞춰 조정되었을 때 보여 줄 안내 문구 반환

    - 범위 밖이면 허용 범위와 실제로 맞춘 값을, 범위 안이면 화질 기준값 눈금에 맞춘 값을 알림
    - 조정이 없으면 빈 문자열
    """
    if not low <= typed <= high:
        return (
            f"입력하신 {format_kbps(typed)}는 현재 목표 인코딩 방식에서 입력할 수 있는 범위"
            f"({format_range(low, high)}) 밖이라 {format_kbps(shown)}로 맞췄습니다."
        )
    if typed != shown:
        return (
            f"입력하신 {format_kbps(typed)}는 화질 기준값({QUALITY_STEP:g} 단위)에 맞춰 "
            f"{format_kbps(shown)}로 조정되었습니다."
        )
    return ""


def bitrate_range_for_encoder(
    encoder: str | None, base_target_kbps: float = REFERENCE_OUTPUT_TARGET_KBPS
) -> tuple[int, int]:
    """화질 기준값 범위의 양 끝을 예상 출력 비트레이트(kbps) 범위로 환산

    - 화질 기준값이 낮을수록 고화질이라 비트레이트가 커지므로 최솟값은 상한(CQ_MAX)에서 나옴
    - base_target_kbps는 설정의 목표 비트레이트이며, 환산 결과를 그 값에 비례해 키움
    - 표시 단위로 좁힌 끝을 돌려주어 화면에 보이는 끝값을 그대로 입력할 수 있게 함
    """
    low = expected_output_kbps_for_quality(BASELINE_CQ_MAX, encoder, base_target_kbps)
    high = expected_output_kbps_for_quality(BASELINE_CQ_MIN, encoder, base_target_kbps)
    rounded_low = round_range_low_kbps(low)
    rounded_high = round_range_high_kbps(high)
    return (rounded_low, max(rounded_high, rounded_low))


def snap_quality(value: float) -> float:
    """화질 기준값을 설정 행 눈금(QUALITY_STEP)과 허용 범위에 맞춤"""
    stepped = math.floor(value / QUALITY_STEP + 0.5) * QUALITY_STEP
    return min(max(round(stepped, 2), BASELINE_CQ_MIN), BASELINE_CQ_MAX)


def display_kbps(
    quality: float, encoder: str | None, base_target_kbps: float
) -> int:
    """화질 기준값과 인코더에서 보여 줄 예상 출력 비트레이트(kbps) 정수"""
    low, high = bitrate_range_for_encoder(encoder, base_target_kbps)
    shown = round_display_kbps(
        expected_output_kbps_for_quality(quality, encoder, base_target_kbps)
    )
    return min(max(shown, low), high)


def fill_expected_bitrate_range(
    spin: CustomIntegerSpinBox,
    encoder: str | None,
    base_target_kbps: float = REFERENCE_OUTPUT_TARGET_KBPS,
    *,
    keep_text: bool = False,
) -> None:
    """예상 출력 비트레이트 입력의 허용 범위를 인코더와 목표 비트레이트에 맞춰 다시 잡음(시그널을 보내지 않음)

    - 범위를 좁히면 Qt가 값을 자르면서 시그널을 보낼 수 있어, 호출자가 저장 값을 잘못 건드리지 않게 막음
    - keep_text이면 사용자가 입력 중인 글자는 그대로 두고 허용 범위만 바꿈
    """
    low, high = bitrate_range_for_encoder(encoder, base_target_kbps)
    blocked = spin.blockSignals(True)
    try:
        spin.setRange(low, high, preserve_text=keep_text)
    finally:
        spin.blockSignals(blocked)


class BaselineBitrateLink:
    """화질 기준값과 예상 출력 비트레이트 두 입력을 서로 맞추는 조정자

    - 사용자가 화질 기준값을 바꾸면 예상 출력 비트레이트만 다시 계산해 표시(저장 값 변화 없음)
    - 사용자가 예상 출력 비트레이트를 바꾸면 화질 기준값을 0.25 눈금으로 맞춰 저장하고, 저장된 값으로
      비트레이트를 다시 표시
    - 프로그램이 다른 쪽 값을 채우는 동안에는 시그널을 막아 되돌이 갱신과 반올림 어긋남을 막음
    """

    def __init__(
        self,
        *,
        quality_spin: QDoubleSpinBox,
        bitrate_spin: CustomIntegerSpinBox,
        encoder_provider: Callable[[], str | None],
        base_target_provider: Callable[[], float] | None = None,
        notice_provider: Callable[[str], None] | None = None,
    ) -> None:
        self._quality_spin = quality_spin
        self._bitrate_spin = bitrate_spin
        self._encoder_provider = encoder_provider
        # - 목표 비트레이트 공급자를 주지 않으면 모델의 기준 상수를 그대로 씀
        self._base_target_provider: Callable[[], float] = (
            base_target_provider
            if base_target_provider is not None
            else lambda: float(REFERENCE_OUTPUT_TARGET_KBPS)
        )
        # - 행 아래 인라인 안내 줄에 보정 문구를 넘기는 콜백. 없으면 안내하지 않음
        self._notice_provider = notice_provider
        self._syncing: bool = False
        # - 직전에 표시를 맞춘 인코더. 인코더가 바뀌면 허용 범위도 달라지므로 그때만 범위를 안내
        self._encoder: str | None = None
        # - 사용자가 입력 중인 글자. 프로그램이 표시를 다시 계산할 때 이 글자를 지우지 않도록 보관
        self._pending_text: str | None = None
        # - 입력을 시작한 시점의 화질 기준값. 그 뒤 화질 기준값이 바뀌면 입력 중인 글자는 낡은 값이라 버림
        self._draft_quality: float | None = None
        self._bitrate_spin.valueChanged.connect(self._on_bitrate_changed)
        self._bitrate_spin.edit.textEdited.connect(self._on_bitrate_text_edited)
        self._bitrate_spin.edit.editingFinished.connect(self._on_bitrate_edit_finished)
        # - 화살표, 휠, 키 증감은 kbps 단위가 아니라 화질 기준값 눈금(QUALITY_STEP)으로 움직임
        self._bitrate_spin.set_step_handler(self._on_step_requested)
        self._quality_spin.valueChanged.connect(self._on_quality_changed)

    @property
    def bitrate_spin(self) -> CustomIntegerSpinBox:
        """예상 출력 비트레이트 입력 위젯 반환"""
        return self._bitrate_spin

    def refresh(self) -> None:
        """현재 화질 기준값, 인코더와 목표 비트레이트로 허용 범위와 표시를 다시 맞춤

        - 인코더나 목표 비트레이트가 바뀌면 같은 화질 기준값이라도 출력 크기가 달라지므로 표시만 갱신
        - 목표 인코딩 방식이 바뀌어 허용 범위가 달라졌으면 새 범위를 안내해, 입력할 수 있는 값이 왜
          달라졌는지 알 수 있게 함
        """
        encoder = self._encoder_provider()
        base_target_kbps = self._base_target_provider()
        previous_encoder = self._encoder
        self._encoder = encoder
        self._sync_bitrate_display(self._quality_spin.value(), encoder, base_target_kbps)
        if previous_encoder is None or encoder == previous_encoder:
            self._set_notice("")
            return
        low, high = bitrate_range_for_encoder(encoder, base_target_kbps)
        self._set_notice(range_notice(low, high))

    def _set_notice(self, text: str) -> None:
        """인라인 보정 안내 문구를 바꿈(콜백이 없으면 아무것도 하지 않음)"""
        if self._notice_provider is not None:
            self._notice_provider(text)

    def _is_typing(self) -> bool:
        """사용자가 직접 입력했지만 아직 확정하지 않은 글자가 있는지 반환

        - 프로그램이 값을 다시 채우면 편집란이 확정 상태로 바뀌므로, 직접 입력 여부를 따로 기록해 둠
        """
        return self._bitrate_spin.edit.isModified() or self._pending_text is not None

    def _draft_is_stale(self, quality: float, low: int, high: int) -> bool:
        """입력 중인 글자가 입력 시작 뒤 바뀐 화질 기준값이나 새 허용 범위와 어긋나 낡았는지 반환"""
        if self._draft_quality is not None and abs(quality - self._draft_quality) > 1e-9:
            return True
        text = self._bitrate_spin.edit.text().strip()
        return text.isdigit() and not low <= int(text) <= high

    def _discard_draft(self) -> None:
        """입력 중이던 글자를 버려 다음 표시 갱신이 계산된 값으로 채우게 함"""
        self._pending_text = None
        self._draft_quality = None
        self._bitrate_spin.edit.setModified(False)

    def _sync_bitrate_display(
        self, quality: float, encoder: str | None, base_target_kbps: float
    ) -> None:
        """예상 출력 비트레이트 입력 값을 화질 기준값에 맞춰 채움(시그널 차단, 재진입 무시)

        - 사용자가 입력 중인 글자는 지우지 않고 허용 범위만 다시 잡으며, 그 글자는 입력이 확정될 때
          그 시점의 인코더와 목표 비트레이트 기준으로 화질 기준값에 반영됨
        - 입력 시작 뒤 화질 기준값이 바뀌었거나 새 허용 범위를 벗어난 글자는 낡은 값이라 버림
        """
        previous = self._syncing
        self._syncing = True
        try:
            low, high = bitrate_range_for_encoder(encoder, base_target_kbps)
            if self._is_typing() and self._draft_is_stale(quality, low, high):
                self._discard_draft()
            typing = self._is_typing()
            fill_expected_bitrate_range(
                self._bitrate_spin, encoder, base_target_kbps, keep_text=typing
            )
            if typing:
                return
            blocked = self._bitrate_spin.blockSignals(True)
            try:
                self._bitrate_spin.setValue(
                    display_kbps(quality, encoder, base_target_kbps)
                )
            finally:
                self._bitrate_spin.blockSignals(blocked)
        finally:
            self._syncing = previous

    def _on_quality_changed(self, quality: float) -> None:
        """화질 기준값 입력이 바뀌면 예상 출력 비트레이트 표시만 따라 갱신

        - 화질 기준값이 바뀌면 앞서 보여 준 보정 안내는 더 이상 그 값과 무관하므로 지움
        """
        if self._syncing:
            return
        self._sync_bitrate_display(
            quality, self._encoder_provider(), self._base_target_provider()
        )
        self._set_notice("")

    def _on_bitrate_text_edited(self, text: str) -> None:
        """직접 입력한 글자를 기록해 두어, 프로그램이 표시를 다시 채울 때 그 글자를 지우지 않게 함"""
        if self._pending_text is None:
            self._draft_quality = self._quality_spin.value()
        self._pending_text = text

    def _on_bitrate_edit_finished(self) -> None:
        """직접 입력이 끝나면 확정된 값을 화질 기준값에 반영(입력 중에는 연동을 미룸)

        - 입력란 글자는 스핀박스가 확정하면서 허용 범위로 자른 값으로 다시 쓰므로, 사용자가 실제로
          입력한 글자는 버리기 전에 따로 붙잡아 보정 안내에 씀
        """
        typed_text = self._pending_text
        self._discard_draft()
        self._apply_bitrate(self._bitrate_spin.value(), typed_text=typed_text)

    def _on_bitrate_changed(self, kbps: int) -> None:
        """예상 출력 비트레이트 값이 바뀌면 화질 기준값에 반영

        - 키보드로 입력하는 도중에는 자릿수마다 범위 보정과 표시 재작성이 일어나 입력을 방해하므로
          입력이 확정될 때까지 미룸
        - 입력 중인 글자가 허용 범위를 벗어나 스핀박스가 잘라 낸 결과는 입력이 확정될 때 안내와 함께
          반영해야 하므로 여기서는 건너뜀
        - 화살표, 휠, 키 증감은 위젯 값이 아니라 `_on_step_requested`가 화질 기준값 눈금으로 처리
        """
        if self._syncing:
            return
        if self._bitrate_spin.edit.isModified():
            return
        if self._pending_clamp() == kbps:
            return
        self._discard_draft()
        self._apply_bitrate(kbps)

    def _on_step_requested(self, steps: int) -> None:
        """예상 출력 비트레이트의 화살표, 휠, 키 증감을 화질 기준값 눈금으로 옮김

        - 비트레이트가 커지는 방향(양수 steps)이 고화질 방향(화질 기준값 감소)이므로 부호를 뒤집음
        - PageUp, PageDown의 배수는 스핀박스가 정한 steps에 그대로 실려 QUALITY_STEP 배수로 환산됨
        - 화질 기준값 한계에 닿으면 값이 그대로라 아무 일도 하지 않고 안내도 남기지 않음
        - 입력 중이던 글자는 증감 때와 같이 버리고 새 화질 기준값의 표시로 채움
        """
        if self._syncing:
            return
        self._discard_draft()
        encoder = self._encoder_provider()
        base_target_kbps = self._base_target_provider()
        current = self._quality_spin.value()
        quality = snap_quality(current - steps * QUALITY_STEP)
        if quality == current:
            self._sync_bitrate_display(current, encoder, base_target_kbps)
            return
        previous = self._syncing
        self._syncing = True
        try:
            self._quality_spin.setValue(quality)
        finally:
            self._syncing = previous
        self._sync_bitrate_display(self._quality_spin.value(), encoder, base_target_kbps)
        self._set_notice("")

    def _pending_clamp(self) -> int | None:
        """입력 중인 글자를 허용 범위로 자른 값 반환, 입력 중인 숫자가 없으면 None"""
        pending = self._pending_text
        if pending is None or not pending.strip().isdigit():
            return None
        value = int(pending.strip())
        return min(max(value, self._bitrate_spin.minimum()), self._bitrate_spin.maximum())

    def _apply_bitrate(self, kbps: int, *, typed_text: str | None = None) -> None:
        """예상 출력 비트레이트를 화질 기준값으로 환산해 눈금에 맞춰 확정하고 표시를 다시 맞춤

        - 화질 기준값 입력은 시그널을 막지 않아 저장 경로(행 값 변경 알림)를 그대로 태움
        - typed_text가 있으면 직접 입력 경로라, 입력값이 범위 밖이거나 눈금에 맞춰 조정되었을 때
          그 사실을 인라인 안내로 알림
        """
        if self._syncing:
            return
        encoder = self._encoder_provider()
        base_target_kbps = self._base_target_provider()
        quality = snap_quality(
            quality_for_expected_output_kbps(float(kbps), encoder, base_target_kbps)
        )
        previous = self._syncing
        self._syncing = True
        try:
            self._quality_spin.setValue(quality)
        finally:
            self._syncing = previous
        self._sync_bitrate_display(self._quality_spin.value(), encoder, base_target_kbps)
        self._set_notice(self._correction_notice(typed_text, encoder, base_target_kbps))

    def _correction_notice(
        self, typed_text: str | None, encoder: str | None, base_target_kbps: float
    ) -> str:
        """직접 입력값이 조정되었으면 그 사실을 알리는 문구 반환, 아니면 빈 문자열

        - 입력 글자가 숫자가 아니면 조정 여부를 따질 수 없으므로 안내하지 않음
        """
        if typed_text is None or not typed_text.strip().isdigit():
            return ""
        low, high = bitrate_range_for_encoder(encoder, base_target_kbps)
        shown = display_kbps(self._quality_spin.value(), encoder, base_target_kbps)
        return input_correction_notice(int(typed_text.strip()), low, high, shown)

"""화질 기준값 행과 예상 출력 비트레이트 행의 양방향 동기화 모듈

- 저장되는 값은 화질 기준값 하나이며, 예상 출력 비트레이트는 같은 값을 720p 30fps 기준 영상의
  kbps로 보여 주는 표시 값
- 환산 수학은 `src.core.quality_target`의 순수 함수를 그대로 쓰고 이 모듈은 표시와 눈금 맞춤만 담당
"""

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
# - 화질 기준값 행의 증감 단위(낮출수록 고화질)
QUALITY_STEP: float = 0.5
# - 예상 출력 비트레이트 증감 단위(kbps). 인코더 크기 보정이 큰 인코더는 화질 기준값 한 눈금이
#   이 단위보다 커서 역산 값이 현재 화질 기준값으로 되돌아감(증감 경로에서 한 눈금 보정으로 처리)
BITRATE_STEP_KBPS: int = 100


def bitrate_range_for_encoder(
    encoder: str | None, base_target_kbps: float = REFERENCE_OUTPUT_TARGET_KBPS
) -> tuple[int, int]:
    """화질 기준값 범위의 양 끝을 예상 출력 비트레이트(kbps) 범위로 환산

    - 화질 기준값이 낮을수록 고화질이라 비트레이트가 커지므로 최솟값은 상한(CQ_MAX)에서 나옴
    - base_target_kbps는 설정의 기준 목표 비트레이트이며, 환산 결과를 그 값에 비례해 키움
    """
    low = expected_output_kbps_for_quality(BASELINE_CQ_MAX, encoder, base_target_kbps)
    high = expected_output_kbps_for_quality(BASELINE_CQ_MIN, encoder, base_target_kbps)
    return (round(low), round(high))


def snap_quality(value: float) -> float:
    """화질 기준값을 설정 행 눈금(0.5)과 허용 범위에 맞춤"""
    stepped = round(value / QUALITY_STEP) * QUALITY_STEP
    return min(max(stepped, BASELINE_CQ_MIN), BASELINE_CQ_MAX)


def _display_kbps(
    quality: float, encoder: str | None, base_target_kbps: float
) -> int:
    """화질 기준값과 인코더에서 보여 줄 예상 출력 비트레이트(kbps) 정수"""
    low, high = bitrate_range_for_encoder(encoder, base_target_kbps)
    shown = round(expected_output_kbps_for_quality(quality, encoder, base_target_kbps))
    return min(max(shown, low), high)


def fill_expected_bitrate_range(
    spin: CustomIntegerSpinBox,
    encoder: str | None,
    base_target_kbps: float = REFERENCE_OUTPUT_TARGET_KBPS,
    *,
    keep_text: bool = False,
) -> None:
    """예상 출력 비트레이트 입력의 허용 범위를 인코더와 기준 목표 비트레이트에 맞춰 다시 잡음(시그널을 보내지 않음)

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
    - 사용자가 예상 출력 비트레이트를 바꾸면 화질 기준값을 0.5 눈금으로 맞춰 저장하고, 저장된 값으로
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
    ) -> None:
        self._quality_spin = quality_spin
        self._bitrate_spin = bitrate_spin
        self._encoder_provider = encoder_provider
        # - 기준 목표 비트레이트 공급자를 주지 않으면 모델의 기준 상수를 그대로 씀
        self._base_target_provider: Callable[[], float] = (
            base_target_provider
            if base_target_provider is not None
            else lambda: float(REFERENCE_OUTPUT_TARGET_KBPS)
        )
        self._syncing: bool = False
        # - 사용자가 입력 중인 글자. 프로그램이 표시를 다시 계산할 때 이 글자를 지우지 않도록 보관
        self._pending_text: str | None = None
        # - 입력을 시작한 시점의 화질 기준값. 그 뒤 화질 기준값이 바뀌면 입력 중인 글자는 낡은 값이라 버림
        self._draft_quality: float | None = None
        self._bitrate_spin.valueChanged.connect(self._on_bitrate_changed)
        self._bitrate_spin.edit.textEdited.connect(self._on_bitrate_text_edited)
        self._bitrate_spin.edit.editingFinished.connect(self._on_bitrate_edit_finished)
        self._quality_spin.valueChanged.connect(self._on_quality_changed)

    @property
    def bitrate_spin(self) -> CustomIntegerSpinBox:
        """예상 출력 비트레이트 입력 위젯 반환"""
        return self._bitrate_spin

    def refresh(self) -> None:
        """현재 화질 기준값, 인코더와 기준 목표 비트레이트로 허용 범위와 표시를 다시 맞춤

        - 인코더나 기준 목표 비트레이트가 바뀌면 같은 화질 기준값이라도 출력 크기가 달라지므로 표시만 갱신
        """
        self._sync_bitrate_display(
            self._quality_spin.value(), self._encoder_provider(), self._base_target_provider()
        )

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
          그 시점의 인코더와 기준 목표 비트레이트 기준으로 화질 기준값에 반영됨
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
                    _display_kbps(quality, encoder, base_target_kbps)
                )
            finally:
                self._bitrate_spin.blockSignals(blocked)
        finally:
            self._syncing = previous

    def _on_quality_changed(self, quality: float) -> None:
        """화질 기준값 입력이 바뀌면 예상 출력 비트레이트 표시만 따라 갱신"""
        if self._syncing:
            return
        self._sync_bitrate_display(
            quality, self._encoder_provider(), self._base_target_provider()
        )

    def _on_bitrate_text_edited(self, text: str) -> None:
        """직접 입력한 글자를 기록해 두어, 프로그램이 표시를 다시 채울 때 그 글자를 지우지 않게 함"""
        if self._pending_text is None:
            self._draft_quality = self._quality_spin.value()
        self._pending_text = text

    def _on_bitrate_edit_finished(self) -> None:
        """직접 입력이 끝나면 확정된 값을 화질 기준값에 반영(입력 중에는 연동을 미룸)"""
        self._discard_draft()
        self._apply_bitrate(self._bitrate_spin.value())

    def _on_bitrate_changed(self, kbps: int) -> None:
        """증감 버튼, 휠, 방향키로 바뀐 예상 출력 비트레이트를 화질 기준값에 반영

        - 키보드로 입력하는 도중에는 자릿수마다 범위 보정과 표시 재작성이 일어나 입력을 방해하므로
          입력이 확정될 때까지 미룸
        - 증감 조작은 입력란 글자를 스핀박스가 다시 쓰므로 그때는 입력 중이던 글자를 버리고 새 값으로 확정
        """
        if self._syncing:
            return
        if self._bitrate_spin.edit.isModified():
            return
        self._discard_draft()
        self._apply_bitrate(kbps, from_step=True)

    def _apply_bitrate(self, kbps: int, *, from_step: bool = False) -> None:
        """예상 출력 비트레이트를 화질 기준값으로 환산해 눈금에 맞춰 확정하고 표시를 다시 맞춤

        - 화질 기준값 입력은 시그널을 막지 않아 저장 경로(행 값 변경 알림)를 그대로 태움
        - from_step이면 증감 경로라, 역산 화질이 현재 값으로 스냅될 때 kbps 변화 방향으로 한 눈금 옮김.
          인코더 크기 보정이 큰 인코더는 한 눈금의 kbps 폭이 증감 단위보다 커서 이 보정이 없으면
          화살표, 휠, 방향키가 값을 움직이지 못함
        """
        if self._syncing:
            return
        encoder = self._encoder_provider()
        base_target_kbps = self._base_target_provider()
        current = self._quality_spin.value()
        quality = snap_quality(
            quality_for_expected_output_kbps(float(kbps), encoder, base_target_kbps)
        )
        if from_step and quality == current:
            direction = (
                self._direction_for_step(kbps, current, encoder, base_target_kbps)
            )
            quality = snap_quality(current + direction * QUALITY_STEP)
        previous = self._syncing
        self._syncing = True
        try:
            self._quality_spin.setValue(quality)
        finally:
            self._syncing = previous
        self._sync_bitrate_display(self._quality_spin.value(), encoder, base_target_kbps)

    def _direction_for_step(
        self, kbps: int, quality: float, encoder: str | None, base_target_kbps: float
    ) -> int:
        """증감 조작의 화질 기준값 이동 방향(+1/-1) 반환

        - 표시 값이 증감 전 값과 같으면 증감이 일어나지 않은 것이므로 움직이지 않음
        - 비트레이트가 커졌으면 고화질 방향(화질 기준값 감소)이므로 -1
        """
        current_display = _display_kbps(quality, encoder, base_target_kbps)
        if kbps == current_display:
            return 0
        return -1 if kbps > current_display else 1

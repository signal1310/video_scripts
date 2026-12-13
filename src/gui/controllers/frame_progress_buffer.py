"""단계 진행 이벤트를 묶음 주기마다 한 번만 반영하는 타이머 보조

- 단계 이벤트는 영상 하나에 여러 번 도착하므로 매번 하단 위젯을 다시 배치하면 화면이 끊김
- 묶는 동안에는 마지막 값만 남기고, 더 새로운 진행 값이나 종료가 오면 대기 값을 버려 낡은 표시가 남지 않게 함
- 개발자 모드의 단계 소요 측정은 같은 단계 이벤트를 받아 쓰므로 여기서 함께 기록(개발자 모드가 아니면 남기지 않음)
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from PyQt6 import sip
from PyQt6.QtCore import QTimer

from src.core.analysis.frame_analysis_runner import STAGE_SCAN, STAGE_SSIM, STAGE_VMAF
from src.core.diagnostics.timings import StageClock
from src.gui.diagnostics_qt import running_developer_mode

TIMINGS_LOGGER_NAME: str = "src.diagnostics.timings"

# - 영상 한 개 안에서 각 세부 단계가 차지하는 진행 구간(0~1). VMAF까지 모두 0.98에서 끝나고 나머지는 단계 전환 여유
SCAN_SPAN_FULL: tuple[float, float] = (0.0, 0.15)
SSIM_SPAN_FULL: tuple[float, float] = (0.15, 0.60)
VMAF_SPAN_FULL: tuple[float, float] = (0.60, 0.98)
SCAN_SPAN_CROP_ONLY: tuple[float, float] = (0.0, 0.98)
# - 영상 완료 수가 늘기 전까지 소수 진행이 1.0에 닿지 않도록 두는 상한 오프셋
SUBSTAGE_MAX_OFFSET: float = 0.99
# - 단계 구간이 없는(알 수 없는) 단계에서 쓰는 진행 위치
UNKNOWN_STAGE_SPAN: tuple[float, float] = (0.0, 0.0)


def frame_analysis_stage_text(stage: str, done: int, total: int) -> str:
    """세부 단계 코드를 하단 표시 문구로 변환(docs/terminology/frame_analysis.md 3절)"""
    if stage == STAGE_SCAN:
        return "여백 확인"
    if stage == STAGE_SSIM:
        return f"축소 후보 선별 ({done}/{total})"
    if stage == STAGE_VMAF:
        return f"VMAF 정밀 확인 ({done}/{total})"
    return ""


@dataclass(frozen=True, slots=True)
class StageProgress:
    """단계 이벤트 하나의 완료 수, 전체 수, 파일 이름, 단계 이름, 단계 진행, 단계 전체 수"""

    completed: int
    total: int
    filename: str
    stage: str
    stage_done: int
    stage_total: int


def _stage_span(stage: str, crop_only: bool) -> tuple[float, float]:
    """단계 이름의 진행 구간, 감지 전용 실행은 스캔이 영상 전체를 차지"""
    if crop_only:
        return SCAN_SPAN_CROP_ONLY if stage == STAGE_SCAN else UNKNOWN_STAGE_SPAN
    if stage == STAGE_SCAN:
        return SCAN_SPAN_FULL
    if stage == STAGE_SSIM:
        return SSIM_SPAN_FULL
    if stage == STAGE_VMAF:
        return VMAF_SPAN_FULL
    return UNKNOWN_STAGE_SPAN


def substage_fraction(stage: str, stage_done: int, stage_total: int, *, crop_only: bool = False) -> float:
    """영상 한 개 안에서 세부 단계 진행이 차지하는 완료 비율(0~1)

    - 단계 구간 사이를 `stage_done / stage_total`로 선형 보간
    - 아직 완료 수를 모르는 단계(전체 0)는 구간 시작에 머묾
    """
    start, end = _stage_span(stage, crop_only)
    if end <= start or stage_total <= 0:
        return start if end > start else 0.0
    ratio = min(max(stage_done / stage_total, 0.0), 1.0)
    return start + (end - start) * ratio


class SubstageTracker:
    """세부 단계 진행을 영상 완료 수에 얹은 소수 진행으로 누적

    - 영상 하나 안에서는 뒤로 가지 않고, 완료 수가 늘거나 새 배치가 시작되면 새 기준으로 다시 시작
    """

    def __init__(self) -> None:
        self._completed: int = -1
        self._total: int = 0
        self._effective: float = 0.0

    @property
    def effective(self) -> float:
        """마지막으로 계산한 소수 진행"""
        return self._effective

    def reset(self) -> None:
        """새 배치 시작 시 기준을 지움"""
        self._completed = -1
        self._total = 0
        self._effective = 0.0

    def advance(
        self,
        completed: int,
        total: int,
        stage: str,
        stage_done: int,
        stage_total: int,
        *,
        crop_only: bool = False,
    ) -> float:
        """완료 수와 세부 단계 진행으로 소수 진행을 계산(영상 안에서는 단조 증가)"""
        if completed != self._completed or total != self._total:
            # - 이미 지난 영상의 세부 단계가 늦게 도착해도 진행을 되돌리지 않음
            if completed < self._completed and total == self._total:
                return self._effective
            self._completed = completed
            self._total = total
            self._effective = float(completed)
        offset = substage_fraction(stage, stage_done, stage_total, crop_only=crop_only)
        upper = min(completed + SUBSTAGE_MAX_OFFSET, float(total)) if total > 0 else completed + SUBSTAGE_MAX_OFFSET
        computed = min(max(completed + offset, float(completed)), upper)
        self._effective = max(self._effective, computed)
        return self._effective


class FrameProgressBuffer:
    """마지막 단계 진행 값을 묶음 주기마다 한 번만 싱크로 넘기는 단발 타이머"""

    def __init__(self, sink: Callable[[StageProgress], None], interval_ms: int) -> None:
        self._sink = sink
        self._pending: StageProgress | None = None
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.flush)
        self._stage_clock = StageClock(
            logger=logging.getLogger(TIMINGS_LOGGER_NAME), enabled=running_developer_mode
        )

    @property
    def pending(self) -> StageProgress | None:
        """아직 반영하지 않고 묶어 둔 값, 없으면 None"""
        return self._pending

    @property
    def interval_ms(self) -> int:
        """묶음 주기"""
        return self._timer.interval()

    def is_bundling(self) -> bool:
        """묶음 타이머가 돌고 있는지 여부"""
        return self._timer.isActive()

    def submit(self, progress: StageProgress) -> None:
        """마지막 값을 기억하고, 타이머가 돌고 있으면 다시 걸지 않아 주기를 지킴"""
        self._pending = progress
        self._stage_clock.observe(progress.stage)
        if not self._timer.isActive():
            self._timer.start()

    def flush(self) -> None:
        """묶어 둔 값이 있으면 싱크로 넘기고 비움"""
        pending = self._pending
        if pending is None:
            return
        self._timer.stop()
        self._pending = None
        self._sink(pending)

    def drop(self) -> None:
        """묶어 둔 값을 버려 더 새로운 진행 값이 덮이지 않게 함"""
        if not sip.isdeleted(self._timer):
            self._timer.stop()
        self._pending = None
        self._stage_clock.finish()


__all__ = ["FrameProgressBuffer", "StageProgress", "SubstageTracker", "substage_fraction"]

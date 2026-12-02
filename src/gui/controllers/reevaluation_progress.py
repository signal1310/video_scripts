"""캐시 재평가 진행을 상단 카드 배지와 하단 진행 표시에 반영하는 모듈"""

import time
from typing import TYPE_CHECKING

from src.core.eta import (
    FULL_PERCENT,
    Clock,
    ProgressEstimator,
    ProgressRange,
    format_progress_tooltip,
    format_remaining,
    scale_progress,
)

if TYPE_CHECKING:
    from src.gui.widgets.bento_dashboard import BentoDashboard
    from src.gui.widgets.footer_bar import FooterBar

# - 재계산은 별도 앞 단계가 없어 진행 막대 전체(0..100%)를 씀
REEVALUATION_RANGE: ProgressRange = (0, FULL_PERCENT)


class ReevaluationProgress:
    """캐시 재평가 진행을 상단 카드 배지와 하단 진행 표시에 반영

    - 시작 시 카드 4개를 재계산 중 표시로 바꾸고, 진행마다 퍼센트와 남은 시간을 계산해 하단에 그림
    - 완료(또는 취소, 실패) 시 카드 배지를 숨기고 하단 재계산 진행 표시를 지움
    - 같은 위젯을 일반 작업 진행 막대가 쓰는 중이면 FooterBar가 그 표시를 덮지 않음
    """

    def __init__(
        self,
        dashboard: "BentoDashboard",
        footer_bar: "FooterBar",
        clock: Clock = time.monotonic,
    ) -> None:
        self._dashboard = dashboard
        self._footer_bar = footer_bar
        self._estimator = ProgressEstimator(clock)
        self._last_pct: int = 0

    def start(self) -> None:
        """재계산 시작 상태를 카드와 하단 진행 표시에 반영

        - 이미 진행 중인 막대가 있으면 그 퍼센트에서 이어 그려 슬라이더를 다시 움직여도 0%로 되돌아가지 않게 함
        """
        self._estimator.start()
        self._last_pct = self._footer_bar.active_reevaluation_percent()
        self._dashboard.set_reevaluating(True)
        self._footer_bar.set_reevaluation_progress(self._last_pct, format_remaining(None), "")

    def update(self, done: int, total: int) -> None:
        """진행 퍼센트와 남은 시간, 툴팁을 계산해 하단 진행 표시를 갱신(막대는 뒤로 가지 않음)"""
        pct = max(scale_progress(done, total, REEVALUATION_RANGE), self._last_pct)
        self._last_pct = pct
        estimate = self._estimator.estimate(done, total)
        tooltip = format_progress_tooltip(estimate)
        self._footer_bar.set_reevaluation_progress(
            pct, format_remaining(estimate.remaining_sec), tooltip
        )

    def finish(self) -> None:
        """카드 배지와 하단 재계산 진행 표시를 원래 상태로 되돌림"""
        self._dashboard.set_reevaluating(False)
        self._footer_bar.clear_reevaluation_progress()

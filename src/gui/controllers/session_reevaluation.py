"""요청별 캐시 재평가 제출과 그 진행 표시를 묶는 모듈"""

import threading
import time
from collections.abc import Callable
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
from src.core.models import SummaryReport

if TYPE_CHECKING:
    from src.gui.controllers.report_evaluator import ReportEvaluator
    from src.gui.widgets.bento_dashboard import BentoDashboard
    from src.gui.widgets.footer_bar import FooterBar
    from src.service.session import ClassifierSession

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


class CachedReevaluation:
    """메모리 캐시 재평가 요청 한 건의 취소, 진행 표시, 결과/완료 콜백

    - 제출 시점의 분류기를 붙들어 작업을 만들고, 대체되거나 창이 닫히면 취소 이벤트로 중단
    - dashboard와 footer_bar가 모두 있을 때만 진행 객체를 만들어 재계산 시작/진행/완료를 표시
    - 진행은 평가기가 최신 요청의 것만 GUI 스레드로 전달하므로, 대체된 요청의 진행 보고는 표시에 닿지 않음
    """

    def __init__(
        self,
        classifier: "ClassifierSession | None",
        on_report: Callable[[SummaryReport], None],
        on_done: Callable[[], None],
        *,
        dashboard: "BentoDashboard | None" = None,
        footer_bar: "FooterBar | None" = None,
    ) -> None:
        self._classifier = classifier
        self._on_report = on_report
        self._on_done = on_done
        self._cancel_event = threading.Event()
        self._progress = (
            ReevaluationProgress(dashboard, footer_bar)
            if dashboard is not None and footer_bar is not None
            else None
        )

    def submit(self, evaluator: "ReportEvaluator") -> ReevaluationProgress | None:
        """평가기에 요청을 제출하고, 캐시가 없어 작업을 만들지 못했으면 바로 완료를 통보

        - 반환값은 요청의 진행 객체이며, 시작하지 못했거나 위젯이 하나라도 없으면 None
        """
        started = evaluator.submit_with_progress(
            self._build_job,
            self._apply,
            cancel_event=self._cancel_event,
            on_progress=self._progress.update if self._progress is not None else None,
            on_dropped=self._drop,
            on_start=self._progress.start if self._progress is not None else None,
        )
        if not started:
            self._on_done()
            return None
        return self._progress

    def _build_job(
        self, report_progress: Callable[[int, int], None]
    ) -> Callable[[], SummaryReport] | None:
        """제출 시점의 분류기로 캐시 재평가 작업을 만들고, 분류기가 없으면 None"""
        if self._classifier is None:
            return None
        return self._classifier.cached_report_job(self._cancel_event, report_progress)

    def _apply(self, report: SummaryReport) -> None:
        """진행 표시를 먼저 되돌린 뒤 결과를 적용하고 완료를 통보"""
        if self._progress is not None:
            self._progress.finish()
        self._on_report(report)
        self._on_done()

    def _drop(self) -> None:
        """결과 없이 끝난 요청의 진행 표시만 되돌림(완료는 통보하지 않음)"""
        if self._progress is not None:
            self._progress.finish()

"""화질 분석 실행별 진행 표시와 실시간 결과 묶음 반영을 맡는 협력 객체

- 진행 추정, 세부 단계 소수 진행, 결과 묶음 타이머와 단계 묶음 버퍼를 함께 소유
- 컨트롤러는 현재 실행 여부 콜백과 결과 반영 콜백만 넘기고 실행 수명과 표 상태를 조율
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence

from PyQt6 import sip
from PyQt6.QtCore import QTimer

from src.core.analysis.frame_analysis_runner import FrameAnalysisResult
from src.core.eta import ProgressEstimator, format_remaining
from src.gui.controllers.frame_analysis_events import FRAME_ANALYSIS_LABEL
from src.gui.controllers.frame_analysis_worker import FrameAnalysisWorker
from src.gui.controllers.frame_cache_loader import FRAME_ANALYSIS_WORK_DIR
from src.gui.controllers.frame_progress_buffer import (
    FrameProgressBuffer,
    StageProgress,
    SubstageTracker,
    frame_analysis_stage_text,
)
from src.gui.table.frame_analysis_columns import result_summary_text
from src.gui.widgets.footer_bar import FooterBar
from src.service.frame_analysis.frame_analysis_service import FrameAnalysisRequest

CROP_SCAN_LABEL: str = "여백 감지"
# - 감지 전용 실행은 영상이 3개 이상일 때만 남은 시간을 표시(짧은 실행에서 오차가 큼)
CROP_SCAN_REMAINING_MIN_TOTAL: int = 3
# - 영상별 결과 줄을 표에 반영하는 간격. 도착하는 대로 한 줄씩 그리지 않도록 묶어서 처리
FRAME_ANALYSIS_FLUSH_MS: int = 300


class FrameAnalysisProgressPresenter:
    """화질 분석 실행별 진행 표시, 결과 묶음, 단계 진행 묶음을 조율하는 협력 객체"""

    def __init__(
        self,
        footer: FooterBar,
        is_current_run: Callable[[int | None], bool],
        show_partial: Callable[[Mapping[str, FrameAnalysisResult]], None],
        logger: logging.Logger,
    ) -> None:
        self._footer = footer
        self._is_current_run = is_current_run
        self._show_partial = show_partial
        self._logger = logger
        self._crop_only: bool = False
        self._active_run_token: int | None = None
        self._estimator: ProgressEstimator = ProgressEstimator()
        # - 영상 하나 안의 세부 단계 진행을 영상 완료 수에 얹은 소수 진행으로 누적
        self._fractions = SubstageTracker()
        self._current_completed: int = 0
        self._current_total: int = 0
        self._current_filename: str = ""
        # - 실시간 표 갱신용 대기 결과와 짧은 묶음 타이머. 타이머가 살아 있으면 다시 걸지 않아 주기를 지킴
        self._pending_results: dict[str, FrameAnalysisResult] = {}
        self._pending_results_token: int | None = None
        self._stage_run_token: int | None = None
        self._flush_timer = QTimer()
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(FRAME_ANALYSIS_FLUSH_MS)
        self._flush_timer.timeout.connect(self._flush_frame_results)
        # - 단계 이벤트는 영상 하나에 여러 번 오므로 마지막 값만 묶어 두었다가 같은 주기로 반영
        self._stage_buffer = FrameProgressBuffer(self._apply_stage_progress, FRAME_ANALYSIS_FLUSH_MS)

    def start(
        self,
        worker: FrameAnalysisWorker,
        requests: Sequence[FrameAnalysisRequest],
        *,
        run_token: int,
        crop_only: bool,
    ) -> None:
        """새 실행의 진행 상태를 초기화하고 첫 진행 표시와 진행, 단계 신호를 연결

        - 신호 콜백에 지금 실행 세대 토큰을 묶어 이전 실행의 늦은 이벤트를 거름
        """
        self._crop_only = crop_only
        self._active_run_token = run_token
        worker.progress.connect(
            lambda completed, total, filename, result, token=run_token: self._on_progress(
                completed, total, filename, result, run_token=token
            )
        )
        worker.stage_progress.connect(
            lambda completed, total, filename, stage, stage_done, stage_total, token=run_token: self._on_stage(
                completed,
                total,
                filename,
                stage,
                stage_done,
                stage_total,
                run_token=token,
            )
        )
        self._estimator = ProgressEstimator()
        self._current_completed = 0
        self._current_total = len(requests)
        self._current_filename = requests[0].filename
        self._fractions.reset()
        self._discard_pending_results()
        self._stage_run_token = None
        self._footer.set_frame_analysis_progress(
            0,
            len(requests),
            requests[0].filename,
            work_dir=FRAME_ANALYSIS_WORK_DIR,
            crop_only=crop_only,
        )

    def discard(self) -> None:
        """이전 실행의 대기 결과와 단계 묶음, 묶음 타이머를 버림"""
        self._discard_pending_results()
        self._stage_buffer.drop()
        self._stage_run_token = None

    def finish(self, *, log: bool = True, run_token: int | None = None) -> None:
        """실행 종료 직전에 묶여 있던 단계 표시를 버리고 남은 결과를 모두 반영

        - 오류로 끝난 실행은 표에만 반영하고 영상별 결과 줄은 남기지 않음
        """
        self._stage_buffer.drop()
        self._stage_run_token = None
        self._flush_on_stop(log=log, run_token=run_token)
        self._crop_only = False

    def _discard_pending_results(self) -> None:
        """대기 중인 영상 결과와 묶음 타이머를 비움"""
        if not sip.isdeleted(self._flush_timer):
            self._flush_timer.stop()
        self._pending_results = {}
        self._pending_results_token = None

    def _on_progress(
        self,
        completed: int,
        total: int,
        filename: str,
        result: FrameAnalysisResult | None = None,
        *,
        run_token: int | None = None,
    ) -> None:
        if not self._is_current_run(run_token):
            return
        self._current_completed = completed
        self._current_total = total
        self._current_filename = filename
        # - 묶여 있던 단계 표시는 지금 값보다 오래되었으므로 버려 새 진행 값을 덮지 않게 함
        self._stage_buffer.drop()
        self._stage_run_token = None
        # - 영상 완료가 기준을 넘기면 세부 단계 누적을 새 영상 기준으로 되돌림
        effective = self._fractions.advance(completed, total, "", 0, 0)
        if result is not None:
            self._pending_results[filename] = result
            self._pending_results_token = (
                run_token if run_token is not None else (self._active_run_token or None)
            )
            # - 묶음 타이머가 도는 중이면 다시 걸지 않아 갱신 주기가 늘어나지 않게 함
            if not self._flush_timer.isActive():
                self._flush_timer.start()
        self._show_progress(completed, total, filename, "", effective, run_token=run_token)

    def _show_progress(
        self,
        completed: int,
        total: int,
        filename: str,
        detail: str,
        effective: float,
        *,
        run_token: int | None = None,
    ) -> None:
        """하단 진행 표시를 갱신, 감지 전용 실행은 세부 단계 문구를 붙이지 않음

        - effective는 세부 단계를 반영한 소수 진행. 진행 막대 위치와 남은 시간이 영상 안에서도 갱신됨
        """
        if not self._is_current_run(run_token):
            return
        self._footer.set_frame_analysis_progress(
            completed,
            total,
            filename,
            detail="" if self._crop_only else detail,
            remaining=self._remaining_text(effective, total),
            work_dir=FRAME_ANALYSIS_WORK_DIR,
            crop_only=self._crop_only,
            effective_completed=effective,
        )

    def _flush_frame_results(
        self, *, log: bool = True, run_token: int | None = None
    ) -> None:
        """대기 중인 화질 분석 결과를 표에 반영하고, 요청 시 도착분의 영상별 결과 줄을 기록"""
        pending = self._pending_results
        if not pending:
            return
        token = run_token if run_token is not None else self._pending_results_token
        if not self._is_current_run(token):
            self._discard_pending_results()
            return
        if not sip.isdeleted(self._flush_timer):
            self._flush_timer.stop()
        self._pending_results = {}
        self._pending_results_token = None
        self._show_partial(pending)
        if log:
            self._log_result_lines(pending)

    def _log_result_lines(self, results: Mapping[str, FrameAnalysisResult]) -> None:
        """도착한 영상별 결과를 실행 종류(여백 감지/화질 분석)별 이름으로 작업 기록에 남김"""
        label = CROP_SCAN_LABEL if self._crop_only else FRAME_ANALYSIS_LABEL
        for filename, result in results.items():
            self._logger.info("%s 결과: %s, %s", label, filename, result_summary_text(result))

    def _flush_on_stop(self, *, log: bool = True, run_token: int | None = None) -> None:
        """실행 종료 직전에 묶음 타이머를 멈추고 남은 결과를 모두 반영

        - 오류로 끝난 실행은 표에만 반영하고 영상별 결과 줄은 남기지 않음
        """
        if not sip.isdeleted(self._flush_timer):
            self._flush_timer.stop()
        self._flush_frame_results(log=log, run_token=run_token)

    def _on_stage(
        self,
        completed: int,
        total: int,
        filename: str,
        stage: str,
        stage_done: int,
        stage_total: int,
        *,
        run_token: int | None = None,
    ) -> None:
        if not self._is_current_run(run_token):
            return
        # - 세부 단계 이벤트는 영상 완료 수를 담지 않으므로 마지막 진행 값을 유지
        if total <= 0:
            completed = self._current_completed
            total = self._current_total
            filename = filename or self._current_filename
        self._stage_run_token = run_token
        self._stage_buffer.submit(StageProgress(completed, total, filename or "", stage, stage_done, stage_total))

    def _apply_stage_progress(self, progress: StageProgress) -> None:
        """묶여 있던 단계 진행 값을 하단 표시에 반영

        - 세부 단계 진행을 소수 완료로 환산해 진행 막대 위치와 남은 시간이 영상 안에서도 갱신됨
        """
        if not self._is_current_run(self._stage_run_token):
            return
        text = frame_analysis_stage_text(progress.stage, progress.stage_done, progress.stage_total)
        effective = self._fractions.advance(
            progress.completed,
            progress.total,
            progress.stage,
            progress.stage_done,
            progress.stage_total,
            crop_only=self._crop_only,
        )
        self._show_progress(
            progress.completed,
            progress.total,
            progress.filename,
            text,
            effective,
            run_token=self._stage_run_token,
        )

    def _remaining_text(self, completed: float, total: int) -> str:
        """완료 수 기준 예상 남은 시간 문구. 추정 전이거나 감지 전용 실행의 대상이 적으면 빈 문자열"""
        if self._crop_only and total < CROP_SCAN_REMAINING_MIN_TOTAL:
            return ""
        remaining = self._estimator.estimate(completed, total).remaining_sec
        return format_remaining(remaining) if remaining is not None else ""

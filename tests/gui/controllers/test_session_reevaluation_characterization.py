"""캐시 재평가 요청이 콜백 순서, 퍼센트 유지, 위젯 누락, 종료 횟수를 지키는지 고정하는 특성화 테스트"""

import os
import tempfile
import unittest
from collections.abc import Callable
from typing import cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.models import SummaryReport
from src.gui.controllers.report_evaluator import ReportEvaluator
from src.gui.controllers.session_reevaluation import CachedReevaluation
from src.gui.widgets.bento_dashboard import BentoDashboard
from src.gui.widgets.footer_bar import FooterBar
from src.service.session import ClassifierSession
from tests._factories import make_report
from tests._gui_helpers import GuiTestCase, isolate_app_state

_APP = QApplication.instance() or QApplication([])

_ProgressCallback = Callable[[int, int], None]
_BuildJob = Callable[[_ProgressCallback], Callable[[], SummaryReport] | None]


class _RecordedRequest:
    """재평가 평가기가 받은 한 요청의 작업 생성기와 콜백 묶음"""

    def __init__(
        self,
        build_job: _BuildJob,
        on_done: Callable[[SummaryReport], None],
        *,
        cancel_event: object,
        on_progress: Callable[[int, int], None] | None,
        on_dropped: Callable[[], None] | None,
        on_start: Callable[[], None] | None,
    ) -> None:
        self.build_job = build_job
        self.on_done = on_done
        self.cancel_event = cancel_event
        self.on_progress = on_progress
        self.on_dropped = on_dropped
        self.on_start = on_start


class _RecordingEvaluator:
    """제출 인자를 순서대로 보관하고 시작 여부만 돌려주는 평가기 대역"""

    def __init__(self, started: bool = True) -> None:
        self.started = started
        self.requests: list[_RecordedRequest] = []

    def submit_with_progress(
        self,
        build_job: _BuildJob,
        on_done: Callable[[SummaryReport], None],
        *,
        cancel_event: object = None,
        on_progress: Callable[[int, int], None] | None = None,
        on_dropped: Callable[[], None] | None = None,
        on_start: Callable[[], None] | None = None,
    ) -> bool:
        """요청을 기록하고 시작이 확정된 경우에만 on_start를 부름"""
        self.requests.append(
            _RecordedRequest(
                build_job,
                on_done,
                cancel_event=cancel_event,
                on_progress=on_progress,
                on_dropped=on_dropped,
                on_start=on_start,
            )
        )
        if self.started and on_start is not None:
            on_start()
        return self.started


class _ReevaluationCase(GuiTestCase):
    """임시 설정/DB와 실제 진행 위젯을 쓰는 재평가 요청 테스트 기반"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        isolate_app_state(self, tmp.name)
        self.dashboard = BentoDashboard()
        self.addCleanup(self.dashboard.deleteLater)
        self.footer_bar = FooterBar()
        self.addCleanup(self.footer_bar.deleteLater)
        self.report = make_report([])
        self.classifier = mock.Mock()
        self.classifier.cached_report_job.return_value = lambda: self.report

    def _submit(
        self, evaluator: _RecordingEvaluator, applied: list[SummaryReport], done: list[bool]
    ) -> object:
        """진행 위젯 두 개를 넘겨 재평가 요청을 제출"""
        return self._request(applied, done).submit(cast("ReportEvaluator", evaluator))

    def _request(
        self,
        applied: list[SummaryReport],
        done: list[bool],
    ) -> CachedReevaluation:
        """제출 시점의 분류기와 진행 위젯 두 개로 요청 객체를 만듦"""
        return CachedReevaluation(
            cast("ClassifierSession", self.classifier),
            applied.append,
            lambda: done.append(True),
            dashboard=self.dashboard,
            footer_bar=self.footer_bar,
        )


class SubmitOrderTests(_ReevaluationCase):
    """성공 요청이 진행 정리, 결과 적용, 완료 통보 순으로 이어지는지 검증"""

    def test_finish_runs_before_report_and_done(self) -> None:
        """결과 콜백 시점에 이미 배지와 하단 표시가 꺼져 있고 완료는 마지막인지 검증

        - 순서가 바뀌어 결과 적용이 진행 정리보다 먼저 오면 남은 배지 위에 새 화면이 그려짐
        """
        evaluator = _RecordingEvaluator()
        trace: list[str] = []

        def applied(_report: SummaryReport) -> None:
            self.assertFalse(self.dashboard.card_files.reevaluating)
            self.assertEqual(self.footer_bar.lbl_status.text(), "")
            trace.append("report")

        def done() -> None:
            self.assertEqual(trace, ["report"])
            trace.append("done")

        progress = CachedReevaluation(
            cast("ClassifierSession", self.classifier),
            applied,
            done,
            dashboard=self.dashboard,
            footer_bar=self.footer_bar,
        ).submit(cast("ReportEvaluator", evaluator))

        self.assertIsNotNone(progress)
        request = evaluator.requests[0]
        assert request.on_progress is not None
        request.on_progress(1, 4)
        self.assertEqual(self.footer_bar.progress_bar.value(), 25)
        request.on_done(self.report)
        self.assertEqual(trace, ["report", "done"])

    def test_each_request_gets_its_own_cancel_event(self) -> None:
        """연속 제출이 취소 이벤트를 재사용하지 않고 요청마다 새로 만드는지 검증

        - 이벤트를 재사용하면 앞 요청을 취소할 때 새 요청까지 취소됨
        """
        evaluator = _RecordingEvaluator()
        applied: list[SummaryReport] = []
        done: list[bool] = []

        self._submit(evaluator, applied, done)
        self._submit(evaluator, applied, done)

        self.assertEqual(len(evaluator.requests), 2)
        self.assertIsNot(
            evaluator.requests[0].cancel_event, evaluator.requests[1].cancel_event
        )


class ProgressContinuityTests(_ReevaluationCase):
    """진행 중 새 요청이 하단 퍼센트를 0으로 되돌리지 않는지 검증"""

    def test_second_request_starts_from_the_current_footer_percent(self) -> None:
        """앞 요청이 60%를 그린 뒤 새 요청이 그 값에서 이어 시작하는지 검증"""
        evaluator = _RecordingEvaluator()
        applied: list[SummaryReport] = []
        done: list[bool] = []

        self._submit(evaluator, applied, done)
        first = evaluator.requests[0]
        assert first.on_progress is not None
        first.on_progress(6, 10)
        self.assertEqual(self.footer_bar.progress_bar.value(), 60)

        self._submit(evaluator, applied, done)

        second = evaluator.requests[1]
        assert second.on_progress is not None
        self.assertEqual(self.footer_bar.progress_bar.value(), 60)
        second.on_progress(2, 10)
        self.assertEqual(self.footer_bar.progress_bar.value(), 60)
        second.on_progress(8, 10)
        self.assertEqual(self.footer_bar.progress_bar.value(), 80)


class ProgressWidgetRequirementTests(_ReevaluationCase):
    """진행 위젯 두 개가 모두 있을 때만 진행 객체를 만드는지 검증"""

    def test_one_missing_widget_disables_progress_but_still_submits(self) -> None:
        """배지나 하단 표시 중 하나만 넘기면 진행 콜백 없이 제출하고 완료를 부르는지 검증"""
        self._assert_single_widget(dashboard_only=True)
        self._assert_single_widget(dashboard_only=False)

    def _assert_single_widget(self, *, dashboard_only: bool) -> None:
        """위젯 하나만 넘긴 제출의 진행 콜백 부재와 완료 전달을 확인"""
        with self.subTest(dashboard_only=dashboard_only):
            evaluator = _RecordingEvaluator()
            applied: list[SummaryReport] = []
            done: list[bool] = []
            if dashboard_only:
                progress = CachedReevaluation(
                    cast("ClassifierSession", self.classifier),
                    applied.append,
                    lambda: done.append(True),
                    dashboard=self.dashboard,
                ).submit(cast("ReportEvaluator", evaluator))
            else:
                progress = CachedReevaluation(
                    cast("ClassifierSession", self.classifier),
                    applied.append,
                    lambda: done.append(True),
                    footer_bar=self.footer_bar,
                ).submit(cast("ReportEvaluator", evaluator))

            self.assertIsNone(progress)
            request = evaluator.requests[-1]
            self.assertIsNone(request.on_progress)
            self.assertIsNone(request.on_start)
            assert request.on_dropped is not None
            request.on_dropped()
            request.on_done(self.report)
            self.assertEqual(applied, [self.report])
            self.assertEqual(done, [True])


class CallbackCountTests(_ReevaluationCase):
    """성공, 드롭, 미시작 요청의 결과/완료 콜백 횟수를 고정"""

    def test_success_calls_report_and_done_once(self) -> None:
        """성공 요청은 결과와 완료를 각각 한 번 부르는지 검증"""
        evaluator = _RecordingEvaluator()
        applied: list[SummaryReport] = []
        done: list[bool] = []

        self._submit(evaluator, applied, done)
        evaluator.requests[0].on_done(self.report)

        self.assertEqual(applied, [self.report])
        self.assertEqual(done, [True])

    def test_drop_finishes_progress_without_report_or_done(self) -> None:
        """드롭 통보는 진행 표시만 되돌리고 결과와 완료를 부르지 않는지 검증"""
        evaluator = _RecordingEvaluator()
        applied: list[SummaryReport] = []
        done: list[bool] = []

        self._submit(evaluator, applied, done)
        request = evaluator.requests[0]
        assert request.on_dropped is not None
        request.on_dropped()

        self.assertFalse(self.dashboard.card_files.reevaluating)
        self.assertEqual(self.footer_bar.lbl_status.text(), "")
        self.assertEqual(applied, [])
        self.assertEqual(done, [])

    def test_not_started_calls_done_once_and_never_reports(self) -> None:
        """평가기가 시작하지 않았다고 하면 완료만 한 번 부르고 진행을 켜지 않는지 검증"""
        evaluator = _RecordingEvaluator(started=False)
        applied: list[SummaryReport] = []
        done: list[bool] = []

        progress = self._submit(evaluator, applied, done)

        self.assertIsNone(progress)
        self.assertEqual(applied, [])
        self.assertEqual(done, [True])
        self.assertIsNotNone(evaluator.requests[0].on_start)
        self.assertFalse(self.dashboard.card_files.reevaluating)
        self.assertEqual(self.footer_bar.lbl_status.text(), "")


if __name__ == "__main__":
    unittest.main()

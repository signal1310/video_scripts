"""캐시 재평가 워커의 결과 적용과 창 종료 때 진행 중 작업 대기를 검증"""

import os
import threading
import time
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.models import SummaryReport
from src.gui.controllers.report_evaluator import ReportEvaluator
from tests._factories import make_report

_APP = QApplication.instance() or QApplication([])
_WAIT_SEC: float = 5.0
_RELEASE_DELAY_SEC: float = 0.05


class ReportEvaluatorTests(unittest.TestCase):
    """재평가 결과 적용과 종료 대기 동작을 검증"""

    def setUp(self) -> None:
        self.evaluator = ReportEvaluator()
        self.addCleanup(self.evaluator.shutdown)

    def test_latest_result_is_delivered_on_the_gui_thread(self) -> None:
        """최신 요청의 결과가 이벤트 처리 뒤 콜백으로 전달되고 대기 상태가 풀리는지 검증"""
        delivered: list[SummaryReport] = []
        report = make_report([])
        self.evaluator.submit(lambda: report, delivered.append)
        self.assertTrue(self._wait_until(lambda: len(delivered) == 1))
        self.assertIs(delivered[0], report)
        self.assertFalse(self.evaluator.pending)

    def test_shutdown_waits_for_the_running_job_and_drops_its_result(self) -> None:
        """종료가 진행 중 작업을 끝까지 기다리고, 그 결과는 콜백으로 전달하지 않는지 검증

        작업이 DB 연결을 쥔 채 끝나기 전에 창이 닫히면 임시 폴더 정리가 파일 잠금에 막힘
        """
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        delivered: list[SummaryReport] = []

        def job() -> SummaryReport:
            entered.set()
            release.wait(_WAIT_SEC)
            finished.set()
            return make_report([])

        self.evaluator.submit(job, delivered.append)
        self.assertTrue(entered.wait(_WAIT_SEC))
        threading.Timer(_RELEASE_DELAY_SEC, release.set).start()
        self.evaluator.shutdown()
        self.assertTrue(finished.is_set())
        _APP.processEvents()
        self.assertEqual(delivered, [])
        self.assertFalse(self.evaluator.pending)

    def test_shutdown_cancels_the_running_job_so_it_returns_promptly(self) -> None:
        """종료가 진행 중 작업의 취소 이벤트를 설정해 느린 15,009개 평가를 기다리지 않고 바로 복귀하는지 검증

        - 취소 신호 없이 join만 하면 창 닫기가 평가 전체 시간만큼 멈춤
        """
        cancel_event = threading.Event()
        started = threading.Event()
        saw_cancel = threading.Event()

        def job() -> SummaryReport:
            started.set()
            if not cancel_event.wait(_WAIT_SEC):
                raise AssertionError("취소 신호가 오지 않음")
            saw_cancel.set()
            raise InterruptedError("작업이 중단되었습니다")

        self.evaluator.submit(job, lambda _report: None, cancel_event=cancel_event)
        self.assertTrue(started.wait(_WAIT_SEC))
        began = time.monotonic()
        self.evaluator.shutdown()
        elapsed = time.monotonic() - began
        self.assertTrue(saw_cancel.is_set())
        self.assertLess(elapsed, _WAIT_SEC / 2)

    def test_newer_submit_cancels_the_running_job(self) -> None:
        """더 새 요청이 들어오면 실행 중인 이전 작업의 취소 이벤트를 설정해 마지막 요청만 남기는지 검증"""
        first_cancel = threading.Event()
        second_cancel = threading.Event()
        first_started = threading.Event()
        first_aborted = threading.Event()
        delivered: list[int] = []

        def first_job() -> SummaryReport:
            first_started.set()
            if not first_cancel.wait(_WAIT_SEC):
                raise AssertionError("취소 신호가 오지 않음")
            first_aborted.set()
            raise InterruptedError("작업이 중단되었습니다")

        self.evaluator.submit(first_job, lambda _report: delivered.append(1), cancel_event=first_cancel)
        self.assertTrue(first_started.wait(_WAIT_SEC))
        self.evaluator.submit(
            lambda: make_report([]), lambda _report: delivered.append(2), cancel_event=second_cancel
        )
        self.assertTrue(self._wait_until(lambda: not self.evaluator.pending))
        self.assertTrue(first_aborted.is_set())
        self.assertFalse(second_cancel.is_set())
        self.assertEqual(delivered, [2])

    def test_rapid_submits_run_one_worker_and_deliver_only_the_latest(self) -> None:
        """연속 제출이 워커 스레드를 하나만 쓰고 마지막 요청의 결과만 전달하는지 검증

        - 슬라이더를 빠르게 움직이면 제출마다 새 스레드가 생겨 CPU와 DB 잠금을 두고 경합함
        - 진행 중인 첫 작업은 끝까지 돌고, 그 사이 들어온 중간 요청은 건너뛰며 마지막 요청만 실행해야 함
        """
        entered = threading.Event()
        release = threading.Event()
        lock = threading.Lock()
        executed: list[int] = []
        delivered: list[int] = []
        active: list[int] = [0]

        def make_job(index: int) -> Callable[[], SummaryReport]:
            def job() -> SummaryReport:
                with lock:
                    active[0] += 1
                    self.assertLessEqual(active[0], 1)
                    executed.append(index)
                try:
                    if index == 1:
                        entered.set()
                        release.wait(_WAIT_SEC)
                finally:
                    with lock:
                        active[0] -= 1
                return make_report([])

            return job

        def on_done(index: int) -> Callable[[SummaryReport], None]:
            return lambda report: delivered.append(index)

        self.evaluator.submit(make_job(1), on_done(1))
        self.assertTrue(entered.wait(_WAIT_SEC))
        for index in range(2, 21):
            self.evaluator.submit(make_job(index), on_done(index))

        release.set()
        self.assertTrue(self._wait_until(lambda: not self.evaluator.pending))
        self.assertEqual(executed, [1, 20])
        self.assertEqual(delivered, [20])

    def test_progress_is_reported_for_the_latest_request(self) -> None:
        """작업이 부르는 진행 보고가 GUI 스레드로 전달되는지 검증"""
        seen: list[tuple[int, int]] = []

        def build_job(report_progress: Callable[[int, int], None]) -> Callable[[], SummaryReport]:
            def job() -> SummaryReport:
                report_progress(1, 4)
                report_progress(4, 4)
                return make_report([])

            return job

        self.evaluator.submit_with_progress(
            build_job, lambda _report: None, on_progress=lambda done, total: seen.append((done, total))
        )
        self.assertTrue(self._wait_until(lambda: not self.evaluator.pending))
        self.assertEqual(seen, [(1, 4), (4, 4)])

    def test_build_job_returning_none_reports_not_started(self) -> None:
        """캐시가 없어 작업을 만들지 못하면 대기 없이 False를 돌려주는지 검증"""
        started = self.evaluator.submit_with_progress(
            lambda _progress: None, lambda _report: None
        )
        self.assertFalse(started)
        self.assertFalse(self.evaluator.pending)

    def test_on_start_not_called_when_job_is_missing(self) -> None:
        """작업을 만들지 못하면 on_start를 부르지 않아 진행 표시를 켜지 않는지 검증"""
        starts: list[int] = []
        started = self.evaluator.submit_with_progress(
            lambda _progress: None,
            lambda _report: None,
            on_start=lambda: starts.append(1),
        )
        self.assertFalse(started)
        self.assertEqual(starts, [])

    def test_submit_after_shutdown_skips_build_job_and_on_start(self) -> None:
        """창 종료 뒤 제출은 작업 생성과 진행 표시를 건너뛰고 False를 돌려주는지 검증

        - 닫힌 창의 위젯을 늦게 도착한 신호가 건드리면 삭제된 Qt 객체 접근으로 프로세스가 중단됨
        """
        self.evaluator.shutdown()
        built: list[int] = []
        starts: list[int] = []

        def build_job(_report_progress: Callable[[int, int], None]) -> Callable[[], SummaryReport]:
            built.append(1)
            return lambda: make_report([])

        started = self.evaluator.submit_with_progress(
            build_job,
            lambda _report: None,
            on_start=lambda: starts.append(1),
        )
        self.assertFalse(started)
        self.assertEqual(built, [])
        self.assertEqual(starts, [])

    def test_progress_of_a_superseded_request_is_dropped(self) -> None:
        """앞선 요청의 진행 보고는 대체된 뒤 버려지고 최신 요청 진행만 남는지 검증"""
        first_seen: list[tuple[int, int]] = []
        second_seen: list[tuple[int, int]] = []
        first_started = threading.Event()
        first_cancel = threading.Event()
        second_cancel = threading.Event()

        def build_first(report_progress: Callable[[int, int], None]) -> Callable[[], SummaryReport]:
            def job() -> SummaryReport:
                first_started.set()
                if not first_cancel.wait(_WAIT_SEC):
                    raise AssertionError("취소 신호가 오지 않음")
                report_progress(1, 4)
                raise InterruptedError("작업이 중단되었습니다")

            return job

        def build_second(report_progress: Callable[[int, int], None]) -> Callable[[], SummaryReport]:
            def job() -> SummaryReport:
                report_progress(1, 2)
                return make_report([])

            return job

        self.evaluator.submit_with_progress(
            build_first,
            lambda _report: None,
            cancel_event=first_cancel,
            on_progress=lambda done, total: first_seen.append((done, total)),
        )
        self.assertTrue(first_started.wait(_WAIT_SEC))
        self.evaluator.submit_with_progress(
            build_second,
            lambda _report: None,
            cancel_event=second_cancel,
            on_progress=lambda done, total: second_seen.append((done, total)),
        )
        self.assertTrue(self._wait_until(lambda: not self.evaluator.pending))
        self.assertEqual(first_seen, [])
        self.assertEqual(second_seen, [(1, 2)])

    def test_superseded_progress_reports_are_ignored_by_the_worker(self) -> None:
        """작업 도중 대체된 요청의 진행 보고기가 더 이상 시그널을 내지 않는지 검증"""
        delivered: list[tuple[int, int]] = []
        first_started = threading.Event()
        release_first = threading.Event()
        first_cancel = threading.Event()

        def build_first(report_progress: Callable[[int, int], None]) -> Callable[[], SummaryReport]:
            def job() -> SummaryReport:
                first_started.set()
                release_first.wait(_WAIT_SEC)
                report_progress(1, 4)
                return make_report([])

            return job

        self.evaluator.submit_with_progress(
            build_first,
            lambda _report: None,
            cancel_event=first_cancel,
            on_progress=lambda done, total: delivered.append((done, total)),
        )
        self.assertTrue(first_started.wait(_WAIT_SEC))
        self.evaluator.submit(lambda: make_report([]), lambda _report: None)
        release_first.set()
        self.assertTrue(self._wait_until(lambda: not self.evaluator.pending))
        self.assertEqual(delivered, [])

    def test_dropped_callback_runs_when_the_job_fails(self) -> None:
        """작업이 예외로 끝난 마지막 요청도 on_dropped로 정리되는지 검증"""
        dropped: list[int] = []

        def build_job(_report_progress: Callable[[int, int], None]) -> Callable[[], SummaryReport]:
            def job() -> SummaryReport:
                raise RuntimeError("평가 실패")

            return job

        with self.assertLogs("src.gui.controllers.report_evaluator", level="ERROR"):
            self.evaluator.submit_with_progress(
                build_job, lambda _report: None, on_dropped=lambda: dropped.append(1)
            )
            self.assertTrue(self._wait_until(lambda: dropped == [1]))
        self.assertFalse(self.evaluator.pending)

    def test_superseded_request_does_not_trigger_dropped_callback(self) -> None:
        """대체된 앞선 요청은 on_dropped를 부르지 않고, 정리는 최신 요청에 맡기는지 검증"""
        dropped: list[int] = []
        first_started = threading.Event()
        first_cancel = threading.Event()

        def build_first(_report_progress: Callable[[int, int], None]) -> Callable[[], SummaryReport]:
            def job() -> SummaryReport:
                first_started.set()
                if not first_cancel.wait(_WAIT_SEC):
                    raise AssertionError("취소 신호가 오지 않음")
                raise InterruptedError("작업이 중단되었습니다")

            return job

        self.evaluator.submit_with_progress(
            build_first,
            lambda _report: None,
            cancel_event=first_cancel,
            on_dropped=lambda: dropped.append(1),
        )
        self.assertTrue(first_started.wait(_WAIT_SEC))
        self.evaluator.submit(lambda: make_report([]), lambda _report: None)
        self.assertTrue(self._wait_until(lambda: not self.evaluator.pending))
        self.assertEqual(dropped, [])

    def test_missing_job_cancels_the_running_request_and_clears_pending(self) -> None:
        """작업을 만들지 못한 제출이 앞선 요청을 취소하고 정리해 대기 표시가 남지 않는지 검증

        - 캐시가 사라진 뒤 들어온 제출이 `_latest`만 올리고 끝나면 앞선 평가는 계속 돌고 pending이 참으로 남음
        """
        dropped: list[int] = []
        started = threading.Event()
        cancel_event = threading.Event()

        def build_first(report_progress: Callable[[int, int], None]) -> Callable[[], SummaryReport]:
            def job() -> SummaryReport:
                started.set()
                if not cancel_event.wait(_WAIT_SEC):
                    raise AssertionError("취소 신호가 오지 않음")
                raise InterruptedError("작업이 중단되었습니다")

            return job

        self.evaluator.submit_with_progress(
            build_first,
            lambda _report: None,
            cancel_event=cancel_event,
            on_dropped=lambda: dropped.append(1),
        )
        self.assertTrue(started.wait(_WAIT_SEC))
        self.assertTrue(self.evaluator.pending)

        second = self.evaluator.submit_with_progress(lambda _progress: None, lambda _report: None)

        self.assertFalse(second)
        self.assertFalse(self.evaluator.pending)
        self.assertTrue(cancel_event.is_set())
        self.assertEqual(dropped, [1])

    def test_on_start_failure_clears_state_and_allows_later_submit(self) -> None:
        """진행 표시 시작이 예외를 내도 대기 상태가 풀리고 다음 제출이 정상 실행되는지 검증

        - 미시작 워커가 남으면 이후 제출이 스레드를 만들지 않아 결과가 오지 않고 종료도 실패함
        """

        def boom() -> None:
            raise RuntimeError("wrapped C/C++ object of type FooterBar has been deleted")

        with self.assertRaises(RuntimeError):
            self.evaluator.submit_with_progress(
                lambda _progress: lambda: make_report([]),
                lambda _report: None,
                on_start=boom,
            )
        self.assertFalse(self.evaluator.pending)

        delivered: list[SummaryReport] = []
        self.assertTrue(
            self.evaluator.submit_with_progress(
                lambda _progress: lambda: make_report([]), delivered.append
            )
        )
        self.assertTrue(self._wait_until(lambda: len(delivered) == 1))
        self.assertFalse(self.evaluator.pending)

    def _wait_until(self, predicate: Callable[[], bool]) -> bool:
        """이벤트를 처리하며 조건이 참이 될 때까지 기다리고, 시간 안에 참이면 참을 돌려줌"""
        end = time.monotonic() + _WAIT_SEC
        while not predicate():
            if time.monotonic() > end:
                return False
            _APP.processEvents()
            time.sleep(0.01)
        return True


if __name__ == "__main__":
    unittest.main(verbosity=2)

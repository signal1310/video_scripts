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

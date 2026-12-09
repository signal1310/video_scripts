"""메인 스레드 멈춤 감시: 주입 시계로 임계값 경계와 1회 보고, 스레드 정지 검증"""

import contextlib
import sys
import threading
import time
import unittest
from collections.abc import Generator
from types import FrameType
from unittest.mock import patch

from src.core.diagnostics.watchdog import (
    MAX_REPORTED_THREADS,
    NO_STACK_TEXT,
    STALL_LOG_TEMPLATE,
    STALL_THRESHOLD_SEC,
    WATCHDOG_THREAD_NAME,
    MainThreadWatchdog,
    StallDetector,
    _main_thread_stack_from,
    default_sink,
    main_thread_stack,
    stall_stack_text,
)

# - 감시 스레드가 첫 확인을 할 때까지 기다리는 한도. 부하가 큰 검사에서도 놓치지 않게 넉넉히 둠
CHECK_WAIT_TIMEOUT_SEC: float = 30.0
# - 시험용 스레드가 자기 함수에 들어와 멈출 때까지 기다리는 한도
BLOCK_WAIT_TIMEOUT_SEC: float = 10.0


@contextlib.contextmanager
def _blocked_thread_frames(names: tuple[str, ...]) -> Generator[dict[int, FrameType]]:
    """지정한 이름의 스레드를 함수 안에서 멈춰 두고, 그 순간의 프레임 사전을 돌려줌

    - 프레임 사전에는 그 스레드들과 메인 스레드만 담아 다른 시험용 스레드의 영향을 받지 않게 함
    """
    entered = [threading.Event() for _ in names]
    release = threading.Event()

    def wait_inside(gate: threading.Event) -> None:
        gate.set()
        release.wait(BLOCK_WAIT_TIMEOUT_SEC)

    threads = [
        threading.Thread(target=wait_inside, args=(gate,), name=name, daemon=True)
        for name, gate in zip(names, entered, strict=True)
    ]
    for thread in threads:
        thread.start()
    try:
        for gate in entered:
            if not gate.wait(timeout=BLOCK_WAIT_TIMEOUT_SEC):
                raise AssertionError("시험용 스레드가 함수에 들어오지 않음")
        live = sys._current_frames()
        idents = [thread.ident for thread in threads]
        frames = {ident: live[ident] for ident in idents if ident is not None}
        main_ident = threading.main_thread().ident
        if main_ident is not None:
            frames[main_ident] = live[main_ident]
        yield frames
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=BLOCK_WAIT_TIMEOUT_SEC)


class _FakeClock:
    """호출할 때마다 지정한 값을 차례로 돌려주는 시계 대역"""

    def __init__(self, values: list[float]) -> None:
        self._values = values
        self._index = 0

    def __call__(self) -> float:
        value = self._values[min(self._index, len(self._values) - 1)]
        self._index += 1
        return value


class StallDetectorTests(unittest.TestCase):
    """임계값 경계에서 멈춤을 한 번만 보고하는지 검증"""

    def setUp(self) -> None:
        self.reports: list[tuple[float, str]] = []

    def _detector(self, clock: _FakeClock, *, threshold: float = STALL_THRESHOLD_SEC) -> StallDetector:
        return StallDetector(
            threshold=threshold,
            clock=clock,
            stack_provider=lambda: "스택 내용",
            sink=lambda elapsed, stack: self.reports.append((elapsed, stack)),
        )

    def test_below_threshold_reports_nothing(self) -> None:
        """임계값보다 짧은 간격은 멈춤으로 보지 않는지 검증"""
        detector = self._detector(_FakeClock([0.0, 0.0, 0.3]))
        detector.beat()
        self.assertIsNone(detector.check())
        self.assertEqual(self.reports, [])

    def test_threshold_crossed_reports_once_with_elapsed_and_stack(self) -> None:
        """임계값을 넘기면 경과와 스택을 한 번만 남기는지 검증"""
        detector = self._detector(_FakeClock([0.0, 0.0, 0.8, 1.9]))
        detector.beat()
        first = detector.check()
        self.assertIsNotNone(first)
        assert first is not None
        self.assertIn("0.80", first)
        self.assertIn("스택 내용", first)
        self.assertEqual(first, STALL_LOG_TEMPLATE.format(elapsed=0.8, stack="스택 내용"))
        self.assertIsNone(detector.check())
        self.assertEqual(len(self.reports), 1)

    def test_beat_resets_report_state_for_the_next_stall(self) -> None:
        """하트비트가 오면 다음 멈춤을 다시 보고하는지 검증"""
        detector = self._detector(_FakeClock([0.0, 1.0, 2.0, 5.0, 9.0]))
        detector.beat()
        self.assertIsNotNone(detector.check())
        detector.beat()
        self.assertFalse(detector.is_reported)
        self.assertIsNotNone(detector.check())
        self.assertEqual(len(self.reports), 2)

    def test_no_report_before_the_first_heartbeat(self) -> None:
        """첫 하트비트 전에는 시간이 흘러도 멈춤으로 보고하지 않는지 검증"""
        detector = self._detector(_FakeClock([0.0, 5.0, 9.0]))
        self.assertIsNone(detector.check())
        self.assertIsNone(detector.check())
        self.assertEqual(self.reports, [])

    def test_report_after_a_beat_and_reset_after_the_next_beat(self) -> None:
        """하트비트 뒤 간격이 임계값을 넘으면 한 번 보고하고, 다음 하트비트로 되돌리는지 검증"""
        detector = self._detector(_FakeClock([0.0, 0.0, 0.8, 1.9, 2.0, 3.0]))
        detector.beat()
        self.assertIsNotNone(detector.check())
        self.assertIsNone(detector.check())
        detector.beat()
        self.assertFalse(detector.is_reported)
        self.assertIsNotNone(detector.check())
        self.assertEqual(len(self.reports), 2)

    def test_defaults_use_the_wall_clock_and_real_stack(self) -> None:
        """시계를 주지 않으면 실제 단조 시계를, 스택 공급자를 주지 않으면 메인 스레드 스택을 쓰는지 검증"""
        detector = StallDetector(threshold=100.0, sink=lambda _elapsed, _stack: None)
        self.assertIsNone(detector.check())
        self.assertFalse(detector.is_reported)
        self.assertTrue(main_thread_stack().strip())

    def test_stack_falls_back_when_main_thread_frame_is_missing(self) -> None:
        """메인 스레드 프레임을 얻지 못하면 안내 문구를 돌려주는지 검증"""
        with patch("src.core.diagnostics.watchdog._current_frames", return_value={}):
            self.assertEqual(main_thread_stack(), NO_STACK_TEXT)

    def test_default_sink_writes_a_warning_to_the_app_logger(self) -> None:
        """기본 기록 함수가 감시 로거에 WARNING으로 남기는지 검증"""
        with self.assertLogs("src", level="WARNING") as logs:
            default_sink(0.75, "스택")
        self.assertIn(STALL_LOG_TEMPLATE.format(elapsed=0.75, stack="스택"), "\n".join(logs.output))


class StallStackTextTests(unittest.TestCase):
    """멈춤 기록에 메인 스택과 다른 스레드의 최근 프레임을 함께 담는지 검증"""

    def test_includes_other_thread_frames_after_the_main_stack(self) -> None:
        """다른 살아 있는 스레드의 이름과 최근 프레임이 메인 스택 뒤에 붙는지 검증"""
        with _blocked_thread_frames(("worker-one", "worker-two")) as frames:
            text = stall_stack_text(frames_provider=lambda: frames)
            expected_main = _main_thread_stack_from(frames)

        self.assertTrue(text.startswith(expected_main))
        self.assertIn("[스레드 worker-one]", text)
        self.assertIn("[스레드 worker-two]", text)
        self.assertIn("wait_inside", text)
        # - 메인 스택 구간에는 다른 스레드 표시가 섞이지 않음
        self.assertNotIn("[스레드", expected_main)

    def test_excludes_the_watchdog_thread(self) -> None:
        """감시 스레드는 프레임이 있어도 기록에서 빼는지 검증"""
        with _blocked_thread_frames((WATCHDOG_THREAD_NAME, "worker")) as frames:
            text = stall_stack_text(frames_provider=lambda: frames)

        self.assertNotIn(WATCHDOG_THREAD_NAME, text)
        self.assertIn("[스레드 worker]", text)

    def test_falls_back_to_the_main_stack_when_no_other_frames(self) -> None:
        """다른 스레드 프레임을 얻지 못하면 메인 스택 문구만 돌려주는지 검증"""
        with _blocked_thread_frames(()) as frames:
            text = stall_stack_text(frames_provider=lambda: frames)
            expected_main = _main_thread_stack_from(frames)

        self.assertEqual(text, expected_main)
        self.assertNotIn("[스레드", text)

    def test_reports_at_most_the_thread_cap(self) -> None:
        """다른 스레드가 상한보다 많으면 상한만큼만 남기는지 검증"""
        names = tuple(f"worker-{index}" for index in range(MAX_REPORTED_THREADS + 4))
        with _blocked_thread_frames(names) as frames:
            text = stall_stack_text(frames_provider=lambda: frames)

        self.assertEqual(text.count("[스레드 "), MAX_REPORTED_THREADS)

    def test_missing_main_frame_still_reports_other_threads(self) -> None:
        """메인 프레임이 없어도 다른 스레드 프레임은 안내 문구 뒤에 붙는지 검증"""
        with _blocked_thread_frames(("worker",)) as frames:
            main_ident = threading.main_thread().ident
            worker_only = {ident: frame for ident, frame in frames.items() if ident != main_ident}
            text = stall_stack_text(frames_provider=lambda: worker_only)

        self.assertTrue(text.startswith(NO_STACK_TEXT))
        self.assertIn("[스레드 worker]", text)


class MainThreadWatchdogTests(unittest.TestCase):
    """감시 스레드 시작, 주기 확인, 정지 검증"""

    def test_start_runs_checks_and_stop_returns(self) -> None:
        """감시 스레드가 확인을 반복하고 정지하면 끝나는지 검증"""
        checked = threading.Event()

        class _RecordingDetector(StallDetector):
            """확인이 불렸음을 알리는 대역 감시기"""

            def check(self) -> str | None:
                checked.set()
                return None

        watchdog = MainThreadWatchdog(
            _RecordingDetector(threshold=100.0, clock=time.perf_counter),
            poll_interval=0.001,
        )
        watchdog.start()
        try:
            # - 부하가 큰 검사에서도 스레드가 첫 확인을 하도록 넉넉히 기다리고, 결과를 그대로 단언에 씀
            self.assertTrue(checked.wait(timeout=CHECK_WAIT_TIMEOUT_SEC))
            self.assertTrue(watchdog.is_running)
        finally:
            watchdog.stop()
        self.assertFalse(watchdog.is_running)

    def test_start_twice_and_stop_twice_are_safe(self) -> None:
        """시작과 정지를 두 번 해도 예외가 없는지 검증"""
        watchdog = MainThreadWatchdog(
            StallDetector(threshold=100.0, sink=lambda _e, _s: None), poll_interval=0.001
        )
        watchdog.start()
        watchdog.start()
        watchdog.stop()
        watchdog.stop()
        self.assertFalse(watchdog.is_running)

    def test_beat_forwards_to_the_detector(self) -> None:
        """하트비트 전달이 감시기를 새 구간으로 되돌리는지 검증"""
        detector = StallDetector(threshold=0.0, clock=_FakeClock([0.0, 0.0, 1.0, 5.0]), sink=lambda _e, _s: None)
        watchdog = MainThreadWatchdog(detector, poll_interval=0.001)
        detector.beat()
        self.assertIsNotNone(detector.check())
        watchdog.beat()
        self.assertFalse(detector.is_reported)

    def test_stop_on_never_started_watchdog_is_safe(self) -> None:
        """시작하지 않은 감시자를 정지해도 예외가 없는지 검증"""
        watchdog = MainThreadWatchdog(
            StallDetector(threshold=100.0, sink=lambda _e, _s: None)
        )
        watchdog.stop()
        self.assertFalse(watchdog.is_running)


if __name__ == "__main__":
    unittest.main()

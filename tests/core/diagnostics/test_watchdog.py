"""메인 스레드 멈춤 감시: 주입 시계로 임계값 경계와 1회 보고, 스레드 정지 검증"""

from __future__ import annotations

import contextlib
import sys
import threading
import time
import unittest
from collections.abc import Generator
from types import FrameType
from unittest.mock import patch

import psutil

import src.core.diagnostics.watchdog as watchdog_module
from src.core.diagnostics.watchdog import (
    LOAD_CHILDREN_REFRESH_SEC,
    MAX_REPORTED_THREADS,
    NO_STACK_TEXT,
    STALL_LOG_TEMPLATE,
    STALL_THRESHOLD_SEC,
    WATCHDOG_THREAD_NAME,
    LoadProvider,
    LoadReading,
    MainThreadWatchdog,
    StallDetector,
    SystemLoadReader,
    _main_thread_stack_from,
    default_load_reading,
    default_sink,
    format_load_line,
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


class _FakePriority:
    """psutil 우선순위 값처럼 `.name`을 가진 대역(Windows 실제 값은 `Priority` 열거형)"""

    def __init__(self, name: str) -> None:
        self.name = name

    def __str__(self) -> str:
        return f"Priority.{self.name}"


class _FakeProcess:
    """psutil.Process 대역: 하위 프로세스, CPU 사용률, 우선순위만 흉내 냄"""

    def __init__(
        self,
        *,
        pid: int = 0,
        cpu_percent: float = 0.0,
        priority: str = "NORMAL_PRIORITY_CLASS",
        children: list[_FakeProcess] | None = None,
        children_error: Exception | None = None,
        cpu_error: Exception | None = None,
        priority_error: Exception | None = None,
    ) -> None:
        self.pid = pid
        self.cpu_percent_value = cpu_percent
        self.priority = _FakePriority(priority)
        self._children = children or []
        self._children_error = children_error
        self._cpu_error = cpu_error
        self._priority_error = priority_error
        self.children_calls = 0

    def set_children(self, children: list[_FakeProcess]) -> None:
        """다음 열거에서 돌려줄 하위 프로세스 목록을 바꿈"""
        self._children = children

    def children(self, recursive: bool = False) -> list[_FakeProcess]:
        self.children_calls += 1
        if self._children_error is not None:
            raise self._children_error
        return self._children

    def cpu_percent(self, interval: float | None = None) -> float:
        assert interval is None
        if self._cpu_error is not None:
            raise self._cpu_error
        return self.cpu_percent_value

    def nice(self) -> _FakePriority:
        if self._priority_error is not None:
            raise self._priority_error
        return self.priority


def _reading(
    *,
    system: float = 61.4,
    process: float = 12.5,
    children: float = 380.0,
    count: int = 3,
    priorities: tuple[str, ...] = ("normal",),
) -> LoadReading:
    return LoadReading(
        system_percent=system,
        process_percent=process,
        children_percent=children,
        child_count=count,
        priority_names=priorities,
    )


class StallDetectorTests(unittest.TestCase):
    """임계값 경계에서 멈춤을 한 번만 보고하는지 검증"""

    def setUp(self) -> None:
        self.reports: list[tuple[float, str]] = []

    def _detector(
        self,
        clock: _FakeClock,
        *,
        threshold: float = STALL_THRESHOLD_SEC,
        load_provider: LoadProvider | None = None,
    ) -> StallDetector:
        return StallDetector(
            threshold=threshold,
            clock=clock,
            stack_provider=lambda: "스택 내용",
            load_provider=load_provider,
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
        detector = StallDetector(threshold=100.0, load_provider=None, sink=lambda _elapsed, _stack: None)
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

    def test_record_appends_the_injected_load_line(self) -> None:
        """주입한 부하 공급자의 숫자가 그대로 한 줄로 기록에 붙는지 검증"""
        detector = self._detector(
            _FakeClock([0.0, 0.0, 0.8]),
            load_provider=lambda: _reading(count=2, priorities=("normal", "below_normal")),
        )
        detector.beat()
        text = detector.check()
        assert text is not None
        self.assertIn(
            "시스템 CPU 61%, 앱 CPU 12%, 하위 프로세스 CPU 380%(2개), 하위 우선순위 normal/below_normal",
            text,
        )
        self.assertTrue(self.reports[0][1].endswith("하위 우선순위 normal/below_normal"))
        self.assertEqual(text, STALL_LOG_TEMPLATE.format(elapsed=0.8, stack=self.reports[0][1]))

    def test_record_omits_the_load_line_without_a_provider(self) -> None:
        """부하 공급자를 주지 않으면 스택 문구만 기록하는지 검증"""
        detector = self._detector(_FakeClock([0.0, 0.0, 0.8]), load_provider=None)
        detector.beat()
        text = detector.check()
        assert text is not None
        self.assertEqual(text, STALL_LOG_TEMPLATE.format(elapsed=0.8, stack="스택 내용"))
        self.assertEqual(self.reports, [(0.8, "스택 내용")])

    def test_record_is_written_when_the_load_provider_raises(self) -> None:
        """부하 공급자가 psutil 오류를 던져도 부하 줄만 빼고 기록을 남기는지 검증"""

        def failing() -> LoadReading:
            raise psutil.AccessDenied(pid=0)

        detector = self._detector(_FakeClock([0.0, 0.0, 0.8]), load_provider=failing)
        detector.beat()
        self.assertIsNotNone(detector.check())
        self.assertEqual(self.reports, [(0.8, "스택 내용")])

    def test_poll_loop_reads_the_load_at_most_once_per_check(self) -> None:
        """확인 한 번마다 부하 읽기가 한 번을 넘지 않는지 검증"""
        load_calls: list[int] = []

        def counting_load() -> LoadReading:
            load_calls.append(1)
            return _reading()

        class _CountingDetector(StallDetector):
            """확인 횟수를 세는 대역 감시기"""

            checks = 0

            def check(self) -> str | None:
                type(self).checks += 1
                return super().check()

        detector = _CountingDetector(
            threshold=100.0,
            stack_provider=lambda: "스택 내용",
            load_provider=counting_load,
            sink=lambda _elapsed, _stack: None,
        )
        detector.beat()
        watchdog = MainThreadWatchdog(detector, poll_interval=0.001)
        watchdog.start()
        try:
            deadline = time.perf_counter() + CHECK_WAIT_TIMEOUT_SEC
            while _CountingDetector.checks < 3 and time.perf_counter() < deadline:
                time.sleep(0.001)
        finally:
            watchdog.stop()
        self.assertGreaterEqual(_CountingDetector.checks, 3)
        self.assertLessEqual(len(load_calls), _CountingDetector.checks)
        self.assertEqual(len(load_calls), _CountingDetector.checks)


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


class SystemLoadReaderTests(unittest.TestCase):
    """psutil 부하 읽기가 자식 CPU 합산, 우선순위 이름, 갱신 주기를 지키는지 검증"""

    def setUp(self) -> None:
        self.clock_values = [0.0]
        self.clock_calls = 0

    def _clock(self) -> float:
        """호출 횟수를 세면서 정해 둔 값을 돌려주는 시계 대역"""
        self.clock_calls += 1
        return self.clock_values[min(self.clock_calls - 1, len(self.clock_values) - 1)]

    def _reader(self, process: _FakeProcess) -> SystemLoadReader:
        with patch("src.core.diagnostics.watchdog.psutil.Process", return_value=process):
            return SystemLoadReader(clock=self._clock)

    def test_read_sums_child_cpu_and_reports_short_priority_names(self) -> None:
        """자식 CPU를 합산하고 우선순위를 짧은 이름으로 중복 없이 모으는지 검증"""
        children = [
            _FakeProcess(pid=101, cpu_percent=120.0, priority="NORMAL_PRIORITY_CLASS"),
            _FakeProcess(pid=102, cpu_percent=60.5, priority="IDLE_PRIORITY_CLASS"),
            _FakeProcess(pid=103, cpu_percent=10.0, priority="NORMAL_PRIORITY_CLASS"),
        ]
        reader = self._reader(_FakeProcess(cpu_percent=14.5, children=children))
        with patch("src.core.diagnostics.watchdog.psutil.cpu_percent", return_value=42.0) as cpu_percent:
            reading = reader.read()

        self.assertEqual(reading.system_percent, 42.0)
        self.assertEqual(reading.process_percent, 14.5)
        self.assertEqual(reading.children_percent, 190.5)
        self.assertEqual(reading.child_count, 3)
        self.assertEqual(reading.priority_names, ("normal", "low"))
        cpu_percent.assert_called_once_with(interval=None)

    def test_children_object_is_reused_across_refreshes(self) -> None:
        """갱신 주기가 지나 다시 훑어도 같은 pid의 프로세스 객체를 그대로 쓰는지 검증(CPU 기준점 유지)"""
        first_child = _FakeProcess(pid=201, cpu_percent=80.0)
        # - 같은 pid의 새 객체는 실제 psutil처럼 기준점이 없어 0을 돌려주는 상태를 흉내 냄
        fresh_child = _FakeProcess(pid=201, cpu_percent=0.0)
        process = _FakeProcess(children=[first_child])
        self.clock_values = [0.0, LOAD_CHILDREN_REFRESH_SEC * 2]
        reader = self._reader(process)
        with patch("src.core.diagnostics.watchdog.psutil.cpu_percent", return_value=10.0):
            reader.read()
            process.set_children([fresh_child])
            reading = reader.read()

        self.assertEqual(process.children_calls, 2)
        self.assertEqual(reading.children_percent, 80.0)

    def test_children_are_enumerated_at_most_once_per_second(self) -> None:
        """하위 프로세스 열거가 갱신 주기 안에서는 한 번만 일어나는지 검증"""
        children = [_FakeProcess(pid=301, cpu_percent=50.0)]
        process = _FakeProcess(children=children)
        self.clock_values = [0.0, 0.0, LOAD_CHILDREN_REFRESH_SEC / 2, LOAD_CHILDREN_REFRESH_SEC * 2]
        reader = self._reader(process)
        with patch("src.core.diagnostics.watchdog.psutil.cpu_percent", return_value=10.0):
            reader.read()
            reader.read()
            reader.read()
            reader.read()

        self.assertEqual(process.children_calls, 2)

    def test_children_errors_are_skipped(self) -> None:
        """자식 열거나 우선순위 읽기가 실패하면 그 몫만 빼고 나머지를 읽는지 검증"""
        children = [
            _FakeProcess(pid=401, cpu_percent=200.0, priority_error=psutil.AccessDenied(pid=401)),
            _FakeProcess(pid=402, cpu_percent=100.0, cpu_error=psutil.NoSuchProcess(pid=402)),
        ]
        reader = self._reader(_FakeProcess(children=children))
        with patch("src.core.diagnostics.watchdog.psutil.cpu_percent", return_value=10.0):
            reading = reader.read()

        self.assertEqual(reading.children_percent, 200.0)
        self.assertEqual(reading.child_count, 2)
        # - 우선순위를 읽지 못한 프로세스는 목록에서 빠지고, 나머지는 그대로 남음
        self.assertEqual(reading.priority_names, ("normal",))

    def test_priority_without_a_name_attribute_falls_back_to_the_text(self) -> None:
        """`.name`이 없는 우선순위 값은 문자열로 남기는지 검증(리눅스 nice 정수 등)"""
        self.assertEqual(watchdog_module._priority_text(10), "10")

    def test_children_enumeration_error_leaves_the_count_empty(self) -> None:
        """자식 열거 자체가 실패하면 하위 프로세스 없이 읽는지 검증"""
        reader = self._reader(_FakeProcess(children_error=psutil.AccessDenied(pid=0)))
        with patch("src.core.diagnostics.watchdog.psutil.cpu_percent", return_value=10.0):
            reading = reader.read()

        self.assertEqual(reading.child_count, 0)
        self.assertEqual(reading.children_percent, 0.0)
        self.assertEqual(reading.priority_names, ())

    def test_default_reading_reuses_one_reader(self) -> None:
        """기본 공급자가 판독기를 한 번만 만들어 재사용하는지 검증(psutil 기준점 유지)"""
        created: list[_FakeProcess] = []
        expected = _reading()

        class _StubReader:
            """판독기 생성 횟수를 세는 대역"""

            def __init__(self) -> None:
                created.append(_FakeProcess())

            def read(self) -> LoadReading:
                return expected

        with patch.object(watchdog_module, "_default_reader", None), patch.object(
            watchdog_module, "SystemLoadReader", _StubReader
        ):
            first = default_load_reading()
            second = default_load_reading()

        self.assertIs(first, expected)
        self.assertIs(second, expected)
        self.assertEqual(len(created), 1)


class FormatLoadLineTests(unittest.TestCase):
    """부하 한 줄 문구가 지정한 형식과 반올림을 지키는지 검증"""

    def test_rounds_percentages_and_lists_priorities(self) -> None:
        """퍼센트는 정수로 반올림하고 우선순위는 목록 순서대로 잇는지 검증"""
        line = format_load_line(
            _reading(system=61.5, process=12.4, children=380.2, count=3, priorities=("normal", "low"))
        )

        self.assertEqual(line, "시스템 CPU 62%, 앱 CPU 12%, 하위 프로세스 CPU 380%(3개), 하위 우선순위 normal/low")

    def test_empty_children_show_a_placeholder_priority(self) -> None:
        """하위 프로세스가 없으면 우선순위 자리에 안내 문구를 넣는지 검증"""
        line = format_load_line(_reading(children=0.0, count=0, priorities=()))

        self.assertTrue(line.endswith("(0개), 하위 우선순위 없음"))


if __name__ == "__main__":
    unittest.main()

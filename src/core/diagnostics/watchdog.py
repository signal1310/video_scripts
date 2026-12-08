"""메인 스레드가 멈출 때 그 순간의 호출 스택을 남기는 감시 모듈

- 메인 스레드는 100ms마다 `beat()`로 살아 있음을 알리고, 감시 스레드는 그 간격이 임계값을 넘으면 스택을 한 번 남김
- 멈춤 기록에는 메인 스레드 스택과 함께 다른 살아 있는 스레드의 마지막 프레임 몇 개를 덧붙임
  (메인 스택이 `app.exec()`처럼 얕게 끝나면 어느 스레드가 GIL을 붙들고 있었는지 알 수 없으므로)
- 멈춤 기록 끝에는 그 순간의 시스템, 앱, 하위 프로세스 CPU 사용률과 하위 프로세스 우선순위를 한 줄로 덧붙임
  (모든 스레드가 대기 중인데도 메인 스레드가 멈췄다면 앱 코드의 GIL 점유가 아니라 CPU 기아나 네이티브 호출을 의심하므로)
- 감시 스레드는 Qt에 접근하지 않음. 파일과 표준 logging만 씀
- 시계, 스택 공급자, 부하 공급자, 기록 함수를 주입할 수 있어 테스트가 실제로 멈추지 않고 경계를 검증함
"""

from __future__ import annotations

import contextlib
import logging
import sys
import threading
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import FrameType

import psutil

APP_LOGGER_NAME: str = "src"
STALL_THRESHOLD_SEC: float = 0.5
WATCHDOG_POLL_INTERVAL_SEC: float = 0.1
STALL_LOG_TEMPLATE: str = (
    "화면 스레드가 {elapsed:.2f}초 동안 응답하지 않았습니다. 그때의 호출 스택:\n{stack}"
)
NO_STACK_TEXT: str = "호출 스택을 읽지 못했습니다."
WATCHDOG_THREAD_NAME: str = "video_scripts_stall_watchdog"
STOP_JOIN_TIMEOUT_SEC: float = 1.0
# - 다른 스레드는 마지막 프레임 몇 개와 스레드 수 상한만 남겨 로그 크기를 묶음
MAX_THREAD_FRAMES: int = 6
MAX_REPORTED_THREADS: int = 32
THREAD_STACK_TEMPLATE: str = "[스레드 {name}]\n{stack}"
# - 멈춤 기록 끝에 덧붙이는 부하 한 줄. 모든 스레드가 대기 중인데도 멈췄다면 GIL 점유 대신 CPU 기아를 의심하므로
LOAD_LINE_TEMPLATE: str = (
    "시스템 CPU {system}%, 앱 CPU {process}%, 하위 프로세스 CPU {children}%({count}개), 하위 우선순위 {priorities}"
)
NO_CHILD_PRIORITY_TEXT: str = "없음"
PRIORITY_JOINER: str = "/"
# - 하위 프로세스 열거와 우선순위 조회는 폴마다 감당할 비용이 아니므로 1초에 한 번만 갱신
LOAD_CHILDREN_REFRESH_SEC: float = 1.0

_current_frames = sys._current_frames  # pyright: ignore[reportPrivateUsage]

# - 감시 스레드가 임계값을 넘겼다고 판단할 때 부르는 기록 함수
StallSink = Callable[[float, str], None]
# - 스레드 식별자별 현재 프레임을 돌려주는 공급자
FramesProvider = Callable[[], dict[int, FrameType]]


@dataclass(frozen=True, slots=True)
class LoadReading:
    """한 시점의 시스템, 앱, 하위 프로세스 CPU 사용률과 하위 프로세스 수, 우선순위 이름"""

    system_percent: float
    process_percent: float
    children_percent: float
    child_count: int
    priority_names: tuple[str, ...]


# - 폴마다 부르는 부하 읽기 공급자. 감시 스레드 밖에서 실패해도 기록은 계속되도록 검사기가 예외를 흡수함
LoadProvider = Callable[[], LoadReading]


# - psutil 우선순위 클래스 이름을 설정 값과 같은 짧은 이름으로 옮기는 표
#   (`low` 설정이 `IDLE_PRIORITY_CLASS`인 것처럼 1:1이 아니므로 설정 대화상자와 같은 이름을 씀)
PRIORITY_TEXT_BY_CLASS: dict[str, str] = {
    "HIGH_PRIORITY_CLASS": "high",
    "ABOVE_NORMAL_PRIORITY_CLASS": "above_normal",
    "NORMAL_PRIORITY_CLASS": "normal",
    "BELOW_NORMAL_PRIORITY_CLASS": "below_normal",
    "IDLE_PRIORITY_CLASS": "low",
}


def _priority_text(value: object) -> str:
    """psutil 우선순위 값을 기록용 짧은 이름으로 바꿈(IDLE_PRIORITY_CLASS -> low)"""
    name = getattr(value, "name", None)
    if isinstance(name, str) and name:
        return PRIORITY_TEXT_BY_CLASS.get(name, name.lower())
    return str(value)


def _priority_names(children: Sequence[psutil.Process]) -> tuple[str, ...]:
    """하위 프로세스의 우선순위 이름을 중복 없이 순서대로 모음. 읽지 못한 프로세스는 건너뜀"""
    names: list[str] = []
    for child in children:
        with contextlib.suppress(psutil.Error):
            name = _priority_text(child.nice())
            if name not in names:
                names.append(name)
    return tuple(names)


def _merge_children(
    found: Sequence[psutil.Process], known: dict[int, psutil.Process]
) -> dict[int, psutil.Process]:
    """이번에 찾은 하위 프로세스를 pid별 표로 만들되, 이전에 쓰던 객체가 있으면 그것을 재사용

    - 같은 pid라도 `psutil.Process` 객체를 새로 만들면 `cpu_percent(None)` 기준점이 초기화되어 값이 0이 되므로
    """
    merged: dict[int, psutil.Process] = {}
    for child in found:
        existing = known.get(child.pid)
        merged[child.pid] = existing if existing is not None else child
    return merged


class SystemLoadReader:
    """psutil로 시스템, 앱, 하위 프로세스 CPU 사용률을 논블로킹으로 읽는 공급자

    - `interval=None`은 직전 호출 이후의 평균을 바로 돌려주므로 감시 스레드를 막지 않음
      (기준점이 없는 첫 호출은 0에 가까운 값이 나오고, 폴마다 갱신되어 곧 실제 값이 됨)
    - 하위 프로세스 목록과 우선순위는 1초에 한 번만 갱신하고, 그사이에는 CPU 사용률만 다시 읽음
      (우선순위는 실행 중에 바뀌지 않으므로 폴마다 조회할 이유가 없음)
    - 하위 프로세스도 처음 읽은 직후 값은 0에 가까우므로, 감시 시작 뒤 몇 폴이 지나야 실제 사용률이 채워짐
    """

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.monotonic
        self._process = psutil.Process()
        # - pid별로 같은 psutil.Process 객체를 재사용해야 `cpu_percent(None)`의 직전 기준점이 유지됨
        self._children: dict[int, psutil.Process] = {}
        self._priorities: tuple[str, ...] = ()
        self._children_read_at = float("-inf")

    def _refresh_children(self) -> dict[int, psutil.Process]:
        """갱신 주기가 지났으면 하위 프로세스를 다시 훑고, 아니면 이전 목록을 그대로 재사용"""
        now = self._clock()
        if now - self._children_read_at < LOAD_CHILDREN_REFRESH_SEC:
            return self._children
        try:
            found = self._process.children(recursive=True)
        except psutil.Error:
            found = []
        self._children = _merge_children(found, self._children)
        self._priorities = _priority_names(list(self._children.values()))
        self._children_read_at = now
        return self._children

    def read(self) -> LoadReading:
        """하위 프로세스 CPU 합계를 포함한 한 번의 읽기. 사라진 하위 프로세스 몫은 건너뜀"""
        children = self._refresh_children()
        children_percent = 0.0
        for child in list(children.values()):
            with contextlib.suppress(psutil.Error):
                children_percent += child.cpu_percent(interval=None)
        return LoadReading(
            system_percent=psutil.cpu_percent(interval=None),
            process_percent=self._process.cpu_percent(interval=None),
            children_percent=children_percent,
            child_count=len(children),
            priority_names=self._priorities,
        )


_default_reader: SystemLoadReader | None = None


def default_load_reading() -> LoadReading:
    """프로세스 수명 동안 하나의 판독기를 재사용해 psutil 기준점을 유지한 채 읽음"""
    global _default_reader
    if _default_reader is None:
        _default_reader = SystemLoadReader()
    return _default_reader.read()


def format_load_line(reading: LoadReading) -> str:
    """부하 읽기를 멈춤 기록 끝에 덧붙일 한 줄로 만듦"""
    priorities = PRIORITY_JOINER.join(reading.priority_names) or NO_CHILD_PRIORITY_TEXT
    return LOAD_LINE_TEMPLATE.format(
        system=round(reading.system_percent),
        process=round(reading.process_percent),
        children=round(reading.children_percent),
        count=reading.child_count,
        priorities=priorities,
    )


def default_sink(elapsed_sec: float, stack_text: str) -> None:
    """멈춤 한 건을 개발 로그 WARNING으로 남김"""
    logging.getLogger(APP_LOGGER_NAME).warning(
        STALL_LOG_TEMPLATE.format(elapsed=elapsed_sec, stack=stack_text)
    )


def _main_thread_stack_from(frames: dict[int, FrameType]) -> str:
    """프레임 사전에서 메인 스레드 스택 문구를 만듦. 프레임을 얻지 못하면 안내 문구"""
    ident = threading.main_thread().ident
    frame = frames.get(ident) if ident is not None else None
    if frame is None:
        return NO_STACK_TEXT
    return "".join(traceback.format_stack(frame))


def main_thread_stack() -> str:
    """메인 스레드의 현재 호출 스택 문구 반환. 프레임을 얻지 못하면 안내 문구"""
    return _main_thread_stack_from(_current_frames())


def _last_frames_text(frame: FrameType) -> str:
    """스레드 프레임에서 마지막 몇 개 프레임만 문구로 만듦"""
    return "".join(traceback.format_stack(frame)[-MAX_THREAD_FRAMES:])


def stall_stack_text(frames_provider: FramesProvider | None = None) -> str:
    """멈춤 순간의 메인 스레드 스택과 다른 스레드의 마지막 프레임 몇 개

    - 감시 스레드 자신은 뺌(항상 대기 중이라 원인 파악에 도움이 되지 않음)
    - 다른 스레드 프레임을 하나도 얻지 못하면 기존처럼 메인 스레드 스택 문구만 돌려줌
    """
    frames = (frames_provider or _current_frames)()
    main_text = _main_thread_stack_from(frames)
    main_thread = threading.main_thread()
    blocks: list[str] = []
    for thread in threading.enumerate():
        if thread is main_thread or thread.name == WATCHDOG_THREAD_NAME:
            continue
        if len(blocks) >= MAX_REPORTED_THREADS:
            break
        frame = frames.get(thread.ident) if thread.ident is not None else None
        if frame is None:
            continue
        blocks.append(THREAD_STACK_TEMPLATE.format(name=thread.name, stack=_last_frames_text(frame)))
    if not blocks:
        return main_text
    return main_text + "\n\n" + "".join(blocks)


class StallDetector:
    """하트비트 간격을 재어 임계값을 넘은 구간을 한 번만 보고하는 감시기

    - 첫 하트비트 전에는 시간을 세지 않음(감시를 켠 시점의 준비 시간을 멈춤으로 오인하지 않게 함)
    - 한 번 멈춤을 보고한 뒤 하트비트가 다시 오면 새 구간으로 되돌림
    - 임계값 이하로 유지되는 동안에는 아무 기록도 하지 않음
    """

    def __init__(
        self,
        *,
        threshold: float = STALL_THRESHOLD_SEC,
        clock: Callable[[], float] | None = None,
        stack_provider: Callable[[], str] = stall_stack_text,
        load_provider: LoadProvider | None = default_load_reading,
        sink: StallSink = default_sink,
    ) -> None:
        self._threshold = max(0.0, threshold)
        self._clock = clock or time.perf_counter
        self._stack_provider = stack_provider
        self._load_provider = load_provider
        self._load_reading: LoadReading | None = None
        self._sink = sink
        self._last_beat: float = self._clock()
        self._started = False
        self._reported = False

    @property
    def is_reported(self) -> bool:
        """진행 중인 멈춤을 이미 보고했는지 여부"""
        return self._reported

    def beat(self) -> None:
        """메인 스레드가 살아 있음을 알리고 보고 상태를 새 구간으로 되돌림"""
        self._last_beat = self._clock()
        self._started = True
        self._reported = False

    def _refresh_load(self) -> None:
        """폴마다 부하를 한 번 읽어 최신 값을 보관. 공급자가 없거나 실패하면 부하 줄만 생략"""
        if self._load_provider is None:
            self._load_reading = None
            return
        try:
            self._load_reading = self._load_provider()
        except Exception:
            # - 진단용 부하 읽기가 멈춤 감시 자체를 막으면 안 되므로 실패는 기록에서만 뺌
            self._load_reading = None

    def check(self) -> str | None:
        """임계값을 넘긴 첫 확인이면 스택과 부하를 남기고 남긴 문구 반환. 그 밖에는 None"""
        self._refresh_load()
        if not self._started:
            return None
        elapsed = self._clock() - self._last_beat
        if elapsed < self._threshold or self._reported:
            return None
        stack_text = self._stack_provider()
        if self._load_reading is not None:
            stack_text = f"{stack_text}\n{format_load_line(self._load_reading)}"
        self._reported = True
        self._sink(elapsed, stack_text)
        return STALL_LOG_TEMPLATE.format(elapsed=elapsed, stack=stack_text)


class MainThreadWatchdog:
    """감시 스레드를 띄워 `StallDetector.check`를 주기적으로 부르는 감시자

    - 종료는 `threading.Event`로 알리고 스레드를 데몬으로 두어 앱 종료를 막지 않음
    - 감시 스레드는 Qt 객체를 만지지 않음
    """

    def __init__(
        self,
        detector: StallDetector,
        *,
        poll_interval: float = WATCHDOG_POLL_INTERVAL_SEC,
        stop_event: threading.Event | None = None,
    ) -> None:
        self._detector = detector
        self._poll_interval = max(0.001, poll_interval)
        self._stop_event = stop_event or threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        """감시 스레드가 살아 있는지 여부"""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """감시 스레드를 한 번만 띄움"""
        if self._thread is not None:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self.run, name=WATCHDOG_THREAD_NAME, daemon=True
        )
        self._thread.start()

    def run(self) -> None:
        """감시 스레드 본문: 정지 신호 전까지 주기적으로 확인"""
        while not self._stop_event.wait(self._poll_interval):
            self._detector.check()

    def beat(self) -> None:
        """메인 스레드의 하트비트를 감시기에 전달"""
        self._detector.beat()

    def stop(self) -> None:
        """정지 신호를 보내고 스레드 종료를 기다림. 두 번 호출해도 안전"""
        self._stop_event.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=STOP_JOIN_TIMEOUT_SEC)

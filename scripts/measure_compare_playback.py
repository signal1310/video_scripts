"""화질 비교 결과 재생의 끊김 실측: GUI 스레드 정지, 프레임 간격, CPU 점유, 프레임 한 장 비용

- `_ref` 클립은 `--ref-dir`로 받아 `TemporaryDirectory`에 복사만 하고 원본을 쓰지 않음
- 결과 인코딩은 제품 인자 빌더(`build_encode_plan`, `build_ffmpeg_args`)를 그대로 씀
- 화질 비교 뷰(`FrameCompareView`)를 실제 창 시스템 창에 올려 재생하고, 두 재생기 싱크의
  `videoFrameChanged`와 캔버스 `Paint` 이벤트로 화면 갱신 간격을 잼
- 멈춤은 앱 감시 로그 경로(`MainThreadWatchdog`, `StallDetector`)를 그대로 써서 잼
- 사용 예(경로는 모두 인자로 받음):
  python -I -X utf8 scripts/measure_compare_playback.py --ref-dir <클립 폴더> --clip video10
"""

from __future__ import annotations

import argparse
import ctypes
import itertools
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass, field, replace
from pathlib import Path

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
# - 직접 실행하면 스크립트 폴더가 이미 검색 경로이지만, 다른 경로에서 모듈로 불러도 통계 모듈을 찾게 함
sys.path.insert(0, str(Path(__file__).resolve().parent))

# - 창 시스템이 있어야 재생기와 페인트 비용이 실제와 같음. 오프스크린 측정은 뜻이 없음
os.environ["QT_QPA_PLATFORM"] = "windows"

from PyQt6.QtCore import QBuffer, QEvent, QEventLoop, QIODevice, QObject, Qt, QTimer  # noqa: E402
from PyQt6.QtGui import QImage  # noqa: E402
from PyQt6.QtMultimedia import QMediaPlayer, QVideoFrame, QVideoSink  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from measure_compare_playback_stats import IntervalStats, interval_stats, percentile  # noqa: E402
from src.core.analysis.frame_compare import (  # noqa: E402
    ComparePlan,
    resolve_compare_plan,
    result_target,
)
from src.core.analysis.prober import extract_video_probe  # noqa: E402
from src.core.config import CONTAINER_POLICY_KEEP  # noqa: E402
from src.core.diagnostics.watchdog import (  # noqa: E402
    MainThreadWatchdog,
    StallDetector,
    main_thread_stack,
)
from src.core.encode.encode_plan import EncodePlan, build_encode_plan  # noqa: E402
from src.core.encode.ffmpeg_command import build_ffmpeg_args  # noqa: E402
from src.core.encode.stream_layout import parse_stream_layout  # noqa: E402
from src.core.models import ActiveFrame  # noqa: E402
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS  # noqa: E402
from src.gui.dialogs.frame_compare_canvas import (  # noqa: E402
    MODE_SIDE,
    MODE_SPLIT,
    FrameCompareCanvas,
)
from src.gui.dialogs.frame_compare_meta import CompareSession  # noqa: E402
from src.gui.dialogs.frame_compare_playback_rules import (  # noqa: E402
    PAIR_BUFFER_FRAMES,
    pair_tolerance_us,
)
from src.gui.dialogs.frame_compare_player import ComparePlaybackEngine, crop_active_frame  # noqa: E402
from src.gui.dialogs.frame_compare_view import FrameCompareView  # noqa: E402
from src.gui.styles.palettes import DARK_PALETTE  # noqa: E402
from src.service.frame_compare_service import ExtractedFrames  # noqa: E402

SAMPLE_INTERVAL_SEC: float = 0.002
HEARTBEAT_INTERVAL_MS: int = 5
WATCHDOG_BEAT_MS: int = 100
WARMUP_SEC: float = 2.0
COLLECT_SEC: float = 8.0
WINDOW_WIDTH_PX: int = 1180
WINDOW_HEIGHT_PX: int = 820
DEFAULT_QUALITY: float = 22.0
MICROBENCH_REPEATS: int = 5
SEEK_SECONDS: int = 5
# - 고배속에서도 클립 끝을 넘지 않도록 시작 시점과 수집 시간을 클립 길이에 맞춰 줄임
RATE_START_SEC: float = 1.0
COLLECT_MARGIN_SEC: float = 1.5
SEEK_JUMP_MS: float = 120.0
STUB_FRAME_PX: int = 8
COST_SAMPLE_FRAMES: int = 6
STACK_LEAF_RE: re.Pattern[str] = re.compile(r", in (\w+)\s*$")
LABEL_TEMPLATE: str = "{load} {rate:g}x"
TOP_SHARE_ROWS: int = 6


@dataclass(slots=True)
class FrameCost:
    """프레임 한 장의 이미지 변환과 화면 크기 축소 비용(밀리초)"""

    to_image_primary_ms: float
    to_image_secondary_ms: float
    to_screen_ms: float
    crop_copy_ms: float
    paint_ms: float

    def text(self) -> str:
        """표에 쓰는 한 줄 요약"""
        return (
            f"toImage 원본 {self.to_image_primary_ms:.1f}/결과 {self.to_image_secondary_ms:.1f}, "
            f"활성 화면 크롭 {self.crop_copy_ms:.1f}, 화면 축소 {self.to_screen_ms:.1f}, "
            f"캔버스 {self.paint_ms:.1f}ms"
        )


@dataclass(slots=True)
class RunResult:
    """측정 한 조건의 결과"""

    label: str
    rate: float
    primary: IntervalStats
    secondary: IntervalStats
    pairs: IntervalStats
    painted: IntervalStats
    heartbeat_p99_ms: float
    heartbeat_max_ms: float
    stalls: list[tuple[float, str]] = field(default_factory=list)
    shares: list[tuple[str, float]] = field(default_factory=list)
    seeks: dict[str, int] = field(default_factory=dict)
    cpu_process_percent: float = 0.0
    cpu_system_percent: float = 0.0
    load_cpu_percent: float = 0.0
    cost: FrameCost | None = None
    paints: PaintStrategies | None = None
    lag: LagStats | None = None


class _CpuTimes:
    """ctypes로 이 프로세스와 시스템 전체 CPU 시간을 읽음"""

    def __init__(self) -> None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.GetProcessTimes.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint64),
        ]
        kernel32.GetProcessTimes.restype = ctypes.c_int
        kernel32.GetSystemTimes.argtypes = [
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint64),
        ]
        kernel32.GetSystemTimes.restype = ctypes.c_int
        self._kernel32 = kernel32
        self._process_handle = ctypes.c_void_p(kernel32.GetCurrentProcess())
        self._last_wall = time.perf_counter()
        self._last_process = self._process_seconds()
        self._last_system = self._system_seconds()

    def _process_seconds(self) -> float:
        """이 프로세스가 쓴 누적 CPU 시간(초). 실패하면 0"""
        created = ctypes.c_uint64()
        exited = ctypes.c_uint64()
        kernel = ctypes.c_uint64()
        user = ctypes.c_uint64()
        if not self._kernel32.GetProcessTimes(
            self._process_handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return 0.0
        return (kernel.value + user.value) / 1e7

    def _system_seconds(self) -> tuple[float, float]:
        """시스템 전체의 (바쁜 시간, 전체 시간) 누적초"""
        idle = ctypes.c_uint64()
        kernel = ctypes.c_uint64()
        user = ctypes.c_uint64()
        if not self._kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return (0.0, 0.0)
        busy = float(kernel.value + user.value)
        return (busy, busy + float(idle.value))

    def sample(self) -> tuple[float, float]:
        """직전 표본 이후 이 프로세스와 시스템 전체의 CPU 점유율(%)"""
        now = time.perf_counter()
        busy, total = self._system_seconds()
        process = self._process_seconds()
        wall = max(now - self._last_wall, 1e-6)
        busy_delta = max(busy - self._last_system[0], 0.0)
        total_delta = max(total - self._last_system[1], 1e-6)
        process_percent = max(process - self._last_process, 0.0) / wall * 100.0
        self._last_wall, self._last_process, self._last_system = now, process, (busy, total)
        return process_percent, busy_delta / total_delta * 100.0


PROCESS_QUERY_LIMITED_INFORMATION: int = 0x1000


def process_cpu_seconds(pid: int) -> float:
    """다른 프로세스가 쓴 누적 CPU 시간(초). 열지 못하면 0"""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.GetProcessTimes.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.POINTER(ctypes.c_uint64),
    ]
    handle = ctypes.c_void_p(kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid))
    if not handle:
        return 0.0
    created = ctypes.c_uint64()
    exited = ctypes.c_uint64()
    kernel = ctypes.c_uint64()
    user = ctypes.c_uint64()
    try:
        if not kernel32.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)
        ):
            return 0.0
        return (kernel.value + user.value) / 1e7
    finally:
        kernel32.CloseHandle(handle)


class _LoadCpu:
    """배경 인코딩 자식 프로세스들이 쓴 CPU 점유율"""

    def __init__(self, processes: list[subprocess.Popen[bytes]]) -> None:
        self._pids: list[int] = [process.pid for process in processes]
        self._last_wall = time.perf_counter()
        self._last_total = self._total()

    def _total(self) -> float:
        return sum(process_cpu_seconds(pid) for pid in self._pids)

    def sample(self) -> float:
        """직전 표본 이후 자식 프로세스들의 CPU 점유율(%)"""
        now = time.perf_counter()
        total = self._total()
        wall = max(now - self._last_wall, 1e-6)
        percent = max(total - self._last_total, 0.0) / wall * 100.0
        self._last_wall, self._last_total = now, total
        return percent


class _StackSampler:
    """GUI 스레드 스택을 2ms마다 채집해 가장 안쪽 함수 비중을 세는 스레드

    - 앱 감시기와 같은 `main_thread_stack`을 써서 제품 진단 경로와 같은 스택을 봄
    - 채집 스레드는 Qt를 만지지 않음
    """

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._counts: Counter[str] = Counter()

    def start(self) -> None:
        """채집 스레드를 띄움"""
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="compare_sample", daemon=True)
        self._thread.start()

    def reset(self) -> None:
        """이번 구간 기록을 비움"""
        with self._lock:
            self._counts = Counter()

    def stop(self) -> None:
        """채집을 멈추고 스레드 종료를 기다림"""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=2.0)

    def shares(self) -> list[tuple[str, float]]:
        """가장 안쪽 함수별 비중(%), 많은 순"""
        with self._lock:
            total = sum(self._counts.values())
            rows = [(name, count / total * 100.0) for name, count in self._counts.most_common(TOP_SHARE_ROWS)]
        return rows if total else []

    def _run(self) -> None:
        while not self._stop.wait(SAMPLE_INTERVAL_SEC):
            leaf = last_frame_name(main_thread_stack())
            if leaf is None:
                continue
            with self._lock:
                self._counts[leaf] += 1


def last_frame_name(stack_text: str) -> str | None:
    """스택 문구의 가장 안쪽 함수 이름"""
    for line in reversed(stack_text.splitlines()):
        match = STACK_LEAF_RE.search(line)
        if match is not None:
            return match.group(1)
    return None


def nominal_ms(rate: float, fps: float) -> float:
    """배속에서 기대하는 프레임 간격(밀리초)"""
    return 1000.0 / max(fps * rate, 1.0)


class _StubExtractor:
    """정지 화면 추출을 FFmpeg 없이 즉시 끝내는 대체 실행기

    - 재생 측정 중 추출 스레드가 FFmpeg를 띄우지 않게 작은 BMP 프레임을 바로 돌려줌
    - 취소 요청이 오면 실제 실행기처럼 `InterruptedError`로 끝냄
    """

    def __init__(self) -> None:
        image = QImage(STUB_FRAME_PX, STUB_FRAME_PX, QImage.Format.Format_RGB888)
        image.fill(Qt.GlobalColor.black)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "BMP")
        self._bmp: bytes = bytes(buffer.data())
        buffer.close()

    def extract_pair(
        self,
        original: object,
        compared: object,
        *,
        time_sec: float,
        frame_width: int,
        frame_height: int,
        cancel_event: threading.Event,
    ) -> ExtractedFrames:
        """취소면 중단, 아니면 작은 검은 프레임 두 장을 돌려줌"""
        del original, compared, time_sec, frame_width, frame_height
        if cancel_event.is_set():
            raise InterruptedError
        return ExtractedFrames(self._bmp, self._bmp)

    def release_decoders(self) -> None:
        """메모리 디코더를 열지 않으므로 할 일 없음"""


class _PaintCounter(QObject):
    """캔버스의 실제 그리기(Paint) 이벤트 시각을 모으는 이벤트 필터"""

    def __init__(self) -> None:
        super().__init__()
        self.times: list[float] = []

    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        """Paint 이벤트면 시각을 남기고 넘김"""
        if event is not None and event.type() == QEvent.Type.Paint:
            self.times.append(time.perf_counter())
        return super().eventFilter(watched, event)


class _SeekJumpCounter(QObject):
    """재생 위치가 정상 진행보다 크게 튄 횟수를 세는 감시자

    - Qt 6 `QMediaPlayer`에는 시크 시작 신호가 없어, 위치가 배속 진행분보다 크게
      벗어나는 순간을 시크로 해석함(보정 시크 횟수 확인용)
    """

    def __init__(self, rate: float) -> None:
        super().__init__()
        self.count: int = 0
        self._rate: float = rate
        self._last_ms: float | None = None
        self._last_at: float = 0.0

    def reset(self) -> None:
        """세던 횟수와 직전 위치를 비움"""
        self.count = 0
        self._last_ms = None
        self._last_at = 0.0

    def on_position(self, position_ms: int) -> None:
        """위치 변화가 기대 진행분에서 벗어나면 시크로 셈"""
        now = time.perf_counter()
        if self._last_ms is None:
            self._last_ms, self._last_at = float(position_ms), now
            return
        expected = self._last_ms + (now - self._last_at) * 1000.0 * self._rate
        if abs(position_ms - expected) > SEEK_JUMP_MS:
            self.count += 1
        self._last_ms, self._last_at = float(position_ms), now


def build_plan(source: Path, part: Path, encoder: str, quality: float, ffprobe: str) -> EncodePlan:
    """제품 인자 빌더로 인코딩 계획을 만듦"""
    props, probe = extract_video_probe(str(source), source.name, False, ffprobe=ffprobe)
    return build_encode_plan(
        source_path=str(source),
        part_path=str(part),
        output_path=str(part),
        source_ext=source.suffix.lower().lstrip("."),
        encoder=encoder,
        quality=quality,
        fps=props.fps,
        layout=parse_stream_layout(probe),
        container_policy=CONTAINER_POLICY_KEEP,
        tag_value="",
    )


def encode_result(
    source: Path, target: Path, encoder: str, quality: float, ffmpeg: str, ffprobe: str, work: Path
) -> None:
    """제품 인자로 결과 파일을 인코딩하고 `.part`를 결과 이름으로 옮김"""
    part = target.with_name(target.name + ".part")
    args = build_ffmpeg_args(build_plan(source, part, encoder, quality, ffprobe), ffmpeg)
    print(f"결과 인코딩({encoder} q{quality:g}): {target.name}", flush=True)
    started = time.perf_counter()
    completed = subprocess.run(
        args,
        cwd=str(work),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0 or not part.exists():
        tail = completed.stderr.decode("utf-8", errors="replace")[-600:]
        raise SystemExit(f"결과 인코딩 실패({completed.returncode}): {tail}")
    os.replace(part, target)
    print(f"결과 인코딩 완료: {time.perf_counter() - started:.1f}초", flush=True)


def start_load(
    source: Path, encoder: str, quality: float, ffmpeg: str, ffprobe: str, work: Path
) -> subprocess.Popen[bytes]:
    """다른 임시 사본의 본 인코딩을 배경 부하로 띄움(진행 출력은 버림)"""
    part = work / f"load_{encoder}.part"
    if part.exists():
        part.unlink()
    args = build_ffmpeg_args(build_plan(source, part, encoder, quality, ffprobe), ffmpeg)
    return subprocess.Popen(
        args,
        cwd=str(work),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def run_loop(seconds: float) -> None:
    """지정 시간 동안 Qt 이벤트 루프를 돌림"""
    loop = QEventLoop()
    QTimer.singleShot(int(seconds * 1000), loop.quit)
    loop.exec()


def player_pair(engine: QObject) -> tuple[QMediaPlayer, QMediaPlayer | None]:
    """엔진이 만든 재생기 중 오디오가 붙은 주 재생기와 나머지 종 재생기"""
    players = engine.findChildren(QMediaPlayer)
    if not players:
        raise SystemExit("재생기를 찾지 못했습니다")
    primary = next((player for player in players if player.audioOutput() is not None), players[0])
    secondary = next((player for player in players if player is not primary), None)
    return primary, secondary


def sink_of(player: QMediaPlayer) -> QVideoSink:
    """재생기의 영상 싱크"""
    output = player.videoOutput()
    if not isinstance(output, QVideoSink):
        raise SystemExit("영상 싱크를 찾지 못했습니다")
    return output


@dataclass(slots=True)
class LagStats:
    """주 프레임이 도착할 때 종 재생기가 얼마나 뒤처져 있었는지"""

    samples: int
    median_ms: float
    p95_ms: float
    max_ms: float
    beyond_tolerance: int
    tolerance_ms: float

    def text(self) -> str:
        """표에 쓰는 한 줄 요약"""
        return (
            f"중앙 {self.median_ms:.1f}/p95 {self.p95_ms:.1f}/최대 {self.max_ms:.1f}ms, "
            f"허용 {self.tolerance_ms:.1f}ms 초과 {self.beyond_tolerance}/{self.samples}"
        )


def measure_lag(events: list[tuple[float, int, int]], fps: float) -> LagStats:
    """주 프레임이 올 때 가장 최근 종 프레임과의 시각 차이

    - 엔진은 종 프레임 최근 6장 중 1원본 프레임 안쪽만 짝으로 인정하므로,
      그 순간의 차이가 허용 폭을 넘으면 그 주 프레임은 버려짐
    """
    secondary: deque[int] = deque(maxlen=PAIR_BUFFER_FRAMES)
    gaps: list[float] = []
    tolerance = pair_tolerance_us(fps)
    for _at, side, start_us in events:
        if side == 1:
            secondary.append(max(start_us, 0))
            continue
        if not secondary:
            continue
        gaps.append(abs(max(start_us, 0) - secondary[-1]) / 1000.0)
    if not gaps:
        return LagStats(0, 0.0, 0.0, 0.0, 0, tolerance / 1000.0)
    ordered = sorted(gaps)
    return LagStats(
        samples=len(gaps),
        median_ms=statistics.median(ordered),
        p95_ms=percentile(ordered, 0.95),
        max_ms=ordered[-1],
        beyond_tolerance=sum(1 for value in gaps if value * 1000.0 > tolerance),
        tolerance_ms=tolerance / 1000.0,
    )


def time_to_image(frames: list[QVideoFrame]) -> float:
    """다른 디코딩 프레임들의 이미지 변환 1회 비용 중앙값(밀리초)

    - 같은 프레임을 두 번 바꾸면 Qt가 변환 결과를 재사용하므로 매번 다른 프레임을 씀
    """
    times: list[float] = []
    for frame in frames:
        started = time.perf_counter()
        frame.toImage()
        times.append((time.perf_counter() - started) * 1000.0)
    return statistics.median(times) if times else 0.0


@dataclass(slots=True)
class PaintStrategies:
    """캔버스가 프레임 한 쌍을 그리는 방식별 1회 비용(밀리초)"""

    split_current: float
    split_prescaled: float
    side_current: float
    side_prescaled: float

    def text(self) -> str:
        """표에 쓰는 한 줄 요약"""
        return (
            f"세로 분할 현재 {self.split_current:.1f}/미리 축소 {self.split_prescaled:.1f}, "
            f"좌우 비교 현재 {self.side_current:.1f}/미리 축소 {self.side_prescaled:.1f}"
        )


def _time_paints(canvas: FrameCompareCanvas, images: tuple[QImage, QImage], *, prescaled: bool) -> float:
    """캔버스 한 번 그리기 비용(밀리초). prescaled면 화면 크기로 미리 줄인 이미지를 그림"""
    if prescaled:
        scaled = tuple(
            image.scaled(
                canvas.width(),
                canvas.height(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            for image in images
        )
        canvas.set_images(*scaled)
    else:
        canvas.set_images(*images)
    canvas.repaint()
    started = time.perf_counter()
    for _ in range(MICROBENCH_REPEATS):
        canvas.repaint()
    return (time.perf_counter() - started) / MICROBENCH_REPEATS * 1000.0


def paint_strategies(canvas: FrameCompareCanvas, images: tuple[QImage, QImage]) -> PaintStrategies:
    """세로 분할, 좌우 비교 각각에서 지금 그리기와 화면 크기 사전 축소의 1회 비용"""
    canvas.set_mode(MODE_SPLIT)
    split_current = _time_paints(canvas, images, prescaled=False)
    split_prescaled = _time_paints(canvas, images, prescaled=True)
    canvas.set_mode(MODE_SIDE)
    side_current = _time_paints(canvas, images, prescaled=False)
    side_prescaled = _time_paints(canvas, images, prescaled=True)
    canvas.set_mode(MODE_SPLIT)
    return PaintStrategies(split_current, split_prescaled, side_current, side_prescaled)


def time_crop_copy(images: tuple[QImage, QImage], crop: ActiveFrame) -> float:
    """활성 화면 크롭 복사 1회 비용(밀리초). 재생 엔진이 짝을 만들 때마다 하는 일"""
    started = time.perf_counter()
    for _ in range(MICROBENCH_REPEATS):
        for image in images:
            crop_active_frame(image, crop)
    return (time.perf_counter() - started) / MICROBENCH_REPEATS * 1000.0


def frame_cost(
    primary_frames: list[QVideoFrame],
    secondary_frames: list[QVideoFrame],
    canvas: FrameCompareCanvas,
    images: tuple[QImage, QImage],
    crop: ActiveFrame,
) -> tuple[FrameCost, PaintStrategies]:
    """프레임 한 쌍을 화면에 올리는 비용과 그리기 방식별 비용(밀리초)"""
    started = time.perf_counter()
    for image in images:
        image.scaled(
            canvas.width(),
            canvas.height(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    to_screen = (time.perf_counter() - started) * 1000.0
    strategies = paint_strategies(canvas, images)
    cost = FrameCost(
        to_image_primary_ms=time_to_image(primary_frames),
        to_image_secondary_ms=time_to_image(secondary_frames),
        to_screen_ms=to_screen,
        crop_copy_ms=time_crop_copy(images, crop),
        paint_ms=strategies.split_current,
    )
    return cost, strategies


def make_session(original: Path, result: Path, ffprobe: str) -> tuple[CompareSession, float]:
    """결과 비교 세션과 원본 FPS를 만듦(제품 계획 빌더 사용)"""
    original_props = extract_video_probe(str(original), original.name, False, ffprobe=ffprobe)[0]
    result_props = extract_video_probe(str(result), result.name, False, ffprobe=ffprobe)[0]
    plan: ComparePlan = resolve_compare_plan(
        source_path=str(original),
        width=original_props.width,
        height=original_props.height,
        size_bytes=original.stat().st_size,
        result=result_target(
            str(result),
            width=result_props.width,
            height=result_props.height,
            size_bytes=result.stat().st_size,
        ),
        candidate_tier=None,
        active_frame=None,
        result_crop=None,
    )
    session = CompareSession(
        plan=plan,
        duration_sec=original_props.duration,
        fps=original_props.fps,
        filename=original.name,
        position_sec=0.0,
        scores=(),
        width=original_props.width,
        height=original_props.height,
        source_path=str(original),
    )
    return session, original_props.fps


def build_view() -> tuple[FrameCompareView, FrameCompareCanvas]:
    """화질 비교 뷰를 실제 창으로 만들고 캔버스를 찾음"""
    view = FrameCompareView(
        _StubExtractor(),
        lambda: SEEK_SECONDS,
        lambda: dict(DEFAULT_SHORTCUTS),
        lambda: True,
        lambda: False,
    )
    view.apply_theme(DARK_PALETTE)
    view.resize(WINDOW_WIDTH_PX, WINDOW_HEIGHT_PX)
    view.show()
    QApplication.processEvents()
    canvas = view.findChild(FrameCompareCanvas)
    if canvas is None:
        raise SystemExit("캔버스를 찾지 못했습니다")
    return view, canvas


def measure_run(
    *,
    label: str,
    rate: float,
    session: CompareSession,
    fps: float,
    loads: list[subprocess.Popen[bytes]],
    collect_sec: float,
    warmup_sec: float,
) -> RunResult:
    """한 조건을 재생하며 GUI 지연, 양쪽 프레임 간격, 그리기 간격, CPU를 잼"""
    view, canvas = build_view()
    view.set_playback_rate(rate)
    # - 클립 끝을 넘으면 프레임이 끊기므로 고배속은 앞쪽에서 시작해 수집 구간을 클립 안에 둠
    view.load_session(replace(session, position_sec=RATE_START_SEC))
    QApplication.processEvents()
    engine = view.findChild(ComparePlaybackEngine)
    if engine is None:
        raise SystemExit("재생 엔진을 찾지 못했습니다")
    primary, secondary = player_pair(engine)
    if secondary is None:
        raise SystemExit("종 재생기를 찾지 못했습니다")
    primary_frames: list[float] = []
    secondary_frames: list[float] = []
    raw_frames: dict[str, list[QVideoFrame]] = {}
    pair_images: list[QImage] = []
    pair_times: list[float] = []
    events: list[tuple[float, int, int]] = []
    primary_seek = _SeekJumpCounter(rate)
    secondary_seek = _SeekJumpCounter(rate)

    def watch_frames(key: str, bucket: list[float], starts: list[int], side: int):
        def on_frame(frame: QVideoFrame) -> None:
            if not frame.isValid():
                return
            bucket.append(time.perf_counter())
            starts.append(frame.startTime())
            events.append((time.perf_counter(), side, frame.startTime()))
            bucket_frames = raw_frames.setdefault(key, [])
            if len(bucket_frames) < COST_SAMPLE_FRAMES:
                bucket_frames.append(QVideoFrame(frame))

        return on_frame

    def watch_pair(original: object, compared: object) -> None:
        del compared
        if not isinstance(original, QImage):
            return
        pair_times.append(time.perf_counter())
        if not pair_images:
            pair_images.append(original.copy())

    primary_starts: list[int] = []
    secondary_starts: list[int] = []
    sink_of(primary).videoFrameChanged.connect(watch_frames("primary", primary_frames, primary_starts, 0))
    sink_of(secondary).videoFrameChanged.connect(watch_frames("secondary", secondary_frames, secondary_starts, 1))
    primary.positionChanged.connect(primary_seek.on_position)
    secondary.positionChanged.connect(secondary_seek.on_position)
    engine.frames_ready.connect(watch_pair)
    paint = _PaintCounter()
    canvas.installEventFilter(paint)

    stalls: list[tuple[float, str]] = []
    watchdog = MainThreadWatchdog(
        StallDetector(sink=lambda elapsed, stack: stalls.append((elapsed, last_frame_name(stack) or "?")))
    )
    watchdog.start()
    beats: list[float] = []
    beat = QTimer()
    beat.setInterval(HEARTBEAT_INTERVAL_MS)
    beat.timeout.connect(lambda: (beats.append(time.perf_counter()), watchdog.beat()))
    beat.start()
    app_watchdog = MainThreadWatchdog(StallDetector())
    app_watchdog.start()
    app_beat = QTimer()
    app_beat.setInterval(WATCHDOG_BEAT_MS)
    app_beat.timeout.connect(app_watchdog.beat)
    app_beat.start()
    sampler = _StackSampler()
    sampler.start()
    cpu = _CpuTimes()
    load_cpu = _LoadCpu(loads)

    view.start_playback()
    run_loop(warmup_sec)
    primary_frames.clear()
    secondary_frames.clear()
    primary_starts.clear()
    secondary_starts.clear()
    events.clear()
    paint.times.clear()
    pair_times.clear()
    stalls.clear()
    primary_seek.reset()
    secondary_seek.reset()
    beats.clear()
    sampler.reset()
    cpu.sample()
    load_cpu.sample()
    run_loop(collect_sec)
    process_percent, system_percent = cpu.sample()
    load_process_percent = load_cpu.sample()
    beat_gaps = [(b - a) * 1000.0 for a, b in itertools.pairwise(beats)]
    result = RunResult(
        label=label,
        rate=rate,
        primary=interval_stats(primary_frames),
        secondary=interval_stats(secondary_frames),
        pairs=interval_stats(pair_times),
        painted=interval_stats(paint.times),
        heartbeat_p99_ms=percentile(beat_gaps, 0.99),
        heartbeat_max_ms=max(beat_gaps, default=0.0),
        stalls=list(stalls),
        shares=sampler.shares(),
        seeks={"primary": primary_seek.count, "secondary": secondary_seek.count},
        cpu_process_percent=process_percent,
        cpu_system_percent=system_percent,
        load_cpu_percent=load_process_percent,
    )
    view.pause_playback()
    run_loop(0.2)
    beat.stop()
    app_beat.stop()
    sampler.stop()
    watchdog.stop()
    app_watchdog.stop()
    canvas.removeEventFilter(paint)
    for load in loads:
        if load.poll() is None:
            load.kill()
            load.wait(timeout=10)
    frames_primary = raw_frames.get("primary", [])
    frames_secondary = raw_frames.get("secondary", [])
    if frames_primary and frames_secondary and pair_images:
        image = pair_images[0]
        result.cost, result.paints = frame_cost(
            frames_primary,
            frames_secondary,
            canvas,
            (image, image),
            ActiveFrame(image.width(), image.height(), 0, 0),
        )
    result.lag = measure_lag(events, fps)
    view.stop_playback()
    view.close()
    view.deleteLater()
    QApplication.processEvents()
    return result


def print_report(results: list[RunResult], fps: float) -> None:
    """측정 결과를 표와 근거 주석으로 출력"""
    print()
    print(
        "| 조건 | 주 재생기(원본) 프레임 | 종 재생기(결과) 프레임 | 엔진 쌍 | 캔버스 그리기 | GUI 지연 p99/최대 | 멈춤 로그 |"
    )
    print("| :--- | :--- | :--- | :--- | :--- | ---: | ---: |")
    for item in results:
        print(
            f"| {item.label} | {item.primary.text()} | {item.secondary.text()} | {item.pairs.text()} | "
            f"{item.painted.text()} | {item.heartbeat_p99_ms:.1f}/{item.heartbeat_max_ms:.1f}ms | "
            f"{len(item.stalls)}건 |"
        )
    print()
    print("| 조건 | 프로세스 CPU | 시스템 CPU | 배경 인코딩 CPU | 보정 시크(주/종) |")
    print("| :--- | ---: | ---: | ---: | ---: |")
    for item in results:
        seeks = f"{item.seeks.get('primary', 0)}/{item.seeks.get('secondary', 0)}"
        print(
            f"| {item.label} | {item.cpu_process_percent:.0f}% | {item.cpu_system_percent:.0f}% | "
            f"{item.load_cpu_percent:.0f}% | {seeks} |"
        )
    print()
    print("| 조건 | GUI 스레드 머문 함수(표본 비중) |")
    print("| :--- | :--- |")
    for item in results:
        shares = ", ".join(f"{name} {value:.0f}%" for name, value in item.shares) or "-"
        print(f"| {item.label} | {shares} |")
    print()
    print()
    lags = [(item.label, item.lag) for item in results if item.lag is not None]
    if lags:
        print("| 조건 | 주 프레임 도착 때 종 재생기 시각 차 |")
        print("| :--- | :--- |")
        for label, lag in lags:
            assert lag is not None
            print(f"| {label} | {lag.text()} |")
        print()
    costs = [(item.label, item.cost) for item in results if item.cost is not None]
    if costs:
        print("| 조건 | 프레임 한 장 변환/축소/그리기 |")
        print("| :--- | :--- |")
        for label, cost in costs:
            assert cost is not None
            print(f"| {label} | {cost.text()} |")
        print()
    paints = [(item.label, item.paints) for item in results if item.paints is not None]
    if paints:
        print("| 조건 | 캔버스 그리기 방식별 비용 |")
        print("| :--- | :--- |")
        for label, strategy in paints:
            assert strategy is not None
            print(f"| {label} | {strategy.text()} |")
        print()
    print("| 조건 | 기대 간격 | 멈춤 스택 |")
    print("| :--- | ---: | :--- |")
    for item in results:
        stacks = ", ".join(f"{elapsed:.2f}초/{name}" for elapsed, name in item.stalls) or "-"
        print(f"| {item.label} | {nominal_ms(item.rate, fps):.1f}ms | {stacks} |")
    print(flush=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """명령줄 인자 해석"""
    parser = argparse.ArgumentParser(description="화질 비교 결과 재생 끊김 실측")
    parser.add_argument("--ref-dir", type=Path, required=True, help="클립 폴더(읽기만 함)")
    parser.add_argument("--clip", default="video10", help="클립 이름 접두사")
    parser.add_argument("--rates", default="1,5", help="쉼표 구분 재생 배속")
    parser.add_argument("--modes", default="idle,encode", help="쉼표 구분 측정 조건(idle, encode)")
    parser.add_argument("--load-encoders", default="hevc_nvenc", help="배경 부하 인코더 목록")
    parser.add_argument("--encoder", default="hevc_nvenc", help="결과 인코딩 인코더")
    parser.add_argument("--quality", type=float, default=DEFAULT_QUALITY, help="결과 인코딩 품질값")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg 실행 파일")
    parser.add_argument("--ffprobe", default="ffprobe", help="FFprobe 실행 파일")
    parser.add_argument("--out-dir", type=Path, default=None, help="임시 작업 폴더(기본 시스템 임시 폴더)")
    parser.add_argument("--repeat", type=int, default=1, help="조건마다 반복 횟수")
    parser.add_argument("--keep-files", action="store_true", help="임시 사본과 결과를 지우지 않음")
    return parser.parse_args(argv)


def select_clip(ref_dir: Path, prefix: str) -> Path:
    """접두사에 맞는 첫 클립"""
    candidates = sorted(path for path in ref_dir.iterdir() if path.is_file() and path.name.startswith(prefix))
    if not candidates:
        raise SystemExit(f"클립을 찾지 못했습니다: {ref_dir} / {prefix}")
    return candidates[0]


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점"""
    args = parse_args(argv)
    if not args.ref_dir.is_dir():
        raise SystemExit(f"클립 폴더가 없습니다: {args.ref_dir}")
    owned = args.out_dir is None
    work_root = Path(tempfile.mkdtemp(prefix="compare_playback_")) if owned else args.out_dir
    assert work_root is not None
    work_root.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    clip = select_clip(args.ref_dir, args.clip)
    print(f"클립 경로 {clip.resolve()} {clip.stat().st_size}바이트", flush=True)
    original = work_root / f"original{clip.suffix}"
    load_copy = work_root / f"load{clip.suffix}"
    result = work_root / f"result{clip.suffix}"
    shutil.copyfile(clip, original)
    shutil.copyfile(clip, load_copy)
    encode_result(original, result, args.encoder, args.quality, args.ffmpeg, args.ffprobe, work_root)
    session, fps = make_session(original, result, args.ffprobe)
    print(f"클립 {clip.name}: {session.width}x{session.height} {fps:g}fps {session.duration_sec:.1f}초", flush=True)
    modes = tuple(part.strip() for part in args.modes.split(",") if part.strip())
    rates = tuple(float(part) for part in args.rates.split(",") if part.strip())
    encoders = tuple(part.strip() for part in args.load_encoders.split(",") if part.strip())
    results: list[RunResult] = []
    for mode in modes:
        for rate in rates:
            running: list[subprocess.Popen[bytes]] = []
            if mode == "encode":
                running = [
                    start_load(load_copy, encoder, args.quality, args.ffmpeg, args.ffprobe, work_root)
                    for encoder in encoders
                ]
                time.sleep(1.0)
            label = LABEL_TEMPLATE.format(load=mode, rate=rate)
            # - 고배속은 같은 클립을 빨리 지나가므로 시작 지점과 수집 구간을 클립 안쪽으로 줄임
            budget = session.duration_sec / rate - RATE_START_SEC - COLLECT_MARGIN_SEC
            collect_sec = min(COLLECT_SEC, max(budget - WARMUP_SEC, 2.0))
            warmup_sec = min(WARMUP_SEC, max(budget - collect_sec, 0.5))
            for attempt in range(max(args.repeat, 1)):
                if mode == "encode" and attempt:
                    for process in running:
                        if process.poll() is None:
                            process.kill()
                            process.wait(timeout=10)
                    running = [
                        start_load(load_copy, encoder, args.quality, args.ffmpeg, args.ffprobe, work_root)
                        for encoder in encoders
                    ]
                    time.sleep(1.0)
                print(f"측정: {label}" + ("" if args.repeat == 1 else f" #{attempt + 1}"), flush=True)
                results.append(
                    measure_run(
                        label=label,
                        rate=rate,
                        session=session,
                        fps=fps,
                        loads=running,
                        collect_sec=collect_sec,
                        warmup_sec=warmup_sec,
                    )
                )
    print_report(results, fps)
    app.quit()
    if owned:
        shutil.rmtree(work_root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

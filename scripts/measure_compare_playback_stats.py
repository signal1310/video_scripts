"""화질 비교 재생 실측의 프레임 도착 간격과 백분위 요약

- 실측 스크립트(`measure_compare_playback`)의 표 행과 GUI 하트비트 지연 요약이 함께 씀
- 사람이 끊김으로 느끼는 50ms/200ms 초과 간격을 따로 셈
- 재생기 미디어 시각 기울기, 쌍 싱크 오차, 주/종 시각 차 요약도 여기서 만듬
"""

from __future__ import annotations

import bisect
import itertools
import re
import statistics
from collections import deque
from dataclasses import dataclass, field

GAP_NOTICEABLE_MS: float = 50.0
GAP_STUTTER_MS: float = 200.0
# - GUI 스레드 스택 문구에서 가장 안쪽 함수 이름을 뽑는 꼴(`, in 이름`으로 끝나는 줄)
STACK_LEAF_RE: re.Pattern[str] = re.compile(r", in (\w+)\s*$")


@dataclass(slots=True)
class IntervalStats:
    """도착 간격 요약: 초당 장수, 중앙/p95/최대 간격, 50ms/200ms 넘긴 끊김 수"""

    count: int
    per_sec: float
    median_ms: float
    p95_ms: float
    max_ms: float
    over_50ms: int
    over_200ms: int

    def text(self) -> str:
        """표에 쓰는 한 줄 요약. 초당 장수 옆에 표본 수를 같이 남겨 0과 1을 구분"""
        return (
            f"표본 {self.count}, {self.per_sec:.1f}/s 중앙 {self.median_ms:.1f}/p95 {self.p95_ms:.1f}"
            f"/최대 {self.max_ms:.1f}ms, 50ms+ {self.over_50ms}, 200ms+ {self.over_200ms}"
        )


def interval_stats(times: list[float]) -> IntervalStats:
    """도착 시각 목록의 간격 요약. 사람이 끊김으로 느끼는 50ms/200ms 초과 간격을 따로 셈

    - 표본이 0장이면 count 0, 1장이면 count 1로 남기고, 간격을 만들 수 없으므로 나머지는 0
    - 표본 수를 0으로 접으면 한 번도 안 나온 것과 한 번만 나온 것을 로그로 가를 수 없음
    """
    if len(times) < 2:
        return IntervalStats(len(times), 0.0, 0.0, 0.0, 0.0, 0, 0)
    deltas = [(b - a) * 1000.0 for a, b in itertools.pairwise(times)]
    elapsed = times[-1] - times[0]
    ordered = sorted(deltas)
    return IntervalStats(
        count=len(times),
        per_sec=(len(times) - 1) / elapsed if elapsed > 0 else 0.0,
        median_ms=statistics.median(ordered),
        p95_ms=percentile(ordered, 0.95),
        max_ms=ordered[-1],
        over_50ms=sum(1 for value in deltas if value > GAP_NOTICEABLE_MS),
        over_200ms=sum(1 for value in deltas if value > GAP_STUTTER_MS),
    )


def percentile(values: list[float], fraction: float) -> float:
    """오름차순 값 목록의 백분위"""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round((len(ordered) - 1) * fraction))
    return ordered[index]


@dataclass(slots=True)
class SlopeStats:
    """한 재생기의 미디어 시각 기울기(재생 배속 대비 실제 진행)

    - `slope`가 1이면 벽시계와 같은 속도로 미디어 시각이 흐름. 5x에서 5 근처여야 함
    - 미디어 시각이 되돌아간 횟수(`backward`)는 보정 시크나 디코더 밀림의 흔적
    """

    samples: int
    slope: float
    distinct_times: int
    duplicate_ratio: float
    backward: int

    def text(self, rate: float) -> str:
        """표에 쓰는 한 줄 요약"""
        return (
            f"기울기 {self.slope:.3f}(기대 {rate:g}), 표본 {self.samples}, "
            f"고유 시각 {self.distinct_times}, 중복 {self.duplicate_ratio * 100.0:.1f}%, "
            f"역행 {self.backward}"
        )


def media_slope(samples: list[tuple[float, float]]) -> SlopeStats:
    """(벽시계 초, 미디어 초) 표본의 기울기와 중복, 역행을 요약

    - 기울기는 첫 표본과 마지막 표본의 차이 비율. 시작, 끝 한 점의 튐에 흔들리지 않도록
      전체 구간을 쓰고, 중복 비율은 연속 표본에서 같은 미디어 시각이 반복된 비율
    """
    if len(samples) < 2:
        return SlopeStats(0, 0.0, 0, 0.0, 0)
    wall_span = samples[-1][0] - samples[0][0]
    media_span = samples[-1][1] - samples[0][1]
    slope = media_span / wall_span if wall_span > 0 else 0.0
    times = [media for _wall, media in samples]
    repeats = sum(1 for previous, current in itertools.pairwise(times) if current == previous)
    return SlopeStats(
        samples=len(samples),
        slope=slope,
        distinct_times=len(set(times)),
        duplicate_ratio=repeats / max(len(times) - 1, 1),
        backward=sum(1 for previous, current in itertools.pairwise(times) if current < previous),
    )


@dataclass(slots=True)
class SyncStats:
    """내보낸 짝의 두 프레임 시작 시각 차이"""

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


def pair_sync(
    events: list[tuple[float, int, int]],
    pair_times: list[float],
    *,
    tolerance_us: float,
    buffer_frames: int,
) -> SyncStats:
    """내보낸 짝마다 두 프레임 시작 시각 차를 복원해 요약(밀리초)

    - 엔진은 주 프레임 신호가 올 때 그때 보관 중인 종 프레임 몇 장 중 시작 시각이 가장 가까운
      한 장을 골라 짝을 내보내므로, 짝이 나온 시각 직전의 주 프레임과 종 프레임 목록으로 같은
      선택을 다시 계산함. 사설 속성을 읽지 않고 공개 신호만으로 재현하는 근사
    """
    primary_times = [(at, max(start, 0)) for at, side, start in events if side == 0]
    secondary_times = [(at, max(start, 0)) for at, side, start in events if side == 1]
    if not primary_times or not secondary_times:
        return SyncStats(0, 0.0, 0.0, 0.0, 0, tolerance_us / 1000.0)
    primary_walls = [at for at, _start in primary_times]
    gaps: list[float] = []
    for pair_at in pair_times:
        index = bisect.bisect_right(primary_walls, pair_at) - 1
        if index < 0:
            continue
        primary_start = primary_times[index][1]
        recent = [start for at, start in secondary_times if at <= pair_at][-buffer_frames:]
        if not recent:
            continue
        closest = min(recent, key=lambda start: abs(start - primary_start))
        gaps.append(abs(primary_start - closest) / 1000.0)
    if not gaps:
        return SyncStats(0, 0.0, 0.0, 0.0, 0, tolerance_us / 1000.0)
    ordered = sorted(gaps)
    return SyncStats(
        samples=len(gaps),
        median_ms=statistics.median(ordered),
        p95_ms=percentile(ordered, 0.95),
        max_ms=ordered[-1],
        beyond_tolerance=sum(1 for value in gaps if value * 1000.0 > tolerance_us),
        tolerance_ms=tolerance_us / 1000.0,
    )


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


def measure_lag(events: list[tuple[float, int, int]], tolerance_us: float, buffer_frames: int) -> LagStats:
    """주 프레임이 올 때 가장 최근 종 프레임과의 시각 차이

    - 엔진은 종 프레임 최근 몇 장 중 허용 폭 안쪽만 짝으로 인정하므로,
      그 순간의 차이가 허용 폭을 넘으면 그 주 프레임은 버려짐
    """
    secondary: deque[int] = deque(maxlen=buffer_frames)
    gaps: list[float] = []
    for _at, side, start_us in events:
        if side == 1:
            secondary.append(max(start_us, 0))
            continue
        if not secondary:
            continue
        gaps.append(abs(max(start_us, 0) - secondary[-1]) / 1000.0)
    if not gaps:
        return LagStats(0, 0.0, 0.0, 0.0, 0, tolerance_us / 1000.0)
    ordered = sorted(gaps)
    return LagStats(
        samples=len(gaps),
        median_ms=statistics.median(ordered),
        p95_ms=percentile(ordered, 0.95),
        max_ms=ordered[-1],
        beyond_tolerance=sum(1 for value in gaps if value * 1000.0 > tolerance_us),
        tolerance_ms=tolerance_us / 1000.0,
    )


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


def media_samples(arrivals: list[float], starts: list[int]) -> list[tuple[float, float]]:
    """(도착 벽시계 초, 미디어 시각 초) 표본. 시작 시각을 모르는 프레임은 뺌"""
    return [(at, start / 1e6) for at, start in zip(arrivals, starts, strict=False) if start >= 0]


@dataclass(slots=True)
class GateStats:
    """주 프레임 도착 때 짝 후보가 있었는지와 실제 내보낸 수

    - 엔진은 도착마다 후보를 고른 뒤 중복/갱신 간격 게이트로 최대 한 쌍만 내보냄
    - 후보가 있던 도착 수와 내보낸 수의 차가 그 두 게이트에서 버린 양
    """

    arrivals: int
    with_candidate: int
    emitted: int

    def dropped(self) -> int:
        """후보가 있었는데 내보내지 않은 도착 수(중복 또는 간격 미달)"""
        return max(self.with_candidate - self.emitted, 0)

    def text(self) -> str:
        """표에 쓰는 한 줄 요약"""
        return (
            f"도착 {self.arrivals}, 후보 있음 {self.with_candidate}, "
            f"내보냄 {self.emitted}, 버림 {self.dropped()}"
        )


def gate_stats(
    events: list[tuple[float, int, int]],
    pair_times: list[float],
    *,
    tolerance_us: float,
    buffer_frames: int,
) -> GateStats:
    """공개 신호만으로 짝 후보 도착과 내보낸 수를 복원

    - 엔진은 주/종 어느 쪽 프레임이 와도 그때 보관 중인 반대쪽 프레임으로 짝을 시도하므로,
      양쪽 도착을 모두 기회로 셈
    - 엔진 사설 상태를 읽지 않고, 두 싱크가 보낸 프레임 시작 시각과 내보낸 쌍 시각으로
      같은 판정(허용 폭 안에 들어오는 반대쪽 프레임이 있는지)을 다시 셈
    - 후보 기회와 내보낸 수의 차가 중복/원본 시각 단계 게이트에서 버린 양
    """
    primary_seen = False
    secondary: deque[int] = deque(maxlen=buffer_frames)
    arrivals = 0
    with_candidate = 0
    for _at, side, start_us in events:
        if side == 1:
            secondary.append(max(start_us, 0))
            if primary_seen:
                arrivals += 1
                with_candidate += 1
            continue
        arrivals += 1
        primary_seen = True
        primary_us = max(start_us, 0)
        if any(abs(primary_us - value) <= tolerance_us for value in secondary):
            with_candidate += 1
    return GateStats(arrivals, with_candidate, len(pair_times))


@dataclass(slots=True)
class DecodeEvidence:
    """한 재생기가 실제로 받은 프레임의 픽셀 형식과 핸들 종류별 장수

    - 소프트웨어 디코딩은 `Format_YUV420P`, d3d11va/d3d12va는 `Format_NV12`로 옴
    - 환경 변수만 보고 하드웨어 선택을 단정하지 않도록 실제 프레임 형식을 함께 남김
    """

    pixels: dict[str, int]
    handles: dict[str, int]

    def text(self) -> str:
        """표에 쓰는 한 줄 요약"""
        pixels = ", ".join(f"{name} {count}" for name, count in sorted(self.pixels.items())) or "-"
        handles = ", ".join(f"{name} {count}" for name, count in sorted(self.handles.items())) or "-"
        return f"{pixels} / 핸들 {handles}"


@dataclass(slots=True)
class RunHw:
    """조건 한 번의 재생기별 디코딩 실측과 동기화 요약"""

    env_value: str
    primary: DecodeEvidence
    secondary: DecodeEvidence
    primary_slope: SlopeStats
    secondary_slope: SlopeStats
    sync: SyncStats
    logs: list[str] = field(default_factory=list)

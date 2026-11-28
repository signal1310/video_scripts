"""화질 비교 재생 실측의 프레임 도착 간격과 백분위 요약

- 실측 스크립트(`measure_compare_playback`)의 표 행과 GUI 하트비트 지연 요약이 함께 씀
- 사람이 끊김으로 느끼는 50ms/200ms 초과 간격을 따로 셈
"""

from __future__ import annotations

import itertools
import statistics
from dataclasses import dataclass

GAP_NOTICEABLE_MS: float = 50.0
GAP_STUTTER_MS: float = 200.0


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
        """표에 쓰는 한 줄 요약"""
        return (
            f"{self.per_sec:.1f}/s 중앙 {self.median_ms:.1f}/p95 {self.p95_ms:.1f}"
            f"/최대 {self.max_ms:.1f}ms, 50ms+ {self.over_50ms}, 200ms+ {self.over_200ms}"
        )


def interval_stats(times: list[float]) -> IntervalStats:
    """도착 시각 목록의 간격 요약. 사람이 끊김으로 느끼는 50ms/200ms 초과 간격을 따로 셈"""
    if len(times) < 2:
        return IntervalStats(0, 0.0, 0.0, 0.0, 0.0, 0, 0)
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

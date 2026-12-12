"""BD-Rate 계산과 채택 판정의 순수 함수

- 곡선 입력은 `(kbps, 지표)` 점 목록이며, 지표는 화질 축(클수록 좋음)으로 정렬해 씀
- 로그 비트레이트를 화질 축에서 PCHIP(Fritsch-Carlson)로 보간해 겹치는 화질 구간에서 차를 적분
- 판정 순서는 `docs/plans/done/video-engineering-policy/PLAN.md` 4.3절 표를 그대로 따름
"""

from __future__ import annotations

import bisect
import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

MIN_POINTS: int = 4
MIN_OVERLAP_RATIO: float = 0.5
TRAPEZOIDS: int = 400
BASE_FACTOR: float = 10.0
PERCENT: float = 100.0

Point = tuple[float, float]


def clean_points(points: Sequence[Point]) -> list[Point]:
    """지표 순으로 정렬한 뒤 두 축이 모두 엄격히 증가하는 점만 남김

    - kbps나 지표가 이전 점보다 크지 않은 점은 버림(화질이 100 근처에서 눌린 점 제거)
    """
    ordered = sorted(points, key=lambda point: point[1])
    kept: list[Point] = []
    previous: Point | None = None
    for kbps, metric in ordered:
        if kbps <= 0:
            continue
        if previous is None or (kbps > previous[0] and metric > previous[1]):
            kept.append((kbps, metric))
            previous = (kbps, metric)
    return kept


def _edge_slope(h_first: float, h_second: float, delta_first: float, delta_second: float) -> float:
    """PCHIP 끝점 기울기(3점 한쪽 차분). 부호가 어긋나거나 과대하면 Fritsch-Carlson 규칙으로 제한"""
    slope = ((2.0 * h_first + h_second) * delta_first - h_first * delta_second) / (h_first + h_second)
    if slope * delta_first <= 0:
        return 0.0
    if delta_first * delta_second < 0 and abs(slope) > abs(3.0 * delta_first):
        return 3.0 * delta_first
    return slope


def _pchip_slopes(xs: Sequence[float], ys: Sequence[float]) -> list[float]:
    """Fritsch-Carlson 단조 보간 기울기 목록"""
    count = len(xs)
    spacing = [xs[index + 1] - xs[index] for index in range(count - 1)]
    delta = [(ys[index + 1] - ys[index]) / spacing[index] for index in range(count - 1)]
    if count == 2:
        return [delta[0], delta[0]]
    slopes = [0.0] * count
    for index in range(1, count - 1):
        before = delta[index - 1]
        after = delta[index]
        if before == 0.0 or after == 0.0 or (before > 0) != (after > 0):
            slopes[index] = 0.0
            continue
        weight_before = 2.0 * spacing[index] + spacing[index - 1]
        weight_after = spacing[index] + 2.0 * spacing[index - 1]
        slopes[index] = (weight_before + weight_after) / (weight_before / before + weight_after / after)
    slopes[0] = _edge_slope(spacing[0], spacing[1], delta[0], delta[1])
    slopes[-1] = _edge_slope(spacing[-1], spacing[-2], delta[-1], delta[-2])
    return slopes


class Pchip:
    """(지표, 로그 비트레이트) 점들의 단조 3차 보간"""

    def __init__(self, xs: Sequence[float], ys: Sequence[float]) -> None:
        self._xs: list[float] = list(xs)
        self._ys: list[float] = list(ys)
        self._slopes: list[float] = _pchip_slopes(self._xs, self._ys)

    def __call__(self, x: float) -> float:
        """x 위치의 보간값. 범위 밖은 끝값으로 고정"""
        if x <= self._xs[0]:
            return self._ys[0]
        if x >= self._xs[-1]:
            return self._ys[-1]
        index = min(max(bisect.bisect_right(self._xs, x) - 1, 0), len(self._xs) - 2)
        spacing = self._xs[index + 1] - self._xs[index]
        t = (x - self._xs[index]) / spacing
        t2 = t * t
        t3 = t2 * t
        h00 = 2.0 * t3 - 3.0 * t2 + 1.0
        h10 = t3 - 2.0 * t2 + t
        h01 = -2.0 * t3 + 3.0 * t2
        h11 = t3 - t2
        return (
            h00 * self._ys[index]
            + h10 * spacing * self._slopes[index]
            + h01 * self._ys[index + 1]
            + h11 * spacing * self._slopes[index + 1]
        )


def _curve(points: Sequence[Point]) -> tuple[list[float], Pchip] | None:
    """정리된 점에서 지표 좌표와 로그 비트레이트 보간기를 만듦. 4점 미만이면 None"""
    cleaned = clean_points(points)
    if len(cleaned) < MIN_POINTS:
        return None
    metrics = [metric for _, metric in cleaned]
    logs = [math.log10(kbps) for kbps, _ in cleaned]
    return metrics, Pchip(metrics, logs)


def bd_rate(reference: Sequence[Point], candidate: Sequence[Point]) -> float | None:
    """같은 화질에서의 비트레이트 차(BD-Rate, %). 음수가 후보의 이득

    - 겹치는 화질 구간이 짧은 곡선 범위의 절반 미만이거나 유효점이 4개 미만이면 None
    """
    ref_curve = _curve(reference)
    cand_curve = _curve(candidate)
    if ref_curve is None or cand_curve is None:
        return None
    ref_metrics, ref_log = ref_curve
    cand_metrics, cand_log = cand_curve
    low = max(ref_metrics[0], cand_metrics[0])
    high = min(ref_metrics[-1], cand_metrics[-1])
    width = high - low
    if width <= 0:
        return None
    shorter = min(ref_metrics[-1] - ref_metrics[0], cand_metrics[-1] - cand_metrics[0])
    if width < MIN_OVERLAP_RATIO * shorter:
        return None
    total = 0.0
    step = width / TRAPEZOIDS
    previous = cand_log(low) - ref_log(low)
    for index in range(1, TRAPEZOIDS + 1):
        x = low + step * index
        current = cand_log(x) - ref_log(x)
        total += (previous + current) * 0.5 * step
        previous = current
    mean_difference = total / width
    return (BASE_FACTOR**mean_difference - 1.0) * PERCENT


@dataclass(frozen=True)
class Criteria:
    """4.3절 채택 기준값. 경계값은 이상/이하에 포함"""

    min_tune_coverage: float = 0.70
    min_bd_gain: float = -3.0
    holdout_bad_bd: float = 2.0
    holdout_bad_count: int = 2
    time_ratio_max: float = 2.00
    time_ratio_split: float = 1.30
    strong_gain: float = -8.0
    aux_bad_bd: float = 2.0
    cambi_bad: float = 0.5
    low5_bad: float = -0.5


def _median_of(rows: Sequence[dict[str, Any]], key: str) -> float | None:
    """행 목록에서 키 값이 있는 것만 모은 중앙값. 없으면 None"""
    values = [float(row[key]) for row in rows if row.get(key) is not None]
    return statistics.median(values) if values else None


def _aux_opposite(measured: Sequence[dict[str, Any]], criteria: Criteria) -> bool:
    """보조 지표 중 하나라도 반대로 나오면 참(4.3절 7번)"""
    xpsnr = _median_of(measured, "xpsnr")
    ssim = _median_of(measured, "ssim")
    cambi = _median_of(measured, "cambi")
    low5 = _median_of(measured, "vmaf_low5")
    return (
        (xpsnr is not None and xpsnr > criteria.aux_bad_bd)
        or (ssim is not None and ssim > criteria.aux_bad_bd)
        or (cambi is not None and cambi > criteria.cambi_bad)
        or (low5 is not None and low5 < criteria.low5_bad)
    )


def decide(
    rows_tune: Sequence[dict[str, Any]],
    rows_holdout: Sequence[dict[str, Any]],
    time_ratio: float,
    criteria: Criteria = Criteria(),
    *,
    allocated_tune: int | None = None,
) -> tuple[str, str]:
    """4.3절 판정 순서대로 (판정, 사유)를 반환

    - 조정용 행은 배정 전체를 담고, 측정 실패 행은 `bd_rate`가 None
    - `allocated_tune`은 배정된 조정용 표본 수(행이 없는 표본 포함). 없으면 행 수를 씀
    - 경계값은 이상/이하에 포함하므로 `-3.0`과 `1.30`은 다음 줄로 넘어감
    """
    assigned = len(rows_tune) if allocated_tune is None else allocated_tune
    measured = [row for row in rows_tune if row.get("bd_rate") is not None]
    if assigned == 0 or len(measured) < criteria.min_tune_coverage * assigned:
        return "KEEP", "sample-shortage"
    rates = [float(row["bd_rate"]) for row in measured]
    median = statistics.median(rates)
    if median > criteria.min_bd_gain:
        return "KEEP", "gain-too-small"
    bad_holdout = sum(
        1
        for row in rows_holdout
        if row.get("bd_rate") is not None and float(row["bd_rate"]) > criteria.holdout_bad_bd
    )
    if bad_holdout >= criteria.holdout_bad_count:
        return "KEEP", "holdout-regression"
    if time_ratio > criteria.time_ratio_max:
        return "KEEP", "too-slow"
    if time_ratio > criteria.time_ratio_split:
        if median > criteria.strong_gain:
            return "KEEP", "slower-small-gain"
        return "SPLIT", "slower-big-gain"
    if _aux_opposite(measured, criteria):
        return "SPLIT", "aux-conflict"
    return "ADOPT", "ok"


def judge(
    rows_tune: Sequence[dict[str, Any]],
    rows_holdout: Sequence[dict[str, Any]],
    time_ratio: float,
    criteria: Criteria = Criteria(),
    *,
    allocated_tune: int | None = None,
) -> str:
    """4.3절 판정 결과 문자열(ADOPT, KEEP, SPLIT)만 반환"""
    return decide(rows_tune, rows_holdout, time_ratio, criteria, allocated_tune=allocated_tune)[0]

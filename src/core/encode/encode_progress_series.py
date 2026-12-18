"""본 인코딩 한 번의 진행 샘플을 제한된 점 수의 비트레이트 시계열로 줄이는 순수 계산 모듈

- 원본 길이를 같은 폭 구간으로 나누고, 구간마다 누적 크기 증가로 평균 비트레이트를 구함
- 길이나 값이 없으면 지어내지 않고 점에서 빼며, 메모리는 구간 수로 제한
- 시계열은 나중에 화면이 그릴 수 있도록 JSON으로 저장하고 다시 읽음
"""

import json
import math
from dataclasses import dataclass

from src.core.encode.encode_progress import BITS_PER_BYTE, KBIT, ProgressSample
from src.core.encode.encode_progress_values import average_speed

PROGRESS_SERIES_MAX_POINTS: int = 120


@dataclass(frozen=True, slots=True)
class ProgressSeriesPoint:
    """구간 하나의 출력 위치(초)와 그 구간 평균 비트레이트(kbps)"""

    out_time_sec: float
    bitrate_kbps: float


@dataclass(frozen=True, slots=True)
class ProgressSeries:
    """본 인코딩 한 번의 진행 시계열과 평균 속도, 마지막 프레임 수. 값이 없는 항목은 None"""

    points: tuple[ProgressSeriesPoint, ...] = ()
    average_speed: float | None = None
    last_frame: int | None = None

    @property
    def is_empty(self) -> bool:
        """저장할 점과 속도, 프레임 수가 모두 없어 저장하지 않아도 되는지"""
        return not self.points and self.average_speed is None and self.last_frame is None


class ProgressSeriesCollector:
    """진행 샘플을 구간별 누적 크기 증가로 모아 제한된 점 수의 시계열을 만드는 수집기

    - 길이를 모르면 점을 만들지 않고 속도와 프레임 수만 모음
    - 누적 크기나 출력 위치가 없는 샘플은 구간 계산에서 빼며, 값이 줄거나 뒤로 가면 기준만 갱신
    - 원본 길이를 넘는 구간은 마지막 구간에 더하지 않고 건너뜀
    """

    def __init__(self, duration_sec: float, max_points: int = PROGRESS_SERIES_MAX_POINTS) -> None:
        self._bucket_count: int = max_points if duration_sec > 0.0 and max_points > 0 else 0
        self._duration_sec: float = duration_sec if self._bucket_count > 0 else 0.0
        self._bucket_width: float = self._duration_sec / max_points if self._bucket_count > 0 else 0.0
        self._delta_bytes: list[int] = [0] * self._bucket_count
        self._delta_sec: list[float] = [0.0] * self._bucket_count
        self._previous: tuple[float, int] | None = None
        self._last_out_time: float | None = None
        self._last_elapsed: float | None = None
        self._last_frame: int | None = None

    def add(self, sample: ProgressSample, elapsed_sec: float) -> None:
        """샘플 하나를 받아 마지막 프레임과 출력 위치, 구간 누적 증가를 갱신"""
        if sample.frame is not None:
            self._last_frame = sample.frame
        out_time = sample.out_time_sec
        if out_time is None:
            return
        self._last_out_time = out_time
        self._last_elapsed = elapsed_sec
        size = sample.total_size_bytes
        if size is None or self._bucket_count == 0:
            return
        if self._previous is None:
            self._previous = (out_time, size)
            return
        previous_time, previous_size = self._previous
        if out_time <= previous_time:
            return
        if size < previous_size:
            self._previous = (out_time, size)
            return
        if out_time > self._duration_sec:
            self._previous = (out_time, size)
            return
        index = self._bucket_of((previous_time + out_time) / 2.0)
        if index is None:
            self._previous = (out_time, size)
            return
        self._delta_bytes[index] += size - previous_size
        self._delta_sec[index] += out_time - previous_time
        self._previous = (out_time, size)

    def build(self) -> ProgressSeries:
        """모은 값으로 시계열과 평균 속도, 마지막 프레임 수를 만듦"""
        points: list[ProgressSeriesPoint] = []
        for index in range(self._bucket_count):
            if self._delta_sec[index] <= 0.0:
                continue
            bitrate = self._delta_bytes[index] * BITS_PER_BYTE / self._delta_sec[index] / KBIT
            points.append(ProgressSeriesPoint((index + 0.5) * self._bucket_width, bitrate))
        speed = None
        if self._last_out_time is not None and self._last_elapsed is not None:
            speed = average_speed(self._last_out_time, self._last_elapsed)
        return ProgressSeries(points=tuple(points), average_speed=speed, last_frame=self._last_frame)

    def _bucket_of(self, out_time_sec: float) -> int | None:
        """출력 위치가 속한 구간 번호. 원본 길이를 넘으면 None, 시작 전이면 첫 구간으로 자름"""
        if out_time_sec > self._duration_sec:
            return None
        index = int(max(out_time_sec, 0.0) / self._bucket_width)
        return min(index, self._bucket_count - 1)


def series_to_json(series: ProgressSeries) -> str:
    """시계열을 저장용 JSON 문자열로 바꿈(점은 [출력 위치, kbps] 쌍)"""
    payload = {
        "points": [[point.out_time_sec, point.bitrate_kbps] for point in series.points],
        "average_speed": series.average_speed,
        "last_frame": series.last_frame,
    }
    return json.dumps(payload, separators=(",", ":"))


def _finite_number(value: object) -> float | None:
    """숫자 값이면 유한한 실수로 돌려주고 불리언, 실수 범위를 넘는 정수, 유한하지 않은 값은 None"""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def series_from_json(raw: str) -> ProgressSeries:
    """저장한 JSON 문자열을 시계열로 되돌림. 해석할 수 없는 항목은 빼고 읽음"""
    try:
        payload: object = json.loads(raw)
    except (ValueError, TypeError):
        return ProgressSeries()
    if not isinstance(payload, dict):
        return ProgressSeries()
    points: list[ProgressSeriesPoint] = []
    raw_points = payload.get("points")
    if isinstance(raw_points, list):
        for entry in raw_points:
            if isinstance(entry, list) and len(entry) == 2:
                out_time = _finite_number(entry[0])
                bitrate = _finite_number(entry[1])
                if out_time is not None and bitrate is not None:
                    points.append(ProgressSeriesPoint(out_time, bitrate))
    raw_speed = payload.get("average_speed")
    raw_frame = payload.get("last_frame")
    speed = _finite_number(raw_speed)
    last_frame = raw_frame if isinstance(raw_frame, int) and not isinstance(raw_frame, bool) else None
    return ProgressSeries(points=tuple(points), average_speed=speed, last_frame=last_frame)

"""인코딩 진행 창의 길이 가중 진행 비율 모듈

- 진행 비율은 영상 길이로 가중함. 끝난 항목은 길이 전체를, 진행 중 항목은 처리한 위치를 셈
- 일시중지와 재시작으로 위치가 줄어도 처리한 위치는 늘어난 값만 인정함
- 화면 갱신 사이에 비율이 줄지 않도록 호출자가 이전 값을 함께 넘겨 아래로 가지 않게 함
"""

from collections import deque
from collections.abc import Sequence

from src.core.encode.encode_progress_view import NO_VALUE_TEXT
from src.core.formatting import format_duration_hms

PROGRESS_MAX: float = 1.0
PROGRESS_MIN: float = 0.0
RATE_WINDOW_SEC: float = 45.0
RATE_SAMPLE_CAPACITY: int = 240
MIN_RATE_SAMPLES: int = 2
CALCULATING_TEXT: str = "계산 중"
MIN_ESTIMATE_FRACTION: float = 0.03
MIN_ESTIMATE_ENCODE_SEC: float = 20.0


def weighted_durations(durations_sec: Sequence[float]) -> tuple[float, ...]:
    """길이 가중에 쓸 항목 길이. 길이를 모르는 항목(0 이하)은 아는 항목 평균 길이로 채움

    - 아는 길이가 하나도 없으면 모두 0이라 가중 비율을 구할 수 없음
    """
    known = [duration for duration in durations_sec if duration > 0.0]
    if not known:
        return tuple(0.0 for _duration in durations_sec)
    fallback = sum(known) / len(known)
    return tuple(duration if duration > 0.0 else fallback for duration in durations_sec)


def weighted_progress(
    durations_sec: Sequence[float], finished: Sequence[bool], positions_sec: Sequence[float]
) -> tuple[float, float]:
    """(처리한 길이, 전체 길이). 끝난 항목은 길이 전체를, 진행 중 항목은 처리한 위치를 더함

    - 위치는 그 항목 길이로 잘라 길이를 넘지 않게 함
    """
    if not len(durations_sec) == len(finished) == len(positions_sec):
        raise ValueError("길이, 완료 여부, 위치의 항목 수가 같아야 합니다")
    durations = weighted_durations(durations_sec)
    processed = 0.0
    for duration, done, position in zip(durations, finished, positions_sec, strict=True):
        if done:
            processed += duration
        else:
            processed += min(max(position, PROGRESS_MIN), duration)
    return processed, sum(durations)


def weighted_fraction(
    durations_sec: Sequence[float],
    finished: Sequence[bool],
    positions_sec: Sequence[float],
    previous_fraction: float | None = None,
) -> float | None:
    """길이 가중 진행 비율(0~1). 전체 길이를 모르면 None

    - 이전 비율보다 작아지지 않게 함. 재시작으로 위치가 줄어드는 순간에도 막대가 되돌아가지 않게 하기 위함
    """
    processed, total = weighted_progress(durations_sec, finished, positions_sec)
    if total <= 0.0:
        return previous_fraction
    fraction = min(PROGRESS_MAX, max(PROGRESS_MIN, processed / total))
    if previous_fraction is not None:
        fraction = max(fraction, previous_fraction)
    return fraction


def monotonic_position(previous_sec: float | None, position_sec: float) -> float:
    """처리한 위치. 재시작이나 일시중지 뒤 더 작은 값이 와도 앞서 인정한 위치를 유지함"""
    if previous_sec is None:
        return max(position_sec, PROGRESS_MIN)
    return max(previous_sec, position_sec)


def estimate_ready(fraction: float | None, encode_sec: float) -> bool:
    """남은 시간을 숫자로 보여 줄 만큼 진행했는지. 진행 비율 기준이나 인코딩 시간 기준을 하나 넘으면 참

    - 진행 비율을 모르면 시간만으로 판단. 초반의 작은 표본으로 만든 어긋난 추정을 감추기 위함
    """
    if fraction is None:
        return encode_sec >= MIN_ESTIMATE_ENCODE_SEC
    return fraction >= MIN_ESTIMATE_FRACTION or encode_sec >= MIN_ESTIMATE_ENCODE_SEC


def remaining_text(seconds: float | None, ready: bool) -> str:
    """남은 시간 칸 문구. 준비되기 전에는 계산 중, 준비되고 값이 없으면 정보 없음"""
    if not ready:
        return CALCULATING_TEXT
    return NO_VALUE_TEXT if seconds is None else format_duration_hms(seconds)


def remaining_by_rate(
    duration_sec: float, processed_sec: float, rate: float | None, elapsed_since_sample_sec: float = 0.0
) -> float | None:
    """남은 길이를 최근 속도로 나눈 남은 시간. 속도를 모르거나 0 이하이면 None

    - 마지막 표본 뒤로 흐른 시간만큼 빼서, 표본이 오지 않는 화면 갱신에서도 남은 시간이 줄어들게 함
    """
    if rate is None or rate <= 0.0:
        return None
    remaining = (duration_sec - max(processed_sec, 0.0)) / rate
    return max(0.0, remaining - max(elapsed_since_sample_sec, 0.0))


def consistent_remaining_sec(overall_sec: float | None, running_remaining_sec: Sequence[float | None]) -> float | None:
    """전체 남은 시간. 진행 중 항목이 있으면 그중 가장 긴 남은 시간보다 작아지지 않게 맞춤

    - 영상 하나가 도는 동안 전체 남은 시간이 그 영상의 남은 시간보다 짧을 수 없기 때문
    - 전체 추정이 아직 없으면 None
    """
    if overall_sec is None:
        return None
    known = [value for value in running_remaining_sec if value is not None]
    if not known:
        return overall_sec
    return max(overall_sec, max(known))


class RateWindow:
    """처리한 길이 표본으로 최근 구간 속도(초/초)를 구함

    - 표본 시각은 배치 경과 초(단조 증가), 처리한 길이는 그 시각까지의 누적 값
    - 창 안 표본이 MIN_RATE_SAMPLES보다 적으면 원점부터의 평균 속도로 대체
    - 처리한 길이는 뒤로 가지 않게 유지해 재시작으로 위치가 줄어드는 구간이 속도를 깎지 않게 함
    - 속도가 0이 되는 순간(같은 시각에 여러 번 갱신)에는 직전 속도를 유지해 추정이 사라지지 않게 함
    """

    def __init__(self, window_sec: float = RATE_WINDOW_SEC, capacity: int = RATE_SAMPLE_CAPACITY) -> None:
        self._window_sec: float = window_sec
        self._samples: deque[tuple[float, float]] = deque(maxlen=capacity)
        self._last_rate: float | None = None

    def add(self, at_sec: float, processed_sec: float) -> None:
        """표본 추가. 시각과 처리한 길이가 뒤로 가지 않게 유지함"""
        previous_at, previous_processed = self._samples[-1] if self._samples else (at_sec, 0.0)
        self._samples.append((max(at_sec, previous_at), max(processed_sec, previous_processed)))

    def last_sample(self) -> tuple[float, float] | None:
        """마지막 표본의 (시각, 처리한 길이). 표본이 없으면 None"""
        if not self._samples:
            return None
        return self._samples[-1]

    def rate(self) -> float | None:
        """최근 창의 처리 속도. 표본이 모자라면 원점부터의 평균 속도"""
        if len(self._samples) < MIN_RATE_SAMPLES:
            return None
        latest_at, latest_processed = self._samples[-1]
        cutoff = latest_at - self._window_sec
        window = [(at, processed) for at, processed in self._samples if at >= cutoff]
        if len(window) < MIN_RATE_SAMPLES:
            window = list(self._samples)
        base_at, base_processed = window[0]
        span = latest_at - base_at
        if span <= 0.0:
            return self._last_rate
        rate = max(latest_processed - base_processed, 0.0) / span
        if rate > 0.0:
            self._last_rate = rate
            return rate
        return self._last_rate

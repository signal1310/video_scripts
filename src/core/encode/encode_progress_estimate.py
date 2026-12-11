"""인코딩 진행 창의 작업량 가중 진행 비율과 남은 시간 추정 모듈

- 진행 비율과 남은 시간은 영상 길이가 아니라 작업량(길이, 출력 화소, fps)으로 가중함
- 작업 속도는 최근 창에서 처리한 작업량으로 구하고, 본 인코딩을 도는 영상 수에 맞춰 슬롯 수로 보정함
- 일시중지와 재시작으로 위치가 줄어도 처리한 위치는 늘어난 값만 인정함
- 화면 갱신 사이에 비율이 줄지 않도록 호출자가 이전 값을 함께 넘겨 아래로 가지 않게 함
"""

import math
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from src.core.encode.encode_progress_view import NO_VALUE_TEXT
from src.core.formatting import format_duration_hms
from src.core.models import ActiveFrame
from src.core.quality_target import TUNE_TIME_BUDGET_SEC

PROGRESS_MAX: float = 1.0
PROGRESS_MIN: float = 0.0
RATE_WINDOW_SEC: float = 45.0
RATE_SAMPLE_CAPACITY: int = 240
MIN_RATE_SAMPLES: int = 2
CALCULATING_TEXT: str = "계산 중"
MIN_ESTIMATE_FRACTION: float = 0.03
MIN_ESTIMATE_ENCODE_SEC: float = 20.0
# - 남은 시간을 마지막 추정으로 두는 busy 하한. 본 인코딩이 거의 돌지 않는 구간의 요동을 막음
MIN_BUSY: float = 0.5
# - 끝난 예상 시각을 부드럽게 만드는 시간 상수(초). 값이 홱 바뀌어도 화면은 천천히 따라감
REMAINING_SMOOTHING_SEC: float = 10.0
# - 이번 배치에서 끝난 정밀 결정이 하나도 없을 때 쓸 영상 한 개 예상 소요(초)
DEFAULT_TUNE_ESTIMATE_SEC: float = 45.0
# - 이보다 짧게 끝난 정밀 결정은 캐시 적중으로 보고 예상 소요 평균에서 뺌
TUNE_CACHE_HIT_SEC: float = 3.0
# - 작업량 표본이 오지 않는 구간에서도 남은 작업을 줄이는 최대 시간(초). 개별 중지나 정밀 결정처럼 본 인코딩이 멈춘 동안 0이 되지 않게 함
STALE_SAMPLE_SEC: float = 3.0
# - 작업량 표본이 같은 값으로 되풀이되지 않게 하는 최소 증가량
WORK_EPSILON: float = 1e-9


def weighted_durations(durations_sec: Sequence[float]) -> tuple[float, ...]:
    """길이 가중에 쓸 항목 길이. 길이를 모르는 항목(0 이하)은 아는 항목 평균 길이로 채움

    - 아는 길이가 하나도 없으면 모두 0이라 가중 비율을 구할 수 없음
    """
    known = [duration for duration in durations_sec if duration > 0.0]
    if not known:
        return tuple(0.0 for _duration in durations_sec)
    fallback = sum(known) / len(known)
    return tuple(duration if duration > 0.0 else fallback for duration in durations_sec)


@dataclass(frozen=True, slots=True)
class VideoWork:
    """영상 한 개의 작업량 입력. 출력 화소는 출력 크기, crop 필터, 원본 크기 순으로 씀"""

    duration_sec: float
    fps: float
    output_size: tuple[int, int] | None = None
    crop_filter: str | None = None
    source_width: int | None = None
    source_height: int | None = None

    def pixels(self) -> int | None:
        """출력 화소 수. 출력 크기, crop 필터, 원본 크기 순으로 찾고 모르면 None"""
        if self.output_size is not None and self.output_size[0] > 0 and self.output_size[1] > 0:
            return self.output_size[0] * self.output_size[1]
        crop = crop_size(self.crop_filter)
        if crop is not None:
            return crop[0] * crop[1]
        if (
            self.source_width is not None
            and self.source_height is not None
            and self.source_width > 0
            and self.source_height > 0
        ):
            return self.source_width * self.source_height
        return None


def crop_size(crop_filter: str | None) -> tuple[int, int] | None:
    """crop 필터 문자열의 결과 화소 크기. 필터가 없거나 형식이 다르면 None

    - 서비스의 인코딩 계획과 같은 판독 규칙(core `ActiveFrame`)을 씀
    """
    if not crop_filter:
        return None
    frame = ActiveFrame.from_crop_filter(crop_filter)
    return None if frame is None else (frame.width, frame.height)


def work_plan(shapes: Sequence[VideoWork]) -> tuple[tuple[float, float], ...]:
    """영상별 (작업량, 길이). 작업량 = 길이 x 출력 화소 x fps

    - 화소나 길이를 모르는 항목은 아는 항목의 초당 작업량과 평균 길이로 채움
    - 아는 작업량이 하나도 없으면 모두 0이라 진행 비율과 남은 시간을 구할 수 없음
    """
    durations = weighted_durations([shape.duration_sec for shape in shapes])
    raw: list[float | None] = []
    for shape, duration in zip(shapes, durations, strict=True):
        pixels = shape.pixels()
        if pixels is None or shape.fps <= 0.0 or duration <= 0.0:
            raw.append(None)
        else:
            raw.append(duration * pixels * shape.fps)
    known = [duration for duration, weight in zip(durations, raw, strict=True) if weight]
    if not known:
        return tuple((0.0, duration) for duration in durations)
    known_work = sum(weight for weight in raw if weight is not None)
    known_sec = sum(known)
    per_sec = known_work / known_sec if known_sec > 0.0 else 0.0
    return tuple(
        (weight if weight is not None else per_sec * duration, duration)
        for weight, duration in zip(raw, durations, strict=True)
    )


def work_plan_by_path(shapes: Mapping[str, VideoWork]) -> dict[str, tuple[float, float]]:
    """경로별 (작업량, 길이)"""
    plan = work_plan(list(shapes.values()))
    return {path: item for path, item in zip(shapes, plan, strict=True)}


def work_progress(
    plan: Sequence[tuple[float, float]], finished: Sequence[bool], positions_sec: Sequence[float]
) -> tuple[float, float]:
    """(처리한 작업량, 전체 작업량). 끝난 항목은 작업량 전체, 진행 중 항목은 길이 대비 도달 비율만큼

    - 위치는 그 항목 길이로 잘라 길이를 넘지 않게 함
    """
    if not len(plan) == len(finished) == len(positions_sec):
        raise ValueError("작업량, 완료 여부, 위치의 항목 수가 같아야 합니다")
    processed = 0.0
    total = 0.0
    for (weight, duration), done, position in zip(plan, finished, positions_sec, strict=True):
        total += weight
        if done:
            processed += weight
        elif duration > 0.0:
            reached = min(max(position, PROGRESS_MIN), duration)
            processed += weight * reached / duration
    return processed, total


def work_fraction(
    plan: Sequence[tuple[float, float]],
    finished: Sequence[bool],
    positions_sec: Sequence[float],
    previous_fraction: float | None = None,
) -> float | None:
    """작업량 가중 진행 비율(0~1). 전체 작업량을 모르면 None

    - 이전 비율보다 작아지지 않게 함. 재시작으로 위치가 줄어드는 순간에도 막대가 되돌아가지 않게 하기 위함
    """
    processed, total = work_progress(plan, finished, positions_sec)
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


class RateWindow:
    """처리한 작업량 표본으로 최근 구간 작업 속도(작업량/초)를 구함

    - 표본 시각은 배치의 활성 경과 초(일시중지 제외, 단조 증가), 처리한 작업량은 그 시각까지의 누적 값
    - 창 안 표본이 MIN_RATE_SAMPLES보다 적으면 원점부터의 평균 속도로 대체
    - 처리한 작업량은 뒤로 가지 않게 유지해 재시작으로 위치가 줄어드는 구간이 속도를 깎지 않게 함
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
        """최근 창의 작업 속도. 표본이 모자라면 원점부터의 평균 속도"""
        if len(self._samples) < MIN_RATE_SAMPLES:
            return None
        bounds = self._window_bounds()
        if bounds is None:
            return self._last_rate
        base_at, base_processed, latest_at, latest_processed = bounds
        span = latest_at - base_at
        rate = max(latest_processed - base_processed, 0.0) / span
        if rate > 0.0:
            self._last_rate = rate
            return rate
        return self._last_rate

    def span(self) -> tuple[float, float] | None:
        """속도를 구한 창의 (시작 시각, 끝 시각). busy를 같은 구간에서 평균하기 위해 씀"""
        bounds = self._window_bounds()
        if bounds is None:
            return None
        base_at, _base_processed, latest_at, _latest_processed = bounds
        return base_at, latest_at

    def _window_bounds(self) -> tuple[float, float, float, float] | None:
        """(창 시작 시각, 시작 작업량, 끝 시각, 끝 작업량). 구간 길이가 0이면 None"""
        if len(self._samples) < MIN_RATE_SAMPLES:
            return None
        latest_at, latest_processed = self._samples[-1]
        cutoff = latest_at - self._window_sec
        window = [(at, processed) for at, processed in self._samples if at >= cutoff]
        if len(window) < MIN_RATE_SAMPLES:
            window = list(self._samples)
        base_at, base_processed = window[0]
        if latest_at - base_at <= 0.0:
            return None
        return base_at, base_processed, latest_at, latest_processed


@dataclass(frozen=True, slots=True)
class RemainingEstimate:
    """남은 시간 추정 한 번의 값

    - seconds는 화면에 쓸 부드럽게 만 남은 초, raw_seconds는 보정 전 값
    - 추적 로그가 작업 속도, busy, 슬롯 보정 속도, 남은 정밀 결정 시간을 함께 남김
    """

    seconds: float | None
    raw_seconds: float | None = None
    work_rate: float | None = None
    busy: float = 0.0
    scaled_rate: float | None = None
    tuning_left_sec: float = 0.0


class RemainingEstimator:
    """작업량 가중 남은 시간 추정기. 화면이 활성 경과 초와 영상 상태를 넘겨 추정을 받음

    - 작업 속도는 최근 RATE_WINDOW_SEC에서 늘어난 작업량으로 구함
    - busy(창 안 본 인코딩 평균 영상 수)가 지금 돌릴 슬롯보다 낮으면 그만큼 속도를 올림
    - 남은 작업 시간에 지금 정밀 결정 중인 영상의 남은 시간을 슬롯 수로 나눠 더함
    - 끝난 예상 시각을 지수 평활해 화면 값이 1초에 1초씩 줄어들게 함
    """

    def __init__(
        self,
        workers: int = 1,
        window_sec: float = RATE_WINDOW_SEC,
        smoothing_sec: float = REMAINING_SMOOTHING_SEC,
    ) -> None:
        self._workers: int = max(workers, 1)
        self._window_sec: float = window_sec
        self._smoothing_sec: float = smoothing_sec
        self._plans: dict[str, tuple[float, float]] = {}
        self._precise: set[str] = set()
        self._rate: RateWindow = RateWindow(window_sec)
        self._sample_work: float = 0.0
        self._last_sample_at: float | None = None
        self._encoded: dict[str, float] = {}
        self._started_at: dict[str, float] = {}
        self._main_start: dict[str, float] = {}
        self._main_end: dict[str, float] = {}
        self._tuning_durations: list[float] = []
        # - 이번 배치의 정밀 결정 한 영상당 시간 예산(초). 설정에서 배치 시작 때 넘김
        self._tune_budget_sec: float = TUNE_TIME_BUDGET_SEC
        self._shown_finish: float | None = None
        self._last_update_at: float | None = None
        self._last_raw: float | None = None
        self._last_work_rate: float | None = None
        self._last_scaled_rate: float | None = None

    def start(
        self,
        plans: Mapping[str, tuple[float, float]],
        precise_paths: Iterable[str],
        tune_budget_sec: float = TUNE_TIME_BUDGET_SEC,
    ) -> None:
        """새 배치의 영상별 (작업량, 길이), 정밀 결정 대상, 정밀 결정 시간 예산으로 추정 상태를 초기화"""
        self._plans = dict(plans)
        self._precise = set(precise_paths)
        self._tune_budget_sec = tune_budget_sec
        self._rate = RateWindow(self._window_sec)
        self._sample_work = 0.0
        self._last_sample_at = None
        self._encoded = {}
        self._started_at = {}
        self._main_start = {}
        self._main_end = {}
        self._tuning_durations = []
        self._shown_finish = None
        self._last_update_at = None
        self._last_raw = None
        self._last_work_rate = None
        self._last_scaled_rate = None

    def mark_started(self, path: str, at_sec: float) -> None:
        """품질 시험, 사전 예측, 정밀 결정처럼 본 인코딩 전 단계에 들어간 시각을 기억

        - 정밀 결정 대상만 셈. 본 인코딩에 이미 들어갔거나 시각을 이미 알면 무시
        """
        if path not in self._plans or path not in self._precise:
            return
        if path in self._main_start or path in self._started_at:
            return
        self._started_at[path] = at_sec

    def mark_main(self, path: str, at_sec: float) -> None:
        """본 인코딩 시작 시각을 기억하고, 정밀 결정 대상이면 그 단계의 소요를 평균에 넣음

        - 캐시 적중(TUNE_CACHE_HIT_SEC 미만)은 예상 소요 평균에서 뺌
        """
        if path not in self._plans or path in self._main_start:
            return
        self._main_start[path] = at_sec
        started = self._started_at.get(path)
        if started is None or path not in self._precise:
            return
        duration = at_sec - started
        if duration >= TUNE_CACHE_HIT_SEC:
            self._tuning_durations.append(duration)

    def update(
        self,
        at_sec: float,
        paths: Sequence[str],
        finished: Sequence[bool],
        positions_sec: Sequence[float],
    ) -> RemainingEstimate | None:
        """지금 상태의 남은 시간 추정. 작업 속도를 모르거나 busy가 낮으면 마지막 추정을 유지"""
        plan = [self._plans.get(path, (0.0, 0.0)) for path in paths]
        done, total = work_progress(plan, finished, positions_sec)
        self._close_gone(at_sec, paths, finished)
        encoded = self._encoded_work(paths, positions_sec)
        if encoded > self._sample_work + WORK_EPSILON:
            self._rate.add(at_sec, encoded)
            self._sample_work = encoded
            self._last_sample_at = at_sec
        busy = self._busy_ratio()
        tuning_left = self._tuning_left(at_sec, paths, finished)
        left = sum(1 for value in finished if not value)
        rate = self._rate.rate()
        if rate is None or rate <= 0.0 or busy < MIN_BUSY:
            return self._hold(at_sec, busy, tuning_left)
        slots = min(self._workers, left)
        factor = max(1.0, slots / busy) if slots > 0 else 1.0
        scaled_rate = rate * factor
        remaining_work = max(total - done, 0.0)
        gap = 0.0 if self._last_sample_at is None else at_sec - self._last_sample_at
        since_sample = min(max(gap, 0.0), STALE_SAMPLE_SEC)
        work_remaining_sec = max(remaining_work / scaled_rate - since_sample, 0.0)
        raw = work_remaining_sec + tuning_left / self._workers
        seconds = self._smooth(at_sec, raw)
        self._last_raw = raw
        self._last_work_rate = rate
        self._last_scaled_rate = scaled_rate
        return RemainingEstimate(
            seconds=seconds,
            raw_seconds=raw,
            work_rate=rate,
            busy=busy,
            scaled_rate=scaled_rate,
            tuning_left_sec=tuning_left,
        )

    def _hold(self, at_sec: float, busy: float, tuning_left: float) -> RemainingEstimate:
        """마지막 추정 유지. 갱신 시각만 옮겨 회복할 때 천천히 따라가게 함"""
        self._last_update_at = at_sec
        seconds = None if self._shown_finish is None else max(self._shown_finish - at_sec, 0.0)
        return RemainingEstimate(
            seconds=seconds,
            raw_seconds=self._last_raw,
            work_rate=self._last_work_rate,
            busy=busy,
            scaled_rate=self._last_scaled_rate,
            tuning_left_sec=tuning_left,
        )

    def _smooth(self, at_sec: float, raw_sec: float) -> float:
        """끝난 예상 시각을 지수 평활해 남은 초를 돌려줌

        - 상수 추정이면 화면 값이 1초에 1초씩 줄어듦
        """
        target = at_sec + raw_sec
        if self._shown_finish is None or self._last_update_at is None:
            self._shown_finish = target
        else:
            elapsed = max(at_sec - self._last_update_at, 0.0)
            alpha = 1.0 - math.exp(-elapsed / self._smoothing_sec) if elapsed > 0.0 else 0.0
            self._shown_finish += (target - self._shown_finish) * alpha
        self._last_update_at = at_sec
        return max(self._shown_finish - at_sec, 0.0)

    def _close_gone(self, at_sec: float, paths: Sequence[str], finished: Sequence[bool]) -> None:
        """끝났거나 이번 실행 범위에서 빠진 영상의 본 인코딩 구간을 지금에 닫음"""
        active = set(paths)
        for index, path in enumerate(paths):
            if finished[index] and path in self._main_start:
                self._main_end.setdefault(path, at_sec)
        for path in self._main_start:
            if path not in active:
                self._main_end.setdefault(path, at_sec)

    def _encoded_work(self, paths: Sequence[str], positions_sec: Sequence[float]) -> float:
        """영상별로 도달한 작업량의 최댓값을 더한 값. 작업 속도 표본으로 씀

        - 끝난 여부와 무관하게 실제로 처리한 위치만 셈. 조기 중단이나 실패, 일시중지로 위치가 줄어도 앞서 처리한 몫은 유지
        - 완료 항목의 위치는 호출자가 계획 길이로 올려 넘기므로 정상 완료는 작업량 전체가 됨
        """
        for path, position in zip(paths, positions_sec, strict=True):
            weight, duration = self._plans.get(path, (0.0, 0.0))
            if duration <= 0.0:
                continue
            reached = min(max(position, PROGRESS_MIN), duration)
            self._encoded[path] = max(self._encoded.get(path, 0.0), weight * reached / duration)
        return sum(self._encoded.values())

    def _busy_ratio(self) -> float:
        """작업 속도를 구한 창에서 본 인코딩을 도는 영상 수의 시간 평균"""
        span = self._rate.span()
        if span is None:
            return 0.0
        start, end = span
        length = end - start
        if length <= 0.0:
            return 0.0
        active = 0.0
        for path, main_start in self._main_start.items():
            main_end = self._main_end.get(path, end)
            low = max(main_start, start)
            high = min(main_end, end)
            if high > low:
                active += high - low
        return active / length

    def _tuning_left(self, at_sec: float, paths: Sequence[str], finished: Sequence[bool]) -> float:
        """지금 정밀 결정 중인 영상들의 남은 예상 시간 합(초)"""
        expected = self._expected_tune_sec()
        total = 0.0
        for index, path in enumerate(paths):
            if finished[index] or path in self._main_start or path not in self._started_at:
                continue
            spent = at_sec - self._started_at[path]
            total += min(max(expected - spent, 0.0), self._tune_budget_sec)
        return total

    def _expected_tune_sec(self) -> float:
        """영상 한 개 정밀 결정의 예상 소요. 끝난 단계가 없으면 기본 상수와 시간 예산 중 작은 값"""
        if not self._tuning_durations:
            return min(DEFAULT_TUNE_ESTIMATE_SEC, self._tune_budget_sec)
        return sum(self._tuning_durations) / len(self._tuning_durations)


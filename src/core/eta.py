"""분석 진행 콜백의 완료 수와 경과 시간으로 분석 속도와 남은 시간을 추정하는 모듈

- 시계는 생성자에서 주입받아 테스트에서 실제 대기 없이 검증
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from math import ceil, isfinite

from src.core.formatting import format_duration_hms, format_duration_ko
from src.core.models import PERCENT_MULTIPLIER

Clock = Callable[[], float]

MIN_SAMPLE_COUNT: int = 3
# - 소수 진행(세부 단계 보간)은 한 항목 안에서도 조금씩 늘므로 더 작은 증가분에서 추정을 시작
MIN_FRACTIONAL_SAMPLE_GAIN: float = 0.1
MIN_SAMPLE_ELAPSED_SEC: float = 2.0
APPROX_ROUND_STEP_SEC: int = 5
APPROX_SECONDS_ONLY_LIMIT_SEC: float = 60.0
RATE_DECIMALS: int = 1

# (시작 %, 차지할 % 폭). 단계가 나눠 받는 진행 구간
ProgressRange = tuple[int, int]

FULL_PERCENT: int = int(PERCENT_MULTIPLIER)

# - 복원 판정(파일 목록 확인) 0..60%, 이어지는 평가 60..100%. 한 곳에서 파생해 나눠 쓰는 곳이 어긋나지 않게 함
RESTORE_SCAN_RANGE: ProgressRange = (0, 60)
RESTORE_EVALUATION_RANGE: ProgressRange = (RESTORE_SCAN_RANGE[1], FULL_PERCENT - RESTORE_SCAN_RANGE[1])

# - 복원 2단계 안에서 하위 단계가 차지하는 비중. 실제 소요가 큰 위치/캐시 확인과 화질 캐시 조회에 폭을 더 줌
STAGE_LOCATE: str = "locate"
STAGE_CACHE: str = "cache"
STAGE_PROBE: str = "probe"
STAGE_EVIDENCE: str = "evidence"
STAGE_FRAME_CACHE: str = "frame_cache"
STAGE_EVALUATE: str = "evaluate"

RESTORE_STAGE_WEIGHTS: tuple[tuple[str, int], ...] = (
    (STAGE_LOCATE, 14),
    (STAGE_CACHE, 20),
    (STAGE_PROBE, 12),
    (STAGE_EVIDENCE, 4),
    (STAGE_FRAME_CACHE, 30),
    (STAGE_EVALUATE, 20),
)

StageProgressCallback = Callable[[str, int, int], None]

# - 파일 목록을 훑는 루프가 묶음마다 진행을 알리는 단위(파일 수). 진행 보고를 나누는 곳들이 같은 값을 씀
PROGRESS_CHUNK_SIZE: int = 500


def scale_progress(done: int, total: int, progress_range: ProgressRange) -> int:
    """완료 수를 진행 구간 안 퍼센트로 환산하고 구간 밖으로 넘지 않게 클램프"""
    start, span = progress_range
    fraction = done / max(total, 1)
    return min(max(start + round(fraction * span), start), start + span)


def stage_progress_range(stage: str, base: ProgressRange = RESTORE_EVALUATION_RANGE) -> ProgressRange:
    """하위 단계 이름이 차지하는 진행 구간을 겹치지 않게 이어 붙여 계산

    - 가중치 합과 구간 폭이 달라도 비중 비율로 나눠 마지막 단계가 구간 끝을 정확히 채움
    - 모르는 단계는 구간 전체를 돌려줘 호출자가 표시 폭을 잃지 않게 함
    """
    total_weight = sum(weight for _name, weight in RESTORE_STAGE_WEIGHTS)
    if total_weight <= 0:
        return base
    offset = 0
    last_index = len(RESTORE_STAGE_WEIGHTS) - 1
    for index, (name, weight) in enumerate(RESTORE_STAGE_WEIGHTS):
        span = base[1] - offset if index == last_index else round(weight / total_weight * base[1])
        if name == stage:
            return (base[0] + offset, span)
        offset += span
    return base


@dataclass(frozen=True, slots=True)
class ProgressEstimate:
    """추정 시점의 완료 수, 시작 이후 경과 시간, 분석 속도, 남은 시간

    속도와 남은 시간은 표본이 부족하면 None, 완료 수는 세부 단계 보간을 반영한 소수일 수 있음
    """

    done: float
    total: int
    elapsed_sec: float
    rate_per_sec: float | None
    remaining_sec: float | None


class ProgressEstimator:
    """기준점 이후 완료분의 평균 속도로 남은 시간을 추정

    - 첫 관측 시점을 기준점으로 삼아, 그 이전에 한꺼번에 보고된 완료분(키프레임 보강의 건너뜀 항목 등)을 속도에서 제외
    - 병렬 워커는 완료 간격이 들쭉날쭉하므로 순간 속도 대신 기준점 이후 누적 평균 속도를 사용
    - 표본이 적은 초반에는 값이 크게 흔들리므로 추정을 보류
    """

    def __init__(self, clock: Clock = time.monotonic) -> None:
        self._clock: Clock = clock
        self._started_at: float = clock()
        self._anchor: tuple[float, float] | None = None

    def start(self) -> None:
        """추정 시작 시각과 기준점을 초기화"""
        self._started_at = self._clock()
        self._anchor = None

    def elapsed_sec(self) -> float:
        """시작 이후 경과 초, 완료 여부와 관계없이 현재 시점 기준"""
        return max(self._clock() - self._started_at, 0.0)

    def estimate(self, done: float, total: int) -> ProgressEstimate:
        """완료 수와 전체 수로 현재 시점의 분석 속도와 남은 시간 추정

        - 정수 완료 수는 표본 3개부터, 세부 단계를 반영한 소수 진행은 작은 증가분부터 추정해 영상 안에서도 남은 시간이 갱신됨
        """
        now = self._clock()
        if self._anchor is None:
            self._anchor = (done, now)
        anchor_done, anchored_at = self._anchor
        elapsed = max(now - self._started_at, 0.0)
        gained = done - anchor_done
        # - 소수 진행만 작은 증가분에서 추정하고, 영상 완료처럼 정수로 떨어지는 값은 표본 3개까지 보류해 초반 폭주를 막음
        min_gain = MIN_FRACTIONAL_SAMPLE_GAIN if not float(done).is_integer() else float(MIN_SAMPLE_COUNT)
        if gained < min_gain or now - anchored_at < MIN_SAMPLE_ELAPSED_SEC:
            return ProgressEstimate(done, total, elapsed, None, None)
        rate = gained / (now - anchored_at)
        remaining = max(total - done, 0.0) / rate
        return ProgressEstimate(done, total, elapsed, rate, remaining)

    def seconds_per_item(self, total: int) -> float | None:
        """기준점 이후 항목당 평균 소요 시간, 표본이 부족하면 None

        분석 이력 기록용이며, 기준점 이전 완료분은 항목 수와 시간 모두에서 뺌
        """
        if self._anchor is None:
            return None
        anchor_done, anchored_at = self._anchor
        items = total - anchor_done
        if items < MIN_SAMPLE_COUNT:
            return None
        return (self._clock() - anchored_at) / items


def format_approx_duration(seconds: float) -> str:
    """초 단위 추정값을 '약 N초' 또는 '약 N분' 형식으로 변환

    - 60초 미만은 5초 단위로 올림해 숫자가 매 갱신마다 흔들리지 않게 함
    - NaN, 무한대와 0 이하 값은 최소 표시 단위인 '약 5초'로 대체
    """
    if not isfinite(seconds) or seconds <= 0:
        return f"약 {APPROX_ROUND_STEP_SEC}초"
    rounded = max(ceil(seconds / APPROX_ROUND_STEP_SEC) * APPROX_ROUND_STEP_SEC, APPROX_ROUND_STEP_SEC)
    if rounded < APPROX_SECONDS_ONLY_LIMIT_SEC:
        return f"약 {rounded}초"
    return f"약 {format_duration_ko(seconds)}"


def format_rate(rate_per_sec: float) -> str:
    """분석 속도를 '개/초' 단위 문자열로 변환"""
    return f"{rate_per_sec:.{RATE_DECIMALS}f}개/초"


def format_remaining(remaining_sec: float | None) -> str:
    """남은 시간 추정 문구를 '약 N초 남음' 형식으로 변환, 추정 전에는 '남은 시간 계산 중'"""
    if remaining_sec is None:
        return "남은 시간 계산 중"
    return f"{format_approx_duration(remaining_sec)} 남음"


def format_progress_tooltip(estimate: ProgressEstimate) -> str:
    """진행 막대 툴팁: 경과 시간과 분석 속도(속도가 계산된 뒤에만 표시)"""
    text = f"경과 {format_duration_hms(estimate.elapsed_sec)}"
    if estimate.rate_per_sec is not None:
        text += f", 분석 속도 {format_rate(estimate.rate_per_sec)}"
    return text


def format_estimate_label(pending_count: int, expected_sec: float | None) -> str:
    """분석 시작 전 예상값을 '31개, 약 40초' 형식으로 변환

    - 분석할 영상이 없으면 '분석할 영상 없음', 이력이 없으면 시간 대신 '측정 전'
    """
    if pending_count <= 0:
        return "분석할 영상 없음"
    count_text = f"{pending_count:,}개"
    if expected_sec is None:
        return f"{count_text}, 측정 전"
    return f"{count_text}, {format_approx_duration(expected_sec)}"

"""전체 배치 완료 시각 예측 모듈

- 남은 작업을 영상별 작업량(원본/출력 화소프레임과 프레임 수 비용, `eta_work`)으로 세고, 마지막에 끝나는 슬롯의 완료 시각을 구함
- 진행 중 영상의 속도는 기기 공통 속도와 같은 파일 관측을 관측 시간으로 가중해 섞어 구함
- 같은 파일 관측이 없는 영상은 기기 공통 속도와 동시 실행 슬롯 계수로 채움
- 대기 영상은 제출 순서대로 가장 먼저 비는 슬롯에 넣고, 준비와 본 인코딩을 같은 슬롯에서 이어서 셈
- 같은 상태, 같은 시각이면 갱신 주기와 관계없이 같은 결과를 냄
- 표시용 평활, 상한, 하한을 두지 않음. 실제 감속이면 완료 시각이 뒤로 가는 것을 그대로 드러냄
"""

import math
import statistics
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum

from src.core.quality_target import DEFAULT_TUNE_ESTIMATE_SEC, TUNE_TIME_BUDGET_SEC

# - 작업량 기준 영상(1080p 30fps)의 화소 수와 fps. 작업량 단위와 기준 속도를 잇는 값
REFERENCE_FRAME_PIXELS: float = 1920.0 * 1080.0
REFERENCE_FPS: float = 30.0
# - 1080p 30fps 한 장을 1초에 처리하는 작업량. 작업량 단위와 기준 속도를 잇는 값
REFERENCE_WORK_PER_SEC: float = REFERENCE_FRAME_PIXELS * REFERENCE_FPS
# - 속도를 알 수 없을 때(기준 배속 0 이하이고 관측도 없음) 쓰는 예상 속도. 기준 배속 1로 가정해
#   완료 시각이 1e11초처럼 부풀지 않고 원본 길이에 가까운 값을 내게 함
FALLBACK_RATE: float = REFERENCE_WORK_PER_SEC
# - 영상별 작업량의 프레임 비용 계수. 프레임 한 장의 비용을 원본 화소프레임, 출력 화소프레임,
#   프레임 수 세 항목으로 나눈 값
# - 배치 81의 본 인코딩 구간을 동시 실행 슬롯 계수로 단독 환산한 초를 프레임 수로 나눠 최소 제곱으로
#   맞춘 시작값. 한 배치 표본이라 재측정 뒤 조정 대상이고, 음수가 나오면 그 항목을 뺌
ETA_SOURCE_PIXEL_WEIGHT: float = 0.24
ETA_OUTPUT_PIXEL_WEIGHT: float = 0.76
ETA_FRAME_WEIGHT: float = 10.23
# - 프레임 비용 계수의 단위. 화소프레임 항목은 1e9, 프레임 수 항목은 1e4로 나눈 값에 곱함
PIXEL_FRAME_COST_UNIT: float = 1e9
FRAME_COST_UNIT: float = 1e4
# - 준비 단계가 없는 영상의 본 인코딩 전 준비(품질 시험) 예상 초. 관측이 없을 때 씀
DEFAULT_SIMPLE_PREP_SEC: float = 5.0
# - 정밀 결정과 사전 예측을 거치는 영상의 준비 예상 초. 정밀 결정 예산과 기본값 중 작은 값
DEFAULT_PRECISE_PREP_SEC: float = DEFAULT_TUNE_ESTIMATE_SEC
# - 동시에 본 인코딩을 도는 영상이 2개 이상일 때 슬롯 한 개가 내는 기준 속도의 비율(초기값)
#   실측 두 배치에서 3개 동시 실행의 슬롯 속도가 단독의 0.36~0.5였고, 12.9절 동시 실행 측정도
#   전체 처리량이 동시 수에 정비례하지 않음을 보임. 배치 관측이 쌓이면 재검토 대상
CONCURRENT_SLOT_FACTOR: float = 0.5
# - 속도 표본으로 인정할 최소 구간 길이(초). 진행 표본 사이 짧은 구간의 잡음을 뺌
MIN_RATE_SPAN_SEC: float = 4.0
# - 한 동시 실행 수에서 속도를 인정할 최소 누적 관측 시간(초)
MIN_RATE_OBS_SEC: float = 5.0
# - 동시 실행 수가 바뀐 구간을 한 동시 수에 귀속할 최소 시간 비율. 이 비율을 넘는 동시 수가
#   없으면 구간을 버림. 4초 이상 진행 표본의 대부분이 한 상태로 덮이므로 3/4을 기준으로 둠
LOAD_ATTRIBUTION_SHARE: float = 0.75
# - 기기 공통 속도를 기준 속도 쪽으로 당기는 관측 초. 이 초만큼 관측되면 기준 속도와 관측이
#   같은 무게를 가짐. 파일과 무관한 하나의 배율만 남기므로 배치가 바뀌어도 값이 유지됨
PRIOR_WEIGHT_SEC: float = 20.0
# - 파일 자기 관측을 기기 공통 속도 쪽으로 당기는 관측 초. 이 초만큼 관측되면 반반으로 섞임
PRIOR_WEIGHT_SEC_ITEM: float = 10.0
# - 관측 신뢰도를 1로 보는 누적 관측 시간(초)
RELIABLE_OBS_SEC: float = 30.0
# - 일정 계산 단계 수 상한을 정할 때 항목 하나가 쓰는 예상 전이 수
#   (준비 -> 본 인코딩, 본 인코딩 -> 완료). 매 단계 적어도 하나는 전이하므로 항목 수의
#   이 배수에 여유를 더하면 일정이 잘리지 않음
SCHEDULE_STEPS_PER_ITEM: int = 2


class ForecastPhase(Enum):
    """일정 계산에서 항목이 있는 단계"""

    QUEUED = "queued"
    PREP = "prep"
    MAIN = "main"
    DONE = "done"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class ForecastItem:
    """예측 입력 항목 하나. work는 전체 작업량, position_sec는 본 인코딩에서 처리한 원본 초"""

    key: str
    work: float
    duration_sec: float
    precise_tune: bool = False
    phase: ForecastPhase = ForecastPhase.QUEUED
    position_sec: float = 0.0
    prep_elapsed_sec: float = 0.0


@dataclass(frozen=True, slots=True)
class RateObservation:
    """같은 파일, 같은 동시 실행 수에서 관측한 깨끗한 구간의 누적 작업량과 시간"""

    key: str
    load: int
    work: float
    sec: float


@dataclass(frozen=True, slots=True)
class PrepObservation:
    """본 인코딩 전 준비 단계 하나의 소요 시간(초)과 그때 동시에 준비하던 항목 수"""

    precise_tune: bool
    sec: float
    # - 동시에 준비하던 항목 수. 0은 그 수를 알 수 없음을 뜻함
    load: int = 0


@dataclass(frozen=True, slots=True)
class ForecastInput:
    """예측 한 번의 입력. now_sec는 일시중지를 뺀 배치 경과 초"""

    now_sec: float
    slots: int
    baseline_rate: float
    items: tuple[ForecastItem, ...]
    rate_observations: tuple[RateObservation, ...] = ()
    prep_observations: tuple[PrepObservation, ...] = ()
    precise_budget_sec: float = TUNE_TIME_BUDGET_SEC


@dataclass(frozen=True, slots=True)
class Forecast:
    """예측 결과. finish_sec는 마지막 슬롯이 끝나는 배치 경과 초"""

    finish_sec: float
    remaining_sec: float
    slot_factors: tuple[tuple[int, float], ...]
    reliability: tuple[tuple[str, float], ...]


def baseline_rate_from_speed_factor(speed_factor: float) -> float:
    """설정 배속(1080p 30fps 기준)을 작업량/초 기준 속도로 바꿈"""
    return REFERENCE_WORK_PER_SEC * max(speed_factor, 0.0)


def _effective_rate(rate: float) -> float:
    """속도를 모를 때(0 이하) 기준 배속 1로 가정한 속도를 돌려줌"""
    return rate if rate > 0.0 else FALLBACK_RATE


def _work_seconds(work: float, rate: float) -> float:
    """작업량을 속도로 나눈 초. 속도를 모르면 기준 배속 1로 계산"""
    return work / _effective_rate(rate)


def _positive_size(size: tuple[int, int] | None) -> tuple[int, int] | None:
    """화소 크기로 쓸 수 있는 양수 크기만 돌려줌"""
    if size is None or size[0] <= 0 or size[1] <= 0:
        return None
    return size


def eta_work(
    duration_sec: float,
    fps: float,
    source_size: tuple[int, int] | None,
    output_size: tuple[int, int] | None = None,
    crop_size: tuple[int, int] | None = None,
    *,
    weights: tuple[float, float, float] | None = None,
) -> float | None:
    """영상 한 개의 작업량. 길이, fps, 원본 크기를 모르면 None

    - 프레임 한 장의 비용을 원본 화소프레임, 출력 화소프레임, 프레임 수 세 항목의 합으로 봄
      (원본 디코딩 비용과 출력 인코딩 비용이 따로 들고, 프레임 수 자체의 고정 비용이 있음)
    - 출력 화소는 출력 크기, crop 크기, 원본 크기 순으로 씀
    - 1080p 30fps 동일 크기를 REFERENCE_WORK_PER_SEC x duration_sec로 맞춰 기준 속도의 뜻을 유지
    - weights는 (원본 화소, 출력 화소, 프레임) 계수 대체값. None이면 모듈 상수를 씀
    """
    source = _positive_size(source_size)
    if (
        not math.isfinite(duration_sec)
        or not math.isfinite(fps)
        or duration_sec <= 0.0
        or fps <= 0.0
        or source is None
    ):
        return None
    source_weight, output_weight, frame_weight = (
        weights
        if weights is not None
        else (ETA_SOURCE_PIXEL_WEIGHT, ETA_OUTPUT_PIXEL_WEIGHT, ETA_FRAME_WEIGHT)
    )
    output = _positive_size(output_size) or _positive_size(crop_size) or source
    per_frame = (
        source_weight * (source[0] * source[1]) / PIXEL_FRAME_COST_UNIT
        + output_weight * (output[0] * output[1]) / PIXEL_FRAME_COST_UNIT
        + frame_weight / FRAME_COST_UNIT
    )
    reference = (
        (source_weight + output_weight) * REFERENCE_FRAME_PIXELS / PIXEL_FRAME_COST_UNIT
        + frame_weight / FRAME_COST_UNIT
    )
    return duration_sec * fps * per_frame * REFERENCE_FRAME_PIXELS / reference


def slot_rate_factor(load: int) -> float:
    """동시에 본 인코딩을 도는 영상 수에 따른 슬롯 한 개의 속도 비율"""
    if load <= 1:
        return 1.0
    return CONCURRENT_SLOT_FACTOR


def prep_estimates(
    observations: Sequence[PrepObservation],
    precise_budget_sec: float,
    load: int | None = None,
) -> tuple[float, float]:
    """(정밀 결정 영상 준비, 그 밖의 영상 준비) 예상 초

    - 지금 동시에 준비하는 수(load)와 같은 수의 관측 중앙값을 먼저 씀
    - 같은 수 관측이 없으면 수와 무관한 전체 관측 중앙값, 그것도 없으면 기본값
    """
    precise_default = min(DEFAULT_PRECISE_PREP_SEC, max(precise_budget_sec, 0.0))
    return (
        _prep_estimate(observations, True, load, precise_default),
        _prep_estimate(observations, False, load, DEFAULT_SIMPLE_PREP_SEC),
    )


def _prep_estimate(
    observations: Sequence[PrepObservation],
    precise_tune: bool,
    load: int | None,
    default: float,
) -> float:
    """준비 관측 중앙값. 같은 동시 준비 수를 우선하고, 없으면 전체, 그다음 기본값"""
    candidates = [
        item.sec for item in observations if item.precise_tune == precise_tune and item.sec > 0.0
    ]
    if load is not None:
        matching = [
            item.sec
            for item in observations
            if item.precise_tune == precise_tune and item.sec > 0.0 and item.load == load
        ]
        if matching:
            return statistics.median(matching)
    return _median(candidates, default)


def _median(values: Sequence[float], default: float) -> float:
    return statistics.median(values) if values else default




def _rate_table(
    observations: Sequence[RateObservation], slots: int
) -> tuple[dict[tuple[str, int], float], dict[tuple[str, int], float]]:
    """(파일/동시 수별 속도, 누적 관측 초). 최소 관측 시간을 못 채운 칸은 속도에 없음"""
    totals: dict[tuple[str, int], tuple[float, float]] = {}
    for observation in observations:
        load = max(1, min(observation.load, slots))
        work, sec = totals.get((observation.key, load), (0.0, 0.0))
        totals[(observation.key, load)] = (
            work + max(observation.work, 0.0),
            sec + max(observation.sec, 0.0),
        )
    rates: dict[tuple[str, int], float] = {}
    seconds: dict[tuple[str, int], float] = {}
    for (key, load), (work, sec) in totals.items():
        seconds[(key, load)] = sec
        if sec >= MIN_RATE_OBS_SEC and work > 0.0:
            rates[(key, load)] = work / sec
    return rates, seconds


def _machine_rate(
    rates: Mapping[tuple[str, int], float],
    seconds: Mapping[tuple[str, int], float],
    baseline_rate: float,
) -> float:
    """기기 공통 속도. 모든 파일의 깨끗한 관측을 단독 슬롯 속도로 환산한 관측 초 가중 평균

    - 동시 실행 관측은 슬롯 계수로 나눠 단독 슬롯 한 개의 속도로 표현
    - 관측 초가 PRIOR_WEIGHT_SEC만큼 쌓이면 기준 속도와 관측이 같은 무게가 되고, 그보다 적으면
      기준 속도를 앞세움. 관측이 없으면 기준 속도 그대로
    """
    weighted = 0.0
    observed = 0.0
    for (key, load), rate in rates.items():
        sec = seconds.get((key, load), 0.0)
        factor = slot_rate_factor(load)
        if sec <= 0.0 or factor <= 0.0:
            continue
        weighted += (rate / factor) * sec
        observed += sec
    return (baseline_rate * PRIOR_WEIGHT_SEC + weighted) / (PRIOR_WEIGHT_SEC + observed)


def _own_observation(
    key: str,
    load: int,
    rates: Mapping[tuple[str, int], float],
    seconds: Mapping[tuple[str, int], float],
    slots: int,
) -> tuple[float, float] | None:
    """파일 한 개의 관측을 목표 동시 수로 옮긴 (속도, 관측 초). 없으면 None

    - 같은 동시 수 관측을 먼저 쓰고, 없으면 관측 초가 가장 많은 동시 수를 슬롯 계수 비율로 옮김
    - 전체 처리량이 동시 수에 정비례한다고 보지 않고 단독 슬롯 속도 비율만 씀
    - 관측 초는 동시 수와 관계없이 파일 전체 관측 초를 씀. 신뢰도와 같은 근거
    """
    total_sec = sum(seconds.get((key, observed_load), 0.0) for observed_load in range(1, slots + 1))
    exact = rates.get((key, load))
    if exact is not None:
        return exact, total_sec
    candidates = [
        (seconds.get((key, observed_load), 0.0), observed_load)
        for observed_load in range(1, slots + 1)
        if (key, observed_load) in rates and observed_load != load
    ]
    if not candidates:
        return None
    source = max(candidates)[1]
    factor = slot_rate_factor(load) / slot_rate_factor(source)
    return rates[(key, source)] * factor, total_sec


def _item_rate(
    key: str,
    load: int,
    rates: Mapping[tuple[str, int], float],
    seconds: Mapping[tuple[str, int], float],
    machine_rate: float,
    slots: int,
) -> float:
    """파일 한 개의 슬롯 속도. 기기 공통 속도와 자기 관측을 관측 초로 가중해 섞음

    - 자기 관측이 없으면 기기 공통 속도 x 슬롯 계수
    - 자기 관측은 목표 동시 수로 옮긴 뒤, 관측 초가 PRIOR_WEIGHT_SEC_ITEM만큼 쌓이면 반반으로 섞임
    - 입력만으로 정해지므로 같은 상태, 같은 시각이면 결과가 같음
    """
    safe_load = max(1, min(load, slots))
    prior = machine_rate * slot_rate_factor(safe_load)
    own = _own_observation(key, safe_load, rates, seconds, slots)
    if own is None:
        return prior
    own_rate, own_sec = own
    return (prior * PRIOR_WEIGHT_SEC_ITEM + own_rate * own_sec) / (PRIOR_WEIGHT_SEC_ITEM + own_sec)



def _reliability(
    items: Sequence[ForecastItem], seconds: Mapping[tuple[str, int], float], slots: int
) -> tuple[tuple[str, float], ...]:
    """파일별 속도 관측 신뢰도(0~1). 누적 관측 시간이 RELIABLE_OBS_SEC에 닿으면 1"""
    rows: list[tuple[str, float]] = []
    for item in items:
        total = sum(seconds.get((item.key, load), 0.0) for load in range(1, slots + 1))
        rows.append((item.key, min(1.0, total / RELIABLE_OBS_SEC)))
    return tuple(rows)




@dataclass(slots=True)
class _Running:
    """일정 계산 중 항목 하나의 상태"""

    phase: ForecastPhase
    left: float


def forecast_finish(input: ForecastInput) -> Forecast:  # noqa: C901 - 스케줄 시뮬레이션 단계별 분기가 많음
    """전체 배치가 끝나는 시각과 남은 초를 구함

    - 진행 중 슬롯은 자기 남은 작업으로 채우고, 대기 항목은 제출 순서대로 첫 빈 슬롯에 넣음
    - 준비는 슬롯을 차지하고, 준비가 끝나면 같은 슬롯에서 본 인코딩을 이어서 셈
    - 본 인코딩 동시 수가 바뀌면 다음 사건까지의 남은 작업을 그때 속도로 줄이고 다시 계산함
    - 속도는 입력 관측만으로 정해지므로 같은 입력이면 결과가 같음
    """
    slots = max(input.slots, 1)
    rates, seconds = _rate_table(input.rate_observations, slots)
    machine_rate = _machine_rate(rates, seconds, input.baseline_rate)
    by_key = {item.key: item for item in input.items}

    def prep_for(key: str, load: int) -> float:
        item = by_key[key]
        precise_prep, simple_prep = prep_estimates(
            input.prep_observations, input.precise_budget_sec, load
        )
        return precise_prep if item.precise_tune else simple_prep

    def rate_at(key: str, load: int) -> float:
        return _item_rate(key, load, rates, seconds, machine_rate, slots)

    # - 진행 중(준비/본 인코딩) 항목만 담는 활성 집합. 단계마다 이 집합과 남은 항목 수만 보므로
    #   전체 항목을 매번 훑지 않음
    active: dict[str, _Running] = {}
    queue: deque[str] = deque()
    remaining = 0
    prep_count = 0
    for item in input.items:
        if item.phase == ForecastPhase.MAIN and item.duration_sec > 0.0:
            reached = min(max(item.position_sec, 0.0) / item.duration_sec, 1.0)
            active[item.key] = _Running(ForecastPhase.MAIN, max(item.work * (1.0 - reached), 0.0))
            remaining += 1
        elif item.phase == ForecastPhase.PREP:
            active[item.key] = _Running(ForecastPhase.PREP, 0.0)
            prep_count += 1
            remaining += 1
        elif item.phase in (ForecastPhase.DONE, ForecastPhase.SKIPPED):
            continue
        else:
            queue.append(item.key)
            remaining += 1

    # - 이미 준비 중인 항목은 지금 동시에 준비하는 수에 맞춰 남은 준비 초를 다시 잡음
    initial_prep = [key for key, entry in active.items() if entry.phase == ForecastPhase.PREP]
    for key in initial_prep:
        left = max(prep_for(key, len(initial_prep)) - max(by_key[key].prep_elapsed_sec, 0.0), 0.0)
        active[key].left = left

    def start_prep() -> None:
        """빈 슬롯에 대기 항목을 올리고 함께 준비하는 수에 맞는 예상 초를 배정

        - 같은 시각에 여러 항목이 준비를 시작하면 모두 그 묶음의 동시 준비 수를 씀
        """
        nonlocal prep_count
        count = min(max(slots - len(active), 0), len(queue))
        if count <= 0:
            return
        load = prep_count + count
        for _ in range(count):
            key = queue.popleft()
            active[key] = _Running(ForecastPhase.PREP, prep_for(key, load))
        prep_count += count

    start_prep()

    now = input.now_sec
    if remaining == 0:
        # - 대기 항목은 위에서 빈 슬롯에 올라가므로 여기 남는 경우는 진행할 항목이 없을 때뿐임
        return _result(input, now, seconds, slots)

    # - 항목은 준비 -> 본 인코딩, 본 인코딩 -> 완료의 두 번만 전이하고 매 단계 적어도 하나가
    #   전이하므로 항목 수에서 단계 상한을 구하면 잘리지 않음
    step_limit = SCHEDULE_STEPS_PER_ITEM * len(input.items) + 1
    for _step in range(step_limit):
        if not active:
            break
        load_main = sum(1 for entry in active.values() if entry.phase == ForecastPhase.MAIN)
        eta: dict[str, float] = {}
        for key, entry in active.items():
            if entry.phase == ForecastPhase.PREP:
                eta[key] = now + entry.left
            else:
                eta[key] = now + _work_seconds(entry.left, rate_at(key, load_main))
        next_sec = min(eta.values())
        step_sec = max(next_sec - now, 0.0)
        for key, entry in active.items():
            if entry.phase == ForecastPhase.PREP:
                entry.left = max(entry.left - step_sec, 0.0)
            else:
                entry.left = max(entry.left - step_sec * _effective_rate(rate_at(key, load_main)), 0.0)
        now = next_sec
        finished: list[str] = []
        for key, entry in active.items():
            if eta[key] <= now + 1e-9:
                if entry.phase == ForecastPhase.PREP:
                    entry.phase = ForecastPhase.MAIN
                    entry.left = by_key[key].work
                    prep_count -= 1
                else:
                    finished.append(key)
        for key in finished:
            del active[key]
            remaining -= 1
        start_prep()
        if remaining == 0:
            break
    finish = now
    return _result(input, finish, seconds, slots)


def _result(
    input: ForecastInput,
    finish: float,
    seconds: Mapping[tuple[str, int], float],
    slots: int,
) -> Forecast:
    """예측 결과 묶음. 남은 초는 0 아래로 내려가지 않게 함"""
    return Forecast(
        finish_sec=finish,
        remaining_sec=max(finish - input.now_sec, 0.0),
        slot_factors=tuple((load, slot_rate_factor(load)) for load in range(1, slots + 1)),
        reliability=_reliability(input.items, seconds, slots),
    )



class EtaTracker:
    """사건을 시각 순서로 받아 예측 입력을 만드는 누적기

    - 항목 결과는 그 사건이 와야만 반영함. 진행 표본은 동시 실행 수가 바뀐 구간을 건너뛰고 깨끗한 구간만 셈
    - 같은 시각에 같은 사건까지 넣은 상태면 snapshot이 같음
    """

    def __init__(
        self,
        items: Sequence[ForecastItem],
        slots: int,
        baseline_rate: float,
        precise_budget_sec: float = TUNE_TIME_BUDGET_SEC,
    ) -> None:
        self._items: tuple[ForecastItem, ...] = tuple(items)
        self._slots: int = max(slots, 1)
        self._baseline_rate: float = baseline_rate
        self._precise_budget_sec: float = precise_budget_sec
        self._phase: dict[str, ForecastPhase] = {item.key: item.phase for item in self._items}
        self._position: dict[str, float] = {item.key: item.position_sec for item in self._items}
        self._item_start: dict[str, float] = {}
        # - 생성자에서 MAIN으로 들어온 항목도 진행 사건을 받고 동시 실행 수에 세도록 등록
        self._main_start: dict[str, float] = {
            item.key: 0.0 for item in self._items if item.phase == ForecastPhase.MAIN
        }
        self._anchors: dict[str, tuple[float, float, int] | None] = {}
        self._load_changes: list[tuple[float, int]] = []
        self._load: int = self._main_load()
        self._rate_work: dict[tuple[str, int], float] = {}
        self._rate_sec: dict[tuple[str, int], float] = {}
        self._prep: list[PrepObservation] = []
        self._prep_load: int = self._prep_count()
        self._prep_changes: list[tuple[float, int]] = []
        self._prep_start_load: dict[str, int] = {}

    def record_item_start(self, at_sec: float, key: str) -> None:
        """항목의 준비 단계 시작"""
        if key not in self._phase:
            return
        self._item_start[key] = at_sec
        self._prep_start_load[key] = self._prep_load
        if self._phase[key] == ForecastPhase.QUEUED:
            self._phase[key] = ForecastPhase.PREP
            self._set_prep_load(at_sec)

    def record_main_start(self, at_sec: float, key: str) -> None:
        """본 인코딩 시작. 준비 소요와 동시 준비 수를 관측에 넣고 동시 실행 수를 다시 셈"""
        if key not in self._phase or self._phase[key] == ForecastPhase.MAIN:
            return
        self._main_start[key] = at_sec
        self._phase[key] = ForecastPhase.MAIN
        self._anchors.pop(key, None)
        self._position[key] = 0.0
        self._set_load(at_sec)
        self._set_prep_load(at_sec)
        started = self._item_start.get(key)
        if started is not None:
            item = next(entry for entry in self._items if entry.key == key)
            start_load = self._prep_start_load.pop(key, 0)
            dominant = self._dominant_load(self._prep_changes, started, at_sec, start_load)
            self._prep.append(
                PrepObservation(
                    precise_tune=item.precise_tune,
                    sec=max(at_sec - started, 0.0),
                    load=dominant or 0,
                )
            )

    def record_main_end(self, at_sec: float, key: str) -> None:
        """본 인코딩 종료. 동시 실행 수를 다시 세고 구간을 지배 동시 수로 귀속"""
        if key in self._phase:
            self._phase[key] = ForecastPhase.DONE
        self._anchors.pop(key, None)
        self._set_load(at_sec)

    def record_item_end(self, at_sec: float, key: str, done: bool) -> None:
        """항목 종료. 완료가 아니면 건너뜀으로 두고 동시 실행 수를 다시 셈"""
        if key not in self._phase:
            return
        self._phase[key] = ForecastPhase.DONE if done else ForecastPhase.SKIPPED
        self._anchors.pop(key, None)
        self._set_load(at_sec)
        self._set_prep_load(at_sec)

    def record_progress(self, at_sec: float, key: str, position_sec: float) -> None:
        """본 인코딩 진행 위치. 동시 실행 수가 바뀐 구간은 지배 동시 수로 귀속"""
        if key not in self._main_start or self._phase.get(key) != ForecastPhase.MAIN:
            return
        previous = self._anchors.get(key)
        item = next(entry for entry in self._items if entry.key == key)
        if previous is None:
            self._anchors[key] = (at_sec, position_sec, self._load)
            self._position[key] = position_sec
            return
        at, position, load = previous
        span = at_sec - at
        work = item.work * (position_sec - position) / item.duration_sec if item.duration_sec > 0.0 else 0.0
        if load == self._load:
            if span >= MIN_RATE_SPAN_SEC and work > 0.0:
                self._add_observation(key, load, work, span)
                self._anchors[key] = (at_sec, position_sec, self._load)
            elif position_sec < position:
                self._anchors[key] = (at_sec, position_sec, self._load)
        else:
            dominant = self._dominant_load(self._load_changes, at, at_sec, load)
            if span >= MIN_RATE_SPAN_SEC and work > 0.0 and dominant is not None:
                self._add_observation(key, dominant, work, span)
            self._anchors[key] = (at_sec, position_sec, self._load)
        self._position[key] = position_sec

    def _add_observation(self, key: str, load: int, work: float, sec: float) -> None:
        """속도 표본 한 구간을 동시 실행 수 칸에 누적"""
        work_key = (key, load)
        self._rate_work[work_key] = self._rate_work.get(work_key, 0.0) + work
        self._rate_sec[work_key] = self._rate_sec.get(work_key, 0.0) + sec

    def _set_load(self, at_sec: float) -> None:
        """본 인코딩 동시 수를 다시 세고 바뀌면 바뀐 시각을 기록

        - 구간 귀속에 쓰려고 동시 수 변화를 시각과 함께 남김. 앵커는 지우지 않음
        """
        load = self._main_load()
        if load != self._load:
            self._load = load
            self._load_changes.append((at_sec, load))

    def _prep_count(self) -> int:
        """준비 단계를 도는 항목 수"""
        return sum(1 for phase in self._phase.values() if phase == ForecastPhase.PREP)

    def _set_prep_load(self, at_sec: float) -> None:
        """동시 준비 수를 다시 세고 바뀌면 바뀐 시각을 기록. 준비 관측 귀속에 씀"""
        load = self._prep_count()
        if load != self._prep_load:
            self._prep_load = load
            self._prep_changes.append((at_sec, load))

    def _dominant_load(
        self,
        changes: Sequence[tuple[float, int]],
        start_sec: float,
        end_sec: float,
        start_load: int,
    ) -> int | None:
        """구간 [start_sec, end_sec]을 LOAD_ATTRIBUTION_SHARE 이상 차지한 동시 수. 없으면 None

        - 시작 이전 변화는 시작 시점 동시 수에 반영하고, 시작과 같은 시각 변화도 반영함
        """
        total = end_sec - start_sec
        if total <= 0.0:
            return None
        spans: dict[int, float] = {}
        previous = start_sec
        load = start_load
        for at, new_load in changes:
            if at < start_sec:
                load = new_load
                continue
            if at >= end_sec:
                break
            spans[load] = spans.get(load, 0.0) + (at - previous)
            previous = at
            load = new_load
        spans[load] = spans.get(load, 0.0) + (end_sec - previous)
        dominant = max(spans, key=lambda candidate: (spans[candidate], -candidate))
        return dominant if spans[dominant] >= LOAD_ATTRIBUTION_SHARE * total else None

    def snapshot(self, at_sec: float) -> ForecastInput:
        """지금까지 받은 사건만으로 예측 입력을 만듬. 미래 사건은 들어가지 않음"""
        items = tuple(
            ForecastItem(
                key=item.key,
                work=item.work,
                duration_sec=item.duration_sec,
                precise_tune=item.precise_tune,
                phase=self._phase.get(item.key, item.phase),
                position_sec=self._position.get(item.key, item.position_sec),
                prep_elapsed_sec=(
                    max(at_sec - self._item_start[item.key], 0.0)
                    if item.key in self._item_start
                    else item.prep_elapsed_sec
                ),
            )
            for item in self._items
        )
        observations = tuple(
            RateObservation(key=key, load=load, work=work, sec=self._rate_sec[(key, load)])
            for (key, load), work in self._rate_work.items()
        )
        return ForecastInput(
            now_sec=at_sec,
            slots=self._slots,
            baseline_rate=self._baseline_rate,
            items=items,
            rate_observations=observations,
            prep_observations=tuple(self._prep),
            precise_budget_sec=self._precise_budget_sec,
        )

    def forecast(self, at_sec: float) -> Forecast:
        """지금까지 받은 사건만으로 전체 완료 시각을 예측"""
        return forecast_finish(self.snapshot(at_sec))

    def _main_load(self) -> int:
        """본 인코딩을 도는 항목 수"""
        return sum(1 for key in self._main_start if self._phase.get(key) == ForecastPhase.MAIN)


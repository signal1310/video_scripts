"""완료 시각 예측 일반화 시험 도구의 분석 절차

- 민감도(perturb), 이탈 파일(loo), 합성 기기(synthetic)를 돌리고 통과 조건을 요약
- 사건 재생과 채점은 scripts/replay_encode_eta.py의 도우미를 재사용
- 입력은 정제 패킷의 배치와 사건뿐이며 화면 기록과 실제 종료는 채점에만 씀
"""

from __future__ import annotations

import argparse
import random
import statistics
from dataclasses import dataclass
from typing import Any

from scripts.replay_encode_eta_replay import (
    batch_metrics,
    fill_fps_from_batch,
    forecast_items,
    max_finish_drift,
    metric_value,
    normalise_packet,
    record_event,
    replay_batch,
    size_of,
    slots_of,
)

from src.core.encode import encode_eta_forecast
from src.core.encode.encode_eta_forecast import (
    ETA_FRAME_WEIGHT,
    ETA_OUTPUT_PIXEL_WEIGHT,
    ETA_SOURCE_PIXEL_WEIGHT,
    FRAME_COST_UNIT,
    MIN_RATE_OBS_SEC,
    PIXEL_FRAME_COST_UNIT,
    EtaTracker,
    ForecastItem,
    RateObservation,
    _rate_table,  # pyright: ignore[reportPrivateUsage]
    baseline_rate_from_speed_factor,
    eta_work,
    slot_rate_factor,
)
from src.core.encode.encode_progress_estimate import (
    RemainingEstimator,
    VideoWork,
    estimate_ready,
    work_fraction,
    work_plan,
)

# - 작업량 맞춤에 쓸 본 인코딩 구간 최소 길이(초). 시작 구간이 지배하는 짧은 구간을 뺌
FIT_MIN_MAIN_SEC: float = 5.0
# - 가중치 민감도 측정에 쓰는 기준 배속(1080p 30fps). 기본 배속과 같음
PERTURB_SPEED_FACTORS: tuple[float, ...] = (6.0, 8.0, 10.0)
# - 합성 기기 시뮬레이션의 슬롯 수와 준비 시간(초)
SYNTHETIC_SLOTS: int = 3
SYNTHETIC_PRECISE_PREP_SEC: float = 40.0
SYNTHETIC_SIMPLE_PREP_SEC: float = 6.0
# - 합성 진행 표본과 예측 갱신 주기(초)
SYNTHETIC_SAMPLE_SEC: float = 5.0
# - 합성 동시 실행 감속 범위. 두 개 동시에 0.4~1.0, 세 개는 그 값에 0.75~1.0을 더 곱함
SYNTHETIC_LOAD_TWO_RANGE: tuple[float, float] = (0.4, 1.0)
SYNTHETIC_LOAD_THREE_RANGE: tuple[float, float] = (0.75, 1.0)
# - 합성 시드 수와 기준 배속
SYNTHETIC_SEEDS: int = 40
SYNTHETIC_BASELINE_SPEED_FACTOR: float = 8.0
# - 합성 시뮬레이션 시간 간격(초)
SYNTHETIC_DT_SEC: float = 0.25
# - 이탈 비교의 예전 기기 공통 속도를 기준 속도 쪽으로 당기던 관측 초. 진단 비교에만 씀
LOO_MACHINE_PRIOR_SEC: float = 20.0
# - 합성 배치의 기본 계수 표와 이름. 첫 표는 모델 상수와 같음
SYNTHETIC_COST_TABLES: tuple[tuple[str, tuple[float, float, float]], ...] = (
    (
        "unperturbed (model)",
        (ETA_SOURCE_PIXEL_WEIGHT, ETA_OUTPUT_PIXEL_WEIGHT, ETA_FRAME_WEIGHT),
    ),
    ("cpu-like synthetic", (0.0, 1.0, 0.0)),
    ("decode-heavy synthetic", (0.8, 0.3, 10.23)),
)
_FEATURE_NAMES: tuple[str, str, str] = ("source pixel-frames", "output pixel-frames", "frames")


@dataclass(frozen=True, slots=True)
class MainInterval:
    """파일 하나의 본 인코딩 구간. solo_sec는 동시 실행 수를 단독 실행으로 환산한 초"""

    key: str
    sec: float
    solo_sec: float
    frames: float
    source_pixels: int
    output_pixels: int


def _solo_equivalent_sec(
    spans: list[tuple[float, int]], start_sec: float, end_sec: float
) -> float:
    """구간의 동시 실행 수 변화를 슬롯 계수로 나눠 단독 실행에 걸렸을 초로 환산"""
    total = 0.0
    previous = start_sec
    load = 1
    for at_sec, span_load in spans:
        if at_sec <= start_sec:
            load = span_load
            continue
        if at_sec >= end_sec:
            break
        total += (at_sec - previous) * slot_rate_factor(load)
        previous = at_sec
        load = span_load
    return total + (end_sec - previous) * slot_rate_factor(load)


def _output_pixels(plan_item: dict[str, Any]) -> int:
    """작업량과 같은 순서(출력 크기, crop 크기, 원본 크기)의 출력 화소 수"""
    source = (int(plan_item["source_width"]), int(plan_item["source_height"]))
    size = size_of(plan_item["output_size"]) or size_of(plan_item["crop_size"]) or source
    return size[0] * size[1]


def _main_intervals(
    batch: dict[str, Any], packed: list[tuple[float, dict[str, Any]]], fps_fallback: float
) -> list[MainInterval]:
    """본 인코딩 구간별 단독 환산 초와 마지막 진행 위치의 프레임 수. 완료 항목만 셈"""
    plan = {str(item["id"]): item for item in batch["plan_in_submission_order"]}
    active: dict[str, float] = {}
    spans: list[tuple[float, int]] = [(0.0, 1)]
    positions: dict[str, float] = {}
    intervals: list[MainInterval] = []
    for at_sec, event in packed:
        stage = event["stage"]
        key = str(event.get("id", ""))
        if stage == "main_encode":
            active[key] = at_sec
            spans.append((at_sec, max(1, len(active))))
        elif stage == "progress":
            positions[key] = float(event.get("pos", 0.0))
        elif stage == "item" and event.get("event") == "end" and key in active:
            start_sec = active.pop(key)
            spans.append((at_sec, max(1, len(active))))
            if event.get("end") != "done":
                continue
            item = plan[key]
            fps = float(item["fps"] or fps_fallback)
            intervals.append(
                MainInterval(
                    key=key,
                    sec=at_sec - start_sec,
                    solo_sec=_solo_equivalent_sec(spans, start_sec, at_sec),
                    frames=positions.get(key, 0.0) * fps,
                    source_pixels=int(item["source_width"]) * int(item["source_height"]),
                    output_pixels=_output_pixels(item),
                )
            )
    return intervals


def _features(interval: MainInterval) -> tuple[float, float, float]:
    """프레임 한 장 비용의 세 항목. 원본 화소프레임, 출력 화소프레임, 프레임 수"""
    return (
        interval.source_pixels / PIXEL_FRAME_COST_UNIT,
        interval.output_pixels / PIXEL_FRAME_COST_UNIT,
        1.0 / FRAME_COST_UNIT,
    )


def _predicted_sec(interval: MainInterval, weights: list[float]) -> float:
    """맞춘 계수로 구한 단독 환산 본 인코딩 초"""
    source, output, frame = _features(interval)
    return interval.frames * (weights[0] * source + weights[1] * output + weights[2] * frame)


def _ratio_spread(
    intervals: list[MainInterval], weights: list[float]
) -> tuple[float, float, float, int] | None:
    """단독 환산 초 / 예측 초의 (최소, 최대, 배율, 파일 수). 짧은 시작 구간은 뺌"""
    ratios: list[float] = []
    for interval in intervals:
        predicted = _predicted_sec(interval, weights)
        if interval.sec > FIT_MIN_MAIN_SEC and interval.frames > 0.0 and predicted > 0.0:
            ratios.append(interval.solo_sec / predicted)
    if not ratios:
        return None
    return (min(ratios), max(ratios), max(ratios) / min(ratios), len(ratios))


def _solve_linear(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    """가우스 소거법으로 연립 일차 방정식을 풂. 특이 행렬이면 None"""
    size = len(vector)
    rows = [[*matrix[row], vector[row]] for row in range(size)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(rows[row][column]))
        if abs(rows[pivot][column]) < 1e-12:
            return None
        rows[column], rows[pivot] = rows[pivot], rows[column]
        divisor = rows[column][column]
        rows[column] = [value / divisor for value in rows[column]]
        for row in range(size):
            if row != column and rows[row][column] != 0.0:
                factor = rows[row][column]
                rows[row] = [
                    value - factor * base
                    for value, base in zip(rows[row], rows[column], strict=True)
                ]
    return [rows[row][size] for row in range(size)]


def _least_squares(inputs: list[list[float]], targets: list[float]) -> list[float] | None:
    """정규 방정식으로 푸는 최소 제곱. 항목이 없거나 특이하면 None"""
    if not inputs:
        return None
    count = len(inputs[0])
    normalized = [
        [sum(values[i] * values[j] for values in inputs) for j in range(count)]
        for i in range(count)
    ]
    projected = [
        sum(values[i] * target for values, target in zip(inputs, targets, strict=True))
        for i in range(count)
    ]
    return _solve_linear(normalized, projected)


def _fit_weights(intervals: list[MainInterval]) -> tuple[list[float], list[str], int]:
    """세 항목 최소 제곱 계수와 음수라 뺀 항목 이름, 맞춤에 쓴 파일 수"""
    usable = [
        interval
        for interval in intervals
        if interval.sec > FIT_MIN_MAIN_SEC and interval.frames > 0.0
    ]
    weights = [0.0, 0.0, 0.0]
    dropped: list[str] = []
    active = [0, 1, 2]
    while active:
        inputs = [[_features(interval)[index] for index in active] for interval in usable]
        targets = [interval.solo_sec / interval.frames for interval in usable]
        solution = _least_squares(inputs, targets)
        if solution is None:
            return weights, dropped, len(usable)
        negative = [index for index, value in zip(active, solution, strict=True) if value < 0.0]
        if not negative:
            for index, value in zip(active, solution, strict=True):
                weights[index] = value
            return weights, dropped, len(usable)
        for index in negative:
            dropped.append(_FEATURE_NAMES[index])
            active.remove(index)
    return weights, dropped, len(usable)


def run_fit(packet_path: str, fps_fallback: float) -> int:
    """fps를 아는 배치에서 세 계수를 맞추고, 나머지 배치는 맞춤에 쓰지 않은 채점으로 보여 줌"""
    batches = normalise_packet(packet_path)
    fit_choice = next(
        (
            (batch, packed)
            for batch, packed in batches
            if all(item["fps"] is not None for item in batch["plan_in_submission_order"])
        ),
        None,
    )
    if fit_choice is None:
        print("fit: fps를 아는 배치가 없어 프레임 항목을 맞출 수 없음")
        return 1
    fit_batch, fit_packed = fit_choice
    weights, dropped, samples = _fit_weights(_main_intervals(fit_batch, fit_packed, fps_fallback))
    print(
        f"fit batch {fit_batch['batch']} in-sample: {samples} main-encode intervals over "
        f"{FIT_MIN_MAIN_SEC:.0f}s with a known frame count"
    )
    print(
        f"  weights: source pixel-frames {weights[0]:.4f}, output pixel-frames {weights[1]:.4f}, "
        f"frames {weights[2]:.4f}"
    )
    for name in dropped:
        print(f"  dropped negative term: {name}")
    for batch, packed in batches:
        intervals = _main_intervals(batch, packed, fps_fallback)
        spread = _ratio_spread(intervals, weights)
        role = "in-sample" if batch is fit_batch else "held-out"
        fallback = any(item["fps"] is None for item in batch["plan_in_submission_order"])
        note = f", fps fallback {fps_fallback:.0f}" if fallback else ""
        if spread is None:
            print(f"  batch {batch['batch']} {role}{note}: no scorable file")
            continue
        minimum, maximum, ratio, count = spread
        print(
            f"  batch {batch['batch']} {role}{note}: actual/predicted min {minimum:.2f} "
            f"max {maximum:.2f} spread {ratio:.2f}x ({count} files)"
        )
    return 0


@dataclass(frozen=True, slots=True)
class PerturbCondition:
    """민감도 조건 하나. weights가 None이면 슬롯 계수 조건"""

    label: str
    weights: tuple[float, float, float] | None = None
    slot_factor: float | None = None


def _perturb_conditions() -> list[PerturbCondition]:
    """세 계수 x0.5/x2, 합성 프로파일 두 개, 기준, 슬롯 계수 두 조건"""
    base = (ETA_SOURCE_PIXEL_WEIGHT, ETA_OUTPUT_PIXEL_WEIGHT, ETA_FRAME_WEIGHT)
    conditions: list[PerturbCondition] = []
    for index, name in enumerate(("source", "output", "frame")):
        for scale in (0.5, 2.0):
            tuned = list(base)
            tuned[index] = base[index] * scale
            conditions.append(
                PerturbCondition(f"{name} x{scale:g}", (tuned[0], tuned[1], tuned[2]))
            )
    # - 아래 두 프로파일은 측정값이 아니라 가정한 합성 비용 표임
    conditions.append(PerturbCondition("cpu-like synthetic", (0.0, 1.0, 0.0)))
    conditions.append(PerturbCondition("decode-heavy synthetic", (0.8, 0.3, 10.23)))
    conditions.append(PerturbCondition("unperturbed", base))
    conditions.append(PerturbCondition("slot factor 0.35", slot_factor=0.35))
    conditions.append(PerturbCondition("slot factor 0.7", slot_factor=0.7))
    return conditions


def _passes(mae: float, drift: float, screen_mae: float, screen_drift: float) -> bool:
    """화면 기준선보다 평균 오차와 완료 시각 흔들림이 모두 크지 않아야 통과"""
    return mae <= screen_mae and drift <= screen_drift


@dataclass(frozen=True, slots=True)
class PerturbResult:
    """조건 한 개를 세 배속으로 돌린 결과와 화면 기준선 대비 판정"""

    batch_id: str
    label: str
    mae: float
    bias: float
    worst_error: float
    drift: float
    screen_mae: float
    screen_drift: float
    passed: bool


def _screen_baseline(
    batch: dict[str, Any],
    packed: list[tuple[float, dict[str, Any]]],
    fps_fallback: float,
    work_model: str,
) -> tuple[float, float] | None:
    """화면에 기록된 남은 시간의 평균 오차와 완료 시각 흔들림(배속과 무관)

    - 배치 끝 사건이 없어 실제 종료를 모르면 None
    """
    rows, end_sec, _slots, solo_sec = replay_batch(batch, packed, 8.0, fps_fallback, None, work_model)
    if end_sec is None:
        return None
    metrics = batch_metrics(rows, end_sec, solo_sec)
    return metric_value(metrics, "baseline_mae"), metric_value(metrics, "baseline_max_finish_drift_60")


def _condition_metrics(
    batch: dict[str, Any],
    packed: list[tuple[float, dict[str, Any]]],
    fps_fallback: float,
    work_model: str,
    condition: PerturbCondition,
) -> list[dict[str, float | int | None]]:
    """조건 하나를 기준 배속마다 재생한 채점 결과 목록. 슬롯 계수는 실행 중에만 바꿈"""
    rows: list[dict[str, float | int | None]] = []
    previous_factor = encode_eta_forecast.CONCURRENT_SLOT_FACTOR
    if condition.slot_factor is not None:
        encode_eta_forecast.CONCURRENT_SLOT_FACTOR = condition.slot_factor
    try:
        for factor in PERTURB_SPEED_FACTORS:
            replay_rows, end_sec, _slots, solo_sec = replay_batch(
                batch, packed, factor, fps_fallback, None, work_model, condition.weights
            )
            if end_sec is None:
                continue
            rows.append(batch_metrics(replay_rows, end_sec, solo_sec))
    finally:
        encode_eta_forecast.CONCURRENT_SLOT_FACTOR = previous_factor
    return rows


def _observations_after_replay(
    batch: dict[str, Any],
    packed: list[tuple[float, dict[str, Any]]],
    fps_fallback: float,
    work_model: str,
) -> tuple[RateObservation, ...]:
    """배치 사건을 끝까지 재생해 얻은 깨끗한 속도 관측"""
    items = forecast_items(batch, fps_fallback, work_model)
    slots = slots_of(packed)
    tracker = EtaTracker(items, slots, baseline_rate_from_speed_factor(8.0))
    for at_sec, event in packed:
        record_event(tracker, at_sec, event)
    end_sec = max(at for at, _event in packed)
    return tracker.snapshot(end_sec).rate_observations


def _run_perturb(
    batches: list[tuple[dict[str, Any], list[tuple[float, dict[str, Any]]]]],
    fps_fallback: float,
    work_model: str,
) -> tuple[list[PerturbResult], int]:
    """가중치와 슬롯 계수를 흔들어 화면 기준선 대비 채점. 조건마다 세 배속의 평균

    - 배치 끝 사건이 없어 실제 종료를 모르는 배치는 정확도 합계에서 빼고 수를 돌려줌
    """
    results: list[PerturbResult] = []
    excluded = 0
    print(
        "\n== perturbation sensitivity (MAE/bias/worst-error mean over speed factors "
        + ", ".join(f"{factor:g}" for factor in PERTURB_SPEED_FACTORS)
        + "; drift is the worst over any 60s window; "
        + "PASS if mean MAE <= screen MAE and worst drift <= screen drift) =="
    )
    print("  (cpu-like and decode-heavy profiles are synthetic cost tables, not measurements)")
    for batch, packed in batches:
        baseline = _screen_baseline(batch, packed, fps_fallback, work_model)
        if baseline is None:
            excluded += 1
            print(f"\nbatch {batch['batch']}: no batch end event, excluded from accuracy totals")
            continue
        screen_mae, screen_drift = baseline
        print(f"\nbatch {batch['batch']}: screen baseline MAE {screen_mae:.2f}s, drift {screen_drift:.2f}s")
        for condition in _perturb_conditions():
            metrics = _condition_metrics(batch, packed, fps_fallback, work_model, condition)
            mae = statistics.fmean(metric_value(row, "candidate_mae") for row in metrics)
            bias = statistics.fmean(metric_value(row, "candidate_bias") for row in metrics)
            worst = statistics.fmean(metric_value(row, "candidate_max") for row in metrics)
            drift = max(metric_value(row, "max_finish_drift_60") for row in metrics)
            passed = _passes(mae, drift, screen_mae, screen_drift)
            results.append(
                PerturbResult(
                    batch_id=str(batch["batch"]),
                    label=condition.label,
                    mae=mae,
                    bias=bias,
                    worst_error=worst,
                    drift=drift,
                    screen_mae=screen_mae,
                    screen_drift=screen_drift,
                    passed=passed,
                )
            )
            print(
                f"  {condition.label:26} MAE {mae:6.2f}s bias {bias:+6.2f}s "
                f"max {worst:+6.1f}s drift {drift:6.1f}s  {'PASS' if passed else 'FAIL'}"
            )
    return results, excluded


@dataclass(frozen=True, slots=True)
class LooRow:
    """파일 하나의 이탈 예측 비교. 자기 관측 속도와 두 예측의 상대 오차"""

    key: str
    load: int
    actual: float
    machine: float
    machine_rel: float | None
    median: float | None
    median_rel: float | None


def _machine_rate(
    rates: dict[tuple[str, int], float],
    seconds: dict[tuple[str, int], float],
    baseline_rate: float,
) -> float:
    """이탈 비교용 예전 기기 공통 속도. 관측 초 가중 평균을 기준 속도 쪽으로 당김

    - 예측 모델에서는 더 이상 쓰지 않고, 새 계수 맞춤과 비교하는 진단에만 씀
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
    return (baseline_rate * LOO_MACHINE_PRIOR_SEC + weighted) / (LOO_MACHINE_PRIOR_SEC + observed)


def _loo_rows(
    observations: list[RateObservation],
    baseline_rate: float,
    slots: int,
) -> list[LooRow]:
    """파일마다 다른 파일의 관측만으로 그 파일 속도를 예측해 자기 관측과 비교

    - 기기 공통 속도 경로: 다른 파일 관측으로 `_machine_rate`를 구하고 자기 동시 수의
      슬롯 계수를 곱함. 자기 관측은 쓰지 않음
    - 빌린 중앙값: 같은 동시 수에서 다른 파일들의 관측 속도 중앙값. 1단계에서 쓴 방법
    """
    rates, seconds = _rate_table(observations, slots)
    total = {
        key: sum(seconds.get((key, load), 0.0) for load in range(1, slots + 1))
        for key, _load in rates
    }
    rows: list[LooRow] = []
    for key in sorted({key for key, _load in rates if total.get(key, 0.0) >= MIN_RATE_OBS_SEC}):
        cells = [(seconds[(observed, load)], load) for (observed, load) in rates if observed == key]
        load = max(cells)[1]
        actual = rates[(key, load)]
        others = [observation for observation in observations if observation.key != key]
        other_rates, other_seconds = _rate_table(others, slots)
        machine = _machine_rate(other_rates, other_seconds, baseline_rate)
        predicted = machine * slot_rate_factor(load)
        borrowed = [rate for (_key, other_load), rate in other_rates.items() if other_load == load]
        median_rate = statistics.median(borrowed) if borrowed else None
        rows.append(
            LooRow(
                key=key,
                load=load,
                actual=actual,
                machine=predicted,
                machine_rel=abs(predicted - actual) / actual if actual > 0.0 else None,
                median=median_rate,
                median_rel=(
                    abs(median_rate - actual) / actual
                    if median_rate is not None and actual > 0.0
                    else None
                ),
            )
        )
    return rows


def _loo_summary(rows: list[LooRow]) -> dict[str, int | float | None]:
    """기기 공통 속도와 빌린 중앙값의 절대 상대 오차 평균/중앙값"""
    machine = [row.machine_rel for row in rows if row.machine_rel is not None]
    median = [row.median_rel for row in rows if row.median_rel is not None]
    return {
        "count": len(rows),
        "machine_count": len(machine),
        "machine_mean": statistics.fmean(machine) if machine else None,
        "machine_median": statistics.median(machine) if machine else None,
        "median_count": len(median),
        "median_mean": statistics.fmean(median) if median else None,
        "median_median": statistics.median(median) if median else None,
    }


def _run_loo(
    batches: list[tuple[dict[str, Any], list[tuple[float, dict[str, Any]]]]],
    fps_fallback: float,
    work_model: str,
) -> None:
    """배치마다 파일 하나를 빼고 그 속도를 예측해 두 방법의 상대 오차를 비교"""
    print("\n== leave-one-file-out rate prediction (relative error vs the file's own rate) ==")
    for batch, packed in batches:
        slots = slots_of(packed)
        observations = list(_observations_after_replay(batch, packed, fps_fallback, work_model))
        rows = _loo_rows(observations, baseline_rate_from_speed_factor(8.0), slots)
        summary = _loo_summary(rows)
        print(
            f"\nbatch {batch['batch']}: {summary['count']} files with >={MIN_RATE_OBS_SEC:g}s clean observation"
        )
        for row in rows:
            median_text = f"{row.median:9.3f}" if row.median is not None else "      n/a"
            median_rel_text = (
                f"{row.median_rel * 100.0:6.1f}%" if row.median_rel is not None else "   n/a"
            )
            machine_rel = row.machine_rel if row.machine_rel is not None else 0.0
            print(
                f"  {row.key:>4}  {row.load:>3}  {row.actual:10.3f}  "
                f"{row.machine:9.3f} {machine_rel * 100.0:5.1f}%  {median_text}  {median_rel_text}"
            )
        machine_mean = summary["machine_mean"]
        machine_median = summary["machine_median"]
        median_mean = summary["median_mean"]
        median_median = summary["median_median"]
        if machine_mean is not None and machine_median is not None:
            print(
                f"  machine-rate: mean {float(machine_mean) * 100.0:.1f}% "
                f"median {float(machine_median) * 100.0:.1f}% over {summary['machine_count']} files"
            )
        else:
            print("  machine-rate: no prediction")
        if median_mean is not None and median_median is not None:
            print(
                f"  borrowed-median: mean {float(median_mean) * 100.0:.1f}% "
                f"median {float(median_median) * 100.0:.1f}% over {summary['median_count']} files"
            )
        else:
            print("  borrowed-median: no prediction")


@dataclass(frozen=True, slots=True)
class SyntheticItem:
    """합성 배치 항목. 패킷의 계획에서 id, 길이, fps, 화소 크기만 가져옴"""

    key: str
    duration_sec: float
    fps: float
    source_size: tuple[int, int]
    output_size: tuple[int, int] | None
    precise_tune: bool


def _synthetic_items(batch: dict[str, Any], fps_fallback: float) -> tuple[SyntheticItem, ...]:
    """배치 계획에서 합성 항목을 만듬. 제출 순서를 유지"""
    return tuple(
        SyntheticItem(
            key=str(item["id"]),
            duration_sec=float(item["source_duration_sec"]),
            fps=float(item["fps"] or fps_fallback),
            source_size=(int(item["source_width"]), int(item["source_height"])),
            output_size=size_of(item["output_size"]),
            precise_tune=bool(item["precise_tune"]),
        )
        for item in batch["plan_in_submission_order"]
    )


def _synthetic_work(item: SyntheticItem, weights: tuple[float, float, float]) -> float:
    """합성 항목의 계수 표 작업량. 단독 인코딩 시간을 여기서 이끌어 냄"""
    work = eta_work(item.duration_sec, item.fps, item.source_size, item.output_size, weights=weights)
    if work is None:
        raise ValueError(f"합성 작업량을 계산할 수 없는 항목: {item.key}")
    return work


def _synthetic_solo_sec(item: SyntheticItem, weights: tuple[float, float, float]) -> float:
    """계수 표 작업량을 기준 속도로 나눈 단독 인코딩 초. 무거운 파일일수록 김"""
    return _synthetic_work(item, weights) / baseline_rate_from_speed_factor(SYNTHETIC_BASELINE_SPEED_FACTOR)


def _simulate_synthetic(
    items: tuple[SyntheticItem, ...],
    true_weights: tuple[float, float, float],
    model_weights: tuple[float, float, float],
    seed: int,
) -> dict[str, float]:
    """세 슬롯으로 합성 배치를 돌려 EtaTracker 예측을 채점

    - 실제 처리 속도는 true_weights 작업량으로 정한 단독 초에서 나오고, 예측 모델은 model_weights 작업량을 씀
    - 두 개 동시 실행은 감속 계수, 세 개는 그 계수에 추가 감속을 곱함. 시드로만 정해짐
    - 준비 40초/6초, 진행 표본과 예측 갱신은 5초마다
    - 화면 기준선은 같은 사건 열에 화면 추정기(`RemainingEstimator`, 옛 작업량 식)를 재생해 구함
    """
    baseline_rate = baseline_rate_from_speed_factor(SYNTHETIC_BASELINE_SPEED_FACTOR)
    solo_sec = {item.key: _synthetic_solo_sec(item, true_weights) for item in items}
    durations = {item.key: item.duration_sec for item in items}
    prep = {
        item.key: (SYNTHETIC_PRECISE_PREP_SEC if item.precise_tune else SYNTHETIC_SIMPLE_PREP_SEC)
        for item in items
    }
    rng = random.Random(seed)
    gain_two = {item.key: rng.uniform(*SYNTHETIC_LOAD_TWO_RANGE) for item in items}
    gain_three = {
        item.key: gain_two[item.key] * rng.uniform(*SYNTHETIC_LOAD_THREE_RANGE) for item in items
    }
    tracker = EtaTracker(
        tuple(
            ForecastItem(
                key=item.key,
                work=_synthetic_work(item, model_weights),
                duration_sec=item.duration_sec,
                precise_tune=item.precise_tune,
            )
            for item in items
        ),
        SYNTHETIC_SLOTS,
        baseline_rate,
    )
    screen_paths = [item.key for item in items]
    screen_plan = work_plan(
        [
            VideoWork(
                duration_sec=item.duration_sec,
                fps=item.fps,
                output_size=item.output_size,
                source_width=item.source_size[0],
                source_height=item.source_size[1],
            )
            for item in items
        ]
    )
    screen = RemainingEstimator(SYNTHETIC_SLOTS)
    screen.start(
        dict(zip(screen_paths, screen_plan, strict=True)),
        {item.key for item in items if item.precise_tune},
    )
    dt = SYNTHETIC_DT_SEC
    now = 0.0
    queue = [item.key for item in items]
    # - 항목 상태: [단계(0=준비, 1=본 인코딩), 남은 준비 초, 처리한 원본 초]
    state: dict[str, list[float]] = {}
    next_progress: dict[str, float] = {}
    ticks: list[tuple[float, float]] = []
    screen_ticks: list[tuple[float, float]] = []
    done_keys: set[str] = set()
    first_main_at: float | None = None
    next_tick = SYNTHETIC_SAMPLE_SEC
    done_at: list[float] = []

    def start(key: str) -> None:
        state[key] = [0.0, prep[key], 0.0]
        tracker.record_item_start(now, key)
        screen.mark_started(key, now)

    while queue and len(state) < SYNTHETIC_SLOTS:
        start(queue.pop(0))
    while state:
        now += dt
        main_keys = [key for key, entry in state.items() if entry[0] == 1.0]
        load = max(1, min(len(main_keys), SYNTHETIC_SLOTS))
        for key in list(state):
            entry = state[key]
            if entry[0] == 0.0:
                entry[1] = max(entry[1] - dt, 0.0)
                if entry[1] <= 0.0:
                    entry[0] = 1.0
                    tracker.record_main_start(now, key)
                    screen.mark_main(key, now)
                    if first_main_at is None:
                        first_main_at = now
                    next_progress[key] = now + SYNTHETIC_SAMPLE_SEC
                continue
            gain = 1.0 if load == 1 else (gain_three[key] if load >= 3 else gain_two[key])
            entry[2] = min(entry[2] + dt * (durations[key] / solo_sec[key]) * gain, durations[key])
            if now >= next_progress[key]:
                tracker.record_progress(now, key, entry[2])
                next_progress[key] += SYNTHETIC_SAMPLE_SEC
            if entry[2] >= durations[key]:
                tracker.record_main_end(now, key)
                tracker.record_item_end(now, key, True)
                done_at.append(now)
                done_keys.add(key)
                del state[key]
        while queue and len(state) < SYNTHETIC_SLOTS:
            start(queue.pop(0))
        if now >= next_tick:
            ticks.append((now, tracker.forecast(now).remaining_sec))
            positions = [
                state[key][2] if key in state else (durations[key] if key in done_keys else 0.0)
                for key in screen_paths
            ]
            finished = [key in done_keys for key in screen_paths]
            fraction = work_fraction(screen_plan, finished, positions)
            encode_elapsed = 0.0 if first_main_at is None else max(now - first_main_at, 0.0)
            estimate = screen.update(now, screen_paths, finished, positions)
            if (
                estimate is not None
                and estimate.seconds is not None
                and estimate_ready(fraction, encode_elapsed)
            ):
                screen_ticks.append((now, estimate.seconds))
            next_tick += SYNTHETIC_SAMPLE_SEC
    end = max(done_at) if done_at else now
    errors = [predicted - (end - at) for at, predicted in ticks]
    finishes = [(at, at + predicted) for at, predicted in ticks]
    screen_finishes = [(at, at + seconds) for at, seconds in screen_ticks]
    return {
        "mae": statistics.fmean(abs(error) for error in errors) if errors else 0.0,
        "bias": statistics.fmean(errors) if errors else 0.0,
        "drift": max_finish_drift(finishes) or 0.0,
        "screen_drift": max_finish_drift(screen_finishes) or 0.0,
        "finish": end,
    }


@dataclass(frozen=True, slots=True)
class SyntheticResult:
    """합성 기기 한 대의 완료 시각 흔들림과 화면 기준선 대비 판정"""

    batch_id: str
    label: str
    drift: float
    screen_drift: float
    passed: bool


def _mean_sd(runs: list[dict[str, float]], key: str) -> tuple[float, float]:
    """시드별 결과 목록에서 한 지표의 평균과 표준 편차"""
    values = [run[key] for run in runs]
    return statistics.fmean(values), statistics.pstdev(values)


def _run_synthetic(
    batches: list[tuple[dict[str, Any], list[tuple[float, dict[str, Any]]]]],
    fps_fallback: float,
) -> list[SyntheticResult]:
    """합성 기기 세 개의 계수 표마다 40 시드로 예측 오차와 화면 기준선 대비 판정을 냄"""
    model_weights = (ETA_SOURCE_PIXEL_WEIGHT, ETA_OUTPUT_PIXEL_WEIGHT, ETA_FRAME_WEIGHT)
    results: list[SyntheticResult] = []
    print(
        "\n== synthetic machines (3 slots, prep 40s precise / 6s other, "
        f"{SYNTHETIC_SEEDS} seeded draws; mean +- sd) =="
    )
    print("  (cost tables are synthetic, speeds derive from the table, not the packet timings)")
    print("  (screen baseline replays RemainingEstimator on the same synthetic event sequence)")
    for batch, _packed in batches:
        items = _synthetic_items(batch, fps_fallback)
        print(f"\nbatch {batch['batch']}: {len(items)} items")
        print("  cost table                MAE        bias          drift   screen drift  finish  verdict")
        for label, true_weights in SYNTHETIC_COST_TABLES:
            runs = [
                _simulate_synthetic(items, true_weights, model_weights, seed)
                for seed in range(SYNTHETIC_SEEDS)
            ]

            mae, mae_sd = _mean_sd(runs, "mae")
            bias, bias_sd = _mean_sd(runs, "bias")
            drift, drift_sd = _mean_sd(runs, "drift")
            screen_drift, _screen_sd = _mean_sd(runs, "screen_drift")
            finish, finish_sd = _mean_sd(runs, "finish")
            passed = drift <= screen_drift
            results.append(
                SyntheticResult(
                    batch_id=str(batch["batch"]),
                    label=label,
                    drift=drift,
                    screen_drift=screen_drift,
                    passed=passed,
                )
            )
            print(
                f"  {label:24} {mae:5.1f}+-{mae_sd:4.1f} {bias:+6.1f}+-{bias_sd:4.1f} "
                f"{drift:5.1f}+-{drift_sd:4.1f} {screen_drift:9.1f} {finish:8.1f}+-{finish_sd:4.1f} "
                f"{'PASS' if passed else 'FAIL'}"
            )
    return results


def _run_matrix(
    batches: list[tuple[dict[str, Any], list[tuple[float, dict[str, Any]]]]],
    fps_fallback: float,
    work_model: str,
) -> int:
    """민감도, 이탈 파일 예측, 합성 기기를 모두 돌리고 통과 조건을 요약"""
    perturb, excluded = _run_perturb(batches, fps_fallback, work_model)
    _run_loo(batches, fps_fallback, work_model)
    synthetic = _run_synthetic(batches, fps_fallback)
    failed_perturb = [result for result in perturb if not result.passed]
    failed_synthetic = [result for result in synthetic if not result.passed]
    total = len(perturb) + len(synthetic)
    failed = len(failed_perturb) + len(failed_synthetic)
    print(
        f"\n== SUMMARY: {len(perturb)} perturb + {len(synthetic)} synthetic conditions, "
        f"{total - failed} PASS, {failed} FAIL =="
    )
    if excluded:
        print(f"  excluded {excluded} batch(es) with no batch end event from accuracy totals")
    for result in failed_perturb:
        print(
            f"  FAIL batch {result.batch_id} {result.label}: "
            f"MAE {result.mae:.2f}s vs screen {result.screen_mae:.2f}s, "
            f"drift {result.drift:.1f}s vs screen {result.screen_drift:.1f}s"
        )
    for synthetic_result in failed_synthetic:
        print(
            f"  FAIL batch {synthetic_result.batch_id} {synthetic_result.label}: "
            f"drift {synthetic_result.drift:.1f}s vs screen {synthetic_result.screen_drift:.1f}s"
        )
    return 0


def run_analysis(
    args: argparse.Namespace,
    batches: list[tuple[dict[str, Any], list[tuple[float, dict[str, Any]]]]],
) -> int:
    """분석 옵션을 fps 진단 채움 뒤에 차례로 실행

    - fps 자동 채움은 하지 않음. 패킷의 id는 배치마다 매긴 순번이라 같은 영상이 아님
    - 사용자가 원본 배치를 지정한 `--fps-from-batch`만 적용
    """
    if args.fps_from_batch is not None:
        filled = fill_fps_from_batch(batches, str(args.fps_from_batch))
        if filled:
            print(
                f"fps from batch {args.fps_from_batch} (diagnostics only): {len(filled)} items filled"
            )
        else:
            print(f"fps from batch {args.fps_from_batch}: no item to fill")
    selected = [
        (batch, packed)
        for batch, packed in batches
        if args.batch == "all" or str(batch["batch"]) == str(args.batch)
    ]
    if args.matrix:
        return _run_matrix(selected, args.fps_fallback, args.work_model)
    if args.perturb:
        _run_perturb(selected, args.fps_fallback, args.work_model)
    if args.loo:
        _run_loo(selected, args.fps_fallback, args.work_model)
    if args.synthetic_machines:
        _run_synthetic(selected, args.fps_fallback)
    return 0










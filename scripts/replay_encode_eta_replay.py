"""완료 시각 예측 재생의 공용 절차

- 정제 패킷을 일시중지를 뺀 배치 경과 초 순서로 바꾸고 사건을 추적기에 전달
- 계획의 불변 입력만 예측에 넘기고, 화면에 기록된 남은 시간(display_sec), raw_sec, smooth_sec,
  실제 배치 종료 시각은 채점에만 씀
- 사건은 시각 순서로 전달하며, 항목 결과는 그 사건 시점에만 알 수 있음
- 78은 fps가 없어 대체 fps를 씀. 채점 시각은 일시중지를 뺀 배치 경과 초로 맞춤
- CLI(scripts/replay_encode_eta.py)와 분석(scripts/replay_encode_eta_analysis.py)이 함께 씀
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.encode.encode_eta_forecast import (
    EtaTracker,
    ForecastItem,
    baseline_rate_from_speed_factor,
    eta_work,
)

FPS_FALLBACK_DEFAULT: float = 30.0
BASELINE_SPEED_FACTOR_DEFAULT: float = 8.0
# - 완료 시각 흔들림을 재는 창 길이(초). 이 창에 함께 든 시각들의 예측 완료 시각 폭을 씀
FINISH_DRIFT_WINDOW_SEC: float = 60.0


def _work_of(plan_item: dict[str, Any], fps_fallback: float) -> float:
    size = plan_item["output_size"] or plan_item["crop_size"] or [
        plan_item["source_width"],
        plan_item["source_height"],
    ]
    fps = plan_item["fps"] or fps_fallback
    return float(plan_item["source_duration_sec"]) * float(size[0]) * float(size[1]) * float(fps)


def size_of(value: Any) -> tuple[int, int] | None:
    """JSON 크기 목록을 화소 크기로 바꿈. 없거나 0이면 None"""
    if not value:
        return None
    width = int(value[0])
    height = int(value[1])
    if width <= 0 or height <= 0:
        return None
    return (width, height)


def _new_work(
    plan_item: dict[str, Any],
    fps_fallback: float,
    weights: tuple[float, float, float] | None = None,
) -> float:
    """eta_work로 구한 영상별 작업량. 원본 크기가 없으면 계산할 수 없음"""
    fps = float(plan_item["fps"] or fps_fallback)
    source = (int(plan_item["source_width"]), int(plan_item["source_height"]))
    work = eta_work(
        float(plan_item["source_duration_sec"]),
        fps,
        source,
        size_of(plan_item["output_size"]),
        size_of(plan_item["crop_size"]),
        weights=weights,
    )
    if work is None:
        raise ValueError(f"작업량을 계산할 수 없는 항목: {plan_item['id']}")
    return work


def _work_for(
    plan_item: dict[str, Any],
    fps_fallback: float,
    work_model: str,
    weights: tuple[float, float, float] | None = None,
) -> float:
    """선택한 작업량 식. old는 길이 x 출력 화소 x fps, new는 eta_work"""
    if work_model == "old":
        return _work_of(plan_item, fps_fallback)
    return _new_work(plan_item, fps_fallback, weights)


def normalise_packet(packet_path: str) -> list[tuple[dict[str, Any], list[tuple[float, dict[str, Any]]]]]:
    """패킷 사건을 일시중지를 뺀 배치 경과 초 순서로 바꿈

    - 일시중지 동안 들어온 사건도 멈춘 시계(일시중지 시작에서 뺀 값)로 옮김
    - 이미 멈춘 상태의 두 번째 pause_all은 무시해 첫 시작 시각을 유지함
    - 정렬된 사건을 단조 증가 시각으로 옮기므로 packed 시각은 뒤로 가지 않음
    """
    with open(packet_path, encoding="utf-8") as handle:
        packet = json.load(handle)
    batches: list[tuple[dict[str, Any], list[tuple[float, dict[str, Any]]]]] = []
    for batch in packet["batches"]:
        events = sorted(batch["events"], key=lambda event: event["t"])
        paused_sec = 0.0
        pause_started: float | None = None
        packed: list[tuple[float, dict[str, Any]]] = []
        for event in events:
            stripped = {key: value for key, value in event.items() if key != "t"}
            action = event.get("action") if event["stage"] == "control" else None
            if action == "pause_all":
                if pause_started is None:
                    pause_started = float(event["t"])
                at = pause_started - paused_sec
            elif action == "resume_all" and pause_started is not None:
                at = pause_started - paused_sec
                paused_sec += event["t"] - pause_started
                pause_started = None
            elif pause_started is not None:
                at = pause_started - paused_sec
            else:
                at = event["t"] - paused_sec
            packed.append((at, stripped))
        batches.append((batch, packed))
    return batches


def record_event(tracker: EtaTracker, at_sec: float, event: dict[str, Any]) -> None:
    """사건 하나를 추적기에 반영. 예측은 이 사건을 받기 전 상태로만 만듬"""
    stage = event["stage"]
    key = str(event.get("id", ""))
    if stage == "item" and event["event"] == "start":
        tracker.record_item_start(at_sec, key)
    elif stage == "main_encode":
        tracker.record_main_start(at_sec, key)
    elif stage == "item" and event["event"] == "end":
        done = event.get("end") == "done"
        if done:
            tracker.record_main_end(at_sec, key)
        tracker.record_item_end(at_sec, key, done)
    elif stage == "progress" and "pos" in event:
        tracker.record_progress(at_sec, key, float(event["pos"]))



def _batch_end_at(packed: list[tuple[float, dict[str, Any]]]) -> float | None:
    """배치 끝 사건 시각. 로그가 중간에 잘려 끝 사건이 없으면 None

    - 마지막 사건 시각을 실제 끝으로 쓰면 뒤늦게 들어온 교체 재시도 사건이 끝을 늦춤
    - 재생 상한(`cutoff_sec`)과 무관하게 패킷에 적힌 실제 끝을 씀
    """
    end_sec: float | None = None
    for at_sec, event in packed:
        if event["stage"] == "batch" and event["event"] == "end":
            end_sec = at_sec
    return end_sec


def replay_batch(
    batch: dict[str, Any],
    packed: list[tuple[float, dict[str, Any]]],
    baseline_speed_factor: float,
    fps_fallback: float,
    cutoff_sec: float | None = None,
    work_model: str = "new",
    weights: tuple[float, float, float] | None = None,
) -> tuple[list[dict[str, float | None]], float | None, int, float | None]:
    """한 배치를 재생. (시각별 예측/기록, 실제 종료 초, 슬롯 수, 마지막 단독 구간 시작)

    - 실제 종료 초는 배치 끝 사건 시각이며, 로그가 중간에 잘려 끝 사건이 없으면 None
    """
    items = tuple(
        ForecastItem(
            key=str(item["id"]),
            work=_work_for(item, fps_fallback, work_model, weights),
            duration_sec=float(item["source_duration_sec"]),
            precise_tune=bool(item["precise_tune"]),
        )
        for item in batch["plan_in_submission_order"]
    )
    first_batch = next(event for _at, event in packed if event["stage"] == "batch")
    slots = max(1, int(first_batch.get("workers", 1)))
    tracker = EtaTracker(items, slots, baseline_rate_from_speed_factor(baseline_speed_factor))
    rows: list[dict[str, float | None]] = []
    main_ends: list[float] = []
    for at_sec, event in packed:
        if cutoff_sec is not None and at_sec > cutoff_sec:
            break
        if event["stage"] == "remaining":
            forecast = tracker.forecast(at_sec)
            rows.append({"t": at_sec, "predicted": forecast.remaining_sec, "display": event.get("display_sec")})
        elif event["stage"] == "item" and event["event"] == "end" and event.get("end") == "done":
            main_ends.append(at_sec)
        record_event(tracker, at_sec, event)
    end_sec = _batch_end_at(packed)
    ends = sorted(main_ends)
    solo_sec = ends[-2] if len(ends) >= 2 else None
    return rows, end_sec, slots, solo_sec


def _mean_abs(values: list[float]) -> float | None:
    return statistics.fmean(abs(value) for value in values) if values else None




def _num(value: float | None) -> float:
    """기록 값이 없을 수 있는 칸을 계산용 실수로 바꿈. 채점 대상은 항상 값이 있음"""
    return 0.0 if value is None else float(value)


def max_finish_drift(
    finishes: list[tuple[float, float]], window_sec: float = FINISH_DRIFT_WINDOW_SEC
) -> float | None:
    """모든 이동 창에서 예측 완료 시각의 최대-최소 폭 중 가장 큰 값

    - 창은 시각 하나에서 시작해 window_sec 안에 드는 시각들로 이루어짐
    - 이웃한 시각 차이만 보면 창 안에서 천천히 흔들려도 놓치므로 창 전체의 폭을 잼
    - 값이 든 시각이 2개 미만인 창은 잴 수 없어 건너뜀
    """
    ordered = sorted(finishes)
    widest: float | None = None
    for index, (start_at, _finish) in enumerate(ordered):
        window: list[float] = []
        for at, finish in ordered[index:]:
            if at - start_at > window_sec:
                break
            window.append(finish)
        if len(window) < 2:
            continue
        spread = max(window) - min(window)
        widest = spread if widest is None else max(widest, spread)
    return widest


def batch_metrics(
    rows: list[dict[str, float | None]], end_sec: float, solo_sec: float | None
) -> dict[str, float | int | None]:
    """기록된 화면 값과 실제 종료만으로 채점. 예측 입력에는 쓰지 않음"""
    numeric = [row for row in rows if row["display"] is not None]
    errors = [_num(row["predicted"]) - (end_sec - _num(row["t"])) for row in numeric]
    base = [_num(row["display"]) - (end_sec - _num(row["t"])) for row in numeric]
    finishes = [(_num(row["t"]), _num(row["t"]) + _num(row["predicted"])) for row in numeric]
    baseline_finishes = [(_num(row["t"]), _num(row["t"]) + _num(row["display"])) for row in numeric]
    solo_errors = [
        error
        for row, error in zip(numeric, errors, strict=True)
        if solo_sec is not None and _num(row["t"]) >= solo_sec
    ]
    return {
        "ticks": len(rows),
        "numeric_ticks": len(numeric),
        "first_numeric_sec": _num(numeric[0]["t"]) if numeric else None,
        "candidate_mae": _mean_abs(errors),
        "candidate_bias": statistics.fmean(errors) if errors else None,
        "candidate_min": min(errors) if errors else None,
        "candidate_max": max(errors) if errors else None,
        "baseline_mae": _mean_abs(base),
        "baseline_bias": statistics.fmean(base) if base else None,
        "max_finish_drift_60": max_finish_drift(finishes),
        "baseline_max_finish_drift_60": max_finish_drift(baseline_finishes),
        "solo_mae": _mean_abs(solo_errors) if solo_errors else None,
        "solo_ticks": len(solo_errors),
        "solo_start_sec": solo_sec,
    }


def metric_value(metrics: dict[str, float | int | None], key: str) -> float:
    """채점 지표를 출력용 실수로 바꿈. 값이 없으면 0"""
    value = metrics.get(key)
    return 0.0 if value is None else float(value)


def fill_fps_from_batch(
    batches: list[tuple[dict[str, Any], list[tuple[float, dict[str, Any]]]]], source_id: str
) -> list[tuple[str, str, float]]:
    """fps를 아는 배치의 같은 id fps를 fps가 없는 배치 항목에 채움. 채운 (배치, id, fps) 반환

    - 패킷의 id는 배치마다 다시 매긴 순번이라 같은 id가 같은 영상임을 보장하지 않음
    - 자동으로 쓰지 않고, 사용자가 원본 배치를 지정한 `--fps-from-batch` 진단에만 씀
    """
    source = next(
        (batch for batch, _packed in batches if str(batch["batch"]) == str(source_id)), None
    )
    if source is None:
        return []
    known = {
        str(item["id"]): float(item["fps"])
        for item in source["plan_in_submission_order"]
        if item["fps"] is not None
    }
    filled: list[tuple[str, str, float]] = []
    for batch, _packed in batches:
        if str(batch["batch"]) == str(source_id):
            continue
        for item in batch["plan_in_submission_order"]:
            if item["fps"] is not None:
                continue
            value = known.get(str(item["id"]))
            if value is not None:
                item["fps"] = value
                filled.append((str(batch["batch"]), str(item["id"]), value))
    return filled


def print_batch(
    batch_id: object,
    end_sec: float,
    slots: int,
    rows: list[dict[str, float | None]],
    metrics: dict[str, float | int | None],
    verbose: bool,
) -> None:
    """배치 하나의 채점 결과를 출력. verbose면 시각별 값도 출력"""
    print(f"batch {batch_id}: active end {end_sec:.1f}s, slots {slots}")
    print(
        f"  ticks {metrics['ticks']} (numeric {metrics['numeric_ticks']}), "
        f"first numeric {metrics['first_numeric_sec']}"
    )
    print(f"  baseline MAE {metric_value(metrics, 'baseline_mae'):.2f}s bias {metric_value(metrics, 'baseline_bias'):+.2f}s")
    print(
        f"  candidate MAE {metric_value(metrics, 'candidate_mae'):.2f}s bias {metric_value(metrics, 'candidate_bias'):+.2f}s "
        f"min {metric_value(metrics, 'candidate_min'):+.1f}s max {metric_value(metrics, 'candidate_max'):+.1f}s"
    )
    print(f"  max finish drift (any 60s window) {metric_value(metrics, 'max_finish_drift_60'):.1f}s")
    if metrics["solo_mae"] is not None:
        print(
            f"  solo MAE {metric_value(metrics, 'solo_mae'):.2f}s over {metrics['solo_ticks']} ticks "
            f"from {metrics['solo_start_sec']}"
        )
    if verbose:
        print("      t  display  predicted   pred-display   pred-actual")
        for row in rows:
            if row["display"] is None:
                continue
            actual = end_sec - _num(row["t"])
            print(
                f"  {_num(row['t']):7.1f} {_num(row['display']):7.0f} "
                f"{_num(row['predicted']):10.1f} {_num(row['predicted']) - _num(row['display']):+13.1f} "
                f"{_num(row['predicted']) - actual:+13.1f}"
            )


def forecast_items(
    batch: dict[str, Any],
    fps_fallback: float,
    work_model: str,
    weights: tuple[float, float, float] | None = None,
) -> tuple[ForecastItem, ...]:
    """배치 계획을 예측 입력 항목으로 바꿈"""
    return tuple(
        ForecastItem(
            key=str(item["id"]),
            work=_work_for(item, fps_fallback, work_model, weights),
            duration_sec=float(item["source_duration_sec"]),
            precise_tune=bool(item["precise_tune"]),
        )
        for item in batch["plan_in_submission_order"]
    )


def batch_speed_factor(
    packed: list[tuple[float, dict[str, Any]]],
    default: float = BASELINE_SPEED_FACTOR_DEFAULT,
) -> float:
    """배치 시작 사건에 기록된 기준 배속. 사건이나 값이 없으면 default"""
    first_batch = next((event for _at, event in packed if event["stage"] == "batch"), None)
    if first_batch is None or first_batch.get("speed_factor") is None:
        return default
    return float(first_batch["speed_factor"])


def slots_of(packed: list[tuple[float, dict[str, Any]]]) -> int:
    """배치 시작 사건에 기록된 동시 실행 수"""
    first_batch = next(event for _at, event in packed if event["stage"] == "batch")
    return max(1, int(first_batch.get("workers", 1)))



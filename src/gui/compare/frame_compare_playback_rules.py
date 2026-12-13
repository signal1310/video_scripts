"""전후 비교 재생의 순수 규칙: 배속 비례 동기화 판정, 끝 도달, 실시간 축소 왕복

- 재생기 객체를 만들지 않는 값 계산만 두어 단위 테스트로 바로 확인
- 재생 엔진은 `frame_compare_player.py`가 맡고 이 모듈의 규칙을 재사용
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage

from src.core.analysis.frame_compare import reached_video_end
from src.core.resolution_tiers import (
    DEFAULT_SCALE_ALGORITHM,
    RESOLUTION_TIER_BY_KEY,
    calc_scaled_dimensions,
    normalize_scale_algorithm,
)

# - 두 파일 비교는 양쪽 프레임을 같은 시각으로 맞춰야 하므로 원본 프레임 한 장 이내만 짝으로 인정
PAIR_TOLERANCE_FRAMES: int = 1
# - 양쪽 프레임 보관 수. 60fps 기준 약 400ms(5배속에서 약 80ms)로 고배속 지터에도 짝을 놓치지 않음
PAIR_BUFFER_FRAMES: int = 24
# - 보관 한도 안쪽에서 보정하도록 두 프레임 시각 차가 원본 두 장을 넘으면 재생 배속을 미세 조정
SYNC_NUDGE_DRIFT_FRAMES: int = 2
# - 이보다 벌어지면 배속 조정으로는 못 메워 키프레임 시크로 다시 맞춤. 1배속 기준 0.5초라
#   0.5~1.0초짜리 인코딩 부하 순간 튐으로는 시크하지 않음
SYNC_HARD_SEEK_MIN_US: int = 500_000
# - 배속을 곱해 늘리되 이 상한을 넘기지 않음. 5배속에서 잠깐 밀린 것만으로 시크하지 않게 함
SYNC_HARD_SEEK_MAX_US: int = 2_000_000
# - 시크 한 번이 자리 잡는 시간과 디코더 재적재를 함께 기다림. 이전 0.2초는 고배속에서 시크 폭풍이 됨
SYNC_HARD_SEEK_COOLDOWN_SEC: float = 1.0
# - 작은 시각 차는 시크 대신 종 재생기 배속을 +-4% 밀어 서서히 따라잡게 함
SYNC_RATE_NUDGE_RATIO: float = 0.04
# - 고배속에서 종 재생기가 감당하지 못할 때 주 재생기 배속을 요청 배속의 이 비율 아래로는 낮추지 않음
SYNC_MASTER_SLOWDOWN_MIN_RATIO: float = 0.35
# - 이만큼 연속으로 주 재생기가 앞서야 종 재생기가 못 따라오는 것으로 보고 주 배속을 낮춤.
#   한 번의 튐으로 배속 감각이 흔들리지 않게 함
SYNC_MASTER_SLOWDOWN_LAG_TICKS: int = 2
# - 배속 조정 한 번에 낮추는 주 재생기 배속 폭(배). 요청 5배속이면 0.2초마다 0.25씩 줄어듦
SYNC_MASTER_SLOWDOWN_STEP: float = 0.25
# - 고배속에서 주 재생기가 이 시각 이상 크게 앞서면 연속 지연을 기다리지 않고 더 큰 폭으로 감속
SYNC_MASTER_FAST_LAG_US: int = 500_000
SYNC_MASTER_SLOWDOWN_FAST_STEP: float = 0.5
# - 이미 감속한 고배속에서 주 재생기가 이 시각 이상 다시 앞서면 즉시 한 단계 더 감속
SYNC_MASTER_RESLOW_LAG_US: int = 250_000
# - 화면 갱신 상한. 60fps 원본을 1배속으로 볼 때 한 프레임마다 갱신하는 것이 목표이므로 60회/s를 기준으로 둠
MIN_RENDER_INTERVAL_SEC: float = 1.0 / 60.0
# - 화면 갱신 목표 장수. 배속이 올라가도 초당 이 장수까지만 새 짝을 그림
RENDER_STEP_FPS: float = 1.0 / MIN_RENDER_INTERVAL_SEC
# - 짝 한 장 비용에 곱해 갱신 간격을 정하는 여유. 실측(1080p 변환 9.4ms + 그리기 2.8ms, 2160p 변환 31.1ms + 그리기 11.4ms)
#   에서 그리기 몫이 변환의 약 0.3~0.4배라 1.4배가 두 해상도 모두에서 실제 소요를 덮음
RENDER_COST_SAFETY: float = 1.4
# - 기기마다 순간 비용이 흔들려 직전 한 번 대신 지수 평균으로 간격을 정함
RENDER_COST_SMOOTHING: float = 0.3
# - 메타데이터에 fps가 없을 때 원본 한 프레임 길이를 정하는 기준
DEFAULT_SOURCE_FPS: float = 30.0
# - Qt는 빠른 변환, 부드러운 변환 두 가지만 제공해 swscale의 11가지를 그대로 옮길 수 없음
# - 계단 현상이 의도인 fast_bilinear, neighbor만 빠른 변환으로 두고 나머지는 부드러운 변환으로 근사
# - 2160p 기준 왕복 한 장이 부드러운 변환 약 8ms로 30fps 간격(33ms) 안이라 재생에 충분
QT_FAST_ALGORITHMS: frozenset[str] = frozenset({"fast_bilinear", "neighbor"})


def source_frame_us(fps: float) -> int:
    """원본 한 프레임 길이(마이크로초). fps를 모르거나 0 이하면 기본 30fps 기준"""
    rate = fps if fps > 0 else DEFAULT_SOURCE_FPS
    return max(round(1_000_000 / rate), 1)


def pair_tolerance_us(fps: float, frames: int = PAIR_TOLERANCE_FRAMES) -> int:
    """짝으로 인정할 두 프레임의 최대 시각 차(마이크로초)"""
    return source_frame_us(fps) * frames


def closest_frame_index(
    primary_us: int, secondary_us: Sequence[int], tolerance_us: int
) -> int | None:
    """주 프레임 시각과 가장 가까운 종 프레임의 위치, 허용 폭을 넘는 프레임뿐이면 None"""
    best: int | None = None
    best_gap: int | None = None
    for index, value in enumerate(secondary_us):
        gap = abs(value - primary_us)
        if best_gap is None or gap < best_gap:
            best = index
            best_gap = gap
    if best is None or best_gap is None or best_gap > tolerance_us:
        return None
    return best


def select_best_pair(
    primary_us: Sequence[int],
    secondary_us: Sequence[int],
    tolerance_us: int,
    last_primary_us: int | None = None,
) -> tuple[int, int] | None:
    """양쪽 보관분에서 지금 그릴 짝(주 위치, 종 위치), 아직 기다릴 때면 None

    - 주 프레임이 종 프레임보다 먼저 도착하면(`orig#N`이 `enc#N`보다 10ms 앞섬)
      `orig#N - enc#(N-1)`이 허용 폭 안이라 한 장 어긋난 짝을 먼저 그리게 되고,
      진짜 `(orig#N, enc#N)`은 이미 지난 주 시각이라 버려짐
    - 그래서 종 프레임 시각을 앞지른 주 프레임(`p_us > latest_secondary_us`)으로는 그리지 않고
      종 프레임이 이미 지나온 주 프레임(`p_us <= latest_secondary_us`)을 최신부터 고름.
      그러면 `orig#N`이 보관분에 남아 `enc#N`이 도착할 때 시각 차가 가장 작은 짝이 됨
    - `abs(p_us - latest_secondary_us) <= tolerance_us / 2` 같은 근접 조건으로 앞선 주 프레임을
      쓰면 위 1장 어긋난 짝(60fps에서 6.7ms 차)이 그대로 다시 선택되므로 두지 않음
    - 기다리기만 하면 버퍼가 넘쳐 오래된 프레임을 밀어내므로, 보관분이 가득 차 더 기다릴 수
      없을 때만 아직 짝이 없는 가장 오래된 주 프레임을 내보내 장을 잃지 않게 함
    - 되감기(`p_us < last_primary_us`)는 기다릴 이유가 없어 최신 주 프레임으로 바로 그림
    """
    if not primary_us or not secondary_us:
        return None
    newest_index = len(primary_us) - 1
    newest_primary_us = primary_us[newest_index]
    if last_primary_us is not None and newest_primary_us < last_primary_us:
        secondary_index = closest_frame_index(newest_primary_us, secondary_us, tolerance_us)
        return None if secondary_index is None else (newest_index, secondary_index)
    latest_secondary_us = max(secondary_us)
    oldest_leading: tuple[int, int] | None = None
    for primary_index in range(newest_index, -1, -1):
        primary_value = primary_us[primary_index]
        if last_primary_us is not None and primary_value <= last_primary_us:
            continue
        secondary_index = closest_frame_index(primary_value, secondary_us, tolerance_us)
        if secondary_index is None:
            continue
        if primary_value <= latest_secondary_us:
            return primary_index, secondary_index
        # - 종 프레임보다 앞선 주 프레임은 다음 도착에서 밀려날 가장 오래된 한 장일 때만 씀
        if primary_index == 0 and len(primary_us) >= PAIR_BUFFER_FRAMES:
            oldest_leading = (primary_index, secondary_index)
    return oldest_leading


def sync_drift_exceeded(
    frame_gap_us: int, fps: float, max_frames: int = SYNC_NUDGE_DRIFT_FRAMES
) -> bool:
    """주/종 프레임 시각 차가 원본 몇 프레임을 넘었는지

    - 시각 차로 판정해 두 재생기의 위치 보고 지연과 무관하게 같은 지점을 비교함
    """
    return abs(frame_gap_us) > source_frame_us(fps) * max_frames


def hard_seek_threshold_us(requested_rate: float) -> int:
    """이만큼 벌어졌을 때만 키프레임 시크로 다시 맞추는 기준(마이크로초)

    - 1배속은 0.5초라 0.5~1.0초짜리 인코딩 부하 튐으로는 시크하지 않음
    - 배속이 올라가면 같은 실제 시간 동안 원본이 더 많이 흘러 기준도 비례해 늘리되,
      5배속에서 잠깐 밀린 것만으로 시크가 나가지 않게 상한을 둠
    """
    scaled = SYNC_HARD_SEEK_MIN_US * max(requested_rate, 1.0)
    return int(min(max(scaled, SYNC_HARD_SEEK_MIN_US), SYNC_HARD_SEEK_MAX_US))


@dataclass(frozen=True)
class SyncAdjustment:
    """동기화 한 틱의 결정: 두 재생기 목표 배속, 시크 여부, 지연 계수 초기화 여부

    - 배속만 바꾸는 틱은 프레임 보관분을 건드리지 않아 화면이 끊기지 않음
    - `reset_lag_ticks`가 참이면 따라잡기에 성공한 틱이라 지연 계수를 처음으로 되돌림
    """

    primary_rate: float
    secondary_rate: float
    should_seek: bool
    reset_lag_ticks: bool


def _slowed_master_rate(requested_rate: float, consecutive_lag_ticks: int) -> float:
    """고배속에서 종 재생기가 못 따라올 때 한 단계 낮춘 주 재생기 배속

    - 지연 틱이 쌓일수록 단계적으로 더 낮춰, 두 재생기가 실제 디코딩 처리량 근처에서 만나게 함
    - 요청 배속의 일정 비율 아래로는 낮추지 않아 사용자가 고른 배속 감각을 완전히 잃지 않음
    """
    floor = requested_rate * SYNC_MASTER_SLOWDOWN_MIN_RATIO
    steps = max(consecutive_lag_ticks - SYNC_MASTER_SLOWDOWN_LAG_TICKS + 1, 1)
    return max(requested_rate - SYNC_MASTER_SLOWDOWN_STEP * steps, floor)


def plan_sync_adjustment(
    gap_us: int,
    requested_rate: float,
    fps: float,
    consecutive_lag_ticks: int,
    effective_primary_rate: float | None = None,
    previous_gap_us: int | None = None,
) -> SyncAdjustment:
    """주/종 프레임 시각 차로 이번 틱에 할 배속 조정 또는 시크를 정함

    - 1배속 이하에서 차이가 원본 두 장 안쪽이면 둘 다 요청 배속으로 되돌림(과보정 방지)
    - 고배속에서 이미 감속해 수렴한 상태(`effective_primary_rate < requested_rate`)면,
      두 장 안으로 들어왔을 때 요청 배속으로 되튀기지 않고 감속 배속을 두 재생기에 유지해 진동을 막음
    - 고배속에서 주 재생기가 크게 앞서거나 연속 지연이면 두 재생기 배속을 함께 낮춤.
      종 재생기만 요청 배속(예: 5배속)에 두면 Qt 내부 시계가 주 시계보다 몇 초씩 앞서 쌓여,
      주가 느려진 뒤 종이 주를 크게 추월하며 시크가 반복됨
    - 직전 틱보다 시각 차가 이미 한 프레임 이상 줄고 있으면 종 재생기가 따라잡는 중이므로
      현재 배속을 유지해 필요 이상으로 바닥 배속까지 떨어지지 않게 함
    - 작은 시각 차는 현재 기준 배속 주변 +-4% 미세 조정으로 서서히 메움
    """
    current_primary = (
        requested_rate if effective_primary_rate is None else min(effective_primary_rate, requested_rate)
    )
    drift_us = abs(gap_us)
    if not sync_drift_exceeded(gap_us, fps):
        if requested_rate > 1.0 and current_primary < requested_rate:
            return SyncAdjustment(current_primary, current_primary, False, True)
        return SyncAdjustment(requested_rate, requested_rate, False, True)
    high_rate = requested_rate > 1.0
    threshold_us = hard_seek_threshold_us(requested_rate)
    if high_rate and gap_us > 0:
        floor = requested_rate * SYNC_MASTER_SLOWDOWN_MIN_RATIO
        step = (
            SYNC_MASTER_SLOWDOWN_FAST_STEP
            if gap_us >= SYNC_MASTER_FAST_LAG_US
            else SYNC_MASTER_SLOWDOWN_STEP
        )
        slowed_rate = (
            max(current_primary - step, floor)
            if effective_primary_rate is not None
            else _slowed_master_rate(requested_rate, consecutive_lag_ticks)
        )
        if drift_us > threshold_us:
            return SyncAdjustment(slowed_rate, slowed_rate, True, False)
        gap_shrinking = previous_gap_us is not None and gap_us < previous_gap_us - source_frame_us(fps)
        if gap_shrinking:
            return SyncAdjustment(current_primary, current_primary, False, False)
        should_slow = (
            consecutive_lag_ticks >= SYNC_MASTER_SLOWDOWN_LAG_TICKS
            or gap_us >= SYNC_MASTER_FAST_LAG_US
            or (current_primary < requested_rate and gap_us >= SYNC_MASTER_RESLOW_LAG_US)
        )
        if should_slow:
            return SyncAdjustment(slowed_rate, slowed_rate, False, False)
        # - 작은 양수 지연은 기준 배속에서 +-4%만 밀어 두 재생기 내부 시계가 벌어지지 않게 함
        nudge = current_primary * SYNC_RATE_NUDGE_RATIO
        return SyncAdjustment(current_primary, min(current_primary + nudge, requested_rate), False, False)
    if drift_us > threshold_us:
        target_rate = current_primary if high_rate else requested_rate
        return SyncAdjustment(target_rate, target_rate, True, high_rate)
    base_rate = current_primary if high_rate else requested_rate
    nudge = base_rate * SYNC_RATE_NUDGE_RATIO
    if gap_us > 0:
        return SyncAdjustment(base_rate, base_rate + nudge, False, False)
    return SyncAdjustment(base_rate, max(base_rate - nudge, 0.0), False, True)


def restart_from_start(position_ms: int, duration_ms: int, fps: float = 0.0) -> bool:
    """끝까지 재생한 상태라 다시 재생할 때 처음으로 돌아가야 하는지

    - 재생기는 끝에서 한 프레임 안쪽에 머무르므로 그 안쪽도 끝으로 봄
    """
    return reached_video_end(position_ms, duration_ms, fps)


def qt_transformation_mode(algorithm: str) -> Qt.TransformationMode:
    """설정한 축소 보간 방식을 Qt 이미지 변환 모드로 사상

    - Qt는 빠른 변환과 부드러운 변환만 제공해 swscale의 11가지 방식을 그대로 쓸 수 없음
    - 계단 현상이 의도인 fast_bilinear, neighbor만 빠른 변환으로 두고 나머지는 부드러운 변환으로 근사
    """
    value = normalize_scale_algorithm(algorithm)
    if value in QT_FAST_ALGORITHMS:
        return Qt.TransformationMode.FastTransformation
    return Qt.TransformationMode.SmoothTransformation


def roundtrip_compare_frame(
    frame: QImage,
    width: int,
    height: int,
    tier_key: str,
    *,
    algorithm: str = DEFAULT_SCALE_ALGORITHM,
) -> QImage:
    """원본 프레임을 규격 크기로 줄였다가 원본 크기로 되돌린 비교 프레임

    - 정지 화면 추출과 같은 설정 보간 방식을 받아 재생과 일시중지의 화면이 어긋나지 않게 함
    - 규격을 모르거나 크기를 모르면 원본 프레임을 그대로 돌려줌
    """
    tier = RESOLUTION_TIER_BY_KEY.get(tier_key)
    if tier is None or width <= 0 or height <= 0:
        return frame
    mode = qt_transformation_mode(algorithm)
    scaled_width, scaled_height = calc_scaled_dimensions(width, height, tier)
    small = frame.scaled(
        scaled_width,
        scaled_height,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        mode,
    )
    return small.scaled(
        width,
        height,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        mode,
    )

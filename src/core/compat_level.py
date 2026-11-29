"""호환성 기준(자동 / 레벨 6.2 + 품질값 보정)의 레벨 정책과 품질값 보정 계산 모듈

- 자동은 샤나 동치로 NVENC가 해상도와 fps에 맞는 레벨을 고르게 두고(`-level:v auto`), 6.2는 레벨을 명시
- 6.2는 자동 레벨의 비트레이트 상한이 풀려 같은 품질값에서 결과가 커지므로, 영상별 크기 비로 품질값을
  올려 자동 설정의 크기에 맞춤(12.25절 실측 오프셋 +2.0~+8.8)
- 레벨 상한과 무관하게 결과를 보장해야 하는 판정 쪽은 `encoder_specs.resolve_level_cap_kbps`를 씀
"""

import math

from src.core.quality_target import format_cq_value, quality_size_factor, snap_quality

COMPAT_LEVEL_AUTO: str = "auto"
COMPAT_LEVEL_L62: str = "l62"
DEFAULT_COMPAT_LEVEL: str = COMPAT_LEVEL_AUTO
COMPAT_LEVEL_CHOICES: tuple[tuple[str, str], ...] = (
    ("자동 (기본)", COMPAT_LEVEL_AUTO),
    ("레벨 6.2 + 품질값 보정", COMPAT_LEVEL_L62),
)
VALID_COMPAT_LEVELS: tuple[str, ...] = tuple(level for _label, level in COMPAT_LEVEL_CHOICES)

# - FFmpeg 레벨 인자와 값. 6.2는 실측 표본에서 출력 레벨 표기 6.2로 확인됨(12.25절)
LEVEL_ARG_FLAG: str = "-level:v"
LEVEL_AUTO_VALUE: str = "auto"
LEVEL_L62_VALUE: str = "6.2"
# - 명시 레벨 정책을 적용하는 코덱 계열. NVENC HEVC/H.264만 자동 레벨 인자를 쓰고 실측 근거가 있음
EXPLICIT_LEVEL_FAMILIES: frozenset[str] = frozenset({"hevc", "h264"})

# - 12.25절 레벨 표의 같은 크기 오프셋 기울기. 5.78 x log2(6.2 크기 / 자동 크기)
L62_QUALITY_OFFSET_SLOPE: float = 5.78
# - 자동 크기에 맞았다고 보는 허용 오차. 12.25절 탐색 기준 2%
COMPAT_SIZE_MATCH_TOLERANCE: float = 0.02
# - 씨앗 측정 뒤 다시 재는 상한. 12.25절 탐색은 5회 인코딩 안에서 끝났고 씨앗 2회를 뺀 값
COMPAT_REFINE_MAX_STEPS: int = 3


def normalize_compat_level(value: str) -> str:
    """저장 값을 유효한 호환성 기준으로 정규화. 모르는 값은 기본 자동"""
    return value if value in VALID_COMPAT_LEVELS else DEFAULT_COMPAT_LEVEL


def is_l62(compat_level: str) -> bool:
    """레벨 6.2 + 품질값 보정을 고른 상태인지"""
    return compat_level == COMPAT_LEVEL_L62


def level_argument(compat_level: str) -> str:
    """FFmpeg `-level:v` 값. 6.2를 고른 경우에만 명시하고 그 밖은 자동"""
    return LEVEL_L62_VALUE if is_l62(compat_level) else LEVEL_AUTO_VALUE


def estimate_l62_quality_offset(size_l62: float, size_auto: float) -> float | None:
    """레벨 6.2와 자동의 크기 비로 같은 크기에 맞추는 품질값 오프셋 추정

    - `L62_QUALITY_OFFSET_SLOPE x log2(6.2 크기 / 자동 크기)`이며 두 값은 같은 단위면 됨
    - 한쪽 크기가 0 이하이면 비를 알 수 없어 None
    """
    if size_l62 <= 0 or size_auto <= 0:
        return None
    return L62_QUALITY_OFFSET_SLOPE * math.log2(size_l62 / size_auto)


def is_size_matched(size: float, size_auto: float, tolerance: float = COMPAT_SIZE_MATCH_TOLERANCE) -> bool:
    """측정 크기가 자동 크기의 허용 오차 안에 들었는지"""
    if size <= 0 or size_auto <= 0:
        return False
    return abs(size / size_auto - 1.0) <= tolerance


def next_compat_quality(
    *,
    current_quality: float,
    measured_size: float,
    auto_size: float,
    quality_min: float,
    quality_max: float,
    integer_scale: bool,
) -> float | None:
    """측정 크기와 자동 크기의 차이로 다음 보정 품질값을 계산. 더 움직일 필요가 없으면 None

    - 6.2 결과가 자동보다 크면 품질값을 올려 크기를 줄이고, 작으면 내려 크기를 늘림
    - 반올림한 값이 지금 품질값과 같으면 더 좁힐 수 없으므로 None
    """
    offset = estimate_l62_quality_offset(measured_size, auto_size)
    if offset is None:
        return None
    snapped = snap_quality(
        current_quality + offset,
        q_min=quality_min,
        q_max=quality_max,
        integer_scale=integer_scale,
    )
    return snapped if snapped != current_quality else None


def model_size_after_quality(measured_size: float, delta_cq: float, encoder: str | None = None) -> float:
    """측정 크기를 품질값 차이만큼 옮겼을 때의 예상 크기

    - 판정 예상 용량 모델과 같은 용량 계수(`quality_size_factor`)를 써서 고른 품질값의 결과 크기를 가늠
    """
    return measured_size * quality_size_factor(delta_cq, encoder=encoder)


def format_compat_adjustment(baseline_quality: float, tuned_quality: float) -> str:
    """레벨 6.2에서 같은 크기에 맞추려고 품질값을 올린 결과 사유 줄 문구"""
    return (
        "호환성 기준 품질값 보정: "
        f"{format_cq_value(baseline_quality)} -> {format_cq_value(tuned_quality)} (레벨 {LEVEL_L62_VALUE})"
    )

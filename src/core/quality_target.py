"""기준 품질값, 품질값 차이에 따른 비트레이트와 용량 계수, 인코더 척도 매핑 모듈

- 순수 함수와 상수만 포함하며 판정 엔진, 용량 추정, 표시 문구가 같은 정의를 공유
- 품질값은 기본 인코더(hevc_nvenc -cq) 척도이며 값이 낮을수록 고화질
"""

import math

from src.core.encoder_specs import (
    AVAILABLE_ENCODER_NAMES,
    get_encode_codec_family,
    get_encoder_spec,
    keeps_ten_bit_output,
)

BASELINE_CQ_DEFAULT: float = 22.0
BASELINE_CQ_MIN: float = 16.0
BASELINE_CQ_MAX: float = 36.0
# - base_target_kbps는 척도 22.0에서의 720p 30fps H.264 적정 비트레이트로 고정하고, 기준 품질값이 바뀌면 B_base(Q)로 환산
REFERENCE_CQ: float = 22.0
# - 화질 기준값과 예상 출력 비트레이트를 서로 환산하는 기준 영상(1280x720, 30fps, H.264)
# - 비트레이트 모델의 기본 기준과 같아 해상도, FPS, 코덱 계수가 모두 1이므로, 예상 출력은 기준 비트레이트에
#   화질 기준값 환산과 인코더 크기 보정 계수만 반영한 값
REFERENCE_OUTPUT_TARGET_KBPS: int = 1500
# - 저화질 보호 품질값 오프셋. 3단계 실측에서 정한 값으로 고정
PROTECT_CQ_OFFSET: float = 4.0
# - 아래 판정 경계는 실측값이 아닌 정책값이며, 설정값이 없을 때 쓰는 기본값
# - 동급 이상 코덱 인코딩은 세대 손실이 있으므로 출력 BR 비율 1.35(최소 약 26% 절약)부터 과화질로 봄
SAME_OR_BETTER_CODEC_OVER_MARGIN: float = 0.15
# - 8-bit 출력 프리셋으로 인코딩할 때 컬러 밴딩 위험을 덜기 위한 보수적 여유치(미실측)
TEN_BIT_SDR_OVER_MARGIN: float = 0.10
# - 품질값 1 변화당 비트레이트 배수의 지수(2^(-delta/K)). 미등록 인코더의 기본값
QUALITY_BITRATE_K: float = 6.0
# - 인코더별 지수. 4a-1 실측 중앙값(12.16절)을 반올림한 확정값
# - libsvtav1은 프리셋 4(medium) 실측 중앙값(12.25절 200 재검산)
ENCODER_QUALITY_BITRATE_K: dict[str, float] = {
    "hevc_nvenc": 5.8,
    "libx265": 5.7,
    "h264_nvenc": 6.2,
    "libx264": 6.9,
    "libsvtav1": 9.145,
}
# - 같은 VMAF 매핑 뒤에도 남는 인코더 출력 크기 편차(실제/예측 중앙값, docs/plans/done/direct-encoding/MEASUREMENTS.md 12.38절 재측정)
# - hevc_nvenc은 레벨 상한이 없는 모델에 1회 적합한 값이라 제품 모델과 비례하지 않으므로 제품 모델 자체에서 다시 탐색한 값(12.39절)
#   quality 22에서 실제/예상 편차 중앙값이 0.261 -> 0.205(튠 11편), 0.138 -> 0.109(홀드아웃 6편)
ENCODER_SIZE_FACTORS: dict[str, float] = {
    "hevc_nvenc": 3.25,
    "h264_nvenc": 2.41,
    "libx265": 2.56,
    "libx264": 2.32,
    "libsvtav1": 4.305,
}
# - 8비트 SDR 원본을 10비트 색으로 저장할 때 같은 VMAF-NEG 품질에서 남는 출력 크기 비(10비트 / 8비트)
# - docs/plans/done/direct-encoding/MEASUREMENTS.md 12.35절 BD-Rate 중앙값(hevc_nvenc -5.45~-5.5%, libx265 -9.8%, libsvtav1 -4.7%)을 1 - 절약률로 옮긴 값
# - 1.0은 변화 없음. 등록되지 않은 인코더와 H.264처럼 10비트 출력이 적용되지 않는 경우에 씀
TEN_BIT_OUTPUT_SIZE_FACTORS: dict[str, float] = {
    "hevc_nvenc": 0.945,
    "libx265": 0.902,
    "libsvtav1": 0.953,
}
# - 기준 인코더(hevc_nvenc) 품질값을 같은 VMAF의 인코더 척도로 옮기는 선형 매핑(기울기, 절편)
# - libsvtav1은 프리셋 4의 q22/q26 실측이 CRF 11/20이 되는 값(12.25절 200 재검산)
ENCODER_QUALITY_MAPPINGS: dict[str, tuple[float, float]] = {
    "libx265": (0.43, 8.8),
    "libx264": (0.45, 9.45),
    "h264_nvenc": (0.93, 2.95),
    "libsvtav1": (2.380, -41.675),
}
ENCODER_QUALITY_RANGES: dict[str, tuple[float, float]] = {
    "hevc_nvenc": (0.0, 51.0),
    "libx265": (0.0, 51.0),
    "libx264": (0.0, 51.0),
    "h264_nvenc": (0.0, 51.0),
    "libsvtav1": (0.0, 63.0),
}
DEFAULT_ENCODER_QUALITY_RANGE: tuple[float, float] = (0.0, 51.0)
# - 5단계 연속 보호 품질값의 상한 차이. 초기값
PROTECT_CQ_DELTA_MAX: float = 6.0
# - 저화질 보호와 품질값 자동 조정이 올린 값의 절대 상한
# - 이 위는 평균 VMAF 77.7, 최악 영상 59.6으로 보호 단계에 부족(docs/plans/done/direct-encoding/MEASUREMENTS.md 12.44절)
PROTECT_CQ_ABSOLUTE_MAX: float = 40.0
# - 화질 분석 왕복 측정과 품질값 정밀 결정이 공유하는 목표 화질 기준(12.17절 승인)
ROUNDTRIP_VMAF_THRESHOLD: float = 98.0
ROUNDTRIP_SSIM_THRESHOLD: float = 0.996
# - 최대 비트레이트는 보정 목표 비트레이트의 이 배수까지 허용(복잡한 장면의 일시적 상승분)
MAXRATE_HEADROOM_MULTIPLIER: float = 1.5
# - 최대 비트레이트는 이 단위로 올림해 FFmpeg 인자에 쓰는 kbps 정수로 맞춤
MAXRATE_ROUND_KBPS: int = 100
# - 정수 척도 인코더의 반올림 보정값. round()의 짝수 반올림(0.5 경계) 대신 올림 방향으로 통일
_INTEGER_SCALE_HALF: float = 0.5
# - 예상 출력 비트레이트를 화면에 보여 주는 단위(kbps). 같은 값을 여러 곳에서 같은 숫자로 보이게 하는 단일 규칙
BITRATE_DISPLAY_KBPS: int = 10
# - 정수 눈금 격자값이 범위 경계와 같은지 비교할 때 쓰는 배수(부동소수 오차 허용)
_GRID_TOLERANCE_FACTOR: float = 1e-9
# - 소수 척도 품질값 표기 자릿수(소수 첫째 자리)
QUALITY_DECIMAL_PLACES: int = 1
# - 품질값 표기가 소수 둘째 자리를 쓰는 눈금 간격. 0.25 눈금 중 0.5 눈금에 없는 값만 둘째 자리까지 씀
QUALITY_FINE_STEP: float = 0.25
# - 눈금 위 값인지 비교할 때 쓰는 부동소수 오차 허용 배수
_GRID_EPSILON: float = 1e-9
# - 영상 한 개 품질값 정밀 결정에 쓸 기본 실행 시간 예산(초). 넘긴 탐색은 그때까지의 결과로 멈춤
TUNE_TIME_BUDGET_SEC: float = 120.0
# - 이번 배치에서 끝난 정밀 결정이 하나도 없을 때 쓸 영상 한 개 예상 소요(초)
DEFAULT_TUNE_ESTIMATE_SEC: float = 45.0
# - 설정에서 고를 수 있는 정밀 결정 시간 예산 하한과 상한(초)
TUNE_TIME_BUDGET_MIN_SEC: float = 10.0
TUNE_TIME_BUDGET_MAX_SEC: float = 600.0


def quality_bitrate_k(encoder: str | None = None) -> float:
    """인코더별 비트레이트 지수 K 반환. 미등록 이름과 None은 기존 기본값"""
    if encoder is None:
        return QUALITY_BITRATE_K
    return ENCODER_QUALITY_BITRATE_K.get(encoder, QUALITY_BITRATE_K)


def encoder_quality_scale(encoder: str | None = None) -> float:
    """기준 척도 품질값 1 변화가 인코더 척도에서 갖는 기울기 반환. 매핑이 없으면 1.0"""
    mapping = ENCODER_QUALITY_MAPPINGS.get(encoder or "")
    if mapping is None:
        return 1.0
    return mapping[0]


def effective_quality_bitrate_k(encoder: str | None = None) -> float:
    """기준 척도 품질값 차이에 바로 쓸 수 있는 유효 비트레이트 지수 K / scale 반환

    - 기준 척도에서 delta만큼 움직이면 인코더 척도에서는 delta * scale만큼 움직이므로 지수는 delta * scale / K
    - K를 scale로 나눠 두면 호출자가 기준 척도 delta를 그대로 넣을 수 있음
    """
    return quality_bitrate_k(encoder) / encoder_quality_scale(encoder)


def encoder_size_factor(encoder: str | None = None) -> float:
    """매핑 적용 뒤 인코더 출력 크기 보정 계수 반환. 미등록 이름과 None은 1.0"""
    if encoder is None:
        return 1.0
    return ENCODER_SIZE_FACTORS.get(encoder, 1.0)


def ten_bit_output_applies(
    encoder_family: str, is_10bit: bool, is_hdr: bool, ten_bit_output: bool
) -> bool:
    """8비트 SDR 원본을 10비트로 저장하는 설정이 이 영상과 계열에 적용되는지

    - 설정이 켜져 있고, 원본이 아직 10비트가 아니고 HDR도 아니며, 10비트 출력을 유지하는 계열(HEVC, AV1)일 때만 참
    - 계열 판단은 `keeps_ten_bit_output`을 그대로 써서 인코딩 계획과 같은 규칙을 공유
    """
    return ten_bit_output and not is_10bit and not is_hdr and keeps_ten_bit_output(
        encoder_family, True, is_hdr
    )


def ten_bit_output_size_factor(encoder: str, applies: bool) -> float:
    """10비트 출력이 적용되는 영상의 예상 크기에 곱하는 계수. 적용되지 않으면 1.0

    - 측정하지 않은 인코더는 변화 없다고 보고 1.0
    """
    if not applies:
        return 1.0
    return TEN_BIT_OUTPUT_SIZE_FACTORS.get(encoder, 1.0)


def ten_bit_output_size_factor_for(
    encoder: str | None,
    is_10bit: bool,
    is_hdr: bool,
    ten_bit_output: bool,
) -> float:
    """인코더 이름과 원본 특성으로 바로 구한 10비트 출력 크기 계수. None과 미등록 이름은 1.0"""
    if encoder is None:
        return 1.0
    applies = ten_bit_output_applies(
        get_encode_codec_family(encoder), is_10bit, is_hdr, ten_bit_output
    )
    return ten_bit_output_size_factor(encoder, applies)


def round_display_kbps(kbps: float) -> int:
    """예상 출력 비트레이트를 표시 단위(BITRATE_DISPLAY_KBPS)의 가장 가까운 배수로 반올림

    - 반올림 방향을 위로 고정해 1005처럼 정확히 중간인 값도 위 배수로 붙임
    - 해설 문구와 인코더별 목록도 같은 규칙을 써서 같은 값이 카드 안에서 다르게 보이지 않게 함
    """
    return math.floor(kbps / BITRATE_DISPLAY_KBPS + 0.5) * BITRATE_DISPLAY_KBPS


def clamp_baseline_cq(value: float) -> float:
    """설정 파일에서 읽은 화질 기준값을 유효 범위로 제한하며, NaN, 무한대는 기본값으로 대체

    - 극단값이나 NaN이 남으면 지수 계산에서 비트레이트가 비정상적으로 커지거나 0으로 떨어지므로 로드 시점에 막음
    """
    if not math.isfinite(value):
        return BASELINE_CQ_DEFAULT
    return min(max(value, BASELINE_CQ_MIN), BASELINE_CQ_MAX)


def calc_base_bitrate_kbps(
    base_target_kbps: float, baseline_cq: float, *, encoder: str | None = None
) -> float:
    """기준 품질값에서의 기준 비트레이트 B_base(Q) = B_ref * 2^((22.0 - Q) / (K / scale)) 산출

    - 품질값이 낮아질수록(고화질) 기준 비트레이트가 올라감
    - baseline_cq는 기준 인코더 척도 값이므로 인코더 척도 기울기 scale로 환산한 유효 지수를 씀
    - encoder를 주면 그 인코더의 실측 K와 scale을 쓰고, None과 기준 인코더는 scale 1.0
    """
    return base_target_kbps * 2.0 ** (
        (REFERENCE_CQ - baseline_cq) / effective_quality_bitrate_k(encoder)
    )


def reference_kbps_in_codec_unit(base_kbps: float, codec_weight: float) -> float:
    """코덱 중립 단위(가중치 1.0)의 기준 비트레이트를 주어진 코덱 가중치 단위로 환산

    - 저장 값은 코덱 중립 단위 그대로이고 표시 단위만 바꿀 때 씀
    """
    return base_kbps * codec_weight


def base_kbps_from_codec_unit(shown_kbps: float, codec_weight: float) -> float:
    """코덱 가중치 단위로 보이는 비트레이트를 코덱 중립 단위(가중치 1.0)로 되돌림

    - 가중치가 0 이하이거나 유한하지 않으면 되돌릴 수 없으므로 입력을 그대로 돌려줌
    """
    if not math.isfinite(codec_weight) or codec_weight <= 0:
        return shown_kbps
    return shown_kbps / codec_weight


def reference_video_optimal_kbps(
    base_target_kbps: float,
    baseline_cq: float,
    codec_weight: float,
    *,
    encoder: str | None = None,
) -> float:
    """기준 영상이 화질 기준값에서 필요로 하는 비트레이트를 코덱 가중치 단위로 산출

    - 화질 기준값 환산 B_base(Q)에 코덱 가중치를 곱해 그 코덱 단위의 기준 영상 최적 비트레이트를 구함
    - 설정창의 목표 비트레이트 행(품질 척도 환산)이 쓰는 값이며 예상 출력 비트레이트와는 다름
    """
    return reference_kbps_in_codec_unit(
        calc_base_bitrate_kbps(base_target_kbps, baseline_cq, encoder=encoder),
        codec_weight,
    )


def quality_size_factor(delta_cq: float, *, encoder: str | None = None) -> float:
    """출력 품질값과 기준 품질값의 차이(delta)에 따른 영상 스트림 용량 계수 2^(-delta/(K / scale)) 산출

    - delta > 0(저화질 방향)이면 1보다 작아지고, delta = 0이면 1
    - delta는 기준 인코더 척도 값이므로 인코더 척도 기울기 scale로 환산한 유효 지수를 씀
    - encoder를 주면 그 인코더의 실측 K와 scale을 쓰고, None과 기준 인코더는 scale 1.0
    """
    return 2.0 ** (-delta_cq / effective_quality_bitrate_k(encoder))


def protect_cq_value(baseline_cq: float) -> float:
    """기준 품질값에서 저화질 보호 품질값(기준 + 보호 오프셋) 산출

    - 보호 오프셋을 더한 고정값은 기본 보호 품질값(DEFAULT_PROTECT_CQ) 유도에만 씀
    - 연속 규칙의 상한은 `protect_cq_upper_bound`(기준 + 자동 조절 한도, 절대 상한 40)이므로 표시에 이 값을 쓰지 않음
    """
    return baseline_cq + PROTECT_CQ_OFFSET


def corrected_target_kbps(
    target_optimal_kbps: float, encoder: str | None = None
) -> float:
    """모델 목표 비트레이트를 인코더 출력 크기 보정 계수로 고친 보정 목표 비트레이트 반환

    - 같은 VMAF 매핑 뒤에도 남는 인코더별 실제/예측 편차를 목표 쪽에 반영해 실제 출력과 비교 가능하게 함
    """
    return target_optimal_kbps * encoder_size_factor(encoder)


def expected_output_kbps_for_quality(
    baseline_cq: float,
    encoder: str | None = None,
    base_target_kbps: float = REFERENCE_OUTPUT_TARGET_KBPS,
) -> float:
    """화질 기준값과 인코더에서 720p 30fps 기준 영상의 예상 출력 비트레이트(kbps) 산출

    - 기준 비트레이트를 화질 기준값의 B_base(Q)로 환산하고 인코더 크기 보정 계수를 곱함
    - 기준 영상은 비트레이트 모델의 기본 기준(1280x720, 30fps, H.264)이라 해상도와 FPS, 코덱 계수가 모두 1
    - base_target_kbps는 설정의 목표 비트레이트이며, 기본값은 모델의 기준 상수와 같음
    - 설정창이 화질 기준값과 예상 출력 비트레이트를 양방향으로 보여 줄 때 쓸 단일 정의
    """
    base_kbps = calc_base_bitrate_kbps(base_target_kbps, baseline_cq, encoder=encoder)
    return corrected_target_kbps(base_kbps, encoder)


def quality_for_expected_output_kbps(
    kbps: float,
    encoder: str | None = None,
    base_target_kbps: float = REFERENCE_OUTPUT_TARGET_KBPS,
) -> float:
    """720p 30fps 기준 영상의 예상 출력 비트레이트(kbps)를 화질 기준값으로 되돌린 값 산출

    - `expected_output_kbps_for_quality`의 역변환이며 Q = 22.0 - (K / scale) * log2(kbps / (B_ref * E))
    - base_target_kbps는 설정의 목표 비트레이트이며, 기본값은 모델의 기준 상수와 같음
    - 입력이 0 이하이거나 값이 아니면 화질 기준값을 정할 수 없으므로 기본값을 돌려줌
    """
    if not math.isfinite(kbps) or kbps <= 0:
        return BASELINE_CQ_DEFAULT
    ratio = kbps / (base_target_kbps * encoder_size_factor(encoder))
    return REFERENCE_CQ - effective_quality_bitrate_k(encoder) * math.log2(ratio)


def general_maxrate_kbps(
    corrected_kbps: float, tier_max_kbps: int | None = None
) -> int:
    """보정 목표 비트레이트에 여유 배수를 곱해 100k 단위로 올림한 최대 비트레이트(kbps) 반환

    - 규격 상한이 있으면 그 값을 넘지 않게 함
    - 목표가 0 이하이면 최대 비트레이트를 걸 수 없으므로 0을 돌려주고 호출자가 상한 없음으로 처리
    """
    if not math.isfinite(corrected_kbps) or corrected_kbps <= 0:
        return 0
    headroom = corrected_kbps * MAXRATE_HEADROOM_MULTIPLIER
    rounded = math.ceil(headroom / MAXRATE_ROUND_KBPS) * MAXRATE_ROUND_KBPS
    if tier_max_kbps is not None and tier_max_kbps > 0:
        return min(tier_max_kbps, rounded)
    return int(rounded)


def protect_cq_upper_bound(
    baseline_cq: float, delta_max: float = PROTECT_CQ_DELTA_MAX
) -> float:
    """기준 품질값에서 자동 조정으로 올릴 수 있는 상한 산출

    - 기준 + delta_max와 절대 상한 중 작은 값을 쓰되, 기준이 이미 절대 상한 이상이면 기준을 그대로 둠
      (설정 범위가 허용하지 않는 값이더라도 이미 정한 기준보다 낮추지 않음)
    - 상한이 필요한 곳은 이 함수 하나만 씀
    """
    return min(baseline_cq + delta_max, max(baseline_cq, PROTECT_CQ_ABSOLUTE_MAX))


def protect_cq_continuous(
    baseline_cq: float, target_ratio: float, encoder: str | None = None
) -> float:
    """비트레이트 비율(r)에 따라 기준 품질값에서 올린 저화질 보호 품질값 산출

    - r = 현재 비트레이트 / 보정 목표 비트레이트이며, 목표에 가까울수록 오프셋이 작아짐
    - delta = 유효 지수 K * log2(1 / r)를 0부터 자동 조정 상한까지 제한
    - r이 0 이하이거나 값이 아니면 목표를 알 수 없으므로 기준 품질값 그대로 둠
    """
    if not math.isfinite(target_ratio) or target_ratio <= 0:
        return baseline_cq
    delta = effective_quality_bitrate_k(encoder) * math.log2(1.0 / target_ratio)
    return min(
        baseline_cq + max(delta, 0.0),
        protect_cq_upper_bound(baseline_cq),
    )


def to_encoder_quality(
    quality: float,
    *,
    encoder: str | None = None,
    integer_scale: bool = False,
    quality_min: float | None = None,
    quality_max: float | None = None,
) -> float:
    """기준 척도 품질값을 같은 VMAF의 인코더 척도로 변환

    - encoder가 None이거나 hevc_nvenc이면 기준 척도 그대로(기존 호출 하위 호환)
    - 그 밖의 인코더는 같은 VMAF 선형 매핑을 적용하고 인코더 척도 범위로 클램핑
    - 정수 척도 인코더는 매핑과 클램핑을 마친 뒤 마지막 단계에서만 반올림
    """
    mapping = ENCODER_QUALITY_MAPPINGS.get(encoder or "")
    if mapping is None:
        return float(int(quality + _INTEGER_SCALE_HALF)) if integer_scale else quality
    scale, offset = mapping
    range_min, range_max = ENCODER_QUALITY_RANGES.get(encoder or "", DEFAULT_ENCODER_QUALITY_RANGE)
    low = range_min if quality_min is None else quality_min
    high = range_max if quality_max is None else quality_max
    mapped = min(max(offset + scale * quality, low), high)
    return float(int(mapped + _INTEGER_SCALE_HALF)) if integer_scale else mapped


# - 인코더 품질 옵션 이름(하이픈, 스트림 지정자 제외)을 사용자 표기로 옮기는 표
_NATIVE_QUALITY_KIND_BY_OPTION: dict[str, str] = {"cq": "CQ", "crf": "CRF"}
# - 위 표에 없는 품질 옵션을 쓰는 인코더의 일반 표기
DEFAULT_NATIVE_QUALITY_KIND: str = "품질값"


def encoder_quality_kind(encoder: str | None = None) -> str:
    """인코더가 받는 품질 옵션의 사용자 표기(CQ, CRF) 반환. 미등록 인코더는 일반 표기"""
    spec = get_encoder_spec(encoder or "")
    option = spec.quality_option if spec is not None else None
    if not option:
        return DEFAULT_NATIVE_QUALITY_KIND
    return _NATIVE_QUALITY_KIND_BY_OPTION.get(
        option.lstrip("-").split(":")[0].lower(), DEFAULT_NATIVE_QUALITY_KIND
    )


def native_encoder_quality(quality: float, encoder: str | None = None) -> float:
    """기준 척도 품질값을 목표 인코더가 실제로 받는 품질값으로 변환

    - 인코더 정의의 정수 눈금 여부를 반영해 정수 인코더는 반올림한 값을 돌려줌
    - 인코더 정의가 없으면 기준 척도 그대로
    """
    spec = get_encoder_spec(encoder or "")
    if spec is None:
        return quality
    return to_encoder_quality(quality, encoder=encoder, integer_scale=spec.integer_scale)


def expected_output_kbps_per_encoder(
    baseline_cq: float,
    base_target_kbps: float = REFERENCE_OUTPUT_TARGET_KBPS,
) -> list[tuple[str, int]]:
    """같은 화질 기준값에서 인코더별로 예상되는 출력 비트레이트(kbps 정수) 목록

    - 목록은 설정 선택지와 같은 지원 인코더 정의(AVAILABLE_ENCODER_NAMES) 순서를 지켜 화면 순서를 고정
    - 크기 보정 계수를 측정하지 않은 인코더는 모델 기본값(1.0)으로 계산해 선택했을 때도 강조가 사라지지 않게 함
    """
    return [
        (name, round_display_kbps(expected_output_kbps_for_quality(baseline_cq, name, base_target_kbps)))
        for name in AVAILABLE_ENCODER_NAMES
    ]


def format_cq_value(quality: float) -> str:
    """품질값 표기. 0.25 눈금 중 0.5 눈금에 없는 값만 소수 둘째 자리로 씀(예: 22.0, 22.5, 22.25)"""
    fine_ticks = quality / QUALITY_FINE_STEP
    if abs(fine_ticks - round(fine_ticks)) <= _GRID_EPSILON and round(fine_ticks) % 2:
        return f"{quality:.{QUALITY_DECIMAL_PLACES + 1}f}"
    return f"{quality:.{QUALITY_DECIMAL_PLACES}f}"


def snap_quality(
    quality: float,
    *,
    q_min: float,
    q_max: float,
    integer_scale: bool,
    encoder: str | None = None,
) -> float:
    """품질값을 [q_min, q_max] 범위와 인코더 눈금(정수 또는 소수 첫째 자리)에 맞춤

    - `encode.quality_tuning.snap_quality`와 같은 규칙이며, core 영역 사이 임포트를 피하려고 여기 둠
    - 정수 척도는 `to_encoder_quality`와 같은 매핑을 거친 뒤 인코더 척도 1눈금을 기준 척도로 되돌린 격자에 맞춤
      (마지막 매핑 반올림에서 값이 변하지 않도록 하려면 기준 척도 격자를 `1 / scale` 간격으로 잡아야 함)
    """
    clamped = min(max(quality, q_min), q_max)
    if not integer_scale:
        return round(clamped, QUALITY_DECIMAL_PLACES)
    mapping = ENCODER_QUALITY_MAPPINGS.get(encoder or "")
    if mapping is None:
        return min(max(float(int(clamped + _INTEGER_SCALE_HALF)), q_min), q_max)
    scale, offset = mapping
    range_min, range_max = ENCODER_QUALITY_RANGES.get(encoder or "", DEFAULT_ENCODER_QUALITY_RANGE)
    # - 기준 척도 값은 인코더 척도 정수점을 1/scale 간격으로 되돌린 격자에만 놓임. 그래야 `to_encoder_quality`의
    #   마지막 반올림에서 값이 바뀌지 않고, libsvtav1처럼 기울기가 1이 아닌 인코더도 모든 CRF를 닿게 함
    low_tick = max(math.ceil(offset + scale * q_min - _GRID_TOLERANCE_FACTOR), math.ceil(range_min))
    high_tick = min(math.floor(offset + scale * q_max + _GRID_TOLERANCE_FACTOR), math.floor(range_max))
    if low_tick > high_tick:
        return q_min
    target = min(max(offset + scale * clamped, range_min), range_max)
    tick = min(max(math.floor(target + _INTEGER_SCALE_HALF), low_tick), high_tick)
    return (tick - offset) / scale

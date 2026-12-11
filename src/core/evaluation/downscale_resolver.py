"""영상별 출력 해상도 후보를 판정해 축소 추정 또는 축소하지 않은 이유를 만드는 모듈"""

from dataclasses import dataclass, replace

from src.core.config import ClassifierConfig
from src.core.encoder_specs import get_encode_codec_family, resolve_level_cap_kbps
from src.core.evaluation.classification_policy import DownscaleEstimate, should_use_low_quality_preset
from src.core.evaluation.quality_metrics import (
    calc_optimal_pair,
    estimate_encode_duration_sec,
    resolve_quality_zone,
)
from src.core.evaluation.size_estimator import combine_video_caps_kbps, estimate_after_size_mb
from src.core.models import DownscaleSkipReason, VideoProps
from src.core.quality_target import corrected_target_kbps, general_maxrate_kbps
from src.core.resolution_tiers import (
    BITRATE_FIT_KEY,
    ENCODE_DESIGNATION_KEY,
    ENCODE_EXCLUDE_KEY,
    KEEP_RESOLUTION_KEY,
    RESOLUTION_TIER_BY_KEY,
    RESOLUTION_TIERS,
    ResolutionTier,
    calc_scaled_dimensions,
    continuous_dimensions,
    exceeds_resolution_limit,
    find_source_tier,
    is_meaningful_downscale,
    is_near_same_size,
    max_resolution_dimensions,
    orientation_of,
)
from src.core.smart_action import DownscaleReason


def _calc_source_ratio_at_tier(
    vid: VideoProps, config: ClassifierConfig, tier: ResolutionTier
) -> float:
    """규격 출력 크기에서 원본 FPS, 원본 코덱 기준 비트레이트 비율(r_tier) 산출"""
    out_w, out_h = calc_scaled_dimensions(vid.width, vid.height, tier)
    source_opt_kbps, _ = calc_optimal_pair(replace(vid, width=out_w, height=out_h), config)
    return vid.vid_kbps / source_opt_kbps


def _select_bitrate_fit_tier(
    vid: VideoProps,
    config: ClassifierConfig,
    original_ratio: float,
    *,
    ignore_setting: bool = False,
) -> ResolutionTier | None:
    """비트레이트 맞춤 설정이 켜진 저화질 원본에 대해 원본보다 낮은 규격을 높은 순으로 탐색해 첫 적정 규격 반환

    - 원본이 저화질이 아니거나 설정이 꺼져 있으면 None
    - ignore_setting이 참이면 설정 스위치만 무시하고 같은 식으로 판정(영상별 직접 지정 경로)
    - 원본이 4K 초과면 4K부터 탐색하며, 360p까지 미달이면 None
    """
    if not ignore_setting and not config.encode.auto_downscale_by_bitrate:
        return None
    if original_ratio >= config.thresholds.low_bitrate_ratio:
        return None
    source_tier = find_source_tier(vid.width, vid.height)
    upper_count = (
        len(RESOLUTION_TIERS) if source_tier is None else RESOLUTION_TIERS.index(source_tier)
    )
    for tier in reversed(RESOLUTION_TIERS[:upper_count]):
        if _calc_source_ratio_at_tier(vid, config, tier) >= config.thresholds.low_bitrate_ratio:
            return tier
    return None


def _exceeds_tier_box(vid: VideoProps, tier: ResolutionTier) -> bool:
    """원본이 규격 박스를 넘는지 판정. 미세 축소 가드에 걸릴 후보의 사유 판단에 씀"""
    box_w, box_h = tier.box(orientation_of(vid.width, vid.height))
    return vid.width > box_w or vid.height > box_h


def _frame_analysis_tier(
    vid: VideoProps,
    config: ClassifierConfig,
    frame_target_tier: str | None,
) -> ResolutionTier | None:
    """화질 분석 축소 후보 규격. 자동 적용이 꺼져 있거나 의미 있는 축소가 아니면 None"""
    if not config.encode.auto_apply_frame_target or not frame_target_tier:
        return None
    tier = RESOLUTION_TIER_BY_KEY.get(frame_target_tier)
    if tier is None:
        return None
    if not is_meaningful_downscale(vid.width, vid.height, tier):
        return None
    return tier


_CANDIDATE_PRIORITY: dict[DownscaleReason, int] = {
    DownscaleReason.MAX_RESOLUTION: 0,
    DownscaleReason.FRAME_ANALYSIS: 1,
    DownscaleReason.BITRATE_FIT: 2,
}


@dataclass(frozen=True, slots=True)
class OutputCandidate:
    """축소 후보 하나: 판정에 쓰는 규격, 사유, 실제 출력 크기와 연속 배율 여부

    - 규격 박스로 만든 크기가 아니면(연속 배율) `continuous`가 참이며, 규격은 비트레이트 맞춤이 고른 규격
    """

    tier: ResolutionTier
    reason: DownscaleReason
    output_size: tuple[int, int]
    continuous: bool = False

    @property
    def pixels(self) -> int:
        """출력 화소 수"""
        return self.output_size[0] * self.output_size[1]


def _bitrate_fit_candidates(
    vid: VideoProps,
    config: ClassifierConfig,
    fit_tier: ResolutionTier,
    original_ratio: float,
) -> list[OutputCandidate]:
    """비트레이트 맞춤 고정 규격 후보와, 미세 축소 가드를 통과한 연속 배율 후보

    - 연속 배율은 저비트레이트 원본(`r_src < r_low`)의 비트레이트 맞춤 경로에서만 더 작은 크기 후보로 넣음
    - 비율과 출력 크기는 활성 화면 크기에서 계산한 값이며, 가드(95%)를 통과한 크기만 후보로 씀
    """
    candidates: list[OutputCandidate] = []
    if is_meaningful_downscale(vid.width, vid.height, fit_tier):
        size = calc_scaled_dimensions(vid.width, vid.height, fit_tier)
        candidates.append(OutputCandidate(fit_tier, DownscaleReason.BITRATE_FIT, size))
    continuous = continuous_dimensions(
        vid.width,
        vid.height,
        original_ratio,
        config.thresholds.low_bitrate_ratio,
        config.bitrate_model.area_scaling_exponent,
    )
    if continuous is not None and not is_near_same_size(vid.width, vid.height, *continuous):
        candidates.append(
            OutputCandidate(fit_tier, DownscaleReason.BITRATE_FIT, continuous, continuous=True)
        )
    return candidates


def _manual_bitrate_fit_candidate(
    vid: VideoProps, config: ClassifierConfig, original_ratio: float
) -> OutputCandidate | None:
    """직접 지정한 비트레이트 맞춤의 출력 후보

    - 설정 스위치와 무관하게 비트레이트 맞춤 경로가 고르는 규격과 연속 배율 후보 중 화소 수가 가장 작은 것을 씀
    - 후보가 없으면 None이며 호출부가 자동 판정으로 넘어감
    - 직접 지정이므로 사유를 MANUAL로 바꿔 절약 선별과 이미 인코딩 보호를 지나게 함
    """
    fit_tier = _select_bitrate_fit_tier(vid, config, original_ratio, ignore_setting=True)
    if fit_tier is None:
        return None
    candidates = _bitrate_fit_candidates(vid, config, fit_tier, original_ratio)
    if not candidates:
        return None
    return replace(min(candidates, key=lambda item: item.pixels), reason=DownscaleReason.MANUAL)


def has_bitrate_fit_candidate(
    vid: VideoProps, config: ClassifierConfig, original_ratio: float
) -> bool:
    """설정 스위치와 관계없이 이 영상에 비트레이트 맞춤 축소 후보가 있는지 판정

    - 메뉴 활성 상태가 임계값을 다시 계산하지 않도록 직접 지정 경로와 같은 함수를 씀
    """
    return _manual_bitrate_fit_candidate(vid, config, original_ratio) is not None


def select_output_candidate(
    vid: VideoProps,
    config: ClassifierConfig,
    original_ratio: float,
    manual_target: str | None = None,
    frame_target_tier: str | None = None,
) -> OutputCandidate | None:
    """직접 지정, 최대 해상도, 화질 분석 축소, 비트레이트 맞춤 후보 중 가장 작은 출력을 고르고 후보가 없으면 None

    - 직접 지정이 있으면 그것만 사용하며, 축소 안 함은 다른 후보도 적용하지 않음
    - 비트레이트 맞춤 직접 지정은 설정 스위치와 무관한 비트레이트 맞춤 후보만 쓰고, 후보가 없으면 자동 판정과 같이 판정
    - 규격 키가 아닌 직접 지정 값과 의미 없는 축소 후보는 없는 것으로 봄
    - 후보는 모두 실제 출력 크기를 담고, 출력 화소 수가 가장 작은 것을 쓰며 같은 크기면
      최대 해상도, 화질 분석 축소, 비트레이트 맞춤 순으로 사유를 정함
    """
    if manual_target in (
        KEEP_RESOLUTION_KEY,
        ENCODE_DESIGNATION_KEY,
        ENCODE_EXCLUDE_KEY,
    ):
        return None
    if manual_target in RESOLUTION_TIER_BY_KEY:
        tier = RESOLUTION_TIER_BY_KEY[manual_target]
        return OutputCandidate(
            tier, DownscaleReason.MANUAL, calc_scaled_dimensions(vid.width, vid.height, tier)
        )
    if manual_target == BITRATE_FIT_KEY:
        fit_candidate = _manual_bitrate_fit_candidate(vid, config, original_ratio)
        if fit_candidate is not None:
            return fit_candidate
    candidates: list[OutputCandidate] = []
    max_tier = RESOLUTION_TIER_BY_KEY.get(config.encode.max_resolution_tier)
    # - 상한 후보는 설정된 기준의 상한만 넘을 때 만들고, 미세 축소 가드는 resolve가 판정
    if max_tier is not None and exceeds_resolution_limit(
        vid.width, vid.height, max_tier, config.encode.max_resolution_basis
    ):
        candidates.append(
            OutputCandidate(
                max_tier,
                DownscaleReason.MAX_RESOLUTION,
                max_resolution_dimensions(
                    vid.width, vid.height, max_tier, config.encode.max_resolution_basis
                ),
            )
        )
    frame_tier = _frame_analysis_tier(vid, config, frame_target_tier)
    if frame_tier is not None:
        candidates.append(
            OutputCandidate(
                frame_tier,
                DownscaleReason.FRAME_ANALYSIS,
                calc_scaled_dimensions(vid.width, vid.height, frame_tier),
            )
        )
    fit_tier = _select_bitrate_fit_tier(vid, config, original_ratio)
    if fit_tier is not None:
        candidates.extend(_bitrate_fit_candidates(vid, config, fit_tier, original_ratio))
    if not candidates:
        return None
    return min(candidates, key=lambda item: (item.pixels, _CANDIDATE_PRIORITY[item.reason]))


def resolve_downscale(
    vid: VideoProps,
    config: ClassifierConfig,
    original_ratio: float,
    manual_target: str | None = None,
    frame_target_tier: str | None = None,
) -> tuple[DownscaleEstimate | None, DownscaleSkipReason | None]:
    """출력 규격 후보를 출력 해상도 기준 축소 추정으로 변환하고, 후보를 버린 이유를 함께 반환

    - 후보가 없거나(축소 안 함, 제한 없음) 원본이 상한 박스 안이면 (None, None)
    - 상한 박스를 조금 넘어 의미 있는 축소가 아니면 (None, 거의 같은 크기)
    - 축소 후에도 저화질 보호 대상이면 (None, 축소 후에도 화질 보호 대상)
    - 출력 해상도 지표는 원본과 같은 FPS, 목표 코덱 기준으로 산출
    - original_ratio는 원본 해상도 기준 비트레이트 비율(r_src), 비트레이트 맞춤 후보의 저화질 판정에 사용
    """
    candidate = select_output_candidate(vid, config, original_ratio, manual_target, frame_target_tier)
    if candidate is None:
        return None, None
    tier, reason = candidate.tier, candidate.reason
    out_w, out_h = candidate.output_size
    # - 미세 축소 가드에 걸린 후보는 축소로 쓰지 않음. 상한 박스를 조금 넘는 원본만 사유를 남김
    if is_near_same_size(vid.width, vid.height, out_w, out_h):
        return (
            (None, DownscaleSkipReason.NEAR_SAME_SIZE)
            if _exceeds_tier_box(vid, tier)
            else (None, None)
        )

    out_vid = replace(vid, width=out_w, height=out_h)
    source_opt_kbps, target_opt_kbps = calc_optimal_pair(out_vid, config)
    src_weight = config.get_codec_weight(vid.codec)
    target_weight = config.get_codec_weight(
        get_encode_codec_family(config.encode.encode_codec)
    )
    codec_weight_ratio = target_weight / src_weight if src_weight > 0 else 1.0
    source_ratio = vid.vid_kbps / source_opt_kbps
    target_ratio = vid.vid_kbps / target_opt_kbps
    zone = resolve_quality_zone(
        source_ratio,
        target_ratio,
        config.thresholds,
        source_weight=src_weight,
        target_weight=target_weight,
        is_10bit=vid.is_10bit,
        is_hdr=vid.is_hdr,
    )
    if should_use_low_quality_preset(
        zone, source_ratio, target_ratio, src_weight, target_weight
    ):
        return None, DownscaleSkipReason.LOW_QUALITY_AFTER_DOWNSCALE

    # - 위에서 저화질 보호 대상은 제외했으므로 축소 경로는 기준 품질값 그대로 인코딩하고 품질값 차이는 0
    general_maxrate = general_maxrate_kbps(
        corrected_target_kbps(target_opt_kbps, config.encode.encode_codec),
        tier.max_bitrate_kbps,
    )
    after_mb = estimate_after_size_mb(
        vid,
        target_ratio,
        config.thresholds.keyframe_1s_increase_rate,
        cap_at_original=True,
        source_ratio=source_ratio,
        codec_weight_ratio=codec_weight_ratio,
        base_fps=config.bitrate_model.base_fps,
        max_video_kbps=combine_video_caps_kbps(
            general_maxrate,
            resolve_level_cap_kbps(
                config.encode.encode_codec, out_w, out_h, vid.fps
            ),
        ),
        output_delta_cq=0.0,
        encoder=config.encode.encode_codec,
        ten_bit_output=config.execution.ten_bit_output,
    )
    estimate = DownscaleEstimate(
        tier=tier,
        reason=reason,
        target_width=out_w,
        target_height=out_h,
        target_optimal_kbps=target_opt_kbps,
        target_bitrate_ratio=target_ratio,
        source_ratio_at_target=source_ratio,
        after_mb=after_mb,
        potential_saved_mb=vid.vid_size_MB - after_mb,
        encode_sec=estimate_encode_duration_sec(out_vid, config),
        target_maxrate_kbps=general_maxrate,
        continuous=candidate.continuous,
    )
    return estimate, None

"""판정 원리의 판정 순서, 축소 판정, 화질 분석, 내부 기준값 절 HTML 조립 모듈"""

from __future__ import annotations

import html

from src.core.analysis.frame_analysis import (
    SSIM_CONFIRMED_FAIL_OFFSET,
    SSIM_CONFIRMED_PASS_OFFSET,
    VMAF_CONFIRMED_OFFSET,
    VMAF_SUBSAMPLE,
    VR_ASPECT_RATIO_MAX,
    VR_ASPECT_RATIO_MIN,
    VR_MIN_LONG_SIDE,
)
from src.core.analysis.frame_crop_region import EDGE_SNAP_MIN_PX, EDGE_SNAP_RATIO
from src.core.analysis.frame_margins import (
    NON_DARK_LEVEL_TOLERANCE,
    NON_DARK_MIN_LINES,
    NON_DARK_SPREAD_LIMIT,
    NON_DARK_STEP_MIN,
)
from src.core.analysis.frame_scan import (
    BLACK_EDGE_MEAN_THRESHOLD,
    BLACK_FRAME_PIXEL_RATIO,
    BLACK_LUMA_THRESHOLD,
)
from src.core.config import ClassifierConfig
from src.core.encode.encode_gate import (
    DURATION_TOLERANCE_MIN_SEC,
    DURATION_TOLERANCE_RATIO,
)
from src.core.encode.quality_tuning import SAMPLE_TARGET_TOLERANCE, TUNE_RETRY_MIN_DELTA_Q
from src.core.encoder_specs import get_encode_codec_label
from src.core.evaluation.classification_policy import (
    INTRA_CODEC_MIN_WEIGHT,
    LEGACY_BLOCK_NOISE_MAX_RATIO,
    LEGACY_BLOCK_NOISE_MIN_WEIGHT,
)
from src.core.evaluation.quality_metrics import FPS_HYSTERESIS_TOLERANCE
from src.core.evaluation.size_estimator import (
    STATIC_SCREEN_RATIO_THRESHOLD,
)
from src.core.messages import format_reference_video
from src.core.precise_tune_policy import (
    PRECISE_TUNE_BOUNDARY_MARGIN,
    PRECISE_TUNE_COMPARE_TOLERANCE,
)
from src.core.quality_target import (
    ENCODER_QUALITY_BITRATE_K,
    ENCODER_SIZE_FACTORS,
    MAXRATE_HEADROOM_MULTIPLIER,
    MAXRATE_ROUND_KBPS,
    PROTECT_CQ_ABSOLUTE_MAX,
    PROTECT_CQ_DELTA_MAX,
    QUALITY_BITRATE_K,
    ROUNDTRIP_SSIM_THRESHOLD,
    ROUNDTRIP_VMAF_THRESHOLD,
    effective_quality_bitrate_k,
    encoder_size_factor,
    expected_output_kbps_for_quality,
    format_cq_value,
    protect_cq_upper_bound,
)
from src.core.resolution_tiers import (
    RESOLUTION_TIER_BY_KEY,
    VALID_MAX_RESOLUTION_BASES,
    max_resolution_dimensions,
)
from src.gui.help.help_blocks import (
    GAP_HTML,
    callout_html,
    formula_html,
    note_html,
    striped_table_html,
)
from src.gui.settings.base_bitrate_unit import base_target_display_kbps
from src.gui.styles.palettes import ThemePalette


def order_html(cfg: ClassifierConfig) -> str:
    """판정 순서 절 HTML 조립"""
    std_cq = format_cq_value(cfg.encode.baseline_cq)
    protect_cq = format_cq_value(protect_cq_upper_bound(cfg.encode.baseline_cq))
    upgrade_gain = cfg.thresholds.codec_upgrade_min_gain_ratio
    codec = cfg.encode.encode_codec
    over_ratio = cfg.thresholds.over_bitrate_ratio
    low_ratio = cfg.thresholds.low_bitrate_ratio
    margin_limit = PRECISE_TUNE_BOUNDARY_MARGIN + PRECISE_TUNE_COMPARE_TOLERANCE
    return (
        "<a name=\"order\"></a><h3>6. 한 영상이 판정되는 순서</h3>"
        "<ol>"
        "<li><b>예외 규칙</b>에 일치하면 즉시 원본 보존 (<b>예외 규칙</b>)</li>"
        "<li>이미 인코딩된 영상은 원본 보존. 출력 해상도를 직접 지정한 경우에만 아래 순서로 다시 판정 (<b>이미 인코딩</b>)</li>"
        "<li><b>HDR</b>(PQ, HLG, Dolby Vision) 영상은 색 정보 보호를 위해 원본 보존 (<b>HDR 보존</b>)</li>"
        f"<li><b>활성 화면</b>: 화면 여백을 뺀 활성 화면 크기로 기준 비트레이트를 다시 계산합니다. "
        "전역 잘라내기가 꺼져 있으면 자동 감지 영역은 자르지 않고, VR 보호 영상도 자르지 않습니다. "
        "사용자 지정 활성 화면이 있으면 전역 잘라내기 설정과 무관하게 그 영역을 씁니다 (<b>5b 자동 부분 크롭</b>)</li>"
        f"<li><b>구형 코덱 호환 인코딩</b> 옵션이 켜져 있고 하드웨어 디코딩 미지원 코덱이면 절약 선별 없이 인코딩 (<b>코덱 호환</b>)</li>"
        f"<li><b>인트라 전용 코덱</b>(<code>C<sub>원본</sub> ≥ {INTRA_CODEC_MIN_WEIGHT:.1f}</code>, MJPEG, ProRes, DNxHD): "
        "화질 등급과 무관하게 절약 선별을 거쳐 인코딩 (<b>코덱 전환</b>), 기준 미달이면 원본 보존 (<b>전환 절약 미달</b>)</li>"
        "<li><b>과화질</b>(출력 BR 비율이 유효 상한 초과): 키프레임 초과면 즉시, 정상이면 절약 선별을 통과해야 인코딩 (<b>과화질</b>)</li>"
        "<li><b>적정</b>: 키프레임 초과면 인코딩(<b>KF 초과</b>), 정상이더라도 "
        f"<code>C<sub>원본</sub> ÷ C<sub>출력</sub> ≥ {upgrade_gain:.2f}</code>이면 절약 선별을 거쳐 코덱 전환(<b>코덱 전환</b>, 기준 미달이면 <b>전환 절약 미달</b>로 보존), "
        "아니면 원본 보존(<b>적정</b>)</li>"
        "<li><b>저화질</b>(원본 BR 비율이 하한 미만): 키프레임 간격이 초과면 인코딩(<b>KF 초과</b>), 정상이면 원본 보존(<b>화질 보호</b>)</li>"
        "</ol>"
        f"<p>인코딩 대상은 저화질 구간이거나, 블록 노이즈 증폭 위험 구형 코덱(<code>C<sub>원본</sub> ≥ {LEGACY_BLOCK_NOISE_MIN_WEIGHT:.2f}</code> "
        f"및 <code>r<sub>원본</sub> &lt; {LEGACY_BLOCK_NOISE_MAX_RATIO:.2f}</code>), 코덱 역전(<code>C<sub>원본</sub> &lt; C<sub>출력</sub></code> 및 "
        f"<code>r<sub>출력</sub> &lt; 1.0</code>), 초저비트레이트 정적 화면(<code>r<sub>원본</sub> &lt; {STATIC_SCREEN_RATIO_THRESHOLD:.2f}</code>)이면 "
        f"<b>저화질 프리셋</b>으로, 그 외에는 <b>품질 {std_cq}</b>으로 판정합니다.</p>"
        f"<p><b>보호 품질값 연속 규칙</b>: 저화질 프리셋은 품질 {std_cq}에 고정 오프셋을 더하지 않고, "
        f"출력 BR 비율 r(현재 비트레이트 ÷ 목표 인코딩 코덱 기준 최적 비트레이트, 인코더 크기 보정 없음)에 따라 "
        f"<code>품질 = {std_cq} + clamp(K<sub>유효</sub> × log<sub>2</sub>(1/r), 0, "
        f"{format_cq_value(PROTECT_CQ_DELTA_MAX)})</code>로 정합니다. "
        f"목표에 가까울수록 올리는 폭이 작아지고, 올린 값은 절대 상한 "
        f"{format_cq_value(PROTECT_CQ_ABSOLUTE_MAX)}을 넘지 않아 상한은 {protect_cq}입니다. "
        f"현재 <b>{html.escape(get_encode_codec_label(codec))}</b>의 <code>K<sub>유효</sub></code>는 "
        f"<code>{effective_quality_bitrate_k(codec):.2f}</code>입니다.</p>"
        f"<p><b>최대 비트레이트</b>: 축소 인코딩과, 정밀 결정이 원본 해상도를 고른 영상에만 "
        f"<code>-maxrate = min(규격 상한, {MAXRATE_ROUND_KBPS}k 단위 올림(보정 목표 × {MAXRATE_HEADROOM_MULTIPLIER:.1f}))</code>를 씁니다. "
        f"크기를 줄이지 않는 일반 인코딩은 명시 최대 비트레이트 없이 인코딩합니다. "
        f"보정 목표는 <code>목표 비트레이트 × 인코더 크기 보정 {encoder_size_factor(codec):.2f}배</code>입니다.</p>"
        f"<p><b>품질값 자동 조정</b>: 절약 목적 사전 예측에서 대표 구간 샘플의 예상 비트레이트가 "
        f"보정 목표의 <code>{SAMPLE_TARGET_TOLERANCE:.2f}배</code>를 넘으면, 샘플을 더 돌리지 않고 "
        f"계산만으로 품질값을 올립니다. 올린 폭이 {TUNE_RETRY_MIN_DELTA_Q:.1f} 미만이면 편차로 보고 그대로 두며, "
        f"상한은 품질 {protect_cq}입니다.</p>"
        f"<p><b>품질값 정밀 결정</b>(6a): 설정의 <code>품질값 정밀 결정</code>이 켜져 있으면 본 인코딩 전에 "
        f"대표 구간 몇 곳을 짧게 인코딩해 화질 기준(VMAF {ROUNDTRIP_VMAF_THRESHOLD:.1f}점, "
        f"SSIM {ROUNDTRIP_SSIM_THRESHOLD:.3f})을 지키는 가장 높은 품질값을 이진 탐색으로 찾습니다. "
        f"<code>선택 적용 (기본)</code>은 절약 목적 인코딩 대상 중 과화질이거나 축소 후보인 영상을 모두, "
        f"그 밖의 절약 목적은 원본 코덱 기준 비트레이트 비율이 과화질/저화질 경계에서 {margin_limit:.2f} 이내인 영상을 대상으로 합니다. "
        f"<code>모든 대상</code>은 모든 절약 목적 대상, <code>사용 안 함</code>은 건너뜁니다. "
        f"경계는 설정값 그대로 과화질 {over_ratio:.2f}배, 저화질 {low_ratio:.2f}배이며, 화질 등급의 과화질 판정에 쓰는 "
        f"유효 상한(동급 코덱, 10비트 여유를 더한 값)과는 별개입니다. 경계 여유는 과화질이 아닌 절약 목적에만 적용하며, "
        f"비율이 경계와의 차이에서 {margin_limit:.2f} 이내이면(과화질은 {over_ratio + margin_limit:.2f}배, "
        f"저화질은 {low_ratio - margin_limit:.2f}배) 대상입니다. "
        f"결정 33의 1초 키프레임 인코딩과 코덱 호환은 절약 목적이 아니므로 대상이 아닙니다. "
        f"정밀 결정이 끝나면 원본(크롭) 해상도 구성과 축소 해상도 구성을 같은 구간 표본으로 인코딩해 비교하는 "
        f"원본/축소 해상도 비교를 이어서 실행합니다. 축소 후보가 화질 기준을 넘지 못하거나 비트레이트가 더 낮지 않으면 "
        f"원본 크기로 출력하고 사유를 남깁니다.</p>"
    )


def downscale_html() -> str:
    """최대 해상도 축소 인코딩 판정 절 HTML 조립"""
    tier = RESOLUTION_TIER_BY_KEY["1080p"]
    (short_w, short_h), (area_w, area_h), (box_w, box_h) = (
        max_resolution_dimensions(2560, 1080, tier, basis) for basis in VALID_MAX_RESOLUTION_BASES
    )
    return (
        "<a name=\"downscale\"></a><h3>7. 최대 해상도 축소 인코딩 판정</h3>"
        "<p>전체 설정 <b>최대 해상도</b>를 넘는 영상은 출력 해상도로 줄여 인코딩합니다. 판정 순서는 다음과 같습니다.</p>"
        "<ol>"
        "<li>예외 규칙과 HDR에 해당하면 축소를 검토하지 않고 원본 보존</li>"
        "<li>축소 후보는 <b>직접 지정</b>, <b>화질 분석 축소 후보</b>, 최대 해상도 상한, 비트레이트 맞춤 규격 중에서 고릅니다. "
        "우선순위는 사용자가 직접 지정한 규격이 가장 높고, 그다음이 화질 분석 축소 후보(설정이 켜져 있고 분석 결과가 있을 때)이며, "
        "최대 해상도와 비트레이트 맞춤은 남은 후보입니다. 후보가 여러 개면 출력 화소 수가 가장 작은 것을 쓰고, "
        "같은 크기면 최대 해상도, 화질 분석 축소, 비트레이트 맞춤 순으로 사유를 정합니다. "
        "축소 안 함을 직접 고르면 어떤 후보도 적용하지 않습니다.</li>"
        "<li>줄였을 때 화소 수가 원본의 95% 이하여야 축소 대상입니다. 상한을 살짝 넘는 정도면 사유만 남기고 원본을 유지합니다.</li>"
        "<li>축소 기준 절약이 최소 기준에 못 미치면 원본 보존(키프레임 초과, 구형 코덱 호환은 예외)</li>"
        "<li>축소 후에도 저화질, 블록 노이즈, 코덱 역전, 정적 화면에 해당하면 축소하지 않고 원본 해상도 기준으로 판정</li>"
        "</ol>"
        "<p><b>최대 비트레이트 대가</b>: 축소 영상에는 최대 비트레이트(<code>-maxrate</code>)가 적용되어 "
        "움직임이 많은 장면은 상한에 걸려 화질이 낮아질 수 있습니다. 이 상한은 "
        f"<code>min(규격 상한, {MAXRATE_ROUND_KBPS}k 단위 올림(보정 목표 비트레이트 × {MAXRATE_HEADROOM_MULTIPLIER:.1f}))</code>이며, "
        "보정 목표는 목표 비트레이트에 인코더 크기 보정을 곱한 값입니다. "
        "여유 배수(축소 후보 규격 상한 ÷ 축소 후보 목표 비트레이트)가 경고 기준 미만이면 "
        "출력 해상도 셀에 <b>최대 BR 근접</b>으로 표시하며, 이 배지는 판정 시점의 축소 후보 여유로 계산합니다.</p>"
        "<p><b>직접 지정 우선</b>: 영상별 출력 해상도를 직접 고르면 최대 해상도와 비트레이트 맞춤보다 우선합니다. "
        "<b>축소 안 함</b>을 고르면 상한도 적용하지 않습니다.</p>"
        "<p><b>최대 해상도 기준</b>(고급 설정): 최대 해상도는 화면 여백을 잘라낸 뒤 실제로 보이는 그림을 비교하며, "
        "그림의 어느 크기를 상한과 견줄지 고릅니다. 16:9 영상은 세 기준의 결과가 같고, 초광각이나 여백이 있는 영상에서 달라집니다. "
        "기본 <b>짧은 변</b>은 짧은 변만 상한에 맞춰 긴 변이 규격을 넘을 수 있고, "
        "<b>전체 픽셀 수</b>는 규격의 화소 수를 상한으로 두고 제곱근 비율로 줄이며, "
        "<b>가로 / 세로 한도</b>는 16:9 규격 박스에 맞춰 너비와 높이를 모두 제한합니다. "
        f"1080p 상한의 2560x1080 영상은 짧은 변이면 <code>{short_w}x{short_h}</code> 그대로 두고, "
        f"전체 픽셀 수면 <code>{area_w}x{area_h}</code>, 가로 / 세로 한도면 <code>{box_w}x{box_h}</code>로 줄입니다.</p>"
        "<p><b>비트레이트 맞춤 축소</b>(기본 꺼짐): 원본이 저화질이면 원본보다 낮은 규격을 높은 순으로 살펴 "
        "현재 비트레이트가 적정해지는 첫 규격으로 줄입니다. 360p까지 맞지 않으면 줄이지 않습니다. "
        "이때 원본 비율 그대로 정한 <b>연속 배율</b> 크기도 함께 후보로 넣어, 고정 규격보다 작고 화소 수가 원본의 95% 이하일 때만 씁니다. "
        "최대 해상도와 함께 켜져 있으면 후보 중 가장 작은 출력을 적용하고, 같은 크기면 <b>최대 해상도 초과</b>로 표시합니다.</p>"
        "<p><b>비트레이트 맞춤 위험</b>: 화면 녹화, 애니메이션처럼 비트레이트가 낮아도 세부가 중요한 영상은 글자가 뭉개질 수 있습니다. "
        "필요한 경우에만 켜고, 예외 규칙으로 특정 영상을 제외해 주세요.</p>"
        "<p><b>품질값 정밀 결정</b>: 6절의 정밀 결정은 본 인코딩 전에 확정 품질값을 정하고, 이어서 "
        "원본(크롭) 해상도 구성과 축소 해상도 구성을 같은 구간 표본으로 인코딩해 비교하는 "
        "원본/축소 해상도 비교를 실행합니다. "
        "비교는 정밀 결정 대상이면서 축소 후보가 있고 출력 해상도를 직접 지정하지 않은 영상에서만 하며, "
        "이미 확정한 판정이 기록에 있으면 다시 하지 않습니다. 원본 구성이 이기면 출력 크기를 원본(크롭) 크기로 "
        "되돌리고 축소 필터를 빼며, 최대 비트레이트를 원본 화소 크기에 규격 상한이 있으면 그 상한과 "
        f"{MAXRATE_HEADROOM_MULTIPLIER:.1f}배 올림 중 작은 값으로 다시 계산합니다"
        f"(규격 상한이 없으면 {MAXRATE_HEADROOM_MULTIPLIER:.1f}배 올림 값). "
        "축소 구성이 이기면 축소를 그대로 씁니다.</p>"
    )


def frame_analysis_html(p: ThemePalette, cfg: ClassifierConfig) -> str:
    """화질 분석과 화면 여백 감지 원리 절 HTML 조립"""
    enc = cfg.encode
    rows = (
        (
            "1. 화면 여백, 검은 화면 확인",
            "키프레임 최대 9지점의 휘도(Y)를 읽어 고정된 화면 여백과 검은 화면을 찾습니다. "
            "여백은 어두운 여백뿐 아니라 회색, 흰색 같은 단색 여백도 줄 안 편차와 그림과의 경계 계단으로 찾고, "
            "지점마다 같은 두께, 같은 밝기여야 인정합니다.",
            f"같은 지점이 {BLACK_FRAME_PIXEL_RATIO:.0%} 이상 어두우면 검은 화면으로 봅니다",
        ),
        (
            "2. 축소 후보 선별",
            "규격별로 줄였다 되돌린 프레임과 원본의 차이를 SSIM으로 먼저 재고, 통과한 후보만 VMAF로 확인합니다.",
            f"SSIM {enc.roundtrip_ssim_threshold:.3f} 이상, VMAF {enc.roundtrip_vmaf_threshold:.1f}점 이상",
        ),
        (
            "3. 판정 반영",
            "가장 낮은 통과 규격을 축소 후보로 정하고, 자동 적용이 켜져 있으면 출력 해상도와 권장 처리에 반영합니다. "
            "직접 지정한 출력 해상도가 있으면 그 값이 우선합니다.",
            "화질 분석 축소 후보 자동 적용: "
            + ("사용" if enc.auto_apply_frame_target else "사용 안 함"),
        ),
    )
    table = striped_table_html(
        p, ("단계", "하는 일", "현재 기준"), rows, first_col_width_pct=24
    )
    return "".join(
        (
            '<a name="frame-analysis"></a><h3>8. 화질 분석과 화면 여백 감지 원리</h3>',
            callout_html(
                p,
                "<b>쉽게 말하면</b> 원본을 더 작은 해상도로 줄이면 눈에 띄는 차이가 생기는지 먼저 재는 단계입니다. "
                "화면 여백을 빼고 실제 화면만 비교하며, 차이가 기준 안에 드는 가장 낮은 해상도를 축소 후보로 알려 줍니다.",
            ),
            formula_html(
                p,
                (
                    (note_html(p, "화면 여백 제거 후 활성 화면을 기준으로 비교"),),
                    ("활성 화면 = 원본 크기 - 화면 여백(상, 하, 좌, 우)",),
                    (
                        "축소 후보 = 왕복 SSIM, VMAF 기준을 모두 넘는 가장 낮은 규격",
                    ),
                ),
            ),
            table,
            "<ul>",
            f"<li><b>화면 여백 무시 면적 상한</b>: 활성 화면이 원본 면적의 "
            f"{enc.active_area_no_bars_ratio:.0%} 이상이면 화면 여백이 없다고 보고 잘라내지 않습니다.</li>",
            f"<li><b>가장자리 미세 여백 무시</b>: 면마다 {EDGE_SNAP_RATIO:.0%} 또는 {EDGE_SNAP_MIN_PX}px 미만의 "
            "어두운 가장자리는 노이즈로 보고 잘라내지 않습니다. 단색 여백 규칙이 9지점 합의로 자른 면은 "
            "이 무시 기준을 적용하지 않습니다.</li>",
            f"<li><b>단색 여백 판정</b>: 어두운 여백에 더해 회색, 흰색, 컬러 단색 여백은 줄 안 편차 "
            f"{NON_DARK_SPREAD_LIMIT:.1f} 이하, 그림과의 경계 계단 {NON_DARK_STEP_MIN:.0f} 이상, "
            f"지점 간 밝기 차 {NON_DARK_LEVEL_TOLERANCE:.0f} 이하, 3지점 이상이면서 상자를 낸 지점의 4분의 3 이상이 같은 두께를 "
            f"모두 넘어야 {NON_DARK_MIN_LINES}줄 이상일 때 잘라냅니다. 한 지점에서만 나타나는 "
            "평탄 구간이나 경계 계단이 없는 평탄한 그림 구간은 잘라내지 않습니다.</li>",
            "<li><b>VR 보호</b>: 구면, 입체 정보가 있는 영상은 화면 여백을 잘라내지 않습니다. "
            "축소 후보는 정상으로 측정합니다.</li>",
            "<li><b>사용자 지정 활성 화면</b>: 미리 보기의 여백 미리 보기에서 손잡이를 끌면 그 영역을 "
            "영상별 활성 화면으로 저장합니다. VR 보호가 가장 우선하고, "
            "그다음이 직접 지정, 영상별 제외(전체 화면 유지), 자동 감지 순서입니다. "
            "전역 잘라내기를 꺼도 직접 지정한 영역은 자르며, 자동 감지에만 적용되지 않습니다. "
            "구간마다 화면 여백이 달라 손잡이로 맞추기 어려운 영상은 직접 지정하지 않는 편이 안전합니다.</li>",
            "<li><b>축소 후보 적용</b>: 화질 분석 축소 후보는 자동 적용이 켜져 있을 때만 판정에 반영하며, "
            "출력 해상도를 직접 지정했다면 그 규격만 씁니다.</li>",
            "<li><b>대상 해상도</b>: 설정한 해상도 미만인 영상은 화면 여백만 빠르게 확인하고 축소 후보 측정은 건너뜁니다.</li>",
            "</ul>",
        )
    )


def internal_thresholds_html(p: ThemePalette, cfg: ClassifierConfig) -> str:
    """내부 고정 기준값 안내 절 HTML 조립"""
    encoder_rows = tuple(
        (
            html.escape(name),
            f"{k:.1f}",
            f"{ENCODER_SIZE_FACTORS.get(name, 1.0):.2f}",
        )
        for name, k in ENCODER_QUALITY_BITRATE_K.items()
    )
    encoder_table = striped_table_html(
        p, ("인코더", "기울기 K", "크기 보정"), encoder_rows, first_col_width_pct=52
    )
    fixed_rows = (
        (
            "화질 기준값 비트레이트 기울기",
            f"{QUALITY_BITRATE_K:.1f}",
            "화질 기준값 1 차이마다 기준 비트레이트가 두 배가 되는 폭을 정합니다.",
        ),
        (
            "검은 화면 밝기 기준",
            f"평균 휘도 {BLACK_LUMA_THRESHOLD} 미만",
            "키프레임 휘도가 이 값보다 어두우면 검은 화면 후보로 봅니다.",
        ),
        (
            "검은 화면 판정 비율",
            f"{BLACK_FRAME_PIXEL_RATIO:.0%}",
            "화면에서 어두운 픽셀 비율이 이 값 이상이면 그 지점을 검은 화면으로 봅니다.",
        ),
        (
            "가장자리 어두움 기준",
            f"평균 휘도 {BLACK_EDGE_MEAN_THRESHOLD:.0f}",
            "가장자리 띠가 이보다 어두울 때 화면 여백으로 인정합니다.",
        ),
        (
            "가장자리 미세 여백 무시",
            f"{EDGE_SNAP_RATIO:.0%} 또는 {EDGE_SNAP_MIN_PX}px",
            "이보다 얇은 띠는 노이즈로 보고 원본 경계를 유지합니다.",
        ),
        (
            "VR 자동 보호",
            f"{VR_ASPECT_RATIO_MIN:.2f}~{VR_ASPECT_RATIO_MAX:.2f}:1, 장변 {VR_MIN_LONG_SIDE}px 이상",
            "이 조건과 구면, 입체 정보가 함께면 화면 여백을 잘라내지 않습니다.",
        ),
        (
            "VMAF 표본 간격",
            f"{VMAF_SUBSAMPLE}",
            "VMAF를 확인할 때 프레임 몇 장마다 잴지 정합니다.",
        ),
        (
            "조기 확정 여유폭",
            f"SSIM +{SSIM_CONFIRMED_PASS_OFFSET:.3f} / -{SSIM_CONFIRMED_FAIL_OFFSET:.3f}, "
            f"VMAF +{VMAF_CONFIRMED_OFFSET:.1f} / -{VMAF_CONFIRMED_OFFSET:.1f}",
            "기준에서 이만큼 떨어져 있으면 더 재지 않고 통과, 탈락을 바로 확정합니다.",
        ),
        (
            "FPS 미세 오차 무시",
            f"+{FPS_HYSTERESIS_TOLERANCE:g} FPS",
            "기준 영상의 FPS와 이만큼 차이는 같은 FPS로 보고 보정하지 않습니다.",
        ),
        (
            "결과 파일 손상 검사 길이 오차",
            f"{DURATION_TOLERANCE_MIN_SEC:g}초 또는 {DURATION_TOLERANCE_RATIO:.1%}",
            "결과 영상 길이가 원본과 이 안에서 다르면 정상으로 봅니다.",
        ),
    )
    fixed_table = striped_table_html(
        p, ("기준", "값", "뜻"), fixed_rows, first_col_width_pct=34
    )
    return "".join(
        (
            '<a name="internal-thresholds"></a><h3>9. 내부 고정 기준값 안내</h3>',
            callout_html(
                p,
                "<b>읽기 전용</b> 화면입니다. 아래 값은 프로그램이 계산과 판정에 실제로 쓰는 상수이며, "
                "사용자가 바꾸는 설정은 위 절과 설정 화면에서 확인합니다.",
            ),
            "<h4>인코더별 화질 기준값 기울기와 크기 보정</h4>",
            encoder_table,
            GAP_HTML,
            "<h4>화질 분석, 화면 여백, 손상 검사 기준</h4>",
            fixed_table,
            GAP_HTML,
            f"<p>현재 화질 기준값은 <b>{format_cq_value(cfg.encode.baseline_cq)}</b>이며, "
            "설정을 바꾸면 화질 분석 기준과 예상 용량 계산에 함께 반영됩니다. "
            f"이 값과 짝인 <b>예상 출력 비트레이트</b>는 기준 영상 구역의 해상도와 FPS"
            f"({format_reference_video(cfg.bitrate_model.base_width, cfg.bitrate_model.base_height, cfg.bitrate_model.base_fps)})를 "
            f"지닌 기준 영상을 지금 목표 인코딩 방식"
            f"(<b>{html.escape(get_encode_codec_label(cfg.encode.encode_codec))}</b>)으로 인코딩했을 때 "
            f"<b>{round(expected_output_kbps_for_quality(cfg.encode.baseline_cq, cfg.encode.encode_codec, cfg.bitrate_model.base_target_kbps)):,} kbps</b>이며, "
            f"출발점인 <b>목표 비트레이트</b>는 <b>{base_target_display_kbps(cfg):,} kbps</b>입니다.</p>",
        )
    )

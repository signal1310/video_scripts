"""사용 가이드의 판정 원리 탭, 판별 수식 해설과 현재 설정값 기반 계산 예시 HTML 조립 모듈"""

from __future__ import annotations

import html
from collections.abc import Mapping

from src.core.config import ClassifierConfig
from src.core.encoder_specs import get_encode_codec_family, get_encode_codec_label
from src.core.evaluation.quality_metrics import (
    FPS_HYSTERESIS_TOLERANCE,
    MIN_OPTIMAL_BITRATE_KBPS,
    calc_optimal_bitrate,
    reference_codec_weight,
)
from src.core.messages import format_over_bitrate_desc, format_reference_video
from src.core.quality_target import (
    BASELINE_CQ_DEFAULT,
    BASELINE_CQ_MAX,
    BASELINE_CQ_MIN,
    ENCODER_SIZE_FACTORS,
    MAXRATE_HEADROOM_MULTIPLIER,
    MAXRATE_ROUND_KBPS,
    PROTECT_CQ_DELTA_MAX,
    calc_base_bitrate_kbps,
    effective_quality_bitrate_k,
    expected_output_kbps_for_quality,
    format_cq_value,
    protect_cq_upper_bound,
    quality_for_expected_output_kbps,
    reference_video_optimal_kbps,
    round_display_kbps,
)
from src.core.resolution_tiers import RESOLUTION_TIER_BY_KEY, Orientation
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.gui.help.help_blocks import (
    callout_html,
    card_html,
    formula_html,
    fraction_html,
    inline_cmd,
    note_html,
    render_styles,
    striped_table_html,
)
from src.gui.help.help_concepts_cost import savings_html, size_html, time_html
from src.gui.help.help_concepts_example import (
    EXAMPLE_FPS,
    EXAMPLE_HEIGHT,
    EXAMPLE_WIDTH,
    area_factor,
    fps_factor,
)
from src.gui.help.help_concepts_example import example_video as example_video
from src.gui.help.help_concepts_rules import (
    downscale_html,
    frame_analysis_html,
    internal_thresholds_html,
    order_html,
)
from src.gui.settings.base_bitrate_unit import base_target_display_kbps, codec_unit_chip_text
from src.gui.settings.baseline_bitrate_link import (
    QUALITY_STEP,
    bitrate_range_for_encoder,
    format_range,
)
from src.gui.styles.palettes import ThemePalette

# - 실측한 화질 기준값의 마지막 값(docs/plans/done/direct-encoding/MEASUREMENTS.md 12.31절). 허용 범위 상한이 아니라
#   이보다 높은 값에는 실측 근거가 없다는 경고 기준
MEASURED_BASELINE_CQ_MAX: float = 30.0
# - 12.31절 측정 표본의 화질 기준값별 평균 VMAF. 표본 평균이라 영상마다 다름
MEASURED_VMAF_AT_MAX: float = 94.0
MEASURED_VMAF_AT_DEFAULT: float = 97.0
# - 최적 비트레이트 예 표의 행(해상도 규격 키, FPS). 표기는 규격 표기에서 만들어 계산과 어긋나지 않게 함
_BITRATE_EXAMPLE_ROWS: tuple[tuple[str, float], ...] = (
    ("720p", 30.0),
    ("1080p", 30.0),
    ("1080p", 60.0),
    ("2160p", 30.0),
    ("2160p", 60.0),
)


def _outline_html() -> str:
    return (
        "<h2>판정 원리, 수식 해설</h2>"
        "<p>이 프로그램은 영상마다 <b>&quot;이 정도 화질이면 비트레이트가 얼마면 충분한가&quot;</b>를 먼저 계산하고, "
        "실제 영상과 비교해 인코딩 여부를 정합니다. 아래 아홉 단계 순서로 읽으면 흐름이 이어집니다.</p>"
        "<ol>"
        "<li><b>최적 비트레이트</b>: 원본 코덱과 출력 코덱 각각의 충분한 비트레이트 기준선 계산</li>"
        "<li><b>BR 비율</b>: 실제 영상을 두 기준선과 비교해 화질 3구간으로 판정</li>"
        "<li><b>예상 용량과 절약</b>: 인코딩 후 용량 예측</li>"
        "<li><b>절약 선별</b>: 작업 시간 1분당 얻는 용량 절약으로 인코딩할 가치 판단</li>"
        "<li><b>예상 시간</b>: 인코딩에 걸리는 시간 어림</li>"
        "<li><b>판정 순서</b>: 예외, HDR, 화질 구간의 우선순위</li>"
        "<li><b>최대 해상도 축소 인코딩 판정</b>: 상한을 넘는 영상을 줄이는 조건</li>"
        "<li><b>화질 분석과 화면 여백 감지 원리</b>: 화면 여백과 축소 후보를 재는 원리</li>"
        "<li><b>내부 고정 기준값 안내</b>: 프로그램이 실제로 쓰는 고정 상수</li>"
        "</ol>"
        "<p>수식이 어렵게 느껴지면 각 절의 <b>쉽게 말하면</b> 상자와 <b>계산 예시</b>만 읽어도 충분합니다. "
        "표시된 숫자는 모두 현재 설정값을 반영하며, 설정을 바꾸면 이 화면도 함께 바뀝니다.</p>"
    )


def _basis_usage_html(cfg: ClassifierConfig) -> str:
    """목표 비트레이트가 판정에서 하는 역할 절 HTML 조립"""
    low_ratio = cfg.thresholds.low_bitrate_ratio
    protect_limit = format_cq_value(protect_cq_upper_bound(cfg.encode.baseline_cq))
    display_kbps = base_target_display_kbps(cfg)
    return "".join(
        (
            "<h4>목표 비트레이트는 어디에 쓰이나</h4>",
            "<ul>",
            f"<li><b>인코더에 전달되지 않습니다</b>: 인코더가 받는 값은 화질 기준값입니다. "
            f"목표 비트레이트({display_kbps:,} kbps)는 판정에만 쓰는 기준선이며 인코딩 명령에 들어가지 않습니다.</li>",
            "<li><b>원본 화질을 가르는 눈금</b>: 영상마다 그 영상의 해상도, FPS, 코덱 가중치로 최적 비트레이트를 계산하고, "
            "원본 비트레이트를 그 값으로 나눠 저화질, 적정, 과화질을 판정합니다. "
            f"저화질은 이 비율이 {low_ratio:.2f}배 미만일 때입니다.</li>",
            "<li><b>저화질 보호의 기준</b>: 원본이 저화질 구간에 들면 보호 품질값으로 인코딩해 결과가 원본보다 커지지 않게 합니다. "
            f"보호 품질값은 화질 기준값에서 최대 {format_cq_value(PROTECT_CQ_DELTA_MAX)}만큼만 올리며, 상한은 {protect_limit}입니다.</li>",
            "<li><b>예상 용량과 최대 비트레이트</b>: 판정한 최적 비트레이트가 예상 용량 계산에 쓰이고, "
            f"축소 인코딩과 정밀 결정 영상의 최대 비트레이트는 보정 목표 비트레이트의 {MAXRATE_HEADROOM_MULTIPLIER:.1f}배를 "
            f"{MAXRATE_ROUND_KBPS}k 단위로 올린 값과 해상도 규격 상한 중 작은 값입니다.</li>",
            "<li><b>해상도 규격 상한은 고정값</b>: 해상도 규격마다 정해 둔 최대 비트레이트 상한은 "
            "기본 기준으로 미리 계산해 둔 값이며, 이 값을 바꿔도 함께 움직이지 않습니다.</li>",
            "</ul>",
        )
    )


def _advanced_basis_html(cfg: ClassifierConfig) -> str:
    """기준 영상 구역을 따로 둔 이유와 세 값이 한 묶음으로 움직이는 점을 설명하는 절 HTML 조립"""
    bm = cfg.bitrate_model
    reference = format_reference_video(bm.base_width, bm.base_height, bm.base_fps)
    return "".join(
        (
            "<h4>왜 기준 영상을 따로 두었나</h4>",
            "<p>출력 화질은 화질 기준값 하나로 정해집니다. 화질 기준값을 낮추면 더 좋은 화질로, 높이면 더 작은 파일로 "
            "인코딩되며 이 값만 바꾸면 원하는 결과를 얻을 수 있습니다. "
            "반면 목표 비트레이트, 해상도, FPS는 모든 영상의 판정을 한꺼번에 옮기므로 "
            "평소에는 건드릴 필요가 없어 설정의 <b>기준 영상</b> 구역에 모아 두었습니다. "
            "이 구역은 접힌 채 시작하고, 접은 줄에도 코덱, 해상도, FPS, 목표 비트레이트를 한 문장으로 요약해 보여 줍니다.</p>",
            f"<p>세 값은 한 묶음으로 동작합니다. 지금 기준은 {reference}이며, "
            "여기서 목표 비트레이트를 올리면 모든 영상의 최적 비트레이트가 함께 올라가고, "
            "해상도나 FPS만 올리면 같은 영상의 최적 비트레이트가 오히려 낮아집니다. "
            "값을 바꿀 때는 나머지 두 값도 함께 확인해 주세요.</p>",
        )
    )


def _bitrate_examples_html(p: ThemePalette, cfg: ClassifierConfig) -> str:
    """해상도와 FPS별 최적 비트레이트 예 표 HTML 조립"""
    bm = cfg.bitrate_model
    weights = cfg.codec_weights
    reference_codec = "h264"
    rows: list[tuple[str, str, str, str]] = []
    for tier_key, fps in _BITRATE_EXAMPLE_ROWS:
        tier = RESOLUTION_TIER_BY_KEY[tier_key]
        width, height = tier.box(Orientation.LANDSCAPE)
        optimal = calc_optimal_bitrate(
            width, height, bm, weights, fps, reference_codec, cfg.encode.baseline_cq
        )
        rows.append(
            (
                html.escape(f"{tier.display}, {fps:g}fps"),
                f"{area_factor(bm, width, height):.2f}",
                f"{fps_factor(bm, fps):.2f}",
                f"<b>{optimal:,} kbps</b>",
            )
        )
    table = striped_table_html(
        p,
        ("영상", "K<sub>면적</sub>", "K<sub>fps</sub>", "최적 비트레이트"),
        rows,
        first_col_width_pct=34,
    )
    return "".join(
        (
            "<h4>해상도와 FPS별 최적 비트레이트 예</h4>",
            f"<p>현재 H.264 기준 목표 비트레이트({bm.base_target_kbps:,} kbps)와 화질 기준값"
            f"({format_cq_value(cfg.encode.baseline_cq)}), 기준 영상 코덱인 H.264 가중치"
            f"({weights.h264:.2f})로 계산한 값입니다. 원본 코덱과 목표 인코딩 방식이 다르면 "
            "여기에 각 코덱 가중치가 곱해지므로 실제 판정 기준은 이 값과 달라집니다.</p>",
            table,
        )
    )


def _quality_range_html(p: ThemePalette, cfg: ClassifierConfig) -> str:
    """화질 기준값 범위와 체감, 실측 범위 주의 절 HTML 조립"""
    encoder = cfg.encode.encode_codec
    label = html.escape(get_encode_codec_label(encoder))
    low, high = bitrate_range_for_encoder(encoder, cfg.bitrate_model.base_target_kbps)
    return "".join(
        (
            "<h4>화질 기준값 범위와 체감</h4>",
            "<ul>",
            f"<li><b>고를 수 있는 범위</b>: 화질 기준값은 {format_cq_value(BASELINE_CQ_MIN)}부터 "
            f"{format_cq_value(BASELINE_CQ_MAX)}까지이며, 설정 행은 {QUALITY_STEP:g} 단위로 움직입니다.</li>",
            f"<li><b>예상 출력 비트레이트 범위</b>: 현재 목표 인코딩 방식({label})에서 이 범위에 대응하는 "
            f"예상 출력 비트레이트는 <b>{format_range(low, high)}</b>입니다. 인코더마다 출력 크기가 달라 "
            "같은 화질 기준값이라도 범위가 다릅니다.</li>",
            "<li><b>범위를 벗어난 입력</b>: 위 범위 밖의 kbps를 입력하면 가장 가까운 허용 값으로 맞추고, "
            "화질 기준값 눈금에도 맞춰 조정한 뒤 그 사실을 행 아래에 안내합니다.</li>",
            "<li><b>표시 값의 뜻</b>: 예상 출력 비트레이트는 기준 영상에서의 대표값이며, 실제 출력 비트레이트는 "
            "영상 내용에 따라 달라집니다.</li>",
            "</ul>",
            callout_html(
                p,
                f"<b>주의</b> 화질 기준값 {format_cq_value(MEASURED_BASELINE_CQ_MAX)}을 넘는 값은 실측하지 않았습니다. "
                f"마지막으로 측정한 값이 {format_cq_value(MEASURED_BASELINE_CQ_MAX)}이므로 그보다 높은 값은 "
                "실제 영상에서 결과를 확인해 주세요. "
                f"측정 표본에서 화질 기준값 {format_cq_value(MEASURED_BASELINE_CQ_MAX)}의 평균 VMAF는 약 "
                f"{MEASURED_VMAF_AT_MAX:.0f}점이었고, 기본값 {format_cq_value(BASELINE_CQ_DEFAULT)}에서는 약 "
                f"{MEASURED_VMAF_AT_DEFAULT:.0f}점이었습니다. 표본 평균이며 영상마다 다릅니다.",
            ),
        )
    )


def _unit_table_html(p: ThemePalette, cfg: ClassifierConfig) -> str:
    """화질 기준값, 목표 비트레이트, 예상 출력 비트레이트의 단위를 비교하는 표 HTML 조립

    - 세 값은 단위가 달라 섞어 비교할 수 없으므로 지금 값과 단위, 정하는 주체를 한 표에 모음
    - 값은 설정 창과 같은 코어 함수(`reference_video_optimal_kbps`, `expected_output_kbps_for_quality`)로 구함
    """
    bm = cfg.bitrate_model
    codec = cfg.encode.encode_codec
    label = html.escape(get_encode_codec_label(codec))
    chip = html.escape(codec_unit_chip_text(bm.base_codec))
    target_kbps = round_display_kbps(
        reference_video_optimal_kbps(
            bm.base_target_kbps,
            cfg.encode.baseline_cq,
            reference_codec_weight(cfg.codec_weights, bm.base_codec),
            encoder=codec,
        )
    )
    expected_kbps = round_display_kbps(
        expected_output_kbps_for_quality(cfg.encode.baseline_cq, codec, bm.base_target_kbps)
    )
    rows: list[tuple[str, str, str, str]] = [
        (
            "<b>품질 척도</b> 화질 기준값",
            f"<b>{format_cq_value(cfg.encode.baseline_cq)}</b>",
            "인코더의 화질 눈금입니다. 낮을수록 고화질이며 kbps가 아닙니다.",
            "사용자",
        ),
        (
            f"<b>{chip}</b> 목표 비트레이트",
            f"<b>{target_kbps:,} kbps</b>",
            "기준 영상이 이 화질(화질 기준값 "
            f"{format_cq_value(cfg.encode.baseline_cq)})을 내기에 충분하다고 보는 양입니다. "
            "인코더가 내는 값이 아닙니다.",
            "앱 기본값(기준 영상)",
        ),
        (
            "<b>인코더 출력</b> 예상 출력 비트레이트",
            f"<b>{expected_kbps:,} kbps</b><br/>{label}",
            "같은 기준 영상을 이 인코더로 인코딩할 때의 예상 kbps입니다. 인코더 크기 보정이 곱해져 인코더마다 다릅니다.",
            "계산 결과(입력하면 화질 기준값으로 환산)",
        ),
    ]
    table = striped_table_html(
        p,
        ("이름", "지금 값", "무엇의 단위인가", "누가 정하나"),
        rows,
        first_col_width_pct=22,
    )
    return "".join(
        (
            "<p><b>숫자의 단위가 세 가지입니다.</b> 설정에 나오는 숫자는 서로 다른 단위이므로 섞어서 비교하면 안 됩니다.</p>",
            table,
            "<p>",
            note_html(
                p,
                "인코더는 화질 눈금(화질 기준값)으로 인코딩하고, 나오는 kbps는 결과입니다. kbps로 정해지는 것은 아닙니다.",
            ),
            "</p>",
        )
    )


def _optimal_bitrate_html(p: ThemePalette, cfg: ClassifierConfig) -> str:
    bm = cfg.bitrate_model
    display_kbps = base_target_display_kbps(cfg)
    cw = cfg.codec_weights
    codec = cfg.encode.encode_codec
    label = html.escape(get_encode_codec_label(codec))
    out_weight = cw.get_weight(get_encode_codec_family(codec))
    area_scale_4x = 4.0**bm.area_scaling_exponent
    fps_60_scale = (60.0 / max(bm.base_fps, 1.0)) ** bm.fps_scaling_exponent
    area = area_factor(bm, EXAMPLE_WIDTH, EXAMPLE_HEIGHT)
    fps = fps_factor(bm, EXAMPLE_FPS)
    base_kbps = calc_base_bitrate_kbps(
        bm.base_target_kbps, cfg.encode.baseline_cq, encoder=codec
    )
    # - 화질 기준값과 예상 출력 비트레이트는 저장 값이 화질 기준값 하나인 짝이라 기준 영상 출력으로 보여 줌
    # - 표의 인코더 출력 값과 같은 표시 단위로 반올림해 한 화면에서 두 숫자가 어긋나지 않게 함
    expected_kbps = round_display_kbps(
        expected_output_kbps_for_quality(
            cfg.encode.baseline_cq, codec, bm.base_target_kbps
        )
    )
    restated_cq = format_cq_value(
        quality_for_expected_output_kbps(expected_kbps, codec, bm.base_target_kbps)
    )
    # - 인코더 크기 보정 계수 폭이 같은 화질 기준값의 예상 출력을 얼마나 벌리는지 상수에서 계산
    encoder_outputs = {
        name: expected_output_kbps_for_quality(
            cfg.encode.baseline_cq, name, bm.base_target_kbps
        )
        for name in ENCODER_SIZE_FACTORS
    }
    lowest_output = round(min(encoder_outputs.values()))
    highest_output = round(max(encoder_outputs.values()))
    optimal = calc_optimal_bitrate(
        EXAMPLE_WIDTH,
        EXAMPLE_HEIGHT,
        bm,
        cw,
        EXAMPLE_FPS,
        get_encode_codec_family(codec),
        cfg.encode.baseline_cq,
        encoder=codec,
    )
    example = (
        f"<b>계산 예시</b>: {EXAMPLE_WIDTH}×{EXAMPLE_HEIGHT}, {EXAMPLE_FPS:g}fps 영상을 {label}로 인코딩할 때<br/>"
        f"K<sub>면적</sub> = {area:.2f}, K<sub>fps</sub> = {fps:.2f}, C<sub>코덱</sub> = {out_weight:.2f}, "
        f"K<sub>유효</sub> = {effective_quality_bitrate_k(codec):.2f}<br/>"
        f"B<sub>opt</sub> = {round(base_kbps):,} × {area:.2f} × {fps:.2f} × {out_weight:.2f} "
        f"≈ <b>{optimal:,} kbps</b>"
    )
    return "".join(
        (
            "<a name=\"optimal-bitrate\"></a><h3>1. 최적 비트레이트(최적 BR) 계산식</h3>",
            callout_html(
                p,
                "<b>쉽게 말하면</b> 화면이 크고, 프레임이 많고, 오래된 코덱일수록 같은 화질을 위해 "
                "더 많은 데이터가 필요합니다. 그 &quot;충분한 양&quot;을 영상마다 계산한 값이 최적 BR입니다.",
            ),
            _unit_table_html(p, cfg),
            "<p><b>화질 기준값</b>(기본 22.0)은 육안으로 원본과 차이를 거의 느끼기 어려운 고정 화질 목표입니다. "
            "다른 프로그램의 CQ(NVENC), CRF(x264, x265)에 해당합니다. 낮을수록 고화질이며, 같은 값이어도 인코더에 따라 결과 크기와 화질이 다릅니다. "
            "같은 화질이어도 해상도, FPS, 코덱 압축 성능에 따라 필요한 비트레이트가 달라지므로, "
            "기준 영상 하나를 정해 두고 그 대비 얼마나 더 필요한지 곱해서 "
            "<b>최적 BR(B<sub>opt</sub>)</b>을 계산합니다. 코덱 계수만 다르게 넣어 "
            "<b>원본 코덱</b> 기준과 <b>목표 인코딩 코덱</b>(출력) 기준 두 값을 구합니다.</p>",
            f"<p><b>화질 기준값과 예상 출력 비트레이트</b>는 같은 설정을 두 단위로 보여 주는 짝입니다. "
            f"설정의 <b>기준 영상</b> 구역에 있는 <b>목표 비트레이트</b>(현재 <b>{display_kbps:,} kbps</b>)는 "
            f"그 구역의 해상도와 FPS({format_reference_video(bm.base_width, bm.base_height, bm.base_fps)})를 지닌 "
            f"기준 영상이 그 화질을 내기에 충분하다고 보는 판정용 잣대입니다. 인코더가 실제로 내는 값이 아니며 "
            f"인코딩 명령에도 들어가지 않습니다. "
            f"<b>예상 출력 비트레이트</b>는 같은 기준 영상을 지금 목표 인코딩 방식({label})으로 인코딩했을 때의 "
            f"출력이며, 인코더 크기 보정이 곱해져 지금 값이면 <b>{expected_kbps:,} kbps</b>"
            f"(인코더별 약 {lowest_output:,} ~ {highest_output:,} kbps)입니다. "
            f"두 행은 같은 설정을 두 단위로 보여 주는 짝이라 한쪽을 바꾸면 다른 쪽이 곧바로 다시 계산되고, "
            f"저장되는 값은 화질 기준값 하나입니다. 예상 출력을 다시 화질 기준값으로 되돌리면 {restated_cq}입니다.</p>",
            formula_html(
                p,
                (
                    (
                        f"B<sub>opt</sub> = max( round( B<sub>기준</sub> × K<sub>면적</sub> × K<sub>fps</sub> × C<sub>코덱</sub> ), "
                        f"{MIN_OPTIMAL_BITRATE_KBPS} kbps )",
                    ),
                    (
                        "K<sub>면적</sub> = (",
                        fraction_html(p, "너비 × 높이", f"{bm.base_width} × {bm.base_height}"),
                        f")<sup>{bm.area_scaling_exponent:.2f}</sup>",
                    ),
                    (
                        "K<sub>fps</sub> = (",
                        fraction_html(p, "fps", f"{bm.base_fps:g}"),
                        f")<sup>{bm.fps_scaling_exponent:.2f}</sup>",
                    ),
                    (
                        note_html(
                            p,
                            f"fps &gt; {bm.base_fps + FPS_HYSTERESIS_TOLERANCE:g}일 때만 적용, 그 외 1.0",
                        ),
                    ),
                ),
            ),
            "<ul>",
            f"<li><b>기준선 B<sub>기준</sub></b>: <code>{bm.base_width}×{bm.base_height}, {bm.base_fps:g}fps, H.264</code>에서 "
            f"목표 화질을 만족하는 기준 비트레이트(현재 <b>{bm.base_target_kbps:,} kbps</b>)입니다. "
            "화질 기준값을 바꾸면 이 값을 기준 품질값에 맞게 환산해 씁니다. 모든 계산의 출발점입니다.</li>",
            f"<li><b>해상도 지수 α ({bm.area_scaling_exponent:.2f})</b>: 화면 면적이 4배(예: 1080p에서 4K) 늘어도 "
            "이웃한 픽셀끼리 비슷해 압축 성능이 좋아지므로 비트레이트가 4배까지는 필요하지 않습니다. "
            f"그래서 면적 비율에 지수를 적용해 <code>4<sup>{bm.area_scaling_exponent:.2f}</sup> ≈ {area_scale_4x:.2f}배</code>"
            "만 요구합니다.</li>",
            f"<li><b>프레임 지수 β ({bm.fps_scaling_exponent:.2f})</b>: 프레임이 많을수록 데이터가 늘지만 "
            "연속된 장면은 서로 비슷해 비례하지는 않습니다. 29.97fps와 30fps처럼 미세한 차이는 같은 구간으로 보고, "
            f"기준 영상의 FPS + {FPS_HYSTERESIS_TOLERANCE:g}fps를 넘을 때만 가중합니다. "
            f"(예: 60fps는 <code>{fps_60_scale:.2f}배</code> 보정)</li>",
            f"<li><b>코덱 가중치 C<sub>코덱</sub></b>: H.264(<code>{cw.h264:.2f}</code>) 대비 같은 화질에 필요한 비율입니다. "
            f"현재 설정은 AV1 <code>{cw.av1:.2f}</code>, HEVC/VP9 <code>{cw.hevc_vp9:.2f}</code>, "
            f"구형 코덱 <code>{cw.legacy:.2f}</code>이며 압축 성능이 높은 최신 코덱일수록 기준이 낮아집니다.</li>",
            f"<li><b>하한 {MIN_OPTIMAL_BITRATE_KBPS} kbps</b>: 해상도가 아주 작은 영상에서 기준이 "
            "비현실적으로 낮아지는 것을 막습니다.</li>",
            "</ul>",
            card_html(p, example),
            _basis_usage_html(cfg),
            _advanced_basis_html(cfg),
            _bitrate_examples_html(p, cfg),
            _quality_range_html(p, cfg),
        )
    )


def _ratio_html(p: ThemePalette, cfg: ClassifierConfig, shortcuts: Mapping[str, str]) -> str:
    t = cfg.thresholds
    tuner = inline_cmd("판별 기준", shortcuts, "edit.open_tuner")
    label = html.escape(get_encode_codec_label(cfg.encode.encode_codec))
    over_example = html.escape(format_over_bitrate_desc(cfg, t.over_bitrate_ratio))
    return "".join(
        (
            "<a name=\"ratio\"></a><h3>2. BR 비율과 화질 3구간 판정</h3>",
            callout_html(
                p,
                "<b>쉽게 말하면</b> 실제 영상이 &quot;충분한 양&quot;의 몇 배인지 재는 값입니다. "
                "1배면 딱 맞고, 크면 낭비, 작으면 이미 많이 줄여 둔 상태입니다. "
                "원본 코덱 기준과 출력 코덱 기준 두 값을 함께 봅니다.",
            ),
            formula_html(
                p,
                (
                    (
                        "BR 비율(r<sub>원본</sub>) = ",
                        fraction_html(
                            p, "현재 영상 비트레이트(B<sub>curr</sub>)", "최적 BR, 원본 코덱(B<sub>opt</sub>)"
                        ),
                    ),
                    (
                        "출력 BR 비율(r<sub>출력</sub>) = ",
                        fraction_html(
                            p,
                            "현재 영상 비트레이트(B<sub>curr</sub>)",
                            f"최적 BR, {label} 기준(B<sub>opt,출력</sub>)",
                        ),
                    ),
                ),
            ),
            "<ul>",
            f"<li><b>저화질</b> (<code>r<sub>원본</sub> &lt; {t.low_bitrate_ratio:.2f}배</code>): 이미 많이 압축된 영상입니다. "
            "원본 코덱 기준으로 판단하며, 여기서 더 압축하면 눈에 띄게 나빠질 수 있어 인코딩으로부터 보호합니다. "
            "이 조건이 가장 먼저 적용됩니다.</li>",
            f"<li><b>과화질</b> (<code>r<sub>출력</sub> &gt; 유효 상한</code>): 저화질이 아니면서 "
            f"목표 코덱({label}) 기준으로도 필요 이상으로 비트레이트가 높습니다. "
            f"기본 상한은 <code>{t.over_bitrate_ratio:.2f}배</code>(예: {over_example})이며, "
            f"원본이 목표 코덱 이상 성능(<code>C<sub>원본</sub> ≤ C<sub>출력</sub></code>)이면 "
            f"세대 손실 방어를 위해 <code>+{t.same_or_better_codec_over_margin:.2f}</code>, "
            f"비-HDR 10-bit 영상이면 컬러 밴딩 방어를 위해 <code>+{t.ten_bit_sdr_over_margin:.2f}</code>를 더합니다.</li>",
            "<li><b>적정</b>: 위 두 조건에 해당하지 않는 나머지입니다. 키프레임이 정상이면 보통 보존하지만, "
            f"원본이 구형 코덱이어서 목표 코덱 대비 <code>{t.codec_upgrade_min_gain_ratio:.2f}배</code> 이상 "
            "압축 성능 차이가 있으면 코덱 전환 절약 대상으로 검토합니다.</li>",
            "</ul>",
            "<p>출력 코덱을 바꾸면 과화질 판정이 달라집니다. 예를 들어 H.264 원본 1500 kbps 720p 영상은 "
            "HEVC 출력 기준으로 1.25배라 과화질이지만, H.264 출력 기준으로는 1.00배라 적정입니다. "
            "기본 가중치에서는 H.264 원본도 HEVC 목표 기준 1.25배라 적정 영상이 코덱 전환 후보가 됩니다. 이는 의도된 동작입니다. "
            f"경계값은 <b>{tuner}</b>에서 바꿀 수 있습니다.</p>",
        )
    )


def build_concepts_html(
    p: ThemePalette,
    cfg: ClassifierConfig,
    shortcuts: Mapping[str, str] | None = None,
) -> str:
    """판정 원리 탭, 아홉 단계 수식 해설과 축소 판정, 화질 분석, 내부 기준값 절에 쉬운 요약과 현재 설정값 계산 예시 결합"""
    effective = DEFAULT_SHORTCUTS if shortcuts is None else shortcuts
    return "".join(
        (
            render_styles(p),
            _outline_html(),
            _optimal_bitrate_html(p, cfg),
            _ratio_html(p, cfg, effective),
            size_html(p, cfg),
            savings_html(p, cfg),
            time_html(p, cfg),
            order_html(cfg),
            downscale_html(),
            frame_analysis_html(p, cfg),
            internal_thresholds_html(p, cfg),
        )
    )

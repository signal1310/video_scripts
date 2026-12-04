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
)
from src.core.messages import format_over_bitrate_desc, format_reference_video
from src.core.quality_target import (
    ENCODER_SIZE_FACTORS,
    calc_base_bitrate_kbps,
    effective_quality_bitrate_k,
    expected_output_kbps_for_quality,
    format_cq_value,
    quality_for_expected_output_kbps,
)
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.gui.help.help_blocks import (
    callout_html,
    card_html,
    formula_html,
    fraction_html,
    inline_cmd,
    note_html,
    render_styles,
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
from src.gui.styles.palettes import ThemePalette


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


def _optimal_bitrate_html(p: ThemePalette, cfg: ClassifierConfig) -> str:
    bm = cfg.bitrate_model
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
    expected_kbps = round(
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
    factor_span = (
        min(ENCODER_SIZE_FACTORS.values()),
        max(ENCODER_SIZE_FACTORS.values()),
    )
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
            "<p><b>화질 기준값</b>(기본 22.0)은 육안으로 원본과 차이를 거의 느끼기 어려운 고정 화질 목표입니다. "
            "다른 프로그램의 CQ(NVENC), CRF(x264, x265)에 해당합니다. 낮을수록 고화질이며, 같은 값이어도 인코더에 따라 결과 크기와 화질이 다릅니다. "
            "같은 화질이어도 해상도, FPS, 코덱 압축 성능에 따라 필요한 비트레이트가 달라지므로, "
            "기준 영상 하나를 정해 두고 그 대비 얼마나 더 필요한지 곱해서 "
            "<b>최적 BR(B<sub>opt</sub>)</b>을 계산합니다. 코덱 계수만 다르게 넣어 "
            "<b>원본 코덱</b> 기준과 <b>목표 인코딩 코덱</b>(출력) 기준 두 값을 구합니다.</p>",
            f"<p><b>화질 기준값과 예상 출력 비트레이트</b>는 같은 설정을 두 단위로 보여 주는 짝입니다. "
            f"설정의 <b>고급 기준</b> 접이식 구역에 있는 <b>기준 목표 비트레이트</b>(현재 <b>{bm.base_target_kbps:,} kbps</b>)가 "
            f"고급 기준의 기준 해상도와 FPS({format_reference_video(bm.base_width, bm.base_height, bm.base_fps)})를 지닌 기준 영상에서 화질 기준값 수준의 화질을 내는 출발점이고, 화질 기준값은 그 값을 품질 목표에 맞춰 환산한 값입니다. "
            f"설정의 <b>예상 출력 비트레이트</b> 행은 이 화질 기준값과 목표 인코딩 방식, 기준 목표 비트레이트로 "
            f"같은 기준 영상을 인코딩했을 때의 출력 비트레이트이며, 지금 값이면 <b>{expected_kbps:,} kbps</b>입니다. "
            f"한쪽을 바꾸면 다른 쪽이 곧바로 다시 계산되고(예상 출력 비트레이트를 바꾸면 화질 기준값을 설정 행의 눈금에 맞춤), "
            f"저장되는 값은 화질 기준값 하나입니다. 예상 출력에는 인코더 크기 보정 계수가 곱해져 "
            f"같은 화질이어도 인코더마다 값이 다르며, 지금 화질 기준값에서 인코더별 예상 출력은 "
            f"약 <b>{lowest_output:,} ~ {highest_output:,} kbps</b>(보정 {factor_span[0]:.2f} ~ {factor_span[1]:.2f}배)입니다. "
            f"현재 목표 인코딩 방식({label})의 예상 출력은 {expected_kbps:,} kbps이고, "
            f"이 값을 다시 화질 기준값으로 되돌리면 {restated_cq}입니다.</p>",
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
            f"기준 FPS + {FPS_HYSTERESIS_TOLERANCE:g}fps를 넘을 때만 가중합니다. "
            f"(예: 60fps는 <code>{fps_60_scale:.2f}배</code> 보정)</li>",
            f"<li><b>코덱 가중치 C<sub>코덱</sub></b>: H.264(<code>{cw.h264:.2f}</code>) 대비 같은 화질에 필요한 비율입니다. "
            f"현재 설정은 AV1 <code>{cw.av1:.2f}</code>, HEVC/VP9 <code>{cw.hevc_vp9:.2f}</code>, "
            f"구형 코덱 <code>{cw.legacy:.2f}</code>이며 압축 성능이 높은 최신 코덱일수록 기준이 낮아집니다.</li>",
            f"<li><b>하한 {MIN_OPTIMAL_BITRATE_KBPS} kbps</b>: 해상도가 아주 작은 영상에서 기준이 "
            "비현실적으로 낮아지는 것을 막습니다.</li>",
            "</ul>",
            card_html(p, example),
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

"""판정 원리의 용량, 절약, 예상 시간 절 HTML 조립 모듈"""

from __future__ import annotations

import html
from dataclasses import replace

from src.core.config import SAVINGS_BASIS_ENCODE, ClassifierConfig
from src.core.encoder_specs import (
    get_encode_codec_family,
    get_encode_codec_label,
    resolve_level_cap_kbps,
)
from src.core.evaluation.evaluator import LOW_QUALITY_PRESET_SPEED_MULTIPLIER, VideoEvaluator
from src.core.evaluation.quality_metrics import (
    REFERENCE_ENCODE_FPS,
    REFERENCE_ENCODE_HEIGHT,
    REFERENCE_ENCODE_WIDTH,
    calc_optimal_pair,
)
from src.core.evaluation.size_estimator import (
    DEFAULT_UNKNOWN_KF_SEC,
    FPS_KF_CORRECTION_EXPONENT,
    FPS_KF_FACTOR_MAX,
    FPS_KF_FACTOR_MIN,
    KF_CLAMP_MAX_SEC,
    KF_CLAMP_MIN_SEC,
    STATIC_SCREEN_RATIO_FLOOR,
    STATIC_SCREEN_RATIO_THRESHOLD,
    calc_keyframe_increase_ratio,
    calc_stream_bitrate_factor,
    combine_video_caps_kbps,
    estimate_after_size_mb,
    estimate_video_stream_mb,
    stream_mb_at_kbps,
)
from src.core.quality_target import (
    corrected_target_kbps,
    encoder_size_factor,
    format_cq_value,
    general_maxrate_kbps,
    quality_size_factor,
)
from src.gui.help.help_blocks import (
    callout_html,
    card_html,
    formula_html,
    fraction_html,
    note_html,
)
from src.gui.help.help_concepts_example import (
    EXAMPLE_DURATION_MIN,
    EXAMPLE_FPS,
    EXAMPLE_HEIGHT,
    EXAMPLE_WIDTH,
    cap_label,
    example_video,
    workload_ratio,
)
from src.gui.styles.palettes import ThemePalette


def size_html(p: ThemePalette, cfg: ClassifierConfig) -> str:
    """예상 용량과 절약, 키프레임 용량 증가율 절 HTML 조립"""
    t = cfg.thresholds
    rate = t.keyframe_1s_increase_rate
    codec = cfg.encode.encode_codec
    family = get_encode_codec_family(codec)
    vid = example_video(cfg)
    evaluation = VideoEvaluator.evaluate_video(vid, cfg)
    stream_mb = estimate_video_stream_mb(vid)
    other_mb = vid.vid_size_MB - stream_mb
    source_ratio = vid.vid_kbps / evaluation.optimal_kbps
    if evaluation.target_width is not None and evaluation.target_height is not None:
        # - 축소 인코딩의 용량 추정은 출력 해상도 기준 원본 비율을 쓰므로 같은 기준으로 다시 계산
        source_ratio = vid.vid_kbps / calc_optimal_pair(
            replace(
                vid,
                width=evaluation.target_width,
                height=evaluation.target_height,
            ),
            cfg,
        )[0]
    ratio = evaluation.target_bitrate_ratio
    source_weight = cfg.get_codec_weight(vid.codec)
    codec_weight_ratio = cfg.get_codec_weight(family) / source_weight
    output_cq = (
        evaluation.output_cq
        if evaluation.output_cq is not None
        else cfg.encode.baseline_cq
    )
    output_delta = output_cq - cfg.encode.baseline_cq
    size_factor = encoder_size_factor(codec)
    quality_factor = quality_size_factor(output_delta, encoder=codec)
    kf_ratio = calc_keyframe_increase_ratio(
        vid.keyframe_interval,
        rate,
        fps=vid.fps,
        base_fps=cfg.bitrate_model.base_fps,
        source_ratio=source_ratio,
    )
    plain_mb = estimate_after_size_mb(
        vid,
        ratio,
        rate,
        cap_at_original=True,
        source_ratio=source_ratio,
        codec_weight_ratio=codec_weight_ratio,
        base_fps=cfg.bitrate_model.base_fps,
        output_delta_cq=output_delta,
        encoder=codec,
        ten_bit_output=cfg.execution.ten_bit_output,
    )
    kf_target_mb = other_mb + stream_mb * (1.0 + kf_ratio)
    # - 평가와 같은 상한을 다시 계산: 축소 인코딩만 규격 상한을 포함한 최대 비트레이트를 쓰고,
    #   레벨 상한은 NVENC 계열에서만 나오므로 나머지 인코더는 상한이 없음
    out_w = evaluation.target_width or vid.width
    out_h = evaluation.target_height or vid.height
    maxrate_kbps = (
        general_maxrate_kbps(
            corrected_target_kbps(evaluation.target_optimal_kbps, codec),
            evaluation.target_tier.max_bitrate_kbps,
        )
        if evaluation.target_tier is not None
        else None
    )
    level_cap_kbps = resolve_level_cap_kbps(codec, out_w, out_h, vid.fps)
    cap_kbps = combine_video_caps_kbps(maxrate_kbps, level_cap_kbps)
    capped_mb = estimate_after_size_mb(
        vid,
        ratio,
        rate,
        cap_at_original=True,
        source_ratio=source_ratio,
        codec_weight_ratio=codec_weight_ratio,
        base_fps=cfg.bitrate_model.base_fps,
        output_delta_cq=output_delta,
        max_video_kbps=cap_kbps,
        encoder=codec,
        ten_bit_output=cfg.execution.ten_bit_output,
    )
    # - 상한은 증가율과 품질 계수를 반영한 뒤의 영상 스트림과 비교하므로 그 값을 그대로 보여 줌
    stream_after_mb = plain_mb - other_mb
    bitrate_factor = calc_stream_bitrate_factor(
        ratio, codec_weight_ratio=codec_weight_ratio, encoder=codec
    )
    cap_stream_mb = (
        stream_mb_at_kbps(cap_kbps, vid.duration) if cap_kbps is not None else 0.0
    )
    cap_term = (
        f"{cap_label(maxrate_kbps, level_cap_kbps)} = {other_mb:,.1f} + "
        f"min(상한 전 영상 스트림 {stream_after_mb:,.1f}, {cap_kbps:,} kbps × "
        f"{vid.duration / 60.0:g}분 = {cap_stream_mb:,.1f} MB) = {capped_mb:,.1f} MB<br/>"
        if cap_kbps is not None
        else ""
    )
    # - 예시 항은 인코딩했을 때의 가상 값이며, 원본 보존 판정은 그 값 대신 원본 용량을 그대로 씀
    terms_mb = [plain_mb, kf_target_mb, vid.vid_size_MB]
    if cap_kbps is not None:
        terms_mb.append(capped_mb)
    is_encode = evaluation.smart_action.is_encode
    over_example = (
        f"<b>계산 예시 (판정표 예상 용량)</b>: {vid.vid_size_MB:,.0f} MB 영상"
        f"({vid.duration / 60.0:g}분, {vid.fps:g}fps, 영상 스트림 {stream_mb:,.1f} MB, "
        f"나머지 {other_mb:,.1f} MB), 키프레임 간격 {vid.keyframe_interval:g}초<br/>"
        f"r<sub>출력</sub> = <b>{ratio:.3f}배</b>, E = {size_factor:.2f}, "
        f"품질 계수 = {quality_factor:.4f}(출력 품질값 {format_cq_value(output_cq)}), "
        f"증가율 = {kf_ratio:.4f}<br/>"
        f"factor<sub>br</sub> = min(E, E ÷ r<sub>출력</sub>, C<sub>출력</sub>/C<sub>원본</sub> × E) "
        f"= <b>{bitrate_factor:.4f}</b><br/>"
        f"상한 전 = {other_mb:,.1f} + {stream_mb:,.1f} × factor<sub>br</sub> × (1 + {kf_ratio:.4f}) × "
        f"{quality_factor:.4f} = {plain_mb:,.1f} MB<br/>"
        f"키프레임 목표 = {other_mb:,.1f} + {stream_mb:,.1f} × (1 + {kf_ratio:.4f}) = {kf_target_mb:,.1f} MB, "
        f"원본 상한 = {vid.vid_size_MB:,.1f} MB<br/>"
        f"{cap_term}"
        f"인코딩 예상 용량 = 위 {len(terms_mb)}개 항 중 가장 작은 값 = <b>{min(terms_mb):,.1f} MB</b><br/>"
        f"판정 예상 용량 = <b>{evaluation.expected_after_mb:,.1f} MB</b>"
        f"{'' if is_encode else ' (원본 보존 판정, 인코딩 예상은 참고값)'}, "
        f"절약 ΔS = <b>{evaluation.expected_delta_mb:,.1f} MB</b>"
    )
    return "".join(
        (
            "<a name=\"size\"></a><h3>3. 예상 용량, 예상 절약, 키프레임 인코딩 용량 증가율</h3>",
            callout_html(
                p,
                "<b>쉽게 말하면</b> 인코딩하면 용량이 얼마나 줄지 미리 어림해 보는 단계입니다. "
                "오디오처럼 바뀌지 않는 부분은 그대로 두고, 영상 부분만 줄이거나 늘립니다.",
            ),
            formula_html(
                p,
                (
                    (note_html(p, "영상 스트림과 고정 부분 나누기"),),
                    ("영상 스트림 용량 = min( 현재 용량, 비트레이트 × 길이 )",),
                    ("고정 용량(오디오 등) = 현재 용량 − 영상 스트림 용량",),
                    (note_html(p, "예상 용량 계산 (실제 인코딩과 원본 보존 행의 가상 값 모두 같은 식)"),),
                    (
                        "예상 용량 = 고정 용량 + 영상 스트림 용량 × factor<sub>br</sub> × (1 + 증가율) × 품질 계수",
                    ),
                    (
                        "최대 비트레이트가 있으면 영상 스트림 용량 = min(위 값, 최대 비트레이트 × 길이)",
                        note_html(
                            p,
                            "증가율과 품질 계수를 반영한 뒤 상한 적용. 상한은 축소 인코딩의 최대 비트레이트와 "
                            "NVENC 계열 인코더 레벨 상한 중 작은 값. 크기를 줄이지 않는 일반 인코딩에는 "
                            "NVENC 계열의 레벨 상한만 적용",
                        ),
                    ),
                    (
                        "factor<sub>br</sub> = min( E, ",
                        fraction_html(p, "E", "r<sub>출력</sub>"),
                        ", ",
                        fraction_html(p, "C<sub>출력</sub>", "C<sub>원본</sub>"),
                        " × E )",
                        note_html(
                            p,
                            "E는 인코더 크기 보정 계수. C<sub>원본</sub> &lt; C<sub>출력</sub>(코덱 역전)이고 "
                            "r<sub>출력</sub> &lt; 1이면 min(E ÷ r<sub>출력</sub>, C<sub>출력</sub>/C<sub>원본</sub> × E)",
                        ),
                    ),
                    (
                        "품질 계수 = 2<sup>−ΔQ ÷ K<sub>유효</sub></sup>",
                        note_html(p, "ΔQ는 출력 품질값 − 화질 기준값, 저화질 보호 프리셋이 아니면 0"),
                    ),
                    (
                        f"증가율 = {rate:.2f} × (1 − ",
                        fraction_html(
                            p,
                            "1",
                            f"clamp(키프레임 간격, {KF_CLAMP_MIN_SEC:.1f}, {KF_CLAMP_MAX_SEC:.1f})",
                        ),
                        f") × K<sub>fps,kf</sub> × W<sub>정적</sub> (간격 미측정 시 {DEFAULT_UNKNOWN_KF_SEC:.0f}초)",
                    ),
                    (
                        "K<sub>fps,kf</sub> = clamp((",
                        fraction_html(p, f"{cfg.bitrate_model.base_fps:g}", "fps"),
                        f")<sup>{FPS_KF_CORRECTION_EXPONENT:.1f}</sup>, {FPS_KF_FACTOR_MIN:.1f}, {FPS_KF_FACTOR_MAX:.1f}),  "
                        f"W<sub>정적</sub> = {STATIC_SCREEN_RATIO_THRESHOLD:.2f} / max(r<sub>원본</sub>, "
                        f"{STATIC_SCREEN_RATIO_FLOOR:.2f}) (r<sub>원본</sub> &lt; "
                        f"{STATIC_SCREEN_RATIO_THRESHOLD:.2f}일 때, 아니면 1)",
                    ),
                    (
                        note_html(
                            p,
                            "과화질 인코딩은 원본 용량을 넘지 않도록 상한 적용, "
                            "키프레임 초과 영상은 목표 크기를 넘지 않도록 한 번 더 상한 적용(결정 33)",
                        ),
                    ),
                    ("ΔS = 현재 용량 − 예상 용량",),
                    (note_html(p, "+: 절약, −: 키프레임 인코딩 또는 코덱 역전에 따른 증가"),),
                ),
            ),
            "<ul>",
            "<li><b>오디오는 바뀌지 않습니다</b>: 비디오 비트레이트 조절은 영상 스트림에만 적용하고, "
            "오디오와 컨테이너 용량은 그대로 둡니다. 스트림 비트레이트가 비어 있는 <code>pcm_*</code> 무손실 오디오는 "
            "채널 수 × 샘플레이트 × 샘플당 비트로 오디오 비트레이트를 역산 차감해 비디오 비중을 과대 추정하지 않습니다.</li>",
            f"<li><b>인코더 크기 보정</b>: 같은 압축 성능 기준을 써도 인코더마다 실제 출력이 달라 "
            f"현재 <b>{html.escape(get_encode_codec_label(codec))}</b>에 <code>{size_factor:.2f}배</code>를 곱합니다. "
            "이 값은 목표 비트레이트와 최대 비트레이트에도 함께 적용됩니다.</li>",
            "<li><b>코덱 전환과 코덱 역전 반영</b>: <code>r<sub>원본</sub> &lt; 1.0</code>인 구형 코덱도 "
            "<code>C<sub>출력</sub> ÷ C<sub>원본</sub></code> 압축 향상분을 반영해 예상 용량을 계산하며, "
            "반대로 <code>AV1</code>을 <code>H.264</code>로 바꾸는 코덱 역전이 일어나면 용량 증가를 그대로 반영합니다.</li>",
            "<li><b>품질값 차이 반영</b>: 저화질 보호 프리셋 영상은 기준 품질값보다 높은 품질값으로 인코딩하므로 "
            "<code>2<sup>−ΔQ ÷ K<sub>유효</sub></sup></code> 계수로 용량을 다시 낮춥니다. "
            "화질 기준값 그대로 인코딩하면 ΔQ가 0이라 계수도 1입니다.</li>",
            f"<li><b>키프레임 인코딩 증가(-)</b>: 간격이 <b>{t.keyframe_interval_sec:.1f}초</b>를 넘으면 "
            f"1초 키프레임을 넣으며 용량이 소폭 늘어납니다. 고FPS 영상은 GOP 비중이 낮아 "
            f"<code>({cfg.bitrate_model.base_fps:g}/fps)<sup>{FPS_KF_CORRECTION_EXPONENT:.1f}</sup></code>로 과대 예측을 보정하고, "
            f"<code>r<sub>원본</sub> &lt; {STATIC_SCREEN_RATIO_THRESHOLD:.2f}</code>인 초저비트레이트 정적 화면은 "
            "정적 화면 가중치를 반영합니다.</li>",
            "<li><b>간격 계산의 상하한</b>: 키프레임 간격은 계산할 때 "
            f"{KF_CLAMP_MIN_SEC:.1f}초 이상 {KF_CLAMP_MAX_SEC:.1f}초 이하로 맞춰 극단값이 결과를 왜곡하지 않게 합니다.</li>",
            "<li><b>순 절약량</b>: 상단 요약 카드는 과화질 인코딩 절약(<code>+</code>)에서 키프레임 인코딩 증가분(<code>-</code>)을 "
            "뺀 실제 순 절약 용량을 보여줍니다. (표의 회색 수치는 원본 보존 행을 인코딩한다고 가정한 참고값입니다.)</li>",
            "</ul>",
            card_html(p, over_example),
        )
    )


def savings_html(p: ThemePalette, cfg: ClassifierConfig) -> str:
    """분당 절약과 절약 선별 기준 절 HTML 조립"""
    savings = cfg.savings
    vid = example_video(cfg)
    evaluation = VideoEvaluator.evaluate_video(vid, cfg)
    duration_min = vid.duration / 60.0
    potential = vid.vid_size_MB - evaluation.expected_after_mb
    playback_per_min = potential / duration_min
    encode_min = evaluation.estimated_encode_sec / 60.0
    encode_per_min = potential / encode_min if encode_min > 0 else 0.0
    is_encode_basis = savings.selection_basis == SAVINGS_BASIS_ENCODE
    basis_name = "예상 인코딩 시간 기준" if is_encode_basis else "재생 시간 기준"
    selected_per_min = encode_per_min if is_encode_basis else playback_per_min
    passes = potential >= savings.min_saved_mb and selected_per_min >= savings.min_mb_per_min
    verdict = "두 기준을 모두 넘으므로 인코딩 대상" if passes else "기준에 못 미쳐 원본 보존"
    exempt_line = (
        f"재생 시간 기준에서는 총 예상 절약량이 <b>{savings.exempt_saved_mb:.0f} MB 이상</b>이면 분당 절약이 낮아도 예외적으로 포함합니다. "
        "예상 인코딩 시간 기준에서는 이 예외를 적용하지 않습니다."
        if savings.exempt_saved_mb > 0
        else "현재 대용량 절약 예외 허용은 비활성화(0 MB)되어 있습니다."
    )
    example = (
        f"<b>계산 예시</b>: 3절 예시 영상({vid.vid_size_MB:,.1f} MB, {duration_min:g}분 4K 60fps)의 "
        f"판정 예상 용량이 {evaluation.expected_after_mb:,.1f} MB이면<br/>"
        f"S<sub>pot</sub> = {vid.vid_size_MB:,.1f} − {evaluation.expected_after_mb:,.1f} = {potential:,.1f} MB<br/>"
        f"재생 시간 1분당 절약 = {potential:,.1f} ÷ {duration_min:g} = <b>{playback_per_min:,.1f} MB/분</b><br/>"
        f"예상 인코딩 시간 1분당 절약 = {potential:,.1f} ÷ {encode_min:,.1f}분 = <b>{encode_per_min:,.1f} MB/분</b> "
        f"(예상 인코딩 시간 {encode_min:,.1f}분)<br/>"
        f"현재 선택은 <b>{basis_name}</b>이며 기준({savings.min_saved_mb:.1f} MB, {savings.min_mb_per_min:.1f} MB/분)과 "
        f"비교하면 {verdict}입니다."
    )
    return "".join(
        (
            "<a name=\"savings\"></a><h3>4. 분당 절약(MB/분), 재생 시간 기준과 예상 인코딩 시간 기준</h3>",
            callout_html(
                p,
                "<b>쉽게 말하면</b> 분당 절약은 <b>작업 1분당 얻는 용량</b>입니다. 예를 들어 작업에 1분을 들였더니 "
                "용량이 5 MB 줄었다면 분당 절약은 5 MB/분입니다. 인코딩에는 시간이 드니, 시간에 비해 얻는 용량이 "
                "적은 영상은 건너뜁니다. 작업 시간을 영상 길이로 잴지, 실제 인코딩 시간으로 잴지가 두 기준의 차이이며 "
                "설정에서 고를 수 있습니다.",
            ),
            formula_html(
                p,
                (
                    (
                        "재생 시간 기준 = ",
                        fraction_html(
                            p,
                            "예상 절약량(MB)",
                            fraction_html(p, "영상 재생 길이(초)", "60"),
                        ),
                    ),
                    (
                        "예상 인코딩 시간 기준 = ",
                        fraction_html(
                            p,
                            "예상 절약량(MB)",
                            fraction_html(p, "예상 인코딩 시간(초)", "60"),
                        ),
                    ),
                    (
                        "이론 절약 잠재량(S<sub>pot</sub>) = 현재 용량 − 예상 용량(3절)",
                        note_html(p, "키프레임 인코딩 증가분과 인코더 크기 보정까지 반영한 값"),
                    ),
                ),
            ),
            "<ul>",
            "<li><b>재생 시간 기준</b>(기본값): 작업 시간을 <b>영상 길이</b>로 봅니다. 인코딩 시간은 대체로 영상 길이에 "
            "비례해 늘어나므로 길이를 작업량의 기준으로 씁니다. 예를 들어 10분짜리 영상에서 50 MB가 줄어들면 "
            "분당 절약은 <code>+5.0 MB/분</code>입니다. 예외 허용 규칙도 이 기준에서만 적용합니다.</li>",
            "<li><b>예상 인코딩 시간 기준</b>: 작업 시간을 <b>예상 인코딩 시간</b>(해상도와 인코더 속도 반영)으로 봅니다. "
            "같은 영상이라도 인코딩이 오래 걸리면 분당 절약이 낮아지므로, 고해상도나 느린 인코더를 쓸수록 기준이 더 엄격하게 작동합니다.</li>",
            f"<li><b>절약 미달 제외</b>: 키프레임이 정상인 과화질 영상이라도 <code>S<sub>pot</sub> &lt; {savings.min_saved_mb:.1f} MB</code>이면 "
            "절약 효과가 작아 원본을 보존합니다.</li>",
            f"<li><b>분당 미달 제외</b>: 선택한 기준의 분당 절약이 <code>{savings.min_mb_per_min:.1f} MB/분</code> 미만이면 "
            f"절약이 적어 자동으로 건너뜁니다. ({exempt_line})</li>",
            "<li><b>키프레임 간격 초과 영상은 예외</b>: 구간 이동이 버벅이는 영상은 절약량과 무관하게 "
            "인코딩이 필요하므로 이 선별을 거치지 않고 대상에 포함됩니다.</li>",
            "</ul>",
            card_html(p, example),
        )
    )


def time_html(p: ThemePalette, cfg: ClassifierConfig) -> str:
    """예상 인코딩 시간 절 HTML 조립"""
    enc = cfg.encode
    codec_label = html.escape(get_encode_codec_label(enc.encode_codec))
    work = workload_ratio(EXAMPLE_WIDTH, EXAMPLE_HEIGHT, EXAMPLE_FPS)
    speed = max(enc.encode_speed_factor, 0.01)
    minutes = EXAMPLE_DURATION_MIN * work / speed
    example = (
        f"<b>계산 예시</b>: {EXAMPLE_WIDTH}×{EXAMPLE_HEIGHT}, {EXAMPLE_FPS:g}fps, {EXAMPLE_DURATION_MIN:g}분 영상<br/>"
        f"W<sub>ratio</sub> = {work:.2f}, 예상 시간 = {EXAMPLE_DURATION_MIN:g}분 × {work:.2f} ÷ {speed:.1f} "
        f"= <b>{minutes:,.1f}분</b>"
    )
    return "".join(
        (
            "<a name=\"time\"></a><h3>5. 예상 시간, 무엇에 대한 시간인가요?</h3>",
            callout_html(
                p,
                "<b>예상 시간은 폴더 분석 시간이 아니라, 실제 인코딩을 실행할 때 걸리는 예상 시간입니다.</b>",
            ),
            formula_html(
                p,
                (
                    (
                        "상대 작업량 배수(W<sub>ratio</sub>) = ",
                        fraction_html(
                            p,
                            "너비 × 높이 × fps",
                            f"{REFERENCE_ENCODE_WIDTH} × {REFERENCE_ENCODE_HEIGHT} × {REFERENCE_ENCODE_FPS:g}",
                        ),
                    ),
                    (
                        "예상 시간(초) = ",
                        fraction_html(
                            p,
                            "영상 재생 길이(초) × W<sub>ratio</sub> × D<sub>원본</sub> × P<sub>목표</sub>",
                            f"기준 배속({enc.encode_speed_factor:.1f}배속)",
                        ),
                    ),
                ),
            ),
            "<ul>",
            "<li><b>해석</b>: <code>1080p 30fps</code>를 작업량 <code>1.0배</code>로 두고, 화소 처리량(너비 × 높이 × fps)에 "
            "비례해 작업량이 늘어납니다. 이 값을 설정된 "
            f"<b>목표 코덱(<code>{codec_label}</code>) 기준 배속</b>(<code>{enc.encode_speed_factor:.1f}배속</code>)으로 "
            "나누어 절약 선별용 기준 시간을 산출합니다. 화면에 표시되는 예상 시간은 여기에 원본 디코딩 부하 계수"
            "(<code>D<sub>원본</sub></code>: AV1 <code>1.15</code>, ProRes/DNxHD <code>1.10</code> 등)를 곱하고, "
            f"저화질 프리셋 인코딩이면 경량 프리셋 계수(<code>P<sub>목표</sub> = {LOW_QUALITY_PRESET_SPEED_MULTIPLIER:.2f}</code>)도 곱합니다. "
            "이 두 계수는 미실측 추정치라 절약 선별에는 쓰지 않습니다. <b>배속</b>은 영상 길이 대비 인코딩이 얼마나 빠른지 나타내며, "
            f"예컨대 <code>2.0배속</code>이면 1080p 10분 H.264 영상 인코딩에 약 5분이 걸립니다.</li>",
            "<li><b>집계 기준</b>: 상단 <b>인코딩 예상 시간</b> 카드는 <b>실제 인코딩 대상 파일만</b> 대상으로, "
            "설정한 동시 인코딩 수(0이면 인코더와 코어 수로 정한 자동 값)만큼 겹쳐 실행하는 것으로 계산합니다. "
            "영상별 예상 시간을 빈 슬롯에 차례로 배정하므로 가장 긴 영상 하나가 전체 시간을 정할 수 있고, 품질값 정밀 결정 대상은 인코딩 전 측정 시간도 더합니다. "
            "테이블의 원본 보존 행에 회색으로 표시되는 시간은 &quot;이 파일을 인코딩한다고 가정한&quot; 참고 시간이며, "
            "행을 선택했을 때 하단 푸터 툴팁에서 <b>실제 인코딩 대상 기준 예상 시간</b>도 별도로 확인할 수 있습니다.</li>",
            "<li><b>어디까지나 어림값</b>: 컴퓨터 성능, 인코딩 설정에 따라 실제 시간은 달라집니다. "
            "설정의 배속 값을 본인 환경에서 실제로 걸린 시간에 맞춰 두면 정확도가 올라갑니다. "
            "고해상도에서는 화소 비례 식보다 실제 시간이 더 늘어날 수 있습니다.</li>",
            "</ul>",
            card_html(p, example),
        )
    )

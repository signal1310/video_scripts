"""정책 측정 도구의 나머지 하위 명령(gop, tenbit, level, scale, decode, constants, baseline)

- `measure_policy`의 `Tool`, 캐시, 지표 명령을 그대로 쓰고 인코딩마다 같은 캐시 키 규칙을 지킴
- 제품 인자는 `build_sample_ffmpeg_args`가 만들고, 변형은 그 목록의 영상 옵션만 덮어씀
- K와 크기 비율은 `src/core/quality_probe.py`의 함수로만 계산하고 다시 구현하지 않음
"""

from __future__ import annotations

import re
import statistics
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from scripts.frame_analysis_common import ClipFacts
from scripts.measure_policy import (
    BASE_VARIANT_NAME,
    QUALITY_GRID,
    LazyClip,
    Tool,
    Variant,
    cached_measure,
    cached_row,
    measure_curve_point,
    run_curve,
    run_noop,
    run_summary,
)
from scripts.policy_alloc import clip_selection, summary_selection
from scripts.policy_metrics import SEGMENT_SEC, max_keyframe_gap, parse_md5_line, parse_packet_times
from scripts.policy_reference import map_selector, primary_video_index

from src.core.config import ClassifierConfig
from src.core.encode.encode_plan import (
    CPU_TEN_BIT_PIXEL_FORMAT,
    DEFAULT_PIXEL_FORMAT,
    NVENC_TEN_BIT_PIXEL_FORMAT,
)
from src.core.encoder_specs import get_encode_codec_family, get_encoder_spec, resolve_level_cap_kbps
from src.core.evaluation.quality_metrics import calc_optimal_pair, resolve_quality_zone
from src.core.evaluation.size_estimator import (
    calc_keyframe_increase_ratio,
    estimate_after_size_mb,
    estimate_video_stream_mb,
)
from src.core.models import QualityZone, VideoProps
from src.core.quality_probe import fit_quality_slope_k, median_size_ratio
from src.core.quality_target import (
    ENCODER_QUALITY_MAPPINGS,
    corrected_target_kbps,
    general_maxrate_kbps,
)
from src.core.resolution_tiers import (
    RESOLUTION_TIER_BY_KEY,
    build_output_scale_expression,
    calc_scaled_dimensions,
    continuous_dimensions,
)

BASELINE_QUALITY: float = 22.0
BYTES_PER_KBPS: float = 1000.0 / 8.0
MB_BYTES: float = 1024.0 * 1024.0
GOP_SECONDS: tuple[float, ...] = (1.0, 2.0)
TENBIT_DEPTHS: tuple[str, ...] = ("8bit", "10bit")
EIGHT_BIT_PIXEL_FORMAT: str = DEFAULT_PIXEL_FORMAT
LEVEL_MAXRATES_KBPS: tuple[int, ...] = (60_000, 80_000, 120_000)
SCALER_ALGORITHMS: tuple[str, ...] = ("bicubic", "lanczos", "spline")
ACCURATE_RND_SUFFIX: str = "+accurate_rnd"
SCALE_TIER_KEY: str = "1080p"
# - constants 행에서 다시 맞추지 않고 기존 상수/모델 값을 그대로 옮긴 열의 출처 표시
MAPPING_SOURCE_EXISTING: str = "existing-mapping"
KEYFRAME_SOURCE_MODEL: str = "model-value"
EXTRADATA_LINE_RE: re.Pattern[str] = re.compile(r"^[0-9a-f]{8}: (.{0,39})")
# - 디코더 일치 명령: 10비트 표본의 하위 비트 차이가 8비트로 깎이지 않도록 양쪽을 yuv420p10le로 맞춤
DECODE_PIXEL_FORMAT: str = "yuv420p10le"
HVC_CONFIG_VERSION: int = 1
HVC_TIER_BIT_SHIFT: int = 5
HVC_CONFIG_HEADER_HEX: int = 4
TIER_NAMES: dict[int, str] = {0: "main", 1: "high"}
# - 결과 행의 곡선 키. tenbit, level, scale, baseline은 여기에 열을 더함
CURVE_KEYS: tuple[str, ...] = (
    "clip",
    "encoder",
    "variant",
    "quality",
    "kbps",
    "vmaf",
    "neg",
    "vmaf_low5",
    "xpsnr_y",
    "ssim",
    "cambi",
    "encode_sec",
    "exit_code",
    "stderr_tail",
)
CLIP_FIRST_INDEX: int = 200


@dataclass(frozen=True, slots=True)
class VariantRow:
    """변형 하나와 그 변형이 결과 행에 남기는 설명 열"""

    variant: Variant
    output_size: tuple[int, int] | None = None
    scaler: str | None = None
    maxrate_rule: str | None = None
    gop_sec: float | None = None


def gop_frames(fps: float, seconds: float) -> int:
    """키프레임 간격(초)에 대응하는 프레임 수(최소 1)"""
    return max(1, round(fps * seconds))


def format_level_idc(codec: str | None, level_idc: int | None) -> str | None:
    """ffprobe 레벨 식별자(HEVC 153, H.264 51)를 5.1, 6.2 표기로 바꿈"""
    if level_idc is None or level_idc <= 0:
        return None
    if codec == "hevc":
        return f"{level_idc // 30}.{(level_idc % 30) // 3}"
    return f"{level_idc // 10}.{level_idc % 10}"


def clip_holder(tool: Tool, path: Path, index: int) -> LazyClip:
    """캐시 적중 시 클립 로드와 기준 구간 생성을 미루는 홀더"""
    return LazyClip(tool, path, CLIP_FIRST_INDEX + index)


def config_for(encoder: str) -> ClassifierConfig:
    """목표 인코더를 바꾼 판정 설정(예상 용량 계산용)"""
    config = ClassifierConfig()
    return replace(config, encode=replace(config.encode, encode_codec=encoder))


def rounded(value: float | None) -> float | None:
    """값이 있으면 소수 셋째 자리로 반올림"""
    return None if value is None else round(value, 3)


def median_or_none(values: Sequence[float]) -> float | None:
    """값 목록의 중앙값(빈 목록은 None)"""
    return statistics.median(values) if values else None


def curve_row(row: dict[str, Any], **extras: Any) -> dict[str, Any]:
    """곡선 행에서 곡선 키만 남기고 추가 열을 붙임"""
    return {**{key: row.get(key) for key in CURVE_KEYS}, **extras}


def measured_bytes(row: dict[str, Any], duration_sec: float) -> int:
    """행의 kbps를 같은 구간 길이의 바이트로 되돌림(패킷 합 기준)"""
    kbps = row.get("kbps")
    if not isinstance(kbps, (int, float)) or kbps <= 0 or duration_sec <= 0:
        return 0
    return round(float(kbps) * duration_sec * BYTES_PER_KBPS)


def measure_once(
    tool: Tool,
    clip: LazyClip,
    path: Path,
    encoder: str,
    variant: Variant,
    quality: float,
    *,
    purpose: str,
    extra: Callable[[Path], dict[str, Any]] | None = None,
    ten_bit: bool | None = None,
) -> dict[str, Any] | None:
    """캐시에 없으면 한 점을 재고, 시간 예산이 없으면 None(멈춤 표시)"""
    key = tool.key(path, encoder, quality, variant.options, purpose)
    mtime_ns = path.stat().st_mtime_ns
    if cached_row(tool.env.cache, key, mtime_ns) is None and tool.exhausted():
        tool.stopped = True
        return None
    start_sec, duration_sec = clip.segment()
    return cached_measure(
        tool.env.cache,
        key,
        lambda: measure_curve_point(
            tool,
            clip.facts(),
            encoder,
            variant,
            quality,
            clip.reference(),
            start_sec=start_sec,
            duration_sec=duration_sec,
            extra=extra,
            ten_bit=ten_bit,
        ),
        mtime_ns=mtime_ns,
    )


def probe_entries(tool: Tool, path: Path, entries: str, *, show_data: bool = False) -> str:
    """ffprobe `-show_entries` 출력(실패하면 빈 문자열)"""
    args = [
        tool.env.ffprobe,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        entries,
    ]
    if show_data:
        args.append("-show_data")
    args += ["-of", "default=nw=1:nk=1", str(path)]
    result = tool.run(args)
    return result.stdout if result.returncode == 0 else ""


def probe_level(tool: Tool, path: Path) -> str | None:
    """출력 파일의 코딩 레벨 표기(HEVC 153 -> 5.1)"""
    lines = [line.strip() for line in probe_entries(tool, path, "stream=codec_name,level").splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    try:
        return format_level_idc(lines[0], int(lines[1]))
    except ValueError:
        return None


def probe_tier(tool: Tool, path: Path) -> str | None:
    """HEVC hvcC 구성의 general_tier_flag를 main/high 이름으로 반환

    - `trace_headers` 추적 로그는 30만 자가 넘어 실행기가 보관하는 꼬리에서 잘리므로 쓰지 않음
    - ffprobe `stream=extradata -show_data`의 16진 덤프는 hvcC(1바이트 버전 + 1바이트 profile/tier)로 시작
    """
    lines = probe_entries(tool, path, "stream=extradata", show_data=True).splitlines()
    digits: list[str] = []
    for line in lines:
        match = EXTRADATA_LINE_RE.match(line.strip())
        if match is not None:
            digits.extend(re.findall(r"[0-9a-f]{4}", match.group(1)))
        if len("".join(digits)) >= HVC_CONFIG_HEADER_HEX:
            break
    header_hex = "".join(digits)[:HVC_CONFIG_HEADER_HEX]
    if len(header_hex) != HVC_CONFIG_HEADER_HEX:
        return None
    header = bytes.fromhex(header_hex)
    if header[0] != HVC_CONFIG_VERSION:
        return None
    return TIER_NAMES[(header[1] >> HVC_TIER_BIT_SHIFT) & 1]


def probe_keyframe_gap(tool: Tool, path: Path) -> float | None:
    """출력 파일의 키프레임 시각 사이 최대 간격(초)"""
    result = tool.run(
        [
            tool.env.ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "packet=pts_time,flags",
            "-of",
            "csv=p=0",
            str(path),
        ]
    )
    if result.returncode != 0:
        return None
    return max_keyframe_gap(parse_packet_times(result.stdout))


def gop_variants(fps: float) -> list[VariantRow]:
    """`-g`를 1초와 2초 프레임 수로 바꾼 변형(gop 측정)"""
    return [
        VariantRow(
            Variant(f"{seconds:g}s", (("-g", str(gop_frames(fps, seconds))),)),
            gop_sec=seconds,
        )
        for seconds in GOP_SECONDS
    ]


def gop_columns(tool: Tool, out_path: Path) -> dict[str, Any]:
    """결과 파일의 키프레임 시각 사이 최대 간격 열"""
    return {"max_keyframe_gap_sec": probe_keyframe_gap(tool, out_path)}


def run_gop(tool: Tool, *, encoder: str, clips: Sequence[Path]) -> list[dict[str, Any]]:
    """`-g`를 1초/2초 프레임 수로 바꾼 크기와 최대 키프레임 간격(gop 측정)"""
    records: list[dict[str, Any]] = []
    for index, path in enumerate(clips):
        clip = clip_holder(tool, path, index)
        for row in gop_variants(clip.facts().props.fps):
            point = measure_once(
                tool,
                clip,
                path,
                encoder,
                row.variant,
                BASELINE_QUALITY,
                purpose="gop",
                extra=lambda out: gop_columns(tool, out),
            )
            if point is None:
                return records
            records.append(
                curve_row(
                    point,
                    gop_sec=row.gop_sec,
                    max_keyframe_gap_sec=point.get("max_keyframe_gap_sec"),
                )
            )
    return records


def tenbit_pixel_format(encoder: str, ten_bit: bool) -> str:
    """인코더 계열에 맞는 8비트/10비트 픽셀 형식"""
    if not ten_bit:
        return EIGHT_BIT_PIXEL_FORMAT
    return NVENC_TEN_BIT_PIXEL_FORMAT if encoder.endswith("_nvenc") else CPU_TEN_BIT_PIXEL_FORMAT


def tenbit_variants(encoder: str) -> list[VariantRow]:
    """8비트 원본을 8비트/10비트로 인코딩하는 변형(tenbit 측정)

    - 10비트는 픽셀 형식을 바꾸고, 인코더 정의에 10비트 프로필이 있을 때만 `-profile`도 덮어씀
    """
    spec = get_encoder_spec(encoder)
    profile = spec.ten_bit_profile if spec is not None else None
    variants: list[VariantRow] = []
    for depth in TENBIT_DEPTHS:
        options: list[tuple[str, str]] = [("-pix_fmt", tenbit_pixel_format(encoder, depth == "10bit"))]
        if depth == "10bit" and profile is not None:
            options.append(("-profile", profile))
        variants.append(VariantRow(Variant(depth, tuple(sorted(options)))))
    return variants


def run_tenbit(tool: Tool, *, encoder: str, clips: Sequence[Path]) -> list[dict[str, Any]]:
    """8비트 원본의 8비트/10비트 곡선(지표 비교는 양쪽 10비트 정밀도, tenbit 측정)"""
    records: list[dict[str, Any]] = []
    for index, path in enumerate(clips):
        clip = clip_holder(tool, path, index)
        for row in tenbit_variants(encoder):
            for quality in QUALITY_GRID:
                point = measure_once(
                    tool, clip, path, encoder, row.variant, quality, purpose="tenbit", ten_bit=True
                )
                if point is None:
                    return records
                records.append(curve_row(point, pix_fmt=dict(row.variant.options)["-pix_fmt"]))
    return records


def level_variants() -> list[VariantRow]:
    """현행(제품 `-level:v auto`)과 `-maxrate` 60M/80M/120M(level 측정)"""
    variants = [VariantRow(Variant("current", ()), maxrate_rule="current")]
    variants.extend(
        VariantRow(Variant(f"{maxrate // 1000:d}M", (("-maxrate", f"{maxrate}k"),)), maxrate_rule="maxrate")
        for maxrate in LEVEL_MAXRATES_KBPS
    )
    return variants


def average_over_maxrate(kbps: Any, maxrate_kbps: int | None) -> float | None:
    """평균 비트레이트가 지정 최대 비트레이트의 몇 배인지(현행은 상한이 없어 None)"""
    if maxrate_kbps is None or not isinstance(kbps, (int, float)):
        return None
    return round(float(kbps) / maxrate_kbps, 3)


def level_columns(tool: Tool, out_path: Path) -> dict[str, Any]:
    """결과 파일의 코딩 레벨과 티어 열"""
    return {"level": probe_level(tool, out_path), "tier": probe_tier(tool, out_path)}


def run_level(tool: Tool, *, encoder: str, clips: Sequence[Path]) -> list[dict[str, Any]]:
    """현행과 `-maxrate` 3안의 크기, 지표, 코딩 레벨과 티어(level 측정)"""
    records: list[dict[str, Any]] = []
    for index, path in enumerate(clips):
        clip = clip_holder(tool, path, index)
        for row in level_variants():
            options = dict(row.variant.options)
            maxrate_kbps = int(options["-maxrate"].removesuffix("k")) if "-maxrate" in options else None
            point = measure_once(
                tool,
                clip,
                path,
                encoder,
                row.variant,
                BASELINE_QUALITY,
                purpose="level",
                extra=lambda out: level_columns(tool, out),
            )
            if point is None:
                return records
            records.append(
                curve_row(
                    point,
                    maxrate_kbps=maxrate_kbps,
                    # - 실패한 점(크기 0, 기준 구간 없음)은 extra 콜백을 부르지 않아 열이 없으므로 그대로 None으로 남김
                    level=point.get("level"),
                    tier=point.get("tier"),
                    avg_over_maxrate=average_over_maxrate(point.get("kbps"), maxrate_kbps),
                )
            )
    return records




def decode_args(tool: Tool, path: Path, *, hardware: bool, video_index: int | None = None) -> list[str]:
    """한 구간을 디코딩해 원본 화소 MD5를 내는 FFmpeg 인자(하드웨어 자동 디코딩 여부)

    - `video_index`는 커버 아트를 제외한 주 영상 스트림 인덱스(제품과 같은 스트림을 디코딩)
    """
    start_sec, duration_sec = tool.segment(path)
    args = [tool.env.ffmpeg, "-hide_banner", "-nostdin", "-v", "error"]
    if hardware:
        args += ["-hwaccel", "auto"]
    args += [
        "-ss",
        f"{start_sec:.3f}",
        "-i",
        str(path),
        "-t",
        f"{duration_sec:.3f}",
        "-map",
        map_selector(video_index),
        "-c:v",
        "rawvideo",
        "-pix_fmt",
        DECODE_PIXEL_FORMAT,
        "-f",
        "md5",
        "-",
    ]
    return args


def decode_once(
    tool: Tool, path: Path, *, hardware: bool, video_index: int | None = None
) -> tuple[str | None, float]:
    """한 번 디코딩해 화소 MD5와 소요 시간을 잼(실패하면 MD5는 None)"""
    result = tool.run(decode_args(tool, path, hardware=hardware, video_index=video_index))
    digest = parse_md5_line(result.stdout) if result.returncode == 0 else None
    return digest, round(result.seconds, 2)


def run_decode(tool: Tool, *, clips: Sequence[Path]) -> list[dict[str, Any]]:
    """하드웨어 자동 디코딩과 CPU 디코딩의 화소 MD5 일치와 시간(decode 측정)

    - 다른 모드와 같이 디코딩을 시작하기 전에 시간 예산을 보고, 다 쓰면 `stopped`만 세움
    - MD5가 없는 쪽(하드웨어 미지원 등)은 실패이고, 두 MD5가 모두 있을 때만 일치 여부를 판단함
    - 주 영상 스트림 인덱스는 클립 정보를 로드해 정함(커버 아트가 앞에 있어도 실제 영상을 씀)
    """
    records: list[dict[str, Any]] = []
    for index, path in enumerate(clips):
        if tool.exhausted():
            tool.stopped = True
            return records
        video_index = primary_video_index(tool.load(path, CLIP_FIRST_INDEX + index))
        hw_md5, hw_sec = decode_once(tool, path, hardware=True, video_index=video_index)
        if tool.exhausted():
            tool.stopped = True
            return records
        sw_md5, sw_sec = decode_once(tool, path, hardware=False, video_index=video_index)
        equal = None if hw_md5 is None or sw_md5 is None else hw_md5 == sw_md5
        records.append(
            {
                "clip": path.stem,
                "hw_md5": hw_md5,
                "sw_md5": sw_md5,
                "equal": equal,
                "hw_sec": hw_sec,
                "sw_sec": sw_sec,
            }
        )
    return records


def scale_expression(width: int, height: int, scaler: str) -> str:
    """보간 이름(또는 `이름+accurate_rnd`)으로 만든 scale 필터 식"""
    algorithm, _, suffix = scaler.partition("+")
    expression = build_output_scale_expression(width, height, algorithm)
    return f"{expression}+{suffix}" if suffix else expression


def scale_variants(facts: ClipFacts, config: ClassifierConfig, encoder: str) -> list[VariantRow]:
    """스케일러, accurate_rnd, 연속 배율 대 fit_tier, 최대 비트레이트 3안(scale 측정)"""
    tier = RESOLUTION_TIER_BY_KEY[SCALE_TIER_KEY]
    fit_size = calc_scaled_dimensions(facts.props.width, facts.props.height, tier)
    rows: list[VariantRow] = [
        VariantRow(
            Variant(f"scale_{scaler}", (("-filter", scale_expression(fit_size[0], fit_size[1], scaler)),)),
            output_size=fit_size,
            scaler=scaler,
            maxrate_rule="current",
        )
        for scaler in SCALER_ALGORITHMS
    ]
    accurate = f"{SCALER_ALGORITHMS[0]}{ACCURATE_RND_SUFFIX}"
    rows.append(
        VariantRow(
            Variant(f"scale_{accurate}", (("-filter", scale_expression(fit_size[0], fit_size[1], accurate)),)),
            output_size=fit_size,
            scaler=accurate,
            maxrate_rule="current",
        )
    )
    continuous = continuous_dimensions(
        facts.props.width,
        facts.props.height,
        source_ratio_of(facts, config),
        config.thresholds.low_bitrate_ratio,
        config.bitrate_model.area_scaling_exponent,
    )
    if continuous is not None and continuous != fit_size:
        rows.append(
            VariantRow(
                Variant(
                    "continuous",
                    (("-filter", scale_expression(continuous[0], continuous[1], SCALER_ALGORITHMS[0])),),
                ),
                output_size=continuous,
                scaler=SCALER_ALGORITHMS[0],
                maxrate_rule="current",
            )
        )
    for rule, maxrate in maxrate_rules(facts, config, encoder).items():
        rows.append(
            VariantRow(
                Variant(
                    f"maxrate_{rule}",
                    (
                        ("-filter", scale_expression(fit_size[0], fit_size[1], SCALER_ALGORITHMS[0])),
                        ("-maxrate", f"{maxrate}k"),
                    ),
                ),
                output_size=fit_size,
                scaler=SCALER_ALGORITHMS[0],
                maxrate_rule=rule,
            )
        )
    return rows


def source_ratio_of(facts: ClipFacts, config: ClassifierConfig) -> float:
    """원본 해상도 기준 비트레이트 비율(r_src)"""
    source_kbps, _target_kbps = calc_optimal_pair(facts.props, config)
    return facts.props.vid_kbps / source_kbps if source_kbps > 0 else 0.0


def output_props(facts: ClipFacts, output_size: tuple[int, int]) -> VideoProps:
    """출력 해상도로 바꾼 클립 속성(제품이 축소 후 화면 크기로 목표를 계산하는 것과 같은 입력)"""
    return replace(facts.props, width=output_size[0], height=output_size[1])


def maxrate_rules(facts: ClipFacts, config: ClassifierConfig, encoder: str) -> dict[str, int]:
    """최대 비트레이트 3안(현행 규격 상한, 규격 상한만, 일반화 식만) kbps

    - 제품(`downscale_resolver`)과 같이 출력 해상도 속성으로 최적 비트레이트 쌍을 계산
    """
    tier = RESOLUTION_TIER_BY_KEY[SCALE_TIER_KEY]
    fit_size = calc_scaled_dimensions(facts.props.width, facts.props.height, tier)
    _source_kbps, target_kbps = calc_optimal_pair(output_props(facts, fit_size), config)
    corrected = corrected_target_kbps(float(target_kbps), encoder)
    return {
        "current": general_maxrate_kbps(corrected, tier.max_bitrate_kbps),
        "tier": tier.max_bitrate_kbps,
        "formula": general_maxrate_kbps(corrected, None),
    }


def run_scale(tool: Tool, *, encoder: str, clips: Sequence[Path]) -> list[dict[str, Any]]:
    """축소 변형의 곡선 한 점과 출력 크기, 스케일러, 최대 비트레이트 규칙(scale 측정)"""
    records: list[dict[str, Any]] = []
    for index, path in enumerate(clips):
        clip = clip_holder(tool, path, index)
        for row in scale_variants(clip.facts(), config_for(encoder), encoder):
            point = measure_once(tool, clip, path, encoder, row.variant, BASELINE_QUALITY, purpose="scale")
            if point is None:
                return records
            records.append(
                curve_row(
                    point,
                    output_size=list(row.output_size) if row.output_size is not None else None,
                    scaler=row.scaler,
                    maxrate_rule=row.maxrate_rule,
                )
            )
    return records



def predicted_segment_mb(
    facts: ClipFacts,
    config: ClassifierConfig,
    encoder: str | None,
    *,
    quality: float = BASELINE_QUALITY,
    duration_sec: float = SEGMENT_SEC,
) -> float:
    """제품 용량 모델이 예측하는 한 구간의 영상 스트림 용량(MB)

    - 판정 엔진(`evaluator.py` 167~183행)과 같은 입력을 넘김: 화질 구간이 과화질이면 원본 크기 상한,
      NVENC 자동 레벨 상한(`resolve_level_cap_kbps`)과 인코더 크기 보정(`encoder`)
    - `encoder`를 주면 그 인코더의 크기 보정 계수를 넣고, None이면 보정 없이 예측
    - `quality`는 그 행의 품질값, `duration_sec`은 실제 잰 구간 길이: 둘 다 넘겨야 다른 품질값 행과
      짧은 클립의 실제 구간에 맞는 예상이 나옴
    - 모델 함수는 `estimate_after_size_mb`만 쓰고 다시 구현하지 않음
    """
    if facts.props.duration <= 0:
        return 0.0
    source_kbps, target_kbps = calc_optimal_pair(facts.props, config)
    source_ratio = facts.props.vid_kbps / source_kbps if source_kbps > 0 else 0.0
    target_ratio = facts.props.vid_kbps / target_kbps if target_kbps > 0 else 0.0
    source_weight = config.get_codec_weight(facts.props.codec)
    target_weight = config.get_codec_weight(get_encode_codec_family(config.encode.encode_codec))
    zone = resolve_quality_zone(
        source_ratio,
        target_ratio,
        config.thresholds,
        source_weight=source_weight,
        target_weight=target_weight,
        is_10bit=facts.props.is_10bit,
        is_hdr=facts.props.is_hdr,
    )
    stream_mb = estimate_video_stream_mb(facts.props)
    other_mb = facts.props.vid_size_MB - stream_mb
    after_mb = estimate_after_size_mb(
        facts.props,
        target_ratio,
        config.thresholds.keyframe_1s_increase_rate,
        cap_at_original=zone == QualityZone.OVER,
        source_ratio=source_ratio,
        codec_weight_ratio=target_weight / source_weight if source_weight > 0 else 1.0,
        base_fps=config.bitrate_model.base_fps,
        max_video_kbps=resolve_level_cap_kbps(
            config.encode.encode_codec,
            facts.props.width,
            facts.props.height,
            facts.props.fps,
        ),
        output_delta_cq=quality - config.encode.baseline_cq,
        encoder=encoder,
    )
    return max(0.0, after_mb - other_mb) * duration_sec / facts.props.duration


def keyframe_increase(facts: ClipFacts, config: ClassifierConfig) -> float | None:
    """제품 용량 모델의 1초 키프레임 증가율(모델 함수로만 계산)"""
    source_kbps, _target_kbps = calc_optimal_pair(facts.props, config)
    source_ratio = facts.props.vid_kbps / source_kbps if source_kbps > 0 else None
    return calc_keyframe_increase_ratio(
        facts.props.keyframe_interval,
        config.thresholds.keyframe_1s_increase_rate,
        fps=facts.props.fps,
        base_fps=config.bitrate_model.base_fps,
        source_ratio=source_ratio,
    )


def current_point(
    tool: Tool,
    clip: LazyClip,
    path: Path,
    encoder: str,
    quality: float,
    *,
    purpose: str,
    variant: Variant | None = None,
) -> dict[str, Any] | None:
    """현행 인자 한 점(constants, baseline용)

    - `variant`를 주면 그 변형 인자로 잼(`--variant` 후보를 재는 constants)
    """
    return measure_once(
        tool,
        clip,
        path,
        encoder,
        variant if variant is not None else Variant(BASE_VARIANT_NAME, ()),
        quality,
        purpose=purpose,
    )


def constants_variant(variants: Sequence[Variant]) -> Variant:
    """`constants`가 잴 변형(넘어온 후보 중 첫 옵션 변형, 없으면 현행 인자)"""
    for variant in variants:
        if variant.options:
            return variant
    return Variant(BASE_VARIANT_NAME, ())


def run_constants(
    tool: Tool,
    *,
    encoder: str,
    clips: Sequence[Path],
    variants: Sequence[Variant] = (),
    qualities: Sequence[float] = QUALITY_GRID,
) -> list[dict[str, Any]]:
    """측정 변형의 K, 크기 계수와 기존 상수(매핑, 키프레임 증가율)(constants 측정)

    - `variants` 후보가 있으면 그 변형 인자로 재고, 없으면 제품 인자 그대로 잼
    - K와 크기 계수는 `fit_quality_slope_k`, `median_size_ratio`로만 계산
    - 매핑은 `ENCODER_QUALITY_MAPPINGS` 값, 키프레임 증가율은 제품 용량 모델 값이라 다시 맞추지 않고
      `mapping_source`, `keyframe_increase_source`로 출처를 남김
    - 표본마다 크기가 달라 K, 키프레임 증가율은 표본별 값의 중앙값을 씀
    """
    config = config_for(encoder)
    variant = constants_variant(variants)
    slopes: list[float] = []
    actual_bytes: list[float] = []
    predicted_bytes: list[float] = []
    increases: list[float] = []
    residuals: list[dict[str, Any]] = []
    labels: list[str] = []
    mapping = ENCODER_QUALITY_MAPPINGS.get(encoder)
    for index, path in enumerate(clips):
        clip = clip_holder(tool, path, index)
        facts = clip.facts()
        labels.append(facts.label)
        duration_sec = clip.segment()[1]
        points: list[tuple[float, float]] = []
        actual = 0.0
        for quality in qualities:
            point = current_point(tool, clip, path, encoder, quality, purpose="curve", variant=variant)
            if point is None:
                return []
            size = measured_bytes(point, duration_sec)
            if size > 0:
                points.append((quality, float(size)))
            if quality == BASELINE_QUALITY:
                actual = float(size)
        slope = fit_quality_slope_k(points)
        if slope is not None:
            slopes.append(slope)
        # - 크기 계수는 잰 q22 크기와 비교하므로 예상도 q22와 그 클립의 실제 구간 길이로 계산
        predicted = predicted_segment_mb(facts, config, None, quality=BASELINE_QUALITY, duration_sec=duration_sec)
        if actual > 0 and predicted > 0:
            actual_bytes.append(actual)
            predicted_bytes.append(predicted * MB_BYTES)
        increase = keyframe_increase(facts, config)
        if increase is not None:
            increases.append(increase)
        residuals.append(
            {
                "clip": facts.label,
                "actual_mb": round(actual / MB_BYTES, 3) if actual > 0 else None,
                "predicted_mb": round(predicted, 3) if predicted > 0 else None,
                "k": rounded(slope),
            }
        )
    return [
        {
            "encoder": encoder,
            "measured_variant": variant.name,
            "k": rounded(median_or_none(slopes)),
            "mapping": None if mapping is None else {"slope": mapping[0], "offset": mapping[1]},
            "mapping_source": MAPPING_SOURCE_EXISTING if mapping is not None else None,
            "size_factor": rounded(median_size_ratio(actual_bytes, predicted_bytes)),
            "keyframe_increase": rounded(median_or_none(increases)),
            "keyframe_increase_source": KEYFRAME_SOURCE_MODEL if increases else None,
            "clips": sorted(labels),
            "residuals": residuals,
        }
    ]


def run_baseline(
    tool: Tool,
    *,
    encoder: str,
    clips: Sequence[Path],
    qualities: Sequence[float] = QUALITY_GRID,
) -> list[dict[str, Any]]:
    """현행 인자의 전 표본 곡선과 예상 용량 오차(baseline 측정)"""
    config = config_for(encoder)
    records: list[dict[str, Any]] = []
    for index, path in enumerate(clips):
        clip = clip_holder(tool, path, index)
        facts = clip.facts()
        duration_sec = clip.segment()[1]
        for quality in qualities:
            point = current_point(tool, clip, path, encoder, quality, purpose="curve")
            if point is None:
                return records
            actual_mb = measured_bytes(point, duration_sec) / MB_BYTES
            # - 그 행의 품질값과 실제 구간 길이로 예상해 q22 6초 값과 비교하는 오류를 없앰
            expected_mb = predicted_segment_mb(facts, config, encoder, quality=quality, duration_sec=duration_sec)
            records.append(
                curve_row(
                    point,
                    expected_mb=round(expected_mb, 3) if expected_mb > 0 else None,
                    actual_mb=round(actual_mb, 3) if actual_mb > 0 else None,
                    ratio=(
                        round(actual_mb / expected_mb, 3)
                        if actual_mb > 0 and expected_mb > 0
                        else None
                    ),
                )
            )
    return records



def dispatch(
    tool: Tool,
    *,
    command: str,
    encoder: str,
    variants: Sequence[Variant],
    clip_prefixes: Sequence[str],
    set_name: str,
    qualities: Sequence[float] | None = None,
) -> list[dict[str, Any]]:
    """하위 명령 하나를 실행해 결과 행 목록을 돌려줌(명령 표)

    - 접두사가 있으면 그 접두사로, 없으면 `--set` 배정 표본으로 클립을 고름
    - 변형을 받는 명령(noop, curve, summary, constants)만 `variants`를 쓰고 나머지는 명령별 변형을 만듬
    - `qualities`는 baseline만 씀. 나머지 명령의 품질 집합은 판정 규칙이 고정함
    """
    if command == "summary":
        try:
            tune, tune_allocated = summary_selection(tool.env, clip_prefixes)
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return []
        holdout = clip_selection(tool.env, "holdout", ())
        return run_summary(
            tool,
            encoder=encoder,
            variants=variants,
            clips_tune=tune,
            clips_holdout=holdout,
            tune_allocated=tune_allocated,
        )
    clips = clip_selection(tool.env, set_name, clip_prefixes)
    if command == "noop":
        return run_noop(tool, encoder=encoder, variants=variants, clips=clips)
    if command == "curve":
        return run_curve(tool, encoder=encoder, variants=variants, clips=clips)
    if command == "gop":
        return run_gop(tool, encoder=encoder, clips=clips)
    if command == "tenbit":
        return run_tenbit(tool, encoder=encoder, clips=clips)
    if command == "level":
        return run_level(tool, encoder=encoder, clips=clips)
    if command == "scale":
        return run_scale(tool, encoder=encoder, clips=clips)
    if command == "decode":
        return run_decode(tool, clips=clips)
    if command == "constants":
        return run_constants(tool, encoder=encoder, clips=clips, variants=variants)
    return run_baseline(
        tool, encoder=encoder, clips=clips, qualities=QUALITY_GRID if qualities is None else qualities
    )


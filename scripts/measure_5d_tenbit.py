"""10-bit SDR 유지/폐기 판단용 사전 실측(5d-1)

- 10비트 SDR 원본 하나에서 8비트/10비트 x 원본/720p 축소를 같은 조건으로 비교
- 기준 영상은 10비트 화질 모델(`vmaf_v0.6.1neg`)로 재므로 8비트 8비트 모델 VMAF도 함께 남김
- H.264 인코더의 10비트 수용 여부와 형식 협상 줄을 남기고, 밴딩 확인용 PNG 이름만 남김
- 클립 폴더는 인자로만 받아 읽기만 하며 출력은 `--out-dir`(기본 시스템 임시 폴더) 아래에만 씀
- 측정이 끝난 출력 폴더의 `tenbit.json`은 `--summary <요약.json>`으로 따로 모을 수 있음
- 사용 예(경로는 모두 인자로 받음):
  python -I -X utf8 scripts/measure_5d_tenbit.py --clips-dir <클립 폴더>
  python -I -X utf8 scripts/measure_5d_tenbit.py --summary <크기 분석 output 폴더>/summary.json
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.frame_analysis_common import (  # noqa: E402
    CACHE_NAME,
    ClipFacts,
    Env,
    MetricValue,
    read_metric_log,
)
from scripts.measure_5d_quality import (  # noqa: E402
    BYTES_PER_MB,
    ENCODER,
    FAILURE_TAIL_CHARS,
    SEGMENT_SEC,
    SEGMENT_START_SEC,
    TENBIT_ALT_ENCODERS,
    TENBIT_CLIP,
    TENBIT_PROFILE,
    TENBIT_QUALITIES,
    build_variant_args,
    cached_row,
    drop_overwrite_flags,
    probe_video,
    restore_output_option_args,
    run_capture,
)

from src.core.quality_probe import (  # noqa: E402
    LOG_NAME_SSIM,
    LOG_NAME_VMAF,
    METRIC_SSIM,
    METRIC_VMAF,
    build_segment_metric_filter,
)

TENBIT_DEPTHS: tuple[str, ...] = ("8bit", "10bit")
TENBIT_SCALES: tuple[str, ...] = ("source", "720p")
TENBIT_SCALE_SIZE: tuple[int, int] = (1280, 720)
NEGOTIATION_RESULT_MARKERS: tuple[str, ...] = ("returncode=", "No such file", "Error opening output file")
TENBIT_PIX_FMTS: dict[str, tuple[str, ...]] = {
    "8bit": ("yuv420p",),
    "10bit": ("p010le", "yuv420p10le"),
}
TENBIT_10BIT_FORMATS: frozenset[str] = frozenset({"p010le", "yuv420p10le"})
TENBIT_STILL_COUNT: int = 2
TENBIT_STILL_MIN_GAP_SEC: float = 1.0
ENTROPY_FRAME_RE: re.Pattern[str] = re.compile(r"pts_time:([0-9.]+)")
ENTROPY_VALUE_RE: re.Pattern[str] = re.compile(r"normalized_entropy\.normal\.Y=([0-9.]+)")
NEG_LOG_NAME: str = "metric_vmaf_neg.json"
H264_TRIAL_SEC: str = "2.000"
H264_QUALITY_OPTION: dict[str, str] = {"h264_nvenc": "-cq:v", "libx264": "-crf:v"}
# - H.264 10비트 프로파일: libx264는 문자열 `high10`을 받고, h264_nvenc의 `-profile`은 정수 0~3만 받아
#   10비트 프로파일 자체가 없으므로 프로파일 없이 픽셀 형식만 걸어 거부 사유를 그대로 봄
H264_TENBIT_PROFILE: dict[str, str | None] = {"h264_nvenc": None, "libx264": "high10"}
# - 10비트 SDR 필터 사슬: 720p 단순 축소와 부분 크롭 뒤 축소(결정 20 경로) 두 가지
TENBIT_NEGOTIATION_CHAINS: tuple[tuple[str, str], ...] = (
    ("scale", "scale=1280:720:flags=bicubic"),
    ("crop_scale", "crop=1900:1060:10:10,scale=1280:720:flags=bicubic"),
)
TENBIT_NEGOTIATION_ENCODERS: tuple[str, ...] = ("hevc_nvenc", "libx265")
# - 필터 사슬 어디에도 나오면 안 되는 8비트 형식(중간 강하 판정 기준)
EIGHT_BIT_FORMATS: frozenset[str] = frozenset(
    {"yuv420p", "yuv422p", "yuv444p", "yuvj420p", "nv12", "rgb24", "bgr24", "gray"}
)
NEGOTIATION_FORMAT_RE: re.Pattern[str] = re.compile(r"(?:pixfmt|fmt):([a-z0-9]+)")
TENBIT_QUALITY_KEYS: tuple[str, ...] = ("vmaf", "vmaf_8bit", "ssim", "mb", "seconds")
OPTION_BY_ENCODER: dict[str, str] = {"hevc_nvenc": "-cq:v:0", "libx265": "-crf:v:0"}
TENBIT_SUMMARY_NAME: str = "tenbit.json"
# - 기준 화질은 10비트 모델로 재고, 8비트 모델 점수는 제품 8비트 결과와 같은 잣대로 비교하려고 함께 남김
NEG_VMAF_MODEL: str = "vmaf_v0.6.1neg"
DEFAULT_VMAF_MODEL: str = "vmaf_v0.6.1"
NEGOTIATION_RE: re.Pattern[str] = re.compile(r" @ 0x[0-9a-f]+")
NEGOTIATION_MARKERS: tuple[str, ...] = ("pixfmt:", "-> w:")
# - 필터 그래프 단계 줄(`Parsed_...`)과 입력 협상 줄도 함께 남겨 8비트 중간 변환을 한눈에 봄
NEGOTIATION_LINE_MARKERS: tuple[str, ...] = (*NEGOTIATION_MARKERS, "Parsed_", "graph -1 input")
# - 10비트 p010le를 받지 못하는 H.264 인코더는 아래 두 실패 문구로 거부 사유를 알림
H264_10BIT_FAILURE_MARKERS: tuple[str, ...] = (
    "10 bit encode not supported",
    "Could not open encoder",
)


def variant_encode_args(env: Env, facts: ClipFacts, variant: dict[str, Any], *, out_name: str) -> list[str]:
    """빌드가 지운 출력 경로 옵션을 다시 붙인 뒤 덮어쓰기 방지 플래그를 뺀 인코딩 인자

    - 형식 확인도 이 함수를 거쳐 인코딩과 같은 픽셀 형식, 축소 필터를 씀
    """
    args = build_variant_args(env, facts, variant, out_name=out_name)
    return drop_overwrite_flags(restore_output_option_args(args, variant))


def encode_variant(
    env: Env, facts: ClipFacts, variant: dict[str, Any], *, out_name: str
) -> tuple[Path, int, float, int, str]:
    """비교 변형 하나를 제품 인자 사본으로 인코딩하고 출력 경로, 크기, 소요, 종료 코드, 오류 꼬리 반환

    - 출력 파일은 기존 것이 있으면 지우고, 실패해도 남은 부분 파일 크기를 0으로 봄
    - 빌드가 출력 경로가 붙은 옵션(`-pix_fmt:v:0`, `-filter:v:0`)을 지우므로, 비트 깊이와 축소를 드러내려면 형식 확인도 같은 복원을 거쳐야 함
    """
    out_path = Path(env.out_dir, out_name)
    out_path.unlink(missing_ok=True)
    outcome = env.encode_runner(
        drop_overwrite_flags(variant_encode_args(env, facts, variant, out_name=out_name)), str(env.out_dir)
    )
    size = out_path.stat().st_size if outcome.returncode == 0 and out_path.exists() else 0
    return out_path, size, outcome.seconds, outcome.returncode, outcome.stderr[-FAILURE_TAIL_CHARS:]


def measure_against(
    env: Env,
    *,
    distorted: Path,
    reference: Path,
    metric: str,
    model: str,
    upscale_size: tuple[int, int] | None,
    log_name: str,
) -> MetricValue:
    """왜곡 파일을 기준 구간과 비교해 지표 하나를 잼

    - 축소한 결과는 기준 크기로 되돌린 뒤 비교하며, 복원 알고리즘은 `build_segment_metric_filter` 기본값(고정 정책)
    """
    log_path = Path(env.out_dir, log_name)
    log_path.unlink(missing_ok=True)
    args = [
        env.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i",
        str(distorted),
        "-i",
        str(reference),
        "-lavfi",
        build_segment_metric_filter(metric, model=model, log_name=log_name, upscale_size=upscale_size),
        "-f",
        "null",
        "-",
    ]
    outcome = env.metric_runner(args, str(env.out_dir))
    return read_metric_log(log_path, metric, outcome)


def tenbit_variants() -> list[dict[str, Any]]:
    """8비트/10비트 x 원본/720p x 품질값 22/26 x 인코더 2종 조합

    - 10비트 픽셀 형식은 인코더별로 갈라 GPU는 `p010le`, CPU는 `yuv420p10le`를 씀
    """
    variants: list[dict[str, Any]] = []
    for encoder in (ENCODER, "libx265"):
        for quality in TENBIT_QUALITIES:
            for depth in TENBIT_DEPTHS:
                for scale in TENBIT_SCALES:
                    pixel_format = TENBIT_PIX_FMTS[depth][0 if encoder.endswith("_nvenc") else -1]
                    scaled = scale != "source"
                    variants.append(
                        {
                            "encoder": encoder,
                            "quality": quality,
                            "depth": depth,
                            "scale": scale,
                            "output_size": TENBIT_SCALE_SIZE if scaled else None,
                            "scale_expr": (
                                f"scale={TENBIT_SCALE_SIZE[0]}:{TENBIT_SCALE_SIZE[1]}:flags=bicubic" if scaled else None
                            ),
                            "pixel_format": pixel_format,
                            "profile": TENBIT_PROFILE if depth == "10bit" else None,
                            "preset": None,
                        }
                    )
    return variants


def tenbit_key(variant: dict[str, Any]) -> str:
    """변형 하나의 캐시 키(인코더, 품질값, 비트 깊이, 축소 여부)"""
    return f"{variant['encoder']}|q{variant['quality']:g}|{variant['depth']}|{variant['scale']}"


def tenbit_out_name(variant: dict[str, Any]) -> str:
    """변형 하나의 출력 파일 이름"""
    return f"t10_{variant['encoder']}_q{variant['quality']:g}_{variant['depth']}_{variant['scale']}.mp4"


def negotiation_args(env: Env, facts: ClipFacts, variant: dict[str, Any], *, out_name: str) -> list[str]:
    """형식 협상 확인 인자(자세한 기록, 결과 파일 없는 짧은 구간)

    - 결과 파일 없는 출력이라 ffmpeg가 협상 줄을 찍은 뒤 정상 종료 코드로 끝남
    - 픽셀 형식과 축소 필터를 되붙이지 않으면 인코딩과 다른 조건을 보므로 인코딩과 같은 복원을 씀
    """
    args = drop_overwrite_flags(variant_encode_args(env, facts, variant, out_name=out_name))
    ss_index = args.index("-ss")
    args.insert(ss_index, "-v")
    args.insert(ss_index + 1, "verbose")
    args.insert(ss_index + 2, "-y")
    # - 입력 앞 구간 길이 `-t` 하나만 있고, 인코더 뒤 `-tag:v:0`은 `-t`와 다른 토큰이라 첫 `-t`를 바꿈
    duration_index = args.index("-t")
    args[duration_index + 1] = "0.1"
    return args


def negotiation_lines(env: Env, facts: ClipFacts, variant: dict[str, Any]) -> list[str]:
    """필터 단계별 픽셀 형식 협상 줄을 verbose 기록에서 모음(0.1초만 인코딩)

    - 인코더 출력의 최종 형식이 아니라 필터 그래프 각 단계의 형식을 봐서 중간 8비트 강하 여부를 확인
    """
    code, text = run_capture(negotiation_args(env, facts, variant, out_name="negotiation.mp4"), Path(env.out_dir))
    lines: list[str] = []
    for line in text.splitlines():
        if not any(marker in line for marker in NEGOTIATION_MARKERS):
            continue
        cleaned = NEGOTIATION_RE.sub("", line).strip()
        if cleaned not in lines:
            lines.append(cleaned)
    lines.extend(line.strip() for line in text.splitlines() if any(m in line for m in NEGOTIATION_RESULT_MARKERS))
    if code != 0 and not lines:
        lines.append(f"returncode={code}")
    return lines


def make_reference(env: Env, facts: ClipFacts, reference: Path) -> dict[str, Any]:
    """10비트를 유지하는 무손실 기준 구간을 만들고 ffprobe 형식 확인값 반환"""
    args = [
        env.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-ss",
        f"{SEGMENT_START_SEC:.3f}",
        "-i",
        str(facts.path),
        "-t",
        f"{SEGMENT_SEC:.3f}",
        "-an",
        "-c:v",
        "libx264",
        "-preset:v",
        "medium",
        "-crf:v",
        "0",
        "-pix_fmt",
        "yuv420p10le",
        str(reference),
    ]
    code, text = run_capture(args, Path(env.out_dir))
    if code != 0:
        return {"returncode": code, "error": text[-FAILURE_TAIL_CHARS:]}
    return probe_video(env, reference)


def format_is_10bit(pix_fmt: object) -> bool:
    """ffprobe 픽셀 형식이 10비트 형식인지"""
    return isinstance(pix_fmt, str) and pix_fmt in TENBIT_10BIT_FORMATS


def measure_row(env: Env, facts: ClipFacts, variant: dict[str, Any], reference: Path) -> dict[str, Any]:
    """10-bit 비교 변형 하나(인코딩, 크기, 지표, 형식 확인, 협상 줄)"""
    out_name = tenbit_out_name(variant)
    out_path, size, seconds, returncode, error = encode_variant(env, facts, variant, out_name=out_name)
    row: dict[str, Any] = {
        "encoder": variant["encoder"],
        "quality": variant["quality"],
        "depth": variant["depth"],
        "scale": variant["scale"],
        "pixel_format": variant["pixel_format"],
        "mb": round(size / BYTES_PER_MB, 2) if size > 0 else None,
        "seconds": round(seconds, 2),
        "returncode": returncode,
    }
    if size <= 0:
        row["error"] = error
        return row
    probe = probe_video(env, out_path)
    pix_fmt = probe.get("pix_fmt")
    row["probe"] = probe
    row["ten_bit_ok"] = format_is_10bit(pix_fmt) if variant["depth"] == "10bit" else not format_is_10bit(pix_fmt)
    row["negotiation"] = negotiation_lines(env, facts, variant)
    if not reference.exists():
        row["metric_error"] = "reference"
        return row
    source_size = (facts.props.width, facts.props.height)
    upscale = source_size if variant["scale"] != "source" else None
    neg_metric = measure_against(
        env,
        distorted=out_path,
        reference=reference,
        metric=METRIC_VMAF,
        model=NEG_VMAF_MODEL,
        upscale_size=upscale,
        log_name=NEG_LOG_NAME,
    )
    row["vmaf"] = neg_metric.score
    row["vmaf_returncode"] = neg_metric.returncode
    ssim_metric = measure_against(
        env,
        distorted=out_path,
        reference=reference,
        metric=METRIC_SSIM,
        model=NEG_VMAF_MODEL,
        upscale_size=upscale,
        log_name=LOG_NAME_SSIM,
    )
    row["ssim"] = ssim_metric.score
    row["ssim_returncode"] = ssim_metric.returncode
    if variant["depth"] == "8bit":
        std_metric = measure_against(
            env,
            distorted=out_path,
            reference=reference,
            metric=METRIC_VMAF,
            model=DEFAULT_VMAF_MODEL,
            upscale_size=upscale,
            log_name=LOG_NAME_VMAF,
        )
        row["vmaf_8bit"] = std_metric.score
    print(
        f"tenbit {facts.label} {variant['encoder']} q{variant['quality']:g} {variant['depth']} "
        f"{variant['scale']} mb={row['mb']} vmaf={row['vmaf']} vmaf_8bit={row.get('vmaf_8bit')} "
        f"ssim={row['ssim']} pix={pix_fmt} ok={row['ten_bit_ok']}",
        flush=True,
    )
    return row


def negotiation_probe(env: Env, facts: ClipFacts, *, encoder: str, chain: str) -> dict[str, Any]:
    """10비트 SDR 필터 사슬의 단계별 픽셀 형식 협상 줄을 verbose로 모아 8비트 강하 여부를 봄

    - 인코딩과 같은 픽셀 형식, 프로파일, 필터 사슬을 걸고 0.1초만 인코딩해 협상 줄만 확인
    - 필터 그래프 줄과 링크 협상 줄(`pixfmt:`/`fmt:` -> `fmt:`)에 8비트 형식이 있으면 강하로 판정
    """
    pixel_format = TENBIT_PIX_FMTS["10bit"][0 if encoder.endswith("_nvenc") else -1]
    out_path = Path(env.out_dir, f"t10_neg_{encoder}_{chain_label(chain)}.mp4")
    out_path.unlink(missing_ok=True)
    args = [
        env.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-v",
        "verbose",
        "-y",
        "-ss",
        f"{SEGMENT_START_SEC:.3f}",
        "-i",
        str(facts.path),
        "-t",
        "0.1",
        "-an",
        "-filter:v:0",
        chain,
        "-c:v:0",
        encoder,
    ]
    args += (
        ["-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr"]
        if encoder.endswith("_nvenc")
        else ["-preset:v:0", "medium"]
    )
    args += ["-pix_fmt:v:0", pixel_format, "-profile:v:0", TENBIT_PROFILE, str(out_path)]
    code, text = run_capture(args, Path(env.out_dir))
    lines: list[str] = []
    for line in text.splitlines():
        stripped = NEGOTIATION_RE.sub("", line).strip()
        if any(marker in stripped for marker in NEGOTIATION_LINE_MARKERS) and stripped not in lines:
            lines.append(stripped)
    formats: list[str] = []
    for line in lines:
        for found in NEGOTIATION_FORMAT_RE.findall(line):
            if found not in formats:
                formats.append(found)
    out_path.unlink(missing_ok=True)
    return {
        "encoder": encoder,
        "chain": chain,
        "pixel_format": pixel_format,
        "profile": TENBIT_PROFILE,
        "returncode": code,
        "formats": formats,
        "eight_bit_downgrade": [value for value in formats if value in EIGHT_BIT_FORMATS],
        "lines": lines,
    }


def chain_label(chain: str) -> str:
    """필터 사슬 문자열에 대응하는 짧은 이름(출력 파일 이름용)"""
    for name, value in TENBIT_NEGOTIATION_CHAINS:
        if value == chain:
            return name
    return "chain"


def negotiation_rows(env: Env, facts: ClipFacts) -> list[dict[str, Any]]:
    """10비트 SDR 필터 사슬 x 인코더 조합의 협상 확인 결과"""
    rows: list[dict[str, Any]] = []
    for name, chain in TENBIT_NEGOTIATION_CHAINS:
        for encoder in TENBIT_NEGOTIATION_ENCODERS:
            row = negotiation_probe(env, facts, encoder=encoder, chain=chain)
            row["chain_name"] = name
            print(
                f"tenbit negotiation {encoder} {name} formats={row['formats']} eight_bit={row['eight_bit_downgrade']}",
                flush=True,
            )
            rows.append(row)
    return rows


def try_h264_tenbit(env: Env, facts: ClipFacts, encoder: str) -> dict[str, Any]:
    """H.264 인코더가 10비트 출력을 받아들이는지 시험하고 거부하면 오류 문구를 남김

    - 10비트 입력은 원본을 직접 쓰고, 10비트 픽셀 형식과 (지원하는 인코더만) `high10` 프로파일을 걸어 형식 협상 결과를 봄
    - h264_nvenc는 `-profile`에 문자열을 받지 않고 10비트 프로파일이 없어 프로파일 없이 시험함
    """
    pixel_format = TENBIT_PIX_FMTS["10bit"][0 if encoder.endswith("_nvenc") else -1]
    out_path = Path(env.out_dir, f"t10_alt_{encoder}.mp4")
    out_path.unlink(missing_ok=True)
    quality_option = H264_QUALITY_OPTION.get(encoder, "-crf:v")
    args = [
        env.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-ss",
        f"{SEGMENT_START_SEC:.3f}",
        "-i",
        str(facts.path),
        "-t",
        H264_TRIAL_SEC,
        "-an",
        "-c:v",
        encoder,
    ]
    args += (
        ["-preset:v", "p4", "-tune:v", "hq", "-rc", "vbr"] if encoder.endswith("_nvenc") else ["-preset:v", "medium"]
    )
    profile = H264_TENBIT_PROFILE.get(encoder)
    args += [quality_option, "24", "-pix_fmt", pixel_format]
    if profile is not None:
        args += ["-profile:v", profile]
    args.append(str(out_path))
    code, text = run_capture(args, Path(env.out_dir))
    row: dict[str, Any] = {
        "encoder": encoder,
        "pixel_format": pixel_format,
        "profile": profile,
        "returncode": code,
        "accepted": code == 0,
        "failure_marker": next((marker for marker in H264_10BIT_FAILURE_MARKERS if marker in text), None),
    }
    if code == 0:
        row["probe"] = probe_video(env, out_path)
    else:
        row["error"] = text.strip()[-FAILURE_TAIL_CHARS:]
    out_path.unlink(missing_ok=True)
    print(f"tenbit alt {encoder} accepted={row['accepted']} marker={row['failure_marker']}", flush=True)
    return row


def flattest_offsets(env: Env, source: Path) -> list[float]:
    """구간에서 가장 평탄한(화면 엔트로피가 낮은) 프레임 시각 두 개를 고름

    - 평탄한 면이 밴딩이 가장 잘 보이므로, 사람이 확인할 정지 프레임 지점을 고를 때 씀
    - 지점 사이는 `TENBIT_STILL_MIN_GAP_SEC` 이상 벌려 같은 장면만 두 번 고르지 않게 함
    """
    args = [
        env.ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-ss",
        f"{SEGMENT_START_SEC:.3f}",
        "-i",
        str(source),
        "-t",
        f"{SEGMENT_SEC:.3f}",
        "-an",
        "-vf",
        "entropy=mode=normal,metadata=mode=print:file=entropy.txt",
        "-f",
        "null",
        "-",
    ]
    code, _text = run_capture(args, Path(env.out_dir))
    entropy_path = Path(env.out_dir, "entropy.txt")
    if code != 0 or not entropy_path.is_file():
        return [TENBIT_STILL_MIN_GAP_SEC, SEGMENT_SEC - TENBIT_STILL_MIN_GAP_SEC]
    entries: list[tuple[float, float]] = []
    current_time: float | None = None
    for line in entropy_path.read_text(encoding="utf-8", errors="replace").splitlines():
        frame_match = ENTROPY_FRAME_RE.search(line)
        if frame_match:
            current_time = float(frame_match.group(1))
            continue
        value_match = ENTROPY_VALUE_RE.search(line)
        if value_match and current_time is not None:
            entries.append((float(value_match.group(1)), current_time))
    entropy_path.unlink(missing_ok=True)
    entries.sort()
    picked: list[float] = []
    for _entropy, moment in entries:
        if all(abs(moment - other) >= TENBIT_STILL_MIN_GAP_SEC for other in picked):
            picked.append(round(moment, 3))
        if len(picked) == TENBIT_STILL_COUNT:
            break
    return picked or [TENBIT_STILL_MIN_GAP_SEC, SEGMENT_SEC - TENBIT_STILL_MIN_GAP_SEC]


def save_stills(env: Env, source: Path, stem: str, ten_bit: bool, offsets: list[float]) -> list[str]:
    """결과 파일의 고른 지점을 PNG로 저장하고 파일 이름만 반환(이미지는 커밋하지 않음)"""
    names: list[str] = []
    for number, offset in enumerate(offsets[:TENBIT_STILL_COUNT]):
        name = f"{stem}_t{offset:.2f}_still{number + 1}.png"
        args = [
            env.ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-ss",
            f"{offset:.3f}",
            "-i",
            str(source),
            "-frames:v",
            "1",
            "-vf",
            "format=rgb48be" if ten_bit else "format=rgb24",
            "-pix_fmt",
            "rgb48be" if ten_bit else "rgb24",
            name,
        ]
        code, _text = run_capture(args, Path(env.out_dir))
        if code == 0:
            names.append(name)
    return names


def save_row_stills(env: Env, facts: ClipFacts, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """가장 평탄한 지점 두 곳에서 변형별 PNG를 저장하고 파일 이름만 남김"""
    offsets = flattest_offsets(env, facts.path)
    saved: dict[str, list[str]] = {}
    for row in rows:
        if row.get("mb") is None:
            continue
        source_name = tenbit_out_name(row)
        source = Path(env.out_dir, source_name)
        if not source.is_file():
            continue
        names = save_stills(env, source, source_name.removesuffix(".mp4"), row["depth"] == "10bit", offsets)
        if names:
            saved[source_name] = names
    print(f"tenbit stills offsets={offsets} count={len(saved)}", flush=True)
    return {"offsets": offsets, "files": saved}


def default_out_dir() -> Path:
    """시스템 임시 폴더 아래 기본 출력 경로"""
    return Path(tempfile.gettempdir(), "video_scripts_5d1_tenbit")


def run_tenbit(env: Env) -> dict[str, Any]:
    """10비트 SDR 표본 하나의 8비트/10비트 x 원본/720p x 품질값 22/26 비교와 형식 확인"""
    paths = env.select((TENBIT_CLIP,), 1)
    if not paths:
        return {"clip": TENBIT_CLIP, "error": "clip"}
    facts = env.load(paths[0], 400)
    source_size = (facts.props.width, facts.props.height)
    # - 10비트 원본을 그대로 유지한 무손실 기준을 만들어야 8비트 출력의 비트 손실을 잴 수 있음
    reference = Path(env.out_dir, f"ref10_{facts.label}.mp4")
    reference.unlink(missing_ok=True)
    reference_result = make_reference(env, facts, reference)
    rows: list[dict[str, Any]] = []
    for variant in tenbit_variants():
        rows.append(
            cached_row(
                env.cache,
                f"tenbit|{facts.label}|{tenbit_key(variant)}",
                lambda variant=variant: measure_row(env, facts, variant, reference),
            )
        )
    alternates = [try_h264_tenbit(env, facts, encoder) for encoder in TENBIT_ALT_ENCODERS]
    negotiation = negotiation_rows(env, facts)
    stills = save_row_stills(env, facts, rows)
    reference.unlink(missing_ok=True)
    if not all(row.get("mb") is not None for row in rows):
        print("tenbit rows incomplete", flush=True)
        return {
            "clip": facts.label,
            "rows": rows,
            "alternates": alternates,
            "negotiation": negotiation,
            "stills": stills,
        }
    result: dict[str, Any] = {
        "clip": facts.label,
        "source_size": list(source_size),
        "source": probe_video(env, facts.path),
        "reference": reference_result,
        "vmaf_model": NEG_VMAF_MODEL,
        "rows": rows,
        "alternates": alternates,
        "negotiation": negotiation,
        "stills": stills,
    }
    summary_path = Path(env.out_dir, TENBIT_SUMMARY_NAME)
    summary_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"tenbit summary {summary_path}", flush=True)
    return result


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """명령줄 인자 해석(`--clips-dir` 없이 `--summary`만 주면 측정 파일을 옮김)"""
    parser = argparse.ArgumentParser(description="5d-1 10-bit SDR 사전 실측")
    parser.add_argument("--clips-dir", type=Path, default=None, help="실측 클립 폴더(읽기만 함)")
    parser.add_argument("--out-dir", type=Path, default=None, help="출력 폴더(기본 시스템 임시 폴더)")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg 실행 파일")
    parser.add_argument("--ffprobe", default="ffprobe", help="ffprobe 실행 파일")
    parser.add_argument("--summary", type=Path, default=None, help="완료된 측정 파일을 옮길 요약 폴더")
    return parser.parse_args(argv)


def move_summary(out_dir: Path, target: Path | None) -> int:
    """측정 파일과 지표 로그, 캐시를 요약 폴더로 옮김"""
    source = Path(out_dir, TENBIT_SUMMARY_NAME)
    if not source.is_file():
        print(f"측정 파일이 없습니다: {source}", file=sys.stderr)
        return 2
    if target is None:
        return 0
    target.mkdir(parents=True, exist_ok=True)
    for name in (TENBIT_SUMMARY_NAME, NEG_LOG_NAME, LOG_NAME_SSIM, LOG_NAME_VMAF, CACHE_NAME):
        path = Path(out_dir, name)
        if path.is_file():
            shutil.move(str(path), str(Path(target, name)))
    print(f"요약 옮김: {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점"""
    args = parse_args(argv)
    out_dir: Path = args.out_dir if args.out_dir is not None else default_out_dir()
    if args.clips_dir is None:
        return move_summary(out_dir, args.summary)
    if not args.clips_dir.is_dir():
        print(f"클립 폴더가 없습니다: {args.clips_dir}", file=sys.stderr)
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    env = Env(clips_dir=args.clips_dir, out_dir=out_dir, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    run_tenbit(env)
    return move_summary(out_dir, args.summary)


if __name__ == "__main__":
    sys.exit(main())

"""AV1 활성화 판단용 사전 실측(5d-1)

- 같은 구간을 HEVC(`hevc_nvenc`)와 SVT-AV1 두 프리셋으로 재어 크기, VMAF, SSIM, 소요를 견줌
- 제품 인자 사본은 10-bit 비교와 같은 변형 인자 빌더를 쓰고 프리셋만 덮어써 제품 경로와 가까운 조건을 씀
- `av1_nvenc`는 제품 시험 함수(`run_encoder_trial`)로 이 PC에서 쓸 수 있는지 판정하고 실패 문구를 남김
- 클립 폴더는 인자로만 받아 읽기만 하며 출력은 `--out-dir`(기본 시스템 임시 폴더) 아래에만 씀
- 사용 예(경로는 모두 인자로 받음):
  python -I -X utf8 scripts/measure_5d_av1.py --clips-dir <클립 폴더>
  python -I -X utf8 scripts/measure_5d_av1.py --summary <크기 분석 output 폴더>/summary.json
"""

from __future__ import annotations

import argparse
import json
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
)
from scripts.measure_5d_quality import (  # noqa: E402
    BYTES_PER_MB,
    ENCODER,
    FAILURE_TAIL_CHARS,
    SEGMENT_SEC,
    SEGMENT_START_SEC,
    build_variant_args,
    cached_row,
    drop_overwrite_flags,
    encode_variant,
    measure_file_metric,
    probe_video,
    run_capture,
)

from src.core.encode.encoder_trial import run_encoder_trial, run_trial_process  # noqa: E402
from src.core.quality_probe import (  # noqa: E402
    LOG_NAME_SSIM,
    LOG_NAME_VMAF,
    METRIC_SSIM,
    METRIC_VMAF,
    vmaf_model_for,
)

AV1_ENCODER: str = "libsvtav1"
# - 12.17절 같은 VMAF 탐색과 같은 720p 표본 두 개, 10초 지점 6초 구간
AV1_CLIPS: tuple[str, ...] = ("video7", "video13_animation")
AV1_QUALITIES: tuple[float, ...] = (22.0, 26.0)
# - 프리셋 숫자가 클수록 빠른 SVT-AV1 프리셋 두 단계
AV1_PRESETS: tuple[int, ...] = (4, 8)
AV1_PRESET_LABELS: dict[int, str] = {4: "medium", 8: "faster"}
AV1_PIXEL_FORMAT: str = "yuv420p"
AV1_FORMAT_TRIAL_SEC: float = 2.0
AV1_NVENC_TRIAL_SEC: str = "6.000"
# - 이 PC에서 AV1 하드웨어 인코더가 실패할 때 나오는 문구(빌드 장치 탐색 실패)
AV1_NVENC_FAILURE_MARKERS: tuple[str, ...] = (
    "No capable devices found",
    "Codec not supported",
    "Could not open encoder",
)
AV1_SUMMARY_NAME: str = "av1.json"
HEVC_VARIANT: str = "hevc"


def build_av1_variant(
    variant_name: str,
    encoder: str,
    quality: float,
    preset: int | None = None,
) -> dict[str, Any]:
    """비교 변형 하나를 변형 인자 사전으로 만듦(축소와 10비트는 걸지 않음)

    - HEVC 기준 행도 같은 변형 인자 빌더를 써서 컨테이너, GOP, 색 정보 인자가 같음
    """
    return {
        "variant": variant_name,
        "encoder": encoder,
        "quality": quality,
        "preset": preset,
        "output_size": None,
        "scale_expr": None,
        "pixel_format": AV1_PIXEL_FORMAT,
        "profile": None,
    }


def av1_variants() -> list[dict[str, Any]]:
    """품질값 22/26 x (HEVC 기준, SVT-AV1 프리셋 4, 8) 조합"""
    variants: list[dict[str, Any]] = []
    for quality in AV1_QUALITIES:
        variants.append(build_av1_variant(HEVC_VARIANT, ENCODER, quality))
        variants.extend(build_av1_variant(f"av1_p{preset}", AV1_ENCODER, quality, preset) for preset in AV1_PRESETS)
    return variants


def av1_key(variant: dict[str, Any]) -> str:
    """변형 하나의 캐시 키(비교 이름, 품질값)"""
    return f"{variant['variant']}|q{variant['quality']:g}"


def av1_out_name(variant: dict[str, Any]) -> str:
    """변형 하나의 출력 파일 이름"""
    return f"av1_{variant['variant']}_q{variant['quality']:g}.mp4"


def measure_row(env: Env, facts: ClipFacts, variant: dict[str, Any], reference: Path) -> dict[str, Any]:
    """AV1 비교 변형 하나(인코딩, 크기, 소요, VMAF, SSIM, 출력 형식)"""
    out_name = av1_out_name(variant)
    out_path, size, seconds, returncode, error = encode_variant(env, facts, variant, out_name=out_name)
    row: dict[str, Any] = {
        "variant": variant["variant"],
        "encoder": variant["encoder"],
        "preset": variant["preset"],
        "quality": variant["quality"],
        "bytes": size,
        "mb": round(size / BYTES_PER_MB, 3) if size > 0 else None,
        "seconds": round(seconds, 2),
        "returncode": returncode,
    }
    if size <= 0:
        row["error"] = error
        return row
    row["probe"] = probe_video(env, out_path)
    model = vmaf_model_for(facts.props.width, facts.props.height)
    for metric in (METRIC_VMAF, METRIC_SSIM):
        measured = measure_file_metric(
            env,
            distorted=out_path,
            reference=reference,
            metric=metric,
            model=model,
            upscale_size=None,
        )
        row[metric] = measured.score
        row[f"{metric}_returncode"] = measured.returncode
    print(
        f"av1 {facts.label} {variant['variant']} q{variant['quality']:g} mb={row['mb']} "
        f"vmaf={row.get('vmaf')} ssim={row.get('ssim')} seconds={row['seconds']}",
        flush=True,
    )
    out_path.unlink(missing_ok=True)
    return row


def encoder_trials(env: Env) -> list[dict[str, Any]]:
    """AV1 인코더 두 종을 제품 시험 함수로 판정하고, 실패하면 원인 문구를 남김

    - 앱이 쓰는 `run_encoder_trial`을 그대로 불러 이 PC의 가용 여부를 제품과 같은 기준으로 봄
    """
    rows: list[dict[str, Any]] = []
    for encoder in ("av1_nvenc", AV1_ENCODER):
        result = run_encoder_trial(env.ffmpeg, encoder, run_trial_process)
        row: dict[str, Any] = {"encoder": encoder, "usable": result.usable, "reason": result.reason}
        if not result.usable:
            probe_args = [
                env.ffmpeg,
                "-hide_banner",
                "-nostdin",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=1280x720:rate=30",
                "-frames:v",
                "2",
                "-c:v",
                encoder,
                "-pix_fmt",
                AV1_PIXEL_FORMAT,
                "-f",
                "null",
                "-",
            ]
            _code, text = run_capture(probe_args, Path(env.out_dir))
            row["failure_marker"] = next((marker for marker in AV1_NVENC_FAILURE_MARKERS if marker in text), None)
            row["error"] = text.strip()[-FAILURE_TAIL_CHARS:]
        rows.append(row)
        print(f"av1 trial {encoder} usable={row['usable']} marker={row.get('failure_marker')}", flush=True)
    return rows


def format_trial(env: Env, facts: ClipFacts) -> dict[str, Any]:
    """AV1 제품 인자 사본으로 짧은 구간을 인코딩해 이 원본에서 실제로 되는지 확인"""
    out_name = "av1_format_trial.mp4"
    out_path = Path(env.out_dir, out_name)
    out_path.unlink(missing_ok=True)
    variant = build_av1_variant("format", AV1_ENCODER, AV1_QUALITIES[0], AV1_PRESETS[0])
    args = build_variant_args(env, facts, variant, out_name=out_name, duration_sec=AV1_FORMAT_TRIAL_SEC)
    code, text = run_capture(drop_overwrite_flags(args), Path(env.out_dir))
    row: dict[str, Any] = {"encoder": AV1_ENCODER, "preset": AV1_PRESETS[0], "returncode": code}
    if code == 0 and out_path.is_file():
        row["probe"] = probe_video(env, out_path)
        row["mb"] = round(out_path.stat().st_size / BYTES_PER_MB, 3)
    else:
        row["error"] = text.strip()[-FAILURE_TAIL_CHARS:]
    out_path.unlink(missing_ok=True)
    print(f"av1 format {AV1_ENCODER} returncode={code} probe={row.get('probe')}", flush=True)
    return row


def compare_row(row: dict[str, Any]) -> dict[str, Any]:
    """요약 파일 한 줄(변형 이름, 인코더, 프리셋, 품질값, 크기 MB, VMAF, SSIM, 소요 초)"""
    return {
        "variant": row["variant"],
        "encoder": row["encoder"],
        "preset": row["preset"],
        "quality": row["quality"],
        "mb": row.get("mb"),
        "vmaf": row.get("vmaf"),
        "ssim": row.get("ssim"),
        "seconds": row.get("seconds"),
    }


def summarize_clip(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """HEVC 기준 행 대비 AV1 프리셋의 크기 배율과 VMAF 차이(품질값마다)"""
    pairs: list[dict[str, Any]] = []
    for quality in AV1_QUALITIES:
        by_variant = {row["variant"]: row for row in rows if row["quality"] == quality}
        base = by_variant.get(HEVC_VARIANT)
        if base is None or base.get("mb") is None:
            continue
        for preset in AV1_PRESETS:
            row = by_variant.get(f"av1_p{preset}")
            if row is None or row.get("mb") is None:
                continue
            pairs.append(
                {
                    "quality": quality,
                    "preset": preset,
                    "size_ratio": round(float(row["mb"]) / float(base["mb"]), 3),
                    "vmaf_delta": round(float(row["vmaf"]) - float(base["vmaf"]), 2),
                }
            )
    return pairs


def average_pairs(clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """품질값, 프리셋별 크기 배율과 VMAF 차이의 클립 평균"""
    seen = {(pair["quality"], pair["preset"]) for clip in clips for pair in clip["summary"]}
    averages: list[dict[str, Any]] = []
    for quality, preset in sorted(seen):
        pairs = [
            pair for clip in clips for pair in clip["summary"] if (pair["quality"], pair["preset"]) == (quality, preset)
        ]
        averages.append(
            {
                "quality": quality,
                "preset": preset,
                "size_ratio": round(sum(pair["size_ratio"] for pair in pairs) / len(pairs), 3),
                "vmaf_delta": round(sum(pair["vmaf_delta"] for pair in pairs) / len(pairs), 2),
            }
        )
    return averages


def run_av1(env: Env) -> dict[str, Any]:
    """AV1 인코더 가용 시험, 형식 확인, 2클립 x 품질값 22/26 x 프리셋 2종 비교"""
    trials = encoder_trials(env)
    clips: list[dict[str, Any]] = []
    paths = env.select(AV1_CLIPS, len(AV1_CLIPS))
    for index, path in enumerate(paths):
        facts = env.load(path, 700 + index)
        reference = env.reference_segment(facts, SEGMENT_START_SEC, SEGMENT_SEC)
        if reference is None:
            clips.append({"clip": facts.label, "error": "reference"})
            continue
        rows: list[dict[str, Any]] = []
        for variant in av1_variants():
            rows.append(
                cached_row(
                    env.cache,
                    f"av1|{facts.label}|{av1_key(variant)}",
                    lambda variant=variant, facts=facts, reference=reference: measure_row(
                        env, facts, variant, reference
                    ),
                )
            )
        clips.append(
            {
                "clip": facts.label,
                "source_size": [facts.props.width, facts.props.height],
                "format": format_trial(env, facts),
                "rows": [compare_row(row) for row in rows],
                "summary": summarize_clip(rows),
            }
        )
        reference.unlink(missing_ok=True)
    result: dict[str, Any] = {
        "segment_start_sec": SEGMENT_START_SEC,
        "segment_sec": SEGMENT_SEC,
        "presets": {str(preset): AV1_PRESET_LABELS[preset] for preset in AV1_PRESETS},
        "trials": trials,
        "clips": clips,
        "averages": average_pairs(clips),
    }
    if not clips or not all(row["mb"] is not None for clip in clips for row in clip["rows"]):
        print("av1 rows incomplete", flush=True)
        return result
    summary_path = Path(env.out_dir, AV1_SUMMARY_NAME)
    summary_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"av1 summary {summary_path}", flush=True)
    return result


def merge_summary(out_dir: Path, target: Path | None) -> int:
    """측정 파일과 지표 로그, 캐시를 요약 폴더로 옮김"""
    source = Path(out_dir, AV1_SUMMARY_NAME)
    if not source.is_file():
        print(f"측정 파일이 없습니다: {source}", file=sys.stderr)
        return 2
    if target is None:
        return 0
    target.mkdir(parents=True, exist_ok=True)
    for name in (AV1_SUMMARY_NAME, LOG_NAME_VMAF, LOG_NAME_SSIM, CACHE_NAME):
        path = Path(out_dir, name)
        if path.is_file():
            shutil.move(str(path), str(Path(target, name)))
    print(f"요약 옮김: {target}")
    return 0


def default_out_dir() -> Path:
    """시스템 임시 폴더 아래 기본 출력 경로"""
    return Path(tempfile.gettempdir(), "video_scripts_5d1_av1")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """명령줄 인자 해석(`--clips-dir` 없이 `--summary`만 주면 측정 파일을 옮김)"""
    parser = argparse.ArgumentParser(description="5d-1 AV1 사전 실측")
    parser.add_argument("--clips-dir", type=Path, default=None, help="실측 클립 폴더(읽기만 함)")
    parser.add_argument("--out-dir", type=Path, default=None, help="출력 폴더(기본 시스템 임시 폴더)")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg 실행 파일")
    parser.add_argument("--ffprobe", default="ffprobe", help="ffprobe 실행 파일")
    parser.add_argument("--summary", type=Path, default=None, help="완료된 측정 파일을 옮길 요약 폴더")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점"""
    args = parse_args(argv)
    out_dir: Path = args.out_dir if args.out_dir is not None else default_out_dir()
    if args.clips_dir is None:
        return merge_summary(out_dir, args.summary)
    if not args.clips_dir.is_dir():
        print(f"클립 폴더가 없습니다: {args.clips_dir}", file=sys.stderr)
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    env = Env(clips_dir=args.clips_dir, out_dir=out_dir, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    run_av1(env)
    return merge_summary(out_dir, args.summary)


if __name__ == "__main__":
    sys.exit(main())

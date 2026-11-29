"""레벨 상한 판단용 사전 실측(5d-1)

- 자동 레벨(제품 인자 `-level:v auto`)과 `-level:v 6.2`를 같은 품질값에서 비교하고, 6.2에서 자동 q22와 같은 크기가 되는 품질값(오프셋)을 찾음(결정 25)
- 출력 크기가 원본과 같아 복원 스케일 없이 VMAF, SSIM을 잼
- `scripts/measure_5d_quality.py`의 변형 인자와 지표 헬퍼를 가져다 쓰고, 클립 폴더는 인자로만 받아 `_ref`는 읽기만 함
- 사용 예(경로는 모두 인자로 받음):
  python -I -X utf8 scripts/measure_5d_level.py --clips-dir <클립 폴더>
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.frame_analysis_common import (  # noqa: E402
    ClipFacts,
    Env,
)
from scripts.measure_5d_quality import (  # noqa: E402
    ENCODER,
    FAILURE_TAIL_CHARS,
    SEGMENT_SEC,
    SEGMENT_START_SEC,
    cached_row,
    cleanup_clip_files,
    measure_file_metric,
    measure_metrics,
    size_fields,
)

from src.core.quality_probe import vmaf_model_for  # noqa: E402

LEVEL_CLIPS: tuple[str, ...] = ("video10_normal_phone", "video11_HEVC_phone", "video2")
LEVEL_QUALITIES: tuple[float, ...] = (22.0, 26.0)
LEVEL_TARGET: str = "6.2"
# - 12.17 4항에서 품질값 1당 크기 변화로 잰 기울기(품질값 1 오르면 크기 약 1/2^5.78)
LEVEL_SIZE_SLOPE_INITIAL: float = 5.78
LEVEL_MATCH_RATIO_TOLERANCE: float = 0.02
LEVEL_MAX_SEARCH_ENCODES: int = 5
LEVEL_QUALITY_MIN: float = 0.0
LEVEL_QUALITY_MAX: float = 51.0
LEVEL_QUALITY_STEP: float = 0.1
# - 클립 정보 인덱스가 스케일러, 연속 배율, 10-bit, AV1 모드와 겹치지 않게 띄운 시작값
LEVEL_FIRST_INDEX: int = 400


def format_level_idc(codec: str | None, level_idc: int | None) -> str | None:
    """ffprobe 레벨 식별자(HEVC 153, H.264 51)를 5.1, 6.2 표기로 바꿈"""
    if level_idc is None or level_idc <= 0:
        return None
    if codec == "hevc":
        return f"{level_idc // 30}.{(level_idc % 30) // 3}"
    return f"{level_idc // 10}.{level_idc % 10}"


def probe_stream_level(env: Env, path: Path) -> dict[str, Any]:
    """ffprobe로 코덱 이름, 프로파일, 레벨 식별자와 표기 확인"""
    args = [
        env.ffprobe,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=codec_name,profile,level",
        "-of",
        "json",
        str(path),
    ]
    completed = subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False
    )
    empty: dict[str, Any] = {"codec": None, "profile": None, "level_idc": None, "level": None}
    try:
        data: object = json.loads(completed.stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return empty
    streams = data.get("streams") if isinstance(data, dict) else None
    stream = streams[0] if isinstance(streams, list) and streams else None
    if not isinstance(stream, dict):
        return empty
    codec = stream.get("codec_name")
    level_idc = stream.get("level")
    level_idc = level_idc if isinstance(level_idc, int) else None
    return {
        "codec": codec if isinstance(codec, str) else None,
        "profile": stream.get("profile"),
        "level_idc": level_idc,
        "level": format_level_idc(codec if isinstance(codec, str) else None, level_idc),
    }


def measure_level_row(
    env: Env,
    facts: ClipFacts,
    *,
    quality: float,
    level: str | None,
    reference: Path | None,
    tag: str,
) -> dict[str, Any]:
    """축소 없이 품질값 하나를 인코딩하고 크기, VMAF, SSIM, 레벨 표기 기록

    - `level`이 None이면 제품 인자의 `-level:v auto`, 값이 있으면 그 레벨로 고정
    - 출력 크기가 원본과 같아 복원 스케일 없이 비교함
    """
    outlier = "auto" if level is None else f"l{level}"
    out_name = f"{facts.index}_level_{outlier}_{tag}.mp4"
    size, outcome = env.encode_segment(
        facts,
        ENCODER,
        quality,
        start_sec=SEGMENT_START_SEC,
        duration_sec=SEGMENT_SEC,
        out_name=out_name,
        level=level,
    )
    row: dict[str, Any] = {
        "clip": facts.label,
        "quality": quality,
        "level_requested": level if level is not None else "auto",
        "seconds": round(outcome.seconds, 2),
        "returncode": outcome.returncode,
    }
    row.update(size_fields(size))
    if size <= 0:
        row["error"] = outcome.stderr[-FAILURE_TAIL_CHARS:]
        return row
    distorted = Path(env.out_dir, out_name)
    row.update(probe_stream_level(env, distorted))
    model = vmaf_model_for(facts.props.width, facts.props.height)
    if reference is not None:
        row.update(
            measure_metrics(
                lambda metric: measure_file_metric(
                    env,
                    distorted=distorted,
                    reference=reference,
                    metric=metric,
                    model=model,
                    upscale_size=None,
                ),
                model,
            )
        )
    print(
        f"level {facts.label} q{quality:g} level={row['level_requested']} mb={row['mb']} "
        f"kbps={row['kbps']} vmaf={row.get('vmaf')} ssim={row.get('ssim')} codeds={row['level']}",
        flush=True,
    )
    distorted.unlink(missing_ok=True)
    return row


def estimate_size_slope(measured: list[dict[str, Any]]) -> float:
    """측정점 중 가장 낮은 값과 높은 값 사이의 품질값 1당 log2 크기 변화율(음수) 추정"""
    valid = sorted((float(row["quality"]), math.log2(float(row["bytes"]))) for row in measured if row["bytes"] > 0)
    if len(valid) < 2 or valid[-1][0] == valid[0][0]:
        return -LEVEL_SIZE_SLOPE_INITIAL
    slope = (valid[-1][1] - valid[0][1]) / (valid[-1][0] - valid[0][0])
    return slope if slope < 0 else -LEVEL_SIZE_SLOPE_INITIAL


def next_search_quality(
    measured: list[dict[str, Any]],
    target_bytes: int,
    lower: float | None,
    upper: float | None,
) -> float | None:
    """다음 시험 품질값(뉴턴 한 걸음). 구간이 좁거나 새 점을 못 만들면 None

    - 크기가 목표에 가장 가까운 측정점에서 경사를 따라 목표 크기의 품질값을 추정
    - 이미 잰 품질값과 0.1 안에서 겹치면 0.3씩 비켜 새 점을 만듦
    """
    valid = [(float(row["quality"]), math.log2(float(row["bytes"]))) for row in measured if row["bytes"] > 0]
    if not valid or target_bytes <= 0:
        return None
    target = math.log2(float(target_bytes))
    anchor = min(valid, key=lambda point: abs(point[1] - target))
    slope = estimate_size_slope(measured)
    estimate = anchor[0] + (target - anchor[1]) / slope
    if lower is not None:
        estimate = max(estimate, lower)
    if upper is not None:
        estimate = min(estimate, upper)
    estimate = min(max(estimate, LEVEL_QUALITY_MIN), LEVEL_QUALITY_MAX)
    known = {round(point[0], 1) for point in valid}
    for shift in (0.0, 0.3, 0.6, 0.9):
        candidate = round(round(estimate + shift, 1) / LEVEL_QUALITY_STEP) * LEVEL_QUALITY_STEP
        candidate = round(candidate, 1)
        if candidate in known:
            continue
        if lower is not None and candidate < lower:
            continue
        if upper is not None and candidate > upper:
            continue
        return candidate
    return None


def search_level_quality(
    env: Env,
    facts: ClipFacts,
    *,
    reference: Path | None,
    target_bytes: int,
    seeds: list[dict[str, Any]],
) -> dict[str, Any]:
    """레벨 6.2에서 자동 q22와 같은 크기가 되는 품질값 탐색

    - 이미 잰 6.2 행을 씨앗으로 받고, 남은 인코딩 횟수 안에서 목표 크기에 가장 가까운 값을 찾음
    - 크기가 목표보다 크면 품질값을 올리는 쪽(lower), 작으면 내리는 쪽(upper)으로 구간을 좁힘
    """
    measured = [row for row in seeds if row["bytes"] > 0]
    lower: float | None = None
    upper: float | None = None
    for row in measured:
        if row["bytes"] > target_bytes:
            lower = float(row["quality"]) if lower is None else max(lower, float(row["quality"]))
        else:
            upper = float(row["quality"]) if upper is None else min(upper, float(row["quality"]))
    while len(measured) < LEVEL_MAX_SEARCH_ENCODES:
        best = min(measured, key=lambda row: abs(row["bytes"] - target_bytes))
        if abs(best["bytes"] - target_bytes) <= LEVEL_MATCH_RATIO_TOLERANCE * target_bytes:
            break
        quality = next_search_quality(measured, target_bytes, lower, upper)
        if quality is None:
            break
        row = measure_level_row(
            env,
            facts,
            quality=quality,
            level=LEVEL_TARGET,
            reference=reference,
            tag=f"match{len(measured)}",
        )
        measured.append(row)
        if row["bytes"] <= 0:
            break
        if row["bytes"] > target_bytes:
            lower = quality
        else:
            upper = quality
    best_row = min(measured, key=lambda row: abs(row["bytes"] - target_bytes)) if measured else None
    return {
        "rows": measured,
        "encodes": len(measured),
        "best": best_row,
        "offset": round(float(best_row["quality"]) - LEVEL_QUALITIES[0], 1) if best_row is not None else None,
    }


def run_level(env: Env) -> dict[str, Any]:
    """자동 레벨과 6.2 레벨의 크기, 화질, 레벨 표기와 같은 크기 품질값 오프셋"""
    records: list[dict[str, Any]] = []
    for index, name in enumerate(LEVEL_CLIPS):
        paths = env.select((name,), 1)
        if not paths:
            records.append({"clip": name, "error": "clip"})
            continue
        facts = env.load(paths[0], LEVEL_FIRST_INDEX + index)
        reference = env.reference_segment(facts, SEGMENT_START_SEC, SEGMENT_SEC)
        rows: list[dict[str, Any]] = []
        for quality in LEVEL_QUALITIES:
            for level in (None, LEVEL_TARGET):
                label = "auto" if level is None else f"l{level}"
                rows.append(
                    cached_row(
                        env.cache,
                        f"level|{facts.label}|q{quality:g}-{label}",
                        lambda facts=facts, quality=quality, level=level, reference=reference: measure_level_row(
                            env,
                            facts,
                            quality=quality,
                            level=level,
                            reference=reference,
                            tag=f"q{quality:g}",
                        ),
                    )
                )
        auto_rows = [row for row in rows if row["level_requested"] == "auto"]
        locked_seeds = [row for row in rows if row["level_requested"] == LEVEL_TARGET]
        record: dict[str, Any] = {
            "clip": facts.label,
            "size": [facts.props.width, facts.props.height],
            "fps": round(facts.props.fps, 3),
            "auto": auto_rows,
            "level62": locked_seeds,
        }
        if auto_rows and auto_rows[0]["bytes"] > 0:
            record["match"] = search_level_quality(
                env,
                facts,
                reference=reference,
                target_bytes=int(auto_rows[0]["bytes"]),
                seeds=locked_seeds,
            )
        records.append(record)
        cleanup_clip_files(env, facts)
    return {"records": records}


def default_out_dir() -> Path:
    """시스템 임시 폴더 아래 기본 출력 경로"""
    return Path(tempfile.gettempdir(), "video_scripts_5d1_measure")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """명령줄 인자 해석"""
    parser = argparse.ArgumentParser(description="5d-1 레벨 사전 실측")
    parser.add_argument("--clips-dir", type=Path, default=None, help="실측 클립 폴더(읽기만 함)")
    parser.add_argument("--out-dir", type=Path, default=None, help="출력 폴더(기본 시스템 임시 폴더)")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg 실행 파일")
    parser.add_argument("--ffprobe", default="ffprobe", help="ffprobe 실행 파일")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점"""
    args = parse_args(argv)
    if args.clips_dir is None:
        print("--clips-dir이 필요합니다", file=sys.stderr)
        return 2
    if not args.clips_dir.is_dir():
        print(f"클립 폴더가 없습니다: {args.clips_dir}", file=sys.stderr)
        return 2
    out_dir: Path = args.out_dir if args.out_dir is not None else default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    env = Env(clips_dir=args.clips_dir, out_dir=out_dir, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
    summary = run_level(env)
    summary_path = out_dir / "level.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"요약 저장: {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

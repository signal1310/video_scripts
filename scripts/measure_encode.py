"""재인코딩 실측 스크립트: 배치 처리 시간, 디코딩 구성 비교, 사후 게이트 검사

- 원본 클립은 작업 폴더로 복사한 사본에만 적용하며, 결과는 작업 폴더 안에만 씀. 원본 폴더는 읽기만 함
- 실행은 실제 `EncodeRunner`와 `build_ffmpeg_args`를 사용. 디코딩 구성 비교에만 인자를 바꾸는 프로세스 공장을 주입
- 측정 실행은 사후 게이트를 무결성 기준(KEYFRAME_FIX)으로 두어 결과가 크기 때문에 버려지지 않게 함. 절약 기준 판정은 `gate`가 따로 계산
- 실행 예(경로는 모두 인자로 받음):
  python -I -X utf8 scripts/measure_encode.py prepare --clips <원본 폴더> --work <작업 폴더>
  python -I -X utf8 scripts/measure_encode.py run --work <작업 폴더> --label nvenc_cq22 --concurrency 3 --name cq22_c3
  python -I -X utf8 scripts/measure_encode.py gate --work <작업 폴더> --run cq22_c3
  python -I -X utf8 scripts/measure_encode.py simulate --work <작업 폴더> --runs cq22_c3,cq26_c3
- run은 항목별 진행 궤적(경과 초, out_time_sec, total_size, 예상 최종 크기)을 결과 JSON의 trajectory에 저장
- simulate는 저장된 궤적에 조기 중단 상수 격자(최소 진행 비율, 여유 배수, 재확인 간격)를 적용해 조합별 포착, 오중단, 절약을 출력
"""

import argparse
import json
import os
import re
import shutil
import statistics
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.core import encoder_specs  # noqa: E402
from src.core.analysis.prober import extract_video_props, run_ffprobe  # noqa: E402
from src.core.config import RESULT_POLICY_SEPARATE  # noqa: E402
from src.core.encode.encode_gate import GatePurpose, judge_result, summarize_probe  # noqa: E402
from src.core.encode.encode_plan import ACTION_DROP, plan_stream_actions  # noqa: E402
from src.core.encode.encode_process import EncodeProcess  # noqa: E402
from src.core.encode.encode_progress import EarlyStopJudge, ProgressSample  # noqa: E402
from src.core.encode.encode_state import EncodeState  # noqa: E402
from src.core.encode.stream_layout import parse_stream_layout  # noqa: E402
from src.core.resolution_tiers import (  # noqa: E402
    RESOLUTION_TIER_BY_KEY,
    build_scale_expression,
    calc_scaled_dimensions,
)
from src.service.encode.encode_events import EVENT_PROGRESS, EVENT_STATE, EncodeEvent  # noqa: E402
from src.service.encode.encode_history import EncodeHistory  # noqa: E402
from src.service.encode.encode_job import EncodeJob, EncodeSettings, create_batch  # noqa: E402
from src.service.encode.encode_ports import EncodeProcessLike  # noqa: E402
from src.service.encode.encode_service import EncodeRunner  # noqa: E402

VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mkv", ".mov", ".avi", ".wmv", ".ts"})
PROBE_ARGS: tuple[str, ...] = ("-show_streams", "-show_format")
OUTPUT_DIR_PREFIX: str = "out_"
RUN_DIR_NAME: str = "runs"
INPUT_DIR_NAME: str = "input"
DISK_SPACE_RATIO: float = 1.1
PRESET_COUNT: int = 6
CONCURRENCY_CAP: int = 4
TRAJECTORY_KEY: str = "trajectory"
PROGRESS_DUMP_SUFFIX: str = "_progress"
SIMULATE_OUTPUT_NAME: str = "simulate.json"
DISCARD_RATIO: float = 1.0
DEFAULT_MIN_PROGRESS: tuple[float, ...] = (0.05, 0.10, 0.15, 0.20, 0.25, 0.30)
DEFAULT_MARGINS: tuple[float, ...] = (1.00, 1.05, 1.10, 1.20)
DEFAULT_INTERVALS_SEC: tuple[float, ...] = (1.0, 2.0, 5.0, 10.0)

HWACCEL_FLAG: str = "-hwaccel"
HWACCEL_OUTPUT_FLAG: str = "-hwaccel_output_format"
INPUT_FLAG: str = "-i"
FILTER_FLAG: str = "-filter:v:0"
PIX_FMT_FLAG: str = "-pix_fmt"
METADATA_MARKER_FLAG: str = "-map_metadata"
GPU_PIXEL_FORMAT: str = "nv12"
SCALE_PATTERN: re.Pattern[str] = re.compile(r"^scale='(?P<w>.*)':'(?P<h>.*)'$")
DECODE_AUTO: str = "auto"
DECODE_CPU: str = "cpu"
DECODE_GPU_CPU: str = "gpu_cpu"
DECODE_GPU_GPU: str = "gpu_gpu"
DECODE_CHOICES: tuple[str, ...] = (DECODE_AUTO, DECODE_CPU, DECODE_GPU_CPU, DECODE_GPU_GPU)
PRIORITY_NORMAL: str = "normal"


@dataclass(frozen=True, slots=True)
class LabelSpec:
    """실측 라벨 하나의 인코더, 품질값, 축소 여부"""

    encoder: str
    quality: float
    scaled: bool


LABELS: dict[str, LabelSpec] = {
    "nvenc_cq22": LabelSpec("hevc_nvenc", 22.0, False),
    "nvenc_cq26": LabelSpec("hevc_nvenc", 26.0, False),
    "nvenc_1080p": LabelSpec("hevc_nvenc", 22.0, True),
    "x265_cq22": LabelSpec("libx265", 22.0, False),
    "x265_cq26": LabelSpec("libx265", 26.0, False),
    "x265_1080p": LabelSpec("libx265", 22.0, True),
}


def _input_videos(input_dir: Path) -> list[str]:
    """작업 폴더 입력 사본의 영상 파일 이름 목록(정렬)"""
    return sorted(p.name for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS)


def cmd_prepare(args: argparse.Namespace) -> None:
    """원본 폴더의 영상을 작업 폴더로 복사하고 필요한 여유 공간을 검사"""
    clips = Path(args.clips)
    work = Path(args.work)
    names = sorted(p.name for p in clips.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS)
    total = sum((clips / n).stat().st_size for n in names)
    required = int(total * args.presets * DISK_SPACE_RATIO)
    work.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(work).free
    print(f"입력 {len(names)}개, 총 {total} 바이트, 필요 여유 {required} 바이트, 가용 {free} 바이트")
    if free < required:
        raise SystemExit("여유 공간이 부족해 중단합니다")
    input_dir = work / INPUT_DIR_NAME
    input_dir.mkdir(exist_ok=True)
    for name in names:
        target = input_dir / name
        if target.exists() and target.stat().st_size == (clips / name).stat().st_size:
            continue
        shutil.copy2(clips / name, target)
    print(f"복사 완료: {input_dir}")


def _rewrite_pair(args: list[str], flag: str, value: str | None) -> list[str]:
    """입력 앞 디코딩 옵션에서 플래그를 바꾸거나 제거하고, 없으면 입력 앞에 추가"""
    out = list(args)
    if flag in out:
        idx = out.index(flag)
        del out[idx : idx + 2]
        if value is None:
            return out
        out[idx:idx] = [flag, value]
        return out
    if value is None:
        return out
    input_idx = out.index(INPUT_FLAG)
    out[input_idx:input_idx] = [flag, value]
    return out


def rewrite_args(args: Sequence[str], *, decode: str) -> list[str]:
    """디코딩 구성과 키프레임 강제 옵션을 바꾼 FFmpeg 인자 목록을 만든다

    - auto: 기본 인자 그대로(HEVC, AV1만 하드웨어 자동)
    - cpu: 하드웨어 디코딩 옵션 없음
    - gpu_cpu: 모든 입력을 NVDEC으로 디코딩하고 결과를 시스템 메모리로 받아 CPU 필터 사용
    - gpu_gpu: NVDEC 프레임을 GPU에 둔 채 scale_cuda 필터 사용
    """
    out = list(args)
    if decode == DECODE_AUTO:
        return out
    if decode == DECODE_CPU:
        return _rewrite_pair(out, HWACCEL_FLAG, None)
    if decode == DECODE_GPU_CPU:
        return _rewrite_pair(out, HWACCEL_FLAG, "cuda")
    if decode == DECODE_GPU_GPU:
        out = _rewrite_pair(out, HWACCEL_FLAG, "cuda")
        out = _rewrite_pair(out, HWACCEL_OUTPUT_FLAG, "cuda")
        # - GPU 프레임에 yuv420p를 지정하면 NVENC 열기가 실패하므로 pix_fmt를 빼고 scale_cuda로 nv12 변환
        out = _rewrite_pair(out, PIX_FMT_FLAG, None)
        if FILTER_FLAG in out:
            idx = out.index(FILTER_FLAG) + 1
            match = SCALE_PATTERN.match(out[idx])
            if match is None:
                raise ValueError(f"scale 식을 해석하지 못했습니다: {out[idx]}")
            out[idx] = f"scale_cuda=w='{match.group('w')}':h='{match.group('h')}':format={GPU_PIXEL_FORMAT}"
            return out
        marker = out.index(METADATA_MARKER_FLAG)
        out[marker:marker] = [FILTER_FLAG, f"scale_cuda=format={GPU_PIXEL_FORMAT}"]
        return out
    raise ValueError(f"알 수 없는 디코딩 구성: {decode}")


def _progress_dump_path(args: Sequence[str], dump_dir: Path) -> Path:
    """FFmpeg 인자의 입력 파일 이름으로 진행 줄 덤프 파일 경로를 정함"""
    source = args[args.index(INPUT_FLAG) + 1]
    return dump_dir / f"{Path(source).name}.progress.txt"


def make_factory(
    decode: str, dump_dir: Path | None = None
) -> Callable[[Sequence[str], Callable[[str], None]], EncodeProcessLike]:
    """인자를 재작성해 FFmpeg 프로세스를 만드는 공장. dump_dir이 있으면 진행 줄 원본을 파일에 덧붙임"""

    def factory(args: Sequence[str], on_line: Callable[[str], None]) -> EncodeProcessLike:
        rewritten = rewrite_args(args, decode=decode)
        if dump_dir is None:
            return EncodeProcess(rewritten, on_progress_line=on_line)
        dump_path = _progress_dump_path(args, dump_dir)

        def dump_and_forward(line: str) -> None:
            with dump_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
            on_line(line)

        return EncodeProcess(rewritten, on_progress_line=dump_and_forward)

    return factory


def build_jobs(input_dir: Path, label: LabelSpec, names: Sequence[str], purpose: GatePurpose) -> list[EncodeJob]:
    """라벨 설정으로 계획 입력 목록을 만든다. 기본 목적은 무결성 기준(KEYFRAME_FIX), 절약 실측은 SAVING"""
    tier = RESOLUTION_TIER_BY_KEY["1080p"]
    jobs: list[EncodeJob] = []
    for name in names:
        path = input_dir / name
        props = extract_video_props(str(path), name, False)
        stat = path.stat()
        output_size = calc_scaled_dimensions(props.width, props.height, tier) if label.scaled else None
        jobs.append(
            EncodeJob(
                filename=name,
                root_dir=str(input_dir),
                source_path=str(path),
                source_size=stat.st_size,
                source_mtime_ns=stat.st_mtime_ns,
                source_duration_sec=props.duration,
                source_ext=path.suffix.lstrip(".").lower(),
                fps=props.fps,
                quality=label.quality,
                purpose=purpose,
                output_size=output_size,
                scale_filter=build_scale_expression(tier) if label.scaled else None,
                maxrate_kbps=tier.max_bitrate_kbps if label.scaled else None,
            )
        )
    return jobs


def _iso_seconds(text: str | None) -> float | None:
    if not text:
        return None
    return datetime.fromisoformat(text).timestamp()


def run_settings(label: LabelSpec, output_dirname: str, concurrency: int) -> EncodeSettings:
    """측정 실행 배치의 설정 사본. 인자 판은 배치를 만드는 시점의 현행 값을 기록"""
    return EncodeSettings(
        encoder=label.encoder,
        container_policy="keep",
        result_policy=RESULT_POLICY_SEPARATE,
        archive_dirname="_원본보관",
        output_dirname=output_dirname,
        name_conflict="skip",
        process_priority=PRIORITY_NORMAL,
        ffmpeg_path="",
        ffprobe_path="",
        concurrent_jobs=concurrency,
        prevent_sleep=True,
        after_complete="none",
        # - 새 배치는 현행 인자 판을 기록해, 나중에 이어서 인코딩할 때 옛 판으로 오인해 제외하지 않게 함
        args_revision=encoder_specs.ENCODE_ARGS_REVISION,
    )


def cmd_run(args: argparse.Namespace) -> None:
    """라벨 하나를 실제 EncodeRunner로 배치 실행하고 항목별 결과를 JSON으로 저장"""
    work = Path(args.work)
    input_dir = work / INPUT_DIR_NAME
    run_dir = work / RUN_DIR_NAME
    run_dir.mkdir(parents=True, exist_ok=True)
    label = LABELS[args.label]
    names = [n.strip() for n in args.only.split(",") if n.strip()] if args.only else _input_videos(input_dir)
    jobs = build_jobs(input_dir, label, names, GatePurpose(args.purpose))
    dump_dir: Path | None = None
    if args.dump_progress:
        dump_dir = run_dir / f"{args.name}{PROGRESS_DUMP_SUFFIX}"
        dump_dir.mkdir(parents=True, exist_ok=True)
    output_dirname = f"{OUTPUT_DIR_PREFIX}{args.name}"
    stale_output = input_dir / output_dirname
    if stale_output.exists():
        shutil.rmtree(stale_output)
    db_path = run_dir / f"{args.name}.sqlite3"
    if db_path.exists():
        db_path.unlink()
    settings = run_settings(label, output_dirname, args.concurrency)
    history = EncodeHistory(str(db_path))
    batch_id = create_batch(history, settings, str(input_dir), jobs)

    trajectories: dict[str, list[list[float | int | None]]] = {}
    trajectory_lock = threading.Lock()

    def on_event(event: EncodeEvent) -> None:
        if event.kind == EVENT_STATE and event.state is not None:
            print(f"[{args.name}] {event.state.value} {Path(event.source_path).name} {event.reason}", flush=True)
        elif event.kind == EVENT_PROGRESS and event.sample is not None:
            point: list[float | int | None] = [
                event.elapsed_sec,
                event.sample.out_time_sec,
                event.sample.total_size_bytes,
                event.projected_bytes,
            ]
            with trajectory_lock:
                trajectories.setdefault(Path(event.source_path).name, []).append(point)

    runner = EncodeRunner(
        history,
        settings,
        process_factory=make_factory(args.decode, dump_dir),
        on_event=on_event,
        cpu_count=os.cpu_count() or 1,
    )
    started = time.perf_counter()
    runner.run(batch_id)
    elapsed = time.perf_counter() - started
    rows = history.list_items(batch_id)
    history.close()
    items = [
        {
            "filename": Path(row.source_path).name,
            "state": row.state.value,
            "reason": row.reason,
            "output_path": row.output_path,
            "output_size": row.output_size,
            "source_size": row.source_size,
            "source_duration_sec": next(j.source_duration_sec for j in jobs if j.source_path == row.source_path),
            "decode_retry": row.decode_retry,
            "started_at": row.started_at,
            "ended_at": row.ended_at,
            "item_sec": (
                (_iso_seconds(row.ended_at) or 0.0) - (_iso_seconds(row.started_at) or 0.0)
                if row.started_at and row.ended_at
                else None
            ),
            TRAJECTORY_KEY: trajectories.get(Path(row.source_path).name, []),
            "early_stop_progress": row.early_stop_progress,
            "early_stop_estimate_bytes": row.early_stop_estimate_bytes,
        }
        for row in rows
    ]
    report = {
        "name": args.name,
        "label": args.label,
        "decode": args.decode,
        "concurrency": args.concurrency,
        "encoder": label.encoder,
        "count": len(jobs),
        "elapsed_sec": round(elapsed, 2),
        "items": items,
    }
    (run_dir / f"{args.name}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    done = sum(1 for i in items if i["state"] == EncodeState.DONE.value)
    print(f"== {args.name}: 완료 {done}/{len(items)}, 배치 경과 {elapsed:.1f}초", flush=True)


def cmd_gate(args: argparse.Namespace) -> None:
    """실행 결과 전체에 사후 게이트 판정을 독립 계산(무결성, 처리 표식, 절약 기준)"""
    work = Path(args.work)
    input_dir = work / INPUT_DIR_NAME
    report = json.loads((work / RUN_DIR_NAME / f"{args.run}.json").read_text(encoding="utf-8"))
    counts: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    for item in report["items"]:
        output = item["output_path"]
        if not output or not os.path.exists(output):
            continue
        source = input_dir / item["filename"]
        layout = parse_stream_layout(run_ffprobe(str(source), extra_args=PROBE_ARGS))
        container = Path(output).suffix.lstrip(".").lower()
        expected = sum(
            1 for action in plan_stream_actions(layout, container) if action.action != ACTION_DROP
        )
        out_probe = run_ffprobe(output, extra_args=PROBE_ARGS)
        summary = summarize_probe(out_probe)
        out_size = os.path.getsize(output)
        verdicts = {}
        for purpose in (GatePurpose.SAVING, GatePurpose.KEYFRAME_FIX):
            verdict = judge_result(
                output=summary,
                expected_stream_count=expected,
                source_duration_sec=item["source_duration_sec"],
                source_size_bytes=item["source_size"],
                output_size_bytes=out_size,
                purpose=purpose,
            )
            verdicts[purpose.value] = verdict.value
            key = f"{purpose.value}:{verdict.value}"
            counts[key] = counts.get(key, 0) + 1
        rows.append(
            {
                "filename": item["filename"],
                "container": container,
                "expected_streams": expected,
                "output_streams": summary.stream_count,
                "source_sec": round(item["source_duration_sec"], 3),
                "output_sec": round(summary.duration_sec, 3),
                "has_tag": summary.has_encode_tag,
                "verdicts": verdicts,
                "source_size": item["source_size"],
                "output_size": out_size,
            }
        )
    out_path = work / RUN_DIR_NAME / f"{args.run}.gate.json"
    out_path.write_text(json.dumps({"counts": counts, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    for key in sorted(counts):
        print(f"{key}: {counts[key]}")
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))


@dataclass(frozen=True, slots=True)
class TrajectoryPoint:
    """진행 궤적의 한 점: 경과 시간(일시중지 제외)과 FFmpeg 진행 샘플"""

    elapsed_sec: float
    sample: ProgressSample


@dataclass(frozen=True, slots=True)
class ItemTrace:
    """실행 항목 하나의 마지막 시도 궤적과 최종 결과 크기"""

    run: str
    filename: str
    source_size: int
    final_size: int
    source_duration_sec: float
    full_sec: float
    points: tuple[TrajectoryPoint, ...]

    @property
    def discarded(self) -> bool:
        """끝까지 돌렸을 때 절약 목적 게이트가 폐기할 결과인지(결과 크기 >= 원본 크기)"""
        return self.final_size >= self.source_size * DISCARD_RATIO


@dataclass(frozen=True, slots=True)
class Stop:
    """조기 중단 판정: 중단 시점의 경과 시간, 진행 비율, 추정 최종 크기"""

    elapsed_sec: float
    progress: float
    estimate_bytes: float


@dataclass(frozen=True, slots=True)
class ComboResult:
    """상수 조합 하나의 집계 결과"""

    min_progress: float
    margin: float
    interval_sec: float
    stops: int
    caught: int
    false_stops: int
    saved_sec: float
    saved_ratio: float
    median_stop_progress: float | None


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _sample_of(row: list[Any]) -> ProgressSample:
    """저장된 궤적 한 줄을 진행 샘플로 되돌림"""
    return ProgressSample(
        frame=None,
        fps=None,
        quality=None,
        bitrate_kbps=None,
        total_size_bytes=None if row[2] is None else int(row[2]),
        out_time_sec=_optional_float(row[1]),
        speed=None,
        finished=False,
    )


def build_trace(run: str, item: dict[str, Any]) -> ItemTrace | None:
    """완료 항목의 궤적에서 마지막 시도 구간만 남겨 진행 점을 만듦. 완료가 아니거나 궤적이 없으면 None

    - 디코딩 재시도가 있으면 경과 시간이 0부터 다시 시작하므로 마지막 감소 지점 이후만 사용
    """
    raw: list[list[Any]] = item.get(TRAJECTORY_KEY) or []
    if item["state"] != EncodeState.DONE.value or not raw or item["output_size"] is None:
        return None
    start = 0
    for index in range(1, len(raw)):
        if raw[index][0] < raw[index - 1][0]:
            start = index
    return ItemTrace(
        run=run,
        filename=item["filename"],
        source_size=int(item["source_size"]),
        final_size=int(item["output_size"]),
        source_duration_sec=float(item["source_duration_sec"]),
        full_sec=float(raw[-1][0]),
        points=tuple(TrajectoryPoint(elapsed_sec=float(row[0]), sample=_sample_of(row)) for row in raw[start:]),
    )


def first_stop(trace: ItemTrace, min_progress: float, margin: float, interval_sec: float) -> Stop | None:
    """서비스와 같은 판정 함수(EarlyStopJudge)에 격자 상수를 넣어 중단 시점을 찾음"""
    judge = EarlyStopJudge(
        source_size=trace.source_size,
        duration_sec=trace.source_duration_sec,
        min_progress=min_progress,
        margin=margin,
        recheck_sec=interval_sec,
    )
    for point in trace.points:
        hit = judge.observe(point.sample, point.elapsed_sec)
        if hit is not None:
            return Stop(point.elapsed_sec, hit.progress, float(hit.estimate_bytes))
    return None


def evaluate_combo(traces: Sequence[ItemTrace], min_progress: float, margin: float, interval_sec: float) -> ComboResult:
    """상수 조합 하나를 전체 항목에 적용해 포착, 오중단, 절약을 집계"""
    stops: list[tuple[ItemTrace, Stop]] = []
    for trace in traces:
        stop = first_stop(trace, min_progress, margin, interval_sec)
        if stop is not None:
            stops.append((trace, stop))
    caught = sum(1 for trace, _ in stops if trace.discarded)
    total_sec = sum(trace.full_sec for trace in traces)
    saved_sec = sum(trace.full_sec - stop.elapsed_sec for trace, stop in stops)
    median = statistics.median([stop.progress for _, stop in stops]) if stops else None
    return ComboResult(
        min_progress=min_progress,
        margin=margin,
        interval_sec=interval_sec,
        stops=len(stops),
        caught=caught,
        false_stops=len(stops) - caught,
        saved_sec=round(saved_sec, 2),
        saved_ratio=round(saved_sec / total_sec, 4) if total_sec > 0 else 0.0,
        median_stop_progress=round(median, 3) if median is not None else None,
    )


def cmd_simulate(args: argparse.Namespace) -> None:
    """저장된 진행 궤적에 상수 격자를 적용하고 조합별 포착, 오중단, 절약을 출력"""
    work = Path(args.work)
    by_key: dict[tuple[str, str], ItemTrace] = {}
    for name in args.runs:
        report = json.loads((work / RUN_DIR_NAME / f"{name}.json").read_text(encoding="utf-8"))
        for item in report["items"]:
            trace = build_trace(name, item)
            if trace is not None:
                by_key[(report["label"], item["filename"])] = trace
    traces = list(by_key.values())
    discards = sum(1 for trace in traces if trace.discarded)
    print(f"대상 {len(traces)}개, 끝까지 돌렸을 때 폐기 {discards}개(결과 >= 원본)")
    results = [
        evaluate_combo(traces, min_progress, margin, interval_sec)
        for min_progress in args.min_progress
        for margin in args.margins
        for interval_sec in args.intervals
    ]
    results.sort(key=lambda r: (r.false_stops > 0, -r.caught, -r.saved_ratio))
    print("최소진행  여유  재확인초 | 중단  포착  오중단  절약초(비율)      중단시점 진행(중앙값)")
    for r in results:
        median = f"{r.median_stop_progress:.3f}" if r.median_stop_progress is not None else "-"
        print(
            f"{r.min_progress:>7.2f} {r.margin:>5.2f} {r.interval_sec:>7.1f} | "
            f"{r.stops:>4} {r.caught:>5} {r.false_stops:>6} {r.saved_sec:>9.1f}({r.saved_ratio:>6.1%}) {median:>12}"
        )
    out_path = work / RUN_DIR_NAME / SIMULATE_OUTPUT_NAME
    payload = {"items": len(traces), "discards": discards, "results": [asdict(r) for r in results]}
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def _float_list(text: str) -> tuple[float, ...]:
    """쉼표로 구분한 실수 목록을 튜플로 변환"""
    return tuple(float(part) for part in text.split(",") if part.strip())


def _run_name_list(text: str) -> tuple[str, ...]:
    """쉼표로 구분한 실행 이름 목록을 튜플로 변환"""
    return tuple(part.strip() for part in text.split(",") if part.strip())


def build_parser() -> argparse.ArgumentParser:
    """명령줄 인자 파서(하위 명령별 필수 인자 정의)"""
    parser = argparse.ArgumentParser(description="재인코딩 실측 스크립트(계획서 5.3절 커밋 4)")
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser("prepare", help="원본 클립을 작업 폴더로 복사하고 여유 공간 검사")
    prep.add_argument("--clips", required=True)
    prep.add_argument("--work", required=True)
    prep.add_argument("--presets", type=int, default=PRESET_COUNT)
    prep.set_defaults(func=cmd_prepare)

    run = sub.add_parser("run", help="라벨 하나를 EncodeRunner로 배치 실행")
    run.add_argument("--work", required=True)
    run.add_argument("--label", required=True, choices=sorted(LABELS))
    run.add_argument("--concurrency", type=int, required=True)
    run.add_argument("--decode", choices=DECODE_CHOICES, default=DECODE_AUTO)
    run.add_argument("--only", default="")
    run.add_argument("--purpose", choices=[p.value for p in GatePurpose], default=GatePurpose.KEYFRAME_FIX.value)
    run.add_argument("--dump-progress", action="store_true", help="진행 줄 원본을 실행 이름 폴더에 저장")
    run.add_argument("--name", required=True)
    run.set_defaults(func=cmd_run)

    gate = sub.add_parser("gate", help="실행 결과에 사후 게이트 판정을 독립 계산")
    gate.add_argument("--work", required=True)
    gate.add_argument("--run", required=True)
    gate.set_defaults(func=cmd_gate)

    sim = sub.add_parser("simulate", help="저장된 진행 궤적에 조기 중단 상수 격자를 적용")
    sim.add_argument("--work", required=True)
    sim.add_argument("--runs", type=_run_name_list, required=True, help="쉼표로 구분한 실행 이름")
    sim.add_argument("--min-progress", type=_float_list, default=",".join(map(str, DEFAULT_MIN_PROGRESS)))
    sim.add_argument("--margins", type=_float_list, default=",".join(map(str, DEFAULT_MARGINS)))
    sim.add_argument("--intervals", type=_float_list, default=",".join(map(str, DEFAULT_INTERVALS_SEC)))
    sim.set_defaults(func=cmd_simulate)
    return parser


def main() -> None:
    """명령줄 진입점"""
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

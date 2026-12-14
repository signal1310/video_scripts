"""대표 구간 샘플의 화질 측정: 지표 명령, 임시 폴더, VMAF 실패 시 SSIM 재측정

- 지표 명령은 `quality_probe`의 필터 구성과 로그 파서를 재사용하고 별도 파서를 두지 않음
- 샘플 인코딩은 공용 엔진(`run_sample_pass`)과 본 인코딩 인자 빌더를 그대로 재사용
- 측정 자원(실행 파일, 프로세스 팩토리, 지표 실행기, 취소 신호, 제어, 배치)은 `ProbeRuntime`이 보유
- 산출물은 임시 폴더에만 쓰고 지표 측정이 끝나면 폴더째 지움
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from src.core.analysis.frame_analysis import VMAF_SUBSAMPLE
from src.core.analysis.frame_analysis_runner import ProcessStderrRunner
from src.core.command_history import STAGE_FRAME_ANALYSIS, STAGE_VMAF, command_scope
from src.core.encode.encode_plan import EncodePlan
from src.core.encode.ffmpeg_command import build_sample_ffmpeg_args
from src.core.evaluation.sample_tuner import (
    CAUSE_CANCELLED,
    CAUSE_NO_METRIC,
    CAUSE_NO_SEGMENTS,
    CAUSE_SEGMENTS_FAILED,
    CAUSE_TIME_BUDGET,
    QualityProbe,
    TuneTarget,
    probe_passes,
)
from src.core.models import ActiveFrame
from src.core.quality_probe import (
    LOG_NAME_SSIM,
    LOG_NAME_VMAF,
    METRIC_SSIM,
    METRIC_VMAF,
    VMAF_MODEL_DEFAULT,
    build_segment_metric_filter,
    parse_ssim_stats,
    parse_vmaf_log,
    vmaf_model_for,
)
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_ports import ProcessFactory
from src.service.encode.encode_sample_engine import run_sample_pass, sample_segment_path
from src.service.encode.encode_trace import EV_END, identity_of, trace

SAMPLE_TUNER_TEMP_PREFIX: str = "d18_tuner_"
BITS_PER_BYTE: int = 8
BITS_PER_KBIT: int = 1000


@dataclass(frozen=True, slots=True)
class ProbeRuntime:
    """프로브 한 번을 재는 동안 유지되는 실행 자원 묶음"""

    ffmpeg_exec: str
    process_factory: ProcessFactory
    metric_runner: Callable[[list[str], str], tuple[int, str]]
    cancel_event: threading.Event | None
    control: PauseControl | None
    batch_id: int
    process_priority: str | None


def probe_bitrate_kbps(total_bytes: int, sample_duration_sec: float) -> float:
    """샘플 바이트 합계를 샘플 길이로 나눈 비트레이트(kbps). 길이를 모르면 0"""
    if total_bytes <= 0 or sample_duration_sec <= 0:
        return 0.0
    return total_bytes * BITS_PER_BYTE / BITS_PER_KBIT / sample_duration_sec


def build_segment_metric_command(
    *,
    ffmpeg_executable: str,
    distorted_path: str,
    reference_path: str,
    start_sec: float,
    duration_sec: float,
    metric: str,
    model: str,
    log_name: str,
    n_subsample: int = 0,
    crop_filter: str | None = None,
    upscale_size: tuple[int, int] | None = None,
) -> list[str]:
    """샘플 구간 결과와 원본 같은 구간의 지표를 재는 FFmpeg 인자 목록

    - 기준 입력에만 시크와 길이를 붙여 원본 전체를 읽지 않음
    - 샘플은 계획의 크롭과 축소를 거쳤으므로 기준에 같은 크롭을 적용하고, 축소 샘플은 기준 크기로 되돌려 비교
    - 필터 문자열은 `quality_probe.build_segment_metric_filter`를 그대로 씀
    """
    return [
        ffmpeg_executable,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-i",
        distorted_path,
        "-ss",
        f"{start_sec:.3f}",
        "-t",
        f"{duration_sec:.3f}",
        "-i",
        reference_path,
        "-lavfi",
        build_segment_metric_filter(
            metric,
            model=model,
            log_name=log_name,
            n_subsample=n_subsample,
            crop_filter=crop_filter,
            upscale_size=upscale_size,
        ),
        "-f",
        "null",
        "-",
    ]


def crop_size(crop_filter: str | None) -> tuple[int, int] | None:
    """crop 필터 문자열의 결과 화소 크기. 필터가 없거나 형식이 다르면 None"""
    if not crop_filter:
        return None
    frame = ActiveFrame.from_crop_filter(crop_filter)
    return None if frame is None else (frame.width, frame.height)


def _median(values: Sequence[float]) -> float | None:
    """측정값 목록의 중앙값. 값이 없으면 None"""
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def measure_segment_metric(
    *,
    runner: Callable[[list[str], str], tuple[int, str]],
    command: list[str],
    work_dir: str,
    metric: str,
    log_name: str,
    source_path: str = "",
) -> float | None:
    """한 구간의 지표를 재고 로그를 파싱. 명령 실패나 로그 부재는 None

    - 파싱은 `quality_probe`의 로그 파서를 그대로 씀
    - 지표 명령은 `command_scope`로 감싸 대상과 원본 경로를 원본 영상으로 남김(샘플 산출물 이름이 아니라)
    """
    log_path = os.path.join(work_dir, log_name)
    if os.path.exists(log_path):
        os.remove(log_path)
    stage = STAGE_VMAF if metric == METRIC_VMAF else STAGE_FRAME_ANALYSIS
    with command_scope(stage, command, target=source_path, source_path=source_path) as handle:
        exit_code = runner(command, work_dir)[0]
        handle.exit_code = exit_code
    if exit_code != 0 or not os.path.exists(log_path):
        return None
    with open(log_path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    if metric == METRIC_VMAF:
        return parse_vmaf_log(text)
    stats = parse_ssim_stats(text)
    return None if stats is None else stats.score


def _metric_scores(
    runtime: ProbeRuntime,
    *,
    segments: Sequence[tuple[float, float]],
    tmp_dir: str,
    source_path: str,
    metric: str,
    model: str,
    stop: Callable[[], bool] | None = None,
    crop_filter: str | None = None,
    upscale_size: tuple[int, int] | None = None,
) -> tuple[list[float], bool]:
    """구간별 지표 점수 목록과 중단 여부. 중단되면 그때까지의 점수만 돌려줌

    - 왜곡 입력은 샘플 엔진이 남긴 구간 산출물 경로를 같은 함수로 만들어 읽음
    - VMAF는 화질 분석과 같은 프레임 표본화 간격을 쓰고 SSIM은 모든 프레임을 잼
    - `stop`(취소, 제한 시간 초과)이 참이 되면 다음 구간 지표를 시작하지 않고 즉시 멈춤
    """
    log_name = LOG_NAME_VMAF if metric == METRIC_VMAF else LOG_NAME_SSIM
    scores: list[float] = []
    filename = identity_of(source_path)
    for index, (start_sec, duration_sec) in enumerate(segments):
        if stop is not None and stop():
            return scores, True
        started = time.monotonic()
        try:
            score = measure_segment_metric(
                runner=runtime.metric_runner,
                command=build_segment_metric_command(
                    ffmpeg_executable=runtime.ffmpeg_exec,
                    distorted_path=sample_segment_path(tmp_dir, index),
                    reference_path=source_path,
                    start_sec=start_sec,
                    duration_sec=duration_sec,
                    metric=metric,
                    model=model,
                    log_name=log_name,
                    n_subsample=VMAF_SUBSAMPLE,
                    crop_filter=crop_filter,
                    upscale_size=upscale_size,
                ),
                work_dir=tmp_dir,
                metric=metric,
                log_name=log_name,
                source_path=source_path,
            )
        except TimeoutError:
            trace(runtime.batch_id, filename, "probe_metric", event=EV_END, end="budget",
                  metric=metric, index=index, sec=round(time.monotonic() - started, 2))
            return scores, True
        trace(runtime.batch_id, filename, "probe_metric", event=EV_END,
              end="ok" if score is not None else "fail",
              metric=metric, index=index, start_sec=start_sec, sec=round(time.monotonic() - started, 2),
              score=score)
        if score is not None:
            scores.append(score)
    return scores, False


def measure_probe(
    runtime: ProbeRuntime,
    *,
    plan: EncodePlan,
    segments: Sequence[tuple[float, float]],
    quality: float,
    has_vmaf: bool = True,
    reference_size: tuple[int, int] | None = None,
    stop: Callable[[], bool] | None = None,
    index: int = 0,
    target: TuneTarget | None = None,
) -> QualityProbe:
    """품질값 하나의 표본을 만듭니다: 구간별 샘플 인코딩 뒤 VMAF(없으면 SSIM) 중앙값

    - 산출물은 임시 폴더에만 쓰고 지표 측정이 끝나면 폴더째 지움
    - 취소되면 점수 없는 프로브를 돌려주고 다음 탐색이 멈추게 함
    - VMAF 측정이 모두 실패하면 같은 산출물로 SSIM을 재서 대체(결정 18의 지표 우선순위)
    - `control`이 있으면 샘플 프로세스 묶음을 실행 항목으로 등록해 일시중지와 중지가 전파됨
    - `reference_size`는 크롭을 적용한 원본 화소 크기. 지표 모델 선택과 축소 샘플 되돌리기에 씀
    - `process_priority`가 있으면 정밀 결정 샘플도 본 인코딩과 같은 우선순위로 시작
    - `stop`이 참이 되면(취소, 제한 시간 초과) SSIM 대체나 뒤 구간 지표 없이 점수 없는 프로브를 돌려줌
    - `index`와 `target`은 추적 줄에 프로브 차례와 합격 기준을 적는 데 씀
    """
    batch_id = runtime.batch_id
    filename = identity_of(plan.source_path)
    if not segments or quality <= 0:
        trace(batch_id, filename, "probe", event=EV_END, end="skip", index=index, quality=quality,
              reason="no_segments")
        return QualityProbe(quality=quality, cause=CAUSE_NO_SEGMENTS)
    # - 중단 조건을 주지 않으면 배치 취소 신호만 본다. 비교 경로는 취소만 확인하면 됨
    def _halted() -> bool:
        if stop is not None:
            return stop()
        return runtime.cancel_event is not None and runtime.cancel_event.is_set()
    # - 샘플은 계획의 크롭/축소를 거치므로 crop 뒤 기준 크기에서 모델을 고르고, 축소 샘플만 그 크기로 되돌림
    resolved_reference = crop_size(plan.crop_filter) or reference_size
    model = (
        vmaf_model_for(resolved_reference[0], resolved_reference[1])
        if resolved_reference is not None
        else VMAF_MODEL_DEFAULT
    )
    upscale_size = resolved_reference if plan.scale_filter is not None else None
    crop_filter = plan.crop_filter
    with tempfile.TemporaryDirectory(prefix=SAMPLE_TUNER_TEMP_PREFIX) as tmp_dir:
        sample_started = time.monotonic()
        try:
            outcome = run_sample_pass(
                batch_id=batch_id,
                source_path=plan.source_path,
                plan=plan,
                ffmpeg_exec=runtime.ffmpeg_exec,
                process_factory=runtime.process_factory,
                abort=runtime.cancel_event if runtime.cancel_event is not None else threading.Event(),
                segments=tuple(segments),
                quality=quality,
                build_args=build_sample_ffmpeg_args,
                control=runtime.control,
                temp_prefix=SAMPLE_TUNER_TEMP_PREFIX,
                output_dir=tmp_dir,
                process_priority=runtime.process_priority,
            )
        except (TimeoutError, InterruptedError):
            trace(batch_id, filename, "probe", event=EV_END, end="budget", index=index, quality=quality)
            return QualityProbe(quality=quality, cause=CAUSE_TIME_BUDGET)
        sample_sec = round(time.monotonic() - sample_started, 2)
        if outcome.cancelled or outcome.succeeded_segments < outcome.segment_count:
            trace(batch_id, filename, "probe", event=EV_END,
                  end="cancel" if outcome.cancelled else "fail", index=index, quality=quality,
                  sample_sec=sample_sec, sample_bytes=outcome.total_bytes,
                  segments=outcome.succeeded_segments, total_segments=outcome.segment_count)
            sample_failure = CAUSE_CANCELLED if outcome.cancelled else CAUSE_SEGMENTS_FAILED
            return QualityProbe(quality=quality, cause=sample_failure)
        if stop is not None and stop():
            trace(batch_id, filename, "probe", event=EV_END, end="budget", index=index, quality=quality,
                  sample_sec=sample_sec)
            return QualityProbe(quality=quality, cause=CAUSE_TIME_BUDGET)
        sample_duration = sum(segment[1] for segment in segments)
        vmaf_scores, interrupted = (
            _metric_scores(
                runtime,
                segments=segments,
                tmp_dir=tmp_dir,
                source_path=plan.source_path,
                metric=METRIC_VMAF,
                model=model,
                stop=_halted,
                crop_filter=crop_filter,
                upscale_size=upscale_size,
            )
            if has_vmaf
            else ([], False)
        )
        # - 취소나 제한 시간 초과로 끊긴 프로브는 SSIM으로 대체하지 않고 점수 없이 끝냄
        if interrupted:
            trace(batch_id, filename, "probe", event=EV_END, end="budget", index=index, quality=quality,
                  metric=METRIC_VMAF, sample_sec=sample_sec)
            return QualityProbe(quality=quality, cause=CAUSE_TIME_BUDGET)
        ssim_scores, ssim_interrupted = (
            ([], False)
            if vmaf_scores
            else _metric_scores(
                runtime,
                segments=segments,
                tmp_dir=tmp_dir,
                source_path=plan.source_path,
                metric=METRIC_SSIM,
                model=model,
                stop=_halted,
                crop_filter=crop_filter,
                upscale_size=upscale_size,
            )
        )
        if ssim_interrupted:
            trace(batch_id, filename, "probe", event=EV_END, end="budget", index=index, quality=quality,
                  metric=METRIC_SSIM, sample_sec=sample_sec)
            return QualityProbe(quality=quality, cause=CAUSE_TIME_BUDGET)
        probe = QualityProbe(
            quality=quality,
            vmaf=_median(vmaf_scores),
            ssim=_median(ssim_scores),
            bitrate_kbps=probe_bitrate_kbps(outcome.total_bytes, sample_duration),
            cause="" if vmaf_scores or ssim_scores else CAUSE_NO_METRIC,
        )
        trace(batch_id, filename, "probe", event=EV_END, end="ok", index=index, quality=quality,
              sample_sec=sample_sec, sample_bytes=outcome.total_bytes,
              bitrate_kbps=probe.bitrate_kbps, scores=",".join(f"{score:.3f}" for score in vmaf_scores or ssim_scores),
              metric=METRIC_VMAF if vmaf_scores else METRIC_SSIM,
              median=probe.vmaf if vmaf_scores else probe.ssim,
              passes=None if target is None else probe_passes(probe, target))
        return probe


def build_process_runner(
    cancel_event: threading.Event | None,
    *,
    timeout_sec: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Callable[[list[str], str], tuple[int, str]]:
    """stderr를 쓰는 FFmpeg 실행기. 취소 신호와 남은 시간을 넘겨 실행 중인 프로세스를 kill하게 함

    - 지표 명령과 키프레임 스캔처럼 실행기 구성이 같은 호출자가 함께 씀
    """
    return ProcessStderrRunner(cancel_event=cancel_event, timeout_sec=timeout_sec, clock=clock)

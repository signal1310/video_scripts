"""품질값 정밀 결정 실행 서비스: 대표 구간 샘플 인코딩, VMAF/SSIM 측정, 결과 캐시(결정 18)

- 판정은 `src/core/evaluation/sample_tuner.py`의 순수 이진 탐색이 맡고 이 모듈은 실행 조율만 다룸
- 구간 샘플의 화질 측정은 `sample_probe_measurement`가 맡고, 이 모듈은 탐색과 캐시를 조율
- 샘플 인코딩은 공용 엔진(`run_sample_pass`)과 본 인코딩 인자 빌더를 그대로 재사용
- 지표 명령은 `quality_probe`의 필터 구성과 로그 파서를 재사용하고 별도 파서를 두지 않음
- 취소는 `threading.Event`로 전달하며 실행기와 샘플 엔진이 자식 프로세스를 kill함
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Sequence

from src.core.analysis.frame_analysis_runner import ProcessStderrRunner
from src.core.analysis.frame_scan import scan_keyframe_points
from src.core.encode.encode_plan import EncodePlan
from src.core.encode.ffmpeg_command import FFMPEG_EXECUTABLE_DEFAULT, video_identity_args
from src.core.encode.quality_tuning import sample_segments
from src.core.encoder_specs import get_encoder_spec
from src.core.evaluation.sample_tuner import (
    CAUSE_CANCELLED,
    CAUSE_NO_SEGMENTS,
    CAUSE_REFERENCE_SIZE_UNKNOWN,
    CAUSE_TIME_BUDGET,
    REASON_UNMEASURABLE,
    TUNE_MAX_PROBES,
    TUNE_TIME_BUDGET_SEC,
    DownscaleComparison,
    QualityProbe,
    TuneResult,
    TuneTarget,
    compare_downscale,
    search_quality,
    tune_bounds,
)
from src.core.paths import get_data_dir
from src.core.quality_target import PROTECT_CQ_DELTA_MAX
from src.core.sample_points import SegmentQuality, is_invalid_segment
from src.service.analysis_store import ANALYSIS_DB_FILENAME
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_ports import ProcessFactory, default_process_factory
from src.service.encode.encode_trace import EV_END, identity_of, trace
from src.service.encode.sample_probe_measurement import (
    SAMPLE_TUNER_TEMP_PREFIX,
    ProbeRuntime,
    build_metric_runner,
    crop_size,
    measure_probe,
)
from src.service.encode.sample_tuner_cache import (
    CACHE_COLUMNS as CACHE_COLUMNS,
)
from src.service.encode.sample_tuner_cache import (
    SAMPLE_TUNER_TABLE_NAME as SAMPLE_TUNER_TABLE_NAME,
)
from src.service.encode.sample_tuner_cache import (
    SampleTunerCache as SampleTunerCache,
)
from src.service.encode.sample_tuner_cache import (
    SampleTuneRecord as SampleTuneRecord,
)
from src.service.encode.sample_tuner_cache import (
    TuneCacheKey as TuneCacheKey,
)
from src.service.encode.sample_tuner_cache import (
    TuneJob as TuneJob,
)
from src.service.encode.sample_tuner_cache import (
    probes_from_json as probes_from_json,
)
from src.service.encode.sample_tuner_cache import (
    probes_to_json as probes_to_json,
)
from src.service.encode.sample_tuner_cache import (
    record_from_result,
    tune_cache_key,
)
from src.service.encode.sample_tuner_cache import (
    record_to_row as record_to_row,
)
from src.service.encode.sample_tuner_cache import (
    row_to_record as row_to_record,
)
from src.service.encode.sample_tuner_cache import (
    source_fingerprint as source_fingerprint,
)
from src.service.encode.sample_tuner_cache import (
    utc_now_iso as utc_now_iso,
)

# - 결정 18: 대표 구간 2~3개(공통 5지점에서 균등 선택)로 프로브당 비용을 묶음
TUNABLE_SEGMENT_COUNT: int = 3
PLAN_HASH_HEX_DIGITS: int = 16
# - 서명 입력 토큰 구분자. 인자 토큰에 나타나지 않는 문자를 써서 서로 다른 인자 목록이 겹치지 않게 함
PLAN_SIGNATURE_SEPARATOR: str = "\n"
# - 캐시 키 목표 문자열의 필드 구분자와 빈 구간 표기
TARGET_KEY_SEPARATOR: str = "|"
TARGET_KEY_NONE: str = "none"
TARGET_KEY_VMAF: str = "vmaf"
TARGET_KEY_SSIM: str = "ssim"


def plan_signature(plan: EncodePlan) -> str:
    """계획의 실제 인코딩/디코딩 인자를 캐시 키용 짧은 해시로 변환

    - 입력은 `video_identity_args`(디코딩 인자 + 고정 품질 인코딩 인자)와 출력 크기
    - 경로, 품질값, 태그, 컨테이너처럼 인자 값이 같은 변경은 키를 바꾸지 않음
    - 인코더, 픽셀 형식, 프로필, 키프레임 간격, 필터, 최대 비트레이트, 색, 원본 코덱,
      품질 매핑 변경은 실제 인자가 달라져 키가 바뀜
    """
    size = "" if plan.output_size is None else f"{plan.output_size[0]}x{plan.output_size[1]}"
    parts = PLAN_SIGNATURE_SEPARATOR.join((*video_identity_args(plan), size))
    return hashlib.sha256(parts.encode("utf-8")).hexdigest()[:PLAN_HASH_HEX_DIGITS]


def tuning_segments(
    duration_sec: float,
    black_ratios: Sequence[float] | None = None,
) -> tuple[tuple[float, float], ...]:
    """공통 구간 규칙의 후보에서 대표 2~3구간을 고르고 검은 구간을 뺌

    - 20초 미만은 전체 1구간(공통 규칙), 그 밖은 10~90% 안 5지점에서 균등하게 3지점 선택
    - 검은 비율은 화질 분석 결과를 받아 쓰고, 검은 구간을 빼면 남는 구간이 없으면 빈 튜플을 돌려줌
    """
    segments = sample_segments(duration_sec)
    if len(segments) > TUNABLE_SEGMENT_COUNT:
        step = (len(segments) - 1) / (TUNABLE_SEGMENT_COUNT - 1)
        segments = tuple(segments[round(index * step)] for index in range(TUNABLE_SEGMENT_COUNT))
    if black_ratios is None:
        return segments
    kept: list[tuple[float, float]] = []
    for index, segment in enumerate(segments):
        ratio = black_ratios[index] if index < len(black_ratios) else 0.0
        sample = SegmentQuality(start_sec=segment[0], duration_sec=segment[1], black_ratio=ratio)
        if not is_invalid_segment(sample):
            kept.append(segment)
    return tuple(kept)


def tuning_black_ratios(
    source_path: str,
    duration_sec: float,
    *,
    ffmpeg_exec: str = FFMPEG_EXECUTABLE_DEFAULT,
    cancel_event: threading.Event | None = None,
) -> tuple[float, ...] | None:
    """대표 구간별 검은 화면 픽셀 비율을 스캔으로 재서 튜닝 구간 순서에 맞춰 돌려줌

    - 대표 구간 시작 시각의 키프레임 한 장씩만 읽어 같은 순서의 검은 비율을 얻음
    - 원본 파일이 없거나 읽지 못하면 None을 돌려줘 호출자가 검은 구간을 빼지 않고 진행하게 함
    - 가짜 파일로 도는 단위 테스트가 실제 스캔을 타지 않도록 파일 존재를 먼저 확인
    """
    segments = tuning_segments(duration_sec)
    if not segments or not os.path.isfile(source_path):
        return None
    work_dir = tempfile.mkdtemp(prefix=SAMPLE_TUNER_TEMP_PREFIX)
    try:
        scanned = scan_keyframe_points(
            source_path=source_path,
            points=[start for start, _length in segments],
            ffmpeg_executable=ffmpeg_exec,
            runner=ProcessStderrRunner(cancel_event=cancel_event),
            work_dir=work_dir,
            fast_keyframe_seek=True,
            cancel_event=cancel_event,
        )
    except Exception:
        return None
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    ratios = scanned.black_ratios
    if len(ratios) != len(segments):
        return None
    return tuple(ratios)


def tune_quality_for_video(
    *,
    job: TuneJob,
    plan: EncodePlan,
    ffmpeg_exec: str = FFMPEG_EXECUTABLE_DEFAULT,
    process_factory: ProcessFactory | None = None,
    cancel_event: threading.Event | None = None,
    target: TuneTarget | None = None,
    has_vmaf: bool = True,
    black_ratios: Sequence[float] | None = None,
    max_probes: int = TUNE_MAX_PROBES,
    delta_max: float | None = None,
    max_elapsed_sec: float | None = TUNE_TIME_BUDGET_SEC,
    clock: Callable[[], float] = time.monotonic,
    metric_runner: Callable[[list[str], str], tuple[int, str]] | None = None,
    on_probe: Callable[[int, int, float], None] | None = None,
    control: PauseControl | None = None,
    batch_id: int = 0,
    process_priority: str | None = None,
) -> TuneResult:
    """영상 한 개의 품질값 정밀 결정을 실제 샘플 인코딩과 지표 측정으로 수행

    - 구간 선택은 결정 19 공통 규칙(10~90%, 20초 미만 전체, 검은 구간 제외)을 따름
    - 모든 값이 미달인 영상은 게이트 프로브 한 번으로 끝내 예산을 아끼고, 게이트가 통과하면 그 값을 잃지 않음
    - 검은 구간을 빼고 남는 구간이 없으면 샘플 인코딩 없이 측정 불가로 되돌림
    - 취소되면 그때까지 통과한 최고값을 담고 `converged=False`로 돌려줌
    - `delta_max`가 없으면 저화질 보호 기본 한도(`PROTECT_CQ_DELTA_MAX`)를 씀
    - `max_elapsed_sec` 예산을 넘기면 진행 중인 프로브를 중단하고 그때까지의 결과로 멈춤
    - 제한 시간 초과는 이 영상만 멈추는 지역 신호로 처리해 호출자의 배치 취소 신호를 건드리지 않음
    - `metric_runner`를 주면 지표 실행기를 바꿔 끼움(단위 테스트가 FFmpeg 없이 검증)
    - `on_probe`는 프로브를 재기 직전에 (차례, 전체 상한, 품질값)으로 불려 진행 표시에 씀. 전체 상한에는 게이트 프로브 몫을 더함
    - `control`을 주면 정밀 결정 샘플도 일시중지와 중지 대상이 됨
    - 기준 화소 크기를 모르는 축소 계획은 지표를 잴 수 없으므로 샘플 인코딩 전에 측정 불가로 되돌림
    - `process_priority`를 주면 샘플 인코딩을 본 인코딩과 같은 우선순위로 돌림
    """
    resolved_target = target if target is not None else TuneTarget()
    spec = get_encoder_spec(job.encoder)
    integer_scale = spec is not None and spec.integer_scale
    baseline = job.baseline_quality
    low, high = tune_bounds(baseline, **({} if delta_max is None else {"delta_max": delta_max}))
    segments = tuning_segments(job.source_duration_sec, black_ratios)
    if not segments:
        return TuneResult(best_quality=baseline, probes=(), converged=False, reason=REASON_UNMEASURABLE, cause=CAUSE_NO_SEGMENTS)
    # - 기준 크기는 크롭을 적용한 원본 화소 크기. 축소 계획이면 이 크기로 샘플을 되돌려 지표를 잼
    reference_size = (job.width, job.height) if job.width > 0 and job.height > 0 else crop_size(plan.crop_filter)
    # - 옛 작업 JSON을 이어서 인코딩하면 원본 화소 크기가 0으로 복원됨. 축소 샘플을 되돌릴 기준이 없으면
    #   모든 지표가 크기 불일치로 실패하므로 샘플 인코딩을 쓰지 않고 기준 품질값을 유지
    if reference_size is None and plan.scale_filter is not None:
        return TuneResult(best_quality=baseline, probes=(), converged=False, reason=REASON_UNMEASURABLE, cause=CAUSE_REFERENCE_SIZE_UNKNOWN)
    factory = process_factory if process_factory is not None else default_process_factory
    probe_cancel = threading.Event()
    started_at = clock()
    deadline = None if max_elapsed_sec is None else started_at + max_elapsed_sec

    def _remaining() -> float | None:
        return None if deadline is None else deadline - clock()

    def _timed_out() -> bool:
        remaining = _remaining()
        return remaining is not None and remaining <= 0

    def _cancelled() -> bool:
        """배치 취소나 제한 시간 초과로 이 프로브를 멈출지. 배치 취소는 지역 신호로만 옮겨 담음"""
        if cancel_event is not None and cancel_event.is_set():
            probe_cancel.set()
        return probe_cancel.is_set()

    def _stop() -> bool:
        return _cancelled() or _timed_out()

    probe_count = 0

    def _measure(quality: float) -> QualityProbe:
        """품질값 하나를 실제로 재서 프로브로 돌려줌. 취소나 제한 시간 초과면 점수 없음"""
        nonlocal probe_count
        if _cancelled():
            cancel_cause = CAUSE_CANCELLED if cancel_event is not None and cancel_event.is_set() else CAUSE_TIME_BUDGET
            return QualityProbe(quality=quality, cause=cancel_cause)
        probe_count += 1
        if on_probe is not None:
            on_probe(probe_count, max_probes + 1, quality)
        probe_runner = (
            metric_runner
            if metric_runner is not None
            else build_metric_runner(probe_cancel, timeout_sec=_remaining(), clock=clock)
        )
        runtime = ProbeRuntime(
            ffmpeg_exec=ffmpeg_exec,
            process_factory=factory,
            metric_runner=probe_runner,
            cancel_event=probe_cancel,
            control=control,
            batch_id=batch_id,
            process_priority=process_priority,
        )
        return measure_probe(
            runtime,
            plan=plan,
            segments=segments,
            quality=quality,
            has_vmaf=has_vmaf,
            reference_size=reference_size,
            stop=_stop,
            index=probe_count,
            target=resolved_target,
        )

    # - 실제 시계일 때만 남은 시간을 재는 타이머로 진행 중인 샘플 묶음을 끊음. 가짜 시계는 구간 완료와
    #   지표 호출 때의 검사로 멈춤
    timer: threading.Timer | None = None
    if deadline is not None and clock is time.monotonic:
        timer = threading.Timer(max(0.0, max_elapsed_sec or 0.0), probe_cancel.set)
        timer.daemon = True
        timer.start()
    try:
        result = search_quality(
            _measure,
            low,
            high,
            resolved_target,
            max_probes=max_probes,
            integer_scale=integer_scale,
            encoder=job.encoder,
            max_elapsed_sec=max_elapsed_sec,
            clock=clock,
        )
    finally:
        if timer is not None:
            timer.cancel()
    elapsed = clock() - started_at
    # - 예산이 0으로 저장된 배치를 이어서 실행해도 기록이 예외로 정밀 결정을 막지 않게 함
    budget_used = None if not max_elapsed_sec else round(min(elapsed / max_elapsed_sec, 1), 2)
    trace(batch_id, identity_of(plan.source_path), "tune_search", event=EV_END,
          end="ok" if result.converged else ("budget" if _timed_out() else "fail"),
          chosen=result.best_quality, reason=result.reason, probes=probe_count,
          sec=round(elapsed, 2), budget_used=budget_used,
          vmaf_min=resolved_target.vmaf_min, ssim_min=resolved_target.ssim_min)
    return result


def compare_downscale_samples(
    *,
    job: TuneJob,
    original_plan: EncodePlan,
    candidate_plan: EncodePlan,
    baseline_quality: float,
    protect_quality: float,
    ffmpeg_exec: str = FFMPEG_EXECUTABLE_DEFAULT,
    process_factory: ProcessFactory | None = None,
    cancel_event: threading.Event | None = None,
    target: TuneTarget | None = None,
    has_vmaf: bool = True,
    black_ratios: Sequence[float] | None = None,
    metric_runner: Callable[[list[str], str], tuple[int, str]] | None = None,
    candidate_probe: QualityProbe | None = None,
    process_priority: str | None = None,
    batch_id: int = 0,
) -> DownscaleComparison:
    """[원본(크롭) 해상도 + 보호 품질값]과 [축소 해상도 + 기준 품질값]을 같은 구간 샘플로 비교

    - 두 계획은 원본 경로가 같아야 하고, 비트레이트는 각 계획의 샘플 산출물 실측값으로 비교
    - `candidate_probe`를 주면 이미 잰 축소 계획 프로브를 다시 인코딩하지 않음(정밀 탐색 결과 재사용)
    - 판정은 순수 함수 `compare_downscale`이 맡음
    - 검은 구간을 빼고 남는 구간이 없으면 샘플 인코딩 없이 측정 불가로 원본 해상도를 유지
    - 기준 화소 크기는 작업 원본 크기, 없으면 크롭 뒤 크기. 그것도 없으면 축소 샘플을 되돌릴 수 없으므로
      샘플 인코딩 없이 원본 해상도 유지로 판정
    - `process_priority`를 주면 비교 샘플도 본 인코딩과 같은 우선순위로 돌림
    """
    factory = process_factory if process_factory is not None else default_process_factory
    runner = metric_runner if metric_runner is not None else build_metric_runner(cancel_event)
    segments = tuning_segments(job.source_duration_sec, black_ratios)
    if not segments:
        return DownscaleComparison(
            False,
            QualityProbe(quality=baseline_quality, cause=CAUSE_NO_SEGMENTS),
            QualityProbe(quality=protect_quality, cause=CAUSE_NO_SEGMENTS),
            REASON_UNMEASURABLE,
        )
    # - 옛 작업 JSON은 원본 화소 크기가 0이라, 크롭이 있으면 탐색과 같은 크롭 크기를 기준으로 씀
    reference_size = (
        (job.width, job.height) if job.width > 0 and job.height > 0 else crop_size(candidate_plan.crop_filter)
    )
    if reference_size is None and candidate_plan.scale_filter is not None:
        # - 기준 화소 크기가 없으면 두 계획 모두 지표를 잴 수 없음. 측정 없이 원본 해상도를 유지
        return DownscaleComparison(
            False,
            QualityProbe(quality=baseline_quality, cause=CAUSE_REFERENCE_SIZE_UNKNOWN),
            QualityProbe(quality=protect_quality, cause=CAUSE_REFERENCE_SIZE_UNKNOWN),
            REASON_UNMEASURABLE,
        )
    runtime = ProbeRuntime(
        ffmpeg_exec=ffmpeg_exec,
        process_factory=factory,
        metric_runner=runner,
        cancel_event=cancel_event,
        control=None,
        batch_id=batch_id,
        process_priority=process_priority,
    )
    original_probe = measure_probe(
        runtime,
        plan=original_plan,
        segments=segments,
        quality=protect_quality,
        has_vmaf=has_vmaf,
        reference_size=reference_size,
    )
    measured_candidate = (
        measure_probe(
            runtime,
            plan=candidate_plan,
            segments=segments,
            quality=baseline_quality,
            has_vmaf=has_vmaf,
            reference_size=reference_size,
        )
        if candidate_probe is None
        else candidate_probe
    )
    comparison = compare_downscale(measured_candidate, original_probe, target)
    trace(batch_id, identity_of(job.source_path), "downscale_compare", event=EV_END,
          end="ok" if comparison.original_probe.measurable else "fail",
          candidate_quality=measured_candidate.quality, candidate_vmaf=measured_candidate.vmaf,
          candidate_ssim=measured_candidate.ssim,
          candidate_kbps=measured_candidate.bitrate_kbps,
          original_quality=original_probe.quality, original_vmaf=original_probe.vmaf,
          original_ssim=original_probe.ssim, original_kbps=original_probe.bitrate_kbps,
          use_downscale=comparison.use_downscale, reason=comparison.reason)
    return comparison


def comparison_plan_hash(candidate_plan: EncodePlan, original_plan: EncodePlan) -> str:
    """축소 비교 캐시 키의 계획 해시. 두 옵션의 계획 서명을 함께 넣어 한쪽만 바뀌어도 무효화"""
    return f"{plan_signature(candidate_plan)}+{plan_signature(original_plan)}"


def segments_key(segments: Sequence[tuple[float, float]]) -> str:
    """대표 구간 목록을 캐시 키 문자열로 변환. 구간이 없으면 측정 불가를 뜻하는 값

    - 같은 구간을 같은 자릿수로 적어 검은 구간 제외 결과가 달라지면 키가 달라지게 함
    """
    if not segments:
        return TARGET_KEY_NONE
    return ",".join(f"{start:.3f}:{length:.3f}" for start, length in segments)


def tune_target_key(
    *,
    target: TuneTarget,
    delta_max: float,
    max_probes: int,
    has_vmaf: bool,
    segments: Sequence[tuple[float, float]],
) -> str:
    """정밀 탐색 캐시 키의 목표 문자열

    - 목표 기준 외에 탐색 폭, 프로브 상한, 지표 유무, 대표 구간을 넣어 어느 하나만 바뀌어도 다시 잼
    """
    return TARGET_KEY_SEPARATOR.join(
        (
            target.cache_key,
            f"delta={delta_max:g}",
            f"probes={max_probes}",
            TARGET_KEY_VMAF if has_vmaf else TARGET_KEY_SSIM,
            segments_key(segments),
        )
    )


def comparison_target_key(
    *,
    target: TuneTarget,
    candidate_quality: float,
    has_vmaf: bool,
    segments: Sequence[tuple[float, float]],
) -> str:
    """축소 비교 캐시 키의 목표 문자열

    - 비교 기준 품질값이 달라지면 같은 계획이라도 재사용하지 않도록 후보 품질값을 넣음
    """
    return TARGET_KEY_SEPARATOR.join(
        (
            target.cache_key,
            f"candidate={candidate_quality:g}",
            TARGET_KEY_VMAF if has_vmaf else TARGET_KEY_SSIM,
            segments_key(segments),
        )
    )


def record_from_comparison(
    key: TuneCacheKey,
    comparison: DownscaleComparison,
    *,
    measured_at: str | None = None,
) -> SampleTuneRecord:
    """비교 결과를 캐시 레코드로 변환. `converged` 자리에 축소 유지 여부를 담음

    - 프로브는 (축소 후보, 원본 규격) 순서로 저장하고 복원할 때 같은 순서를 씀
    """
    winner = comparison.candidate_probe if comparison.use_downscale else comparison.original_probe
    return SampleTuneRecord(
        key=key,
        best_quality=winner.quality,
        converged=comparison.use_downscale,
        reason=comparison.reason,
        probes=(comparison.candidate_probe, comparison.original_probe),
        measured_at=measured_at if measured_at is not None else utc_now_iso(),
    )


def comparison_from_record(record: SampleTuneRecord) -> DownscaleComparison | None:
    """캐시 레코드를 비교 결과로 복원. 프로브 두 개가 아니면 None(캐시 미스로 처리)"""
    if len(record.probes) != 2:
        return None
    candidate, original = record.probes
    return DownscaleComparison(record.converged, candidate, original, record.reason)


def compare_downscale_cached(
    *,
    job: TuneJob,
    candidate_plan: EncodePlan,
    original_plan: EncodePlan,
    candidate_probe: QualityProbe | None = None,
    original_quality: float,
    cache: SampleTunerCache,
    target: TuneTarget | None = None,
    candidate_quality: float | None = None,
    process_factory: ProcessFactory | None = None,
    ffmpeg_exec: str = FFMPEG_EXECUTABLE_DEFAULT,
    cancel_event: threading.Event | None = None,
    has_vmaf: bool = True,
    black_ratios: Sequence[float] | None = None,
    metric_runner: Callable[[list[str], str], tuple[int, str]] | None = None,
    process_priority: str | None = None,
    batch_id: int = 0,
) -> DownscaleComparison:
    """축소 비교를 캐시 먼저 확인하고, 없으면 원본 옵션만 샘플 인코딩해 판정한 뒤 저장

    - 캐시 키에는 두 옵션의 계획 해시를 함께 넣어 어느 한쪽 계획만 바뀌어도 다시 비교
    - 캐시 키에 후보 기준 품질값, 지표 유무, 대표 구간을 넣어 비교 조건이 바뀌면 다시 비교
    - 축소 옵션 프로브는 정밀 탐색이 이미 잰 값을 받아 추가 인코딩 없이 씀. 주지 않으면 후보 품질값으로 잼
    - 원본을 재지 못해 판정을 미룬 비교는 저장하지 않음(이어서 인코딩할 때 다시 비교)
    - 취소된 비교도 오염을 막으려고 저장하지 않음
    - `process_priority`를 주면 비교 샘플도 본 인코딩과 같은 우선순위로 돌림
    """
    resolved_target = target if target is not None else TuneTarget()
    if candidate_quality is not None:
        resolved_candidate_quality = candidate_quality
    elif candidate_probe is not None:
        resolved_candidate_quality = candidate_probe.quality
    else:
        resolved_candidate_quality = job.baseline_quality
    segments = tuning_segments(job.source_duration_sec, black_ratios)
    key = tune_cache_key(
        job,
        baseline_quality=original_quality,
        plan_hash=comparison_plan_hash(candidate_plan, original_plan),
        target_key=comparison_target_key(
            target=resolved_target,
            candidate_quality=resolved_candidate_quality,
            has_vmaf=has_vmaf,
            segments=segments,
        ),
    )
    if key is not None:
        cached = cache.load(key)
        if cached is not None:
            restored = comparison_from_record(cached)
            if restored is not None:
                trace(batch_id, identity_of(job.source_path), "compare_cache", event=EV_END, end="ok", hit=True)
                return restored
    trace(batch_id, identity_of(job.source_path), "compare_cache", event=EV_END, end="ok", hit=False)
    comparison = compare_downscale_samples(
        job=job,
        original_plan=original_plan,
        candidate_plan=candidate_plan,
        baseline_quality=resolved_candidate_quality,
        protect_quality=original_quality,
        ffmpeg_exec=ffmpeg_exec,
        process_factory=process_factory,
        cancel_event=cancel_event,
        target=resolved_target,
        has_vmaf=has_vmaf,
        black_ratios=black_ratios,
        metric_runner=metric_runner,
        candidate_probe=candidate_probe,
        process_priority=process_priority,
        batch_id=batch_id,
    )
    cancelled = cancel_event is not None and cancel_event.is_set()
    cacheable = comparison.original_probe.measurable and comparison.reason != REASON_UNMEASURABLE
    if key is not None and not cancelled and cacheable:
        cache.save(record_from_comparison(key, comparison))
    return comparison


def open_default_cache() -> SampleTunerCache:
    """data 폴더의 화질 분석 캐시 DB에 정밀 결정 표를 붙인 저장소 생성, 연결은 첫 작업 때"""
    return SampleTunerCache(os.path.join(get_data_dir(), ANALYSIS_DB_FILENAME))


def tune_quality_cached(
    *,
    job: TuneJob,
    plan: EncodePlan,
    cache: SampleTunerCache,
    target: TuneTarget | None = None,
    process_factory: ProcessFactory | None = None,
    ffmpeg_exec: str = FFMPEG_EXECUTABLE_DEFAULT,
    cancel_event: threading.Event | None = None,
    has_vmaf: bool = True,
    black_ratios: Sequence[float] | None = None,
    max_probes: int = TUNE_MAX_PROBES,
    delta_max: float | None = None,
    max_elapsed_sec: float | None = TUNE_TIME_BUDGET_SEC,
    clock: Callable[[], float] = time.monotonic,
    metric_runner: Callable[[list[str], str], tuple[int, str]] | None = None,
    on_probe: Callable[[int, int, float], None] | None = None,
    control: PauseControl | None = None,
    batch_id: int = 0,
    process_priority: str | None = None,
) -> TuneResult:
    """캐시를 먼저 확인하고 없으면 샘플 인코딩으로 탐색한 뒤 결과를 저장

    - 6a-2 화면과 인코딩 경로가 그대로 부를 수 있는 단일 진입점
    - 취소된 탐색 결과는 오염을 막으려고 저장하지 않음
    - 제한 시간을 넘겨 수렴하지 못한 결과도 저장하지 않아, 다음 실행이 예산을 다시 씀
    - `process_priority`를 주면 샘플 인코딩을 본 인코딩과 같은 우선순위로 돌림
    """
    resolved_target = target if target is not None else TuneTarget()
    started_at = clock()
    resolved_delta_max = PROTECT_CQ_DELTA_MAX if delta_max is None else delta_max
    key = tune_cache_key(
        job,
        baseline_quality=job.baseline_quality,
        plan_hash=plan_signature(plan),
        target_key=tune_target_key(
            target=resolved_target,
            delta_max=resolved_delta_max,
            max_probes=max_probes,
            has_vmaf=has_vmaf,
            segments=tuning_segments(job.source_duration_sec, black_ratios),
        ),
    )
    if key is not None:
        cached = cache.load(key)
        if cached is not None:
            trace(batch_id, identity_of(plan.source_path), "tune_cache", event=EV_END, end="ok",
                  hit=True, chosen=cached.result.best_quality)
            return cached.result
    trace(batch_id, identity_of(plan.source_path), "tune_cache", event=EV_END, end="ok",
          hit=False, quality=job.baseline_quality)
    remaining = None if max_elapsed_sec is None else max(0.0, max_elapsed_sec - (clock() - started_at))
    result = tune_quality_for_video(
        job=job,
        plan=plan,
        ffmpeg_exec=ffmpeg_exec,
        process_factory=process_factory,
        cancel_event=cancel_event,
        target=resolved_target,
        has_vmaf=has_vmaf,
        black_ratios=black_ratios,
        max_probes=max_probes,
        delta_max=delta_max,
        max_elapsed_sec=remaining,
        clock=clock,
        metric_runner=metric_runner,
        on_probe=on_probe,
        control=control,
        batch_id=batch_id,
        process_priority=process_priority,
    )
    cancelled = cancel_event is not None and cancel_event.is_set()
    # - 예산을 다 쓰고 수렴하지 못한 결과는 다음 실행이 다시 재도록 저장하지 않음
    #   탐색 안에서 예산을 다 써 중단한 경우도 있으므로 종료 뒤 시계로 다시 판정
    exhausted = max_elapsed_sec is not None and clock() - started_at >= max_elapsed_sec and not result.converged
    if key is not None and not cancelled and not exhausted and result.reason != REASON_UNMEASURABLE:
        cache.save(record_from_result(key, result))
    return result

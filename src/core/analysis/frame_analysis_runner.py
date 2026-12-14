"""화질 분석 실행 흐름과 결과 데이터 모델 모듈

- 1단계 9지점 키프레임 스캔, 2단계 SSIM과 3단계 VMAF는 `frame_metric_stages`가 맡고 이 모듈은 한 영상의 실행 순서를 조율
- 라운드 안의 구간 측정은 유휴 워커가 있으면 병렬로 실행하고, 취소는 `threading.Event`로 실행 중인 FFmpeg를 종료
- 지표 명령 구성과 파싱은 `frame_analysis.py`, `frame_fast_metrics.py`, `quality_probe.py`를 재사용
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from src.core.analysis.frame_analysis import (
    CROP_SCAN_VERSION,
    DEFAULT_FRAME_ANALYSIS_THRESHOLDS,
    FRAME_ANALYSIS_VERSION,
    METRIC_CROP_ONLY,
    FrameAnalysisThresholds,
    TierScore,
    analysis_version_for_mode,
    candidate_tiers_for,
    frame_analysis_params,
    is_vr_protected,
)
from src.core.analysis.frame_crop_region import MIN_CROP_SCAN_BOXES, ActiveRegion, merge_crop_union
from src.core.analysis.frame_margins import apply_flat_margin_cuts, margin_cuts
from src.core.analysis.frame_metric_stages import (
    AnalysisOptions,
    ExecutionResources,
    FrameMetricStages,
    MetricProgress,
    MetricRequest,
    VideoInput,
    check_cancel,
)
from src.core.analysis.frame_scan import (
    FrameStatsRunner,
    KeyframeScanResult,
    luma_frame_stats,
    scan_keyframe_points,
)
from src.core.analysis.hdr_tone_map import ToneMapUnavailableError
from src.core.config import DEFAULT_FRAME_ANALYSIS_MODE
from src.core.quality_probe import resolve_metric_name, vmaf_model_for
from src.core.resolution_tiers import DEFAULT_SCALE_ALGORITHM
from src.core.sample_points import DEFAULT_SEGMENT_COUNT, crop_scan_points, sample_segments

POLL_INTERVAL_SEC: float = 0.1
PROCESS_TERMINATE_TIMEOUT_SEC: float = 5.0
DEFAULT_ANALYSIS_TIMEOUT_SEC: float = 1800.0

# - 하단 세부 단계 표기용 코드(docs/terminology/frame_analysis.md 3절)
STAGE_SCAN: str = "scan"
STAGE_SSIM: str = "ssim"
STAGE_VMAF: str = "vmaf"
StageCallback = Callable[[str, int, int], None]


class StderrCommandRunner(Protocol):
    """표준 오류를 함께 돌려주는 외부 명령 실행기. 취소와 제한 시간 처리는 구현이 맡음"""

    def __call__(self, args: list[str], work_dir: str) -> tuple[int, str]:
        """명령을 실행하고 종료 코드와 표준 오류를 반환"""
        ...


def _terminate_process(proc: subprocess.Popen[bytes]) -> None:
    """실행 중인 자식 프로세스를 종료하고 회수"""
    if proc.poll() is None:
        proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=PROCESS_TERMINATE_TIMEOUT_SEC)


class ProcessStderrRunner:
    """표준 오류를 임시 파일로 받아 두는 기본 실행기

    - 파이프 대신 임시 파일을 써서 줄이 많은 표준 오류에서도 교착이 생기지 않게 함
    - 취소 신호를 받으면 실행 중인 프로세스를 kill하고 `InterruptedError`를 냄
    """

    def __init__(
        self,
        *,
        cancel_event: threading.Event | None = None,
        timeout_sec: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cancel_event: threading.Event | None = cancel_event
        self._timeout_sec: float | None = timeout_sec
        self._clock: Callable[[], float] = clock

    def __call__(self, args: list[str], work_dir: str) -> tuple[int, str]:
        """명령을 실행하고 (종료 코드, 표준 오류) 반환. 취소 시 `InterruptedError`, 제한 시간 초과 시 `TimeoutError`"""
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        with tempfile.TemporaryFile() as stderr_file:
            proc = subprocess.Popen(
                args,
                cwd=work_dir,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr_file,
                creationflags=creationflags,
            )
            try:
                returncode = self._wait(proc)
            except BaseException:
                _terminate_process(proc)
                raise
            stderr_file.seek(0)
            return returncode, stderr_file.read().decode("utf-8", errors="replace")

    def _wait(self, proc: subprocess.Popen[bytes]) -> int:
        deadline = None if self._timeout_sec is None else self._clock() + self._timeout_sec
        while True:
            check_cancel(self._cancel_event)
            if deadline is not None and self._clock() >= deadline:
                raise TimeoutError(f"명령 실행 시간({self._timeout_sec:.0f}초)을 초과했습니다")
            try:
                return proc.wait(timeout=POLL_INTERVAL_SEC)
            except subprocess.TimeoutExpired:
                continue


@dataclass(frozen=True, slots=True)
class FrameAnalysisResult:
    """영상 한 개의 화질 분석 결과"""

    active_region: ActiveRegion
    metric_used: str
    vmaf_model: str
    tier_scores: tuple[TierScore, ...]
    candidate_tier: str | None
    valid_segment_count: int
    total_segment_count: int
    unmeasurable: bool
    is_vr_protected: bool
    # - 검은 여백 감지를 하나도 읽지 못했는지. 측정 불가와 달리 활성 화면 확정 자체가 실패한 상태임
    crop_scan_failed: bool = False
    analysis_version: int = FRAME_ANALYSIS_VERSION
    # - 소스가 HDR이라 톤 매핑을 거쳐 쟀는지. 캐시 재사용과 표시가 이 표식으로 HDR 결과를 구분
    hdr_tonemapped: bool = False
    # - 측정하지 못한 이유(톤 매핑 필터 없음 등). 측정 불가 표시와 함께 안내에 씀
    unmeasurable_reason: str = ""
    # - 측정할 때 쓴 검은 여백 면적 상한. 없던 행은 저장 전 기본값으로 보고 다시 스캔함
    no_bars_ratio: float | None = None


def _unavailable_result(
    width: int,
    height: int,
    segment_count: int,
    *,
    vr_protected: bool,
    crop_only: bool,
    analysis_version: int,
    reason: str,
    is_hdr: bool,
    no_bars_ratio: float | None = None,
) -> FrameAnalysisResult:
    """톤 매핑 필터를 쓸 수 없을 때의 측정 불가 결과

    - PQ 값을 SDR 지표로 재면 판정이 틀리므로 일부 지점만 잰 결과도 쓰지 않음
    - 활성 화면도 확정하지 못했으므로 감지 실패로 세워 다음 실행에서 다시 시도하게 함
    """
    return FrameAnalysisResult(
        active_region=ActiveRegion(width, height, 0, 0, False),
        metric_used=METRIC_CROP_ONLY if crop_only else "",
        vmaf_model="",
        tier_scores=(),
        candidate_tier=None,
        valid_segment_count=0,
        total_segment_count=segment_count,
        unmeasurable=True,
        is_vr_protected=vr_protected,
        crop_scan_failed=True,
        analysis_version=analysis_version,
        hdr_tonemapped=is_hdr,
        unmeasurable_reason=reason,
        no_bars_ratio=no_bars_ratio,
    )


def _segment_validity(
    segments: Sequence[tuple[float, float]],
    scan_points: Sequence[float],
    valid_scan_points: set[int],
) -> set[int]:
    """스캔 지점 판정을 측정 구간 인덱스로 옮김

    - 20초 이상은 구간 시작 시각이 스캔 지점과 같아 그대로 대응함
    - 짧은 영상은 구간 하나가 영상 전체를 덮으므로 스캔 지점 하나라도 유효하면 그 구간을 측정함
    """
    if len(segments) == len(scan_points):
        return valid_scan_points
    if len(segments) == 1:
        return {0} if valid_scan_points else set()
    valid: set[int] = set()
    for index, (start, _duration) in enumerate(segments):
        nearest = min(range(len(scan_points)), key=lambda point: abs(scan_points[point] - start))
        if nearest in valid_scan_points:
            valid.add(index)
    return valid


def analyze_frames(
    *,
    source_path: str,
    width: int,
    height: int,
    duration_sec: float,
    work_dir: str,
    runner: StderrCommandRunner | None = None,
    ffmpeg_executable: str,
    has_vmaf: bool,
    has_vr_metadata: bool = False,
    manual_vr: bool = False,
    mode: str = DEFAULT_FRAME_ANALYSIS_MODE,
    cancel_event: threading.Event | None = None,
    inner_workers: int = 1,
    on_stage: StageCallback | None = None,
    log_prefix: str = "",
    prefer_pyav: bool | None = None,
    timeout_sec: float = DEFAULT_ANALYSIS_TIMEOUT_SEC,
    crop_only: bool = False,
    thresholds: FrameAnalysisThresholds = DEFAULT_FRAME_ANALYSIS_THRESHOLDS,
    scale_algorithm: str = DEFAULT_SCALE_ALGORITHM,
    scan_stats_runner: FrameStatsRunner = luma_frame_stats,
    is_hdr: bool = False,
) -> FrameAnalysisResult:
    """영상 한 개의 활성 화면과 축소 후보 규격을 고속 측정

    - 실행기를 주입하지 않으면 PyAV 9지점 스캔을 쓰고, 주입하면 CLI 9지점 스캔으로 폴백
    - is_hdr이면 스캔과 지표 명령 모두 SDR 톤 매핑을 거쳐 PQ 휘도와 지표를 SDR과 같은 기준으로 잼
    - 톤 매핑 필터가 없는 빌드면 PQ 값을 그대로 재지 않고 측정 불가와 사유를 남김
    - crop_only면 1단계 스캔과 검은 여백 합집합만 남기고 SSIM/VMAF 단계를 실행하지 않음
    - 읽은 지점이 하나도 없으면 두 경로 모두 `crop_scan_failed`를 세워 감지 실패를 표시와 캐시 재사용에 씀
    - 감지 전용 실행의 측정 불가는 스캔 실패로만 세움(모든 지점이 검은 화면이면 감지는 성공)
    - SSIM은 적응형 라운드마다 규격 전체를 한 번의 디코딩으로 재고, 확정되면 다음 라운드를 생략
    - VMAF는 SSIM 통과 규격 중 가장 낮은 규격부터 재고 탈락하면 바로 위 규격으로 역상승
    - 유효 구간이 없으면 측정 불가로 표시하고 후보는 두지 않음
    - scale_algorithm은 인코딩 축소와 같은 보간 방식을 넘겨 받아 예측과 실제 결과를 맞춤
    - scan_stats_runner는 1단계 픽셀 판정만 대신하게 해, 순수 파이썬 픽셀 루프를 GUI 프로세스 밖에서 돌림
    """
    exec_runner: StderrCommandRunner = (
        runner
        if runner is not None
        else ProcessStderrRunner(cancel_event=cancel_event, timeout_sec=timeout_sec)
    )
    return _analyze(
        video=VideoInput(
            source_path=source_path,
            width=width,
            height=height,
            duration_sec=duration_sec,
            is_hdr=is_hdr,
            has_vr_metadata=has_vr_metadata,
            manual_vr=manual_vr,
        ),
        options=AnalysisOptions(
            mode=mode,
            thresholds=thresholds,
            scale_algorithm=scale_algorithm,
            crop_only=crop_only,
            has_vmaf=has_vmaf,
        ),
        resources=ExecutionResources(
            work_dir=work_dir,
            ffmpeg_executable=ffmpeg_executable,
            runner=exec_runner,
            scan_stats_runner=scan_stats_runner,
            cancel_event=cancel_event,
            on_stage=on_stage,
            inner_workers=inner_workers,
            log_prefix=log_prefix,
            prefer_pyav=(runner is None) if prefer_pyav is None else prefer_pyav,
        ),
    )


def _stage_progress(stage: str, report: StageCallback | None) -> Callable[[int, int], None] | None:
    """단계 코드에 묶인 진행 보고 콜백. 보고 통로가 없으면 None

    - 등록 여부를 한 곳에서 정해 지표 단계가 다시 None을 검사하지 않게 함
    """
    if report is None:
        return None
    return lambda done, total: report(stage, done, total)


def _analyze(
    video: VideoInput, options: AnalysisOptions, resources: ExecutionResources
) -> FrameAnalysisResult:
    """영상 한 건의 스캔, 지표 측정, 결과 조립"""
    params = frame_analysis_params(options.mode)
    analysis_version = analysis_version_for_mode(options.mode, options.scale_algorithm)
    check_cancel(resources.cancel_event)
    segments = sample_segments(video.duration_sec, DEFAULT_SEGMENT_COUNT, params.segment_duration_sec)
    # - 검은 여백 스캔 지점은 측정 구간과 독립. 짧은 영상도 한 지점으로 띠를 확정하지 않게 함
    scan_points = crop_scan_points(video.duration_sec, DEFAULT_SEGMENT_COUNT)
    vr_protected = is_vr_protected(
        video.width, video.height, has_vr_metadata=video.has_vr_metadata, manual_vr=video.manual_vr
    )

    def _on_scan_point(done: int, total: int) -> None:
        if resources.on_stage is not None:
            resources.on_stage(STAGE_SCAN, done, total)

    try:
        scan = scan_keyframe_points(
            source_path=video.source_path,
            points=list(scan_points),
            ffmpeg_executable=resources.ffmpeg_executable,
            runner=resources.runner,
            work_dir=resources.work_dir,
            fast_keyframe_seek=params.fast_keyframe_seek,
            cancel_event=resources.cancel_event,
            on_point=_on_scan_point,
            prefer_pyav=resources.prefer_pyav,
            tonemap=video.is_hdr,
            stats_runner=resources.scan_stats_runner,
        )
    except ToneMapUnavailableError as error:
        return _unavailable_result(
            video.width,
            video.height,
            len(scan_points) if options.crop_only else len(segments),
            vr_protected=vr_protected,
            crop_only=options.crop_only,
            analysis_version=CROP_SCAN_VERSION if options.crop_only else analysis_version,
            reason=str(error),
            is_hdr=video.is_hdr,
            no_bars_ratio=options.thresholds.active_area_no_bars_ratio,
        )
    outcome = _scan_outcome(
        scan,
        segments=segments,
        scan_points=scan_points,
        width=video.width,
        height=video.height,
        vr_protected=vr_protected,
        thresholds=options.thresholds,
    )

    if options.crop_only:
        return FrameAnalysisResult(
            active_region=outcome.active_region,
            metric_used=METRIC_CROP_ONLY,
            vmaf_model="",
            tier_scores=(),
            candidate_tier=None,
            valid_segment_count=len(outcome.read_points - outcome.black_points),
            total_segment_count=len(scan_points),
            unmeasurable=outcome.scan_failed,
            is_vr_protected=vr_protected,
            crop_scan_failed=outcome.scan_failed,
            analysis_version=CROP_SCAN_VERSION,
            hdr_tonemapped=video.is_hdr,
            no_bars_ratio=options.thresholds.active_area_no_bars_ratio,
        )
    model = vmaf_model_for(outcome.active_region.width, outcome.active_region.height)
    metric_used = resolve_metric_name(options.has_vmaf)

    def _result(
        *,
        tier_scores: tuple[TierScore, ...],
        candidate_tier: str | None,
        valid_count: int,
        unmeasurable: bool,
    ) -> FrameAnalysisResult:
        return FrameAnalysisResult(
            active_region=outcome.active_region,
            metric_used=metric_used,
            vmaf_model=model,
            tier_scores=tier_scores,
            candidate_tier=candidate_tier,
            valid_segment_count=valid_count,
            total_segment_count=len(segments),
            unmeasurable=unmeasurable,
            is_vr_protected=vr_protected,
            crop_scan_failed=outcome.scan_failed,
            analysis_version=analysis_version,
            hdr_tonemapped=video.is_hdr,
            no_bars_ratio=options.thresholds.active_area_no_bars_ratio,
        )

    candidates = candidate_tiers_for(outcome.active_region.width, outcome.active_region.height)
    if not candidates:
        return _result(
            tier_scores=(),
            candidate_tier=None,
            valid_count=len(outcome.valid_points),
            unmeasurable=False,
        )
    if not outcome.valid_points:
        return _result(tier_scores=(), candidate_tier=None, valid_count=0, unmeasurable=True)

    def _tonemap_failure(error: ToneMapUnavailableError) -> FrameAnalysisResult:
        return _unavailable_result(
            video.width,
            video.height,
            len(segments),
            vr_protected=vr_protected,
            crop_only=False,
            analysis_version=analysis_version,
            reason=str(error),
            is_hdr=video.is_hdr,
            no_bars_ratio=options.thresholds.active_area_no_bars_ratio,
        )

    on_stage = resources.on_stage

    stages = FrameMetricStages(
        video=video,
        options=options,
        resources=resources,
        request=MetricRequest(
            segments=segments,
            valid_points=outcome.valid_points,
            candidates=candidates,
            active_region=outcome.active_region,
            model=model,
        ),
        progress=MetricProgress(
            ssim=_stage_progress(STAGE_SSIM, on_stage),
            vmaf=_stage_progress(STAGE_VMAF, on_stage),
        ),
    )
    try:
        measurement = stages.measure()
    except ToneMapUnavailableError as error:
        return _tonemap_failure(error)
    if not measurement.used_points:
        return _result(tier_scores=(), candidate_tier=None, valid_count=0, unmeasurable=True)

    tier_scores = tuple(
        TierScore(
            tier=tier.key,
            ssim=measurement.ssim_medians.get(tier.key),
            vmaf=measurement.vmaf_medians.get(tier.key),
        )
        for tier in candidates
        if measurement.ssim_medians.get(tier.key) is not None
        or measurement.vmaf_medians.get(tier.key) is not None
    )
    return _result(
        tier_scores=tier_scores,
        candidate_tier=measurement.candidate_tier,
        valid_count=len(measurement.used_points),
        unmeasurable=False,
    )


@dataclass(frozen=True, slots=True)
class ScanOutcome:
    """1단계 검은 여백 스캔이 확정한 활성 화면과 지점 판정"""

    active_region: ActiveRegion
    # - 스캔 지점 인덱스
    read_points: frozenset[int]
    black_points: frozenset[int]
    # - 측정 구간 인덱스
    valid_points: frozenset[int]
    scan_failed: bool


def _scan_outcome(
    scan: KeyframeScanResult,
    *,
    segments: Sequence[tuple[float, float]],
    scan_points: Sequence[float],
    width: int,
    height: int,
    vr_protected: bool,
    thresholds: FrameAnalysisThresholds,
) -> ScanOutcome:
    """스캔 상자와 지점 판정을 활성 화면과 측정 구간 유효 지점으로 확정"""
    flat_sides = list(scan.flat_sides)
    flat_cuts = margin_cuts(flat_sides, width, height)
    active_region = merge_crop_union(
        apply_flat_margin_cuts(list(scan.boxes), flat_sides, width, height, cuts=flat_cuts),
        width,
        height,
        is_vr=vr_protected,
        thresholds=thresholds,
        darkness=list(scan.darkness),
        flat_faces=tuple(flat_cuts),
        min_boxes=MIN_CROP_SCAN_BOXES,
    )
    failed_points = scan.failed_points
    # - 프레임을 받은 지점은 검은 화면이어도 읽은 것이라 감지 성공 여부는 이 집합으로 정함
    read_points = frozenset(index for index in range(len(scan_points)) if index not in failed_points)
    black_points = frozenset(scan.black_points)
    # - 지표 구간은 스캔 지점과 수가 달라(짧은 영상은 구간 하나에 지점 여럿) 시간이 가장 가까운 지점의
    #   판정을 그 구간의 것으로 씀
    valid_points = frozenset(
        _segment_validity(segments, scan_points, set(read_points - black_points))
    )
    # - 읽은 지점이 하나도 없을 때만 감지 실패. 모든 지점이 검은 화면이거나 구간이 없으면 감지는 성공한 것임
    # - VR 보호 영상은 감지 결과를 쓰지 않으므로 스캔이 비어도 실패로 세지 않음
    scan_failed = not vr_protected and bool(failed_points) and not read_points
    return ScanOutcome(
        active_region=active_region,
        read_points=read_points,
        black_points=black_points,
        valid_points=valid_points,
        scan_failed=scan_failed,
    )

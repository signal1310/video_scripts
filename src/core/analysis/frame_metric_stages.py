"""화질 분석 2, 3단계 지표 측정 모듈

- SSIM은 적응형 라운드로 규격 전체를 한 번의 디코딩으로 재고, 확정되면 다음 라운드를 생략
- VMAF는 SSIM 통과 규격 중 가장 낮은 규격부터 역순으로 재고 탈락하면 바로 위 규격으로 올라감
- 라운드 안의 구간 측정은 유휴 워커가 있으면 병렬로 실행하고, 취소는 `threading.Event`로 실행 중인 FFmpeg를 종료
- 명령 구성과 파싱은 `frame_analysis.py`, `frame_fast_metrics.py`, `quality_probe.py`를 재사용
"""

from __future__ import annotations

import statistics
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from src.core.analysis.frame_analysis import (
    ROUND_POINT_INDICES,
    VMAF_SUBSAMPLE,
    FrameAnalysisThresholds,
    TierScore,
    build_roundtrip_command,
    choose_round_points,
    frame_analysis_params,
    next_round_tier_keys,
    select_candidate_tier,
    ssim_stage_confirmed,
)
from src.core.analysis.frame_crop_region import ActiveRegion
from src.core.analysis.frame_fast_metrics import (
    build_split_ssim_command,
    clear_metric_logs,
    moving_score_stats,
    parse_ssim_logs,
    ssim_log_name,
    vmaf_log_name,
)
from src.core.analysis.frame_scan import LumaPointStats
from src.core.analysis.hdr_tone_map import (
    TONEMAP_UNAVAILABLE_REASON,
    ToneMapUnavailableError,
    is_tonemap_filter_error,
)
from src.core.command_history import STAGE_FRAME_ANALYSIS, STAGE_VMAF, command_scope
from src.core.quality_probe import METRIC_VMAF, SsimStats, parse_vmaf_log
from src.core.resolution_tiers import ResolutionTier
from src.core.sample_points import FLAT_ROUNDTRIP_SSIM_DB

_CANCEL_MESSAGE: str = "화질 분석이 취소되었습니다"
_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class VideoInput:
    """분석 대상 영상의 입력 속성"""

    source_path: str
    width: int
    height: int
    duration_sec: float
    is_hdr: bool
    has_vr_metadata: bool
    manual_vr: bool


@dataclass(frozen=True, slots=True)
class AnalysisOptions:
    """분석 방식과 판정 기준"""

    mode: str
    thresholds: FrameAnalysisThresholds
    scale_algorithm: str
    crop_only: bool
    has_vmaf: bool


@dataclass(frozen=True, slots=True)
class ExecutionResources:
    """영상 한 건 분석이 쓰는 실행 자원과 진행 보고 통로"""

    work_dir: str
    ffmpeg_executable: str
    runner: Callable[[list[str], str], tuple[int, str]]
    scan_stats_runner: Callable[[bytes, int, int, int], LumaPointStats]
    cancel_event: threading.Event | None
    on_stage: Callable[[str, int, int], None] | None
    inner_workers: int
    log_prefix: str
    prefer_pyav: bool


@dataclass(frozen=True, slots=True)
class MetricProgress:
    """2, 3단계 진행 보고. 단계 코드는 호출자가 정함"""

    ssim: Callable[[int, int], None] | None = None
    vmaf: Callable[[int, int], None] | None = None


@dataclass(frozen=True, slots=True)
class MetricRequest:
    """측정 구간, 유효 지점, 후보 규격과 측정 기준 화면"""

    segments: tuple[tuple[float, float], ...]
    valid_points: frozenset[int]
    candidates: tuple[ResolutionTier, ...]
    active_region: ActiveRegion
    model: str


@dataclass(frozen=True, slots=True)
class MetricMeasurement:
    """규격별 SSIM/VMAF 중앙값과 측정 유효 지점, 확정 규격"""

    ssim_medians: Mapping[str, float | None]
    vmaf_medians: Mapping[str, float | None]
    used_points: frozenset[int]
    candidate_tier: str | None


def check_cancel(cancel_event: threading.Event | None) -> None:
    """취소 신호가 서 있으면 `InterruptedError`"""
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError(_CANCEL_MESSAGE)


def _median(values: Sequence[float]) -> float | None:
    """값 목록의 중앙값. 목록이 비면 None"""
    return statistics.median(values) if values else None


def _is_flat_roundtrip(stats: SsimStats) -> bool:
    """같은 화면이 아닌 프레임만 모은 점수로 축소 손실이 드러나지 않는지 판정

    - 같은 화면 프레임을 모두 뺀 모집단이라 정지 프레임이 평균을 끌어올리지 않음
    - dB가 기준 이상이면 평탄이며, 평탄 지점은 VMAF 단계에서도 뺌
    """
    return stats.db >= FLAT_ROUNDTRIP_SSIM_DB


def _run_parallel(tasks: Sequence[Callable[[], _T]], workers: int) -> list[_T]:
    """라운드 안의 구간 측정을 워커 수만큼 병렬 실행하고 제출 순서대로 결과를 모음"""
    if workers <= 1 or len(tasks) <= 1:
        return [task() for task in tasks]
    with ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(task) for task in tasks]
        try:
            results = [future.result() for future in futures]
        except BaseException:
            for future in futures:
                future.cancel()
            raise
    return results


@dataclass(frozen=True, slots=True)
class FrameMetricStages:
    """영상 한 건의 SSIM 후보 선정과 VMAF 역순 측정을 맡는 협력 객체"""

    video: VideoInput
    options: AnalysisOptions
    resources: ExecutionResources
    request: MetricRequest
    progress: MetricProgress

    def measure(self) -> MetricMeasurement:
        """SSIM 라운드 뒤 SSIM 통과 규격부터 역순으로 VMAF를 재고 확정 규격을 반환"""
        fast_seek = frame_analysis_params(self.options.mode).fast_keyframe_seek
        ssim_medians, used_points, flat_points = self._ssim_rounds(fast_seek)
        if not used_points:
            return MetricMeasurement(
                ssim_medians=ssim_medians,
                vmaf_medians={},
                used_points=frozenset(),
                candidate_tier=None,
            )
        thresholds = self.options.thresholds
        scores = [
            TierScore(tier=tier.key, ssim=ssim_medians.get(tier.key)) for tier in self.request.candidates
        ]
        ssim_candidate = select_candidate_tier(scores, use_vmaf=False, thresholds=thresholds)
        if ssim_candidate is None or not self.options.has_vmaf:
            return MetricMeasurement(
                ssim_medians=ssim_medians,
                vmaf_medians={},
                used_points=frozenset(used_points),
                candidate_tier=ssim_candidate,
            )
        vmaf_medians: dict[str, float | None] = {}
        candidate_tier: str | None = None
        candidate_keys = [tier.key for tier in self.request.candidates]
        prefix = self.request.candidates[: candidate_keys.index(ssim_candidate) + 1]
        for tier in reversed(prefix):
            check_cancel(self.resources.cancel_event)
            median = self._vmaf_median(tier, flat_points, fast_seek)
            vmaf_medians[tier.key] = median
            if median is not None and median >= thresholds.vmaf:
                candidate_tier = tier.key
                break
        return MetricMeasurement(
            ssim_medians=ssim_medians,
            vmaf_medians=vmaf_medians,
            used_points=frozenset(used_points),
            candidate_tier=candidate_tier,
        )

    def _ssim_rounds(
        self, fast_seek: bool
    ) -> tuple[dict[str, float | None], set[int], set[int]]:
        """적응형 라운드로 규격별 SSIM 누적 중앙값과 측정 유효 지점, 단색 지점을 반환"""
        thresholds = self.options.thresholds
        candidates = self.request.candidates
        tier_keys = [tier.key for tier in candidates]
        cumulative: dict[str, list[float]] = {key: [] for key in tier_keys}
        valid_points = set(self.request.valid_points)
        used_points: set[int] = set()
        flat_points: set[int] = set()
        measured_points: set[int] = set()
        active_tiers: list[ResolutionTier] = list(candidates)
        total_points = len(valid_points)
        for group in ROUND_POINT_INDICES:
            targets = choose_round_points(group, valid_points - flat_points, used_points)
            if not targets:
                break
            tiers = tuple(active_tiers)
            tasks = [
                lambda index=index, tiers=tiers: self._measure_ssim_point(index, tiers, fast_seek)
                for index in targets
            ]
            results = _run_parallel(tasks, self.resources.inner_workers)
            for point_index, scores in zip(targets, results, strict=True):
                if scores is None:
                    continue
                measured_points.add(point_index)
                # - 같은 화면 프레임은 점수에서 빠지고, 모든 규격에서 모두 같은 화면인 지점만 정지로 봄
                population = moving_score_stats(scores)
                if not population or all(_is_flat_roundtrip(stats) for stats in population.values()):
                    flat_points.add(point_index)
                else:
                    used_points.add(point_index)
                    for key, stats in population.items():
                        cumulative[key].append(stats.score)
                if self.progress.ssim is not None:
                    self.progress.ssim(len(measured_points), total_points)
            medians = {key: _median(values) for key, values in cumulative.items()}
            if ssim_stage_confirmed([medians[key] for key in tier_keys], thresholds=thresholds):
                break
            keep = set(next_round_tier_keys(active_tiers, medians, thresholds=thresholds))
            active_tiers = [tier for tier in active_tiers if tier.key in keep]
            if not active_tiers or not (valid_points - flat_points - used_points):
                break
        return ({key: _median(values) for key, values in cumulative.items()}, used_points, flat_points)

    def _vmaf_median(
        self, tier: ResolutionTier, flat_points: set[int], fast_seek: bool
    ) -> float | None:
        """규격 한 개의 VMAF를 적응형 라운드로 재고 누적 중앙값 반환"""
        thresholds = self.options.thresholds
        usable_points = set(self.request.valid_points) - flat_points
        used_points: set[int] = set()
        measured_points: set[int] = set()
        values: list[float] = []
        total_points = len(usable_points)
        for group in ROUND_POINT_INDICES:
            targets = choose_round_points(group, usable_points, used_points)
            if not targets:
                break
            tasks = [
                lambda index=index: self._measure_vmaf_point(index, tier, fast_seek)
                for index in targets
            ]
            results = _run_parallel(tasks, self.resources.inner_workers)
            for point_index, score in zip(targets, results, strict=True):
                if score is None:
                    continue
                measured_points.add(point_index)
                used_points.add(point_index)
                values.append(score)
                if self.progress.vmaf is not None:
                    self.progress.vmaf(len(measured_points), total_points)
            median = _median(values)
            if median is not None and (
                median >= thresholds.vmaf_pass_score or median < thresholds.vmaf_fail_score
            ):
                return median
            if not (usable_points - used_points):
                break
        return _median(values)

    def _measure_ssim_point(
        self, point_index: int, tiers: Sequence[ResolutionTier], fast_seek: bool
    ) -> dict[str, SsimStats] | None:
        """구간 한 지점의 대상 규격 전체 SSIM 점수와 dB. 명령이 실패하면 None"""
        resources = self.resources
        check_cancel(resources.cancel_event)
        log_names = {
            tier.key: resources.log_prefix + ssim_log_name(point_index, tier.key) for tier in tiers
        }
        clear_metric_logs(resources.work_dir, list(log_names.values()))
        start_sec, duration_sec = self.request.segments[point_index]
        args = build_split_ssim_command(
            ffmpeg_executable=resources.ffmpeg_executable,
            source_path=self.video.source_path,
            start_sec=start_sec,
            duration_sec=duration_sec,
            active_region=self.request.active_region,
            tiers=tiers,
            log_names=log_names,
            fast_keyframe_seek=fast_seek,
            algorithm=self.options.scale_algorithm,
            tonemap=self.video.is_hdr,
        )
        with command_scope(
            STAGE_FRAME_ANALYSIS, args, target=self.video.source_path, source_path=self.video.source_path
        ) as handle:
            returncode, stderr = resources.runner(args, resources.work_dir)
            handle.exit_code = returncode
        if returncode != 0:
            if self.video.is_hdr and is_tonemap_filter_error(stderr):
                raise ToneMapUnavailableError(TONEMAP_UNAVAILABLE_REASON)
            return None
        scores = parse_ssim_logs(resources.work_dir, log_names)
        return scores or None

    def _measure_vmaf_point(
        self, point_index: int, tier: ResolutionTier, fast_seek: bool
    ) -> float | None:
        """구간 한 지점의 규격 VMAF 점수. 명령이 실패하거나 로그가 없으면 None"""
        resources = self.resources
        check_cancel(resources.cancel_event)
        log_name = resources.log_prefix + vmaf_log_name(point_index)
        clear_metric_logs(resources.work_dir, [log_name])
        start_sec, duration_sec = self.request.segments[point_index]
        args = build_roundtrip_command(
            ffmpeg_executable=resources.ffmpeg_executable,
            source_path=self.video.source_path,
            start_sec=start_sec,
            duration_sec=duration_sec,
            active_region=self.request.active_region,
            tier=tier,
            metric=METRIC_VMAF,
            model=self.request.model,
            log_name=log_name,
            fast_keyframe_seek=fast_seek,
            n_subsample=VMAF_SUBSAMPLE,
            algorithm=self.options.scale_algorithm,
            tonemap=self.video.is_hdr,
        )
        with command_scope(
            STAGE_VMAF, args, target=self.video.source_path, source_path=self.video.source_path
        ) as handle:
            returncode, stderr = resources.runner(args, resources.work_dir)
            handle.exit_code = returncode
        if returncode != 0:
            if self.video.is_hdr and is_tonemap_filter_error(stderr):
                raise ToneMapUnavailableError(TONEMAP_UNAVAILABLE_REASON)
            return None
        log_path = Path(resources.work_dir, log_name)
        if not log_path.is_file():
            return None
        return parse_vmaf_log(log_path.read_text(encoding="utf-8", errors="replace"))

"""품질값 정밀 결정 실행 서비스와 결과 캐시 검증(결정 18)

- 가짜 프로세스 팩토리와 가짜 지표 실행기로 FFmpeg 없이 구간 선택, VMAF/SSIM 대체, 취소, 캐시를 확인
"""

import os
import sqlite3
import threading
import unittest
from collections.abc import Callable, Sequence
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import mock

from src.core import command_history
from src.core.analysis.frame_analysis import VMAF_SUBSAMPLE
from src.core.config import CONTAINER_POLICY_MP4
from src.core.encode.encode_plan import CONTAINER_MKV, ColorInfo, EncodePlan, build_encode_plan
from src.core.encode.encode_process import ProcessOutcome
from src.core.encode.stream_layout import parse_stream_layout
from src.core.evaluation.sample_tuner import (
    CAUSE_CANCELLED,
    CAUSE_MEASURE_ERROR,
    CAUSE_NO_METRIC,
    CAUSE_NO_SEGMENTS,
    CAUSE_REFERENCE_SIZE_UNKNOWN,
    CAUSE_SEGMENTS_FAILED,
    CAUSE_TIME_BUDGET,
    REASON_CONVERGED,
    REASON_FALLBACK_BASELINE,
    REASON_UNMEASURABLE,
    SAMPLE_TUNER_VERSION,
    DownscaleComparison,
    QualityProbe,
    TuneResult,
    TuneTarget,
    format_comparison_reason,
    format_result_reason,
)
from src.core.quality_probe import (
    LOG_NAME_SSIM,
    LOG_NAME_VMAF,
    VMAF_MODEL_4K,
    VMAF_MODEL_DEFAULT,
    VMAF_THREADS,
)
from src.service.encode import sample_tuner_service as service
from src.service.encode.encode_trace import TRACE_LOGGER_NAME, TRACE_PREFIX
from src.service.encode.sample_probe_measurement import (
    ProbeRuntime,
    build_process_runner,
    build_segment_metric_command,
    measure_probe,
    measure_segment_metric,
    probe_bitrate_kbps,
)
from src.service.encode.sample_tuner_service import (
    CACHE_COLUMNS,
    CompareRequest,
    ProbeOptions,
    SampleTunerCache,
    SampleTuneRecord,
    TuneCacheKey,
    TuneJob,
    TuneOptions,
    TuneRequest,
    comparison_from_record,
    comparison_plan_hash,
    plan_signature,
    probes_from_json,
    probes_to_json,
    record_from_comparison,
    record_from_result,
    record_to_row,
    row_to_record,
    tuning_segments,
)


class _FakeProcess:
    """샘플 산출물을 지정 크기로 만들고 취소 여부를 흉내 내는 가짜 프로세스"""

    def __init__(self, args: Sequence[str], *, size: int, cancel: threading.Event | None) -> None:
        self._args: list[str] = list(args)
        self._size: int = size
        self._cancel: threading.Event | None = cancel
        self._cancelled: bool = False

    def start(self) -> None:
        Path(self._args[-1]).write_bytes(b"x" * self._size)

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        if self._cancelled:
            return ProcessOutcome(returncode=None, cancelled=True, stderr_tail=())
        return ProcessOutcome(returncode=0, cancelled=False, stderr_tail=())

    def cancel(self) -> None:
        self._cancelled = True

    def pause(self) -> None:
        """가짜 일시중지"""

    def resume(self) -> None:
        """가짜 재개"""

    def set_priority(self, name: str) -> None:
        """가짜 우선순위"""


class _FailedSample(_FakeProcess):
    """샘플 인코딩이 실패한 가짜 프로세스: 산출물 없이 실패 코드를 돌려줌"""

    def __init__(self, args: Sequence[str]) -> None:
        super().__init__(args, size=0, cancel=None)

    def start(self) -> None:
        """산출물을 만들지 않음"""

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        return ProcessOutcome(returncode=1, cancelled=False, stderr_tail=())


def _plan(
    tmp: str,
    *,
    quality: float = 22.0,
    scale_filter: str | None = None,
    crop_filter: str | None = None,
) -> EncodePlan:
    layout = parse_stream_layout({"streams": [{"index": 0, "codec_type": "video", "codec_name": "hevc"}]})
    return build_encode_plan(
        source_path=os.path.join(tmp, "in.mp4"),
        part_path=os.path.join(tmp, "out.mp4.part"),
        output_path=os.path.join(tmp, "out.mp4"),
        source_ext="mp4",
        encoder="hevc_nvenc",
        quality=quality,
        fps=30.0,
        layout=layout,
        container_policy=CONTAINER_POLICY_MP4,
        tag_value="v=1",
        scale_filter=scale_filter,
        crop_filter=crop_filter,
        output_size=(1920, 1080) if scale_filter is not None else None,
    )


def _job(**overrides: object) -> TuneJob:
    values: dict[str, object] = {
        "source_path": "C:/work/in.mp4",
        "source_size": 1000,
        "source_mtime_ns": 42,
        "source_duration_sec": 600.0,
        "encoder": "hevc_nvenc",
        "baseline_quality": 22.0,
        "width": 3840,
        "height": 2160,
        "source_fingerprint": "c" * 32,
    }
    values.update(overrides)
    return TuneJob(**values)  # type: ignore[arg-type]


def _factory(size: int = 10, cancel: threading.Event | None = None) -> Callable[..., _FakeProcess]:
    """산출물 크기가 같은 가짜 프로세스 팩토리"""
    def _make(args: Sequence[str], _on_line: Callable[[str], None]) -> _FakeProcess:
        return _FakeProcess(args, size=size, cancel=cancel)

    return _make


def _probe(
    plan: EncodePlan,
    *,
    segments: Sequence[tuple[float, float]],
    quality: float,
    process_factory: Callable[..., _FakeProcess] | None = None,
    metric_runner: Callable[[list[str], str], tuple[int, str]] | None = None,
    cancel_event: threading.Event | None = None,
    has_vmaf: bool = True,
    reference_size: tuple[int, int] | None = None,
) -> QualityProbe:
    """측정 모듈의 `measure_probe`를 가짜 실행 자원 묶음과 함께 호출"""
    runtime = ProbeRuntime(
        ffmpeg_exec="ffmpeg",
        process_factory=process_factory if process_factory is not None else _factory(),
        metric_runner=metric_runner if metric_runner is not None else (lambda _args, _work: (0, "")),
        cancel_event=cancel_event,
        control=None,
        batch_id=0,
        process_priority=None,
    )
    return measure_probe(
        runtime,
        plan=plan,
        segments=segments,
        quality=quality,
        has_vmaf=has_vmaf,
        reference_size=reference_size,
    )


def _tune_call(*, job: TuneJob, plan: EncodePlan, **options: Any) -> TuneResult:
    """기존 키워드 입력을 요청/옵션 객체로 묶어 정밀 탐색 진입점을 부름"""
    return service.tune_quality_for_video(
        request=TuneRequest(job=job, plan=plan),
        options=TuneOptions(**options),
    )


def _compare_call(
    *,
    job: TuneJob,
    original_plan: EncodePlan,
    candidate_plan: EncodePlan,
    baseline_quality: float,
    protect_quality: float,
    candidate_probe: QualityProbe | None = None,
    **options: Any,
) -> DownscaleComparison:
    """기존 키워드 입력을 비교 요청/옵션 객체로 묶어 축소 비교 진입점을 부름"""
    return service.compare_downscale_samples(
        request=CompareRequest(
            job=job,
            original_plan=original_plan,
            candidate_plan=candidate_plan,
            original_quality=protect_quality,
            candidate_quality=baseline_quality,
            candidate_probe=candidate_probe,
        ),
        options=ProbeOptions(**options),
    )


def _tune_cached_call(*, job: TuneJob, plan: EncodePlan, cache: SampleTunerCache, **options: Any) -> TuneResult:
    """기존 키워드 입력을 요청/옵션 객체로 묶어 캐시 진입점을 부름"""
    return service.tune_quality_cached(
        request=TuneRequest(job=job, plan=plan),
        options=TuneOptions(**options),
        cache=cache,
    )


def _compare_cached_call(
    *,
    job: TuneJob,
    original_plan: EncodePlan,
    candidate_plan: EncodePlan,
    original_quality: float,
    cache: SampleTunerCache,
    candidate_quality: float | None = None,
    candidate_probe: QualityProbe | None = None,
    **options: Any,
) -> DownscaleComparison:
    """기존 키워드 입력을 비교 요청/옵션 객체로 묶어 캐시 비교 진입점을 부름"""
    return service.compare_downscale_cached(
        request=CompareRequest(
            job=job,
            original_plan=original_plan,
            candidate_plan=candidate_plan,
            original_quality=original_quality,
            candidate_quality=candidate_quality,
            candidate_probe=candidate_probe,
        ),
        options=ProbeOptions(**options),
        cache=cache,
    )


class TestTunerRequestContracts(unittest.TestCase):
    """요청/옵션 dataclass가 불변이고 공통 옵션을 상속하는지 확인"""

    def test_requests_and_options_are_frozen_slots(self) -> None:
        with TemporaryDirectory() as tmp:
            request = TuneRequest(job=_job(), plan=_plan(tmp))
            comparison = CompareRequest(
                job=_job(),
                original_plan=_plan(tmp),
                candidate_plan=_plan(tmp),
                original_quality=26.0,
            )
        options = TuneOptions(max_probes=2, black_ratios=(0.0, 0.9, 0.0))
        self.assertIsInstance(options, ProbeOptions)
        self.assertEqual(options.max_probes, 2)
        self.assertFalse(hasattr(request, "__dict__"))
        self.assertFalse(hasattr(comparison, "__dict__"))
        self.assertFalse(hasattr(options, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            attribute = "max_probes"
            setattr(options, attribute, 9)

    def test_compare_request_defaults_candidate_probe_to_none(self) -> None:
        with TemporaryDirectory() as tmp:
            request = CompareRequest(
                job=_job(),
                original_plan=_plan(tmp),
                candidate_plan=_plan(tmp),
                original_quality=26.0,
            )
        self.assertIsNone(request.candidate_quality)
        self.assertIsNone(request.candidate_probe)
        self.assertEqual(request.original_quality, 26.0)


class TestSegmentSelection(unittest.TestCase):
    """공통 구간 규칙에서 대표 2~3구간을 고르고 검은 구간을 빼는지 확인"""

    def test_long_video_picks_three_segments_inside_range(self) -> None:
        segments = tuning_segments(600.0)
        self.assertEqual(len(segments), 3)
        for start, duration in segments:
            self.assertGreaterEqual(start, 60.0 - 1e-6)
            self.assertLessEqual(start + duration, 600.0 + 1e-6)

    def test_short_video_keeps_single_whole_segment(self) -> None:
        self.assertEqual(tuning_segments(12.0), ((0.0, 12.0),))

    def test_black_segments_are_skipped(self) -> None:
        segments = tuning_segments(600.0, (0.9, 0.1, 0.95))
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0], tuning_segments(600.0)[1])

    def test_all_black_returns_no_segments(self) -> None:
        """모든 대표 구간이 검은 화면이면 빈 튜플로 측정 불가를 알리는지 확인"""
        self.assertEqual(tuning_segments(600.0, (1.0, 1.0, 1.0)), ())

    def test_zero_duration_has_no_segments(self) -> None:
        self.assertEqual(tuning_segments(0.0), ())

    def test_black_ratios_scan_returns_none_for_missing_file(self) -> None:
        """원본 파일이 없으면 실제 스캔 없이 None을 돌려 검은 구간 제외를 건너뛰는지 확인"""
        with TemporaryDirectory() as tmp:
            self.assertIsNone(service.tuning_black_ratios(os.path.join(tmp, "missing.mp4"), 600.0))


class TestProbeMeasurement(unittest.TestCase):
    """가짜 프로세스와 가짜 지표 실행기로 프로브 산출과 지표 대체, 임시 폴더 정리를 확인"""

    def test_vmaf_probe_uses_median_and_sample_bitrate(self) -> None:
        with TemporaryDirectory() as tmp:
            created: list[str] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                created.append(work_dir)
                Path(work_dir, LOG_NAME_VMAF).write_text(
                    '{"pooled_metrics": {"vmaf": {"mean": 98.5}}}', encoding="utf-8"
                )
                return 0, ""

            probe = _probe(
                plan=_plan(tmp),
                segments=((10.0, 2.0), (20.0, 2.0), (30.0, 2.0)),
                quality=22.0,
                process_factory=_factory(size=1000),
                metric_runner=_runner,
                has_vmaf=True,
                cancel_event=None,
            )
            self.assertEqual(probe.quality, 22.0)
            self.assertEqual(probe.vmaf, 98.5)
            self.assertIsNone(probe.ssim)
            self.assertGreater(probe.bitrate_kbps, 0.0)
            for work_dir in created:
                self.assertFalse(os.path.exists(work_dir))

    def test_missing_vmaf_falls_back_to_ssim(self) -> None:
        with TemporaryDirectory() as tmp:
            calls: list[str] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                metric = LOG_NAME_VMAF if "libvmaf" in " ".join(args) else LOG_NAME_SSIM
                calls.append(metric)
                if metric == LOG_NAME_VMAF:
                    return 1, ""
                Path(work_dir, LOG_NAME_SSIM).write_text(
                    "n:1 Y:0.999 U:0.999 V:0.999 All:0.998 (54.0)\n", encoding="utf-8"
                )
                return 0, ""

            probe = _probe(
                plan=_plan(tmp),
                segments=((10.0, 2.0),),
                quality=23.0,
                process_factory=_factory(),
                metric_runner=_runner,
                has_vmaf=True,
                cancel_event=None,
            )
            self.assertIsNone(probe.vmaf)
            self.assertAlmostEqual(probe.ssim or 0.0, 0.998)
            self.assertIn(LOG_NAME_SSIM, calls)

    def test_probe_upscales_for_downscale_plan_and_uses_reference_model(self) -> None:
        """축소 계획 프로브가 샘플을 원본 크기로 되돌리고 모델을 원본 높이에서 고르는지 확인"""
        with TemporaryDirectory() as tmp:
            graphs: list[str] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                graphs.append(args[args.index("-lavfi") + 1])
                Path(work_dir, LOG_NAME_VMAF).write_text(
                    '{"pooled_metrics": {"vmaf": {"mean": 96.5}}}', encoding="utf-8"
                )
                return 0, ""

            probe = _probe(
                plan=_plan(
                    tmp,
                    scale_filter="scale=1920:1080",
                    crop_filter="crop=3840:1600:0:280",
                ),
                segments=((10.0, 2.0),),
                quality=22.0,
                process_factory=_factory(),
                metric_runner=_runner,
                has_vmaf=True,
                cancel_event=None,
            )
            self.assertEqual(probe.vmaf, 96.5)
            self.assertTrue(graphs)
            self.assertIn("crop=3840:1600:0:280[ref]", graphs[0])
            self.assertIn("scale=3840:1600:flags=bicubic[dist]", graphs[0])
            self.assertIn(f"model=version={VMAF_MODEL_4K}", graphs[0])

    def test_probe_keeps_default_model_for_small_reference(self) -> None:
        """4K 미만 기준은 기본 모델을 쓰고 축소가 없으면 샘플을 되돌리지 않음"""
        with TemporaryDirectory() as tmp:
            graphs: list[str] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                graphs.append(args[args.index("-lavfi") + 1])
                Path(work_dir, LOG_NAME_VMAF).write_text(
                    '{"pooled_metrics": {"vmaf": {"mean": 95.0}}}', encoding="utf-8"
                )
                return 0, ""

            probe = _probe(
                plan=_plan(tmp),
                segments=((10.0, 2.0),),
                quality=22.0,
                process_factory=_factory(),
                metric_runner=_runner,
                has_vmaf=True,
                cancel_event=None,
                reference_size=(1920, 1080),
            )
            self.assertEqual(probe.vmaf, 95.0)
            self.assertIn(f"model=version={VMAF_MODEL_DEFAULT}", graphs[0])
            self.assertNotIn("scale=", graphs[0])

    def test_failed_segment_returns_empty_probe(self) -> None:
        with TemporaryDirectory() as tmp:
            probe = _probe(
                plan=_plan(tmp),
                segments=((10.0, 2.0), (20.0, 2.0)),
                quality=22.0,
                process_factory=_factory(size=0),
                metric_runner=lambda _args, _work: (0, ""),
                has_vmaf=True,
                cancel_event=None,
            )
            self.assertFalse(probe.measurable)
            self.assertEqual(probe.bitrate_kbps, 0.0)

    def test_cancel_before_measure_returns_empty_probe(self) -> None:
        with TemporaryDirectory() as tmp:
            cancel = threading.Event()
            cancel.set()
            probe = _probe(
                plan=_plan(tmp),
                segments=((10.0, 2.0),),
                quality=22.0,
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (0, ""),
                has_vmaf=True,
                cancel_event=cancel,
            )
            self.assertFalse(probe.measurable)

    def test_probe_subsamples_vmaf_frames_like_frame_analysis(self) -> None:
        """프로브의 VMAF 지표가 화질 분석과 같은 프레임 간격을 쓰는지 확인"""
        with TemporaryDirectory() as tmp:
            graphs: list[str] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                graphs.append(args[args.index("-lavfi") + 1])
                Path(work_dir, LOG_NAME_VMAF).write_text(
                    '{"pooled_metrics": {"vmaf": {"mean": 97.0}}}', encoding="utf-8"
                )
                return 0, ""

            probe = _probe(
                plan=_plan(tmp),
                segments=((10.0, 2.0), (20.0, 2.0)),
                quality=22.0,
                process_factory=_factory(),
                metric_runner=_runner,
                has_vmaf=True,
                cancel_event=None,
            )
            self.assertEqual(probe.vmaf, 97.0)
            self.assertEqual(len(graphs), 2)
            for graph in graphs:
                self.assertIn(f"n_subsample={VMAF_SUBSAMPLE}", graph)

    def test_metric_command_records_exit_code(self) -> None:
        """지표 명령이 성공하면 명령 기록에 종료 코드가 채워지는지 확인"""
        with TemporaryDirectory() as tmp:
            command_history.clear()
            self.addCleanup(command_history.clear)

            def _runner(_args: list[str], work_dir: str) -> tuple[int, str]:
                Path(work_dir, LOG_NAME_VMAF).write_text(
                    '{"pooled_metrics": {"vmaf": {"mean": 97.0}}}', encoding="utf-8"
                )
                return 0, ""

            measure_segment_metric(
                runner=_runner,
                command=["ffmpeg", "-i", "a.mp4"],
                work_dir=tmp,
                metric="vmaf",
                log_name=LOG_NAME_VMAF,
                source_path="C:/work/in.mp4",
            )
            record = command_history.latest()
            self.assertIsNotNone(record)
            assert record is not None
            self.assertEqual(record.exit_code, 0)

    def test_metric_reads_sample_written_by_engine(self) -> None:
        """지표 명령의 왜곡 입력이 샘플 엔진이 실제로 쓴 구간 파일인지 확인

        - 경로 이름이 어긋나면 FFmpeg가 입력 부재로 실패해 모든 프로브가 측정 불가가 됨
        """
        with TemporaryDirectory() as tmp:
            seen_inputs: list[str] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                distorted = args[args.index("-i") + 1]
                seen_inputs.append(distorted)
                if not os.path.exists(distorted):
                    return 1, ""
                Path(work_dir, LOG_NAME_VMAF).write_text(
                    '{"pooled_metrics": {"vmaf": {"mean": 97.0}}}', encoding="utf-8"
                )
                return 0, ""

            probe = _probe(
                plan=_plan(tmp),
                segments=((10.0, 2.0), (20.0, 2.0)),
                quality=22.0,
                process_factory=_factory(),
                metric_runner=_runner,
                has_vmaf=True,
                cancel_event=None,
            )
            self.assertEqual(probe.vmaf, 97.0)
            self.assertEqual(
                [os.path.basename(path) for path in seen_inputs], ["seg_0.mp4", "seg_1.mp4"]
            )

    def test_metric_command_seeks_reference_only(self) -> None:
        args = build_segment_metric_command(
            ffmpeg_executable="ffmpeg",
            distorted_path="a.mp4",
            reference_path="b.mp4",
            start_sec=12.5,
            duration_sec=2.0,
            metric="vmaf",
            model="vmaf_v0.6.1",
            log_name="metric_vmaf.json",
        )
        self.assertEqual(args[args.index("-ss") + 1], "12.500")
        self.assertEqual(args[4], "-i")
        self.assertEqual(args[5], "a.mp4")
        self.assertIn("libvmaf=model=version=vmaf_v0.6.1", " ".join(args))

    def test_metric_command_without_crop_keeps_plain_inputs(self) -> None:
        """크롭도 축소도 없으면 기존 지표 필터 문자열을 그대로 씀"""
        args = build_segment_metric_command(
            ffmpeg_executable="ffmpeg",
            distorted_path="a.mp4",
            reference_path="b.mp4",
            start_sec=0.0,
            duration_sec=2.0,
            metric="ssim",
            model="vmaf_v0.6.1",
            log_name=LOG_NAME_SSIM,
        )
        self.assertEqual(args[args.index("-lavfi") + 1], f"[0:v][1:v]ssim=stats_file={LOG_NAME_SSIM}")

    def test_metric_command_crops_reference_for_cropped_plan(self) -> None:
        """크롭 계획이면 기준에 같은 crop을 적용하고 샘플 크기는 그대로 둠"""
        args = build_segment_metric_command(
            ffmpeg_executable="ffmpeg",
            distorted_path="a.mp4",
            reference_path="b.mp4",
            start_sec=0.0,
            duration_sec=2.0,
            metric="ssim",
            model="vmaf_v0.6.1",
            log_name=LOG_NAME_SSIM,
            crop_filter="crop=1600:900:160:0",
        )
        graph = args[args.index("-lavfi") + 1]
        self.assertEqual(
            graph, f"[1:v]crop=1600:900:160:0[ref];[0:v][ref]ssim=stats_file={LOG_NAME_SSIM}"
        )
        self.assertNotIn("scale=", graph)

    def test_metric_command_upscales_distorted_to_reference_size(self) -> None:
        """축소 계획이면 기준은 전체 프레임 그대로 두고 샘플을 기준 크기로 되돌림"""
        args = build_segment_metric_command(
            ffmpeg_executable="ffmpeg",
            distorted_path="a.mp4",
            reference_path="b.mp4",
            start_sec=0.0,
            duration_sec=2.0,
            metric="ssim",
            model="vmaf_v0.6.1",
            log_name=LOG_NAME_SSIM,
            upscale_size=(3840, 2160),
        )
        graph = args[args.index("-lavfi") + 1]
        self.assertEqual(
            graph,
            f"[0:v]scale=3840:2160:flags=bicubic[dist];[dist][1:v]ssim=stats_file={LOG_NAME_SSIM}",
        )

    def test_metric_command_combines_crop_and_upscale(self) -> None:
        """크롭과 축소가 함께 있는 계획은 crop 뒤 기준 크기로 샘플을 되돌림"""
        args = build_segment_metric_command(
            ffmpeg_executable="ffmpeg",
            distorted_path="a.mp4",
            reference_path="b.mp4",
            start_sec=0.0,
            duration_sec=2.0,
            metric="vmaf",
            model="vmaf_v0.6.1",
            log_name=LOG_NAME_VMAF,
            crop_filter="crop=1920:1080:0:0",
            upscale_size=(1920, 1080),
        )
        graph = args[args.index("-lavfi") + 1]
        self.assertEqual(
            graph,
            "[1:v]crop=1920:1080:0:0[ref];[0:v]scale=1920:1080:flags=bicubic[dist];"
            f"[dist][ref]libvmaf=model=version=vmaf_v0.6.1:n_threads={VMAF_THREADS}"
            f":log_path={LOG_NAME_VMAF}:log_fmt=json",
        )



class TestUnmeasurableCauses(unittest.TestCase):
    """측정 불가로 끝난 프로브와 탐색 결과에 원인 코드가 남는지 확인"""

    def test_failed_segments_report_the_cause(self) -> None:
        """샘플 구간 일부가 실패하면 구간 실패 원인 코드를 남기는지 확인"""
        with TemporaryDirectory() as tmp:
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=lambda args, _line: _FailedSample(args),
                metric_runner=lambda _args, _work: (0, ""),
            )
            self.assertEqual(result.reason, REASON_UNMEASURABLE)
            self.assertEqual(result.cause, CAUSE_SEGMENTS_FAILED)

    def test_time_budget_reports_the_cause(self) -> None:
        """지표 측정이 제한 시간을 넘기면 시간 예산 원인 코드를 남기는지 확인"""
        with TemporaryDirectory() as tmp:
            def _runner(_args: list[str], _work_dir: str) -> tuple[int, str]:
                raise TimeoutError

            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=_runner,
            )
            self.assertEqual(result.reason, REASON_UNMEASURABLE)
            self.assertEqual(result.cause, CAUSE_TIME_BUDGET)

    def test_cancelled_search_reports_the_cause(self) -> None:
        """사용자 취소로 멈춘 탐색이 취소 원인 코드를 남기는지 확인"""
        with TemporaryDirectory() as tmp:
            cancel = threading.Event()
            cancel.set()
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (0, ""),
                cancel_event=cancel,
            )
            self.assertEqual(result.reason, REASON_UNMEASURABLE)
            self.assertEqual(result.cause, CAUSE_CANCELLED)

    def test_no_metric_reports_the_cause(self) -> None:
        """VMAF와 SSIM 모두 점수를 내지 못하면 지표 없음 원인 코드를 남기는지 확인"""
        with TemporaryDirectory() as tmp:
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (1, ""),
            )
            self.assertEqual(result.reason, REASON_UNMEASURABLE)
            self.assertEqual(result.cause, CAUSE_NO_METRIC)

    def test_measure_error_reports_the_cause(self) -> None:
        """측정 함수가 예외를 던지면 측정 오류 원인 코드를 남기는지 확인"""
        with TemporaryDirectory() as tmp:
            def _runner(_args: list[str], _work_dir: str) -> tuple[int, str]:
                raise RuntimeError("지표 실행 실패")

            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=_runner,
            )
            self.assertEqual(result.reason, REASON_UNMEASURABLE)
            self.assertEqual(result.cause, CAUSE_MEASURE_ERROR)

    def test_no_usable_segments_reports_the_cause(self) -> None:
        """검은 구간을 빼고 남는 구간이 없으면 구간 없음 원인 코드를 남기는지 확인"""
        with TemporaryDirectory() as tmp:
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (0, ""),
                black_ratios=(1.0, 1.0, 1.0),
            )
            self.assertEqual(result.reason, REASON_UNMEASURABLE)
            self.assertEqual(result.cause, CAUSE_NO_SEGMENTS)
            self.assertEqual(result.probes, ())

    def test_unknown_reference_size_reports_the_cause(self) -> None:
        """축소 계획의 기준 화소 크기를 모르면 기준 크기 없음 원인 코드를 남기는지 확인"""
        with TemporaryDirectory() as tmp:
            result = _tune_call(
                job=_job(width=0, height=0),
                plan=_plan(tmp, scale_filter="scale=1920:1080"),
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (0, ""),
            )
            self.assertEqual(result.reason, REASON_UNMEASURABLE)
            self.assertEqual(result.cause, CAUSE_REFERENCE_SIZE_UNKNOWN)

    def test_comparison_without_segments_reports_the_cause(self) -> None:
        """모든 대표 구간이 검은 화면인 비교가 구간 없음 원인 코드를 남기는지 확인"""
        with TemporaryDirectory() as tmp:
            comparison = _compare_call(
                job=_job(),
                original_plan=_plan(tmp, quality=26.0),
                candidate_plan=_plan(tmp, quality=22.0, scale_filter="scale=1920:1080"),
                baseline_quality=22.0,
                protect_quality=26.0,
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (0, ""),
                black_ratios=(1.0, 1.0, 1.0),
            )
            self.assertEqual(comparison.reason, REASON_UNMEASURABLE)
            self.assertEqual(comparison.cause, CAUSE_NO_SEGMENTS)

    def test_comparison_without_reference_size_reports_the_cause(self) -> None:
        """기준 화소 크기를 모르는 비교가 기준 크기 없음 원인 코드를 남기는지 확인"""
        with TemporaryDirectory() as tmp:
            comparison = _compare_call(
                job=_job(width=0, height=0),
                original_plan=_plan(tmp, quality=26.0),
                candidate_plan=_plan(tmp, quality=22.0, scale_filter="scale=1920:1080"),
                baseline_quality=22.0,
                protect_quality=26.0,
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (0, ""),
            )
            self.assertEqual(comparison.reason, REASON_UNMEASURABLE)
            self.assertEqual(comparison.cause, CAUSE_REFERENCE_SIZE_UNKNOWN)


class _QualityTracker:
    """가짜 팩토리와 지표 실행기가 한 프로브의 품질값을 주고받는 공용 보관소

    - 샘플 엔진이 구간 병렬 인코딩을 마친 뒤 지표를 재는 순서를 그대로 이용
    """

    def __init__(self, *, at_baseline: float = 99.5, slope: float = 0.4) -> None:
        self._at_baseline: float = at_baseline
        self._slope: float = slope
        self.pending: list[float] = []

    def factory(self, args: Sequence[str], _on_line: Callable[[str], None]) -> _FakeProcess:
        """인자에서 이번 프로브의 품질값을 읽어 가짜 프로세스 생성"""
        for index, item in enumerate(args):
            if item in ("-cq", "-crf", "-qp") and index + 1 < len(args):
                self.pending.append(float(args[index + 1]))
                break
        return _FakeProcess(args, size=1000, cancel=None)

    def runner(self, args: list[str], work_dir: str) -> tuple[int, str]:
        """대기 중인 품질값 기준으로 VMAF 로그를 씀"""
        quality = self.pending.pop(0) if self.pending else 22.0
        vmaf = self._at_baseline - self._slope * (quality - 22.0)
        Path(work_dir, LOG_NAME_VMAF).write_text(
            f'{{"pooled_metrics": {{"vmaf": {{"mean": {vmaf:.4f}}}}}}}', encoding="utf-8"
        )
        return 0, ""


class _PriorityRecorder(_FakeProcess):
    """적용된 우선순위를 모으는 가짜 프로세스"""

    def __init__(self, args: Sequence[str], seen: list[str]) -> None:
        super().__init__(args, size=1000, cancel=None)
        self._seen = seen

    def set_priority(self, name: str) -> None:
        self._seen.append(name)


class TestTuneQualityForVideo(unittest.TestCase):
    """탐색 서비스가 실제 샘플 경로와 취소, 지표 대체를 올바로 엮는지 확인"""

    def test_converged_search_returns_passing_quality(self) -> None:
        with TemporaryDirectory() as tmp:
            tracker = _QualityTracker()
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=tracker.factory,
                metric_runner=tracker.runner,
            )
            self.assertTrue(result.converged)
            self.assertEqual(result.reason, REASON_CONVERGED)
            self.assertLessEqual(len(result.probes), 4)
            self.assertIsNotNone(result.best_probe)
            self.assertGreater(result.best_quality, 22.0)

    def test_process_priority_reaches_tuning_sample_processes(self) -> None:
        """tune_quality_for_video가 설정 우선순위를 샘플 프로세스마다 적용하는지 확인"""
        with TemporaryDirectory() as tmp:
            seen: list[str] = []
            tracker = _QualityTracker()

            def _factory(args: Sequence[str], _on_line: Callable[[str], None]) -> _FakeProcess:
                tracker.factory(args, _on_line)
                return _PriorityRecorder(args, seen)

            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory,
                metric_runner=tracker.runner,
                process_priority="below_normal",
            )
            self.assertTrue(result.converged)
            self.assertTrue(seen)
            self.assertEqual(set(seen), {"below_normal"})

    def test_downscale_plan_uses_job_size_for_metric_geometry(self) -> None:
        """축소 계획 탐색이 TuneJob의 원본 크기로 지표 기하를 맞추는지 확인"""
        with TemporaryDirectory() as tmp:
            graphs: list[str] = []
            tracker = _QualityTracker()

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                graphs.append(args[args.index("-lavfi") + 1])
                return tracker.runner(args, work_dir)

            result = _tune_call(
                job=_job(),
                plan=_plan(tmp, scale_filter="scale=1920:1080", crop_filter="crop=3840:1600:0:280"),
                process_factory=tracker.factory,
                metric_runner=_runner,
            )
            self.assertTrue(result.converged)
            self.assertTrue(graphs)
            for graph in graphs:
                self.assertIn("scale=3840:1600:flags=bicubic[dist]", graph)
                self.assertIn("crop=3840:1600:0:280[ref]", graph)

    def test_downscale_plan_without_source_size_skips_measurement(self) -> None:
        """원본 화소 크기를 모르는 축소 계획은 샘플 인코딩 없이 측정 불가로 되돌리는지 확인"""
        with TemporaryDirectory() as tmp:
            calls: list[str] = []

            def _factory(args: Sequence[str], _on_line: Callable[[str], None]) -> _FakeProcess:
                calls.append("factory")
                return _FakeProcess(args, size=10, cancel=None)

            def _runner(_args: list[str], _work_dir: str) -> tuple[int, str]:
                calls.append("runner")
                return 0, ""

            result = _tune_call(
                job=_job(width=0, height=0),
                plan=_plan(tmp, scale_filter="scale=1920:1080"),
                process_factory=_factory,
                metric_runner=_runner,
            )
            self.assertEqual(calls, [])
            self.assertFalse(result.converged)
            self.assertEqual(result.reason, REASON_UNMEASURABLE)
            self.assertEqual(result.best_quality, 22.0)
            self.assertEqual(result.probes, ())

    def test_cancelled_search_returns_unconverged(self) -> None:
        with TemporaryDirectory() as tmp:
            cancel = threading.Event()
            cancel.set()
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (0, ""),
                cancel_event=cancel,
            )
            self.assertFalse(result.converged)

    def test_unmeasurable_scores_fall_back_to_baseline(self) -> None:
        with TemporaryDirectory() as tmp:
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (1, ""),
            )
            self.assertFalse(result.converged)
            self.assertEqual(result.best_quality, 22.0)

    def test_low_curve_falls_back_to_baseline(self) -> None:
        with TemporaryDirectory() as tmp:
            tracker = _QualityTracker(at_baseline=80.0)
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=tracker.factory,
                metric_runner=tracker.runner,
            )
            self.assertFalse(result.converged)
            self.assertEqual(result.reason, REASON_FALLBACK_BASELINE)
            self.assertEqual(result.best_quality, 22.0)

    def test_probe_callback_reports_index_and_total(self) -> None:
        """탐색이 프로브를 재기 전에 차례와 상한, 품질값을 콜백으로 알리는지 확인"""
        with TemporaryDirectory() as tmp:
            tracker = _QualityTracker()
            seen: list[tuple[int, int, float]] = []
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=tracker.factory,
                metric_runner=tracker.runner,
                on_probe=lambda index, total, quality: seen.append((index, total, quality)),
            )
            self.assertEqual([index for index, _total, _q in seen], list(range(1, len(result.probes) + 1)))
            self.assertTrue(all(total == 5 for _index, total, _q in seen))
            self.assertGreater(seen[0][2], 0.0)

    def test_cancel_mid_search_leaves_no_temp_dirs(self) -> None:
        with TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            cancel = threading.Event()
            tracker = _QualityTracker()

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                cancel.set()
                return tracker.runner(args, work_dir)

            with mock.patch("tempfile.tempdir", tmp):
                result = _tune_call(
                    job=_job(),
                    plan=_plan(tmp),
                    process_factory=tracker.factory,
                    metric_runner=_runner,
                    cancel_event=cancel,
                )
            self.assertFalse(result.converged)
            leftovers = [path.name for path in tmp_root.iterdir() if path.name.startswith("d18_tuner_")]
            self.assertEqual(leftovers, [])

    def test_time_budget_stops_a_hanging_probe_without_ssim_fallback(self) -> None:
        """첫 프로브가 예산을 넘겨도 SSIM 대체나 두 번째 프로브 없이 그 영상만 멈추는지 확인

        - 배치 취소 신호는 건드리지 않아야 항목이 취소가 아니라 기준/최고값 유지로 끝남
        """
        with TemporaryDirectory() as tmp:
            elapsed = {"now": 0.0}
            metrics: list[str] = []
            probes: list[tuple[int, float]] = []
            batch_cancel = threading.Event()

            def _clock() -> float:
                return elapsed["now"]

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                metrics.append("vmaf" if "libvmaf" in " ".join(args) else "ssim")
                elapsed["now"] += 500.0
                Path(work_dir, LOG_NAME_VMAF).write_text(
                    '{"pooled_metrics": {"vmaf": {"mean": 99.0}}}', encoding="utf-8"
                )
                return 0, ""

            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=_runner,
                on_probe=lambda index, _total, quality: probes.append((index, quality)),
                cancel_event=batch_cancel,
                max_elapsed_sec=120.0,
                clock=_clock,
            )
            self.assertEqual([index for index, _quality in probes], [1])
            self.assertEqual(metrics, ["vmaf"])
            self.assertFalse(result.converged)
            self.assertEqual(result.best_quality, 22.0)
            self.assertFalse(batch_cancel.is_set())

    def test_zero_time_budget_does_not_divide_by_zero(self) -> None:
        """예산이 0으로 저장된 배치를 이어서 실행해도 추적 줄을 남기고 죽지 않는지 확인"""
        with TemporaryDirectory() as tmp:
            with self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG") as captured:
                result = _tune_call(
                    job=_job(),
                    plan=_plan(tmp),
                    process_factory=_factory(),
                    metric_runner=lambda _args, _work: (0, ""),
                    max_elapsed_sec=0.0,
                )
            self.assertFalse(result.converged)
            self.assertTrue(
                any("stage=tune_search" in record.getMessage() for record in captured.records)
            )

    def test_all_black_segments_skip_measurement(self) -> None:
        """모든 대표 구간이 검은 화면이면 샘플 프로세스 없이 측정 불가로 되돌리는지 확인"""
        with TemporaryDirectory() as tmp:
            calls: list[str] = []

            def _factory(args: Sequence[str], _on_line: Callable[[str], None]) -> _FakeProcess:
                calls.append("factory")
                return _FakeProcess(args, size=10, cancel=None)

            def _runner(_args: list[str], _work_dir: str) -> tuple[int, str]:
                calls.append("runner")
                return 0, ""

            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory,
                metric_runner=_runner,
                black_ratios=(1.0, 1.0, 1.0),
            )
            self.assertEqual(calls, [])
            self.assertFalse(result.converged)
            self.assertEqual(result.reason, REASON_UNMEASURABLE)
            self.assertEqual(result.best_quality, 22.0)
            self.assertEqual(result.probes, ())

    def test_ssim_only_probe_reports_ssim_substitution(self) -> None:
        """VMAF가 없어 SSIM으로 판정해도 결과 사유와 저장값에 SSIM 대체가 드러나는지 확인"""
        with TemporaryDirectory() as tmp:
            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                if "libvmaf" in " ".join(args):
                    return 1, ""
                Path(work_dir, LOG_NAME_SSIM).write_text(
                    "n:1 Y:0.999 U:0.999 V:0.999 All:0.998 (54.0)\n", encoding="utf-8"
                )
                return 0, ""

            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=_runner,
            )
            self.assertTrue(result.converged)
            self.assertIn("SSIM 대체", format_result_reason(result))


def _cache_key(**overrides: object) -> TuneCacheKey:
    values: dict[str, object] = {
        "filesize_bytes": 1000,
        "fingerprint": "c" * 32,
        "encoder": "hevc_nvenc",
        "baseline_quality": 22.0,
        "plan_hash": "abc123",
        "target_key": TuneTarget().cache_key,
    }
    values.update(overrides)
    return TuneCacheKey(**values)  # type: ignore[arg-type]


class TestSampleTunerCache(unittest.TestCase):
    """캐시 왕복, 버전 무효화, 옛 DB 호환, 계획 해시 반영을 확인"""

    def _cache(self, tmp: str) -> SampleTunerCache:
        return SampleTunerCache(os.path.join(tmp, "video_cache.sqlite3"))

    def test_roundtrip_preserves_probes_and_reason(self) -> None:
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            key = _cache_key()
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_QualityTracker().factory,
                metric_runner=_QualityTracker().runner,
            )
            cache.save(record_from_result(key, result, measured_at="2026-11-25T00:00:00Z"))
            loaded = cache.load(key)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.key, key)
            self.assertEqual(loaded.result, result)
            self.assertEqual(loaded.measured_at, "2026-11-25T00:00:00Z")
            self.assertEqual(cache.count(), 1)
            self.assertEqual(cache.clear(), 1)
            self.assertEqual(cache.count(), 0)

    def test_version_bump_invalidates_entry(self) -> None:
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            key = _cache_key()
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_QualityTracker().factory,
                metric_runner=_QualityTracker().runner,
            )
            cache.save(record_from_result(key, result))
            bumped = _cache_key(tuner_version=key.tuner_version + 1)
            self.assertIsNone(cache.load(bumped))

    def test_stale_version_two_rows_are_not_reused(self) -> None:
        """지표 모델과 기하 선택이 바뀌기 전 판(2)의 캐시 행을 재사용하지 않는지 확인"""
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            self.assertEqual(_cache_key().tuner_version, SAMPLE_TUNER_VERSION)
            self.assertGreaterEqual(SAMPLE_TUNER_VERSION, 4)
            stale = SampleTuneRecord(
                key=_cache_key(tuner_version=2),
                best_quality=24.0,
                converged=True,
                reason=REASON_CONVERGED,
                probes=(QualityProbe(quality=24.0, vmaf=97.0, ssim=0.997),),
                measured_at="2026-01-01T00:00:00Z",
            )
            cache.save(stale)
            self.assertEqual(cache.count(), 1)
            self.assertIsNone(cache.load(_cache_key()))

    def test_plan_hash_and_target_change_the_key(self) -> None:
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            key = _cache_key()
            result = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_QualityTracker().factory,
                metric_runner=_QualityTracker().runner,
            )
            cache.save(record_from_result(key, result))
            self.assertIsNone(cache.load(_cache_key(plan_hash="other")))
            self.assertIsNone(cache.load(_cache_key(target_key="99.000/0.990000")))

    def test_old_db_without_table_still_works(self) -> None:
        with TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "video_cache.sqlite3")
            legacy = sqlite3.connect(db_path)
            legacy.execute("CREATE TABLE video_props (filename TEXT PRIMARY KEY)")
            legacy.execute("INSERT INTO video_props VALUES ('a.mp4')")
            legacy.commit()
            legacy.close()
            cache = SampleTunerCache(db_path)
            self.assertEqual(cache.count(), 0)
            self.assertIsNone(cache.load(_cache_key()))

    def test_row_roundtrip_follows_columns(self) -> None:
        record = record_from_result(
            _cache_key(),
            TuneResult(
                best_quality=22.5,
                probes=(QualityProbe(quality=22.5, vmaf=98.7, ssim=0.997, bitrate_kbps=1500.0),),
                converged=True,
                reason=REASON_CONVERGED,
            ),
            measured_at="2026-11-25T00:00:00Z",
        )
        row = record_to_row(record)
        self.assertEqual(len(row), len(CACHE_COLUMNS))
        self.assertEqual(row_to_record(row), record)

    def test_probes_json_roundtrip_and_bad_json(self) -> None:
        probes = (
            QualityProbe(quality=22.5, vmaf=98.7, ssim=None, bitrate_kbps=1234.5),
            QualityProbe(quality=23.0, vmaf=None, ssim=0.998, bitrate_kbps=900.0),
        )
        self.assertEqual(probes_from_json(probes_to_json(probes)), probes)
        self.assertEqual(probes_from_json("not json"), ())
        self.assertEqual(probes_from_json('{"a": 1}'), ())

    def test_plan_signature_changes_with_scale_and_crop(self) -> None:
        with TemporaryDirectory() as tmp:
            plain = plan_signature(_plan(tmp))
            scaled = plan_signature(_plan(tmp, scale_filter="scale=1920:1080"))
            self.assertNotEqual(plain, scaled)
            self.assertEqual(plain, plan_signature(_plan(tmp)))

    def test_probe_bitrate_zero_without_duration(self) -> None:
        self.assertEqual(probe_bitrate_kbps(1000, 0.0), 0.0)
        self.assertEqual(probe_bitrate_kbps(0, 2.0), 0.0)
        self.assertAlmostEqual(probe_bitrate_kbps(250_000, 2.0), 1000.0)

    def test_trace_lines_report_cache_miss_probe_scores_and_search_end(self) -> None:
        """추적 줄: 캐시 미스, 프로브 점수, 탐색 끝 이유를 한 실행에서 남김"""
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            tracker = _QualityTracker()
            captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
            with captured as logs:
                _tune_cached_call(
                    job=_job(),
                    plan=_plan(tmp),
                    cache=cache,
                    process_factory=tracker.factory,
                    metric_runner=tracker.runner,
                )
            lines = [record.getMessage() for record in logs.records if TRACE_PREFIX in record.getMessage()]
            self.assertTrue(any("stage=tune_cache" in line and "hit=0" in line for line in lines), lines)
            self.assertTrue(any("stage=probe" in line and "median=" in line for line in lines), lines)
            self.assertTrue(any("stage=probe_metric" in line for line in lines), lines)
            self.assertTrue(any("stage=tune_search" in line and "chosen=" in line for line in lines), lines)

    def test_cached_entry_skips_measurement(self) -> None:
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            calls: list[float] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                calls.append(1.0)
                return _QualityTracker().runner(args, work_dir)

            tracker = _QualityTracker()
            first = _tune_cached_call(
                job=_job(),
                plan=_plan(tmp),
                cache=cache,
                process_factory=tracker.factory,
                metric_runner=tracker.runner,
            )
            second = _tune_cached_call(
                job=_job(),
                plan=_plan(tmp),
                cache=cache,
                process_factory=_QualityTracker().factory,
                metric_runner=_runner,
            )
            self.assertEqual(first, second)
            self.assertEqual(calls, [])
            self.assertEqual(cache.count(), 1)

    def test_cached_tune_forwards_process_priority(self) -> None:
        """tune_quality_cached가 설정 우선순위를 샘플 탐색까지 넘기는지 확인"""
        with TemporaryDirectory() as tmp:
            tracker = _QualityTracker()
            seen: list[str] = []

            def _factory(args: Sequence[str], on_line: Callable[[str], None]) -> _FakeProcess:
                tracker.factory(args, on_line)
                return _PriorityRecorder(args, seen)

            _tune_cached_call(
                job=_job(),
                plan=_plan(tmp),
                cache=self._cache(tmp),
                process_factory=_factory,
                metric_runner=tracker.runner,
                process_priority="below_normal",
            )
            self.assertTrue(seen)
            self.assertEqual(set(seen), {"below_normal"})

    def test_cache_hit_after_the_file_is_moved_or_renamed(self) -> None:
        """같은 내용의 파일을 옮기거나 이름을 바꿔도 저장된 정밀 결정을 다시 쓰는지 확인"""
        with TemporaryDirectory() as first_dir, TemporaryDirectory() as second_dir:
            cache = self._cache(first_dir)
            job = _job()
            _tune_cached_call(
                job=job,
                plan=_plan(first_dir),
                cache=cache,
                process_factory=_QualityTracker().factory,
                metric_runner=_QualityTracker().runner,
            )
            self.assertEqual(cache.count(), 1)
            calls: list[list[str]] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                calls.append(args)
                return (1, "")

            moved = replace(job, source_path=os.path.join(second_dir, "renamed.mp4"))
            _tune_cached_call(
                job=moved,
                plan=_plan(second_dir),
                cache=cache,
                process_factory=_factory(),
                metric_runner=_runner,
            )
            self.assertEqual(calls, [])
            self.assertEqual(cache.count(), 1)

    def test_cancelled_result_is_not_saved(self) -> None:
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            cancel = threading.Event()
            cancel.set()
            _tune_cached_call(
                job=_job(),
                plan=_plan(tmp),
                cache=cache,
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (1, ""),
                cancel_event=cancel,
            )
            self.assertEqual(cache.count(), 0)

    def test_timed_out_unconverged_result_is_not_saved(self) -> None:
        """예산을 다 쓰고 수렴하지 못한 결과는 저장하지 않아 다음 실행이 다시 재는지 확인"""
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            elapsed = {"now": 0.0}

            def _clock() -> float:
                return elapsed["now"]

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                elapsed["now"] += 500.0
                Path(work_dir, LOG_NAME_VMAF).write_text(
                    '{"pooled_metrics": {"vmaf": {"mean": 99.0}}}', encoding="utf-8"
                )
                return 0, ""

            result = _tune_cached_call(
                job=_job(),
                plan=_plan(tmp),
                cache=cache,
                process_factory=_factory(),
                metric_runner=_runner,
                max_elapsed_sec=120.0,
                clock=_clock,
            )
            self.assertFalse(result.converged)
            self.assertEqual(cache.count(), 0)

    def test_timed_out_fallback_baseline_is_not_saved(self) -> None:
        """예산을 다 써 점수 없이 끝난 결과는 저장하지 않아 다음 실행이 다시 재는지 확인"""
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            elapsed = {"now": 0.0}

            def _clock() -> float:
                return elapsed["now"]

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                # - 게이트 프로브 한 번에 예산을 넘겨 중단되게 함
                elapsed["now"] += 500.0
                Path(work_dir, LOG_NAME_VMAF).write_text(
                    '{"pooled_metrics": {"vmaf": {"mean": 80.0}}}', encoding="utf-8"
                )
                return 0, ""

            result = _tune_cached_call(
                job=_job(),
                plan=_plan(tmp),
                cache=cache,
                process_factory=_factory(),
                metric_runner=_runner,
                max_elapsed_sec=120.0,
                clock=_clock,
            )
            self.assertEqual(result.reason, REASON_UNMEASURABLE)
            self.assertFalse(result.converged)
            self.assertEqual(result.best_quality, 22.0)
            self.assertEqual(cache.count(), 0)

            # - 예산이 다시 남은 다음 실행은 캐시에 기대지 않고 측정을 새로 해 수렴 결과를 저장
            elapsed["now"] = 0.0
            tracker = _QualityTracker()
            rerun_calls: list[list[str]] = []

            def _good_runner(args: list[str], work_dir: str) -> tuple[int, str]:
                rerun_calls.append(args)
                return tracker.runner(args, work_dir)

            second = _tune_cached_call(
                job=_job(),
                plan=_plan(tmp),
                cache=cache,
                process_factory=tracker.factory,
                metric_runner=_good_runner,
                max_elapsed_sec=120.0,
                clock=_clock,
            )
            self.assertTrue(rerun_calls)
            self.assertTrue(second.converged)
            self.assertEqual(cache.count(), 1)

    def test_cancel_mid_comparison_leaves_no_temp_dirs(self) -> None:
        """비교 중 취소되면 샘플 임시 폴더를 남기지 않고 원본 옵션 결과도 저장하지 않음"""
        with TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            cache = self._cache(tmp)
            cancel = threading.Event()
            tracker = _QualityTracker()

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                cancel.set()
                return tracker.runner(args, work_dir)

            with mock.patch("tempfile.tempdir", tmp):
                comparison = _compare_cached_call(
                    job=_job(),
                    candidate_plan=_plan(tmp, scale_filter="scale=1920:1080"),
                    original_plan=_plan(tmp),
                    candidate_probe=QualityProbe(quality=24.0, vmaf=98.5, ssim=0.998, bitrate_kbps=900.0),
                    original_quality=26.0,
                    cache=cache,
                    process_factory=tracker.factory,
                    metric_runner=_runner,
                    cancel_event=cancel,
                )
            self.assertTrue(cancel.is_set())
            self.assertFalse(comparison.original_probe.measurable)
            leftovers = [path.name for path in tmp_root.iterdir() if path.name.startswith("d18_tuner_")]
            self.assertEqual(leftovers, [])
            self.assertEqual(cache.count(), 0)

        with TemporaryDirectory() as tmp:
            with mock.patch.object(service, "get_data_dir", return_value=tmp):
                cache = service.open_default_cache()
            self.assertEqual(cache.db_path, os.path.join(tmp, "video_cache.sqlite3"))

    def test_default_metric_runner_carries_cancel_event(self) -> None:
        runner = build_process_runner(None)
        self.assertTrue(callable(runner))


class TestCompareDownscaleSamples(unittest.TestCase):
    """원본(크롭)+보호 품질값과 축소+기준 품질값을 같은 구간으로 비교하는지 확인"""

    def test_smaller_passing_candidate_wins(self) -> None:
        with TemporaryDirectory() as tmp:
            def _factory(args: Sequence[str], _on_line: Callable[[str], None]) -> _FakeProcess:
                """축소 계획이면 작은 산출물을 만들어 축소 후보가 더 작게 나오게 함"""
                scaled = any("scale=1920:1080" in item for item in args)
                return _FakeProcess(args, size=1000 if scaled else 4000, cancel=None)

            tracker = _QualityTracker(at_baseline=99.0, slope=0.1)
            comparison = _compare_call(
                job=_job(),
                original_plan=_plan(tmp, quality=26.0),
                candidate_plan=_plan(tmp, quality=22.0, scale_filter="scale=1920:1080"),
                baseline_quality=22.0,
                protect_quality=26.0,
                process_factory=_factory,
                metric_runner=tracker.runner,
            )
            self.assertTrue(comparison.use_downscale)
            self.assertEqual(comparison.reason, "candidate_smaller")
            self.assertLess(comparison.candidate_probe.bitrate_kbps, comparison.original_probe.bitrate_kbps)

    def test_process_priority_reaches_comparison_sample_processes(self) -> None:
        """compare_downscale_samples가 설정 우선순위를 비교 샘플 프로세스에 적용하는지 확인"""
        with TemporaryDirectory() as tmp:
            seen: list[str] = []

            def _factory(args: Sequence[str], _on_line: Callable[[str], None]) -> _FakeProcess:
                return _PriorityRecorder(args, seen)

            tracker = _QualityTracker(at_baseline=99.0, slope=0.1)
            _compare_call(
                job=_job(),
                original_plan=_plan(tmp, quality=26.0),
                candidate_plan=_plan(tmp, quality=22.0, scale_filter="scale=1920:1080"),
                baseline_quality=22.0,
                protect_quality=26.0,
                process_factory=_factory,
                metric_runner=tracker.runner,
                process_priority="low",
            )
            self.assertTrue(seen)
            self.assertEqual(set(seen), {"low"})

    def test_missing_source_size_keeps_original_without_measurement(self) -> None:
        """원본 화소 크기가 없으면 샘플 인코딩 없이 원본 해상도를 유지하는지 확인"""
        with TemporaryDirectory() as tmp:
            calls: list[str] = []

            def _factory(args: Sequence[str], _on_line: Callable[[str], None]) -> _FakeProcess:
                calls.append("factory")
                return _FakeProcess(args, size=1000, cancel=None)

            def _runner(_args: list[str], _work_dir: str) -> tuple[int, str]:
                calls.append("runner")
                return 0, ""

            comparison = _compare_call(
                job=_job(width=0, height=0),
                original_plan=_plan(tmp, quality=26.0),
                candidate_plan=_plan(tmp, quality=22.0, scale_filter="scale=1920:1080"),
                baseline_quality=22.0,
                protect_quality=26.0,
                process_factory=_factory,
                metric_runner=_runner,
            )
            self.assertEqual(calls, [])
            self.assertFalse(comparison.use_downscale)
            self.assertEqual(comparison.reason, REASON_UNMEASURABLE)
            self.assertEqual(comparison.candidate_probe.quality, 22.0)
            self.assertEqual(comparison.original_probe.quality, 26.0)
            self.assertEqual(
                format_comparison_reason(comparison),
                "품질값 정밀 결정: 원본 해상도 유지 (화질 측정 불가)",
            )

    def test_all_black_segments_keep_original_without_measurement(self) -> None:
        """모든 대표 구간이 검은 화면이면 비교 샘플 없이 측정 불가로 원본 해상도를 유지하는지 확인"""
        with TemporaryDirectory() as tmp:
            calls: list[str] = []

            def _factory(args: Sequence[str], _on_line: Callable[[str], None]) -> _FakeProcess:
                calls.append("factory")
                return _FakeProcess(args, size=1000, cancel=None)

            def _runner(_args: list[str], _work_dir: str) -> tuple[int, str]:
                calls.append("runner")
                return 0, ""

            comparison = _compare_call(
                job=_job(),
                original_plan=_plan(tmp, quality=26.0),
                candidate_plan=_plan(tmp, quality=22.0, scale_filter="scale=1920:1080"),
                baseline_quality=22.0,
                protect_quality=26.0,
                process_factory=_factory,
                metric_runner=_runner,
                black_ratios=(1.0, 1.0, 1.0),
            )
            self.assertEqual(calls, [])
            self.assertFalse(comparison.use_downscale)
            self.assertEqual(comparison.reason, REASON_UNMEASURABLE)
            self.assertEqual(comparison.candidate_probe.quality, 22.0)
            self.assertEqual(comparison.original_probe.quality, 26.0)

    def test_legacy_job_with_crop_measures_with_crop_geometry(self) -> None:
        """원본 화소 크기가 0인 옛 작업 JSON도 크롭이 있으면 크롭 크기로 지표를 재는지 확인"""
        with TemporaryDirectory() as tmp:
            graphs: list[str] = []
            tracker = _QualityTracker(at_baseline=99.0, slope=0.1)

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                graphs.append(args[args.index("-lavfi") + 1])
                return tracker.runner(args, work_dir)

            comparison = _compare_call(
                job=_job(width=0, height=0),
                original_plan=_plan(tmp, quality=26.0, crop_filter="crop=3840:1600:0:280"),
                candidate_plan=_plan(
                    tmp,
                    quality=22.0,
                    scale_filter="scale=1920:1080",
                    crop_filter="crop=3840:1600:0:280",
                ),
                baseline_quality=22.0,
                protect_quality=26.0,
                process_factory=_factory(size=1000),
                metric_runner=_runner,
            )
            self.assertTrue(graphs)
            for graph in graphs:
                self.assertIn("crop=3840:1600:0:280[ref]", graph)
            self.assertTrue(any("scale=3840:1600:flags=bicubic[dist]" in graph for graph in graphs))
            self.assertTrue(comparison.original_probe.measurable)
            self.assertNotEqual(comparison.reason, REASON_UNMEASURABLE)


class TestCompareDownscaleCache(unittest.TestCase):
    """축소 비교 캐시가 두 옵션 계획 해시로 키를 만들고, 재실행 때 샘플 인코딩을 건너뛰는지 확인"""

    def _cache(self, tmp: str) -> SampleTunerCache:
        return SampleTunerCache(os.path.join(tmp, "video_cache.sqlite3"))

    def test_comparison_roundtrip_and_cache_hit(self) -> None:
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            comparison = DownscaleComparison(
                True,
                QualityProbe(quality=22.0, vmaf=99.0, ssim=0.999, bitrate_kbps=900.0),
                QualityProbe(quality=26.0, vmaf=99.0, ssim=0.999, bitrate_kbps=1200.0),
                "candidate_smaller",
            )
            key = TuneCacheKey(
                filesize_bytes=1000,
                fingerprint="c" * 32,
                encoder="hevc_nvenc",
                baseline_quality=26.0,
                plan_hash="a" * 16 + "+" + "b" * 16,
                target_key=TuneTarget().cache_key,
            )
            cache.save(record_from_comparison(key, comparison))
            record = cache.load(key)
            assert record is not None
            restored = comparison_from_record(record)
            assert restored is not None
            self.assertEqual(restored, comparison)
            self.assertEqual(restored.candidate_probe.bitrate_kbps, 900.0)

    def test_single_probe_record_is_treated_as_a_miss(self) -> None:
        record = SampleTuneRecord(
            key=_cache_key(),
            best_quality=24.0,
            converged=True,
            reason=REASON_CONVERGED,
            probes=(QualityProbe(quality=24.0),),
            measured_at="2026-01-01T00:00:00Z",
        )
        self.assertIsNone(comparison_from_record(record))

    def test_plan_hash_combines_both_options(self) -> None:
        with TemporaryDirectory() as tmp:
            candidate = _plan(tmp, scale_filter="scale=1920:1080")
            original = _plan(tmp)
            combined = comparison_plan_hash(candidate, original)
            self.assertEqual(combined, f"{plan_signature(candidate)}+{plan_signature(original)}")
            other = comparison_plan_hash(_plan(tmp, scale_filter="scale=1280:720"), original)
            self.assertNotEqual(combined, other)

    def test_cached_comparison_skips_sample_encoding(self) -> None:
        """두 번째 비교는 캐시를 먼저 확인해 샘플 인코딩을 한 번도 하지 않음"""
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            probe = QualityProbe(quality=24.0, vmaf=98.5, ssim=0.998, bitrate_kbps=900.0)
            tracker = _QualityTracker(at_baseline=99.0, slope=0.1)
            first = _compare_cached_call(
                job=_job(),
                candidate_plan=_plan(tmp, scale_filter="scale=1920:1080"),
                original_plan=_plan(tmp),
                candidate_probe=probe,
                original_quality=26.0,
                cache=cache,
                process_factory=tracker.factory,
                metric_runner=tracker.runner,
            )
            second = _compare_cached_call(
                job=_job(),
                candidate_plan=_plan(tmp, scale_filter="scale=1920:1080"),
                original_plan=_plan(tmp),
                candidate_probe=probe,
                original_quality=26.0,
                cache=cache,
                process_factory=_QualityTracker().factory,
                metric_runner=lambda _args, _work: (1, ""),
            )
            self.assertEqual(first, second)
            self.assertTrue(first.original_probe.measurable)

    def test_cached_comparison_forwards_process_priority(self) -> None:
        """compare_downscale_cached가 설정 우선순위를 비교 샘플 프로세스로 넘기는지 확인"""
        with TemporaryDirectory() as tmp:
            seen: list[str] = []
            tracker = _QualityTracker(at_baseline=99.0, slope=0.1)

            def _factory(args: Sequence[str], on_line: Callable[[str], None]) -> _FakeProcess:
                tracker.factory(args, on_line)
                return _PriorityRecorder(args, seen)

            _compare_cached_call(
                job=_job(),
                candidate_plan=_plan(tmp, scale_filter="scale=1920:1080"),
                original_plan=_plan(tmp),
                candidate_probe=QualityProbe(quality=24.0, vmaf=98.5, ssim=0.998),
                original_quality=26.0,
                cache=self._cache(tmp),
                process_factory=_factory,
                metric_runner=tracker.runner,
                process_priority="below_normal",
            )
            self.assertTrue(seen)
            self.assertEqual(set(seen), {"below_normal"})

    def test_cached_comparison_forwards_black_ratios(self) -> None:
        """compare_downscale_cached가 검은 구간 비율을 비교 호출까지 넘기는지 확인"""
        with TemporaryDirectory() as tmp:
            calls: list[dict[str, Any]] = []

            def _compare(**kwargs: object) -> DownscaleComparison:
                calls.append(kwargs)
                return DownscaleComparison(
                    False,
                    QualityProbe(quality=22.0),
                    QualityProbe(quality=26.0),
                    REASON_UNMEASURABLE,
                )

            with mock.patch.object(service, "compare_downscale_samples", side_effect=_compare) as patched:
                _compare_cached_call(
                    job=_job(),
                    candidate_plan=_plan(tmp, scale_filter="scale=1920:1080"),
                    original_plan=_plan(tmp),
                    candidate_probe=QualityProbe(quality=24.0, vmaf=98.5, ssim=0.998),
                    original_quality=26.0,
                    cache=self._cache(tmp),
                    black_ratios=(0.0, 0.9, 0.0),
                )
                patched.assert_called_once()
            self.assertEqual(calls[0]["options"].black_ratios, (0.0, 0.9, 0.0))

    def test_unmeasurable_original_keeps_comparison_undecided_and_uncached(self) -> None:
        """원본 옵션 인코딩이 실패하고 후보만 통과해도 판정 불가로 두고 캐시에 저장하지 않는지 확인"""
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            comparison = _compare_cached_call(
                job=_job(),
                candidate_plan=_plan(tmp, scale_filter="scale=1920:1080"),
                original_plan=_plan(tmp),
                candidate_probe=QualityProbe(quality=22.0, vmaf=99.0, ssim=0.999, bitrate_kbps=900.0),
                original_quality=26.0,
                cache=cache,
                process_factory=_factory(),
                # - 원본 규격 지표 명령이 실패해 원본 프로브만 점수 없이 끝남
                metric_runner=lambda _args, _work: (1, ""),
            )
            self.assertFalse(comparison.use_downscale)
            self.assertEqual(comparison.reason, REASON_UNMEASURABLE)
            self.assertFalse(comparison.original_probe.measurable)
            self.assertEqual(cache.count(), 0)

    def test_candidate_quality_change_forces_recomparison(self) -> None:
        """원본 보호 품질값과 두 계획이 같아도 후보 기준 품질값이 달라지면 다시 비교하는지 확인"""
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            tracker = _QualityTracker(at_baseline=99.0, slope=0.1)
            first = _compare_cached_call(
                job=_job(),
                candidate_plan=_plan(tmp, scale_filter="scale=1920:1080"),
                original_plan=_plan(tmp),
                candidate_probe=QualityProbe(quality=22.0, vmaf=99.0, ssim=0.999, bitrate_kbps=900.0),
                original_quality=26.0,
                cache=cache,
                process_factory=tracker.factory,
                metric_runner=tracker.runner,
            )
            self.assertTrue(first.original_probe.measurable)
            calls: list[list[str]] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                calls.append(args)
                return tracker.runner(args, work_dir)

            second = _compare_cached_call(
                job=_job(),
                candidate_plan=_plan(tmp, scale_filter="scale=1920:1080"),
                original_plan=_plan(tmp),
                candidate_probe=QualityProbe(quality=24.0, vmaf=98.5, ssim=0.998, bitrate_kbps=800.0),
                original_quality=26.0,
                cache=cache,
                process_factory=tracker.factory,
                metric_runner=_runner,
            )
            self.assertTrue(calls)
            self.assertTrue(second.original_probe.measurable)

    def test_compare_lines_carry_the_batch_id(self) -> None:
        """축소 비교와 캐시 줄이 배치 번호를 함께 남기는지 확인"""
        with TemporaryDirectory() as tmp:
            tracker = _QualityTracker(at_baseline=99.0, slope=0.1)
            with self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG") as captured:
                _compare_cached_call(
                    job=_job(),
                    candidate_plan=_plan(tmp, scale_filter="scale=1920:1080"),
                    original_plan=_plan(tmp),
                    candidate_probe=QualityProbe(quality=24.0, vmaf=98.5, ssim=0.998),
                    original_quality=26.0,
                    cache=self._cache(tmp),
                    process_factory=tracker.factory,
                    metric_runner=tracker.runner,
                    batch_id=12,
                )
            lines = [
                record.getMessage()
                for record in captured.records
                if "stage=compare_cache" in record.getMessage()
                or "stage=downscale_compare" in record.getMessage()
            ]
            self.assertTrue(lines)
            for line in lines:
                self.assertIn("b=12", line)

    def test_cancelled_comparison_is_not_saved(self) -> None:
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            cancel = threading.Event()
            cancel.set()
            _compare_cached_call(
                job=_job(),
                candidate_plan=_plan(tmp, scale_filter="scale=1920:1080"),
                original_plan=_plan(tmp),
                candidate_probe=QualityProbe(quality=24.0, vmaf=98.5, ssim=0.998),
                original_quality=26.0,
                cache=cache,
                process_factory=_factory(),
                metric_runner=lambda _args, _work: (1, ""),
                cancel_event=cancel,
            )
            self.assertEqual(cache.count(), 0)










class TestTuneCacheKeyCompleteness(unittest.TestCase):
    """정밀 탐색 캐시 키가 탐색 조건 변화를 모두 반영하는지 확인"""

    def _cache(self, tmp: str) -> SampleTunerCache:
        return SampleTunerCache(os.path.join(tmp, "video_cache.sqlite3"))

    def _prime(self, tmp: str, cache: SampleTunerCache) -> None:
        _tune_cached_call(
            job=_job(),
            plan=_plan(tmp),
            cache=cache,
            process_factory=_QualityTracker().factory,
            metric_runner=_QualityTracker().runner,
        )
        self.assertEqual(cache.count(), 1)

    def _remeasured(self, tmp: str, cache: SampleTunerCache, **kwargs: object) -> list[list[str]]:
        """조건을 바꿔 다시 탐색하고 실제로 지표 명령이 실행됐는지(재측정) 확인"""
        calls: list[list[str]] = []
        tracker = _QualityTracker()

        def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
            calls.append(args)
            return tracker.runner(args, work_dir)

        _tune_cached_call(
            job=_job(),
            plan=_plan(tmp),
            cache=cache,
            process_factory=tracker.factory,
            metric_runner=_runner,
            **kwargs,
        )
        return calls

    def test_changing_search_conditions_forces_remeasurement(self) -> None:
        """탐색 폭, 프로브 상한, 지표 유무, 검은 구간이 달라지면 캐시 적중 없이 다시 재는지 확인"""
        variants: dict[str, dict[str, object]] = {
            "delta_max": {"delta_max": 3.0},
            "max_probes": {"max_probes": 2},
            "has_vmaf": {"has_vmaf": False},
            "black_ratios": {"black_ratios": (0.9, 0.0, 0.0)},
        }
        for name, kwargs in variants.items():
            with self.subTest(case=name), TemporaryDirectory() as tmp:
                cache = self._cache(tmp)
                self._prime(tmp, cache)
                self.assertTrue(self._remeasured(tmp, cache, **kwargs), name)

    def test_segments_key_marks_empty_segments(self) -> None:
        """대표 구간이 없으면 측정 불가를 뜻하는 값을, 있으면 같은 자릿수의 구간 목록을 돌려주는지 확인"""
        self.assertEqual(service.segments_key(()), service.TARGET_KEY_NONE)
        self.assertEqual(service.segments_key(((10.0, 2.0), (20.5, 3.0))), "10.000:2.000,20.500:3.000")
        self.assertNotEqual(service.segments_key(((10.0, 2.0),)), service.segments_key(((10.0, 2.0), (20.0, 2.0))))

    def test_previous_version_row_is_not_reused(self) -> None:
        """판 5 캐시 행이 판 6에서 적중하지 않는지 확인"""
        with TemporaryDirectory() as tmp:
            cache = self._cache(tmp)
            stale = SampleTuneRecord(
                key=TuneCacheKey(
                    filesize_bytes=1000,
                    fingerprint="c" * 32,
                    encoder="hevc_nvenc",
                    baseline_quality=22.0,
                    plan_hash=plan_signature(_plan(tmp)),
                    target_key=(
                        f"{TuneTarget().cache_key}|delta=6|probes=4|vmaf|"
                        + service.segments_key(tuning_segments(600.0))
                    ),
                    tuner_version=5,
                ),
                best_quality=24.0,
                converged=True,
                reason=REASON_CONVERGED,
                probes=(QualityProbe(quality=24.0, vmaf=97.0, ssim=0.997),),
                measured_at="2026-01-01T00:00:00Z",
            )
            cache.save(stale)
            self.assertEqual(cache.count(), 1)
            calls: list[list[str]] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                calls.append(args)
                return _QualityTracker().runner(args, work_dir)

            _tune_cached_call(
                job=_job(),
                plan=_plan(tmp),
                cache=cache,
                process_factory=_QualityTracker().factory,
                metric_runner=_runner,
            )
            self.assertEqual(SAMPLE_TUNER_VERSION, 7)
            self.assertTrue(calls)


class TestTuneTargetThresholds(unittest.TestCase):
    """설정에서 온 화질 기준이 실제 정밀 탐색 판정에 적용되는지 확인"""

    def test_raised_vmaf_threshold_rejects_a_passing_curve(self) -> None:
        """VMAF 기준을 99.0으로 올리면 98.5에서 멈추던 탐색이 통과하지 못하는지 확인"""
        with TemporaryDirectory() as tmp:
            tracker = _QualityTracker(at_baseline=98.5, slope=0.1)
            relaxed = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=tracker.factory,
                metric_runner=tracker.runner,
            )
            self.assertTrue(relaxed.converged)
            strict = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_QualityTracker(at_baseline=98.5, slope=0.1).factory,
                metric_runner=_QualityTracker(at_baseline=98.5, slope=0.1).runner,
                target=TuneTarget(vmaf_min=99.0),
            )
            self.assertFalse(strict.converged)
            self.assertEqual(strict.reason, REASON_FALLBACK_BASELINE)

    def test_raised_ssim_threshold_rejects_ssim_only_pass(self) -> None:
        """VMAF 없이 SSIM 0.998만 통과하는 곡선이 SSIM 기준 0.999에서는 통과하지 못하는지 확인"""
        with TemporaryDirectory() as tmp:
            def _runner(_args: list[str], work_dir: str) -> tuple[int, str]:
                Path(work_dir, LOG_NAME_SSIM).write_text(
                    "n:1 Y:0.999 U:0.999 V:0.999 All:0.998 (54.0)\n", encoding="utf-8"
                )
                return 0, ""

            relaxed = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=_runner,
                has_vmaf=False,
            )
            self.assertTrue(relaxed.converged)
            strict = _tune_call(
                job=_job(),
                plan=_plan(tmp),
                process_factory=_factory(),
                metric_runner=_runner,
                has_vmaf=False,
                target=TuneTarget(ssim_min=0.999),
            )
            self.assertFalse(strict.converged)

    def test_thresholds_change_the_cache_key(self) -> None:
        """화질 기준이 달라지면 캐시 키가 달라 다시 재는지 확인"""
        with TemporaryDirectory() as tmp:
            cache = SampleTunerCache(os.path.join(tmp, "video_cache.sqlite3"))
            _tune_cached_call(
                job=_job(),
                plan=_plan(tmp),
                cache=cache,
                process_factory=_QualityTracker().factory,
                metric_runner=_QualityTracker().runner,
            )
            calls: list[list[str]] = []

            def _runner(args: list[str], work_dir: str) -> tuple[int, str]:
                calls.append(args)
                return _QualityTracker().runner(args, work_dir)

            _tune_cached_call(
                job=_job(),
                plan=_plan(tmp),
                cache=cache,
                process_factory=_QualityTracker().factory,
                metric_runner=_runner,
                target=TuneTarget(vmaf_min=99.0),
            )
            self.assertTrue(calls)
            self.assertEqual(cache.count(), 2)


class TestPlanSignatureIdentity(unittest.TestCase):
    """정밀 결정 캐시 키가 실제 인코딩/디코딩 인자만 따르는지 확인"""

    def _base(self, tmp: str) -> EncodePlan:
        return _plan(tmp)

    def test_signature_ignores_paths_quality_tags_and_container(self) -> None:
        """경로, 품질값, 태그, 컨테이너는 인자 값이 같으므로 서명이 같음"""
        with TemporaryDirectory() as tmp:
            base = self._base(tmp)
            same = replace(
                base,
                source_path=os.path.join(tmp, "other.mp4"),
                part_path=os.path.join(tmp, "other.mp4.part"),
                output_path=os.path.join(tmp, "other.mp4"),
                quality=31.0,
                tag_mode="off",
                tag_name="other",
                tag_value="v=9",
                tag_keywords=("a", "b"),
                container=CONTAINER_MKV,
            )
            self.assertEqual(plan_signature(base), plan_signature(same))
            self.assertEqual(plan_signature(base), plan_signature(replace(base, quality=18.5)))

    def test_signature_changes_with_encoder_arguments(self) -> None:
        """인코더, 픽셀 형식, 프로필이 인자를 바꾸면 서명이 달라짐"""
        with TemporaryDirectory() as tmp:
            base = self._base(tmp)
            variants = {
                "encoder": replace(base, encoder="libx265", quality=22.0),
                "pixel_format": replace(base, pixel_format="p010le"),
                "profile": replace(base, profile="main10"),
            }
            signature = plan_signature(base)
            for name, variant in variants.items():
                with self.subTest(case=name):
                    self.assertNotEqual(signature, plan_signature(variant))

    def test_signature_changes_with_gop_filter_size_maxrate_color_and_codec(self) -> None:
        """키프레임 간격(fps), 자르기/축소, 출력 크기, 최대 비트레이트, 색, 원본 코덱이 서명을 바꿈"""
        with TemporaryDirectory() as tmp:
            base = self._base(tmp)
            variants = {
                "fps": replace(base, fps=24.0),
                "crop_filter": replace(base, crop_filter="crop=1280:720:0:0"),
                "scale_filter": replace(base, scale_filter="scale=1280:720"),
                "output_size": replace(base, output_size=(1280, 720)),
                "maxrate_kbps": replace(base, maxrate_kbps=8000),
                "color": replace(base, color=ColorInfo(primaries="bt2020", transfer="smpte2084")),
                "source_codec": replace(base, source_codec="h264"),
            }
            signature = plan_signature(base)
            for name, variant in variants.items():
                with self.subTest(case=name):
                    self.assertNotEqual(signature, plan_signature(variant))

    def test_signature_follows_encoder_quality_mapping(self) -> None:
        """인코더 품질값 매핑이 바뀌면 같은 계획도 서명이 달라짐"""
        with TemporaryDirectory() as tmp:
            plan = replace(self._base(tmp), encoder="libx265", quality=22.0)
            before = plan_signature(plan)
            with mock.patch.dict("src.core.quality_target.ENCODER_QUALITY_MAPPINGS", {"libx265": (0.5, 9.0)}):
                after = plan_signature(plan)
            self.assertNotEqual(before, after)
            self.assertEqual(before, plan_signature(plan))


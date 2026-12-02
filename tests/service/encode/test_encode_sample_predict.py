"""결정 29 B 절약 목적 영상 샘플 크기 예측(encode_sample_predict) 단위 테스트"""

import dataclasses
import os
import threading
import unittest
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from src.core.config import CONTAINER_POLICY_MP4
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.encode_plan import EncodePlan, build_encode_plan
from src.core.encode.encode_process import ProcessOutcome
from src.core.encode.ffmpeg_command import build_sample_ffmpeg_args
from src.core.encode.stream_layout import StreamLayout, parse_stream_layout
from src.core.quality_target import (
    PROTECT_CQ_DELTA_MAX,
    quality_size_factor,
    to_encoder_quality,
)
from src.service.encode.encode_events import EVENT_PHASE, PHASE_SAMPLE_PREDICT, EncodeEvent, EventSink
from src.service.encode.encode_job import EncodeJob
from src.service.encode.encode_sample_predict import (
    SAMPLE_SAVING_DISCARD_FACTOR,
    adjust_prediction_quality,
    predict_saving_size,
    predicted_video_kbps,
)

_SOURCE_BYTES = 30_000_000
_SOURCE_KBPS = 4_000
_DURATION_SEC = 60.0


class _FakeProcess:
    """샘플 출력 파일을 지정 크기로 만들고 지정한 구간만 실패시키는 가짜 프로세스"""

    def __init__(self, args: Sequence[str], size: int, fail_names: frozenset[str] = frozenset()) -> None:
        self._args = list(args)
        self._size = size
        self._fail = os.path.basename(self._args[-1]) in fail_names
        self._cancelled = False

    def start(self) -> None:
        Path(self._args[-1]).write_bytes(b"x" * self._size)

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        if self._cancelled:
            return ProcessOutcome(returncode=None, cancelled=True, stderr_tail=())
        return ProcessOutcome(returncode=1 if self._fail else 0, cancelled=False, stderr_tail=())

    def cancel(self) -> None:
        self._cancelled = True

    def pause(self) -> None:
        pass

    def resume(self) -> None:
        pass

    def set_priority(self, name: str) -> None:
        pass

    @property
    def pid(self) -> int | None:
        return None


class _RecordingProcess(_FakeProcess):
    """적용된 우선순위를 모으는 가짜 프로세스"""

    def __init__(self, args: Sequence[str], size: int, seen: list[str]) -> None:
        super().__init__(args, size)
        self._seen = seen

    def set_priority(self, name: str) -> None:
        self._seen.append(name)


def _inputs(tmp: str) -> tuple[EncodeJob, StreamLayout, EncodePlan]:
    layout = parse_stream_layout(
        {"streams": [{"index": 0, "codec_type": "video", "codec_name": "h264", "bit_rate": str(_SOURCE_KBPS * 1000)}]}
    )
    source = os.path.join(tmp, "in.mp4")
    job = EncodeJob(
        filename="in.mp4",
        root_dir=tmp,
        source_path=source,
        source_size=_SOURCE_BYTES,
        source_mtime_ns=1,
        source_duration_sec=_DURATION_SEC,
        source_ext="mp4",
        fps=30.0,
        quality=22.0,
        purpose=GatePurpose.SAVING,
        output_size=None,
        scale_filter=None,
        maxrate_kbps=None,
    )
    plan = build_encode_plan(
        source_path=source,
        part_path=os.path.join(tmp, "out.mp4.part"),
        output_path=os.path.join(tmp, "out.mp4"),
        source_ext="mp4",
        encoder="hevc_nvenc",
        quality=22.0,
        fps=30.0,
        layout=layout,
        container_policy=CONTAINER_POLICY_MP4,
        tag_value="v=1",
    )
    return job, layout, plan


class TestSampleSizePrediction(unittest.TestCase):
    """샘플 합계로 전체 크기를 예측하고, 초과, 실패, 취소를 보수적으로 판정하는지 검증"""

    def _predict(
        self,
        tmp: str,
        size: int,
        *,
        fail_names: frozenset[str] = frozenset(),
        abort: threading.Event | None = None,
        emit: EventSink | None = None,
        discard_factor: float = SAMPLE_SAVING_DISCARD_FACTOR,
        delta_max: float = PROTECT_CQ_DELTA_MAX,
        process_priority: str | None = None,
        seen: list[str] | None = None,
    ):
        job, layout, plan = _inputs(tmp)

        def _factory(args: Sequence[str], _cb: object) -> "_FakeProcess":
            if seen is None:
                return _FakeProcess(args, size, fail_names)
            return _RecordingProcess(args, size, seen)

        return predict_saving_size(
            batch_id=1,
            job=job,
            plan=plan,
            layout=layout,
            ffmpeg_exec="ffmpeg",
            process_factory=_factory,
            abort=abort if abort is not None else threading.Event(),
            build_args=build_sample_ffmpeg_args,
            emit=emit,
            discard_factor=discard_factor,
            delta_max=delta_max,
            process_priority=process_priority,
        )

    def test_process_priority_reaches_every_sample_process(self) -> None:
        """predict_saving_size가 설정 우선순위를 모든 샘플 프로세스에 전달하는지 검증"""
        with TemporaryDirectory() as tmp:
            seen: list[str] = []
            prediction = self._predict(tmp, 1_000_000, process_priority="below_normal", seen=seen)
        assert prediction is not None
        self.assertEqual(prediction.succeeded_segments, 5)
        self.assertEqual(seen, ["below_normal"] * 5)

    def test_prediction_below_factor_keeps_encoding(self) -> None:
        with TemporaryDirectory() as tmp:
            prediction = self._predict(tmp, 1_000_000)
            assert prediction is not None
            self.assertEqual(prediction.succeeded_segments, 5)
            self.assertEqual(prediction.total_segments, 5)
            self.assertAlmostEqual(prediction.sample_duration_sec, 10.0)
            self.assertEqual(prediction.predicted_video_bytes, _SOURCE_BYTES)
            self.assertEqual(prediction.predicted_total_bytes, _SOURCE_BYTES)
            self.assertFalse(prediction.exceeds_original)

    def test_prediction_over_discard_factor_marks_exceeds(self) -> None:
        with TemporaryDirectory() as tmp:
            prediction = self._predict(tmp, 1_200_000)
            assert prediction is not None
            expected_total = 6_000_000 * int(_DURATION_SEC / 10.0)
            self.assertEqual(prediction.predicted_total_bytes, expected_total)
            self.assertGreaterEqual(expected_total, round(_SOURCE_BYTES * SAMPLE_SAVING_DISCARD_FACTOR))
            self.assertTrue(prediction.exceeds_original)

    def test_discard_factor_comes_from_settings(self) -> None:
        """사전 예측 중단 기준 배수를 설정으로 바꾸면 같은 예측도 초과 판정이 달라짐"""
        with TemporaryDirectory() as tmp:
            lenient = self._predict(tmp, 1_400_000, discard_factor=1.50)
            strict = self._predict(tmp, 1_400_000, discard_factor=1.10)
        assert lenient is not None and strict is not None
        self.assertEqual(lenient.predicted_total_bytes, strict.predicted_total_bytes)
        self.assertFalse(lenient.exceeds_original)
        self.assertTrue(strict.exceeds_original)

    def test_partial_sample_failure_proceeds_conservatively(self) -> None:
        with TemporaryDirectory() as tmp:
            prediction = self._predict(tmp, 1, fail_names=frozenset({"seg_0.mp4"}))
            assert prediction is not None
            self.assertEqual(prediction.succeeded_segments, 4)
            self.assertEqual(prediction.total_segments, 5)
            self.assertEqual(prediction.predicted_total_bytes, _SOURCE_BYTES)
            self.assertFalse(prediction.exceeds_original)

    def test_cancelled_sample_returns_none(self) -> None:
        with TemporaryDirectory() as tmp:
            abort = threading.Event()
            abort.set()
            self.assertIsNone(self._predict(tmp, 1, abort=abort))

    def test_emit_reports_sample_predict_phase_from_zero_per_segment(self) -> None:
        """샘플 확인 단계 이벤트가 0단계부터 구간 완료 수와 목표 품질값을 담아 나가는지 검증"""
        events: list[EncodeEvent] = []
        with TemporaryDirectory() as tmp:
            prediction = self._predict(tmp, 1_000_000, emit=events.append)
        assert prediction is not None
        self.assertEqual(len(events), 6)
        for event in events:
            self.assertEqual(event.kind, EVENT_PHASE)
            phase = event.phase
            assert phase is not None
            self.assertEqual(phase.stage, PHASE_SAMPLE_PREDICT)
            self.assertEqual(phase.segment_total, 5)
            self.assertEqual(phase.baseline_quality, 22.0)
            self.assertEqual(phase.current_quality, 22.0)
        self.assertEqual([event.phase.segment_done for event in events if event.phase is not None], [0, 1, 2, 3, 4, 5])


class TestSamplePredictionQualityAdjustment(unittest.TestCase):
    """사전 예측 비트레이트로 품질값을 올리고 그 품질값의 예측 크기를 다시 환산하는지 검증"""

    def _job(self, tmp: str, target: float | None) -> EncodeJob:
        job, _layout, _plan = _inputs(tmp)
        return dataclasses.replace(job, corrected_target_kbps=target)

    def test_missing_target_keeps_prediction(self) -> None:
        """보정 목표가 없는 이전 작업 기록은 조정하지 않고 예측 크기를 그대로 돌려줌"""
        with TemporaryDirectory() as tmp:
            quality, size = adjust_prediction_quality(
                job=self._job(tmp, None),
                encoder="hevc_nvenc",
                predicted_video_bytes=10_000_000,
                baseline_quality=22.0,
            )
        self.assertIsNone(quality)
        self.assertEqual(size, 10_000_000)

    def test_prediction_within_tolerance_keeps_prediction(self) -> None:
        """"예측이 허용 배수 안이면 조정하지 않음"""
        with TemporaryDirectory() as tmp:
            quality, size = adjust_prediction_quality(
                job=self._job(tmp, 4000.0),
                encoder="hevc_nvenc",
                predicted_video_bytes=30_000_000,
                baseline_quality=22.0,
            )
        self.assertIsNone(quality)
        self.assertEqual(size, 30_000_000)

    def test_overshoot_raises_quality_and_lowers_prediction(self) -> None:
        """초과하면 품질값을 올리고 용량 계수만큼 예측 크기를 줄여 돌려줌"""
        with TemporaryDirectory() as tmp:
            quality, size = adjust_prediction_quality(
                job=self._job(tmp, 1000.0),
                encoder="hevc_nvenc",
                predicted_video_bytes=30_000_000,
                baseline_quality=22.0,
            )
        assert quality is not None
        self.assertGreater(quality, 22.0)
        self.assertLessEqual(quality, 22.0 + PROTECT_CQ_DELTA_MAX)
        self.assertLess(size, 30_000_000)
        self.assertEqual(
            size, max(1, round(30_000_000 * quality_size_factor(quality - 22.0, encoder="hevc_nvenc")))
        )

    def test_predicted_kbps_converts_bytes_with_duration(self) -> None:
        """예측 바이트와 길이로 계산한 비트레이트가 초당 1,000비트 단위임을 검증"""
        self.assertEqual(predicted_video_kbps(1_000_000, 100.0), 80.0)
        self.assertEqual(predicted_video_kbps(0, 100.0), 0.0)
        self.assertEqual(predicted_video_kbps(1000, 0.0), 0.0)

    def test_protect_preset_quality_gets_no_further_raise(self) -> None:
        """작업 품질값이 이미 기준+한도(저화질 보호)면 자동 조정이 더 올리지 않는지 검증"""
        capsule = PROTECT_CQ_DELTA_MAX
        capsule = PROTECT_CQ_DELTA_MAX
        with TemporaryDirectory() as tmp:
            job = dataclasses.replace(self._job(tmp, 1000.0), quality=22.0 + capsule, baseline_quality=22.0)
            quality, size = adjust_prediction_quality(
                job=job,
                encoder="hevc_nvenc",
                predicted_video_bytes=30_000_000,
                baseline_quality=22.0,
            )
        self.assertIsNone(quality)
        self.assertEqual(size, 30_000_000)

    def test_cap_is_relative_to_real_baseline_not_job_quality(self) -> None:
        """작업 품질값이 기준+2여도 상한은 기준+한도이며 한도까지 남은 만큼만 올리는지 검증"""
        with TemporaryDirectory() as tmp:
            job = dataclasses.replace(self._job(tmp, 1000.0), quality=24.0, baseline_quality=22.0)
            quality, size = adjust_prediction_quality(
                job=job,
                encoder="hevc_nvenc",
                predicted_video_bytes=30_000_000,
                baseline_quality=22.0,
            )
        assert quality is not None
        self.assertGreater(quality, 24.0)
        self.assertLessEqual(quality, 22.0 + PROTECT_CQ_DELTA_MAX)
        self.assertLess(size, 30_000_000)

    def test_integer_scale_encoder_cap_stays_within_baseline_delta_max(self) -> None:
        """정수 척도 인코더는 매핑한 인코더 눈금 1단위 격자에 맞추고 상한은 기준+한도를 넘지 않는지 검증"""
        with TemporaryDirectory() as tmp:
            job = dataclasses.replace(self._job(tmp, 1000.0), quality=24.0, baseline_quality=22.0)
            quality, size = adjust_prediction_quality(
                job=job,
                encoder="libsvtav1",
                predicted_video_bytes=30_000_000,
                baseline_quality=22.0,
            )
        assert quality is not None
        self.assertLessEqual(quality, 22.0 + PROTECT_CQ_DELTA_MAX)
        # 인코더 척도로 매핑한 값이 정수 눈금이고, 마지막 매핑에서 값이 바뀌지 않아야 함
        mapped = to_encoder_quality(quality, encoder="libsvtav1", integer_scale=True)
        self.assertEqual(mapped, float(int(mapped)))
        self.assertAlmostEqual(to_encoder_quality(quality, encoder="libsvtav1"), mapped, places=9)
        # 예전 기준 척도 정수 반올림은 CRF 22를 걸러 못 썼으나, 지금은 한도 안의 CRF 24를 씀
        self.assertEqual(mapped, 24.0)
        self.assertEqual(
            size,
            max(1, round(30_000_000 * quality_size_factor(quality - 24.0, encoder="libsvtav1"))),
        )

    def test_prediction_respects_configured_delta_max(self) -> None:
        """사전 예측이 배치의 품질값 자동 조절 한도를 넘겨 올리지 않는지 검증"""
        with TemporaryDirectory() as tmp:
            job, layout, plan = _inputs(tmp)
            job = dataclasses.replace(job, corrected_target_kbps=1000.0)
            capped = predict_saving_size(
                batch_id=1,
                job=job,
                plan=plan,
                layout=layout,
                ffmpeg_exec="ffmpeg",
                process_factory=lambda args, _cb: _FakeProcess(args, 1_200_000),
                abort=threading.Event(),
                build_args=build_sample_ffmpeg_args,
                delta_max=0.0,
            )
            default = predict_saving_size(
                batch_id=1,
                job=job,
                plan=plan,
                layout=layout,
                ffmpeg_exec="ffmpeg",
                process_factory=lambda args, _cb: _FakeProcess(args, 1_200_000),
                abort=threading.Event(),
                build_args=build_sample_ffmpeg_args,
            )
        assert capped is not None and default is not None
        # 5구간 x 1,200,000바이트를 10초에서 60초로 환산한 36,000,000바이트가 그대로 남음
        self.assertIsNone(capped.adjusted_quality)
        self.assertEqual(capped.predicted_total_bytes, 36_000_000)
        assert default.adjusted_quality is not None
        self.assertLessEqual(default.adjusted_quality, 22.0 + PROTECT_CQ_DELTA_MAX)
        self.assertGreater(default.adjusted_quality, 22.0)

    def test_prediction_passes_configured_baseline_as_cap_base(self) -> None:
        """사전 예측이 작업의 기준 품질값을 상한 기준으로 넘기는지 검증"""
        with TemporaryDirectory() as tmp:
            job, layout, plan = _inputs(tmp)
            job = dataclasses.replace(
                job, quality=22.0 + PROTECT_CQ_DELTA_MAX, corrected_target_kbps=1000.0, baseline_quality=22.0
            )
            prediction = predict_saving_size(
                batch_id=1,
                job=job,
                plan=plan,
                layout=layout,
                ffmpeg_exec="ffmpeg",
                process_factory=lambda args, _cb: _FakeProcess(args, 1_200_000),
                abort=threading.Event(),
                build_args=build_sample_ffmpeg_args,
            )
        assert prediction is not None
        self.assertIsNone(prediction.adjusted_quality)


if __name__ == "__main__":
    unittest.main(verbosity=2)

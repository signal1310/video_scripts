"""화질 결정 단계(encode_quality_stage) 단위 테스트: 정밀 결정, 사전 예측, 완료 사유 반영

- 실제 FFmpeg나 샘플 인코딩 없이 가짜 정밀 결정 실행기와 가짜 예측 결과만 씀
"""

import dataclasses
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from src.core.config import CONTAINER_POLICY_MP4
from src.core.encode.encode_decision import (
    CAUSE_SIZE_INCOMPLETE,
    RESULT_OK,
    STAGE_QUALITY_TRIAL,
    STAGE_SIZE_TRIAL,
)
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.encode_plan import EncodePlan, build_encode_plan
from src.core.encode.encode_state import EncodeState
from src.core.encode.ffmpeg_command import build_sample_ffmpeg_args
from src.core.encode.quality_tuning import format_saving_adjustment
from src.core.encode.stream_layout import StreamLayout, parse_stream_layout
from src.core.evaluation.sample_tuner import (
    CAUSE_NO_SEGMENTS,
    CAUSE_REFERENCE_SIZE_UNKNOWN,
    DECISION_KEEP_ORIGINAL,
    REASON_CONVERGED,
    REASON_UNMEASURABLE,
    TuneResult,
)
from src.service.encode import encode_quality_stage
from src.service.encode.encode_events import EncodeEvent
from src.service.encode.encode_job import EncodeJob, job_to_json
from src.service.encode.encode_outcome import EncodeAttempt, ItemOutcome
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_ports import default_process_factory
from src.service.encode.encode_precise_tune import PreciseTuneOutcome
from src.service.encode.encode_quality_stage import (
    QualityStageResult,
    apply_tuning_to_attempt,
    run_quality_stage,
)
from src.service.encode.encode_reasons import SAMPLE_PREDICT_REASON
from src.service.encode.encode_sample_predict import SampleSizePrediction
from src.service.encode.encode_trace import ItemTrace

_SOURCE_BYTES: int = 30_000_000
_SOURCE_KBPS: int = 4_000
_DURATION_SEC: float = 60.0
_BATCH_ID: int = 7


def _fixture(tmp: str) -> tuple[EncodeJob, StreamLayout, EncodePlan]:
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
        encoder="libx264",
        quality=22.0,
        fps=30.0,
        layout=layout,
        container_policy=CONTAINER_POLICY_MP4,
        tag_value="v=1",
    )
    return job, layout, plan


class _FakeTuner:
    """정밀 결정 실행을 흉내 내고 호출 인자를 기록. 결과가 None이면 취소"""

    def __init__(self, outcome: PreciseTuneOutcome | None) -> None:
        self._outcome: PreciseTuneOutcome | None = outcome
        self.calls: list[tuple[int, EncodeJob, EncodePlan]] = []

    def __call__(self, batch_id: int, job: EncodeJob, plan: EncodePlan) -> PreciseTuneOutcome | None:
        self.calls.append((batch_id, job, plan))
        return self._outcome


def _tune_outcome(
    previous: float,
    adopted: float,
    *,
    decision: str = "",
    maxrate_kbps: int | None = None,
) -> PreciseTuneOutcome:
    reason = f"품질값 정밀 결정: {previous:.1f} -> {adopted:.1f}"
    return PreciseTuneOutcome(
        result=TuneResult(best_quality=adopted, probes=(), converged=True, reason=REASON_CONVERGED),
        previous_quality=previous,
        adopted_quality=adopted,
        reason=reason,
        decision=decision,
        maxrate_kbps=maxrate_kbps,
    )


def _unmeasurable_outcome(cause: str) -> PreciseTuneOutcome:
    """측정 불가로 끝난 정밀 결정 결과. 원인 코드를 탐색 결과와 사유에 함께 담음"""
    return PreciseTuneOutcome(
        result=TuneResult(
            best_quality=22.0, probes=(), converged=False, reason=REASON_UNMEASURABLE, cause=cause
        ),
        previous_quality=22.0,
        adopted_quality=22.0,
        reason="품질값 22.0 유지 (화질 측정 불가)",
    )


def _prediction(
    *,
    exceeds: bool = False,
    adjusted_quality: float | None = None,
    predicted_total: int = 3_000,
    succeeded_segments: int = 5,
    total_segments: int = 5,
) -> SampleSizePrediction:
    return SampleSizePrediction(
        predicted_video_bytes=predicted_total,
        predicted_total_bytes=predicted_total,
        source_size_bytes=_SOURCE_BYTES,
        exceeds_original=exceeds,
        sample_duration_sec=10.0,
        succeeded_segments=succeeded_segments,
        total_segments=total_segments,
        adjusted_quality=adjusted_quality,
    )


class TestQualityStage(unittest.TestCase):
    """정밀 결정 적용과 사전 예측 폐기, 완료 시도 사유 반영을 확인"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.job, self.layout, self.plan = _fixture(self._tmp.name)
        self.recorded: list[EncodeJob] = []
        self.events: list[EncodeEvent] = []

    def _run(
        self,
        *,
        job: EncodeJob | None = None,
        plan: EncodePlan | None = None,
        tuner: _FakeTuner,
        prediction: SampleSizePrediction | None,
    ) -> tuple[QualityStageResult | ItemOutcome, mock.MagicMock]:
        abort = threading.Event()
        control = PauseControl(
            abort=abort, clock=lambda: 0.0, notify=lambda batch_id, source: None
        )
        with mock.patch.object(
            encode_quality_stage, "predict_saving_size", return_value=prediction
        ) as predict:
            result = run_quality_stage(
                batch_id=_BATCH_ID,
                job=job if job is not None else self.job,
                plan=plan if plan is not None else self.plan,
                layout=self.layout,
                trace=ItemTrace(_BATCH_ID, self.job.filename),
                tuner=lambda: tuner,
                ffmpeg_exec="ffmpeg",
                process_factory=default_process_factory,
                abort=abort,
                control=control,
                emit=self.events.append,
                discard_factor=0.9,
                delta_max=4.0,
                process_priority="normal",
                record_plan=self.recorded.append,
            )
        return result, predict

    def test_precise_tune_cancel_returns_pending(self) -> None:
        """정밀 결정이 취소(결과 없음)되면 사전 예측 없이 대기 결과를 돌려줌"""
        job = dataclasses.replace(self.job, precise_tune=True)
        tuner = _FakeTuner(None)
        result, predict = self._run(job=job, tuner=tuner, prediction=_prediction())
        self.assertIsInstance(result, ItemOutcome)
        assert isinstance(result, ItemOutcome)
        self.assertIs(result.state, EncodeState.PENDING)
        self.assertEqual(len(tuner.calls), 1)
        predict.assert_not_called()

    def test_prediction_over_discard_line_returns_discarded(self) -> None:
        """사전 예측이 폐기 기준을 넘으면 예측 크기와 폐기 사유를 담아 폐기 결과를 돌려줌"""
        tuner = _FakeTuner(_tune_outcome(22.0, 22.0))
        prediction = _prediction(exceeds=True, predicted_total=3_000)
        result, predict = self._run(tuner=tuner, prediction=prediction)
        self.assertIsInstance(result, ItemOutcome)
        assert isinstance(result, ItemOutcome)
        self.assertIs(result.state, EncodeState.DISCARDED)
        self.assertEqual(result.reason, SAMPLE_PREDICT_REASON)
        self.assertEqual(result.sample_predicted_bytes, 3_000)
        predict.assert_called_once()

    def test_keep_original_updates_output_size_scale_and_records_plan(self) -> None:
        """원본 유지 판정이 출력 크기와 scale을 되돌리고 확정 계획을 기록에 넘김"""
        job = dataclasses.replace(
            self.job,
            precise_tune=True,
            output_size=(1920, 1080),
            scale_filter="scale=1920:1080",
            maxrate_kbps=5400,
            source_width=3840,
            source_height=2160,
            original_target_kbps=2000.0,
        )
        plan = dataclasses.replace(
            self.plan,
            output_size=(1920, 1080),
            scale_filter="scale=1920:1080",
            maxrate_kbps=5400,
        )
        tuner = _FakeTuner(
            _tune_outcome(22.0, 24.0, decision=DECISION_KEEP_ORIGINAL, maxrate_kbps=6000)
        )
        result, _ = self._run(job=job, plan=plan, tuner=tuner, prediction=_prediction())
        self.assertIsInstance(result, QualityStageResult)
        assert isinstance(result, QualityStageResult)
        self.assertEqual(result.job.output_size, (3840, 2160))
        self.assertIsNone(result.job.scale_filter)
        self.assertEqual(result.job.maxrate_kbps, 6000)
        self.assertEqual(result.plan.output_size, (3840, 2160))
        self.assertIsNone(result.plan.scale_filter)
        self.assertEqual(len(self.recorded), 1)
        recorded = self.recorded[0]
        self.assertEqual(recorded.downscale_decision, DECISION_KEEP_ORIGINAL)
        payload = json.loads(job_to_json(recorded))
        self.assertEqual(payload["output_size"], [3840, 2160])
        self.assertIsNone(payload["scale_filter"])

    def test_prediction_arguments_reach_the_service_unchanged(self) -> None:
        """폐기 배수, 품질값 조절 한도, 우선순위, 샘플 인자 빌더가 크기 예측에 그대로 전달됨"""
        tuner = _FakeTuner(_tune_outcome(22.0, 22.0))
        result, predict = self._run(tuner=tuner, prediction=_prediction())
        self.assertIsInstance(result, QualityStageResult)
        kwargs = predict.call_args.kwargs
        self.assertEqual(kwargs["discard_factor"], 0.9)
        self.assertEqual(kwargs["delta_max"], 4.0)
        self.assertEqual(kwargs["process_priority"], "normal")
        self.assertIs(kwargs["build_args"], build_sample_ffmpeg_args)

    def test_incomplete_prediction_omits_unmeasured_size_and_ratio(self) -> None:
        """성공 구간이 모자란 예측의 크기 시험 기록은 재지 않은 예측 크기와 배수를 담지 않고 구간 수만 남김"""
        tuner = _FakeTuner(_tune_outcome(22.0, 22.0))
        prediction = _prediction(succeeded_segments=3, total_segments=5)
        result, _ = self._run(tuner=tuner, prediction=prediction)
        self.assertIsInstance(result, QualityStageResult)
        assert isinstance(result, QualityStageResult)
        record = result.decisions[0]
        self.assertEqual(record.stage, STAGE_SIZE_TRIAL)
        self.assertEqual(record.cause, CAUSE_SIZE_INCOMPLETE)
        self.assertNotIn("predicted_bytes", record.values)
        self.assertNotIn("ratio", record.values)
        self.assertEqual((record.values["succeeded_segments"], record.values["total_segments"]), (3, 5))

    def test_precise_and_prediction_reasons_are_joined_in_attempt(self) -> None:
        """정밀 결정 확정 값과 사전 예측 조정이 완료 시도 사유에 슬래시로 함께 남음"""
        job = dataclasses.replace(self.job, precise_tune=True)
        tuner = _FakeTuner(_tune_outcome(22.0, 23.0))
        result, _ = self._run(
            job=job, tuner=tuner, prediction=_prediction(adjusted_quality=25.0)
        )
        self.assertIsInstance(result, QualityStageResult)
        assert isinstance(result, QualityStageResult)
        attempt = apply_tuning_to_attempt(EncodeAttempt(), result)
        self.assertEqual(attempt.tuned_quality, 25.0)
        self.assertEqual(
            attempt.tuning_reason,
            " / ".join(
                ["품질값 정밀 결정: 22.0 -> 23.0", format_saving_adjustment(23.0, 25.0)]
            ),
        )

    def test_unmeasurable_tune_records_the_cause_code(self) -> None:
        """측정 불가로 끝난 탐색의 화질 시험 기록이 분류 사유 대신 원인 코드를 담고 비교 원인은 없음"""
        job = dataclasses.replace(self.job, precise_tune=True)
        tuner = _FakeTuner(_unmeasurable_outcome(CAUSE_NO_SEGMENTS))
        result, _ = self._run(job=job, tuner=tuner, prediction=_prediction())
        self.assertIsInstance(result, QualityStageResult)
        assert isinstance(result, QualityStageResult)
        record = result.decisions[0]
        self.assertEqual(record.stage, STAGE_QUALITY_TRIAL)
        self.assertEqual(record.cause, CAUSE_NO_SEGMENTS)
        self.assertNotIn("comparison_cause", record.values)

    def test_converged_search_with_unmeasurable_comparison_keeps_both_causes(self) -> None:
        """수렴한 탐색에 축소 비교만 측정 불가면 결과 사유는 수렴을 유지하고 비교 원인은 따로 담음"""
        job = dataclasses.replace(self.job, precise_tune=True)
        outcome = dataclasses.replace(
            _tune_outcome(22.0, 22.0), comparison_cause=CAUSE_REFERENCE_SIZE_UNKNOWN
        )
        tuner = _FakeTuner(outcome)
        result, _ = self._run(job=job, tuner=tuner, prediction=_prediction())
        self.assertIsInstance(result, QualityStageResult)
        assert isinstance(result, QualityStageResult)
        record = result.decisions[0]
        self.assertEqual(record.stage, STAGE_QUALITY_TRIAL)
        self.assertEqual((record.result, record.cause), (RESULT_OK, REASON_CONVERGED))
        self.assertEqual(record.values["comparison_cause"], CAUSE_REFERENCE_SIZE_UNKNOWN)


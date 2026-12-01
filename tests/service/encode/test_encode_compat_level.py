"""호환성 기준 레벨 6.2 품질값 보정 서비스(encode_compat_level) 단위 테스트"""

import math
import os
import threading
import unittest
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from src.core.compat_level import COMPAT_LEVEL_AUTO, COMPAT_LEVEL_L62, COMPAT_REFINE_MAX_STEPS
from src.core.config import CONTAINER_POLICY_MP4
from src.core.encode.encode_plan import EncodePlan, build_encode_plan
from src.core.encode.encode_process import ProcessOutcome
from src.core.encode.stream_layout import parse_stream_layout
from src.service.encode.encode_compat_level import run_compat_tune, sample_size_measure
from src.service.encode.encode_pause import PauseControl


def _plan(tmp: str, compat_level: str = COMPAT_LEVEL_L62, quality: float = 22.0) -> EncodePlan:
    """샘플 측정에 쓸 최소 인코딩 계획 생성"""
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
        compat_level=compat_level,
    )


class _Recorder:
    """자동/6.2 구분과 품질값 순서를 기록하며 크기를 돌려주는 측정 대역

    - l62_sizes는 6.2 측정 순서대로 꺼내 쓰고, None이면 측정 실패를 흉내 냄
    """

    def __init__(self, l62_sizes: Sequence[int | None], auto_size: int) -> None:
        self._l62_sizes = list(l62_sizes)
        self._auto_size = auto_size
        self.calls: list[tuple[str, float]] = []

    def __call__(self, plan: EncodePlan, quality: float) -> int | None:
        self.calls.append((plan.compat_level, quality))
        if plan.compat_level == COMPAT_LEVEL_AUTO:
            return self._auto_size
        return self._l62_sizes.pop(0) if self._l62_sizes else None

    @property
    def l62_qualities(self) -> list[float]:
        return [quality for level, quality in self.calls if level == COMPAT_LEVEL_L62]



class TestRunCompatTune(unittest.TestCase):
    """자동 크기와 같은 크기가 되는 6.2 품질값 탐색을 검증"""

    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.plan = _plan(self._tmp.name)

    def test_auto_level_skips_measurement(self) -> None:
        """자동 설정이면 샘플을 재지 않고 None을 돌려주는지 검증"""
        measure = _Recorder([], auto_size=100)
        result = run_compat_tune(
            plan=replace(self.plan, compat_level=COMPAT_LEVEL_AUTO), measure=measure, baseline_quality=22.0,
        )
        self.assertIsNone(result)
        self.assertEqual(measure.calls, [])

    def test_unknown_encoder_skips_measurement(self) -> None:
        """인코더 정의를 모르면 품질값 눈금을 정할 수 없어 None을 돌려주는지 검증"""
        measure = _Recorder([], auto_size=100)
        result = run_compat_tune(
            plan=replace(self.plan, encoder="unknown_encoder"), measure=measure, baseline_quality=22.0,
        )
        self.assertIsNone(result)
        self.assertEqual(measure.calls, [])

    def test_single_offset_matches_auto_size(self) -> None:
        """6.2가 자동보다 10% 크면 기울기만큼 품질값을 한 번 올려 2% 안에 드는지 검증"""
        measure = _Recorder([110, 100], auto_size=100)
        result = run_compat_tune(plan=self.plan, measure=measure, baseline_quality=22.0)
        assert result is not None
        self.assertEqual(measure.calls[0], (COMPAT_LEVEL_AUTO, 22.0))
        self.assertEqual(result.refine_steps, 1)
        self.assertEqual(measure.l62_qualities, [22.0, result.quality])
        self.assertAlmostEqual(result.quality, round(22.0 + 5.78 * math.log2(1.1), 1))
        self.assertTrue(result.matched)
        self.assertEqual(result.auto_size, 100.0)
        self.assertEqual(result.l62_size, 100.0)
        self.assertEqual(result.reason, f"호환성 기준 품질값 보정: 22.0 -> {result.quality:.1f} (레벨 6.2)")
        self.assertGreater(result.projected_size, 0.0)

    def test_no_adjustment_when_baseline_already_matched(self) -> None:
        """기준 품질값 결과가 이미 자동 크기 안이면 다시 재지 않고 사유를 비우는지 검증"""
        measure = _Recorder([101], auto_size=100)
        result = run_compat_tune(plan=self.plan, measure=measure, baseline_quality=22.0)
        assert result is not None
        self.assertEqual(result.refine_steps, 0)
        self.assertEqual(result.quality, 22.0)
        self.assertEqual(result.reason, "")
        self.assertTrue(result.matched)
        self.assertEqual(measure.l62_qualities, [22.0])

    def test_refinement_stops_at_three_steps(self) -> None:
        """크기가 계속 어긋나면 6.2 샘플을 처음 1회와 보정 3회, 모두 4회에서 멈추는지 검증"""
        measure = _Recorder([200, 190, 180, 170, 160], auto_size=100)
        result = run_compat_tune(plan=self.plan, measure=measure, baseline_quality=22.0)
        assert result is not None
        self.assertEqual(COMPAT_REFINE_MAX_STEPS, 3)
        self.assertEqual(result.refine_steps, 3)
        self.assertEqual(len(measure.l62_qualities), 4)
        self.assertFalse(result.matched)
        self.assertEqual(result.l62_size, 170.0)

    def test_failed_base_measurement_keeps_baseline(self) -> None:
        """자동 또는 6.2 기준 샘플이 실패하면 보정하지 않고 None을 돌려주는지 검증"""
        self.assertIsNone(run_compat_tune(plan=self.plan, measure=_Recorder([100], auto_size=0),
                                          baseline_quality=22.0))
        self.assertIsNone(run_compat_tune(plan=self.plan, measure=_Recorder([None], auto_size=100),
                                          baseline_quality=22.0))

    def test_failed_refinement_measurement_keeps_baseline(self) -> None:
        """보정 재측정이 실패하면 일부 측정으로 보정하지 않고 None을 돌려주는지 검증"""
        measure = _Recorder([150, None], auto_size=100)
        self.assertIsNone(run_compat_tune(plan=self.plan, measure=measure, baseline_quality=22.0))

    def test_abort_before_start_measures_nothing(self) -> None:
        """측정 전에 중단되었으면 샘플을 띄우지 않고 None을 돌려주는지 검증"""
        abort = threading.Event()
        abort.set()
        calls: list[Sequence[str]] = []

        def factory(args: Sequence[str], _cb: object) -> None:
            calls.append(args)
            return None

        measure = sample_size_measure(
            batch_id=1, source_path=os.path.join(self._tmp.name, "in.mp4"), duration_sec=60.0,
            ffmpeg_exec="ffmpeg", process_factory=factory, abort=abort,  # type: ignore[arg-type]
        )
        self.assertIsNone(measure(self.plan, 22.0))
        self.assertEqual(calls, [])


class TestSampleSizeMeasure(unittest.TestCase):
    """샘플 엔진을 감싼 측정 함수가 구간 합계와 실패, 취소를 보수적으로 처리하는지 검증"""

    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.plan = _plan(self._tmp.name)

    def _measure(self, sizes: Sequence[int], returncode: int = 0, cancelled: bool = False,
                 abort: threading.Event | None = None, control: PauseControl | None = None):
        produced: list[list[str]] = []

        def factory(args: Sequence[str], _cb: object) -> _SampleProcess:
            produced.append(list(args))
            return _SampleProcess(args, sizes[len(produced) - 1 % len(sizes)], returncode, cancelled)

        measure = sample_size_measure(
            batch_id=1, source_path=os.path.join(self._tmp.name, "in.mp4"), duration_sec=40.0,
            ffmpeg_exec="ffmpeg", process_factory=factory,
            abort=abort or threading.Event(), control=control,
        )
        return measure, produced

    def test_successful_segments_sum_bytes_under_the_l62_level(self) -> None:
        """모든 구간이 성공하면 바이트 합계를 돌려주고 샘플 명령에 레벨 6.2가 실리는지 검증"""
        measure, produced = self._measure([10, 20, 30, 40, 50])
        self.assertEqual(measure(self.plan, 22.0), 150)
        self.assertTrue(produced)
        for args in produced:
            self.assertIn("6.2", args)
            self.assertNotIn("auto", args[args.index("-level:v:0") + 1])

    def test_auto_level_sample_uses_auto_level(self) -> None:
        """자동 설정 샘플은 레벨 인자가 auto인지 검증"""
        auto_plan = replace(self.plan, compat_level=COMPAT_LEVEL_AUTO)
        measure, produced = self._measure([10, 20, 30, 40, 50])
        self.assertEqual(measure(auto_plan, 22.0), 150)
        for args in produced:
            self.assertEqual(args[args.index("-level:v:0") + 1], "auto")

    def test_partial_failure_is_treated_as_failure(self) -> None:
        """구간 하나라도 실패하면 크기 비를 믿지 않고 None을 돌려주는지 검증"""
        measure, _produced = self._measure([10, 20, 30, 40, 50], returncode=1)
        self.assertIsNone(measure(self.plan, 22.0))

    def test_cancel_is_treated_as_failure(self) -> None:
        """샘플이 취소되면 None을 돌려주는지 검증"""
        measure, _produced = self._measure([10, 20, 30, 40, 50], cancelled=True)
        self.assertIsNone(measure(self.plan, 22.0))

    def test_process_priority_reaches_compat_sample_processes(self) -> None:
        """호환성 샘플 측정이 설정 우선순위를 샘플 프로세스마다 적용하는지 검증"""
        seen: list[str] = []

        class _PriorityProcess(_SampleProcess):
            def set_priority(self, name: str) -> None:
                seen.append(name)

        def factory(args: Sequence[str], _cb: object) -> _SampleProcess:
            return _PriorityProcess(args, 10, 0)

        measure = sample_size_measure(
            batch_id=1, source_path=os.path.join(self._tmp.name, "in.mp4"), duration_sec=40.0,
            ffmpeg_exec="ffmpeg", process_factory=factory,
            abort=threading.Event(), process_priority="low",
        )
        self.assertEqual(measure(self.plan, 22.0), 50)
        self.assertEqual(seen, ["low"] * 5)

    def test_control_cancel_reports_cancelled(self) -> None:
        """중단 이벤트로 취소된 제어에서는 샘플을 띄우지 않고 None을 돌려주는지 검증"""
        abort = threading.Event()
        control = PauseControl(abort=abort, clock=lambda: 0.0, notify=lambda _batch, _path: None)
        measure, produced = self._measure([10, 20, 30, 40, 50], abort=abort, control=control)
        abort.set()
        self.assertIsNone(measure(self.plan, 22.0))
        self.assertEqual(produced, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)



class _SampleProcess:
    """샘플 출력 파일을 지정 크기로 만들고 지정한 결과를 돌려주는 가짜 프로세스"""

    def __init__(self, args: Sequence[str], size: int, returncode: int, cancelled: bool = False) -> None:
        self._args = list(args)
        self._size = size
        self._returncode = returncode
        self._cancelled = cancelled

    def start(self) -> None:
        Path(self._args[-1]).write_bytes(b"x" * self._size)

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        if self._cancelled:
            return ProcessOutcome(returncode=None, cancelled=True, stderr_tail=())
        return ProcessOutcome(returncode=self._returncode, cancelled=False, stderr_tail=())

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

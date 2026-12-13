"""인코딩 진행 상태 객체가 진행 집계와 배치/항목 상태 전이를 Qt 없이 수행하는지 검증"""

import os
import tempfile
import unittest

from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.encode.encode_progress import ProgressSample
from src.core.encode.encode_progress_estimate import remaining_text
from src.core.encode.encode_progress_values import DiscardRow, ResultRow
from src.core.encode.encode_state import EncodeState
from src.gui.encode.encode_progress_state import EncodeProgressState
from src.service.encode.encode_events import PHASE_MAIN, PHASE_SAMPLING, TuningPhase
from src.service.encode.encode_job import jobs_from_evaluations
from tests._factories import make_eval, make_video

_NAMES: tuple[str, str] = ("a.mp4", "b.mp4")
_ENCODER_LABEL: str = "HEVC NVENC"
_TUNE_BUDGET_SEC: float = 20.0


class _Clock:
    """테스트가 직접 움직이는 시계 대역"""

    def __init__(self) -> None:
        self.now: float = 0.0

    def __call__(self) -> float:
        return self.now


def _sample(out_time: float | None, speed: float = 1.0, frame: int | None = None) -> ProgressSample:
    return ProgressSample(
        frame=frame,
        fps=None,
        quality=None,
        bitrate_kbps=None,
        total_size_bytes=None,
        out_time_sec=out_time,
        speed=speed,
        finished=False,
    )


class EncodeProgressStateTests(unittest.TestCase):
    """진행 표본 집계와 배치 상태 전이를 창 없이 직접 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root: str = self._tmp.name
        for name in _NAMES:
            with open(os.path.join(self.root, name), "wb") as handle:
                handle.write(b"source")
        jobs = jobs_from_evaluations([make_eval(video=make_video(filename=name)) for name in _NAMES], self.root)
        self.jobs = {job.source_path: job for job in jobs}
        self.paths = list(self.jobs)
        self.book = EncodeBatchBook()
        self.book.start(self.paths)
        self.clock = _Clock()
        self.state = EncodeProgressState(clock=self.clock)
        self._start()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _start(self, *, workers: int = 1) -> None:
        self.state.start_batch(
            self.jobs,
            total=len(self.jobs),
            encoder_label=_ENCODER_LABEL,
            batch_id=3,
            workers=workers,
            tune_budget_sec=_TUNE_BUDGET_SEC,
            book=self.book,
        )

    def _run(self, path: str) -> None:
        self.book.apply(path, EncodeState.RUNNING)

    def test_start_batch_records_batch_values_and_card_order(self) -> None:
        self.assertTrue(self.state.is_active())
        self.assertFalse(self.state.finished)
        self.assertEqual(self.state.total, len(self.jobs))
        self.assertEqual(self.state.encoder_label, _ENCODER_LABEL)
        self.assertEqual(self.state.batch_id, 3)
        self.assertEqual([self.state.order(path) for path in self.paths], [1, 2])
        self.assertEqual(self.state.active_elapsed(), 0.0)
        self.assertEqual(self.state.batch_elapsed(), 0.0)

    def test_begin_plan_clears_the_active_batch(self) -> None:
        self.clock.now = 50.0
        self.state.finish_batch()
        self.clock.now = 80.0
        self.state.begin_plan()
        self.assertFalse(self.state.is_active())
        self.assertEqual(self.state.total, 0)
        # - 지난 배치의 고정된 종료 시각이 아니라 지금 시계를 배치 경과로 돌려줌
        self.assertEqual(self.state.batch_elapsed(), 80.0)

    def test_observe_progress_tracks_position_and_item_remaining(self) -> None:
        path = self.paths[0]
        self._run(path)
        self.clock.now = 10.0
        first = self.state.observe_progress(path, _sample(out_time=10.0), 10.0)
        assert first is not None
        self.assertEqual(first.job.source_path, path)
        self.assertAlmostEqual(first.fraction or 0.0, 10.0 / 60.0)
        self.clock.now = 20.0
        second = self.state.observe_progress(path, _sample(out_time=20.0), 20.0)
        assert second is not None
        self.assertAlmostEqual(second.remaining_sec or 0.0, 40.0, places=3)
        paths, _finished, positions = self.state.work_rows(self.book)
        self.assertEqual(paths[0], path)
        self.assertEqual(positions[0], 20.0)

    def test_progress_position_never_moves_backwards(self) -> None:
        path = self.paths[0]
        self._run(path)
        self.clock.now = 30.0
        self.state.observe_progress(path, _sample(out_time=30.0), 30.0)
        active, finished, positions = self.state.work_rows(self.book)
        fraction = self.state.overall_fraction_now(active, finished, positions)
        self.clock.now = 40.0
        self.state.observe_progress(path, _sample(out_time=10.0), 10.0)
        active, finished, later_positions = self.state.work_rows(self.book)
        later = self.state.overall_fraction_now(active, finished, later_positions)
        self.assertEqual(later_positions[0], 30.0)
        assert fraction is not None and later is not None
        self.assertGreaterEqual(later, fraction)

    def test_unknown_progress_path_is_ignored(self) -> None:
        self.assertIsNone(self.state.observe_progress("missing.mp4", _sample(out_time=1.0), 1.0))
        self.assertIsNone(self.state.observe_phase("missing.mp4", TuningPhase(stage=PHASE_MAIN)))

    def test_batch_pause_leaves_paused_time_out_of_active_elapsed(self) -> None:
        self.clock.now = 10.0
        self.state.set_batch_paused(True)
        self.assertTrue(self.state.batch_paused)
        self.clock.now = 30.0
        self.assertEqual(self.state.active_elapsed(), 10.0)
        self.assertEqual(self.state.batch_elapsed(), 30.0)
        self.state.set_batch_paused(False)
        self.clock.now = 40.0
        self.assertFalse(self.state.batch_paused)
        self.assertEqual(self.state.active_elapsed(), 20.0)

    def test_finish_batch_freezes_elapsed_and_reaches_full_fraction(self) -> None:
        self.clock.now = 50.0
        self.state.finish_batch()
        self.clock.now = 80.0
        self.assertTrue(self.state.finished)
        self.assertFalse(self.state.is_active())
        self.assertEqual(self.state.batch_elapsed(), 50.0)
        self.assertEqual(self.state.overall_fraction_now([], [], []), 1.0)

    def test_finish_batch_without_targets_leaves_fraction_empty(self) -> None:
        self.state.begin_plan()
        self.state.finish_batch()
        self.assertIsNone(self.state.overall_fraction_now([], [], []))

    def test_stop_all_survives_clearing_the_stop_after_request(self) -> None:
        self.state.stop_all()
        self.assertTrue(self.state.stopped)
        self.state.clear_stop_after_request()
        self.assertTrue(self.state.stopped)

    def test_stop_after_request_is_cleared_but_not_stop_all(self) -> None:
        self.state.request_stop_after()
        self.assertTrue(self.state.stopped)
        self.state.clear_stop_after_request()
        self.assertFalse(self.state.stopped)

    def test_observe_phase_main_updates_the_card_maxrate(self) -> None:
        path = self.paths[0]
        job = self.state.observe_phase(path, TuningPhase(stage=PHASE_MAIN, maxrate_kbps=1500))
        assert job is not None
        self.assertEqual(self.state.maxrate_for(path, job), 1500)
        other = self.paths[1]
        other_job = self.state.observe_phase(other, TuningPhase(stage=PHASE_SAMPLING))
        assert other_job is not None
        self.assertEqual(self.state.maxrate_for(other, other_job), other_job.maxrate_kbps)

    def test_cancelled_item_is_left_out_of_the_remaining_work(self) -> None:
        first, second = self.paths
        self._run(first)
        self._run(second)
        self.state.cancel_in_run(second)
        paths, _finished, _positions = self.state.work_rows(self.book)
        self.assertEqual(paths, [first])

    def test_speed_values_use_the_running_cards_and_processed_positions(self) -> None:
        path = self.paths[0]
        self._run(path)
        self.clock.now = 10.0
        self.state.observe_progress(path, _sample(out_time=10.0, speed=2.0), 10.0)
        current, average = self.state.speed_values([path], self.book, 20.0)
        self.assertEqual(current, 2.0)
        self.assertIsNotNone(average)

    def test_second_start_batch_does_not_keep_the_previous_speed(self) -> None:
        path = self.paths[0]
        self._run(path)
        self.clock.now = 10.0
        self.state.observe_progress(path, _sample(out_time=10.0, speed=2.0), 10.0)
        current, _average = self.state.speed_values([path], self.book, 20.0)
        self.assertEqual(current, 2.0)
        self.clock.now = 40.0
        self._start()
        current, _average = self.state.speed_values([path], self.book, 20.0)
        self.assertIsNone(current)

    def test_result_and_discard_rows_are_exposed_and_forget_drops_rates(self) -> None:
        path = self.paths[0]
        self._run(path)
        self.clock.now = 10.0
        self.state.observe_progress(path, _sample(out_time=10.0), 10.0)
        self.clock.now = 20.0
        self.state.observe_progress(path, _sample(out_time=20.0), 20.0)
        self.assertIsNotNone(self.state.item_remaining_sec(path))
        result = ResultRow(path, path, 100, 50, expected_delta_mb=1.0)
        discard = DiscardRow(path, 100, 60, 60, estimated=False)
        self.state.set_result(result)
        self.assertIs(self.state.result_rows[path], result)
        # - 같은 항목을 폐기하면 앞서 남은 결과 줄도 지워 완료분 절약 합계에서 빠짐
        self.state.set_discard(discard)
        self.assertNotIn(path, self.state.result_rows)
        self.assertIs(self.state.discard_rows[path], discard)
        self.state.forget_path(path)
        self.assertIsNone(self.state.item_remaining_sec(path))

    def test_overall_remaining_text_starts_calculating_then_reports_a_value(self) -> None:
        path = self.paths[0]
        self._run(path)
        self.assertEqual(self.state.overall_remaining_text(None, None), remaining_text(None, ready=False))
        self.clock.now = 10.0
        self.state.observe_progress(path, _sample(out_time=10.0), 10.0)
        self.clock.now = 20.0
        self.state.observe_progress(path, _sample(out_time=20.0), 20.0)
        active, finished, positions = self.state.work_rows(self.book)
        fraction = self.state.overall_fraction_now(active, finished, positions)
        estimate = self.state.remaining_estimate(active, finished, positions)
        text = self.state.overall_remaining_text(estimate, fraction)
        self.assertNotEqual(text, remaining_text(None, ready=False))
        self.assertEqual(text, remaining_text(None if estimate is None else estimate.seconds, ready=True))


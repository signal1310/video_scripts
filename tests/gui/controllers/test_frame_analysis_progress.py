"""화질 분석 진행 표시와 실시간 결과 묶음 반영 검증"""

import time
import unittest
from typing import cast
from unittest import mock

from src.core.encode.ffmpeg_capability import FfmpegCapability
from src.gui.controllers.frame_analysis_controller import FrameAnalysisController
from src.gui.controllers.frame_analysis_events import FrameAnalysisFinished
from src.gui.controllers.frame_analysis_progress import FRAME_ANALYSIS_FLUSH_MS
from tests.gui.controllers.test_frame_analysis_controller import (
    _ControllerCase,
    _FakeWorker,
    _result,
)


class FrameAnalysisProgressTests(_ControllerCase):
    """화질 분석 진행 초기화, 단계와 결과 묶음, 종료 반영, 기록 계약 검증"""

    def _start_with_fake_worker(self, *, crop_only: bool = False) -> tuple[FrameAnalysisController, _FakeWorker]:
        controller = self.make_controller()
        self.view.selected = [self.ev]
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=capability,
        ), mock.patch(
            "src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker
        ):
            if crop_only:
                controller.detect_crop_selected()
            else:
                controller.analyze_selected()
        return controller, cast("_FakeWorker", controller._worker)

    def test_start_runs_worker_and_completion_clears_progress(self) -> None:
        controller, _worker = self._start_with_fake_worker()
        self.assertTrue(controller.is_running)
        self.assertEqual(self.footer.progress, (0, 1, "a.mp4"))
        self.assertIn("임시 작업 폴더", self.footer.tooltip)
        self.assertTrue(self.menu.calls[-1]["running"])
        controller._progress._on_stage(0, 0, "", "scan", 1, 9)
        controller._progress._stage_buffer.flush()
        self.assertEqual(self.footer.progress, (0, 1, "a.mp4"))
        self.assertEqual(self.footer.detail, "여백 확인")
        controller._progress._on_stage(0, 1, "a.mp4", "vmaf", 3, 9)
        controller._progress._stage_buffer.flush()
        self.assertEqual(self.footer.detail, "VMAF 정밀 확인 (3/9)")
        controller._progress._on_progress(1, 1, "a.mp4")
        self.assertEqual(self.footer.progress, (1, 1, "a.mp4"))
        controller._on_completed(FrameAnalysisFinished({"a.mp4": _result()}))
        self.assertFalse(controller.is_running)
        self.assertEqual(self.footer.cleared, 1)
        self.assertEqual(self.reevaluated, 1)
        self.assertFalse(self.menu.calls[-1]["running"])

    def test_stage_progress_keeps_current_stage_filename(self) -> None:
        """완료 수 이벤트의 직전 영상 이름 대신 세부 단계가 알린 현재 영상 이름을 표시하는지 검증"""
        controller = self.make_controller()
        controller._progress._on_progress(1, 3, "a.mp4")
        controller._progress._on_stage(0, 0, "b.mp4", "ssim", 1, 9)
        controller._progress._stage_buffer.flush()
        self.assertEqual(self.footer.progress, (1, 3, "b.mp4"))
        self.assertEqual(self.footer.detail, "축소 후보 선별 (1/9)")

    def test_detect_crop_selected_reports_crop_progress_and_completion(self) -> None:
        """여백 감지 단독 실행이 전용 진행 문구와 완료 문구, 활성 화면 열만 쓰는지 검증"""
        controller = self.make_controller()
        self.view.selected = [self.ev]
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.detect_crop_selected()
        self.assertTrue(controller.is_running)
        self.assertTrue(self.footer.crop_only)
        self.assertTrue(self.menu.calls[-1]["crop_running"])
        controller._progress._on_stage(0, 0, "", "scan", 1, 9)
        controller._progress._stage_buffer.flush()
        self.assertEqual(self.footer.detail, "")
        self.assertTrue(self.footer.crop_only)
        controller._on_completed(
            FrameAnalysisFinished({"a.mp4": _result()}, total=1, crop_only=True)
        )
        self.assertFalse(controller.is_running)
        self.assertEqual(self.notifications[-1], "여백 감지 완료: 1개")
        self.assertEqual(self.shown_modes, [True])
        self.assertFalse(self.menu.calls[-1]["crop_running"])
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.detect_crop_all()
        self.assertTrue(controller.is_running)
        self.assertTrue(controller._crop_scan)
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True, crop_only=True))

    def test_crop_progress_hides_remaining_time_below_three_videos(self) -> None:
        """감지 전용 실행은 영상이 2개 이하일 때 남은 시간을 붙이지 않는지 검증"""
        controller, _worker = self._start_with_fake_worker(crop_only=True)
        controller._progress._estimator = mock.Mock()
        controller._progress._estimator.estimate.return_value = mock.Mock(remaining_sec=5.0)
        controller._progress._on_progress(1, 2, "a.mp4")
        self.assertEqual(self.footer.remaining, "")
        controller._progress._on_progress(1, 3, "a.mp4")
        self.assertTrue(self.footer.remaining)

    def test_progress_events_are_flushed_once_per_debounce_window(self) -> None:
        """묶음 구간 안에 도착한 5건이 한 번의 부분 갱신으로 표에 반영되고, 완료에서 전체가 적용되는지 검증"""
        controller, worker = self._start_with_fake_worker()
        for index in range(5):
            worker.progress.emit(index + 1, 5, f"v{index}.mp4", _result())
        self.assertEqual(self.view.table_model.partial_calls, [])
        self.assertTrue(controller._progress._flush_timer.isActive())
        self.assertEqual(controller._progress._flush_timer.interval(), FRAME_ANALYSIS_FLUSH_MS)
        controller._progress._flush_timer.timeout.emit()
        self.assertEqual(len(self.view.table_model.partial_calls), 1)
        self.assertEqual(len(self.view.table_model.partial_calls[0]), 5)
        self.assertFalse(controller._progress._flush_timer.isActive())
        controller._on_completed(FrameAnalysisFinished({"a.mp4": _result()}, total=1))
        self.assertEqual(set(self.view.table_model.results), {"a.mp4"})

    def test_cancel_flushes_arrived_rows_and_stops_the_timer(self) -> None:
        """취소로 끝나도 도착한 결과를 남기고 묶음 타이머를 멈추는지 검증"""
        controller, worker = self._start_with_fake_worker()
        worker.progress.emit(1, 3, "a.mp4", _result())
        self.assertTrue(controller._progress._flush_timer.isActive())
        controller._on_completed(FrameAnalysisFinished({"a.mp4": _result()}, cancelled=True))
        self.assertFalse(controller._progress._flush_timer.isActive())
        self.assertEqual(set(self.view.table_model.results), {"a.mp4"})
        self.assertEqual(self.notifications[-1], "작업이 중단되었습니다.")

    def test_flushed_results_are_logged_per_video(self) -> None:
        """플러시된 영상마다 화질 분석 결과 줄을 남기고 표 문구를 그대로 쓰는지 검증"""
        controller, worker = self._start_with_fake_worker()
        with self.assertLogs("src.gui.controllers.frame_analysis_controller", level="INFO") as logs:
            worker.progress.emit(1, 1, "a.mp4", _result())
            controller._progress._flush_timer.timeout.emit()
        self.assertEqual(logs.output, ["INFO:src.gui.controllers.frame_analysis_controller:화질 분석 결과: a.mp4, 전체, 720p, VMAF"])

    def test_crop_scan_results_are_logged_as_crop_scan_including_the_final_flush(self) -> None:
        """여백 감지의 결과 줄이 타이머 플러시와 완료 시 마지막 플러시 모두 여백 감지 이름으로 남는지 검증"""
        controller, worker = self._start_with_fake_worker(crop_only=True)
        with self.assertLogs("src.gui.controllers.frame_analysis_controller", level="INFO") as logs:
            worker.progress.emit(1, 2, "a.mp4", _result())
            controller._progress._flush_timer.timeout.emit()
            worker.progress.emit(2, 2, "b.mp4", _result())
            controller._on_completed(FrameAnalysisFinished({"b.mp4": _result()}, crop_only=True, total=2))
        prefix = "INFO:src.gui.controllers.frame_analysis_controller:여백 감지 결과: "
        self.assertEqual(len(logs.output), 2)
        self.assertTrue(all(line.startswith(prefix) for line in logs.output))

    def test_error_completion_keeps_rows_but_logs_no_result_lines(self) -> None:
        """오류로 끝난 실행은 도착분을 표에만 남기고 영상별 결과 줄은 기록하지 않는지 검증"""
        controller, worker = self._start_with_fake_worker()
        worker.progress.emit(1, 2, "a.mp4", _result())
        with self.assertNoLogs(
            "src.gui.controllers.frame_analysis_controller", level="INFO"
        ):
            controller._on_completed(FrameAnalysisFinished({}, error="boom"))
        self.assertEqual(set(self.view.table_model.results), {"a.mp4"})
        self.assertFalse(controller._progress._flush_timer.isActive())

    def test_stage_events_are_flushed_once_per_window(self) -> None:
        """영상 하나의 단계 이벤트 여러 건이 한 번의 하단 표시 갱신으로 묶이고 마지막 단계가 남는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        calls: list[str] = []
        original = self.footer.set_frame_analysis_progress

        def _record(*args: object, **kwargs: object) -> None:
            calls.append(str(kwargs.get("detail", "")))
            original(*args, **kwargs)  # type: ignore[arg-type]

        with mock.patch.object(self.footer, "set_frame_analysis_progress", side_effect=_record):
            for done in range(1, 10):
                controller._progress._on_stage(0, 0, "a.mp4", "vmaf", done, 9)
            self.assertEqual(calls, [])
            self.assertTrue(controller._progress._stage_buffer.is_bundling())
            self.assertEqual(controller._progress._stage_buffer.interval_ms, FRAME_ANALYSIS_FLUSH_MS)
            controller._progress._stage_buffer.flush()
        self.assertEqual(calls, ["VMAF 정밀 확인 (9/9)"])
        self.assertFalse(controller._progress._stage_buffer.is_bundling())

    def test_substage_events_advance_fraction_and_remaining_before_completion(self) -> None:
        """영상이 끝나기 전 세부 단계 이벤트가 소수 진행과 남은 시간을 갱신하고 줄지 않는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        calls: list[float] = []

        def _estimate(done: float, total: int) -> mock.Mock:
            calls.append(done)
            return mock.Mock(remaining_sec=100.0 if done > 0 else None)

        controller._progress._estimator = mock.Mock(estimate=mock.Mock(side_effect=_estimate))
        options = [("scan", 1), ("scan", 2), ("ssim", 1), ("ssim", 2), ("vmaf", 1), ("vmaf", 2)]
        fractions: list[float] = []
        for stage, done in options:
            controller._progress._on_stage(0, 0, "a.mp4", stage, done, 2)
            controller._progress._stage_buffer.flush()
            assert self.footer.effective is not None
            fractions.append(self.footer.effective)
        self.assertEqual(fractions, sorted(fractions))
        self.assertLess(fractions[0], fractions[-1])
        self.assertEqual(self.footer.progress, (0, 1, "a.mp4"))
        self.assertAlmostEqual(fractions[-1], 0.98)
        self.assertTrue(any(not float(value).is_integer() for value in calls))
        self.assertTrue(any(value > 0 for value in calls))
        self.assertTrue(self.footer.remaining)

    def test_substage_fraction_does_not_move_backward_across_late_events(self) -> None:
        """같은 영상에서 늦게 도착한 이전 단계 이벤트가 진행을 되돌리지 않는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        controller._progress._on_stage(0, 0, "a.mp4", "vmaf", 2, 2)
        controller._progress._stage_buffer.flush()
        high = self.footer.effective
        controller._progress._on_stage(0, 0, "a.mp4", "scan", 0, 2)
        controller._progress._stage_buffer.flush()
        self.assertEqual(self.footer.effective, high)

    def test_progress_event_moves_fraction_to_next_video(self) -> None:
        """영상 완료 이벤트가 소수 진행을 다음 영상의 정수 기준으로 올리는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        controller._progress._on_stage(0, 0, "a.mp4", "vmaf", 2, 2)
        controller._progress._stage_buffer.flush()
        controller._progress._on_progress(1, 2, "b.mp4")
        self.assertEqual(self.footer.effective, 1.0)
        self.assertEqual(self.footer.progress, (1, 2, "b.mp4"))

    def test_new_progress_drops_the_bundled_stage_update(self) -> None:
        """묶여 있던 단계 표시보다 새 진행 값이 먼저 오면 오래된 단계 표시를 버리는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        controller._progress._on_stage(0, 0, "a.mp4", "vmaf", 1, 9)
        self.assertTrue(controller._progress._stage_buffer.is_bundling())
        controller._progress._on_progress(1, 1, "a.mp4")
        self.assertFalse(controller._progress._stage_buffer.is_bundling())
        controller._progress._stage_buffer.flush()
        self.assertEqual(self.footer.progress, (1, 1, "a.mp4"))
        self.assertEqual(self.footer.detail, "")

    def test_completion_drops_the_bundled_stage_update(self) -> None:
        """완료로 끝나면 묶여 있던 단계 표시를 버리고 지운 진행 문구를 되살리지 않는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        controller._progress._on_stage(0, 0, "a.mp4", "scan", 1, 9)
        self.assertTrue(controller._progress._stage_buffer.is_bundling())
        controller._on_completed(FrameAnalysisFinished({"a.mp4": _result()}, total=1, crop_only=True))
        self.assertFalse(controller._progress._stage_buffer.is_bundling())
        self.assertEqual(self.footer.cleared, 1)
        self.assertEqual(self.footer.progress, (0, 1, "a.mp4"))
        self.assertEqual(self.footer.detail, "")

    def test_volume_guard_keeps_a_large_flush_cheap(self) -> None:
        """영상 결과 3000건을 한 번에 반영해도 기록과 표 갱신이 1초 미만인지 검증"""
        controller, _worker = self._start_with_fake_worker()
        results = {f"v{index}.mp4": _result() for index in range(3000)}
        with self.assertLogs(
            "src.gui.controllers.frame_analysis_controller", level="INFO"
        ) as logs:
            started = time.perf_counter()
            controller._progress._pending_results = dict(results)
            controller._progress._flush_on_stop()
            self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual(len(logs.output), 3000)
        self.assertEqual(set(self.view.table_model.results), set(results))


if __name__ == "__main__":
    unittest.main()

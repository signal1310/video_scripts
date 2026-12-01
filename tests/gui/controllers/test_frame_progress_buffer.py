"""단계 진행 묶음 타이머 보조 검증"""

import logging
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtWidgets import QApplication

from src.gui import diagnostics_qt
from src.gui.controllers.frame_progress_buffer import (
    TIMINGS_LOGGER_NAME,
    FrameProgressBuffer,
    StageProgress,
    SubstageTracker,
    substage_fraction,
)

_APP = QApplication.instance() or QApplication([])


def _progress(done: int = 1) -> StageProgress:
    """검증용 단계 진행 값"""
    return StageProgress(0, 3, "a.mp4", "vmaf", done, 9)


class FrameProgressBufferTests(unittest.TestCase):
    """묶음 주기 동안 마지막 값만 남기고 한 번만 넘기는지 검증"""

    def test_submit_keeps_only_the_last_value_until_flush(self) -> None:
        """여러 값이 묶이는 동안 싱크를 부르지 않고 마지막 값만 남기는지 검증"""
        received: list[StageProgress] = []
        buffer = FrameProgressBuffer(received.append, 300)
        self.assertEqual(buffer.interval_ms, 300)
        self.assertEqual(buffer.pending, None)
        self.assertFalse(buffer.is_bundling())
        for done in range(1, 10):
            buffer.submit(_progress(done))
        self.assertEqual(received, [])
        self.assertTrue(buffer.is_bundling())
        self.assertEqual(buffer.pending, _progress(9))
        buffer.flush()
        self.assertEqual(received, [_progress(9)])
        self.assertFalse(buffer.is_bundling())
        self.assertIsNone(buffer.pending)

    def test_flush_without_pending_does_nothing(self) -> None:
        """묶인 값이 없으면 싱크를 부르지 않는지 검증"""
        received: list[StageProgress] = []
        buffer = FrameProgressBuffer(received.append, 300)
        buffer.flush()
        self.assertEqual(received, [])

    def test_drop_discards_the_bundled_value(self) -> None:
        """drop은 타이머를 멈추고 묶인 값을 버리는지 검증"""
        received: list[StageProgress] = []
        buffer = FrameProgressBuffer(received.append, 300)
        buffer.submit(_progress())
        self.assertTrue(buffer.is_bundling())
        buffer.drop()
        self.assertFalse(buffer.is_bundling())
        self.assertIsNone(buffer.pending)
        buffer.flush()
        self.assertEqual(received, [])

    def test_new_submit_after_flush_starts_again(self) -> None:
        """플러시 뒤 새 값이 오면 다시 묶는지 검증"""
        received: list[StageProgress] = []
        buffer = FrameProgressBuffer(received.append, 300)
        buffer.submit(_progress(1))
        buffer.flush()
        buffer.submit(_progress(2))
        self.assertTrue(buffer.is_bundling())
        buffer.flush()
        self.assertEqual([p.stage_done for p in received], [1, 2])

    def test_stage_changes_and_drop_log_stage_timings_at_debug_in_developer_mode(self) -> None:
        """개발자 모드에서 단계가 바뀌거나 묶음을 버릴 때 이전 단계 소요가 DEBUG로 남는지 검증"""
        buffer = FrameProgressBuffer(lambda _progress_value: None, 300)
        with (
            patch.object(diagnostics_qt, "_developer_mode", True),
            self.assertLogs(TIMINGS_LOGGER_NAME, level=logging.DEBUG) as captured,
        ):
            buffer.submit(StageProgress(0, 3, "a.mp4", "scan", 1, 9))
            buffer.submit(StageProgress(0, 3, "a.mp4", "vmaf", 1, 9))
            buffer.drop()
        self.assertEqual(len(captured.output), 2)
        self.assertTrue(all("단계 소요" in line for line in captured.output))

    def test_stage_timings_are_silent_when_developer_mode_is_off(self) -> None:
        """개발자 모드가 아니면 같은 단계 전환에서도 소요 기록을 남기지 않는지 검증"""
        buffer = FrameProgressBuffer(lambda _progress_value: None, 300)
        with (
            patch.object(diagnostics_qt, "_developer_mode", False),
            self.assertNoLogs(TIMINGS_LOGGER_NAME, level=logging.DEBUG),
        ):
            buffer.submit(StageProgress(0, 3, "a.mp4", "scan", 1, 9))
            buffer.submit(StageProgress(0, 3, "a.mp4", "vmaf", 1, 9))
            buffer.drop()

    def test_drop_tolerates_deleted_qtimer(self) -> None:
        """앱 종료로 QTimer C++ 객체가 먼저 지워진 뒤 drop을 불러도 예외가 나지 않는지 검증"""
        buffer = FrameProgressBuffer(lambda _progress_value: None, 300)
        buffer.submit(_progress())
        sip.delete(buffer._timer)
        buffer.drop()
        self.assertIsNone(buffer.pending)


class SubstageFractionTests(unittest.TestCase):
    """세부 단계별 진행 구간 보간과 영상 안 단조 증가를 검증"""

    def test_full_analysis_spans_scan_ssim_vmaf_in_order(self) -> None:
        """스캔, 축소 후보 선별, VMAF 구간이 차례로 이어지고 끝이 0.98인지 검증"""
        self.assertAlmostEqual(substage_fraction("scan", 0, 9), 0.0)
        self.assertAlmostEqual(substage_fraction("scan", 9, 9), 0.15)
        self.assertAlmostEqual(substage_fraction("ssim", 0, 4), 0.15)
        self.assertAlmostEqual(substage_fraction("ssim", 2, 4), 0.375)
        self.assertAlmostEqual(substage_fraction("ssim", 4, 4), 0.60)
        self.assertAlmostEqual(substage_fraction("vmaf", 0, 5), 0.60)
        self.assertAlmostEqual(substage_fraction("vmaf", 5, 5), 0.98)

    def test_crop_only_scan_covers_almost_all(self) -> None:
        """감지 전용 실행은 스캔이 0~0.98을 차지하는지 검증"""
        self.assertAlmostEqual(substage_fraction("scan", 0, 8, crop_only=True), 0.0)
        self.assertAlmostEqual(substage_fraction("scan", 4, 8, crop_only=True), 0.49)
        self.assertAlmostEqual(substage_fraction("scan", 8, 8, crop_only=True), 0.98)

    def test_stage_total_zero_moves_nowhere(self) -> None:
        """단계 전체 수가 0이면 구간 시작에 머무는지 검증"""
        self.assertAlmostEqual(substage_fraction("vmaf", 3, 0), 0.60)
        self.assertAlmostEqual(substage_fraction("ssim", 0, 0), 0.15)

    def test_unknown_stage_has_no_fraction(self) -> None:
        """구간이 없는 단계 이름과 감지 전용의 비스캔 단계는 0인지 검증"""
        self.assertEqual(substage_fraction("", 2, 3), 0.0)
        self.assertEqual(substage_fraction("ssim", 2, 3, crop_only=True), 0.0)

    def test_tracker_steps_smoothly_within_one_video(self) -> None:
        """영상 하나 안에서 스캔, SSIM, VMAF가 이어서 증가하는지 검증"""
        tracker = SubstageTracker()
        values = [
            tracker.advance(0, 3, "scan", 1, 2),
            tracker.advance(0, 3, "scan", 2, 2),
            tracker.advance(0, 3, "ssim", 1, 2),
            tracker.advance(0, 3, "ssim", 2, 2),
            tracker.advance(0, 3, "vmaf", 1, 2),
            tracker.advance(0, 3, "vmaf", 2, 2),
        ]
        self.assertEqual(values, sorted(values))
        self.assertAlmostEqual(values[0], 0.075)
        self.assertAlmostEqual(values[-1], 0.98)
        for value in values:
            self.assertGreaterEqual(value, 0.0)
            self.assertLess(value, 1.0)

    def test_tracker_never_moves_backward_when_stage_restarts(self) -> None:
        """같은 영상에서 단계 진행이 되감겨도 값이 줄지 않는지 검증"""
        tracker = SubstageTracker()
        high = tracker.advance(1, 5, "vmaf", 9, 9)
        back = tracker.advance(1, 5, "scan", 0, 9)
        self.assertEqual(back, high)

    def test_tracker_resets_when_completed_advances(self) -> None:
        """완료 수가 늘면 새 영상 기준으로 다시 시작하는지 검증"""
        tracker = SubstageTracker()
        tracker.advance(0, 5, "vmaf", 9, 9)
        self.assertAlmostEqual(tracker.advance(1, 5, "scan", 0, 9), 1.0)
        self.assertAlmostEqual(tracker.advance(2, 5, "scan", 0, 9), 2.0)

    def test_tracker_reset_starts_a_new_batch(self) -> None:
        """새 배치 시작 시 값을 0으로 되돌리는지 검증"""
        tracker = SubstageTracker()
        tracker.advance(3, 5, "vmaf", 9, 9)
        tracker.reset()
        self.assertEqual(tracker.effective, 0.0)
        self.assertAlmostEqual(tracker.advance(0, 2, "scan", 0, 4), 0.0)

    def test_tracker_clamps_within_total(self) -> None:
        """전체 수보다 큰 완료 수에서도 상한을 넘지 않는지 검증"""
        tracker = SubstageTracker()
        self.assertEqual(tracker.advance(5, 5, "vmaf", 9, 9), 5.0)


if __name__ == "__main__":
    unittest.main()

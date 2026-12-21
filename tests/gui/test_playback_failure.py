"""재생 실패 감시자와 안내 문구 검증: 타이머 전이, 두 재생기 준비, 실패 1회 보고, 오류 초기화"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.gui.playback_failure import (
    LOAD_STALL_TIMEOUT_MS,
    NO_FRAME_TIMEOUT_MS,
    PlaybackFailure,
    PlaybackWatchdog,
    playback_failure_message,
)

_APP = QApplication.instance() or QApplication([])


class PlaybackWatchdogTests(unittest.TestCase):
    """재생 시작 뒤 유효 프레임 도착과 실패 보고 상태, 타이머"""

    def _watch(
        self, *, report_errors_when_idle: bool = False
    ) -> tuple[PlaybackWatchdog, list[PlaybackFailure]]:
        watch = PlaybackWatchdog(report_errors_when_idle=report_errors_when_idle)
        self.addCleanup(watch.deleteLater)
        failures: list[PlaybackFailure] = []
        watch.failure_detected.connect(failures.append)
        return watch, failures

    def test_loaded_media_arms_the_no_frame_timer_and_a_frame_ends_the_watch(self) -> None:
        watch, failures = self._watch()
        self.assertTrue(watch.start())
        self.assertTrue(watch.load_stall_timer_active)
        self.assertFalse(watch.no_frame_timer_active)
        watch.media_loaded()
        self.assertFalse(watch.load_stall_timer_active)
        self.assertTrue(watch.no_frame_timer_active)
        watch.frame_arrived()
        self.assertFalse(watch.armed)
        self.assertTrue(watch.frames_seen)
        self.assertFalse(watch.no_frame_timer_active)
        self.assertFalse(watch.end_reached())
        self.assertEqual(failures, [])

    def test_no_frame_timeout_reports_once_while_armed_without_frames(self) -> None:
        watch, failures = self._watch()
        watch.start()
        watch.media_loaded()
        watch._on_no_frame_timeout()
        watch._on_no_frame_timeout()
        self.assertEqual(failures, [PlaybackFailure.NO_FRAMES])
        self.assertTrue(watch.failed)
        self.assertFalse(watch.armed)
        self.assertFalse(watch.no_frame_timer_active)

    def test_load_stall_timeout_reports_once_without_a_load_signal(self) -> None:
        watch, failures = self._watch()
        watch.start()
        watch._on_load_stall_timeout()
        watch._on_load_stall_timeout()
        self.assertEqual(failures, [PlaybackFailure.NO_FRAMES])
        self.assertFalse(watch.load_stall_timer_active)

    def test_dual_players_wait_for_both_loads_and_both_frames(self) -> None:
        watch, failures = self._watch()
        self.assertTrue(watch.start(players=2))
        watch.media_loaded(0)
        self.assertTrue(watch.load_stall_timer_active)
        self.assertFalse(watch.no_frame_timer_active)
        watch.frame_arrived(0)
        self.assertTrue(watch.armed)
        watch.media_loaded(1)
        self.assertFalse(watch.load_stall_timer_active)
        self.assertTrue(watch.no_frame_timer_active)
        watch.frame_arrived(1)
        self.assertFalse(watch.armed)
        self.assertFalse(watch.no_frame_timer_active)
        self.assertEqual(failures, [])

    def test_stop_keeps_loaded_media_but_reset_clears_it(self) -> None:
        watch, _failures = self._watch()
        watch.start()
        watch.media_loaded()
        watch.stop()
        self.assertFalse(watch.armed)
        self.assertFalse(watch.no_frame_timer_active)
        watch.start()
        self.assertTrue(watch.no_frame_timer_active)
        self.assertFalse(watch.load_stall_timer_active)
        watch.reset()
        self.assertFalse(watch.armed)
        watch.start()
        self.assertTrue(watch.load_stall_timer_active)

    def test_end_of_media_without_frames_reports_only_while_armed(self) -> None:
        watch, failures = self._watch()
        self.assertFalse(watch.end_reached())
        watch.start()
        self.assertTrue(watch.end_reached())
        self.assertFalse(watch.end_reached())
        self.assertEqual(failures, [PlaybackFailure.NO_FRAMES])

    def test_deferred_error_is_reported_on_start_then_cleared_on_retry(self) -> None:
        watch, failures = self._watch()
        watch.error()
        self.assertEqual(failures, [])
        self.assertFalse(watch.start())
        self.assertEqual(failures, [PlaybackFailure.ERROR])
        self.assertTrue(watch.start())
        self.assertTrue(watch.load_stall_timer_active)

    def test_media_loaded_clears_a_deferred_error(self) -> None:
        watch, failures = self._watch()
        watch.error()
        watch.media_loaded()
        self.assertTrue(watch.start())
        self.assertEqual(failures, [])

    def test_error_while_watching_reports_once_and_next_start_retries(self) -> None:
        watch, failures = self._watch()
        watch.start()
        watch.error()
        watch.error()
        self.assertEqual(failures, [PlaybackFailure.ERROR])
        self.assertTrue(watch.start())
        self.assertTrue(watch.load_stall_timer_active)

    def test_idle_error_mode_reports_immediately_and_next_start_retries(self) -> None:
        watch, failures = self._watch(report_errors_when_idle=True)
        watch.error()
        watch.error()
        self.assertEqual(failures, [PlaybackFailure.ERROR])
        self.assertTrue(watch.start())
        self.assertTrue(watch.load_stall_timer_active)

    def test_error_after_frames_and_stop_is_deferred_until_next_start(self) -> None:
        watch, failures = self._watch()
        watch.start()
        watch.media_loaded()
        watch.frame_arrived()
        watch.stop()
        self.assertFalse(watch._watching)
        watch.error()
        self.assertEqual(failures, [])
        self.assertFalse(watch.start())
        self.assertEqual(failures, [PlaybackFailure.ERROR])

    def test_secondary_error_after_failed_attempt_is_deferred_until_next_start(self) -> None:
        watch, failures = self._watch()
        watch.start(players=2)
        watch.error(0)
        self.assertEqual(failures, [PlaybackFailure.ERROR])
        watch.error(1)
        self.assertEqual(failures, [PlaybackFailure.ERROR])
        self.assertFalse(watch.start(players=2))
        self.assertEqual(failures, [PlaybackFailure.ERROR, PlaybackFailure.ERROR])
        self.assertTrue(watch.start(players=2))

    def test_end_player_closes_only_after_all_required_players_end(self) -> None:
        watch, _failures = self._watch()
        self.assertTrue(watch.start(players=2))
        watch.end_player(0)
        self.assertTrue(watch._watching)
        self.assertTrue(watch.load_stall_timer_active)
        watch.end_player(1)
        self.assertFalse(watch._watching)
        self.assertFalse(watch.armed)
        self.assertFalse(watch.load_stall_timer_active)

    def test_end_of_a_player_with_its_own_frame_keeps_watching_the_other_player(self) -> None:
        watch, failures = self._watch()
        self.assertTrue(watch.start(players=2))
        watch.media_loaded(0)
        watch.media_loaded(1)
        watch.frame_arrived(0)
        self.assertFalse(watch.end_reached(0))
        watch.end_player(0)
        self.assertTrue(watch._watching)
        self.assertTrue(watch.armed)
        self.assertTrue(watch.no_frame_timer_active)
        self.assertEqual(failures, [])
        watch._on_no_frame_timeout()
        self.assertEqual(failures, [PlaybackFailure.NO_FRAMES])

    def test_end_of_a_player_without_its_own_frame_reports_no_frames(self) -> None:
        watch, failures = self._watch()
        self.assertTrue(watch.start(players=2))
        watch.media_loaded(0)
        watch.media_loaded(1)
        watch.frame_arrived(0)
        self.assertTrue(watch.end_reached(1))
        self.assertEqual(failures, [PlaybackFailure.NO_FRAMES])

    def test_error_from_an_ended_player_waits_for_the_next_start(self) -> None:
        watch, failures = self._watch()
        self.assertTrue(watch.start(players=2))
        watch.media_loaded(0)
        watch.media_loaded(1)
        watch.frame_arrived(0)
        watch.frame_arrived(1)
        watch.end_player(1)
        watch.error(1)
        self.assertEqual(failures, [])
        self.assertTrue(watch._watching)
        self.assertFalse(watch.start(players=2))
        self.assertEqual(failures, [PlaybackFailure.ERROR])

    def test_error_from_a_playing_player_after_the_other_ends_reports_immediately(self) -> None:
        watch, failures = self._watch()
        self.assertTrue(watch.start(players=2))
        watch.media_loaded(0)
        watch.media_loaded(1)
        watch.frame_arrived(0)
        watch.frame_arrived(1)
        watch.end_player(1)
        watch.error(0)
        self.assertEqual(failures, [PlaybackFailure.ERROR])

    def test_error_after_end_is_deferred_even_in_idle_report_mode(self) -> None:
        watch, failures = self._watch(report_errors_when_idle=True)
        self.assertTrue(watch.start())
        watch.end_player()
        watch.error()
        watch.error()
        self.assertEqual(failures, [])
        self.assertFalse(watch.start())
        self.assertEqual(failures, [PlaybackFailure.ERROR])
        watch.error()
        self.assertTrue(watch.start())
        self.assertEqual(failures, [PlaybackFailure.ERROR])

    def test_repeated_error_from_reported_pending_player_does_not_block_next_start(self) -> None:
        watch, failures = self._watch()
        self.assertTrue(watch.start(players=2))
        watch.error(0)
        self.assertEqual(failures, [PlaybackFailure.ERROR])
        watch.error(1)
        self.assertFalse(watch.start(players=2))
        self.assertEqual(failures, [PlaybackFailure.ERROR, PlaybackFailure.ERROR])
        watch.error(1)
        self.assertTrue(watch.start(players=2))
        self.assertEqual(failures, [PlaybackFailure.ERROR, PlaybackFailure.ERROR])

    def test_reentrant_error_while_reporting_queues_no_pending_error(self) -> None:
        watch, failures = self._watch()
        watch.failure_detected.connect(lambda _failure: watch.error())
        self.assertTrue(watch.start())
        watch.error()
        self.assertEqual(failures, [PlaybackFailure.ERROR])
        self.assertTrue(watch.start())
        self.assertTrue(watch.load_stall_timer_active)


class FailureMessageTests(unittest.TestCase):
    """실패 사유별 안내 문구"""

    def test_timeout_is_positive(self) -> None:
        self.assertGreater(NO_FRAME_TIMEOUT_MS, 0)
        self.assertGreater(LOAD_STALL_TIMEOUT_MS, NO_FRAME_TIMEOUT_MS)

    def test_messages_name_the_failure_and_the_default_player_action(self) -> None:
        error = playback_failure_message(PlaybackFailure.ERROR)
        no_frames = playback_failure_message(PlaybackFailure.NO_FRAMES)
        self.assertIn("열지 못했습니다", error)
        self.assertIn("화면을 표시하지 못했습니다", no_frames)
        self.assertIn("지원하지 않는 코덱일 수 있습니다", no_frames)
        for message in (error, no_frames):
            self.assertIn("선택 영상 재생", message)
            self.assertIn("기본 플레이어", message)
        self.assertNotEqual(error, no_frames)


if __name__ == "__main__":
    unittest.main(verbosity=2)

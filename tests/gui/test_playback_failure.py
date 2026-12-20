"""재생 실패 판정 상태와 안내 문구 검증: 프레임 감시 전이, 실패 1회 보고, 사유별 문구"""

import unittest

from src.gui.playback_failure import (
    LOAD_STALL_TIMEOUT_MS,
    NO_FRAME_TIMEOUT_MS,
    PlaybackFailure,
    PlaybackWatch,
    playback_failure_message,
)


class PlaybackWatchTests(unittest.TestCase):
    """재생 시작 뒤 유효 프레임 도착과 실패 보고 상태"""

    def test_timeout_reports_once_while_armed_without_frames(self) -> None:
        watch = PlaybackWatch()
        watch.begin()
        self.assertTrue(watch.take_failure())
        self.assertFalse(watch.take_failure())
        self.assertTrue(watch.failed)
        self.assertFalse(watch.armed)

    def test_frames_stop_the_watch_and_prevent_no_frame_failure(self) -> None:
        watch = PlaybackWatch()
        watch.begin()
        watch.note_frame(complete=False)
        self.assertTrue(watch.armed)
        self.assertFalse(watch.frames_seen)
        watch.note_frame()
        self.assertFalse(watch.armed)
        self.assertTrue(watch.frames_seen)
        self.assertFalse(watch.take_failure())

    def test_unarmed_watch_ignores_plain_failure_but_reports_explicit_error(self) -> None:
        watch = PlaybackWatch()
        self.assertFalse(watch.take_failure())
        self.assertTrue(watch.take_failure(error=True))
        self.assertFalse(watch.take_failure(error=True))

    def test_disarm_and_reset_clear_the_attempt(self) -> None:
        watch = PlaybackWatch()
        watch.begin()
        watch.disarm()
        self.assertFalse(watch.take_failure())
        watch.begin()
        watch.reset()
        self.assertFalse(watch.armed)
        self.assertFalse(watch.frames_seen)
        self.assertFalse(watch.failed)

    def test_explicit_error_reports_even_before_play_starts(self) -> None:
        watch = PlaybackWatch()
        self.assertTrue(watch.take_failure(error=True))
        self.assertTrue(watch.failed)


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

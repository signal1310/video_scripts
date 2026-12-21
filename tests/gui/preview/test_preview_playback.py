"""일반 미리 보기 재생 세션 검증: 공유 핸들 로드, 읽은 뒤 시점 적용, 끝 도달, 신호, 정리"""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QImage
from PyQt6.QtMultimedia import QMediaPlayer, QVideoFrame
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import QApplication

from src.gui.playback_failure import PlaybackFailure, playback_failure_message
from src.gui.preview.preview_playback import PreviewPlayback
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


class PreviewPlaybackTests(GuiTestCase):
    """재생기 세션의 소스, 시점, 신호, 정리 동작"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "clip.mp4")
        with open(self.path, "wb") as handle:
            handle.write(b"not a real video")
        self.video = QVideoWidget()
        self.addCleanup(self.video.deleteLater)
        self.frame_rate = 30.0
        self.playback = PreviewPlayback(self.video, frame_rate=lambda: self.frame_rate)
        self.addCleanup(self.playback.deleteLater)
        # - 소스를 쥔 채 재생기를 파괴하면 Qt FFmpeg 백엔드가 접근 위반으로 죽으므로 먼저 비움
        self.addCleanup(self.playback.stop)

    def test_load_opens_a_shared_handle_and_release_closes_it(self) -> None:
        self.playback.load(self.path, auto_play=False)
        self.assertIsNotNone(self.playback.source_file)
        self.assertIs(self.playback.player.parent(), self.playback)
        self.playback.release_source()
        self.assertIsNone(self.playback.source_file)
        self.assertEqual(self.playback.player.position(), 0)

    def test_stop_and_release_clear_the_source(self) -> None:
        self.playback.load(self.path, auto_play=True)
        self.playback.stop()
        self.assertIsNone(self.playback.source_file)
        self.assertEqual(self.playback.player.playbackState(), QMediaPlayer.PlaybackState.StoppedState)

    def test_pending_position_is_applied_once_after_media_is_loaded(self) -> None:
        self.playback.load(self.path, auto_play=False)
        self.playback.queue_position(9000)
        self.assertEqual(self.playback.pending_position_ms, 9000)
        self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertIsNone(self.playback.pending_position_ms)
        self.playback.queue_position(1000)
        self.playback.clear_pending_position()
        self.assertIsNone(self.playback.pending_position_ms)
        self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.BufferedMedia)

    def test_end_of_media_holds_the_last_frame_inside_the_end_margin(self) -> None:
        with (
            mock.patch.object(self.playback.player, "pause") as pause,
            mock.patch.object(self.playback.player, "setPosition") as set_position,
            mock.patch.object(self.playback.player, "duration", return_value=5000),
        ):
            self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.EndOfMedia)
        pause.assert_called_once()
        parked = set_position.call_args.args[0]
        self.assertLess(parked, 5000)
        self.assertGreaterEqual(parked, 5000 - 34)

    def test_end_of_media_pause_and_stop_leave_the_watch_unattended(self) -> None:
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(QColor("#FF0000"))
        self.playback._on_video_frame(QVideoFrame(image))
        with (
            mock.patch.object(self.playback.player, "pause"),
            mock.patch.object(self.playback.player, "setPosition"),
            mock.patch.object(self.playback.player, "duration", return_value=5000),
        ):
            self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertFalse(self.playback._watch._watching)
        self.playback.play()
        self.assertTrue(self.playback._watch._watching)
        self.playback.pause()
        self.assertFalse(self.playback._watch._watching)
        self.playback.play()
        self.playback.stop()
        self.assertFalse(self.playback._watch._watching)

    def test_error_after_end_is_deferred_and_next_play_reports_without_starting(self) -> None:
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(QColor("#FF0000"))
        self.playback._on_video_frame(QVideoFrame(image))
        with (
            mock.patch.object(self.playback.player, "pause"),
            mock.patch.object(self.playback.player, "setPosition"),
            mock.patch.object(self.playback.player, "duration", return_value=5000),
        ):
            self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.EndOfMedia)
        self.playback._on_error(QMediaPlayer.Error.ResourceError, "late")
        self.assertEqual(failures, [])
        with mock.patch.object(self.playback.player, "play") as play:
            self.playback.play()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])
        play.assert_not_called()
        self.playback._on_error(QMediaPlayer.Error.ResourceError, "again")
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])
        with mock.patch.object(self.playback.player, "play") as play:
            self.playback.play()
        play.assert_called_once()

    def test_position_is_clamped_one_frame_before_the_end(self) -> None:
        with mock.patch.object(self.playback.player, "duration", return_value=5000):
            self.assertEqual(self.playback.clamp_position(9000), 4967)
            self.assertEqual(self.playback.clamp_position(-10), 0)
        with mock.patch.object(self.playback.player, "duration", return_value=0):
            self.assertEqual(self.playback.clamp_position(9000), 9000)

    def test_clamp_uses_the_window_frame_rate_for_the_end_margin(self) -> None:
        """60fps 영상을 표 FPS로 알면 끝 여유도 60fps 한 프레임(17ms)으로 줄이는지 검증"""
        self.frame_rate = 60.0
        with mock.patch.object(self.playback.player, "duration", return_value=5000):
            self.assertEqual(self.playback.clamp_position(9000), 4983)

    def test_playing_state_is_reported(self) -> None:
        states: list[bool] = []
        self.playback.playing_changed.connect(states.append)
        self.playback._on_state_changed(QMediaPlayer.PlaybackState.PlayingState)
        self.playback._on_state_changed(QMediaPlayer.PlaybackState.PausedState)
        self.assertEqual(states, [True, False])

    def test_position_rate_and_audio_are_forwarded(self) -> None:
        self.playback.set_rate(2.0)
        self.playback.set_audio(35, True)
        self.playback.set_position(0)
        self.playback.pause()
        self.playback.play()
        self.assertEqual(self.playback.player.playbackRate(), 2.0)
        self.assertGreaterEqual(self.playback.duration_ms(), 0)
        self.assertGreaterEqual(self.playback.position_ms(), 0)

    def test_player_error_reports_failure_message(self) -> None:
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback._on_error(QMediaPlayer.Error.FormatError, "boom")
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])

    def test_no_frame_timeout_reports_failure_once_and_pauses(self) -> None:
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertTrue(self.playback._watch.no_frame_timer_active)
        self.playback._watch._on_no_frame_timeout()
        self.playback._watch._on_no_frame_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])
        self.assertFalse(self.playback._watch.no_frame_timer_active)

    def test_play_without_loaded_media_does_not_time_out(self) -> None:
        """미디어를 읽기 전에는 제한 시간이 지나도 무프레임 실패로 판정하지 않음"""
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.assertFalse(self.playback._watch.no_frame_timer_active)
        self.playback._watch._on_no_frame_timeout()
        self.assertEqual(failures, [])

    def test_loaded_media_without_frames_times_out(self) -> None:
        """미디어를 읽은 뒤 정해진 시간 동안 프레임이 없으면 무프레임 실패로 판정"""
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.BufferedMedia)
        self.assertTrue(self.playback._watch.no_frame_timer_active)
        self.playback._watch._on_no_frame_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])

    def test_frame_after_load_cancels_the_no_frame_failure(self) -> None:
        """미디어를 읽은 뒤 유효 프레임이 오면 시간 초과 실패가 나지 않음"""
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(QColor("#FF0000"))
        self.playback._on_video_frame(QVideoFrame(image))
        self.assertFalse(self.playback._watch.no_frame_timer_active)
        self.playback._watch._on_no_frame_timeout()
        self.assertEqual(failures, [])

    def test_playing_state_before_loaded_keeps_the_load_stall_watch(self) -> None:
        """미디어를 읽기 전 재생 상태에 들어가도 무프레임 감시를 먼저 세지 않고 읽은 뒤부터 셈"""
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.playback._on_state_changed(QMediaPlayer.PlaybackState.PlayingState)
        self.assertTrue(self.playback._watch.load_stall_timer_active)
        self.assertFalse(self.playback._watch.no_frame_timer_active)
        self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertFalse(self.playback._watch.load_stall_timer_active)
        self.assertTrue(self.playback._watch.no_frame_timer_active)
        self.playback._watch._on_no_frame_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])

    def test_valid_frame_stops_the_no_frame_watch(self) -> None:
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(QColor("#FF0000"))
        self.playback._on_video_frame(QVideoFrame())
        self.playback._on_video_frame(QVideoFrame(image))
        self.playback._watch._on_no_frame_timeout()
        self.assertEqual(failures, [])
        self.assertFalse(self.playback._watch.no_frame_timer_active)

    def test_end_of_media_without_frames_reports_no_frames(self) -> None:
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        with mock.patch.object(self.playback.player, "setPosition") as set_position:
            self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])
        set_position.assert_not_called()

    def test_invalid_media_reports_an_open_error(self) -> None:
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.InvalidMedia)
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])

    def test_pause_disarms_the_watch(self) -> None:
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.playback.pause()
        self.playback._watch._on_no_frame_timeout()
        self.assertEqual(failures, [])

    def test_never_loading_media_reports_load_stall_failure_once(self) -> None:
        """로드 신호 없이 멈춘 미디어는 로딩 지연 시간 초과로 한 번만 실패 보고"""
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.assertTrue(self.playback._watch.load_stall_timer_active)
        self.assertFalse(self.playback._watch.no_frame_timer_active)
        self.playback._watch._on_load_stall_timeout()
        self.playback._watch._on_load_stall_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])
        self.assertFalse(self.playback._watch.load_stall_timer_active)

    def test_load_then_frame_cancels_the_load_stall_watch(self) -> None:
        """로드를 읽고 유효 프레임이 오면 로딩 지연 실패가 나지 않음"""
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.playback._on_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertFalse(self.playback._watch.load_stall_timer_active)
        image = QImage(4, 4, QImage.Format.Format_RGB32)
        image.fill(QColor("#FF0000"))
        self.playback._on_video_frame(QVideoFrame(image))
        self.playback._watch._on_load_stall_timeout()
        self.playback._watch._on_no_frame_timeout()
        self.assertEqual(failures, [])

    def test_pause_and_release_stop_the_load_stall_watch(self) -> None:
        """일시중지하거나 소스를 놓으면 로딩 지연 실패가 나지 않음"""
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.playback.pause()
        self.assertFalse(self.playback._watch.load_stall_timer_active)
        self.playback._watch._on_load_stall_timeout()
        self.playback.play()
        self.playback.release_source()
        self.assertFalse(self.playback._watch.load_stall_timer_active)
        self.playback._watch._on_load_stall_timeout()
        self.assertEqual(failures, [])

    def test_error_stops_the_load_stall_watch(self) -> None:
        """오류 신호가 오면 로딩 지연 실패가 다시 나지 않음"""
        failures: list[str] = []
        self.playback.playback_failed.connect(failures.append)
        self.playback.load(self.path, auto_play=False)
        self.playback.play()
        self.playback._on_error(QMediaPlayer.Error.FormatError, "boom")
        self.assertFalse(self.playback._watch.load_stall_timer_active)
        self.playback._watch._on_load_stall_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])


if __name__ == "__main__":
    unittest.main(verbosity=2)

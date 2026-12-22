"""실제 FFmpeg 영상으로 미리 보기의 재생 종료, 끝 도달 뒤 탐색과 재생을 검증"""

import os
import subprocess
import tempfile
import unittest
from contextlib import ExitStack

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtWidgets import QApplication, QWidget

from src.gui.preview.video_preview_window import VideoPreviewWindow
from tests._gui_helpers import (
    GuiTestCase,
    make_preview_window,
    real_media_playback,
    release_media_sources,
    wait_until,
)

_APP = QApplication.instance() or QApplication([])
# - 반복 부하 검사에서 실제 재생 종료가 10초를 넘긴 실행이 있어 여유를 둠
_END_TIMEOUT_MS: int = 30_000
# - 실제 FFmpeg 실행이 필요한 검증만 켜는 환경 변수(기본 단위 테스트는 가짜 실행기만 씀)
REAL_FFMPEG_ENV: str = "POLICY_REAL_FFMPEG_TESTS"
REAL_MEDIA_SKIP_REASON: str = f"실제 FFmpeg 영상 검증은 {REAL_FFMPEG_ENV}=1일 때만 실행"


def real_ffmpeg_enabled() -> bool:
    """실제 FFmpeg 검증을 켰는지"""
    return os.environ.get(REAL_FFMPEG_ENV, "").strip() not in ("", "0")


def _press(
    widget: QWidget,
    key: Qt.Key,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    """위젯에 키 누름 이벤트를 직접 보내 창 수준 단축키를 거치지 않고 위젯의 keyPressEvent만 검증"""
    QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, key.value, modifiers))


def _media_ready(player: QMediaPlayer) -> bool:
    """영상 길이를 읽었고 탐색할 수 있으며 로드 상태가 확인됐는지"""
    return (
        player.duration() > 0
        and player.isSeekable()
        and player.mediaStatus() in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia)
    )


def _make_clip(test: unittest.TestCase, duration_seconds: int) -> str:
    """ffmpeg로 짧은 실제 영상을 임시 폴더에 만들어 경로 반환, 재생 종료와 프레임 출력 검증용"""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    path = os.path.join(tmp.name, "clip.mp4")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=duration={duration_seconds}:size=160x120:rate=25",
            "-pix_fmt",
            "yuv420p",
            path,
        ],
        check=True,
    )
    return path


@unittest.skipUnless(real_ffmpeg_enabled(), REAL_MEDIA_SKIP_REASON)
class PreviewEndOfMediaTests(GuiTestCase):
    """끝까지 재생된 뒤에도 프레임이 유지되고, 이후 탐색 때 프레임이 다시 출력되는지 실제 영상으로 검증

    - 남긴 창을 테스트 뒤 지우도록 GuiTestCase를 상속함
    """

    def test_end_holds_last_frame_seek_back_works_and_play_restarts(self) -> None:
        clip = _make_clip(self, duration_seconds=1)
        window = make_preview_window()
        self.addCleanup(window.close)
        self.addCleanup(release_media_sources, window)
        player = window.findChild(QMediaPlayer)
        assert player is not None
        sink = player.videoSink()
        assert sink is not None
        # - 종료 처리 중 일시중지로 바뀌어 상태 조회로는 종료 시점을 놓칠 수 있어 신호로 기록
        ended: list[bool] = []
        player.mediaStatusChanged.connect(
            lambda status: ended.append(True) if status == QMediaPlayer.MediaStatus.EndOfMedia else None
        )
        # - 탐색 전에 남아 있던 유효 프레임과 구별하려고 새 프레임 렌더링 횟수를 기록
        frame_renders: list[bool] = []
        sink.videoFrameChanged.connect(lambda _frame: frame_renders.append(True))

        def _wait_for_new_frame(renders_before: int) -> bool:
            return wait_until(
                lambda: len(frame_renders) > renders_before and sink.videoFrame().isValid(),
                timeout_ms=_END_TIMEOUT_MS,
            )

        with real_media_playback():
            # - 초기 로드와 첫 프레임 디코딩이 끝난 뒤 재생을 시작
            window.show_path(clip, auto_play=False)
            self.assertTrue(
                wait_until(
                    lambda: _media_ready(player) and sink.videoFrame().isValid(),
                    timeout_ms=_END_TIMEOUT_MS,
                ),
                "재생 전에 영상과 첫 프레임이 준비되지 않음",
            )
            renders_before = len(frame_renders)
            initial_states: list[QMediaPlayer.PlaybackState] = []
            player.playbackStateChanged.connect(initial_states.append)
            _press(window, Qt.Key.Key_K)
            self.assertTrue(
                wait_until(
                    lambda: QMediaPlayer.PlaybackState.PlayingState in initial_states,
                    timeout_ms=_END_TIMEOUT_MS,
                ),
                "초기 재생이 시작되지 않음",
            )

            self.assertTrue(
                wait_until(lambda: bool(ended), timeout_ms=_END_TIMEOUT_MS),
                f"종료 신호 없음: {player.mediaStatus().name}, {player.playbackState().name}, "
                f"{player.position()}/{player.duration()} ms",
            )
            self.assertTrue(_wait_for_new_frame(renders_before))
            self.assertEqual(player.playbackState(), QMediaPlayer.PlaybackState.PausedState)
            self.assertGreater(player.duration(), 0)
            # - 끝에 정확히 두면 디코딩할 프레임이 없어 한 프레임 안쪽에 둠
            self.assertLess(player.position(), player.duration())
            self.assertGreaterEqual(player.position(), player.duration() - 100)

            half = player.duration() // 2
            renders_before = len(frame_renders)
            player.setPosition(half)
            self.assertTrue(_wait_for_new_frame(renders_before))
            self.assertEqual(player.position(), half)

            renders_before = len(frame_renders)
            player.setPosition(player.duration())
            self.assertTrue(_wait_for_new_frame(renders_before))
            end_position = player.position()
            _press(window, Qt.Key.Key_Left)
            self.assertTrue(
                wait_until(
                    lambda: player.position() < min(end_position, player.duration()),
                    timeout_ms=_END_TIMEOUT_MS,
                )
            )
            self.assertEqual(player.playbackState(), QMediaPlayer.PlaybackState.PausedState)

            renders_before = len(frame_renders)
            player.setPosition(player.duration())
            self.assertTrue(_wait_for_new_frame(renders_before))
            # - 재생이 다시 끝까지 진행해도 되돌아간 직후의 위치를 놓치지 않도록 신호로 모두 기록
            restarted_positions: list[int] = []
            restart_states: list[QMediaPlayer.PlaybackState] = []
            player.positionChanged.connect(restarted_positions.append)
            player.playbackStateChanged.connect(restart_states.append)
            _press(window, Qt.Key.Key_K)
            self.assertTrue(
                wait_until(
                    lambda: QMediaPlayer.PlaybackState.PlayingState in restart_states,
                    timeout_ms=_END_TIMEOUT_MS,
                )
            )
            self.assertTrue(
                wait_until(
                    lambda: any(position < half for position in restarted_positions),
                    timeout_ms=_END_TIMEOUT_MS,
                )
            )


@unittest.skipUnless(real_ffmpeg_enabled(), REAL_MEDIA_SKIP_REASON)
class PreviewEndSeekRegressionTests(GuiTestCase):
    """끝 도달 뒤 구간 이동 키와 재생이 같은 영상을 이어 쓰고 표 행을 바꾸지 않는지 검증

    - 남긴 창을 테스트 뒤 지우도록 GuiTestCase를 상속함
    """

    def _window_with_clip(
        self, *, ended: list[bool] | None = None
    ) -> tuple[VideoPreviewWindow, QMediaPlayer, str, list[int], list[str]]:
        clip = _make_clip(self, duration_seconds=2)
        # - 창 정리 뒤에 가드를 되돌리도록 창보다 먼저 등록
        guard = ExitStack()
        guard.enter_context(real_media_playback())
        self.addCleanup(guard.close)
        window = make_preview_window()
        self.addCleanup(window.close)
        self.addCleanup(release_media_sources, window)
        player = window.findChild(QMediaPlayer)
        assert player is not None
        steps: list[int] = []
        sources: list[str] = []
        window.step_requested.connect(steps.append)
        player.sourceChanged.connect(lambda url: sources.append(url.toLocalFile()))
        if ended is not None:
            player.mediaStatusChanged.connect(
                lambda status: ended.append(True) if status == QMediaPlayer.MediaStatus.EndOfMedia else None
            )
        # - 끝 도달 시나리오의 초기 재생은 로드와 탐색 준비가 끝난 뒤 시작
        window.show_path(clip, auto_play=ended is None)
        self.assertTrue(wait_until(lambda: player.duration() > 0, timeout_ms=_END_TIMEOUT_MS))
        if ended is not None:
            self.assertTrue(wait_until(lambda: _media_ready(player), timeout_ms=_END_TIMEOUT_MS))
        sources.clear()
        if ended is not None:
            _press(window, Qt.Key.Key_K)
        return window, player, clip, steps, sources

    def _assert_single_source(
        self, window: VideoPreviewWindow, player: QMediaPlayer, clip: str, steps: list[int], sources: list[str]
    ) -> None:
        """재생기가 소스를 다시 열지 않았고 표 행 이동도 요청하지 않았는지"""
        self.assertEqual(steps, [])
        self.assertEqual(sources, [])
        self.assertEqual(os.path.normcase(player.source().toLocalFile()), os.path.normcase(clip))
        self.assertEqual(window.current_path, clip)

    def test_seek_keys_never_park_at_duration_and_never_step_the_table(self) -> None:
        window, player, clip, steps, sources = self._window_with_clip()
        for _ in range(3):
            _press(window, Qt.Key.Key_Right)
            self.assertTrue(wait_until(lambda: player.position() > 0, _END_TIMEOUT_MS))
            self.assertLess(player.position(), player.duration())
        self._assert_single_source(window, player, clip, steps, sources)

    def test_end_then_seek_back_then_play_stays_on_the_same_video(self) -> None:
        ended: list[bool] = []
        window, player, clip, steps, sources = self._window_with_clip(ended=ended)
        self.assertTrue(wait_until(lambda: bool(ended), _END_TIMEOUT_MS))
        end_position = player.position()
        self.assertLess(end_position, player.duration())

        _press(window, Qt.Key.Key_Left)
        self.assertTrue(wait_until(lambda: player.position() < end_position, _END_TIMEOUT_MS))
        back_position = player.position()

        positions: list[int] = []
        states: list[QMediaPlayer.PlaybackState] = []
        player.positionChanged.connect(positions.append)
        player.playbackStateChanged.connect(states.append)
        _press(window, Qt.Key.Key_K)
        self.assertTrue(
            wait_until(
                lambda: QMediaPlayer.PlaybackState.PlayingState in states,
                _END_TIMEOUT_MS,
            )
        )
        self.assertTrue(wait_until(lambda: any(position != back_position for position in positions), _END_TIMEOUT_MS))
        self._assert_single_source(window, player, clip, steps, sources)

    def test_play_from_the_end_restarts_without_reloading(self) -> None:
        ended: list[bool] = []
        window, player, clip, steps, sources = self._window_with_clip(ended=ended)
        self.assertTrue(wait_until(lambda: bool(ended), _END_TIMEOUT_MS))

        positions: list[int] = []
        states: list[QMediaPlayer.PlaybackState] = []
        player.positionChanged.connect(positions.append)
        player.playbackStateChanged.connect(states.append)
        _press(window, Qt.Key.Key_K)
        self.assertTrue(
            wait_until(
                lambda: QMediaPlayer.PlaybackState.PlayingState in states,
                _END_TIMEOUT_MS,
            )
        )
        self.assertTrue(
            wait_until(lambda: any(position < player.duration() // 2 for position in positions), _END_TIMEOUT_MS)
        )
        self._assert_single_source(window, player, clip, steps, sources)


if __name__ == "__main__":
    unittest.main()

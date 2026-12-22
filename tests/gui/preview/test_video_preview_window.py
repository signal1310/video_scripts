"""내장 미리 보기 창 검증: 전후 비교 요청의 경로와 시점 전달, 볼륨 저장 연결, 구간 제한, 시점 이어받기"""

import os
import tempfile
import threading
import unittest
from collections.abc import Callable
from typing import cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent, QRect, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtWidgets import QApplication, QLabel, QToolButton, QWidget

from src.core.analysis.frame_compare import ComparePlan, FrameSource, clamp_end_position_ms
from src.core.config import ClassifierConfig
from src.core.settings.preview_info import INFO_MODE_SUMMARY
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.core.settings.ui_state import UiState
from src.gui.compare.frame_compare_meta import CompareSession
from src.gui.media_stage import next_stage_background
from src.gui.playback_failure import PlaybackFailure, playback_failure_message
from src.gui.preview.preview_bindings import (
    PlaybackEnvironment,
    PreviewPolicy,
    WindowPresentation,
)
from src.gui.preview.preview_controller import PreviewPositionMemory
from src.gui.preview.preview_info_items import PreviewVideoInfo
from src.gui.preview.preview_keys import is_close_key, remove_key_filter
from src.gui.preview.preview_settings_panel import PreviewSettingsPanel, PreviewSettingsPopup
from src.gui.preview.video_preview_overlay import PreviewInfoOverlay, PreviewToast
from src.gui.preview.video_preview_window import (
    PREVIEW_WINDOW_HEIGHT,
    PREVIEW_WINDOW_WIDTH,
    VideoPreviewWindow,
)
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.qss_preview import build_preview_qss
from src.gui.theme import ThemeManager
from src.service.frame_analysis.frame_compare_service import ExtractedFrames
from tests._factories import make_eval, make_report, make_video
from tests._gui_helpers import (
    GuiTestCase,
    activate_and_focus,
    make_playback_environment,
    make_window_presentation,
    release_media_sources,
    release_modifier_keys,
    wait_until,
)

_APP = QApplication.instance() or QApplication([])


def _press(
    widget: VideoPreviewWindow,
    key: Qt.Key,
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    """위젯에 키 누름 사건을 보내 창의 키 처리만 확인"""
    QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, key, modifier, ""))
    if modifier != Qt.KeyboardModifier.NoModifier:
        release_modifier_keys()


def _playback(
    state: UiState,
    *,
    set_audio: Callable[[int, bool], None] | None = None,
) -> PlaybackEnvironment:
    """테스트 UI 상태를 읽고 음량 저장 콜백만 바꿀 수 있는 재생 환경"""
    return make_playback_environment(state, set_audio=set_audio)


def _presentation(
    state: UiState,
    *,
    on_always_on_top_changed: Callable[[bool], None] | None = None,
    get_stage_background: Callable[[], str] | None = None,
    get_frame_outline: Callable[[], bool] | None = None,
    cycle_background: Callable[[], str] | None = None,
) -> WindowPresentation:
    """테스트 UI 상태를 따르는 창 표시 콜백 묶음"""
    return make_window_presentation(
        state,
        on_always_on_top_changed=on_always_on_top_changed,
        get_stage_background=get_stage_background,
        get_frame_outline=get_frame_outline,
        cycle_background=cycle_background,
    )


def _make_window(
    saved: list[tuple[int, bool]] | None = None,
    positions: PreviewPositionMemory | None = None,
    ui: UiState | None = None,
) -> VideoPreviewWindow:
    state = ui if ui is not None else UiState()
    saved = saved if saved is not None else []

    def set_audio(volume: int, muted: bool) -> None:
        saved.append((volume, muted))

    return VideoPreviewWindow(
        _playback(state, set_audio=set_audio),
        _presentation(state),
        positions if positions is not None else PreviewPositionMemory(),
    )


class CompareRequestTests(GuiTestCase):
    """미리 보기 조작 바의 전후 비교 요청"""

    def setUp(self) -> None:
        self.saved: list[tuple[int, bool]] = []
        self.window = _make_window(self.saved)
        self.addCleanup(self.window.deleteLater)
        self.window.show()
        _APP.processEvents()

    def test_current_path_and_position_are_forwarded(self) -> None:
        requests: list[tuple[str, float]] = []
        self.window.compare_requested.connect(lambda path, pos: requests.append((path, pos)))
        self.window._path = "C:/videos/a.mp4"
        with mock.patch.object(cast("object", self.window._player), "position", return_value=1500):
            self.window._controls.compare_button.click()
        self.assertEqual(requests, [("C:/videos/a.mp4", 1.5)])

    def test_no_path_means_no_request(self) -> None:
        requests: list[tuple[str, float]] = []
        self.window.compare_requested.connect(lambda path, pos: requests.append((path, pos)))
        self.window._path = ""
        self.window._controls.compare_button.click()
        self.assertEqual(requests, [])

    def test_volume_change_is_saved_through_the_audio_callback(self) -> None:
        self.window._controls._slider_volume.setValue(42)
        _APP.processEvents()
        self.assertEqual(self.saved[-1], (42, False))


class ClampSeekTests(unittest.TestCase):
    """끝 여유를 둔 구간 이동 위치 제한"""

    def test_clamp_keeps_position_inside_duration(self) -> None:
        self.assertEqual(clamp_end_position_ms(1000 + 500, 3000, 30.0), 1500)
        self.assertEqual(clamp_end_position_ms(1000 - 5000, 3000, 30.0), 0)
        self.assertEqual(clamp_end_position_ms(10_000, 3000, 30.0), 3000 - 33)
        self.assertEqual(clamp_end_position_ms(1000, 0, 30.0), 1000)

    def test_shift_space_is_not_a_close_key(self) -> None:
        """Shift를 누른 Space는 창을 닫는 키로 보지 않는지 검증"""
        self.assertTrue(is_close_key(Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
        self.assertTrue(is_close_key(Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.assertFalse(is_close_key(Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier))
        self.assertFalse(is_close_key(Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier))


class ShowPathAtTests(GuiTestCase):
    """전후 비교 창에서 돌아올 때 시점과 창 영역을 이어받는지"""

    def setUp(self) -> None:
        self.window = _make_window()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)

    def test_show_path_at_keeps_the_requested_time_and_geometry(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            self.window.show_path_at(path, 12.5, QRect(30, 40, 640, 360))
        # - 창 표시와 배치는 이벤트 처리를 거쳐 확정되므로 기하가 맞을 때까지 기다림
        self.assertTrue(wait_until(lambda: self.window.geometry() == QRect(30, 40, 640, 360)))
        self.assertEqual(self.window.geometry(), QRect(30, 40, 640, 360))
        self.assertEqual(self.window._playback._pending_position_ms, 12500)
        self.assertEqual(self.window.current_path, path)

    def test_show_path_at_does_not_override_the_fullscreen_geometry(self) -> None:
        """전체화면에서 돌아올 때 넘어온 창 영역으로 전체화면 크기를 덮어쓰지 않는지 검증"""
        with (
            mock.patch.object(self.window, "isFullScreen", return_value=True),
            mock.patch.object(self.window, "setGeometry") as set_geometry,
            tempfile.TemporaryDirectory() as root,
        ):
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            self.window.show_path_at(path, 5.0, QRect(30, 40, 640, 360))
        set_geometry.assert_not_called()
        self.assertEqual(self.window._playback._pending_position_ms, 5000)


    def test_loaded_media_applies_the_pending_position_once(self) -> None:
        self.window._playback._pending_position_ms = 9000
        with mock.patch.object(cast("object", self.window._player), "setPosition") as set_position:
            self.window._playback._on_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertEqual(set_position.call_args.args[0], 9000)
        self.assertIsNone(self.window._playback._pending_position_ms)

    def test_buffered_media_applies_the_pending_position_once(self) -> None:
        """로컬 파일의 BufferedMedia에서도 대기 시점을 한 번만 적용하는지 검증"""
        self.window._playback._pending_position_ms = 9000
        with mock.patch.object(cast("object", self.window._player), "setPosition") as set_position:
            self.window._playback._on_media_status_changed(QMediaPlayer.MediaStatus.BufferedMedia)
        set_position.assert_called_once_with(9000)
        self.assertIsNone(self.window._playback._pending_position_ms)

    def test_fast_load_during_show_path_at_consumes_the_pending_position(self) -> None:
        """영상을 읽는 도중 상태 신호가 와도 지정 시점으로 한 번만 옮기는지 검증"""
        original_show = self.window.show_path

        def show_then_loaded(path: str, *, auto_play: bool = True) -> None:
            original_show(path, auto_play=auto_play)
            self.window._playback._on_media_status_changed(QMediaPlayer.MediaStatus.BufferedMedia)

        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            with (
                mock.patch.object(self.window, "show_path", side_effect=show_then_loaded),
                mock.patch.object(
                    cast("object", self.window._player), "setPosition"
                ) as set_position,
            ):
                self.window.show_path_at(path, 5.0)
        self.assertEqual([args.args[0] for args in set_position.call_args_list], [5000])
        self.assertIsNone(self.window._playback._pending_position_ms)

    def test_show_path_at_saves_the_current_video_position_first(self) -> None:
        """A를 보다가 B로 넘길 때 A의 위치를 잃지 않는지 검증"""
        positions = PreviewPositionMemory()
        window = _make_window(positions=positions)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        with tempfile.TemporaryDirectory() as root:
            first = os.path.join(root, "a.mp4")
            second = os.path.join(root, "b.mp4")
            for path in (first, second):
                with open(path, "wb") as handle:
                    handle.write(b"not a real video")
            window._path = first
            player = cast("object", window._player)
            with (
                mock.patch.object(player, "position", return_value=30000),
                mock.patch.object(player, "duration", return_value=120000),
            ):
                window.show_path_at(second, 12.5)
        self.assertEqual(positions.recall(first), 30.0)
        self.assertEqual(window.current_path, second)

    def test_position_sec_reads_the_player_position(self) -> None:
        with mock.patch.object(cast("object", self.window._player), "position", return_value=2500):
            self.assertEqual(self.window.position_sec, 2.5)

    def test_compare_button_tooltip_mentions_the_toggle_shortcut(self) -> None:
        """전후 비교 버튼 툴팁에 전환 단축키 표기가 붙는지 검증"""
        self.assertIn("Shift+Space", self.window._controls.compare_button.toolTip())


class PlaybackSyncTests(GuiTestCase):
    """저장된 재생 옵션 재적용, 재생 상태 읽기, 일시중지 상태로 열기"""

    def setUp(self) -> None:
        self.window = _make_window()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)

    def test_show_path_reapplies_saved_playback_values(self) -> None:
        """창을 다시 열 때 저장된 음량, 음소거, 배속을 조작 바와 재생기에 반영하는지 검증"""
        state = UiState()
        state.preview_volume = 35
        state.preview_muted = True
        state.preview_playback_rate = 2.5
        window = VideoPreviewWindow(_playback(state), _presentation(state), PreviewPositionMemory())
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            window.show_path(path)
        self.assertEqual(window._controls.audio_state(), (35, True))
        self.assertAlmostEqual(window._player.playbackRate(), 2.5)

    def test_is_playing_reads_the_player_state(self) -> None:
        """재생 상태를 비교 창으로 넘길 수 있도록 재생기 상태를 그대로 읽는지 검증"""
        with mock.patch.object(
            cast("object", self.window._player),
            "playbackState",
            return_value=QMediaPlayer.PlaybackState.PlayingState,
        ):
            self.assertTrue(self.window.is_playing)
        with mock.patch.object(
            cast("object", self.window._player),
            "playbackState",
            return_value=QMediaPlayer.PlaybackState.PausedState,
        ):
            self.assertFalse(self.window.is_playing)

    def test_show_path_at_can_stay_paused(self) -> None:
        """일시중지 상태로 돌아올 때 재생을 시작하지 않고 시점만 맞추는지 검증"""
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            with (
                mock.patch.object(cast("object", self.window._player), "play") as play,
                mock.patch.object(cast("object", self.window._player), "pause") as pause,
            ):
                self.window.show_path_at(path, 7.5, auto_play=False)
        play.assert_not_called()
        self.assertTrue(pause.called)
        self.assertEqual(self.window._playback._pending_position_ms, 7500)


class PlaybackFailureNoticeTests(GuiTestCase):
    """재생기 오류와 무프레임 시간 초과를 미리 보기 창 안내로 보여 주는지"""

    def setUp(self) -> None:
        self.window = _make_window()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.addCleanup(release_media_sources, self.window)
        self.window.show()
        _APP.processEvents()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "clip.webm")
        with open(self.path, "wb") as handle:
            handle.write(b"not a real video")

    def test_player_error_shows_the_error_message(self) -> None:
        self.window.load_path(self.path, auto_play=False)
        self.window._playback._on_error(QMediaPlayer.Error.FormatError, "boom")
        self.assertFalse(self.window._error_label.isHidden())
        self.assertEqual(
            self.window._error_label.text(), playback_failure_message(PlaybackFailure.ERROR)
        )

    def test_no_frame_timeout_shows_the_no_frames_message(self) -> None:
        self.window.load_path(self.path, auto_play=False)
        self.window._playback.play()
        # - 미디어를 읽은 뒤부터 무프레임 감시가 시작되므로 읽기 완료 신호를 먼저 보냄
        self.window._playback._on_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        self.window._playback._watch._on_no_frame_timeout()
        self.assertFalse(self.window._error_label.isHidden())
        self.assertEqual(
            self.window._error_label.text(),
            playback_failure_message(PlaybackFailure.NO_FRAMES),
        )

    def test_loading_another_video_hides_the_previous_failure(self) -> None:
        self.window.load_path(self.path, auto_play=False)
        self.window._playback.play()
        # - 미디어를 읽은 뒤부터 무프레임 감시가 시작되므로 읽기 완료 신호를 먼저 보냄
        self.window._playback._on_media_status_changed(QMediaPlayer.MediaStatus.LoadedMedia)
        self.window._playback._watch._on_no_frame_timeout()
        self.assertFalse(self.window._error_label.isHidden())
        self.window.load_path(self.path, auto_play=False)
        self.assertTrue(self.window._error_label.isHidden())


class FrameStepTests(GuiTestCase):
    """미리 보기 1프레임 이동과 조작 바 단축키 툴팁"""

    def setUp(self) -> None:
        self.window = _make_window()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.show()
        _APP.processEvents()

    def test_step_frame_pauses_and_moves_by_one_frame(self) -> None:
        """재생 중이면 멈추고 10fps 기준 100ms만큼 옮기는지 검증"""
        player = cast("object", self.window._player)
        with (
            mock.patch.object(self.window, "_frame_rate", return_value=10.0),
            mock.patch.object(
                player, "playbackState", return_value=QMediaPlayer.PlaybackState.PlayingState
            ),
            mock.patch.object(player, "position", return_value=5000),
            mock.patch.object(player, "duration", return_value=10000),
            mock.patch.object(player, "pause") as pause,
            mock.patch.object(player, "setPosition") as set_position,
        ):
            self.window._actions.step_frame(1)
            self.window._actions.step_frame(-1)
        self.assertEqual(pause.call_count, 2)
        self.assertEqual([call.args[0] for call in set_position.call_args_list], [5100, 4900])

    def test_frame_rate_falls_back_to_metadata_then_default(self) -> None:
        self.window._video_info = None
        metadata = mock.Mock()
        metadata.value.return_value = 24.0
        player = cast("object", self.window._player)
        with mock.patch.object(player, "metaData", return_value=metadata):
            self.assertEqual(self.window._frame_rate(), 24.0)
        metadata.value.return_value = None
        with mock.patch.object(player, "metaData", return_value=metadata):
            self.assertEqual(self.window._frame_rate(), 30.0)

    def test_play_at_the_clamped_end_restarts_from_the_beginning(self) -> None:
        """표 FPS 60으로 끝 한 프레임 안쪽에 선 위치에서 재생을 누르면 처음부터 다시 트는지 검증"""
        info = PreviewVideoInfo(
            ev=make_eval(video=make_video(filename="clip.mp4", fps=60.0)),
            config=ClassifierConfig(),
            pending_tiers={},
            selected_count=0,
        )
        self.window.set_video_info(info)
        player = cast("object", self.window._player)
        parked = self.window._playback.clamp_position(9000)
        with (
            mock.patch.object(player, "duration", return_value=5000),
            mock.patch.object(player, "position", return_value=parked),
            mock.patch.object(
                player, "playbackState", return_value=QMediaPlayer.PlaybackState.PausedState
            ),
            mock.patch.object(player, "setPosition") as set_position,
            mock.patch.object(player, "play"),
        ):
            self.window._actions.toggle_playback()
        self.assertEqual(set_position.call_args.args[0], 0)

    def test_sync_shortcuts_updates_control_tooltips(self) -> None:
        """단축키 변경이 재생 버튼 툴팁에 반영되는지 검증"""
        shortcuts = dict(DEFAULT_SHORTCUTS)
        shortcuts["preview.toggle_playback"] = "X"
        self.window.sync_shortcuts(shortcuts)
        self.assertIn("[X]", self.window._controls._btn_toggle.toolTip())

    def test_hide_closes_the_open_shortcut_guide(self) -> None:
        """창을 숨길 때 열린 단축키 안내와 대기 타이머를 정리하는지 검증"""
        guide = self.window._controls.guide_button
        guide.open_guide()
        _APP.processEvents()
        self.assertTrue(guide.is_guide_open())
        self.window.hide()
        _APP.processEvents()
        self.assertFalse(guide.is_guide_open())
        self.assertFalse(guide._open_timer.isActive())
        self.assertFalse(guide._hide_timer.isActive())

    def test_guide_button_is_the_last_control(self) -> None:
        guide = self.window._controls.guide_button
        self.assertEqual(guide.accessibleName(), "단축키 안내")
        self.assertTrue(guide.isVisible())


class PreviewStageStyleTests(GuiTestCase):
    """배경 색과 영상 테두리 설정이 일반 모드 무대와 창 배경에 바로 적용되는지"""

    def _window(self, state: UiState) -> VideoPreviewWindow:
        window = VideoPreviewWindow(
            _playback(state),
            _presentation(
                state,
                get_stage_background=lambda: state.preview_background,
                get_frame_outline=lambda: state.preview_frame_outline,
            ),
            PreviewPositionMemory(),
            policy=PreviewPolicy(get_magnify_filter=lambda: state.compare_magnify_filter),
        )
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        return window

    def test_default_keeps_the_black_stage_without_outline(self) -> None:
        """기본값에서는 배경이 검정이고 점선이 그려지지 않는지 검증"""
        state = UiState()
        window = self._window(state)
        window.apply_theme(LIGHT_PALETTE)
        self.assertEqual(window._stage.background_color(), LIGHT_PALETTE.media_bg)
        self.assertFalse(window._stage._outline)
        self.assertIn(
            f"VideoPreviewWindow {{ background-color: {LIGHT_PALETTE.media_bg}; }}",
            window.styleSheet(),
        )

    def test_changing_the_setting_applies_immediately(self) -> None:
        """설정을 바꾼 뒤 새로 고치면 창 배경 규칙과 무대 색, 점선이 함께 바뀌는지 검증"""
        state = UiState()
        window = self._window(state)
        window.apply_theme(DARK_PALETTE)
        state.preview_background = "white"
        state.preview_frame_outline = True
        window.refresh_stage_style()
        self.assertEqual(window._stage.background_color(), DARK_PALETTE.media_stage_white)
        self.assertTrue(window._stage._outline)
        self.assertIn(
            f"VideoPreviewWindow {{ background-color: {DARK_PALETTE.media_stage_white}; }}",
            window.styleSheet(),
        )


    def test_apply_theme_forwards_the_stored_stage_style_to_the_compare_view(self) -> None:
        """실행 직후 테마 적용만으로 저장된 배경 색과 테두리가 비교 모드에 전달되는지 검증

        - 비교 뷰는 처음 비교 화면에 들어갈 때 기억한 값을 쓰므로 테마 적용 때 넘겨야 함
        """
        state = UiState()
        state.preview_background = "gray"
        state.preview_frame_outline = True
        window = self._window(state)
        window.apply_theme(DARK_PALETTE)
        self.assertEqual(window._modes._stage_background, "gray")
        self.assertTrue(window._modes._stage_outline)


    def test_refresh_stage_style_also_forwards_the_magnify_filter(self) -> None:
        """설정 팝업에서 바꾼 확대 표시 방식이 새로 고침 때 열린 비교 뷰 캔버스에 반영되는지 검증"""
        state = UiState()
        window = self._window(state)
        window.set_compare_extractor(_Extractor())
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            window.show_path(path)
            _APP.processEvents()
            window.show_compare_session(_compare_session(path))
            _APP.processEvents()
            view = window._modes.view
            assert view is not None
            self.assertEqual(view._canvas.magnify_filter(), "bicubic")
            state.compare_magnify_filter = "lanczos"
            window.refresh_stage_style()
            self.assertEqual(view._canvas.magnify_filter(), "lanczos")


class PreviewMagnifyFilterPanelTests(GuiTestCase):
    """설정 팝업의 확대 표시 방식 콤보가 저장값을 보여 주고 바꾼 값을 상태와 변경 신호에 반영하는지"""

    def _panel(self, state: UiState) -> tuple[PreviewSettingsPanel, list[int]]:
        panel = PreviewSettingsPanel(lambda: state, ClassifierConfig)
        self.addCleanup(panel.deleteLater)
        changes: list[int] = []
        panel.changed.connect(lambda: changes.append(1))
        return panel, changes

    def test_combo_shows_the_stored_value_and_writes_the_change(self) -> None:
        state = UiState()
        state.compare_magnify_filter = "bilinear"
        panel, changes = self._panel(state)
        combo = panel._combo_magnify
        self.assertEqual(combo.accessibleName(), "확대 표시 방식")
        self.assertEqual(
            combo.toolTip(),
            "쌍선형(Bilinear) 보간입니다. 이웃 화소를 섞어 매끈하게 키웁니다. 윤곽이 조금 흐려집니다.",
        )
        self.assertEqual(combo.currentData(), "bilinear")
        self.assertEqual(
            [combo.itemText(index) for index in range(combo.count())],
            ["픽셀 그대로", "부드럽게", "선명하게 (기본)", "가장 선명하게"],
        )
        combo.setCurrentIndex(combo.findData("lanczos"))
        self.assertEqual(state.compare_magnify_filter, "lanczos")
        self.assertEqual(len(changes), 1)
        self.assertEqual(combo.toolTip(), "란초스(Lanczos) 보간입니다. 가장 선명하게 확대합니다. 윤곽 주변에 미세한 테두리가 생길 수 있습니다.")

    def test_refresh_reads_the_state_without_emitting_change(self) -> None:
        """새로 고침이 콤보 값과 툴팁을 저장값에 맞추고 변경 신호는 내보내지 않는지 검증"""
        state = UiState()
        panel, changes = self._panel(state)
        state.compare_magnify_filter = "nearest"
        panel.refresh()
        self.assertEqual(panel._combo_magnify.currentData(), "nearest")
        self.assertEqual(
            panel._combo_magnify.toolTip(),
            "최근접(Nearest) 보간입니다. 화소를 정사각형 그대로 확대합니다. 1:1 픽셀 비교에 적합합니다.",
        )
        self.assertEqual(changes, [])


class PreviewStageShortcutTests(GuiTestCase):
    """Shift+B 배경 색 전환 단축키가 무대, 창 배경, 알림에 반영되는지"""

    def _window(self, state: UiState) -> VideoPreviewWindow:
        def cycle() -> str:
            state.preview_background = next_stage_background(state.preview_background)
            return state.preview_background

        window = VideoPreviewWindow(
            _playback(state),
            _presentation(
                state,
                get_stage_background=lambda: state.preview_background,
                get_frame_outline=lambda: state.preview_frame_outline,
                cycle_background=cycle,
            ),
            PreviewPositionMemory(),
        )
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.apply_theme(DARK_PALETTE)
        return window

    def test_shift_b_cycles_black_gray_white_and_back(self) -> None:
        """Shift+B가 배경 색을 검정, 회색, 흰색 순서로 돌리고 무대와 창 배경을 함께 바꾸는지 검증"""
        state = UiState()
        window = self._window(state)
        for key, token in (
            ("gray", DARK_PALETTE.media_stage_gray),
            ("white", DARK_PALETTE.media_stage_white),
            ("black", DARK_PALETTE.media_bg),
        ):
            _press(window, Qt.Key.Key_B, Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(state.preview_background, key)
            self.assertEqual(window._stage.background_color(), token)
            self.assertIn(
                f"VideoPreviewWindow {{ background-color: {token}; }}",
                window.styleSheet(),
            )

    def test_shift_b_shows_the_new_background_in_the_notice(self) -> None:
        """배경 색 전환이 바뀐 색 이름을 토스트로 알리는지 검증"""
        state = UiState()
        window = self._window(state)
        window.show()
        _APP.processEvents()
        window.show_notice = mock.Mock()
        _press(window, Qt.Key.Key_B, Qt.KeyboardModifier.ShiftModifier)
        window.show_notice.assert_called_once_with("배경 색: 회색", duration_ms=1200)


class PreviewWindowThemeTests(GuiTestCase):
    """독립 창이 된 미리 보기 창이 앱 테마 QSS를 직접 받는지"""

    def setUp(self) -> None:
        self.window = _make_window()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)

    def test_independent_window_applies_the_control_bar_and_background_qss(self) -> None:
        """조작 바 어두운 배경과 창 배경, 슬라이더, 배속 메뉴 규칙이 테마별로 적용되는지 검증"""
        self.window.apply_theme(LIGHT_PALETTE)
        light_sheet = self.window.styleSheet()
        self.assertIn(f"QWidget#PreviewControlBar {{\n    background-color: {LIGHT_PALETTE.media_bg};", light_sheet)
        self.assertIn(f"VideoPreviewWindow {{ background-color: {LIGHT_PALETTE.media_bg}; }}", light_sheet)
        self.assertIn("QSlider#PreviewPositionSlider::groove:horizontal", light_sheet)
        self.assertIn("QToolButton#PreviewRateButton::menu-indicator", light_sheet)
        self.assertIn(LIGHT_PALETTE.bg_input, light_sheet)

        self.window.apply_theme(DARK_PALETTE)
        dark_sheet = self.window.styleSheet()
        self.assertIn(f"VideoPreviewWindow {{ background-color: {DARK_PALETTE.media_bg}; }}", dark_sheet)
        self.assertIn(DARK_PALETTE.bg_base, dark_sheet)
        self.assertNotIn(LIGHT_PALETTE.bg_base, dark_sheet)

    def test_theme_signal_updates_the_independent_window(self) -> None:
        """테마 변경 신호를 받아 스타일시트를 다시 적용하는지 검증"""
        ThemeManager().theme_changed.emit(DARK_PALETTE)
        self.assertIn(DARK_PALETTE.bg_base, self.window.styleSheet())
        self.assertIn("QWidget#PreviewControlBar", self.window.styleSheet())

    def test_toast_frame_uses_the_dark_hud_tokens(self) -> None:
        """단축키 알림 배경이 정보 표시보다 진한 HUD 토큰과 테두리를 쓰는지 검증"""
        for palette in (LIGHT_PALETTE, DARK_PALETTE):
            sheet = build_preview_qss(palette)
            block = sheet.split("QFrame#PreviewToastFrame {", 1)[1].split("}", 1)[0]
            self.assertIn(f"background-color: {palette.media_hud_bg};", block)
            self.assertIn(f"border: 1px solid {palette.media_track};", block)
            overlay = sheet.split("QFrame#PreviewInfoOverlayFrame {", 1)[1].split("}", 1)[0]
            self.assertIn(f"background-color: {palette.media_overlay_bg};", overlay)


class PreviewWindowStackingTests(GuiTestCase):
    """미리 보기 창과 그 위에 겹치는 오버레이, 설정 팝업이 OS 전역 최상위 플래그를 쓰지 않는지"""

    def setUp(self) -> None:
        self.window = _make_window()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)

    def test_window_and_overlays_do_not_use_the_global_stays_on_top_flag(self) -> None:
        """미리 보기 창과 정보/토스트 도구 창이 WindowStaysOnTopHint 없이 만들어지는지 검증"""
        flags = self.window.windowFlags()
        self.assertEqual(flags & Qt.WindowType.WindowType_Mask, Qt.WindowType.Window)
        self.assertFalse(flags & Qt.WindowType.WindowStaysOnTopHint)
        overlays = [*self.window.findChildren(PreviewInfoOverlay), *self.window.findChildren(PreviewToast)]
        self.assertEqual(len(overlays), 2)
        for overlay in overlays:
            overlay_flags = overlay.windowFlags()
            self.assertFalse(overlay_flags & Qt.WindowType.WindowStaysOnTopHint)
            self.assertTrue(overlay_flags & Qt.WindowType.WindowDoesNotAcceptFocus)
            self.assertTrue(overlay_flags & Qt.WindowType.Tool)

    def test_settings_popup_does_not_inherit_a_global_stays_on_top_flag(self) -> None:
        """미리 보기 창을 부모로 여는 설정 팝업이 전역 최상위 플래그를 받지 않는지 검증"""
        popup = PreviewSettingsPopup(PreviewSettingsPanel(lambda: UiState(), ClassifierConfig), self.window)
        self.addCleanup(popup.deleteLater)
        self.assertFalse(popup.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(popup.windowFlags() & Qt.WindowType.Tool)

    def test_compare_button_uses_the_transparent_tool_button_rule(self) -> None:
        """전후 비교 버튼에 투명 배경 도구 버튼 규칙이 있어 네이티브 회색 바탕이 깔리지 않는지 검증"""
        sheet = build_preview_qss(LIGHT_PALETTE)
        self.assertIn("QToolButton#PreviewCompareButton,", sheet)
        compare_rule = sheet.split("QToolButton#PreviewSettingsButton,", 1)[1].split("}", 1)[0]
        self.assertIn("background-color: transparent;", compare_rule)
        self.assertIn("border: none;", compare_rule)
        self.assertIn("QToolButton#PreviewCompareButton:hover", sheet)
        self.assertIn("QToolButton#PreviewCompareButton:pressed", sheet)
        self.assertIn("QToolButton#PreviewCompareButton", self.window.styleSheet())


class PinToggleTests(GuiTestCase):
    """항상 위에 표시 핀 전환: 재생 유지, 정보 표시 플래그 동기화, 상태 저장"""

    def _window(self, on_pinned: list[bool]) -> VideoPreviewWindow:
        state = UiState()
        window = VideoPreviewWindow(
            _playback(state),
            _presentation(state, on_always_on_top_changed=on_pinned.append),
            PreviewPositionMemory(),
        )
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        return window

    def _pin_button(self, window: VideoPreviewWindow) -> QToolButton:
        button = window.findChild(QToolButton, "PreviewPinButton")
        assert button is not None
        return button

    def test_default_pin_has_no_global_stays_on_top_flag(self) -> None:
        """기본 핀 켜짐이어도 OS 전역 최상위 플래그 없이 만들어지는지 검증"""
        window = self._window([])
        self.assertFalse(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertEqual(self._pin_button(window).accessibleName(), "항상 위에 표시 해제")

    def test_unpin_keeps_playback_and_the_session(self) -> None:
        """핀을 끌 때 창을 다시 만들지 않아 재생과 파일 핸들이 그대로인지 검증"""
        window = self._window([])
        window.show()
        _APP.processEvents()
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            window.show_path(path)
            self.assertIsNotNone(window._playback.source_file)
            with (
                mock.patch.object(cast("object", window._player), "stop") as stop,
                mock.patch.object(cast("object", window._player), "setSource") as set_source,
                mock.patch.object(
                    cast("object", window._player), "playbackState",
                    return_value=QMediaPlayer.PlaybackState.PlayingState,
                ),
            ):
                self._pin_button(window).click()
                _APP.processEvents()
            stop.assert_not_called()
            set_source.assert_not_called()
            self.assertIsNotNone(window._playback.source_file)
            self.assertEqual(window.current_path, path)
            self.assertFalse(
                window._info._overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
            )
            self.assertFalse(window._info._toast.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
            self.assertEqual(self._pin_button(window).accessibleName(), "항상 위에 표시")
            toast = window.findChild(QLabel, "PreviewToast")
            assert toast is not None
            self.assertEqual(toast.text(), "항상 위에 표시 해제")
            window.hide()

    def test_unpinned_state_is_used_when_the_window_is_created(self) -> None:
        """저장된 핀 값을 읽어 처음부터 전역 최상위 플래그 없이 만들고 핀 버튼 표시를 맞추는지 검증"""
        state = UiState()
        state.preview_always_on_top = False
        window = VideoPreviewWindow(_playback(state), _presentation(state), PreviewPositionMemory())
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        self.assertFalse(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertEqual(self._pin_button(window).accessibleName(), "항상 위에 표시")
        self.assertEqual(
            self._pin_button(window).toolTip(),
            "미리 보기 창을 앱의 다른 창보다 위에 고정합니다.",
        )

    def test_set_owner_keeps_the_session_and_geometry(self) -> None:
        """소유자를 바꿔도 보던 영상과 창 위치가 그대로 남는지 검증"""
        window = self._window([])
        owner = QWidget()
        self.addCleanup(owner.deleteLater)
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            window.show()
            window.show_path(path)
            _APP.processEvents()
            window.move(35, 45)
            window.resize(700, 400)
            # - 창 배치는 이벤트 처리를 거쳐 확정되므로 기준 기하를 그때 읽음
            self.assertTrue(wait_until(lambda: window.width() == 700 and window.height() == 400))
            geometry = window.geometry()
            window.set_owner(owner)
            _APP.processEvents()
            self.assertIs(window.parentWidget(), owner)
            self.assertEqual(window.current_path, path)
            self.assertEqual(window.geometry(), geometry)
            window.set_owner(None)
            _APP.processEvents()
            self.assertIsNone(window.parentWidget())
            self.assertEqual(window.current_path, path)
            self.assertEqual(window.geometry(), geometry)
            window.hide()

    def test_set_owner_switches_between_two_owner_windows(self) -> None:
        """소유자를 메인 창에서 다른 창으로, 다시 메인 창으로 바꿔도 매번 반영되는지 검증"""
        window = self._window([])
        first = QWidget()
        second = QWidget()
        self.addCleanup(first.deleteLater)
        self.addCleanup(second.deleteLater)
        window.show()
        _APP.processEvents()
        window.set_owner(first)
        _APP.processEvents()
        self.assertIs(window.parentWidget(), first)
        window.set_owner(second)
        _APP.processEvents()
        self.assertIs(window.parentWidget(), second)
        window.set_owner(first)
        _APP.processEvents()
        self.assertIs(window.parentWidget(), first)
        window.hide()
        _APP.processEvents()

    def test_hiding_the_preview_raises_the_owner(self) -> None:
        """미리 보기를 숨기면 소유 창을 다시 앞으로 올려 뒤 창이 가려지지 않게 하는지 검증"""
        window = self._window([])
        owner = QWidget()
        self.addCleanup(owner.deleteLater)
        owner.show()
        window.set_owner(owner)
        window.show()
        _APP.processEvents()
        with mock.patch.object(owner, "raise_") as raise_owner:
            window.hide()
            _APP.processEvents()
        raise_owner.assert_called_once()

    def test_set_owner_restores_fullscreen(self) -> None:
        """전체화면이던 창의 소유자를 바꿔도 전체화면을 유지하는지 검증"""
        window = self._window([])
        owner = QWidget()
        self.addCleanup(owner.deleteLater)
        window.showFullScreen()
        _APP.processEvents()
        self.assertTrue(window.isFullScreen())
        window.set_owner(owner)
        _APP.processEvents()
        self.assertTrue(window.isFullScreen())
        window.showNormal()
        window.hide()

    def test_raise_owner_skips_hidden_and_minimized_owners(self) -> None:
        """숨았거나 최소화한 소유 창은 미리 보기를 닫아도 다시 앞으로 올리지 않는지 검증"""
        window = self._window([])
        owner = QWidget(None, Qt.WindowType.Window)
        self.addCleanup(owner.deleteLater)
        window.set_owner(owner)
        window.show()
        _APP.processEvents()
        with (
            mock.patch.object(owner, "isVisible", return_value=False),
            mock.patch.object(owner, "raise_") as raise_hidden,
        ):
            window._raise_owner()
        raise_hidden.assert_not_called()
        with (
            mock.patch.object(owner, "isVisible", return_value=True),
            mock.patch.object(owner, "isMinimized", return_value=True),
            mock.patch.object(owner, "raise_") as raise_minimized,
        ):
            window._raise_owner()
        raise_minimized.assert_not_called()
        with (
            mock.patch.object(owner, "isVisible", return_value=True),
            mock.patch.object(owner, "isMinimized", return_value=False),
            mock.patch.object(owner, "raise_") as raise_visible,
        ):
            window._raise_owner()
        raise_visible.assert_called_once()
        window.hide()

    def test_raise_owner_does_nothing_without_an_owner(self) -> None:
        """소유자가 없거나 이미 지워졌으면 미리 보기를 닫아도 아무 창도 올리지 않는지 검증"""
        window = self._window([])
        window.show()
        _APP.processEvents()
        window._raise_owner()
        owner = QWidget(None, Qt.WindowType.Window)
        window.set_owner(owner)
        window._owner.forget()
        owner.deleteLater()
        window._raise_owner()
        self.assertIsNone(window._owner.owner)
        window.hide()

    def test_suppressed_owner_raise_keeps_a_hidden_owner(self) -> None:
        """앱 종료 정리처럼 올리기를 끈 동안에는 보이는 소유 창도 올리지 않는지 검증"""
        window = self._window([])
        owner = QWidget(None, Qt.WindowType.Window)
        self.addCleanup(owner.deleteLater)
        owner.show()
        window.set_owner(owner)
        window.show()
        _APP.processEvents()
        with mock.patch.object(owner, "raise_") as raise_owner:
            window.set_owner_raise_suppressed(True)
            window.hide()
            window.set_owner_raise_suppressed(False)
        raise_owner.assert_not_called()

    def test_hide_without_owner_raise_keeps_the_hidden_owner_in_place(self) -> None:
        """표에서 닫을 때 쓰는 숨김은 소유 창을 올리지 않고, 다음 숨김은 다시 올리는지 검증"""
        window = self._window([])
        owner = QWidget(None, Qt.WindowType.Window)
        self.addCleanup(owner.deleteLater)
        owner.show()
        window.set_owner(owner)
        window.show()
        _APP.processEvents()
        with mock.patch.object(owner, "raise_") as raise_owner:
            window.hide_without_owner_raise()
            _APP.processEvents()
        raise_owner.assert_not_called()
        window.show()
        _APP.processEvents()
        with mock.patch.object(owner, "raise_") as raise_owner:
            window.hide()
            _APP.processEvents()
        raise_owner.assert_called_once()

    def test_deleted_owner_keeps_the_preview_window_alive(self) -> None:
        """소유 창이 지워져도 미리 보기 창이 함께 지워지지 않고 화면에 남는지 검증"""
        window = self._window([])
        owner = QWidget(None, Qt.WindowType.Window)
        window.set_owner(owner)
        window.show()
        _APP.processEvents()
        self.assertIs(window.parentWidget(), owner)
        owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        _APP.processEvents()
        self.assertFalse(sip.isdeleted(window))
        self.assertTrue(window.isVisible())
        self.assertIsNone(window.parentWidget())
        window.hide()

    def test_set_owner_ignores_a_deleted_window(self) -> None:
        """이미 지워진 창을 소유자로 넘기면 부모를 바꾸지 않고 독립 창으로 두는지 검증"""
        window = self._window([])
        owner = QWidget(None, Qt.WindowType.Window)
        owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertTrue(sip.isdeleted(owner))
        window.show()
        _APP.processEvents()
        window.set_owner(owner)
        self.assertIsNone(window.parentWidget())
        self.assertIsNone(window._owner.owner)
        window.hide()

    def test_minimize_hide_pauses_only_and_keeps_the_session(self) -> None:
        """최소화로 숨겨질 때는 재생만 멈추고 경로와 비교 세션을 해제하지 않는지 검증"""
        window = self._window([])
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            window.show_path(path)
            with (
                mock.patch.object(window, "isMinimized", return_value=True),
                mock.patch.object(window._playback, "pause") as pause,
                mock.patch.object(window._modes, "pause") as modes_pause,
            ):
                window.hideEvent(None)
            pause.assert_called_once()
            modes_pause.assert_called_once()
            self.assertEqual(window.current_path, path)
            self.assertTrue(window._key_filter_installed)
            window.hide()

    def test_pin_change_is_reported_for_saving(self) -> None:
        window = self._window([])
        saved: list[bool] = []
        window._on_always_on_top_changed = saved.append
        self._pin_button(window).click()
        self.assertEqual(saved, [False])
        self._pin_button(window).click()
        self.assertEqual(saved, [False, True])

    def test_pin_toggle_keeps_the_visible_info_and_toast(self) -> None:
        """표시 중이던 정보 표시와 토스트가 핀 전환 뒤에도 숨지 않고 남는지 검증"""
        state = UiState()
        state.preview_info.mode = INFO_MODE_SUMMARY
        window = VideoPreviewWindow(_playback(state), _presentation(state), PreviewPositionMemory())
        self.addCleanup(window.deleteLater)
        window.show()
        _APP.processEvents()
        overlay = window._info._overlay
        toast = window._info._toast
        self.assertTrue(overlay.isVisible())
        toast.show_message("테스트")
        _APP.processEvents()
        window._apply_always_on_top(False)
        _APP.processEvents()
        self.assertTrue(overlay.isVisible())
        self.assertTrue(toast.isVisible())
        self.assertFalse(overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertFalse(toast.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        window.hide()


class FullscreenRestoreTests(GuiTestCase):
    """저장된 전체화면 상태로 다시 표시할 때 하단 바 아이콘을 맞추는지"""

    def test_show_path_updates_the_fullscreen_icon_after_restoring(self) -> None:
        """전체화면으로 복원한 직후 전체화면 해제 아이콘과 이름으로 바뀌는지 검증"""
        state = UiState()
        state.preview_fullscreen = True
        window = VideoPreviewWindow(_playback(state), _presentation(state), PreviewPositionMemory())
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        button = window.findChild(QToolButton, "PreviewFullscreenButton")
        assert button is not None
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            with (
                mock.patch.object(window, "showFullScreen"),
                mock.patch.object(window, "isFullScreen", return_value=True),
            ):
                window.show_path(path)
        self.assertEqual(button.accessibleName(), "전체화면 해제")

    def test_leaving_fullscreen_restores_the_size_it_had_before(self) -> None:
        """창 모드 크기를 Qt가 잃어도 전체화면을 끄면 들어가기 전 자리와 크기로 돌아감"""
        state = UiState()
        window = VideoPreviewWindow(_playback(state), _presentation(state), PreviewPositionMemory())
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.show()
        window.setGeometry(40, 50, 720, 480)
        QApplication.processEvents()
        before = window.geometry()
        window._toggle_fullscreen()
        # - 전체화면 중 창이 새로 만들어지면 창 모드 크기가 화면 크기로 바뀌는 상황을 만듦
        window.showNormal()
        window.setGeometry(0, 0, 790, 560)
        window.showFullScreen()
        window._toggle_fullscreen()
        self.assertEqual(window.geometry(), before)

    def test_leaving_fullscreen_after_maximized_restores_maximized(self) -> None:
        """최대화 상태에서 전체화면에 들어갔다 나오면 최대화로 돌아간 뒤 해제 시 이전 자리와 크기를 찾음"""
        state = UiState()
        window = VideoPreviewWindow(_playback(state), _presentation(state), PreviewPositionMemory())
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.show()
        window.setGeometry(40, 50, 720, 480)
        QApplication.processEvents()
        before = window.geometry()
        with mock.patch.object(window, "isMaximized", return_value=True):
            window._toggle_fullscreen()
        self.assertTrue(window.isFullScreen())
        # - 전체화면 중 창이 새로 만들어지면 창 모드 크기가 화면 크기로 바뀌는 상황을 만듦
        window.showNormal()
        window.setGeometry(0, 0, 790, 560)
        window.showFullScreen()
        maximized_calls: list[None] = []
        real_show_maximized = window.showMaximized

        def show_maximized() -> None:
            maximized_calls.append(None)
            real_show_maximized()

        with mock.patch.object(window, "showMaximized", side_effect=show_maximized):
            window._toggle_fullscreen()
        self.assertFalse(window.isFullScreen())
        self.assertEqual(maximized_calls, [None])
        self.assertTrue(window.isMaximized())
        window.showNormal()
        QApplication.processEvents()
        self.assertEqual(window.geometry(), before)

    def test_direct_fullscreen_start_leaves_to_a_valid_default_size(self) -> None:
        """전체화면으로 바로 시작한 창은 위치를 강제하지 않고 기본 일반 크기로 돌아감"""
        state = UiState()
        state.preview_fullscreen = True
        window = VideoPreviewWindow(_playback(state), _presentation(state), PreviewPositionMemory())
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            window.show_path(path, auto_play=False)
        self.assertTrue(window.isFullScreen())
        self.assertFalse(window._windowed_geometry.isValid())
        with (
            mock.patch.object(window, "setGeometry") as set_geometry,
            mock.patch.object(window, "move") as move,
            mock.patch.object(window, "resize", wraps=window.resize) as resize,
        ):
            window._toggle_fullscreen()
        self.assertFalse(window.isFullScreen())
        self.assertFalse(window._windowed_geometry.isValid())
        set_geometry.assert_not_called()
        move.assert_not_called()
        resize.assert_called_once_with(PREVIEW_WINDOW_WIDTH, PREVIEW_WINDOW_HEIGHT)
        geometry = window.geometry()
        self.assertTrue(geometry.isValid())
        self.assertGreater(geometry.width(), 0)
        self.assertGreater(geometry.height(), 0)

    def test_toggling_fullscreen_keeps_a_preexisting_flag(self) -> None:
        """전체화면 전환 중 다른 경로가 켜 둔 전환 플래그를 끝난 뒤에도 유지하는지 검증"""
        state = UiState()
        window = VideoPreviewWindow(_playback(state), _presentation(state), PreviewPositionMemory())
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window._set_toggling_window_flag(True)
        with (
            mock.patch("src.gui.preview.video_preview_window.preview_modes.toggle_fullscreen"),
            mock.patch.object(window, "show_notice"),
        ):
            window._toggle_fullscreen()
        self.assertTrue(window._toggling_window_flag)


class CollapsedCompareControlsTests(GuiTestCase):
    """전후 비교를 접어 둔 동안만 하단 재생 바를 겹쳐 띄우는지"""

    def test_surface_signal_floats_and_docks_the_control_bar(self) -> None:
        """비교 쪽이 영상 위젯을 알리면 겹치고 None이면 다시 붙임"""
        window = _make_window()
        self.addCleanup(window.deleteLater)
        surface = QWidget(window)
        window._modes.controls_surface_changed.emit(surface)
        self.assertTrue(window._controls_dock.floating)
        window._modes.controls_surface_changed.emit(None)
        self.assertFalse(window._controls_dock.floating)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class _Extractor:
    """비교 뷰가 쓰는 프레임 추출기 대역"""

    def __init__(self) -> None:
        self.released: int = 0

    def extract_pair(
        self,
        original: "FrameSource",
        compared: "FrameSource",
        *,
        time_sec: float,
        frame_width: int,
        frame_height: int,
        cancel_event: threading.Event,
    ) -> ExtractedFrames:
        del original, compared, time_sec, frame_width, frame_height, cancel_event
        return ExtractedFrames(original_bytes=b"", compared_bytes=b"")

    def release_decoders(self) -> None:
        self.released += 1


def _compare_session(path: str) -> CompareSession:
    plan = ComparePlan(
        original=FrameSource(key="원본", path=path, label="원본"),
        targets=(),
        default_key=None,
        reason="비교할 대상이 없습니다.",
    )
    return CompareSession(
        plan=plan, duration_sec=100.0, fps=30.0, filename="clip.mp4", position_sec=12.5,
        source_path=path,
    )


def _compare_session_with_target(path: str) -> CompareSession:
    """비교 대상 드롭다운이 활성인 세션, 대상 버튼이 포커스를 받을 수 있는 상태"""
    plan = ComparePlan(
        original=FrameSource(key="원본", path=path, label="원본"),
        targets=(FrameSource(key="result", path=path, label="인코딩 결과"),),
        default_key="result",
    )
    return CompareSession(
        plan=plan, duration_sec=100.0, fps=30.0, filename="clip.mp4", position_sec=12.5,
        source_path=path,
    )


class SingleWindowCompareTests(GuiTestCase):
    """같은 창 안에서 일반 미리 보기와 전후 비교 모드를 오가는지"""

    def setUp(self) -> None:
        self.window = _make_window()
        self.addCleanup(self.window.deleteLater)
        self.window.set_compare_extractor(_Extractor())
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "clip.mp4")
        with open(self.path, "wb") as handle:
            handle.write(b"not a real video")
        self.window.show_path(self.path)
        _APP.processEvents()

    def test_compare_session_uses_the_same_window_and_page(self) -> None:
        window = self.window
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        self.assertIs(window._stack.currentWidget(), window._compare_page)
        self.assertTrue(window.compare_mode)
        self.assertTrue(window._controls.compare_button.isChecked())
        self.assertIn("일반 미리 보기로 돌아갑니다.", window._controls.compare_button.toolTip())
        self.assertFalse(window._info._overlay.isVisible())
        view = window._modes.view
        assert view is not None
        self.assertEqual(view.source_path, self.path)

    def test_leaving_compare_keeps_the_same_window_and_the_time(self) -> None:
        window = self.window
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        window.leave_compare()
        _APP.processEvents()
        self.assertIs(window._stack.currentWidget(), window._normal_page)
        self.assertFalse(window.compare_mode)
        self.assertFalse(window._controls.compare_button.isChecked())
        self.assertIn(
            "현재 재생 시점으로 전후 비교 창으로 전환합니다.",
            window._controls.compare_button.toolTip(),
        )
        self.assertEqual(window.current_path, self.path)
        self.assertEqual(window._playback._pending_position_ms, 12500)

    def test_shift_space_toggles_within_the_same_window(self) -> None:
        """Shift+Space가 창을 숨기지 않고 같은 창 안에서 비교 모드로 바꾸는지 검증"""
        window = self.window
        requests: list[tuple[str, float]] = []
        window.compare_requested.connect(lambda path, pos: requests.append((path, pos)))
        _press(self.window, Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(requests, [(self.path, window.position_sec)])
        self.assertTrue(window.isVisible())

    def test_shift_space_switches_out_even_when_the_target_button_has_focus(self) -> None:
        """비교 대상 드롭다운 버튼에 포커스가 있어도 Shift+Space는 메뉴를 열지 않고 미리 보기로 돌아감

        - 버튼은 Space를 클릭으로 처리하므로 포커스를 준 채로 눌러도 창 필터가 먼저 전환을 처리해야 함
        """
        window = self.window
        window.show_compare_session(_compare_session_with_target(self.path))
        _APP.processEvents()
        view = window._modes.view
        assert view is not None
        target = view._top.target_button
        # - 실제 코드는 이 버튼을 NoFocus로 두지만, 포커스를 받았을 때 Space를 클릭으로 삼키지 않는지 확인하려고 테스트에서만 포커스를 줌
        target.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        window.activateWindow()
        self.assertTrue(activate_and_focus(target))
        self.assertTrue(target.hasFocus())
        with mock.patch.object(window, "isActiveWindow", return_value=True):
            QApplication.sendEvent(
                target,
                QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier),
            )
        release_modifier_keys()
        self.assertFalse(window.compare_mode)
        self.assertFalse(view._top.target_menu.isVisible())
        self.assertIs(window._stack.currentWidget(), window._normal_page)

    def test_leaving_compare_by_opening_another_video_saves_the_compare_position(self) -> None:
        """비교 모드에서 다른 영상을 열 때 비교 뷰 시점을 잃지 않는지 검증"""
        window = self.window
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        with tempfile.TemporaryDirectory() as root:
            other = os.path.join(root, "other.mp4")
            with open(other, "wb") as handle:
                handle.write(b"not a real video")
            window.show_path(other)
        self.assertEqual(window.current_path, other)
        self.assertEqual(window._positions.recall(self.path), 12.5)

    def test_compare_notice_uses_the_single_shared_toast(self) -> None:
        window = self.window
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        with mock.patch.object(window, "isActiveWindow", return_value=True):
            event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_2, Qt.KeyboardModifier.NoModifier)
            handled = window.eventFilter(window, event)
        self.assertTrue(handled)
        toasts = window.findChildren(PreviewToast)
        self.assertEqual(len(toasts), 1)
        label = window.findChild(QLabel, "PreviewToast")
        assert label is not None
        self.assertEqual(label.text(), "즉시 전환 모드")

    def test_compare_report_sync_only_applies_in_compare_mode(self) -> None:
        """표 판정 결과 동기화가 비교 모드에서만 비교 뷰 상태를 다시 맞추는지 검증"""
        window = self.window
        report = mock.Mock()
        with mock.patch.object(window._modes, "sync_compare_report") as sync:
            window.sync_compare_report(report)
        sync.assert_not_called()
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        view = window._modes.view
        assert view is not None
        evaluation = make_eval(make_video(filename="clip.mp4"))
        window.sync_compare_report(make_report([evaluation]))
        self.assertEqual(view._top.output_button.value_label.text(), "자동")

    def test_compare_mode_forwards_unhandled_keys_to_the_main_window(self) -> None:
        """비교 뷰가 쓰지 않는 전역 키가 메인 창 명령으로 넘어가는지 검증"""
        window = self.window
        forwarded: list[str] = []
        window._forward_key = lambda text: forwarded.append(text) or True
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        with mock.patch.object(window, "isActiveWindow", return_value=True):
            event = QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier
            )
            self.assertTrue(window.eventFilter(window, event))
        self.assertEqual(forwarded, ["Ctrl+Z"])

    def test_compare_mode_does_not_forward_keys_the_view_handles(self) -> None:
        window = self.window
        forwarded: list[str] = []
        window._forward_key = lambda text: forwarded.append(text) or True
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        with mock.patch.object(window, "isActiveWindow", return_value=True):
            event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_2, Qt.KeyboardModifier.NoModifier)
            self.assertTrue(window.eventFilter(window, event))
        self.assertEqual(forwarded, [])

    def test_compare_mode_seek_keys_use_the_interval_and_large_multiple(self) -> None:
        """비교 모드에서도 같은 구간 이동 키가 간격과 큰 이동 배수로 시점을 옮기는지 검증"""
        window = self.window
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        toast = window.findChild(QLabel, "PreviewToast")
        assert toast is not None
        _press(window, Qt.Key.Key_Right)
        self.assertAlmostEqual(window._modes.position_sec, 17.5)
        self.assertEqual(toast.text(), "구간 이동 +5초")
        _press(window, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        self.assertAlmostEqual(window._modes.position_sec, 47.5)
        self.assertEqual(toast.text(), "구간 이동 +30초")
        _press(window, Qt.Key.Key_Left)
        self.assertAlmostEqual(window._modes.position_sec, 42.5)
        self.assertEqual(toast.text(), "구간 이동 -5초")
        _press(window, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        self.assertAlmostEqual(window._modes.position_sec, 12.5)
        self.assertEqual(toast.text(), "구간 이동 -30초")

    def test_compare_mode_frame_keys_step_one_frame_and_rate_stops_at_the_bounds(self) -> None:
        """비교 모드의 프레임 이동 방향과 배속 경계가 일반 모드와 같은 값을 쓰는지 검증"""
        window = self.window
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        view = window._modes.view
        assert view is not None
        toast = window.findChild(QLabel, "PreviewToast")
        assert toast is not None
        _press(window, Qt.Key.Key_Period)
        self.assertAlmostEqual(view.position_sec, 12.5 + 1 / 30.0, places=4)
        self.assertEqual(toast.text(), "다음 프레임")
        _press(window, Qt.Key.Key_Comma)
        self.assertAlmostEqual(view.position_sec, 12.5, places=4)
        self.assertEqual(toast.text(), "이전 프레임")
        view.set_playback_rate(8.0)
        _press(window, Qt.Key.Key_BracketRight)
        self.assertEqual(view._engine.rate(), 8.0)
        _press(window, Qt.Key.Key_BracketLeft)
        self.assertEqual(view._engine.rate(), 7.5)

    def test_compare_mode_escape_leaves_fullscreen_before_closing(self) -> None:
        """비교 모드 Esc가 전체화면을 먼저 풀고, 그 다음 눌림에서 창을 닫는지 검증"""
        window = self.window
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        _press(window, Qt.Key.Key_F)
        self.assertTrue(window.isFullScreen())
        _press(window, Qt.Key.Key_Escape)
        _APP.processEvents()
        self.assertTrue(window.isVisible())
        self.assertFalse(window.isFullScreen())
        self.assertTrue(window.compare_mode)
        _press(window, Qt.Key.Key_Escape)
        _APP.processEvents()
        self.assertFalse(window.isVisible())

    def test_key_press_event_forwards_compare_keys_the_view_ignores(self) -> None:
        """앱 필터를 거치지 않은 키 사건도 비교 모드에서 메인 창 명령으로 넘기는지 검증"""
        window = self.window
        forwarded: list[str] = []
        window._forward_key = lambda text: forwarded.append(text) or True
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        window.keyPressEvent(
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        )
        self.assertEqual(forwarded, ["Ctrl+Y"])

    def test_compare_mode_keeps_the_pin_and_fullscreen_buttons(self) -> None:
        window = self.window
        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        _press(window, Qt.Key.Key_F)
        self.assertTrue(window._controls.findChild(QToolButton, "PreviewFullscreenButton") is not None)
        pin = window._controls.findChild(QToolButton, "PreviewPinButton")
        assert pin is not None
        self.assertTrue(pin.isEnabled())
        window._apply_always_on_top(False)
        self.assertFalse(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(window.compare_mode)

    def test_control_bar_seek_frame_step_and_compare_rate_sync(self) -> None:
        """하단 바 위치 이동, 한 프레임 이동, 비교 뷰 배속 변경이 현재 모드에 맞게 전달되는지 검증"""
        window = self.window
        with mock.patch.object(window._player, "setPosition") as set_pos:
            window._controls.seek_requested.emit(4200)
            set_pos.assert_called_once_with(4200)
        with mock.patch.object(window._actions, "step_frame") as step_normal:
            window._controls.frame_step_requested.emit(1)
            step_normal.assert_called_once_with(1)

        window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        view = window._modes.view
        assert view is not None
        with mock.patch.object(view, "set_time") as set_time:
            window._controls.seek_requested.emit(7500)
            set_time.assert_called_once_with(7.5, immediate=True)
        with mock.patch.object(view, "step_frame") as step_compare:
            window._controls.frame_step_requested.emit(-1)
            step_compare.assert_called_once_with(-1)
        window._modes.rate_changed.emit(1.5)
        self.assertEqual(window._controls._playback_rate, 1.5)
        self.assertEqual(window._controls._rate_menu.current_value(), 1.5)


class MinimizeLifecycleTests(GuiTestCase):
    """최소화 상태에서 명시적으로 숨길 때의 정리와, 다시 열 때 최소화를 푸는지"""

    def setUp(self) -> None:
        self.window = _make_window()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "clip.mp4")
        with open(self.path, "wb") as handle:
            handle.write(b"not a real video")

    def _show_minimized(self) -> None:
        """영상을 보여 준 뒤 실제 최소화 사건까지 처리"""
        self.window.show_path(self.path)
        _APP.processEvents()
        self.window.showMinimized()
        _APP.processEvents()
        self.assertTrue(self.window.isMinimized())

    def test_minimize_then_hide_runs_the_full_cleanup(self) -> None:
        """최소화 뒤 명시적으로 숨기면 재생과 비교를 멈추고 경로와 키 필터를 정리하는지 검증"""
        self._show_minimized()
        self.assertEqual(self.window.current_path, self.path)
        self.assertTrue(self.window._key_filter_installed)
        with (
            mock.patch.object(self.window._playback, "stop") as stop,
            mock.patch.object(self.window._modes, "stop") as modes_stop,
        ):
            self.window.hide()
            _APP.processEvents()
        stop.assert_called_once()
        modes_stop.assert_called_once()
        self.assertEqual(self.window.current_path, "")
        self.assertFalse(self.window._key_filter_installed)

    def test_minimize_alone_pauses_and_keeps_the_session(self) -> None:
        """최소화만 하면 재생만 멈추고 경로, 키 필터, 재생 세션은 남기는지 검증"""
        self.window.show_path(self.path)
        _APP.processEvents()
        with (
            mock.patch.object(self.window._playback, "pause") as pause,
            mock.patch.object(self.window._modes, "pause") as modes_pause,
            mock.patch.object(self.window._playback, "stop") as stop,
        ):
            self.window.showMinimized()
            _APP.processEvents()
        pause.assert_called_once()
        modes_pause.assert_called_once()
        stop.assert_not_called()
        self.assertEqual(self.window.current_path, self.path)
        self.assertTrue(self.window._key_filter_installed)

    def test_show_path_restores_a_minimized_window(self) -> None:
        """최소화한 창을 숨긴 뒤 다시 열면 최소화가 풀린 보통 창으로 보이는지 검증"""
        self._show_minimized()
        self.window.hide()
        _APP.processEvents()
        self.window.show_path(self.path)
        _APP.processEvents()
        self.assertFalse(self.window.isMinimized())
        self.assertTrue(self.window.isVisible())

    def test_compare_session_restores_a_minimized_window(self) -> None:
        """최소화된 창에서 전후 비교를 열면 최소화를 풀고 비교 모드로 보이는지 검증"""
        self.window.set_compare_extractor(_Extractor())
        self._show_minimized()
        self.window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        self.assertFalse(self.window.isMinimized())
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window.compare_mode)


class CompareSessionWindowStateTests(GuiTestCase):
    """닫힌 창에서 비교 세션을 바로 올릴 때 창 상태를 세션과 저장값에 맞추는지"""

    def setUp(self) -> None:
        self.state = UiState()
        self.state.preview_volume = 30
        self.state.preview_muted = True
        self.state.preview_playback_rate = 1.5
        self.window = _make_window(ui=self.state)
        self.window.set_compare_extractor(_Extractor())
        self.addCleanup(self._release_window)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "clip.mp4")
        with open(self.path, "wb") as handle:
            handle.write(b"not a real video")

    def _release_window(self) -> None:
        if self.window._key_filter_installed:
            remove_key_filter(self.window)
            self.window._key_filter_installed = False
        self.window.close()

    def test_closed_window_opening_a_compare_session_syncs_path_title_and_controls(self) -> None:
        """숨겨진 창에서 비교 세션을 올리면 경로, 제목, 오디오, 배속, 키 필터가 함께 맞는지 검증"""
        self.window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window.compare_mode)
        self.assertEqual(self.window.current_path, self.path)
        self.assertEqual(self.window.windowTitle(), "전후 비교 - clip.mp4")
        self.assertEqual(self.window._controls.audio_state(), (30, True))
        self.assertEqual(self.window._controls._playback_rate, 1.5)
        self.assertTrue(self.window._key_filter_installed)

    def test_closed_window_compare_session_restores_fullscreen_and_updates_the_icon(self) -> None:
        """저장된 전체화면 상태로 열고 하단 바 전체화면 아이콘을 맞추는지 검증"""
        self.state.preview_fullscreen = True
        button = self.window.findChild(QToolButton, "PreviewFullscreenButton")
        assert button is not None
        with (
            mock.patch.object(self.window, "showFullScreen") as show_fullscreen,
            mock.patch.object(self.window, "isFullScreen", return_value=True),
        ):
            self.window.show_compare_session(_compare_session(self.path))
        show_fullscreen.assert_called_once()
        self.assertEqual(button.accessibleName(), "전체화면 해제")


class SessionPositionMemoryTests(GuiTestCase):
    """앱 실행 중에만 영상별 재생 위치를 기억하고 경계에서 지우는지"""

    def setUp(self) -> None:
        self.memory = PreviewPositionMemory()
        self.window = _make_window(positions=self.memory)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = self._video("clip0.mp4")
        self.other = self._video("clip1.mp4")

    def _video(self, name: str) -> str:
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as handle:
            handle.write(b"not a real video")
        return path

    def _play(self) -> None:
        self.window.show_path(self.path)
        _APP.processEvents()

    def test_hide_remembers_the_normal_position(self) -> None:
        """일반 모드에서 창을 닫으면 그 시점을 기억하는지 검증"""
        self._play()
        player = cast("object", self.window._player)
        with (
            mock.patch.object(player, "position", return_value=5000),
            mock.patch.object(player, "duration", return_value=60000),
        ):
            self.window.hide()
        _APP.processEvents()
        self.assertEqual(self.memory.recall(self.path), 5.0)

    def test_reopening_restores_the_remembered_position(self) -> None:
        """같은 영상을 다시 열면 기억한 시점을 읽기 뒤 적용할 값으로 넘기는지 검증"""
        self.memory.remember(self.path, 7.5)
        self.window.load_path(self.path)
        self.assertEqual(self.window._playback.pending_position_ms, 7500)

    def test_short_position_is_forgotten_when_closing(self) -> None:
        """로드가 끝난 뒤 0.5초 미만으로 되감고 닫으면 기존 기록을 지우는지 검증"""
        self.memory.remember(self.path, 9.0)
        self._play()
        self.window._playback.clear_pending_position()
        player = cast("object", self.window._player)
        with (
            mock.patch.object(player, "position", return_value=200),
            mock.patch.object(player, "duration", return_value=60000),
        ):
            self.window.hide()
        self.assertIsNone(self.memory.recall(self.path))

    def test_near_end_position_is_forgotten_when_closing(self) -> None:
        """끝에서 1초 안쪽이면 본 것으로 보고 기록을 지우는지 검증"""
        self.memory.remember(self.path, 9.0)
        self._play()
        self.window._playback.clear_pending_position()
        player = cast("object", self.window._player)
        with (
            mock.patch.object(player, "position", return_value=59500),
            mock.patch.object(player, "duration", return_value=60000),
        ):
            self.window.hide()
        self.assertIsNone(self.memory.recall(self.path))

    def test_end_of_media_forgets_the_position(self) -> None:
        """일반 모드에서 끝까지 재생되면 기록을 지워 다음에 처음부터 여는지 검증"""
        self.memory.remember(self.path, 9.0)
        self.window._path = self.path
        self.window._on_media_status_changed(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertIsNone(self.memory.recall(self.path))

    def test_unloaded_media_keeps_the_remembered_position(self) -> None:
        """빠른 영상 교체로 아직 재생 시간을 모를 때 기존 기록을 0초로 덮지 않는지 검증"""
        self.memory.remember(self.path, 8.0)
        self.window._path = self.path
        player = cast("object", self.window._player)
        with mock.patch.object(player, "duration", return_value=0):
            self.window.load_path(self.other)
        self.assertEqual(self.memory.recall(self.path), 8.0)

    def test_pending_seek_keeps_the_remembered_position(self) -> None:
        """기억 시점을 적용하기 전에 영상을 바꿔도 기존 기록을 유지하는지 검증"""
        self.memory.remember(self.path, 8.0)
        self.window._path = self.path
        self.window._playback.queue_position(1000)
        player = cast("object", self.window._player)
        with (
            mock.patch.object(player, "position", return_value=0),
            mock.patch.object(player, "duration", return_value=60000),
        ):
            self.window.load_path(self.other)
        self.assertEqual(self.memory.recall(self.path), 8.0)

    def test_hiding_in_compare_mode_remembers_the_compare_position(self) -> None:
        """비교 뷰를 보다가 닫으면 그 시점을 기억하는지 검증"""
        self.window.set_compare_extractor(_Extractor())
        self._play()
        self.window.show_compare_session(_compare_session(self.path))
        _APP.processEvents()
        self.window.hide()
        self.assertEqual(self.memory.recall(self.path), 12.5)

    def test_replacing_the_video_before_restoring_drops_the_old_pending_position(self) -> None:
        """기억 시점을 적용하기 전에 다음 영상으로 넘어가도 그 시점을 다음 영상에 쓰지 않는지 검증"""
        self.memory.remember(self.path, 42.0)
        self.window.show_path(self.path)
        self.assertEqual(self.window._playback.pending_position_ms, 42000)
        self.window.show_path(self.other)
        self.assertIsNone(self.window._playback.pending_position_ms)
        self.assertEqual(self.memory.recall(self.path), 42.0)

    def test_switching_to_compare_remembers_the_normal_position(self) -> None:
        """일반 모드에서 비교 모드로 바꾸기 직전 시점을 기억하는지 검증"""
        self.window.set_compare_extractor(_Extractor())
        self._play()
        player = cast("object", self.window._player)
        with (
            mock.patch.object(player, "position", return_value=3000),
            mock.patch.object(player, "duration", return_value=60000),
        ):
            self.window.show_compare_session(_compare_session(self.path))
        self.assertEqual(self.memory.recall(self.path), 3.0)



class TogglingHideLifecycleTests(GuiTestCase):
    """창 플래그 전환으로 숨을 때와 정상적으로 닫을 때의 정리 범위"""

    def setUp(self) -> None:
        self.memory = PreviewPositionMemory()
        self.window = _make_window(positions=self.memory)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "clip.mp4")
        with open(self.path, "wb") as handle:
            handle.write(b"not a real video")
        self.owners = [QWidget(), QWidget()]
        for owner in self.owners:
            self.addCleanup(owner.deleteLater)
            owner.show()
        _APP.processEvents()

    def _play_under_first_owner(self) -> None:
        self.window.show_path(self.path)
        self.window.set_owner(self.owners[0])
        _APP.processEvents()
        self.assertTrue(self.window.isVisible())

    def _assert_source_open(self) -> None:
        """재생기가 열어 둔 소스와 파일 핸들이 남아 있는지 확인"""
        self.assertIsNotNone(self.window._playback.source_file)
        self.assertFalse(self.window._player.source().isEmpty())

    def _assert_source_released(self) -> None:
        """재생기가 소스와 파일 핸들을 모두 놓았는지 확인"""
        self.assertIsNone(self.window._playback.source_file)
        self.assertTrue(self.window._player.source().isEmpty())

    def test_owner_switch_hide_keeps_the_session_and_source(self) -> None:
        """창 플래그 전환으로 숨을 때는 위치를 저장하지 않고 세션과 파일 핸들을 남기는지 검증"""
        self._play_under_first_owner()
        player = cast("object", self.window._player)
        self._assert_source_open()
        with (
            mock.patch.object(player, "position", return_value=5000),
            mock.patch.object(player, "duration", return_value=60000),
            mock.patch.object(self.window._owner, "raise_owner") as raise_owner,
        ):
            self.window.set_owner(self.owners[1])
            _APP.processEvents()
        self._assert_source_open()
        raise_owner.assert_not_called()
        self.assertIsNone(self.memory.recall(self.path))
        self.assertEqual(self.window.current_path, self.path)
        self.assertTrue(self.window._key_filter_installed)
        self.assertTrue(self.window.isVisible())

    def test_normal_hide_saves_the_position_and_releases_the_source(self) -> None:
        """정상적으로 닫을 때는 위치를 기억하고 재생을 멈추며 소스와 파일 핸들을 놓는지 검증"""
        self._play_under_first_owner()
        player = cast("object", self.window._player)
        self._assert_source_open()
        with (
            mock.patch.object(player, "position", return_value=5000),
            mock.patch.object(player, "duration", return_value=60000),
            mock.patch.object(self.window._owner, "raise_owner") as raise_owner,
        ):
            self.window.hide()
            _APP.processEvents()
        self._assert_source_released()
        raise_owner.assert_called_once()
        self.assertEqual(self.memory.recall(self.path), 5.0)
        self.assertEqual(self.window.current_path, "")
        self.assertFalse(self.window._key_filter_installed)


class CreationContractTests(GuiTestCase):
    """창 생성 계약: 선택 묶음 생략과 전부 주입의 첫 표시, 실행할 때 다시 읽는 설정"""

    def _policy(self) -> PreviewPolicy:
        """비교 뷰와 crop 편집의 선택 콜백을 모두 채운 정책"""
        return PreviewPolicy(
            get_compare_top_bar_collapsed=lambda: False,
            on_compare_top_bar_collapsed_changed=lambda _collapsed: None,
            get_magnify_filter=lambda: "",
            on_magnify_filter_changed=lambda _filter: None,
            apply_compare_manual_target=lambda _ev, _frame: True,
            apply_manual_active_frame=lambda _ev, _frame: None,
            apply_crop_exclusion=lambda _ev, _excluded: None,
            crop_enabled_provider=lambda: True,
        )

    def _make(self, state: UiState, policy: PreviewPolicy | None) -> VideoPreviewWindow:
        window = VideoPreviewWindow(
            _playback(state),
            _presentation(state),
            PreviewPositionMemory(),
            policy=policy,
        )
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        self.addCleanup(release_media_sources, window)
        return window

    def test_omitting_the_optional_policy_shows_the_same_first_frame(self) -> None:
        """선택 정책을 생략한 창과 전부 주입한 창의 첫 표시가 같은지 검증"""
        state = UiState()
        omitted = self._make(state, None)
        injected = self._make(state, self._policy())
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "clip.mp4")
            with open(path, "wb") as handle:
                handle.write(b"not a real video")
            omitted.show_path(path)
            injected.show_path(path)
            _APP.processEvents()
        self.assertEqual(omitted.windowTitle(), injected.windowTitle())
        self.assertEqual(omitted.size(), injected.size())
        self.assertEqual(omitted._controls.audio_state(), injected._controls.audio_state())
        self.assertAlmostEqual(omitted._player.playbackRate(), injected._player.playbackRate())
        self.assertEqual(omitted._controls.crop_button.isEnabled(),
                         injected._controls.crop_button.isEnabled())

    def test_changed_setting_is_used_by_the_next_playback(self) -> None:
        """사용자가 바꾼 음량과 배속을 다음 재생에서 실행 시점에 다시 읽는지 검증"""
        state = UiState()
        window = self._make(state, None)
        with tempfile.TemporaryDirectory() as root:
            first = os.path.join(root, "a.mp4")
            second = os.path.join(root, "b.mp4")
            for path in (first, second):
                with open(path, "wb") as handle:
                    handle.write(b"not a real video")
            window.show_path(first)
            state.preview_volume = 35
            state.preview_muted = True
            state.preview_playback_rate = 2.5
            window.show_path(second)
        self.assertEqual(window._controls.audio_state(), (35, True))
        self.assertAlmostEqual(window._player.playbackRate(), 2.5)


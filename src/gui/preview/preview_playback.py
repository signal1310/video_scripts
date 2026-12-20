"""내장 미리 보기의 일반 모드 재생 세션: 재생기, 오디오, 공유 파일 핸들, 읽은 뒤 시점 적용

- 하드웨어 가속 `QVideoWidget`으로 재생하고, 비교 모드로 바꿀 때 소스와 파일 핸들을 놓음
- 재생 중에도 다른 프로그램이 파일 이름을 바꾸거나 지울 수 있도록 공유 모드 핸들로 염
- 미디어를 읽기 전에 지정한 시점은 읽은 뒤 상태 신호에서 한 번만 적용
- 재생을 시작한 뒤 유효 프레임이 오지 않거나 오류가 나면 재생을 멈추고 실패 신호를 보냄
"""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QFile, QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame
from PyQt6.QtMultimediaWidgets import QVideoWidget

from src.core.analysis.frame_compare import clamp_end_position_ms
from src.core.settings.ui_state import PREVIEW_VOLUME_MAX
from src.gui.playback_failure import (
    LOAD_STALL_TIMEOUT_MS,
    NO_FRAME_TIMEOUT_MS,
    PlaybackFailure,
    PlaybackWatch,
    playback_failure_message,
)
from src.gui.shared_file_handle import open_shared_read_file


class PreviewPlayback(QObject):
    """일반 미리 보기 재생기와 오디오 출력, 공유 파일 핸들을 관리하는 세션

    - 재생기 상태를 신호로 내보내 창의 공용 하단 바가 표시만 맞추게 함
    - 파일 핸들은 소스를 비운 뒤에만 닫아 재생기가 놓기 전에 지워지는 일을 막음
    - 끝 여유에 쓰는 FPS는 창이 넘긴 접근자 하나를 그대로 써서, 재생 키와 이동이 같은 값을 봄
    """

    position_changed = pyqtSignal(int)
    duration_changed = pyqtSignal(int)
    playing_changed = pyqtSignal(bool)
    error_changed = pyqtSignal(bool)
    playback_failed = pyqtSignal(str)

    def __init__(
        self,
        video: QVideoWidget,
        parent: QObject | None = None,
        *,
        frame_rate: Callable[[], float],
    ) -> None:
        super().__init__(parent)
        self._frame_rate_of = frame_rate
        self._pending_position_ms: int | None = None
        self._source_file: QFile | None = None
        self._has_source: bool = False
        self._watch = PlaybackWatch()
        self._media_loaded: bool = False
        self._frame_timeout_armed: bool = False
        self._load_stall_armed: bool = False
        self._no_frame_timer = QTimer(self)
        self._no_frame_timer.setSingleShot(True)
        self._no_frame_timer.setInterval(NO_FRAME_TIMEOUT_MS)
        self._no_frame_timer.timeout.connect(self._on_no_frame_timeout)
        self._load_stall_timer = QTimer(self)
        self._load_stall_timer.setSingleShot(True)
        self._load_stall_timer.setInterval(LOAD_STALL_TIMEOUT_MS)
        self._load_stall_timer.timeout.connect(self._on_load_stall_timeout)
        self._audio = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio)
        self._player.setVideoOutput(video)
        video_sink = video.videoSink()
        if video_sink is not None:
            video_sink.videoFrameChanged.connect(self._on_video_frame)
        self._player.positionChanged.connect(lambda value: self.position_changed.emit(value))
        self._player.durationChanged.connect(lambda value: self.duration_changed.emit(value))
        self._player.playbackStateChanged.connect(self._on_state_changed)
        self._player.mediaStatusChanged.connect(self._on_media_status_changed)
        self._player.errorOccurred.connect(self._on_error)

    @property
    def player(self) -> QMediaPlayer:
        """재생기 본체, 메타데이터와 상태 조회에 씀"""
        return self._player

    @property
    def source_file(self) -> QFile | None:
        """지금 열어 둔 공유 모드 파일 핸들, 없으면 None"""
        return self._source_file

    @property
    def pending_position_ms(self) -> int | None:
        """미디어를 읽은 뒤 적용할 시점"""
        return self._pending_position_ms

    def queue_position(self, position_ms: int) -> None:
        """미디어를 읽은 뒤 적용할 시점을 보관"""
        self._pending_position_ms = max(0, position_ms)

    def clear_pending_position(self) -> None:
        """읽기 전에 지정했던 시점을 버림"""
        self._pending_position_ms = None

    def load(self, path: str, *, auto_play: bool) -> None:
        """영상 소스를 공유 모드 핸들로 열어 재생기에 넘김, auto_play가 거짓이면 일시중지로 둠

        - 공유 핸들을 만들지 못하면 경로 지정 방식으로 대체
        """
        self.release_source()
        source_file = open_shared_read_file(path)
        if source_file is None:
            self._player.setSource(QUrl.fromLocalFile(path))
        else:
            self._source_file = source_file
            self._player.setSourceDevice(source_file, QUrl.fromLocalFile(path))
        self._has_source = True
        self._watch.reset()
        if auto_play:
            self.play()
        else:
            self.pause()

    def release_source(self) -> None:
        """재생기 소스를 비우고 열어 둔 파일 핸들을 닫음"""
        self._watch.reset()
        self._frame_timeout_armed = False
        self._media_loaded = False
        self._no_frame_timer.stop()
        self._stop_load_stall_timeout()
        self._has_source = False
        self._player.setSource(QUrl())
        if self._source_file is not None:
            self._source_file.close()
            self._source_file = None

    def stop(self) -> None:
        """재생을 멈추고 소스와 파일 핸들을 놓음"""
        self._player.stop()
        self.release_source()

    def pause(self) -> None:
        """사용자가 재생을 일시중지하므로 프레임 감시를 멈춤"""
        self._watch.disarm()
        self._frame_timeout_armed = False
        self._no_frame_timer.stop()
        self._stop_load_stall_timeout()
        self._player.pause()

    def play(self) -> None:
        """재생을 시작하고 이번 시도에 유효 프레임이 오는지 지켜봄"""
        if self._has_source:
            self._watch.begin()
            self._frame_timeout_armed = False
            self._no_frame_timer.stop()
            self._stop_load_stall_timeout()
            if self._media_loaded:
                self._arm_no_frame_timeout()
            else:
                self._load_stall_armed = True
                self._load_stall_timer.start()
        self._player.play()

    def position_ms(self) -> int:
        """현재 재생 위치(밀리초)"""
        return self._player.position()

    def duration_ms(self) -> int:
        """영상 길이(밀리초)"""
        return self._player.duration()

    def set_position(self, position_ms: int) -> None:
        """재생 위치를 끝 여유 안쪽으로 제한해 옮김"""
        self._player.setPosition(self.clamp_position(position_ms))

    def clamp_position(self, position_ms: int) -> int:
        """요청 위치를 [0, 길이 - 한 프레임]으로 제한, 길이를 모르면 0 이상으로만 제한

        - 끝에 정확히 두면 디코딩할 프레임이 없어 마지막 화면이 비므로 한 프레임 남김
        - 한 프레임 폭은 창의 FPS 접근자를 그대로 써, 재생 키의 끝 판정과 같은 값을 봄
        """
        return clamp_end_position_ms(
            position_ms, self._player.duration(), self._frame_rate_of()
        )

    def set_rate(self, rate: float) -> None:
        """재생 배속을 적용"""
        self._player.setPlaybackRate(rate)

    def set_audio(self, volume_percent: int, muted: bool) -> None:
        """음량과 음소거를 오디오 출력에 적용"""
        self._audio.setVolume(volume_percent / PREVIEW_VOLUME_MAX)
        self._audio.setMuted(muted)

    def _on_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        """재생 여부를 신호로 알리고 재생 상태에 들어가면 무프레임 감시를 시작"""
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        if playing:
            self._stop_load_stall_timeout()
            self._arm_no_frame_timeout()
        self.playing_changed.emit(playing)

    def _stop_load_stall_timeout(self) -> None:
        """로딩 지연 감시를 멈춤"""
        self._load_stall_armed = False
        self._load_stall_timer.stop()

    def _arm_no_frame_timeout(self) -> None:
        """미디어를 읽었거나 재생 상태에 들어간 뒤부터 프레임 도착 제한 시간을 세기 시작

        - 미디어를 읽기 전의 느린 로딩은 프레임 없음 실패로 보지 않음
        """
        if not self._watch.armed or self._frame_timeout_armed:
            return
        self._frame_timeout_armed = True
        self._no_frame_timer.start()

    def _on_video_frame(self, frame: QVideoFrame) -> None:
        """유효 프레임이 오면 감시를 끝내고 시간 초과로 오판하지 않게 함"""
        if not frame.isValid() or not self._watch.armed:
            return
        self._watch.note_frame()
        if not self._watch.armed:
            self._frame_timeout_armed = False
            self._no_frame_timer.stop()

    def _on_no_frame_timeout(self) -> None:
        """재생 시작 뒤 정해진 시간 동안 유효 프레임이 없으면 실패로 표시"""
        if not self._frame_timeout_armed:
            return
        if self._watch.take_failure():
            self._report_failure(PlaybackFailure.NO_FRAMES)

    def _on_load_stall_timeout(self) -> None:
        """재생 시작 뒤 정해진 시간 동안 읽기나 재생 상태 신호가 없으면 실패로 표시"""
        if not self._load_stall_armed:
            return
        self._stop_load_stall_timeout()
        if self._watch.take_failure():
            self._report_failure(PlaybackFailure.NO_FRAMES)

    def _report_failure(self, failure: PlaybackFailure) -> None:
        """재생을 멈춘 상태로 되돌리고 창이 안내를 표시하도록 실패를 알림"""
        self._frame_timeout_armed = False
        self._no_frame_timer.stop()
        self._stop_load_stall_timeout()
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        self.playback_failed.emit(playback_failure_message(failure))

    def _on_error(self, error: QMediaPlayer.Error, _text: str) -> None:
        """오류 여부를 신호로 알리고, 재생 오류면 화면에 안내할 실패도 알림"""
        self.error_changed.emit(error != QMediaPlayer.Error.NoError)
        if (
            error != QMediaPlayer.Error.NoError
            and self._has_source
            and self._watch.take_failure(error=True)
        ):
            self._report_failure(PlaybackFailure.ERROR)

    def _on_media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        """미디어를 다 읽으면 대기하던 시점으로 옮기고, 끝에 닿으면 마지막 위치를 유지"""
        if (
            status == QMediaPlayer.MediaStatus.InvalidMedia
            and self._has_source
            and self._watch.take_failure(error=True)
        ):
            self._report_failure(PlaybackFailure.ERROR)
            return
        # - 프레임을 하나도 받지 못한 채 끝나면 검은 화면을 남기지 않고 재생 불가로 알림
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self._watch.take_failure():
            self._report_failure(PlaybackFailure.NO_FRAMES)
            return
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            self._media_loaded = True
            self._stop_load_stall_timeout()
            self._arm_no_frame_timeout()
        if status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ) and self._pending_position_ms is not None:
            pending = self._pending_position_ms
            self._pending_position_ms = None
            self._player.setPosition(self.clamp_position(pending))
        # - 종료 상태에서는 탐색해도 프레임이 다시 디코딩되지 않아 검은 화면이 남음, 일시중지 상태에서는 탐색 시 프레임이 렌더링됨
        # - 위치를 정확히 `duration()`에 두면 디코딩할 프레임이 없으므로 한 프레임 안쪽에 둠
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._player.pause()
            self._player.setPosition(self.clamp_position(self._player.duration()))

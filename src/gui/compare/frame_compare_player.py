"""전후 비교 뷰의 재생 엔진: 주/종 재생기, 공유 파일 핸들, 프레임 쌍, 축소 왕복 변환

- 축소 비교는 원본 한 파일만 재생하고 받은 프레임을 규격으로 줄였다 되돌려 비교 쌍을 만듦
- 원본 vs 결과 비교는 원본이 주 재생기, 결과가 오디오 없는 종 재생기이며, 원본 프레임을
  결과를 만든 활성 화면으로 잘라 두 파일의 화소를 1:1로 맞춤
- 두 파일 비교는 두 재생기가 각각 보낸 프레임을 시작 시각으로 짝지어 같은 장면을 나란히 보여 줌
- 두 파일 비교 짝은 디코딩 프레임(`QVideoFrame`)을 그대로 실어 캔버스가 직접 그리고, 축소 왕복은 이미지를 실음
- 재생 중에만 프레임을 내보내, 일시중지 뒤에는 화면이 정밀 추출 프레임으로 안착하게 함
- 재생 중에도 다른 프로그램이 파일 이름을 바꾸거나 지울 수 있도록 공유 모드 핸들로 염
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

from PyQt6.QtCore import QFile, QObject, QRect, QSize, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QImage
from PyQt6.QtMultimedia import QAudioOutput, QMediaMetaData, QMediaPlayer, QVideoFrame, QVideoSink

from src.core.analysis.frame_compare import clamp_end_position_ms
from src.core.models import ActiveFrame
from src.core.resolution_tiers import DEFAULT_SCALE_ALGORITHM
from src.core.settings.ui_state import PREVIEW_VOLUME_MAX
from src.gui.compare.frame_compare_playback_rules import (
    PAIR_BUFFER_FRAMES,
    RENDER_COST_SAFETY,
    RENDER_COST_SMOOTHING,
    RENDER_STEP_FPS,
    SYNC_HARD_SEEK_COOLDOWN_SEC,
    pair_tolerance_us,
    plan_sync_adjustment,
    restart_from_start,
    roundtrip_compare_frame,
    select_best_pair,
    source_frame_us,
)
from src.gui.playback_failure import (
    LOAD_STALL_TIMEOUT_MS,
    NO_FRAME_TIMEOUT_MS,
    PlaybackFailure,
    PlaybackWatch,
    playback_failure_message,
)
from src.gui.shared_file_handle import open_shared_read_file

SYNC_CHECK_INTERVAL_MS: int = 200
# - 회전이 90/270도면 표시되는 폭과 높이가 뒤바뀜(`QtVideo.Rotation` 이름으로 판정)
SWAPPING_ROTATIONS: frozenset[str] = frozenset({"Clockwise90", "Clockwise270"})


def frame_display_size(frame: QVideoFrame) -> tuple[int, int]:
    """디코딩 프레임이 화면에 나타나는 크기(회전, 뷰포트 반영)

    - `frame.width()`는 회전 전 저장 크기라 세로로 찍은 휴대폰 영상에서 가로/세로가 뒤바뀜
      (`toImage()`는 회전을 반영하므로 둘을 섞으면 기준 크기가 어긋남)
    - 회전 정보는 `surfaceFormat().rotation()`에만 있고 `frame.rotation()`은 0을 돌려줌
    - 뷰포트가 있으면 그 크기가 실제 화소 범위이므로 먼저 씀
    """
    fmt = frame.surfaceFormat()
    viewport = fmt.viewport()
    if viewport.isValid() and viewport.width() > 0 and viewport.height() > 0:
        width, height = viewport.width(), viewport.height()
    else:
        width, height = frame.width(), frame.height()
    rotation = getattr(fmt.rotation(), "name", "")
    if rotation in SWAPPING_ROTATIONS:
        return height, width
    return width, height


@dataclass(frozen=True)
class FramePayload:
    """캔버스가 그릴 한 장: 재생 중이면 디코딩 프레임, 정지 화면이면 이미지

    - 어떤 종류를 들었는지 스스로 기록해 캔버스가 추측 없이 분기
    - 재생 프레임을 이미지로 바꾸지 않고 넘겨 4K 한 장 변환 비용(14~19ms)을 없앰
    """

    image: QImage | None = None
    frame: QVideoFrame | None = None

    @classmethod
    def of_image(cls, image: QImage) -> FramePayload:
        """이미지 한 장을 담은 페이로드"""
        return cls(image=image)

    @classmethod
    def of_frame(cls, frame: QVideoFrame) -> FramePayload:
        """디코딩 프레임 한 장을 담은 페이로드"""
        return cls(frame=frame)

    @classmethod
    def coerce(cls, value: FramePayload | QImage | QVideoFrame | None) -> FramePayload | None:
        """페이로드나 원본 객체를 페이로드로 맞춤, None은 그대로"""
        if value is None or isinstance(value, FramePayload):
            return value
        if isinstance(value, QVideoFrame):
            return cls.of_frame(value)
        return cls.of_image(value)

    def is_frame(self) -> bool:
        """디코딩 프레임을 들었는지"""
        return self.frame is not None

    def width(self) -> int:
        """한 장이 화면에 나타나는 폭(프레임은 회전 반영)"""
        if self.frame is not None:
            return frame_display_size(self.frame)[0]
        return 0 if self.image is None else self.image.width()

    def height(self) -> int:
        """한 장이 화면에 나타나는 높이(프레임은 회전 반영)"""
        if self.frame is not None:
            return frame_display_size(self.frame)[1]
        return 0 if self.image is None else self.image.height()

    def size(self) -> QSize:
        """한 장이 화면에 나타나는 크기"""
        return QSize(self.width(), self.height())


@dataclass(frozen=True)
class FramePair:
    """재생기가 캔버스로 넘기는 한 쌍: 원본 프레임, 비교 프레임, 그릴 원본 사각형

    - `crop`이 있으면 `original`은 자르지 않은 원본이고 캔버스가 이 사각형만 대상 사각형에 그림
    - 두 파일 재생은 디코딩 프레임을 그대로 실어 캔버스가 직접 그리고, 축소 왕복은 이미지를 실음
    """

    original: FramePayload
    compared: FramePayload
    crop: QRect | None = None


def active_crop_rect(source_width: int, source_height: int, crop: ActiveFrame | None) -> QRect | None:
    """캔버스에 그릴 활성 화면 사각형, 자를 필요가 없으면 None

    - 범위를 벗어난 크롭은 디코딩 프레임 크기가 캐시와 다를 때라 잘라내지 않음
    - 전체 프레임과 같은 크롭은 화소가 같으므로 사각형을 주지 않아 캔버스가 전체를 그림
    """
    if crop is None:
        return None
    if (
        crop.x < 0
        or crop.y < 0
        or crop.width <= 0
        or crop.height <= 0
        or crop.x + crop.width > source_width
        or crop.y + crop.height > source_height
    ):
        return None
    if crop.x == 0 and crop.y == 0 and crop.width == source_width and crop.height == source_height:
        return None
    return QRect(crop.x, crop.y, crop.width, crop.height)


def crop_active_frame(image: QImage, crop: ActiveFrame | None) -> QImage:
    """활성 화면 영역만 남긴 이미지, 범위를 벗어나거나 전체 프레임이면 원본 이미지

    - 축소 비교처럼 잘라낸 화소에 직접 변환을 걸어야 하는 경로가 씀
    """
    rect = active_crop_rect(image.width(), image.height(), crop)
    if rect is None:
        return image
    return image.copy(rect)


class ComparePlaybackEngine(QObject):
    """전후 비교 창의 재생기 두 개와 프레임 쌍 전달, 위치 보정

    - 재생 여부는 주 재생기 상태를 따르며, 재생이 멈추면 프레임을 내보내지 않음
    - 파일 핸들은 소스를 비운 뒤에만 닫아 재생기가 놓기 전에 지워지는 일을 막음
    """

    frames_ready = pyqtSignal(object)
    position_changed = pyqtSignal(int)
    playing_changed = pyqtSignal(bool)
    end_reached = pyqtSignal()
    playback_failed = pyqtSignal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._tier_key: str | None = None
        self._crop: ActiveFrame | None = None
        self._frame_width: int = 0
        self._frame_height: int = 0
        self._scale_algorithm: str = DEFAULT_SCALE_ALGORITHM
        self._playing: bool = False
        self._rate: float = 1.0
        # - 두 재생기에 실제로 걸린 배속. 요청 배속과 달라질 수 있고, 값이 바뀔 때만 Qt에 넘김
        self._effective_primary_rate: float = 1.0
        self._effective_secondary_rate: float = 1.0
        # - 주 재생기가 연속으로 앞선 동기화 틱 수와 직전 틱 시각 차. 고배속 감속/유지 판정 근거
        self._consecutive_lag_ticks: int = 0
        self._last_sync_gap_us: int | None = None
        self._volume_percent: int = PREVIEW_VOLUME_MAX
        self._muted: bool = False
        self._ready: bool = False
        self._dual: bool = False
        self._pending_position_ms: int | None = None
        self._watch = PlaybackWatch()
        self._primary_delivery_seen: bool = False
        self._secondary_delivery_seen: bool = False
        self._frame_timeout_armed: bool = False
        self._load_stall_armed: bool = False
        self._playback_primary_seen: bool = False
        self._playback_secondary_seen: bool = False
        self._media_error: bool = False
        self._source_files: list[QFile] = []
        # - 두 파일 비교는 한쪽이 앞서 도착해도 짝을 기다릴 수 있게 양쪽 최근 몇 장을 함께 남김
        self._primary_frames: deque[QVideoFrame] = deque(maxlen=PAIR_BUFFER_FRAMES)
        self._secondary_frames: deque[QVideoFrame] = deque(maxlen=PAIR_BUFFER_FRAMES)
        # - 직전에 내보낸 두 프레임의 시작 시각. 같은 짝을 다시 변환해 그리는 일을 막음
        self._last_pair_us: tuple[int, int] | None = None
        # - 직전에 내보낸 짝의 주 프레임 시각. 이보다 새 주 프레임만 다시 짝지어 같은 장을 되풀이하지 않음
        self._last_primary_us: int | None = None
        self._processing_frame: bool = False
        self._pending_frame: QVideoFrame | None = None
        # - 직전에 짝을 그린 벽시계 시각과 원본 시각. 벽시계 간격만 재면 60fps 도착 지터에
        #   간격의 절반 남짓이 버려지므로 원본 시각 단계를 함께 봄
        self._last_render_at: float = 0.0
        self._last_render_us: int | None = None
        # - 직전 짝 변환에 걸린 시간(초). 해상도와 기기 성능에 맞춰 갱신 간격을 정함
        self._pair_cost_sec: float = 0.0
        self._sync_cooldown_until: float = 0.0

        self._audio = QAudioOutput(self)
        self._primary = QMediaPlayer(self)
        self._primary_sink = QVideoSink(self)
        self._primary.setAudioOutput(self._audio)
        self._primary.setVideoOutput(self._primary_sink)
        self._secondary = QMediaPlayer(self)
        self._secondary_sink = QVideoSink(self)
        self._secondary.setVideoOutput(self._secondary_sink)
        self._primary_sink.videoFrameChanged.connect(self._on_primary_frame)
        self._secondary_sink.videoFrameChanged.connect(self._on_secondary_frame)
        self._primary.positionChanged.connect(self._on_primary_position)
        self._primary.playbackStateChanged.connect(self._on_playback_state)
        self._primary.mediaStatusChanged.connect(self._on_primary_status)
        self._secondary.mediaStatusChanged.connect(self._on_secondary_status)
        self._primary.errorOccurred.connect(self._on_primary_error)
        self._secondary.errorOccurred.connect(self._on_secondary_error)
        self._secondary.playbackStateChanged.connect(self._on_secondary_playback_state)
        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(SYNC_CHECK_INTERVAL_MS)
        self._sync_timer.timeout.connect(self._sync_secondary)
        self._no_frame_timer = QTimer(self)
        self._no_frame_timer.setSingleShot(True)
        self._no_frame_timer.setInterval(NO_FRAME_TIMEOUT_MS)
        self._no_frame_timer.timeout.connect(self._on_no_frame_timeout)
        self._load_stall_timer = QTimer(self)
        self._load_stall_timer.setSingleShot(True)
        self._load_stall_timer.setInterval(LOAD_STALL_TIMEOUT_MS)
        self._load_stall_timer.timeout.connect(self._on_load_stall_timeout)

    def load(
        self,
        *,
        original_path: str,
        compared_path: str,
        tier_key: str | None,
        frame_width: int,
        frame_height: int,
        position_ms: int,
        crop: ActiveFrame | None = None,
        scale_algorithm: str = DEFAULT_SCALE_ALGORITHM,
    ) -> None:
        """재생할 파일과 축소 왕복 규격, 잘라낼 활성 화면, 축소 보간 방식을 정하고 지정 위치로 옮김"""
        self.stop()
        self._tier_key = tier_key
        self._crop = crop
        self._frame_width = frame_width
        self._frame_height = frame_height
        self._scale_algorithm = scale_algorithm
        self._dual = tier_key is None
        self._open_source(self._primary, original_path)
        if self._dual:
            self._open_source(self._secondary, compared_path)
        self._reset_sync_rates(force=True)
        self._audio.setVolume(self._volume_percent / PREVIEW_VOLUME_MAX)
        self._audio.setMuted(self._muted)
        self._ready = True
        # - 소스를 읽기 전의 위치 지정은 무시되므로 미디어를 읽은 뒤 상태 신호에서 한 번 적용
        self._pending_position_ms = max(0, position_ms)

    def play(self) -> None:
        """끝까지 본 상태면 처음으로 돌린 뒤 두 재생기를 재생"""
        if not self._ready:
            return
        if restart_from_start(self._primary.position(), self._primary.duration(), self._frame_rate()):
            self.seek(0)
        self._watch.begin()
        self._playback_primary_seen = False
        self._playback_secondary_seen = False
        self._frame_timeout_armed = False
        self._no_frame_timer.stop()
        self._stop_load_stall_timeout()
        if self._media_error:
            self._report_failure(PlaybackFailure.ERROR, error=True)
            return
        self._arm_no_frame_timer_if_ready()
        if not self._frame_timeout_armed:
            self._arm_load_stall_timeout()
        self._primary.play()
        if self._dual:
            self._secondary.play()

    def pause(self) -> None:
        """두 재생기를 멈추고 위치 보정 타이머를 멈춤"""
        self._watch.disarm()
        self._frame_timeout_armed = False
        self._no_frame_timer.stop()
        self._stop_load_stall_timeout()
        self._primary.pause()
        if self._dual:
            self._secondary.pause()
        self._sync_timer.stop()
        self._reset_sync_rates()

    def toggle(self) -> None:
        """재생과 일시중지를 번갈아 전환"""
        if self._playing:
            self.pause()
        else:
            self.play()

    def set_rate(self, rate: float) -> None:
        """재생 배속을 두 재생기에 적용"""
        self._rate = rate
        self._consecutive_lag_ticks = 0
        self._last_sync_gap_us = None
        self._apply_rates(rate, rate, force=True)

    def seek(self, position_ms: int) -> None:
        """두 재생기를 같은 위치로 옮기되 끝 여유 안쪽으로 제한

        - 정확히 끝에 두면 디코딩할 프레임이 없어 마지막 화면이 비므로 한 프레임 남김
        - 미디어를 읽는 중이면 재생기에 지정한 위치가 무시되므로 대기 시점만 바꿔 읽은 뒤 한 번 적용
        """
        target = self._clamp_position(position_ms)
        if self._pending_position_ms is not None:
            self._pending_position_ms = target
            return
        self._primary.setPosition(target)
        if self._dual:
            self._secondary.setPosition(target)
        # - 이동 뒤에는 이전 위치의 프레임이 남지 않아야 짝 고르기가 지난 장면과 섞이지 않음
        self._clear_frame_state()
        self._reset_sync_rates()

    def _clamp_position(self, position_ms: int) -> int:
        """요청 위치를 [0, 길이 - 한 프레임]으로 제한, 길이를 모르면 0 이상으로만 제한"""
        return clamp_end_position_ms(position_ms, self._primary.duration(), self._frame_rate())

    def _frame_rate(self) -> float:
        """주 재생기 메타데이터 FPS, 없으면 30fps"""
        metadata_rate = self._primary.metaData().value(QMediaMetaData.Key.VideoFrameRate)
        return metadata_rate if isinstance(metadata_rate, float) and metadata_rate > 0 else 0.0

    def apply_audio(self, volume_percent: int, muted: bool) -> None:
        """음량과 음소거를 주 재생기 오디오에 적용"""
        self._volume_percent = volume_percent
        self._muted = muted
        self._audio.setVolume(volume_percent / PREVIEW_VOLUME_MAX)
        self._audio.setMuted(muted)

    def stop(self) -> None:
        """재생을 멈추고 소스를 비운 뒤 공유 파일 핸들을 닫음"""
        # - 해제 과정에서 재생기가 위치를 0으로 알려도 창 시점을 덮어쓰지 않게 재생 상태를 먼저 내림
        self._playing = False
        self._watch.reset()
        self._frame_timeout_armed = False
        self._no_frame_timer.stop()
        self._stop_load_stall_timeout()
        self._primary_delivery_seen = False
        self._secondary_delivery_seen = False
        self._playback_primary_seen = False
        self._playback_secondary_seen = False
        self._media_error = False
        self._sync_timer.stop()
        self._reset_sync_rates()
        self._release_player(self._primary)
        self._release_player(self._secondary)
        for source_file in self._source_files:
            source_file.close()
        self._source_files.clear()
        self._ready = False
        self._pending_position_ms = None
        self._crop = None
        self._clear_frame_state()
        self._sync_cooldown_until = 0.0

    def is_playing(self) -> bool:
        """재생 중인지"""
        return self._playing

    def position_ms(self) -> int:
        """주 재생기의 현재 위치(밀리초)"""
        return self._primary.position()

    def last_pair_position_sec(self) -> float | None:
        """두 파일 비교에서 마지막으로 화면에 내보낸 원본 프레임의 실제 시각(초), 없으면 None"""
        if self._dual and self._last_primary_us is not None:
            return self._last_primary_us / 1_000_000.0
        return None

    def rate(self) -> float:
        """현재 재생 배속"""
        return self._rate

    def frame_rate(self) -> float:
        """원본 fps(메타데이터 값, 없으면 0)"""
        return self._frame_rate()

    def render_interval(self) -> float:
        """지금 정한 화면 갱신 최소 벽시계 간격(초)"""
        return self._min_render_interval()

    def pair_cost_sec(self) -> float:
        """짝 한 장을 화면에 내보내는 데 든 시간의 지수 평균(초)"""
        return self._pair_cost_sec

    def note_paint_cost(self, elapsed_sec: float) -> None:
        """캔버스가 새 짝을 실제로 그린 시간을 갱신 간격 계산에 반영

        - 두 파일 비교는 4K 변환이 캔버스 `paintEvent` 안에서 일어나 엔진이 직접 잴 수 없으므로,
          그리기 신호로 받은 벽시계 시간을 짝 비용으로 넣어 UI 스레드 독점을 막음
        - 재생 중이 아니거나 축소 비교면 화면 갱신 간격을 정할 필요가 없어 무시
        """
        if elapsed_sec > 0.0 and self._dual and self._playing:
            self._note_pair_cost(elapsed_sec)

    def muted(self) -> bool:
        """현재 음소거 여부"""
        return self._muted

    def volume_percent(self) -> int:
        """현재 음량(0~100)"""
        return self._volume_percent

    def _open_source(self, player: QMediaPlayer, path: str) -> None:
        """공유 모드 핸들로 파일을 열어 재생기에 장치로 넘김

        - 공유 핸들을 만들지 못하면 경로 지정 방식으로 대체
        """
        source_file = open_shared_read_file(path)
        if source_file is None:
            player.setSource(QUrl.fromLocalFile(path))
            return
        self._source_files.append(source_file)
        player.setSourceDevice(source_file, QUrl.fromLocalFile(path))

    def _release_player(self, player: QMediaPlayer) -> None:
        """재생기 소스를 비워 파일 핸들을 놓게 함"""
        player.stop()
        player.setSource(QUrl())

    def _on_playback_state(self, state: QMediaPlayer.PlaybackState) -> None:
        """주 재생기 상태가 바뀌면 재생 여부를 알리고 위치 보정 타이머를 맞춤"""
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self._playing = playing
        if playing:
            if self._ready:
                self._primary_delivery_seen = True
                self._arm_no_frame_timer_if_ready()
            self._sync_timer.start()
        else:
            self._sync_timer.stop()
        self.playing_changed.emit(playing)

    def _on_secondary_playback_state(self, state: QMediaPlayer.PlaybackState) -> None:
        """종 재생기가 재생 상태에 들어가면 미디어를 읽은 것으로 보고 무프레임 감시를 세움"""
        if not self._dual or state != QMediaPlayer.PlaybackState.PlayingState:
            return
        if self._ready:
            self._secondary_delivery_seen = True
            self._arm_no_frame_timer_if_ready()

    def _on_primary_position(self, position_ms: int) -> None:
        """주 재생기 위치를 화면에 알림"""
        if self._ready:
            self.position_changed.emit(position_ms)

    def _arm_no_frame_timer_if_ready(self) -> None:
        """쓰는 재생기가 모두 미디어를 읽었거나 재생 상태에 들어가면 프레임 도착 제한 시간을 세기 시작

        - 미디어를 읽기 전의 느린 로딩은 프레임 없음 실패로 보지 않음
        - 두 파일 비교는 양쪽 재생기가 모두 준비되어야 시간을 세기 시작
        """
        if not self._watch.armed or self._frame_timeout_armed:
            return
        if not self._primary_delivery_seen:
            return
        if self._dual and not self._secondary_delivery_seen:
            return
        self._stop_load_stall_timeout()
        self._frame_timeout_armed = True
        self._no_frame_timer.start()

    def _arm_load_stall_timeout(self) -> None:
        """재생을 시작한 뒤 읽기나 재생 상태 신호가 오는지 지켜보기 시작"""
        self._load_stall_armed = True
        self._load_stall_timer.start()

    def _stop_load_stall_timeout(self) -> None:
        """로딩 지연 감시를 멈춤"""
        self._load_stall_armed = False
        self._load_stall_timer.stop()

    def _on_load_stall_timeout(self) -> None:
        """재생 시작 뒤 정해진 시간 동안 읽기나 재생 상태 신호가 없으면 실패로 표시"""
        if not self._load_stall_armed:
            return
        self._stop_load_stall_timeout()
        self._report_failure(PlaybackFailure.NO_FRAMES)

    def _on_no_frame_timeout(self) -> None:
        """재생 시작 뒤 정해진 시간 동안 유효 프레임이 없으면 실패로 표시"""
        if not self._frame_timeout_armed:
            return
        self._report_failure(PlaybackFailure.NO_FRAMES)

    def _report_failure(self, failure: PlaybackFailure, *, error: bool = False) -> bool:
        """실패를 처음 보고할 때만 재생을 멈추고 안내를 알림"""
        if not self._watch.take_failure(error=error):
            return False
        self._stop_load_stall_timeout()
        self.pause()
        if self._playing:
            self._playing = False
            self.playing_changed.emit(False)
        self.playback_failed.emit(playback_failure_message(failure))
        return True

    def _on_primary_error(self, error: QMediaPlayer.Error, _text: str) -> None:
        """주 재생기 오류를 기록하고 재생 중이면 실패로 알림"""
        if error == QMediaPlayer.Error.NoError or not self._ready:
            return
        self._media_error = True
        if self._watch.armed or self._playing:
            self._report_failure(PlaybackFailure.ERROR, error=True)

    def _on_secondary_error(self, error: QMediaPlayer.Error, _text: str) -> None:
        """종 재생기 오류를 기록하고 두 파일 재생 중이면 실패로 알림"""
        if error == QMediaPlayer.Error.NoError or not self._ready:
            return
        if not self._dual:
            return
        self._media_error = True
        if self._watch.armed or self._playing:
            self._report_failure(PlaybackFailure.ERROR, error=True)

    def _note_playback_frame(self) -> None:
        """이번 재생에 필요한 유효 프레임이 다 오면 무프레임 감시를 끝냄

        - 두 파일 비교는 원본과 결과 양쪽에서 프레임이 와야 화면이 바뀜
        """
        if not self._watch.armed:
            return
        complete = self._playback_primary_seen and (
            not self._dual or self._playback_secondary_seen
        )
        if not complete:
            return
        self._watch.note_frame()
        self._frame_timeout_armed = False
        self._no_frame_timer.stop()

    def _on_primary_status(self, status: QMediaPlayer.MediaStatus) -> None:
        """미디어를 읽으면 대기하던 시점으로 옮기고, 끝에 닿으면 일시중지로 마지막 위치를 유지"""
        if status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._media_error = True
            if self._watch.armed or self._playing:
                self._report_failure(PlaybackFailure.ERROR, error=True)
            return
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            self._primary_delivery_seen = True
            self._arm_no_frame_timer_if_ready()
            if self._pending_position_ms is not None:
                pending = self._pending_position_ms
                self._pending_position_ms = None
                self.seek(pending)
        if status != QMediaPlayer.MediaStatus.EndOfMedia:
            return
        # - 프레임을 하나도 받지 못한 채 끝나면 검은 화면이나 멈춘 화면 대신 재생 불가로 알림
        if self._report_failure(PlaybackFailure.NO_FRAMES):
            return
        self._primary.pause()
        self._primary.setPosition(self._clamp_position(self._primary.duration()))
        self.end_reached.emit()

    def _on_secondary_status(self, status: QMediaPlayer.MediaStatus) -> None:
        """종 재생기가 끝에 닿으면 마지막 프레임을 유지"""
        if status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._media_error = True
            if self._dual and (self._watch.armed or self._playing):
                self._report_failure(PlaybackFailure.ERROR, error=True)
            return
        if self._dual and status in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            self._secondary_delivery_seen = True
            self._arm_no_frame_timer_if_ready()
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self._dual:
            if self._report_failure(PlaybackFailure.NO_FRAMES):
                return
            self._secondary.pause()

    def _apply_rates(self, primary_rate: float, secondary_rate: float, *, force: bool = False) -> None:
        """두 재생기 배속을 목표값으로 맞추되 실제로 달라졌을 때만 Qt에 넘김

        - 200ms마다 같은 배속을 다시 지정하면 Qt 재생기가 불필요한 재설정을 하므로 값 비교로 거름
        - `force`는 소스를 새로 열어 재생기 배속이 초기화된 직후에만 씀
        """
        if force or primary_rate != self._effective_primary_rate:
            self._primary.setPlaybackRate(primary_rate)
            self._effective_primary_rate = primary_rate
        if force or secondary_rate != self._effective_secondary_rate:
            self._secondary.setPlaybackRate(secondary_rate)
            self._effective_secondary_rate = secondary_rate

    def _reset_sync_rates(self, *, force: bool = False) -> None:
        """동기화가 건드린 배속과 지연 계수를 요청 배속으로 되돌림"""
        self._consecutive_lag_ticks = 0
        self._last_sync_gap_us = None
        self._apply_rates(self._rate, self._rate, force=force)

    def _sync_secondary(self) -> None:
        """주/종 프레임 시각 차를 배속 미세 조정으로 줄이고, 크게 벌어졌을 때만 시크

        - 1배속에서 수십 ms 밀린 것은 종 배속만 몇 퍼센트 밀어 서서히 따라잡게 해
          인코딩 부하 순간 튐마다 키프레임 시크로 화면이 멈추던 일을 없앰
        - 고배속에서 주 재생기가 연속으로 앞서면 종 재생기가 감당하지 못하는 것이므로
          주 배속을 단계적으로 낮춰 두 재생기가 처리량 근처에서 만나게 함
        - 시크는 기준을 넘고 쿨다운이 지났을 때만 하고, 시크할 때만 종 프레임 보관분을 비움
        """
        if not self._dual or not self._playing:
            return
        secondary_frame = self._latest_secondary_frame()
        if secondary_frame is None:
            return
        primary_us = self._primary_frame_us()
        gap_us = primary_us - max(secondary_frame.startTime(), 0)
        plan = plan_sync_adjustment(
            gap_us,
            self._rate,
            self._frame_rate(),
            self._consecutive_lag_ticks,
            effective_primary_rate=self._effective_primary_rate,
            previous_gap_us=self._last_sync_gap_us,
        )
        now = time.monotonic()
        did_seek = False
        if plan.should_seek and now >= self._sync_cooldown_until:
            target_ms = max(primary_us // 1000, 0)
            if self._rate > 1.0:
                # - 고배속에서 종만 시크하면 종이 키프레임을 찾는 동안 주가 다시 1~2초 도망가 못 만남
                # - 두 재생기를 같은 지점으로 함께 옮기고 보관분을 비워 감속 배속으로 같이 출발시킴
                self._primary.setPosition(target_ms)
                self._secondary.setPosition(target_ms)
                self._primary_frames.clear()
                self._secondary_frames.clear()
                self._last_pair_us = None
                self._last_primary_us = None
                self._last_render_us = None
            else:
                self._secondary.setPosition(target_ms)
                self._secondary_frames.clear()
            self._sync_cooldown_until = now + SYNC_HARD_SEEK_COOLDOWN_SEC
            did_seek = True
        self._apply_rates(plan.primary_rate, plan.secondary_rate)
        if plan.reset_lag_ticks:
            self._consecutive_lag_ticks = 0
            self._last_sync_gap_us = None
        elif did_seek:
            self._last_sync_gap_us = None
        else:
            self._last_sync_gap_us = gap_us
            if gap_us > 0 and self._rate > 1.0:
                self._consecutive_lag_ticks += 1

    def _primary_frame_us(self) -> int:
        """주 재생기가 마지막으로 보낸 프레임의 시작 시각, 아직 없으면 현재 위치로 대신함"""
        frame = self._latest_primary_frame()
        if frame is not None and frame.startTime() >= 0:
            return frame.startTime()
        return max(self._primary.position(), 0) * 1000

    def _on_primary_frame(self, frame: QVideoFrame) -> None:
        """주 재생기 프레임을 받아 처리하고, 처리 중이면 최신 프레임만 남김"""
        if not self._playing:
            return
        if self._processing_frame:
            self._pending_frame = QVideoFrame(frame)
            return
        self._processing_frame = True
        try:
            current: QVideoFrame | None = frame
            while current is not None:
                self._consume_primary_frame(current)
                current = self._pending_frame
                self._pending_frame = None
        finally:
            self._processing_frame = False

    def _note_pair_cost(self, elapsed_sec: float) -> None:
        """짝 한 장 처리 시간을 지수 평균으로 반영(순간 튐에 간격이 흔들리지 않게)"""
        if self._pair_cost_sec <= 0.0:
            self._pair_cost_sec = elapsed_sec
            return
        self._pair_cost_sec += (elapsed_sec - self._pair_cost_sec) * RENDER_COST_SMOOTHING

    def _min_render_interval(self) -> float:
        """화면 갱신 사이 최소 벽시계 간격(초)

        - 새 짝을 화면에 그리는 데 든 시간에 여유를 곱한 값. 두 파일 비교는 캔버스가 알린
          그리기 시간(`note_paint_cost`)이, 축소 비교는 변환 시간이 이 값을 정함
        """
        return self._pair_cost_sec * RENDER_COST_SAFETY

    def _render_step_us(self) -> int:
        """새 짝을 그리려면 원본 시각이 최소 이만큼 진행해야 함

        - `RENDER_STEP_FPS`는 벽시계 기준 목표 장수라 배속을 곱해 원본 시각 단계로 옮기고,
          원본 프레임 한 장보다 촘촘할 수는 없으므로 그 이상으로 둠
        - 원본 시각은 프레임마다 정확한 값이라, 벽시계 도착 지터로 프레임이 버려지지 않음
          (벽시계 간격만 쓰면 1x 60fps에서 40쌍/s로 떨어짐)
        - 한 프레임 길이의 절반을 빼 도착 지터로 단계가 살짝 모자라 한 장을 통째로
          건너뛰는 일을 막음
        """
        frame_us = source_frame_us(self._frame_rate())
        effective_rate = self._effective_primary_rate if self._dual else self._rate
        target_us = 1_000_000.0 * max(effective_rate, 0.0) / RENDER_STEP_FPS
        return max(round(max(target_us, float(frame_us)) - frame_us / 2.0), 1)

    def _render_due(self, primary_us: int) -> bool:
        """이번 짝을 화면에 넘길지 판정

        - 원본 시각이 직전에 그린 시각에서 목표 단계만큼 진행했는지 먼저 봄.
          시작 시각을 모르는 프레임(-1)은 이 판정을 건너뜀
        - 시각이 직전보다 뒤로 가면(되감기, 처음부터 다시 재생) 단계를 따지지 않고 바로 그림.
          그렇지 않으면 이전 위치를 다시 지날 때까지 화면 갱신이 막힘
        - 변환이 목표 간격보다 비싼 화면에서는 벽시계 간격으로도 걸러 UI 스레드가 굶지 않게 함
        """
        now = time.monotonic()
        if (
            primary_us >= 0
            and self._last_render_us is not None
            and 0 <= primary_us - self._last_render_us < self._render_step_us()
        ):
            return False
        if now - self._last_render_at < self._min_render_interval():
            return False
        self._last_render_at = now
        self._last_render_us = primary_us
        return True

    def _consume_primary_frame(self, frame: QVideoFrame) -> None:
        """받은 주 프레임을 최근 몇 장 보관하고, 축소 비교면 바로 비교 쌍을 만듦"""
        if not frame.isValid():
            return
        self._playback_primary_seen = True
        self._note_playback_frame()
        # - 신호 인자는 소유하지 않은 참조라 슬롯이 끝나면 사라지므로 보관용 복사본을 씀
        self._primary_frames.append(QVideoFrame(frame))
        if self._dual:
            self._render_pair()
            return
        # - 축소 비교는 짝을 맞출 상대가 없어 받은 즉시 변환하고, 4K 프레임을 여러 장 쥐지 않음
        while len(self._primary_frames) > 1:
            self._primary_frames.popleft()
        if not self._render_due(frame.startTime()):
            return
        started = time.monotonic()
        image = frame.toImage()
        if image.isNull():
            return
        image = crop_active_frame(image, self._crop)
        compared = roundtrip_compare_frame(
            image,
            self._frame_width,
            self._frame_height,
            self._tier_key or "",
            algorithm=self._scale_algorithm,
        )
        self._note_pair_cost(time.monotonic() - started)
        self.frames_ready.emit(FramePair(FramePayload.of_image(image), FramePayload.of_image(compared)))

    def _on_secondary_frame(self, frame: QVideoFrame) -> None:
        """종 재생기 프레임을 최근 몇 장 보관하고 주 프레임과 시각이 맞는 짝을 내보냄"""
        if not self._playing or not self._dual or not frame.isValid():
            return
        self._playback_secondary_seen = True
        self._note_playback_frame()
        self._secondary_frames.append(QVideoFrame(frame))
        self._render_pair()

    def _render_pair(self) -> None:
        """양쪽 보관분에서 시각이 맞는 짝을 골라 원본 시각 단계마다 한 쌍만 내보냄

        - 두 파일 재생은 디코딩 프레임을 이미지로 바꾸지 않고 그대로 넘겨 캔버스가 직접 그림
        - 주 프레임이 앞서 도착해도 한 장 어긋난 짝을 그리지 않도록 고르는 규칙은 `select_best_pair`
        - 허용 폭 안에 맞는 짝이 아직 없으면 기다렸다가 그리지 않고 직전 화면을 그대로 둠
        """
        if not self._primary_frames or not self._secondary_frames:
            return
        choice = select_best_pair(
            [max(frame.startTime(), 0) for frame in self._primary_frames],
            [max(frame.startTime(), 0) for frame in self._secondary_frames],
            pair_tolerance_us(self._frame_rate()),
            self._last_primary_us,
        )
        if choice is None:
            return
        primary_frame = self._primary_frames[choice[0]]
        secondary_frame = self._secondary_frames[choice[1]]
        primary_start = primary_frame.startTime()
        secondary_start = secondary_frame.startTime()
        pair_us = (max(primary_start, 0), max(secondary_start, 0))
        # - 시작 시각을 알 수 없는 프레임은 같은 짝인지 가릴 수 없어 그대로 내보내 화면이 멈추지 않게 함
        if primary_start >= 0 and secondary_start >= 0 and pair_us == self._last_pair_us:
            return
        if not self._render_due(primary_start):
            return
        # - 원본은 자르지 않고 넘기고 그릴 사각형만 함께 보내, 짝마다 4K 한 장을 변환하던 비용을 없앰
        # - 회전 영상은 저장 크기가 아니라 화면에 나타나는 크기로 활성 화면 범위를 판정
        crop = active_crop_rect(*frame_display_size(primary_frame), self._crop)
        pair = FramePair(
            FramePayload.of_frame(primary_frame),
            FramePayload.of_frame(secondary_frame),
            crop,
        )
        self._last_pair_us = pair_us
        self._last_primary_us = primary_start if primary_start >= 0 else None
        self.frames_ready.emit(pair)

    def _latest_primary_frame(self) -> QVideoFrame | None:
        """주 재생기가 마지막으로 보낸 프레임, 아직 없으면 None"""
        return self._primary_frames[-1] if self._primary_frames else None

    def _latest_secondary_frame(self) -> QVideoFrame | None:
        """종 재생기가 마지막으로 보낸 프레임, 아직 없으면 None"""
        return self._secondary_frames[-1] if self._secondary_frames else None

    def _clear_frame_state(self) -> None:
        """보관하던 프레임과 처리 대기 상태를 비움"""
        self._primary_frames.clear()
        self._secondary_frames.clear()
        self._last_pair_us = None
        self._last_primary_us = None
        self._pending_frame = None
        # - 새 세션의 첫 프레임을 그리도록 갱신 판정 상태도 처음으로 되돌림
        self._last_render_at = 0.0
        self._last_render_us = None
        # - 앞 영상에서 잰 그리기 비용을 지워, 느린 4K 뒤에 여는 720p가 불필요하게 느려지지 않게 함
        self._pair_cost_sec = 0.0

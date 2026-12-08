"""전후 비교 시점 프레임을 메모리에 상주시켜 빠르게 꺼내는 PyAV 디코더

- 같은 파일의 컨테이너와 비디오 스트림을 한 번만 열어 두고 재사용해 매 요청의 컨테이너 열기 비용을 없앰
- 직전 프레임 바로 뒤 요청은 시크 없이 다음 프레임만 읽어 1프레임 이동을 수 밀리초로 줄임
- 축소 비교는 같은 디코딩 프레임에서 설정한 보간 방식(기본 swscale bicubic)으로 줄였다 되돌려 디스크 쓰기 없이 만듦
- 직각 표시 회전(90, 180, 270도)은 PyAV 필터 그래프로 메모리에서 바로 회전하고, 비직각 회전만 FFmpeg로 대체
- 두 파일 비교의 비교 대상은 원본 실제 PTS에 가장 가까운 프레임을 골라 VFR/CFR 위상 차로 인한 1프레임 어긋남을 막음
- Windows에서는 삭제와 이름 바꾸기를 허용하는 공유 핸들로 열어 창이 열린 동안에도 파일을 옮길 수 있음
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, BinaryIO, cast

from src.core.file_sharing import open_shared_binary
from src.core.models import ActiveFrame
from src.core.resolution_tiers import (
    DEFAULT_SCALE_ALGORITHM,
    ResolutionTier,
    calc_scaled_dimensions,
    normalize_scale_algorithm,
)

if TYPE_CHECKING:
    from av.container import InputContainer
    from av.video.frame import VideoFrame
    from av.video.stream import VideoStream

logger = logging.getLogger(__name__)

SEQUENTIAL_WINDOW_SEC: float = 1.0
TIME_EPSILON_SEC: float = 0.0005
NEAREST_SEEK_MARGIN_SEC: float = 0.05
FALLBACK_TIME_BASE_SEC: float = 1.0 / 1000.0
FULL_TURN_DEGREES: int = 360
RIGHT_ANGLE_DEGREES: int = 90
RGB24_FORMAT: str = "rgb24"
RGB24_BYTES_PER_PIXEL: int = 3
# - FFmpeg `scale=flags=` 값과 PyAV `Interpolation` 이름은 두 가지가 다름
# - experimental은 SWS_X, neighbor는 SWS_POINT에 대응하며 나머지는 이름만 대문자로 바꾸면 됨
# - PyAV가 이 11개를 모두 지원하므로 가장 가까운 방식으로 대체하는 경우는 없음
PYAV_INTERPOLATION_OVERRIDES: dict[str, str] = {
    "experimental": "X",
    "neighbor": "POINT",
}


def pyav_interpolation(algorithm: str) -> str:
    """축소 보간 방식 값을 PyAV `Interpolation` 이름으로 변환"""
    value = normalize_scale_algorithm(algorithm)
    return PYAV_INTERPOLATION_OVERRIDES.get(value, value.upper())

CANCEL_MESSAGE: str = "전후 비교 프레임 디코딩이 취소되었습니다"
NO_VIDEO_STREAM_TEXT: str = "영상 스트림이 없어 프레임을 읽지 못했습니다."
FRAME_MISSING_TEXT: str = "요청한 시점의 프레임이 없습니다."
ROTATION_UNSUPPORTED_TEXT: str = "회전된 영상은 FFmpeg 경로로 프레임을 읽습니다."

ContainerFactory = Callable[[str], "InputContainer"]


class FrameDecodeError(RuntimeError):
    """PyAV로 요청 시점의 프레임을 만들지 못했을 때"""


class RotationUnsupportedError(FrameDecodeError):
    """표시 회전이 있어 메모리 프레임을 그대로 쓰면 방향이 어긋날 때"""


@dataclass(frozen=True, slots=True)
class DecodedFrame:
    """RGB24 평면 한 장의 크기, 행 바이트 수와 픽셀 바이트"""

    width: int
    height: int
    bytes_per_line: int
    data: bytes


def to_decoded_frame(frame: VideoFrame) -> DecodedFrame:
    """RGB24로 바꾼 프레임의 첫 평면을 픽셀 바이트로 읽음"""
    plane = frame.planes[0]
    return DecodedFrame(
        width=frame.width,
        height=frame.height,
        bytes_per_line=plane.line_size,
        data=bytes(plane),
    )


def crop_decoded_frame(frame: DecodedFrame, crop: ActiveFrame) -> DecodedFrame:
    """RGB24 프레임에서 활성 화면 영역만 남기고 행 폭을 좁힌 프레임 반환

    - 캐시의 활성 화면이 실제 디코딩 프레임 범위를 벗어나면 자르지 않고 원본을 돌려줌
    """
    if (
        crop.width <= 0
        or crop.height <= 0
        or crop.x < 0
        or crop.y < 0
        or crop.x + crop.width > frame.width
        or crop.y + crop.height > frame.height
    ):
        return frame
    row_bytes = crop.width * RGB24_BYTES_PER_PIXEL
    start = crop.x * RGB24_BYTES_PER_PIXEL
    rows = [
        frame.data[row * frame.bytes_per_line + start : row * frame.bytes_per_line + start + row_bytes]
        for row in range(crop.y, crop.y + crop.height)
    ]
    return DecodedFrame(
        width=crop.width,
        height=crop.height,
        bytes_per_line=row_bytes,
        data=b"".join(rows),
    )


def decoded_frame_to_video(frame: DecodedFrame) -> VideoFrame:
    """RGB24 픽셀 바이트를 PyAV 프레임으로 되살려 다시 변환할 수 있게 함

    - PyAV 평면 행 폭에 맞춰 남는 바이트를 0으로 채움
    """
    import av

    video = av.VideoFrame(frame.width, frame.height, RGB24_FORMAT)
    plane = video.planes[0]
    line_size = plane.line_size
    if frame.bytes_per_line == line_size:
        plane.update(frame.data)
        return video
    padding = bytes(max(0, line_size - frame.bytes_per_line))
    rows = b"".join(
        frame.data[start : start + frame.bytes_per_line] + padding
        for start in range(0, len(frame.data), frame.bytes_per_line)
    )
    plane.update(rows)
    return video


class PersistentFrameDecoder:
    """영상 한 파일의 컨테이너를 열어 둔 채 시점 프레임을 꺼내는 디코더

    - 컨테이너 열기와 스트림 검사는 첫 요청에서 한 번만 함
    - 디코딩과 시크는 잠금으로 감싸 같은 디코더에 여러 스레드가 들어와도 순서가 깨지지 않게 함
    """

    def __init__(self, path: str, *, container_factory: ContainerFactory | None = None) -> None:
        self._path: str = path
        self._container_factory: ContainerFactory | None = container_factory
        self._container: InputContainer | None = None
        self._stream: VideoStream | None = None
        self._source_file: BinaryIO | None = None
        self._frames: Iterator[VideoFrame] | None = None
        self._last_pts_sec: float | None = None
        self._stream_rotation: int = 0
        # - 열기 실패 정리에서 같은 잠금을 다시 잡으므로 재진입 가능한 잠금을 씀
        self._lock = threading.RLock()

    @property
    def path(self) -> str:
        """디코더가 열어 둔 영상 파일 경로"""
        return self._path

    @property
    def last_pts_sec(self) -> float | None:
        """직전에 디코딩해 반환한 프레임의 실제 PTS(초), 아직 없으면 None"""
        return self._last_pts_sec

    def decode(
        self,
        time_sec: float,
        *,
        cancel_event: threading.Event,
        crop: ActiveFrame | None = None,
    ) -> DecodedFrame:
        """지정 시점의 첫 프레임을 RGB24로 읽음, crop이 있으면 그 활성 화면만 남김

        - 취소되면 `InterruptedError`
        """
        with self._lock:
            frame = self._orient_frame(self._frame_at(time_sec, cancel_event))
            decoded = to_decoded_frame(frame.reformat(format=RGB24_FORMAT))
            return decoded if crop is None else crop_decoded_frame(decoded, crop)

    def decode_nearest(
        self,
        target_sec: float,
        *,
        cancel_event: threading.Event,
        crop: ActiveFrame | None = None,
    ) -> DecodedFrame:
        """목표 시점과 PTS 차가 가장 작은 프레임을 RGB24로 읽음

        - 두 파일 비교에서 비교 대상을 원본 프레임의 실제 PTS에 맞출 때 씀
        - `>= target_sec`만 고르면 VFR/CFR 위상 차(수 ms)로 한 프레임 밀릴 수 있어 직전 프레임과 거리를 비교
        """
        with self._lock:
            frame = self._orient_frame(self._nearest_frame_at(target_sec, cancel_event))
            decoded = to_decoded_frame(frame.reformat(format=RGB24_FORMAT))
            return decoded if crop is None else crop_decoded_frame(decoded, crop)

    def decode_pair(
        self,
        time_sec: float,
        *,
        tier: ResolutionTier,
        frame_width: int,
        frame_height: int,
        cancel_event: threading.Event,
        crop: ActiveFrame | None = None,
        algorithm: str = DEFAULT_SCALE_ALGORITHM,
    ) -> tuple[DecodedFrame, DecodedFrame]:
        """원본 프레임과 규격으로 줄였다 되돌린 프레임을 같은 디코딩에서 만듦

        - 한 번 디코딩한 프레임을 swscale로 두 번 변환해 파일을 다시 읽지 않음
        - algorithm은 인코딩 축소와 같은 보간 방식을 받아 비교 화면과 실제 결과를 맞춤
        - crop이 있으면 두 프레임 모두 활성 화면 영역만 남긴 뒤 그 크기를 기준으로 왕복함
        - 기준 크기를 모르면 두 프레임이 같음
        """
        interpolation = pyav_interpolation(algorithm)
        with self._lock:
            frame = self._orient_frame(self._frame_at(time_sec, cancel_event))
            original = to_decoded_frame(frame.reformat(format=RGB24_FORMAT))
            if crop is None:
                if frame_width <= 0 or frame_height <= 0:
                    return original, original
                source_frame = frame
                base_width, base_height = frame_width, frame_height
            else:
                original = crop_decoded_frame(original, crop)
                source_frame = decoded_frame_to_video(original)
                base_width, base_height = original.width, original.height
            scaled_width, scaled_height = calc_scaled_dimensions(base_width, base_height, tier)
            small = source_frame.reformat(
                width=scaled_width,
                height=scaled_height,
                format=RGB24_FORMAT,
                interpolation=interpolation,
            )
            restored = small.reformat(
                width=base_width,
                height=base_height,
                format=RGB24_FORMAT,
                interpolation=interpolation,
            )
            return original, to_decoded_frame(restored)

    def close(self) -> None:
        """열어 둔 컨테이너와 파일 핸들을 닫고 다음 요청에서 다시 열게 함"""
        with self._lock:
            container = self._container
            source = self._source_file
            self._container = None
            self._stream = None
            self._frames = None
            self._source_file = None
            self._last_pts_sec = None
            self._stream_rotation = 0
        if container is not None:
            container.close()
        if source is not None:
            source.close()

    def _ensure_open(self) -> None:
        """컨테이너와 비디오 스트림을 열고 회전 메타데이터를 확인"""
        if self._container is not None:
            return
        import av
        from av.codec.context import ThreadType

        source: BinaryIO | None = None
        if self._container_factory is not None:
            container = self._container_factory(self._path)
        else:
            source = open_shared_binary(self._path)
            try:
                opened = av.open(self._path) if source is None else av.open(source)
                container = cast("InputContainer", opened)
            except Exception:
                if source is not None:
                    source.close()
                raise
        streams = container.streams.video
        if not streams:
            container.close()
            if source is not None:
                source.close()
            raise FrameDecodeError(NO_VIDEO_STREAM_TEXT)
        stream = streams[0]
        stream.thread_type = ThreadType.AUTO
        self._container = container
        self._stream = stream
        self._source_file = source
        self._frames = container.decode(video=0)
        declared = _declared_rotation(stream)
        if declared % RIGHT_ANGLE_DEGREES != 0:
            self.close()
            raise RotationUnsupportedError(ROTATION_UNSUPPORTED_TEXT)
        self._stream_rotation = declared

    def _orient_frame(self, frame: VideoFrame) -> VideoFrame:
        """직각 표시 회전(90, 180, 270도)이 있으면 표시 방향으로 회전한 프레임을 반환"""
        frame_rot = int(frame.rotation)
        if frame_rot % RIGHT_ANGLE_DEGREES != 0:
            raise RotationUnsupportedError(ROTATION_UNSUPPORTED_TEXT)
        if frame_rot % FULL_TURN_DEGREES != 0:
            rot_deg = frame_rot % FULL_TURN_DEGREES
        elif self._stream_rotation % FULL_TURN_DEGREES != 0:
            # - 레거시 스트림 `rotate` 메타데이터는 시계 방향 각도이므로 디스플레이 행렬 부호로 맞춤
            rot_deg = (-self._stream_rotation) % FULL_TURN_DEGREES
        else:
            return frame
        stream = self._stream
        if stream is None:
            raise FrameDecodeError(NO_VIDEO_STREAM_TEXT)
        return _rotate_video_frame(frame, stream, rot_deg)

    def _frame_at(self, time_sec: float, cancel_event: threading.Event) -> VideoFrame:
        """목표 시점에 닿는 첫 프레임, 직전 프레임 뒤 1초 이내면 시크 없이 이어 읽음"""
        self._ensure_open()
        last = self._last_pts_sec
        if last is None or not 0.0 < time_sec - last <= SEQUENTIAL_WINDOW_SEC:
            self._seek(time_sec)
        return self._read_forward(time_sec, cancel_event)

    def _nearest_frame_at(self, target_sec: float, cancel_event: threading.Event) -> VideoFrame:
        """목표 시점에 PTS가 가장 가까운 프레임을 찾음(직전 프레임까지 포함해 거리 비교)"""
        self._ensure_open()
        last = self._last_pts_sec
        if last is None or not 0.0 < target_sec - last <= SEQUENTIAL_WINDOW_SEC:
            self._seek(max(0.0, target_sec - NEAREST_SEEK_MARGIN_SEC))
        return self._read_nearest(target_sec, cancel_event)

    def _seek(self, time_sec: float) -> None:
        """직전 키프레임으로 점프하고 그 지점부터 디코더를 다시 엶"""
        container = self._container
        stream = self._stream
        if container is None or stream is None:
            raise FrameDecodeError(NO_VIDEO_STREAM_TEXT)
        time_base = stream.time_base
        seconds_per_tick = FALLBACK_TIME_BASE_SEC if time_base is None else float(time_base)
        offset = max(0, round(time_sec / seconds_per_tick))
        container.seek(offset, backward=True, any_frame=False, stream=stream)
        self._frames = container.decode(video=0)
        self._last_pts_sec = None

    def _read_forward(self, time_sec: float, cancel_event: threading.Event) -> VideoFrame:
        """목표 시점 이상의 첫 프레임까지 읽으며 매 프레임 취소를 확인"""
        frames = self._frames
        if frames is None:
            raise FrameDecodeError(NO_VIDEO_STREAM_TEXT)
        while True:
            if cancel_event.is_set():
                raise InterruptedError(CANCEL_MESSAGE)
            try:
                frame = next(frames)
            except StopIteration as error:
                raise FrameDecodeError(FRAME_MISSING_TEXT) from error
            seconds = float(frame.time)
            if seconds + TIME_EPSILON_SEC >= time_sec:
                self._last_pts_sec = seconds
                return frame

    def _read_nearest(self, target_sec: float, cancel_event: threading.Event) -> VideoFrame:
        """목표 시점을 지나는 첫 프레임과 바로 앞 프레임 중 PTS가 더 가까운 쪽을 반환"""
        frames = self._frames
        if frames is None:
            raise FrameDecodeError(NO_VIDEO_STREAM_TEXT)
        previous: VideoFrame | None = None
        while True:
            if cancel_event.is_set():
                raise InterruptedError(CANCEL_MESSAGE)
            try:
                frame = next(frames)
            except StopIteration as error:
                if previous is not None:
                    self._last_pts_sec = float(previous.time)
                    return previous
                raise FrameDecodeError(FRAME_MISSING_TEXT) from error
            seconds = float(frame.time)
            if seconds + TIME_EPSILON_SEC >= target_sec:
                if previous is not None and abs(float(previous.time) - target_sec) < abs(seconds - target_sec):
                    # - 직전 프레임을 고른 경우 스트림 커서는 이미 다음 프레임까지 넘어갔으므로 다음 요청 시 재시크
                    self._last_pts_sec = None
                    return previous
                self._last_pts_sec = seconds
                return frame
            previous = frame


def _rotate_video_frame(frame: VideoFrame, stream: VideoStream, rot_deg: int) -> VideoFrame:
    """PyAV 필터 그래프로 직각 표시 회전(90, 180, 270도)을 적용"""
    from av.filter import Graph

    graph = Graph()
    buf = graph.add_buffer(template=stream)
    sink = graph.add("buffersink")
    if rot_deg == 270:
        transpose = graph.add("transpose", "clock")
        buf.link_to(transpose)
        transpose.link_to(sink)
    elif rot_deg == 90:
        transpose = graph.add("transpose", "cclock")
        buf.link_to(transpose)
        transpose.link_to(sink)
    else:
        hflip = graph.add("hflip")
        vflip = graph.add("vflip")
        buf.link_to(hflip)
        hflip.link_to(vflip)
        vflip.link_to(sink)
    graph.configure()
    graph.push(frame)
    return cast("VideoFrame", graph.pull())


def _declared_rotation(stream: VideoStream) -> int:
    """스트림 메타데이터의 회전 각도, 없거나 읽지 못하면 0"""
    rotate = stream.metadata.get("rotate")
    if rotate is None:
        return 0
    try:
        return int(rotate)
    except ValueError:
        return 0

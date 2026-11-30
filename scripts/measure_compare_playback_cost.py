"""화질 비교 재생 실측의 프레임 한 장 비용 측정(이미지 변환, 크롭 복사, 캔버스 그리기)

- 실측 스크립트(`measure_compare_playback`)가 화면 갱신 비용을 재는 데 씀
- 그리기 방식별 비용은 세로 분할과 좌우 비교에서 지금 그리는 방식과 화면 크기로 미리 줄인
  방식을 각각 여러 번 반복해 평균을 냄
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QImage, QPaintEvent
from PyQt6.QtMultimedia import QVideoFrame

from src.core.models import ActiveFrame
from src.gui.dialogs.frame_compare_canvas import MODE_SIDE, MODE_SPLIT, FrameCompareCanvas
from src.gui.dialogs.frame_compare_player import crop_active_frame

MICROBENCH_REPEATS: int = 5


class PaintCounter(QObject):
    """캔버스의 실제 그리기(Paint) 이벤트 시각을 모으는 이벤트 필터

    - 한 번 그리는 시간은 이벤트 필터에서 잴 수 없어 `time_paint_event`가 감싼
      `paintEvent`가 끝날 때 이 객체의 `durations`에 넘김
    """

    def __init__(self) -> None:
        super().__init__()
        self.times: list[float] = []
        self.durations: list[float] = []

    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        """Paint 이벤트면 도착 시각을 남기고 넘김"""
        if event is not None and event.type() == QEvent.Type.Paint:
            self.times.append(time.perf_counter())
        return super().eventFilter(watched, event)


def time_paint_event(canvas: FrameCompareCanvas, paint: PaintCounter) -> None:
    """캔버스 `paintEvent`를 감싸 한 번 그리는 데 걸린 시간을 `paint.durations`에 남김

    - 마이크로벤치(`frame_cost`)는 같은 이미지를 여러 번 그린 값이라 실제 프레임과 다름
    - 실제 재생 중 그리기 비용을 재야 갱신 간격이 감당 가능한지 가를 수 있음
    """
    original = canvas.paintEvent

    def timed(event: QPaintEvent | None) -> None:
        started = time.perf_counter()
        try:
            original(event)
        finally:
            paint.durations.append((time.perf_counter() - started) * 1000.0)

    canvas.paintEvent = timed


@dataclass(slots=True)
class FrameCost:
    """프레임 한 장의 이미지 변환과 화면 크기 축소 비용(밀리초)"""

    to_image_primary_ms: float
    to_image_secondary_ms: float
    to_screen_ms: float
    crop_copy_ms: float
    paint_ms: float

    def text(self) -> str:
        """표에 쓰는 한 줄 요약"""
        return (
            f"toImage 원본 {self.to_image_primary_ms:.1f}/결과 {self.to_image_secondary_ms:.1f}, "
            f"활성 화면 크롭 {self.crop_copy_ms:.1f}, 화면 축소 {self.to_screen_ms:.1f}, "
            f"캔버스 {self.paint_ms:.1f}ms"
        )


@dataclass(slots=True)
class PaintStrategies:
    """캔버스가 프레임 한 쌍을 그리는 방식별 1회 비용(밀리초)"""

    split_current: float
    split_prescaled: float
    side_current: float
    side_prescaled: float

    def text(self) -> str:
        """표에 쓰는 한 줄 요약"""
        return (
            f"세로 분할 현재 {self.split_current:.1f}/미리 축소 {self.split_prescaled:.1f}, "
            f"좌우 비교 현재 {self.side_current:.1f}/미리 축소 {self.side_prescaled:.1f}"
        )


def time_to_image(frames: list[QVideoFrame]) -> float:
    """서로 다른 디코딩 프레임들의 이미지 변환 1회 비용 중앙값(밀리초)

    - 같은 프레임을 두 번 바꾸면 Qt가 변환 결과를 재사용하므로 매번 다른 프레임을 씀
    """
    times: list[float] = []
    for frame in frames:
        started = time.perf_counter()
        frame.toImage()
        times.append((time.perf_counter() - started) * 1000.0)
    return statistics.median(times) if times else 0.0


def _time_paints(canvas: FrameCompareCanvas, images: tuple[QImage, QImage], *, prescaled: bool) -> float:
    """캔버스 한 번 그리기 비용(밀리초). prescaled면 화면 크기로 미리 줄인 이미지를 그림"""
    if prescaled:
        scaled = tuple(
            image.scaled(
                canvas.width(),
                canvas.height(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            for image in images
        )
        canvas.set_images(*scaled)
    else:
        canvas.set_images(*images)
    canvas.repaint()
    started = time.perf_counter()
    for _ in range(MICROBENCH_REPEATS):
        canvas.repaint()
    return (time.perf_counter() - started) / MICROBENCH_REPEATS * 1000.0


def paint_strategies(canvas: FrameCompareCanvas, images: tuple[QImage, QImage]) -> PaintStrategies:
    """세로 분할, 좌우 비교 각각에서 지금 그리기와 화면 크기 사전 축소의 1회 비용"""
    canvas.set_mode(MODE_SPLIT)
    split_current = _time_paints(canvas, images, prescaled=False)
    split_prescaled = _time_paints(canvas, images, prescaled=True)
    canvas.set_mode(MODE_SIDE)
    side_current = _time_paints(canvas, images, prescaled=False)
    side_prescaled = _time_paints(canvas, images, prescaled=True)
    canvas.set_mode(MODE_SPLIT)
    return PaintStrategies(split_current, split_prescaled, side_current, side_prescaled)


def time_crop_copy(images: tuple[QImage, QImage], crop: ActiveFrame) -> float:
    """활성 화면 크롭 복사 1회 비용(밀리초). 재생 엔진이 짝을 만들 때마다 하는 일"""
    started = time.perf_counter()
    for _ in range(MICROBENCH_REPEATS):
        for image in images:
            crop_active_frame(image, crop)
    return (time.perf_counter() - started) / MICROBENCH_REPEATS * 1000.0


def frame_cost(
    primary_frames: list[QVideoFrame],
    secondary_frames: list[QVideoFrame],
    canvas: FrameCompareCanvas,
    images: tuple[QImage, QImage],
    crop: ActiveFrame,
) -> tuple[FrameCost, PaintStrategies]:
    """프레임 한 쌍을 화면에 올리는 비용과 그리기 방식별 비용(밀리초)"""
    started = time.perf_counter()
    for image in images:
        image.scaled(
            canvas.width(),
            canvas.height(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    to_screen = (time.perf_counter() - started) * 1000.0
    strategies = paint_strategies(canvas, images)
    cost = FrameCost(
        to_image_primary_ms=time_to_image(primary_frames),
        to_image_secondary_ms=time_to_image(secondary_frames),
        to_screen_ms=to_screen,
        crop_copy_ms=time_crop_copy(images, crop),
        paint_ms=strategies.split_current,
    )
    return cost, strategies

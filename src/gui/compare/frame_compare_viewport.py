"""전후 비교 캔버스의 화면 변환 상태: 맞춤, 이동, 확대, 분할 비율, crop 기준 오프셋

- 배율, 오프셋, 맞춤 여부, 분할 비율, 기준/제한 크기와 pan/zoom 전이만 소유하고 프레임 페이로드, GL 텍스처 세대, 라벨, 마우스 캡처는 캔버스가 소유
- 배율과 오프셋 계산은 `frame_compare.py` 순수 함수를 재사용
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QRect

from src.core.analysis.frame_compare import (
    MIN_SCALE,
    ZOOM_FIT,
    ViewTransform,
    clamp_transform,
    fit_scale,
    fit_transform,
    split_ratio_for_x,
    step_zoom,
    to_display_scale,
    to_draw_scale,
    wheel_zoom_factor,
    zoom_around,
    zoom_preset_scale,
)

SIDE_GAP_PX: int = 1
DEFAULT_SPLIT_RATIO: float = 0.5


@dataclass(frozen=True, slots=True)
class ViewportFrame:
    """변환 계산에 쓰는 프레임 크기, crop과 여백 표시 여부

    - base는 두 프레임이 겹쳐 그려지는 기준 크기(crop이 있으면 crop 크기)
    - full은 여백 표시에서 이동 제한과 최소 배율에 쓰는 원본 전체 크기
    - margin은 경계 점선과 crop이 함께 있어 원본 전체를 보여 주는 상태
    """

    base: tuple[int, int] | None = None
    full: tuple[int, int] | None = None
    crop: QRect | None = None
    margin: bool = False


class FrameCompareViewport:
    """캔버스 화면 변환 상태와 전이

    - 좌우 비교는 한쪽 폭을 화면 크기로 써 두 화면이 같은 배율과 픽셀 위치를 공유하게 함
    - 여백 표시 모드는 원본 전체 사각형으로 이동을 제한해 화면 밖 여백까지 끌어 볼 수 있게 함
    """

    def __init__(self, view_size: Callable[[], tuple[int, int]] | None = None) -> None:
        self._frame = ViewportFrame()
        self._transform = ViewTransform(scale=1.0, offset_x=0.0, offset_y=0.0)
        self._fit_mode = True
        self._split_ratio = DEFAULT_SPLIT_RATIO
        # - 위젯 현재 크기 제공자. 창이 아직 한 번도 크기 변경 알림을 받지 않았을 때도
        #   첫 맞춤과 분할 계산이 실제 위젯 크기를 쓰게 함
        self._view_size_provider = view_size
        self._width = 0.0
        self._height = 0.0
        self._side = False
        self._pan_origin: tuple[float, float, float, float] | None = None

    def transform(self) -> ViewTransform:
        """지금 그리기에 쓰는 배율과 오프셋"""
        return self._transform

    def is_fit(self) -> bool:
        """맞춤 상태인지: 이후 창 크기 변경에도 다시 맞춤"""
        return self._fit_mode

    def margin_mode(self) -> bool:
        """여백 표시 모드인지: 경계 점선과 crop이 함께 있을 때"""
        return self._frame.margin

    def split_ratio(self) -> float:
        """분할선 위치 비율"""
        return self._split_ratio

    def split_x(self) -> float:
        """분할선의 화면 x 좌표"""
        return self._split_ratio * self._frame_size()[0]

    def display_scale(self, dpr: float) -> float:
        """화면 표시 배율. 100%면 원본 화소 1개를 장치 화소 1개로 그림"""
        return to_display_scale(self._transform.scale, dpr)

    def update_layout(self, *, width: int, height: int, side: bool) -> None:
        """위젯 크기나 좌우 비교 여부가 바뀌었을 때 받음"""
        self._width = float(width)
        self._height = float(height)
        self._side = side

    def update_frame(self, frame: ViewportFrame, *, reset_view: bool = False) -> bool:
        """프레임 기준 크기와 여백이 바뀌었을 때 받음. 맞춤으로 다시 맞췄으면 참

        - 같은 기준 크기의 새 프레임(시점, 대상 전환)은 배율과 오프셋을 화면 범위 안에서 유지
        """
        previous = self._frame.base
        self._frame = frame
        if reset_view or previous is None or frame.base is None or previous != frame.base:
            self._fit_mode = True
            return self._refit()
        self._transform = self._clamped(self._transform)
        return False

    def reclamp(self, frame: ViewportFrame) -> None:
        """맞춤 여부는 그대로 두고 새 여백/기준 크기 안으로 이동만 제한"""
        self._frame = frame
        self._transform = self._clamped(self._transform)

    def fit(self) -> bool:
        """영상 전체가 보이도록 맞춤. 표시할 프레임이 없으면 거짓"""
        self._fit_mode = True
        return self._refit()

    def resize(self) -> bool:
        """창 크기 변경. 맞춤 상태면 다시 맞추고 참, 수동 배율이면 이동만 제한"""
        if self._frame.base is None:
            return False
        if self._fit_mode:
            return self._refit()
        self._transform = self._clamped(self._transform)
        return False

    def apply_preset(self, preset: str, dpr: float) -> float | None:
        """배율 버튼(맞춤, 1:1, 200%, 400%)의 배율을 화면 가운데 기준으로 적용. 새 표시 배율"""
        base = self._frame.base
        if base is None:
            return None
        view_width, view_height = self._view_size()
        draw_scale = zoom_preset_scale(preset, view_width, view_height, base[0], base[1], dpr)
        self._fit_mode = preset == ZOOM_FIT
        if preset == ZOOM_FIT:
            self._refit()
            return self.display_scale(dpr)
        return self.zoom_to(to_display_scale(draw_scale, dpr), dpr)

    def zoom_steps(self, direction: int, dpr: float) -> float | None:
        """+/- 단계 확대, 축소. 새 표시 배율, 대상이 없으면 None"""
        return self.zoom_to(step_zoom(self.display_scale(dpr), direction, self._min_scale()), dpr)

    def wheel_zoom(self, x: float, y: float, delta: float, dpr: float) -> float | None:
        """휠 이동량만큼 커서 아래 지점을 고정한 채 배율을 바꿈. 새 표시 배율

        - 좌우 비교의 오른쪽 화면 좌표는 그 화면 기준으로 옮겨 같은 지점이 커서 아래에 남게 함
        """
        dimensions = self._limit_size()
        if dimensions is None:
            return None
        cursor_x, cursor_y = self._local_view_point(x, y)
        view_width, view_height = self._view_size()
        self._fit_mode = False
        self._transform = self._from_full_transform(
            zoom_around(
                self._to_full_transform(self._transform),
                wheel_zoom_factor(delta),
                cursor_x=cursor_x,
                cursor_y=cursor_y,
                image_width=dimensions[0],
                image_height=dimensions[1],
                view_width=view_width,
                view_height=view_height,
                min_scale=self._min_scale(),
            )
        )
        return self.display_scale(dpr)

    def start_pan(self, x: float, y: float) -> None:
        """이동 드래그 시작점과 그때의 오프셋을 기억"""
        self._pan_origin = (x, y, self._transform.offset_x, self._transform.offset_y)

    def pan_to(self, x: float, y: float) -> bool:
        """드래그 시작점에서 이동한 거리만큼 오프셋을 옮김. 이동 제한을 넘으면 가장자리에 붙음"""
        origin = self._pan_origin
        dimensions = self._limit_size()
        if origin is None or dimensions is None:
            return False
        view_width, view_height = self._view_size()
        self._fit_mode = False
        self._transform = self._from_full_transform(
            clamp_transform(
                self._to_full_transform(
                    ViewTransform(
                        scale=self._transform.scale,
                        offset_x=origin[2] + (x - origin[0]),
                        offset_y=origin[3] + (y - origin[1]),
                    )
                ),
                dimensions[0],
                dimensions[1],
                view_width,
                view_height,
                min_scale=self._min_scale(),
            )
        )
        return True

    def end_pan(self) -> None:
        """이동 드래그 종료"""
        self._pan_origin = None

    def set_split_ratio(self, ratio: float) -> None:
        """분할선 위치 비율을 범위 안으로 맞춤"""
        width = max(self._frame_size()[0], 1.0)
        self._split_ratio = split_ratio_for_x(ratio * width, width)

    def set_split_x(self, x: float) -> None:
        """분할선을 화면 x 좌표로 옮김"""
        self._split_ratio = split_ratio_for_x(x, self._frame_size()[0])

    def margin_offset(self) -> tuple[float, float]:
        """여백 표시 모드에서 자를 사각형 왼쪽 위가 기준 사각형 자리에 오도록 원본 전체를 옮기는 거리"""
        crop = self._frame.crop
        if crop is None:
            return 0.0, 0.0
        return -crop.x() * self._transform.scale, -crop.y() * self._transform.scale

    def zoom_to(self, target_display: float, dpr: float) -> float | None:
        """표시 배율을 화면 가운데 기준으로 적용. 새 표시 배율, 대상이 없으면 None

        - 여백 표시 모드에서는 원본 전체 사각형 자리에서 배율을 바꾼 뒤 화면 변환으로 되돌림
        """
        dimensions = self._limit_size()
        if dimensions is None:
            return None
        view_width, view_height = self._view_size()
        current = self._transform.scale if self._transform.scale > 0 else 1.0
        target_draw = to_draw_scale(target_display, dpr)
        self._fit_mode = False
        self._transform = self._from_full_transform(
            zoom_around(
                self._to_full_transform(self._transform),
                target_draw / current,
                cursor_x=view_width / 2,
                cursor_y=view_height / 2,
                image_width=dimensions[0],
                image_height=dimensions[1],
                view_width=view_width,
                view_height=view_height,
                min_scale=self._min_scale(),
            )
        )
        return self.display_scale(dpr)

    def _refit(self) -> bool:
        """기준 크기에 영상 전체가 보이도록 가운데 맞춤. 기준 크기가 없으면 거짓"""
        dimensions = self._frame.base
        if dimensions is None:
            return False
        view_width, view_height = self._view_size()
        self._transform = fit_transform(view_width, view_height, dimensions[0], dimensions[1])
        return True

    def _frame_size(self) -> tuple[float, float]:
        """위젯 현재 크기. 제공자가 있으면 지금 값을, 없으면 마지막으로 받은 크기를 씀"""
        provider = self._view_size_provider
        if provider is not None:
            width, height = provider()
            return float(width), float(height)
        return self._width, self._height

    def _view_size(self) -> tuple[float, float]:
        """영상 한 장이 그려지는 화면 크기. 좌우 비교는 한쪽 폭"""
        width, height = self._frame_size()
        if self._side:
            half = (width - SIDE_GAP_PX) / 2
            return max(half, 0.0), height
        return width, height

    def _local_view_point(self, x: float, y: float) -> tuple[float, float]:
        """좌우 비교에서 오른쪽 화면 좌표를 그 화면 기준으로 옮김"""
        width, _height = self._frame_size()
        if self._side:
            half = (width - SIDE_GAP_PX) / 2
            if x > half:
                return x - half - SIDE_GAP_PX, y
        return x, y

    def _limit_size(self) -> tuple[int, int] | None:
        """이동 제한과 최소 배율에 쓰는 크기. 여백 표시 모드면 원본 전체 크기"""
        if self._frame.margin:
            return self._frame.full
        return self._frame.base

    def _min_scale(self) -> float:
        """허용하는 최소 배율. 여백 표시 모드면 원본 전체가 화면에 들어오는 배율까지 넓힘"""
        dimensions = self._limit_size()
        if not self._frame.margin or dimensions is None:
            return MIN_SCALE
        view_width, view_height = self._view_size()
        return min(MIN_SCALE, fit_scale(view_width, view_height, dimensions[0], dimensions[1]))

    def _clamped(self, transform: ViewTransform) -> ViewTransform:
        """현재 모드의 이동 제한 안으로 배율과 오프셋을 맞춤"""
        dimensions = self._limit_size()
        if dimensions is None:
            return transform
        view_width, view_height = self._view_size()
        clamped = clamp_transform(
            self._to_full_transform(transform),
            dimensions[0],
            dimensions[1],
            view_width,
            view_height,
            min_scale=self._min_scale(),
        )
        return self._from_full_transform(clamped)

    def _to_full_transform(self, transform: ViewTransform) -> ViewTransform:
        """자를 사각형 기준 오프셋을 원본 전체 기준 오프셋으로 옮김

        - 이동 제한은 원본 전체 사각형에 걸어야 화면 밖 여백까지 끌어 볼 수 있음
        """
        crop = self._frame.crop
        if not self._frame.margin or crop is None:
            return transform
        return ViewTransform(
            scale=transform.scale,
            offset_x=transform.offset_x - crop.x() * transform.scale,
            offset_y=transform.offset_y - crop.y() * transform.scale,
        )

    def _from_full_transform(self, transform: ViewTransform) -> ViewTransform:
        """원본 전체 기준 오프셋을 다시 자를 사각형 기준으로 되돌림"""
        crop = self._frame.crop
        if not self._frame.margin or crop is None:
            return transform
        return ViewTransform(
            scale=transform.scale,
            offset_x=transform.offset_x + crop.x() * transform.scale,
            offset_y=transform.offset_y + crop.y() * transform.scale,
        )


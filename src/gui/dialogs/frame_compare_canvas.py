"""전후 비교 캔버스: 분할선, 즉시 전환, 좌우 비교 3모드의 프레임 그리기와 확대, 이동 조작

- 확대 배율과 오프셋 계산은 `frame_compare.py` 순수 함수를 재사용
- 좌우 비교는 같은 배율과 픽셀 위치를 두 화면에 함께 적용해 동기화함
- 재생 중 YUV420P/NV12 프레임은 `QOpenGLWidget` 위 GPU 셰이더로 직접 그려 CPU 변환 비용을 없앰
- GL 컨텍스트가 없거나 정지 이미지, 미지원 포맷이면 기존 `QPainter` 경로로 폴백
- 색은 팔레트 토큰만 씀
"""

from __future__ import annotations

import time

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QImage,
    QMouseEvent,
    QOpenGLContext,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QWheelEvent,
)
from PyQt6.QtMultimedia import QVideoFrame
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtWidgets import QLabel, QWidget

from src.core.analysis.frame_compare import (
    MIN_SCALE,
    ZOOM_FIT,
    ViewTransform,
    clamp_transform,
    fit_scale,
    fit_transform,
    format_percent,
    split_ratio_for_x,
    step_zoom,
    to_display_scale,
    to_draw_scale,
    wheel_zoom_factor,
    zoom_around,
    zoom_preset_scale,
)
from src.core.settings.ui_state import (
    DEFAULT_COMPARE_MAGNIFY_FILTER,
    DEFAULT_PREVIEW_BACKGROUND,
)
from src.gui.constants import CORNER_RADIUS_MEDIUM_PX
from src.gui.dialogs.frame_compare_gl import (
    SLOT_COMPARED,
    SLOT_ORIGINAL,
    CompareGLRenderer,
    framebuffer_logical_size,
    is_gl_supported_frame,
    magnify_paint_smooth,
)
from src.gui.dialogs.frame_compare_player import FramePayload, frame_display_size
from src.gui.media_stage import (
    make_outline_pen,
    stage_color,
    stage_frame_rect,
    stage_outline_rect,
)
from src.gui.styles.palettes import DARK_PALETTE, ThemePalette

MODE_SPLIT: str = "split"
MODE_TOGGLE: str = "toggle"
MODE_SIDE: str = "side"
MODES: tuple[str, ...] = (MODE_SPLIT, MODE_TOGGLE, MODE_SIDE)
DIVIDER_GRAB_PX: int = 14
GRIP_WIDTH_PX: int = 6
GRIP_HEIGHT_PX: int = 44
SIDE_GAP_PX: int = 1
LABEL_MARGIN_PX: int = 10
GRIP_OPACITY: float = 0.62
LABEL_RADIUS_PX: int = CORNER_RADIUS_MEDIUM_PX
_TRANSPARENT = Qt.WidgetAttribute.WA_TransparentForMouseEvents


class FrameCompareCanvas(QOpenGLWidget):
    """원본과 비교 대상 프레임을 3모드로 그리는 캔버스

    - 분할선 모드는 선 위 드래그로 나눈 위치를, 그 밖은 좌클릭 드래그로 화면을 옮김
    - 즉시 전환 모드는 마우스를 누르고 있는 동안 원본을 보여 줌
    - 휠은 커서 아래 지점을 고정한 채 배율을 바꿈
    """

    scale_changed = pyqtSignal(float)
    side_changed = pyqtSignal(bool)
    zoomed_manually = pyqtSignal()
    # - 새 디코딩 프레임을 실제로 그린 `paintEvent`의 소요 시간(초). 재생 엔진이 이 값으로
    #   벽시계 갱신 간격을 정해, 4K 변환이 UI 스레드를 독점하지 않게 함
    frame_painted = pyqtSignal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FrameCompareCanvas")
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._palette: ThemePalette = DARK_PALETTE
        # - 영상 뒤 배경 색과 바깥 경계 점선은 미리 보기 설정을 그대로 따름
        self._background: str = DEFAULT_PREVIEW_BACKGROUND
        self._frame_outline: bool = False
        # - 100% 이상으로 확대할 때 프레임을 그리는 방식. 설정 값을 뷰가 넘겨 줌
        self._magnify_filter: str = DEFAULT_COMPARE_MAGNIFY_FILTER
        # - 그릴 한 장은 재생 중이면 디코딩 프레임, 정지 화면이면 이미지를 담은 페이로드
        self._original: FramePayload | None = None
        self._compared: FramePayload | None = None
        # - GL 텍스처 슬롯 캐시 무효화용 세대 번호. 프레임 교체 시에만 올려 정적 다시 그리기에서 업로드를 생략
        self._original_gen: int = 0
        self._compared_gen: int = 0
        self._gl_renderer: CompareGLRenderer = CompareGLRenderer()
        self._gl_context_connected: QOpenGLContext | None = None
        # - 새 디코딩 프레임을 받아 아직 그리지 않았는지. 다음 그리기 한 번만 시간을 재 알림
        self._pending_frame_paint: bool = False
        # - 원본에서 그릴 사각형. 재생 중 프레임을 미리 잘라 복사하지 않고 그릴 때 이 영역만 씀
        self._original_crop: QRect | None = None
        self._mode: str = MODE_SPLIT
        self._transform: ViewTransform = ViewTransform(scale=1.0, offset_x=0.0, offset_y=0.0)
        self._fit_mode: bool = True
        self._divider: float = 0.5
        self._mouse_peek: bool = False
        self._pinned_original: bool = False
        self._dragging: str | None = None
        self._pan_origin: tuple[QPointF, float, float] | None = None
        # - 접힌 상단 조작 바가 오버레이로 떠 있을 때 라벨이 겹치지 않도록 내리는 여백
        self._top_inset: int = 0
        self._left_label: QLabel = self._make_label("원본")
        self._right_label: QLabel = self._make_label("")
        self._center_badge: QLabel = self._make_label("원본")
        self._sync_label_visibility()

    def _make_label(self, text: str) -> QLabel:
        label = QLabel(text, self)
        label.setAttribute(_TRANSPARENT, True)
        label.hide()
        return label

    def apply_stage_style(self, palette: ThemePalette, background: str, outline: bool) -> None:
        """팔레트와 영상 뒤 배경 색, 바깥 경계 점선 표시를 함께 맞춤

        - 라벨 색은 팔레트만 따르므로 팔레트 적용도 함께 부름
        - 점선 표시가 바뀌면 여백 표시 모드도 바뀌므로 이동 제한 안으로 다시 맞춤
        """
        margin_changed = outline != self._frame_outline
        self._background = background
        self._frame_outline = outline
        if margin_changed:
            self._transform = self._clamped(self._transform)
        self.apply_palette(palette)

    def set_magnify_filter(self, magnify_filter: str) -> None:
        """100% 이상으로 확대할 때의 그리기 방식을 바꾸고 프레임을 다시 읽지 않고 다시 그림"""
        if magnify_filter == self._magnify_filter:
            return
        self._magnify_filter = magnify_filter
        self.update()

    def magnify_filter(self) -> str:
        """지금 100% 이상 확대에 쓰는 그리기 방식"""
        return self._magnify_filter

    def apply_palette(self, palette: ThemePalette) -> None:
        """팔레트 토큰으로 바탕과 라벨 색을 맞춤

        - 라벨은 검은 레터박스 위에서도 읽히도록 미리 보기 토스트와 같은 다크 반투명 HUD로 칠함
        """
        self._palette = palette
        style = (
            f"QLabel {{ background: {palette.media_hud_bg}; border: 1px solid {palette.media_track};"
            f" color: {palette.media_fg}; border-radius: {LABEL_RADIUS_PX}px;"
            f" padding: 3px 10px; font-weight: 600; }}"
        )
        for label in (self._left_label, self._right_label, self._center_badge):
            label.setStyleSheet(style)
        self.update()

    def set_images(
        self,
        original: FramePayload | QImage | None,
        compared: FramePayload | QImage | None,
        *,
        reset_view: bool = False,
        crop: QRect | None = None,
    ) -> None:
        """원본과 비교 대상 한 장, 원본에서 그릴 사각형을 바꿈

        - 재생 중이면 디코딩 프레임을, 정지 화면이면 이미지를 받아 페이로드로 맞춤
        - `crop`이 있으면 `original`은 자르지 않은 원본이고 이 사각형만 대상 사각형에 그림
        - 새 영상이거나 기준 프레임 해상도가 바뀔 때만 맞춤으로 다시 맞춤
        - 같은 영상의 시점, 대상 전환은 현재 배율과 오프셋을 화면 범위 안에서 유지
        """
        original_payload = FramePayload.coerce(original)
        compared_payload = FramePayload.coerce(compared)
        # - 디코딩 프레임을 받았을 때만 다음 그리기의 시간을 잼. 정지 이미지나 크기 변경
        #   같은 다시 그리기는 캐시된 화면이라 비용이 작아 평균을 흐리므로 제외
        self._pending_frame_paint = any(
            payload is not None and payload.is_frame() for payload in (original_payload, compared_payload)
        )
        previous_size = self._reference_size(self._original, self._compared)
        self._original_crop = self._valid_crop(original_payload, crop)
        self._original = original_payload
        self._compared = compared_payload
        self._original_gen += 1
        self._compared_gen += 1
        new_size = self._reference_size(original_payload, compared_payload)
        if reset_view or previous_size is None or new_size is None or previous_size != new_size:
            self.fit()
            return
        self._transform = self._clamped(self._transform)
        self.update()

    def _clamped(self, transform: ViewTransform) -> ViewTransform:
        """현재 모드의 이동 제한 안으로 배율과 오프셋을 맞춤

        - 여백 표시 모드면 원본 전체 사각형으로 제한해 화면 밖 여백까지 끌어 볼 수 있게 함
        """
        dimensions = self._limit_dimensions()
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

    def _valid_crop(self, original: FramePayload | None, crop: QRect | None) -> QRect | None:
        """원본 프레임 안에 들어가는 사각형만 채택. 벗어나면 잘라내지 않음"""
        if crop is None or original is None or crop.isEmpty():
            return None
        if crop.x() < 0 or crop.y() < 0 or crop.right() >= original.width() or crop.bottom() >= original.height():
            return None
        return crop

    def _margin_mode(self) -> bool:
        """여백 표시 모드인지: 경계 점선이 켜지고 결과 비교 원본에 자를 사각형이 있을 때

        - 점선이 꺼져 있으면 지금처럼 원본을 자른 영역만 그려 화면이 바뀌지 않음
        """
        return self._frame_outline and self._original_crop is not None and self._original is not None

    def _reference_size(self, original: FramePayload | None, compared: FramePayload | None) -> tuple[int, int] | None:
        """두 프레임이 겹쳐 그려질 기준 크기. 원본의 그릴 사각형을 먼저 쓰고 없으면 한 장 크기"""
        if original is not None and self._original_crop is not None:
            return self._original_crop.width(), self._original_crop.height()
        payload = original if original is not None else compared
        return None if payload is None else (payload.width(), payload.height())

    def _reference_dimensions(self) -> tuple[int, int] | None:
        """지금 두 프레임이 그려지는 기준 크기. 배율, 이동 제한, 맞춤도 이 크기를 씀"""
        return self._reference_size(self._original, self._compared)

    def _limit_dimensions(self) -> tuple[int, int] | None:
        """이동 제한과 최소 배율에 쓰는 크기. 여백 표시 모드면 원본 전체 크기"""
        if self._margin_mode():
            original = self._original
            if original is not None:
                return original.width(), original.height()
        return self._reference_dimensions()

    def _min_scale(self) -> float:
        """허용하는 최소 배율. 여백 표시 모드면 원본 전체가 화면에 들어오는 배율까지 넓힘"""
        dimensions = self._limit_dimensions()
        if not self._margin_mode() or dimensions is None:
            return MIN_SCALE
        view_width, view_height = self._view_size()
        return min(MIN_SCALE, fit_scale(view_width, view_height, dimensions[0], dimensions[1]))

    def _margin_offset(self) -> tuple[float, float]:
        """여백 표시 모드에서 원본 전체를 그릴 때 기준 사각형 왼쪽 위에서 밀리는 거리

        - 자를 사각형의 왼쪽 위가 기준 사각형 자리에 오도록 원본 전체를 옮김
        """
        crop = self._original_crop
        if crop is None:
            return 0.0, 0.0
        return -crop.x() * self._transform.scale, -crop.y() * self._transform.scale

    def _to_full_transform(self, transform: ViewTransform) -> ViewTransform:
        """자를 사각형 기준 오프셋을 원본 전체 기준 오프셋으로 옮김

        - 이동 제한은 원본 전체 사각형에 걸어야 화면 밖 여백까지 끌어 볼 수 있음
        """
        crop = self._original_crop
        if not self._margin_mode() or crop is None:
            return transform
        return ViewTransform(
            scale=transform.scale,
            offset_x=transform.offset_x - crop.x() * transform.scale,
            offset_y=transform.offset_y - crop.y() * transform.scale,
        )

    def _from_full_transform(self, transform: ViewTransform) -> ViewTransform:
        """원본 전체 기준 오프셋을 다시 자를 사각형 기준으로 되돌림"""
        crop = self._original_crop
        if not self._margin_mode() or crop is None:
            return transform
        return ViewTransform(
            scale=transform.scale,
            offset_x=transform.offset_x + crop.x() * transform.scale,
            offset_y=transform.offset_y + crop.y() * transform.scale,
        )

    def set_labels(self, original: str, compared: str, compared_tooltip: str) -> None:
        """좌우 비교 라벨 문구와 축소 비교 풀이 툴팁"""
        self._left_label.setText(original)
        self._right_label.setText(compared)
        self._right_label.setToolTip(compared_tooltip)
        self._sync_label_visibility()

    def set_mode(self, mode: str) -> None:
        """비교 모드를 바꾸고 임시 표시와 드래그를 끝냄"""
        if mode not in MODES or mode == self._mode:
            return
        self._mode = mode
        self._dragging = None
        self._pan_origin = None
        self._set_mouse_peek(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor if mode == MODE_TOGGLE else Qt.CursorShape.OpenHandCursor)
        self._sync_label_visibility()
        self.update()

    def mode(self) -> str:
        """현재 비교 모드"""
        return self._mode

    def set_original_pinned(self, pinned: bool) -> None:
        """즉시 전환 모드에서 C 키로 고정한 원본 표시 상태"""
        self._pinned_original = pinned
        self._emit_side()

    def original_pinned(self) -> bool:
        """C 키로 원본을 고정해 보는 중인지"""
        return self._pinned_original

    def set_peek(self, show_original: bool) -> None:
        """마우스를 누르고 있는 동안의 원본 표시 상태"""
        self._set_mouse_peek(show_original)

    def showing_original(self) -> bool:
        """지금 원본을 보여 주는지"""
        return self._mouse_peek or self._pinned_original

    def split_ratio(self) -> float:
        """분할선 위치 비율"""
        return self._divider

    def set_split_ratio(self, ratio: float) -> None:
        """분할선 위치 비율을 범위 안으로 맞춤"""
        width = max(self.width(), 1)
        self._divider = split_ratio_for_x(ratio * width, width)
        self.update()

    def scale(self) -> float:
        """현재 화면 표시 배율. 100%면 원본 화소 1개를 장치 화소 1개로 그림"""
        return to_display_scale(self._transform.scale, self.devicePixelRatioF())

    def _stage_fill_rect(self) -> QRectF:
        """배경을 채울 논리 사각형. 프레임버퍼의 마지막 장치 화소 열/행까지 덮음

        - 소수 화면 배율에서는 위젯 논리 크기에 배율을 곱한 값이 정수가 아니어서
          `self.rect()`만 채우면 오른쪽과 아래에 장치 화소 한 줄이 채워지지 않고
          이전 영상 화소가 남음
        """
        width, height = framebuffer_logical_size(
            float(self.width()), float(self.height()), self.devicePixelRatioF()
        )
        return QRectF(0.0, 0.0, width, height)

    def has_image(self) -> bool:
        """표시 중인 프레임이 있는지"""
        return self._original is not None or self._compared is not None

    def clear_images(self) -> None:
        """표시 중인 두 프레임을 지워 빈 화면으로 되돌림

        - 새 영상을 열 때 이전 영상의 프레임이 새 제목 아래 남지 않게 함
        """
        if self._original is None and self._compared is None:
            return
        self._original = None
        self._compared = None
        self._original_crop = None
        self._original_gen += 1
        self._compared_gen += 1
        self._gl_renderer.invalidate_slots()
        self._pending_frame_paint = False
        self.update()

    def fit(self) -> None:
        """영상 전체가 보이도록 맞춤. 이후 창 크기 변경에도 맞춤을 유지"""
        self._fit_mode = True
        self._recompute_fit(emit=True)

    def apply_zoom_preset(self, preset: str) -> None:
        """배율 버튼의 배율을 화면 가운데 기준으로 적용"""
        dimensions = self._reference_dimensions()
        if dimensions is None:
            return
        view_width, view_height = self._view_size()
        dpr = self.devicePixelRatioF()
        draw_scale = zoom_preset_scale(preset, view_width, view_height, dimensions[0], dimensions[1], dpr)
        self._fit_mode = preset == ZOOM_FIT
        if preset == ZOOM_FIT:
            self._recompute_fit(emit=True)
            return
        self._zoom_to(to_display_scale(draw_scale, dpr))

    def apply_zoom_scale(self, scale: float) -> bool:
        """지정 표시 배율을 화면 가운데 기준으로 적용. 표시할 프레임이 없으면 거짓"""
        if self._primary_payload() is None:
            return False
        self._zoom_to(scale)
        return True

    def zoom_step(self, direction: int) -> None:
        """+/- 단계 확대, 축소"""
        self._zoom_to(step_zoom(self.scale(), direction, self._min_scale()))

    def percent_text(self) -> str:
        """현재 배율 퍼센트 문구"""
        return format_percent(self.scale())

    def _zoom_to(self, target: float) -> None:
        """표시 배율을 화면 가운데 기준으로 적용

        - 여백 표시 모드에서는 원본 전체 사각형 자리에서 배율을 바꾼 뒤 화면 변환으로 되돌림
        """
        dimensions = self._limit_dimensions()
        if dimensions is None:
            return
        view_width, view_height = self._view_size()
        current = self._transform.scale if self._transform.scale > 0 else 1.0
        target_draw = to_draw_scale(target, self.devicePixelRatioF())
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
        self.scale_changed.emit(self.scale())
        self.update()

    def _primary_payload(self) -> FramePayload | None:
        return self._original if self._original is not None else self._compared

    def _view_size(self) -> tuple[float, float]:
        """영상 한 장이 그려지는 화면 크기. 좌우 비교는 한쪽 폭"""
        if self._mode == MODE_SIDE:
            half = (self.width() - SIDE_GAP_PX) / 2
            return max(half, 0.0), float(self.height())
        return float(self.width()), float(self.height())

    def _recompute_fit(self, *, emit: bool) -> None:
        dimensions = self._reference_dimensions()
        if dimensions is None:
            return
        view_width, view_height = self._view_size()
        self._transform = fit_transform(view_width, view_height, dimensions[0], dimensions[1])
        if emit:
            self.scale_changed.emit(self.scale())
        self.update()

    def _set_mouse_peek(self, show_original: bool) -> None:
        if self._mouse_peek == show_original:
            return
        self._mouse_peek = show_original
        self._emit_side()

    def _emit_side(self) -> None:
        self.side_changed.emit(self.showing_original())
        self._sync_label_visibility()
        self.update()

    def _sync_label_visibility(self) -> None:
        split = self._mode == MODE_SPLIT
        side = self._mode == MODE_SIDE
        toggle = self._mode == MODE_TOGGLE
        self._left_label.setVisible(split or side)
        self._right_label.setVisible(split or side)
        self._center_badge.setVisible(toggle)

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        """창 크기가 바뀌면 맞춤 배율을 다시 계산하거나 현재 배율을 화면 안으로 제한"""
        super().resizeEvent(event)
        dimensions = self._reference_dimensions()
        if dimensions is None:
            return
        view_width, view_height = self._view_size()
        if self._fit_mode:
            self._transform = fit_transform(view_width, view_height, dimensions[0], dimensions[1])
            self.scale_changed.emit(self.scale())
        else:
            self._transform = self._clamped(self._transform)
        self.update()

    def set_top_inset(self, inset_px: int) -> None:
        """상단 오버레이가 보일 때 원본, 비교 라벨을 그만큼 아래로 비켜 놓음"""
        inset = max(0, inset_px)
        if inset == self._top_inset:
            return
        self._top_inset = inset
        self._layout_labels()
        self.update()

    def top_inset(self) -> int:
        """상단 오버레이가 라벨과 알림을 내려 놓은 여백"""
        return self._top_inset

    def _layout_labels(self) -> None:
        """모드별 라벨 자리를 잡음

        - 즉시 전환 배지는 1, 3번 모드의 원본 라벨과 같은 좌상단에 두어 상단 가운데 토스트와 겹치지 않게 함
        """
        margin = LABEL_MARGIN_PX
        top = margin + self._top_inset
        for label in (self._left_label, self._right_label, self._center_badge):
            label.adjustSize()
        self._left_label.move(margin, top)
        self._center_badge.move(margin, top)
        if self._mode == MODE_SIDE:
            self._right_label.move(int(self.width() / 2 + SIDE_GAP_PX) + margin, top)
            return
        self._right_label.move(max(margin, self.width() - self._right_label.width() - margin), top)

    def _update_badge_text(self) -> None:
        self._center_badge.setText("원본" if self.showing_original() else self._right_label.text())

    def initializeGL(self) -> None:
        """OpenGL 컨텍스트가 준비되면 셰이더와 슬롯 텍스처를 초기화"""
        context = self.context()
        if context is not None and context is not self._gl_context_connected:
            context.aboutToBeDestroyed.connect(self._cleanup_gl)
            self._gl_context_connected = context
        self._gl_renderer.initialize(context)

    def _cleanup_gl(self) -> None:
        """OpenGL 컨텍스트가 내려가기 전에 할당한 텍스처와 셰이더를 해제"""
        context = self.context()
        if context is not None and context.isValid():
            self.makeCurrent()
            self._gl_renderer.cleanup()
            self.doneCurrent()
        else:
            self._gl_renderer.cleanup()
        self._gl_context_connected = None

    def paintGL(self) -> None:
        """OpenGL 프레임버퍼에 현재 모드의 프레임과 오버레이를 그림"""
        self._paint_canvas(allow_gl=True)

    def paintEvent(self, event: QPaintEvent | None) -> None:
        """OpenGL 컨텍스트가 유효하면 `paintGL`로, 오프스크린 등에서는 소프트웨어 경로로 그림"""
        if self.isValid():
            super().paintEvent(event)
            return
        self._paint_canvas(allow_gl=False)

    def _paint_canvas(self, *, allow_gl: bool) -> None:
        """현재 모드에 맞춰 원본과 비교 대상 프레임, 분할선, 라벨을 그림

        - 새로 받은 디코딩 프레임을 그릴 때는 소요 시간을 재 알림. 비싼 그리기가
          UI 스레드를 오래 잡으면 재생 엔진이 그 값을 받아 갱신 간격을 늘림
        - 지연된 한 번만 재므로 창 크기 변경, 분할선 드래그 같은 다시 그리기는 알리지 않음
        - 배경은 위젯 논리 사각형이 아니라 올림한 장치 화소 전체를 덮는 사각형으로 채움
        """
        measuring = self._pending_frame_paint
        self._pending_frame_paint = False
        started = time.perf_counter() if measuring else 0.0
        painter = QPainter(self)
        painter.fillRect(self._stage_fill_rect(), QColor(stage_color(self._palette, self._background)))
        if self._mode == MODE_SIDE:
            self._paint_side(painter, allow_gl=allow_gl)
        elif self._mode == MODE_TOGGLE:
            showing = self.showing_original()
            payload = self._original if showing else self._compared
            crop = self._original_crop if showing else None
            slot_index = SLOT_ORIGINAL if showing else SLOT_COMPARED
            generation = self._original_gen if showing else self._compared_gen
            origin_x = 0.0
            self._paint_payload(
                painter,
                payload,
                origin_x,
                crop,
                slot_index=slot_index,
                generation=generation,
                allow_gl=allow_gl,
            )
            self._paint_stage_outline(painter, origin_x, show_original_frame=showing)
        else:
            self._paint_split(painter, allow_gl=allow_gl)
        self._update_badge_text()
        self._layout_labels()
        painter.end()
        if measuring:
            self.frame_painted.emit(time.perf_counter() - started)

    def _paint_stage_outline(
        self,
        painter: QPainter,
        origin_x: float,
        *,
        show_original_frame: bool = True,
        original_clip: QRectF | None = None,
    ) -> None:
        """켜져 있으면 지금 그려진 영상 사각형 바깥에 점선을 그림

        - 영상 사각형은 배율과 오프셋으로 정해지므로 확대, 이동, 창 크기 변경을 그대로 따름
        - 여백 표시 모드면 원본이 그려지는 영역 안에서 원본 전체 사각형에도 점선을 그려,
          잘릴 여백의 바깥 경계를 함께 보여 줌
        """
        if not self._frame_outline:
            return
        payload = self._primary_payload()
        if payload is None:
            return
        reference_width, reference_height = self._reference_size(self._original, self._compared) or (
            payload.width(),
            payload.height(),
        )
        painter.setPen(make_outline_pen(self._palette.media_stage_outline))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(
            stage_outline_rect(
                stage_frame_rect(
                    (reference_width, reference_height),
                    self._transform.scale,
                    self._transform.offset_x,
                    self._transform.offset_y,
                    origin_x,
                )
            )
        )
        original = self._original
        if not show_original_frame or not self._margin_mode() or original is None:
            return
        margin_x, margin_y = self._margin_offset()
        if original_clip is not None:
            painter.save()
            painter.setClipRect(original_clip)
        painter.drawRect(
            stage_outline_rect(
                stage_frame_rect(
                    (original.width(), original.height()),
                    self._transform.scale,
                    self._transform.offset_x + margin_x,
                    self._transform.offset_y + margin_y,
                    origin_x,
                )
            )
        )
        if original_clip is not None:
            painter.restore()

    def _paint_side(self, painter: QPainter, *, allow_gl: bool) -> None:
        half = (self.width() - SIDE_GAP_PX) / 2
        left_clip = QRectF(0.0, 0.0, float(int(half)), float(self.height()))
        painter.save()
        painter.setClipRect(0, 0, int(half), self.height())
        self._paint_payload(
            painter,
            self._original,
            0.0,
            self._original_crop,
            slot_index=SLOT_ORIGINAL,
            generation=self._original_gen,
            clip=left_clip,
            allow_gl=allow_gl,
        )
        self._paint_stage_outline(painter, 0.0, original_clip=left_clip)
        painter.restore()
        right_x = half + SIDE_GAP_PX
        right_clip = QRectF(
            float(int(right_x)), 0.0, float(max(self.width() - int(right_x), 0)), float(self.height())
        )
        painter.save()
        painter.setClipRect(int(right_x), 0, self.width(), self.height())
        self._paint_payload(
            painter,
            self._compared,
            right_x,
            slot_index=SLOT_COMPARED,
            generation=self._compared_gen,
            clip=right_clip,
            allow_gl=allow_gl,
        )
        self._paint_stage_outline(painter, right_x, show_original_frame=False)
        painter.restore()
        painter.fillRect(int(half), 0, SIDE_GAP_PX, self.height(), QColor(self._palette.border_subtle))

    def _paint_split(self, painter: QPainter, *, allow_gl: bool) -> None:
        divider_x = self._divider * self.width()
        split_px = int(divider_x)
        left_clip = (
            QRectF(0.0, 0.0, float(split_px), float(self.height())) if self._compared is not None else None
        )
        if left_clip is not None:
            painter.save()
            painter.setClipRect(0, 0, split_px, self.height())
        self._paint_payload(
            painter,
            self._original,
            0.0,
            self._original_crop,
            slot_index=SLOT_ORIGINAL,
            generation=self._original_gen,
            clip=left_clip,
            allow_gl=allow_gl,
        )
        if left_clip is not None:
            painter.restore()
        right_clip = QRectF(float(split_px), 0.0, float(max(self.width() - split_px, 0)), float(self.height()))
        painter.save()
        painter.setClipRect(split_px, 0, self.width(), self.height())
        self._paint_payload(
            painter,
            self._compared,
            0.0,
            slot_index=SLOT_COMPARED,
            generation=self._compared_gen,
            clip=right_clip,
            allow_gl=allow_gl,
        )
        painter.restore()
        # - 두 프레임이 같은 사각형에 겹쳐 그려지므로 점선은 나중에 한 번만 그려 양쪽에서 보이게 함
        # - 여백 표시 모드의 원본 전체 점선은 원본이 보이는 왼쪽 영역 안에서만 그림
        self._paint_stage_outline(painter, 0.0, original_clip=left_clip)
        self._paint_divider(painter, divider_x)

    def _payload_layout(
        self, payload: FramePayload, crop: QRect | None
    ) -> tuple[float, float, float, float, QRect | None]:
        """한 장을 그릴 대상 크기, 기준 사각형에서 밀리는 거리, 남길 크롭

        - 여백 표시 모드의 원본은 자르지 않은 전체를 크롭 자리에 맞춰 밀어 그리고,
          크롭 사각형은 그리기에서 쓰지 않음
        """
        if self._margin_mode() and crop is not None:
            margin_x, margin_y = self._margin_offset()
            return float(payload.width()), float(payload.height()), margin_x, margin_y, None
        reference_width, reference_height = self._reference_size(self._original, self._compared) or (
            payload.width(),
            payload.height(),
        )
        return float(reference_width), float(reference_height), 0.0, 0.0, crop

    def _paint_payload(
        self,
        painter: QPainter,
        payload: FramePayload | None,
        origin_x: float,
        crop: QRect | None = None,
        *,
        slot_index: int = SLOT_ORIGINAL,
        generation: int = 0,
        clip: QRectF | None = None,
        allow_gl: bool = False,
    ) -> None:
        """한 장을 대상 사각형에 그림. GL 지원 재생 프레임은 GPU 셰이더로, 그 밖은 `QPainter`로 그림"""
        if payload is None:
            return
        target_width, target_height, shift_x, shift_y, draw_crop = self._payload_layout(payload, crop)
        if (
            allow_gl
            and payload.frame is not None
            and self._gl_renderer.is_ready()
            and is_gl_supported_frame(payload.frame)
        ):
            target_widget = QRectF(
                origin_x + self._transform.offset_x + shift_x,
                self._transform.offset_y + shift_y,
                target_width * self._transform.scale,
                target_height * self._transform.scale,
            )
            painter.beginNativePainting()
            drawn = self._gl_renderer.draw_frame(
                slot_index=slot_index,
                frame=payload.frame,
                generation=generation,
                target=target_widget,
                clip=clip,
                crop=draw_crop,
                widget_width=float(self.width()),
                widget_height=float(self.height()),
                dpr=self.devicePixelRatioF(),
                scale=self._transform.scale,
                magnify_filter=self._magnify_filter,
            )
            painter.endNativePainting()
            if drawn:
                return
        painter.save()
        # - 100% 미만 축소는 지금처럼 항상 부드럽게 줄임. 100%를 넘겨 확대할 때는 픽셀 그대로만 끄고,
        #   쌍삼차와 란초스는 QPainter가 지원하지 않아 부드럽게(쌍선형)로 대신 그림
        display_scale = self.scale()
        smooth = magnify_paint_smooth(display_scale, self._magnify_filter)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
        painter.translate(
            origin_x + self._transform.offset_x + shift_x, self._transform.offset_y + shift_y
        )
        painter.scale(self._transform.scale, self._transform.scale)
        target = QRectF(0.0, 0.0, target_width, target_height)
        if payload.frame is not None:
            self._paint_frame(painter, payload.frame, target, draw_crop)
        elif payload.image is not None:
            painter.drawImage(target, payload.image, self._source_rect(payload.image, draw_crop))
        painter.restore()

    def _paint_frame(self, painter: QPainter, frame: QVideoFrame, target: QRectF, crop: QRect | None) -> None:
        """디코딩 프레임을 대상 사각형에 직접 그림

        - 크롭이 있으면 그 영역이 대상 사각형에 꼭 차도록 프레임 전체 사각형을 옮겨 그리고
          대상 사각형 밖은 잘라, 이미지 경로의 원본 사각형 그리기와 같은 화소가 됨
        - 비율 유지(`KeepAspectRatio`)를 쓰면 비교 프레임의 화면 비율이 기준 크기와 다를 때
          대상 사각형을 다 채우지 못해 뒤에 깔린 반대쪽 프레임이 비침. 이미지 경로처럼
          대상 사각형을 꼭 채우도록 늘림(`IgnoreAspectRatio`)
        - 클립은 이 메서드 안에서 되돌려, 호출 순서에 기대지 않음
        """
        options = QVideoFrame.PaintOptions()
        options.aspectRatioMode = Qt.AspectRatioMode.IgnoreAspectRatio
        painter.save()
        painter.setClipRect(target, Qt.ClipOperation.IntersectClip)
        if crop is None:
            frame.paint(painter, target, options)
        else:
            # - `paint`는 회전을 반영한 표시 크기로 그리므로 크롭 배율도 그 크기로 계산
            display_width, display_height = frame_display_size(frame)
            scale_x = target.width() / crop.width()
            scale_y = target.height() / crop.height()
            full = QRectF(
                target.left() - crop.x() * scale_x,
                target.top() - crop.y() * scale_y,
                display_width * scale_x,
                display_height * scale_y,
            )
            frame.paint(painter, full, options)
        painter.restore()

    def _source_rect(self, image: QImage, crop: QRect | None) -> QRectF:
        """이미지에서 기준 사각형에 그릴 원본 영역

        - 재생 프레임 경로는 이미지를 쓰지 않으므로, 크롭이 붙은 이미지는 시험과 정지 화면 경로뿐
        """
        if crop is not None:
            return QRectF(float(crop.x()), float(crop.y()), float(crop.width()), float(crop.height()))
        return QRectF(0.0, 0.0, float(image.width()), float(image.height()))

    def _paint_divider(self, painter: QPainter, divider_x: float) -> None:
        pen = QPen(QColor(self._palette.split_divider))
        pen.setWidth(1)
        painter.setPen(pen)
        painter.drawLine(QPointF(divider_x, 0), QPointF(divider_x, self.height()))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._palette.media_fg))
        painter.setOpacity(GRIP_OPACITY)
        painter.drawRoundedRect(
            int(divider_x - GRIP_WIDTH_PX / 2),
            int(self.height() / 2 - GRIP_HEIGHT_PX / 2),
            GRIP_WIDTH_PX,
            GRIP_HEIGHT_PX,
            3,
            3,
        )
        painter.setOpacity(1.0)

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        """분할선 위면 분할선 드래그를, 그 밖은 이동을 시작하고 즉시 전환 모드는 원본을 보여 줌"""
        if event is None or event.button() != Qt.MouseButton.LeftButton:
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        point = event.position()
        if self._mode == MODE_SPLIT and abs(point.x() - self._divider * self.width()) <= DIVIDER_GRAB_PX:
            self._dragging = "divider"
            event.accept()
            return
        if self._mode == MODE_TOGGLE:
            self._set_mouse_peek(True)
        self._dragging = "pan"
        self._pan_origin = (point, self._transform.offset_x, self._transform.offset_y)
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        """분할선 위치나 화면 오프셋을 갱신하고 분할선 근처에서 커서를 바꿈"""
        if event is None:
            return
        point = event.position()
        if self._dragging == "divider":
            self._divider = split_ratio_for_x(point.x(), float(self.width()))
            self.update()
            return
        if self._dragging == "pan" and self._pan_origin is not None:
            dimensions = self._limit_dimensions()
            if dimensions is None:
                return
            origin, start_x, start_y = self._pan_origin
            self._fit_mode = False
            self._transform = self._from_full_transform(
                clamp_transform(
                    self._to_full_transform(
                        ViewTransform(
                            scale=self._transform.scale,
                            offset_x=start_x + (point.x() - origin.x()),
                            offset_y=start_y + (point.y() - origin.y()),
                        )
                    ),
                    dimensions[0],
                    dimensions[1],
                    *self._view_size(),
                    min_scale=self._min_scale(),
                )
            )
            self.update()
            return
        if self._mode == MODE_SPLIT:
            near = abs(point.x() - self._divider * self.width()) <= DIVIDER_GRAB_PX
            self.setCursor(Qt.CursorShape.SizeHorCursor if near else Qt.CursorShape.OpenHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        """즉시 전환 임시 표시를 끝내고 드래그 상태를 푸는 커서로 되돌림"""
        if event is None:
            return
        if self._mouse_peek:
            self._set_mouse_peek(False)
        self._dragging = None
        self._pan_origin = None
        self.setCursor(
            Qt.CursorShape.PointingHandCursor if self._mode == MODE_TOGGLE else Qt.CursorShape.OpenHandCursor
        )

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        """커서 아래 지점을 고정한 채 배율을 바꿈

        - 여백 표시 모드에서는 원본 전체 좌표로 바꾼 뒤 화면 변환으로 되돌려,
          여백 위에서도 같은 지점이 커서 아래에 남음
        """
        if event is None:
            return
        dimensions = self._limit_dimensions()
        if dimensions is None:
            return
        cursor_x, cursor_y = self._local_view_point(event.position())
        view_width, view_height = self._view_size()
        self._fit_mode = False
        self._transform = self._from_full_transform(
            zoom_around(
                self._to_full_transform(self._transform),
                wheel_zoom_factor(event.angleDelta().y()),
                cursor_x=cursor_x,
                cursor_y=cursor_y,
                image_width=dimensions[0],
                image_height=dimensions[1],
                view_width=view_width,
                view_height=view_height,
                min_scale=self._min_scale(),
            )
        )
        self.scale_changed.emit(self.scale())
        self.zoomed_manually.emit()
        self.update()
        event.accept()

    def _local_view_point(self, point: QPointF) -> tuple[float, float]:
        """좌우 비교에서 오른쪽 화면 좌표를 그 화면 기준으로 옮김"""
        if self._mode == MODE_SIDE:
            half = (self.width() - SIDE_GAP_PX) / 2
            if point.x() > half:
                return point.x() - half - SIDE_GAP_PX, point.y()
        return point.x(), point.y()

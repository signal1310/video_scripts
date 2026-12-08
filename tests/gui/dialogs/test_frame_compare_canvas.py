"""전후 비교 캔버스 검증: 맞춤 배율, 3모드 라벨, 분할선 드래그, 이동, 휠 확대와 즉시 전환 표시

- 오프스크린에서 위젯을 띄우고 마우스, 휠 사건을 직접 보냄
"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QMouseEvent, QPainter, QWheelEvent
from PyQt6.QtMultimedia import QVideoFrame
from PyQt6.QtWidgets import QApplication

from src.gui.dialogs.frame_compare_canvas import (
    LABEL_MARGIN_PX,
    MODE_SIDE,
    MODE_SPLIT,
    MODE_TOGGLE,
    SIDE_GAP_PX,
    FrameCompareCanvas,
)
from src.gui.dialogs.frame_compare_player import FramePayload
from src.gui.media_stage import stage_outline_rect
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


def _image(width: int = 200, height: int = 100, color: str = "#FF0000") -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    return image


def _mouse(event_type: QEvent.Type, x: float, y: float, button: Qt.MouseButton) -> QMouseEvent:
    point = QPointF(x, y)
    buttons = Qt.MouseButton.LeftButton if event_type == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton
    return QMouseEvent(
        event_type, point, QPointF(x, y), button, buttons, Qt.KeyboardModifier.NoModifier
    )


def _wheel(x: float, y: float, delta: int) -> QWheelEvent:
    point = QPointF(x, y)
    return QWheelEvent(
        point,
        QPointF(x, y),
        QPoint(0, 0),
        QPoint(0, delta),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )


def _render(canvas: FrameCompareCanvas) -> QImage:
    """캔버스를 같은 크기의 이미지에 그려 픽셀을 확인"""
    target = QImage(canvas.size(), QImage.Format.Format_RGB32)
    target.fill(QColor("#000000"))
    canvas.render(target)
    return target


class CanvasTests(GuiTestCase):
    """캔버스 그리기 상태, 드래그와 확대 조작"""

    def setUp(self) -> None:
        self.canvas = FrameCompareCanvas()
        self.addCleanup(self.canvas.deleteLater)
        self.canvas.resize(400, 200)
        self.canvas.show()
        _APP.processEvents()

    def test_fit_scale_and_percent_follow_the_view_size(self) -> None:
        self.canvas.set_images(_image(), _image(color="#0000FF"))
        self.assertAlmostEqual(self.canvas.scale(), 2.0)
        self.assertEqual(self.canvas.percent_text(), "200%")
        self.canvas.grab()

    def test_modes_switch_corner_labels_and_center_badge(self) -> None:
        self.canvas.set_images(_image(), _image())
        self.canvas.set_labels("원본", "1080p 축소 비교", "축소 풀이")
        self.canvas.set_mode(MODE_SIDE)
        self.assertEqual(self.canvas.mode(), MODE_SIDE)
        self.assertFalse(self.canvas._left_label.isHidden())
        self.assertFalse(self.canvas._right_label.isHidden())
        self.assertTrue(self.canvas._center_badge.isHidden())
        self.assertEqual(self.canvas._right_label.toolTip(), "축소 풀이")
        self.canvas.set_mode(MODE_TOGGLE)
        self.assertTrue(self.canvas._left_label.isHidden())
        self.assertFalse(self.canvas._center_badge.isHidden())
        self.canvas.grab()
        self.canvas.set_mode(MODE_SPLIT)
        self.assertFalse(self.canvas._left_label.isHidden())

    def test_toggle_mode_badge_uses_the_corner_slot(self) -> None:
        """즉시 전환 배지가 상단 가운데 토스트 자리가 아니라 원본 라벨과 같은 좌상단에 놓이는지 검증"""
        self.canvas.set_images(_image(), _image())
        self.canvas.set_labels("원본", "1080p 축소 비교", "축소 풀이")
        self.canvas.set_mode(MODE_TOGGLE)
        self.canvas.grab()
        badge = self.canvas._center_badge
        self.assertEqual((badge.x(), badge.y()), (LABEL_MARGIN_PX, LABEL_MARGIN_PX))
        self.assertLess(badge.x() + badge.width(), self.canvas.width() // 2)

    def test_split_ratio_is_clamped(self) -> None:
        self.canvas.set_split_ratio(0.0)
        self.assertAlmostEqual(self.canvas.split_ratio(), 0.05)
        self.canvas.set_split_ratio(1.0)
        self.assertAlmostEqual(self.canvas.split_ratio(), 0.95)
        self.canvas.set_split_ratio(0.4)
        self.assertAlmostEqual(self.canvas.split_ratio(), 0.4)

    def test_dragging_the_divider_moves_only_the_split(self) -> None:
        self.canvas.set_images(_image(), _image())
        divider_x = self.canvas.split_ratio() * self.canvas.width()
        QApplication.sendEvent(
            self.canvas, _mouse(QEvent.Type.MouseButtonPress, divider_x, 100, Qt.MouseButton.LeftButton)
        )
        QApplication.sendEvent(self.canvas, _mouse(QEvent.Type.MouseMove, 10, 100, Qt.MouseButton.NoButton))
        QApplication.sendEvent(
            self.canvas, _mouse(QEvent.Type.MouseButtonRelease, 10, 100, Qt.MouseButton.NoButton)
        )
        self.assertAlmostEqual(self.canvas.split_ratio(), 0.05)
        self.assertIsNone(self.canvas._dragging)

    def test_pan_moves_the_image_when_zoomed_in_and_clamps(self) -> None:
        self.canvas.set_images(_image(), _image())
        self.canvas.apply_zoom_preset("400")
        self.assertAlmostEqual(self.canvas.scale(), 4.0)
        QApplication.sendEvent(
            self.canvas, _mouse(QEvent.Type.MouseButtonPress, 200, 100, Qt.MouseButton.LeftButton)
        )
        QApplication.sendEvent(self.canvas, _mouse(QEvent.Type.MouseMove, 260, 140, Qt.MouseButton.NoButton))
        QApplication.sendEvent(
            self.canvas, _mouse(QEvent.Type.MouseButtonRelease, 260, 140, Qt.MouseButton.NoButton)
        )
        self.assertLessEqual(self.canvas._transform.offset_x, 0)
        self.assertLessEqual(self.canvas._transform.offset_y, 0)

    def test_toggle_mode_peeks_at_the_original_while_pressed(self) -> None:
        sides: list[bool] = []
        self.canvas.side_changed.connect(sides.append)
        self.canvas.set_images(_image(), _image())
        self.canvas.set_mode(MODE_TOGGLE)
        QApplication.sendEvent(
            self.canvas, _mouse(QEvent.Type.MouseButtonPress, 200, 100, Qt.MouseButton.LeftButton)
        )
        self.assertTrue(self.canvas.showing_original())
        self.canvas.grab()
        QApplication.sendEvent(
            self.canvas, _mouse(QEvent.Type.MouseButtonRelease, 200, 100, Qt.MouseButton.NoButton)
        )
        self.assertFalse(self.canvas.showing_original())
        self.assertEqual(sides, [True, False])
        self.canvas.set_original_pinned(True)
        self.assertTrue(self.canvas.original_pinned())
        self.assertTrue(self.canvas.showing_original())

    def test_wheel_zooms_around_the_cursor_and_side_mode_maps_the_right_pane(self) -> None:
        scales: list[float] = []
        self.canvas.scale_changed.connect(scales.append)
        self.canvas.set_images(_image(), _image())
        self.canvas.set_mode(MODE_SIDE)
        before = self.canvas.scale()
        QApplication.sendEvent(self.canvas, _wheel(350, 100, 120))
        self.assertGreater(self.canvas.scale(), before)
        self.assertTrue(scales)
        half = (self.canvas.width() - 1) / 2
        self.assertAlmostEqual(self.canvas._local_view_point(QPointF(350, 100))[0], 350 - half - 1)

    def test_zoom_presets_and_steps_stay_within_limits(self) -> None:
        self.canvas.set_images(_image(), _image())
        self.canvas.apply_zoom_preset("1")
        self.assertAlmostEqual(self.canvas.scale(), 1.0)
        self.canvas.zoom_step(1)
        self.assertAlmostEqual(self.canvas.scale(), 1.25)
        self.canvas.zoom_step(-1)
        self.assertAlmostEqual(self.canvas.scale(), 1.0)
        self.canvas.apply_zoom_preset("fit")
        self.assertAlmostEqual(self.canvas.scale(), 2.0)

    def test_one_to_one_zoom_uses_one_source_pixel_per_physical_pixel(self) -> None:
        """1:1 배율이 화면 배율만큼 그리기 배율을 나눠 장치 화소 기준 100%가 되는지 검증"""
        self.canvas.set_images(_image(), _image())
        with mock.patch.object(self.canvas, "devicePixelRatioF", return_value=1.5):
            self.canvas.apply_zoom_preset("1")
            # - dpr 1.5에서 1:1은 그리기 배율 1/1.5이고 표시 배율은 1.0
            self.assertAlmostEqual(self.canvas._transform.scale, 1.0 / 1.5)
            self.assertAlmostEqual(self.canvas.scale(), 1.0)
            self.assertEqual(self.canvas.percent_text(), "100%")
            # - 200%는 장치 화소 기준 표시 배율이라 그리기 배율 2/1.5
            self.canvas.apply_zoom_preset("200")
            self.assertAlmostEqual(self.canvas._transform.scale, 2.0 / 1.5)
            self.assertAlmostEqual(self.canvas.scale(), 2.0)
            # - 단계 확대도 표시 배율 기준으로 오르내림
            self.canvas.zoom_step(-1)
            self.assertAlmostEqual(self.canvas.scale(), 2.0 / 1.25)
            # - 지정한 표시 배율은 그리기 배율로 환산해 적용
            self.assertTrue(self.canvas.apply_zoom_scale(4.0))
            self.assertAlmostEqual(self.canvas._transform.scale, 4.0 / 1.5)
            self.assertAlmostEqual(self.canvas.scale(), 4.0)

    def test_one_to_one_zoom_is_unchanged_at_dpr_one(self) -> None:
        """화면 배율 1에서는 1:1 그리기 배율이 1.0으로 그대로인지 검증"""
        self.canvas.set_images(_image(), _image())
        with mock.patch.object(self.canvas, "devicePixelRatioF", return_value=1.0):
            self.canvas.apply_zoom_preset("1")
            self.assertAlmostEqual(self.canvas._transform.scale, 1.0)
            self.assertAlmostEqual(self.canvas.scale(), 1.0)
            self.assertEqual(self.canvas.percent_text(), "100%")

    def test_resize_keeps_fit_mode_and_clamps_manual_zoom(self) -> None:
        self.canvas.set_images(_image(), _image())
        self.canvas.resize(800, 400)
        _APP.processEvents()
        self.assertAlmostEqual(self.canvas.scale(), 4.0)
        self.canvas.apply_zoom_preset("400")
        self.canvas.resize(100, 100)
        _APP.processEvents()
        self.assertGreaterEqual(self.canvas._transform.offset_x, -self.canvas.scale() * 200)

    def test_palette_and_empty_canvas_operations_are_safe(self) -> None:
        self.canvas.apply_palette(LIGHT_PALETTE)
        sheet = self.canvas._left_label.styleSheet()
        self.assertIn(LIGHT_PALETTE.media_hud_bg, sheet)
        self.assertIn(LIGHT_PALETTE.media_track, sheet)
        self.assertIn(LIGHT_PALETTE.media_fg, sheet)
        self.canvas.fit()
        self.canvas.zoom_step(1)
        self.canvas.apply_zoom_preset("400")
        QApplication.sendEvent(self.canvas, _wheel(10, 10, 120))
        self.canvas.set_peek(True)
        self.assertTrue(self.canvas.showing_original())
        self.canvas.set_peek(False)
        self.canvas.grab()

    def test_clearing_images_leaves_an_empty_canvas(self) -> None:
        """프레임을 지우면 다른 영상의 프레임이 남지 않는지 검증"""
        self.canvas.set_images(_image(), _image(color="#0000FF"))
        self.assertTrue(self.canvas.has_image())
        self.canvas.clear_images()
        self.assertFalse(self.canvas.has_image())
        self.canvas.clear_images()
        self.assertFalse(self.canvas.has_image())

    def test_compared_image_fills_the_original_rect_in_all_modes(self) -> None:
        self.canvas.set_images(_image(160, 90, "#00FF00"), _image(80, 45, "#FF0000"))
        self.assertAlmostEqual(self.canvas.scale(), 400 / 160 if 400 / 160 < 200 / 90 else 200 / 90)
        split = _render(self.canvas)
        self.assertGreater(split.pixelColor(355, 189).red(), 200)
        self.canvas.set_mode(MODE_SIDE)
        self.canvas.fit()
        side = _render(self.canvas)
        self.assertGreater(side.pixelColor(387, 150).red(), 200)
        self.canvas.set_mode(MODE_TOGGLE)
        toggle = _render(self.canvas)
        self.assertGreater(toggle.pixelColor(187, 150).red(), 200)

    def test_same_size_frames_keep_zoom_and_pan_until_reset(self) -> None:
        self.canvas.set_images(_image(160, 90), _image(160, 90, "#0000FF"))
        self.canvas.apply_zoom_preset("400")
        QApplication.sendEvent(
            self.canvas, _mouse(QEvent.Type.MouseButtonPress, 200, 100, Qt.MouseButton.LeftButton)
        )
        QApplication.sendEvent(self.canvas, _mouse(QEvent.Type.MouseMove, 250, 130, Qt.MouseButton.NoButton))
        QApplication.sendEvent(
            self.canvas, _mouse(QEvent.Type.MouseButtonRelease, 250, 130, Qt.MouseButton.NoButton)
        )
        before = (self.canvas.scale(), self.canvas._transform.offset_x, self.canvas._transform.offset_y)
        self.canvas.set_images(_image(160, 90), _image(160, 90, "#0000FF"))
        self.assertEqual(
            (self.canvas.scale(), self.canvas._transform.offset_x, self.canvas._transform.offset_y), before
        )
        self.canvas.set_images(_image(80, 45), _image(80, 45, "#0000FF"))
        self.assertTrue(self.canvas._fit_mode)
        self.assertAlmostEqual(self.canvas.scale(), 200 / 45)
        self.canvas.apply_zoom_preset("1")
        self.canvas.set_images(_image(80, 45), _image(80, 45, "#0000FF"), reset_view=True)
        self.assertTrue(self.canvas._fit_mode)
        self.assertAlmostEqual(self.canvas.scale(), 200 / 45)

    def test_side_mode_paints_both_panes(self) -> None:
        self.canvas.set_images(_image(), _image(color="#0000FF"))
        self.canvas.set_mode(MODE_SIDE)
        self.canvas.grab()


class CanvasFramePaintTests(GuiTestCase):
    """재생 디코딩 프레임을 이미지로 바꾸지 않고 직접 그려도 결과가 같은지"""

    def setUp(self) -> None:
        self.canvas = FrameCompareCanvas()
        self.addCleanup(self.canvas.deleteLater)
        self.canvas.resize(400, 200)
        self.canvas.show()
        _APP.processEvents()

    def _marked_image(self) -> QImage:
        """바깥은 파랑, 활성 화면(100,50,200,100) 안쪽은 빨강인 원본 프레임"""
        image = _image(400, 200, "#0000FF")
        painter = QPainter(image)
        painter.fillRect(100, 50, 200, 100, QColor("#FF0000"))
        painter.end()
        return image

    def _frame_draws(self) -> list[QRectF]:
        """직전 그리기에서 프레임이 향한 사각형"""
        draws: list[QRectF] = []
        original_paint = QVideoFrame.paint

        def record(
            frame: QVideoFrame,
            painter: QPainter,
            rect: QRectF,
            options: QVideoFrame.PaintOptions,
        ) -> None:
            draws.append(QRectF(rect))
            original_paint(frame, painter, rect, options)

        with mock.patch.object(QVideoFrame, "paint", record):
            self.canvas.repaint()
        return draws

    def _image_draws(self) -> list[QRectF]:
        """직전 그리기에서 이미지가 향한 대상 사각형"""
        draws: list[QRectF] = []
        original_draw = QPainter.drawImage

        def record(painter: QPainter, target: QRectF, image: QImage, source: QRectF) -> None:
            draws.append(QRectF(target))
            original_draw(painter, target, image, source)

        with mock.patch.object(QPainter, "drawImage", record):
            self.canvas.repaint()
        return draws

    def test_compared_frame_with_a_different_aspect_ratio_fills_the_reference_rect(self) -> None:
        """비교 프레임의 화면 비율이 원본과 다르면 늘려서 대상 사각형을 꼭 채우는지 검증

        - 비율 유지로 그리면 남는 자리에 뒤에 깔린 반대쪽 프레임이 비쳐 화면이 섞임
        """
        full = self._marked_image()
        # - 원본은 400x200(2:1), 비교는 200x200(1:1)이라 기준 크기와 비율이 다름
        compared = _image(200, 200, "#00FF00")
        self.canvas.set_images(
            FramePayload.of_frame(QVideoFrame(full)), FramePayload.of_frame(QVideoFrame(compared))
        )
        frame_image = _render(self.canvas)
        self.canvas.set_images(FramePayload.of_image(full), FramePayload.of_image(compared))
        image_image = _render(self.canvas)
        self.assertEqual(self.canvas._reference_dimensions(), (400, 200))
        for point in ((5, 5), (395, 5), (5, 195), (395, 195), (200, 100)):
            self.assertEqual(
                frame_image.pixelColor(*point),
                image_image.pixelColor(*point),
                f"point {point} differs between the frame and image paths",
            )

    def _drawn_scales(self) -> list[float]:
        """직전 그리기에서 페인터에 적용된 그리기 배율

        - QPainter 경로는 `painter.scale`로 배율을 걸고 원본 사각형을 그리므로,
          이 값에 화면 배율을 곱하면 원본 화소당 장치 화소 수가 됨
        """
        scales: list[float] = []
        original_scale = QPainter.scale

        def record(painter: QPainter, sx: float, sy: float) -> None:
            scales.append(sx)
            original_scale(painter, sx, sy)

        with mock.patch.object(QPainter, "scale", record):
            self.canvas.repaint()
        return scales

    def test_one_to_one_paint_at_dpr_1_5_targets_one_physical_pixel_per_source_pixel(self) -> None:
        """dpr 1.5의 1:1 그리기가 그리기 배율 1/1.5로 나가 원본 화소 1개를 장치 화소 1개에 그리는지 검증

        - 페인터 배율 x 화면 배율이 원본 화소당 장치 화소 수이므로 1이어야 함
        """
        full = self._marked_image()
        compared = _image(400, 200, "#00FF00")
        self.canvas.set_images(FramePayload.of_image(full), FramePayload.of_image(compared))
        with mock.patch.object(self.canvas, "devicePixelRatioF", return_value=1.5):
            self.canvas.apply_zoom_preset("1")
            self.assertAlmostEqual(self.canvas._transform.scale, 1.0 / 1.5)
            scales = self._drawn_scales()
        self.assertEqual(len(scales), 2)
        for scale in scales:
            self.assertAlmostEqual(scale * 1.5, 1.0)
        # - 화면 배율이 1이면 그리기 배율도 1이라 장치 화소 1개당 원본 화소 1개
        with mock.patch.object(self.canvas, "devicePixelRatioF", return_value=1.0):
            self.canvas.apply_zoom_preset("1")
            scales = self._drawn_scales()
        self.assertEqual(len(scales), 2)
        for scale in scales:
            self.assertAlmostEqual(scale, 1.0)

    def test_frame_pair_without_a_crop_draws_the_same_target_as_the_image_pair(self) -> None:
        """크롭이 없으면 프레임이 이미지와 같은 대상 사각형, 같은 기준 크기로 그려지는지 검증"""
        full = self._marked_image()
        compared = _image(200, 100, "#00FF00")
        self.canvas.set_images(
            FramePayload.of_frame(QVideoFrame(full)), FramePayload.of_frame(QVideoFrame(compared))
        )
        frame_reference = self.canvas._reference_dimensions()
        frame_scale = self.canvas.scale()
        frame_draws = self._frame_draws()
        frame_image = _render(self.canvas)
        self.canvas.set_images(FramePayload.of_image(full), FramePayload.of_image(compared))
        self.assertEqual(self.canvas._reference_dimensions(), frame_reference)
        self.assertAlmostEqual(self.canvas.scale(), frame_scale)
        image_draws = self._image_draws()
        image_image = _render(self.canvas)
        self.assertEqual(frame_reference, (400, 200))
        self.assertEqual(len(frame_draws), 2)
        self.assertEqual(frame_draws, image_draws)
        self.assertEqual((frame_draws[0].width(), frame_draws[0].height()), (400.0, 200.0))
        self.assertEqual(frame_image.pixelColor(100, 100), image_image.pixelColor(100, 100))
        self.assertGreater(frame_image.pixelColor(100, 100).red(), 200)

    def test_frame_pair_with_a_crop_covers_the_same_target_as_the_image_pair(self) -> None:
        """크롭이 있으면 프레임의 활성 화면 영역이 이미지 경로와 같은 대상 사각형에 차는지 검증"""
        full = self._marked_image()
        compared = _image(200, 100, "#00FF00")
        crop = QRect(100, 50, 200, 100)
        self.canvas.set_images(
            FramePayload.of_frame(QVideoFrame(full)),
            FramePayload.of_frame(QVideoFrame(compared)),
            crop=crop,
        )
        frame_reference = self.canvas._reference_dimensions()
        frame_draws = self._frame_draws()
        frame_image = _render(self.canvas)
        self.canvas.set_images(
            FramePayload.of_image(full), FramePayload.of_image(compared), crop=crop
        )
        self.assertEqual(self.canvas._reference_dimensions(), frame_reference)
        image_draws = self._image_draws()
        image_image = _render(self.canvas)
        self.assertEqual(frame_reference, (200, 100))
        self.assertEqual(len(frame_draws), 2)
        self.assertEqual(len(image_draws), 2)
        self.assertEqual(self.canvas._reference_dimensions(), (200, 100))
        for target in image_draws:
            # - 이미지 경로의 대상 사각형은 기준 크기 그대로
            self.assertEqual((target.width(), target.height()), (200.0, 100.0))
        # - 원본 쪽만 크롭이 있어 프레임 전체를 옮겨 그리고, 비교 쪽은 프레임 전체를 그대로 그림
        self.assertEqual((frame_draws[0].x(), frame_draws[0].y()), (-100.0, -50.0))
        self.assertEqual((frame_draws[0].width(), frame_draws[0].height()), (400.0, 200.0))
        self.assertEqual((frame_draws[1].x(), frame_draws[1].y()), (0.0, 0.0))
        self.assertEqual((frame_draws[1].width(), frame_draws[1].height()), (200.0, 100.0))
        # - 원본 쪽 프레임 사각형에서 크롭 영역을 떼면 이미지 경로의 대상 사각형과 정확히 겹침
        scale_x = image_draws[0].width() / crop.width()
        scale_y = image_draws[0].height() / crop.height()
        visible = QRectF(
            frame_draws[0].x() + crop.x() * scale_x,
            frame_draws[0].y() + crop.y() * scale_y,
            crop.width() * scale_x,
            crop.height() * scale_y,
        )
        self.assertEqual(visible, image_draws[0])
        self.assertEqual(frame_image.pixelColor(10, 10), image_image.pixelColor(10, 10))
        self.assertEqual(frame_image.pixelColor(390, 190), image_image.pixelColor(390, 190))
        self.assertEqual(frame_image.pixelColor(100, 100), image_image.pixelColor(100, 100))
        self.assertGreater(frame_image.pixelColor(100, 100).red(), 200)


class CanvasFrameModeTests(GuiTestCase):
    """프레임 직접 그리기가 세 모드와 기준 크기, 정지 이미지 경로에서 같은지"""

    def setUp(self) -> None:
        self.canvas = FrameCompareCanvas()
        self.addCleanup(self.canvas.deleteLater)
        self.canvas.resize(400, 200)
        self.canvas.show()
        _APP.processEvents()

    def _marked_image(self) -> QImage:
        image = _image(400, 200, "#0000FF")
        painter = QPainter(image)
        painter.fillRect(100, 50, 200, 100, QColor("#FF0000"))
        painter.end()
        return image

    def test_frame_pair_draws_the_same_pixels_as_the_cropped_copy_in_every_mode(self) -> None:
        """프레임을 직접 그려도 잘라낸 복사본을 그린 화면과 세 모드 모두 같은지 검증

        - 작은 프레임은 맞춤에서 2배로 확대되므로, 화소가 같은지 보려면 픽셀 그대로를 고름
        - 다른 방식은 100%를 넘는 확대에서 부드럽게 그리는 것이 의도된 동작
        """
        full = self._marked_image()
        compared = _image(200, 100, "#00FF00")
        self.canvas.set_magnify_filter("nearest")
        for mode in (MODE_SPLIT, MODE_TOGGLE, MODE_SIDE):
            with self.subTest(mode=mode):
                self.canvas.set_mode(mode)
                self.canvas.fit()
                self.canvas.set_images(
                    FramePayload.of_frame(QVideoFrame(full)),
                    FramePayload.of_frame(QVideoFrame(compared)),
                    crop=QRect(100, 50, 200, 100),
                )
                frame_image = _render(self.canvas)
                self.canvas.set_images(
                    full.copy(100, 50, 200, 100), _image(200, 100, "#00FF00")
                )
                copied = _render(self.canvas)
                differences = [
                    (x, y)
                    for y in range(0, self.canvas.height(), 13)
                    for x in range(0, self.canvas.width(), 13)
                    if frame_image.pixelColor(x, y) != copied.pixelColor(x, y)
                ]
                self.assertEqual(differences, [])
        self.canvas.set_mode(MODE_SPLIT)

    def test_frames_and_images_report_the_same_reference_size(self) -> None:
        """프레임과 이미지 모두 기준 크기와 표시 여부를 같은 방식으로 알려 주는지 검증"""
        full = self._marked_image()
        compared = _image(200, 100, "#00FF00")
        self.canvas.set_images(
            FramePayload.of_frame(QVideoFrame(full)),
            FramePayload.of_frame(QVideoFrame(compared)),
            crop=QRect(100, 50, 200, 100),
        )
        self.assertTrue(self.canvas.has_image())
        self.assertEqual(self.canvas._reference_dimensions(), (200, 100))
        self.canvas.apply_zoom_preset("1")
        self.assertAlmostEqual(self.canvas.scale(), 1.0)
        self.canvas.clear_images()
        self.assertFalse(self.canvas.has_image())
        self.assertIsNone(self.canvas._reference_dimensions())

    def test_image_pairs_without_a_crop_still_reach_the_canvas(self) -> None:
        """정밀 추출 프레임처럼 크롭 없는 이미지 쌍을 그대로 받아 그리는지 검증"""
        self.canvas.set_images(_image(160, 90, "#00FF00"), _image(80, 45, "#FF0000"))
        self.assertIsNone(self.canvas._original_crop)
        self.assertEqual(self.canvas._reference_dimensions(), (160, 90))
        original = self.canvas._original
        assert original is not None
        self.assertFalse(original.is_frame())
        image = _render(self.canvas)
        self.assertGreater(image.pixelColor(355, 189).red(), 200)


class CanvasSourceRectTests(GuiTestCase):
    """활성 화면 사각형을 잘라 복사하지 않고 그릴 때 보이는 결과가 같은지"""

    def setUp(self) -> None:
        self.canvas = FrameCompareCanvas()
        self.addCleanup(self.canvas.deleteLater)
        self.canvas.resize(400, 200)
        self.canvas.show()
        _APP.processEvents()

    def _marked_image(self) -> QImage:
        """바깥은 파랑, 활성 화면(100,50,200,100) 안쪽은 빨강인 원본 프레임"""
        image = _image(400, 200, "#0000FF")
        inner = _image(200, 100, "#FF0000")
        painter = QPainter(image)
        painter.drawImage(100, 50, inner)
        painter.end()
        return image

    def test_crop_source_rect_draws_the_same_pixels_as_a_cropped_copy(self) -> None:
        """잘라낸 복사본을 그릴 때와 같은 화소가 나오는지, 기준 크기와 배율도 같은지 검증"""
        full = self._marked_image()
        self.canvas.set_images(full.copy(100, 50, 200, 100), _image(200, 100, "#00FF00"))
        copied_scale = self.canvas.scale()
        copied = _render(self.canvas)
        self.canvas.set_images(full, _image(200, 100, "#00FF00"), crop=QRect(100, 50, 200, 100))
        self.assertEqual(self.canvas._reference_dimensions(), (200, 100))
        self.assertAlmostEqual(self.canvas.scale(), copied_scale)
        source = _render(self.canvas)
        self.assertEqual(source.size(), copied.size())
        self.assertEqual(source.pixelColor(10, 10), copied.pixelColor(10, 10))
        self.assertEqual(source.pixelColor(390, 190), copied.pixelColor(390, 190))
        self.assertEqual(source.pixelColor(100, 100), copied.pixelColor(100, 100))
        self.assertGreater(source.pixelColor(100, 100).red(), 200)

    def test_crop_reference_size_reaches_every_mode_and_the_stage_outline(self) -> None:
        """좌우 비교, 즉시 전환, 분할선과 바깥 경계 점선이 모두 사각형 크기를 기준으로 쓰는지 검증"""
        full = self._marked_image()
        self.canvas.set_images(full, _image(200, 100, "#00FF00"), crop=QRect(100, 50, 200, 100))
        side_half = (self.canvas.width() - SIDE_GAP_PX) / 2
        for mode, expected in (
            (MODE_SPLIT, 2.0),
            (MODE_TOGGLE, 2.0),
            (MODE_SIDE, min(side_half / 200, 200 / 100)),
        ):
            with self.subTest(mode=mode):
                self.canvas.set_mode(mode)
                self.canvas.fit()
                self.assertAlmostEqual(self.canvas.scale(), expected, places=4)
                self.assertEqual(self.canvas._reference_dimensions(), (200, 100))

    def test_stage_outline_follows_the_crop_rect(self) -> None:
        """바깥 경계 점선이 자르지 않은 원본 크기가 아니라 사각형 크기 자리에 그려지는지 검증"""
        full = self._marked_image()
        self.canvas.set_images(full, _image(200, 100, "#00FF00"), crop=QRect(100, 50, 200, 100))
        self.canvas.apply_stage_style(DARK_PALETTE, "black", True)
        self.canvas.apply_zoom_preset("1")
        _APP.processEvents()
        image = _render(self.canvas)
        outline = QColor(DARK_PALETTE.media_stage_outline)
        transform = self.canvas._transform
        left = round(transform.offset_x)
        top = round(transform.offset_y)
        rows = range(max(0, top - 2), max(1, top))
        top_line = [
            x
            for y in rows
            for x in range(max(0, left), min(image.width(), left + 400))
            if image.pixelColor(x, y).name().upper() == outline.name().upper()
        ]
        self.assertTrue(top_line)
        # - 점선은 원본 400px 폭이 아니라 사각형 200px 폭까지만 그려짐
        self.assertLess(max(top_line), left + 210)

    def test_out_of_range_crop_is_ignored(self) -> None:
        """프레임을 벗어난 사각형은 채택하지 않고 원본 전체를 그리는지 검증"""
        self.canvas.set_images(
            self._marked_image(), _image(200, 100), crop=QRect(300, 150, 200, 100)
        )
        self.assertIsNone(self.canvas._original_crop)
        self.assertEqual(self.canvas._reference_dimensions(), (400, 200))
        self.canvas.grab()


class CanvasMagnifyFilterTests(GuiTestCase):
    """확대 표시 방식이 렌더러로 전달되고 프레임을 다시 읽지 않고 다시 칠하는지"""

    def setUp(self) -> None:
        self.canvas = FrameCompareCanvas()
        self.addCleanup(self.canvas.deleteLater)
        self.canvas.resize(400, 200)
        self.canvas.show()
        _APP.processEvents()

    def _smooth_hints(self) -> list[bool]:
        """직전 그리기에서 SmoothPixmapTransform 힌트로 넘어간 값들"""
        hints: list[bool] = []
        original = QPainter.setRenderHint

        def record(painter: QPainter, hint: QPainter.RenderHint, on: bool = True) -> None:
            if hint == QPainter.RenderHint.SmoothPixmapTransform:
                hints.append(on)
            original(painter, hint, on)

        with mock.patch.object(QPainter, "setRenderHint", record):
            self.canvas.repaint()
        return hints

    def test_canvas_forwards_the_magnify_filter_to_the_renderer(self) -> None:
        """캔버스가 지금 고른 확대 표시 방식을 draw_frame 인자로 넘기는지 검증"""
        self.canvas.set_images(_image(400, 200), _image(400, 200, "#0000FF"))
        # - GL 지원 프레임이 없을 때도 렌더러 호출 인자는 넘어가므로 가짜 렌더러로 확인
        renderer = mock.MagicMock()
        renderer.is_ready.return_value = True
        frame = FramePayload.of_frame(QVideoFrame(_image(400, 200)))
        self.canvas._original = frame
        self.canvas._gl_renderer = renderer
        with mock.patch(
            "src.gui.dialogs.frame_compare_canvas.is_gl_supported_frame", return_value=True
        ):
            self.canvas.set_magnify_filter("lanczos")
            self.assertEqual(self.canvas.magnify_filter(), "lanczos")
            target = QImage(self.canvas.size(), QImage.Format.Format_RGB32)
            painter = QPainter(target)
            try:
                self.canvas._paint_payload(painter, frame, 0.0, allow_gl=True)
            finally:
                painter.end()
        forwarded = [call.kwargs["magnify_filter"] for call in renderer.draw_frame.call_args_list]
        self.assertTrue(forwarded)
        self.assertTrue(all(value == "lanczos" for value in forwarded))

    def test_paused_one_to_one_paint_keeps_the_chosen_magnify_smoothing(self) -> None:
        """정지 화면 1:1 그리기가 확대 표시 방식대로 부드러움 힌트를 거는지 검증

        - GL 경로는 1:1에서도 픽셀 그대로만 최근접이라, QPainter 폴백도 같은 규칙이어야 함
        """
        self.canvas.set_images(_image(400, 200), _image(400, 200, "#0000FF"))
        self.assertAlmostEqual(self.canvas.scale(), 1.0)
        for choice in ("bilinear", "bicubic", "lanczos"):
            with self.subTest(magnify_filter=choice):
                self.canvas.set_magnify_filter(choice)
                hints = self._smooth_hints()
                self.assertTrue(hints)
                self.assertTrue(all(hints))
        self.canvas.set_magnify_filter("nearest")
        hints = self._smooth_hints()
        self.assertTrue(hints)
        self.assertFalse(any(hints))

    def test_changing_the_option_repaints_without_setting_new_images(self) -> None:
        """방식을 바꾸면 새 프레임을 받지 않고 다시 칠하고, 같은 값이면 다시 칠하지 않는지 검증"""
        self.canvas.set_images(_image(400, 200), _image(400, 200, "#0000FF"))
        original = self.canvas._original
        compared = self.canvas._compared
        repaints: list[int] = []
        original_update = self.canvas.update

        def record(*args: object) -> None:
            repaints.append(1)
            original_update(*args)

        self.canvas.update = record
        self.canvas.set_magnify_filter("bilinear")
        self.canvas.set_magnify_filter("bilinear")
        self.canvas.set_magnify_filter("nearest")
        self.assertEqual(len(repaints), 2)
        self.assertIs(self.canvas._original, original)
        self.assertIs(self.canvas._compared, compared)


class CanvasStageTests(GuiTestCase):
    """영상 뒤 배경 색과 바깥 경계 점선이 세 모드 모두에 적용되는지"""

    def setUp(self) -> None:
        self.canvas = FrameCompareCanvas()
        self.addCleanup(self.canvas.deleteLater)
        self.canvas.resize(400, 200)
        self.canvas.show()
        _APP.processEvents()

    def _outside_color(self) -> str:
        """영상 프레임 바로 바깥 픽셀의 색, 맞춤 배율에서 프레임이 화면을 가득 채우므로 여백이 있는 크기로 봄"""
        self.canvas.resize(400, 300)
        _APP.processEvents()
        image = _render(self.canvas)
        return image.pixelColor(2, 2).name().upper()

    def test_stage_fill_rect_covers_the_whole_framebuffer(self) -> None:
        """배경 채움 사각형이 소수 화면 배율에서도 마지막 장치 화소 열/행까지 덮는지 검증

        - 위젯 논리 크기 401x301에 배율을 곱하면 정수가 아니어서, 논리 사각형만 채우면
          올림한 프레임버퍼의 마지막 장치 화소 열/행이 비어 이전 영상이 남음
        """
        fills: list[tuple[float, float]] = []
        original = QPainter.fillRect

        def record(painter: QPainter, rect: QRectF, color: QColor | Qt.GlobalColor) -> None:
            fills.append((rect.width(), rect.height()))
            original(painter, rect, color)

        self.canvas.resize(401, 301)
        _APP.processEvents()
        expected = {
            1.0: (401, 301),
            1.25: (502, 377),
            1.5: (602, 452),
            1.75: (702, 527),
        }
        for dpr, device_size in expected.items():
            with self.subTest(dpr=dpr):
                fills.clear()
                with (
                    mock.patch.object(self.canvas, "devicePixelRatioF", return_value=dpr),
                    mock.patch.object(QPainter, "fillRect", record),
                ):
                    self.canvas.repaint()
                self.assertTrue(fills)
                width, height = fills[0]
                # - 채움 폭/높이에 배율을 곱하면 올림한 장치 크기와 같거나 커야 함
                self.assertGreaterEqual(width * dpr, device_size[0] - 0.5)
                self.assertGreaterEqual(height * dpr, device_size[1] - 0.5)
                self.assertAlmostEqual(width * dpr, device_size[0])
                self.assertAlmostEqual(height * dpr, device_size[1])

    def test_chosen_background_fills_the_area_outside_the_frame(self) -> None:
        self.canvas.set_images(_image(), _image(color="#0000FF"))
        for key, token in (
            ("black", DARK_PALETTE.media_bg),
            ("gray", DARK_PALETTE.media_stage_gray),
            ("white", DARK_PALETTE.media_stage_white),
        ):
            with self.subTest(background=key):
                self.canvas.apply_stage_style(DARK_PALETTE, key, False)
                self.assertEqual(self._outside_color(), QColor(token).name().upper())

    def test_outline_rect_is_the_frame_grown_by_the_line_width_in_every_mode(self) -> None:
        self.canvas.set_images(_image(), _image(color="#0000FF"))
        self.canvas.apply_zoom_preset("1")
        self.canvas.apply_stage_style(DARK_PALETTE, "black", True)
        outline = QColor(DARK_PALETTE.media_stage_outline)
        for mode in (MODE_SPLIT, MODE_TOGGLE, MODE_SIDE):
            with self.subTest(mode=mode):
                self.canvas.set_mode(mode)
                self.canvas.apply_zoom_preset("1")
                _APP.processEvents()
                image = _render(self.canvas)
                transform = self.canvas._transform
                left = transform.offset_x
                top = transform.offset_y
                right = left + 200 * transform.scale
                bottom = top + 100 * transform.scale
                rect = stage_outline_rect(QRectF(left, top, right - left, bottom - top))
                self.assertLess(rect.left(), left)
                self.assertLess(rect.top(), top)
                self.assertGreater(rect.right(), right)
                self.assertGreater(rect.bottom(), bottom)
                # - 점선은 선 사이가 비므로 프레임 위쪽 띠 전체에서 점선 색을 찾음
                rows = range(max(0, round(top) - 2), max(1, round(top)))
                found = any(
                    image.pixelColor(x, y).name().upper() == outline.name().upper()
                    for y in rows
                    for x in range(max(0, round(left)), min(image.width(), round(right)))
                )
                self.assertTrue(found)
                inside = image.pixelColor(round(left) + 2, round(top) + 2)
                self.assertNotEqual(inside.name().upper(), outline.name().upper())


class CanvasMarginModeTests(GuiTestCase):
    """결과 비교에서 원본의 잘린 여백을 함께 보여 주는 표시 검증

    - 오프스크린이라 한글은 판단하지 않고, 기준 크기, 그리기 사각형, 이동 제한과 화소만 잰다
    """

    FULL_WIDTH: int = 400
    FULL_HEIGHT: int = 200
    CROP = QRect(100, 50, 200, 100)

    def setUp(self) -> None:
        self.canvas = FrameCompareCanvas()
        self.addCleanup(self.canvas.deleteLater)
        self.canvas.resize(400, 200)
        self.canvas.show()
        _APP.processEvents()

    def _original(self) -> QImage:
        """바깥 여백은 파랑, 활성 화면은 빨강인 원본 전체 프레임"""
        image = _image(self.FULL_WIDTH, self.FULL_HEIGHT, "#0000FF")
        painter = QPainter(image)
        painter.fillRect(self.CROP, QColor("#FF0000"))
        painter.end()
        return image

    def _load(self, *, outline: bool) -> None:
        self.canvas.apply_stage_style(DARK_PALETTE, "black", outline)
        self.canvas.set_images(
            self._original(), _image(self.CROP.width(), self.CROP.height(), "#00FF00"), crop=self.CROP
        )

    def _image_draws(self) -> list[tuple[QRectF, QRectF]]:
        """직전 그리기의 (대상 사각형, 원본 사각형) 쌍"""
        draws: list[tuple[QRectF, QRectF]] = []
        original_draw = QPainter.drawImage

        def record(painter: QPainter, target: QRectF, image: QImage, source: QRectF) -> None:
            draws.append((QRectF(target), QRectF(source)))
            original_draw(painter, target, image, source)

        with mock.patch.object(QPainter, "drawImage", record):
            self.canvas.repaint()
        return draws

    def _crop_rect(self) -> QRectF:
        """화면 좌표의 활성 화면 사각형"""
        transform = self.canvas._transform
        return QRectF(
            transform.offset_x,
            transform.offset_y,
            self.CROP.width() * transform.scale,
            self.CROP.height() * transform.scale,
        )

    def _full_rect(self) -> QRectF:
        """화면 좌표의 원본 전체 사각형"""
        transform = self.canvas._transform
        return QRectF(
            transform.offset_x - self.CROP.x() * transform.scale,
            transform.offset_y - self.CROP.y() * transform.scale,
            self.FULL_WIDTH * transform.scale,
            self.FULL_HEIGHT * transform.scale,
        )

    def test_outline_off_keeps_drawing_only_the_crop_area(self) -> None:
        self._load(outline=False)
        self.assertEqual(self.canvas._reference_dimensions(), (200, 100))
        draws = self._image_draws()
        self.assertEqual(len(draws), 2)
        for target, _source in draws:
            self.assertEqual((target.width(), target.height()), (200.0, 100.0))
        # - 원본은 잘린 영역만 그리므로 원본 사각형이 크롭과 같음
        source = draws[0][1]
        self.assertEqual(
            (source.x(), source.y(), source.width(), source.height()), (100.0, 50.0, 200.0, 100.0)
        )

    def test_outline_on_draws_the_full_original_and_the_result_inside_the_crop(self) -> None:
        """맞춤에서 활성 화면이 화면을 채우고 원본 전체 사각형은 화면보다 큰지 검증"""
        self._load(outline=True)
        # - 기준 크기는 여백을 뺀 활성 화면 크기 그대로
        self.assertEqual(self.canvas._reference_dimensions(), (200, 100))
        self.assertAlmostEqual(self.canvas.scale(), 2.0)
        targets = [target for target, _source in self._image_draws()]
        self.assertEqual(len(targets), 2)
        # - 원본은 자르지 않은 전체 크기, 결과는 활성 화면 크기로 그려짐
        self.assertEqual(targets[0], QRectF(0.0, 0.0, 400.0, 200.0))
        self.assertEqual(targets[1], QRectF(0.0, 0.0, 200.0, 100.0))
        # - 원본 전체 사각형이 화면보다 커서 여백이 화면 밖으로 넘침
        self.assertGreater(self._full_rect().width(), self.canvas.width())
        self.assertAlmostEqual(self._full_rect().x(), -2.0 * self.CROP.x())

    def test_panning_and_zooming_out_reaches_the_margin(self) -> None:
        """이동 제한과 최소 배율이 원본 전체 크기까지 넓어지는지 검증"""
        self._load(outline=True)
        self.canvas.apply_zoom_preset("fit")
        full_fit = min(
            self.canvas.width() / self.FULL_WIDTH, self.canvas.height() / self.FULL_HEIGHT
        )
        # - 여백 모드에서는 맞춤 배율(2배)보다 더 줄여 원본 전체를 볼 수 있어야 함
        self.assertLess(self.canvas._min_scale(), full_fit + 1e-9)
        self.canvas.apply_zoom_scale(full_fit)
        self.assertAlmostEqual(self.canvas.scale(), full_fit, places=4)
        self.assertAlmostEqual(self._full_rect().x(), 0.0, places=4)
        self.assertAlmostEqual(self._full_rect().y(), 0.0, places=4)
        self.canvas.apply_zoom_preset("400")
        QApplication.sendEvent(
            self.canvas, _mouse(QEvent.Type.MouseButtonPress, 200, 100, Qt.MouseButton.LeftButton)
        )
        QApplication.sendEvent(self.canvas, _mouse(QEvent.Type.MouseMove, 390, 190, Qt.MouseButton.NoButton))
        QApplication.sendEvent(
            self.canvas, _mouse(QEvent.Type.MouseButtonRelease, 390, 190, Qt.MouseButton.NoButton)
        )
        # - 여백은 활성 화면 왼쪽 위 바깥이라 음수 오프셋 쪽으로 끌어 와야 보임
        self.assertLess(self._full_rect().x(), 0.0)

    def test_margin_mode_draws_outlines_for_the_full_frame_and_the_crop(self) -> None:
        """점선이 원본 전체 사각형과 결과 사각형 두 곳에 그려지는지 화소로 검증"""
        self._load(outline=True)
        # - 원본 전체가 화면 안에 들어오는 배율이라 두 점선의 윗변을 모두 볼 수 있음
        self.canvas.apply_zoom_scale(0.5)
        _APP.processEvents()
        image = _render(self.canvas)
        outline = QColor(DARK_PALETTE.media_stage_outline).name().upper()

        def has_line(top: float) -> bool:
            rows = range(max(0, round(top) - 2), max(1, round(top)))
            return any(
                image.pixelColor(x, y).name().upper() == outline
                for y in rows
                for x in range(0, image.width())
            )

        self.assertTrue(has_line(self._full_rect().top()))
        self.assertTrue(has_line(self._crop_rect().top()))

    def test_margin_mode_keeps_the_result_area_empty_in_the_margin_zone(self) -> None:
        """분할선, 즉시 전환, 좌우 비교에서 결과가 활성 화면 크기로만 그려지는지 검증

        - 원본은 자르지 않은 전체 크기로 그려지고, 결과는 활성 화면 크기로만 그려져
          여백 구역에는 결과 화면이 나타나지 않음
        """
        self._load(outline=True)
        self.canvas.apply_zoom_scale(0.5)
        full = QRectF(0.0, 0.0, float(self.FULL_WIDTH), float(self.FULL_HEIGHT))
        crop_size = QRectF(0.0, 0.0, float(self.CROP.width()), float(self.CROP.height()))
        for mode in (MODE_SPLIT, MODE_SIDE):
            with self.subTest(mode=mode):
                self.canvas.set_mode(mode)
                targets = [target for target, _source in self._image_draws()]
                self.assertEqual(targets, [full, crop_size])
        # - 즉시 전환은 한 쪽만 그리므로 원본을 볼 때 여백, 결과를 볼 때 활성 화면만 그려짐
        self.canvas.set_mode(MODE_TOGGLE)
        self.canvas.set_original_pinned(True)
        self.assertEqual([target for target, _source in self._image_draws()], [full])
        self.canvas.set_original_pinned(False)
        self.assertEqual([target for target, _source in self._image_draws()], [crop_size])


class CanvasFramePaintCostTests(GuiTestCase):
    """새 디코딩 프레임을 실제로 그릴 때만 소요 시간을 알리는지"""

    def setUp(self) -> None:
        self.canvas = FrameCompareCanvas()
        self.addCleanup(self.canvas.deleteLater)
        self.canvas.resize(400, 200)
        self.canvas.show()
        _APP.processEvents()
        self.costs: list[float] = []
        self.canvas.frame_painted.connect(self.costs.append)

    def _frame_pair(self) -> tuple[FramePayload, FramePayload]:
        return (
            FramePayload.of_frame(QVideoFrame(_image(color="#FF0000"))),
            FramePayload.of_frame(QVideoFrame(_image(color="#0000FF"))),
        )

    def test_painting_a_new_frame_pair_reports_a_positive_cost_once(self) -> None:
        """새 디코딩 프레임을 그린 한 번만 양의 시간을 알리는지 검증"""
        self.canvas.set_images(*self._frame_pair())
        self.canvas.repaint()
        self.assertEqual(len(self.costs), 1)
        self.assertIsInstance(self.costs[0], float)
        self.assertGreater(self.costs[0], 0.0)
        self.assertLess(self.costs[0], 1.0)

    def test_repainting_the_same_frame_does_not_report_again(self) -> None:
        """새 프레임 없이 다시 그리는 정적 갱신은 알리지 않는지 검증"""
        self.canvas.set_images(*self._frame_pair())
        self.canvas.repaint()
        self.canvas.repaint()
        self.canvas.update()
        _APP.processEvents()
        self.assertEqual(len(self.costs), 1)

    def test_still_image_pairs_never_report_a_cost(self) -> None:
        """정지 이미지 쌍을 그릴 때는 알리지 않는지 검증"""
        self.canvas.set_images(_image(color="#FF0000"), _image(color="#0000FF"))
        self.canvas.repaint()
        self.canvas.repaint()
        self.assertEqual(self.costs, [])

    def test_clearing_images_drops_the_pending_measurement(self) -> None:
        """프레임을 받은 뒤 지우면 다음 그리기가 비용을 알리지 않는지 검증"""
        self.canvas.set_images(*self._frame_pair())
        self.canvas.clear_images()
        self.canvas.repaint()
        self.assertEqual(self.costs, [])


class CanvasGLIntegrationTests(GuiTestCase):
    """`QOpenGLWidget` 수명 주기 메서드와 GPU 셰이더 그리기 경로 검증"""

    def setUp(self) -> None:
        self.canvas = FrameCompareCanvas()
        self.addCleanup(self.canvas.deleteLater)
        self.canvas.resize(400, 200)
        self.canvas.show()
        _APP.processEvents()

    def test_gl_lifecycle_and_shader_dispatch_work_across_modes(self) -> None:
        """초기화, 정리, `paintGL`과 3모드 GPU 셰이더 위임 및 폴백을 오프스크린에서 검증"""
        from PyQt6.QtCore import QSize
        from PyQt6.QtMultimedia import QVideoFrameFormat

        yuv_fmt = QVideoFrameFormat(QSize(16, 8), QVideoFrameFormat.PixelFormat.Format_YUV420P)
        orig = FramePayload.of_frame(QVideoFrame(yuv_fmt))
        comp = FramePayload.of_frame(QVideoFrame(yuv_fmt))
        self.canvas.set_images(orig, comp)

        # - 오프스크린 컨텍스트 없는 상태의 initializeGL, _cleanup_gl은 예외 없이 처리됨
        self.canvas.initializeGL()
        self.canvas._cleanup_gl()

        # - 유효한 컨텍스트가 있을 때 aboutToBeDestroyed 연결과 정리를 검증
        fake_ctx = mock.MagicMock()
        fake_ctx.isValid.return_value = True
        with (
            mock.patch.object(self.canvas, "context", return_value=fake_ctx),
            mock.patch.object(self.canvas, "makeCurrent") as make_cur,
            mock.patch.object(self.canvas, "doneCurrent") as done_cur,
            mock.patch.object(self.canvas._gl_renderer, "initialize", return_value=True) as init_gl,
            mock.patch.object(self.canvas._gl_renderer, "cleanup") as clean_gl,
        ):
            self.canvas.initializeGL()
            init_gl.assert_called_once_with(fake_ctx)
            fake_ctx.aboutToBeDestroyed.connect.assert_called_once_with(self.canvas._cleanup_gl)
            self.canvas._cleanup_gl()
            make_cur.assert_called_once()
            clean_gl.assert_called_once()
            done_cur.assert_called_once()

        # - GL 렌더러가 준비된 상태에서 paintGL이 각 모드의 슬롯을 GPU로 위임하는지 검증
        with (
            mock.patch.object(self.canvas._gl_renderer, "is_ready", return_value=True),
            mock.patch.object(self.canvas._gl_renderer, "draw_frame", return_value=True) as draw_gl,
        ):
            for mode in (MODE_SPLIT, MODE_SIDE, MODE_TOGGLE):
                self.canvas.set_mode(mode)
                self.canvas.paintGL()
            self.assertGreaterEqual(draw_gl.call_count, 5)

        # - draw_frame이 거짓이면 소프트웨어 QVideoFrame.paint 경로로 안전 폴백
        with (
            mock.patch.object(self.canvas._gl_renderer, "is_ready", return_value=True),
            mock.patch.object(self.canvas._gl_renderer, "draw_frame", return_value=False),
            mock.patch.object(self.canvas, "_paint_frame") as sw_paint,
        ):
            self.canvas.set_mode(MODE_SPLIT)
            self.canvas.paintGL()
            self.assertEqual(sw_paint.call_count, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)

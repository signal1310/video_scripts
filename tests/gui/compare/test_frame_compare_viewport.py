"""전후 비교 뷰포트 검증: 맞춤, 수동 배율 유지, 이동 제한, 확대 기준점, 분할 비율, 여백 오프셋

- 위젯 없이 변환 상태만 확인하고, 그리기는 캔버스 테스트가 맡음
"""

import unittest

from PyQt6.QtCore import QRect

from src.gui.compare.frame_compare_viewport import (
    SIDE_GAP_PX,
    FrameCompareViewport,
    ViewportFrame,
)


class ViewportTests(unittest.TestCase):
    """화면 변환 상태와 pan/zoom 전이"""

    def setUp(self) -> None:
        self.viewport = FrameCompareViewport()
        self.viewport.update_layout(width=400, height=200, side=False)
        self.frame = ViewportFrame(base=(200, 100), full=(200, 100))
        self.assertTrue(self.viewport.update_frame(self.frame))

    def test_fit_centers_and_resize_refits_in_fit_mode(self) -> None:
        transform = self.viewport.transform()
        self.assertAlmostEqual(transform.scale, 2.0)
        self.assertAlmostEqual(transform.offset_x, 0.0)
        self.assertAlmostEqual(transform.offset_y, 0.0)
        self.viewport.update_layout(width=800, height=400, side=False)
        self.assertTrue(self.viewport.resize())
        self.assertAlmostEqual(self.viewport.display_scale(1.0), 4.0)

    def test_same_base_size_keeps_manual_zoom_and_new_size_refits(self) -> None:
        self.viewport.apply_preset("400", 1.0)
        self.viewport.update_layout(width=800, height=400, side=False)
        self.assertFalse(self.viewport.resize())
        self.assertAlmostEqual(self.viewport.display_scale(1.0), 4.0)
        self.assertFalse(self.viewport.update_frame(self.frame))
        self.assertAlmostEqual(self.viewport.display_scale(1.0), 4.0)
        self.assertTrue(self.viewport.update_frame(ViewportFrame(base=(80, 45), full=(80, 45))))
        # - 맞춤 배율은 허용 최대 배율에서 멈춤
        self.assertAlmostEqual(self.viewport.transform().scale, 8.0)

    def test_manual_resize_clamps_offsets_without_refitting(self) -> None:
        self.viewport.apply_preset("400", 1.0)
        self.viewport.update_layout(width=100, height=100, side=False)
        self.assertFalse(self.viewport.resize())
        transform = self.viewport.transform()
        self.assertAlmostEqual(transform.scale, 4.0)
        self.assertTrue(-700.0 <= transform.offset_x <= 0.0)
        self.assertTrue(-300.0 <= transform.offset_y <= 0.0)

    def test_wheel_zoom_keeps_the_image_point_under_the_cursor(self) -> None:
        before = self.viewport.transform()
        image_x = (100.0 - before.offset_x) / before.scale
        image_y = (120.0 - before.offset_y) / before.scale
        scale = self.viewport.wheel_zoom(100.0, 120.0, 120.0, 1.0)
        self.assertIsNotNone(scale)
        after = self.viewport.transform()
        self.assertGreater(after.scale, before.scale)
        self.assertAlmostEqual((100.0 - after.offset_x) / after.scale, image_x)
        self.assertAlmostEqual((120.0 - after.offset_y) / after.scale, image_y)


    def test_side_layout_maps_the_right_pane_and_halves_the_view(self) -> None:
        self.viewport.update_layout(width=400, height=200, side=True)
        half = (400 - SIDE_GAP_PX) / 2
        before = self.viewport.transform()
        image_x = (300.0 - half - SIDE_GAP_PX - before.offset_x) / before.scale
        self.viewport.wheel_zoom(300.0, 100.0, 120.0, 1.0)
        after = self.viewport.transform()
        self.assertAlmostEqual((300.0 - half - SIDE_GAP_PX - after.offset_x) / after.scale, image_x)

    def test_pan_clamps_to_the_image_edges_and_ends(self) -> None:
        self.viewport.apply_preset("400", 1.0)
        self.viewport.start_pan(0.0, 0.0)
        self.assertTrue(self.viewport.pan_to(500.0, 400.0))
        transform = self.viewport.transform()
        self.assertAlmostEqual(transform.offset_x, 0.0)
        self.assertAlmostEqual(transform.offset_y, 0.0)
        self.viewport.start_pan(0.0, 0.0)
        self.assertTrue(self.viewport.pan_to(-2000.0, -2000.0))
        transform = self.viewport.transform()
        self.assertAlmostEqual(transform.offset_x, -400.0)
        self.assertAlmostEqual(transform.offset_y, -200.0)
        self.viewport.end_pan()
        self.assertFalse(self.viewport.pan_to(10.0, 10.0))

    def test_margin_mode_offsets_by_the_crop_and_limits_by_the_full_frame(self) -> None:
        crop = QRect(50, 25, 100, 50)
        frame = ViewportFrame(base=(100, 50), full=(200, 100), crop=crop, margin=True)
        self.assertTrue(self.viewport.update_frame(frame))
        self.assertTrue(self.viewport.margin_mode())
        self.assertAlmostEqual(self.viewport.transform().scale, 4.0)
        self.assertEqual(self.viewport.margin_offset(), (-200.0, -100.0))
        self.viewport.zoom_to(0.01, 1.0)
        transform = self.viewport.transform()
        # - 여백 표시에서는 원본 전체가 화면에 들어오는 배율까지 넓혀 가운데에 둠
        self.assertAlmostEqual(transform.scale, 0.05)
        self.assertGreaterEqual(transform.offset_x, 0.0)
        self.assertGreaterEqual(transform.offset_y, 0.0)
        self.assertLessEqual(transform.offset_x + 200 * 0.05, 400.0)

    def test_split_ratio_clamps_and_follows_the_widget_width(self) -> None:
        self.viewport.set_split_ratio(0.0)
        self.assertAlmostEqual(self.viewport.split_ratio(), 0.05)
        self.viewport.set_split_ratio(1.0)
        self.assertAlmostEqual(self.viewport.split_ratio(), 0.95)
        self.viewport.set_split_x(100.0)
        self.assertAlmostEqual(self.viewport.split_ratio(), 0.25)
        self.assertAlmostEqual(self.viewport.split_x(), 100.0)
        self.viewport.update_layout(width=800, height=200, side=False)
        self.assertAlmostEqual(self.viewport.split_x(), 200.0)
        self.viewport.set_split_x(400.0)
        self.assertAlmostEqual(self.viewport.split_ratio(), 0.5)

    def test_reclamp_keeps_the_manual_zoom_and_empty_viewport_is_inert(self) -> None:
        empty = FrameCompareViewport()
        self.assertFalse(empty.fit())
        self.assertFalse(empty.resize())
        self.assertIsNone(empty.apply_preset("1", 1.0))
        self.assertIsNone(empty.zoom_to(2.0, 1.0))
        self.assertIsNone(empty.zoom_steps(1, 1.0))
        self.assertIsNone(empty.wheel_zoom(10.0, 10.0, 120.0, 1.0))
        self.assertFalse(empty.pan_to(10.0, 10.0))
        self.assertEqual(empty.margin_offset(), (0.0, 0.0))
        self.assertAlmostEqual(empty.display_scale(1.0), 1.0)
        self.viewport.apply_preset("400", 1.0)
        self.viewport.reclamp(self.frame)
        self.assertAlmostEqual(self.viewport.display_scale(1.0), 4.0)


if __name__ == "__main__":
    unittest.main()

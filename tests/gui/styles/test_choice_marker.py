"""고른 값 행 왼쪽 막대의 자리와 색을 검증하는 테스트"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication, QWidget

from src.gui.styles.choice_marker import (
    CHOICE_BAR_HEIGHT_PX,
    CHOICE_BAR_INSET_PX,
    CHOICE_BAR_WIDTH_PX,
    choice_bar_color,
    choice_bar_rect,
    paint_choice_bar,
)
from src.gui.styles.icons import get_active_palette
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE

_APP = QApplication.instance() or QApplication([])


def _color_matches(color: QColor, pixel: QColor, tolerance: int = 12) -> bool:
    """두 색이 허용 오차 안에서 같은지 판정"""
    return (
        abs(pixel.red() - color.red()) < tolerance
        and abs(pixel.green() - color.green()) < tolerance
        and abs(pixel.blue() - color.blue()) < tolerance
        and pixel.alpha() > 100
    )


class ChoiceMarkerTests(unittest.TestCase):
    """막대 자리, 색, 그리기 결과를 검증"""

    def test_bar_sits_one_px_inside_and_vertically_centred(self) -> None:
        """막대가 행 배경 안쪽 1px, 세로 가운데에 2x16px로 놓이는지 검증"""
        row = QRect(10, 20, 180, 24)
        rect = choice_bar_rect(row)
        self.assertEqual(rect.left(), row.left() + CHOICE_BAR_INSET_PX)
        self.assertEqual(rect.width(), CHOICE_BAR_WIDTH_PX)
        self.assertEqual(rect.height(), CHOICE_BAR_HEIGHT_PX)
        self.assertEqual(rect.center().y(), row.center().y())

    def test_bar_color_uses_theme_palette_accent_blue(self) -> None:
        """막대 색이 앱 테마 팔레트의 `accent_blue` 토큰을 따르는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            self.assertEqual(
                choice_bar_color(palette).name(), QColor(palette.accent_blue).name()
            )
        self.assertEqual(
            choice_bar_color().name(), QColor(get_active_palette().accent_blue).name()
        )

    def test_paint_draws_accent_pixels_only_inside_the_bar(self) -> None:
        """막대를 그린 그림에서 액센트 픽셀이 막대 자리 밖에 없는지 검증"""
        image = QImage(64, 40, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        row = QRect(4, 8, 56, 24)
        paint_choice_bar(painter, row)
        painter.end()

        accent = choice_bar_color()
        bar = choice_bar_rect(row)
        inside = 0
        outside = 0
        for x in range(image.width()):
            for y in range(image.height()):
                if not _color_matches(accent, image.pixelColor(x, y)):
                    continue
                if bar.contains(x, y):
                    inside += 1
                else:
                    outside += 1
        self.assertGreater(inside, CHOICE_BAR_HEIGHT_PX)
        self.assertEqual(outside, 0)

    def test_widget_row_paints_the_bar_at_its_left_edge(self) -> None:
        """행 위젯 사각형 기준으로도 막대가 왼쪽 안쪽에 그려지는지 검증"""
        widget = QWidget()
        widget.resize(120, 26)
        image = QImage(120, 26, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        paint_choice_bar(painter, widget.rect())
        painter.end()
        bar = choice_bar_rect(widget.rect())
        self.assertGreater(
            sum(
                1
                for x in range(bar.left(), bar.right() + 1)
                for y in range(bar.top(), bar.bottom() + 1)
                if _color_matches(choice_bar_color(), image.pixelColor(x, y))
            ),
            0,
        )
        self.assertEqual(
            sum(
                1
                for x in range(bar.right() + 2, image.width())
                for y in range(image.height())
                if _color_matches(choice_bar_color(), image.pixelColor(x, y))
            ),
            0,
        )


if __name__ == "__main__":
    unittest.main()

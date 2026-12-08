"""라벨, 세로 구분선, 값으로 나뉜 드롭다운 버튼 위젯 검증(색, 크기, 클릭 통과)"""

import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.widgets.label_value_button import (
    DIVIDER_OBJECT,
    NAME_OBJECT,
    VALUE_OBJECT,
    LabelValueButton,
)
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest.mouseClick을 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_mouse_click: Callable[..., None] = QTest.mouseClick


def _icon() -> QIcon:
    pixmap = QPixmap(16, 16)
    pixmap.fill(QColor("#FF0000"))
    return QIcon(pixmap)


class LabelValueButtonTests(GuiTestCase):
    """라벨, 구분선, 값의 배치와 색, 크기 힌트"""

    def setUp(self) -> None:
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        self.button = LabelValueButton(
            "비교", icon_size=16, min_height=28, parent=self.host
        )
        self.addCleanup(self.button.deleteLater)
        self.button.setIcon(_icon())
        self.button.set_value_text("인코딩 결과")
        self.host.resize(400, 100)
        self.host.show()
        _APP.processEvents()

    def _layout_button(self) -> None:
        self.button.resize(self.button.sizeHint())
        _APP.processEvents()

    def test_label_divider_and_value_sit_in_order_inside_the_button(self) -> None:
        self._layout_button()
        name = self.button.name_label.geometry()
        divider = self.button.divider.geometry()
        value = self.button.value_label.geometry()
        self.assertEqual(self.button.name_label.text(), "비교")
        self.assertEqual(self.button.value_label.text(), "인코딩 결과")
        self.assertEqual(self.button.text(), "")
        self.assertEqual(divider.width(), 1)
        self.assertGreater(divider.left(), name.right())
        self.assertLess(divider.left(), value.left())

    def test_children_let_mouse_events_reach_the_button(self) -> None:
        for child in (
            self.button.icon_label,
            self.button.name_label,
            self.button.divider,
            self.button.value_label,
        ):
            self.assertTrue(
                child.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            )

    def test_child_object_names_match_the_style_contract(self) -> None:
        self.assertEqual(self.button.name_label.objectName(), NAME_OBJECT)
        self.assertEqual(self.button.value_label.objectName(), VALUE_OBJECT)
        self.assertEqual(self.button.divider.objectName(), DIVIDER_OBJECT)

    def test_size_hint_follows_the_value_and_keeps_the_minimum_height(self) -> None:
        self._layout_button()
        short = self.button.sizeHint()
        self.button.set_value_text("자동 (1080p)")
        self._layout_button()
        wide = self.button.sizeHint()
        self.assertGreater(wide.width(), short.width())
        self.assertGreaterEqual(short.height(), 28)
        self.assertEqual(self.button.minimumSizeHint(), self.button.sizeHint())

    def test_icon_is_drawn_in_the_icon_label(self) -> None:
        pixmap = self.button.icon_label.pixmap()
        self.assertIsNotNone(pixmap)
        assert pixmap is not None
        self.assertFalse(pixmap.isNull())
        self.assertFalse(self.button.icon().isNull())

    def test_value_takes_the_body_color_and_label_and_divider_stay_dim(self) -> None:
        """라벨은 흐린 색, 값은 본문 색, 구분선은 경계선 색 토큰으로 칠하는지 검증

        - 자식 위젯마다 지정한 색이 QSS가 물려 주는 버튼 글자색을 덮어써야 함
        """
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            self.button.apply_palette(palette)
            self.assertEqual(
                self.button.name_label.styleSheet(), f"color: {palette.media_muted};"
            )
            self.assertEqual(
                self.button.value_label.styleSheet(), f"color: {palette.media_fg};"
            )
            self.assertIn(palette.media_track, self.button.divider.styleSheet())

    def test_disabled_button_dims_the_value(self) -> None:
        """누를 수 없을 때 값도 흐린 색으로 낮추는지 검증"""
        self.button.apply_palette(DARK_PALETTE)
        self.button.setEnabled(False)
        _APP.processEvents()
        self.assertEqual(
            self.button.value_label.styleSheet(), f"color: {DARK_PALETTE.media_muted};"
        )
        self._layout_button()
        image = self.button.grab().toImage()
        colors = {
            QColor(image.pixel(x, y)).name()
            for y in range(image.height())
            for x in range(image.width())
        }
        self.assertNotIn(DARK_PALETTE.media_fg, colors)

    def test_disabled_button_greys_the_icon(self) -> None:
        """아이콘을 자식 라벨로 그려도 비활성일 때 회색 모드로 그리고 다시 켜면 원래대로 돌아오는지 검증"""
        self.button.setIcon(_icon())
        normal = self.button.icon_label.pixmap().toImage().pixelColor(8, 8).name()
        self.button.setEnabled(False)
        _APP.processEvents()
        disabled = self.button.icon_label.pixmap().toImage().pixelColor(8, 8).name()
        self.assertNotEqual(disabled, normal)
        self.button.setEnabled(True)
        _APP.processEvents()
        self.assertEqual(self.button.icon_label.pixmap().toImage().pixelColor(8, 8).name(), normal)

    def test_clicking_the_label_reaches_the_button(self) -> None:
        """라벨이나 값 위를 눌러도 버튼 눌림 신호가 나가는지 검증"""
        self._layout_button()
        clicks: list[bool] = []
        self.button.clicked.connect(lambda _checked=False: clicks.append(True))
        for child in (self.button.name_label, self.button.value_label):
            _send_mouse_click(
                child,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                QPoint(child.width() // 2, child.height() // 2),
            )
            _APP.processEvents()
        self.assertEqual(clicks, [True, True])

    def test_empty_value_still_keeps_the_divider_visible(self) -> None:
        self._layout_button()
        width_with_value = self.button.sizeHint().width()
        self.button.set_value_text("")
        self._layout_button()
        self.assertLess(self.button.sizeHint().width(), width_with_value)
        self.assertFalse(self.button.divider.isHidden())


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""접은 전후 비교에서 하단 재생 바를 겹쳐 띄우고 숨기는 동작 검증"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QEnterEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget

from src.gui.compare.frame_compare_top_bar import OVERLAY_PROPERTY
from src.gui.preview import controls_dock
from src.gui.preview.controls_dock import BOTTOM_HOTZONE_PX, ControlsDock
from src.gui.preview.video_preview_controls import PlaybackControls
from tests._gui_helpers import GuiTestCase

_WIDTH: int = 960
_HEIGHT: int = 540


class ControlsDockTests(GuiTestCase):
    """레이아웃에 붙인 상태와 겹쳐 띄운 상태의 전환"""

    def setUp(self) -> None:
        super().setUp()
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)
        self.surface = QWidget(self.window)
        self.surface.setMouseTracking(True)
        self.controls = PlaybackControls(self.window)
        self.layout = QVBoxLayout(self.window)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)
        self.layout.addWidget(self.surface, 1)
        self.layout.addWidget(self.controls)
        self.dock = ControlsDock(self.window, self.layout, self.controls)
        self.window.resize(_WIDTH, _HEIGHT)
        self.window.show()
        QApplication.processEvents()

    def _move(self, y: int) -> None:
        position = QPointF(10, y)
        event = QMouseEvent(
            QEvent.Type.MouseMove,
            position,
            position,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(self.surface, event)

    def test_floating_gives_the_surface_the_whole_window_and_hides_the_bar(self) -> None:
        """띄우면 재생 바를 레이아웃에서 빼 영상 위젯이 창 높이를 다 씀"""
        self.assertLess(self.surface.height(), _HEIGHT)
        self.dock.set_surface(self.surface)
        QApplication.processEvents()
        self.assertTrue(self.dock.floating)
        self.assertTrue(self.controls.isHidden())
        self.assertEqual(self.layout.indexOf(self.controls), -1)
        self.assertEqual(self.surface.height(), _HEIGHT)
        self.assertTrue(self.controls.property(OVERLAY_PROPERTY))

    def test_docking_again_restores_the_bar_below_the_surface(self) -> None:
        """None을 주면 재생 바를 다시 레이아웃에 붙이고 보임"""
        self.dock.set_surface(self.surface)
        self.dock.set_surface(None)
        QApplication.processEvents()
        self.assertFalse(self.dock.floating)
        self.assertFalse(self.controls.isHidden())
        self.assertGreaterEqual(self.layout.indexOf(self.controls), 0)
        self.assertLess(self.surface.height(), _HEIGHT)
        self.assertFalse(self.controls.property(OVERLAY_PROPERTY))

    def test_pointer_near_the_bottom_edge_reveals_the_bar_over_the_surface(self) -> None:
        """아래 가장자리에 마우스가 오면 창 아래에 겹쳐 보이고, 위쪽에서는 보이지 않음"""
        self.dock.set_surface(self.surface)
        QApplication.processEvents()
        self._move(_HEIGHT // 2)
        self.assertTrue(self.controls.isHidden())
        self._move(_HEIGHT - BOTTOM_HOTZONE_PX + 1)
        self.assertFalse(self.controls.isHidden())
        geometry = self.controls.geometry()
        self.assertEqual((geometry.width(), geometry.y() + geometry.height()), (_WIDTH, _HEIGHT))

    def test_idle_bar_hides_and_busy_bar_stays(self) -> None:
        """마우스가 위에 있거나 조작, 팝업이 이어지면 남기고 아니면 숨김"""
        self.dock.set_surface(self.surface)
        QApplication.processEvents()
        self.dock.reveal()
        over = self.controls.mapToGlobal(QPoint(5, 5))
        away = self.window.mapToGlobal(QPoint(5, 5))
        with mock.patch.object(controls_dock.QCursor, "pos", return_value=over):
            self.dock.hide_if_idle()
        self.assertFalse(self.controls.isHidden())
        with mock.patch.object(controls_dock.QCursor, "pos", return_value=away):
            with mock.patch.object(self.controls, "is_interacting", return_value=True):
                self.dock.hide_if_idle()
            self.assertFalse(self.controls.isHidden())
            self.dock.hide_if_idle()
        self.assertTrue(self.controls.isHidden())

    def test_entering_and_leaving_the_bar_stops_and_restarts_the_timer(self) -> None:
        """재생 바에 들어오면 숨김 시간을 멈추고 나가면 다시 셈"""
        self.dock.set_surface(self.surface)
        self.dock.reveal()
        timer = self.dock._hide_timer
        point = QPointF(1, 1)
        QApplication.sendEvent(self.controls, QEnterEvent(point, point, point))
        self.assertFalse(timer.isActive())
        QApplication.sendEvent(self.controls, QEvent(QEvent.Type.Leave))
        self.assertTrue(timer.isActive())

    def test_docked_bar_ignores_pointer_and_timer_requests(self) -> None:
        """붙인 상태에서는 마우스 위치와 숨김 요청이 재생 바를 바꾸지 않음"""
        self.dock.note_pointer(_HEIGHT)
        self.dock.reveal()
        self.dock.hide_if_idle()
        self.dock.relayout()
        self.assertFalse(self.controls.isHidden())


if __name__ == "__main__":
    unittest.main()

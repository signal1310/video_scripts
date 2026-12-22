"""접은 전후 비교에서 하단 재생 바를 영상 위에 띄우고 숨기는 모듈

- 띄우는 동안에는 재생 바를 레이아웃에서 빼 영상이 창 전체를 쓰고, 아래 가장자리에 마우스가 오면 보임
- 재생 바를 쓰는 중(마우스가 위에 있음, 위치나 음량을 끄는 중, 메뉴나 팝업이 열림)에는 숨기지 않음
- 상단 조작 바의 접힘 오버레이와 같은 자동 숨김 시간과 속성 이름을 씀
"""

from __future__ import annotations

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QTimer
from PyQt6.QtGui import QCursor, QMouseEvent
from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget

from src.gui.compare.frame_compare_top_bar import AUTO_HIDE_MS, OVERLAY_PROPERTY, TOP_HOTZONE_PX
from src.gui.preview.video_preview_controls import PlaybackControls

BOTTOM_HOTZONE_PX: int = TOP_HOTZONE_PX


class ControlsDock(QObject):
    """하단 재생 바를 레이아웃에 붙이거나 영상 위에 겹쳐 띄우는 담당"""

    def __init__(self, window: QWidget, layout: QVBoxLayout, controls: PlaybackControls) -> None:
        super().__init__(window)
        self._window = window
        self._layout = layout
        self._controls = controls
        # - 띄운 상태에서 마우스 움직임을 읽는 영상 위젯. 없으면 레이아웃에 붙은 상태
        self._surface: QWidget | None = None
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(AUTO_HIDE_MS)
        self._hide_timer.timeout.connect(self.hide_if_idle)
        controls.installEventFilter(self)

    @property
    def floating(self) -> bool:
        """재생 바를 영상 위에 띄우는 상태인지"""
        return self._surface is not None

    def set_surface(self, surface: QWidget | None) -> None:
        """영상 위젯을 주면 재생 바를 숨기고 겹침으로 바꾸며, None이면 레이아웃에 다시 붙임"""
        previous = self._surface
        if surface is previous:
            return
        if previous is not None and not sip.isdeleted(previous):
            previous.removeEventFilter(self)
        self._surface = surface
        self._hide_timer.stop()
        self._set_overlay_style(surface is not None)
        if surface is None:
            self._layout.addWidget(self._controls)
            self._controls.show()
            return
        surface.installEventFilter(self)
        if previous is None:
            self._layout.removeWidget(self._controls)
        self._controls.hide()

    def relayout(self) -> None:
        """띄운 상태면 재생 바를 창 아래 가장자리에 맞춤"""
        if not self.floating:
            return
        height = self._controls.sizeHint().height()
        self._controls.setGeometry(0, self._window.height() - height, self._window.width(), height)

    def reveal(self) -> None:
        """띄운 상태의 재생 바를 보이고 자동 숨김 시간을 셈"""
        if not self.floating:
            return
        self.relayout()
        self._controls.show()
        self._controls.raise_()
        self._hide_timer.start()

    def note_pointer(self, window_y: int) -> None:
        """영상 위 마우스 높이로 재생 바를 띄우거나 자동 숨김 시간을 다시 셈"""
        if not self.floating:
            return
        near = window_y >= self._window.height() - BOTTOM_HOTZONE_PX
        if self._controls.isHidden():
            if near:
                self.reveal()
        elif near:
            self._hide_timer.stop()
        else:
            self._hide_timer.start()

    def hide_if_idle(self) -> None:
        """재생 바를 쓰는 중이면 다시 기다리고, 아니면 숨김"""
        if not self.floating:
            return
        if self._in_use():
            self._hide_timer.start()
            return
        self._controls.hide()

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """영상 위 마우스 이동과 재생 바의 마우스 진입, 이탈로 표시를 정함"""
        if a1 is not None and self.floating:
            kind = a1.type()
            if a0 is self._surface and kind == QEvent.Type.MouseMove and isinstance(a1, QMouseEvent):
                surface = self._surface
                if surface is not None:
                    self.note_pointer(surface.mapTo(self._window, a1.position().toPoint()).y())
            elif a0 is self._controls and kind == QEvent.Type.Enter:
                self._hide_timer.stop()
            elif kind == QEvent.Type.Leave and a0 in (self._controls, self._surface) and not self._controls.isHidden():
                self._hide_timer.start()
        return super().eventFilter(a0, a1)

    def _in_use(self) -> bool:
        """마우스가 재생 바 위에 있거나 조작이나 팝업이 이어지는 중인지"""
        local = self._controls.mapFromGlobal(QCursor.pos())
        return (
            self._controls.rect().contains(local)
            or self._controls.is_interacting()
            or QApplication.activePopupWidget() is not None
        )

    def _set_overlay_style(self, overlay: bool) -> None:
        """겹침 상태의 반투명 배경 규칙을 켜거나 끔"""
        self._controls.setProperty(OVERLAY_PROPERTY, overlay)
        style = self._controls.style()
        if style is not None:
            style.unpolish(self._controls)
            style.polish(self._controls)

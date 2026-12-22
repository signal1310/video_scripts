"""전체화면에서 팝업이 보이도록 미리 보기 창을 준비하는 절차 검증"""

import ctypes
import os
import unittest
from ctypes import wintypes
from typing import TYPE_CHECKING, Any, cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtWidgets import QApplication

from src.gui.preview import fullscreen_border
from src.gui.preview.fullscreen_border import (
    FULLSCREEN_BORDER_PROPERTY,
    paint_fullscreen_frame,
    prepare_fullscreen_border,
)
from tests._gui_helpers import GuiTestCase, make_preview_window

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QWidget

_APP = QApplication.instance() or QApplication([])
_WM_NCPAINT: int = 0x0085
_EVENT: bytes = b"windows_generic_MSG"


def _fake_window_rect(_hwnd: object, reference: object) -> int:
    """화면 전체 크기의 창 영역을 채움"""
    rect = cast("wintypes.RECT", cast("Any", reference)._obj)
    rect.left, rect.top, rect.right, rect.bottom = 0, 0, 2880, 1800
    return 1


class PrepareFullscreenBorderTests(unittest.TestCase):
    """네이티브 창 옵션을 켜고 다시 만드는 순서"""

    def test_windows_sets_the_option_then_recreates_the_native_window(self) -> None:
        """OpenGL 자식을 숨겨 둔 뒤 창 속성을 켜고 네이티브 창만 다시 만듦"""
        window = mock.Mock()
        handle = window.windowHandle.return_value
        with (
            mock.patch.object(fullscreen_border, "_platform_name", return_value="windows"),
            mock.patch.object(fullscreen_border, "QOpenGLWidget") as surface,
        ):
            self.assertTrue(prepare_fullscreen_border(cast("QWidget", window)))
        surface.assert_called_once_with(window)
        surface.return_value.hide.assert_called_once_with()
        window.winId.assert_called_once_with()
        self.assertEqual(
            handle.method_calls,
            [mock.call.setProperty(FULLSCREEN_BORDER_PROPERTY, True), mock.call.destroy(), mock.call.create()],
        )

    def test_missing_window_handle_changes_nothing(self) -> None:
        """네이티브 창 객체가 없으면 거짓을 돌려줌"""
        window = mock.Mock()
        window.windowHandle.return_value = None
        with (
            mock.patch.object(fullscreen_border, "_platform_name", return_value="windows"),
            mock.patch.object(fullscreen_border, "QOpenGLWidget"),
        ):
            self.assertFalse(prepare_fullscreen_border(cast("QWidget", window)))

    def test_other_platform_touches_nothing(self) -> None:
        """다른 플랫폼에서는 창에 손대지 않음"""
        window = mock.Mock()
        with mock.patch.object(fullscreen_border, "_platform_name", return_value="xcb"):
            self.assertFalse(prepare_fullscreen_border(cast("QWidget", window)))
        self.assertEqual(window.method_calls, [])


class PaintFullscreenFrameTests(unittest.TestCase):
    """전체화면 창의 1px 테두리를 검게 칠하는 조건"""

    def _paint(self, *, fullscreen: bool, message: int, windll: object, event_type: bytes = _EVENT) -> bool:
        window = mock.Mock()
        window.isFullScreen.return_value = fullscreen
        header = wintypes.MSG()
        header.hWnd = 0x1234
        header.message = message
        with mock.patch("src.gui.preview.fullscreen_border.ctypes.windll", windll, create=True):
            return paint_fullscreen_frame(
                cast("QWidget", window), event_type, sip.voidptr(ctypes.addressof(header))
            )

    def test_fullscreen_frame_request_paints_the_whole_window_edge(self) -> None:
        """창 크기의 테두리를 검은 붓으로 그리고 DC를 돌려줌"""
        windll = mock.Mock()
        windll.user32.GetWindowRect.side_effect = _fake_window_rect
        windll.user32.GetWindowDC.return_value = 7
        self.assertTrue(self._paint(fullscreen=True, message=_WM_NCPAINT, windll=windll))
        windll.gdi32.GetStockObject.assert_called_once_with(4)
        context, reference, _brush = windll.user32.FrameRect.call_args.args
        frame = cast("wintypes.RECT", reference._obj)
        self.assertEqual(context, 7)
        self.assertEqual((frame.left, frame.top, frame.right, frame.bottom), (0, 0, 2880, 1800))
        windll.user32.ReleaseDC.assert_called_once()

    def test_other_requests_keep_the_default_drawing(self) -> None:
        """창 모드, 다른 메시지, 다른 사건은 그리지 않음"""
        cases = (
            (False, _WM_NCPAINT, _EVENT),
            (True, _WM_NCPAINT + 1, _EVENT),
            (True, _WM_NCPAINT, b"xcb_generic_event_t"),
        )
        for fullscreen, message, event_type in cases:
            with self.subTest(fullscreen=fullscreen, message=message, event_type=event_type):
                windll = mock.Mock()
                self.assertFalse(
                    self._paint(fullscreen=fullscreen, message=message, windll=windll, event_type=event_type)
                )
                windll.user32.FrameRect.assert_not_called()

    def test_win32_signatures_are_configured_once_per_windll(self) -> None:
        """반복된 테두리 그리기 요청에서 argtypes와 restype을 다시 덮어쓰지 않음"""
        windll = mock.Mock()
        windll.user32.GetWindowRect.side_effect = _fake_window_rect
        windll.user32.GetWindowDC.return_value = 7
        self.assertTrue(self._paint(fullscreen=True, message=_WM_NCPAINT, windll=windll))
        self.assertEqual(windll.gdi32.GetStockObject.argtypes, [ctypes.c_int])
        self.assertIs(windll.gdi32.GetStockObject.restype, ctypes.c_void_p)
        sentinel = object()
        windll.user32.GetWindowRect.argtypes = sentinel
        self.assertTrue(self._paint(fullscreen=True, message=_WM_NCPAINT, windll=windll))
        self.assertIs(windll.user32.GetWindowRect.argtypes, sentinel)

    def test_missing_windows_api_or_drawing_context_reports_nothing_painted(self) -> None:
        """API가 없거나 DC를 얻지 못하면 기본 처리에 맡김"""
        self.assertFalse(self._paint(fullscreen=True, message=_WM_NCPAINT, windll=None))
        windll = mock.Mock()
        windll.user32.GetWindowRect.side_effect = _fake_window_rect
        windll.user32.GetWindowDC.return_value = None
        self.assertFalse(self._paint(fullscreen=True, message=_WM_NCPAINT, windll=windll))
        windll.user32.FrameRect.assert_not_called()


class PreviewWindowPreparationTests(GuiTestCase):
    """미리 보기 창이 처음 표시하기 전에 준비하는지"""

    def test_window_is_prepared_once_while_still_hidden(self) -> None:
        """창 생성 때 한 번만, 표시하기 전에 부름"""
        hidden: list[bool] = []
        with mock.patch.object(
            fullscreen_border,
            "prepare_fullscreen_border",
            side_effect=lambda window: hidden.append(not window.isVisible()),
        ) as prepare:
            window = make_preview_window()
            self.addCleanup(window.deleteLater)
        prepare.assert_called_once_with(window)
        self.assertEqual(hidden, [True])

    def test_painted_frame_request_is_reported_as_handled(self) -> None:
        """테두리를 칠한 메시지는 창이 처리했다고 답함"""
        window = make_preview_window()
        self.addCleanup(window.deleteLater)
        with mock.patch.object(fullscreen_border, "paint_fullscreen_frame", return_value=True):
            handled, result = window.nativeEvent(_EVENT, None)
        self.assertTrue(handled)
        self.assertEqual(int(result), 0)


if __name__ == "__main__":
    unittest.main()

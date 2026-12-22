"""전체화면 OpenGL 창의 팝업 표시용 테두리 비트 보정 검증"""

import ctypes
import os
import unittest
from collections.abc import Callable
from ctypes import wintypes
from types import SimpleNamespace
from typing import Any, cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication, QWidget

from src.gui.preview import fullscreen_border
from src.gui.preview.fullscreen_border import ensure_fullscreen_border
from tests._gui_helpers import GuiTestCase, make_preview_window, wait_until

_APP = QApplication.instance() or QApplication([])
_WS_BORDER: int = 0x00800000
_FRAMECHANGED_FLAGS: int = 0x0020 | 0x0004 | 0x0010
_SCREEN_RECT: tuple[int, int, int, int] = (0, 0, 2880, 1800)


class _User32Call:
    """user32 함수 대역. 선언 속성과 호출 인자를 기억함"""

    def __init__(self, handler: Callable[..., int]) -> None:
        self._handler = handler
        self.calls: list[tuple[object, ...]] = []
        self.argtypes: object = None
        self.restype: object = None

    def __call__(self, *args: object) -> int:
        self.calls.append(args)
        return self._handler(*args)


class _FakeUser32:
    """창 스타일을 메모리에 보관하는 user32 대역"""

    def __init__(self, style: int) -> None:
        self.style = style
        self.get_style = _User32Call(self._get_style)
        self.set_style = _User32Call(self._set_style)
        self.set_window_pos = _User32Call(lambda *_args: 1)
        self.get_rect = _User32Call(self._get_rect)
        self.adjust_rect = _User32Call(self._adjust_rect)
        self.namespace = SimpleNamespace(
            GetWindowLongPtrW=self.get_style,
            SetWindowLongPtrW=self.set_style,
            SetWindowPos=self.set_window_pos,
            GetWindowRect=self.get_rect,
            AdjustWindowRectEx=self.adjust_rect,
        )

    def _get_style(self, *_args: object) -> int:
        return self.style if _args[1] == -16 else 0

    def _get_rect(self, *_args: object) -> int:
        rect = _rect_of(_args[1])
        rect.left, rect.top, rect.right, rect.bottom = _SCREEN_RECT
        return 1

    def _adjust_rect(self, *_args: object) -> int:
        rect = _rect_of(_args[0])
        rect.left, rect.top, rect.right, rect.bottom = rect.left - 1, rect.top - 1, rect.right + 1, rect.bottom + 1
        return 1

    def _set_style(self, *_args: object) -> int:
        new_style = _args[2]
        assert isinstance(new_style, int)
        old_style = self.style
        self.style = new_style
        return old_style


def _rect_of(reference: object) -> wintypes.RECT:
    """byref 인자가 가리키는 RECT"""
    return cast("wintypes.RECT", cast("Any", reference)._obj)


class _StubWidget:
    """전체화면 여부와 창 핸들만 돌려주는 위젯 대역"""

    def __init__(
        self,
        *,
        fullscreen: bool,
        hwnd: int = 0x1234,
        created: bool = True,
        visible: bool = True,
        minimized: bool = False,
    ) -> None:
        self.fullscreen = fullscreen
        self.created = created
        self.visible = visible
        self.minimized = minimized
        self.hwnd = hwnd
        self.win_id_calls = 0

    def testAttribute(self, _attribute: object) -> bool:
        return self.created

    def isVisible(self) -> bool:
        return self.visible

    def isMinimized(self) -> bool:
        return self.minimized

    def isFullScreen(self) -> bool:
        return self.fullscreen

    def winId(self) -> int:
        self.win_id_calls += 1
        return self.hwnd


def _pointer_arg(call: tuple[object, ...], index: int) -> int:
    """호출 인자에서 c_void_p 핸들 값을 꺼냄"""
    value = call[index]
    assert isinstance(value, ctypes.c_void_p)
    return int(value.value or 0)


class FullscreenBorderTests(unittest.TestCase):
    """전체화면 창 스타일에 WS_BORDER를 더하는 규칙"""

    def _apply(self, widget: _StubWidget, user32: _FakeUser32 | None) -> bool:
        """가짜 user32와 windows 플랫폼으로 보정 함수를 실행"""
        windll = None if user32 is None else SimpleNamespace(user32=user32.namespace)
        with (
            mock.patch.object(fullscreen_border, "_platform_name", return_value="windows"),
            mock.patch(
                "src.gui.preview.fullscreen_border.ctypes.windll",
                windll,
                create=True,
            ),
        ):
            return ensure_fullscreen_border(cast("QWidget", widget))

    def test_fullscreen_missing_border_is_added_once(self) -> None:
        """전체화면 창에 비트가 없으면 한 번 더하고 64비트 타입을 선언함"""
        user32 = _FakeUser32(style=0)
        widget = _StubWidget(fullscreen=True)
        self.assertTrue(self._apply(widget, user32))

        self.assertEqual(len(user32.get_style.calls), 2)
        self.assertEqual(_pointer_arg(user32.get_style.calls[0], 0), 0x1234)
        self.assertEqual(user32.get_style.calls[0][1], -16)
        self.assertEqual(len(user32.set_style.calls), 1)
        self.assertEqual(_pointer_arg(user32.set_style.calls[0], 0), 0x1234)
        self.assertEqual(user32.set_style.calls[0][1], -16)
        self.assertEqual(user32.set_style.calls[0][2], _WS_BORDER)
        self.assertEqual(len(user32.set_window_pos.calls), 1)
        self.assertEqual(_pointer_arg(user32.set_window_pos.calls[0], 0), 0x1234)
        # - 안쪽 영역이 화면과 같게 유지되도록 테두리 두께만큼 바깥으로 넓힘
        self.assertEqual(user32.set_window_pos.calls[0][2:6], (-1, -1, 2882, 1802))
        self.assertEqual(user32.set_window_pos.calls[0][6], _FRAMECHANGED_FLAGS)
        self.assertEqual(user32.get_style.argtypes, [ctypes.c_void_p, ctypes.c_int])
        self.assertIs(user32.get_style.restype, ctypes.c_ssize_t)
        self.assertIs(user32.set_style.restype, ctypes.c_ssize_t)
        self.assertEqual(
            user32.set_style.argtypes,
            [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t],
        )
        self.assertEqual(
            user32.set_window_pos.argtypes,
            [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
            ],
        )

        self.assertFalse(self._apply(widget, user32))
        self.assertEqual(len(user32.set_style.calls), 1)
        self.assertEqual(len(user32.set_window_pos.calls), 1)

    def test_existing_border_makes_no_style_change(self) -> None:
        """비트가 이미 있으면 스타일을 다시 쓰지 않음"""
        user32 = _FakeUser32(style=_WS_BORDER | 0x00C00000)
        self.assertFalse(self._apply(_StubWidget(fullscreen=True), user32))
        self.assertEqual(len(user32.get_style.calls), 1)
        self.assertEqual(user32.set_style.calls, [])
        self.assertEqual(user32.set_window_pos.calls, [])

    def test_not_fullscreen_makes_no_call(self) -> None:
        """전체화면이 아니면 user32를 호출하지 않음"""
        user32 = _FakeUser32(style=0)
        widget = _StubWidget(fullscreen=False)
        self.assertFalse(self._apply(widget, user32))
        self.assertEqual(user32.get_style.calls, [])
        self.assertEqual(user32.set_style.calls, [])
        self.assertEqual(user32.set_window_pos.calls, [])
        self.assertEqual(widget.win_id_calls, 0)

    def test_missing_hidden_or_minimized_window_does_not_read_the_handle(self) -> None:
        """네이티브 창이 없거나 숨겼거나 최소화한 창은 핸들을 읽지 않음(파괴 중에 읽으면 죽은 창이 남음)"""
        widgets = (
            _StubWidget(fullscreen=True, created=False),
            _StubWidget(fullscreen=True, visible=False),
            _StubWidget(fullscreen=True, minimized=True),
        )
        for widget in widgets:
            user32 = _FakeUser32(style=0)
            self.assertFalse(self._apply(widget, user32))
            self.assertEqual(widget.win_id_calls, 0)
            self.assertEqual(user32.set_window_pos.calls, [])

    def test_other_platform_makes_no_call(self) -> None:
        """다른 플랫폼이면 user32를 호출하지 않음"""
        user32 = _FakeUser32(style=0)
        widget = _StubWidget(fullscreen=True)
        windll = SimpleNamespace(user32=user32.namespace)
        with (
            mock.patch.object(fullscreen_border, "_platform_name", return_value="xcb"),
            mock.patch(
                "src.gui.preview.fullscreen_border.ctypes.windll",
                windll,
                create=True,
            ),
        ):
            self.assertFalse(ensure_fullscreen_border(cast("QWidget", widget)))
        self.assertEqual(user32.get_style.calls, [])
        self.assertEqual(widget.win_id_calls, 0)

    def test_real_platform_is_not_windows_in_tests(self) -> None:
        """offscreen 플랫폼에서는 실제 platformName으로도 일찍 돌아감"""
        user32 = _FakeUser32(style=0)
        widget = _StubWidget(fullscreen=True)
        with mock.patch(
            "src.gui.preview.fullscreen_border.ctypes.windll",
            SimpleNamespace(user32=user32.namespace),
            create=True,
        ):
            self.assertFalse(ensure_fullscreen_border(cast("QWidget", widget)))
        self.assertEqual(user32.get_style.calls, [])

    def test_missing_windll_makes_no_call(self) -> None:
        """ctypes.windll이 없으면 창 핸들도 읽지 않고 돌아감"""
        widget = _StubWidget(fullscreen=True)
        self.assertFalse(self._apply(widget, None))
        self.assertEqual(widget.win_id_calls, 0)


class PreviewWindowEventTests(GuiTestCase):
    """미리 보기 창이 창 상태와 네이티브 창 변경 때 보정 함수를 부르는지"""

    def test_show_state_and_native_window_changes_reapply_border_after_the_event(self) -> None:
        """표시, 창 상태, 네이티브 창 변경마다 사건 처리 뒤에 보정 함수를 다시 부름"""
        window = make_preview_window()
        self.addCleanup(window.deleteLater)
        QApplication.processEvents()
        with mock.patch.object(
            fullscreen_border, "ensure_fullscreen_border", return_value=False
        ) as ensure:
            for kind in (QEvent.Type.Show, QEvent.Type.WindowStateChange, QEvent.Type.WinIdChange):
                window.event(QEvent(kind))
            ensure.assert_not_called()
            wait_until(lambda: ensure.call_count >= 3)
        self.assertEqual(ensure.call_args_list, [mock.call(window)] * 3)

    def test_unrelated_event_does_not_apply_border(self) -> None:
        """다른 사건에서는 보정 함수를 부르지 않음"""
        window = make_preview_window()
        self.addCleanup(window.deleteLater)
        QApplication.processEvents()
        with mock.patch.object(
            fullscreen_border, "ensure_fullscreen_border", return_value=False
        ) as ensure:
            window.event(QEvent(QEvent.Type.User))
            QApplication.processEvents()
        ensure.assert_not_called()

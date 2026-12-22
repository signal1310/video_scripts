"""Windows 전체화면 OpenGL 창 위에 팝업이 보이도록 창 스타일을 보정하는 모듈

- Qt 문서의 Windows 전체화면 OpenGL 문제처럼 전체화면 창에 WS_BORDER가 없으면
  메뉴, 팝업, 툴팁, 대화상자가 전체화면 창 아래에 놓여 화면에 나타나지 않음
- 전체화면 상태나 네이티브 창이 바뀔 때마다 Qt가 스타일을 다시 쓰므로 그때마다 비트를 되살림
"""

from __future__ import annotations

import ctypes

from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QWidget

_GWL_STYLE: int = -16
_WS_BORDER: int = 0x00800000
_SWP_NOSIZE: int = 0x0001
_SWP_NOMOVE: int = 0x0002
_SWP_NOZORDER: int = 0x0004
_SWP_NOACTIVATE: int = 0x0010
_SWP_FRAMECHANGED: int = 0x0020
_FRAMECHANGED_FLAGS: int = (
    _SWP_FRAMECHANGED | _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE
)


def _platform_name() -> str:
    """지금 Qt 플랫폼 이름"""
    return QGuiApplication.platformName()


def ensure_fullscreen_border(widget: QWidget) -> bool:
    """Windows 전체화면 창에 WS_BORDER 비트가 없으면 더하고 창 틀을 다시 적용

    - Windows가 아니거나 user32를 쓸 수 없거나 전체화면이 아니면 아무것도 하지 않음
    - 이미 비트가 있으면 다시 쓰지 않음
    """
    if _platform_name() != "windows":
        return False
    if not widget.isFullScreen():
        return False
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return False
    user32 = windll.user32
    # - 64비트 Windows에서 핸들과 스타일 포인터 폭이 64비트이므로 포인터 크기 타입을 씀
    user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowPos.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user32.SetWindowPos.restype = ctypes.c_int
    hwnd = int(widget.winId())
    style = int(user32.GetWindowLongPtrW(ctypes.c_void_p(hwnd), _GWL_STYLE))
    if style & _WS_BORDER:
        return False
    user32.SetWindowLongPtrW(ctypes.c_void_p(hwnd), _GWL_STYLE, style | _WS_BORDER)
    user32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0, _FRAMECHANGED_FLAGS)
    return True

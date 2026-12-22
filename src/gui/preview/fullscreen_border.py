"""Windows 전체화면 OpenGL 창 위에 팝업이 보이도록 창 스타일을 보정하는 모듈

- Qt 문서의 Windows 전체화면 OpenGL 문제처럼 전체화면 창에 WS_BORDER가 없으면
  메뉴, 팝업, 툴팁, 대화상자가 전체화면 창 아래에 놓여 화면에 나타나지 않음
- 전체화면 상태나 네이티브 창이 바뀔 때마다 Qt가 스타일을 다시 쓰므로 그때마다 비트를 되살림
- 창을 만들거나 파괴하는 도중에 winId를 읽으면 네이티브 창이 새로 생겨 죽은 핸들이 남으므로,
  호출자는 사건 처리 뒤로 미뤄 부르고 여기서는 보이는 네이티브 창이 있을 때만 핸들을 읽음
- Qt는 창 안쪽 영역이 화면과 같을 때만 전체화면으로 보므로, 테두리 두께만큼 창을 화면 밖으로 넓혀
  안쪽 영역을 그대로 둠(안쪽이 줄면 Qt가 전체화면 상태를 풀어 전체화면에서 빠져나오지 못함)
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QWidget

_GWL_STYLE: int = -16
_GWL_EXSTYLE: int = -20
_WS_BORDER: int = 0x00800000
_SWP_NOZORDER: int = 0x0004
_SWP_NOACTIVATE: int = 0x0010
_SWP_FRAMECHANGED: int = 0x0020
_FRAMECHANGED_FLAGS: int = _SWP_FRAMECHANGED | _SWP_NOZORDER | _SWP_NOACTIVATE


def _platform_name() -> str:
    """지금 Qt 플랫폼 이름"""
    return QGuiApplication.platformName()


def ensure_fullscreen_border(widget: QWidget) -> bool:
    """Windows 전체화면 창에 WS_BORDER 비트가 없으면 더하고 안쪽 영역을 유지한 채 창 틀을 다시 적용

    - Windows가 아니거나 user32를 쓸 수 없거나 전체화면이 아니면 아무것도 하지 않음
    - 네이티브 창이 없거나 숨겼거나 최소화한 창은 건드리지 않음
    - 이미 비트가 있으면 다시 쓰지 않음
    """
    if _platform_name() != "windows":
        return False
    if not widget.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
        return False
    if not widget.isVisible() or widget.isMinimized() or not widget.isFullScreen():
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
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = ctypes.c_int
    user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(wintypes.RECT), ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    user32.AdjustWindowRectEx.restype = ctypes.c_int
    hwnd = ctypes.c_void_p(int(widget.winId()))
    style = int(user32.GetWindowLongPtrW(hwnd, _GWL_STYLE))
    if style & _WS_BORDER:
        return False
    new_style = style | _WS_BORDER
    rect = wintypes.RECT()
    # - 지금 창 영역(화면 전체)을 안쪽 영역으로 삼는 바깥 영역을 구함
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    ex_style = int(user32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE))
    if not user32.AdjustWindowRectEx(ctypes.byref(rect), new_style & 0xFFFFFFFF, 0, ex_style & 0xFFFFFFFF):
        return False
    user32.SetWindowLongPtrW(hwnd, _GWL_STYLE, new_style)
    user32.SetWindowPos(
        hwnd, None, rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top, _FRAMECHANGED_FLAGS
    )
    return True

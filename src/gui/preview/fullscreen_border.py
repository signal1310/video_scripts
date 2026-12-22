"""Windows 전체화면에서 팝업과 화면 갱신이 막히지 않게 미리 보기 창을 준비하는 모듈

- 창의 그림 영역이 모니터를 정확히 덮으면 그래픽 드라이버가 전체화면을 독점 출력으로 바꿔,
  메뉴와 툴팁이 보이지 않고 화면이 검게 남거나 갱신이 멈춤. 이 상태는 화면 캡처에는 나타나지 않음
- Qt의 `_q_has_border_in_fullscreen` 창 속성을 켜면 Qt가 1px 테두리를 두어 그림 영역을 안쪽으로 줄이면서
  전체화면 상태를 유지함. 창 스타일을 직접 고치면 그림 영역이 화면과 같게 남거나 Qt가 전체화면 상태를 풂
- 이 속성은 네이티브 창을 만들 때만 읽음
- 표시한 뒤 OpenGL 자식이 처음 붙으면 Qt가 창 객체를 새로 만들어 속성이 사라지므로 처음부터 OpenGL 창으로 만듦
- 1px 테두리는 Windows가 옛 방식의 창 틀 색(회색)으로 그리고 DWM 테두리 색 설정은 적용되지 않으므로,
  창 틀 그리기 요청을 받아 검게 칠함
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Any

from PyQt6 import sip
from PyQt6.QtCore import QByteArray
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtWidgets import QWidget

FULLSCREEN_BORDER_PROPERTY: str = "_q_has_border_in_fullscreen"
_WINDOWS_MESSAGE_EVENT: bytes = b"windows_generic_MSG"
_WM_NCPAINT: int = 0x0085
_BLACK_BRUSH: int = 4
_configured_windll: object | None = None
_configured_apis: tuple[Any, Any] | None = None


def _win32_drawing_apis() -> tuple[Any, Any] | None:
    """Win32 그림 함수의 인자와 반환 형식을 한 번만 설정하고 user32, gdi32를 돌려줌

    - Windows가 아니거나 windll이 없으면 None
    - 같은 windll에 대해서는 다시 argtypes와 restype를 바꾸지 않음
    """
    global _configured_windll, _configured_apis
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    if windll is _configured_windll and _configured_apis is not None:
        return _configured_apis
    user32, gdi32 = windll.user32, windll.gdi32
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowDC.argtypes = [ctypes.c_void_p]
    user32.GetWindowDC.restype = ctypes.c_void_p
    user32.FrameRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT), ctypes.c_void_p]
    user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.GetStockObject.argtypes = [ctypes.c_int]
    gdi32.GetStockObject.restype = ctypes.c_void_p
    _configured_windll = windll
    _configured_apis = (user32, gdi32)
    return _configured_apis


def _platform_name() -> str:
    """지금 Qt 플랫폼 이름"""
    return QGuiApplication.platformName()


def prepare_fullscreen_border(window: QWidget) -> bool:
    """아직 표시하지 않은 최상위 창이 전체화면에서 1px 테두리를 두게 함

    - Windows가 아니면 아무것도 하지 않음
    - 위젯 조립을 마친 뒤, 처음 표시하기 전에 한 번만 부름
    """
    if _platform_name() != "windows":
        return False
    # - 보이지 않는 OpenGL 자식이 있으면 창을 처음부터 OpenGL 표면으로 만들어 뒤에 다시 만들지 않음
    QOpenGLWidget(window).hide()
    window.winId()
    handle = window.windowHandle()
    if handle is None:
        return False
    handle.setProperty(FULLSCREEN_BORDER_PROPERTY, True)
    # - 이미 만든 네이티브 창은 속성을 읽지 않으므로 창 객체는 두고 네이티브 창만 다시 만듦
    handle.destroy()
    handle.create()
    return True


def paint_fullscreen_frame(
    window: QWidget, event_type: QByteArray | bytes | bytearray | memoryview, message: sip.voidptr | None
) -> bool:
    """전체화면 창의 틀 그리기 요청이면 1px 테두리를 검게 칠하고 참을 돌려줌

    - 창을 만들거나 파괴하는 도중에도 불리므로 winId 대신 메시지의 핸들을 씀
    """
    if bytes(event_type) != _WINDOWS_MESSAGE_EVENT or message is None:
        return False
    header = wintypes.MSG.from_address(int(message))
    if header.message != _WM_NCPAINT or not window.isFullScreen():
        return False
    apis = _win32_drawing_apis()
    if apis is None:
        return False
    user32, gdi32 = apis
    hwnd = ctypes.c_void_p(header.hWnd)
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    context = user32.GetWindowDC(hwnd)
    if not context:
        return False
    # - 창 DC의 좌표는 창의 왼쪽 위가 원점
    frame = wintypes.RECT(0, 0, rect.right - rect.left, rect.bottom - rect.top)
    user32.FrameRect(context, ctypes.byref(frame), gdi32.GetStockObject(_BLACK_BRUSH))
    user32.ReleaseDC(hwnd, context)
    return True

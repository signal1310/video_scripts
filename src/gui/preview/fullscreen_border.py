"""Windows 전체화면에서 팝업과 화면 갱신이 막히지 않게 미리 보기 창을 준비하는 모듈

- 창의 그림 영역이 모니터를 정확히 덮으면 그래픽 드라이버가 전체화면을 독점 출력으로 바꿔,
  메뉴와 툴팁이 보이지 않고 화면이 검게 남거나 갱신이 멈춤. 이 상태는 화면 캡처에는 나타나지 않음
- Qt의 `_q_has_border_in_fullscreen` 창 속성을 켜면 Qt가 1px 테두리를 두어 그림 영역을 안쪽으로 줄이면서
  전체화면 상태를 유지함. 창 스타일을 직접 고치면 그림 영역이 화면과 같게 남거나 Qt가 전체화면 상태를 풂
- 이 속성은 네이티브 창을 만들 때만 읽음
- 표시한 뒤 OpenGL 자식이 처음 붙으면 Qt가 창 객체를 새로 만들어 속성이 사라지므로 처음부터 OpenGL 창으로 만듦
"""

from __future__ import annotations

from PyQt6.QtGui import QGuiApplication
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtWidgets import QWidget

FULLSCREEN_BORDER_PROPERTY: str = "_q_has_border_in_fullscreen"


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

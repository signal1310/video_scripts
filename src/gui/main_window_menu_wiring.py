"""메뉴 명령을 메인 창 동작에 연결하는 배선 모듈

- 파일 메뉴의 현재 작업 폴더 새로고침과 전후 비교 전환이 단축키와 같은 동작을 부르도록 콜백을 채움
"""

from collections.abc import Callable

from src.gui.menus.menu_callbacks import MenuBarCallbacks


def wire_menu_only_callbacks(
    callbacks: MenuBarCallbacks,
    refresh_folder: Callable[[], None],
    toggle_compare: Callable[[], None],
) -> None:
    """파일 메뉴의 현재 작업 폴더 새로고침과 전후 비교 전환 콜백을 각 동작에 연결"""
    callbacks.on_refresh_folder = refresh_folder
    callbacks.on_compare_selected = toggle_compare

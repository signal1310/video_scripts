"""인코딩 메뉴(창 열기, 대상별 직접 지정 하위 메뉴) 항목 조립과 시작 항목 상태 적용 모듈"""

from dataclasses import dataclass

from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QMenu, QMenuBar

from src.core.encode.encode_start_state import StartState
from src.core.settings.shortcuts import ENCODE_WINDOW_DESCRIPTION
from src.gui.menus.menu_base import MenuContext, enable_menu_tooltips
from src.gui.menus.menu_callbacks import MenuBarCallbacks

ENCODE_MENU_TITLE: str = "인코딩(&N)"
OPEN_WINDOW_TEXT: str = "인코딩 창 열기"
START_DESCRIPTION: str = ENCODE_WINDOW_DESCRIPTION
SETTINGS_DESCRIPTION: str = "환경 설정의 인코딩 탭을 엽니다."


@dataclass(frozen=True)
class EncodeMenu:
    """인코딩 메뉴가 만든 메뉴 객체와 항목

    - 인코딩 설정은 기본 단축키 없이 명령에 키를 배정했을 때만 실행되고, 같은 화면은 파일 메뉴의 환경 설정에서도 열림
    """

    menu: QMenu
    act_start: QAction
    act_settings: QAction


def build_encode_menu(
    ctx: MenuContext,
    menu_bar: QMenuBar,
    callbacks: MenuBarCallbacks,
) -> EncodeMenu:
    """인코딩 메뉴를 만들어 반환. 비활성 사유를 툴팁으로 보이도록 툴팁 표시를 켬

    - 창 열기는 시작 전 요약 탭 브리핑과 진행 중 창 전면 표시를 함께 맡는 단일 항목
    """
    menu = menu_bar.addMenu(ENCODE_MENU_TITLE)
    assert menu is not None
    enable_menu_tooltips(menu)
    act_start = ctx.create_action(
        OPEN_WINDOW_TEXT,
        callbacks.on_start_encode or (lambda: None),
        action_id="encode.start",
        icon_name="zap",
        status_tip=START_DESCRIPTION,
    )
    act_settings = ctx.create_action(
        "인코딩 설정...",
        callbacks.on_open_encode_settings or (lambda: None),
        action_id="encode.open_settings",
        icon_name="settings",
        status_tip=SETTINGS_DESCRIPTION,
    )
    menu.addAction(act_start)
    # - 창 열기와 대상별 직접 지정을 구분하고, 직접 지정 항목은 menu_bar가 이 메뉴 끝에 붙임
    menu.addSeparator()
    return EncodeMenu(
        menu=menu,
        act_start=act_start,
        act_settings=act_settings,
    )


def apply_start_state(action: QAction, state: StartState) -> None:
    """시작 항목의 활성 상태와 사유를 반영. 사유는 툴팁과 상태 표시줄에 같은 문구로 보임"""
    action.setEnabled(state.enabled)
    text = state.reason or START_DESCRIPTION
    action.setToolTip(text)
    action.setStatusTip(text)


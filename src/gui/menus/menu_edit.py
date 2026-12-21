"""편집 메뉴(되돌리기, 검색, 복사, 예외 규칙) 항목 조립 모듈"""

from dataclasses import dataclass

from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QMenu, QMenuBar

from src.core.settings.shortcuts import (
    REDO_DESCRIPTION,
    REDO_SELECTION_DESCRIPTION,
    RESTORE_SELECTION_DESCRIPTION,
    UNDO_DESCRIPTION,
)
from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_callbacks import MenuBarCallbacks


@dataclass(frozen=True)
class EditMenu:
    """편집 메뉴가 만든 액션과 메뉴 객체

    - 판별 기준 조정, 단축키 설정 항목은 메뉴에 올리지 않고 단축키로만 실행하도록 액션만 만듦
    """

    menu: QMenu
    act_focus_search: QAction
    act_exception_editor: QAction
    act_open_tuner: QAction
    act_undo: QAction
    act_redo: QAction
    act_restore_selection: QAction
    act_redo_selection: QAction
    act_open_shortcuts: QAction
    act_copy_names: QAction
    act_copy_paths: QAction
    act_add_exception: QAction
    act_remove_exception: QAction


def build_edit_menu(
    ctx: MenuContext,
    menu_bar: QMenuBar,
    callbacks: MenuBarCallbacks,
) -> EditMenu:
    """편집 메뉴를 만들어 반환"""
    edit_menu = menu_bar.addMenu("편집(&E)")
    assert edit_menu is not None
    act_focus_search = ctx.create_action(
        "검색창으로 이동",
        callbacks.on_focus_search,
        action_id="edit.focus_search",
        icon_name="search",
        status_tip="파일명, 코덱 검색 입력창으로 포커스를 이동합니다.",
    )
    act_exception_editor = ctx.create_action(
        "예외 규칙...",
        callbacks.on_open_exception_editor,
        action_id="edit.exception_editor",
        icon_name="sliders",
        status_tip="여러 줄 예외 규칙 목록과 활성 여부를 편집합니다.",
    )
    act_open_tuner = ctx.create_action(
        "판별 기준 조정...",
        callbacks.on_open_tuner,
        action_id="edit.open_tuner",
        icon_name="sliders",
        status_tip="과화질, 저화질, 키프레임 및 절약, 분당 절약 기준을 실시간으로 조정합니다.",
    )
    act_undo = ctx.create_action(
        "되돌리기",
        callbacks.on_undo or (lambda: None),
        action_id="edit.undo",
        icon_name="rotate-ccw",
        status_tip=UNDO_DESCRIPTION,
    )
    act_redo = ctx.create_action(
        "다시 실행",
        callbacks.on_redo or (lambda: None),
        action_id="edit.redo",
        icon_name="refresh-cw",
        status_tip=REDO_DESCRIPTION,
    )
    act_restore_selection = ctx.create_action(
        "이전 선택 복원",
        callbacks.on_restore_selection or (lambda: None),
        action_id="edit.restore_selection",
        icon_name="undo",
        status_tip=RESTORE_SELECTION_DESCRIPTION,
    )
    act_redo_selection = ctx.create_action(
        "선택 복원 되돌리기",
        callbacks.on_redo_selection or (lambda: None),
        action_id="edit.redo_selection",
        icon_name="rotate-cw",
        status_tip=REDO_SELECTION_DESCRIPTION,
    )
    act_copy_names = ctx.create_action(
        "선택 파일명 복사",
        callbacks.on_copy_selected_names,
        action_id="classify.copy_names",
        icon_name="copy",
        status_tip="선택한 행의 파일명을 클립보드에 복사합니다.",
    )
    act_copy_paths = ctx.create_action(
        "선택 전체 경로 복사",
        callbacks.on_copy_selected_paths,
        action_id="classify.copy_paths",
        icon_name="copy",
        status_tip="선택한 행의 전체 절대 경로를 클립보드에 복사합니다.",
    )
    act_add_exception = ctx.create_action(
        "선택 항목 예외 규칙에 추가",
        callbacks.on_add_selected_exception,
        action_id="classify.add_exception",
        icon_name="ban",
        status_tip="선택한 파일의 이름 키워드를 예외 규칙에 추가합니다.",
    )
    act_remove_exception = ctx.create_action(
        "선택 항목 예외 규칙에서 제거",
        callbacks.on_remove_selected_exception,
        action_id="classify.remove_exception",
        icon_name="rotate-ccw",
        status_tip="선택한 파일의 이름 키워드를 예외 규칙에서 제거합니다.",
    )
    act_open_shortcuts = ctx.create_action(
        "단축키 설정...",
        callbacks.on_open_shortcuts or (lambda: None),
        action_id="edit.open_shortcuts",
        icon_name="sliders",
        status_tip="단축키 사용자 지정 탭을 엽니다.",
    )
    edit_menu.addAction(act_undo)
    edit_menu.addAction(act_redo)
    edit_menu.addAction(act_restore_selection)
    edit_menu.addAction(act_redo_selection)
    edit_menu.addSeparator()
    edit_menu.addAction(act_focus_search)
    edit_menu.addSeparator()
    edit_menu.addAction(act_copy_names)
    edit_menu.addAction(act_copy_paths)
    edit_menu.addSeparator()
    edit_menu.addAction(act_exception_editor)
    edit_menu.addAction(act_add_exception)
    edit_menu.addAction(act_remove_exception)
    return EditMenu(
        menu=edit_menu,
        act_focus_search=act_focus_search,
        act_exception_editor=act_exception_editor,
        act_open_tuner=act_open_tuner,
        act_undo=act_undo,
        act_redo=act_redo,
        act_restore_selection=act_restore_selection,
        act_redo_selection=act_redo_selection,
        act_open_shortcuts=act_open_shortcuts,
        act_copy_names=act_copy_names,
        act_copy_paths=act_copy_paths,
        act_add_exception=act_add_exception,
        act_remove_exception=act_remove_exception,
    )

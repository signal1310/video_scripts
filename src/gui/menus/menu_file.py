"""파일 메뉴(작업 폴더, 최근 폴더, 선택 영상, 내보내기, 설정, 종료) 항목 조립 모듈"""

from dataclasses import dataclass

from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QMenu, QMenuBar

from src.core.settings.shortcuts import COMPARE_MENU_TEXT
from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_callbacks import MenuBarCallbacks

REFRESH_TEXT: str = "현재 작업 폴더 새로고침"
REFRESH_DESCRIPTION: str = "현재 작업 폴더를 다시 읽어 표를 새로고침합니다."
COMPARE_DESCRIPTION: str = "현재 영상의 미리 보기와 화질 비교 창을 전환하거나 화질 비교 창을 엽니다."
PREVIEW_SETTINGS_TEXT: str = "미리 보기 설정..."
PREVIEW_SETTINGS_DESCRIPTION: str = "구간 이동 간격, 배경 색, 정보 표시를 설정합니다."
SETTINGS_TEXT: str = "설정..."
SETTINGS_DESCRIPTION: str = "마지막으로 연 탭의 환경 설정을 엽니다."
DATA_CLEANUP_TEXT: str = "데이터 정리 및 초기화..."
DATA_CLEANUP_DESCRIPTION: str = "기록, 캐시, 임시 파일과 화면 배치, 설정을 한 창에서 골라 정리합니다."


@dataclass(frozen=True)
class FileMenu:
    """파일 메뉴가 만든 액션과 최근 작업 폴더 서브메뉴"""

    act_open_dir: QAction
    act_add_dir: QAction
    recent_menu: QMenu
    act_clear_recent_dirs: QAction
    act_refresh: QAction
    act_open_explorer: QAction
    act_play_selected: QAction
    act_preview_selected: QAction
    act_compare: QAction
    act_reveal_selected: QAction
    act_export_csv: QAction
    act_open_settings: QAction
    act_preview_settings: QAction
    act_open_data_cleanup: QAction
    act_exit: QAction


def build_file_menu(
    ctx: MenuContext,
    menu_bar: QMenuBar,
    callbacks: MenuBarCallbacks,
) -> FileMenu:
    """파일 메뉴와 최근 작업 폴더 서브메뉴를 만들어 반환"""
    file_menu = menu_bar.addMenu("파일(&F)")
    assert file_menu is not None
    act_open_dir = ctx.create_action(
        "작업 폴더 선택...",
        callbacks.on_browse_dir,
        action_id="file.open_dir",
        icon_name="folder-open",
        status_tip="분석할 작업 비디오 폴더를 선택합니다.",
    )
    file_menu.addAction(act_open_dir)
    act_add_dir = ctx.create_action(
        "작업 폴더 추가...",
        callbacks.on_add_dir or (lambda: None),
        action_id="file.add_dir",
        icon_name="folder-plus",
        status_tip="현재 작업 폴더를 유지한 채 다른 작업 폴더를 추가합니다.",
    )
    file_menu.addAction(act_add_dir)

    recent_menu = file_menu.addMenu("최근 작업 폴더")
    assert recent_menu is not None
    ctx.register_icon(recent_menu, "folder")
    # - 목록 재구성 시 clear()로 지워지지 않도록 창 소유의 영구 액션으로 보관
    act_clear_recent_dirs = ctx.create_action(
        "최근 목록 비우기",
        callbacks.on_clear_recent_dirs,
        action_id="file.clear_recent",
        icon_name="x",
    )

    act_refresh = ctx.create_action(
        REFRESH_TEXT,
        callbacks.on_refresh_folder or (lambda: None),
        action_id="file.refresh",
        icon_name="refresh-cw",
        status_tip=REFRESH_DESCRIPTION,
    )
    file_menu.addAction(act_refresh)
    act_open_explorer = ctx.create_action(
        "탐색기에서 작업 폴더 열기",
        callbacks.on_open_explorer,
        action_id="file.open_explorer",
        icon_name="folder",
        status_tip="현재 작업 폴더를 파일 탐색기에서 엽니다.",
    )
    file_menu.addAction(act_open_explorer)
    file_menu.addSeparator()

    act_play_selected = ctx.create_action(
        "선택 영상 재생",
        callbacks.on_play_selected,
        action_id="classify.play_selected",
        icon_name="play",
        status_tip="선택된 비디오 파일을 기본 미디어 플레이어로 재생합니다.",
    )
    act_preview_selected = ctx.create_action(
        "미리 보기",
        callbacks.on_preview_selected,
        action_id="classify.preview_selected",
        icon_name="eye",
        status_tip="선택한 비디오 파일을 미리 봅니다.",
    )
    act_compare = ctx.create_action(
        COMPARE_MENU_TEXT,
        callbacks.on_compare_selected or (lambda: None),
        action_id="classify.compare_selected",
        icon_name="compare",
        status_tip=COMPARE_DESCRIPTION,
    )
    act_reveal_selected = ctx.create_action(
        "탐색기에서 위치 열기",
        callbacks.on_reveal_selected,
        action_id="classify.reveal_selected",
        icon_name="folder",
        status_tip="선택한 비디오 파일의 위치를 파일 탐색기에서 엽니다.",
    )
    file_menu.addAction(act_play_selected)
    file_menu.addAction(act_preview_selected)
    file_menu.addAction(act_compare)
    file_menu.addAction(act_reveal_selected)
    file_menu.addSeparator()

    act_export_csv = ctx.create_action(
        "CSV 파일로 내보내기...",
        callbacks.on_export_csv,
        action_id="file.export_csv",
        icon_name="download",
        status_tip="내보낼 내용을 미리 보고 CSV 파일로 저장합니다.",
    )
    file_menu.addAction(act_export_csv)
    file_menu.addSeparator()

    # - 네 곳에 흩어져 있던 같은 설정 창 열기를 한 항목으로 모으고, 탭은 창이 기억한 마지막 탭을 씀
    act_open_settings = ctx.create_action(
        SETTINGS_TEXT,
        callbacks.on_open_settings,
        action_id="edit.open_settings",
        icon_name="settings",
        status_tip=SETTINGS_DESCRIPTION,
    )
    act_preview_settings = ctx.create_action(
        PREVIEW_SETTINGS_TEXT,
        callbacks.on_open_preview_settings or (lambda: None),
        action_id="classify.preview_settings",
        icon_name="sliders",
        status_tip=PREVIEW_SETTINGS_DESCRIPTION,
    )
    act_open_data_cleanup = ctx.create_action(
        DATA_CLEANUP_TEXT,
        callbacks.on_open_data_cleanup,
        action_id="file.open_data_cleanup",
        icon_name="trash",
        status_tip=DATA_CLEANUP_DESCRIPTION,
    )
    file_menu.addAction(act_open_settings)
    file_menu.addAction(act_preview_settings)
    file_menu.addAction(act_open_data_cleanup)
    file_menu.addSeparator()

    act_exit = ctx.create_action(
        "종료",
        callbacks.on_close_window,
        action_id="file.exit",
        icon_name="x",
        status_tip="애플리케이션을 종료합니다.",
    )
    file_menu.addAction(act_exit)
    return FileMenu(
        act_open_dir=act_open_dir,
        act_add_dir=act_add_dir,
        recent_menu=recent_menu,
        act_clear_recent_dirs=act_clear_recent_dirs,
        act_refresh=act_refresh,
        act_open_explorer=act_open_explorer,
        act_play_selected=act_play_selected,
        act_preview_selected=act_preview_selected,
        act_compare=act_compare,
        act_reveal_selected=act_reveal_selected,
        act_export_csv=act_export_csv,
        act_open_settings=act_open_settings,
        act_preview_settings=act_preview_settings,
        act_open_data_cleanup=act_open_data_cleanup,
        act_exit=act_exit,
    )

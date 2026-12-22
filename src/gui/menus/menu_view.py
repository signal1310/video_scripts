"""보기 메뉴(테마, 표시할 열, 열 프리셋, 상단 영역 접기, 좁게 보기, 초기화) 항목 조립 모듈"""

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import QMenu, QMenuBar

from src.core.settings.shortcuts import (
    COMPACT_TABLE_DESCRIPTION,
    RESET_COLUMN_PRESET_DESCRIPTION,
    RESET_COLUMN_PRESET_TEXT,
    RESET_COLUMNS_DESCRIPTION,
    RESET_COLUMNS_TEXT,
    RESET_SORT_DESCRIPTION,
    RESET_SORT_TEXT,
)
from src.gui.constants import preset_tooltip
from src.gui.menus.menu_base import MenuContext
from src.gui.menus.menu_callbacks import MenuBarCallbacks
from src.gui.theme import ThemeManager
from src.gui.widgets.collapsible_top_area import toggle_top_area

VIEW_MENU_TITLE: str = "보기(&V)"
THEME_ICON_NAMES: dict[str, str] = {
    ThemeManager.MODE_SYSTEM: "monitor",
    ThemeManager.MODE_DARK: "moon",
    ThemeManager.MODE_LIGHT: "sun",
}
THEME_COMMAND_IDS: dict[str, str] = {
    ThemeManager.MODE_SYSTEM: "view.theme_system",
    ThemeManager.MODE_DARK: "view.theme_dark",
    ThemeManager.MODE_LIGHT: "view.theme_light",
}


@dataclass(frozen=True)
class ViewMenu:
    """보기 메뉴가 만든 액션, 테마 라디오 그룹, 표시할 열 서브메뉴와 열 표시 방식 항목"""

    theme_menu: QMenu
    theme_group: QActionGroup
    theme_actions: dict[str, QAction]
    columns_menu: QMenu
    act_reset_sort: QAction
    act_reset_filters: QAction
    act_reset_columns: QAction
    act_show_logs: QAction
    act_toggle_top_area: QAction
    preset_menu: QMenu
    preset_group: QActionGroup
    preset_actions: dict[str, QAction]
    act_reset_column_preset: QAction
    act_fit_all_columns: QAction
    act_compact_table: QAction


def _build_preset_menu(
    ctx: MenuContext, view_menu: QMenu, callbacks: MenuBarCallbacks
) -> tuple[QMenu, QActionGroup, dict[str, QAction]]:
    """보기 메뉴의 열 프리셋 서브메뉴와 라디오 그룹 구성"""
    preset_menu = view_menu.addMenu("열 프리셋")
    assert preset_menu is not None
    ctx.register_icon(preset_menu, "eye")
    group = QActionGroup(ctx.window)
    group.setExclusive(True)
    actions: dict[str, QAction] = {}
    on_select = callbacks.on_select_column_preset
    # - 열 프리셋 라벨은 table 계층을 menus가 임포트하지 않도록 호출자가 주입
    for preset_key, label in (callbacks.column_presets or {}).items():
        act = QAction(label, ctx.window)
        act.setCheckable(True)
        tooltip = preset_tooltip(preset_key)
        if tooltip:
            act.setToolTip(tooltip)
            act.setStatusTip(tooltip)
        if on_select is not None:
            act.triggered.connect(
                lambda _checked=False, key=preset_key: on_select(key)
            )
        group.addAction(act)
        preset_menu.addAction(act)
        actions[preset_key] = act
    return preset_menu, group, actions


def build_view_menu(
    ctx: MenuContext,
    menu_bar: QMenuBar,
    callbacks: MenuBarCallbacks,
    on_columns_about_to_show: Callable[[], None],
) -> ViewMenu:
    """보기 메뉴를 만들어 반환하며, 표시할 열 서브메뉴는 열릴 때마다 호출자가 채움"""
    window = ctx.window
    view_menu = menu_bar.addMenu(VIEW_MENU_TITLE)
    assert view_menu is not None
    theme_menu = view_menu.addMenu("테마")
    assert theme_menu is not None
    theme_group = QActionGroup(window)
    theme_group.setExclusive(True)
    theme_actions: dict[str, QAction] = {}
    for mode, label in (
        (ThemeManager.MODE_SYSTEM, "시스템 설정 따름"),
        (ThemeManager.MODE_DARK, "다크 테마"),
        (ThemeManager.MODE_LIGHT, "라이트 테마"),
    ):
        act = QAction(label, window)
        act.setCheckable(True)
        act.triggered.connect(
            lambda _checked=False, m=mode: callbacks.on_set_theme_mode(m)
        )
        theme_group.addAction(act)
        theme_menu.addAction(act)
        theme_actions[mode] = act
        ctx.actions[THEME_COMMAND_IDS[mode]] = act
        ctx.register_icon(act, THEME_ICON_NAMES[mode])

    columns_menu = view_menu.addMenu("표시할 열")
    assert columns_menu is not None
    ctx.register_icon(columns_menu, "eye")
    columns_menu.aboutToShow.connect(on_columns_about_to_show)

    preset_menu, preset_group, preset_actions = _build_preset_menu(
        ctx, view_menu, callbacks
    )
    act_reset_column_preset = ctx.create_action(
        RESET_COLUMN_PRESET_TEXT,
        callbacks.on_reset_column_preset or (lambda: None),
        action_id="view.reset_column_preset",
        icon_name="rotate-ccw",
        status_tip=RESET_COLUMN_PRESET_DESCRIPTION,
    )
    preset_menu.addSeparator()
    preset_menu.addAction(act_reset_column_preset)

    act_fit_all_columns = ctx.create_action(
        "모든 열 너비 맞춤",
        callbacks.on_fit_all_columns or (lambda: None),
        action_id="view.fit_all_columns",
        icon_name="move-horizontal",
        status_tip="모든 열 너비를 셀 값에 맞춥니다.",
    )
    act_compact_table = ctx.create_action(
        "좁게 보기",
        lambda: callbacks.on_set_compact_table(act_compact_table.isChecked())
        if callbacks.on_set_compact_table is not None
        else None,
        action_id="view.compact_table",
        icon_name="minimize-2",
        status_tip=COMPACT_TABLE_DESCRIPTION,
    )
    act_compact_table.setCheckable(True)

    act_reset_sort = ctx.create_action(
        RESET_SORT_TEXT,
        callbacks.on_reset_sort or (lambda: None),
        action_id="view.reset_sort",
        icon_name="rotate-ccw",
        status_tip=RESET_SORT_DESCRIPTION,
    )
    act_reset_filters = ctx.create_action(
        "필터 초기화",
        callbacks.on_reset_filters,
        action_id="edit.reset_filters",
        icon_name="rotate-ccw",
        status_tip="검색어 및 모든 열 필터를 기본값으로 초기화합니다.",
    )
    act_reset_columns = ctx.create_action(
        RESET_COLUMNS_TEXT,
        callbacks.on_reset_columns,
        action_id="view.reset_columns",
        icon_name="rotate-ccw",
        status_tip=RESET_COLUMNS_DESCRIPTION,
    )
    act_show_logs = ctx.create_action(
        "작업 기록 보기",
        callbacks.on_show_logs,
        action_id="view.show_logs",
        icon_name="file-text",
        status_tip="작업 기록 창을 엽니다.",
    )
    act_toggle_top_area = ctx.create_action(
        "상단 영역 접기/펼치기",
        lambda: toggle_top_area(window),
        action_id="view.toggle_top_area",
        status_tip="작업 폴더, 분석 요약, 필터 영역을 접거나 펼칩니다.",
    )
    view_menu.addAction(act_toggle_top_area)
    view_menu.addAction(act_compact_table)
    view_menu.addSeparator()
    view_menu.addAction(act_reset_filters)
    view_menu.addAction(act_reset_sort)
    view_menu.addAction(act_reset_columns)
    view_menu.addAction(act_fit_all_columns)
    return ViewMenu(
        theme_menu=theme_menu,
        theme_group=theme_group,
        theme_actions=theme_actions,
        columns_menu=columns_menu,
        act_reset_sort=act_reset_sort,
        act_reset_filters=act_reset_filters,
        act_reset_columns=act_reset_columns,
        act_show_logs=act_show_logs,
        act_toggle_top_area=act_toggle_top_area,
        preset_menu=preset_menu,
        preset_group=preset_group,
        preset_actions=preset_actions,
        act_reset_column_preset=act_reset_column_preset,
        act_fit_all_columns=act_fit_all_columns,
        act_compact_table=act_compact_table,
    )

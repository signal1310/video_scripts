"""메인 창 생성 중 호스트, 메뉴 명령, 표시 협력자의 조립을 맡는 모듈

- 창이 만든 실제 부품만 받고 창 전체를 비공개 상태 호스트로 넘기지 않음
- 연결 순서는 메인 창 생성 시점의 기존 순서를 유지
"""

from collections.abc import Callable
from dataclasses import dataclass, fields
from functools import partial
from typing import Any

from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget

from src.core.models import SummaryReport, VideoEvaluation
from src.core.settings.undo_history import UndoableSnapshot
from src.gui.constants import call_later
from src.gui.controllers.data_cleanup_controller import DataCleanupController
from src.gui.controllers.dialog_coordinator import DialogCoordinator
from src.gui.controllers.encode_coordinator import EncodeCoordinator
from src.gui.controllers.frame_compare_controller import FrameCompareController
from src.gui.controllers.manual_target_controller import ManualTargetController, ManualTargetHost
from src.gui.controllers.session_controller import SessionCoordinator, update_filter_exceptions
from src.gui.controllers.shortcuts_controller import ShortcutHost, ShortcutsController
from src.gui.logging_bridge import GuiLogBridge
from src.gui.menus.menu_bar import MainMenuController
from src.gui.menus.menu_callbacks import (
    DisplayMenuActions,
    MenuBarCallbacks,
    SelectionMenuActions,
    TableCommandPorts,
    WindowMenuActions,
    table_command_slot,
)
from src.gui.preview.preview_controller import PreviewController
from src.gui.settings.settings_dialog import SettingsDialog
from src.gui.styles.palettes import ThemePalette
from src.gui.table.column_history import ColumnHistoryRecorder
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_actions import open_root_in_explorer
from src.gui.table.table_context_menu import (
    set_busy_provider,
    set_column_preset_applier,
    set_column_preset_provider,
    set_column_preset_reset_applier,
    set_column_reset_applier,
    set_scale_algorithm_applier,
)
from src.gui.table.table_model import VideoTableModel
from src.gui.table.table_tooltips import scale_override_for, set_scale_override_provider
from src.gui.table.video_table_view import VideoTableView
from src.gui.theme import ThemeManager
from src.gui.widgets.collapsible_top_area import CollapsibleTopArea
from src.gui.widgets.filter_bar import FilterTuningBar
from src.gui.widgets.footer_bar import FooterBar
from src.gui.widgets.header_bar import HeaderBar
from src.gui.window_layout import (
    MainWindowCallbacks,
    TableDisplayCoordinator,
)
from src.gui.window_layout import build_menu_callbacks as assemble_menu_bar_callbacks


def connect_table_filters(
    filter_bar: FilterTuningBar,
    proxy_model: VideoSortFilterProxyModel,
    table_model: VideoTableModel,
    *,
    refresh_summary: Callable[[], None],
    on_column_filters_changed: Callable[[], None],
    sync_sort_keys: Callable[[], None],
    sync_chip_filters: Callable[[bool, bool], None] | None = None,
) -> None:
    """열 필터, 두 필터 칩, 정렬 키 변경을 프록시와 표 모델, 필터 요약에 연결"""

    def sync_acknowledged() -> None:
        table_model.set_chip_filters(
            proxy_model.sticky_acknowledged(),
            active=proxy_model.chip_filter_active,
        )

    def on_chips_changed(review: bool, vary: bool) -> None:
        proxy_model.set_chip_filters(review=review, vary=vary)
        sync_acknowledged()
        if sync_chip_filters is not None:
            sync_chip_filters(review, vary)
        refresh_summary()

    filter_bar.chip_filters_changed.connect(on_chips_changed)
    proxy_model.sticky_changed.connect(sync_acknowledged)
    proxy_model.column_filters_changed.connect(on_column_filters_changed)
    proxy_model.sort_keys_changed.connect(sync_sort_keys)


def connect_preview_info_refresh(
    table_view: VideoTableView,
    table_model: VideoTableModel,
    preview: PreviewController,
) -> None:
    """선택 수, 평가 결과, 임시 출력 해상도, 표시 설정이 바뀔 때 미리 보기 정보를 다시 읽게 연결"""
    table_view.selection_changed.connect(lambda _count: preview.refresh_video_info())
    table_model.modelReset.connect(preview.refresh_video_info)
    table_model.dataChanged.connect(lambda _top, _bottom, _roles=None: preview.refresh_video_info())
    table_model.config_changed.connect(preview.refresh_video_info)


@dataclass(frozen=True, slots=True)
class WindowShutdownSteps:
    """창 종료 승인 뒤 정리 순서대로 실행할 역할별 동작"""

    save_layout: Callable[[], None]
    reset_external_resync: Callable[[], None]
    cancel_restore: Callable[[], None]
    shutdown_tasks: Callable[[], None]
    close_preview_windows: Callable[[], None]
    shutdown_frame_analysis: Callable[[], None]
    shutdown_frame_compare: Callable[[], None]
    close_encode: Callable[[], None]
    shutdown_evaluator: Callable[[], None]
    shutdown_data_cleanup: Callable[[], None]
    close_session: Callable[[], None]


class WindowBindings:
    """창 생존 동안 유지하는 전역 연결의 등록과 승인된 종료의 해제 순서"""

    def __init__(
        self,
        window: QMainWindow,
        theme_manager: ThemeManager,
        on_theme_changed: Callable[[ThemePalette], None],
    ) -> None:
        self._window = window
        self._theme_manager = theme_manager
        self._on_theme_changed = on_theme_changed
        self._log_bridge: GuiLogBridge | None = None
        self._dialogs: DialogCoordinator | None = None
        self._steps_factory: Callable[[], WindowShutdownSteps] | None = None
        self.app_filter_installed = False
        self.theme_signal_connected = False

    def subscribe_theme(self) -> None:
        """테마 신호를 창의 적용 슬롯에 연결하고 구독 여부를 기록"""
        self._theme_manager.theme_changed.connect(self._on_theme_changed)
        self.theme_signal_connected = True

    def attach_log(self, bridge: GuiLogBridge) -> None:
        """앱 로거에 로그 브리지를 연결하고 해제 대상으로 보관"""
        self._log_bridge = bridge
        bridge.attach()

    def install_app_filter(self) -> None:
        """앱 이벤트 필터를 창에 설치하고 등록 여부를 기록"""
        if (app := QApplication.instance()) is not None:
            app.installEventFilter(self._window)
            self.app_filter_installed = True

    def bind_table_providers(
        self,
        *,
        scale_override: Callable[[str], str | None],
        scale_algorithm_applier: Callable[[list[VideoEvaluation], str | None], object],
        busy: Callable[[], bool],
    ) -> None:
        """행 툴팁과 우클릭 메뉴가 쓰는 전역 공급자를 같은 등록 지점에서 연결"""
        set_scale_override_provider(scale_override)
        set_scale_algorithm_applier(scale_algorithm_applier)
        set_busy_provider(busy)

    def configure_shutdown(
        self, steps_factory: Callable[[], WindowShutdownSteps], dialogs: DialogCoordinator
    ) -> None:
        """종료 시점에 역할별 정리 동작을 조회할 공급자와 대화상자 조정자를 보관"""
        self._steps_factory = steps_factory
        self._dialogs = dialogs

    def shutdown(self) -> None:
        """승인된 종료에서 앱 필터, 테마, 자원, 전역 공급자, 로그 연결을 기존 순서대로 해제"""
        if self.app_filter_installed:
            if (app := QApplication.instance()) is not None:
                app.removeEventFilter(self._window)
            self.app_filter_installed = False
        if self.theme_signal_connected:
            self._theme_manager.theme_changed.disconnect(self._on_theme_changed)
            self.theme_signal_connected = False
        steps_factory = self._steps_factory
        assert steps_factory is not None
        steps = steps_factory()
        steps.save_layout()
        # - 종료 중 점검이나 복원 판정이 분석 DB를 다시 열지 않게 세션을 닫기 전에 먼저 멈춤
        steps.reset_external_resync()
        steps.cancel_restore()
        steps.shutdown_tasks()
        steps.close_preview_windows()
        steps.shutdown_frame_analysis()
        steps.shutdown_frame_compare()
        steps.close_encode()
        steps.shutdown_evaluator()
        steps.shutdown_data_cleanup()
        steps.close_session()
        # - 창이 닫힌 뒤 표 툴팁과 우클릭 메뉴가 이 창의 세션을 다시 잡지 않도록 전역 등록을 비움
        set_scale_override_provider(None)
        set_scale_algorithm_applier(None)
        set_busy_provider(None)
        set_column_preset_applier(None)
        set_column_reset_applier(None)
        set_column_preset_provider(None)
        set_column_preset_reset_applier(None)
        if self._log_bridge is not None:
            self._log_bridge.detach()
        if self._dialogs is not None:
            self._dialogs.close_all()


@dataclass(frozen=True, slots=True)
class WindowCallbackBindings:
    """기본 위젯 시그널에 연결할 창 쪽 바인딩 메서드와 지연 입력"""

    root_dir_provider: Callable[[], str]
    on_browse_dir: Callable[[], None]
    on_add_dir: Callable[[], None]
    on_toggle_recursive: Callable[[bool], None]
    on_analyze_fast: Callable[[], None]
    on_analyze_full: Callable[[], None]
    on_analyze_frame: Callable[[], None]
    on_cancel: Callable[[], None]
    on_open_settings: Callable[[], None]
    on_filter_changed: Callable[[], None]
    on_exceptions_changed: Callable[[], None]
    on_selection_changed: Callable[[int], None]
    on_shortcut_analyze: Callable[[], None]
    on_reset_filters: Callable[[], None]
    on_show_logs: Callable[[], None]
    on_export_csv: Callable[[], None]
    on_focus_search: Callable[[], None]
    on_analyze_mode_changed: Callable[[str], None]
    on_open_exception_editor: Callable[[], None]
    on_manual_targets_requested: Callable[[list[VideoEvaluation], str | None], object]
    on_manual_targets_cleared: Callable[[], None]
    can_start_drag: Callable[[], bool]


_DERIVED_CALLBACK_FIELDS: frozenset[str] = frozenset(
    {
        "on_open_explorer",
        "on_append_exception",
        "on_append_exceptions",
        "on_remove_exceptions",
    }
)


def _shared_callback_values(bindings: WindowCallbackBindings) -> dict[str, Any]:
    """바인딩 필드를 MainWindowCallbacks와 대조하고 공용 필드 값을 그대로 추출

    - 파생 필드를 뺀 양쪽 필드가 어긋나면 콜백 누락을 조용히 넘기지 않도록 즉시 실패
    """
    binding_names = {field.name for field in fields(WindowCallbackBindings)}
    callback_names = {field.name for field in fields(MainWindowCallbacks)}
    derived_names = set(_DERIVED_CALLBACK_FIELDS)
    expected_names = callback_names - derived_names
    if not derived_names <= callback_names or binding_names != expected_names:
        raise ValueError(
            "WindowCallbackBindings 필드가 MainWindowCallbacks와 어긋남: "
            f"누락 {sorted(expected_names - binding_names)}, "
            f"초과 {sorted(binding_names - expected_names)}, "
            f"파생 누락 {sorted(derived_names - callback_names)}"
        )
    return {field.name: getattr(bindings, field.name) for field in fields(WindowCallbackBindings)}


def build_window_callbacks(
    bindings: WindowCallbackBindings,
    header_bar_provider: Callable[[], HeaderBar],
    filter_bar_provider: Callable[[], FilterTuningBar],
) -> MainWindowCallbacks:
    """창 쪽 바인딩 메서드로 위젯 시그널용 콜백 묶음을 조립

    - 탐색기 열기와 예외 목록 갱신은 조립 시점에 아직 없는 위젯을 지연 조회
    """
    shared = _shared_callback_values(bindings)
    return MainWindowCallbacks(
        **shared,
        on_open_explorer=lambda: open_root_in_explorer(header_bar_provider().path_edit.text()),
        on_append_exception=lambda keyword: update_filter_exceptions(
            filter_bar_provider(), [keyword], add=True
        ),
        on_append_exceptions=lambda keywords: update_filter_exceptions(
            filter_bar_provider(), keywords, add=True
        ),
        on_remove_exceptions=lambda keywords: update_filter_exceptions(
            filter_bar_provider(), keywords, add=False
        ),
    )


SETTINGS_PREWARM_DELAY_MS: int = 1000


@dataclass(frozen=True, slots=True)
class WindowStartupActions:
    """창 생성 뒤 이벤트 루프 진입 시점에 실행할 시작 동작 묶음"""

    restore: Callable[[], None]
    check_encode_resume: Callable[[], None]
    focus_table: Callable[[], None]
    prewarm_settings: Callable[[], None]


def schedule_window_startup(owner: QObject, actions: WindowStartupActions) -> None:
    """창 시작 직후 지연 호출을 기존 순서와 지연 시간으로 소유 객체에 예약"""
    # - 창이 그려진 뒤 복원해야 진행 표시와 완료 반영이 보이므로 이벤트 루프 진입 후 실행
    call_later(owner, 0, actions.restore)
    call_later(owner, 0, actions.check_encode_resume)
    # - 표 전용 명령(Space 미리 보기)은 표에 포커스가 있어야 동작하므로 시작 직후 표에 포커스를 둠
    call_later(owner, 0, actions.focus_table)
    # - 시작 직후의 복원과 첫 화면 표시가 끝난 뒤 생성해 시작 지연에 섞이지 않게 함
    call_later(owner, SETTINGS_PREWARM_DELAY_MS, actions.prewarm_settings)


@dataclass(frozen=True, slots=True)
class ManualTargetActions:
    """직접 지정 컨트롤러가 되돌리기, 알림, 화질 분석을 지연 호출하는 통로"""

    capture_state: Callable[[], UndoableSnapshot]
    record_change: Callable[[str, UndoableSnapshot], None]
    notify: Callable[[str], None]
    reload_frame_analysis: Callable[[], None]


def build_manual_target_host(
    *,
    parent: QWidget,
    session: SessionCoordinator,
    table_view: VideoTableView,
    is_busy: Callable[[], bool],
    re_evaluate: Callable[[Callable[[], None]], None],
    actions: ManualTargetActions,
) -> ManualTargetHost:
    """직접 지정 컨트롤러가 쓰는 호스트를 창의 지연 입력과 함께 조립"""
    return ManualTargetHost(
        parent=parent,
        session=session,
        table_view=table_view,
        is_busy=is_busy,
        re_evaluate=re_evaluate,
        capture_state=actions.capture_state,
        record_change=actions.record_change,
        notify=actions.notify,
        reload_frame_analysis=actions.reload_frame_analysis,
    )


@dataclass(frozen=True, slots=True)
class ShortcutHostContext:
    """단축키 컨트롤러가 직접 다루는 창 부품"""

    window: QMainWindow
    menu: MainMenuController
    session: SessionCoordinator
    header_bar: HeaderBar
    top_area: CollapsibleTopArea
    filter_bar: FilterTuningBar
    footer_bar: FooterBar
    table_view: VideoTableView
    dialogs: DialogCoordinator


@dataclass(frozen=True, slots=True)
class ShortcutHostActions:
    """단축키 컨트롤러가 창 런타임에 요청하는 동작 묶음"""

    is_busy: Callable[[], bool]
    request_manual_target: Callable[[str | None], bool]
    refresh_after_restore: Callable[[], None]
    refresh_folder: Callable[[], None]
    set_theme_mode: Callable[[str], None]
    clear_manual_targets: Callable[[], None]
    clear_column_filters: Callable[[], None]
    notify: Callable[[str], None]
    toggle_compare: Callable[[], None]
    sync_preset: Callable[[], None]


def build_shortcut_host(
    context: ShortcutHostContext,
    actions: ShortcutHostActions,
) -> ShortcutHost:
    """단축키 컨트롤러가 쓰는 호스트를 창 부품과 동작 묶음으로 조립"""
    return ShortcutHost(
        window=context.window,
        menu=context.menu,
        session=context.session,
        header_bar=context.header_bar,
        top_area=context.top_area,
        filter_bar=context.filter_bar,
        footer_bar=context.footer_bar,
        table_view=context.table_view,
        dialogs=context.dialogs,
        is_busy=actions.is_busy,
        request_manual_target=actions.request_manual_target,
        refresh_after_restore=actions.refresh_after_restore,
        refresh_folder=actions.refresh_folder,
        set_theme_mode=actions.set_theme_mode,
        clear_manual_targets=actions.clear_manual_targets,
        clear_column_filters=actions.clear_column_filters,
        notify=actions.notify,
        toggle_compare=actions.toggle_compare,
        sync_preset=actions.sync_preset,
    )


def create_shortcuts_and_columns(
    context: ShortcutHostContext,
    actions: ShortcutHostActions,
    *,
    initial_shortcuts: dict[str, str],
    view_override_active: Callable[[], bool],
) -> tuple[ShortcutsController, ColumnHistoryRecorder]:
    """단축키 컨트롤러를 만들고 초기 키를 적용한 뒤 열 이력 기록기를 함께 생성"""
    shortcuts = ShortcutsController(build_shortcut_host(context, actions))
    shortcuts.apply_shortcuts(initial_shortcuts)
    column_history = ColumnHistoryRecorder(
        context.table_view,
        capture_state=lambda: shortcuts.capture(columns=True),
        record_change=lambda label, before: shortcuts.record_change(label, before),
        is_suspended=view_override_active,
    )
    return shortcuts, column_history


@dataclass(frozen=True, slots=True)
class MenuCommandContext:
    """메뉴 명령 조립에 쓰는 런타임 협력자와 창 쪽 바인딩 통로"""

    table_view: VideoTableView
    header_bar: HeaderBar
    theme_manager: ThemeManager
    data_cleanup: DataCleanupController
    preview: PreviewController
    manual_targets: ManualTargetController
    frame_compare: FrameCompareController
    encode: EncodeCoordinator
    is_busy: Callable[[], bool]
    is_manual_target_busy: Callable[[], bool]
    set_status_text: Callable[[str], None]
    get_column_visibility: Callable[[], list[tuple[int, str, bool, bool]]]
    get_table_display: Callable[[], TableDisplayCoordinator]
    get_shortcuts: Callable[[], ShortcutsController]
    get_current_report: Callable[[], SummaryReport | None]
    refresh_encode_menu: Callable[[], None]
    open_settings: Callable[..., None]
    on_select_recent_dir: Callable[[str], None]
    on_clear_recent_dirs: Callable[[], None]
    close_window: Callable[[], object]
    on_show_help: Callable[[], None]
    on_open_tuner: Callable[[], None]
    on_refresh_folder: Callable[[], None]


def build_menu_bar_callbacks(
    shared: MainWindowCallbacks,
    context: MenuCommandContext,
) -> MenuBarCallbacks:
    """표 작업 수신자와 창/선택/표시 명령을 메뉴 콜백으로 조립

    - 표 작업은 실행 개수를 상태 문구로 바꾸는 공용 슬롯을 거침
    - 표시 조율자와 단축키는 메뉴가 만들어진 뒤에 쓰이므로 지연 조회
    """
    table_view = context.table_view
    table_slot = partial(
        table_command_slot,
        TableCommandPorts(
            is_busy=context.is_busy,
            set_status_text=context.set_status_text,
            file_notice=table_view.file_notice,
        ),
    )
    display = context.get_table_display
    callbacks = assemble_menu_bar_callbacks(
        shared,
        WindowMenuActions(
            on_select_recent_dir=context.on_select_recent_dir,
            on_clear_recent_dirs=context.on_clear_recent_dirs,
            on_close_window=context.close_window,
            on_set_theme_mode=context.theme_manager.set_mode,
            on_show_help=context.on_show_help,
            on_open_data_cleanup=context.data_cleanup.open_dialog,
            on_open_tuner=context.on_open_tuner,
            on_refresh_folder=context.on_refresh_folder,
            on_open_settings=context.open_settings,
            on_set_analyze_mode=lambda mode: context.header_bar.split_analyze.set_mode(
                mode, emit_signal=True
            ),
        ),
        SelectionMenuActions(
            on_play_selected=table_slot(
                table_view.play_selected, "선택한 {}개 영상을 재생했습니다."
            ),
            on_preview_selected=context.preview.preview_selected,
            on_open_preview_settings=context.preview.show_settings,
            on_reveal_selected=table_view.reveal_selected,
            on_copy_selected_names=table_slot(
                table_view.copy_selected_names,
                "선택한 {}개 파일명을 클립보드에 복사했습니다.",
            ),
            on_copy_selected_paths=table_slot(
                table_view.copy_selected_paths,
                "선택한 {}개 전체 경로를 클립보드에 복사했습니다.",
                keep_notice=True,
            ),
            on_add_selected_exception=table_slot(
                table_view.add_selected_to_exceptions,
                "선택한 {}개 항목을 예외 규칙에 추가했습니다.",
                require_idle=True,
            ),
            on_remove_selected_exception=table_slot(
                table_view.remove_selected_from_exceptions,
                "선택한 {}개 항목을 예외 규칙에서 제거했습니다.",
                require_idle=True,
            ),
            on_set_manual_target=lambda value: table_view.set_manual_target_for(None, value),
            on_clear_manual_targets=context.manual_targets.clear,
            on_set_scale_algorithm=lambda value: context.manual_targets.request_scale_algorithm(
                table_view.get_selected_evaluations(), value
            ),
            get_scale_algorithm_override=scale_override_for,
            get_selected_evaluations=table_view.get_selected_evaluations,
            on_compare_selected=context.frame_compare.toggle,
        ),
        DisplayMenuActions(
            on_reset_columns=lambda: display().reset_columns(),
            on_reset_sort=table_view.reset_table_sort,
            get_column_visibility=context.get_column_visibility,
            on_set_column_visible=lambda col, vis: display().set_column_visible(col, vis),
            on_select_column_preset=lambda key: display().apply_preset(key),
            on_fit_all_columns=lambda: display().fit_all(),
            on_set_compact_table=lambda enabled: display().set_compact(enabled),
            on_reset_column_preset=lambda: display().reset_preset_layout(),
        ),
    )
    shortcuts = context.get_shortcuts
    callbacks.on_undo = lambda: shortcuts().trigger_undo()
    callbacks.on_redo = lambda: shortcuts().trigger_redo()
    callbacks.get_manual_target_busy = context.is_manual_target_busy
    callbacks.get_result_policy = lambda: table_view.table_model.config.execution.result_policy
    callbacks.on_restore_selection = table_slot(
        table_view.restore_previous_selection,
        "이전 선택 {}개 영상을 복원했습니다.",
        require_idle=True,
    )
    callbacks.on_redo_selection = table_slot(
        table_view.redo_selection_restore,
        "선택 복원을 되돌려 {}개 영상을 선택했습니다.",
        require_idle=True,
        zero_status="복원했던 선택을 해제 상태로 되돌렸습니다.",
    )
    callbacks.on_open_shortcuts = lambda: context.open_settings(
        active_tab=SettingsDialog.TAB_SHORTCUTS
    )
    context.encode.attach_menu(
        callbacks,
        get_report=context.get_current_report,
        open_settings=lambda: context.open_settings(active_tab=SettingsDialog.TAB_EXECUTION),
        on_changed=context.refresh_encode_menu,
        header_bar=context.header_bar,
    )
    return callbacks


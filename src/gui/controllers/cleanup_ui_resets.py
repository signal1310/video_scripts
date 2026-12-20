"""데이터 정리의 화면 배치와 설정 항목 기본값 비교/복원

- 항목별 기본값 비교와 복원 동작, 그에 필요한 위젯 의존성을 이 객체가 소유
- 열 프리셋과 `session.state`는 호출 때 읽어 설정 초기화로 상태가 바뀌어도 최신 값을 씀
- 복원 결과는 컨트롤러가 모아 한 번만 저장하고, 이 모듈은 저장 호출을 하지 않음
- 표 선택 기억을 지울 저장소 연결은 `CleanupStorage`에서 받아 열고 닫기 책임을 한 곳에 모음
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from typing import Protocol

from PyQt6.QtWidgets import QWidget

from src.core.config import (
    BitrateModelConfig,
    ClassifierConfig,
    CodecWeightsConfig,
    EncodeConfig,
    ExecutionConfig,
    SavingsConfig,
    ThresholdsConfig,
)
from src.core.settings.state_codec import AppState
from src.core.settings.ui_state import (
    DEFAULT_ANALYZE_MODE,
    DEFAULT_THEME_MODE,
    GROUP_BY_NONE,
)
from src.gui.constants import PRESET_DEFAULT, WINDOW_DEFAULT_HEIGHT, WINDOW_DEFAULT_WIDTH
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.controllers.shortcuts_controller import ShortcutsController
from src.gui.menus.menu_bar import MainMenuController
from src.gui.table.column_presets import hidden_columns_for_preset, store_preset_layout
from src.gui.table.column_sizing import auto_fit_visible_columns
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from src.gui.theme import ThemeManager
from src.gui.widgets.collapsible_top_area import CollapsibleTopArea
from src.gui.widgets.filter_bar import FilterTuningBar
from src.gui.widgets.header_bar import HeaderBar
from src.gui.window_layout import TableDisplayCoordinator
from src.service.analysis_store import AnalysisStore
from src.service.data_cleanup_service import (
    UI_RESET_CLEANUP_ITEM_KEYS,
    CleanupItemKey,
    CleanupItemPreview,
)


class CleanupStoreSource(Protocol):
    """화면 초기화가 표 선택 기억을 지울 때 쓰는 저장소 연결"""

    def open_store(self) -> AbstractContextManager[AnalysisStore]:
        """호출 단위로 기본 저장소를 열고 닫는 연결"""
        ...


class CleanupUiSource(Protocol):
    """화면/설정 초기화가 쓰는 세션과 위젯 묶음

    - 읽기 전용 속성으로 선언해 frozen 의존성 묶음도 받을 수 있게 함
    """

    @property
    def parent(self) -> QWidget:
        """창 크기를 되돌릴 부모 위젯"""
        ...

    @property
    def session(self) -> SessionCoordinator:
        """설정 상태와 저장을 맡는 세션 조율자"""
        ...

    @property
    def table_view(self) -> VideoTableView:
        """열 순서, 숨김, 사용자 조절을 읽고 되돌릴 표 뷰"""
        ...

    @property
    def table_model(self) -> VideoTableModel:
        """열 개수와 인코딩 기록 표시를 맡는 표 모델"""
        ...

    @property
    def proxy_model(self) -> VideoSortFilterProxyModel:
        """정렬과 필터 상태를 되돌릴 프록시 모델"""
        ...

    @property
    def filter_bar(self) -> FilterTuningBar:
        """검색어, 칩, 예외 토큰, 좁게 보기를 반영하는 필터 바"""
        ...

    @property
    def top_area(self) -> CollapsibleTopArea:
        """상단 접힘 상태를 되돌릴 영역"""
        ...

    @property
    def header_bar(self) -> HeaderBar:
        """작업 폴더 경로를 읽는 머리글"""
        ...

    @property
    def menu(self) -> MainMenuController:
        """최근 폴더와 인코딩 상태를 갱신하는 메뉴 컨트롤러"""
        ...

    @property
    def table_display(self) -> TableDisplayCoordinator:
        """좁게 보기와 열 프리셋 표시를 맞추는 조율자"""
        ...

    @property
    def shortcuts(self) -> ShortcutsController:
        """사용자 지정 단축키를 적용하는 컨트롤러"""
        ...

    @property
    def theme(self) -> ThemeManager:
        """테마 모드를 적용하는 관리자"""
        ...

    @property
    def sync_widgets(self) -> Callable[[], None]:
        """세션 상태를 위젯에 다시 반영하는 콜백"""
        ...

    @property
    def re_evaluate(self) -> Callable[[], None]:
        """설정 변경 뒤 재평가를 요청하는 콜백"""
        ...

    @property
    def refresh_preview_stage_style(self) -> Callable[[], None]:
        """열린 미리 보기 창의 무대 스타일을 다시 적용하는 콜백"""
        ...


class CleanupUiResets:
    """화면 배치와 설정 항목의 기본값 비교와 복원 동작"""

    def __init__(self, source: CleanupUiSource, storage: CleanupStoreSource) -> None:
        self._source: CleanupUiSource = source
        self._storage: CleanupStoreSource = storage

    def previews(self) -> dict[CleanupItemKey, CleanupItemPreview]:
        """기본값과 다른 항목만 1건으로 셈(화면 스레드에서만 호출)"""
        checks = self.checks()
        return {key: CleanupItemPreview(key, 1 if checks[key]() else 0, 0, True) for key in UI_RESET_CLEANUP_ITEM_KEYS}

    def checks(self) -> dict[CleanupItemKey, Callable[[], bool]]:
        """화면과 설정 항목별로 기본값과 다른지 확인하는 함수"""
        return {
            "column_order": self.column_order_changed,
            "column_widths": self.column_widths_changed,
            "column_visibility": self.column_visibility_changed,
            "table_sort_group": self.sort_group_changed,
            "window_geometry": self.window_geometry_changed,
            "recent_dirs_selection": self.recent_dirs_changed,
            "criteria_settings": self.criteria_changed,
            "encode_settings": self.encode_settings_changed,
            "general_display_settings": self.general_display_changed,
            "shortcuts_settings": self.shortcuts_changed,
            "exception_rules": self.exception_rules_changed,
        }

    def actions(self) -> dict[CleanupItemKey, Callable[[], None]]:
        """화면과 설정 항목별로 기본값으로 되돌리는 함수"""
        return {
            "column_order": self.reset_column_order,
            "column_widths": self.reset_column_widths,
            "column_visibility": self.reset_column_visibility,
            "table_sort_group": self.reset_sort_group,
            "window_geometry": self.reset_window_geometry,
            "recent_dirs_selection": self.reset_recent_dirs_selection,
            "criteria_settings": self.reset_criteria,
            "encode_settings": self.reset_encode_settings,
            "general_display_settings": self.reset_general_display,
            "shortcuts_settings": self.reset_shortcuts,
            "exception_rules": self.reset_exception_rules,
        }

    def apply(self, keys: Sequence[CleanupItemKey]) -> None:
        """선택한 항목을 순서대로 기본값으로 되돌림"""
        actions = self.actions()
        for key in keys:
            actions[key]()

    def column_order_changed(self) -> bool:
        """열 순서가 기본 순서와 다른지"""
        view = self._source.table_view
        header = view.filter_header
        return any(header.visualIndex(col) != index for index, col in enumerate(view.DEFAULT_COL_ORDER))

    def column_widths_changed(self) -> bool:
        """사용자가 조절했거나 저장값을 복원한 열 폭이 있는지"""
        return self._source.table_view.has_user_resized_columns()

    def active_preset_hidden_columns(self) -> frozenset[int]:
        """활성 열 프리셋의 기본 숨김 열, 기본 프리셋은 표의 기본 숨김 열을 따름"""
        preset = self._source.session.state.ui.layout.column_preset
        if preset == PRESET_DEFAULT:
            return self._source.table_view.DEFAULT_HIDDEN_COLS
        return hidden_columns_for_preset(preset)

    def column_visibility_changed(self) -> bool:
        """현재 숨김 열이 활성 프리셋의 기본 숨김 열과 다른지"""
        source = self._source
        view = source.table_view
        hidden = {col for col in range(source.table_model.columnCount()) if view.isColumnHidden(col)}
        return hidden != set(self.active_preset_hidden_columns())

    def sort_group_changed(self) -> bool:
        """정렬, 필터, 검색어, 묶기, 접힌 그룹이 남아 있는지"""
        source = self._source
        return (
            bool(source.proxy_model.sort_stack)
            or source.proxy_model.is_any_filter_active()
            or bool(source.filter_bar.search_edit.text())
            or bool(source.table_view.group_model.group_by)
            or bool(source.session.state.ui.filters.collapsed_groups)
        )

    def window_geometry_changed(self) -> bool:
        """창 크기/위치, 상단 접힘, 가로 스크롤 저장값이 있는지"""
        layout = self._source.session.state.ui.layout
        return bool(layout.window_geometry) or layout.top_area_collapsed or layout.table_left_scroll > 0

    def recent_dirs_changed(self) -> bool:
        """최근 폴더나 표 선택 기억이 있는지"""
        state = self._source.session.state
        return (
            bool(state.paths.recent_dirs)
            or bool(state.ui.layout.table_top_filename)
            or bool(state.ui.layout.table_current_filename)
        )

    def criteria_changed(self) -> bool:
        """판별 기준, 절약, 코덱 가중치, 비트레이트 모델이 기본값과 다른지"""
        analysis = self._source.session.state.analysis
        return (
            analysis.thresholds != ThresholdsConfig()
            or analysis.savings != SavingsConfig()
            or analysis.codec_weights != CodecWeightsConfig()
            or analysis.bitrate_model != BitrateModelConfig()
        )

    def encode_settings_changed(self) -> bool:
        """인코딩 설정이나 실행 설정이 기본값과 다른지"""
        state = self._source.session.state
        return state.analysis.encode != EncodeConfig() or state.execution != ExecutionConfig()

    def general_display_changed(self) -> bool:
        """일반, 표시, 미리 보기, 비교 화면 설정이 기본값과 다른지"""
        state = self._source.session.state
        base = AppState()
        ui, base_ui = state.ui, base.ui
        return (
            state.display != base.display
            or ui.theme_mode != base_ui.theme_mode
            or ui.analyze_mode != base_ui.analyze_mode
            or ui.recursive_scan != base_ui.recursive_scan
            or ui.show_setting_hints != base_ui.show_setting_hints
            or ui.compact_table != base_ui.compact_table
            or ui.preview_info != base_ui.preview_info
            or ui.preview_seek_seconds != base_ui.preview_seek_seconds
            or ui.preview_volume != base_ui.preview_volume
            or ui.preview_muted != base_ui.preview_muted
            or ui.preview_playback_rate != base_ui.preview_playback_rate
            or ui.preview_fullscreen != base_ui.preview_fullscreen
            or ui.preview_always_on_top != base_ui.preview_always_on_top
            or ui.preview_background != base_ui.preview_background
            or ui.preview_frame_outline != base_ui.preview_frame_outline
            or ui.compare_magnify_filter != base_ui.compare_magnify_filter
            or ui.compare_top_bar_collapsed != base_ui.compare_top_bar_collapsed
        )

    def shortcuts_changed(self) -> bool:
        """사용자 지정 단축키가 있는지"""
        return bool(self._source.session.state.ui.shortcuts)

    def exception_rules_changed(self) -> bool:
        """예외 규칙이나 비활성 예외 목록이 있는지"""
        ui = self._source.session.state.ui
        return bool(ui.exception_tokens) or bool(ui.disabled_exception_tokens)

    def reset_column_order(self) -> None:
        """열 순서를 기본 순서로 되돌리고 저장 상태에 반영"""
        source = self._source
        view = source.table_view
        header = view.filter_header
        for index, col in enumerate(view.DEFAULT_COL_ORDER):
            current = header.visualIndex(col)
            if current != index:
                header.moveSection(current, index)
        self.persist_columns()

    def reset_column_widths(self) -> None:
        """열 너비를 다시 맞추고 사용자 조절 표시를 지워 저장 상태에 반영"""
        source = self._source
        view = source.table_view
        auto_fit_visible_columns(source.table_model, view, compact=source.filter_bar.is_compact())
        view.fit_name_column_to_contents(force=True)
        # - 초기화 뒤 저장값 복원이 다시 줄이지 않도록 사용자 조절 표시를 지움
        view.clear_user_resize_flags()
        self.persist_columns()

    def reset_column_visibility(self) -> None:
        """활성 프리셋의 기본 표시 열로 되돌리고 저장 상태에 반영"""
        source = self._source
        # - 활성 프리셋의 기본 표시 열로 되돌려, 다른 프리셋 이름 아래에 기본 프리셋의 표시 열이 저장되지 않게 함
        hidden = self.active_preset_hidden_columns()
        for col in range(source.table_model.columnCount()):
            source.table_view.setColumnHidden(col, col in hidden)
        self.persist_columns()

    def reset_sort_group(self) -> None:
        """정렬, 그룹, 필터, 검색어, 칩과 저장 상태를 모두 지움"""
        source = self._source
        source.table_view.reset_table_sort()
        source.table_view.group_model.expand_all_groups()
        source.table_view.group_model.set_group_by(GROUP_BY_NONE)
        source.filter_bar.set_row_group(GROUP_BY_NONE, label="", count=0)
        source.proxy_model.clear_all_column_filters()
        # - 칩은 시그널 없이 끄므로 프록시의 보기 필터와 고정 행도 함께 풀어야 표가 걸러진 채 남지 않음
        source.filter_bar.clear_chip_filters()
        source.proxy_model.reset_chip_filters()
        source.filter_bar.search_edit.clear()
        filters = source.session.state.ui.filters
        filters.search = ""
        filters.columns = {}
        filters.sort_keys = []
        filters.group_by = GROUP_BY_NONE
        filters.collapsed_groups = {}

    def reset_window_geometry(self) -> None:
        """창 크기를 기본값으로 되돌리고 상단 영역과 가로 스크롤 저장값을 지움"""
        source = self._source
        source.parent.resize(WINDOW_DEFAULT_WIDTH, WINDOW_DEFAULT_HEIGHT)
        source.top_area.set_collapsed(False)
        layout = source.session.state.ui.layout
        layout.window_geometry = ""
        layout.top_area_collapsed = False
        layout.table_left_scroll = 0

    def reset_recent_dirs_selection(self) -> None:
        """최근 폴더와 표 선택 기억을 저장소와 세션 메모리에서 지움"""
        source = self._source
        source.session.clear_recent_dirs(source.menu, source.header_bar.path_edit.text())
        layout = source.session.state.ui.layout
        layout.table_top_filename = ""
        layout.table_top_row = 0
        layout.table_current_filename = ""
        with self._storage.open_store() as store:
            store.clear_table_selections()
            store.clear_table_view_states()
        # - DB에서 지운 선택이 세션 메모리에서 되살아나 다시 저장되지 않도록 함께 비움
        source.session.clear_saved_selections()

    def reset_criteria(self) -> None:
        """판별 기준, 절약, 코덱 가중치, 비트레이트 모델을 기본값으로 되돌림"""
        analysis = self._source.session.state.analysis
        analysis.thresholds = ThresholdsConfig()
        analysis.savings = SavingsConfig()
        analysis.codec_weights = CodecWeightsConfig()
        analysis.bitrate_model = BitrateModelConfig()
        self.apply_config_reset()

    def reset_encode_settings(self) -> None:
        """인코딩 설정과 실행 설정을 기본값으로 되돌림"""
        state = self._source.session.state
        state.analysis.encode = EncodeConfig()
        state.execution = ExecutionConfig()
        self.apply_config_reset()

    def reset_general_display(self) -> None:
        """일반, 표시 설정과 테마, 좁게 보기, 위젯을 기본값으로 되돌림"""
        source = self._source
        state = source.session.state
        base = AppState()
        state.display = base.display
        ui, base_ui = state.ui, base.ui
        ui.preview_seek_seconds = base_ui.preview_seek_seconds
        ui.preview_volume = base_ui.preview_volume
        ui.preview_muted = base_ui.preview_muted
        ui.preview_playback_rate = base_ui.preview_playback_rate
        ui.preview_fullscreen = base_ui.preview_fullscreen
        ui.preview_always_on_top = base_ui.preview_always_on_top
        ui.preview_background = base_ui.preview_background
        ui.preview_frame_outline = base_ui.preview_frame_outline
        ui.compare_magnify_filter = base_ui.compare_magnify_filter
        ui.compare_top_bar_collapsed = base_ui.compare_top_bar_collapsed
        ui.preview_info = base_ui.preview_info
        ui.recursive_scan = base_ui.recursive_scan
        ui.show_setting_hints = base_ui.show_setting_hints
        ui.analyze_mode = DEFAULT_ANALYZE_MODE
        source.table_display.set_compact(base_ui.compact_table)
        source.theme.set_mode(DEFAULT_THEME_MODE)
        source.sync_widgets()
        # - 열려 있는 비교 뷰는 스스로 값을 다시 읽지 않으므로 배경, 테두리, 확대 표시 방식을 다시 적용
        source.refresh_preview_stage_style()
        self.apply_config_reset()

    def reset_shortcuts(self) -> None:
        """사용자 지정 단축키를 지우고 컨트롤러에 적용"""
        source = self._source
        source.session.state.ui.shortcuts = {}
        source.shortcuts.apply_shortcuts({})

    def reset_exception_rules(self) -> None:
        """예외 규칙과 비활성 목록을 지우고 분류기와 필터 바에 반영"""
        source = self._source
        source.session.state.ui.exception_tokens = []
        source.session.state.ui.disabled_exception_tokens = []
        source.filter_bar.set_exception_tokens([])
        source.filter_bar.set_disabled_exception_count(0)
        classifier = source.session.classifier
        if classifier is not None:
            classifier.set_exception_tokens([])
        self.apply_config_reset()

    def persist_columns(self) -> None:
        """바뀐 열 배치를 활성 프리셋 배치와 저장 상태에 반영하고 필터 바 라벨과 보기 메뉴를 다시 맞춤

        - 인코딩 임시 보기 중에는 화면의 열 배치가 평소 배치가 아니므로 저장하지 않고 라벨만 맞춤
        """
        source = self._source
        if not source.session.view_override_active:
            layout = source.session.state.ui.layout
            store_preset_layout(source.table_view, layout, layout.column_preset)
        source.table_display.sync_preset()

    def apply_config_reset(self) -> None:
        """되돌린 설정을 분류기와 표에 반영하고 캐시를 다시 평가"""
        source = self._source
        session = source.session
        config: ClassifierConfig = session.state.to_classifier_config()
        classifier = session.classifier
        if classifier is not None:
            classifier.set_config(config)
            classifier.set_recursive(session.state.ui.recursive_scan)
        session.sync_classifier_and_table(source.filter_bar, source.table_model, config)
        source.re_evaluate()
        # - 판별 기준과 인코딩 설정이 바뀌면 대상 수도 달라질 수 있어 인코딩 버튼 상태를 바로 다시 계산
        source.menu.refresh_encode_state()

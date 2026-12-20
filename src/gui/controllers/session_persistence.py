"""세션의 설정 상태, 표시 설정, 표 선택 저장을 한 곳에서 소유하는 모듈

- 설정 상태 참조와 저장 예약 타이머, 마지막 저장 기준을 함께 쥠
- 화면 밖에서 상태 객체가 교체되어도 저장 시점의 현재 상태를 기록함
- 저장 실패 경고는 진단 경로가 기대하는 기존 로거 이름을 유지함
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from typing import TYPE_CHECKING

from PyQt6.QtCore import QTimer

from src.core.models import SummaryReport
from src.core.settings.app_state import AppState, save_app_state
from src.core.settings.ui_state import UiLayoutState
from src.gui.table.column_presets import store_preset_layout
from src.gui.table.table_state_sync import (
    apply_saved_filters,
    apply_saved_sort,
    snapshot_column_filters,
    snapshot_sort_keys,
)
from src.gui.table.table_viewport_restore import attach_viewport_restore, capture_viewport_state
from src.gui.window_layout import export_top_area_collapsed, export_window_ui_state
from src.service.analysis_store import (
    load_manual_target_store,
    load_scale_algorithm_store,
    load_table_selection,
    load_table_view_state,
    save_manual_target_store,
    save_scale_algorithm_store,
    save_table_selection,
    save_table_view_state,
)
from src.service.analysis_work_records import (
    VIEW_STATE_FOCUS_FILENAME_KEY,
    VIEW_STATE_TOP_FILENAME_KEY,
)
from src.service.session import normalize_root_key

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QMainWindow

    from src.gui.table.proxy_model import VideoSortFilterProxyModel
    from src.gui.table.video_table_view import VideoTableView
    from src.gui.widgets import FilterTuningBar

FILTER_PERSIST_DEBOUNCE_MS: int = 500
# - src/core/diagnostics/breadcrumbs.py가 이 이름의 경고를 설정 손상 신호로 읽음
LOGGER_NAME: str = "src.gui.controllers.session_controller"


def _logger() -> logging.Logger:
    """설정 저장 실패 경고에 쓰는 진단 로거"""
    return logging.getLogger(LOGGER_NAME)


class SessionPersistence:
    """설정 상태 참조, 지연 저장 타이머, 선택 저장 기준을 소유하는 협력 객체"""

    def __init__(self, state: AppState) -> None:
        # - 저장 시점의 현재 상태를 쓰도록 상태 참조 자체를 소유함(설정 초기화 때 교체됨)
        self.state: AppState = state
        self.is_syncing: bool = False
        # - 인코딩 임시 보기 동안 저장 파이프라인이 평소 보기 설정을 덮지 않게 잠그는 표시
        self._view_override: bool = False
        self._filter_persist_timer: QTimer | None = None
        self._selection_persist_timer: QTimer | None = None
        self._pending_selection_save: tuple[str, frozenset[str]] | None = None
        self._saved_selections_by_root: dict[str, frozenset[str]] = {}
        # - 마지막으로 DB에 기록한 직접 지정, 크기 조절 방식 맵, 달라졌을 때만 다시 기록
        self.saved_manual_targets: dict[str, dict[str, str]] | None = None
        self.saved_scale_algorithms: dict[str, dict[str, str]] | None = None

    def persist(self, *, root_dir: str | None = None) -> None:
        """동기화 중이 아닐 때 통합 설정 상태를 안전하게 디스크에 저장"""
        if self.is_syncing:
            return
        if self._filter_persist_timer is not None:
            self._filter_persist_timer.stop()
        try:
            save_app_state(self.state, root_dir=root_dir)
        except Exception:
            _logger().warning("통합 설정 파일 저장 실패", exc_info=True)
        self.save_manual_targets_if_changed()
        self.save_scale_algorithms_if_changed()

    def save_manual_targets_if_changed(self) -> None:
        """출력 해상도 직접 지정 맵이 마지막 저장과 다를 때만 전용 DB 테이블에 기록"""
        current = self.state.copy_manual_target_tiers()
        if current == self.saved_manual_targets:
            return
        save_manual_target_store(current)
        self.saved_manual_targets = current

    def save_scale_algorithms_if_changed(self) -> None:
        """크기 조절 방식 지정 맵이 마지막 저장과 다를 때만 전용 DB 테이블에 기록"""
        current = self.state.copy_scale_algorithms()
        if current == self.saved_scale_algorithms:
            return
        save_scale_algorithm_store(current)
        self.saved_scale_algorithms = current

    def adopt_manual_target_maps(
        self,
        targets: dict[str, dict[str, str]],
        algorithms: dict[str, dict[str, str]],
    ) -> None:
        """다시 읽은 두 지정 맵을 상태와 저장 기준에 함께 반영

        - 저장 기준을 사본으로 함께 갱신해야 다음 저장이 DB에서 지운 지정을 메모리 값으로 되살리지 않음
        """
        self.state.replace_manual_target_maps(targets, algorithms)
        self.saved_manual_targets = self.state.copy_manual_target_tiers()
        self.saved_scale_algorithms = self.state.copy_scale_algorithms()

    def reload_manual_targets(self, attach: Callable[[], None]) -> None:
        """저장 데이터 정리 뒤 직접 지정 맵을 DB에서 다시 읽어 상태에 반영

        - 지운 지정이 메모리에 남아 다음 저장 때 되살아나지 않도록 저장 기준도 함께 비움
        - DB를 읽지 못하면 빈 기본값으로 바꾸지 않고 지금 메모리의 지정을 그대로 둠
        """
        try:
            targets = load_manual_target_store({}, strict=True)
            algorithms = load_scale_algorithm_store(strict=True)
        except (sqlite3.Error, OSError) as error:
            _logger().warning("영상별 지정을 다시 읽지 못해 현재 지정을 유지합니다: %s", error)
            attach()
            return
        self.adopt_manual_target_maps(targets, algorithms)
        attach()

    def set_view_override(self, active: bool) -> None:
        """인코딩 임시 보기 동안 표시 관련 저장을 잠그거나 푸는 표시를 바꿈"""
        self._view_override = bool(active)

    @property
    def view_override_active(self) -> bool:
        """임시 보기라 표시 관련 설정 저장을 잠근 상태인지"""
        return self._view_override

    def sync_filters_to_state(self, filter_bar: FilterTuningBar) -> None:
        """현재 검색 필터 입력을 AppState에 반영하고 타이핑마다 디스크 저장하지 않도록 저장을 지연"""
        if self._view_override:
            return
        self.state.set_filter_search(filter_bar.search_edit.text())
        self._schedule_persist()

    def sync_column_filters(self, proxy_model: VideoSortFilterProxyModel) -> None:
        """프록시 모델의 열별 필터 조건을 열 ID 키로 AppState에 반영하고 저장을 지연"""
        if self._view_override:
            return
        self.state.set_filter_columns(snapshot_column_filters(proxy_model))
        self._schedule_persist()

    def sync_sort_keys(self, proxy_model: VideoSortFilterProxyModel) -> None:
        """프록시 모델의 정렬 우선순위를 (열 ID, 오름차순 여부) 목록으로 AppState에 반영"""
        if self._view_override:
            return
        self.state.set_filter_sort_keys(snapshot_sort_keys(proxy_model))
        self._schedule_persist()

    def restore_table_state(
        self,
        proxy_model: VideoSortFilterProxyModel,
        table_view: VideoTableView,
    ) -> None:
        """저장된 열 필터와 정렬 우선순위를 프록시에 다시 적용, 복원 중 바뀌는 상태를 피하려고 저장값을 먼저 복사

        - 사라진 선택 값을 버린 열은 저장 상태도 같은 내용으로 고쳐 다음 실행에서 같은 안내가 반복되지 않게 함
        """
        columns = self.state.copy_filter_columns()
        sort_keys = self.state.copy_filter_sort_keys()
        changes = apply_saved_filters(proxy_model, columns)
        if changes:
            remaining = dict(columns)
            for key, snapshot in changes.items():
                if snapshot is None:
                    remaining.pop(key, None)
                else:
                    remaining[key] = snapshot
            self.state.set_filter_columns(remaining)
            self._schedule_persist()
        apply_saved_sort(proxy_model, table_view.filter_header, sort_keys)

    def set_preview_audio(self, volume_percent: int, muted: bool) -> None:
        """미리 보기 창의 음량과 음소거 상태를 AppState에 반영하고 슬라이더 드래그마다 저장하지 않도록 지연"""
        self.state.set_preview_audio(volume_percent, muted)
        self._schedule_persist()

    def set_preview_playback_rate(self, rate: float) -> None:
        """미리 보기 창의 배속을 AppState에 반영하고 지연 저장 예약"""
        self.state.set_preview_playback_rate(rate)
        self._schedule_persist()

    def schedule_preview_persist(self) -> None:
        """미리 보기 설정이 UI 상태에 바로 쓰인 뒤 연속 변경마다 저장하지 않도록 지연 저장 예약"""
        self._schedule_persist()

    def _schedule_persist(self) -> None:
        if self._filter_persist_timer is None:
            timer = QTimer()
            timer.setSingleShot(True)
            timer.setInterval(FILTER_PERSIST_DEBOUNCE_MS)
            timer.timeout.connect(self.persist)
            self._filter_persist_timer = timer
        self._filter_persist_timer.start()

    def clear_saved_selections(self) -> None:
        """저장 DB의 표 선택을 지운 뒤 세션이 기억한 선택 기준도 비움

        - 기준이 남으면 같은 선택을 다시 바꿨다고 보고 지운 값을 되살리므로 함께 비움
        """
        self._saved_selections_by_root.clear()
        self.cancel_selection_persist()

    def restore_pending_selection(self, root_dir: str, table_view: VideoTableView) -> None:
        """저장 DB에 남아 있는 작업 폴더의 선택 파일명을 다음 표 로드 시 복원하도록 예약"""
        if not root_dir:
            return
        root_key = normalize_root_key(root_dir)
        saved = frozenset(load_table_selection(root_key))
        self._saved_selections_by_root[root_key] = saved
        if saved:
            table_view.request_selection_restore(saved)

    def restore_pending_view_state(self, root_dir: str, table_view: VideoTableView) -> None:
        """저장 DB에 남아 있는 작업 폴더의 맨 위 행과 포커스 행을 다음 표 로드 시 복원하도록 예약"""
        if not root_dir:
            return
        state = load_table_view_state(normalize_root_key(root_dir))
        top = state.get(VIEW_STATE_TOP_FILENAME_KEY)
        focus = state.get(VIEW_STATE_FOCUS_FILENAME_KEY)
        top_filename = top if isinstance(top, str) else ""
        # - 없는 기록이면 빈 예약으로 이전 폴더의 남은 맨 위 기준과 포커스 예약을 놓음
        table_view.request_top_restore(top_filename, 0)
        if not top_filename:
            # - 행 재구성 때 이전 폴더의 세로 스크롤 값이 남지 않도록 맨 위로 되돌림
            scroll_bar = table_view.verticalScrollBar()
            if scroll_bar is not None:
                scroll_bar.setValue(scroll_bar.minimum())
        attach_viewport_restore(
            table_view,
            UiLayoutState(table_current_filename=focus if isinstance(focus, str) else ""),
            fallback_to_top=True,
        )

    def save_current_view_state(
        self, report: SummaryReport | None, table_view: VideoTableView
    ) -> None:
        """현재 로드된 리포트의 작업 폴더에 맨 위 행과 포커스 행 파일명을 즉시 기록

        - 임시 보기 중에는 평소 보기 기록을 덮지 않도록 저장하지 않음
        - 빈 표에서는 맨 위 행이 없으므로 이전에 저장한 기록을 유지
        """
        if self._view_override or report is None or not report.root_dir:
            return
        top = table_view.top_visible_row_key()
        if top is None:
            return
        _, current = capture_viewport_state(table_view)
        save_table_view_state(
            normalize_root_key(report.root_dir),
            {
                VIEW_STATE_TOP_FILENAME_KEY: top[0],
                VIEW_STATE_FOCUS_FILENAME_KEY: current,
            },
        )

    def schedule_selection_persist(
        self, report: SummaryReport | None, table_view: VideoTableView
    ) -> None:
        """표 선택 변경을 디바운스해 작업 폴더별 선택 DB 테이블에 저장 예약"""
        # - 임시 보기의 선택은 화면에만 두고 복원 때 평소 선택으로 되돌리므로 저장하지 않음
        if self._view_override or report is None or not report.root_dir:
            return
        root_key = normalize_root_key(report.root_dir)
        names = frozenset(table_view.get_selected_filenames())
        if self._saved_selections_by_root.get(root_key) == names:
            self._pending_selection_save = None
            if self._selection_persist_timer is not None:
                self._selection_persist_timer.stop()
            return
        self._pending_selection_save = (root_key, names)
        if self._selection_persist_timer is None:
            timer = QTimer()
            timer.setSingleShot(True)
            timer.setInterval(FILTER_PERSIST_DEBOUNCE_MS)
            timer.timeout.connect(self.flush_pending_selection)
            self._selection_persist_timer = timer
        self._selection_persist_timer.start()

    def flush_pending_selection(self) -> None:
        """예약된 선택 목록 저장을 즉시 DB에 기록"""
        if self._selection_persist_timer is not None:
            self._selection_persist_timer.stop()
        pending, self._pending_selection_save = self._pending_selection_save, None
        if pending is None:
            return
        root_key, names = pending
        self._write_selection_if_changed(root_key, names)

    def cancel_selection_persist(self) -> None:
        """뷰 초기화 중 빈 선택이 DB를 덮어쓰지 않도록 대기 중인 선택 저장을 취소"""
        self._pending_selection_save = None
        if self._selection_persist_timer is not None:
            self._selection_persist_timer.stop()

    def save_current_selection(
        self, report: SummaryReport | None, table_view: VideoTableView
    ) -> None:
        """현재 로드된 리포트가 있을 때 해당 작업 폴더의 선택 파일명을 DB에 즉시 기록

        - 임시 보기의 선택은 화면에만 두므로 저장하지 않고, 대기 중인 평소 선택 저장도 그대로 둠
        """
        if self._view_override:
            return
        self.cancel_selection_persist()
        if report is None or not report.root_dir:
            return
        self._write_selection_if_changed(
            normalize_root_key(report.root_dir), frozenset(table_view.get_selected_filenames())
        )

    def _write_selection_if_changed(self, root_key: str, names: frozenset[str]) -> None:
        if not root_key or self._saved_selections_by_root.get(root_key) == names:
            return
        save_table_selection(root_key, names)
        self._saved_selections_by_root[root_key] = names

    def save_window_state(
        self,
        window: QMainWindow,
        table_view: VideoTableView,
        *,
        report: SummaryReport | None = None,
    ) -> None:
        """현재 창 지오메트리와 테이블 헤더 상태를 직렬화해 저장하고 선택도 함께 기록

        - 입력을 마치지 않고 창을 닫아도 방금 친 검색어가 저장값에 반영되게 함
        - 임시 보기 중에는 지금 열 배치, 프리셋, 선택, 시작 위치를 평소 보기로 저장하지 않음
        """
        filter_bar = getattr(window, "filter_bar", None)
        if filter_bar is not None:
            filter_bar.flush_pending()
        geom_b64, _ = export_window_ui_state(window, table_view)
        self.state.record_window_frame(geom_b64, export_top_area_collapsed(window))
        if self.view_override_active:
            self.persist()
            return
        # - 활성 프리셋 배치에도 현재 배치를 남겨 다음 실행에서 그 프리셋을 고르면 같은 배치가 나오게 함
        #   프리셋 기본 배치 그대로면 저장 키를 두지 않아 초기화한 상태가 종료 때 되살아나지 않음
        layout_state = self.state.layout_for_storage()
        store_preset_layout(table_view, layout_state, layout_state.column_preset)
        # - 빈 표에서는 맨 위 행이 없으므로 이전에 저장한 위치를 유지
        if (top := table_view.top_visible_row_key()) is not None:
            self.state.record_table_top_position(*top)
        left, current = capture_viewport_state(table_view)
        self.state.record_table_viewport(left, current)
        self.save_current_selection(report, table_view)
        self.save_current_view_state(report, table_view)
        self.persist()


__all__ = ["FILTER_PERSIST_DEBOUNCE_MS", "SessionPersistence"]

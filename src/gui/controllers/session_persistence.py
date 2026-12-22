"""세션의 설정 상태, 표시 설정, 표 선택 저장을 한 곳에서 소유하는 모듈

- 설정 상태 참조와 저장 예약 타이머, 마지막 저장 기준을 함께 쥠
- 화면 밖에서 상태 객체가 교체되어도 저장 시점의 현재 상태를 기록함
- 저장 실패 경고는 진단 경로가 기대하는 기존 로거 이름을 유지함
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from typing import TYPE_CHECKING

from PyQt6.QtCore import QTimer

from src.core.models import SummaryReport
from src.core.resolution_tiers import copy_manual_targets
from src.core.settings.app_state import AppState, save_app_state
from src.core.settings.state_codec import filter_state_from_dict, filter_state_to_dict
from src.core.settings.ui_state import GROUP_BY_NONE, UiFilterState, UiLayoutState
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
from src.service.analysis_table_records import (
    VIEW_STATE_CHIP_FILTERS_KEY,
    VIEW_STATE_FOCUS_FILENAME_KEY,
    VIEW_STATE_TOP_FILENAME_KEY,
    VIEW_STATE_VIEW_FILTERS_KEY,
)
from src.service.session import normalize_root_key

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QMainWindow

    from src.gui.table.proxy_model import VideoSortFilterProxyModel
    from src.gui.table.table_model import VideoTableModel
    from src.gui.table.video_table_view import VideoTableView
    from src.gui.widgets import FilterTuningBar

CHIP_REVIEW_KEY: str = "review"
CHIP_VARY_KEY: str = "vary"

FILTER_PERSIST_DEBOUNCE_MS: int = 500
# - src/core/diagnostics/breadcrumbs.py가 이 이름의 경고를 설정 손상 신호로 읽음
LOGGER_NAME: str = "src.gui.controllers.session_controller"


def _logger() -> logging.Logger:
    """설정 저장 실패 경고에 쓰는 진단 로거"""
    return logging.getLogger(LOGGER_NAME)


def _copy_filters(filters: UiFilterState) -> UiFilterState:
    """필터와 행 묶기 상태의 독립 복사본 반환"""
    return UiFilterState(
        search=filters.search,
        columns=dict(filters.columns),
        sort_keys=list(filters.sort_keys),
        group_by=filters.group_by,
        collapsed_groups={key: list(labels) for key, labels in filters.collapsed_groups.items()},
    )


def _decode_folder_view_state(
    record: Mapping[str, object],
) -> tuple[UiFilterState, tuple[bool, bool]] | None:
    """폴더 보기 상태 레코드에서 필터와 칩 상태를 읽음, 보기 필터 키가 없으면 None"""
    raw = record.get(VIEW_STATE_VIEW_FILTERS_KEY)
    if not isinstance(raw, dict):
        return None
    chips_raw = record.get(VIEW_STATE_CHIP_FILTERS_KEY)
    chips: Mapping[str, object] = chips_raw if isinstance(chips_raw, dict) else {}
    return (
        filter_state_from_dict(raw),
        (chips.get(CHIP_REVIEW_KEY) is True, chips.get(CHIP_VARY_KEY) is True),
    )


def _encode_folder_view_state(
    filters: UiFilterState, chips: tuple[bool, bool]
) -> dict[str, object]:
    """폴더 보기 상태 레코드에 합쳐 쓸 필터와 칩 상태 사전"""
    return {
        VIEW_STATE_VIEW_FILTERS_KEY: filter_state_to_dict(filters),
        VIEW_STATE_CHIP_FILTERS_KEY: {CHIP_REVIEW_KEY: chips[0], CHIP_VARY_KEY: chips[1]},
    }


def _reconcile_manual_map(
    current: Mapping[str, Mapping[str, str]],
    saved: Mapping[str, Mapping[str, str]] | None,
    reloaded: Mapping[str, Mapping[str, str]],
) -> dict[str, dict[str, str]]:
    """다시 읽은 지정 맵을 마지막 저장 기준과 현재 메모리로 항목별 비교해 합침

    - 저장 기준이 없으면 빈 기준으로 보아, 현재 항목은 아직 저장하지 못한 변경으로 유지하고 DB에만 있는 항목은 반영
    - 현재 값이 저장 기준과 다르면 아직 저장하지 못한 변경이므로 메모리 값을 유지
    - 현재 값이 저장 기준과 같으면 다른 경로에서 바뀐 DB 결과를 반영
    """
    baseline = saved if saved is not None else {}
    merged: dict[str, dict[str, str]] = {}
    roots = set(current) | set(baseline) | set(reloaded)
    for root in roots:
        current_entries = current.get(root, {})
        saved_entries = baseline.get(root, {})
        reloaded_entries = reloaded.get(root, {})
        filenames = set(current_entries) | set(saved_entries) | set(reloaded_entries)
        entries: dict[str, str] = {}
        for filename in filenames:
            current_value = current_entries.get(filename)
            saved_value = saved_entries.get(filename)
            chosen = (
                current_value
                if current_value != saved_value
                else reloaded_entries.get(filename)
            )
            if chosen is not None:
                entries[filename] = chosen
        if entries:
            merged[root] = entries
    return merged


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
        # - 초기 상태는 DB에서 읽은 지정 맵이므로 그 사본을 마지막 저장 기준으로 두어 DB에서 지운 지정이 반영되게 함
        #   마지막으로 DB에 기록한 직접 지정, 크기 조절 방식 맵, 달라졌을 때만 다시 기록
        self.saved_manual_targets: dict[str, dict[str, str]] | None = copy_manual_targets(
            self.state.ui.manual_target_tiers
        )
        self.saved_scale_algorithms: dict[str, dict[str, str]] | None = copy_manual_targets(
            self.state.ui.scale_algorithms
        )
        # - 현재 폴더의 표 필터와 칩 상태, 폴더별 레코드가 유일한 저장소
        self._current_root_key: str = ""
        self._current_filters: UiFilterState = UiFilterState()
        self._current_chips: tuple[bool, bool] = (False, False)
        self._legacy_filters: UiFilterState | None = None
        if self.state.ui.filters != UiFilterState():
            # - 업그레이드 첫 실행에서는 설정 파일의 옛 필터를 첫 폴더 레코드로 한 번만 옮김
            #   폴더를 고르기 전에 종료해도 남도록 AppState 값은 마이그레이션이 소비할 때까지 유지
            self._legacy_filters = _copy_filters(self.state.ui.filters)
        self._view_state_dirty: bool = False
        self._view_state_timer: QTimer | None = None
        self._applying_view_state: bool = False

    def persist(self, *, root_dir: str | None = None) -> None:
        """동기화 중이 아닐 때 통합 설정 상태를 안전하게 디스크에 저장"""
        if self.is_syncing:
            return
        if self._filter_persist_timer is not None:
            self._filter_persist_timer.stop()
        self.flush_folder_view_state()
        try:
            save_app_state(self.state, root_dir=root_dir)
        except Exception:
            _logger().warning("통합 설정 파일 저장 실패", exc_info=True)
        self.save_manual_targets_if_changed()
        self.save_scale_algorithms_if_changed()

    def save_manual_targets_if_changed(self) -> None:
        """출력 해상도 직접 지정 맵이 마지막 저장과 다를 때만 전용 DB 테이블에 기록

        - 저장에 실패하면 기준을 유지해 다음 저장에서 다시 시도함
        """
        current = self.state.copy_manual_target_tiers()
        if current == self.saved_manual_targets:
            return
        if save_manual_target_store(current):
            self.saved_manual_targets = current
            return
        _logger().warning("출력 해상도 직접 지정 맵 저장에 실패해 다음 저장에서 다시 시도합니다")

    def save_scale_algorithms_if_changed(self) -> None:
        """크기 조절 방식 지정 맵이 마지막 저장과 다를 때만 전용 DB 테이블에 기록

        - 저장에 실패하면 기준을 유지해 다음 저장에서 다시 시도함
        """
        current = self.state.copy_scale_algorithms()
        if current == self.saved_scale_algorithms:
            return
        if save_scale_algorithm_store(current):
            self.saved_scale_algorithms = current
            return
        _logger().warning("영상별 크기 조절 방식 지정 맵 저장에 실패해 다음 저장에서 다시 시도합니다")

    def adopt_manual_target_maps(
        self,
        targets: dict[str, dict[str, str]],
        algorithms: dict[str, dict[str, str]],
    ) -> None:
        """다시 읽은 두 지정 맵을 현재 메모리와 저장 기준으로 항목별 조정해 상태에 반영

        - 저장 기준에 없는 미저장 맵 변경은 보존하고, 미저장 변경이 없는 항목은 DB 결과를 반영
        - 저장 기준은 합친 결과가 아니라 DB에서 읽은 결과로 맞춰 다음 저장이 미저장 변경을 다시 시도
        """
        merged_targets = _reconcile_manual_map(
            self.state.ui.manual_target_tiers, self.saved_manual_targets, targets
        )
        merged_algorithms = _reconcile_manual_map(
            self.state.ui.scale_algorithms, self.saved_scale_algorithms, algorithms
        )
        self.state.replace_manual_target_maps(merged_targets, merged_algorithms)
        self.saved_manual_targets = copy_manual_targets(targets)
        self.saved_scale_algorithms = copy_manual_targets(algorithms)

    def _replace_manual_target_maps(
        self,
        targets: Mapping[str, Mapping[str, str]],
        algorithms: Mapping[str, Mapping[str, str]],
    ) -> None:
        """DB에서 다시 읽은 두 맵을 메모리와 저장 기준에 그대로 반영

        - 저장 데이터 정리처럼 DB 삭제가 확정된 경로에서 미저장 변경도 버리게 함
        - 저장 기준도 같은 결과로 맞춰 지운 지정이 다음 저장에서 되살아나지 않게 함
        """
        self.state.replace_manual_target_maps(
            copy_manual_targets(targets, drop_empty=True),
            copy_manual_targets(algorithms, drop_empty=True),
        )
        self.saved_manual_targets = copy_manual_targets(targets)
        self.saved_scale_algorithms = copy_manual_targets(algorithms)

    def reload_manual_targets(self, attach: Callable[[], None]) -> None:
        """저장 데이터 정리 뒤 직접 지정 맵을 DB에서 다시 읽어 상태에 반영

        - DB에서 지운 지정이 미저장 변경이라도 메모리와 저장 기준에서 함께 지움
        - DB를 읽지 못하면 빈 기본값으로 바꾸지 않고 지금 메모리의 지정을 그대로 둠
        """
        try:
            targets = load_manual_target_store({}, strict=True)
            algorithms = load_scale_algorithm_store(strict=True)
        except (sqlite3.Error, OSError) as error:
            _logger().warning("영상별 지정을 다시 읽지 못해 현재 지정을 유지합니다: %s", error)
            attach()
            return
        self._replace_manual_target_maps(targets, algorithms)
        attach()

    def set_view_override(self, active: bool) -> None:
        """인코딩 임시 보기 동안 표시 관련 저장을 잠그거나 푸는 표시를 바꿈"""
        active_flag = bool(active)
        if active_flag and not self._view_override:
            # - 임시 보기로 들어갈 때 대기 중인 평소 보기 저장이 타이머로 실행되지 않게 멈춤
            self._stop_view_state_timer()
        self._view_override = active_flag

    @property
    def view_override_active(self) -> bool:
        """임시 보기라 표시 관련 설정 저장을 잠근 상태인지"""
        return self._view_override

    @property
    def view_filters(self) -> UiFilterState:
        """현재 폴더의 필터, 정렬, 행 묶기 상태"""
        return self._current_filters

    @property
    def filters(self) -> UiFilterState:
        """행 묶기 조율자가 읽고 쓰는 현재 폴더 필터 상태"""
        return self._current_filters

    def load_folder_view_state(self, root_dir: str) -> None:
        """작업 폴더 레코드에서 필터와 칩 상태를 읽어 현재 폴더 상태로 옮김

        - 레코드가 없으면 업그레이드 첫 실행의 옛 AppState 필터를 이 폴더 기록으로 한 번 옮김
        - 처음 보는 폴더는 기본값(검색 없음, 필터 없음, 묶기 없음, 칩 꺼짐)으로 시작
        - 임시 보기 중에는 레코드를 읽지 않음
        """
        if self._view_override:
            return
        previous_root = self._current_root_key
        previous_filters = _copy_filters(self._current_filters)
        previous_chips = self._current_chips
        self._stop_view_state_timer()
        self._view_state_dirty = False
        self._current_root_key = normalize_root_key(root_dir) if root_dir.strip() else ""
        self._current_filters = UiFilterState()
        self._current_chips = (False, False)
        if not self._current_root_key:
            return
        decoded = _decode_folder_view_state(load_table_view_state(self._current_root_key))
        if decoded is not None:
            self._current_filters, self._current_chips = decoded
            self._clear_legacy_filters()
            return
        if not previous_root and (
            previous_filters != UiFilterState() or previous_chips != (False, False)
        ):
            # - 폴더를 고르기 전 빈 화면에서 바꾼 필터는 처음 고른 폴더의 초기 상태로 옮김
            self._current_filters = previous_filters
            self._current_chips = previous_chips
            if not self._write_folder_view_state():
                self._view_state_dirty = True
            return
        if self._legacy_filters is not None:
            self._current_filters = _copy_filters(self._legacy_filters)
            if not self._write_folder_view_state():
                self._view_state_dirty = True

    def _clear_legacy_filters(self) -> None:
        """업그레이드 옛 필터를 마이그레이션이나 초기화로 더 쓰지 않게 AppState와 메모리에서 지움"""
        self._legacy_filters = None
        self.state.ui.filters = UiFilterState()

    def sync_filters_to_state(self, filter_bar: FilterTuningBar) -> None:
        """현재 검색 필터 입력을 현재 폴더 상태에 반영하고 저장을 지연"""
        if self._view_override or self._applying_view_state:
            return
        self._current_filters.search = filter_bar.search_edit.text()
        self._schedule_view_state_save()

    def sync_column_filters(self, proxy_model: VideoSortFilterProxyModel) -> None:
        """프록시 모델의 열별 필터 조건을 열 ID 키로 현재 폴더 상태에 반영하고 저장을 지연"""
        if self._view_override or self._applying_view_state:
            return
        self._current_filters.columns = snapshot_column_filters(proxy_model)
        self._schedule_view_state_save()

    def sync_sort_keys(self, proxy_model: VideoSortFilterProxyModel) -> None:
        """프록시 모델의 정렬 우선순위를 현재 폴더 상태에 반영하고 저장을 지연"""
        if self._view_override or self._applying_view_state:
            return
        self._current_filters.sort_keys = snapshot_sort_keys(proxy_model)
        self._schedule_view_state_save()

    def sync_chip_filters(self, *, review: bool, vary: bool) -> None:
        """두 칩의 켜짐 상태를 현재 폴더 상태에 반영하고 저장을 지연"""
        if self._view_override or self._applying_view_state:
            return
        chips = (bool(review), bool(vary))
        if self._current_chips == chips:
            return
        self._current_chips = chips
        self._schedule_view_state_save()

    def set_view_filter_search(self, search: str) -> None:
        """되돌리기 복원처럼 검색어를 직접 바꿀 때 현재 폴더 상태에 반영"""
        if self._view_override or self._applying_view_state:
            return
        self._current_filters.search = search
        self._schedule_view_state_save()

    def reset_view_filters(self) -> None:
        """현재 폴더의 정렬, 검색, 열 필터, 묶기/접힘, 칩 상태를 기본값으로 되돌림"""
        self._clear_legacy_filters()
        filters = self._current_filters
        filters.search = ""
        filters.columns = {}
        filters.sort_keys = []
        filters.group_by = GROUP_BY_NONE
        filters.collapsed_groups = {}
        self._current_chips = (False, False)
        if self._view_override or self._applying_view_state:
            return
        self._schedule_view_state_save()

    def reset_current_folder_view_state(self) -> None:
        """현재 폴더의 보기 필터 상태를 기본값으로 되돌리고 레코드에도 바로 기록"""
        self._clear_legacy_filters()
        self._current_filters = UiFilterState()
        self._current_chips = (False, False)
        self._stop_view_state_timer()
        if self._view_override:
            self._view_state_dirty = False
            return
        self._view_state_dirty = not self._write_folder_view_state()

    def persist_folder_view_state(self) -> None:
        """행 묶기 변경처럼 즉시 저장이 필요한 폴더 보기 상태 변경을 레코드에 기록"""
        if self._view_override:
            return
        self._view_state_dirty = True
        self.flush_folder_view_state()

    def flush_folder_view_state(self) -> None:
        """대기 중인 현재 폴더 보기 상태를 레코드에 기록"""
        if self._view_override:
            return
        self._stop_view_state_timer()
        if not self._view_state_dirty:
            return
        if not self._write_folder_view_state():
            self._view_state_dirty = True
            return
        self._view_state_dirty = False

    def _schedule_view_state_save(self) -> None:
        self._view_state_dirty = True
        if self._view_override:
            return
        if self._view_state_timer is None:
            timer = QTimer()
            timer.setSingleShot(True)
            timer.setInterval(FILTER_PERSIST_DEBOUNCE_MS)
            timer.timeout.connect(self._on_view_state_timeout)
            self._view_state_timer = timer
        self._view_state_timer.start()

    def _on_view_state_timeout(self) -> None:
        self.flush_folder_view_state()

    def _stop_view_state_timer(self) -> None:
        if self._view_state_timer is not None:
            self._view_state_timer.stop()

    def _write_folder_view_state(self, root_key: str | None = None) -> bool:
        """현재 폴더 보기 상태를 레코드에 기록하고 성공 여부를 반환, 성공 시 옛 필터 마이그레이션을 끝냄"""
        if self._view_override:
            return False
        key = self._current_root_key if root_key is None else root_key
        if not key:
            return False
        saved = save_table_view_state(
            key, _encode_folder_view_state(self._current_filters, self._current_chips)
        )
        if saved:
            self._clear_legacy_filters()
        return saved

    @contextmanager
    def applying_folder_state(self) -> Generator[None, None, None]:
        """폴더 보기 상태를 화면에 적용하는 동안 변경 신호가 레코드를 덮지 않게 잠금"""
        previous = self._applying_view_state
        self._applying_view_state = True
        try:
            yield
        finally:
            self._applying_view_state = previous

    def restore_table_state(
        self,
        proxy_model: VideoSortFilterProxyModel,
        table_view: VideoTableView,
    ) -> None:
        """현재 폴더의 열 필터와 정렬 우선순위를 프록시에 다시 적용, 복원 중 바뀌는 상태를 피하려고 저장값을 먼저 복사

        - 사라진 선택 값을 버린 열은 현재 폴더 레코드도 같은 내용으로 고쳐 다음 실행에서 같은 안내가 반복되지 않게 함
        - 정렬은 이전 폴더의 스택을 지운 뒤 저장된 우선순위를 다시 쌓음
        """
        with self.applying_folder_state():
            columns = dict(self._current_filters.columns)
            sort_keys = list(self._current_filters.sort_keys)
            changes = apply_saved_filters(proxy_model, columns)
            if changes:
                remaining = dict(columns)
                for key, snapshot in changes.items():
                    if snapshot is None:
                        remaining.pop(key, None)
                    else:
                        remaining[key] = snapshot
                self._current_filters.columns = remaining
                if not self._view_override:
                    self._view_state_dirty = not self._write_folder_view_state()
            table_view.reset_table_sort()
            apply_saved_sort(proxy_model, table_view.filter_header, sort_keys)

    def apply_chip_filters(
        self,
        filter_bar: FilterTuningBar,
        proxy_model: VideoSortFilterProxyModel,
        table_model: VideoTableModel,
        *,
        hold_until_report: bool = False,
    ) -> None:
        """현재 폴더의 칩 켜짐을 필터 바와 프록시, 표 모델에 반영

        - 폴더 진입 직후에는 첫 표 반영 전까지 대상 수 0 갱신이 복원한 켜짐을 풀지 않게 미룸
        """
        review, vary = self._current_chips
        with self.applying_folder_state():
            filter_bar.restore_chip_filters(review=review, vary=vary, hold=hold_until_report)
            proxy_model.set_chip_filters(
                review=filter_bar.review_filter_enabled,
                vary=filter_bar.vary_filter_enabled,
            )
            table_model.set_chip_filters(
                proxy_model.sticky_acknowledged(),
                active=proxy_model.chip_filter_active,
            )

    def snapshot_folder_view_state(
        self,
        filter_bar: FilterTuningBar,
        proxy_model: VideoSortFilterProxyModel,
        table_view: VideoTableView,
    ) -> None:
        """지금 화면의 검색, 열 필터, 정렬, 묶기/접힘, 칩 상태를 현재 폴더 상태로 모음

        - 임시 보기 중에는 평소 보기 레코드를 건드리지 않음
        - 위젯을 거치지 않은 변경도 남기도록 레코드에 쓰기 직전에 호출
        """
        if self._view_override or self._applying_view_state:
            return
        filters = self._current_filters
        filters.search = filter_bar.search_edit.text()
        filters.columns = snapshot_column_filters(proxy_model)
        filters.sort_keys = snapshot_sort_keys(proxy_model)
        group_model = table_view.group_model
        filters.group_by = group_model.group_by
        key = group_model.group_by
        store = {
            group_key: list(labels)
            for group_key, labels in filters.collapsed_groups.items()
        }
        if key == GROUP_BY_NONE:
            labels: list[str] = []
        else:
            labels = list(group_model.saved_collapsed_labels)
        if labels:
            store[key] = labels
        else:
            store.pop(key, None)
        filters.collapsed_groups = store
        review_snapshot, vary_snapshot = filter_bar.chip_filters_for_snapshot()
        self._current_chips = (
            review_snapshot or proxy_model.review_only,
            vary_snapshot or proxy_model.vary_only,
        )
        self._schedule_view_state_save()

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
        """저장 DB의 표 선택 정리를 마친 세션이 기억한 선택 기준을 비우고 대기 중인 보기 상태는 기록

        - 기준이 남으면 같은 선택을 다시 바꿨다고 보고 지운 값을 되살리므로 함께 비움
        - 정리는 표 보기 위치만 지우므로 대기 중인 폴더 보기 필터와 칩 변경은 먼저 레코드에 기록
        """
        self._saved_selections_by_root.clear()
        self.cancel_selection_persist()
        self.flush_folder_view_state()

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
        - 영상 행 없이 그룹 머리글만 보이면 기억한 최근 포커스 파일명을 기록하고, 없으면 이전에 저장한 값을 유지
        """
        if self._view_override or report is None or not report.root_dir:
            return
        top = table_view.top_visible_row_key()
        _, current = capture_viewport_state(table_view)
        model = table_view.group_model
        has_video_row = any(
            not model.is_group_row(row) for row in range(model.rowCount())
        )
        payload: dict[str, object] = {}
        if top is not None:
            payload[VIEW_STATE_TOP_FILENAME_KEY] = top[0]
        if has_video_row:
            payload[VIEW_STATE_FOCUS_FILENAME_KEY] = current
        elif table_view.focused_video_filename:
            payload[VIEW_STATE_FOCUS_FILENAME_KEY] = table_view.focused_video_filename
        if payload:
            save_table_view_state(normalize_root_key(report.root_dir), payload)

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
        if filter_bar is not None:
            self.snapshot_folder_view_state(filter_bar, table_view.proxy_model, table_view)
        # - 활성 프리셋 배치에도 현재 배치를 남겨 다음 실행에서 그 프리셋을 고르면 같은 배치가 나오게 함
        #   프리셋 기본 배치 그대로면 저장 키를 두지 않아 초기화한 상태가 종료 때 되살아나지 않음
        layout_state = self.state.layout_for_storage()
        store_preset_layout(table_view, layout_state, layout_state.column_preset)
        # - 빈 표에서는 맨 위 행이 없으므로 이전에 저장한 위치를 유지
        if (top := table_view.top_visible_row_key()) is not None:
            self.state.record_table_top_position(*top)
        left, current = capture_viewport_state(table_view)
        model = table_view.group_model
        has_video_row = any(
            not model.is_group_row(row) for row in range(model.rowCount())
        )
        if not has_video_row:
            current = (
                table_view.focused_video_filename
                or self.state.ui.layout.table_current_filename
            )
        self.state.record_table_viewport(left, current)
        self.save_current_selection(report, table_view)
        self.save_current_view_state(report, table_view)
        self.persist()


__all__ = ["FILTER_PERSIST_DEBOUNCE_MS", "SessionPersistence"]

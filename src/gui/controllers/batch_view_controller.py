"""메인 표의 이번 인코딩 배치 임시 보기: 표시 범위, 이전 보기 스냅샷, 복원

- 배치 저장소의 원본 경로만 표시 범위로 걸고, 검색, 열 필터, 정렬, 열 프리셋은 그 범위 안에서 계속 쓸 수 있음
- 보기 전환 전의 프리셋, 열 배치, 필터, 정렬, 선택, 스크롤을 기억했다가 복원할 때 되돌림
- 임시 보기 동안의 변경은 메모리에만 두고, 세션 저장을 잠가 설정 쓰기와 앱 종료가 평소 보기를 덮지 않게 함
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QBoxLayout, QWidget

from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.messages import ColumnId
from src.core.settings.ui_state import ColumnFilterSnapshot
from src.core.workspace_paths import resolve_source_filepath
from src.gui.constants import PRESET_ENCODE
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.encode.batch_view_banner import BatchViewBanner
from src.gui.table.column_layout_state import (
    apply_column_layouts,
    capture_column_layouts,
    decode_column_layouts,
    encode_column_layouts,
)
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_grouping import filename_at_row
from src.gui.table.table_model import VideoTableModel
from src.gui.table.table_state_sync import (
    apply_saved_filters,
    apply_saved_sort,
    snapshot_column_filters,
    snapshot_sort_keys,
)
from src.gui.table.table_top_restore import preserve_scroll_positions
from src.gui.table.table_viewport_restore import capture_viewport_state
from src.gui.table.video_table_view import VideoTableView
from src.gui.widgets.filter_bar import FilterTuningBar
from src.gui.window_layout import TableDisplayCoordinator

# - 배치 상태별 개수를 잇는 구분자. 상태 이름과 개수만 나열함
SUMMARY_SEPARATOR: str = ", "
SUMMARY_ITEM_TEMPLATE: str = "{status} {count}"
# - 임시 보기의 첫 화면 정렬. 인코딩 상태 오름차순이라 문제 항목과 진행 중 행이 위에 오름
BATCH_SORT_COLUMN: str = ColumnId.ENCODE_STATE.value


class BatchViewHost(Protocol):
    """임시 보기가 읽는 메인 창의 공개 위젯. 창 배선은 메인 창이 맡고 이 모듈은 조회만 함"""

    table_view: VideoTableView
    table_model: VideoTableModel
    proxy_model: VideoSortFilterProxyModel
    filter_bar: FilterTuningBar
    table_display: TableDisplayCoordinator


@dataclass(frozen=True, slots=True)
class BatchViewSnapshot:
    """임시 보기로 들어가기 전의 평소 보기 상태"""

    layout: str
    search: str
    column_filters: dict[str, ColumnFilterSnapshot]
    sort_keys: list[tuple[str, bool]]
    selected: frozenset[str]
    current_video_filename: str
    top_key: tuple[str, int] | None
    left_scroll: int
    group_by: str
    review_chip: bool
    vary_chip: bool
    compact: bool
    focused_video_filename: str


def batch_summary_text(book: EncodeBatchBook) -> str:
    """배치 상태별 개수 문구. 0개인 상태는 빼고 요약 순서대로 나열"""
    counts = book.counts_by_status()
    return SUMMARY_SEPARATOR.join(
        SUMMARY_ITEM_TEMPLATE.format(status=status, count=count) for status, count in counts.items() if count
    )



class BatchViewCoordinator:
    """이번 배치 영상만 보는 임시 보기의 진입, 갱신, 복원을 맡는 조율자

    - 같은 임시 보기가 열려 있으면 스냅샷을 새로 만들지 않고 창만 앞으로 가져옴
    - 배치가 끝나도 임시 보기는 복원이나 작업 폴더 전환 전까지 그대로 둠
    """

    def __init__(
        self,
        window: QWidget,
        host: BatchViewHost,
        session: SessionCoordinator,
        refresh_counts: Callable[[], None],
    ) -> None:
        self._window = window
        self._host = host
        self._session = session
        self._refresh_counts = refresh_counts
        self._snapshot: BatchViewSnapshot | None = None
        self._book: EncodeBatchBook | None = None
        self._banner: BatchViewBanner | None = None
        # - 지금 표시 범위에 건 배치 경로. 같은 저장소에 새 배치가 들어오면 이 집합과 비교
        self._scope_paths: frozenset[str] | None = None
        host.table_model.root_changed.connect(self._on_root_changed)

    @property
    def is_active(self) -> bool:
        """임시 보기가 열려 있는지"""
        return self._snapshot is not None

    @property
    def snapshot(self) -> BatchViewSnapshot | None:
        """되돌릴 평소 보기 상태. 임시 보기가 닫혀 있으면 없음"""
        return self._snapshot

    def show(self, book: EncodeBatchBook) -> None:
        """이번 배치 영상만 남기는 임시 보기로 전환. 이미 열려 있으면 창만 앞으로 가져옴

        - 같은 저장소에 새 배치가 들어오면 표시 범위만 새 경로로 다시 맞추고 스냅샷은 그대로 둠
        - 지금 표에 배치 영상이 하나도 없으면(배치 중 작업 폴더가 바뀐 경우) 임시 보기로
          들어가지 않고 창만 앞으로 가져옴
        """
        if book.total() <= 0:
            return
        self._book = book
        paths = self._batch_paths(book)
        if not self._has_table_rows(paths):
            if self.is_active:
                self.restore()
            self._raise_window()
            return
        if self.is_active:
            self._apply_scope(paths)
            self._update_banner()
            self._raise_window()
            return
        # - 입력을 멈춘 직후 들어온 검색어가 평소 검색으로 저장되도록 잠금 전에 반영
        self._host.filter_bar.flush_pending()
        self._session.flush_folder_view_state()
        self._snapshot = self._capture()
        self._session.set_view_override(True)
        self._apply_scope(paths)
        self._clear_filters()
        self._host.table_display.apply_preset(PRESET_ENCODE)
        self._set_group_by("")
        apply_saved_sort(self._host.proxy_model, self._host.table_view.filter_header, [(BATCH_SORT_COLUMN, True)])
        self._host.table_view.top_restore.release()
        self._host.table_view.scrollToTop()
        banner = self._ensure_banner()
        banner.show()
        self._update_banner()
        self._refresh_counts()
        self._raise_window()
        banner.restore_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def restore(self) -> None:
        """임시 보기를 닫고 저장해 둔 평소 보기를 되돌림. 열린 임시 보기가 없으면 아무 것도 하지 않음"""
        saved = self._snapshot
        if saved is None:
            return
        self._snapshot = None
        self._book = None
        self._scope_paths = None
        self._hide_banner()
        # - 행이 다시 만들어지기 전에 기준 행을 예약해야 복원한 스크롤이 그 행에 남음
        if saved.top_key is not None:
            self._host.table_view.request_top_restore(*saved.top_key)
        self._host.proxy_model.set_path_scope(None)
        # - 복원하는 값은 평소 보기 그대로이므로 잠금은 마지막에 풀고, 라벨은 그 뒤에 맞춤
        self._restore_layout(saved)
        self._host.table_view.reset_table_sort()
        self._host.proxy_model.set_search_text(saved.search)
        self._host.filter_bar.sync_filter_state(
            search=saved.search,
            exception_tokens=self._host.filter_bar.get_exception_tokens(),
        )
        self._restore_chip_filters(saved)
        apply_saved_filters(self._host.proxy_model, saved.column_filters)
        apply_saved_sort(self._host.proxy_model, self._host.table_view.filter_header, saved.sort_keys)
        self._set_group_by(saved.group_by)
        # - 임시 보기 중 바꾼 좁게 보기는 저장되지 않았으므로 화면만 평소 값으로 되돌림
        self._host.table_display.set_compact(saved.compact)
        self._host.table_view.select_filenames(set(saved.selected))
        self._restore_current_video(saved.current_video_filename)
        self._apply_left_scroll(saved.left_scroll)
        self._host.table_view.set_focused_video_filename(saved.focused_video_filename)
        self._session.set_view_override(False)
        self._host.table_display.sync_preset()
        self._refresh_filter_controls()
        self._refresh_counts()
        self._host.table_view.setFocus(Qt.FocusReason.OtherFocusReason)

    def discard(self) -> None:
        """작업 폴더가 바뀔 때 스냅샷을 버리고 표시 범위와 막대만 걷음

        - 화면은 임시 보기 없이 작업 폴더만 바꾼 경우와 같게 맞추고, 폴더별 보기 상태 레코드는 건드리지 않음
        - 선택과 스크롤은 복원하지 않음
        """
        saved = self._snapshot
        if saved is None:
            return
        self._snapshot = None
        self._book = None
        self._scope_paths = None
        self._hide_banner()
        self._host.proxy_model.set_path_scope(None)
        self._restore_layout(saved)
        self._host.table_view.reset_table_sort()
        apply_saved_sort(self._host.proxy_model, self._host.table_view.filter_header, saved.sort_keys)
        self._set_group_by(saved.group_by)
        self._host.proxy_model.set_search_text(saved.search)
        self._host.filter_bar.sync_filter_state(
            search=saved.search,
            exception_tokens=self._host.filter_bar.get_exception_tokens(),
        )
        self._restore_chip_filters(saved)
        self._host.proxy_model.clear_all_column_filters()
        self._host.table_display.set_compact(saved.compact)
        # - 폴더 변경으로 버리는 경우 평소 보기 포커스도 임시 보기 값이 남지 않게 비움
        self._host.table_view.set_focused_video_filename("")
        self._session.set_view_override(False)
        self._host.table_display.sync_preset()
        self._refresh_filter_controls()
        self._refresh_counts()

    def update(self, book: EncodeBatchBook) -> None:
        """배치 상태가 바뀌면 막대의 상태별 개수를 다시 씀. 열린 임시 보기가 없으면 무시"""
        if not self.is_active:
            return
        self._book = book
        paths = self._batch_paths(book)
        if paths != self._scope_paths:
            if not self._has_table_rows(paths):
                self.restore()
                return
            self._apply_scope(paths)
        self._update_banner()

    def _capture(self) -> BatchViewSnapshot:
        """지금 화면의 열 배치, 필터, 정렬, 선택, 스크롤을 스냅샷으로 담음"""
        view = self._host.table_view
        left_scroll, current_video_filename = capture_viewport_state(view)
        filter_bar = self._host.filter_bar
        return BatchViewSnapshot(
            layout=encode_column_layouts(capture_column_layouts(view)),
            search=filter_bar.search_edit.text(),
            column_filters=snapshot_column_filters(self._host.proxy_model),
            sort_keys=snapshot_sort_keys(self._host.proxy_model),
            selected=frozenset(view.get_selected_filenames()),
            current_video_filename=current_video_filename,
            top_key=view.top_visible_row_key(),
            left_scroll=left_scroll,
            group_by=view.group_model.group_by,
            review_chip=filter_bar.review_filter_enabled,
            vary_chip=filter_bar.vary_filter_enabled,
            compact=filter_bar.is_compact(),
            focused_video_filename=view.focused_video_filename,
        )

    def _clear_filters(self) -> None:
        """첫 배치 보기에서는 검색어, 칩 필터, 열 필터를 모두 끔"""
        bar = self._host.filter_bar
        bar.search_edit.blockSignals(True)
        try:
            bar.search_edit.clear()
        finally:
            bar.search_edit.blockSignals(False)
        bar.clear_chip_filters()
        proxy = self._host.proxy_model
        proxy.reset_chip_filters()
        proxy.clear_all_column_filters()
        proxy.set_search_text("")

    def _batch_paths(self, book: EncodeBatchBook) -> frozenset[str]:
        """배치 저장소의 원본 경로 집합"""
        return frozenset(path for path, _state, _reason in book.items())

    def _has_table_rows(self, paths: frozenset[str]) -> bool:
        """배치 경로 가운데 지금 표 행에 있는 것이 하나라도 있는지

        - 작업 폴더가 바뀌어 표가 다른 폴더를 읽고 있으면 배치 영상은 모두 범위 밖이 됨
        """
        model = self._host.table_model
        root_dir = model.root_dir
        return any(
            resolve_source_filepath(root_dir, ev.video.filename) in paths
            for ev in model.evaluations
        )

    def _apply_scope(self, paths: frozenset[str]) -> None:
        """배치 경로 범위를 표에 걸고 지금 건 범위를 기억"""
        self._host.proxy_model.set_path_scope(paths)
        self._scope_paths = paths

    def _restore_chip_filters(self, saved: BatchViewSnapshot) -> None:
        """평소 칩 필터 상태를 필터 바와 프록시에 되돌림"""
        bar = self._host.filter_bar
        bar.set_chip_filters(review=saved.review_chip, vary=saved.vary_chip)
        self._host.proxy_model.set_chip_filters(
            review=bar.review_filter_enabled,
            vary=bar.vary_filter_enabled,
        )

    def _restore_layout(self, saved: BatchViewSnapshot) -> None:
        """저장한 열 순서, 표시, 폭을 표에 되돌림"""
        layouts = decode_column_layouts(saved.layout)
        if layouts is not None:
            apply_column_layouts(self._host.table_view, layouts, reset_sort=False)

    def _set_group_by(self, group_by: str) -> None:
        """행 묶기를 임시로 끄거나 되돌림. 저장 설정은 건드리지 않음

        - 묶기 키를 바꾸면 그룹 모델이 접힘을 버리므로 저장된 그 키의 접힌 그룹을 다시 적용
        """
        model = self._host.table_view.group_model
        grouping = self._host.table_display.row_grouping
        if model.group_by != group_by:
            model.set_group_by(group_by)
        if grouping is not None:
            grouping.restore_saved_collapsed()
            grouping.sync_options()

    def _restore_current_video(self, filename: str) -> None:
        """평소 보기의 현재 영상이 표에 보이면 그 행을 현재 행으로 되돌림"""
        if not filename:
            return
        view = self._host.table_view
        row = next(
            (
                row
                for row in range(view.group_model.rowCount())
                if filename_at_row(view, row) == filename
            ),
            None,
        )
        if row is None:
            return
        # - 현재 행 이동의 자동 스크롤이 복원한 맨 위 기준과 가로 위치를 덮어쓰지 않게 보존
        with preserve_scroll_positions(view, enabled=view.top_restore.active):
            view.set_current_row(row)

    def _apply_left_scroll(self, left: int) -> None:
        bar = self._host.table_view.horizontalScrollBar()
        if bar is not None:
            bar.setValue(min(max(left, 0), bar.maximum()))

    def _refresh_filter_controls(self) -> None:
        """필터 바의 활성 필터 개수 표시를 지금 프록시 상태에 맞춤"""
        proxy = self._host.proxy_model
        self._host.filter_bar.set_any_filter_active(proxy.is_any_filter_active())
        self._host.filter_bar.set_active_column_filter_count(proxy.active_column_filter_count())

    def _ensure_banner(self) -> BatchViewBanner:
        """표 바로 위에 막대를 한 번만 만들어 끼움. 접이식 상단 영역과 필터 바 바깥에 둠"""
        if self._banner is None:
            banner = BatchViewBanner(self._window)
            banner.restore_requested.connect(self.restore)
            # - 표가 들어 있는 중앙 레이아웃에서 표 바로 앞에 끼워 접이식 상단 영역과 필터 바 바깥에 둠
            parent = self._host.table_view.parentWidget()
            layout = None if parent is None else parent.layout()
            if isinstance(layout, QBoxLayout):
                layout.insertWidget(layout.indexOf(self._host.table_view), banner)
            self._banner = banner
        return self._banner

    def _hide_banner(self) -> None:
        if self._banner is not None:
            self._banner.hide()

    def _update_banner(self) -> None:
        book = self._book
        if self._banner is not None and book is not None:
            self._banner.set_summary(book.total(), batch_summary_text(book))

    def _raise_window(self) -> None:
        self._window.raise_()
        self._window.activateWindow()

    def _on_root_changed(self) -> None:
        """작업 폴더가 바뀌면 임시 보기를 걷고 새 폴더를 평소 경로로 읽게 함"""
        if self.is_active:
            self.discard()


__all__ = [
    "BATCH_SORT_COLUMN",
    "BatchViewCoordinator",
    "BatchViewHost",
    "BatchViewSnapshot",
    "batch_summary_text",
]


"""비디오 평가 테이블 뷰, 열 폭 관리 및 컨텍스트 메뉴 위젯 모듈"""

from collections.abc import Callable, Iterable
from typing import ClassVar

from PyQt6.QtCore import (
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QPoint,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QKeyEvent,
    QMouseEvent,
    QResizeEvent,
    QShowEvent,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QTableView,
    QWidget,
)

from src.core.models import VideoEvaluation
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.gui.table.column_filter_popover import ColumnFilterPopover
from src.gui.table.column_filters import ColumnDataType
from src.gui.table.column_sizing import (
    DEFAULT_COL_ORDER as _DEFAULT_COL_ORDER,
)
from src.gui.table.column_sizing import (
    DEFAULT_HIDDEN_COLS as _DEFAULT_HIDDEN_COLS,
)
from src.gui.table.column_sizing import (
    MIN_COL_WIDTHS as _MIN_COL_WIDTHS,
)
from src.gui.table.filter_header_view import FilterHeaderView
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.reanalysis_blur_delegate import install_table_delegates
from src.gui.table.table_actions import (
    EvaluationPathLookup,
    confirm_bulk_play,
    copy_lines_to_clipboard,
    count_missing_video_files,
    existing_video_paths,
    launch_video_file,
    missing_notice,
    reveal_video_file,
    row_file_state,
    split_exception_stems,
)
from src.gui.table.table_column_widths import TableColumnWidthController
from src.gui.table.table_context_menu import (
    show_header_context_menu,
    show_row_context_menu,
)
from src.gui.table.table_drag import TableDragController
from src.gui.table.table_empty_overlay import TableEmptyOverlay
from src.gui.table.table_grouping import (
    GroupHeaderDelegate,
    cursor_index,
    filename_at_row,
    handle_group_click,
    install_group_proxy,
    move_current_video_row,
    top_row_key,
)
from src.gui.table.table_model import VideoTableModel
from src.gui.table.table_overlay_layout import TableOverlays
from src.gui.table.table_search_highlight import (
    SEARCH_QUERY_ATTRIBUTE,
    SearchHighlightDelegate,
)
from src.gui.table.table_selection_keeper import (
    PendingSelectionRestore,
    SelectionHistory,
    SelectionKeeper,
)
from src.gui.table.table_top_restore import TableTopRestoreController
from src.gui.widgets.edge_fade_overlay import HorizontalEdgeFadeOverlay

_DEFAULT_ROW_HEIGHT: int = 34
_MIN_COLUMN_WIDTH: int = 36
_H_SCROLL_SINGLE_STEP_PX: int = 20


class VideoTableView(QTableView):
    """비디오 평가 목록 표시용 테이블 뷰 위젯

    열 너비 설정, 뱃지 델리게이트, 다중 선택, Empty State 안내 및 컨텍스트 메뉴 제공
    """

    exception_keyword_added = pyqtSignal(str)
    exception_keywords_added = pyqtSignal(list)
    exception_keywords_removed = pyqtSignal(list)
    # - (대상 영상 목록, 직접 지정 값 또는 None(자동))
    manual_target_requested = pyqtSignal(list, object)
    selection_changed = pyqtSignal(int)
    current_video_changed = pyqtSignal()
    analyze_fast_requested = pyqtSignal()
    analyze_full_requested = pyqtSignal()
    analyze_mode_changed = pyqtSignal(str)
    reset_filters_requested = pyqtSignal()
    external_drag_finished = pyqtSignal(list)
    file_notice = pyqtSignal(str)
    selection_history_changed = pyqtSignal(bool, bool)

    BULK_PLAY_CONFIRM_THRESHOLD: ClassVar[int] = 10
    MAX_SELECTION_HISTORY: ClassVar[int] = 20

    # 열 최소 폭과 기본 열 순서, 숨김 열은 column_sizing 모듈의 정책 데이터를 참조
    MIN_COL_WIDTHS: ClassVar[dict[int, int]] = _MIN_COL_WIDTHS
    DEFAULT_COL_ORDER: ClassVar[tuple[int, ...]] = _DEFAULT_COL_ORDER
    DEFAULT_HIDDEN_COLS: ClassVar[frozenset[int]] = _DEFAULT_HIDDEN_COLS

    def __init__(
        self,
        root_dir_provider: Callable[[], str] | None = None,
        exceptions_provider: Callable[[], list[str]] | None = None,
        can_start_drag_provider: Callable[[], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._root_dir_provider = root_dir_provider
        self._exceptions_provider = exceptions_provider
        self._drag = TableDragController(self, can_start_drag_provider, self.start_external_drag)
        self._selection_history = SelectionHistory(self.MAX_SELECTION_HISTORY)
        self._pending_restore = PendingSelectionRestore(self)
        # - 기본 Return 재생은 이 위젯이 직접 처리하고, 다른 키로 바뀌면 QAction 단축키가 맡음
        self._play_shortcut: str = DEFAULT_SHORTCUTS["classify.play_selected"]
        # - 경로로 평가 결과를 찾는 조회기. 표 목록이나 작업 폴더가 바뀌면 색인을 다시 만듦
        self._path_lookup = EvaluationPathLookup()
        # - setModel, setHorizontalHeader가 생성 중 updateGeometries를 부를 수 있어
        #   오버레이는 그 전에 None으로 두고 준비 뒤에 실제 객체로 교체
        self._overlays: TableOverlays | None = None
        self._active_popover: ColumnFilterPopover | None = None
        # - 모든 그룹이 접혀 영상 행이 안 보여도 현재 폴더의 최근 포커스 파일명을 저장에 넘김
        self._focused_video_filename: str = ""

        self.table_model = VideoTableModel(self)
        self.proxy_model = VideoSortFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.table_model)
        self.group_model = install_group_proxy(self)
        # - 시작 위치 복원은 행이 다시 만들어질 때마다 기준 영상을 다시 찾아 붙잡아야 하므로
        #   그룹 프록시의 reset 연결(그룹 머리글 병합) 뒤에 컨트롤러를 만들어 슬롯 순서를 지킴
        self.top_restore = TableTopRestoreController(self)

        self._configure_view()
        self.name_delegate = GroupHeaderDelegate(self)
        self.setItemDelegateForColumn(VideoTableModel.COL_NAME, self.name_delegate)
        # - 사용자 지정 델리게이트가 없는 열도 검색 강조를 그리도록 기본 델리게이트를 둠
        self.setItemDelegate(SearchHighlightDelegate(self))
        self.badge_delegate, self.icon_text_delegate, self._hover_tracker = install_table_delegates(self)

        self.filter_header = self._build_header()
        self._column_widths = self._build_column_widths()
        self._connect_signals()
        self.reset_columns()
        self.reset_table_sort()

        sel_model = self.selectionModel()
        if sel_model is not None:
            sel_model.selectionChanged.connect(self._on_selection_changed)
        # - 뷰의 reset 처리 뒤에 복원하도록 선택 모델 연결 다음에 만듦
        self._selection_keeper = SelectionKeeper(self)

        self._overlays = self._build_overlays()
        self.update_empty_state(total_count=0, visible_count=0)

    def _configure_view(self) -> None:
        """행 선택, 그리드, 스크롤 단위 같은 표 뷰 기본 동작 설정과 클릭 신호 연결"""
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.setShowGrid(True)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._apply_horizontal_scroll_step()
        vheader = self.verticalHeader()
        if vheader is not None:
            vheader.setVisible(False)
            vheader.setDefaultSectionSize(_DEFAULT_ROW_HEIGHT)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)
        self.doubleClicked.connect(self._on_double_clicked)

    def _build_header(self) -> FilterHeaderView:
        """필터 헤더를 표에 설치하고 반환"""
        filter_header = FilterHeaderView(Qt.Orientation.Horizontal, self)
        self.setHorizontalHeader(filter_header)
        # 커스텀 수평 헤더 교체 이후 정렬을 활성화해야 sectionsClickable()이 적용됨
        self.setSortingEnabled(True)
        filter_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        filter_header.setSectionsMovable(True)
        filter_header.setStretchLastSection(False)
        filter_header.setMinimumSectionSize(_MIN_COLUMN_WIDTH)
        filter_header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        filter_header.customContextMenuRequested.connect(self._on_header_context_menu)
        return filter_header

    def _build_column_widths(self) -> TableColumnWidthController:
        """설치된 헤더에 붙는 열 폭 컨트롤러를 만들어 반환

        - 열 폭 상태와 재계산 타이머는 reset_columns()보다 먼저 만들어야 함
        """
        return TableColumnWidthController(self, self)

    def _connect_signals(self) -> None:
        """뷰, 헤더, 모델, 프록시 신호를 슬롯에 연결"""
        self.filter_header.filter_clicked.connect(self.open_column_filter_popover)
        self.filter_header.sectionClicked.connect(self._on_header_section_clicked)
        self.filter_header.sortIndicatorChanged.connect(
            self._on_sort_indicator_changed
        )
        self.table_model.config_changed.connect(self._on_config_changed)
        self.table_model.root_changed.connect(self._clear_focused_video_filename)
        # - 여백 확인 필요 칩이 켜져 있으면 표시 집합이 바뀔 때마다 다시 거름
        self.table_model.review_flags_changed.connect(self.proxy_model.refilter)
        # - 시작 직후에는 행이 없다가 분석 결과가 들어오므로 행이 생긴 뒤에 맨 위 복원을 적용
        self.proxy_model.modelReset.connect(self._pending_restore.apply)
        self.proxy_model.layoutChanged.connect(self._pending_restore.apply)
        self.proxy_model.column_filters_changed.connect(
            self._sync_column_filter_indicators
        )
        # - 검색어가 바뀌면 셀 강조가 같은 값을 쓰도록 뷰 속성으로 옮기고 다시 그림
        setattr(self, SEARCH_QUERY_ATTRIBUTE, "")
        self.proxy_model.search_text_changed.connect(self._on_search_text_changed)

    def _build_overlays(self) -> TableOverlays:
        """빈 상태 안내와 가장자리 페이드 오버레이를 만들어 반환"""
        overlays = TableOverlays(self, self.filter_header.viewport())
        overlays.viewport_resized.connect(self.fit_name_column_to_contents)
        empty = overlays.empty
        empty.analyze_fast_requested.connect(self.analyze_fast_requested.emit)
        empty.analyze_full_requested.connect(self.analyze_full_requested.emit)
        empty.analyze_mode_changed.connect(self.analyze_mode_changed.emit)
        empty.reset_filters_requested.connect(self.reset_filters_requested.emit)
        return overlays

    def _require_overlays(self) -> TableOverlays:
        """생성된 표 오버레이 반환, 생성 전이면 AttributeError"""
        if self._overlays is None:
            raise AttributeError("_overlays")
        return self._overlays

    @property
    def empty_overlay(self) -> TableEmptyOverlay:
        """빈 상태 오버레이"""
        return self._require_overlays().empty

    @property
    def vp_fade_overlay(self) -> HorizontalEdgeFadeOverlay | None:
        """뷰포트 가로 끝 페이드 오버레이"""
        return self._require_overlays().vp_fade

    @property
    def header_fade_overlay(self) -> HorizontalEdgeFadeOverlay | None:
        """헤더 뷰포트 가로 끝 페이드 오버레이"""
        return self._require_overlays().header_fade

    def update_empty_state(self, total_count: int, visible_count: int) -> None:
        """전체, 가시 행 수에 맞춰 빈 데이터 또는 필터 결과 없음 오버레이 전환"""
        self._require_overlays().update_empty_state(total_count, visible_count)

    def _sync_empty_overlay_geometry(self) -> None:
        if self._overlays is not None:
            self._overlays.sync_geometry()

    def set_empty_analyze_mode(self, mode: str) -> None:
        """빈 데이터 안내 스플릿 버튼의 스캔 모드를 동기화"""
        self.empty_overlay.set_analyze_mode(mode)

    def set_empty_action_enabled(self, enabled: bool) -> None:
        """빈 상태 오버레이 내 유도 액션 버튼 활성화 여부 설정"""
        self.empty_overlay.set_actions_enabled(enabled)

    def showEvent(self, event: QShowEvent | None) -> None:
        """최초 표시 시 뷰포트 실제 크기에 맞춰 빈 상태 오버레이 영역을 동기화"""
        super().showEvent(event)
        self._sync_empty_overlay_geometry()

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        """뷰포트 크기 변경 시 빈 상태 오버레이와 이름 열 여백 채우기 너비 동기화"""
        super().resizeEvent(event)
        self._sync_empty_overlay_geometry()
        self.fit_name_column_to_contents()

    def column_width_for_state(self, col_idx: int) -> int:
        """저장, 복원에 쓸 열 폭, 숨긴 열은 숨기기 전에 기억한 0 초과 폭"""
        return self._column_widths.column_width_for_state(col_idx)

    def restore_column_width(self, col_idx: int, width: int) -> None:
        """저장된 0 초과 열 폭을 적용하고, 숨긴 열은 다시 펼 때 쓸 폭으로 기억"""
        self._column_widths.restore_column_width(col_idx, width)

    def setColumnHidden(self, col_idx: int, hidden: bool) -> None:
        """열 숨김 전환 시 숨기기 전 폭을 기억하고 다시 펼 때 복원(Qt는 숨긴 열 폭을 0으로 보고함)"""
        was_hidden, remembered = self._column_widths.before_column_hidden_change(col_idx, hidden)
        super().setColumnHidden(col_idx, hidden)
        self._column_widths.after_column_hidden_change(col_idx, hidden, was_hidden, remembered)

    def _on_config_changed(self) -> None:
        """설정 변경 뒤 보이는 행만 다시 그리도록 전체 뷰를 갱신(전 행 dataChanged 대체)"""
        self.update()
        vp = self.viewport()
        if vp is not None:
            vp.update()

    def keep_restored_column_widths(self) -> None:
        """저장된 헤더 상태로 복원한 열 폭을 사용자 조절 폭으로 간주해 데이터 로드 시 보존"""
        self._column_widths.keep_restored_column_widths()

    def fit_name_column_to_contents(self, *, force: bool = False) -> int:
        """파일명 길이와 창 뷰포트 남는 너비에 맞춰 이름 열 너비를 자동 조정"""
        return self._column_widths.fit_name_column_to_contents(force=force)

    def reset_columns(self) -> None:
        """열 순서, 표시 여부를 기본값으로 되돌리고 열 폭을 내용 기준으로 재설정"""
        self._column_widths.reset_columns()

    def has_user_resized_columns(self) -> bool:
        """사용자가 직접 조절했거나 저장값을 복원한 열이 있는지(이름 열 포함)"""
        return self._column_widths.has_user_resized_columns()

    def clear_user_resize_flags(self) -> None:
        """사용자 조절 표시를 모두 지움(열 폭 자체는 그대로 둠)"""
        self._column_widths.clear_user_resize_flags()

    def sync_name_column_user_resize_from_current(self) -> None:
        """저장된 헤더 상태 복원 직후 이름 열의 창 너비 자동 채움 상태를 복구"""
        self._column_widths.sync_name_column_user_resize_from_current()

    def reset_table_sort(self) -> None:
        """정렬 화살표와 다중 정렬 스택을 초기화해 기본(파일명 자연 정렬) 순서로 복원"""
        self.filter_header.setSortIndicatorShown(False)
        self.filter_header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.proxy_model.sort(-1)

    def _on_header_section_clicked(self, col: int) -> None:
        # 정렬 화살표가 꺼진 초기 상태에서는 첫 클릭을 오름차순으로 활성화해 엑셀식 2단 토글 진입
        if col >= 0 and not self.filter_header.isSortIndicatorShown():
            self.filter_header.setSortIndicatorShown(True)
            self.filter_header.setSortIndicator(col, Qt.SortOrder.AscendingOrder)

    def _on_sort_indicator_changed(self, col: int, _order: Qt.SortOrder) -> None:
        if col >= 0 and not self.filter_header.isSortIndicatorShown():
            self.filter_header.setSortIndicatorShown(True)

    def _on_search_text_changed(self, query: str) -> None:
        """검색어를 뷰 속성에 옮기고 표 전체를 다시 그려 셀 강조를 맞춤"""
        setattr(self, SEARCH_QUERY_ATTRIBUTE, query)
        viewport = self.viewport()
        if viewport is not None:
            viewport.update()

    def _sync_column_filter_indicators(self) -> None:
        active = set(self.proxy_model.get_active_column_filters())
        self.filter_header.set_active_filter_columns(active)
        self.table_model.set_filter_summaries(
            self.proxy_model.get_column_filter_summaries()
        )

    def open_column_filter_popover(
        self, col: int, anchor_global: QPoint | None = None
    ) -> ColumnFilterPopover | None:
        """지정 열의 데이터 타입에 맞는 동적 필터 팝오버를 열어 표시"""
        if not (0 <= col < len(VideoTableModel.HEADERS)):
            return None
        # - 이전 팝오버는 닫고 지워 열 때마다 표 뷰 아래 자식이 쌓이지 않게 함(최대 한 개 유지)
        if self._active_popover is not None:
            self._active_popover.close()
            self._active_popover.deleteLater()
            self._active_popover = None

        spec = VideoTableModel.get_column_spec(col)
        is_cat = spec.data_type in (ColumnDataType.ENUM, ColumnDataType.CATEGORY)
        is_num = spec.data_type is ColumnDataType.NUMBER
        popover = ColumnFilterPopover(
            col=col,
            title=VideoTableModel.MENU_HEADERS[col],
            spec=spec,
            current_rule=self.proxy_model.get_column_filter(col),
            value_counts=self.table_model.collect_column_value_counts(col) if is_cat else [],
            special_value_counts=(
                self.table_model.collect_column_special_value_counts(col) if is_cat else []
            ),
            numeric_bounds=(
                self.table_model.collect_numeric_bounds(col)
                if is_num
                else (None, None, 0)
            ),
            number_bucket_counts=(
                self.table_model.collect_numeric_bucket_counts(col) if is_num else []
            ),
            toggle_rect_global=self.filter_header.filter_button_global_rect(col),
            parent=self,
        )
        popover.filter_changed.connect(self.proxy_model.set_column_filter)
        self._active_popover = popover
        popover.popup_at_section(self.filter_header, col, anchor_global)
        return popover

    def _on_header_context_menu(self, pos: QPoint) -> None:
        show_header_context_menu(self, pos)

    def _selected_proxy_rows(self) -> list[int]:
        """선택 영역의 표시 행 번호를 오름차순으로 반환, 그룹 머리글 행은 제외

        - 행 선택 모드에서는 선택 범위의 행 번호가 selectedRows와 같으며, 열 수만큼 인덱스를 만들지 않음
        """
        sel_model = self.selectionModel()
        if sel_model is None:
            return []
        rows: set[int] = set()
        for selection_range in sel_model.selection():
            rows.update(range(selection_range.top(), selection_range.bottom() + 1))
        return sorted(row for row in rows if not self.group_model.is_group_row(row))

    def get_selected_evaluations(self) -> list[VideoEvaluation]:
        """현재 선택된 모든 행의 VideoEvaluation 객체 목록 반환"""
        result: list[VideoEvaluation] = []
        for row in self._selected_proxy_rows():
            ev = self.get_evaluation_at(self.group_model.index(row, 0))
            if ev is not None:
                result.append(ev)
        return result

    def _on_selection_changed(self, _selected: QItemSelection, _deselected: QItemSelection) -> None:
        if not self._selection_history.is_syncing and self._selection_history.record(
            self.get_selected_filenames()
        ):
            self._emit_selection_history_state()
        self.selection_changed.emit(len(self._selected_proxy_rows()))

    def currentChanged(self, current: QModelIndex, previous: QModelIndex) -> None:
        """포커스 행이 클릭, 방향키, 프로그램 호출로 바뀌면 미리 보기 같은 구독자에게 알림

        - 실제 영상 행이 포커스를 받으면 그룹 접힘과 무관하게 최근 포커스 파일명으로 기억
        - 선택 동기화 보호 중에는 행 집합이 일부만 채워진 순간이라 미리 보기를 옮기지 않음
        """
        super().currentChanged(current, previous)
        if (
            current.isValid()
            and previous.isValid()
            and not self._selection_history.is_syncing
        ):
            self.remember_focused_video_row(current.row())
        if self._selection_history.is_syncing:
            return
        self.current_video_changed.emit()

    @property
    def focused_video_filename(self) -> str:
        """현재 폴더에서 마지막으로 실제 영상 행이 포커스를 받은 파일명, 없으면 빈 문자열"""
        return self._focused_video_filename

    def remember_focused_video_row(self, row: int) -> None:
        """표시 행이 실제 영상 행이면 최근 포커스 파일명으로 기억"""
        filename = filename_at_row(self, row)
        if filename:
            self._focused_video_filename = filename

    def set_focused_video_filename(self, filename: str) -> None:
        """최근 포커스 파일명을 지정한 값으로 되돌리거나 비움"""
        self._focused_video_filename = filename

    def _clear_focused_video_filename(self) -> None:
        """작업 폴더나 데이터 출처가 바뀌면 이전 폴더의 포커스 기억을 놓음"""
        self.set_focused_video_filename("")

    def get_evaluation_at(self, proxy_index: QModelIndex) -> VideoEvaluation | None:
        """표시 인덱스에 해당하는 원본 VideoEvaluation 객체 반환, 그룹 머리글 행이면 None"""
        if not proxy_index.isValid():
            return None
        src_idx = self.proxy_model.mapToSource(self.group_model.mapToSource(proxy_index))
        return self.table_model.data(src_idx, VideoTableModel.EVAL_ROLE)

    def _resolve_root_dir(self) -> str:
        return self._root_dir_provider() if self._root_dir_provider else ""

    def _resolve_target_evals(self, evals: list[VideoEvaluation] | None) -> list[VideoEvaluation]:
        return evals if evals is not None else self.get_selected_evaluations()

    def _resolve_root_and_targets(self, evals: list[VideoEvaluation] | None) -> tuple[str, list[VideoEvaluation]]:
        root_dir = self._resolve_root_dir()
        return (root_dir, self._resolve_target_evals(evals)) if root_dir else ("", [])

    def _split_exception_stems(self, evals: list[VideoEvaluation]) -> tuple[list[str], list[str]]:
        tokens = self._exceptions_provider() if self._exceptions_provider else []
        return split_exception_stems(evals, tokens)

    def play_selected(self, evals: list[VideoEvaluation] | None = None) -> int:
        """선택된 영상 파일들을 기본 플레이어로 일괄 실행하고 실행 건수 반환(대량은 확인 후)"""
        root_dir, target = self._resolve_root_and_targets(evals)
        if not root_dir or not confirm_bulk_play(self, len(target), self.BULK_PLAY_CONFIRM_THRESHOLD):
            return 0
        self._notify_missing(root_dir, target)
        return sum(1 for ev in target if launch_video_file(root_dir, ev))

    def _notify_missing(self, root_dir: str, evals: list[VideoEvaluation]) -> bool:
        """대상 중 영상 파일이 없는 항목이 있으면 안내를 내보내고 안내 여부를 반환"""
        notice = missing_notice(count_missing_video_files(root_dir, evals), len(evals))
        if notice is not None:
            self.file_notice.emit(notice)
        return notice is not None

    def notify_missing_selected(self) -> bool:
        """선택 항목이 모두 영상 파일이 없으면 안내를 내보내고 안내 여부를 반환"""
        return self._notify_missing(self._resolve_root_dir(), self.get_selected_evaluations())

    def notify_current_missing(self) -> None:
        """포커스 행의 영상 파일이 없으면 안내"""
        ev = self.get_evaluation_at(self.currentIndex())
        if ev is not None:
            self._notify_missing(self._resolve_root_dir(), [ev])

    def video_path_at_row(self, row: int) -> str | None:
        """표시 순서의 행 번호에 해당하는 영상 파일 절대 경로, 행이 없거나 파일이 없으면 None"""
        if row < 0 or row >= self.group_model.rowCount():
            return None
        ev = self.get_evaluation_at(self.group_model.index(row, 0))
        root_dir = self._resolve_root_dir()
        if ev is None or not root_dir:
            return None
        return row_file_state(root_dir, ev)[1]

    def topmost_selected_video_row(self) -> int | None:
        """선택된 행 중 가장 위에 있고 영상 파일이 있는 행 번호, 없으면 None"""
        for row in self._selected_proxy_rows():
            if self.video_path_at_row(row) is not None:
                return row
        return None

    def current_video_path(self) -> str | None:
        """현재 포커스 행의 영상 파일 경로, 없으면 None"""
        return self.video_path_at_row(self.currentIndex().row())

    def evaluation_at_path(self, path: str) -> VideoEvaluation | None:
        """절대 경로가 가리키는 영상의 평가 결과, 목록과 작업 폴더가 같으면 만든 색인을 재사용"""
        return self._path_lookup.find(self._resolve_root_dir(), self.table_model.evaluations, path)

    def set_current_row(self, row: int) -> None:
        """선택 범위는 그대로 두고 포커스 행만 옮김"""
        sel_model = self.selectionModel()
        if sel_model is not None and 0 <= row < self.group_model.rowCount():
            sel_model.setCurrentIndex(self.group_model.index(row, 0), QItemSelectionModel.SelectionFlag.NoUpdate)
            self.remember_focused_video_row(row)

    def move_current_row(self, step: int) -> None:
        """포커스 행을 step만큼 옮기고 그 행 하나만 선택, 파일이 없는 행은 건너뜀"""
        move_current_video_row(self, step)

    def moveCursor(self, cursor_action: QAbstractItemView.CursorAction, modifiers: Qt.KeyboardModifier) -> QModelIndex:
        """키보드 이동 결과가 그룹 머리글 행이면 같은 방향의 영상 행으로 넘김"""
        return cursor_index(self, super().moveCursor(cursor_action, modifiers), cursor_action.value)

    def reveal_selected(self, target: VideoEvaluation | None = None) -> bool:
        """선택된 첫 번째 영상(또는 지정 항목)의 위치를 탐색기에서 열어 표시"""
        root_dir = self._resolve_root_dir()
        if not root_dir:
            return False
        if target is None:
            selected = self.get_selected_evaluations()
            if not selected:
                return False
            target = selected[0]
        revealed = reveal_video_file(root_dir, target)
        if not revealed:
            self._notify_missing(root_dir, [target])
        return revealed

    def copy_selected_names(self, evals: list[VideoEvaluation] | None = None) -> int:
        """선택된 영상들의 파일명을 줄바꿈 구분으로 클립보드에 복사"""
        target = self._resolve_target_evals(evals)
        return copy_lines_to_clipboard([e.video.filename for e in target])

    def copy_selected_paths(self, evals: list[VideoEvaluation] | None = None) -> int:
        """선택된 영상들의 전체 절대 경로를 줄바꿈 구분으로 클립보드에 복사"""
        root_dir, target = self._resolve_root_and_targets(evals)
        if not root_dir:
            return 0
        self._notify_missing(root_dir, target)
        return copy_lines_to_clipboard(existing_video_paths(root_dir, target))

    def add_selected_to_exceptions(
        self, evals: list[VideoEvaluation] | None = None
    ) -> int:
        """선택된 영상 중 미등록 파일명 줄기를 예외 규칙 추가 시그널로 전달"""
        to_add, _ = self._split_exception_stems(self._resolve_target_evals(evals))
        if not to_add:
            return 0
        if len(to_add) == 1:
            self.exception_keyword_added.emit(to_add[0])
        else:
            self.exception_keywords_added.emit(to_add)
        return len(to_add)

    def remove_selected_from_exceptions(
        self, evals: list[VideoEvaluation] | None = None
    ) -> int:
        """선택된 영상 중 이미 등록된 파일명 줄기를 예외 규칙 제거 시그널로 전달"""
        _, to_remove = self._split_exception_stems(self._resolve_target_evals(evals))
        if not to_remove:
            return 0
        self.exception_keywords_removed.emit(to_remove)
        return len(to_remove)

    def get_selected_filenames(self) -> set[str]:
        """현재 선택된 행들의 파일명 집합 반환"""
        return {ev.video.filename for ev in self.get_selected_evaluations()}

    @property
    def can_restore_selection(self) -> bool:
        """복원 가능한 직전 다중 선택 기록이 있는지 반환"""
        return self._selection_history.can_restore

    @property
    def can_redo_selection(self) -> bool:
        """되돌릴 수 있는 선택 복원 다시 실행 기록이 있는지 반환"""
        return self._selection_history.can_redo

    def _emit_selection_history_state(self) -> None:
        self.selection_history_changed.emit(
            self._selection_history.can_restore, self._selection_history.can_redo
        )

    def set_selection_sync_guard(self, active: bool) -> None:
        """재평가, 선택 복원 같은 내부 선택 동기화 동안 선택 히스토리가 오염되지 않게 보호"""
        if active:
            self._selection_history.begin_sync()
            return
        if self._selection_history.end_sync(self.get_selected_filenames()):
            self.selection_changed.emit(len(self._selected_proxy_rows()))

    def is_selection_syncing(self) -> bool:
        """내부 선택 동기화 보호가 걸려 있는지"""
        return self._selection_history.is_syncing

    def clear_selection_history(self) -> None:
        """작업 폴더 전환 등 기존 선택 문맥이 끊길 때 선택 복원 스택을 비움"""
        had_history = self._selection_history.clear(self.get_selected_filenames())
        # - 폴더가 바뀌면 이전 폴더의 맨 위 위치 기준도 의미가 없으므로 함께 놓음
        self.top_restore.release()
        if had_history:
            self._emit_selection_history_state()

    def request_selection_restore(self, filenames: Iterable[str]) -> None:
        """다음에 행이 채워질 때 저장해 둔 선택 파일명 집합을 복원하도록 예약"""
        self._pending_restore.request(filenames)

    def take_pending_selection(self) -> set[str] | None:
        """예약된 시작, 폴더 전환 선택 복원 목록을 꺼내 반환하고 비움"""
        return self._pending_restore.take()

    def has_pending_selection(self) -> bool:
        """예약된 시작, 폴더 전환 선택 복원이 남아 있는지"""
        return self._pending_restore.has_pending()

    def select_filenames(self, filenames: set[str]) -> None:
        """파일명이 일치하는 행만 선택 상태로 복원(재평가로 모델이 초기화된 뒤 선택 유지용)"""
        self._selection_keeper.select_filenames(filenames)

    def _step_selection_history(self, *, forward: bool) -> int | None:
        available = {
            ev.video.filename
            for row in range(self.group_model.rowCount())
            if (ev := self.get_evaluation_at(self.group_model.index(row, 0))) is not None
        }
        target = self._selection_history.step(
            self.get_selected_filenames(), available, forward=forward
        )
        if target is not None:
            self.select_filenames(target)
        self._emit_selection_history_state()
        return None if target is None else len(target)

    def restore_previous_selection(self) -> int:
        """실수로 해제되거나 바뀐 직전 다중 선택을 복원하고 복원된 행 수를 반환"""
        return restored if (restored := self._step_selection_history(forward=False)) is not None else 0

    def redo_selection_restore(self) -> int | None:
        """복원했던 이전 선택을 취소해 직전 선택으로 되돌리고 선택된 행 수를 반환(없으면 None)"""
        return self._step_selection_history(forward=True)

    def top_visible_row_key(self) -> tuple[str, int] | None:
        """뷰포트 맨 위 영상 행의 (파일명, 행 번호), 복원 기준이 살아 있으면 기준 영상의 현재 행 반환"""
        return anchored if (anchored := self.top_restore.current_key()) is not None else top_row_key(self)

    def request_top_restore(self, filename: str, row: int) -> None:
        """다음 행 재구성 때 filename을 맨 위에 놓도록 예약하고, 이후 재구성도 같은 영상을 붙잡게 함"""
        self.top_restore.request(filename, row)

    def set_manual_target_for(self, evals: list[VideoEvaluation] | None = None, value: str | None = None) -> int:
        """대상 영상의 출력 해상도 직접 지정 변경을 시그널로 전달하고 대상 수 반환"""
        target = self._resolve_target_evals(evals)
        if not target:
            return 0
        self.manual_target_requested.emit(target, value)
        return len(target)

    def _apply_horizontal_scroll_step(self) -> None:
        hbar = self.horizontalScrollBar()
        if hbar is not None:
            hbar.setSingleStep(_H_SCROLL_SINGLE_STEP_PX)

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        """가로, 세로 스크롤 시 뷰포트 이동분을 상쇄해 빈 상태 오버레이를 중앙 영역에 고정"""
        super().scrollContentsBy(dx, dy)
        if self._overlays is not None:
            self._overlays.sync_on_scroll()

    def updateGeometries(self) -> None:
        """테이블 지오메트리 재계산 후 미세 픽셀 스크롤 단위와 빈 상태 오버레이 위치를 동기화"""
        super().updateGeometries()
        self._apply_horizontal_scroll_step()
        self._sync_empty_overlay_geometry()

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        """트랙패드 가로 픽셀 델타는 1:1 픽셀 이동으로, 일반 휠은 미세 스텝 픽셀 스크롤로 처리"""
        if event is None:
            return
        self.top_restore.note_user_scroll()
        px = event.pixelDelta()
        if px.x() != 0 and abs(px.x()) > abs(px.y()):
            hbar = self.horizontalScrollBar()
            if hbar is not None and hbar.maximum() > hbar.minimum():
                hbar.setValue(hbar.value() - px.x())
                event.accept()
                return
        super().wheelEvent(event)

    def start_external_drag(self) -> list[str]:
        """선택된 영상들의 실존 파일 경로로 외부 드래그를 시작하고 전달한 경로 목록 반환"""
        if not self._drag.can_start():
            return []
        root_dir = self._resolve_root_dir()
        if not root_dir:
            return []
        selected = self.get_selected_evaluations()
        paths = self._drag.collect_paths(root_dir, selected)
        self._notify_missing(root_dir, selected)
        if not paths:
            return []
        self._drag.start_drag(paths)
        self.external_drag_finished.emit(paths)
        return paths

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        """빈 영역 좌클릭 시 선택 해제, 행 좌클릭 시 외부 드래그 후보 기록"""
        self._drag.reset()
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            self.top_restore.note_user_scroll()
            idx = self.indexAt(event.pos())
            if not idx.isValid():
                self.clearSelection()
                event.accept()
                return
            if handle_group_click(self, idx):
                # - 그룹 머리글 행은 영상 행이 아니라 선택, 드래그 후보로 쓰지 않음
                event.accept()
                return
            if self._drag.handle_mouse_press(event, idx):
                self.remember_focused_video_row(idx.row())
                return
        super().mousePressEvent(event)
        if event is not None:
            self.remember_focused_video_row(self.currentIndex().row())

    def mouseDoubleClickEvent(self, event: QMouseEvent | None) -> None:
        """수식키 없이 영상 행을 더블클릭하면 재생 신호를 냄

        - 끌기 후보 처리가 누름을 직접 소비해 Qt에 누름 위치가 남지 않으므로 기본 처리는 신호를 내지 않음
        """
        if (
            event is not None
            and event.button() == Qt.MouseButton.LeftButton
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
        ):
            idx = self.indexAt(event.pos())
            if idx.isValid() and not self.group_model.is_group_row(idx.row()):
                self._drag.reset()
                self.doubleClicked.emit(idx)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        """외부 드래그 후보 상태에서 시작 거리 이상 끌면 외부 파일 드래그 시작"""
        if event is not None and self._drag.handle_mouse_move(event):
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        """선택된 행을 끌지 않고 바로 놓았을 때 해당 행 단일 선택으로 전환"""
        if event is not None and self._drag.handle_mouse_release(event):
            return
        super().mouseReleaseEvent(event)

    def set_play_shortcut(self, key: str) -> None:
        """선택 영상 재생 단축키 변경, Return이면 이 위젯이 키 입력으로 처리하고 빈 값이면 재생 키를 두지 않음"""
        self._play_shortcut = key

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        """Enter 키 입력 시 선택된 영상 파일들을 기본 플레이어로 실행"""
        if event is None:
            return
        self.top_restore.note_key(event.key())
        if self._play_shortcut == DEFAULT_SHORTCUTS["classify.play_selected"] and event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            evals = self.get_selected_evaluations()
            if evals:
                self.play_selected(evals)
                event.accept()
                return
        super().keyPressEvent(event)
        self.remember_focused_video_row(self.currentIndex().row())

    def _on_double_clicked(self, proxy_index: QModelIndex) -> None:
        ev = self.get_evaluation_at(proxy_index)
        root_dir = self._resolve_root_dir()
        if ev is not None and root_dir and not launch_video_file(root_dir, ev):
            self._notify_missing(root_dir, [ev])

    def _on_context_menu(self, pos: QPoint) -> None:
        clicked_ev = self.get_evaluation_at(self.indexAt(pos))
        if clicked_ev is None or not self._resolve_root_dir():
            return
        selected_evals = self.get_selected_evaluations()
        in_selection = any(
            e.video.filename == clicked_ev.video.filename for e in selected_evals
        )
        targets = selected_evals if in_selection else [clicked_ev]
        _, to_remove = self._split_exception_stems(targets)
        show_row_context_menu(self, pos, clicked_ev, targets, to_remove)

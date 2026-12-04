"""비디오 평가 테이블 뷰, 열 폭 관리 및 컨텍스트 메뉴 위젯 모듈"""

from collections.abc import Callable, Iterable
from typing import ClassVar

from PyQt6.QtCore import (
    QEvent,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPoint,
    Qt,
    QTimer,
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
    QApplication,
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
from src.gui.table.column_sizing import (
    TextWidthCache,
    measure_column_content_widths,
    measure_name_content_width,
)
from src.gui.table.filter_header_view import FilterHeaderView
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.reanalysis_blur_delegate import install_table_delegates
from src.gui.table.table_actions import (
    EvaluationPathIndex,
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
from src.gui.table.table_context_menu import (
    show_header_context_menu,
    show_row_context_menu,
)
from src.gui.table.table_drag import (
    collect_draggable_file_paths,
    start_table_file_drag,
)
from src.gui.table.table_empty_overlay import TableEmptyOverlay
from src.gui.table.table_grouping import (
    GroupHeaderDelegate,
    cursor_index,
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
from src.gui.table.table_selection_keeper import PendingSelectionRestore, SelectionKeeper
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
        self._can_start_drag_provider = can_start_drag_provider
        self._drag_start_pos: QPoint | None = None
        self._pending_single_select_index: QModelIndex | None = None
        self._selection_history: list[frozenset[str]] = []
        self._selection_redo_history: list[frozenset[str]] = []
        self._last_recorded_selection: frozenset[str] = frozenset()
        self._selection_sync_depth: int = 0
        self._pending_restore = PendingSelectionRestore(self)
        # - 기본 Return 재생은 이 위젯이 직접 처리하고, 다른 키로 바뀌면 QAction 단축키가 맡음
        self._play_shortcut: str = DEFAULT_SHORTCUTS["classify.play_selected"]
        # - 경로로 평가 결과를 찾는 색인. 표 목록이나 작업 폴더가 바뀌면 다시 만듦
        self._eval_path_root: str = ""
        self._eval_path_evals: list[VideoEvaluation] | None = None
        self._eval_path_index: EvaluationPathIndex | None = None

        self.table_model = VideoTableModel(self)
        self.proxy_model = VideoSortFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.table_model)
        self.group_model = install_group_proxy(self)
        # - 시작 위치 복원은 행이 다시 만들어질 때마다 기준 영상을 다시 찾아 붙잡아야 하므로
        #   그룹 프록시의 reset 연결(그룹 머리글 병합) 뒤에 컨트롤러를 만들어 슬롯 순서를 지킴
        self.top_restore = TableTopRestoreController(self)
        self._active_popover: ColumnFilterPopover | None = None
        self._user_resized_name_col: bool = False
        self._user_resized_cols: set[int] = set()
        # - 숨긴 열은 Qt가 폭을 0으로 보고하므로, 저장과 복원에 쓸 마지막 0 초과 폭을 따로 기억
        self._last_col_widths: dict[int, int] = {}
        self._content_widths: dict[int, int] = {}
        self._programmatic_col_resize: bool = False
        self._in_fit_name_col: bool = False
        self._name_content_width: int | None = None
        self._text_widths = TextWidthCache()
        # - 재설정 직후 표를 먼저 그리고 열 폭은 이벤트 루프에서 한 번만 계산하도록 지연
        self._width_timer = QTimer(self)
        self._width_timer.setSingleShot(True)
        self._width_timer.setInterval(0)
        self._width_timer.timeout.connect(self._refresh_content_widths)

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

        self.name_delegate = GroupHeaderDelegate(self)
        self.setItemDelegateForColumn(VideoTableModel.COL_NAME, self.name_delegate)
        # - 사용자 지정 델리게이트가 없는 열도 검색 강조를 그리도록 기본 델리게이트를 둠
        self.setItemDelegate(SearchHighlightDelegate(self))
        self.badge_delegate, self.icon_text_delegate, self._hover_tracker = install_table_delegates(self)

        self.filter_header = FilterHeaderView(Qt.Orientation.Horizontal, self)
        self.setHorizontalHeader(self.filter_header)
        # 커스텀 수평 헤더 교체 이후 정렬을 활성화해야 sectionsClickable()이 적용됨
        self.setSortingEnabled(True)
        self.filter_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.filter_header.setSectionsMovable(True)
        self.filter_header.setStretchLastSection(False)
        self.filter_header.setMinimumSectionSize(_MIN_COLUMN_WIDTH)
        self.filter_header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.filter_header.customContextMenuRequested.connect(
            self._on_header_context_menu
        )
        self.filter_header.filter_clicked.connect(self.open_column_filter_popover)
        self.filter_header.sectionClicked.connect(self._on_header_section_clicked)
        self.filter_header.sortIndicatorChanged.connect(
            self._on_sort_indicator_changed
        )
        self.filter_header.sectionResized.connect(self._on_header_section_resized)
        self.table_model.modelReset.connect(self._on_contents_changed)
        self.table_model.config_changed.connect(self._on_config_changed)
        self.table_model.data_source_changed.connect(self._on_contents_changed)
        # - 여백 확인 필요 칩이 켜져 있으면 표시 집합이 바뀔 때마다 다시 거름
        self.table_model.review_flags_changed.connect(self.proxy_model.refilter)
        # - 시작 직후에는 행이 없다가 분석 결과가 들어오므로 행이 생긴 뒤에 맨 위 복원을 적용
        self.proxy_model.modelReset.connect(self._apply_pending_selection_restore)
        self.proxy_model.layoutChanged.connect(self._apply_pending_selection_restore)
        self.proxy_model.column_filters_changed.connect(
            self._sync_column_filter_indicators
        )
        # - 검색어가 바뀌면 셀 강조가 같은 값을 쓰도록 뷰 속성으로 옮기고 다시 그림
        setattr(self, SEARCH_QUERY_ATTRIBUTE, "")
        self.proxy_model.search_text_changed.connect(self._on_search_text_changed)

        self.reset_columns()
        self.reset_table_sort()

        sel_model = self.selectionModel()
        if sel_model is not None:
            sel_model.selectionChanged.connect(self._on_selection_changed)
        # - 뷰의 reset 처리 뒤에 복원하도록 선택 모델 연결 다음에 만듦
        self._selection_keeper = SelectionKeeper(self)

        self._init_overlays()
        self.update_empty_state(total_count=0, visible_count=0)

    def _init_overlays(self) -> None:
        self._overlays = TableOverlays(self, self.filter_header.viewport())
        vp = self.viewport()
        if vp is not None:
            vp.installEventFilter(self)
        header_vp = self.filter_header.viewport()
        if header_vp is not None:
            header_vp.installEventFilter(self)
        empty = self._overlays.empty
        empty.analyze_fast_requested.connect(self.analyze_fast_requested.emit)
        empty.analyze_full_requested.connect(self.analyze_full_requested.emit)
        empty.analyze_mode_changed.connect(self.analyze_mode_changed.emit)
        empty.reset_filters_requested.connect(self.reset_filters_requested.emit)

    @property
    def empty_overlay(self) -> TableEmptyOverlay:
        """빈 상태 오버레이(생성 전 접근 시 AttributeError)"""
        return self._overlays.empty

    @property
    def vp_fade_overlay(self) -> HorizontalEdgeFadeOverlay | None:
        """뷰포트 가로 끝 페이드 오버레이"""
        return self._overlays.vp_fade

    @property
    def header_fade_overlay(self) -> HorizontalEdgeFadeOverlay | None:
        """헤더 뷰포트 가로 끝 페이드 오버레이"""
        return self._overlays.header_fade

    def update_empty_state(self, total_count: int, visible_count: int) -> None:
        """전체, 가시 행 수에 맞춰 빈 데이터 또는 필터 결과 없음 오버레이 전환"""
        self._overlays.update_empty_state(total_count, visible_count)

    def _sync_empty_overlay_geometry(self) -> None:
        if hasattr(self, "_overlays"):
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

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """뷰포트 이동, 리사이즈, 표시 시 빈 상태 오버레이와 경계 페이드, 이름 열 너비를 동기화"""
        if a1 is not None and a1.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
            QEvent.Type.Show,
        ):
            if a0 is self.viewport():
                self._sync_empty_overlay_geometry()
                if a1.type() == QEvent.Type.Resize:
                    self.fit_name_column_to_contents()
            elif a0 is self.filter_header.viewport():
                self._sync_empty_overlay_geometry()
        return super().eventFilter(a0, a1)

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        """뷰포트 크기 변경 시 빈 상태 오버레이와 이름 열 여백 채우기 너비 동기화"""
        super().resizeEvent(event)
        self._sync_empty_overlay_geometry()
        self.fit_name_column_to_contents()

    def _set_col_width_programmatic(self, col_idx: int, width: int) -> None:
        if width > 0:
            self._last_col_widths[col_idx] = width
        if self.isColumnHidden(col_idx):
            return
        self._programmatic_col_resize = True
        try:
            self.setColumnWidth(col_idx, width)
        finally:
            self._programmatic_col_resize = False

    def column_width_for_state(self, col_idx: int) -> int:
        """저장, 복원에 쓸 열 폭, 숨긴 열은 숨기기 전에 기억한 0 초과 폭"""
        return self._last_col_widths.get(col_idx, 0) if self.isColumnHidden(col_idx) else self.columnWidth(col_idx)

    def restore_column_width(self, col_idx: int, width: int) -> None:
        """저장된 0 초과 열 폭을 적용하고, 숨긴 열은 다시 펼 때 쓸 폭으로 기억"""
        if width <= 0:
            return
        if self.isColumnHidden(col_idx):
            self._last_col_widths[col_idx] = width
        elif self.columnWidth(col_idx) != width:
            self._set_col_width_programmatic(col_idx, width)

    def setColumnHidden(self, col_idx: int, hidden: bool) -> None:
        """열 숨김 전환 시 숨기기 전 폭을 기억하고 다시 펼 때 복원(Qt는 숨긴 열 폭을 0으로 보고함)"""
        was_hidden = self.isColumnHidden(col_idx)
        remembered = self._last_col_widths.get(col_idx, 0)
        if hidden and not was_hidden and (width := self.columnWidth(col_idx)) > 0:
            self._last_col_widths[col_idx] = width
        super().setColumnHidden(col_idx, hidden)
        if not hidden and was_hidden:
            # - 숨긴 동안 잰 내용 폭이 없으므로, 다시 보이면 그 열의 폭을 재도록 예약
            self._width_timer.start()
        if not hidden and was_hidden and remembered > 0 and self.columnWidth(col_idx) != remembered:
            self._set_col_width_programmatic(col_idx, remembered)
            if col_idx != VideoTableModel.COL_NAME:
                self.fit_name_column_to_contents()

    def _on_header_section_resized(self, logical_col: int, _old_w: int, _new_w: int) -> None:
        if self._programmatic_col_resize:
            return
        if _new_w > 0:
            self._last_col_widths[logical_col] = _new_w
        if logical_col == VideoTableModel.COL_NAME:
            self._user_resized_name_col = True
        else:
            self._user_resized_cols.add(logical_col)
            self.fit_name_column_to_contents()

    def _on_config_changed(self) -> None:
        """설정 변경 뒤 보이는 행만 다시 그리도록 전체 뷰를 갱신(전 행 dataChanged 대체)"""
        self.update()
        vp = self.viewport()
        if vp is not None:
            vp.update()

    def _on_contents_changed(self) -> None:
        """행 구성이나 값이 바뀌면 내용 기준 열 폭을 다시 재도록 예약

        - 같은 파일명 목록의 제자리 갱신은 이름 열 폭을 기억한 값으로 그대로 씀
        """
        if self.table_model.name_list_changed:
            self._name_content_width = None
        self._width_timer.start()

    def _refresh_content_widths(self) -> None:
        """지금 보이는 열의 내용 폭만 다시 재고 적용

        - 숨긴 열은 값 읽기(예정 명령의 파일 확인 등)가 비싸므로 재지 않고, 다시 표시할 때 재측정을 예약
        """
        self._content_widths = measure_column_content_widths(
            self.table_model,
            self.font(),
            self._text_widths,
            skip_columns=self._hidden_columns(),
        )
        self._apply_column_widths()
        self.fit_name_column_to_contents()

    def _hidden_columns(self) -> frozenset[int]:
        """지금 숨긴 열 집합"""
        return frozenset(
            col
            for col in range(self.table_model.columnCount())
            if self.isColumnHidden(col)
        )

    def _apply_column_widths(self) -> None:
        """열별 최소 폭과 내용 폭 중 큰 값을 적용하고 사용자가 조절한 열은 현재 폭 이상을 유지

        - 숨긴 열은 내용 폭을 재지 않으므로 건드리지 않고, 숨기기 전 폭을 그대로 기억에 남겨 다시 표시할 때 씀
        """
        for col in range(self.table_model.columnCount()):
            if col == VideoTableModel.COL_NAME or self.isColumnHidden(col):
                continue
            floor = max(self.MIN_COL_WIDTHS.get(col, 0), self._content_widths.get(col, 0))
            target = max(floor, self.column_width_for_state(col)) if col in self._user_resized_cols else floor
            if self.columnWidth(col) != target:
                self._set_col_width_programmatic(col, target)

    def keep_restored_column_widths(self) -> None:
        """저장된 헤더 상태로 복원한 열 폭을 사용자 조절 폭으로 간주해 데이터 로드 시 보존"""
        self._user_resized_cols = set(range(self.table_model.columnCount())) - {VideoTableModel.COL_NAME}

    def _measure_name_content_width(self) -> int:
        # 행 수에 비례하는 측정이라 데이터 로드 시에만 갱신하고 리사이즈에서는 캐시를 재사용
        if self._name_content_width is None:
            self._name_content_width = measure_name_content_width(
                self.table_model, self.font(), self._text_widths
            )
        return self._name_content_width

    def _calc_viewport_fill_name_width(self) -> int:
        vp = self.viewport()
        if vp is None or not self.isVisible():
            return 0
        vp_w = vp.width()
        if vp_w <= 0:
            return 0
        other_w = sum(
            self.columnWidth(c)
            for c in range(self.table_model.columnCount())
            if c != VideoTableModel.COL_NAME and not self.isColumnHidden(c)
        )
        return max(vp_w - other_w, 0)

    def fit_name_column_to_contents(self, *, force: bool = False) -> int:
        """파일명 길이와 창 뷰포트 남는 너비에 맞춰 이름 열 너비를 자동 조정"""
        if self._in_fit_name_col or (self._user_resized_name_col and not force):
            return self.columnWidth(VideoTableModel.COL_NAME)

        self._in_fit_name_col = True
        try:
            content_w = self._measure_name_content_width()
            fill_w = self._calc_viewport_fill_name_width()
            target_w = max(content_w, fill_w)
            if self.columnWidth(VideoTableModel.COL_NAME) != target_w:
                self._set_col_width_programmatic(VideoTableModel.COL_NAME, target_w)
            return target_w
        finally:
            self._in_fit_name_col = False

    def reset_columns(self) -> None:
        """열 순서, 표시 여부를 기본값으로 되돌리고 열 폭을 내용 기준으로 재설정"""
        self._user_resized_name_col = False
        self._user_resized_cols.clear()
        # - 폭도 기본으로 되돌리므로 숨긴 열에 기억해 둔 이전 조절 폭을 버림
        self._last_col_widths.clear()
        header = self.filter_header
        self._programmatic_col_resize = True
        try:
            for target_visual, logical_idx in enumerate(self.DEFAULT_COL_ORDER):
                current_visual = header.visualIndex(logical_idx)
                if current_visual != target_visual:
                    header.moveSection(current_visual, target_visual)
            for col_idx in range(self.table_model.columnCount()):
                self.setColumnHidden(col_idx, col_idx in self.DEFAULT_HIDDEN_COLS)
        finally:
            self._programmatic_col_resize = False
        self._apply_column_widths()
        self.fit_name_column_to_contents(force=True)

    def sync_name_column_user_resize_from_current(self) -> None:
        """저장된 헤더 상태 복원 직후 이름 열의 창 너비 자동 채움 상태를 복구"""
        # 이전 해상도, DPI에서 자동 확장된 이름 열 너비를 수동 고정으로 오인하면 오른쪽 여백이 생김
        self._user_resized_name_col = False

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
        if self._selection_sync_depth == 0:
            curr = frozenset(self.get_selected_filenames())
            prev = self._last_recorded_selection
            if curr != prev:
                history_dirty = bool(self._selection_redo_history)
                self._selection_redo_history.clear()
                if len(prev) >= 2 and not prev.issubset(curr):
                    before_len = len(self._selection_history)
                    self._push_selection_entry(self._selection_history, prev)
                    history_dirty = history_dirty or len(self._selection_history) != before_len
                if history_dirty:
                    self._emit_selection_history_state()
                self._last_recorded_selection = curr
        self.selection_changed.emit(len(self._selected_proxy_rows()))

    def currentChanged(self, current: QModelIndex, previous: QModelIndex) -> None:
        """포커스 행이 클릭, 방향키, 프로그램 호출로 바뀌면 미리 보기 같은 구독자에게 알림

        - 선택 동기화 보호 중에는 행 집합이 일부만 채워진 순간이라 미리 보기를 옮기지 않음
        """
        super().currentChanged(current, previous)
        if self._selection_sync_depth > 0:
            return
        self.current_video_changed.emit()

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
        root_dir, evals = self._resolve_root_dir(), self.table_model.evaluations
        index = self._eval_path_index
        if index is None or self._eval_path_root != root_dir or self._eval_path_evals is not evals:
            index = EvaluationPathIndex(root_dir, evals)
            self._eval_path_root, self._eval_path_evals, self._eval_path_index = root_dir, evals, index
        return index.find(path)

    def set_current_row(self, row: int) -> None:
        """선택 범위는 그대로 두고 포커스 행만 옮김"""
        sel_model = self.selectionModel()
        if sel_model is not None and 0 <= row < self.group_model.rowCount():
            sel_model.setCurrentIndex(self.group_model.index(row, 0), QItemSelectionModel.SelectionFlag.NoUpdate)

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
        return bool(self._selection_history)

    @property
    def can_redo_selection(self) -> bool:
        """되돌릴 수 있는 선택 복원 다시 실행 기록이 있는지 반환"""
        return bool(self._selection_redo_history)

    def _emit_selection_history_state(self) -> None:
        self.selection_history_changed.emit(
            bool(self._selection_history), bool(self._selection_redo_history)
        )

    def _push_selection_entry(self, stack: list[frozenset[str]], entry: frozenset[str]) -> None:
        if not stack or stack[-1] != entry:
            stack.append(entry)
            if len(stack) > self.MAX_SELECTION_HISTORY:
                del stack[0]

    def set_selection_sync_guard(self, active: bool) -> None:
        """재평가, 선택 복원 같은 내부 선택 동기화 동안 선택 히스토리가 오염되지 않게 보호"""
        if active:
            self._selection_sync_depth += 1
            return
        if self._selection_sync_depth <= 0:
            return
        self._selection_sync_depth -= 1
        if self._selection_sync_depth == 0:
            self._last_recorded_selection = frozenset(self.get_selected_filenames())
            self.selection_changed.emit(len(self._selected_proxy_rows()))

    def is_selection_syncing(self) -> bool:
        """내부 선택 동기화 보호가 걸려 있는지"""
        return self._selection_sync_depth > 0

    def clear_selection_history(self) -> None:
        """작업 폴더 전환 등 기존 선택 문맥이 끊길 때 선택 복원 스택을 비움"""
        had_history = bool(self._selection_history or self._selection_redo_history)
        self._selection_history.clear()
        self._selection_redo_history.clear()
        # - 폴더가 바뀌면 이전 폴더의 맨 위 위치 기준도 의미가 없으므로 함께 놓음
        self.top_restore.release()
        self._last_recorded_selection = frozenset(self.get_selected_filenames())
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

    def _apply_pending_selection_restore(self) -> None:
        self._pending_restore.apply()

    def select_filenames(self, filenames: set[str]) -> None:
        """파일명이 일치하는 행만 선택 상태로 복원(재평가로 모델이 초기화된 뒤 선택 유지용)"""
        self._selection_keeper.select_filenames(filenames)

    def _step_selection_history(self, *, forward: bool) -> int | None:
        src = self._selection_redo_history if forward else self._selection_history
        dst = self._selection_history if forward else self._selection_redo_history
        curr = frozenset(self.get_selected_filenames())
        available = {
            ev.video.filename
            for row in range(self.group_model.rowCount())
            if (ev := self.get_evaluation_at(self.group_model.index(row, 0))) is not None
        }
        while src:
            candidate = src.pop()
            if candidate:
                target = candidate & available
                if not target or target == curr:
                    continue
            elif not forward or not curr:
                continue
            else:
                target = set()
            self._push_selection_entry(dst, curr)
            self.select_filenames(set(target))
            self._emit_selection_history_state()
            return len(target)
        self._emit_selection_history_state()
        return None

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
        if hasattr(self, "empty_overlay") and self.empty_overlay.isVisible():
            self._sync_empty_overlay_geometry()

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
        if self._can_start_drag_provider is not None and not self._can_start_drag_provider():
            return []
        root_dir = self._resolve_root_dir()
        if not root_dir:
            return []
        selected = self.get_selected_evaluations()
        paths = collect_draggable_file_paths(root_dir, selected)
        self._notify_missing(root_dir, selected)
        if not paths:
            return []
        start_table_file_drag(self, paths)
        self.external_drag_finished.emit(paths)
        return paths

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        """빈 영역 좌클릭 시 선택 해제, 행 좌클릭 시 외부 드래그 후보 기록"""
        self._drag_start_pos = None
        self._pending_single_select_index = None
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
            sel_model = self.selectionModel()
            if event.modifiers() == Qt.KeyboardModifier.NoModifier and sel_model is not None:
                if sel_model.isSelected(idx):
                    self._drag_start_pos = event.pos()
                    self._pending_single_select_index = idx
                else:
                    sel_model.setCurrentIndex(
                        idx,
                        QItemSelectionModel.SelectionFlag.ClearAndSelect
                        | QItemSelectionModel.SelectionFlag.Rows,
                    )
                    self._drag_start_pos = event.pos()
                self.setFocus()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        """외부 드래그 후보 상태에서 시작 거리 이상 끌면 외부 파일 드래그 시작"""
        if (
            event is not None
            and self._drag_start_pos is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
        ):
            if (event.pos() - self._drag_start_pos).manhattanLength() >= QApplication.startDragDistance():
                self._drag_start_pos = None
                self._pending_single_select_index = None
                self.start_external_drag()
                self.setState(QAbstractItemView.State.NoState)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        """선택된 행을 끌지 않고 바로 놓았을 때 해당 행 단일 선택으로 전환"""
        pending_idx = self._pending_single_select_index
        was_drag_candidate = self._drag_start_pos is not None
        self._drag_start_pos = None
        self._pending_single_select_index = None
        if (
            event is not None
            and event.button() == Qt.MouseButton.LeftButton
            and pending_idx is not None
            and pending_idx.isValid()
        ):
            sel_model = self.selectionModel()
            if sel_model is not None:
                sel_model.setCurrentIndex(
                    pending_idx,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
            self.setState(QAbstractItemView.State.NoState)
            event.accept()
            return
        if event is not None and event.button() == Qt.MouseButton.LeftButton and was_drag_candidate:
            self.setState(QAbstractItemView.State.NoState)
            event.accept()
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
        to_add, to_remove = self._split_exception_stems(targets)
        show_row_context_menu(self, pos, clicked_ev, targets, to_add, to_remove)

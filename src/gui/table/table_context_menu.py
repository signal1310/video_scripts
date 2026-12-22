"""비디오 테이블 헤더 및 행 우클릭 컨텍스트 메뉴 조립, 실행 모듈

- 행 메뉴의 FFmpeg 명령 복사 실행도 여기서 처리(표 모델이 계산해 둔 예정 계획을 그대로 씀)
"""

from collections.abc import Callable, Sequence
from typing import Protocol

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import QMenu, QWidget

from src.core.models import VideoEvaluation
from src.core.settings.shortcuts import (
    COMPARE_MENU_TEXT,
    RESET_COLUMN_PRESET_DESCRIPTION,
    RESET_COLUMN_PRESET_TEXT,
    RESET_COLUMNS_DESCRIPTION,
    RESET_COLUMNS_TEXT,
    RESET_SORT_DESCRIPTION,
    RESET_SORT_TEXT,
)
from src.gui.constants import COLUMN_PRESETS, preset_tooltip
from src.gui.menus.manual_target_menu import (
    MANUAL_TARGET_BUSY_TIP,
    MANUAL_TARGET_CLEAR_ALL_LABEL,
    MANUAL_TARGET_CLEAR_ALL_TIP,
    MANUAL_TARGET_MENU_TIP,
    MANUAL_TARGET_MENU_TITLE,
    build_encode_designation_actions,
    fill_manual_target_menu,
    menu_text,
)
from src.gui.menus.menu_base import enable_menu_tooltips
from src.gui.menus.scale_algorithm_menu import (
    SCALE_ALGORITHM_MENU_TIP,
    SCALE_ALGORITHM_MENU_TITLE,
    fill_scale_algorithm_menu,
)
from src.gui.styles.icons import get_active_palette, get_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.table.column_filter_popover import ColumnFilterPopover
from src.gui.table.column_presets import is_preset_default_layout
from src.gui.table.filter_header_view import FilterHeaderView
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_actions import copy_lines_to_clipboard
from src.gui.table.table_clear_all_hook import clear_all_hook_of
from src.gui.table.table_model import VideoTableModel
from src.gui.table.table_tooltips import scale_override_for

_MENU_ICON_SIZE: int = 14
_MANUAL_TARGET_ICON: str = "monitor"
_SCALE_ALGORITHM_ICON: str = "sliders"
_VR_PROTECT_LABEL: str = "VR 영상으로 보호"
_CROP_EXCLUDE_LABEL: str = "여백 잘라내기 제외"
_COMPARE_LABEL: str = COMPARE_MENU_TEXT
_COMPARE_TIP: str = (
    "우클릭한 영상의 전후 비교 창을 엽니다. "
    "여러 영상을 선택해도 우클릭한 영상 하나만 엽니다."
)
_COMPARE_ICON: str = "compare"
_VR_PROTECT_TIP: str = (
    "여백 감지와 잘라내기에서만 보호하며 축소 후보는 정상 측정합니다."
)
_CROP_EXCLUDE_TIP: str = (
    "화면 여백이 감지되어도 이 영상은 인코딩할 때 화면 여백을 잘라내지 않습니다."
)
_PLAY_LABEL: str = "선택 영상 재생"
_PLAY_MULTI_LABEL: str = "선택한 {count}개 영상 재생"
_PLAY_TIP: str = "선택한 영상을 기본 미디어 플레이어로 재생합니다."
_PLAY_MULTI_TIP: str = "선택한 {count}개 영상을 기본 미디어 플레이어로 재생합니다."
_REVEAL_LABEL: str = "탐색기에서 위치 열기"
_REVEAL_TIP: str = "우클릭한 영상 파일의 위치를 파일 탐색기에서 엽니다."
_COPY_NAMES_LABEL: str = "선택 파일명 복사"
_COPY_NAMES_MULTI_LABEL: str = "선택한 {count}개 파일명 복사"
_COPY_NAMES_TIP: str = "선택한 영상의 파일명을 클립보드에 복사합니다."
_COPY_NAMES_MULTI_TIP: str = "선택한 {count}개 영상의 파일명을 클립보드에 복사합니다."
_COPY_PATHS_LABEL: str = "선택 전체 경로 복사"
_COPY_PATHS_MULTI_LABEL: str = "선택한 {count}개 전체 경로 복사"
_COPY_PATHS_TIP: str = "선택한 영상의 전체 경로를 클립보드에 복사합니다."
_COPY_PATHS_MULTI_TIP: str = "선택한 {count}개 영상의 전체 경로를 클립보드에 복사합니다."
_COPY_COMMANDS_LABEL: str = "FFmpeg 명령 복사"
_COPY_COMMANDS_MULTI_LABEL: str = "선택한 {count}개 FFmpeg 명령 복사"
_COPY_COMMANDS_TIP: str = "선택한 영상의 예정 FFmpeg 명령줄을 클립보드에 복사합니다."
_COPY_COMMANDS_MULTI_TIP: str = "선택한 {count}개 영상의 예정 FFmpeg 명령줄을 클립보드에 복사합니다."
_REMOVE_EXCEPTION_LABEL: str = "선택 항목 예외 규칙에서 제거"
_REMOVE_EXCEPTION_MULTI_LABEL: str = "선택한 {count}개 항목을 예외 규칙에서 제거"
_REMOVE_EXCEPTION_TIP: str = "선택한 항목과 일치하는 이름 키워드를 예외 규칙에서 제거합니다."
_REMOVE_EXCEPTION_MULTI_TIP: str = "선택한 {count}개 항목과 일치하는 이름 키워드를 예외 규칙에서 제거합니다."
RowCompareOpener = Callable[[VideoEvaluation], None]
RowScaleAlgorithmApplier = Callable[[list[VideoEvaluation], "str | None"], object]
# - (대상 영상 목록, 검은 여백만 감지 여부)를 받는 화질 분석 실행 함수
RowFrameAnalysisOpener = Callable[[list[VideoEvaluation], bool], None]
_FRAME_ANALYSIS_LABEL: str = "선택 영상 화질 분석"
_FRAME_ANALYSIS_TIP: str = "선택한 영상의 화질 분석을 실행합니다."
_CROP_SCAN_LABEL: str = "선택 영상 여백 감지"
_CROP_SCAN_TIP: str = "선택한 영상의 화면 여백을 빠르게 감지합니다."
_CROP_ICON: str = "crop"
_COLUMNS_MENU_TITLE: str = "열 표시"
_PRESET_MENU_TITLE: str = "열 프리셋"
ColumnPresetApplier = Callable[[str], None]
ColumnResetApplier = Callable[[], None]
ColumnPresetProvider = Callable[[], str]
ColumnPresetResetApplier = Callable[[], None]

_row_compare_opener: RowCompareOpener | None = None
_row_frame_analysis_opener: RowFrameAnalysisOpener | None = None
# - 크기 조절 방식 지정은 표 뷰 메서드 대신 등록 함수로 넘겨 표 뷰의 메서드 수를 늘리지 않음
_scale_algorithm_applier: RowScaleAlgorithmApplier | None = None
# - 인코딩 지정, 인코딩 제외의 작업 중 잠금도 표 뷰를 거치지 않고 등록 함수로 받음
_busy_provider: Callable[[], bool] | None = None
# - 열 프리셋 적용과 기본 열 복원은 보기 메뉴와 같은 조율자 경로를 쓰도록 등록 함수로 받음
_column_preset_applier: ColumnPresetApplier | None = None
_column_reset_applier: ColumnResetApplier | None = None
_column_preset_provider: ColumnPresetProvider | None = None
_column_preset_reset_applier: ColumnPresetResetApplier | None = None


def set_busy_provider(provider: Callable[[], bool] | None) -> None:
    """백그라운드 작업 실행 여부를 알려 줄 함수를 등록. 창이 끝날 때 None으로 지움"""
    global _busy_provider
    _busy_provider = provider


def set_scale_algorithm_applier(applier: RowScaleAlgorithmApplier | None) -> None:
    """크기 조절 방식 지정 요청을 처리할 함수를 등록. 창이 끝날 때 None으로 지움"""
    global _scale_algorithm_applier
    _scale_algorithm_applier = applier


def apply_scale_algorithm(evals: list[VideoEvaluation], value: str | None) -> int:
    """등록된 함수로 대상 영상의 크기 조절 방식을 지정하고 처리한 영상 수 반환"""
    if _scale_algorithm_applier is None:
        return 0
    _scale_algorithm_applier(evals, value)
    return len(evals)


def set_row_compare_opener(opener: RowCompareOpener | None) -> None:
    """행 우클릭 메뉴의 전후 비교 항목이 부를 함수를 등록. 창이 끝날 때 None으로 지움"""
    global _row_compare_opener
    _row_compare_opener = opener


def set_row_frame_analysis_opener(opener: RowFrameAnalysisOpener | None) -> None:
    """행 우클릭 메뉴의 화질 분석 항목이 부를 함수를 등록. 창이 끝날 때 None으로 지움"""
    global _row_frame_analysis_opener
    _row_frame_analysis_opener = opener


def set_column_preset_applier(applier: ColumnPresetApplier | None) -> None:
    """헤더 우클릭 메뉴의 열 프리셋 항목이 부를 함수를 등록. 창이 끝날 때 None으로 지움"""
    global _column_preset_applier
    _column_preset_applier = applier


def set_column_reset_applier(applier: ColumnResetApplier | None) -> None:
    """헤더 우클릭 메뉴의 기본 열 복원 항목이 부를 함수를 등록. 창이 끝날 때 None으로 지움"""
    global _column_reset_applier
    _column_reset_applier = applier


def set_column_preset_provider(provider: ColumnPresetProvider | None) -> None:
    """현재 활성 열 프리셋 키를 알려 줄 함수를 등록. 창이 끝날 때 None으로 지움"""
    global _column_preset_provider
    _column_preset_provider = provider


def set_column_preset_reset_applier(applier: ColumnPresetResetApplier | None) -> None:
    """헤더 우클릭 메뉴의 프리셋 기본 배치 복원 항목이 부를 함수를 등록. 창이 끝날 때 None으로 지움"""
    global _column_preset_reset_applier
    _column_preset_reset_applier = applier


class TableContextHost(Protocol):
    """테이블 컨텍스트 메뉴가 참조하는 TableView 공개 인터페이스"""

    filter_header: FilterHeaderView
    table_model: VideoTableModel
    proxy_model: VideoSortFilterProxyModel

    def isColumnHidden(self, column: int, /) -> bool:
        """지정 열 숨김 여부 반환"""
        ...

    def setColumnHidden(self, column: int, hide: bool, /) -> None:
        """지정 열 숨김 상태 전환"""
        ...

    def open_column_filter_popover(
        self, col: int, anchor_global: QPoint | None = None
    ) -> ColumnFilterPopover | None:
        """지정 열의 동적 필터 팝오버 표시"""
        ...

    def reset_table_sort(self) -> None:
        """테이블 기본 정렬 상태 복원"""
        ...

    def reset_columns(self) -> None:
        """테이블 기본 열 구성 복원"""
        ...

    def play_selected(self, evals: list[VideoEvaluation] | None = None) -> int:
        """대상 영상 기본 플레이어 재생"""
        ...

    def reveal_selected(self, target: VideoEvaluation | None = None) -> bool:
        """대상 영상 위치 탐색기 표시"""
        ...

    def copy_selected_names(self, evals: list[VideoEvaluation] | None = None) -> int:
        """대상 영상 파일명 클립보드 복사"""
        ...

    def copy_selected_paths(self, evals: list[VideoEvaluation] | None = None) -> int:
        """대상 영상 전체 경로 클립보드 복사"""
        ...

    def remove_selected_from_exceptions(
        self, evals: list[VideoEvaluation] | None = None
    ) -> int:
        """대상 영상 예외 규칙 제거"""
        ...

    def set_manual_target_for(
        self, evals: list[VideoEvaluation] | None = None, value: str | None = None
    ) -> int:
        """대상 영상의 출력 해상도 직접 지정 변경 요청, None이면 자동 판정으로 복귀"""
        ...

    def viewport(self) -> QWidget | None:
        """테이블 뷰포트 위젯 반환"""
        ...


def add_menu_action(
    menu: QMenu,
    text: str,
    slot: Callable[[], object],
    *,
    icon_name: str = "",
    palette: ThemePalette | None = None,
    enabled: bool = True,
    tooltip: str = "",
) -> QAction:
    """아이콘, 활성 상태, 툴팁이 적용된 QAction을 생성해 메뉴에 추가"""
    act = (
        QAction(get_icon(icon_name, palette=palette, size=_MENU_ICON_SIZE), text, menu)
        if icon_name and palette is not None
        else QAction(text, menu)
    )
    act.setEnabled(enabled)
    if tooltip:
        act.setToolTip(tooltip)
        act.setStatusTip(tooltip)
    act.triggered.connect(lambda _checked=False: slot())
    menu.addAction(act)
    return act


def _current_column_order(view: TableContextHost) -> list[int]:
    """표 헤더의 왼쪽부터 현재 열 번호 목록. 헤더에 없는 나머지 열은 뒤에 붙임"""
    header = view.filter_header
    order = [header.logicalIndex(index) for index in range(header.count())]
    seen = set(order)
    column_count = len(VideoTableModel.MENU_HEADERS)
    order.extend(col for col in range(column_count) if col not in seen)
    return [col for col in order if 0 <= col < column_count]


def _run_header_edit(view: TableContextHost, action: Callable[[], object]) -> None:
    """헤더 조작을 한 번의 편집 단위로 묶어 되돌리기 기록과 저장이 함께 처리되게 함"""
    header = view.filter_header
    header.layout_edit_started.emit()
    try:
        action()
    finally:
        header.layout_edit_finished.emit()


def _build_columns_submenu(parent_menu: QMenu, view: TableContextHost) -> QMenu:
    """열 표시 하위 메뉴를 만들어 반환. 목록이 길면 화면 높이 안에서 스크롤됨"""
    columns_menu = parent_menu.addMenu(_COLUMNS_MENU_TITLE)
    assert columns_menu is not None
    screen = columns_menu.screen()
    if screen is not None:
        available_height = screen.availableGeometry().height()
        if available_height > 0:
            columns_menu.setMaximumHeight(available_height)
    visible_count = sum(
        1
        for col in range(view.table_model.columnCount())
        if not view.isColumnHidden(col)
    )
    for col_idx in _current_column_order(view):
        title = VideoTableModel.MENU_HEADERS[col_idx]
        act = QAction(title, columns_menu)
        act.setCheckable(True)
        is_visible = not view.isColumnHidden(col_idx)
        act.setChecked(is_visible)
        if col_idx == VideoTableModel.COL_NAME or (is_visible and visible_count <= 1):
            act.setEnabled(False)
        header_tip = view.table_model.headerData(
            col_idx, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole
        )
        if isinstance(header_tip, str) and header_tip:
            act.setToolTip(header_tip)
            act.setStatusTip(header_tip)
        act.toggled.connect(
            lambda checked, c=col_idx: _run_header_edit(
                view, lambda: view.setColumnHidden(c, not checked)
            )
        )
        columns_menu.addAction(act)
    return columns_menu


def _apply_header_preset(preset_key: str) -> None:
    """등록된 열 프리셋 적용 함수로 프리셋 키를 넘김. 등록 전이면 아무것도 하지 않음"""
    if _column_preset_applier is not None:
        _column_preset_applier(preset_key)


def _reset_header_columns() -> None:
    """등록된 조율자의 기본 열 복원 경로를 부름. 등록 전이면 아무것도 하지 않음"""
    if _column_reset_applier is not None:
        _column_reset_applier()


def _reset_header_preset_layout() -> None:
    """등록된 조율자의 프리셋 기본 배치 복원 경로를 부름. 등록 전이면 아무것도 하지 않음"""
    if _column_preset_reset_applier is not None:
        _column_preset_reset_applier()


def _build_presets_submenu(
    parent_menu: QMenu, view: TableContextHost, palette: ThemePalette
) -> QMenu:
    """열 프리셋 하위 메뉴를 만들어 반환. 활성 프리셋만 체크되고 기본 배치 복원 항목을 덧붙임"""
    preset_menu = parent_menu.addMenu(_PRESET_MENU_TITLE)
    assert preset_menu is not None
    group = QActionGroup(preset_menu)
    group.setExclusive(True)
    current_preset = (
        _column_preset_provider()
        if _column_preset_provider is not None
        else ""
    )
    for preset_key, label in COLUMN_PRESETS.items():
        act = QAction(label, preset_menu)
        act.setCheckable(True)
        act.setChecked(preset_key == current_preset)
        tooltip = preset_tooltip(preset_key)
        if tooltip:
            act.setToolTip(tooltip)
            act.setStatusTip(tooltip)
        act.triggered.connect(
            lambda _checked=False, key=preset_key: _apply_header_preset(key)
        )
        group.addAction(act)
        preset_menu.addAction(act)
    preset_menu.addSeparator()
    add_menu_action(
        preset_menu,
        RESET_COLUMN_PRESET_TEXT,
        _reset_header_preset_layout,
        icon_name="rotate-ccw",
        palette=palette,
        enabled=bool(current_preset)
        and not is_preset_default_layout(view, current_preset),
        tooltip=RESET_COLUMN_PRESET_DESCRIPTION,
    )
    return preset_menu


def show_header_context_menu(view: TableContextHost, pos: QPoint) -> None:
    """테이블 수평 헤더 우클릭 시 열 필터, 열 표시, 열 프리셋, 정렬 초기화 메뉴 표시"""
    header = view.filter_header
    p = get_active_palette()
    # - Windows에서 팝업을 닫을 때 Qt가 활성화를 복원할 수 있도록 최상위 창에 연결함
    menu = QMenu(view.window() if isinstance(view, QWidget) else None)
    clicked_col = header.logicalIndexAt(pos)
    if 0 <= clicked_col < len(VideoTableModel.HEADERS):
        col_title = VideoTableModel.MENU_HEADERS[clicked_col]
        add_menu_action(
            menu,
            f"'{col_title}' 열 필터...",
            lambda c=clicked_col: view.open_column_filter_popover(c),
            icon_name="filter",
            palette=p,
        )
        if view.proxy_model.get_column_filter(clicked_col) is not None:
            add_menu_action(
                menu,
                f"'{col_title}' 열 필터 해제",
                lambda c=clicked_col: view.proxy_model.clear_column_filter(c),
                icon_name="x",
                palette=p,
            )
        if view.proxy_model.active_column_filter_count() > 0:
            add_menu_action(
                menu,
                "모든 열 필터 초기화",
                view.proxy_model.clear_all_column_filters,
                icon_name="rotate-ccw",
                palette=p,
            )
        menu.addSeparator()

    _build_columns_submenu(menu, view)
    _build_presets_submenu(menu, view, p)
    menu.addSeparator()
    add_menu_action(
        menu,
        RESET_SORT_TEXT,
        view.reset_table_sort,
        icon_name="rotate-ccw",
        palette=p,
        enabled=bool(view.proxy_model.sort_stack) or header.isSortIndicatorShown(),
        tooltip=RESET_SORT_DESCRIPTION,
    )
    add_menu_action(
        menu,
        RESET_COLUMNS_TEXT,
        _reset_header_columns,
        icon_name="rotate-ccw",
        palette=p,
        tooltip=RESET_COLUMNS_DESCRIPTION,
    )
    enable_menu_tooltips(menu)
    menu.exec(header.mapToGlobal(pos))
    menu.deleteLater()


def _open_row_compare(ev: VideoEvaluation) -> None:
    """등록된 전후 비교 열기 함수로 우클릭한 영상 하나를 넘김"""
    if _row_compare_opener is not None:
        _row_compare_opener(ev)


def _open_row_frame_analysis(evals: list[VideoEvaluation], *, crop_only: bool) -> None:
    """등록된 화질 분석 실행 함수로 우클릭한 영상을 넘김. 등록 전이면 아무것도 하지 않음"""
    if _row_frame_analysis_opener is not None:
        _row_frame_analysis_opener(evals, crop_only)


COPIED_NOTICE: str = "FFmpeg 명령 {count}개를 복사했습니다."
NO_COMMAND_NOTICE: str = "복사할 FFmpeg 명령이 없습니다."


class _PlannedSource(Protocol):
    """예정 명령줄을 제공하는 표 모델"""

    def planned_command_line(self, ev: VideoEvaluation) -> str | None:
        """영상의 예정 명령줄, 만들 수 없으면 None"""
        ...


def planned_command_lines(model: _PlannedSource, evals: Sequence[VideoEvaluation]) -> list[str]:
    """선택 영상의 예정 명령줄 목록. 만들 수 없는 영상은 뺌

    - 붙여 넣어 실행할 전체 명령이므로 줄마다 한 명령
    - 같은 영상이 여러 번 와도 한 번만 넣음
    """
    lines: list[str] = []
    seen: set[str] = set()
    for ev in evals:
        command = model.planned_command_line(ev)
        if not command or command in seen:
            continue
        seen.add(command)
        lines.append(command)
    return lines


class _StatusFooter(Protocol):
    """하단 상태 줄에 문구를 남기는 창 구성 요소"""

    def set_status_text(self, text: str, tooltip: str = "") -> None:
        """상태 줄 문구와 툴팁 설정"""
        ...


def _status_footer(window: object) -> _StatusFooter | None:
    """하단 상태 줄 객체. 창이 아니면 최상위 창까지 거슬러 올라가 찾음

    - 표 뷰는 상태 줄을 직접 갖지 않고 최상위 창이 갖고 있음
    """
    footer = getattr(window, "footer_bar", None)
    if footer is not None:
        return footer
    top_level_getter = getattr(window, "window", None)
    if callable(top_level_getter):
        return getattr(top_level_getter(), "footer_bar", None)
    return None


def copy_ffmpeg_commands(
    model: _PlannedSource, evals: Sequence[VideoEvaluation], window: object
) -> int:
    """선택 영상의 예정 명령을 줄바꿈으로 복사하고 건수를 반환, 하단 상태 줄에 알림

    - 복사할 명령이 없으면 클립보드를 건드리지 않고 그 사실만 알림
    """
    count = copy_lines_to_clipboard(planned_command_lines(model, evals))
    footer = _status_footer(window)
    if footer is None:
        return count
    footer.set_status_text(COPIED_NOTICE.format(count=count) if count > 0 else NO_COMMAND_NOTICE)
    return count


def show_row_context_menu(
    view: TableContextHost,
    pos: QPoint,
    clicked_ev: VideoEvaluation,
    targets: list[VideoEvaluation],
    to_remove: list[str],
) -> None:
    """테이블 행 우클릭 시 재생, 전후 비교, 화질 분석, 탐색기 열기, 복사, 예외 규칙 제거, 출력 해상도 지정 메뉴 표시"""
    count = len(targets)
    p = get_active_palette()
    parent_widget = view if isinstance(view, QWidget) else None
    # - 인코딩 지정, 인코딩 제외는 컨트롤러가 작업 중 요청을 거절하므로 그때 비활성과 사유를 함께 보여 줌
    blocked_reason = MANUAL_TARGET_BUSY_TIP if _busy_provider is not None and _busy_provider() else ""
    result_policy = view.table_model.config.execution.result_policy
    menu = QMenu(parent_widget.window() if parent_widget is not None else None)
    add_menu_action(
        menu,
        _PLAY_LABEL if count == 1 else _PLAY_MULTI_LABEL.format(count=count),
        lambda: view.play_selected(targets),
        icon_name="play",
        palette=p,
        tooltip=_PLAY_TIP if count == 1 else _PLAY_MULTI_TIP.format(count=count),
    )
    add_menu_action(
        menu,
        _COMPARE_LABEL,
        lambda: _open_row_compare(clicked_ev),
        icon_name=_COMPARE_ICON,
        palette=p,
        tooltip=_COMPARE_TIP,
    )
    add_menu_action(
        menu,
        _FRAME_ANALYSIS_LABEL,
        lambda: _open_row_frame_analysis(targets, crop_only=False),
        icon_name="film",
        palette=p,
        tooltip=_FRAME_ANALYSIS_TIP,
    )
    add_menu_action(
        menu,
        _CROP_SCAN_LABEL,
        lambda: _open_row_frame_analysis(targets, crop_only=True),
        icon_name=_CROP_ICON,
        palette=p,
        tooltip=_CROP_SCAN_TIP,
    )
    add_menu_action(
        menu,
        _REVEAL_LABEL,
        lambda: view.reveal_selected(clicked_ev),
        icon_name="folder",
        palette=p,
        tooltip=_REVEAL_TIP,
    )
    menu.addSeparator()
    add_menu_action(
        menu,
        _COPY_NAMES_LABEL if count == 1 else _COPY_NAMES_MULTI_LABEL.format(count=count),
        lambda: view.copy_selected_names(targets),
        icon_name="copy",
        palette=p,
        tooltip=_COPY_NAMES_TIP if count == 1 else _COPY_NAMES_MULTI_TIP.format(count=count),
    )
    add_menu_action(
        menu,
        _COPY_PATHS_LABEL if count == 1 else _COPY_PATHS_MULTI_LABEL.format(count=count),
        lambda: view.copy_selected_paths(targets),
        icon_name="copy",
        palette=p,
        tooltip=_COPY_PATHS_TIP if count == 1 else _COPY_PATHS_MULTI_TIP.format(count=count),
    )
    copy_commands = add_menu_action(
        menu,
        _COPY_COMMANDS_LABEL if count == 1 else _COPY_COMMANDS_MULTI_LABEL.format(count=count),
        lambda: copy_ffmpeg_commands(view.table_model, targets, parent_widget),
        icon_name="copy",
        palette=p,
        tooltip=_COPY_COMMANDS_TIP if count == 1 else _COPY_COMMANDS_MULTI_TIP.format(count=count),
    )
    # - 활성 여부는 메모리에 있는 선택 상태만으로 정함. 예정 명령 계산은 파일 존재 확인을 하므로
    #   수천 행을 고른 상태에서 메뉴를 열 때 화면 스레드가 멈추지 않도록 복사 실행 때로 미룸
    # - 복사 경로에는 워커 스레드 배관이 없고 표 모델이 인자 열에서 이미 계산해 둔 계획을 재사용하므로
    #   복사할 때 화면 스레드에서 계산하며, 캐시가 빈 행만 그때 확인함
    copy_commands.setEnabled(count > 0)

    if to_remove:
        rem_n = len(to_remove)
        add_menu_action(
            menu,
            _REMOVE_EXCEPTION_LABEL
            if rem_n == 1
            else _REMOVE_EXCEPTION_MULTI_LABEL.format(count=rem_n),
            lambda: view.remove_selected_from_exceptions(targets),
            icon_name="rotate-ccw",
            palette=p,
            tooltip=(
                _REMOVE_EXCEPTION_TIP
                if rem_n == 1
                else _REMOVE_EXCEPTION_MULTI_TIP.format(count=rem_n)
            ),
        )

    menu.addSeparator()
    designation_actions = build_encode_designation_actions(
        menu,
        targets,
        lambda value: view.set_manual_target_for(targets, value),
        p,
        blocked_reason=blocked_reason,
        result_policy=result_policy,
    )
    for act in designation_actions.values():
        menu.addAction(act)
    menu.addSeparator()
    manual_target_menu = menu.addMenu(
        get_icon(_MANUAL_TARGET_ICON, palette=p, size=_MENU_ICON_SIZE), MANUAL_TARGET_MENU_TITLE
    )
    assert manual_target_menu is not None
    # - 인코딩 지정/제외가 이 하위 메뉴 밖으로 나갔으므로 해상도 선택이 그 값을 대체한다는 안내를
    #   메뉴 항목 툴팁과 하위 메뉴 첫 설명 줄에 붙임
    target_menu_action = manual_target_menu.menuAction()
    assert target_menu_action is not None
    target_menu_action.setToolTip(MANUAL_TARGET_MENU_TIP)
    target_menu_action.setStatusTip(MANUAL_TARGET_MENU_TIP)
    fill_manual_target_menu(
        manual_target_menu,
        targets,
        lambda value: view.set_manual_target_for(targets, value),
        on_apply_candidates=lambda: view.table_model.apply_frame_analysis_candidates(targets),
        include_encode_designation=False,
        note_encode_replacement=True,
        intro_tip=MANUAL_TARGET_MENU_TIP,
        blocked_reason=blocked_reason,
        result_policy=result_policy,
    )
    scale_algorithm_menu = menu.addMenu(
        get_icon(_SCALE_ALGORITHM_ICON, palette=p, size=_MENU_ICON_SIZE),
        SCALE_ALGORITHM_MENU_TITLE,
    )
    assert scale_algorithm_menu is not None
    scale_menu_action = scale_algorithm_menu.menuAction()
    assert scale_menu_action is not None
    # - 하위 메뉴를 열면 바로 덮여 호버 툴팁을 읽기 어려우므로 첫 줄에 같은 안내를 둠
    scale_menu_action.setToolTip(SCALE_ALGORITHM_MENU_TIP)
    scale_menu_action.setStatusTip(SCALE_ALGORITHM_MENU_TIP)
    fill_scale_algorithm_menu(
        scale_algorithm_menu,
        targets,
        lambda value: apply_scale_algorithm(targets, value),
        override_of=scale_override_for,
        intro_tip=SCALE_ALGORITHM_MENU_TIP,
        blocked_reason=blocked_reason,
    )
    # - 두 하위 메뉴 밖에 두어 이름과 위치가 출력 해상도뿐 아니라 세 지정을 모두 해제함을 드러냄
    hook = clear_all_hook_of(view)
    clear_act = QAction(menu_text(MANUAL_TARGET_CLEAR_ALL_LABEL, hook.shortcut_key), menu)
    clear_act.setToolTip(MANUAL_TARGET_CLEAR_ALL_TIP)
    clear_act.setStatusTip(MANUAL_TARGET_CLEAR_ALL_TIP)
    clear_act.triggered.connect(lambda _checked=False: hook.trigger())
    menu.addAction(clear_act)
    # - 세 지정은 컨트롤러가 작업 중 요청을 거절하므로 메뉴 막대처럼 비활성과 사유를 함께 보여 줌
    if blocked_reason:
        for busy_act in (target_menu_action, scale_menu_action, clear_act):
            busy_act.setEnabled(False)
            busy_act.setToolTip(blocked_reason)
            busy_act.setStatusTip(blocked_reason)
    menu.addSeparator()
    vr_act = QAction(_VR_PROTECT_LABEL, menu)
    vr_act.setCheckable(True)
    vr_act.setChecked(bool(targets) and all(view.table_model.is_manual_vr(ev.video.filename) for ev in targets))
    vr_act.setToolTip(_VR_PROTECT_TIP)
    vr_act.setStatusTip(_VR_PROTECT_TIP)
    vr_act.toggled.connect(lambda checked: view.table_model.toggle_manual_vr(targets, checked))
    menu.addAction(vr_act)
    crop_act = QAction(_CROP_EXCLUDE_LABEL, menu)
    crop_act.setCheckable(True)
    crop_act.setChecked(
        bool(targets) and all(view.table_model.is_crop_excluded(ev.video.filename) for ev in targets)
    )
    crop_act.setToolTip(_CROP_EXCLUDE_TIP)
    crop_act.setStatusTip(_CROP_EXCLUDE_TIP)
    crop_act.toggled.connect(lambda checked: view.table_model.toggle_crop_exclusion(targets, checked))
    menu.addAction(crop_act)

    vp = view.viewport()
    if vp is not None:
        # - 상태 표시줄이 없는 창에서도 항목 설명이 호버 툴팁으로 보이도록 메뉴와 하위 메뉴에 모두 켬
        enable_menu_tooltips(menu)
        menu.exec(vp.mapToGlobal(pos))
    # - 메뉴 실행이 끝나면 지워 창 아래에 자식이 쌓이지 않게 함
    menu.deleteLater()

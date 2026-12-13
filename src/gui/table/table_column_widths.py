"""테이블 열 폭 상태, 지연 내용 폭 재계산과 이름 열 자동 채움 모듈

- 열 폭 기억, 사용자 조절 표시, 재계산 타이머를 한 협력 객체가 소유해 뷰는 공개 메서드만 위임
- 뷰 파괴 시 타이머와 신호 연결이 함께 정리되도록 뷰를 Qt 부모로 둠
"""

from __future__ import annotations

from typing import Protocol

from PyQt6.QtCore import QObject, QTimer
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QWidget

from src.gui.table.column_sizing import (
    DEFAULT_COL_ORDER,
    DEFAULT_HIDDEN_COLS,
    MIN_COL_WIDTHS,
    TextWidthCache,
    measure_column_content_widths,
    measure_name_content_width,
)
from src.gui.table.filter_header_view import FilterHeaderView
from src.gui.table.table_model import VideoTableModel


class ColumnWidthHost(Protocol):
    """열 폭 컨트롤러가 쓰는 표 뷰 공개 인터페이스"""

    table_model: VideoTableModel
    filter_header: FilterHeaderView

    def font(self) -> QFont:
        """표의 기본 글꼴 반환"""
        ...

    def isColumnHidden(self, column: int, /) -> bool:
        """지정 열 숨김 여부 반환"""
        ...

    def columnWidth(self, column: int, /) -> int:
        """지정 열의 현재 폭 반환"""
        ...

    def setColumnWidth(self, column: int, width: int, /) -> None:
        """지정 열의 폭 설정"""
        ...

    def setColumnHidden(self, column: int, hide: bool, /) -> None:
        """지정 열 숨김 상태 전환"""
        ...

    def viewport(self) -> QWidget | None:
        """표 내용이 그려지는 뷰포트 반환"""
        ...

    def isVisible(self) -> bool:
        """표가 화면에 보이는지 여부 반환"""
        ...


class TableColumnWidthController(QObject):
    """열 폭 상태와 지연 재계산, 이름 열 자동 채움을 소유하는 협력 객체"""

    def __init__(self, host: ColumnWidthHost, parent: QObject) -> None:
        super().__init__(parent)
        self._host = host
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
        host.filter_header.sectionResized.connect(self._on_header_section_resized)
        host.table_model.modelReset.connect(self.schedule_refresh)
        host.table_model.data_source_changed.connect(self.schedule_refresh)

    def _set_col_width_programmatic(self, col_idx: int, width: int) -> None:
        if width > 0:
            self._last_col_widths[col_idx] = width
        if self._host.isColumnHidden(col_idx):
            return
        self._programmatic_col_resize = True
        try:
            self._host.setColumnWidth(col_idx, width)
        finally:
            self._programmatic_col_resize = False

    def column_width_for_state(self, col_idx: int) -> int:
        """저장, 복원에 쓸 열 폭, 숨긴 열은 숨기기 전에 기억한 0 초과 폭"""
        if self._host.isColumnHidden(col_idx):
            return self._last_col_widths.get(col_idx, 0)
        return self._host.columnWidth(col_idx)

    def restore_column_width(self, col_idx: int, width: int) -> None:
        """저장된 0 초과 열 폭을 적용하고, 숨긴 열은 다시 펼 때 쓸 폭으로 기억"""
        if width <= 0:
            return
        if self._host.isColumnHidden(col_idx):
            self._last_col_widths[col_idx] = width
        elif self._host.columnWidth(col_idx) != width:
            self._set_col_width_programmatic(col_idx, width)

    def before_column_hidden_change(self, col_idx: int, hidden: bool) -> tuple[bool, int]:
        """열 숨김 전환 직전에 폭을 기억하고 (이전 숨김 여부, 기억한 폭)을 반환"""
        was_hidden = self._host.isColumnHidden(col_idx)
        remembered = self._last_col_widths.get(col_idx, 0)
        if hidden and not was_hidden and (width := self._host.columnWidth(col_idx)) > 0:
            self._last_col_widths[col_idx] = width
        return was_hidden, remembered

    def after_column_hidden_change(
        self, col_idx: int, hidden: bool, was_hidden: bool, remembered: int
    ) -> None:
        """열 숨김 전환 뒤 재측정을 예약하고, 다시 펼친 열은 기억한 폭으로 복원"""
        self._width_timer.start()
        if (
            not hidden
            and was_hidden
            and remembered > 0
            and self._host.columnWidth(col_idx) != remembered
        ):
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

    def schedule_refresh(self) -> None:
        """행 구성이나 값이 바뀌면 내용 기준 열 폭을 다시 재도록 예약

        - 같은 파일명 목록의 제자리 갱신은 이름 열 폭을 기억한 값으로 그대로 씀
        """
        if self._host.table_model.name_list_changed:
            self._name_content_width = None
        self._width_timer.start()

    def _refresh_content_widths(self) -> None:
        self._content_widths = measure_column_content_widths(
            self._host.table_model,
            self._host.font(),
            self._text_widths,
            is_hidden=self._host.isColumnHidden,
        )
        self._apply_column_widths()
        self.fit_name_column_to_contents()

    def _apply_column_widths(self) -> None:
        """열별 최소 폭과 내용 폭 중 큰 값을 적용하고 사용자가 조절한 열은 현재 폭 이상을 유지"""
        for col in range(self._host.table_model.columnCount()):
            if col == VideoTableModel.COL_NAME:
                continue
            floor = max(MIN_COL_WIDTHS.get(col, 0), self._content_widths.get(col, 0))
            target = (
                max(floor, self.column_width_for_state(col))
                if col in self._user_resized_cols
                else floor
            )
            if self._host.columnWidth(col) != target:
                self._set_col_width_programmatic(col, target)

    def keep_restored_column_widths(self) -> None:
        """저장된 헤더 상태로 복원한 열 폭을 사용자 조절 폭으로 간주해 데이터 로드 시 보존"""
        self._user_resized_cols = set(
            range(self._host.table_model.columnCount())
        ) - {VideoTableModel.COL_NAME}

    def _measure_name_content_width(self) -> int:
        # 행 수에 비례하는 측정이라 데이터 로드 시에만 갱신하고 리사이즈에서는 캐시를 재사용
        if self._name_content_width is None:
            self._name_content_width = measure_name_content_width(
                self._host.table_model, self._host.font(), self._text_widths
            )
        return self._name_content_width

    def _calc_viewport_fill_name_width(self) -> int:
        vp = self._host.viewport()
        if vp is None or not self._host.isVisible():
            return 0
        vp_w = vp.width()
        if vp_w <= 0:
            return 0
        other_w = sum(
            self._host.columnWidth(c)
            for c in range(self._host.table_model.columnCount())
            if c != VideoTableModel.COL_NAME and not self._host.isColumnHidden(c)
        )
        return max(vp_w - other_w, 0)

    def fit_name_column_to_contents(self, *, force: bool = False) -> int:
        """파일명 길이와 창 뷰포트 남는 너비에 맞춰 이름 열 너비를 자동 조정"""
        if self._in_fit_name_col or (self._user_resized_name_col and not force):
            return self._host.columnWidth(VideoTableModel.COL_NAME)

        self._in_fit_name_col = True
        try:
            content_w = self._measure_name_content_width()
            fill_w = self._calc_viewport_fill_name_width()
            target_w = max(content_w, fill_w)
            if self._host.columnWidth(VideoTableModel.COL_NAME) != target_w:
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
        header = self._host.filter_header
        self._programmatic_col_resize = True
        try:
            for target_visual, logical_idx in enumerate(DEFAULT_COL_ORDER):
                current_visual = header.visualIndex(logical_idx)
                if current_visual != target_visual:
                    header.moveSection(current_visual, target_visual)
            for col_idx in range(self._host.table_model.columnCount()):
                self._host.setColumnHidden(col_idx, col_idx in DEFAULT_HIDDEN_COLS)
        finally:
            self._programmatic_col_resize = False
        self._apply_column_widths()
        self.fit_name_column_to_contents(force=True)

    def has_user_resized_columns(self) -> bool:
        """사용자가 직접 조절했거나 저장값을 복원한 열이 있는지(이름 열 포함)"""
        return self._user_resized_name_col or bool(self._user_resized_cols)

    def clear_user_resize_flags(self) -> None:
        """사용자 조절 표시를 모두 지움(열 폭 자체는 그대로 둠)"""
        self._user_resized_name_col = False
        self._user_resized_cols.clear()

    def sync_name_column_user_resize_from_current(self) -> None:
        """저장된 헤더 상태 복원 직후 이름 열의 창 너비 자동 채움 상태를 복구"""
        # 이전 해상도, DPI에서 자동 확장된 이름 열 너비를 수동 고정으로 오인하면 오른쪽 여백이 생김
        self._user_resized_name_col = False

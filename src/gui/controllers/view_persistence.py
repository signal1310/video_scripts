"""메인 창과 표의 표시 상태(지오메트리, 열 배치, 시작 위치, 선택)를 설정에 저장하는 모듈

- 인코딩 임시 보기 중에는 임시 화면 값이 평소 보기 설정을 덮지 않도록 지오메트리만 저장
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from PyQt6.QtWidgets import QMainWindow

from src.core.models import SummaryReport
from src.core.settings.app_state import AppState
from src.gui.table.column_presets import store_preset_layout
from src.gui.table.table_viewport_restore import capture_viewport_state
from src.gui.window_layout import export_top_area_collapsed, export_window_ui_state

if TYPE_CHECKING:
    from src.gui.table.video_table_view import VideoTableView


class ViewPersistenceSession(Protocol):
    """표시 상태 저장이 쓰는 세션의 상태와 저장 동작. 세션 모듈을 가져오지 않아 순환을 막음"""

    state: AppState

    @property
    def view_override_active(self) -> bool:
        """임시 보기라 표시 관련 설정 저장을 잠근 상태인지"""
        ...

    def persist(self) -> None:
        """통합 설정 상태를 디스크에 저장"""
        ...

    def save_current_selection(self, report: SummaryReport | None, table_view: VideoTableView) -> None:
        """지금 선택한 파일명을 작업 폴더 선택 DB에 기록"""
        ...


def save_window_state(
    session: ViewPersistenceSession,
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
    session.state.ui.layout.window_geometry = geom_b64
    session.state.ui.layout.top_area_collapsed = export_top_area_collapsed(window)
    if session.view_override_active:
        session.persist()
        return
    # - 활성 프리셋 배치에도 현재 배치를 남겨 다음 실행에서 그 프리셋을 고르면 같은 배치가 나오게 함
    #   프리셋 기본 배치 그대로면 저장 키를 두지 않아 초기화한 상태가 종료 때 되살아나지 않음
    store_preset_layout(table_view, session.state.ui.layout, session.state.ui.layout.column_preset)
    # - 빈 표에서는 맨 위 행이 없으므로 이전에 저장한 위치를 유지
    if (top := table_view.top_visible_row_key()) is not None:
        session.state.ui.layout.table_top_filename, session.state.ui.layout.table_top_row = top
    left, current = capture_viewport_state(table_view)
    session.state.ui.layout.table_left_scroll = left
    session.state.ui.layout.table_current_filename = current
    session.save_current_selection(report, table_view)
    session.persist()


__all__ = ["save_window_state"]

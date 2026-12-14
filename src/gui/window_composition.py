"""메인 창 생성 중 표와 미리 보기의 배선을 조립하는 모듈

- 창이 만든 실제 부품만 받고 창 전체를 넘기지 않음
- 연결 순서는 메인 창 생성 시점의 기존 순서를 유지
"""

from collections.abc import Callable

from src.gui.preview.preview_controller import PreviewController
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from src.gui.widgets.filter_bar import FilterTuningBar


def connect_table_filters(
    filter_bar: FilterTuningBar,
    proxy_model: VideoSortFilterProxyModel,
    table_model: VideoTableModel,
    *,
    refresh_summary: Callable[[], None],
    on_column_filters_changed: Callable[[], None],
    sync_sort_keys: Callable[[], None],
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
        refresh_summary()

    filter_bar.clear_column_filters_requested.connect(proxy_model.clear_all_column_filters)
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

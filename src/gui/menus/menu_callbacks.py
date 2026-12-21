"""메뉴바 액션에 연결할 메인 창 콜백 계약 데이터클래스 모듈"""

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import pyqtBoundSignal

from src.core.encode.encode_start_state import StartState
from src.core.models import VideoEvaluation


@dataclass
class MenuBarCallbacks:
    """전체 기능 메뉴바 액션에 바인딩할 메인 창 콜백 모음"""

    on_browse_dir: Callable[[], None]
    on_select_recent_dir: Callable[[str], None]
    on_clear_recent_dirs: Callable[[], None]
    on_open_explorer: Callable[[], None]
    on_export_csv: Callable[[], None]
    on_close_window: Callable[[], None]
    on_focus_search: Callable[[], None]
    on_reset_filters: Callable[[], None]
    on_open_exception_editor: Callable[[], None]
    on_open_tuner: Callable[[], None]
    on_open_settings: Callable[[], None]
    on_set_theme_mode: Callable[[str], None]
    on_reset_columns: Callable[[], None]
    on_show_logs: Callable[[], None]
    on_shortcut_analyze: Callable[[], None]
    on_analyze_fast: Callable[[], None]
    on_analyze_full: Callable[[], None]
    on_cancel: Callable[[], None]
    on_play_selected: Callable[[], None]
    on_preview_selected: Callable[[], None]
    on_reveal_selected: Callable[[], None]
    on_copy_selected_names: Callable[[], None]
    on_copy_selected_paths: Callable[[], None]
    on_add_selected_exception: Callable[[], None]
    on_remove_selected_exception: Callable[[], None]
    on_show_help: Callable[[], None]
    on_open_data_cleanup: Callable[[], None]
    on_set_manual_target: Callable[[str | None], object]
    on_clear_manual_targets: Callable[[], None]
    get_selected_evaluations: Callable[[], list[VideoEvaluation]]
    on_set_scale_algorithm: Callable[[str | None], object] | None = None
    # - 파일명 -> 직접 지정한 크기 조절 방식. 선택 행의 체크 상태를 정하는 데 씀
    get_scale_algorithm_override: Callable[[str], str | None] | None = None
    on_reset_sort: Callable[[], None] | None = None
    get_column_visibility: Callable[[], list[tuple[int, str, bool, bool]]] | None = None
    on_set_column_visible: Callable[[int, bool], None] | None = None
    on_set_analyze_mode: Callable[[str], None] | None = None
    on_undo: Callable[[], None] | None = None
    on_redo: Callable[[], None] | None = None
    on_restore_selection: Callable[[], None] | None = None
    on_redo_selection: Callable[[], None] | None = None
    on_open_shortcuts: Callable[[], None] | None = None
    on_add_dir: Callable[[], None] | None = None
    on_toggle_recursive: Callable[[bool], None] | None = None
    on_open_preview_settings: Callable[[], None] | None = None
    on_start_encode: Callable[[], None] | None = None
    on_open_encode_settings: Callable[[], None] | None = None
    get_encode_state: Callable[[], StartState] | None = None
    get_result_policy: Callable[[], str] | None = None
    on_select_column_preset: Callable[[str], None] | None = None
    on_fit_all_columns: Callable[[], None] | None = None
    on_set_compact_table: Callable[[bool], None] | None = None
    on_reset_column_preset: Callable[[], None] | None = None
    # - 파일 메뉴의 새로고침과 전후 비교 항목이 같은 동작을 부르도록 메인 창이 채움
    on_refresh_folder: Callable[[], None] | None = None
    on_compare_selected: Callable[[], None] | None = None
    # - 일반 분석, 화질 분석, 인코딩 배치 중 직접 지정 메뉴 잠금을 판정하는 공용 작업 상태 조회
    get_manual_target_busy: Callable[[], bool] | None = None
    # - 열 프리셋 키 -> 표시 이름, menus가 table 계층을 임포트하지 않도록 호출자가 채움
    column_presets: dict[str, str] | None = None


@dataclass(frozen=True, slots=True)
class WindowMenuActions:
    """창 수명, 설정 화면, 작업 폴더를 다루는 메뉴 명령 묶음"""

    on_select_recent_dir: Callable[[str], None]
    on_clear_recent_dirs: Callable[[], None]
    on_close_window: Callable[[], object]
    on_set_theme_mode: Callable[[str], None]
    on_show_help: Callable[[], None]
    on_open_data_cleanup: Callable[[], None]
    on_open_tuner: Callable[[], None]
    on_refresh_folder: Callable[[], None]
    on_open_settings: Callable[[], None] | None = None
    on_set_analyze_mode: Callable[[str], None] | None = None


@dataclass(frozen=True, slots=True)
class SelectionMenuActions:
    """선택 행의 재생, 복사, 예외, 직접 지정, 비교 명령 묶음"""

    on_play_selected: Callable[[], None]
    on_preview_selected: Callable[[], None]
    on_reveal_selected: Callable[[], object]
    on_copy_selected_names: Callable[[], None]
    on_copy_selected_paths: Callable[[], None]
    on_add_selected_exception: Callable[[], None]
    on_remove_selected_exception: Callable[[], None]
    on_set_manual_target: Callable[[str | None], object]
    on_clear_manual_targets: Callable[[], None]
    get_selected_evaluations: Callable[[], list[VideoEvaluation]]
    on_compare_selected: Callable[[], None]
    on_set_scale_algorithm: Callable[[str | None], object] | None = None
    get_scale_algorithm_override: Callable[[str], str | None] | None = None
    on_open_preview_settings: Callable[[], None] | None = None


@dataclass(frozen=True, slots=True)
class DisplayMenuActions:
    """표의 정렬, 열 표시, 열 프리셋, 맞춤 명령 묶음"""

    on_reset_columns: Callable[[], None]
    on_reset_sort: Callable[[], None] | None = None
    get_column_visibility: Callable[[], list[tuple[int, str, bool, bool]]] | None = None
    on_set_column_visible: Callable[[int, bool], None] | None = None
    on_select_column_preset: Callable[[str], None] | None = None
    on_fit_all_columns: Callable[[], None] | None = None
    on_set_compact_table: Callable[[bool], None] | None = None
    on_reset_column_preset: Callable[[], None] | None = None


@dataclass(frozen=True, slots=True)
class TableCommandPorts:
    """표 명령 슬롯이 쓰는 작업 상태 확인, 상태 문구, 누락 안내 통로"""

    is_busy: Callable[[], bool]
    set_status_text: Callable[[str], None]
    file_notice: pyqtBoundSignal


def table_command_slot(
    ports: TableCommandPorts,
    action: Callable[[], int | None],
    status_template: str,
    *,
    require_idle: bool = False,
    zero_status: str = "",
    keep_notice: bool = False,
) -> Callable[[], None]:
    """표 명령의 실행 개수를 상태 문구로 바꾸는 메뉴 슬롯 생성

    - require_idle이면 작업 중에는 실행하지 않음
    - keep_notice이면 표가 작업 중에 내는 누락 안내를 모아 성공 문구와 함께 남김
    """

    def _invoke() -> None:
        if require_idle and ports.is_busy():
            return
        notices: list[str] = []
        if keep_notice:
            ports.file_notice.connect(notices.append)
        try:
            count = action()
        finally:
            if keep_notice:
                ports.file_notice.disconnect(notices.append)
        if count is None:
            return
        if count > 0:
            text = status_template.format(count)
            ports.set_status_text(f"{text} {notices[-1]}" if notices else text)
        elif zero_status:
            ports.set_status_text(zero_status)

    return _invoke


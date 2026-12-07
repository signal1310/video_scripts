"""메뉴바 액션에 연결할 메인 창 콜백 계약 데이터클래스 모듈"""

from collections.abc import Callable
from dataclasses import dataclass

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
    on_force_reanalyze: Callable[[], None]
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
    on_frame_analysis_selected: Callable[[], None] | None = None
    on_frame_analysis_all: Callable[[], None] | None = None
    on_select_column_preset: Callable[[str], None] | None = None
    on_fit_all_columns: Callable[[], None] | None = None
    on_set_compact_table: Callable[[bool], None] | None = None
    on_reset_column_preset: Callable[[], None] | None = None
    # - 파일 메뉴의 새로고침과 화질 비교 항목이 같은 동작을 부르도록 메인 창이 채움
    on_refresh_folder: Callable[[], None] | None = None
    on_compare_selected: Callable[[], None] | None = None
    # - 열 프리셋 키 -> 표시 이름, menus가 table 계층을 임포트하지 않도록 호출자가 채움
    column_presets: dict[str, str] | None = None

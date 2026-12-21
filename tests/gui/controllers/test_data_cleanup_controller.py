"""데이터 정리 컨트롤러의 실행 중 차단, 미리보기, 범주별 초기화와 결과 문구 검증

- 메인 창 구성 요소는 최소 대역 객체로 바꾸고, 저장 데이터 서비스는 대역이나 임시 경로로 격리
- 대화상자는 열림 여부와 선택 요청만 대역으로 확인하고 실제 저장 데이터는 건드리지 않음
"""

import os
import sqlite3
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Mapping, Sequence
from typing import cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QWidget

from src.core.config import EncodeConfig, ExecutionConfig, ThresholdsConfig
from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.encode.encode_fingerprint import EncodeFingerprint
from src.core.encode.encode_state import EncodeState
from src.core.models import VideoProps
from src.core.settings.state_codec import (
    AppState,
    filter_state_from_dict,
    filter_state_to_dict,
)
from src.core.settings.ui_state import (
    GROUP_BY_FOLDER,
    ColumnFilterSnapshot,
    UiFilterState,
)
from src.gui.controllers import cleanup_storage as storage_module
from src.gui.controllers import cleanup_ui_resets as ui_resets_module
from src.gui.controllers import data_cleanup_controller as controller_module
from src.gui.controllers.data_cleanup_controller import (
    ANALYSIS_BUSY_TEXT,
    CLEANUP_BUSY_TEXT,
    CLEANUP_ERROR_TEXT,
    CLEANUP_ERROR_TITLE,
    ENCODE_BUSY_TEXT,
    FAILURE_HEADER_TEXT,
    FRAME_BUSY_TEXT,
    NOTHING_DONE_TEXT,
    RESULT_TITLE,
    CleanupWindowPort,
    DataCleanupController,
    result_text,
)
from src.service.analysis_probe_repository import StoredEntry
from src.service.analysis_store import AnalysisStore
from src.service.analysis_work_records import (
    VIEW_STATE_CHIP_FILTERS_KEY,
    VIEW_STATE_FOCUS_FILENAME_KEY,
    VIEW_STATE_TOP_FILENAME_KEY,
    VIEW_STATE_VIEW_FILTERS_KEY,
)
from src.service.data_cleanup_service import (
    ALL_CLEANUP_ITEM_KEYS,
    STORAGE_CLEANUP_ITEM_KEYS,
    UI_RESET_CLEANUP_ITEM_KEYS,
    CleanupItemKey,
    CleanupItemPreview,
    CleanupPlanResult,
    CleanupScope,
)
from src.service.encode.encode_history import EncodeHistory, NewItem
from src.service.encode.encode_output_history import EncodeOutputHistory
from src.service.frame_analysis.frame_analysis_record import FrameAnalysisRecord
from src.service.frame_analysis.frame_analysis_store import FrameAnalysisStore
from src.service.session import normalize_root_key
from tests._gui_helpers import wait_until

_APP = QApplication.instance() or QApplication([])
THREAD_WAIT_MS: int = 5_000
ROOT: str = os.path.join(os.sep, "work")
DEFAULT_COL_ORDER: tuple[int, ...] = (0, 1, 2, 3)
DEFAULT_HIDDEN_COLS: frozenset[int] = frozenset({4})
COLUMN_COUNT: int = 5
SIZE_BYTES: int = 3 * 1024 * 1024
ROW_SIZE: int = 100
ROW_MTIME: int = 1
_PROPS = VideoProps(
    filename="clip.mp4",
    width=1920,
    height=1080,
    rotate_type=0,
    fps=30.0,
    vid_kbps=4000,
    aud_kbps=128,
    vid_size_MB=300.0,
    duration=600.0,
    codec="hevc",
)


def _stored(filename: str) -> StoredEntry:
    """분석 캐시에 넣을 동명 파일 행"""
    return StoredEntry(filename, ROW_SIZE, ROW_MTIME, "f" * 32, _PROPS)


def _frame_record(filename: str) -> FrameAnalysisRecord:
    """화질 분석 캐시에 넣을 동명 파일 행"""
    return FrameAnalysisRecord(
        filename=filename,
        filesize_bytes=ROW_SIZE,
        mtime_ns=ROW_MTIME,
        active_width=1080,
        active_height=1080,
        active_x=420,
        active_y=0,
        has_black_bars=True,
        metric_used="vmaf",
        vmaf_model="vmaf_v0.6.1",
        tier_scores=(),
        candidate_tier="1080p",
        valid_segments=9,
        total_segments=9,
        unmeasurable=False,
        is_vr_protected=False,
        measured_at="2026-01-01T00:00:00Z",
        analysis_version=1,
    )


class _Header:
    """열 순서를 기억하는 표 머리글 대역"""

    def __init__(self) -> None:
        self.order: list[int] = list(DEFAULT_COL_ORDER)

    def visualIndex(self, col: int) -> int:
        """열의 화면 위치"""
        return self.order.index(col)

    def moveSection(self, from_index: int, to_index: int) -> None:
        """열 한 개를 다른 위치로 옮김"""
        col = self.order.pop(from_index)
        self.order.insert(to_index, col)


class _SearchEdit:
    """검색 입력 대역"""

    def __init__(self) -> None:
        self._text: str = ""

    def text(self) -> str:
        """현재 검색어"""
        return self._text

    def clear(self) -> None:
        """검색어 지우기"""
        self._text = ""


class _GroupModel:
    """행 묶기 프록시 대역. 묶기 키와 펼치기, 되돌리기만 흉내 냄"""

    def __init__(self) -> None:
        self.group_by: str = ""
        self.expanded: int = 0
        self.applied: list[str] = []

    def expand_all_groups(self) -> None:
        """모든 그룹 펼치기 횟수 기록"""
        self.expanded += 1

    def set_group_by(self, group_by: str) -> None:
        """적용한 묶기 키 기록"""
        self.group_by = group_by
        self.applied.append(group_by)


class _TableView:
    """표 뷰 대역. 열 순서, 숨김, 정렬 초기화만 흉내 냄"""

    DEFAULT_COL_ORDER = DEFAULT_COL_ORDER
    DEFAULT_HIDDEN_COLS = DEFAULT_HIDDEN_COLS

    def __init__(self) -> None:
        self.filter_header = _Header()
        self.hidden: set[int] = set(DEFAULT_HIDDEN_COLS)
        self.reset_calls: int = 0
        self.name_fit_calls: list[bool] = []
        self.group_model = _GroupModel()
        self.user_resized_name_col: bool = False
        self.user_resized_cols: set[int] = set()

    def has_user_resized_columns(self) -> bool:
        """사용자 조절 표시 보유 여부"""
        return self.user_resized_name_col or bool(self.user_resized_cols)

    def clear_user_resize_flags(self) -> None:
        """사용자 조절 표시 지우기"""
        self.user_resized_name_col = False
        self.user_resized_cols.clear()

    def isColumnHidden(self, col: int) -> bool:
        """열 숨김 여부"""
        return col in self.hidden

    def setColumnHidden(self, col: int, hidden: bool) -> None:
        """열 숨김 설정"""
        if hidden:
            self.hidden.add(col)
        else:
            self.hidden.discard(col)

    def reset_table_sort(self) -> None:
        """정렬 초기화 횟수 기록"""
        self.reset_calls += 1

    def fit_name_column_to_contents(self, force: bool = False) -> None:
        """이름 열 맞춤 호출 기록"""
        self.name_fit_calls.append(force)

    def columnWidth(self, col: int) -> int:
        """열 폭"""
        return 100


class _TableModel:
    """표 모델 대역"""

    def __init__(self) -> None:
        self.encode_books: list[object] = []

    def columnCount(self) -> int:
        """열 개수"""
        return COLUMN_COUNT

    def set_encode_book(self, book: object) -> None:
        """인코딩 기록 반영 기록"""
        self.encode_books.append(book)


class _ProxyModel:
    """프록시 모델 대역"""

    def __init__(self) -> None:
        self.sort_stack: list[object] = []
        self.filter_active: bool = False
        self.cleared: int = 0
        self.review_only: bool = False
        self.review_calls: list[bool] = []

    def is_any_filter_active(self) -> bool:
        """검색어, 열 필터, 여백 확인 필요 칩 중 하나라도 켜졌는지"""
        return self.filter_active or self.review_only

    def clear_all_column_filters(self) -> None:
        """열 필터 지우기 횟수 기록"""
        self.cleared += 1

    def set_review_only(self, enabled: bool) -> None:
        """여백 확인 필요 보기 필터 적용 기록"""
        self.review_only = enabled
        self.review_calls.append(enabled)

    def reset_chip_filters(self) -> None:
        """두 칩 필터와 고정 행을 함께 끔"""
        self.review_only = False


class _FilterBar:
    """필터 바 대역"""

    def __init__(self) -> None:
        self.search_edit = _SearchEdit()
        self.compact: bool = False
        self.exception_tokens: list[str] = []
        self.disabled_exception_count: int = -1
        self.row_group: tuple[str, str, int] | None = None
        self.chip_filters_cleared: int = 0

    def clear_chip_filters(self) -> None:
        """두 필터 칩 해제 횟수 기록"""
        self.chip_filters_cleared += 1

    def set_row_group(self, group_by: str, *, label: str, count: int) -> None:
        """행 묶기 버튼 글자 반영"""
        self.row_group = (group_by, label, count)

    def is_compact(self) -> bool:
        """좁게 보기 여부"""
        return self.compact

    def set_exception_tokens(self, tokens: list[str]) -> None:
        """예외 토큰 반영"""
        self.exception_tokens = tokens

    def set_disabled_exception_count(self, count: int) -> None:
        """비활성 예외 개수 반영"""
        self.disabled_exception_count = count


class _TopArea:
    """상단 접기 영역 대역"""

    def __init__(self) -> None:
        self.collapsed: bool = True

    def set_collapsed(self, collapsed: bool) -> None:
        """접힘 상태 반영"""
        self.collapsed = collapsed


class _PathEdit:
    """작업 폴더 입력 대역"""

    def __init__(self, text: str = ROOT) -> None:
        self._text = text

    def text(self) -> str:
        """입력된 경로"""
        return self._text


class _HeaderBar:
    """상단 머리글 대역"""

    def __init__(self) -> None:
        self.path_edit = _PathEdit()


class _Menu:
    """메뉴 컨트롤러 대역"""

    def __init__(self) -> None:
        self.refresh_calls: int = 0

    def refresh_encode_state(self) -> None:
        """인코딩 상태 갱신 횟수 기록"""
        self.refresh_calls += 1


class _FrameAnalysis:
    """화질 분석 컨트롤러 대역"""

    def __init__(self) -> None:
        self.is_running: bool = False
        self.reload_calls: int = 0

    def reload_cached(self) -> None:
        """캐시 결과 다시 읽기 횟수 기록"""
        self.reload_calls += 1


class _EncodeBook:
    """폐기 기록부 대역. 실제 메모리 기록부에 범위를 넘겨 동작도 확인"""

    def __init__(self) -> None:
        self.cleared: int = 0
        self.roots: list[tuple[str, ...] | None] = []
        self.book = EncodeBatchBook()

    def clear_discarded(self, roots: Sequence[str] | None = None) -> None:
        """폐기 기록 비우기 횟수와 범위 기록"""
        self.cleared += 1
        self.roots.append(None if roots is None else tuple(roots))
        self.book.clear_discarded(roots)


class _Encode:
    """인코딩 조율자 대역"""

    def __init__(self) -> None:
        self.is_running: bool = False
        self.is_retrying: bool = False
        self.book = _EncodeBook()

    @property
    def is_busy(self) -> bool:
        """배치나 교체 대기 재시도 실행 여부"""
        return self.is_running or self.is_retrying


class _Classifier:
    """분류기 대역"""

    def __init__(self) -> None:
        self.invalidated: int = 0
        self.configs: list[object] = []
        self.recursive: list[bool] = []
        self.exception_tokens: list[list[str]] = []

    def invalidate_cache(self) -> None:
        """캐시 무효화 횟수 기록"""
        self.invalidated += 1

    def set_config(self, config: object) -> None:
        """반영된 설정 기록"""
        self.configs.append(config)

    def set_recursive(self, enabled: bool) -> None:
        """하위 폴더 재귀 설정 기록"""
        self.recursive.append(enabled)

    def set_exception_tokens(self, tokens: list[str]) -> None:
        """예외 토큰 기록"""
        self.exception_tokens.append(tokens)


class _Load:
    """로드 협력 객체 대역"""

    def current_root_dir(self, typed: str) -> str:
        """작업 폴더 경로"""
        return typed


class _Session:
    """세션 조율자 대역"""

    def __init__(self, state: AppState) -> None:
        self.state = state
        self.load = _Load()
        self.classifier: _Classifier | None = _Classifier()
        self.view_override_active: bool = False
        self.persist_calls: int = 0
        self.attach_calls: int = 0
        self.reload_calls: int = 0
        self.selection_clears: int = 0
        self.recent_clears: list[tuple[object, str]] = []
        self.sync_calls: list[object] = []

    @property
    def view_filters(self) -> object:
        """현재 폴더 필터 상태"""
        return self.state.ui.filters

    def reset_view_filters(self) -> None:
        """현재 폴더 필터와 묶기 상태를 기본값으로 되돌림"""
        filters = self.state.ui.filters
        filters.search = ""
        filters.columns = {}
        filters.sort_keys = []
        filters.group_by = ""
        filters.collapsed_groups = {}

    def persist(self) -> None:
        """상태 저장 횟수 기록"""
        self.persist_calls += 1

    def attach_manual_targets(self) -> None:
        """직접 지정 다시 연결 횟수 기록"""
        self.attach_calls += 1

    def reload_manual_targets(self) -> None:
        """직접 지정 다시 읽기 횟수 기록"""
        self.reload_calls += 1
        self.state.ui.manual_target_tiers = {}
        self.attach_calls += 1

    def clear_saved_selections(self) -> None:
        """선택 기억 비우기 횟수 기록"""
        self.selection_clears += 1

    def clear_recent_dirs(self, menu: object, path: str) -> None:
        """최근 폴더 비우기 기록"""
        self.recent_clears.append((menu, path))

    def sync_classifier_and_table(self, filter_bar: object, table_model: object, config: object) -> None:
        """분류기와 표 동기화 기록"""
        self.sync_calls.append(config)


class _TableDisplay:
    """표 표시 조율자 대역"""

    def __init__(self) -> None:
        self.compact_calls: list[bool] = []
        self.sync_calls: int = 0

    def set_compact(self, compact: bool) -> None:
        """좁게 보기 반영"""
        self.compact_calls.append(compact)

    def sync_preset(self) -> None:
        """프리셋 표시 동기화 횟수 기록"""
        self.sync_calls += 1


class _Shortcuts:
    """단축키 컨트롤러 대역"""

    def __init__(self) -> None:
        self.applied: list[dict[str, str]] = []

    def apply_shortcuts(self, keys: dict[str, str]) -> None:
        """적용된 단축키 기록"""
        self.applied.append(keys)


class _Theme:
    """테마 관리자 대역"""

    def __init__(self) -> None:
        self.modes: list[str] = []

    def set_mode(self, mode: str) -> None:
        """설정된 테마 모드 기록"""
        self.modes.append(mode)


class _TaskRunner:
    """작업 실행기 대역"""

    def __init__(self) -> None:
        self.running: bool = False

    def is_running(self) -> bool:
        """분석 실행 여부"""
        return self.running


class _PreviewWindow:
    """열린 미리 보기 창 대역"""

    def __init__(self, owner: "_Preview") -> None:
        self._owner = owner

    def refresh_stage_style(self) -> None:
        """무대 스타일 새로 고침 횟수 기록"""
        self._owner.stage_refreshes += 1


class _Preview:
    """미리 보기 컨트롤러 대역. 내장 창과 무대 스타일 새로 고침 요청만 흉내 냄"""

    def __init__(self) -> None:
        self.stage_refreshes: int = 0
        self.builtin_window: _PreviewWindow | None = None

    def make_window(self) -> _PreviewWindow:
        """열린 미리 보기 창을 붙임"""
        self.builtin_window = _PreviewWindow(self)
        return self.builtin_window


class _Window:
    """메인 창 대역. 컨트롤러가 이름으로 찾는 비공개 구성 요소까지 제공"""

    def __init__(self, state: AppState | None = None) -> None:
        self._session = _Session(state or AppState())
        self._encode = _Encode()
        self._theme_mgr = _Theme()
        self._preview = _Preview()
        self.re_evaluate_calls: int = 0
        self.clear_analysis_view_calls: int = 0
        self.sync_calls: int = 0
        self.status_texts: list[str] = []
        self.table_view = _TableView()
        self.table_model = _TableModel()
        self.proxy_model = _ProxyModel()
        self.filter_bar = _FilterBar()
        self.top_area = _TopArea()
        self.header_bar = _HeaderBar()
        self.menu = _Menu()
        self.frame_analysis = _FrameAnalysis()
        self.task_runner = _TaskRunner()
        self.table_display = _TableDisplay()
        self.shortcuts = _Shortcuts()

    def _re_evaluate_async(self) -> None:
        """재평가 요청 횟수 기록"""
        self.re_evaluate_calls += 1

    def _clear_analysis_view(self) -> None:
        """분석 뷰 초기화 횟수 기록"""
        self.clear_analysis_view_calls += 1

    def _sync_widgets_from_session(self) -> None:
        """위젯 동기화 횟수 기록"""
        self.sync_calls += 1

    def set_status_text(self, text: str, tooltip: str = "") -> None:
        """하단 상태 줄 문구 기록"""
        self.status_texts.append(text)

    def resize(self, width: int, height: int) -> None:
        """창 크기 변경 기록"""
        self.size = (width, height)


class _IsolatedCleanupCase(unittest.TestCase):
    """임시 SQLite와 가짜 휴지통 위에서 공개 정리 실행 결과를 확인하는 기반

    - 컨트롤러가 여는 저장소 생성자와 휴지통 함수를 모듈 이름으로 바꿔 실제 data/를 건드리지 않음
    - root A와 root B에 같은 이름의 파일과 기록을 두어 범위 판정을 확인함
    """

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root_a = os.path.join(tmp.name, "root_dir_a")
        self.root_b = os.path.join(tmp.name, "root_dir_b")
        self.trash_dir = os.path.join(tmp.name, "trash")
        for path in (self.root_a, self.root_b, os.path.join(self.root_a, "sub"), self.trash_dir):
            os.makedirs(path, exist_ok=True)
        self.db_path = os.path.join(tmp.name, "video_cache.sqlite3")
        self.state_file = os.path.join(tmp.name, "config.json")
        with open(self.state_file, "w", encoding="utf-8") as handle:
            handle.write("{}\n")
        self.analysis_store = AnalysisStore(self.db_path)
        self.addCleanup(self.analysis_store.close)
        self.frame_store = FrameAnalysisStore(self.db_path)
        self.addCleanup(self.frame_store.close)
        self.encode_history = EncodeHistory(self.db_path, sleep=lambda _s: None)
        self.addCleanup(self.encode_history.close)
        self.output_history = EncodeOutputHistory(self.db_path, sleep=lambda _s: None)
        self.addCleanup(self.output_history.close)
        self.trashed: list[str] = []
        self.opened_stores: list[AnalysisStore] = []
        self.window = _Window()
        self.window.header_bar.path_edit._text = self.root_a
        self.controller = _controller(self.window)
        self._patch_controller_services()
        self._patch(ui_resets_module, "auto_fit_visible_columns", return_value="layout")
        self._patch(
            ui_resets_module,
            "store_preset_layout",
            side_effect=lambda _view, layout, _key: setattr(layout, "table_header_state", "layout"),
        )

    def _patch(
        self,
        module: object,
        name: str,
        *,
        return_value: object = None,
        side_effect: Callable[..., object] | None = None,
    ) -> mock.MagicMock:
        """지정한 모듈의 이름을 대역으로 바꾸고 테스트 정리에서 되돌림"""
        if side_effect is None:
            patcher = mock.patch.object(module, name, return_value=return_value)
        else:
            patcher = mock.patch.object(module, name, side_effect=side_effect)
        started = cast("mock.MagicMock", patcher.start())
        self.addCleanup(patcher.stop)
        return started

    def _patch_controller_services(self) -> None:
        """정리 실행이 여는 저장소를 임시 DB로, 휴지통을 가짜 대역으로 교체"""
        self._patch(storage_module, "open_default_store", side_effect=self._open_store)
        self._patch(storage_module, "FrameAnalysisStore", side_effect=lambda path: FrameAnalysisStore(path))
        self._patch(
            storage_module,
            "EncodeHistory",
            side_effect=lambda path: EncodeHistory(path, sleep=lambda _s: None),
        )
        self._patch(
            storage_module,
            "EncodeOutputHistory",
            side_effect=lambda path: EncodeOutputHistory(path, sleep=lambda _s: None),
        )
        self._patch(storage_module, "get_state_path", return_value=self.state_file)
        self._patch(storage_module, "move_to_trash", side_effect=self._trash)
        self._patch(storage_module, "needs_permanent_confirm", return_value=False)

    def _open_store(self) -> AnalysisStore:
        """임시 DB를 여는 공용 대역 저장소. 테스트가 지우기 호출을 확인할 수 있게 기록"""
        store = AnalysisStore(self.db_path)
        self.opened_stores.append(store)
        return store

    def _trash(self, path: str) -> bool:
        """가짜 휴지통: 실제 파일을 임시 휴지통 폴더로 옮기고 원본 경로를 기록"""
        self.trashed.append(path)
        target = os.path.join(self.trash_dir, f"{len(self.trashed)}_{os.path.basename(path)}")
        os.replace(path, target)
        return True

    def write_file(self, path: str, size: int) -> str:
        """정리 대상 파일 만들기"""
        with open(path, "wb") as handle:
            handle.write(b"x" * size)
        return path

    def _add_batch(self, root_dir: str, name: str, state: EncodeState, part_path: str | None) -> int:
        """인코딩 작업 기록과 상태, 임시 파일 경로를 한 묶음으로 만듦"""
        batch_id = self.encode_history.create_batch(
            root_dir,
            "{}",
            [NewItem(source_path=name, source_size=ROW_SIZE, source_mtime_ns=ROW_MTIME, plan_json="{}")],
        )
        self.encode_history.update_item(batch_id, name, {"state": state})
        if part_path is not None:
            self.encode_history.update_item(batch_id, name, {"part_path": part_path})
        return batch_id

    def seed_records(self) -> dict[str, str]:
        """root A와 root B에 같은 이름 clip.mp4의 기록과 임시 파일을 하나씩 만듦"""
        paths = {
            "keep_a": self.write_file(os.path.join(self.root_a, "clip.mp4"), 10),
            "keep_b": self.write_file(os.path.join(self.root_b, "clip.mp4"), 10),
            "part_a": self.write_file(os.path.join(self.root_a, "a.mp4.part"), 20),
            "part_b": self.write_file(os.path.join(self.root_b, "b.mp4.part"), 30),
        }
        self.analysis_store.apply((), [_stored("clip.mp4"), _stored("root_dir_b/clip.mp4")])
        self.analysis_store.write_manual_targets(
            {
                normalize_root_key(self.root_a): {"clip.mp4": "720p"},
                normalize_root_key(self.root_b): {"clip.mp4": "1080p"},
            }
        )
        self.analysis_store.write_scale_algorithms(
            {
                normalize_root_key(self.root_a): {"clip.mp4": "lanczos"},
                normalize_root_key(self.root_b): {"clip.mp4": "lanczos"},
            }
        )
        self.frame_store.save(_frame_record("clip.mp4"))
        self.frame_store.save(_frame_record("root_dir_b/clip.mp4"))
        for name, path in (("a", paths["keep_a"]), ("b", paths["keep_b"])):
            self.output_history.record_output(
                fingerprint=EncodeFingerprint(size=len(name) + 10, digest=name * 32),
                output_path=path,
                encoder="hevc_nvenc",
                quality=22.0,
            )
        self._add_batch(self.root_a, "clip.mp4", EncodeState.DISCARDED, paths["part_a"])
        self._add_batch(self.root_b, "clip.mp4", EncodeState.DISCARDED, paths["part_b"])
        self._add_batch(self.root_a, "done_a.mp4", EncodeState.DONE, None)
        self._add_batch(self.root_b, "done_b.mp4", EncodeState.DONE, None)
        return paths

    def remaining_probe_filenames(self) -> set[str]:
        """분석 캐시에 남은 파일명 집합"""
        return {entry.filename for entry in self.analysis_store.fetch_by_sizes([ROW_SIZE])}

    def execute_and_wait(self, scope: CleanupScope, keys: Sequence[CleanupItemKey]) -> str:
        """정리를 실행하고 완료 콜백이 화면 스레드에서 도착할 때까지 이벤트를 처리하며 기다림"""
        main_thread = threading.get_ident()
        texts: list[str] = []
        errors: list[str] = []
        callback_threads: list[int] = []

        def _completed(text: str) -> None:
            callback_threads.append(threading.get_ident())
            texts.append(text)

        result = self.controller.execute_cleanup(
            scope,
            keys,
            on_completed=_completed,
            on_failed=errors.append,
        )
        self.assertTrue(
            wait_until(lambda: bool(texts) or bool(errors), timeout_ms=THREAD_WAIT_MS),
            f"정리 완료가 오지 않음: texts={texts}, errors={errors}",
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(texts), 1)
        self.assertEqual(callback_threads, [main_thread])
        if result is not None:
            self.assertEqual(result, texts[0])
        self.assertFalse(self.controller.is_running())
        self.assertEqual(self.window.status_texts[-1], texts[0].replace("\n", " "))
        return texts[0]


class _NoWidgetAccess:
    """속성을 읽으면 실패하는 대역. 미리보기 함수가 위젯을 읽는지 확인할 때 씀"""

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"미리보기 중 위젯 속성 접근: {name}")


class _FakeSignal:
    """PyQt 신호 대역: 연결한 슬롯을 목록에 두고 바로 부름"""

    def __init__(self) -> None:
        self._slots: list[Callable[[object], None]] = []

    def connect(self, slot: Callable[[object], None]) -> None:
        """슬롯 연결"""
        self._slots.append(slot)

    def emit(self, payload: object) -> None:
        """연결된 슬롯에 값 전달"""
        for slot in list(self._slots):
            slot(payload)


class _BlockingStorage:
    """실행 스레드를 결정적으로 붙잡아 두는 저장 데이터 실행 대역"""

    def __init__(
        self,
        result: CleanupPlanResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.thread_ids: list[int] = []
        self.calls: int = 0
        self.result = result if result is not None else CleanupPlanResult({}, {})
        self.error = error

    def execute(self, _keys: Sequence[CleanupItemKey], _scope: CleanupScope, _root_spec: str) -> CleanupPlanResult:
        """실행을 시작했음을 알리고 해제될 때까지 기다림"""
        self.calls += 1
        self.thread_ids.append(threading.get_ident())
        self.started.set()
        if not self.release.wait(timeout=THREAD_WAIT_MS / 1000):
            raise RuntimeError("테스트 대기 시간 초과")
        if self.error is not None:
            raise self.error
        return self.result


class _FakeDialog:
    """데이터 정리 대화상자 대역. 실행 요청 신호와 실행 중 상태 전환을 흉내 냄"""

    def __init__(
        self,
        storage_preview_fn: object,
        ui_preview_fn: object,
        current_root: str,
        parent: object = None,
        result: object = None,
        on_exec: Callable[[], None] | None = None,
    ) -> None:
        self.storage_preview_fn = storage_preview_fn
        self.ui_preview_fn = ui_preview_fn
        self.current_root = current_root
        self.parent = parent
        self.result = result
        self.on_exec = on_exec
        self.exec_calls: int = 0
        self.execution_requested = _FakeSignal()
        self.running: bool = False
        self.finished: bool = False
        self.end_running_calls: int = 0

    def exec(self) -> int:
        """대화상자 결과 코드 반환. 요청이 있으면 실행 요청 신호를 내고 실행 중 상태는 전문 대역이 시험"""
        self.exec_calls += 1
        if self.on_exec is not None:
            self.on_exec()
        if isinstance(self.result, _Request):
            self.execution_requested.emit(self.result)
            return 1
        return 0

    def begin_running(self) -> None:
        """실행 중 상태로 전환"""
        self.running = True

    def end_running(self) -> None:
        """실행 실패 뒤 입력 가능한 상태로 복귀"""
        self.running = False
        self.end_running_calls += 1

    def finish_cleanup(self) -> None:
        """정리 성공 뒤 창 닫기"""
        self.running = False
        self.finished = True

    def selected_request(self) -> object:
        """선택 요청 반환"""
        return self.result if isinstance(self.result, _Request) else None


class _Request:
    """선택 요청 대역"""

    def __init__(self, scope: str, keys: tuple[str, ...]) -> None:
        self.scope = scope
        self.keys = keys


def _controller(window: _Window) -> DataCleanupController:
    """대역 창에 물린 컨트롤러"""
    return DataCleanupController(cast("CleanupWindowPort", window))


class ResultTextTest(unittest.TestCase):
    """정리 결과 문구 조합 검증"""

    def test_storage_and_ui_counts_are_reported(self) -> None:
        """저장 기록과 화면 초기화 건수를 함께 안내하는지 검증"""
        text = result_text(CleanupPlanResult({"probe_cache": 3}, {}), 2, SIZE_BYTES)
        self.assertIn("기록 3건", text)
        self.assertIn("화면 및 설정 2개 항목", text)
        self.assertIn("MB", text)

    def test_nothing_done_uses_the_empty_text(self) -> None:
        """아무것도 지우지 않았으면 안내 문구를 반환하는지 검증"""
        self.assertEqual(result_text(CleanupPlanResult({}, {}), 0, 0), NOTHING_DONE_TEXT)

    def test_errors_are_listed_with_labels(self) -> None:
        """실패 항목은 이름과 사유를 함께 보이는지 검증"""
        text = result_text(CleanupPlanResult({}, {"part_files": "잠김"}), 0, 0)
        self.assertIn(FAILURE_HEADER_TEXT, text)
        self.assertIn("임시 .part 파일: 잠김", text)

    def test_failed_item_is_not_shown_as_zero_success(self) -> None:
        """삭제 실패만 있으면 0건 정리 성공이 아니라 실패 안내만 보이는지 검증"""
        text = result_text(CleanupPlanResult({}, {"probe_cache": "database is locked"}, 0), 0, 0)
        self.assertIn(FAILURE_HEADER_TEXT, text)
        self.assertIn("영상 분석 캐시: database is locked", text)
        self.assertNotIn("정리했습니다", text)
        self.assertNotIn("기록 0건", text)
        self.assertNotEqual(text, NOTHING_DONE_TEXT)


class BusyGuardTest(unittest.TestCase):
    """실행 중 작업이 있으면 대화상자를 열지 않는지 검증"""

    def setUp(self) -> None:
        self.window = _Window()
        self.controller = _controller(self.window)
        patcher = mock.patch.object(controller_module.QMessageBox, "information")
        self.information = patcher.start()
        self.addCleanup(patcher.stop)

    def test_analysis_running_blocks(self) -> None:
        """영상 분석이 실행 중이면 분석 사유를 보이는지 검증"""
        self.window.task_runner.running = True
        self.assertEqual(self.controller.busy_reason(), ANALYSIS_BUSY_TEXT)
        self.controller.open_dialog()
        self.information.assert_called_once()
        self.assertEqual(self.information.call_args.args[2], ANALYSIS_BUSY_TEXT)

    def test_frame_analysis_running_blocks(self) -> None:
        """화질 분석이 실행 중이면 화질 분석 사유를 보이는지 검증"""
        self.window.frame_analysis.is_running = True
        self.assertEqual(self.controller.busy_reason(), FRAME_BUSY_TEXT)

    def test_encode_running_blocks(self) -> None:
        """인코딩이 실행 중이면 인코딩 사유를 보이는지 검증"""
        self.window._encode.is_running = True
        self.assertEqual(self.controller.busy_reason(), ENCODE_BUSY_TEXT)

    def test_retry_worker_running_blocks(self) -> None:
        """교체 대기 재시도만 도는 중이어도 인코딩 사유로 막는지 검증"""
        self.window._encode.is_retrying = True
        self.assertEqual(self.controller.busy_reason(), ENCODE_BUSY_TEXT)

    def test_idle_has_no_reason(self) -> None:
        """실행 중인 작업이 없으면 사유가 비어 있는지 검증"""
        self.assertEqual(self.controller.busy_reason(), "")


class DialogFlowTest(unittest.TestCase):
    """대화상자 열기, 취소, 확정 흐름 검증"""

    def setUp(self) -> None:
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.window = _Window()
        self.controller = _controller(self.window)
        dialog_patcher = mock.patch.object(controller_module, "QMessageBox")
        self.message_box = dialog_patcher.start()
        self.addCleanup(dialog_patcher.stop)

    def _patch_dialog(self, dialog: _FakeDialog) -> mock.MagicMock:
        """컨트롤러가 쓰는 대화상자 클래스를 대역으로 바꿈"""
        patcher = mock.patch.object(controller_module, "DataCleanupDialog", return_value=dialog)
        factory = patcher.start()
        self.addCleanup(patcher.stop)
        return factory

    def test_rejected_dialog_does_nothing(self) -> None:
        """닫기로 끝나면 정리를 실행하지 않는지 검증"""
        dialog = _FakeDialog(lambda scope: {}, lambda: {}, ROOT)
        factory = self._patch_dialog(dialog)
        with mock.patch.object(self.controller, "execute_cleanup") as execute:
            self.controller.open_dialog()
        execute.assert_not_called()
        self.message_box.information.assert_not_called()
        self.assertIs(factory.call_args.kwargs["parent"], self.window)

    def test_empty_selection_does_nothing(self) -> None:
        """선택 항목이 없으면 정리를 실행하지 않는지 검증"""
        dialog = _FakeDialog(lambda scope: {}, lambda: {}, ROOT, self.parent)
        factory = self._patch_dialog(dialog)
        with mock.patch.object(self.controller, "execute_cleanup") as execute:
            self.controller.open_dialog()
        execute.assert_not_called()
        self.message_box.information.assert_not_called()
        self.assertEqual(factory.call_count, 1)

    def test_busy_again_at_confirmation_is_blocked(self) -> None:
        """대화상자를 연 뒤 작업이 시작되면 실행하지 않고 사유를 보이는지 검증"""

        def _start_encode() -> None:
            self.window._encode.is_running = True

        dialog = _FakeDialog(
            lambda scope: {},
            lambda: {},
            ROOT,
            self.parent,
            result=_Request("current", ("part_files",)),
            on_exec=_start_encode,
        )
        self._patch_dialog(dialog)
        with mock.patch.object(self.controller, "execute_cleanup") as execute:
            self.controller.open_dialog()
        execute.assert_not_called()
        self.assertEqual(self.message_box.information.call_args.args[2], ENCODE_BUSY_TEXT)

    def test_accepted_dialog_executes_and_shows_result(self) -> None:
        """확정하면 선택 범위와 항목으로 정리를 실행하고 결과를 보이는지 검증"""
        dialog = _FakeDialog(
            lambda scope: {}, lambda: {}, ROOT, self.parent, result=_Request("all", ("part_files",))
        )
        self._patch_dialog(dialog)
        recorded: list[tuple[object, object]] = []

        def _fake_execute(
            scope: object,
            keys: object,
            *,
            on_completed: Callable[[str], None] | None = None,
            on_failed: Callable[[str], None] | None = None,
        ) -> None:
            recorded.append((scope, keys))
            assert on_completed is not None
            assert on_failed is not None
            on_completed("끝")

        with mock.patch.object(self.controller, "execute_cleanup", side_effect=_fake_execute) as execute:
            self.controller.open_dialog()
        execute.assert_called_once()
        self.assertEqual(recorded, [("all", ("part_files",))])
        self.assertTrue(dialog.finished)
        self.assertFalse(dialog.running)
        self.assertEqual(self.message_box.information.call_args.args[2], "끝")
        self.assertEqual(self.message_box.information.call_args.args[1], RESULT_TITLE)

    def test_slow_storage_cleanup_keeps_dialog_running_until_result_ready(self) -> None:
        """저장 데이터 실행이 느리면 창은 실행 중 상태로 남고 결과 안내는 끝난 뒤에만 보여 주는지 검증"""
        storage = _BlockingStorage(result=CleanupPlanResult({"probe_cache": 1}, {}))
        self.addCleanup(self.controller.shutdown)
        self.addCleanup(storage.release.set)
        dialog = _FakeDialog(
            lambda scope: {}, lambda: {}, ROOT, self.parent, result=_Request("current", ("probe_cache",))
        )
        self._patch_dialog(dialog)
        main_thread = threading.get_ident()
        with mock.patch.object(self.controller._storage, "execute", side_effect=storage.execute):
            self.controller.open_dialog()
            self.assertTrue(self.controller.is_running())
            self.assertEqual(self.controller.busy_reason(), CLEANUP_BUSY_TEXT)
            self.assertTrue(wait_until(storage.started.is_set, timeout_ms=THREAD_WAIT_MS))
            self.assertTrue(dialog.running)
            self.assertFalse(dialog.finished)
            self.message_box.information.assert_not_called()
            self.assertEqual(storage.thread_ids, [storage.thread_ids[0]])
            self.assertNotEqual(storage.thread_ids[0], main_thread)
            QApplication.processEvents()
            self.message_box.information.assert_not_called()
            storage.release.set()
            self.assertTrue(
                wait_until(
                    lambda: dialog.finished and self.message_box.information.called,
                    timeout_ms=THREAD_WAIT_MS,
                )
            )
        self.assertFalse(self.controller.is_running())
        expected = result_text(CleanupPlanResult({"probe_cache": 1}, {}), 0, 0)
        self.assertEqual(self.message_box.information.call_args.args[1], RESULT_TITLE)
        self.assertEqual(self.message_box.information.call_args.args[2], expected)
        self.assertEqual(self.window.status_texts, [expected.replace("\n", " ")])

    def test_unexpected_worker_error_unlocks_dialog_and_shows_error(self) -> None:
        """저장 데이터 실행이 예상치 못하게 실패하면 실행 상태를 풀고 오류 안내를 보여 주는지 검증"""
        storage = _BlockingStorage(error=RuntimeError("boom"))
        self.addCleanup(self.controller.shutdown)
        self.addCleanup(storage.release.set)
        dialog = _FakeDialog(
            lambda scope: {}, lambda: {}, ROOT, self.parent, result=_Request("current", ("probe_cache",))
        )
        self._patch_dialog(dialog)
        with (
            self.assertLogs(controller_module.logger, level="ERROR"),
            mock.patch.object(self.controller._storage, "execute", side_effect=storage.execute),
        ):
            self.controller.open_dialog()
            self.assertTrue(dialog.running)
            storage.release.set()
            self.assertTrue(
                wait_until(
                    lambda: dialog.end_running_calls == 1 and self.message_box.critical.called,
                    timeout_ms=THREAD_WAIT_MS,
                )
            )
        self.assertFalse(dialog.running)
        self.assertFalse(dialog.finished)
        self.message_box.information.assert_not_called()
        self.assertEqual(self.message_box.critical.call_args.args[1], CLEANUP_ERROR_TITLE)
        body = self.message_box.critical.call_args.args[2]
        self.assertIn(CLEANUP_ERROR_TEXT, body)
        self.assertIn("boom", body)
        self.assertFalse(self.controller.is_running())
        self.assertEqual(self.controller.busy_reason(), "")
        self.assertEqual(self.window.status_texts, [])

    def test_synchronous_execution_error_unlocks_dialog_and_shows_error(self) -> None:
        """정리 시작이 동기적으로 실패하면 대화상자 잠금을 풀고 오류 안내를 보여 주는지 검증"""
        dialog = _FakeDialog(
            lambda scope: {}, lambda: {}, ROOT, self.parent, result=_Request("all", ("part_files",))
        )
        self._patch_dialog(dialog)
        with (
            self.assertLogs(controller_module.logger, level="ERROR"),
            mock.patch.object(self.controller, "execute_cleanup", side_effect=RuntimeError("boom")),
        ):
            self.controller.open_dialog()
        self.assertFalse(dialog.running)
        self.assertEqual(dialog.end_running_calls, 1)
        self.assertFalse(dialog.finished)
        self.message_box.information.assert_not_called()
        critical = self.message_box.critical
        critical.assert_called_once()
        self.assertEqual(critical.call_args.args[1], CLEANUP_ERROR_TITLE)
        body = critical.call_args.args[2]
        self.assertIn(CLEANUP_ERROR_TEXT, body)
        self.assertIn("boom", body)
        self.assertFalse(self.controller.is_running())

    def test_post_cleanup_ui_error_unlocks_dialog_and_shows_error(self) -> None:
        """정리 뒤 화면 반영이 실패하면 대화상자 잠금을 풀고 오류 안내를 보여 주는지 검증"""
        storage = _BlockingStorage(result=CleanupPlanResult({"probe_cache": 1}, {}))
        self.addCleanup(self.controller.shutdown)
        self.addCleanup(storage.release.set)
        dialog = _FakeDialog(
            lambda scope: {},
            lambda: {},
            ROOT,
            self.parent,
            result=_Request("current", ("probe_cache", "column_order")),
        )
        self._patch_dialog(dialog)
        with (
            self.assertLogs(controller_module.logger, level="ERROR"),
            mock.patch.object(self.controller._storage, "execute", side_effect=storage.execute),
            mock.patch.object(self.controller.ui_resets, "apply", side_effect=RuntimeError("ui boom")),
        ):
            self.controller.open_dialog()
            self.assertTrue(dialog.running)
            storage.release.set()
            self.assertTrue(
                wait_until(
                    lambda: dialog.end_running_calls == 1 and self.message_box.critical.called,
                    timeout_ms=THREAD_WAIT_MS,
                )
            )
        self.assertFalse(dialog.running)
        self.assertFalse(dialog.finished)
        self.message_box.information.assert_not_called()
        self.assertEqual(self.message_box.critical.call_args.args[1], CLEANUP_ERROR_TITLE)
        body = self.message_box.critical.call_args.args[2]
        self.assertIn(CLEANUP_ERROR_TEXT, body)
        self.assertIn("ui boom", body)
        self.assertFalse(self.controller.is_running())
        self.assertEqual(self.controller.busy_reason(), "")

    def test_dialog_gets_precomputed_root_and_split_preview_fns(self) -> None:
        """작업 폴더를 미리 구해 넘기고, 미리보기를 저장 데이터와 화면 항목 두 함수로 나눠 넘기는지 검증"""
        dialog = _FakeDialog(lambda scope: {}, lambda: {}, ROOT)
        factory = self._patch_dialog(dialog)
        with mock.patch.object(self.controller, "execute_cleanup"):
            self.controller.open_dialog()
        kwargs = factory.call_args.kwargs
        self.assertEqual(kwargs["current_root"], ROOT)
        self.assertTrue(callable(kwargs["storage_preview_fn"]))
        self.assertEqual(kwargs["ui_preview_fn"], self.controller.ui_previews)


class PreviewTest(_IsolatedCleanupCase):
    """미리보기 구성 검증"""

    def test_storage_and_ui_items_are_all_present(self) -> None:
        """저장 데이터와 화면, 설정 항목이 모두 미리보기에 들어가고 동명 파일을 루트별로 세는지 검증"""
        self.seed_records()
        previews = dict(self.controller.storage_preview_fn(self.root_a)("all"))
        previews.update(self.controller.ui_previews())
        self.assertEqual(set(previews), set(ALL_CLEANUP_ITEM_KEYS))
        self.assertEqual(previews["part_files"].count, 2)
        self.assertEqual(previews["probe_cache"].count, 2)
        self.assertEqual(previews["column_order"].count, 0)

    def test_ui_items_count_changed_state(self) -> None:
        """기본값과 다른 화면, 설정 항목은 1건으로 세는지 검증"""
        self.window._session.state.ui.shortcuts = {"file.open_dir": "Ctrl+Q"}
        previews = self.controller.ui_previews()
        self.assertEqual(previews["shortcuts_settings"].count, 1)

    def test_storage_preview_fn_uses_captured_root_without_reading_widgets(self) -> None:
        """미리보기 함수가 만들 때 받은 작업 폴더를 쓰고 메인 창 위젯을 읽지 않는지 검증"""
        self.seed_records()
        controller = DataCleanupController(cast("CleanupWindowPort", _NoWidgetAccess()))
        preview = controller.storage_preview_fn(self.root_a)
        current = preview("current")
        every = preview("all")
        self.assertEqual(current["part_files"].count, 1)
        self.assertEqual(current["probe_cache"].count, 1)
        self.assertEqual(every["part_files"].count, 2)
        self.assertEqual(every["probe_cache"].count, 2)

    def test_missing_root_gives_empty_storage_previews(self) -> None:
        """작업 폴더가 없으면 현재 범위 저장 데이터를 빈 미리보기로 두고 기록을 건드리지 않는지 검증"""
        self.seed_records()
        self.window.header_bar.path_edit._text = ""
        previews = self.controller.storage_preview_fn("")("current")
        for key in STORAGE_CLEANUP_ITEM_KEYS:
            self.assertEqual(previews[key].count, 0)
            self.assertFalse(previews[key].available)
        self.assertEqual(self.remaining_probe_filenames(), {"clip.mp4", "root_dir_b/clip.mp4"})

    def test_preview_opens_and_closes_its_store_on_the_calling_thread(self) -> None:
        """미리보기를 다른 스레드에서 불러도 그 스레드에서 저장소를 열고 닫는지 검증"""
        self.seed_records()
        events: list[tuple[str, int]] = []
        original_close = AnalysisStore.close

        def open_store() -> AnalysisStore:
            events.append(("open", threading.get_ident()))
            return AnalysisStore(self.db_path)

        def close_store(store: AnalysisStore) -> None:
            events.append(("close", threading.get_ident()))
            original_close(store)

        preview = self.controller.storage_preview_fn(self.root_a)
        with (
            mock.patch.object(storage_module, "open_default_store", side_effect=open_store),
            mock.patch.object(AnalysisStore, "close", autospec=True, side_effect=close_store),
        ):
            preview("current")
            results: list[Mapping[CleanupItemKey, CleanupItemPreview]] = []
            worker = threading.Thread(target=lambda: results.append(preview("current")))
            worker.start()
            worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["probe_cache"].count, 1)
        self.assertEqual([name for name, _tid in events], ["open", "close", "open", "close"])
        self.assertNotEqual(events[0][1], events[2][1])
        self.assertEqual(events[0][1], events[1][1])
        self.assertEqual(events[2][1], events[3][1])


class CleanupExecuteThreadTest(_IsolatedCleanupCase):
    """스레드 본체와 저장 데이터 실행 함수. 스레드를 시작하지 않고 직접 불러 검증"""

    def test_execute_storage_cleanup_returns_service_result(self) -> None:
        """평문 실행 함수가 격리 저장소의 정리 결과를 그대로 돌려주는지 검증"""
        self.seed_records()
        outcome = controller_module._execute_storage_cleanup(
            self.controller._storage, ("probe_cache",), "current", self.root_a
        )
        self.assertEqual(outcome.error, "")
        assert outcome.result is not None
        self.assertEqual(outcome.result.cleared_counts.get("probe_cache"), 1)
        self.assertEqual(self.remaining_probe_filenames(), {"root_dir_b/clip.mp4"})

    def test_execute_storage_cleanup_turns_exception_into_error_outcome(self) -> None:
        """저장 데이터 실행이 예외를 던지면 기록을 남기고 오류 결과로 바꾸는지 검증"""
        with (
            mock.patch.object(self.controller._storage, "execute", side_effect=RuntimeError("boom")),
            self.assertLogs(controller_module.logger, level="ERROR"),
        ):
            outcome = controller_module._execute_storage_cleanup(
                self.controller._storage, ("probe_cache",), "current", self.root_a
            )
        self.assertIsNone(outcome.result)
        self.assertEqual(outcome.error, "boom")

    def test_thread_run_delegates_to_plain_function_and_stores_outcome(self) -> None:
        """스레드 run 본체가 평문 실행 함수에 위임해 결과를 남기는지 검증"""
        self.seed_records()
        thread = controller_module._CleanupExecuteThread(
            self.controller._storage, ("probe_cache",), "current", self.root_a
        )
        thread.run()
        assert thread.outcome is not None
        assert thread.outcome.result is not None
        self.assertEqual(thread.outcome.result.cleared_counts.get("probe_cache"), 1)
        self.assertEqual(self.remaining_probe_filenames(), {"root_dir_b/clip.mp4"})


class ExecuteCleanupTest(_IsolatedCleanupCase):
    """격리 DB와 가짜 휴지통 위에서 정리 실행과 결과 반영 검증"""

    def test_mixed_selection_clears_storage_and_saves_ui_resets_once(self) -> None:
        """저장 데이터를 루트별로 지우고 여러 화면 항목을 되돌린 뒤 한 번만 저장하는지 검증"""
        paths = self.seed_records()
        self.window._session.state.ui.exception_tokens = ["bad"]
        text = self.execute_and_wait(
            "current",
            ("part_files", "probe_cache", "discarded_history", "shortcuts_settings", "exception_rules"),
        )
        self.assertIn("기록", text)
        self.assertIn(controller_module._format_size(20), text)
        self.assertEqual(self.trashed, [paths["part_a"]])
        self.assertTrue(os.path.isfile(paths["keep_a"]))
        self.assertTrue(os.path.isfile(paths["keep_b"]))
        self.assertEqual(self.remaining_probe_filenames(), {"root_dir_b/clip.mp4"})
        self.assertEqual(self.encode_history.count_discarded([self.root_a]), 0)
        self.assertEqual(self.encode_history.count_discarded([self.root_b]), 1)
        classifier = self.window._session.classifier
        assert classifier is not None
        self.assertEqual(classifier.invalidated, 1)
        self.assertEqual(self.window._session.attach_calls, 1)
        self.assertEqual(self.window.frame_analysis.reload_calls, 1)
        self.assertEqual(self.window._encode.book.cleared, 1)
        # - 저장 데이터 정리와 설정 재적용이 각각 한 번씩 인코딩 상태를 다시 계산
        self.assertEqual(self.window.menu.refresh_calls, 2)
        self.assertEqual(self.window._session.state.ui.shortcuts, {})
        self.assertEqual(self.window._session.state.ui.exception_tokens, [])
        self.assertEqual(self.window.shortcuts.applied[-1], {})
        self.assertEqual(self.window._session.persist_calls, 1)
        # - 분석 캐시 정리와 예외 규칙 재적용이 각각 한 번씩 재평가를 요청
        self.assertEqual(self.window.re_evaluate_calls, 2)
        self.assertEqual(len(self.window.status_texts), 1)
        self.assertNotIn("\n", self.window.status_texts[0])

    def test_current_scope_leaves_other_root_rows_after_reopening_stores(self) -> None:
        """현재 범위 정리 뒤 새 연결로 다시 읽어도 다른 루트의 동명 행이 남는지 검증"""
        self.seed_records()
        self.execute_and_wait("current", ("probe_cache", "frame_cache"))
        reopened_analysis = AnalysisStore(self.db_path)
        self.addCleanup(reopened_analysis.close)
        reopened_frame = FrameAnalysisStore(self.db_path)
        self.addCleanup(reopened_frame.close)
        self.assertEqual(
            {entry.filename for entry in reopened_analysis.fetch_by_sizes([ROW_SIZE])},
            {"root_dir_b/clip.mp4"},
        )
        self.assertEqual(reopened_frame.count_for_roots([self.root_a]), 0)
        self.assertEqual(reopened_frame.count_for_roots([self.root_b]), 1)

    def test_all_scope_clears_both_roots_and_keeps_originals(self) -> None:
        """전체 범위는 두 루트의 기록과 임시 파일을 모두 지우고 원본 영상은 남기는지 검증"""
        paths = self.seed_records()
        text = self.execute_and_wait("all", ("part_files", "probe_cache", "encode_output_history"))
        self.assertEqual(set(self.trashed), {paths["part_a"], paths["part_b"]})
        self.assertIn(controller_module._format_size(50), text)
        self.assertEqual(self.remaining_probe_filenames(), set())
        self.assertEqual(self.output_history.count_outputs(), 0)
        self.assertTrue(os.path.isfile(paths["keep_a"]))
        self.assertTrue(os.path.isfile(paths["keep_b"]))

    def test_completed_history_only_keeps_discard_marks(self) -> None:
        """인코딩 완료 이력만 지웠을 때 폐기 표시를 지우지 않고 표와 메뉴만 갱신하는지 검증"""
        self.seed_records()
        self.execute_and_wait("current", ("encode_output_history",))
        self.assertEqual(self.output_history.count_outputs([self.root_a]), 0)
        self.assertEqual(self.output_history.count_outputs([self.root_b]), 1)
        self.assertEqual(self.encode_history.count_completed_history([self.root_a]), 0)
        self.assertEqual(self.encode_history.count_completed_history([self.root_b]), 1)
        self.assertEqual(self.window._encode.book.cleared, 0)
        self.assertEqual(len(self.window.table_model.encode_books), 1)
        self.assertEqual(self.window.menu.refresh_calls, 1)

    def test_discarded_history_clears_discard_marks(self) -> None:
        """폐기 기록을 지웠을 때는 폐기 표시를 비우고 임시 파일은 건드리지 않는지 검증"""
        paths = self.seed_records()
        self.execute_and_wait("current", ("discarded_history",))
        self.assertEqual(self.encode_history.count_discarded([self.root_a]), 0)
        self.assertEqual(self.encode_history.count_discarded([self.root_b]), 1)
        self.assertTrue(os.path.isfile(paths["part_a"]))
        self.assertEqual(self.window._encode.book.cleared, 1)
        self.assertEqual(len(self.window.table_model.encode_books), 1)
        self.assertEqual(self.window.menu.refresh_calls, 1)

    def test_scoped_discarded_cleanup_keeps_out_of_scope_memory_marks(self) -> None:
        """현재 폴더 범위 정리는 그 범위의 폐기 표시만 비우고 다른 폴더 표시는 남기는지 검증"""
        self.seed_records()
        book = self.window._encode.book
        discarded_a = os.path.join(self.root_a, "clip.mp4")
        discarded_b = os.path.join(self.root_b, "clip.mp4")
        book.book.start([discarded_a, discarded_b])
        book.book.apply(discarded_a, EncodeState.DISCARDED, "결과가 원본보다 큼")
        book.book.apply(discarded_b, EncodeState.DISCARDED, "결과가 원본보다 큼")
        self.execute_and_wait("current", ("discarded_history",))
        self.assertEqual(book.roots[-1], (self.root_a,))
        self.assertIsNone(book.book.state_of(discarded_a))
        self.assertEqual(book.book.state_of(discarded_b), EncodeState.DISCARDED)
        self.assertEqual(book.book.reason_of(discarded_b), "결과가 원본보다 큼")

    def test_all_scope_discarded_cleanup_clears_all_memory_marks(self) -> None:
        """전체 범위 정리는 모든 폴더의 폐기 표시를 비우는지 검증"""
        self.seed_records()
        book = self.window._encode.book
        discarded_a = os.path.join(self.root_a, "clip.mp4")
        discarded_b = os.path.join(self.root_b, "clip.mp4")
        book.book.start([discarded_a, discarded_b])
        book.book.apply(discarded_a, EncodeState.DISCARDED, "결과가 원본보다 큼")
        book.book.apply(discarded_b, EncodeState.DISCARDED, "결과가 원본보다 큼")
        self.execute_and_wait("all", ("discarded_history",))
        self.assertIsNone(book.roots[-1])
        self.assertIsNone(book.book.state_of(discarded_a))
        self.assertIsNone(book.book.state_of(discarded_b))

    def test_failed_store_deletion_is_surfaced_without_zero_success(self) -> None:
        """저장소 삭제 실패를 오류로 안내하고 0건 성공이나 분석 화면 초기화로 처리하지 않는지 검증"""
        self.seed_records()
        with (
            mock.patch.object(
                AnalysisStore,
                "clear_for_roots",
                side_effect=sqlite3.OperationalError("database is locked"),
            ),
            self.assertLogs("src.service.data_cleanup_service", level="WARNING"),
        ):
            text = self.execute_and_wait("current", ("probe_cache",))
        self.assertIn(FAILURE_HEADER_TEXT, text)
        self.assertIn("영상 분석 캐시", text)
        self.assertIn("database is locked", text)
        self.assertNotIn("정리했습니다", text)
        self.assertNotIn("기록 0건", text)
        self.assertEqual(self.window.clear_analysis_view_calls, 0)
        self.assertEqual(self.window.re_evaluate_calls, 0)

    def test_manual_targets_are_reloaded_from_db_after_storage_cleanup(self) -> None:
        """직접 지정을 지운 뒤 메모리와 저장 기준을 DB 값으로 다시 읽는지 검증"""
        self.seed_records()
        self.execute_and_wait("current", ("manual_targets",))
        self.assertEqual(self.analysis_store.count_manual_targets([self.root_a]), 0)
        self.assertEqual(self.analysis_store.count_manual_targets([self.root_b]), 1)
        self.assertEqual(self.window._session.reload_calls, 1)
        self.assertEqual(self.window._session.state.ui.manual_target_tiers, {})
        self.assertEqual(self.window._session.attach_calls, 2)
        # - 저장 데이터만 지웠으므로 지운 지정을 다시 저장하지 않음
        self.assertEqual(self.window._session.persist_calls, 0)

    def test_unrelated_storage_cleanup_does_not_reload_manual_targets(self) -> None:
        """직접 지정을 지우지 않았으면 다시 읽지 않는지 검증"""
        self.seed_records()
        self.execute_and_wait("current", ("probe_cache",))
        self.assertEqual(self.analysis_store.count_manual_targets([self.root_a]), 1)
        self.assertEqual(self.window._session.reload_calls, 0)

    def test_scale_algorithms_are_reloaded_from_db_after_storage_cleanup(self) -> None:
        """크기 조절 방식 지정을 지운 뒤 메모리와 저장 기준을 DB 값으로 다시 읽는지 검증"""
        self.seed_records()
        self.execute_and_wait("current", ("scale_algorithms",))
        self.assertEqual(self.analysis_store.count_scale_algorithms([self.root_a]), 0)
        self.assertEqual(self.analysis_store.count_scale_algorithms([self.root_b]), 1)
        self.assertEqual(self.window._session.reload_calls, 1)
        self.assertEqual(self.window._session.attach_calls, 2)

    def test_probe_cache_cleanup_clears_analysis_view_and_encode_state(self) -> None:
        """분석 캐시를 지우면 남은 리포트와 인코딩 버튼 상태를 즉시 비우는지 검증"""
        self.seed_records()
        self.execute_and_wait("current", ("probe_cache",))
        self.assertEqual(self.remaining_probe_filenames(), {"root_dir_b/clip.mp4"})
        self.assertEqual(self.window.clear_analysis_view_calls, 1)
        self.assertEqual(self.window.menu.refresh_calls, 1)
        self.assertEqual(self.window.re_evaluate_calls, 1)

    def test_frame_cache_cleanup_keeps_the_table_but_refreshes_encode_state(self) -> None:
        """분석 캐시가 아닌 화질 분석 캐시만 지우면 표는 두고 인코딩 상태만 다시 계산하는지 검증"""
        self.seed_records()
        self.execute_and_wait("current", ("frame_cache",))
        self.assertEqual(self.frame_store.count_for_roots([self.root_a]), 0)
        self.assertEqual(self.frame_store.count_for_roots([self.root_b]), 1)
        self.assertEqual(self.window.clear_analysis_view_calls, 0)
        self.assertEqual(self.window.menu.refresh_calls, 1)

    def test_ui_reset_refreshes_encode_state(self) -> None:
        """설정만 기본값으로 되돌려도 저장 데이터는 두고 인코딩 버튼 상태를 다시 계산하는지 검증"""
        self.seed_records()
        self.execute_and_wait("all", ("criteria_settings",))
        self.assertEqual(self.remaining_probe_filenames(), {"clip.mp4", "root_dir_b/clip.mp4"})
        self.assertEqual(self.window.menu.refresh_calls, 1)
        self.assertEqual(self.window.clear_analysis_view_calls, 0)

    def test_ui_only_cleanup_skips_storage(self) -> None:
        """화면, 설정 항목만 고르면 저장 데이터를 읽지도 지우지도 않는지 검증"""
        paths = self.seed_records()
        text = self.execute_and_wait("all", ("column_order",))
        self.assertIn("화면 및 설정 1개 항목", text)
        self.assertEqual(self.trashed, [])
        self.assertTrue(os.path.isfile(paths["part_a"]))
        self.assertTrue(os.path.isfile(paths["part_b"]))

    def test_recent_dirs_selection_clears_through_the_shared_store_double(self) -> None:
        """공용 대역이 여는 저장소로 최근 폴더와 표 선택 기억을 지우는지 검증"""
        self.analysis_store.write_table_selection(normalize_root_key(self.root_a), ["clip.mp4"])
        self.assertEqual(self.analysis_store.count_table_selections(), 1)
        original_clear = AnalysisStore.clear_table_selections
        cleared: list[AnalysisStore] = []

        def clear(store: AnalysisStore) -> int:
            """지우기 호출을 받은 저장소를 기록하고 실제 삭제를 수행"""
            cleared.append(store)
            return original_clear(store)

        with mock.patch.object(AnalysisStore, "clear_table_selections", autospec=True, side_effect=clear):
            self.execute_and_wait("all", ("recent_dirs_selection",))
        self.assertEqual(len(cleared), 1)
        self.assertIn(cleared[0], self.opened_stores)
        self.assertEqual(self.analysis_store.count_table_selections(), 0)
        self.assertEqual(self.window._session.selection_clears, 1)

    def test_recent_dirs_selection_clears_only_positions_and_keeps_view_filters(self) -> None:
        """최근 폴더 및 표 선택 정리는 위치 기록만 지우고 다른 폴더의 보기 필터와 칩을 유지"""
        key_a = normalize_root_key(self.root_a)
        key_b = normalize_root_key(self.root_b)
        filters = UiFilterState(
            search="mp4",
            columns={"codec": ColumnFilterSnapshot(selected_values=("h264",))},
            sort_keys=[("name", False)],
            group_by=GROUP_BY_FOLDER,
            collapsed_groups={GROUP_BY_FOLDER: ["a"]},
        )
        encoded_filters = filter_state_to_dict(filters)
        chips = {"review": True, "vary": False}
        for key in (key_a, key_b):
            self.analysis_store.write_table_view_state(
                key,
                {
                    VIEW_STATE_TOP_FILENAME_KEY: "clip.mp4",
                    VIEW_STATE_FOCUS_FILENAME_KEY: "other.mp4",
                    VIEW_STATE_VIEW_FILTERS_KEY: encoded_filters,
                    VIEW_STATE_CHIP_FILTERS_KEY: chips,
                },
            )
        self.analysis_store.write_table_selection(key_a, ["clip.mp4"])

        self.controller.execute_cleanup("all", ("recent_dirs_selection",))

        self.assertEqual(self.analysis_store.count_table_selections(), 0)
        for key in (key_a, key_b):
            record = self.analysis_store.read_table_view_state(key)
            self.assertNotIn(VIEW_STATE_TOP_FILENAME_KEY, record)
            self.assertNotIn(VIEW_STATE_FOCUS_FILENAME_KEY, record)
            self.assertEqual(
                filter_state_from_dict(record[VIEW_STATE_VIEW_FILTERS_KEY]), filters
            )
            self.assertEqual(record[VIEW_STATE_CHIP_FILTERS_KEY], chips)

    def test_destructive_steps_run_in_the_documented_order(self) -> None:
        """저장 데이터 실행은 워커에서, 나머지 단계는 화면 스레드에서 기존 순서대로 실행되는지 검증"""
        calls: list[tuple[str, int]] = []
        main_thread = threading.get_ident()
        with mock.patch.object(
            self.window,
            "set_status_text",
            side_effect=lambda *_args, **_kwargs: calls.append(("status", threading.get_ident())),
        ):
            # - 의존성 묶음이 상태 줄 콜백을 처음 만들 때 붙들므로 대역을 건 뒤 미리 만듦
            self.assertIs(self.controller._deps.session, self.window._session)
        with (
            mock.patch.object(
                self.controller._storage,
                "execute",
                side_effect=lambda *_args, **_kwargs: calls.append(("storage", threading.get_ident()))
                or CleanupPlanResult({}, {}),
            ),
            mock.patch.object(
                self.controller,
                "_refresh_after_storage_cleanup",
                side_effect=lambda *_args: calls.append(("resync", threading.get_ident())),
            ),
            mock.patch.object(
                self.controller.ui_resets,
                "apply",
                side_effect=lambda *_args: calls.append(("ui", threading.get_ident())),
            ),
            mock.patch.object(
                self.window._session,
                "persist",
                side_effect=lambda: calls.append(("persist", threading.get_ident())),
            ),
        ):
            self.controller.execute_cleanup(
                "all",
                ("probe_cache", "column_order"),
                on_completed=lambda _text: calls.append(("completed", threading.get_ident())),
            )
            self.assertTrue(wait_until(lambda: any(name == "status" for name, _tid in calls), timeout_ms=THREAD_WAIT_MS))
        self.assertEqual(
            [name for name, _tid in calls],
            ["storage", "resync", "ui", "persist", "status", "completed"],
        )
        self.assertNotEqual(calls[0][1], main_thread)
        self.assertTrue(all(tid == main_thread for _name, tid in calls[1:]))

    def test_nothing_selected_reports_nothing_done(self) -> None:
        """선택 항목이 없으면 정리한 항목이 없다고 안내하는지 검증"""
        self.assertEqual(self.controller.execute_cleanup("all", ()), NOTHING_DONE_TEXT)

    def test_cancelled_dialog_leaves_the_storage_untouched(self) -> None:
        """대화상자를 취소하면 격리 DB와 휴지통을 건드리지 않는지 검증"""
        paths = self.seed_records()
        dialog = _FakeDialog(lambda scope: {}, lambda: {}, self.root_a, self.window)
        with (
            mock.patch.object(controller_module, "DataCleanupDialog", return_value=dialog),
            mock.patch.object(controller_module.QMessageBox, "information"),
        ):
            self.controller.open_dialog()
        self.assertEqual(self.trashed, [])
        self.assertTrue(os.path.isfile(paths["part_a"]))
        self.assertEqual(self.remaining_probe_filenames(), {"clip.mp4", "root_dir_b/clip.mp4"})

    def test_no_trashed_part_omits_the_cleared_size_line(self) -> None:
        """옮기지 못한 임시 파일만 있으면 확보 용량 줄 없이 실패 사유만 남기는지 검증"""
        paths = self.seed_records()
        with mock.patch.object(storage_module, "move_to_trash", side_effect=lambda _path: False):
            text = self.execute_and_wait("current", ("part_files",))
        self.assertEqual(self.trashed, [])
        self.assertTrue(os.path.isfile(paths["part_a"]))
        self.assertNotIn("정리했습니다", text)
        self.assertIn(FAILURE_HEADER_TEXT, text)
        self.assertIn("a.mp4.part", text)

    def test_cleared_size_uses_only_the_trashed_part_bytes(self) -> None:
        """일부 임시 파일만 옮겼을 때 확보 용량이 미리보기 합이 아니라 옮긴 크기인지 검증"""
        self.seed_records()
        failed = self.write_file(os.path.join(self.root_a, "sub", "b.mp4.part"), 40)

        def trash(path: str) -> bool:
            if path == failed:
                return False
            return self._trash(path)

        with mock.patch.object(storage_module, "move_to_trash", side_effect=trash):
            text = self.execute_and_wait("current", ("part_files",))
        self.assertIn("기록 1건", text)
        self.assertIn(controller_module._format_size(20), text)
        self.assertNotIn(controller_module._format_size(60), text)
        self.assertIn(FAILURE_HEADER_TEXT, text)
        self.assertTrue(os.path.isfile(failed))


class SlowCleanupTest(_IsolatedCleanupCase):
    """느린 저장 데이터 정리의 비동기 실행, 중복 차단, 종료 대기와 오류 복구 검증"""

    def test_slow_cleanup_returns_immediately_and_runs_off_gui_thread(self) -> None:
        """느린 정리는 바로 반환하고 실행 중 상태와 반응성을 보이며 결과는 끝난 뒤 화면 스레드에서 반영되는지 검증"""
        storage = _BlockingStorage(result=CleanupPlanResult({"probe_cache": 2}, {}))
        self.addCleanup(self.controller.shutdown)
        self.addCleanup(storage.release.set)
        main_thread = threading.get_ident()
        recorded: list[tuple[str, int]] = []
        completed_texts: list[str] = []

        def _on_completed(text: str) -> None:
            completed_texts.append(text)
            recorded.append(("completed", threading.get_ident()))

        def _execute(keys: Sequence[CleanupItemKey], scope: CleanupScope, root_spec: str) -> CleanupPlanResult:
            recorded.append(("storage-start", threading.get_ident()))
            try:
                return storage.execute(keys, scope, root_spec)
            finally:
                recorded.append(("storage-end", threading.get_ident()))

        with mock.patch.object(
            self.window,
            "set_status_text",
            side_effect=lambda text, _tooltip="": (
                self.window.status_texts.append(text),
                recorded.append(("status", threading.get_ident())),
            ),
        ):
            # - 의존성 묶음이 상태 줄 콜백을 처음 만들 때 붙들므로 대역을 건 뒤 미리 만듦
            self.assertIs(self.controller._deps.session, self.window._session)
            with (
                mock.patch.object(self.controller._storage, "execute", side_effect=_execute),
                mock.patch.object(
                    self.controller,
                    "_refresh_after_storage_cleanup",
                    side_effect=lambda *_args: recorded.append(("resync", threading.get_ident())),
                ),
                mock.patch.object(
                    self.controller.ui_resets,
                    "apply",
                    side_effect=lambda *_args: recorded.append(("ui", threading.get_ident())),
                ),
                mock.patch.object(
                    self.window._session,
                    "persist",
                    side_effect=lambda: recorded.append(("persist", threading.get_ident())),
                ),
            ):
                started_at = time.monotonic()
                result = self.controller.execute_cleanup(
                    "current",
                    ("probe_cache", "column_order"),
                    on_completed=_on_completed,
                )
                elapsed = time.monotonic() - started_at
                self.assertIsNone(result)
                self.assertLess(elapsed, 1.0)
                self.assertTrue(self.controller.is_running())
                self.assertEqual(self.controller.busy_reason(), CLEANUP_BUSY_TEXT)
                self.assertTrue(wait_until(storage.started.is_set, timeout_ms=THREAD_WAIT_MS))
                self.assertEqual(len(storage.thread_ids), 1)
                self.assertNotEqual(storage.thread_ids[0], main_thread)
                self.assertEqual(recorded, [("storage-start", storage.thread_ids[0])])
                # - 워커가 막혀 있어도 화면 이벤트 루프가 계속 돌아 타이머가 발화함
                timer_fired: list[bool] = []
                timer = QTimer()
                timer.setSingleShot(True)
                timer.timeout.connect(lambda: timer_fired.append(True))
                timer.start(0)
                self.assertTrue(wait_until(lambda: timer_fired == [True], timeout_ms=1000))
                self.assertEqual(self.window.status_texts, [])
                self.assertEqual(completed_texts, [])
                self.assertEqual([name for name, _tid in recorded], ["storage-start"])
                storage.release.set()
                self.assertTrue(
                    wait_until(lambda: bool(completed_texts), timeout_ms=THREAD_WAIT_MS)
                )
        self.assertEqual(
            [name for name, _tid in recorded],
            ["storage-start", "storage-end", "resync", "ui", "persist", "status", "completed"],
        )
        self.assertEqual(len(storage.thread_ids), 1)
        self.assertTrue(all(tid == storage.thread_ids[0] for _name, tid in recorded[:2]))
        self.assertNotEqual(recorded[0][1], main_thread)
        self.assertTrue(all(tid == main_thread for _name, tid in recorded[2:]))
        self.assertFalse(self.controller.is_running())
        text = completed_texts[0]
        self.assertIn("기록 2건", text)
        self.assertIn("화면 및 설정 1개 항목", text)
        self.assertEqual(self.window.status_texts, [text.replace("\n", " ")])

    def test_repeated_execute_and_open_while_running_are_blocked(self) -> None:
        """실행 중에는 두 번째 실행과 대화상자 열기를 거절하고 저장 데이터를 다시 건드리지 않는지 검증"""
        storage = _BlockingStorage(result=CleanupPlanResult({"probe_cache": 1}, {}))
        self.addCleanup(self.controller.shutdown)
        self.addCleanup(storage.release.set)
        first_texts: list[str] = []
        second_texts: list[str] = []
        second_errors: list[str] = []
        with (
            mock.patch.object(self.controller._storage, "execute", side_effect=storage.execute),
            mock.patch.object(controller_module.QMessageBox, "information") as information,
            mock.patch.object(controller_module, "DataCleanupDialog") as dialog_factory,
        ):
            self.assertIsNone(
                self.controller.execute_cleanup("current", ("probe_cache",), on_completed=first_texts.append)
            )
            self.assertTrue(wait_until(storage.started.is_set, timeout_ms=THREAD_WAIT_MS))
            self.assertEqual(self.controller.busy_reason(), CLEANUP_BUSY_TEXT)
            self.assertIsNone(
                self.controller.execute_cleanup(
                    "current",
                    ("probe_cache",),
                    on_completed=second_texts.append,
                    on_failed=second_errors.append,
                )
            )
            QApplication.processEvents()
            self.assertEqual(storage.calls, 1)
            self.assertEqual(second_texts, [])
            self.assertEqual(second_errors, [])
            self.controller.open_dialog()
            dialog_factory.assert_not_called()
            information.assert_called_once()
            self.assertEqual(information.call_args.args[2], CLEANUP_BUSY_TEXT)
            storage.release.set()
            self.assertTrue(wait_until(lambda: bool(first_texts), timeout_ms=THREAD_WAIT_MS))
        self.assertEqual(len(first_texts), 1)
        self.assertEqual(second_texts, [])
        self.assertFalse(self.controller.is_running())
        self.assertEqual(self.controller.busy_reason(), "")

    def test_shutdown_waits_for_running_cleanup_without_applying_result(self) -> None:
        """실행 중 종료하면 스레드 완료를 기다린 뒤 결과를 반영하지 않고 수거하는지 검증"""
        storage = _BlockingStorage(result=CleanupPlanResult({"probe_cache": 1}, {}))
        self.addCleanup(storage.release.set)
        texts: list[str] = []
        errors: list[str] = []
        with mock.patch.object(self.controller._storage, "execute", side_effect=storage.execute):
            self.controller.execute_cleanup(
                "current",
                ("probe_cache",),
                on_completed=texts.append,
                on_failed=errors.append,
            )
            self.assertTrue(wait_until(storage.started.is_set, timeout_ms=THREAD_WAIT_MS))
            thread = self.controller._cleanup_thread
            self.assertIsNotNone(thread)
            assert thread is not None
            self.assertTrue(thread.isRunning())
            shutdown_started = threading.Event()

            def _run_shutdown() -> None:
                shutdown_started.set()
                self.controller.shutdown()

            shutdown_thread = threading.Thread(target=_run_shutdown)
            shutdown_thread.start()
            self.assertTrue(shutdown_started.wait(timeout=2.0))
            self.assertTrue(
                wait_until(lambda: self.controller._cleanup_thread is None, timeout_ms=THREAD_WAIT_MS)
            )
            self.assertTrue(shutdown_thread.is_alive())
            self.assertTrue(thread.isRunning())
            storage.release.set()
            shutdown_thread.join(timeout=THREAD_WAIT_MS / 1000)
            self.assertFalse(shutdown_thread.is_alive())
            self.assertFalse(thread.isRunning())
            self.assertTrue(
                wait_until(lambda: not controller_module._LIVE_CLEANUP_THREADS, timeout_ms=THREAD_WAIT_MS)
            )
            QApplication.processEvents()
        self.assertEqual(texts, [])
        self.assertEqual(errors, [])
        self.assertFalse(self.controller.is_running())
        self.assertEqual(self.controller.busy_reason(), "")
        self.assertEqual(self.window.status_texts, [])

    def test_shutdown_without_running_cleanup_is_noop(self) -> None:
        """실행 중이 아닐 때 종료 정리는 아무것도 하지 않고 컨트롤러를 계속 쓸 수 있는지 검증"""
        self.seed_records()
        self.controller.shutdown()
        self.assertFalse(self.controller.is_running())
        text = self.execute_and_wait("current", ("probe_cache",))
        self.assertIn("기록 1건", text)

    def test_unexpected_storage_error_reports_error_notice_and_unlocks(self) -> None:
        """대화상자 없이 실행한 저장 데이터 정리가 예기치 못하게 실패해도 오류 안내를 보이고 상태를 푸는지 검증"""
        with (
            mock.patch.object(self.controller._storage, "execute", side_effect=RuntimeError("boom")),
            mock.patch.object(controller_module.QMessageBox, "critical") as critical,
            self.assertLogs(controller_module.logger, level="ERROR"),
        ):
            self.assertIsNone(self.controller.execute_cleanup("current", ("probe_cache",)))
            self.assertTrue(wait_until(lambda: critical.called, timeout_ms=THREAD_WAIT_MS))
        self.assertEqual(critical.call_args.args[1], CLEANUP_ERROR_TITLE)
        body = critical.call_args.args[2]
        self.assertIn(CLEANUP_ERROR_TEXT, body)
        self.assertIn("boom", body)
        self.assertFalse(self.controller.is_running())
        self.assertEqual(self.controller.busy_reason(), "")
        self.assertEqual(self.window.status_texts, [])


class UiChecksTest(unittest.TestCase):
    """화면, 설정 항목별 변경 여부 확인 검증"""

    def setUp(self) -> None:
        self.window = _Window()
        self.controller = _controller(self.window)

    def test_default_state_reports_no_change(self) -> None:
        """기본 상태에서는 모든 항목이 바뀌지 않은 것으로 보는지 검증"""
        checks = self.controller.ui_resets.checks()
        self.assertEqual(len(checks), len(UI_RESET_CLEANUP_ITEM_KEYS))
        for key, check in checks.items():
            with self.subTest(key=key):
                self.assertFalse(check())

    def test_column_layout_changes_are_detected(self) -> None:
        """열 순서, 너비, 숨김 변경을 각각 감지하는지 검증"""
        view = self.window.table_view
        view.filter_header.order = [1, 0, 2, 3]
        self.assertTrue(self.controller.ui_resets.column_order_changed())
        view.user_resized_name_col = True
        self.assertTrue(self.controller.ui_resets.column_widths_changed())
        view.user_resized_cols = {1}
        self.assertTrue(self.controller.ui_resets.column_widths_changed())
        view.hidden = {0}
        self.assertTrue(self.controller.ui_resets.column_visibility_changed())

    def test_sort_group_changes_are_detected(self) -> None:
        """정렬, 필터, 검색어, 그룹 변경을 각각 감지하는지 검증"""
        self.window.proxy_model.sort_stack.append("name")
        self.assertTrue(self.controller.ui_resets.sort_group_changed())
        self.window.proxy_model.sort_stack.clear()
        self.window.proxy_model.filter_active = True
        self.assertTrue(self.controller.ui_resets.sort_group_changed())
        self.window.proxy_model.filter_active = False
        self.window.filter_bar.search_edit._text = "clip"
        self.assertTrue(self.controller.ui_resets.sort_group_changed())
        self.window.filter_bar.search_edit._text = ""
        self.window.table_view.group_model.group_by = "folder"
        self.assertTrue(self.controller.ui_resets.sort_group_changed())

    def test_layout_changes_are_detected(self) -> None:
        """창 배치와 최근 폴더 기억 변경을 감지하는지 검증"""
        layout = self.window._session.state.ui.layout
        layout.window_geometry = "abc"
        self.assertTrue(self.controller.ui_resets.window_geometry_changed())
        layout.window_geometry = ""
        layout.top_area_collapsed = True
        self.assertTrue(self.controller.ui_resets.window_geometry_changed())
        layout.top_area_collapsed = False
        layout.table_left_scroll = 120
        self.assertTrue(self.controller.ui_resets.window_geometry_changed())
        layout.table_left_scroll = 0
        self.window._session.state.paths.recent_dirs = [ROOT]
        self.assertTrue(self.controller.ui_resets.recent_dirs_changed())
        self.window._session.state.paths.recent_dirs = []
        layout.table_top_filename = "a.mp4"
        self.assertTrue(self.controller.ui_resets.recent_dirs_changed())
        layout.table_top_filename = ""
        layout.table_current_filename = "a.mp4"
        self.assertTrue(self.controller.ui_resets.recent_dirs_changed())

    def test_settings_changes_are_detected(self) -> None:
        """기준, 인코딩, 일반 표시, 단축키, 예외 규칙 변경을 감지하는지 검증"""
        state = self.window._session.state
        state.analysis.thresholds = ThresholdsConfig(over_bitrate_ratio=9.0)
        self.assertTrue(self.controller.ui_resets.criteria_changed())
        state.analysis.thresholds = ThresholdsConfig()
        state.analysis.encode = EncodeConfig(baseline_cq=30)
        self.assertTrue(self.controller.ui_resets.encode_settings_changed())
        state.analysis.encode = EncodeConfig()
        state.execution = ExecutionConfig(concurrent_jobs=2)
        self.assertTrue(self.controller.ui_resets.encode_settings_changed())
        state.execution = ExecutionConfig()
        state.ui.recursive_scan = True
        self.assertTrue(self.controller.ui_resets.general_display_changed())
        state.ui.recursive_scan = False
        state.ui.shortcuts = {"file.open_dir": "Ctrl+Q"}
        self.assertTrue(self.controller.ui_resets.shortcuts_changed())
        state.ui.shortcuts = {}
        state.ui.exception_tokens = ["bad"]
        self.assertTrue(self.controller.ui_resets.exception_rules_changed())
        state.ui.exception_tokens = []
        state.ui.disabled_exception_tokens = ["worse"]
        self.assertTrue(self.controller.ui_resets.exception_rules_changed())


class UiResetsTest(unittest.TestCase):
    """화면, 설정 항목별 초기화 검증"""

    auto_fit_visible_columns: mock.MagicMock

    def setUp(self) -> None:
        self.window = _Window()
        self.controller = _controller(self.window)
        for name in (
            "auto_fit_visible_columns",
        ):
            patcher = mock.patch.object(ui_resets_module, name, return_value="layout")
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        store_patcher = mock.patch.object(
            ui_resets_module,
            "store_preset_layout",
            side_effect=lambda _view, layout, _key: setattr(
                layout, "table_header_state", "layout"
            ),
        )
        self.store_preset_layout = store_patcher.start()
        self.addCleanup(store_patcher.stop)

    def test_temporary_view_does_not_store_the_on_screen_column_layout(self) -> None:
        """인코딩 임시 보기 중 열 배치 반영은 화면 라벨만 맞추고 저장 배치를 건드리지 않는지 검증"""
        self.window._session.view_override_active = True

        self.controller.ui_resets.persist_columns()

        self.store_preset_layout.assert_not_called()
        self.assertEqual(self.window.table_display.sync_calls, 1)

    def test_column_order_is_restored_and_saved(self) -> None:
        """열 순서를 기본 순서로 되돌리고 저장 상태에 반영하는지 검증"""
        self.window.table_view.filter_header.order = [2, 3, 0, 1]
        self.controller.ui_resets.reset_column_order()
        self.assertEqual(self.window.table_view.filter_header.order, list(DEFAULT_COL_ORDER))
        self.assertEqual(self.window._session.state.ui.layout.table_header_state, "layout")
        self.assertEqual(self.window.table_display.sync_calls, 1)

    def test_column_widths_are_refit(self) -> None:
        """열 너비를 보이는 열과 이름 열 기준으로 다시 맞추는지 검증"""
        self.window.filter_bar.compact = True
        self.controller.ui_resets.reset_column_widths()
        self.auto_fit_visible_columns.assert_called_once()
        self.assertEqual(self.auto_fit_visible_columns.call_args.kwargs["compact"], True)
        self.assertEqual(self.window.table_view.name_fit_calls, [True])

    def test_column_width_reset_clears_user_resize_flags(self) -> None:
        """열 너비를 되돌린 뒤 사용자 조절 표시도 지워 기본값과 같아지는지 검증"""
        view = self.window.table_view
        view.user_resized_name_col = True
        view.user_resized_cols = {1, 2}
        self.assertTrue(self.controller.ui_resets.column_widths_changed())
        self.controller.ui_resets.reset_column_widths()
        self.assertFalse(view.has_user_resized_columns())
        self.assertFalse(self.controller.ui_resets.column_widths_changed())

    def test_column_visibility_is_restored(self) -> None:
        """숨김 열을 기본 숨김 열만 남기도록 되돌리는지 검증"""
        self.window.table_view.hidden = {0, 1}
        self.controller.ui_resets.reset_column_visibility()
        self.assertEqual(self.window.table_view.hidden, set(DEFAULT_HIDDEN_COLS))

    def test_column_visibility_reset_uses_the_active_presets_default_columns(self) -> None:
        """기술 사양 프리셋에서 표시 초기화가 기본 프리셋 표시 열이 아니라 그 프리셋의 기본 표시 열로 되돌리는지 검증"""
        from src.gui.constants import PRESET_SPECS
        from src.gui.table.column_presets import hidden_columns_for_preset

        self.window._session.state.ui.layout.column_preset = PRESET_SPECS
        # - 대역 표는 열이 5개뿐이라 프리셋 숨김 열 중 표 범위 안의 것만 남음
        columns = self.window.table_model.columnCount()
        specs_hidden = {col for col in hidden_columns_for_preset(PRESET_SPECS) if col < columns}
        self.assertNotEqual(specs_hidden, set(DEFAULT_HIDDEN_COLS))
        self.window.table_view.hidden = set(DEFAULT_HIDDEN_COLS)
        self.assertTrue(self.controller.ui_resets.column_visibility_changed())

        self.controller.ui_resets.reset_column_visibility()

        self.assertEqual(self.window.table_view.hidden, specs_hidden)

    def test_sort_group_filters_are_cleared(self) -> None:
        """정렬, 그룹, 필터, 검색어, 여백 확인 필요 칩과 저장 상태를 모두 지우는지 검증"""
        state = self.window._session.state
        state.ui.filters.search = "clip"
        state.ui.filters.columns = {"name": ColumnFilterSnapshot(text_query="a")}
        state.ui.filters.sort_keys = [("name", True)]
        self.window.table_view.group_model.group_by = "folder"
        self.window.proxy_model.set_review_only(True)
        self.controller.ui_resets.reset_sort_group()
        self.assertEqual(self.window.table_view.reset_calls, 1)
        self.assertEqual(self.window.table_view.group_model.group_by, "")
        self.assertEqual(self.window.table_view.group_model.expanded, 1)
        self.assertEqual(self.window.filter_bar.row_group, ("", "", 0))
        self.assertEqual(self.window.proxy_model.cleared, 1)
        # - 칩은 시그널 없이 꺼지므로 프록시 보기 필터와 고정 행도 함께 풀려야 표가 걸러진 채 남지 않음
        self.assertEqual(self.window.filter_bar.chip_filters_cleared, 1)
        self.assertFalse(self.window.proxy_model.review_only)
        self.assertFalse(self.controller.ui_resets.sort_group_changed())
        self.assertEqual(self.window.filter_bar.search_edit.text(), "")
        self.assertEqual(state.ui.filters.search, "")
        self.assertEqual(state.ui.filters.columns, {})
        self.assertEqual(state.ui.filters.sort_keys, [])
        self.assertEqual(state.ui.filters.group_by, "")

    def test_window_geometry_is_restored(self) -> None:
        """창 크기를 기본값으로 되돌리고 상단 영역을 펼치며 가로 스크롤 저장값을 지우는지 검증"""
        self.controller.ui_resets.reset_window_geometry()
        self.assertFalse(self.window.top_area.collapsed)
        layout = self.window._session.state.ui.layout
        self.assertEqual(layout.window_geometry, "")
        self.assertFalse(layout.top_area_collapsed)
        self.assertEqual(layout.table_left_scroll, 0)

    def test_recent_dirs_and_selection_are_cleared(self) -> None:
        """최근 폴더와 표 선택 기억을 지우고 저장소를 닫는지 검증"""
        store = mock.MagicMock()
        with mock.patch.object(storage_module, "open_default_store", return_value=store):
            self.controller.ui_resets.reset_recent_dirs_selection()
        self.assertEqual(len(self.window._session.recent_clears), 1)
        store.clear_table_selections.assert_called_once()
        store.clear_table_view_positions.assert_called_once()
        store.clear_table_view_states.assert_not_called()
        store.close.assert_called_once()
        self.assertEqual(self.window._session.selection_clears, 1)
        layout = self.window._session.state.ui.layout
        self.assertEqual(layout.table_top_filename, "")
        self.assertEqual(layout.table_top_row, 0)
        self.assertEqual(layout.table_current_filename, "")

    def test_criteria_are_reset_and_reapplied(self) -> None:
        """판별 기준을 기본값으로 되돌리고 분류기와 표에 반영하는지 검증"""
        state = self.window._session.state
        state.analysis.thresholds = ThresholdsConfig(over_bitrate_ratio=9.0)
        self.controller.ui_resets.reset_criteria()
        self.assertEqual(state.analysis.thresholds, ThresholdsConfig())
        self.assertEqual(len(self.window._session.sync_calls), 1)
        classifier = self.window._session.classifier
        assert classifier is not None
        self.assertEqual(len(classifier.configs), 1)
        self.assertEqual(self.window.re_evaluate_calls, 1)

    def test_encode_settings_are_reset(self) -> None:
        """인코딩 설정과 실행 설정을 기본값으로 되돌리는지 검증"""
        state = self.window._session.state
        state.analysis.encode = EncodeConfig(baseline_cq=30)
        self.controller.ui_resets.reset_encode_settings()
        self.assertEqual(state.analysis.encode, EncodeConfig())
        self.assertEqual(state.execution, ExecutionConfig())

    def test_general_display_is_reset(self) -> None:
        """일반, 표시 설정과 테마, 좁게 보기, 위젯을 기본값으로 되돌리는지 검증"""
        state = self.window._session.state
        state.ui.recursive_scan = True
        state.ui.preview_volume = 20
        self.controller.ui_resets.reset_general_display()
        self.assertFalse(state.ui.recursive_scan)
        self.assertEqual(self.window.table_display.compact_calls[-1], state.ui.compact_table)
        self.assertEqual(len(self.window._theme_mgr.modes), 1)
        self.assertEqual(self.window.sync_calls, 1)

    def test_stage_background_counts_as_a_general_display_change(self) -> None:
        """배경 색과 영상 테두리 변경을 일반 표시 설정 변경으로 보는지 검증"""
        state = self.window._session.state
        self.assertFalse(self.controller.ui_resets.general_display_changed())
        state.ui.preview_background = "gray"
        self.assertTrue(self.controller.ui_resets.general_display_changed())
        state.ui.preview_background = "black"
        state.ui.preview_frame_outline = True
        self.assertTrue(self.controller.ui_resets.general_display_changed())

    def test_magnify_filter_counts_as_a_general_display_change(self) -> None:
        """확대 표시 방식 변경을 일반 표시 설정 변경으로 보는지 검증"""
        state = self.window._session.state
        self.assertFalse(self.controller.ui_resets.general_display_changed())
        state.ui.compare_magnify_filter = "nearest"
        self.assertTrue(self.controller.ui_resets.general_display_changed())

    def test_general_display_reset_restores_the_stage_background_and_outline(self) -> None:
        """일반 표시 설정 초기화가 배경 색과 영상 테두리도 기본값으로 되돌리는지 검증"""
        state = self.window._session.state
        state.ui.preview_background = "white"
        state.ui.preview_frame_outline = True
        self.controller.ui_resets.reset_general_display()
        self.assertEqual(state.ui.preview_background, "black")
        self.assertFalse(state.ui.preview_frame_outline)

    def test_general_display_reset_restores_the_magnify_filter(self) -> None:
        """일반 표시 설정 초기화가 확대 표시 방식을 선명하게(기본)로 되돌리는지 검증"""
        state = self.window._session.state
        state.ui.compare_magnify_filter = "lanczos"
        self.controller.ui_resets.reset_general_display()
        self.assertEqual(state.ui.compare_magnify_filter, "bicubic")

    def test_general_display_reset_refreshes_the_open_preview_stage(self) -> None:
        """일반 표시 설정 초기화가 열려 있는 미리 보기 창에 배경, 테두리, 확대 표시 방식을 다시 적용하는지 검증"""
        self.window._preview.make_window()
        self.controller.ui_resets.reset_general_display()
        self.assertEqual(self.window._preview.stage_refreshes, 1)

    def test_general_display_reset_without_a_preview_window_is_quiet(self) -> None:
        """미리 보기 창을 만든 적이 없으면 초기화가 새로 고침을 요청하지 않는지 검증"""
        self.controller.ui_resets.reset_general_display()
        self.assertEqual(self.window._preview.stage_refreshes, 0)

    def test_shortcuts_are_reset(self) -> None:
        """사용자 지정 단축키를 지우고 컨트롤러에 적용하는지 검증"""
        self.window._session.state.ui.shortcuts = {"file.open_dir": "Ctrl+Q"}
        self.controller.ui_resets.reset_shortcuts()
        self.assertEqual(self.window._session.state.ui.shortcuts, {})
        self.assertEqual(self.window.shortcuts.applied[-1], {})

    def test_exception_rules_are_reset(self) -> None:
        """예외 규칙과 비활성 목록을 지우고 분류기, 필터 바에 반영하는지 검증"""
        state = self.window._session.state
        state.ui.exception_tokens = ["bad"]
        state.ui.disabled_exception_tokens = ["worse"]
        classifier = self.window._session.classifier
        assert classifier is not None
        self.controller.ui_resets.reset_exception_rules()
        self.assertEqual(state.ui.exception_tokens, [])
        self.assertEqual(state.ui.disabled_exception_tokens, [])
        self.assertEqual(self.window.filter_bar.exception_tokens, [])
        self.assertEqual(self.window.filter_bar.disabled_exception_count, 0)
        self.assertEqual(classifier.exception_tokens[-1], [])


class ServiceConstructionTest(unittest.TestCase):
    """저장 데이터 서비스 구성 검증"""

    def test_service_opens_and_closes_store_per_call(self) -> None:
        """기본 저장소와 두 이력, 설정 파일 경로로 서비스를 만들고 호출마다 연결을 닫는지 검증"""
        storage = storage_module.CleanupStorage()
        store = mock.MagicMock(db_path=os.path.join(ROOT, "data", "video_cache.sqlite3"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with (
            mock.patch.object(storage_module, "open_default_store", return_value=store) as open_store,
            mock.patch.object(storage_module, "FrameAnalysisStore") as frame_store,
            mock.patch.object(storage_module, "EncodeHistory") as history,
            mock.patch.object(storage_module, "EncodeOutputHistory") as output_history,
            mock.patch.object(
                storage_module,
                "get_state_path",
                return_value=os.path.join(tmp.name, "config.json"),
            ),
        ):
            with storage.connection() as first:
                state_files = storage.state_files()
            with storage.connection() as second:
                pass
        self.assertIsNot(first, second)
        self.assertEqual(open_store.call_count, 2)
        self.assertEqual(store.close.call_count, 2)
        frame_store.assert_called_with(store.db_path)
        history.assert_called_with(store.db_path)
        output_history.assert_called_with(store.db_path)
        output_history.return_value.close.assert_called()
        history.return_value.close.assert_called()
        frame_store.return_value.close.assert_called()
        self.assertEqual(set(state_files), set(UI_RESET_CLEANUP_ITEM_KEYS))
        self.assertEqual(state_files["column_order"], os.path.join(tmp.name, "config.json"))

    def test_service_gets_trash_and_movable_check(self) -> None:
        """정리 서비스에 휴지통 옮기기와 영구 삭제 위험 판정을 함께 넘기는지 검증"""
        storage = storage_module.CleanupStorage()
        store = mock.MagicMock(db_path=os.path.join(ROOT, "data", "video_cache.sqlite3"))
        with (
            mock.patch.object(storage_module, "open_default_store", return_value=store),
            mock.patch.object(storage_module, "FrameAnalysisStore"),
            mock.patch.object(storage_module, "EncodeHistory"),
            mock.patch.object(storage_module, "EncodeOutputHistory"),
            mock.patch.object(storage_module, "get_state_path", return_value=os.path.join(ROOT, "config.json")),
            mock.patch.object(storage_module, "DataCleanupService") as service_class,
            storage.connection(),
        ):
            pass
        kwargs = service_class.call_args.kwargs
        self.assertEqual(kwargs["trash_fn"], storage_module.move_to_trash)
        self.assertEqual(kwargs["movable_fn"], storage_module.movable_to_trash)

    def test_movable_to_trash_rejects_unconfirmed_drives(self) -> None:
        """휴지통을 확인할 수 없는 드라이브의 임시 파일은 옮길 수 없는 것으로 보는지 검증"""
        with mock.patch.object(storage_module, "needs_permanent_confirm", return_value=False):
            self.assertTrue(storage_module.movable_to_trash(os.path.join(ROOT, "a.mp4.part")))
        with mock.patch.object(storage_module, "needs_permanent_confirm", return_value=True):
            self.assertFalse(storage_module.movable_to_trash(os.path.join(ROOT, "b.mp4.part")))

    def test_state_is_read_from_session_every_time(self) -> None:
        """설정 초기화로 세션 상태가 새 인스턴스로 바뀌어도 최신 상태를 읽는지 검증"""
        window = _Window()
        controller = _controller(window)
        self.assertFalse(controller.ui_resets.checks()["column_order"]())
        replacement = AppState()
        replacement.ui.shortcuts = {"file.open_dir": "Ctrl+Q"}
        window._session.state = replacement
        self.assertTrue(controller.ui_resets.checks()["shortcuts_settings"]())


if __name__ == "__main__":
    unittest.main(verbosity=2)

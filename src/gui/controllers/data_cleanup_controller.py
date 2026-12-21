"""통합 데이터 정리 및 초기화 대화상자와 메인 창 상태를 잇는 컨트롤러

- 저장 데이터(범주 1, 2)는 `CleanupStorage`가 호출 단위 연결로 지우고, 화면 배치와 설정(범주 3, 4)은 `CleanupUiResets`가 되돌림
- 미리보기는 저장 데이터를 저장소에서, 화면과 설정을 현재 화면 값과 AppState에서 읽어 실제 화면 상태와 맞춤
- 분석, 화질 분석, 인코딩 배치, 교체 대기 동작이 실행 중이면 대화상자를 열지 않고 실행 확정 때 한 번 더 확인
- 저장 데이터 실행은 화면 밖 QThread에서 수행하고, 끝난 뒤 화면 스레드에서 재동기화, 화면/설정 초기화, 저장, 상태 줄, 결과 안내 순서로 반영
- 실행 중에는 대화상자를 닫기 불가 안내 상태로 두고 두 번째 실행이나 대화상자 열기를 거절
- 정리 순서는 저장 데이터 실행, 분석/인코딩 상태 재동기화, 선택한 화면 항목 복원, 저장, 상태 줄 순서로 유지
- 메인 창이 이 모듈을 임포트하므로 창 클래스를 직접 임포트하지 않고 프로토콜과 이름 조회로만 연결
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any, Protocol, cast

from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QMessageBox, QWidget

from src.core.encode.encode_progress_values import bytes_to_mb
from src.core.formatting import format_size_mb
from src.core.workspace_paths import parse_root_dirs
from src.gui.controllers.cleanup_storage import CleanupStorage
from src.gui.controllers.cleanup_ui_resets import CleanupUiResets
from src.gui.controllers.encode_coordinator import EncodeCoordinator
from src.gui.controllers.frame_analysis_controller import FrameAnalysisController
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.controllers.shortcuts_controller import ShortcutsController
from src.gui.controllers.task_runner import TaskRunner
from src.gui.dialogs.data_cleanup_dialog import DataCleanupDialog, DataCleanupRequest
from src.gui.menus.menu_bar import MainMenuController
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from src.gui.theme import ThemeManager
from src.gui.widgets.collapsible_top_area import CollapsibleTopArea
from src.gui.widgets.filter_bar import FilterTuningBar
from src.gui.widgets.header_bar import HeaderBar
from src.gui.window_layout import TableDisplayCoordinator
from src.service.data_cleanup_service import (
    CLEANUP_ITEM_LABELS,
    CLEANUP_SCOPE_ALL,
    CleanupItemKey,
    CleanupItemPreview,
    CleanupPlanResult,
    CleanupScope,
    StoragePreviewFn,
    partition_cleanup_keys,
)

logger = logging.getLogger(__name__)

BUSY_TITLE: str = "데이터 정리 및 초기화"
RESULT_TITLE: str = "데이터 정리 결과"
ANALYSIS_BUSY_TEXT: str = "영상 분석이 실행 중입니다. 분석이 끝난 뒤 데이터 정리를 시작해 주세요."
FRAME_BUSY_TEXT: str = "화질 분석이 실행 중입니다. 화질 분석이 끝난 뒤 데이터 정리를 시작해 주세요."
ENCODE_BUSY_TEXT: str = "인코딩이 실행 중입니다. 인코딩이 끝난 뒤 데이터 정리를 시작해 주세요."
CLEANUP_BUSY_TEXT: str = "데이터 정리를 실행 중입니다. 정리가 끝난 뒤 다시 시도해 주세요."
CLEANUP_ERROR_TITLE: str = "데이터 정리 오류"
CLEANUP_ERROR_TEXT: str = "데이터 정리를 실행하지 못했습니다."
STORAGE_DONE_TEMPLATE: str = "기록 {records}건과 임시 파일 {size}를 정리했습니다."
UI_DONE_TEMPLATE: str = "화면 및 설정 {count}개 항목을 기본값으로 되돌렸습니다."
NOTHING_DONE_TEXT: str = "정리한 항목이 없습니다."
FAILURE_HEADER_TEXT: str = "정리하지 못한 항목이 있습니다."
FAILURE_LINE_TEMPLATE: str = "- {label}: {reason}"
SIZE_DECIMALS: int = 1
# - 메인 창이 이 모듈을 임포트하므로 창 클래스 대신 이름 상수로 비공개 구성 요소를 조회
SESSION_ATTR: str = "_session"
ENCODE_ATTR: str = "_encode"
THEME_ATTR: str = "_theme_mgr"
RE_EVALUATE_ATTR: str = "_re_evaluate_async"
CLEAR_ANALYSIS_VIEW_ATTR: str = "_clear_analysis_view"
PREVIEW_ATTR: str = "_preview"
REFRESH_STAGE_STYLE_ATTR: str = "refresh_stage_style"
SYNC_WIDGETS_ATTR: str = "_sync_widgets_from_session"
# - 표시 데이터가 아니라 저장 기록과 캐시를 지우는 항목이라 실행 뒤 표와 캐시를 다시 읽어야 함
ANALYSIS_STORAGE_KEYS: frozenset[CleanupItemKey] = frozenset(
    {
        "probe_cache",
        "frame_cache",
        "manual_targets",
        "scale_algorithms",
        "crop_exclusions",
        "crop_review_acks",
        "manual_active_frames",
        "vr_overrides",
    }
)
ENCODE_STORAGE_KEYS: frozenset[CleanupItemKey] = frozenset({"discarded_history", "encode_output_history"})
# - 컨트롤러가 먼저 없어져도 실행 중 스레드 객체가 수거되지 않도록 모듈에서 참조를 붙들고, 끝나면 놓음
_LIVE_CLEANUP_THREADS: set[_CleanupExecuteThread] = set()


@dataclass(frozen=True, slots=True)
class _StorageCleanupOutcome:
    """저장 데이터 실행 스레드가 돌려주는 결과 또는 오류 문구"""

    result: CleanupPlanResult | None = None
    error: str = ""


def _execute_storage_cleanup(
    storage: CleanupStorage,
    keys: Sequence[CleanupItemKey],
    scope: CleanupScope,
    root_spec: str,
) -> _StorageCleanupOutcome:
    """워커 스레드에서 저장 데이터를 실행하고 예상치 못한 예외도 결과로 바꿈

    - 워커는 Qt 위젯이나 메인 창 객체를 만지지 않고 저장소 계층만 부름
    """
    try:
        return _StorageCleanupOutcome(result=storage.execute(keys, scope, root_spec))
    except Exception as error:
        logger.exception("데이터 정리 저장 데이터 실행 중 오류")
        return _StorageCleanupOutcome(error=str(error) or type(error).__name__)


class _CleanupExecuteThread(QThread):
    """저장 데이터 정리 실행을 한 번 수행하는 스레드"""

    def __init__(
        self,
        storage: CleanupStorage,
        keys: Sequence[CleanupItemKey],
        scope: CleanupScope,
        root_spec: str,
    ) -> None:
        super().__init__()
        self._storage: CleanupStorage = storage
        self._keys: tuple[CleanupItemKey, ...] = tuple(keys)
        self._scope: CleanupScope = scope
        self._root_spec: str = root_spec
        self.outcome: _StorageCleanupOutcome | None = None

    def run(self) -> None:
        """저장 데이터 정리를 실행해 결과를 인스턴스에 남김"""
        self.outcome = _execute_storage_cleanup(self._storage, self._keys, self._scope, self._root_spec)


@dataclass(frozen=True, slots=True)
class _PendingCleanup:
    """백그라운드 실행이 끝난 뒤 화면 스레드에서 이어 갈 요청과 콜백"""

    scope: CleanupScope
    ui_keys: tuple[CleanupItemKey, ...]
    root_spec: str
    on_completed: Callable[[str], None] | None
    on_failed: Callable[[str], None] | None


class CleanupWindowPort(Protocol):
    """정리 컨트롤러가 쓰는 메인 창의 공개 화면과 상태"""

    table_view: VideoTableView
    table_model: VideoTableModel
    proxy_model: VideoSortFilterProxyModel
    filter_bar: FilterTuningBar
    top_area: CollapsibleTopArea
    header_bar: HeaderBar
    menu: MainMenuController
    frame_analysis: FrameAnalysisController
    table_display: TableDisplayCoordinator
    shortcuts: ShortcutsController

    @property
    def task_runner(self) -> TaskRunner:
        """비동기 작업 실행 컨트롤러"""
        ...

    def set_status_text(self, text: str, tooltip: str = "") -> None:
        """하단 상태 줄 문구 설정"""
        ...


@dataclass(frozen=True, slots=True)
class DataCleanupDeps:
    """컨트롤러가 메인 창에서 쓰는 의존성 묶음

    - 설정 상태는 설정 초기화 때 세션에서 새 인스턴스로 바뀌므로 여기에 담지 않고 `session.state`로 읽음
    """

    parent: QWidget
    session: SessionCoordinator
    table_view: VideoTableView
    table_model: VideoTableModel
    proxy_model: VideoSortFilterProxyModel
    filter_bar: FilterTuningBar
    top_area: CollapsibleTopArea
    header_bar: HeaderBar
    menu: MainMenuController
    frame_analysis: FrameAnalysisController
    encode: EncodeCoordinator
    table_display: TableDisplayCoordinator
    shortcuts: ShortcutsController
    theme: ThemeManager
    sync_widgets: Callable[[], None]
    re_evaluate: Callable[[], None]
    # - 분석 캐시를 지우면 메모리 재평가가 결과를 못 만들므로 창의 분석 뷰를 직접 비울 때 씀
    clear_analysis_view: Callable[[], None] | None
    refresh_preview_stage_style: Callable[[], None]
    set_status: Callable[[str], None]
    is_analysis_busy: Callable[[], bool]


def _member(owner: object, name: str) -> Any:
    """이름으로 메인 창 구성 요소 조회. 창 모듈과의 임포트 순환을 피하려고 이름으로 받음"""
    return getattr(owner, name, None)


def _refresh_preview_stage_style(window: object) -> None:
    """열린 미리 보기 창에 바뀐 배경 색, 영상 테두리, 확대 표시 방식을 다시 적용

    - 창은 처음 미리 보기 때 만들어지므로 없으면 아무 것도 하지 않고, 다음에 만들 때 저장값을 읽음
    """
    preview = _member(window, PREVIEW_ATTR)
    preview_window = _member(preview, "builtin_window")
    refresh = _member(preview_window, REFRESH_STAGE_STYLE_ATTR)
    if callable(refresh):
        refresh()


def _resolve_deps(window: CleanupWindowPort) -> DataCleanupDeps:
    """메인 창에서 정리 실행에 필요한 의존성을 모음"""
    session = cast("SessionCoordinator", _member(window, SESSION_ATTR))
    return DataCleanupDeps(
        parent=cast("QWidget", window),
        session=session,
        table_view=window.table_view,
        table_model=window.table_model,
        proxy_model=window.proxy_model,
        filter_bar=window.filter_bar,
        top_area=window.top_area,
        header_bar=window.header_bar,
        menu=window.menu,
        frame_analysis=window.frame_analysis,
        encode=cast("EncodeCoordinator", _member(window, ENCODE_ATTR)),
        table_display=window.table_display,
        shortcuts=window.shortcuts,
        theme=cast("ThemeManager", _member(window, THEME_ATTR)),
        sync_widgets=cast("Callable[[], None]", _member(window, SYNC_WIDGETS_ATTR)),
        re_evaluate=cast("Callable[[], None]", _member(window, RE_EVALUATE_ATTR)),
        clear_analysis_view=cast("Callable[[], None] | None", _member(window, CLEAR_ANALYSIS_VIEW_ATTR)),
        refresh_preview_stage_style=lambda: _refresh_preview_stage_style(window),
        set_status=window.set_status_text,
        is_analysis_busy=window.task_runner.is_running,
    )


def _format_size(size_bytes: int) -> str:
    """확보 용량을 단위에 맞춰 표시"""
    return format_size_mb(bytes_to_mb(size_bytes), SIZE_DECIMALS, unit="auto")


def result_text(result: CleanupPlanResult, ui_count: int, freed_bytes: int) -> str:
    """정리 결과를 건수, 확보 용량, 초기화 항목 수, 실패 사유 순서로 안내"""
    parts: list[str] = []
    records = sum(result.cleared_counts.values())
    if records > 0 or freed_bytes > 0:
        parts.append(STORAGE_DONE_TEMPLATE.format(records=records, size=_format_size(freed_bytes)))
    if ui_count > 0:
        parts.append(UI_DONE_TEMPLATE.format(count=ui_count))
    if result.errors:
        details = "\n".join(
            FAILURE_LINE_TEMPLATE.format(label=CLEANUP_ITEM_LABELS[key], reason=reason)
            for key, reason in result.errors.items()
        )
        parts.append(f"{FAILURE_HEADER_TEXT}\n{details}")
    return "\n".join(parts) if parts else NOTHING_DONE_TEXT


class DataCleanupController:
    """데이터 정리 대화상자의 미리보기와 실행을 메인 창 상태에 연결"""

    def __init__(self, main_window: CleanupWindowPort) -> None:
        self._window: CleanupWindowPort = main_window
        self._deps_cache: DataCleanupDeps | None = None
        self._ui_cache: CleanupUiResets | None = None
        self._storage: CleanupStorage = CleanupStorage()
        self._cleanup_thread: _CleanupExecuteThread | None = None
        self._pending: _PendingCleanup | None = None

    @property
    def _deps(self) -> DataCleanupDeps:
        """메인 창 구성 요소는 창 생성이 끝난 뒤 처음 쓸 때 모음"""
        if self._deps_cache is None:
            self._deps_cache = _resolve_deps(self._window)
        return self._deps_cache

    @property
    def ui_resets(self) -> CleanupUiResets:
        """화면과 설정 항목의 기본값 비교와 복원. 세션 상태는 호출 때 읽음"""
        if self._ui_cache is None:
            self._ui_cache = CleanupUiResets(self._deps, self._storage)
        return self._ui_cache

    def is_running(self) -> bool:
        """저장 데이터 정리 실행이 진행 중인지"""
        return self._cleanup_thread is not None

    def busy_reason(self) -> str:
        """정리를 시작할 수 없는 사유. 실행 중인 작업이 없으면 빈 문자열

        - 사유별 문구를 돌려주고 교체 대기 동작(encode.is_busy)도 막으므로 공용 불리언 작업 판정과 따로 둠
        """
        if self.is_running():
            return CLEANUP_BUSY_TEXT
        deps = self._deps
        if deps.is_analysis_busy():
            return ANALYSIS_BUSY_TEXT
        if deps.frame_analysis.is_running:
            return FRAME_BUSY_TEXT
        if deps.encode.is_busy:
            return ENCODE_BUSY_TEXT
        return ""

    def open_dialog(self) -> None:
        """정리 대화상자를 열어 선택 항목을 실행하고, 실행 확정 때 실행 중 여부를 다시 확인"""
        deps = self._deps
        reason = self.busy_reason()
        if reason:
            QMessageBox.information(deps.parent, BUSY_TITLE, reason)
            return
        # - 작업 폴더는 위젯에서 읽어야 하므로 화면 스레드에서 한 번만 구하고, 건수 읽기는 워커에 맡김
        root_spec = self._root_spec()
        dialog = DataCleanupDialog(
            storage_preview_fn=self.storage_preview_fn(root_spec),
            ui_preview_fn=self.ui_previews,
            current_root=root_spec,
            parent=deps.parent,
        )
        dialog.execution_requested.connect(partial(self._on_dialog_execution_requested, dialog))
        dialog.exec()

    def _on_dialog_execution_requested(self, dialog: DataCleanupDialog, request: DataCleanupRequest) -> None:
        """대화상자 실행 요청을 받아 실행 중 상태로 바꾸고 정리를 시작"""
        deps = self._deps
        reason = self.busy_reason()
        if reason:
            QMessageBox.information(deps.parent, BUSY_TITLE, reason)
            return
        dialog.begin_running()

        def _completed(text: str) -> None:
            dialog.finish_cleanup()
            QMessageBox.information(deps.parent, RESULT_TITLE, text)

        def _failed(message: str) -> None:
            dialog.end_running()
            self._show_cleanup_error(message)

        try:
            self.execute_cleanup(
                request.scope,
                request.keys,
                on_completed=_completed,
                on_failed=_failed,
            )
        except Exception as error:
            logger.exception("데이터 정리 요청 처리 중 오류")
            dialog.end_running()
            self._show_cleanup_error(str(error) or type(error).__name__)

    def storage_preview_fn(self, root_spec: str) -> StoragePreviewFn:
        """정리 창이 백그라운드에서 부를 저장 데이터 미리보기 함수

        - 작업 폴더 경로를 미리 받아 두어 워커가 Qt 위젯을 읽지 않게 함
        - 저장소 연결은 부르는 스레드에서 열고 닫음
        """
        return self._storage.preview_fn(root_spec)

    def ui_previews(self) -> dict[CleanupItemKey, CleanupItemPreview]:
        """화면과 설정 항목의 미리보기. 기본값과 다른 항목만 1건으로 셈(화면 스레드에서만 호출)"""
        return self.ui_resets.previews()

    def execute_cleanup(
        self,
        scope: CleanupScope,
        selected_keys: Sequence[CleanupItemKey],
        *,
        on_completed: Callable[[str], None] | None = None,
        on_failed: Callable[[str], None] | None = None,
    ) -> str | None:
        """선택한 저장 데이터를 지우고 화면과 설정 항목을 기본값으로 되돌림

        - 저장 데이터 항목이 있으면 백그라운드 스레드에서 실행하고 즉시 None을 반환하며, 끝나면 화면 스레드에서 콜백을 부름
        - 화면과 설정 항목만 있으면 화면 스레드에서 바로 실행하고 결과 문구를 반환
        - 확보 용량은 서비스가 실제로 옮긴 파일 크기로만 셈(미리보기 용량은 남긴 파일까지 더해짐)
        - 저장 데이터 실행, 상태 재동기화, 화면 항목 복원, 저장, 상태 줄 순서를 지킴
        """
        if self.is_running():
            logger.info("데이터 정리가 이미 실행 중이라 새 실행 요청을 무시합니다")
            return None
        storage_keys, ui_keys = partition_cleanup_keys(selected_keys)
        if storage_keys:
            self._start_storage_cleanup(scope, storage_keys, ui_keys, on_completed, on_failed)
            return None
        self.ui_resets.apply(ui_keys)
        if ui_keys:
            self._deps.session.persist()
        return self._publish_result(CleanupPlanResult({}, {}), ui_keys, on_completed)

    def _start_storage_cleanup(
        self,
        scope: CleanupScope,
        storage_keys: tuple[CleanupItemKey, ...],
        ui_keys: tuple[CleanupItemKey, ...],
        on_completed: Callable[[str], None] | None,
        on_failed: Callable[[str], None] | None,
    ) -> None:
        """저장 데이터 실행 스레드를 띄우고 끝나면 반영할 요청을 보관"""
        root_spec = self._root_spec()
        thread = _CleanupExecuteThread(self._storage, storage_keys, scope, root_spec)
        thread.finished.connect(self._on_cleanup_finished)
        thread.finished.connect(lambda: _LIVE_CLEANUP_THREADS.discard(thread))
        self._pending = _PendingCleanup(scope, ui_keys, root_spec, on_completed, on_failed)
        self._cleanup_thread = thread
        _LIVE_CLEANUP_THREADS.add(thread)
        thread.start()

    def _publish_result(
        self,
        result: CleanupPlanResult,
        ui_keys: Sequence[CleanupItemKey],
        on_completed: Callable[[str], None] | None,
    ) -> str:
        """결과 문구와 상태 줄을 반영하고 완료 콜백을 부른 뒤 문구를 반환"""
        text = result_text(result, len(ui_keys), result.freed_bytes)
        self._deps.set_status(text.replace("\n", " "))
        if on_completed is not None:
            on_completed(text)
        return text

    def _on_cleanup_finished(self) -> None:
        """저장 데이터 실행 스레드가 끝나면 화면 스레드에서 나머지 순서를 이어 감"""
        thread = self._cleanup_thread
        pending = self._pending
        if thread is None or pending is None:
            return
        thread.wait()
        outcome = thread.outcome
        self._cleanup_thread = None
        self._pending = None
        _LIVE_CLEANUP_THREADS.discard(thread)
        if outcome is None or outcome.result is None:
            message = outcome.error if outcome is not None and outcome.error else "알 수 없는 오류"
            self._report_cleanup_failure(message, pending.on_failed)
            return
        result = outcome.result
        try:
            self._refresh_after_storage_cleanup(tuple(result.cleared_counts), pending.scope, pending.root_spec)
            self.ui_resets.apply(pending.ui_keys)
            if pending.ui_keys:
                self._deps.session.persist()
            self._publish_result(result, pending.ui_keys, pending.on_completed)
        except Exception as error:
            logger.exception("데이터 정리 후 화면 반영 중 오류")
            self._report_cleanup_failure(str(error) or type(error).__name__, pending.on_failed)

    def _report_cleanup_failure(self, message: str, on_failed: Callable[[str], None] | None) -> None:
        """예상치 못한 실행 오류를 대화상자나 오류 안내로 전달"""
        if on_failed is not None:
            on_failed(message)
            return
        self._show_cleanup_error(message)

    def _show_cleanup_error(self, message: str) -> None:
        """실행 오류 안내 창을 보여 실행 상태가 잠긴 채 남지 않게 함"""
        QMessageBox.critical(self._deps.parent, CLEANUP_ERROR_TITLE, f"{CLEANUP_ERROR_TEXT}\n\n{message}")

    def shutdown(self) -> None:
        """창 종료 시 실행 중 정리 스레드를 끝까지 기다리고 결과 반영 없이 수거"""
        thread = self._cleanup_thread
        if thread is None:
            return
        self._cleanup_thread = None
        self._pending = None
        thread.wait()
        _LIVE_CLEANUP_THREADS.discard(thread)

    def _root_spec(self) -> str:
        """현재 작업 폴더 경로 문자열"""
        deps = self._deps
        return deps.session.load.current_root_dir(deps.header_bar.path_edit.text())

    def _refresh_after_storage_cleanup(
        self, cleared_keys: Sequence[CleanupItemKey], scope: CleanupScope, root_spec: str
    ) -> None:
        """실제로 지운 항목에 영향받는 분석 뷰, 표, 배지, 메뉴 상태를 즉시 다시 읽음"""
        deps = self._deps
        cleared = set(cleared_keys)
        if cleared & ANALYSIS_STORAGE_KEYS:
            classifier = deps.session.classifier
            if classifier is not None:
                classifier.invalidate_cache()
            # - 지운 지정이 메모리에 남거나 다음 저장 때 되살아나지 않도록 DB에서 다시 읽음
            if cleared & {"manual_targets", "scale_algorithms"}:
                deps.session.reload_manual_targets()
            deps.session.attach_manual_targets()
            # - 분석 캐시를 지우면 메모리 재평가가 결과를 만들지 못해 이전 리포트가 그대로 남으므로 표를 먼저 비움
            if "probe_cache" in cleared and deps.clear_analysis_view is not None:
                deps.clear_analysis_view()
            deps.frame_analysis.reload_cached()
            deps.re_evaluate()
        if cleared & ENCODE_STORAGE_KEYS:
            # - 폐기 표시는 이번 정리 범위에서 실제로 지운 폐기 기록만 비움
            if "discarded_history" in cleared:
                roots = None if scope == CLEANUP_SCOPE_ALL else parse_root_dirs(root_spec)
                deps.encode.book.clear_discarded(roots)
            deps.table_model.set_encode_book(deps.encode.book)
        # - 저장 데이터를 지우면 인코딩 대상과 시작 가능 상태가 달라지므로 지운 항목과 무관하게 다시 계산
        deps.menu.refresh_encode_state()

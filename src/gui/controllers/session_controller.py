"""GUI 작업 폴더 명령, 설정 적용 및 위젯 세션 동기화 컨트롤러 모듈"""

import os
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from PyQt6.QtWidgets import QMessageBox, QWidget

from src.core.config import (
    ClassifierConfig,
    SavingsConfig,
    ThresholdsConfig,
    merge_tuner_criteria,
)
from src.core.evaluation.exception_rules import exclude_exception_tokens, merge_exception_tokens
from src.core.models import SummaryReport, VideoEvaluation
from src.core.settings import app_state as app_state_mod
from src.core.settings.app_state import AppState, record_recent_roots
from src.core.settings.ui_state import UiFilterState
from src.core.sorting import natural_sort_key
from src.core.workspace_paths import (
    are_all_valid_dirs,
    format_root_dirs,
    normalize_root_spec,
    parse_root_dirs,
)
from src.gui.controllers.session_load import SessionLoad, load_initial_state, root_keys
from src.gui.controllers.session_persistence import SessionPersistence
from src.service.session import ClassifierSession

if TYPE_CHECKING:
    from src.gui.controllers.dialog_coordinator import DialogCoordinator
    from src.gui.menus.menu_bar import MainMenuController
    from src.gui.table.proxy_model import VideoSortFilterProxyModel
    from src.gui.table.table_model import VideoTableModel
    from src.gui.table.video_table_view import VideoTableView
    from src.gui.theme import ThemeManager
    from src.gui.widgets import FilterTuningBar, HeaderBar


def _sync_table_config(table_model: "VideoTableModel", cfg: ClassifierConfig) -> None:
    """테이블 모델 설정이 다를 때만 갱신해 같은 설정의 중복 필터 재평가를 피함"""
    if table_model.config != cfg:
        table_model.set_config(cfg)


def remove_recent_dir(recent_dirs: list[str], target_path: str) -> list[str]:
    """대소문자 및 구분자를 정규화하여 지정 경로를 최근 작업 폴더 목록에서 제거"""
    norm_target = os.path.normcase(os.path.abspath(target_path))
    return [
        d for d in recent_dirs if os.path.normcase(os.path.abspath(d)) != norm_target
    ]


def prune_active_exception_tokens(
    active_tokens: list[str], disabled_tokens: list[str]
) -> list[str]:
    """활성 예외 규칙에 포함된 항목을 비활성 보관 목록에서 대소문자 무관하게 제거"""
    active_lower = {t.lower() for t in active_tokens}
    return [t for t in disabled_tokens if t.lower() not in active_lower]


class SessionCoordinator:
    """GUI 세션 상태(AppState), 분류 세션, 위젯, 메뉴 동기화를 조율"""

    # - 크기 조절 방식 지정이 바뀌면 표의 예정 명령 캐시를 비우도록 메인 창이 연결(없으면 그냥 저장만)
    planned_commands_changed: Callable[[], None] | None = None

    def __init__(
        self,
        classifier: ClassifierSession | None,
        initial_dir: str | None,
    ) -> None:
        self._persistence = SessionPersistence(load_initial_state(classifier))
        self._load = SessionLoad(classifier, initial_dir)
        self._load.start(self.state)

    @property
    def load(self) -> SessionLoad:
        """시작 경로와 분류 세션 수명을 소유하는 로드 협력 객체"""
        return self._load

    @property
    def classifier(self) -> ClassifierSession | None:
        """현재 분류 세션(로드 객체와 같은 참조)"""
        return self._load.classifier

    @property
    def initial_dir(self) -> str:
        """창이 처음 열릴 때의 작업 폴더 경로"""
        return self._load.initial_dir

    @property
    def persistence(self) -> SessionPersistence:
        """창 단독 저장 동작을 직접 연결하는 영속화 협력 객체"""
        return self._persistence

    @property
    def state(self) -> AppState:
        """현재 설정 상태(영속화 객체와 같은 참조)"""
        return self._persistence.state

    @property
    def view_filters(self) -> UiFilterState:
        """현재 작업 폴더의 필터, 정렬, 행 묶기 상태"""
        return self._persistence.view_filters

    def reset_view_filters(self) -> None:
        """현재 작업 폴더의 보기 필터 상태를 기본값으로 되돌림"""
        self._persistence.reset_view_filters()

    def flush_folder_view_state(self) -> None:
        """대기 중인 현재 작업 폴더 보기 상태를 레코드에 기록"""
        self._persistence.flush_folder_view_state()

    @state.setter
    def state(self, value: AppState) -> None:
        self._persistence.state = value

    def attach_manual_targets(self) -> None:
        """저장된 출력 해상도 직접 지정 맵과 크기 조절 방식 지정 맵을 분류 세션에 적용"""
        self._load.attach_manual_targets(self.state)

    def reload_manual_targets(self) -> None:
        """저장 데이터 정리 뒤 직접 지정 맵을 DB에서 다시 읽어 상태와 분류 세션에 반영

        - 지운 지정이 메모리에 남아 다음 저장 때 되살아나지 않도록 저장 기준도 함께 비움
        """
        self._persistence.reload_manual_targets(self.attach_manual_targets)

    def apply_reloaded_manual_targets(
        self,
        targets: dict[str, dict[str, str]],
        algorithms: dict[str, dict[str, str]],
    ) -> None:
        """다시 읽은 두 지정 맵을 상태와 저장 기준, 분류 세션에 반영하고 표 캐시를 비움

        - 다시 읽은 맵 적용은 비동기라 완료 이벤트의 캐시 비우기보다 늦을 수 있으므로 적용 뒤 한 번 더 비움
        """
        self._persistence.adopt_manual_target_maps(targets, algorithms)
        self.attach_manual_targets()
        if self.planned_commands_changed is not None:
            self.planned_commands_changed()

    def apply_manual_targets(self, filenames: list[str], value: str | None) -> None:
        """선택 영상의 출력 해상도 직접 지정을 세션에 설정하고 상태에 반영해 저장"""
        if self.classifier is None:
            return
        self.classifier.set_manual_target_tier(filenames, value)
        self._commit_manual_targets()

    def clear_manual_targets(self) -> None:
        """현재 작업 폴더의 출력 해상도 직접 지정을 모두 해제하고 상태에 반영해 저장"""
        if self.classifier is None:
            return
        self.classifier.clear_manual_target_tiers()
        self._commit_manual_targets()

    def apply_scale_algorithm(self, filenames: list[str], value: str | None) -> None:
        """선택 영상의 크기 조절 방식을 세션에 설정하고 상태에 반영해 저장"""
        if self.classifier is None:
            return
        self.classifier.set_scale_algorithm(filenames, value)
        self._commit_manual_targets()

    def clear_scale_algorithms(self) -> None:
        """현재 작업 폴더의 크기 조절 방식 지정을 모두 해제하고 상태에 반영해 저장"""
        if self.classifier is None:
            return
        self.classifier.clear_scale_algorithms()
        self._commit_manual_targets()

    def _commit_manual_targets(self) -> None:
        """직접 지정과 크기 조절 방식 맵을 상태에 옮겨 저장하고, 예정 FFmpeg 인자가 바뀌므로 표 캐시도 다시 계산하게 함"""
        if self.classifier is None:
            return
        self.state.ui.manual_target_tiers = self.classifier.manual_target_store
        self.state.ui.scale_algorithms = self.classifier.scale_algorithm_store
        self.persist()
        if self.planned_commands_changed is not None:
            self.planned_commands_changed()

    def sync_manual_targets_after_report(self) -> None:
        """재분석 후 이름 변경 이관이나 정리로 바뀐 직접 지정, 크기 조절 방식 맵을 상태와 DB에 반영"""
        if self.classifier is None:
            return
        latest = self.classifier.manual_target_store
        algorithms = self.classifier.scale_algorithm_store
        if latest != self.state.ui.manual_target_tiers:
            self.state.ui.manual_target_tiers = latest
            self._persistence.save_manual_targets_if_changed()
        if algorithms != self.state.ui.scale_algorithms:
            self.state.ui.scale_algorithms = algorithms
            self._persistence.save_scale_algorithms_if_changed()

    def apply_initial_theme(
        self, theme_mgr: "ThemeManager", *, has_external_classifier: bool
    ) -> None:
        """저장된 상태 파일이 있을 때 초기 테마 모드를 ThemeManager에 반영"""
        if (
            not has_external_classifier
            and os.path.isfile(app_state_mod.get_state_path())
            and self.state.ui.theme_mode != theme_mgr.mode
        ):
            theme_mgr.set_mode(self.state.ui.theme_mode)

    def persist(self, *, root_dir: str | None = None) -> None:
        """다른 컨트롤러가 함께 쓰는 설정 저장 진입점"""
        self._persistence.persist(root_dir=root_dir)

    def refresh_recent_menu(
        self, menu: "MainMenuController", current_path: str
    ) -> None:
        """최근 작업 폴더 메뉴를 현재 AppState 기준으로 갱신"""
        menu.update_recent_dirs(self.state.paths.recent_dirs, current_path.strip())

    def close(self) -> None:
        """분석 DB 연결을 닫아 창 종료 뒤 임시 폴더나 DB 파일 정리가 잠금에 막히지 않게 함"""
        self._load.close()

    def sync_classifier_and_table(
        self,
        filter_bar: "FilterTuningBar",
        table_model: "VideoTableModel",
        fallback_cfg: ClassifierConfig | None = None,
    ) -> ClassifierConfig:
        """필터 바의 임계값, 예외 규칙을 분류기에 적용하고 테이블 모델 설정을 동기화"""
        if self.classifier is not None:
            self.classifier.set_exception_tokens(filter_bar.get_exception_tokens())
            self.attach_manual_targets()
            cfg = self.classifier.config
        else:
            cfg = fallback_cfg or self.state.to_classifier_config()
        _sync_table_config(table_model, cfg)
        return cfg

    def sync_to_widgets(
        self,
        header_bar: "HeaderBar",
        filter_bar: "FilterTuningBar",
        table_model: "VideoTableModel",
        menu: "MainMenuController",
        theme_mode: str,
        apply_proxy_cb: object = None,
    ) -> None:
        """현재 AppState 전체를 상단, 필터, 테이블, 메뉴 위젯에 일괄 반영"""
        self._persistence.is_syncing = True
        try:
            ui = self.state.ui
            flt = self._persistence.view_filters
            cfg = self.state.to_classifier_config()
            header_bar.set_analyze_mode(ui.analyze_mode)
            filter_bar.sync_filter_state(
                search=flt.search,
                exception_tokens=ui.exception_tokens,
            )
            filter_bar.set_disabled_exception_count(len(ui.disabled_exception_tokens))
            _sync_table_config(table_model, cfg)
            if callable(apply_proxy_cb):
                apply_proxy_cb()
            menu.sync_theme_mode(theme_mode)
            menu.sync_analyze_mode(ui.analyze_mode)
            header_bar.set_recursive(ui.recursive_scan)
            menu.sync_recursive(ui.recursive_scan)
            self.refresh_recent_menu(menu, header_bar.path_edit.text())
        finally:
            self._persistence.is_syncing = False

    def ensure_classifier(
        self,
        host: QWidget,
        target_dir: str,
        filter_bar: "FilterTuningBar",
        table_model: "VideoTableModel",
    ) -> ClassifierSession | None:
        """유효한 작업 폴더 기준으로 분류 세션을 준비하거나 경로 전환"""
        if not target_dir or not are_all_valid_dirs(target_dir):
            QMessageBox.warning(
                host, "경로 확인 필요", "유효한 작업 폴더를 먼저 선택해 주세요."
            )
            return None
        if self._load.bind_directory(target_dir, state=self.state):
            self.sync_classifier_and_table(filter_bar, table_model)
        return self.classifier

    def switch_directory(
        self,
        directory: str,
        header_bar: "HeaderBar",
        filter_bar: "FilterTuningBar",
        table_model: "VideoTableModel",
        menu: "MainMenuController",
    ) -> bool:
        """작업 폴더 목록을 전환하고 상태, 최근 목록을 저장한 뒤 경로 변경 여부 반환"""
        norm_dir = normalize_root_spec(directory)
        # - 경로 입력 확정 직후에는 입력창이 이미 새 경로이므로 적용된 경로와 비교해야 전환을 알아챔
        prev_dir = header_bar.committed_path.strip()
        dir_changed = not prev_dir or root_keys(prev_dir) != root_keys(norm_dir)
        header_bar.set_path(norm_dir)
        self._load.bind_directory(norm_dir, state=self.state)
        self.sync_classifier_and_table(filter_bar, table_model)
        classifier = self.classifier
        assert classifier is not None
        self.state.paths.recent_dirs = record_recent_roots(
            self.state.paths.recent_dirs, classifier.root_dir
        )
        self.persist(root_dir=classifier.root_dir)
        self.refresh_recent_menu(menu, classifier.root_dir)
        return dir_changed

    def add_directory(
        self,
        directory: str,
        header_bar: "HeaderBar",
        filter_bar: "FilterTuningBar",
        table_model: "VideoTableModel",
        menu: "MainMenuController",
    ) -> bool:
        """현재 작업 폴더 목록 뒤에 새 폴더(또는 여러 폴더)를 추가하고 전환

        - 모두 이미 등록된 폴더면 아무 것도 바꾸지 않고 False 반환
        """
        current = parse_root_dirs(self._load.current_root_dir(header_bar.path_edit.text()))
        merged = parse_root_dirs([*current, directory])
        if len(merged) == len(current):
            return False
        self.switch_directory(
            format_root_dirs(merged), header_bar, filter_bar, table_model, menu
        )
        return True

    def set_recursive_scan(
        self,
        enabled: bool,
        header_bar: "HeaderBar",
        menu: "MainMenuController",
    ) -> bool:
        """하위 폴더 포함 설정을 상태, 분류 세션, 헤더와 메뉴에 반영하고 변경 여부 반환"""
        changed = self.state.ui.recursive_scan != enabled
        self.state.ui.recursive_scan = enabled
        if self.classifier is not None:
            self.classifier.set_recursive(enabled)
        header_bar.set_recursive(enabled)
        menu.sync_recursive(enabled)
        self.persist()
        return changed

    def apply_exceptions(
        self,
        filter_bar: "FilterTuningBar",
        table_model: "VideoTableModel",
    ) -> ClassifierConfig:
        """예외 규칙 변경을 상태, 분류기, 테이블에 반영"""
        tokens = filter_bar.get_exception_tokens()
        self.state.ui.exception_tokens = list(tokens)
        self.state.ui.disabled_exception_tokens = prune_active_exception_tokens(
            tokens, self.state.ui.disabled_exception_tokens
        )
        filter_bar.set_disabled_exception_count(
            len(self.state.ui.disabled_exception_tokens)
        )
        effective_cfg = self.sync_classifier_and_table(filter_bar, table_model)
        self.persist()
        return effective_cfg

    def apply_criteria(
        self,
        thresholds: ThresholdsConfig,
        savings: SavingsConfig,
        filter_bar: "FilterTuningBar",
        table_model: "VideoTableModel",
        dialogs: "DialogCoordinator",
    ) -> ClassifierConfig:
        """판별 기준 조정 창에서 변경된 임계값, 효율 기준을 세션, 분류기, UI에 반영"""
        new_cfg = merge_tuner_criteria(
            self.state.to_classifier_config(), thresholds, savings
        )
        self.state.apply_classifier_config(new_cfg)
        if self.classifier is not None:
            self.classifier.set_config(new_cfg)
        _sync_table_config(table_model, new_cfg)
        dialogs.sync_criteria(new_cfg, sync_tuner=False)
        self.persist()
        return new_cfg

    def apply_frame_min_tier(self, min_tier: str) -> ClassifierConfig:
        """화질 분석 대상 해상도를 세션, 분류기, 저장 상태에 반영"""
        new_cfg = self.state.to_classifier_config()
        new_cfg.encode.frame_analysis_min_tier = min_tier
        self.state.apply_classifier_config(new_cfg)
        if self.classifier is not None:
            self.classifier.set_config(new_cfg)
        self.persist()
        return new_cfg

    def apply_settings(
        self,
        new_cfg: ClassifierConfig,
        new_root: str,
        header_bar: "HeaderBar",
        filter_bar: "FilterTuningBar",
        table_model: "VideoTableModel",
        menu: "MainMenuController",
        theme_mode: str,
    ) -> bool:
        """설정 다이얼로그 확정 값을 분류기, 상태, 위젯에 반영하고 경로 변경 여부 반환"""
        root_changed, valid_new_root = self._load.apply_settings(
            new_cfg,
            new_root,
            header_bar.path_edit.text(),
            self.state,
        )
        if valid_new_root is not None:
            header_bar.set_path(valid_new_root)
            if valid_new_root:
                self.state.paths.recent_dirs = record_recent_roots(
                    self.state.paths.recent_dirs, valid_new_root
                )

        self.state.apply_classifier_config(new_cfg)
        self.state.ui.theme_mode = theme_mode
        menu.sync_theme_mode(theme_mode)
        self.refresh_recent_menu(menu, header_bar.path_edit.text())
        self.sync_classifier_and_table(filter_bar, table_model, new_cfg)
        return root_changed

    def set_view_override(self, active: bool) -> None:
        """다른 컨트롤러가 함께 쓰는 임시 보기 저장 잠금 전환"""
        self._persistence.set_view_override(active)

    @property
    def view_override_active(self) -> bool:
        """임시 보기라 표시 관련 설정 저장을 잠근 상태인지"""
        return self._persistence.view_override_active

    def sync_column_filters(self, proxy_model: "VideoSortFilterProxyModel") -> None:
        """다른 컨트롤러가 함께 쓰는 열 필터 저장 예약"""
        self._persistence.sync_column_filters(proxy_model)

    def apply_exception_editor_result(
        self,
        prev_tokens: list[str],
        result: tuple[list[str], list[str]],
        filter_bar: "FilterTuningBar",
    ) -> None:
        """예외 규칙 편집기 확정 결과를 상태 및 필터 바에 반영"""
        active_tokens, disabled_tokens = result
        self.state.ui.disabled_exception_tokens = list(disabled_tokens)
        filter_bar.set_disabled_exception_count(len(disabled_tokens))
        filter_bar.set_exception_tokens(active_tokens)
        if active_tokens == prev_tokens:
            self.persist()

    def remove_missing_recent_dir(
        self, path: str, menu: "MainMenuController", current_path: str
    ) -> None:
        """존재하지 않는 최근 폴더를 목록에서 제거하고 저장, 메뉴 동기화"""
        self.state.paths.recent_dirs = remove_recent_dir(
            self.state.paths.recent_dirs, path
        )
        self.persist()
        self.refresh_recent_menu(menu, current_path)

    def clear_recent_dirs(
        self, menu: "MainMenuController", current_path: str
    ) -> None:
        """최근 작업 폴더 목록을 비우고 저장, 메뉴 동기화"""
        self.state.paths.recent_dirs.clear()
        self.persist()
        self.refresh_recent_menu(menu, current_path)

    def clear_saved_selections(self) -> None:
        """다른 컨트롤러가 함께 쓰는 선택 저장 기준 초기화"""
        self._persistence.clear_saved_selections()


def update_filter_exceptions(
    filter_bar: "FilterTuningBar", keywords: list[str], *, add: bool
) -> None:
    """필터 바의 예외 규칙 목록에 항목을 병합하거나 제거"""
    curr = filter_bar.get_exception_tokens()
    if add:
        merged, changed = merge_exception_tokens(curr, keywords)
        if changed:
            filter_bar.set_exception_tokens(merged)
    else:
        filtered = exclude_exception_tokens(curr, keywords)
        if len(filtered) != len(curr):
            filter_bar.set_exception_tokens(filtered)


def order_report_evaluations(report: SummaryReport) -> list[VideoEvaluation]:
    """리포트 평가 목록을 파일명 자연 정렬 순서로 반환"""
    return sorted(
        report.evaluations,
        key=lambda ev: natural_sort_key(ev.video.filename),
    )


def _resolve_renamed_filenames(
    classifier: ClassifierSession | None, filenames: Iterable[str]
) -> set[str]:
    """외부 이름 변경으로 새 이름이 등록된 경우 해당 이름으로 선택 파일명을 매핑"""
    names = {name for name in filenames if name}
    if not names:
        return set()
    cache = classifier.service.cache if classifier is not None else None
    renamed = cache.renamed_pairs if cache is not None else {}
    return {renamed.get(name, name) for name in names}


def resolve_preserved_selection(
    classifier: ClassifierSession | None,
    previous_report: SummaryReport | None,
    next_report: SummaryReport,
    selected_filenames: set[str],
) -> set[str]:
    """같은 작업 폴더의 재평가, 재분석 결과 반영 시 유지할 선택 파일명 집합 반환"""
    if not selected_filenames or previous_report is None:
        return set()
    if root_keys(previous_report.root_dir) != root_keys(next_report.root_dir):
        return set()
    return _resolve_renamed_filenames(classifier, selected_filenames)


def apply_report_preserving_selection(
    session: SessionCoordinator,
    previous_report: SummaryReport | None,
    next_report: SummaryReport,
    table_view: "VideoTableView",
    table_model: "VideoTableModel",
    ordered_evaluations: list[VideoEvaluation],
) -> None:
    """리포트를 테이블 모델에 반영하되 같은 작업 폴더의 기존 선택과 저장된 선택을 히스토리 오염 없이 복원"""
    pending = table_view.take_pending_selection() if previous_report is None else None
    preserved = (
        resolve_preserved_selection(
            session.classifier,
            previous_report,
            next_report,
            table_view.get_selected_filenames(),
        )
        if previous_report is not None
        else _resolve_renamed_filenames(session.classifier, pending or ())
    )
    session.sync_manual_targets_after_report()
    clf = session.classifier
    # - 갱신 뒤에도 같은 파일이 맨 위에 보이도록 기존 맨 위 파일을 먼저 기억하고, 모델 반영 뒤 그 행을 복원
    top = table_view.top_visible_row_key()
    table_view.set_selection_sync_guard(True)
    try:
        if top is not None:
            table_view.request_top_restore(*top)
        table_model.set_data_source(
            ordered_evaluations,
            root_dir=next_report.root_dir,
            config=clf.config if clf is not None else None,
        )
        if preserved:
            table_view.select_filenames(preserved)
    finally:
        table_view.set_selection_sync_guard(False)

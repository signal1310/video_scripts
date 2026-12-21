"""설정 변경, 전체 초기화와 예외 규칙 편집을 메인 창에서 분리한 컨트롤러 모듈

- 설정 대화상자, 미리 보기, 예외 규칙 신호를 세션 상태, 분류기, 화면과 되돌리기 기록에 반영
- 초기화 확인 직후의 스냅샷은 소비하거나 버릴 때까지 이 컨트롤러만 보관
- 아직 만들어지지 않은 협력자와 창 동작은 지연 콜백으로 조회해 창 생성 순서를 유지
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from src.core.config import ClassifierConfig, SavingsConfig, ThresholdsConfig
from src.core.settings.app_state import AppState
from src.core.settings.undo_history import UndoableSnapshot
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.controllers.shortcuts_controller import shortcuts_history_label
from src.gui.settings.settings_dialog import SettingsDialog

if TYPE_CHECKING:
    from src.gui.controllers.dialog_coordinator import DialogCoordinator
    from src.gui.controllers.shortcuts_controller import ShortcutsController
    from src.gui.menus.menu_bar import MainMenuController
    from src.gui.table.table_model import VideoTableModel
    from src.gui.widgets.filter_bar import FilterTuningBar
    from src.gui.widgets.header_bar import HeaderBar


@dataclass(frozen=True, slots=True)
class SettingsChangeDeps:
    """설정 변경 컨트롤러가 쓰는 협력자 조회와 창 동작 콜백"""

    session: SessionCoordinator
    dialogs: Callable[[], DialogCoordinator]
    header_bar: Callable[[], HeaderBar]
    filter_bar: Callable[[], FilterTuningBar]
    table_model: Callable[[], VideoTableModel]
    theme_mode: Callable[[], str]
    menu: Callable[[], MainMenuController]
    shortcuts: Callable[[], ShortcutsController]
    is_tasks_running: Callable[[], bool]
    is_work_busy: Callable[[], bool]
    clear_analysis_view: Callable[[], None]
    start_restore: Callable[[], None]
    sync_widgets: Callable[[], None]
    re_evaluate: Callable[[], None]


class SettingsChangeController:
    """설정 변경 신호를 세션과 화면에 반영하고 전체 초기화와 되돌리기 기록을 조율"""

    def __init__(self, deps: SettingsChangeDeps) -> None:
        self._deps = deps
        self._pre_reset_state: UndoableSnapshot | None = None

    def on_preview_audio_changed(self, volume_percent: int, muted: bool) -> None:
        """미리 보기 창의 음량과 음소거 변경을 세션 저장값과 열린 설정 대화상자 사본에 함께 반영"""
        session = self._deps.session
        session.persistence.set_preview_audio(volume_percent, muted)
        self._deps.dialogs().sync_preview_settings(session.state.ui)

    def on_preview_rate_changed(self, rate: float) -> None:
        """미리 보기 창의 배속 변경을 세션 저장값과 열린 설정 대화상자 사본에 함께 반영"""
        session = self._deps.session
        session.persistence.set_preview_playback_rate(rate)
        self._deps.dialogs().sync_preview_settings(session.state.ui)

    def on_preview_settings_changed(self) -> None:
        """미리 보기 설정 변경을 지연 저장으로 예약하고 열린 설정 대화상자 사본에 반영"""
        session = self._deps.session
        session.persistence.schedule_preview_persist()
        self._deps.dialogs().sync_preview_settings(session.state.ui)

    def on_open_exception_editor(self) -> None:
        """작업 중이 아니면 현재 예외 규칙과 비활성 목록으로 편집기를 연다"""
        if self._deps.is_tasks_running():
            return
        self._deps.dialogs().open_exception_editor(
            self._deps.filter_bar().get_exception_tokens(),
            self._deps.session.state.ui.disabled_exception_tokens,
            on_applied=self.on_exception_rules_applied,
            busy=self._deps.is_tasks_running(),
        )

    def on_exception_rules_applied(
        self, active_tokens: list[str], disabled_tokens: list[str]
    ) -> None:
        """예외 규칙 편집 결과를 세션과 필터 바에 반영하고 되돌리기 기록을 남김"""
        if self._deps.is_tasks_running():
            return
        shortcuts = self._deps.shortcuts()
        before = shortcuts.capture()
        filter_bar = self._deps.filter_bar()
        self._deps.session.apply_exception_editor_result(
            filter_bar.get_exception_tokens(),
            (active_tokens, disabled_tokens),
            filter_bar,
        )
        shortcuts.record_change("예외 규칙 편집", before)

    def on_exceptions_changed(self) -> None:
        """예외 규칙 변경을 세션에 반영하고 재평가한 뒤 되돌리기 기록을 남김"""
        if self._deps.is_tasks_running():
            return
        shortcuts = self._deps.shortcuts()
        before = shortcuts.capture()
        self._deps.session.apply_exceptions(
            self._deps.filter_bar(), self._deps.table_model()
        )
        self._deps.re_evaluate()
        shortcuts.record_change("예외 규칙 변경", before)

    def on_criteria_changed(
        self, thresholds: ThresholdsConfig, savings: SavingsConfig
    ) -> None:
        """판별 기준 변경을 세션에 반영하고 재평가한 뒤 연속 변경을 병합해 기록"""
        if self._deps.is_tasks_running():
            return
        shortcuts = self._deps.shortcuts()
        before = shortcuts.capture()
        self._deps.session.apply_criteria(
            thresholds,
            savings,
            self._deps.filter_bar(),
            self._deps.table_model(),
            self._deps.dialogs(),
        )
        self._deps.re_evaluate()
        shortcuts.record_change("판별 기준 조정", before, coalesce_key="criteria")

    def on_settings_tab_changed(self, tab_index: int) -> None:
        """마지막으로 연 설정 탭을 정규화해 기억하고 달라졌을 때만 저장"""
        normalized = SettingsDialog.normalize_tab_index(tab_index)
        session = self._deps.session
        if session.state.ui.layout.settings_tab == normalized:
            return
        session.state.ui.layout.settings_tab = normalized
        session.persist()

    def on_shortcuts_changed(self, overrides: dict[str, str]) -> None:
        """설정 대화상자 단축키 탭의 변경을 세션 상태에 저장하고 모든 명령에 즉시 반영"""
        shortcuts = self._deps.shortcuts()
        before = shortcuts.capture()
        self._deps.session.state.ui.shortcuts = dict(overrides)
        shortcuts.apply_shortcuts(overrides)
        self._deps.session.persist()
        shortcuts.record_change(shortcuts_history_label(overrides), before)

    def on_setting_hints_changed(self, visible: bool) -> None:
        """설정 창의 쉬운 설명 표시 여부를 세션 상태에 반영"""
        self._deps.session.state.ui.show_setting_hints = bool(visible)

    def apply_settings(self, new_cfg: ClassifierConfig, new_root: str) -> None:
        """변경된 설정과 작업 폴더 경로를 세션, 분류기, 화면 상태에 반영"""
        if self._deps.is_tasks_running():
            return
        shortcuts = self._deps.shortcuts()
        before = shortcuts.capture()
        session = self._deps.session
        root_changed = session.apply_settings(
            new_cfg,
            new_root,
            self._deps.header_bar(),
            self._deps.filter_bar(),
            self._deps.table_model(),
            self._deps.menu(),
            self._deps.theme_mode(),
        )
        if root_changed:
            self._deps.clear_analysis_view()
            self._deps.start_restore()
        elif session.classifier is not None and session.classifier.has_cache:
            self._deps.re_evaluate()
        self._deps.dialogs().sync_criteria(new_cfg)
        if not root_changed:
            shortcuts.record_change("환경 설정 변경", before, coalesce_key="settings")

    def on_settings_reset_confirmed(self) -> None:
        """전체 초기화 확인 직후의 상태를 초기화 전 스냅샷으로 보관"""
        # - 설정 창이 테마를 먼저 바꾸므로 초기화 전 상태는 확인 직후에 보관
        self._pre_reset_state = self._deps.shortcuts().capture()

    def on_settings_reset(self, fresh_state: AppState) -> None:
        """전체 초기화된 상태를 세션, 분류기, 화면에 반영하고 되돌리기 기록을 남김

        - 작업 중이면 초기화를 거절하고 보관한 초기화 전 스냅샷도 버림
        """
        before, self._pre_reset_state = self._pre_reset_state, None
        if self._deps.is_work_busy():
            return
        shortcuts = self._deps.shortcuts()
        if before is None:
            before = shortcuts.capture()
        session = self._deps.session
        session.state = fresh_state.copy()
        session.attach_manual_targets()
        session.persistence.reset_current_folder_view_state()
        # - 초기화된 직접 지정 맵을 전용 DB 테이블에도 반영
        session.persist()
        self._deps.sync_widgets()
        self._deps.dialogs().sync_criteria(session.state.to_classifier_config())
        if session.classifier is not None:
            session.classifier.set_config(session.state.to_classifier_config())
            session.classifier.set_recursive(session.state.ui.recursive_scan)
            session.classifier.set_exception_tokens([])
        self._deps.re_evaluate()
        shortcuts.apply_shortcuts(session.state.ui.shortcuts)
        shortcuts.record_change("전체 초기화", before)

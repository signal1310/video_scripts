"""비모달 환경설정, 작업 기록 창 수명주기와 로그 버퍼 조율 모듈"""

import os
from collections.abc import Callable, Mapping
from functools import partial

from PyQt6.QtCore import QAbstractItemModel, QPoint, QRect, Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget

from src.core.config import ClassifierConfig, SavingsConfig, ThresholdsConfig
from src.core.diagnostics.events import ACTION_OPEN, CATEGORY_SETTINGS, describe_task
from src.core.logging_setup import default_log_file_path
from src.core.models import VideoProps
from src.core.settings.app_state import AppState
from src.core.settings.ui_state import UiState
from src.gui.constants import MAX_LOG_HISTORY
from src.gui.diagnostics_qt import create_diagnostic_report, note_event, open_diagnostics_folder
from src.gui.dialogs.exception_rules_dialog import POPOVER_WIDTH_PX, ExceptionRulesDialog
from src.gui.dialogs.log_dialog import LogDialog, LogTab
from src.gui.help.help_dialog import HelpDialog
from src.gui.settings.settings_dialog import SettingsDialog
from src.gui.settings.settings_scroll_memory import SettingsScrollMemory
from src.gui.table.table_model import VideoTableModel
from src.gui.widgets.header_bar import HeaderBar

# - 예외 규칙 팝오버를 헤더 바 버튼 아래에 살짝 띄우는 간격
EXCEPTION_POPOVER_GAP_PX: int = 3


def open_log_file(parent: QWidget | None) -> None:
    """애플리케이션 로그 파일을 기본 프로그램으로 열고, 파일이 없거나 열 수 없으면 안내"""
    path = default_log_file_path()
    if not os.path.isfile(path):
        QMessageBox.information(
            parent,
            "로그 파일 열기",
            "아직 저장된 로그 파일이 없습니다.\n\n안내: 작업을 한 번 실행하면 로그 파일이 만들어집니다.",
        )
        return
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
        QMessageBox.warning(
            parent,
            "로그 파일 열기",
            "로그 파일을 열지 못했습니다.\n\n안내: 기본으로 연결된 텍스트 편집기가 있는지 확인해 주세요.",
        )


class DialogCoordinator:
    """비모달 환경설정, 작업 기록 창의 수명주기와 로그 버퍼를 조율"""

    def __init__(
        self,
        parent: QWidget,
        on_status: Callable[[str], None],
        on_settings_applied: Callable[[ClassifierConfig, str], None],
        on_settings_reset: Callable[[AppState], None] | None = None,
        on_criteria_changed: Callable[[ThresholdsConfig, SavingsConfig], None]
        | None = None,
        on_settings_tab_changed: Callable[[int], None] | None = None,
        on_help_tab_changed: Callable[[int], None] | None = None,
        on_setting_hints_changed: Callable[[bool], None] | None = None,
        on_shortcuts_changed: Callable[[dict[str, str]], None] | None = None,
        on_settings_reset_confirmed: Callable[[], None] | None = None,
        on_undo: Callable[[], None] | None = None,
        on_redo: Callable[[], None] | None = None,
    ) -> None:
        self._parent = parent
        self._on_status = on_status
        self._on_settings_applied = on_settings_applied
        self._on_settings_reset = on_settings_reset
        self._on_criteria_changed = on_criteria_changed
        self._on_settings_tab_changed = on_settings_tab_changed
        self._on_help_tab_changed = on_help_tab_changed
        self._on_setting_hints_changed = on_setting_hints_changed
        self._on_shortcuts_changed = on_shortcuts_changed
        self._on_settings_reset_confirmed = on_settings_reset_confirmed
        self._on_undo = on_undo
        self._on_redo = on_redo
        self._history_keys: tuple[list[str], list[str]] = ([], [])
        self._on_exceptions_applied: Callable[[list[str], list[str]], None] | None = (
            None
        )
        self._settings_dialog: SettingsDialog | None = None
        self._settings_scrolls = SettingsScrollMemory()
        self._log_dialog: LogDialog | None = None
        self._help_dialog: HelpDialog | None = None
        self._exception_dialog: ExceptionRulesDialog | None = None
        self._log_history: list[str] = []
        self._shortcut_listeners: list[Callable[[Mapping[str, str]], None]] = []
        self._busy: bool = False

    def _prepare_independent_dialog(self, dlg: QDialog) -> None:
        dlg.setWindowModality(Qt.WindowModality.NonModal)
        dlg.setWindowFlags(
            (dlg.windowFlags() & ~Qt.WindowType.Dialog) | Qt.WindowType.Window
        )
        if self._parent.isVisible():
            center = self._parent.frameGeometry().center()
            dlg.move(
                center.x() - dlg.width() // 2,
                center.y() - dlg.height() // 2,
            )

    @staticmethod
    def _present_independent_dialog(dlg: QDialog) -> None:
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    @property
    def settings_dialog(self) -> SettingsDialog | None:
        """열려 있거나 마지막으로 생성된 통합 설정 대화상자 인스턴스 반환"""
        return self._settings_dialog

    @property
    def log_dialog(self) -> LogDialog | None:
        """열려 있거나 마지막으로 생성된 작업 기록 창 인스턴스 반환"""
        return self._log_dialog

    @property
    def help_dialog(self) -> HelpDialog | None:
        """열려 있거나 마지막으로 생성된 사용 가이드 대화상자 인스턴스 반환"""
        return self._help_dialog

    @property
    def exception_dialog(self) -> ExceptionRulesDialog | None:
        """열려 있거나 마지막으로 생성된 예외 규칙 편집기 대화상자 인스턴스 반환"""
        return self._exception_dialog

    @property
    def log_history(self) -> list[str]:
        """누적된 GUI 로그 이력 목록 반환"""
        return self._log_history

    def open_settings(
        self,
        current_config: ClassifierConfig,
        current_root_dir: str,
        app_state: AppState | None = None,
        *,
        active_tab: int | None = None,
        busy: bool = False,
    ) -> SettingsDialog:
        """통합 설정 대화상자를 지정 탭(미지정 시 마지막 탭)으로 열거나 활성화, 숨겨 둔 창은 재사용"""
        note_event(CATEGORY_SETTINGS, describe_task("환경 설정", ACTION_OPEN))
        if self._settings_dialog is not None:
            self._settings_dialog.reload_state(
                current_config,
                current_root_dir,
                app_state,
                active_tab=active_tab,
                busy=busy,
            )
            self._settings_dialog.set_history_shortcuts(*self._history_keys)
            self._present_independent_dialog(self._settings_dialog)
            return self._settings_dialog

        dlg = self._create_settings_dialog(
            current_config, current_root_dir, app_state, active_tab=active_tab, busy=busy
        )
        self._prepare_independent_dialog(dlg)
        self._settings_dialog = dlg
        self._present_independent_dialog(dlg)
        return dlg

    def prewarm_settings_dialog(
        self,
        current_config: ClassifierConfig,
        current_root_dir: str,
        app_state: AppState | None = None,
    ) -> None:
        """통합 설정 대화상자를 보이지 않게 미리 만들어 첫 열기 지연을 줄임, 이미 있으면 아무 것도 하지 않음"""
        if self._settings_dialog is not None:
            return
        dlg = self._create_settings_dialog(
            current_config, current_root_dir, app_state, active_tab=None, busy=False
        )
        self._prepare_independent_dialog(dlg)
        self._settings_dialog = dlg

    def _create_settings_dialog(
        self,
        current_config: ClassifierConfig,
        current_root_dir: str,
        app_state: AppState | None,
        *,
        active_tab: int | None,
        busy: bool,
    ) -> SettingsDialog:
        """통합 설정 대화상자를 만들고 호출자 콜백을 연결, 표시와 위치 지정은 하지 않음"""
        dlg = SettingsDialog(
            current_config=current_config,
            current_root_dir=current_root_dir,
            app_state=app_state,
            active_tab=active_tab,
            busy=busy,
            parent=None,
            on_open_diagnostics=open_diagnostics_folder,
            on_create_report=create_diagnostic_report,
        )
        dlg.set_owner(self._parent)
        dlg.help_requested.connect(self._open_settings_help)
        dlg.settings_applied.connect(self._on_settings_applied)
        dlg.diagnostics_report_created.connect(self._on_diagnostics_report_created)
        if self._on_settings_reset_confirmed is not None:
            dlg.settings_reset_confirmed.connect(self._on_settings_reset_confirmed)
        if self._on_settings_reset is not None:
            dlg.settings_reset.connect(self._on_settings_reset)
        if self._on_criteria_changed is not None:
            dlg.criteria_changed.connect(self._on_criteria_changed)
        if self._on_settings_tab_changed is not None:
            dlg.tab_changed.connect(self._on_settings_tab_changed)
        if self._on_setting_hints_changed is not None:
            dlg.setting_hints_changed.connect(self._on_setting_hints_changed)
        if self._on_shortcuts_changed is not None:
            dlg.shortcuts_changed.connect(self._on_shortcuts_changed)
        if self._on_undo is not None:
            dlg.undo_requested.connect(self._on_undo)
        if self._on_redo is not None:
            dlg.redo_requested.connect(self._on_redo)
        dlg.set_history_shortcuts(*self._history_keys)
        self._settings_scrolls.bind(dlg, dlg.tab_widget)
        return dlg

    def open_tuner(
        self,
        current_config: ClassifierConfig,
        current_root_dir: str,
        app_state: AppState | None = None,
        *,
        busy: bool = False,
    ) -> SettingsDialog:
        """통합 설정 대화상자를 판별 기준 탭으로 열거나 전환"""
        return self.open_settings(
            current_config=current_config,
            current_root_dir=current_root_dir,
            app_state=app_state,
            active_tab=SettingsDialog.TAB_CRITERIA,
            busy=busy,
        )

    def set_tuner_busy(self, busy: bool) -> None:
        """백그라운드 작업 상태에 맞춰 열려 있는 판별 기준, 예외 규칙 창 잠금을 동기화"""
        if self._settings_dialog is not None:
            self._settings_dialog.set_busy(busy)
        if self._exception_dialog is not None:
            self._exception_dialog.set_busy(busy)

    def sync_root_dir(self, root_dir: str) -> None:
        """열려 있는 통합 설정 대화상자에 최신 작업 폴더 경로를 동기화"""
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.sync_root_dir(root_dir)

    def sync_config(self, cfg: ClassifierConfig) -> None:
        """되돌리기, 다시 실행 결과를 열려 있는 통합 설정 대화상자의 환경 설정 입력값에 동기화"""
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.sync_config(cfg)

    def sync_history_shortcuts(self, undo_keys: list[str], redo_keys: list[str]) -> None:
        """되돌리기, 다시 실행 유효 단축키를 보관하고 열려 있는 통합 설정 대화상자에 반영"""
        self._history_keys = (list(undo_keys), list(redo_keys))
        if self._settings_dialog is not None:
            self._settings_dialog.set_history_shortcuts(*self._history_keys)

    def sync_preferences(self, shortcuts: Mapping[str, str], show_hints: bool) -> None:
        """되돌리기, 다시 실행 결과의 단축키, 테마, 쉬운 설명 표시 여부를 열려 있는 통합 설정 대화상자에 동기화"""
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.sync_preferences(shortcuts, show_hints)

    def sync_preview_settings(self, ui: UiState) -> None:
        """열려 있는 통합 설정 대화상자에 미리 보기 설정을 알려 저장이 옛 값을 쓰지 않게 함"""
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.sync_preview_settings(ui)

    def sync_criteria(
        self, cfg: ClassifierConfig, *, sync_tuner: bool = True
    ) -> None:
        """열려 있는 통합 설정 및 사용 가이드 대화상자에 최신 임계값, 효율 기준을 동기화"""
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.sync_criteria(
                cfg.thresholds, cfg.savings, sync_tuner=sync_tuner
            )
        if self._help_dialog is not None and self._help_dialog.isVisible():
            self._help_dialog.update_config(cfg)

    def append_log(self, line: str) -> None:
        """포맷된 로그 한 줄을 이력에 추가하고 열려 있는 작업 기록 창을 갱신"""
        self._log_history.append(line)
        if len(self._log_history) > MAX_LOG_HISTORY:
            self._log_history = self._log_history[-MAX_LOG_HISTORY:]
        if self._log_dialog is not None and self._log_dialog.isVisible():
            self._log_dialog.set_logs(self._log_history)

    def clear_logs(self) -> None:
        """메모리에 보관된 실행 로그 이력을 초기화"""
        self._log_history.clear()

    def set_busy(self, busy: bool) -> None:
        """분석 작업 진행 여부를 기록하고 열려 있는 작업 기록 창의 저장 동작에 반영"""
        self._busy = busy
        if self._log_dialog is not None:
            self._log_dialog.export_panel.set_busy(busy)

    def show_log_dialog(
        self,
        tab: LogTab = LogTab.LOG,
        *,
        export_model: QAbstractItemModel,
        base_dir_provider: Callable[[], str],
    ) -> LogDialog:
        """작업 기록 창을 지정 탭으로 열거나 전면으로 활성화, 숨겨 둔 창은 재사용"""
        if self._log_dialog is not None:
            dlg = self._log_dialog
            dlg.set_logs(self._log_history)
        else:
            dlg = LogDialog(
                logs=self._log_history,
                on_clear=self.clear_logs,
                on_open_log_file=lambda: open_log_file(self._parent),
                on_status=self._on_status,
                busy=self._busy,
                parent=None,
            )
            self._prepare_independent_dialog(dlg)
            self._log_dialog = dlg
        dlg.export_panel.bind_source(export_model, base_dir_provider)
        dlg.select_tab(tab)
        self._present_independent_dialog(dlg)
        return dlg

    def close_all(self) -> None:
        """열려 있는 보조 독립 창(통합 설정, 로그, 사용 가이드, 예외 규칙)을 정리"""
        for dlg in (
            self._settings_dialog,
            self._log_dialog,
            self._help_dialog,
            self._exception_dialog,
        ):
            if dlg is not None:
                dlg.close()

    def open_exception_editor(
        self,
        active_tokens: list[str],
        disabled_tokens: list[str],
        *,
        on_applied: Callable[[list[str], list[str]], None] | None = None,
        busy: bool = False,
    ) -> ExceptionRulesDialog:
        """예외 규칙 팝오버를 헤더 바 버튼 아래에 열거나, 이미 열려 있으면 닫음

        - 열 때마다 지금 표에 불러온 영상 목록을 넘겨 규칙별, 합집합 매칭 수를 다시 셈
        - 목록을 닫아도 되돌리기 기록이 남도록 같은 인스턴스를 세션 동안 재사용함
        """
        self._on_exceptions_applied = on_applied
        if self._exception_dialog is not None and self._exception_dialog.isVisible():
            self._exception_dialog.close()
            return self._exception_dialog

        videos = self._current_videos()
        if self._exception_dialog is None:
            dlg = ExceptionRulesDialog(
                active_tokens=active_tokens,
                disabled_tokens=disabled_tokens,
                parent=self._parent,
                videos=videos,
            )
            dlg.rules_applied.connect(self._handle_exception_rules_applied)
            self._exception_dialog = dlg
        else:
            dlg = self._exception_dialog
            dlg.set_videos(videos)
            dlg.sync_tokens(active_tokens, disabled_tokens)
        dlg.set_busy(busy)
        self._present_exception_popover(dlg)
        return dlg

    def _current_videos(self) -> list[VideoProps]:
        """지금 표에 불러온 영상 속성 목록. 표가 없으면 빈 목록"""
        model = self._parent.findChild(VideoTableModel)
        if model is None:
            return []
        return [evaluation.video for evaluation in model.evaluations]

    def _present_exception_popover(self, dlg: ExceptionRulesDialog) -> None:
        """헤더 바 예외 규칙 버튼 아래에 팝오버를 붙여 표시

        - 창을 옮기거나 크기를 바꾸면 같은 버튼 아래로 위치와 토글 영역을 다시 맞춤(내용, 편집 상태 유지)
        - 메뉴 단축키처럼 버튼을 기준으로 삼을 수 없으면 창 가운데를 기준으로 폴백함
        - 위 영역을 접어 헤더 바가 숨은 상태에서도 보이지 않는 버튼이 아니라 창 가운데를 기준으로 함
          (숨은 버튼은 빈 영역을 가리키므로 그 좌표에 맞추면 엉뚱한 곳에 열림)
        - 버튼 영역은 토글 영역으로 넘겨 버튼을 다시 누르면 그 클릭만으로 닫히게 함
        """
        point = self._exception_anchor_point(dlg)
        if point is None:
            self._present_exception_popover_at_window_center(dlg)
            return
        dlg.show_anchored(partial(self._exception_anchor_point, dlg))

    def _exception_anchor_point(self, dlg: ExceptionRulesDialog) -> QPoint | None:
        """지금 예외 규칙 버튼 아래의 팝업 좌상단 전역 좌표. 버튼을 기준으로 삼을 수 없으면 None

        - 오른쪽 끝 가까운 버튼에서는 팝오버가 화면 밖으로 넘치지 않게 오른쪽을 버튼 오른쪽 끝에 맞춤
        """
        header = self._parent.findChild(HeaderBar)
        anchor = header.btn_edit_exceptions if header is not None else None
        if anchor is None or not anchor.isVisible() or anchor.size().isEmpty():
            return None
        anchor_rect = QRect(anchor.mapToGlobal(QPoint(0, 0)), anchor.size())
        dlg.set_toggle_rect(anchor_rect)
        below_y = anchor_rect.bottom() + EXCEPTION_POPOVER_GAP_PX
        screen = QApplication.screenAt(anchor_rect.center()) or QApplication.primaryScreen()
        if screen is not None and (
            anchor_rect.right() + POPOVER_WIDTH_PX > screen.availableGeometry().right()
        ):
            left = anchor_rect.right() - POPOVER_WIDTH_PX
        else:
            left = anchor_rect.left()
        return QPoint(left, below_y)

    def _present_exception_popover_at_window_center(self, dlg: ExceptionRulesDialog) -> None:
        """버튼을 기준으로 삼을 수 없을 때 창 가운데에 팝오버 표시, 토글 영역은 비움

        - 창 가운데도 창을 옮기고 크기를 바꾸면 따라 옮기고 창 안쪽으로 맞추도록 창을 기준으로 추적함
        """

        def provide() -> QPoint:
            center = self._parent.frameGeometry().center()
            return QPoint(center.x() - POPOVER_WIDTH_PX // 2, center.y())

        dlg.set_toggle_rect(QRect())
        dlg.show_anchored(provide)

    def _handle_exception_rules_applied(
        self, active_tokens: list[str], disabled_tokens: list[str]
    ) -> None:
        """팝오버의 실시간 변경을 호출자에게 그대로 전달"""
        if self._on_exceptions_applied is not None:
            self._on_exceptions_applied(active_tokens, disabled_tokens)

    def _on_diagnostics_report_created(self, archive_name: str) -> None:
        """진단 보고서 생성 결과를 상태 줄로 알림. 실패하면 실패 문구"""
        if archive_name:
            self._on_status(f"진단 보고서를 만들었습니다: {archive_name}")
            return
        self._on_status("진단 보고서를 만들지 못했습니다.")

    def show_help_dialog(
        self,
        config: ClassifierConfig | None = None,
        *,
        active_tab: int | None = None,
        shortcuts: Mapping[str, str] | None = None,
        anchor: str | None = None,
    ) -> HelpDialog:
        """사용 가이드, 고급 활용 독립 비모달 창 표시, 숨겨 둔 창은 설정과 단축키를 갱신해 재사용"""
        if self._help_dialog is not None:
            if config is not None:
                self._help_dialog.update_config(config)
            if shortcuts is not None:
                self._help_dialog.update_shortcuts(shortcuts)
            if active_tab is not None:
                self._help_dialog.set_active_tab(active_tab)
            if anchor:
                self._help_dialog.open_anchor(anchor)
            self._present_independent_dialog(self._help_dialog)
            return self._help_dialog

        initial_tab = (
            HelpDialog.TAB_GUIDE
            if active_tab is None
            else HelpDialog.normalize_tab_index(active_tab)
        )
        dlg = HelpDialog(
            config=config,
            active_tab=initial_tab,
            parent=None,
            shortcuts=shortcuts,
        )
        if self._on_help_tab_changed is not None:
            dlg.tab_changed.connect(self._on_help_tab_changed)
        self._prepare_independent_dialog(dlg)
        self._help_dialog = dlg
        self._present_independent_dialog(dlg)
        if anchor:
            dlg.open_anchor(anchor)
        return dlg

    def _open_settings_help(self, config: object, anchor: str) -> None:
        """설정 화면의 수식, 내부 기준값 버튼 요청을 판정 원리 탭 앵커 이동으로 연결"""
        if not isinstance(config, ClassifierConfig):
            return
        self.show_help_dialog(
            config,
            active_tab=HelpDialog.TAB_CONCEPTS,
            anchor=anchor or None,
        )

    def register_shortcut_listener(
        self, listener: Callable[[Mapping[str, str]], None]
    ) -> None:
        """단축키 변경을 받을 리스너(미리 보기, 전후 비교 창)를 등록"""
        self._shortcut_listeners.append(listener)

    def sync_shortcuts(self, shortcuts: Mapping[str, str]) -> None:
        """단축키 변경을 열려 있는 사용 가이드 창과 등록된 창 리스너에 즉시 전달"""
        if self._help_dialog is not None and self._help_dialog.isVisible():
            self._help_dialog.update_shortcuts(shortcuts)
        for listener in self._shortcut_listeners:
            listener(shortcuts)

    def warn_missing_recent_dir(self, path: str) -> None:
        """존재하지 않는 최근 작업 폴더 제거 안내 경고창 표시"""
        QMessageBox.warning(
            self._parent,
            "폴더를 찾을 수 없음",
            f"선택한 최근 작업 폴더가 존재하지 않아 목록에서 제거합니다:\n{path}",
        )

"""실화면 UX 자동 탐색 시나리오 등록부와 화면 조작 핸들러 모듈

- UC-01..UC-24 핵심 화면과 정기 리뷰 실화면 확인 2건을 등록부로 고정
- 지원되지 않거나 없는 화면은 UnsupportedScreenError로 알려 실행기가 해당 단계만 기록하고 계속하게 함
- 캡처는 앱 위젯의 QWidget.grab()만 사용하고 바탕화면이나 화면 영역은 캡처하지 않음
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from PyQt6 import sip
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QApplication, QLabel, QMenu, QToolButton, QWidget
from scripts.ux_probe_interaction import (
    check_esc_close,
    check_gl_release,
    process_events_until,
    reveal_diagnostics_card,
    run_menu_exec,
    send_key_to_window,
)
from scripts.ux_probe_rules import Finding, exclude_from_stall, wait_events

from src.gui.compare.frame_compare_canvas import FrameCompareCanvas
from src.gui.constants import call_later, make_ui_font
from src.gui.crash_notice_bar import CrashNoticeBar
from src.gui.dialogs.data_cleanup_dialog import DataCleanupDialog
from src.gui.dialogs.log_dialog import LogDialog, LogTab
from src.gui.encode.encode_progress_chips import SegmentSwitch
from src.gui.encode.encode_progress_window import EncodeProgressWindow
from src.gui.encode.encode_resume_dialogs import ResumeDialog
from src.gui.help.help_dialog import HelpDialog
from src.gui.main_window import MainWindow
from src.gui.menus.menu_base import MENU_INTRO_LABEL_NAME
from src.gui.preview.crop_hud import CropEditHud
from src.gui.preview.crop_overlay import CropOverlay
from src.gui.preview.shortcut_guide_popover import ShortcutGuideButton, ShortcutGuidePopover
from src.gui.preview.video_preview_window import VideoPreviewWindow
from src.gui.settings.settings_dialog import SettingsDialog
from src.gui.table import table_context_menu
from src.service.encode.encode_resume import ResumeCount

SETTLE_MS: int = 60
FOLDER_LOAD_TIMEOUT_MS: int = 15000
COMPARE_OPEN_TIMEOUT_MS: int = 3000
CAPTURES_DIR_NAME: str = "captures"


class UnsupportedScreenError(RuntimeError):
    """현재 조건에서 화면을 열 수 없거나 지원하지 않는 경우를 나타내는 예외"""


@dataclass
class ScenarioContext:
    """시나리오 실행 동안 공유하는 창, 경로, 캡처와 발견 항목 수집기"""

    window: MainWindow
    videos_dir: str
    out_dir: str
    findings: list[Finding] = field(default_factory=list)
    captures: list[dict[str, Any]] = field(default_factory=list)
    current_scenario: str = ""
    current_step: str = ""
    capture_prefix: str = ""
    condition: str = ""
    last_capture: str = ""
    on_capture: Callable[[QWidget, str], None] | None = None

    def capture(self, name: str, widget: QWidget | None = None) -> str:
        """지정 위젯(기본 메인 창)을 PNG로 저장하고 캡처 시점 규칙 검사를 실행"""
        target = widget if widget is not None else self.window
        if sip.isdeleted(target):
            raise UnsupportedScreenError(f"캡처 대상 위젯이 없습니다: {name}")
        with exclude_from_stall():
            caps_dir = os.path.join(self.out_dir, CAPTURES_DIR_NAME)
            os.makedirs(caps_dir, exist_ok=True)
            pixmap = target.grab()
            if pixmap.isNull():
                raise RuntimeError(f"위젯 캡처가 비어 있습니다: {name}")
            file_stem = f"{self.capture_prefix}_{name}" if self.capture_prefix else name
            path = os.path.join(caps_dir, f"{file_stem}.png")
            if not pixmap.save(path, "PNG"):
                raise RuntimeError(f"캡처 PNG 저장 실패: {name}")
        rel = f"{CAPTURES_DIR_NAME}/{file_stem}.png"
        self.last_capture = rel
        self.captures.append(
            {
                "condition": self.condition,
                "capture": rel,
                "scenario": self.current_scenario,
                "step": self.current_step,
                "widget": target.objectName() or type(target).__name__,
                "width": pixmap.width(),
                "height": pixmap.height(),
            }
        )
        if self.on_capture is not None:
            self.on_capture(target, rel)
        return rel

    def add_findings(self, findings: list[Finding]) -> None:
        """단계에서 직접 찾은 발견 항목을 수집기에 추가"""
        self.findings.extend(findings)


@dataclass(frozen=True)
class ScenarioStep:
    """시나리오 단계 하나: 식별자, 제목, 실행 함수"""

    step_id: str
    title: str
    handler: Callable[[ScenarioContext], None]


@dataclass(frozen=True)
class ScenarioSpec:
    """시나리오 하나의 메타데이터와 단계 목록"""

    scenario_id: str
    title: str
    kind: str
    steps: tuple[ScenarioStep, ...]

    @property
    def step_ids(self) -> tuple[str, ...]:
        """단계 식별자 목록"""
        return tuple(step.step_id for step in self.steps)


def _settle(ms: int = SETTLE_MS) -> None:
    """이벤트 루프를 잠깐 돌려 배치와 페인트 반영"""
    QApplication.processEvents()
    wait_events(ms)
    QApplication.processEvents()


def ensure_videos_loaded(ctx: ScenarioContext) -> None:
    """합성 영상을 작업 폴더로 불러 표에 행이 생길 때까지 제한 시간 대기"""
    window = ctx.window
    if window.table_model.rowCount() > 0:
        return
    if not os.path.isdir(ctx.videos_dir):
        raise UnsupportedScreenError("합성 영상 폴더가 없습니다")
    with exclude_from_stall():
        window.set_working_directory(ctx.videos_dir)
        window.start_analyze(include_keyframe=False)
        loaded = process_events_until(
            lambda: window.table_model.rowCount() > 0 and not window.task_runner.is_running(),
            timeout_ms=FOLDER_LOAD_TIMEOUT_MS,
        )
    if not loaded or window.table_model.rowCount() <= 0:
        raise UnsupportedScreenError("합성 영상 표를 불러오지 못했습니다")


def _select_first_row(ctx: ScenarioContext) -> None:
    """합성 영상 표 첫 행을 선택"""
    ensure_videos_loaded(ctx)
    table = ctx.window.table_view
    table.selectRow(0)
    table.set_current_row(0)
    _settle(30)


def _visible_widgets(widget_type: type[QWidget]) -> list[QWidget]:
    """현재 보이는 지정 클래스 위젯 목록"""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return []
    result: list[QWidget] = []
    for widget in app.allWidgets():
        if isinstance(widget, widget_type) and not sip.isdeleted(widget) and widget.isVisible():
            result.append(widget)
    return result


def _find_visible_preview() -> VideoPreviewWindow:
    """보이는 내장 미리 보기 창 반환"""
    previews = _visible_widgets(VideoPreviewWindow)
    if not previews:
        raise UnsupportedScreenError("미리 보기 창이 열려 있지 않습니다")
    preview = previews[0]
    assert isinstance(preview, VideoPreviewWindow)
    return preview


def _open_preview(ctx: ScenarioContext) -> VideoPreviewWindow:
    """첫 영상을 선택해 내장 미리 보기 창 열기"""
    _select_first_row(ctx)
    ctx.window.menu.act_preview_selected.trigger()
    opened = process_events_until(
        lambda: bool(_visible_widgets(VideoPreviewWindow)),
        timeout_ms=COMPARE_OPEN_TIMEOUT_MS,
    )
    if not opened:
        raise UnsupportedScreenError("미리 보기 창을 열지 못했습니다")
    preview = _find_visible_preview()
    _settle()
    return preview


def _esc_check(ctx: ScenarioContext, widget: QWidget, step_id: str) -> None:
    """Esc 닫기 규칙 검사 뒤 닫히지 않았으면 강제로 닫아 다음 단계 진행"""
    findings = check_esc_close(
        widget,
        scenario=ctx.current_scenario,
        step=step_id,
        capture=ctx.last_capture,
    )
    ctx.add_findings(findings)
    if not sip.isdeleted(widget) and widget.isVisible():
        widget.close()
        _settle(20)


def _dialog_esc(ctx: ScenarioContext, widget: QWidget, name: str, step_id: str) -> None:
    """팝업/대화상자 캡처 후 Esc 닫기 검사"""
    ctx.capture(name, widget)
    _esc_check(ctx, widget, step_id)


def _settings_dialog(ctx: ScenarioContext) -> SettingsDialog:
    """열려 있는 통합 설정 대화상자 반환"""
    dlg = ctx.window.dialogs.settings_dialog
    if dlg is None or sip.isdeleted(dlg):
        raise UnsupportedScreenError("통합 설정 대화상자가 열려 있지 않습니다")
    return dlg


def _log_dialog(ctx: ScenarioContext) -> LogDialog:
    """열려 있는 작업 기록 대화상자 반환"""
    dlg = ctx.window.dialogs.log_dialog
    if dlg is None or sip.isdeleted(dlg):
        raise UnsupportedScreenError("작업 기록 대화상자가 열려 있지 않습니다")
    return dlg


def _help_dialog(ctx: ScenarioContext) -> HelpDialog:
    """열려 있는 사용 가이드 대화상자 반환"""
    dlg = ctx.window.dialogs.help_dialog
    if dlg is None or sip.isdeleted(dlg):
        raise UnsupportedScreenError("사용 가이드 대화상자가 열려 있지 않습니다")
    return dlg


def _step_main(ctx: ScenarioContext) -> None:
    """메인 창 캡처"""
    ctx.capture("main_window")


def _step_path_focus(ctx: ScenarioContext) -> None:
    """작업 폴더 경로 편집에 들어가 입력 칸과 하위 폴더 자동완성 팝업 캡처"""
    header = ctx.window.header_bar
    header.begin_path_edit()
    _ = process_events_until(lambda: header.path_autocomplete.popup.list_folders.count() > 0, timeout_ms=COMPARE_OPEN_TIMEOUT_MS)
    ctx.capture("path_edit_focus", header)
    ctx.capture("path_autocomplete", header.path_autocomplete.popup)
    header.restore_committed_path()


def _step_header_bar(ctx: ScenarioContext) -> None:
    """헤더 바(분석 실행 버튼 포함) 캡처"""
    ctx.capture("header_bar", ctx.window.header_bar)


def _step_analyze_menu(ctx: ScenarioContext) -> None:
    """분석 모드 메뉴 표시 캡처와 Esc 검사"""
    _popup_menu_esc(ctx, ctx.window.menu.analyze_mode_menu, QPoint(40, 40), "analyze_mode_menu", "분석 모드 메뉴가 열리지 않았습니다")


def _step_refresh(ctx: ScenarioContext) -> None:
    """새로고침 실행 뒤 메인 창 캡처"""
    ctx.window.refresh_current_folder()
    _settle(120)
    ctx.capture("refresh_state")


def _step_filter_collapse(ctx: ScenarioContext) -> None:
    """메인 창 폭 세 단계에서 필터 바 접힘 모습 캡처"""
    window = ctx.window
    original = window.size()
    for width, height, name in (
        (1280, 800, "filter_bar_full"),
        (980, 700, "filter_bar_mid"),
        (760, 640, "filter_bar_min"),
    ):
        window.resize(width, height)
        _settle(80)
        ctx.capture(name, window.filter_bar)
    window.resize(original)
    _settle(40)


def _step_search(ctx: ScenarioContext) -> None:
    """검색어 입력과 필터 초기화 화면 캡처"""
    ensure_videos_loaded(ctx)
    ctx.window.filter_bar.search_edit.setText("clip")
    _settle(300)
    ctx.capture("filter_search")
    ctx.window.filter_bar.search_edit.clear()
    _settle(80)


def _step_column_filter(ctx: ScenarioContext) -> None:
    """열 필터 팝오버 열기, 캡처, Esc 닫기 검사"""
    ensure_videos_loaded(ctx)
    popover = ctx.window.table_view.open_column_filter_popover(0)
    if popover is None:
        raise UnsupportedScreenError("열 필터 팝오버를 열 수 없습니다")
    if not process_events_until(popover.isVisible, timeout_ms=800):
        raise UnsupportedScreenError("열 필터 팝오버가 표시되지 않았습니다")
    _settle(20)
    _dialog_esc(ctx, popover, "column_filter_popover", "column_filter_popover")


def _step_header_menu(ctx: ScenarioContext) -> None:
    """표 헤더 우클릭 메뉴 표시, 캡처, Esc 검사"""
    _capture_exec_menu(
        ctx,
        "header_context_menu",
        "헤더 메뉴가 열리지 않았습니다",
        lambda: table_context_menu.show_header_context_menu(ctx.window.table_view, QPoint(30, 10)),
    )


def _step_row_menu(ctx: ScenarioContext) -> None:
    """표 행 우클릭 메뉴 표시, 캡처, Esc 검사"""
    _select_first_row(ctx)
    selected = ctx.window.table_view.get_selected_evaluations()
    if not selected:
        raise UnsupportedScreenError("우클릭 메뉴 대상 행이 선택되지 않았습니다")
    _capture_exec_menu(
        ctx,
        "row_context_menu",
        "행 우클릭 메뉴가 열리지 않았습니다",
        lambda: table_context_menu.show_row_context_menu(
            ctx.window.table_view, QPoint(30, 30), selected[0], selected, []
        ),
    )


def _capture_exec_menu(ctx: ScenarioContext, name: str, missing_error: str, opener: Callable[[], None]) -> None:
    """exec()로 열리는 컨텍스트 메뉴를 열린 동안 캡처하고 Esc 닫기 검사"""
    holder: dict[str, Any] = {}

    def handle() -> None:
        app = QApplication.instance()
        popup = app.activePopupWidget() if isinstance(app, QApplication) else None
        if not isinstance(popup, QMenu):
            popups = _visible_widgets(QMenu)
            popup = popups[0] if popups else None
        if not isinstance(popup, QMenu):
            holder["error"] = UnsupportedScreenError(missing_error)
            return
        ctx.capture(name, popup)
        holder["findings"] = check_esc_close(popup, scenario=ctx.current_scenario, step=name, capture=ctx.last_capture)
        if popup.isVisible():
            popup.close()

    run_menu_exec(ctx.window, handle, opener)
    if "findings" in holder:
        ctx.add_findings(holder["findings"])
    if "error" in holder:
        raise holder["error"]


def _step_preset_compact(ctx: ScenarioContext) -> None:
    """열 프리셋과 좁게 보기 전환 캡처"""
    display = ctx.window.table_display
    display.apply_preset("quality")
    _settle(60)
    ctx.capture("column_preset_quality")
    display.set_compact(True)
    _settle(60)
    ctx.capture("compact_table")
    display.set_compact(False)
    display.apply_preset("default")
    _settle(40)


def _step_undo_redo(ctx: ScenarioContext) -> None:
    """열 프리셋 변경 뒤 되돌리기/다시 실행 캡처"""
    display = ctx.window.table_display
    display.apply_preset("specs")
    _settle(40)
    ctx.window.shortcuts.trigger_undo()
    _settle(40)
    ctx.capture("undo_state")
    ctx.window.shortcuts.trigger_redo()
    _settle(40)
    ctx.capture("redo_state")
    display.apply_preset("default")


def _step_grouping(ctx: ScenarioContext) -> None:
    """행 묶기와 그룹 접힘 전환 캡처"""
    ensure_videos_loaded(ctx)
    group_model = ctx.window.table_view.group_model
    group_model.set_group_by("folder")
    _settle(80)
    ctx.capture("row_grouping")
    group_model.collapse_all_groups()
    _settle(60)
    ctx.capture("row_group_collapsed")
    group_model.expand_all_groups()
    group_model.set_group_by("")
    _settle(40)


def _step_tuner(ctx: ScenarioContext) -> None:
    """판별 기준 튜닝 설정 탭 캡처와 Esc 검사"""
    ctx.window.open_tuner()
    dlg = _settings_dialog(ctx)
    _settle(80)
    _dialog_esc(ctx, dlg, "criteria_tuner", "criteria_tuner")


def _step_exception_popover(ctx: ScenarioContext) -> None:
    """예외 규칙 팝오버 열기, 캡처, Esc 검사"""
    dlg = ctx.window.dialogs.open_exception_editor([], [])
    if not process_events_until(dlg.isVisible, timeout_ms=1000):
        raise UnsupportedScreenError("예외 규칙 팝오버가 표시되지 않았습니다")
    _settle(20)
    _dialog_esc(ctx, dlg, "exception_rules_popover", "exception_rules_popover")


def _popup_menu_esc(ctx: ScenarioContext, menu: QMenu, offset: QPoint, name: str, err: str) -> None:
    """지정 메뉴를 팝업으로 열고 캡처 뒤 Esc 닫기 검사"""
    menu.popup(ctx.window.mapToGlobal(offset))
    if not process_events_until(menu.isVisible, timeout_ms=800):
        raise UnsupportedScreenError(err)
    _settle(20)
    _dialog_esc(ctx, menu, name, name)


def _step_manual_target_menu(ctx: ScenarioContext) -> None:
    """직접 지정 메뉴 표시 캡처와 Esc 검사"""
    _select_first_row(ctx)
    _popup_menu_esc(ctx, ctx.window.menu.manual_target_menu, QPoint(60, 60), "manual_target_menu", "직접 지정 메뉴가 열리지 않았습니다")


def _step_scale_menu(ctx: ScenarioContext) -> None:
    """크기 조절 방식 메뉴 표시 캡처와 Esc 검사"""
    _popup_menu_esc(ctx, ctx.window.menu.scale_algorithm_menu, QPoint(60, 80), "scale_algorithm_menu", "크기 조절 방식 메뉴가 열리지 않았습니다")


def _step_preview_basic(ctx: ScenarioContext) -> None:
    """미리 보기 창 열기와 기본 화면 캡처"""
    preview = _open_preview(ctx)
    ctx.capture("preview_normal", preview)


def _step_preview_info(ctx: ScenarioContext) -> None:
    """미리 보기 정보 표시 전환 캡처"""
    preview = _find_visible_preview()
    send_key_to_window(preview, Qt.Key.Key_I)
    _settle(80)
    ctx.capture("preview_info", preview)


def _step_preview_crop(ctx: ScenarioContext) -> None:
    """미리 보기 여백 편집 전환 캡처"""
    preview = _find_visible_preview()
    send_key_to_window(preview, Qt.Key.Key_B)
    _settle(120)
    for overlay_type in (CropOverlay, CropEditHud):
        overlay = preview.findChild(overlay_type)
        if overlay is None or not overlay.isVisible():
            raise UnsupportedScreenError(f"여백 편집 구성 요소가 표시되지 않았습니다: {overlay_type.__name__}")
        ctx.capture(overlay_type.__name__, overlay)
    send_key_to_window(preview, Qt.Key.Key_B)
    _settle(60)


def _step_preview_settings(ctx: ScenarioContext) -> None:
    """미리 보기 설정 팝업 캡처와 Esc 검사"""
    preview = _find_visible_preview()
    button = preview.findChild(QToolButton, "PreviewSettingsButton")
    if button is None:
        raise UnsupportedScreenError("미리 보기 설정 버튼을 찾을 수 없습니다")
    button.click()
    _settle(80)
    popups = _visible_widgets(QWidget)
    popup = next((w for w in popups if type(w).__name__ == "PreviewSettingsPopup"), None)
    if popup is None:
        raise UnsupportedScreenError("미리 보기 설정 팝업이 열리지 않았습니다")
    _dialog_esc(ctx, popup, "preview_settings_popup", "preview_settings_popup")


def _step_preview_fullscreen(ctx: ScenarioContext) -> None:
    """미리 보기 최대화 뒤 전체화면 전환과 해제 캡처"""
    preview = _find_visible_preview()
    preview.showMaximized()
    _settle(120)
    for name in ("preview_fullscreen", "preview_restored"):
        send_key_to_window(preview, Qt.Key.Key_F)
        _settle(200)
        ctx.capture(name, preview)
    preview.showNormal()
    _settle(80)


def _step_preview_close(ctx: ScenarioContext) -> None:
    """미리 보기 창 Esc 닫기 검사"""
    preview = _find_visible_preview()
    _esc_check(ctx, preview, "preview_close")


def _step_shortcut_guide(ctx: ScenarioContext) -> None:
    """단축키 안내 팝오버 열기, 캡처, Esc 검사"""
    preview = _find_visible_preview()
    button = preview.findChild(ShortcutGuideButton)
    if button is None:
        raise UnsupportedScreenError("단축키 안내 버튼을 찾을 수 없습니다")
    button.open_guide()
    _settle(80)
    popovers = [w for w in _visible_widgets(ShortcutGuidePopover)]
    if not popovers:
        raise UnsupportedScreenError("단축키 안내 팝오버가 열리지 않았습니다")
    popover = popovers[0]
    _dialog_esc(ctx, popover, "shortcut_guide_popover", "shortcut_guide_popover")
    button.close_guide()


def _step_compare(ctx: ScenarioContext) -> None:
    """전후 비교 OpenGL 화면 열기와 캡처"""
    ctx.capture("compare_opengl", _open_compare(ctx))


def _compare_frames_ready(preview: VideoPreviewWindow) -> bool:
    """전후 비교 캔버스에 원본/비교 프레임이 모두 올라왔는지 확인"""
    if not preview.compare_mode:
        return False
    canvas = preview.findChild(FrameCompareCanvas)
    if canvas is None or sip.isdeleted(canvas):
        return False
    return getattr(canvas, "_original", None) is not None and getattr(canvas, "_compared", None) is not None


def _open_compare(ctx: ScenarioContext) -> VideoPreviewWindow:
    """다운스케일 대상이 있는 합성 가로 영상으로 전후 비교 모드를 열고 프레임 렌더 대기"""
    ensure_videos_loaded(ctx)
    table = ctx.window.table_view
    target_row = 0
    for row in range(table.group_model.rowCount()):
        candidate = table.video_path_at_row(row)
        if candidate and candidate.endswith("clip_landscape_1s.mp4"):
            target_row = row
            break
    table.selectRow(target_row)
    table.set_current_row(target_row)
    _settle(30)
    path = table.video_path_at_row(target_row)
    if not path:
        raise UnsupportedScreenError("전후 비교할 영상 경로가 없습니다")
    ctx.window.frame_compare.open_path(path, 0.0, auto_play=False, owner=ctx.window)
    opened = process_events_until(
        lambda: bool(_visible_widgets(VideoPreviewWindow)),
        timeout_ms=COMPARE_OPEN_TIMEOUT_MS,
    )
    if not opened:
        raise UnsupportedScreenError("전후 비교 창을 열지 못했습니다")
    preview = _find_visible_preview()
    with exclude_from_stall():
        process_events_until(
            lambda: _compare_frames_ready(preview),
            timeout_ms=COMPARE_OPEN_TIMEOUT_MS + 2000,
        )
    _settle(200)
    return preview


def _step_compare_roundtrip(ctx: ScenarioContext) -> None:
    """전후 비교에서 미리 보기로 왕복 캡처"""
    preview = _find_visible_preview()
    preview.leave_compare()
    _settle(180)
    ctx.capture("compare_to_preview", preview)
    ctx.window.frame_compare.toggle()
    _settle(220)
    ctx.capture("preview_to_compare", preview)


def _step_compare_close(ctx: ScenarioContext) -> None:
    """전후 비교 창 닫기와 Esc 검사"""
    _esc_check(ctx, _find_visible_preview(), "compare_close")


def _encode_window(ctx: ScenarioContext) -> EncodeProgressWindow:
    """인코딩 진행 창을 열고 반환"""
    ctx.window.footer_bar.encode_window_requested.emit()
    _settle(120)
    windows = _visible_widgets(EncodeProgressWindow)
    if not windows:
        raise UnsupportedScreenError("인코딩 진행 창이 열려 있지 않습니다")
    window = windows[0]
    assert isinstance(window, EncodeProgressWindow)
    return window


def _step_encode_tabs(ctx: ScenarioContext) -> None:
    """인코딩 진행 창 3탭 전환 캡처"""
    window = _encode_window(ctx)
    ctx.capture("encode_summary", window)
    switch = window.findChild(SegmentSwitch, "EncodeSegmentSwitch")
    if switch is None:
        raise UnsupportedScreenError("인코딩 탭 전환 막대를 찾을 수 없습니다")
    for idx, name in ((1, "encode_progress"), (2, "encode_results")):
        switch.setCurrentIndex(idx)
        _settle(60)
        ctx.capture(name, window)


def _step_encode_min_size(ctx: ScenarioContext) -> None:
    """인코딩 진행 창 최소 폭 요청 후 실제 크기로 캡처"""
    window = _encode_window(ctx)
    window.resize(window.minimumWidth(), 440)
    _settle(100)
    ctx.capture(f"encode_min_{window.width()}x{window.height()}", window)
    window.close()
    _settle(40)


def _step_encode_result_tab(ctx: ScenarioContext) -> None:
    """인코딩 결과 탭 캡처"""
    window = _encode_window(ctx)
    switch = window.findChild(SegmentSwitch, "EncodeSegmentSwitch")
    if switch is not None:
        switch.setCurrentIndex(2)
    _settle(80)
    ctx.capture("encode_result_states", window)
    window.close()
    _settle(40)


def _step_resume_dialog(ctx: ScenarioContext) -> None:
    """중단된 배치 재개 확인 대화상자 열기, 캡처, Esc 닫기 검사"""
    sample_part = os.path.join(ctx.videos_dir, "clip_landscape_1s.mp4.part")
    count = ResumeCount(resumable=2, replace_pending=1, excluded=0)
    dialog = ResumeDialog(count, [sample_part], ctx.window)
    dialog.show()
    try:
        if not process_events_until(dialog.isVisible, timeout_ms=800):
            raise UnsupportedScreenError("중단 배치 재개 대화상자가 표시되지 않았습니다")
        _settle(60)
        _dialog_esc(ctx, dialog, "encode_resume_dialog", "resume_dialog")
    finally:
        if not sip.isdeleted(dialog):
            dialog.close()
            dialog.deleteLater()
            _settle(20)


def _step_crash_notice_bar(ctx: ScenarioContext) -> None:
    """비정상 종료 안내 막대 표시, 캡처, 닫기 동작 확인"""
    central = ctx.window.centralWidget()
    layout = central.layout() if central is not None else None
    bar = CrashNoticeBar(central or ctx.window)
    if layout is not None:
        layout.addWidget(bar)
    bar.show()
    try:
        _settle(60)
        ctx.capture("crash_notice_bar", bar)
        bar.dismiss()
        _settle(20)
    finally:
        if not sip.isdeleted(bar):
            bar.hide()
            bar.deleteLater()
            _settle(20)


def _step_encode_progress_control(ctx: ScenarioContext) -> None:
    """인코딩 진행 탭 제어 화면과 재열기 전환 캡처"""
    window = _encode_window(ctx)
    switch = window.findChild(SegmentSwitch, "EncodeSegmentSwitch")
    if switch is not None:
        switch.setCurrentIndex(1)
    _settle(80)
    ctx.capture("encode_progress_control", window)
    window.close()
    _settle(40)


def _step_settings_categories(ctx: ScenarioContext) -> None:
    """통합 설정 5범주 순회 캡처"""
    ctx.window.open_settings(active_tab=0)
    dlg = _settings_dialog(ctx)
    _settle(80)
    for tab_index, name in (
        (SettingsDialog.TAB_GENERAL, "settings_tab_general"),
        (SettingsDialog.TAB_RESOLUTION, "settings_tab_resolution"),
        (SettingsDialog.TAB_CRITERIA, "settings_tab_criteria"),
        (SettingsDialog.TAB_EXECUTION, "settings_tab_execution"),
        (SettingsDialog.TAB_SHORTCUTS, "settings_tab_shortcuts"),
    ):
        dlg.set_active_tab(tab_index)
        _settle(60)
        ctx.capture(name, dlg)


def _step_settings_rail(ctx: ScenarioContext) -> None:
    """설정 아이콘 레일 620px 경계와 580x500 최소 근처 캡처"""
    dlg = _settings_dialog(ctx)
    for w, h, name in ((620, 620, "settings_rail_620"), (580, 500, "settings_rail_580x500")):
        dlg.resize(w, h)
        _settle(100)
        ctx.capture(name, dlg)
    _esc_check(ctx, dlg, "settings_esc")


def _step_shortcut_help_popover(ctx: ScenarioContext) -> None:
    """단축키 안내 팝오버(미리 보기 창을 통한 열기와 Esc 닫기)"""
    _open_preview(ctx)
    _step_shortcut_guide(ctx)
    preview = _find_visible_preview()
    _esc_check(ctx, preview, "shortcut_help_preview_close")


def _step_data_cleanup(ctx: ScenarioContext) -> None:
    """데이터 정리 대화상자 열기, 캡처, Esc 검사"""
    holder: dict[str, Any] = {}

    def handle() -> None:
        app = QApplication.instance()
        modal = app.activeModalWidget() if isinstance(app, QApplication) else None
        if not isinstance(modal, DataCleanupDialog):
            holder["error"] = UnsupportedScreenError("데이터 정리 대화상자가 열리지 않았습니다")
            return
        _settle(120)
        ctx.capture("data_cleanup_dialog", modal)
        holder["findings"] = check_esc_close(
            modal,
            scenario=ctx.current_scenario,
            step="data_cleanup_esc",
            capture=ctx.last_capture,
        )
        if modal.isVisible():
            modal.reject()

    call_later(ctx.window, 0, handle)
    ctx.window.menu.act_open_data_cleanup.trigger()
    if "findings" in holder:
        ctx.add_findings(holder["findings"])
    if "error" in holder:
        raise holder["error"]


def _step_log_tabs(ctx: ScenarioContext) -> None:
    """작업 기록 3탭 순회 캡처와 Esc 검사"""
    for tab, name in (
        (LogTab.LOG, "log_tab_log"),
        (LogTab.COMMAND, "log_tab_command"),
        (LogTab.EXPORT, "log_tab_export"),
    ):
        ctx.window.show_log_dialog(tab)
        dlg = _log_dialog(ctx)
        _settle(80)
        ctx.capture(name, dlg)
    dlg = _log_dialog(ctx)
    _esc_check(ctx, dlg, "log_dialog_esc")


def _step_help_tabs(ctx: ScenarioContext) -> None:
    """사용 가이드 4탭 순회 캡처와 Esc 검사"""
    ctx.window.dialogs.show_help_dialog()
    dlg = _help_dialog(ctx)
    _settle(120)
    for tab_index, name in (
        (HelpDialog.TAB_GUIDE, "help_tab_guide"),
        (HelpDialog.TAB_CONCEPTS, "help_tab_concepts"),
        (HelpDialog.TAB_SYNTAX_SHORTCUTS, "help_tab_syntax"),
        (HelpDialog.TAB_GLOSSARY, "help_tab_glossary"),
    ):
        dlg.set_active_tab(tab_index)
        _settle(100)
        ctx.capture(name, dlg)
    _esc_check(ctx, dlg, "help_dialog_esc")


def _step_diagnostics_card(ctx: ScenarioContext) -> None:
    """설정 일반 탭의 진단 카드 캡처"""
    ctx.window.open_settings(active_tab=SettingsDialog.TAB_GENERAL)
    dlg = _settings_dialog(ctx)
    reveal_diagnostics_card(dlg)
    _settle(80)
    ctx.capture("diagnostics_card", dlg)
    _esc_check(ctx, dlg, "diagnostics_settings_esc")


def _step_review_menu_13pt(ctx: ScenarioContext) -> None:  # noqa: C901
    """menu_base.py 설명 줄 13pt 실화면 확인: 행 우클릭 하위 메뉴 설명 라벨 캡처"""
    app = QApplication.instance()
    prev_font = app.font() if isinstance(app, QApplication) else None
    if isinstance(app, QApplication):
        app.setFont(make_ui_font(13))
        _settle(40)
    try:
        _select_first_row(ctx)
        table = ctx.window.table_view
        selected = table.get_selected_evaluations()
        if not selected:
            raise UnsupportedScreenError("13pt 메뉴 확인 대상 행이 선택되지 않았습니다")
        holder: dict[str, Any] = {}

        def handle() -> None:
            cur_app = QApplication.instance()
            row_menu = cur_app.activePopupWidget() if isinstance(cur_app, QApplication) else None
            if not isinstance(row_menu, QMenu):
                popups = _visible_widgets(QMenu)
                row_menu = popups[0] if popups else None
            if not isinstance(row_menu, QMenu):
                holder["error"] = UnsupportedScreenError("행 우클릭 메뉴가 열리지 않았습니다")
                return
            try:
                submenus: list[tuple[QMenu, str, str]] = []
                names = ("menu_base_intro_label", "menu_base_scale_intro_label")
                for act in row_menu.actions():
                    sub = act.menu()
                    if sub is not None and sub.findChild(QLabel, MENU_INTRO_LABEL_NAME) is not None:
                        idx = len(submenus)
                        cap_name = names[idx] if idx < len(names) else f"{names[-1]}_{idx}"
                        submenus.append((sub, cap_name, f"menu_base_esc_{idx}"))
                if len(submenus) < 2:
                    holder["error"] = UnsupportedScreenError(
                        f"설명 라벨({MENU_INTRO_LABEL_NAME})이 있는 하위 메뉴가 부족합니다: {len(submenus)}개"
                    )
                    return
                step_findings: list[Finding] = []
                for sub, capture_name, step_id in submenus:
                    sub.popup(row_menu.mapToGlobal(QPoint(row_menu.width(), 20)))
                    if not process_events_until(sub.isVisible, timeout_ms=1000):
                        holder["error"] = UnsupportedScreenError(f"하위 메뉴가 열리지 않았습니다: {capture_name}")
                        return
                    _settle(60)
                    ctx.capture(capture_name, sub)
                    step_findings.extend(
                        check_esc_close(sub, scenario=ctx.current_scenario, step=step_id, capture=ctx.last_capture)
                    )
                    if sub.isVisible():
                        sub.close()
                holder["findings"] = step_findings
            finally:
                if not sip.isdeleted(row_menu) and row_menu.isVisible():
                    row_menu.close()

        show_menu = table_context_menu.show_row_context_menu
        run_menu_exec(ctx.window, handle, lambda: show_menu(table, QPoint(30, 30), selected[0], selected, []))
        if "findings" in holder:
            ctx.add_findings(holder["findings"])
        if "error" in holder:
            raise holder["error"]
    finally:
        if isinstance(app, QApplication) and prev_font is not None:
            app.setFont(prev_font)
            _settle(20)


def _step_review_gl_delete(ctx: ScenarioContext) -> None:
    """frame_compare_gl.py glDeleteTextures 확인: 비교 화면에서 텍스처 해제와 재초기화"""
    preview = _open_compare(ctx)
    canvas = preview.findChild(FrameCompareCanvas)
    ctx.add_findings(check_gl_release(canvas, scenario=ctx.current_scenario, step="gl_release"))
    _dialog_esc(ctx, preview, "gl_compare_open", "gl_compare_close")


def _step_review_gl_reopen(ctx: ScenarioContext) -> None:
    """해제 뒤 비교 창을 다시 열어 프레임이 다시 그려지는지 확인"""
    preview = _open_compare(ctx)
    _dialog_esc(ctx, preview, "gl_compare_reopen", "gl_compare_close_again")


def _s(scenario_id: str, title: str, kind: str, *steps: tuple[str, str, Callable[[ScenarioContext], None]]) -> ScenarioSpec:
    """시나리오 정의 생성 도우미"""
    return ScenarioSpec(
        scenario_id=scenario_id,
        title=title,
        kind=kind,
        steps=tuple(ScenarioStep(step_id, step_title, handler) for step_id, step_title, handler in steps),
    )


def build_scenario_registry() -> tuple[ScenarioSpec, ...]:
    """UC-01..UC-24와 정기 리뷰 실화면 2건을 포함한 시나리오 등록부 반환"""
    return (
        _s("UC-01", "UC-01 작업 폴더 지정과 경로 자동완성", "scenario",
           ("main_window", "메인 창 표시", _step_main),
           ("path_focus", "경로 입력 포커스", _step_path_focus)),
        _s("UC-02", "UC-02 빠른 분석과 정밀 분석 실행 및 중단", "scenario",
           ("main_window", "메인 창과 분석 버튼", _step_main),
           ("header_bar", "헤더 분석 컨트롤", _step_header_bar)),
        _s("UC-03", "UC-03 화질 분석과 여백 감지 실행 및 중단", "scenario",
           ("analyze_mode_menu", "분석 모드 팝업", _step_analyze_menu),
           ("main_window", "메인 창", _step_main)),
        _s("UC-04", "UC-04 외부 파일 변경 점검과 수동 새로고침", "scenario",
           ("refresh", "새로고침 상태", _step_refresh),
           ("main_window", "메인 창", _step_main)),
        _s("UC-05", "UC-05 비정상 종료 복구 안내와 진단 보고서", "scenario",
           ("crash_notice_bar", "비정상 종료 안내 막대", _step_crash_notice_bar),
           ("diagnostics_card", "설정 진단 카드", _step_diagnostics_card),
           ("main_window", "메인 창", _step_main)),
        _s("UC-06", "UC-06 검색과 열별 필터, 필터 초기화", "scenario",
           ("filter_collapse", "필터 바 3단계 접힘", _step_filter_collapse),
           ("search", "검색어 입력", _step_search),
           ("column_filter", "열 필터 팝오버", _step_column_filter)),
        _s("UC-07", "UC-07 정렬, 행 묶기와 그룹 접힘", "scenario",
           ("grouping", "행 묶기와 그룹 접힘", _step_grouping),
           ("main_window", "메인 창", _step_main)),
        _s("UC-08", "UC-08 열 프리셋과 좁게 보기", "scenario",
           ("preset_compact", "열 프리셋과 좁게 보기", _step_preset_compact),
           ("header_menu", "헤더 우클릭 메뉴", _step_header_menu)),
        _s("UC-09", "UC-09 표 행 조작과 우클릭 메뉴", "scenario",
           ("row_menu", "행 우클릭 메뉴", _step_row_menu),
           ("main_window", "메인 창", _step_main)),
        _s("UC-10", "UC-10 되돌리기, 다시 실행과 선택 복원", "scenario",
           ("undo_redo", "되돌리기와 다시 실행", _step_undo_redo),
           ("main_window", "메인 창", _step_main)),
        _s("UC-11", "UC-11 실시간 판별 기준 튜닝", "scenario",
           ("criteria_tuner", "판별 기준 탭", _step_tuner),
           ("main_window", "메인 창", _step_main)),
        _s("UC-12", "UC-12 실시간 예외 규칙 편집", "scenario",
           ("exception_popover", "예외 규칙 팝오버", _step_exception_popover),
           ("main_window", "메인 창", _step_main)),
        _s("UC-13", "UC-13 영상별 직접 지정", "scenario",
           ("manual_target_menu", "직접 지정 메뉴", _step_manual_target_menu),
           ("scale_menu", "크기 조절 방식 메뉴", _step_scale_menu)),
        _s("UC-14", "UC-14 내장 미리 보기와 전체화면, 정보, 설정 팝업", "scenario",
           ("preview_basic", "미리 보기 기본 화면", _step_preview_basic),
           ("preview_info", "정보 표시 전환", _step_preview_info),
           ("preview_crop", "여백 편집 전환", _step_preview_crop),
           ("preview_settings", "미리 보기 설정 팝업", _step_preview_settings),
           ("preview_fullscreen", "최대화와 전체화면 왕복", _step_preview_fullscreen),
           ("preview_close", "미리 보기 Esc 닫기", _step_preview_close)),
        _s("UC-15", "UC-15 여백 미리 보기와 활성 화면 직접 편집", "scenario",
           ("preview_basic", "미리 보기 창 열기", _step_preview_basic),
           ("preview_crop", "여백 편집 화면", _step_preview_crop),
           ("preview_close", "미리 보기 Esc 닫기", _step_preview_close)),
        _s("UC-16", "UC-16 전후 비교 OpenGL과 미리 보기 왕복", "scenario",
           ("compare", "전후 비교 OpenGL 화면", _step_compare),
           ("compare_roundtrip", "비교와 미리 보기 왕복", _step_compare_roundtrip),
           ("compare_close", "비교 창 Esc 닫기", _step_compare_close)),
        _s("UC-17", "UC-17 인코딩 브리핑, 대기열과 배치 실행", "scenario",
           ("encode_tabs", "인코딩 3탭", _step_encode_tabs),
           ("encode_min_size", "인코딩 최소 크기 380x440", _step_encode_min_size)),
        _s("UC-18", "UC-18 인코딩 진행 중 제어와 완료 후 동작", "scenario",
           ("encode_progress_control", "인코딩 진행 탭 제어", _step_encode_progress_control),
           ("encode_min_size", "인코딩 최소 크기", _step_encode_min_size)),
        _s("UC-19", "UC-19 교체 대기 항목 처리와 결과 목록", "scenario",
           ("encode_result", "인코딩 결과 탭", _step_encode_result_tab),
           ("main_window", "메인 창", _step_main)),
        _s("UC-20", "UC-20 중단된 배치 재개 확인", "scenario",
           ("main_window", "메인 창", _step_main),
           ("resume_dialog", "중단 배치 재개 대화상자", _step_resume_dialog)),
        _s("UC-21", "UC-21 환경 설정 5범주와 620px 아이콘 레일", "scenario",
           ("settings_categories", "설정 5범주", _step_settings_categories),
           ("settings_rail", "620px 레일 경계와 580x500", _step_settings_rail)),
        _s("UC-22", "UC-22 단축키 조회와 안내 팝오버", "scenario",
           ("shortcut_guide", "단축키 안내 팝오버", _step_shortcut_help_popover),
           ("main_window", "메인 창", _step_main)),
        _s("UC-23", "UC-23 통합 데이터 정리", "scenario",
           ("data_cleanup", "데이터 정리 대화상자", _step_data_cleanup),
           ("main_window", "메인 창", _step_main)),
        _s("UC-24", "UC-24 작업 기록 3탭과 사용 가이드 4탭", "scenario",
           ("log_tabs", "작업 기록 3탭", _step_log_tabs),
           ("help_tabs", "사용 가이드 4탭", _step_help_tabs)),
        _s("REVIEW-MENU-13PT", "정기 리뷰 실화면: menu_base.py 13pt 설명 줄 폭", "review",
           ("menu_13pt", "13pt 메뉴 설명 줄", _step_review_menu_13pt)),
        _s("REVIEW-GL-DELETE-TEXTURES", "정기 리뷰 실화면: frame_compare_gl.py glDeleteTextures 컨텍스트 재생성과 종료", "review",
           ("gl_open", "OpenGL 텍스처 해제와 재초기화", _step_review_gl_delete),
           ("gl_reopen", "OpenGL 비교 창 다시 열기", _step_review_gl_reopen)),
    )


def scenario_ids() -> tuple[str, ...]:
    """등록부의 시나리오 식별자 목록"""
    return tuple(spec.scenario_id for spec in build_scenario_registry())


def filter_scenarios(
    registry: tuple[ScenarioSpec, ...],
    *,
    only: str | None = None,
    mode: str = "all",
) -> list[ScenarioSpec]:
    """시나리오 식별자 필터와 모드(review/scenario/all)로 실행 목록 좁힘"""
    wanted = {token.strip().upper() for token in only.split(",") if token.strip()} if only else set()
    selected: list[ScenarioSpec] = []
    for spec in registry:
        if wanted and spec.scenario_id.upper() not in wanted:
            continue
        if mode == "review" and spec.kind != "review":
            continue
        if mode == "scenario" and spec.kind != "scenario":
            continue
        selected.append(spec)
    return selected

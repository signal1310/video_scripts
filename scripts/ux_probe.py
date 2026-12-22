"""실화면 Windows UX 자동 탐색 도구 진입 CLI

- 전용 임시 폴더와 lavfi 합성 영상으로 앱을 격리 실행하고, 시나리오와 시드 퍼징을 돌며
  글자 잘림, 겹침, 화면 이탈, Esc 닫기, 멈춤/런타임 오류, 테마 대비/갱신을 검사
- 캡처와 report.json/report.html은 저장소 밖 --out 폴더에만 저장하고 정보 등급을 넘는 발견이나 오류가 있으면 비정상 종료
- 수동 실행 도구이며 check.ps1 기본 검증에는 넣지 않음
"""

# ruff: noqa: E402

from __future__ import annotations

import argparse
import contextlib
import itertools
import os
import platform
import re
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtWidgets import (
    QApplication,
    QMenu,
    QTabWidget,
    QWidget,
)
from scripts.ux_probe_fuzz import (
    DEFAULT_FUZZ_STEPS,
    FuzzAction,
    FuzzOutcome,
    build_repro_payload,
    run_fuzz_plan,
    tail_action_log,
    write_repro_json,
)
from scripts.ux_probe_interaction import (
    ProbeRuntimeMonitor,
    check_esc_close,
    check_modal_lock,
    check_stall,
    check_window_leaks,
    process_events_until,
    run_menu_exec,
)
from scripts.ux_probe_report import build_report_payload, write_reports
from scripts.ux_probe_rules import (
    SEVERITY_INFO,
    Finding,
    consume_stall_excluded_ms,
    dedupe_findings,
    finding_from_dict,
    reset_stall_excluded_ms,
    stamp_finding_condition,
    wait_events,
    widget_path,
)
from scripts.ux_probe_sandbox import (
    VideoCreationResult,
    create_synthetic_videos,
    install_probe_sandbox,
    is_inside_repo,
    validate_out_dir,
)
from scripts.ux_probe_scenarios import (
    ScenarioContext,
    ScenarioSpec,
    UnsupportedScreenError,
    build_scenario_registry,
    ensure_videos_loaded,
    filter_scenarios,
)
from scripts.ux_probe_theme import collect_tree_findings, find_stale_theme_findings

from src.gui import install_standard_translator
from src.gui.constants import make_ui_font
from src.gui.encode.encode_progress_chips import SegmentSwitch
from src.gui.main_window import MainWindow
from src.gui.preview.shortcut_guide_popover import ShortcutGuideButton, ShortcutGuidePopover
from src.gui.preview.video_preview_window import VideoPreviewWindow
from src.gui.table import table_context_menu
from src.gui.theme import ThemeManager

DEFAULT_THEMES: str = "dark,light"
DEFAULT_FONT_PTS: str = "10,13"
DEFAULT_SIZES: str = "900x600,1280x800,maximized"
DEFAULT_SEED: int = 1
DEFAULT_MODE: str = "all"
FUZZ_SCENARIO_ID: str = "FUZZ"
SIZE_RE = re.compile(r"^(\d{2,5})x(\d{2,5})$")
MIN_WINDOW_WIDTH: int = 320
MIN_WINDOW_HEIGHT: int = 240
MIN_FONT_PT: int = 6
MAX_FONT_PT: int = 32
CONDITION_SETTLE_MS: int = 120
TEARDOWN_SETTLE_MS: int = 80


@dataclass(frozen=True)
class WindowSizeSpec:
    """메인 창 크기 조건. maximized면 창을 최대화로 띄움"""

    label: str
    width: int | None = None
    height: int | None = None
    maximized: bool = False

    def apply(self, window: MainWindow) -> None:
        """조건 크기를 메인 창에 적용"""
        if self.maximized:
            window.showMaximized()
        else:
            window.showNormal()
            assert self.width is not None and self.height is not None
            window.resize(self.width, self.height)


@dataclass(frozen=True)
class ConditionConfig:
    """테마, 글꼴 크기, 창 크기 조합 하나"""

    theme: str
    font_pt: int
    size: WindowSizeSpec

    @property
    def label(self) -> str:
        """캡처 파일과 조건 기록에 쓰는 짧은 식별자"""
        return f"{self.theme}_pt{self.font_pt}_{self.size.label}"


def parse_theme_option(raw: str) -> tuple[str, ...]:
    """쉼표로 구분한 테마 목록 검증"""
    values: list[str] = []
    for token in raw.split(","):
        value = token.strip().lower()
        if not value:
            continue
        if value not in ("dark", "light"):
            raise ValueError(f"지원하지 않는 테마입니다: {token.strip()}")
        if value not in values:
            values.append(value)
    if not values:
        raise ValueError("테마를 하나 이상 지정해야 합니다")
    return tuple(values)


def parse_font_pts(raw: str) -> tuple[int, ...]:
    """쉼표로 구분한 글꼴 크기(pt) 목록 검증"""
    values: list[int] = []
    for token in raw.split(","):
        text = token.strip()
        if not text:
            continue
        try:
            value = int(text)
        except ValueError as error:
            raise ValueError(f"글꼴 크기가 정수가 아닙니다: {text}") from error
        if not MIN_FONT_PT <= value <= MAX_FONT_PT:
            raise ValueError(f"글꼴 크기 범위를 벗어났습니다: {value}")
        if value not in values:
            values.append(value)
    if not values:
        raise ValueError("글꼴 크기를 하나 이상 지정해야 합니다")
    return tuple(values)


def parse_sizes(raw: str) -> tuple[WindowSizeSpec, ...]:
    """쉼표로 구분한 창 크기 목록(WxH 또는 maximized) 검증"""
    values: list[WindowSizeSpec] = []
    seen: set[str] = set()
    for token in raw.split(","):
        text = token.strip().lower()
        if not text:
            continue
        if text in ("max", "maximized"):
            spec = WindowSizeSpec("maximized", maximized=True)
        else:
            match = SIZE_RE.match(text)
            if match is None:
                raise ValueError(f"창 크기 형식이 잘못되었습니다: {token.strip()}")
            width, height = int(match.group(1)), int(match.group(2))
            if width < MIN_WINDOW_WIDTH or height < MIN_WINDOW_HEIGHT:
                raise ValueError(f"창 크기가 너무 작습니다: {text}")
            spec = WindowSizeSpec(f"{width}x{height}", width=width, height=height)
        if spec.label not in seen:
            seen.add(spec.label)
            values.append(spec)
    if not values:
        raise ValueError("창 크기를 하나 이상 지정해야 합니다")
    return tuple(values)


def build_condition_matrix(
    themes: tuple[str, ...],
    font_pts: tuple[int, ...],
    sizes: tuple[WindowSizeSpec, ...],
) -> list[ConditionConfig]:
    """테마, 글꼴, 창 크기 조합 조건 행렬 생성"""
    return [
        ConditionConfig(theme=theme, font_pt=font_pt, size=size)
        for theme, font_pt, size in itertools.product(themes, font_pts, sizes)
    ]


def build_parser() -> argparse.ArgumentParser:
    """CLI 인자 파서 생성"""
    parser = argparse.ArgumentParser(
        description="실제 Windows 화면에서 Video Classifier GUI의 시나리오 캡처와 UX 규칙 검사를 수행합니다.",
    )
    parser.add_argument("--out", default=None, help="캡처와 report.json/report.html을 저장할 저장소 밖 폴더")
    parser.add_argument("--scenario", default=None, help="쉼표로 구분한 시나리오 식별자(UC-01, REVIEW-MENU-13PT 등)")
    parser.add_argument(
        "--mode",
        choices=("all", "scenario", "review", "fuzz"),
        default=DEFAULT_MODE,
        help="실행 범위: all(기본), scenario, review, fuzz",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="시드 퍼징 난수 시드")
    parser.add_argument("--steps", type=int, default=DEFAULT_FUZZ_STEPS, help="시드 퍼징 단계 수")
    parser.add_argument("--theme", default=DEFAULT_THEMES, help="테마 목록(dark,light)")
    parser.add_argument("--font-pt", default=DEFAULT_FONT_PTS, help="글꼴 크기(pt) 목록")
    parser.add_argument("--size", default=DEFAULT_SIZES, help="메인 창 크기 목록(예: 900x600,1280x800,maximized)")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="합성 영상 생성에 쓸 FFmpeg 실행 파일 경로")
    return parser


def _visible_top_levels() -> list[QWidget]:
    """가시 최상위 창 목록"""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return []
    return [w for w in app.topLevelWidgets() if w.isVisible()]


def _collect_capture_roots(target: QWidget) -> list[QWidget]:
    """캡처 시점 규칙 검사 대상 루트(대상 위젯, 소속 창, 가시 최상위 창) 수집"""
    roots: list[QWidget] = []
    seen: set[int] = set()
    candidates: list[QWidget] = [target]
    owner = target.window()
    if owner is not None:
        candidates.append(owner)
    candidates.extend(_visible_top_levels())
    for widget in candidates:
        ident = id(widget)
        if ident not in seen:
            seen.add(ident)
            roots.append(widget)
    return roots


def _collect_visible_roots(window: MainWindow) -> list[QWidget]:
    """규칙 검사 대상으로 메인 창과 보이는 최상위 창, 팝업 모으기"""
    roots: list[QWidget] = [window]
    for widget in _visible_top_levels():
        if widget is not window and widget not in roots:
            roots.append(widget)
    return roots


def _visible_preview() -> VideoPreviewWindow | None:
    """보이는 내장 미리 보기 창 반환. 없으면 None"""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return None
    for widget in app.allWidgets():
        if isinstance(widget, VideoPreviewWindow) and widget.isVisible():
            return widget
    return None


def _find_visible_dialog(dialog_type: type[QWidget]) -> QWidget | None:
    """보이는 지정 대화상자 창 반환"""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return None
    for widget in app.allWidgets():
        if isinstance(widget, dialog_type) and widget.isVisible():
            return widget
    return None


def _fuzz_popup_menu(window: MainWindow, kind: str, pending: list[Finding]) -> None:
    """헤더/행 우클릭 메뉴를 열고 Esc 닫기 규칙 검사"""
    if kind == "header_menu":
        table = window.table_view
        holder: dict[str, str] = {}

        def close_menu() -> None:
            app = QApplication.instance()
            popup = app.activePopupWidget() if isinstance(app, QApplication) else None
            if isinstance(popup, QMenu):
                pending.extend(check_esc_close(popup, scenario=FUZZ_SCENARIO_ID, step="popup_header_menu"))
                if popup.isVisible():
                    popup.close()
            else:
                holder["error"] = "헤더 메뉴 없음"

        run_menu_exec(window, close_menu, lambda: table_context_menu.show_header_context_menu(table, QPoint(30, 10)))
        if "error" in holder:
            raise RuntimeError(holder["error"])
        return
    table = window.table_view
    table.selectRow(0)
    table.set_current_row(0)
    selected = table.get_selected_evaluations()
    if not selected:
        return

    def close_row_menu() -> None:
        app = QApplication.instance()
        popup = app.activePopupWidget() if isinstance(app, QApplication) else None
        if isinstance(popup, QMenu):
            pending.extend(check_esc_close(popup, scenario=FUZZ_SCENARIO_ID, step="popup_row_menu"))
            if popup.isVisible():
                popup.close()

    run_menu_exec(
        window,
        close_row_menu,
        lambda: table_context_menu.show_row_context_menu(table, QPoint(30, 30), selected[0], selected, []),
    )


def apply_fuzz_action(window: MainWindow, action: FuzzAction, pending: list[Finding]) -> None:  # noqa: C901
    """퍼징 동작 하나를 실제 위젯에 적용하고 Esc 검사 결과는 pending에 모음"""
    name = action.name
    params = action.params
    if name == "tab_switch":
        index = int(params.get("index", 0))
        candidates: list[QTabWidget | SegmentSwitch] = [
            w
            for w in QApplication.allWidgets()
            if (isinstance(w, QTabWidget) and w.isVisible() and w.count() > 0)
            or (isinstance(w, SegmentSwitch) and w.isVisible())
        ]
        candidates.sort(key=lambda w: (type(w).__name__, widget_path(w), w.objectName()))
        for widget in candidates:
            if isinstance(widget, QTabWidget):
                widget.setCurrentIndex(index % widget.count())
                break
            widget.setCurrentIndex(index % 3)
            break
    elif name == "search":
        window.filter_bar.search_edit.setText(str(params.get("query", "")))
    elif name == "clear_search":
        window.filter_bar.search_edit.clear()
    elif name == "column_preset":
        window.table_display.apply_preset(str(params.get("preset", "default")))
    elif name == "compact_toggle":
        window.table_display.set_compact(not window.filter_bar.is_compact())
    elif name == "group_collapse":
        group_model = window.table_view.group_model
        if bool(params.get("collapse", True)):
            group_model.set_group_by("folder")
            group_model.collapse_all_groups()
        else:
            group_model.expand_all_groups()
            group_model.set_group_by("")
    elif name == "sort":
        order = Qt.SortOrder.AscendingOrder if bool(params.get("ascending", True)) else Qt.SortOrder.DescendingOrder
        window.table_view.proxy_model.sort(int(params.get("column", 0)), order)
    elif name == "popup_open_esc":
        kind = str(params.get("kind", "settings"))
        if kind == "settings":
            window.open_settings()
            dialog = window.dialogs.settings_dialog
            if dialog is not None and dialog.isVisible():
                pending.extend(check_esc_close(dialog, scenario=FUZZ_SCENARIO_ID, step="popup_settings"))
        elif kind == "exceptions":
            dialog = window.dialogs.open_exception_editor([], [])
            if process_events_until(dialog.isVisible, timeout_ms=500):
                pending.extend(check_esc_close(dialog, scenario=FUZZ_SCENARIO_ID, step="popup_exceptions"))
        elif kind == "shortcut_guide":
            preview = _visible_preview()
            if preview is not None:
                button = preview.findChild(ShortcutGuideButton)
                if button is not None:
                    button.open_guide()
                    _ = process_events_until(
                        lambda: _find_visible_dialog(ShortcutGuidePopover) is not None,
                        timeout_ms=500,
                    )
                    popover = _find_visible_dialog(ShortcutGuidePopover)
                    if popover is not None:
                        pending.extend(
                            check_esc_close(popover, scenario=FUZZ_SCENARIO_ID, step="popup_shortcut_guide")
                        )
                    button.close_guide()
        elif kind == "column_filter":
            popover = window.table_view.open_column_filter_popover(0)
            if popover is not None and process_events_until(popover.isVisible, timeout_ms=500):
                pending.extend(
                    check_esc_close(popover, scenario=FUZZ_SCENARIO_ID, step="popup_column_filter")
                )
        else:
            _fuzz_popup_menu(window, kind, pending)
    elif name == "theme_switch":
        ThemeManager().set_mode(str(params.get("theme", "dark")))
    elif name == "window_resize":
        window.showNormal()
        window.resize(int(params.get("width", 900)), int(params.get("height", 600)))
    elif name == "window_maximize":
        if bool(params.get("maximize", True)):
            window.showMaximized()
        else:
            window.showNormal()
    elif name == "window_fullscreen":
        if bool(params.get("fullscreen", True)):
            window.showFullScreen()
        else:
            window.showNormal()
    elif name == "preview_compare_toggle":
        mode = str(params.get("mode", "preview"))
        preview = _visible_preview()
        if preview is None:
            table = window.table_view
            if table.group_model.rowCount() > 0:
                table.selectRow(0)
                table.set_current_row(0)
                window.menu.act_preview_selected.trigger()
                process_events_until(lambda: _visible_preview() is not None, timeout_ms=1200)
            return
        if mode == "preview":
            if preview.compare_mode:
                preview.leave_compare()
        elif mode == "compare":
            if not preview.compare_mode:
                window.frame_compare.toggle()
        else:
            window.frame_compare.toggle()
    QApplication.processEvents()
    wait_events(15)
    QApplication.processEvents()


def _run_scenarios(
    specs: list[ScenarioSpec],
    window: MainWindow,
    ctx: ScenarioContext,
    monitor: ProbeRuntimeMonitor,
    condition: ConditionConfig,
    findings: list[Finding],
    errors: list[dict[str, Any] | str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """선택한 시나리오 단계를 순서대로 실행하고 기록 반환"""
    scenario_records: list[dict[str, Any]] = []
    step_records: list[dict[str, Any]] = []
    for spec in specs:
        started = time.perf_counter()
        steps: list[dict[str, Any]] = []
        statuses: list[str] = []
        for step in spec.steps:
            ctx.current_scenario = spec.scenario_id
            ctx.current_step = step.step_id
            ctx.last_capture = ""
            step_start_idx = len(findings)
            before_top = set(QApplication.topLevelWidgets())
            baseline_modal = QApplication.activeModalWidget()
            reset_stall_excluded_ms()
            step_started = time.perf_counter()
            status = "ok"
            detail = ""
            try:
                step.handler(ctx)
            except UnsupportedScreenError as error:
                status = "unsupported"
                detail = str(error)
            except Exception as error:  # - 시나리오 한 단계 실패가 전체 실행을 멈추지 않게 기록
                status = "error"
                detail = f"{type(error).__name__}: {error}"
                errors.append(
                    {
                        "condition": condition.label,
                        "scenario": spec.scenario_id,
                        "step": step.step_id,
                        "detail": detail,
                    }
                )
            elapsed_ms = (time.perf_counter() - step_started) * 1000.0
            effective_ms = max(0.0, elapsed_ms - consume_stall_excluded_ms())
            capture = ctx.last_capture
            step_findings = collect_tree_findings(
                _collect_visible_roots(window),
                scenario=spec.scenario_id,
                step=step.step_id,
                capture=capture,
            )
            step_findings.extend(
                monitor.collecting_findings(
                    scenario=spec.scenario_id,
                    step=step.step_id,
                    capture=capture,
                )
            )
            stall = check_stall(
                effective_ms,
                scenario=spec.scenario_id,
                step=step.step_id,
                capture=capture,
            )
            if stall is not None:
                step_findings.append(stall)
            step_findings.extend(
                check_window_leaks(
                    before_top,
                    scenario=spec.scenario_id,
                    step=step.step_id,
                    capture=capture,
                )
            )
            step_findings.extend(
                check_modal_lock(
                    baseline_modal,
                    scenario=spec.scenario_id,
                    step=step.step_id,
                    capture=capture,
                )
            )
            findings.extend(step_findings)
            findings[step_start_idx:] = dedupe_findings(
                stamp_finding_condition(findings[step_start_idx:], condition.label)
            )
            statuses.append(status)
            record = {
                "condition": condition.label,
                "scenario_id": spec.scenario_id,
                "step_id": step.step_id,
                "title": step.title,
                "status": status,
                "detail": detail,
                "capture": capture,
                "duration_ms": round(elapsed_ms, 1),
                "finding_count": sum(
                    1
                    for item in findings
                    if item.condition == condition.label
                    and item.scenario == spec.scenario_id
                    and item.step == step.step_id
                ),
            }
            steps.append(record)
            step_records.append(record)
        scenario_status = "ok"
        if "error" in statuses:
            scenario_status = "error"
        elif "unsupported" in statuses:
            scenario_status = "partial"
        scenario_records.append(
            {
                "condition": condition.label,
                "scenario_id": spec.scenario_id,
                "title": spec.title,
                "kind": spec.kind,
                "status": scenario_status,
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 1),
                "steps": steps,
            }
        )
    return scenario_records, step_records


def _run_condition_fuzz(
    window: MainWindow,
    condition: ConditionConfig,
    options: argparse.Namespace,
    monitor: ProbeRuntimeMonitor,
    findings: list[Finding],
    errors: list[dict[str, Any] | str],
    out_dir: str,
) -> dict[str, Any]:
    """한 조건에서 시드 고정 퍼징을 실행하고 요약 반환"""
    pending: list[Finding] = []
    state: dict[str, Any] = {"elapsed_ms": 0.0, "previous_palette": ThemeManager().current_palette}

    def apply_action(action: FuzzAction, _step_index: int) -> None:
        pending.clear()
        reset_stall_excluded_ms()
        started = time.perf_counter()
        apply_fuzz_action(window, action, pending)
        raw_ms = (time.perf_counter() - started) * 1000.0
        state["elapsed_ms"] = max(0.0, raw_ms - consume_stall_excluded_ms())

    def collect_findings(action: FuzzAction, step_index: int) -> list[Finding]:
        step_name = f"step_{step_index}"
        out: list[Finding] = list(pending)
        pending.clear()
        capture = ""
        out.extend(
            collect_tree_findings(
                _collect_visible_roots(window),
                scenario=FUZZ_SCENARIO_ID,
                step=step_name,
                capture=capture,
            )
        )
        out.extend(
            monitor.collecting_findings(
                scenario=FUZZ_SCENARIO_ID,
                step=step_name,
                capture=capture,
            )
        )
        active_palette = ThemeManager().current_palette
        previous = state.get("previous_palette")
        out.extend(
            find_stale_theme_findings(
                active_palette,
                previous,
                _collect_visible_roots(window),
                scenario=FUZZ_SCENARIO_ID,
                step=step_name,
                capture=capture,
            )
        )
        state["previous_palette"] = active_palette
        stall = check_stall(
            float(state.get("elapsed_ms", 0.0)),
            scenario=FUZZ_SCENARIO_ID,
            step=f"{step_name}_{action.name}",
            capture=capture,
        )
        if stall is not None:
            out.append(stall)
        return stamp_finding_condition(out, condition.label)

    baseline = stamp_finding_condition(
        collect_tree_findings(
            _collect_visible_roots(window),
            scenario=FUZZ_SCENARIO_ID,
            step="baseline",
            capture="",
        ),
        condition.label,
    )
    baseline_keys = {(f.rule_id, f.widget_class, f.path, f.detail) for f in baseline}
    repro_meta = {
        "mode": str(options.mode),
        "theme": condition.theme,
        "font_pt": condition.font_pt,
        "size": condition.size.label,
    }
    outcome: FuzzOutcome = run_fuzz_plan(
        seed=int(options.seed),
        steps=int(options.steps),
        apply_action=apply_action,
        collect_findings=collect_findings,
        out_dir=out_dir,
        baseline_findings=baseline,
        condition=condition.label,
        repro_metadata=repro_meta,
    )
    for item in outcome.findings:
        restored = finding_from_dict(item)
        findings.append(restored if restored.condition else replace(restored, condition=condition.label))
    if outcome.failure_detail and not outcome.findings:
        errors.append(
            {
                "condition": condition.label,
                "scenario": FUZZ_SCENARIO_ID,
                "step": f"seed_{options.seed}",
                "detail": outcome.failure_detail,
            }
        )
    state["elapsed_ms"] = 0.0
    final_raw = collect_findings(FuzzAction("final_check", {}), outcome.executed_steps)
    final_findings = [
        item
        for item in final_raw
        if (item.rule_id, item.widget_class, item.path, item.detail) not in baseline_keys
    ]
    if final_findings:
        findings.extend(final_findings)
        blocking = [item for item in final_findings if item.severity.lower() in ("error", "critical")]
        if blocking and not outcome.failed:
            outcome.failure_detail = f"퍼징 종료 뒤 규칙 위반: {blocking[0].detail}"
            outcome.repro_path = write_repro_json(
                out_dir,
                build_repro_payload(
                    seed=int(options.seed),
                    failed_step=outcome.executed_steps,
                    failure_detail=outcome.failure_detail,
                    action_log=outcome.action_log,
                    condition=condition.label,
                    metadata=repro_meta,
                ),
            )
    return {
        "condition": condition.label,
        "seed": outcome.seed,
        "requested_steps": outcome.requested_steps,
        "executed_steps": outcome.executed_steps,
        "failed": outcome.failed,
        "failure_detail": outcome.failure_detail,
        "repro_path": os.path.basename(outcome.repro_path) if outcome.repro_path else "",
        "action_log_tail": tail_action_log(outcome.action_log),
    }


def _run_condition(
    condition: ConditionConfig,
    *,
    options: argparse.Namespace,
    specs: list[ScenarioSpec],
    out_dir: str,
    repo_root: str,
    run_fuzz: bool,
) -> dict[str, Any]:
    """한 조건의 앱 실행, 시나리오/퍼징, 규칙 검사, 정리 수행"""
    started = time.perf_counter()
    findings: list[Finding] = []
    captures: list[dict[str, Any]] = []
    errors: list[dict[str, Any] | str] = []
    scenarios: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    fuzz_summary: dict[str, Any] | None = None
    temp_dir = tempfile.TemporaryDirectory(prefix=f"ux_probe_{condition.label}_")
    root = temp_dir.name
    sandbox = None
    monitor = ProbeRuntimeMonitor()
    window: MainWindow | None = None
    try:
        if is_inside_repo(root, repo_root):
            raise RuntimeError("임시 폴더가 저장소 안으로 생성되었습니다")
        sandbox = install_probe_sandbox(root, out_dir, repo_root)
        videos_dir = os.path.join(root, "videos")
        video_result: VideoCreationResult = create_synthetic_videos(options.ffmpeg, videos_dir)
        errors.extend(video_result.errors)
        monitor.install()
        theme_manager = ThemeManager()
        theme_manager.set_mode(condition.theme)
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            raise RuntimeError("QApplication이 초기화되지 않았습니다")
        app.setFont(make_ui_font(condition.font_pt))
        window = MainWindow(initial_dir=videos_dir)
        if theme_manager.mode != condition.theme:
            theme_manager.set_mode(condition.theme)
        window.show()
        condition.size.apply(window)
        process_events_until(lambda: True, timeout_ms=0)
        wait_events(CONDITION_SETTLE_MS)
        QApplication.processEvents()
        startup_findings = collect_tree_findings(
            _collect_visible_roots(window),
            scenario="SETUP",
            step="startup",
            capture="",
        )
        startup_findings.extend(
            monitor.collecting_findings(scenario="SETUP", step="startup", capture="")
        )
        findings.extend(stamp_finding_condition(startup_findings, condition.label))

        def on_capture(target: QWidget, rel_capture: str) -> None:
            captured_findings = collect_tree_findings(
                _collect_capture_roots(target),
                scenario=ctx.current_scenario,
                step=ctx.current_step,
                capture=rel_capture,
            )
            ctx.add_findings(stamp_finding_condition(captured_findings, condition.label))

        ctx = ScenarioContext(
            window=window,
            videos_dir=videos_dir,
            out_dir=out_dir,
            findings=findings,
            captures=captures,
            capture_prefix=condition.label,
            condition=condition.label,
            on_capture=on_capture,
        )
        if options.mode != "fuzz" and specs:
            scenario_records, step_records = _run_scenarios(
                specs,
                window,
                ctx,
                monitor,
                condition,
                findings,
                errors,
            )
            scenarios.extend(scenario_records)
            steps.extend(step_records)
        if run_fuzz:
            try:
                ensure_videos_loaded(ctx)
            except UnsupportedScreenError as error:
                errors.append(
                    {
                        "condition": condition.label,
                        "scenario": FUZZ_SCENARIO_ID,
                        "step": "load_videos",
                        "detail": str(error),
                    }
                )
            fuzz_summary = _run_condition_fuzz(
                window,
                condition,
                options,
                monitor,
                findings,
                errors,
                out_dir,
            )
        window.close()
        window.deleteLater()
        window = None
        wait_events(TEARDOWN_SETTLE_MS)
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.processEvents()
        teardown_findings = monitor.collecting_findings(
            scenario="TEARDOWN",
            step="close",
            capture="",
        )
        findings.extend(stamp_finding_condition(teardown_findings, condition.label))
    except Exception as error:  # - 조건 하나의 시작/종료 실패를 리포트 오류로 남김
        errors.append(
            {
                "condition": condition.label,
                "scenario": "RUN",
                "step": "condition",
                "detail": f"{type(error).__name__}: {error}",
            }
        )
    finally:
        if window is not None:
            with contextlib.suppress(Exception):
                window.close()
                window.deleteLater()
                QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                QApplication.processEvents()
        with contextlib.suppress(Exception):
            monitor.uninstall()
        if sandbox is not None:
            sandbox.restore()
        with contextlib.suppress(Exception):
            temp_dir.cleanup()
    return {
        "metadata": {
            "theme": condition.theme,
            "font_pt": condition.font_pt,
            "size": condition.size.label,
            "duration_ms": round((time.perf_counter() - started) * 1000.0, 1),
        },
        "scenarios": scenarios,
        "steps": steps,
        "findings": findings,
        "captures": captures,
        "errors": errors,
        "fuzz": fuzz_summary,
    }


def _ensure_windows_platform() -> tuple[QApplication | None, str | None]:
    """실제 Windows GUI 플랫폼에서만 실행하도록 확인하고 QApplication 반환"""
    if platform.system() != "Windows":
        return None, "실제 Windows GUI 플랫폼에서만 실행할 수 있습니다. 현재 운영체제에서는 지원하지 않습니다."
    os.environ["QT_QPA_PLATFORM"] = "windows"
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    # - 실제 앱 시작과 같은 표준 버튼 번역을 써야 캡처 문구가 일치함
    _ = install_standard_translator(app)
    if app.platformName() != "windows":
        return None, (
            "실제 Windows GUI 플랫폼(windows)을 사용할 수 없습니다. "
            f"현재 Qt 플랫폼: {app.platformName()}"
        )
    return app, None


def exit_code(findings: list[Finding | dict[str, Any]], errors: list[dict[str, Any] | str]) -> int:
    """오류나 정보 등급보다 높은 발견이 있으면 1. 정보 등급(알려진 Qt 경고)은 보고에만 남김"""
    failed = bool(errors) or any(
        (item.severity if isinstance(item, Finding) else item.get("severity")) != SEVERITY_INFO
        for item in findings
    )
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점. 리포트를 저장하고 exit_code 기준의 종료 코드 반환"""
    parser = build_parser()
    args = parser.parse_args(argv)
    repo_root = str(REPO_ROOT)
    try:
        themes = parse_theme_option(str(args.theme))
        font_pts = parse_font_pts(str(args.font_pt))
        sizes = parse_sizes(str(args.size))
        if int(args.steps) < 0:
            raise ValueError("--steps는 0 이상이어야 합니다")
        out_dir = validate_out_dir(args.out, repo_root)
    except ValueError as error:
        print(f"인자 오류: {error}", file=sys.stderr)
        return 2
    app, platform_error = _ensure_windows_platform()
    if app is None:
        print(platform_error or "실제 Windows GUI 플랫폼을 사용할 수 없습니다.", file=sys.stderr)
        return 2
    registry = build_scenario_registry()
    scenario_mode = args.mode if args.mode in ("review", "scenario") else "all"
    selected_specs = (
        []
        if args.mode == "fuzz"
        else filter_scenarios(registry, only=args.scenario, mode=scenario_mode)
    )
    if args.scenario and args.mode != "fuzz" and not selected_specs:
        print(f"선택한 시나리오가 없습니다: {args.scenario}", file=sys.stderr)
        return 2
    conditions = build_condition_matrix(themes, font_pts, sizes)
    run_fuzz = args.mode in ("all", "fuzz")
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    started = time.perf_counter()
    all_scenarios: list[dict[str, Any]] = []
    all_steps: list[dict[str, Any]] = []
    all_findings: list[Finding | dict[str, Any]] = []
    all_captures: list[dict[str, Any]] = []
    all_errors: list[dict[str, Any] | str] = []
    condition_meta: list[dict[str, Any]] = []
    fuzz_outcomes: list[dict[str, Any]] = []
    for condition in conditions:
        result = _run_condition(
            condition,
            options=args,
            specs=selected_specs,
            out_dir=out_dir,
            repo_root=repo_root,
            run_fuzz=run_fuzz,
        )
        condition_meta.append(result["metadata"])
        all_scenarios.extend(result["scenarios"])
        all_steps.extend(result["steps"])
        all_findings.extend(result["findings"])
        all_captures.extend(result["captures"])
        all_errors.extend(result["errors"])
        if result["fuzz"] is not None:
            fuzz_outcomes.append(result["fuzz"])
    total_ms = round((time.perf_counter() - started) * 1000.0, 1)
    metadata: dict[str, Any] = {
        "seed": int(args.seed),
        "platform": app.platformName(),
        "theme": ",".join(themes),
        "font_pt": ",".join(str(value) for value in font_pts),
        "size": ",".join(size.label for size in sizes),
        "duration_ms": total_ms,
        "started_at": started_at,
        "mode": args.mode,
        "scenario_filter": args.scenario or "",
        "steps": int(args.steps),
        "conditions": condition_meta,
    }
    fuzz_payload: dict[str, Any] | None = None
    if run_fuzz:
        fuzz_payload = {
            "seed": int(args.seed),
            "requested_steps": int(args.steps),
            "outcomes": fuzz_outcomes,
        }
    payload = build_report_payload(
        metadata=metadata,
        scenarios=all_scenarios,
        steps=all_steps,
        findings=all_findings,
        captures=all_captures,
        errors=all_errors,
        fuzz=fuzz_payload,
    )
    json_path, html_path = write_reports(out_dir, payload)
    print(f"리포트 저장: {json_path}")
    print(f"요약 HTML: {html_path}")
    print(
        f"시나리오 {len(all_scenarios)}건, 캡처 {len(all_captures)}건, "
        f"발견 {len(all_findings)}건, 오류 {len(all_errors)}건"
    )
    return exit_code(all_findings, all_errors)


if __name__ == "__main__":
    raise SystemExit(main())

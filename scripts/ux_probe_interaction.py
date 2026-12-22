"""실화면 UX 자동 탐색 상호작용 규칙 오라클: Esc 닫기/창 누수(R4)와 멈춤/런타임 오류(R5)

- 키 입력은 가능하면 창 핸들(windowHandle)로 보내고, 대기에는 유한 시간 제한을 둠
- Qt 메시지와 처리되지 않은 예외를 수집해 단계별 Finding으로 변환
"""

from __future__ import annotations

import re
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QMessageLogContext, QObject, Qt, QtMsgType, qInstallMessageHandler
from PyQt6.QtOpenGL import QOpenGLVersionFunctionsFactory, QOpenGLVersionProfile
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMenu, QPushButton, QScrollArea, QToolButton, QWidget
from scripts.ux_probe_rules import (
    RULE_ESC_CLOSE,
    RULE_RUNTIME_STALL,
    SEVERITY_ERROR,
    SEVERITY_INFO,
    SEVERITY_WARNING,
    Finding,
    wait_events,
    widget_fields,
)

from src.gui.constants import call_later
from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.diagnostics_card import CREATE_REPORT_ACCESSIBLE_NAME

STALL_THRESHOLD_MS: int = 500
ESC_CLOSE_TIMEOUT_MS: int = 1000
WINDOW_ACTIVATE_TIMEOUT_MS: int = 500
EVENT_STEP_MS: int = 10
LEAK_PERSISTENT_WINDOW_CLASSES: frozenset[str] = frozenset(
    {
        "MainWindow",
        "SettingsDialog",
        "LogDialog",
        "HelpDialog",
        "ExceptionRulesDialog",
        "EncodeProgressWindow",
        "DataCleanupDialog",
        "VideoPreviewWindow",
    }
)
LEAK_QT_INTERNAL_CLASSES: frozenset[str] = frozenset(
    {
        "QTipLabel",
        "QComboBoxPrivateContainer",
    }
)
LEAK_ALLOWED_HIDDEN_OVERLAY_CLASSES: frozenset[str] = frozenset(
    {
        "PreviewToast",
        "PreviewInfoOverlay",
        "CropOverlay",
        "CropEditHud",
        "ColumnFilterPopover",
        "ShortcutGuidePopover",
        "PreviewSettingsPopup",
        "AnalyzeModePopup",
    }
)
# - 배치하지 않고 값만 담으려고 부모 없이 만드는 위젯(목표 비트레이트 저장 스핀). 숨은 상태만 허용
LEAK_ALLOWED_HIDDEN_VALUE_HOLDER_CLASSES: frozenset[str] = frozenset({"CustomIntegerSpinBox"})
OPENGL_ERROR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"gl_invalid", re.IGNORECASE),
    re.compile(r"glgeterror", re.IGNORECASE),
    re.compile(r"opengl.*(?:error|invalid|fail)", re.IGNORECASE),
    re.compile(r"shader.*(?:error|fail)", re.IGNORECASE),
)
# - src/gui/__init__.py가 Windows 소프트웨어 디코딩을 위해 QT_FFMPEG_DECODING_HW_DEVICE_TYPES=none을
#   설정할 때 Qt FFmpeg 백엔드가 매번 출력하는 무해 경고만 제외
IGNORED_QT_WARNING_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r'Unknown hw device type\s+"none"', re.IGNORECASE),
)
# - 원인을 확인한 경고는 지우지 않고 정보 등급으로 남겨 종료 코드와 퍼징 중단에서만 뺌
KNOWN_QT_WARNING_PATTERNS: tuple[re.Pattern[str], ...] = (
    # - 검사 도구의 QTest 대기가 요청한 정밀 타이머를 Windows가 거절할 때의 대체 경고
    re.compile(r"registerTimer: Failed to create a precise timer"),
    # - 재생기 해제 때 Qt 멀티미디어 FFmpeg 백엔드 내부에서 출력
    re.compile(r"wildcard call disconnects from destroyed signal of QFFmpeg::"),
    # - 전체화면 1px 테두리를 위해 미리 보기 네이티브 창을 다시 만든 뒤 첫 표시에서 1회 출력
    re.compile(r"QWindowsGLContext::swapBuffers: Cannot find window"),
)
_GEOMETRY_ROUNDING_RE = re.compile(
    r"Unable to set geometry (\d+)x(\d+)\+.*?Resulting geometry: (\d+)x(\d+)\+"
)
GEOMETRY_ROUNDING_TOLERANCE_PX: int = 1
_qt_key_click: Callable[..., None] = cast("Callable[..., None]", QTest.keyClick)


def process_events_until(
    predicate: Callable[[], bool],
    *,
    timeout_ms: int = ESC_CLOSE_TIMEOUT_MS,
    step_ms: int = EVENT_STEP_MS,
) -> bool:
    """조건이 참이 될 때까지 이벤트 루프를 돌리며 기다림"""
    waited = 0
    while True:
        QApplication.processEvents()
        if predicate():
            return True
        if waited >= timeout_ms:
            return False
        wait_events(step_ms)
        waited += step_ms


def send_key_to_window(
    widget: QWidget,
    key: Qt.Key,
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    """가능하면 windowHandle()로 실제 키 입력을 보내고 없으면 위젯으로 보냄"""
    window = widget.window()
    if window is None:
        window = widget
    if (
        window.isVisible()
        and not isinstance(window, QMenu)
        and window.windowType() != Qt.WindowType.Popup
        and not (window.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        and QApplication.activeWindow() is not window
    ):
        window.activateWindow()
        # - Windows의 창 활성화는 비동기라, 기다리지 않으면 키가 앞서 활성이던 창으로 감
        _ = process_events_until(lambda: QApplication.activeWindow() is window, timeout_ms=WINDOW_ACTIVATE_TIMEOUT_MS)
    handle = window.windowHandle()
    if handle is not None:
        _qt_key_click(handle, key, modifier)
        return
    _qt_key_click(window, key, modifier)


def reveal_diagnostics_card(dialog: QWidget) -> None:
    """접힌 고급 설정을 펼치고 스크롤해 진단 카드를 화면에 드러냄, 없으면 LookupError"""
    buttons = dialog.findChildren(QPushButton)
    button = next((item for item in buttons if item.accessibleName() == CREATE_REPORT_ACCESSIBLE_NAME), None)
    if button is None:
        raise LookupError("진단 보고서 버튼을 찾지 못했습니다")
    area: QScrollArea | None = None
    ancestor = button.parentWidget()
    while ancestor is not None:
        if isinstance(ancestor, CollapsibleSection):
            ancestor.set_expanded(True)
        elif isinstance(ancestor, QScrollArea):
            area = ancestor
        ancestor = ancestor.parentWidget()
    QApplication.processEvents()
    if area is not None:
        area.ensureWidgetVisible(button)


def send_escape(widget: QWidget) -> None:
    """Esc 키를 창 핸들 경로로 전송"""
    send_key_to_window(widget, Qt.Key.Key_Escape)


def run_menu_exec(owner: QObject, handle: Callable[[], None], opener: Callable[[], None]) -> None:
    """exec()로 열리는 메뉴를 열고 열린 동안 handle을 실행

    - handle 안의 중첩 processEvents가 메뉴 종료의 루프 중단 신호를 소비하면 exec()가 다음 타이머까지
      돌아오지 않아 멈춤으로 잘못 측정되므로, handle 뒤에 이벤트를 하나 더 넣어 루프를 깨움
    """

    def run() -> None:
        try:
            handle()
        finally:
            call_later(owner, 0, lambda: None)

    call_later(owner, 0, run)
    opener()


def check_esc_close(
    widget: QWidget,
    *,
    timeout_ms: int = ESC_CLOSE_TIMEOUT_MS,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> list[Finding]:
    """R4: 팝업/대화상자에 Esc를 보낸 뒤 닫히지 않거나 모달 잠금이 남는지 검사"""
    findings: list[Finding] = []
    if sip.isdeleted(widget):
        return findings
    if not widget.isVisible():
        return findings
    app = QApplication.instance()
    send_escape(widget)
    closed = process_events_until(
        lambda: sip.isdeleted(widget) or not widget.isVisible(),
        timeout_ms=timeout_ms,
    )
    if not closed:
        findings.append(
            Finding(
                rule_id=RULE_ESC_CLOSE,
                severity=SEVERITY_ERROR,
                detail="Esc 키를 보냈는데 창이 닫히지 않았습니다",
                scenario=scenario,
                step=step,
                capture=capture,
                **widget_fields(widget),
            )
        )
    if isinstance(app, QApplication):
        active_modal = app.activeModalWidget()
        if (
            active_modal is not None
            and not sip.isdeleted(active_modal)
            and (active_modal is widget or (widget.isWindow() and active_modal.window() is widget))
        ):
            findings.append(
                Finding(
                    rule_id=RULE_ESC_CLOSE,
                    severity=SEVERITY_ERROR,
                    detail="Esc 처리 뒤에도 모달 잠금이 남아 있습니다",
                    scenario=scenario,
                    step=step,
                    capture=capture,
                    **widget_fields(active_modal),
                )
            )
    return findings


def _qt_class_name(widget: QWidget) -> str:
    """PyQt가 공개하지 않는 Qt 내부 클래스까지 구분하는 메타 객체 클래스 이름"""
    meta = widget.metaObject()
    name = meta.className() if meta is not None else None
    return name or type(widget).__name__


def _is_button_menu(widget: QWidget, parent: object) -> bool:
    """버튼이 setMenu로 계속 보유하는 드롭다운 메뉴인지 판별"""
    return isinstance(widget, QMenu) and isinstance(parent, (QPushButton, QToolButton)) and parent.menu() is widget


def check_window_leaks(
    before: set[QWidget],
    *,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> list[Finding]:
    """R4: 조작 전후 새로 생긴 닫히지 않은 창이나 부모 없는 고아 최상위 창 탐지"""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return []
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()
    findings: list[Finding] = []
    for widget in app.topLevelWidgets():
        if sip.isdeleted(widget) or widget in before:
            continue
        cls_name = type(widget).__name__
        if cls_name in LEAK_PERSISTENT_WINDOW_CLASSES or _qt_class_name(widget) in LEAK_QT_INTERNAL_CLASSES:
            continue
        visible = widget.isVisible()
        parent = widget.parent()
        has_live_parent = parent is not None and not sip.isdeleted(parent)
        # - 살아 있는 부모 창에 수명이 묶인 알려진 상주 오버레이만 숨은 상태에서 허용
        if not visible and has_live_parent and cls_name in LEAK_ALLOWED_HIDDEN_OVERLAY_CLASSES:
            continue
        if not visible and (
            _is_button_menu(widget, parent)
            or (not has_live_parent and cls_name in LEAK_ALLOWED_HIDDEN_VALUE_HOLDER_CLASSES)
        ):
            continue
        # - 열려 있는 상주 창이 소유한 가시 오버레이(정보 표시, 토스트 등)는 정상 소속 창
        if (
            visible
            and has_live_parent
            and isinstance(parent, QWidget)
            and bool(
                widget.windowFlags()
                & (Qt.WindowType.Tool | Qt.WindowType.Popup | Qt.WindowType.ToolTip)
            )
            and not bool(widget.windowFlags() & Qt.WindowType.Dialog)
        ):
            owner = parent.window()
            if (
                owner is not None
                and not sip.isdeleted(owner)
                and owner.isVisible()
                and type(owner).__name__ in LEAK_PERSISTENT_WINDOW_CLASSES
            ):
                continue
        findings.append(
            Finding(
                rule_id=RULE_ESC_CLOSE,
                severity=SEVERITY_ERROR if visible else SEVERITY_WARNING,
                detail="닫힌 뒤 고아 최상위 창이 남아 있습니다" if not visible else "닫히지 않은 최상위 창이 남아 있습니다",
                scenario=scenario,
                step=step,
                capture=capture,
                **widget_fields(widget),
            )
        )
    return findings


def check_modal_lock(
    baseline_modal: QWidget | None,
    *,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> list[Finding]:
    """R4: 작업 뒤 예상하지 않은 활성 모달 위젯이 남았는지 검사"""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return []
    active = app.activeModalWidget()
    if active is None or sip.isdeleted(active) or active is baseline_modal:
        return []
    return [
        Finding(
            rule_id=RULE_ESC_CLOSE,
            severity=SEVERITY_ERROR,
            detail="닫힘 뒤에도 모달 잠금이 남아 있습니다",
            scenario=scenario,
            step=step,
            capture=capture,
            **widget_fields(active),
        )
    ]


def check_stall(
    elapsed_ms: float,
    *,
    threshold_ms: int = STALL_THRESHOLD_MS,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> Finding | None:
    """R5: 단일 조작 응답 시간이 임계값을 넘으면 Finding 반환"""
    if elapsed_ms <= threshold_ms:
        return None
    return Finding(
        rule_id=RULE_RUNTIME_STALL,
        severity=SEVERITY_WARNING,
        detail=f"조작 응답이 {elapsed_ms:.0f}ms로 기준 {threshold_ms}ms를 넘습니다",
        scenario=scenario,
        step=step,
        capture=capture,
    )


@dataclass(frozen=True)
class QtMessageRecord:
    """Qt 메시지 핸들러가 기록한 경고/치명 메시지"""

    severity: str
    text: str


@dataclass(frozen=True)
class ExceptionRecord:
    """처리되지 않은 파이썬 예외 기록"""

    severity: str
    text: str


def is_known_qt_warning(message: str) -> bool:
    """원인을 확인해 앱 결함으로 보지 않는 Qt 경고인지 판별"""
    if any(pattern.search(message) for pattern in KNOWN_QT_WARNING_PATTERNS):
        return True
    # - 최대화 창 크기를 Windows가 배율 반올림으로 1px 다르게 맞춘 경우만 허용
    match = _GEOMETRY_ROUNDING_RE.search(message)
    if match is None:
        return False
    width, height, result_width, result_height = (int(value) for value in match.groups())
    return (
        abs(width - result_width) <= GEOMETRY_ROUNDING_TOLERANCE_PX
        and abs(height - result_height) <= GEOMETRY_ROUNDING_TOLERANCE_PX
    )


def check_gl_release(canvas: Any, *, scenario: str = "", step: str = "") -> list[Finding]:
    """R5: 비교 캔버스의 텍스처 해제(glDeleteTextures)와 재초기화를 실제 컨텍스트에서 실행해 검사

    - 창을 닫았다 다시 여는 것만으로는 컨텍스트가 유지되어 해제 경로가 실행되지 않으므로 직접 실행
    """

    def finding(detail: str, severity: str) -> list[Finding]:
        return [
            Finding(rule_id=RULE_RUNTIME_STALL, severity=severity, detail=detail, scenario=scenario, step=step)
        ]

    context = canvas.context() if canvas.isValid() else None
    if context is None:
        return finding("OpenGL 컨텍스트가 없어 텍스처 해제를 검사하지 못했습니다", SEVERITY_WARNING)
    profile = QOpenGLVersionProfile()
    profile.setVersion(2, 0)
    canvas.makeCurrent()
    gl: Any = QOpenGLVersionFunctionsFactory.get(profile, context)
    if gl is None or not gl.initializeOpenGLFunctions():
        canvas.doneCurrent()
        return finding("OpenGL 함수를 얻지 못해 텍스처 해제를 검사하지 못했습니다", SEVERITY_WARNING)
    _ = gl.glGetError()
    canvas._cleanup_gl()
    canvas.makeCurrent()
    released_error = int(gl.glGetError())
    canvas.initializeGL()
    restored_error = int(gl.glGetError())
    canvas.doneCurrent()
    canvas.update()
    QApplication.processEvents()
    if released_error or restored_error:
        return finding(
            f"OpenGL 오류: 텍스처 해제 {released_error}, 재초기화 {restored_error}", SEVERITY_ERROR
        )
    return []


def classify_qt_message(message: str) -> str | None:
    """메시지가 OpenGL 오류인지 구분. 오류가 아니면 None"""
    for pattern in OPENGL_ERROR_PATTERNS:
        if pattern.search(message):
            return "OpenGL 오류"
    return None


class ProbeRuntimeMonitor:
    """R5: Qt 경고/치명 메시지, OpenGL 오류, 처리되지 않은 예외를 수집"""

    def __init__(self) -> None:
        self.messages: list[QtMessageRecord] = []
        self.exceptions: list[ExceptionRecord] = []
        self._previous_handler: Callable[[QtMsgType, QMessageLogContext, str | None], None] | None = None
        self._previous_hook: Any = None
        self._installed: bool = False

    def install(self) -> None:
        """Qt 메시지 핸들러와 sys.excepthook 설치"""
        if self._installed:
            return
        self._previous_handler = qInstallMessageHandler(self._handle_message)
        self._previous_hook = sys.excepthook
        sys.excepthook = self._handle_exception
        self._installed = True

    def uninstall(self) -> None:
        """원래 핸들러와 예외 훅 복원"""
        if not self._installed:
            return
        qInstallMessageHandler(self._previous_handler)
        if self._previous_hook is not None:
            sys.excepthook = self._previous_hook
        self._installed = False

    def _handle_message(
        self,
        mode: QtMsgType,
        _context: QMessageLogContext,
        message: str | None,
    ) -> None:
        self.record_message(mode, message or "")

    def _handle_exception(
        self,
        exc_type: type[BaseException],
        exc: BaseException,
        tb: Any,
    ) -> None:
        self.record_exception(exc_type, exc, tb)

    def record_message(self, mode: QtMsgType, message: str) -> None:
        """Qt 메시지 종류에서 경고/치명/OpenGL 오류를 기록"""
        if mode == QtMsgType.QtWarningMsg:
            if any(pattern.search(message) for pattern in IGNORED_QT_WARNING_PATTERNS):
                return
            severity = "warning"
        elif mode in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            severity = "critical"
        else:
            return
        if classify_qt_message(message) is not None and severity == "warning":
            severity = "error"
        if severity == "warning" and is_known_qt_warning(message):
            severity = "info"
        self.messages.append(QtMessageRecord(severity=severity, text=message[:500]))

    def record_exception(
        self,
        exc_type: type[BaseException],
        exc: BaseException | None,
        tb: Any,
    ) -> None:
        """처리되지 않은 파이썬 예외를 텍스트로 기록"""
        formatted = "".join(traceback.format_exception(exc_type, exc, tb))
        self.exceptions.append(ExceptionRecord(severity="error", text=formatted[:2000]))

    def collecting_findings(
        self,
        *,
        scenario: str = "",
        step: str = "",
        capture: str = "",
    ) -> list[Finding]:
        """지금까지 쌓인 런타임 기록을 Finding 목록으로 만들고 비움"""
        findings: list[Finding] = []
        for record in self.messages:
            gl_detail = classify_qt_message(record.text)
            detail = f"{gl_detail}: {record.text}" if gl_detail is not None else f"Qt 경고: {record.text}"
            level = SEVERITY_ERROR if record.severity in ("critical", "error") else SEVERITY_WARNING
            if record.severity == "critical":
                detail = f"Qt 치명: {record.text}"
            elif record.severity == "info":
                level = SEVERITY_INFO
                detail = f"알려진 Qt 경고: {record.text}"
            findings.append(
                Finding(
                    rule_id=RULE_RUNTIME_STALL,
                    severity=level,
                    detail=detail,
                    scenario=scenario,
                    step=step,
                    capture=capture,
                )
            )
        for record in self.exceptions:
            findings.append(
                Finding(
                    rule_id=RULE_RUNTIME_STALL,
                    severity=SEVERITY_ERROR,
                    detail=f"처리되지 않은 예외: {record.text}",
                    scenario=scenario,
                    step=step,
                    capture=capture,
                )
            )
        self.messages.clear()
        self.exceptions.clear()
        return findings

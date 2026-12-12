"""GUI 프로세스에서 진단 런타임과 Qt 메시지 핸들러, 종료 처리를 잇는 어댑터

- Qt에 의존하는 부분만 이 모듈에 두고, 파일과 표식 처리는 core의 진단 모듈에 맡김
- Qt 메시지 핸들러는 진단 로거로 보낸 뒤 기존 핸들러(기본 stderr)로 그대로 넘겨 출력을 잃지 않음
- 화면 멈춤 감시의 하트비트 타이머는 QApplication이 생기기 전에 만들면 영영 울리지 않으므로
  앱이 준비된 뒤 `start_stall_watchdog_when_ready`로 켬
"""

from __future__ import annotations

import atexit
import contextlib
import os
import subprocess
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QCoreApplication, QTimer, QtMsgType, qInstallMessageHandler

from src.core.diagnostics.breadcrumbs import BreadcrumbTrail
from src.core.diagnostics.hooks import build_qt_message_context, log_qt_message
from src.core.diagnostics.runtime import (
    DiagnosticsRuntime,
    record_breadcrumb,
    shutdown_diagnostics,
    start_diagnostics,
)
from src.core.diagnostics.watchdog import MainThreadWatchdog, StallDetector

WATCHDOG_HEARTBEAT_MS: int = 100
# - 외부 도구(`scripts/stall_native_dump.py`)가 화면 스레드 멈춤을 감지하도록 하트비트마다 이 파일의 수정 시각을 갱신함
BEAT_FILE_ENV: str = "VIDEO_SCRIPTS_STALL_BEAT_FILE"

QT_MSG_LEVELS: dict[QtMsgType, int] = {
    QtMsgType.QtDebugMsg: 0,
    QtMsgType.QtInfoMsg: 1,
    QtMsgType.QtWarningMsg: 2,
    QtMsgType.QtCriticalMsg: 3,
    QtMsgType.QtFatalMsg: 4,
}

_runtime: DiagnosticsRuntime | None = None
_beat_file: str | None = None
_previous_handler: Callable[..., Any] | None = None
_handler_installed: bool = False
_watchdog: MainThreadWatchdog | None = None
_heartbeat: QTimer | None = None
_developer_mode: bool = False
# - atexit 등록 상태: 중복 등록을 막고 stop이 스스로 해제할 수 있게 함
_atexit_registered: bool = False


def start_gui_diagnostics(
    *,
    developer_mode: bool = False,
    encode_trace_keep: bool = False,
) -> DiagnosticsRuntime:
    """진단 런타임을 시작하고 Qt 메시지 핸들러와 종료 훅을 설치

    - 이미 시작한 경우 같은 런타임을 돌려줘 재진입해도 표식을 덮어쓰지 않음
    - 개발자 모드 여부는 기억만 하고, 멈춤 감시는 앱이 준비된 뒤 따로 켬
      (QApplication 전에 만든 QTimer는 한 번도 울리지 않아 첫 멈춤을 잘못 보고함)
    - 정상 종료 처리는 atexit에 맡겨, Qt 창 정리 중 발생하는 네이티브 크래시도
      faulthandler가 여전히 켜진 상태로 잡히게 함
    """
    global _runtime, _developer_mode, _atexit_registered
    if _runtime is not None:
        return _runtime
    _developer_mode = developer_mode
    _runtime = start_diagnostics(developer_mode=developer_mode, encode_trace_keep=encode_trace_keep)
    install_qt_message_handler()
    if not _atexit_registered:
        atexit.register(stop_gui_diagnostics)
        _atexit_registered = True
    return _runtime


def start_stall_watchdog_when_ready(heartbeat_ms: int = WATCHDOG_HEARTBEAT_MS) -> MainThreadWatchdog | None:
    """개발자 모드이고 QApplication이 있으면 멈춤 감시를 켜고, 아니면 None

    - 앱 시작 경로에서 QApplication을 만든 직후 부름
    """
    if not _developer_mode or QCoreApplication.instance() is None:
        return None
    return start_stall_watchdog(heartbeat_ms)


def start_stall_watchdog(heartbeat_ms: int = WATCHDOG_HEARTBEAT_MS) -> MainThreadWatchdog:
    """메인 스레드 하트비트 타이머와 감시 스레드를 시작. 이미 있으면 그대로 씀

    - QTimer는 메인 스레드에서 돌고, 감시 스레드는 Qt에 접근하지 않음
    - 감시기는 첫 하트비트 전에는 시간을 세지 않으므로 타이머를 걸고 바로 한 번 울림
    """
    global _watchdog, _heartbeat, _beat_file
    _beat_file = os.environ.get(BEAT_FILE_ENV) or None
    if _watchdog is None:
        _watchdog = MainThreadWatchdog(StallDetector())
        _watchdog.start()
    if _heartbeat is None:
        timer = QTimer()
        timer.setInterval(max(1, heartbeat_ms))
        timer.timeout.connect(beat_main_thread)
        timer.start()
        _heartbeat = timer
        beat_main_thread()
    return _watchdog


def _touch_beat_file(path: str) -> None:
    """외부 도구용 하트비트 파일의 수정 시각을 지금으로 갱신. 없으면 만들고, 실패는 진단을 막지 않도록 무시"""
    with contextlib.suppress(OSError):
        if os.path.exists(path):
            os.utime(path)
        else:
            open(path, "ab").close()


def beat_main_thread() -> None:
    """메인 스레드가 살아 있음을 감시자에게 알림(감시자가 없으면 무시)"""
    if _watchdog is not None:
        _watchdog.beat()
        if _beat_file is not None:
            _touch_beat_file(_beat_file)


def running_developer_mode() -> bool:
    """이번 실행을 시작할 때 정한 개발자 모드 여부 반환"""
    return _developer_mode


def stop_stall_watchdog() -> None:
    """하트비트 타이머와 감시 스레드를 정리. 두 번 호출해도 안전

    - QApplication이 먼저 사라지면 파이썬만 들고 있던 QTimer의 C++ 객체도 함께 지워지므로
      stop, deleteLater가 RuntimeError를 낼 수 있음. 종료 처리는 표식 기록까지 이어져야 하므로 무시
    """
    global _watchdog, _heartbeat, _beat_file
    _beat_file = None
    heartbeat, _heartbeat = _heartbeat, None
    if heartbeat is not None:
        with contextlib.suppress(RuntimeError):
            heartbeat.stop()
            heartbeat.deleteLater()
    watchdog, _watchdog = _watchdog, None
    if watchdog is not None:
        watchdog.stop()


def current_runtime() -> DiagnosticsRuntime | None:
    """시작한 진단 런타임 반환. 시작 전이면 None"""
    return _runtime


def current_trail() -> BreadcrumbTrail | None:
    """사용자 동작 기록기 반환. 시작 전이면 None"""
    return _runtime.trail if _runtime is not None else None


def note_event(category: str, message: str) -> None:
    """사용자 동작 한 건을 기록(진단 미시작 시 무시)"""
    record_breadcrumb(_runtime, category, message)


def install_qt_message_handler() -> None:
    """Qt 메시지를 진단 로거로 보내는 핸들러를 설치하고 이전 핸들러를 보관

    - 이전 핸들러는 처음 설치할 때만 보관해, 재설치가 자기 자신으로의 체인을 만들지 않게 함
    """
    global _previous_handler, _handler_installed
    if _handler_installed:
        return
    _previous_handler = qInstallMessageHandler(handle_qt_message)
    _handler_installed = True


def handle_qt_message(mode: QtMsgType, context: Any, message: str | None) -> None:
    """Qt 메시지를 레벨 매핑해 로깅에 남기고, 이전 핸들러로도 전달"""
    text = message or ""
    level = QT_MSG_LEVELS.get(mode, 2)
    file_name = getattr(context, "file", None)
    function = getattr(context, "function", None)
    category = getattr(context, "category", "")
    detail = build_qt_message_context(file_name, getattr(context, "line", 0), function, category)
    log_qt_message(level, text, detail)
    if _previous_handler is not None:
        _previous_handler(mode, context, text)


def stop_gui_diagnostics() -> None:
    """정상 종료 표식을 남기고 진단 자원을 닫음. 두 번 호출해도 안전

    - atexit 등록도 함께 해제해, 테스트나 재시작 뒤 남은 훅이 다시 실행되지 않게 함
    """
    global _runtime, _developer_mode, _atexit_registered
    if _atexit_registered:
        atexit.unregister(stop_gui_diagnostics)
        _atexit_registered = False
    stop_stall_watchdog()
    runtime, _runtime = _runtime, None
    _developer_mode = False
    shutdown_diagnostics(runtime)


def open_folder(path: str) -> bool:
    """탐색기에서 진단 폴더를 열고 성공 여부 반환

    - Windows는 os.startfile로 탐색기를, 그 밖의 플랫폼은 xdg-open을 씀
    """
    if not os.path.isdir(path):
        return False
    try:
        _open_path(path)
    except OSError:
        return False
    return True


def _open_path(path: str) -> None:
    """플랫폼 기본 프로그램으로 폴더를 엶. 실패는 OSError로 전달"""
    starter = getattr(os, "startfile", None)
    if starter is not None:
        starter(path)
        return
    subprocess.Popen(["xdg-open", path])


def diagnostics_folder() -> str:
    """진단 로그 폴더 경로 반환. 시작 전이면 데이터 폴더 아래 기본 경로"""
    if _runtime is not None:
        return _runtime.directory
    from src.core.diagnostics.paths import diagnostics_dir

    return diagnostics_dir()


def open_crash_report_folder(report_directory: str) -> bool:
    """사고 보고서 폴더를 열고 실패하면 진단 폴더로 대체"""
    return open_folder(report_directory) or open_folder(diagnostics_folder())


def open_diagnostics_folder() -> None:
    """진단 로그 폴더를 열고 결과는 무시"""
    open_folder(diagnostics_folder())


def create_diagnostic_report() -> str:
    """지금까지의 로그를 진단 보고서 zip으로 묶고 만든 zip 경로 반환

    - 만들지 못하면 빈 문자열을 돌려주고 예외를 내보내지 않음
    """
    from src.core.diagnostics.dev_report import create_diagnostic_report as build_report

    target = diagnostics_folder()
    try:
        report = build_report(target)
    except OSError:
        return ""
    return report.archive

"""GUI 테스트 공용 격리, 창 검증 헬퍼"""

import contextlib
import functools
import os
import sys
import unittest
import weakref
from collections.abc import Callable, Generator, Mapping
from typing import Any, cast
from unittest.mock import patch

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent, QIODevice, Qt, QUrl
from PyQt6.QtGui import QAction, QGuiApplication
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMainWindow, QMenu, QMenuBar, QPushButton, QWidget

from src.core.encode.ffmpeg_capability import probe_ffmpeg_capability
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.core.settings.ui_state import UiState
from src.gui.menus.menu_callbacks import MenuBarCallbacks
from src.gui.preview.preview_bindings import PlaybackEnvironment, WindowPresentation
from src.gui.preview.preview_controller import PreviewPositionMemory
from src.gui.preview.video_preview_window import VideoPreviewWindow
from src.gui.settings.execution_ffmpeg_probe import run_probe_thread_now
from src.gui.widgets.filter_bar_chips import FilterBarCountBadge

# - 합성 누름 이벤트로 올라간 수식키 상태를 되돌리려고 떼기 이벤트를 보내는 키 목록
MODIFIER_KEYS: tuple[Qt.Key, ...] = (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta)
# - PyQt6 스텁이 QTest.keyRelease를 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_key_release: Callable[..., None] = QTest.keyRelease
_qt_wait: Callable[[int], None] = cast("Callable[[int], None]", QTest.qWait)
# - 창을 만들 때마다 FFmpeg를 하위 프로세스로 세 번 실행하는 비용을 프로세스 안에서 경로별 한 번으로 줄임
_PROBE_TARGET: str = "src.gui.controllers.encode_start_planner.probe_ffmpeg_capability"
# - 테스트가 창을 띄울 때마다 배경 스레드를 띄우고 결과를 기다리지 않도록 같은 흐름에서 확인을 끝냄
_SETTINGS_PROBE_SPAWN_TARGET: str = "src.gui.settings.execution_sections.start_probe_thread"
_cached_probe = functools.lru_cache(maxsize=None)(probe_ffmpeg_capability)

# - 창을 지울 때 자식 창이 최상위로 바뀌는 경우가 있어 몇 회 더 훑어 정리함
# - 미리 보기 창은 소유자 위젯이 지워질 때 `PreviewOwnerTracker`가 부모를 풀어 최상위로 남으므로
#   한 회차로 끝내면 삭제 대상 집합에 없던 창이 그대로 남음
_DISPOSE_ROUNDS: int = 3

# - 재생기 클래스의 원본 소스 지정/조회 구현. PyQt6 내장 메서드를 클래스에 그대로 되돌리면 인스턴스 호출이
#   바인딩되지 않으므로 원본은 이 이름으로만 보관하고, 복원할 때는 아래 파이썬 래퍼를 설치한다
_ORIGINAL_SET_SOURCE: Callable[..., None] = cast("Any", QMediaPlayer).setSource
_ORIGINAL_SET_SOURCE_DEVICE: Callable[..., None] = cast("Any", QMediaPlayer).setSourceDevice
_ORIGINAL_SOURCE: Callable[..., QUrl] = cast("Any", QMediaPlayer).source
# - 가드 중 재생기별로 기록만 한 소스. 재생기 파괴 시 항목이 함께 사라지도록 약한 참조를 씀
_recorded_sources: weakref.WeakKeyDictionary[QMediaPlayer, QUrl] = weakref.WeakKeyDictionary()


def _record_source(player: QMediaPlayer, source: QUrl) -> None:
    """가드 중 소스를 기록하거나, 빈 소스면 기록을 지우고 실제 재생기에 반영"""
    if source.isEmpty():
        _recorded_sources.pop(player, None)
        _ORIGINAL_SET_SOURCE(player, source)
        return
    _recorded_sources[player] = source


def _real_set_source(player: QMediaPlayer, source: QUrl) -> None:
    """복원 상태에서 쓰는 setSource. 내장 메서드를 인스턴스 인자와 함께 직접 호출"""
    _ORIGINAL_SET_SOURCE(player, source)


def _real_set_source_device(player: QMediaPlayer, device: QIODevice | None, source: QUrl | None = None) -> None:
    """복원 상태에서 쓰는 setSourceDevice. 내장 메서드를 인스턴스 인자와 함께 직접 호출"""
    _ORIGINAL_SET_SOURCE_DEVICE(player, device, source or QUrl())


def _real_source(player: QMediaPlayer) -> QUrl:
    """복원 상태에서 쓰는 source. 내장 메서드를 인스턴스 인자와 함께 직접 호출"""
    return _ORIGINAL_SOURCE(player)


def _guarded_set_source(player: QMediaPlayer, source: QUrl) -> None:
    """실제 백엔드로 넘기지 않고 소스만 기록하는 setSource 대체 구현"""
    _record_source(player, source)


def _guarded_set_source_device(player: QMediaPlayer, device: QIODevice | None, source: QUrl | None = None) -> None:
    """실제 백엔드로 넘기지 않고 소스만 기록하는 setSourceDevice 대체 구현

    - 장치 핸들은 백엔드가 읽지 않으면 필요 없으므로 버림
    """
    _record_source(player, source or QUrl())


def _guarded_source(player: QMediaPlayer) -> QUrl:
    """기록한 소스를 돌려주는 source 대체 구현. 기록이 없으면 빈 소스"""
    return _recorded_sources.get(player, QUrl())


def _install_media_guard() -> None:
    """재생기가 테스트에서 실제 미디어를 열지 않도록 클래스 메서드를 가드로 교체"""
    cast("Any", QMediaPlayer).setSource = _guarded_set_source
    cast("Any", QMediaPlayer).setSourceDevice = _guarded_set_source_device
    cast("Any", QMediaPlayer).source = _guarded_source


def _restore_media_playback() -> None:
    """가드를 걷어 실제 재생 구현으로 되돌림"""
    cast("Any", QMediaPlayer).setSource = _real_set_source
    cast("Any", QMediaPlayer).setSourceDevice = _real_set_source_device
    cast("Any", QMediaPlayer).source = _real_source


@contextlib.contextmanager
def real_media_playback() -> Generator[None]:
    """실제 미디어 재생이 필요한 테스트 구간 동안만 가드를 걷고, 나가면 다시 설치"""
    _restore_media_playback()
    try:
        yield
    finally:
        _install_media_guard()


_install_media_guard()


def release_key(
    widget: QWidget | None,
    key: Qt.Key,
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    """창 시스템 경로로 키 떼기 이벤트를 보내 전역 수식키 상태를 갱신"""
    _send_key_release(widget, key, modifier)


def snapshot_top_level_widgets() -> set[QWidget]:
    """현재 최상위 위젯 객체 집합을 반환. 객체 자체를 담아 GC 뒤 id 재사용을 피함"""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return set()
    return set(app.topLevelWidgets())


def dispose_new_top_level_widgets(before: set[QWidget]) -> None:
    """기록 이후 새로 생긴 부모 없는 위젯만 미디어 소스를 놓고 지연 삭제한 뒤 즉시 처리

    - 기록 이전 위젯(setUpClass에서 만든 공유 창 등)은 같은 클래스의 다른 테스트가 쓰므로 남김
    - 부모가 있는 창(메뉴, 팝업)은 부모 삭제와 함께 정리되므로 따로 지우지 않음
    - 재생기 소스를 쥔 채 파괴하면 Qt FFmpeg 백엔드가 접근 위반으로 죽으므로 삭제 전에 비움
    - 부모를 지우면 그 자식 창이 최상위로 바뀌므로(미리 보기 창의 소유자 해제) 빈 회차가 나올 때까지 다시 훑음
    """
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return
    for _ in range(_DISPOSE_ROUNDS):
        doomed = [widget for widget in app.topLevelWidgets() if widget not in before and widget.parentWidget() is None]
        if not doomed:
            return
        release_media_sources(*doomed)
        for widget in doomed:
            # - 소스를 놓는 사이 앞서 걸어 둔 지연 삭제가 처리되어 이미 지워진 위젯이 있음
            if not sip.isdeleted(widget):
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def release_media_sources(*roots: QWidget) -> None:
    """주어진 위젯 트리의 모든 재생기에서 미디어 소스를 비우고 정지

    - 잘못된 파일을 연 재생기를 소스를 쥔 채 파괴하면 Qt FFmpeg 백엔드가 종료 중에 접근 위반으로 죽음
    - 재생기 객체가 지워진 뒤에는 소스를 비울 수 없으므로 파괴 전에 호출함
    """
    players: list[QMediaPlayer] = []
    for root in roots:
        if sip.isdeleted(root):
            continue
        players.extend(root.findChildren(QMediaPlayer))
    for player in players:
        if sip.isdeleted(player):
            continue
        player.stop()
        player.setSource(QUrl())


def wait_until(predicate: Callable[[], bool], timeout_ms: int = 1000, step_ms: int = 10) -> bool:
    """조건이 참이 될 때까지 이벤트 루프를 돌리며 기다림. 시간이 다하면 False

    - 팝업 표시처럼 이벤트 루프가 여러 번 돌아야 끝나는 상태를 한 번의 processEvents로 단정하지 않게 함
    - 조건 없이 시간만 흘려보내지 않도록 술어를 필수로 받음
    """
    waited = 0
    while True:
        if predicate():
            return True
        if waited >= timeout_ms:
            return False
        _qt_wait(step_ms)
        waited += step_ms


def activate_and_focus(widget: QWidget, timeout_ms: int = 1000) -> bool:
    """위젯의 창을 활성화한 뒤 포커스를 주고, 실제로 포커스를 받았는지 기다려 확인

    - 같은 프로세스에 앞선 창이 활성 상태로 남아 있으면 `setFocus()`만으로는 `hasFocus()`가 거짓이므로
      창 활성화를 먼저 함(오프스크린에서도 같은 규칙)
    - 포커스 이동은 표시와 같은 이벤트 처리 뒤에 반영되므로 한 번의 `processEvents()`로 단정하지 않음
    """
    # - PyQt6 스텁이 QWidget.window()를 None 허용으로 선언함
    window = cast("QWidget", widget.window())
    window.activateWindow()
    widget.setFocus()
    return wait_until(widget.hasFocus, timeout_ms=timeout_ms)


def release_modifier_keys() -> None:
    """수식키 떼기 이벤트를 창 시스템 경로로 보내 전역 수식키 상태를 비움

    - sendEvent로 보낸 누름 이벤트는 수식키 상태를 올리기만 하고, 같은 방식의 떼기 이벤트는 내리지 않음
    """
    holder = QWidget()
    holder.show()
    holder.activateWindow()
    QApplication.processEvents()
    try:
        for key in MODIFIER_KEYS:
            release_key(holder, key)
    finally:
        holder.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def fail_on_leftover_modifiers(case: unittest.TestCase, result: unittest.TestResult) -> None:
    """테스트 뒤에도 수식키가 눌린 상태이면 그 테스트를 실패로 기록하고 상태를 비움

    - 남은 수식키는 뒤 테스트의 선택 명령과 단축키 판정을 바꾸므로, 남긴 테스트에서 바로 드러나게 함
    """
    leftover = QGuiApplication.keyboardModifiers()
    if leftover == Qt.KeyboardModifier.NoModifier:
        return
    release_modifier_keys()
    try:
        raise AssertionError(f"테스트 뒤 수식키가 남아 있음: {leftover}")
    except AssertionError:
        result.addFailure(case, sys.exc_info())


class GuiTestCase(unittest.TestCase):
    """테스트 메서드가 만든 최상위 위젯을 테스트 뒤 정리하고, 남은 수식키 상태를 실패로 기록하는 기반 클래스

    - setUpClass 이전 위젯은 run() 기록에 포함되어 보존됨
    - 수식키가 남으면 테스트를 실패로 기록하고 상태를 비움
    - 인코딩 조정기의 FFmpeg 능력 확인은 같은 경로면 프로세스 안에서 한 번만 실행
    - 설정 창의 FFmpeg 상태 확인은 배경 스레드 대신 같은 흐름에서 끝내 결과를 기다리지 않게 함
    """

    def run(self, result: unittest.TestResult | None = None) -> unittest.TestResult:
        if result is None:
            result = self.defaultTestResult()
        before = snapshot_top_level_widgets()
        try:
            with (
                patch(_PROBE_TARGET, _cached_probe),
                patch(_SETTINGS_PROBE_SPAWN_TARGET, run_probe_thread_now),
            ):
                super().run(result)
        finally:
            # - 테스트가 real_media_playback 안에서 끝나 가드가 걷힌 채 남는 경우를 막음
            _install_media_guard()
            dispose_new_top_level_widgets(before)
        fail_on_leftover_modifiers(self, result)
        return result


class FakeClipboard:
    """시스템 클립보드 대신 텍스트만 메모리에 보관하는 대역"""

    def __init__(self) -> None:
        self._text: str = ""

    def text(self) -> str:
        """마지막으로 지정한 텍스트 반환"""
        return self._text

    def setText(self, text: str) -> None:
        """텍스트를 메모리에만 기록"""
        self._text = text


def isolate_clipboard(case: unittest.TestCase) -> FakeClipboard:
    """테스트 동안 `QApplication.clipboard`를 메모리 대역으로 바꾸고 끝나면 되돌림

    - 실제 시스템 클립보드를 읽거나 덮어쓰지 않아 다른 테스트와 사용자의 클립보드 내용을 건드리지 않음
    - 클립보드 클래스는 `QApplication`이 아니라 `QGuiApplication`에 있어 상속 조회되는 클래스 속성을 바꿈
    """
    fake = FakeClipboard()
    patcher = patch.object(QGuiApplication, "clipboard", return_value=fake)
    patcher.start()
    case.addCleanup(patcher.stop)
    return fake


def isolate_app_state(case: unittest.TestCase, root: str) -> None:
    """설정 JSON, 작업 폴더 기록, 분석 캐시 DB 경로를 지정 폴더 아래로 돌리고 테스트 종료 시 복원"""
    targets = {
        "src.core.settings.app_state.get_state_path": os.path.join(root, "data", "config.json"),
        "src.core.paths.get_rootdir_path": os.path.join(root, ".rootdir"),
        "src.service.analysis_store.get_data_dir": os.path.join(root, "data"),
    }
    for target, path in targets.items():
        patcher = patch(target, return_value=path)
        patcher.start()
        case.addCleanup(patcher.stop)


def assert_independent_window(case: unittest.TestCase, window: QWidget) -> None:
    """부모 없는 비모달 독립 창으로 열려 있는지 검증"""
    case.assertTrue(window.isVisible())
    case.assertIsNone(window.parent())
    case.assertEqual(window.windowModality(), Qt.WindowModality.NonModal)
    case.assertEqual(window.windowFlags() & Qt.WindowType.WindowType_Mask, Qt.WindowType.Window)


def make_playback_environment(
    state: UiState,
    *,
    shortcuts: Callable[[], Mapping[str, str]] | None = None,
    set_audio: Callable[[int, bool], None] | None = None,
    set_playback_rate: Callable[[float], None] | None = None,
) -> PlaybackEnvironment:
    """테스트 UI 상태를 읽는 재생 환경, 저장과 단축키 콜백만 필요할 때 바꿈"""
    return PlaybackEnvironment(
        get_seek_seconds=lambda: state.preview_seek_seconds,
        get_audio=lambda: (state.preview_volume, state.preview_muted),
        set_audio=set_audio if set_audio is not None else (lambda _volume, _muted: None),
        get_shortcuts=shortcuts if shortcuts is not None else (lambda: DEFAULT_SHORTCUTS),
        forward_key=lambda _text: False,
        get_playback_rate=lambda: state.preview_playback_rate,
        set_playback_rate=(
            set_playback_rate if set_playback_rate is not None else (lambda _rate: None)
        ),
    )


def make_window_presentation(
    state: UiState,
    *,
    on_info_changed: Callable[[], None] | None = None,
    on_fullscreen_changed: Callable[[bool], None] | None = None,
    on_always_on_top_changed: Callable[[bool], None] | None = None,
    get_stage_background: Callable[[], str] | None = None,
    get_frame_outline: Callable[[], bool] | None = None,
    cycle_background: Callable[[], str] | None = None,
) -> WindowPresentation:
    """테스트 UI 상태를 따르는 창 표시 콜백 묶음, 저장 콜백만 필요할 때 바꿈"""
    return WindowPresentation(
        get_info_state=lambda: state.preview_info,
        on_info_changed=on_info_changed if on_info_changed is not None else (lambda: None),
        get_fullscreen=lambda: state.preview_fullscreen,
        on_fullscreen_changed=(
            on_fullscreen_changed
            if on_fullscreen_changed is not None
            else (lambda _fullscreen: None)
        ),
        get_always_on_top=lambda: state.preview_always_on_top,
        on_always_on_top_changed=(
            on_always_on_top_changed
            if on_always_on_top_changed is not None
            else (lambda _pinned: None)
        ),
        get_stage_background=get_stage_background,
        get_frame_outline=get_frame_outline,
        cycle_background=cycle_background,
    )


def make_preview_window(
    shortcuts: Mapping[str, str] | None = None,
    ui: UiState | None = None,
    on_info_changed: Callable[[], None] | None = None,
) -> VideoPreviewWindow:
    """미리 보기 창을 UI 상태 객체 하나에 연결해 생성, 정보 표시 설정 변경은 상태에 바로 쓰임"""
    state = ui if ui is not None else UiState()
    return VideoPreviewWindow(
        make_playback_environment(
            state,
            shortcuts=lambda: shortcuts if shortcuts is not None else DEFAULT_SHORTCUTS,
            set_playback_rate=_set_rate_into(state),
        ),
        make_window_presentation(
            state,
            on_info_changed=on_info_changed,
            on_fullscreen_changed=_set_fullscreen_into(state),
            on_always_on_top_changed=_set_pinned_into(state),
        ),
        PreviewPositionMemory(),
    )


def _set_rate_into(state: UiState) -> Callable[[float], None]:
    def set_rate(rate: float) -> None:
        state.preview_playback_rate = rate

    return set_rate


def _set_fullscreen_into(state: UiState) -> Callable[[bool], None]:
    def set_fullscreen(fullscreen: bool) -> None:
        state.preview_fullscreen = fullscreen

    return set_fullscreen


def _set_pinned_into(state: UiState) -> Callable[[bool], None]:
    def set_pinned(pinned: bool) -> None:
        state.preview_always_on_top = pinned

    return set_pinned


def make_menu_callbacks() -> MenuBarCallbacks:
    """모든 메뉴 콜백이 빈 함수인 묶음. 메뉴 구성과 연결 동작만 검증할 때 씀"""
    return MenuBarCallbacks(
        on_browse_dir=lambda: None,
        on_select_recent_dir=lambda _path: None,
        on_clear_recent_dirs=lambda: None,
        on_open_explorer=lambda: None,
        on_export_csv=lambda: None,
        on_close_window=lambda: None,
        on_focus_search=lambda: None,
        on_reset_filters=lambda: None,
        on_open_exception_editor=lambda: None,
        on_open_tuner=lambda: None,
        on_open_settings=lambda: None,
        on_set_theme_mode=lambda _mode: None,
        on_reset_columns=lambda: None,
        on_show_logs=lambda: None,
        on_shortcut_analyze=lambda: None,
        on_analyze_fast=lambda: None,
        on_analyze_full=lambda: None,
        on_cancel=lambda: None,
        on_play_selected=lambda: None,
        on_preview_selected=lambda: None,
        on_reveal_selected=lambda: None,
        on_copy_selected_names=lambda: None,
        on_copy_selected_paths=lambda: None,
        on_add_selected_exception=lambda: None,
        on_remove_selected_exception=lambda: None,
        on_show_help=lambda: None,
        on_open_data_cleanup=lambda: None,
        on_set_manual_target=lambda _value: None,
        on_clear_manual_targets=lambda: None,
        get_selected_evaluations=lambda: [],
    )


def menu_bar_of(window: QMainWindow) -> QMenuBar:
    """메인 창의 메뉴 막대. 메뉴 막대가 없는 창은 테스트 대상이 아니므로 None을 허용하지 않음"""
    bar = window.menuBar()
    assert bar is not None
    return bar


def button_menu(button: QPushButton) -> QMenu:
    """버튼에 붙은 공개 메뉴를 반환. 메뉴가 없는 버튼은 테스트 대상이 아님"""
    menu = button.menu()
    if menu is None:
        raise AssertionError(f"{button.objectName() or button.text()} 버튼에 메뉴가 없음")
    return menu


def button_menu_actions(button: QPushButton) -> list[QAction]:
    """버튼의 공개 메뉴에 담긴 항목을 순서대로 반환"""
    return button_menu(button).actions()


def button_menu_action(button: QPushButton, label: str) -> QAction:
    """버튼의 공개 메뉴에서 문구가 같은 항목을 찾음"""
    for action in button_menu_actions(button):
        if action.text() == label:
            return action
    raise AssertionError(f"{button.objectName() or button.text()} 메뉴에 '{label}' 항목이 없음")


def filter_bar_badge(button: QPushButton) -> FilterBarCountBadge:
    """버튼 바로 아래 자식인 개수 배지를 반환"""
    badge = button.findChild(FilterBarCountBadge, options=Qt.FindChildOption.FindDirectChildrenOnly)
    if not isinstance(badge, FilterBarCountBadge):
        raise AssertionError(f"{button.objectName() or button.text()} 버튼에 개수 배지가 없음")
    return badge

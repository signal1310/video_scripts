"""인코딩 완료 뒤 영상별 직접 지정 맵을 백그라운드에서 다시 읽어 화면 스레드에서 적용하는 모듈

- 읽기는 워커 스레드가 맡고 상태 반영과 화면 갱신은 화면 스레드가 함(Qt 객체 접근 금지)
- 완료 이벤트가 잇따라 오면 마지막 요청의 결과만 적용해 중간 값이 화면에 남지 않게 함
- 읽는 동안 사용자가 지정을 바꿨으면 그 결과를 버리고 다시 읽어 새 지정을 덮지 않음
"""

import logging
import threading
from collections.abc import Callable
from typing import Protocol, cast

from PyQt6.QtCore import QObject, pyqtSignal

from src.core.resolution_tiers import copy_manual_targets
from src.core.settings.app_state import AppState
from src.service.analysis_store import load_manual_target_store, load_scale_algorithm_store

logger = logging.getLogger(__name__)

RELOAD_THREAD_NAME: str = "manual-target-reload"

# - (출력 해상도 직접 지정 맵, 크기 조절 방식 지정 맵)
ManualTargetMaps = tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]


class ManualTargetSession(Protocol):
    """다시 읽은 맵을 되돌려 놓는 세션 계약

    - 저장 기준은 세션 모듈의 비공개 상태라 여기서는 이름 상수로만 다룸
    """

    state: AppState
    # - 크기 조절 방식이 바뀌면 표의 예정 명령 캐시를 비우도록 메인 창이 연결한 콜백(없으면 None)
    planned_commands_changed: Callable[[], None] | None

    def attach_manual_targets(self) -> None:
        """직접 지정 맵과 크기 조절 방식 맵을 분류 세션에 적용"""
        ...


# - 저장 기준은 세션의 비공개 상태라, 세션 모듈을 고치지 않고 이름으로만 갱신
SAVED_MANUAL_TARGETS_ATTR: str = "_saved_manual_targets"
SAVED_SCALE_ALGORITHMS_ATTR: str = "_saved_scale_algorithms"


def read_manual_target_maps() -> ManualTargetMaps:
    """기본 DB에서 두 지정 맵을 읽음. 화면 스레드 밖에서 부름

    - 편의 함수가 연결을 새로 열고 닫아, 오래 사는 연결을 두 스레드가 함께 쓰지 않게 함
    """
    return load_manual_target_store({}), load_scale_algorithm_store()


def _start_background(run: Callable[[], None]) -> None:
    """읽기 작업을 데몬 스레드로 시작"""
    threading.Thread(target=run, name=RELOAD_THREAD_NAME, daemon=True).start()


class ManualTargetReloader(QObject):
    """완료 이벤트마다 두 지정 맵을 다시 읽어 화면 스레드에 반영하는 조율자"""

    _loaded = pyqtSignal(int, object)

    def __init__(
        self,
        session: ManualTargetSession,
        *,
        on_applied: Callable[[], None],
        read_maps: Callable[[], ManualTargetMaps] | None = None,
        start_background: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        super().__init__()
        self._session: ManualTargetSession = session
        self._on_applied: Callable[[], None] = on_applied
        self._read_maps: Callable[[], ManualTargetMaps] | None = read_maps
        self._start_background: Callable[[Callable[[], None]], None] | None = start_background
        # - 토큰은 읽기 시작마다 올려, 늦게 도착한 옛 읽기 결과를 버리는 판정 기준이 됨
        self._token: int = 0
        # - 지금 진행 중인 읽기의 토큰. 없으면 None(진행 중인 읽기 없음)
        self._active_token: int | None = None
        self._pending: bool = False
        self._snapshot: ManualTargetMaps = ({}, {})
        self._loaded.connect(self._on_loaded)

    def request(self) -> None:
        """다시 읽기를 요청. 이미 읽는 중이면 끝난 뒤 마지막 요청만 한 번 더 읽음"""
        if self._active_token is not None:
            self._pending = True
            return
        self._token += 1
        self._start(self._token)

    def close(self) -> None:
        """창을 닫을 때 대기 중인 적용을 버려 닫힌 세션에 결과를 쓰지 않음"""
        self._token += 1
        self._active_token = None
        self._pending = False

    def _start(self, token: int) -> None:
        """이번 토큰으로 읽기를 시작. 시작에 실패하면 진행 표시를 풀어 다음 요청이 다시 시작되게 함

        - 스레드를 만들지 못한 채 진행 표시가 남으면 이후 요청이 대기만 하고 읽지 않아 지정이 갱신되지 않음
        """
        self._active_token = token
        self._snapshot = self._current_maps()
        start = self._start_background if self._start_background is not None else _start_background
        try:
            start(lambda: self._read(token))
        except Exception:
            self._active_token = None
            self._pending = False
            logger.exception("영상별 직접 지정 다시 읽기를 시작하지 못해 이번 요청을 버립니다")

    def _current_maps(self) -> ManualTargetMaps:
        """지금 메모리에 있는 두 맵의 사본. 읽는 동안 사용자 지정이 바뀌었는지 대조하는 기준"""
        ui = self._session.state.ui
        return (
            copy_manual_targets(ui.manual_target_tiers),
            copy_manual_targets(ui.scale_algorithms),
        )

    def _read(self, token: int) -> None:
        """워커 스레드: 두 맵을 읽어 화면 스레드로 넘김"""
        read = self._read_maps if self._read_maps is not None else read_manual_target_maps
        try:
            maps = read()
        except Exception:
            logger.exception("영상별 직접 지정을 다시 읽지 못해 이번 결과를 버립니다")
            self._loaded.emit(token, None)
            return
        self._loaded.emit(token, maps)

    def _on_loaded(self, token: int, maps: object) -> None:
        """화면 스레드: 최신 결과만 상태에 반영하고 그 뒤에 화면 갱신을 알림

        - 진행 중인 읽기가 이 결과의 것이 아닐 때(닫기, 더 새 읽기)는 상태를 건드리지 않고 버림
        - 읽기에 실패한 결과도 진행 표시를 풀어, 다음 요청이 영영 시작되지 않는 멈춤을 막음
        - 실패해도 화면 갱신은 알려, 메뉴와 헤더의 인코딩 상태가 그 완료를 반영하게 함
        """
        if token != self._active_token:
            return
        self._active_token = None
        if isinstance(maps, tuple):
            targets, algorithms = cast("ManualTargetMaps", maps)
            if self._current_maps() == self._snapshot:
                self._apply(targets, algorithms)
            else:
                # - 읽는 사이 사용자가 지정을 바꿨으므로 그 결과로 덮지 않고 저장된 값을 다시 읽음
                self._pending = True
        else:
            self._on_applied()
        self._start_pending()

    def _start_pending(self) -> None:
        """기다리던 요청이 있으면 새 토큰으로 다시 읽기 시작"""
        if not self._pending:
            return
        self._pending = False
        self._token += 1
        self._start(self._token)

    def _apply(self, targets: dict[str, dict[str, str]], algorithms: dict[str, dict[str, str]]) -> None:
        """읽은 맵을 상태와 저장 기준에 반영하고 분류 세션에 건 뒤 화면 갱신을 알림

        - 저장 기준을 함께 갱신해야 다음 저장이 DB에서 지운 지정을 메모리 값으로 되살리지 않음
        - 다시 읽은 맵 적용은 비동기라 완료 이벤트의 캐시 비우기보다 늦을 수 있으므로, 적용 뒤 예정 명령 캐시를 다시 비움
        """
        session = self._session
        ui = session.state.ui
        ui.manual_target_tiers = targets
        setattr(session, SAVED_MANUAL_TARGETS_ATTR, copy_manual_targets(targets))
        ui.scale_algorithms = algorithms
        setattr(session, SAVED_SCALE_ALGORITHMS_ATTR, copy_manual_targets(algorithms))
        session.attach_manual_targets()
        planned_changed = session.planned_commands_changed
        if planned_changed is not None:
            planned_changed()
        self._on_applied()

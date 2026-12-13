"""완료 뒤 지정 맵 다시 읽기의 백그라운드 시작, 오래된 결과 버리기, 사용자 변경 보호, 실패 처리 검증

- 읽기 작업은 테스트가 직접 만든 대기열에만 쌓고 테스트가 하나씩 실행해 스레드 없이 결정적으로 검증
- 실제 DB에 닿지 않도록 읽기 함수를 대역으로 넣음
"""

import os
import threading
import time
import unittest
from collections.abc import Callable
from typing import cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.settings.app_state import AppState
from src.gui.controllers import manual_target_reload as reload_module
from src.gui.controllers.manual_target_reload import (
    SAVED_MANUAL_TARGETS_ATTR,
    SAVED_SCALE_ALGORITHMS_ATTR,
    ManualTargetMaps,
    ManualTargetReloader,
)

_APP = QApplication.instance() or QApplication([])
_LOGGER_NAME: str = "src.gui.controllers.manual_target_reload"
_STORED_TARGETS: dict[str, dict[str, str]] = {"root": {"a.mp4": "720p"}}
_STORED_ALGORITHMS: dict[str, dict[str, str]] = {"root": {"a.mp4": "lanczos"}}


class _FakeSession:
    """지정 맵 적용을 받는 세션 대역. 적용과 알림의 순서를 기록"""

    def __init__(self) -> None:
        self.state = AppState()
        self.order: list[str] = []
        self.planned_commands_changed: Callable[[], None] | None = None

    def attach_manual_targets(self) -> None:
        self.order.append("attach")


def _maps() -> ManualTargetMaps:
    """대역 읽기가 돌려줄 두 맵의 새 사본"""
    return (
        {root: dict(entries) for root, entries in _STORED_TARGETS.items()},
        {root: dict(entries) for root, entries in _STORED_ALGORITHMS.items()},
    )


class ManualTargetReloaderTests(unittest.TestCase):
    """재읽기 조율자의 요청 병합, 오래된 결과 버리기, 사용자 변경 보호, 실패 처리를 검증"""

    def setUp(self) -> None:
        self.session = _FakeSession()
        self.tasks: list[Callable[[], None]] = []
        self.reads: int = 0
        self.applied: int = 0
        self.session.state.ui.manual_target_tiers = {root: dict(v) for root, v in _STORED_TARGETS.items()}
        self.session.state.ui.scale_algorithms = {root: dict(v) for root, v in _STORED_ALGORITHMS.items()}
        self.reloader = ManualTargetReloader(
            self.session,
            on_applied=self._on_applied,
            read_maps=self._read,
            start_background=self.tasks.append,
        )

    def _on_applied(self) -> None:
        self.applied += 1
        self.session.order.append("applied")

    def _read(self) -> ManualTargetMaps:
        self.reads += 1
        return _maps()

    def _drain(self) -> None:
        """대기열에 쌓인 읽기 작업을 기다리지 않고 즉시 실행(같은 스레드라 신호가 바로 전달됨)"""
        while self.tasks:
            self._step()

    def _step(self) -> None:
        """대기열의 읽기 작업 하나만 실행. 다시 읽기가 대기열에 남는지 보려고 씀"""
        self.assertTrue(self.tasks, "대기 중인 읽기 작업이 없습니다")
        self.tasks.pop(0)()

    def test_request_starts_one_background_read(self) -> None:
        """요청 한 번이 백그라운드 읽기 작업 하나를 시작하는지 검증"""
        self.reloader.request()
        self.assertEqual(len(self.tasks), 1)
        self.assertEqual(self.reads, 0)
        self._drain()
        self.assertEqual(self.reads, 1)

    def test_second_request_while_running_reads_once_more_after(self) -> None:
        """읽는 중에 여러 번 요청해도 끝난 뒤 한 번만 더 읽는지 검증"""
        self.reloader.request()
        self.reloader.request()
        self.reloader.request()
        self.assertEqual(len(self.tasks), 1)
        self._drain()
        self.assertEqual(self.reads, 2)
        self.assertEqual(self.tasks, [])

    def test_a_result_arriving_after_close_is_discarded(self) -> None:
        """창을 닫은 뒤 도착한 읽기 결과가 상태에 반영되지 않는지 검증"""
        self.reloader.request()
        self.reloader.close()
        self._drain()
        self.assertEqual(self.reads, 1)
        self.assertEqual(self.applied, 0)
        self.assertEqual(self.session.order, [])

    def test_close_then_request_does_not_stall(self) -> None:
        """닫기로 버린 결과 뒤에도 다음 요청이 멈추지 않고 읽기를 다시 시작하는지 검증"""
        self.reloader.request()
        self.reloader.close()
        self._drain()
        self.reloader.request()
        self.assertEqual(len(self.tasks), 1)
        self._drain()
        self.assertEqual(self.reads, 2)
        self.assertEqual(self.applied, 1)

    def test_user_edit_during_the_read_skips_apply_and_reads_again(self) -> None:
        """읽는 사이 사용자가 지정을 바꾸면 그 결과를 버리고 저장된 값을 다시 읽는지 검증"""
        self.reloader.request()
        self.session.state.ui.manual_target_tiers = {"root": {"b.mp4": "1080p"}}
        self._step()
        self.assertEqual(self.applied, 0)
        self.assertEqual(self.session.state.ui.manual_target_tiers, {"root": {"b.mp4": "1080p"}})
        # - 버린 결과 뒤에 저장된 값을 다시 읽는 작업이 대기열에 남는지 확인
        self.assertEqual(len(self.tasks), 1)
        self._drain()
        self.assertEqual(self.reads, 2)
        self.assertEqual(self.applied, 1)

    def test_read_failure_is_logged_and_keeps_the_state(self) -> None:
        """읽기가 실패하면 로그를 남기고 상태를 그대로 두며, 다음 요청은 다시 읽는지 검증"""

        def failing() -> ManualTargetMaps:
            raise RuntimeError("DB 잠금")

        self.reloader = ManualTargetReloader(
            self.session,
            on_applied=self._on_applied,
            read_maps=failing,
            start_background=self.tasks.append,
        )
        before = self.session.state.ui.manual_target_tiers
        with self.assertLogs(_LOGGER_NAME, level="ERROR"):
            self.reloader.request()
            self._drain()
        # - 적용은 하지 않지만, 메뉴와 헤더의 인코딩 상태 갱신은 실패한 읽기에도 알림
        self.assertEqual(self.applied, 1)
        self.assertEqual(self.session.order, ["applied"])
        self.assertIs(self.session.state.ui.manual_target_tiers, before)
        # - 실패 결과도 읽기 완료로 처리해 다음 요청이 영영 대기하지 않는지 확인
        self.reloader.request()
        self.assertEqual(len(self.tasks), 1)

    def test_background_start_failure_frees_the_next_request(self) -> None:
        """백그라운드 시작이 실패하면 로그를 남기고 진행 표시를 풀어 다음 요청이 다시 시작되는지 검증"""
        attempts: list[int] = []

        def flaky_start(run: Callable[[], None]) -> None:
            attempts.append(len(attempts) + 1)
            if len(attempts) == 1:
                raise RuntimeError("스레드를 만들 수 없음")
            self.tasks.append(run)

        self.reloader = ManualTargetReloader(
            self.session,
            on_applied=self._on_applied,
            read_maps=self._read,
            start_background=flaky_start,
        )
        with self.assertLogs(_LOGGER_NAME, level="ERROR"):
            self.reloader.request()
        self.assertEqual(len(attempts), 1)
        self.assertEqual(self.tasks, [])
        # - 실패한 시작이 진행 표시를 남기면 다음 요청이 대기만 하고 읽지 않으므로, 다시 시작하는지 확인
        self.reloader.request()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(len(self.tasks), 1)
        self._drain()
        self.assertEqual(self.reads, 1)
        self.assertEqual(self.applied, 1)
        self.assertEqual(self.session.state.ui.manual_target_tiers, _STORED_TARGETS)

    def test_apply_updates_state_and_saved_baselines_before_notifying(self) -> None:
        """적용이 상태와 저장 기준을 함께 갱신하고, 화면 갱신 알림은 attach 뒤에 오는지 검증"""
        self.reloader.request()
        self._drain()
        self.assertEqual(self.session.state.ui.manual_target_tiers, _STORED_TARGETS)
        self.assertEqual(self.session.state.ui.scale_algorithms, _STORED_ALGORITHMS)
        self.assertEqual(getattr(self.session, SAVED_MANUAL_TARGETS_ATTR), _STORED_TARGETS)
        self.assertEqual(getattr(self.session, SAVED_SCALE_ALGORITHMS_ATTR), _STORED_ALGORITHMS)
        self.assertEqual(self.session.order, ["attach", "applied"])

    def test_apply_clears_the_planned_command_cache_after_attach(self) -> None:
        """다시 읽은 맵을 적용한 뒤 예정 명령 캐시 비우기 알림을 보내는지 검증

        - 완료 이벤트의 캐시 비우기는 비동기 재읽기 적용보다 먼저라, 적용 뒤 다시 비우지 않으면 옛 크기 조절 방식이 남음
        """
        self.session.planned_commands_changed = lambda: self.session.order.append("planned")
        self.reloader.request()
        self._drain()
        self.assertEqual(self.session.order, ["attach", "planned", "applied"])

    def test_saved_baselines_do_not_share_the_read_maps(self) -> None:
        """적용한 저장 기준이 읽기 결과와 사본을 공유하지 않아 뒤의 변경에 흔들리지 않는지 검증"""
        self.reloader.request()
        self._drain()
        saved = cast("dict[str, dict[str, str]]", getattr(self.session, SAVED_MANUAL_TARGETS_ATTR))
        self.session.state.ui.manual_target_tiers["root"]["a.mp4"] = "changed"
        self.assertEqual(saved, _STORED_TARGETS)

    def test_default_reader_reads_both_maps_from_the_default_db(self) -> None:
        """읽기 함수를 주지 않으면 기본 DB 두 표를 각각 읽는지 검증"""
        calls: list[str] = []

        def fake_targets(legacy: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
            calls.append("targets")
            return {}

        def fake_algorithms() -> dict[str, dict[str, str]]:
            calls.append("algorithms")
            return {}

        with (
            mock.patch.object(reload_module, "load_manual_target_store", fake_targets),
            mock.patch.object(reload_module, "load_scale_algorithm_store", fake_algorithms),
        ):
            self.assertEqual(reload_module.read_manual_target_maps(), ({}, {}))
        self.assertEqual(calls, ["targets", "algorithms"])


    def test_default_background_start_reads_on_a_worker_thread(self) -> None:
        """기본 경로는 실제 워커 스레드에서 읽고, 결과는 신호로 화면 스레드에 적용되는지 검증"""
        done = threading.Event()

        def slow_read() -> ManualTargetMaps:
            done.set()
            return _maps()

        reloader = ManualTargetReloader(self.session, on_applied=self._on_applied, read_maps=slow_read)
        try:
            reloader.request()
            self.assertTrue(done.wait(5.0), "워커 스레드가 읽기를 시작하지 않았습니다")
            deadline = time.monotonic() + 5.0
            while self.applied == 0 and time.monotonic() < deadline:
                _APP.processEvents()
                time.sleep(0.01)
        finally:
            reloader.close()
            reloader.deleteLater()
        self.assertEqual(self.applied, 1)
        self.assertEqual(self.session.state.ui.manual_target_tiers, _STORED_TARGETS)


if __name__ == "__main__":
    unittest.main()


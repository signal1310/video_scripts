"""완료 뒤 지정 맵 다시 읽기의 백그라운드 시작, 오래된 결과 버리기, 사용자 변경 보호, 실패 처리 검증

- 읽기 작업은 테스트가 직접 만든 대기열에만 쌓고 테스트가 하나씩 실행해 스레드 없이 결정적으로 검증
- 실제 DB에 닿지 않도록 읽기 함수를 대역으로 넣음
"""

import os
import sqlite3
import threading
import time
import unittest
from collections.abc import Callable
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.settings.app_state import AppState
from src.gui.controllers import manual_target_reload as reload_module
from src.gui.controllers import session_persistence as persistence_module
from src.gui.controllers.manual_target_reload import ManualTargetMaps, ManualTargetReloader
from src.gui.controllers.session_persistence import SessionPersistence

_APP = QApplication.instance() or QApplication([])
_LOGGER_NAME: str = "src.gui.controllers.manual_target_reload"
_STORED_TARGETS: dict[str, dict[str, str]] = {"root": {"a.mp4": "720p"}}
_STORED_ALGORITHMS: dict[str, dict[str, str]] = {"root": {"a.mp4": "lanczos"}}


class _FakeSession:
    """지정 맵 적용 명령을 받는 세션 대역. 실제 영속화 객체로 저장 기준 효과를 관찰"""

    def __init__(self) -> None:
        self.state = AppState()
        self.persistence = SessionPersistence(self.state)
        self.order: list[str] = []
        self.planned_commands_changed: Callable[[], None] | None = None

    def apply_reloaded_manual_targets(
        self,
        targets: dict[str, dict[str, str]],
        algorithms: dict[str, dict[str, str]],
    ) -> None:
        """세션 명령과 같은 순서로 상태, 저장 기준, 분류 세션, 표 캐시를 반영"""
        self.persistence.adopt_manual_target_maps(targets, algorithms)
        self.order.append("adopt")
        self.order.append("attach")
        if self.planned_commands_changed is not None:
            self.planned_commands_changed()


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

    def test_apply_goes_through_the_session_command_before_notifying(self) -> None:
        """적용이 세션 명령(상태, 저장 기준, 분류 세션)을 거친 뒤 화면 갱신 알림을 보내는지 검증"""
        self.reloader.request()
        self._drain()
        self.assertEqual(self.session.state.ui.manual_target_tiers, _STORED_TARGETS)
        self.assertEqual(self.session.state.ui.scale_algorithms, _STORED_ALGORITHMS)
        self.assertEqual(self.session.order, ["adopt", "attach", "applied"])

    def test_apply_clears_the_planned_command_cache_after_attach(self) -> None:
        """다시 읽은 맵을 적용한 뒤 예정 명령 캐시 비우기 알림을 보내는지 검증

        - 완료 이벤트의 캐시 비우기는 비동기 재읽기 적용보다 먼저라, 적용 뒤 다시 비우지 않으면 옛 크기 조절 방식이 남음
        """
        self.session.planned_commands_changed = lambda: self.session.order.append("planned")
        self.reloader.request()
        self._drain()
        self.assertEqual(self.session.order, ["adopt", "attach", "planned", "applied"])

    def test_a_persist_after_apply_writes_nothing(self) -> None:
        """다시 읽은 맵을 적용한 뒤 저장해도 같은 값이라 DB에 다시 쓰지 않는지 검증"""
        self.reloader.request()
        self._drain()
        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(persistence_module, "save_manual_target_store") as target_writer,
            mock.patch.object(persistence_module, "save_scale_algorithm_store") as algorithm_writer,
        ):
            self.session.persistence.persist()
        target_writer.assert_not_called()
        algorithm_writer.assert_not_called()

    def test_a_designation_deleted_in_the_db_is_not_restored_by_the_next_persist(self) -> None:
        """DB에서 지운 지정이 다시 읽기 뒤 메모리에 남지 않아 다음 저장이 되살리지 않는지 검증"""
        self.session.state.ui.manual_target_tiers = {
            "root": {"a.mp4": "720p", "b.mp4": "1080p"}
        }
        self.session.persistence.saved_manual_targets = {
            "root": {"a.mp4": "720p", "b.mp4": "1080p"}
        }
        self.reloader.request()
        self._drain()
        self.assertEqual(self.session.state.ui.manual_target_tiers, _STORED_TARGETS)
        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(persistence_module, "save_manual_target_store") as target_writer,
            mock.patch.object(persistence_module, "save_scale_algorithm_store"),
        ):
            self.session.persistence.persist()
        target_writer.assert_not_called()

    def test_adopted_maps_do_not_share_the_saved_baseline(self) -> None:
        """적용한 저장 기준이 읽기 결과와 사본을 공유하지 않아 뒤의 변경을 새 값으로 감지하는지 검증"""
        self.reloader.request()
        self._drain()
        self.session.state.ui.manual_target_tiers["root"]["a.mp4"] = "changed"
        with mock.patch.object(persistence_module, "save_manual_target_store") as writer:
            self.session.persistence.save_manual_targets_if_changed()
        self.assertEqual(writer.call_args.args[0], {"root": {"a.mp4": "changed"}})

    def test_unsaved_target_change_survives_reload_and_next_save_retries_it(self) -> None:
        """저장에 실패한 지정 변경이 배경 재읽기 뒤에도 남고 다음 저장에서 다시 기록되는지 검증"""
        root = "root"
        old_targets = {root: {"a.mp4": "720p"}}
        old_algorithms = {root: {"a.mp4": "lanczos"}}
        unsaved_targets = {root: {"a.mp4": "720p", "b.mp4": "1080p"}}
        self.session.state.ui.manual_target_tiers = {root: {"a.mp4": "720p"}}
        self.session.state.ui.scale_algorithms = {root: {"a.mp4": "lanczos"}}
        persistence = self.session.persistence
        persistence.saved_manual_targets = {root: {"a.mp4": "720p"}}
        persistence.saved_scale_algorithms = {root: {"a.mp4": "lanczos"}}
        self.session.state.ui.manual_target_tiers = {
            root: {"a.mp4": "720p", "b.mp4": "1080p"}
        }

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(persistence_module, "save_manual_target_store", return_value=False),
            mock.patch.object(persistence_module, "save_scale_algorithm_store"),
            self.assertLogs("src.gui.controllers.session_controller", level="WARNING"),
        ):
            persistence.persist()
        self.assertEqual(persistence.saved_manual_targets, old_targets)

        self.reloader = ManualTargetReloader(
            self.session,
            on_applied=self._on_applied,
            read_maps=lambda: (
                {root: dict(old_targets[root])},
                {root: dict(old_algorithms[root])},
            ),
            start_background=self.tasks.append,
        )
        self.reloader.request()
        self._drain()

        self.assertEqual(self.session.state.ui.manual_target_tiers, unsaved_targets)
        self.assertEqual(persistence.saved_manual_targets, old_targets)
        self.assertEqual(self.session.state.ui.scale_algorithms, old_algorithms)

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(
                persistence_module, "save_manual_target_store", return_value=True
            ) as writer,
            mock.patch.object(persistence_module, "save_scale_algorithm_store"),
        ):
            persistence.persist()
        writer.assert_called_once_with(unsaved_targets)
        self.assertEqual(persistence.saved_manual_targets, unsaved_targets)

    def test_unsaved_scale_change_survives_reload_and_next_save_retries_it(self) -> None:
        """저장에 실패한 크기 조절 방식 변경이 배경 재읽기 뒤에도 남고 다음 저장에서 다시 기록되는지 검증"""
        root = "root"
        old_targets = {root: {"a.mp4": "720p"}}
        old_algorithms = {root: {"a.mp4": "lanczos"}}
        unsaved_algorithms = {root: {"a.mp4": "lanczos", "b.mp4": "bilinear"}}
        self.session.state.ui.manual_target_tiers = {root: {"a.mp4": "720p"}}
        self.session.state.ui.scale_algorithms = {root: {"a.mp4": "lanczos"}}
        persistence = self.session.persistence
        persistence.saved_manual_targets = {root: {"a.mp4": "720p"}}
        persistence.saved_scale_algorithms = {root: {"a.mp4": "lanczos"}}
        self.session.state.ui.scale_algorithms = {
            root: {"a.mp4": "lanczos", "b.mp4": "bilinear"}
        }

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(persistence_module, "save_manual_target_store"),
            mock.patch.object(
                persistence_module, "save_scale_algorithm_store", return_value=False
            ),
            self.assertLogs("src.gui.controllers.session_controller", level="WARNING"),
        ):
            persistence.persist()
        self.assertEqual(persistence.saved_scale_algorithms, old_algorithms)

        self.reloader = ManualTargetReloader(
            self.session,
            on_applied=self._on_applied,
            read_maps=lambda: (
                {root: dict(old_targets[root])},
                {root: dict(old_algorithms[root])},
            ),
            start_background=self.tasks.append,
        )
        self.reloader.request()
        self._drain()

        self.assertEqual(self.session.state.ui.scale_algorithms, unsaved_algorithms)
        self.assertEqual(persistence.saved_scale_algorithms, old_algorithms)
        self.assertEqual(self.session.state.ui.manual_target_tiers, old_targets)

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(persistence_module, "save_manual_target_store"),
            mock.patch.object(
                persistence_module, "save_scale_algorithm_store", return_value=True
            ) as writer,
        ):
            persistence.persist()
        writer.assert_called_once_with(unsaved_algorithms)
        self.assertEqual(persistence.saved_scale_algorithms, unsaved_algorithms)

    def test_unsaved_change_survives_reload_before_first_successful_save(self) -> None:
        """첫 저장이 성공하기 전의 미저장 지정이 배경 재읽기 뒤에도 남고 DB에만 있는 항목은 반영되는지 검증"""
        root = "root"
        db_targets = {root: {"a.mp4": "720p", "c.mp4": "540p"}}
        unsaved_targets = {root: {"a.mp4": "720p", "b.mp4": "1080p"}}
        expected = {root: {"a.mp4": "720p", "b.mp4": "1080p", "c.mp4": "540p"}}
        self.session.state.ui.manual_target_tiers = unsaved_targets
        self.session.state.ui.scale_algorithms = {root: {"a.mp4": "lanczos"}}
        persistence = self.session.persistence
        persistence.saved_manual_targets = None
        persistence.saved_scale_algorithms = None
        self.assertIsNone(persistence.saved_manual_targets)

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(
                persistence_module, "save_manual_target_store", return_value=False
            ) as failed_writer,
            mock.patch.object(persistence_module, "save_scale_algorithm_store"),
            self.assertLogs("src.gui.controllers.session_controller", level="WARNING"),
        ):
            persistence.persist()
        failed_writer.assert_called_once_with(unsaved_targets)
        self.assertIsNone(persistence.saved_manual_targets)

        self.reloader = ManualTargetReloader(
            self.session,
            on_applied=self._on_applied,
            read_maps=lambda: (
                {root: dict(db_targets[root])},
                {root: {"a.mp4": "lanczos"}},
            ),
            start_background=self.tasks.append,
        )
        self.reloader.request()
        self._drain()

        self.assertEqual(self.session.state.ui.manual_target_tiers, expected)
        self.assertEqual(persistence.saved_manual_targets, db_targets)

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(
                persistence_module, "save_manual_target_store", return_value=True
            ) as writer,
            mock.patch.object(persistence_module, "save_scale_algorithm_store"),
        ):
            persistence.persist()
        writer.assert_called_once_with(expected)
        self.assertEqual(persistence.saved_manual_targets, expected)

    def test_db_read_error_keeps_unsaved_change_and_memory(self) -> None:
        """저장에 실패한 지정이 있는 상태에서 DB 읽기가 실패하면 메모리와 저장 기준을 그대로 두는지 검증"""
        root = "root"
        old_targets = {root: {"a.mp4": "720p"}}
        unsaved_targets = {root: {"a.mp4": "720p", "b.mp4": "1080p"}}
        old_algorithms = {root: {"a.mp4": "lanczos"}}
        persistence = self.session.persistence
        self.session.state.ui.manual_target_tiers = {root: {"a.mp4": "720p"}}
        self.session.state.ui.scale_algorithms = {root: {"a.mp4": "lanczos"}}
        persistence.saved_manual_targets = {root: {"a.mp4": "720p"}}
        persistence.saved_scale_algorithms = {root: {"a.mp4": "lanczos"}}
        self.session.state.ui.manual_target_tiers = unsaved_targets

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(persistence_module, "save_manual_target_store", return_value=False),
            mock.patch.object(persistence_module, "save_scale_algorithm_store"),
            self.assertLogs("src.gui.controllers.session_controller", level="WARNING"),
        ):
            persistence.persist()
        self.assertEqual(persistence.saved_manual_targets, old_targets)

        def failing_targets(
            legacy: dict[str, dict[str, str]], *, strict: bool = False
        ) -> dict[str, dict[str, str]]:
            self.assertTrue(strict)
            raise sqlite3.OperationalError("database is locked")

        reloader = ManualTargetReloader(
            self.session,
            on_applied=self._on_applied,
            start_background=self.tasks.append,
        )
        with (
            mock.patch.object(reload_module, "load_manual_target_store", failing_targets),
            self.assertLogs(_LOGGER_NAME, level="ERROR"),
        ):
            reloader.request()
            self._drain()

        self.assertEqual(self.session.state.ui.manual_target_tiers, unsaved_targets)
        self.assertEqual(self.session.state.ui.scale_algorithms, old_algorithms)
        self.assertEqual(persistence.saved_manual_targets, old_targets)
        self.assertEqual(persistence.saved_scale_algorithms, old_algorithms)
        self.assertEqual(self.applied, 1)

    def test_db_cleared_designations_replace_memory_without_unsaved_changes(self) -> None:
        """미저장 변경이 없는 지정은 배경 재읽기에서 DB에서 지워진 결과를 그대로 반영하는지 검증"""
        root = "root"
        cleared_targets = {root: {"a.mp4": "720p"}}
        cleared_algorithms = {root: {"a.mp4": "lanczos"}}
        self.session.state.ui.manual_target_tiers = {
            root: {"a.mp4": "720p", "b.mp4": "1080p"}
        }
        self.session.state.ui.scale_algorithms = {
            root: {"a.mp4": "lanczos", "b.mp4": "bilinear"}
        }
        persistence = self.session.persistence
        persistence.saved_manual_targets = {
            root: {"a.mp4": "720p", "b.mp4": "1080p"}
        }
        persistence.saved_scale_algorithms = {
            root: {"a.mp4": "lanczos", "b.mp4": "bilinear"}
        }

        self.reloader = ManualTargetReloader(
            self.session,
            on_applied=self._on_applied,
            read_maps=lambda: (
                {root: dict(cleared_targets[root])},
                {root: dict(cleared_algorithms[root])},
            ),
            start_background=self.tasks.append,
        )
        self.reloader.request()
        self._drain()

        self.assertEqual(self.session.state.ui.manual_target_tiers, cleared_targets)
        self.assertEqual(self.session.state.ui.scale_algorithms, cleared_algorithms)
        self.assertEqual(persistence.saved_manual_targets, cleared_targets)
        self.assertEqual(persistence.saved_scale_algorithms, cleared_algorithms)
        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(persistence_module, "save_manual_target_store") as target_writer,
            mock.patch.object(persistence_module, "save_scale_algorithm_store") as algorithm_writer,
        ):
            persistence.persist()
        target_writer.assert_not_called()
        algorithm_writer.assert_not_called()

    def test_default_reader_reads_both_maps_from_the_default_db(self) -> None:
        """읽기 함수를 주지 않으면 기본 DB 두 표를 각각 strict로 읽는지 검증"""
        calls: list[tuple[str, bool]] = []

        def fake_targets(
            legacy: dict[str, dict[str, str]], *, strict: bool = False
        ) -> dict[str, dict[str, str]]:
            calls.append(("targets", strict))
            return {}

        def fake_algorithms(*, strict: bool = False) -> dict[str, dict[str, str]]:
            calls.append(("algorithms", strict))
            return {}

        with (
            mock.patch.object(reload_module, "load_manual_target_store", fake_targets),
            mock.patch.object(reload_module, "load_scale_algorithm_store", fake_algorithms),
        ):
            self.assertEqual(reload_module.read_manual_target_maps(), ({}, {}))
        self.assertEqual(calls, [("targets", True), ("algorithms", True)])

    def test_default_reader_propagates_strict_read_failure(self) -> None:
        """기본 읽기 함수가 DB 오류를 빈 맵으로 바꾸지 않고 그대로 올리는지 검증"""

        def failing_targets(
            legacy: dict[str, dict[str, str]], *, strict: bool = False
        ) -> dict[str, dict[str, str]]:
            self.assertTrue(strict)
            raise sqlite3.OperationalError("database is locked")

        with (
            mock.patch.object(reload_module, "load_manual_target_store", failing_targets),
            mock.patch.object(reload_module, "load_scale_algorithm_store") as algorithm_reader,
            self.assertRaises(sqlite3.OperationalError),
        ):
            reload_module.read_manual_target_maps()
        algorithm_reader.assert_not_called()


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


class ManualTargetSaveFailureTests(unittest.TestCase):
    """지정 맵 저장 실패 시 기준을 유지하고 경고한 뒤 다음 저장에서 다시 쓰는지 검증"""

    def test_failed_target_save_keeps_baseline_warns_and_retries_on_next_persist(self) -> None:
        state = AppState()
        state.ui.manual_target_tiers = {"root": {"a.mp4": "720p"}}
        persistence = SessionPersistence(state)
        persistence.saved_manual_targets = {}
        persistence.saved_scale_algorithms = {}

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(
                persistence_module, "save_manual_target_store", return_value=False
            ) as failed_writer,
            mock.patch.object(persistence_module, "save_scale_algorithm_store"),
            self.assertLogs("src.gui.controllers.session_controller", level="WARNING"),
        ):
            persistence.persist()
        failed_writer.assert_called_once_with({"root": {"a.mp4": "720p"}})
        self.assertEqual(persistence.saved_manual_targets, {})

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(
                persistence_module, "save_manual_target_store", return_value=True
            ) as writer,
            mock.patch.object(persistence_module, "save_scale_algorithm_store"),
        ):
            persistence.persist()
        writer.assert_called_once_with({"root": {"a.mp4": "720p"}})
        self.assertEqual(persistence.saved_manual_targets, {"root": {"a.mp4": "720p"}})

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(persistence_module, "save_manual_target_store") as skipped,
            mock.patch.object(persistence_module, "save_scale_algorithm_store"),
        ):
            persistence.persist()
        skipped.assert_not_called()

    def test_failed_scale_save_keeps_baseline_warns_and_retries_on_next_persist(self) -> None:
        state = AppState()
        state.ui.scale_algorithms = {"root": {"a.mp4": "lanczos"}}
        persistence = SessionPersistence(state)
        persistence.saved_manual_targets = {}
        persistence.saved_scale_algorithms = {}

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(persistence_module, "save_manual_target_store"),
            mock.patch.object(
                persistence_module, "save_scale_algorithm_store", return_value=False
            ) as failed_writer,
            self.assertLogs("src.gui.controllers.session_controller", level="WARNING"),
        ):
            persistence.persist()
        failed_writer.assert_called_once_with({"root": {"a.mp4": "lanczos"}})
        self.assertEqual(persistence.saved_scale_algorithms, {})

        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(persistence_module, "save_manual_target_store"),
            mock.patch.object(
                persistence_module, "save_scale_algorithm_store", return_value=True
            ) as writer,
        ):
            persistence.persist()
        writer.assert_called_once_with({"root": {"a.mp4": "lanczos"}})
        self.assertEqual(persistence.saved_scale_algorithms, {"root": {"a.mp4": "lanczos"}})


if __name__ == "__main__":
    unittest.main()


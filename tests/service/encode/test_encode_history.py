"""인코딩 작업 기록 저장소: 배치와 항목 기록, 재시도, 스레드별 연결, 분석 캐시 작업과의 격리"""

import os
import sqlite3
import tempfile
import threading
import time
import unittest
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from typing import Any
from unittest import mock

from src.core.encode.encode_state import BATCH_STATE_CLOSED, EncodeState
from src.core.workspace_paths import format_root_dirs
from src.service.analysis_store import AnalysisStore
from src.service.analysis_store_schema import ANALYSIS_TABLE_NAME
from src.service.encode import encode_history
from src.service.encode.encode_history import (
    ENCODE_BATCH_TABLE,
    ENCODE_ITEM_TABLE,
    ENCODE_PROGRESS_TABLE,
    EncodeHistory,
    NewItem,
)
from src.service.sqlite_connection import WRITE_RETRY_ATTEMPTS

# - 쓰기 스레드들이 같은 시점에 출발하도록 장벽을 기다리는 한도와, 끝나기를 기다리는 한도
THREAD_START_WAIT_SEC: float = 30.0
THREAD_JOIN_TIMEOUT_SEC: float = 30.0


def _items(*names: str) -> list[NewItem]:
    return [
        NewItem(source_path=name, source_size=100 + i, source_mtime_ns=1_000 + i, plan_json="{}")
        for i, name in enumerate(names)
    ]


class _HistoryCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = f"{self._tmp.name}/video_cache.sqlite3"
        self.history = EncodeHistory(self.db_path, sleep=lambda _s: None)

    def tearDown(self) -> None:
        self.history.close()
        self._tmp.cleanup()


class TestBatchAndItemRecords(_HistoryCase):
    """배치 생성, 항목 조회와 갱신, 재개 대상 조회"""

    def test_created_batch_is_listed_as_open_with_pending_items(self) -> None:
        batch_id = self.history.create_batch("C:/work", '{"encoder": "libx264"}', _items("a.mp4", "b.mp4"))
        batches = self.history.list_open_batches()
        self.assertEqual([b.batch_id for b in batches], [batch_id])
        self.assertEqual((batches[0].root_dir, batches[0].settings_json), ("C:/work", '{"encoder": "libx264"}'))
        items = self.history.list_items(batch_id)
        self.assertEqual([i.source_path for i in items], ["a.mp4", "b.mp4"])
        self.assertTrue(all(i.state is EncodeState.PENDING for i in items))
        self.assertEqual((items[0].source_size, items[0].source_mtime_ns), (100, 1_000))

    def test_get_item_reads_one_row_and_none_for_unknown_path(self) -> None:
        """원본 경로로 항목 한 건을 읽고, 없는 경로는 None을 돌려주는지 검증"""
        batch_id = self.history.create_batch("C:/work", '{"encoder": "libx264"}', _items("a.mp4", "b.mp4"))
        row = self.history.get_item(batch_id, "b.mp4")
        if row is None:
            self.fail("항목을 읽지 못했습니다")
        self.assertEqual((row.source_path, row.source_size), ("b.mp4", 101))
        self.assertIsNone(self.history.get_item(batch_id, "missing.mp4"))

    def test_update_changes_only_given_columns(self) -> None:
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4"))
        self.history.update_item(
            batch_id,
            "a.mp4",
            {
                "state": EncodeState.FAILED,
                "reason": "인코딩 실패",
                "decode_retry": True,
                "output_size": 42,
                "stderr_tail": "line1\nline2",
            },
        )
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.FAILED)
        self.assertEqual((item.reason, item.output_size, item.stderr_tail), ("인코딩 실패", 42, "line1\nline2"))
        self.assertTrue(item.decode_retry)
        self.assertIsNone(item.part_path)

    def test_unknown_column_is_rejected(self) -> None:
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4"))
        with self.assertRaises(ValueError):
            self.history.update_item(batch_id, "a.mp4", {"source_size": 1})

    def test_update_with_expected_state_cannot_overwrite_a_changed_row(self) -> None:
        """기대 상태가 있는 갱신은 그 상태인 행만 바꿔 낡은 시도가 끝난 행을 덮지 않음"""
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4"))
        self.assertFalse(
            self.history.update_item(
                batch_id, "a.mp4", {"state": EncodeState.DONE}, expected_state=EncodeState.REPLACE_PENDING
            )
        )
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.PENDING)
        self.assertTrue(
            self.history.update_item(
                batch_id, "a.mp4", {"state": EncodeState.REPLACE_PENDING}, expected_state=EncodeState.PENDING
            )
        )
        self.assertTrue(
            self.history.update_item(
                batch_id, "a.mp4", {"state": EncodeState.DONE}, expected_state=EncodeState.REPLACE_PENDING
            )
        )
        self.assertFalse(
            self.history.update_item(
                batch_id, "a.mp4", {"state": EncodeState.FAILED}, expected_state=EncodeState.REPLACE_PENDING
            )
        )
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)

    def test_running_items_go_back_to_pending_on_reset(self) -> None:
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4", "b.mp4"))
        self.history.update_item(batch_id, "a.mp4", {"state": EncodeState.RUNNING, "started_at": "t"})
        self.assertEqual(self.history.reset_running(batch_id), 1)
        states = {i.source_path: i.state for i in self.history.list_items(batch_id)}
        self.assertEqual(states, {"a.mp4": EncodeState.PENDING, "b.mp4": EncodeState.PENDING})

    def test_closed_batch_is_not_listed_as_open(self) -> None:
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4"))
        self.history.close_batch(batch_id)
        self.assertEqual(self.history.list_open_batches(), [])
        with sqlite3.connect(self.db_path) as conn:
            state = conn.execute(f"SELECT state FROM {ENCODE_BATCH_TABLE} WHERE batch_id = ?", (batch_id,)).fetchone()
        self.assertEqual(state, (BATCH_STATE_CLOSED,))

    def test_delete_removes_batch_and_its_items(self) -> None:
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4", "b.mp4"))
        self.history.update_item(batch_id, "a.mp4", {"decisions_json": "[{\"stage\": \"precheck\"}]"})
        self.history.delete_batch(batch_id)
        self.assertEqual(self.history.list_open_batches(), [])
        self.assertEqual(self.history.list_items(batch_id), [])
        with sqlite3.connect(self.db_path) as conn:
            remaining = conn.execute(f"SELECT COUNT(*) FROM {ENCODE_ITEM_TABLE}").fetchone()
        self.assertEqual(remaining, (0,))

    def test_clear_discarded_removes_only_discarded_items(self) -> None:
        """clear_discarded가 DISCARDED 행만 지우고 DONE, FAILED, PENDING 행은 유지하는지 검증"""
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4", "b.mp4", "c.mp4", "d.mp4"))
        self.history.update_item(batch_id, "a.mp4", {"state": EncodeState.DISCARDED, "reason": "결과가 원본보다 큼"})
        self.history.update_item(batch_id, "b.mp4", {"state": EncodeState.DONE})
        self.history.update_item(batch_id, "c.mp4", {"state": EncodeState.FAILED})
        self.assertEqual(self.history.count_discarded(), 1)
        self.assertEqual(self.history.clear_discarded(), 1)
        self.assertEqual(self.history.count_discarded(), 0)
        remaining = {item.source_path: item.state for item in self.history.list_items(batch_id)}
        self.assertEqual(
            remaining,
            {"b.mp4": EncodeState.DONE, "c.mp4": EncodeState.FAILED, "d.mp4": EncodeState.PENDING},
        )


@contextmanager
def _locked_by_other_connection(db_path: str) -> Generator[None]:
    """다른 연결이 쓰기 트랜잭션을 쥐고 있는 동안만 잠금을 유지"""
    other = sqlite3.connect(db_path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        yield
    finally:
        other.execute("ROLLBACK")
        other.close()


class TestLockRetry(_HistoryCase):
    """쓰기 잠금 오류는 재시도하고, 계속 잠겨 있으면 예외를 올림"""

    def test_locked_write_succeeds_after_lock_is_released(self) -> None:
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4"))
        other = sqlite3.connect(self.db_path, isolation_level=None)
        other.execute("BEGIN IMMEDIATE")
        released: list[float] = []

        def release_on_first_sleep(delay: float) -> None:
            released.append(delay)
            other.execute("ROLLBACK")

        retry_history = EncodeHistory(self.db_path, sleep=release_on_first_sleep)
        try:
            with mock.patch.object(encode_history, "SQLITE_BUSY_TIMEOUT_SEC", 0.01):
                retry_history.update_item(batch_id, "a.mp4", {"reason": "재시도 후 기록"})
        finally:
            other.close()
            retry_history.close()
        self.assertEqual(len(released), 1)
        self.assertEqual(self.history.list_items(batch_id)[0].reason, "재시도 후 기록")

    def test_persistent_lock_raises_after_all_attempts(self) -> None:
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4"))
        delays: list[float] = []
        strict = EncodeHistory(self.db_path, sleep=delays.append)
        try:
            with (
                mock.patch.object(encode_history, "SQLITE_BUSY_TIMEOUT_SEC", 0.01),
                _locked_by_other_connection(self.db_path),
                self.assertRaises(sqlite3.OperationalError),
            ):
                strict.update_item(batch_id, "a.mp4", {"reason": "기록 못함"})
        finally:
            strict.close()
        self.assertEqual(len(delays), WRITE_RETRY_ATTEMPTS - 1)
        self.assertEqual(delays, sorted(delays))

    def test_non_lock_errors_are_not_retried(self) -> None:
        """DB 파일 경로가 디렉터리면 잠금이 아니므로 재시도 없이 바로 올림"""
        delays: list[float] = []
        history = EncodeHistory(self._tmp.name, sleep=delays.append)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                history.create_batch("C:/work", "{}", _items("a.mp4"))
        finally:
            history.close()
        self.assertEqual(delays, [])


class TestThreadedWrites(_HistoryCase):
    """워커 스레드마다 연결을 따로 써도 모든 갱신이 남음"""

    def test_parallel_updates_from_threads_all_persist(self) -> None:
        """여러 스레드가 같은 임시 DB에 동시에 써도 잠금 재시도 뒤 모든 갱신이 남는지 검증"""
        names = [f"item{i}.mp4" for i in range(8)]
        # - 실제 쓰기 경쟁에서는 잠금 재시도에 실제 백오프가 필요하므로, 재시도를 건너뛰는 대신 짧게 쉬는 저장소를 씀
        history = EncodeHistory(self.db_path, sleep=lambda delay: time.sleep(delay))
        # - addCleanup은 tearDown의 임시 폴더 삭제보다 늦게 돌아 Windows에서 열린 DB 파일 때문에 삭제가 실패하므로, 이 테스트 안에서 닫음
        try:
            self._check_parallel_updates(history, names)
        finally:
            history.close()

    def _check_parallel_updates(self, history: EncodeHistory, names: list[str]) -> None:
        batch_id = history.create_batch("C:/work", "{}", _items(*names))
        errors: list[BaseException] = []
        start = threading.Barrier(len(names))

        def worker(name: str) -> None:
            try:
                # - 모든 스레드가 같은 시점에 쓰기를 시도해 잠금 경쟁을 실제로 만들고, 재시도 경로를 확실히 지나가게 함
                start.wait(timeout=THREAD_START_WAIT_SEC)
                history.update_item(batch_id, name, {"state": EncodeState.DONE, "output_size": 1})
            except BaseException as error:
                errors.append(error)

        threads = [threading.Thread(target=worker, args=(name,)) for name in names]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=THREAD_JOIN_TIMEOUT_SEC)
        self.assertFalse(any(thread.is_alive() for thread in threads), "쓰기 스레드가 제 시간에 끝나지 않았습니다")
        self.assertEqual(errors, [])
        self.assertTrue(all(i.state is EncodeState.DONE for i in history.list_items(batch_id)))


class TestIsolationFromAnalysisCache(_HistoryCase):
    """분석 캐시 비우기와 스키마 재생성은 인코딩 작업 기록을 건드리지 않음"""

    def test_clearing_analysis_cache_keeps_batches_and_items(self) -> None:
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4", "b.mp4"))
        store = AnalysisStore(self.db_path)
        try:
            store.clear()
        finally:
            store.close()
        self.assertEqual(len(self.history.list_items(batch_id)), 2)
        self.assertEqual(len(self.history.list_open_batches()), 1)

    def test_analysis_schema_regeneration_keeps_batches_and_items(self) -> None:
        """사용자 버전이 달라 분석 테이블이 다시 만들어져도 작업 기록 테이블은 그대로"""
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4"))
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA user_version = 0")
            conn.execute(f"DROP TABLE IF EXISTS {ANALYSIS_TABLE_NAME}")
        store = AnalysisStore(self.db_path)
        try:
            self.assertEqual(store.count(), 0)
        finally:
            store.close()
        self.assertEqual([i.source_path for i in self.history.list_items(batch_id)], ["a.mp4"])
        with sqlite3.connect(self.db_path) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn(ENCODE_ITEM_TABLE, tables)


_LEGACY_BATCH_DDL: str = (
    "CREATE TABLE encode_batch (batch_id INTEGER PRIMARY KEY AUTOINCREMENT, root_dir TEXT NOT NULL, "
    "created_at TEXT NOT NULL, settings_json TEXT NOT NULL, state TEXT NOT NULL)"
)
_LEGACY_ITEM_DDL: str = (
    "CREATE TABLE encode_item (batch_id INTEGER NOT NULL, source_path TEXT NOT NULL, source_size INTEGER NOT NULL, "
    "source_mtime_ns INTEGER NOT NULL, plan_json TEXT NOT NULL, state TEXT NOT NULL, "
    "reason TEXT NOT NULL DEFAULT '', part_path TEXT, output_path TEXT, archive_path TEXT, started_at TEXT, "
    "ended_at TEXT, output_size INTEGER, decode_retry INTEGER NOT NULL DEFAULT 0, "
    "stderr_tail TEXT NOT NULL DEFAULT '', PRIMARY KEY (batch_id, source_path))"
)


class TestEarlyStopColumnsAndMigration(_HistoryCase):
    """조기 중단 열 2개의 저장과, 열 추가 전에 만든 DB를 열 때 빠진 열만 추가하는 이주"""

    def test_early_stop_values_round_trip_and_default_to_none(self) -> None:
        """조기 중단 기록은 갱신 뒤 읽을 수 있고, 기록이 없는 항목은 None"""
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4", "b.mp4"))
        self.history.update_item(
            batch_id,
            "a.mp4",
            {"state": EncodeState.DISCARDED, "early_stop_progress": 0.12, "early_stop_estimate_bytes": 1300},
        )
        items = {i.source_path: i for i in self.history.list_items(batch_id)}
        self.assertEqual(items["a.mp4"].early_stop_progress, 0.12)
        self.assertEqual(items["a.mp4"].early_stop_estimate_bytes, 1300)
        self.assertIsNone(items["b.mp4"].early_stop_progress)
        self.assertIsNone(items["b.mp4"].early_stop_estimate_bytes)

    def test_database_without_new_columns_gets_them_and_keeps_rows(self) -> None:
        """열 추가 전 DB를 열면 빠진 열만 추가되고, 기존 배치와 항목 행은 그대로 남음"""
        legacy_path = f"{self._tmp.name}/legacy.sqlite3"
        with sqlite3.connect(legacy_path) as conn:
            conn.execute(_LEGACY_BATCH_DDL)
            conn.execute(_LEGACY_ITEM_DDL)
            conn.execute(
                "INSERT INTO encode_batch (root_dir, created_at, settings_json, state) "
                "VALUES ('C:/w', 't', '{}', 'open')"
            )
            conn.execute(
                "INSERT INTO encode_item (batch_id, source_path, source_size, source_mtime_ns, plan_json, state, reason)"
                " VALUES (1, 'old.mp4', 100, 1, '{}', 'done', '이전 사유')"
            )
        history = EncodeHistory(legacy_path, sleep=lambda _s: None)
        try:
            items = history.list_items(1)
            self.assertEqual([(i.source_path, i.reason) for i in items], [("old.mp4", "이전 사유")])
            self.assertIsNone(items[0].early_stop_progress)
            self.assertIsNone(items[0].decisions_json)
            self.assertIsNone(items[0].source_info_json)
            self.assertIsNone(items[0].result_info_json)
            self.assertIsNone(items[0].environment_json)
            history.update_item(1, "old.mp4", {"early_stop_progress": 0.2, "early_stop_estimate_bytes": 5})
            self.assertEqual(history.list_items(1)[0].early_stop_estimate_bytes, 5)
            history.update_item(1, "old.mp4", {"decisions_json": "[{\"stage\": \"precheck\"}]"})
            self.assertEqual(history.list_items(1)[0].decisions_json, "[{\"stage\": \"precheck\"}]")
            history.update_item(1, "old.mp4", {"source_info_json": "{\"container\": null}"})
            self.assertEqual(history.list_items(1)[0].source_info_json, "{\"container\": null}")
            history.update_item(1, "old.mp4", {"result_info_json": "{}", "environment_json": "{}"})
            stored = history.list_items(1)[0]
            self.assertEqual((stored.result_info_json, stored.environment_json), ("{}", "{}"))
        finally:
            history.close()
        with sqlite3.connect(legacy_path) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(encode_item)")}
            batch_count = conn.execute("SELECT COUNT(*) FROM encode_batch").fetchone()
        self.assertTrue(
            {
                "early_stop_progress",
                "early_stop_estimate_bytes",
                "decisions_json",
                "source_info_json",
                "result_info_json",
                "environment_json",
            }
            <= columns
        )
        self.assertEqual(batch_count, (1,))

    def test_database_without_progress_table_gets_it(self) -> None:
        """진행 시계열 테이블이 없던 DB를 열면 테이블을 만들고 기존 항목 행은 그대로 두는지"""
        legacy_path = f"{self._tmp.name}/legacy_progress.sqlite3"
        with sqlite3.connect(legacy_path) as conn:
            conn.execute(_LEGACY_BATCH_DDL)
            conn.execute(_LEGACY_ITEM_DDL)
            conn.execute(
                "INSERT INTO encode_batch (root_dir, created_at, settings_json, state) "
                "VALUES ('C:/w', 't', '{}', 'open')"
            )
            conn.execute(
                "INSERT INTO encode_item (batch_id, source_path, source_size, source_mtime_ns, plan_json, state, reason)"
                " VALUES (1, 'old.mp4', 100, 1, '{}', 'done', '이전 사유')"
            )
        history = EncodeHistory(legacy_path, sleep=lambda _s: None)
        try:
            self.assertEqual([i.source_path for i in history.list_items(1)], ["old.mp4"])
            self.assertIsNone(history.get_progress_series(1, "old.mp4"))
            history.set_progress_series(1, "old.mp4", '{"points":[[1.0,2.0]]}')
            self.assertEqual(history.get_progress_series(1, "old.mp4"), '{"points":[[1.0,2.0]]}')
        finally:
            history.close()
        with sqlite3.connect(legacy_path) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn(ENCODE_PROGRESS_TABLE, tables)

    def test_reopening_migrated_database_keeps_values(self) -> None:
        """이미 추가된 열이 있는 DB를 다시 열어도 오류 없이 값이 유지됨"""
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4"))
        self.history.update_item(batch_id, "a.mp4", {"early_stop_progress": 0.3})
        self.history.close()
        reopened = EncodeHistory(self.db_path, sleep=lambda _s: None)
        try:
            self.assertEqual(reopened.list_items(batch_id)[0].early_stop_progress, 0.3)
        finally:
            reopened.close()
        self.history = EncodeHistory(self.db_path, sleep=lambda _s: None)


class TestLatestItemLookup(_HistoryCase):
    """원본 경로의 가장 최근 항목 조회"""

    def test_latest_item_uses_the_newest_batch_and_unknown_path_is_none(self) -> None:
        first = self.history.create_batch("C:/work", "{}", _items("a.mp4"))
        self.history.update_item(first, "a.mp4", {"state": EncodeState.FAILED})
        second = self.history.create_batch("C:/work", "{}", _items("a.mp4"))
        row = self.history.latest_item_for_source("a.mp4")
        if row is None:
            self.fail("최근 항목을 읽지 못했습니다")
        self.assertEqual((row.batch_id, row.state), (second, EncodeState.PENDING))
        self.assertIsNone(self.history.latest_item_for_source("missing.mp4"))


class TestProgressSeriesStorage(_HistoryCase):
    """진행 시계열 저장 값의 넣기, 바꾸기, 지우기와 항목이나 배치 삭제 경로의 동반 삭제"""

    def _progress_count(self) -> int:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(f"SELECT COUNT(*) FROM {ENCODE_PROGRESS_TABLE}").fetchone()
        return 0 if row is None else int(row[0])

    def test_set_replaces_the_row_of_the_same_item(self) -> None:
        """같은 항목에 다시 넣으면 행이 늘지 않고 값만 바뀌며, 지우면 없어지는지"""
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4", "b.mp4"))
        self.history.set_progress_series(batch_id, "a.mp4", '{"points":[[1.0,2.0]]}')
        self.history.set_progress_series(batch_id, "a.mp4", '{"points":[[3.0,4.0]]}')
        self.assertEqual(self.history.get_progress_series(batch_id, "a.mp4"), '{"points":[[3.0,4.0]]}')
        self.assertIsNone(self.history.get_progress_series(batch_id, "b.mp4"))
        self.assertEqual(self._progress_count(), 1)
        self.history.delete_progress_series(batch_id, "a.mp4")
        self.assertIsNone(self.history.get_progress_series(batch_id, "a.mp4"))
        self.assertEqual(self._progress_count(), 0)

    def test_delete_batch_removes_its_progress_rows(self) -> None:
        """배치를 지우면 그 배치 항목의 진행 시계열 행도 함께 지우는지"""
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4", "b.mp4"))
        self.history.set_progress_series(batch_id, "a.mp4", "{}")
        self.history.set_progress_series(batch_id, "b.mp4", "{}")
        self.history.delete_batch(batch_id)
        self.assertEqual(self._progress_count(), 0)

    def test_clear_discarded_removes_only_discarded_progress_rows(self) -> None:
        """폐기 정리는 폐기 항목의 진행 시계열만 지우고 다른 상태의 행은 남기는지"""
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4", "b.mp4"))
        self.history.update_item(batch_id, "a.mp4", {"state": EncodeState.DISCARDED})
        self.history.update_item(batch_id, "b.mp4", {"state": EncodeState.DONE})
        self.history.set_progress_series(batch_id, "a.mp4", "{}")
        self.history.set_progress_series(batch_id, "b.mp4", "{}")
        self.assertEqual(self.history.clear_discarded(), 1)
        self.assertIsNone(self.history.get_progress_series(batch_id, "a.mp4"))
        self.assertEqual(self.history.get_progress_series(batch_id, "b.mp4"), "{}")

    def test_clear_completed_history_removes_done_progress_rows(self) -> None:
        """완료 이력 정리는 완료 항목의 진행 시계열만 지우고 대기 항목의 행은 남기는지"""
        batch_id = self.history.create_batch("C:/work", "{}", _items("a.mp4", "b.mp4"))
        self.history.update_item(batch_id, "a.mp4", {"state": EncodeState.DONE})
        self.history.set_progress_series(batch_id, "a.mp4", "{}")
        self.history.set_progress_series(batch_id, "b.mp4", "{}")
        self.assertEqual(self.history.clear_completed_history(), 1)
        self.assertIsNone(self.history.get_progress_series(batch_id, "a.mp4"))
        self.assertEqual(self.history.get_progress_series(batch_id, "b.mp4"), "{}")


class TestScopedHistoryCleanup(_HistoryCase):
    """정리 범위별 폐기 기록과 완료 이력의 건수와 비우기"""

    def setUp(self) -> None:
        super().setUp()
        roots = tempfile.TemporaryDirectory()
        self.addCleanup(roots.cleanup)
        self.root_a = os.path.join(roots.name, "root_dir_a")
        self.root_b = os.path.join(roots.name, "root_dir_b")
        for path in (self.root_a, self.root_b):
            os.makedirs(path, exist_ok=True)

    def _batch(self, root_dir: str, name: str, state: EncodeState) -> int:
        batch_id = self.history.create_batch(
            root_dir,
            "{}",
            [NewItem(source_path=name, source_size=100, source_mtime_ns=1, plan_json="{}")],
        )
        self.history.update_item(batch_id, name, {"state": state})
        return batch_id

    def test_discarded_counts_and_clears_only_given_roots(self) -> None:
        self._batch(self.root_a, "a.mp4", EncodeState.DISCARDED)
        self._batch(self.root_b, "b.mp4", EncodeState.DISCARDED)
        self.assertEqual(self.history.count_discarded([self.root_a]), 1)
        self.assertEqual(self.history.clear_discarded([self.root_a]), 1)
        self.assertEqual(self.history.count_discarded(), 1)
        self.assertEqual(self.history.clear_discarded(), 1)
        self.assertEqual(self.history.count_discarded(), 0)

    def test_completed_history_counts_and_clears_only_done_items(self) -> None:
        batch_a = self._batch(self.root_a, "done_a.mp4", EncodeState.DONE)
        self.history.update_item(batch_a, "done_a.mp4", {"state": EncodeState.DONE})
        pending = self.history.create_batch(
            self.root_a,
            "{}",
            [
                NewItem(source_path="done_b.mp4", source_size=100, source_mtime_ns=1, plan_json="{}"),
                NewItem(source_path="pending.mp4", source_size=100, source_mtime_ns=1, plan_json="{}"),
            ],
        )
        self.history.update_item(pending, "done_b.mp4", {"state": EncodeState.DONE})
        self._batch(self.root_b, "done_c.mp4", EncodeState.DONE)

        self.assertEqual(self.history.count_completed_history(), 3)
        self.assertEqual(self.history.count_completed_history([self.root_a]), 2)
        self.assertEqual(self.history.clear_completed_history([self.root_a]), 2)
        self.assertEqual(self.history.count_completed_history(), 1)
        # - 항목이 남은 배치는 그대로 두고, 완료 항목만 남은 배치는 지움
        self.assertEqual([i.source_path for i in self.history.list_items(pending)], ["pending.mp4"])
        self.assertEqual(self.history.list_items(batch_a), [])
        self.assertEqual(self.history.clear_completed_history(), 1)
        self.assertEqual(self.history.count_completed_history(), 0)
        self.assertEqual(self.history.count_discarded(), 0)

    def test_clear_with_no_matching_rows_is_noop(self) -> None:
        self._batch(self.root_b, "b.mp4", EncodeState.DISCARDED)
        self.assertEqual(self.history.clear_discarded([self.root_a]), 0)
        self.assertEqual(self.history.clear_completed_history([self.root_a]), 0)
        self.assertEqual(self.history.count_discarded(), 1)

    def test_empty_batches_outside_the_cleared_rows_are_kept(self) -> None:
        """이번에 지운 항목이 속한 배치만 빈 배치로 지우고, 그 밖의 빈 배치는 남기는지 검증"""
        emptied = self._batch(self.root_a, "done_a.mp4", EncodeState.DONE)
        untouched_empty = self.history.create_batch(self.root_b, "{}", [])
        already_empty_in_scope = self.history.create_batch(self.root_a, "{}", [])

        self.assertEqual(self.history.clear_completed_history([self.root_a]), 1)
        self.assertEqual(
            sorted(row.batch_id for row in self.history.list_open_batches()),
            sorted([untouched_empty, already_empty_in_scope]),
        )
        self.assertNotEqual(emptied, untouched_empty)
        with sqlite3.connect(self.db_path) as conn:
            remaining = {
                int(row[0]) for row in conn.execute(f"SELECT batch_id FROM {ENCODE_BATCH_TABLE}").fetchall()
            }
        self.assertEqual(remaining, {untouched_empty, already_empty_in_scope})

    def test_absolute_item_paths_of_multi_root_batch_clear_by_their_own_root(self) -> None:
        """작업 폴더가 둘인 배치는 항목 원본 경로가 범위에 드는 행만 지움"""
        source_a = os.path.join(self.root_a, "a.mp4")
        source_b = os.path.join(self.root_b, "b.mp4")
        batch_id = self.history.create_batch(
            format_root_dirs((self.root_a, self.root_b)),
            "{}",
            [
                NewItem(source_path=source_a, source_size=100, source_mtime_ns=1, plan_json="{}"),
                NewItem(source_path=source_b, source_size=100, source_mtime_ns=1, plan_json="{}"),
            ],
        )
        for path in (source_a, source_b):
            self.history.update_item(batch_id, path, {"state": EncodeState.DISCARDED})

        self.assertEqual(self.history.count_discarded([self.root_a]), 1)
        self.assertEqual(self.history.clear_discarded([self.root_a]), 1)
        self.assertEqual([row.source_path for row in self.history.list_items(batch_id)], [source_b])
        self.assertEqual(self.history.count_discarded(), 1)

    def test_subfolder_scope_matches_items_below_that_subfolder(self) -> None:
        """범위로 준 하위 폴더 아래 항목만 지움"""
        sub_dir = os.path.join(self.root_a, "sub")
        os.makedirs(sub_dir, exist_ok=True)
        inside = os.path.join(sub_dir, "inside.mp4")
        outside = os.path.join(self.root_a, "outside.mp4")
        batch_id = self.history.create_batch(
            self.root_a,
            "{}",
            [
                NewItem(source_path=inside, source_size=100, source_mtime_ns=1, plan_json="{}"),
                NewItem(source_path=outside, source_size=100, source_mtime_ns=1, plan_json="{}"),
            ],
        )
        for path in (inside, outside):
            self.history.update_item(batch_id, path, {"state": EncodeState.DISCARDED})

        self.assertEqual(self.history.count_discarded([sub_dir]), 1)
        self.assertEqual(self.history.clear_discarded([sub_dir]), 1)
        self.assertEqual([row.source_path for row in self.history.list_items(batch_id)], [outside])


class _CommitRollbackFailConnection:
    """COMMIT과 ROLLBACK이 함께 실패해 트랜잭션이 남는 연결 대역"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn: sqlite3.Connection = conn
        self.closed: bool = False

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        if sql == "COMMIT":
            raise sqlite3.IntegrityError("commit failed")
        if sql == "ROLLBACK":
            raise sqlite3.OperationalError("rollback failed")
        return self._conn.execute(sql, parameters)

    def executemany(self, sql: str, parameters: Iterable[Any]) -> sqlite3.Cursor:
        return self._conn.executemany(sql, parameters)

    def close(self) -> None:
        self.closed = True
        self._conn.close()


class _LockedRollbackFailConnection:
    """첫 쓰기에서 잠금 오류를 내고 ROLLBACK도 실패해 트랜잭션이 남는 연결 대역"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn: sqlite3.Connection = conn
        self.closed: bool = False
        self._failed_write: bool = False

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        if sql == "ROLLBACK":
            raise sqlite3.OperationalError("rollback failed")
        if not self._failed_write and sql.lstrip().upper().startswith("INSERT"):
            self._failed_write = True
            raise sqlite3.OperationalError("database is locked")
        return self._conn.execute(sql, parameters)

    def executemany(self, sql: str, parameters: Iterable[Any]) -> sqlite3.Cursor:
        return self._conn.executemany(sql, parameters)

    def close(self) -> None:
        self.closed = True
        self._conn.close()


class TestTransactionRecovery(_HistoryCase):
    """공용 트랜잭션 롤백과 더티 연결 폐기 뒤 같은 스레드 재쓰기"""

    def test_write_exception_rolls_back_and_keeps_connection_clean(self) -> None:
        """본문 예외는 롤백되고 연결은 트랜잭션 없이 다음 쓰기에 다시 쓰임"""
        self.assertEqual(self.history.list_open_batches(), [])
        with sqlite3.connect(self.db_path) as setup:
            setup.execute(
                f"CREATE TRIGGER fail_item BEFORE INSERT ON {ENCODE_ITEM_TABLE} "
                "BEGIN SELECT RAISE(ABORT, 'boom'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.history.create_batch(self._tmp.name, "{}", _items("a.mp4"))
        self.assertEqual(self.history.list_open_batches(), [])
        self.assertFalse(self.history._connection().in_transaction)
        with sqlite3.connect(self.db_path) as setup:
            setup.execute("DROP TRIGGER fail_item")
        batch_id = self.history.create_batch(self._tmp.name, "{}", _items("a.mp4"))
        self.assertEqual([row.batch_id for row in self.history.list_open_batches()], [batch_id])

    def test_commit_and_rollback_failure_discards_dirty_connection_and_next_write_succeeds(self) -> None:
        """COMMIT 실패 뒤 ROLLBACK까지 실패하면 연결을 빼고 닫아 다음 쓰기가 새 연결로 성공"""
        wrappers: list[_CommitRollbackFailConnection] = []
        opened: list[sqlite3.Connection] = []
        real_connect = sqlite3.connect

        def _connect(path: str, **kwargs: Any) -> object:
            conn = real_connect(path, **kwargs)
            opened.append(conn)
            if not wrappers:
                wrapper = _CommitRollbackFailConnection(conn)
                wrappers.append(wrapper)
                return wrapper
            return conn

        with mock.patch.object(encode_history.sqlite3, "connect", side_effect=_connect):
            with (
                self.assertLogs("src.service.sql_transaction", level="WARNING"),
                self.assertLogs("src.service.encode.encode_history", level="WARNING"),
                self.assertRaises(sqlite3.IntegrityError),
            ):
                self.history.create_batch(self._tmp.name, "{}", _items("a.mp4"))
            self.assertEqual(len(wrappers), 1)
            self.assertTrue(wrappers[0].closed)
            self.assertEqual(self.history.list_open_batches(), [])
            batch_id = self.history.create_batch(self._tmp.name, "{}", _items("b.mp4"))
            self.assertEqual([row.batch_id for row in self.history.list_open_batches()], [batch_id])
            self.assertEqual(len(opened), 2)
            self.assertFalse(opened[1].in_transaction)

    def test_locked_failure_in_transaction_retries_on_fresh_connection(self) -> None:
        """잠금 오류와 롤백 실패로 트랜잭션이 남은 연결은 닫고 같은 호출의 재시도가 새 연결로 성공"""
        wrappers: list[_LockedRollbackFailConnection] = []
        opened: list[sqlite3.Connection] = []
        real_connect = sqlite3.connect

        def _connect(path: str, **kwargs: Any) -> object:
            conn = real_connect(path, **kwargs)
            opened.append(conn)
            if not wrappers:
                wrapper = _LockedRollbackFailConnection(conn)
                wrappers.append(wrapper)
                return wrapper
            return conn

        with mock.patch.object(encode_history.sqlite3, "connect", side_effect=_connect):
            with (
                self.assertLogs("src.service.sql_transaction", level="WARNING"),
                self.assertLogs("src.service.encode.encode_history", level="WARNING"),
            ):
                batch_id = self.history.create_batch(self._tmp.name, "{}", _items("a.mp4"))
            self.assertEqual(len(wrappers), 1)
            self.assertTrue(wrappers[0].closed)
            self.assertEqual(len(opened), 2)
            self.assertFalse(opened[1].in_transaction)
            self.assertEqual([row.batch_id for row in self.history.list_open_batches()], [batch_id])


if __name__ == "__main__":
    unittest.main(verbosity=2)

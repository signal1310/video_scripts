"""공용 트랜잭션 컨텍스트의 커밋, 롤백 동작을 검증"""

import logging
import os
import sqlite3
import tempfile
import threading
import unittest
from typing import Any, cast

from src.service.sql_transaction import discard_dirty_connection, transaction


class _RollbackFailingConnection:
    """ROLLBACK만 실패하는 연결 대역. 정리 실패 때 원래 예외가 남는지 확인"""

    rollback_attempts: int = 0

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn: sqlite3.Connection = conn

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        if sql == "ROLLBACK":
            type(self).rollback_attempts += 1
            raise sqlite3.OperationalError("rollback failed")
        return self._conn.execute(sql, parameters)


class FailedCommitRollbackTests(unittest.TestCase):
    """COMMIT 때만 외래 키 검사가 실패하는 파일 DB"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = os.path.join(tmp.name, "cache.sqlite3")
        self.conn = self._connect()
        self.addCleanup(self.conn.close)
        self.conn.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        self.conn.execute("INSERT INTO parent (id) VALUES (1)")
        self.conn.execute(
            "CREATE TABLE child (id INTEGER PRIMARY KEY,"
            " parent_id INTEGER REFERENCES parent (id) DEFERRABLE INITIALLY DEFERRED)"
        )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _child_ids(self, conn: sqlite3.Connection) -> list[int]:
        return [int(row[0]) for row in conn.execute("SELECT id FROM child ORDER BY id")]

    def test_failed_commit_rolls_back_and_keeps_the_connection_usable(self) -> None:
        other = self._connect()
        self.addCleanup(other.close)
        with self.assertRaises(sqlite3.IntegrityError), transaction(self.conn):
            self.conn.execute("INSERT INTO child (id, parent_id) VALUES (10, 1)")
            # - 본문은 성공하고 COMMIT 때만 외래 키 검사가 실패함
            self.conn.execute("INSERT INTO child (id, parent_id) VALUES (11, 999)")
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(self._child_ids(self.conn), [])
        self.assertEqual(self._child_ids(other), [])
        with transaction(self.conn):
            self.conn.execute("INSERT INTO child (id, parent_id) VALUES (12, 1)")
        self.assertEqual(self._child_ids(other), [12])

    def test_failed_nested_begin_keeps_the_outer_write(self) -> None:
        self.conn.execute("BEGIN IMMEDIATE")
        self.conn.execute("INSERT INTO child (id, parent_id) VALUES (10, 1)")
        with self.assertRaises(sqlite3.OperationalError), transaction(self.conn):
            self.fail("이미 열린 트랜잭션에서 중첩 BEGIN이 성공하면 안 됨")
        self.assertTrue(self.conn.in_transaction)
        self.conn.execute("COMMIT")
        self.assertEqual(self._child_ids(self.conn), [10])

    def test_rollback_failure_keeps_the_original_cause_and_logs_cleanup_error(self) -> None:
        _RollbackFailingConnection.rollback_attempts = 0
        failing = cast("sqlite3.Connection", _RollbackFailingConnection(self.conn))
        cause = RuntimeError("body failed")
        with (
            self.assertLogs("src.service.sql_transaction", "WARNING"),
            self.assertRaises(RuntimeError) as caught,
            transaction(failing),
        ):
            self.conn.execute("INSERT INTO child (id, parent_id) VALUES (10, 1)")
            raise cause
        self.assertIs(caught.exception, cause)
        self.assertEqual(_RollbackFailingConnection.rollback_attempts, 1)
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()

    def test_failed_commit_with_failed_rollback_keeps_the_commit_error(self) -> None:
        _RollbackFailingConnection.rollback_attempts = 0
        failing = cast("sqlite3.Connection", _RollbackFailingConnection(self.conn))
        with (
            self.assertLogs("src.service.sql_transaction", "WARNING"),
            self.assertRaises(sqlite3.IntegrityError),
            transaction(failing),
        ):
            self.conn.execute("INSERT INTO child (id, parent_id) VALUES (10, 1)")
            self.conn.execute("INSERT INTO child (id, parent_id) VALUES (11, 999)")
        self.assertEqual(_RollbackFailingConnection.rollback_attempts, 1)
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()


class TransactionTests(unittest.TestCase):
    """BEGIN IMMEDIATE 트랜잭션 컨텍스트"""

    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(self.conn.close)
        self.conn.execute("CREATE TABLE t (v INTEGER)")

    def _values(self) -> list[int]:
        return [int(row[0]) for row in self.conn.execute("SELECT v FROM t")]

    def _in_transaction(self) -> bool:
        return self.conn.in_transaction

    def test_commits_when_the_block_succeeds(self) -> None:
        with transaction(self.conn):
            self.assertTrue(self._in_transaction())
            self.conn.execute("INSERT INTO t (v) VALUES (1)")
        self.assertFalse(self._in_transaction())
        self.assertEqual(self._values(), [1])

    def test_rolls_back_when_the_block_raises(self) -> None:
        with self.assertRaises(RuntimeError), transaction(self.conn):
            self.conn.execute("INSERT INTO t (v) VALUES (1)")
            raise RuntimeError("stop")
        self.assertFalse(self._in_transaction())
        self.assertEqual(self._values(), [])

    def test_nested_begin_immediate_is_rejected(self) -> None:
        with transaction(self.conn), self.assertRaises(sqlite3.OperationalError):
            self.conn.execute("BEGIN IMMEDIATE")


class _FakeConnection:
    """트랜잭션 상태와 닫기 결과를 지정하는 연결 대역"""

    def __init__(self, *, in_transaction: bool, close_error: Exception | None = None) -> None:
        self._in_transaction: bool = in_transaction
        self._close_error: Exception | None = close_error
        self.closed: bool = False

    @property
    def in_transaction(self) -> bool:
        return self._in_transaction

    def close(self) -> None:
        self.closed = True
        if self._close_error is not None:
            raise self._close_error


class DiscardDirtyConnectionTests(unittest.TestCase):
    """실패한 작업의 더티 연결 폐기 규칙"""

    def _connections(self, conn: _FakeConnection | None) -> dict[int, sqlite3.Connection]:
        connections: dict[int, sqlite3.Connection] = {}
        if conn is not None:
            connections[threading.get_ident()] = cast("sqlite3.Connection", conn)
        return connections

    def test_missing_or_clean_connection_is_left_alone(self) -> None:
        log = logging.getLogger("test.discard.clean")
        lock = threading.Lock()
        missing = self._connections(None)
        with self.assertNoLogs(log, level="WARNING"):
            discard_dirty_connection(missing, lock, log=log, label="테스트 DB")
        clean = _FakeConnection(in_transaction=False)
        connections = self._connections(clean)
        with self.assertNoLogs(log, level="WARNING"):
            discard_dirty_connection(connections, lock, log=log, label="테스트 DB")
        self.assertFalse(clean.closed)
        self.assertEqual(len(connections), 1)

    def test_dirty_connection_is_removed_closed_and_logged(self) -> None:
        log = logging.getLogger("test.discard.dirty")
        lock = threading.Lock()
        dirty = _FakeConnection(in_transaction=True)
        connections = self._connections(dirty)
        with self.assertLogs(log, level="WARNING") as captured:
            discard_dirty_connection(connections, lock, log=log, label="테스트 DB")
        self.assertTrue(dirty.closed)
        self.assertEqual(connections, {})
        self.assertIn("테스트 DB 연결이 트랜잭션에 남아 닫고 다음 작업에서 새로 연결합니다", captured.output[0])

    def test_close_failure_is_removed_and_logged(self) -> None:
        log = logging.getLogger("test.discard.close")
        lock = threading.Lock()
        dirty = _FakeConnection(in_transaction=True, close_error=sqlite3.OperationalError("close failed"))
        connections = self._connections(dirty)
        with self.assertLogs(log, level="WARNING") as captured:
            discard_dirty_connection(connections, lock, log=log, label="테스트 DB")
        self.assertTrue(dirty.closed)
        self.assertEqual(connections, {})
        self.assertTrue(any("연결을 닫지 못했습니다: close failed" in line for line in captured.output))


if __name__ == "__main__":
    unittest.main()

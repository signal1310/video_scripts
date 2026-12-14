"""분석 캐시 스키마 정의 및 마이그레이션 단위 테스트"""

import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from typing import Any

from src.service.analysis_store_schema import (
    ANALYSIS_TABLE_NAME,
    LEGACY_KEY_COLUMN_NAMES,
    LEGACY_TABLE_NAME,
    LOCATION_KEY_COLUMN_NAMES,
    LOCATION_TABLE_NAME,
    SCHEMA_VERSION,
    ensure_schema,
    expected_table_info,
)


class TestAnalysisStoreSchema(unittest.TestCase):
    """스키마 생성과 버전 기록이 기대 구조와 일치하는지 검증"""

    def test_ensure_schema_creates_all_tables_and_user_version(self) -> None:
        conn = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(conn.close)
        ensure_schema(conn)

        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        self.assertEqual(version, SCHEMA_VERSION)

        actual = [
            (str(r[1]), str(r[2]).upper(), bool(r[3]), int(r[5]))
            for r in conn.execute(f"PRAGMA table_info({ANALYSIS_TABLE_NAME})").fetchall()
        ]
        self.assertEqual(sorted(actual), sorted(expected_table_info()))

        legacy_pk = [
            str(r[1])
            for r in sorted(
                (r for r in conn.execute(f"PRAGMA table_info({LEGACY_TABLE_NAME})").fetchall() if r[5] > 0),
                key=lambda r: int(r[5]),
            )
        ]
        self.assertEqual(legacy_pk, list(LEGACY_KEY_COLUMN_NAMES))

        location_pk = [
            str(r[1])
            for r in sorted(
                (r for r in conn.execute(f"PRAGMA table_info({LOCATION_TABLE_NAME})").fetchall() if r[5] > 0),
                key=lambda r: int(r[5]),
            )
        ]
        self.assertEqual(location_pk, list(LOCATION_KEY_COLUMN_NAMES))

    def test_ensure_schema_uses_lock_free_fast_path_under_write_lock(self) -> None:
        """현재 버전의 DB를 다른 연결이 쓰기 잠금으로 쥔 동안에도 ensure_schema가 대기 없이 반환"""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db_path = os.path.join(tmp, "cache.sqlite3")
        setup = sqlite3.connect(db_path, isolation_level=None)
        self.addCleanup(setup.close)
        setup.execute("PRAGMA journal_mode = WAL")
        ensure_schema(setup)

        blocker = sqlite3.connect(db_path, isolation_level=None, timeout=0.01)
        self.addCleanup(blocker.close)
        blocker.execute("BEGIN IMMEDIATE")

        fast = sqlite3.connect(db_path, isolation_level=None, timeout=0.01)
        self.addCleanup(fast.close)
        start = time.monotonic()
        ensure_schema(fast)
        elapsed = time.monotonic() - start
        blocker.execute("ROLLBACK")
        self.assertLess(elapsed, 1.0)

    def test_ensure_schema_repairs_older_version(self) -> None:
        """user_version이 옛 값이면 빠른 경로를 지나 트랜잭션 경로로 복구하고 현재 버전으로 맞춤"""
        conn = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(conn.close)
        ensure_schema(conn)
        conn.execute("PRAGMA user_version = 0")
        ensure_schema(conn)
        self.assertEqual(int(conn.execute("PRAGMA user_version").fetchone()[0]), SCHEMA_VERSION)

    def test_ensure_schema_recreates_missing_aux_table(self) -> None:
        """보조 표가 없으면 빠른 경로를 지나 트랜잭션 경로가 다시 만듦"""
        conn = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(conn.close)
        ensure_schema(conn)
        conn.execute(f"DROP TABLE {LOCATION_TABLE_NAME}")
        ensure_schema(conn)
        rows = conn.execute(f"PRAGMA table_info({LOCATION_TABLE_NAME})").fetchall()
        self.assertTrue(rows)

    def test_reopening_an_older_database_twice_keeps_the_same_schema_and_rows(self) -> None:
        """옛 버전으로 남은 DB를 다시 열어도 표 구성, 버전, 위치 행이 두 번째에도 같음"""
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db_path = os.path.join(tmp, "cache.sqlite3")
        setup = sqlite3.connect(db_path, isolation_level=None)
        ensure_schema(setup)
        setup.execute(
            f"INSERT INTO {LOCATION_TABLE_NAME} VALUES ('vol:0011', 'videos/a.mp4', 100, 1, 'fp')"
        )
        setup.execute("PRAGMA user_version = 0")
        setup.close()

        def _snapshot() -> tuple[int, list[tuple[Any, ...]], list[tuple[Any, ...]]]:
            conn = sqlite3.connect(db_path, isolation_level=None)
            try:
                ensure_schema(conn)
                version = int(conn.execute("PRAGMA user_version").fetchone()[0])
                schema = [
                    tuple(row)
                    for row in conn.execute(
                        "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
                    ).fetchall()
                ]
                rows = [tuple(row) for row in conn.execute(f"SELECT * FROM {LOCATION_TABLE_NAME}").fetchall()]
            finally:
                conn.close()
            return version, schema, rows

        first = _snapshot()
        second = _snapshot()
        self.assertEqual(first, second)
        self.assertEqual(first[0], SCHEMA_VERSION)
        self.assertEqual(first[2], [("vol:0011", "videos/a.mp4", 100, 1, "fp")])


if __name__ == "__main__":
    unittest.main()

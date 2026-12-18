"""화질 분석 결과 캐시 저장소의 저장, 조회, 영상별 지정과 정리 범위 검증"""

import ast
import inspect
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, cast
from unittest.mock import patch

from src.core import workspace_paths as paths_module
from src.core.analysis.file_fingerprint import compute_fingerprint
from src.core.analysis.frame_crop_region import ActiveRegion
from src.core.models import ActiveFrame, VideoProps
from src.service.analysis_probe_repository import StoredEntry
from src.service.analysis_store import AnalysisStore
from src.service.analysis_store_schema import ANALYSIS_TABLE_NAME
from src.service.frame_analysis.frame_analysis_record import FrameAnalysisRecord
from src.service.frame_analysis.frame_analysis_schema import (
    FRAME_ANALYSIS_CROP_TABLE,
    FRAME_ANALYSIS_LEGACY_TABLE,
    FRAME_ANALYSIS_MANUAL_FRAME_TABLE,
    FRAME_ANALYSIS_TABLE,
    FRAME_ANALYSIS_VR_TABLE,
    computed_fingerprint,
    prepare_cache_tables,
)
from src.service.frame_analysis.frame_analysis_store import FrameAnalysisStore
from src.service.frame_analysis.frame_designation_repository import FrameDesignationRepository
from src.service.frame_analysis.frame_record_repository import FrameRecordRepository
from src.service.frame_analysis.frame_store_connections import FrameStoreConnections
from src.service.frame_override_rows import (
    review_region_box,
    validated_crop_exclusion_rows,
    validated_manual_rows,
)
from src.service.sqlite_connection import SQLITE_BUSY_TIMEOUT_SEC, is_locked_error
from tests._frame_analysis_fakes import make_frame_record

# - 파일 수정 시각을 테스트가 직접 정해, 쓰기 순서나 파일 시스템 시계 정밀도에 기대지 않음
SHARED_MTIME_NS: int = 1_600_000_000_000_000_000
MANUAL_TRANSACTION_KEYWORDS: frozenset[str] = frozenset({"BEGIN", "COMMIT", "ROLLBACK"})
CONNECTION_NAMES: frozenset[str] = frozenset({"conn", "connection"})


def _is_connection(node: ast.expr) -> bool:
    """`conn`, `self.connection()`처럼 SQLite 연결을 가리키는 이름의 식인지 판정"""
    if isinstance(node, ast.Call):
        node = node.func
    name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""
    return name.lstrip("_") in CONNECTION_NAMES


def _manual_transaction_calls(source: str) -> list[str]:
    """소스에서 수동 트랜잭션을 실행하는 호출 목록

    - `execute("BEGIN")`처럼 문자열 상수로 실행하는 호출과 연결의 `commit()`/`rollback()` 직접 호출을 찾음
    - 따옴표 종류와 줄바꿈에 기대지 않도록 문자열 상수를 AST에서 읽고, 첫 단어만 키워드로 판정해 뒤에 붙는 세미콜론과 주석을 뺌
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute):
            continue
        if func.attr in ("commit", "rollback") and _is_connection(func.value):
            found.append(f"{func.attr}()")
            continue
        if func.attr != "execute" or not node.args:
            continue
        sql = node.args[0]
        if not isinstance(sql, ast.Constant) or not isinstance(sql.value, str):
            continue
        head = re.match(r"\s*(\w+)", sql.value)
        if head and head.group(1).upper() in MANUAL_TRANSACTION_KEYWORDS:
            found.append(sql.value.strip())
    return found


class _InjectedFailureConnection:
    """지정한 SQL이 나오면 sqlite3 오류를 한 번 주입하는 연결 대역

    - sqlite trace callback은 예외를 호출자로 올리지 않아 실패 주입에 쓸 수 없으므로, 저장소가 재사용하는
      연결 자리에 이 대역을 넣어 문장 단위로 실패시킴
    - `occurrence`번째로 일치하는 문장에서 한 번만 실패하고, 이후로는 원래 연결에 그대로 넘김
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        fail_prefix: str,
        occurrence: int = 1,
        message: str = "주입한 쓰기 실패",
        always: bool = False,
    ) -> None:
        self._conn = conn
        self._fail_prefix = fail_prefix
        self._remaining = occurrence
        self._message = message
        self._always = always
        self.statements: list[str] = []

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        self._note(sql)
        return self._conn.execute(sql, parameters)

    def executemany(self, sql: str, parameters: Any) -> sqlite3.Cursor:
        self._note(sql)
        return self._conn.executemany(sql, parameters)

    def _note(self, sql: str) -> None:
        self.statements.append(sql)
        if self._remaining <= 0 or not sql.startswith(self._fail_prefix):
            return
        if self._always:
            raise sqlite3.OperationalError(self._message)
        self._remaining -= 1
        if self._remaining == 0:
            raise sqlite3.OperationalError(self._message)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class _CommitAndRollbackFailureConnection:
    """COMMIT과 ROLLBACK이 모두 실패해 트랜잭션을 남기는 연결 대역"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        if sql in ("COMMIT", "ROLLBACK"):
            raise sqlite3.OperationalError("트랜잭션 정리 실패")
        return self._conn.execute(sql, parameters)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class _RowPreDeletingConnection:
    """지정한 DELETE가 실행되기 직전에 대응하는 행을 먼저 지워 실제 삭제 행 수가 줄어드는 연결 대역

    - 조회 결과와 실제 삭제 사이에 행이 사라진 경우를 재현해, 보고 건수가 조회 목록이 아니라
      실제 삭제 행 수인지 검증함
    - 삭제 문장 접두사마다 한 번만 행을 먼저 지움
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        removals: Mapping[str, tuple[str, Sequence[object]]],
    ) -> None:
        self._conn = conn
        self._removals = dict(removals)

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        for prefix in list(self._removals):
            if sql.startswith(prefix):
                removal_sql, removal_parameters = self._removals.pop(prefix)
                self._conn.execute(removal_sql, removal_parameters)
                break
        return self._conn.execute(sql, parameters)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class _StoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_dir = tmp.name
        self.db_path = os.path.join(tmp.name, "video_cache.sqlite3")
        self.store = FrameAnalysisStore(self.db_path)
        self.addCleanup(self.store.close)

    def _install_failure(
        self,
        *,
        prefix: str,
        occurrence: int = 1,
        message: str = "주입한 쓰기 실패",
    ) -> _InjectedFailureConnection:
        """저장소가 다음부터 재사용하는 연결을 실패 주입 대역으로 교체"""
        real = self.store._connections.connection()
        proxy = _InjectedFailureConnection(real, fail_prefix=prefix, occurrence=occurrence, message=message)
        self.store._connections.connections[threading.get_ident()] = cast("sqlite3.Connection", proxy)
        return proxy

    def _install_transaction_cleanup_failure(self) -> None:
        """저장소가 다음부터 재사용하는 연결을 COMMIT과 ROLLBACK이 모두 실패하는 대역으로 교체"""
        real = self.store._connections.connection()
        proxy = _CommitAndRollbackFailureConnection(real)
        self.store._connections.connections[threading.get_ident()] = cast("sqlite3.Connection", proxy)

    def _rows(self, sql: str, parameters: Sequence[object] = ()) -> list[tuple[object, ...]]:
        conn = sqlite3.connect(self.db_path)
        try:
            return conn.execute(sql, parameters).fetchall()
        finally:
            conn.close()

    def _insert_legacy_row(self, *, filename: str, size: int, mtime: int) -> None:
        self.store.count()
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                f"INSERT INTO {FRAME_ANALYSIS_LEGACY_TABLE} "
                "(filename, filesize_bytes, mtime_ns, active_width, active_height, active_x, active_y,"
                " has_black_bars, metric_used, vmaf_model, tier_scores_json, candidate_tier,"
                " valid_segments, total_segments, unmeasurable, is_vr_protected, measured_at,"
                " analysis_version, margins_vary, dark_outliers_ignored, crop_scan_failed)"
                " VALUES (?, ?, ?, 720, 1080, 600, 0, 1, 'vmaf', 'vmaf_v0.6.1', '[]', NULL,"
                " 9, 9, 0, 0, '2026-01-01T00:00:00Z', 202, 0, 0, 0)",
                (filename, size, mtime),
            )
            conn.commit()
        finally:
            conn.close()


class TestFrameCacheOwnership(_StoreTestCase):
    """내용 행의 정리 범위 판정이 지금 파일의 내용 키를 따르는지 검증"""

    def _make_video(self, root: str, name: str, payload: bytes) -> str:
        os.makedirs(root, exist_ok=True)
        path = os.path.join(root, name)
        with open(path, "wb") as handle:
            handle.write(payload)
        return path

    def _record_for_file(self, path: str) -> FrameAnalysisRecord:
        stat = os.stat(path)
        fingerprint = compute_fingerprint(path, stat.st_size)
        return make_frame_record(
            os.path.basename(path),
            size=stat.st_size,
            mtime=stat.st_mtime_ns,
            fingerprint=fingerprint,
        )

    def test_moved_row_counts_and_clears_for_new_root_only(self) -> None:
        """A에서 분석한 행을 B로 옮기면 B에서만 세고 지우며, A에서는 세지 않음"""
        root_a = os.path.join(self.tmp_dir, "A")
        root_b = os.path.join(self.tmp_dir, "B")
        path = self._make_video(root_a, "clip.mp4", b"payload-a")
        record = self._record_for_file(path)
        self.store.save(record)
        os.makedirs(root_b, exist_ok=True)
        moved = os.path.join(root_b, "clip.mp4")
        os.rename(path, moved)

        self.assertEqual(self.store.count_for_roots([root_b]), 1)
        self.assertEqual(self.store.count_for_roots([root_a]), 0)
        self.assertEqual(self.store.clear_for_roots([root_a]), 0)
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self.store.clear_for_roots([root_b]), 1)
        self.assertEqual(self.store.count(), 0)

    def test_row_still_under_root_a_is_untouched_by_clearing_b(self) -> None:
        """A에 still 있는 파일의 행은 B를 지워도 남고, A를 지울 때만 지워짐"""
        root_a = os.path.join(self.tmp_dir, "A")
        root_b = os.path.join(self.tmp_dir, "B")
        path = self._make_video(root_a, "stay.mp4", b"payload-b")
        record = self._record_for_file(path)
        self.store.save(record)

        self.assertEqual(self.store.clear_for_roots([root_b]), 0)
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self.store.count_for_roots([root_a]), 1)
        self.assertEqual(self.store.clear_for_roots([root_a]), 1)
        self.assertEqual(self.store.count(), 0)


class TestFrameAnalysisStore(_StoreTestCase):
    """캐시 저장소의 저장, 조회, 분석 캐시와의 독립성 검증"""

    def test_save_and_load_roundtrip(self) -> None:
        record = make_frame_record("clip.mp4")
        self.store.save(record)
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(
            self.store.load_many([record.content_key]), {record.content_key: record}
        )
        loaded = next(iter(self.store.load_many([record.content_key]).values()))
        self.assertEqual(loaded.active_region.to_active_frame(), ActiveFrame(720, 1080, 600, 0))
        self.assertEqual(self.store.db_path, self.db_path)

    def test_load_many_without_keys_or_matches(self) -> None:
        self.assertEqual(self.store.load_many([]), {})
        self.assertEqual(self.store.load_many([(1, "missing")]), {})

    def test_same_content_under_two_names_shares_one_row(self) -> None:
        """이름이 달라도 내용 키가 같으면 한 행을 쓰고, 나중에 저장한 대표 파일명을 남김"""
        first = make_frame_record("a.mp4", fingerprint="a" * 32)
        self.store.save(first)
        self.store.save(replace(make_frame_record("b.mp4", fingerprint="a" * 32)))
        self.assertEqual(self.store.count(), 1)
        key = first.content_key
        self.assertEqual(self.store.load_many([key])[key].filename, "b.mp4")

    def test_same_name_size_and_mtime_with_different_content_stays_separate(self) -> None:
        """이름, 크기, 수정 시각이 같아도 내용이 다르면 다른 행으로 분리해 각자의 활성 화면을 남김

        - 같은 폴더가 아닌 두 영상이 한 행을 공유하면 두 번째 영상이 첫 번째의 활성 화면으로 잘림
        """
        first = make_frame_record("a.mp4", fingerprint="a" * 32)
        second = replace(
            make_frame_record("b.mp4", fingerprint="b" * 32),
            active_width=1920,
            active_height=1080,
            active_x=0,
            active_y=140,
        )
        self.store.save(first)
        self.store.save(second)
        self.assertEqual(self.store.count(), 2)
        loaded = self.store.load_many([first.content_key, second.content_key])
        self.assertEqual(loaded[first.content_key].active_region.width, 720)
        self.assertEqual(loaded[second.content_key].active_region.y, 140)

    def test_analysis_store_clear_keeps_frame_cache(self) -> None:
        self.store.save(make_frame_record("clip.mp4"))
        analysis = AnalysisStore(self.db_path)
        self.addCleanup(analysis.close)
        self.assertEqual(analysis.clear(), 0)
        self.assertEqual(analysis.fetch_by_names(["clip.mp4"]), [])
        self.assertEqual(self.store.count(), 1)

    def test_analysis_schema_recreation_keeps_frame_cache(self) -> None:
        self.store.save(make_frame_record("clip.mp4"))
        conn = sqlite3.connect(self.db_path)
        conn.execute(f"DROP TABLE IF EXISTS {ANALYSIS_TABLE_NAME}")
        conn.commit()
        conn.close()
        analysis = AnalysisStore(self.db_path)
        self.addCleanup(analysis.close)
        self.assertEqual(analysis.count(), 0)
        self.assertEqual(self.store.count(), 1)

    def test_close_then_reuse_reconnects(self) -> None:
        self.store.save(make_frame_record("clip.mp4"))
        self.store.close()
        self.assertEqual(self.store.count(), 1)

    def test_locked_error_detection(self) -> None:
        self.assertTrue(is_locked_error(sqlite3.OperationalError("database is locked")))
        self.assertTrue(is_locked_error(sqlite3.OperationalError("database table is busy")))
        self.assertFalse(is_locked_error(sqlite3.OperationalError("disk I/O error")))

    def test_vr_override_roundtrip_and_cache_invalidation(self) -> None:
        """수동 VR 보호 저장, 조회, 해제와 캐시 삭제를 검증"""
        self.store.save(make_frame_record("clip.mp4"))
        self.store.set_vr_override(source_path="C:/work/clip.mp4", filename="clip.mp4", manual_vr=True)
        self.assertEqual(self.store.load_vr_overrides(["C:/work/clip.mp4"]), frozenset({"C:/work/clip.mp4"}))
        self.assertEqual(self.store.count(), 0)
        self.store.set_vr_override(source_path="C:/work/clip.mp4", filename="clip.mp4", manual_vr=False)
        self.assertEqual(self.store.load_vr_overrides(["C:/work/clip.mp4"]), frozenset())
        self.assertEqual(self.store.load_vr_overrides([]), frozenset())


    def _write_legacy_table(self, *, with_margins: bool) -> None:
        """옛 파일명 키 화질 분석 표 한 행을 만듬"""
        extra = ", margins_vary INTEGER NOT NULL DEFAULT 0" if with_margins else ""
        values = (
            "('clip.mp4', 100, 1, 720, 1080, 600, 0, 1, 'vmaf', 'vmaf_v0.6.1', '[]', NULL, "
            "9, 9, 0, 0, '2026-01-01T00:00:00Z', 202" + (", 1)" if with_margins else ")")
        )
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE frame_analysis_cache ("
            "filename TEXT NOT NULL, filesize_bytes INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, "
            "active_width INTEGER NOT NULL, active_height INTEGER NOT NULL, active_x INTEGER NOT NULL, "
            "active_y INTEGER NOT NULL, has_black_bars INTEGER NOT NULL, metric_used TEXT NOT NULL, "
            "vmaf_model TEXT NOT NULL, tier_scores_json TEXT NOT NULL, candidate_tier TEXT, "
            "valid_segments INTEGER NOT NULL, total_segments INTEGER NOT NULL, "
            "unmeasurable INTEGER NOT NULL, is_vr_protected INTEGER NOT NULL, measured_at TEXT NOT NULL, "
            "analysis_version INTEGER NOT NULL" + extra + ", "
            "PRIMARY KEY (filename, filesize_bytes, mtime_ns)"
            ") WITHOUT ROWID"
        )
        conn.execute(f"INSERT INTO frame_analysis_cache VALUES {values}")
        conn.commit()
        conn.close()
        # - 지금 연결이 이전에 표를 만들지 않았을 수 있으므로 옛 표를 쓴 뒤 열어 마이그레이션을 태움
        self.store.count()

    def test_old_filename_key_table_is_kept_until_its_file_is_known(self) -> None:
        """옛 파일명 키 행은 지문을 알기 전까지 버리지 않고 옛 키 표에 남김"""
        self._write_legacy_table(with_margins=False)
        self.assertEqual(self.store.count(), 1)
        conn = sqlite3.connect(self.db_path)
        stored = conn.execute(
            f"SELECT filename, filesize_bytes, mtime_ns, fingerprint FROM {FRAME_ANALYSIS_LEGACY_TABLE}"
        ).fetchall()
        conn.close()
        self.assertEqual(stored, [("clip.mp4", 100, 1, None)])
        self.assertEqual(self.store.load_many([(100, make_frame_record("clip.mp4").fingerprint)]), {})

    def test_old_filename_key_row_moves_when_the_file_is_found(self) -> None:
        """같은 폴더의 파일을 찾으면 지문을 채워 내용 행으로 옮기고 옛 행을 지움"""
        clip = os.path.join(self.tmp_dir, "clip.mp4")
        with open(clip, "wb") as handle:
            handle.write(b"c" * 100)
        stat = os.stat(clip)
        self._write_legacy_table(with_margins=False)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            f"UPDATE {FRAME_ANALYSIS_LEGACY_TABLE} SET filesize_bytes = ?, mtime_ns = ?",
            (stat.st_size, stat.st_mtime_ns),
        )
        conn.commit()
        conn.close()
        key = ("clip.mp4", stat.st_size, stat.st_mtime_ns)
        fingerprint = compute_fingerprint(clip, stat.st_size)
        self.assertEqual(self.store.resolve_content_keys([(key, clip)]), {key: fingerprint})
        self.assertEqual(self.store.count(), 1)
        loaded = self.store.load_many([(stat.st_size, fingerprint)])
        self.assertEqual(loaded[(stat.st_size, fingerprint)].filename, "clip.mp4")
        conn = sqlite3.connect(self.db_path)
        remaining = conn.execute(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_LEGACY_TABLE}").fetchone()[0]
        conn.close()
        self.assertEqual(remaining, 0)

    def test_old_filename_key_row_moves_with_a_stored_fingerprint(self) -> None:
        """분석 캐시의 파일명 키 행에 같은 파일의 지문이 있으면 파일을 읽지 않고 옮김"""
        analysis = AnalysisStore(self.db_path)
        self.addCleanup(analysis.close)
        props = VideoProps(
            filename="clip.mp4",
            width=1920,
            height=1080,
            rotate_type=0,
            fps=30.0,
            vid_kbps=4000,
            aud_kbps=128,
            vid_size_MB=300.0,
            duration=600.0,
            codec="hevc",
        )
        analysis.apply(
            [],
            [StoredEntry("clip.mp4", 100, 1, "d" * 32, props)],
        )
        self._write_legacy_table(with_margins=False)
        restart = FrameAnalysisStore(self.db_path)
        self.addCleanup(restart.close)
        self.assertEqual(restart.count(), 1)
        self.assertEqual(
            restart.load_many([(100, "d" * 32)])[(100, "d" * 32)].filename, "clip.mp4"
        )

    def test_old_table_without_margins_column_keeps_rows(self) -> None:
        """구간별 여백 열이 없던 옛 표에서도 행을 잃지 않고 기본값 거짓으로 옮김"""
        self._write_legacy_table(with_margins=False)
        conn = sqlite3.connect(self.db_path)
        conn.execute(f"UPDATE {FRAME_ANALYSIS_LEGACY_TABLE} SET fingerprint = 'e'")
        conn.commit()
        conn.close()
        restart = FrameAnalysisStore(self.db_path)
        self.addCleanup(restart.close)
        loaded = restart.load_many([(100, "e")])[(100, "e")]
        self.assertFalse(loaded.margins_vary)
        self.assertFalse(loaded.crop_scan_failed)
        self.assertEqual(restart.count(), 1)

    def test_no_bars_ratio_roundtrip_and_old_table_gets_a_null_column(self) -> None:
        """면적 상한이 캐시에 저장되고, 이 열이 없던 내용 키 표에는 NULL 열이 더해지는지 검증"""
        record = replace(make_frame_record("clip.mp4"), no_bars_ratio=0.95)
        self.store.save(record)
        self.assertAlmostEqual(
            self.store.load_many([record.content_key])[record.content_key].no_bars_ratio or 0.0,
            0.95,
        )
        old_db = os.path.join(self.tmp_dir, "old_cache.sqlite3")
        conn = sqlite3.connect(old_db)
        conn.execute(
            "CREATE TABLE frame_analysis_cache ("
            "filename TEXT NOT NULL, filesize_bytes INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, "
            "active_width INTEGER NOT NULL, active_height INTEGER NOT NULL, active_x INTEGER NOT NULL, "
            "active_y INTEGER NOT NULL, has_black_bars INTEGER NOT NULL, metric_used TEXT NOT NULL, "
            "vmaf_model TEXT NOT NULL, tier_scores_json TEXT NOT NULL, candidate_tier TEXT, "
            "valid_segments INTEGER NOT NULL, total_segments INTEGER NOT NULL, "
            "unmeasurable INTEGER NOT NULL, is_vr_protected INTEGER NOT NULL, measured_at TEXT NOT NULL, "
            "analysis_version INTEGER NOT NULL, margins_vary INTEGER NOT NULL DEFAULT 0, "
            "dark_outliers_ignored INTEGER NOT NULL DEFAULT 0, "
            "crop_scan_failed INTEGER NOT NULL DEFAULT 0, fingerprint TEXT, "
            "hdr_tonemapped INTEGER NOT NULL DEFAULT 0, unmeasurable_reason TEXT, "
            "PRIMARY KEY (filesize_bytes, fingerprint)) WITHOUT ROWID"
        )
        conn.execute(
            "INSERT INTO frame_analysis_cache VALUES ('old.mp4', 200, 2, 1920, 1080, 0, 0, 0, "
            "'vmaf', 'vmaf_v0.6.1', '[]', NULL, 9, 9, 0, 0, '2026-01-01T00:00:00Z', 558, 0, 0, 0, "
            "'f', 0, '')"
        )
        conn.commit()
        conn.close()
        restart = FrameAnalysisStore(old_db)
        self.addCleanup(restart.close)
        loaded = restart.load_many([(200, "f")])[(200, "f")]
        self.assertIsNone(loaded.no_bars_ratio)
        self.assertEqual(loaded.filename, "old.mp4")

    def test_margins_vary_flag_roundtrips_through_sqlite(self) -> None:
        record = replace(make_frame_record("clip.mp4"), margins_vary=True)
        self.store.save(record)
        self.assertTrue(self.store.load_many([record.content_key])[record.content_key].margins_vary)

    def test_crop_scan_failed_flag_roundtrips_through_sqlite(self) -> None:
        """감지 실패 표시가 캐시에 저장되고 그대로 복원되는지 검증"""
        record = replace(make_frame_record("clip.mp4"), unmeasurable=True, crop_scan_failed=True)
        self.store.save(record)
        self.assertTrue(
            self.store.load_many([record.content_key])[record.content_key].crop_scan_failed
        )

    def test_dark_outliers_ignored_flag_roundtrips_through_sqlite(self) -> None:
        record = replace(make_frame_record("clip.mp4"), dark_outliers_ignored=True)
        self.store.save(record)
        self.assertTrue(
            self.store.load_many([record.content_key])[record.content_key].dark_outliers_ignored
        )

    def test_hdr_tonemap_and_reason_roundtrip_through_sqlite(self) -> None:
        """HDR 톤 매핑 표식과 측정 불가 사유가 캐시에 저장되고 그대로 복원되는지 검증"""
        record = replace(
            make_frame_record("clip.mp4"),
            unmeasurable=True,
            crop_scan_failed=True,
            hdr_tonemapped=True,
            unmeasurable_reason="FFmpeg 빌드에 HDR 톤 매핑 필터가 없습니다.",
        )
        self.store.save(record)
        loaded = self.store.load_many([record.content_key])[record.content_key]
        self.assertTrue(loaded.hdr_tonemapped)
        self.assertEqual(loaded.unmeasurable_reason, record.unmeasurable_reason)
        # - 옛 행을 옮긴 기본값은 톤 매핑 없음, 사유 빈 문자열
        plain = replace(make_frame_record("other.mp4"))
        self.store.save(plain)
        restored = self.store.load_many([plain.content_key])[plain.content_key]
        self.assertFalse(restored.hdr_tonemapped)
        self.assertEqual(restored.unmeasurable_reason, "")


    def test_vr_override_invalidates_the_content_row_of_a_renamed_file(self) -> None:
        """이름이 바뀐 영상도 그 경로의 내용 행을 지워 다시 분석하게 하는지 검증

        - 캐시 행은 내용 키로 식별하므로 대표 파일명만 보고 지우면 이름이 바뀐 영상의 측정이 남음
        """
        clip = os.path.join(self.tmp_dir, "clip.mp4")
        with open(clip, "wb") as handle:
            handle.write(b"r" * 64)
        stat = os.stat(clip)
        fingerprint = compute_fingerprint(clip, stat.st_size)
        self.store.save(
            make_frame_record(
                "renamed.mp4", size=stat.st_size, mtime=stat.st_mtime_ns, fingerprint=fingerprint
            )
        )
        self.assertEqual(self.store.count(), 1)
        self.store.set_vr_override(source_path=clip, filename="clip.mp4", manual_vr=True)
        self.assertEqual(self.store.count(), 0)

    def test_vr_override_keeps_the_measurement_of_a_same_name_different_file(self) -> None:
        """같은 이름의 다른 내용 행은 지우지 않는지 검증(내용 키로만 지움)"""
        self.store.save(make_frame_record("clip.mp4", fingerprint="a" * 32))
        self.store.save(make_frame_record("other.mp4", fingerprint="b" * 32))
        missing = os.path.join(self.tmp_dir, "missing.mp4")
        self.store.set_vr_override(source_path=missing, filename="clip.mp4", manual_vr=True)
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(
            set(self.store.load_many([(100, "a" * 32), (100, "b" * 32)])),
            {(100, "b" * 32)},
        )


class TestFrameStorePromotionWrites(_StoreTestCase):
    """조회 경로의 승격 쓰기가 실패해도 지문을 돌려주고, 쓸 일이 없으면 쓰지 않는지"""

    def _write_legacy_row(self, *, filename: str, size: int, mtime: int) -> None:
        """옛 파일명 키 표에 지문이 빈 행 하나를 넣음"""
        self.store.count()
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            f"INSERT INTO {FRAME_ANALYSIS_LEGACY_TABLE} "
            "(filename, filesize_bytes, mtime_ns, active_width, active_height, active_x, active_y,"
            " has_black_bars, metric_used, vmaf_model, tier_scores_json, candidate_tier,"
            " valid_segments, total_segments, unmeasurable, is_vr_protected, measured_at,"
            " analysis_version, margins_vary, dark_outliers_ignored, crop_scan_failed)"
            " VALUES (?, ?, ?, 720, 1080, 600, 0, 1, 'vmaf', 'vmaf_v0.6.1', '[]', NULL,"
            " 9, 9, 0, 0, '2026-01-01T00:00:00Z', 202, 0, 0, 0)",
            (filename, size, mtime),
        )
        conn.commit()
        conn.close()

    def test_fingerprints_are_returned_when_the_promotion_write_fails(self) -> None:
        """읽기 전용 DB처럼 승격 쓰기가 실패해도 찾은 지문은 그대로 돌려줌"""
        clip = os.path.join(self.tmp_dir, "clip.mp4")
        with open(clip, "wb") as handle:
            handle.write(b"p" * 64)
        stat = os.stat(clip)
        self._write_legacy_row(filename="clip.mp4", size=stat.st_size, mtime=stat.st_mtime_ns)
        key = ("clip.mp4", stat.st_size, stat.st_mtime_ns)
        expected = compute_fingerprint(clip, stat.st_size)
        with (
            patch(
                "src.service.frame_analysis.frame_record_repository.record_legacy_fingerprints",
                side_effect=sqlite3.OperationalError("attempt to write a readonly database"),
            ),
            self.assertLogs("src.service.frame_analysis.frame_record_repository", level="WARNING"),
        ):
            self.assertEqual(self.store.resolve_content_keys([(key, clip)]), {key: expected})
        # 승격되지 않은 옛 행은 남겨 다음 조회에서 다시 시도
        conn = sqlite3.connect(self.db_path)
        remaining = conn.execute(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_LEGACY_TABLE}").fetchone()[0]
        conn.close()
        self.assertEqual(remaining, 1)

    def test_plain_reload_writes_nothing_when_nothing_is_pending(self) -> None:
        """옛 행이나 채울 지문이 없으면 순수 SELECT만 해 저장된 지문을 돌려줌"""
        clip = os.path.join(self.tmp_dir, "clip.mp4")
        with open(clip, "wb") as handle:
            handle.write(b"q" * 64)
        stat = os.stat(clip)
        key = ("clip.mp4", stat.st_size, stat.st_mtime_ns)
        expected = compute_fingerprint(clip, stat.st_size)
        self.assertEqual(self.store.resolve_content_keys([(key, clip)]), {key: expected})
        statements: list[str] = []
        self.store._connections.connection().set_trace_callback(statements.append)
        with (
            patch(
                "src.service.frame_analysis.frame_record_repository.record_legacy_fingerprints",
                side_effect=AssertionError("record_legacy_fingerprints must not run"),
            ) as record,
            patch(
                "src.service.frame_analysis.frame_record_repository.promote_legacy_rows",
                side_effect=AssertionError("promote_legacy_rows must not run"),
            ) as promote,
        ):
            self.assertEqual(self.store.resolve_content_keys([(key, clip)]), {key: expected})
        self.assertEqual(record.call_count, 0)
        self.assertEqual(promote.call_count, 0)
        self.assertFalse([text for text in statements if text.startswith(("BEGIN", "UPDATE", "INSERT", "DELETE"))])

    def test_stored_fingerprint_is_used_before_reading_the_file(self) -> None:
        """DB가 아는 지문은 파일을 읽지 않고 쓰고, 모르는 파일만 직접 계산하는지 검증"""
        stored_file = os.path.join(self.tmp_dir, "stored.mp4")
        computed_file = os.path.join(self.tmp_dir, "computed.mp4")
        for path, payload in ((stored_file, b"s" * 64), (computed_file, b"c" * 64)):
            with open(path, "wb") as handle:
                handle.write(payload)
        stored_stat = os.stat(stored_file)
        computed_stat = os.stat(computed_file)
        stored_key = ("stored.mp4", stored_stat.st_size, stored_stat.st_mtime_ns)
        computed_key = ("computed.mp4", computed_stat.st_size, computed_stat.st_mtime_ns)
        known = "a" * 32
        self._write_legacy_row(filename=stored_key[0], size=stored_key[1], mtime=stored_key[2])
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            f"UPDATE {FRAME_ANALYSIS_LEGACY_TABLE} SET fingerprint = ? WHERE filename = ?",
            (known, stored_key[0]),
        )
        conn.commit()
        conn.close()
        expected = compute_fingerprint(computed_file, computed_stat.st_size)
        with patch(
            "src.service.frame_analysis.frame_record_repository.computed_fingerprint",
            wraps=computed_fingerprint,
        ) as compute:
            self.assertEqual(
                self.store.resolve_content_keys([(stored_key, stored_file), (computed_key, computed_file)]),
                {stored_key: known, computed_key: expected},
            )
        self.assertEqual(compute.call_count, 1)
        self.assertEqual(compute.call_args.args, (computed_file, computed_stat.st_size))


class TestFrameStoreChangedFileIdentity(_StoreTestCase):
    """원본 파일이 바뀐 뒤 남은 사용자 지정 활성 화면과 잘라내기 제외를 버리는지"""

    def setUp(self) -> None:
        super().setUp()
        self.clip = os.path.join(self.tmp_dir, "clip.mp4")
        with open(self.clip, "wb") as handle:
            handle.write(b"v" * 4096)

    def _replace_clip(self) -> None:
        """같은 경로의 영상을 다른 내용으로 바꿔 크기와 수정 시각을 모두 바꿈"""
        with open(self.clip, "wb") as handle:
            handle.write(b"w" * 1024)

    def test_manual_frame_survives_unchanged_file(self) -> None:
        """저장 뒤 파일이 그대로면 같은 활성 화면을 다시 읽음"""
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.store.set_manual_active_frame(
            self.clip, manual, frame_width=1920, frame_height=1080
        )
        self.assertEqual(
            self.store.load_manual_active_frames({self.clip: (1920, 1080)}),
            {self.clip: manual},
        )

    def test_manual_frame_is_ignored_when_the_file_changes(self) -> None:
        """같은 경로의 영상이 바뀌면 저장된 활성 화면을 쓰지 않되 행은 지우지 않음

        - 원본 교체 인코딩 뒤에는 경로의 파일이 결과이고 보관 원본을 띄우는 비교가 이 행을 씀
        - 남은 행은 적용되지 않다가 그 영상에 다시 지정하면 덮임
        """
        self.store.set_manual_active_frame(
            self.clip, ActiveFrame(1600, 1000, 260, 40), frame_width=1920, frame_height=1080
        )
        self._replace_clip()
        self.assertEqual(self.store.load_manual_active_frames({self.clip: (1920, 1080)}), {})
        self.assertEqual(self.store.count_manual_active_frames(), 1)

    def test_manual_frame_out_of_bounds_for_current_frame_is_dropped(self) -> None:
        """지금 프레임 크기를 벗어난 사각형은 읽을 때 버리고 행도 지움"""
        self.store.set_manual_active_frame(
            self.clip, ActiveFrame(1600, 1000, 260, 40), frame_width=1920, frame_height=1080
        )
        self.assertEqual(self.store.load_manual_active_frames({self.clip: (1280, 720)}), {})
        self.assertEqual(self.store.count_manual_active_frames(), 0)

    def test_manual_frame_odd_rectangle_is_normalized_on_read(self) -> None:
        """읽을 때도 같은 정규화를 거쳐 짝수 좌표와 크기로 맞춤"""
        self.assertEqual(self.store.count_manual_active_frames(), 0)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO frame_analysis_manual_active_frame"
            " (source_path, manual_x, manual_y, manual_width, manual_height)"
            " VALUES (?, 261, 41, 1601, 999)",
            (self.clip,),
        )
        conn.commit()
        conn.close()
        self.assertEqual(
            self.store.load_manual_active_frames({self.clip: (1920, 1080)}),
            {self.clip: ActiveFrame(1600, 998, 260, 40)},
        )

    def test_manual_frame_from_an_old_schema_is_kept_and_stamped(self) -> None:
        """식별 값 열이 없던 DB의 행은 한 번 유효하게 읽고 지금 파일 값으로 채움"""
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE frame_analysis_manual_active_frame ("
            "source_path TEXT PRIMARY KEY, manual_x INTEGER NOT NULL, "
            "manual_y INTEGER NOT NULL, manual_width INTEGER NOT NULL, "
            "manual_height INTEGER NOT NULL) WITHOUT ROWID"
        )
        conn.execute(
            "INSERT INTO frame_analysis_manual_active_frame VALUES (?, 260, 40, 1600, 1000)",
            (self.clip,),
        )
        conn.commit()
        conn.close()
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.assertEqual(
            self.store.load_manual_active_frames({self.clip: (1920, 1080)}),
            {self.clip: manual},
        )
        stat = os.stat(self.clip)
        conn = sqlite3.connect(self.db_path)
        stored = conn.execute(
            "SELECT filesize_bytes, mtime_ns FROM frame_analysis_manual_active_frame"
        ).fetchone()
        conn.close()
        self.assertEqual(stored, (stat.st_size, stat.st_mtime_ns))
        self._replace_clip()
        self.assertEqual(self.store.load_manual_active_frames({self.clip: (1920, 1080)}), {})

    def test_manual_frame_with_unknown_frame_size_is_kept(self) -> None:
        """프레임 크기를 모르는 채로 조회해도 사용자 지정 활성 화면을 지우지 않음"""
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.store.set_manual_active_frame(
            self.clip, manual, frame_width=1920, frame_height=1080
        )
        self.assertEqual(
            self.store.load_manual_active_frames({self.clip: (0, 0)}), {self.clip: manual}
        )
        self.assertEqual(self.store.count_manual_active_frames(), 1)

    def test_manual_frame_of_a_deleted_file_survives_the_lookup(self) -> None:
        """파일을 지운 뒤 조회해도 사용자 지정 활성 화면 행을 지우지 않음"""
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.store.set_manual_active_frame(
            self.clip, manual, frame_width=1920, frame_height=1080
        )
        os.remove(self.clip)
        self.assertEqual(
            self.store.load_manual_active_frames({self.clip: (1280, 720)}), {self.clip: manual}
        )
        self.assertEqual(self.store.count_manual_active_frames(), 1)

    def test_manual_frame_read_survives_a_failing_cleanup_write(self) -> None:
        """정리 쓰기가 실패해도 조회는 걸러 낸 결과를 돌려주고 한 줄 경고만 남김"""
        self.store.set_manual_active_frame(
            self.clip, ActiveFrame(1600, 1000, 260, 40), frame_width=1920, frame_height=1080
        )
        with (
            patch(
                "src.service.frame_analysis.frame_designation_repository.write_row_changes",
                side_effect=sqlite3.OperationalError("attempt to write a readonly database"),
            ),
            self.assertLogs("src.service.frame_analysis.frame_store_connections", level="WARNING") as logs,
        ):
            self.assertEqual(self.store.load_manual_active_frames({self.clip: (1280, 720)}), {})
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(self.store.count_manual_active_frames(), 1)

    def test_crop_exclusion_read_survives_a_failing_cleanup_write(self) -> None:
        """잘라내기 제외 조회도 정리 쓰기 실패와 무관하게 결과를 돌려줌"""
        self.store.set_crop_exclusion(self.clip, True)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "UPDATE frame_analysis_crop_exclude SET filesize_bytes = NULL, mtime_ns = NULL"
        )
        conn.commit()
        conn.close()
        with (
            patch(
                "src.service.frame_analysis.frame_designation_repository.write_row_changes",
                side_effect=sqlite3.OperationalError("attempt to write a readonly database"),
            ),
            self.assertLogs("src.service.frame_analysis.frame_store_connections", level="WARNING"),
        ):
            self.assertEqual(
                self.store.load_crop_exclusions([self.clip]), frozenset({self.clip})
            )
        self.assertEqual(self.store.count_crop_exclusions(), 1)

    def test_manual_frame_read_returns_when_a_writer_holds_the_lock(self) -> None:
        """다른 연결이 쓰기 잠금을 잡고 있어 정리가 막혀도 짧게 포기하고 걸러 낸 결과를 돌려줌

        - 조회는 화면 스레드에서 돌므로 분석 워커의 쓰기를 오래 기다리지 않아야 함
        - 정리하지 못한 행은 지우지 않고 남겨 다음 조회에서 다시 시도
        """
        self.store.set_manual_active_frame(
            self.clip, ActiveFrame(1600, 1000, 260, 40), frame_width=1920, frame_height=1080
        )
        blocker = sqlite3.connect(self.db_path)
        self.addCleanup(blocker.close)
        blocker.execute("BEGIN IMMEDIATE")
        self.addCleanup(
            lambda: blocker.execute("ROLLBACK") if blocker.in_transaction else None
        )
        # - 정리 연결이 짧은 잠금 대기로 열리는지 직접 확인하려고, 연결 인자를 기록
        connect_calls: list[dict[str, Any]] = []
        real_connect = sqlite3.connect

        def _recording_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            connect_calls.append(dict(kwargs))
            return real_connect(*args, **kwargs)

        started = time.monotonic()
        # - 정리 대기를 아주 짧게 낮춰, 잠금을 오래 기다리는 구현과 확실히 구분되게 함
        with (
            patch("src.service.frame_analysis.frame_store_connections.ROW_CLEANUP_BUSY_TIMEOUT_SEC", 0.01),
            patch("src.service.frame_analysis.frame_store_connections.sqlite3.connect", _recording_connect),
            self.assertLogs("src.service.frame_analysis.frame_store_connections", level="WARNING") as logs,
        ):
            result = self.store.load_manual_active_frames({self.clip: (1280, 720)})
        elapsed = time.monotonic() - started
        self.assertEqual(result, {})
        self.assertEqual(len(logs.records), 1)
        self.assertIn(0.01, [call.get("timeout") for call in connect_calls])
        # - 공유 연결의 긴 잠금 대기(SQLITE_BUSY_TIMEOUT_SEC)를 쓰지 않고 짧게 포기했는지 시각으로도 확인
        self.assertLess(elapsed, SQLITE_BUSY_TIMEOUT_SEC)
        blocker.execute("ROLLBACK")
        self.assertEqual(self.store.count_manual_active_frames(), 1)

    def test_clean_lookup_opens_no_auxiliary_connection(self) -> None:
        """정리할 행이 없는 조회는 보조 연결을 열지 않고 주 연결만 씀"""
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.store.set_manual_active_frame(
            self.clip, manual, frame_width=1920, frame_height=1080
        )
        connect_calls: list[dict[str, Any]] = []
        real_connect = sqlite3.connect

        def _recording_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            connect_calls.append(dict(kwargs))
            return real_connect(*args, **kwargs)

        with patch(
            "src.service.frame_analysis.frame_store_connections.sqlite3.connect", _recording_connect
        ):
            result = self.store.load_manual_active_frames({self.clip: (1920, 1080)})
        self.assertEqual(result, {self.clip: manual})
        self.assertEqual(connect_calls, [])

    def test_busy_cleanup_connection_keeps_the_shared_connection(self) -> None:
        """정리 연결이 잠겨 포기해도 주 연결은 그대로 재사용하고 대기 시간도 바꾸지 않음"""
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.store.set_manual_active_frame(
            self.clip, manual, frame_width=1920, frame_height=1080
        )
        shared = self.store._connections.connection()
        blocker = sqlite3.connect(self.db_path)
        self.addCleanup(blocker.close)
        blocker.execute("BEGIN IMMEDIATE")
        self.addCleanup(
            lambda: blocker.execute("ROLLBACK") if blocker.in_transaction else None
        )
        connect_calls: list[dict[str, Any]] = []
        real_connect = sqlite3.connect

        def _recording_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            connect_calls.append(dict(kwargs))
            return real_connect(*args, **kwargs)

        with (
            patch("src.service.frame_analysis.frame_store_connections.ROW_CLEANUP_BUSY_TIMEOUT_SEC", 0.01),
            patch("src.service.frame_analysis.frame_store_connections.sqlite3.connect", _recording_connect),
            self.assertLogs("src.service.frame_analysis.frame_store_connections", level="WARNING"),
        ):
            self.assertEqual(self.store.load_manual_active_frames({self.clip: (1280, 720)}), {})
        self.assertEqual([call.get("timeout") for call in connect_calls], [0.01])
        self.assertIs(self.store._connections.connection(), shared)
        blocker.execute("ROLLBACK")
        self.assertEqual(self.store.count_manual_active_frames(), 1)

    def test_crop_exclusion_is_ignored_when_the_file_changes(self) -> None:
        """잘라내기 제외도 같은 경로의 영상이 바뀌면 쓰지 않되 행은 지우지 않음"""
        self.store.set_crop_exclusion(self.clip, True)
        self.assertEqual(self.store.load_crop_exclusions([self.clip]), frozenset({self.clip}))
        self._replace_clip()
        self.assertEqual(self.store.load_crop_exclusions([self.clip]), frozenset())
        self.assertEqual(self.store.count_crop_exclusions(), 1)

    def test_manual_frame_drawn_before_a_replace_encode_applies_to_the_archived_original(
        self,
    ) -> None:
        """원본 교체 인코딩 뒤 정상 조회는 행을 건너뛰고, 보관 원본 식별 값으로 조회하면 적용됨

        - 정상 조회가 행을 지우면 보관 원본을 띄우는 비교가 그 지정을 잃음
        """
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.store.set_manual_active_frame(self.clip, manual, frame_width=1920, frame_height=1080)
        stored_size, stored_mtime = os.stat(self.clip).st_size, os.stat(self.clip).st_mtime_ns
        self._replace_clip()
        self.assertEqual(self.store.load_manual_active_frames({self.clip: (1920, 1080)}), {})
        self.assertEqual(self.store.count_manual_active_frames(), 1)
        self.assertEqual(
            self.store.load_manual_active_frames(
                {self.clip: (1920, 1080)},
                identity_overrides={self.clip: (stored_size, stored_mtime)},
            ),
            {self.clip: manual},
        )
        self.assertEqual(self.store.count_manual_active_frames(), 1)

    def test_crop_exclusion_uses_the_override_identity_of_the_rendered_file(self) -> None:
        """다른 파일을 띄우는 조회는 그 파일의 식별 값과 맞는 행을 쓰고, 맞지 않는 행은 지우지 않음"""
        self.store.set_crop_exclusion(self.clip, True)
        stat = os.stat(self.clip)
        original = (stat.st_size, stat.st_mtime_ns)
        self.assertEqual(
            self.store.load_crop_exclusions([self.clip], identity_overrides={self.clip: original}),
            frozenset({self.clip}),
        )
        mismatched = (stat.st_size + 1, stat.st_mtime_ns)
        self.assertEqual(
            self.store.load_crop_exclusions(
                [self.clip], identity_overrides={self.clip: mismatched}
            ),
            frozenset(),
        )
        self.assertEqual(self.store.count_crop_exclusions(), 1)
        self.assertEqual(self.store.load_crop_exclusions([self.clip]), frozenset({self.clip}))

    def test_manual_frame_uses_the_override_identity_of_the_rendered_file(self) -> None:
        """사용자 지정 활성 화면도 띄우는 파일의 식별 값과 맞으면 쓰고, 맞지 않으면 지우지 않고 건너뜀"""
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.store.set_manual_active_frame(
            self.clip, manual, frame_width=1920, frame_height=1080
        )
        stat = os.stat(self.clip)
        original = (stat.st_size, stat.st_mtime_ns)
        self.assertEqual(
            self.store.load_manual_active_frames(
                {self.clip: (1920, 1080)}, identity_overrides={self.clip: original}
            ),
            {self.clip: manual},
        )
        mismatched = (stat.st_size + 1, stat.st_mtime_ns)
        self.assertEqual(
            self.store.load_manual_active_frames(
                {self.clip: (1920, 1080)}, identity_overrides={self.clip: mismatched}
            ),
            {},
        )
        self.assertEqual(self.store.count_manual_active_frames(), 1)
        self.assertEqual(
            self.store.load_manual_active_frames({self.clip: (1920, 1080)}),
            {self.clip: manual},
        )

    def test_crop_review_ack_of_a_result_file_survives_an_archived_original_lookup(self) -> None:
        """원본 보관/교체 모드의 보관 원본 식별 값으로 조회해도 결과 파일의 확인 표시는 남음

        - 전후 비교 창을 열기만 해도 확인 표시가 지워지면 여백 확인 필요 경고가 표에 다시 나타남
        """
        region = ActiveRegion(1600, 1000, 260, 40, has_black_bars=True, dark_outliers_ignored=True)
        box = review_region_box(region)
        self.store.set_crop_review_acknowledged(self.clip, region)
        stat = os.stat(self.clip)
        archive_identity = (stat.st_size + 1, stat.st_mtime_ns)
        self.assertEqual(
            self.store.load_crop_review_acknowledged(
                {self.clip: box}, identity_overrides={self.clip: archive_identity}
            ),
            frozenset(),
        )
        self.assertEqual(
            self.store.load_crop_review_acknowledged({self.clip: box}), frozenset({self.clip})
        )

    def test_crop_review_ack_is_dropped_for_a_changed_file_or_a_changed_region(self) -> None:
        """같은 경로의 영상이 바뀌거나 새 분석이 다른 영역을 내면 확인 표시를 버림"""
        region = ActiveRegion(1600, 1000, 260, 40, has_black_bars=True, dark_outliers_ignored=True)
        box = review_region_box(region)
        self.store.set_crop_review_acknowledged(self.clip, region)
        self._replace_clip()
        self.assertEqual(self.store.load_crop_review_acknowledged({self.clip: box}), frozenset())

        self.store.set_crop_review_acknowledged(self.clip, region)
        moved = ActiveRegion(1600, 1000, 300, 40, has_black_bars=True, dark_outliers_ignored=True)
        self.assertEqual(
            self.store.load_crop_review_acknowledged({self.clip: review_region_box(moved)}),
            frozenset(),
        )
        # 지운 행은 다시 저장하지 않는 한 같은 영역으로 조회해도 살아나지 않음
        self.assertEqual(self.store.load_crop_review_acknowledged({self.clip: box}), frozenset())

    def test_crop_exclusion_from_an_old_schema_is_kept_and_stamped(self) -> None:
        """식별 값 열이 없던 잘라내기 제외 행도 한 번 유효하게 읽고 지금 파일 값으로 채움"""
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE frame_analysis_crop_exclude ("
            "source_path TEXT PRIMARY KEY, exclude_crop INTEGER NOT NULL) WITHOUT ROWID"
        )
        conn.execute(
            "INSERT INTO frame_analysis_crop_exclude VALUES (?, 1)",
            (self.clip,),
        )
        conn.commit()
        conn.close()
        self.assertEqual(self.store.load_crop_exclusions([self.clip]), frozenset({self.clip}))
        self._replace_clip()
        self.assertEqual(self.store.load_crop_exclusions([self.clip]), frozenset())
        self.assertEqual(self.store.count_crop_exclusions(), 1)

    def test_crop_exclusion_from_an_old_schema_stays_null_when_read_with_an_override(self) -> None:
        """예전 스키마 잘라내기 제외 행은 다른 파일을 띄우는 조회에서도 식별 값이 NULL로 남음

        - 보관 원본의 식별 값으로 채우면 다음 정상 조회가 결과 파일과 비교해 이 행을 무시함
        """
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE frame_analysis_crop_exclude ("
            "source_path TEXT PRIMARY KEY, exclude_crop INTEGER NOT NULL,"
            " filesize_bytes INTEGER, mtime_ns INTEGER) WITHOUT ROWID"
        )
        conn.execute(
            "INSERT INTO frame_analysis_crop_exclude VALUES (?, 1, NULL, NULL)",
            (self.clip,),
        )
        conn.commit()
        conn.close()
        stat = os.stat(self.clip)
        archive_identity = (stat.st_size + 1, stat.st_mtime_ns)
        self.assertEqual(
            self.store.load_crop_exclusions(
                [self.clip], identity_overrides={self.clip: archive_identity}
            ),
            frozenset({self.clip}),
        )
        conn = sqlite3.connect(self.db_path)
        stored = conn.execute(
            "SELECT filesize_bytes, mtime_ns FROM frame_analysis_crop_exclude"
        ).fetchone()
        conn.close()
        self.assertEqual(stored, (None, None))
        self.assertEqual(self.store.load_crop_exclusions([self.clip]), frozenset({self.clip}))

    def test_manual_frame_with_one_identity_column_is_ignored_and_kept(self) -> None:
        """식별 값이 한 열만 있는 행은 정상 조회에서 바뀐 행처럼 건너뛰되 지우지 않음(채우지 않음)"""
        self.store.set_manual_active_frame(
            self.clip, ActiveFrame(1600, 1000, 260, 40), frame_width=1920, frame_height=1080
        )
        conn = sqlite3.connect(self.db_path)
        conn.execute("UPDATE frame_analysis_manual_active_frame SET mtime_ns = NULL")
        conn.commit()
        conn.close()
        self.assertEqual(self.store.load_manual_active_frames({self.clip: (1920, 1080)}), {})
        self.assertEqual(self.store.count_manual_active_frames(), 1)

    def test_manual_frame_saved_after_the_select_survives_cleanup(self) -> None:
        """조회 뒤 같은 경로에 새로 저장한 활성 화면을 정리 삭제가 지우지 않음"""
        self.store.set_manual_active_frame(
            self.clip, ActiveFrame(1600, 1000, 260, 40), frame_width=1920, frame_height=1080
        )
        fresh = ActiveFrame(1280, 720, 0, 180)

        def _validate_then_save(
            rows: Sequence[Sequence[object]],
            frame_sizes: Mapping[str, tuple[int, int]],
            *,
            identity_overrides: Mapping[str, tuple[int, int]] | None = None,
        ) -> tuple[dict[str, ActiveFrame], list[Sequence[object]], list[tuple[int, int, str]]]:
            result = validated_manual_rows(
                rows, frame_sizes, identity_overrides=identity_overrides
            )
            self.store.set_manual_active_frame(
                self.clip, fresh, frame_width=1920, frame_height=1080
            )
            return result

        with patch(
            "src.service.frame_analysis.frame_designation_repository.validated_manual_rows",
            side_effect=_validate_then_save,
        ):
            self.assertEqual(self.store.load_manual_active_frames({self.clip: (1280, 720)}), {})
        self.assertEqual(self.store.count_manual_active_frames(), 1)
        self.assertEqual(
            self.store.load_manual_active_frames({self.clip: (1920, 1080)}), {self.clip: fresh}
        )

    def test_crop_exclusion_saved_after_the_select_survives_cleanup(self) -> None:
        """조회 뒤 같은 경로에 새로 저장한 잘라내기 제외를 정리 삭제가 지우지 않음"""
        self.store.set_crop_exclusion(self.clip, True)
        self._replace_clip()
        original = validated_crop_exclusion_rows

        def _validate_then_save(
            rows: Sequence[Sequence[object]],
            *,
            identity_overrides: Mapping[str, tuple[int, int]] | None = None,
        ) -> tuple[list[str], list[tuple[int, int, str]]]:
            result = original(rows, identity_overrides=identity_overrides)
            self.store.set_crop_exclusion(self.clip, True)
            return result

        with patch(
            "src.service.frame_analysis.frame_designation_repository.validated_crop_exclusion_rows",
            side_effect=_validate_then_save,
        ):
            self.assertEqual(self.store.load_crop_exclusions([self.clip]), frozenset())
        self.assertEqual(self.store.count_crop_exclusions(), 1)
        self.assertEqual(self.store.load_crop_exclusions([self.clip]), frozenset({self.clip}))


class TestFrameStoreScopedCleanup(_StoreTestCase):
    """화질 분석 캐시와 영상별 지정의 정리 범위별 건수와 비우기"""

    def _record_for_file(self, path: str) -> FrameAnalysisRecord:
        stat = os.stat(path)
        return make_frame_record(
            os.path.basename(path),
            size=stat.st_size,
            mtime=stat.st_mtime_ns,
            fingerprint=compute_fingerprint(path, stat.st_size),
        )

    def setUp(self) -> None:
        super().setUp()
        roots = tempfile.TemporaryDirectory()
        self.addCleanup(roots.cleanup)
        self.root_a = os.path.join(roots.name, "root_dir_a")
        self.root_b = os.path.join(roots.name, "root_dir_b")
        for path in (self.root_a, self.root_b):
            os.makedirs(path, exist_ok=True)
        self.crop_a = os.path.join(self.root_a, "a.mp4")
        self.crop_b = os.path.join(self.root_b, "b.mp4")
        self.vr_a = os.path.join(self.root_a, "vr.mp4")
        self.vr_b = os.path.join(self.root_b, "vr_b.mp4")

    def test_frame_cache_counts_and_clears_only_given_roots(self) -> None:
        path = os.path.join(self.root_a, "a.mp4")
        with open(path, "wb") as handle:
            handle.write(b"x")
        record = self._record_for_file(path)
        self.store.save(record)
        self.store.save(make_frame_record("root_dir_b/b.mp4", fingerprint="b" * 32))
        self.assertEqual(self.store.count_for_roots([self.root_a]), 1)
        self.assertEqual(self.store.clear_for_roots([self.root_a]), 1)
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self.store.count_for_roots(), 1)
        self.assertEqual(self.store.clear_for_roots(), 1)
        self.assertEqual(self.store.count(), 0)

    def test_frame_cache_keeps_bare_filename_of_other_root(self) -> None:
        """내용 키가 범위 폴더의 지금 파일과 맞는 행만 그 폴더 소속으로 봄"""
        path = os.path.join(self.root_a, "only_a.mp4")
        with open(path, "wb") as handle:
            handle.write(b"x")
        self.store.save(self._record_for_file(path))
        self.store.save(make_frame_record("only_b.mp4", fingerprint="b" * 32))
        self.assertEqual(self.store.count_for_roots([self.root_a]), 1)
        self.assertEqual(self.store.clear_for_roots([self.root_a]), 1)
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self.store.clear_for_roots(), 1)
        self.assertEqual(self.store.count(), 0)

    def test_crop_exclusions_and_vr_overrides_use_path_scope(self) -> None:
        self.store.set_crop_exclusion(self.crop_a, True)
        self.store.set_crop_exclusion(self.crop_b, True)
        self.store.set_vr_override(source_path=self.vr_a, filename="vr.mp4", manual_vr=True)
        self.store.set_vr_override(source_path=self.vr_b, filename="root_dir_b/vr_b.mp4", manual_vr=True)

        self.assertEqual(self.store.count_crop_exclusions([self.root_a]), 1)
        self.assertEqual(self.store.count_vr_overrides([self.root_a]), 1)
        self.assertEqual(self.store.clear_crop_exclusions([self.root_a]), 1)
        self.assertEqual(self.store.clear_vr_overrides([self.root_a]), 1)
        self.assertEqual(self.store.load_crop_exclusions([self.crop_b]), frozenset({self.crop_b}))
        self.assertEqual(self.store.load_vr_overrides([self.vr_b]), frozenset({self.vr_b}))

        self.assertEqual(self.store.count_crop_exclusions(), 1)
        self.assertEqual(self.store.count_vr_overrides(), 1)
        self.assertEqual(self.store.clear_crop_exclusions(), 1)
        self.assertEqual(self.store.clear_vr_overrides(), 1)
        self.assertEqual(self.store.count_crop_exclusions(), 0)
        self.assertEqual(self.store.count_vr_overrides(), 0)

    def test_manual_active_frames_use_path_scope(self) -> None:
        """사용자 지정 활성 화면도 경로 범위로 세고 지우는지 검증"""
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.store.set_manual_active_frame(
            self.crop_a, manual, frame_width=1920, frame_height=1080
        )
        self.store.set_manual_active_frame(
            self.crop_b, manual, frame_width=1920, frame_height=1080
        )
        self.assertEqual(self.store.count_manual_active_frames([self.root_a]), 1)
        self.assertEqual(self.store.clear_manual_active_frames([self.root_a]), 1)
        self.assertEqual(
            self.store.load_manual_active_frames({self.crop_b: (1920, 1080)}), {self.crop_b: manual}
        )
        self.assertEqual(self.store.count_manual_active_frames(), 1)
        self.assertEqual(self.store.clear_manual_active_frames(), 1)
        self.assertEqual(self.store.count_manual_active_frames(), 0)

    def test_clearing_frame_cache_keeps_per_video_overrides(self) -> None:
        self.store.save(make_frame_record("a.mp4"))
        self.store.set_crop_exclusion(self.crop_a, True)
        self.store.set_vr_override(source_path=self.vr_a, filename="vr.mp4", manual_vr=True)
        self.assertEqual(self.store.clear_for_roots(), 1)
        self.assertEqual(self.store.load_crop_exclusions([self.crop_a]), frozenset({self.crop_a}))
        self.assertEqual(self.store.load_vr_overrides([self.vr_a]), frozenset({self.vr_a}))

    def test_clearing_more_rows_than_one_lookup_chunk(self) -> None:
        """조회 묶음보다 많은 캐시 행을 한 SQL에 몰아 넣지 않고 묶음마다 지우는지 검증

        - SQL 변수 한도가 낮은 SQLite 빌드에서는 한 문장으로 지우면 `too many SQL variables`로 실패함
        """
        count = 5
        for index in range(count):
            self.store.save(make_frame_record(f"clip_{index}.mp4", fingerprint=f"{index:032x}"))
        self.assertEqual(self.store.count(), count)
        statements: list[str] = []
        self.store._connections.connection().set_trace_callback(statements.append)
        with patch("src.service.frame_analysis.frame_record_repository._LOOKUP_CHUNK_SIZE", 2):
            self.assertEqual(self.store.clear_for_roots(), count)
        deletes = [text for text in statements if text.startswith("DELETE FROM frame_analysis_cache ")]
        self.assertEqual(len(deletes), 3)
        self.assertEqual(self.store.count(), 0)

    def test_clear_reports_rows_actually_deleted(self) -> None:
        """조회한 뒤 삭제 직전에 행이 사라져도 실제로 지운 행 수만 반환하는지 검증"""
        self.store.save(make_frame_record("first.mp4", fingerprint="a" * 32))
        self.store.save(make_frame_record("second.mp4", fingerprint="b" * 32))
        self._insert_legacy_row(filename="legacy_one.mp4", size=100, mtime=1)
        self._insert_legacy_row(filename="legacy_two.mp4", size=100, mtime=1)
        real = self.store._connections.connection()
        proxy = _RowPreDeletingConnection(
            real,
            removals={
                f"DELETE FROM {FRAME_ANALYSIS_TABLE} ": (
                    f"DELETE FROM {FRAME_ANALYSIS_TABLE} WHERE filesize_bytes = ? AND fingerprint = ?",
                    (100, "b" * 32),
                ),
                f"DELETE FROM {FRAME_ANALYSIS_LEGACY_TABLE} ": (
                    f"DELETE FROM {FRAME_ANALYSIS_LEGACY_TABLE} WHERE filename = ?",
                    ("legacy_two.mp4",),
                ),
            },
        )
        self.store._connections.connections[threading.get_ident()] = cast("sqlite3.Connection", proxy)

        self.assertEqual(self.store.clear_for_roots(), 2)
        self.assertEqual(self.store.count(), 0)


class TestFrameStoreDesignationFollowsContent(_StoreTestCase):
    """영상별 지정이 이름 변경, 폴더 이동, 복사, 다른 드라이브로 옮겨도 내용을 따라가는지"""

    def setUp(self) -> None:
        super().setUp()
        roots = tempfile.TemporaryDirectory()
        self.addCleanup(roots.cleanup)
        self.root = os.path.join(roots.name, "work")
        os.makedirs(self.root)
        self.clip = os.path.join(self.root, "Solo cam - video 2.mp4")
        with open(self.clip, "wb") as handle:
            handle.write(b"v" * 4096)
        # - 기준 영상의 수정 시각을 테스트 전체가 공유하는 상수로 고정해, 뒤따르는 쓰기 시각에 기대지 않음
        os.utime(self.clip, ns=(SHARED_MTIME_NS, SHARED_MTIME_NS))

    def _identity(self, path: str) -> tuple[int, str]:
        stat = os.stat(path)
        return (stat.st_size, compute_fingerprint(path, stat.st_size))

    def _copy(self, source: str, target: str) -> None:
        with open(source, "rb") as src, open(target, "wb") as dst:
            dst.write(src.read())

    def _crop_paths(self) -> set[str]:
        conn = sqlite3.connect(self.db_path)
        paths = {str(row[0]) for row in conn.execute("SELECT source_path FROM frame_analysis_crop_exclude")}
        conn.close()
        return paths

    def test_rename_moves_the_crop_exclusion_row(self) -> None:
        self.store.set_crop_exclusion(self.clip, True)
        renamed = os.path.join(self.root, "renamed.mp4")
        os.rename(self.clip, renamed)
        self.store.sync_designations({renamed: self._identity(renamed)})
        self.assertEqual(self._crop_paths(), {renamed})
        self.assertEqual(self.store.load_crop_exclusions([renamed]), frozenset({renamed}))

    def test_move_to_another_folder_and_drive_letter_keeps_the_row(self) -> None:
        self.store.set_crop_exclusion(self.clip, True)
        other = os.path.join(self.tmp_dir, "other", "nested")
        os.makedirs(other)
        moved = os.path.join(other, "moved.mp4")
        os.rename(self.clip, moved)
        self.store.sync_designations({moved: self._identity(moved)})
        self.assertEqual(self._crop_paths(), {moved})
        self.assertEqual(self.store.load_crop_exclusions([moved]), frozenset({moved}))

    def test_copy_gives_the_copy_an_independent_crop_exclusion(self) -> None:
        self.store.set_crop_exclusion(self.clip, True)
        copy_path = os.path.join(self.root, "copy.mp4")
        self._copy(self.clip, copy_path)
        self.store.sync_designations({copy_path: self._identity(copy_path)})
        self.assertEqual(self._crop_paths(), {self.clip, copy_path})
        self.assertEqual(self.store.load_crop_exclusions([self.clip, copy_path]), frozenset({self.clip, copy_path}))
        self.store.set_crop_exclusion(self.clip, False)
        self.assertEqual(self.store.load_crop_exclusions([copy_path]), frozenset({copy_path}))

    def test_designation_is_not_applied_when_a_same_size_file_differs(self) -> None:
        self.store.set_crop_exclusion(self.clip, True)
        other = os.path.join(self.root_other(), "same_size.mp4")
        os.makedirs(os.path.dirname(other), exist_ok=True)
        with open(other, "wb") as handle:
            handle.write(b"w" * 4096)
        self.store.sync_designations({other: self._identity(other)})
        self.assertEqual(self._crop_paths(), {self.clip})

    def test_manual_frame_and_vr_override_follow_a_rename(self) -> None:
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.store.set_manual_active_frame(self.clip, manual, frame_width=1920, frame_height=1080)
        self.store.set_vr_override(source_path=self.clip, filename="Solo cam - video 2.mp4", manual_vr=True)
        renamed = os.path.join(self.root, "renamed.mp4")
        os.rename(self.clip, renamed)
        self.store.sync_designations({renamed: self._identity(renamed)})
        self.assertEqual(self.store.load_manual_active_frames({renamed: (1920, 1080)}), {renamed: manual})
        self.assertEqual(self.store.load_vr_overrides([renamed]), frozenset({renamed}))
        self.assertEqual(self.store.load_vr_overrides([self.clip]), frozenset())

    def test_vr_override_matches_the_identity_of_the_displayed_file(self) -> None:
        """보관 원본을 띄우는 조회는 결과 파일 경로의 VR 지정을 띄우는 파일의 식별 값과 맞춰 보는지 검증

        - 지정은 source_path 좌표로 저장되므로, 다른 파일을 띄우는 비교는 그 파일의 크기와 수정 시각을 기준으로 봄
        """
        self.store.set_vr_override(
            source_path=self.clip, filename="Solo cam - video 2.mp4", manual_vr=True
        )
        stat = os.stat(self.clip)
        identity = (stat.st_size, stat.st_mtime_ns)
        self.assertEqual(
            self.store.load_vr_overrides([self.clip], identity_overrides={self.clip: identity}),
            frozenset({self.clip}),
        )
        self.assertEqual(
            self.store.load_vr_overrides(
                [self.clip], identity_overrides={self.clip: (identity[0], identity[1] + 1)}
            ),
            frozenset(),
        )

    def test_same_name_size_and_mtime_with_other_content_is_not_applied(self) -> None:
        self.store.set_crop_exclusion(self.clip, True)
        self._rewrite_clip_with_same_identity()
        self.assertEqual(self.store.load_crop_exclusions([self.clip]), frozenset())
        self.assertEqual(self._crop_paths(), {self.clip})

    def _rewrite_clip_with_same_identity(self) -> None:
        """영상 내용만 바꾸고 크기와 수정 시각은 그대로 두기

        - 수정 시각을 방금 읽은 값에 기대지 않고 테스트가 정한 상수로 다시 맞춰, 파일 시스템 시계 정밀도와 무관하게 함
        """
        stat = os.stat(self.clip)
        with open(self.clip, "wb") as handle:
            handle.write(b"w" * stat.st_size)
        os.utime(self.clip, ns=(SHARED_MTIME_NS, SHARED_MTIME_NS))
        self.assertEqual(os.stat(self.clip).st_mtime_ns, SHARED_MTIME_NS)

    def test_same_content_copy_moves_after_the_source_is_gone(self) -> None:
        self.store.set_crop_exclusion(self.clip, True)
        elsewhere = os.path.join(self.root_other(), "copy.mp4")
        os.makedirs(os.path.dirname(elsewhere), exist_ok=True)
        self._copy(self.clip, elsewhere)
        identity = self._identity(elsewhere)
        os.remove(self.clip)
        self.store.sync_designations({elsewhere: identity})
        self.assertEqual(self._crop_paths(), {elsewhere})
        self.assertEqual(self.store.load_crop_exclusions([elsewhere]), frozenset({elsewhere}))

    def test_manual_frame_of_a_copy_elsewhere_is_applied(self) -> None:
        """보고 사례: 수동 활성 화면이 있는 영상의 같은 내용 복사본도 그 화면으로 판정됨"""
        manual = ActiveFrame(1600, 1000, 260, 40)
        self.store.set_manual_active_frame(self.clip, manual, frame_width=1920, frame_height=1080)
        other_root = self.root_other()
        os.makedirs(other_root, exist_ok=True)
        copy_path = os.path.join(other_root, "Solo cam - video 2.mp4")
        self._copy(self.clip, copy_path)
        self.store.sync_designations({copy_path: self._identity(copy_path)})
        self.assertEqual(
            self.store.load_manual_active_frames({copy_path: (1920, 1080)}),
            {copy_path: manual},
        )
        self.assertEqual(
            self.store.load_manual_active_frames({self.clip: (1920, 1080)}),
            {self.clip: manual},
        )

    def test_layout_backfills_the_content_key_of_an_old_row(self) -> None:
        """내용 키가 비어 있던 지정 행도 지문을 한 번 채워 새 경로를 따라갈 준비가 됨"""
        self.store.count()
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO frame_analysis_crop_exclude (source_path, exclude_crop) VALUES (?, 1)",
            (self.clip,),
        )
        conn.commit()
        conn.close()
        stat = os.stat(self.clip)
        self.assertEqual(self.store.designation_sizes(), {stat.st_size})
        conn = sqlite3.connect(self.db_path)
        stored = conn.execute(
            "SELECT filesize_bytes, fingerprint FROM frame_analysis_crop_exclude WHERE source_path = ?",
            (self.clip,),
        ).fetchone()
        conn.close()
        self.assertEqual(stored[0], stat.st_size)
        self.assertIsNotNone(stored[1])

    def test_designation_sizes_lists_saved_sizes_only(self) -> None:
        self.assertEqual(self.store.designation_sizes(), set())
        self.store.set_crop_exclusion(self.clip, True)
        stat = os.stat(self.clip)
        self.assertEqual(self.store.designation_sizes(), {stat.st_size})

    def root_other(self) -> str:
        return os.path.join(self.tmp_dir, "another_root")

    def test_empty_scan_changes_nothing(self) -> None:
        self.store.set_crop_exclusion(self.clip, True)
        self.assertEqual(self.store.sync_designations({}), [])
        self.assertEqual(self._crop_paths(), {self.clip})

    def test_data_cleanup_counts_and_clears_rows_created_by_a_copy(self) -> None:
        self.store.set_crop_exclusion(self.clip, True)
        copy_path = os.path.join(self.root, "copy.mp4")
        with open(self.clip, "rb") as src, open(copy_path, "wb") as dst:
            dst.write(src.read())
        self.store.sync_designations({copy_path: self._identity(copy_path)})
        self.assertEqual(self.store.count_crop_exclusions([self.root]), 2)
        self.assertEqual(self.store.clear_crop_exclusions([self.root]), 2)
        self.assertEqual(self._crop_paths(), set())


class TestFrameStoreScopedCleanupCost(_StoreTestCase):
    """정리 범위 판정이 행 수에 비례해 폴더를 훑지 않는지"""

    ROW_COUNT: int = 2_000

    def setUp(self) -> None:
        super().setUp()
        roots = tempfile.TemporaryDirectory()
        self.addCleanup(roots.cleanup)
        self.root_a = os.path.join(roots.name, "root_dir_a")
        os.makedirs(self.root_a, exist_ok=True)

    def test_thousands_of_rows_scan_folder_once(self) -> None:
        """수천 행 화질 분석 캐시를 현재 폴더 범위로 셀 때 폴더 파싱과 폴더 훑기가 행 수를 따르지 않는지 검증

        - 내용 행 소속 판정은 폴더의 지금 파일 지문을 읽으므로, 빈 폴더에서는 파일 읽기가 없어야 함
        """
        for index in range(self.ROW_COUNT):
            self.store.save(
                make_frame_record(f"clip_{index}.mp4", fingerprint=f"{index:032x}")
            )
        with (
            patch.object(paths_module, "parse_root_dirs", wraps=paths_module.parse_root_dirs) as parse,
            patch.object(paths_module.os.path, "isfile", wraps=os.path.isfile) as isfile,
            patch.object(paths_module.os, "scandir", wraps=os.scandir) as scandir,
        ):
            self.assertEqual(self.store.count_for_roots([self.root_a]), 0)
        self.assertLessEqual(parse.call_count, 2)
        self.assertEqual(isfile.call_count, 0)
        self.assertLessEqual(scandir.call_count, 2)


class TestFrameStoreLifecycle(_StoreTestCase):
    """생성 시 파일을 만들지 않고, 두 스레드가 각자의 연결을 하나씩 재사용하는지 검증"""

    def test_constructor_does_not_create_the_database_file(self) -> None:
        self.assertFalse(os.path.exists(self.db_path))
        self.assertEqual(self.store.db_path, self.db_path)
        self.assertEqual(self.store.count(), 0)
        self.assertTrue(os.path.exists(self.db_path))

    def test_two_threads_reuse_one_connection_each(self) -> None:
        """동시에 살아 있는 두 스레드가 각자 연결 하나를 열어 두 번 저장에 재사용하는지 검증"""
        real_connect = sqlite3.connect
        first_saved = threading.Event()
        release_first = threading.Event()
        errors: list[BaseException] = []

        def _save_first() -> None:
            try:
                self.store.save(make_frame_record("a.mp4"))
                first_saved.set()
                release_first.wait(timeout=10)
                self.store.save(make_frame_record("a.mp4"))
            except BaseException as error:
                errors.append(error)

        def _save_second() -> None:
            try:
                first_saved.wait(timeout=10)
                self.store.save(make_frame_record("b.mp4"))
                self.store.save(make_frame_record("b.mp4"))
                release_first.set()
            except BaseException as error:
                errors.append(error)

        with patch(
            "src.service.frame_analysis.frame_store_connections.sqlite3.connect",
            side_effect=real_connect,
        ) as connect:
            first = threading.Thread(target=_save_first)
            second = threading.Thread(target=_save_second)
            first.start()
            second.start()
            first.join(timeout=30)
            second.join(timeout=30)
            self.assertEqual(len(self.store._connections.connections), 2)
        self.assertEqual(errors, [])
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertEqual(connect.call_count, 2)
        self.assertEqual(self.store.count(), 2)

    def test_two_threads_at_a_barrier_open_one_connection_each(self) -> None:
        """barrier로 두 스레드를 함께 살린 뒤 각자 연결 하나를 열어 두 번 저장에 재사용하는지 검증"""
        real_connect = sqlite3.connect
        barrier = threading.Barrier(2, timeout=10)
        errors: list[BaseException] = []
        opened: list[int] = []
        # - 표 준비를 먼저 마쳐 두 워커가 같은 WAL 전환을 동시에 시작하는 경합을 없앰
        self.store.count()

        def _record_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            opened.append(threading.get_ident())
            return real_connect(*args, **kwargs)

        def _save_twice(name: str) -> None:
            try:
                barrier.wait()
                self.store.save(make_frame_record(name))
                first = self.store._connections.connections[threading.get_ident()]
                barrier.wait()
                self.store.save(make_frame_record(name))
                self.assertIs(self.store._connections.connections[threading.get_ident()], first)
            except BaseException as error:
                errors.append(error)

        with patch(
            "src.service.frame_analysis.frame_store_connections.sqlite3.connect",
            side_effect=_record_connect,
        ):
            threads = [
                threading.Thread(target=_save_twice, args=(name,)) for name in ("a.mp4", "b.mp4")
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
            self.assertEqual(len(self.store._connections.connections), 3)
        self.assertEqual(errors, [])
        self.assertFalse(any(thread.is_alive() for thread in threads))
        worker_idents = [thread.ident for thread in threads if thread.ident is not None]
        self.assertEqual(sorted(opened), sorted(worker_idents))
        self.assertEqual(self.store.count(), 2)

    def test_temp_folder_is_removable_after_close(self) -> None:
        """닫은 뒤 보조 파일이 남지 않아 임시 폴더의 DB 파일을 지울 수 있는지 검증"""
        self.store.save(make_frame_record("a.mp4"))
        self.store.close()
        os.remove(self.db_path)
        self.assertFalse(os.path.exists(self.db_path))


class TestFrameStoreWriteAtomicity(_StoreTestCase):
    """쓰기 트랜잭션이 중간 실패나 COMMIT 실패 때 이전 행을 그대로 남기는지 검증"""

    def _clip(self, root: str | None = None, name: str = "clip.mp4", payload: bytes = b"a" * 64) -> str:
        folder = self.tmp_dir if root is None else root
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "wb") as handle:
            handle.write(payload)
        os.utime(path, ns=(SHARED_MTIME_NS, SHARED_MTIME_NS))
        return path

    def _record_for(self, path: str) -> FrameAnalysisRecord:
        stat = os.stat(path)
        return make_frame_record(
            os.path.basename(path),
            size=stat.st_size,
            mtime=stat.st_mtime_ns,
            fingerprint=compute_fingerprint(path, stat.st_size),
        )

    def _identity(self, path: str) -> tuple[int, str]:
        stat = os.stat(path)
        return (stat.st_size, compute_fingerprint(path, stat.st_size))

    def _paths(self, table: str) -> set[str]:
        return {str(row[0]) for row in self._rows(f"SELECT source_path FROM {table}")}

    def test_failed_save_keeps_the_result_and_legacy_rows(self) -> None:
        """저장 중 옛 행 삭제가 실패하면 새 결과 행도 남지 않고, 재시도는 한 행만 남김"""
        clip = self._clip()
        record = self._record_for(clip)
        self._insert_legacy_row(filename=record.filename, size=record.filesize_bytes, mtime=record.mtime_ns)
        self._install_failure(prefix=f"DELETE FROM {FRAME_ANALYSIS_LEGACY_TABLE}")

        with self.assertRaises(sqlite3.OperationalError):
            self.store.save(record)
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self._rows(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_TABLE}"), [(0,)])
        self.assertEqual(self._rows(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_LEGACY_TABLE}"), [(1,)])

        self.store.save(record)
        self.assertEqual(self._rows(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_TABLE}"), [(1,)])
        self.assertEqual(self._rows(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_LEGACY_TABLE}"), [(0,)])

    def test_failed_scoped_delete_keeps_the_result_and_legacy_rows(self) -> None:
        """범위 삭제 중 옛 행 삭제가 실패하면 내용 행도 남고, 재시도는 둘 다 지움"""
        root = os.path.join(self.tmp_dir, "work")
        clip = self._clip(root)
        record = self._record_for(clip)
        self.store.save(record)
        self._insert_legacy_row(filename=os.path.basename(clip), size=7, mtime=SHARED_MTIME_NS)
        self._install_failure(prefix=f"DELETE FROM {FRAME_ANALYSIS_LEGACY_TABLE}")

        with self.assertRaises(sqlite3.OperationalError):
            self.store.clear_for_roots([root])
        self.assertEqual(self.store.count(), 2)
        self.assertEqual(self.store.count_for_roots([root]), 2)

        self.assertEqual(self.store.clear_for_roots([root]), 2)
        self.assertEqual(self.store.count(), 0)

    def test_failed_designation_replace_keeps_the_previous_row(self) -> None:
        """사용자 지정 교체의 두 번째 SQL이 실패해도 이전 지정 행이 그대로 남음"""
        clip = self._clip()
        self.store.set_manual_active_frame(
            clip, ActiveFrame(720, 1080, 600, 0), frame_width=1920, frame_height=1080
        )
        self._install_failure(prefix=f"INSERT OR REPLACE INTO {FRAME_ANALYSIS_MANUAL_FRAME_TABLE}")

        with self.assertRaises(sqlite3.OperationalError):
            self.store.set_manual_active_frame(
                clip, ActiveFrame(1280, 720, 0, 0), frame_width=1920, frame_height=1080
            )
        rows = self.store.read_manual_active_frame_rows()
        self.assertEqual(
            [(row.manual_x, row.manual_y, row.manual_width, row.manual_height) for row in rows],
            [(600, 0, 720, 1080)],
        )

        self.store.set_manual_active_frame(
            clip, ActiveFrame(1280, 720, 0, 0), frame_width=1920, frame_height=1080
        )
        rows = self.store.read_manual_active_frame_rows()
        self.assertEqual(
            [(row.manual_x, row.manual_y, row.manual_width, row.manual_height) for row in rows],
            [(0, 0, 1280, 720)],
        )

    def test_failed_designation_commit_keeps_the_previous_row(self) -> None:
        """지정 삭제의 COMMIT만 실패해도 이전 지정 행이 살아 있음"""
        clip = self._clip()
        self.store.set_vr_override(source_path=clip, filename=os.path.basename(clip), manual_vr=True)
        self._install_failure(prefix="COMMIT")

        with self.assertRaises(sqlite3.OperationalError):
            self.store.set_vr_override(source_path=clip, filename=os.path.basename(clip), manual_vr=False)
        self.assertEqual(self.store.load_vr_overrides([clip]), frozenset({clip}))

        self.store.set_vr_override(source_path=clip, filename=os.path.basename(clip), manual_vr=False)
        self.assertEqual(self.store.load_vr_overrides([clip]), frozenset())

    def _seed_moved_designations(self) -> tuple[str, str]:
        root = os.path.join(self.tmp_dir, "work")
        clip = self._clip(root, name="Solo cam - video 2.mp4")
        self.store.set_vr_override(source_path=clip, filename=os.path.basename(clip), manual_vr=True)
        self.store.set_crop_exclusion(clip, True)
        self.store.set_manual_active_frame(
            clip, ActiveFrame(720, 1080, 600, 0), frame_width=1920, frame_height=1080
        )
        moved = os.path.join(root, "moved.mp4")
        os.rename(clip, moved)
        return clip, moved

    def _table_rows(self) -> dict[str, set[str]]:
        """지정 표 세 개의 경로 집합을 표별로 따로 반환"""
        return {
            FRAME_ANALYSIS_VR_TABLE: self._paths(FRAME_ANALYSIS_VR_TABLE),
            FRAME_ANALYSIS_CROP_TABLE: self._paths(FRAME_ANALYSIS_CROP_TABLE),
            FRAME_ANALYSIS_MANUAL_FRAME_TABLE: self._paths(FRAME_ANALYSIS_MANUAL_FRAME_TABLE),
        }

    def test_failed_move_sync_on_second_table_keeps_all_previous_rows(self) -> None:
        """이동 동기화가 두 번째 표에서 실패하면 먼저 옮긴 표까지 모두 이전 경로로 되돌림"""
        clip, moved = self._seed_moved_designations()
        before = {
            FRAME_ANALYSIS_VR_TABLE: {clip},
            FRAME_ANALYSIS_CROP_TABLE: {clip},
            FRAME_ANALYSIS_MANUAL_FRAME_TABLE: {clip},
        }
        self.assertEqual(self._table_rows(), before)
        self._install_failure(prefix=f"INSERT OR REPLACE INTO {FRAME_ANALYSIS_CROP_TABLE}")

        with self.assertRaises(sqlite3.OperationalError):
            self.store.sync_designations({moved: self._identity(moved)})
        self.assertEqual(self._table_rows(), before)

        self.store.sync_designations({moved: self._identity(moved)})
        self.assertEqual(
            self._table_rows(),
            {
                FRAME_ANALYSIS_VR_TABLE: {moved},
                FRAME_ANALYSIS_CROP_TABLE: {moved},
                FRAME_ANALYSIS_MANUAL_FRAME_TABLE: {moved},
            },
        )

    def test_failed_move_sync_commit_keeps_all_previous_rows(self) -> None:
        """이동 동기화의 COMMIT만 실패해도 모든 표가 이전 경로에 남음"""
        clip, moved = self._seed_moved_designations()
        before = {
            FRAME_ANALYSIS_VR_TABLE: {clip},
            FRAME_ANALYSIS_CROP_TABLE: {clip},
            FRAME_ANALYSIS_MANUAL_FRAME_TABLE: {clip},
        }
        self.assertEqual(self._table_rows(), before)
        self._install_failure(prefix="COMMIT")

        with self.assertRaises(sqlite3.OperationalError):
            self.store.sync_designations({moved: self._identity(moved)})
        self.assertEqual(self._table_rows(), before)

        self.store.sync_designations({moved: self._identity(moved)})
        self.assertEqual(
            self._table_rows(),
            {
                FRAME_ANALYSIS_VR_TABLE: {moved},
                FRAME_ANALYSIS_CROP_TABLE: {moved},
                FRAME_ANALYSIS_MANUAL_FRAME_TABLE: {moved},
            },
        )

    def test_lock_retry_writes_each_row_once(self) -> None:
        """COMMIT이 잠금으로 실패해 재시도해도 저장과 이동이 행을 중복시키지 않음"""
        clip = self._clip()
        record = self._record_for(clip)
        self._insert_legacy_row(filename=record.filename, size=record.filesize_bytes, mtime=record.mtime_ns)
        self._install_failure(prefix="COMMIT", message="database is locked")
        self.store.save(record)
        self.assertEqual(self._rows(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_TABLE}"), [(1,)])
        self.assertEqual(self._rows(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_LEGACY_TABLE}"), [(0,)])

        self.store.set_crop_exclusion(clip, True)
        moved = os.path.join(self.tmp_dir, "moved.mp4")
        os.rename(clip, moved)
        self._install_failure(prefix="COMMIT", message="database is locked")
        moves = self.store.sync_designations({moved: self._identity(moved)})
        self.assertEqual(len(moves), 1)
        self.assertEqual(self._paths(FRAME_ANALYSIS_CROP_TABLE), {moved})
        self.assertEqual(self._rows(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_CROP_TABLE}"), [(1,)])

    def test_promotion_keeps_the_found_fingerprint_when_the_begin_fails(self) -> None:
        """승격 BEGIN이 실패하면 경고만 남기고 찾은 지문을 돌려줌"""
        clip = self._clip()
        stat = os.stat(clip)
        key = (os.path.basename(clip), stat.st_size, stat.st_mtime_ns)
        expected = compute_fingerprint(clip, stat.st_size)
        self._insert_legacy_row(filename=key[0], size=key[1], mtime=key[2])
        self._install_failure(prefix="BEGIN IMMEDIATE")

        with self.assertLogs("src.service.frame_analysis.frame_record_repository", level="WARNING"):
            self.assertEqual(self.store.resolve_content_keys([(key, clip)]), {key: expected})
        self.assertEqual(self._rows(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_LEGACY_TABLE}"), [(1,)])

    def test_promotion_keeps_the_found_fingerprint_when_the_commit_fails(self) -> None:
        """승격 COMMIT이 실패하면 채운 지문을 되돌리고 찾은 지문은 돌려줌"""
        clip = self._clip()
        stat = os.stat(clip)
        key = (os.path.basename(clip), stat.st_size, stat.st_mtime_ns)
        expected = compute_fingerprint(clip, stat.st_size)
        self._insert_legacy_row(filename=key[0], size=key[1], mtime=key[2])
        self._install_failure(prefix="COMMIT")

        with self.assertLogs("src.service.frame_analysis.frame_record_repository", level="WARNING"):
            self.assertEqual(self.store.resolve_content_keys([(key, clip)]), {key: expected})
        self.assertEqual(self._rows(f"SELECT fingerprint FROM {FRAME_ANALYSIS_LEGACY_TABLE}"), [(None,)])

    def test_save_discards_connection_when_commit_and_rollback_fail(self) -> None:
        """저장의 COMMIT과 ROLLBACK이 함께 실패하면 남은 연결을 버리고 다음 저장은 새 연결로 성공"""
        clip = self._clip()
        record = self._record_for(clip)
        self._install_transaction_cleanup_failure()

        with self.assertRaises(sqlite3.OperationalError):
            self.store.save(record)
        self.assertNotIn(threading.get_ident(), self.store._connections.connections)

        self.store.save(record)
        self.assertEqual(self._rows(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_TABLE}"), [(1,)])

    def test_promotion_discards_connection_when_commit_and_rollback_fail(self) -> None:
        """승격의 COMMIT과 ROLLBACK이 함께 실패해도 찾은 지문을 돌려주고 남은 연결을 버림"""
        clip = self._clip()
        stat = os.stat(clip)
        key = (os.path.basename(clip), stat.st_size, stat.st_mtime_ns)
        expected = compute_fingerprint(clip, stat.st_size)
        self._insert_legacy_row(filename=key[0], size=key[1], mtime=key[2])
        self._install_transaction_cleanup_failure()

        with self.assertLogs("src.service.frame_analysis.frame_record_repository", level="WARNING"):
            self.assertEqual(self.store.resolve_content_keys([(key, clip)]), {key: expected})
        self.assertNotIn(threading.get_ident(), self.store._connections.connections)

        self.assertEqual(self.store.resolve_content_keys([(key, clip)]), {key: expected})

    def test_lock_retry_uses_five_attempts_and_doubling_waits(self) -> None:
        """잠금 오류가 계속되면 정해진 횟수와 간격으로만 재시도하고 그대로 올리는지 검증"""
        waits: list[float] = []
        store = FrameAnalysisStore(self.db_path, sleep=waits.append)
        self.addCleanup(store.close)
        real = store._connections.connection()
        proxy = _InjectedFailureConnection(
            real, fail_prefix="SELECT", message="database is locked", always=True
        )
        store._connections.connections[threading.get_ident()] = cast("sqlite3.Connection", proxy)

        with self.assertRaises(sqlite3.OperationalError):
            store.count()
        self.assertEqual(waits, [0.05, 0.10, 0.20, 0.40])
        self.assertEqual(len(proxy.statements), 5)

    def test_lock_retry_covers_first_connection_setup(self) -> None:
        """첫 연결의 표 준비가 잠금으로 실패해도 다시 열어 작업을 마치는지 검증"""
        waits: list[float] = []
        store = FrameAnalysisStore(self.db_path, sleep=waits.append)
        self.addCleanup(store.close)
        attempts: list[int] = []

        def locked_once(conn: sqlite3.Connection) -> None:
            attempts.append(1)
            if len(attempts) == 1:
                raise sqlite3.OperationalError("database is locked")
            prepare_cache_tables(conn)

        with patch("src.service.frame_analysis.frame_store_connections.prepare_cache_tables", locked_once):
            self.assertEqual(store.count(), 0)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(waits, [0.05])

    def test_service_module_has_no_hand_written_transactions(self) -> None:
        """SQL을 소유한 모듈이 BEGIN/COMMIT/ROLLBACK을 직접 실행하지 않는지 AST로 확인"""
        owners = (
            (FrameRecordRepository.__name__, FrameRecordRepository.__module__),
            (FrameDesignationRepository.__name__, FrameDesignationRepository.__module__),
            (FrameStoreConnections.__name__, FrameStoreConnections.__module__),
            ("frame_analysis_schema", prepare_cache_tables.__module__),
        )
        for name, module_name in owners:
            source = inspect.getsource(sys.modules[module_name])
            self.assertEqual(_manual_transaction_calls(source), [], name)


class TestManualTransactionDetection(unittest.TestCase):
    """수동 트랜잭션 호출 탐지가 문자열 실행, 직접 호출, 세미콜론을 모두 잡는지 검증"""

    def test_execute_statements_and_direct_calls_are_detected(self) -> None:
        """`execute` 문자열과 연결의 commit/rollback 직접 호출, 끝 세미콜론을 모두 탐지"""
        source = (
            'conn.execute("BEGIN")\n'
            "conn.execute('COMMIT')\n"
            'conn.execute("ROLLBACK;--comment")\n'
            "conn.commit()\n"
            "self.connection().rollback()\n"
        )
        self.assertEqual(
            _manual_transaction_calls(source),
            ["BEGIN", "COMMIT", "ROLLBACK;--comment", "commit()", "rollback()"],
        )

    def test_regular_statements_and_other_calls_are_ignored(self) -> None:
        """트랜잭션 키워드가 아닌 SQL과 연결이 아닌 객체의 commit/rollback은 탐지하지 않음"""
        source = (
            'conn.execute("SELECT 1")\n'
            'conn.execute("COMMIT_TS = 1")\n'
            "rows.commit(force=True)\n"
            "editor.rollback()\n"
        )
        self.assertEqual(_manual_transaction_calls(source), [])


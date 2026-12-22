"""인코딩 결과 지문과 태그 이름 이력(encode_output_history) 단위 테스트"""

import contextlib
import os
import sqlite3
import struct
import tempfile
import unittest
from collections.abc import Iterable
from typing import Any
from unittest import mock

from src.core.encode.encode_fingerprint import EncodeFingerprint, compute_encode_fingerprint
from src.core.encode_tag import ENCODE_TAG_MODE_OFF, ENCODE_TAG_MODE_VISIBLE
from src.core.mp4_xtra import XTRA_KEYWORDS_NAME, XTRA_RATING_NAME, text_item, uint64_item, write_mp4_xtra
from src.service.analysis_store import AnalysisStore
from src.service.analysis_store_schema import ANALYSIS_TABLE_NAME
from src.service.encode import encode_output_history
from src.service.encode.encode_history import EncodeHistory
from src.service.encode.encode_output_history import (
    EncodeOutputHistory,
    query_known_tag_names,
    record_done_output,
)


def _box(box_type: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), box_type) + payload


def _mp4_bytes(mdat_payload: bytes = b"\x01\x02\x03\x04" * 16) -> bytes:
    return _box(b"ftyp", b"isom") + _box(b"mdat", mdat_payload) + _box(b"moov", b"")


class TestEncodeOutputHistory(unittest.TestCase):
    """결과 지문 기록과 조회, 이동/이름 변경/탐색기 편집 후 일치, 보존 정책을 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.db_path = os.path.join(self.root, "video_cache.sqlite3")
        self.history = EncodeOutputHistory(self.db_path, sleep=lambda _s: None)

    def tearDown(self) -> None:
        self.history.close()
        self._tmp.cleanup()

    def _write(self, name: str, data: bytes) -> str:
        path = os.path.join(self.root, name)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def test_record_and_match_across_move_rename_and_xtra_edit(self) -> None:
        """이동, 이름 변경, 탐색기 Xtra 편집(moov 변경) 뒤에도 지문이 일치함을 검증"""
        mp4 = self._write("out.mp4", _mp4_bytes())
        fp = compute_encode_fingerprint(mp4)
        self.history.record_output(fingerprint=fp, output_path=mp4, encoder="hevc_nvenc", quality=22.0)
        self.assertEqual(len(self.history.find_by_size(fp.size)), 1)

        moved = os.path.join(self.root, "moved_name.mp4")
        os.replace(mp4, moved)
        write_mp4_xtra(moved, [text_item(XTRA_KEYWORDS_NAME, ["사용자태그"]), uint64_item(XTRA_RATING_NAME, 50)])

        other = self._write("other.mp4", _mp4_bytes(b"\xff" * 80))
        other_fp = compute_encode_fingerprint(other)
        matched = self.history.match_fingerprints({moved: fp.size, other: other_fp.size})
        self.assertEqual(matched, {moved})
        self.assertEqual(self.history.match_fingerprints({}), set())

    def test_tag_name_history_records_visible_only_and_deduplicates(self) -> None:
        """visible로 쓴 태그 이름만 이력에 남고 중복은 무시됨을 검증"""
        mkv = self._write("out.mkv", b"mkv-content")
        record_done_output(
            self.history,
            output_path=mkv,
            encoder="libx265",
            quality=22.0,
            tag_mode=ENCODE_TAG_MODE_VISIBLE,
            tag_name="first_tag",
        )
        record_done_output(
            self.history,
            output_path=mkv,
            encoder="libx265",
            quality=22.0,
            tag_mode=ENCODE_TAG_MODE_VISIBLE,
            tag_name="first_tag",
        )
        record_done_output(
            self.history,
            output_path=mkv,
            encoder="libx265",
            quality=22.0,
            tag_mode=ENCODE_TAG_MODE_OFF,
            tag_name="ignored_off_tag",
        )
        self.assertEqual(query_known_tag_names(self.history), ("first_tag",))

    def test_fingerprint_failure_logs_warning_without_raising(self) -> None:
        """mdat이 없는 MP4에서 지문 계산이 실패해도 예외를 내지 않고 태그 이력은 남김을 검증"""
        no_mdat = self._write("no_mdat.mp4", _box(b"ftyp", b"isom") + _box(b"moov", b""))
        with self.assertLogs("src.service.encode.encode_output_history", level="WARNING"):
            record_done_output(
                self.history,
                output_path=no_mdat,
                encoder="libx264",
                quality=23.0,
                tag_mode=ENCODE_TAG_MODE_VISIBLE,
                tag_name="re_encoded",
            )
        self.assertEqual(self.history.list_tag_names(), ("re_encoded",))

    def test_analysis_clear_and_batch_delete_preserve_output_and_tag_history(self) -> None:
        """분석 캐시 비우기, 스키마 재생성, 배치 삭제가 결과 이력과 태그 이름 이력을 지우지 않음을 검증"""
        mkv = self._write("keep.mkv", b"keep-data")
        record_done_output(
            self.history,
            output_path=mkv,
            encoder="hevc_nvenc",
            quality=22.0,
            tag_mode=ENCODE_TAG_MODE_VISIBLE,
            tag_name="kept_tag",
        )
        fp = compute_encode_fingerprint(mkv)

        store = AnalysisStore(self.db_path)
        store.clear()
        store.close()

        encode_hist = EncodeHistory(self.db_path, sleep=lambda _s: None)
        batch_id = encode_hist.create_batch(self.root, "{}", [])
        encode_hist.delete_batch(batch_id)
        encode_hist.close()

        self.assertEqual(self.history.match_fingerprints({mkv: fp.size}), {mkv})
        self.assertEqual(self.history.list_tag_names(), ("kept_tag",))

    def test_schema_recreation_and_corrupt_db_preservation(self) -> None:
        """분석 테이블 재생성 시 이력이 유지되고, 손상 DB 보존(.corrupt-*) 시에도 파일이 보존됨을 검증"""
        mkv = self._write("corrupt_test.mkv", b"data")
        record_done_output(
            self.history,
            output_path=mkv,
            encoder="hevc_nvenc",
            quality=22.0,
            tag_mode=ENCODE_TAG_MODE_VISIBLE,
            tag_name="corrupt_kept",
        )
        self.history.close()

        # 1. video_props 스키마 불일치로 분석 테이블만 재생성해도 이력 테이블은 유지됨
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(f"DROP TABLE IF EXISTS {ANALYSIS_TABLE_NAME}")
            conn.execute(f"CREATE TABLE {ANALYSIS_TABLE_NAME} (broken INTEGER)")
            conn.commit()
        store = AnalysisStore(self.db_path)
        store.clear()
        store.close()

        reopened = EncodeOutputHistory(self.db_path, sleep=lambda _s: None)
        try:
            self.assertEqual(reopened.list_tag_names(), ("corrupt_kept",))
        finally:
            reopened.close()

        # 2. 손상(DatabaseError) 시 .corrupt-* 보존본이 생성되고 기존 테이블이 남음
        with contextlib.closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.commit()
        with open(self.db_path, "r+b") as handle:
            handle.seek(0)
            handle.write(b"NOT_A_VALID_SQLITE_HEADER")
        store2 = AnalysisStore(self.db_path)
        store2.clear()
        store2.close()

        preserved = [f for f in os.listdir(self.root) if ".corrupt-" in f and not f.endswith(("-wal", "-shm"))]
        self.assertEqual(len(preserved), 1)
        self.assertGreater(os.path.getsize(os.path.join(self.root, preserved[0])), 0)

    def test_locked_error_retries_and_succeeds(self) -> None:
        """SQLite 잠금(OperationalError) 발생 시 짧은 대기 후 재시도해 성공함을 검증"""
        sleeps: list[float] = []
        hist = EncodeOutputHistory(self.db_path, sleep=sleeps.append)
        real_conn = hist._connection()
        calls = 0

        class _FlakyConn:
            def execute(self, sql: str, params: tuple[object, ...] = ()) -> sqlite3.Cursor:
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise sqlite3.OperationalError("database is locked")
                return real_conn.execute(sql, params)

        try:
            with mock.patch.object(hist, "_connection", return_value=_FlakyConn()):
                hist.record_tag_name("retried_tag")
            self.assertEqual(sleeps, [0.05])
            self.assertEqual(hist.list_tag_names(), ("retried_tag",))
        finally:
            hist.close()

    def test_match_fingerprints_chunks_large_candidate_sizes(self) -> None:
        """바인드 변수 상한을 넘기는 대량 크기 후보도 청크 분할 조회로 정상 대조됨을 검증"""
        target = self._write("target.mp4", _mp4_bytes(b"\xaa" * 64))
        fp = compute_encode_fingerprint(target)
        self.history.record_output(fingerprint=fp, output_path=target, encoder="libx265", quality=22.0)

        candidates = {f"fake_{i}.mp4": 10_000 + i for i in range(1_200)}
        candidates[target] = fp.size
        self.assertEqual(self.history.match_fingerprints(candidates), {target})


class TestScopedOutputCleanup(unittest.TestCase):
    """인코딩 완료 이력의 정리 범위별 건수와 비우기, 태그 이름 이력 보존"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root_a = os.path.join(self._tmp.name, "root_dir_a")
        self.root_b = os.path.join(self._tmp.name, "root_dir_b")
        for path in (self.root_a, self.root_b):
            os.makedirs(path, exist_ok=True)
        self.db_path = os.path.join(self._tmp.name, "video_cache.sqlite3")
        self.history = EncodeOutputHistory(self.db_path, sleep=lambda _s: None)
        self.addCleanup(self.history.close)

    def _record(self, path: str, size: int) -> str:
        self.history.record_output(
            fingerprint=EncodeFingerprint(size=size, digest=f"{size:032x}"),
            output_path=path,
            encoder="hevc_nvenc",
            quality=22.0,
        )
        return path

    def test_outputs_are_counted_and_cleared_by_output_path_scope(self) -> None:
        path_a = self._record(os.path.join(self.root_a, "out.mp4"), 10)
        path_b = self._record(os.path.join(self.root_b, "out.mp4"), 11)
        self.assertEqual(self.history.count_outputs([self.root_a]), 1)
        self.assertEqual(self.history.clear_outputs([self.root_a]), 1)
        self.assertEqual(self.history.count_outputs(), 1)
        self.assertEqual(self.history.find_by_size(10), [])
        self.assertEqual([r.output_path for r in self.history.find_by_size(11)], [path_b])
        self.assertEqual(self.history.clear_outputs(), 1)
        self.assertEqual(self.history.count_outputs(), 0)
        self.assertFalse(os.path.exists(path_a))

    def test_tag_name_history_survives_clearing_outputs(self) -> None:
        self._record(os.path.join(self.root_a, "out.mp4"), 10)
        self.history.record_tag_name("video_scripts_encode")
        self.assertEqual(self.history.clear_outputs(), 1)
        self.assertEqual(self.history.list_tag_names(), ("video_scripts_encode",))

    def test_clearing_without_matching_rows_is_noop(self) -> None:
        self._record(os.path.join(self.root_b, "out.mp4"), 10)
        self.assertEqual(self.history.clear_outputs([self.root_a]), 0)
        self.assertEqual(self.history.count_outputs(), 1)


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


class TestOutputHistoryTransactionRecovery(unittest.TestCase):
    """공용 트랜잭션 롤백과 더티 연결 폐기 뒤 같은 스레드 재쓰기"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = os.path.join(self._tmp.name, "video_cache.sqlite3")
        self.history = EncodeOutputHistory(self.db_path, sleep=lambda _s: None)
        self.addCleanup(self.history.close)

    def _record(self, size: int = 10) -> None:
        self.history.record_output(
            fingerprint=EncodeFingerprint(size=size, digest=f"{size:032x}"),
            output_path=os.path.join(self._tmp.name, "out.mp4"),
            encoder="hevc_nvenc",
            quality=22.0,
        )

    def test_write_exception_rolls_back_and_keeps_connection_clean(self) -> None:
        """본문 예외는 롤백되고 연결은 트랜잭션 없이 다음 쓰기에 다시 쓰임"""
        self.assertEqual(self.history.count_outputs(), 0)
        with sqlite3.connect(self.db_path) as setup:
            setup.execute(
                "CREATE TRIGGER fail_output BEFORE INSERT ON encode_output "
                "BEGIN SELECT RAISE(ABORT, 'boom'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self._record()
        self.assertEqual(self.history.count_outputs(), 0)
        self.assertFalse(self.history._connection().in_transaction)
        with sqlite3.connect(self.db_path) as setup:
            setup.execute("DROP TRIGGER fail_output")
        self._record()
        self.assertEqual(self.history.count_outputs(), 1)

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

        with mock.patch.object(encode_output_history.sqlite3, "connect", side_effect=_connect):
            with (
                self.assertLogs("src.service.sql_transaction", level="WARNING"),
                self.assertLogs("src.service.encode.encode_output_history", level="WARNING"),
                self.assertRaises(sqlite3.IntegrityError),
            ):
                self._record()
            self.assertEqual(len(wrappers), 1)
            self.assertTrue(wrappers[0].closed)
            self.assertEqual(self.history.count_outputs(), 0)
            self.history.record_tag_name("retry_tag")
            self.assertEqual(self.history.list_tag_names(), ("retry_tag",))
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

        with mock.patch.object(encode_output_history.sqlite3, "connect", side_effect=_connect):
            with (
                self.assertLogs("src.service.sql_transaction", level="WARNING"),
                self.assertLogs("src.service.encode.encode_output_history", level="WARNING"),
            ):
                self._record()
            self.assertEqual(len(wrappers), 1)
            self.assertTrue(wrappers[0].closed)
            self.assertEqual(len(opened), 2)
            self.assertFalse(opened[1].in_transaction)
            self.assertEqual(self.history.count_outputs(), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

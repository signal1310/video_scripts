"""영상별 크기 조절 방식 지정의 저장 왕복, 이관, 정리 검증"""

import os
import sqlite3
import tempfile
import unittest

from src.core.workspace_paths import normalize_root_key
from src.service import analysis_work_records as records
from src.service.designation_content import file_content_identity


class _ConnTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conn = sqlite3.connect(os.path.join(tmp.name, "cache.sqlite3"), isolation_level=None)
        self.addCleanup(self.conn.close)
        roots = tempfile.TemporaryDirectory()
        self.addCleanup(roots.cleanup)
        self.root_a = os.path.join(roots.name, "root_dir_a")
        self.root_b = os.path.join(roots.name, "root_dir_b")
        for path in (self.root_a, self.root_b):
            os.makedirs(path, exist_ok=True)
        self.key_a = normalize_root_key(self.root_a)
        self.key_b = normalize_root_key(self.root_b)


class TestScaleAlgorithmStore(_ConnTestCase):
    """크기 조절 방식 지정 표의 쓰기, 읽기, 범위별 정리"""

    def test_round_trip_keeps_the_map(self) -> None:
        store = {self.key_a: {"a.mp4": "lanczos", "b.mp4": "area"}}
        records.write_manual_targets(self.conn, store, table=records.SCALE_ALGORITHM_TABLE)
        self.assertEqual(
            records.read_manual_targets(self.conn, {}, table=records.SCALE_ALGORITHM_TABLE),
            store,
        )

    def test_tier_table_is_independent_of_the_algorithm_table(self) -> None:
        records.write_manual_targets(self.conn, {self.key_a: {"a.mp4": "720p"}})
        records.write_manual_targets(
            self.conn, {self.key_a: {"a.mp4": "lanczos"}}, table=records.SCALE_ALGORITHM_TABLE
        )
        self.assertEqual(records.read_manual_targets(self.conn, {}), {self.key_a: {"a.mp4": "720p"}})
        self.assertEqual(
            records.read_manual_targets(self.conn, {}, table=records.SCALE_ALGORITHM_TABLE),
            {self.key_a: {"a.mp4": "lanczos"}},
        )

    def test_counts_and_clears_only_rows_inside_the_scope(self) -> None:
        records.write_manual_targets(
            self.conn,
            {self.key_a: {"a.mp4": "lanczos"}, self.key_b: {"b.mp4": "area"}},
            table=records.SCALE_ALGORITHM_TABLE,
        )
        self.assertEqual(
            records.count_manual_targets(
                self.conn, [self.root_a], table=records.SCALE_ALGORITHM_TABLE
            ),
            1,
        )
        self.assertEqual(
            records.clear_manual_targets(
                self.conn, [self.root_a], table=records.SCALE_ALGORITHM_TABLE
            ),
            1,
        )
        self.assertEqual(
            records.read_manual_targets(self.conn, {}, table=records.SCALE_ALGORITHM_TABLE),
            {self.key_b: {"b.mp4": "area"}},
        )

    def test_clearing_only_named_files_keeps_the_others(self) -> None:
        records.write_manual_targets(
            self.conn,
            {self.key_a: {"a.mp4": "lanczos", "b.mp4": "area"}},
            table=records.SCALE_ALGORITHM_TABLE,
        )
        self.assertEqual(
            records.clear_manual_targets(
                self.conn, [self.root_a], ["a.mp4"], table=records.SCALE_ALGORITHM_TABLE
            ),
            1,
        )
        self.assertEqual(
            records.read_manual_targets(self.conn, {}, table=records.SCALE_ALGORITHM_TABLE),
            {self.key_a: {"b.mp4": "area"}},
        )


class TestScaleAlgorithmDesignations(_ConnTestCase):
    """크기 조절 방식 지정이 내용 키를 남기고 새 경로로 옮기거나 복사되는지"""

    def setUp(self) -> None:
        super().setUp()
        self.video = os.path.join(self.root_a, "a.mp4")
        with open(self.video, "wb") as handle:
            handle.write(b"v" * 2048)
        records.write_manual_targets(
            self.conn, {self.key_a: {"a.mp4": "lanczos"}}, table=records.SCALE_ALGORITHM_TABLE
        )

    def _algorithm(self, root_key: str, name: str) -> str | None:
        row = self.conn.execute(
            "SELECT algorithm FROM manual_scale_algorithm WHERE root_key = ? AND filename = ?",
            (root_key, name),
        ).fetchone()
        return None if row is None else str(row[0])

    def _identity(self, path: str) -> tuple[int, str]:
        stat = os.stat(path)
        return (stat.st_size, file_content_identity(path)[1])  # type: ignore[index]

    def test_saving_fills_the_content_key(self) -> None:
        row = self.conn.execute(
            "SELECT filesize_bytes, fingerprint FROM manual_scale_algorithm"
        ).fetchone()
        self.assertIsNotNone(row[0])
        self.assertIsNotNone(row[1])

    def test_rename_inside_a_folder_moves_the_row(self) -> None:
        renamed = os.path.join(self.root_a, "renamed.mp4")
        os.rename(self.video, renamed)
        result = records.sync_scale_algorithm_designations(
            self.conn, found={renamed: self._identity(renamed)}, root_spec=self.root_a
        )
        self.assertEqual(result.moved, [((self.key_a, "a.mp4"), (self.key_a, "renamed.mp4"))])
        self.assertIsNone(self._algorithm(self.key_a, "a.mp4"))
        self.assertEqual(self._algorithm(self.key_a, "renamed.mp4"), "lanczos")

    def test_copy_keeps_the_original_and_is_independent(self) -> None:
        copy_path = os.path.join(self.root_a, "a copy.mp4")
        with open(self.video, "rb") as src, open(copy_path, "wb") as dst:
            dst.write(src.read())
        result = records.sync_scale_algorithm_designations(
            self.conn, found={copy_path: self._identity(copy_path)}, root_spec=self.root_a
        )
        self.assertEqual(result.copied, [((self.key_a, "a.mp4"), (self.key_a, "a copy.mp4"))])
        self.assertEqual(self._algorithm(self.key_a, "a.mp4"), "lanczos")
        self.assertEqual(self._algorithm(self.key_a, "a copy.mp4"), "lanczos")

    def test_content_changed_at_the_same_path_is_reported_stale(self) -> None:
        with open(self.video, "wb") as handle:
            handle.write(b"x" * 2048)
        result = records.sync_scale_algorithm_designations(
            self.conn,
            found={self.video: self._identity(self.video)},
            root_spec=self.root_a,
        )
        self.assertEqual(result.stale, frozenset({(self.key_a, "a.mp4")}))

    def test_unchanged_file_is_not_stale(self) -> None:
        self.assertEqual(
            records.sync_scale_algorithm_designations(
                self.conn, found={}, root_spec=self.root_a
            ).stale,
            frozenset(),
        )

    def test_rewriting_the_same_map_keeps_the_content_key(self) -> None:
        before = self.conn.execute("SELECT fingerprint FROM manual_scale_algorithm").fetchone()[0]
        records.write_manual_targets(
            self.conn, {self.key_a: {"a.mp4": "area"}}, table=records.SCALE_ALGORITHM_TABLE
        )
        after = self.conn.execute(
            "SELECT algorithm, fingerprint FROM manual_scale_algorithm"
        ).fetchone()
        self.assertEqual(tuple(after), ("area", before))


if __name__ == "__main__":
    unittest.main()


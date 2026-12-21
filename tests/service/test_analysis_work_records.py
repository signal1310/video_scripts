"""작업 기록 테이블(출력 해상도 직접 지정, 표 선택 기억, 표 보기 상태)의 저장과 범위별 정리 검증"""

import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from src.core.workspace_paths import normalize_root_key
from src.service import analysis_table_records as table_records
from src.service import analysis_work_records as records
from src.service.designation_content import file_content_identity


class _ConnTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = os.path.join(tmp.name, "cache.sqlite3")
        self.conn = sqlite3.connect(self.db_path, isolation_level=None)
        self.addCleanup(self.conn.close)
        roots = tempfile.TemporaryDirectory()
        self.addCleanup(roots.cleanup)
        self.root_a = os.path.join(roots.name, "root_dir_a")
        self.root_b = os.path.join(roots.name, "root_dir_b")
        for path in (self.root_a, self.root_b):
            os.makedirs(path, exist_ok=True)
        self.key_a = os.path.normcase(os.path.abspath(self.root_a))
        self.key_b = os.path.normcase(os.path.abspath(self.root_b))


class TestManualTargets(_ConnTestCase):
    """직접 지정 맵 저장, 옛 맵 이전, 범위별 건수와 비우기"""

    def test_read_moves_legacy_map_when_the_table_is_first_created(self) -> None:
        legacy = {self.key_a: {"a.mp4": "720p"}}
        self.assertEqual(records.read_manual_targets(self.conn, legacy), legacy)
        self.assertEqual(records.read_manual_targets(self.conn, {self.key_b: {"b.mp4": "keep"}}), legacy)

    def test_legacy_map_is_kept_when_the_table_already_exists(self) -> None:
        records.write_manual_targets(self.conn, {self.key_a: {"a.mp4": "720p"}})
        self.assertEqual(
            records.read_manual_targets(self.conn, {self.key_b: {"b.mp4": "1080p"}}),
            {self.key_a: {"a.mp4": "720p"}},
        )

    def test_write_replaces_the_whole_map(self) -> None:
        records.write_manual_targets(self.conn, {self.key_a: {"a.mp4": "720p"}, self.key_b: {"b.mp4": "keep"}})
        records.write_manual_targets(self.conn, {self.key_b: {"b.mp4": "keep"}})
        self.assertEqual(records.read_manual_targets(self.conn, {}), {self.key_b: {"b.mp4": "keep"}})

    def test_counts_and_clears_only_rows_inside_the_scope(self) -> None:
        records.write_manual_targets(
            self.conn, {self.key_a: {"a.mp4": "720p"}, self.key_b: {"b.mp4": "1080p"}}
        )
        self.assertEqual(records.count_manual_targets(self.conn, [self.root_a]), 1)
        self.assertEqual(records.clear_manual_targets(self.conn, [self.root_a]), 1)
        self.assertEqual(records.read_manual_targets(self.conn, {}), {self.key_b: {"b.mp4": "1080p"}})
        self.assertEqual(records.count_manual_targets(self.conn), 1)

    def test_out_of_scope_key_is_not_counted(self) -> None:
        records.write_manual_targets(self.conn, {"C:/elsewhere": {"x.mp4": "720p"}})
        self.assertEqual(records.count_manual_targets(self.conn, [self.root_a]), 0)
        self.assertEqual(records.clear_manual_targets(self.conn, [self.root_a]), 0)
        self.assertEqual(records.count_manual_targets(self.conn), 1)

    def test_clearing_named_files_keeps_the_other_targets(self) -> None:
        """인코딩 완료 후 파일명을 지정해 지울 때 같은 폴더의 다른 지정은 남는지 검증"""
        records.write_manual_targets(self.conn, {self.key_a: {"a.mp4": "720p", "b.mp4": "1080p"}})
        self.assertEqual(records.clear_manual_targets(self.conn, [self.root_a], ["a.mp4"]), 1)
        self.assertEqual(records.read_manual_targets(self.conn, {}), {self.key_a: {"b.mp4": "1080p"}})

    def test_read_does_not_wait_for_another_writer_when_the_table_exists(self) -> None:
        """다른 연결이 쓰기 잠금을 잡고 있어도 표가 있으면 기다리지 않고 저장된 행을 읽는지 검증"""
        records.write_manual_targets(self.conn, {self.key_a: {"a.mp4": "720p"}})
        records.read_manual_targets(self.conn, {}, table=records.SCALE_ALGORITHM_TABLE)
        reader = sqlite3.connect(self.db_path, timeout=0.2, isolation_level=None)
        self.addCleanup(reader.close)
        writer = sqlite3.connect(self.db_path, isolation_level=None)
        self.addCleanup(writer.close)
        writer.execute("BEGIN IMMEDIATE")
        try:
            self.assertEqual(records.read_manual_targets(reader, {}), {self.key_a: {"a.mp4": "720p"}})
            self.assertEqual(
                records.read_manual_targets(reader, {}, table=records.SCALE_ALGORITHM_TABLE), {}
            )
        finally:
            writer.execute("ROLLBACK")

    def test_first_read_still_migrates_the_legacy_map_once(self) -> None:
        """표가 없을 때는 읽기가 표를 만들며 옛 맵을 한 번만 옮기는지 검증"""
        reader = sqlite3.connect(self.db_path, isolation_level=None)
        self.addCleanup(reader.close)
        legacy = {self.key_a: {"a.mp4": "720p"}}
        self.assertEqual(records.read_manual_targets(reader, legacy), legacy)
        self.assertIsNotNone(
            reader.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='manual_target'"
            ).fetchone()
        )
        self.assertEqual(
            records.read_manual_targets(reader, {self.key_b: {"b.mp4": "keep"}}), legacy
        )


class TestManualTargetDesignations(_ConnTestCase):
    """출력 해상도 직접 지정이 내용 키를 남기고 새 경로로 옮기거나 복사되는지"""

    def setUp(self) -> None:
        super().setUp()
        self.video = os.path.join(self.root_a, "a.mp4")
        with open(self.video, "wb") as handle:
            handle.write(b"v" * 2048)
        records.write_manual_targets(self.conn, {self.key_a: {"a.mp4": "720p"}})

    def _tier(self, root_key: str, name: str) -> str | None:
        row = self.conn.execute(
            "SELECT tier FROM manual_target WHERE root_key = ? AND filename = ?",
            (root_key, name),
        ).fetchone()
        return None if row is None else str(row[0])

    def _identity(self, path: str) -> tuple[int, str]:
        stat = os.stat(path)
        return (stat.st_size, file_content_identity(path)[1])  # type: ignore[index]

    def test_saving_fills_the_content_key_of_a_new_row(self) -> None:
        row = self.conn.execute(
            "SELECT filesize_bytes, fingerprint FROM manual_target"
        ).fetchone()
        self.assertIsNotNone(row[0])
        self.assertIsNotNone(row[1])

    def test_sizes_list_only_rows_with_a_content_key(self) -> None:
        self.assertEqual(records.manual_target_sizes(self.conn), {os.stat(self.video).st_size})

    def test_rename_inside_a_folder_moves_the_row(self) -> None:
        renamed = os.path.join(self.root_a, "renamed.mp4")
        os.rename(self.video, renamed)
        result = records.sync_manual_target_designations(
            self.conn, found={renamed: self._identity(renamed)}, root_spec=self.root_a
        )
        self.assertEqual(result.moved, [((self.key_a, "a.mp4"), (self.key_a, "renamed.mp4"))])
        self.assertEqual(result.copied, [])
        self.assertIsNone(self._tier(self.key_a, "a.mp4"))
        self.assertEqual(self._tier(self.key_a, "renamed.mp4"), "720p")

    def test_move_to_another_work_folder_moves_the_row(self) -> None:
        moved = os.path.join(self.root_b, "a.mp4")
        os.rename(self.video, moved)
        result = records.sync_manual_target_designations(
            self.conn, found={moved: self._identity(moved)}, root_spec=self.root_b
        )
        self.assertEqual(result.moved, [((self.key_a, "a.mp4"), (self.key_b, "a.mp4"))])
        self.assertIsNone(self._tier(self.key_a, "a.mp4"))
        self.assertEqual(self._tier(self.key_b, "a.mp4"), "720p")

    def test_copy_keeps_the_original_and_is_independent(self) -> None:
        copy_path = os.path.join(self.root_a, "a copy.mp4")
        with open(self.video, "rb") as src, open(copy_path, "wb") as dst:
            dst.write(src.read())
        result = records.sync_manual_target_designations(
            self.conn, found={copy_path: self._identity(copy_path)}, root_spec=self.root_a
        )
        self.assertEqual(result.moved, [])
        self.assertEqual(result.copied, [((self.key_a, "a.mp4"), (self.key_a, "a copy.mp4"))])
        self.assertEqual(self._tier(self.key_a, "a.mp4"), "720p")
        self.assertEqual(self._tier(self.key_a, "a copy.mp4"), "720p")
        records.write_manual_targets(self.conn, {self.key_a: {"a copy.mp4": "720p"}})
        self.assertIsNone(self._tier(self.key_a, "a.mp4"))
        self.assertEqual(self._tier(self.key_a, "a copy.mp4"), "720p")

    def test_rewriting_the_same_map_keeps_the_content_key(self) -> None:
        before = self.conn.execute("SELECT fingerprint FROM manual_target").fetchone()[0]
        records.write_manual_targets(self.conn, {self.key_a: {"a.mp4": "keep"}})
        after = self.conn.execute(
            "SELECT tier, fingerprint FROM manual_target"
        ).fetchone()
        self.assertEqual(tuple(after), ("keep", before))

    def test_refresh_reads_the_current_content_of_the_given_rows(self) -> None:
        before = self.conn.execute("SELECT fingerprint FROM manual_target").fetchone()[0]
        with open(self.video, "wb") as handle:
            handle.write(b"w" * 2048)
        refreshed = records.refresh_manual_target_identities(self.conn, [(self.key_a, "a.mp4")])
        self.assertEqual(refreshed, 1)
        after = self.conn.execute("SELECT fingerprint FROM manual_target").fetchone()[0]
        self.assertNotEqual(after, before)
        self.assertEqual(after, self._identity(self.video)[1])

    def test_move_from_another_drive_letter_moves_the_row(self) -> None:
        """다른 드라이브 문자의 옛 행도 내용이 같으면 현재 작업 폴더의 새 경로로 옮김"""
        fingerprint = self._identity(self.video)[1]
        size = os.stat(self.video).st_size
        other_drive = "Z:/elsewhere"
        self.conn.execute(
            "UPDATE manual_target SET root_key = ? WHERE root_key = ?", (other_drive, self.key_a)
        )
        moved = os.path.join(self.root_b, "a.mp4")
        os.rename(self.video, moved)
        result = records.sync_manual_target_designations(
            self.conn, found={moved: (size, fingerprint)}, root_spec=self.root_b
        )
        self.assertEqual(result.moved, [((other_drive, "a.mp4"), (self.key_b, "a.mp4"))])
        self.assertIsNone(self._tier(other_drive, "a.mp4"))
        self.assertEqual(self._tier(self.key_b, "a.mp4"), "720p")

    def test_refresh_keeps_the_stored_key_of_a_missing_file(self) -> None:
        before = self.conn.execute("SELECT fingerprint FROM manual_target").fetchone()[0]
        os.remove(self.video)
        self.assertEqual(
            records.refresh_manual_target_identities(self.conn, [(self.key_a, "a.mp4")]), 0
        )
        after = self.conn.execute("SELECT fingerprint FROM manual_target").fetchone()[0]
        self.assertEqual(after, before)

    def test_same_size_copy_with_other_content_is_not_matched(self) -> None:
        other = os.path.join(self.root_b, "a.mp4")
        with open(other, "wb") as handle:
            handle.write(b"w" * 2048)
        result = records.sync_manual_target_designations(
            self.conn, found={other: self._identity(other)}, root_spec=self.root_b
        )
        self.assertFalse(result.changed)
        self.assertIsNone(self._tier(self.key_b, "a.mp4"))

    def test_content_changed_at_the_same_path_is_reported_stale(self) -> None:
        with open(self.video, "wb") as handle:
            handle.write(b"x" * 2048)
        result = records.sync_manual_target_designations(
            self.conn,
            found={self.video: self._identity(self.video)},
            root_spec=self.root_a,
        )
        self.assertEqual(result.stale, frozenset({(self.key_a, "a.mp4")}))

    def test_size_change_without_a_scan_is_reported_stale(self) -> None:
        """스캔 후보가 없어도 같은 경로의 크기가 바뀌면 옛 지정을 쓰지 않음"""
        with open(self.video, "wb") as handle:
            handle.write(b"x" * 4096)
        result = records.sync_manual_target_designations(
            self.conn, found={}, root_spec=self.root_a
        )
        self.assertEqual(result.stale, frozenset({(self.key_a, "a.mp4")}))
        self.assertFalse(result.changed)

    def test_unchanged_file_is_not_stale(self) -> None:
        self.assertEqual(
            records.sync_manual_target_designations(
                self.conn, found={}, root_spec=self.root_a
            ).stale,
            frozenset(),
        )
        self.assertEqual(
            records.sync_manual_target_designations(
                self.conn,
                found={self.video: self._identity(self.video)},
                root_spec=self.root_a,
            ).stale,
            frozenset(),
        )

    def test_empty_scan_changes_nothing(self) -> None:
        self.assertFalse(
            records.sync_manual_target_designations(
                self.conn, found={}, root_spec=self.root_a
            ).changed
        )
        self.assertEqual(self._tier(self.key_a, "a.mp4"), "720p")

    def test_data_cleanup_counts_and_clears_rows_created_by_a_copy(self) -> None:
        copy_path = os.path.join(self.root_a, "a copy.mp4")
        with open(self.video, "rb") as src, open(copy_path, "wb") as dst:
            dst.write(src.read())
        records.sync_manual_target_designations(
            self.conn, found={copy_path: self._identity(copy_path)}, root_spec=self.root_a
        )
        self.assertEqual(records.count_manual_targets(self.conn, [self.root_a]), 2)
        self.assertEqual(records.clear_manual_targets(self.conn, [self.root_a]), 2)
        self.assertEqual(records.read_manual_targets(self.conn, {}), {})


class TestManualTargetOldSchema(_ConnTestCase):
    """내용 키 열이 없던 예전 DB가 열을 덧붙이고 지금 파일로 내용 키를 채우는지"""

    def setUp(self) -> None:
        super().setUp()
        self.video = os.path.join(self.root_a, "a.mp4")
        with open(self.video, "wb") as handle:
            handle.write(b"v" * 1024)
        self.conn.execute(
            "CREATE TABLE manual_target (root_key TEXT NOT NULL, filename TEXT NOT NULL,"
            " tier TEXT NOT NULL, PRIMARY KEY (root_key, filename)) WITHOUT ROWID"
        )
        self.conn.execute(
            "INSERT INTO manual_target (root_key, filename, tier) VALUES (?, ?, ?)",
            (self.key_a, "a.mp4", "720p"),
        )

    def test_reading_an_old_row_keeps_the_map(self) -> None:
        self.assertEqual(
            records.read_manual_targets(self.conn, {}), {self.key_a: {"a.mp4": "720p"}}
        )

    def test_saving_fills_the_content_key_of_the_old_row(self) -> None:
        records.write_manual_targets(self.conn, {self.key_a: {"a.mp4": "720p"}})
        row = self.conn.execute(
            "SELECT filesize_bytes, fingerprint FROM manual_target"
        ).fetchone()
        stat = os.stat(self.video)
        self.assertEqual(row[0], stat.st_size)
        self.assertIsNotNone(row[1])

    def test_old_row_without_a_content_key_is_not_matched(self) -> None:
        """파일을 읽을 수 없어 내용 키를 채우지 못한 행은 종전처럼 경로로만 적용"""
        os.remove(self.video)
        records.write_manual_targets(self.conn, {self.key_a: {"a.mp4": "720p"}})
        self.assertEqual(records.sync_manual_target_designations(
            self.conn,
            found={os.path.join(self.root_b, "x.mp4"): (1024, "other")},
            root_spec=self.root_b,
        ).changed, False)


class TestTableSelections(_ConnTestCase):
    """표 선택 기억 저장과 범위별 건수와 비우기"""

    def test_write_replaces_only_the_given_root_key(self) -> None:
        table_records.write_table_selection(self.conn, self.key_a, ["a.mp4", "sub/a2.mp4"])
        table_records.write_table_selection(self.conn, self.key_b, ["b.mp4"])
        self.assertEqual(
            table_records.read_table_selection(self.conn, self.key_a), {"a.mp4", "sub/a2.mp4"}
        )
        table_records.write_table_selection(self.conn, self.key_a, ["a.mp4"])
        self.assertEqual(table_records.read_table_selection(self.conn, self.key_a), {"a.mp4"})
        self.assertEqual(table_records.read_table_selection(self.conn, self.key_b), {"b.mp4"})

    def test_empty_filenames_are_not_stored(self) -> None:
        table_records.write_table_selection(self.conn, self.key_a, ["", "a.mp4"])
        self.assertEqual(table_records.read_table_selection(self.conn, self.key_a), {"a.mp4"})

    def test_counts_and_clears_only_rows_inside_the_scope(self) -> None:
        table_records.write_table_selection(self.conn, self.key_a, ["a.mp4"])
        table_records.write_table_selection(self.conn, self.key_b, ["b.mp4"])
        self.assertEqual(table_records.count_table_selections(self.conn, [self.root_a]), 1)
        self.assertEqual(table_records.clear_table_selections(self.conn, [self.root_a]), 1)
        self.assertEqual(table_records.read_table_selection(self.conn, self.key_b), {"b.mp4"})
        self.assertEqual(table_records.count_table_selections(self.conn), 1)

    def test_multi_root_key_is_kept_when_any_folder_is_out_of_scope(self) -> None:
        """여러 폴더 키는 모든 폴더가 정리 범위 안일 때만 지우고 범위 밖 폴더가 하나라도 있으면 남김"""
        root_c = os.path.join(os.path.dirname(self.root_a), "root_dir_c")
        os.makedirs(root_c, exist_ok=True)
        key_ab = normalize_root_key(f"{self.root_a};{self.root_b}")
        key_ac = normalize_root_key(f"{self.root_a};{root_c}")
        table_records.write_table_selection(self.conn, self.key_a, ["a.mp4"])
        table_records.write_table_selection(self.conn, key_ab, ["ab.mp4"])
        table_records.write_table_selection(self.conn, key_ac, ["ac.mp4"])
        self.assertEqual(table_records.count_table_selections(self.conn, [self.root_a]), 1)
        self.assertEqual(table_records.clear_table_selections(self.conn, [self.root_a]), 1)
        self.assertEqual(table_records.read_table_selection(self.conn, key_ab), {"ab.mp4"})
        self.assertEqual(table_records.read_table_selection(self.conn, key_ac), {"ac.mp4"})
        self.assertEqual(
            table_records.clear_table_selections(self.conn, [self.root_a, self.root_b]), 1
        )
        self.assertEqual(table_records.read_table_selection(self.conn, key_ab), set())
        self.assertEqual(table_records.read_table_selection(self.conn, key_ac), {"ac.mp4"})

    def test_rewriting_the_target_map_keeps_the_other_work_tables(self) -> None:
        """직접 지정 맵 교체가 크기 조절 방식과 표 선택 기억을 건드리지 않는지 검증"""
        records.write_manual_targets(self.conn, {self.key_a: {"a.mp4": "720p"}})
        records.write_manual_targets(
            self.conn, {self.key_a: {"a.mp4": "lanczos"}}, table=records.SCALE_ALGORITHM_TABLE
        )
        table_records.write_table_selection(self.conn, self.key_a, ["a.mp4"])
        records.write_manual_targets(self.conn, {self.key_b: {"b.mp4": "720p"}})
        self.assertEqual(records.read_manual_targets(self.conn, {}), {self.key_b: {"b.mp4": "720p"}})
        self.assertEqual(
            records.read_manual_targets(self.conn, {}, table=records.SCALE_ALGORITHM_TABLE),
            {self.key_a: {"a.mp4": "lanczos"}},
        )
        self.assertEqual(table_records.read_table_selection(self.conn, self.key_a), {"a.mp4"})


class TestTableViewState(_ConnTestCase):
    """폴더별 표 보기 상태 JSON의 병합 저장, 스키마 버전, 미상 키 보존과 범위 정리"""

    def test_round_trip_keeps_unknown_keys_and_schema_version(self) -> None:
        """저장한 맨 위/포커스 파일명과 미상 키가 그대로 읽히고 스키마 버전이 붙는지 검증"""
        table_records.write_table_view_state(
            self.conn,
            self.key_a,
            {
                table_records.VIEW_STATE_TOP_FILENAME_KEY: "a010.mp4",
                table_records.VIEW_STATE_FOCUS_FILENAME_KEY: "a020.mp4",
                "future_filter": {"mode": "keep"},
            },
        )
        state = table_records.read_table_view_state(self.conn, self.key_a)
        self.assertEqual(state[table_records.VIEW_STATE_TOP_FILENAME_KEY], "a010.mp4")
        self.assertEqual(state[table_records.VIEW_STATE_FOCUS_FILENAME_KEY], "a020.mp4")
        self.assertEqual(state["future_filter"], {"mode": "keep"})
        self.assertEqual(
            state[table_records.VIEW_STATE_SCHEMA_KEY], table_records.VIEW_STATE_SCHEMA_VERSION
        )
        self.assertEqual(table_records.read_table_view_state(self.conn, self.key_b), {})

    def test_position_save_keeps_higher_schema_version_and_unknown_nested_keys(self) -> None:
        """스키마 버전 3 레코드에 위치 값만 저장해도 버전과 미상 키가 내려가거나 덮이지 않음"""
        table_records.write_table_view_state(self.conn, self.key_a, {})
        self.conn.execute(
            f"UPDATE {table_records.TABLE_VIEW_STATE_TABLE_NAME} SET state_json = ? WHERE root_key = ?",
            (
                json.dumps(
                    {
                        "schema_version": 3,
                        "top_filename": "a010.mp4",
                        "future_filter": {"nested": {"mode": "keep"}},
                        "view_filters": {"search": "old", "future_nested": True},
                    }
                ),
                self.key_a,
            ),
        )
        table_records.write_table_view_state(
            self.conn,
            self.key_a,
            {table_records.VIEW_STATE_TOP_FILENAME_KEY: "a020.mp4"},
        )
        state = table_records.read_table_view_state(self.conn, self.key_a)
        self.assertEqual(state[table_records.VIEW_STATE_SCHEMA_KEY], 3)
        self.assertEqual(state[table_records.VIEW_STATE_TOP_FILENAME_KEY], "a020.mp4")
        self.assertEqual(state["future_filter"], {"nested": {"mode": "keep"}})
        self.assertEqual(state["view_filters"], {"search": "old", "future_nested": True})

    def test_later_write_keeps_keys_it_did_not_supply(self) -> None:
        """맨 위/포커스 값만 다시 써도 다른 기능이 남긴 키가 보존되는지 검증"""
        table_records.write_table_view_state(
            self.conn, self.key_a, {"future_sort": [["name", True]]}
        )
        table_records.write_table_view_state(
            self.conn, self.key_a, {table_records.VIEW_STATE_TOP_FILENAME_KEY: "a030.mp4"}
        )
        state = table_records.read_table_view_state(self.conn, self.key_a)
        self.assertEqual(state["future_sort"], [["name", True]])
        self.assertEqual(state[table_records.VIEW_STATE_TOP_FILENAME_KEY], "a030.mp4")

    def test_corrupt_json_reads_as_empty_and_is_preserved_before_overwrite(self) -> None:
        """행의 JSON이 손상됐으면 예외 없이 빈 사전으로 처리하고 덮어쓰기 전 원문을 보존하는지 검증"""
        table_records.write_table_view_state(self.conn, self.key_a, {"future_key": 1})
        self.conn.execute(
            f"UPDATE {table_records.TABLE_VIEW_STATE_TABLE_NAME} SET state_json = ? WHERE root_key = ?",
            ("{broken", self.key_a),
        )
        self.assertEqual(table_records.read_table_view_state(self.conn, self.key_a), {})
        table_records.write_table_view_state(
            self.conn, self.key_a, {table_records.VIEW_STATE_TOP_FILENAME_KEY: "a001.mp4"}
        )
        self.assertEqual(
            table_records.read_table_view_state(self.conn, self.key_a)[
                table_records.VIEW_STATE_TOP_FILENAME_KEY
            ],
            "a001.mp4",
        )
        preserved = self.conn.execute(
            "SELECT root_key, corrupt_stamp, state_json FROM"
            f" {table_records.TABLE_VIEW_STATE_CORRUPT_TABLE_NAME}"
        ).fetchall()
        self.assertEqual(len(preserved), 1)
        self.assertEqual((preserved[0][0], preserved[0][2]), (self.key_a, "{broken"))
        self.assertTrue(str(preserved[0][1]).startswith(".corrupt-"))

    def test_failed_corrupt_preservation_keeps_the_original_row(self) -> None:
        """손상 원문 보존이 실패하면 트랜잭션이 롤백되어 원래 행이 그대로 남는지 검증"""
        table_records.write_table_view_state(self.conn, self.key_a, {"future_key": 1})
        self.conn.execute(
            f"UPDATE {table_records.TABLE_VIEW_STATE_TABLE_NAME} SET state_json = ? WHERE root_key = ?",
            ("{broken", self.key_a),
        )
        self.conn.execute(
            f"CREATE TABLE {table_records.TABLE_VIEW_STATE_CORRUPT_TABLE_NAME} ("
            "root_key TEXT NOT NULL, corrupt_stamp TEXT NOT NULL, state_json TEXT NOT NULL,"
            " PRIMARY KEY (root_key, corrupt_stamp)) WITHOUT ROWID"
        )
        self.conn.execute(
            "CREATE TRIGGER fail_corrupt_insert BEFORE INSERT ON"
            f" {table_records.TABLE_VIEW_STATE_CORRUPT_TABLE_NAME}"
            " BEGIN SELECT RAISE(ABORT, 'fail'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            table_records.write_table_view_state(
                self.conn, self.key_a, {table_records.VIEW_STATE_TOP_FILENAME_KEY: "a001.mp4"}
            )
        row = self.conn.execute(
            f"SELECT state_json FROM {table_records.TABLE_VIEW_STATE_TABLE_NAME} WHERE root_key = ?",
            (self.key_a,),
        ).fetchone()
        self.assertEqual(row[0], "{broken")

    def test_corrupt_preservation_avoids_stamp_collision(self) -> None:
        """같은 나노초 시각이 겹쳐도 손상 기록을 덮지 않고 다음 접미사로 보존하는지 검증"""
        table_records.write_table_view_state(self.conn, self.key_a, {"future_key": 1})
        for raw in ("{first", "{second"):
            self.conn.execute(
                f"UPDATE {table_records.TABLE_VIEW_STATE_TABLE_NAME} SET state_json = ? WHERE root_key = ?",
                (raw, self.key_a),
            )
            with mock.patch(
                "src.service.analysis_table_records.time.time_ns", return_value=123456789
            ):
                table_records.write_table_view_state(
                    self.conn,
                    self.key_a,
                    {table_records.VIEW_STATE_TOP_FILENAME_KEY: f"{raw[1:]}0.mp4"},
                )
        preserved = self.conn.execute(
            f"SELECT corrupt_stamp, state_json FROM {table_records.TABLE_VIEW_STATE_CORRUPT_TABLE_NAME}"
            " ORDER BY corrupt_stamp"
        ).fetchall()
        self.assertEqual(
            [(str(stamp), raw) for stamp, raw in preserved],
            [(".corrupt-123456789", "{first"), (".corrupt-123456790", "{second")],
        )

    def test_clear_view_positions_keeps_filters_unknown_keys_and_newer_version(self) -> None:
        """위치 기록만 지울 때 필터, 칩, 미상 키와 더 높은 스키마 버전을 그대로 남기는지 검증"""
        table_records.write_table_view_state(
            self.conn,
            self.key_a,
            {
                table_records.VIEW_STATE_SCHEMA_KEY: 5,
                table_records.VIEW_STATE_TOP_FILENAME_KEY: "a010.mp4",
                table_records.VIEW_STATE_FOCUS_FILENAME_KEY: "a020.mp4",
                table_records.VIEW_STATE_VIEW_FILTERS_KEY: {
                    "search": "mp4",
                    "columns": {"codec": ["h264"]},
                },
                table_records.VIEW_STATE_CHIP_FILTERS_KEY: {"review": True, "vary": False},
                "future_filter": {"nested": {"mode": "keep"}},
            },
        )
        table_records.write_table_view_state(self.conn, self.key_b, {"top_filename": "b.mp4"})
        self.assertEqual(table_records.clear_table_view_positions(self.conn, [self.root_a]), 1)
        state = table_records.read_table_view_state(self.conn, self.key_a)
        self.assertNotIn(table_records.VIEW_STATE_TOP_FILENAME_KEY, state)
        self.assertNotIn(table_records.VIEW_STATE_FOCUS_FILENAME_KEY, state)
        self.assertEqual(state[table_records.VIEW_STATE_SCHEMA_KEY], 5)
        self.assertEqual(
            state[table_records.VIEW_STATE_VIEW_FILTERS_KEY],
            {"search": "mp4", "columns": {"codec": ["h264"]}},
        )
        self.assertEqual(
            state[table_records.VIEW_STATE_CHIP_FILTERS_KEY], {"review": True, "vary": False}
        )
        self.assertEqual(state["future_filter"], {"nested": {"mode": "keep"}})
        self.assertEqual(
            table_records.read_table_view_state(self.conn, self.key_b)["top_filename"], "b.mp4"
        )

    def test_clear_view_positions_keeps_multi_root_key_outside_scope(self) -> None:
        """여러 폴더 키의 보기 상태는 모든 폴더가 정리 범위 안일 때만 위치 기록을 지움"""
        key_ab = normalize_root_key(f"{self.root_a};{self.root_b}")
        table_records.write_table_view_state(
            self.conn,
            key_ab,
            {
                table_records.VIEW_STATE_TOP_FILENAME_KEY: "ab.mp4",
                table_records.VIEW_STATE_FOCUS_FILENAME_KEY: "ab2.mp4",
                table_records.VIEW_STATE_CHIP_FILTERS_KEY: {"review": True},
            },
        )
        self.assertEqual(table_records.clear_table_view_positions(self.conn, [self.root_a]), 0)
        self.assertEqual(
            table_records.read_table_view_state(self.conn, key_ab)[
                table_records.VIEW_STATE_TOP_FILENAME_KEY
            ],
            "ab.mp4",
        )
        self.assertEqual(
            table_records.clear_table_view_positions(self.conn, [self.root_a, self.root_b]), 1
        )
        state = table_records.read_table_view_state(self.conn, key_ab)
        self.assertNotIn(table_records.VIEW_STATE_TOP_FILENAME_KEY, state)
        self.assertEqual(state[table_records.VIEW_STATE_CHIP_FILTERS_KEY], {"review": True})


if __name__ == "__main__":
    unittest.main()


class TestManualTargetDesignationsMultiRoot(_ConnTestCase):
    """여러 작업 폴더의 라벨 붙은 지정 행도 정규화 키로 원래 파일을 찾아 복사, 이동을 가리는지"""

    def setUp(self) -> None:
        super().setUp()
        base = os.path.dirname(self.root_a)
        self.work_a = os.path.join(base, "Work_A")
        self.work_b = os.path.join(base, "Work_B")
        for path in (self.work_a, self.work_b):
            os.makedirs(path, exist_ok=True)
        self.spec = f"{self.work_a};{self.work_b}"
        self.key = normalize_root_key(self.spec)
        self.video = os.path.join(self.work_b, "a.mp4")
        with open(self.video, "wb") as handle:
            handle.write(b"m" * 4096)
        records.write_manual_targets(self.conn, {self.key: {"Work_B/a.mp4": "720p"}})

    def test_copy_in_multi_root_keeps_the_labeled_original(self) -> None:
        copy_path = os.path.join(self.work_a, "copy.mp4")
        with open(self.video, "rb") as src, open(copy_path, "wb") as dst:
            dst.write(src.read())
        stat = os.stat(copy_path)
        identity = (stat.st_size, file_content_identity(copy_path)[1])  # type: ignore[index]
        result = records.sync_manual_target_designations(
            self.conn, found={copy_path: identity}, root_spec=self.spec
        )
        self.assertEqual(result.moved, [])
        self.assertEqual(len(result.copied), 1)
        names = {str(row[0]) for row in self.conn.execute("SELECT filename FROM manual_target")}
        self.assertIn("Work_B/a.mp4", names)

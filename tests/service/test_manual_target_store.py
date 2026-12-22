"""출력 해상도 직접 지정의 전용 DB 테이블 읽기, 쓰기, 옛 설정 파일 이전, 분석 캐시 비우기와의 분리를 검증"""

import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from src.core.analysis.file_fingerprint import compute_fingerprint
from src.core.config import ClassifierConfig
from src.core.models import VideoProps
from src.service import analysis_connection as connection_mod
from src.service import analysis_table_records as table_records
from src.service import analysis_work_records as records
from src.service.analysis_probe_repository import StoredEntry
from src.service.analysis_store import (
    AnalysisStore,
    save_manual_target_store,
    save_scale_algorithm_store,
    save_table_view_state,
)
from src.service.cache import CacheRegistry
from src.service.session import ClassifierSession, normalize_root_key


class TestManualTargetTable(unittest.TestCase):
    """전용 테이블이 분석 캐시 수명과 무관하게 작업 폴더별 지정을 보관하는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = os.path.join(self._tmp.name, "video_cache.sqlite3")
        self.store = AnalysisStore(self.db_path)
        self.addCleanup(self.store.close)

    def test_first_read_moves_legacy_map_into_table(self) -> None:
        """테이블이 처음 만들어질 때만 옛 설정 파일의 맵을 옮기고, 이후에는 테이블 내용만 읽음을 검증"""
        legacy = {"C:/work": {"a.mp4": "720p"}}
        self.assertEqual(self.store.read_manual_targets(legacy), legacy)
        other_legacy = {"C:/work": {"z.mp4": "keep"}}
        self.assertEqual(self.store.read_manual_targets(other_legacy), legacy)

    def test_write_replaces_whole_map(self) -> None:
        """쓰기는 기존 내용을 모두 바꾸어 지워진 항목이 다시 나타나지 않음을 검증"""
        self.store.read_manual_targets({})
        self.store.write_manual_targets({"C:/a": {"x.mp4": "720p"}, "C:/b": {"y.mp4": "keep"}})
        self.store.write_manual_targets({"C:/b": {"y.mp4": "keep"}})
        self.assertEqual(self.store.read_manual_targets({}), {"C:/b": {"y.mp4": "keep"}})

    def test_bitrate_fit_designation_roundtrips_through_the_store(self) -> None:
        """비트레이트 맞춤 직접 지정이 전용 테이블에 저장한 뒤 그대로 읽히는지 검증"""
        self.store.read_manual_targets({})
        saved = {"C:/work": {"a.mp4": "bitrate_fit"}}
        self.store.write_manual_targets(saved)
        self.assertEqual(self.store.read_manual_targets({}), saved)

    def test_clearing_analysis_cache_keeps_manual_targets(self) -> None:
        """분석 캐시를 비워도 직접 지정은 남아 있음을 검증"""
        self.store.read_manual_targets({})
        self.store.write_manual_targets({"C:/work": {"a.mp4": "720p"}})
        self.store.clear()
        self.assertEqual(self.store.read_manual_targets({}), {"C:/work": {"a.mp4": "720p"}})

    def test_unusable_db_falls_back_to_legacy_map(self) -> None:
        """DB 파일이 디렉터리로 막혀 열 수 없으면 옛 맵 사본을 돌려줘 지정이 사라지지 않음을 검증"""
        blocked = AnalysisStore(os.path.join(self._tmp.name, "blocked", "x", "db.sqlite3"))
        os.makedirs(os.path.join(self._tmp.name, "blocked"), exist_ok=True)
        with open(os.path.join(self._tmp.name, "blocked", "x"), "w", encoding="utf-8") as f:
            f.write("not a directory")
        self.addCleanup(blocked.close)
        legacy = {"C:/work": {"a.mp4": "720p"}}
        self.assertEqual(blocked.read_manual_targets(legacy), legacy)

    def test_rename_reused_by_fingerprint_migrates_manual_target_key(self) -> None:
        """외부 이름 변경이 지문 매칭으로 복구될 때 출력 해상도 직접 지정 키도 새 이름으로 이관됨을 검증"""
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        video_path = os.path.join(work.name, "big.mp4")
        payload = b"VIDEO_DATA_FOR_RENAME_MIGRATION"
        with open(video_path, "wb") as f:
            f.write(payload)
        st = os.stat(video_path)
        props = VideoProps("big.mp4", 1920, 1080, 0, 30.0, 9000, 128, 120.0, 500.0, "h264", 1.0)
        self.store.apply(
            (),
            [StoredEntry("big.mp4", st.st_size, st.st_mtime_ns, compute_fingerprint(video_path, st.st_size), props)],
        )

        session = ClassifierSession(
            root_dir=work.name,
            config=ClassifierConfig(),
            registry=CacheRegistry(),
            store=self.store,
        )
        session.set_manual_target_tier(["big.mp4"], "720p")

        renamed_path = os.path.join(work.name, "big [보존].mp4")
        os.rename(video_path, renamed_path)

        with patch("src.core.analysis.prober.probe_files", return_value=[]) as probe_mock:
            report = session.get_summary_report(ensure_keyframe=False)

        probe_mock.assert_not_called()
        self.assertEqual([ev.video.filename for ev in report.evaluations], ["big [보존].mp4"])
        self.assertEqual(report.evaluations[0].manual_target, "720p")
        self.assertEqual(session.manual_target_tiers, {"big [보존].mp4": "720p"})
        self.assertIn(normalize_root_key(work.name), session.manual_target_store)

class TestWorkRecordStoreContract(unittest.TestCase):
    """저장소 공개 메서드가 작업 기록 표와 값 열, 임시 연결, 범위 경계를 그대로 유지하는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = os.path.join(self._tmp.name, "video_cache.sqlite3")
        self.store = AnalysisStore(self.db_path)
        self.addCleanup(self.store.close)
        roots = tempfile.TemporaryDirectory()
        self.addCleanup(roots.cleanup)
        self.root_a = os.path.join(roots.name, "root_dir_a")
        self.root_b = os.path.join(roots.name, "root_dir_b")
        for path in (self.root_a, self.root_b):
            os.makedirs(path, exist_ok=True)
        self.key_a = normalize_root_key(self.root_a)
        self.key_b = normalize_root_key(self.root_b)

    def _columns(self, table: str) -> list[str]:
        conn = sqlite3.connect(self.db_path)
        try:
            return [str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")]
        finally:
            conn.close()

    def _count(self, table: str) -> int:
        conn = sqlite3.connect(self.db_path)
        try:
            return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        finally:
            conn.close()

    def test_tables_and_value_columns_match_the_row_handling(self) -> None:
        """직접 지정과 크기 조절 방식이 같은 모양의 표를 쓰고 값 열만 다른지 검증"""
        self.store.write_manual_targets({self.key_a: {"a.mp4": "720p"}})
        self.store.write_scale_algorithms({self.key_a: {"a.mp4": "lanczos"}})
        self.store.write_table_selection(self.key_a, ["a.mp4"])
        self.store.write_table_view_state(self.key_a, {"top_filename": "a.mp4"})

        self.assertEqual(
            self._columns(records.MANUAL_TARGET_TABLE_NAME),
            ["root_key", "filename", "tier", "filesize_bytes", "fingerprint"],
        )
        self.assertEqual(
            self._columns(records.SCALE_ALGORITHM_TABLE_NAME),
            ["root_key", "filename", "algorithm", "filesize_bytes", "fingerprint"],
        )
        self.assertEqual(
            self._columns(table_records.TABLE_SELECTION_TABLE_NAME), ["root_key", "filename"]
        )
        self.assertEqual(
            self._columns(table_records.TABLE_VIEW_STATE_TABLE_NAME), ["root_key", "state_json"]
        )

    def test_unusable_db_falls_back_to_a_copy_of_the_legacy_map(self) -> None:
        """DB를 열 수 없으면 옛 맵을 복사해 돌려주어 호출 측 수정이 옛 맵을 바꾸지 않는지 검증"""
        blocked = AnalysisStore(os.path.join(self._tmp.name, "blocked", "x", "db.sqlite3"))
        os.makedirs(os.path.join(self._tmp.name, "blocked"), exist_ok=True)
        with open(os.path.join(self._tmp.name, "blocked", "x"), "w", encoding="utf-8") as f:
            f.write("not a directory")
        self.addCleanup(blocked.close)
        legacy = {"C:/work": {"a.mp4": "720p"}}
        fallback = blocked.read_manual_targets(legacy)
        self.assertEqual(fallback, legacy)
        self.assertIsNot(fallback, legacy)
        fallback["C:/work"]["a.mp4"] = "1080p"
        self.assertEqual(legacy, {"C:/work": {"a.mp4": "720p"}})
        self.assertEqual(blocked.read_scale_algorithms(), {})

    def test_empty_root_key_touches_nothing(self) -> None:
        """작업 폴더 키가 비면 읽기와 쓰기가 DB를 열지 않고 빈 결과를 돌려주는지 검증"""
        self.assertEqual(self.store.read_table_selection(""), set())
        self.store.write_table_selection("", ["a.mp4"])
        self.assertEqual(self.store.read_table_view_state(""), {})
        self.assertFalse(self.store.write_table_view_state("", {"top_filename": "a.mp4"}))
        self.assertFalse(os.path.exists(self.db_path))
        self.assertEqual(self.store.count_table_selections(), 0)

    def test_empty_selection_clears_only_the_given_root(self) -> None:
        """저장할 파일명이 없으면 그 작업 폴더의 기억만 지우는지 검증"""
        self.store.write_table_selection(self.key_a, ["a.mp4"])
        self.store.write_table_selection(self.key_b, ["b.mp4"])
        self.store.write_table_selection(self.key_a, [])
        self.assertEqual(self.store.read_table_selection(self.key_a), set())
        self.assertEqual(self.store.read_table_selection(self.key_b), {"b.mp4"})
        self.assertEqual(self.store.count_table_selections(), 1)

    def test_selection_drops_duplicate_and_empty_names(self) -> None:
        """표 선택에 같은 이름이나 빈 이름을 넣어도 행 하나만 남는지 검증"""
        self.store.write_table_selection(self.key_a, ["a.mp4", "a.mp4", "", "a.mp4"])
        self.assertEqual(self.store.read_table_selection(self.key_a), {"a.mp4"})
        self.assertEqual(self._count(table_records.TABLE_SELECTION_TABLE_NAME), 1)

    def test_last_selection_is_kept_per_root_after_reopen(self) -> None:
        """루트별 마지막 선택을 따로 저장하고 닫은 뒤 다시 열어도 그대로 읽는지 검증"""
        self.store.write_table_selection(self.key_a, ["a.mp4", "a2.mp4"])
        self.store.write_table_selection(self.key_b, ["b.mp4"])
        self.store.write_table_selection(self.key_a, ["a2.mp4"])
        self.store.close()
        reopened = AnalysisStore(self.db_path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.read_table_selection(self.key_a), {"a2.mp4"})
        self.assertEqual(reopened.read_table_selection(self.key_b), {"b.mp4"})

    def test_view_state_round_trip_keeps_unknown_keys_per_folder(self) -> None:
        """표 보기 상태가 폴더별로 저장되고 미상 키를 보존하는지 검증"""
        self.store.write_table_view_state(
            self.key_a,
            {
                table_records.VIEW_STATE_TOP_FILENAME_KEY: "a010.mp4",
                table_records.VIEW_STATE_FOCUS_FILENAME_KEY: "a020.mp4",
                "future_chip": True,
            },
        )
        self.store.write_table_view_state(self.key_b, {"top_filename": "b001.mp4"})
        self.store.write_table_view_state(
            self.key_a, {table_records.VIEW_STATE_TOP_FILENAME_KEY: "a015.mp4"}
        )
        self.store.close()
        reopened = AnalysisStore(self.db_path)
        self.addCleanup(reopened.close)
        state_a = reopened.read_table_view_state(self.key_a)
        self.assertEqual(state_a[table_records.VIEW_STATE_TOP_FILENAME_KEY], "a015.mp4")
        self.assertEqual(state_a[table_records.VIEW_STATE_FOCUS_FILENAME_KEY], "a020.mp4")
        self.assertEqual(state_a["future_chip"], True)
        self.assertEqual(
            state_a[table_records.VIEW_STATE_SCHEMA_KEY], table_records.VIEW_STATE_SCHEMA_VERSION
        )
        state_b = reopened.read_table_view_state(self.key_b)
        self.assertEqual(state_b["top_filename"], "b001.mp4")
        self.assertEqual(
            state_b[table_records.VIEW_STATE_SCHEMA_KEY], table_records.VIEW_STATE_SCHEMA_VERSION
        )

    def test_write_table_view_state_reports_success_and_failure(self) -> None:
        """표 보기 상태 저장이 성공하면 참, DB를 쓸 수 없으면 거짓을 반환하는지 검증"""
        self.assertTrue(
            self.store.write_table_view_state(
                self.key_a, {table_records.VIEW_STATE_TOP_FILENAME_KEY: "a.mp4"}
            )
        )
        blocked = AnalysisStore(os.path.join(self._tmp.name, "blocked_write", "x", "db.sqlite3"))
        os.makedirs(os.path.join(self._tmp.name, "blocked_write"), exist_ok=True)
        with open(os.path.join(self._tmp.name, "blocked_write", "x"), "w", encoding="utf-8") as f:
            f.write("not a directory")
        self.addCleanup(blocked.close)
        self.assertFalse(
            blocked.write_table_view_state(
                self.key_a, {table_records.VIEW_STATE_TOP_FILENAME_KEY: "a.mp4"}
            )
        )

    def test_save_table_view_state_returns_success_and_failure(self) -> None:
        """편의 저장 함수가 실제 저장 성공 여부를 그대로 반환하는지 검증"""
        with patch("src.service.analysis_store.get_data_dir", return_value=os.path.join(self._tmp.name, "saved")):
            self.assertTrue(
                save_table_view_state(
                    self.key_a, {table_records.VIEW_STATE_TOP_FILENAME_KEY: "a.mp4"}
                )
            )
        blocked_data = os.path.join(self._tmp.name, "blocked_data")
        with open(blocked_data, "w", encoding="utf-8") as f:
            f.write("not a directory")
        with patch("src.service.analysis_store.get_data_dir", return_value=blocked_data):
            self.assertFalse(
                save_table_view_state(
                    self.key_a, {table_records.VIEW_STATE_TOP_FILENAME_KEY: "a.mp4"}
                )
            )

    def test_write_manual_targets_and_scale_algorithms_report_success_and_failure(self) -> None:
        """전용 테이블 쓰기는 성공하면 참, DB를 열 수 없으면 거짓을 반환"""
        self.assertTrue(self.store.write_manual_targets({self.key_a: {"a.mp4": "720p"}}))
        self.assertTrue(self.store.write_scale_algorithms({self.key_a: {"a.mp4": "lanczos"}}))
        blocked = AnalysisStore(os.path.join(self._tmp.name, "blocked_manual", "x", "db.sqlite3"))
        os.makedirs(os.path.join(self._tmp.name, "blocked_manual"), exist_ok=True)
        with open(os.path.join(self._tmp.name, "blocked_manual", "x"), "w", encoding="utf-8") as f:
            f.write("not a directory")
        self.addCleanup(blocked.close)
        with self.assertLogs("src.service.analysis_store", level="WARNING"):
            self.assertFalse(blocked.write_manual_targets({self.key_a: {"a.mp4": "720p"}}))
            self.assertFalse(blocked.write_scale_algorithms({self.key_a: {"a.mp4": "lanczos"}}))

    def test_save_manual_and_scale_helpers_return_success_and_failure(self) -> None:
        """편의 저장 함수가 실제 저장 성공 여부를 반환하고 막힌 경로에서는 거짓"""
        saved_dir = os.path.join(self._tmp.name, "saved_maps")
        with patch("src.service.analysis_store.get_data_dir", return_value=saved_dir):
            self.assertTrue(save_manual_target_store({self.key_a: {"a.mp4": "720p"}}))
            self.assertTrue(save_scale_algorithm_store({self.key_a: {"a.mp4": "lanczos"}}))
        blocked_data = os.path.join(self._tmp.name, "blocked_maps_data")
        with open(blocked_data, "w", encoding="utf-8") as f:
            f.write("not a directory")
        with (
            patch("src.service.analysis_store.get_data_dir", return_value=blocked_data),
            self.assertLogs("src.service.analysis_store", level="WARNING"),
        ):
            self.assertFalse(save_manual_target_store({self.key_a: {"a.mp4": "720p"}}))
            self.assertFalse(save_scale_algorithm_store({self.key_a: {"a.mp4": "lanczos"}}))

    def test_corrupt_store_file_is_preserved_and_rebuilt(self) -> None:
        """손상된 DB 파일이 .corrupt-<나노초>로 보존되고 새 DB에서 표 보기 상태를 다시 저장하는지 검증"""
        corrupt = b"this is not a sqlite database"
        with open(self.db_path, "wb") as handle:
            handle.write(corrupt)
        reopened = AnalysisStore(self.db_path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.read_table_view_state(self.key_a), {})
        reopened.write_table_view_state(
            self.key_a, {table_records.VIEW_STATE_TOP_FILENAME_KEY: "a001.mp4"}
        )
        self.assertEqual(
            reopened.read_table_view_state(self.key_a)[table_records.VIEW_STATE_TOP_FILENAME_KEY],
            "a001.mp4",
        )
        preserved = [
            name for name in os.listdir(os.path.dirname(self.db_path))
            if name.startswith(os.path.basename(self.db_path) + ".corrupt-")
        ]
        self.assertEqual(len(preserved), 1)
        with open(os.path.join(os.path.dirname(self.db_path), preserved[0]), "rb") as handle:
            self.assertEqual(handle.read(), corrupt)



    def test_failed_replace_keeps_the_original_map(self) -> None:
        """지정 맵 전체 교체가 중간에 실패하면 원래 맵이 그대로 남는지 검증"""
        self.store.write_manual_targets({self.key_a: {"a.mp4": "720p"}})
        with patch.object(
            records, "fill_manual_target_identities", side_effect=RuntimeError("간섭")
        ), self.assertRaises(RuntimeError):
            self.store.write_manual_targets({self.key_b: {"b.mp4": "1080p"}})
        self.assertEqual(self.store.read_manual_targets({}), {self.key_a: {"a.mp4": "720p"}})

    def test_rows_follow_a_same_content_move(self) -> None:
        """백업에 쓰는 지정 행이 같은 내용의 이동 뒤 새 경로를 가리키는지 검증"""
        video = os.path.join(self.root_a, "a.mp4")
        with open(video, "wb") as handle:
            handle.write(b"v" * 2048)
        self.store.write_manual_targets({self.key_a: {"a.mp4": "720p"}})
        moved = os.path.join(self.root_b, "a.mp4")
        os.rename(video, moved)
        stat = os.stat(moved)
        identity = (stat.st_size, records.file_content_identity(moved)[1])  # type: ignore[index]
        result = self.store.sync_manual_target_designations({moved: identity}, self.root_b)
        self.assertEqual(result.moved, [((self.key_a, "a.mp4"), (self.key_b, "a.mp4"))])
        rows = self.store.read_manual_target_rows()
        self.assertEqual(
            [(row.root_key, row.filename, row.value) for row in rows],
            [(self.key_b, "a.mp4", "720p")],
        )

    def test_sizes_sync_and_refresh_close_their_temporary_connections(self) -> None:
        """격리 경로(sizes, sync, refresh)가 호출마다 연결을 열고 닫는지 검증"""
        video = os.path.join(self.root_a, "a.mp4")
        with open(video, "wb") as handle:
            handle.write(b"v" * 2048)
        self.store.write_manual_targets({self.key_a: {"a.mp4": "720p"}})
        self.store.write_scale_algorithms({self.key_a: {"a.mp4": "lanczos"}})
        opened: list[sqlite3.Connection] = []
        real_connect = sqlite3.connect

        def _connect(*args: object, **kwargs: object) -> sqlite3.Connection:
            conn = real_connect(*args, **kwargs)  # type: ignore[arg-type]
            opened.append(conn)
            return conn

        with patch.object(connection_mod.sqlite3, "connect", side_effect=_connect):
            self.assertEqual(self.store.manual_target_sizes(), {os.stat(video).st_size})
            self.assertEqual(self.store.scale_algorithm_sizes(), {os.stat(video).st_size})
            self.assertEqual(
                self.store.refresh_manual_target_identities(self.root_a, ["a.mp4"]), 1
            )
            self.assertEqual(
                self.store.refresh_scale_algorithm_identities(self.root_a, ["a.mp4"]), 1
            )
            self.assertFalse(self.store.sync_manual_target_designations({}, self.root_a).changed)
            self.assertFalse(self.store.sync_scale_algorithm_designations({}, self.root_a).changed)

        self.assertEqual(len(opened), 6)
        for conn in opened:
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main()


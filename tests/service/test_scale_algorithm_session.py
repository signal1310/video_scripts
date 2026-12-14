"""영상별 크기 조절 방식 지정의 해석 우선순위, 해제, 정리, 낡음 처리 검증"""

import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from src.core.analysis.file_fingerprint import compute_fingerprint
from src.core.config import ClassifierConfig
from src.core.models import VideoProps
from src.service.analysis_probe_repository import StoredEntry
from src.service.analysis_store import AnalysisStore
from src.service.cache import DEFAULT_CACHE_REGISTRY, CacheRegistry, TableCache
from src.service.session import ClassifierSession


class _SessionTestCase(unittest.TestCase):
    """임시 작업 폴더와 분석 캐시 저장소를 가진 세션"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(DEFAULT_CACHE_REGISTRY.invalidate)
        self.registry = CacheRegistry()
        self.db_path = os.path.join(self._tmp.name, "video_cache.sqlite3")
        self.store = AnalysisStore(self.db_path)
        self.addCleanup(self.store.close)
        self.root = os.path.join(self._tmp.name, "work")
        os.makedirs(self.root)

    def _session(self) -> ClassifierSession:
        return ClassifierSession(
            root_dir=self.root,
            config=ClassifierConfig(),
            registry=self.registry,
            store=self.store,
        )

    def _video(self, name: str) -> str:
        path = os.path.join(self.root, name)
        with open(path, "wb") as handle:
            handle.write(f"VIDEO-{name}".encode())
        stat = os.stat(path)
        props = VideoProps(name, 1920, 1080, 0, 30.0, 9000, 128, 120.0, 500.0, "h264", 1.0)
        self.store.apply(
            (),
            [
                StoredEntry(
                    name,
                    stat.st_size,
                    stat.st_mtime_ns,
                    compute_fingerprint(path, stat.st_size),
                    props,
                )
            ],
        )
        return path

    def _analyze(self, session: ClassifierSession) -> None:
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            session.get_summary_report(ensure_keyframe=False)

    def _persist_algorithms(self, session: ClassifierSession) -> None:
        """세션 메모리의 영상별 지정을 DB 표에 기록해 다음 스캔이 내용 키로 대조하게 함"""
        self.store.write_scale_algorithms(session.scale_algorithm_store)

    def _poison_fingerprint(self, table: str, name: str) -> None:
        """저장된 지정 행의 내용 지문만 바꿔 같은 경로의 내용이 바뀐 상황을 만듦"""
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(f"UPDATE {table} SET fingerprint = ? WHERE filename = ?", ("0" * 32, name))
            conn.commit()
        finally:
            conn.close()

    def _sync_after_content_change(self, session: ClassifierSession) -> None:
        """스캔을 돌려 낡은 지정을 판정에서 빼게 함"""
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            session.service.prepare_cache()
        session.sync_designations()



class TestScaleAlgorithmResolver(_SessionTestCase):
    """영상별 지정이 전역 설정보다 우선하는지"""

    def test_override_wins_and_others_follow_the_global_setting(self) -> None:
        self._video("a.mp4")
        self._video("b.mp4")
        session = self._session()
        session.config.encode.scale_algorithm = "area"
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        self.assertEqual(session.effective_scale_algorithm("a.mp4"), "lanczos")
        self.assertEqual(session.effective_scale_algorithm("b.mp4"), "area")
        self.assertEqual(session.service.scale_algorithms, {"a.mp4": "lanczos"})

    def test_clearing_an_override_falls_back_to_the_global_setting(self) -> None:
        self._video("a.mp4")
        session = self._session()
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        session.set_scale_algorithm(["a.mp4"], None)
        self.assertEqual(session.effective_scale_algorithm("a.mp4"), "bicubic")
        self.assertEqual(session.scale_algorithms, {})

    def test_bulk_clear_removes_every_override(self) -> None:
        self._video("a.mp4")
        self._video("b.mp4")
        session = self._session()
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        session.set_scale_algorithm(["b.mp4"], "spline")
        session.clear_scale_algorithms()
        self.assertEqual(session.scale_algorithms, {})
        self.assertEqual(session.service.scale_algorithms, {})

    def test_unknown_value_is_rejected(self) -> None:
        self._video("a.mp4")
        session = self._session()
        with self.assertRaises(ValueError):
            session.set_scale_algorithm(["a.mp4"], "bogus")


class TestScaleAlgorithmInvalidation(_SessionTestCase):
    """분석 캐시 버전이 영상별 지정을 따르는지"""

    def test_cache_version_differs_only_for_the_overridden_video(self) -> None:
        self._video("a.mp4")
        self._video("b.mp4")
        session = self._session()
        service = session.service
        default_version = service.analysis_version_for("b.mp4")
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        self.assertNotEqual(service.analysis_version_for("a.mp4"), default_version)
        self.assertEqual(service.analysis_version_for("b.mp4"), default_version)


class TestStaleRowsAreScopedPerTable(_SessionTestCase):
    """한 표의 낡은 행이 다른 표의 지정을 막지 않는지"""

    def test_stale_target_row_does_not_block_a_scale_designation(self) -> None:
        self._video("a.mp4")
        session = self._session()
        session.set_manual_target_tier(["a.mp4"], "720p")
        self.store.write_manual_targets(session.manual_target_store)
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        self._persist_algorithms(session)
        self._poison_fingerprint("manual_target", "a.mp4")
        self._sync_after_content_change(session)
        # - 출력 해상도 지정만 낡았고 크기 조절 방식 지정은 그대로 판정에 쓰임
        self.assertEqual(session.service.manual_targets, {})
        self.assertEqual(session.service.scale_algorithms, {"a.mp4": "lanczos"})
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        self.assertEqual(session.effective_scale_algorithm("a.mp4"), "lanczos")

    def test_stale_scale_row_does_not_block_a_target_designation(self) -> None:
        self._video("a.mp4")
        session = self._session()
        self.store.write_manual_targets(session.manual_target_store)
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        self._persist_algorithms(session)
        self._poison_fingerprint("manual_scale_algorithm", "a.mp4")
        self._sync_after_content_change(session)
        self.assertEqual(session.service.scale_algorithms, {})
        session.set_manual_target_tier(["a.mp4"], "1080p")
        self.assertEqual(session.service.manual_targets, {"a.mp4": "1080p"})
        # - 같은 영상에 다시 지정해도 계속 판정에 쓰임
        for tier in ("720p", "1080p"):
            session.set_manual_target_tier(["a.mp4"], tier)
            self.assertEqual(session.service.manual_targets, {"a.mp4": tier})

    def test_restoring_the_saved_store_clears_the_stale_marks(self) -> None:
        self._video("a.mp4")
        session = self._session()
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        self._persist_algorithms(session)
        self._poison_fingerprint("manual_scale_algorithm", "a.mp4")
        self._sync_after_content_change(session)
        self.assertEqual(session.service.scale_algorithms, {})
        # - 되돌리기와 백업 가져오기가 저장 값을 다시 적용하면 낡음 표시 없이 판정에 쓰임
        session.set_scale_algorithm_store(session.scale_algorithm_store)
        self.assertEqual(session.service.scale_algorithms, {"a.mp4": "lanczos"})
        self.assertEqual(session.effective_scale_algorithm("a.mp4"), "lanczos")

    def test_restoring_one_store_keeps_the_other_tables_stale_marks(self) -> None:
        self._video("a.mp4")
        session = self._session()
        session.set_manual_target_tier(["a.mp4"], "720p")
        self.store.write_manual_targets(session.manual_target_store)
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        self._persist_algorithms(session)
        self._poison_fingerprint("manual_target", "a.mp4")
        self._sync_after_content_change(session)
        self.assertEqual(session.service.manual_targets, {})
        # - 크기 조절 방식 맵만 다시 적용해도 내용이 바뀐 출력 해상도 지정은 다시 판정에 쓰이지 않음
        session.set_scale_algorithm_store(session.scale_algorithm_store)
        self.assertEqual(session.service.manual_targets, {})
        self.assertEqual(session.service.scale_algorithms, {"a.mp4": "lanczos"})


class TestRenamedPairsReachBothTables(_SessionTestCase):
    """DB에 저장되지 않은 메모리 지정도 스캔이 찾은 이름 변경 쌍으로 표마다 옮기는지"""

    def _cache_with_rename(self) -> None:
        self.registry.put(
            self.root,
            TableCache(
                self.root,
                [VideoProps("new.mp4", 1920, 1080, 0, 30.0, 9000, 128, 120.0, 500.0, "h264", 1.0)],
                include_keyframe=False,
                renamed_pairs={"old.mp4": "new.mp4"},
            ),
        )

    def test_memory_designations_of_both_tables_follow_the_rename(self) -> None:
        self._video("new.mp4")
        session = self._session()
        session.set_manual_target_store({self.root: {"old.mp4": "720p"}})
        session.set_scale_algorithm_store({self.root: {"old.mp4": "lanczos"}})
        self._cache_with_rename()
        self.assertTrue(session.sync_designations())
        self.assertEqual(session.manual_target_tiers, {"new.mp4": "720p"})
        self.assertEqual(session.scale_algorithms, {"new.mp4": "lanczos"})
        self.assertEqual(session.service.manual_targets, {"new.mp4": "720p"})
        self.assertEqual(session.service.scale_algorithms, {"new.mp4": "lanczos"})


class TestScaleAlgorithmLifecycle(_SessionTestCase):
    """해제 뒤 정리, 사라진 파일 제거, 내용이 바뀐 파일 제외가 직접 지정과 같은지"""

    def test_vanished_file_is_pruned_on_the_next_analysis(self) -> None:
        path = self._video("a.mp4")
        self._video("b.mp4")
        session = self._session()
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        self._persist_algorithms(session)
        os.remove(path)
        self._analyze(session)
        self.assertEqual(session.scale_algorithm_store, {})

    def test_changed_content_drops_the_override_until_it_is_reset(self) -> None:
        path = self._video("a.mp4")
        session = self._session()
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        self._persist_algorithms(session)
        with open(path, "wb") as handle:
            handle.write(b"REPLACED WITH OTHER CONTENT")
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            session.service.prepare_cache()
        self.assertTrue(session.sync_designations())
        # - 행은 남기되 내용이 바뀐 지정은 이번 판정에서 빼서 다른 영상에 붙지 않게 함
        self.assertEqual(session.scale_algorithms, {"a.mp4": "lanczos"})
        self.assertEqual(session.service.scale_algorithms, {})

    def test_reassigning_after_a_content_change_applies_the_new_value(self) -> None:
        path = self._video("a.mp4")
        session = self._session()
        session.set_scale_algorithm(["a.mp4"], "lanczos")
        self._persist_algorithms(session)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE manual_scale_algorithm SET fingerprint = ?", ("0" * 32,))
            conn.commit()
        finally:
            conn.close()
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            session.get_summary_report(ensure_keyframe=False)
        session.set_scale_algorithm(["a.mp4"], "area")
        self.assertEqual(session.service.scale_algorithms, {"a.mp4": "area"})
        self.assertTrue(os.path.isfile(path))


if __name__ == "__main__":
    unittest.main()


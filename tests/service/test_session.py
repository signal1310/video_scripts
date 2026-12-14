"""UI 무관 ClassifierSession의 상태 보관과 설정 비의존 생성 계약 검증"""

import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from src.core.analysis.file_fingerprint import compute_fingerprint
from src.core.config import ClassifierConfig, EncodeConfig, ThresholdsConfig
from src.core.exceptions import DomainFileNotFoundError, DomainValueError
from src.core.models import VideoProps
from src.core.smart_action import SmartAction
from src.service.analysis_probe import StoredRows
from src.service.analysis_probe_repository import StoredEntry
from src.service.analysis_store import AnalysisStore, save_manual_target_store
from src.service.cache import DEFAULT_CACHE_REGISTRY, CacheRegistry, TableCache
from src.service.session import ClassifierSession, normalize_root_key
from tests._gui_helpers import isolate_app_state
from tests._session_helpers import build_session


class TestSessionDesignationFollowsContent(unittest.TestCase):
    """출력 해상도 직접 지정이 이름 변경, 폴더 이동, 복사, 다른 드라이브를 따라가는지"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.registry = CacheRegistry()
        self.addCleanup(DEFAULT_CACHE_REGISTRY.invalidate)
        self.db_path = os.path.join(self._tmp.name, "video_cache.sqlite3")
        self.store = AnalysisStore(self.db_path)
        self.addCleanup(self.store.close)
        self.root = os.path.join(self._tmp.name, "work")
        os.makedirs(self.root)

    def _session(self, root: str = "") -> ClassifierSession:
        return ClassifierSession(
            root_dir=root or self.root,
            config=ClassifierConfig(),
            registry=self.registry,
            store=self.store,
        )

    def _video(self, name: str, payload: bytes = b"VIDEO") -> str:
        path = os.path.join(self.root, name)
        with open(path, "wb") as handle:
            handle.write(payload)
        stat = os.stat(path)
        props = VideoProps(name, 1920, 1080, 0, 30.0, 9000, 128, 120.0, 500.0, "h264", 1.0)
        self.store.apply(
            (),
            [StoredEntry(name, stat.st_size, stat.st_mtime_ns, compute_fingerprint(path, stat.st_size), props)],
        )
        return path

    def _with_tier(self, session: ClassifierSession, name: str) -> None:
        session.set_manual_target_store({self.root: {name: "720p"}})
        self.store.write_manual_targets(session.manual_target_store)

    def test_rename_inside_the_folder_keeps_the_tier(self) -> None:
        path = self._video("big.mp4")
        session = self._session()
        self._with_tier(session, "big.mp4")
        os.rename(path, os.path.join(self.root, "renamed.mp4"))
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            report = session.get_summary_report(ensure_keyframe=False)
        self.assertEqual([ev.video.filename for ev in report.evaluations], ["renamed.mp4"])
        self.assertEqual(report.evaluations[0].manual_target, "720p")
        self.assertEqual(session.manual_target_tiers, {"renamed.mp4": "720p"})

    def test_copy_gets_the_tier_and_the_original_keeps_it(self) -> None:
        path = self._video("big.mp4")
        session = self._session()
        self._with_tier(session, "big.mp4")
        copy_path = os.path.join(self.root, "big copy.mp4")
        with open(path, "rb") as src, open(copy_path, "wb") as dst:
            dst.write(src.read())
        stat = os.stat(copy_path)
        props = VideoProps("big copy.mp4", 1920, 1080, 0, 30.0, 9000, 128, 120.0, 500.0, "h264", 1.0)
        self.store.apply(
            (),
            [StoredEntry("big copy.mp4", stat.st_size, stat.st_mtime_ns, compute_fingerprint(copy_path, stat.st_size), props)],
        )
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            report = session.get_summary_report(ensure_keyframe=False)
        tiers = {ev.video.filename: ev.manual_target for ev in report.evaluations}
        self.assertEqual(tiers, {"big.mp4": "720p", "big copy.mp4": "720p"})
        self.assertEqual(session.manual_target_tiers, {"big.mp4": "720p", "big copy.mp4": "720p"})

    def test_move_to_another_work_folder_takes_the_tier(self) -> None:
        path = self._video("big.mp4")
        session = self._session()
        self._with_tier(session, "big.mp4")
        other = os.path.join(self._tmp.name, "other")
        os.makedirs(other)
        os.rename(path, os.path.join(other, "big.mp4"))
        session.set_root_dir(other)
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            report = session.get_summary_report(ensure_keyframe=False)
        self.assertEqual(report.evaluations[0].manual_target, "720p")
        self.assertEqual(session.manual_target_tiers, {"big.mp4": "720p"})
        self.assertEqual(session.manual_target_store, {normalize_root_key(other): {"big.mp4": "720p"}})


    def _poison_stored_fingerprint(self, name: str) -> None:
        """저장된 지정 행의 내용 지문만 다른 값으로 바꿔 같은 경로의 내용이 바뀐 상황을 만듬"""
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "UPDATE manual_target SET fingerprint = ? WHERE filename = ?",
                ("0" * 32, name),
            )
            conn.commit()
        finally:
            conn.close()

    def test_changed_content_at_the_same_path_is_not_judged_with_the_old_designation(self) -> None:
        self._video("big.mp4")
        session = self._session()
        self._with_tier(session, "big.mp4")
        self._poison_stored_fingerprint("big.mp4")
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            report = session.get_summary_report(ensure_keyframe=False)
        self.assertIsNone(report.evaluations[0].manual_target)
        # - 행은 남겨 두어 파일을 되돌리면 지정이 다시 적용됨
        self.assertEqual(session.manual_target_tiers, {"big.mp4": "720p"})
        self.assertEqual(
            self.store.read_manual_targets({}),
            {normalize_root_key(self.root): {"big.mp4": "720p"}},
        )

    def test_replacing_the_file_with_a_different_size_drops_the_designation(self) -> None:
        """크기까지 바뀐 파일은 스캔 후보가 없어도 옛 지정으로 판정하지 않음"""
        path = self._video("big.mp4")
        session = self._session()
        self._with_tier(session, "big.mp4")
        with open(path, "wb") as handle:
            handle.write(b"REPLACED WITH OTHER CONTENT")
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            session.service.prepare_cache()
        self.assertTrue(session.sync_designations())
        # - 행은 남겨 두지만 판정에는 쓰지 않음
        self.assertEqual(session.manual_target_tiers, {"big.mp4": "720p"})
        self.assertEqual(session.service.manual_targets, {})

    def test_reassigning_after_a_content_change_applies_the_new_designation(self) -> None:
        self._video("big.mp4")
        session = self._session()
        self._with_tier(session, "big.mp4")
        self._poison_stored_fingerprint("big.mp4")
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            session.get_summary_report(ensure_keyframe=False)
        session.set_manual_target_tier(["big.mp4"], "720p")
        with patch("src.core.analysis.prober.probe_files", return_value=[]):
            report = session.get_summary_report(ensure_keyframe=False)
        self.assertEqual(report.evaluations[0].manual_target, "720p")
        self.assertEqual(session.manual_target_tiers, {"big.mp4": "720p"})


class TestClassifierSession(unittest.TestCase):
    """분류 세션의 생성 부수효과, 예외 규칙, 캐시 조회 동작을 검증"""

    def setUp(self) -> None:
        """테스트 간 클래스 전역 캐시 누수를 막기 위해 종료 시 캐시 초기화 등록"""
        self.addCleanup(DEFAULT_CACHE_REGISTRY.invalidate)

    def test_init_does_not_read_or_write_app_state(self) -> None:
        """세션 생성이 상태 파일을 읽거나 쓰지 않는 순수 객체임을 검증"""
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch("src.core.settings.app_state.load_app_state", side_effect=AssertionError),
            patch("src.core.settings.app_state.save_app_state", side_effect=AssertionError),
            patch(
                "src.core.settings.app_state.ensure_default_config_files",
                side_effect=AssertionError,
            ),
        ):
            session = ClassifierSession(tmpdir, ClassifierConfig())
            self.assertEqual(session.root_dir, tmpdir)

    def test_exception_tokens_and_rules_sync(self) -> None:
        """예외 토큰 정규화, 커스텀 규칙 보존, 일괄 초기화 동작을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig())
            session.set_exception_tokens([" v.codec == 'h264' ", "   "])
            self.assertEqual(session.exception_tokens, ["v.codec == 'h264'"])
            self.assertEqual(len(session.exception_rules), 1)

            session.add_exception_rule(lambda _v: False)
            self.assertEqual(len(session.exception_rules), 2)

            session.clear_exception_rules()
            self.assertEqual(session.exception_tokens, [])
            self.assertEqual(session.exception_rules, [])

    def test_cached_report_defaults_without_cache(self) -> None:
        """캐시가 없을 때 get_cached_report가 None을 반환함을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig())
            self.assertIsNone(session.get_cached_report())
            self.assertFalse(session.has_cache)

    def test_cached_report_job_forwards_progress_callback(self) -> None:
        """세션의 캐시 재평가 작업이 진행 보고기를 서비스까지 넘기는지 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig())
            seen: list[tuple[int, int]] = []
            with patch.object(
                session._service, "cached_report_job", return_value=None
            ) as service_job:
                self.assertIsNone(session.cached_report_job(None, lambda d, t: seen.append((d, t))))
            service_job.assert_called_once()
            self.assertTrue(callable(service_job.call_args.args[1]))

    def test_get_cached_report_takes_no_progress_parameter(self) -> None:
        """진행 보고 없이 결과만 돌려주는 get_cached_report는 진행 인자를 받지 않는지 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig())
            with self.assertRaises(TypeError):
                session.get_cached_report(lambda d, t: None)  # type: ignore[call-arg]

    def test_set_root_dir_rejects_empty_path(self) -> None:
        """빈 작업 폴더 경로를 도메인 예외로 거부함을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig())
            with self.assertRaises(DomainValueError):
                session.set_root_dir("")

    def test_set_config_and_multiple_roots_update_session_state(self) -> None:
        """설정 교체, 다중 작업 폴더 지정, 예상 분석 조회가 세션 상태에 반영되는지 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            other = os.path.join(tmpdir, "other")
            os.makedirs(other)
            session = ClassifierSession(tmpdir, ClassifierConfig())
            session.set_config(
                ClassifierConfig(thresholds=ThresholdsConfig(over_bitrate_ratio=1.55))
            )
            self.assertAlmostEqual(session.config.thresholds.over_bitrate_ratio, 1.55)

            session.set_root_dirs([tmpdir, other])
            self.assertEqual(session.root_dirs, (tmpdir, other))

            estimate = session.estimate_analysis(include_keyframe=True)
            self.assertEqual(estimate.pending_count, 0)

            session.include_keyframe_interval(True, eager_prepare=False)
            self.assertTrue(session.include_keyframe)

    def test_get_summary_report_forwards_prescan_and_callbacks_and_invalidates(self) -> None:
        """복원 판정 결과가 분석 준비에 그대로 전달되고, 콜백 설정과 캐시 초기화가 서비스에 닿는지 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig(), registry=CacheRegistry())
            prescan = StoredRows((), frozenset(), False)
            service = session._service
            with (
                patch.object(service, "prepare_cache") as prepare,
                patch.object(service, "evaluate_all", return_value=MagicMock()) as evaluate,
            ):
                stage = MagicMock()
                session.get_summary_report(
                    ensure_keyframe=True, prescan=prescan, on_stage_progress=stage
                )
            prepare.assert_called_once_with(
                force_keyframe=True, prescan=prescan, on_stage_progress=stage
            )
            evaluate.assert_called_once_with(
                ensure_keyframe=True,
                prescan=prescan,
                on_progress=None,
                on_stage_progress=stage,
            )

            progress = MagicMock()
            session.set_callbacks(on_progress=progress, on_is_cancelled=None)
            self.assertIs(service.on_progress, progress)
            self.assertIsNone(service.on_is_cancelled)

            with patch.object(service, "invalidate_cache") as invalidate:
                session.invalidate_cache()
            invalidate.assert_called_once_with()


class TestClassifierSessionSafety(unittest.TestCase):
    """세션의 무효 예외 토큰 경고, 경로 검증, 복원 후 캐시 일관성을 검증"""

    def test_invalid_exception_token_is_reported_not_silently_dropped(self) -> None:
        """파싱 불가 예외 토큰을 건너뛰면서 경고 로그를 남김을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig(), registry=CacheRegistry())
            with self.assertLogs("src.service.session", level="WARNING") as cm:
                session.set_exception_tokens(["v.fps >= 6O", "keep"])
            self.assertEqual(len(session.exception_rules), 1)
            self.assertIn("v.fps >= 6O", cm.output[0])

    def test_set_root_dir_rejects_missing_directory(self) -> None:
        """존재하지 않는 작업 폴더로의 변경을 거부함을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig(), registry=CacheRegistry())
            with self.assertRaises(DomainFileNotFoundError):
                session.set_root_dir(os.path.join(tmpdir, "missing"))

    def test_exception_keyword_with_dot_is_not_treated_as_expression(self) -> None:
        """dev.mp4, final_v.2 같은 점이 든 파일명 키워드가 조건식 오류가 아닌 키워드로 처리됨을 검증"""
        from src.core.evaluation.exception_rules import validate_exception_token

        for token in ("dev.mp4", "final_v.2", "obs v.1"):
            fn, err = validate_exception_token(token)
            self.assertIsNone(err)
            self.assertIsNotNone(fn)
        fn_bad, err_bad = validate_exception_token("v.fps >= 6O")
        self.assertIsNone(fn_bad)
        self.assertIsNotNone(err_bad)


class TestManualOutputTierSession(unittest.TestCase):
    """세션의 출력 해상도 직접 지정 설정, 해제, 작업 폴더별 저장소, 분석 시 정리, 재평가 반영을 검증"""

    def test_set_and_clear_manual_tiers_within_current_root(self) -> None:
        """지정, 자동 복귀, 모두 해제가 현재 작업 폴더 항목만 바꾸고 빈 폴더 항목은 저장소에서 제외됨을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig(), registry=CacheRegistry())
            session.set_manual_target_tier(["a.mp4", "b.mp4"], "720p")
            self.assertEqual(session.manual_target_tiers, {"a.mp4": "720p", "b.mp4": "720p"})

            session.set_manual_target_tier(["a.mp4"], "keep")
            session.set_manual_target_tier(["b.mp4"], None)
            self.assertEqual(session.manual_target_tiers, {"a.mp4": "keep"})

            session.clear_manual_target_tiers()
            self.assertEqual(session.manual_target_tiers, {})
            self.assertEqual(session.manual_target_store, {})

    def test_manual_tiers_are_scoped_per_working_folder(self) -> None:
        """작업 폴더를 바꾸면 이전 폴더의 직접 지정이 보이지 않고 돌아오면 복원됨을 검증"""
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            session = ClassifierSession(first, ClassifierConfig(), registry=CacheRegistry())
            session.set_manual_target_tier(["a.mp4"], "720p")

            session.set_root_dir(second)
            self.assertEqual(session.manual_target_tiers, {})
            session.set_manual_target_tier(["z.mp4"], "keep")
            session.clear_manual_target_tiers()
            self.assertEqual(
                session.manual_target_store, {normalize_root_key(first): {"a.mp4": "720p"}}
            )

            session.set_root_dir(first)
            self.assertEqual(session.manual_target_tiers, {"a.mp4": "720p"})

    def test_same_folder_spellings_share_one_entry(self) -> None:
        """구분자, 끝 구분자, 대소문자가 달라도 같은 폴더는 한 항목으로 조회, 저장되고 옛 키는 같은 키로 합쳐짐을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig(), registry=CacheRegistry())
            session.set_manual_target_tier(["a.mp4"], "720p")
            spellings = [tmpdir.replace(os.sep, "/"), tmpdir + os.sep, tmpdir.swapcase()]
            for spelling in spellings:
                if not os.path.isdir(spelling):
                    continue
                session.set_root_dir(spelling)
                with self.subTest(spelling=spelling):
                    self.assertEqual(session.manual_target_tiers, {"a.mp4": "720p"})

            session.set_root_dir(tmpdir)
            session.set_manual_target_store(
                {tmpdir.replace(os.sep, "/"): {"a.mp4": "720p"}, tmpdir: {"b.mp4": "keep"}}
            )
            self.assertEqual(session.manual_target_tiers, {"a.mp4": "720p", "b.mp4": "keep"})
            self.assertEqual(list(session.manual_target_store), [normalize_root_key(tmpdir)])

    def test_invalid_manual_value_is_rejected(self) -> None:
        """규격 키와 keep 외 값은 도메인 예외로 거부하고 저장하지 않음을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig(), registry=CacheRegistry())
            with self.assertRaises(DomainValueError):
                session.set_manual_target_tier(["a.mp4"], "8K")
            self.assertEqual(session.manual_target_tiers, {})

    def test_store_round_trip_applies_to_current_folder(self) -> None:
        """저장된 전체 맵을 적용하면 현재 작업 폴더 몫만 조회되고 저장용 사본에는 빈 항목이 빠짐을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            session = ClassifierSession(tmpdir, ClassifierConfig(), registry=CacheRegistry())
            session.set_manual_target_store(
                {tmpdir: {"a.mp4": "keep"}, os.path.join(tmpdir, "other"): {}}
            )
            self.assertEqual(session.manual_target_tiers, {"a.mp4": "keep"})
            self.assertEqual(
                session.manual_target_store, {normalize_root_key(tmpdir): {"a.mp4": "keep"}}
            )

    def test_report_reflects_manual_tier_changes_without_rescan(self) -> None:
        """메모리 캐시 기준 재평가에 직접 지정이 즉시 반영되고 자동으로 되돌리면 원래 판정으로 돌아감을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            vid = VideoProps("a.mp4", 1920, 1080, 0, 30.0, 9000, 128, 107.0, 100.0, "h264", 1.0)
            registry = CacheRegistry()
            registry.put(tmpdir, TableCache(tmpdir, [vid], include_keyframe=True))
            cfg = ClassifierConfig(encode=EncodeConfig(max_resolution_tier="720p"))
            session = ClassifierSession(tmpdir, cfg, registry=registry)

            report = session.get_cached_report()
            assert report is not None
            self.assertEqual(report.evaluations[0].smart_action, SmartAction.ENCODE_DOWNSCALE)

            session.set_manual_target_tier(["a.mp4"], "keep")
            report = session.get_cached_report()
            assert report is not None
            self.assertNotEqual(report.evaluations[0].smart_action, SmartAction.ENCODE_DOWNSCALE)

            session.set_manual_target_tier(["a.mp4"], None)
            report = session.get_cached_report()
            assert report is not None
            self.assertEqual(report.evaluations[0].smart_action, SmartAction.ENCODE_DOWNSCALE)

    def test_analysis_prunes_names_missing_from_root(self) -> None:
        """분석 시 작업 폴더에 없는 파일명만 직접 지정 항목에서 삭제함을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = ClassifierConfig()
            for path in (os.path.join(tmpdir, "a.mp4"), os.path.join(tmpdir, "b.mp4")):
                with open(path, "wb") as f:
                    f.write(b"v")
            vid = VideoProps("a.mp4", 1280, 720, 0, 30.0, 3000, 128, 40.0, 100.0, "h264", 1.0)
            registry = CacheRegistry()
            registry.put(tmpdir, TableCache(tmpdir, [vid], include_keyframe=True))
            session = ClassifierSession(tmpdir, cfg, registry=registry)
            session.set_manual_target_store(
                {tmpdir: {"a.mp4": "720p", "b.mp4": "keep", "gone.mp4": "720p"}}
            )

            session.get_summary_report()
            self.assertEqual(session.manual_target_tiers, {"a.mp4": "720p", "b.mp4": "keep"})

    def test_designation_sync_releases_the_analysis_db_handle(self) -> None:
        """지정 이관 판정을 마친 뒤 분석 DB 파일 핸들이 남지 않아 데이터 폴더를 그대로 지울 수 있음을 검증"""
        state_root = tempfile.TemporaryDirectory()
        work = tempfile.TemporaryDirectory()
        self.addCleanup(state_root.cleanup)
        self.addCleanup(work.cleanup)
        isolate_app_state(self, state_root.name)
        with open(os.path.join(work.name, "regular.mp4"), "wb") as f:
            f.write(b"v" * 64)
        save_manual_target_store({work.name: {"regular.mp4": "keep"}})
        vid = VideoProps("regular.mp4", 1920, 1080, 0, 30.0, 9000, 128, 112.5, 100.0, "h264", 1.0)
        DEFAULT_CACHE_REGISTRY.put(work.name, TableCache(work.name, [vid], include_keyframe=True))

        session = build_session(work.name)
        session.get_summary_report()
        session.set_manual_target_tier(["regular.mp4"], None)
        session.get_summary_report()

        # - 판정이 연 분석 DB 연결이 남아 있으면 Windows에서 PermissionError가 남
        shutil.rmtree(state_root.name)
        self.assertFalse(os.path.exists(state_root.name))


if __name__ == "__main__":
    unittest.main(verbosity=2)

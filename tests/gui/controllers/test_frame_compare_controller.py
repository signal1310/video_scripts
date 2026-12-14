"""전후 비교 컨트롤러 검증: 세션 계획 구성, 추출 위임, 미리 보기 라우팅, 종료 정리, 진입점 연결

- 프로빙은 가짜로 바꾸고, 캐시 저장소와 인코딩 이력은 임시 DB를 씀
- 창은 미리 보기 컨트롤러가 하나만 가지므로 이 컨트롤러는 미리 보기 대역으로 라우팅만 확인
"""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

if TYPE_CHECKING:
    from src.gui.controllers.frame_compare_controller import FrameCompareWindowHost
    from src.gui.preview.preview_controller import PreviewController

from src.core.analysis.file_fingerprint import compute_fingerprint
from src.core.analysis.frame_analysis import CROP_SCAN_VERSION, FRAME_ANALYSIS_VERSION, TierScore
from src.core.analysis.frame_compare import FrameSource
from src.core.analysis.frame_crop_region import ActiveRegion
from src.core.config import ClassifierConfig
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.encode_state import EncodeState
from src.core.models import ActiveFrame, SummaryReport, VideoEvaluation
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.core.workspace_paths import resolve_source_filepath
from src.gui.controllers import frame_compare_controller as module
from src.gui.controllers.frame_compare_controller import (
    FrameCompareController,
    attach_frame_compare,
    build_compare_service,
)
from src.gui.table.video_table_view import VideoTableView
from src.service.encode.encode_history import EncodeHistory, NewItem
from src.service.encode.encode_job import EncodeJob, job_to_json
from src.service.frame_analysis.frame_analysis_record import FrameAnalysisRecord
from src.service.frame_analysis.frame_analysis_store import FrameAnalysisStore
from src.service.frame_analysis.frame_compare_service import (
    ExtractedFrames,
    FrameCompareExecutionError,
    FrameCompareFileMissing,
    FrameCompareService,
    FrameSourceInfo,
)
from src.service.frame_override_rows import review_region_box
from src.service.session import ClassifierSession
from tests._factories import make_eval, make_report, make_video
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


class _ControllerCase(GuiTestCase):
    """임시 파일, 저장소, 이력과 가짜 프로빙을 준비하는 기반"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = os.path.join(self.tmp.name, "video.mp4")
        self.archive = os.path.join(self.tmp.name, "video_원본보관.mp4")
        self.output = os.path.join(self.tmp.name, "video_out.mp4")
        for path in (self.source, self.archive, self.output):
            with open(path, "wb") as handle:
                handle.write(b"x")
        self.db_path = os.path.join(self.tmp.name, "cache.sqlite3")
        self.store = FrameAnalysisStore(self.db_path)
        self.addCleanup(self.store.close)
        self.history = EncodeHistory(self.db_path, sleep=lambda _s: None)
        self.addCleanup(self.history.close)
        self.service = build_compare_service(ClassifierConfig(), self.history)
        self.controller = FrameCompareController(self.service, self.store, history=self.history)
        self.addCleanup(self.controller.shutdown)

    def info(self, path: str, *, width: int = 3840, height: int = 2160) -> FrameSourceInfo:
        stat = os.stat(path)
        return FrameSourceInfo(
            path=path,
            filename=os.path.basename(path),
            width=width,
            height=height,
            duration_sec=100.0,
            fps=30.0,
            size_bytes=stat.st_size,
            mtime_ns=stat.st_mtime_ns,
        )

    def plan_json(self, crop_filter: str | None = None) -> str:
        """작업 기록에 저장하는 계획 입력 JSON, 잘라내기 확정 영상이면 crop 필터를 담음"""
        return job_to_json(
            EncodeJob(
                filename="video.mp4",
                root_dir=self.tmp.name,
                source_path=self.source,
                source_size=1,
                source_mtime_ns=1,
                source_duration_sec=100.0,
                source_ext="mp4",
                fps=30.0,
                quality=22.0,
                purpose=GatePurpose.COMPAT,
                output_size=None,
                scale_filter=None,
                maxrate_kbps=None,
                crop_filter=crop_filter,
            )
        )

    def save_record(
        self,
        path: str | None = None,
        filename: str | None = None,
        candidate: str | None = "1080p",
        analysis_version: int = FRAME_ANALYSIS_VERSION,
    ) -> FrameAnalysisRecord:
        info = self.info(self.source if path is None else path)
        record = FrameAnalysisRecord(
            filename=info.filename if filename is None else filename,
            filesize_bytes=info.size_bytes,
            mtime_ns=info.mtime_ns,
            fingerprint=compute_fingerprint(info.path, info.size_bytes),
            active_width=3840,
            active_height=2160,
            active_x=0,
            active_y=0,
            has_black_bars=False,
            metric_used="VMAF",
            vmaf_model="vmaf_v0.6.1",
            tier_scores=(TierScore(tier="1080p", ssim=0.9983, vmaf=98.7),),
            candidate_tier=candidate,
            valid_segments=3,
            total_segments=3,
            unmeasurable=False,
            is_vr_protected=False,
            measured_at="2026-11-22T00:00:00Z",
            analysis_version=analysis_version,
        )
        self.store.save(record)
        return record


class SessionTests(_ControllerCase):
    """프로빙, 최근 결과, 캐시 점수로 만든 세션"""

    def _probe(self, path: str) -> FrameSourceInfo:
        return self.info(path)

    def test_session_maps_result_candidate_and_scores(self) -> None:
        self.save_record(path=self.archive, filename="video.mp4")
        batch = self.history.create_batch(
            self.tmp.name,
            '{"encoder": "libx264"}',
            [NewItem(source_path=self.source, source_size=1, source_mtime_ns=1, plan_json=self.plan_json())],
        )
        self.history.update_item(
            batch,
            self.source,
            {"state": EncodeState.DONE, "output_path": self.output, "archive_path": self.archive},
        )
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = self.controller.build_session(self.source, 250.0)
        self.assertEqual(session.filename, "video.mp4")
        self.assertEqual((session.width, session.height, session.fps), (3840, 2160, 30.0))
        self.assertEqual(session.position_sec, 100.0)
        self.assertEqual(session.plan.original.path, self.archive)
        self.assertEqual(session.plan.default_key, "result")
        target = session.plan.target("1080p")
        assert target is not None
        self.assertEqual(target.label, "1080p 축소 비교")
        self.assertEqual(session.scores[0].tier, "1080p")
        self.assertEqual(session.plan.targets[0].label, "인코딩 결과")

    def test_session_carries_the_matching_report_evaluation(self) -> None:
        """비교 세션이 표 판정 결과를 실어 출력 해상도 1클릭 지정에 쓰는지 검증"""
        ev = make_eval(make_video(filename="video.mp4"))
        controller = FrameCompareController(
            self.service,
            self.store,
            history=self.history,
            report_provider=lambda: make_report([ev], root_dir=self.tmp.name),
        )
        self.addCleanup(controller.shutdown)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = controller.build_session(self.source, 0.0)
        self.assertIs(session.evaluation, ev)

    def test_session_matches_the_evaluation_in_the_same_subfolder(self) -> None:
        """같은 basename이 상위와 하위 폴더에 함께 있어도 원본 경로가 같은 판정 결과를 고르는지 검증"""
        shallow = make_eval(make_video(filename="clip.mp4"))
        nested = make_eval(make_video(filename="a/clip.mp4"))
        source_path = os.path.join(self.tmp.name, "a", "clip.mp4")
        os.makedirs(os.path.dirname(source_path))
        for path in (os.path.join(self.tmp.name, "clip.mp4"), source_path):
            with open(path, "wb") as handle:
                handle.write(b"x")
        controller = FrameCompareController(
            self.service,
            self.store,
            history=self.history,
            report_provider=lambda: make_report([shallow, nested], root_dir=self.tmp.name),
        )
        self.addCleanup(controller.shutdown)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = controller.build_session(source_path, 0.0)
        self.assertIs(session.evaluation, nested)
        self.assertEqual(session.filename, "clip.mp4")

    def test_session_matches_the_only_nested_evaluation(self) -> None:
        """리포트에 하위 폴더 판정 결과만 있어도 그 경로의 원본과 맞는지 검증"""
        nested = make_eval(make_video(filename="a/clip.mp4"))
        source_path = os.path.join(self.tmp.name, "a", "clip.mp4")
        os.makedirs(os.path.dirname(source_path))
        with open(source_path, "wb") as handle:
            handle.write(b"x")
        controller = FrameCompareController(
            self.service,
            self.store,
            history=self.history,
            report_provider=lambda: make_report([nested], root_dir=self.tmp.name),
        )
        self.addCleanup(controller.shutdown)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = controller.build_session(source_path, 0.0)
        self.assertIs(session.evaluation, nested)

    def test_session_matches_the_evaluation_in_another_root_of_the_workspace(self) -> None:
        """여러 작업 폴더에서 같은 basename이 겹쳐도 라벨이 가리키는 폴더의 판정 결과를 고르는지 검증"""
        first_root = os.path.join(self.tmp.name, "r1")
        second_root = os.path.join(self.tmp.name, "r2")
        for root in (first_root, second_root):
            os.makedirs(root)
            with open(os.path.join(root, "clip.mp4"), "wb") as handle:
                handle.write(b"x")
        first = make_eval(make_video(filename="clip.mp4"))
        second = make_eval(make_video(filename="r2/clip.mp4"))
        controller = FrameCompareController(
            self.service,
            self.store,
            history=self.history,
            report_provider=lambda: make_report(
                [first, second], root_dir=f"{first_root};{second_root}"
            ),
        )
        self.addCleanup(controller.shutdown)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = controller.build_session(os.path.join(second_root, "clip.mp4"), 0.0)
        self.assertIs(session.evaluation, second)
        self.assertEqual(session.filename, "clip.mp4")

    def test_session_without_a_report_has_no_evaluation(self) -> None:
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertIsNone(session.evaluation)

    def test_cache_from_another_analysis_version_is_ignored(self) -> None:
        """분석 방식이 달라 버전이 어긋난 캐시는 후보와 점수에 쓰지 않는지 검증"""
        self.save_record(analysis_version=FRAME_ANALYSIS_VERSION - 1)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertEqual(session.scores, ())
        self.assertEqual(session.active_frame, None)
        self.assertEqual(session.plan.default_key, "1440p")

    def test_result_comparison_uses_the_crop_recorded_in_the_encode_plan(self) -> None:
        """결과를 만든 계획의 crop 필터로 원본 프레임을 결과 파일 크기에 맞추는지 검증"""
        for plan_json, expected in (
            (self.plan_json("crop=1216:2160:1312:0"), ActiveFrame(1216, 2160, 1312, 0)),
            (self.plan_json(), None),
        ):
            with self.subTest(crop_filter=expected):
                batch = self.history.create_batch(
                    self.tmp.name,
                    '{"encoder": "libx264"}',
                    [
                        NewItem(
                            source_path=self.source,
                            source_size=1,
                            source_mtime_ns=1,
                            plan_json=plan_json,
                        )
                    ],
                )
                self.history.update_item(
                    batch,
                    self.source,
                    {"state": EncodeState.DONE, "output_path": self.output},
                )
                with mock.patch.object(self.service, "probe", side_effect=self._probe):
                    session = self.controller.build_session(self.source, 0.0)
                self.assertEqual(session.plan.original.crop, expected)
                result = session.plan.target("result")
                assert result is not None
                self.assertIsNone(result.crop)

    def test_probe_errors_become_error_sessions(self) -> None:
        with mock.patch.object(
            self.service, "probe", side_effect=FrameCompareFileMissing("파일 없음")
        ):
            session = self.controller.build_session(self.source, 0.0)
        self.assertEqual(session.plan.reason, "파일 없음")
        self.assertEqual(session.duration_sec, 0.0)
        with mock.patch.object(
            self.service,
            "probe",
            side_effect=FrameCompareExecutionError("영상 정보를 읽지 못했습니다: boom"),
        ):
            session = self.controller.build_session(self.source, 0.0)
        self.assertIn("boom", session.plan.reason)

    def test_result_probe_failure_keeps_downscale_targets_only(self) -> None:
        calls: list[str] = []

        def probe(path: str) -> FrameSourceInfo:
            calls.append(path)
            if path == self.output:
                raise FrameCompareFileMissing("파일 없음")
            return self.info(path)

        with mock.patch.object(self.service, "probe", side_effect=probe), mock.patch.object(
            self.service, "comparable_result", return_value=(self.source, self.output)
        ):
            session = self.controller.build_session(self.source, 3.0)
        self.assertEqual(calls, [self.source, self.output])
        self.assertNotEqual(session.plan.targets[0].key, "result")
        self.assertEqual(session.position_sec, 3.0)


    def test_archive_original_geometry_drives_the_plan(self) -> None:
        """보관 원본을 프로빙해 메타, 축소 비교 대상, 캐시 조회를 그 기준으로 만듦"""
        batch = self.history.create_batch(
            self.tmp.name,
            '{"encoder": "libx264"}',
            [NewItem(source_path=self.source, source_size=1, source_mtime_ns=1, plan_json=self.plan_json())],
        )
        self.history.update_item(
            batch,
            self.source,
            {"state": EncodeState.DONE, "output_path": self.output, "archive_path": self.archive},
        )
        info = self.info(self.archive)
        self.store.save(
            FrameAnalysisRecord(
                filename="video.mp4",
                filesize_bytes=info.size_bytes,
                mtime_ns=info.mtime_ns,
                fingerprint=compute_fingerprint(info.path, info.size_bytes),
                active_width=3840,
                active_height=2160,
                active_x=0,
                active_y=0,
                has_black_bars=False,
                metric_used="VMAF",
                vmaf_model="vmaf_v0.6.1",
                tier_scores=(TierScore(tier="1080p", ssim=0.9983, vmaf=98.7),),
                candidate_tier="1080p",
                valid_segments=3,
                total_segments=3,
                unmeasurable=False,
                is_vr_protected=False,
                measured_at="2026-11-22T00:00:00Z",
                analysis_version=FRAME_ANALYSIS_VERSION,
            )
        )

        def probe(path: str) -> FrameSourceInfo:
            if path == self.archive:
                return self.info(path, width=3840, height=2160)
            return self.info(path, width=1920, height=1080)

        with mock.patch.object(self.service, "probe", side_effect=probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertEqual(session.filename, "video.mp4")
        self.assertEqual((session.width, session.height), (3840, 2160))
        self.assertEqual(session.plan.original.path, self.archive)
        self.assertIn("원본 3840x2160", f"원본 {session.plan.original.detail}")
        self.assertIn("1440p", [target.key for target in session.plan.targets])
        self.assertEqual(session.scores[0].tier, "1080p")

    def test_session_uses_crop_confirmed_active_frame(self) -> None:
        """잘라내기 확정 영상의 비교 세션이 활성 화면 크기와 크롭을 축소 비교에 넘기는지 검증"""
        info = self.info(self.source)
        record = FrameAnalysisRecord(
            filename="video.mp4",
            filesize_bytes=info.size_bytes,
            mtime_ns=info.mtime_ns,
            fingerprint=compute_fingerprint(info.path, info.size_bytes),
            active_width=1600,
            active_height=1000,
            active_x=260,
            active_y=40,
            has_black_bars=True,
            metric_used="VMAF",
            vmaf_model="vmaf_v0.6.1",
            tier_scores=(TierScore(tier="720p", ssim=0.9983, vmaf=98.7),),
            candidate_tier="720p",
            valid_segments=3,
            total_segments=3,
            unmeasurable=False,
            is_vr_protected=False,
            measured_at="2026-11-22T00:00:00Z",
            analysis_version=FRAME_ANALYSIS_VERSION,
        )
        self.store.save(record)
        active = ActiveFrame(1600, 1000, 260, 40)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertEqual((session.width, session.height), (1600, 1000))
        self.assertEqual(session.active_frame, active)
        target = session.plan.target("720p")
        assert target is not None
        self.assertEqual(target.crop, active)

        self.store.set_crop_exclusion(self.source, True)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            excluded = self.controller.build_session(self.source, 0.0)
        self.assertIsNone(excluded.active_frame)
        self.assertEqual((excluded.width, excluded.height), (3840, 2160))

        config = ClassifierConfig()
        config.encode.crop_black_bars = False
        controller = FrameCompareController(
            self.service, self.store, config_provider=lambda: config
        )
        self.addCleanup(controller.shutdown)
        self.store.set_crop_exclusion(self.source, False)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            disabled = controller.build_session(self.source, 0.0)
        self.assertIsNone(disabled.active_frame)

    def test_manual_frame_applies_without_an_analysis_record(self) -> None:
        """분석 캐시 행이 없어도 영상별 사용자 지정 활성 화면이 비교 세션에 적용되는지 검증

        - 표가 자동 감지 결과를 모르는 영상도 사용자가 직접 사각형을 그릴 수 있으므로,
          비교 창은 기록 없이 전체 프레임을 기준으로 그 지정을 그대로 씀
        - 수동 VR 보호는 사용자 지정보다 우선해 잘라내지 않음
        """

        def _probe(path: str) -> FrameSourceInfo:
            return self.info(path, width=1920, height=1080)

        self.store.set_manual_active_frame(
            self.source, ActiveFrame(1280, 720, 320, 180), frame_width=1920, frame_height=1080
        )
        with mock.patch.object(self.service, "probe", side_effect=_probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertEqual(self.store.count(), 0)
        self.assertEqual(session.active_frame, ActiveFrame(1280, 720, 320, 180))
        self.assertEqual((session.width, session.height), (1280, 720))

        self.store.set_vr_override(
            source_path=self.source, filename="video.mp4", manual_vr=True
        )
        with mock.patch.object(self.service, "probe", side_effect=_probe):
            protected = self.controller.build_session(self.source, 0.0)
        self.assertIsNone(protected.active_frame)
        self.assertEqual((protected.width, protected.height), (1920, 1080))

    def test_review_hold_stops_the_comparison_crop_until_the_user_confirms(self) -> None:
        """여백 확인 필요 영상의 비교 창이 인코더와 같이 자동 크롭을 보류하는지 검증"""
        info = self.info(self.source)
        record = replace(
            self.save_record(),
            filename="video.mp4",
            filesize_bytes=info.size_bytes,
            mtime_ns=info.mtime_ns,
            active_width=1600,
            active_height=1000,
            active_x=260,
            active_y=40,
            has_black_bars=True,
            dark_outliers_ignored=True,
        )
        self.store.save(record)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertIsNone(session.active_frame)
        self.assertEqual((session.width, session.height), (3840, 2160))
        target = session.plan.target("1080p")
        assert target is not None
        self.assertIsNone(target.crop)

        # 자동 감지로 되돌리기나 전체 화면 유지는 확인 표시를 남겨 비교도 자동 크롭을 씀
        self.store.set_crop_review_acknowledged(
            self.source, record.active_region
        )
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            confirmed = self.controller.build_session(self.source, 0.0)
        self.assertEqual(confirmed.active_frame, ActiveFrame(1600, 1000, 260, 40))

    def test_crop_only_cache_keeps_the_active_frame_without_scores(self) -> None:
        """여백 감지 전용 행도 비교 창에서 활성 화면 크롭으로 쓰이고 점수는 비우는지 검증"""
        info = self.info(self.source)
        self.store.save(
            FrameAnalysisRecord(
                filename="video.mp4",
                filesize_bytes=info.size_bytes,
                mtime_ns=info.mtime_ns,
                fingerprint=compute_fingerprint(info.path, info.size_bytes),
                active_width=1216,
                active_height=2160,
                active_x=1312,
                active_y=0,
                has_black_bars=True,
                metric_used="",
                vmaf_model="",
                tier_scores=(),
                candidate_tier=None,
                valid_segments=9,
                total_segments=9,
                unmeasurable=False,
                is_vr_protected=False,
                measured_at="2026-11-23T00:00:00Z",
                analysis_version=CROP_SCAN_VERSION,
            )
        )
        config = ClassifierConfig()
        config.encode.frame_analysis_mode = "precise"
        controller = FrameCompareController(
            self.service, self.store, config_provider=lambda: config
        )
        self.addCleanup(controller.shutdown)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = controller.build_session(self.source, 0.0)
        self.assertEqual(session.active_frame, ActiveFrame(1216, 2160, 1312, 0))
        self.assertEqual((session.width, session.height), (1216, 2160))
        self.assertEqual(session.scores, ())
        target = session.plan.target("1080p")
        assert target is not None
        self.assertEqual(target.crop, ActiveFrame(1216, 2160, 1312, 0))

    def test_active_region_is_rejudged_with_the_current_no_bars_ratio(self) -> None:
        """면적 상한을 낮춘 뒤에도 비교 창이 표처럼 화면 여백 없음으로 되돌리는지 검증"""
        info = self.info(self.source)
        self.store.save(
            FrameAnalysisRecord(
                filename="video.mp4",
                filesize_bytes=info.size_bytes,
                mtime_ns=info.mtime_ns,
                fingerprint=compute_fingerprint(info.path, info.size_bytes),
                active_width=3600,
                active_height=2000,
                active_x=120,
                active_y=80,
                has_black_bars=True,
                metric_used="VMAF",
                vmaf_model="vmaf_v0.6.1",
                tier_scores=(TierScore(tier="1080p", ssim=0.9983, vmaf=98.7),),
                candidate_tier="1080p",
                valid_segments=3,
                total_segments=3,
                unmeasurable=False,
                is_vr_protected=False,
                measured_at="2026-11-22T00:00:00Z",
                analysis_version=FRAME_ANALYSIS_VERSION,
            )
        )
        config = ClassifierConfig()
        config.encode.active_area_no_bars_ratio = 0.5
        controller = FrameCompareController(
            self.service, self.store, config_provider=lambda: config
        )
        self.addCleanup(controller.shutdown)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = controller.build_session(self.source, 0.0)
        self.assertIsNone(session.active_frame)
        self.assertEqual((session.width, session.height), (3840, 2160))

        config.encode.active_area_no_bars_ratio = 0.99
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            kept = controller.build_session(self.source, 0.0)
        self.assertEqual(kept.active_frame, ActiveFrame(3600, 2000, 120, 80))

    def test_candidate_tier_is_rejudged_with_the_current_thresholds(self) -> None:
        """SSIM 기준을 올린 뒤 캐시 후보 대신 다시 판정한 후보를 쓰는지 검증"""
        info = self.info(self.source)
        self.store.save(
            FrameAnalysisRecord(
                filename="video.mp4",
                filesize_bytes=info.size_bytes,
                mtime_ns=info.mtime_ns,
                fingerprint=compute_fingerprint(info.path, info.size_bytes),
                active_width=3840,
                active_height=2160,
                active_x=0,
                active_y=0,
                has_black_bars=False,
                metric_used="VMAF",
                vmaf_model="vmaf_v0.6.1",
                tier_scores=(TierScore(tier="1080p", ssim=0.9983, vmaf=98.7),),
                candidate_tier="1080p",
                valid_segments=3,
                total_segments=3,
                unmeasurable=False,
                is_vr_protected=False,
                measured_at="2026-11-22T00:00:00Z",
                analysis_version=FRAME_ANALYSIS_VERSION,
            )
        )
        config = ClassifierConfig()
        config.encode.roundtrip_ssim_threshold = 0.999
        controller = FrameCompareController(
            self.service, self.store, config_provider=lambda: config
        )
        self.addCleanup(controller.shutdown)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = controller.build_session(self.source, 0.0)
        self.assertIsNone(session.plan.candidate_tier)
        self.assertNotEqual(session.plan.default_key, "1080p")

        config.encode.roundtrip_ssim_threshold = 0.95
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            relaxed = controller.build_session(self.source, 0.0)
        self.assertEqual(relaxed.plan.candidate_tier, "1080p")
        self.assertEqual(relaxed.plan.default_key, "1080p")

    def test_session_carries_the_configured_scale_algorithm(self) -> None:
        """비교 세션이 재생 축소 왕복에 쓸 크기 조절 방식을 설정에서 실어 보내는지 검증"""
        config = ClassifierConfig()
        config.encode.scale_algorithm = "lanczos"
        controller = FrameCompareController(
            self.service, self.store, config_provider=lambda: config
        )
        self.addCleanup(controller.shutdown)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = controller.build_session(self.source, 0.0)
        self.assertEqual(session.scale_algorithm, "lanczos")

    def test_small_video_without_a_result_gets_one_nearest_target(self) -> None:
        """결과가 없고 의미 있는 축소 규격도 없는 작은 영상도 비교 대상 하나를 갖는지 검증"""
        info = self.info(self.source, width=644, height=360)

        def probe(path: str) -> FrameSourceInfo:
            del path
            return info

        with mock.patch.object(self.service, "probe", side_effect=probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertTrue(session.plan.can_compare)
        self.assertEqual(len(session.plan.targets), 1)
        self.assertEqual(session.plan.targets[0].key, "360p")
        self.assertEqual(session.plan.default_key, "360p")
        target = session.plan.target("360p")
        assert target is not None
        self.assertEqual(target.label, "360p 축소 비교")
        self.assertEqual(target.detail, "640x356")

    def _finish_archive_encode(self) -> None:
        """원본 교체 모드로 끝난 인코딩 기록을 남겨 비교 상대를 보관 원본으로 만듦"""
        batch = self.history.create_batch(
            self.tmp.name,
            '{"encoder": "libx264"}',
            [
                NewItem(
                    source_path=self.source,
                    source_size=1,
                    source_mtime_ns=1,
                    plan_json=self.plan_json(),
                )
            ],
        )
        self.history.update_item(
            batch,
            self.source,
            {"state": EncodeState.DONE, "output_path": self.output, "archive_path": self.archive},
        )

    def _save_archive_record(self) -> None:
        """보관 원본을 잰 분석 캐시 행(자동 감지 1600x1000+260,40)을 저장"""
        info = self.info(self.archive)
        self.store.save(
            FrameAnalysisRecord(
                filename="video.mp4",
                filesize_bytes=info.size_bytes,
                mtime_ns=info.mtime_ns,
                fingerprint=compute_fingerprint(info.path, info.size_bytes),
                active_width=1600,
                active_height=1000,
                active_x=260,
                active_y=40,
                has_black_bars=True,
                metric_used="VMAF",
                vmaf_model="vmaf_v0.6.1",
                tier_scores=(TierScore(tier="720p", ssim=0.9983, vmaf=98.7),),
                candidate_tier="720p",
                valid_segments=3,
                total_segments=3,
                unmeasurable=False,
                is_vr_protected=False,
                measured_at="2026-11-22T00:00:00Z",
                analysis_version=FRAME_ANALYSIS_VERSION,
            )
        )

    def _match_source_to_archive(self) -> None:
        """인코딩 전 원본이 보관 원본과 같은 크기, 수정 시각을 갖도록 맞춤"""
        archive_stat = os.stat(self.archive)
        with open(self.source, "wb") as handle:
            handle.write(b"x")
        os.utime(self.source, ns=(archive_stat.st_atime_ns, archive_stat.st_mtime_ns))

    def _place_result_over_the_source(self) -> None:
        """원본 교체처럼 결과 크기로 바꾸되 수정 시각은 보관 원본 값으로 되돌림"""
        archive_stat = os.stat(self.archive)
        with open(self.source, "wb") as handle:
            handle.write(b"result")
        os.utime(self.source, ns=(archive_stat.st_atime_ns, archive_stat.st_mtime_ns))

    def test_manual_frame_drawn_on_the_original_applies_to_the_archived_original(self) -> None:
        """인코딩 전 원본에 그린 사용자 지정이 보관 원본과 비교할 때 그대로 적용됨

        - 보관 원본은 사각형을 그린 원본과 같은 파일이고 인코더도 그 영역을 잘랐으므로,
          결과 파일 경로의 지정이라도 보관 원본의 식별 값과 맞으면 씀
        """
        self._match_source_to_archive()
        self.store.set_manual_active_frame(
            self.source, ActiveFrame(1280, 720, 0, 0), frame_width=3840, frame_height=2160
        )
        self._place_result_over_the_source()
        self._finish_archive_encode()
        self._save_archive_record()
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertEqual(session.plan.original.path, self.archive)
        self.assertEqual(session.active_frame, ActiveFrame(1280, 720, 0, 0))
        self.assertEqual((session.width, session.height), (1280, 720))
        self.assertEqual(self.store.count_manual_active_frames(), 1)

    def test_manual_frame_redrawn_on_the_result_does_not_apply_to_the_archive(self) -> None:
        """결과 파일에 다시 그린 사용자 지정은 보관 원본에 적용하지 않고 DB에도 남김

        - 결과 좌표로 그린 사각형은 보관 원본의 식별 값과 달라 비교 화면에서 무시되지만,
          결과 파일에는 유효한 지정이므로 지우거나 지금 값으로 덮지 않음
        """
        self._finish_archive_encode()
        self._place_result_over_the_source()
        self.store.set_manual_active_frame(
            self.source, ActiveFrame(1280, 720, 0, 0), frame_width=3840, frame_height=2160
        )
        self._save_archive_record()
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertEqual(session.plan.original.path, self.archive)
        self.assertEqual(session.active_frame, ActiveFrame(1600, 1000, 260, 40))
        self.assertEqual((session.width, session.height), (1600, 1000))
        self.assertEqual(self.store.count_manual_active_frames(), 1)
        self.assertEqual(
            self.store.load_manual_active_frames({self.source: (3840, 2160)}),
            {self.source: ActiveFrame(1280, 720, 0, 0)},
        )

    def test_crop_exclusion_set_before_the_encode_survives_the_comparison(self) -> None:
        """인코딩 전에 지정한 잘라내기 제외가 비교 창을 여는 것만으로 지워지지 않고 적용됨"""
        self._match_source_to_archive()
        self.store.set_crop_exclusion(self.source, True)
        self._place_result_over_the_source()
        self._finish_archive_encode()
        self._save_archive_record()
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertIsNone(session.active_frame)
        self.assertEqual((session.width, session.height), (3840, 2160))
        self.assertEqual(self.store.count_crop_exclusions(), 1)

    def test_crop_review_ack_survives_a_comparison_with_the_archived_original(self) -> None:
        """보관 원본과 비교하는 세션을 열어도 결과 파일의 여백 확인 표시가 지워지지 않음

        - 확인 표시는 결과 파일 식별 값으로 저장되므로 보관 원본 식별 값으로 조회하면 맞지 않지만,
          그 조회로 행을 지우면 표의 여백 확인 필요 경고가 되살아남
        """
        self._finish_archive_encode()
        self._place_result_over_the_source()
        info = self.info(self.archive)
        self.store.save(
            FrameAnalysisRecord(
                filename="video.mp4",
                filesize_bytes=info.size_bytes,
                mtime_ns=info.mtime_ns,
                fingerprint=compute_fingerprint(info.path, info.size_bytes),
                active_width=1600,
                active_height=1000,
                active_x=260,
                active_y=40,
                has_black_bars=True,
                dark_outliers_ignored=True,
                metric_used="VMAF",
                vmaf_model="vmaf_v0.6.1",
                tier_scores=(TierScore(tier="720p", ssim=0.9983, vmaf=98.7),),
                candidate_tier="720p",
                valid_segments=3,
                total_segments=3,
                unmeasurable=False,
                is_vr_protected=False,
                measured_at="2026-11-22T00:00:00Z",
                analysis_version=FRAME_ANALYSIS_VERSION,
            )
        )
        region = ActiveRegion(1600, 1000, 260, 40, has_black_bars=True, dark_outliers_ignored=True)
        box = review_region_box(region)
        self.store.set_crop_review_acknowledged(self.source, region)
        with mock.patch.object(self.service, "probe", side_effect=self._probe):
            session = self.controller.build_session(self.source, 0.0)
        self.assertEqual(session.plan.original.path, self.archive)
        self.assertEqual(
            self.store.load_crop_review_acknowledged({self.source: box}), frozenset({self.source})
        )

    def test_manual_frame_applies_when_the_compared_original_is_the_source(self) -> None:
        """비교 기준 원본이 source_path와 같으면 그 파일과 맞춘 지정을 적용하고, 보관 원본과 맞지 않으면 무시

        - 사용자 지정은 source_path 좌표로 저장되므로 보관 원본과 비교할 때는 보관 원본의 식별 값을
          기준으로 맞춰 보고, 결과 파일용 지정은 비교 화면에만 쓰지 않음
        """
        with open(self.archive, "wb") as handle:
            handle.write(b"archived original")
        self.store.set_manual_active_frame(
            self.source, ActiveFrame(1280, 720, 0, 0), frame_width=3840, frame_height=2160
        )
        for original_path, expected in (
            (self.source, ActiveFrame(1280, 720, 0, 0)),
            (self.archive, ActiveFrame(1600, 1000, 260, 40)),
        ):
            with self.subTest(original_path=original_path):
                info = self.info(original_path)
                self.store.save(
                    FrameAnalysisRecord(
                        filename="video.mp4",
                        filesize_bytes=info.size_bytes,
                        mtime_ns=info.mtime_ns,
                        fingerprint=compute_fingerprint(info.path, info.size_bytes),
                        active_width=1600,
                        active_height=1000,
                        active_x=260,
                        active_y=40,
                        has_black_bars=True,
                        metric_used="VMAF",
                        vmaf_model="vmaf_v0.6.1",
                        tier_scores=(TierScore(tier="720p", ssim=0.9983, vmaf=98.7),),
                        candidate_tier="720p",
                        valid_segments=3,
                        total_segments=3,
                        unmeasurable=False,
                        is_vr_protected=False,
                        measured_at="2026-11-22T00:00:00Z",
                        analysis_version=FRAME_ANALYSIS_VERSION,
                    )
                )
                with mock.patch.object(
                    self.service,
                    "comparable_result",
                    return_value=(original_path, self.output),
                ), mock.patch.object(self.service, "probe", side_effect=self._probe):
                    session = self.controller.build_session(self.source, 0.0)
                self.assertEqual(session.plan.original.path, original_path)
                self.assertEqual(session.active_frame, expected)
                self.assertEqual((session.width, session.height), (expected.width, expected.height))

    def test_service_factory_rebuilds_on_each_session(self) -> None:
        config = ClassifierConfig()
        config.execution.ffmpeg_path = "old-ffmpeg"
        config.execution.ffprobe_path = "old-ffprobe"

        def factory() -> FrameCompareService:
            return build_compare_service(config, self.history)

        controller = FrameCompareController(
            factory(), self.store, history=self.history, service_factory=factory
        )
        self.addCleanup(controller.shutdown)
        with mock.patch.object(
            FrameCompareService, "probe", lambda service, path: self.info(path)
        ):
            controller.build_session(self.source, 0.0)
            self.assertEqual(controller.service.ffmpeg_executable, "old-ffmpeg")
            config.execution.ffmpeg_path = "new-ffmpeg"
            config.execution.ffprobe_path = "new-ffprobe"
            controller.build_session(self.source, 0.0)
        self.assertEqual(controller.service.ffmpeg_executable, "new-ffmpeg")
        self.assertEqual(controller.service.ffprobe_executable, "new-ffprobe")

    def test_extract_pair_delegates_to_the_current_service(self) -> None:
        """비교 뷰가 요청한 추출을 지금 서비스로 넘김"""
        frames = ExtractedFrames(original_bytes=b"a", compared_bytes=b"b")
        with mock.patch.object(self.service, "extract_pair", return_value=frames) as extract:
            result = self.controller.extract_pair(
                FrameSource(key="원본", path=self.source, label="원본"),
                FrameSource(key="result", path=self.output, label="결과"),
                time_sec=1.5,
                frame_width=3840,
                frame_height=2160,
                cancel_event=threading.Event(),
            )
        self.assertIs(result, frames)
        self.assertEqual(extract.call_args.kwargs["time_sec"], 1.5)

    def test_release_decoders_closes_the_service(self) -> None:
        """비교 뷰를 숨길 때 서비스가 연 메모리 디코더를 닫는지 검증"""
        with mock.patch.object(self.service, "close") as close:
            self.controller.release_decoders()
        close.assert_called_once()

    def test_shutdown_closes_the_history_and_clears_the_row_opener(self) -> None:
        """종료 때 저장소, 이력, 표 우클릭 함수를 모두 정리"""
        history = mock.Mock()
        controller = FrameCompareController(self.service, self.store, history=history)
        with mock.patch.object(module, "set_row_compare_opener") as set_opener, mock.patch.object(
            self.store, "close"
        ) as close_store:
            controller.shutdown()
        set_opener.assert_called_with(None)
        close_store.assert_called_once()
        history.close.assert_called_once()



class _Preview:
    """미리 보기 컨트롤러 대역: 비교 진입과 전환, 연결만 기록"""

    def __init__(self) -> None:
        self.opened: list[tuple[str, float, bool, object]] = []
        self.toggled: int = 0
        self.attached: tuple[Callable[[str, float], object], object] | None = None
        self.apply_manual_target: Callable[[VideoEvaluation, str | None], bool] | None = None
        self.shortcuts: Mapping[str, str] = {}

    def open_compare(
        self,
        path: str,
        position_sec: float = 0.0,
        *,
        auto_play: bool = False,
        owner: object = None,
    ) -> None:
        self.opened.append((path, position_sec, auto_play, owner))

    def toggle_compare(self) -> None:
        self.toggled += 1

    def attach_compare(
        self,
        build_session: Callable[[str, float], object],
        extractor: object,
        *,
        apply_manual_target: Callable[[VideoEvaluation, str | None], bool] | None = None,
    ) -> None:
        self.attached = (build_session, extractor)
        self.apply_manual_target = apply_manual_target

    def sync_shortcuts(self, shortcuts: Mapping[str, str]) -> None:
        self.shortcuts = dict(shortcuts)


class RoutingTests(_ControllerCase):
    """진입점을 미리 보기 창의 비교 모드로 넘기는지"""

    def _controller(self, preview: _Preview) -> FrameCompareController:
        controller = FrameCompareController(
            self.service, self.store, preview=cast("PreviewController", preview)
        )
        self.addCleanup(controller.shutdown)
        return controller

    def test_open_path_forwards_to_the_preview_compare_mode(self) -> None:
        preview = _Preview()
        controller = self._controller(preview)
        controller.open_path(self.source, 12.5, auto_play=True)
        self.assertEqual(preview.opened, [(self.source, 12.5, True, None)])

    def test_open_path_forwards_the_requesting_owner_window(self) -> None:
        """진행 창에서 요청한 비교가 그 창을 미리 보기 창의 소유자로 넘기는지 검증"""
        preview = _Preview()
        controller = self._controller(preview)
        owner = mock.Mock()
        controller.open_path(self.source, 1.0, owner=owner)
        self.assertEqual(preview.opened, [(self.source, 1.0, False, owner)])

    def test_open_path_ignores_empty_path_and_missing_preview(self) -> None:
        preview = _Preview()
        self._controller(preview).open_path("")
        self.assertEqual(preview.opened, [])
        controller = FrameCompareController(self.service, self.store)
        self.addCleanup(controller.shutdown)
        controller.open_path(self.source)

    def test_toggle_forwards_to_the_preview_controller(self) -> None:
        preview = _Preview()
        self._controller(preview).toggle()
        self.assertEqual(preview.toggled, 1)
        controller = FrameCompareController(self.service, self.store)
        self.addCleanup(controller.shutdown)
        controller.toggle()


class _ManualTargets:
    """출력 해상도 직접 지정 요청만 기록하는 대역"""

    def __init__(self) -> None:
        self.calls: list[tuple[list[VideoEvaluation], str | None]] = []

    def request(self, evals: list[VideoEvaluation], value: str | None) -> bool:
        self.calls.append((evals, value))
        return True


class _Host:
    """attach에 필요한 메인 창 인터페이스만 흉내 내는 호스트"""

    def __init__(self, report: SummaryReport | None) -> None:
        self.table_view = VideoTableView()
        self.dialogs = _Dialogs()
        self.manual_targets = _ManualTargets()
        self._report: SummaryReport | None = report

    @property
    def current_report(self) -> SummaryReport | None:
        return self._report

    @property
    def classifier(self) -> ClassifierSession | None:
        return None


class _HostWithClassifier(_Host):
    """영상별 크기 조절 방식 지정을 가진 분류 세션을 가진 호스트"""

    def __init__(self, report: SummaryReport | None, algorithms: Mapping[str, str]) -> None:
        super().__init__(report)
        self._classifier: ClassifierSession = cast("ClassifierSession", _ClassifierStub(algorithms))

    @property
    def classifier(self) -> ClassifierSession | None:
        return self._classifier


class _ClassifierStub:
    """영상별 지정만 돌려주는 분류 세션 대역"""

    def __init__(self, algorithms: Mapping[str, str]) -> None:
        self._algorithms: dict[str, str] = dict(algorithms)
        self.config: ClassifierConfig = ClassifierConfig()

    def effective_scale_algorithm(self, filename: str) -> str:
        return self._algorithms.get(filename, self.config.encode.scale_algorithm)


class _Dialogs:
    """단축키 리스너 등록만 흉내 내는 대화상자 조율자"""

    def __init__(self) -> None:
        self.listeners: list[Callable[[Mapping[str, str]], None]] = []

    def register_shortcut_listener(
        self, listener: Callable[[Mapping[str, str]], None]
    ) -> None:
        self.listeners.append(listener)


class AttachTests(GuiTestCase):
    """attach가 행 우클릭과 미리 보기 비교 연결을 컨트롤러에 연결하는지"""

    def test_selected_source_path_reads_the_topmost_selected_row(self) -> None:
        """전후 비교 전환이 표에서 가장 위에 선택된 영상 경로를 읽는지 검증"""
        host = _Host(None)
        self.addCleanup(host.table_view.deleteLater)
        with mock.patch.object(
            host.table_view, "topmost_selected_video_row", return_value=2
        ), mock.patch.object(
            host.table_view, "video_path_at_row", return_value="C:/work/a.mp4"
        ):
            self.assertEqual(
                module.selected_source_path(cast("FrameCompareWindowHost", host)),
                "C:/work/a.mp4",
            )
        with mock.patch.object(host.table_view, "topmost_selected_video_row", return_value=None):
            self.assertIsNone(module.selected_source_path(cast("FrameCompareWindowHost", host)))

    def test_attach_registers_the_row_opener_and_one_shortcut_listener(self) -> None:
        host = _Host(None)
        self.addCleanup(host.table_view.deleteLater)
        preview = _Preview()
        with mock.patch.object(module, "set_row_compare_opener") as set_opener, mock.patch.object(
            module.FrameCompareController, "open_path"
        ) as open_path:
            controller = attach_frame_compare(
                cast("FrameCompareWindowHost", host), cast("PreviewController", preview)
            )
            set_opener.assert_called_once()
            attached = preview.attached
            assert attached is not None
            self.assertEqual(attached[1], controller)
            set_opener.call_args.args[0](make_eval(make_video(filename="clicked.mp4")))
            open_path.assert_not_called()
        self.assertEqual(host.dialogs.listeners, [preview.sync_shortcuts])
        host.dialogs.listeners[0](DEFAULT_SHORTCUTS)
        self.assertEqual(preview.shortcuts, dict(DEFAULT_SHORTCUTS))
        self.addCleanup(controller.shutdown)

    def test_row_opener_resolves_the_clicked_video_under_the_report_root(self) -> None:
        ev = make_eval(make_video(filename="clicked.mp4"))
        host = _Host(make_report([ev], root_dir="C:/work"))
        self.addCleanup(host.table_view.deleteLater)
        with mock.patch.object(module, "set_row_compare_opener") as set_opener, mock.patch.object(
            module.FrameCompareController, "open_path"
        ) as open_path:
            controller = attach_frame_compare(
                cast("FrameCompareWindowHost", host), cast("PreviewController", _Preview())
            )
            set_opener.call_args.args[0](ev)
            open_path.assert_called_once_with(resolve_source_filepath("C:/work", "clicked.mp4"))
        self.addCleanup(controller.shutdown)

    def test_compare_output_apply_routes_to_the_table_manual_target(self) -> None:
        """비교 창의 이 규격으로 지정이 표의 직접 지정 경로로 넘어가는지 검증"""
        ev = make_eval(make_video(filename="clicked.mp4"))
        host = _Host(make_report([ev], root_dir="C:/work"))
        self.addCleanup(host.table_view.deleteLater)
        preview = _Preview()
        controller = attach_frame_compare(
            cast("FrameCompareWindowHost", host), cast("PreviewController", preview)
        )
        self.addCleanup(controller.shutdown)
        apply_target = preview.apply_manual_target
        assert apply_target is not None
        self.assertTrue(apply_target(ev, "1080p"))
        self.assertEqual(host.manual_targets.calls, [([ev], "1080p")])

    def test_attached_controller_resolves_the_per_video_scale_algorithm(self) -> None:
        """영상별 크기 조절 방식 지정이 비교·미리 보기에도 배치와 같은 기준으로 전달되는지 검증"""
        host = _HostWithClassifier(make_report([], root_dir="C:/work"), {"designated.mp4": "lanczos"})
        self.addCleanup(host.table_view.deleteLater)
        controller = attach_frame_compare(
            cast("FrameCompareWindowHost", host), cast("PreviewController", _Preview())
        )
        self.addCleanup(controller.shutdown)
        self.assertEqual(controller._scale_algorithm_for("designated.mp4"), "lanczos")
        self.assertEqual(
            controller._scale_algorithm_for("other.mp4"), ClassifierConfig().encode.scale_algorithm
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)


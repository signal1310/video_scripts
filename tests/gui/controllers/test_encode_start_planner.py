"""인코딩 시작 준비의 시작 항목 상태 계산과 이전 폐기 제외를 직접 검증

- FFmpeg 확인과 인코더 시험은 가짜로 바꿔 실제 FFmpeg에 닿지 않게 하고, 이력은 임시 폴더의 DB를 씀
"""

import json
import os
import tempfile
import unittest
from typing import Any
from unittest import mock

from src.core.config import ClassifierConfig
from src.core.encode.encode_start_state import (
    BATCH_FINISHED_TEXT,
    ENCODE_RUNNING_TEXT,
    NO_TARGET_TEXT,
)
from src.core.encode.encode_state import EncodeState
from src.core.encode.encoder_trial import EncoderTrialCache
from src.core.encode.ffmpeg_capability import FfmpegCapability
from src.core.workspace_paths import resolve_source_filepath
from src.gui.controllers import encode_start_planner as planner_module
from src.gui.controllers.encode_start_planner import EncodeStartPlanner
from src.service.encode.encode_history import EncodeHistory, NewItem
from src.service.encode.encode_job import EncodeSettings
from tests._factories import make_eval, make_video

_CODEC: str = "libx264"
_USABLE = FfmpegCapability(
    "ffmpeg", "ffmpeg version 6.1", (6, 1), encoders=frozenset({_CODEC}), usable=True
)


def _sync_cache(returncode: int = 0) -> EncoderTrialCache:
    """시험을 바로 끝내는 캐시. 백그라운드 스레드를 만들지 않음"""
    return EncoderTrialCache(runner=lambda _command, _timeout: returncode, spawn=lambda task: task())


class EncodeStartPlannerTests(unittest.TestCase):
    """시작 준비 하나의 시작 항목 상태와 대상 선택을 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.db_path = os.path.join(self.root, "video_cache.sqlite3")
        self.config = ClassifierConfig()
        self.config.encode.encode_codec = _CODEC
        self.session = mock.Mock()
        self.session.state.to_classifier_config.return_value = self.config
        self.session.classifier = None
        self.history = EncodeHistory(self.db_path)
        self.addCleanup(self.history.close)
        self.busy = False
        self.planner = EncodeStartPlanner(self.session, lambda: self.busy, self.history, self.db_path)

        patcher = mock.patch.object(planner_module, "probe_ffmpeg_capability", return_value=_USABLE)
        patcher.start()
        self.addCleanup(patcher.stop)
        trial = mock.patch.object(planner_module, "SHARED_ENCODER_TRIAL_CACHE", _sync_cache())
        trial.start()
        self.addCleanup(trial.stop)
        self.report: Any = self._report([make_eval(make_video(filename="a.mp4"))])
        self.planner.set_report_source(lambda: self.report)

    def _report(self, evaluations: list[Any]) -> Any:
        report = mock.Mock()
        report.root_dir = self.root
        report.evaluations = evaluations
        return report

    def test_check_reports_the_no_target_state_before_any_batch(self) -> None:
        """판정 결과가 없으면 대상 없음 사유의 비활성 상태와 0개를 돌려주는지 검증"""
        self.report = None
        state, target_count = self.planner.check(encode_running=False, has_batch=False)
        self.assertFalse(state.enabled)
        self.assertEqual(state.reason, NO_TARGET_TEXT)
        self.assertEqual(target_count, 0)

    def test_check_reports_the_running_encode_as_enabled(self) -> None:
        """인코딩이 실행 중이면 창을 열 수 있게 활성 상태와 진행 안내 사유를 주는지 검증"""
        state, target_count = self.planner.check(encode_running=True, has_batch=False)
        self.assertTrue(state.enabled)
        self.assertEqual(state.reason, ENCODE_RUNNING_TEXT)
        self.assertEqual(target_count, 1)

    def test_check_keeps_the_finished_batch_reachable_without_targets(self) -> None:
        """대상이 없어도 끝난 배치가 있으면 결과 확인 문구로 활성 상태를 주는지 검증"""
        self.report = self._report([])
        state, target_count = self.planner.check(encode_running=False, has_batch=True)
        self.assertTrue(state.enabled)
        self.assertEqual(state.reason, BATCH_FINISHED_TEXT)
        self.assertEqual(target_count, 0)

    def test_check_follows_the_analysis_busy_check(self) -> None:
        """분석 여부 확인 함수가 참이면 분석 사유로 막는지 검증"""
        self.busy = True
        state, _target_count = self.planner.check(encode_running=False, has_batch=False)
        self.assertFalse(state.enabled)
        self.assertFalse(state.pending)

    def test_targets_excludes_a_path_recorded_as_previous_discard(self) -> None:
        """폐기 기록의 원본 크기, 수정 시각, 인코더, 화질이 같은 영상은 대상과 폐기 경로에서 빠지는지 검증"""
        source = resolve_source_filepath(self.root, "a.mp4")
        with open(source, "wb") as handle:
            handle.truncate(2048)
        stat = os.stat(source)
        ev = make_eval(make_video(filename="a.mp4"))
        settings = EncodeSettings.from_config(self.config)
        self.history.create_batch(
            self.root,
            settings.to_json(),
            [
                NewItem(
                    source_path=source,
                    source_size=stat.st_size,
                    source_mtime_ns=stat.st_mtime_ns,
                    plan_json=json.dumps({"quality": ev.applied_cq}),
                    state=EncodeState.DISCARDED,
                )
            ],
        )

        targets = self.planner.targets(self.report)

        self.assertEqual(targets, [])
        self.assertEqual(self.planner.previous_discard_paths(self.report.evaluations, self.root), {source})

    def test_targets_keeps_a_path_when_the_discard_encoder_differs(self) -> None:
        """폐기 기록의 인코더가 지금 설정과 다르면 대상을 유지하는지 검증"""
        source = resolve_source_filepath(self.root, "a.mp4")
        with open(source, "wb") as handle:
            handle.truncate(2048)
        stat = os.stat(source)
        ev = make_eval(make_video(filename="a.mp4"))
        self.history.create_batch(
            self.root,
            json.dumps({"encoder": "libx265"}),
            [
                NewItem(
                    source_path=source,
                    source_size=stat.st_size,
                    source_mtime_ns=stat.st_mtime_ns,
                    plan_json=json.dumps({"quality": ev.applied_cq}),
                    state=EncodeState.DISCARDED,
                )
            ],
        )

        self.assertEqual([item.video.filename for item in self.planner.targets(self.report)], ["a.mp4"])

"""인코딩 실행 서비스 검증: FFmpeg와 ffprobe를 가짜로 바꿔 배치, 사후 검증, 교체 대기, 취소, 일시중지를 확인

- 원본과 결과 파일, 보관 폴더와 기록은 실제 임시 폴더와 SQLite에서 확인
- 실제 FFmpeg는 실행하지 않음(단위 테스트는 합성 입력만 사용)
"""

import dataclasses
import json
import logging
import os
import sqlite3
import struct
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from unittest import mock

from src.core import encoder_specs
from src.core.app_version import APP_VERSION
from src.core.config import (
    CONTAINER_POLICY_MP4,
    NAME_CONFLICT_OVERWRITE,
    RESULT_POLICY_ARCHIVE,
    RESULT_POLICY_REPLACE,
    RESULT_POLICY_SEPARATE,
    ClassifierConfig,
)
from src.core.diagnostics.encode_trace_log import (
    install_encode_trace_log,
    remove_encode_trace_log,
)
from src.core.diagnostics.encode_trace_tokens import (
    TraceTokenRegistry,
    trace_token_of,
)
from src.core.encode.encode_decision import (
    CAUSE_EARLY_STOP,
    CAUSE_NO_DISK_SPACE,
    CAUSE_PLACED,
    CAUSE_QUALITY_TUNED,
    CAUSE_SIZE_EXCEEDS,
    CAUSE_SIZE_OK,
    CAUSE_SOURCE_CONTENT_CHANGED,
    RESULT_DISCARD,
    RESULT_OK,
    RESULT_SKIP,
    STAGE_MAIN_ENCODE,
    STAGE_PLACEMENT,
    STAGE_POST_CHECK,
    STAGE_PRECHECK,
    STAGE_QUALITY_TRIAL,
    STAGE_SIZE_TRIAL,
    decisions_from_json,
)
from src.core.encode.encode_gate import (
    DONE_SURGE_BADGE,
    GatePurpose,
    is_transform_surge_reason,
    surge_done_badge,
)
from src.core.encode.encode_paths import archive_path_of, part_path_of
from src.core.encode.encode_plan import TEN_BIT_H264_DOWNGRADE_REASON
from src.core.encode.encode_process import ProcessOutcome
from src.core.encode.encode_progress import EARLY_STOP_MARGIN, EARLY_STOP_MIN_PROGRESS, LONG_RUN_NOTICE_SEC
from src.core.encode.encode_progress_series import PROGRESS_SERIES_MAX_POINTS, series_from_json
from src.core.encode.encode_state import EncodeState
from src.core.encode.quality_tuning import adjust_saving_quality, format_saving_adjustment
from src.core.evaluation.sample_tuner import (
    DECISION_KEEP_DOWNSCALE,
    DECISION_KEEP_ORIGINAL,
    REASON_CONVERGED,
    QualityProbe,
    TuneResult,
    TuneTarget,
)
from src.core.quality_target import PROTECT_CQ_DELTA_MAX, TUNE_TIME_BUDGET_SEC
from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY, RESOLUTION_TIER_BY_KEY
from src.core.smart_action import SmartAction
from src.core.workspace_paths import normalize_root_key
from src.service.encode import encode_reasons as reasons
from src.service.encode.encode_events import (
    EVENT_LONG_PAUSE,
    PHASE_MAIN,
    PHASE_PRECISE_TUNE,
    PHASE_SAMPLE_PREDICT,
    EncodeEvent,
    TuningPhase,
)
from src.service.encode.encode_history import EncodeHistory, ItemRow
from src.service.encode.encode_item_execution import ItemExecutor, ItemExecutorDeps
from src.service.encode.encode_job import (
    EncodeJob,
    EncodeSettings,
    create_batch,
    job_from_json,
    job_to_json,
    jobs_from_evaluations,
    resolve_workers,
)
from src.service.encode.encode_output_history import EncodeOutputHistory
from src.service.encode.encode_path_claims import ResultPathClaims
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_precise_tune import PreciseQualityTuner, PreciseTuneOutcome
from src.service.encode.encode_reasons import (
    DISCARDED_BY_USER,
    EARLY_STOP_REASON,
    PART_LEFT,
    PART_MISSING_UNVERIFIED,
    REPLACE_FORFEITED,
    SAMPLE_PREDICT_REASON,
    SOURCE_CONTENT_CHANGED,
    TAG_NOT_RECORDED,
)
from src.service.encode.encode_replace_pending import DesignateOutcome
from src.service.encode.encode_result_coordination import ResultActionCoordinator
from src.service.encode.encode_resume import find_unrecorded_parts, prepare_resume
from src.service.encode.encode_service import EncodeRunner
from src.service.encode.encode_trace import TRACE_LOGGER_NAME, TRACE_PREFIX
from src.service.encode.sample_tuner_service import SampleTunerCache, TuneOptions
from tests._factories import make_eval, make_video

SOURCE_BYTES: int = 1000
OUTPUT_BYTES: int = 400
DURATION_SEC: float = 600.0
MTIME_NS: int = 1_600_000_000 * 1_000_000_000
TAG_VALUE: str = "v=1;enc=libx264;q=22.0;at=2026-11-18T00:00:00Z"
# - 실행기 스레드가 끝나기를 기다리는 한도. 부하가 큰 검사에서도 끝나도록 넉넉히 두고, 넘기면 실패로 드러냄
WORKER_SETTLE_TIMEOUT_SEC: float = 30.0


def _layout(*, field_order: str = "progressive", codec: str = "h264") -> dict[str, Any]:
    return {
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": codec,
                "width": 1920,
                "height": 1080,
                "field_order": field_order,
                "disposition": {"attached_pic": 0},
            },
            {"index": 1, "codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": str(DURATION_SEC), "size": str(SOURCE_BYTES)},
    }


class _FakeProbe:
    """원본은 주어진 레이아웃을, 임시 파일은 스트림 수와 표식 여부를 바꿔 가며 돌려주는 가짜 ffprobe"""

    def __init__(
        self,
        *,
        source: dict[str, Any] | None = None,
        output_streams: int = 2,
        output_tagged: bool = True,
        output_duration_sec: float | None = None,
        fail_source: bool = False,
    ) -> None:
        self._source: dict[str, Any] = source if source is not None else _layout()
        self._output_streams: int = output_streams
        self._output_tagged: bool = output_tagged
        self._output_duration_sec: float = DURATION_SEC if output_duration_sec is None else output_duration_sec
        self._fail_source: bool = fail_source

    def __call__(self, path: str, args: tuple[str, ...], cancel: threading.Event) -> dict[str, Any]:
        if path.endswith(".part"):
            streams = [{"index": i, "codec_type": "video" if i == 0 else "audio"} for i in range(self._output_streams)]
            tags = {"VIDEO_SCRIPTS_ENCODE": TAG_VALUE, "KEYWORDS": "re_encoded"} if self._output_tagged else {}
            return {"streams": streams, "format": {"duration": str(self._output_duration_sec), "tags": tags}}
        if self._fail_source:
            raise OSError("가짜 ffprobe 실패")
        return self._source


class _BarrierProbe:
    """원본 probe를 장벽에서 기다린 뒤 주어진 가짜 probe를 호출해, 여러 항목이 같은 시점에 결과 경로를 잡게 함"""

    def __init__(self, barrier: threading.Barrier, inner: _FakeProbe) -> None:
        self._barrier: threading.Barrier = barrier
        self._inner: _FakeProbe = inner

    def __call__(self, path: str, args: tuple[str, ...], cancel: threading.Event) -> dict[str, Any]:
        if not path.endswith(".part"):
            self._barrier.wait(timeout=10.0)
        return self._inner(path, args, cancel)


class _FakeEncoder:
    """FFmpeg 대신 마지막 인자(임시 파일)에 결과를 쓰고, 종료 코드와 취소, 일시중지를 흉내 내는 가짜"""

    def __init__(
        self,
        *,
        output_bytes: int = OUTPUT_BYTES,
        sample_bytes: int = 0,
        segment_size: int | Callable[[Sequence[str]], int] | None = None,
        returncode: Any = None,
        block: threading.Event | None = None,
        before_finish: Callable[[], None] | None = None,
        gates: Mapping[str, threading.Event] | None = None,
    ) -> None:
        self.calls: list[list[str]] = []
        self._before_finish: Callable[[], None] | None = before_finish
        self.started: threading.Event = threading.Event()
        self.launched: threading.Semaphore = threading.Semaphore(0)
        self.paused: int = 0
        self.resumed: int = 0
        self.priorities: list[str] = []
        self._output_bytes: int = output_bytes
        if segment_size is None:
            segment_size = sample_bytes
        self._segment_size: Callable[[Sequence[str]], int] = (
            segment_size if callable(segment_size) else (lambda _args: segment_size)
        )
        self._returncode: Any = returncode if returncode is not None else (lambda _args: 0)
        self._block: threading.Event | None = block
        self._gates: dict[str, threading.Event] = dict(gates or {})

    @property
    def main_calls(self) -> list[list[str]]:
        """샘플 구간 인코딩을 뺀 본 인코딩 호출 목록"""
        return [call for call in self.calls if not os.path.basename(call[-1]).startswith("seg_")]

    def block_for(self, args: Sequence[str]) -> threading.Event | None:
        """임시 파일 이름에 맞는 차단 이벤트를 돌려주고, 없으면 공용 차단 이벤트를 돌려줌"""
        return self._gates.get(os.path.basename(args[-1]), self._block)

    @property
    def suspend_depth(self) -> int:
        """멈춘 횟수에서 재개 횟수를 뺀 값. Windows의 멈춤은 쌓이므로 0이어야 실행 중"""
        return self.paused - self.resumed

    def factory(self, args: Sequence[str], on_line: Any) -> "_FakeProcess":
        return _FakeProcess(self, list(args))


class _FakeProcess:
    def __init__(self, owner: _FakeEncoder, args: list[str]) -> None:
        self._owner: _FakeEncoder = owner
        self._args: list[str] = args
        self._block: threading.Event | None = owner.block_for(args)
        self._cancelled: bool = False

    def start(self) -> None:
        self._owner.calls.append(self._args)
        part = self._args[-1]
        if os.path.basename(part).startswith("seg_"):
            with open(part, "wb") as handle:
                handle.write(b"r" * int(self._owner._segment_size(self._args)))
            self._owner.started.set()
            self._owner.launched.release()
            return
        with open(part, "wb") as handle:
            if part.endswith((".mp4.part", ".mov.part")):
                ftyp = struct.pack(">I4s", 12, b"ftyp") + b"isom"
                moov = struct.pack(">I4s", 8, b"moov")
                mdat_payload = max(0, self._owner._output_bytes - len(ftyp) - len(moov) - 8)
                mdat = struct.pack(">I4s", 8 + mdat_payload, b"mdat") + (b"r" * mdat_payload)
                handle.write(ftyp + mdat + moov)
            else:
                handle.write(b"r" * self._owner._output_bytes)
        self._owner.started.set()
        self._owner.launched.release()

    def pause(self) -> None:
        self._owner.paused += 1

    def resume(self) -> None:
        self._owner.resumed += 1

    def set_priority(self, name: str) -> None:
        self._owner.priorities.append(name)

    def cancel(self) -> None:
        self._cancelled = True
        if self._block is not None:
            self._block.set()

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        if self._block is not None:
            self._block.wait()
        if self._owner._before_finish is not None:
            self._owner._before_finish()
        if self._cancelled:
            return ProcessOutcome(returncode=None, cancelled=True, stderr_tail=("killed",))
        returncode = int(self._owner._returncode(self._args))
        return ProcessOutcome(
            returncode=returncode,
            cancelled=False,
            stderr_tail=() if returncode == 0 else ("ffmpeg error",),
        )


class _SkipWatchExecutor(ItemExecutor):
    """대기 영상 하나를 처리 시도한 순간을 알리는 항목 실행기"""

    def __init__(self, deps: ItemExecutorDeps, *, watched: str, skipped: threading.Event) -> None:
        super().__init__(deps)
        self._watched: str = watched
        self._skipped: threading.Event = skipped

    def process(self, batch_id: int, row: ItemRow, job: EncodeJob) -> bool:
        result = super().process(batch_id, row, job)
        if row.source_path == self._watched:
            self._skipped.set()
        return result


class _SkipWatchRunner(EncodeRunner):
    """대기 영상 하나를 처리 시도한 순간을 알리는 실행기. 현재 영상 후 중지로 건너뛰었는지는 결과 상태로 확인"""

    def __init__(self, *args: Any, watched: str, skipped: threading.Event, **kwargs: Any) -> None:
        super().__init__(
            *args,
            item_executor_factory=lambda deps: _SkipWatchExecutor(deps, watched=watched, skipped=skipped),
            **kwargs,
        )


class _TrackingCoordinator(ResultActionCoordinator):
    """배치 마무리와 사용자 동작 대기 지점을 이벤트로 알려 주는 조정자"""

    def __init__(self) -> None:
        super().__init__()
        self.stopped_accepting: threading.Event = threading.Event()
        self.waiting_user_actions: threading.Event = threading.Event()
        self.waiting_row_action: dict[str, threading.Event] = {}

    def stop_accepting_user_actions(self) -> None:
        super().stop_accepting_user_actions()
        self.stopped_accepting.set()

    def wait_for_user_actions(self) -> None:
        self.waiting_user_actions.set()
        super().wait_for_user_actions()

    def wait_for_user_action(self, batch_id: int, source_path: str | None) -> None:
        if source_path is not None:
            self.waiting_row_action.setdefault(source_path, threading.Event()).set()
        super().wait_for_user_action(batch_id, source_path)


class _ServiceCase(unittest.TestCase):
    """임시 작업 폴더, 기록 DB, 설정 사본과 실행기 생성 도우미"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root: str = os.path.join(self._tmp.name, "work")
        os.makedirs(self.root)
        self.history: EncodeHistory = EncodeHistory(os.path.join(self._tmp.name, "video_cache.sqlite3"), sleep=lambda _s: None)
        self.events: list[EncodeEvent] = []

    def tearDown(self) -> None:
        self.history.close()
        self._tmp.cleanup()

    def _source(self, name: str = "clip.mp4", *, folder: str = "", size: int = SOURCE_BYTES) -> str:
        directory = os.path.join(self.root, folder) if folder else self.root
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, name)
        with open(path, "wb") as handle:
            handle.write(b"s" * size)
        os.utime(path, ns=(MTIME_NS, MTIME_NS))
        return path

    def _job(self, path: str) -> EncodeJob:
        stat = os.stat(path)
        return EncodeJob(
            filename=os.path.relpath(path, self.root).replace(os.sep, "/"),
            root_dir=self.root,
            source_path=path,
            source_size=stat.st_size,
            source_mtime_ns=stat.st_mtime_ns,
            source_duration_sec=DURATION_SEC,
            source_ext=os.path.splitext(path)[1].lstrip(".").lower(),
            fps=30.0,
            quality=22.0,
            purpose=GatePurpose.SAVING,
            output_size=None,
            scale_filter=None,
            maxrate_kbps=None,
        )

    def _settings(
        self,
        *,
        result_policy: str = RESULT_POLICY_ARCHIVE,
        name_conflict: str = "skip",
        concurrent_jobs: int = 1,
        container_policy: str = "keep",
        keep_encode_designation_separate: bool = False,
    ) -> EncodeSettings:
        return EncodeSettings(
            encoder="libx264",
            container_policy=container_policy,
            result_policy=result_policy,
            archive_dirname="_원본보관",
            output_dirname="_인코딩결과",
            name_conflict=name_conflict,
            process_priority="normal",
            ffmpeg_path="",
            ffprobe_path="",
            concurrent_jobs=concurrent_jobs,
            prevent_sleep=False,
            after_complete="none",
            keep_encode_designation_separate=keep_encode_designation_separate,
        )

    def _runner(
        self,
        settings: EncodeSettings,
        *,
        probe: _FakeProbe | None = None,
        encoder: _FakeEncoder | None = None,
        clock: Any = None,
        tuner: Any = None,
        store: Any = None,
        claims: ResultPathClaims | None = None,
        coordination: ResultActionCoordinator | None = None,
    ) -> EncodeRunner:
        runner = EncodeRunner(
            self.history,
            settings,
            probe=probe if probe is not None else _FakeProbe(),
            process_factory=(encoder if encoder is not None else _FakeEncoder()).factory,
            on_event=self.events.append,
            store=store,
            cpu_count=1,
            clock=clock if clock is not None else time.monotonic,
            claims=claims,
            coordination=coordination,
        )
        if tuner is not None:
            runner.set_precise_tuner(tuner)
        self.addCleanup(runner.close_output_history)
        return runner

    def _run_one(
        self,
        path: str,
        settings: EncodeSettings,
        *,
        probe: _FakeProbe | None = None,
        encoder: _FakeEncoder | None = None,
        tuner: Any = None,
    ) -> ItemRow:
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        self._runner(settings, probe=probe, encoder=encoder, tuner=tuner).run(batch_id)
        return self.history.list_items(batch_id)[0]

    def start_runner_thread(self, runner: EncodeRunner, batch_id: int) -> threading.Thread:
        """실행기를 별도 스레드에서 돌려 돌려줌. 끝나기를 기다릴 때는 join_runner_thread를 씀"""
        worker = threading.Thread(target=runner.run, args=(batch_id,))
        worker.start()
        return worker

    def join_runner_thread(self, worker: threading.Thread) -> None:
        """실행 스레드가 넉넉한 한도 안에 끝났는지 확인

        - 예전처럼 짧은 한도로 join만 하고 넘어가면, 느린 환경에서 스레드가 아직 기록을 쓰는 중에
          단언이 도는 경쟁이 생김. 끝나지 않았으면 상태 단언 대신 이 자리에서 분명히 실패시킴
        """
        worker.join(timeout=WORKER_SETTLE_TIMEOUT_SEC)
        self.assertFalse(
            worker.is_alive(),
            f"실행기 스레드가 {WORKER_SETTLE_TIMEOUT_SEC:.0f}초 안에 끝나지 않았습니다",
        )


class TestPlacementPolicies(_ServiceCase):
    """결과 배치 세 가지 정책과 원본 무변경 조건"""

    def test_archive_policy_moves_original_and_places_result_with_source_mtime(self) -> None:
        path = self._source()
        item = self._run_one(path, self._settings(result_policy=RESULT_POLICY_ARCHIVE))
        archived = os.path.join(self.root, "_원본보관", "clip.mp4")
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(os.path.getsize(archived), SOURCE_BYTES)
        placed_size = os.path.getsize(path)
        self.assertGreaterEqual(placed_size, OUTPUT_BYTES)
        self.assertLess(placed_size, SOURCE_BYTES)
        self.assertEqual(os.stat(path).st_mtime_ns, MTIME_NS)
        self.assertIsNone(item.part_path)
        self.assertEqual(item.output_size, placed_size)
        self.assertFalse(os.path.exists(path + ".part"))

    def test_separate_output_keeps_relative_folders_and_leaves_original_alone(self) -> None:
        path = self._source(folder="sub")
        item = self._run_one(path, self._settings(result_policy=RESULT_POLICY_SEPARATE))
        output = os.path.join(self.root, "_인코딩결과", "sub", "clip.mp4")
        self.assertIs(item.state, EncodeState.DONE)
        self.assertGreaterEqual(os.path.getsize(output), OUTPUT_BYTES)
        self.assertLess(os.path.getsize(output), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        self.assertFalse(os.path.exists(os.path.join(self.root, "_원본보관")))

    def test_separate_output_skips_when_same_name_exists(self) -> None:
        path = self._source()
        os.makedirs(os.path.join(self.root, "_인코딩결과"))
        existing = os.path.join(self.root, "_인코딩결과", "clip.mp4")
        with open(existing, "wb") as handle:
            handle.write(b"x")
        item = self._run_one(path, self._settings(result_policy=RESULT_POLICY_SEPARATE, name_conflict="skip"))
        self.assertIs(item.state, EncodeState.SKIPPED)
        self.assertEqual(item.reason, "같은 이름의 파일이 있음")
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

    def test_number_policy_places_result_with_free_number(self) -> None:
        path = self._source()
        os.makedirs(os.path.join(self.root, "_인코딩결과"))
        with open(os.path.join(self.root, "_인코딩결과", "clip.mp4"), "wb") as handle:
            handle.write(b"x")
        item = self._run_one(path, self._settings(result_policy=RESULT_POLICY_SEPARATE, name_conflict="number"))
        self.assertIs(item.state, EncodeState.DONE)
        self.assertTrue(os.path.exists(os.path.join(self.root, "_인코딩결과", "clip (1).mp4")))

    def test_archive_name_conflict_fails_without_touching_original(self) -> None:
        path = self._source()
        os.makedirs(os.path.join(self.root, "_원본보관"))
        with open(os.path.join(self.root, "_원본보관", "clip.mp4"), "wb") as handle:
            handle.write(b"old")
        item = self._run_one(path, self._settings(result_policy=RESULT_POLICY_ARCHIVE))
        self.assertIs(item.state, EncodeState.FAILED)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

    def test_overwrite_replaces_existing_result_after_the_gate_passes(self) -> None:
        """별도 폴더 + 덮어쓰기는 사후 검증을 통과한 결과로 기존 결과 파일을 교체함"""
        path = self._source()
        os.makedirs(os.path.join(self.root, "_인코딩결과"))
        existing = os.path.join(self.root, "_인코딩결과", "clip.mp4")
        with open(existing, "wb") as handle:
            handle.write(b"x")
        item = self._run_one(
            path, self._settings(result_policy=RESULT_POLICY_SEPARATE, name_conflict=NAME_CONFLICT_OVERWRITE)
        )
        self.assertIs(item.state, EncodeState.DONE)
        self.assertGreaterEqual(os.path.getsize(existing), OUTPUT_BYTES)
        self.assertLess(os.path.getsize(existing), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        self.assertFalse(os.path.exists(existing + ".part"))
        self.assertEqual(item.output_path, existing)

    def test_overwrite_keeps_existing_result_when_the_gate_discards(self) -> None:
        """사후 검증이 결과를 폐기하면 기존 결과 파일과 원본을 그대로 둠"""
        path = self._source()
        os.makedirs(os.path.join(self.root, "_인코딩결과"))
        existing = os.path.join(self.root, "_인코딩결과", "clip.mp4")
        with open(existing, "wb") as handle:
            handle.write(b"old")
        item = self._run_one(
            path,
            self._settings(result_policy=RESULT_POLICY_SEPARATE, name_conflict=NAME_CONFLICT_OVERWRITE),
            encoder=_FakeEncoder(output_bytes=SOURCE_BYTES * 2),
        )
        self.assertIs(item.state, EncodeState.DISCARDED)
        self.assertEqual(os.path.getsize(existing), 3)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        self.assertFalse(os.path.exists(existing + ".part"))

    def test_batch_folder_holds_results_of_different_applied_quality(self) -> None:
        """한 배치의 영상별 적용 품질값이 달라도 미리 정한 배치 폴더 하나에 결과를 모음"""
        first = self._source("a.avi")
        second = self._source("b.mkv")
        settings = dataclasses.replace(
            self._settings(result_policy=RESULT_POLICY_SEPARATE, container_policy="mp4"),
            batch_dirname="2026-12-11_1430_h264_crf22",
        )
        jobs = [
            dataclasses.replace(self._job(first), quality=22.0),
            dataclasses.replace(self._job(second), quality=23.7),
        ]
        batch_id = create_batch(self.history, settings, self.root, jobs)
        self._runner(settings).run(batch_id)
        rows = {row.source_path: row for row in self.history.list_items(batch_id)}
        self.assertEqual(
            {rows[first].output_path, rows[second].output_path},
            {
                os.path.join(self.root, "_인코딩결과", "2026-12-11_1430_h264_crf22", "a.mp4"),
                os.path.join(self.root, "_인코딩결과", "2026-12-11_1430_h264_crf22", "b.mp4"),
            },
        )
        for row in rows.values():
            self.assertIs(row.state, EncodeState.DONE)

    def test_skip_policy_skips_a_second_result_with_the_same_name_in_the_batch_folder(self) -> None:
        """배치 하위 폴더를 켜고 건너뜀을 고르면 폴더 안의 같은 이름 두 번째 결과는 건너뜀"""
        path = self._source()
        folder = os.path.join(self.root, "_인코딩결과", "2026-12-11_1430_h264_crf22")
        os.makedirs(folder)
        with open(os.path.join(folder, "clip.mp4"), "wb") as handle:
            handle.write(b"old")
        settings = dataclasses.replace(
            self._settings(result_policy=RESULT_POLICY_SEPARATE, name_conflict="skip"),
            batch_dirname="2026-12-11_1430_h264_crf22",
        )
        item = self._run_one(path, settings)
        self.assertIs(item.state, EncodeState.SKIPPED)
        self.assertEqual(os.path.getsize(os.path.join(folder, "clip.mp4")), 3)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

    def test_replace_policy_ignores_the_batch_folder_name(self) -> None:
        """원본 교체에서는 배치 하위 폴더 이름이 있어도 하위 폴더를 만들지 않음"""
        path = self._source("clip.avi")
        settings = dataclasses.replace(
            self._settings(result_policy=RESULT_POLICY_REPLACE, container_policy="mp4"),
            batch_dirname="2026-12-11_1430_h264_crf22",
        )
        item = self._run_one(path, settings)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(item.output_path, os.path.join(self.root, "clip.mp4"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "_인코딩결과")))

    def test_resumed_batch_keeps_the_stored_folder(self) -> None:
        """이어서 인코딩은 기록에 저장된 배치 폴더 이름을 그대로 씀(시각, 설정이 바뀌어도 같음)"""
        path = self._source()
        saved = dataclasses.replace(
            self._settings(result_policy=RESULT_POLICY_SEPARATE),
            batch_dirname="2026-12-11_1430_h264_crf22",
        )
        batch_id = create_batch(self.history, saved, self.root, [self._job(path)])
        resumed = EncodeSettings.from_json(saved.to_json())
        self._runner(resumed).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(
            item.output_path,
            os.path.join(self.root, "_인코딩결과", "2026-12-11_1430_h264_crf22", "clip.mp4"),
        )

    def test_legacy_batch_settings_save_directly_under_the_output_folder(self) -> None:
        """배치 폴더 키가 없던 기록(설정별 하위 폴더 포함)은 출력 폴더 바로 아래에 결과를 둠"""
        for name_conflict in ("skip", "settings_subdir"):
            with self.subTest(name_conflict=name_conflict):
                path = self._source(f"{name_conflict}.mp4")
                payload = json.loads(
                    self._settings(result_policy=RESULT_POLICY_SEPARATE, name_conflict=name_conflict).to_json()
                )
                payload.pop("batch_dirname", None)
                settings = EncodeSettings.from_json(json.dumps(payload))
                batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
                self._runner(settings).run(batch_id)
                item = self.history.list_items(batch_id)[0]
                self.assertIs(item.state, EncodeState.DONE)
                self.assertEqual(
                    item.output_path,
                    os.path.join(self.root, "_인코딩결과", f"{name_conflict}.mp4"),
                )

    def test_archive_policy_with_overwrite_value_still_fails_on_archive_conflict(self) -> None:
        """원본 보관 후 교체에서 덮어쓰기 값을 골라도 원본 보관 폴더는 덮어쓰지 않음"""
        path = self._source()
        os.makedirs(os.path.join(self.root, "_원본보관"))
        archived = os.path.join(self.root, "_원본보관", "clip.mp4")
        with open(archived, "wb") as handle:
            handle.write(b"old")
        item = self._run_one(
            path,
            self._settings(result_policy=RESULT_POLICY_ARCHIVE, name_conflict=NAME_CONFLICT_OVERWRITE),
        )
        self.assertIs(item.state, EncodeState.FAILED)
        self.assertEqual(os.path.getsize(archived), 3)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

    def test_overwrite_keeps_same_batch_results_at_distinct_paths(self) -> None:
        """같은 배치의 두 원본이 한 결과 이름으로 가면 덮어쓰기 대신 번호를 붙여 둘 다 남김"""
        first = self._source("a.avi")
        second = self._source("a.mkv")
        settings = self._settings(
            result_policy=RESULT_POLICY_SEPARATE, name_conflict=NAME_CONFLICT_OVERWRITE, container_policy="mp4"
        )
        batch_id = create_batch(self.history, settings, self.root, [self._job(first), self._job(second)])
        self._runner(settings).run(batch_id)
        rows = {row.source_path: row for row in self.history.list_items(batch_id)}
        outputs = {rows[first].output_path, rows[second].output_path}
        self.assertEqual(
            outputs,
            {
                os.path.join(self.root, "_인코딩결과", "a.mp4"),
                os.path.join(self.root, "_인코딩결과", "a (1).mp4"),
            },
        )
        for row in rows.values():
            self.assertIs(row.state, EncodeState.DONE)
            self.assertIsNotNone(row.output_path)
            assert row.output_path is not None
            self.assertGreaterEqual(os.path.getsize(row.output_path), OUTPUT_BYTES)
            self.assertLess(os.path.getsize(row.output_path), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(first), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(second), SOURCE_BYTES)


class TestPostGate(_ServiceCase):
    """사후 검증 실패는 원본을 건드리지 않고 임시 파일을 지움"""

    def test_larger_result_is_discarded_and_original_kept(self) -> None:
        path = self._source()
        item = self._run_one(path, self._settings(), encoder=_FakeEncoder(output_bytes=SOURCE_BYTES))
        self.assertIs(item.state, EncodeState.DISCARDED)
        self.assertEqual(item.reason, "결과가 원본보다 큼")
        self.assertIsNotNone(item.output_size)
        self.assertGreater(item.output_size or 0, SOURCE_BYTES)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        self.assertFalse(os.path.exists(os.path.join(self.root, "_원본보관")))
        self.assertFalse(os.path.exists(path + ".part"))

    def test_keyframe_fix_result_larger_than_source_is_placed_not_discarded(self) -> None:
        """키프레임 교정 목적은 결과가 원본보다 커도 크기로 폐기하지 않고 배치함"""
        path = self._source()
        job = dataclasses.replace(self._job(path), purpose=GatePurpose.KEYFRAME_FIX)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, encoder=_FakeEncoder(output_bytes=SOURCE_BYTES)).run(batch_id)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)

    def test_missing_tag_fails_and_keeps_original(self) -> None:
        path = self._source("clip.mkv")
        item = self._run_one(path, self._settings(), probe=_FakeProbe(output_tagged=False))
        self.assertIs(item.state, EncodeState.FAILED)
        self.assertEqual(item.reason, "인코딩 태그 누락")
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        self.assertFalse(os.path.exists(path + ".part"))

    def test_stream_count_mismatch_is_integrity_failure(self) -> None:
        path = self._source()
        item = self._run_one(path, self._settings(), probe=_FakeProbe(output_streams=1))
        self.assertIs(item.state, EncodeState.FAILED)
        self.assertEqual(item.reason, "결과 파일 손상 검사 실패")
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

    def test_encoder_failure_keeps_original_and_records_stderr(self) -> None:
        path = self._source()
        encoder = _FakeEncoder(returncode=lambda _args: 1)
        item = self._run_one(path, self._settings(), encoder=encoder)
        self.assertIs(item.state, EncodeState.FAILED)
        self.assertEqual(item.reason, "인코딩 실패(종료 코드 1)")
        self.assertEqual(item.stderr_tail, "ffmpeg error")
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)


class TestPreflightAndFallback(_ServiceCase):
    """사전 검사: 인터레이스, 공간 부족, 원본 변경. 하드웨어 디코딩 실패는 CPU로 한 번 재시도"""

    def test_interlaced_source_is_skipped_without_encoding(self) -> None:
        path = self._source()
        encoder = _FakeEncoder()
        item = self._run_one(path, self._settings(), probe=_FakeProbe(source=_layout(field_order="tt")), encoder=encoder)
        self.assertIs(item.state, EncodeState.SKIPPED)
        self.assertEqual(item.reason, "인터레이스 원본")
        self.assertEqual(encoder.calls, [])

    def test_low_disk_space_is_skipped(self) -> None:
        path = self._source()
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=0)):
            item = self._run_one(path, self._settings())
        self.assertIs(item.state, EncodeState.SKIPPED)
        self.assertEqual(item.reason, "공간 부족")

    def test_changed_source_is_skipped(self) -> None:
        path = self._source()
        job = self._job(path)
        with open(path, "wb") as handle:
            handle.write(b"changed-content" * 3)
        batch_id = create_batch(self.history, self._settings(), self.root, [job])
        self._runner(self._settings()).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.SKIPPED)
        self.assertEqual(item.reason, "원본 변경 또는 없음")

    def test_hardware_decode_failure_retries_once_on_cpu(self) -> None:
        path = self._source()
        encoder = _FakeEncoder(returncode=lambda args: 1 if "-hwaccel" in args else 0)
        item = self._run_one(path, self._settings(), probe=_FakeProbe(source=_layout(codec="hevc")), encoder=encoder)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertTrue(item.decode_retry)
        self.assertEqual(len(encoder.main_calls), 2)
        self.assertIn("-hwaccel", encoder.main_calls[0])
        self.assertNotIn("-hwaccel", encoder.main_calls[1])

    def test_free_space_boundary_is_one_point_one_times_source(self) -> None:
        """여유 공간이 원본 크기의 1.1배보다 작으면 건너뛰고, 넘으면 진행"""
        path = self._source()
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=1099)):
            short = self._run_one(path, self._settings())
        self.assertIs(short.state, EncodeState.SKIPPED)
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=1101)):
            enough = self._run_one(path, self._settings())
        self.assertIs(enough.state, EncodeState.DONE)

    def test_replace_retry_keeps_hardware_decode_flag(self) -> None:
        """교체 대기 재시도는 실행 중 기록된 CPU 디코딩 재시도 표식과 로그를 지우지 않음"""
        path = self._source()
        real_replace = os.rename
        failures: list[int] = []

        def flaky_replace(src: str, dst: str) -> None:
            if len(failures) < 2 and src == path:
                failures.append(1)
                raise PermissionError("공유 위반")
            real_replace(src, dst)

        encoder = _FakeEncoder(returncode=lambda args: 1 if "-hwaccel" in args else 0)
        with mock.patch("src.service.encode.encode_placement.os.rename", side_effect=flaky_replace):
            batch_id = create_batch(self.history, self._settings(), self.root, [self._job(path)])
            self._runner(self._settings(), probe=_FakeProbe(source=_layout(codec="hevc")), encoder=encoder).run(batch_id)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.REPLACE_PENDING)

        self._runner(self._settings()).retry_replace_pending(batch_id)
        retried = self.history.list_items(batch_id)[0]
        self.assertIs(retried.state, EncodeState.DONE)
        self.assertTrue(retried.decode_retry)

    def test_probe_failure_is_recorded_as_failed(self) -> None:
        path = self._source()
        item = self._run_one(path, self._settings(), probe=_FakeProbe(fail_source=True))
        self.assertIs(item.state, EncodeState.FAILED)
        self.assertTrue(item.reason.startswith("처리 중 오류"))
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)


class TestCancelStopAndReplace(_ServiceCase):
    """즉시 중지, 현재 영상 후 중지, 교체 대기 재시도"""

    def test_cancel_all_returns_item_to_pending_and_removes_part(self) -> None:
        path = self._source()
        block = threading.Event()
        encoder = _FakeEncoder(block=block)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = self._runner(settings, encoder=encoder)
        worker = self.start_runner_thread(runner, batch_id)
        self.assertTrue(encoder.started.wait(timeout=10.0))
        runner.cancel_all()
        self.join_runner_thread(worker)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.PENDING)
        self.assertFalse(os.path.exists(path + ".part"))
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

    def test_stop_after_current_leaves_next_items_pending_and_batch_open(self) -> None:
        first = self._source("a.mp4")
        second = self._source("b.mp4")
        block = threading.Event()
        encoder = _FakeEncoder(block=block)
        settings = self._settings(concurrent_jobs=1)
        batch_id = create_batch(self.history, settings, self.root, [self._job(first), self._job(second)])
        runner = self._runner(settings, encoder=encoder)
        worker = self.start_runner_thread(runner, batch_id)
        self.assertTrue(encoder.started.wait(timeout=10.0))
        runner.request_stop_after_current()
        block.set()
        self.join_runner_thread(worker)
        states = {i.source_path: i.state for i in self.history.list_items(batch_id)}
        self.assertIs(states[first], EncodeState.DONE)
        self.assertIs(states[second], EncodeState.PENDING)
        self.assertEqual([b.batch_id for b in self.history.list_open_batches()], [batch_id])

    def test_replace_wait_keeps_result_and_retries_later(self) -> None:
        path = self._source()
        real_replace = os.rename
        failures: list[int] = []

        def flaky_replace(src: str, dst: str) -> None:
            # - 실행 중 시도와 실행 끝의 자동 재시도, 두 번 모두 실패하도록 해 교체 대기 상태가 남게 함
            if len(failures) < 2 and src == path:
                failures.append(1)
                raise PermissionError("공유 위반")
            real_replace(src, dst)

        with mock.patch("src.service.encode.encode_placement.os.rename", side_effect=flaky_replace):
            batch_id = create_batch(self.history, self._settings(), self.root, [self._job(path)])
            self._runner(self._settings()).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        self.assertTrue(os.path.exists(item.part_path or ""))
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

        self._runner(self._settings()).retry_replace_pending(batch_id)
        retried = self.history.list_items(batch_id)[0]
        self.assertIs(retried.state, EncodeState.DONE)
        self.assertGreaterEqual(os.path.getsize(path), OUTPUT_BYTES)
        self.assertLess(os.path.getsize(path), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(os.path.join(self.root, "_원본보관", "clip.mp4")), SOURCE_BYTES)

    def test_retry_finishes_source_removal_after_the_part_was_placed(self) -> None:
        """결과를 옮긴 뒤 원본 삭제만 실패한 항목은 재시도에서 원본을 지우고 완료됨"""
        path = self._source("clip.avi")
        final = os.path.join(self.root, "clip.mp4")
        settings = self._settings(result_policy=RESULT_POLICY_REPLACE, container_policy="mp4")
        real_remove = os.remove
        allowed: list[bool] = []

        def gated_remove(target: str) -> None:
            # - 첫 실행의 배치와 자동 재시도는 실패시켜 교체 대기를 남기고, 사용자 재시도 뒤에만 지움
            if target == path and not allowed:
                raise PermissionError("공유 위반")
            real_remove(target)

        with mock.patch("src.service.encode.encode_placement.os.remove", side_effect=gated_remove):
            batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
            self._runner(settings).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        self.assertFalse(os.path.exists(item.part_path or ""))
        self.assertTrue(os.path.exists(path))
        self.assertEqual(item.output_size, os.path.getsize(final))

        allowed.append(True)
        self._runner(settings).retry_replace_pending(batch_id)
        done = self.history.list_items(batch_id)[0]
        self.assertIs(done.state, EncodeState.DONE)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(os.path.getsize(final), done.output_size)

    def test_retry_with_deleted_part_keeps_replace_pending_and_source(self) -> None:
        """임시 파일이 사라진 교체 대기 항목은 수동, 자동 재시도 모두 완료되지 않고 원본을 지킴"""
        from src.core.encode.encode_fingerprint import compute_encode_fingerprint
        from src.service.encode.encode_output_history import EncodeOutputHistory

        path = self._source()
        real_rename = os.rename
        failures: list[int] = []

        def flaky_rename(src: str, dst: str) -> None:
            # - 실행 중 시도와 실행 끝의 자동 재시도, 두 번 모두 실패시켜 교체 대기 상태를 남김
            if len(failures) < 2 and src == path:
                failures.append(1)
                raise PermissionError("공유 위반")
            real_rename(src, dst)

        with mock.patch("src.service.encode.encode_placement.os.rename", side_effect=flaky_rename):
            batch_id = create_batch(self.history, self._settings(), self.root, [self._job(path)])
            runner = self._runner(self._settings())
            runner.run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        os.remove(item.part_path or "")

        runner.retry_replace_pending(batch_id)
        manual = self.history.list_items(batch_id)[0]
        self.assertIs(manual.state, EncodeState.REPLACE_PENDING)
        self.assertIn(PART_MISSING_UNVERIFIED, manual.reason)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

        runner.retry_replace_pending(batch_id, automatic=True)
        automatic = self.history.list_items(batch_id)[0]
        self.assertIs(automatic.state, EncodeState.REPLACE_PENDING)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

        out_hist = EncodeOutputHistory(os.path.join(self._tmp.name, "video_cache.sqlite3"), sleep=lambda _s: None)
        try:
            fp = compute_encode_fingerprint(path)
            self.assertEqual(out_hist.match_fingerprints({path: fp.size}), set())
        finally:
            out_hist.close()

    def test_forfeit_turns_replace_pending_into_failed_and_keeps_both_files(self) -> None:
        """교체 포기는 실패로 바꾸고 원본과 결과 임시 파일을 모두 남김. 교체 대기가 아니면 바꾸지 않음"""
        path = self._source()
        real_replace = os.rename

        def always_fail(src: str, dst: str) -> None:
            if src == path:
                raise PermissionError("공유 위반")
            real_replace(src, dst)

        with mock.patch("src.service.encode.encode_placement.os.rename", side_effect=always_fail):
            batch_id = create_batch(self.history, self._settings(), self.root, [self._job(path)])
            runner = self._runner(self._settings())
            runner.run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)

        self.assertTrue(runner.forfeit_replace_pending(batch_id, path))
        forfeited = self.history.list_items(batch_id)[0]
        self.assertIs(forfeited.state, EncodeState.FAILED)
        self.assertEqual(forfeited.reason, REPLACE_FORFEITED)
        self.assertTrue(os.path.exists(forfeited.part_path or ""))
        self.assertTrue(os.path.exists(path))
        self.assertFalse(runner.forfeit_replace_pending(batch_id, path))

    def test_retry_for_one_source_leaves_the_other_replace_pending_item(self) -> None:
        """결과 목록의 행 재시도는 그 원본 항목만 다시 배치하고, 나머지 교체 대기는 그대로 둠"""
        first = self._source("a.mp4")
        second = self._source("b.mp4")
        real_replace = os.rename
        allowed: set[str] = set()

        def gated_replace(src: str, dst: str) -> None:
            if src in allowed:
                real_replace(src, dst)
                return
            raise PermissionError("공유 위반")

        with mock.patch("src.service.encode.encode_placement.os.rename", side_effect=gated_replace):
            batch_id = create_batch(self.history, self._settings(), self.root, [self._job(first), self._job(second)])
            runner = self._runner(self._settings())
            runner.run(batch_id)
            self.assertEqual({row.state for row in self.history.list_items(batch_id)}, {EncodeState.REPLACE_PENDING})
            # - 보관 이동(원본 경로)과 결과 배치(임시 파일 경로)가 모두 성공해야 첫 항목이 완료됨
            first_part = next(row.part_path for row in self.history.list_items(batch_id) if row.source_path == first)
            allowed.update({first, first_part or ""})
            runner.retry_replace_pending(batch_id, only_source=first)
        states = {row.source_path: row.state for row in self.history.list_items(batch_id)}
        self.assertEqual(states[first], EncodeState.DONE)
        self.assertEqual(states[second], EncodeState.REPLACE_PENDING)

    def test_replace_actions_keep_the_content_token_after_a_registry_restart(self) -> None:
        """다시 시작해 토큰 등록부가 비어도 네 교체 동작이 항목 줄과 같은 내용 토큰을 씀"""
        paths = [self._source(name, size=SOURCE_BYTES + index) for index, name in enumerate(("a.mp4", "b.mp4", "c.mp4", "d.mp4"))]
        real_replace = os.rename
        allowed: set[str] = set()

        def gated_replace(src: str, dst: str) -> None:
            if src in allowed:
                real_replace(src, dst)
                return
            raise PermissionError("공유 위반")

        trace_logger = logging.getLogger(TRACE_LOGGER_NAME)
        previous_level = trace_logger.level
        trace_logger.setLevel(logging.DEBUG)
        self.addCleanup(trace_logger.setLevel, previous_level)
        settings = self._settings(result_policy=RESULT_POLICY_REPLACE)
        with (
            mock.patch("src.service.encode.encode_placement.os.rename", side_effect=gated_replace),
            mock.patch("src.service.encode.encode_placement.os.replace", side_effect=gated_replace),
            tempfile.TemporaryDirectory() as trace_dir,
        ):
            session = install_encode_trace_log(trace_dir)
            try:
                batch_id = create_batch(self.history, settings, self.root, [self._job(path) for path in paths])
                self._runner(settings).run(batch_id)
                rows = {row.source_path: row for row in self.history.list_items(batch_id)}
                self.assertEqual({row.state for row in rows.values()}, {EncodeState.REPLACE_PENDING})
                tokens = {
                    path: trace_token_of(batch_id, job_from_json(rows[path].plan_json).filename)
                    for path in paths
                }
                self.assertTrue(all(token is not None for token in tokens.values()))
            finally:
                remove_encode_trace_log(session)
            retry, forfeit, designated, discard = paths
            allowed.update({retry, rows[retry].part_path or "", designated, rows[designated].part_path or ""})
            runner = self._runner(settings)
            # - 다시 시작한 상황을 흉내 내 비어 있는 등록부를 설치 전에 갈아 끼워 핸들러가 그 등록부를 쓰게 함
            with mock.patch("src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", TraceTokenRegistry()):
                session = install_encode_trace_log(trace_dir)
                try:
                    # - 네 동작이 직접 항목의 내용 토큰을 다시 등록해야 빈 등록부에서도 같은 토큰이 남음
                    runner.retry_replace_pending(batch_id, only_source=retry)
                    runner.forfeit_replace_pending(batch_id, forfeit)
                    runner.replace_designated_pending(batch_id, designated)
                    runner.discard_replace_pending(batch_id, discard)
                finally:
                    remove_encode_trace_log(session)
            with open(session.path, encoding="utf-8") as handle:
                text = handle.read()
        for path in paths:
            self.assertIn(f'v="{tokens[path]}"', text)


class TestReplaceOverCapActions(_ServiceCase):
    """급증 상한을 넘어 교체 대기로 보류한 항목의 그대로 교체와 폐기(변환 우선 급증 상한 초과)"""

    def _replace_pending_surge(self, path: str) -> ItemRow:
        job = dataclasses.replace(self._job(path), purpose=GatePurpose.TRANSFORM)
        settings = self._settings(result_policy=RESULT_POLICY_REPLACE)
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, encoder=_FakeEncoder(output_bytes=int(SOURCE_BYTES * 1.4))).run(batch_id)
        return self.history.list_items(batch_id)[0]

    def test_replace_designated_places_the_result_and_marks_the_done_reason(self) -> None:
        """사용자가 그대로 교체를 고른 교체 대기 항목은 결과를 배치하고 급증 표식이 남은 완료가 됨"""
        path = self._source("clip.mkv")
        item = self._replace_pending_surge(path)
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        part = item.part_path or ""

        runner = self._runner(self._settings(result_policy=RESULT_POLICY_REPLACE))
        self.assertIs(runner.replace_designated_pending(item.batch_id, path), DesignateOutcome.PLACED)
        replaced = self.history.list_items(item.batch_id)[0]
        self.assertIs(replaced.state, EncodeState.DONE)
        self.assertIn("급증", replaced.reason)
        self.assertIn("사용자 확인", replaced.reason)
        self.assertFalse(os.path.exists(part))
        self.assertGreaterEqual(os.path.getsize(path), int(SOURCE_BYTES * 1.2))
        self.assertIs(runner.replace_designated_pending(item.batch_id, path), DesignateOutcome.BLOCKED)

    def test_replace_designated_clears_the_encode_designation(self) -> None:
        """그대로 교체로 완료된 지정 영상은 `_finish`와 같이 인코딩 지정이 해제됨"""
        path = self._source("clip.mkv")
        job = dataclasses.replace(
            self._job(path), purpose=GatePurpose.TRANSFORM, encode_designation=True
        )
        settings = self._settings(result_policy=RESULT_POLICY_REPLACE)
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, encoder=_FakeEncoder(output_bytes=int(SOURCE_BYTES * 1.4))).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        store = mock.Mock()

        runner = self._runner(settings, store=store)
        self.assertIs(runner.replace_designated_pending(item.batch_id, path), DesignateOutcome.PLACED)
        store.clear_manual_targets.assert_called_once_with([self.root], ["clip.mkv"])

    def test_retry_replace_pending_clears_the_encode_designation(self) -> None:
        """교체 대기 재시도로 완료된 지정 영상도 `_finish`와 같이 인코딩 지정이 해제됨"""
        path = self._source("clip.mp4")
        job = dataclasses.replace(self._job(path), encode_designation=True)
        settings = self._settings()
        real_rename = os.rename
        failures: list[int] = []

        def flaky_rename(src: str, dst: str) -> None:
            # - 실행 중 시도와 실행 끝의 자동 재시도, 두 번 모두 실패하도록 해 교체 대기 상태가 남게 함
            if len(failures) < 2 and src == path:
                failures.append(1)
                raise PermissionError("공유 위반")
            real_rename(src, dst)

        with mock.patch("src.service.encode.encode_placement.os.rename", side_effect=flaky_rename):
            batch_id = create_batch(self.history, settings, self.root, [job])
            self._runner(settings).run(batch_id)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.REPLACE_PENDING)
        store = mock.Mock()

        self._runner(settings, store=store).retry_replace_pending(batch_id)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)
        store.clear_manual_targets.assert_called_once_with([self.root], ["clip.mp4"])

    def test_discard_designated_deletes_the_temp_result_and_keeps_the_original(self) -> None:
        """사용자가 폐기를 고른 교체 대기 항목은 임시 결과를 지우고 폐기로 바꾸며 원본은 그대로임"""
        path = self._source("clip.mkv")
        item = self._replace_pending_surge(path)
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        part = item.part_path or ""
        self.assertTrue(os.path.exists(part))

        runner = self._runner(self._settings(result_policy=RESULT_POLICY_REPLACE))
        self.assertEqual(runner.discard_replace_pending(item.batch_id, path), (True, ""))
        discarded = self.history.list_items(item.batch_id)[0]
        self.assertIs(discarded.state, EncodeState.DISCARDED)
        self.assertEqual(discarded.reason, DISCARDED_BY_USER)
        self.assertFalse(os.path.exists(part))
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        self.assertEqual(runner.discard_replace_pending(item.batch_id, path), (False, ""))

    def test_discard_keeps_the_row_and_reports_when_the_part_file_is_locked(self) -> None:
        """임시 파일을 지우지 못하면 예외를 올리지 않고 교체 대기를 유지한 채 실패 사유를 돌려줌"""
        path = self._source("clip.mkv")
        item = self._replace_pending_surge(path)
        runner = self._runner(self._settings(result_policy=RESULT_POLICY_REPLACE))
        part = item.part_path or ""
        self.assertTrue(os.path.exists(part))
        # - Windows는 다른 핸들이 연 파일을 지우지 못하므로 실제 잠금으로 삭제 실패를 재현
        with open(part, "rb"):
            changed, failure = runner.discard_replace_pending(item.batch_id, path)
        self.assertFalse(changed)
        self.assertTrue(failure)
        self.assertIn(reasons.FILE_IN_USE, failure)
        kept = self.history.list_items(item.batch_id)[0]
        self.assertIs(kept.state, EncodeState.REPLACE_PENDING)
        self.assertTrue(os.path.exists(kept.part_path or ""))

    def test_user_discard_is_not_recorded_as_a_previous_discard_fact(self) -> None:
        """교체 대기 행의 사용자 폐기는 이전 폐기 사실로 남지 않아 다음 배치 대상에서 빠지지 않음"""
        path = self._source("clip.mkv")
        item = self._replace_pending_surge(path)
        runner = self._runner(self._settings(result_policy=RESULT_POLICY_REPLACE))
        self.assertEqual(runner.discard_replace_pending(item.batch_id, path), (True, ""))
        self.assertEqual(self.history.discarded_facts(), {})


class TestTransformSurge(_ServiceCase):
    """변환 우선 목적의 크기 급증 상한 처리"""

    def _run_purpose(self, path: str, purpose: GatePurpose, *, policy: str, output_bytes: int) -> ItemRow:
        job = dataclasses.replace(self._job(path), purpose=purpose)
        settings = self._settings(result_policy=policy)
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, encoder=_FakeEncoder(output_bytes=output_bytes)).run(batch_id)
        return self.history.list_items(batch_id)[0]

    def test_replace_policy_keeps_original_and_result_when_surge_exceeds_cap(self) -> None:
        """원본 교체 모드에서 급증 상한을 넘으면 원본을 건드리지 않고 교체 대기로 남김"""
        path = self._source("clip.mkv")
        item = self._run_purpose(path, GatePurpose.TRANSFORM, policy=RESULT_POLICY_REPLACE, output_bytes=int(SOURCE_BYTES * 1.4))
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        self.assertIn("급증", item.reason)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        self.assertTrue(os.path.exists(item.part_path or ""))

    def test_archive_policy_places_result_with_surge_reason(self) -> None:
        """원본을 남기는 모드는 급증 상한을 넘어도 배치하고 사유에 급증 폭을 남김"""
        path = self._source("clip.mkv")
        item = self._run_purpose(path, GatePurpose.TRANSFORM, policy=RESULT_POLICY_ARCHIVE, output_bytes=int(SOURCE_BYTES * 1.4))
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIn("급증", item.reason)
        self.assertEqual(os.path.getsize(os.path.join(self.root, "_원본보관", "clip.mkv")), SOURCE_BYTES)

    def test_separate_policy_places_result_with_surge_reason(self) -> None:
        """별도 폴더 저장 모드도 급증 상한을 넘으면 배치하고 사유를 남김"""
        path = self._source("clip.mkv")
        item = self._run_purpose(path, GatePurpose.TRANSFORM, policy=RESULT_POLICY_SEPARATE, output_bytes=int(SOURCE_BYTES * 1.4))
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIn("급증", item.reason)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

    def test_surge_within_cap_records_transform_priority_reason(self) -> None:
        """1.00x 초과 1.30x 이하 변환 우선은 배치하고 사유에 변환 우선과 증가 폭을 남김"""
        path = self._source("clip.mkv")
        item = self._run_purpose(path, GatePurpose.TRANSFORM, policy=RESULT_POLICY_ARCHIVE, output_bytes=int(SOURCE_BYTES * 1.2))
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIn("변환 우선", item.reason)
        self.assertIn("+20%", item.reason)

    def test_surge_reason_keeps_the_marker_in_front_of_a_tuning_reason(self) -> None:
        """품질값 조정 사유가 붙어도 급증 사유가 앞에 남아 주의 배지 판정이 참이 됨"""
        path = self._source("clip.mkv")
        job = dataclasses.replace(
            self._job(path), purpose=GatePurpose.TRANSFORM, precise_tune=True
        )
        settings = self._settings(result_policy=RESULT_POLICY_ARCHIVE)
        batch_id = create_batch(self.history, settings, self.root, [job])
        runner = self._runner(
            settings,
            encoder=_FakeEncoder(output_bytes=int(SOURCE_BYTES * 1.4)),
            tuner=_FakePreciseTuner(adopted=22.0),
        )
        runner.run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertTrue(is_transform_surge_reason(item.reason), item.reason)
        self.assertIn("품질값 22.0 유지", item.reason)
        self.assertEqual(surge_done_badge(item.state, item.reason), DONE_SURGE_BADGE)

    def test_saving_purpose_still_discards_larger_result(self) -> None:
        """절약 목적은 변환 상한과 무관하게 원본보다 크면 폐기"""
        path = self._source("clip.mkv")
        item = self._run_purpose(path, GatePurpose.SAVING, policy=RESULT_POLICY_ARCHIVE, output_bytes=SOURCE_BYTES)
        self.assertIs(item.state, EncodeState.DISCARDED)
        self.assertEqual(item.reason, "결과가 원본보다 큼")

    def test_user_retry_failure_keeps_surge_marker_so_automatic_retry_skips(self) -> None:
        """교체 재시도가 실패해도 급증 표식이 남아, 이어지는 배치 끝 자동 재시도가 원본을 바꾸지 않음"""
        path = self._source("clip.mkv")
        item = self._run_purpose(
            path, GatePurpose.TRANSFORM, policy=RESULT_POLICY_REPLACE, output_bytes=int(SOURCE_BYTES * 1.4)
        )
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        self.assertTrue(item.reason.startswith("원본 대비 +"))

        runner = self._runner(self._settings(result_policy=RESULT_POLICY_REPLACE))
        with mock.patch(
            "src.service.encode.encode_placement.os.replace", side_effect=OSError("공유 위반")
        ):
            runner.retry_replace_pending(item.batch_id, only_source=path)
        retried = self.history.list_items(item.batch_id)[0]
        self.assertIs(retried.state, EncodeState.REPLACE_PENDING)
        self.assertTrue(retried.reason.startswith("원본 대비 +"))
        self.assertIn("교체 대기: 공유 위반", retried.reason)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

        runner.retry_replace_pending(item.batch_id, automatic=True)
        skipped = self.history.list_items(item.batch_id)[0]
        self.assertIs(skipped.state, EncodeState.REPLACE_PENDING)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

    def test_automatic_replace_retry_skips_surge_hold(self) -> None:
        """배치 끝 자동 교체 재시도는 급증 보류 항목을 사용자 결정 없이 교체하지 않고, 사용자가 다시 시도하면 교체함"""
        path = self._source("clip.mkv")
        job = dataclasses.replace(self._job(path), purpose=GatePurpose.TRANSFORM)
        settings = self._settings(result_policy=RESULT_POLICY_REPLACE)
        batch_id = create_batch(self.history, settings, self.root, [job])
        runner = self._runner(settings, encoder=_FakeEncoder(output_bytes=int(SOURCE_BYTES * 1.4)))
        runner.run(batch_id)
        # - run은 끝나며 자동 재시도를 부르므로 위 호출에서 이미 건너뛰었는지 확인
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

        # - 결과 목록의 행 재시도는 사용자 선택이므로 급증 보류도 그대로 교체
        runner.retry_replace_pending(batch_id, only_source=path)
        replaced = self.history.list_items(batch_id)[0]
        self.assertIs(replaced.state, EncodeState.DONE)
        self.assertEqual(os.path.getsize(path), int(SOURCE_BYTES * 1.4))
        # - 재시도로 배치한 급증 항목도 주의 배지와 사유가 남아야 함
        self.assertTrue(is_transform_surge_reason(replaced.reason), replaced.reason)
        self.assertIn("사용자 확인", replaced.reason)


class TestPauseAndLongPauseNotice(_ServiceCase):
    """일시중지는 실행 중 프로세스에 적용되고, 10분을 넘으면 장시간 일시중지 안내 이벤트가 나옴"""

    def test_long_pause_notice_follows_current_pause_duration(self) -> None:
        path = self._source()
        block = threading.Event()
        encoder = _FakeEncoder(block=block)
        now = [1000.0]
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = self._runner(settings, encoder=encoder, clock=lambda: now[0])
        worker = self.start_runner_thread(runner, batch_id)
        self.assertTrue(encoder.started.wait(timeout=10.0))

        runner.pause_all()
        self.assertGreaterEqual(encoder.paused, 1)
        now[0] += LONG_RUN_NOTICE_SEC + 1.0
        runner.check_long_pause()
        notices = [e for e in self.events if e.kind == EVENT_LONG_PAUSE]
        self.assertEqual([e.source_path for e in notices], [path])

        runner.resume_all()
        self.assertEqual(encoder.suspend_depth, 0)
        now[0] += LONG_RUN_NOTICE_SEC + 1.0
        runner.check_long_pause()
        self.assertEqual(len([e for e in self.events if e.kind == EVENT_LONG_PAUSE]), 1)

        block.set()
        self.join_runner_thread(worker)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)


class TestWorkerCount(_ServiceCase):
    """배치 동시 실행 수: 설정 값을 그대로 쓰고, 0이면 인코더 종류와 코어 수로 정하는지 검증"""

    def test_fixed_setting_is_used_and_zero_is_automatic(self) -> None:
        self.assertEqual(resolve_workers(self._settings(concurrent_jobs=3), cpu_count=8), 3)
        self.assertEqual(resolve_workers(self._settings(concurrent_jobs=0), cpu_count=8), 2)
        self.assertEqual(resolve_workers(self._settings(concurrent_jobs=0), cpu_count=1), 1)


class TestSettingsSnapshotAndJobs(_ServiceCase):
    """설정 사본은 배치 시작 시점에 고정되고, 대상 판정만 작업 입력이 됨"""

    def test_settings_snapshot_ignores_later_config_changes(self) -> None:
        config = ClassifierConfig()
        snapshot = EncodeSettings.from_config(config)
        config.execution.result_policy = RESULT_POLICY_SEPARATE
        self.assertEqual(snapshot.result_policy, RESULT_POLICY_ARCHIVE)
        batch_id = create_batch(self.history, snapshot, self.root, [self._job(self._source())])
        stored = json.loads(self.history.list_open_batches()[0].settings_json)
        self.assertEqual(stored["result_policy"], RESULT_POLICY_ARCHIVE)
        self.assertEqual(self.history.list_items(batch_id)[0].state, EncodeState.PENDING)

    def test_missing_source_stays_in_batch_and_is_recorded_as_skipped(self) -> None:
        """대상 원본이 사라졌으면 배치 항목으로 남고, 실행 때 원본 변경 또는 없음 사유로 건너뜀이 되는지 검증"""
        evaluation = make_eval(
            make_video(filename="gone.mp4", duration=DURATION_SEC, fps=30.0),
            smart_action=SmartAction.ENCODE_OVER,
        )
        jobs = jobs_from_evaluations([evaluation], self.root)
        self.assertEqual([job.filename for job in jobs], ["gone.mp4"])
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, jobs)
        self._runner(settings).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.SKIPPED)
        self.assertEqual(item.reason, "원본 변경 또는 없음")

    def test_only_encode_targets_become_jobs(self) -> None:
        target_path = self._source("hd.mp4")
        skipped_path = self._source("ok.mp4")
        evaluations = [
            make_eval(make_video(filename="hd.mp4", duration=DURATION_SEC, fps=30.0), smart_action=SmartAction.ENCODE_OVER),
            make_eval(make_video(filename="ok.mp4"), smart_action=SmartAction.PASS_OPTIMAL),
        ]
        jobs = jobs_from_evaluations(evaluations, self.root)
        self.assertEqual([job.source_path for job in jobs], [target_path])
        self.assertNotIn(skipped_path, [job.source_path for job in jobs])
        self.assertEqual(jobs[0].purpose, GatePurpose.SAVING)
        self.assertEqual(jobs[0].quality, 22.0)
        self.assertIsNone(jobs[0].output_size)

    def test_downscale_evaluation_carries_output_size_and_bitrate_limit(self) -> None:
        self._source("big.mp4")
        tier = RESOLUTION_TIER_BY_KEY["720p"]
        evaluation = make_eval(
            make_video(filename="big.mp4", duration=DURATION_SEC),
            smart_action=SmartAction.ENCODE_DOWNSCALE,
            target_width=1280,
            target_height=720,
            target_tier=tier,
            target_optimal_kbps=1500,
        )
        job = jobs_from_evaluations([evaluation], self.root)[0]
        self.assertEqual(job.output_size, (1280, 720))
        # - 축소 최대 비트레이트는 보정 목표의 여유분을 100k 단위로 올린 값이며 규격 상한을 넘지 않음
        self.assertEqual(job.maxrate_kbps, 2300)
        self.assertEqual(job.corrected_target_kbps, 1500.0)
        self.assertIsNotNone(job.scale_filter)
        self.assertEqual(job_from_json(job_to_json(job)), job)


class TestResume(_ServiceCase):
    """이어서 인코딩: 진행 중 항목 되돌림, 원본 변경 제외, 기록된 임시 파일만 삭제"""

    def test_prepare_resume_excludes_changed_and_removes_only_recorded_parts(self) -> None:
        running_src = self._source("a.mp4")
        changed_src = self._source("c.mp4")
        pending_src = self._source("b.mp4")
        settings = self._settings()
        batch_id = create_batch(
            self.history,
            settings,
            self.root,
            [self._job(running_src), self._job(pending_src), self._job(changed_src)],
        )
        recorded_part = running_src + ".part"
        with open(recorded_part, "wb") as handle:
            handle.write(b"p")
        self.history.update_item(
            batch_id,
            running_src,
            {"state": EncodeState.RUNNING, "part_path": recorded_part, "started_at": "t"},
        )
        unrecorded_part = os.path.join(self.root, "orphan.mp4.part")
        with open(unrecorded_part, "wb") as handle:
            handle.write(b"o")
        with open(changed_src, "wb") as handle:
            handle.write(b"changed" * 5)

        report = prepare_resume(self.history, batch_id, settings.args_revision)

        self.assertEqual((report.resumable, report.excluded, report.removed_parts), (2, 1, 1))
        states = {i.source_path: i.state for i in self.history.list_items(batch_id)}
        self.assertIs(states[running_src], EncodeState.PENDING)
        self.assertIs(states[changed_src], EncodeState.SKIPPED)
        self.assertFalse(os.path.exists(recorded_part))
        self.assertTrue(os.path.exists(unrecorded_part))
        self.assertEqual(find_unrecorded_parts([self.root], recorded=set()), [unrecorded_part])

    def test_a_skipped_item_can_be_started_again_in_a_new_batch(self) -> None:
        """인자 판 변경으로 건너뛴 영상은 새 배치에서 다시 인코딩 대상이 됨"""
        path = self._source()
        batch_id = create_batch(self.history, self._settings(), self.root, [self._job(path)])

        with mock.patch.object(encoder_specs, "ENCODE_ARGS_REVISION", 1):
            prepare_resume(self.history, batch_id, 0)

        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.SKIPPED)
        item = self._run_one(path, self._settings())
        self.assertIs(item.state, EncodeState.DONE)
        self.assertGreaterEqual(os.path.getsize(path), OUTPUT_BYTES)
        self.assertLess(os.path.getsize(path), SOURCE_BYTES)


class TestNoOverwriteAndClaims(_ServiceCase):
    """배치 직전에 같은 이름 파일이 생기거나 같은 결과 경로를 여러 항목이 노리는 경우에도 아무 파일도 덮어쓰지 않음"""

    def test_leftover_part_fails_and_keeps_the_planned_result_path_without_recording_the_part(self) -> None:
        """같은 자리의 임시 파일 때문에 실패한 항목은 결과 경로만 기록하고 임시 파일 경로는 기록하지 않음(이 프로그램 파일로 세지 않음)"""
        path = self._source()
        final = os.path.join(self.root, "_인코딩결과", "clip.mp4")
        os.makedirs(os.path.dirname(final))
        with open(part_path_of(final), "wb") as handle:
            handle.write(b"other")

        item = self._run_one(path, self._settings(result_policy=RESULT_POLICY_SEPARATE))

        self.assertIs(item.state, EncodeState.FAILED)
        self.assertEqual(item.reason, PART_LEFT)
        self.assertEqual(item.output_path, final)
        self.assertIsNone(item.part_path)
        with open(part_path_of(final), "rb") as handle:
            self.assertEqual(handle.read(), b"other")

    def test_result_name_appearing_before_placement_keeps_both_files(self) -> None:
        path = self._source(folder="sub")
        os.makedirs(os.path.join(self.root, "_인코딩결과", "sub"))
        final = os.path.join(self.root, "_인코딩결과", "sub", "clip.mp4")

        def create_conflict() -> None:
            with open(final, "wb") as handle:
                handle.write(b"other")

        settings = self._settings(result_policy=RESULT_POLICY_SEPARATE)
        item = self._run_one(path, settings, encoder=_FakeEncoder(before_finish=create_conflict))
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        self.assertEqual(os.path.getsize(final), len(b"other"))
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        self.assertTrue(os.path.exists(item.part_path or ""))

    def test_archive_name_appearing_before_placement_keeps_original_in_place(self) -> None:
        path = self._source()
        archive = os.path.join(self.root, "_원본보관", "clip.mp4")

        def create_archive_conflict() -> None:
            os.makedirs(os.path.dirname(archive), exist_ok=True)
            with open(archive, "wb") as handle:
                handle.write(b"old")

        item = self._run_one(path, self._settings(), encoder=_FakeEncoder(before_finish=create_archive_conflict))
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(archive), len(b"old"))

    def test_two_items_for_one_result_path_never_overwrite_each_other(self) -> None:
        """a.avi와 a.mkv가 모두 같은 a.mp4로 가는 경우 하나만 배치되고 나머지 원본은 그대로"""
        first = self._source("a.avi")
        second = self._source("a.mkv")
        barrier = threading.Barrier(2)
        settings = self._settings(concurrent_jobs=2, container_policy="mp4")
        batch_id = create_batch(self.history, settings, self.root, [self._job(first), self._job(second)])
        runner = EncodeRunner(
            self.history,
            settings,
            probe=_BarrierProbe(barrier, _FakeProbe()),
            process_factory=_FakeEncoder().factory,
            cpu_count=2,
        )
        runner.run(batch_id)
        states = sorted(i.state.value for i in self.history.list_items(batch_id))
        self.assertEqual(states, ["done", "skipped"])
        result = os.path.join(self.root, "a.mp4")
        self.assertGreaterEqual(os.path.getsize(result), OUTPUT_BYTES)
        skipped = next(i for i in self.history.list_items(batch_id) if i.state is EncodeState.SKIPPED)
        self.assertEqual(os.path.getsize(skipped.source_path), SOURCE_BYTES)

    def test_failed_item_releases_the_result_path_for_the_same_runner(self) -> None:
        """인코딩에 실패한 항목이 잡았던 예약은 풀려 같은 실행기의 다음 배치가 같은 결과 경로를 씀"""
        path = self._source()
        returncodes = [1]
        encoder = _FakeEncoder(returncode=lambda _args: returncodes[0])
        settings = self._settings()
        first_batch = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = self._runner(settings, encoder=encoder)
        runner.run(first_batch)
        self.assertIs(self.history.list_items(first_batch)[0].state, EncodeState.FAILED)

        returncodes[0] = 0
        second_batch = create_batch(self.history, settings, self.root, [self._job(path)])
        runner.run(second_batch)
        item = self.history.list_items(second_batch)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertGreaterEqual(os.path.getsize(path), OUTPUT_BYTES)
        self.assertLess(os.path.getsize(path), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(os.path.join(self.root, "_원본보관", "clip.mp4")), SOURCE_BYTES)

    def test_failed_placement_releases_the_result_path_for_the_same_runner(self) -> None:
        """결과 배치가 실패한 항목은 원본과 임시 결과를 남기고, 풀린 예약으로 같은 실행기가 같은 결과 경로에 다시 배치"""
        path = self._source()
        settings = self._settings()
        first_batch = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = self._runner(settings)
        # - 인코딩과 사후 검증은 통과하고 결과를 최종 경로로 옮기는 단계만 실패하게 함
        with mock.patch(
            "src.service.encode.encode_gate_placement.place_result",
            side_effect=OSError("배치 실패"),
        ):
            runner.run(first_batch)
        item = self.history.list_items(first_batch)[0]
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        part = item.part_path or ""
        self.assertTrue(os.path.exists(part))
        self.assertGreater(os.path.getsize(part), 0)

        # - 남은 임시 결과는 예약이 아니라 파일이라 지운 뒤 새 배치가 같은 결과 경로를 다시 예약하는지 확인
        os.remove(part)
        second_batch = create_batch(self.history, settings, self.root, [self._job(path)])
        runner.run(second_batch)
        item = self.history.list_items(second_batch)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertGreaterEqual(os.path.getsize(path), OUTPUT_BYTES)
        self.assertLess(os.path.getsize(path), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(os.path.join(self.root, "_원본보관", "clip.mp4")), SOURCE_BYTES)

    def test_cancelled_item_releases_the_result_path_for_a_second_run(self) -> None:
        """즉시 중지로 대기로 돌아간 항목의 예약은 풀려 같은 실행기의 다음 실행이 같은 결과 경로를 씀"""
        path = self._source()
        block = threading.Event()
        encoder = _FakeEncoder(block=block)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = self._runner(settings, encoder=encoder)
        worker = self.start_runner_thread(runner, batch_id)
        self.assertTrue(encoder.started.wait(timeout=10.0))
        runner.cancel_one(path)
        self.join_runner_thread(worker)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.PENDING)
        self.assertFalse(os.path.exists(path + ".part"))

        runner.run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertGreaterEqual(os.path.getsize(path), OUTPUT_BYTES)
        self.assertLess(os.path.getsize(path), SOURCE_BYTES)
        self.assertFalse(os.path.exists(path + ".part"))


class _RecordingRetryRunner(EncodeRunner):
    """배치 끝 자동 재시도가 공개 retry_replace_pending을 거치는지 기록하는 실행기"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.retry_calls: list[tuple[int, str | None, bool]] = []

    def retry_replace_pending(
        self, batch_id: int, only_source: str | None = None, *, automatic: bool = False
    ) -> bool:
        self.retry_calls.append((batch_id, only_source, automatic))
        return super().retry_replace_pending(batch_id, only_source, automatic=automatic)


class _RecordingCoordinator(ResultActionCoordinator):
    """배치 마무리 단계 호출 순서를 기록하는 조정자"""

    def __init__(self, events: list[str]) -> None:
        super().__init__()
        self.events: list[str] = events

    def stop_accepting_user_actions(self) -> None:
        self.events.append("stop")
        super().stop_accepting_user_actions()

    def wait_for_user_actions(self) -> None:
        self.events.append("wait")
        super().wait_for_user_actions()

    def resume_accepting_user_actions(self) -> None:
        self.events.append("resume")
        super().resume_accepting_user_actions()


class TestBatchEndCleanup(_ServiceCase):
    """배치 끝 정리 순서와 자동 재시도 호출 경로가 협력자 분리 전과 같음"""

    def test_batch_end_stops_user_actions_waits_retries_closes_then_reopens(self) -> None:
        """배치 끝은 새 사용자 동작을 막고 접수분을 기다린 뒤 자동 재시도, 배치 닫기, 결과 이력 닫기 순서"""
        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        events: list[str] = []
        coordinator = _RecordingCoordinator(events)
        runner = self._runner(settings, coordination=coordinator)
        original_retry = runner.retry_replace_pending
        original_close_batch = self.history.close_batch
        finish = PauseControl.finish
        close = EncodeOutputHistory.close

        def record_retry(
            batch: int, only_source: str | None = None, *, automatic: bool = False
        ) -> bool:
            events.append("auto_retry")
            return original_retry(batch, only_source, automatic=automatic)

        def record_close_batch(batch: int) -> None:
            events.append("close_batch")
            original_close_batch(batch)

        def record_finish(control: PauseControl) -> None:
            events.append("finish")
            finish(control)

        def record_close(output_history: EncodeOutputHistory) -> None:
            events.append("close_output")
            close(output_history)

        def record_trace(*args: Any, **kwargs: Any) -> None:
            events.append("trace")

        runner.retry_replace_pending = record_retry  # type: ignore[method-assign]
        with (
            mock.patch.object(self.history, "close_batch", record_close_batch),
            mock.patch.object(PauseControl, "finish", record_finish),
            mock.patch.object(EncodeOutputHistory, "close", record_close),
            mock.patch("src.service.encode.encode_batch_control.trace_batch_end", record_trace),
        ):
            runner.run(batch_id)
        self.assertEqual(
            events,
            [
                "stop", "wait", "auto_retry", "close_output",
                "close_batch", "finish", "close_output", "resume", "trace",
            ],
        )

    def test_batch_end_closes_output_history_after_pause_and_before_trace(self) -> None:
        """일시중지 정리, 결과 이력 연결 닫기, 배치 끝 줄 순서를 지킴"""
        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = self._runner(settings)
        calls: list[str] = []
        finish = PauseControl.finish
        close = EncodeOutputHistory.close

        def record_finish(control: PauseControl) -> None:
            calls.append("finish")
            finish(control)

        def record_close(output_history: EncodeOutputHistory) -> None:
            calls.append("close")
            close(output_history)

        def record_trace(*args: Any, **kwargs: Any) -> None:
            calls.append("trace")

        with (
            mock.patch.object(PauseControl, "finish", record_finish),
            mock.patch.object(EncodeOutputHistory, "close", record_close),
            mock.patch("src.service.encode.encode_batch_control.trace_batch_end", record_trace),
        ):
            runner.run(batch_id)
        # - 배치 끝 자동 재시도도 자기 finally에서 연결을 닫고, 그 뒤 배치 끝 정리가 이어짐(분리 전과 같음)
        self.assertEqual(calls, ["close", "finish", "close", "trace"])

    def test_startup_clock_failure_skips_output_history_close(self) -> None:
        """배치 시작 시계 확인이 실패하면 분리 전처럼 결과 이력 연결을 닫지 않고 끝남"""
        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = EncodeRunner(
            self.history,
            settings,
            probe=_FakeProbe(),
            process_factory=_FakeEncoder().factory,
            cpu_count=1,
            clock=mock.Mock(side_effect=RuntimeError("시계 실패")),
        )
        self.addCleanup(runner.close_output_history)
        with mock.patch.object(EncodeOutputHistory, "close") as close, self.assertRaises(RuntimeError):
            runner.run(batch_id)
        close.assert_not_called()

    def test_batch_end_automatic_retry_uses_the_public_method(self) -> None:
        """배치 끝 자동 교체 대기 재시도는 공개 retry_replace_pending을 거쳐 덮어쓴 구현이 끼어듦"""
        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = _RecordingRetryRunner(
            self.history,
            settings,
            probe=_FakeProbe(),
            process_factory=_FakeEncoder().factory,
            cpu_count=1,
        )
        self.addCleanup(runner.close_output_history)
        runner.run(batch_id)
        self.assertEqual(runner.retry_calls, [(batch_id, None, True)])


class TestImmediateStopSkipsReplaceRetry(_ServiceCase):
    """즉시 중지 뒤에는 교체 대기 재시도로 파일을 옮기지 않음"""

    def test_cancel_before_run_leaves_replace_pending_item_untouched(self) -> None:
        path = self._source()
        batch_id = create_batch(self.history, self._settings(), self.root, [self._job(path)])
        archive = os.path.join(self.root, "_원본보관", "clip.mp4")
        os.makedirs(os.path.dirname(archive))
        os.rename(path, archive)
        part = path + ".part"
        with open(part, "wb") as handle:
            handle.write(b"r" * OUTPUT_BYTES)
        self.history.update_item(
            batch_id,
            path,
            {"state": EncodeState.REPLACE_PENDING, "part_path": part, "output_path": path, "archive_path": archive},
        )
        runner = self._runner(self._settings())
        runner.cancel_all()
        runner.run(batch_id)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.REPLACE_PENDING)
        self.assertTrue(os.path.exists(part))
        self.assertFalse(os.path.exists(path))


class TestInterruptedReplacement(_ServiceCase):
    """원본을 보관 폴더로 옮긴 뒤 결과 배치 전에 끊긴 항목은 결과를 지우지 않고 교체 대기로 되돌림"""

    def test_resume_keeps_finished_result_when_original_already_archived(self) -> None:
        path = self._source()
        batch_id = create_batch(self.history, self._settings(), self.root, [self._job(path)])
        archive = os.path.join(self.root, "_원본보관", "clip.mp4")
        os.makedirs(os.path.dirname(archive))
        os.replace(path, archive)
        part = path + ".part"
        with open(part, "wb") as handle:
            handle.write(b"r" * OUTPUT_BYTES)
        self.history.update_item(
            batch_id,
            path,
            {"state": EncodeState.RUNNING, "part_path": part, "output_path": path, "archive_path": archive},
        )

        report = prepare_resume(self.history, batch_id, self._settings().args_revision)

        self.assertEqual((report.resumable, report.excluded, report.removed_parts), (0, 0, 0))
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.REPLACE_PENDING)
        self.assertTrue(os.path.exists(part))
        self._runner(self._settings()).retry_replace_pending(batch_id)
        self.assertGreaterEqual(os.path.getsize(path), OUTPUT_BYTES)
        self.assertLess(os.path.getsize(path), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(archive), SOURCE_BYTES)


class TestXtraFallbackAndTimerCoverage(_ServiceCase):
    """CPU 디코딩 재시도 시 Xtra 1회 기록과 실행 중이 아닐 때와 일시중지 중의 장시간 안내 확인을 검증"""

    def test_cpu_fallback_writes_xtra_once_on_successful_part(self) -> None:
        from src.core.mp4_xtra import XTRA_ENCODE_DETAIL_NAME, XTRA_KEYWORDS_NAME, read_mp4_xtra_items

        path = self._source("hevc.mp4")
        attempts = 0

        def rc(args: Sequence[str]) -> int:
            nonlocal attempts
            if os.path.basename(args[-1]).startswith("seg_"):
                return 0
            attempts += 1
            return 1 if attempts == 1 else 0

        encoder = _FakeEncoder(returncode=rc)
        item = self._run_one(path, self._settings(), probe=_FakeProbe(source=_layout(codec="hevc")), encoder=encoder)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertTrue(item.decode_retry)
        items = {it.name: it for it in read_mp4_xtra_items(path)}
        self.assertEqual(items[XTRA_KEYWORDS_NAME].texts(), ["re_encoded"])
        self.assertEqual(len(items[XTRA_ENCODE_DETAIL_NAME].texts()), 1)

    def test_long_pause_check_without_active_items_and_while_paused(self) -> None:
        runner = self._runner(self._settings())
        runner.check_long_pause()
        runner.pause_all()
        try:
            runner.check_long_pause()
        finally:
            runner.resume_all()

    def test_corrupt_mp4_part_cleans_up_part_file_on_xtra_error(self) -> None:
        """MP4 상자가 손상된 .part에서 Xtra 쓰기가 실패하면 .part를 지우고 FAILED로 끝남을 검증"""
        path = self._source("bad.mp4")

        class _CorruptMp4Process(_FakeProcess):
            def start(self) -> None:
                if os.path.basename(self._args[-1]).startswith("seg_"):
                    super().start()
                    return
                self._owner.calls.append(self._args)
                with open(self._args[-1], "wb") as handle:
                    handle.write(b"not_mp4_boxes")
                self._owner.started.set()

        class _CorruptEncoder(_FakeEncoder):
            def factory(self, args: Sequence[str], on_line: Any) -> _FakeProcess:
                return _CorruptMp4Process(self, list(args))

        item = self._run_one(path, self._settings(), encoder=_CorruptEncoder())
        self.assertIs(item.state, EncodeState.FAILED)
        self.assertIn("결과 태그 기록 실패", item.reason)
        self.assertFalse(os.path.exists(path + ".part"))


class TestContentFingerprintGate(_ServiceCase):
    """배치 시작 시 원본 내용 지문을 다시 재어 같은 크기, 수정 시각으로 내용이 바뀐 영상을 걸러 내는지 검증"""

    def setUp(self) -> None:
        super().setUp()
        self._stores: list[Any] = []

    def tearDown(self) -> None:
        for store in self._stores:
            store.close()
        super().tearDown()

    def _analysis_store(self) -> Any:
        from src.core.analysis.file_fingerprint import compute_fingerprint
        from src.core.analysis.volume_identity import volume_location
        from src.service.analysis_probe_repository import LocationRecord, StoredEntry
        from src.service.analysis_store import AnalysisStore

        store = AnalysisStore(os.path.join(self._tmp.name, "analysis", "video_cache.sqlite3"))
        self._stores.append(store)
        self._store_mod = (AnalysisStore, LocationRecord, StoredEntry, compute_fingerprint, volume_location)
        return store

    def _record(self, store: Any, path: str) -> None:
        """주어진 원본의 지금 내용 지문을 이름 키와 위치 행으로 저장"""
        _store_cls, location_cls, entry_cls, fingerprint_of, volume_of = self._store_mod
        from tests._factories import make_video

        stat = os.stat(path)
        fingerprint = fingerprint_of(path, stat.st_size)
        job = self._job(path)
        store.apply(
            (),
            [entry_cls(job.filename, stat.st_size, stat.st_mtime_ns, fingerprint, make_video(filename=job.filename))],
            job.root_dir,
        )
        location = volume_of(path)
        store.record_locations(
            [location_cls(location.volume_id, location.volume_path, stat.st_size, stat.st_mtime_ns, fingerprint)]
        )

    def test_unchanged_source_is_encoded_as_before(self) -> None:
        """지문이 저장 값과 같으면 평소처럼 인코딩하는지 검증"""
        path = self._source()
        store = self._analysis_store()
        self._record(store, path)

        item = self._run_with_store(path, store)

        self.assertIs(item.state, EncodeState.DONE)
        self.assertNotEqual(item.reason, SOURCE_CONTENT_CHANGED)

    def test_rewritten_source_with_same_size_and_mtime_is_excluded(self) -> None:
        """같은 크기와 수정 시각으로 내용을 바꾼 원본은 배치에서 빠지고 알림 사유를 남기는지 검증"""
        path = self._source()
        store = self._analysis_store()
        self._record(store, path)
        with open(path, "wb") as handle:
            handle.write(b"t" * SOURCE_BYTES)
        # - 수정 시각을 방금 읽은 값이 아니라 테스트가 정한 상수로 되돌려, 파일 시스템 시계 정밀도에 기대지 않음
        os.utime(path, ns=(MTIME_NS, MTIME_NS))
        self.assertEqual(os.stat(path).st_mtime_ns, MTIME_NS)

        item = self._run_with_store(path, store)

        self.assertIs(item.state, EncodeState.SKIPPED)
        self.assertEqual(item.reason, SOURCE_CONTENT_CHANGED)
        records = decisions_from_json(item.decisions_json)
        self.assertEqual(len(records), 1)
        self.assertEqual(
            (records[0].stage, records[0].result, records[0].cause),
            (STAGE_PRECHECK, RESULT_SKIP, CAUSE_SOURCE_CONTENT_CHANGED),
        )
        self.assertEqual(store.count(), 0)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

    def test_rewritten_source_skip_clears_stale_progress_series(self) -> None:
        """다시 실행 때 내용이 바뀐 원본으로 건너뛴 항목은 이전 시도의 진행 시계열을 지우는지 검증"""
        path = self._source()
        store = self._analysis_store()
        self._record(store, path)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        self.history.set_progress_series(batch_id, path, '{"points":[[1.0,2.0]]}')
        with open(path, "wb") as handle:
            handle.write(b"t" * SOURCE_BYTES)
        os.utime(path, ns=(MTIME_NS, MTIME_NS))

        self._runner(settings, store=store).run(batch_id)

        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.SKIPPED)
        self.assertEqual(item.reason, SOURCE_CONTENT_CHANGED)
        self.assertIsNone(self.history.get_progress_series(batch_id, path))

    def _run_with_store(self, path: str, store: Any) -> ItemRow:
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        self._runner(settings, store=store).run(batch_id)
        return self.history.list_items(batch_id)[0]



class TestEncodeDesignationClear(_ServiceCase):
    """인코딩 지정 영상의 완료 후 지정 자동 해제와 유지 설정"""

    def setUp(self) -> None:
        super().setUp()
        self._designation_stores: list[Any] = []

    def tearDown(self) -> None:
        # - 임시 폴더 정리 전에 DB 연결을 닫아 파일 잠금을 풂
        for store in self._designation_stores:
            store.close()
        super().tearDown()

    def _designation_store(self) -> Any:
        from src.service.analysis_store import AnalysisStore

        store = AnalysisStore(os.path.join(self._tmp.name, "designation", "video_cache.sqlite3"))
        self._designation_stores.append(store)
        return store

    def _run_designated(
        self, store: Any, *, result_policy: str, keep: bool
    ) -> ItemRow:
        path = self._source("desig.mp4")
        job = self._job(path)
        job = dataclasses.replace(job, encode_designation=True)
        settings = self._settings(
            result_policy=result_policy, keep_encode_designation_separate=keep
        )
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, store=store).run(batch_id)
        return self.history.list_items(batch_id)[0]

    def test_done_in_replace_policy_clears_designation(self) -> None:
        """원본 교체 모드에서 완료하면 유지 설정과 관계없이 지정을 해제"""
        store = self._designation_store()
        store.write_manual_targets(
            {normalize_root_key(self.root): {"desig.mp4": ENCODE_DESIGNATION_KEY}}
        )
        store.write_scale_algorithms({normalize_root_key(self.root): {"desig.mp4": "lanczos"}})
        item = self._run_designated(store, result_policy=RESULT_POLICY_REPLACE, keep=True)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(store.read_manual_targets({}), {})
        self.assertEqual(store.read_scale_algorithms(), {})

    def test_done_in_separate_policy_clears_designation_when_setting_off(self) -> None:
        """별도 폴더에 저장 모드에서 유지 설정이 꺼져 있으면 완료 뒤 지정을 해제"""
        store = self._designation_store()
        store.write_manual_targets(
            {normalize_root_key(self.root): {"desig.mp4": ENCODE_DESIGNATION_KEY}}
        )
        item = self._run_designated(store, result_policy=RESULT_POLICY_SEPARATE, keep=False)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(store.read_manual_targets({}), {})

    def test_done_in_separate_policy_keeps_designation_when_setting_on(self) -> None:
        """별도 폴더에 저장 모드에서 유지 설정을 켜면 완료 뒤에도 지정이 남음"""
        store = self._designation_store()
        store.write_manual_targets(
            {normalize_root_key(self.root): {"desig.mp4": ENCODE_DESIGNATION_KEY}}
        )
        store.write_scale_algorithms({normalize_root_key(self.root): {"desig.mp4": "lanczos"}})
        item = self._run_designated(store, result_policy=RESULT_POLICY_SEPARATE, keep=True)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(
            store.read_manual_targets({}),
            {normalize_root_key(self.root): {"desig.mp4": ENCODE_DESIGNATION_KEY}},
        )
        self.assertEqual(
            store.read_scale_algorithms(),
            {normalize_root_key(self.root): {"desig.mp4": "lanczos"}},
        )

    def test_non_designated_job_never_touches_designations(self) -> None:
        """지정 없는 일반 항목 완료는 직접 지정을 건드리지 않음"""
        store = self._designation_store()
        store.write_manual_targets(
            {normalize_root_key(self.root): {"desig.mp4": "720p"}}
        )
        path = self._source("plain.mp4")
        settings = self._settings(result_policy=RESULT_POLICY_REPLACE)
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        self._runner(settings, store=store).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(
            store.read_manual_targets({}),
            {normalize_root_key(self.root): {"desig.mp4": "720p"}},
        )


class TestOutputHistoryIntegration(_ServiceCase):
    """완료 시 인코딩 이력과 태그 이름 이력 기록, 미완료 미기록, 이전 태그 이름 제거를 검증"""

    def test_done_records_fingerprint_and_retry_replace_pending_records_too(self) -> None:
        from src.core.encode.encode_fingerprint import compute_encode_fingerprint
        from src.service.encode.encode_output_history import EncodeOutputHistory

        path = self._source("done.mp4")
        self._run_one(path, self._settings())
        out_hist = EncodeOutputHistory(os.path.join(self._tmp.name, "video_cache.sqlite3"), sleep=lambda _s: None)
        try:
            fp = compute_encode_fingerprint(path)
            self.assertEqual(out_hist.match_fingerprints({path: fp.size}), {path})
            self.assertEqual(out_hist.list_tag_names(), ("re_encoded",))
        finally:
            out_hist.close()

        # 실패/폐기 경로는 이력을 늘리지 않음
        bad = self._source("discard.mp4")
        self._run_one(bad, self._settings(), encoder=_FakeEncoder(output_bytes=SOURCE_BYTES))
        out_hist2 = EncodeOutputHistory(os.path.join(self._tmp.name, "video_cache.sqlite3"), sleep=lambda _s: None)
        try:
            self.assertEqual(len(out_hist2.find_by_size(fp.size)), 1)
        finally:
            out_hist2.close()

    def test_retry_replace_pending_records_output_history_and_previous_tag_names_are_stripped(self) -> None:
        from src.core.encode.encode_fingerprint import compute_encode_fingerprint
        from src.core.mp4_xtra import XTRA_KEYWORDS_NAME, read_mp4_xtra_items, text_item, write_mp4_xtra
        from src.service.encode.encode_output_history import EncodeOutputHistory

        # 1. 교체 대기 항목을 retry_replace_pending으로 완료 시 이력 기록 확인
        path = self._source("pending.mp4")
        batch_id = create_batch(self.history, self._settings(), self.root, [self._job(path)])
        archive = os.path.join(self.root, "_원본보관", "pending.mp4")
        os.makedirs(os.path.dirname(archive), exist_ok=True)
        os.replace(path, archive)
        part = path + ".part"
        with open(part, "wb") as handle:
            ftyp = struct.pack(">I4s", 12, b"ftyp") + b"isom"
            mdat = struct.pack(">I4s", 40, b"mdat") + (b"x" * 32)
            moov = struct.pack(">I4s", 8, b"moov")
            handle.write(ftyp + mdat + moov)
        self.history.update_item(
            batch_id,
            path,
            {"state": EncodeState.REPLACE_PENDING, "part_path": part, "output_path": path, "archive_path": archive},
        )
        self._runner(self._settings()).retry_replace_pending(batch_id)

        out_hist = EncodeOutputHistory(os.path.join(self._tmp.name, "video_cache.sqlite3"), sleep=lambda _s: None)
        try:
            fp = compute_encode_fingerprint(path)
            self.assertEqual(out_hist.match_fingerprints({path: fp.size}), {path})
            # 이전 태그 이름 이력에 old_tag 등록
            out_hist.record_tag_name("old_tag")
        finally:
            out_hist.close()

        # 2. old_tag가 붙은 MP4를 new_tag로 인코딩하면 old_tag가 제거되고 new_tag만 남음
        src2 = self._source("retag.mp4")
        with open(src2, "wb") as handle:
            handle.write(
                struct.pack(">I4s", 12, b"ftyp")
                + b"isom"
                + struct.pack(">I4s", 1000, b"mdat")
                + (b"s" * 992)
                + struct.pack(">I4s", 8, b"moov")
            )
        write_mp4_xtra(src2, [text_item(XTRA_KEYWORDS_NAME, ["old_tag", "사용자태그"])])
        import dataclasses

        settings2 = dataclasses.replace(self._settings(), encode_tag_name="new_tag")
        self._run_one(src2, settings2)
        items = {it.name: it for it in read_mp4_xtra_items(src2)}
        self.assertEqual(items[XTRA_KEYWORDS_NAME].texts(), ["사용자태그", "new_tag"])


class TestSavingSamplePrediction(_ServiceCase):
    """절약 목적 항목은 본 인코딩 전 샘플 예측을 거쳐 폐기하거나 예측 크기를 기록"""

    def test_prediction_over_discard_factor_discards_without_encoding(self) -> None:
        path = self._source()
        encoder = _FakeEncoder(sample_bytes=10)
        item = self._run_one(path, self._settings(), encoder=encoder)
        self.assertIs(item.state, EncodeState.DISCARDED)
        self.assertEqual(item.reason, SAMPLE_PREDICT_REASON)
        self.assertEqual(encoder.main_calls, [])
        # 5구간 x 10바이트 x (600초 / 10초) = 3,000바이트
        self.assertEqual(item.sample_predicted_bytes, 3000)
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)
        self.assertFalse(os.path.exists(path + ".part"))

    def test_prediction_below_factor_completes_and_records_prediction(self) -> None:
        path = self._source()
        item = self._run_one(path, self._settings(), encoder=_FakeEncoder(sample_bytes=1))
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(item.sample_predicted_bytes, 300)

    def test_sample_failure_proceeds_without_prediction(self) -> None:
        path = self._source()
        encoder = _FakeEncoder(returncode=lambda args: 1 if os.path.basename(args[-1]).startswith("seg_") else 0)
        item = self._run_one(path, self._settings(), encoder=encoder)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIsNone(item.sample_predicted_bytes)
        self.assertEqual(len(encoder.main_calls), 1)

    def test_partial_sample_failure_proceeds_without_prediction(self) -> None:
        path = self._source()
        encoder = _FakeEncoder(
            returncode=lambda args: 1 if os.path.basename(args[-1]) == "seg_0.mp4" else 0
        )
        item = self._run_one(path, self._settings(), encoder=encoder)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIsNone(item.sample_predicted_bytes)

    def test_process_priority_from_settings_reaches_every_sample_process(self) -> None:
        """EncodeSettings 우선순위가 사전 예측 샘플과 본 인코딩 프로세스에 모두 적용되는지 검증"""
        path = self._source()
        settings = dataclasses.replace(self._settings(), process_priority="below_normal")
        encoder = _FakeEncoder(sample_bytes=1)
        item = self._run_one(path, settings, encoder=encoder)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertTrue(encoder.priorities)
        self.assertEqual(set(encoder.priorities), {"below_normal"})

    def test_sample_phase_events_precede_main_phase(self) -> None:
        """샘플 예측 구간 이벤트 뒤에 본 인코딩 단계 이벤트가 나가는지 검증"""
        path = self._source()
        self._run_one(path, self._settings(), encoder=_FakeEncoder(sample_bytes=1))
        phases: list[TuningPhase] = []
        for event in self.events:
            if event.phase is not None:
                phases.append(event.phase)
        sample_indexes = [i for i, phase in enumerate(phases) if phase.stage == PHASE_SAMPLE_PREDICT]
        main_indexes = [i for i, phase in enumerate(phases) if phase.stage == PHASE_MAIN]
        self.assertEqual(len(sample_indexes), 6)
        self.assertEqual([phases[i].segment_done for i in sample_indexes], [0, 1, 2, 3, 4, 5])
        self.assertTrue(main_indexes)
        self.assertLess(max(sample_indexes), min(main_indexes))


class TestSavingQualityAdjustmentFlow(_ServiceCase):
    """절약 목적 사전 예측 초과 시 품질값 자동 조정이 본 인코딩 인자와 결과 사유에 반영되는지 검증"""

    # - 600초 영상에서 예측 영상 스트림이 이 비트레이트가 되도록 구간당 바이트를 맞춤(kbps = 구간 바이트 x 0.004)
    _OVERSHOOT_KBPS: int = 2500
    _CAPPED_KBPS: int = 6000
    _TARGET_KBPS: float = 2000.0
    # - 예측 전체 크기가 폐기 기준을 넘지 않도록 충분히 큰 원본
    _SOURCE_SIZE_BYTES: int = 600_000_000

    def _segment_bytes(self, kbps: int) -> int:
        """목표 예측 비트레이트에 맞는 구간당 샘플 바이트 수"""
        return round(kbps / 0.004)

    def _job_with_target(self, path: str, target: float) -> EncodeJob:
        return dataclasses.replace(self._job(path), corrected_target_kbps=target)

    def _run_job(self, job: EncodeJob, encoder: _FakeEncoder | None = None) -> ItemRow:
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, encoder=encoder).run(batch_id)
        return self.history.list_items(batch_id)[0]

    @staticmethod
    def _quality_arg(args: Sequence[str]) -> float:
        """FFmpeg 인자에서 실제로 넘긴 품질값 추출"""
        for index, token in enumerate(args):
            if token.startswith("-crf") or token.startswith("-cq"):
                return float(args[index + 1])
        raise AssertionError(f"품질값 인자가 없습니다: {args}")

    def test_prediction_within_tolerance_keeps_quality(self) -> None:
        """예측 비트레이트가 보정 목표의 허용 배수 안이면 품질값과 사유를 바꾸지 않음"""
        path = self._source(size=self._SOURCE_SIZE_BYTES)
        encoder = _FakeEncoder(sample_bytes=1)
        item = self._run_job(self._job_with_target(path, 1_000_000.0), encoder)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIsNone(item.tuned_quality)
        self.assertNotIn("품질값 자동 조정", item.reason)
        # libx264는 기준 척도 22.0을 자체 CRF로 매핑하므로 기준값 자체가 아님
        self.assertLess(self._quality_arg(encoder.main_calls[0]), 22.0)

    def test_prediction_over_tolerance_raises_quality_for_main_encode(self) -> None:
        """예측이 목표를 넘으면 계산한 품질값을 본 인코딩 인자와 결과 사유에 반영"""
        path = self._source(size=self._SOURCE_SIZE_BYTES)
        encoder = _FakeEncoder(sample_bytes=self._segment_bytes(self._OVERSHOOT_KBPS))
        item = self._run_job(self._job_with_target(path, self._TARGET_KBPS), encoder)
        self.assertIs(item.state, EncodeState.DONE)
        assert item.tuned_quality is not None
        self.assertGreater(item.tuned_quality, 22.0)
        self.assertLess(item.tuned_quality, 22.0 + PROTECT_CQ_DELTA_MAX)
        self.assertIn("품질값 자동 조정", item.reason)
        expected = adjust_saving_quality(
            quality=22.0,
            predicted_video_kbps=float(self._OVERSHOOT_KBPS),
            corrected_target_kbps=self._TARGET_KBPS,
            baseline_quality=22.0,
            encoder="libx264",
        )
        self.assertEqual(item.tuned_quality, expected)

    def test_configured_delta_max_zero_keeps_quality(self) -> None:
        """배치의 품질값 자동 조절 한도가 0이면 사전 예측 초과에도 품질값을 올리지 않는지 검증"""
        path = self._source(size=self._SOURCE_SIZE_BYTES)
        job = self._job_with_target(path, self._TARGET_KBPS)
        settings = dataclasses.replace(self._settings(), protect_cq_delta_max=0.0)
        batch_id = create_batch(self.history, settings, self.root, [job])
        encoder = _FakeEncoder(sample_bytes=self._segment_bytes(self._CAPPED_KBPS))
        self._runner(settings, encoder=encoder).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIsNone(item.tuned_quality)
        self.assertNotIn("품질값 자동 조정", item.reason)

    def test_adjustment_stops_at_baseline_delta_max(self) -> None:
        """아주 큰 초과라도 기준 품질값 + 한도에서 멈춤"""
        path = self._source(size=self._SOURCE_SIZE_BYTES)
        encoder = _FakeEncoder(sample_bytes=self._segment_bytes(self._CAPPED_KBPS))
        item = self._run_job(self._job_with_target(path, self._TARGET_KBPS), encoder)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(item.tuned_quality, 22.0 + PROTECT_CQ_DELTA_MAX)

    def test_protect_preset_quality_is_not_raised_beyond_baseline_delta_max(self) -> None:
        """작업 품질값이 이미 기준+한도면 사전 예측이 더 올리지 않는지 검증"""
        path = self._source(size=self._SOURCE_SIZE_BYTES)
        job = dataclasses.replace(
            self._job_with_target(path, self._TARGET_KBPS),
            quality=22.0 + PROTECT_CQ_DELTA_MAX,
            baseline_quality=22.0,
        )
        encoder = _FakeEncoder(sample_bytes=self._segment_bytes(self._CAPPED_KBPS))
        item = self._run_job(job, encoder)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIsNone(item.tuned_quality)
        self.assertNotIn("품질값 자동 조정", item.reason)
        expect_mapped = 0.45 * (22.0 + PROTECT_CQ_DELTA_MAX) + 9.45
        self.assertAlmostEqual(self._quality_arg(encoder.main_calls[0]), expect_mapped, places=1)

    def test_reason_line_starts_from_quality_before_adjustment(self) -> None:
        """사유 줄은 조정 전 작업 품질값에서 시작하고 상한은 기준 품질값 기준인지 검증"""
        path = self._source(size=self._SOURCE_SIZE_BYTES)
        job = dataclasses.replace(
            self._job_with_target(path, self._TARGET_KBPS), quality=24.0, baseline_quality=22.0
        )
        encoder = _FakeEncoder(sample_bytes=self._segment_bytes(self._CAPPED_KBPS))
        item = self._run_job(job, encoder)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(item.tuned_quality, 22.0 + PROTECT_CQ_DELTA_MAX)
        self.assertEqual(
            item.reason,
            format_saving_adjustment(24.0, 22.0 + PROTECT_CQ_DELTA_MAX),
        )

    def test_keyframe_fix_purpose_is_not_adjusted(self) -> None:
        """키프레임 교정 목적은 사전 예측 경로를 타지 않아 이 규칙으로 품질값을 바꾸지 않음"""
        path = self._source(size=self._SOURCE_SIZE_BYTES)
        job = dataclasses.replace(
            self._job_with_target(path, self._TARGET_KBPS), purpose=GatePurpose.KEYFRAME_FIX
        )
        encoder = _FakeEncoder(sample_bytes=self._segment_bytes(self._CAPPED_KBPS))
        item = self._run_job(job, encoder)
        self.assertIs(item.state, EncodeState.DONE)
        # - 키프레임 교정 품질 시험 경로는 사전 예측이 아니라 품질 시험 사유를 남김
        self.assertNotIn("사전 예측 초과", item.reason)

    def test_adjustment_that_still_exceeds_discard_factor_is_discarded(self) -> None:
        """조정 뒤에도 예측 전체 크기가 폐기 기준을 넘으면 본 인코딩 없이 폐기"""
        path = self._source()
        job = self._job_with_target(path, 1.0)
        encoder = _FakeEncoder(sample_bytes=self._segment_bytes(self._CAPPED_KBPS))
        item = self._run_job(job, encoder)
        self.assertIs(item.state, EncodeState.DISCARDED)
        self.assertEqual(item.reason, SAMPLE_PREDICT_REASON)
        self.assertEqual(encoder.main_calls, [])


class _FakePreciseTuner:
    """정밀 결정 실행을 흉내 내는 대체 실행기. 호출 기록과 확정 값, 취소 여부를 돌려줌"""

    def __init__(
        self,
        *,
        adopted: float | None = None,
        converged: bool = True,
        cancel: threading.Event | None = None,
        decision: str = "",
        maxrate_kbps: int | None = None,
    ) -> None:
        self.calls: list[int] = []
        self._adopted: float | None = adopted
        self._converged: bool = converged
        self._cancel: threading.Event | None = cancel
        self._decision: str = decision
        self._maxrate_kbps: int | None = maxrate_kbps

    def __call__(self, batch_id: int, job: EncodeJob, plan: Any) -> Any:
        self.calls.append(batch_id)
        if self._cancel is not None:
            self._cancel.set()
            return None
        previous = job.quality
        adopted = previous if self._adopted is None else self._adopted
        reason = (
            f"품질값 정밀 결정: {previous:.1f} -> {adopted:.1f} (품질값 {adopted:.1f} 확인 (정밀 시험 2회))"
        )
        return PreciseTuneOutcome(
            result=TuneResult(best_quality=adopted, probes=(), converged=self._converged, reason=REASON_CONVERGED),
            previous_quality=previous,
            adopted_quality=adopted,
            reason=reason,
            decision=self._decision,
            maxrate_kbps=self._maxrate_kbps,
        )


class TestPreciseQualityTuneFlow(_ServiceCase):
    """품질값 정밀 결정 대상 여부와 확정 값 반영, 취소 경로를 확인"""

    def _saving_job(self, path: str, **overrides: Any) -> EncodeJob:
        return dataclasses.replace(self._job(path), **overrides)

    def _run_job(self, job: EncodeJob, *, tuner: Any = None, encoder: _FakeEncoder | None = None) -> ItemRow:
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, encoder=encoder, tuner=tuner).run(batch_id)
        return self.history.list_items(batch_id)[0]

    @staticmethod
    def _quality_arg(args: Sequence[str]) -> float:
        for index, token in enumerate(args):
            if token.startswith("-crf") or token.startswith("-cq"):
                return float(args[index + 1])
        raise AssertionError(f"품질값 인자가 없습니다: {args}")

    def test_job_without_precise_tune_skips_the_phase(self) -> None:
        path = self._source()
        tuner = _FakePreciseTuner(adopted=24.0)
        item = self._run_job(self._saving_job(path), tuner=tuner, encoder=_FakeEncoder(sample_bytes=1))
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(tuner.calls, [])
        self.assertIsNone(item.tuned_quality)

    def test_adopted_quality_reaches_the_main_encode_and_result_reason(self) -> None:
        path = self._source()
        tuner = _FakePreciseTuner(adopted=25.0)
        encoder = _FakeEncoder(sample_bytes=1)
        item = self._run_job(self._saving_job(path, precise_tune=True), tuner=tuner, encoder=encoder)
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(len(tuner.calls), 1)
        self.assertEqual(item.tuned_quality, 25.0)
        self.assertIn("품질값 정밀 결정", item.reason)
        self.assertAlmostEqual(self._quality_arg(encoder.main_calls[0]), 0.45 * 25.0 + 9.45, places=1)

    def test_original_resolution_decision_replaces_scale_and_maxrate(self) -> None:
        """원본 해상도 확정이 본 인코딩 인자에서 scale을 빼고 원본 규격 최대 비트레이트를 씀"""
        path = self._source()
        tuner = _FakePreciseTuner(adopted=26.0, decision=DECISION_KEEP_ORIGINAL, maxrate_kbps=3000)
        encoder = _FakeEncoder(sample_bytes=1)
        job = self._saving_job(
            path,
            precise_tune=True,
            quality=26.0,
            output_size=(1920, 1080),
            scale_filter="scale=1920:1080",
            maxrate_kbps=5400,
            source_width=3840,
            source_height=2160,
            original_target_kbps=2000.0,
        )
        item = self._run_job(job, tuner=tuner, encoder=encoder)
        self.assertIs(item.state, EncodeState.DONE)
        args = encoder.main_calls[0]
        self.assertFalse(any("scale=" in token for token in args))
        self.assertIn("3000k", args)
        self.assertNotIn("5400k", args)
        self.assertEqual(item.reason, "품질값 정밀 결정: 26.0 -> 26.0 (품질값 26.0 확인 (정밀 시험 2회))")

    def test_original_resolution_decision_carries_the_updated_maxrate_to_the_main_phase_event(self) -> None:
        """원본 해상도 확정 뒤 본 인코딩 단계 이벤트의 최대 비트레이트가 바뀐 상한(3000)을 싣는지 검증

        - 진행 카드 그래프가 배치 시작 때의 5400을 계속 그리지 않도록 하는 계약
        """
        path = self._source()
        tuner = _FakePreciseTuner(adopted=26.0, decision=DECISION_KEEP_ORIGINAL, maxrate_kbps=3000)
        job = self._saving_job(
            path,
            precise_tune=True,
            quality=26.0,
            output_size=(1920, 1080),
            scale_filter="scale=1920:1080",
            maxrate_kbps=5400,
            source_width=3840,
            source_height=2160,
            original_target_kbps=2000.0,
        )
        item = self._run_job(job, tuner=tuner, encoder=_FakeEncoder(sample_bytes=1))
        self.assertIs(item.state, EncodeState.DONE)
        main = [event.phase for event in self.events if event.phase is not None and event.phase.stage == PHASE_MAIN]
        assert main
        self.assertEqual(main[0].maxrate_kbps, 3000)
        self.assertNotIn(5400, [phase.maxrate_kbps for phase in main])

    def test_original_resolution_decision_is_recorded_in_the_job_json(self) -> None:
        """확정한 해상도 판정을 계획 JSON에 남겨 이어서 인코딩할 때 비교를 반복하지 않음"""
        path = self._source()
        tuner = _FakePreciseTuner(adopted=26.0, decision=DECISION_KEEP_ORIGINAL, maxrate_kbps=3000)
        job = self._saving_job(
            path,
            precise_tune=True,
            quality=26.0,
            output_size=(1920, 1080),
            scale_filter="scale=1920:1080",
            maxrate_kbps=5400,
            source_width=3840,
            source_height=2160,
            original_target_kbps=2000.0,
        )
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, encoder=_FakeEncoder(sample_bytes=1), tuner=tuner).run(batch_id)
        row = self.history.list_items(batch_id)[0]
        recorded = job_from_json(row.plan_json)
        self.assertEqual(recorded.downscale_decision, DECISION_KEEP_ORIGINAL)
        self.assertEqual(recorded.output_size, (3840, 2160))
        self.assertIsNone(recorded.scale_filter)
        self.assertEqual(recorded.maxrate_kbps, 3000)
        self.assertEqual(recorded.corrected_target_kbps, 2000.0)

    def test_downscale_decision_is_recorded_and_keeps_the_scaled_plan(self) -> None:
        """축소 유지가 이기면 계획한 축소 출력과 상한을 그대로 쓰고 판정만 기록"""
        path = self._source()
        tuner = _FakePreciseTuner(adopted=26.0, decision=DECISION_KEEP_DOWNSCALE)
        encoder = _FakeEncoder(sample_bytes=1)
        job = self._saving_job(
            path,
            precise_tune=True,
            quality=26.0,
            output_size=(1920, 1080),
            scale_filter="scale=1920:1080",
            maxrate_kbps=5400,
            source_width=3840,
            source_height=2160,
            original_target_kbps=2000.0,
        )
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, encoder=encoder, tuner=tuner).run(batch_id)
        row = self.history.list_items(batch_id)[0]
        args = encoder.main_calls[0]
        self.assertTrue(any("scale=1920:1080" in token for token in args))
        self.assertIn("5400k", args)
        recorded = job_from_json(row.plan_json)
        self.assertEqual(recorded.downscale_decision, DECISION_KEEP_DOWNSCALE)
        self.assertEqual(recorded.output_size, (1920, 1080))
        self.assertEqual(recorded.maxrate_kbps, 5400)

    def test_unmeasurable_comparison_leaves_downscale_decision_empty(self) -> None:
        """원본 규격을 재지 못한 비교는 계획 JSON의 해상도 판정을 비워 이어서 재시도하게 함

        - 확정 판정이 비어 있으면 계획한 축소 옵션과 상한을 그대로 씀
        """
        path = self._source()
        tuner = _FakePreciseTuner(adopted=24.0, decision="")
        encoder = _FakeEncoder(sample_bytes=1)
        job = self._saving_job(
            path,
            precise_tune=True,
            quality=26.0,
            output_size=(1920, 1080),
            scale_filter="scale=1920:1080",
            maxrate_kbps=5400,
            source_width=3840,
            source_height=2160,
            original_target_kbps=2000.0,
            original_quality=26.0,
        )
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, encoder=encoder, tuner=tuner).run(batch_id)
        row = self.history.list_items(batch_id)[0]
        args = encoder.main_calls[0]
        self.assertTrue(any("scale=1920:1080" in token for token in args))
        self.assertIn("5400k", args)
        recorded = job_from_json(row.plan_json)
        self.assertEqual(recorded.downscale_decision, "")
        self.assertEqual(recorded.output_size, (1920, 1080))
        self.assertEqual(recorded.maxrate_kbps, 5400)

    def _tune_options_with(self, settings: EncodeSettings, *, name: str = "clip.mp4") -> list[TuneOptions]:
        """배치 설정으로 실제 정밀 결정 실행기가 탐색 함수에 넘긴 옵션을 모음"""
        captured: list[TuneOptions] = []
        result = TuneResult(best_quality=22.0, probes=(), converged=True, reason=REASON_CONVERGED)

        def _tune(**kwargs: Any) -> TuneResult:
            options: TuneOptions = kwargs["options"]
            captured.append(options)
            return result

        def _build(**kwargs: Any) -> PreciseQualityTuner:
            # - 실제 탐색 대신 옵션만 기록하고, 사용자 캐시와 실제 FFmpeg에는 닿지 않게 함
            return PreciseQualityTuner(
                **kwargs,
                cache=SampleTunerCache(os.path.join(self._tmp.name, "video_cache.sqlite3")),
                tune=_tune,
                scan_black_ratios=lambda _path, _duration: None,
            )

        path = self._source(name)
        job = self._saving_job(path, precise_tune=True)
        batch_id = create_batch(self.history, settings, self.root, [job])
        with mock.patch("src.service.encode.encode_item_execution.PreciseQualityTuner", side_effect=_build):
            self._runner(settings, encoder=_FakeEncoder(sample_bytes=1)).run(batch_id)
        return captured

    def test_settings_roundtrip_thresholds_reach_the_tuner_target(self) -> None:
        """배치 설정의 화질 기준이 실제 정밀 결정 탐색 옵션의 목표로 전달되는지 확인"""
        settings = dataclasses.replace(
            self._settings(),
            roundtrip_vmaf_threshold=99.0,
            roundtrip_ssim_threshold=0.999,
        )
        options = self._tune_options_with(settings)
        self.assertEqual(len(options), 1)
        self.assertEqual(options[0].target, TuneTarget(vmaf_min=99.0, ssim_min=0.999))

    def test_settings_time_budget_reaches_the_tuner(self) -> None:
        """배치 설정의 정밀 결정 제한 시간이 실제 정밀 결정 탐색 옵션 예산으로 전달되는지 확인"""
        settings = dataclasses.replace(self._settings(), precise_tune_time_budget_sec=180.0)
        configured = self._tune_options_with(settings, name="budget.mp4")
        self.assertEqual(len(configured), 1)
        self.assertEqual(configured[0].max_elapsed_sec, 180.0)
        default = self._tune_options_with(self._settings(), name="default.mp4")
        self.assertEqual(len(default), 1)
        self.assertEqual(default[0].max_elapsed_sec, TUNE_TIME_BUDGET_SEC)

    def test_keyframe_fix_purpose_never_calls_the_tuner(self) -> None:
        path = self._source()
        tuner = _FakePreciseTuner(adopted=25.0)
        job = self._saving_job(path, precise_tune=True, purpose=GatePurpose.KEYFRAME_FIX)
        item = self._run_job(job, tuner=tuner, encoder=_FakeEncoder(sample_bytes=1))
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(tuner.calls, [])

    def test_cancel_during_the_phase_returns_the_item_to_pending(self) -> None:
        path = self._source()
        cancel = threading.Event()
        tuner = _FakePreciseTuner(cancel=cancel)
        encoder = _FakeEncoder(sample_bytes=1)
        item = self._run_job(self._saving_job(path, precise_tune=True), tuner=tuner, encoder=encoder)
        self.assertIs(item.state, EncodeState.PENDING)
        self.assertEqual(encoder.main_calls, [])
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)

    def test_precise_phase_events_precede_sample_prediction(self) -> None:
        """실제 정밀 결정 실행기가 낸 단계 이벤트가 사전 예측과 본 인코딩보다 먼저 나가는지 검증"""
        path = self._source()
        result = TuneResult(
            best_quality=25.0,
            probes=(QualityProbe(quality=25.0, vmaf=98.2, ssim=0.998),),
            converged=True,
            reason=REASON_CONVERGED,
        )

        def _tune(**kwargs: Any) -> TuneResult:
            on_probe = kwargs["options"].on_probe
            if on_probe is not None:
                on_probe(1, 4, 25.0)
            return result

        runner = EncodeRunner(
            self.history,
            self._settings(),
            probe=_FakeProbe(),
            process_factory=_FakeEncoder(sample_bytes=1).factory,
            on_event=self.events.append,
            cpu_count=1,
        )
        runner.set_precise_tuner(
            PreciseQualityTuner(
                ffmpeg_exec="ffmpeg",
                process_factory=_FakeEncoder(sample_bytes=1).factory,
                abort=threading.Event(),
                emit=self.events.append,
                cache=SampleTunerCache(os.path.join(self._tmp.name, "video_cache.sqlite3")),
                tune=_tune,
            )
        )
        batch_id = create_batch(self.history, self._settings(), self.root, [self._saving_job(path, precise_tune=True)])
        runner.run(batch_id)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)
        stages = [event.phase.stage for event in self.events if event.phase is not None]
        self.assertIn(PHASE_PRECISE_TUNE, stages)
        self.assertLess(stages.index(PHASE_PRECISE_TUNE), stages.index(PHASE_SAMPLE_PREDICT))
        precise = [event.phase for event in self.events if event.phase is not None and event.phase.stage == PHASE_PRECISE_TUNE]
        assert precise[-1] is not None
        self.assertEqual(precise[-1].precise_quality, 25.0)
        main = [event.phase for event in self.events if event.phase is not None and event.phase.stage == PHASE_MAIN]
        assert main[0] is not None
        self.assertEqual(main[0].precise_quality, 25.0)
        self.assertEqual(main[0].previous_quality, 22.0)


class TestQualityDisplayConsistency(_ServiceCase):
    """정밀 결정과 사전 예측으로 품질값이 바뀔 때 진행 이벤트, 사유, 출력 태그가 같은 값을 가리키는지 검증"""

    _SOURCE_SIZE_BYTES: int = 600_000_000
    _TARGET_KBPS: float = 2000.0
    # - 23.0에서 사전 예측 조정이 25.0으로 올라가는 예측 비트레이트
    _PREDICTION_KBPS: int = 2515

    def _segment_bytes(self, kbps: int) -> int:
        """목표 예측 비트레이트에 맞는 구간당 샘플 바이트 수"""
        return round(kbps / 0.004)

    def _run_saving(self, path: str, *, encoder: _FakeEncoder, tuner: Any) -> ItemRow:
        job = dataclasses.replace(
            self._job(path), precise_tune=True, corrected_target_kbps=self._TARGET_KBPS
        )
        batch_id = create_batch(self.history, self._settings(), self.root, [job])
        self._runner(self._settings(), encoder=encoder, tuner=tuner).run(batch_id)
        return self.history.list_items(batch_id)[0]

    def test_main_phase_event_and_reason_start_from_post_precise_quality(self) -> None:
        """품질값 22 -> 23(정밀 결정) 뒤 사전 예측 23 -> 25가 이벤트와 사유에 23에서 시작해 보이는지 검증"""
        path = self._source(size=self._SOURCE_SIZE_BYTES)
        encoder = _FakeEncoder(sample_bytes=self._segment_bytes(self._PREDICTION_KBPS))
        item = self._run_saving(path, encoder=encoder, tuner=_FakePreciseTuner(adopted=23.0))
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(item.tuned_quality, 25.0)
        self.assertTrue(item.reason.endswith(format_saving_adjustment(23.0, 25.0)), item.reason)

        main = [event.phase for event in self.events if event.phase is not None and event.phase.stage == PHASE_MAIN]
        assert main[0] is not None
        self.assertEqual(main[0].baseline_quality, 23.0)
        self.assertEqual(main[0].current_quality, 25.0)
        self.assertEqual(main[0].adjusted_quality, 25.0)
        self.assertEqual(main[0].precise_quality, 23.0)

    def test_output_tag_quality_follows_precise_and_prediction_changes(self) -> None:
        """정밀 결정과 사전 예측이 바꾼 품질값이 출력 태그 상세 값 q=에 반영되는지 검증"""
        path = self._source("clip.mkv", size=self._SOURCE_SIZE_BYTES)
        encoder = _FakeEncoder(sample_bytes=self._segment_bytes(self._PREDICTION_KBPS))
        item = self._run_saving(path, encoder=encoder, tuner=_FakePreciseTuner(adopted=23.0))
        self.assertIs(item.state, EncodeState.DONE)
        tag_args = [
            args[index + 1]
            for args in encoder.main_calls
            for index, token in enumerate(args)
            if token == "-metadata"
        ]
        details = [value for value in tag_args if value.startswith("VIDEO_SCRIPTS_ENCODE=")]
        self.assertEqual(len(details), 1)
        self.assertIn(";q=25.0;", details[0])
        self.assertNotIn(";q=22.0;", details[0])

    def test_pass_reason_keeps_tag_notice_and_tuning_reason(self) -> None:
        """완료 사유가 태그 미기록 안내와 품질값 조정 사유를 함께 남기는지 검증"""
        path = self._source(size=self._SOURCE_SIZE_BYTES)
        encoder = _FakeEncoder(sample_bytes=self._segment_bytes(self._PREDICTION_KBPS))
        with mock.patch(
            "src.service.encode.encode_tag_io.write_mp4_xtra",
            return_value=mock.Mock(applied=False, reason="moov가 파일 끝이 아님"),
        ):
            item = self._run_saving(path, encoder=encoder, tuner=_FakePreciseTuner(adopted=23.0))
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIn(TAG_NOT_RECORDED, item.reason)
        self.assertIn(format_saving_adjustment(23.0, 25.0), item.reason)

    def test_pass_surge_reason_keeps_downgrade_and_tag_notice(self) -> None:
        """급증 상한을 넘어 배치한 결과 사유가 급증 폭, 8비트 안내, 태그 안내를 모두 남기는지 검증"""
        source = _layout(codec="hevc")
        source["streams"][0]["pix_fmt"] = "yuv420p10le"
        source["streams"][0]["color_transfer"] = "bt709"
        path = self._source("clip.mkv")
        job = dataclasses.replace(self._job(path), purpose=GatePurpose.TRANSFORM)
        settings = self._settings(result_policy=RESULT_POLICY_ARCHIVE, container_policy=CONTAINER_POLICY_MP4)
        batch_id = create_batch(self.history, settings, self.root, [job])
        encoder = _FakeEncoder(output_bytes=int(SOURCE_BYTES * 1.4))
        with mock.patch(
            "src.service.encode.encode_tag_io.write_mp4_xtra",
            return_value=mock.Mock(applied=False, reason="moov가 파일 끝이 아님"),
        ):
            self._runner(
                settings, probe=_FakeProbe(source=source), encoder=encoder,
            ).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertTrue(is_transform_surge_reason(item.reason), item.reason)
        self.assertIn(TEN_BIT_H264_DOWNGRADE_REASON, item.reason)
        self.assertIn(TAG_NOT_RECORDED, item.reason)


PROGRESS_STEP_SEC: float = 6.0
PROGRESS_BLOCKS: int = 20
CLOCK_START_SEC: float = 100.0


class _ProgressEncoder(_FakeEncoder):
    """진행 줄을 종료 대기 시점에 흘려 조기 중단 경로를 재현하는 가짜

    - 원본 이름별 추정 크기 배수를 받음. 추정 크기는 SOURCE_BYTES x 배수로 일정
    - out_time_available이 False이면 out_time을 N/A로 흘림(MKV, 커버 MP4와 같은 상태)
    - exit_zero_on_cancel이 True이면 중단 요청 뒤에도 종료 코드 0으로 끝남(요청과 정상 종료의 경쟁)
    - 진행 줄은 실행기 잠금을 잡지 않은 wait에서 흘림(시작 중에 흘리면 실행기 잠금과 겹침)
    """

    def __init__(
        self,
        *,
        factors: dict[str, float],
        clock_box: list[float],
        on_block: Callable[[int], None] | None = None,
        output_bytes: int = OUTPUT_BYTES,
        sample_bytes: int = 0,
        out_time_available: bool = True,
        exit_zero_on_cancel: bool = False,
    ) -> None:
        super().__init__(output_bytes=output_bytes, sample_bytes=sample_bytes)
        self.factors: dict[str, float] = factors
        self.clock_box: list[float] = clock_box
        self.on_block: Callable[[int], None] | None = on_block
        self.out_time_available: bool = out_time_available
        self.exit_zero_on_cancel: bool = exit_zero_on_cancel

    def factory(self, args: Sequence[str], on_line: Any) -> "_ProgressProcess":
        return _ProgressProcess(self, list(args), on_line)


class _ProgressProcess(_FakeProcess):
    def __init__(self, owner: _ProgressEncoder, args: list[str], on_line: Any) -> None:
        super().__init__(owner, args)
        self._progress_encoder: _ProgressEncoder = owner
        self._on_line: Any = on_line

    def _factor(self) -> float:
        names = {os.path.basename(arg) for arg in self._args}
        return next(factor for name, factor in self._progress_encoder.factors.items() if name in names)

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        if os.path.basename(self._args[-1]).startswith("seg_"):
            return super().wait(timeout)
        owner = self._progress_encoder
        factor = self._factor()
        for block in range(1, PROGRESS_BLOCKS + 1):
            if owner.on_block is not None:
                owner.on_block(block)
            if self._cancelled:
                break
            elapsed = block * PROGRESS_STEP_SEC
            owner.clock_box[0] = CLOCK_START_SEC + elapsed
            progress = elapsed / DURATION_SEC
            size = int(factor * SOURCE_BYTES * progress)
            out_time_line = f"out_time_us={int(elapsed * 1_000_000)}" if owner.out_time_available else "out_time_us=N/A"
            for line in (f"total_size={size}", out_time_line, "progress=continue"):
                self._on_line(line)
        if self._cancelled and owner.exit_zero_on_cancel:
            return ProcessOutcome(returncode=0, cancelled=True, stderr_tail=())
        return super().wait(timeout)


class TestEarlyStop(_ServiceCase):
    """절약 목적 항목의 조기 중단: 해당 항목만 중지, 원본 무변경, CPU 재시도 없음, 재실행 제외"""

    def _progress_runner(self, encoder: _ProgressEncoder, clock_box: list[float], settings: EncodeSettings) -> EncodeRunner:
        return EncodeRunner(
            self.history,
            settings,
            probe=_FakeProbe(),
            process_factory=encoder.factory,
            on_event=self.events.append,
            cpu_count=1,
            clock=lambda: clock_box[0],
        )

    def _jobs(self, *specs: tuple[str, GatePurpose]) -> list[EncodeJob]:
        return [dataclasses.replace(self._job(self._source(name)), purpose=purpose) for name, purpose in specs]

    def test_saving_item_over_margin_is_discarded_early_and_other_items_continue(self) -> None:
        """추정 크기가 여유 배수 이상인 절약 항목만 중지하고, 같은 배치의 다른 항목은 끝까지 인코딩"""
        clock_box = [CLOCK_START_SEC]
        encoder = _ProgressEncoder(factors={"a.mp4": 1.5, "b.mp4": 1.1}, clock_box=clock_box)
        settings = self._settings()
        jobs = self._jobs(("a.mp4", GatePurpose.SAVING), ("b.mp4", GatePurpose.SAVING))
        batch_id = create_batch(self.history, settings, self.root, jobs)
        self._progress_runner(encoder, clock_box, settings).run(batch_id)
        items = {os.path.basename(i.source_path): i for i in self.history.list_items(batch_id)}
        early = items["a.mp4"]
        self.assertIs(early.state, EncodeState.DISCARDED)
        self.assertEqual(early.reason, EARLY_STOP_REASON)
        assert early.early_stop_progress is not None
        self.assertGreaterEqual(early.early_stop_progress, EARLY_STOP_MIN_PROGRESS)
        self.assertGreaterEqual(early.early_stop_estimate_bytes or 0, int(SOURCE_BYTES * EARLY_STOP_MARGIN))
        self.assertFalse(os.path.exists(os.path.join(self.root, "a.mp4.part")))
        self.assertEqual(os.path.getsize(os.path.join(self.root, "a.mp4")), SOURCE_BYTES)
        self.assertIs(items["b.mp4"].state, EncodeState.DONE)
        self.assertIsNone(items["b.mp4"].early_stop_progress)

    def test_early_stopped_item_is_not_retried_on_cpu_and_not_run_again(self) -> None:
        """조기 중단 뒤 CPU 디코딩 재시도를 하지 않고, 다시 실행해도 폐기 항목은 대상이 아님"""
        clock_box = [CLOCK_START_SEC]
        encoder = _ProgressEncoder(factors={"a.mp4": 1.5}, clock_box=clock_box)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, self._jobs(("a.mp4", GatePurpose.SAVING)))
        self._progress_runner(encoder, clock_box, settings).run(batch_id)
        self.assertEqual(len(encoder.main_calls), 1)
        again = _ProgressEncoder(factors={"a.mp4": 1.5}, clock_box=clock_box)
        self._progress_runner(again, clock_box, settings).run(batch_id)
        self.assertEqual(again.calls, [])
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DISCARDED)

    def test_estimate_below_margin_completes_normally(self) -> None:
        """추정 크기가 여유 배수보다 작으면 중단하지 않고 끝까지 인코딩"""
        clock_box = [CLOCK_START_SEC]
        encoder = _ProgressEncoder(factors={"a.mp4": 1.1}, clock_box=clock_box)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, self._jobs(("a.mp4", GatePurpose.SAVING)))
        self._progress_runner(encoder, clock_box, settings).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIsNone(item.early_stop_progress)
        self.assertIsNone(item.early_stop_estimate_bytes)

    def test_keyframe_fix_purpose_is_never_stopped_early(self) -> None:
        """절약 목적이 아니면(KF 교정) 추정 크기가 커도 조기 중단하지 않음"""
        clock_box = [CLOCK_START_SEC]
        encoder = _ProgressEncoder(factors={"a.mp4": 1.5}, clock_box=clock_box)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, self._jobs(("a.mp4", GatePurpose.KEYFRAME_FIX)))
        self._progress_runner(encoder, clock_box, settings).run(batch_id)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)

    def test_paused_item_is_not_judged(self) -> None:
        """일시중지 중에는 판정하지 않고, 재개 뒤 끝까지 인코딩"""
        clock_box = [CLOCK_START_SEC]
        encoder = _ProgressEncoder(factors={"a.mp4": 1.5}, clock_box=clock_box)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, self._jobs(("a.mp4", GatePurpose.SAVING)))
        runner = self._progress_runner(encoder, clock_box, settings)
        runner.pause_all()
        runner.run(batch_id)
        runner.resume_all()
        self.assertGreaterEqual(encoder.paused, 1)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)

    def test_user_cancel_before_stop_returns_item_to_pending(self) -> None:
        """사용자 즉시 중지가 먼저 오면 조기 중단 대신 대기 상태로 되돌림"""
        clock_box = [CLOCK_START_SEC]
        runner_holder: list[EncodeRunner] = []

        def cancel_at_first_block(block: int) -> None:
            if block == 1:
                runner_holder[0].cancel_all()

        encoder = _ProgressEncoder(factors={"a.mp4": 1.5}, clock_box=clock_box, on_block=cancel_at_first_block)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, self._jobs(("a.mp4", GatePurpose.SAVING)))
        runner = self._progress_runner(encoder, clock_box, settings)
        runner_holder.append(runner)
        runner.run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.PENDING)
        self.assertIsNone(item.early_stop_progress)

    def test_accepted_request_with_zero_exit_goes_through_normal_gate(self) -> None:
        """중단 요청이 수락됐어도 프로세스가 종료 코드 0으로 끝나면 조기 중단 폐기가 아니라 일반 사후 검증으로 보냄"""
        clock_box = [CLOCK_START_SEC]
        encoder = _ProgressEncoder(factors={"a.mp4": 1.5}, clock_box=clock_box, exit_zero_on_cancel=True)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, self._jobs(("a.mp4", GatePurpose.SAVING)))
        self._progress_runner(encoder, clock_box, settings).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertNotEqual(item.reason, EARLY_STOP_REASON)
        self.assertIsNone(item.early_stop_progress)
        self.assertIsNotNone(item.output_path)
        self.assertTrue(os.path.exists(item.output_path or ""))

    def test_out_time_unavailable_is_never_stopped_early_and_gate_discards_larger_result(self) -> None:
        """out_time이 N/A인 항목은 조기 중단하지 않고 끝까지 인코딩한 뒤, 결과가 원본보다 크면 일반 사후 검증에서 폐기"""
        clock_box = [CLOCK_START_SEC]
        encoder = _ProgressEncoder(
            factors={"a.mp4": 1.5},
            clock_box=clock_box,
            output_bytes=SOURCE_BYTES + 500,
            out_time_available=False,
        )
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, self._jobs(("a.mp4", GatePurpose.SAVING)))
        self._progress_runner(encoder, clock_box, settings).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DISCARDED)
        self.assertEqual(item.reason, "결과가 원본보다 큼")
        self.assertIsNone(item.early_stop_progress)
        self.assertEqual(len(encoder.main_calls), 1)
        self.assertEqual(os.path.getsize(os.path.join(self.root, "a.mp4")), SOURCE_BYTES)


class TestItemControls(_ServiceCase):
    """영상 하나의 일시중지, 재개, 중지가 배치 기록과 장시간 안내에 맞게 동작하는지 검증"""

    def _start_blocked(
        self, path: str, now: list[float]
    ) -> tuple[EncodeRunner, _FakeEncoder, threading.Thread, threading.Event, int]:
        block = threading.Event()
        encoder = _FakeEncoder(block=block)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = self._runner(settings, encoder=encoder, clock=lambda: now[0])
        worker = self.start_runner_thread(runner, batch_id)
        self.assertTrue(encoder.started.wait(timeout=10.0))
        return runner, encoder, worker, block, batch_id

    def test_pause_one_notices_after_the_limit_and_resume_one_restores_the_process(self) -> None:
        path = self._source()
        now = [1000.0]
        runner, encoder, worker, block, batch_id = self._start_blocked(path, now)
        self.assertTrue(runner.pause_one(path))
        self.assertGreaterEqual(encoder.paused, 1)
        self.assertFalse(runner.pause_one(path))
        now[0] += LONG_RUN_NOTICE_SEC + 1.0
        runner.check_long_pause()
        self.assertEqual([e.source_path for e in self.events if e.kind == EVENT_LONG_PAUSE], [path])
        self.assertTrue(runner.resume_one(path))
        self.assertEqual(encoder.suspend_depth, 0)
        self.assertFalse(runner.resume_one(path))
        block.set()
        self.join_runner_thread(worker)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)

    def test_resume_one_is_refused_while_the_whole_batch_is_paused(self) -> None:
        path = self._source()
        now = [1000.0]
        runner, encoder, worker, block, _batch_id = self._start_blocked(path, now)
        runner.pause_all()
        self.assertFalse(runner.pause_one(path))
        self.assertFalse(runner.resume_one(path))
        runner.resume_all()
        self.assertGreaterEqual(encoder.paused, 1)
        self.assertEqual(encoder.suspend_depth, 0)
        block.set()
        self.join_runner_thread(worker)

    def test_cancel_one_returns_the_item_to_pending_and_keeps_the_batch_open(self) -> None:
        path = self._source()
        now = [1000.0]
        runner, _encoder, worker, _block, batch_id = self._start_blocked(path, now)
        runner.cancel_one(path)
        self.join_runner_thread(worker)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.PENDING)
        self.assertFalse(os.path.exists(path + ".part"))
        self.assertIn(batch_id, [row.batch_id for row in self.history.list_open_batches()])

    def test_pause_one_then_pause_all_and_resume_all_leaves_no_suspend_depth(self) -> None:
        """개별 일시중지 뒤 전체 일시중지, 전체 재개를 하면 멈춤 깊이가 0이 되어 영상이 다시 실행되는지 검증"""
        path = self._source()
        now = [1000.0]
        runner, encoder, worker, block, _batch_id = self._start_blocked(path, now)
        try:
            self.assertTrue(runner.pause_one(path))
            runner.pause_all()
            runner.resume_all()
            self.assertEqual(encoder.suspend_depth, 0)
        finally:
            block.set()
            self.join_runner_thread(worker)

    def _run_with_stop_after_on_first_item(self, *, cancel_stop: bool) -> dict[str, EncodeState]:
        """첫 영상 실행 중에 현재 영상 후 중지를 요청하고, 취소 여부에 따라 대기 영상의 최종 상태를 돌려줌"""
        first = self._source("a.mp4")
        second = self._source("b.mp4")
        block = threading.Event()
        encoder = _FakeEncoder(block=block)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(first), self._job(second)])
        runner = self._runner(settings, encoder=encoder, clock=lambda: 1000.0)
        worker = self.start_runner_thread(runner, batch_id)
        try:
            self.assertTrue(encoder.started.wait(timeout=10.0))
            runner.request_stop_after_current()
            if cancel_stop:
                runner.cancel_stop_after_current()
        finally:
            block.set()
            self.join_runner_thread(worker)
        return {row.source_path: row.state for row in self.history.list_items(batch_id)}

    def test_stop_after_without_cancel_leaves_the_waiting_item_pending(self) -> None:
        """현재 영상 후 중지만 하면 아직 시작하지 않은 영상은 대기로 남는지 검증(취소 효과의 기준)"""
        states = self._run_with_stop_after_on_first_item(cancel_stop=False)
        self.assertIs(states[os.path.join(self.root, "b.mp4")], EncodeState.PENDING)

    def test_cancel_stop_after_lets_the_waiting_item_start_and_finish(self) -> None:
        """현재 영상 후 중지 예약을 취소하면 아직 시작하지 않은 영상이 이어서 인코딩되는지 검증"""
        states = self._run_with_stop_after_on_first_item(cancel_stop=True)
        self.assertIs(states[os.path.join(self.root, "b.mp4")], EncodeState.DONE)

    def test_cancel_stop_after_reruns_an_item_skipped_while_another_item_still_runs(self) -> None:
        """현재 영상 후 중지 중 건너뛴 대기 영상이, 다른 영상이 아직 도는 동안 예약을 취소하면 같은 배치 안에서 실행되는지 검증"""
        first = self._source("a.mp4")
        second = self._source("b.mp4")
        third = self._source("c.mp4")
        gates = {"a.mp4.part": threading.Event(), "b.mp4.part": threading.Event()}
        encoder = _FakeEncoder(gates=gates)
        settings = self._settings(concurrent_jobs=2)
        batch_id = create_batch(self.history, settings, self.root, [self._job(p) for p in (first, second, third)])
        skipped = threading.Event()
        runner = _SkipWatchRunner(
            self.history,
            settings,
            watched=third,
            skipped=skipped,
            probe=_FakeProbe(),
            process_factory=encoder.factory,
            on_event=self.events.append,
            cpu_count=1,
            clock=lambda: 1000.0,
        )
        worker = self.start_runner_thread(runner, batch_id)
        try:
            self.assertTrue(encoder.launched.acquire(timeout=10.0))
            self.assertTrue(encoder.launched.acquire(timeout=10.0))
            runner.request_stop_after_current()
            gates["a.mp4.part"].set()
            self.assertTrue(skipped.wait(timeout=10.0))
            runner.cancel_stop_after_current()
        finally:
            gates["b.mp4.part"].set()
            self.join_runner_thread(worker)
        states = {row.source_path: row.state for row in self.history.list_items(batch_id)}
        self.assertIs(states[third], EncodeState.DONE)

    def test_finished_run_cancels_the_long_pause_timer_and_it_does_not_rearm(self) -> None:
        """전체 일시중지 중에 중지로 끝난 실행이 안내 타이머를 취소하고, 뒤늦게 울린 타이머도 다시 켜지 않는지 검증"""
        path = self._source()
        now = [1000.0]
        with mock.patch("threading.Timer") as timer_cls:
            runner, _encoder, worker, block, _batch_id = self._start_blocked(path, now)
            runner.pause_all()
            runner.cancel_all()
            self.join_runner_thread(worker)
            block.set()
            timer_cls.return_value.cancel.assert_called()
            now[0] += LONG_RUN_NOTICE_SEC + 1.0
            callback_args = timer_cls.call_args.kwargs["args"]
            timer_cls.call_args.args[1](*callback_args)
        self.assertEqual(timer_cls.call_count, 1)
        self.assertEqual([e for e in self.events if e.kind == EVENT_LONG_PAUSE], [])


class TestTenBitDowngradeReason(_ServiceCase):
    """10비트 SDR 원본을 H.264로 인코딩한 결과 사유에 재생 호환성 안내가 남는지 검증"""

    @staticmethod
    def _ten_bit_source() -> dict[str, Any]:
        source = _layout(codec="hevc")
        source["streams"][0]["pix_fmt"] = "yuv420p10le"
        source["streams"][0]["color_transfer"] = "bt709"
        return source

    def test_done_reason_mentions_playback_compatibility(self) -> None:
        """10비트 SDR 원본에 H.264를 쓰면 완료 사유에 8비트 유지 이유가 붙음"""
        item = self._run_one(
            self._source(), self._settings(), probe=_FakeProbe(source=self._ten_bit_source())
        )
        self.assertIs(item.state, EncodeState.DONE)
        self.assertIn(TEN_BIT_H264_DOWNGRADE_REASON, item.reason)

    def test_hevc_keeps_ten_bit_without_the_downgrade_reason(self) -> None:
        """HEVC를 고르면 10비트를 유지하므로 완료 사유에 8비트 안내가 없음"""
        settings = dataclasses.replace(self._settings(), encoder="hevc_nvenc")
        item = self._run_one(
            self._source(), settings, probe=_FakeProbe(source=self._ten_bit_source())
        )
        self.assertIs(item.state, EncodeState.DONE)
        self.assertNotIn(TEN_BIT_H264_DOWNGRADE_REASON, item.reason)


class _HwFailThenProgressEncoder(_ProgressEncoder):
    """하드웨어 디코딩 첫 본 인코딩만 실패하고 CPU 재시도는 진행 줄을 흘리는 가짜"""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.hw_failed: bool = False

    def fail_saving_encode(self) -> None:
        """조기 중단 기록 없이 본 인코딩이 실패하도록 입력을 바꿈(다음 배치 검증용)"""
        self.factors = {"a.mp4": 0.0}
        self._returncode = lambda _args: 1

    def factory(self, args: Sequence[str], on_line: Any) -> "_HwFailThenProgressProcess":
        return _HwFailThenProgressProcess(self, list(args), on_line)


class _HwFailThenProgressProcess(_ProgressProcess):
    def __init__(self, owner: _HwFailThenProgressEncoder, args: list[str], on_line: Any) -> None:
        super().__init__(owner, args, on_line)
        self._hw_owner: _HwFailThenProgressEncoder = owner

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        is_sample = os.path.basename(self._args[-1]).startswith("seg_")
        if not is_sample and "-hwaccel" in self._args and not self._hw_owner.hw_failed:
            self._hw_owner.hw_failed = True
            return ProcessOutcome(returncode=1, cancelled=False, stderr_tail=("ffmpeg error",))
        return super().wait(timeout)


class TestCpuDecodeRetry(_ServiceCase):
    """CPU 디코딩 재시도도 첫 시도와 같이 조기 중단을 확인하고 품질 자동 조정 감시를 타는지 검증"""

    def _runner_with(
        self, encoder: _HwFailThenProgressEncoder, clock_box: list[float], *, probe: _FakeProbe | None = None
    ) -> EncodeRunner:
        runner = EncodeRunner(
            self.history,
            self._settings(),
            probe=probe if probe is not None else _FakeProbe(source=_layout(codec="hevc")),
            process_factory=encoder.factory,
            on_event=self.events.append,
            cpu_count=1,
            clock=lambda: clock_box[0],
        )
        self.addCleanup(runner.close_output_history)
        return runner

    def test_cpu_retry_early_stop_discards_the_item_and_consumes_the_record(self) -> None:
        """CPU 재시도 중 조기 중단이면 대기로 되돌리지 않고 폐기하며, 조기 중단 기록도 남기지 않음"""
        clock_box = [CLOCK_START_SEC]
        encoder = _HwFailThenProgressEncoder(factors={"a.mp4": 1.5}, clock_box=clock_box)
        path = self._source("a.mp4")
        job = self._job(path)
        batch_id = create_batch(self.history, self._settings(), self.root, [job])
        runner = self._runner_with(encoder, clock_box)

        runner.run(batch_id)

        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DISCARDED)
        self.assertEqual(item.reason, EARLY_STOP_REASON)
        assert item.early_stop_progress is not None
        self.assertGreaterEqual(item.early_stop_progress, EARLY_STOP_MIN_PROGRESS)
        self.assertEqual(len(encoder.main_calls), 2)
        self.assertIn("-hwaccel", encoder.main_calls[0])
        self.assertNotIn("-hwaccel", encoder.main_calls[1])
        self.assertFalse(os.path.exists(path + ".part"))
        # - 같은 실행기의 같은 원본 경로를 다시 인코딩해도 조기 중단 기록이 남아 있으면 안 됨
        #   기록이 남아 있으면 실패해야 할 다음 항목이 조기 중단 폐기로 끝나므로 두 상태가 갈림
        encoder.fail_saving_encode()
        again = create_batch(self.history, self._settings(), self.root, [job])
        runner.run(again)
        retried = self.history.list_items(again)[0]
        self.assertIs(retried.state, EncodeState.FAILED)
        self.assertNotEqual(retried.reason, EARLY_STOP_REASON)

    def test_cpu_retry_request_with_zero_exit_goes_through_normal_gate(self) -> None:
        """CPU 재시도가 중단 요청을 받았어도 종료 코드 0이면 폐기가 아니라 일반 사후 검증으로 보냄"""
        clock_box = [CLOCK_START_SEC]
        encoder = _HwFailThenProgressEncoder(
            factors={"a.mp4": 1.5}, clock_box=clock_box, exit_zero_on_cancel=True
        )
        path = self._source("a.mp4")
        batch_id = create_batch(self.history, self._settings(), self.root, [self._job(path)])
        self._runner_with(encoder, clock_box).run(batch_id)

        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertNotEqual(item.reason, EARLY_STOP_REASON)
        self.assertTrue(item.decode_retry)

    def test_cpu_retry_goes_through_the_retry_watch(self) -> None:
        """CPU 재시도도 품질 자동 조정 본 인코딩 감시를 그대로 타서 크기 재시도가 실제로 일어나는지 검증"""
        clock_box = [CLOCK_START_SEC]
        encoder = _HwFailThenProgressEncoder(factors={"a.mp4": 8.0}, clock_box=clock_box)
        path = self._source("a.mp4")
        job = dataclasses.replace(
            self._job(path), purpose=GatePurpose.KEYFRAME_FIX, source_duration_sec=100.0
        )
        batch_id = create_batch(self.history, self._settings(), self.root, [job])
        runner = self._runner_with(
            encoder, clock_box, probe=_FakeProbe(source=_layout(codec="hevc"), output_duration_sec=100.0)
        )

        runner.run(batch_id)

        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        # - CPU 재시도가 실제로 일어났는지 확인: 첫 호출은 HW 디코딩으로 실패하고 이후 호출은 CPU로 진행
        self.assertTrue(encoder.hw_failed)
        self.assertGreaterEqual(len(encoder.main_calls), 2)
        self.assertIn("-hwaccel", encoder.main_calls[0])
        self.assertNotIn("-hwaccel", encoder.main_calls[1])
        # - CPU 재시도의 진행 줄이 감시에 닿지 않으면 재시도가 요청되지 않아 0으로 남음
        self.assertGreaterEqual(item.tune_retry_count, 1)


class TestTraceLogging(_ServiceCase):
    """추적 로그: 항목별 단계 줄이 순서대로 남고, 취소와 건너뜀이 사유로 끝남"""

    def _stage_names(self, logs: Any) -> list[str]:
        names: list[str] = []
        for record in logs.records:
            message = record.getMessage()
            if TRACE_PREFIX not in message:
                continue
            names.append(message.split("stage=")[1].split()[0])
        return names

    def test_saving_item_stage_lines_keep_their_order(self) -> None:
        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs:
            self._runner(settings).run(batch_id)
        stages = self._stage_names(logs)
        self.assertEqual(stages[0], "batch")
        self.assertEqual(stages[-1], "batch")
        expected = [
            "item", "precheck", "layout_probe", "plan", "size_predict",
            "main_encode", "tag_write", "output_probe", "gate", "placement",
        ]
        positions = [stages.index(name) for name in expected]
        self.assertEqual(positions, sorted(positions), stages)

    def test_item_start_line_is_the_only_line_with_the_full_source_path(self) -> None:
        path = self._source()
        settings = self._settings(result_policy=RESULT_POLICY_SEPARATE)
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs:
            self._runner(settings).run(batch_id)
        with_path = [record.getMessage() for record in logs.records if f"path={path} " in record.getMessage()]
        self.assertEqual(len(with_path), 1)
        self.assertIn("stage=item ev=start", with_path[0])

    def test_transform_item_runs_quality_tune_before_the_main_encode(self) -> None:
        path = self._source("clip.mkv")
        job = dataclasses.replace(self._job(path), purpose=GatePurpose.TRANSFORM)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [job])
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs:
            self._runner(settings, encoder=_FakeEncoder(output_bytes=SOURCE_BYTES // 2)).run(batch_id)
        stages = self._stage_names(logs)
        self.assertLess(stages.index("quality_tune"), stages.index("main_encode"))
        self.assertEqual(self.history.list_items(batch_id)[0].state, EncodeState.DONE)

    def test_cancelled_item_ends_with_its_state_and_reason(self) -> None:
        path = self._source()
        block = threading.Event()
        encoder = _FakeEncoder(block=block)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = self._runner(settings, encoder=encoder)
        thread = self.start_runner_thread(runner, batch_id)
        self.assertTrue(encoder.started.wait(timeout=10.0))
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs:
            runner.cancel_all()
            self.join_runner_thread(thread)
        tails = [r.getMessage() for r in logs.records if "stage=item ev=end" in r.getMessage()]
        self.assertEqual(len(tails), 1)
        self.assertIn("end=pending", tails[0])
        self.assertIn("sec=", tails[0])

    def test_skipped_item_ends_with_its_reason(self) -> None:
        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs:
            self._runner(settings, probe=_FakeProbe(source=_layout(field_order="tt"))).run(batch_id)
        tails = [r.getMessage() for r in logs.records if "stage=item ev=end" in r.getMessage()]
        self.assertEqual(len(tails), 1)
        self.assertIn("end=skipped", tails[0])
        self.assertIn("인터레이스 원본", tails[0])

    def test_replace_actions_are_traced_with_their_result(self) -> None:
        """교체 대기 포기와 폐기가 각각 action 줄로 남는지 확인"""
        first = self._source("a.mkv")
        second = self._source("b.mkv")
        jobs = [
            dataclasses.replace(self._job(first), purpose=GatePurpose.TRANSFORM),
            dataclasses.replace(self._job(second), purpose=GatePurpose.TRANSFORM),
        ]
        settings = self._settings(result_policy=RESULT_POLICY_REPLACE, concurrent_jobs=1)
        batch_id = create_batch(self.history, settings, self.root, jobs)
        self._runner(settings, encoder=_FakeEncoder(output_bytes=int(SOURCE_BYTES * 1.4))).run(batch_id)
        self.assertEqual(
            {row.state for row in self.history.list_items(batch_id)}, {EncodeState.REPLACE_PENDING}
        )
        runner = self._runner(settings)
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs:
            self.assertTrue(runner.forfeit_replace_pending(batch_id, first))
            self.assertEqual(runner.discard_replace_pending(batch_id, second), (True, ""))
        lines = [record.getMessage() for record in logs.records if "stage=replace" in record.getMessage()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(
            [line.split("action=")[1].split()[0] for line in lines], ["forfeit", "discard"]
        )
        for line in lines:
            self.assertIn(f"b={batch_id}", line)
            self.assertIn("end=ok", line)

    def test_started_batch_identity_is_released_when_next_batch_starts(self) -> None:
        """활성 배치에서 기록 복원으로 등록한 항목 신원이 다음 배치 시작 때 지워지는지 검증"""
        from src.service.encode.encode_trace import TraceIdentityRegistry, identity_of

        first_path = self._source("clip.mp4", folder="first")
        next_path = self._source("clip.mp4", folder="next")
        settings = self._settings()
        registry = TraceIdentityRegistry()
        with mock.patch("src.service.encode.encode_trace._IDENTITIES", registry):
            first = create_batch(self.history, settings, self.root, [self._job(first_path)])
            self._runner(settings).run(first)
            self.assertIn(first_path, registry)
            self.assertEqual(identity_of(first_path), "first/clip.mp4")
            second = create_batch(self.history, settings, self.root, [self._job(next_path)])
            self._runner(settings).run(second)
            self.assertNotIn(first_path, registry)
            self.assertEqual(identity_of(first_path), "clip.mp4")
            self.assertIn(next_path, registry)

    def test_failing_history_read_still_finishes_control_and_closes_output(self) -> None:
        """이력 조회가 실패해도 일시중지 제어를 끝내고 결과 이력 연결을 닫는지 확인"""
        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = self._runner(settings)
        failure = sqlite3.OperationalError("disk I/O error")
        original_finish = PauseControl.finish
        original_close = EncodeOutputHistory.close
        with (
            mock.patch.object(self.history, "list_items", side_effect=failure),
            mock.patch.object(PauseControl, "finish", autospec=True, side_effect=original_finish) as finish,
            mock.patch.object(EncodeOutputHistory, "close", autospec=True, side_effect=original_close) as close,
            self.assertRaises(sqlite3.OperationalError),
        ):
            runner.run(batch_id)
        finish.assert_called_once()
        close.assert_called_once()
        self.assertEqual(os.path.getsize(path), SOURCE_BYTES)


class TestDecisionRecords(_ServiceCase):
    """결정 기록 저장: 단계 순서, 주요 근거 값, 취소 시 NULL, 병렬 항목 분리"""

    def test_successful_saving_encode_records_stages_in_order(self) -> None:
        """성공한 절약 인코딩은 화질 시험, 크기 시험, 본 인코딩, 사후 검사, 배치 순서로 기록됨"""
        path = self._source()
        settings = self._settings()
        job = dataclasses.replace(self._job(path), precise_tune=True)
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, tuner=_FakePreciseTuner(adopted=25.0), encoder=_FakeEncoder(sample_bytes=1)).run(
            batch_id
        )
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        records = decisions_from_json(item.decisions_json)
        self.assertEqual(
            [record.stage for record in records],
            [STAGE_QUALITY_TRIAL, STAGE_SIZE_TRIAL, STAGE_MAIN_ENCODE, STAGE_POST_CHECK, STAGE_PLACEMENT],
        )
        quality = records[0]
        self.assertEqual((quality.result, quality.cause), (RESULT_OK, REASON_CONVERGED))
        self.assertEqual(quality.values["previous_quality"], 22.0)
        self.assertEqual(quality.values["adopted_quality"], 25.0)
        self.assertEqual(quality.values["probes"], 0)
        self.assertIs(quality.values["converged"], True)
        self.assertEqual(quality.values["metric"], "none")
        size = records[1]
        self.assertEqual((size.result, size.cause), (RESULT_OK, CAUSE_SIZE_OK))
        self.assertEqual((size.values["succeeded_segments"], size.values["total_segments"]), (5, 5))
        self.assertEqual(size.values["predicted_bytes"], 300)
        self.assertEqual(size.values["quality_before"], 25.0)
        self.assertAlmostEqual(float(size.values["ratio"]), 0.3)
        self.assertEqual(records[2].result, RESULT_OK)
        post = records[3]
        self.assertEqual(post.cause, "pass")
        self.assertEqual(post.values["expected_streams"], 2)
        self.assertEqual(post.values["streams"], 2)
        self.assertIs(post.values["tag_exempt"], False)
        output_size = item.output_size
        assert output_size is not None
        self.assertAlmostEqual(float(post.values["ratio"]), output_size / SOURCE_BYTES)
        self.assertEqual((records[4].result, records[4].cause), (RESULT_OK, CAUSE_PLACED))

    def test_size_predict_discard_stores_ratio_and_segments(self) -> None:
        """사전 예측 폐기는 예측 배수와 성공, 전체 구간 수를 폐기 기록으로 남김"""
        path = self._source()
        item = self._run_one(path, self._settings(), encoder=_FakeEncoder(sample_bytes=10))
        self.assertIs(item.state, EncodeState.DISCARDED)
        records = decisions_from_json(item.decisions_json)
        self.assertEqual([record.stage for record in records], [STAGE_SIZE_TRIAL])
        record = records[0]
        self.assertEqual((record.result, record.cause), (RESULT_DISCARD, CAUSE_SIZE_EXCEEDS))
        self.assertEqual((record.values["succeeded_segments"], record.values["total_segments"]), (5, 5))
        self.assertAlmostEqual(float(record.values["ratio"]), 3.0)

    def test_early_stop_stores_progress_estimate_and_margin(self) -> None:
        """조기 중단은 진행 비율, 추정 크기와 판정 여유 배수를 본 인코딩 기록에 남김"""
        clock_box = [CLOCK_START_SEC]
        encoder = _ProgressEncoder(factors={"a.mp4": 1.5}, clock_box=clock_box)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(self._source("a.mp4"))])
        runner = EncodeRunner(
            self.history, settings, probe=_FakeProbe(), process_factory=encoder.factory,
            on_event=self.events.append, cpu_count=1, clock=lambda: clock_box[0],
        )
        self.addCleanup(runner.close_output_history)
        runner.run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DISCARDED)
        records = decisions_from_json(item.decisions_json)
        self.assertEqual([record.stage for record in records], [STAGE_SIZE_TRIAL, STAGE_MAIN_ENCODE])
        record = records[-1]
        self.assertEqual((record.result, record.cause), (RESULT_DISCARD, CAUSE_EARLY_STOP))
        self.assertGreaterEqual(float(record.values["progress"]), EARLY_STOP_MIN_PROGRESS)
        self.assertGreaterEqual(int(record.values["estimate_bytes"]), int(SOURCE_BYTES * EARLY_STOP_MARGIN))
        self.assertEqual(record.values["margin"], EARLY_STOP_MARGIN)

    def test_disk_space_skip_stores_one_precheck_record(self) -> None:
        """공간 부족 건너뜀은 여유 바이트와 필요 바이트를 담은 사전 검사 기록 하나를 남김"""
        path = self._source()
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=0)):
            item = self._run_one(path, self._settings())
        self.assertIs(item.state, EncodeState.SKIPPED)
        records = decisions_from_json(item.decisions_json)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.stage, STAGE_PRECHECK)
        self.assertEqual((record.result, record.cause), (RESULT_SKIP, CAUSE_NO_DISK_SPACE))
        self.assertEqual(record.values, {"free_bytes": 0, "need_bytes": 1100})

    def test_recoverable_error_after_size_trial_keeps_collected_records(self) -> None:
        """사전 검사와 크기 시험 뒤 본 인코딩 시작 오류가 나도 그때까지 모은 기록을 실패 결과에 남김"""
        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        encoder = _FakeEncoder(sample_bytes=1)

        def factory(args: Sequence[str], on_line: Any) -> Any:
            if not os.path.basename(args[-1]).startswith("seg_"):
                raise OSError("프로세스 시작 실패")
            return encoder.factory(args, on_line)

        runner = EncodeRunner(
            self.history, settings, probe=_FakeProbe(), process_factory=factory,
            on_event=self.events.append, cpu_count=1, clock=time.monotonic,
        )
        self.addCleanup(runner.close_output_history)
        runner.run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.FAILED)
        stages = [record.stage for record in decisions_from_json(item.decisions_json)]
        self.assertEqual(stages, [STAGE_SIZE_TRIAL])

    def test_transform_quality_trial_uses_purpose_neutral_cause(self) -> None:
        """변환 우선과 호환 인코딩 항목의 화질 시험 기록은 목적 중립 원인 코드와 목적 값을 남김"""
        path = self._source("clip.mkv")
        job = dataclasses.replace(self._job(path), purpose=GatePurpose.COMPAT)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [job])
        self._runner(settings, encoder=_FakeEncoder(output_bytes=SOURCE_BYTES // 2)).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        records = decisions_from_json(item.decisions_json)
        trial = records[0]
        self.assertEqual(trial.stage, STAGE_QUALITY_TRIAL)
        self.assertEqual(trial.cause, CAUSE_QUALITY_TUNED)
        self.assertEqual(trial.values["purpose"], GatePurpose.COMPAT.value)

    def test_cancelled_item_clears_previous_decisions(self) -> None:
        """즉시 중지로 대기로 돌아간 항목은 이전 시도의 결정 기록을 남기지 않음"""
        path = self._source()
        block = threading.Event()
        encoder = _FakeEncoder(block=block)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        self.history.update_item(batch_id, path, {"decisions_json": "[{\"stage\":\"precheck\"}]"})
        runner = self._runner(settings, encoder=encoder)
        worker = self.start_runner_thread(runner, batch_id)
        self.assertTrue(encoder.started.wait(timeout=10.0))
        runner.cancel_all()
        self.join_runner_thread(worker)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.PENDING)
        self.assertIsNone(item.decisions_json)

    def test_parallel_items_keep_only_their_own_records(self) -> None:
        """동시에 실행한 두 항목은 서로의 결정 기록을 섞지 않음"""
        saving = self._source("a.mp4")
        transform = self._source("b.mp4")
        settings = self._settings(concurrent_jobs=2)
        jobs = [
            self._job(saving),
            dataclasses.replace(self._job(transform), purpose=GatePurpose.TRANSFORM),
        ]
        batch_id = create_batch(self.history, settings, self.root, jobs)
        self._runner(settings, encoder=_FakeEncoder(sample_bytes=1)).run(batch_id)
        rows = {row.source_path: row for row in self.history.list_items(batch_id)}
        saving_stages = [record.stage for record in decisions_from_json(rows[saving].decisions_json)]
        transform_stages = [record.stage for record in decisions_from_json(rows[transform].decisions_json)]
        self.assertEqual(saving_stages, [STAGE_SIZE_TRIAL, STAGE_MAIN_ENCODE, STAGE_POST_CHECK, STAGE_PLACEMENT])
        self.assertEqual(transform_stages, [STAGE_QUALITY_TRIAL, STAGE_MAIN_ENCODE, STAGE_POST_CHECK, STAGE_PLACEMENT])


class TestMediaSnapshots(_ServiceCase):
    """원본과 결과 스냅샷, 실행 환경 값: 저장 시점, 빠진 값, 이전 시도 지우기, FFmpeg 버전 확인"""

    def test_completed_item_stores_source_result_and_environment(self) -> None:
        """완료 항목은 원본과 결과 스냅샷, 실행 환경 값을 모두 남김"""
        item = self._run_one(self._source(), self._settings())
        self.assertIs(item.state, EncodeState.DONE)
        source = json.loads(str(item.source_info_json))
        self.assertEqual(source["video"]["codec"], "h264")
        self.assertEqual(source["video"]["width"], 1920)
        self.assertEqual(source["duration_sec"], DURATION_SEC)
        self.assertEqual(source["audio"][0]["codec"], "aac")
        result = json.loads(str(item.result_info_json))
        self.assertEqual(result["duration_sec"], DURATION_SEC)
        self.assertIsInstance(result["audio"], list)
        environment = json.loads(str(item.environment_json))
        self.assertEqual(environment["app_version"], APP_VERSION)
        self.assertEqual(environment["encoder"], "libx264")
        self.assertEqual(environment["ffmpeg_version"], "")

    def test_discarded_item_keeps_the_result_snapshot(self) -> None:
        """결과가 원본보다 커서 폐기한 항목도 지우기 전에 읽은 결과 스냅샷을 남김"""
        item = self._run_one(
            self._source(), self._settings(), encoder=_FakeEncoder(output_bytes=SOURCE_BYTES)
        )
        self.assertIs(item.state, EncodeState.DISCARDED)
        self.assertIsNotNone(item.source_info_json)
        result = json.loads(str(item.result_info_json))
        self.assertEqual(result["duration_sec"], DURATION_SEC)

    def test_interlaced_skip_still_stores_the_source_snapshot(self) -> None:
        """인터레이스로 건너뛴 항목도 레이아웃을 읽은 직후의 원본 스냅샷을 남김"""
        probe = _FakeProbe(source=_layout(field_order="tt"))
        item = self._run_one(self._source(), self._settings(), probe=probe)
        self.assertIs(item.state, EncodeState.SKIPPED)
        source = json.loads(str(item.source_info_json))
        self.assertEqual(source["video"]["codec"], "h264")
        self.assertIsNone(item.result_info_json)

    def test_item_without_a_video_stream_still_stores_the_source_snapshot(self) -> None:
        """주 영상이 없는 실패 항목도 원본 스냅샷을 남기고 영상 값은 null"""
        probe = _FakeProbe(source={"streams": [{"index": 0, "codec_type": "audio", "codec_name": "aac"}]})
        item = self._run_one(self._source(), self._settings(), probe=probe)
        self.assertIs(item.state, EncodeState.FAILED)
        source = json.loads(str(item.source_info_json))
        self.assertIsNone(source["video"])
        self.assertEqual(source["audio"][0]["codec"], "aac")

    def test_version_callable_is_called_once_per_runner(self) -> None:
        """FFmpeg 버전 확인 함수는 실행기마다 한 번만 불림"""
        path = self._source()
        settings = self._settings()
        calls: list[str] = []

        def version(executable: str) -> str:
            calls.append(executable)
            return "7.0-test"

        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = EncodeRunner(
            self.history, settings, probe=_FakeProbe(), process_factory=_FakeEncoder().factory,
            on_event=self.events.append, cpu_count=1, clock=time.monotonic, ffmpeg_version=version,
        )
        self.addCleanup(runner.close_output_history)
        runner.run(batch_id)
        item = self.history.list_items(batch_id)[0]
        environment = json.loads(str(item.environment_json))
        self.assertEqual(environment["ffmpeg_version"], "7.0-test")
        self.assertEqual(len(calls), 1)

    def test_raising_version_callable_stores_an_empty_version(self) -> None:
        """버전 확인이 예외로 실패해도 빈 문자열을 저장하고 인코딩은 그대로 진행"""
        def version(_executable: str) -> str:
            raise OSError("실행 실패")

        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = EncodeRunner(
            self.history, settings, probe=_FakeProbe(), process_factory=_FakeEncoder().factory,
            on_event=self.events.append, cpu_count=1, clock=time.monotonic, ffmpeg_version=version,
        )
        self.addCleanup(runner.close_output_history)
        with self.assertLogs("src.service.encode", level="WARNING"):
            runner.run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.DONE)
        self.assertEqual(json.loads(str(item.environment_json))["ffmpeg_version"], "")

    def test_rerun_clears_previous_snapshots(self) -> None:
        """다시 실행한 항목은 이전 시도의 스냅샷과 환경 값을 남기지 않음"""
        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        self.history.update_item(batch_id, path, {
            "source_info_json": "old", "result_info_json": "old", "environment_json": "old",
        })
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=0)):
            self._runner(settings).run(batch_id)
        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.SKIPPED)
        self.assertIsNone(item.source_info_json)
        self.assertIsNone(item.result_info_json)
        self.assertIsNone(item.environment_json)


class TestProgressSeriesStorage(_ServiceCase):
    """본 인코딩 한 번의 진행 시계열이 끝난 뒤에도 기록에 남는지"""

    def _run_with_progress(self, factor: float) -> tuple[int, str, ItemRow]:
        path = self._source("a.mp4")
        clock_box = [CLOCK_START_SEC]
        encoder = _ProgressEncoder(factors={"a.mp4": factor}, clock_box=clock_box)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = EncodeRunner(
            self.history, settings, probe=_FakeProbe(), process_factory=encoder.factory,
            on_event=self.events.append, cpu_count=1, clock=lambda: clock_box[0],
        )
        self.addCleanup(runner.close_output_history)
        runner.run(batch_id)
        return batch_id, path, self.history.list_items(batch_id)[0]

    def test_completed_item_keeps_its_progress_series(self) -> None:
        """끝까지 인코딩한 항목은 진행 시계열과 평균 속도가 기록에 남는지"""
        batch_id, path, item = self._run_with_progress(1.1)
        self.assertIs(item.state, EncodeState.DONE)
        raw = self.history.get_progress_series(batch_id, path)
        if raw is None:
            self.fail("완료 항목의 진행 시계열이 저장되지 않았습니다")
        series = series_from_json(raw)
        self.assertGreater(len(series.points), 0)
        self.assertLessEqual(len(series.points), PROGRESS_SERIES_MAX_POINTS)
        assert series.average_speed is not None
        self.assertAlmostEqual(series.average_speed, 1.0)

    def test_early_stopped_item_keeps_its_progress_series(self) -> None:
        """조기 중단된 항목도 중단 전까지 모은 진행 시계열이 기록에 남는지"""
        batch_id, path, item = self._run_with_progress(1.5)
        self.assertIs(item.state, EncodeState.DISCARDED)
        raw = self.history.get_progress_series(batch_id, path)
        if raw is None:
            self.fail("조기 중단 항목의 진행 시계열이 저장되지 않았습니다")
        series = series_from_json(raw)
        self.assertGreater(len(series.points), 0)
        self.assertLessEqual(len(series.points), PROGRESS_SERIES_MAX_POINTS)

    def test_attempt_without_progress_clears_the_previous_series(self) -> None:
        """진행 값을 만들지 못한 시도는 이전 시도가 남긴 시계열을 지우는지"""
        path = self._source()
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        self.history.set_progress_series(batch_id, path, '{"points":[[1.0,2.0]]}')
        self._runner(settings).run(batch_id)
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)
        self.assertIsNone(self.history.get_progress_series(batch_id, path))

    def test_stopped_item_clears_its_partial_progress_series(self) -> None:
        """실행 중 중지해 대기로 돌아간 항목은 중간까지 모은 진행 시계열을 남기지 않는지"""
        path = self._source("a.mp4")
        clock_box = [CLOCK_START_SEC]
        runner_holder: list[EncodeRunner] = []

        def stop_at_third_block(block: int) -> None:
            if block == 3:
                runner_holder[0].cancel_one(path)

        encoder = _ProgressEncoder(factors={"a.mp4": 1.1}, clock_box=clock_box, on_block=stop_at_third_block)
        settings = self._settings()
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        runner = EncodeRunner(
            self.history, settings, probe=_FakeProbe(), process_factory=encoder.factory,
            on_event=self.events.append, cpu_count=1, clock=lambda: clock_box[0],
        )
        self.addCleanup(runner.close_output_history)
        runner_holder.append(runner)

        runner.run(batch_id)

        item = self.history.list_items(batch_id)[0]
        self.assertIs(item.state, EncodeState.PENDING)
        self.assertIsNone(self.history.get_progress_series(batch_id, path))


class TestResultActionCoordination(_ServiceCase):
    """교체 대기 사용자 동작과 배치 자동 재시도의 행 예약, 경로 예약, 대기 순서 검증"""

    def _pending_row(
        self,
        name: str,
        *,
        settings: EncodeSettings | None = None,
        reason: str = "",
        part_bytes: int = OUTPUT_BYTES,
    ) -> tuple[int, str, str, str]:
        """임시 결과가 남은 교체 대기 행 하나를 기록 DB에 만듦"""
        path = self._source(name)
        settings = settings if settings is not None else self._settings(result_policy=RESULT_POLICY_ARCHIVE)
        batch_id = create_batch(self.history, settings, self.root, [self._job(path)])
        part = part_path_of(path)
        with open(part, "wb") as handle:
            handle.write(b"r" * part_bytes)
        archive = archive_path_of(path, settings.archive_dirname)
        self.history.update_item(batch_id, path, {
            "state": EncodeState.REPLACE_PENDING,
            "reason": reason,
            "part_path": part,
            "output_path": path,
            "archive_path": archive,
            "output_size": part_bytes,
        })
        return batch_id, path, part, archive

    def test_second_action_on_a_reserved_row_is_rejected(self) -> None:
        """같은 행 예약이 잡혀 있으면 다른 사용자 동작이 행을 바꾸지 않음"""
        settings = self._settings(result_policy=RESULT_POLICY_ARCHIVE)
        batch_id, path, _part, _archive = self._pending_row("clip.mp4", settings=settings)
        claims = ResultPathClaims()
        coordinator = ResultActionCoordinator()
        reservation = coordinator.reserve_row(batch_id, path)
        self.assertIsNotNone(reservation)
        assert reservation is not None
        runner = self._runner(settings, claims=claims, coordination=coordinator)
        self.assertFalse(runner.forfeit_replace_pending(batch_id, path))
        self.assertEqual(runner.discard_replace_pending(batch_id, path), (False, ""))
        self.assertIs(runner.replace_designated_pending(batch_id, path), DesignateOutcome.BLOCKED)
        self.assertFalse(runner.retry_replace_pending(batch_id, only_source=path))
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.REPLACE_PENDING)
        coordinator.release_row(reservation)
        self.assertTrue(runner.forfeit_replace_pending(batch_id, path))
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.FAILED)

    def test_shared_path_claims_block_a_manual_action_colliding_with_batch_item(self) -> None:
        """배치가 인코딩 중인 항목과 결과 경로가 겹치는 수동 동작은 경로 예약 때문에 거절됨"""
        settings = self._settings(result_policy=RESULT_POLICY_ARCHIVE)
        first = self._source("a.mp4")
        second = self._source("b.mp4")
        batch_id = create_batch(
            self.history, settings, self.root, [self._job(first), self._job(second)]
        )
        second_part = part_path_of(second)
        with open(second_part, "wb") as handle:
            handle.write(b"r" * OUTPUT_BYTES)
        surge = reasons.transform_surge_reason(2000, 1000)
        self.history.update_item(batch_id, second, {
            "state": EncodeState.REPLACE_PENDING,
            "reason": surge,
            "part_path": second_part,
            "output_path": first,
            "archive_path": archive_path_of(second, settings.archive_dirname),
            "output_size": OUTPUT_BYTES,
        })
        claims = ResultPathClaims()
        coordinator = ResultActionCoordinator()
        gate = threading.Event()
        encoder = _FakeEncoder(block=gate)
        batch_runner = self._runner(
            settings, encoder=encoder, claims=claims, coordination=coordinator
        )
        worker = self.start_runner_thread(batch_runner, batch_id)
        self.assertTrue(encoder.started.wait(WORKER_SETTLE_TIMEOUT_SEC))
        manual_runner = self._runner(settings, claims=claims, coordination=coordinator)
        self.assertIs(manual_runner.replace_designated_pending(batch_id, second), DesignateOutcome.BLOCKED)
        self.assertEqual(manual_runner.discard_replace_pending(batch_id, second), (False, ""))
        rows = {row.source_path: row for row in self.history.list_items(batch_id)}
        self.assertIs(rows[first].state, EncodeState.RUNNING)
        self.assertIs(rows[second].state, EncodeState.REPLACE_PENDING)
        self.assertTrue(os.path.exists(second_part))
        gate.set()
        self.join_runner_thread(worker)
        rows = {row.source_path: row for row in self.history.list_items(batch_id)}
        self.assertIs(rows[first].state, EncodeState.DONE)
        self.assertIs(rows[second].state, EncodeState.REPLACE_PENDING)

    def test_auto_retry_waits_for_manual_retry_failure_and_then_retries(self) -> None:
        """수동 재시도가 진행 중이면 배치 끝 자동 재시도가 기다리고, 실패로 교체 대기가 남으면 이어서 재시도함"""
        settings = self._settings(result_policy=RESULT_POLICY_ARCHIVE)
        batch_id, path, part, archive = self._pending_row("clip.mp4", settings=settings)
        claims = ResultPathClaims()
        coordinator = _TrackingCoordinator()
        manual_runner = self._runner(settings, claims=claims, coordination=coordinator)
        auto_runner = self._runner(settings, claims=claims, coordination=coordinator)
        grant_decision = coordinator.accept_user_action(batch_id, path)
        grant = grant_decision.grant
        assert grant is not None
        entered = threading.Event()
        release = threading.Event()
        real_rename = os.rename
        calls: list[int] = []

        def flaky_rename(src: str, dst: str) -> None:
            if src == path:
                calls.append(1)
                if len(calls) == 1:
                    entered.set()
                    release.wait(WORKER_SETTLE_TIMEOUT_SEC)
                    raise PermissionError("공유 위반")
            real_rename(src, dst)

        with mock.patch("src.service.encode.encode_placement.os.rename", side_effect=flaky_rename):
            manual_worker = threading.Thread(
                target=manual_runner.retry_replace_pending, args=(batch_id,), kwargs={"only_source": path}
            )
            manual_worker.start()
            self.assertTrue(entered.wait(WORKER_SETTLE_TIMEOUT_SEC))
            auto_worker = threading.Thread(
                target=auto_runner.retry_replace_pending, args=(batch_id,), kwargs={"automatic": True}
            )
            auto_worker.start()
            waiter = coordinator.waiting_row_action.setdefault(path, threading.Event())
            self.assertTrue(waiter.wait(WORKER_SETTLE_TIMEOUT_SEC))
            self.assertTrue(auto_worker.is_alive())
            self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.REPLACE_PENDING)
            release.set()
            manual_worker.join(WORKER_SETTLE_TIMEOUT_SEC)
            self.assertFalse(manual_worker.is_alive())
            failed = self.history.list_items(batch_id)[0]
            self.assertIs(failed.state, EncodeState.REPLACE_PENDING)
            self.assertIn("교체 대기: 공유 위반", failed.reason)
            coordinator.finish_user_action(grant)
            auto_worker.join(WORKER_SETTLE_TIMEOUT_SEC)
            self.assertFalse(auto_worker.is_alive())
        done = self.history.list_items(batch_id)[0]
        self.assertIs(done.state, EncodeState.DONE)
        self.assertEqual(os.path.getsize(os.path.join(archive)), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(path), OUTPUT_BYTES)
        self.assertFalse(os.path.exists(part))

    def test_auto_retry_waits_for_in_flight_user_action_and_skips_finalized_row(self) -> None:
        """진행 중인 사용자 동작을 기다린 뒤 최신 상태를 다시 읽어 이미 끝난 행은 건너뜀"""
        for index, state in enumerate((EncodeState.DONE, EncodeState.FAILED, EncodeState.DISCARDED)):
            with self.subTest(state=state):
                settings = self._settings(result_policy=RESULT_POLICY_ARCHIVE)
                batch_id, path, part, archive = self._pending_row(
                    f"clip-{index}.mp4", settings=settings
                )
                claims = ResultPathClaims()
                coordinator = _TrackingCoordinator()
                runner = self._runner(settings, claims=claims, coordination=coordinator)
                grant_decision = coordinator.accept_user_action(batch_id, path)
                grant = grant_decision.grant
                assert grant is not None
                auto_worker = threading.Thread(
                    target=runner.retry_replace_pending,
                    args=(batch_id,),
                    kwargs={"automatic": True},
                )
                auto_worker.start()
                waiter = coordinator.waiting_row_action.setdefault(path, threading.Event())
                self.assertTrue(waiter.wait(WORKER_SETTLE_TIMEOUT_SEC))
                self.assertTrue(auto_worker.is_alive())
                self.assertTrue(
                    self.history.update_item(
                        batch_id, path, {"state": state}, expected_state=EncodeState.REPLACE_PENDING
                    )
                )
                coordinator.finish_user_action(grant)
                auto_worker.join(WORKER_SETTLE_TIMEOUT_SEC)
                self.assertFalse(auto_worker.is_alive())
                row = self.history.list_items(batch_id)[0]
                self.assertIs(row.state, state)
                self.assertTrue(os.path.exists(part))
                self.assertTrue(os.path.exists(path))
                self.assertFalse(os.path.exists(archive))

    def test_batch_finalization_waits_for_in_flight_user_action_before_closing(self) -> None:
        """배치 끝은 새 사용자 동작을 막고 접수된 동작이 끝난 뒤에만 자동 재시도와 배치 닫기를 함"""
        settings = self._settings(result_policy=RESULT_POLICY_ARCHIVE)
        batch_id, path, part, _archive = self._pending_row("clip.mp4", settings=settings)
        coordinator = _TrackingCoordinator()
        runner = self._runner(settings, coordination=coordinator)
        grant_decision = coordinator.accept_user_action(batch_id, path)
        grant = grant_decision.grant
        assert grant is not None
        worker = threading.Thread(target=runner.run, args=(batch_id,))
        worker.start()
        self.assertTrue(coordinator.stopped_accepting.wait(WORKER_SETTLE_TIMEOUT_SEC))
        self.assertTrue(coordinator.waiting_user_actions.wait(WORKER_SETTLE_TIMEOUT_SEC))
        self.assertTrue(worker.is_alive())
        self.assertEqual([batch.batch_id for batch in self.history.list_open_batches()], [batch_id])
        closing = coordinator.accept_user_action(batch_id, "new.mp4")
        self.assertIsNone(closing.grant)
        self.assertEqual(closing.reason, "closing")
        self.assertTrue(
            self.history.update_item(
                batch_id, path, {"state": EncodeState.DONE}, expected_state=EncodeState.REPLACE_PENDING
            )
        )
        coordinator.finish_user_action(grant)
        worker.join(WORKER_SETTLE_TIMEOUT_SEC)
        self.assertFalse(worker.is_alive())
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)
        self.assertTrue(os.path.exists(part))
        self.assertEqual(self.history.list_open_batches(), [])
        reopened = coordinator.accept_user_action(batch_id, "new.mp4")
        self.assertIsNotNone(reopened.grant)
        if reopened.grant is not None:
            coordinator.finish_user_action(reopened.grant)

    def test_batch_finalization_auto_retries_after_user_action_releases_pending_row(self) -> None:
        """접수된 사용자 동작이 행을 교체 대기로 남긴 채 끝나면 기다린 배치 끝 자동 재시도가 처리함"""
        settings = self._settings(result_policy=RESULT_POLICY_ARCHIVE)
        batch_id, path, part, archive = self._pending_row("clip.mp4", settings=settings)
        coordinator = _TrackingCoordinator()
        runner = self._runner(settings, coordination=coordinator)
        grant_decision = coordinator.accept_user_action(batch_id, path)
        grant = grant_decision.grant
        assert grant is not None
        worker = threading.Thread(target=runner.run, args=(batch_id,))
        worker.start()
        self.assertTrue(coordinator.waiting_user_actions.wait(WORKER_SETTLE_TIMEOUT_SEC))
        coordinator.finish_user_action(grant)
        worker.join(WORKER_SETTLE_TIMEOUT_SEC)
        self.assertFalse(worker.is_alive())
        self.assertIs(self.history.list_items(batch_id)[0].state, EncodeState.DONE)
        self.assertEqual(os.path.getsize(os.path.join(archive)), SOURCE_BYTES)
        self.assertTrue(os.path.exists(path))
        self.assertFalse(os.path.exists(part))

    def test_stop_after_current_runs_auto_retry_while_immediate_abort_skips_it(self) -> None:
        """현재 영상 후 중지는 배치 끝 자동 재시도를 실행하고 즉시 중지는 건너뜀"""
        settings = self._settings(result_policy=RESULT_POLICY_ARCHIVE, concurrent_jobs=1)
        pending = self._source("a.mp4")
        replace_source = self._source("b.mp4")
        batch_id = create_batch(
            self.history, settings, self.root, [self._job(pending), self._job(replace_source)]
        )
        part = part_path_of(replace_source)
        with open(part, "wb") as handle:
            handle.write(b"r" * OUTPUT_BYTES)
        archive = archive_path_of(replace_source, settings.archive_dirname)
        self.history.update_item(batch_id, replace_source, {
            "state": EncodeState.REPLACE_PENDING,
            "reason": "",
            "part_path": part,
            "output_path": replace_source,
            "archive_path": archive,
            "output_size": OUTPUT_BYTES,
        })
        block = threading.Event()
        encoder = _FakeEncoder(block=block)
        runner = self._runner(settings, encoder=encoder)
        worker = self.start_runner_thread(runner, batch_id)
        self.assertTrue(encoder.started.wait(WORKER_SETTLE_TIMEOUT_SEC))
        runner.request_stop_after_current()
        block.set()
        self.join_runner_thread(worker)
        rows = {row.source_path: row for row in self.history.list_items(batch_id)}
        self.assertIs(rows[pending].state, EncodeState.DONE)
        self.assertIs(rows[replace_source].state, EncodeState.DONE)
        self.assertEqual(os.path.getsize(os.path.join(archive)), SOURCE_BYTES)


class TestPredictionErrorRecord(_ServiceCase):
    """끝까지 인코딩한 뒤 폐기해도 사전 예측 크기와 실제 크기가 함께 남는지"""

    def test_full_encode_discard_keeps_predicted_and_actual_size(self) -> None:
        """사전 예측을 통과해 본 인코딩한 결과가 사후 검사에서 폐기되면 예측 크기와 실제 크기를 함께 보존"""
        path = self._source()
        output_bytes = int(SOURCE_BYTES * 1.4)
        item = self._run_one(
            path, self._settings(), encoder=_FakeEncoder(output_bytes=output_bytes, sample_bytes=1)
        )
        self.assertIs(item.state, EncodeState.DISCARDED)
        self.assertEqual(item.sample_predicted_bytes, 300)
        records = decisions_from_json(item.decisions_json)
        post = [record for record in records if record.stage == STAGE_POST_CHECK]
        self.assertEqual(len(post), 1)
        actual_bytes = int(str(post[0].values["output_bytes"]))
        self.assertGreater(actual_bytes, SOURCE_BYTES)
        self.assertEqual(actual_bytes, item.output_size)


if __name__ == "__main__":
    unittest.main(verbosity=2)

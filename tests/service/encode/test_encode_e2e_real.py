"""실제 FFmpeg로 합성 영상의 프로빙, 판정, 인코딩, 태그, 배치, 이력, 재처리 방지를 관통 검증

- `POLICY_REAL_FFMPEG_TESTS=1`일 때만 실행하며, 켰는데 FFmpeg가 없으면 건너뛰지 않고 실패
- 영상, DB, 앱 기준 경로는 모두 임시 폴더를 씀
"""

import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from collections.abc import Callable, Sequence
from typing import Any
from unittest import mock

from src.core.analysis.prober import run_ffprobe
from src.core.config import (
    NAME_CONFLICT_SKIP,
    RESULT_POLICY_ARCHIVE,
    RESULT_POLICY_REPLACE,
    RESULT_POLICY_SEPARATE,
    ClassifierConfig,
)
from src.core.encode.encode_fingerprint import compute_encode_fingerprint
from src.core.encode.encode_paths import archive_path_of, part_path_of
from src.core.encode.encode_process import ProcessOutcome
from src.core.encode.encode_state import EncodeState
from src.core.encode_tag import (
    DEFAULT_ENCODE_TAG_NAME,
    ENCODE_TAG_KEY,
    ENCODE_TAG_MODE_OFF,
    ENCODE_TAG_MODE_VISIBLE,
    parse_encode_tag,
)
from src.core.models import VideoEvaluation
from src.core.mp4_xtra import XTRA_ENCODE_DETAIL_NAME, XTRA_KEYWORDS_NAME, read_mp4_xtra_items
from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY
from src.core.smart_action import SmartAction
from src.service.analysis_store import AnalysisStore
from src.service.cache import CacheRegistry
from src.service.encode.encode_history import EncodeHistory, ItemRow
from src.service.encode.encode_job import EncodeSettings, create_batch, jobs_from_evaluations
from src.service.encode.encode_output_history import EncodeOutputHistory
from src.service.encode.encode_ports import EncodeProcessLike, default_process_factory
from src.service.encode.encode_reasons import NAME_EXISTS
from src.service.encode.encode_resume import prepare_resume
from src.service.encode.encode_service import EncodeRunner
from src.service.session import ClassifierSession

REAL_FFMPEG_ENV: str = "POLICY_REAL_FFMPEG_TESTS"
ENCODER: str = "libx264"
VIDEO_NAMES: tuple[str, ...] = ("cover.mp4", "normal.mp4", "plain.mkv")
CANCEL_WAIT_SEC: float = 10.0


def real_ffmpeg_enabled() -> bool:
    """실제 FFmpeg 검증 환경변수가 켜졌는지 여부"""
    return os.environ.get(REAL_FFMPEG_ENV, "").strip() not in ("", "0")


def _ffmpeg(*args: str) -> None:
    subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-v", "error", *args],
        capture_output=True,
        check=True,
        timeout=60,
    )


def _make_sources(directory: str) -> None:
    """재인코딩하면 작아지도록 무손실 H.264로 만든 1초 합성 영상 세 개"""
    normal = os.path.join(directory, "normal.mp4")
    _ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=duration=1:size=160x90:rate=15",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-c:v", "libx264", "-preset", "ultrafast", "-qp", "0", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "64k", normal,
    )
    cover = os.path.join(directory, "cover.png")
    _ffmpeg("-f", "lavfi", "-i", "color=c=red:size=64x64", "-frames:v", "1", cover)
    _ffmpeg(
        "-i", normal, "-i", cover, "-map", "0", "-map", "1", "-c", "copy",
        "-disposition:v:1", "attached_pic", os.path.join(directory, "cover.mp4"),
    )
    os.remove(cover)
    _ffmpeg("-i", normal, "-c", "copy", os.path.join(directory, "plain.mkv"))


def _sha256(path: str) -> str:
    with open(path, "rb") as stream:
        return hashlib.sha256(stream.read()).hexdigest()


def _streams(path: str) -> list[dict[str, Any]]:
    return list(run_ffprobe(path, extra_args=("-show_streams",))["streams"])


def _part_files(root: str) -> list[str]:
    return [name for _dir, _sub, names in os.walk(root) for name in names if ".part" in name.lower()]


class _RecordingProcesses:
    """실제 FFmpeg 프로세스를 만들고 인자와 종료 결과를 남기는 팩터리

    - 본 인코딩은 임시 결과 파일에 쓰는 실행이며, 그 앞의 샘플 인코딩과 구분해 종료 결과를 남김
    - interrupt를 켜면 첫 본 인코딩이 입력을 실시간 속도로 읽게 해, 첫 진행 줄 뒤의 중단이 인코딩 도중에 닿게 함
    """

    def __init__(self) -> None:
        self.started: int = 0
        self.outcomes: list[ProcessOutcome] = []
        self.interrupt: Callable[[], None] | None = None

    def __call__(self, args: Sequence[str], on_line: Callable[[str], None]) -> EncodeProcessLike:
        command = list(args)
        is_main = command[-1].endswith(".part")
        interrupt: Callable[[], None] | None = None
        if is_main:
            interrupt, self.interrupt = self.interrupt, None
        progressed = threading.Event()
        if interrupt is not None:
            command.insert(command.index("-i"), "-re")

        def feed(line: str) -> None:
            on_line(line)
            if line.startswith("out_time"):
                progressed.set()

        self.started += 1
        outcomes = self.outcomes if is_main else []
        return _RecordingProcess(default_process_factory(command, feed), outcomes, interrupt, progressed)


class _RecordingProcess:
    def __init__(
        self,
        process: EncodeProcessLike,
        outcomes: list[ProcessOutcome],
        interrupt: Callable[[], None] | None,
        progressed: threading.Event,
    ) -> None:
        self._process: EncodeProcessLike = process
        self._outcomes: list[ProcessOutcome] = outcomes
        self._interrupt: Callable[[], None] | None = interrupt
        self._progressed: threading.Event = progressed

    def start(self) -> None:
        self._process.start()

    def pause(self) -> None:
        self._process.pause()

    def resume(self) -> None:
        self._process.resume()

    def set_priority(self, name: str) -> None:
        self._process.set_priority(name)

    def cancel(self) -> None:
        self._process.cancel()

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        """중단 대상이면 첫 진행 줄 뒤에 배치를 멈추고, 마무리 기록 없이 앱이 죽은 것처럼 예외를 던짐"""
        if self._interrupt is not None:
            if not self._progressed.wait(CANCEL_WAIT_SEC):
                self._process.cancel()
                raise AssertionError("FFmpeg 진행 줄을 받지 못했습니다")
            self._interrupt()
        outcome = self._process.wait(timeout)
        self._outcomes.append(outcome)
        if self._interrupt is not None:
            raise _SimulatedCrash
        return outcome


class _SimulatedCrash(BaseException):
    """항목 오류 처리에 잡히지 않아 진행 중 기록과 임시 파일을 남기는 강제 종료 대역"""


@unittest.skipUnless(real_ffmpeg_enabled(), f"실제 FFmpeg 검증은 {REAL_FFMPEG_ENV}=1일 때만 실행")
class RealFfmpegEncodeE2ETests(unittest.TestCase):
    """합성 영상의 실제 인코딩 전 과정을 배치 정책별로 검증"""

    _fixtures: tempfile.TemporaryDirectory[str]

    @classmethod
    def setUpClass(cls) -> None:
        missing = [name for name in ("ffmpeg", "ffprobe") if shutil.which(name) is None]
        if missing:
            raise RuntimeError(f"{REAL_FFMPEG_ENV}가 켜져 있지만 PATH에 {', '.join(missing)}가 없습니다")
        cls._fixtures = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._fixtures.cleanup)
        _make_sources(cls._fixtures.name)

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root: str = os.path.join(temp.name, "videos")
        shutil.copytree(self._fixtures.name, self.root)
        app_dir = os.path.join(temp.name, "app")
        patcher = mock.patch("src.core.paths.get_app_base_dir", return_value=app_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.db_path: str = os.path.join(app_dir, "data", "video_cache.sqlite3")
        self.history: EncodeHistory = EncodeHistory(self.db_path)
        self.addCleanup(self.history.close)
        self.output_history: EncodeOutputHistory = EncodeOutputHistory(self.db_path)
        self.addCleanup(self.output_history.close)
        self.processes: _RecordingProcesses = _RecordingProcesses()
        self.hashes: dict[str, str] = {name: _sha256(self._source(name)) for name in VIDEO_NAMES}

    def _source(self, name: str) -> str:
        return os.path.join(self.root, name)

    def _config(self, policy: str, tag_mode: str = ENCODE_TAG_MODE_VISIBLE) -> ClassifierConfig:
        config = ClassifierConfig()
        config.encode.encode_codec = ENCODER
        config.encode.precise_quality_mode = "off"
        # - 1초 영상은 절약량이 작으므로 최소 절약 선별을 끔
        config.savings.min_saved_mb = 0.0
        config.savings.min_mb_per_min = 0.0
        config.execution.result_policy = policy
        config.execution.name_conflict = NAME_CONFLICT_SKIP
        config.execution.encode_tag_mode = tag_mode
        config.execution.concurrent_jobs = 1
        config.execution.prevent_sleep = False
        return config

    def _session(self, root: str, config: ClassifierConfig) -> ClassifierSession:
        """앱 재시작처럼 메모리 캐시 없이 같은 DB를 읽는 분류 세션"""
        session = ClassifierSession(root, config, registry=CacheRegistry(), store=AnalysisStore(self.db_path))
        self.addCleanup(session.close)
        return session

    def _evaluate(self, session: ClassifierSession) -> dict[str, VideoEvaluation]:
        report = session.service.evaluate_all()
        return {ev.video.filename: ev for ev in report.evaluations}

    def _create_batch(self, config: ClassifierConfig) -> tuple[int, EncodeSettings]:
        evaluations = self._evaluate(self._session(self.root, config))
        self.assertEqual(sorted(evaluations), sorted(VIDEO_NAMES))
        self.assertEqual({ev.is_encode_target for ev in evaluations.values()}, {True})
        jobs = jobs_from_evaluations(evaluations.values(), self.root, encoder=ENCODER, config=config)
        self.assertEqual(sorted(job.filename for job in jobs), sorted(VIDEO_NAMES))
        settings = EncodeSettings.from_config(config)
        return create_batch(self.history, settings, self.root, jobs), settings

    def _runner(self, settings: EncodeSettings) -> EncodeRunner:
        return EncodeRunner(
            self.history, settings, process_factory=self.processes, output_history=self.output_history,
            store=self._store(),
        )

    def _store(self) -> AnalysisStore:
        store = AnalysisStore(self.db_path)
        self.addCleanup(store.close)
        return store

    def _encode(self, config: ClassifierConfig) -> dict[str, ItemRow]:
        batch_id, settings = self._create_batch(config)
        self._runner(settings).run(batch_id)
        self.assertEqual([(o.returncode, o.cancelled) for o in self.processes.outcomes], [(0, False)] * 3)
        return self._done_rows(batch_id)

    def _done_rows(self, batch_id: int) -> dict[str, ItemRow]:
        rows = {os.path.basename(row.source_path): row for row in self.history.list_items(batch_id)}
        self.assertEqual(sorted(rows), sorted(VIDEO_NAMES))
        for name, row in rows.items():
            self.assertEqual(row.state, EncodeState.DONE, f"{name}: {row.reason}")
        self.assertEqual(_part_files(self.root), [])
        return rows

    def _assert_results(self, outputs: dict[str, str], tag_mode: str = ENCODE_TAG_MODE_VISIBLE) -> None:
        """결과 파일의 스트림, 태그 기록, 결과 이력 행"""
        self.assertEqual(self.output_history.count_outputs(), len(outputs))
        for name, path in outputs.items():
            self.assertNotEqual(_sha256(path), self.hashes[name])
            streams = _streams(path)
            covers = [s for s in streams if s.get("disposition", {}).get("attached_pic") == 1]
            self.assertEqual(len(covers), 1 if name == "cover.mp4" else 0, name)
            self.assertEqual(len(streams), 3 if name == "cover.mp4" else 2, name)
            fingerprint = compute_encode_fingerprint(path)
            records = [r for r in self.output_history.find_by_size(fingerprint.size) if r.output_path == path]
            self.assertEqual(
                [(r.fingerprint_digest, r.encoder) for r in records], [(fingerprint.digest, ENCODER)], name
            )
            keywords, detail = self._read_tags(path)
            if tag_mode == ENCODE_TAG_MODE_OFF:
                self.assertEqual((keywords, detail), ([], None), name)
            else:
                self.assertIn(DEFAULT_ENCODE_TAG_NAME, keywords, name)
                parsed = parse_encode_tag({ENCODE_TAG_KEY: detail or ""})
                assert parsed is not None, name
                self.assertEqual((parsed.encoder, float(parsed.quality)), (ENCODER, records[0].quality), name)

    def _read_tags(self, path: str) -> tuple[list[str], str | None]:
        """컨테이너별 저장 위치(MP4 Xtra, MKV 태그)에서 읽은 키워드와 상세 값"""
        if path.endswith(".mp4"):
            items = {item.name: item.texts() for item in read_mp4_xtra_items(path)}
            details = items.get(XTRA_ENCODE_DETAIL_NAME, [])
            return list(items.get(XTRA_KEYWORDS_NAME, [])), details[0] if details else None
        raw = run_ffprobe(path, extra_args=("-show_format",))["format"].get("tags", {})
        tags = {str(key).lower(): str(value) for key, value in raw.items()}
        keywords = [part.strip() for part in tags.get("keywords", "").split(";") if part.strip()]
        return keywords, tags.get(ENCODE_TAG_KEY.lower())

    def _assert_not_reselected(self, root: str, config: ClassifierConfig) -> None:
        """새 세션의 재프로빙과 재판정에서 제외되고, 영상별 직접 지정만 다시 대상으로 만듦"""
        session = self._session(root, config)
        evaluations = self._evaluate(session)
        self.assertEqual(sorted(evaluations), sorted(VIDEO_NAMES))
        self.assertEqual(
            {ev.smart_action for ev in evaluations.values()}, {SmartAction.PASS_ALREADY_ENCODED}
        )
        self.assertEqual(jobs_from_evaluations(evaluations.values(), root, encoder=ENCODER, config=config), [])
        session.set_manual_target_tier(["normal.mp4"], ENCODE_DESIGNATION_KEY)
        designated = self._evaluate(session)
        self.assertEqual(
            {name for name, ev in designated.items() if ev.is_encode_target}, {"normal.mp4"}
        )
        session.set_manual_target_tier(["normal.mp4"], None)

    def test_archive_original_keeps_originals_and_blocks_reencode(self) -> None:
        """원본 보관: 보관본은 원본과 같은 해시, 원래 자리의 결과는 다시 대상이 되지 않음"""
        config = self._config(RESULT_POLICY_ARCHIVE)
        rows = self._encode(config)
        for name, row in rows.items():
            archive = archive_path_of(self._source(name), config.execution.archive_dirname)
            self.assertEqual(row.archive_path, archive)
            self.assertEqual(row.output_path, self._source(name))
            self.assertEqual(_sha256(archive), self.hashes[name])
        self._assert_results({name: self._source(name) for name in VIDEO_NAMES})
        self._assert_not_reselected(self.root, config)

    def test_separate_output_leaves_sources_and_skips_existing_results(self) -> None:
        """별도 폴더에 저장: 원본 불변, 결과 폴더는 대상 제외, 같은 배치를 다시 만들면 인코딩 없이 건너뜀"""
        config = self._config(RESULT_POLICY_SEPARATE)
        rows = self._encode(config)
        output_dir = os.path.join(self.root, config.execution.output_dirname)
        for name, row in rows.items():
            self.assertIsNone(row.archive_path)
            self.assertEqual(row.output_path, os.path.join(output_dir, name))
            self.assertEqual(_sha256(self._source(name)), self.hashes[name])
        self._assert_results({name: os.path.join(output_dir, name) for name in VIDEO_NAMES})
        self._assert_not_reselected(output_dir, config)

        # - 원본은 인코딩하지 않은 파일이라 판정 대상에 남고, 재실행은 같은 이름 건너뜀이 막음
        batch_id, settings = self._create_batch(config)
        started = self.processes.started
        self._runner(settings).run(batch_id)
        self.assertEqual(
            [(row.state, row.reason) for row in self.history.list_items(batch_id)],
            [(EncodeState.SKIPPED, NAME_EXISTS)] * 3,
        )
        self.assertEqual(self.processes.started, started)
        self.assertEqual(self.output_history.count_outputs(), 3)

    def test_replace_original_replaces_in_place_and_blocks_reencode(self) -> None:
        """원본 교체: 원래 경로만 결과로 바뀌고 보관, 출력 폴더는 생기지 않음"""
        config = self._config(RESULT_POLICY_REPLACE)
        rows = self._encode(config)
        for name, row in rows.items():
            self.assertIsNone(row.archive_path)
            self.assertEqual(row.output_path, self._source(name))
        self.assertEqual(sorted(os.listdir(self.root)), sorted(VIDEO_NAMES))
        self._assert_results({name: self._source(name) for name in VIDEO_NAMES})
        self._assert_not_reselected(self.root, config)

    def test_crashed_batch_resumes_and_history_alone_blocks_reencode(self) -> None:
        """인코딩 도중 강제 종료된 배치를 이어서 끝내고, 태그 없이 이력만으로도 다시 대상이 되지 않음"""
        config = self._config(RESULT_POLICY_ARCHIVE, ENCODE_TAG_MODE_OFF)
        batch_id, settings = self._create_batch(config)
        first = self._runner(settings)
        self.processes.interrupt = first.cancel_all
        with self.assertRaises(_SimulatedCrash):
            first.run(batch_id)

        self.assertEqual([o.cancelled for o in self.processes.outcomes], [True])
        self.assertNotEqual(self.processes.outcomes[0].returncode, 0)
        rows = self.history.list_items(batch_id)
        self.assertEqual(
            [row.state for row in rows], [EncodeState.RUNNING, EncodeState.PENDING, EncodeState.PENDING]
        )
        part = rows[0].part_path
        assert part is not None and rows[0].output_path is not None
        self.assertEqual(part, part_path_of(rows[0].output_path))
        self.assertTrue(os.path.isfile(part))
        self.assertEqual({name: _sha256(self._source(name)) for name in VIDEO_NAMES}, self.hashes)
        self.assertEqual(self.output_history.count_outputs(), 0)

        report = prepare_resume(self.history, batch_id, settings.args_revision)
        self.assertEqual((report.resumable, report.excluded, report.removed_parts), (3, 0, 1))
        self.assertFalse(os.path.exists(part))

        self._runner(settings).run(batch_id)
        self.assertEqual(
            [o.returncode for o in self.processes.outcomes[1:]], [0, 0, 0]
        )
        for name in self._done_rows(batch_id):
            archive = archive_path_of(self._source(name), config.execution.archive_dirname)
            self.assertEqual(_sha256(archive), self.hashes[name])
        self._assert_results({name: self._source(name) for name in VIDEO_NAMES}, ENCODE_TAG_MODE_OFF)
        self._assert_not_reselected(self.root, config)


if __name__ == "__main__":
    unittest.main()

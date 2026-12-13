"""본 인코딩 실행이 기록되는지 가짜 프로세스로 검증"""

import os
import tempfile
import threading
import unittest
from collections.abc import Sequence
from typing import Any

from src.core.command_history import STAGE_MAIN_ENCODE, clear, snapshot
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.encode_process import ProcessOutcome
from src.service.encode.encode_history import EncodeHistory
from src.service.encode.encode_job import EncodeJob, EncodeSettings, create_batch
from src.service.encode.encode_service import EncodeRunner

SOURCE_BYTES: int = 1024


class _FakeProcess:
    """시작과 대기를 흉내 내는 가짜 인코딩 프로세스"""

    def __init__(self, args: Sequence[str], returncode: int, *, cancelled: bool = False) -> None:
        self._args = list(args)
        self._returncode = returncode
        self._cancelled = cancelled

    def start(self) -> None:
        pass

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        if self._cancelled and os.path.basename(self._args[-1]).startswith("seg_"):
            # - 취소 시나리오는 본 인코딩에만 적용. 품질 시험 구간 인코딩은 끝까지 진행
            return ProcessOutcome(returncode=0, cancelled=False, stderr_tail=())
        return ProcessOutcome(
            returncode=None if self._cancelled else self._returncode,
            cancelled=self._cancelled,
            stderr_tail=(),
        )

    def cancel(self) -> None:
        pass

    def pause(self) -> None:
        pass

    def resume(self) -> None:
        pass

    def set_priority(self, name: str) -> None:
        pass


def _settings() -> EncodeSettings:
    return EncodeSettings(
        encoder="libx264",
        container_policy="keep",
        result_policy="archive",
        archive_dirname="_원본보관",
        output_dirname="_인코딩결과",
        name_conflict="skip",
        process_priority="normal",
        ffmpeg_path="",
        ffprobe_path="",
        concurrent_jobs=1,
        prevent_sleep=False,
        after_complete="none",
    )


def _probe(_path: str, _args: tuple[str, ...], _cancel: threading.Event) -> dict[str, Any]:
    """원본과 임시 파일 모두에 쓸 최소 스트림 레이아웃"""
    return {
        "streams": [
            {
                "index": 0, "codec_type": "video", "codec_name": "hevc",
                "width": 1920, "height": 1080, "pix_fmt": "yuv420p",
                "field_order": "progressive", "disposition": {"attached_pic": 0},
            },
            {"index": 1, "codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "10.0", "size": str(SOURCE_BYTES)},
    }


class MainEncodeRecordingTests(unittest.TestCase):
    """본 인코딩 한 번이 본 인코딩 단계 기록으로 남는지 검증"""

    def setUp(self) -> None:
        clear()
        self._tmp = tempfile.TemporaryDirectory()
        self.root: str = os.path.join(self._tmp.name, "work")
        os.makedirs(self.root)
        self.history = EncodeHistory(os.path.join(self._tmp.name, "video_cache.sqlite3"))
        self.source: str = os.path.join(self.root, "clip.mp4")
        with open(self.source, "wb") as handle:
            handle.write(b"s" * SOURCE_BYTES)

    def tearDown(self) -> None:
        self.history.close()
        self._tmp.cleanup()
        clear()

    def _run(self, returncode: int, *, cancelled: bool = False) -> None:
        settings = _settings()

        def factory(args: Sequence[str], _on_line: object) -> "_FakeProcess":
            return _FakeProcess(args, returncode, cancelled=cancelled)

        runner = EncodeRunner(
            self.history,
            settings,
            probe=_probe,
            process_factory=factory,
            on_event=lambda _event: None,
            cpu_count=1,
        )
        stat = os.stat(self.source)
        job = EncodeJob(
            filename="clip.mp4",
            root_dir=self.root,
            source_path=self.source,
            source_size=stat.st_size,
            source_mtime_ns=stat.st_mtime_ns,
            source_duration_sec=10.0,
            source_ext="mp4",
            fps=30.0,
            quality=22.0,
            purpose=GatePurpose.SAVING,
            output_size=None,
            scale_filter=None,
            maxrate_kbps=None,
        )
        batch_id = create_batch(self.history, settings, self.root, [job])
        try:
            runner.run(batch_id)
        finally:
            runner.close_output_history()

    def test_main_encode_records_stage_target_and_exit_code(self) -> None:
        """본 인코딩이 단계 이름, 대상 파일 이름, 종료 코드로 기록되는지 검증"""
        self._run(0)
        records = [record for record in snapshot() if record.stage == STAGE_MAIN_ENCODE]
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.target_name, "clip.mp4")
        self.assertEqual(record.exit_code, 0)
        self.assertEqual(record.args[0], "ffmpeg")

    def test_cancelled_main_encode_leaves_exit_code_empty(self) -> None:
        """취소된 본 인코딩은 종료 코드 없이 소요 시간만 채워 기록되는지 검증"""
        self._run(0, cancelled=True)
        records = [record for record in snapshot() if record.stage == STAGE_MAIN_ENCODE]
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertIsNone(record.exit_code)
        self.assertIsNotNone(record.elapsed_sec)


if __name__ == "__main__":
    unittest.main()

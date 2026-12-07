"""키프레임 교정 품질값 자동 조정 서비스(encode_quality_tuner) 단위 테스트"""

import os
import threading
import unittest
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from src.core.config import CONTAINER_POLICY_MP4
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.encode_plan import EncodePlan, build_encode_plan
from src.core.encode.encode_process import ProcessOutcome
from src.core.encode.encode_progress import ProgressSample
from src.core.encode.ffmpeg_command import build_sample_ffmpeg_args
from src.core.encode.stream_layout import parse_stream_layout
from src.core.quality_target import effective_quality_bitrate_k, to_encoder_quality
from src.service.encode.encode_events import EVENT_PHASE, EVENT_PROGRESS, EncodeEvent
from src.service.encode.encode_job import EncodeJob
from src.service.encode.encode_outcome import EncodeAttempt
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_quality_tuner import RetryWatch, tune_and_encode
from src.service.encode.encode_sample_engine import SampleGroupProcess

# - 대역 샘플 프로세스가 취소를 기다리는 시간. 취소가 오지 않아도 스스로 끝나도록 넉넉히 둠
STOP_WAIT_SEC: float = 10.0
# - 취소를 거는 보조 스레드가 실행 시작을 기다리는 한도. 부하가 커도 시작 신호를 놓치지 않게 함
GATE_WAIT_SEC: float = 10.0


class _FakeSampleProcess:
    """샘플 출력 파일을 지정 크기로 만들어 주는 가짜 프로세스"""

    def __init__(self, args: Sequence[str], size_by_quality: dict[str, int]) -> None:
        self._args = list(args)
        self._size_by_quality = size_by_quality

    def start(self) -> None:
        out_path = self._args[-1]
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        q_idx = self._args.index("-cq:v:0") + 1
        q_val = self._args[q_idx]
        size = self._size_by_quality.get(q_val, 1_000_000)
        Path(out_path).write_bytes(b"\x00" * size)

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        return ProcessOutcome(returncode=0, cancelled=False, stderr_tail=())

    def cancel(self) -> None:
        pass

    def pause(self) -> None:
        pass

    def resume(self) -> None:
        pass

    def set_priority(self, name: str) -> None:
        pass

    @property
    def pid(self) -> int | None:
        return None


class _RecordingSampleProcess(_FakeSampleProcess):
    """시작한 샘플 프로세스에 적용된 우선순위를 모으는 가짜 프로세스"""

    def __init__(self, args: Sequence[str], size_by_quality: dict[str, int], seen: list[str]) -> None:
        super().__init__(args, size_by_quality)
        self._seen = seen

    def set_priority(self, name: str) -> None:
        self._seen.append(name)


class TestEncodeQualityTuner(unittest.TestCase):
    """샘플 확인 2회 조정, 단계 이벤트, 본 인코딩 재시도 감시를 검증"""

    def test_tune_and_encode_runs_two_passes_and_retries_once(self) -> None:
        layout = parse_stream_layout(
            {"streams": [{"index": 0, "codec_type": "video", "codec_name": "h264", "bit_rate": "6000000"}]}
        )
        with TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "in.mp4")
            Path(src).write_bytes(b"x" * 50_000_000)
            job = EncodeJob(
                filename="in.mp4",
                root_dir=tmp,
                source_path=src,
                source_size=50_000_000,
                source_mtime_ns=1,
                source_duration_sec=60.0,
                source_ext="mp4",
                fps=30.0,
                quality=22.0,
                purpose=GatePurpose.KEYFRAME_FIX,
                output_size=None,
                scale_filter=None,
                maxrate_kbps=None,
                keyframe_increase_ratio=0.05,
            )
            plan = build_encode_plan(
                source_path=src,
                part_path=os.path.join(tmp, "out.mp4.part"),
                output_path=os.path.join(tmp, "out.mp4"),
                source_ext="mp4",
                encoder="hevc_nvenc",
                quality=22.0,
                fps=30.0,
                layout=layout,
                container_policy=CONTAINER_POLICY_MP4,
                tag_value="v=1;enc=hevc_nvenc;q=22.0",
            )
            events: list[EncodeEvent] = []
            # 1차(22.0) -> 5개 합계 11.5MB(전체 69MB 추정), 2차 -> 합계 6.25MB(전체 37.5MB 추정)
            size_map = {"22.0": 2_300_000}
            for q in [f"{x / 10:.1f}" for x in range(235, 281)]:
                size_map[q] = 1_250_000
            main_qualities: list[float] = []
            removed: list[str] = []

            def _run_main(active_plan: EncodePlan, watch: RetryWatch | None) -> EncodeAttempt:
                main_qualities.append(active_plan.quality)
                if watch is not None and len(main_qualities) == 1:
                    watch(
                        EncodeEvent(
                            kind=EVENT_PROGRESS,
                            batch_id=1,
                            source_path=src,
                            sample=ProgressSample(
                            frame=720,
                            fps=30.0,
                            quality=active_plan.quality,
                            bitrate_kbps=5000.0,
                            total_size_bytes=30_000_000,
                            out_time_sec=24.0,
                            speed=2.0,
                            finished=False,
                        ),
                        )
                    )
                    return EncodeAttempt(cancelled=True)
                return EncodeAttempt()

            final_plan, attempt = tune_and_encode(
                batch_id=1,
                job=job,
                plan=plan,
                layout=layout,
                ffmpeg_exec="ffmpeg",
                process_factory=lambda args, _cb: _FakeSampleProcess(args, size_map),
                abort=threading.Event(),
                emit=events.append,
                build_args=build_sample_ffmpeg_args,
                run_main=_run_main,
                cancel_for_retry=lambda: True,
                remove_part=removed.append,
            )
            self.assertEqual(len(main_qualities), 2)
            self.assertGreater(final_plan.quality, main_qualities[0])
            self.assertIn(f"q={final_plan.quality:.1f}", final_plan.tag_value)
            self.assertEqual(attempt.tune_retry_count, 1)
            self.assertEqual(len(removed), 1)
            self.assertIn("재시도 1회", attempt.tuning_reason)
            phase_stages = [e.phase.stage for e in events if e.kind == EVENT_PHASE and e.phase is not None]
            self.assertIn("sampling", phase_stages)
            self.assertIn("main", phase_stages)
            self.assertIn("retry", phase_stages)

    def test_sample_pass_cancels_running_processes_on_abort_and_cancel_one(self) -> None:
        """샘플 실행 중 전체 즉시 중지나 개별 중지를 받으면 실행 중인 샘플 프로세스를 취소하고 즉시 반환하는지 검증"""
        layout = parse_stream_layout({"streams": [{"index": 0, "codec_type": "video", "codec_name": "h264"}]})
        for use_cancel_one in (False, True):
            with self.subTest(use_cancel_one=use_cancel_one), TemporaryDirectory() as tmp:
                src = os.path.join(tmp, "in.mp4")
                Path(src).write_bytes(b"x" * 10_000_000)
                job = EncodeJob(
                    filename="in.mp4", root_dir=tmp, source_path=src, source_size=10_000_000,
                    source_mtime_ns=1, source_duration_sec=60.0, source_ext="mp4", fps=30.0,
                    quality=22.0, purpose=GatePurpose.KEYFRAME_FIX, output_size=None,
                    scale_filter=None, maxrate_kbps=None,
                )
                plan = build_encode_plan(
                    source_path=src, part_path=os.path.join(tmp, "out.mp4.part"),
                    output_path=os.path.join(tmp, "out.mp4"), source_ext="mp4",
                    encoder="hevc_nvenc", quality=22.0, fps=30.0, layout=layout,
                    container_policy=CONTAINER_POLICY_MP4, tag_value="v=1;q=22.0",
                )
                abort = threading.Event()
                control = PauseControl(abort=abort, clock=lambda: 0.0, notify=lambda _b, _p: None)
                cancelled_procs: list[int] = []
                started_gate = threading.Event()

                class _BlockingSampleProcess:
                    def __init__(self, gate: threading.Event, cancelled: list[int]) -> None:
                        self._stop = threading.Event()
                        self._gate = gate
                        self._cancelled = cancelled

                    def start(self) -> None:
                        self._gate.set()

                    def wait(self, timeout: float | None = None) -> ProcessOutcome:
                        self._stop.wait(STOP_WAIT_SEC)
                        return ProcessOutcome(returncode=None, cancelled=self._stop.is_set(), stderr_tail=())

                    def cancel(self) -> None:
                        self._cancelled.append(1)
                        self._stop.set()

                    def pause(self) -> None:
                        pass

                    def resume(self) -> None:
                        pass

                    def set_priority(self, name: str) -> None:
                        pass

                    @property
                    def pid(self) -> int | None:
                        return None

                def _trigger_stop(
                    gate: threading.Event = started_gate,
                    cancel_one: bool = use_cancel_one,
                    ctrl: PauseControl = control,
                    source: str = src,
                    ev: threading.Event = abort,
                ) -> None:
                    # - 시작 신호가 늦게 와도 취소를 놓치지 않도록 넉넉히 기다림
                    gate.wait(GATE_WAIT_SEC)
                    if cancel_one:
                        ctrl.cancel_one(source)
                    else:
                        ev.set()
                        ctrl.cancel_all()

                stopper = threading.Thread(target=_trigger_stop, daemon=True)
                stopper.start()
                _plan, attempt = tune_and_encode(
                    batch_id=1, job=job, plan=plan, layout=layout, ffmpeg_exec="ffmpeg",
                    process_factory=lambda _args, _cb, g=started_gate, c=cancelled_procs: _BlockingSampleProcess(g, c),
                    abort=abort, emit=lambda _e: None, build_args=build_sample_ffmpeg_args,
                    run_main=lambda _p, _w: EncodeAttempt(), cancel_for_retry=lambda: True,
                    remove_part=lambda _p: None, control=control,
                )
                stopper.join(GATE_WAIT_SEC)
                self.assertFalse(stopper.is_alive(), "취소를 거는 스레드가 제 시간에 끝나지 않았습니다")
                self.assertTrue(attempt.cancelled)
                self.assertGreaterEqual(len(cancelled_procs), 1)

    def test_tune_and_encode_forwards_process_priority_to_sample_processes(self) -> None:
        """tune_and_encode가 설정 우선순위를 1차 샘플 프로세스에 전달하는지 검증"""
        layout = parse_stream_layout({"streams": [{"index": 0, "codec_type": "video", "codec_name": "h264"}]})
        with TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "in.mp4")
            Path(src).write_bytes(b"x" * 10_000_000)
            job = EncodeJob(
                filename="in.mp4", root_dir=tmp, source_path=src, source_size=10_000_000,
                source_mtime_ns=1, source_duration_sec=60.0, source_ext="mp4", fps=30.0,
                quality=22.0, purpose=GatePurpose.KEYFRAME_FIX, output_size=None,
                scale_filter=None, maxrate_kbps=None,
            )
            plan = build_encode_plan(
                source_path=src, part_path=os.path.join(tmp, "out.mp4.part"),
                output_path=os.path.join(tmp, "out.mp4"), source_ext="mp4",
                encoder="hevc_nvenc", quality=22.0, fps=30.0, layout=layout,
                container_policy=CONTAINER_POLICY_MP4, tag_value="v=1;q=22.0",
            )
            seen: list[str] = []
            tune_and_encode(
                batch_id=1, job=job, plan=plan, layout=layout, ffmpeg_exec="ffmpeg",
                process_factory=lambda args, _cb: _RecordingSampleProcess(args, {}, seen),
                abort=threading.Event(), emit=lambda _e: None, build_args=build_sample_ffmpeg_args,
                run_main=lambda _p, _w: EncodeAttempt(), cancel_for_retry=lambda: True,
                remove_part=lambda _p: None, process_priority="below_normal",
            )
        self.assertTrue(seen)
        self.assertEqual(set(seen), {"below_normal"})

    def test_retry_watch_uses_encoder_scale_for_integer_tick(self) -> None:
        """재시도 감시가 인코더 정수 눈금으로 스냅해 FFmpeg 인자에서 값이 바뀌지 않는지 검증"""
        watch = RetryWatch(
            forward=lambda _e: None,
            duration_sec=60.0,
            current_q=22.0,
            q_max=28.0,
            target_total_bytes=40_000_000,
            slope_k=effective_quality_bitrate_k("libsvtav1"),
            integer_scale=True,
            request_retry=lambda _q: True,
            encoder="libsvtav1",
        )
        watch(
            EncodeEvent(
                kind=EVENT_PROGRESS,
                batch_id=1,
                source_path="in.mp4",
                sample=ProgressSample(
                    frame=720,
                    fps=30.0,
                    quality=22.0,
                    bitrate_kbps=5000.0,
                    total_size_bytes=30_000_000,
                    out_time_sec=24.0,
                    speed=2.0,
                    finished=False,
                ),
            )
        )
        retry_q = watch.retry_quality
        assert retry_q is not None
        self.assertGreaterEqual(retry_q, 22.0)
        self.assertLessEqual(retry_q, 28.0)
        mapped = to_encoder_quality(retry_q, encoder="libsvtav1", integer_scale=True)
        self.assertEqual(mapped, float(int(mapped)))
        self.assertAlmostEqual(to_encoder_quality(retry_q, encoder="libsvtav1"), mapped, places=9)

    def test_sample_group_process_propagates_pause_and_resume(self) -> None:
        """SampleGroupProcess가 등록된 프로세스에 일시중지와 재개를 전파하는지 검증"""
        events: list[str] = []

        class _StubProc:
            def start(self) -> None:
                pass

            def wait(self, timeout: float | None = None) -> ProcessOutcome:
                return ProcessOutcome(returncode=0, cancelled=False, stderr_tail=())

            def cancel(self) -> None:
                events.append("cancel")

            def pause(self) -> None:
                events.append("pause")

            def resume(self) -> None:
                events.append("resume")

            def set_priority(self, name: str) -> None:
                pass

            @property
            def pid(self) -> int | None:
                return None

        group = SampleGroupProcess()
        proc = _StubProc()
        self.assertTrue(group.launch(proc))
        group.pause()
        group.resume()
        self.assertIsNone(group.pid)
        self.assertEqual(group.wait().returncode, 0)
        self.assertEqual(events, ["pause", "resume"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

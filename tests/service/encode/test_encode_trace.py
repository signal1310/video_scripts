"""인코딩 추적 로그 형식과 단계 계시 도우미 검증"""

import logging
import os
import tempfile
import threading
import unittest
from unittest import mock

from src.core.analysis.file_fingerprint import compute_fingerprint
from src.core.diagnostics.encode_trace_log import (
    install_encode_trace_log,
    remove_encode_trace_log,
)
from src.core.diagnostics.encode_trace_tokens import (
    TraceTokenRegistry,
    register_trace_token,
    trace_token_of,
)
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.encode_progress import ProgressSample
from src.service.encode import encode_trace
from src.service.encode.encode_events import EVENT_PROGRESS, EncodeEvent
from src.service.encode.encode_job import EncodeJob, job_from_json, job_to_json
from src.service.encode.encode_trace import (
    END_ERROR,
    EV_START,
    TRACE_INTERVAL_SEC,
    TRACE_LOGGER_NAME,
    FingerprintCache,
    ItemTrace,
    ProgressTrace,
    TraceIdentityRegistry,
    TraceThrottle,
    filename_of,
    format_trace,
    identity_of,
    item_start_fields,
    register_content_token,
    register_identity,
    register_item_trace,
    trace,
    trace_batch_start,
    trace_replace,
    trace_stage,
)


class TestFormatTrace(unittest.TestCase):
    """한 줄 형식: 접두사, 배치 번호, 딸림표로 감싼 파일 이름, 단계, 사건, 필드 순서"""

    def test_line_keeps_prefix_order_and_quoted_filename(self) -> None:
        line = format_trace(7, "편집 본.mp4", "probe", "end", {"sec": 1.234, "result": "ok"})
        self.assertEqual(
            line,
            '[인코딩 추적] b=7 v="편집 본.mp4" stage=probe ev=end sec=1.23 result=ok',
        )

    def test_floats_use_two_decimals_for_sec_and_three_otherwise(self) -> None:
        line = format_trace(1, "a.mp4", "plan", "info", {"sec": 0.5, "ratio": 0.12345})
        self.assertIn("sec=0.50", line)
        self.assertIn("ratio=0.123", line)

    def test_booleans_none_and_spaced_text_are_single_tokens(self) -> None:
        line = format_trace(
            2,
            "a.mp4",
            "plan",
            "info",
            {"downscale": True, "maxrate": None, "verdict": "축소 인코딩", "note": 'say "x"'},
        )
        self.assertIn("downscale=1", line)
        self.assertIn("maxrate=-", line)
        self.assertIn('verdict="축소 인코딩"', line)
        self.assertIn("note=\"say 'x'\"", line)

    def test_filename_of_keeps_only_the_last_name(self) -> None:
        self.assertEqual(filename_of(r"C:\media\clip.mp4"), "clip.mp4")

    def test_trace_logs_one_debug_line_on_the_trace_logger(self) -> None:
        with self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG") as captured:
            trace(3, "clip.mp4", "batch", event=EV_START, workers=2)
        self.assertEqual(len(captured.records), 1)
        self.assertEqual(
            captured.records[0].getMessage(),
            '[인코딩 추적] b=3 v="clip.mp4" stage=batch ev=start workers=2',
        )

    def test_trace_does_not_raise_for_unprintable_values(self) -> None:
        broken = object()

        class _Angry:
            def __str__(self) -> str:
                raise ValueError("no text")

        # - 기본 로거 레벨은 WARNING이라 DEBUG를 켜지 않으면 trace가 포맷 전에 반환함
        with (
            mock.patch.object(encode_trace.logger, "isEnabledFor", return_value=True),
            mock.patch.object(encode_trace.logger, "debug") as debug,
        ):
            trace(4, "clip.mp4", "plan", broken=broken, angry=_Angry())
        debug.assert_not_called()

    def test_control_characters_are_replaced_so_a_record_stays_one_line(self) -> None:
        with self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG") as captured:
            trace(4, "clip.mp4", "plan", reason="첫 줄\n둘째 줄\t끝")
        self.assertEqual(len(captured.records), 1)
        message = captured.records[0].getMessage()
        self.assertNotIn("\n", message)
        self.assertNotIn("\t", message)
        self.assertIn('reason="첫 줄 둘째 줄 끝"', message)


class TestTraceStage(unittest.TestCase):
    """단계 도우미: 시작 줄과 소요 시간이 붙은 끝 줄을 남기고 예외는 올려보냄"""

    def test_start_and_end_lines_carry_seconds_and_result(self) -> None:
        ticks = iter([10.0, 13.5])
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs, trace_stage(5, "clip.mp4", "main_encode", clock=lambda: next(ticks)) as stage:
            stage.add(quality=22.0)
        first, last = (record.getMessage() for record in logs.records)
        self.assertTrue(first.endswith("stage=main_encode ev=start"))
        self.assertIn("ev=end", last)
        self.assertIn("sec=3.50", last)
        self.assertIn("end=ok", last)
        self.assertIn("quality=22.00", last)

    def test_finish_marks_skip_or_cancel_reasons(self) -> None:
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs, trace_stage(5, "clip.mp4", "precheck") as stage:
            stage.finish("skip")
        self.assertIn("end=skip", logs.records[-1].getMessage())

    def test_exception_path_marks_error_and_propagates(self) -> None:
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs, self.assertRaises(RuntimeError), trace_stage(6, "clip.mp4", "gate"):
            raise RuntimeError("boom")
        last = logs.records[-1].getMessage()
        self.assertIn("ev=end", last)
        self.assertIn(f"end={END_ERROR}", last)

    def test_elapsed_base_is_the_creation_time(self) -> None:
        ticks = iter([100.0, 102.25, 102.25])
        stage = trace_stage(1, "a.mp4", "probe", clock=lambda: next(ticks))
        with self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG"), stage:
            pass
        self.assertAlmostEqual(stage.elapsed_sec, 2.25)


class TestTraceThrottle(unittest.TestCase):
    """진행 정보 줄은 주기마다 한 번만 허용"""

    def test_first_line_passes_then_waits_for_the_interval(self) -> None:
        throttle = TraceThrottle()
        self.assertTrue(throttle.allow(100.0))
        self.assertFalse(throttle.allow(100.0 + TRACE_INTERVAL_SEC / 2))
        self.assertTrue(throttle.allow(100.0 + TRACE_INTERVAL_SEC))


class TestProgressTrace(unittest.TestCase):
    """본 인코딩 진행 줄은 5초에 한 번만 남기고 화면 이벤트는 모두 넘김"""

    def _event(self, out_time: float, total: int, projected: int) -> EncodeEvent:
        return EncodeEvent(
            kind=EVENT_PROGRESS,
            batch_id=9,
            source_path=r"C:\work\clip.mp4",
            sample=ProgressSample(
                frame=None,
                fps=None,
                quality=None,
                bitrate_kbps=None,
                total_size_bytes=total,
                out_time_sec=out_time,
                speed=1.25,
                finished=False,
            ),
            projected_bytes=projected,
        )

    def test_progress_lines_are_throttled_to_one_per_interval(self) -> None:
        now = {"at": 100.0}
        progress = ProgressTrace(9, "clip.mp4", clock=lambda: now["at"])
        seen: list[EncodeEvent] = []
        sink = progress.wrap(seen.append)
        with self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG") as captured:
            sink(self._event(10.0, 1000, 4000))
            now["at"] += 2.0
            sink(self._event(12.0, 1200, 4800))
            now["at"] += TRACE_INTERVAL_SEC
            sink(self._event(18.0, 1800, 7200))
        self.assertEqual(len(seen), 3)
        lines = [record.getMessage() for record in captured.records]
        self.assertEqual(len(lines), 2)
        self.assertIn('b=9 v="clip.mp4" stage=progress', lines[0])
        self.assertIn("pos=10.000", lines[0])
        self.assertIn("speed=1.250", lines[0])
        self.assertIn("bytes=1000", lines[0])
        self.assertIn("projected=4000", lines[0])
        self.assertIn("pos=18.000", lines[1])


class TestItemStartFields(unittest.TestCase):
    """항목 시작 줄 필드: fps와 크롭 크기, 그리고 필터 문자열 제외"""

    def test_fields_carry_fps_and_crop_size_from_the_crop_filter(self) -> None:
        fields = item_start_fields(
            path=r"C:\media\clip.mp4", purpose="saving", quality=22.0, fps=24000 / 1001,
            baseline_quality=None, precise_tune=False, duration_sec=60.0, source_bytes=10,
            source_width=1920, source_height=1080, output_size=None, scale_filter=None,
            crop_filter="crop=508:900:4:0", maxrate_kbps=None, target_kbps=None,
            manual_downscale=False, downscale_decision="", designation=False,
        )
        self.assertEqual(fields["fps"], 24000 / 1001)
        self.assertEqual(fields["crop_size"], "508x900")
        self.assertEqual(fields["crop_filter"], "crop=508:900:4:0")

    def test_crop_size_is_the_placeholder_without_a_filter(self) -> None:
        fields = item_start_fields(
            path="clip.mp4", purpose="saving", quality=22.0, fps=30.0, baseline_quality=None,
            precise_tune=False, duration_sec=60.0, source_bytes=10, source_width=None,
            source_height=None, output_size=None, scale_filter=None, crop_filter=None,
            maxrate_kbps=None, target_kbps=None, manual_downscale=False,
            downscale_decision="", designation=False,
        )
        self.assertEqual(fields["crop_size"], "-")


class TestIdentity(unittest.TestCase):
    """원본 경로에서 만든 논리 파일 이름이 모든 호출 지점에서 같은 토큰이 되는지 검증"""

    def _enable_trace_logs(self) -> None:
        """추적 로거가 DEBUG를 받게 해 내용 지문을 읽는 경로를 켬"""
        trace_logger = logging.getLogger(TRACE_LOGGER_NAME)
        previous = trace_logger.level
        trace_logger.setLevel(logging.DEBUG)
        self.addCleanup(trace_logger.setLevel, previous)

    def test_item_control_and_tuner_lines_share_one_token(self) -> None:
        """항목, 제어, 샘플 튜닝 줄이 같은 영상에 같은 내용 토큰을 쓰는지 검증"""
        logical = "sub/clip.mp4"
        self._enable_trace_logs()
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "clip.mp4")
            with open(source, "wb") as handle:
                handle.write(b"video-bytes")
            size = os.path.getsize(source)
            expected = f"f-{compute_fingerprint(source, size)[:12]}"
            register_identity(source, logical)
            session = install_encode_trace_log(tmp)
            try:
                register_content_token(12, source, logical, size)
                self.assertEqual(identity_of(source), logical)
                ItemTrace(12, identity_of(source)).start(quality=22.0)
                trace(12, identity_of(source), "control", action="pause_one", applied=True)
                trace(12, identity_of(source), "tune_search", event="end", end="ok", quality=21.0)
            finally:
                remove_encode_trace_log(session)
            with open(session.path, encoding="utf-8") as handle:
                lines = handle.read().splitlines()
        token = expected
        self.assertEqual(len(lines), 3)
        for line in lines:
            self.assertIn(f'v="{token}"', line)
            self.assertNotIn("clip.mp4", line)
            self.assertNotIn("video-bytes", line)

    def test_unregistered_path_falls_back_to_the_last_name(self) -> None:
        """등록되지 않은 원본 경로는 마지막 이름을 그대로 씀"""
        self.assertEqual(identity_of(r"C:\media\other.mp4"), "other.mp4")

    def test_same_bytes_under_different_names_share_a_token_and_different_bytes_do_not(self) -> None:
        """다른 폴더의 같은 내용은 같은 토큰, 내용이 다르면 다른 토큰인지 검증"""
        self._enable_trace_logs()
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            same_a = os.path.join(first, "a.mp4")
            same_b = os.path.join(second, "b.mp4")
            other = os.path.join(second, "c.mp4")
            for path, payload in ((same_a, b"same-bytes"), (same_b, b"same-bytes"), (other, b"other-bytes")):
                with open(path, "wb") as handle:
                    handle.write(payload)
            session = install_encode_trace_log(first)
            try:
                register_content_token(31, same_a, "first/a.mp4", os.path.getsize(same_a))
                register_content_token(32, same_b, "second/b.mp4", os.path.getsize(same_b))
                register_content_token(33, other, "second/c.mp4", os.path.getsize(other))
                token_a = trace_token_of(31, "first/a.mp4")
                token_b = trace_token_of(32, "second/b.mp4")
                token_c = trace_token_of(33, "second/c.mp4")
            finally:
                remove_encode_trace_log(session)
        self.assertIsNotNone(token_a)
        self.assertEqual(token_a, token_b)
        self.assertNotEqual(token_a, token_c)

    def test_register_item_trace_keeps_the_content_token_after_registry_restart(self) -> None:
        """등록부가 새로 만들어진 다시 시작 상황에서도 같은 영상은 같은 내용 토큰을 씀"""
        self._enable_trace_logs()
        with tempfile.TemporaryDirectory() as tmp:
            # - 하위 폴더에 두어 논리 파일 이름이 마지막 이름과 달라야 경로 등록 여부를 확인할 수 있음
            folder = os.path.join(tmp, "sub")
            os.makedirs(folder)
            source = os.path.join(folder, "clip.mp4")
            with open(source, "wb") as handle:
                handle.write(b"restart-bytes")
            size = os.path.getsize(source)
            logical = "sub/clip.mp4"
            expected = f"f-{compute_fingerprint(source, size)[:12]}"
            session = install_encode_trace_log(tmp)
            try:
                register_item_trace(41, source, logical, size)
                self.assertEqual(trace_token_of(41, logical), expected)
                self.assertEqual(identity_of(source), logical)
                with mock.patch(
                    "src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", TraceTokenRegistry()
                ):
                    register_item_trace(41, source, logical, size)
                    self.assertEqual(trace_token_of(41, logical), expected)
                    self.assertEqual(identity_of(source), logical)
            finally:
                remove_encode_trace_log(session)

    def test_register_content_token_skips_the_file_when_trace_logs_are_off(self) -> None:
        """추적 로거가 DEBUG를 받지 않으면 내용 지문을 읽지 않음"""
        with mock.patch.object(encode_trace.logger, "isEnabledFor", return_value=False), mock.patch.object(
            encode_trace, "compute_fingerprint"
        ) as fingerprint:
            register_content_token(42, "clip.mp4", "sub/clip.mp4", 10)
        fingerprint.assert_not_called()

    def _start_batch(self, batch_id: int) -> None:
        trace_batch_start(
            batch_id, encoder="libx265", workers=2, speed_factor=1.5, precise_mode="off",
            vmaf_min=95.0, ssim_min=0.99, delta_max=6.0, budget_sec=180.0,
            early_margin=1.2, result_policy="separate", name_conflict="number",
            priority="normal", targets=1, resumed=False,
        )

    def test_identity_registry_is_thread_safe_under_concurrent_use(self) -> None:
        """여러 스레드가 동시에 등록하고 조회해도 등록한 논리 이름을 잃지 않는지 검증"""
        registry = TraceIdentityRegistry()
        errors: list[BaseException] = []
        barrier = threading.Barrier(4)

        def worker(index: int) -> None:
            try:
                barrier.wait(2.0)
                for offset in range(80):
                    source = rf"C:\media\thread{index}\clip_{offset}.mp4"
                    logical = f"thread{index}/clip_{offset}.mp4"
                    register_identity(source, logical)
                    found = identity_of(source)
                    if found != logical:
                        raise AssertionError(f"{source}: {found}")
            except BaseException as error:
                errors.append(error)

        with mock.patch.object(encode_trace, "_IDENTITIES", registry):
            threads = [threading.Thread(target=worker, args=(index,)) for index in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(5.0)
        self.assertEqual(errors, [])
        self.assertEqual(len(registry), 4 * 80)

    def test_identity_registry_is_bounded_and_releases_finished_batch_entries(self) -> None:
        """상한을 넘으면 오래된 항목을 버리고 새 배치가 시작되면 지난 배치 항목을 지우는지 검증"""
        bounded = TraceIdentityRegistry(max_entries=3)
        with mock.patch.object(encode_trace, "_IDENTITIES", bounded):
            for index in range(6):
                register_identity(rf"C:\media\clip_{index}.mp4", f"dir/clip_{index}.mp4")
            self.assertEqual(len(bounded), 3)
            self.assertIn(r"C:\media\clip_5.mp4", bounded)
            self.assertNotIn(r"C:\media\clip_0.mp4", bounded)
            self.assertEqual(identity_of(r"C:\media\clip_5.mp4"), "dir/clip_5.mp4")
            self.assertEqual(identity_of(r"C:\media\clip_0.mp4"), "clip_0.mp4")
            bounded.clear()
            self.assertEqual(len(bounded), 0)
            bounded.register("clip.mp4", "dir/clip.mp4")
            self.assertEqual(len(bounded), 1)
            bounded.clear()
            self.assertEqual(identity_of("clip.mp4"), "clip.mp4")
            self.assertNotIn(123, bounded)
        registry = TraceIdentityRegistry()
        with (
            mock.patch.object(encode_trace, "_IDENTITIES", registry),
            mock.patch("src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", TraceTokenRegistry()),
        ):
            pre_batch = r"C:\media\pre.mp4"
            active = r"C:\media\active.mp4"
            register_identity(pre_batch, "folder/pre.mp4")
            self._start_batch(1)
            self.assertEqual(identity_of(pre_batch), "folder/pre.mp4")
            register_identity(active, "folder/active.mp4", 1)
            self.assertEqual(identity_of(active), "folder/active.mp4")
            self._start_batch(2)
            self.assertEqual(identity_of(pre_batch), "pre.mp4")
            self.assertEqual(identity_of(active), "active.mp4")
            self.assertNotIn(active, registry)

    def test_active_batch_identity_from_job_from_json_is_released_on_next_batch(self) -> None:
        """활성 배치에서 기록 복원으로 등록한 신원은 다음 배치 시작 때 지워지고 복원 자체는 표를 바꾸지 않음"""
        registry = TraceIdentityRegistry()
        job = EncodeJob(
            filename="sub/active.mp4",
            root_dir=r"C:\media",
            source_path=r"C:\media\sub\active.mp4",
            source_size=10,
            source_mtime_ns=1,
            source_duration_sec=2.0,
            source_ext="mp4",
            fps=30.0,
            quality=22.0,
            purpose=GatePurpose.SAVING,
            output_size=None,
            scale_filter=None,
            maxrate_kbps=None,
        )
        plan = job_to_json(job)
        with mock.patch.object(encode_trace, "_IDENTITIES", registry):
            self._start_batch(1)
            restored = job_from_json(plan)
            self.assertNotIn(restored.source_path, registry)
            register_identity(restored.source_path, restored.filename, 1)
            self.assertEqual(identity_of(restored.source_path), "sub/active.mp4")
            self._start_batch(2)
            self.assertNotIn(restored.source_path, registry)
            self.assertEqual(identity_of(restored.source_path), "active.mp4")

    def test_identity_registered_before_next_batch_survives_batch_start(self) -> None:
        """배치 1 진행 중 다음 배치용으로 등록한 신원이 배치 2 시작 뒤에도 남고 같은 토큰을 쓰는지 검증"""
        self._enable_trace_logs()
        registry = TraceIdentityRegistry()
        with (
            mock.patch.object(encode_trace, "_IDENTITIES", registry),
            mock.patch("src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", TraceTokenRegistry()),
            tempfile.TemporaryDirectory() as tmp,
        ):
            folder = os.path.join(tmp, "sub")
            os.makedirs(folder)
            source = os.path.join(folder, "queued.mp4")
            with open(source, "wb") as handle:
                handle.write(b"queued-bytes")
            size = os.path.getsize(source)
            logical = "sub/queued.mp4"
            expected = f"f-{compute_fingerprint(source, size)[:12]}"
            self._start_batch(1)
            register_identity(source, logical)
            self._start_batch(2)
            self.assertEqual(identity_of(source), logical)
            self.assertIn(source, registry)
            session = install_encode_trace_log(tmp)
            try:
                register_content_token(2, source, identity_of(source), size)
                self.assertEqual(trace_token_of(2, identity_of(source)), expected)
                register_item_trace(2, source, logical, size)
                self.assertEqual(trace_token_of(2, logical), expected)
                trace(2, identity_of(source), "item", event="start", quality=22.0)
            finally:
                remove_encode_trace_log(session)
            with open(session.path, encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn(f'v="{expected}"', text)
            self.assertNotIn(logical, text)
            self.assertNotIn("queued.mp4", text)

    def test_current_batch_identities_survive_beyond_the_capacity(self) -> None:
        """현재 배치에 상한보다 많은 영상을 등록해도 논리 이름을 잃지 않고 지난 배치 항목만 버리는지 검증"""
        registry = TraceIdentityRegistry(max_entries=3)
        with mock.patch.object(encode_trace, "_IDENTITIES", registry):
            registry.begin_batch(70)
            register_identity(r"C:\media\old.mp4", "dir/old.mp4", 69)
            paths = [rf"C:\media\clip_{index}.mp4" for index in range(8)]
            for index, path in enumerate(paths):
                register_identity(path, f"dir/clip_{index}.mp4", 70)
            for index, path in enumerate(paths):
                self.assertEqual(identity_of(path), f"dir/clip_{index}.mp4")
            self.assertEqual(identity_of(r"C:\media\old.mp4"), "old.mp4")
            self.assertEqual(len(registry), len(paths))

    def test_eviction_keeps_a_new_entry_when_the_current_batch_fills_the_registry(self) -> None:
        """상한이 찬 현재 배치에서 지난 배치 교체 재시도 신원을 등록해도 새 항목과 토큰이 남는지 검증"""
        self._enable_trace_logs()
        registry = TraceIdentityRegistry(max_entries=2)
        with (
            mock.patch.object(encode_trace, "_IDENTITIES", registry),
            mock.patch("src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", TraceTokenRegistry()),
            tempfile.TemporaryDirectory() as tmp,
        ):
            current = [os.path.join(tmp, f"current_{index}.mp4") for index in range(2)]
            retried = os.path.join(tmp, "retried.mp4")
            for path in current:
                with open(path, "wb") as handle:
                    handle.write(b"current-bytes")
            with open(retried, "wb") as handle:
                handle.write(b"retried-bytes")
            size = os.path.getsize(retried)
            logical = "dir/retried.mp4"
            expected = f"f-{compute_fingerprint(retried, size)[:12]}"
            self._start_batch(60)
            self._start_batch(61)
            for index, path in enumerate(current):
                register_identity(path, f"dir/current_{index}.mp4", 61)
            self.assertEqual(len(registry), 2)
            session = install_encode_trace_log(tmp)
            try:
                register_item_trace(60, retried, logical, size)
            finally:
                remove_encode_trace_log(session)
            # - 현재 배치 항목은 상한을 넘어도 버리지 않아 새 항목과 함께 모두 남음
            self.assertEqual(len(registry), 3)
            self.assertIn(retried, registry)
            self.assertEqual(identity_of(retried), logical)
            self.assertEqual(trace_token_of(60, logical), expected)
            self.assertIn(current[0], registry)
            self.assertIn(current[1], registry)
            # - 새 항목이 아닌 지난 배치 항목이 있으면 현재 배치 항목보다 먼저 버림
            registry.clear()
            registry.begin_batch(61)
            register_identity(current[0], "dir/current_0.mp4", 61)
            register_identity(retried, "dir/retried.mp4", 59)
            register_identity(current[1], "dir/current_1.mp4", 61)
            self.assertIn(current[0], registry)
            self.assertIn(current[1], registry)
            self.assertNotIn(retried, registry)

    def test_replace_pending_retry_after_cleanup_keeps_identity_and_token(self) -> None:
        """새 배치 정리 뒤 지난 배치 교체 재시도가 같은 논리 이름과 내용 토큰을 쓰는지 검증"""
        self._enable_trace_logs()
        with (
            mock.patch.object(encode_trace, "_IDENTITIES", TraceIdentityRegistry()),
            mock.patch("src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", TraceTokenRegistry()),
            tempfile.TemporaryDirectory() as tmp,
        ):
            folder = os.path.join(tmp, "sub")
            os.makedirs(folder)
            source = os.path.join(folder, "clip.mp4")
            with open(source, "wb") as handle:
                handle.write(b"retry-bytes")
            size = os.path.getsize(source)
            logical = "sub/clip.mp4"
            expected = f"f-{compute_fingerprint(source, size)[:12]}"
            session = install_encode_trace_log(tmp)
            try:
                self._start_batch(60)
                register_item_trace(60, source, logical, size)
                self._start_batch(61)
                self.assertEqual(identity_of(source), "clip.mp4")
                self.assertIsNone(trace_token_of(60, logical))
                register_item_trace(60, source, logical, size)
                self.assertEqual(identity_of(source), logical)
                self.assertEqual(trace_token_of(60, logical), expected)
                trace_replace(60, source, action="retry", end="fail")
            finally:
                remove_encode_trace_log(session)
            with open(session.path, encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn(f'v="{expected}"', text)
            self.assertNotIn(logical, text)
            self.assertNotIn("clip.mp4", text)

    def test_duplicate_content_tokens_stay_stable_after_the_next_batch_starts(self) -> None:
        """같은 내용의 두 영상이 다음 배치 시작 뒤 거꾸로 재등록돼도 처음 받은 서로 다른 토큰을 되찾는지 검증"""
        self._enable_trace_logs()
        with (
            mock.patch.object(encode_trace, "_IDENTITIES", TraceIdentityRegistry()),
            mock.patch.object(encode_trace, "_FINGERPRINTS", FingerprintCache()),
            mock.patch("src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", TraceTokenRegistry()),
            tempfile.TemporaryDirectory() as tmp,
        ):
            sources: dict[str, str] = {}
            for name in ("a", "b"):
                sources[name] = os.path.join(tmp, f"{name}.mp4")
                with open(sources[name], "wb") as handle:
                    handle.write(b"identical-bytes")
            size = os.path.getsize(sources["a"])
            session = install_encode_trace_log(tmp)
            try:
                self._start_batch(60)
                register_item_trace(60, sources["a"], "dir/a.mp4", size)
                register_item_trace(60, sources["b"], "dir/b.mp4", size)
                first_a = trace_token_of(60, "dir/a.mp4")
                first_b = trace_token_of(60, "dir/b.mp4")
                self.assertIsNotNone(first_a)
                self.assertNotEqual(first_a, first_b)
                self._start_batch(61)
                self.assertIsNone(trace_token_of(60, "dir/a.mp4"))
                with mock.patch.object(
                    encode_trace, "compute_fingerprint", side_effect=AssertionError("원본을 읽음")
                ):
                    register_item_trace(60, sources["b"], "dir/b.mp4", size, read_fingerprint=False)
                    register_item_trace(60, sources["a"], "dir/a.mp4", size, read_fingerprint=False)
                self.assertEqual(trace_token_of(60, "dir/b.mp4"), first_b)
                self.assertEqual(trace_token_of(60, "dir/a.mp4"), first_a)
            finally:
                remove_encode_trace_log(session)

    def test_ui_replace_trace_reuses_worker_fingerprint_without_reading_source(self) -> None:
        """화면 스레드 교체 대기 줄은 이미 읽은 지문이나 등록된 토큰을 쓰고 원본을 다시 읽지 않음"""
        self._enable_trace_logs()
        with (
            mock.patch.object(encode_trace, "_IDENTITIES", TraceIdentityRegistry()),
            mock.patch.object(encode_trace, "_FINGERPRINTS", FingerprintCache()),
            mock.patch("src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", TraceTokenRegistry()),
            tempfile.TemporaryDirectory() as tmp,
        ):
            folder = os.path.join(tmp, "sub")
            os.makedirs(folder)
            source = os.path.join(folder, "clip.mp4")
            with open(source, "wb") as handle:
                handle.write(b"ui-bytes")
            size = os.path.getsize(source)
            logical = "sub/clip.mp4"
            expected = f"f-{compute_fingerprint(source, size)[:12]}"
            session = install_encode_trace_log(tmp)
            try:
                self._start_batch(60)
                register_item_trace(60, source, logical, size)
                self.assertEqual(trace_token_of(60, logical), expected)
                self._start_batch(61)
                self.assertIsNone(trace_token_of(60, logical))
                with mock.patch.object(
                    encode_trace, "compute_fingerprint", side_effect=AssertionError("원본을 읽음")
                ) as fingerprint:
                    register_item_trace(60, source, logical, size, read_fingerprint=False)
                    register_item_trace(60, source, logical, size, read_fingerprint=False)
                fingerprint.assert_not_called()
                self.assertEqual(trace_token_of(60, logical), expected)
                self.assertEqual(identity_of(source), logical)
                other_logical = "sub/other.mp4"
                register_item_trace(
                    60, os.path.join(folder, "other.mp4"), other_logical, size, read_fingerprint=False
                )
                self.assertEqual(identity_of(os.path.join(folder, "other.mp4")), other_logical)
                self.assertIsNone(trace_token_of(60, other_logical))
            finally:
                remove_encode_trace_log(session)

    def test_fingerprint_cache_is_bounded_and_keeps_recent_entries(self) -> None:
        """지문 기억 표는 상한을 넘으면 오래된 항목부터 버리고 최근 항목을 유지"""
        cache = FingerprintCache(max_entries=2)
        cache.remember(1, "first/a.mp4", "a" * 32)
        cache.remember(1, "second/b.mp4", "b" * 32)
        self.assertEqual(cache.get(1, "first/a.mp4"), "a" * 32)
        cache.remember(1, "third/c.mp4", "c" * 32)
        self.assertIsNone(cache.get(1, "second/b.mp4"))
        self.assertEqual(cache.get(1, "third/c.mp4"), "c" * 32)
        self.assertIsNone(cache.get(2, "third/c.mp4"))
        cache.remember(1, "", "d" * 32)
        cache.remember(1, "empty/f.mp4", "")
        self.assertIsNone(cache.get(1, "empty/f.mp4"))

    def test_batch_start_releases_tokens_of_finished_batches(self) -> None:
        """새 배치 시작 줄을 남길 때 지난 배치의 토큰은 해제하고 이 배치의 토큰은 그대로 둠"""
        with mock.patch(
            "src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", TraceTokenRegistry()
        ):
            register_trace_token(51, "old/a.mp4", "a" * 32)
            register_trace_token(52, "new/b.mp4", "b" * 32)
            kept = trace_token_of(52, "new/b.mp4")
            trace_batch_start(
                52, encoder="libx265", workers=2, speed_factor=1.5, precise_mode="off",
                vmaf_min=95.0, ssim_min=0.99, delta_max=6.0, budget_sec=180.0,
                early_margin=1.2, result_policy="separate", name_conflict="number",
                priority="normal", targets=1, resumed=False,
            )
            self.assertIsNone(trace_token_of(51, "old/a.mp4"))
            self.assertEqual(trace_token_of(52, "new/b.mp4"), kept)


if __name__ == "__main__":
    unittest.main()

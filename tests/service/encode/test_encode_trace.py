"""인코딩 추적 로그 형식과 단계 계시 도우미 검증"""

import logging
import os
import tempfile
import unittest
from unittest import mock

from src.core.analysis.file_fingerprint import compute_fingerprint
from src.core.diagnostics.encode_trace_log import (
    TraceTokenRegistry,
    install_encode_trace_log,
    register_trace_token,
    remove_encode_trace_log,
    trace_token_of,
)
from src.core.encode.encode_progress import ProgressSample
from src.service.encode import encode_trace
from src.service.encode.encode_events import EVENT_PROGRESS, EncodeEvent
from src.service.encode.encode_trace import (
    END_ERROR,
    EV_START,
    TRACE_INTERVAL_SEC,
    TRACE_LOGGER_NAME,
    ItemTrace,
    ProgressTrace,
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
            register_content_token(12, source, logical, size)
            self.assertEqual(identity_of(source), logical)
            session = install_encode_trace_log(tmp)
            try:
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
            register_content_token(31, same_a, "first/a.mp4", os.path.getsize(same_a))
            register_content_token(32, same_b, "second/b.mp4", os.path.getsize(same_b))
            register_content_token(33, other, "second/c.mp4", os.path.getsize(other))
            token_a = trace_token_of(31, "first/a.mp4")
            token_b = trace_token_of(32, "second/b.mp4")
            token_c = trace_token_of(33, "second/c.mp4")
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
            register_item_trace(41, source, logical, size)
            self.assertEqual(trace_token_of(41, logical), expected)
            self.assertEqual(identity_of(source), logical)
            with mock.patch(
                "src.core.diagnostics.encode_trace_log.TRACE_TOKENS", TraceTokenRegistry()
            ):
                register_item_trace(41, source, logical, size)
                self.assertEqual(trace_token_of(41, logical), expected)
                self.assertEqual(identity_of(source), logical)

    def test_register_content_token_skips_the_file_when_trace_logs_are_off(self) -> None:
        """추적 로거가 DEBUG를 받지 않으면 내용 지문을 읽지 않음"""
        with mock.patch.object(encode_trace.logger, "isEnabledFor", return_value=False), mock.patch.object(
            encode_trace, "compute_fingerprint"
        ) as fingerprint:
            register_content_token(42, "clip.mp4", "sub/clip.mp4", 10)
        fingerprint.assert_not_called()

    def test_batch_start_releases_tokens_of_finished_batches(self) -> None:
        """새 배치 시작 줄을 남길 때 지난 배치의 토큰은 해제하고 이 배치의 토큰은 그대로 둠"""
        with mock.patch(
            "src.core.diagnostics.encode_trace_log.TRACE_TOKENS", TraceTokenRegistry()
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

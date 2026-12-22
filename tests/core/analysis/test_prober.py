import subprocess
import tempfile
import threading
import unittest
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import src.core.analysis.prober as prober_mod
from src.core.analysis.prober import (
    FFPROBE_DEFAULT_EXTRA_ARGS,
    FFPROBE_KEYFRAME_EXTRA_ARGS,
    FFPROBE_STREAM_FORMAT_ENTRY_SPEC,
    extract_keyframe_interval,
    extract_video_props,
    populate_keyframes,
    probe_directory,
    run_ffprobe,
)
from src.core.exceptions import DomainInterruptedError, DomainRuntimeError, ErrorCode
from src.core.models import VideoProps
from src.core.probe_parser import (
    collect_keyframe_times,
    extract_rotate_info,
    mean_keyframe_gap,
    parse_fps,
    safe_dict,
)

# - 실행 중 워커가 취소 이벤트를 기다리는 한도. 제한 시간이 풀리기 전에 취소가 와야 함을 보장하려고 넉넉히 둠
WORKER_CANCEL_WAIT_SEC: float = 30.0


def _fake_stat(size: int) -> SimpleNamespace:
    """파일 크기와 수정 시각만 담은 os.stat 대역"""
    return SimpleNamespace(st_size=size, st_mtime_ns=1_700_000_000_000_000_000)


class TestProberModule(unittest.TestCase):
    """ffprobe 출력 파싱, 분수형 FPS 계산, 회전 각도 추출 및 스트림 필터링의 예외 방어력을 검증"""

    def test_safe_dict_helper(self) -> None:
        """safe_dict가 딕셔너리가 아닌 객체나 None 값에 대해 기본값을 안전하게 반환하는지 검증"""
        self.assertEqual(safe_dict({"a": 1}, "a"), 1)
        self.assertEqual(safe_dict({"a": None}, "a", default=10), 10)
        self.assertEqual(safe_dict(None, "a", default=20), 20)
        self.assertEqual(safe_dict(cast("Any", "not_a_dict"), "a", default=30), 30)

    def test_parse_fps_valid_and_malformed(self) -> None:
        """다양한 분수형 문자열, 0으로 나누기, 음수, 문자열 오류 등에 대한 parse_fps 방어력을 검증"""
        self.assertAlmostEqual(parse_fps("30000/1001"), 29.97003, places=4)
        self.assertAlmostEqual(parse_fps("60/1"), 60.0)
        self.assertAlmostEqual(parse_fps("24"), 24.0)

        # 비정상 포맷 방어: 기본값 30.0 반환
        self.assertEqual(parse_fps("0/0"), 30.0)
        self.assertEqual(parse_fps("30/0"), 30.0)
        self.assertEqual(parse_fps("-30/1"), 30.0)
        self.assertEqual(parse_fps("invalid"), 30.0)
        self.assertEqual(parse_fps(""), 30.0)
        self.assertEqual(parse_fps(None), 30.0)
        self.assertEqual(parse_fps(0), 30.0)

    def test_extract_rotate_info_side_data_and_tags(self) -> None:
        """비디오 스트림의 side_data_list(Display Matrix) 및 tags 회전 메타데이터의 시계 방향 정규화를 검증"""
        # 원시 메타데이터 출처, 값 반환 검증
        self.assertEqual(
            extract_rotate_info({"side_data_list": [{"rotation": -90.0}]}),
            (90, "Display Matrix -90°"),
        )
        self.assertEqual(
            extract_rotate_info({"tags": {"ROTATE": "270"}}),
            (270, "Stream Tag 270°"),
        )
        # Display Matrix(CCW 규약): ±180° -> 180°(시계 방향)
        self.assertEqual(
            extract_rotate_info({"side_data_list": [{"rotation": -180.0}]}),
            (180, "Display Matrix -180°"),
        )
        self.assertEqual(
            extract_rotate_info({"side_data_list": [{"rotation": 180.0}]}),
            (180, "Display Matrix 180°"),
        )
        # Display Matrix와 tags.rotate가 함께 있으면 Display Matrix가 우선
        self.assertEqual(
            extract_rotate_info(
                {"side_data_list": [{"rotation": -90.0}], "tags": {"rotate": "180"}}
            ),
            (90, "Display Matrix -90°"),
        )
        self.assertEqual(extract_rotate_info({}), (0, None))

    @patch("src.core.analysis.prober.run_ffprobe")
    @patch("src.core.analysis.prober.os.stat", return_value=_fake_stat(10 * 1024 * 1024))
    def test_extract_video_props_attached_pic_filter(
        self, _mock_getsize: MagicMock, mock_probe: MagicMock
    ) -> None:
        """앨범 아트 이미지(attached_pic=1) 스트림을 필터링하고 실제 동영상 스트림을 정확히 선택하는지 검증"""
        mock_probe.return_value = {
            "streams": [
                {
                    "codec_type": "video",
                    "disposition": {"attached_pic": 1},
                    "width": 500,
                    "height": 500,
                    "codec_name": "mjpeg",
                },
                {
                    "codec_type": "video",
                    "disposition": {"attached_pic": 0},
                    "width": 1920,
                    "height": 1080,
                    "codec_name": "h264",
                    "bit_rate": "3000000",
                    "duration": "10.0",
                },
                {
                    "codec_type": "audio",
                    "bit_rate": "128000",
                },
            ],
            "format": {"duration": "10.0", "bit_rate": "3128000"},
        }

        props = extract_video_props("C:/dummy/test.mp4", "test.mp4", include_keyframe_interval=False)
        self.assertEqual(props.width, 1920)
        self.assertEqual(props.height, 1080)
        self.assertEqual(props.codec, "h264")
        self.assertEqual(props.vid_kbps, 3000)
        self.assertEqual(props.mtime_ns, 1_700_000_000_000_000_000)

    @patch("src.core.analysis.prober.run_ffprobe")
    @patch("src.core.analysis.prober.os.stat", return_value=_fake_stat(10 * 1024 * 1024))
    def test_extract_video_props_rotation_dimension_swap(
        self, _mock_getsize: MagicMock, mock_probe: MagicMock
    ) -> None:
        """90도/270도 회전 시 해상도가 반전되고 180도 회전 시에는 반전되지 않는지 검증"""
        # 90도 회전
        mock_probe.return_value = {
            "streams": [
                {
                    "codec_type": "video",
                    "width": 1920,
                    "height": 1080,
                    "side_data_list": [{"rotation": 90}],
                }
            ],
            "format": {"duration": "5.0"},
        }
        props_90 = extract_video_props("C:/dummy/rot90.mp4", "rot90.mp4", False)
        self.assertEqual(props_90.width, 1080)
        self.assertEqual(props_90.height, 1920)

        # 180도 회전
        mock_probe.return_value = {
            "streams": [
                {
                    "codec_type": "video",
                    "width": 1920,
                    "height": 1080,
                    "side_data_list": [{"rotation": 180}],
                }
            ],
            "format": {"duration": "5.0"},
        }
        props_180 = extract_video_props("C:/dummy/rot180.mp4", "rot180.mp4", False)
        self.assertEqual(props_180.width, 1920)
        self.assertEqual(props_180.height, 1080)

    @patch("src.core.analysis.prober.run_ffprobe")
    @patch("src.core.analysis.prober.os.stat", return_value=_fake_stat(5 * 1024 * 1024))
    def test_extract_video_props_bitrate_fallback_chain(
        self, _mock_getsize: MagicMock, mock_probe: MagicMock
    ) -> None:
        """스트림 비트레이트 누락 시 포맷 비트레이트 및 파일 크기/duration 기반 역산 로직을 검증"""
        # 비디오 스트림 비트레이트 누락, 포맷 비트레이트 존재 (총 1000kbps, 오디오 128kbps)
        mock_probe.return_value = {
            "streams": [
                {"codec_type": "video", "width": 1280, "height": 720},
                {"codec_type": "audio", "bit_rate": "128000"},
            ],
            "format": {"duration": "10.0", "bit_rate": "1000000"},
        }
        props_fmt = extract_video_props("C:/dummy/test.mp4", "test.mp4", False)
        self.assertEqual(props_fmt.vid_kbps, 872)

        # 둘 다 누락: filesize(5MB) * 8 / 10s = 4,000,000 bps - 128k = 3872 kbps
        mock_probe.return_value = {
            "streams": [
                {"codec_type": "video", "width": 1280, "height": 720},
                {"codec_type": "audio", "bit_rate": "128000"},
            ],
            "format": {"duration": "10.0"},
        }
        props_calc = extract_video_props("C:/dummy/test.mp4", "test.mp4", False)
        self.assertGreater(props_calc.vid_kbps, 3800)

    def test_extract_keyframe_interval_short_small_footage(self) -> None:
        """duration이 1.0초 이하인 짧은 소형 영상의 경우 probe 호출 없이 duration 자체를 즉시 반환하는지 검증"""
        interval = extract_keyframe_interval("C:/dummy/short.mp4", duration=0.8)
        self.assertEqual(interval, 0.8)

    def test_run_ffprobe_timeout_kills_process_and_raises(self) -> None:
        """ffprobe 응답 지연 시 타임아웃으로 자식 프로세스를 종료하고 extract_keyframe_interval은 폴백을 반환하는지 검증"""
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        mock_proc.communicate.side_effect = [
            subprocess.TimeoutExpired(cmd=["ffprobe"], timeout=0.05),
            (b"", b""),
        ]

        with (
            patch("src.core.analysis.prober.subprocess.Popen", return_value=mock_proc),
            patch("src.core.analysis.prober.time.monotonic", side_effect=[0.0, 0.01, 0.05]),
            self.assertRaises(TimeoutError),
        ):
            run_ffprobe("C:/dummy/hung.mp4", timeout_sec=0.04)
        mock_proc.kill.assert_called_once()

        with patch(
            "src.core.analysis.prober.run_ffprobe",
            side_effect=TimeoutError("ffprobe timeout"),
        ):
            self.assertIsNone(extract_keyframe_interval("C:/dummy/hung.mp4", duration=12.0))

    def test_run_ffprobe_cancel_event_kills_process_and_propagates(self) -> None:
        """전달된 중단 이벤트 활성화 시 실행 중인 ffprobe를 종료하고 InterruptedError를 전파하는지 검증"""
        cancel_event = threading.Event()
        cancel_event.set()

        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        mock_proc.communicate.return_value = (b"", b"")
        with (
            patch("src.core.analysis.prober.subprocess.Popen", return_value=mock_proc),
            self.assertRaises(DomainInterruptedError),
        ):
            run_ffprobe(
                "C:/dummy/cancel.mp4", timeout_sec=1.0, cancel_event=cancel_event
            )
        mock_proc.kill.assert_called_once()

        with (
            patch(
                "src.core.analysis.prober.run_ffprobe",
                side_effect=InterruptedError("cancelled"),
            ),
            self.assertRaises(InterruptedError),
        ):
            extract_keyframe_interval("C:/dummy/cancel.mp4", duration=12.0)

    def test_pool_cancellation_sets_event_and_shuts_down(self) -> None:
        """probe_directory 및 populate_keyframes에서 is_cancelled 참 반환 시 워커 이벤트를 설정하고 풀을 정리하는지 검증"""
        mock_exe = MagicMock()
        mock_future = MagicMock()
        mock_exe.submit.return_value = mock_future

        with tempfile.TemporaryDirectory() as tmpdir:
            sample = f"{tmpdir}/clip.mp4"
            with open(sample, "wb") as f:
                f.write(b"0")

            with (
                patch("src.core.analysis.prober.ThreadPoolExecutor", return_value=mock_exe),
                self.assertRaises(InterruptedError),
            ):
                probe_directory(tmpdir, is_cancelled=lambda: True)

            submitted_event = mock_exe.submit.call_args_list[0].args[2]
            self.assertIsInstance(submitted_event, threading.Event)
            self.assertTrue(submitted_event.is_set())
            mock_exe.shutdown.assert_called_with(wait=True, cancel_futures=True)

            mock_exe.reset_mock()
            mock_future.reset_mock()
            table = [
                VideoProps(
                    filename="clip.mp4",
                    width=1280,
                    height=720,
                    rotate_type=0,
                    fps=30.0,
                    vid_kbps=1500,
                    aud_kbps=128,
                    vid_size_MB=10.0,
                    duration=10.0,
                    codec="h264",
                )
            ]
            with (
                patch("src.core.analysis.prober.ThreadPoolExecutor", return_value=mock_exe),
                self.assertRaises(InterruptedError),
            ):
                populate_keyframes(table, tmpdir, is_cancelled=lambda: True)

            mock_exe.shutdown.assert_called_with(wait=True, cancel_futures=True)

    def test_real_pool_cancellation_signals_running_worker(self) -> None:
        """실행 중인 워커가 취소 이벤트를 관찰하고 풀이 대기 없이 정리되는지 검증"""
        started = threading.Event()
        observed: list[bool] = []

        def worker(task: int, cancel_event: threading.Event) -> int:
            started.set()
            # - 시간 만료로 깨어나 거짓을 관찰하지 않도록, 취소 이벤트가 올 때까지 넉넉히 기다림
            cancel_event.wait(timeout=WORKER_CANCEL_WAIT_SEC)
            observed.append(cancel_event.is_set())
            return task

        with self.assertRaises(InterruptedError):
            prober_mod._run_cancellable_pool(
                list(range(4)),
                worker,
                lambda _idx, _res, _done, _total: None,
                is_cancelled=started.is_set,
            )
        self.assertTrue(observed)
        self.assertTrue(all(observed))

    def test_keyframe_gap_variants_and_defenses(self) -> None:
        """키프레임 수집의 비키프레임 무시, dts 대체, 무효 값 건너뜀과 간격 평균의 표본 부족 방어를 검증"""
        # 키프레임 0.0, 2.0(dts 대체), 6.0 간격 2.0, 4.0 평균 -> 3.0
        packets_valid = [
            {"pts_time": "0.0", "flags": "K__"},
            {"pts_time": "1.0", "flags": "___"},
            {"pts_time": "N/A", "dts_time": "2.0", "flags": "K__"},
            {"pts_time": "invalid", "flags": "K__"},
            {"pts_time": "6.0", "flags": "K_D"},
        ]
        mean_val = mean_keyframe_gap(collect_keyframe_times(packets_valid))
        self.assertIsNotNone(mean_val)
        assert mean_val is not None
        self.assertAlmostEqual(mean_val, 3.0)

        # 키프레임 표본 1개 이하거나 모든 타임스탬프가 같으면 None 반환
        self.assertIsNone(
            mean_keyframe_gap(collect_keyframe_times([{"pts_time": "1.0", "flags": "K__"}]))
        )
        self.assertIsNone(
            mean_keyframe_gap(
                collect_keyframe_times(
                    [{"pts_time": "5.0", "flags": "K__"}, {"pts_time": "5.0", "flags": "K__"}]
                )
            )
        )

    @patch("src.core.analysis.prober.run_ffprobe")
    @patch("src.core.analysis.prober.os.stat", return_value=_fake_stat(10 * 1024 * 1024))
    def test_extract_video_props_keyframe_uses_single_call(
        self, _mock_getsize: MagicMock, mock_probe: MagicMock
    ) -> None:
        """키프레임 실측 시 메타데이터와 패킷을 한 번의 ffprobe 호출로 얻고 그 결과로 간격을 산출하는지 검증"""
        mock_probe.return_value = {
            "streams": [
                {"index": 0, "codec_type": "audio", "bit_rate": "128000"},
                {
                    "index": 1,
                    "codec_type": "video",
                    "disposition": {"attached_pic": 0},
                    "width": 1920,
                    "height": 1080,
                    "codec_name": "h264",
                    "duration": "20.0",
                },
            ],
            "format": {"duration": "20.0"},
            "packets": [
                {"stream_index": 0, "pts_time": "0.1", "flags": "K__"},
                {"stream_index": 1, "pts_time": "0.0", "flags": "K__"},
                {"stream_index": 1, "pts_time": "4.0", "flags": "K__"},
                {"stream_index": 1, "pts_time": "2.0", "flags": "___"},
            ],
        }

        props = extract_video_props("C:/dummy/kf.mp4", "kf.mp4", include_keyframe_interval=True)
        self.assertEqual(mock_probe.call_count, 1)
        self.assertEqual(mock_probe.call_args.kwargs["extra_args"], FFPROBE_KEYFRAME_EXTRA_ARGS)
        self.assertEqual(props.keyframe_interval, 4.0)

    def test_run_ffprobe_nonzero_exit_and_invalid_json_type(self) -> None:
        """run_ffprobe가 0이 아닌 종료 코드나 JSON 객체가 아닌 출력에 대해 RuntimeError를 발생시키는지 검증"""
        proc_fail = MagicMock()
        proc_fail.returncode = 1
        proc_fail.communicate.return_value = (b"", b"invalid file")
        proc_fail.poll.return_value = 1
        with (
            patch("src.core.analysis.prober.subprocess.Popen", return_value=proc_fail),
            self.assertRaises(RuntimeError) as ctx_fail,
        ):
            _ = run_ffprobe("broken.mp4")
        self.assertIn("invalid file", str(ctx_fail.exception))

        proc_list = MagicMock()
        proc_list.returncode = 0
        proc_list.communicate.return_value = (b"[]", b"")
        proc_list.poll.return_value = 0
        with (
            patch("src.core.analysis.prober.subprocess.Popen", return_value=proc_list),
            self.assertRaises(RuntimeError),
        ):
            _ = run_ffprobe("list_output.mp4")

    def test_run_ffprobe_malformed_json_raises_probe_invalid_output(self) -> None:
        """run_ffprobe가 JSON이 아닌 출력을 JSON 파싱 오류 대신 도메인 오류로 알리는지 검증"""
        proc = MagicMock()
        proc.returncode = 0
        proc.communicate.return_value = (b"not a json", b"")
        proc.poll.return_value = 0
        with (
            patch("src.core.analysis.prober.subprocess.Popen", return_value=proc),
            self.assertRaises(DomainRuntimeError) as ctx,
        ):
            _ = run_ffprobe("broken.mp4")
        self.assertEqual(ctx.exception.code, ErrorCode.PROBE_INVALID_OUTPUT)

    def test_run_ffprobe_default_uses_show_entries_and_populate_skips_known(self) -> None:
        """run_ffprobe 기본 인자에 -show_entries가 포함되고 populate_keyframes가 기측정 항목만으로 풀 생성을 생략하는지 검증"""
        proc_ok = MagicMock()
        proc_ok.returncode = 0
        proc_ok.communicate.return_value = (b'{"streams": [], "format": {}}', b"")
        proc_ok.poll.return_value = 0

        with patch("src.core.analysis.prober.subprocess.Popen", return_value=proc_ok) as mock_popen:
            res = run_ffprobe("sample.mp4")
        self.assertEqual(res, {"streams": [], "format": {}})
        called_cmd = mock_popen.call_args.args[0]
        self.assertIn("-show_entries", called_cmd)
        self.assertIn(FFPROBE_STREAM_FORMAT_ENTRY_SPEC, called_cmd)
        self.assertEqual(
            FFPROBE_DEFAULT_EXTRA_ARGS,
            ("-show_entries", FFPROBE_STREAM_FORMAT_ENTRY_SPEC),
        )

    def test_stream_format_entry_spec_requests_every_stream_summary_key(self) -> None:
        """스트림 요약 파서가 읽는 키와 키프레임 인자가 공유 상수를 통해 모두 요청하는지 검증"""
        sections = {
            name: keys.split(",")
            for part in FFPROBE_STREAM_FORMAT_ENTRY_SPEC.split(":")
            if "=" in part
            for name, keys in (part.split("=", 1),)
        }
        stream_keys = set(sections["stream"])
        for key in ("field_order", "pix_fmt", "bits_per_raw_sample", "codec_type", "codec_name"):
            with self.subTest(key=key):
                self.assertIn(key, stream_keys)
        self.assertIn("attached_pic", sections["stream_disposition"])
        self.assertIn("side_data_type", sections["stream_side_data"])
        keyframe_entries = FFPROBE_KEYFRAME_EXTRA_ARGS[
            FFPROBE_KEYFRAME_EXTRA_ARGS.index("-show_entries") + 1
        ]
        self.assertIn(f"{FFPROBE_STREAM_FORMAT_ENTRY_SPEC}:", keyframe_entries)

    def test_populate_keyframes_skips_workers_when_intervals_are_known(self) -> None:
        """모든 항목이 이미 keyframe_interval > 0을 보유하면 작업자 없이 진행률만 보고하는지 검증"""
        known_table = [
            VideoProps("a.mp4", 1280, 720, 0, 30.0, 1500, 128, 10.0, 5.0, "h264", 1.0),
            VideoProps("b.mp4", 1280, 720, 0, 30.0, 1500, 128, 10.0, 5.0, "h264", 2.0),
        ]
        progress_calls: list[tuple[int, int, str]] = []
        with (
            patch("src.core.analysis.prober.ThreadPoolExecutor") as mock_pool,
            patch("src.core.analysis.prober.resolve_video_filepath") as mock_resolve,
        ):
            populate_keyframes(
                known_table,
                "C:/unused",
                on_progress=lambda c, t, msg: progress_calls.append((c, t, msg)),
            )
        mock_pool.assert_not_called()
        mock_resolve.assert_not_called()
        self.assertEqual(len(progress_calls), 2)
        self.assertEqual(progress_calls[-1][:2], (2, 2))

    def test_failure_reason_hides_folder_structure(self) -> None:
        """측정 실패 사유에 박힌 경로가 파일 이름만 남는지 검증"""
        reason = prober_mod._failure_reason(
            DomainRuntimeError(
                r"열기 실패: C:\Users\secret\folder\clip.mp4 를 찾을 수 없습니다",  # hygiene: ignore
                code=ErrorCode.PROBE_FAILED,
            )
        )
        self.assertEqual(reason, "열기 실패: clip.mp4 를 찾을 수 없습니다")
        self.assertEqual(
            prober_mod._failure_reason(
                DomainRuntimeError("경로 없음", code=ErrorCode.PROBE_FAILED)
            ),
            "경로 없음",
        )
        self.assertEqual(
            prober_mod._failure_reason(DomainRuntimeError("", code=ErrorCode.PROBE_FAILED)),
            "DomainRuntimeError",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

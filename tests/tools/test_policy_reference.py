"""정책 측정 기준 구간 생성: 무손실 인자, 원본 정밀도 유지, 옛 캐시 회피"""

import os
import tempfile
import unittest
from pathlib import Path

from scripts.frame_analysis_common import ClipFacts, CommandOutcome, Env
from scripts.policy_reference import (
    build_reference_args,
    map_selector,
    pending_path,
    primary_video_index,
    reference_name,
    reference_pixel_format,
    reference_segment,
)

from src.core.encode.stream_layout import KIND_VIDEO, StreamInfo, StreamLayout
from src.core.models import VideoProps


def make_facts(
    path: Path, *, pix_fmt: str = "yuv420p", bits_per_raw_sample: int = 8, video_index: int = 0
) -> ClipFacts:
    """ffprobe 없이 만든 클립 정보(픽셀 형식과 주 영상 스트림 인덱스만 다르게)"""
    props = VideoProps(
        filename=path.name,
        width=3840,
        height=2160,
        rotate_type=0,
        fps=30.0,
        vid_kbps=5000,
        aud_kbps=128,
        vid_size_MB=10.0,
        duration=20.0,
        codec="hevc",
    )
    video = StreamInfo(
        index=video_index,
        kind=KIND_VIDEO,
        codec_name="hevc",
        pix_fmt=pix_fmt,
        bits_per_raw_sample=bits_per_raw_sample,
    )
    return ClipFacts(index=0, path=path, props=props, layout=StreamLayout(streams=(video,)))


def make_cover_facts(path: Path) -> ClipFacts:
    """커버 아트(첨부 이미지)가 첫 영상 스트림이고 실제 영상이 그 뒤에 있는 클립 정보"""
    props = VideoProps(
        filename=path.name,
        width=3840,
        height=2160,
        rotate_type=0,
        fps=30.0,
        vid_kbps=5000,
        aud_kbps=128,
        vid_size_MB=10.0,
        duration=20.0,
        codec="hevc",
    )
    cover = StreamInfo(index=0, kind=KIND_VIDEO, codec_name="mjpeg", is_attached_pic=True)
    video = StreamInfo(index=1, kind=KIND_VIDEO, codec_name="hevc", pix_fmt="yuv420p", bits_per_raw_sample=8)
    return ClipFacts(index=0, path=path, props=props, layout=StreamLayout(streams=(cover, video)))


class FakeReferenceRunner:
    """기준 구간 인코딩만 흉내내는 실행기(출력 파일을 만들고 인자를 기록)

    - `partial_bytes`를 주면 실패해도 부분 파일을 남김(중단된 FFmpeg 흉내)
    """

    def __init__(self, *, returncode: int = 0, create: bool = True, partial_bytes: bytes | None = None) -> None:
        self.calls: list[list[str]] = []
        self.returncode: int = returncode
        self.create: bool = create
        self.partial_bytes: bytes | None = partial_bytes

    def __call__(self, args: list[str], work_dir: str) -> CommandOutcome:
        self.calls.append(list(args))
        if self.partial_bytes is not None:
            Path(args[-1]).write_bytes(self.partial_bytes)
        elif self.create and self.returncode == 0:
            Path(args[-1]).write_bytes(b"0" * 32)
        return CommandOutcome(self.returncode, 0.5, "")


def build_env(directory: Path) -> Env:
    """임시 폴더를 출력 폴더로 쓰는 측정 환경"""
    return Env(clips_dir=directory, out_dir=directory, ffmpeg="ffmpeg", ffprobe="ffprobe")


class ReferenceArgsTests(unittest.TestCase):
    """무손실 인자를 직접 만들고 제품 품질 매핑에 기대지 않는지"""

    def test_exact_lossless_arguments(self) -> None:
        facts = make_facts(Path("in.mp4"))
        args = build_reference_args(
            "ffmpeg", "in.mp4", "out.mp4", 10.0, 6.0, reference_pixel_format(facts), video_index=primary_video_index(facts)
        )
        self.assertEqual(
            args,
            [
                "ffmpeg", "-hide_banner", "-nostdin", "-y",
                "-ss", "10.000", "-i", "in.mp4", "-t", "6.000",
                "-map", "0:0", "-an", "-sn", "-dn",
                "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv420p",
                "-fps_mode", "passthrough", "out.mp4",
            ],
        )

    def test_cover_art_is_skipped_in_favour_of_the_real_video(self) -> None:
        # - 커버 아트가 v:0이면 `-map 0:v:0`이 이미지를 뽑으므로 주 영상 인덱스를 그대로 넘김
        facts = make_cover_facts(Path("in.mp4"))
        args = build_reference_args(
            "ffmpeg", "in.mp4", "out.mp4", 10.0, 6.0, reference_pixel_format(facts), video_index=primary_video_index(facts)
        )
        self.assertEqual(args[args.index("-map") + 1], "0:1")

    def test_primary_video_index_skips_attached_picture(self) -> None:
        self.assertEqual(primary_video_index(make_facts(Path("a.mp4"))), 0)
        self.assertEqual(primary_video_index(make_cover_facts(Path("a.mp4"))), 1)
        no_video = ClipFacts(
            index=0, path=Path("a.mp4"), props=make_facts(Path("a.mp4")).props, layout=StreamLayout(streams=())
        )
        self.assertIsNone(primary_video_index(no_video))

    def test_map_selector_falls_back_to_first_video_stream(self) -> None:
        self.assertEqual(map_selector(None), "0:v:0")
        self.assertEqual(map_selector(2), "0:2")

    def test_ten_bit_arguments_keep_precision(self) -> None:
        facts = make_facts(Path("in.mp4"), pix_fmt="yuv420p10le", bits_per_raw_sample=10)
        args = build_reference_args("ffmpeg", "in.mp4", "out.mp4", 10.0, 6.0, reference_pixel_format(facts))
        # - libx264 CRF 0은 4:2:0 10비트에서 참 무손실이 아니라 libx265 무손실을 씀
        self.assertEqual(args[args.index("-c:v") + 1], "libx265")
        self.assertEqual(args[args.index("-x265-params") + 1], "lossless=1")
        self.assertNotIn("-crf", args)
        self.assertEqual(args[args.index("-pix_fmt") + 1], "yuv420p10le")

    def test_eight_bit_arguments_are_lossless_libx264(self) -> None:
        args = build_reference_args("ffmpeg", "in.mp4", "out.mp4", 10.0, 6.0, "yuv420p")
        self.assertEqual(args[args.index("-c:v") + 1], "libx264")
        self.assertEqual(args[args.index("-crf") + 1], "0")
        self.assertNotIn("-x265-params", args)

    def test_pixel_format_follows_source_precision(self) -> None:
        self.assertEqual(reference_pixel_format(make_facts(Path("a.mp4"))), "yuv420p")
        ten_bit = make_facts(Path("a.mp4"), pix_fmt="yuv420p10le", bits_per_raw_sample=10)
        self.assertEqual(reference_pixel_format(ten_bit), "yuv420p10le")

class ReferenceSegmentTests(unittest.TestCase):
    """기준 구간이 옛 파일을 재사용하지 않고, 실패를 None으로 알리는지"""

    def test_runs_once_and_records_the_output(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            env = build_env(directory)
            runner = FakeReferenceRunner()
            env.encode_runner = runner  # type: ignore[assignment]
            path = reference_segment(env, make_facts(clip), 10.0, 6.0)
            self.assertIsNotNone(path)
            assert path is not None
            self.assertEqual(len(runner.calls), 1)
            # - 인코딩은 임시 파일로 받고, 성공한 뒤 캐시 경로로 발행함
            self.assertEqual(runner.calls[0][-1], str(pending_path(path)))
            self.assertFalse(pending_path(path).exists())
            self.assertEqual(path.read_bytes(), b"0" * 32)

    def test_temp_output_keeps_mp4_extension_so_ffmpeg_infers_format(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            env = build_env(directory)
            runner = FakeReferenceRunner()
            env.encode_runner = runner  # type: ignore[assignment]
            path = reference_segment(env, make_facts(clip), 10.0, 6.0)
            assert path is not None
            temp_arg = Path(runner.calls[0][-1])
            # - FFmpeg는 출력 형식을 `-f`나 확장자로만 정하므로 임시 경로도 .mp4로 끝나야 함
            self.assertEqual(temp_arg.suffix, ".mp4")
            self.assertNotEqual(temp_arg, path)
            self.assertEqual(temp_arg.parent, path.parent)

    def test_second_call_reuses_the_lossless_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            env = build_env(directory)
            runner = FakeReferenceRunner()
            env.encode_runner = runner  # type: ignore[assignment]
            first = reference_segment(env, make_facts(clip), 10.0, 6.0)
            second = reference_segment(env, make_facts(clip), 10.0, 6.0)
            self.assertEqual(first, second)
            self.assertEqual(len(runner.calls), 1)

    def test_stale_reference_from_other_source_size_is_not_reused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            env = build_env(directory)
            runner = FakeReferenceRunner()
            env.encode_runner = runner  # type: ignore[assignment]
            first = reference_segment(env, make_facts(clip), 10.0, 6.0)
            # - 원본 크기가 바뀌면 옛 기준 구간 이름과 달라져 다시 만듦
            clip.write_bytes(b"0" * 12)
            second = reference_segment(env, make_facts(clip), 10.0, 6.0)
            self.assertNotEqual(first, second)
            self.assertEqual(len(runner.calls), 2)

    def test_same_name_and_size_with_another_mtime_gets_its_own_reference(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clips = [directory / folder / "video7.mp4" for folder in ("first", "second")]
            for clip, mtime_ns in zip(clips, (1_700_000_000_000_000_000, 1_700_000_100_000_000_000), strict=True):
                clip.parent.mkdir()
                clip.write_bytes(b"0" * 10)
                os.utime(clip, ns=(mtime_ns, mtime_ns))
            env = build_env(directory)
            runner = FakeReferenceRunner()
            env.encode_runner = runner  # type: ignore[assignment]
            first, second = [reference_segment(env, make_facts(clip), 10.0, 6.0) for clip in clips]
            self.assertNotEqual(first, second)
            self.assertEqual(len(runner.calls), 2)

    def test_old_prefixed_reference_file_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7_hevc.mp4"
            clip.write_bytes(b"0" * 10)
            (directory / "ref_video7_hevc_10_6.mp4").write_bytes(b"0" * 8)
            env = build_env(directory)
            runner = FakeReferenceRunner()
            env.encode_runner = runner  # type: ignore[assignment]
            path = reference_segment(env, make_facts(clip), 10.0, 6.0)
            self.assertNotEqual(path, directory / "ref_video7_hevc_10_6.mp4")
            self.assertEqual(len(runner.calls), 1)

    def test_failure_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            env = build_env(directory)
            env.encode_runner = FakeReferenceRunner(returncode=1)  # type: ignore[assignment]
            self.assertIsNone(reference_segment(env, make_facts(clip), 10.0, 6.0))

    def test_failed_encode_partial_file_is_not_used_as_reference(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            env = build_env(directory)
            # - 실패한 FFmpeg가 부분 바이트를 남긴 상황: 그 파일이 기준이 되면 안 됨
            failing = FakeReferenceRunner(returncode=1, partial_bytes=b"partial")
            env.encode_runner = failing  # type: ignore[assignment]
            self.assertIsNone(reference_segment(env, make_facts(clip), 10.0, 6.0))
            cache_path = Path(directory, reference_name(make_facts(clip), 10.0, 6.0, "yuv420p", 0))
            self.assertFalse(cache_path.exists())
            self.assertFalse(pending_path(cache_path).exists())
            # - 다시 실행하면 기준 구간을 새로 인코딩해 완성본을 만듦
            succeeding = FakeReferenceRunner()
            env.encode_runner = succeeding  # type: ignore[assignment]
            path = reference_segment(env, make_facts(clip), 10.0, 6.0)
            self.assertEqual(path, cache_path)
            assert path is not None
            self.assertEqual(path.read_bytes(), b"0" * 32)
            self.assertEqual(len(succeeding.calls), 1)
            self.assertFalse(pending_path(cache_path).exists())

    def test_interrupted_leftover_temp_file_is_reencoded(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            env = build_env(directory)
            cache_path = Path(directory, reference_name(make_facts(clip), 10.0, 6.0, "yuv420p", 0))
            # - 중단된 인코딩이 남긴 임시 파일과 캐시 위치의 빈 파일을 모두 무시함
            pending_path(cache_path).write_bytes(b"stale-temp")
            cache_path.write_bytes(b"")
            runner = FakeReferenceRunner()
            env.encode_runner = runner  # type: ignore[assignment]
            path = reference_segment(env, make_facts(clip), 10.0, 6.0)
            self.assertEqual(path, cache_path)
            self.assertEqual(len(runner.calls), 1)
            assert path is not None
            self.assertEqual(path.read_bytes(), b"0" * 32)
            self.assertFalse(pending_path(cache_path).exists())

    def test_name_includes_size_mtime_pixel_format_and_video_index(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            os.utime(clip, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
            name = reference_name(make_facts(clip), 10.0, 6.0, "yuv420p", 0)
            self.assertEqual(name, "ref_lossless_video7_10_1700000000000000000_yuv420p_v0_10_6.mp4")
            # - 커버 아트 뒤 영상은 인덱스가 달라 같은 표본이라도 옛 기준 구간을 재사용하지 않음
            cover_name = reference_name(make_cover_facts(clip), 10.0, 6.0, "yuv420p", 1)
            self.assertEqual(cover_name, "ref_lossless_video7_10_1700000000000000000_yuv420p_v1_10_6.mp4")

    def test_cover_art_segment_maps_the_real_video_stream(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            env = build_env(directory)
            runner = FakeReferenceRunner()
            env.encode_runner = runner  # type: ignore[assignment]
            path = reference_segment(env, make_cover_facts(clip), 10.0, 6.0)
            self.assertIsNotNone(path)
            self.assertEqual(runner.calls[0][runner.calls[0].index("-map") + 1], "0:1")


class ToolReferenceWiringTests(unittest.TestCase):
    """`build_tool`이 제품 품질 매핑을 쓰지 않는 기준 구간 제공자를 넘기는지"""

    def test_build_tool_uses_lossless_reference_provider(self) -> None:
        from unittest import mock

        from scripts import measure_policy

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            args = measure_policy.parse_args(
                ["curve", "--clips-dir", str(directory), "--out-dir", str(directory / "out")]
            )
            produced = Path(directory, "out", "produced.mp4")

            def fake_reference(facts: ClipFacts, start_sec: float, duration_sec: float) -> Path:
                produced.parent.mkdir(parents=True, exist_ok=True)
                produced.write_bytes(b"0" * 8)
                return produced

            with mock.patch.object(
                measure_policy, "ffmpeg_version_line", return_value="ffmpeg test"
            ), mock.patch.object(
                measure_policy, "reference_provider", return_value=fake_reference
            ) as provider_mock:
                tool = measure_policy.build_tool(args)
            self.assertTrue(provider_mock.called)
            self.assertEqual(tool.reference(make_facts(clip), 10.0, 6.0), produced)


if __name__ == "__main__":
    unittest.main()

"""정책 측정 캐시 신원 검증: 캐시 키 구성 요소와 제품 샘플 인자 서명

- 실제 FFmpeg를 시작하지 않고 가짜 실행기로 파일만 만듦
"""

import tempfile
import time
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

from scripts import policy_cache
from scripts.frame_analysis_common import ClipFacts, Env
from scripts.measure_policy import RunResult, Tool
from scripts.policy_cache import cache_key

from src.core.encode.stream_layout import StreamLayout
from src.core.models import VideoProps


class FakeRunner:
    """명령을 실행하지 않고 호출만 기록하는 가짜 실행기"""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], work_dir: Path) -> RunResult:
        self.calls.append(args)
        return RunResult(0, "", "", 0.1)


class FakeTool(Tool):
    """계획 빌더 대신 출력 경로만 인자로 넘기는 도구"""

    def _encode_args(
        self,
        facts: ClipFacts,
        encoder: str,
        quality: float,
        options: Sequence[tuple[str, str]],
        out_path: Path,
        *,
        start_sec: float = 10.0,
        duration_sec: float = 6.0,
    ) -> list[str]:
        return [str(out_path), f"start={start_sec}", f"duration={duration_sec}"]


def make_facts(path: Path) -> ClipFacts:
    """ffprobe 없이 만든 최소 클립 정보"""
    props = VideoProps(
        filename=path.name,
        width=1920,
        height=1080,
        rotate_type=0,
        fps=30.0,
        vid_kbps=5000,
        aud_kbps=128,
        vid_size_MB=10.0,
        duration=20.0,
        codec="hevc",
    )
    return ClipFacts(index=0, path=path, props=props, layout=StreamLayout(streams=()))


def build_tool(out_dir: Path, runner: FakeRunner) -> FakeTool:
    """임시 클립과 가짜 실행기로 도구 구성(기준 구간과 클립 로드는 대체)"""
    env = Env(clips_dir=out_dir, out_dir=out_dir, ffmpeg="ffmpeg", ffprobe="ffprobe")
    return FakeTool(
        env,
        runner=runner,
        ffmpeg_version="ffmpeg version test",
        max_minutes=None,
        clock=time.monotonic,
        reference_provider=lambda facts, start, duration: out_dir / "ref.mkv",
        load_clip=lambda path, index: make_facts(path),
    )



class CacheKeyTests(unittest.TestCase):
    """캐시 키가 나열한 모든 부분에 반응하는지"""

    def test_every_listed_part_changes_the_key(self) -> None:
        base = cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7")
        variants = {
            "clip": cache_key("10:video8", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7"),
            "size": cache_key("10:video7", 1001, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7"),
            "start": cache_key("10:video7", 1000, 11.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7"),
            "duration": cache_key("10:video7", 1000, 10.0, 7.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7"),
            "encoder": cache_key("10:video7", 1000, 10.0, 6.0, "libx265", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7"),
            "options": cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p6"),), 22.0, "ffmpeg 7"),
            "quality": cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 26.0, "ffmpeg 7"),
            "version": cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 8"),
        }
        for name, key in variants.items():
            self.assertNotEqual(base, key, name)

    def test_identical_parts_give_identical_key(self) -> None:
        first = cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7")
        second = cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (("-preset:v:0", "p5"),), 22.0, "ffmpeg 7")
        self.assertEqual(first, second)

    def test_signature_changes_the_key(self) -> None:
        without = cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (), 22.0, "ffmpeg 7")
        with_signature = cache_key("10:video7", 1000, 10.0, 6.0, "hevc_nvenc", (), 22.0, "ffmpeg 7", "abc")
        self.assertNotEqual(without, with_signature)


class CacheSignatureTests(unittest.TestCase):
    """제품 샘플 인자가 바뀌면 캐시 키(서명)가 달라지는지"""

    def test_signature_does_not_read_the_clip_or_run_a_process(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "video7.mp4").write_bytes(b"0" * 10)
            runner = FakeRunner()
            tool = build_tool(directory, runner)
            signature = tool.signature("hevc_nvenc", 22.0)
            # - 서명은 대표 속성으로 계획만 세우므로 ffprobe와 인코딩을 시작하지 않음
            self.assertEqual(runner.calls, [])
            self.assertTrue(signature)

    def test_same_product_args_keep_the_signature(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            first = build_tool(directory, FakeRunner()).key(clip, "hevc_nvenc", 22.0, (), "curve")
            second = build_tool(directory, FakeRunner()).key(clip, "hevc_nvenc", 22.0, (), "curve")
            self.assertEqual(first, second)

    def test_changing_one_encoder_arg_misses_the_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            clip = directory / "video7.mp4"
            clip.write_bytes(b"0" * 10)
            before = build_tool(directory, FakeRunner()).key(clip, "hevc_nvenc", 22.0, (), "curve")
            real_builder = policy_cache.build_sample_ffmpeg_args

            def with_extra_preset(*args: Any, **kwargs: Any) -> list[str]:
                return [*real_builder(*args, **kwargs), "-preset:v:0", "p7"]

            with mock.patch.object(policy_cache, "build_sample_ffmpeg_args", side_effect=with_extra_preset):
                after = build_tool(directory, FakeRunner()).key(clip, "hevc_nvenc", 22.0, (), "curve")
            self.assertNotEqual(before, after)


if __name__ == "__main__":
    unittest.main()

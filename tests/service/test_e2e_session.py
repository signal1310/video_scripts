"""실제 FFmpeg 입력으로 분류 세션의 증분 키프레임 분석과 캐시 재로드를 검증하는 E2E 테스트"""

import os
import subprocess
import tempfile
import unittest

from src.core.models import VideoProps
from src.service.session import ClassifierSession
from tests._session_helpers import build_session


def _create_real_video(
    filepath: str,
    width: int = 640,
    height: int = 360,
    duration: float = 3.0,
    fps: int = 30,
    codec: str = "libx264",
    bitrate_k: int = 1000,
    keyint: int = 30,
    rotate: int = 0,
    add_noise: bool = False,
) -> None:
    """ffmpeg CLI를 실행하여 테스트용 가상 비디오 파일을 생성"""
    vf_args = ["-vf", "noise=alls=60:allf=t"] if add_noise else []
    target_out = filepath if rotate == 0 else filepath + ".norot.mp4"

    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=duration={duration}:size={width}x{height}:rate={fps}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        *vf_args,
        "-c:v",
        codec,
        "-b:v",
        f"{bitrate_k}k",
        "-minrate",
        f"{bitrate_k}k",
        "-maxrate",
        f"{bitrate_k}k",
        "-bufsize",
        f"{bitrate_k * 2}k",
        "-g",
        str(keyint),
        "-keyint_min",
        str(keyint),
        "-sc_threshold",
        "0",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        target_out,
    ]
    subprocess.run(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    if rotate != 0:
        rot_cmd = [
            "ffmpeg",
            "-y",
            "-display_rotation:v:0",
            str(rotate),
            "-i",
            target_out,
            "-c",
            "copy",
            filepath,
        ]
        subprocess.run(
            rot_cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        if os.path.exists(target_out):
            os.remove(target_out)


def _video_props(session: ClassifierSession) -> list[VideoProps]:
    """세션이 현재 작업 폴더에서 준비한 캐시의 영상 메타데이터 목록"""
    return session.service.prepare_cache().data


class TestEndToEndRealFFmpeg(unittest.TestCase):
    """실제 ffmpeg CLI로 만든 파일로 세션의 증분 키프레임 분석과 캐시 재로드를 검증"""

    def test_real_ffmpeg_incremental_probing_and_cache_reload(self) -> None:
        """증분 키프레임 분석 시 기존 키프레임 값 유지 및 디렉터리 파일 변경 감지 캐시 자동 갱신을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            v1_path = os.path.join(tmpdir, "v1.mp4")
            _create_real_video(v1_path, width=640, height=360, duration=3.0, fps=30, bitrate_k=500, keyint=30)

            session = build_session(root_dir=tmpdir, include_keyframe_interval=False)
            self.assertEqual(len(_video_props(session)), 1)
            self.assertIsNone(_video_props(session)[0].keyframe_interval)

            session.include_keyframe_interval(True)
            self.assertIsNotNone(_video_props(session)[0].keyframe_interval)
            first_kf = _video_props(session)[0].keyframe_interval

            session.include_keyframe_interval(True)
            self.assertEqual(_video_props(session)[0].keyframe_interval, first_kf)

            v2_path = os.path.join(tmpdir, "v2.mp4")
            _create_real_video(v2_path, width=640, height=360, duration=2.5, fps=30, bitrate_k=500, keyint=30)
            reloaded = build_session(root_dir=tmpdir, include_keyframe_interval=True)
            self.assertEqual(len(_video_props(reloaded)), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)


"""FFmpeg 인자 목록 골든 테스트: 인코더, 필터 경우, 컨테이너 조합의 전체 인자를 동결한다

- 계획은 공개 빌더(build_encode_plan)로만 만들고, 전체 인자를 build_ffmpeg_args 결과와 비교
- 값이 의심스러워도 지금 제품이 만드는 값을 그대로 기록하며, 바꿀 때는 리터럴을 함께 고침
"""

import unittest
from datetime import datetime, timezone

from src.core.encode.encode_plan import EncodePlan, build_encode_plan
from src.core.encode.ffmpeg_command import (
    build_ffmpeg_args,
    build_sample_ffmpeg_args,
    video_identity_args,
)
from src.core.encode.stream_layout import StreamLayout, parse_stream_layout
from src.core.encode_tag import build_encode_tag

_TAG_TIME = datetime(2026, 11, 18, 5, 0, 0, tzinfo=timezone.utc)
_QUALITY = 23.9
_SAMPLE_START_SEC = 10.0
_SAMPLE_DURATION_SEC = 6.0
_SAMPLE_QUALITY = 22.0
_SAMPLE_PART_PATH = "videos/a.sample.mp4.part"
_FPS = 29.97
_ENCODERS = ("hevc_nvenc", "libx265", "h264_nvenc", "libx264", "av1_nvenc", "libsvtav1")
_CASES = ("source", "crop", "downscale", "ten_bit_sdr")
_CONTAINERS = (".mp4", ".mkv")
_TEN_BIT_PIX_FMT = "yuv420p10le"
_CROP_FILTER = "crop=1920:1080:0:0"
_SCALE_FILTER = "scale=1280:720"
_OUTPUT_SIZE = (1280, 720)
_MAXRATE_KBPS = 8000


def _layout(ten_bit: bool) -> StreamLayout:
    """10비트 SDR 표본이면 픽셀 형식만 10비트로 둔 HEVC 영상 한 개와 AAC 오디오 한 개"""
    video: dict[str, object] = {
        "index": 0, "codec_type": "video", "codec_name": "hevc",
        "field_order": "progressive", "color_primaries": "bt709",
        "color_transfer": "bt709", "color_space": "bt709", "color_range": "tv",
    }
    if ten_bit:
        video["pix_fmt"] = _TEN_BIT_PIX_FMT
    audio: dict[str, object] = {"index": 1, "codec_type": "audio", "codec_name": "aac"}
    return parse_stream_layout({"streams": [video, audio]})


def _plan(encoder: str, case: str, source_ext: str) -> EncodePlan:
    """골든 행 하나의 인코딩 계획. 필터와 최대 비트레이트는 경우(case)로만 정한다"""
    source_path = f"videos/a{source_ext}"
    downscale = case == "downscale"
    return build_encode_plan(
        source_path=source_path,
        part_path=source_path + ".part",
        output_path=source_path,
        source_ext=source_ext,
        encoder=encoder,
        quality=_QUALITY,
        fps=_FPS,
        layout=_layout(case == "ten_bit_sdr"),
        container_policy="keep",
        tag_value=build_encode_tag(encoder, _QUALITY, _TAG_TIME),
        output_size=_OUTPUT_SIZE if downscale else None,
        scale_filter=_SCALE_FILTER if downscale else None,
        crop_filter=_CROP_FILTER if case == "crop" else None,
        maxrate_kbps=_MAXRATE_KBPS if downscale else None,
    )


# - 모든 행이 공유하는 머리(실행 파일 제외)와 꼬리. 영상 인자만 행마다 리터럴로 둠
_COMMON_HEAD = (
    "-hide_banner", "-nostdin", "-n", "-progress", "pipe:1", "-nostats", "-threads", "0", "-thread_type", "frame",
    "-hwaccel", "auto"
)
_MAP_ARGS = ("-map", "0:0", "-map", "0:1")
_POST_AUDIO_ARGS = ("-c:a:0", "copy", "-map_metadata", "0", "-map_chapters", "0")
_MP4_REST = (
    "-write_tmcd", "0", "-metadata", "video_scripts_encode=", "-fps_mode", "passthrough", "-f", "mp4",
    "videos/a.mp4.part"
)
_MKV_METADATA_HEAD = (
    "-metadata", "video_scripts_encode=", "-metadata", "KEYWORDS=", "-metadata"
)
_MKV_REST = (
    "-fps_mode", "passthrough", "-f", "matroska", "videos/a.mkv.part"
)
# - MKV 상세 값 리터럴. 태그 형식이 바뀌면 이 값들이 먼저 달라져야 함
_TAG_VALUES = {
    "hevc_nvenc": "v=1;enc=hevc_nvenc;q=23.9;at=2026-11-18T05:00:00Z;app=0.1.0",
    "libx265": "v=1;enc=libx265;q=23.9;at=2026-11-18T05:00:00Z;app=0.1.0",
    "h264_nvenc": "v=1;enc=h264_nvenc;q=23.9;at=2026-11-18T05:00:00Z;app=0.1.0",
    "libx264": "v=1;enc=libx264;q=23.9;at=2026-11-18T05:00:00Z;app=0.1.0",
    "av1_nvenc": "v=1;enc=av1_nvenc;q=23.9;at=2026-11-18T05:00:00Z;app=0.1.0",
    "libsvtav1": "v=1;enc=libsvtav1;q=23.9;at=2026-11-18T05:00:00Z;app=0.1.0",
}
_SAMPLE_INPUT = (
    "-ss", "10.000", "-i", "videos/a.mp4", "-t", "6.000"
)
_SAMPLE_MAP = ("-map", "0:0")
_SAMPLE_REST = (
    "-map_metadata", "0", "-map_chapters", "0", "-write_tmcd", "0", "-metadata", "video_scripts_encode=",
    "-fps_mode", "passthrough", "-f", "mp4", "videos/a.sample.mp4.part"
)


def _expected_row(encoder: str, container: str, video_args: tuple[str, ...]) -> tuple[str, ...]:
    """행 전체 인자 목록: 공유 머리, 입력과 매핑, 영상 인자, 공유 꼬리를 차례로 이어 붙임"""
    head = ("ffmpeg", *_COMMON_HEAD, "-i", f"videos/a{container}", *_MAP_ARGS)
    if container == ".mkv":
        return (*head, *video_args, *_POST_AUDIO_ARGS, *_MKV_METADATA_HEAD,
                "VIDEO_SCRIPTS_ENCODE=" + _TAG_VALUES[encoder], *_MKV_REST)
    return (*head, *video_args, *_POST_AUDIO_ARGS, *_MP4_REST)


def _expected_sample_row(video_args: tuple[str, ...]) -> tuple[str, ...]:
    """시험 인코딩 행 전체 인자 목록: 주 영상만 남기고 mp4 컨테이너로 씀"""
    return ("ffmpeg", *_COMMON_HEAD, *_SAMPLE_INPUT, *_SAMPLE_MAP, *video_args, *_SAMPLE_REST)


# - 영상 인자 리터럴: 인코더 옵션, 프로필, 품질, 픽셀 형식, 필터, 태그, 키프레임, 색 정보
_VIDEO_ARGS: dict[tuple[str, str, str], tuple[str, ...]] = {
    ("hevc_nvenc", "source", ".mp4"): (
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "main", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-tag:v:0", "hvc1", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("hevc_nvenc", "source", ".mkv"): (
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "main", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("hevc_nvenc", "crop", ".mp4"): (
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "main", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "crop=1920:1080:0:0",
        "-tag:v:0", "hvc1", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("hevc_nvenc", "crop", ".mkv"): (
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "main", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "crop=1920:1080:0:0",
        "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    ("hevc_nvenc", "downscale", ".mp4"): (
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "main", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "scale=1280:720",
        "-maxrate:v:0", "8000k", "-tag:v:0", "hvc1", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("hevc_nvenc", "downscale", ".mkv"): (
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "main", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "scale=1280:720",
        "-maxrate:v:0", "8000k", "-g:v:0", "30", "-color_primaries:v:0",
        "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("hevc_nvenc", "ten_bit_sdr", ".mp4"): (
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "main10", "-cq:v:0", "23.9", "-pix_fmt:v:0", "p010le", "-tag:v:0", "hvc1", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("hevc_nvenc", "ten_bit_sdr", ".mkv"): (
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "main10", "-cq:v:0", "23.9", "-pix_fmt:v:0", "p010le", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libx265", "source", ".mp4"): (
        "-c:v:0", "libx265", "-preset:v:0", "medium", "-crf:v:0", "19.1", "-pix_fmt:v:0", "yuv420p", "-tag:v:0",
        "hvc1", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0",
        "bt709", "-color_range:v:0", "tv"
    ),
    ("libx265", "source", ".mkv"): (
        "-c:v:0", "libx265", "-preset:v:0", "medium", "-crf:v:0", "19.1", "-pix_fmt:v:0", "yuv420p", "-g:v:0",
        "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    ("libx265", "crop", ".mp4"): (
        "-c:v:0", "libx265", "-preset:v:0", "medium", "-crf:v:0", "19.1", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "crop=1920:1080:0:0", "-tag:v:0", "hvc1", "-g:v:0", "30", "-color_primaries:v:0", "bt709",
        "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("libx265", "crop", ".mkv"): (
        "-c:v:0", "libx265", "-preset:v:0", "medium", "-crf:v:0", "19.1", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "crop=1920:1080:0:0", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("libx265", "downscale", ".mp4"): (
        "-c:v:0", "libx265", "-preset:v:0", "medium", "-crf:v:0", "19.1", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "scale=1280:720", "-maxrate:v:0", "8000k", "-bufsize:v:0", "16000k", "-tag:v:0", "hvc1", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libx265", "downscale", ".mkv"): (
        "-c:v:0", "libx265", "-preset:v:0", "medium", "-crf:v:0", "19.1", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "scale=1280:720", "-maxrate:v:0", "8000k", "-bufsize:v:0", "16000k", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libx265", "ten_bit_sdr", ".mp4"): (
        "-c:v:0", "libx265", "-preset:v:0", "medium", "-profile:v:0", "main10", "-crf:v:0", "19.1", "-pix_fmt:v:0",
        "yuv420p10le", "-tag:v:0", "hvc1", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0",
        "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("libx265", "ten_bit_sdr", ".mkv"): (
        "-c:v:0", "libx265", "-preset:v:0", "medium", "-profile:v:0", "main10", "-crf:v:0", "19.1", "-pix_fmt:v:0",
        "yuv420p10le", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("h264_nvenc", "source", ".mp4"): (
        "-c:v:0", "h264_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "high", "-cq:v:0", "25.2", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("h264_nvenc", "source", ".mkv"): (
        "-c:v:0", "h264_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "high", "-cq:v:0", "25.2", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("h264_nvenc", "crop", ".mp4"): (
        "-c:v:0", "h264_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "high", "-cq:v:0", "25.2", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "crop=1920:1080:0:0",
        "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    ("h264_nvenc", "crop", ".mkv"): (
        "-c:v:0", "h264_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "high", "-cq:v:0", "25.2", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "crop=1920:1080:0:0",
        "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    ("h264_nvenc", "downscale", ".mp4"): (
        "-c:v:0", "h264_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "high", "-cq:v:0", "25.2", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "scale=1280:720",
        "-maxrate:v:0", "8000k", "-g:v:0", "30", "-color_primaries:v:0",
        "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("h264_nvenc", "downscale", ".mkv"): (
        "-c:v:0", "h264_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "high", "-cq:v:0", "25.2", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "scale=1280:720",
        "-maxrate:v:0", "8000k", "-g:v:0", "30", "-color_primaries:v:0",
        "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("h264_nvenc", "ten_bit_sdr", ".mp4"): (
        "-c:v:0", "h264_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "high", "-cq:v:0", "25.2", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("h264_nvenc", "ten_bit_sdr", ".mkv"): (
        "-c:v:0", "h264_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "high", "-cq:v:0", "25.2", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libx264", "source", ".mp4"): (
        "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "20.2", "-pix_fmt:v:0", "yuv420p", "-g:v:0",
        "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    ("libx264", "source", ".mkv"): (
        "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "20.2", "-pix_fmt:v:0", "yuv420p", "-g:v:0",
        "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    ("libx264", "crop", ".mp4"): (
        "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "20.2", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "crop=1920:1080:0:0", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("libx264", "crop", ".mkv"): (
        "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "20.2", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "crop=1920:1080:0:0", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("libx264", "downscale", ".mp4"): (
        "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "20.2", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "scale=1280:720", "-maxrate:v:0", "8000k", "-bufsize:v:0", "16000k", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libx264", "downscale", ".mkv"): (
        "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "20.2", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "scale=1280:720", "-maxrate:v:0", "8000k", "-bufsize:v:0", "16000k", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libx264", "ten_bit_sdr", ".mp4"): (
        "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "20.2", "-pix_fmt:v:0", "yuv420p", "-g:v:0",
        "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    ("libx264", "ten_bit_sdr", ".mkv"): (
        "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "20.2", "-pix_fmt:v:0", "yuv420p", "-g:v:0",
        "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    ("av1_nvenc", "source", ".mp4"): (
        "-c:v:0", "av1_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "0", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30", "-color_primaries:v:0",
        "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("av1_nvenc", "source", ".mkv"): (
        "-c:v:0", "av1_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "0", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30", "-color_primaries:v:0",
        "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("av1_nvenc", "crop", ".mp4"): (
        "-c:v:0", "av1_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "0", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "crop=1920:1080:0:0",
        "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    ("av1_nvenc", "crop", ".mkv"): (
        "-c:v:0", "av1_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "0", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "crop=1920:1080:0:0",
        "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    ("av1_nvenc", "downscale", ".mp4"): (
        "-c:v:0", "av1_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "0", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "scale=1280:720",
        "-maxrate:v:0", "8000k", "-g:v:0", "30", "-color_primaries:v:0",
        "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("av1_nvenc", "downscale", ".mkv"): (
        "-c:v:0", "av1_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "0", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "scale=1280:720",
        "-maxrate:v:0", "8000k", "-g:v:0", "30", "-color_primaries:v:0",
        "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("av1_nvenc", "ten_bit_sdr", ".mp4"): (
        "-c:v:0", "av1_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "0", "-cq:v:0", "23.9", "-pix_fmt:v:0", "p010le", "-g:v:0", "30", "-color_primaries:v:0",
        "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("av1_nvenc", "ten_bit_sdr", ".mkv"): (
        "-c:v:0", "av1_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "0", "-cq:v:0", "23.9", "-pix_fmt:v:0", "p010le", "-g:v:0", "30", "-color_primaries:v:0",
        "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("libsvtav1", "source", ".mp4"): (
        "-c:v:0", "libsvtav1", "-preset:v:0", "4", "-crf:v:0", "15", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libsvtav1", "source", ".mkv"): (
        "-c:v:0", "libsvtav1", "-preset:v:0", "4", "-crf:v:0", "15", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libsvtav1", "crop", ".mp4"): (
        "-c:v:0", "libsvtav1", "-preset:v:0", "4", "-crf:v:0", "15", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "crop=1920:1080:0:0", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("libsvtav1", "crop", ".mkv"): (
        "-c:v:0", "libsvtav1", "-preset:v:0", "4", "-crf:v:0", "15", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "crop=1920:1080:0:0", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    ("libsvtav1", "downscale", ".mp4"): (
        "-c:v:0", "libsvtav1", "-preset:v:0", "4", "-crf:v:0", "15", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "scale=1280:720", "-maxrate:v:0", "8000k", "-bufsize:v:0", "16000k", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libsvtav1", "downscale", ".mkv"): (
        "-c:v:0", "libsvtav1", "-preset:v:0", "4", "-crf:v:0", "15", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "scale=1280:720", "-maxrate:v:0", "8000k", "-bufsize:v:0", "16000k", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libsvtav1", "ten_bit_sdr", ".mp4"): (
        "-c:v:0", "libsvtav1", "-preset:v:0", "4", "-crf:v:0", "15", "-pix_fmt:v:0", "yuv420p10le", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    ("libsvtav1", "ten_bit_sdr", ".mkv"): (
        "-c:v:0", "libsvtav1", "-preset:v:0", "4", "-crf:v:0", "15", "-pix_fmt:v:0", "yuv420p10le", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
}


# - 시험 인코딩 영상 인자 리터럴: 품질만 22.0이고 나머지는 source 경우와 같음
_SAMPLE_VIDEO_ARGS: dict[str, tuple[str, ...]] = {
    "hevc_nvenc": (
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "main", "-cq:v:0", "22.0", "-pix_fmt:v:0", "yuv420p", "-tag:v:0", "hvc1", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    "libx265": (
        "-c:v:0", "libx265", "-preset:v:0", "medium", "-crf:v:0", "18.3", "-pix_fmt:v:0", "yuv420p", "-tag:v:0",
        "hvc1", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0",
        "bt709", "-color_range:v:0", "tv"
    ),
    "h264_nvenc": (
        "-c:v:0", "h264_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "high", "-cq:v:0", "23.4", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
    "libx264": (
        "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "19.4", "-pix_fmt:v:0", "yuv420p", "-g:v:0",
        "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    "av1_nvenc": (
        "-c:v:0", "av1_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "0", "-cq:v:0", "22.0", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30", "-color_primaries:v:0",
        "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
    "libsvtav1": (
        "-c:v:0", "libsvtav1", "-preset:v:0", "4", "-crf:v:0", "11", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0",
        "tv"
    ),
}


class TestGoldenEncodeArgs(unittest.TestCase):
    """인코더, 필터 경우, 컨테이너 조합 48행의 전체 FFmpeg 인자 목록"""

    def test_full_argument_list_matches_golden(self) -> None:
        """48행 모두 제품이 만드는 전체 인자 목록과 저장한 리터럴이 일치함을 검증"""
        for encoder in _ENCODERS:
            for case in _CASES:
                for container in _CONTAINERS:
                    with self.subTest(encoder=encoder, case=case, container=container):
                        key = (encoder, case, container)
                        self.assertEqual(
                            tuple(build_ffmpeg_args(_plan(encoder, case, container))),
                            _expected_row(encoder, container, _VIDEO_ARGS[key]),
                        )

    def test_golden_keys_cover_every_row(self) -> None:
        """리터럴 키 집합이 48행 전체와 같아 빠진 행이 있으면 실패함을 검증"""
        expected = {
            (encoder, case, container)
            for encoder in _ENCODERS
            for case in _CASES
            for container in _CONTAINERS
        }
        self.assertEqual(set(_VIDEO_ARGS), expected)

    def test_sample_argument_list_matches_golden(self) -> None:
        """시험 인코딩 6행의 전체 인자 목록과 저장한 리터럴이 일치함을 검증"""
        for encoder in _ENCODERS:
            with self.subTest(encoder=encoder):
                plan = _plan(encoder, "source", ".mp4")
                args = build_sample_ffmpeg_args(
                    plan,
                    start_sec=_SAMPLE_START_SEC,
                    duration_sec=_SAMPLE_DURATION_SEC,
                    part_path=_SAMPLE_PART_PATH,
                    quality=_SAMPLE_QUALITY,
                )
                self.assertEqual(
                    tuple(args), _expected_sample_row(_SAMPLE_VIDEO_ARGS[encoder])
                )


_COMBINED_FILTER = _CROP_FILTER + "," + _SCALE_FILTER


def _combined_plan(
    encoder: str,
    source_ext: str,
    *,
    crop_filter: str | None,
    scale_filter: str | None,
    maxrate: bool,
) -> EncodePlan:
    """자르기와 축소를 함께 쓰는 계획. 필터 값과 최대 비트레이트는 인자로만 정함"""
    source_path = f"videos/a{source_ext}"
    return build_encode_plan(
        source_path=source_path,
        part_path=source_path + ".part",
        output_path=source_path,
        source_ext=source_ext,
        encoder=encoder,
        quality=_QUALITY,
        fps=_FPS,
        layout=_layout(False),
        container_policy="keep",
        tag_value=build_encode_tag(encoder, _QUALITY, _TAG_TIME),
        output_size=_OUTPUT_SIZE if scale_filter is not None else None,
        scale_filter=scale_filter,
        crop_filter=crop_filter,
        maxrate_kbps=_MAXRATE_KBPS if maxrate else None,
    )


# - 자르기와 축소를 함께 쓰는 행의 전체 인자 리터럴. 필터 값은 자르기, 축소 순서로 이어 붙음
_COMBINED_FULL_ARGS: dict[tuple[str, str], tuple[str, ...]] = {
    ("hevc_nvenc", ".mp4"): (
        "ffmpeg", "-hide_banner", "-nostdin", "-n", "-progress", "pipe:1", "-nostats", "-threads", "0",
        "-thread_type", "frame", "-hwaccel", "auto", "-i", "videos/a.mp4", "-map", "0:0", "-map", "0:1",
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto",
        "-profile:v:0", "main", "-cq:v:0", "23.9", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "crop=1920:1080:0:0,scale=1280:720", "-maxrate:v:0", "8000k", "-tag:v:0", "hvc1", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv", "-c:a:0", "copy", "-map_metadata", "0", "-map_chapters", "0",
        "-write_tmcd", "0", "-metadata", "video_scripts_encode=", "-fps_mode", "passthrough", "-f", "mp4",
        "videos/a.mp4.part"
    ),
    ("libx265", ".mkv"): (
        "ffmpeg", "-hide_banner", "-nostdin", "-n", "-progress", "pipe:1", "-nostats", "-threads", "0",
        "-thread_type", "frame", "-hwaccel", "auto", "-i", "videos/a.mkv", "-map", "0:0", "-map", "0:1",
        "-c:v:0", "libx265", "-preset:v:0", "medium", "-crf:v:0", "19.1", "-pix_fmt:v:0", "yuv420p",
        "-filter:v:0", "crop=1920:1080:0:0,scale=1280:720", "-maxrate:v:0", "8000k", "-bufsize:v:0",
        "16000k", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv", "-c:a:0", "copy", "-map_metadata", "0",
        "-map_chapters", "0", "-metadata", "video_scripts_encode=", "-metadata", "KEYWORDS=", "-metadata",
        "VIDEO_SCRIPTS_ENCODE=" + _TAG_VALUES["libx265"], "-fps_mode", "passthrough", "-f", "matroska",
        "videos/a.mkv.part"
    ),
    ("libx264", ".mp4"): (
        "ffmpeg", "-hide_banner", "-nostdin", "-n", "-progress", "pipe:1", "-nostats", "-threads", "0",
        "-thread_type", "frame", "-hwaccel", "auto", "-i", "videos/a.mp4", "-map", "0:0", "-map", "0:1",
        "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "20.2", "-pix_fmt:v:0", "yuv420p",
        "-filter:v:0", "crop=1920:1080:0:0,scale=1280:720", "-maxrate:v:0", "8000k", "-bufsize:v:0",
        "16000k", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv", "-c:a:0", "copy", "-map_metadata", "0",
        "-map_chapters", "0", "-write_tmcd", "0", "-metadata", "video_scripts_encode=", "-fps_mode",
        "passthrough", "-f", "mp4", "videos/a.mp4.part"
    ),
}


# - `video_identity_args` 리터럴: 디코딩 인자 뒤에 고정 품질 22.0, 30.0의 영상 인자를 차례로 붙임
_COMBINED_IDENTITY_ARGS: dict[str, tuple[str, ...]] = {
    "hevc_nvenc": (
        "-threads", "0", "-thread_type", "frame", "-hwaccel", "auto", "-c:v:0", "hevc_nvenc", "-preset:v:0",
        "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto", "-profile:v:0", "main", "-cq:v:0",
        "22.0", "-pix_fmt:v:0", "yuv420p", "-filter:v:0", "crop=1920:1080:0:0,scale=1280:720",
        "-maxrate:v:0", "8000k", "-tag:v:0", "hvc1", "-g:v:0", "30", "-color_primaries:v:0", "bt709",
        "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv",
        "-c:v:0", "hevc_nvenc", "-preset:v:0", "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0",
        "auto", "-profile:v:0", "main", "-cq:v:0", "30.0", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "crop=1920:1080:0:0,scale=1280:720", "-maxrate:v:0", "8000k", "-tag:v:0", "hvc1", "-g:v:0", "30",
        "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709", "-colorspace:v:0", "bt709",
        "-color_range:v:0", "tv"
    ),
    "libx265": (
        "-threads", "0", "-thread_type", "frame", "-hwaccel", "auto", "-c:v:0", "libx265", "-preset:v:0",
        "medium", "-crf:v:0", "18.3", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "crop=1920:1080:0:0,scale=1280:720", "-maxrate:v:0", "8000k", "-bufsize:v:0", "16000k",
        "-tag:v:0", "hvc1", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv", "-c:v:0", "libx265", "-preset:v:0", "medium",
        "-crf:v:0", "21.7", "-pix_fmt:v:0", "yuv420p", "-filter:v:0",
        "crop=1920:1080:0:0,scale=1280:720", "-maxrate:v:0", "8000k", "-bufsize:v:0", "16000k",
        "-tag:v:0", "hvc1", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0", "bt709",
        "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
    ),
}

# - 필터가 없는 `video_identity_args` 리터럴. 필터 인자가 끼지 않음
_SOURCE_IDENTITY_ARGS: tuple[str, ...] = (
    "-threads", "0", "-thread_type", "frame", "-hwaccel", "auto", "-c:v:0", "h264_nvenc", "-preset:v:0",
    "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto", "-profile:v:0", "high", "-cq:v:0",
    "23.4", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0",
    "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv", "-c:v:0", "h264_nvenc", "-preset:v:0",
    "p4", "-tune:v:0", "hq", "-rc:v:0", "vbr", "-level:v:0", "auto", "-profile:v:0", "high", "-cq:v:0",
    "30.9", "-pix_fmt:v:0", "yuv420p", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0",
    "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv"
)

# - 빈 자르기 필터는 필터 체인에서 빠지고 축소 필터만 남은 행의 전체 인자 리터럴
_EMPTY_CROP_WITH_SCALE_ARGS: tuple[str, ...] = (
    "ffmpeg", "-hide_banner", "-nostdin", "-n", "-progress", "pipe:1", "-nostats", "-threads", "0",
    "-thread_type", "frame", "-hwaccel", "auto", "-i", "videos/a.mp4", "-map", "0:0", "-map", "0:1",
    "-c:v:0", "libx264", "-preset:v:0", "medium", "-crf:v:0", "20.2", "-pix_fmt:v:0", "yuv420p",
    "-filter:v:0", "scale=1280:720", "-g:v:0", "30", "-color_primaries:v:0", "bt709", "-color_trc:v:0",
    "bt709", "-colorspace:v:0", "bt709", "-color_range:v:0", "tv", "-c:a:0", "copy", "-map_metadata", "0",
    "-map_chapters", "0", "-write_tmcd", "0", "-metadata", "video_scripts_encode=", "-fps_mode",
    "passthrough", "-f", "mp4", "videos/a.mp4.part"
)


class TestCombinedFilterGoldenArgs(unittest.TestCase):
    """자르기와 축소를 함께 쓰는 계획의 전체 인자와 영상 정체성 인자, 빈 필터 처리"""

    def test_combined_filter_full_argument_list_matches_golden(self) -> None:
        """필터 값 `crop=1920:1080:0:0,scale=1280:720` 행의 전체 인자 목록이 리터럴과 일치함을 검증"""
        for encoder, container in (("hevc_nvenc", ".mp4"), ("libx265", ".mkv"), ("libx264", ".mp4")):
            with self.subTest(encoder=encoder, container=container):
                plan = _combined_plan(
                    encoder, container, crop_filter=_CROP_FILTER, scale_filter=_SCALE_FILTER, maxrate=True
                )
                self.assertEqual(tuple(build_ffmpeg_args(plan)), _COMBINED_FULL_ARGS[(encoder, container)])

    def test_combined_filter_value_joins_crop_then_scale(self) -> None:
        """필터 값이 자르기, 축소 순서로 이어 붙은 한 인자임을 검증"""
        plan = _combined_plan(
            "libx264", ".mp4", crop_filter=_CROP_FILTER, scale_filter=_SCALE_FILTER, maxrate=True
        )
        args = build_ffmpeg_args(plan)
        self.assertEqual(args[args.index("-filter:v:0") + 1], _COMBINED_FILTER)

    def test_combined_filter_video_identity_args_match_golden(self) -> None:
        """자르기와 축소를 함께 쓴 계획의 `video_identity_args` 튜플이 리터럴과 일치함을 검증"""
        for encoder in ("hevc_nvenc", "libx265"):
            with self.subTest(encoder=encoder):
                plan = _combined_plan(
                    encoder, ".mp4", crop_filter=_CROP_FILTER, scale_filter=_SCALE_FILTER, maxrate=True
                )
                self.assertEqual(video_identity_args(plan), _COMBINED_IDENTITY_ARGS[encoder])

    def test_source_video_identity_args_match_golden(self) -> None:
        """필터가 없는 계획의 `video_identity_args` 튜플에 필터 인자가 없음을 리터럴로 검증"""
        plan = _combined_plan("h264_nvenc", ".mp4", crop_filter=None, scale_filter=None, maxrate=False)
        self.assertEqual(video_identity_args(plan), _SOURCE_IDENTITY_ARGS)

    def test_empty_crop_filter_keeps_only_the_scale_filter(self) -> None:
        """빈 문자열 자르기 필터는 빠지고 축소 필터만 남은 전체 인자를 검증"""
        plan = _combined_plan("libx264", ".mp4", crop_filter="", scale_filter=_SCALE_FILTER, maxrate=False)
        self.assertEqual(tuple(build_ffmpeg_args(plan)), _EMPTY_CROP_WITH_SCALE_ARGS)

    def test_empty_crop_filter_without_scale_equals_the_source_row(self) -> None:
        """빈 문자열 자르기 필터에 축소가 없으면 필터 인자가 없고 필터 없는 행과 같음을 검증"""
        plan = _combined_plan("libx264", ".mp4", crop_filter="", scale_filter=None, maxrate=False)
        args = tuple(build_ffmpeg_args(plan))
        self.assertNotIn("-filter:v:0", args)
        self.assertEqual(args, _expected_row("libx264", ".mp4", _VIDEO_ARGS[("libx264", "source", ".mp4")]))


if __name__ == "__main__":
    unittest.main(verbosity=2)

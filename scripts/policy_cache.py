"""정책 측정의 캐시 신원: 스키마 접두사, 캐시 키, 제품 샘플 인자 서명

- 같은 명령을 다시 실행할 때 인코딩을 건너뛸 수 있도록 측정 한 건의 키를 만듦
- 제품 인자 구성이나 프리셋, 품질 매핑이 바뀌면 서명이 달라져 옛 캐시 행을 다시 쓰지 않음
"""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Sequence
from pathlib import Path

from scripts.frame_analysis_common import ClipFacts, Env

from src.core.encode.ffmpeg_command import build_sample_ffmpeg_args
from src.core.encode.stream_layout import KIND_VIDEO, StreamInfo, StreamLayout
from src.core.models import VideoProps

# - 인자 서명이나 제품 인자 구성이 바뀌면 옛 캐시 행을 다시 쓰지 않도록 스키마 접두사를 올림
CACHE_SCHEMA: str = "policy2"
SIGNATURE_HEX_DIGITS: int = 16
SIGNATURE_CLIP_NAME: str = "signature.mp4"
SIGNATURE_SAMPLE_SEC: float = 1.0
SIGNATURE_DROP_FLAGS: frozenset[str] = frozenset({"-ss", "-t"})
SIGNATURE_WIDTH: int = 1920
SIGNATURE_HEIGHT: int = 1080
SIGNATURE_FPS: float = 30.0
SIGNATURE_KBPS: int = 5000
SIGNATURE_AUDIO_KBPS: int = 128
SIGNATURE_SIZE_MB: float = 10.0
SIGNATURE_SOURCE_CODEC: str = "h264"
SIGNATURE_PIX_FMT: str = "yuv420p"


def cache_key(
    clip_name: str,
    clip_size: int,
    start_sec: float,
    duration_sec: float,
    encoder: str,
    options: Sequence[tuple[str, str]],
    quality: float,
    ffmpeg_version: str,
    signature: str = "",
) -> str:
    """측정 한 건의 캐시 키. 나열한 모든 부분이 키를 바꿈

    - `signature`는 제품 샘플 인자의 정규화 서명: 프리셋, 품질 매핑, 인자 구성이 바뀌면 키가 바뀜
    """
    parts = [
        CACHE_SCHEMA,
        clip_name,
        str(clip_size),
        f"{start_sec:.3f}",
        f"{duration_sec:.3f}",
        encoder,
        "|".join(f"{name}={value}" for name, value in sorted(options)),
        f"{quality:g}",
        ffmpeg_version.strip(),
        signature,
    ]
    return "|".join(parts)


def ffmpeg_version_line(ffmpeg: str) -> str:
    """ffmpeg -version 첫 줄(캐시 키의 build 판 구분)"""
    completed = subprocess.run(
        [ffmpeg, "-version"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    first = completed.stdout.decode("utf-8", errors="replace").splitlines()
    return first[0].strip() if first else ""


def sample_args_signature(env: Env, encoder: str, quality: float) -> str:
    """제품 샘플 인자의 정규화 서명(경로, 시작/길이 값은 뺌)

    - 프리셋, 품질 매핑, 인자 빌더 구성이 바뀌면 실제 샘플 인자가 달라져 서명이 바뀜
    - 클립을 읽지 않도록 고정한 대표 속성으로 계획을 세우고, 실제 값과 무관한 `-ss`/`-t` 값만 지움
    """
    props = VideoProps(
        filename=SIGNATURE_CLIP_NAME,
        width=SIGNATURE_WIDTH,
        height=SIGNATURE_HEIGHT,
        rotate_type=0,
        fps=SIGNATURE_FPS,
        vid_kbps=SIGNATURE_KBPS,
        aud_kbps=SIGNATURE_AUDIO_KBPS,
        vid_size_MB=SIGNATURE_SIZE_MB,
        duration=SIGNATURE_SAMPLE_SEC,
        codec=SIGNATURE_SOURCE_CODEC,
    )
    layout = StreamLayout(
        streams=(
            StreamInfo(index=0, kind=KIND_VIDEO, codec_name=SIGNATURE_SOURCE_CODEC, pix_fmt=SIGNATURE_PIX_FMT),
        )
    )
    facts = ClipFacts(index=0, path=Path(SIGNATURE_CLIP_NAME), props=props, layout=layout)
    args = build_sample_ffmpeg_args(
        env.plan(facts, encoder, quality),
        start_sec=0.0,
        duration_sec=SIGNATURE_SAMPLE_SEC,
        part_path=SIGNATURE_CLIP_NAME,
        quality=quality,
        ffmpeg_executable=env.ffmpeg,
    )
    kept: list[str] = []
    skip_next = False
    for token in args:
        if skip_next:
            skip_next = False
            continue
        if token in SIGNATURE_DROP_FLAGS:
            skip_next = True
            continue
        kept.append(token)
    digest = hashlib.sha256(" ".join(kept).encode("utf-8")).hexdigest()
    return digest[:SIGNATURE_HEX_DIGITS]

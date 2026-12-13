"""정책 측정 도구의 비교 기준 구간 생성(무손실, 원본 정밀도 유지)

- 제품 품질 매핑(`to_encoder_quality`)은 libx264 품질 0을 CRF 0이 아닌 유손실 값으로 옮기므로 쓰지 않음
- 8비트는 libx264 CRF 0, 10비트는 libx265 무손실: libx264 CRF 0은 High 4:4:4 Predictive 프로파일에서만
  참 무손실이라 4:2:0 10비트 출력은 프레임이 원본과 달라짐
- 파일 이름에 원본 크기, 수정 시각, 픽셀 형식을 넣어 옛 기준 구간이나 원본이 바뀐 기준 구간을 재사용하지 않음
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from scripts.frame_analysis_common import ClipFacts, Env

REFERENCE_PREFIX: str = "ref_lossless"
PENDING_MARK: str = ".part"
LOSSLESS_CRF: str = "0"
LOSSLESS_X265_PARAMS: str = "lossless=1"
EIGHT_BIT_PIXEL_FORMAT: str = "yuv420p"
TEN_BIT_PIXEL_FORMAT: str = "yuv420p10le"


def reference_pixel_format(facts: ClipFacts) -> str:
    """원본 정밀도를 유지하는 기준 구간 픽셀 형식"""
    return TEN_BIT_PIXEL_FORMAT if facts.layout.is_10bit else EIGHT_BIT_PIXEL_FORMAT


def primary_video_index(facts: ClipFacts) -> int | None:
    """커버 아트(첨부 이미지)를 제외한 첫 영상 스트림의 절대 인덱스

    - 제품(`stream_layout.primary_video`)과 같은 스트림을 골라야 커버 아트가 앞에 있어도 실제 영상을 뽑음
    - 영상 스트림이 없으면 None
    """
    video = facts.layout.primary_video
    return None if video is None else video.index


def map_selector(video_index: int | None) -> str:
    """기준 구간과 디코더 명령의 `-map` 값(주 영상 스트림 인덱스, 없으면 첫 영상 스트림)"""
    return "0:v:0" if video_index is None else f"0:{video_index}"


def reference_codec_args(pixel_format: str) -> list[str]:
    """픽셀 형식별 참 무손실 인코더 인자"""
    if pixel_format == TEN_BIT_PIXEL_FORMAT:
        return ["-c:v", "libx265", "-x265-params", LOSSLESS_X265_PARAMS]
    return ["-c:v", "libx264", "-crf", LOSSLESS_CRF]


def reference_name(
    facts: ClipFacts, start_sec: float, duration_sec: float, pixel_format: str, video_index: int | None = None
) -> str:
    """기준 구간 파일 이름

    - 원본 크기, 수정 시각(ns), 픽셀 형식, 주 영상 인덱스를 넣어 옛 파일이나 동명 다른 원본의 파일을 재사용하지 않음
    """
    stat = facts.path.stat()
    index = "none" if video_index is None else str(video_index)
    source = f"{facts.label}_{stat.st_size}_{stat.st_mtime_ns}"
    return f"{REFERENCE_PREFIX}_{source}_{pixel_format}_v{index}_{start_sec:.0f}_{duration_sec:.0f}.mp4"


def build_reference_args(
    ffmpeg: str,
    source_path: str,
    out_path: str,
    start_sec: float,
    duration_sec: float,
    pixel_format: str,
    *,
    video_index: int | None = None,
) -> list[str]:
    """짧은 구간을 무손실로 뽑는 FFmpeg 인자(제품 품질 매핑을 거치지 않음)"""
    return [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-ss",
        f"{max(0.0, start_sec):.3f}",
        "-i",
        source_path,
        "-t",
        f"{max(0.1, duration_sec):.3f}",
        "-map",
        map_selector(video_index),
        "-an",
        "-sn",
        "-dn",
        *reference_codec_args(pixel_format),
        "-pix_fmt",
        pixel_format,
        "-fps_mode",
        "passthrough",
        out_path,
    ]


def pending_path(out_path: Path) -> Path:
    """인코딩 도중 결과를 받는 임시 경로(완성 전 파일을 기준으로 쓰지 않게 함)

    - 마지막 확장자를 유지: FFmpeg는 출력 확장자로 컨테이너를 정하므로 `.mp4.part`는 형식을 못 정해 실패함
    """
    return out_path.with_name(f"{out_path.stem}{PENDING_MARK}{out_path.suffix}")


def is_complete(path: Path) -> bool:
    """파일이 있고 비어 있지 않은지(중단된 인코딩의 잔여 파일과 구분)"""
    return path.is_file() and path.stat().st_size > 0


def reference_segment(env: Env, facts: ClipFacts, start_sec: float, duration_sec: float) -> Path | None:
    """기준 구간을 무손실로 만들고 경로를 반환. 실패하면 None

    - 캐시 경로에는 성공한 결과만 놓음: 중단되거나 실패한 인코딩의 부분 파일이 기준이 되지 않게 함
    - 인코딩은 같은 폴더의 임시 파일로 받고, 성공 뒤에만 캐시 경로로 옮김
    """
    pixel_format = reference_pixel_format(facts)
    video_index = primary_video_index(facts)
    out_path = Path(
        env.out_dir, reference_name(facts, start_sec, duration_sec, pixel_format, video_index)
    )
    if is_complete(out_path):
        return out_path
    temp_path = pending_path(out_path)
    out_path.unlink(missing_ok=True)
    temp_path.unlink(missing_ok=True)
    args = build_reference_args(
        env.ffmpeg,
        str(facts.path),
        str(temp_path),
        start_sec,
        duration_sec,
        pixel_format,
        video_index=video_index,
    )
    outcome = env.encode_runner(args, str(env.out_dir))
    if outcome.returncode != 0 or not is_complete(temp_path):
        temp_path.unlink(missing_ok=True)
        return None
    temp_path.replace(out_path)
    return out_path


def reference_provider(env: Env) -> Callable[[ClipFacts, float, float], Path | None]:
    """`Tool`에 넘길 기준 구간 제공자"""
    return lambda facts, start_sec, duration_sec: reference_segment(env, facts, start_sec, duration_sec)

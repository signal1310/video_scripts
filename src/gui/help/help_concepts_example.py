"""판정 원리 계산 예시에 쓰는 표본 영상과 비트레이트 배율 도우미"""

from __future__ import annotations

from src.core.config import BitrateModelConfig, ClassifierConfig
from src.core.evaluation.quality_metrics import (
    FPS_HYSTERESIS_TOLERANCE,
    REFERENCE_ENCODE_FPS,
    REFERENCE_ENCODE_HEIGHT,
    REFERENCE_ENCODE_WIDTH,
    calc_optimal_bitrate,
)
from src.core.evaluation.size_estimator import stream_mb_at_kbps
from src.core.models import VideoProps

EXAMPLE_WIDTH: int = 3840
EXAMPLE_HEIGHT: int = 2160
EXAMPLE_FPS: float = 60.0
EXAMPLE_BITRATE_MULTIPLE: float = 3.0
EXAMPLE_AUD_KBPS: int = 192
EXAMPLE_DURATION_MIN: float = 10.0
EXAMPLE_FIXED_MB: float = 60.0
EXAMPLE_KEYFRAME_SEC: float = 8.0


def area_factor(bm: BitrateModelConfig, width: int, height: int) -> float:
    """기준 영상 대비 해상도 면적 배수(K_면적)"""
    return (width * height / (bm.base_width * bm.base_height)) ** bm.area_scaling_exponent


def fps_factor(bm: BitrateModelConfig, fps: float) -> float:
    """기준 영상 FPS 대비 프레임 배수(K_fps). 무시 오차 이내면 1.0"""
    if fps > bm.base_fps + FPS_HYSTERESIS_TOLERANCE:
        return (fps / bm.base_fps) ** bm.fps_scaling_exponent
    return 1.0


def workload_ratio(width: int, height: int, fps: float) -> float:
    """1080p 30fps 대비 초당 화소 처리량 배수(W_ratio)"""
    return (width * height * fps) / (
        REFERENCE_ENCODE_WIDTH * REFERENCE_ENCODE_HEIGHT * REFERENCE_ENCODE_FPS
    )


def cap_label(maxrate_kbps: int | None, level_cap_kbps: int | None) -> str:
    """실제로 적용된 상한 이름 표기(둘 다 있으면 더 작은 쪽, 규격 상한이 없으면 레벨 상한)"""
    if level_cap_kbps is not None and (
        maxrate_kbps is None or level_cap_kbps <= maxrate_kbps
    ):
        return "레벨 상한"
    return "최대 비트레이트 상한"


def example_video(cfg: ClassifierConfig) -> VideoProps:
    """판정 원리 계산 예시에 쓰는 표본 영상(4K 60fps H.264, 원본 최적 BR의 3배, 고정 60 MB, 10분, 8초 키프레임)"""
    source_optimal = calc_optimal_bitrate(
        EXAMPLE_WIDTH,
        EXAMPLE_HEIGHT,
        cfg.bitrate_model,
        cfg.codec_weights,
        EXAMPLE_FPS,
        "h264",
        cfg.encode.baseline_cq,
    )
    vid_kbps = round(EXAMPLE_BITRATE_MULTIPLE * source_optimal)
    duration_sec = EXAMPLE_DURATION_MIN * 60.0
    stream_mb = stream_mb_at_kbps(vid_kbps, duration_sec)
    return VideoProps(
        filename="example.mp4",
        width=EXAMPLE_WIDTH,
        height=EXAMPLE_HEIGHT,
        rotate_type=0,
        fps=EXAMPLE_FPS,
        vid_kbps=vid_kbps,
        aud_kbps=EXAMPLE_AUD_KBPS,
        vid_size_MB=stream_mb + EXAMPLE_FIXED_MB,
        duration=duration_sec,
        codec="h264",
        keyframe_interval=EXAMPLE_KEYFRAME_SEC,
    )

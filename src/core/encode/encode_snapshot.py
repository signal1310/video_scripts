"""ffprobe 응답에서 원본과 결과 파일의 미디어 스냅샷과 실행 환경 값 JSON을 만드는 모듈

- 파일 경로, 파일 이름, 제목처럼 자유 텍스트인 태그는 담지 않음(개인 정보와 잡음 방지)
- 값이 없거나 잘못되면 null로 두고 지어내지 않음
- 스트림 값은 parse_stream_layout이 이미 읽은 값을 재사용하고, 해상도와 채널, 프레임 수만 원본 응답에서 더 읽음
- 보존 비교 같은 파생 값은 담지 않음(두 스냅샷에서 나중에 계산)
"""

import json
import math
from collections.abc import Mapping
from typing import Any

from src.core.app_version import APP_VERSION
from src.core.encode.stream_layout import (
    KIND_ATTACHMENT,
    KIND_AUDIO,
    KIND_SUBTITLE,
    StreamInfo,
    parse_positive_int,
    parse_stream_layout,
)
from src.core.encoder_specs import ENCODE_ARGS_REVISION

FPS_DECIMALS: int = 3


def _text(raw: Any) -> str | None:
    """비어 있지 않은 문자열이면 그 값, 아니면 None"""
    if raw is None:
        return None
    text = str(raw).strip()
    return text or None


def _positive_float(raw: Any) -> float | None:
    """양의 실수 문자열이나 숫자를 실수로. 0 이하이거나 잘못된 값이면 None"""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def _rational_float(raw: Any) -> float | None:
    """`분자/분모` 비율 문자열(예: 30000/1001)을 실수로. 분모가 0이거나 잘못된 값이면 None"""
    text = _text(raw)
    if text is None:
        return None
    numerator_text, _separator, denominator_text = text.partition("/")
    try:
        numerator = float(numerator_text)
        denominator = float(denominator_text) if denominator_text else 1.0
    except ValueError:
        return None
    if denominator == 0:
        return None
    value = numerator / denominator
    return round(value, FPS_DECIMALS) if math.isfinite(value) and value > 0 else None


def _raw_streams_by_index(probe: Mapping[str, Any]) -> dict[int, Mapping[str, Any]]:
    """원본 응답의 스트림을 인덱스로 찾을 수 있게 묶음. 인덱스가 정수가 아닌 항목은 뺌"""
    raw_streams = probe.get("streams")
    if not isinstance(raw_streams, list):
        return {}
    return {
        item["index"]: item
        for item in raw_streams
        if isinstance(item, Mapping) and isinstance(item.get("index"), int)
    }


def _language(stream: StreamInfo) -> str | None:
    """스트림 태그의 언어 코드"""
    return _text(stream.tags.get("language"))


def _video_entry(stream: StreamInfo, raw: Mapping[str, Any]) -> dict[str, object]:
    """주 영상 스트림의 코덱, 해상도, 프레임 수, 픽셀 포맷, 비트레이트"""
    # - 평균 프레임 수는 컨테이너에 따라 0/0으로 비어 있어, 그때는 실측 프레임 수로 대신함
    fps = _rational_float(raw.get("avg_frame_rate"))
    if fps is None:
        fps = _rational_float(raw.get("r_frame_rate"))
    return {
        "codec": _text(stream.codec_name),
        "width": parse_positive_int(raw.get("width")),
        "height": parse_positive_int(raw.get("height")),
        "fps": fps,
        "pixel_format": _text(stream.pix_fmt),
        "bit_rate_bps": stream.bit_rate_bps,
    }


def _audio_entry(stream: StreamInfo, raw: Mapping[str, Any]) -> dict[str, object]:
    """오디오 스트림의 코덱, 채널 수, 언어, 비트레이트"""
    return {
        "codec": _text(stream.codec_name),
        "channels": parse_positive_int(raw.get("channels")),
        "language": _language(stream),
        "bit_rate_bps": stream.bit_rate_bps,
    }


def _subtitle_entry(stream: StreamInfo) -> dict[str, object]:
    """자막 스트림의 코덱과 언어"""
    return {"codec": _text(stream.codec_name), "language": _language(stream)}


def _chapter_count(raw: Any) -> int | None:
    """챕터 목록 항목 수. 챕터 정보가 없으면 None"""
    return len(raw) if isinstance(raw, list) else None


def build_snapshot(probe: Mapping[str, Any]) -> dict[str, object]:
    """ffprobe JSON 응답(streams, format, chapters)에서 저장용 미디어 스냅샷을 만듦"""
    layout = parse_stream_layout(probe)
    raw_format = probe.get("format")
    fmt: Mapping[str, Any] = raw_format if isinstance(raw_format, Mapping) else {}
    raw_by_index = _raw_streams_by_index(probe)
    video = layout.primary_video
    return {
        "container": _text(fmt.get("format_name")),
        "duration_sec": _positive_float(fmt.get("duration")),
        "size_bytes": parse_positive_int(fmt.get("size")),
        "bit_rate_bps": parse_positive_int(fmt.get("bit_rate")),
        "video": None if video is None else _video_entry(video, raw_by_index.get(video.index, {})),
        "audio": [
            _audio_entry(stream, raw_by_index.get(stream.index, {}))
            for stream in layout.streams
            if stream.kind == KIND_AUDIO
        ],
        "subtitles": [
            _subtitle_entry(stream)
            for stream in layout.streams
            if stream.kind == KIND_SUBTITLE
        ],
        "chapter_count": _chapter_count(probe.get("chapters")),
        "attached_picture_count": sum(1 for stream in layout.streams if stream.is_attached_pic),
        "other_attachment_count": sum(
            1 for stream in layout.streams if stream.kind == KIND_ATTACHMENT and not stream.is_attached_pic
        ),
    }


def snapshot_json(probe: Mapping[str, Any]) -> str:
    """미디어 스냅샷을 기록 저장용 JSON 문자열로 만듦"""
    return json.dumps(build_snapshot(probe), ensure_ascii=False, separators=(",", ":"))


def build_environment(ffmpeg_version: str, encoder: str, sample_tuner_version: int) -> dict[str, object]:
    """결과를 만든 소프트웨어 값: 앱 버전, FFmpeg 버전, 인코더, 인자 판, 표본 결정 판"""
    return {
        "app_version": APP_VERSION,
        "ffmpeg_version": ffmpeg_version,
        "encoder": encoder,
        "encode_args_revision": ENCODE_ARGS_REVISION,
        "sample_tuner_version": sample_tuner_version,
    }


def environment_json(ffmpeg_version: str, encoder: str, sample_tuner_version: int) -> str:
    """실행 환경 값을 기록 저장용 JSON 문자열로 만듦"""
    return json.dumps(
        build_environment(ffmpeg_version, encoder, sample_tuner_version),
        ensure_ascii=False,
        separators=(",", ":"),
    )

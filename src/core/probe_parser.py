"""ffprobe JSON 응답에서 스트림, 회전, 비트레이트, 키프레임 정보 추출 파서 모듈"""

import itertools
import json
import math
import re
import statistics
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from src.core.encode_tag import parse_encode_tag
from src.core.models import BYTES_PER_MB, VideoProps

PROBE_VERSION: int = 6
DEFAULT_FPS: float = 30.0
DEFAULT_FPS_RATIO: str = "30/1"
KEYFRAME_PROBE_WINDOWS_SEC: tuple[float, ...] = (2.5, 5.5, 10.0)
# - 가장 긴 단계 창(10초)보다 여유를 둬 단계별 경계의 키프레임이 단일 호출에 모두 포함되도록 함
KEYFRAME_PROBE_READ_WINDOW_SEC: float = 10.5
KEYFRAME_PACKET_FLAG: str = "K"
SHORT_SMALL_FOOTAGE_DURATION_SEC: float = 1.0
BITS_PER_KBIT: int = 1000
BITS_PER_BYTE: int = 8
MIN_VIDEO_BITRATE_SHARE: float = 0.85
MIN_VIDEO_KBPS: int = 1
BITRATE_TAG_KEYS: tuple[str, ...] = ("BPS", "BPS-eng")
HDR_COLOR_TRANSFERS: frozenset[str] = frozenset({"smpte2084", "arib-std-b67"})
DOVI_SIDE_DATA_MARKER: str = "dovi"
# - 구면 투영과 입체 정보는 VR 영상의 부가 정보로 판단하며, 인코딩 계획과 화질 분석이 함께 씀
VR_SIDE_DATA_TYPES: frozenset[str] = frozenset({"Spherical Mapping", "Stereo 3D"})
INTERLACED_FIELD_ORDERS: frozenset[str] = frozenset({"tt", "bb", "tb", "bt"})
STREAM_SUMMARY_CACHE_SIZE: int = 4096
HIGH_BIT_DEPTH_MIN_BITS: int = 10
HIGH_BIT_DEPTH_PIX_FMT_MARKERS: tuple[str, ...] = (
    "p10",
    "p12",
    "10le",
    "10be",
    "12le",
    "12be",
)
PCM_CODEC_PREFIX: str = "pcm_"
MIN_DIMENSION_PX: int = 1
HALF_CIRCLE_DEG: int = 180
FULL_CIRCLE_DEG: int = 360


def safe_dict(target: dict[str, Any] | None, key: str, default: Any = None) -> Any:
    """딕셔너리에서 지정한 키를 안전하게 조회

    대상이 딕셔너리가 아니거나 값이 None이면 기본값 반환
    """
    if isinstance(target, dict) and key in target and target[key] is not None:
        return target[key]
    return default


def safe_float(raw: Any, default: float = 0.0) -> float:
    """임의 값을 실수로 안전하게 파싱하며 실패 시 기본값을 반환"""
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (ValueError, TypeError):
        return default


def safe_int(raw: Any, default: int = 0) -> int:
    """임의 값을 정수로 안전하게 파싱하며 실패 시 기본값을 반환"""
    if raw is None or raw == "":
        return default
    try:
        return int(float(raw))
    except (ValueError, TypeError):
        return default


def parse_stream_bps(stream: dict[str, Any] | None) -> int | None:
    """스트림 비트레이트를 bps로 반환하며 bit_rate와 MKV BPS 태그 순으로 확인하고, 측정값이 없으면 None 반환"""
    candidates: list[Any] = [safe_dict(stream, "bit_rate", None)]
    tags = safe_dict(stream, "tags", None)
    if isinstance(tags, dict):
        candidates.extend(tags.get(key) for key in BITRATE_TAG_KEYS)
    for raw in candidates:
        bps = safe_int(raw, 0)
        if bps > 0:
            return bps
    return None


def parse_audio_stream_bps(stream: dict[str, Any] | None) -> int | None:
    """오디오 스트림 비트레이트를 bps로 반환하며 미기재 pcm_* 스트림은 샘플 정보로 역산"""
    bps = parse_stream_bps(stream)
    if bps is not None:
        return bps
    if stream is None:
        return None
    codec_name = str(safe_dict(stream, "codec_name", "")).lower().strip()
    if not codec_name.startswith(PCM_CODEC_PREFIX):
        return None
    channels = safe_int(safe_dict(stream, "channels", 0), 0)
    sample_rate = safe_int(safe_dict(stream, "sample_rate", 0), 0)
    bits_per_sample = safe_int(safe_dict(stream, "bits_per_sample", 0), 0)
    if bits_per_sample <= 0:
        bits_per_sample = safe_int(safe_dict(stream, "bits_per_raw_sample", 0), 0)
    if channels > 0 and sample_rate > 0 and bits_per_sample > 0:
        return channels * sample_rate * bits_per_sample
    return None


def estimate_video_bps(total_bps: int, aud_bps: int, *, audio_known: bool) -> int:
    """컨테이너 총 비트레이트에서 오디오 합을 제외해 비디오 비트레이트 산출

    모든 오디오 비트레이트를 알면 차감값을 그대로 사용하고, 일부라도 모르면 최소 비디오 비중(85%)을 하한으로 둠
    """
    if total_bps <= 0:
        return 0
    remainder = total_bps - aud_bps
    if audio_known:
        return max(remainder, 0)
    return max(remainder, int(total_bps * MIN_VIDEO_BITRATE_SHARE))


def is_high_bit_depth(pix_fmt: str, bits_per_raw_sample: int = 0) -> bool:
    """픽셀 포맷 표기나 원시 샘플 비트 수가 10비트 이상인지 판별

    - 스트림 프로빙 결과와 저장된 스트림 요약이 이 함수 하나로 같은 판단을 하도록 기준을 한곳에 둠
    """
    if bits_per_raw_sample >= HIGH_BIT_DEPTH_MIN_BITS:
        return True
    lowered = pix_fmt.lower().strip()
    return any(marker in lowered for marker in HIGH_BIT_DEPTH_PIX_FMT_MARKERS)


def is_hdr_transfer(color_transfer: str) -> bool:
    """전달 함수가 PQ 또는 HLG인지 판별"""
    return color_transfer.lower().strip() in HDR_COLOR_TRANSFERS


def is_dovi_side_data_type(side_data_type: str) -> bool:
    """부가 정보 종류가 Dolby Vision 구성 레코드인지 판별"""
    return DOVI_SIDE_DATA_MARKER in side_data_type.lower()


def is_10bit_stream(stream: dict[str, Any] | None) -> bool:
    """픽셀 포맷 또는 원시 샘플 비트 수가 10비트 이상인지 판별"""
    if stream is None:
        return False
    return is_high_bit_depth(
        str(safe_dict(stream, "pix_fmt", "")),
        safe_int(safe_dict(stream, "bits_per_raw_sample", 0), 0),
    )


def is_hdr_stream(stream: dict[str, Any] | None) -> bool:
    """전달 함수(PQ, HLG)나 Dolby Vision 구성 레코드가 있으면 HDR로 판정"""
    if stream is None:
        return False
    if is_hdr_transfer(str(safe_dict(stream, "color_transfer", ""))):
        return True
    side_data_list = safe_dict(stream, "side_data_list", None)
    if not isinstance(side_data_list, list):
        return False
    return any(
        isinstance(dat, dict) and is_dovi_side_data_type(str(dat.get("side_data_type", "")))
        for dat in side_data_list
    )


def parse_fps(fps_str: Any) -> float:
    """ffprobe의 분수형 FPS 문자열(예: '30000/1001', '60/1')을 실수(float)로 변환"""
    if not fps_str or not isinstance(fps_str, str):
        return DEFAULT_FPS
    try:
        if "/" in fps_str:
            num_str, den_str = fps_str.split("/", 1)
            num, den = float(num_str), float(den_str)
            if den <= 0 or num <= 0:
                return DEFAULT_FPS
            return num / den
        val = float(fps_str)
        return val if val > 0 else DEFAULT_FPS
    except (ValueError, ZeroDivisionError):
        return DEFAULT_FPS


def _parse_rotation_entry(
    raw_deg: Any, source_prefix: str, *, invert_ccw: bool
) -> tuple[int, str] | None:
    """원시 회전 각도를 [0, 360) 시계 방향 정수와 메타데이터 출처 문자열로 파싱"""
    try:
        val = float(raw_deg)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(val):
        return None
    deg = round(val)
    raw_label = f"{int(val)}°" if val.is_integer() else f"{val:g}°"
    cw_deg = (-deg if invert_ccw else deg) % FULL_CIRCLE_DEG
    return cw_deg, f"{source_prefix} {raw_label}"


def extract_rotate_info(vid_stream: dict[str, Any] | None) -> tuple[int, str | None]:
    """비디오 스트림의 회전 메타데이터를 (시계 방향 정규화 각도, 원시 메타 출처) 쌍으로 반환

    Display Matrix는 FFmpeg 규약상 반시계(CCW) 부호이므로 부호를 반전하고,
    tags.rotate(대소문자 무관)는 시계 방향(CW) 기준으로 [0, 360) 정규화
    """
    if not vid_stream:
        return 0, None

    side_data_list = safe_dict(vid_stream, "side_data_list", None)
    if isinstance(side_data_list, list):
        for dat in side_data_list:
            if isinstance(dat, dict) and "rotation" in dat:
                parsed = _parse_rotation_entry(
                    dat["rotation"], "Display Matrix", invert_ccw=True
                )
                if parsed is not None:
                    return parsed

    tags = safe_dict(vid_stream, "tags", None)
    if isinstance(tags, dict):
        for key, raw_val in tags.items():
            if str(key).lower() == "rotate":
                parsed = _parse_rotation_entry(
                    raw_val, "Stream Tag", invert_ccw=False
                )
                if parsed is not None:
                    return parsed

    return 0, None



def _parse_packet_time(raw: Any) -> float | None:
    """패킷 타임스탬프 문자열을 실수로 변환하며 N/A나 무효 값은 None 반환"""
    if raw is None or raw == "N/A":
        return None
    try:
        return float(raw)
    except (ValueError, TypeError):
        return None


def collect_keyframe_times(packets: list[dict[str, Any]]) -> list[float]:
    """패킷 목록에서 키프레임 시각을 오름차순으로 반환

    - 패킷은 디코드 순서로 출력되어 B-프레임이 있으면 pts가 뒤섞이므로 정렬 필요
    - pts가 없는 키프레임 패킷은 dts로 대체
    """
    keyframes: list[float] = []
    for packet in packets:
        flags = packet.get("flags")
        if not isinstance(flags, str) or KEYFRAME_PACKET_FLAG not in flags:
            continue
        ts = _parse_packet_time(packet.get("pts_time"))
        if ts is None:
            ts = _parse_packet_time(packet.get("dts_time"))
        if ts is not None:
            keyframes.append(ts)
    keyframes.sort()
    return keyframes


def mean_keyframe_gap(keyframe_times: list[float]) -> float | None:
    """정렬된 키프레임 시각에서 양의 간격의 산술 평균(초)을 산출하며 표본이 없으면 None 반환"""
    intervals: list[float] = [j - i for i, j in itertools.pairwise(keyframe_times) if j > i]
    if intervals:
        return statistics.mean(intervals)
    return None


def resolve_keyframe_interval(keyframe_times: list[float], duration: float) -> float:
    """정렬된 키프레임 시각에 단계 창을 적용해 키프레임 간격(초)을 확정

    - 짧은 소형 영상은 길이 자체를 반환
    - 단계 창 안의 키프레임으로 간격을 얻으면 그 값을 사용하고, 창이 영상 길이 이상이면 길이 반환
    - 모든 단계에서 간격을 얻지 못하면 마지막 단계 창 길이를 반환
    """
    if 0 < duration <= SHORT_SMALL_FOOTAGE_DURATION_SEC:
        return duration
    for lim in KEYFRAME_PROBE_WINDOWS_SEC:
        # - ffprobe read_intervals의 구간 끝은 배타적이므로 창 끝 시각의 키프레임은 제외
        interval = mean_keyframe_gap([t for t in keyframe_times if t < lim])
        if interval is not None:
            return interval
        if 0 < duration <= lim:
            return duration
    return KEYFRAME_PROBE_WINDOWS_SEC[-1]


def measure_keyframe_interval(probe: dict[str, Any], duration: float) -> float:
    """키프레임 패킷 출력에서 비디오 스트림의 키프레임 간격을 산출

    패킷에는 모든 스트림이 포함될 수 있으므로 build_video_props와 같은 기준의 비디오 스트림 인덱스로 거름
    """
    streams: list[dict[str, Any]] = probe.get("streams", [])
    vid_stream = select_video_stream(streams)
    vid_index = vid_stream.get("index") if vid_stream is not None else None
    packets: list[dict[str, Any]] = [
        packet
        for packet in probe.get("packets", [])
        if vid_index is not None and packet.get("stream_index") == vid_index
    ]
    return resolve_keyframe_interval(collect_keyframe_times(packets), duration)


def select_video_stream(streams: list[dict[str, Any]]) -> dict[str, Any] | None:
    """앨범 커버를 제외한 첫 비디오 스트림을 반환하며, 그런 스트림이 없으면 커버를 포함한 첫 비디오 스트림 반환"""
    vid_stream: dict[str, Any] | None = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video"
            and safe_dict(s.get("disposition"), "attached_pic", 0) != 1
        ),
        None,
    )
    if vid_stream is None:
        vid_stream = next(
            (s for s in streams if s.get("codec_type") == "video"), None
        )
    return vid_stream


def format_tags(fmt: Mapping[str, Any]) -> dict[str, str]:
    """컨테이너 태그를 문자열 사전으로 정규화하며, 태그 블록이 없거나 형식이 다르면 빈 사전 반환"""
    raw = fmt.get("tags")
    if not isinstance(raw, dict):
        return {}
    return {str(key): str(value) for key, value in raw.items()}


DURATION_TAG_KEY: str = "DURATION"
DURATION_TAG_PATTERN: re.Pattern[str] = re.compile(r"^(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)$")
SECONDS_PER_MINUTE: int = 60
SECONDS_PER_HOUR: int = 3600


def parse_duration_tag(text: str) -> float | None:
    """MKV 스트림 태그 `DURATION`(HH:MM:SS.nnnnnnnnn)을 초로 바꾸며, 형식이 다르거나 0 이하이면 None"""
    match = DURATION_TAG_PATTERN.match(text.strip())
    if match is None:
        return None
    hours, minutes, seconds = match.groups()
    total = int(hours) * SECONDS_PER_HOUR + int(minutes) * SECONDS_PER_MINUTE + float(seconds)
    return total if total > 0 else None


def video_duration_sec(video_stream: Mapping[str, Any] | None, fmt: Mapping[str, Any]) -> float:
    """영상 길이(초)를 영상 스트림 duration, 영상 스트림 DURATION 태그, 컨테이너 duration 순으로 첫 유효값에서 구함

    - 컨테이너 길이를 먼저 쓰면 오디오가 영상보다 긴 파일에서 영상 길이가 과대 평가됨
    - 원본 분석 프로빙과 결과 사후 검증이 같은 함수를 써서 두 길이를 같은 기준으로 비교
    """
    if video_stream is not None:
        stream_value = safe_float(video_stream.get("duration"), 0.0)
        if stream_value > 0:
            return stream_value
        raw_tags = video_stream.get("tags")
        if isinstance(raw_tags, Mapping):
            for key, value in raw_tags.items():
                if str(key).upper() == DURATION_TAG_KEY:
                    tagged = parse_duration_tag(str(value))
                    if tagged is not None:
                        return tagged
    return max(safe_float(fmt.get("duration"), 0.0), 0.0)


PROBE_PACKET_KEY: str = "packets"
PROBE_RESPONSE_ZLIB_LEVEL: int = 6


def compress_probe_response(probe: dict[str, Any]) -> bytes:
    """분석 응답에서 키프레임 패킷 목록을 뺀 나머지를 압축 JSON으로 직렬화(패킷 목록은 저장하지 않음)"""
    trimmed = {key: value for key, value in probe.items() if key != PROBE_PACKET_KEY}
    text = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":"))
    return zlib.compress(text.encode("utf-8"), PROBE_RESPONSE_ZLIB_LEVEL)


def decompress_probe_response(blob: bytes) -> dict[str, Any]:
    """compress_probe_response의 역변환"""
    loaded: object = json.loads(zlib.decompress(blob).decode("utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError("저장된 분석 응답 형식이 올바르지 않습니다")
    return loaded


def summarize_streams_from_probe(probe: Mapping[str, Any]) -> str:
    """ffprobe 응답의 streams 목록을 내부 요소 집계용 간략 JSON 문자열로 요약"""
    raw_streams = probe.get("streams")
    if not isinstance(raw_streams, list) or not raw_streams:
        return ""
    items: list[dict[str, object]] = []
    for stream in raw_streams:
        if not isinstance(stream, Mapping):
            continue
        kind = str(stream.get("codec_type", "")).lower()
        disp = stream.get("disposition")
        attached = bool(disp.get("attached_pic", 0)) if isinstance(disp, Mapping) else False
        item: dict[str, object] = {
            "kind": kind,
            "codec": str(stream.get("codec_name", "")).lower(),
            "attached_pic": attached,
        }
        if kind == "video":
            side_types = _side_data_types(stream)
            if side_types:
                item["side_data_types"] = side_types
            field_order = str(stream.get("field_order", "")).lower()
            if field_order:
                item["field_order"] = field_order
            pix_fmt = str(stream.get("pix_fmt", "")).lower()
            if pix_fmt:
                item["pix_fmt"] = pix_fmt
            raw_bits = safe_int(stream.get("bits_per_raw_sample", 0), 0)
            if raw_bits > 0:
                item["bits_per_raw_sample"] = raw_bits
        items.append(item)
    return json.dumps(items, separators=(",", ":"), ensure_ascii=False) if items else ""


def _side_data_types(stream: Mapping[str, Any]) -> list[str]:
    """영상 스트림의 VR 부가 정보 종류 목록(구면 투영, 입체 3D), 없으면 빈 목록"""
    side_data = stream.get("side_data_list")
    if not isinstance(side_data, list):
        return []
    return [
        str(item["side_data_type"])
        for item in side_data
        if isinstance(item, Mapping) and item.get("side_data_type") in VR_SIDE_DATA_TYPES
    ]


@dataclass(frozen=True, slots=True)
class StreamSummaryProps:
    """저장된 스트림 요약에서 표로 보여 줄 속성만 뽑은 결과

    - 요약 자체를 해석할 수 없으면 `parse_stream_summary_props`가 None을 반환함
    - 개별 항목의 키가 없어 판단할 수 없는 값은 None으로 두어 빈칸으로 보이게 함
    """

    audio_codecs: tuple[str, ...] | None
    audio_track_count: int
    subtitle_count: int
    attachment_count: int | None
    has_cover: bool | None
    is_interlaced: bool | None
    vr_types: tuple[str, ...] | None

    @property
    def audio_codec_text(self) -> str:
        """오디오 코덱 표시 문자열, 오디오가 없거나 정보를 알 수 없으면 빈 문자열"""
        if not self.audio_codecs:
            return ""
        return ", ".join(self.audio_codecs)

    @property
    def vr_types_text(self) -> str:
        """VR 부가 정보 종류 표시 문자열, 정보가 없으면 빈 문자열"""
        if not self.vr_types:
            return ""
        return ", ".join(self.vr_types)


def _validated_stream_items(
    stream_summary: str,
) -> list[tuple[Mapping[str, Any], str]] | None:
    """저장된 요약 JSON을 풀어 (스트림 항목, 종류) 목록으로 만듦, 형식이 틀리면 None"""
    if not stream_summary:
        return None
    try:
        raw: Any = json.loads(stream_summary)
    except ValueError:
        return None
    if not isinstance(raw, list) or not raw:
        return None
    items: list[tuple[Mapping[str, Any], str]] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            return None
        kind_raw = entry.get("kind")
        if not isinstance(kind_raw, str) or not kind_raw.strip():
            return None
        items.append((entry, kind_raw.strip().lower()))
    return items


def _attached_pic_flag(item: Mapping[str, Any]) -> bool | None:
    """스트림 항목의 attached_pic 값, 키가 없거나 불리언이 아니면 None"""
    value = item.get("attached_pic")
    return value if isinstance(value, bool) else None


def _audio_codecs(items: list[tuple[Mapping[str, Any], str]]) -> tuple[str, ...] | None:
    """오디오 스트림의 코덱 목록, 코덱이 빠지거나 비어 있으면 None"""
    codecs: list[str] = []
    for item, kind in items:
        if kind != "audio":
            continue
        raw_codec = item.get("codec")
        if not isinstance(raw_codec, str) or not raw_codec.strip():
            return None
        codec = raw_codec.strip()
        if codec not in codecs:
            codecs.append(codec)
    return tuple(codecs)


def _attachment_count(items: list[tuple[Mapping[str, Any], str]]) -> int | None:
    """표지가 아닌 첨부 스트림 수, 첨부 항목의 attached_pic 키가 없으면 None"""
    count = 0
    for item, kind in items:
        if kind != "attachment":
            continue
        attached = _attached_pic_flag(item)
        if attached is None:
            return None
        if not attached:
            count += 1
    return count


def _primary_video(
    items: list[tuple[Mapping[str, Any], str]],
) -> tuple[Mapping[str, Any] | None, bool]:
    """표지가 아닌 첫 영상 스트림과 attached_pic 키 누락 여부

    - attached_pic 키가 빠진 영상이 있으면 어느 스트림이 표지인지 판단할 수 없어 (None, True)
    """
    videos = [(item, _attached_pic_flag(item)) for item, kind in items if kind == "video"]
    if any(flag is None for _item, flag in videos):
        return None, True
    for item, flag in videos:
        if flag is False:
            return item, False
    return None, False


def _interlaced_flag(primary: Mapping[str, Any] | None) -> bool | None:
    """주 영상 스트림의 field_order로 인터레이스 여부 판정

    - 요약은 ffprobe가 필드 순서를 알려 준 경우에만 field_order 키를 넣으므로, 키가 없으면 예전 캐시 행이거나
      ffprobe가 값을 빼놓은 것이라 판단할 수 없어 None으로 둠
    - 주 영상이 없으면 인터레이스가 아님
    """
    if primary is None:
        return False
    if "field_order" not in primary:
        return None
    raw = primary["field_order"]
    if not isinstance(raw, str):
        return None
    order = raw.strip().lower()
    if not order:
        return None
    return order in INTERLACED_FIELD_ORDERS


def _vr_types(primary: Mapping[str, Any] | None) -> tuple[str, ...] | None:
    """주 영상 스트림의 VR 부가 정보 종류 목록, 형식이 틀리면 None"""
    if primary is None:
        return ()
    raw = primary.get("side_data_types", [])
    if not isinstance(raw, list):
        return None
    types: list[str] = []
    for value in raw:
        if isinstance(value, str) and value in VR_SIDE_DATA_TYPES and value not in types:
            types.append(value)
    return tuple(types)


@lru_cache(maxsize=STREAM_SUMMARY_CACHE_SIZE)
def parse_stream_summary_props(stream_summary: str) -> StreamSummaryProps | None:
    """저장된 stream_summary JSON에서 표시용 속성을 한 번에 계산해 요약 문자열별로 캐시

    - 캐시된 프로빙은 하지 않고 저장된 요약만 읽어 예전 행에서 키가 빠지면 그 항목만 빈칸으로 둠
    """
    items = _validated_stream_items(stream_summary)
    if items is None:
        return None
    videos = [(item, _attached_pic_flag(item)) for item, kind in items if kind == "video"]
    has_cover: bool | None = (
        None
        if any(flag is None for _item, flag in videos)
        else any(flag is True for _item, flag in videos)
    )
    primary, video_flag_missing = _primary_video(items)
    return StreamSummaryProps(
        audio_codecs=_audio_codecs(items),
        audio_track_count=sum(1 for _item, kind in items if kind == "audio"),
        subtitle_count=sum(1 for _item, kind in items if kind == "subtitle"),
        attachment_count=_attachment_count(items),
        has_cover=has_cover,
        is_interlaced=None if video_flag_missing else _interlaced_flag(primary),
        vr_types=None if video_flag_missing else _vr_types(primary),
    )


def _extract_probe_keywords(tags: Mapping[str, str]) -> str:
    for target in ("keywords", "wm/category"):
        for key, value in tags.items():
            if key.lower() == target:
                parts = [part.strip() for part in value.split(";") if part.strip()]
                return ";".join(parts)
    return ""


def build_video_props(
    filename: str,
    filesize_bytes: int,
    probe: dict[str, Any],
) -> VideoProps:
    """ffprobe JSON 결과와 파일 크기로 VideoProps 객체 생성

    앨범 커버 스트림 제외, 컨테이너 비트레이트 역산 및 회전 보정 수행
    """
    streams: list[dict[str, Any]] = probe.get("streams", [])
    fmt: dict[str, Any] = probe.get("format", {})

    vid_stream = select_video_stream(streams)

    aud_values: list[int | None] = [
        parse_audio_stream_bps(s) for s in streams if s.get("codec_type") == "audio"
    ]
    audio_known: bool = all(value is not None for value in aud_values)
    aud_bps: int = sum(value for value in aud_values if value is not None)
    aud_kbps: int = round(aud_bps / BITS_PER_KBIT)

    vid_size_mb: float = filesize_bytes / BYTES_PER_MB

    duration: float = video_duration_sec(vid_stream, fmt)

    vid_bps: int = parse_stream_bps(vid_stream) or 0
    if vid_bps <= 0:
        fmt_bps = safe_int(safe_dict(fmt, "bit_rate", None), 0)
        vid_bps = estimate_video_bps(fmt_bps, aud_bps, audio_known=audio_known)

    if vid_bps <= 0 and duration > 0:
        total_bps = int((filesize_bytes * BITS_PER_BYTE) / duration)
        vid_bps = estimate_video_bps(total_bps, aud_bps, audio_known=audio_known)

    vid_kbps: int = max(round(vid_bps / BITS_PER_KBIT), MIN_VIDEO_KBPS)

    raw_w: int = safe_int(safe_dict(vid_stream, "width", 0), 0)
    raw_h: int = safe_int(safe_dict(vid_stream, "height", 0), 0)
    rotate_type, rotate_source = extract_rotate_info(vid_stream)

    if abs(rotate_type) % HALF_CIRCLE_DEG != 0 and raw_w > 0 and raw_h > 0:
        width, height = raw_h, raw_w
    else:
        width, height = max(raw_w, MIN_DIMENSION_PX), max(raw_h, MIN_DIMENSION_PX)

    fps_str = (
        safe_dict(vid_stream, "avg_frame_rate", None)
        if safe_dict(vid_stream, "avg_frame_rate", "0/0") not in ("0/0", "0", None)
        else safe_dict(vid_stream, "r_frame_rate", DEFAULT_FPS_RATIO)
    )
    fps: float = parse_fps(fps_str)
    codec: str = str(safe_dict(vid_stream, "codec_name", "unknown"))

    fmt_tags = format_tags(fmt)
    return VideoProps(
        filename=filename,
        width=width,
        height=height,
        rotate_type=rotate_type,
        fps=fps,
        vid_kbps=vid_kbps,
        aud_kbps=aud_kbps,
        vid_size_MB=vid_size_mb,
        duration=duration,
        codec=codec,
        keyframe_interval=None,
        rotate_source=rotate_source,
        is_hdr=is_hdr_stream(vid_stream),
        is_10bit=is_10bit_stream(vid_stream),
        has_encode_tag=parse_encode_tag(fmt_tags) is not None,
        encode_keywords=_extract_probe_keywords(fmt_tags),
        fingerprint_lookup_size=filesize_bytes,
        stream_summary=summarize_streams_from_probe(probe),
    )

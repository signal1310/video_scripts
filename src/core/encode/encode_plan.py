"""영상 한 개의 인코딩 계획 데이터와 컨테이너, 스트림 처리 규칙을 정의하는 모듈

- 판정 결과와 스트림 목록, 설정 사본을 받아 FFmpeg 인자를 만들 수 있는 불변 계획을 산출
- 디코딩 기본 구성은 실측 확정값(HEVC와 AV1은 하드웨어, 나머지는 CPU, docs/policy/calibration.md 상수 실측 근거 요약)
"""

from dataclasses import dataclass, replace
from enum import Enum

from src.core.color_tags import RESET_COLOR_TAGS_FILTER, has_rejected_color_tags
from src.core.config import CONTAINER_POLICY_MP4
from src.core.encode.stream_layout import (
    BITMAP_SUBTITLE_CODECS,
    KIND_ATTACHMENT,
    KIND_AUDIO,
    KIND_DATA,
    KIND_SUBTITLE,
    KIND_VIDEO,
    TEXT_SUBTITLE_CODECS,
    StreamLayout,
)
from src.core.encode_tag import DEFAULT_ENCODE_TAG_NAME, ENCODE_TAG_MODE_VISIBLE
from src.core.encoder_specs import (
    FAMILY_H264,
    get_encoder_spec,
    keep_container_block_reason,
    keeps_ten_bit_output,
)

CONTAINER_MP4: str = "mp4"
CONTAINER_MKV: str = "mkv"
CONTAINER_MOV: str = "mov"
MP4_AUDIO_CODECS: frozenset[str] = frozenset({"aac", "mp3", "ac3", "eac3", "alac", "mp2"})
WMA_AUDIO_CODECS: frozenset[str] = frozenset({"wmav1", "wmav2", "wmapro", "wmavoice"})
DEFAULT_PIXEL_FORMAT: str = "yuv420p"
# - 10비트 SDR 유지 경로의 출력 픽셀 형식. NVENC는 p010le, CPU는 yuv420p10le만 받음
NVENC_TEN_BIT_PIXEL_FORMAT: str = "p010le"
CPU_TEN_BIT_PIXEL_FORMAT: str = "yuv420p10le"
# - 10비트 SDR 원본에 H.264를 고른 경우의 8비트 유지 사유(재생기와 VR 기기 호환성)
TEN_BIT_H264_DOWNGRADE_REASON: str = "재생 호환성을 위해 H.264는 8비트로 저장합니다."
MOV_TEXT_REASON: str = "텍스트 자막 서식 손실"

ACTION_ENCODE: str = "encode"
ACTION_COPY: str = "copy"
ACTION_TRANSCODE_AAC: str = "transcode:aac"
ACTION_TRANSCODE_MOV_TEXT: str = "transcode:mov_text"
ACTION_DROP: str = "drop"


class DecodeMode(Enum):
    """디코딩 구성. 기본값은 HEVC와 AV1을 하드웨어로 디코딩하고 나머지는 CPU로 디코딩(실측)"""

    AUTO = "auto"
    CPU_ONLY = "cpu_only"


@dataclass(frozen=True, slots=True)
class StreamAction:
    """입력 스트림 한 개의 출력 처리 방식과 사유(드롭 또는 변환일 때 기록)"""

    index: int
    kind: str
    action: str
    reason: str = ""
    attached_pic: bool = False


@dataclass(frozen=True, slots=True)
class ColorInfo:
    """출력에 명시 전달할 색 정보(빈 문자열은 전달하지 않음)"""

    primaries: str = ""
    transfer: str = ""
    space: str = ""
    range: str = ""


@dataclass(frozen=True, slots=True)
class EncodePlan:
    """영상 한 개를 인코딩하기 위해 확정된 값. FFmpeg 인자 생성의 입력"""

    source_path: str
    part_path: str
    output_path: str
    container: str
    encoder: str
    quality: float
    source_codec: str
    fps: float
    decode_mode: DecodeMode
    streams: tuple[StreamAction, ...]
    tag_value: str
    color: ColorInfo
    is_vr: bool = False
    output_size: tuple[int, int] | None = None
    scale_filter: str | None = None
    crop_filter: str | None = None
    maxrate_kbps: int | None = None
    pixel_format: str = DEFAULT_PIXEL_FORMAT
    profile: str | None = None
    downgrade_reason: str = ""
    tag_mode: str = ENCODE_TAG_MODE_VISIBLE
    tag_name: str = DEFAULT_ENCODE_TAG_NAME
    tag_keywords: tuple[str, ...] = ()

    @property
    def gop_frames(self) -> int:
        """키프레임 간격 1초에 대응하는 프레임 수(round(fps), 최소 1)"""
        return max(1, round(self.fps))

    @property
    def video_filters(self) -> tuple[str, ...]:
        """crop 좌표가 원본 기준이므로 scale보다 먼저 적용

        - 원본 색 태그를 필터가 거부하는 값이면 맨 앞에서 재설정해 scale과 픽셀 형식 변환이 실패하지 않게 함
        """
        reset = (
            RESET_COLOR_TAGS_FILTER
            if has_rejected_color_tags(self.color.primaries, self.color.transfer)
            else ""
        )
        return tuple(expr for expr in (reset, self.crop_filter, self.scale_filter) if expr)


def resolve_pixel_format(encoder: str, layout: StreamLayout, ten_bit_output: bool = False) -> str:
    """출력 픽셀 형식을 고른다(10비트 SDR 유지, 8비트 SDR 원본의 10비트 출력)

    - 10비트 SDR 원본을 HEVC나 AV1로 인코딩하면 10비트 유지(NVENC는 p010le, CPU는 yuv420p10le)
    - ten_bit_output이 켜져 있으면 8비트 SDR 원본도 같은 계열에서 10비트로 올려 저장
    """
    spec = get_encoder_spec(encoder)
    if spec is None or not keeps_ten_bit_output(
        spec.family, layout.is_10bit or ten_bit_output, layout.is_hdr
    ):
        return DEFAULT_PIXEL_FORMAT
    return NVENC_TEN_BIT_PIXEL_FORMAT if spec.is_nvenc else CPU_TEN_BIT_PIXEL_FORMAT


def ten_bit_downgrade_reason(family: str, is_10bit: bool, is_hdr: bool) -> str:
    """10비트 SDR 원본을 8비트로 저장하게 되는 사유. 해당하지 않으면 빈 문자열

    - HEVC와 AV1은 10비트를 유지하므로 사유가 없고, H.264를 고른 경우에만 호환성 사유를 남김
    """
    if family != FAMILY_H264 or not is_10bit or is_hdr:
        return ""
    return TEN_BIT_H264_DOWNGRADE_REASON


def resolve_profile(encoder: str, pixel_format: str) -> str | None:
    """출력 픽셀 형식에 맞는 인코더 프로필. 10비트 유지 경로는 인코더 정의의 10비트 프로필"""
    spec = get_encoder_spec(encoder)
    if spec is None:
        return None
    if pixel_format in (NVENC_TEN_BIT_PIXEL_FORMAT, CPU_TEN_BIT_PIXEL_FORMAT):
        return spec.ten_bit_profile
    return spec.profile


def choose_container(source_ext: str, layout: StreamLayout, container_policy: str, family: str) -> str:
    """컨테이너 규칙으로 출력 형식을 고른다

    - 비트맵 자막이 있으면 MKV(MP4에 저장할 수 없음)
    - 항상 MP4 정책이면 MP4
    - 원본 형식 유지 정책이면 원본 확장자가 코덱 계열을 표준으로 담고 태그를 기록할 수 있을 때만 원본을 유지하고, 그 밖은 MP4
    """
    if any(s.kind == KIND_SUBTITLE and s.codec_name in BITMAP_SUBTITLE_CODECS for s in layout.streams):
        return CONTAINER_MKV
    if container_policy == CONTAINER_POLICY_MP4:
        return CONTAINER_MP4
    ext = source_ext.lower().lstrip(".")
    return ext if keep_container_block_reason(ext, family) is None else CONTAINER_MP4


def _is_audio_compatible(codec: str, container: str) -> bool:
    if container == CONTAINER_MKV:
        return codec not in WMA_AUDIO_CODECS
    return codec in MP4_AUDIO_CODECS


def plan_stream_actions(layout: StreamLayout, container: str) -> tuple[StreamAction, ...]:
    """스트림마다 인코딩, 복사, 변환, 제외를 정한다(스트림 처리 규칙 기준)

    - 주 영상만 인코딩하고, 추가 영상 스트림은 제외. 커버(첨부 이미지)는 복사
    - MKV 전용 첨부 파일과 비트맵 자막은 MP4 출력에서 제외(사유 기록)
    """
    primary = layout.primary_video
    actions: list[StreamAction] = []
    for stream in layout.streams:
        if stream.kind == KIND_VIDEO:
            if stream.is_attached_pic:
                actions.append(StreamAction(stream.index, KIND_VIDEO, ACTION_COPY, attached_pic=True))
            elif primary is not None and stream.index == primary.index:
                actions.append(StreamAction(stream.index, KIND_VIDEO, ACTION_ENCODE))
            else:
                actions.append(StreamAction(stream.index, KIND_VIDEO, ACTION_DROP, "추가 영상 스트림 제외"))
        elif stream.kind == KIND_AUDIO:
            if _is_audio_compatible(stream.codec_name, container):
                actions.append(StreamAction(stream.index, KIND_AUDIO, ACTION_COPY))
            else:
                actions.append(
                    StreamAction(stream.index, KIND_AUDIO, ACTION_TRANSCODE_AAC, f"{stream.codec_name} 비호환, AAC 변환")
                )
        elif stream.kind == KIND_SUBTITLE:
            if stream.codec_name in BITMAP_SUBTITLE_CODECS:
                actions.append(StreamAction(stream.index, KIND_SUBTITLE, ACTION_COPY))
            elif stream.codec_name in TEXT_SUBTITLE_CODECS and container != CONTAINER_MKV:
                actions.append(StreamAction(stream.index, KIND_SUBTITLE, ACTION_TRANSCODE_MOV_TEXT, MOV_TEXT_REASON))
            else:
                actions.append(StreamAction(stream.index, KIND_SUBTITLE, ACTION_COPY))
        elif stream.kind == KIND_ATTACHMENT:
            if container == CONTAINER_MKV:
                actions.append(StreamAction(stream.index, KIND_ATTACHMENT, ACTION_COPY))
            else:
                actions.append(StreamAction(stream.index, KIND_ATTACHMENT, ACTION_DROP, "MP4는 첨부 파일을 저장하지 않음"))
        elif stream.kind == KIND_DATA:
            actions.append(StreamAction(stream.index, KIND_DATA, ACTION_DROP, "데이터 스트림 제외"))
    return tuple(actions)


def retarget_encoder(
    plan: EncodePlan, encoder: str, layout: StreamLayout, ten_bit_output: bool = False
) -> EncodePlan:
    """같은 계획을 다른 인코더로 옮길 때 인코더 종속 값(픽셀 형식, 프로필, 비트 깊이 사유)을 다시 계산

    - 측정 스크립트가 계획을 복제해 인코더만 바꾸면 기준 인코더의 픽셀 형식과 프로필이 남음
    - 지원하지 않는 인코더는 거부해 계획이 조용히 다른 형식으로 인코딩되지 않게 함
    """
    spec = get_encoder_spec(encoder)
    if spec is None or not spec.available:
        raise ValueError(f"사용할 수 없는 인코더입니다: {encoder}")
    pixel_format = resolve_pixel_format(encoder, layout, ten_bit_output)
    return replace(
        plan,
        encoder=encoder,
        pixel_format=pixel_format,
        profile=resolve_profile(encoder, pixel_format),
        downgrade_reason=ten_bit_downgrade_reason(spec.family, layout.is_10bit, layout.is_hdr),
    )


def build_encode_plan(
    *,
    source_path: str,
    part_path: str,
    output_path: str,
    source_ext: str,
    encoder: str,
    quality: float,
    fps: float,
    layout: StreamLayout,
    container_policy: str,
    tag_value: str,
    output_size: tuple[int, int] | None = None,
    scale_filter: str | None = None,
    crop_filter: str | None = None,
    maxrate_kbps: int | None = None,
    tag_mode: str = ENCODE_TAG_MODE_VISIBLE,
    tag_name: str = DEFAULT_ENCODE_TAG_NAME,
    tag_keywords: tuple[str, ...] = (),
    ten_bit_output: bool = False,
) -> EncodePlan:
    """판정과 스트림 목록으로 인코딩 계획을 만든다. 주 영상이 없거나 인코더가 사용 불가면 ValueError"""
    spec = get_encoder_spec(encoder)
    if spec is None or not spec.available:
        raise ValueError(f"사용할 수 없는 인코더입니다: {encoder}")
    primary = layout.primary_video
    if primary is None:
        raise ValueError("주 영상 스트림이 없어 인코딩 계획을 만들 수 없습니다")
    container = choose_container(source_ext, layout, container_policy, spec.family)
    pixel_format = resolve_pixel_format(encoder, layout, ten_bit_output)
    color = ColorInfo(
        primaries=primary.color_primaries,
        transfer=primary.color_transfer,
        space=primary.color_space,
        range=primary.color_range,
    )
    return EncodePlan(
        source_path=source_path,
        part_path=part_path,
        output_path=output_path,
        container=container,
        encoder=encoder,
        quality=quality,
        source_codec=primary.codec_name,
        fps=fps,
        decode_mode=DecodeMode.AUTO,
        streams=plan_stream_actions(layout, container),
        tag_value=tag_value,
        color=color,
        is_vr=layout.is_vr,
        output_size=output_size,
        scale_filter=scale_filter,
        crop_filter=crop_filter,
        maxrate_kbps=maxrate_kbps,
        pixel_format=pixel_format,
        profile=resolve_profile(encoder, pixel_format),
        downgrade_reason=ten_bit_downgrade_reason(spec.family, layout.is_10bit, layout.is_hdr),
        tag_mode=tag_mode,
        tag_name=tag_name,
        tag_keywords=tag_keywords,
    )

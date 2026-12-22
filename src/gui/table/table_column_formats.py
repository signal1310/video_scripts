"""테이블 셀 표시 문자열, 글자색, 배지 매핑, 크기 단위 설명을 만드는 순수 포맷 모듈

- 열 스키마(`table_columns.py`)가 이 모듈의 함수와 표를 가져가 씀
"""

import os
from collections.abc import Callable
from datetime import datetime

from src.core.config import ClassifierConfig
from src.core.encode.encode_batch_book import (
    STATUS_DISCARDED,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_REPLACE_PENDING,
    STATUS_RUNNING,
    STATUS_RUNNING_PAUSED,
    STATUS_SKIPPED,
)
from src.core.encode.encode_gate import DONE_SURGE_BADGE
from src.core.encode.encode_previous_discard import PREVIOUS_DISCARD_LABEL
from src.core.formatting import (
    format_duration_hms,
    format_float_precision,
    format_keyframe_interval,
)
from src.core.messages import LABEL_EMPTY_CELL, LABEL_FULL_FRAME_CELL
from src.core.models import QualityZone, VideoEvaluation
from src.core.probe_parser import StreamSummaryProps, parse_stream_summary_props
from src.core.quality_target import format_cq_value
from src.core.resolution_tiers import RESOLUTION_TIERS
from src.core.smart_action import (
    ActionBadgeTone,
    DownscaleReason,
    SmartAction,
)
from src.gui.styles.palettes import ThemePalette

HALF_TURN_DEG: int = 180
SAVED_PER_MIN_DECIMALS: int = 1
BOOL_LABEL_YES: str = "예"
BOOL_LABEL_NO: str = "아니오"
BOOL_FILTER_LABELS: tuple[str, str] = (BOOL_LABEL_YES, BOOL_LABEL_NO)
AUDIO_SHARE_DECIMALS: int = 1
AUDIO_TRACK_MUTED_COUNT: int = 1
SUBTITLE_MUTED_COUNT: int = 0
ATTACHMENT_MUTED_COUNT: int = 0
OUTPUT_RES_CONTINUOUS_LABEL: str = "연속 배율"
OUTPUT_RES_FILTER_LABELS: tuple[str, ...] = (
    LABEL_FULL_FRAME_CELL,
    *(tier.display for tier in RESOLUTION_TIERS),
    OUTPUT_RES_CONTINUOUS_LABEL,
)
# - 출력 해상도와 활성 화면 정렬의 묶음 순위: 미측정 빈칸, 크기 표시, 원본 그대로(전체)
SORT_RANK_UNMEASURED: int = 0
SORT_RANK_SIZED: int = 1
SORT_RANK_FULL_FRAME: int = 2

BADGE_BY_ZONE: dict[QualityZone, Callable[[ThemePalette], tuple[str, str, str]]] = {
    QualityZone.OVER: lambda p: p.badge_over,
    QualityZone.OPTIMAL: lambda p: p.badge_optimal,
    QualityZone.LOW: lambda p: p.badge_low,
}
BADGE_BY_ACTION_TONE: dict[
    ActionBadgeTone, Callable[[ThemePalette], tuple[str, str, str]]
] = {
    ActionBadgeTone.STD_ENCODE: lambda p: p.badge_std_encode,
    ActionBadgeTone.LOW_KF_ENCODE: lambda p: p.badge_low_kf_encode,
    ActionBadgeTone.PASS: lambda p: p.badge_pass,
}
BADGE_BY_REASON: dict[str, Callable[[ThemePalette], tuple[str, str, str]]] = {
    SmartAction.ENCODE_OVER.reason_label: lambda p: p.badge_over,
    SmartAction.ENCODE_OPT_KF.reason_label: lambda p: p.badge_exceeded,
    SmartAction.ENCODE_CODEC_UPGRADE.reason_label: lambda p: p.badge_std_encode,
    SmartAction.ENCODE_COMPAT.reason_label: lambda p: p.badge_pending,
    SmartAction.PASS_OPTIMAL.reason_label: lambda p: p.badge_optimal,
    SmartAction.PASS_LOW.reason_label: lambda p: p.badge_low,
    SmartAction.PASS_LOW_SAVED.reason_label: lambda p: p.badge_pass,
    SmartAction.PASS_LOW_PER_MIN.reason_label: lambda p: p.badge_pass,
    SmartAction.PASS_CODEC_SAVED.reason_label: lambda p: p.badge_pass,
    SmartAction.PASS_EXCEPTION.reason_label: lambda p: p.badge_exception,
    SmartAction.PASS_ALREADY_ENCODED.reason_label: lambda p: p.badge_pass,
    DownscaleReason.MAX_RESOLUTION.value: lambda p: p.badge_std_encode,
    DownscaleReason.FRAME_ANALYSIS.value: lambda p: p.badge_std_encode,
    DownscaleReason.BITRATE_FIT.value: lambda p: p.badge_std_encode,
    DownscaleReason.MANUAL.value: lambda p: p.badge_std_encode,
}
KEYFRAME_EXCEEDED_ICON: str = "alert-triangle"
_ENCODE_DONE_ICON: str = "check"
NANOSECONDS_PER_SECOND: int = 1_000_000_000
MODIFIED_DATE_LOCAL_FORMAT: str = "%Y-%m-%d %H:%M"


def action_badge(
    ev: VideoEvaluation, p: ThemePalette
) -> tuple[str, str, str] | None:
    """권장 처리 배지. 원본 보존 행은 배지 없이 흐린 일반 글자로 표시"""
    if ev.action_badge_tone is ActionBadgeTone.PASS:
        return None
    return BADGE_BY_ACTION_TONE[ev.action_badge_tone](p)


def action_foreground(ev: VideoEvaluation, p: ThemePalette) -> str | None:
    """권장 처리 글자색. 배지가 없는 원본 보존 행만 흐린 색을 씀"""
    return p.text_muted if ev.action_badge_tone is ActionBadgeTone.PASS else None


def reason_foreground(ev: VideoEvaluation, p: ThemePalette) -> str:
    """판정 사유 글자색. 사유 배지의 글자색을 그대로 씀"""
    return BADGE_BY_REASON.get(ev.reason_label, lambda pal: pal.badge_pass)(p)[1]


def format_rotate_text(ev: VideoEvaluation) -> str:
    """회전 값의 표시 문자열"""
    return f"{ev.video.rotate_type}°"


def rotate_icon_name(ev: VideoEvaluation) -> str | None:
    """회전 표시 아이콘 이름, 회전이 없으면 None"""
    deg = ev.video.rotate_type
    if deg == 0:
        return None
    if deg == HALF_TURN_DEG:
        return "rotate-180"
    return "rotate-ccw" if deg < 0 else "rotate-cw"


def fg_rotate(ev: VideoEvaluation, p: ThemePalette) -> str | None:
    """회전 표시 글자색, 기본 색이면 None"""
    return p.fg_cell_muted if ev.video.rotate_type == 0 else None


def keyframe_filter_value(ev: VideoEvaluation) -> float | None:
    """키프레임 간격 필터 값, 측정값이 없으면 None"""
    kf = ev.video.keyframe_interval
    return None if kf is None or kf < 0 else float(kf)


def format_keyframe_display(ev: VideoEvaluation, cfg: ClassifierConfig) -> str:
    """키프레임 간격 표시 문자열"""
    return format_keyframe_interval(ev.video.keyframe_interval, cfg.display)


def keyframe_icon_name(ev: VideoEvaluation) -> str | None:
    """키프레임 간격 초과 표시 아이콘 이름, 초과가 아니면 None"""
    return KEYFRAME_EXCEEDED_ICON if ev.is_keyframe_exceeded else None


SIZE_UNIT_DESCRIPTIONS: dict[str, str] = {
    "mb": "MB",
    "gb": "GB",
    "auto": "자동 스케일(KB/MB/GB/TB)",
}


def size_unit_desc(size_unit: str) -> str:
    """용량 단위 설명 문구"""
    return SIZE_UNIT_DESCRIPTIONS.get(size_unit, "MB")


def format_duration(seconds: float) -> str:
    """초 단위 재생 시간을 'MM:SS' 또는 'HH:MM:SS' 형식으로 변환"""
    return format_duration_hms(seconds)


def format_modified_date_text(mtime_ns: int | None) -> str:
    """파일 수정 시각(ns)을 로컬 시간 'YYYY-MM-DD HH:MM' 문자열로 바꾸고, 값이 없으면 빈칸"""
    if mtime_ns is None:
        return ""
    local = datetime.fromtimestamp(mtime_ns // NANOSECONDS_PER_SECOND)
    return local.strftime(MODIFIED_DATE_LOCAL_FORMAT)


def format_modified_date_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """수정 날짜 열 표시 문자열"""
    return format_modified_date_text(ev.video.mtime_ns)


def modified_date_filter_value(ev: VideoEvaluation) -> str:
    """수정 날짜 열 필터 값(표시 문자열과 같은 로컬 시각, 없으면 빈 문자열)"""
    return format_modified_date_text(ev.video.mtime_ns)


def modified_date_sort_value(ev: VideoEvaluation) -> int | None:
    """수정 날짜 열 정렬 값(수정 시각 ns, 없으면 빈칸 정렬 값 None)"""
    return ev.video.mtime_ns


def output_res_filter_value(ev: VideoEvaluation) -> str:
    """출력 해상도 필터 값

    - 연속 배율 축소는 규격명이 실제 크기와 달라 `연속 배율`로 묶음
    - 크기가 바뀌지 않는 영상은 셀과 같은 `전체` 한 값으로 묶음
    """
    if not ev.is_downscaled or ev.target_tier is None:
        return LABEL_FULL_FRAME_CELL
    if ev.downscale_continuous:
        return OUTPUT_RES_CONTINUOUS_LABEL
    return ev.target_tier.display


def output_res_sort_value(ev: VideoEvaluation) -> tuple[int, int]:
    """출력 해상도 정렬 값 (묶음 순위, 면적)

    - 축소하면 출력 화소 수, 여백만 잘라내면 활성 화면 화소 수로 크기 묶음에 둠
    - 원본 그대로면 원본 프레임 면적으로 `전체` 묶음에 모아 크기 값 뒤에 놓음
    """
    if ev.is_downscaled:
        return (SORT_RANK_SIZED, (ev.target_width or 0) * (ev.target_height or 0))
    frame = ev.active_frame
    if frame is not None:
        return (SORT_RANK_SIZED, frame.width * frame.height)
    return (SORT_RANK_FULL_FRAME, ev.video.width * ev.video.height)


def is_full_frame_output_res(ev: VideoEvaluation) -> bool:
    """자르지도 줄이지도 않아 원본 프레임을 그대로 쓰는 행인지(출력 해상도 셀 `전체`)"""
    return not ev.is_downscaled and ev.active_frame is None


def format_output_res_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """출력 해상도 표시 문자열. 크기가 바뀌면 실제 최종 픽셀, 그대로면 `전체`"""
    if ev.is_downscaled:
        return f"{ev.target_width}x{ev.target_height}"
    frame = ev.active_frame
    if frame is not None:
        return f"{frame.width}x{frame.height}"
    return LABEL_FULL_FRAME_CELL


def format_quality_value_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """품질값 표시 문자열. 계획 값이 없으면 `-`"""
    cq = ev.planned_cq
    return LABEL_EMPTY_CELL if cq is None else format_cq_value(cq)


def format_yes_no(value: bool) -> str:
    """불리언 값을 예, 아니오 표시 문자열로 변환"""
    return BOOL_LABEL_YES if value else BOOL_LABEL_NO


def audio_bitrate_kbps(ev: VideoEvaluation) -> float | None:
    """오디오 비트레이트(kbps), 값이 없으면 None"""
    aud = ev.video.aud_kbps
    return float(aud) if aud > 0 else None


def audio_share_percent(ev: VideoEvaluation) -> float | None:
    """비디오와 오디오 비트레이트 합에서 오디오가 차지하는 비율(%), 값을 계산할 수 없으면 None"""
    aud = ev.video.aud_kbps
    vid = ev.video.vid_kbps
    if aud <= 0 or vid <= 0:
        return None
    return aud * 100.0 / (aud + vid)


def format_audio_bitrate_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """오디오 비트레이트 표시 문자열, 값이 없으면 빈칸"""
    kbps = audio_bitrate_kbps(ev)
    return "" if kbps is None else f"{kbps:.0f}"


def format_audio_share_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """오디오 비율 표시 문자열, 값이 없으면 빈칸"""
    share = audio_share_percent(ev)
    return "" if share is None else format_float_precision(share, AUDIO_SHARE_DECIMALS)


def encode_keywords_text(ev: VideoEvaluation) -> str:
    """인코딩 태그 키워드 표시 문자열, 없으면 빈칸"""
    return ev.video.encode_keywords.strip()


def encode_tag_sort_key(ev: VideoEvaluation) -> str | None:
    """인코딩 태그 정렬 값. 셀에 보이는 키워드 문자열(대소문자 무시), 키워드가 없으면 빈칸(None)"""
    text = encode_keywords_text(ev)
    return text.casefold() if text else None


def stream_summary_props(ev: VideoEvaluation) -> StreamSummaryProps | None:
    """저장된 stream_summary에서 표시용 속성을 읽음. 요약 문자열별로 캐시된 공용 도우미를 씀"""
    return parse_stream_summary_props(ev.video.stream_summary)


def audio_codec_text(ev: VideoEvaluation) -> str:
    """오디오 코덱 표시 문자열, 오디오가 없거나 정보가 없으면 빈칸"""
    props = stream_summary_props(ev)
    return "" if props is None else props.audio_codec_text


def audio_codec_sort_key(ev: VideoEvaluation) -> str | None:
    """오디오 코덱 정렬 값, 빈칸은 맨 뒤로 가도록 None"""
    text = audio_codec_text(ev)
    return text.casefold() if text else None


def _count_value(ev: VideoEvaluation, getter: Callable[[StreamSummaryProps], int | None]) -> float | None:
    props = stream_summary_props(ev)
    if props is None:
        return None
    value = getter(props)
    return None if value is None else float(value)


def _format_count_display(ev: VideoEvaluation, getter: Callable[[StreamSummaryProps], int | None]) -> str:
    value = _count_value(ev, getter)
    return "" if value is None else f"{int(value)}"


def audio_track_count(ev: VideoEvaluation) -> float | None:
    """오디오 트랙 수 필터 값, 요약을 읽을 수 없으면 None"""
    return _count_value(ev, lambda props: props.audio_track_count)


def format_audio_track_count_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """오디오 트랙 수 표시 문자열, 요약을 읽을 수 없으면 빈칸"""
    return _format_count_display(ev, lambda props: props.audio_track_count)


def subtitle_count(ev: VideoEvaluation) -> float | None:
    """자막 수 필터 값, 요약을 읽을 수 없으면 None"""
    return _count_value(ev, lambda props: props.subtitle_count)


def format_subtitle_count_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """자막 수 표시 문자열, 요약을 읽을 수 없으면 빈칸"""
    return _format_count_display(ev, lambda props: props.subtitle_count)


def attachment_count(ev: VideoEvaluation) -> float | None:
    """첨부 수 필터 값, 요약을 읽을 수 없거나 첨부 정보가 없으면 None"""
    return _count_value(ev, lambda props: props.attachment_count)


def format_attachment_count_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """첨부 수 표시 문자열, 요약을 읽을 수 없거나 첨부 정보가 없으면 빈칸"""
    return _format_count_display(ev, lambda props: props.attachment_count)


def _fg_count_muted(
    ev: VideoEvaluation,
    getter: Callable[[StreamSummaryProps], int | None],
    muted_count: int,
    p: ThemePalette,
) -> str | None:
    props = stream_summary_props(ev)
    if props is None:
        return None
    return p.fg_cell_muted if getter(props) == muted_count else None


def fg_audio_track_count(ev: VideoEvaluation, p: ThemePalette) -> str | None:
    """오디오 트랙 수 글자색. 트랙이 하나뿐이면 흐린 색"""
    return _fg_count_muted(ev, lambda props: props.audio_track_count, AUDIO_TRACK_MUTED_COUNT, p)


def fg_subtitle_count(ev: VideoEvaluation, p: ThemePalette) -> str | None:
    """자막 수 글자색. 자막이 없으면 흐린 색"""
    return _fg_count_muted(ev, lambda props: props.subtitle_count, SUBTITLE_MUTED_COUNT, p)


def fg_attachment_count(ev: VideoEvaluation, p: ThemePalette) -> str | None:
    """첨부 수 글자색. 첨부가 없으면 흐린 색"""
    return _fg_count_muted(ev, lambda props: props.attachment_count, ATTACHMENT_MUTED_COUNT, p)


def _bool_display(ev: VideoEvaluation, getter: Callable[[StreamSummaryProps], bool | None]) -> str:
    props = stream_summary_props(ev)
    if props is None:
        return ""
    value = getter(props)
    return "" if value is None else format_yes_no(value)


def _bool_filter_value(ev: VideoEvaluation, getter: Callable[[StreamSummaryProps], bool | None]) -> str | None:
    text = _bool_display(ev, getter)
    return text if text else None


def _bool_sort_key(ev: VideoEvaluation, getter: Callable[[StreamSummaryProps], bool | None]) -> int | None:
    props = stream_summary_props(ev)
    if props is None:
        return None
    return 1 if getter(props) else None


def cover_image_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """표지 이미지 표시 문자열, 정보가 없으면 빈칸"""
    return _bool_display(ev, lambda props: props.has_cover)


def cover_image_filter_value(ev: VideoEvaluation) -> str | None:
    """표지 이미지 필터 값, 정보가 없으면 None"""
    return _bool_filter_value(ev, lambda props: props.has_cover)


def cover_image_sort_key(ev: VideoEvaluation) -> int | None:
    """표지 이미지 정렬 값. 예만 값이 있고 아니오와 미확인은 빈칸으로 맨 뒤"""
    return _bool_sort_key(ev, lambda props: props.has_cover)


def interlaced_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """인터레이스 표시 문자열, 정보가 없으면 빈칸"""
    return _bool_display(ev, lambda props: props.is_interlaced)


def interlaced_filter_value(ev: VideoEvaluation) -> str | None:
    """인터레이스 필터 값, 정보가 없으면 None"""
    return _bool_filter_value(ev, lambda props: props.is_interlaced)


def interlaced_sort_key(ev: VideoEvaluation) -> int | None:
    """인터레이스 정렬 값. 예만 값이 있고 아니오와 미확인은 빈칸으로 맨 뒤"""
    return _bool_sort_key(ev, lambda props: props.is_interlaced)


def vr_info_text(ev: VideoEvaluation) -> str:
    """VR 부가 정보 종류 표시 문자열, 없으면 빈칸"""
    props = stream_summary_props(ev)
    return "" if props is None else props.vr_types_text


def vr_info_sort_key(ev: VideoEvaluation) -> str | None:
    """VR 부가 정보 정렬 값, 빈칸은 맨 뒤로 가도록 None"""
    text = vr_info_text(ev)
    return text.casefold() if text else None


def file_extension(ev: VideoEvaluation) -> str:
    """파일 이름의 확장자(점 제외, 대문자). 확장자가 없으면 빈칸"""
    file_name = ev.video.filename.replace("\\", "/").rsplit("/", 1)[-1]
    _stem, ext = os.path.splitext(file_name)
    return ext.lstrip(".").upper()


def file_extension_sort_key(ev: VideoEvaluation) -> str | None:
    """확장자 정렬 값, 빈칸은 맨 뒤로 가도록 None"""
    text = file_extension(ev)
    return text.casefold() if text else None


def fg_output_res(ev: VideoEvaluation, p: ThemePalette) -> str | None:
    """출력 해상도 글자색. 최대 비트레이트에 가까우면 경고색, 원본 그대로면 흐린 색"""
    if ev.is_downscaled and ev.is_maxrate_near:
        return p.fg_maxrate_warn
    return p.text_muted if is_full_frame_output_res(ev) else None


def format_saved_per_min_display(ev: VideoEvaluation, _cfg: ClassifierConfig) -> str:
    """분당 절약 용량 표시 문자열"""
    val_str = format_float_precision(
        ev.preview_mb_per_min, SAVED_PER_MIN_DECIMALS, signed=True
    )
    return f"{val_str} MB/분"


_ENCODE_BADGE_BY_LABEL: dict[str, Callable[[ThemePalette], tuple[str, str, str]]] = {
    STATUS_RUNNING: lambda p: p.badge_encode_running,
    STATUS_RUNNING_PAUSED: lambda p: p.badge_pending,
    STATUS_DONE: lambda p: p.badge_pass,
    DONE_SURGE_BADGE: lambda p: p.badge_pending,
    STATUS_DISCARDED: lambda p: p.badge_low_kf_encode,
    STATUS_FAILED: lambda p: p.badge_over,
    STATUS_SKIPPED: lambda p: p.badge_pass,
    STATUS_REPLACE_PENDING: lambda p: p.badge_exception,
    PREVIOUS_DISCARD_LABEL: lambda p: p.badge_low_kf_encode,
}


def encode_state_badge(label: str | None, p: ThemePalette) -> tuple[str, str, str] | None:
    """인코딩 상태 표기의 배지 색. 대기나 배치 대상이 아니면 배지 없이 None"""
    if label is None:
        return None
    getter = _ENCODE_BADGE_BY_LABEL.get(label)
    return getter(p) if getter is not None else None


def encode_state_icon_name(label: str | None) -> str | None:
    """인코딩 상태 표기의 아이콘 이름. 완료 표기만 체크 아이콘을 씀"""
    return _ENCODE_DONE_ICON if label == STATUS_DONE else None


def encode_state_foreground(label: str | None, p: ThemePalette) -> str | None:
    """대기 표기의 보조 글자색. 배지가 있는 표기와 배치 전 대상 표기는 기본 글자색(None)"""
    return p.text_muted if label == STATUS_PENDING else None



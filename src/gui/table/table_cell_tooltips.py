"""표 셀별 영상 맞춤 툴팁 문구 모듈, 파일 이름 셀의 종합 상세 툴팁은 table_tooltips가 담당"""

from src.core.analysis.reanalysis_notice import is_reanalysis_blurred
from src.core.formatting import format_duration_hms
from src.core.messages import LABEL_UNMEASURED_DETAIL
from src.core.models import VideoEvaluation
from src.core.quality_target import format_cq_value
from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY, ENCODE_EXCLUDE_KEY
from src.core.smart_action import SmartAction
from src.gui.table.table_column_formats import (
    AUDIO_SHARE_DECIMALS,
    audio_bitrate_kbps,
    audio_share_percent,
    encode_keywords_text,
    file_extension,
    format_modified_date_text,
    stream_summary_props,
)
from src.service.encode.encode_preview import PlannedCommand, plan_approximation_note

ENCODE_DESIGNATION_REASON_TIP: str = "인코딩하도록 직접 지정한 영상입니다."
ENCODE_EXCLUDE_REASON_TIP: str = "인코딩 제외로 직접 지정한 영상입니다."

_REFERENCE_NOTE: str = " (원본 보존 행, 인코딩 가정 참고값)"
_NOT_TARGET_TIP: str = "인코딩 배치 대상이 아닙니다."
# - 재분석 블러 대상 파생 열의 잠정 수치 사유. 블러로 가린 이유를 툴팁에서 풀어 알림
BLUR_EXPLANATION_UNMEASURED: str = (
    "빠른 분석(키프레임 미측정) 기준의 잠정 수치라 흐리게 표시했습니다. 정밀 분석을 하면 확정됩니다."
)
BLUR_EXPLANATION_LEGACY: str = (
    "이전 형식 분석 결과의 잠정 수치라 흐리게 표시했습니다. 다시 분석하면 확정됩니다."
)
# - 인코딩 대상이 아니라 예정 명령이 없는 행의 인자 열 툴팁
FFMPEG_ARGS_NO_COMMAND_TIP: str = "인코딩 배치 대상이 아니므로 예정 명령이 없습니다."
_KEPT_NO_QUALITY_TIP: str = "원본을 보존하는 영상이라 계획한 품질값이 없습니다."
_REANALYSIS_NO_QUALITY_TIP: str = (
    "재분석 필요 상태라 계획한 품질값이 없습니다. 다시 분석하면 품질값이 정해집니다."
)


def _reference_note(ev: VideoEvaluation) -> str:
    """원본 보존 행의 예상 값에 붙이는 참고값 안내"""
    return "" if ev.is_encode_target else _REFERENCE_NOTE


def _blur_note(ev: VideoEvaluation) -> str:
    """재분석 블러 대상 파생 열 툴팁 끝에 붙이는 사유 줄

    - 이전 형식 행은 형식 변경을, 그 밖의 미측정 행은 빠른 분석 잠정 수치를 사유로 씀
    """
    if not is_reanalysis_blurred(ev):
        return ""
    if ev.smart_action is SmartAction.LEGACY_FORMAT:
        return f"\n{BLUR_EXPLANATION_LEGACY}"
    return f"\n{BLUR_EXPLANATION_UNMEASURED}"


def width_cell_tip(ev: VideoEvaluation) -> str:
    """너비 셀 툴팁"""
    return f"회전 보정 반영 너비 {ev.video.width} px"


def height_cell_tip(ev: VideoEvaluation) -> str:
    """높이 셀 툴팁"""
    return f"회전 보정 반영 높이 {ev.video.height} px"


def rotate_cell_tip(ev: VideoEvaluation) -> str:
    """회전 셀 툴팁, 메타데이터 출처가 있으면 함께 표시"""
    source = f" (원본: {ev.video.rotate_source})" if ev.video.rotate_source else ""
    return f"회전 {ev.video.rotate_type}°{source}"


def codec_cell_tip(ev: VideoEvaluation) -> str:
    """코덱 셀 툴팁"""
    return f"현재 코덱 {ev.video.codec}"


def fps_cell_tip(ev: VideoEvaluation) -> str:
    """FPS 셀 툴팁"""
    return f"현재 {ev.video.fps:.3f} fps"


def duration_cell_tip(ev: VideoEvaluation) -> str:
    """재생 시간 셀 툴팁"""
    return f"재생 시간 {format_duration_hms(ev.video.duration)}"


def modified_date_cell_tip(ev: VideoEvaluation) -> str:
    """수정 날짜 셀 툴팁, 마지막 수정 시각이며 촬영 날짜가 아님을 안내"""
    mtime_ns = ev.video.mtime_ns
    if mtime_ns is None:
        return "파일 수정 시각 정보가 없습니다."
    return (
        f"파일을 마지막으로 수정한 시각은 {format_modified_date_text(mtime_ns)}입니다. "
        "영상을 촬영하거나 저장한 날짜가 아닙니다."
    )


def bitrate_cell_tip(ev: VideoEvaluation) -> str:
    """비트레이트 셀 툴팁"""
    return f"현재 비트레이트 {ev.video.vid_kbps:,} kbps"


def optimal_bitrate_cell_tip(ev: VideoEvaluation) -> str:
    """최적 BR 셀 툴팁"""
    return f"해상도, FPS, 코덱 기준 최적 비트레이트 {ev.optimal_kbps:,} kbps"


def ratio_cell_tip(ev: VideoEvaluation) -> str:
    """BR 비율 셀 툴팁"""
    return f"현재 비트레이트는 최적 비트레이트의 {ev.bitrate_ratio:.3f}배"


def target_ratio_cell_tip(ev: VideoEvaluation) -> str:
    """출력 BR 비율 셀 툴팁"""
    return f"출력 코덱 기준 현재 비트레이트는 최적 비트레이트의 {ev.target_bitrate_ratio:.3f}배"


def zone_cell_tip(ev: VideoEvaluation) -> str:
    """화질 등급 셀 툴팁"""
    return f"{ev.quality_zone.value}, BR 비율 {ev.bitrate_ratio:.3f}배{_blur_note(ev)}"


def keyframe_cell_tip(ev: VideoEvaluation) -> str:
    """키프레임 간격 셀 툴팁, 허용 상한을 넘으면 그 사실을 표시"""
    interval = ev.video.keyframe_interval
    if interval is None:
        return f"키프레임 간격 {LABEL_UNMEASURED_DETAIL}"
    exceeded = " (허용 상한 초과)" if ev.is_keyframe_exceeded else ""
    return f"키프레임 간격 {interval:.3f}초{exceeded}"


def size_cell_tip(ev: VideoEvaluation) -> str:
    """현재 용량 셀 툴팁"""
    return f"현재 용량 {ev.video.vid_size_MB:.2f} MB"


def after_size_cell_tip(ev: VideoEvaluation) -> str:
    """인코딩 후 예상 용량 셀 툴팁"""
    return f"인코딩 후 예상 용량 {ev.preview_after_mb:.2f} MB{_reference_note(ev)}"


def saved_size_cell_tip(ev: VideoEvaluation) -> str:
    """인코딩 후 예상 절약 셀 툴팁"""
    return f"예상 절약 {ev.preview_delta_mb:+.2f} MB{_reference_note(ev)}{_blur_note(ev)}"


def saved_per_min_cell_tip(ev: VideoEvaluation) -> str:
    """분당 절약 셀 툴팁"""
    return f"재생 1분당 예상 절약 {ev.preview_mb_per_min:+.2f} MB{_reference_note(ev)}{_blur_note(ev)}"


def est_encode_time_cell_tip(ev: VideoEvaluation) -> str:
    """예상 시간 셀 툴팁"""
    return f"예상 인코딩 시간 약 {format_duration_hms(ev.estimated_encode_sec)}{_blur_note(ev)}"


def action_cell_tip(ev: VideoEvaluation) -> str:
    """권장 처리 셀 툴팁, 처리 종류와 적용 옵션을 함께 표시"""
    return f"{ev.action_label}, {ev.option_label}"


def quality_value_cell_tip(ev: VideoEvaluation) -> str:
    """품질값 셀 툴팁, 계획한 품질값과 실제 인코딩 값이 달라질 수 있음을 안내

    - 계획 값이 없는 사유는 원본 보존과 재분석 필요로 갈리므로 판정을 보고 문구를 고름
    - 재분석 블러 대상 행은 흐리게 보인 이유를 마지막 줄에 덧붙임
    """
    cq = ev.planned_cq
    if cq is None:
        if ev.smart_action is SmartAction.LEGACY_FORMAT:
            return f"{_REANALYSIS_NO_QUALITY_TIP}{_blur_note(ev)}"
        tip = _KEPT_NO_QUALITY_TIP
    else:
        tip = (
            f"평가가 계획한 품질값 {format_cq_value(cq)}입니다. 낮을수록 고화질입니다. "
            "품질값 정밀 결정이나 자동 조정을 켜면 실제 인코딩 값은 이 값에서 달라질 수 있습니다."
        )
    return f"{tip}{_blur_note(ev)}"


def audio_bitrate_cell_tip(ev: VideoEvaluation) -> str:
    """오디오 비트레이트 셀 툴팁, 값이 없으면 안내"""
    kbps = audio_bitrate_kbps(ev)
    if kbps is None:
        return "오디오 비트레이트 정보가 없습니다."
    return f"오디오 비트레이트는 {int(kbps):,} kbps입니다."


def audio_share_cell_tip(ev: VideoEvaluation) -> str:
    """오디오 비율 셀 툴팁, 전체 비트레이트 중 오디오 몫이며 비트레이트 비율과 다름을 안내"""
    share = audio_share_percent(ev)
    if share is None:
        return "오디오 비율을 계산할 수 없습니다. 비디오 또는 오디오 비트레이트 정보가 없습니다."
    total = ev.video.aud_kbps + ev.video.vid_kbps
    return (
        f"오디오 비율 {share:.{AUDIO_SHARE_DECIMALS}f}%입니다. "
        f"비디오 {ev.video.vid_kbps:,} kbps와 오디오 {ev.video.aud_kbps:,} kbps를 합한 "
        f"전체 {total:,} kbps 중 오디오가 차지하는 비율입니다. "
        "최적 비트레이트와 비교하는 비트레이트 비율과는 다릅니다."
    )


def ten_bit_cell_tip(ev: VideoEvaluation) -> str:
    """10비트 셀 툴팁, 영상의 색 깊이를 안내"""
    if ev.video.is_10bit:
        return "10비트 이상 색을 쓰는 영상입니다."
    return "8비트 색을 쓰는 영상입니다."


def hdr_cell_tip(ev: VideoEvaluation) -> str:
    """HDR 셀 툴팁, HDR 여부와 근거를 안내"""
    if ev.video.is_hdr:
        return "HDR 영상입니다. PQ나 HLG 전달 함수 또는 Dolby Vision 정보가 있습니다."
    return "HDR 영상이 아닙니다."


def encode_tag_cell_tip(ev: VideoEvaluation) -> str:
    """인코딩 태그 셀 툴팁, 키워드나 태그 유무를 안내"""
    keywords = encode_keywords_text(ev)
    if keywords:
        return f"인코딩 태그 키워드: {keywords}"
    if ev.video.has_encode_tag:
        return "인코딩 태그가 있지만 표시할 키워드가 없습니다."
    return "인코딩 태그가 없습니다."


ATTACHMENT_EXPLANATION: str = (
    "영상 파일 안에 함께 들어 있는 첨부 파일 수입니다. 주로 자막을 표시할 때 쓰는 글꼴 파일처럼 "
    "영상 파일에 내장된 파일을 세며, 표지 이미지는 세지 않습니다. 전자 메일의 첨부 파일과는 다릅니다."
)
_VR_TYPE_EXPLANATIONS: dict[str, str] = {
    "Spherical Mapping": "Spherical Mapping(구면 투영): 360도로 둘러보는 영상의 구면 투영 정보입니다.",
    "Stereo 3D": "Stereo 3D(입체 3D): 좌우나 상하에 두 시점을 담은 입체 영상 정보입니다.",
}


def audio_codec_cell_tip(ev: VideoEvaluation) -> str:
    """오디오 코덱 셀 툴팁, 코덱이나 정보 없음 사유를 안내"""
    props = stream_summary_props(ev)
    if props is None:
        return "저장된 스트림 정보가 없어 오디오 코덱을 확인할 수 없습니다."
    if props.audio_codecs is None:
        return "오디오 코덱 정보를 확인할 수 없습니다."
    if not props.audio_codecs:
        return "오디오 스트림이 없습니다."
    return f"오디오 코덱은 {props.audio_codec_text}입니다."


def audio_track_cell_tip(ev: VideoEvaluation) -> str:
    """오디오 트랙 수 셀 툴팁"""
    props = stream_summary_props(ev)
    if props is None:
        return "저장된 스트림 정보가 없어 오디오 트랙 수를 확인할 수 없습니다."
    return f"오디오 트랙 {props.audio_track_count}개가 있습니다."


def subtitle_cell_tip(ev: VideoEvaluation) -> str:
    """자막 수 셀 툴팁"""
    props = stream_summary_props(ev)
    if props is None:
        return "저장된 스트림 정보가 없어 자막 수를 확인할 수 없습니다."
    return f"영상 파일 안에 포함된 자막 트랙 {props.subtitle_count}개가 있습니다."


def attachment_cell_tip(ev: VideoEvaluation) -> str:
    """첨부 수 셀 툴팁, 내장 파일만 세는 점과 표지 이미지, 전자 메일 첨부와의 차이를 안내"""
    props = stream_summary_props(ev)
    if props is None:
        return "저장된 스트림 정보가 없어 첨부 수를 확인할 수 없습니다."
    if props.attachment_count is None:
        return "첨부 수를 확인할 수 없습니다."
    return f"첨부 {props.attachment_count}개입니다. {ATTACHMENT_EXPLANATION}"


def cover_image_cell_tip(ev: VideoEvaluation) -> str:
    """표지 이미지 셀 툴팁"""
    props = stream_summary_props(ev)
    if props is None:
        return "저장된 스트림 정보가 없어 표지 이미지를 확인할 수 없습니다."
    if props.has_cover is None:
        return "표지 이미지 정보를 확인할 수 없습니다."
    if props.has_cover:
        return "영상 파일에 내장된 표지 이미지가 있습니다."
    return "영상 파일에 내장된 표지 이미지가 없습니다."


def interlaced_cell_tip(ev: VideoEvaluation) -> str:
    """인터레이스 셀 툴팁, 방식의 뜻을 함께 안내"""
    props = stream_summary_props(ev)
    if props is None:
        return "저장된 스트림 정보가 없어 인터레이스 여부를 확인할 수 없습니다."
    if props.is_interlaced is None:
        return "인터레이스 여부를 확인할 수 없습니다."
    if props.is_interlaced:
        return "인터레이스 영상입니다. 한 화면을 홀수 줄과 짝수 줄로 나누어 번갈아 표시하는 방식입니다."
    return "인터레이스 영상이 아닙니다. 한 화면을 한 번에 표시하는 순차 주사 방식입니다."


def vr_info_cell_tip(ev: VideoEvaluation) -> str:
    """VR 부가 정보 셀 툴팁, 있는 정보의 뜻을 풀어 안내"""
    props = stream_summary_props(ev)
    if props is None:
        return "저장된 스트림 정보가 없어 VR 부가 정보를 확인할 수 없습니다."
    if props.vr_types is None:
        return "VR 부가 정보를 확인할 수 없습니다."
    if not props.vr_types:
        return "VR 부가 정보가 없습니다."
    lines = ["VR 부가 정보가 있습니다."]
    lines.extend(
        _VR_TYPE_EXPLANATIONS.get(kind, f"{kind}: VR 부가 정보입니다.")
        for kind in props.vr_types
    )
    return "\n".join(lines)


def file_ext_cell_tip(ev: VideoEvaluation) -> str:
    """확장자 셀 툴팁, 파일 이름 확장자이며 내부 컨테이너와 다를 수 있음을 안내"""
    extension = file_extension(ev)
    container_note = "파일 안의 실제 내부 컨테이너 형식(FFmpeg가 읽은 값)과 다를 수 있습니다."
    if extension:
        return f"파일 이름의 확장자는 {extension}입니다. {container_note}"
    return f"파일 이름에 확장자가 없습니다. {container_note}"


def reason_cell_tip(ev: VideoEvaluation) -> str:
    """판정 사유 셀 툴팁, 이 영상의 사유와 그 설명만 표시"""
    if ev.manual_target == ENCODE_DESIGNATION_KEY:
        return ENCODE_DESIGNATION_REASON_TIP
    if ev.manual_target == ENCODE_EXCLUDE_KEY:
        return ENCODE_EXCLUDE_REASON_TIP
    return f"{ev.reason_label}: {ev.smart_action.reason_description}"


def out_bitrate_cell_tip(ev: VideoEvaluation) -> str:
    """출력 BR 셀 툴팁"""
    return f"인코딩 후 예상 비트레이트 {ev.target_optimal_kbps:,} kbps"


def encode_state_cell_tip(ev: VideoEvaluation) -> str:
    """인코딩 상태 셀의 기본 툴팁, 배치 상태가 있으면 표 모델이 그 툴팁을 우선함

    - 인코딩 대상 행은 대상임을 알리고, 대상이 아니면 대상 아님을 알림
    """
    if ev.smart_action.is_encode:
        return "이번 인코딩 대상입니다. 인코딩을 시작하면 진행 상태를 보여 줍니다."
    return _NOT_TARGET_TIP


def ffmpeg_args_line(planned: PlannedCommand | None) -> str:
    """셀 툴팁과 인자 열에 쓰는 한 줄 요약. 명령을 만들 수 없으면 빈 문자열

    - 표 모델이 행마다 한 번 계산한 결과를 넘겨 툴팁과 열이 같은 값을 씀
    - 스트림 구성을 추정한 계획은 근사 표시를 붙임
    - 결과 경로를 쓸 수 없어 명령을 만들지 않았으면 그 사유를 알려 줌
    """
    if planned is None:
        return ""
    if not planned.command_line:
        return f"FFmpeg 명령을 만들 수 없습니다. {planned.skip_reason}" if planned.skip_reason else ""
    return f"FFmpeg 인자: {planned.summary}{plan_approximation_note(planned)}"


def append_ffmpeg_args(tip: str, planned: PlannedCommand | None) -> str:
    """셀 툴팁 끝에 예정 FFmpeg 영상 인자 한 줄을 덧붙임. 명령을 만들 수 없으면 원래 문구만"""
    extra = ffmpeg_args_line(planned)
    return f"{tip}\n{extra}" if extra else tip


def ffmpeg_command_tip(
    planned: PlannedCommand | None, *, is_target: bool, default_tip: str
) -> str:
    """인자 열 셀 툴팁: 붙여 넣어 실행할 전체 명령줄. 명령이 없으면 그 사유

    - 계획을 만들 수 없고 인코딩 대상도 아니면 배치 대상이 아니라는 문구를 씀
    """
    if planned is None:
        return default_tip if is_target else FFMPEG_ARGS_NO_COMMAND_TIP
    if not planned.command_line:
        return planned.skip_reason or default_tip
    return planned.command_line

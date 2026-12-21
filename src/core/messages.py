"""GUI, 서비스 전반 공용 용어, 열 이름 기준 정의, 로그 포맷 및 동적 툴팁 생성기 모듈"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from src.core.config import (
    BitrateModelConfig,
    ClassifierConfig,
    ThresholdsConfig,
)
from src.core.encoder_specs import ENCODE_FAMILY_LABELS, get_encode_codec_family
from src.core.models import QualityZone, VideoEvaluation
from src.core.quality_target import (
    calc_base_bitrate_kbps,
    format_cq_value,
    protect_cq_upper_bound,
)
from src.core.smart_action import SMART_ACTION_LABELS, DownscaleReason, SmartAction


class ColumnId(Enum):
    """GUI 테이블 공통 열 식별자"""

    NAME = "name"
    WIDTH = "width"
    HEIGHT = "height"
    ROTATE = "rotate"
    CODEC = "codec"
    FPS = "fps"
    DURATION = "duration"
    BITRATE = "bitrate"
    OPT_BITRATE = "opt_bitrate"
    RATIO = "ratio"
    OUT_BITRATE = "out_bitrate"
    TARGET_RATIO = "target_ratio"
    ZONE = "zone"
    KEYFRAME = "keyframe"
    SIZE = "size"
    AFTER_SIZE = "after_size"
    SAVED_SIZE = "saved_size"
    SAVED_PER_MIN = "saved_per_min"
    EST_ENCODE_TIME = "est_encode_time"
    OUTPUT_RES = "output_res"
    ACTIVE_FRAME = "active_frame"
    DOWNSCALE_CANDIDATE = "downscale_candidate"
    QUALITY_METRIC = "quality_metric"
    ACTION = "action"
    QUALITY_VALUE = "quality_value"
    REASON = "reason"
    ENCODE_STATE = "encode_state"
    FFMPEG_ARGS = "ffmpeg_args"
    AUDIO_BITRATE = "audio_bitrate"
    AUDIO_SHARE = "audio_share"
    TEN_BIT = "ten_bit"
    HDR = "hdr"
    ENCODE_TAG = "encode_tag"
    AUDIO_CODEC = "audio_codec"
    AUDIO_TRACKS = "audio_tracks"
    SUBTITLE_COUNT = "subtitle_count"
    ATTACHMENT_COUNT = "attachment_count"
    COVER_IMAGE = "cover_image"
    INTERLACED = "interlaced"
    VR_INFO = "vr_info"
    FILE_EXT = "file_ext"
    MODIFIED_DATE = "modified_date"


@dataclass(frozen=True, slots=True)
class ColumnLabelSpec:
    """테이블 열의 일반(GUI), 축약 헤더 명세"""

    full: str
    short: str


COLUMN_LABELS: dict[ColumnId, ColumnLabelSpec] = {
    ColumnId.NAME: ColumnLabelSpec("이름", "이름"),
    ColumnId.WIDTH: ColumnLabelSpec("너비", "너비"),
    ColumnId.HEIGHT: ColumnLabelSpec("높이", "높이"),
    ColumnId.ROTATE: ColumnLabelSpec("회전", "회전"),
    ColumnId.CODEC: ColumnLabelSpec("코덱", "코덱"),
    ColumnId.FPS: ColumnLabelSpec("FPS", "FPS"),
    ColumnId.DURATION: ColumnLabelSpec("길이", "길이"),
    ColumnId.BITRATE: ColumnLabelSpec("비트레이트", "BR"),
    ColumnId.OPT_BITRATE: ColumnLabelSpec("최적 비트레이트", "최적 BR"),
    ColumnId.OUT_BITRATE: ColumnLabelSpec("출력 비트레이트", "출력 BR"),
    ColumnId.RATIO: ColumnLabelSpec("비트레이트 비율", "BR 비율"),
    ColumnId.TARGET_RATIO: ColumnLabelSpec("출력 비트레이트 비율", "출력 BR 비율"),
    ColumnId.ZONE: ColumnLabelSpec("화질 등급", "화질 등급"),
    ColumnId.KEYFRAME: ColumnLabelSpec("키프레임 간격", "KF 간격"),
    ColumnId.SIZE: ColumnLabelSpec("용량", "용량"),
    ColumnId.AFTER_SIZE: ColumnLabelSpec("예상 용량", "예상 용량"),
    ColumnId.SAVED_SIZE: ColumnLabelSpec("예상 절약", "예상 절약"),
    ColumnId.SAVED_PER_MIN: ColumnLabelSpec("분당 절약", "분당 절약"),
    ColumnId.EST_ENCODE_TIME: ColumnLabelSpec("예상 시간", "예상 시간"),
    ColumnId.OUTPUT_RES: ColumnLabelSpec("출력 해상도", "출력 해상도"),
    ColumnId.ACTIVE_FRAME: ColumnLabelSpec("활성 화면", "활성 화면"),
    ColumnId.DOWNSCALE_CANDIDATE: ColumnLabelSpec(
        "축소 후보 해상도", "축소 후보"
    ),
    ColumnId.QUALITY_METRIC: ColumnLabelSpec("측정 지표", "측정 지표"),
    ColumnId.ACTION: ColumnLabelSpec("권장 처리", "권장 처리"),
    ColumnId.QUALITY_VALUE: ColumnLabelSpec("품질값", "품질값"),
    ColumnId.REASON: ColumnLabelSpec("판정 사유", "판정 사유"),
    ColumnId.ENCODE_STATE: ColumnLabelSpec("인코딩 상태", "인코딩 상태"),
    ColumnId.FFMPEG_ARGS: ColumnLabelSpec("FFmpeg 인자", "인자"),
    ColumnId.AUDIO_BITRATE: ColumnLabelSpec("오디오 비트레이트", "오디오 BR"),
    ColumnId.AUDIO_SHARE: ColumnLabelSpec("오디오 비율", "오디오 %"),
    ColumnId.TEN_BIT: ColumnLabelSpec("10비트", "10비트"),
    ColumnId.HDR: ColumnLabelSpec("HDR", "HDR"),
    ColumnId.ENCODE_TAG: ColumnLabelSpec("인코딩 태그", "태그"),
    ColumnId.AUDIO_CODEC: ColumnLabelSpec("오디오 코덱", "오디오 코덱"),
    ColumnId.AUDIO_TRACKS: ColumnLabelSpec("오디오 트랙 수", "오디오 트랙"),
    ColumnId.SUBTITLE_COUNT: ColumnLabelSpec("자막 수", "자막"),
    ColumnId.ATTACHMENT_COUNT: ColumnLabelSpec("첨부 수", "첨부"),
    ColumnId.COVER_IMAGE: ColumnLabelSpec("표지 이미지", "표지"),
    ColumnId.INTERLACED: ColumnLabelSpec("인터레이스", "인터레이스"),
    ColumnId.VR_INFO: ColumnLabelSpec("VR 부가 정보", "VR"),
    ColumnId.FILE_EXT: ColumnLabelSpec("확장자", "확장자"),
    ColumnId.MODIFIED_DATE: ColumnLabelSpec("수정 날짜", "수정일"),
}

# 로그 레벨 태그(표준 4단계만 사용, 작업 상태는 레벨과 문장으로 표현)
LOG_TAG_DEBUG: str = "[DEBUG]"
LOG_TAG_INFO: str = "[INFO]"
LOG_TAG_WARN: str = "[WARN]"
LOG_TAG_ERROR: str = "[ERROR]"

# 공용 도메인 표기 (GUI 즉시 읽기용 간결 표기)
LABEL_ORIGINAL_PRESERVED: str = "원본 보존"
LABEL_UNMEASURED: str = "미측정"
LABEL_UNMEASURED_DETAIL: str = "미측정 (정밀 분석 시 측정됨)"
LABEL_NO_QUALITY_VALUE: str = "품질값 없음"
# - 값이 없는 셀 공통 표기
LABEL_EMPTY_CELL: str = "-"
# - 원본 프레임을 그대로 써서 자르지도 줄이지도 않은 셀 표기(출력 해상도, 활성 화면 열)
LABEL_FULL_FRAME_CELL: str = "전체"

# 공용 중단, 오류 메시지
MSG_ANALYSIS_CANCELLED: str = "사용자에 의해 분석 작업이 중단되었습니다."
MSG_PROBING_CANCELLED: str = "영상 정보 읽기 작업이 중단되었습니다."
MSG_WORK_CANCELLED: str = "작업이 중단되었습니다."
KBPS_PER_MBPS: int = 1000


def format_reanalysis_notice(count: int, minutes: int | None) -> str:
    """다시 분석할 영상 안내(이전 형식 또는 키프레임 간격 없음), 예상 시간을 알 수 없으면 시간 없이 표시"""
    if minutes is None:
        return f"이 폴더의 영상 중 {count}개를 다시 분석해야 합니다."
    return f"이 폴더의 영상 중 {count}개를 다시 분석해야 합니다. (예상 약 {minutes}분)"


def format_full_analysis_needed(count: int, minutes: int | None) -> str:
    """빠른 분석 뒤 키프레임 미측정 영상이 남았을 때 정밀 분석 필요 안내 문구 생성"""
    if minutes is None:
        return f"정밀 분석이 필요한 영상 {count}개"
    return f"정밀 분석이 필요한 영상 {count}개 (예상 약 {minutes}분)"


def format_reanalysis_breakdown(
    format_changed: int, keyframe_missing: int, *, include_keyframe: bool = True
) -> str:
    """재분석 이유별 설명을 담은 툴팁 문구, 영상 수가 0인 이유는 설명에서 뺌"""
    lines: list[str] = ["왜 다시 분석하나요?"]
    if not include_keyframe:
        lines.append("빠른 분석 모드에서는 분석 형식이 바뀐 영상만 다시 분석합니다.")
    if format_changed > 0:
        lines.append(
            f"분석 형식이 바뀐 영상 {format_changed}개: 예전 방식으로 저장된 결과라 현재 기준과 맞지 않습니다. "
            "다시 분석하면 현재 기준으로 판정합니다."
        )
    if keyframe_missing > 0:
        if include_keyframe:
            lines.append(
                f"키프레임 간격이 없는 영상 {keyframe_missing}개: 빠른 분석으로만 저장되어 키프레임 간격을 아직 재지 않았습니다. "
                "정밀 분석을 하면 함께 측정합니다."
            )
        else:
            lines.append(
                f"키프레임 간격이 없는 영상 {keyframe_missing}개: 키프레임 간격을 측정하지 않은 영상은 키프레임 초과 여부를 판정할 수 없습니다. "
                "정밀 분석을 하면 함께 판정합니다."
            )
    lines.append("분석하기 전까지는 저장된 결과를 그대로 보여 줍니다.")
    return "\n".join(lines)


def format_restore_progress(count: int, remaining: str = "") -> str:
    """이전 분석 결과 판정 단계의 파일 확인 진행 문구

    remaining은 남은 시간 문구. 추정 전에는 비워 두어 문구를 늘리지 않음
    """
    text = f"파일 목록 확인 중({count}개)"
    return f"{text}, {remaining}" if remaining else text


def format_restore_finished(total: int, elapsed_sec: float, encode_targets: int | None = None) -> str:
    """이전 분석 결과 복원 한 번의 요약 문장(영상별 줄 대신 남기는 한 줄)

    - 복원 건수와 소요 시간을 담고, 판정까지 끝나 인코딩 대상 수를 알 때만 그 수를 덧붙임
    - 5000개 폴더에서도 로그가 한 줄로 끝나도록 건수만 남김
    """
    detail = f"소요 {elapsed_sec:.1f}초"
    if encode_targets is not None:
        detail = f"인코딩 대상 {encode_targets:,}개, {detail}"
    return f"이전 분석 결과 복원: {total:,}개 영상 ({detail})"


def format_analysis_summary(total: int, reused: int, fresh: int, failed: int) -> str:
    """분석 한 번의 영상 수 구성(전체, 캐시 재사용, 새로 분석, 분석 실패) 로그 문장 생성"""
    return (
        f"분석 결과: 전체 {total:,}개 (캐시 재사용 {reused:,}, "
        f"새로 분석 {fresh:,}, 분석 실패 {failed:,})"
    )


def format_lookup_summary(*, location: int, name: int, fingerprint: int) -> str:
    """분석 캐시 조회 단계별 재사용 건수 로그 문장 생성"""
    return f"캐시 조회: 위치 {location:,}, 이름 키 {name:,}, 지문 {fingerprint:,}"


def format_probe_failure(label: str, filename: str, reason: str) -> str:
    """개별 파일 측정 실패 1건의 경고 문장 생성"""
    return f"{label} 실패: {filename} ({reason})"


def format_failure_omitted(label: str, omitted: int) -> str:
    """상한을 넘어 개별 기록하지 않은 측정 실패 개수 안내 문장 생성"""
    return f"{label} 실패 {omitted:,}건은 목록에서 생략했습니다."


def format_task_start(label: str, options: Sequence[str]) -> str:
    """백그라운드 작업 시작 로그 문장 생성, 적용된 옵션이 있으면 괄호로 덧붙임"""
    suffix = f" ({', '.join(options)})" if options else ""
    return f"{label} 시작{suffix}"


def format_cancelled_progress(reason: str, current: int, total: int) -> str:
    """중단 사유에 중단 시점의 처리 개수를 덧붙인 로그 문장 생성"""
    return f"{reason} ({current:,}/{total:,} 처리)"


def format_keyframe_start(count: int) -> str:
    """키프레임 간격 추가 측정 시작 로그 문장 생성"""
    return f"키프레임 간격 측정 시작: {count:,}개"


def format_export_done(count: int, filepath: str) -> str:
    """CSV 파일로 내보내기 완료 로그 문장 생성"""
    return f"CSV 파일로 내보내기 완료: {count:,}행, {filepath}"


def format_preview_start(filename: str) -> str:
    """미리 보기 재생 시작 로그 문장 생성, 재생기가 내는 원시 출력 묶음의 시작 시각 표지 역할"""
    return f"미리 보기 재생 시작: {filename}"


def format_invalid_root_dir_msg(root_dir: str) -> str:
    """유효하지 않은 작업 폴더 예외 메시지 생성"""
    return f"지정된 작업 폴더를 찾을 수 없거나 유효하지 않습니다: '{root_dir}'"


def format_reference_video(width: int, height: int, fps: float) -> str:
    """설정의 기준 영상 해상도와 FPS를 `1280x720, 30fps` 형태로 표기

    - 화질 기준값과 예상 출력 비트레이트를 환산하는 기준 영상을 설정값 그대로 보여 줄 때 씀
    """
    return f"{width}x{height}, {fps:g}fps"


def _format_bitrate_ref_prefix(bitrate_model: BitrateModelConfig, basis: str) -> str:
    return (
        f"{bitrate_model.base_width}x{bitrate_model.base_height} "
        f"{bitrate_model.base_fps:g}fps {basis}"
    )


def format_over_bitrate_desc(config: ClassifierConfig, ratio: float) -> str:
    """목표 인코딩 코덱 기준 최적 비트레이트로 환산한 과화질 기준(kbps) 설명 생성"""
    bitrate_model = config.bitrate_model
    family = get_encode_codec_family(config.encode.encode_codec)
    weight = config.codec_weights.get_weight(family)
    base_kbps = calc_base_bitrate_kbps(
        bitrate_model.base_target_kbps,
        config.encode.baseline_cq,
        encoder=config.encode.encode_codec,
    )
    over_kbps = round(base_kbps * weight * ratio)
    prefix = _format_bitrate_ref_prefix(bitrate_model, f"{ENCODE_FAMILY_LABELS[family]} 출력 기준")
    return f"{prefix} > {over_kbps:,} kbps"


def format_low_bitrate_desc(config: ClassifierConfig, ratio: float) -> str:
    """원본 코덱(H.264 기준) 최적 비트레이트로 환산한 저화질 상한(kbps) 설명 생성"""
    bitrate_model = config.bitrate_model
    base_kbps = calc_base_bitrate_kbps(bitrate_model.base_target_kbps, config.encode.baseline_cq)
    low_kbps = round(base_kbps * ratio)
    return f"{_format_bitrate_ref_prefix(bitrate_model, 'H.264 기준')} ≤ {low_kbps:,} kbps"


def format_quality_zone_tooltip(thresholds: ThresholdsConfig) -> str:
    """화질 경계 배수 설정을 반영한 화질 등급 툴팁 문자열 생성"""
    return (
        "최적 비트레이트 대비 비율로 추정한 화질 등급입니다.\n"
        f"• {QualityZone.OVER.value}: {thresholds.over_bitrate_ratio:.2f}배 초과\n"
        f"• {QualityZone.OPTIMAL.value}: {thresholds.low_bitrate_ratio:.2f}~{thresholds.over_bitrate_ratio:.2f}배\n"
        f"• {QualityZone.LOW.value}: {thresholds.low_bitrate_ratio:.2f}배 미만"
    )


def format_keyframe_tooltip(thresholds: ThresholdsConfig) -> str:
    """키프레임 상한 설정을 반영한 키프레임 간격 툴팁 문자열 생성"""
    return (
        "KF(키프레임): 영상의 최대 키프레임 간격입니다. (단위: 초)\n"
        f"경고 아이콘은 허용 상한({thresholds.keyframe_interval_sec:.1f}초)을 초과해 인코딩 대상임을 뜻합니다."
    )


_DOWNSCALE_REASON_TEXT: str = ", ".join(reason.value for reason in DownscaleReason)


def format_action_tooltip(config: ClassifierConfig) -> str:
    """권장 처리 열 상세 툴팁 문자열 생성, 처리 종류와 함께 품질값 열을 안내

    - 처리 종류 문구는 열 필터 선택지와 같은 닫힌 집합(SMART_ACTION_LABELS)을 순회해 만들어 값이 늘면 함께 늘어남
    - 라벨마다 설명을 한 줄씩 두어 선택지와 설명이 어긋나지 않게 함
    - 축소 인코딩 사유도 닫힌 집합(DownscaleReason)에서 만들어 새 사유가 빠지지 않게 함
    """
    std_cq = config.encode.baseline_cq
    protect_cq = protect_cq_upper_bound(std_cq)
    descriptions: dict[str, str] = {
        SmartAction.ENCODE_OVER.action_label: (
            "화질 기준값으로 인코딩하고 1초 키프레임을 적용합니다. 영상별 직접 지정이 있으면 "
            "화질 등급과 절약 선별보다 직접 지정을 먼저 따릅니다. 저화질 프리셋 영상은 "
            "비트레이트가 목표에 가까울수록 보호 폭이 작아지는 연속 규칙으로 "
            f"화질 기준값에서 최대 {format_cq_value(protect_cq)}까지 올려 인코딩합니다. "
            "압축 노이즈 재현에 비트를 덜 쓰기 위해서입니다."
        ),
        SmartAction.ENCODE_COMPAT.action_label: (
            "하드웨어 디코딩 호환성이 낮은 구형 코덱을 표준 코덱과 1초 키프레임으로 인코딩합니다."
        ),
        SmartAction.ENCODE_DOWNSCALE.action_label: (
            "출력 해상도를 규격에 맞춰 줄이고 최대 비트레이트를 적용해 인코딩합니다. "
            f"사유는 {_DOWNSCALE_REASON_TEXT}입니다."
        ),
        SmartAction.PASS_OPTIMAL.action_label: "인코딩 없이 원본 파일을 그대로 보존합니다.",
        SmartAction.LEGACY_FORMAT.action_label: (
            "분석 형식이 바뀐 영상으로, 다시 분석하기 전까지 인코딩 대상에서 제외합니다."
        ),
    }
    lines: list[str] = [
        "화질 등급과 키프레임 간격을 종합해 권장하는 처리 종류입니다. 적용 품질값은 품질값 열에 따로 표시합니다."
    ]
    lines.extend(f"• {label}: {descriptions[label]}" for label in SMART_ACTION_LABELS)
    return "\n".join(lines)


def format_quality_value_tooltip() -> str:
    """품질값 열 머리글 툴팁 문자열 생성, 값의 뜻과 정밀 결정, 자동 조정에 따른 변동 안내"""
    return (
        "평가가 계획한 인코딩 품질값입니다. 낮을수록 고화질이며 화질 기준값을 바탕으로 정합니다.\n"
        "저화질 프리셋 영상은 비트레이트가 목표에 가까울수록 보호 폭이 작아지는 연속 규칙으로 기준값보다 높은 값을 씁니다.\n"
        "인코딩 전 품질값 정밀 결정이나 인코딩 중 자동 조정을 켜면 실제 인코딩 값은 이 값에서 달라질 수 있습니다.\n"
        "원본을 보존하는 영상과 재분석이 필요한 영상은 값이 없어 -로 표시합니다."
    )


def format_maxrate_detail(ev: VideoEvaluation) -> str:
    """축소 대상의 최대 비트레이트 적용 안내 문구 생성, 축소 대상이 아니면 빈 문자열"""
    tier = ev.target_tier
    headroom = ev.maxrate_headroom
    if tier is None or headroom is None:
        return ""
    max_mbps = ev.target_maxrate_kbps / KBPS_PER_MBPS
    avg_mbps = ev.target_optimal_kbps / KBPS_PER_MBPS
    return (
        f"최대 비트레이트 {max_mbps:.1f}Mbps가 적용됩니다. "
        "움직임이 많은 장면은 이 상한에 걸려 화질이 다소 낮아질 수 있습니다. "
        f"(예상 평균 {avg_mbps:.1f}Mbps, 여유 {headroom:.1f}배)"
    )


MAXRATE_NEAR_NOTICE: str = "최대 BR 근접: 복잡한 장면에서 화질 저하 가능성이 큽니다."


def format_reason_tooltip(config: ClassifierConfig) -> str:
    """임계값, 절약 설정을 반영한 판정 사유 열 상세 툴팁 문자열 생성

    - 사유 이름은 열 필터 선택지 표기를 쓰되, 넉넉한 곳이므로 KF는 키프레임으로 풀어 씀(docs/terminology/README.md 3절)
    - 축소 사유는 닫힌 집합(DownscaleReason)에서 만들어 새 사유가 빠지지 않게 함
    """
    t = config.thresholds
    savings = config.savings
    exempt_note = (
        f" (단, {savings.exempt_saved_mb:.0f}MB 이상 절약 시 예외)"
        if savings.exempt_saved_mb > 0
        else ""
    )
    return (
        "권장 처리가 정해진 핵심 판정 사유입니다.\n"
        f"• {SmartAction.ENCODE_OVER.reason_label}: 비트레이트가 최적 비트레이트의 {t.over_bitrate_ratio:.2f}배를 넘어 용량 절약 효과가 큽니다.\n"
        f"• 키프레임 간격 초과: 키프레임 간격이 허용 상한({t.keyframe_interval_sec:.1f}초)을 초과해 구간 이동이 끊기므로 인코딩합니다.\n"
        f"• {SmartAction.PASS_OPTIMAL.reason_label}: 화질 등급이 {QualityZone.OPTIMAL.value} 범위이면서 키프레임 간격도 정상 기준을 만족합니다.\n"
        f"• {SmartAction.PASS_LOW.reason_label}: 화질 등급이 이미 {QualityZone.LOW.value}이고 키프레임도 정상이므로 인코딩에 따른 화질 저하를 막습니다.\n"
        f"• {SmartAction.PASS_LOW_SAVED.reason_label}: "
        f"예상 절약이 최소 기준({savings.min_saved_mb:.1f}MB) 미만이어서 원본을 보존합니다.\n"
        f"• {SmartAction.PASS_LOW_PER_MIN.reason_label}: "
        f"재생 시간 1분당 예상 절약({savings.min_mb_per_min:.1f}MB/분)이 기준 미만이라 원본을 보존합니다{exempt_note}.\n"
        f"• {SmartAction.PASS_CODEC_SAVED.reason_label}: 코덱 전환 대상이지만 예상 절약이 기준 미만이라 전환 효과가 낮아 원본을 보존합니다.\n"
        f"• {SmartAction.ENCODE_CODEC_UPGRADE.reason_label}: 압축 성능이 낮은 구형 또는 인트라 전용 코덱을 목표 코덱으로 전환해 용량을 줄입니다.\n"
        f"• {SmartAction.ENCODE_COMPAT.reason_label}: 구형 코덱 호환 인코딩 설정에 따라 미지원 코덱을 표준 코덱과 1초 키프레임으로 인코딩합니다.\n"
        f"• {SmartAction.ENCODE_DOWNSCALE.reason_label}: 원본 규격이 최대 해상도 설정을 넘어 출력 해상도로 줄이고 최대 비트레이트를 적용해 인코딩합니다.\n"
        f"• {DownscaleReason.FRAME_ANALYSIS.value}: 화질 분석에서 찾은 축소 후보 규격으로 줄입니다. 설정에서 켠 경우에만 적용됩니다.\n"
        f"• {DownscaleReason.BITRATE_FIT.value}: 저화질 영상이 더 낮은 규격에서도 화질 기준을 유지할 수 있어 그 규격으로 줄입니다. 설정에서 켠 경우에만 적용됩니다.\n"
        f"• {DownscaleReason.MANUAL.value}: 영상별로 지정한 출력 해상도나 사용자 지정 활성 화면을 적용합니다. 최대 해상도 설정보다 우선합니다.\n"
        f"• {SmartAction.PASS_HDR.reason_label}: HDR 영상은 색 정보 보호를 위해 원본을 보존합니다.\n"
        f"• {SmartAction.PASS_ALREADY_ENCODED.reason_label}: 이미 인코딩된 영상이라 원본을 보존합니다. 출력 해상도를 직접 지정하거나 사용자 지정 활성 화면을 적용하면 다시 판정합니다.\n"
        f"• {SmartAction.LEGACY_FORMAT.reason_label}: 분석 형식이 바뀌어 다시 분석하기 전까지 인코딩 대상에서 제외합니다.\n"
        f"• {SmartAction.PASS_EXCEPTION.reason_label}: 예외 규칙(키워드 또는 조건식)에 해당해 인코딩 대상에서 제외되었습니다.\n"
        f"• {SmartAction.PASS_MANUAL_EXCLUDE.reason_label}: 영상별 인코딩 제외 지정으로 인코딩 대상에서 빼고 원본을 보존합니다."
    )

"""테이블 행과 열 헤더의 상세 툴팁 문자열 생성 모듈"""

from collections.abc import Callable
from dataclasses import replace

from src.core.analysis.file_manager import resolve_video_filepath
from src.core.config import ClassifierConfig
from src.core.encoder_specs import get_encode_codec_label
from src.core.evaluation.downscale_resolver import OutputCandidate, select_output_candidate
from src.core.formatting import format_duration_hms
from src.core.messages import (
    LABEL_EMPTY_CELL,
    LABEL_UNMEASURED_DETAIL,
    MAXRATE_NEAR_NOTICE,
    format_maxrate_detail,
)
from src.core.models import DownscaleSkipReason, VideoEvaluation
from src.core.quality_target import format_cq_value
from src.core.resolution_tiers import (
    ENCODE_EXCLUDE_KEY,
    KEEP_RESOLUTION_KEY,
    SCALE_ALGORITHM_BY_VALUE,
)
from src.gui.constants import SAVED_COLOR_THRESHOLD_MB

_SAVED_PER_MIN_EXAMPLE_MINUTES: int = 10
_NOT_DOWNSCALED_TEXT: str = "축소 대상이 아니어서 원본 해상도를 유지합니다."
_MANUAL_KEEP_TEXT: str = "직접 지정으로 축소하지 않습니다."
_MANUAL_EXCLUDE_TEXT: str = "직접 지정으로 인코딩 대상에서 빼 원본을 보존합니다."
# - 직접 지정한 크기 조절 방식 줄. 지정 값은 설정과 같은 표시 이름을 씀
SCALE_OVERRIDE_LINE_PREFIX: str = "크기 조절 방식: "
SCALE_OVERRIDE_SUFFIX: str = " (직접 지정)"
# - 파일명 -> 영상별 지정 값 조회 함수. 표와 작업 기록 창이 같은 줄을 쓰도록 모듈 하나에 등록
_scale_override_provider: Callable[[str], str | None] | None = None


def set_scale_override_provider(provider: Callable[[str], str | None] | None) -> None:
    """영상별 직접 지정 값을 구하는 함수를 등록(창이 끝날 때 None으로 지움)"""
    global _scale_override_provider
    _scale_override_provider = provider


def scale_override_for(filename: str) -> str | None:
    """영상 한 개의 크기 조절 방식 직접 지정 값. 조회 함수가 없거나 지정이 없으면 None"""
    return None if _scale_override_provider is None else _scale_override_provider(filename)
CONTINUOUS_DOWNSCALE_LABEL: str = "연속 배율"


def format_saved_per_min_tooltip(cfg: ClassifierConfig) -> str:
    """분당 절약 열 상세 툴팁 문자열 생성"""
    min_rate = cfg.savings.min_mb_per_min
    exempt_mb = cfg.savings.exempt_saved_mb
    if min_rate > 0:
        example_mb = min_rate * _SAVED_PER_MIN_EXAMPLE_MINUTES
        exempt_note = (
            f" (단, 총 {exempt_mb:.0f} MB 이상 절약 시 예외 포함)"
            if exempt_mb > 0
            else ""
        )
        limit_line = (
            f"현재 분당 절약 기준: {min_rate:.1f} MB/분 미만은 원본 보존"
            f"{exempt_note} ({_SAVED_PER_MIN_EXAMPLE_MINUTES}분 영상 기준 {example_mb:.1f} MB 미만 절약 시 제외)"
        )
    else:
        limit_line = "현재 분당 절약 기준: 사용 안 함 (분당 절약 제한 없이 통과)"
    return (
        "원본 영상 재생 시간 1분당 예상 용량 절약(MB/분)입니다.\n"
        "계산: 예상 절약(MB) ÷ 영상 재생 길이(분)  (예: 10분 영상에서 50 MB 절약 시 +5.0 MB/분)\n"
        f"{limit_line}\n"
        "표기: +는 용량 절약, -는 키프레임 인코딩 등으로 증가, 회색 일반체는 원본 보존 행을 인코딩할 경우의 참고값"
    )


def format_est_encode_time_tooltip(cfg: ClassifierConfig) -> str:
    """예상 시간 열 상세 툴팁 문자열 생성"""
    return (
        "실제 인코딩을 실행할 때 걸리는 예상 시간입니다. "
        "(폴더 분석이나 파일 이동 시간이 아님)\n"
        f"계산: (영상 재생 길이 × 1080p {cfg.bitrate_model.base_fps:g}fps 대비 해상도, FPS 작업량 배수 × 원본 디코딩 부하 × 목표 프리셋 계수) ÷ "
        f"기준 배속({cfg.encode.encode_speed_factor:.1f}배속)\n"
        f"적용 기준: {get_encode_codec_label(cfg.encode.encode_codec)} (설정 > 환경 설정에서 조정)\n"
        "표기: 일반 색상은 실제 인코딩 대상의 예상 시간, 회색은 원본 보존 행을 인코딩할 경우의 참고값"
    )


def _basis_tier(ev: VideoEvaluation, cfg: ClassifierConfig) -> OutputCandidate | None:
    """축소하지 않은 이유를 설명할 기준 후보, 판정과 같은 후보 규칙으로 선택

    - 잘라내기 확정 영상은 메타의 원본 해상도 대신 활성 화면 크기로 판정함
    """
    frame = ev.active_frame
    vid = ev.video if frame is None else replace(ev.video, width=frame.width, height=frame.height)
    return select_output_candidate(vid, cfg, ev.bitrate_ratio, ev.manual_target)


def _tier_label(ev: VideoEvaluation) -> str:
    """축소 대상의 규격 표기, 연속 배율로 정한 크기는 규격명 대신 연속 배율 표기를 씀"""
    if ev.downscale_continuous:
        return CONTINUOUS_DOWNSCALE_LABEL
    return "" if ev.target_tier is None else ev.target_tier.display


def format_output_res_tooltip(ev: VideoEvaluation, cfg: ClassifierConfig) -> str:
    """출력 해상도 셀 툴팁, 축소 대상은 규격과 최대 비트레이트 안내, 그 외는 축소하지 않은 이유 표시

    - 축소 후보가 버려진 행은 target_tier가 비어 있으므로 직접 지정 또는 최대 해상도 규격으로 사유를 안내
    """
    tier = ev.target_tier
    frame = ev.active_frame
    crop_line = (
        f"화면 여백 잘라내기: {ev.video.width}x{ev.video.height} -> {frame.width}x{frame.height}"
        if frame is not None
        else ""
    )
    if ev.is_downscaled and tier is not None and ev.target_width and ev.target_height:
        lines = [MAXRATE_NEAR_NOTICE] if ev.is_maxrate_near else []
        if crop_line:
            lines.append(crop_line)
        lines.append(f"출력 해상도: {ev.target_width}x{ev.target_height} ({_tier_label(ev)})")
        lines.append(f"판정 사유: {ev.reason_label}")
        lines.append(format_maxrate_detail(ev))
        return "\n".join(lines)
    if frame is not None:
        return f"{crop_line}\n해상도는 줄이지 않습니다."
    if ev.manual_target == KEEP_RESOLUTION_KEY:
        return _MANUAL_KEEP_TEXT
    if ev.manual_target == ENCODE_EXCLUDE_KEY:
        return _MANUAL_EXCLUDE_TEXT
    skip_reason = ev.downscale_skip_reason
    if skip_reason is not None:
        basis = _basis_tier(ev, cfg)
        if basis is None:
            return _NOT_DOWNSCALED_TEXT
        if skip_reason is DownscaleSkipReason.NEAR_SAME_SIZE:
            return f"{basis.tier.display}로 줄이면 원본과 크기가 거의 같아 축소하지 않았습니다."
        return f"{basis.tier.display}로 줄여도 화질 보호가 필요해 축소하지 않았습니다."
    if tier is not None and ev.target_width and ev.target_height:
        return (
            f"축소했다면 {ev.target_width}x{ev.target_height} ({tier.display})로 인코딩되지만, "
            "예상 절약이 기준에 못 미쳐 원본을 보존합니다."
        )
    return _NOT_DOWNSCALED_TEXT


def _scale_override_line(filename: str) -> str:
    """등록된 조회 함수로 직접 지정한 크기 조절 방식 줄을 만듦. 지정이 없으면 빈 문자열"""
    if _scale_override_provider is None:
        return ""
    value = _scale_override_provider(filename)
    if not value:
        return ""
    algorithm = SCALE_ALGORITHM_BY_VALUE.get(value)
    label = algorithm.label if algorithm is not None else value
    return f"\n{SCALE_OVERRIDE_LINE_PREFIX}{label}{SCALE_OVERRIDE_SUFFIX}"


def format_row_tooltip(
    ev: VideoEvaluation,
    root_dir: str,
    target_codec_label: str,
) -> str:
    """테이블 행 호버 시 표시할 파일, 회전 출처, 품질, 판정 사유 상세 툴팁 생성

    - 영상별로 직접 지정한 크기 조절 방식은 등록된 조회 함수로 찾아 한 줄 덧붙임
    """
    vid = ev.video
    full_path = resolve_video_filepath(root_dir, vid).replace("\\", "/")
    kf_str = (
        f"{vid.keyframe_interval:.3f}초"
        if vid.keyframe_interval is not None
        else LABEL_UNMEASURED_DETAIL
    )
    rotate_detail = (
        f"{vid.rotate_type}° (원본: {vid.rotate_source})"
        if vid.rotate_source
        else f"{vid.rotate_type}°"
    )
    est_time_str = format_duration_hms(ev.estimated_encode_sec)
    quality_detail = (
        LABEL_EMPTY_CELL if ev.planned_cq is None else format_cq_value(ev.planned_cq)
    )
    if ev.is_encode_target:
        size_line = (
            f"용량 변화: {vid.vid_size_MB:.2f} MB → {ev.expected_after_mb:.2f} MB "
            f"(절약 {ev.expected_delta_mb:+.2f} MB, {ev.preview_mb_per_min:+.2f} MB/분)\n"
            f"예상 시간: 약 {est_time_str}\n"
        )
    else:
        per_min = (
            f", {ev.preview_mb_per_min:+.2f} MB/분"
            if vid.duration > 0 and abs(ev.preview_delta_mb) > SAVED_COLOR_THRESHOLD_MB
            else ""
        )
        size_line = (
            f"용량 변화: 원본 보존 ({vid.vid_size_MB:.2f} MB), "
            f"인코딩 시 {ev.preview_after_mb:.2f} MB ({ev.preview_delta_mb:+.2f} MB{per_min}, "
            f"예상 시간 약 {est_time_str})\n"
        )
    return (
        f"파일명: {vid.filename}\n"
        f"경로: {full_path}\n"
        f"해상도: {vid.width}x{vid.height} (비율 {vid.aspect_ratio:.3f}, 회전 {rotate_detail})\n"
        f"코덱 / FPS: {vid.codec} / {vid.fps:.3f} fps\n"
        f"비트레이트: 현재 {vid.vid_kbps:,} kbps / 최적 {ev.optimal_kbps:,} kbps ({ev.bitrate_ratio:.3f}배, 저화질 판정 기준)\n"
        f"출력 기준: {target_codec_label} 최적 {ev.target_optimal_kbps:,} kbps ({ev.target_bitrate_ratio:.3f}배, 과화질 판정 기준)\n"
        f"키프레임 간격: {kf_str}\n"
        f"{size_line}"
        f"권장 처리: {ev.action_label} ({ev.option_label})\n"
        f"품질값: {quality_detail}\n"
        f"판정 사유: {ev.reason_label} — {ev.smart_action.reason_description}"
        f"{_scale_override_line(vid.filename)}"
    )

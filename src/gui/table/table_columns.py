"""테이블 열 스키마, 셀 포맷터, 배지 매핑 및 행 툴팁 포맷터 모듈"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import Qt

from src.core.config import ClassifierConfig, DisplayConfig
from src.core.encode.encode_batch_book import (
    STATUS_DISCARDED,
    STATUS_DONE,
    STATUS_ENCODE_TARGET,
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
    format_fps,
    format_ratio,
    format_size_header,
    format_size_mb,
)
from src.core.messages import (
    COLUMN_LABELS,
    LABEL_NO_QUALITY_VALUE,
    LABEL_UNMEASURED,
    ColumnId,
    format_action_tooltip,
    format_keyframe_tooltip,
    format_quality_value_tooltip,
    format_quality_zone_tooltip,
    format_reason_tooltip,
)
from src.core.models import QUALITY_ZONE_SORT_RANK, QualityZone, VideoEvaluation
from src.core.quality_target import QUALITY_DECIMAL_PLACES
from src.core.smart_action import (
    SMART_ACTION_LABELS,
    SMART_ACTION_REASONS,
)
from src.core.sorting import WindowsNameOrder, natural_sort_key
from src.core.workspace_paths import to_display_filename
from src.gui.styles.palettes import ThemePalette
from src.gui.table.column_filters import (
    ColumnDataType,
    ColumnSpec,
)
from src.gui.table.numeric_buckets import NumericBucketKind
from src.gui.table.table_cell_tooltips import (
    ATTACHMENT_EXPLANATION,
    action_cell_tip,
    after_size_cell_tip,
    attachment_cell_tip,
    audio_bitrate_cell_tip,
    audio_codec_cell_tip,
    audio_share_cell_tip,
    audio_track_cell_tip,
    bitrate_cell_tip,
    codec_cell_tip,
    cover_image_cell_tip,
    duration_cell_tip,
    encode_state_cell_tip,
    encode_tag_cell_tip,
    est_encode_time_cell_tip,
    file_ext_cell_tip,
    fps_cell_tip,
    hdr_cell_tip,
    height_cell_tip,
    interlaced_cell_tip,
    keyframe_cell_tip,
    modified_date_cell_tip,
    optimal_bitrate_cell_tip,
    out_bitrate_cell_tip,
    quality_value_cell_tip,
    ratio_cell_tip,
    reason_cell_tip,
    rotate_cell_tip,
    saved_per_min_cell_tip,
    saved_size_cell_tip,
    size_cell_tip,
    subtitle_cell_tip,
    target_ratio_cell_tip,
    ten_bit_cell_tip,
    vr_info_cell_tip,
    width_cell_tip,
    zone_cell_tip,
)
from src.gui.table.table_column_formats import (
    AUDIO_SHARE_DECIMALS,
    BADGE_BY_ZONE,
    BOOL_FILTER_LABELS,
    OUTPUT_RES_FILTER_LABELS,
    action_badge,
    action_foreground,
    attachment_count,
    audio_bitrate_kbps,
    audio_codec_sort_key,
    audio_codec_text,
    audio_share_percent,
    audio_track_count,
    cover_image_display,
    cover_image_filter_value,
    cover_image_sort_key,
    encode_keywords_text,
    encode_tag_sort_key,
    fg_output_res,
    fg_rotate,
    file_extension,
    file_extension_sort_key,
    format_attachment_count_display,
    format_audio_bitrate_display,
    format_audio_share_display,
    format_audio_track_count_display,
    format_duration,
    format_keyframe_display,
    format_modified_date_display,
    format_output_res_display,
    format_quality_value_display,
    format_rotate_text,
    format_saved_per_min_display,
    format_subtitle_count_display,
    format_yes_no,
    interlaced_display,
    interlaced_filter_value,
    interlaced_sort_key,
    keyframe_filter_value,
    keyframe_icon_name,
    modified_date_filter_value,
    modified_date_sort_value,
    output_res_filter_value,
    output_res_sort_value,
    reason_foreground,
    rotate_icon_name,
    size_unit_desc,
    subtitle_count,
    vr_info_sort_key,
    vr_info_text,
)
from src.gui.table.table_column_styles import (
    FONT_MONO,
    FONT_MONO_BOLD,
    FONT_PATH,
    fg_after_size,
    fg_est_encode_time,
    fg_keyframe,
    fg_saved_per_min,
    fg_saved_size,
    font_output_res,
    font_saved_per_min,
    font_saved_size,
)
from src.gui.table.table_tooltips import (
    format_est_encode_time_tooltip,
    format_saved_per_min_tooltip,
)

DEFAULT_HEADER_CONFIG: ClassifierConfig = ClassifierConfig()

ALIGN_LEFT: int = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
ALIGN_CENTER: int = int(Qt.AlignmentFlag.AlignCenter)
ALIGN_RIGHT: int = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

ENCODE_STATE_LABELS: tuple[str, ...] = (
    STATUS_ENCODE_TARGET,
    STATUS_PENDING,
    STATUS_RUNNING,
    STATUS_RUNNING_PAUSED,
    STATUS_DONE,
    DONE_SURGE_BADGE,
    STATUS_DISCARDED,
    STATUS_FAILED,
    STATUS_SKIPPED,
    STATUS_REPLACE_PENDING,
)

# - 인코딩 상태 열 정렬 순위: 처리 중 문제와 진행 상태를 먼저 보여 주고 대상은 뒤에 두는 사용자 결정 순서
# - 표기가 없는 행(인코딩 대상이 아닌 행)은 빈칸 정렬 값(None)으로 두어 정렬 방향과 무관하게 마지막에 놓임
ENCODE_STATE_SORT_ORDER: tuple[str, ...] = (
    STATUS_REPLACE_PENDING,
    STATUS_FAILED,
    DONE_SURGE_BADGE,
    STATUS_RUNNING,
    STATUS_RUNNING_PAUSED,
    STATUS_PENDING,
    STATUS_DONE,
    STATUS_DISCARDED,
    STATUS_SKIPPED,
    STATUS_ENCODE_TARGET,
    PREVIOUS_DISCARD_LABEL,
)
ENCODE_STATE_SORT_RANK: dict[str, int] = {
    label: rank for rank, label in enumerate(ENCODE_STATE_SORT_ORDER)
}

_ZONE_SORT_RANK: dict[QualityZone, int] = QUALITY_ZONE_SORT_RANK

QUALITY_VALUE_FILTER_STEP: float = 0.1


def _num_spec(
    col: int,
    unit: str,
    decimals: int,
    step: float,
    bucket_kind: NumericBucketKind,
    *,
    nullable_label: str = "",
) -> ColumnSpec:
    return ColumnSpec(
        col, ColumnDataType.NUMBER, unit, decimals, step, nullable_label, (), bucket_kind
    )


def _static_tip(text: str) -> Callable[[ClassifierConfig], str]:
    return lambda _cfg: text


def no_filter_value(_ev: VideoEvaluation) -> None:
    """표 모델이 필터 값을 계산하지 않는 열의 자리 표시"""
    return None


@dataclass(frozen=True, slots=True)
class TableColumnDef:
    """단일 테이블 열의 헤더, 스펙, 렌더링, 정렬, 필터, 배지 동작 단일 명세"""

    col_id: int
    header: str
    spec: ColumnSpec
    tooltip_factory: Callable[[ClassifierConfig], str]
    filter_value: Callable[[VideoEvaluation], str | float | None]
    header_factory: Callable[[ClassifierConfig], str] | None = None
    display_value: Callable[[VideoEvaluation, ClassifierConfig], Any] | None = None
    sort_value: Callable[[VideoEvaluation], Any] | None = None
    badge_getter: Callable[[VideoEvaluation, ThemePalette], Any] | None = None
    icon_getter: Callable[[VideoEvaluation], str | None] | None = None
    foreground_getter: Callable[[VideoEvaluation, ThemePalette], str | None] | None = None
    align: int = ALIGN_RIGHT
    align_factory: Callable[[ClassifierConfig], int] | None = None
    font_kind: str | None = None
    font_kind_getter: Callable[[VideoEvaluation], str | None] | None = None
    numeric_format: str | None = None
    value_sort_key: Callable[[str], Any] = natural_sort_key
    full_header: str | None = None
    cell_tooltip: Callable[[VideoEvaluation], str] | None = None

    @property
    def menu_title(self) -> str:
        """열 표시 메뉴, 필터 팝오버, CSV 헤더에 쓰는 풀네임 반환"""
        return self.full_header or self.header


def _make_size_column(
    col_id: int,
    label_id: ColumnId,
    bucket_kind: NumericBucketKind,
    tooltip_prefix: str,
    value_getter: Callable[[VideoEvaluation], float],
    decimals_getter: Callable[[DisplayConfig], int],
    *,
    cell_tooltip: Callable[[VideoEvaluation], str],
    signed: bool = False,
    foreground_getter: Callable[[VideoEvaluation, ThemePalette], str | None]
    | None = None,
    font_kind: str = FONT_MONO,
    font_kind_getter: Callable[[VideoEvaluation], str | None] | None = None,
) -> TableColumnDef:
    base_header = COLUMN_LABELS[label_id].full
    return TableColumnDef(
        col_id=col_id,
        header=base_header,
        spec=_num_spec(col_id, "MB", 2, 5.0, bucket_kind),
        tooltip_factory=lambda cfg: (
            f"{tooltip_prefix}단위: {size_unit_desc(cfg.display.size_unit)})"
        ),
        cell_tooltip=cell_tooltip,
        filter_value=lambda ev: float(value_getter(ev)),
        header_factory=lambda cfg: format_size_header(
            base_header, cfg.display.size_unit
        ),
        display_value=lambda ev, cfg: format_size_mb(
            value_getter(ev),
            decimals_getter(cfg.display),
            unit=cfg.display.size_unit,
            signed=signed,
        ),
        foreground_getter=foreground_getter,
        font_kind=font_kind,
        font_kind_getter=font_kind_getter,
    )


COL_DEFS: tuple[TableColumnDef, ...] = (
    TableColumnDef(
        col_id=0,
        header=COLUMN_LABELS[ColumnId.NAME].full,
        spec=ColumnSpec(0, ColumnDataType.TEXT),
        tooltip_factory=_static_tip("파일 이름입니다."),
        display_value=lambda ev, _cfg: to_display_filename(ev.video.filename),
        filter_value=lambda ev: ev.video.filename,
        sort_value=lambda ev: WindowsNameOrder(ev.video.filename),
        align=ALIGN_LEFT,
        align_factory=lambda cfg: (
            ALIGN_RIGHT if cfg.display.filename_align == "right" else ALIGN_LEFT
        ),
        font_kind=FONT_PATH,
    ),
    TableColumnDef(
        col_id=1,
        header=COLUMN_LABELS[ColumnId.WIDTH].full,
        spec=_num_spec(1, "px", 0, 10.0, NumericBucketKind.WIDTH),
        tooltip_factory=_static_tip("회전 보정이 반영된 너비입니다. (px)"),
        cell_tooltip=width_cell_tip,
        filter_value=lambda ev: float(ev.video.width),
        font_kind=FONT_MONO,
        numeric_format=".0f",
    ),
    TableColumnDef(
        col_id=2,
        header=COLUMN_LABELS[ColumnId.HEIGHT].full,
        spec=_num_spec(2, "px", 0, 10.0, NumericBucketKind.HEIGHT),
        tooltip_factory=_static_tip("회전 보정이 반영된 높이입니다. (px)"),
        cell_tooltip=height_cell_tip,
        filter_value=lambda ev: float(ev.video.height),
        font_kind=FONT_MONO,
        numeric_format=".0f",
    ),
    TableColumnDef(
        col_id=3,
        header=COLUMN_LABELS[ColumnId.ROTATE].full,
        spec=ColumnSpec(3, ColumnDataType.CATEGORY),
        tooltip_factory=_static_tip(
            "컨테이너 무관 시계 방향 기준으로 정규화된 회전 각도입니다. (°)"
        ),
        cell_tooltip=rotate_cell_tip,
        filter_value=format_rotate_text,
        sort_value=lambda ev: ev.video.rotate_type,
        icon_getter=rotate_icon_name,
        foreground_getter=fg_rotate,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=4,
        header=COLUMN_LABELS[ColumnId.CODEC].full,
        spec=ColumnSpec(4, ColumnDataType.CATEGORY),
        tooltip_factory=_static_tip("영상의 인코딩 코덱입니다."),
        cell_tooltip=codec_cell_tip,
        filter_value=lambda ev: ev.video.codec,
        sort_value=lambda ev: ev.video.codec.lower(),
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=5,
        header=COLUMN_LABELS[ColumnId.FPS].full,
        spec=_num_spec(5, "fps", 2, 1.0, NumericBucketKind.FPS),
        tooltip_factory=_static_tip("영상의 초당 프레임 수입니다."),
        cell_tooltip=fps_cell_tip,
        filter_value=lambda ev: float(ev.video.fps),
        display_value=lambda ev, cfg: format_fps(ev.video.fps, cfg.display),
        font_kind=FONT_MONO,
    ),
    TableColumnDef(
        col_id=6,
        header=COLUMN_LABELS[ColumnId.DURATION].full,
        spec=_num_spec(6, "초", 1, 10.0, NumericBucketKind.DURATION),
        tooltip_factory=_static_tip("영상의 재생 시간입니다. (HH:MM:SS)"),
        cell_tooltip=duration_cell_tip,
        filter_value=lambda ev: float(ev.video.duration),
        display_value=lambda ev, _cfg: format_duration(ev.video.duration),
    ),
    TableColumnDef(
        col_id=7,
        header=COLUMN_LABELS[ColumnId.BITRATE].short,
        full_header=COLUMN_LABELS[ColumnId.BITRATE].full,
        spec=_num_spec(7, "kbps", 0, 100.0, NumericBucketKind.BITRATE),
        tooltip_factory=_static_tip("BR(비트레이트)는 현재 영상 비트레이트입니다. (kbps)"),
        cell_tooltip=bitrate_cell_tip,
        filter_value=lambda ev: float(ev.video.vid_kbps),
        font_kind=FONT_MONO,
        numeric_format=".0f",
    ),
    TableColumnDef(
        col_id=8,
        header=COLUMN_LABELS[ColumnId.OPT_BITRATE].short,
        full_header=COLUMN_LABELS[ColumnId.OPT_BITRATE].full,
        spec=_num_spec(8, "kbps", 0, 100.0, NumericBucketKind.BITRATE),
        tooltip_factory=_static_tip(
            "최적 BR(최적 비트레이트)은 해상도, FPS, 코덱을 반영한 화질 기준값 수준의 기준 비트레이트입니다. (kbps)"
        ),
        cell_tooltip=optimal_bitrate_cell_tip,
        filter_value=lambda ev: float(ev.optimal_kbps),
        font_kind=FONT_MONO,
        numeric_format=".0f",
    ),
    TableColumnDef(
        col_id=9,
        header=COLUMN_LABELS[ColumnId.RATIO].short,
        full_header=COLUMN_LABELS[ColumnId.RATIO].full,
        spec=_num_spec(9, "배", 2, 0.1, NumericBucketKind.RATIO),
        tooltip_factory=_static_tip("BR 비율(비트레이트 비율)은 최적 비트레이트 대비 현재 비트레이트 비율입니다. (배)"),
        cell_tooltip=ratio_cell_tip,
        filter_value=lambda ev: float(ev.bitrate_ratio),
        display_value=lambda ev, cfg: format_ratio(ev.bitrate_ratio, cfg.display),
        font_kind=FONT_MONO,
    ),
    TableColumnDef(
        col_id=10,
        header=COLUMN_LABELS[ColumnId.TARGET_RATIO].short,
        full_header=COLUMN_LABELS[ColumnId.TARGET_RATIO].full,
        spec=_num_spec(10, "배", 2, 0.1, NumericBucketKind.TARGET_RATIO),
        tooltip_factory=_static_tip(
            "출력 BR 비율은 목표 인코딩 코덱 기준 최적 비트레이트 대비 현재 비트레이트 비율입니다. 과화질 판정과 예상 용량에 쓰입니다. (배)"
        ),
        cell_tooltip=target_ratio_cell_tip,
        filter_value=lambda ev: float(ev.target_bitrate_ratio),
        display_value=lambda ev, cfg: format_ratio(ev.target_bitrate_ratio, cfg.display),
        font_kind=FONT_MONO,
    ),
    TableColumnDef(
        col_id=11,
        header=COLUMN_LABELS[ColumnId.ZONE].full,
        spec=ColumnSpec(
            11, ColumnDataType.ENUM, preset_values=tuple(z.value for z in reversed(QualityZone))
        ),
        tooltip_factory=lambda cfg: format_quality_zone_tooltip(cfg.thresholds),
        cell_tooltip=zone_cell_tip,
        filter_value=lambda ev: ev.quality_zone.value,
        sort_value=lambda ev: _ZONE_SORT_RANK.get(ev.quality_zone, 0),
        badge_getter=lambda ev, p: BADGE_BY_ZONE[ev.quality_zone](p),
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=12,
        header=COLUMN_LABELS[ColumnId.KEYFRAME].short,
        full_header=COLUMN_LABELS[ColumnId.KEYFRAME].full,
        spec=_num_spec(
            12, "초", 2, 0.5, NumericBucketKind.KEYFRAME, nullable_label=LABEL_UNMEASURED
        ),
        tooltip_factory=lambda cfg: format_keyframe_tooltip(cfg.thresholds),
        cell_tooltip=keyframe_cell_tip,
        filter_value=keyframe_filter_value,
        display_value=format_keyframe_display,
        sort_value=lambda ev: (
            ev.video.keyframe_interval if ev.video.keyframe_interval is not None else -1.0
        ),
        icon_getter=keyframe_icon_name,
        foreground_getter=fg_keyframe,
        align=ALIGN_CENTER,
    ),
    _make_size_column(
        13,
        ColumnId.SIZE,
        NumericBucketKind.SIZE,
        "현재 용량 (",
        lambda ev: ev.video.vid_size_MB,
        lambda d: d.size_decimals,
        cell_tooltip=size_cell_tip,
    ),
    _make_size_column(
        14,
        ColumnId.AFTER_SIZE,
        NumericBucketKind.SIZE,
        "인코딩 후 예상 용량 (원본 보존 행은 인코딩을 가정한 참고값, ",
        lambda ev: ev.preview_after_mb,
        lambda d: d.after_size_decimals,
        cell_tooltip=after_size_cell_tip,
        foreground_getter=fg_after_size,
    ),
    _make_size_column(
        15,
        ColumnId.SAVED_SIZE,
        NumericBucketKind.SAVED_SIZE,
        "인코딩 후 예상 절약 (+: 절약, -: 키프레임 인코딩에 따른 용량 증가, 원본 보존 행 회색 일반체는 인코딩을 가정한 참고값, ",
        lambda ev: ev.preview_delta_mb,
        lambda d: d.saved_size_decimals,
        cell_tooltip=saved_size_cell_tip,
        signed=True,
        foreground_getter=fg_saved_size,
        font_kind_getter=font_saved_size,
    ),
    TableColumnDef(
        col_id=16,
        header=COLUMN_LABELS[ColumnId.SAVED_PER_MIN].full,
        spec=_num_spec(16, "MB/분", 2, 1.0, NumericBucketKind.SAVED_PER_MIN),
        tooltip_factory=format_saved_per_min_tooltip,
        cell_tooltip=saved_per_min_cell_tip,
        filter_value=lambda ev: float(ev.preview_mb_per_min),
        display_value=format_saved_per_min_display,
        foreground_getter=fg_saved_per_min,
        font_kind=FONT_MONO,
        font_kind_getter=font_saved_per_min,
    ),
    TableColumnDef(
        col_id=17,
        header=COLUMN_LABELS[ColumnId.EST_ENCODE_TIME].full,
        spec=_num_spec(17, "초", 1, 10.0, NumericBucketKind.DURATION),
        tooltip_factory=format_est_encode_time_tooltip,
        cell_tooltip=est_encode_time_cell_tip,
        filter_value=lambda ev: float(ev.estimated_encode_sec),
        display_value=lambda ev, _cfg: format_duration(ev.estimated_encode_sec),
        foreground_getter=fg_est_encode_time,
    ),
    TableColumnDef(
        col_id=18,
        header=COLUMN_LABELS[ColumnId.OUTPUT_RES].full,
        spec=ColumnSpec(
            18, ColumnDataType.ENUM, preset_values=OUTPUT_RES_FILTER_LABELS
        ),
        tooltip_factory=_static_tip(
            "축소 인코딩 영상의 결과 해상도입니다. 자르지도 줄이지도 않으면 전체로 표시합니다."
        ),
        filter_value=output_res_filter_value,
        sort_value=output_res_sort_value,
        display_value=format_output_res_display,
        foreground_getter=fg_output_res,
        font_kind=FONT_MONO_BOLD,
        font_kind_getter=font_output_res,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=19,
        header=COLUMN_LABELS[ColumnId.ACTIVE_FRAME].full,
        spec=ColumnSpec(19, ColumnDataType.CATEGORY),
        tooltip_factory=_static_tip(
            "화질 분석으로 찾은 화면 여백을 뺀 활성 화면입니다. 여백이 없으면 전체로 표시합니다."
        ),
        filter_value=no_filter_value,
        align=ALIGN_CENTER,
        font_kind=FONT_MONO_BOLD,
    ),
    TableColumnDef(
        col_id=20,
        header=COLUMN_LABELS[ColumnId.DOWNSCALE_CANDIDATE].short,
        full_header=COLUMN_LABELS[ColumnId.DOWNSCALE_CANDIDATE].full,
        spec=ColumnSpec(20, ColumnDataType.CATEGORY),
        tooltip_factory=_static_tip(
            "화질 분석에서 화질 차이 기준을 넘는 가장 낮은 해상도 규격입니다. 후보가 없으면 유지, 유효 구간이 없으면 측정 불가입니다."
        ),
        filter_value=no_filter_value,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=21,
        header=COLUMN_LABELS[ColumnId.QUALITY_METRIC].full,
        spec=ColumnSpec(21, ColumnDataType.CATEGORY),
        tooltip_factory=_static_tip(
            "축소 후보 판정에 쓴 측정 지표입니다. VMAF를 쓸 수 없으면 SSIM (대체)로 표시합니다."
        ),
        filter_value=no_filter_value,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=22,
        header=COLUMN_LABELS[ColumnId.ACTION].full,
        spec=ColumnSpec(22, ColumnDataType.ENUM, preset_values=SMART_ACTION_LABELS),
        tooltip_factory=format_action_tooltip,
        cell_tooltip=action_cell_tip,
        filter_value=lambda ev: ev.action_label,
        badge_getter=action_badge,
        foreground_getter=action_foreground,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=23,
        header=COLUMN_LABELS[ColumnId.REASON].full,
        spec=ColumnSpec(23, ColumnDataType.ENUM, preset_values=SMART_ACTION_REASONS),
        tooltip_factory=format_reason_tooltip,
        cell_tooltip=reason_cell_tip,
        filter_value=lambda ev: ev.reason_label,
        foreground_getter=reason_foreground,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=24,
        header=COLUMN_LABELS[ColumnId.OUT_BITRATE].short,
        full_header=COLUMN_LABELS[ColumnId.OUT_BITRATE].full,
        spec=_num_spec(24, "kbps", 0, 100.0, NumericBucketKind.BITRATE),
        tooltip_factory=_static_tip(
            "출력 BR(출력 비트레이트)은 인코딩 후 출력 해상도와 목표 코덱 기준 예상 평균 비트레이트입니다. (kbps)"
        ),
        cell_tooltip=out_bitrate_cell_tip,
        filter_value=lambda ev: float(ev.target_optimal_kbps),
        font_kind=FONT_MONO,
        numeric_format=".0f",
    ),
    TableColumnDef(
        col_id=25,
        header=COLUMN_LABELS[ColumnId.ENCODE_STATE].short,
        full_header=COLUMN_LABELS[ColumnId.ENCODE_STATE].full,
        spec=ColumnSpec(25, ColumnDataType.ENUM, preset_values=ENCODE_STATE_LABELS),
        tooltip_factory=_static_tip(
            "인코딩 배치에서 이 영상의 상태입니다. 인코딩 대상은 판정이 나오면 배치 유무와 상관없이 대상으로 표시하고, "
            "인코딩 배치에 들면 그 배치의 상태를 보여 줍니다. 인코딩 대상이 아니면 비어 있습니다."
        ),
        # - 상태는 배치 진행에 따라 바뀌므로 정적 정렬 값은 두지 않고, 정렬 순위와 필터 값은 표 모델이 셀 표기로 계산
        cell_tooltip=encode_state_cell_tip,
        filter_value=no_filter_value,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=26,
        header=COLUMN_LABELS[ColumnId.FFMPEG_ARGS].short,
        full_header=COLUMN_LABELS[ColumnId.FFMPEG_ARGS].full,
        spec=ColumnSpec(26, ColumnDataType.TEXT),
        tooltip_factory=_static_tip(
            "이 영상의 예정 영상 인자입니다. 셀 툴팁에 실행할 전체 명령줄이 나옵니다."
        ),
        # - 예정 명령은 행마다 계산 비용이 있어 정렬과 필터 값은 두지 않음
        filter_value=no_filter_value,
        align=ALIGN_LEFT,
        font_kind=FONT_MONO,
    ),
    TableColumnDef(
        col_id=27,
        header=COLUMN_LABELS[ColumnId.QUALITY_VALUE].full,
        spec=_num_spec(
            27,
            "",
            QUALITY_DECIMAL_PLACES,
            QUALITY_VALUE_FILTER_STEP,
            NumericBucketKind.NONE,
            nullable_label=LABEL_NO_QUALITY_VALUE,
        ),
        tooltip_factory=lambda _cfg: format_quality_value_tooltip(),
        cell_tooltip=quality_value_cell_tip,
        filter_value=lambda ev: ev.planned_cq,
        display_value=format_quality_value_display,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=28,
        header=COLUMN_LABELS[ColumnId.AUDIO_BITRATE].short,
        full_header=COLUMN_LABELS[ColumnId.AUDIO_BITRATE].full,
        spec=_num_spec(
            28,
            "kbps",
            0,
            100.0,
            NumericBucketKind.BITRATE,
            nullable_label="오디오 비트레이트 없음",
        ),
        tooltip_factory=_static_tip(
            "오디오 BR(오디오 비트레이트)은 영상에 포함된 오디오 스트림의 합계 비트레이트입니다. "
            "단위는 kbps입니다."
        ),
        cell_tooltip=audio_bitrate_cell_tip,
        filter_value=audio_bitrate_kbps,
        display_value=format_audio_bitrate_display,
        sort_value=audio_bitrate_kbps,
        font_kind=FONT_MONO,
    ),
    TableColumnDef(
        col_id=29,
        header=COLUMN_LABELS[ColumnId.AUDIO_SHARE].short,
        full_header=COLUMN_LABELS[ColumnId.AUDIO_SHARE].full,
        spec=_num_spec(
            29,
            "%",
            AUDIO_SHARE_DECIMALS,
            1.0,
            NumericBucketKind.NONE,
            nullable_label="오디오 비율 없음",
        ),
        tooltip_factory=_static_tip(
            "오디오 %(오디오 비율)는 비디오와 오디오 비트레이트를 합한 전체 비트레이트에서 "
            "오디오가 차지하는 비율입니다. 단위는 %입니다. "
            "최적 비트레이트와 비교하는 비트레이트 비율과는 다릅니다. "
            "오디오 비트레이트를 알 수 없으면 비어 있습니다."
        ),
        cell_tooltip=audio_share_cell_tip,
        filter_value=audio_share_percent,
        display_value=format_audio_share_display,
        sort_value=audio_share_percent,
        font_kind=FONT_MONO,
    ),
    TableColumnDef(
        col_id=30,
        header=COLUMN_LABELS[ColumnId.TEN_BIT].full,
        spec=ColumnSpec(30, ColumnDataType.ENUM, preset_values=BOOL_FILTER_LABELS),
        tooltip_factory=_static_tip(
            "10비트는 영상이 10비트 이상의 색 깊이를 쓰는지 나타냅니다. 해당하면 예, 8비트이면 아니오로 표시합니다."
        ),
        cell_tooltip=ten_bit_cell_tip,
        filter_value=lambda ev: format_yes_no(ev.video.is_10bit),
        sort_value=lambda ev: 1 if ev.video.is_10bit else 0,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=31,
        header=COLUMN_LABELS[ColumnId.HDR].full,
        spec=ColumnSpec(31, ColumnDataType.ENUM, preset_values=BOOL_FILTER_LABELS),
        tooltip_factory=_static_tip(
            "HDR은 PQ나 HLG 전달 함수 또는 Dolby Vision 정보가 있는 고명암비 영상인지 나타냅니다. "
            "해당하면 예, 아니면 아니오로 표시합니다."
        ),
        cell_tooltip=hdr_cell_tip,
        filter_value=lambda ev: format_yes_no(ev.video.is_hdr),
        sort_value=lambda ev: 1 if ev.video.is_hdr else 0,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=32,
        header=COLUMN_LABELS[ColumnId.ENCODE_TAG].short,
        full_header=COLUMN_LABELS[ColumnId.ENCODE_TAG].full,
        spec=ColumnSpec(32, ColumnDataType.TEXT),
        tooltip_factory=_static_tip(
            "인코딩 태그는 이 프로그램이 인코딩한 결과임을 알리는 표시입니다. "
            "파일에 기록된 태그 키워드를 보여 주며, 태그가 없으면 비어 있습니다."
        ),
        cell_tooltip=encode_tag_cell_tip,
        filter_value=encode_keywords_text,
        sort_value=encode_tag_sort_key,
        align=ALIGN_LEFT,
    ),
    TableColumnDef(
        col_id=33,
        header=COLUMN_LABELS[ColumnId.AUDIO_CODEC].short,
        full_header=COLUMN_LABELS[ColumnId.AUDIO_CODEC].full,
        spec=ColumnSpec(33, ColumnDataType.CATEGORY),
        tooltip_factory=_static_tip(
            "영상에 포함된 오디오 스트림의 인코딩 코덱입니다. 오디오가 여러 개이면 서로 다른 코덱을 "
            "쉼표로 나열하며, 오디오가 없거나 정보를 알 수 없으면 비어 있습니다."
        ),
        cell_tooltip=audio_codec_cell_tip,
        filter_value=audio_codec_text,
        sort_value=audio_codec_sort_key,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=34,
        header=COLUMN_LABELS[ColumnId.AUDIO_TRACKS].short,
        full_header=COLUMN_LABELS[ColumnId.AUDIO_TRACKS].full,
        spec=_num_spec(
            34,
            "",
            0,
            1.0,
            NumericBucketKind.NONE,
            nullable_label="오디오 트랙 정보 없음",
        ),
        tooltip_factory=_static_tip(
            "영상에 포함된 오디오 트랙의 수입니다. 더빙이나 여러 언어를 위해 트랙이 여러 개일 수 있습니다."
        ),
        cell_tooltip=audio_track_cell_tip,
        filter_value=audio_track_count,
        display_value=format_audio_track_count_display,
        font_kind=FONT_MONO,
    ),
    TableColumnDef(
        col_id=35,
        header=COLUMN_LABELS[ColumnId.SUBTITLE_COUNT].short,
        full_header=COLUMN_LABELS[ColumnId.SUBTITLE_COUNT].full,
        spec=_num_spec(
            35,
            "",
            0,
            1.0,
            NumericBucketKind.NONE,
            nullable_label="자막 정보 없음",
        ),
        tooltip_factory=_static_tip(
            "영상 파일 안에 포함된 자막 트랙의 수입니다. 자막이 없으면 0으로 표시합니다."
        ),
        cell_tooltip=subtitle_cell_tip,
        filter_value=subtitle_count,
        display_value=format_subtitle_count_display,
        font_kind=FONT_MONO,
    ),
    TableColumnDef(
        col_id=36,
        header=COLUMN_LABELS[ColumnId.ATTACHMENT_COUNT].short,
        full_header=COLUMN_LABELS[ColumnId.ATTACHMENT_COUNT].full,
        spec=_num_spec(
            36,
            "",
            0,
            1.0,
            NumericBucketKind.NONE,
            nullable_label="첨부 정보 없음",
        ),
        tooltip_factory=_static_tip(ATTACHMENT_EXPLANATION),
        cell_tooltip=attachment_cell_tip,
        filter_value=attachment_count,
        display_value=format_attachment_count_display,
        font_kind=FONT_MONO,
    ),
    TableColumnDef(
        col_id=37,
        header=COLUMN_LABELS[ColumnId.COVER_IMAGE].short,
        full_header=COLUMN_LABELS[ColumnId.COVER_IMAGE].full,
        spec=ColumnSpec(37, ColumnDataType.ENUM, preset_values=BOOL_FILTER_LABELS),
        tooltip_factory=_static_tip(
            "영상 파일에 표지 이미지가 내장되어 있는지 나타냅니다. 앨범 커버처럼 영상 스트림과 별도로 들어 있는 "
            "이미지가 있으면 예, 없으면 아니오로 표시합니다."
        ),
        cell_tooltip=cover_image_cell_tip,
        filter_value=cover_image_filter_value,
        display_value=cover_image_display,
        sort_value=cover_image_sort_key,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=38,
        header=COLUMN_LABELS[ColumnId.INTERLACED].short,
        full_header=COLUMN_LABELS[ColumnId.INTERLACED].full,
        spec=ColumnSpec(38, ColumnDataType.ENUM, preset_values=BOOL_FILTER_LABELS),
        tooltip_factory=_static_tip(
            "영상이 인터레이스 방식인지 나타냅니다. 인터레이스는 한 화면을 홀수 줄과 짝수 줄로 나누어 "
            "번갈아 표시하는 방식이며, 해당하면 예, 아니오로 표시합니다."
        ),
        cell_tooltip=interlaced_cell_tip,
        filter_value=interlaced_filter_value,
        display_value=interlaced_display,
        sort_value=interlaced_sort_key,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=39,
        header=COLUMN_LABELS[ColumnId.VR_INFO].short,
        full_header=COLUMN_LABELS[ColumnId.VR_INFO].full,
        spec=ColumnSpec(39, ColumnDataType.CATEGORY),
        tooltip_factory=_static_tip(
            "영상에 VR 재생용 부가 정보가 있는지 나타내며, 있는 정보의 이름을 보여 줍니다. "
            "Spherical Mapping(구면 투영)은 360도로 둘러보는 영상의 투영 방식이고, "
            "Stereo 3D(입체 3D)는 좌우나 상하에 두 시점을 담은 입체 영상 정보입니다. 정보가 없으면 비어 있습니다."
        ),
        cell_tooltip=vr_info_cell_tip,
        filter_value=vr_info_text,
        sort_value=vr_info_sort_key,
        align=ALIGN_LEFT,
    ),
    TableColumnDef(
        col_id=40,
        header=COLUMN_LABELS[ColumnId.FILE_EXT].short,
        full_header=COLUMN_LABELS[ColumnId.FILE_EXT].full,
        spec=ColumnSpec(40, ColumnDataType.CATEGORY),
        tooltip_factory=_static_tip(
            "표시된 파일 이름의 확장자입니다. 점을 빼고 대문자로 표시하며, 파일 안의 실제 내부 컨테이너 "
            "형식(FFmpeg가 읽은 값)과 다를 수 있습니다. 확장자가 없으면 비어 있습니다."
        ),
        cell_tooltip=file_ext_cell_tip,
        filter_value=file_extension,
        sort_value=file_extension_sort_key,
        align=ALIGN_CENTER,
    ),
    TableColumnDef(
        col_id=41,
        header=COLUMN_LABELS[ColumnId.MODIFIED_DATE].short,
        full_header=COLUMN_LABELS[ColumnId.MODIFIED_DATE].full,
        spec=ColumnSpec(41, ColumnDataType.TEXT),
        tooltip_factory=_static_tip(
            "파일을 마지막으로 수정한 시각입니다. 영상을 촬영하거나 저장한 날짜가 아닙니다."
        ),
        cell_tooltip=modified_date_cell_tip,
        filter_value=modified_date_filter_value,
        display_value=format_modified_date_display,
        sort_value=modified_date_sort_value,
        align=ALIGN_LEFT,
        font_kind=FONT_MONO,
    ),
)

COL_DEF_MAP: dict[int, TableColumnDef] = {d.col_id: d for d in COL_DEFS}

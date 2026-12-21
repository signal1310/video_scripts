"""열 필터의 선택 값이 현재 표기와 설정에서도 유효한지 판정하는 모듈"""

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import replace

from src.core.config import ClassifierConfig
from src.core.encode.encode_gate import DONE_SURGE_BADGE
from src.core.encode.encode_previous_discard import PREVIOUS_DISCARD_LABEL
from src.core.messages import LABEL_FULL_FRAME_CELL
from src.core.settings.ui_state import ColumnFilterSnapshot
from src.gui.table.column_filters import (
    ColumnDataType,
    ColumnFilterRule,
    ColumnSpec,
    rule_to_snapshot,
    snapshot_to_rule,
)
from src.gui.table.frame_analysis_columns import (
    ACTIVE_FRAME_COLUMN,
    ACTIVE_FRAME_FAILED_TEXT,
    ACTIVE_FRAME_FULL_TEXT,
    ACTIVE_FRAME_HDR_TEXT,
    ACTIVE_FRAME_KEEP_FULL_TEXT,
    ACTIVE_FRAME_MARGINS_VARY_TEXT,
    ACTIVE_FRAME_VR_TEXT,
    CROP_REVIEW_TEXT,
    DOWNSCALE_CANDIDATE_COLUMN,
    DOWNSCALE_CANDIDATE_VALUE_SET,
    QUALITY_METRIC_COLUMN,
    QUALITY_METRIC_VALUE_SET,
)
from src.gui.table.numeric_buckets import NumericBucketKind, build_numeric_buckets
from src.gui.table.table_columns import COL_DEF_MAP, ENCODE_STATE_LABELS, no_filter_value
from src.gui.table.table_model import VideoTableModel

logger = logging.getLogger(__name__)

# - 표 모델이 필터 값을 계산하지 않는 열. 값이 데이터에서 오므로 사라진 선택 값을 따질 수 없고,
#   표시 값 집합을 아는 열은 _COLUMN_VALUE_MATCHERS 가 따로 판정
_COLS_WITHOUT_FILTER_VALUE: frozenset[int] = frozenset(
    col for col, col_def in COL_DEF_MAP.items() if col_def.filter_value is no_filter_value
)
# - 활성 화면 크기 표기(예: 1920x800). 분석 결과가 있으면 닫힌 문구나 크기 표기만 표시 값이 됨
_ACTIVE_FRAME_SIZE_PATTERN: re.Pattern[str] = re.compile(r"\d+x\d+")
# - 여백 확인 필요는 크기와 함께 쓰는 추가 값이라 복원 때 버리지 않고 유효한 값으로 봄
# - 전체 화면 유지 문구는 잘라내기 설정이 켜져 있을 때만 표시 값이 되므로 판정 때 설정을 함께 봄
_ACTIVE_FRAME_VALUE_SET: frozenset[str] = frozenset(
    {
        "",
        ACTIVE_FRAME_FULL_TEXT,
        ACTIVE_FRAME_VR_TEXT,
        ACTIVE_FRAME_FAILED_TEXT,
        ACTIVE_FRAME_HDR_TEXT,
        CROP_REVIEW_TEXT,
        ACTIVE_FRAME_MARGINS_VARY_TEXT,
    }
)
# - 인코딩 상태 열의 표시 값: 상태 문구, 급증 완료 주의 배지, 이전 폐기 문구, 인코딩 대상, 인코딩 대상이 아닐 때의 빈 값
_ENCODE_STATE_VALUE_SET: frozenset[str] = frozenset(
    {"", *ENCODE_STATE_LABELS, DONE_SURGE_BADGE, PREVIOUS_DISCARD_LABEL}
)
# - 예전 표기를 새 표기로 옮겨 저장 필터가 표를 비우지 않게 하는 열별 대응표. 원본 그대로를 뜻하던
#   `-`는 지금 `전체` 셀 문구와 같은 값을 가리키므로 복원 때 옮김
_LEGACY_VALUE_RENAMES: dict[int, dict[str, str]] = {
    VideoTableModel.COL_OUTPUT_RES: {"-": LABEL_FULL_FRAME_CELL},
    ACTIVE_FRAME_COLUMN: {"-": LABEL_FULL_FRAME_CELL},
}


def _rename_legacy_value(col: int, value: str) -> str:
    """열의 예전 표기 값을 현재 표기로 옮김, 대응이 없으면 그대로"""
    return _LEGACY_VALUE_RENAMES.get(col, {}).get(value, value)


def _is_active_frame_value(value: str, config: ClassifierConfig | None) -> bool:
    """활성 화면 열의 현재 표시 값인지: 닫힌 문구이거나 가로x세로 표기

    - 전체 화면 유지 문구는 잘라내기 설정이 켜져 있을 때만 표시 값이 되므로, 꺼져 있으면 버림
    - 설정을 모르는 복원 시점에는 기본값(켜짐)으로 보아 값을 남김
    """
    if value == ACTIVE_FRAME_KEEP_FULL_TEXT:
        return config is None or config.encode.crop_black_bars
    return value in _ACTIVE_FRAME_VALUE_SET or (
        _ACTIVE_FRAME_SIZE_PATTERN.fullmatch(value) is not None
    )


def _contains(values: frozenset[str]) -> Callable[[str, ClassifierConfig | None], bool]:
    """닫힌 값 집합에 드는지 판정하는 함수(설정을 보지 않는 열)"""

    def matcher(value: str, _config: ClassifierConfig | None) -> bool:
        return value in values

    return matcher


# - 필터 값이 분석 결과에서 오지만 표시 값 집합은 정해진 열의 값 판정. 없는 열은 정리하지 않음
_COLUMN_VALUE_MATCHERS: dict[int, Callable[[str, ClassifierConfig | None], bool]] = {
    ACTIVE_FRAME_COLUMN: _is_active_frame_value,
    DOWNSCALE_CANDIDATE_COLUMN: _contains(DOWNSCALE_CANDIDATE_VALUE_SET),
    QUALITY_METRIC_COLUMN: _contains(QUALITY_METRIC_VALUE_SET),
    VideoTableModel.COL_ENCODE_STATE: _contains(_ENCODE_STATE_VALUE_SET),
}


def prune_stale_values(
    snapshot: ColumnFilterSnapshot,
    col: int,
    config: ClassifierConfig | None,
) -> ColumnFilterSnapshot | None:
    """열의 닫힌 값 집합에 없는 선택 값을 버린 스냅샷, 남는 조건이 없으면 None

    - 표기가 바뀐 예전 값은 현재 표기로 옮기고, 사라진 값은 옮기지 않고 버림
    - 열거형 열은 스펙의 값 집합으로 판정
    - 필터 값을 계산하지 않는 열은 표시 값 집합을 따로 정의한 열(활성 화면, 축소 후보, 측정 지표, 인코딩 상태)만 판정
    - 활성 화면 열의 전체 화면 유지 문구는 잘라내기 설정이 꺼져 있으면 표시되지 않으므로 그 값도 버림
    - 수치형 열의 구간 키는 설정에서 만들어지므로 현재 설정의 버킷 키 집합으로 판정
    - 구간 키를 모두 버려도 수치 범위나 미측정 포함 여부가 남아 있으면 선택 값만 지움
    - 문자열, 범주형 열은 값이 데이터에서 오므로 그대로 둠
    """
    spec = VideoTableModel.get_column_spec(col)
    if snapshot.selected_values is None:
        return snapshot
    is_displayed = _display_value_predicate(col, spec, config)
    if is_displayed is None:
        return snapshot
    renamed = tuple(_rename_legacy_value(col, value) for value in snapshot.selected_values)
    kept = tuple(value for value in renamed if is_displayed(value))
    if kept == snapshot.selected_values:
        return snapshot
    if not kept:
        # - 구간 키만 버리고, 함께 저장된 수치 조건은 남겨 필터가 통째로 사라지지 않게 함
        if _has_numeric_constraint(snapshot):
            return replace(snapshot, selected_values=None)
        return None
    return replace(snapshot, selected_values=kept)


def prune_stale_filter_rules(
    rules: Mapping[int, ColumnFilterRule],
    config: ClassifierConfig | None,
) -> dict[int, ColumnFilterRule]:
    """활성 열 필터에서 사라진 선택 값을 버린 규칙 맵, 남는 조건이 없는 열은 빠짐

    - 설정이 바뀌면 수치 구간 키가 새로 만들어지므로, 남겨 둔 키가 사라져 표가 비는 것을 막음
    """
    pruned: dict[int, ColumnFilterRule] = {}
    changed: list[int] = []
    for col, rule in rules.items():
        snapshot = rule_to_snapshot(rule)
        kept = prune_stale_values(snapshot, col, config)
        if kept != snapshot:
            changed.append(col)
        if kept is not None:
            pruned[col] = rule if kept == snapshot else snapshot_to_rule(kept)
    if changed:
        logger.info(
            "설정이 바뀌어 활성 열 필터의 사라진 선택 값을 버렸습니다: %s",
            ", ".join(COL_DEF_MAP[col].full_header or COL_DEF_MAP[col].header for col in changed),
        )
    return pruned


def _display_value_predicate(
    col: int, spec: ColumnSpec, config: ClassifierConfig | None
) -> Callable[[str], bool] | None:
    """선택 값이 지금도 열에 표시될 수 있는 값인지 판정하는 함수, 판정할 수 없는 열은 None"""
    matcher = _COLUMN_VALUE_MATCHERS.get(col)
    if matcher is not None:
        return lambda value: matcher(value, config)
    if col in _COLS_WITHOUT_FILTER_VALUE:
        return None
    allowed = _closed_value_set(spec, config)
    if not allowed:
        return None
    return lambda value: value in allowed


def _has_numeric_constraint(snapshot: ColumnFilterSnapshot) -> bool:
    """선택 값과 별개로 남는 수치 조건이 있는지"""
    return (
        snapshot.min_value is not None
        or snapshot.max_value is not None
        or snapshot.null_only
        or snapshot.include_null_only
        or not snapshot.include_null
    )


def _closed_value_set(spec: ColumnSpec, config: ClassifierConfig | None) -> frozenset[str]:
    """열의 선택 가능한 값 집합, 값 집합이 정해지지 않은 열은 빈 집합"""
    if spec.data_type is ColumnDataType.ENUM:
        # - 값이 없는 행의 필터 선택지가 빈 문자열이므로 닫힌 값 집합에 포함함
        return frozenset((*spec.preset_values, ""))
    if spec.data_type is ColumnDataType.NUMBER and spec.bucket_kind is not NumericBucketKind.NONE:
        return frozenset(bucket.key for bucket in build_numeric_buckets(spec.bucket_kind, config))
    return frozenset()

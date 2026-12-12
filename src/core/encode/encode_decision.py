"""인코딩 결정 단계별 구조화 기록: 단계, 결과, 원인 코드와 근거 값

- 기록은 항목 한 건의 처리 중에만 만들고, 최종 상태와 같은 갱신으로 저장함
- 파일 경로, 파일 이름, 예외 메시지, FFmpeg 출력은 담지 않고 숫자, 참/거짓, 짧은 코드만 담음
- 저장 형식은 JSON 문자열이며, 읽을 때 깨진 항목은 예외 없이 건너뜀
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast

from src.core.encode.encode_gate import GateVerdict
from src.core.encode.encode_progress import EarlyStopHit

# - 결정 단계(PLAN 4.1절). 저장 값이므로 바꾸지 않음
STAGE_PRECHECK: str = "precheck"
STAGE_QUALITY_TRIAL: str = "quality_trial"
STAGE_SIZE_TRIAL: str = "size_trial"
STAGE_MAIN_ENCODE: str = "main_encode"
STAGE_POST_CHECK: str = "post_check"
STAGE_PLACEMENT: str = "placement"

# - 단계 결과 코드
RESULT_OK: str = "ok"
RESULT_SKIP: str = "skip"
RESULT_FAIL: str = "fail"
RESULT_DISCARD: str = "discard"
RESULT_RETRY: str = "retry"
RESULT_PENDING: str = "pending"

# - 판정과 사전 검사 사유
CAUSE_SOURCE_CHANGED: str = "source_changed"
CAUSE_SOURCE_CONTENT_CHANGED: str = "source_content_changed"
CAUSE_ARGS_CHANGED: str = "args_changed"
CAUSE_NO_DISK_SPACE: str = "no_disk_space"
CAUSE_NO_PRIMARY_VIDEO: str = "no_primary_video"
CAUSE_INTERLACED: str = "interlaced"
CAUSE_NAME_EXISTS: str = "name_exists"
CAUSE_ARCHIVE_EXISTS: str = "archive_exists"
CAUSE_PART_LEFT: str = "part_left"
CAUSE_PATH_IN_USE: str = "path_in_use"

# - 화질 시험
CAUSE_QUALITY_TUNED: str = "quality_tuned"
METRIC_VMAF: str = "vmaf"
METRIC_SSIM: str = "ssim"
METRIC_NONE: str = "none"

# - 크기 시험
CAUSE_SIZE_OK: str = "within_discard"
CAUSE_SIZE_EXCEEDS: str = "exceeds_discard"
CAUSE_SIZE_INCOMPLETE: str = "incomplete_prediction"

# - 본 인코딩
CAUSE_DECODE_FALLBACK: str = "decode_fallback"
CAUSE_EARLY_STOP: str = "early_stop"
CAUSE_ENCODE_FAILED: str = "encode_failed"

# - 사후 검사와 배치
CAUSE_TAG_WRITE_FAILED: str = "tag_write_failed"
CAUSE_PLACED: str = "placed"
CAUSE_REPLACE_PENDING: str = "replace_pending"
CAUSE_REPLACE_FORFEITED: str = "replace_forfeited"
CAUSE_DISCARDED_BY_USER: str = "discarded_by_user"
CAUSE_TRANSFORM_SURGE: str = "transform_size_surge"

# - 근거 값으로 허용하는 JSON 스칼라. 경로와 자유 문장은 넣지 않음
DecisionValue = int | float | bool | str

_ENTRY_KEYS: frozenset[str] = frozenset({"stage", "result", "cause", "values"})


@dataclass(frozen=True, slots=True)
class DecisionRecord:
    """결정 한 건: 단계, 결과, 원인 코드와 근거 값

    - values의 키는 고정된 짧은 이름이고 값은 숫자, 참/거짓, 짧은 코드만 허용
    """

    stage: str
    result: str
    cause: str = ""
    values: Mapping[str, DecisionValue] = field(default_factory=dict)


def decision(
    stage: str,
    result: str,
    cause: str = "",
    values: Mapping[str, DecisionValue] | None = None,
) -> DecisionRecord:
    """근거 값이 없는 기록을 빈 사전으로 만들어 반환"""
    return DecisionRecord(stage=stage, result=result, cause=cause, values={} if values is None else dict(values))


def main_encode_early_stop(hit: EarlyStopHit, margin: float) -> DecisionRecord:
    """조기 중단의 진행 비율, 추정 크기와 판정 여유 배수를 기록"""
    return decision(
        STAGE_MAIN_ENCODE, RESULT_DISCARD, CAUSE_EARLY_STOP,
        {"progress": hit.progress, "estimate_bytes": hit.estimate_bytes, "margin": margin},
    )


def gate_result(verdict: GateVerdict) -> str:
    """사후 게이트 판정을 결정 기록 결과 코드로 바꿈"""
    if verdict in (GateVerdict.PASS, GateVerdict.PASS_SURGE):
        return RESULT_OK
    if verdict is GateVerdict.DISCARD_LARGER:
        return RESULT_DISCARD
    return RESULT_FAIL


def gate_values(
    *,
    source_size: int,
    output_bytes: int,
    stream_count: int | None,
    expected_streams: int,
    tag_exempt: bool,
) -> dict[str, DecisionValue]:
    """사후 검사 기록의 근거 값: 결과 크기와 원본 대비 비율, 스트림 수와 기대 수, 태그 면제 여부"""
    values: dict[str, DecisionValue] = {
        "output_bytes": output_bytes,
        "expected_streams": expected_streams,
        "tag_exempt": tag_exempt,
    }
    if source_size > 0:
        values["ratio"] = output_bytes / source_size
    if stream_count is not None:
        values["streams"] = stream_count
    return values


def decisions_to_json(records: Sequence[DecisionRecord] | None) -> str:
    """결정 기록 목록을 저장용 JSON 문자열로 바꿈. 순서와 값 형식을 유지"""
    payload = [
        {"stage": record.stage, "result": record.result, "cause": record.cause, "values": dict(record.values)}
        for record in records or ()
    ]
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


def decisions_from_json(text: str | None) -> list[DecisionRecord]:
    """저장된 JSON 문자열을 결정 기록 목록으로 바꿈

    - None, 빈 문자열, 깨진 JSON, 목록이 아닌 값은 빈 목록
    - 항목에 알 수 없는 키나 빠진 필수 키가 있거나 값 형식이 틀리면 그 항목만 건너뜀
    """
    if not text:
        return []
    try:
        raw: object = json.loads(text)
    except (TypeError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    records: list[DecisionRecord] = []
    for entry in cast("list[object]", raw):
        record = _record_from_entry(entry)
        if record is not None:
            records.append(record)
    return records


def appended_decisions_json(existing: str | None, *records: DecisionRecord) -> str:
    """기존 저장 문자열 뒤에 결정 기록을 덧붙인 JSON 문자열. 기존 항목은 순서대로 유지"""
    return decisions_to_json([*decisions_from_json(existing), *records])


def _record_from_entry(entry: object) -> DecisionRecord | None:
    """JSON 항목 하나를 기록으로 바꿈. 형식이 틀리면 None"""
    if not isinstance(entry, dict):
        return None
    mapping = cast("dict[object, object]", entry)
    keys = set(mapping)
    if not keys <= _ENTRY_KEYS:
        return None
    stage = mapping.get("stage")
    result = mapping.get("result")
    cause = mapping.get("cause", "")
    values = mapping.get("values", {})
    if not isinstance(stage, str) or not isinstance(result, str) or not isinstance(cause, str):
        return None
    if not isinstance(values, dict):
        return None
    value_map = cast("dict[object, object]", values)
    if not all(isinstance(key, str) and _is_decision_value(value) for key, value in value_map.items()):
        return None
    return DecisionRecord(
        stage=stage,
        result=result,
        cause=cause,
        values=cast("dict[str, DecisionValue]", value_map),
    )


def _is_decision_value(value: object) -> bool:
    """근거 값으로 허용하는 스칼라인지. None, 목록, 사전은 허용하지 않음"""
    return isinstance(value, (bool, int, float, str))

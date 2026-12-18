"""보존 인코딩 추적 로그를 완료 시각 예측 재생 시험 도구용 패킷으로 바꾸는 수동 스크립트

- 입력은 가장 오래된 것부터 준 `encode_trace.log` 파일들(`.3`, `.2`, `.1`, 현재)
- `batch ev=start` 줄마다 배치 한 개를 열고, 그 줄의 시각을 0으로 둔 상대 시각을 적음
  (재개한 배치는 같은 배치 번호로 새 구간을 열어 시각이 다시 0에서 시작)
- 줄은 `b=` 배치 번호가 가리키는 구간에 붙이므로 앱 둘의 줄이 섞여도 배치끼리 섞이지 않음
  (두 앱이 같은 배치 번호를 동시에 쓰면 구분할 수 없고, 배치 번호가 없는 줄은 건너뜀)
- 영상 토큰은 처음 `item ev=start`가 나온 순서대로 정수 id로 바꾸고, 토큰 자체는 패킷에 넣지 않음
- 화면 값 `display_sec`은 로그에 없어 `smooth_sec`을 준비 조건으로 걸러 채움

사용 예:
    python scripts/make_eta_packet.py encode_trace.log.2 encode_trace.log.1 encode_trace.log -o packet.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.diagnostics.encode_trace_log import (
    ALLOWED_FIELD_KEYS,
    EMPTY_TOKEN,
    ENUM_FIELD_KEYS,
    ITEM_INDEX_RE,
    MAX_TOKEN_LENGTH,
    NUMERIC_FIELD_PREFIXES,
    NUMERIC_ITEM_RE,
    PLAIN_TOKEN_RE,
    TRACE_PREFIX,
)
from src.core.encode.encode_progress_estimate import estimate_ready

PACKET_VERSION: int = 1
# - 이미 사건 머리로 옮긴 필드와 영상 신원 필드(v, vN, vN_rate, vN_remain)는 값으로 옮기지 않음
_RESERVED_KEYS: frozenset[str] = frozenset({"t", "v", "stage", "ev"})
# - Unicode 십진 숫자와 밑줄을 받는 float()/int() 대신 추적 토큰이 쓰는 ASCII 숫자, 부호, 지수만 받음
_NUMERIC_TOKEN_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_POSITIVE_INT_RE = re.compile(r"^[0-9]+$")


def parse_trace_line(line: str) -> dict[str, str] | None:
    """추적 한 줄을 필드 표로 바꿈. 접두사가 없는 줄은 None"""
    text = line.rstrip("\r\n")
    if not text.startswith(TRACE_PREFIX):
        return None
    fields: dict[str, str] = {}
    for token in text[len(TRACE_PREFIX) :].split():
        key, separator, value = token.partition("=")
        if not separator or not key:
            continue
        if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        fields[key] = value
    return fields or None


def _parse_float(text: str | None) -> float | None:
    """ASCII 숫자 토큰을 실수로 바꿈. 빈 값 표식이나 숫자가 아니면 None"""
    if text is None or text == EMPTY_TOKEN:
        return None
    if _NUMERIC_TOKEN_RE.fullmatch(text) is None:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _parse_batch_id(text: str | None) -> int | None:
    """ASCII 십진수 배치 번호를 정수로 바꿈. 형식이 아니거나 너무 길면 None"""
    if text is None or len(text) > MAX_TOKEN_LENGTH or _POSITIVE_INT_RE.fullmatch(text) is None:
        return None
    return int(text)


def _is_plain_token(text: str) -> bool:
    """추적 줄이 고정 어휘로만 쓰는 짧은 ASCII 토큰인지"""
    return 0 < len(text) <= MAX_TOKEN_LENGTH and PLAIN_TOKEN_RE.fullmatch(text) is not None


def _parse_size(text: str | None) -> list[int] | None:
    """`WxH` 화소 크기를 [너비, 높이]로 바꿈. 빈 값이나 ASCII 숫자 형식이 아니면 None"""
    if text is None or text == EMPTY_TOKEN:
        return None
    width_text, separator, height_text = text.partition("x")
    if not separator:
        return None
    if _POSITIVE_INT_RE.fullmatch(width_text) is None or _POSITIVE_INT_RE.fullmatch(height_text) is None:
        return None
    try:
        width = int(width_text)
        height = int(height_text)
    except ValueError:
        return None
    if width <= 0 or height <= 0:
        return None
    return [width, height]


def _plan_item(item_id: int, fields: dict[str, str]) -> dict[str, Any]:
    """항목 시작 줄에서 계획 입력만 뽑아 재생 시험 도구의 계획 항목으로 만듦"""
    source = _parse_size(fields.get("source_res"))
    return {
        "id": item_id,
        "source_duration_sec": _parse_float(fields.get("duration_sec")) or 0.0,
        "source_width": 0 if source is None else source[0],
        "source_height": 0 if source is None else source[1],
        "fps": _parse_float(fields.get("fps")),
        "output_size": _parse_size(fields.get("output_size")),
        "crop_size": _parse_size(fields.get("crop_size")),
        "precise_tune": fields.get("precise_tune") == "1",
        "quality": _parse_float(fields.get("quality")) or 0.0,
    }


def _is_event_field(key: str) -> bool:
    """사건에 값으로 옮길 필드인지. 신원 필드와 허용 목록 밖 필드는 제외"""
    if key in _RESERVED_KEYS:
        return False
    if ITEM_INDEX_RE.fullmatch(key) is not None or NUMERIC_ITEM_RE.fullmatch(key) is not None:
        return False
    if key in ALLOWED_FIELD_KEYS:
        return True
    # - sec_<이름>, n_<상태>의 이름 부분도 고정 어휘 토큰일 때만 받아 경로 같은 키가 패킷 키로 새지 않게 함
    return key.startswith(NUMERIC_FIELD_PREFIXES) and _is_plain_token(key)


def _event_value(key: str, text: str) -> object | None:
    """필드 토큰을 수치나 고정 어휘 값으로 바꿈. 모르는 문자열이나 경로처럼 생긴 고정 어휘 값은 넣지 않음"""
    if text == EMPTY_TOKEN:
        return None
    if key in ENUM_FIELD_KEYS:
        if len(text) > MAX_TOKEN_LENGTH or PLAIN_TOKEN_RE.fullmatch(text) is None:
            return None
        return text
    return _parse_float(text)


def _display_sec(fields: dict[str, str], first_main_t: float | None) -> float | None:
    """화면 남은 초. 준비 조건을 넘을 때만 평활 값을 쓰고 아니면 None"""
    smooth = _parse_float(fields.get("smooth_sec"))
    if smooth is None:
        return None
    sec = _parse_float(fields.get("sec"))
    started = 0.0 if first_main_t is None else first_main_t
    encode_elapsed = 0.0 if sec is None else max(sec - started, 0.0)
    return smooth if estimate_ready(_parse_float(fields.get("fraction")), encode_elapsed) else None


@dataclass
class _Segment:
    """배치 구간 하나의 패킷 항목과 항목 id 표, 시작 시각, 첫 본 인코딩 시각"""

    packet: dict[str, Any]
    start_t: float
    item_ids: dict[str, int] = field(default_factory=lambda: {})
    first_main_t: float | None = None


def _row_of(
    segment: _Segment, fields: dict[str, str], stage: str, event_name: str, t: float
) -> dict[str, Any]:
    """줄 하나를 구간 기준 사건으로 바꿈. 항목 시작 줄이면 계획 항목도 구간에 더함"""
    at = round(max(t - segment.start_t, 0.0), 3)
    if stage == "main_encode" and event_name == "start" and segment.first_main_t is None:
        segment.first_main_t = at
    token = fields.get("v", EMPTY_TOKEN)
    item_id: int | None = None
    if token and token != EMPTY_TOKEN:
        item_id = segment.item_ids.get(token)
        if stage == "item" and event_name == "start" and item_id is None:
            item_id = len(segment.item_ids) + 1
            segment.item_ids[token] = item_id
            segment.packet["plan_in_submission_order"].append(_plan_item(item_id, fields))
    row: dict[str, Any] = {"t": at, "stage": stage, "event": event_name}
    if item_id is not None:
        row["id"] = item_id
    for key, text in fields.items():
        if not _is_event_field(key):
            continue
        value = _event_value(key, text)
        if value is None:
            continue
        row[key] = value
    if stage == "remaining":
        row["display_sec"] = _display_sec(fields, segment.first_main_t)
    return row


def convert_lines(lines: Iterable[str]) -> tuple[list[dict[str, Any]], int]:
    """추적 줄들을 배치별 계획과 사건으로 바꿈. 시각이 없는 줄 수를 함께 돌려줌

    - 배치 번호별로 가장 최근에 연 구간을 따로 들고 있어 앱 둘의 줄이 섞여도 배치끼리 섞이지 않음
    - 배치 번호나 단계, 사건 이름이 형식에 맞지 않는 줄은 건너뜀
    """
    batches: list[dict[str, Any]] = []
    skipped = 0
    segments: dict[int, _Segment] = {}
    for line in lines:
        fields = parse_trace_line(line)
        if fields is None:
            continue
        t = _parse_float(fields.get("t"))
        if t is None:
            skipped += 1
            continue
        batch_id = _parse_batch_id(fields.get("b"))
        stage = fields.get("stage", "")
        event_name = fields.get("ev", "")
        if batch_id is None or not _is_plain_token(stage) or not _is_plain_token(event_name):
            continue
        if stage == "batch" and event_name == "start":
            packet: dict[str, Any] = {
                "batch": batch_id,
                "plan_in_submission_order": [],
                "events": [],
            }
            batches.append(packet)
            segments[batch_id] = _Segment(packet=packet, start_t=t)
        segment = segments.get(batch_id)
        if segment is None:
            continue
        segment.packet["events"].append(_row_of(segment, fields, stage, event_name, t))
    return batches, skipped


def convert_files(paths: Sequence[str]) -> tuple[list[dict[str, Any]], int]:
    """가장 오래된 파일부터 이어 붙여 배치 목록과 건너뛴 줄 수를 냄"""
    lines: list[str] = []
    for path in paths:
        lines.extend(Path(path).read_text(encoding="utf-8", errors="replace").splitlines())
    return convert_lines(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """추적 로그를 패킷 JSON으로 쓰고 배치, 사건, 건너뛴 줄 수를 알림"""
    parser = argparse.ArgumentParser(description="보존 인코딩 추적 로그를 재생 시험 도구용 패킷 JSON으로 바꿈")
    parser.add_argument("logs", nargs="+", metavar="LOG", help="가장 오래된 파일부터 순서대로")
    parser.add_argument("-o", "--output", required=True, help="출력 패킷 JSON 경로")
    args = parser.parse_args(argv)
    batches, skipped = convert_files(args.logs)
    packet = {"version": PACKET_VERSION, "batches": batches}
    Path(args.output).write_text(json.dumps(packet, ensure_ascii=False, indent=1), encoding="utf-8")
    events = sum(len(batch["events"]) for batch in batches)
    print(f"배치 {len(batches)}개, 사건 {events}개, 시각 없는 줄 {skipped}개 건너뜀", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

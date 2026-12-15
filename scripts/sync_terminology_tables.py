"""`docs/terminology/common.md` 표 열 명세 생성, 열 ID 계약 검사와 `--write` 도구

- `DEFAULT_COL_ORDER` 순서와 `COL_INDEX_TO_ID`를 거쳐 `COLUMN_LABELS`, `COL_DEFS`를 대조함
- 생성 구간은 `<!-- BEGIN GENERATED: table-columns -->`와 종료 마커 사이뿐이며, 기존 줄바꿈을 보존함
- 기본 실행은 읽기 전용 대조이고, `--write`만 파일을 갱신함
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
from collections import Counter
from collections.abc import Sequence

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.core.messages import COLUMN_LABELS, ColumnId  # noqa: E402
from src.gui.table.column_layout_state import COL_INDEX_TO_ID  # noqa: E402
from src.gui.table.column_sizing import DEFAULT_COL_ORDER, DEFAULT_HIDDEN_COLS  # noqa: E402
from src.gui.table.table_columns import COL_DEFS  # noqa: E402

DOC_REL_PATH = "docs/terminology/common.md"
BEGIN_MARKER = "<!-- BEGIN GENERATED: table-columns -->"
END_MARKER = "<!-- END GENERATED: table-columns -->"
TABLE_HEADER: tuple[str, ...] = ("열", "full", "short", "기본 표시")
HIDDEN_LABEL = "숨김"
VISIBLE_LABEL = "표시"


def render_column_table() -> list[str]:
    """기본 열 순서대로 4열 표 줄 목록 생성

    - `열`은 short, `기본 표시`는 `DEFAULT_HIDDEN_COLS` 포함 여부로 코드에서 직접 산출함
    """
    lines = [
        f"| {TABLE_HEADER[0]} | {TABLE_HEADER[1]} | {TABLE_HEADER[2]} | {TABLE_HEADER[3]} |",
        "|---|---|---|---|",
    ]
    for col in DEFAULT_COL_ORDER:
        cid = COL_INDEX_TO_ID.get(col)
        if cid is None:
            continue
        label = COLUMN_LABELS.get(cid)
        if label is None:
            continue
        shown = HIDDEN_LABEL if col in DEFAULT_HIDDEN_COLS else VISIBLE_LABEL
        lines.append(f"| {label.short} | {label.full} | {label.short} | {shown} |")
    return lines


def _set_problems(name: str, expected: set[ColumnId], actual: set[ColumnId]) -> list[str]:
    """기대 열 ID 집합과 실제 집합의 누락/추가 문제 목록"""
    problems: list[str] = []
    missing = sorted(cid.value for cid in expected - actual)
    if missing:
        problems.append(f"{name}: 열 ID 누락 {missing}")
    extra = sorted(cid.value for cid in actual - expected)
    if extra:
        problems.append(f"{name}: 알 수 없는 열 ID {extra}")
    return problems


def column_contract_problems() -> list[str]:
    """열 ID, 라벨, 열 정의, 기본 순서, 숨김 열 사이 누락과 중복 검사"""
    ids = set(ColumnId)
    expected_indices = set(range(len(ColumnId)))
    problems = _set_problems("COLUMN_LABELS", ids, set(COLUMN_LABELS))
    problems.extend(_set_problems("COL_INDEX_TO_ID", ids, set(COL_INDEX_TO_ID.values())))
    if set(COL_INDEX_TO_ID) != expected_indices:
        problems.append(
            f"COL_INDEX_TO_ID: 열 인덱스 불일치 {sorted(set(COL_INDEX_TO_ID) ^ expected_indices)}"
        )
    def_ids = Counter(definition.col_id for definition in COL_DEFS)
    duplicate_defs = sorted(col for col, count in def_ids.items() if count > 1)
    if duplicate_defs:
        problems.append(f"COL_DEFS: 열 ID 중복 {duplicate_defs}")
    if set(def_ids) != expected_indices:
        problems.append(
            f"COL_DEFS: 열 ID 누락/추가 {sorted(set(def_ids) ^ expected_indices)}"
        )
    order_counts = Counter(DEFAULT_COL_ORDER)
    duplicate_order = sorted(col for col, count in order_counts.items() if count > 1)
    if duplicate_order:
        problems.append(f"DEFAULT_COL_ORDER: 열 ID 중복 {duplicate_order}")
    if set(order_counts) != expected_indices:
        problems.append(
            f"DEFAULT_COL_ORDER: 열 ID 누락/추가 {sorted(set(order_counts) ^ expected_indices)}"
        )
    if not expected_indices >= DEFAULT_HIDDEN_COLS:
        problems.append("DEFAULT_HIDDEN_COLS: 알 수 없는 열 인덱스")
    for definition in COL_DEFS:
        cid = COL_INDEX_TO_ID.get(definition.col_id)
        if cid is None:
            continue
        label = COLUMN_LABELS.get(cid)
        if label is None:
            continue
        if definition.header != label.short:
            problems.append(
                f"COL_DEFS[{definition.col_id}]: 헤더 '{definition.header}' != short '{label.short}'"
            )
        if definition.menu_title != label.full:
            problems.append(
                f"COL_DEFS[{definition.col_id}]: 전체 헤더 '{definition.menu_title}' != full '{label.full}'"
            )
    return problems


def _marker_indices(lines: Sequence[str]) -> tuple[int, int]:
    """생성 시작과 종료 마커의 0 기준 줄 인덱스, 마커가 정확히 하나씩 없으면 ValueError"""
    begin = [index for index, line in enumerate(lines) if line.strip() == BEGIN_MARKER]
    end = [index for index, line in enumerate(lines) if line.strip() == END_MARKER]
    if len(begin) != 1 or len(end) != 1 or begin[0] >= end[0]:
        raise ValueError(f"생성 마커가 정확히 하나씩 순서대로 없음: begin={begin}, end={end}")
    return begin[0], end[0]


def generated_region(text: str) -> tuple[int, list[str]]:
    """마커 사이 생성 구간의 첫 줄 번호(1 기준)와 줄 목록"""
    lines = text.splitlines()
    begin, end = _marker_indices(lines)
    return begin + 2, lines[begin + 1 : end]


def _detect_newline(text: str) -> str:
    """첫 줄바꿈 기준으로 문서의 줄바꿈 문자열 감지(혼합 문서도 한 가지로 유지)"""
    index = text.find("\n")
    if index > 0 and text[index - 1] == "\r":
        return "\r\n"
    return "\n"


def replace_generated_block(text: str, table_lines: Sequence[str]) -> str:
    """마커 사이만 새 표로 바꾸고 파일의 기존 줄바꿈을 보존한 문자열 반환"""
    lines = text.splitlines(keepends=True)
    begin, end = _marker_indices(lines)
    newline = _detect_newline(text)
    block = [f"{line}{newline}" for line in table_lines]
    return "".join([*lines[: begin + 1], *block, *lines[end:]])


def document_problems(text: str) -> list[str]:
    """체크인된 문서의 생성 구간을 메모리에서 만든 표와 대조한 문제 목록"""
    expected = render_column_table()
    try:
        first_line, actual = generated_region(text)
    except ValueError as exc:
        return [f"{DOC_REL_PATH}: {exc}"]
    if actual == expected:
        return []
    for offset in range(max(len(actual), len(expected))):
        actual_line = actual[offset] if offset < len(actual) else "<없음>"
        expected_line = expected[offset] if offset < len(expected) else "<없음>"
        if actual_line != expected_line:
            return [
                f"{DOC_REL_PATH}:{first_line + offset} 생성 표 불일치 "
                f"현행 {actual_line!r} != 기대 {expected_line!r}"
                " (scripts/sync_terminology_tables.py --write로 재생성)"
            ]
    return []


def read_document(path: pathlib.Path) -> str:
    """줄바꿈을 변환하지 않고 문서 읽기"""
    with path.open("r", encoding="utf-8", newline="") as handle:
        return handle.read()


def write_document(path: pathlib.Path, text: str) -> None:
    """줄바꿈을 변환하지 않고 임시 파일에 쓴 뒤 원자적으로 교체"""
    temporary = path.with_name(f"{path.name}.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    os.replace(temporary, path)


def main(argv: Sequence[str] | None = None) -> int:
    """열 계약 검사와 생성 표 대조, `--write`일 때 문서 갱신"""
    parser = argparse.ArgumentParser(description="common.md 표 열 명세 생성기")
    parser.add_argument("--write", action="store_true", help="생성 구간을 다시 씀")
    args = parser.parse_args(argv)
    document = REPO_ROOT / DOC_REL_PATH
    if not document.is_file():
        print(f"문서 없음: {DOC_REL_PATH}")
        return 1
    problems = column_contract_problems()
    text = read_document(document)
    if args.write:
        try:
            updated = replace_generated_block(text, render_column_table())
        except ValueError as exc:
            problems.append(f"{DOC_REL_PATH}: {exc}")
        else:
            if updated != text:
                write_document(document, updated)
                print(f"갱신: {DOC_REL_PATH}")
    else:
        problems.extend(document_problems(text))
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

"""정책 문서 표와 코드 계약을 대조하는 공용 Markdown/숫자 도우미

- 값을 복제하지 않고 문서 셀에서 숫자와 코드 이름만 뽑아 코드 기준 정의와 비교한다
- 표의 값 열만 읽어 실측 근거 열(4열 등)이나 과거 수치가 바뀌어도 반응하지 않는다
"""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

NUMBER_RE: re.Pattern[str] = re.compile(r"-?\d+(?:\.\d+)?")
PERCENT_RE: re.Pattern[str] = re.compile(r"(\d+)%")
CODE_SPAN_RE: re.Pattern[str] = re.compile(r"`([^`]+)`")
HEADING_RE: re.Pattern[str] = re.compile(r"^(#{1,6})\s+(.*)$")
_SEPARATOR_CELLS = {"-", ":", " "}

# - 코드 모듈에서 심볼 값을 꺼내는 해석기(모듈 점 경로, 심볼 이름) -> 값
Resolver = Callable[[str, str], Any]


@dataclass(frozen=True)
class TableRow:
    """표 데이터 행 하나의 1 기준 줄 번호와 셀 목록"""

    line_no: int
    cells: tuple[str, ...]


@dataclass(frozen=True)
class Table:
    """헤더 셀과 데이터 행 목록"""

    header: tuple[str, ...]
    rows: tuple[TableRow, ...]

    def find_rows(self, column: int, key: str) -> list[TableRow]:
        """주어진 열이 키와 정규화 비교로 같은 행 목록"""
        target = normalize_key(key)
        return [
            row
            for row in self.rows
            if column < len(row.cells) and normalize_key(row.cells[column]) == target
        ]


def split_table_row(line: str) -> list[str]:
    """`| a | b |` 표 한 줄을 셀 목록으로 분해"""
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def strip_ticks(text: str) -> str:
    """백틱을 걷어낸 문자열"""
    return text.replace("`", "").strip()


def normalize_key(text: str) -> str:
    """백틱 제거와 연속 공백 축약으로 행 키를 비교 가능한 형태로 정규화"""
    return re.sub(r"\s+", " ", strip_ticks(text))


def code_spans(text: str) -> list[str]:
    """셀 안 백틱 코드 구간 목록"""
    return CODE_SPAN_RE.findall(text)


def numbers_in(text: str) -> list[float]:
    """문자열에서 뽑은 숫자 목록(단위와 기호는 무시)"""
    return [float(match) for match in NUMBER_RE.findall(text)]


def percent_values(text: str) -> list[int]:
    """문자열의 퍼센트 표기 정수 값 목록"""
    return [int(match.group(1)) for match in PERCENT_RE.finditer(text)]


def format_number(value: int | float) -> str:
    """문서 표기와 맞춘 숫자 문자열(정수값은 소수점 없이)"""
    if isinstance(value, int):
        return str(value)
    if value.is_integer():
        return str(int(value))
    return f"{value:g}"


def format_assignment(symbol: str, value: int | float) -> str:
    """`SYMBOL = 값` 형태의 대입 표기"""
    return f"{symbol} = {format_number(value)}"


def _heading(line: str) -> tuple[int, str] | None:
    """Markdown 헤딩이면 (레벨, 제목), 아니면 None"""
    match = HEADING_RE.match(line)
    if match is None:
        return None
    return len(match.group(1)), match.group(2).strip()


def find_section(text: str, title: str) -> tuple[list[str], int]:
    """제목으로 시작하는 첫 헤딩 뒤 본문 줄 목록과 첫 본문 줄 번호(1 기준)"""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        parts = _heading(line)
        if parts is None:
            continue
        level, heading = parts
        if not heading.startswith(title):
            continue
        body: list[str] = []
        cursor = index + 1
        while cursor < len(lines):
            nested = _heading(lines[cursor])
            if nested is not None and nested[0] <= level:
                break
            body.append(lines[cursor])
            cursor += 1
        return body, index + 2
    raise ValueError(f"절을 찾을 수 없음: {title}")


def find_table(section_lines: Sequence[str], first_line_no: int, headers: Sequence[str]) -> Table:
    """본문에서 헤더가 일치하는 첫 표를 행 줄 번호와 함께 반환"""
    index = 0
    while index < len(section_lines):
        if not section_lines[index].strip().startswith("|"):
            index += 1
            continue
        block: list[tuple[int, str]] = []
        while index < len(section_lines) and section_lines[index].strip().startswith("|"):
            block.append((first_line_no + index, section_lines[index]))
            index += 1
        header = tuple(split_table_row(block[0][1]))
        if header != tuple(headers):
            continue
        rows: list[TableRow] = []
        for line_no, line in block[2:]:
            cells = tuple(split_table_row(line))
            if all(set(cell) <= _SEPARATOR_CELLS for cell in cells):
                continue
            rows.append(TableRow(line_no=line_no, cells=cells))
        return Table(header=header, rows=tuple(rows))
    raise ValueError(f"표를 찾을 수 없음: {' | '.join(headers)}")


def find_single_row(
    problems: list[str],
    table: Table,
    column: int,
    key: str,
    doc_path: str,
    contract_id: str,
) -> TableRow | None:
    """키로 행 하나를 찾고 누락/중복을 문서 경로와 계약 id를 붙여 남김"""
    matches = table.find_rows(column, key)
    if not matches:
        problems.append(f"{doc_path} ({contract_id}): 행 누락 '{key}'")
        return None
    if len(matches) > 1:
        lines = [row.line_no for row in matches]
        problems.append(f"{doc_path} ({contract_id}): 행 중복 '{key}' {lines}")
        return None
    return matches[0]


def anchored_text(
    body: Sequence[str], first_line: int, anchor: str | None
) -> tuple[str, int] | None:
    """앵커 문장 줄의 텍스트와 줄 번호, 앵커가 없으면 절 전체"""
    if anchor is None:
        return "\n".join(body), first_line
    for offset, line in enumerate(body):
        if anchor in line:
            return line, first_line + offset
    return None


def _is_close(left: float, right: float) -> bool:
    """두 숫자가 문서 표기 오차 범위에서 같은지 판정"""
    return math.isclose(left, right, rel_tol=1e-6, abs_tol=1e-9)


def missing_numbers(cell: str, expected: Sequence[float]) -> list[float]:
    """셀 숫자에 없는 기대값 목록(부동소수 오차 허용)"""
    present = numbers_in(cell)
    return [number for number in expected if not any(_is_close(number, other) for other in present)]


def missing_ordered_numbers(cell: str, expected: Sequence[float]) -> list[float]:
    """셀 숫자를 앞에서부터 소비하며 순서나 값이 맞지 않는 기대값 목록

    - 같은 값이 여러 번 있어도 순서를 지켜 대응시켜 값 교환을 잡음
    """
    present = numbers_in(cell)
    cursor = 0
    missing: list[float] = []
    for number in expected:
        position = next(
            (index for index in range(cursor, len(present)) if _is_close(number, present[index])),
            None,
        )
        if position is None:
            missing.append(number)
        else:
            cursor = position + 1
    return missing


def token_present(text: str, token: str) -> bool:
    """숫자 경계를 포함해 토큰이 독립 표기로 존재하는지 확인

    - `TRAPEZOIDS = 400`이 `TRAPEZOIDS = 4000`이나 `MIN_OVERLAP_RATIO = 0.51`에 걸리지 않게 함
    """
    pattern = rf"(?<![\d.]){re.escape(token)}(?![\d.])"
    return re.search(pattern, text) is not None


_FRACTION_RE: re.Pattern[str] = re.compile(r"Fraction\(\s*(\d+)\s*,\s*(\d+)\s*\)")
_OPERATOR_RE: re.Pattern[str] = re.compile(r">=|<=|>|<")
_SEGMENT_END_RE: re.Pattern[str] = re.compile(r",|\)|;|이고|이며|또는")


def fraction_present(text: str, value: float) -> bool:
    """문서의 `Fraction(분자, 분모)` 표기가 비율 값과 같은지 확인"""
    for numerator, denominator in _FRACTION_RE.findall(text):
        if int(denominator) != 0 and _is_close(int(numerator) / int(denominator), value):
            return True
    return False


def operator_segments(text: str, operator: str) -> list[str]:
    """연산자 뒤부터 다음 연산자나 구분 기호 전까지의 조건 조각 목록

    - 한 행에 여러 조건이 있을 때 연산자와 임계값의 대응을 조각 단위로 확인
    """
    matches = list(_OPERATOR_RE.finditer(text))
    segments: list[str] = []
    for index, match in enumerate(matches):
        if match.group(0) != operator:
            continue
        limit = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        tail = text[match.end() : limit]
        delimiter = _SEGMENT_END_RE.search(tail)
        segments.append(tail[: delimiter.start()] if delimiter is not None else tail)
    return segments


def _span_has_token(span: str, key: str) -> bool:
    """코드 구간이 키를 독립 토큰으로 담는지 확인"""
    return re.search(rf"(?<![\w-]){re.escape(key)}(?![\w-])", span) is not None


def mapping_pair_problems(
    cell: str, expected: Mapping[str, Any], tuple_values: bool
) -> list[str]:
    """매핑 키와 그 값이 같은 코드 구간에서 1:1로 대응하는지 문제 목록

    - 키와 숫자가 다른 구간으로 분리되거나 값이 서로 바뀌면 실패로 보고
    """
    spans = code_spans(cell)
    problems: list[str] = []
    for key, item in expected.items():
        matches = [span for span in spans if _span_has_token(span, str(key))]
        if not matches:
            problems.append(f"이름 '{key}' 표기 없음")
            continue
        numbers = [float(part) for part in item] if tuple_values else [float(item)]
        if not any(not missing_numbers(span, numbers) for span in matches):
            shown = " / ".join(format_number(number) for number in numbers)
            problems.append(f"'{key}' 값 {shown} 대응 표기 없음")
    return problems


def _ordered_problems(check: Mapping[str, Any], cell: str, resolve: Resolver) -> list[str]:
    """순서가 선언된 심볼 목록을 셀 숫자 순서와 대조한 문제 목록"""
    names: list[str] = []
    values: list[float] = []
    for entry in check["symbols"]:
        try:
            value = resolve(str(entry["module"]), str(entry["symbol"]))
        except (ImportError, AttributeError, KeyError) as exc:
            return [f"{entry['symbol']}: 해석 불가 ({exc})"]
        names.append(str(entry["symbol"]))
        values.append(float(value))
    return [
        f"{' / '.join(names)}: 순서/값 불일치 ({format_number(number)} 누락)"
        for number in missing_ordered_numbers(cell, values)
    ]


def evaluate_constant_row(
    cells: Sequence[str],
    value_column: int,
    checks: Sequence[Mapping[str, Any]],
    resolve: Resolver,
) -> list[str]:
    """한 행의 값 열만 읽어 선언된 심볼 값과 이름/순서/키 대응을 검사한 문제 목록"""
    if value_column >= len(cells):
        return [f"값 열 {value_column} 없음"]
    cell = cells[value_column]
    problems: list[str] = []
    for check in checks:
        fmt = str(check["format"])
        if fmt == "ordered":
            problems.extend(_ordered_problems(check, cell, resolve))
            continue
        module = str(check["module"])
        symbol = str(check["symbol"])
        try:
            value = resolve(module, symbol)
        except (ImportError, AttributeError, KeyError) as exc:
            problems.append(f"{symbol}: 해석 불가 ({exc})")
            continue
        try:
            if fmt in {"mapping", "mapping-tuple"}:
                if not isinstance(value, Mapping):
                    problems.append(f"{symbol}: 매핑 형식에 매핑 값이 아님")
                    continue
                problems.extend(
                    f"{symbol}: {problem}"
                    for problem in mapping_pair_problems(cell, value, fmt == "mapping-tuple")
                )
            elif fmt == "fraction":
                if not fraction_present(cell, float(value)):
                    problems.append(f"{symbol}: Fraction(분자, 분모) 비율 불일치")
            elif fmt == "scalar":
                problems.extend(
                    f"{symbol}: 값 {format_number(number)} 누락"
                    for number in missing_numbers(cell, [float(value)])
                )
            else:
                problems.append(f"{symbol}: 알 수 없는 형식 '{fmt}'")
        except (ValueError, TypeError) as exc:
            problems.append(f"{symbol}: {exc}")
    return problems


def function_returns(source: str, func_name: str) -> list[tuple[str, ...]]:
    """함수 본문의 문자열 상수 반환 튜플을 소스 줄 순서대로 반환"""
    tree = ast.parse(source)
    function = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == func_name
        ),
        None,
    )
    if function is None:
        raise ValueError(f"함수를 찾을 수 없음: {func_name}")
    collected: list[tuple[int, tuple[str, ...]]] = []
    for node in ast.walk(function):
        if not isinstance(node, ast.Return) or not isinstance(node.value, ast.Tuple):
            continue
        elements = node.value.elts
        if not all(
            isinstance(elt, ast.Constant) and isinstance(elt.value, str) for elt in elements
        ):
            continue
        values = tuple(
            elt.value for elt in elements if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
        )
        collected.append((node.lineno, values))
    collected.sort(key=lambda item: item[0])
    return [values for _, values in collected]

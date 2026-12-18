"""정책 문서 표와 코드 계약을 대조하는 공용 Markdown/숫자 도우미

- 값을 복제하지 않고 문서 셀에서 숫자와 코드 이름만 뽑아 코드 기준 정의와 비교한다
- 표의 값 열만 읽어 실측 근거 열(4열 등)이나 과거 수치가 바뀌어도 반응하지 않는다
- 기준 코드 줄의 파일/심볼(AST), 로컬 `#` 앵커(GFM), 선정 이유 표 행 이름도 같은 방식으로 대조한다
"""

from __future__ import annotations

import ast
import math
import os
import pathlib
import posixpath
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

NUMBER_RE: re.Pattern[str] = re.compile(r"-?\d+(?:\.\d+)?")
PERCENT_RE: re.Pattern[str] = re.compile(r"(\d+)%")
CODE_SPAN_RE: re.Pattern[str] = re.compile(r"`([^`]+)`")
HEADING_RE: re.Pattern[str] = re.compile(r"^(#{1,6})\s+(.*)$")
_SEPARATOR_CELLS = {"-", ":", " "}

POLICY_DIR = "docs/policy"
REFERENCE_MARKER = "- **기준 코드**:"
DOMAIN_REFERENCE_DOCS: tuple[str, ...] = (
    "evaluation.md",
    "analysis.md",
    "encoding.md",
    "app-data-and-ux.md",
)
# - 기준 코드 줄 검사는 reason-review 양방향 짝이 없는 검증 정책 문서까지 포함
POLICY_REFERENCE_DOCS: tuple[str, ...] = (
    *DOMAIN_REFERENCE_DOCS,
    "validation.md",
)
# - 도메인 문서별 선정 이유 확인 목록 절과 대조할 reason-review.md 절 제목
DOMAIN_REASON_SECTIONS: dict[str, str] = {
    "evaluation.md": "1. 판정",
    "analysis.md": "2. 분석",
    "encoding.md": "3. 인코딩",
    "app-data-and-ux.md": "4. 설정",
}
REASON_REVIEW_DOC = "reason-review.md"
REASON_REVIEW_HEADER: tuple[str, ...] = (
    "항목과 코드",
    "현행 값/동작",
    "확인된 근거",
    "별도 검토에 남길 이유",
)
UNCONFIRMED_HEADER: tuple[str, ...] = ("확인 목록의 항목", "이 문서의 절", "이유를 확인하지 못한 내용")
# - reason-review 한 행이 여러 도메인 행을 합쳐 적힌 경우의 명시 대응. 현재 문서는 1:1이라 비어 있음
REASON_REVIEW_ALIASES: dict[str, tuple[str, ...]] = {}

_REFERENCE_ITEM_RE: re.Pattern[str] = re.compile(r"`([^`]+)`(?:\s*\(([^)]*)\))?")
_FENCE_RE: re.Pattern[str] = re.compile(r"^\s*(```|~~~)")
_LINK_RE: re.Pattern[str] = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")
_GITHUB_PUNCT_RE: re.Pattern[str] = re.compile(r"[^\w\s-]", re.UNICODE)
_INLINE_CODE_STRIP_RE: re.Pattern[str] = re.compile(r"`[^`]+`")
_DOUBLE_STRIKE_RE: re.Pattern[str] = re.compile(r"~~.*?~~")
_PARAGRAPH_BREAK_RE: re.Pattern[str] = re.compile(
    r"^\s*(?:$|#{1,6}\s|[-*+]\s|\d+\.\s|>\s?|---+$|\*\*\*+$|___+$)"
)
_LIST_OR_QUOTE_RE: re.Pattern[str] = re.compile(r"^\s*(?:[-*+]|\d+\.|>)\s")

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


def exists_exact_case(base: pathlib.Path, rel_path: str) -> bool:
    """경로 세그먼트별 실제 엔트리 이름이 대소문자까지 일치하는지 판정

    - Windows 대소문자 무시 파일시스템에서 `Path.exists()`가 옛 대소문자를 통과시키는 문제를 차단
    - 빈 세그먼트, `.`, `..`, 절대 경로, 순회 중 없는 세그먼트는 안전하게 False
    """
    parts = rel_path.split("/")
    if not parts or rel_path.startswith("/") or any(part in {"", ".", ".."} for part in parts):
        return False
    current = base
    for part in parts:
        try:
            entries = os.listdir(current)
        except OSError:
            return False
        if part not in entries:
            return False
        current = current / part
    return True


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
            elif fmt == "string":
                if not token_present(cell, str(value)):
                    problems.append(f"{symbol}: 문자열 '{value}' 누락")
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


_CMP_OPERATOR_TEXT: dict[type[ast.cmpop], str] = {
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.Lt: "<",
    ast.LtE: "<=",
}


def criteria_compare_operators(source: str) -> dict[str, list[str]]:
    """`criteria.<심볼>` 비교식에서 사용한 모든 AST 비교 연산자를 심볼별로 반환"""
    tree = ast.parse(source)
    operators: dict[str, list[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        for op, comparator in zip(node.ops, node.comparators, strict=False):
            op_text = _CMP_OPERATOR_TEXT.get(type(op))
            if op_text is None:
                continue
            for sub in ast.walk(comparator):
                if (
                    isinstance(sub, ast.Attribute)
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id == "criteria"
                ):
                    operators.setdefault(sub.attr, []).append(op_text)
    return operators


def _is_criteria_attribute(node: ast.expr, attr: str) -> bool:
    """`criteria.<attr>` 속성 참조인지 판별"""
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "criteria"
        and node.attr == attr
    )


def _is_len_call(node: ast.expr, name: str) -> bool:
    """인자 하나짜리 `len(<name>)` 호출인지 판별"""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "len"
        and len(node.args) == 1
        and not node.keywords
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == name
    )


def _is_min_tune_coverage_product(node: ast.expr) -> bool:
    """`criteria.min_tune_coverage * assigned` 곱셈식인지 양쪽 피연산자를 함께 확인"""
    if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Mult):
        return False
    left, right = node.left, node.right
    return (
        _is_criteria_attribute(left, "min_tune_coverage")
        and isinstance(right, ast.Name)
        and right.id == "assigned"
    ) or (
        _is_criteria_attribute(right, "min_tune_coverage")
        and isinstance(left, ast.Name)
        and left.id == "assigned"
    )


def criteria_tune_coverage_uses_mult(source: str, function_name: str = "decide") -> bool:
    """지정 함수의 표본 부족 비교식이 `min_tune_coverage * assigned` 곱셈을 쓰는지 확인"""
    tree = ast.parse(source)
    function = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and node.name == function_name
        ),
        None,
    )
    if function is None:
        return False
    for node in ast.walk(function):
        if not isinstance(node, ast.Compare) or not _is_len_call(node.left, "measured"):
            continue
        for op, comparator in zip(node.ops, node.comparators, strict=False):
            if isinstance(op, ast.Lt) and _is_min_tune_coverage_product(comparator):
                return True
    return False

@dataclass(frozen=True)
class ReferenceItem:
    """기준 코드 한 항목: 저장소 기준 파일 경로와 그 첫 파일에 적용할 심볼 이름"""

    files: tuple[str, ...]
    symbols: tuple[str, ...]
    line_no: int


def parse_reference_items(line: str, line_no: int) -> list[ReferenceItem]:
    """`- **기준 코드**:` 줄에서 파일 경로와 괄호 속 심볼 묶음 추출

    - 디렉터리 표기(`src/core/analysis/`) 뒤 괄호는 파일 이름으로 결합한다
    - 파일 경로 뒤 괄호는 그 파일의 심볼이다
    """
    _head, _sep, text = line.partition(REFERENCE_MARKER)
    items: list[ReferenceItem] = []
    for match in _REFERENCE_ITEM_RE.finditer(text):
        name = match.group(1).strip()
        tokens = CODE_SPAN_RE.findall(match.group(2) or "")
        if name.endswith("/"):
            items.extend(ReferenceItem((name + token,), (), line_no) for token in tokens)
        else:
            items.append(ReferenceItem((name,), tuple(tokens), line_no))
    return items


def _assigned_names(target: ast.expr) -> list[str]:
    """대입 대상에서 뽑은 이름 목록(튜플/리스트 분해 포함)"""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Tuple | ast.List):
        return [name for element in target.elts for name in _assigned_names(element)]
    return []


def module_defined_symbols(path: pathlib.Path) -> set[str]:
    """모듈 최상위 정의와 최상위 클래스 직계 메서드/속성 이름 집합"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            names.add(node.name)
            for child in node.body:
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                    names.add(child.name)
                elif isinstance(child, ast.Assign):
                    for target in child.targets:
                        names.update(_assigned_names(target))
                elif isinstance(child, ast.AnnAssign):
                    names.update(_assigned_names(child.target))
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                names.update(_assigned_names(target))
        elif isinstance(node, ast.AnnAssign):
            names.update(_assigned_names(node.target))
    return names


def _malformed_reference_problems(doc_path: str, line: str, line_no: int) -> list[str]:
    """파일 뒤 괄호에 백틱 심볼이 없어 심볼 검사를 건너뛰는 표기를 문제로 보고"""
    _head, _sep, text = line.partition(REFERENCE_MARKER)
    problems: list[str] = []
    for match in _REFERENCE_ITEM_RE.finditer(text):
        parenthetical = match.group(2)
        if parenthetical is None or not parenthetical.strip():
            continue
        if CODE_SPAN_RE.findall(parenthetical):
            continue
        problems.append(
            f"{doc_path}:{line_no} 기준 코드 괄호에 백틱 심볼 없음:"
            f" {match.group(1).strip()} ({parenthetical.strip()})"
        )
    return problems


def reference_line_problems(
    root: pathlib.Path, doc_path: str, line: str, line_no: int
) -> list[str]:
    """기준 코드 한 줄의 파일 실존과 심볼(클래스 멤버 포함) 존재 문제 목록"""
    items = parse_reference_items(line, line_no)
    problems = _malformed_reference_problems(doc_path, line, line_no)
    if not items:
        problems.append(f"{doc_path}:{line_no} 기준 코드 항목 해석 불가: {line.strip()}")
        return problems
    for item in items:
        for file_path in item.files:
            target = root / file_path
            if not exists_exact_case(root, file_path) or not target.is_file():
                problems.append(f"{doc_path}:{line_no} 기준 코드 파일 없음: {file_path}")
                continue
            if not item.symbols:
                continue
            try:
                defined = module_defined_symbols(target)
            except SyntaxError as exc:
                problems.append(f"{doc_path}:{line_no} 구문 오류: {file_path} ({exc})")
                continue
            for symbol in item.symbols:
                if symbol not in defined:
                    problems.append(f"{doc_path}:{line_no} 심볼 없음: {file_path} `{symbol}`")
    return problems


def reference_code_problems(
    root: pathlib.Path,
    doc_paths: Sequence[str] | None = None,
    stats: dict[str, int] | None = None,
) -> list[str]:
    """도메인 정책 문서의 기준 코드 줄을 파일/심볼(AST)까지 대조한 문제 목록

    - `stats`를 주면 읽은 문서 수, 기준 코드 줄 수, 해석한 항목 수를 누적한다
    """
    targets = doc_paths
    if targets is None:
        targets = [f"{POLICY_DIR}/{name}" for name in POLICY_REFERENCE_DOCS]
    problems: list[str] = []
    for doc_path in targets:
        source = root / doc_path
        if not exists_exact_case(root, doc_path) or not source.is_file():
            problems.append(f"{doc_path} 파일 없음")
            continue
        if stats is not None:
            stats["documents"] = stats.get("documents", 0) + 1
        for line_no, line in _iter_unfenced_numbered_lines(source.read_text(encoding="utf-8")):
            if line.lstrip().startswith(REFERENCE_MARKER):
                if stats is not None:
                    stats["lines"] = stats.get("lines", 0) + 1
                    stats["items"] = stats.get("items", 0) + len(
                        parse_reference_items(line, line_no)
                    )
                problems.extend(reference_line_problems(root, doc_path, line, line_no))
    return problems




def gfm_anchor(heading: str) -> str:
    """헤딩 텍스트를 GFM 앵커로 변환(구두점 제거, 공백 -> `-`, 소문자, 한글 유지)"""
    return _GITHUB_PUNCT_RE.sub("", heading.strip()).replace(" ", "-").lower()


def _iter_unfenced_numbered_lines(text: str) -> Iterator[tuple[int, str]]:
    """코드 펜스 안을 제외한 (1 기준 줄 번호, 줄)을 순서대로 반환"""
    fence: str | None = None
    for line_no, line in enumerate(text.splitlines(), 1):
        marker = _FENCE_RE.match(line)
        if marker is not None:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif fence == token:
                fence = None
            continue
        if fence is None:
            yield line_no, line


def _iter_unfenced_lines(text: str) -> Iterator[str]:
    """코드 펜스 안을 제외한 줄을 순서대로 반환"""
    for _line_no, line in _iter_unfenced_numbered_lines(text):
        yield line


def heading_anchors(text: str) -> list[str]:
    """코드 펜스를 제외한 헤딩의 GFM 앵커 목록(중복은 유일해질 때까지 `-N` 접미사)

    - `A`, `A`, `A-1`처럼 접미사가 기존 앵커와 겹치면 `a-1-1`로 늘려 GitHub와 맞춘다
    """
    anchors: list[str] = []
    used: set[str] = set()
    for line in _iter_unfenced_lines(text):
        match = HEADING_RE.match(line)
        if match is None:
            continue
        base = gfm_anchor(match.group(2))
        anchor = base
        index = 1
        while anchor in used:
            anchor = f"{base}-{index}"
            index += 1
        used.add(anchor)
        anchors.append(anchor)
    return anchors


def local_markdown_links(text: str) -> list[tuple[int, str]]:
    """외부 http(s) 링크와 코드 펜스 안을 뺀 로컬 Markdown 링크 대상 목록(줄 번호, 대상)"""
    links: list[tuple[int, str]] = []
    for line_no, line in _iter_unfenced_numbered_lines(text):
        for target in _LINK_RE.findall(line):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            links.append((line_no, target))
    return links


def anchor_link_problems(
    root: pathlib.Path,
    doc_path: str,
    text: str,
    stats: dict[str, int] | None = None,
) -> list[str]:
    """로컬 Markdown 링크의 대상 파일 실존과 `#` 앵커 해석 문제 목록

    - `stats`를 주면 검사한 로컬 링크 수와 `#` 앵커 링크 수를 누적한다
    """
    cache: dict[str, list[str]] = {doc_path: heading_anchors(text)}
    problems: list[str] = []
    for line_no, target in local_markdown_links(text):
        if stats is not None:
            stats["links"] = stats.get("links", 0) + 1
            if target.partition("#")[2]:
                stats["anchors"] = stats.get("anchors", 0) + 1
        file_part, _sep, anchor = target.partition("#")
        if file_part:
            resolved = pathlib.PurePosixPath(doc_path).parent / file_part
            doc_key = posixpath.normpath(resolved.as_posix())
            if not exists_exact_case(root, doc_key) or not (root / doc_key).is_file():
                problems.append(f"{doc_path}:{line_no} 링크 대상 파일 없음: {target}")
                continue
        else:
            doc_key = doc_path
        if not anchor:
            continue
        if doc_key not in cache:
            cache[doc_key] = heading_anchors((root / doc_key).read_text(encoding="utf-8"))
        if anchor not in cache[doc_key]:
            problems.append(f"{doc_path}:{line_no} 앵커 없음: {target}")
    return problems


def policy_anchor_problems(
    root: pathlib.Path,
    doc_paths: Sequence[str] | None = None,
    stats: dict[str, int] | None = None,
) -> list[str]:
    """docs/policy 문서의 로컬 링크와 `#` 앵커를 모두 대조한 문제 목록

    - `stats`를 주면 읽은 문서 수, 검사한 로컬 링크 수, `#` 앵커 링크 수를 누적한다
    """
    targets = doc_paths
    if targets is None:
        targets = sorted(
            f"{POLICY_DIR}/{path.name}" for path in (root / POLICY_DIR).glob("*.md")
        )
    problems: list[str] = []
    for doc_path in targets:
        source = root / doc_path
        if not exists_exact_case(root, doc_path) or not source.is_file():
            problems.append(f"{doc_path} 파일 없음")
            continue
        if stats is not None:
            stats["documents"] = stats.get("documents", 0) + 1
        problems.extend(
            anchor_link_problems(root, doc_path, source.read_text(encoding="utf-8"), stats)
        )
    return problems

def row_title(cell: str) -> str:
    """표 1열에서 괄호 앞 제목만 정규화한 행 이름"""
    return normalize_key(cell.split(" (", 1)[0])


def _column_names(table: Table) -> list[tuple[int, str]]:
    """표 데이터 행의 1열 이름과 줄 번호 목록"""
    return [(row.line_no, row_title(row.cells[0])) for row in table.rows if row.cells]


def reason_review_row_problems(
    review_text: str,
    doc_text: str,
    doc_path: str,
    section: str,
    aliases: Mapping[str, tuple[str, ...]] | None = None,
    stats: dict[str, int] | None = None,
) -> list[str]:
    """reason-review 한 절 표와 도메인 문서 미확인 표의 행 이름 양방향 문제 목록

    - 별칭 그룹은 대응 쪽에 그룹의 모든 이름이 실제로 있어야 인정한다
    - `stats`를 주면 reason-review 쪽 데이터 행 수를 누적한다
    """
    try:
        body, first_line = find_section(review_text, section)
        review_table = find_table(body, first_line, REASON_REVIEW_HEADER)
    except ValueError as exc:
        return [f"{POLICY_DIR}/{REASON_REVIEW_DOC} {section}: {exc}"]
    try:
        body, first_line = find_section(doc_text, "선정 이유 미확인 항목")
        doc_table = find_table(body, first_line, UNCONFIRMED_HEADER)
    except ValueError as exc:
        return [f"{doc_path}: {exc}"]
    alias_map = REASON_REVIEW_ALIASES if aliases is None else aliases
    review_rows = _column_names(review_table)
    doc_rows = _column_names(doc_table)
    review_names = {name for _line, name in review_rows}
    doc_names = {name for _line, name in doc_rows}
    if stats is not None:
        stats["review_rows"] = stats.get("review_rows", 0) + len(review_rows)
    expanded_review = set(review_names)
    expanded_doc = set(doc_names)
    problems: list[str] = []
    for name, covered in alias_map.items():
        group = {name, *covered}
        if name not in review_names and name not in doc_names:
            continue
        expanded_review |= group
        expanded_doc |= group
        if name in review_names:
            for member in sorted(set(covered) - doc_names):
                problems.append(
                    f"{doc_path} ({POLICY_DIR}/{REASON_REVIEW_DOC} {section}):"
                    f" 별칭 '{name}' 대응 행 없음 '{member}'"
                )
        if name in doc_names:
            for member in sorted(set(covered) - review_names):
                problems.append(
                    f"{doc_path} ({POLICY_DIR}/{REASON_REVIEW_DOC} {section}):"
                    f" 별칭 '{name}' 확인 목록 행 없음 '{member}'"
                )
    for line_no, name in review_rows:
        if name not in expanded_doc:
            problems.append(
                f"{doc_path} ({POLICY_DIR}/{REASON_REVIEW_DOC} {section}:{line_no}):"
                f" 도메인 표에 행 없음 '{name}'"
            )
    for line_no, name in doc_rows:
        if name not in expanded_review:
            problems.append(
                f"{doc_path}:{line_no} ({POLICY_DIR}/{REASON_REVIEW_DOC} {section}):"
                f" 확인 목록에 행 없음 '{name}'"
            )
    return problems


def reason_review_problems(
    root: pathlib.Path, stats: dict[str, int] | None = None
) -> list[str]:
    """reason-review.md 4개 절과 도메인 4문서 선정 이유 미확인 표의 양방향 대조"""
    review_text = (root / POLICY_DIR / REASON_REVIEW_DOC).read_text(encoding="utf-8")
    problems: list[str] = []
    for name, section in DOMAIN_REASON_SECTIONS.items():
        doc_path = f"{POLICY_DIR}/{name}"
        doc_text = (root / doc_path).read_text(encoding="utf-8")
        problems.extend(
            reason_review_row_problems(review_text, doc_text, doc_path, section, stats=stats)
        )
    return problems


def _strip_tilde_noise(text: str) -> str:
    """인라인 코드 스팬, 이스케이프 물결, 이중 취소선을 뺀 텍스트"""
    cleaned = _INLINE_CODE_STRIP_RE.sub("", text)
    cleaned = cleaned.replace(r"\~", "")
    return _DOUBLE_STRIKE_RE.sub("", cleaned)


def accidental_tilde_strikethrough_problems(text: str, doc_path: str) -> list[str]:
    """문단 또는 표 셀에 단일 `~`가 2번 이상 나와 GFM 취소선으로 깨지는 구간 검출"""
    problems: list[str] = []
    para_start = 0
    para_lines: list[str] = []

    def _flush() -> None:
        if not para_lines:
            return
        joined = " ".join(para_lines)
        count = _strip_tilde_noise(joined).count("~")
        if count >= 2:
            problems.append(f"{doc_path}:{para_start} 단일 '~' {count}회(취소선 오인): {joined[:80]}")

    for line_no, line in _iter_unfenced_numbered_lines(text):
        stripped = line.strip()
        if stripped.startswith("|") and "|" in stripped[1:]:
            _flush()
            para_lines.clear()
            for col_no, cell in enumerate(split_table_row(line), 1):
                count = _strip_tilde_noise(cell).count("~")
                if count >= 2:
                    problems.append(
                        f"{doc_path}:{line_no} ({col_no}열) 단일 '~' {count}회(취소선 오인): {cell[:80]}"
                    )
            continue
        if _PARAGRAPH_BREAK_RE.match(line):
            _flush()
            para_lines.clear()
            if _LIST_OR_QUOTE_RE.match(line):
                para_start = line_no
                para_lines.append(line)
            continue
        if not para_lines:
            para_start = line_no
        para_lines.append(line)
    _flush()
    return problems

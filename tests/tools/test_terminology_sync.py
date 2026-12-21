"""용어 문서 색인, 생성 표, 계약 표와 코드 식별자 대조 테스트

- 문서 표와 실제 코드 기준 정의(`COLUMN_LABELS`, `QualityZone`, `_SMART_ACTION_META`, `EncodeState`, 결과 사유)를 대조함
- 생성 표는 메모리에서 다시 만들어 체크인된 마커 구간과 읽기 전용으로 비교함
- 공용 Markdown 표 파서는 `tests/tools/_doc_helpers.py`를 재사용함
"""

from __future__ import annotations

import ast
import importlib
import json
import pathlib
import re
import tempfile
import unittest
from unittest import mock

from scripts.sync_terminology_tables import (
    BEGIN_MARKER,
    END_MARKER,
    HIDDEN_LABEL,
    VISIBLE_LABEL,
    column_contract_problems,
    document_problems,
    generated_region,
    read_document,
    render_column_table,
    replace_generated_block,
    write_document,
)

from src.core.encode.encode_batch_book import (
    STATUS_ENCODE_TARGET,
    status_label,
    status_tooltip,
)
from src.core.encode.encode_state import EncodeState
from src.core.messages import COLUMN_LABELS
from src.core.models import QualityZone
from src.core.smart_action import DownscaleReason, SmartAction
from src.gui.table.column_layout_state import COL_INDEX_TO_ID
from src.gui.table.column_sizing import DEFAULT_COL_ORDER, DEFAULT_HIDDEN_COLS
from tests._repo_root import REPO_ROOT as _REPO_ROOT
from tests.tools._doc_helpers import (
    Table,
    code_spans,
    exists_exact_case,
    find_section,
    find_table,
    module_defined_symbols,
    split_table_row,
    strip_ticks,
)
from tests.tools._retired_terms import (
    REGISTRY_REL_PATH,
    SCOPE_GUI_STRINGS,
    SCOPE_HELP_HTML,
    SCOPE_NAMES,
    SCOPE_OPERATING_DOCS,
    SCOPE_TERMINOLOGY_BODY,
    SCOPE_USER_DOCS,
    RetiredTerms,
    find_term_hits,
    load_retired_terms,
)

_TERMINOLOGY_DIR = _REPO_ROOT / "docs" / "terminology"
_README_REL = "docs/terminology/README.md"
_COMMON_REL = "docs/terminology/common.md"
_ENCODE_REL = "docs/terminology/encode.md"
_REASONS_MODULE_REL = "src/service/encode/encode_reasons.py"
_REASONS_EXTRA_MODULE_REL = "src/core/encode/encode_plan.py"
_ENCODE_GATE_MODULE_REL = "src/core/encode/encode_gate.py"
_ENCODE_SOURCE_DIRS: tuple[str, ...] = ("src/service/encode", "src/core/encode")
_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_PAREN_GROUP_RE = re.compile(r"\(([^)]*)\)")
_PLACEHOLDER_RE = re.compile(r"\{[^}]*\}")
_REASON_DELIMITERS: tuple[str, ...] = ("(", ":", ", ")
# - 호출부에 상태가 문구와 함께 상수로 드러나지 않는 사유의 기대 상태(배치 단계에서 정해짐)
_REASON_STATE_CONTEXTS: dict[str, frozenset[EncodeState]] = {
    "TAG_NOT_RECORDED": frozenset({EncodeState.DONE}),
    "TRANSFORM_PRIORITY": frozenset({EncodeState.DONE}),
    "TRANSFORM_SIZE_SURGE": frozenset({EncodeState.REPLACE_PENDING, EncodeState.DONE}),
    "TEN_BIT_H264_DOWNGRADE_REASON": frozenset({EncodeState.DONE}),
}
# - 한 행이 둘 이상의 축소 사유를 `/`로 잇는 판정
_ACTION_EXTRA_REASONS: dict[SmartAction, tuple[DownscaleReason, ...]] = {
    SmartAction.ENCODE_DOWNSCALE: (DownscaleReason.FRAME_ANALYSIS, DownscaleReason.BITRATE_FIT),
}



def _module_names() -> set[str]:
    """`src/` 파이썬 모듈 파일 이름 집합(모듈 개념 식별자 실존 검사용)"""
    return {path.stem for path in (_REPO_ROOT / "src").rglob("*.py")}


def _constant_str(
    node: ast.expr, values: dict[str, ast.expr], seen: frozenset[str] = frozenset()
) -> str | None:
    """문자열 상수, 같은 모듈 이름 참조, 덧셈 연결을 편 값"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id not in seen:
        target = values.get(node.id)
        if target is not None:
            return _constant_str(target, values, seen | {node.id})
        return None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _constant_str(node.left, values, seen)
        right = _constant_str(node.right, values, seen)
        if left is not None and right is not None:
            return left + right
    return None


def _string_templates(path: pathlib.Path) -> dict[str, str]:
    """모듈의 문자열 상수와 문자열 반환 함수의 첫 리터럴 조각(이름 -> 템플릿)"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    functions: dict[str, str] = {}
    values: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            template = _first_joined_literal(node)
            if template is not None:
                functions[node.name] = template
            continue
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        else:
            continue
        if value is None:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                values[target.id] = value
    templates = dict(functions)
    for name, value in values.items():
        text = _constant_str(value, values)
        if text is not None:
            templates[name] = text
    return templates


def _first_joined_literal(function: ast.AST) -> str | None:
    """함수 본문 첫 f-string 반환의 선행 리터럴 조각"""
    for node in ast.walk(function):
        if not isinstance(node, ast.Return) or not isinstance(node.value, ast.JoinedStr):
            continue
        first = node.value.values[0] if node.value.values else None
        if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value:
            return first.value
    return None

def _state_attr(node: ast.expr) -> EncodeState | None:
    """`EncodeState.X` 표기의 상태, 아니면 None"""
    if not isinstance(node, ast.Attribute) or not isinstance(node.value, ast.Name):
        return None
    if node.value.id != "EncodeState":
        return None
    try:
        return EncodeState[node.attr]
    except KeyError:
        return None


def _reason_name(node: ast.expr) -> str | None:
    """사유 상수나 사유 생성 함수의 이름(`reasons.NAME`과 `NAME` 모두)"""
    if isinstance(node, ast.Call):
        return _reason_name(node.func)
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def _state_reason_pair(
    state_node: ast.expr, reason_node: ast.expr
) -> tuple[str, EncodeState] | None:
    """상태 표기와 사유 표기가 짝이면 (사유 이름, 상태)"""
    state = _state_attr(state_node)
    name = _reason_name(reason_node)
    if state is None or name is None:
        return None
    return name, state


def _read(rel_path: str) -> str:
    """저장소 기준 상대 경로의 UTF-8 문서 읽기"""
    return (_REPO_ROOT / rel_path).read_text(encoding="utf-8")


def _node_state_reason_pairs(node: ast.AST) -> list[tuple[str, EncodeState]]:
    """한 AST 노드가 드러내는 (사유 이름, 상태) 짝 목록

    - `ItemOutcome(EncodeState.X, reasons.NAME)` 호출, `EncodeState.X`가 든 튜플,
      `state`/`reason` 키를 함께 가진 딕셔너리를 읽음
    """
    pairs: list[tuple[str, EncodeState]] = []
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id == "ItemOutcome" and len(node.args) >= 2:
            pair = _state_reason_pair(node.args[0], node.args[1])
            if pair is not None:
                pairs.append(pair)
    elif isinstance(node, ast.Tuple):
        if sum(1 for element in node.elts if _state_attr(element) is not None) == 1:
            for index, element in enumerate(node.elts):
                for other in node.elts[:index] + node.elts[index + 1 :]:
                    pair = _state_reason_pair(element, other)
                    if pair is not None:
                        pairs.append(pair)
    elif isinstance(node, ast.Dict):
        fields: dict[str, ast.expr] = {}
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                fields[key.value] = value
        if "state" in fields and "reason" in fields:
            pair = _state_reason_pair(fields["state"], fields["reason"])
            if pair is not None:
                pairs.append(pair)
    return pairs


def _section_table(rel_path: str, title: str, headers: tuple[str, ...]) -> Table:
    """문서의 제목 절에서 헤더가 맞는 표 찾기"""
    body, first_line = find_section(_read(rel_path), title)
    return find_table(body, first_line, headers)


def _encode_reason_states() -> dict[str, set[EncodeState]]:
    """사유 문구 앞부분별 기대 상태(호출부, 상태 표기, 문구 템플릿에서 산출)"""
    templates: dict[str, str] = {}
    for rel_path in (_REASONS_MODULE_REL, _REASONS_EXTRA_MODULE_REL, _ENCODE_GATE_MODULE_REL):
        templates.update(_string_templates(_REPO_ROOT / rel_path))
    states: dict[str, set[EncodeState]] = {
        name: set(values) for name, values in _REASON_STATE_CONTEXTS.items()
    }
    for base in _ENCODE_SOURCE_DIRS:
        for path in sorted((_REPO_ROOT / base).glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                for name, state in _node_state_reason_pairs(node):
                    states.setdefault(name, set()).add(state)
    expected: dict[str, set[EncodeState]] = {}
    for name, text in templates.items():
        reason_states = states.get(name)
        if not reason_states:
            continue
        prefix = _reason_prefix(_PLACEHOLDER_RE.sub("N", text))
        if prefix:
            expected.setdefault(prefix, set()).update(reason_states)
    return expected


def _state_labels(cell: str) -> set[str]:
    """표 상태 칸에 적힌 상태 표기 집합(괄호 부기와 백틱 제거)"""
    labels: set[str] = set()
    for part in cell.split(","):
        text = strip_ticks(_PAREN_GROUP_RE.sub("", part)).strip()
        if text:
            labels.add(text)
    return labels



def _python_symbols() -> set[str]:
    """`src/` 파이썬 모듈의 식별자 이름 집합(AST 기준)"""
    names: set[str] = set()
    for path in (_REPO_ROOT / "src").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                names.add(node.name)
            elif isinstance(node, ast.arg):
                names.add(node.arg)
    return names


def _symbol_present(token: str, symbols: set[str]) -> bool:
    """이름 그대로이거나 도메인 접두/접미가 붙은 식별자 안에 있으면 인정(대소문자 무시)"""
    lowered = token.lower()
    return any(
        name.lower() == lowered
        or name.lower().startswith(f"{lowered}_")
        or name.lower().endswith(f"_{lowered}")
        for name in symbols
    )


def _all_source_text() -> str:
    """`src/` 파이썬 모듈의 소스 텍스트 전체(문구 실존 검사용)"""
    return "\n".join(
        path.read_text(encoding="utf-8") for path in (_REPO_ROOT / "src").rglob("*.py")
    )


def _reason_prefix(reason: str) -> str:
    """사유 문구에서 자리표시자 안내를 뺀 앞부분"""
    prefix = reason
    for delimiter in _REASON_DELIMITERS:
        prefix = prefix.split(delimiter, 1)[0]
    return prefix.strip()


def _reason_corpus() -> str:
    """결과 사유 모듈의 소스와 문자열 상수(자리표시자는 `N`으로 정규화)"""
    modules = (
        importlib.import_module(_REASONS_MODULE_REL.removesuffix(".py").replace("/", ".")),
        importlib.import_module(_REASONS_EXTRA_MODULE_REL.removesuffix(".py").replace("/", ".")),
    )
    texts = [_read(_REASONS_MODULE_REL), _read(_REASONS_EXTRA_MODULE_REL)]
    texts.extend(
        value for module in modules for value in vars(module).values() if isinstance(value, str)
    )
    return re.sub(r"\{[^}]*\}", "N", "\n".join(texts))


def _identifier_table_problems(text: str) -> tuple[list[str], int]:
    """README 8절 식별자 표의 기준 식별자와 괄호 예시를 `src/`와 대조한 문제와 검사 수"""
    body, first_line = find_section(text, "8. 코드 식별자 명명")
    table = find_table(body, first_line, ("개념", "식별자"))
    symbols = _python_symbols()
    modules = _module_names()
    problems: list[str] = []
    checked = 0
    for row in table.rows:
        for span in code_spans(_PAREN_GROUP_RE.sub(" ", row.cells[1])):
            if not (_symbol_present(span, symbols) or span in modules):
                problems.append(
                    f"{_README_REL}:{row.line_no} 식별자 표 기준 식별자 없음: `{span}`"
                )
            checked += 1
        for group in _PAREN_GROUP_RE.findall(row.cells[1]):
            for span in code_spans(group):
                for token in span.split("."):
                    if not _symbol_present(token, symbols):
                        problems.append(
                            f"{_README_REL}:{row.line_no} 식별자 표 예시 없음: `{token}`"
                        )
                    checked += 1
    return problems, checked


def _encode_reason_table_problems(text: str) -> tuple[list[str], int]:
    """encode.md 3절 사유 표의 문구와 상태를 코드 기준 정의와 대조한 문제와 검사 수"""
    body, first_line = find_section(text, "3. 인코딩 결과 사유")
    table = find_table(body, first_line, ("사유", "상태", "조건", "쓰지 않음"))
    reasons_source = _reason_corpus()
    expected_states = _encode_reason_states()
    problems: list[str] = []
    checked = 0
    for row in table.rows:
        reason = strip_ticks(row.cells[0])
        prefix = _reason_prefix(reason)
        if not prefix or prefix not in reasons_source:
            problems.append(
                f"{_ENCODE_REL}:{row.line_no} 사유 '{reason}'의 기준 정의가"
                f" {_REASONS_MODULE_REL}에 없음"
            )
        expected_labels = {
            status_label(state, False) for state in expected_states.get(prefix, set())
        }
        if not expected_labels:
            problems.append(
                f"{_ENCODE_REL}:{row.line_no} 사유 '{reason}'의 기대 상태를 코드에서 찾지 못함"
            )
        elif _state_labels(row.cells[1]) != expected_labels:
            problems.append(
                f"{_ENCODE_REL}:{row.line_no} 사유 '{reason}' 상태 '{row.cells[1]}'가"
                f" 코드 기대 {sorted(expected_labels)}와 다름"
            )
        checked += 1
    return problems, checked


_GUI_STRING_SCAN_EXCLUDED = ("src/gui/help/",)
_TABLE_LINE_RE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|(?:\s*:?-+:?\s*\|)+\s*$")
_UNUSED_COLUMN_HEADER = "쓰지 않음"
_DOCSTRING_HOLDERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
# - 폐기어 레지스트리 전량 고정: 행 삭제나 오타로 검사 범위가 조용히 줄어드는 회귀를 막음
_EXPECTED_RETIRED_TERMS: tuple[str, ...] = (
    "소형 클립",
    "가분류",
    "예상후",
    "예상절감",
    "절감 효율",
    "화질 과다",
    "중과화질",
    "고도 과화질",
    "초과화질",
    "극저화질",
    "적정화질",
    "KF 불량",
    "키프레임 불량",
    "KF 교정",
    "키프레임 교정",
    "분류 복원",
    "폴더 분류 이동",
    "예외 목록",
    "이동 안 함",
    "이동 예정",
    "이동 완료",
    "인코딩 불필요",
    "예상 소요",
    "권장 작업",
    "시간 비효율",
    "절감 미미",
    "환경설정",
    "화질 비교",
    "프레임레이트",
    "무결성 검사",
    "검은 띠",
    "인코딩 중 자동 조정",
    "스캔",
    "교정",
    "절감",
    "과다",
    "낮음",
    "불량",
    "소요",
    "미미",
    "실익",
    "트랜스코딩",
    "원본 유지",
    "폴더 분류",
    "단축",
    "탐색",
    "계획 입구",
    "계획 출구",
    "사후 게이트",
    "사람 확인 게이트",
    "착수 사전 게이트",
    "계획 졸업 기준",
    "정책 졸업",
    "입주 기준",
    "현행 진실",
    "가드레일",
    "유령 링크",
    "유령 경로",
    "유령 행",
    "다음 한 걸음",
    "막힌 이유",
    "수평 분할",
    "졸업 요약",
    "즉시 중지로 바꾸기",
    "실행 취소",
    "고를 수 없는 파일",
    "진행 중 중단, 예상 크기가 원본보다 큼",
    "사전 예측, 예상 크기가 원본보다 큼",
    "변환 우선, 원본 대비",
    "작업 중에는 직접 지정을 바꿀 수 없습니다.",
    "지금 열 프리셋을 기본으로 바꾸고 열 너비를",
    "상한과 견줄지 고르는 설정입니다",
    "설정 이름, 설명 검색...",
    "사용자 지정 활성 화면을 지웠습니다.",
    "전체 화면을 그대로 씁니다.",
    "이 프로그램이 만든 파일인지 확인한 뒤 지워 주세요",
    "교체를 포기했습니다. 원본과 결과 파일이 모두 남아 있습니다.",
    "이미 지워졌거나 옮겨졌을 수 있습니다",
    "이어 하지 않음을 고른 뒤",
    "교체 대기 결과라 옮길 수 없습니다",
    "정리 창에서 골라 휴지통으로 옮깁니다",
    "지금까지의 로그와 실행 환경을 모아",
    "화소를 네모 그대로 키웁니다",
    "윤곽을 살리면서 매끈하게 키웁니다",
    "가장 또렷하게 키웁니다",
    "원본과 나란히 볼 화면을 고릅니다",
    "화질 지표 VMAF를 잴 수",
    "FFmpeg 경로, 자동 품질 조절, 실행 세부",
)


def _retired_terms() -> RetiredTerms:
    """공용 폐기어 레지스트리 로드"""
    return load_retired_terms(_REPO_ROOT)


def _docstring_ids(tree: ast.AST) -> set[int]:
    """모듈, 클래스, 함수 첫 문장 독스트링 상수 노드 id 집합"""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, _DOCSTRING_HOLDERS):
            continue
        body = getattr(node, "body", [])
        if not body:
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            ids.add(id(first.value))
    return ids


def _user_visible_strings(source: str) -> list[tuple[int, str]]:
    """소스에서 독스트링을 뺀 문자열 상수의 (1 기준 줄 번호, 값) 목록"""
    tree = ast.parse(source)
    docstrings = _docstring_ids(tree)
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


def _strip_unused_columns(text: str) -> str:
    """Markdown 표에서 `쓰지 않음` 열을 빼낸 본문

    - 폐기어는 그 열에 표준어와 함께 기록되므로 본문 검사에서 제외한다
    - 표 밖 줄과 `쓰지 않음` 열이 없는 표는 그대로 둔다
    """
    lines = text.splitlines()
    output: list[str] = []
    unused_index: int | None = None
    in_table = False
    index = 0
    while index < len(lines):
        line = lines[index]
        if not _TABLE_LINE_RE.match(line):
            in_table = False
            unused_index = None
            output.append(line)
            index += 1
            continue
        next_line = lines[index + 1] if index + 1 < len(lines) else ""
        is_separator = bool(_TABLE_SEPARATOR_RE.match(next_line))
        if not in_table and is_separator:
            in_table = True
            header = split_table_row(line)
            unused_index = (
                header.index(_UNUSED_COLUMN_HEADER)
                if _UNUSED_COLUMN_HEADER in header
                else None
            )
            output.append(line)
            index += 1
            continue
        if in_table and unused_index is not None and not is_separator:
            cells = split_table_row(line)
            if unused_index < len(cells):
                del cells[unused_index]
            output.append("| " + " | ".join(cells) + " |")
        else:
            output.append(line)
        index += 1
    return "\n".join(output)


def _gui_scan_paths() -> list[pathlib.Path]:
    """비-도움말 UI 폐기어 검사 대상(메시지 정의와 도움말 밖 GUI 모듈)"""
    paths = [_REPO_ROOT / "src" / "core" / "messages.py"]
    paths.extend(
        path
        for path in sorted((_REPO_ROOT / "src" / "gui").rglob("*.py"))
        if not any(part in path.as_posix() for part in _GUI_STRING_SCAN_EXCLUDED)
    )
    return paths


def _gui_string_problems(
    sources: list[tuple[str, str]], registry: RetiredTerms
) -> tuple[list[str], int]:
    """사용자 노출 문자열의 폐기어 문제(표시 이름:줄 용어)와 검사한 문자열 수"""
    terms = registry.terms_for(SCOPE_GUI_STRINGS)
    problems: list[str] = []
    checked = 0
    for label, source in sources:
        for line_no, text in _user_visible_strings(source):
            checked += 1
            problems.extend(
                f"{label}:{line_no} '{hit.term}'"
                for hit in find_term_hits(text, terms, registry.allow_contexts)
            )
    return problems, checked


def _terminology_body_problems(
    documents: list[tuple[str, str]], registry: RetiredTerms
) -> tuple[list[str], int]:
    """용어집 본문(`쓰지 않음` 열 제외)의 폐기어 문제와 검사한 줄 수"""
    terms = registry.terms_for(SCOPE_TERMINOLOGY_BODY)
    problems: list[str] = []
    checked = 0
    for label, text in documents:
        body = _strip_unused_columns(text)
        checked += sum(1 for line in body.splitlines() if line.strip())
        problems.extend(
            hit.describe(label)
            for hit in find_term_hits(body, terms, registry.allow_contexts)
        )
    return problems, checked


class TerminologySyncTests(unittest.TestCase):
    """용어 색인, 생성 표와 코드 계약 표 동기화 검사"""

    def test_domain_index_links_match_terminology_files(self) -> None:
        """도메인 문서 색인 표 링크와 직접 하위 용어 문서 양방향 일치"""
        table = _section_table(_README_REL, "도메인 문서 색인", ("문서", "다루는 범위"))
        self.assertGreater(len(table.rows), 0, f"{_README_REL} 도메인 문서 색인 행이 없음")
        indexed: dict[str, int] = {}
        for row in table.rows:
            targets = _MARKDOWN_LINK_RE.findall(row.cells[0])
            self.assertEqual(
                len(targets),
                1,
                f"{_README_REL}:{row.line_no} 색인 행 링크는 1개여야 함: {row.cells[0]!r}",
            )
            target = targets[0]
            self.assertNotIn(
                "#", target, f"{_README_REL}:{row.line_no} 색인 링크에 절 앵커 사용: {target}"
            )
            self.assertNotIn(
                target,
                indexed,
                f"{_README_REL}:{row.line_no} 색인 링크 중복: {target} (앞 줄 {indexed.get(target)})",
            )
            self.assertTrue(
                exists_exact_case(_TERMINOLOGY_DIR, target),
                f"{_README_REL}:{row.line_no} 색인 링크 대상이 대소문자까지 일치하지 않음: {target}",
            )
            indexed[target] = row.line_no
        actual = {
            path.name for path in _TERMINOLOGY_DIR.glob("*.md") if path.name != "README.md"
        }
        missing = sorted(actual - set(indexed))
        extra = sorted(set(indexed) - actual)
        self.assertEqual(
            (missing, extra),
            ([], []),
            f"{_README_REL} 도메인 문서 색인 불일치: 누락 {missing}, 색인에만 있음 {extra}",
        )

    def test_common_column_table_matches_generated(self) -> None:
        """common.md 생성 표가 열 계약에서 만든 4열 표와 같은지 읽기 전용 대조"""
        problems = column_contract_problems()
        self.assertEqual(problems, [], f"열 ID 계약 불일치: {problems}")
        expected = render_column_table()
        self.assertGreater(len(expected), 2, "생성 표에 데이터 행이 없음")
        self.assertEqual(len(expected), len(DEFAULT_COL_ORDER) + 2)
        for col, line in zip(DEFAULT_COL_ORDER, expected[2:], strict=True):
            cells = split_table_row(line)
            label = COLUMN_LABELS[COL_INDEX_TO_ID[col]]
            self.assertEqual(cells[0], label.short, f"열 인덱스 {col} 첫 열은 short: {line}")
            self.assertEqual(cells[1], label.full, f"열 인덱스 {col} full 불일치: {line}")
            self.assertEqual(cells[2], label.short, f"열 인덱스 {col} short 불일치: {line}")
            shown = HIDDEN_LABEL if col in DEFAULT_HIDDEN_COLS else VISIBLE_LABEL
            self.assertEqual(cells[3], shown, f"열 인덱스 {col} 기본 표시 불일치: {line}")
            self.assertNotIn("  ", line, f"생성 표에 열 폭 패딩이 들어감: {line}")
        text = read_document(_REPO_ROOT / _COMMON_REL)
        try:
            first_line, region = generated_region(text)
        except ValueError as exc:
            raise AssertionError(f"{_COMMON_REL}: {exc}") from exc
        self.assertEqual(
            region,
            expected,
            f"{_COMMON_REL}:{first_line} 생성 구간이 코드 기준 표와 다름"
            " (scripts/sync_terminology_tables.py --write로 재생성)",
        )
        self.assertEqual(document_problems(text), [])

    def test_manual_generated_table_edit_reported(self) -> None:
        """생성 구간 표를 손으로 고치면 경로와 줄을 담은 불일치로 보고"""
        text = read_document(_REPO_ROOT / _COMMON_REL)
        _, region = generated_region(text)
        self.assertGreater(len(region), 2, "생성 구간에 데이터 행이 없음")
        original = region[2]
        edited = text.replace(original, original[: original.rfind("| 표시 |")] + "| 숨김 |", 1)
        self.assertNotEqual(edited, text, "표 한 줄을 바꾸지 못함")
        problems = document_problems(edited)
        self.assertTrue(problems, "수동 편집한 생성 표를 통과시킴")
        self.assertIn(_COMMON_REL, problems[0])
        self.assertIn("생성 표 불일치", problems[0])
        self.assertIn("sync_terminology_tables.py --write", problems[0])

    def test_write_roundtrip_preserves_newline_and_is_idempotent(self) -> None:
        """임시 파일 `--write` 경로가 CRLF/LF를 보존하고 두 번 써도 같음"""
        table = render_column_table()
        for newline in ("\r\n", "\n"):
            with tempfile.TemporaryDirectory() as temp:
                path = pathlib.Path(temp) / "common.md"
                document = newline.join(
                    ["# 제목", "", BEGIN_MARKER, "| 낡은 | 표 |", END_MARKER, "", "끝"]
                )
                write_document(path, document + newline)
                updated = replace_generated_block(read_document(path), table)
                write_document(path, updated)
                first = read_document(path)
                self.assertIn(f"{BEGIN_MARKER}{newline}{table[0]}", first)
                if newline == "\r\n":
                    self.assertNotIn("\n", first.replace("\r\n", ""), "CRLF 문서에 LF가 섞임")
                else:
                    self.assertNotIn("\r", first, "LF 문서에 CR이 섞임")
                self.assertEqual(first, updated)
                write_document(path, replace_generated_block(first, table))
                self.assertEqual(read_document(path), first, "두 번째 쓰기가 결과를 바꿈")

    def test_quality_zone_table_matches_enum(self) -> None:
        """common.md 7.1절 화질 등급 표와 `QualityZone` 3종 대조"""
        table = _section_table(_COMMON_REL, "7.1 화질 등급", ("값", "조건", "쓰지 않음"))
        self.assertGreater(len(table.rows), 0, f"{_COMMON_REL} 7.1절 표 행이 없음")
        expected = {zone.value for zone in QualityZone}
        actual = {strip_ticks(row.cells[0]) for row in table.rows}
        self.assertEqual(len(table.rows), len(expected), f"{_COMMON_REL} 7.1절 행 수 불일치")
        self.assertEqual(actual, expected, f"{_COMMON_REL} 7.1절 화질 등급 값 불일치")

    def test_smart_action_table_matches_meta(self) -> None:
        """common.md 7.2절 권장 처리/판정 사유 17행과 `_SMART_ACTION_META` 대조"""
        table = _section_table(
            _COMMON_REL, "7.2 권장 처리와 판정 사유", ("판정(내부)", "권장 처리", "판정 사유", "쓰지 않음")
        )
        self.assertGreater(len(table.rows), 0, f"{_COMMON_REL} 7.2절 표 행이 없음")
        self.assertEqual(len(SmartAction), 17, "SmartAction 판정 종류가 17종이 아님")
        self.assertEqual(len(table.rows), len(SmartAction), f"{_COMMON_REL} 7.2절 행 수 불일치")
        seen: set[str] = set()
        for row in table.rows:
            key = strip_ticks(row.cells[0])
            try:
                action = SmartAction[key]
            except KeyError as exc:
                raise AssertionError(
                    f"{_COMMON_REL}:{row.line_no} 알 수 없는 판정 키 '{key}'"
                ) from exc
            seen.add(key)
            action_cell = row.cells[1].strip()
            label = action.action_label
            self.assertTrue(
                action_cell.startswith(label),
                f"{_COMMON_REL}:{row.line_no} '{key}' 권장 처리 '{action_cell}'가 '{label}'로 시작하지 않음",
            )
            remainder = action_cell[len(label) :].strip()
            self.assertTrue(
                remainder == "" or remainder.startswith("("),
                f"{_COMMON_REL}:{row.line_no} '{key}' 괄호 부기 외 추가 문구: '{remainder}'",
            )
            reason_items = [part.strip() for part in row.cells[2].split("/")]
            self.assertTrue(
                reason_items and action.reason_label in reason_items[0],
                f"{_COMMON_REL}:{row.line_no} '{key}' 판정 사유 '{row.cells[2]}'에"
                f" '{action.reason_label}' 없음",
            )
            extra_reasons = _ACTION_EXTRA_REASONS.get(action, ())
            self.assertEqual(
                reason_items[1:],
                [reason.value for reason in extra_reasons],
                f"{_COMMON_REL}:{row.line_no} '{key}' 판정 사유의 추가 축소 사유가"
                " DownscaleReason과 다름",
            )
        expected = {action.name for action in SmartAction}
        self.assertEqual(seen, expected, f"{_COMMON_REL} 7.2절 판정 키 집합 불일치")

    def test_encode_state_table_matches_batch_book(self) -> None:
        """encode.md 2절 상태 코드 표기/툴팁과 `EncodeState`, `encode_batch_book` 대조"""
        table = _section_table(
            _ENCODE_REL, "2. 인코딩 상태", ("코드 값", "화면 표기", "툴팁 문장")
        )
        self.assertGreater(len(table.rows), 0, f"{_ENCODE_REL} 2절 표 행이 없음")
        self.assertEqual(len(table.rows), len(EncodeState) + 2, f"{_ENCODE_REL} 2절 행 수 불일치")
        source = _all_source_text()
        checked = 0
        for row in table.rows:
            spans = code_spans(row.cells[0])
            if not spans:
                self.assertEqual(
                    row.cells[1],
                    STATUS_ENCODE_TARGET,
                    f"{_ENCODE_REL}:{row.line_no} 표기 전용 상태 불일치",
                )
                self.assertIn(
                    row.cells[2],
                    source,
                    f"{_ENCODE_REL}:{row.line_no} 표기 전용 툴팁 문구의 기준 정의 없음",
                )
                continue
            state = EncodeState(spans[0])
            paused = "일시중지" in row.cells[0]
            self.assertEqual(
                row.cells[1],
                status_label(state, paused),
                f"{_ENCODE_REL}:{row.line_no} '{spans[0]}' 화면 표기 불일치",
            )
            self.assertEqual(
                row.cells[2],
                status_tooltip(state, paused, ""),
                f"{_ENCODE_REL}:{row.line_no} '{spans[0]}' 툴팁 문장 불일치",
            )
            checked += 1
        self.assertGreater(checked, 0, f"{_ENCODE_REL} 2절 코드 상태 행을 읽지 못함")

    def test_encode_reason_table_matches_source(self) -> None:
        """encode.md 3절 결과 사유 문구와 상태가 encode_reasons 기준 정의와 맞는지 대조"""
        problems, checked = _encode_reason_table_problems(_read(_ENCODE_REL))
        self.assertEqual(problems, [])
        self.assertGreater(checked, 0, f"{_ENCODE_REL} 3절 사유 행을 읽지 못함")

    def test_encode_reason_state_mutation_detected(self) -> None:
        """3절 사유 표의 상태를 다른 상태로 바꾸면 검사가 실패로 보고"""
        text = _read(_ENCODE_REL)
        original = "| 원본 변경 또는 없음 | 건너뜀 |"
        self.assertIn(original, text, "변이 기준 행을 찾지 못함")
        mutated = text.replace(original, "| 원본 변경 또는 없음 | 실패 |", 1)
        self.assertNotEqual(mutated, text)
        problems, _checked = _encode_reason_table_problems(mutated)
        self.assertTrue(problems, "사유 상태를 '실패'로 바꾼 문서를 통과시킴")
        self.assertIn("원본 변경 또는 없음", problems[0])

    def test_terminology_reference_table_paths_and_symbols(self) -> None:
        """README.md 5절 기준 정의 표의 경로 실존과 심볼 정의 대조"""
        table = _section_table(_README_REL, "5. 기준 정의와 변경 절차", ("대상", "위치"))
        self.assertGreater(len(table.rows), 0, f"{_README_REL} 5절 표 행이 없음")
        path_checked = 0
        symbol_checked = 0
        for row in table.rows:
            spans = code_spans(row.cells[1])
            row_paths = [span for span in spans if "/" in span]
            for span in row_paths:
                self.assertTrue(
                    exists_exact_case(_REPO_ROOT, span) and (_REPO_ROOT / span).is_file(),
                    f"{_README_REL}:{row.line_no} 기준 정의 파일 없음: {span}",
                )
                path_checked += 1
            for span in spans:
                if "/" in span:
                    continue
                if span.endswith(".py"):
                    candidate = pathlib.PurePosixPath(row_paths[-1]).parent / span
                    self.assertTrue(
                        exists_exact_case(_REPO_ROOT, candidate.as_posix())
                        and (_REPO_ROOT / candidate).is_file(),
                        f"{_README_REL}:{row.line_no} 기준 정의 파일 없음: {candidate.as_posix()}",
                    )
                    path_checked += 1
                    continue
                if not row_paths:
                    continue
                defined = set().union(
                    *(
                        module_defined_symbols(_REPO_ROOT / path)
                        for path in row_paths
                        if exists_exact_case(_REPO_ROOT, path) and (_REPO_ROOT / path).is_file()
                    )
                )
                self.assertIn(
                    span,
                    defined,
                    f"{_README_REL}:{row.line_no} 기준 정의 심볼 없음: {row_paths[0]} `{span}`",
                )
                symbol_checked += 1
        self.assertGreater(path_checked, 0, f"{_README_REL} 5절 경로를 읽지 못함")
        self.assertGreater(symbol_checked, 0, f"{_README_REL} 5절 심볼을 읽지 못함")

    def test_terminology_identifier_table_symbols_exist(self) -> None:
        """README.md 8절 코드 식별자 표의 기준 식별자와 예시 심볼이 `src/`에 실존하는지 대조"""
        problems, checked = _identifier_table_problems(_read(_README_REL))
        self.assertEqual(problems, [])
        self.assertGreater(checked, 0, f"{_README_REL} 8절 식별자 예시를 읽지 못함")

    def test_terminology_identifier_table_mutation_detected(self) -> None:
        """8절 식별자 표의 기준 식별자를 없는 이름으로 바꾸면 검사가 실패로 보고"""
        text = _read(_README_REL)
        original = "| 절약 기준 설정 | `savings` (`SavingsConfig`, `analysis.savings`) |"
        self.assertIn(original, text, "변이 기준 행을 찾지 못함")
        mutated = text.replace(
            original,
            "| 절약 기준 설정 | `savings_bogus` (`SavingsConfig`, `analysis.savings`) |",
            1,
        )
        self.assertNotEqual(mutated, text)
        problems, _checked = _identifier_table_problems(mutated)
        self.assertTrue(problems, "없는 기준 식별자를 넣은 문서를 통과시킴")
        self.assertIn("savings_bogus", problems[0])


    def test_retired_terms_registry_covers_scopes_aliases_and_contexts(self) -> None:
        """공용 레지스트리가 다섯 적용 범위, 검색 별칭과 승인 문맥을 담는지 검증"""
        registry = _retired_terms()
        self.assertEqual(registry.scopes, SCOPE_NAMES)
        self.assertEqual(
            tuple(entry.term for entry in registry.terms),
            _EXPECTED_RETIRED_TERMS,
            "폐기어 레지스트리 항목이 고정 목록과 다름",
        )
        unscoped = [entry.term for entry in registry.terms if not entry.scopes]
        self.assertEqual(unscoped, [], "적용 범위가 없는 폐기어")
        for scope in SCOPE_NAMES:
            self.assertTrue(registry.terms_for(scope), f"적용 범위 '{scope}'에 폐기어가 없음")
        phrases = {context.phrase for context in registry.allow_contexts}
        for phrase in (
            "단축키",
            "제외된 과화질",
            "탐색기",
            "선택 폴더 탐색",
            "이진 탐색",
            "키프레임 교정",
        ):
            self.assertIn(phrase, phrases)
        self.assertIn("KEYFRAME_FIX", {context.code_context for context in registry.allow_contexts})
        for alias in ("프레임레이트", "소요", "단축", "재귀 탐색"):
            self.assertIn(alias, registry.search_aliases)
        for term in ("프레임레이트", "교정", "무결성 검사", "탐색"):
            self.assertIn(term, registry.terms_for(SCOPE_HELP_HTML))
        for scope in (SCOPE_USER_DOCS, SCOPE_OPERATING_DOCS):
            self.assertIn("계획 입구", registry.terms_for(scope))

    def test_retired_terms_loader_rejects_empty_scope(self) -> None:
        """적용 범위가 빈 폐기어 항목을 레지스트리 로더가 거부하는지 검증"""
        source = json.loads((_REPO_ROOT / REGISTRY_REL_PATH).read_text(encoding="utf-8"))
        source["terms"][0]["scopes"] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            target = root / REGISTRY_REL_PATH
            target.parent.mkdir(parents=True)
            target.write_text(json.dumps(source, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_retired_terms(root)

    def test_gui_user_strings_have_no_retired_terms(self) -> None:
        """메시지와 도움말 밖 GUI 문자열에 폐기어가 다시 들어오지 않았는지 검증"""
        registry = _retired_terms()
        sources = [
            (path.relative_to(_REPO_ROOT).as_posix(), path.read_text(encoding="utf-8"))
            for path in _gui_scan_paths()
        ]
        problems, checked = _gui_string_problems(sources, registry)
        self.assertEqual(problems, [], "비-도움말 UI 문자열에 폐기어 재유입")
        self.assertGreater(checked, 0, "검사한 GUI 문자열이 없음")

    def test_gui_retired_term_mutation_detected(self) -> None:
        """합성 GUI 문자열에 폐기어를 넣으면 파일/줄/용어로 보고하고 독스트링은 건너뜀"""
        registry = _retired_terms()
        term = registry.term("화질 비교")
        problems, checked = _gui_string_problems([("synthetic.py", f'MESSAGE = "{term}"\n')], registry)
        self.assertGreater(checked, 0)
        self.assertTrue(problems, "폐기어를 넣은 문자열을 통과시킴")
        self.assertIn(f"synthetic.py:1 '{term}'", problems[0])
        doc_only = f'"""{term} 설명"""\nMESSAGE = "정상"\n'
        doc_problems, _checked = _gui_string_problems([("synthetic.py", doc_only)], registry)
        self.assertEqual(doc_problems, [], "독스트링 설명을 사용자 노출 문자열로 오인")

    def test_terminology_body_has_no_retired_terms(self) -> None:
        """용어집 본문에서 `쓰지 않음` 열을 뺀 나머지에 폐기어가 없는지 검증"""
        registry = _retired_terms()
        documents = [
            (path.relative_to(_REPO_ROOT).as_posix(), path.read_text(encoding="utf-8"))
            for path in sorted(_TERMINOLOGY_DIR.glob("*.md"))
        ]
        problems, checked = _terminology_body_problems(documents, registry)
        self.assertEqual(problems, [], "용어집 본문에 폐기어 재유입")
        self.assertGreater(checked, 0, "검사한 용어집 본문 줄이 없음")

    def test_terminology_retired_term_mutation_detected(self) -> None:
        """`쓰지 않음` 열은 통과하고 본문에 넣은 폐기어는 줄과 함께 실패로 보고"""
        registry = _retired_terms()
        term = registry.term("화질 비교")
        header = "| 표준어 | 뜻 | 쓰지 않음 |\n|---|---|---|\n"
        unused_problems, _checked = _terminology_body_problems(
            [("synthetic.md", header + f"| 표준어 | 설명 | {term} |\n")], registry
        )
        self.assertEqual(unused_problems, [], "`쓰지 않음` 열의 폐기어 기록을 본문으로 오인")
        body_problems, _checked = _terminology_body_problems(
            [("synthetic.md", header + f"| 표준어 | {term} 설명 | |\n")], registry
        )
        self.assertTrue(body_problems, "본문에 넣은 폐기어를 통과시킴")
        self.assertIn(f"synthetic.md:3 '{term}'", body_problems[0])

    def test_approved_contexts_pass_and_mutation_fails(self) -> None:
        """승인 문맥의 `단축`, `교정`은 통과하고 문맥을 벗어난 표기는 실패로 보고"""
        registry = _retired_terms()
        approved = (
            "| 표준어 | 뜻 |\n"
            "|---|---|\n"
            "| 단축키 | 단축키 설정 |\n"
            "| 제외된 과화질 | N분 단축, 단축 없음 |\n"
            "| 키프레임 교정 | 키프레임 교정 대상 |\n"
        )
        problems, checked = _terminology_body_problems([("synthetic.md", approved)], registry)
        self.assertEqual(problems, [], "승인 문맥 표기를 폐기어로 오인")
        self.assertGreater(checked, 0)
        mutated = approved.replace("| 제외된 과화질 | N분 단축, 단축 없음 |", "| 비용 | N분 단축 |")
        mutated_problems, _checked = _terminology_body_problems(
            [("synthetic.md", mutated)], registry
        )
        self.assertTrue(mutated_problems, "승인 문맥을 벗어난 '단축'을 통과시킴")
        self.assertIn("'단축'", mutated_problems[0])


class TestTerminologyExactCase(unittest.TestCase):
    """소문자 용어 문서 사본에서 대문자 색인 표기를 실패로 검출"""

    def test_uppercase_index_target_fails(self) -> None:
        text = "## 도메인 문서 색인\n\n| 문서 | 다루는 범위 |\n|---|---|\n| [공통]({}) | 공통 |\n"
        case = TerminologySyncTests("test_domain_index_links_match_terminology_files")
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "common.md").write_text("# 공통\n", encoding="utf-8")
            with mock.patch(f"{__name__}._TERMINOLOGY_DIR", root):
                with mock.patch(f"{__name__}._read", return_value=text.format("common.md")):
                    case.test_domain_index_links_match_terminology_files()
                with (
                    mock.patch(f"{__name__}._read", return_value=text.format("Common.md")),
                    self.assertRaises(AssertionError),
                ):
                    case.test_domain_index_links_match_terminology_files()


if __name__ == "__main__":
    unittest.main()

"""폐기 용어, 금지 문자와 승인 문맥의 공용 레지스트리 로더

- `docs/terminology/retired_terms.json` 한 곳의 정의를 문서 테스트, 도움말 렌더링 테스트,
  비-도움말 UI 검사가 함께 읽는다
- 적용 범위 이름은 사용자 문서, 운영 문서, 도움말 HTML, GUI 문자열, 용어집 본문 다섯 가지로 고정한다
- 승인 문맥은 구문 안에 든 경우(phrase)와 같은 줄에 있는 경우(line)로 나누어 검사한다
"""

from __future__ import annotations

import html
import json
import pathlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from tests._repo_root import REPO_ROOT

REGISTRY_REL_PATH: str = "docs/terminology/retired_terms.json"
SCOPE_USER_DOCS: str = "user_docs"
SCOPE_OPERATING_DOCS: str = "operating_docs"
SCOPE_HELP_HTML: str = "help_html"
SCOPE_GUI_STRINGS: str = "gui_strings"
SCOPE_TERMINOLOGY_BODY: str = "terminology_body"
SCOPE_NAMES: tuple[str, ...] = (
    SCOPE_USER_DOCS,
    SCOPE_OPERATING_DOCS,
    SCOPE_HELP_HTML,
    SCOPE_GUI_STRINGS,
    SCOPE_TERMINOLOGY_BODY,
)
ALLOW_MODE_PHRASE: str = "phrase"
ALLOW_MODE_LINE: str = "line"
_ALLOW_MODES: tuple[str, ...] = (ALLOW_MODE_PHRASE, ALLOW_MODE_LINE)


@dataclass(frozen=True)
class ForbiddenChar:
    """금지 비ASCII 문자 하나의 표시 이름과 코드포인트"""

    label: str
    char: str
    codepoint: str


@dataclass(frozen=True)
class AllowContext:
    """폐기어를 승인하는 문맥

    - `mode`가 `phrase`이면 폐기어가 이 구문 안에 들어 있을 때만 승인한다
    - `mode`가 `line`이면 폐기어와 같은 줄에 이 구문이 있을 때 승인한다
    - `code_context`는 문맥을 만든 코드 상수(예: 목적 열거형)를 적는다
    """

    phrase: str
    terms: tuple[str, ...]
    mode: str
    code_context: str


@dataclass(frozen=True)
class RetiredTerm:
    """폐기어 하나와 그 적용 범위"""

    term: str
    scopes: frozenset[str]


@dataclass(frozen=True)
class TermHit:
    """본문에서 찾은 폐기어 위치(1 기준 줄 번호와 0 기준 열)"""

    term: str
    line_no: int
    column: int

    def describe(self, label: str) -> str:
        """`경로:줄 폐기어` 형식의 보고 문구"""
        return f"{label}:{self.line_no} '{self.term}'"


@dataclass(frozen=True)
class RetiredTerms:
    """레지스트리 전체 정의와 범위별 조회"""

    scopes: tuple[str, ...]
    terms: tuple[RetiredTerm, ...]
    forbidden_chars: tuple[ForbiddenChar, ...]
    allow_contexts: tuple[AllowContext, ...]
    search_aliases: tuple[str, ...]

    def terms_for(self, scope: str) -> tuple[str, ...]:
        """적용 범위에 등록된 폐기어 목록(정의 순서)"""
        if scope not in self.scopes:
            raise ValueError(f"알 수 없는 적용 범위: {scope}")
        return tuple(term.term for term in self.terms if scope in term.scopes)

    def term(self, term: str) -> str:
        """등록된 폐기어 원문(테스트가 문자열을 직접 적지 않게 조회)"""
        for entry in self.terms:
            if entry.term == term:
                return entry.term
        raise KeyError(f"레지스트리에 없는 폐기어: {term}")

    def forbidden_char(self, char: str) -> ForbiddenChar:
        """금지 문자 원문으로 정의 조회"""
        for entry in self.forbidden_chars:
            if entry.char == char:
                return entry
        raise KeyError(f"레지스트리에 없는 금지 문자: {char!r}")


def _require_string_list(value: object, label: str) -> list[str]:
    """문자열 배열 필드 검증"""
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{REGISTRY_REL_PATH}: '{label}'는 비어 있지 않은 문자열 배열이어야 함")
    return [str(item) for item in value]


def _scope_list(value: object, label: str) -> list[str]:
    """폐기어 항목의 적용 범위 배열 검증, 범위가 하나 이상 있어야 함"""
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) and item for item in value)
    ):
        raise ValueError(f"{REGISTRY_REL_PATH}: '{label}'는 하나 이상의 문자열 배열이어야 함")
    return [str(item) for item in value]


def load_retired_terms(root: pathlib.Path | None = None) -> RetiredTerms:  # noqa: C901 - 레지스트리 세 절을 순서대로 검증하는 파서
    """레지스트리 JSON을 읽어 구조와 범위 참조를 검증한 정의를 반환"""
    source = (root or REPO_ROOT) / REGISTRY_REL_PATH
    data = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{REGISTRY_REL_PATH}: 최상위는 객체여야 함")
    scopes = tuple(_require_string_list(data.get("scopes"), "scopes"))
    if scopes != SCOPE_NAMES:
        raise ValueError(f"{REGISTRY_REL_PATH}: 적용 범위는 {list(SCOPE_NAMES)} 순서여야 함")

    terms: list[RetiredTerm] = []
    for entry in list(data.get("terms") or []):
        if not isinstance(entry, dict):
            raise ValueError(f"{REGISTRY_REL_PATH}: terms 항목은 객체여야 함")
        text = entry.get("term")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{REGISTRY_REL_PATH}: terms 항목의 term이 비어 있음")
        entry_scopes = frozenset(_scope_list(entry.get("scopes"), f"{text} scopes"))
        unknown = entry_scopes - set(scopes)
        if unknown:
            raise ValueError(f"{REGISTRY_REL_PATH}: '{text}'의 알 수 없는 범위 {sorted(unknown)}")
        if any(term.term == text for term in terms):
            raise ValueError(f"{REGISTRY_REL_PATH}: 폐기어 중복 '{text}'")
        terms.append(RetiredTerm(term=text, scopes=entry_scopes))
    if not terms:
        raise ValueError(f"{REGISTRY_REL_PATH}: terms가 비어 있음")

    char_entries: list[ForbiddenChar] = []
    for entry in list(data.get("forbidden_chars") or []):
        if not isinstance(entry, dict):
            raise ValueError(f"{REGISTRY_REL_PATH}: forbidden_chars 항목은 객체여야 함")
        label = str(entry.get("label") or "")
        char = str(entry.get("char") or "")
        codepoint = str(entry.get("codepoint") or "")
        if not label or len(char) != 1 or not codepoint.startswith("U+"):
            raise ValueError(f"{REGISTRY_REL_PATH}: 금지 문자 항목이 불완전함 ({label!r})")
        if int(codepoint[2:], 16) != ord(char):
            raise ValueError(f"{REGISTRY_REL_PATH}: '{label}' 코드포인트가 문자와 다름")
        char_entries.append(ForbiddenChar(label=label, char=char, codepoint=codepoint))
    if not char_entries:
        raise ValueError(f"{REGISTRY_REL_PATH}: forbidden_chars가 비어 있음")

    allow_entries: list[AllowContext] = []
    term_texts = {term.term for term in terms}
    for entry in list(data.get("allow_contexts") or []):
        if not isinstance(entry, dict):
            raise ValueError(f"{REGISTRY_REL_PATH}: allow_contexts 항목은 객체여야 함")
        phrase = str(entry.get("phrase") or "")
        mode = str(entry.get("mode") or "")
        covered = tuple(_require_string_list(entry.get("terms"), "allow_contexts terms"))
        if not phrase or mode not in _ALLOW_MODES:
            raise ValueError(f"{REGISTRY_REL_PATH}: 승인 문맥 '{phrase}'의 phrase/mode 오류")
        if any(term not in term_texts for term in covered):
            raise ValueError(f"{REGISTRY_REL_PATH}: 승인 문맥 '{phrase}'가 미등록 폐기어를 가리킴")
        allow_entries.append(
            AllowContext(
                phrase=phrase,
                terms=covered,
                mode=mode,
                code_context=str(entry.get("code_context") or ""),
            )
        )

    return RetiredTerms(
        scopes=scopes,
        terms=tuple(terms),
        forbidden_chars=tuple(char_entries),
        allow_contexts=tuple(allow_entries),
        search_aliases=tuple(_require_string_list(data.get("search_aliases"), "search_aliases")),
    )


_BLOCK_BOUNDARY_RE: re.Pattern[str] = re.compile(
    r"</(?:p|div|li|tr|table|ul|ol|h[1-6]|blockquote|section)\s*>|<br\s*/?>",
    re.IGNORECASE,
)


def strip_html_tags(html_text: str) -> str:
    """HTML 태그를 지우고 블록 경계를 줄바꿈으로 나눈 뒤 문자 참조를 해석한 가시 본문"""
    stripped = re.sub(r"<[^>]+>", "", _BLOCK_BOUNDARY_RE.sub("\n", html_text))
    return html.unescape(stripped)


def _line_no(text: str, index: int) -> int:
    """0 기준 위치의 1 기준 줄 번호"""
    return text.count("\n", 0, index) + 1


def _phrase_spans(text: str, phrase: str) -> list[tuple[int, int]]:
    """문구가 나타나는 모든 구간(시작, 끝)"""
    return [(match.start(), match.end()) for match in re.finditer(re.escape(phrase), text)]


def find_term_hits(
    text: str,
    terms: Sequence[str],
    allow_contexts: Sequence[AllowContext] = (),
) -> tuple[TermHit, ...]:
    """본문에서 승인 문맥 밖에 나타난 폐기어 위치 목록

    - 구문 승인은 폐기어 구간이 승인 구문 안에 완전히 들어 있을 때만 적용한다
    - 줄 승인은 같은 줄에 승인 구문이 있을 때 적용한다
    """
    phrase_spans: dict[str, list[tuple[int, int]]] = {}
    allowed_lines: dict[str, set[int]] = {}
    for context in allow_contexts:
        for term in context.terms:
            if context.mode == ALLOW_MODE_PHRASE:
                phrase_spans.setdefault(term, []).extend(_phrase_spans(text, context.phrase))
            else:
                allowed_lines.setdefault(term, set()).update(
                    _line_no(text, start) for start, _end in _phrase_spans(text, context.phrase)
                )

    hits: list[TermHit] = []
    for term in terms:
        spans = phrase_spans.get(term, [])
        line_set = allowed_lines.get(term, set())
        for match in re.finditer(re.escape(term), text):
            if any(start <= match.start() and match.end() <= end for start, end in spans):
                continue
            line_no = _line_no(text, match.start())
            if line_no in line_set:
                continue
            hits.append(TermHit(term=term, line_no=line_no, column=match.start()))
    return tuple(hits)


def find_forbidden_chars(
    text: str, chars: Sequence[ForbiddenChar]
) -> tuple[ForbiddenChar, ...]:
    """본문에 들어온 금지 문자 목록(중복 없이 정의 순서)"""
    return tuple(entry for entry in chars if entry.char in text)

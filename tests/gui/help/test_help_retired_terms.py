"""F1 도움말 4탭의 폐기어, 금지 문자, 용어 사전 무결성과 검색 별칭 검증

- `docs/terminology/retired_terms.json`의 공용 레지스트리를 읽어 화면별 목록을 중복 정의하지 않음
- 검색 전용 별칭은 검색에는 걸리되 렌더링된 가시 본문에는 나오지 않아야 함
"""

import os
import re
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.config import ClassifierConfig
from src.gui.help.glossary_data import GLOSSARY_TERMS
from src.gui.help.glossary_view import (
    GLOSSARY_ALL_CATEGORY,
    build_glossary_html,
    filter_glossary_terms,
)
from src.gui.help.help_concepts_page import build_concepts_html
from src.gui.help.help_guide_pages import build_guide_html, build_syntax_shortcuts_html
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from tests.tools._retired_terms import (
    ALLOW_MODE_LINE,
    SCOPE_HELP_HTML,
    RetiredTerms,
    find_forbidden_chars,
    find_term_hits,
    load_retired_terms,
)

_APP = QApplication.instance() or QApplication([])

_BLOCK_BOUNDARY_RE = re.compile(
    r"</(?:p|div|li|tr|table|ul|ol|h[1-6]|blockquote|section)\s*>|<br\s*/?>",
    re.IGNORECASE,
)


def _strip_tags(html_text: str) -> str:
    """HTML 태그를 지워 화면에 보이는 글자만 남기고 블록 경계는 줄바꿈으로 나눔"""
    return re.sub(r"<[^>]+>", "", _BLOCK_BOUNDARY_RE.sub("\n", html_text))


def _rendered_pages() -> dict[str, str]:
    """F1 도움말 4개 탭의 가시 본문(라이트, 다크 배색 포함)"""
    config = ClassifierConfig()
    return {
        "guide": _strip_tags(build_guide_html(LIGHT_PALETTE, None, config)),
        "concepts": _strip_tags(build_concepts_html(LIGHT_PALETTE, config)),
        "syntax": _strip_tags(build_syntax_shortcuts_html(LIGHT_PALETTE)),
        "glossary": _strip_tags(build_glossary_html(GLOSSARY_TERMS, config, LIGHT_PALETTE)),
        "guide_dark": _strip_tags(build_guide_html(DARK_PALETTE, None, config)),
        "concepts_dark": _strip_tags(build_concepts_html(DARK_PALETTE, config)),
        "syntax_dark": _strip_tags(build_syntax_shortcuts_html(DARK_PALETTE)),
        "glossary_dark": _strip_tags(build_glossary_html(GLOSSARY_TERMS, config, DARK_PALETTE)),
    }


def _page_offenders(pages: dict[str, str], registry: RetiredTerms) -> list[str]:
    """페이지별 폐기어 문제(`페이지:줄 용어`) 목록"""
    return [
        f"{page}:{hit.line_no} '{hit.term}'"
        for page, text in pages.items()
        for hit in find_term_hits(
            text, registry.terms_for(SCOPE_HELP_HTML), registry.allow_contexts
        )
    ]


class HelpRenderedRetiredTermsTests(unittest.TestCase):
    """4개 탭의 렌더링 본문에 폐기어와 금지 문자가 없는지 검증"""

    def test_rendered_tabs_have_no_retired_terms(self) -> None:
        """안내, 판정 원리, 고급 활용, 용어 사전 탭 전체에 폐기어가 없는지 검증"""
        registry = load_retired_terms()
        self.assertTrue(registry.terms_for(SCOPE_HELP_HTML), "도움말 적용 범위에 폐기어가 없음")
        pages = _rendered_pages()
        for page, text in pages.items():
            self.assertTrue(text.strip(), f"{page} 탭 렌더링 결과가 비어 있음")
        self.assertEqual(_page_offenders(pages, registry), [], "도움말 4탭에 폐기어 재유입")

    def test_rendered_tabs_have_no_forbidden_chars(self) -> None:
        """4개 탭의 렌더링 본문에 금지 비ASCII 문자가 없는지 검증"""
        registry = load_retired_terms()
        offenders: list[str] = []
        for page, text in _rendered_pages().items():
            offenders.extend(
                f"{page} '{entry.label}' ({entry.codepoint})"
                for entry in find_forbidden_chars(text, registry.forbidden_chars)
            )
        self.assertEqual(offenders, [], "도움말 본문에 금지 문자 재유입")

    def test_retired_term_mutation_in_rendered_page_detected(self) -> None:
        """실제 렌더링 페이지 뒤에 폐기어를 붙이면 페이지 검사가 실패로 보고"""
        registry = load_retired_terms()
        term = registry.term("화질 비교")
        pages = _rendered_pages()
        pages["glossary"] += _strip_tags(f"<p>{term} 설정</p>")
        offenders = _page_offenders(pages, registry)
        self.assertTrue(offenders, "렌더링 페이지에 붙인 폐기어를 통과시킴")
        self.assertTrue(offenders[0].startswith("glossary:"))
        self.assertIn(f"'{term}'", offenders[0])

    def test_line_approved_term_detected_outside_its_block(self) -> None:
        """줄 승인 문맥이 있는 페이지라도 다른 블록의 `단축`은 검출하는지 검증"""
        registry = load_retired_terms()
        term = registry.term("단축")
        line_contexts = [
            context
            for context in registry.allow_contexts
            if context.mode == ALLOW_MODE_LINE and term in context.terms
        ]
        self.assertTrue(line_contexts, "`단축`의 줄 승인 문맥이 없음")
        raw = build_glossary_html(GLOSSARY_TERMS, ClassifierConfig(), LIGHT_PALETTE)
        visible = _strip_tags(raw)
        self.assertIn(line_contexts[0].phrase, visible, "줄 승인 문맥 문구가 페이지에 없음")
        mutated = _strip_tags(raw + f"<p>3분 {term} 예시</p>")
        hits = [
            hit
            for hit in find_term_hits(
                mutated, registry.terms_for(SCOPE_HELP_HTML), registry.allow_contexts
            )
            if hit.term == term
        ]
        self.assertEqual(len(hits), 1, "승인 문맥 밖의 `단축`을 통과시킴")


class GlossaryTermIntegrityTests(unittest.TestCase):
    """용어 사전 항목의 중복 이름과 빈 설명 금지 검증"""

    def test_terms_are_unique(self) -> None:
        """용어 이름이 중복되지 않는지 검증"""
        names = [term.term for term in GLOSSARY_TERMS]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        self.assertEqual(duplicates, [], "용어 사전 이름 중복")

    def test_every_term_has_a_description(self) -> None:
        """모든 용어의 설명이 비어 있지 않은지 검증"""
        empty = [term.term for term in GLOSSARY_TERMS if not term.desc.strip()]
        self.assertEqual(empty, [], "설명이 빈 용어")


class GlossarySearchAliasTests(unittest.TestCase):
    """검색 전용 별칭이 검색에 걸리되 가시 본문에 나오지 않는지 검증"""

    def test_search_aliases_reach_terms_but_stay_out_of_visible_text(self) -> None:
        """레지스트리의 검색 별칭이 검색을 통과하고 렌더링 본문에는 없는지 검증"""
        registry = load_retired_terms()
        config = ClassifierConfig()
        for alias in registry.search_aliases:
            with self.subTest(alias=alias):
                found = filter_glossary_terms(alias, GLOSSARY_ALL_CATEGORY)
                self.assertTrue(found, f"검색 별칭 '{alias}'로 찾은 용어가 없음")
                visible = _strip_tags(build_glossary_html(found, config, DARK_PALETTE))
                self.assertNotIn(alias, visible)


if __name__ == "__main__":
    unittest.main(verbosity=2)

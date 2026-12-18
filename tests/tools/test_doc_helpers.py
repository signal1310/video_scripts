"""`tests/tools/_doc_helpers.py`의 표/기준 코드/앵커/선정 이유 파서 단위 테스트"""

from __future__ import annotations

import pathlib
import tempfile
import unittest
from typing import Any

from tests._repo_root import REPO_ROOT as _REPO_ROOT
from tests.tools._doc_helpers import (
    accidental_tilde_strikethrough_problems,
    anchor_link_problems,
    criteria_tune_coverage_uses_mult,
    evaluate_constant_row,
    exists_exact_case,
    find_section,
    find_table,
    heading_anchors,
    local_markdown_links,
    missing_numbers,
    operator_segments,
    policy_anchor_problems,
    reason_review_row_problems,
    reference_code_problems,
    reference_line_problems,
    strip_ticks,
    token_present,
)

_SCALAR_CHECK: list[dict[str, Any]] = [{"module": "fake", "symbol": "FOO", "format": "scalar"}]
_DOC = "docs/policy/evaluation.md"


class TestConstantRowComparison(unittest.TestCase):
    """값 열 비교가 값/순서/키 대응 불일치에 실패하고 4열 실측 수치에는 반응하지 않는지 검증"""

    def _resolve(self, value: float) -> Any:
        return lambda _module, _symbol: value

    def test_value_mismatch_fails(self) -> None:
        cells = ("`FOO`", "코드", "`1.5` (설명)", "실측 2026-12-05 값 9.9", "한계")
        self.assertEqual(evaluate_constant_row(cells, 2, _SCALAR_CHECK, self._resolve(1.5)), [])
        problems = evaluate_constant_row(cells, 2, _SCALAR_CHECK, self._resolve(2.5))
        self.assertTrue(problems, "현행 값이 어긋나면 문제가 보고되어야 함")

    def test_measured_column_change_is_ignored(self) -> None:
        cells_a = ("`FOO`", "코드", "`1.5` (설명)", "실측 9.9", "한계")
        cells_b = ("`FOO`", "코드", "`1.5` (설명)", "과거 표본 1.1, 7.7, 날짜", "한계")
        for cells in (cells_a, cells_b):
            self.assertEqual(
                evaluate_constant_row(cells, 2, _SCALAR_CHECK, self._resolve(1.5)),
                [],
                "4열 실측 근거가 바뀌어도 통과해야 함",
            )

    def test_mapping_compares_numbers_not_spelling(self) -> None:
        checks = [{"module": "fake", "symbol": "MAP", "format": "mapping"}]
        resolver = lambda _module, _symbol: {"libsvtav1": 2.38}  # noqa: E731
        cells = ("`MAP`", "코드", "`libsvtav1 2.380`", "실측", "한계")
        self.assertEqual(
            evaluate_constant_row(cells, 2, checks, resolver),
            [],
            "2.380과 2.38은 같은 숫자로 봐야 함",
        )

    def test_ordered_values_keep_position(self) -> None:
        checks = [
            {
                "format": "ordered",
                "symbols": [
                    {"module": "fake", "symbol": "A_HW"},
                    {"module": "fake", "symbol": "A_CPU"},
                ],
            }
        ]
        values = {"A_HW": 3.0, "A_CPU": 2.0}
        resolver = lambda _module, symbol: values[symbol]  # noqa: E731
        self.assertEqual(
            evaluate_constant_row(("`X`", "코드", "`3` / `2`", "실측", "한계"), 2, checks, resolver),
            [],
        )
        swapped = ("`X`", "코드", "`2` / `3`", "실측", "한계")
        self.assertTrue(
            evaluate_constant_row(swapped, 2, checks, resolver),
            "순서가 바뀌면 값이 모두 있어도 실패해야 함",
        )

    def test_mapping_key_and_number_must_share_span(self) -> None:
        checks = [{"module": "fake", "symbol": "MAP", "format": "mapping"}]
        resolver = lambda _module, _symbol: {"hevc_nvenc": 3.25}  # noqa: E731
        split_cell = ("`MAP`", "코드", "`hevc_nvenc` `3.25`", "실측", "한계")
        self.assertTrue(
            evaluate_constant_row(split_cell, 2, checks, resolver),
            "키와 숫자가 다른 코드 구간이면 실패해야 함",
        )
        swapped_cell = ("`MAP`", "코드", "`hevc_nvenc 2.41`, `h264_nvenc 3.25`", "실측", "한계")
        swapped = lambda _module, _symbol: {"hevc_nvenc": 3.25, "h264_nvenc": 2.41}  # noqa: E731
        self.assertTrue(
            evaluate_constant_row(swapped_cell, 2, checks, swapped),
            "키별 값이 서로 바뀌면 실패해야 함",
        )

    def test_section_and_table_parse(self) -> None:
        text = "# 제목\n## 표 절\n| 키 | 값 |\n|---|---|\n| `A` | `1` |\n"
        body, first_line = find_section(text, "표 절")
        table = find_table(body, first_line, ["키", "값"])
        self.assertEqual(len(table.rows), 1)
        self.assertEqual(table.rows[0].line_no, 5)
        self.assertEqual(strip_ticks(table.rows[0].cells[0]), "A")


class TestDecideCoverageFormula(unittest.TestCase):
    """decide 표본 부족 비교식의 곱셈 양쪽 피연산자와 함수 범위를 검증"""

    def _decide(self, condition: str, name: str = "decide") -> str:
        return f"def {name}(measured, assigned, criteria):\n    if {condition}:\n        return True\n    return False\n"

    def test_real_condition_passes(self) -> None:
        source = self._decide(
            "assigned == 0 or len(measured) < criteria.min_tune_coverage * assigned"
        )
        self.assertTrue(criteria_tune_coverage_uses_mult(source))

    def test_wrong_multiplication_operand_fails(self) -> None:
        for condition in (
            "len(measured) < criteria.min_tune_coverage * 2",
            "len(measured) < criteria.min_tune_coverage * other",
            "len(measured) < 1.5 * criteria.min_tune_coverage",
        ):
            with self.subTest(condition=condition):
                self.assertFalse(criteria_tune_coverage_uses_mult(self._decide(condition)))

    def test_non_multiplication_or_wrong_compare_fails(self) -> None:
        for condition in (
            "len(measured) < criteria.min_tune_coverage + assigned",
            "total < criteria.min_tune_coverage * assigned",
        ):
            with self.subTest(condition=condition):
                self.assertFalse(criteria_tune_coverage_uses_mult(self._decide(condition)))

    def test_requires_the_named_function(self) -> None:
        condition = "len(measured) < criteria.min_tune_coverage * assigned"
        source = self._decide(condition, name="other")
        self.assertFalse(criteria_tune_coverage_uses_mult(source))
        self.assertFalse(criteria_tune_coverage_uses_mult(source, "missing"))


class TestBoundaryHelpers(unittest.TestCase):
    """경계 토큰과 연산자 조각 비교가 부분 문자열을 통과시키지 않는지 검증"""

    def test_token_boundary(self) -> None:
        self.assertTrue(token_present("`TRAPEZOIDS = 400`", "TRAPEZOIDS = 400"))
        self.assertFalse(token_present("`TRAPEZOIDS = 4000`", "TRAPEZOIDS = 400"))
        self.assertTrue(token_present("값은 95% 초과면", "95%"))
        self.assertFalse(token_present("값은 195% 초과면", "95%"))

    def test_operator_segments_pair_nearest_number(self) -> None:
        text = "BD-Rate > `+2.0%`인 표본 `>= 2`개"
        greater = operator_segments(text, ">")
        self.assertEqual(len(greater), 1)
        self.assertEqual(missing_numbers(greater[0], [2.0]), [])
        self.assertEqual(missing_numbers(greater[0], [9.0]), [9.0])
        at_least = operator_segments(text, ">=")
        self.assertEqual(len(at_least), 1)
        self.assertEqual(missing_numbers(at_least[0], [2.0]), [])
        self.assertEqual(missing_numbers(at_least[0], [3.0]), [3.0])


class TestReferenceCodeHelpers(unittest.TestCase):
    """기준 코드 파일/심볼(클래스 멤버 포함) 파서의 통과와 실패 사례"""

    def test_missing_file_reported(self) -> None:
        problems = reference_line_problems(
            _REPO_ROOT, _DOC, "- **기준 코드**: `src/core/no_module_here.py`", 1
        )
        self.assertTrue(problems, "없는 파일은 실패해야 함")
        self.assertIn("no_module_here.py", problems[0])

    def test_missing_symbol_reported(self) -> None:
        line = "- **기준 코드**: `src/core/quality_target.py`(`NO_SUCH_SYMBOL`)"
        problems = reference_line_problems(_REPO_ROOT, _DOC, line, 1)
        self.assertTrue(problems, "없는 모듈 심볼은 실패해야 함")
        self.assertIn("NO_SUCH_SYMBOL", problems[0])

    def test_missing_class_member_reported(self) -> None:
        line = "- **기준 코드**: `src/service/session.py`(`_no_such_member`)"
        problems = reference_line_problems(_REPO_ROOT, _DOC, line, 1)
        self.assertTrue(problems, "최상위 클래스 직계 멤버가 아니면 실패해야 함")
        self.assertIn("_no_such_member", problems[0])

    def test_class_member_and_directory_group_pass(self) -> None:
        line = (
            "- **기준 코드**: `src/service/session.py`(`_rebuild_exception_rules`),"
            " `src/core/analysis/`(`file_manager.py`, `file_fingerprint.py`)"
        )
        self.assertEqual(reference_line_problems(_REPO_ROOT, _DOC, line, 1), [])

    def test_parenthetical_without_backtick_symbol_reported(self) -> None:
        line = "- **기준 코드**: `src/core/quality_target.py`(심볼 이름 없음)"
        problems = reference_line_problems(_REPO_ROOT, _DOC, line, 1)
        self.assertTrue(problems, "백틱 없는 괄호는 심볼 검사를 건너뛰지 말고 실패해야 함")
        self.assertIn("백틱 심볼 없음", problems[0])


class TestAnchorHelpers(unittest.TestCase):
    """GFM 앵커 생성과 로컬 링크(대상 파일, 앵커) 실패 사례"""

    def test_space_korean_and_duplicate_headings(self) -> None:
        text = "# Hello World\n## 한글 제목\n## 같은 제목\n## 같은 제목\n"
        self.assertEqual(
            heading_anchors(text), ["hello-world", "한글-제목", "같은-제목", "같은-제목-1"]
        )

    def test_punctuation_removed_from_anchor(self) -> None:
        text = "# Hello, World! (v2)\n## 제목: 부제\n"
        self.assertEqual(heading_anchors(text), ["hello-world-v2", "제목-부제"])

    def test_duplicate_suffix_stays_unique(self) -> None:
        text = "# A\n## A\n### A-1\n"
        self.assertEqual(heading_anchors(text), ["a", "a-1", "a-1-1"])

    def test_code_fence_heading_is_ignored(self) -> None:
        self.assertEqual(heading_anchors("```\n# not-heading\n```\n# Real\n"), ["real"])

    def test_external_links_are_ignored(self) -> None:
        text = "[a](https://example.com/x)\n[b](mailto:x@example.com)\n[c](#실제)\n"
        self.assertEqual(local_markdown_links(text), [(3, "#실제")])
        self.assertEqual(
            anchor_link_problems(
                _REPO_ROOT, _DOC, "[a](https://example.com/x)\n[b](mailto:x@example.com)\n"
            ),
            [],
            "외부 링크는 로컬 링크로 검사하지 않아야 함",
        )

    def test_fenced_example_link_is_ignored(self) -> None:
        text = "```\n[x](no_such_doc.md)\n```\n# 절\n[ok](#절)\n"
        self.assertEqual(local_markdown_links(text), [(5, "#절")])
        self.assertEqual(
            anchor_link_problems(_REPO_ROOT, _DOC, text),
            [],
            "코드 펜스 안 예제 링크는 검사하지 않아야 함",
        )

    def test_missing_anchor_reported(self) -> None:
        problems = anchor_link_problems(_REPO_ROOT, _DOC, "[본문](#없는-절)\n")
        self.assertTrue(problems, "없는 앵커는 실패해야 함")
        self.assertIn("#없는-절", problems[0])

    def test_missing_target_file_reported(self) -> None:
        problems = anchor_link_problems(_REPO_ROOT, _DOC, "[문서](no_such_doc.md)\n")
        self.assertTrue(problems, "없는 링크 대상 파일은 실패해야 함")
        self.assertIn("no_such_doc.md", problems[0])

    def test_missing_anchor_in_target_file_reported(self) -> None:
        problems = anchor_link_problems(_REPO_ROOT, _DOC, "[문서](analysis.md#없는-절)\n")
        self.assertTrue(problems, "다른 파일의 없는 앵커는 실패해야 함")
        self.assertIn("analysis.md#없는-절", problems[0])


class TestReasonReviewHelpers(unittest.TestCase):
    """선정 이유 확인 목록과 도메인 표의 행 이름 불일치 실패 사례"""

    _REVIEW = (
        "## 1. 판정\n\n"
        "| 항목과 코드 | 현행 값/동작 | 확인된 근거 | 별도 검토에 남길 이유 |\n"
        "|---|---|---|---|\n"
        "| 없는 항목 (`a.py`) | 값 | 근거 | 이유 |\n"
    )
    _DOMAIN = (
        "## 선정 이유 미확인 항목\n\n"
        "| 확인 목록의 항목 | 이 문서의 절 | 이유를 확인하지 못한 내용 |\n"
        "|---|---|---|\n"
        "| 다른 항목 | 절 | 이유 |\n"
    )

    def test_row_mismatch_reported_both_ways(self) -> None:
        problems = reason_review_row_problems(self._REVIEW, self._DOMAIN, _DOC, "1. 판정")
        joined = "\n".join(problems)
        self.assertIn("없는 항목", joined, "확인 목록에만 있는 행은 실패해야 함")
        self.assertIn("다른 항목", joined, "도메인 표에만 있는 행은 실패해야 함")

    def test_merged_row_alias_is_allowed(self) -> None:
        review = self._REVIEW.replace("없는 항목", "합산 항목")
        doc = self._DOMAIN.replace(
            "| 다른 항목 | 절 | 이유 |",
            "| 첫 항목 | 절 | 이유 |\n| 둘째 항목 | 절 | 이유 |",
        )
        problems = reason_review_row_problems(
            review,
            doc,
            _DOC,
            "1. 판정",
            aliases={"합산 항목": ("첫 항목", "둘째 항목")},
        )
        self.assertEqual(problems, [])

    def test_alias_missing_covered_row_reported(self) -> None:
        review = self._REVIEW.replace("없는 항목", "합산 항목")
        doc = self._DOMAIN.replace("다른 항목", "첫 항목")
        problems = reason_review_row_problems(
            review,
            doc,
            _DOC,
            "1. 판정",
            aliases={"합산 항목": ("첫 항목", "둘째 항목")},
        )
        joined = "\n".join(problems)
        self.assertIn("둘째 항목", joined, "별칭이 덮는 행이 없으면 실패해야 함")
        self.assertIn("대응 행 없음", joined)

    def test_matching_rows_pass(self) -> None:
        review = self._REVIEW.replace("없는 항목", "같은 항목")
        doc = self._DOMAIN.replace("다른 항목", "같은 항목")
        self.assertEqual(reason_review_row_problems(review, doc, _DOC, "1. 판정"), [])


class TestAccidentalTildeStrikethrough(unittest.TestCase):
    """문단과 표 셀의 단일 물결표 취소선 오인 검출 검증"""

    def test_detects_paired_tildes_in_paragraph_and_table_cell(self) -> None:
        text = (
            "15~35분 작업마다 5~10분 대기한다\n\n"
            "| 항목 | 범위 |\n"
            "|---|---|\n"
            "| A | 10~20% 및 30~40% |\n"
        )
        problems = accidental_tilde_strikethrough_problems(text, "sample.md")
        self.assertEqual(len(problems), 2)
        self.assertIn("sample.md:1", problems[0])
        self.assertIn("sample.md:5 (2열)", problems[1])

    def test_ignores_single_tilde_escape_code_span_fence_and_double_tilde(self) -> None:
        text = (
            "15~35분만 있는 문단\n\n"
            "15\\~35분 및 5\\~10분\n\n"
            "`1-1~1-2`와 `2-1~2-3`\n\n"
            "~~의도된 취소선~~과 1~2개\n\n"
            "| 열1 | 열2 |\n"
            "|---|---|\n"
            "| 1~2 | 3~4 |\n\n"
            "- 상위 1~2\n"
            "  - 하위 3~4\n\n"
            "```\n"
            "1~2 그리고 3~4\n"
            "```\n"
        )
        self.assertEqual(accidental_tilde_strikethrough_problems(text, "sample.md"), [])


class TestExactCasePaths(unittest.TestCase):
    """대소문자 무시 파일시스템에서도 실제 엔트리 이름과 다른 표기를 실패로 검출"""

    def _make_docs(self, root: pathlib.Path) -> None:
        (root / "docs").mkdir()
        (root / "docs" / "user_guide.md").write_text("# 안내\n", encoding="utf-8")

    def test_helper_compares_each_segment_case(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._make_docs(root)
            self.assertTrue(exists_exact_case(root, "docs/user_guide.md"))
            self.assertFalse(exists_exact_case(root, "docs/USER_GUIDE.md"))
            self.assertFalse(exists_exact_case(root, "Docs/user_guide.md"))
            self.assertTrue(exists_exact_case(root, "docs"))

    def test_helper_rejects_unsafe_or_missing_segments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._make_docs(root)
            for rel_path in (
                "",
                ".",
                "..",
                "/docs/user_guide.md",
                "docs//user_guide.md",
                "docs/./user_guide.md",
                "docs/../docs/user_guide.md",
                "docs/missing.md",
            ):
                with self.subTest(rel_path=rel_path):
                    self.assertFalse(exists_exact_case(root, rel_path))

    def test_local_link_uppercase_variant_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._make_docs(root)
            exact = anchor_link_problems(root, "docs/readme.md", "[문서](user_guide.md)\n")
            self.assertEqual(exact, [])
            problems = anchor_link_problems(root, "docs/readme.md", "[문서](USER_GUIDE.md)\n")
            self.assertTrue(problems, "대문자 링크는 실패해야 함")
            self.assertIn("USER_GUIDE.md", problems[0])

    def test_reference_code_uppercase_path_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "src" / "core").mkdir(parents=True)
            (root / "src" / "core" / "quality_target.py").write_text("VALUE = 1\n", encoding="utf-8")
            line = "- **기준 코드**: `src/core/QUALITY_TARGET.py`"
            problems = reference_line_problems(root, _DOC, line, 1)
            self.assertTrue(problems, "대문자 기준 코드 경로는 실패해야 함")
            self.assertIn("QUALITY_TARGET.py", problems[0])

    def test_policy_uppercase_document_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "docs" / "policy").mkdir(parents=True)
            (root / "docs" / "policy" / "evaluation.md").write_text("# 정책\n", encoding="utf-8")
            self.assertEqual(policy_anchor_problems(root, ["docs/policy/evaluation.md"]), [])
            problems = policy_anchor_problems(root, ["docs/policy/EVALUATION.md"])
            self.assertTrue(problems, "대문자 정책 문서 경로는 실패해야 함")
            self.assertIn("EVALUATION.md", problems[0])

    def test_inline_reference_marker_mention_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "docs" / "policy").mkdir(parents=True)
            (root / "scripts").mkdir()
            (root / "scripts" / "tool.py").write_text("def run() -> None:\n    pass\n", encoding="utf-8")
            (root / "docs" / "policy" / "validation.md").write_text(
                "- **대상**: 본문에서 `- **기준 코드**:`를 인용만 함\n"
                "- **기준 코드**: `scripts/tool.py` (`run`)\n",
                encoding="utf-8",
            )
            stats: dict[str, int] = {}
            problems = reference_code_problems(root, ["docs/policy/validation.md"], stats=stats)
            self.assertEqual(problems, [])
            self.assertEqual(stats, {"documents": 1, "lines": 1, "items": 1})


if __name__ == "__main__":
    unittest.main(verbosity=2)

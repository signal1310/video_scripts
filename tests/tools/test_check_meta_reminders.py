"""메타 문서 알림 스크립트(check_meta_reminders) 단위 테스트"""

import contextlib
import io
import pathlib
import tempfile
import unittest
from unittest import mock

from scripts.check_meta_reminders import (
    PlanScope,
    _count_h1,
    _git_output,
    _parse_git_status,
    _path_in_scope,
    _plan_scope_finding,
    _read_text,
    _review_finding,
    collect_budget_findings,
    collect_findings,
    main,
    parse_last_reviewed_commit,
    parse_plan_scopes,
    plan_scope_reminder,
    review_reminder,
)

_INDEX_TABLE = """\
| 순서 | 계획 | 상태 | 선행 계획 | 적용 범위 | 막힌 이유 | 모델 등급 | 다음 한 걸음 |
|---|---|---|---|---|---|---|---|
| 1 | [alpha](alpha/PLAN.md) | `running` | - | `src/**`, `scripts/verify_*.py` | - | - | a |
| 2 | [beta](beta/PLAN.md) | `done` | - | `docs/**` | - | - | b |
"""


class TestReviewReminder(unittest.TestCase):
    """완료 구간 파싱과 리뷰 주기 안내 테스트"""

    def test_parse_last_reviewed_commit_takes_last_range_end(self) -> None:
        text = (
            "# 로그\n"
            "- **완료 구간(1)**: `aaaaaaa` ~ `bbbbbbb`\n"
            "- **완료 구간(2)**: `ccccccc` ~ `ddddddd` (설명)\n"
        )
        self.assertEqual(parse_last_reviewed_commit(text), "ddddddd")

    def test_parse_returns_none_without_entry(self) -> None:
        self.assertIsNone(parse_last_reviewed_commit("기록 없음"))

    def test_parse_ignores_hazardless_entries_and_keeps_last_hashed_one(self) -> None:
        text = (
            "- **완료 구간(1)**: `aaaaaaa` ~ `bbbbbbb`\n"
            "- **완료 구간(2)**: 해시 없이 적힌 줄\n"
        )
        self.assertEqual(parse_last_reviewed_commit(text), "bbbbbbb")

    def test_review_reminder_threshold(self) -> None:
        self.assertIsNone(review_reminder(["a", "b", "c", "d"], "1234567890"))
        message = review_reminder(["a", "b", "c", "d", "e"], "1234567890")
        self.assertIsNotNone(message)
        assert message is not None
        self.assertIn("1234567", message)


class TestPlanScope(unittest.TestCase):
    """INDEX 적용 범위 파싱과 계획 겹침 안내 테스트"""

    def test_parse_plan_scopes_extracts_status_and_globs(self) -> None:
        scopes = parse_plan_scopes(_INDEX_TABLE)
        self.assertEqual([scope.name for scope in scopes], ["alpha", "beta"])
        self.assertEqual(scopes[0].status, "running")
        self.assertEqual(scopes[0].globs, ("src/**", "scripts/verify_*.py"))
        self.assertEqual(scopes[1].status, "done")

    def test_parse_plan_scopes_without_table_is_empty(self) -> None:
        self.assertEqual(parse_plan_scopes("표 없음"), [])

    def test_plan_scope_reminder_matches_active_plan_only(self) -> None:
        scopes = [PlanScope("alpha", "running", ("src/**",)), PlanScope("beta", "done", ("docs/**",))]
        message = plan_scope_reminder(scopes, ["src/gui/x.py"])
        self.assertEqual(len(message), 1)
        self.assertIn("alpha", message[0])
        self.assertNotIn("beta", message[0])
        self.assertEqual(plan_scope_reminder(scopes, ["docs/plans/INDEX.md"]), [])
        self.assertEqual(plan_scope_reminder(scopes, ["other/file.py"]), [])


class TestPlanScopeGlobs(unittest.TestCase):
    """적용 범위 글롭의 세그먼트 매칭 규칙 테스트"""

    def test_star_does_not_cross_directories(self) -> None:
        self.assertTrue(_path_in_scope("scripts/verify_module_size.py", ("scripts/verify_*.py",)))
        self.assertFalse(_path_in_scope("scripts/hooks/verify_x.py", ("scripts/verify_*.py",)))

    def test_double_star_matches_zero_or_more_directories(self) -> None:
        self.assertTrue(_path_in_scope("src/app.py", ("src/**/*.py",)))
        self.assertTrue(_path_in_scope("src/gui/app.py", ("src/**/*.py",)))

    def test_double_star_tail_matches_any_depth(self) -> None:
        self.assertTrue(_path_in_scope("docs/plans/INDEX.md", ("docs/**",)))
        self.assertTrue(_path_in_scope("docs/INDEX.md", ("docs/**",)))


class TestGitParsing(unittest.TestCase):
    """git status -z 출력 해석 테스트"""

    def test_parse_git_status_handles_rename_and_untracked(self) -> None:
        output = " M src/gui/x.py\0R  new.py\0old.py\0?? docs/new.md\0"
        paths = _parse_git_status(output)
        self.assertIn("src/gui/x.py", paths)
        self.assertIn("old.py", paths)
        self.assertIn("new.py", paths)
        self.assertIn("docs/new.md", paths)

    def test_parse_git_status_keeps_non_ascii_path(self) -> None:
        self.assertEqual(_parse_git_status("A  한글.md\0"), ["한글.md"])

    def test_git_output_returns_none_outside_repository(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(_git_output(pathlib.Path(tmp), ["status"]))

    def test_read_text_returns_none_for_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(_read_text(pathlib.Path(tmp) / "missing.md"))


class TestBudgetFindings(unittest.TestCase):
    """메타 문서 예산, 긴 줄, 다중 H1 검사 테스트"""

    def test_collect_budget_findings_reports_size_long_line_and_h1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "AGENTS.md").write_bytes(b"a" * (20 * 1024 + 1))
            term = root / "docs" / "terminology"
            term.mkdir(parents=True)
            (term / "common.md").write_text("# One\n\n# Two\n", encoding="utf-8")
            joined = "\n".join(collect_budget_findings(root))
            self.assertIn("AGENTS.md", joined)
            self.assertIn("문서 크기 예산", joined)
            self.assertIn("긴 문단", joined)
            self.assertIn("docs/terminology/common.md", joined)
            self.assertIn("H1 제목 2개", joined)

    def test_collect_budget_findings_empty_when_no_docs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(collect_budget_findings(pathlib.Path(tmp)), [])

    def test_collect_findings_without_git_or_plans_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self.assertEqual(collect_findings(root), [])

    def test_count_h1_ignores_fences_and_deep_indentation(self) -> None:
        text = (
            "# One\n"
            "    # indented code, not H1\n"
            "```\n"
            "# inside fence\n"
            "```\n"
            "## Two\n"
            "# Three\n"
        )
        self.assertEqual(_count_h1(text), 2)

    def test_count_h1_requires_matching_closing_fence(self) -> None:
        text = "```\n# hidden\n~~~~\n# still hidden\n```\n# Real\n"
        self.assertEqual(_count_h1(text), 1)

    def test_count_h1_ignores_closing_fence_with_trailing_text(self) -> None:
        text = "```\n# hidden\n``` not a close\n# still hidden\n```\n# Real\n"
        self.assertEqual(_count_h1(text), 1)

    def test_review_and_plan_scope_findings_survive_missing_git(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            plans = root / "docs" / "plans"
            plans.mkdir(parents=True)
            (plans / "REVIEW_LOG.md").write_text(
                "- **완료 구간**: `aaaaaaa` ~ `bbbbbbb`\n", encoding="utf-8"
            )
            (plans / "INDEX.md").write_text(_INDEX_TABLE, encoding="utf-8")
            self.assertEqual(_review_finding(root), [])
            self.assertEqual(_plan_scope_finding(root), [])

    def test_main_with_temp_root_prints_findings_and_returns_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "AGENTS.md").write_bytes(b"a" * (20 * 1024 + 1))
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertEqual(main(root), 0)
            self.assertIn("문서 크기 예산", buffer.getvalue())

    def test_main_returns_zero_when_collector_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "scripts.check_meta_reminders.collect_findings",
            side_effect=RuntimeError("boom"),
        ):
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertEqual(main(pathlib.Path(tmp)), 0)
            self.assertEqual(buffer.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

"""메타 문서 알림 스크립트(check_meta_reminders) 단위 테스트"""

import contextlib
import io
import json
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts.check_meta_reminders import (
    GIT_TIMEOUT_SECONDS,
    PlanScope,
    _changed_paths,
    _count_h1,
    _exempt_notices,
    _fragment_notices,
    _git_batch_contents,
    _git_output,
    _module_size_findings,
    _module_size_notices,
    _parse_git_status,
    _path_in_scope,
    _plan_scope_finding,
    _read_text,
    _review_finding,
    collect_budget_findings,
    collect_findings,
    load_contract_module_docs,
    main,
    parse_last_reviewed_commit,
    parse_plan_scopes,
    plan_scope_reminder,
    policy_contract_reminder,
    review_reminder,
)
from scripts.verify_module_size import find_fragment_warnings, load_exceptions

_INDEX_TEXT = """\
## 처리 순서

| 계획 | 상태 | 선행 계획 | 대기 사유 |
|---|---|---|---|
| [alpha](alpha/plan.md) | `running` | - | - |
| [beta](beta/plan.md) | `idea` | - | - |
"""

_COMPLETED_TABLE = """\
## 완료

| 계획 | 완료일 | 보존 기준 커밋 | 마감 요약 |
|---|---|---|---|
| codebase-cleanup | 2026-12-15 | `ac4450f` | 정리 완료 |
| direct-encoding | 2026-12-12 | `4e5d221` | 정책 이관 |
"""


def _write_scope_file(plans_dir: pathlib.Path, name: str, text: str) -> None:
    """임시 계획 폴더에 범위 파일 입력을 준비"""
    directory = plans_dir / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "scope.json").write_text(text, encoding="utf-8")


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
    """색인과 계획별 scope.json 파싱 및 경로 겹침 안내 테스트"""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.plans_dir = pathlib.Path(temporary.name)
        _write_scope_file(self.plans_dir, "alpha", '["src/**", "scripts/verify_*.py"]')
        _write_scope_file(self.plans_dir, "beta", "[]")

    def test_parse_plan_scopes_extracts_status_and_globs(self) -> None:
        expected = [PlanScope("alpha", "running", ("src/**", "scripts/verify_*.py")), PlanScope("beta", "idea", ())]
        for text in (_INDEX_TEXT, _INDEX_TEXT.replace("\n", "\r\n")):
            self.assertEqual(parse_plan_scopes(text, self.plans_dir), expected)

    def test_parse_plan_scopes_without_table_is_empty(self) -> None:
        self.assertEqual(parse_plan_scopes("표 없음", self.plans_dir), [])

    def test_parse_plan_scopes_skips_completed_table(self) -> None:
        self.assertEqual(
            parse_plan_scopes(_INDEX_TEXT + "\n" + _COMPLETED_TABLE, self.plans_dir),
            parse_plan_scopes(_INDEX_TEXT, self.plans_dir),
        )

    def test_parse_plan_scopes_completed_table_only_is_empty(self) -> None:
        self.assertEqual(parse_plan_scopes(_COMPLETED_TABLE, self.plans_dir), [])

    def test_parse_plan_scopes_reports_unregistered_scope_file(self) -> None:
        _write_scope_file(self.plans_dir, "gamma", '["docs/**"]')
        with self.assertRaisesRegex(ValueError, r"처리 순서 표에 없는 적용 범위: gamma"):
            parse_plan_scopes(_INDEX_TEXT, self.plans_dir)

    def test_parse_plan_scopes_reports_malformed_or_duplicate_order_row(self) -> None:
        for original, replacement, error in (
            ("| `idea` | - | - |", "| `idea` | - |", "열 수 불일치"),
            ("[beta](beta/plan.md)", "[beta](alpha/plan.md)", "계획 링크"),
            ("[beta](beta/plan.md)", "[alpha](alpha/plan.md)", "계획 중복"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                parse_plan_scopes(_INDEX_TEXT.replace(original, replacement), self.plans_dir)

    def test_parse_plan_scopes_reports_invalid_scope_json(self) -> None:
        for text, error in (
            ("[", "JSON 구문 오류"),
            ('{"globs": []}', "경로 문자열 배열"),
            ("[13]", "상대 경로 또는 글롭"),
            ('["../docs/**"]', "상대 경로 또는 글롭"),
            ('["C:/docs/**"]', "상대 경로 또는 글롭"),
            ('["src/**", "src/**"]', "경로 중복"),
            ("[]", "idea 외 상태에는 적용 범위가 필요함"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, f"alpha/scope.json:.*{error}"):
                _write_scope_file(self.plans_dir, "alpha", text)
                parse_plan_scopes(_INDEX_TEXT, self.plans_dir)

    def test_plan_scope_reminder_matches_registered_plans(self) -> None:
        scopes = [PlanScope("alpha", "running", ("src/**",)), PlanScope("beta", "hold", ("docs/**",))]
        message = plan_scope_reminder(scopes, ["src/gui/x.py"])
        self.assertEqual(len(message), 1)
        self.assertIn("alpha", message[0])
        self.assertNotIn("beta", message[0])
        docs_message = plan_scope_reminder(scopes, ["docs/plans/index.md"])
        self.assertEqual(len(docs_message), 1)
        self.assertIn("beta", docs_message[0])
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
        self.assertTrue(_path_in_scope("docs/plans/index.md", ("docs/**",)))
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
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertIsNone(_git_output(pathlib.Path(tmp), ["status"]))
            self.assertEqual(buffer.getvalue(), "")

    def test_git_output_timeout_prints_notice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "scripts.check_meta_reminders.subprocess.run",
            side_effect=subprocess.TimeoutExpired(["git", "status"], GIT_TIMEOUT_SECONDS),
        ):
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertIsNone(_git_output(pathlib.Path(tmp), ["status"]))
            lines = buffer.getvalue().splitlines()
            self.assertEqual(len(lines), 1)
            self.assertIn("메타 알림 실패", lines[0])
            self.assertIn(f"시간 초과({GIT_TIMEOUT_SECONDS}초)", lines[0])

    def test_git_batch_contents_timeout_prints_notice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "scripts.check_meta_reminders.subprocess.run",
            side_effect=subprocess.TimeoutExpired(["git", "cat-file"], GIT_TIMEOUT_SECONDS),
        ):
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertIsNone(
                    _git_batch_contents(pathlib.Path(tmp), ["HEAD:src/pkg/big.py"])
                )
            lines = buffer.getvalue().splitlines()
            self.assertEqual(len(lines), 1)
            self.assertIn("메타 알림 실패", lines[0])
            self.assertIn(f"시간 초과({GIT_TIMEOUT_SECONDS}초)", lines[0])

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

    def test_collect_budget_findings_covers_policy_and_review_documents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            policy = root / "docs" / "policy"
            policy.mkdir(parents=True)
            (policy / "encoding.md").write_bytes(b"a" * (30 * 1024 + 1))
            plans = root / "docs" / "plans"
            plans.mkdir(parents=True)
            (root / "docs" / "review.md").write_bytes(b"a" * (25 * 1024 + 1))
            (root / "docs" / "todo.md").write_bytes(b"a" * (25 * 1024 + 1))
            (plans / "review_log.md").write_bytes(b"a" * (20 * 1024 + 1))
            joined = "\n".join(collect_budget_findings(root))
            for rel_path in (
                "docs/policy/encoding.md",
                "docs/review.md",
                "docs/todo.md",
                "docs/plans/review_log.md",
            ):
                self.assertIn(rel_path, joined)

    def test_collect_budget_findings_policy_within_budget_is_silent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            policy = root / "docs" / "policy"
            policy.mkdir(parents=True)
            (policy / "encoding.md").write_bytes(b"a\n" * (15 * 1024))
            self.assertEqual(collect_budget_findings(root), [])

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
            (plans / "review_log.md").write_text(
                "- **완료 구간**: `aaaaaaa` ~ `bbbbbbb`\n", encoding="utf-8"
            )
            (plans / "index.md").write_text(_INDEX_TEXT, encoding="utf-8")
            _write_scope_file(plans, "alpha", '["src/**"]')
            _write_scope_file(plans, "beta", "[]")
            self.assertEqual(_review_finding(root), [])
            self.assertEqual(_plan_scope_finding(root), [])

    def test_plan_scope_finding_reports_missing_scope_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            plans = root / "docs" / "plans"
            plans.mkdir(parents=True)
            (plans / "index.md").write_text(_INDEX_TEXT, encoding="utf-8")
            _write_scope_file(plans, "alpha", '["src/**"]')
            self.assertRegex(_plan_scope_finding(root)[0], r"beta/scope\.json:.*읽을 수 없음")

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
            lines = buffer.getvalue().splitlines()
            self.assertEqual(len(lines), 1)
            self.assertIn("메타 알림 실패", lines[0])
            self.assertIn("RuntimeError", lines[0])

    def test_main_returns_zero_and_prints_notice_on_git_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            plans = root / "docs" / "plans"
            plans.mkdir(parents=True)
            (plans / "review_log.md").write_text(
                "- **완료 구간**: `aaaaaaa` ~ `bbbbbbb`\n", encoding="utf-8"
            )
            buffer = io.StringIO()
            with mock.patch(
                "scripts.check_meta_reminders.subprocess.run",
                side_effect=subprocess.TimeoutExpired(["git"], GIT_TIMEOUT_SECONDS),
            ), contextlib.redirect_stdout(buffer):
                self.assertEqual(main(root), 0)
            self.assertIn("시간 초과", buffer.getvalue())


_GIT_IDENTITY: tuple[str, ...] = (
    "-c",
    "user.name=meta-test",
    "-c",
    "user.email=meta-test@example.invalid",
)


def _git(root: pathlib.Path, *args: str) -> None:
    """임시 저장소에서 git 명령 실행"""
    subprocess.run(["git", *_GIT_IDENTITY, *args], cwd=root, capture_output=True, check=True)


def _write_lines(root: pathlib.Path, rel_path: str, lines: int) -> None:
    """지정한 물리 줄 수의 `.py` 파일 작성"""
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"# line {index}\n" for index in range(lines)), encoding="utf-8")


def _commit_all(root: pathlib.Path) -> None:
    """작업 트리 전체를 커밋해 HEAD 기준선을 만듦"""
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "baseline")


class TestModuleSizeNotices(unittest.TestCase):
    """변경 파일의 모듈 크기, 파편, 화이트리스트 증분 알림 테스트"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        _git(self.root, "init", "-q")

    def test_changed_paths_lists_files_in_new_directory(self) -> None:
        _write_lines(self.root, "src/pkg/keep.py", 3)
        _commit_all(self.root)
        _write_lines(self.root, "src/pkg/newdir/added.py", 4)
        paths = _changed_paths(self.root)
        assert paths is not None
        self.assertIn("src/pkg/newdir/added.py", paths)

    def test_new_file_reaching_900_lines_is_noticed(self) -> None:
        _write_lines(self.root, "src/pkg/keep.py", 3)
        _commit_all(self.root)
        _write_lines(self.root, "src/pkg/big.py", 900)
        notices = _module_size_notices(self.root, ["src/pkg/big.py"])
        self.assertEqual(len(notices), 1)
        self.assertIn("src/pkg/big.py: 900줄", notices[0])
        self.assertIn("신규 파일", notices[0])

    def test_new_file_below_900_lines_is_silent(self) -> None:
        _write_lines(self.root, "src/pkg/keep.py", 3)
        _commit_all(self.root)
        _write_lines(self.root, "src/pkg/small.py", 899)
        self.assertEqual(_module_size_notices(self.root, ["src/pkg/small.py"]), [])

    def test_existing_file_entering_900_lines_is_noticed(self) -> None:
        _write_lines(self.root, "scripts/big.py", 890)
        _commit_all(self.root)
        _write_lines(self.root, "scripts/big.py", 905)
        notices = _module_size_notices(self.root, ["scripts/big.py"])
        self.assertEqual(len(notices), 1)
        self.assertIn("900줄 이상 신규 진입", notices[0])

    def test_short_editorial_change_above_900_lines_is_silent(self) -> None:
        _write_lines(self.root, "src/pkg/big.py", 900)
        _commit_all(self.root)
        _write_lines(self.root, "src/pkg/big.py", 919)
        self.assertEqual(_module_size_notices(self.root, ["src/pkg/big.py"]), [])

    def test_growth_of_20_lines_above_900_lines_is_noticed(self) -> None:
        _write_lines(self.root, "src/pkg/big.py", 900)
        _commit_all(self.root)
        _write_lines(self.root, "src/pkg/big.py", 920)
        notices = _module_size_notices(self.root, ["src/pkg/big.py"])
        self.assertEqual(len(notices), 1)
        self.assertIn("HEAD 900줄 대비 20줄 증가", notices[0])

    def test_unchanged_paths_and_non_python_files_are_ignored(self) -> None:
        _write_lines(self.root, "src/pkg/big.py", 901)
        _commit_all(self.root)
        self.assertEqual(_module_size_notices(self.root, ["src/pkg/big.py"]), [])
        _write_lines(self.root, "src/pkg/big.py", 950)
        self.assertEqual(_module_size_notices(self.root, ["docs/notes.md"]), [])

    def test_deleted_module_is_ignored(self) -> None:
        _write_lines(self.root, "src/pkg/gone.py", 950)
        _commit_all(self.root)
        (self.root / "src/pkg/gone.py").unlink()
        self.assertEqual(_module_size_notices(self.root, ["src/pkg/gone.py"]), [])

    def test_missing_revision_with_space_keeps_other_size_notices(self) -> None:
        _write_lines(self.root, "src/pkg/big.py", 900)
        _commit_all(self.root)
        _write_lines(self.root, "src/pkg/big.py", 920)
        _write_lines(self.root, "src/pkg/new file.py", 5)
        notices = _module_size_notices(self.root, ["src/pkg/new file.py", "src/pkg/big.py"])
        self.assertEqual(len(notices), 1)
        self.assertIn("src/pkg/big.py: 920줄", notices[0])
        self.assertIn("HEAD 900줄 대비 20줄 증가", notices[0])

    def test_new_unreferenced_module_is_noticed_as_fragment(self) -> None:
        _write_lines(self.root, "src/pkg/keep.py", 3)
        _commit_all(self.root)
        _write_lines(self.root, "src/gui/orphan.py", 10)
        notices = _fragment_notices(
            self.root, ["src/gui/orphan.py"], load_exceptions(self.root)
        )
        self.assertEqual(len(notices), 1)
        self.assertIn("src/gui/orphan.py: 10줄", notices[0])
        self.assertIn("호출자 0곳", notices[0])

    def test_existing_fragment_warning_is_not_repeated(self) -> None:
        _write_lines(self.root, "src/gui/orphan.py", 10)
        _commit_all(self.root)
        _write_lines(self.root, "src/gui/orphan.py", 11)
        self.assertEqual(
            _fragment_notices(self.root, ["src/gui/orphan.py"], load_exceptions(self.root)), []
        )

    def test_head_lookup_failure_skips_fragment_notices(self) -> None:
        _write_lines(self.root, "src/gui/orphan.py", 10)
        _commit_all(self.root)
        _write_lines(self.root, "src/gui/orphan.py", 11)
        for target in ("_git_output", "_git_batch_contents"):
            with mock.patch(f"scripts.check_meta_reminders.{target}", return_value=None):
                notices = _fragment_notices(
                    self.root, ["src/gui/orphan.py"], load_exceptions(self.root)
                )
            self.assertEqual(notices, [], target)

    def test_fragment_turning_into_unreferenced_module_is_noticed(self) -> None:
        _write_lines(self.root, "src/gui/orphan.py", 10)
        (self.root / "src/gui" / "user.py").write_text(
            "from src.gui.orphan import helper\n\nhelper()\n", encoding="utf-8"
        )
        _commit_all(self.root)
        (self.root / "src/gui" / "user.py").unlink()
        notices = _fragment_notices(
            self.root, ["src/gui/orphan.py"], load_exceptions(self.root)
        )
        self.assertEqual(len(notices), 1)
        self.assertIn("src/gui/orphan.py", notices[0])
        self.assertIn("호출자 0곳", notices[0])

    def test_changed_module_without_warning_is_silent(self) -> None:
        _write_lines(self.root, "src/gui/used.py", 100)
        for name in ("first", "second"):
            (self.root / "src/gui" / f"{name}.py").write_text(
                "from src.gui.used import helper\n\nhelper()\n", encoding="utf-8"
            )
        _commit_all(self.root)
        (self.root / "src/gui/used.py").write_text(
            "".join(f"# line {index}\n" for index in range(101)), encoding="utf-8"
        )
        self.assertFalse(
            [
                line
                for line in find_fragment_warnings(self.root, load_exceptions(self.root))
                if line.startswith("src/gui/used.py:")
            ]
        )
        self.assertEqual(
            _fragment_notices(self.root, ["src/gui/used.py"], load_exceptions(self.root)), []
        )

    def test_exempt_file_over_20_percent_is_noticed(self) -> None:
        exceptions_path = self.root / "scripts" / "module_size_exceptions.json"
        exceptions_path.parent.mkdir(parents=True)
        exceptions_path.write_text(
            json.dumps(
                {
                    "frozen": {},
                    "exempt": {
                        "src/core/data.py": {
                            "category": "declarative-data",
                            "reason": "선언 데이터",
                            "lines": 100,
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        _write_lines(self.root, "src/core/data.py", 121)
        notices = _exempt_notices(
            self.root, ["src/core/data.py"], load_exceptions(self.root)
        )
        self.assertEqual(len(notices), 1)
        self.assertIn("화이트리스트 기록 100줄 대비", notices[0])
        self.assertIn("재검토 필요", notices[0])

    def test_exempt_file_within_20_percent_is_silent(self) -> None:
        exceptions_path = self.root / "scripts" / "module_size_exceptions.json"
        exceptions_path.parent.mkdir(parents=True)
        exceptions_path.write_text(
            json.dumps(
                {
                    "frozen": {},
                    "exempt": {
                        "src/core/data.py": {
                            "category": "declarative-data",
                            "reason": "선언 데이터",
                            "lines": 100,
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        _write_lines(self.root, "src/core/data.py", 120)
        self.assertEqual(
            _exempt_notices(self.root, ["src/core/data.py"], load_exceptions(self.root)), []
        )

    def test_clean_tree_prints_nothing(self) -> None:
        _write_lines(self.root, "src/pkg/big.py", 950)
        _commit_all(self.root)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(main(self.root), 0)
        self.assertEqual(buffer.getvalue(), "")
        self.assertEqual(_module_size_findings(self.root), [])

    def test_git_failure_produces_no_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write_lines(root, "src/pkg/big.py", 950)
            self.assertEqual(_module_size_findings(root), [])
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertEqual(main(root), 0)
            self.assertEqual(buffer.getvalue(), "")

    def test_main_prints_changed_module_notice_and_returns_zero(self) -> None:
        _write_lines(self.root, "src/pkg/keep.py", 3)
        _commit_all(self.root)
        _write_lines(self.root, "src/pkg/big.py", 900)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(main(self.root), 0)
        self.assertIn("src/pkg/big.py: 900줄", buffer.getvalue())


class TestPolicyContractReminder(unittest.TestCase):
    """contracts.json 기반 정책 문서 동기화 안내 테스트"""

    def test_maps_modules_to_policy_docs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            policy_dir = root / "docs" / "policy"
            policy_dir.mkdir(parents=True)
            payload = {
                "version": 1,
                "contracts": [
                    {
                        "id": "a",
                        "kind": "constant-table",
                        "policy_doc": "docs/policy/calibration.md",
                        "rows": [
                            {
                                "row_key": "x",
                                "checks": [
                                    {
                                        "module": "src.core.quality_target",
                                        "symbol": "X",
                                        "format": "scalar",
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "id": "b",
                        "kind": "codec-weights",
                        "policy_doc": "docs/policy/evaluation.md",
                        "module": "src.core.codec_groups",
                        "config_module": "src.core.config",
                    },
                ],
            }
            (policy_dir / "contracts.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )
            mapping = load_contract_module_docs(root)
            self.assertEqual(
                mapping["src/core/quality_target.py"], ("docs/policy/calibration.md",)
            )
            self.assertIn("src/core/codec_groups.py", mapping)
            self.assertIn("src/core/config.py", mapping)

    def test_ordered_symbols_map_nested_modules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            policy_dir = root / "docs" / "policy"
            policy_dir.mkdir(parents=True)
            payload = {
                "version": 1,
                "contracts": [
                    {
                        "id": "a",
                        "kind": "constant-table",
                        "policy_doc": "docs/policy/calibration.md",
                        "rows": [
                            {
                                "row_key": "x",
                                "checks": [
                                    {
                                        "format": "ordered",
                                        "symbols": [
                                            {
                                                "module": "src.core.encode_concurrency",
                                                "symbol": "AUTO_JOBS_HARDWARE",
                                            },
                                            {
                                                "module": "src.core.encode.encode_progress",
                                                "symbol": "EARLY_STOP_MARGIN",
                                            },
                                            {
                                                "module": "src.core.quality_probe",
                                                "symbol": "SSIM_DB_MAX",
                                            },
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
            (policy_dir / "contracts.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )
            mapping = load_contract_module_docs(root)
            self.assertEqual(
                mapping["src/core/encode_concurrency.py"],
                ("docs/policy/calibration.md",),
            )
            self.assertEqual(
                mapping["src/core/encode/encode_progress.py"],
                ("docs/policy/calibration.md",),
            )
            self.assertEqual(
                mapping["src/core/quality_probe.py"],
                ("docs/policy/calibration.md",),
            )
            notices = policy_contract_reminder(mapping, ["src/core/quality_probe.py"])
            self.assertEqual(len(notices), 1)
            self.assertIn("docs/policy/calibration.md", notices[0])

    def test_missing_or_broken_file_returns_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self.assertEqual(load_contract_module_docs(root), {})
            policy_dir = root / "docs" / "policy"
            policy_dir.mkdir(parents=True)
            (policy_dir / "contracts.json").write_text("{bad", encoding="utf-8")
            self.assertEqual(load_contract_module_docs(root), {})

    def test_reminder_lists_related_policy_docs(self) -> None:
        mapping = {
            "src/core/quality_target.py": ("docs/policy/calibration.md",),
            "src/core/config.py": (
                "docs/policy/calibration.md",
                "docs/policy/evaluation.md",
            ),
        }
        notices = policy_contract_reminder(
            mapping, ["src/core/config.py", "README.md"]
        )
        self.assertEqual(len(notices), 1)
        self.assertIn("src/core/config.py", notices[0])
        self.assertIn("docs/policy/calibration.md", notices[0])
        self.assertIn("docs/policy/evaluation.md", notices[0])
        self.assertEqual(policy_contract_reminder(mapping, ["README.md"]), [])


class TestPlanIndexStatusRules(unittest.TestCase):
    """색인 활성 상태 허용값과 hold 대기 사유 검사"""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.plans_dir = pathlib.Path(temporary.name)
        _write_scope_file(self.plans_dir, "alpha", '["src/**"]')

    def _index(self, status: str, reason: str = "-") -> str:
        return (
            "## 처리 순서\n\n"
            "| 계획 | 상태 | 선행 계획 | 대기 사유 |\n"
            "|---|---|---|---|\n"
            f"| [alpha](alpha/plan.md) | `{status}` | - | {reason} |\n"
        )

    def test_rejects_status_outside_allowed_values(self) -> None:
        with self.assertRaisesRegex(ValueError, "상태 값이 허용 범위 밖"):
            parse_plan_scopes(self._index("done"), self.plans_dir)

    def test_hold_requires_wait_reason(self) -> None:
        with self.assertRaisesRegex(ValueError, "hold 계획에 대기 사유 누락"):
            parse_plan_scopes(self._index("hold"), self.plans_dir)

    def test_hold_with_reason_is_accepted(self) -> None:
        scopes = parse_plan_scopes(self._index("hold", "선행 계획 완료 대기"), self.plans_dir)
        self.assertEqual(scopes, [PlanScope("alpha", "hold", ("src/**",))])


if __name__ == "__main__":
    unittest.main()



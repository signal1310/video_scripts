"""빠른 검사 계획의 변경 경로 수집, 문서 전용/타깃 계획, 공용 코어 계약 안내 검증"""

import pathlib
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from unittest.mock import patch

from scripts.check_docs_only import DOC_READING_TESTS, DOC_SUFFIX
from scripts.check_quick import (
    BASE_REF,
    DIFF_ARGS,
    DOCS_ONLY_NOTICE,
    NO_CHANGE_NOTICE,
    NO_TARGET_NOTICE,
    QUICK_SHARD_TARGET_SEC,
    SHARED_CONTRACT_NOTICE,
    SHARED_CONTRACT_PATHS,
    UNTRACKED_ARGS,
    QuickCheckError,
    changed_paths,
    format_plan,
    git_output,
    quick_plan,
    quick_test_shards,
    shared_contract_paths,
)

from tests._repo_root import REPO_ROOT

# - 이 모듈은 문서를 읽지 않고 계획 입력으로만 문서 경로를 쓰므로, 경로 리터럴 대신 문서 접미사를 공용 상수에서 가져와 만듦
#   (경로 리터럴을 두면 `scripts/check_docs_only.py`의 문서 읽기 목록 계약이 이 모듈을 목록에 넣으라고 요구함)
DOCS_DIR: str = "docs"
REVIEW_DOC: str = f"{DOCS_DIR}/review{DOC_SUFFIX}"
AGENTS_DOC: str = f"AGENTS{DOC_SUFFIX}"
NEW_DOC: str = f"{DOCS_DIR}/new{DOC_SUFFIX}"


def _no_targets(_root: pathlib.Path, _changed: Sequence[str]) -> list[str]:
    """타깃 테스트를 고르지 못한 경우를 흉내 내는 선택기"""
    return []


def _doc_tool_targets(_root: pathlib.Path, _changed: Sequence[str]) -> list[str]:
    """타깃 테스트 하나를 고른 경우를 흉내 내는 선택기"""
    return ["tests.tools.test_check_quick"]


def _unexpected_targets(_root: pathlib.Path, _changed: Sequence[str]) -> list[str]:
    """타깃 선택을 부르면 안 되는 계획을 확인하려고 실패시키는 선택기"""
    raise AssertionError("문서 전용 계획은 타깃 선택을 부르면 안 됨")


class TestChangedPaths(unittest.TestCase):
    """`main` 차이와 미추적 파일을 합쳐 정렬된 저장소 상대 슬래시 경로를 만드는지 검증"""

    def test_diff_and_untracked_outputs_are_merged_sorted_and_deduplicated(self) -> None:
        """두 Git 호출의 경로를 합쳐 중복과 빈 줄을 없애고 정렬하는지 검증"""
        calls: list[tuple[str, ...]] = []
        outputs: dict[tuple[str, ...], str] = {
            DIFF_ARGS: "src/b.py\nsrc/a.py\n\n",
            UNTRACKED_ARGS: f"{NEW_DOC}\nsrc/a.py\n",
        }

        def fake_git(_root: str, args: Sequence[str]) -> str | None:
            calls.append(tuple(args))
            return outputs[tuple(args)]

        self.assertEqual(changed_paths("R", fake_git), [NEW_DOC, "src/a.py", "src/b.py"])
        self.assertEqual(calls, [DIFF_ARGS, UNTRACKED_ARGS])
        self.assertEqual(DIFF_ARGS[-1], BASE_REF)

    def test_failed_diff_call_raises_error_naming_command(self) -> None:
        """`main` 차이 조회가 실패하면 빈 목록으로 넘기지 않고 명령 이름과 전체 검사 안내를 담아 중단하는지 검증"""

        def fake_git(_root: str, args: Sequence[str]) -> str | None:
            return None if tuple(args) == DIFF_ARGS else "tests/tools/test_a.py\n"

        with self.assertRaises(QuickCheckError) as caught:
            changed_paths("R", fake_git)
        message = str(caught.exception)
        self.assertIn(f"git {' '.join(DIFF_ARGS)}", message)
        self.assertIn("check.ps1", message)

    def test_failed_untracked_call_raises_error_naming_command(self) -> None:
        """미추적 파일 조회가 실패해도 같은 방식으로 중단하는지 검증"""

        def fake_git(_root: str, args: Sequence[str]) -> str | None:
            return "src/a.py\n" if tuple(args) == DIFF_ARGS else None

        with self.assertRaises(QuickCheckError) as caught:
            changed_paths("R", fake_git)
        self.assertIn(f"git {' '.join(UNTRACKED_ARGS)}", str(caught.exception))

    def test_backslash_paths_become_forward_slashes(self) -> None:
        """Git이 역슬래시 경로를 돌려줘도 저장소 상대 슬래시 경로로 바꾸는지 검증"""

        def fake_git(_root: str, _args: Sequence[str]) -> str | None:
            return "src\\core\\config.py\n"

        self.assertEqual(changed_paths("R", fake_git), ["src/core/config.py"])

    def test_default_runner_parses_git_stdout(self) -> None:
        """기본 Git 호출이 `git --no-pager ...`를 실행하고 표준 출력을 경로로 읽는지 검증"""
        completed = subprocess.CompletedProcess(args=["git"], returncode=0, stdout="src/a.py\n", stderr="")
        with patch("scripts.check_verified.subprocess.run", return_value=completed) as run_mock:
            self.assertEqual(changed_paths(str(REPO_ROOT)), ["src/a.py"])
        self.assertEqual(run_mock.call_args_list[0].args[0][:2], ["git", "--no-pager"])

    def test_git_output_is_none_on_failure_or_missing_git(self) -> None:
        """Git이 0이 아닌 코드로 끝나거나 실행할 수 없으면 None을 돌려주는지 검증"""
        failed = subprocess.CompletedProcess(args=["git"], returncode=128, stdout="", stderr="fatal")
        with patch("scripts.check_verified.subprocess.run", return_value=failed):
            self.assertIsNone(git_output("R", DIFF_ARGS))
        with patch("scripts.check_verified.subprocess.run", side_effect=OSError("git 없음")):
            self.assertIsNone(git_output("R", DIFF_ARGS))


class TestQuickPlan(unittest.TestCase):
    """문서 전용 계획, 타깃이 있는 Python 계획, 타깃이 없는 대체 계획을 검증"""

    def test_docs_only_plan_runs_docs_tests_without_target_lookup(self) -> None:
        """문서만 바뀌면 문서를 읽는 테스트만 고르고 BasedPyright와 타깃 선택을 부르지 않는지 검증"""
        plan = quick_plan(REPO_ROOT, [REVIEW_DOC, AGENTS_DOC], targets=_unexpected_targets)
        self.assertTrue(plan.docs_only)
        self.assertEqual(plan.pyright_files, ())
        self.assertEqual(plan.test_modules, DOC_READING_TESTS)
        self.assertEqual(plan.notes, (DOCS_ONLY_NOTICE,))

    def test_python_change_checks_only_changed_files_with_targets(self) -> None:
        """Python 변경은 변경한 `.py` 파일만 BasedPyright 대상으로 넘기고 타깃 테스트를 실행하는지 검증"""
        seen: list[tuple[pathlib.Path, list[str]]] = []

        def fake_targets(root: pathlib.Path, changed: Sequence[str]) -> list[str]:
            seen.append((root, list(changed)))
            return ["tests.tools.test_check_quick"]

        changed = ["scripts/check_quick.py", REVIEW_DOC]
        plan = quick_plan(REPO_ROOT, changed, targets=fake_targets)
        self.assertFalse(plan.docs_only)
        self.assertEqual(plan.pyright_files, ("scripts/check_quick.py",))
        self.assertEqual(plan.test_modules, ("tests.tools.test_check_quick",))
        self.assertEqual(plan.notes, ())
        self.assertEqual(seen, [(REPO_ROOT, changed)])

    def test_missing_python_path_is_left_out_of_pyright_targets(self) -> None:
        """삭제되었거나 워크트리에 없는 `.py` 경로는 BasedPyright 대상에서 빼고 있는 경로만 남기는지 검증"""
        plan = quick_plan(
            REPO_ROOT,
            ["scripts/removed_by_change.py", "scripts/check_quick.py"],
            targets=_doc_tool_targets,
        )
        self.assertEqual(plan.pyright_files, ("scripts/check_quick.py",))

    def test_empty_target_list_states_hygiene_and_ruff_fallback(self) -> None:
        """타깃 테스트가 없으면 조용히 통과하지 않고 위생 검사와 Ruff만 실행한다고 알리는지 검증"""
        plan = quick_plan(REPO_ROOT, ["scripts/check_quick.py"], targets=_no_targets)
        self.assertEqual(plan.pyright_files, ("scripts/check_quick.py",))
        self.assertEqual(plan.test_modules, ())
        self.assertEqual(plan.notes, (NO_TARGET_NOTICE,))
        text = format_plan(plan)
        self.assertIn(NO_TARGET_NOTICE, text)
        self.assertIn("위생 검사, Ruff", text)
        self.assertIn("BasedPyright: scripts/check_quick.py", text)
        self.assertNotIn("타깃 테스트:", text)

    def test_no_changed_paths_states_fallback(self) -> None:
        """`main`과 다른 경로가 없으면 그 사실을 안내하고 테스트를 실행하지 않는지 검증"""
        plan = quick_plan(REPO_ROOT, [], targets=_no_targets)
        self.assertEqual(plan.pyright_files, ())
        self.assertEqual(plan.test_modules, ())
        self.assertEqual(plan.notes, (NO_CHANGE_NOTICE,))

    def test_non_python_change_without_targets_is_silent_about_missing_tests(self) -> None:
        """Python 변경이 없으면 타깃 없음 안내 대신 정적 검사만 남기는지 검증"""
        plan = quick_plan(REPO_ROOT, ["pyproject.toml"], targets=_no_targets)
        self.assertEqual(plan.pyright_files, ())
        self.assertEqual(plan.test_modules, ())
        self.assertEqual(plan.notes, ())

    def test_docs_only_output_lists_doc_tests(self) -> None:
        """문서 전용 계획 안내가 문서를 읽는 테스트와 그 사유를 보여 주는지 검증"""
        text = format_plan(quick_plan(REPO_ROOT, [REVIEW_DOC], targets=_unexpected_targets))
        self.assertIn(DOCS_ONLY_NOTICE, text)
        self.assertIn("tests.tools.test_architecture", text)
        self.assertNotIn("BasedPyright", text)


class TestQuickTestShards(unittest.TestCase):
    """빠른 검사 타깃 테스트의 기록 시간 기반 샤드 분할과 원본 모듈 보존 검증"""

    def _write_modules(self, root: pathlib.Path, names: Sequence[str], content: str = "x = 1\n") -> None:
        """임시 저장소의 `tests/` 아래에 작은 `test_*.py` 파일을 만듦"""
        tests_dir = root / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        for name in names:
            (tests_dir / f"{name}.py").write_text(content, encoding="utf-8")

    def _assert_exact_targets(self, shards: tuple[tuple[str, ...], ...], modules: Sequence[str]) -> None:
        """모든 샤드가 비어 있지 않은 튜플이고 원본 모듈을 정확히 한 번씩 담는지 확인"""
        self.assertIsInstance(shards, tuple)
        for shard in shards:
            self.assertIsInstance(shard, tuple)
            self.assertTrue(shard)
        flat = [unit for shard in shards for unit in shard]
        self.assertEqual(len(flat), len(modules))
        self.assertEqual(sorted(flat), sorted(modules))

    def test_empty_targets_return_empty_tuple(self) -> None:
        """대상 모듈이 없으면 빈 튜플을 돌려주는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(quick_test_shards(pathlib.Path(tmp), (), {}), ())

    def test_measured_total_within_target_stays_single_with_original_order(self) -> None:
        """기록 시간 합계가 목표 시간 이하이면 원래 모듈 순서를 유지한 단일 튜플인지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_modules(root, ("test_a", "test_b"))
            modules = ("tests.test_b", "tests.test_a")
            half = QUICK_SHARD_TARGET_SEC / 2
            shards = quick_test_shards(
                root,
                modules,
                {"tests.test_a": half, "tests.test_b": half},
                cpu_count=20,
            )
            self.assertEqual(shards, (modules,))
            self.assertEqual(QUICK_SHARD_TARGET_SEC, 150.0)

    def test_measured_total_over_target_is_sharded_with_all_targets_once(self) -> None:
        """기록 합계가 목표를 넘으면 코어 수에 따라 샤드를 나누고 모든 대상을 정확히 한 번씩 담는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_modules(root, ("test_a", "test_b", "test_c", "test_d"))
            modules = ("tests.test_a", "tests.test_b", "tests.test_c", "tests.test_d")
            records = {name: 100.0 for name in modules}
            for cpu_count, expected_count in ((4, 3), (20, 4)):
                with self.subTest(cpu_count=cpu_count):
                    shards = quick_test_shards(root, modules, records, cpu_count=cpu_count)
                    self.assertEqual(len(shards), expected_count)
                    self._assert_exact_targets(shards, modules)

    def test_single_measured_module_stays_single(self) -> None:
        """큰 기록 시간이 있어도 테스트 클래스가 없는 모듈 하나는 단일 튜플로 남는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_modules(root, ("test_a",))
            shards = quick_test_shards(root, ("tests.test_a",), {"tests.test_a": 500.0}, cpu_count=20)
            self.assertEqual(shards, (("tests.test_a",),))

    def test_missing_requested_module_keeps_single_process(self) -> None:
        """요청한 모듈 경로가 없으면 임포트 오류 보고를 위해 원래 순서의 단일 튜플을 돌려주는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_modules(root, ("test_a",))
            modules = ("tests.test_a", "tests.test_missing")
            shards = quick_test_shards(root, modules, {"tests.test_a": 500.0}, cpu_count=20)
            self.assertEqual(shards, (modules,))

    def test_no_timing_record_single_module_stays_single(self) -> None:
        """시간 기록이 없어도 모듈 하나는 코어 수와 무관하게 단일 튜플인지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_modules(root, ("test_a",))
            shards = quick_test_shards(root, ("tests.test_a",), {}, cpu_count=20)
            self.assertEqual(shards, (("tests.test_a",),))

    def test_no_timing_record_multiple_modules_split_when_cores_allow(self) -> None:
        """시간 기록이 없으면 코어 수가 허용할 때만 여러 모듈을 샤드로 나누는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_modules(root, ("test_a", "test_b", "test_c", "test_d"))
            modules = ("tests.test_a", "tests.test_b", "tests.test_c", "tests.test_d")
            sharded = quick_test_shards(root, modules, {}, cpu_count=4)
            self.assertEqual(len(sharded), 2)
            self._assert_exact_targets(sharded, modules)
            self.assertEqual(quick_test_shards(root, modules, {}, cpu_count=2), (modules,))

    def test_none_cpu_count_reads_os_cpu_count(self) -> None:
        """`cpu_count`를 생략하면 `os.cpu_count()`를 기준으로 샤드 수를 정하는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write_modules(root, ("test_a", "test_b", "test_c", "test_d"))
            modules = ("tests.test_a", "tests.test_b", "tests.test_c", "tests.test_d")
            with patch("scripts.check_quick.os.cpu_count", return_value=4):
                sharded = quick_test_shards(root, modules, {})
            self.assertEqual(len(sharded), 2)
            self._assert_exact_targets(sharded, modules)


class TestSharedContractNotice(unittest.TestCase):
    """공용 코어 계약 변경이 병합 직후 전체 검사 안내를 남기고 계획을 막지 않는지 검증"""

    def test_contract_change_adds_merge_notice_without_blocking(self) -> None:
        """계약 파일 변경에 병합 직후 `check.ps1` 안내를 붙이고 타깃 테스트는 그대로 실행하는지 검증"""
        plan = quick_plan(REPO_ROOT, ["src/core/config.py", "scripts/check_quick.py"], targets=_doc_tool_targets)
        self.assertEqual(plan.test_modules, ("tests.tools.test_check_quick",))
        notice = next(note for note in plan.notes if note.startswith(SHARED_CONTRACT_NOTICE))
        self.assertIn("src/core/config.py", notice)
        self.assertIn("check.ps1", notice)
        self.assertIn(notice, format_plan(plan))

    def test_only_contract_paths_are_reported_sorted(self) -> None:
        """계약 파일만 정렬해 고르고 그 밖의 경로는 버리는지 검증"""
        self.assertEqual(
            shared_contract_paths(["src/core/models.py", REVIEW_DOC, "src/core/config.py"]),
            ("src/core/config.py", "src/core/models.py"),
        )
        self.assertEqual(shared_contract_paths([REVIEW_DOC]), ())

    def test_every_contract_path_is_reported(self) -> None:
        """계약 경로 목록의 항목마다 안내가 나오는지 검증"""
        for path in SHARED_CONTRACT_PATHS:
            with self.subTest(path=path):
                plan = quick_plan(REPO_ROOT, [path], targets=_doc_tool_targets)
                self.assertTrue(any(note.startswith(SHARED_CONTRACT_NOTICE) for note in plan.notes))


if __name__ == "__main__":
    unittest.main()

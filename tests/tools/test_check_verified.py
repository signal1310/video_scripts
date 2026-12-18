"""검사 검증 기록의 작업 트리 지문, 환경 지문, 기록 보관과 실행 흐름을 임시 저장소에서 검증"""

import contextlib
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from unittest.mock import patch

from scripts import check_verified
from scripts.check_quick import GIT_TIMEOUT_SEC, git_output
from scripts.check_runner import (
    MID_RUN_CHANGE_NOTICE,
    RETRY_LABEL,
    RETRY_WARNING_HEADER,
    SKIPPED_TEST_NOTICE,
    CommandResult,
    CommandSpec,
    can_record,
    main,
    working_tree_hash,
)
from scripts.check_verified import (
    VERIFIED_DIR_NAME,
    VERIFIED_FILE_RE,
    VERIFIED_KEEP_COUNT,
    Fingerprint,
    StagedPlan,
    check_staged_verified,
    classify_staged_paths,
    environment_hash,
    find_verified,
    git_stdout,
    git_text,
    installed_packages,
    save_verified,
    staged_changed_paths,
    staged_plan_for_root,
    staged_tree_hash,
    verified_dir_for_root,
)

_NOW = datetime(2026, 11, 19, 12, 0, 0)
# - 색인 항목 시각을 현재보다 과거로 두어, 시각 복사본이 항목보다 나중에 찍히는 조건을 만듦
_PAST_MTIME_OFFSET_SEC: float = 10.0


def _git_env() -> dict[str, str]:
    """`GIT_*` 상속 변수를 지운 Git 환경. `pre-commit` 훅 안에서 실행돼도 임시 저장소를 대상으로 하게 함"""
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def _git(root: str, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args], cwd=root, env=_git_env(), capture_output=True, text=True, encoding="utf-8", check=True
    )
    return completed.stdout.strip()


class _GitEnvironmentTestCase(unittest.TestCase):
    """`GIT_*` 상속 변수를 지운 환경에서 실행하는 테스트 기반

    - `pre-commit` 훅이 자식 프로세스에 넘긴 `GIT_DIR`, `GIT_INDEX_FILE`이 남으면 라이브러리 호출이
      임시 저장소 대신 부모 저장소를 대상으로 실행되어 검사 결과가 뒤바뀜
    """

    def setUp(self) -> None:
        isolated = patch.dict(os.environ, _git_env(), clear=True)
        isolated.start()
        self.addCleanup(isolated.stop)


def _init_repo(root: str) -> None:
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "check-test")
    _git(root, "config", "user.email", "check-test@example.invalid")
    pathlib.Path(root, "a.txt").write_text("one", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")


def _write(root: str, name: str, text: str) -> None:
    path = pathlib.Path(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class WorkingTreeHashTests(_GitEnvironmentTestCase):
    """작업 트리 지문이 커밋 여부와 무관하고 내용 변화에만 반응하는지, 실제 인덱스를 건드리지 않는지 검증"""

    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        _init_repo(self.root)

    def test_hash_matches_tree_after_commit(self) -> None:
        """새 파일을 둔 상태의 지문이 커밋 뒤 HEAD 트리와 같은지 검증"""
        _write(self.root, "b.txt", "two")
        before = working_tree_hash(self.root)
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "add b")
        self.assertIsNotNone(before)
        self.assertEqual(working_tree_hash(self.root), before)
        self.assertEqual(before, _git(self.root, "rev-parse", "HEAD^{tree}"))

    def test_one_byte_change_changes_hash(self) -> None:
        """추적 파일의 한 글자 변경이 지문을 바꾸는지 검증"""
        before = working_tree_hash(self.root)
        _write(self.root, "a.txt", "onE")
        self.assertNotEqual(working_tree_hash(self.root), before)

    def test_same_size_edit_with_restored_mtime_changes_hash(self) -> None:
        """색인과 수정 시각, 크기가 같아도 내용이 바뀌면 지문이 바뀌는지 검증"""
        path = pathlib.Path(self.root, "a.txt")
        past = time.time() - _PAST_MTIME_OFFSET_SEC
        os.utime(path, (past, past))
        _git(self.root, "add", "-A")
        before = working_tree_hash(self.root)
        stat = os.stat(path)
        path.write_text("onE", encoding="utf-8")
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertNotEqual(working_tree_hash(self.root), before)

    def test_new_unignored_file_changes_and_ignored_file_does_not(self) -> None:
        """무시되지 않은 새 파일은 지문을 바꾸고 무시된 파일은 바꾸지 않는지 검증"""
        _write(self.root, ".gitignore", "ignored.txt\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "ignore rule")
        base = working_tree_hash(self.root)
        _write(self.root, "ignored.txt", "x")
        self.assertEqual(working_tree_hash(self.root), base)
        _write(self.root, "new.txt", "y")
        self.assertNotEqual(working_tree_hash(self.root), base)

    def test_real_index_is_not_changed(self) -> None:
        """지문 계산 전후 실제 인덱스 파일과 스테이징 목록이 그대로인지 검증"""
        _write(self.root, "b.txt", "two")
        _git(self.root, "add", "b.txt")
        index_path = pathlib.Path(self.root, ".git", "index")
        index_before = index_path.read_bytes()
        staged_before = _git(self.root, "diff", "--cached", "--name-only")
        working_tree_hash(self.root)
        self.assertEqual(index_path.read_bytes(), index_before)
        self.assertEqual(_git(self.root, "diff", "--cached", "--name-only"), staged_before)

    def test_outside_repository_gives_none(self) -> None:
        """Git 저장소 밖에서는 지문이 없는지 검증"""
        with tempfile.TemporaryDirectory() as plain:
            self.assertIsNone(working_tree_hash(plain))


class GitHelperTests(unittest.TestCase):
    """공용 Git 호출 래퍼의 공백 정리, 환경 전달, 제한 시간과 실패 시 None 동작 검증"""

    def test_git_text_strips_output_and_forwards_env(self) -> None:
        """`git_text`가 표준 출력의 앞뒤 공백을 지우고 넘긴 환경을 그대로 전달하는지 검증"""
        completed = subprocess.CompletedProcess(args=["git"], returncode=0, stdout="  main \n", stderr="")
        env = {"GIT_INDEX_FILE": "index"}
        with patch("scripts.check_verified.subprocess.run", return_value=completed) as run_mock:
            self.assertEqual(git_text("R", ["rev-parse"], env), "main")
        self.assertEqual(run_mock.call_args.kwargs["env"], env)
        self.assertIsNone(run_mock.call_args.kwargs["timeout"])

    def test_git_output_passes_timeout_and_keeps_raw_stdout(self) -> None:
        """`git_output`이 공통 제한 시간을 넘기고 출력 공백을 그대로 두는지 검증"""
        completed = subprocess.CompletedProcess(args=["git"], returncode=0, stdout="src/a.py\n", stderr="")
        with patch("scripts.check_verified.subprocess.run", return_value=completed) as run_mock:
            self.assertEqual(git_output("R", ["diff"]), "src/a.py\n")
        self.assertEqual(run_mock.call_args.kwargs["timeout"], GIT_TIMEOUT_SEC)

    def test_git_stdout_returns_none_on_timeout_or_failure(self) -> None:
        """시간 초과 예외와 0이 아닌 종료 코드를 모두 None으로 바꾸는지 검증"""
        with patch(
            "scripts.check_verified.subprocess.run",
            side_effect=subprocess.TimeoutExpired(["git"], 1.0),
        ):
            self.assertIsNone(git_stdout("R", ["status"], timeout=1.0))
        failed = subprocess.CompletedProcess(args=["git"], returncode=1, stdout="out", stderr="err")
        with patch("scripts.check_verified.subprocess.run", return_value=failed):
            self.assertIsNone(git_stdout("R", ["status"]))


class EnvironmentFingerprintTests(unittest.TestCase):
    """환경 지문이 패키지 목록과 Python 버전에만 반응하는지 검증"""

    def test_package_version_change_changes_hash(self) -> None:
        """패키지 버전이 바뀌면 지문이 달라지고, 같은 목록은 순서와 무관하게 같은지 검증"""
        base = environment_hash("3.10.11", [("PyQt6", "6.7.1"), ("pip", "24.0")])
        self.assertEqual(base, environment_hash("3.10.11", [("pip", "24.0"), ("PyQt6", "6.7.1")]))
        self.assertNotEqual(base, environment_hash("3.10.11", [("PyQt6", "6.7.2"), ("pip", "24.0")]))
        self.assertNotEqual(base, environment_hash("3.11.0", [("PyQt6", "6.7.1"), ("pip", "24.0")]))

    def test_reads_names_and_versions_from_dist_info_directories(self) -> None:
        """dist-info 디렉터리 이름에서 패키지 이름과 버전을 pip 없이 읽는지 검증"""
        with tempfile.TemporaryDirectory() as site:
            for name in ("PyQt6_Qt6-6.7.3.dist-info", "pip-24.0.dist-info", "stray.txt"):
                os.makedirs(os.path.join(site, name)) if name.endswith(".dist-info") else pathlib.Path(site, name).touch()
            self.assertEqual(installed_packages(site), [("PyQt6_Qt6", "6.7.3"), ("pip", "24.0")])

    def test_missing_site_directory_gives_empty_list(self) -> None:
        """site-packages가 없으면 빈 목록을 돌려주는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(installed_packages(os.path.join(tmp, "missing")), [])


class VerifiedRecordTests(unittest.TestCase):
    """검증 기록의 저장, 일치 조회, 최근 보관, 깨진 파일 무시, 기록 조건을 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.verified_dir = pathlib.Path(self._tmp.name, VERIFIED_DIR_NAME)

    def test_saved_record_matches_only_same_fingerprint(self) -> None:
        """저장한 기록은 두 지문이 같을 때만 찾아지는지 검증"""
        fp = Fingerprint(tree="t" * 40, env="e" * 64)
        save_verified(self.verified_dir, fp, 1315, _NOW)
        found = find_verified(self.verified_dir, fp)
        assert found is not None
        self.assertEqual(found.tests, 1315)
        self.assertEqual(found.verified_at, "2026-11-19 12:00:00")
        self.assertIsNone(find_verified(self.verified_dir, Fingerprint(tree="u" * 40, env="e" * 64)))

    def test_only_recent_records_are_kept(self) -> None:
        """보관 개수를 넘는 오래된 기록은 지우고 최근 기록은 남기는지 검증"""
        fingerprints = [Fingerprint(tree=f"{index:040d}", env="e" * 64) for index in range(VERIFIED_KEEP_COUNT + 2)]
        for index, fp in enumerate(fingerprints):
            save_verified(self.verified_dir, fp, index, datetime(2026, 11, 19, 12, 0, index))
        names = sorted(entry.name for entry in self.verified_dir.iterdir())
        self.assertEqual(len(names), VERIFIED_KEEP_COUNT)
        self.assertTrue(all(VERIFIED_FILE_RE.fullmatch(name) for name in names))
        self.assertIsNone(find_verified(self.verified_dir, fingerprints[0]))
        self.assertIsNotNone(find_verified(self.verified_dir, fingerprints[-1]))

    def test_broken_record_is_ignored(self) -> None:
        """깨진 기록 파일이 있어도 조회가 실패하지 않고 무시하는지 검증"""
        self.verified_dir.mkdir(parents=True)
        pathlib.Path(self.verified_dir, "verified-20261119-120000-000001.json").write_text("{bad", encoding="utf-8")
        self.assertIsNone(find_verified(self.verified_dir, Fingerprint(tree="t", env="e")))

    def test_non_object_json_is_ignored_and_older_record_is_found(self) -> None:
        """객체가 아닌 JSON(`[]`, `null`)도 예외 없이 건너뛰고 이전 유효 기록을 찾는지 검증"""
        fingerprint = Fingerprint(tree="t" * 40, env="e" * 64)
        save_verified(self.verified_dir, fingerprint, 7, _NOW)
        for name, text in (
            ("verified-20261119-130000-000001.json", "[]"),
            ("verified-20261119-140000-000001.json", "null"),
        ):
            pathlib.Path(self.verified_dir, name).write_text(text, encoding="utf-8")
        found = find_verified(self.verified_dir, fingerprint)
        assert found is not None
        self.assertEqual(found.tests, 7)

    def test_failed_or_skipped_run_is_not_recordable(self) -> None:
        """실패나 스킵이 있는 실행은 기록 대상이 아니고, 깨끗한 통과만 기록 대상인지 검증"""
        spec = CommandSpec(label="shard 1/1", command=["python"])
        passed = CommandResult(spec=spec, returncode=0, output="Ran 2 tests\nOK", elapsed_sec=0.1, timed_out=False)
        failed = CommandResult(spec=spec, returncode=1, output="FAILED", elapsed_sec=0.1, timed_out=False)
        skipped = CommandResult(
            spec=spec, returncode=0, output="Ran 2 tests\nOK (skipped=1)", elapsed_sec=0.1, timed_out=False
        )
        self.assertTrue(can_record([passed]))
        self.assertFalse(can_record([passed, failed]))
        self.assertFalse(can_record([skipped]))


class MainVerificationFlowTests(_GitEnvironmentTestCase):
    """실행 흐름: 첫 통과 기록, 같은 상태 즉시 종료, 내용 변경과 환경 변경 재검사, 강제 실행, 실패 미기록"""

    def setUp(self) -> None:
        super().setUp()
        self._repo = tempfile.TemporaryDirectory()
        self.addCleanup(self._repo.cleanup)
        self.root = self._repo.name
        _init_repo(self.root)
        _write(self.root, "tests/test_one.py", "print('placeholder')\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "tests")
        self._logs = tempfile.TemporaryDirectory()
        self.addCleanup(self._logs.cleanup)
        self.log_path = pathlib.Path(self._logs.name, "video-scripts-check", "last.log")
        self.shard_calls: list[str] = []
        self.shard_returncode = 0
        self.shard_skipped = False
        # - 검사가 도는 중에 파일이 바뀐 상황을 흉내 낼 때 한 번만 참
        self.mid_run_mutation = False
        # - 재실행(같은 테스트를 한 번 더 돌림)은 대상 테스트가 실제로 통과할 때만 통과로 흉내 냄. 기본은 계속 실패
        self.retry_returncode = 1
        self.retry_calls: list[str] = []
        self.packages: list[tuple[str, str]] = [("PyQt6", "6.7.1")]

    def _fake_run(self, spec: CommandSpec, cwd: str, env: dict[str, str]) -> CommandResult:
        if spec.label == RETRY_LABEL:
            self.retry_calls.append(spec.label)
            output = "Ran 3 tests in 0.1s\nOK" if self.retry_returncode == 0 else "FAILED (failures=1)"
            return CommandResult(spec=spec, returncode=self.retry_returncode, output=output, elapsed_sec=0.1, timed_out=False)
        if spec.label.startswith("shard"):
            self.shard_calls.append(spec.label)
            if self.mid_run_mutation:
                self.mid_run_mutation = False
                _write(self.root, "mid-run.txt", "changed during run")
            passed = "Ran 3 tests in 0.1s\nOK (skipped=1)" if self.shard_skipped else "Ran 3 tests in 0.1s\nOK"
            output = passed if self.shard_returncode == 0 else "FAIL: test_x (tests.test_one.A)\nRan 3 tests in 0.1s\nFAILED (failures=1)"
            return CommandResult(spec=spec, returncode=self.shard_returncode, output=output, elapsed_sec=0.1, timed_out=False)
        return CommandResult(spec=spec, returncode=0, output="", elapsed_sec=0.0, timed_out=False)

    def _run(self, *extra: str) -> tuple[int, str]:
        fix = CommandResult(
            spec=CommandSpec(label="Ruff 자동 수정", command=["ruff"]), returncode=0, output="", elapsed_sec=0.0, timed_out=False
        )
        out = io.StringIO()
        with (
            patch("scripts.check_runner.apply_ruff_fixes", return_value=([], fix)),
            patch("scripts.check_runner.run_command", side_effect=self._fake_run),
            patch("scripts.check_runner.resolve_log_path", return_value=self.log_path),
            patch("scripts.check_verified.installed_packages", side_effect=lambda _site: list(self.packages)),
            contextlib.redirect_stdout(out),
        ):
            code = main([self.root, *extra])
        return code, out.getvalue()

    def _verified_files(self) -> list[str]:
        verified = self.log_path.parent / VERIFIED_DIR_NAME
        return sorted(entry.name for entry in verified.iterdir()) if verified.is_dir() else []

    def test_second_run_in_same_state_skips_checks(self) -> None:
        """통과한 상태를 기록하고, 같은 상태의 두 번째 실행은 검사 없이 이미 검증됨으로 끝나는지 검증"""
        code, first = self._run()
        self.assertEqual(code, 0)
        self.assertIn("검증한 트리", first)
        self.assertEqual(len(self._verified_files()), 1)
        calls = len(self.shard_calls)
        code, second = self._run()
        self.assertEqual(code, 0)
        self.assertIn("이미 검증됨", second)
        self.assertEqual(len(self.shard_calls), calls)

    def test_content_change_and_new_file_force_full_check(self) -> None:
        """추적 파일을 바꾸거나 무시되지 않은 새 파일을 두면 다시 전체 검사하는지 검증"""
        self._run()
        calls = len(self.shard_calls)
        _write(self.root, "tests/test_one.py", "print('changed')\n")
        self._run()
        self.assertGreater(len(self.shard_calls), calls)
        calls = len(self.shard_calls)
        _write(self.root, "extra.txt", "new")
        self._run()
        self.assertGreater(len(self.shard_calls), calls)

    def test_commit_without_content_change_still_skips(self) -> None:
        """스테이징만 된 상태에서 검증한 뒤 내용을 바꾸지 않고 커밋하면 이미 검증됨이 되는지 검증"""
        _write(self.root, "extra.txt", "new")
        _git(self.root, "add", "extra.txt")
        self._run()
        _git(self.root, "commit", "-q", "-m", "snapshot")
        calls = len(self.shard_calls)
        code, out = self._run()
        self.assertEqual(code, 0)
        self.assertIn("이미 검증됨", out)
        self.assertEqual(len(self.shard_calls), calls)

    def test_package_change_forces_full_check(self) -> None:
        """패키지 목록이 바뀌면 같은 내용이어도 다시 전체 검사하는지 검증"""
        self._run()
        calls = len(self.shard_calls)
        self.packages = [("PyQt6", "6.7.2")]
        self._run()
        self.assertGreater(len(self.shard_calls), calls)

    def test_force_runs_full_check_even_with_record(self) -> None:
        """--force는 기록이 있어도 전체 검사를 하고 기록을 갱신하는지 검증"""
        self._run()
        calls = len(self.shard_calls)
        code, out = self._run("--force")
        self.assertEqual(code, 0)
        self.assertGreater(len(self.shard_calls), calls)
        self.assertNotIn("이미 검증됨", out)

    def test_failed_run_is_not_recorded(self) -> None:
        """실패한 실행은 검증 기록을 남기지 않는지 검증"""
        self.shard_returncode = 1
        code, _out = self._run()
        self.assertEqual(code, 1)
        self.assertEqual(self._verified_files(), [])

    def test_retry_pass_is_recorded_with_warning(self) -> None:
        """실패한 테스트가 한 번 재실행에 통과하면 경고와 함께 종료 코드 0으로 끝나고 검증 기록을 남기는지 검증"""
        self.shard_returncode = 1
        self.retry_returncode = 0
        code, out = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(len(self.retry_calls), 1)
        self.assertIn(RETRY_WARNING_HEADER, out)
        self.assertEqual(len(self._verified_files()), 1)

    def test_mid_run_change_skips_verified_record(self) -> None:
        """검사 중 파일이 바뀌면 지문이 달라져 검증 기록을 남기지 않고 안내를 출력하는지 검증"""
        self.mid_run_mutation = True
        code, out = self._run()
        self.assertEqual(code, 0)
        self.assertIn(MID_RUN_CHANGE_NOTICE, out)
        self.assertEqual(self._verified_files(), [])

    def test_skipped_tests_skip_verified_record_with_notice(self) -> None:
        """스킵된 테스트가 있는 통과는 검증 기록을 남기지 않고 안내를 출력하는지 검증"""
        self.shard_skipped = True
        code, out = self._run()
        self.assertEqual(code, 0)
        self.assertIn(SKIPPED_TEST_NOTICE, out)
        self.assertEqual(self._verified_files(), [])


class StagedVerifiedTests(_GitEnvironmentTestCase):
    """스테이징 트리와 실행 환경 지문으로 검증 기록을 조회하고 CLI 종료 코드로 알리는지 검증"""

    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        _init_repo(self.root)
        _write(self.root, "b.txt", "two")
        _git(self.root, "add", "b.txt")
        self.packages: list[tuple[str, str]] = [("PyQt6", "6.7.1")]

    def _save_record(self) -> None:
        """현재 스테이징 트리와 패키지 목록의 검증 기록을 남김"""
        tree = staged_tree_hash(self.root)
        assert tree is not None
        verified = verified_dir_for_root(self.root)
        assert verified is not None
        fingerprint = Fingerprint(tree=tree, env=environment_hash(sys.version, self.packages))
        save_verified(verified, fingerprint, 42, _NOW)

    def test_matching_staged_tree_and_environment_hits(self) -> None:
        """스테이징 트리와 환경이 기록과 같으면 조회에 걸리고 CLI가 0으로 끝나는지 검증"""
        self._save_record()
        with (
            patch("scripts.check_verified.installed_packages", return_value=self.packages),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            record = check_staged_verified(self.root)
            code = check_verified.main(["--staged", "--root", self.root])
        self.assertEqual(code, 0)
        assert record is not None
        self.assertEqual(record.tests, 42)
        self.assertIn("이미 검증됨", out.getvalue())

    def test_staged_content_change_misses(self) -> None:
        """스테이징된 내용이 기록과 다르면 조회에 걸리지 않고 CLI가 1로 끝나는지 검증"""
        self._save_record()
        _write(self.root, "b.txt", "changed")
        _git(self.root, "add", "b.txt")
        with (
            patch("scripts.check_verified.installed_packages", return_value=self.packages),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertIsNone(check_staged_verified(self.root))
            self.assertEqual(check_verified.main(["--staged", "--root", self.root]), 1)

    def test_partial_commit_index_is_honored(self) -> None:
        """`GIT_INDEX_FILE`(부분 커밋 임시 인덱스)의 트리를 조회 대상으로 삼는지 검증"""
        self._save_record()
        with tempfile.TemporaryDirectory() as holder:
            index_path = os.path.join(holder, "index")
            env = {**_git_env(), "GIT_INDEX_FILE": index_path}
            subprocess.run(["git", "read-tree", "HEAD"], cwd=self.root, env=env, check=True, capture_output=True)
            _write(self.root, "b.txt", "three")
            subprocess.run(["git", "add", "b.txt"], cwd=self.root, env=env, check=True, capture_output=True)
            with (
                patch("scripts.check_verified.installed_packages", return_value=self.packages),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertIsNotNone(check_staged_verified(self.root))
                with patch.dict(os.environ, {"GIT_INDEX_FILE": index_path}):
                    self.assertIsNone(check_staged_verified(self.root))
                    self.assertEqual(check_verified.main(["--staged", "--root", self.root]), 1)

    def test_package_version_change_misses(self) -> None:
        """패키지 버전이 바뀐 실행 환경은 같은 스테이징 트리라도 조회에 걸리지 않는지 검증"""
        self._save_record()
        with (
            patch("scripts.check_verified.installed_packages", return_value=[("PyQt6", "6.7.2")]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertIsNone(check_staged_verified(self.root))
            self.assertEqual(check_verified.main(["--staged", "--root", self.root]), 1)

    def test_linked_worktree_reads_common_git_dir_record(self) -> None:
        """링크드 워크트리가 공용 Git 디렉터리의 검증 기록을 조회하는지 검증"""
        with tempfile.TemporaryDirectory() as holder:
            worktree = os.path.join(holder, "wt")
            _git(self.root, "worktree", "add", "-q", "-b", "wt-branch", worktree)
            _write(worktree, "c.txt", "three")
            subprocess.run(["git", "add", "c.txt"], cwd=worktree, env=_git_env(), check=True, capture_output=True)
            common = verified_dir_for_root(self.root)
            assert common is not None
            self.assertEqual(verified_dir_for_root(worktree), common)
            tree = staged_tree_hash(worktree)
            assert tree is not None
            fingerprint = Fingerprint(tree=tree, env=environment_hash(sys.version, self.packages))
            save_verified(common, fingerprint, 42, _NOW)
            with patch("scripts.check_verified.installed_packages", return_value=self.packages):
                self.assertIsNotNone(check_staged_verified(worktree))
                self.assertIsNone(check_staged_verified(self.root))

    def test_non_git_directory_and_broken_record_miss(self) -> None:
        """Git 저장소가 아니거나 기록 파일이 깨졌으면 조회에 걸리지 않는지 검증"""
        with tempfile.TemporaryDirectory() as plain, contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(check_staged_verified(plain))
            self.assertEqual(check_verified.main(["--staged", "--root", plain]), 1)
        self._save_record()
        verified = verified_dir_for_root(self.root)
        assert verified is not None
        for path in verified.iterdir():
            path.write_text("{bad", encoding="utf-8")
        with (
            patch("scripts.check_verified.installed_packages", return_value=self.packages),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertIsNone(check_staged_verified(self.root))


class StagedChangedPathTests(_GitEnvironmentTestCase):
    """스테이징 경로 수집과 분류: 삭제 경로 포함, 이름 변경 양쪽 경로, 첫 커밋 저장소, 비저장소 폴백을 검증"""

    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        _init_repo(self.root)
        _write(self.root, "module.py", "value = 1\n")
        _write(self.root, "docs/guide.md", "# guide\n")
        _write(self.root, "pyproject.toml", "[project]\nname = 'sample'\n")
        _write(self.root, "assets/sample.png", "binary\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "sources")

    def test_deleted_paths_stay_in_the_change_list(self) -> None:
        """삭제된 `.py`와 `docs/` 경로도 변경 목록에 남아 해당 검사를 실행하는지 검증"""
        (pathlib.Path(self.root, "module.py")).unlink()
        (pathlib.Path(self.root, "docs", "guide.md")).unlink()
        _git(self.root, "add", "-A")
        paths = staged_changed_paths(self.root)
        assert paths is not None
        self.assertIn("module.py", paths)
        self.assertIn("docs/guide.md", paths)
        self.assertEqual(classify_staged_paths(paths), StagedPlan(run_py=True, run_sync=True))

    def test_rename_keeps_both_paths_and_runs_sync_checks(self) -> None:
        """`git mv`로 이름을 바꾸면 기존 경로도 남아 동기화 검사를 실행하는지 검증"""
        _git(self.root, "mv", "pyproject.toml", "pyproject.backup")
        paths = staged_changed_paths(self.root)
        assert paths is not None
        self.assertIn("pyproject.toml", paths)
        self.assertIn("pyproject.backup", paths)
        self.assertEqual(staged_plan_for_root(self.root), StagedPlan(run_py=True, run_sync=True))

    def test_deleting_non_meta_file_runs_sync_checks(self) -> None:
        """메타와 파이썬에 무관한 파일을 삭제하면 판단 근거가 없으므로 동기화 검사를 실행하는지 검증"""
        pathlib.Path(self.root, "assets", "sample.png").unlink()
        _git(self.root, "add", "-A")
        self.assertEqual(staged_plan_for_root(self.root), StagedPlan(run_py=False, run_sync=True))

    def test_unborn_head_repo_lists_index_paths(self) -> None:
        """커밋이 아직 없는 저장소는 인덱스 전체를 첫 커밋 대상으로 보는지 검증"""
        with tempfile.TemporaryDirectory() as fresh:
            _git(fresh, "init", "-q")
            _write(fresh, "first.py", "value = 1\n")
            _git(fresh, "add", "-A")
            self.assertEqual(staged_changed_paths(fresh), ["first.py"])

    def test_non_git_directory_falls_back_to_running_both(self) -> None:
        """Git 정보를 읽지 못하면 경로를 모르는 것으로 보고 두 검사를 모두 실행하는지 검증"""
        with tempfile.TemporaryDirectory() as plain:
            self.assertIsNone(staged_changed_paths(plain))
            self.assertEqual(staged_plan_for_root(plain), StagedPlan(run_py=True, run_sync=True))

    def test_staged_plan_cli_reports_one_line_token(self) -> None:
        """`--staged-plan`이 스테이징 경로에 맞는 토큰 한 줄을 출력하고 0으로 끝나는지 검증"""
        cases: list[tuple[str | None, str]] = [
            (None, "no-py no-sync"),
            ("assets/sample.png", "no-py no-sync"),
            ("docs/guide.md", "no-py sync"),
            ("src/core/config.py", "py sync"),
            ("module.py", "py no-sync"),
        ]
        for name, expected in cases:
            _git(self.root, "reset", "-q")
            if name is not None:
                _write(self.root, name, "x")
                _git(self.root, "add", name)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = check_verified.main(["--staged-plan", "--root", self.root])
            self.assertEqual(code, 0)
            self.assertEqual(out.getvalue().strip(), expected)


def _git_sh_exe() -> str | None:
    """Git이 함께 배포하는 셸 실행 파일 경로. `shutil.which("git")`에서 상대 경로로 유도"""
    git = shutil.which("git")
    if git is not None:
        git_root = pathlib.Path(git).resolve().parent.parent
        for candidate in (git_root / "bin" / "sh.exe", git_root / "usr" / "bin" / "sh.exe"):
            if candidate.is_file():
                return str(candidate)
    return shutil.which("sh")


# 훅이 실행하는 도구 자리에 두는 통과 스텁. 실행 여부를 기록하고 실제 Ruff/BasedPyright 설치에 기대지 않음
_STUB_TOOL_SCRIPT = '#!/bin/sh\nprintf "%s\\n" "$(basename "$0")" >> "$CHECK_TOOL_LOG"\nexit 0\n'
# 훅이 스테이징 스냅숏에서 unittest로 실행하는 대상 모듈
_STUB_TEST_MODULES = (
    "test_metadata_sync",
    "test_meta_manifest",
    "test_policy_sync",
    "test_terminology_sync",
    "test_plan_index_sync",
    "test_doc_helpers",
)


class PreCommitHookTests(_GitEnvironmentTestCase):
    """커밋 훅을 실제 셸로 실행해 검증 캐시 적중, 워크트리 `.venv` 폴백, 위생 선행 실패를 검증

    - 훅은 Ruff/BasedPyright/unittest까지 실행하므로 통과 스텁으로 그 단계를 검사함
    - `.venv`는 실행 중 인터프리터를 복사하고 `pyvenv.cfg`를 써서 만들어 외부 도구 설치에 기대지 않음
    """

    def setUp(self) -> None:
        super().setUp()
        sh = _git_sh_exe()
        self.assertIsNotNone(sh, "Git의 sh 실행 파일을 찾지 못해 커밋 훅을 실행할 수 없음")
        assert sh is not None
        self.sh = sh
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = pathlib.Path(self._tmp.name)
        self._logs = tempfile.TemporaryDirectory()
        self.addCleanup(self._logs.cleanup)
        self.log_dir = pathlib.Path(self._logs.name)
        self.tool_log = self.log_dir / "tools.log"
        self.git_trace = self.log_dir / "git-trace.log"
        self.sync_marker = self.log_dir / "sync-ran.marker"
        _init_repo(str(self.root))
        self._install_hook_files()
        self._install_stub_venv()
        self._install_stub_tools()

    def _install_hook_files(self) -> None:
        """훅이 실행하는 스크립트, 위생 규칙, unittest 대상 모듈을 임시 저장소에 커밋"""
        repo = pathlib.Path(__file__).resolve().parents[2]
        for name in ("check_verified.py", "verify_hygiene.py", "hygiene_rules.json"):
            target = self.root / "scripts" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((repo / "scripts" / name).read_bytes())
        hook = self.root / "scripts" / "hooks" / "pre-commit"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_bytes((repo / "scripts" / "hooks" / "pre-commit").read_bytes())
        _write(str(self.root), "tests/__init__.py", "")
        _write(str(self.root), "tests/tools/__init__.py", "")
        for name in _STUB_TEST_MODULES:
            _write(str(self.root), f"tests/tools/{name}.py", "")
        _git(str(self.root), "add", "-A")
        _git(str(self.root), "commit", "-q", "-m", "hook")

    def _install_stub_venv(self) -> None:
        """실행 중 인터프리터를 복사한 `.venv`를 만들어 훅의 인터프리터 탐색만 검사"""
        venv = self.root / ".venv"
        bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
        bin_dir.mkdir(parents=True)
        executable = bin_dir / pathlib.Path(sys.executable).name
        executable.write_bytes(pathlib.Path(sys.executable).read_bytes())
        executable.chmod(0o755)
        (venv / "pyvenv.cfg").write_text(
            f"home = {sys.base_prefix}\ninclude-system-site-packages = false\n", encoding="utf-8"
        )

    def _install_stub_tools(self) -> None:
        """훅이 찾는 Ruff와 BasedPyright 자리에 통과 스텁을 두어 정적 검사 단계를 통과시킴"""
        bin_dir = self.root / ".venv" / ("Scripts" if os.name == "nt" else "bin")
        suffix = ".exe" if os.name == "nt" else ""
        for name in ("ruff", "basedpyright"):
            stub = bin_dir / f"{name}{suffix}"
            stub.write_text(_STUB_TOOL_SCRIPT, encoding="utf-8", newline="\n")
            stub.chmod(0o755)

    def _stub_environment_hash(self) -> str:
        """복사한 인터프리터는 site-packages가 없으므로 패키지 목록이 빈 환경 지문"""
        return environment_hash(sys.version, [])

    def _run_hook(
        self, cwd: pathlib.Path, extra_env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.sh, str(cwd / "scripts" / "hooks" / "pre-commit")],
            cwd=cwd,
            env={
                **_git_env(),
                "PYTHONUTF8": "1",
                "CHECK_TOOL_LOG": str(self.tool_log),
                "CHECK_SYNC_MARKER": str(self.sync_marker),
                "GIT_TRACE": str(self.git_trace),
                **(extra_env or {}),
            },
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )

    def _stage(self, name: str, text: str) -> None:
        """파일을 만들어 스테이징"""
        _write(str(self.root), name, text)
        _git(str(self.root), "add", name)

    def _tool_calls(self) -> list[str]:
        """훅이 실행한 Ruff/BasedPyright 스텁의 이름 목록"""
        if not self.tool_log.is_file():
            return []
        return self.tool_log.read_text(encoding="utf-8").split()

    def _git_trace_lines(self) -> list[str]:
        """훅이 실행한 Git 명령의 추적 기록"""
        if not self.git_trace.is_file():
            return []
        return self.git_trace.read_text(encoding="utf-8", errors="replace").splitlines()

    def _exported_full_index(self) -> bool:
        """훅이 `git checkout-index -f -a`로 인덱스 전체를 내보냈는지"""
        return any("checkout-index -f -a" in line for line in self._git_trace_lines())

    def test_verified_record_skips_stage_dir_and_static_checks(self) -> None:
        """검증 기록이 맞으면 임시 폴더 생성과 Ruff/BasedPyright/unittest 없이 0으로 끝나는지 검증"""
        _write(str(self.root), "note.txt", "hi")
        _git(str(self.root), "add", "note.txt")
        tree = staged_tree_hash(str(self.root))
        verified = verified_dir_for_root(str(self.root))
        assert tree is not None and verified is not None
        save_verified(verified, Fingerprint(tree=tree, env=self._stub_environment_hash()), 42, _NOW)
        result = self._run_hook(self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("이미 검증됨", result.stdout)
        self.assertNotIn("Running Ruff", result.stdout)
        self.assertFalse((self.root / ".git" / "precommit-stage").exists())
        self.assertFalse(any("checkout-index" in line for line in self._git_trace_lines()))

    def test_worktree_without_local_venv_uses_common_venv(self) -> None:
        """로컬 `.venv`가 없는 링크드 워크트리가 공용 저장소 `.venv`로 검증 캐시를 조회하는지 검증"""
        with tempfile.TemporaryDirectory() as holder:
            worktree = pathlib.Path(holder, "wt")
            _git(str(self.root), "worktree", "add", "-q", "-b", "wt-branch", str(worktree))
            _write(str(worktree), "note.txt", "hi")
            subprocess.run(["git", "add", "note.txt"], cwd=worktree, env=_git_env(), check=True, capture_output=True)
            tree = staged_tree_hash(str(worktree))
            verified = verified_dir_for_root(str(self.root))
            assert tree is not None and verified is not None
            save_verified(verified, Fingerprint(tree=tree, env=self._stub_environment_hash()), 42, _NOW)
            result = self._run_hook(worktree)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("이미 검증됨", result.stdout)
        self.assertNotIn(".venv를 찾지 못했습니다", result.stderr)

    def test_worktree_cache_miss_with_inherited_index_file_runs_checks(self) -> None:
        """`GIT_INDEX_FILE`를 물려받은 워크트리 훅이 그 인덱스로 캐시를 조회해 미적중이면 전체 검사를 실행하는지 검증

        - 부분 커밋이 만든 임시 인덱스가 자식 프로세스로 넘어오면 해당 인덱스의 트리로만 캐시를 찾아야 함
        """
        with tempfile.TemporaryDirectory() as holder:
            worktree = pathlib.Path(holder, "wt")
            _git(str(self.root), "worktree", "add", "-q", "-b", "wt-index-branch", str(worktree))
            _write(str(worktree), "note.txt", "hi")
            subprocess.run(["git", "add", "note.txt"], cwd=worktree, env=_git_env(), check=True, capture_output=True)
            tree = staged_tree_hash(str(worktree))
            verified = verified_dir_for_root(str(self.root))
            assert tree is not None and verified is not None
            save_verified(verified, Fingerprint(tree=tree, env=self._stub_environment_hash()), 42, _NOW)
            with tempfile.TemporaryDirectory() as index_holder:
                index_path = os.path.join(index_holder, "index")
                index_env = {**_git_env(), "GIT_INDEX_FILE": index_path}
                subprocess.run(["git", "read-tree", "HEAD"], cwd=worktree, env=index_env, check=True, capture_output=True)
                _write(str(worktree), "extra.py", "value = 1\n")
                subprocess.run(["git", "add", "extra.py"], cwd=worktree, env=index_env, check=True, capture_output=True)
                stage_dir = pathlib.Path(worktree, _git(str(worktree), "rev-parse", "--git-dir"), "precommit-stage")
                result = self._run_hook(worktree, {"GIT_INDEX_FILE": index_path})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("이미 검증됨", result.stdout)
        self.assertIn("Running Ruff", result.stdout)
        self.assertFalse(stage_dir.exists())

    def test_cache_miss_exports_full_index_over_hygiene_files(self) -> None:
        """캐시 미스로 전체 인덱스를 내보낼 때 위생 선행 내보내기 파일과 겹쳐도 0으로 끝나는지 검증

        - `git checkout-index -a`에 `-f`가 없으면 먼저 내보낸 파일에서 `already exists, no checkout`으로 실패함
        """
        _write(str(self.root), "clean.py", "value = 1\n")
        _git(str(self.root), "add", "clean.py")
        result = self._run_hook(self.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("already exists, no checkout", result.stderr)
        self.assertIn("Running Ruff", result.stdout)
        self.assertIn("Running BasedPyright", result.stdout)
        self.assertFalse((self.root / ".git" / "precommit-stage").exists())

    def test_markdown_only_commit_skips_static_checks_and_runs_sync_tests(self) -> None:
        """`.md`만 스테이징하면 Ruff/BasedPyright 없이 동기화 unittest만 실행하는지 검증"""
        _write(
            str(self.root),
            "tests/tools/test_metadata_sync.py",
            "import os\nimport pathlib\npathlib.Path(os.environ['CHECK_SYNC_MARKER']).write_text('ran')\n",
        )
        _git(str(self.root), "add", "tests/tools/test_metadata_sync.py")
        _git(str(self.root), "commit", "-q", "-m", "sync marker")
        _write(str(self.root), "notes.md", "# notes\n")
        _git(str(self.root), "add", "notes.md")
        result = self._run_hook(self.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Staged path plan: no-py sync", result.stdout)
        self.assertIn("sync check (staged snapshot)", result.stdout)
        self.assertNotIn("Running Ruff", result.stdout)
        self.assertNotIn("Running BasedPyright", result.stdout)
        self.assertEqual(self._tool_calls(), [])
        self.assertTrue(self._exported_full_index())
        self.assertTrue(self.sync_marker.is_file(), "동기화 unittest가 스테이징 스냅숏에서 실행되지 않음")

    def test_non_metadata_asset_commit_skips_export_and_all_checks(self) -> None:
        """메타와 파이썬에 무관한 경로만 스테이징하면 전체 내보내기와 모든 검사를 건너뛰는지 검증"""
        self._stage("assets/sample.png", "binary")
        result = self._run_hook(self.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Skipping static and sync checks", result.stdout)
        self.assertNotIn("Running Ruff", result.stdout)
        self.assertNotIn("Running BasedPyright", result.stdout)
        self.assertNotIn("sync check (staged snapshot)", result.stdout)
        self.assertEqual(self._tool_calls(), [])
        self.assertFalse(self._exported_full_index())

    def test_python_commit_checks_staged_snapshot_and_blocks_on_type_failure(self) -> None:
        """`.py` 커밋은 스테이징 스냅숏으로 BasedPyright를 실행하고 실패 시 커밋을 막는지 검증"""
        bin_dir = self.root / ".venv" / ("Scripts" if os.name == "nt" else "bin")
        suffix = ".exe" if os.name == "nt" else ""
        (bin_dir / f"basedpyright{suffix}").write_text(
            '#!/bin/sh\ngrep -q "TYPE_ERROR" clean.py && exit 1\nexit 0\n', encoding="utf-8", newline="\n"
        )
        self._stage("clean.py", "value = 1\n")
        # 작업 트리에만 있는 변경은 스테이징 스냅숏 검사에 섞이지 않아야 함
        _write(str(self.root), "clean.py", "TYPE_ERROR value = 1\n")
        staged_only = self._run_hook(self.root)
        self.assertEqual(staged_only.returncode, 0, staged_only.stdout + staged_only.stderr)
        self.assertIn("Running BasedPyright", staged_only.stdout)
        _git(str(self.root), "add", "clean.py")
        with_error = self._run_hook(self.root)
        self.assertNotEqual(with_error.returncode, 0)
        self.assertIn("Running BasedPyright", with_error.stdout)

    def test_hygiene_violation_fails_before_static_checks(self) -> None:
        """금지 파일이 스테이징되면 전체 인덱스 내보내기와 Ruff/BasedPyright 없이 실패하는지 검증"""
        _write(str(self.root), "secrets.sqlite3", "x")
        _git(str(self.root), "add", "secrets.sqlite3")
        result = self._run_hook(self.root)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("secrets.sqlite3", result.stdout + result.stderr)
        self.assertNotIn("Running Ruff", result.stdout)
        self.assertNotIn("BasedPyright", result.stdout)


if __name__ == "__main__":
    unittest.main()

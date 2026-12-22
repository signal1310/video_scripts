"""검사 실행기의 샤드 배분, 종료 코드 표기, 제한 시간 구분, 실패 로그, 선행 게이트와 Fail-Fast를 검증"""

import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from collections.abc import Sequence
from datetime import datetime
from unittest.mock import patch

from scripts.check_quick import QuickCheckError
from scripts.check_runner import (
    FAIL_FAST_CANCELLED_NOTICE,
    OPEN_BACKLOG_REMINDER_THRESHOLD,
    PYRIGHT_THREADS,
    QUICK_LOG_NOTE,
    QUICK_TEST_LABEL,
    REAL_FFMPEG_ENV,
    RERUN_TEST_LABEL,
    RUFF_FIX_LABEL,
    Fingerprint,
    apply_ruff_fixes,
    build_env,
    build_specs,
    confirm_flaky_tests,
    coverage_progress_line,
    flaky_backlog_reminder,
    main,
    open_backlog_count,
    record_flaky_failures,
    run_all,
    run_command,
    run_retry,
    static_step_specs,
)
from scripts.check_shards import (
    COVERAGE_ENV,
    FAILURE_LOG_RE,
    LOG_END_MARKER,
    LOG_FILE_NAME,
    LOG_KEEP_COUNT,
    RETRY_LABEL,
    RETRY_WARNING_HEADER,
    RETRY_WARNING_HEADER_MODULES,
    SHARD_KILL_MARGIN_SEC,
    SHARD_TIMEOUT_SEC,
    SHARD_WRAPPER,
    TIMINGS_FILE_NAME,
    CommandResult,
    CommandSpec,
    can_record_retried,
    default_shard_count,
    describe_failure,
    discover_test_modules,
    failure_log_name,
    failure_log_time,
    format_exit_code,
    format_failure,
    list_failure_logs,
    load_timings,
    module_name,
    parse_timings,
    plan_shards,
    prune_failure_logs,
    render_log,
    resolve_log_path,
    retry_targets,
    save_run_logs,
    save_timings,
    shard_command,
    write_log,
)
from scripts.check_verified import LOG_DIR_NAME
from scripts.flaky_ledger import KIND_CONFIRMED, KIND_FAIL, LEDGER_FILE_NAME, read_events

from tests._repo_root import REPO_ROOT as _REPO_ROOT

_SLOW_MODULE = "import time\nimport unittest\n\nclass SlowTest(unittest.TestCase):\n    def test_slow(self):\n        time.sleep(3)\n"
_FAST_MODULE = "import unittest\n\nclass FastTest(unittest.TestCase):\n    def test_fast(self):\n        self.assertTrue(True)\n"
_PRINT_MODULE = (
    "import unittest\n\nclass PrintTest(unittest.TestCase):\n"
    "    def test_print(self):\n        print('PROBE_STDOUT_MARKER')\n"
)


def _result(
    *,
    returncode: int = 1,
    output: str = "",
    timed_out: bool = False,
    modules: tuple[str, ...] = (),
) -> CommandResult:
    spec = CommandSpec(label="shard 1/1", command=["python"], timeout_sec=None, modules=modules)
    return CommandResult(spec=spec, returncode=returncode, output=output, elapsed_sec=1.0, timed_out=timed_out)


class PlanShardsTests(unittest.TestCase):
    def test_modules_are_split_by_size_without_loss(self) -> None:
        """모듈이 하나의 샤드에만 들어가고, 크기 내림차순 탐욕 배분으로 나뉘는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            modules: dict[str, str] = {}
            for name, size in (("test_a", 300), ("test_b", 200), ("test_c", 200), ("test_d", 100)):
                path = os.path.join(tmp, name + ".py")
                with open(path, "wb") as f:
                    f.write(b"x" * size)
                modules["tests." + name] = path
            shards = plan_shards(modules, 2)
        self.assertEqual(
            shards,
            [["tests.test_a", "tests.test_d"], ["tests.test_b", "tests.test_c"]],
        )


class DiscoverTestModulesTests(unittest.TestCase):
    """하위 폴더의 테스트 모듈을 점 경로 이름으로 찾고, 도우미 모듈과 테스트가 아닌 파일은 제외하는지 검증"""

    def test_nested_test_modules_get_dotted_names_and_helpers_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            for rel in (
                "tests/test_top.py",
                "tests/_helper.py",
                "tests/core/encode/test_x.py",
                "tests/core/helper.py",
                "tests/core/encode/notes.txt",
            ):
                path = os.path.join(root, *rel.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write("")
            found = discover_test_modules(root)
        self.assertEqual(sorted(found), ["tests.core.encode.test_x", "tests.test_top"])
        self.assertEqual(module_name(root, found["tests.core.encode.test_x"]), "tests.core.encode.test_x")


class ShardSizingTests(unittest.TestCase):
    """샤드 수 공식, 기록 우선 배분, 기록이 없을 때 파일 크기 추정, 구분 마커 파싱과 기록 병합을 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _modules(self, *specs: tuple[str, int]) -> dict[str, str]:
        """이름과 크기로 임시 테스트 파일을 만들고 점 경로 이름에서 파일 경로로 매핑"""
        modules: dict[str, str] = {}
        for name, size in specs:
            path = os.path.join(self._tmp.name, name + ".py")
            with open(path, "wb") as f:
                f.write(b"x" * size)
            modules["tests." + name] = path
        return modules

    def test_shard_count_is_half_of_logical_cores_with_floor_of_one(self) -> None:
        """샤드 수가 논리 코어 수의 절반이고, 코어 수를 모르거나 작으면 최소 1인지 검증"""
        self.assertEqual(default_shard_count(20), 10)
        self.assertEqual(default_shard_count(3), 1)
        self.assertEqual(default_shard_count(None), 1)

    def test_recorded_times_override_file_size(self) -> None:
        """기록 시간이 있으면 파일 크기보다 기록을 우선해 긴 모듈부터 배분하는지 검증"""
        modules = self._modules(("test_a", 100), ("test_b", 300), ("test_c", 200))
        shards = plan_shards(modules, 2, {"tests.test_a": 9.0, "tests.test_b": 1.0, "tests.test_c": 1.0})
        self.assertEqual(shards, [["tests.test_a"], ["tests.test_b", "tests.test_c"]])

    def test_missing_records_are_estimated_from_size(self) -> None:
        """기록이 없는 모듈은 기록된 초당 비율로 파일 크기에서 추정해 배분하는지 검증"""
        modules = self._modules(("test_a", 100), ("test_b", 300), ("test_c", 200))
        shards = plan_shards(modules, 2, {"tests.test_a": 9.0})
        self.assertEqual(shards, [["tests.test_b"], ["tests.test_c", "tests.test_a"]])

    def test_marker_block_is_parsed_and_missing_marker_gives_empty(self) -> None:
        """구분 마커 사이 JSON만 읽고 마커가 없으면 빈 매핑을 반환하는지 검증"""
        output = 'Ran 1 test\nTIMINGS_BEGIN {"tests.test_a": 1.5} TIMINGS_END\n'
        self.assertEqual(parse_timings(output), {"tests.test_a": 1.5})
        self.assertEqual(parse_timings("Ran 1 test\nOK"), {})

    def test_broken_or_missing_timing_file_gives_empty_records(self) -> None:
        """기록 파일이 없거나 깨졌을 때 빈 기록으로 처리해 파일 크기 배분으로 되돌아가는지 검증"""
        self.assertEqual(load_timings(pathlib.Path(self._tmp.name, "missing.json")), {})
        broken = pathlib.Path(self._tmp.name, TIMINGS_FILE_NAME)
        broken.write_text("{not json", encoding="utf-8")
        self.assertEqual(load_timings(broken), {})

    def test_save_timings_merges_with_previous_records(self) -> None:
        """이번 실행의 측정값이 이전 기록의 같은 모듈을 덮어쓰고 나머지 기록은 남기는지 검증"""
        last_path = pathlib.Path(self._tmp.name, LOG_DIR_NAME, LOG_FILE_NAME)
        measured = _result(returncode=0, output='TIMINGS_BEGIN {"tests.test_b": 2.0} TIMINGS_END')
        modules = {"tests.test_a", "tests.test_b"}
        save_timings(last_path, {"tests.test_a": 1.0, "tests.test_b": 9.0}, [measured], modules)
        saved = load_timings(last_path.parent / TIMINGS_FILE_NAME)
        self.assertEqual(saved, {"tests.test_a": 1.0, "tests.test_b": 2.0})

    def test_save_timings_drops_modules_that_no_longer_exist(self) -> None:
        """이전 기록과 이번 측정값 중 존재하지 않는 모듈은 저장하지 않고 존재하는 모듈은 남기는지 검증"""
        last_path = pathlib.Path(self._tmp.name, LOG_DIR_NAME, LOG_FILE_NAME)
        measured = _result(returncode=0, output='TIMINGS_BEGIN {"tests.test_b": 2.0, "tests.test_gone": 3.0} TIMINGS_END')
        save_timings(last_path, {"tests.test_a": 1.0, "tests.test_old": 5.0}, [measured], {"tests.test_a", "tests.test_b"})
        saved = load_timings(last_path.parent / TIMINGS_FILE_NAME)
        self.assertEqual(saved, {"tests.test_a": 1.0, "tests.test_b": 2.0})

    def test_no_timing_file_without_measurements(self) -> None:
        """측정값이 없는 실행은 기록 파일을 만들지 않는지 검증"""
        last_path = pathlib.Path(self._tmp.name, LOG_DIR_NAME, LOG_FILE_NAME)
        save_timings(last_path, {}, [_result(returncode=0, output="Ran 1 test\nOK")], set())
        self.assertFalse((last_path.parent / TIMINGS_FILE_NAME).exists())


class FormatTests(unittest.TestCase):
    def test_exit_code_shows_unsigned_decimal_and_hex(self) -> None:
        """-1과 0xFFFFFFFF가 같은 부호 없는 10진수와 16진수로 표시되는지 검증"""
        self.assertEqual(format_exit_code(-1), "4294967295 (0xFFFFFFFF)")
        self.assertEqual(format_exit_code(0xC0000409), "3221226505 (0xC0000409)")

    def test_fault_timeout_marker_is_reported_as_time_limit(self) -> None:
        """faulthandler 제한 시간 출력이 있으면 종료 코드 1이어도 제한 시간 초과로 보고하는지 검증"""
        text = describe_failure(_result(returncode=1, output="Timeout (0:05:00)!\n"))
        self.assertIn("제한 시간 초과", text)
        self.assertNotIn("바깥", text)

    def test_outer_timeout_is_reported_separately(self) -> None:
        """바깥 예비 장치로 끝난 경우 샤드 안쪽 스택이 없다는 사실을 따로 보고하는지 검증"""
        text = describe_failure(_result(returncode=1, timed_out=True))
        self.assertIn("바깥 예비 장치", text)

    def test_empty_output_is_stated_in_failure_block(self) -> None:
        """출력 없는 실패는 강제 종료 가능성 표기와 출력 없음 문구, 로그 위치를 함께 보여 주는지 검증"""
        text = format_failure(_result(returncode=-1, output="", modules=("tests.test_a",)), "log-path")
        self.assertIn("강제 종료되었을 수 있음", text)
        self.assertIn("출력 없음", text)
        self.assertIn("모듈: tests.test_a", text)
        self.assertIn("전체 로그: log-path", text)

    def test_failed_test_names_are_listed(self) -> None:
        """실패한 테스트 이름을 실패 블록에 모으는지 검증"""
        output = "FAIL: test_x (tests.test_a.A)\nERROR: test_y (tests.test_a.A)\nRan 2 tests\n"
        text = format_failure(_result(output=output), "log-path")
        self.assertIn("FAIL: test_x (tests.test_a.A)", text)
        self.assertIn("ERROR: test_y (tests.test_a.A)", text)


class ShardProcessTests(unittest.TestCase):
    """실제 샤드 프로세스로 faulthandler 제한 시간, 통과, 바깥 제한 시간 경로를 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        for name, body in (
            ("slow_probe.py", _SLOW_MODULE),
            ("fast_probe.py", _FAST_MODULE),
            ("print_probe.py", _PRINT_MODULE),
        ):
            with open(os.path.join(self._tmp.name, name), "w", encoding="utf-8") as f:
                f.write(body)

    def _shard_env(self) -> dict[str, str]:
        """부모 검사 실행이 넘긴 커버리지 대상 경로를 제거한 샤드 환경"""
        env = dict(os.environ)
        env.pop(COVERAGE_ENV, None)
        return env

    def test_fault_timeout_dumps_stack_inside_shard(self) -> None:
        """제한 시간을 넘긴 샤드가 안에서 스택을 남기고 종료하며, 바깥 제한 시간으로 끝나지 않는지 검증"""
        # - 샤드 타이머가 시작되기 전에 프로브의 디스크 읽기와 바이트코드 생성을 끝냄
        pathlib.Path(self._tmp.name, "sitecustomize.py").write_text("import slow_probe\n", encoding="utf-8")
        env = self._shard_env()
        python_path = env.get("PYTHONPATH")
        env["PYTHONPATH"] = os.pathsep.join((self._tmp.name, python_path)) if python_path else self._tmp.name
        spec = CommandSpec(
            label="shard 1/1",
            command=shard_command(sys.executable, ["slow_probe"], "-b", timeout_sec=1),
            timeout_sec=30,
            modules=("slow_probe",),
        )
        result = run_command(spec, self._tmp.name, env)
        self.assertTrue(result.fault_timeout)
        self.assertFalse(result.timed_out)
        self.assertEqual(result.returncode, 1)
        self.assertIn("slow_probe.py", result.output)
        # 바깥 30초의 절반으로 두어 프로세스 기동 지연으로는 닿지 않으면서 안쪽 1초 타이머 종료를 증명
        self.assertLess(result.elapsed_sec, 15.0)

    def test_passing_shard_reports_ran_line(self) -> None:
        """통과하는 샤드는 종료 코드 0과 Ran 줄을 내고 제한 시간 표시가 없는지 검증"""
        spec = CommandSpec(
            label="shard 1/1",
            command=shard_command(sys.executable, ["fast_probe"], "-b"),
            timeout_sec=30,
            modules=("fast_probe",),
        )
        result = run_command(spec, self._tmp.name, self._shard_env())
        self.assertEqual(result.returncode, 0)
        self.assertFalse(result.failed)
        self.assertFalse(result.fault_timeout)
        self.assertIn("Ran 1 test", result.output)

    def test_verbose_shard_keeps_output_of_passing_tests(self) -> None:
        """상세 출력은 버퍼를 끄므로 통과한 테스트의 표준 출력이 샤드 출력에 남는지 검증"""
        spec = CommandSpec(
            label="shard 1/1",
            command=shard_command(sys.executable, ["print_probe"], "-v"),
            timeout_sec=30,
            modules=("print_probe",),
        )
        result = run_command(spec, self._tmp.name, self._shard_env())
        self.assertEqual(result.returncode, 0)
        self.assertIn("PROBE_STDOUT_MARKER", result.output)

    def test_default_shard_drops_output_of_passing_tests(self) -> None:
        """기본 출력은 버퍼를 켜므로 통과한 테스트의 표준 출력이 샤드 출력에 남지 않는지 검증"""
        spec = CommandSpec(
            label="shard 1/1",
            command=shard_command(sys.executable, ["print_probe"], "-b"),
            timeout_sec=30,
            modules=("print_probe",),
        )
        result = run_command(spec, self._tmp.name, self._shard_env())
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("PROBE_STDOUT_MARKER", result.output)

    def test_passing_shard_reports_module_timings(self) -> None:
        """샤드가 모듈별 시간을 구분 마커 사이에 남겨 러너가 다음 배분에 쓸 수 있는지 검증"""
        spec = CommandSpec(
            label="shard 1/1",
            command=shard_command(sys.executable, ["fast_probe"], "-b"),
            timeout_sec=30,
            modules=("fast_probe",),
        )
        result = run_command(spec, self._tmp.name, self._shard_env())
        timings = parse_timings(result.output)
        self.assertEqual(list(timings), ["fast_probe"])
        self.assertGreaterEqual(timings["fast_probe"], 0.0)

    def test_outer_timeout_kills_process_and_is_marked(self) -> None:
        """바깥 예비 제한 시간을 넘기면 강제 종료하고 바깥 시간 초과로 표시하는지 검증"""
        spec = CommandSpec(
            label="shard 1/1",
            command=[sys.executable, "-c", "import time; time.sleep(30)"],
            timeout_sec=0.5,
        )
        result = run_command(spec, self._tmp.name, self._shard_env())
        self.assertTrue(result.timed_out)
        self.assertFalse(result.fault_timeout)
        # 자식 sleep 30초보다 작게 두어 바깥 제한이 끊었다는 증명을 유지하면서 프로세스 기동 지연을 흡수
        self.assertLess(result.elapsed_sec, 25.0)


class LogTests(unittest.TestCase):
    def test_render_log_records_exit_code_and_empty_output(self) -> None:
        """전체 로그에 종료 코드와 출력 바이트 수, 빈 출력이 남는지 검증"""
        text = render_log([_result(returncode=-1, output="", modules=("tests.test_a",))], 1.5)
        self.assertIn("exit: 4294967295 (0xFFFFFFFF)", text)
        self.assertIn("output bytes: 0", text)
        self.assertIn("modules: tests.test_a", text)

    def test_write_log_overwrites_previous_run(self) -> None:
        """실행마다 이전 로그를 덮어쓰는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp, "nested", "last.log")
            write_log(path, "first")
            write_log(path, "second")
            self.assertEqual(path.read_text(encoding="utf-8"), "second")

    def test_log_path_is_under_git_common_directory(self) -> None:
        """저장소 안에서 로그 경로가 Git 공용 디렉터리 아래에 잡히는지 검증"""
        path = resolve_log_path(str(_REPO_ROOT))
        assert path is not None
        self.assertTrue(path.is_absolute())
        self.assertEqual(path.parts[-2:], (LOG_DIR_NAME, LOG_FILE_NAME))
        self.assertIn(".git", path.parts)

    def test_log_path_is_none_outside_repository(self) -> None:
        """Git 저장소 밖에서는 로그 경로가 없는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(resolve_log_path(tmp))

    def test_failure_log_name_matches_retention_pattern(self) -> None:
        """실패 로그 이름이 시각 형식으로 만들어지고 보존 정리 패턴에 맞는지 검증"""
        name = failure_log_name(datetime(2026, 11, 19, 10, 15, 30, 123456))
        self.assertEqual(name, "failure-20261119-101530-123456.log")
        self.assertIsNotNone(FAILURE_LOG_RE.fullmatch(name))

    def test_prune_removes_only_old_failure_logs_of_matching_format(self) -> None:
        """보존 개수를 넘는 오래된 실패 로그만 지우고 last.log와 형식이 다른 파일은 남기는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = pathlib.Path(tmp)
            total = LOG_KEEP_COUNT + 2
            failure_names = [f"failure-20261119-1015{index:02d}-000000.log" for index in range(total)]
            for name in failure_names:
                (log_dir / name).write_text("fail", encoding="utf-8")
            others = [LOG_FILE_NAME, "failure-note.txt", "failure-20261119.log", "other.log"]
            for name in others:
                (log_dir / name).write_text("keep", encoding="utf-8")

            prune_failure_logs(log_dir)

            remaining = sorted(entry.name for entry in log_dir.iterdir())
            self.assertEqual(remaining, sorted([*others, *failure_names[-LOG_KEEP_COUNT:]]))

    def test_failure_log_is_saved_only_when_a_step_fails(self) -> None:
        """실패가 있을 때만 시각 이름의 실패 로그를 남기고, 통과한 실행은 last.log만 갱신하는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            last_path = pathlib.Path(tmp, LOG_DIR_NAME, LOG_FILE_NAME)
            passed = [_result(returncode=0, output="Ran 1 tests in 0.1s\nOK")]
            self.assertIsNone(save_run_logs(last_path, passed, 1.0, datetime(2026, 11, 19, 10, 0, 0)))
            self.assertTrue(last_path.exists())
            self.assertEqual(sorted(entry.name for entry in last_path.parent.iterdir()), [LOG_FILE_NAME])

            failed = [_result(returncode=1, output="FAIL: test_x", modules=("tests.test_a",))]
            failure_path = save_run_logs(last_path, failed, 2.0, datetime(2026, 11, 19, 10, 0, 1, 5))
            assert failure_path is not None
            self.assertIsNotNone(FAILURE_LOG_RE.fullmatch(failure_path.name))
            self.assertEqual(failure_path.read_text(encoding="utf-8"), last_path.read_text(encoding="utf-8"))
            self.assertIn("FAIL: test_x", last_path.read_text(encoding="utf-8"))

    def test_no_log_is_saved_outside_repository(self) -> None:
        """Git 저장소 밖에서는 실패가 있어도 실패 로그 경로를 만들지 않는지 검증"""
        failed = [_result(returncode=1, output="FAIL: test_x")]
        self.assertIsNone(save_run_logs(None, failed, 1.0, datetime(2026, 11, 19)))


def _ruff_exe() -> str:
    """테스트 실행 환경의 Ruff 실행 파일 경로"""
    return os.path.join(os.path.dirname(sys.executable), "ruff.exe" if os.name == "nt" else "ruff")


class RuffFixTests(unittest.TestCase):
    """임시 저장소에서 Ruff 안전 수정이 고친 파일만 보고하는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._root = self._tmp.name
        self._write("pyproject.toml", '[tool.ruff.lint]\nselect = ["I"]\n')

    def _write(self, name: str, text: str) -> None:
        path = pathlib.Path(self._root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def _read(self, name: str) -> str:
        return pathlib.Path(self._root, name).read_text(encoding="utf-8")

    def test_safe_fix_sorts_imports_and_reports_only_changed_file(self) -> None:
        """import 순서(I001)를 고치고, 고친 파일만 저장소 기준 슬래시 경로로 보고하는지 검증"""
        self._write("pkg/a.py", "import sys\nimport os\n\nprint(os, sys)\n")
        self._write("pkg/b.py", "import os\n\nprint(os)\n")
        changed, result = apply_ruff_fixes(self._root, _ruff_exe(), dict(os.environ))
        self.assertEqual(result.spec.label, RUFF_FIX_LABEL)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(changed, ["pkg/a.py"])
        self.assertTrue(self._read("pkg/a.py").startswith("import os\nimport sys\n"))

    def test_clean_tree_reports_no_change(self) -> None:
        """고칠 것이 없으면 고친 파일 목록이 비어 있는지 검증"""
        self._write("pkg/a.py", "import os\n\nprint(os)\n")
        changed, result = apply_ruff_fixes(self._root, _ruff_exe(), dict(os.environ))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(changed, [])


class CoverageProgressTests(unittest.TestCase):
    """생략 경로에서도 쓰는 진행률 한 줄이 스크립트가 없을 때 빈 문자열인지 검증"""

    def test_missing_script_or_interpreter_returns_empty_string(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(coverage_progress_line(tmp), "")


class MainFixOrderTests(unittest.TestCase):
    """자동 수정이 검사 단계보다 먼저 순차로 실행되고 출력 줄은 고친 경우에만 나오는지 검증"""

    def _run_main(self, changed: list[str], fix_returncode: int = 0) -> tuple[int, list[str], str]:
        events: list[str] = []
        fix_spec = CommandSpec(label=RUFF_FIX_LABEL, command=["ruff"])

        def fake_fix(root: str, ruff_exe: str, env: dict[str, str]) -> tuple[list[str], CommandResult]:
            events.append("fix")
            return changed, CommandResult(
                spec=fix_spec, returncode=fix_returncode, output="", elapsed_sec=0.0, timed_out=False
            )

        def fake_run(spec: CommandSpec, cwd: str, env: dict[str, str]) -> CommandResult:
            events.append(spec.label)
            return CommandResult(spec=spec, returncode=0, output="Ran 1 test\nOK", elapsed_sec=0.0, timed_out=False)

        out = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("scripts.check_runner.apply_ruff_fixes", fake_fix),
            patch("scripts.check_runner.run_command", fake_run),
            patch("scripts.check_runner.resolve_log_path", return_value=None),
            contextlib.redirect_stdout(out),
        ):
            code = main([tmp])
        return code, events, out.getvalue()

    def test_auto_fix_runs_before_all_checks(self) -> None:
        """자동 수정이 첫 번째로 실행되고 정적 검사 세 단계, 커버리지 합치기와 대응 검사가 뒤따르는지 검증"""
        code, events, _ = self._run_main(changed=[])
        self.assertEqual(code, 0)
        self.assertEqual(events[0], "fix")
        self.assertEqual(len(events), 6)
        self.assertTrue(all(label.startswith("[") for label in events[1:]))
        self.assertTrue(all(label.startswith("[5/5]") for label in events[-2:]))

    def test_coverage_check_runs_only_after_all_checks_pass(self) -> None:
        """정적 검사나 샤드가 실패하면 커버리지 합치기와 대응 검사를 실행하지 않는지 검증"""
        ran: list[str] = []

        def fake_run(spec: CommandSpec, cwd: str, env: dict[str, str]) -> CommandResult:
            ran.append(spec.label)
            failed = spec.label.startswith("[2/5]")
            return CommandResult(spec=spec, returncode=1 if failed else 0, output="", elapsed_sec=0.0, timed_out=False)

        specs = [CommandSpec("[1/5] a", ["a"]), CommandSpec("[2/5] b", ["b"])]
        followups = [CommandSpec("[5/5] c", ["c"])]
        with patch("scripts.check_runner.run_command", fake_run):
            results = run_all(".", specs, followups, {})
        self.assertEqual(sorted(ran), ["[1/5] a", "[2/5] b"])
        self.assertEqual(len(results), 2)

    def test_shard_wrapper_records_coverage_only_when_env_is_set(self) -> None:
        """샤드 래퍼가 환경 변수의 커버리지 데이터 경로를 받을 때만 기록을 켜는지 검증"""
        self.assertIn(f"os.environ.get('{COVERAGE_ENV}')", SHARD_WRAPPER)
        self.assertIn("if coverage_file:", SHARD_WRAPPER)

    def test_fixed_file_line_is_printed_only_when_changed(self) -> None:
        """고친 파일이 있을 때만 목록 줄을 출력하고 없으면 출력하지 않는지 검증"""
        _, _, fixed_out = self._run_main(changed=["src/a.py", "tests/b.py"])
        self.assertIn("Ruff 자동 수정: src/a.py, tests/b.py", fixed_out)
        _, _, clean_out = self._run_main(changed=[])
        self.assertNotIn("Ruff 자동 수정", clean_out)

    def test_fix_crash_stops_before_checks(self) -> None:
        """자동 수정이 종료 코드 1을 넘는 오류로 끝나면 검사를 시작하지 않고 실패하는지 검증"""
        code, events, out = self._run_main(changed=[], fix_returncode=2)
        self.assertEqual(code, 1)
        self.assertEqual(events, ["fix"])
        self.assertIn(f"FAILED: {RUFF_FIX_LABEL}", out)


class FlakyLedgerWiringTests(unittest.TestCase):
    """실패 로그를 장부로 넘기고 통과한 트리를 확정하는 연결"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log_dir = pathlib.Path(tmp.name)
        self.last = self.log_dir / LOG_FILE_NAME
        self.now = datetime(2026, 12, 6, 10, 0, 0)

    def _failed_result(self) -> CommandResult:
        return CommandResult(CommandSpec("shard", ["x"]), 1, "FAIL: test_a (pkg.Case)\n", 0.1, False)

    def test_failure_log_name_round_trips_to_its_time(self) -> None:
        """실패 로그 이름에서 실행 시각을 되돌리고 목록은 오래된 순인지 검증"""
        later = datetime(2026, 12, 6, 11, 0, 0, 5)
        for when in (later, self.now):
            (self.log_dir / failure_log_name(when)).write_text("", encoding="utf-8")
        self.assertEqual(failure_log_time(failure_log_name(later)), later)
        self.assertEqual([when for when, _ in list_failure_logs(self.log_dir)], [self.now, later])
        self.assertEqual(list_failure_logs(self.log_dir / "missing"), [])

    def test_failed_run_attaches_its_tree_to_the_newest_log(self) -> None:
        """이번 실행이 실패했으면 가장 최근 실패 로그의 실패에 트리를 붙이고, 옛 로그는 트리 없이 가져오는지 검증"""
        old = self.log_dir / failure_log_name(self.now)
        new = self.log_dir / failure_log_name(datetime(2026, 12, 6, 11, 0, 0))
        old.write_text("FAIL: test_old (pkg.Case)\n", encoding="utf-8")
        new.write_text("FAIL: test_a (pkg.Case)\n", encoding="utf-8")
        record_flaky_failures(self.last, "TREE", [self._failed_result()])
        events = read_events(self.log_dir / LEDGER_FILE_NAME)
        self.assertEqual({event["test"]: event["tree"] for event in events}, {"pkg.Case.test_old": None, "pkg.Case.test_a": "TREE"})
        self.assertTrue(all(event["kind"] == KIND_FAIL for event in events))

    def test_cancelled_shard_failures_stay_out_of_the_ledger(self) -> None:
        """취소된 샤드가 이미 찍은 실패 줄은 장부에 넣지 않고 실패한 샤드의 줄만 기록하는지 검증"""
        failed = self._failed_result()
        cancelled = CommandResult(
            CommandSpec("shard 2/2", ["y"], None, ("tests.test_b",)),
            1,
            "FAIL: test_late (pkg.Other)\n",
            0.1,
            False,
            cancelled=True,
        )
        results = [failed, cancelled]
        save_run_logs(self.last, results, 1.0, self.now)
        record_flaky_failures(self.last, "TREE", results)
        events = read_events(self.log_dir / LEDGER_FILE_NAME)
        self.assertEqual([event["test"] for event in events], ["pkg.Case.test_a"])

    def test_nothing_is_recorded_without_a_log_dir_or_failure_logs(self) -> None:
        """로그 경로가 없거나 실패 로그가 없으면 장부를 만들지 않는지 검증"""
        record_flaky_failures(None, "TREE", [self._failed_result()])
        record_flaky_failures(self.last, "TREE", [])
        self.assertFalse((self.log_dir / LEDGER_FILE_NAME).exists())

    def test_passing_the_same_tree_confirms_and_announces_once(self) -> None:
        """같은 트리의 이전 실패를 간헐 실패로 확정해 알리고, 두 번째에는 알리지 않는지 검증"""
        (self.log_dir / failure_log_name(self.now)).write_text("FAIL: test_a (pkg.Case)\n", encoding="utf-8")
        record_flaky_failures(self.last, "TREE", [self._failed_result()])
        message = confirm_flaky_tests(self.last, "TREE", self.now)
        self.assertIn("간헐 실패 확정", message)
        self.assertIn("pkg.Case.test_a", message)
        self.assertEqual(confirm_flaky_tests(self.last, "TREE", self.now), "")
        self.assertEqual(confirm_flaky_tests(None, "TREE", self.now), "")
        self.assertEqual(confirm_flaky_tests(self.last, None, self.now), "")


class AutoRetryTests(unittest.TestCase):
    """실패한 샤드를 한 번 재실행해 간헐 실패를 걸러 내고 장부에 확정 기록하는 동작"""

    def _run(
        self,
        *,
        shard_returncode: int = 1,
        shard_output: str = "FAIL: test_x (tests.test_a.A)\nRan 1 test\nFAILED (failures=1)\n",
        shard_modules: tuple[str, ...] = ("tests.test_a",),
        retry_returncode: int = 0,
        retry_output: str = "Ran 1 test\nOK\n",
        extra_args: tuple[str, ...] = (),
    ) -> tuple[int, str, list[list[str]], list[str]]:
        """정적 검사는 통과하고 샤드 하나가 실패하는 실행을 흉내 냄. (종료 코드, 출력, 재실행 대상들, 따라온 명령 라벨)"""
        step_specs = [
            CommandSpec("[1/5] a", ["a"]),
            CommandSpec("[2/5] b", ["b"]),
            CommandSpec("[3/5] c", ["c"]),
        ]
        shard_specs = [CommandSpec("shard 1/1", ["cmd"], None, shard_modules)]
        shard_result = CommandResult(shard_specs[0], shard_returncode, shard_output, 0.1, False)
        retry_calls: list[list[str]] = []
        ran: list[str] = []

        def fake_retry(root: str, targets: Sequence[str], unit_flag: str, env: dict[str, str]) -> CommandResult:
            retry_calls.append(list(targets))
            spec = CommandSpec(RETRY_LABEL, ["retry"])
            return CommandResult(spec, retry_returncode, retry_output, 0.0, False)

        def fake_run(spec: CommandSpec, cwd: str, env: dict[str, str]) -> CommandResult:
            ran.append(spec.label)
            return CommandResult(spec, 0, "Ran 1 test\nOK\n", 0.0, False)

        def fake_run_all(
            root: str,
            specs: Sequence[CommandSpec],
            followups: Sequence[CommandSpec],
            env: dict[str, str],
            *,
            fail_fast: bool = False,
        ) -> list[CommandResult]:
            return [CommandResult(spec, 0, "", 0.0, False) for spec in step_specs] + [shard_result]

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log_dir = pathlib.Path(tmp.name)
        last = self.log_dir / LOG_FILE_NAME
        fingerprint = Fingerprint(tree="T" * 40, env="E" * 40)
        out = io.StringIO()
        with (
            patch("scripts.check_runner.apply_ruff_fixes", return_value=([], CommandResult(step_specs[0], 0, "", 0.0, False))),
            patch("scripts.check_runner.build_specs", return_value=(step_specs, shard_specs)),
            patch("scripts.check_runner.run_all", fake_run_all),
            patch("scripts.check_runner.run_retry", fake_retry),
            patch("scripts.check_runner.run_command", fake_run),
            patch("scripts.check_runner.current_fingerprint", return_value=fingerprint),
            patch("scripts.check_runner.resolve_log_path", return_value=last),
            contextlib.redirect_stdout(out),
        ):
            code = main([tmp.name, *extra_args])
        return code, out.getvalue(), retry_calls, ran

    def test_passing_retry_turns_failure_into_pass_with_warning_and_ledger(self) -> None:
        """실패한 샤드의 id가 재실행에 통과하면 종료 코드 0, 경고 블록, 확정 사건이 남는지 검증"""
        code, out, retry_calls, ran = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(retry_calls, [["tests.test_a.A.test_x"]])
        self.assertIn(RETRY_WARNING_HEADER, out)
        self.assertIn("tests.test_a.A.test_x", out)
        self.assertIn("\nOK", out)
        events = read_events(self.log_dir / LEDGER_FILE_NAME)
        confirmed = [event for event in events if event["kind"] == KIND_CONFIRMED]
        self.assertEqual([event["test"] for event in confirmed], ["tests.test_a.A.test_x"])
        self.assertEqual(confirmed[0]["source"], "auto-retry")
        self.assertEqual(confirmed[0]["tree"], "T" * 40)
        # - 재실행이 통과하면 커버리지 합치기와 대응 검사를 지금 실행
        self.assertTrue(any(label.startswith("[5/5]") for label in ran))

    def test_still_failing_id_keeps_failure_and_shows_retry_result(self) -> None:
        """재실행에도 같은 id가 실패하면 종료 코드 1로 실패하고 재실행 결과를 보여 주는지 검증"""
        code, out, retry_calls, ran = self._run(
            retry_returncode=1,
            retry_output="FAIL: test_x (tests.test_a.A)\nRan 1 test\nFAILED (failures=1)\n",
        )
        self.assertEqual(code, 1)
        self.assertEqual(retry_calls, [["tests.test_a.A.test_x"]])
        self.assertIn(RETRY_LABEL, out)
        self.assertNotIn(RETRY_WARNING_HEADER, out)
        self.assertFalse(any(label.startswith("[5/5]") for label in ran))
        self.assertEqual([e["kind"] for e in read_events(self.log_dir / LEDGER_FILE_NAME)], [KIND_FAIL])

    def test_shard_without_ids_is_retried_by_module_list(self) -> None:
        """출력에서 실패 id를 못 뽑은 샤드(프로세스 중단)는 모듈 목록으로 재실행하는지 검증"""
        code, _out, retry_calls, _ran = self._run(
            shard_returncode=0xC0000409,
            shard_output="",
            shard_modules=("tests.core.test_a", "tests.core.test_b"),
        )
        self.assertEqual(code, 0)
        self.assertEqual(retry_calls, [["tests.core.test_a", "tests.core.test_b"]])

    def test_no_retry_keeps_previous_failure_behavior(self) -> None:
        """`--no-retry`는 재실행을 하지 않고 기존처럼 실패로 끝나는지 검증"""
        code, out, retry_calls, _ran = self._run(extra_args=("--no-retry",))
        self.assertEqual(code, 1)
        self.assertEqual(retry_calls, [])
        self.assertIn("FAILED: shard 1/1", out)

    def test_passing_run_never_calls_retry(self) -> None:
        """샤드가 모두 통과하면 재실행 함수를 아예 부르지 않는지 검증"""
        code, out, retry_calls, _ran = self._run(shard_returncode=0, shard_output="Ran 1 test\nOK\n")
        self.assertEqual(code, 0)
        self.assertEqual(retry_calls, [])
        self.assertNotIn(RETRY_WARNING_HEADER, out)

    def test_skipped_test_blocks_verified_record_even_after_retry(self) -> None:
        """재실행으로 실패를 풀어도 원래 샤드에 스킵이 있으면 검증 기록을 남기지 않는지 검증"""
        code, _out, _retry, _ran = self._run(shard_output="FAIL: test_x (tests.test_a.A)\nskipped=1\n")
        self.assertEqual(code, 0)
        self.assertFalse((self.log_dir / "verified").exists())

    def test_shard_with_unparsed_failure_retries_modules_and_writes_no_confirmed_event(self) -> None:
        """요약보다 id가 적은 샤드는 모듈 전체로 재실행하고 경고에 모듈을 보이며, 모듈 이름은 확정 사건으로 남기지 않는지 검증"""
        code, out, retry_calls, ran = self._run(
            shard_output=(
                "FAIL: test_x (tests.test_a.A)\n"
                "ERROR: setUpClass (tests.test_a.B)\n"
                "Ran 2 tests\nFAILED (failures=1, errors=1)\n"
            ),
            shard_modules=("tests.test_a", "tests.test_b"),
        )
        self.assertEqual(code, 0)
        self.assertEqual(retry_calls, [["tests.test_a", "tests.test_b"]])
        self.assertIn(RETRY_WARNING_HEADER_MODULES, out)
        self.assertIn("tests.test_a", out)
        self.assertTrue(any(label.startswith("[5/5]") for label in ran))
        confirmed = [
            event["test"]
            for event in read_events(self.log_dir / LEDGER_FILE_NAME)
            if event["kind"] == KIND_CONFIRMED
        ]
        self.assertNotIn("tests.test_a", confirmed)
        self.assertNotIn("tests.test_b", confirmed)


class RetryTargetTests(unittest.TestCase):
    """재실행 대상 뽑기와 검증 기록 가능 여부 계산"""

    def test_ids_are_preferred_and_crashing_shards_fall_back_to_modules(self) -> None:
        """실패 id를 모두 뽑은 샤드는 id로, 죽은 샤드는 모듈로 재실행 대상을 만들고 중복을 합치는지 검증"""
        failed = [
            _result(output="FAIL: test_x (tests.test_a.A)\nRan 1 test\nFAILED (failures=1)\n", modules=("tests.test_a",)),
            _result(returncode=0xC0000409, output="", modules=("tests.test_b", "tests.test_c")),
            _result(output="ERROR: test_y (tests.test_d.B)\nRan 1 test\nFAILED (errors=1)\n", modules=("tests.test_d",)),
        ]
        ids, modules = retry_targets(failed)
        self.assertEqual(ids, ["tests.test_a.A.test_x", "tests.test_d.B.test_y"])
        self.assertEqual(modules, ["tests.test_b", "tests.test_c"])

    def test_shard_with_more_failures_than_parsed_ids_retries_whole_module_list(self) -> None:
        """요약이 실패 2개를 보고하는데 id를 하나만 뽑으면 그 샤드는 모듈 전체로 재실행하는지 검증"""
        failed = [
            _result(
                output=(
                    "FAIL: test_x (tests.test_a.A)\n"
                    "ERROR: tests.test_a (unittest.loader._FailedTest)\n"
                    "Ran 2 tests\nFAILED (failures=1, errors=1)\n"
                ),
                modules=("tests.test_a", "tests.backup"),
            )
        ]
        ids, modules = retry_targets(failed)
        self.assertEqual(ids, [])
        self.assertEqual(modules, ["tests.test_a", "tests.backup"])

    def test_shard_without_summary_line_retries_whole_module_list(self) -> None:
        """출력이 잘려 요약 줄이 없는 샤드는 id가 있어도 모듈 전체로 재실행하는지 검증"""
        for timed_out in (False, True):
            failed = [
                _result(
                    output="FAIL: test_x (tests.test_a.A)\n",
                    modules=("tests.test_a", "tests.test_b"),
                    timed_out=timed_out,
                )
            ]
            ids, modules = retry_targets(failed)
            self.assertEqual(ids, [])
            self.assertEqual(modules, ["tests.test_a", "tests.test_b"])

    def test_subtest_duplicate_ids_still_retry_by_id(self) -> None:
        """subTest가 같은 id를 여러 번 보고해도 요약과 id가 맞으면 id로 재실행하는지 검증"""
        failed = [
            _result(
                output=(
                    "FAIL: test_x (tests.test_a.A) (i=1)\n"
                    "FAIL: test_x (tests.test_a.A) (i=2)\n"
                    "Ran 1 test\nFAILED (failures=2)\n"
                ),
                modules=("tests.test_a",),
            )
        ]
        ids, modules = retry_targets(failed)
        self.assertEqual(ids, ["tests.test_a.A.test_x"])
        self.assertEqual(modules, [])

    def test_verified_record_needs_retry_pass_and_no_skips(self) -> None:
        """재실행이 통과하고 어디에도 스킵이 없을 때만 검증 기록을 남기는지 검증"""
        passed = [_result(returncode=0, output="Ran 1 test\nOK\n")]
        skipped = [_result(returncode=1, output="skipped=1\n")]
        self.assertTrue(can_record_retried(passed, _result(returncode=0, output="OK\n")))
        self.assertFalse(can_record_retried(passed, _result(returncode=1, output="FAILED\n")))
        self.assertFalse(can_record_retried(skipped, _result(returncode=0, output="OK\n")))
        self.assertFalse(can_record_retried(passed, _result(returncode=0, output="skipped=1\n")))

    def test_run_retry_builds_one_shard_command_from_targets(self) -> None:
        """재실행이 대상을 하나의 샤드 래퍼 명령으로 묶고 결과를 그대로 돌려주는지 검증"""
        captured: list[CommandSpec] = []
        sentinel = _result(returncode=0, output="OK\n")

        def fake_run(spec: CommandSpec, cwd: str, env: dict[str, str]) -> CommandResult:
            captured.append(spec)
            return sentinel

        with patch("scripts.check_runner.run_command", fake_run):
            result = run_retry("R", ["tests.test_a.A.test_x", "tests.test_b"], "-b", {})
        self.assertIs(result, sentinel)
        self.assertEqual(captured[0].label, RETRY_LABEL)
        self.assertIn(SHARD_WRAPPER, captured[0].command)
        self.assertEqual(captured[0].command[-3:], ["-b", "tests.test_a.A.test_x", "tests.test_b"])


class BuildEnvTests(unittest.TestCase):
    """샤드 환경 변수 구성"""

    def test_real_ffmpeg_tests_default_on_but_user_value_wins(self) -> None:
        """실제 FFmpeg 테스트를 기본으로 켜되 사용자가 정한 값은 덮어쓰지 않고, UTF-8 모드는 항상 켜는지 검증"""
        self.assertEqual(build_env({})[REAL_FFMPEG_ENV], "1")
        self.assertEqual(build_env({REAL_FFMPEG_ENV: "0"})[REAL_FFMPEG_ENV], "0")
        self.assertEqual(build_env({"PYTHONUTF8": "0"})["PYTHONUTF8"], "1")

    def test_env_name_matches_the_test_gate(self) -> None:
        """실행기가 켜는 변수 이름이 테스트가 확인하는 이름과 같은지 검증"""
        from tests.tools.test_measure_policy import REAL_FFMPEG_ENV as GATE

        self.assertEqual(REAL_FFMPEG_ENV, GATE)

    def test_quick_mode_forces_real_ffmpeg_tests_off(self) -> None:
        """빠른 검사는 사용자가 켠 값도 덮어써 실제 FFmpeg 테스트를 끄는지 검증"""
        self.assertEqual(build_env({}, quick=True)[REAL_FFMPEG_ENV], "0")
        self.assertEqual(build_env({REAL_FFMPEG_ENV: "1"}, quick=True)[REAL_FFMPEG_ENV], "0")


class PyrightThreadsTests(unittest.TestCase):
    """BasedPyright 스레드 수가 검사 실행기와 커밋 훅에서 같은 값인지 검증"""

    def test_check_runner_passes_the_thread_count_to_basedpyright(self) -> None:
        """정적 검사 두 번째 단계 명령에 `--threads`와 설정한 수가 들어감"""
        with (
            patch("scripts.check_runner.discover_test_modules", return_value=[]),
            patch("scripts.check_runner.plan_shards", return_value=[]),
        ):
            steps, _shards = build_specs(str(_REPO_ROOT), "-b", {})
        command = steps[1].command
        self.assertEqual(command[1:], ["--threads", str(PYRIGHT_THREADS)])

    def test_pre_commit_hook_uses_the_same_thread_count(self) -> None:
        """커밋 훅의 BasedPyright 호출이 실행기와 같은 스레드 수를 씀"""
        hook = (_REPO_ROOT / "scripts" / "hooks" / "pre-commit").read_text(encoding="utf-8")
        self.assertIn(f'"$PYRIGHT" --threads {PYRIGHT_THREADS} ', hook)


class BacklogReminderTests(unittest.TestCase):
    """실행 끝 정리 안내 줄이 임계값에서만 나오는지 검증"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log_dir = pathlib.Path(tmp.name)
        self.last = self.log_dir / LOG_FILE_NAME

    def _write_open_confirmed(self, count: int) -> None:
        """열린 확정 테스트 `count`개를 담은 장부를 씀"""
        events: list[dict[str, str | None]] = []
        for index in range(count):
            test = f"tests.test_mod.Case.test_{index}"
            events.append({"kind": KIND_FAIL, "time": "2026-12-06 09:00:00", "test": test, "tree": "T"})
            events.append({"kind": KIND_CONFIRMED, "time": "2026-12-06 09:01:00", "test": test, "tree": "T", "source": "auto-retry"})
        self.log_dir.mkdir(parents=True, exist_ok=True)
        (self.log_dir / LEDGER_FILE_NAME).write_text(
            "\n".join(json.dumps(event, ensure_ascii=False) for event in events) + "\n", encoding="utf-8"
        )

    def test_reminder_is_silent_below_threshold_and_appears_at_threshold(self) -> None:
        """임계값 미만은 빈 문자열이고 임계값 이상은 테스트 수와 루틴 안내를 담은 한 줄을 내는지 검증"""
        self._write_open_confirmed(OPEN_BACKLOG_REMINDER_THRESHOLD - 1)
        self.assertEqual(open_backlog_count(self.last), OPEN_BACKLOG_REMINDER_THRESHOLD - 1)
        self.assertEqual(flaky_backlog_reminder(self.last), "")
        self._write_open_confirmed(OPEN_BACKLOG_REMINDER_THRESHOLD)
        self.assertIn(f"열린 확정 {OPEN_BACKLOG_REMINDER_THRESHOLD}개", flaky_backlog_reminder(self.last))
        self.assertIn("flaky-sweep", flaky_backlog_reminder(self.last))

    def test_no_ledger_or_log_path_is_silent(self) -> None:
        """장부가 없거나 로그 경로가 없으면 0개로 보고 아무것도 출력하지 않는지 검증"""
        self.assertEqual(open_backlog_count(None), 0)
        self.assertEqual(open_backlog_count(self.last), 0)
        self.assertEqual(flaky_backlog_reminder(None), "")
        self.assertEqual(flaky_backlog_reminder(self.last), "")

    def test_main_prints_reminder_without_changing_the_exit_code(self) -> None:
        """검사 실행 끝에 안내 한 줄을 덧붙이고, 원래 종료 코드는 그대로인지 검증"""
        self._write_open_confirmed(OPEN_BACKLOG_REMINDER_THRESHOLD)
        out = io.StringIO()
        with (
            patch("scripts.check_runner._run_checks", return_value=0),
            patch("scripts.check_runner.resolve_log_path", return_value=self.last),
            contextlib.redirect_stdout(out),
        ):
            code = main(["root"])
        self.assertEqual(code, 0)
        self.assertIn(f"열린 확정 {OPEN_BACKLOG_REMINDER_THRESHOLD}개", out.getvalue())


_SLEEP_TEN_SEC = "import time; time.sleep(10)"
_FAIL_FAST_FAILING_MODULE = (
    "print('FAIL: test_x (tests.test_fast.A)')\n"
    "print('Ran 1 test')\n"
    "print('FAILED (failures=1)')\n"
    "raise SystemExit(1)\n"
)


class PreGateTests(unittest.TestCase):
    """Ruff 린트와 위생 검사 선행 게이트가 실패하면 BasedPyright와 테스트 샤드를 시작하지 않는지 검증"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log_dir = pathlib.Path(tmp.name)
        self.last = self.log_dir / LOG_FILE_NAME
        self.step_specs = [
            CommandSpec("[1/5] ruff", ["ruff"]),
            CommandSpec("[2/5] pyright", ["pyright"]),
            CommandSpec("[3/5] hygiene", ["hygiene"]),
        ]
        self.shard_specs = [
            CommandSpec("shard 1/2", ["s1"], 30, ("tests.test_a",)),
            CommandSpec("shard 2/2", ["s2"], 30, ("tests.test_b",)),
        ]

    def _run(self, failing_label: str) -> tuple[int, list[str], str]:
        """게이트 단계 하나만 실패하는 실행을 흉내 냄. (종료 코드, 실제 실행한 라벨, 출력)"""
        ran: list[str] = []

        def fake_run(spec: CommandSpec, cwd: str, env: dict[str, str]) -> CommandResult:
            ran.append(spec.label)
            returncode = 1 if spec.label == failing_label else 0
            output = "FAIL: test_x (tests.test_a.A)\nRan 1 test\nFAILED (failures=1)\n" if returncode else ""
            return CommandResult(spec, returncode, output, 0.1, False)

        fix = CommandResult(CommandSpec(RUFF_FIX_LABEL, ["ruff"]), 0, "", 0.0, False)
        out = io.StringIO()
        with (
            patch("scripts.check_runner.apply_ruff_fixes", return_value=([], fix)),
            patch("scripts.check_runner.build_specs", return_value=(self.step_specs, self.shard_specs)),
            patch("scripts.check_runner.run_command", fake_run),
            patch("scripts.check_runner.resolve_log_path", return_value=self.last),
            contextlib.redirect_stdout(out),
        ):
            code = main([str(self.log_dir)])
        return code, ran, out.getvalue()

    def test_ruff_gate_failure_skips_pyright_and_every_shard(self) -> None:
        """[1/5] Ruff가 실패하면 [2/5]와 모든 샤드를 시작하지 않고 실패 로그만 남기는지 검증"""
        code, ran, out = self._run("[1/5] ruff")
        self.assertEqual(code, 1)
        self.assertEqual(sorted(ran), ["[1/5] ruff", "[3/5] hygiene"])
        self.assertIn("FAILED: [1/5] ruff", out)
        self.assertTrue(list_failure_logs(self.log_dir))
        self.assertFalse((self.log_dir / "verified").exists())

    def test_hygiene_gate_failure_skips_pyright_and_every_shard(self) -> None:
        """[3/5] 위생 검사가 실패해도 [2/5]와 모든 샤드를 시작하지 않는지 검증"""
        code, ran, out = self._run("[3/5] hygiene")
        self.assertEqual(code, 1)
        self.assertEqual(sorted(ran), ["[1/5] ruff", "[3/5] hygiene"])
        self.assertIn("FAILED: [3/5] hygiene", out)
        self.assertTrue(list_failure_logs(self.log_dir))
        self.assertFalse((self.log_dir / "verified").exists())


class FailFastTests(unittest.TestCase):
    """`--fail-fast`가 첫 실패에서 형제 프로세스를 취소하고 남은 작업을 시작하지 않는지 검증"""

    def test_slow_sibling_is_cancelled_instead_of_failed(self) -> None:
        """느린 형제 프로세스가 취소 표시로 끝나고, 느린 프로세스의 수면 시간을 기다리지 않는지 검증"""
        specs = [
            CommandSpec("shard 1/2", [sys.executable, "-c", _SLEEP_TEN_SEC], 60, ("tests.test_slow",)),
            CommandSpec("shard 2/2", [sys.executable, "-c", "raise SystemExit(1)"], 60, ("tests.test_fast",)),
        ]
        started = time.monotonic()
        results = run_all(".", specs, [], dict(os.environ), fail_fast=True)
        elapsed = time.monotonic() - started
        by_label = {res.spec.label: res for res in results}
        self.assertTrue(by_label["shard 2/2"].failed)
        self.assertTrue(by_label["shard 1/2"].cancelled)
        self.assertFalse(by_label["shard 1/2"].failed)
        self.assertLess(elapsed, 8.0)

    def test_fail_fast_run_stops_early_without_cancelled_failures_or_record(self) -> None:
        """실패한 샤드 뒤 느린 샤드를 취소하고, 취소된 샤드는 장부와 검증 기록에 남기지 않는지 검증"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log_dir = pathlib.Path(tmp.name)
        last = log_dir / LOG_FILE_NAME
        shard_specs = [
            CommandSpec("shard 1/2", [sys.executable, "-c", _SLEEP_TEN_SEC], 60, ("tests.test_slow",)),
            CommandSpec("shard 2/2", [sys.executable, "-c", _FAIL_FAST_FAILING_MODULE], 60, ("tests.test_fast",)),
        ]
        fix = CommandResult(CommandSpec(RUFF_FIX_LABEL, ["ruff"]), 0, "", 0.0, False)
        out = io.StringIO()
        started = time.monotonic()
        with (
            patch("scripts.check_runner.apply_ruff_fixes", return_value=([], fix)),
            patch("scripts.check_runner.build_specs", return_value=([], shard_specs)),
            patch("scripts.check_runner.resolve_log_path", return_value=last),
            patch(
                "scripts.check_runner.current_fingerprint",
                return_value=Fingerprint(tree="T" * 40, env="E" * 40),
            ),
            contextlib.redirect_stdout(out),
        ):
            code = main([tmp.name, "--fail-fast"])
        elapsed = time.monotonic() - started
        printed = out.getvalue()
        self.assertEqual(code, 1)
        self.assertLess(elapsed, 8.0)
        self.assertIn("FAILED: shard 2/2", printed)
        self.assertIn(FAIL_FAST_CANCELLED_NOTICE, printed)
        self.assertIn("shard 1/2", printed)
        self.assertEqual(
            [event["test"] for event in read_events(log_dir / LEDGER_FILE_NAME)],
            ["tests.test_fast.A.test_x"],
        )
        self.assertFalse((log_dir / "verified").exists())


_RERUN_LOG = (
    "total time: 20.00s\n\n"
    "== [1/5] Running Ruff static linter...\n"
    "command: ruff check\n"
    "exit: 1 (0x00000001)\n"
    "flags: timed_out=False, cancelled=False, fault_timeout=False\n"
    "elapsed: 0.20s, output bytes: 10\n"
    "--- output ---\n"
    "would reformat: src/a.py\n"
    "\n"
    "== shard 1/10\n"
    "command: <shard wrapper> probe\n"
    "exit: 1 (0x00000001)\n"
    "flags: timed_out=False, cancelled=False, fault_timeout=False\n"
    "elapsed: 10.00s, output bytes: 10\n"
    "modules: tests.test_a\n"
    "--- output ---\n"
    "FAIL: test_x (tests.test_a.A)\nRan 1 test\nFAILED (failures=1)\n"
    "\n"
    f"{LOG_END_MARKER}\n"
)

_COVERAGE_FAIL_LABEL = "[5/5] Checking function execution..."


class RerunFailedModeTests(unittest.TestCase):
    """`--rerun-failed`가 실패한 대상만 다시 실행하고 검증 기록, 장부, 실패 로그를 남기지 않는지 검증"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.log_dir = pathlib.Path(tmp.name)
        self.last = self.log_dir / LOG_FILE_NAME
        self.last.write_text(_RERUN_LOG, encoding="utf-8")

    def _run(self, returncode: int = 0) -> tuple[int, str, list[CommandSpec]]:
        """실패한 Ruff 단계와 샤드 하나가 담긴 직전 로그로 재확인을 실행. (종료 코드, 출력, 실행한 명령)"""
        ran: list[CommandSpec] = []

        def fake_run(spec: CommandSpec, cwd: str, env: dict[str, str]) -> CommandResult:
            ran.append(spec)
            output = "Ran 1 test\nOK\n" if returncode == 0 else "FAIL: test_x (tests.test_a.A)\nFAILED (failures=1)\n"
            return CommandResult(spec, returncode, output, 0.1, False)

        out = io.StringIO()
        with (
            patch("scripts.check_runner.run_command", fake_run),
            patch("scripts.check_runner.resolve_log_path", return_value=self.last),
            patch("scripts.check_runner.apply_ruff_fixes") as apply_fixes,
            patch("scripts.check_runner.save_verified") as save_verified,
            contextlib.redirect_stdout(out),
        ):
            code = main([self.root, "--rerun-failed"])
        self.assertFalse(apply_fixes.called)
        self.assertFalse(save_verified.called)
        return code, out.getvalue(), ran

    def test_only_failed_targets_run_and_nothing_is_recorded(self) -> None:
        """실패한 Ruff 단계와 테스트 id만 실행하고 검증 기록, 장부, 실패 로그를 남기지 않는지 검증"""
        code, out, ran = self._run()
        self.assertEqual(code, 0)
        self.assertEqual([spec.label for spec in ran], ["[1/5] Running Ruff static linter...", RERUN_TEST_LABEL])
        self.assertIn("tests.test_a.A.test_x", ran[1].command)
        self.assertIn(RERUN_TEST_LABEL, out)
        self.assertEqual(sorted(entry.name for entry in self.log_dir.iterdir()), [LOG_FILE_NAME])
        self.assertFalse((self.log_dir / "verified").exists())
        self.assertFalse((self.log_dir / LEDGER_FILE_NAME).exists())
        self.assertEqual(list_failure_logs(self.log_dir), [])

    def test_still_failing_target_exits_nonzero_without_failure_log(self) -> None:
        """재확인에서도 실패하면 종료 코드 1로 끝나고 실패 로그를 새로 쓰지 않는지 검증"""
        code, out, ran = self._run(returncode=1)
        self.assertEqual(code, 1)
        self.assertEqual(len(ran), 2)
        self.assertIn("FAILED", out)
        self.assertFalse((self.log_dir / "verified").exists())
        self.assertEqual(list_failure_logs(self.log_dir), [])

    def test_missing_log_stops_before_running_anything(self) -> None:
        """직전 로그가 없으면 추측하지 않고 실패로 끝나며 어떤 명령도 실행하지 않는지 검증"""
        out = io.StringIO()
        with (
            patch("scripts.check_runner.run_command") as run_command_mock,
            patch("scripts.check_runner.resolve_log_path", return_value=self.log_dir / "missing.log"),
            patch("scripts.check_runner.apply_ruff_fixes") as apply_fixes,
            contextlib.redirect_stdout(out),
        ):
            code = main([self.root, "--rerun-failed"])
        self.assertEqual(code, 1)
        self.assertFalse(run_command_mock.called)
        self.assertFalse(apply_fixes.called)
        self.assertIn("재확인 중단", out.getvalue())


    def test_unselectable_failed_section_stops_with_unresolved_target(self) -> None:
        """재확인 모드가 실행할 수 없는 `[5/5]` 실패는 버리지 않고 종료 코드 1로 끝나는지 검증"""
        self.last.write_text(
            "total time: 20.00s\n\n"
            f"== {_COVERAGE_FAIL_LABEL}\n"
            "command: python scripts/verify_test_coverage.py\n"
            "exit: 1 (0x00000001)\n"
            "flags: timed_out=False, cancelled=False, fault_timeout=False\n"
            "elapsed: 0.30s, output bytes: 10\n"
            "--- output ---\n"
            "미실행 함수 1개\n"
            "\n"
            f"{LOG_END_MARKER}\n",
            encoding="utf-8",
        )
        code, out, ran = self._run()
        self.assertEqual(code, 1)
        self.assertEqual(ran, [])
        self.assertIn(f"대상을 정하지 못함: {_COVERAGE_FAIL_LABEL}", out)
        self.assertIn("check.ps1", out)

    def test_truncated_log_stops_before_running_anything(self) -> None:
        """끝 표식이 없는 잘린 로그는 조용히 통과하지 않고 재확인을 중단하는지 검증"""
        self.last.write_text(_RERUN_LOG.replace(f"{LOG_END_MARKER}\n", ""), encoding="utf-8")
        code, out, ran = self._run()
        self.assertEqual(code, 1)
        self.assertEqual(ran, [])
        self.assertIn("재확인 중단", out)
        self.assertIn("끝까지 쓰이지 않아", out)


class QuickModeTests(unittest.TestCase):
    """`--quick`이 변경 대응 검사만 실행하고 검증 기록, 간헐 실패 장부, 실제 FFmpeg 테스트를 쓰지 않는지 검증"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.log_dir = pathlib.Path(tmp.name)
        self.last = self.log_dir / LOG_FILE_NAME
        for rel in ("scripts/check_runner.py", "tests/tools/test_check_runner.py"):
            path = self.log_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")

    def _run(
        self,
        returncode: int = 0,
        changed: Sequence[str] | None = None,
    ) -> tuple[int, str, list[CommandSpec], list[dict[str, str]]]:
        """변경 파일 목록을 흉내 낸 빠른 검사를 실행. (종료 코드, 출력, 실행한 명령, 넘긴 환경)"""
        ran: list[CommandSpec] = []
        envs: list[dict[str, str]] = []

        def fake_run(spec: CommandSpec, cwd: str, env: dict[str, str]) -> CommandResult:
            ran.append(spec)
            envs.append(dict(env))
            output = "Ran 1 test\nOK\n" if returncode == 0 else "FAIL: test_x (tests.test_a.A)\nFAILED (failures=1)\n"
            return CommandResult(spec, returncode, output, 0.1, False)

        paths = list(changed) if changed is not None else ["scripts/check_runner.py"]
        out = io.StringIO()
        with (
            patch("scripts.check_quick.changed_paths", return_value=paths),
            patch("scripts.check_runner.run_command", fake_run),
            patch("scripts.check_runner.resolve_log_path", return_value=self.last),
            patch("scripts.check_runner.apply_ruff_fixes") as apply_fixes,
            patch("scripts.check_runner.save_verified") as save_verified,
            patch("scripts.check_runner.record_flaky_failures") as record_failures,
            patch.dict(os.environ, {REAL_FFMPEG_ENV: "1"}),
            contextlib.redirect_stdout(out),
        ):
            code = main([self.root, "--quick"])
        self.assertFalse(apply_fixes.called)
        self.assertFalse(save_verified.called)
        self.assertFalse(record_failures.called)
        return code, out.getvalue(), ran, envs

    def test_quick_run_checks_changed_files_only_and_records_nothing(self) -> None:
        """Ruff, 변경 파일 BasedPyright, 위생 검사, 타깃 테스트만 실행하고 기록을 남기지 않는지 검증"""
        code, out, ran, _envs = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(
            [spec.label for spec in ran],
            [
                "[1/5] Running Ruff static linter...",
                "[2/5] Running BasedPyright strict type checker...",
                "[3/5] Running repository hygiene and local-leak check...",
                QUICK_TEST_LABEL,
            ],
        )
        self.assertIn("scripts/check_runner.py", ran[1].command)
        # - 정적 단계 명령은 전체 검사와 같고, BasedPyright만 변경 파일 인자가 더해짐
        full = {spec.label: spec for spec in static_step_specs(self.root)}
        self.assertEqual(ran[0], full[ran[0].label])
        self.assertEqual(ran[2], full[ran[2].label])
        self.assertEqual(ran[1].command, [*full[ran[1].label].command, "scripts/check_runner.py"])
        self.assertEqual(ran[-1].modules, ("tests.tools.test_check_runner",))
        self.assertIn("빠른 검사", out)
        self.assertIn("\nOK", out)
        self.assertFalse((self.log_dir / "verified").exists())
        self.assertFalse((self.log_dir / LEDGER_FILE_NAME).exists())
        self.assertEqual(list_failure_logs(self.log_dir), [])

    def test_quick_run_never_enables_real_ffmpeg_tests(self) -> None:
        """사용자가 실제 FFmpeg 테스트를 켜 두어도 빠른 검사 환경에서는 끄는지 검증"""
        _code, _out, ran, envs = self._run()
        self.assertTrue(ran)
        self.assertEqual({env[REAL_FFMPEG_ENV] for env in envs}, {"0"})

    def test_slow_target_is_sharded_by_timings_without_writing_records(self) -> None:
        """기록 시간이 목표를 넘는 타깃은 여러 샤드로 나눠 병렬 실행하고 시간 기록과 검증 산출물을 바꾸지 않는지 검증"""
        module_rel = "tests/tools/test_quick_sharded.py"
        module_path = self.log_dir / module_rel
        module_path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["import unittest", ""]
        for class_index in range(4):
            lines.extend(
                [
                    f"class QuickCase{class_index}(unittest.TestCase):",
                    "    def test_a(self):",
                    "        self.assertTrue(True)",
                    "",
                    "    def test_b(self):",
                    "        self.assertTrue(True)",
                    "",
                ]
            )
        module_path.write_text("\n".join(lines), encoding="utf-8")
        module = "tests.tools.test_quick_sharded"
        timings_path = self.log_dir / TIMINGS_FILE_NAME
        original_timings = json.dumps({module: 500.0})
        timings_path.write_text(original_timings, encoding="utf-8")

        code, out, ran, _envs = self._run(changed=[module_rel])
        self.assertEqual(code, 0)
        test_specs = [spec for spec in ran if spec.label.startswith(QUICK_TEST_LABEL)]
        expected_labels = [f"{QUICK_TEST_LABEL} {index}/4" for index in range(1, 5)]
        self.assertEqual(sorted(spec.label for spec in test_specs), expected_labels)
        self.assertEqual([spec.label for spec in ran[:3]], [spec.label for spec in static_step_specs(self.root)])
        self.assertEqual(len(ran), 3 + len(test_specs))
        expected_units = {
            f"{module}.QuickCase{class_index}.test_{method}"
            for class_index in range(4)
            for method in ("a", "b")
        }
        units = [unit for spec in test_specs for unit in spec.modules]
        self.assertEqual(len(units), len(expected_units))
        self.assertEqual(sorted(units), sorted(expected_units))
        for spec in test_specs:
            self.assertEqual(spec.timeout_sec, SHARD_TIMEOUT_SEC + SHARD_KILL_MARGIN_SEC)
            self.assertIn(SHARD_WRAPPER, spec.command)
        for label in expected_labels:
            self.assertIn(label, out)
        self.assertIn("\nOK", out)
        self.assertFalse((self.log_dir / "verified").exists())
        self.assertFalse((self.log_dir / LEDGER_FILE_NAME).exists())
        self.assertEqual(list_failure_logs(self.log_dir), [])
        self.assertEqual(timings_path.read_text(encoding="utf-8"), original_timings)
        self.assertFalse(self.last.exists())

    def test_failed_quick_run_exits_nonzero_without_failure_log_or_ledger(self) -> None:
        """빠른 검사가 실패하면 종료 코드 1로 끝나고 실패 로그와 장부를 남기지 않는지 검증"""
        code, out, ran, _envs = self._run(returncode=1)
        self.assertEqual(code, 1)
        self.assertTrue(ran)
        self.assertIn("FAILED: [1/5] Running Ruff static linter...", out)
        self.assertIn(QUICK_LOG_NOTE, out)
        self.assertFalse((self.log_dir / "verified").exists())
        self.assertFalse((self.log_dir / LEDGER_FILE_NAME).exists())
        self.assertEqual(list_failure_logs(self.log_dir), [])

    def test_git_failure_exits_nonzero_without_running_checks(self) -> None:
        """변경 경로 Git 조회가 실패하면 검사를 하나도 실행하지 않고 사유와 함께 종료 코드 1로 끝나는지 검증"""
        ran: list[CommandSpec] = []

        def fake_run(spec: CommandSpec, _cwd: str, _env: dict[str, str]) -> CommandResult:
            ran.append(spec)
            return CommandResult(spec, 0, "", 0.1, False)

        out = io.StringIO()
        with (
            patch(
                "scripts.check_quick.changed_paths",
                side_effect=QuickCheckError("git diff main 실행에 실패해 변경 경로를 확인하지 못함"),
            ),
            patch("scripts.check_runner.run_command", fake_run),
            patch("scripts.check_runner.resolve_log_path", return_value=self.last),
            contextlib.redirect_stdout(out),
        ):
            code = main([self.root, "--quick"])
        self.assertEqual(code, 1)
        self.assertEqual(ran, [])
        self.assertIn("빠른 검사 중단", out.getvalue())
        self.assertIn("git diff main", out.getvalue())
        self.assertFalse((self.log_dir / LEDGER_FILE_NAME).exists())


class CheckScriptFlagTests(unittest.TestCase):
    """`scripts/check.ps1`이 `-FailFast`, `-RerunFailed`, `-Quick`를 선언하고 러너 인자로 넘기는지 검증"""

    def test_fail_fast_switch_is_declared_and_forwarded(self) -> None:
        """param 블록의 `[switch]$FailFast`와 `--fail-fast` 전달 줄이 있는지 검증"""
        text = (_REPO_ROOT / "scripts" / "check.ps1").read_text(encoding="utf-8")
        self.assertIn("[switch]$FailFast", text)
        self.assertIn("if ($FailFast) {", text)
        self.assertIn('$runnerArgs += "--fail-fast"', text)

    def test_rerun_failed_switch_is_declared_and_forwarded(self) -> None:
        """param 블록의 `[switch]$RerunFailed`와 `--rerun-failed` 전달 줄이 있는지 검증"""
        text = (_REPO_ROOT / "scripts" / "check.ps1").read_text(encoding="utf-8")
        self.assertIn("[switch]$RerunFailed", text)
        self.assertIn("if ($RerunFailed) {", text)
        self.assertIn('$runnerArgs += "--rerun-failed"', text)

    def test_quick_switch_is_declared_and_forwarded(self) -> None:
        """param 블록의 `[switch]$Quick`과 `--quick` 전달 줄이 있는지 검증"""
        text = (_REPO_ROOT / "scripts" / "check.ps1").read_text(encoding="utf-8")
        self.assertIn("[switch]$Quick", text)
        self.assertIn("if ($Quick) {", text)
        self.assertIn('$runnerArgs += "--quick"', text)


if __name__ == "__main__":
    unittest.main()

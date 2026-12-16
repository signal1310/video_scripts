"""실패 항목 재확인(`--rerun-failed`)의 로그 파싱과 대상 선택을 검증

- 실제 저장소의 `.git` 아래 로그는 읽지 않고, `tempfile.TemporaryDirectory` 안에 합성 로그를 씀
"""

import pathlib
import tempfile
import unittest

from scripts.check_rerun import (
    LOG_MISSING_NOTICE,
    NO_FAILURES_NOTICE,
    LogSection,
    RerunError,
    failed_sections,
    format_plan,
    is_static_step,
    is_test_section,
    load_plan,
    parse_log,
    plan_rerun,
    section_result,
)
from scripts.check_shards import (
    LOG_END_MARKER,
    RETRY_LABEL,
    CommandResult,
    CommandSpec,
    render_log,
    write_log,
)

_RUFF_LABEL = "[1/5] Running Ruff static linter..."
_PYRIGHT_LABEL = "[2/5] Running BasedPyright strict type checker..."
_HYGIENE_LABEL = "[3/5] Running repository hygiene and local-leak check..."
_COVERAGE_LABEL = "[5/5] Checking function execution..."
_RUFF_FIX_LABEL = "Ruff 자동 수정"
_SHARD_LABEL = "shard 1/10"
_FAIL_OUTPUT = "FAIL: test_x (tests.test_a.A)\nRan 1 test\nFAILED (failures=1)\n"
_OK_OUTPUT = "Ran 1 test\nOK\n"


def _section(
    label: str,
    *,
    returncode: int = 0,
    modules: tuple[str, ...] = (),
    output: str = "",
    timed_out: bool = False,
    cancelled: bool = False,
) -> str:
    """`render_log`이 남기는 구역 하나를 그대로 흉내 낸 텍스트"""
    lines = [
        f"== {label}",
        "command: <shard wrapper> probe",
        f"exit: {returncode} (0x{returncode & 0xFFFFFFFF:08X})",
        f"flags: timed_out={timed_out}, cancelled={cancelled}, fault_timeout=False",
        "elapsed: 0.50s, output bytes: 0",
    ]
    if modules:
        lines.append("modules: " + ", ".join(modules))
    lines.append("--- output ---")
    lines.append(output.rstrip("\n"))
    return "\n".join(lines) + "\n"


def _log(*sections: str) -> str:
    """머리말, 구역들과 실행기가 남기는 끝 표식을 이은 전체 로그 텍스트"""
    return "total time: 12.00s\n\n" + "\n".join(sections) + LOG_END_MARKER + "\n"


class ParseLogTests(unittest.TestCase):
    """합성 로그가 라벨, 종료 코드, 플래그, 모듈, 출력 본문으로 나뉘는지 검증"""

    def test_sections_keep_metadata_and_output_body(self) -> None:
        """단계 라벨과 종료 코드, 샤드 모듈, 출력 본문이 그대로 남는지 검증"""
        sections = parse_log(
            _log(
                _section(_RUFF_LABEL, returncode=1, output="would reformat: src/a.py\n"),
                _section(_SHARD_LABEL, returncode=1, modules=("tests.test_a", "tests.test_b"), output=_FAIL_OUTPUT),
            )
        )
        self.assertEqual([section.label for section in sections], [_RUFF_LABEL, _SHARD_LABEL])
        self.assertEqual(sections[0].returncode, 1)
        self.assertEqual(sections[0].modules, ())
        self.assertIn("would reformat: src/a.py", sections[0].output)
        self.assertEqual(sections[1].modules, ("tests.test_a", "tests.test_b"))
        self.assertIn("FAIL: test_x (tests.test_a.A)", sections[1].output)
        self.assertFalse(sections[1].timed_out)

    def test_flags_and_missing_exit_line_are_read_without_error(self) -> None:
        """시간 초과와 취소 플래그를 읽고, 종료 코드 줄이 없는 구역은 0으로 두는지 검증"""
        sections = parse_log(
            _log(
                _section(_SHARD_LABEL, returncode=1, timed_out=True),
                "== shard 2/10\nflags: timed_out=False, cancelled=True\n--- output ---\n",
            )
        )
        self.assertTrue(sections[0].timed_out)
        self.assertEqual(sections[1].returncode, 0)
        self.assertTrue(sections[1].cancelled)
        self.assertEqual(parse_log("구역 없음"), [])

    def test_cancelled_section_is_not_counted_as_failure(self) -> None:
        """취소된 구역과 통과한 구역은 실패 목록에서 빠지고, 라벨 분류가 맞는지 검증"""
        sections = parse_log(
            _log(
                _section(_SHARD_LABEL, returncode=1, cancelled=True),
                _section(_HYGIENE_LABEL, returncode=0),
                _section(_RUFF_LABEL, returncode=1),
            )
        )
        self.assertEqual([section.label for section in failed_sections(sections)], [_RUFF_LABEL])
        self.assertTrue(is_static_step(_RUFF_LABEL))
        self.assertFalse(is_static_step(_SHARD_LABEL))
        self.assertTrue(is_test_section(_SHARD_LABEL))
        self.assertTrue(is_test_section(RETRY_LABEL))
        self.assertFalse(is_test_section(_RUFF_LABEL))

    def test_section_result_round_trips_for_target_selection(self) -> None:
        """구역을 실행 결과로 되살릴 때 라벨, 종료 코드, 모듈, 출력이 그대로 넘어가는지 검증"""
        result = section_result(
            LogSection(
                label=_SHARD_LABEL,
                returncode=1,
                timed_out=False,
                cancelled=False,
                modules=("tests.test_a",),
                output=_FAIL_OUTPUT.rstrip("\n"),
            )
        )
        self.assertEqual(result.spec.label, _SHARD_LABEL)
        self.assertEqual(result.spec.modules, ("tests.test_a",))
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.failed)
        self.assertIn("FAIL: test_x", result.output)


class StaticStepRuleTests(unittest.TestCase):
    """실패한 정적 단계만 같은 명령으로 다시 실행하도록 고르는지 검증"""

    def test_only_failed_static_steps_are_selected(self) -> None:
        """Ruff와 위생 검사가 실패하고 BasedPyright가 통과하면 두 단계만 고르는지 검증"""
        plan = plan_rerun(
            parse_log(
                _log(
                    _section(_RUFF_LABEL, returncode=1, output="would reformat: src/a.py\n"),
                    _section(_PYRIGHT_LABEL, returncode=0, output="0 errors, 0 warnings\n"),
                    _section(_HYGIENE_LABEL, returncode=1, output="data/x.sqlite3: 금지 파일\n"),
                )
            )
        )
        self.assertEqual(plan.step_labels, (_RUFF_LABEL, _HYGIENE_LABEL))
        self.assertEqual(plan.targets, ())
        self.assertFalse(plan.empty)
        printed = format_plan(plan)
        self.assertIn(_RUFF_LABEL, printed)
        self.assertIn(_HYGIENE_LABEL, printed)
        self.assertNotIn(_PYRIGHT_LABEL, printed)
        self.assertIn("검증 기록을 남기지 않음", printed)


class TestIdRuleTests(unittest.TestCase):
    """실패 테스트 id를 모두 뽑은 샤드를 id로만 다시 실행하도록 고르는지 검증"""

    def test_parsed_ids_are_preferred_over_module_list(self) -> None:
        """요약의 실패 수와 id 수가 맞으면 id만 고르고 모듈 폴백은 비우는지 검증"""
        plan = plan_rerun(
            parse_log(_log(_section(_SHARD_LABEL, returncode=1, modules=("tests.test_a",), output=_FAIL_OUTPUT)))
        )
        self.assertEqual(plan.step_labels, ())
        self.assertEqual(plan.test_ids, ("tests.test_a.A.test_x",))
        self.assertEqual(plan.modules, ())
        self.assertEqual(plan.unresolved, ())
        self.assertIn("실패 테스트: tests.test_a.A.test_x", format_plan(plan))


class ModuleFallbackTests(unittest.TestCase):
    """id를 뽑지 못한 샤드는 모듈 이름으로 다시 실행하고, 모듈도 없으면 대상을 추측하지 않는지 검증"""

    def test_shard_without_parseable_ids_falls_back_to_modules(self) -> None:
        """픽스처 실패나 강제 종료로 id를 못 뽑으면 샤드의 모듈 목록을 고르는지 검증"""
        broken = "ERROR: setUpClass (tests.test_a.A)\nRan 1 test\nFAILED (errors=1)\n"
        plan = plan_rerun(
            parse_log(
                _log(
                    _section(_SHARD_LABEL, returncode=1, modules=("tests.test_a", "tests.test_b"), output=broken),
                    _section("shard 2/10", returncode=0xC0000409, modules=("tests.test_c",)),
                )
            )
        )
        self.assertEqual(plan.test_ids, ())
        self.assertEqual(plan.modules, ("tests.test_a", "tests.test_b", "tests.test_c"))
        self.assertEqual(plan.unresolved, ())

    def test_test_section_without_ids_or_modules_is_unresolved(self) -> None:
        """모듈도 id도 없는 실패 구역은 추측하지 않고 unresolved로 남기는지 검증"""
        plan = plan_rerun(parse_log(_log(_section(RETRY_LABEL, returncode=1))))
        self.assertEqual(plan.targets, ())
        self.assertEqual(plan.unresolved, (RETRY_LABEL,))
        self.assertFalse(plan.empty)
        self.assertIn(f"대상을 정하지 못함: {RETRY_LABEL}", format_plan(plan))

    def test_unparseable_retry_section_does_not_block_resolved_shard_targets(self) -> None:
        """픽스처 실패로 모듈 재실행도 실패한 로그에서 재실행 구역이 샤드가 정한 대상을 막지 않는지 검증"""
        broken = "ERROR: setUpClass (tests.test_a.A)\nRan 1 test\nFAILED (errors=1)\n"
        plan = plan_rerun(
            parse_log(
                _log(
                    _section(_SHARD_LABEL, returncode=1, modules=("tests.test_a",), output=broken),
                    _section(RETRY_LABEL, returncode=1, output=broken),
                )
            )
        )
        self.assertEqual(plan.modules, ("tests.test_a",))
        self.assertEqual(plan.unresolved, ())

    def test_passing_run_has_nothing_to_rerun(self) -> None:
        """모두 통과한 로그는 빈 계획이 되고 안내 한 줄만 남기는지 검증"""
        plan = plan_rerun(parse_log(_log(_section(_SHARD_LABEL, output=_OK_OUTPUT))))
        self.assertTrue(plan.empty)
        self.assertEqual(plan.targets, ())
        self.assertEqual(format_plan(plan), NO_FAILURES_NOTICE)


class UnselectableSectionTests(unittest.TestCase):
    """재확인 모드가 실행할 수 없는 실패 구역을 버리지 않고 unresolved로 남기는지 검증"""

    def test_failed_coverage_section_is_unresolved(self) -> None:
        """`[5/5]` 커버리지 검사 실패는 같은 명령으로 다시 실행할 수 없어 unresolved로 남는지 검증"""
        plan = plan_rerun(parse_log(_log(_section(_COVERAGE_LABEL, returncode=1, output="미실행 함수 1개\n"))))
        self.assertEqual(plan.step_labels, ())
        self.assertEqual(plan.targets, ())
        self.assertEqual(plan.unresolved, (_COVERAGE_LABEL,))
        self.assertFalse(is_static_step(_COVERAGE_LABEL))
        printed = format_plan(plan)
        self.assertIn(f"대상을 정하지 못함: {_COVERAGE_LABEL}", printed)
        self.assertIn("check.ps1", printed)

    def test_failed_ruff_fix_section_is_unresolved(self) -> None:
        """`Ruff 자동 수정` 구역 실패도 버리지 않고 unresolved로 남기는지 검증"""
        plan = plan_rerun(
            parse_log(_log(_section(_RUFF_FIX_LABEL, returncode=2, output="error: invalid config\n")))
        )
        self.assertEqual(plan.unresolved, (_RUFF_FIX_LABEL,))
        self.assertFalse(plan.empty)
        self.assertIn(f"대상을 정하지 못함: {_RUFF_FIX_LABEL}", format_plan(plan))

    def test_passing_coverage_section_is_not_reported(self) -> None:
        """통과한 `[5/5]` 구역은 재확인 대상도 unresolved도 되지 않는지 검증"""
        plan = plan_rerun(parse_log(_log(_section(_COVERAGE_LABEL, output="OK\n"))))
        self.assertTrue(plan.empty)
        self.assertEqual(format_plan(plan), NO_FAILURES_NOTICE)


class LoadPlanTests(unittest.TestCase):
    """직전 실행 로그 읽기와 로그가 없거나 해석할 수 없을 때의 오류를 검증"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log_dir = pathlib.Path(tmp.name)

    def test_synthetic_log_is_read_from_the_file(self) -> None:
        """임시 폴더에 쓴 로그를 읽어 실패한 단계만 담은 계획을 만드는지 검증"""
        path = self.log_dir / "last.log"
        path.write_text(_log(_section(_RUFF_LABEL, returncode=1)), encoding="utf-8")
        plan = load_plan(path)
        self.assertEqual(plan.step_labels, (_RUFF_LABEL,))

    def test_log_written_by_renderer_is_accepted(self) -> None:
        """실행기가 로그를 쓰는 형식 그대로면 잘림 없이 받아들이는지 검증"""
        path = self.log_dir / "last.log"
        result = CommandResult(
            spec=CommandSpec(label=_RUFF_LABEL, command=["ruff.exe", "check"]),
            returncode=1,
            output="would reformat: src/a.py",
            elapsed_sec=0.2,
            timed_out=False,
            cancelled=False,
        )
        write_log(path, render_log([result], 1.5))
        self.assertEqual(load_plan(path).step_labels, (_RUFF_LABEL,))

    def test_truncated_log_raises_instead_of_empty_plan(self) -> None:
        """끝 표식이 없는 잘린 로그는 빈 계획 대신 RerunError로 알리는지 검증"""
        path = self.log_dir / "last.log"
        truncated = _log(_section(_RUFF_LABEL, output=_OK_OUTPUT)).replace(f"{LOG_END_MARKER}\n", "")
        path.write_text(truncated, encoding="utf-8")
        with self.assertRaises(RerunError) as error:
            load_plan(path)
        self.assertIn("끝까지 쓰이지 않아", str(error.exception))

    def test_missing_or_unreadable_log_raises_without_guessing(self) -> None:
        """경로가 없거나 파일이 없거나 구역이 없으면 RerunError로 알리고 대상을 만들지 않는지 검증"""
        with self.assertRaises(RerunError) as missing_path:
            load_plan(None)
        self.assertIn(LOG_MISSING_NOTICE, str(missing_path.exception))
        with self.assertRaises(RerunError):
            load_plan(self.log_dir / "missing.log")
        unreadable = self.log_dir / "empty.log"
        unreadable.write_text("total time: 1.00s\n", encoding="utf-8")
        with self.assertRaises(RerunError):
            load_plan(unreadable)


if __name__ == "__main__":
    unittest.main()

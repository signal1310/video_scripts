"""간헐 실패 반복 실행기의 집계 판정, 표시, 부하 프로세스 수명을 검증"""

import io
import unittest
from unittest import mock

from scripts.flaky_repeat import (
    RepeatSummary,
    format_summary,
    main,
    record_run,
    run_once,
    start_load,
    stop_load,
)


class _FakeLoadProcess:
    """kill/wait 호출만 기록하는 부하 프로세스 대역"""

    def __init__(self) -> None:
        self.killed: bool = False
        self.waited: bool = False

    def kill(self) -> None:
        self.killed = True

    def wait(self) -> int:
        self.waited = True
        return 0



class SummaryTests(unittest.TestCase):
    """집계와 판정"""

    def test_mixed_runs_are_flaky_and_count_per_test(self) -> None:
        """통과와 실패가 섞이면 간헐 실패이고 테스트별 횟수가 쌓이는지 검증"""
        summary = RepeatSummary()
        record_run(summary, 0, "OK")
        record_run(summary, 1, "FAIL: test_a (pkg.Case)\n")
        record_run(summary, 1, "FAIL: test_a (pkg.Case)\nERROR: test_b (pkg.Case)\n")
        self.assertTrue(summary.flaky)
        self.assertEqual(summary.by_test, {"pkg.Case.test_a": 2, "pkg.Case.test_b": 1})
        text = format_summary(summary)
        self.assertIn("3회 실행, 실패 2회: 간헐 실패", text)
        self.assertLess(text.index("test_a"), text.index("test_b"))

    def test_all_pass_and_all_fail_are_not_flaky(self) -> None:
        """전부 통과나 매번 실패는 간헐 실패가 아니라고 표시하는지 검증"""
        passed = RepeatSummary()
        record_run(passed, 0, "")
        self.assertFalse(passed.flaky)
        self.assertIn("전부 통과", format_summary(passed))
        failed = RepeatSummary()
        record_run(failed, 1, "")
        self.assertFalse(failed.flaky)
        self.assertIn("매번 실패", format_summary(failed))


class ProcessTests(unittest.TestCase):
    """부하 프로세스와 한 번 실행"""

    def test_load_processes_start_and_stop(self) -> None:
        """부하 프로세스가 요청한 수만큼 뜨고 종료 뒤에는 끝나 있는지 검증"""
        processes = start_load(2)
        self.assertEqual(len(processes), 2)
        self.assertTrue(all(process.poll() is None for process in processes))
        stop_load(processes)
        self.assertTrue(all(process.poll() is not None for process in processes))

    def test_failed_load_start_kills_earlier_processes(self) -> None:
        """부하 프로세스 생성이 중간에 실패하면 이미 띄운 것을 종료하고 예외를 다시 던지는지 검증"""
        started = _FakeLoadProcess()
        created: list[int] = []

        def fake_popen(*args: object, **kwargs: object) -> _FakeLoadProcess:
            if created:
                raise OSError("popen 실패")
            created.append(1)
            return started

        with (
            mock.patch("scripts.flaky_repeat.subprocess.Popen", side_effect=fake_popen),
            self.assertRaises(OSError),
        ):
            start_load(2)
        self.assertTrue(started.killed)
        self.assertTrue(started.waited)

    def test_non_positive_times_is_rejected(self) -> None:
        """--times 0이나 음수는 실행하지 않고 argparse 오류로 거부하는지 검증"""
        for text in ("0", "-3"):
            with self.subTest(times=text):
                with mock.patch("sys.stderr", new=io.StringIO()), self.assertRaises(SystemExit) as context:
                    main(["tests.tools.test_flaky_repeat", "--times", text])
                self.assertEqual(context.exception.code, 2)

    def test_run_once_reports_a_failing_target(self) -> None:
        """존재하지 않는 모듈을 실행하면 0이 아닌 종료 코드와 출력을 돌려주는지 검증"""
        code, output = run_once(["tests.no_such_module_for_flaky_repeat"])
        self.assertNotEqual(code, 0)
        self.assertTrue(output)


if __name__ == "__main__":
    unittest.main()

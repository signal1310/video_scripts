"""간헐 실패 장부 정리 도구의 그룹 목록, 브리프 생성, 정리 처리를 검증"""

import pathlib
import tempfile
import unittest
from unittest.mock import patch

from scripts.flaky_backlog import (
    MAX_TESTS_PER_WORKER,
    BacklogGroup,
    BacklogTest,
    allowed_paths,
    brief_file_name,
    collect_backlog,
    format_list,
    group_name,
    main,
    needed_workers,
    repro_lines,
    test_module,
    worker_brief,
    write_briefs,
)
from scripts.flaky_ledger import KIND_CONFIRMED, KIND_FAIL, KIND_RESOLVED, append_events, read_events, summarize


def _events() -> list[dict[str, str | None]]:
    """두 그룹(모듈 3개)과 정리된 테스트 하나가 섞인 장부 사건"""
    return [
        {"kind": KIND_FAIL, "time": "2026-12-06 09:00:00", "test": "tests.gui.widgets.test_a.Case.test_x", "tree": "T"},
        {"kind": KIND_CONFIRMED, "time": "2026-12-06 09:01:00", "test": "tests.gui.widgets.test_a.Case.test_x", "tree": "T", "source": "auto-retry"},
        {"kind": KIND_FAIL, "time": "2026-12-06 09:02:00", "test": "tests.gui.widgets.test_a.Case.test_x", "tree": "U"},
        {"kind": KIND_FAIL, "time": "2026-12-06 09:03:00", "test": "tests.gui.widgets.test_a.Case.test_x", "tree": "U"},
        {"kind": KIND_CONFIRMED, "time": "2026-12-06 09:04:00", "test": "tests.gui.widgets.test_a.Case.test_x", "tree": "U", "source": "auto-retry"},
        {"kind": KIND_FAIL, "time": "2026-12-06 09:05:00", "test": "tests.gui.widgets.test_b.Case.test_y", "tree": "T"},
        {"kind": KIND_CONFIRMED, "time": "2026-12-06 09:06:00", "test": "tests.gui.widgets.test_b.Case.test_y", "tree": "T"},
        {"kind": KIND_FAIL, "time": "2026-12-06 09:07:00", "test": "tests.tools.test_c.Case.test_z", "tree": "T"},
        {"kind": KIND_CONFIRMED, "time": "2026-12-06 09:08:00", "test": "tests.tools.test_c.Case.test_z", "tree": "T", "source": "auto-retry"},
        {"kind": KIND_RESOLVED, "time": "2026-12-06 09:09:00", "test": "tests.tools.test_c.Case.test_z", "note": "abc"},
    ]


class GroupingTests(unittest.TestCase):
    """테스트 id에서 모듈, 그룹 뽑기"""

    def test_test_module_stops_at_the_module_part(self) -> None:
        """테스트 id에서 `test_`로 시작하는 모듈까지만 남기는지 검증"""
        self.assertEqual(test_module("tests.tools.test_flaky_ledger.Cls.test_x"), "tests.tools.test_flaky_ledger")
        self.assertEqual(test_module("tests.test_top.Case.test_x"), "tests.test_top")

    def test_group_name_is_parent_package_but_top_level_keeps_itself(self) -> None:
        """하위 패키지 모듈은 부모 패키지로, `tests` 바로 아래 모듈은 자기 이름인지 검증"""
        self.assertEqual(group_name("tests.gui.widgets.test_a"), "tests.gui.widgets")
        self.assertEqual(group_name("tests.test_top"), "tests.test_top")


class CollectBacklogTests(unittest.TestCase):
    """열린 확정만 그룹으로 묶고 정렬"""

    def test_only_open_confirmed_tests_are_collected_and_sorted(self) -> None:
        """정리된 테스트는 빠지고, 테스트는 실패 많은 순, 계기가 담기는지 검증"""
        groups = collect_backlog(_events())
        self.assertEqual([group.name for group in groups], ["tests.gui.widgets"])
        tests = groups[0].tests
        self.assertEqual(
            [test.test for test in tests],
            ["tests.gui.widgets.test_a.Case.test_x", "tests.gui.widgets.test_b.Case.test_y"],
        )
        self.assertEqual((tests[0].fails, tests[0].confirmed, tests[0].source), (3, 2, "auto-retry"))
        self.assertEqual((tests[1].fails, tests[1].confirmed, tests[1].source), (1, 1, "manual"))

    def test_needed_workers_is_group_count_but_scales_by_size(self) -> None:
        """워커 수가 그룹 수와 25개당 하나 중 큰 값인지 검증"""
        self.assertEqual(needed_workers(collect_backlog(_events())), 1)
        many = [
            BacklogGroup("g", [BacklogTest(f"tests.g.test_a.C.t{i}", "tests.g.test_a", 1, 1, "t", "") for i in range(30)])
        ]
        self.assertEqual(needed_workers(many), 2)
        self.assertEqual(MAX_TESTS_PER_WORKER, 25)


class FormatListTests(unittest.TestCase):
    """목록 표시"""

    def test_list_shows_groups_sources_and_worker_line(self) -> None:
        """그룹별 항목에 횟수, 시각, 계기와 권장 워커 수 줄이 나오는지 검증"""
        text = format_list(collect_backlog(_events()))
        self.assertIn("열린 확정 2개, 그룹 1개", text)
        self.assertIn("[tests.gui.widgets] 테스트 2개", text)
        self.assertIn("실패 3회, 확정 2회", text)
        self.assertIn("계기 auto-retry", text)
        self.assertIn("계기 수동", text)
        self.assertIn("권장 워커 수: 1개", text)

    def test_empty_list_reports_no_backlog(self) -> None:
        """열린 확정이 없으면 안내 한 줄만 나오는지 검증"""
        self.assertIn("열린 확정 없음", format_list([]))


class BriefTests(unittest.TestCase):
    """브리프 내용과 파일 생성"""

    def _tools_group(self) -> BacklogGroup:
        """앞 모듈 순서 확인 대상이 되는 두 모듈짜리 그룹"""
        return BacklogGroup(
            "tests.tools",
            [
                BacklogTest("tests.tools.test_b.Case.t1", "tests.tools.test_b", 2, 1, "t", "auto-retry"),
                BacklogTest("tests.tools.test_a.Case.t2", "tests.tools.test_a", 1, 1, "t", "auto-retry"),
            ],
        )

    def test_repro_lines_include_alone_and_preceding_module(self) -> None:
        """앞 모듈이 있으면 순서 확인용 줄을 함께 만드는지 검증"""
        repro = repro_lines("tests.tools.test_a", self._tools_group())
        self.assertEqual(len(repro), 2)
        self.assertIn("flaky_repeat.py tests.tools.test_a --times 20 --load 8", repro[0])
        self.assertIn("flaky_repeat.py tests.tools.test_b tests.tools.test_a", repro[1])

    def test_worker_brief_contains_ids_repro_rules_and_allowed_paths(self) -> None:
        """브리프에 테스트 id, 재현 줄, 규칙 본문, `allowed_paths` 제안이 담기는지 검증"""
        text = worker_brief(collect_backlog(_events())[0], "RULES_MARKER")
        self.assertIn("tests.gui.widgets.test_a.Case.test_x", text)
        self.assertIn("flaky_repeat.py tests.gui.widgets.test_a", text)
        self.assertIn("RULES_MARKER", text)
        self.assertIn("allowed_paths:", text)
        self.assertIn("tests/gui/widgets/test_a.py", text)

    def test_write_briefs_creates_one_file_per_group(self) -> None:
        """그룹마다 파일 하나를 만들고 점은 이중 밑줄로 바꾸는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            groups = collect_backlog(_events())
            written = write_briefs(groups, pathlib.Path(tmp), "RULES")
            self.assertEqual(len(written), 1)
            self.assertEqual(written[0].name, brief_file_name(groups[0]))
            self.assertIn("__", written[0].name)
            self.assertTrue(written[0].is_file())

    def test_allowed_paths_lists_module_files(self) -> None:
        """그룹의 모듈 파일 경로를 저장소 상대 경로로 만드는지 검증"""
        self.assertEqual(
            allowed_paths(self._tools_group()), ["tests/tools/test_a.py", "tests/tools/test_b.py"]
        )


class ResolveFlowTests(unittest.TestCase):
    """정리 후 다시 실패로 열림"""

    def test_resolve_closes_and_a_new_fail_reopens(self) -> None:
        """`resolve`가 열린 확정을 닫고, 그 뒤 실패가 오면 다시 열리는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            ledger = pathlib.Path(tmp, "video-scripts-check", "last.log").parent / "flaky-ledger.jsonl"
            append_events(ledger, _events())
            last_path = pathlib.Path(tmp, "video-scripts-check", "last.log")
            with patch("scripts.flaky_backlog.resolve_log_path", return_value=last_path):
                code = main(["--root", tmp, "resolve", "tests.gui.widgets.test_a.Case.test_x", "--note", "abc"])
                self.assertEqual(code, 0)
            rows = {row.test: row for row in summarize(read_events(ledger))}
            self.assertFalse(rows["tests.gui.widgets.test_a.Case.test_x"].open)
            append_events(
                ledger,
                [{"kind": KIND_FAIL, "time": "2026-12-06 12:00:00", "test": "tests.gui.widgets.test_a.Case.test_x", "tree": "V"}],
            )
            reopened = {row.test: row for row in summarize(read_events(ledger))}
            self.assertTrue(reopened["tests.gui.widgets.test_a.Case.test_x"].open)


if __name__ == "__main__":
    unittest.main()



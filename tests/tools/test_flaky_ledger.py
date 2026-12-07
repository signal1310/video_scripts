"""간헐 실패 장부의 실패 이름 추출, 실패 로그 가져오기, 같은 트리 통과 확정, 집계 표시를 검증"""

import pathlib
import tempfile
import unittest
from datetime import datetime

from scripts.flaky_ledger import (
    KIND_CONFIRMED,
    KIND_FAIL,
    KIND_RESOLVED,
    LedgerRow,
    append_events,
    confirm_passed_tree,
    confirm_retried_tests,
    failed_test_ids,
    format_report,
    import_failure_logs,
    read_events,
    resolve_tests,
    summarize,
)

_LOG_TEXT = (
    "noise\n"
    "FAIL: test_a (pkg.mod.Case)\n"
    "ERROR: test_b (pkg.mod.Case)\n"
    "FAIL: test_a (pkg.mod.Case) (palette='x')\n"
    "ERROR: test_app_state (unittest.loader._FailedTest)\n"
)
_NOW = datetime(2026, 12, 6, 10, 0, 0)


class FailedTestIdsTests(unittest.TestCase):
    """실패 줄에서 테스트 이름을 뽑는 규칙"""

    def test_ids_are_unique_in_first_seen_order(self) -> None:
        """하위 검사 설명이 붙은 같은 테스트는 한 번만 나오고 등장 순서를 지키는지 검증"""
        self.assertEqual(
            failed_test_ids(_LOG_TEXT),
            ["pkg.mod.Case.test_a", "pkg.mod.Case.test_b", "unittest.loader._FailedTest.test_app_state"],
        )

    def test_text_without_failures_has_no_ids(self) -> None:
        """실패 줄이 없는 출력은 빈 목록인지 검증"""
        self.assertEqual(failed_test_ids("Ran 3 tests\nOK\n"), [])


class LedgerFileTests(unittest.TestCase):
    """장부 파일 읽기와 덧붙이기"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.ledger = self.dir / "ledger.jsonl"

    def test_missing_file_reads_as_empty_and_empty_append_creates_nothing(self) -> None:
        """파일이 없으면 빈 목록이고, 사건이 없는 덧붙이기는 파일을 만들지 않는지 검증"""
        self.assertEqual(read_events(self.ledger), [])
        append_events(self.ledger, [])
        self.assertFalse(self.ledger.exists())

    def test_append_then_read_round_trips_and_skips_broken_lines(self) -> None:
        """덧붙인 사건을 그대로 읽고 깨진 줄이나 객체가 아닌 줄은 건너뛰는지 검증"""
        append_events(self.ledger, [{"kind": KIND_FAIL, "test": "t", "time": "x", "tree": None}])
        with self.ledger.open("a", encoding="utf-8") as handle:
            handle.write("not json\n[1]\n")
        self.assertEqual(read_events(self.ledger), [{"kind": KIND_FAIL, "test": "t", "time": "x", "tree": None}])

    def test_import_is_idempotent_and_attaches_known_tree(self) -> None:
        """로그를 두 번 가져와도 사건이 늘지 않고, 트리를 아는 로그에만 트리가 붙는지 검증"""
        old = self.dir / "old.log"
        new = self.dir / "new.log"
        old.write_text("FAIL: test_a (pkg.Case)\n", encoding="utf-8")
        new.write_text("FAIL: test_a (pkg.Case)\n", encoding="utf-8")
        logs = [(datetime(2026, 12, 5, 8, 0, 0), old), (datetime(2026, 12, 6, 9, 0, 0), new)]
        self.assertEqual(import_failure_logs(self.ledger, logs, {new: "tree1"}), 2)
        self.assertEqual(import_failure_logs(self.ledger, logs, {new: "tree1"}), 0)
        trees = [event["tree"] for event in read_events(self.ledger)]
        self.assertEqual(trees, [None, "tree1"])

    def test_confirm_marks_only_failures_of_the_same_tree_once(self) -> None:
        """같은 트리의 실패만 한 번 확정하고, 다른 트리나 트리를 모르는 실패는 확정하지 않는지 검증"""
        append_events(
            self.ledger,
            [
                {"kind": KIND_FAIL, "time": "1", "test": "a", "tree": "T"},
                {"kind": KIND_FAIL, "time": "2", "test": "b", "tree": "U"},
                {"kind": KIND_FAIL, "time": "3", "test": "c", "tree": None},
            ],
        )
        self.assertEqual(confirm_passed_tree(self.ledger, "T", _NOW), ["a"])
        self.assertEqual(confirm_passed_tree(self.ledger, "T", _NOW), [])
        kinds = [(event["kind"], event["test"]) for event in read_events(self.ledger)]
        self.assertIn((KIND_CONFIRMED, "a"), kinds)
        self.assertNotIn((KIND_CONFIRMED, "b"), kinds)

    def test_retried_tests_are_confirmed_once_with_source(self) -> None:
        """재실행 통과 테스트를 같은 트리에서 한 번만 확정하고 계기를 담는지, 집계가 계속 읽는지 검증"""
        self.assertEqual(confirm_retried_tests(self.ledger, "T", ["a", "a", "b"], _NOW, source="auto-retry"), ["a", "b"])
        events = read_events(self.ledger)
        self.assertEqual(
            [(event["kind"], event["test"], event["tree"], event["source"]) for event in events],
            [(KIND_CONFIRMED, "a", "T", "auto-retry"), (KIND_CONFIRMED, "b", "T", "auto-retry")],
        )
        self.assertEqual(confirm_retried_tests(self.ledger, "T", ["a", "b"], _NOW), [])
        rows = summarize([{"kind": KIND_FAIL, "test": "a", "time": "1"}, *events])
        self.assertEqual({row.test: row.confirmed for row in rows}, {"a": 1})



class ReportTests(unittest.TestCase):
    """집계와 표시"""

    def test_summarize_orders_confirmed_first_then_failure_count(self) -> None:
        """확정 많은 순, 실패 많은 순으로 정렬하고 마지막 실패 시각을 담는지 검증"""
        events: list[dict[str, str | None]] = [
            {"kind": KIND_FAIL, "test": "x", "time": "2026-12-05 08:00:00"},
            {"kind": KIND_FAIL, "test": "y", "time": "2026-12-05 09:00:00"},
            {"kind": KIND_FAIL, "test": "y", "time": "2026-12-06 09:00:00"},
            {"kind": KIND_FAIL, "test": "z", "time": "2026-12-06 10:00:00"},
            {"kind": KIND_CONFIRMED, "test": "z", "tree": "T"},
            {"kind": KIND_CONFIRMED},
        ]
        rows = summarize(events)
        self.assertEqual([row.test for row in rows], ["z", "y", "x"])
        self.assertEqual(rows[1], LedgerRow("y", 2, 0, "2026-12-06 09:00:00"))

    def test_report_separates_confirmed_from_unconfirmed(self) -> None:
        """확정과 미확정을 나눠 보여 주고 기록이 없으면 안내만 보여 주는지 검증"""
        self.assertEqual(format_report([]), "간헐 실패 장부: 기록 없음")
        text = format_report([LedgerRow("a.b", 3, 1, "t"), LedgerRow("c.d", 1, 0, "t")])
        self.assertIn("실패한 테스트 2개, 간헐 실패 확정 1개", text)
        self.assertLess(text.index("a.b"), text.index("미확정"))
        self.assertGreater(text.index("c.d"), text.index("미확정"))

    def test_report_truncates_a_long_unconfirmed_list(self) -> None:
        """미확정 목록이 길면 일부만 보여 주고 나머지는 개수로 알리는지 검증"""
        rows = [LedgerRow(f"t{index}", 1, 0, "t") for index in range(20)]
        self.assertIn("외 5개", format_report(rows))


class ResolvedTests(unittest.TestCase):
    """정리 사건으로 닫기와 다시 열림"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = pathlib.Path(tmp.name) / "ledger.jsonl"

    def test_resolve_closes_an_open_confirmed_test_then_a_new_fail_reopens_it(self) -> None:
        """확정된 테스트를 정리하면 열림에서 빠지고, 뒤에 실패가 오면 자동으로 다시 열리는지 검증"""
        append_events(
            self.ledger,
            [
                {"kind": KIND_FAIL, "time": "2026-12-06 09:00:00", "test": "a", "tree": "T"},
                {"kind": KIND_CONFIRMED, "time": "2026-12-06 09:10:00", "test": "a", "tree": "T", "source": "auto-retry"},
            ],
        )
        self.assertEqual(resolve_tests(self.ledger, ["a", "b"], "abc123", _NOW), ["a"])
        self.assertEqual(resolve_tests(self.ledger, ["a"], "abc123", _NOW), [])
        row = summarize(read_events(self.ledger))[0]
        self.assertFalse(row.open)
        self.assertTrue(row.resolved)
        self.assertEqual(row.confirmed, 1)

        append_events(self.ledger, [{"kind": KIND_FAIL, "time": "2026-12-06 11:00:00", "test": "a", "tree": "U"}])
        reopened = summarize(read_events(self.ledger))[0]
        self.assertTrue(reopened.open)
        self.assertFalse(reopened.resolved)

    def test_old_lines_without_resolved_kind_summarize_the_same(self) -> None:
        """`resolved` 종류가 없는 옛 줄만 있어도 집계와 순서가 그대로인지 검증"""
        events: list[dict[str, str | None]] = [
            {"kind": KIND_FAIL, "test": "y", "time": "2026-12-05 09:00:00"},
            {"kind": KIND_FAIL, "test": "y", "time": "2026-12-06 09:00:00"},
            {"kind": KIND_CONFIRMED, "test": "y", "tree": "T"},
            {"kind": KIND_FAIL, "test": "x", "time": "2026-12-05 08:00:00"},
        ]
        rows = summarize(events)
        self.assertEqual([row.test for row in rows], ["y", "x"])
        self.assertEqual(rows[0], LedgerRow("y", 2, 1, "2026-12-06 09:00:00", False, ""))
        self.assertTrue(rows[0].open)
        self.assertFalse(rows[1].open)

    def test_resolve_ignores_unconfirmed_tests(self) -> None:
        """확정이 없는 테스트에는 정리 사건을 남기지 않는지 검증"""
        append_events(self.ledger, [{"kind": KIND_FAIL, "time": "2026-12-06 09:00:00", "test": "u", "tree": "T"}])
        self.assertEqual(resolve_tests(self.ledger, ["u"], "note", _NOW), [])
        self.assertFalse(any(event["kind"] == KIND_RESOLVED for event in read_events(self.ledger)))

    def test_report_lists_open_confirmed_first_and_counts_resolved(self) -> None:
        """보고서가 열린 확정을 먼저 보이고 정리된 수를 숫자로 알리는지 검증"""
        text = format_report(
            [
                LedgerRow("open.t", 3, 2, "t", False, "auto-retry"),
                LedgerRow("done.t", 1, 1, "t", True, ""),
                LedgerRow("fresh.t", 1, 0, "t"),
            ]
        )
        self.assertIn("열림 1개, 정리됨 1개", text)
        self.assertLess(text.index("open.t"), text.index("미확정"))
        self.assertNotIn("done.t", text)


if __name__ == "__main__":
    unittest.main()

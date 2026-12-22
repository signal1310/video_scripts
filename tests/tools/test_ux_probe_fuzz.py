"""시드 고정 퍼징 계획 결정성과 재현 JSON 직전 30단계 로그 단위 테스트"""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from scripts.ux_probe_fuzz import (
    FUZZ_ACTION_TITLES,
    REPRO_LOG_TAIL_LIMIT,
    FuzzAction,
    generate_fuzz_plan,
    run_fuzz_plan,
    tail_action_log,
)
from scripts.ux_probe_rules import Finding


class FuzzPlanTests(unittest.TestCase):
    """시드와 단계 수로 허용 조작 순서가 결정적으로 생성되는지 검증"""

    def test_same_seed_produces_identical_plan_and_different_seed_differs(self) -> None:
        first = [action.to_dict() for action in generate_fuzz_plan(42, 80)]
        second = [action.to_dict() for action in generate_fuzz_plan(42, 80)]
        other = [action.to_dict() for action in generate_fuzz_plan(43, 80)]
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)

    def test_generated_actions_use_only_catalog_names(self) -> None:
        actions = generate_fuzz_plan(7, 500)
        self.assertEqual(len(actions), 500)
        names = {action.name for action in actions}
        self.assertTrue(names.issubset(set(FUZZ_ACTION_TITLES)))
        self.assertEqual(names, set(FUZZ_ACTION_TITLES))
        with self.assertRaises(ValueError):
            generate_fuzz_plan(1, -1)

    def test_tail_action_log_keeps_at_most_limit_entries(self) -> None:
        entries = [{"step": index, "action": "search"} for index in range(1, 51)]
        tail = tail_action_log(entries)
        self.assertEqual(len(tail), REPRO_LOG_TAIL_LIMIT)
        self.assertEqual(tail[0]["step"], 21)
        self.assertEqual(tail[-1]["step"], 50)


class FuzzReproTests(unittest.TestCase):
    """예외나 규칙 위반 시 repro_<seed>.json에 시드와 직전 30단계를 남기는지 검증"""

    def test_exception_writes_repro_with_seed_count_detail_and_last_30_entries(self) -> None:
        def apply_action(action: FuzzAction, step_index: int) -> None:
            if step_index == 45:
                raise RuntimeError("forced failure")

        with tempfile.TemporaryDirectory() as tmp:
            outcome = run_fuzz_plan(
                seed=7,
                steps=50,
                apply_action=apply_action,
                collect_findings=lambda _action, _step: [],
                out_dir=tmp,
            )
            self.assertTrue(outcome.failed)
            self.assertEqual(outcome.executed_steps, 45)
            self.assertEqual(os.path.basename(outcome.repro_path), "repro_7.json")
            self.assertTrue(os.path.isfile(outcome.repro_path))
            with open(outcome.repro_path, encoding="utf-8") as handle:
                payload = json.load(handle)
            self.assertEqual(payload["seed"], 7)
            self.assertEqual(payload["step_count"], 45)
            self.assertEqual(payload["failed_step"], 45)
            self.assertIn("forced failure", payload["failure_detail"])
            self.assertEqual(len(payload["action_log"]), 30)
            self.assertEqual(payload["action_log"], outcome.action_log[-30:])
            self.assertEqual(payload["action_log"][0]["step"], 16)
            self.assertEqual(payload["action_log"][-1]["step"], 45)
            self.assertFalse(payload["action_log"][-1]["ok"])

    def test_rule_violation_writes_repro_and_records_finding(self) -> None:
        def collect_findings(_action: FuzzAction, step_index: int) -> list[Finding]:
            if step_index == 5:
                return [
                    Finding(
                        rule_id="R2_TEST",
                        severity="error",
                        detail="overlap found",
                        scenario="FUZZ",
                        step="step_5",
                    )
                ]
            return []

        with tempfile.TemporaryDirectory() as tmp:
            outcome = run_fuzz_plan(
                seed=9,
                steps=12,
                apply_action=lambda _action, _step: None,
                collect_findings=collect_findings,
                out_dir=tmp,
            )
            self.assertTrue(outcome.failed)
            self.assertEqual(outcome.executed_steps, 5)
            self.assertEqual(len(outcome.findings), 1)
            self.assertIn("overlap found", outcome.failure_detail)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "repro_9.json")))

    def test_clean_plan_reports_no_failure_and_zero_steps_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clean = run_fuzz_plan(
                seed=3,
                steps=10,
                apply_action=lambda _action, _step: None,
                collect_findings=lambda _action, _step: [],
                out_dir=tmp,
            )
            self.assertFalse(clean.failed)
            self.assertEqual(clean.executed_steps, 10)
            self.assertEqual(clean.repro_path, "")
            empty = run_fuzz_plan(
                seed=3,
                steps=0,
                apply_action=lambda _action, _step: None,
                collect_findings=lambda _action, _step: [],
                out_dir=tmp,
            )
            self.assertFalse(empty.failed)
            self.assertEqual(empty.executed_steps, 0)

    def test_warning_and_baseline_error_do_not_stop_fuzz_while_new_error_stops(self) -> None:
        baseline_err = Finding(
            rule_id="R1_TEXT_CLIPPING",
            severity="error",
            detail="preexisting clip",
            widget_class="QLabel",
            path="MainWindow/QLabel",
        )
        warning_item = Finding(
            rule_id="R5_RUNTIME_STALL",
            severity="warning",
            detail="stall warning",
            scenario="FUZZ",
        )
        with tempfile.TemporaryDirectory() as tmp:
            outcome = run_fuzz_plan(
                seed=11,
                steps=8,
                apply_action=lambda _action, _step: None,
                collect_findings=lambda _action, _step: [baseline_err, warning_item],
                out_dir=tmp,
                baseline_findings=[baseline_err],
                condition="dark_pt10_900x600",
                repro_metadata={"mode": "fuzz", "theme": "dark", "font_pt": 10, "size": "900x600"},
            )
            self.assertFalse(outcome.failed)
            self.assertEqual(outcome.executed_steps, 8)
            self.assertEqual(outcome.repro_path, "")
            self.assertEqual(len(outcome.findings), 8)
            self.assertTrue(all(item["severity"] == "warning" for item in outcome.findings))
            self.assertTrue(all(item["condition"] == "dark_pt10_900x600" for item in outcome.findings))

            def with_new_error(_action: FuzzAction, step_index: int) -> list[Finding]:
                if step_index == 4:
                    return [
                        baseline_err,
                        Finding(
                            rule_id="R2_SIBLING_OVERLAP",
                            severity="error",
                            detail="new overlap",
                            widget_class="QWidget",
                            path="MainWindow/QWidget",
                        ),
                    ]
                return [baseline_err, warning_item]

            stopped = run_fuzz_plan(
                seed=11,
                steps=8,
                apply_action=lambda _action, _step: None,
                collect_findings=with_new_error,
                out_dir=tmp,
                baseline_findings=[baseline_err],
                condition="light_pt13_900x600",
                repro_metadata={"mode": "fuzz", "theme": "light", "font_pt": 13, "size": "900x600"},
            )
            self.assertTrue(stopped.failed)
            self.assertEqual(stopped.executed_steps, 4)
            self.assertEqual(os.path.basename(stopped.repro_path), "repro_light_pt13_900x600_seed11.json")
            with open(stopped.repro_path, encoding="utf-8") as handle:
                repro = json.load(handle)
            self.assertEqual(repro["condition"], "light_pt13_900x600")
            self.assertEqual(repro["mode"], "fuzz")
            self.assertEqual(repro["theme"], "light")
            self.assertEqual(repro["font_pt"], 13)
            self.assertEqual(repro["size"], "900x600")


if __name__ == "__main__":
    unittest.main(verbosity=2)

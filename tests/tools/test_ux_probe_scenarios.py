"""실화면 UX 탐색 시나리오 등록부가 UC-01..UC-24와 정기 리뷰 2건을 덮는지 검증"""

from __future__ import annotations

import os
import pathlib
import unittest
from unittest.mock import Mock, call, patch

from scripts.ux_probe_scenarios import (
    UnsupportedScreenError,
    build_scenario_registry,
    filter_scenarios,
    scenario_ids,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


class ScenarioRegistryTests(unittest.TestCase):
    """등록부 범위, 정기 리뷰 항목, 단계 메타데이터, 데스크톱 캡처 API 미사용 검증"""

    def test_manual_target_menu_selects_a_video_before_opening(self) -> None:
        spec = filter_scenarios(build_scenario_registry(), only="UC-13")[0]
        ctx = Mock()
        with (
            patch("scripts.ux_probe_scenarios._select_first_row", ctx.select_video),
            patch("scripts.ux_probe_scenarios._popup_menu_esc", ctx.open_menu),
        ):
            spec.steps[0].handler(ctx)
        self.assertEqual(ctx.mock_calls[0], call.select_video(ctx))
        self.assertEqual(ctx.mock_calls[-1][0], "open_menu")

    def test_crop_step_captures_separate_overlay_windows(self) -> None:
        spec = filter_scenarios(build_scenario_registry(), only="UC-15")[0]
        step = next(step for step in spec.steps if step.step_id == "preview_crop")
        ctx = Mock()
        overlay, hud = Mock(), Mock()
        with (
            patch("scripts.ux_probe_scenarios._find_visible_preview") as find_preview,
            patch("scripts.ux_probe_scenarios.send_key_to_window"),
            patch("scripts.ux_probe_scenarios._settle"),
        ):
            find_preview.return_value.findChild.side_effect = [overlay, hud]
            step.handler(ctx)
        self.assertEqual(ctx.capture.call_args_list, [call("CropOverlay", overlay), call("CropEditHud", hud)])

    def test_registry_covers_all_use_cases_and_two_review_items(self) -> None:
        registry = build_scenario_registry()
        ids = scenario_ids()
        expected_ucs = {f"UC-{index:02d}" for index in range(1, 25)}
        self.assertTrue(expected_ucs.issubset(set(ids)))
        self.assertEqual(len(set(ids)), len(ids))
        review_specs = [spec for spec in registry if spec.kind == "review"]
        self.assertGreaterEqual(len(review_specs), 2)
        review_text = " ".join(spec.title for spec in review_specs)
        self.assertIn("menu_base.py", review_text)
        self.assertIn("glDeleteTextures", review_text)
        self.assertIn("REVIEW-MENU-13PT", ids)
        self.assertIn("REVIEW-GL-DELETE-TEXTURES", ids)
        for spec in registry:
            self.assertTrue(spec.steps, f"{spec.scenario_id}: 단계가 없음")
            self.assertEqual(len(spec.step_ids), len(set(spec.step_ids)), f"{spec.scenario_id}: 중복 단계")
            for step in spec.steps:
                self.assertTrue(step.title.strip())
                self.assertTrue(callable(step.handler))

    def test_filter_scenarios_narrows_by_id_and_review_mode(self) -> None:
        registry = build_scenario_registry()
        selected = filter_scenarios(registry, only="UC-06,UC-21")
        self.assertEqual([spec.scenario_id for spec in selected], ["UC-06", "UC-21"])
        reviews = filter_scenarios(registry, mode="review")
        self.assertTrue(reviews)
        self.assertTrue(all(spec.kind == "review" for spec in reviews))
        scenarios_only = filter_scenarios(registry, mode="scenario")
        self.assertEqual(len(scenarios_only), 24)
        self.assertTrue(all(spec.kind == "scenario" for spec in scenarios_only))
        self.assertEqual(filter_scenarios(registry, only="NOT-A-SCENARIO"), [])
        uc05 = next(spec for spec in registry if spec.scenario_id == "UC-05")
        self.assertIn("crash_notice_bar", uc05.step_ids)
        uc20 = next(spec for spec in registry if spec.scenario_id == "UC-20")
        self.assertIn("resume_dialog", uc20.step_ids)

    def test_scenario_and_probe_sources_do_not_use_desktop_capture_apis(self) -> None:
        forbidden = ("grabWindow", "grabScreen", "QScreen", "screenshot")
        script_dir = REPO_ROOT / "scripts"
        files = sorted(script_dir.glob("ux_probe*.py"))
        self.assertGreaterEqual(len(files), 4)
        combined = ""
        for path in files:
            text = path.read_text(encoding="utf-8")
            combined += text
            for token in forbidden:
                self.assertNotIn(token, text, f"{path.name}: 금지 캡처 API 토큰 {token}")
        self.assertIn("QWidget.grab()", (script_dir / "ux_probe_scenarios.py").read_text(encoding="utf-8"))
        self.assertIn(".grab()", combined)

    def test_unsupported_screen_error_is_runtime_error_subclass(self) -> None:
        error = UnsupportedScreenError("missing")
        self.assertIsInstance(error, RuntimeError)
        self.assertTrue(os.path.isdir(str(REPO_ROOT)))


if __name__ == "__main__":
    unittest.main(verbosity=2)

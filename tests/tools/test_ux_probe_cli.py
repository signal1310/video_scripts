"""실화면 UX 탐색 CLI 인자, 조건 행렬, 저장소 안 --out 거부 단위 테스트"""

from __future__ import annotations

import os
import tempfile
import unittest

from scripts.ux_probe import (
    DEFAULT_FUZZ_STEPS,
    DEFAULT_SEED,
    build_condition_matrix,
    build_parser,
    exit_code,
    parse_font_pts,
    parse_sizes,
    parse_theme_option,
)
from scripts.ux_probe_sandbox import validate_out_dir

from tests._repo_root import REPO_ROOT


class ProbeCliTests(unittest.TestCase):
    """CLI 기본값, 좁히기 옵션, 조건 조합 행렬 검증"""

    def test_parser_defaults_cover_full_condition_matrix(self) -> None:
        args = build_parser().parse_args([])
        self.assertIsNone(args.out)
        self.assertEqual(args.mode, "all")
        self.assertEqual(args.steps, DEFAULT_FUZZ_STEPS)
        self.assertEqual(args.steps, 150)
        self.assertEqual(args.seed, DEFAULT_SEED)
        themes = parse_theme_option(args.theme)
        font_pts = parse_font_pts(args.font_pt)
        sizes = parse_sizes(args.size)
        self.assertEqual(themes, ("dark", "light"))
        self.assertEqual(font_pts, (10, 13))
        self.assertEqual([size.label for size in sizes], ["900x600", "1280x800", "maximized"])
        matrix = build_condition_matrix(themes, font_pts, sizes)
        self.assertEqual(len(matrix), 12)
        self.assertIn("dark_pt13_900x600", [condition.label for condition in matrix])

    def test_options_narrow_theme_font_and_size(self) -> None:
        args = build_parser().parse_args(
            [
                "--mode",
                "scenario",
                "--scenario",
                "UC-06,UC-21",
                "--seed",
                "42",
                "--steps",
                "30",
                "--theme",
                "light",
                "--font-pt",
                "13",
                "--size",
                "900x600",
            ]
        )
        self.assertEqual(args.mode, "scenario")
        self.assertEqual(args.scenario, "UC-06,UC-21")
        self.assertEqual(args.seed, 42)
        self.assertEqual(args.steps, 30)
        self.assertEqual(parse_theme_option(args.theme), ("light",))
        self.assertEqual(parse_font_pts(args.font_pt), (13,))
        self.assertEqual([size.label for size in parse_sizes(args.size)], ["900x600"])

    def test_invalid_option_values_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            parse_theme_option("system")
        with self.assertRaises(ValueError):
            parse_font_pts("abc")
        with self.assertRaises(ValueError):
            parse_font_pts("100")
        with self.assertRaises(ValueError):
            parse_sizes("100x100")
        with self.assertRaises(ValueError):
            parse_sizes("wide")

    def test_out_dir_inside_repository_is_rejected_and_temp_out_is_allowed(self) -> None:
        with self.assertRaises(ValueError):
            validate_out_dir(str(REPO_ROOT / "ux_probe_out_rejected"), str(REPO_ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            out = validate_out_dir(os.path.join(tmp, "allowed_out"), str(REPO_ROOT))
            self.assertTrue(os.path.isdir(out))

    def test_exit_code_ignores_info_findings_only(self) -> None:
        info = {"severity": "info"}
        self.assertEqual(exit_code([], []), 0)
        self.assertEqual(exit_code([info], []), 0)
        self.assertEqual(exit_code([info, {"severity": "warning"}], []), 1)
        self.assertEqual(exit_code([info], ["boom"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

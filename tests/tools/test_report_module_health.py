import contextlib
import io
import pathlib
import tempfile
import unittest
from unittest import mock

from scripts import verify_module_size
from scripts.report_module_health import (
    BULK_COMMIT_FILES,
    SECTION_TITLES,
    GitHotspot,
    build_class_shapes,
    build_demeter_chains,
    build_fan_out,
    build_git_hotspots,
    build_private_access,
    collect_fan_out,
    collect_private_access,
    count_branches,
    count_long_attribute_chains,
    main,
    parse_git_history,
    read_git_history,
    read_sources,
    render_report,
)

_EMPTY_SRC = ""


def _hub_source(count: int) -> str:
    return "\n".join(f"import src.core.mod{index} as mod{index}" for index in range(count))


class TestReportModuleHealth(unittest.TestCase):
    """모듈 건강 리포트 순수 함수와 CLI 출력 단위 테스트"""

    def test_read_sources_returns_relative_posix_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "src" / "core").mkdir(parents=True)
            (root / "src" / "core" / "a.py").write_text("x = 1\n", encoding="utf-8")
            (root / "src" / "core" / "__pycache__").mkdir()
            (root / "src" / "core" / "__pycache__" / "a.py").write_text("", encoding="utf-8")

            sources = read_sources(root, "src")

            self.assertEqual(list(sources), ["src/core/a.py"])
            self.assertEqual(read_sources(root, "tests"), {})

    def test_parse_git_history_counts_src_python_files_and_skips_bulk_commits(self) -> None:
        bulk_paths = "\n".join(f"src/core/moved{index}.py" for index in range(BULK_COMMIT_FILES + 1))
        log_text = (
            "commit aaa\nsrc/core/a.py\nREADME.md\n\n"
            "commit bbb\nsrc/core/a.py\nsrc/core/b.py\n\n"
            f"commit ccc\n{bulk_paths}\n"
        )

        counts = parse_git_history(log_text)

        self.assertEqual(counts, {"src/core/a.py": 2, "src/core/b.py": 1})

    def test_bulk_cutoff_keeps_exactly_threshold_files_and_drops_one_more(self) -> None:
        kept_paths = "\n".join(f"src/core/kept{index}.py" for index in range(BULK_COMMIT_FILES))
        dropped_paths = "\n".join(f"src/core/dropped{index}.py" for index in range(BULK_COMMIT_FILES + 1))

        kept = parse_git_history(f"commit aaa\n{kept_paths}\n")
        dropped = parse_git_history(f"commit bbb\n{dropped_paths}\n")

        self.assertEqual(len(kept), BULK_COMMIT_FILES)
        self.assertEqual(dropped, {})

    def test_count_branches_sums_mccabe_like_nodes(self) -> None:
        source = (
            "def f(value):\n"
            "    if value:\n"
            "        return 1\n"
            "    for item in value:\n"
            "        if item:\n"
            "            return 2\n"
            "    return 0\n"
        )

        self.assertEqual(count_branches(source), 3)
        self.assertEqual(count_branches("def broken(:\n"), 0)

    def test_build_git_hotspots_multiplies_commits_by_complexity(self) -> None:
        hotspots = build_git_hotspots(
            {"src/core/hot.py": 5, "src/core/cold.py": 1, "src/core/gone.py": 2},
            {"src/core/hot.py": 7, "src/core/cold.py": 2},
        )

        self.assertEqual([item.path for item in hotspots], ["src/core/hot.py", "src/core/cold.py"])
        self.assertEqual(GitHotspot(path="x", commits=2, complexity=3).score, 6)

    def test_fan_out_reports_modules_at_or_above_threshold(self) -> None:
        sources = {"src/core/__init__.py": "", "src/core/hub.py": _hub_source(25)}
        sources["src/core/small.py"] = "import src.core.mod0\n"
        sources.update({f"src/core/mod{index}.py": _EMPTY_SRC for index in range(25)})

        paths = [path for path, _count in build_fan_out(sources)]

        self.assertIn("src/core/hub.py", paths)
        self.assertNotIn("src/core/small.py", paths)
        self.assertEqual(dict(build_fan_out(sources))["src/core/hub.py"], 25)
        text = "\n".join(render_report([], build_fan_out(sources), [], [], []))
        self.assertIn("src/core/hub.py", text)
        self.assertNotIn("src/core/small.py", text)

    def test_fan_out_resolves_relative_imports(self) -> None:
        sources = {
            "src/core/__init__.py": "from . import mod0\n",
            "src/core/mod0.py": "",
            "src/core/rel.py": "from . import mod0\n",
        }

        fan_out = collect_fan_out(sources)

        self.assertEqual(fan_out["src/core/__init__.py"], 1)
        self.assertEqual(fan_out["src/core/rel.py"], 2)

    def test_relative_import_fan_out_matches_module_size_importer_graph(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "src" / "core").mkdir(parents=True)
            (root / "src" / "__init__.py").write_text("", encoding="utf-8")
            (root / "src" / "core" / "__init__.py").write_text("", encoding="utf-8")
            (root / "src" / "core" / "mod0.py").write_text("helper = 1\n", encoding="utf-8")
            (root / "src" / "core" / "rel.py").write_text("from .mod0 import helper\n", encoding="utf-8")
            (root / "src" / "core" / "other.py").write_text("from .mod0 import helper\n", encoding="utf-8")

            fan_out = collect_fan_out(read_sources(root, "src"))
            importers = verify_module_size.collect_src_importers(root)

        expected: dict[str, int] = dict.fromkeys(fan_out, 0)
        for callers in importers.values():
            for caller in callers:
                expected[caller] += 1

        self.assertEqual(fan_out, expected)
        self.assertEqual(fan_out["src/core/rel.py"], 1)

    def test_class_shape_reports_long_classes_and_field_heavy_init(self) -> None:
        many_methods = "\n".join(f"    def method{index}(self):\n        pass" for index in range(50))
        many_fields = "\n".join(f"        self.field{index} = {index}" for index in range(25))
        source = (
            "class Wide:\n"
            f"{many_methods}\n"
            "\n"
            "class Fields:\n"
            "    def __init__(self):\n"
            f"{many_fields}\n"
            "\n"
            "class Small:\n"
            "    def run(self):\n"
            "        pass\n"
        )

        shapes = build_class_shapes({"src/gui/wide.py": source})

        self.assertEqual([shape.name for shape in shapes], ["Wide", "Fields"])
        by_name = {shape.name: shape for shape in shapes}
        self.assertEqual(by_name["Wide"].methods, 50)
        self.assertEqual(by_name["Fields"].init_fields, 25)
        self.assertNotIn("Small", by_name)
        text = "\n".join(render_report([], [], build_class_shapes({"src/gui/wide.py": source}), [], []))
        self.assertIn("src/gui/wide.py  Wide", text)

    def test_attribute_chain_length_and_long_chain_count(self) -> None:
        chain = "class A:\n    def f(self):\n        return self.a.b.c.d\n"

        self.assertEqual(count_long_attribute_chains(chain), 1)
        self.assertEqual(count_long_attribute_chains("x = self.a.b\n"), 0)
        rows = build_demeter_chains({"src/core/chain.py": chain, "src/core/flat.py": "x = 1\n"})
        self.assertEqual(rows, [("src/core/chain.py", 1)])
        text = "\n".join(render_report([], [], [], rows, []))
        self.assertIn("1  src/core/chain.py", text)

    def test_private_access_groups_by_matching_src_module(self) -> None:
        src_sources = {
            "src/core/widget_store.py": "class WidgetStore:\n    pass\n",
            "src/core/obj_store.py": "class ObjStore:\n    pass\n",
            "src/gui/panel.py": "class Panel:\n    pass\n",
        }
        tests_sources = {
            "tests/core/test_widget.py": (
                "def test_private():\n"
                "    widget = object()\n"
                "    widget._hidden()\n"
                "    obj._private()\n"
                "    make_widget()._factory_private()\n"
                "    self._not_counted()\n"
                "    self.helper._nested()\n"
                "    panel._drawn()\n"
                "    other._untracked()\n"
            )
        }

        rows = dict(build_private_access(tests_sources, src_sources))

        self.assertEqual(rows["src/core/widget_store.py"], 2)
        self.assertEqual(rows["src/core/obj_store.py"], 1)
        self.assertEqual(rows["src/gui/panel.py"], 1)
        self.assertEqual(rows["(미매핑)"], 2)
        self.assertNotIn("self", rows)
        text = "\n".join(render_report([], [], [], [], list(rows.items())))
        self.assertIn("src/core/obj_store.py", text)

    def test_private_access_skips_dunder_and_syntax_errors(self) -> None:
        src_sources = {"src/core/widget_store.py": ""}
        tests_sources = {"tests/test_broken.py": "def broken(:\n"}

        self.assertEqual(collect_private_access(tests_sources, src_sources), {})
        counts = collect_private_access(
            {"tests/test_ok.py": "widget = object()\nwidget.__dict__\n"},
            src_sources,
        )
        self.assertEqual(counts, {})

    def test_render_report_prints_five_sections_in_order(self) -> None:
        lines = render_report([], [], [], [], [], git_note="(git 로그를 읽지 못했습니다)")
        text = "\n".join(lines)

        positions = [text.index(title) for title in SECTION_TITLES]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("(없음)", text)
        self.assertIn("(git 로그를 읽지 못했습니다)", text)

    def test_main_returns_zero_and_prints_all_sections_on_empty_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = main(argv=[], repo_root=pathlib.Path(tmp))

        text = output.getvalue()
        self.assertEqual(result, 0)
        for title in SECTION_TITLES:
            self.assertIn(f"## {title}", text)

    def test_read_git_history_returns_none_when_git_is_missing(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch(
                "scripts.report_module_health.subprocess.run",
                side_effect=FileNotFoundError("git"),
            ),
        ):
            self.assertIsNone(read_git_history(pathlib.Path(tmp)))

    def test_main_prints_git_note_when_git_is_missing(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch(
                "scripts.report_module_health.subprocess.run",
                side_effect=FileNotFoundError("git"),
            ),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            result = main(argv=[], repo_root=pathlib.Path(tmp))

        self.assertEqual(result, 0)
        self.assertIn("(git 로그를 읽지 못했습니다)", output.getvalue())


if __name__ == "__main__":
    unittest.main()


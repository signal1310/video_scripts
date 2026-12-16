"""타깃 테스트 선택 모듈의 경로 규칙, import 역추적, 빈 목록과 CLI 출력을 합성 트리에서 검증"""

import contextlib
import io
import pathlib
import tempfile
import unittest
from unittest import mock

from scripts.check_targets import (
    ARCHITECTURE_TEST_MODULE,
    build_import_graph,
    import_base,
    imported_names,
    is_test_module,
    main,
    mirror_test_relative,
    module_name,
    python_sources,
    relative_repo_path,
    selecting_tests,
    targets_for_changes,
    test_module_name,
)

# - 실제 저장소를 읽지 않도록 규칙마다 필요한 최소 합성 패키지 트리를 임시 폴더에 만듦
_FILES: dict[str, str] = {
    "src/__init__.py": "",
    "src/pkg/__init__.py": "",
    "src/pkg/widget.py": "WIDGET = 'widget'\n",
    "src/pkg/deep/__init__.py": "",
    "src/pkg/deep/engine.py": "ENGINE = 'engine'\n",
    "src/util.py": "UTIL = 'util'\n",
    "scripts/__init__.py": "",
    "scripts/tool.py": "TOOL = 'tool'\n",
    "scripts/hooks/__init__.py": "",
    "scripts/hooks/command_guard.py": "GUARD = 'guard'\n",
    "tests/__init__.py": "",
    "tests/_helper.py": "from src.pkg.deep.engine import ENGINE\n\n\ndef helper():\n    return ENGINE\n",
    "tests/pkg/__init__.py": "",
    "tests/pkg/test_widget.py": "from .._helper import helper\nfrom src.pkg.widget import WIDGET\n",
    "tests/test_engine_flow.py": "from tests._helper import helper\n",
    "tests/tools/__init__.py": "",
    "tests/tools/test_tool.py": "import scripts.tool\n",
    "tests/tools/test_command_guard.py": "import subprocess\n",
    "tests/tools/test_architecture.py": "",
}


def _build_tree(base: pathlib.Path, files: dict[str, str] | None = None) -> pathlib.Path:
    """임시 폴더에 합성 소스 트리를 만들고 루트 경로를 반환"""
    for relative, text in (files or _FILES).items():
        path = base / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return base


class _TempTreeTestCase(unittest.TestCase):
    """테스트마다 새 임시 루트를 만드는 기반. 저장소 파일과 `data/`를 읽지 않음"""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = _build_tree(pathlib.Path(self._temp.name))


class TestPathRules(_TempTreeTestCase):
    def test_changed_test_module_selects_itself(self) -> None:
        self.assertEqual(targets_for_changes(self.root, ["tests/pkg/test_widget.py"]), ["tests.pkg.test_widget"])

    def test_src_module_selects_mirror_and_architecture(self) -> None:
        self.assertEqual(
            targets_for_changes(self.root, ["src/pkg/widget.py"]),
            ["tests.pkg.test_widget", ARCHITECTURE_TEST_MODULE],
        )

    def test_scripts_module_selects_tools_mirror(self) -> None:
        self.assertEqual(targets_for_changes(self.root, ["scripts/tool.py"]), ["tests.tools.test_tool"])

    def test_nested_scripts_module_selects_tools_mirror(self) -> None:
        self.assertEqual(
            targets_for_changes(self.root, ["scripts/hooks/command_guard.py"]),
            ["tests.tools.test_command_guard"],
        )

    def test_deleted_test_path_selects_nothing(self) -> None:
        self.assertEqual(targets_for_changes(self.root, ["tests/pkg/test_gone.py"]), [])

    def test_missing_mirror_selects_only_architecture(self) -> None:
        self.assertEqual(targets_for_changes(self.root, ["src/util.py"]), [ARCHITECTURE_TEST_MODULE])

    def test_non_python_changes_select_nothing(self) -> None:
        changed = ["docs/user_guide.md", "scripts/hygiene_rules.json", "scripts/check.ps1"]
        self.assertEqual(targets_for_changes(self.root, changed), [])

    def test_non_python_src_change_selects_architecture(self) -> None:
        self.assertEqual(
            targets_for_changes(self.root, ["src/gui/assets/icons/check-dark.svg"]),
            [ARCHITECTURE_TEST_MODULE],
        )

    def test_non_python_changes_skip_import_graph(self) -> None:
        with mock.patch("scripts.check_targets.build_import_graph") as build:
            self.assertEqual(targets_for_changes(self.root, ["docs/user_guide.md"]), [])
        build.assert_not_called()

    def test_absolute_and_backslash_paths_select_same_modules(self) -> None:
        absolute = str(self.root / "src" / "pkg" / "widget.py")
        changed = ["src\\pkg\\widget.py", absolute, "./src/pkg/widget.py"]
        self.assertEqual(
            targets_for_changes(self.root, changed),
            ["tests.pkg.test_widget", ARCHITECTURE_TEST_MODULE],
        )

    def test_empty_change_list_selects_nothing(self) -> None:
        self.assertEqual(targets_for_changes(self.root, []), [])

    def test_path_outside_root_selects_nothing(self) -> None:
        outside = str(self.root.parent / "outside.py")
        self.assertEqual(targets_for_changes(self.root, [outside]), [])

    def test_package_change_reaches_submodule_importers(self) -> None:
        self.assertEqual(
            targets_for_changes(self.root, ["src/pkg/__init__.py"]),
            ["tests.pkg.test_widget", "tests.test_engine_flow", ARCHITECTURE_TEST_MODULE],
        )


class TestImportReach(_TempTreeTestCase):
    def test_transitive_reach_through_test_helper(self) -> None:
        selected = targets_for_changes(self.root, ["src/pkg/deep/engine.py"])
        self.assertEqual(
            selected,
            ["tests.pkg.test_widget", "tests.test_engine_flow", ARCHITECTURE_TEST_MODULE],
        )

    def test_from_import_counts_base_module(self) -> None:
        self.assertIn("src.pkg.widget", imported_names("from src.pkg.widget import WIDGET\n", "tests.x", False))

    def test_relative_import_resolves_from_package(self) -> None:
        self.assertEqual(imported_names("from .._helper import helper\n", "tests.pkg.test_widget", False), {
            "tests._helper",
            "tests._helper.helper",
        })

    def test_relative_import_beyond_root_is_dropped(self) -> None:
        self.assertIsNone(import_base("src", False, 2, None))
        self.assertEqual(import_base("src.pkg", True, 2, None), "src")

    def test_package_flag_keeps_own_package(self) -> None:
        self.assertEqual(imported_names("from . import widget\n", "src.pkg", True), {
            "src.pkg",
            "src.pkg.widget",
        })

    def test_syntax_error_source_has_no_imports(self) -> None:
        self.assertEqual(imported_names("def broken(:\n", "tests.broken", False), set())

    def test_graph_edge_to_changed_module(self) -> None:
        graph = build_import_graph(self.root)
        self.assertEqual(graph["tests._helper"], {"src.pkg.deep.engine"})

    def test_selecting_tests_requires_test_module_names(self) -> None:
        graph = {"tests.test_a": {"src.x"}, "tests._helper": {"src.x"}, "src.y": {"src.x"}}
        self.assertEqual(selecting_tests(graph, ["src.x"]), {"tests.test_a"})

    def test_test_module_name_filter(self) -> None:
        self.assertTrue(is_test_module("tests.tools.test_architecture"))
        self.assertFalse(is_test_module("tests.tools._doc_helpers"))
        self.assertFalse(is_test_module("src.tests.test_x"))


class TestPathHelpers(_TempTreeTestCase):
    def test_module_name_handles_package_and_non_python(self) -> None:
        self.assertEqual(module_name("src/pkg/__init__.py"), "src.pkg")
        self.assertEqual(module_name("src/pkg/widget.py"), "src.pkg.widget")
        self.assertIsNone(module_name("docs/user_guide.md"))

    def test_test_module_name_rejects_helpers_and_src(self) -> None:
        self.assertEqual(test_module_name("tests/pkg/test_widget.py"), "tests.pkg.test_widget")
        self.assertIsNone(test_module_name("tests/_helper.py"))
        self.assertIsNone(test_module_name("src/test_widget.py"))

    def test_mirror_test_relative_rules(self) -> None:
        self.assertEqual(mirror_test_relative("src/pkg/deep/engine.py"), "tests/pkg/deep/test_engine.py")
        self.assertEqual(mirror_test_relative("scripts/tool.py"), "tests/tools/test_tool.py")
        self.assertEqual(
            mirror_test_relative("scripts/hooks/command_guard.py"),
            "tests/tools/test_command_guard.py",
        )
        self.assertIsNone(mirror_test_relative("tests/test_tool.py"))
        self.assertIsNone(mirror_test_relative("scripts/hygiene_rules.json"))

    def test_relative_repo_path_outside_root(self) -> None:
        self.assertEqual(relative_repo_path(self.root, "src/pkg/widget.py"), "src/pkg/widget.py")
        self.assertIsNone(relative_repo_path(self.root, str(self.root.parent / "outside.py")))

    def test_python_sources_skips_cache_directories(self) -> None:
        cache_dir = self.root / "tests" / "__pycache__"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "stale.py").write_text("STALE = 1\n", encoding="utf-8")
        sources = python_sources(self.root)
        self.assertIn("tests.tools.test_tool", sources)
        self.assertFalse(any("__pycache__" in path.as_posix() for path in sources.values()))


class TestCli(_TempTreeTestCase):
    def test_cli_prints_modules_one_per_line(self) -> None:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(["--root", str(self.root), "src/pkg/widget.py", "docs/user_guide.md"])
        self.assertEqual(code, 0)
        self.assertEqual(buffer.getvalue().splitlines(), ["tests.pkg.test_widget", ARCHITECTURE_TEST_MODULE])

    def test_cli_without_changes_prints_nothing(self) -> None:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(["--root", str(self.root)])
        self.assertEqual(code, 0)
        self.assertEqual(buffer.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

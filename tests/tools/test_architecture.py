"""계층 간 임포트 방향과 PyQt6 경계 검증"""

import ast
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests._repo_root import REPO_ROOT as _REPO_ROOT
from tests.tools._meta_manifest import load_meta_docs, path_for_role

_SRC = _REPO_ROOT / "src"
_META_DOCS = load_meta_docs(_REPO_ROOT)
_ARCHITECTURE_PATH = _REPO_ROOT / path_for_role(_META_DOCS, "architecture")

# 계층별 임포트 허용 대상: gui -> service -> core 단방향, core는 자기 계층만 참조
_ALLOWED_TARGETS: dict[str, frozenset[str]] = {
    "core": frozenset({"core"}),
    "service": frozenset({"core", "service"}),
    "gui": frozenset({"core", "service", "gui"}),
}

# - 자식 인터프리터가 임포트 중 잠금이나 IO에서 멈춰도 테스트가 매달리지 않도록 두는 상한.
#   샤드 제한 시간(300초)보다 훨씬 짧아 매달림이 명확한 실패 메시지로 먼저 드러남
_CHILD_TIMEOUT_SEC: int = 120
# - 실패 메시지에 붙이는 자식 출력 꼬리 길이. 원인 단서는 남기고 메시지는 짧게 유지
_CHILD_OUTPUT_TAIL_CHARS: int = 1000


def _imported_modules(path: pathlib.Path) -> set[str]:
    """파일이 절대 경로로 임포트하는 `src` 모듈 이름 집합"""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return {name for name in modules if name.split(".")[0] == "src"}


def _imported_layers(path: pathlib.Path) -> set[str]:
    """파일이 절대 경로로 임포트하는 src 하위 계층 이름 집합"""
    return {name.split(".")[1] for name in _imported_modules(path) if "." in name}


def _module_name(path: pathlib.Path) -> str:
    """`src/` 기준 파일의 점 경로 모듈 이름"""
    return ".".join(["src", *path.relative_to(_SRC).with_suffix("").parts])


def _import_base(package: list[str], node: ast.ImportFrom) -> str | None:
    """`ImportFrom` 노드를 임포트하는 파일 기준 절대 모듈 경로로 변환"""
    if node.level == 0:
        return node.module
    keep = len(package) - (node.level - 1)
    if keep < 0:
        return None
    base_parts = [*package[:keep]]
    if node.module:
        base_parts.extend(node.module.split("."))
    return ".".join(base_parts)


def _cycle_imported_modules(path: pathlib.Path) -> set[str]:
    """순환 그래프용 임포트 모듈 집합

    - 상대 임포트를 임포트하는 파일 기준으로 풀고, `from src.<계층> import <이름>`의 이름도
      `src.<계층>.<이름>` 모듈로 펼쳐 하위 패키지 참조를 빠뜨리지 않음
    """
    # - `__init__.py`의 상대 임포트 기준은 파일이 든 패키지 디렉터리이므로 마지막 조각을 늘 뺌
    package = _module_name(path).split(".")[:-1]
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _import_base(package, node)
            if base is None:
                continue
            modules.add(base)
            modules.update(f"{base}.{alias.name}" for alias in node.names if alias.name != "*")
    return {name for name in modules if name.split(".")[0] == "src"}


def _subpackage_of(module: str) -> str | None:
    """`src.<계층>.<하위 패키지>...` 모듈이 속한 하위 패키지 이름. 계층 바로 아래 모듈이면 None"""
    parts = module.split(".")
    if len(parts) >= 3 and (_SRC / parts[1] / parts[2] / "__init__.py").is_file():
        return parts[2]
    return None


def _subpackages(layer: str) -> list[pathlib.Path]:
    """계층 아래 하위 패키지 폴더 목록"""
    return sorted(p.parent for p in (_SRC / layer).glob("*/__init__.py"))


def _subpackage_import_graph(layer: str) -> dict[str, set[str]]:
    """`src/<계층>` 하위 패키지 사이의 임포트 방향 그래프. 같은 패키지 내부와 계층 직속 모듈 참조는 제외"""
    graph: dict[str, set[str]] = {}
    for package in _subpackages(layer):
        targets: set[str] = set()
        for path in package.glob("*.py"):
            for module in _cycle_imported_modules(path):
                target = _subpackage_of(module)
                if module.startswith(f"src.{layer}.") and target not in (None, package.name):
                    targets.add(target)
        graph[package.name] = targets
    return graph


def _find_cycle(graph: dict[str, set[str]]) -> list[str]:
    """방향 그래프의 순환 하나를 노드 목록으로 반환. 없으면 빈 목록"""
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> list[str]:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, set())):
            if state.get(nxt) == 1:
                return [*stack[stack.index(nxt):], nxt]
            if nxt not in state:
                found = visit(nxt)
                if found:
                    return found
        stack.pop()
        state[node] = 2
        return []

    for start in sorted(graph):
        if start not in state:
            found = visit(start)
            if found:
                return found
    return []


def _child_output_tail(output: str | bytes | None) -> str:
    """자식 프로세스 stdout/stderr 꼬리. 부분 출력은 바이트로 올 수 있어 함께 처리"""
    if output is None:
        return ""
    text = output.decode("utf-8", "replace") if isinstance(output, bytes) else output
    stripped = text.strip()
    if len(stripped) <= _CHILD_OUTPUT_TAIL_CHARS:
        return stripped
    return f"...{stripped[-_CHILD_OUTPUT_TAIL_CHARS:]}"


def _loaded_modules_after(statement: str) -> set[str]:
    """새 인터프리터에서 임포트 문을 실행한 뒤 로드된 모듈 이름 집합 반환

    - 자식이 임포트 중 잠금이나 IO에서 멈춰도 테스트가 매달리지 않도록 제한 시간을 둠
    - 실패와 시간 초과는 실행 문장과 자식 출력 꼬리를 담은 `AssertionError`로 올려 원인을 바로 보이게 함
    """
    code = f"import json, sys; {statement}; print(json.dumps(sorted(sys.modules)))"
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    try:
        out = subprocess.run(
            [sys.executable, "-c", code],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
            stdin=subprocess.DEVNULL,
            timeout=_CHILD_TIMEOUT_SEC,
            env=env,
        )
    except subprocess.TimeoutExpired as error:
        raise AssertionError(
            f"자식 프로세스가 제한 시간 {_CHILD_TIMEOUT_SEC}초를 넘겨 종료됨: {statement}\n"
            f"stdout:\n{_child_output_tail(error.stdout)}\n"
            f"stderr:\n{_child_output_tail(error.stderr)}"
        ) from error
    except subprocess.CalledProcessError as error:
        raise AssertionError(
            f"자식 프로세스가 종료 코드 {error.returncode}로 실패함: {statement}\n"
            f"stdout:\n{_child_output_tail(error.stdout)}\n"
            f"stderr:\n{_child_output_tail(error.stderr)}"
        ) from error
    return set(json.loads(out.stdout))


class TestLayerBoundaries(unittest.TestCase):
    """소스 파일의 임포트가 계층 방향 규칙을 지키는지 검증"""

    def test_static_imports_follow_layer_matrix(self) -> None:
        """core, service, gui 각 파일이 허용된 계층만 임포트함을 검증"""
        violations: list[str] = []
        for layer, allowed in _ALLOWED_TARGETS.items():
            for path in sorted((_SRC / layer).rglob("*.py")):
                forbidden = _imported_layers(path) - allowed
                if forbidden:
                    violations.append(f"{path.relative_to(_REPO_ROOT).as_posix()} -> {sorted(forbidden)}")
        self.assertEqual(violations, [])

    def test_every_source_package_has_a_layer_rule(self) -> None:
        """새 최상위 패키지가 생기면 계층 규칙에 등록하도록 강제"""
        packages = {p.name for p in _SRC.iterdir() if p.is_dir() and p.name != "__pycache__"}
        self.assertEqual(packages, set(_ALLOWED_TARGETS))


class TestPackageLayout(unittest.TestCase):
    """`AGENTS.md` 1절 디렉터리 규칙(영역 패키지 한 단계, 소유 영역 우선)과 테스트 미러 구조를 검증"""

    def test_source_packages_are_at_most_one_level_deep(self) -> None:
        """`src/<계층>/<패키지>/` 아래에 더 깊은 하위 패키지가 없음을 검증"""
        too_deep = sorted(
            path.relative_to(_REPO_ROOT).as_posix()
            for path in _SRC.rglob("*.py")
            if len(path.relative_to(_SRC).parts) > 3
        )
        self.assertEqual(too_deep, [])

    def test_architecture_package_list_matches_source(self) -> None:
        """ARCHITECTURE.md 원칙 2의 패키지 목록이 실제 하위 패키지와 일치함을 검증"""
        arch_text = _ARCHITECTURE_PATH.read_text(encoding="utf-8")
        package_line = next(line for line in arch_text.splitlines() if line.strip().startswith("- 영역 패키지:"))
        documented = set(re.findall(r"`((?:core|service|gui)/[a-z_]+)`", package_line))
        actual = {f"{layer}/{pkg.name}" for layer in _ALLOWED_TARGETS for pkg in _subpackages(layer)}
        self.assertEqual(documented, actual)

    def test_core_area_packages_do_not_import_each_other(self) -> None:
        """core 영역 패키지가 다른 core 영역을 임포트하지 않음을 검증(여러 영역이 쓰는 어휘는 core 바로 아래)"""
        violations: list[str] = []
        for package in _subpackages("core"):
            for path in sorted(package.glob("*.py")):
                for module in sorted(_imported_modules(path)):
                    target = _subpackage_of(module)
                    if module.startswith("src.core.") and target not in (None, package.name):
                        violations.append(f"{path.relative_to(_REPO_ROOT).as_posix()} -> {module}")
        self.assertEqual(violations, [])

    def test_gui_packages_have_no_import_cycles(self) -> None:
        """gui 하위 패키지 사이의 임포트 방향에 순환이 없음을 검증"""
        self.assertEqual(_find_cycle(_subpackage_import_graph("gui")), [])

    def test_service_packages_have_no_import_cycles(self) -> None:
        """service 하위 패키지 사이의 임포트 방향에 순환이 없음을 검증"""
        graph = _subpackage_import_graph("service")
        self.assertTrue({"encode", "frame_analysis"} <= set(graph))
        self.assertEqual(_find_cycle(graph), [])

    def test_tests_mirror_source_packages(self) -> None:
        """`tests/` 하위 폴더가 `src` 패키지를 따르고(`tests/tools` 제외), 바로 아래에는 공용 도우미와 `src` 바로 아래 모듈의 테스트만 있음을 검증"""
        tests_root = _REPO_ROOT / "tests"
        unmatched: list[str] = []
        for init in sorted(tests_root.rglob("__init__.py")):
            rel = init.parent.relative_to(tests_root)
            if rel.parts and rel.parts[0] != "tools" and not (_SRC / rel / "__init__.py").is_file():
                unmatched.append(rel.as_posix())
        missing_init = sorted(
            path.parent.relative_to(tests_root).as_posix()
            for path in tests_root.rglob("test_*.py")
            if not (path.parent / "__init__.py").is_file()
        )
        top_level_tests = sorted(
            path.name
            for path in tests_root.glob("test_*.py")
            if not (_SRC / path.name.removeprefix("test_")).is_file()
        )
        self.assertEqual((unmatched, missing_init, top_level_tests), ([], [], []))


class TestSubpackageImportGraph(unittest.TestCase):
    """`from src.<계층> import <하위 패키지>`와 상대 임포트가 순환 그래프에 잡히는지 검증"""

    def test_cycle_graph_collects_layer_and_relative_imports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src_root = pathlib.Path(tmp)
            for name in ("encode", "frame_analysis"):
                package = src_root / "service" / name
                package.mkdir(parents=True)
                (package / "__init__.py").write_text("", encoding="utf-8")
            (src_root / "service" / "encode" / "a.py").write_text(
                "from src.service import frame_analysis\n",
                encoding="utf-8",
            )
            (src_root / "service" / "frame_analysis" / "b.py").write_text(
                "from ..encode import sample\n",
                encoding="utf-8",
            )
            with mock.patch(f"{__name__}._SRC", src_root):
                graph = _subpackage_import_graph("service")
        self.assertEqual(graph["encode"], {"frame_analysis"})
        self.assertEqual(graph["frame_analysis"], {"encode"})

    def test_cycle_through_relative_import_in_package_init_is_found(self) -> None:
        """패키지 `__init__.py`의 상대 임포트가 한 단계 깊게 풀려 순환을 놓치지 않는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            src_root = pathlib.Path(tmp)
            for name in ("encode", "frame_analysis"):
                package = src_root / "service" / name
                package.mkdir(parents=True)
                (package / "__init__.py").write_text("", encoding="utf-8")
            (src_root / "service" / "encode" / "__init__.py").write_text(
                "from .. import frame_analysis\n",
                encoding="utf-8",
            )
            (src_root / "service" / "frame_analysis" / "b.py").write_text(
                "from ..encode import sample\n",
                encoding="utf-8",
            )
            with mock.patch(f"{__name__}._SRC", src_root):
                graph = _subpackage_import_graph("service")
        self.assertEqual(graph["encode"], {"frame_analysis"})
        self.assertEqual(graph["frame_analysis"], {"encode"})
        self.assertEqual(_find_cycle(graph), ["encode", "frame_analysis", "encode"])


class TestPyQt6Isolation(unittest.TestCase):
    """하위 계층이 PyQt6를 의존하지 않는지 검증"""

    def test_core_and_service_modules_do_not_load_pyqt6(self) -> None:
        """core, service의 모든 모듈 임포트가 PyQt6를 로드하지 않음을 검증"""
        loaded = _loaded_modules_after(
            "import importlib, pkgutil, src.core, src.service; "
            "[importlib.import_module(m.name) for p in (src.core, src.service) "
            "for m in pkgutil.walk_packages(p.__path__, p.__name__ + '.')]"
        )
        self.assertFalse({name for name in loaded if name.split(".")[0] == "PyQt6"})


class TestChildProcessFailure(unittest.TestCase):
    """자식 프로세스가 매달리거나 실패할 때 원인을 담은 실패로 드러나는지 검증"""

    def test_child_runs_with_time_limit_and_closed_stdin(self) -> None:
        """자식 실행에 제한 시간과 닫힌 표준 입력이 전달됨을 검증"""
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout='["src.sample"]', stderr="")
        with mock.patch(f"{__name__}.subprocess.run", return_value=completed) as run:
            loaded = _loaded_modules_after("import src.core")
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["timeout"], _CHILD_TIMEOUT_SEC)
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(loaded, {"src.sample"})

    def test_timeout_raises_message_with_limit_and_statement(self) -> None:
        """자식이 제한 시간을 넘기면 제한 시간과 실행 문장, 출력 꼬리를 담아 실패함을 검증"""
        expired = subprocess.TimeoutExpired(
            cmd="python", timeout=_CHILD_TIMEOUT_SEC, output=b"partial stdout", stderr=b"partial stderr"
        )
        with (
            mock.patch(f"{__name__}.subprocess.run", side_effect=expired),
            self.assertRaises(AssertionError) as caught,
        ):
            _loaded_modules_after("import src.service")
        message = str(caught.exception)
        self.assertIn(f"{_CHILD_TIMEOUT_SEC}초", message)
        self.assertIn("import src.service", message)
        self.assertIn("partial stdout", message)
        self.assertIn("partial stderr", message)

    def test_non_zero_exit_raises_message_with_return_code(self) -> None:
        """자식이 0이 아닌 코드로 끝나면 종료 코드와 출력 꼬리를 담아 실패함을 검증"""
        failed = subprocess.CalledProcessError(returncode=3, cmd="python", output="child stdout", stderr="child stderr")
        with (
            mock.patch(f"{__name__}.subprocess.run", side_effect=failed),
            self.assertRaises(AssertionError) as caught,
        ):
            _loaded_modules_after("import src.core")
        message = str(caught.exception)
        self.assertIn("종료 코드 3", message)
        self.assertIn("import src.core", message)
        self.assertIn("child stdout", message)
        self.assertIn("child stderr", message)


if __name__ == "__main__":
    unittest.main()

"""변경 파일에 대응하는 타깃 테스트 모듈 선택

- `unittest -b`에 넘길 테스트 모듈의 점 표기 이름을 정렬, 중복 없이 반환
- 선택 규칙: 직접 수정한 테스트 모듈, `src`/`scripts` 모듈의 미러 테스트, 변경 모듈을 직접 또는
  간접으로 import하는 테스트 모듈(`tests/_*.py` 도우미 경유 포함), `src/` 변경 시 `tests.tools.test_architecture`
- import는 `ast`의 구문 정보만 읽으므로 `unittest.mock.patch` 대상 같은 문자열 참조는 감지하지 못함.
  그런 의존은 전체 검증이 잡음
- 파이썬이 아닌 경로는 `src/` 아래일 때만 architecture 테스트를 고르고, 나머지는 아무 테스트도 고르지 않음
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import sys
from collections.abc import Mapping, Sequence

# - `--root`를 주지 않으면 이 스크립트가 속한 저장소를 스캔 대상으로 씀
REPO_ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parents[1]
SCAN_DIRS: tuple[str, ...] = ("src", "scripts", "tests")
SRC_DIR: str = "src"
SCRIPTS_DIR: str = "scripts"
TESTS_DIR: str = "tests"
TOOLS_TEST_DIR_NAME: str = "tools"
CACHE_DIR_NAME: str = "__pycache__"
PYTHON_SUFFIX: str = ".py"
PACKAGE_FILE: str = "__init__.py"
PACKAGE_STEM: str = "__init__"
TEST_NAME_PREFIX: str = "test_"
# - `src/` 변경은 계층/패키지 구조 검사에도 걸리므로 항상 함께 실행
ARCHITECTURE_TEST_MODULE: str = "tests.tools.test_architecture"


def relative_repo_path(root: pathlib.Path, path: str) -> str | None:
    """변경 경로의 저장소 기준 상대 슬래시 경로. 루트 밖 경로면 None"""
    given = pathlib.Path(path)
    absolute = given if given.is_absolute() else root / given
    try:
        return absolute.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def module_name(relative: str) -> str | None:
    """저장소 상대 경로의 점 표기 모듈 이름. `__init__.py`는 패키지 이름이 되고, 파이썬 경로가 아니면 None"""
    if not relative.endswith(PYTHON_SUFFIX):
        return None
    parts = relative[: -len(PYTHON_SUFFIX)].split("/")
    if parts[-1] == PACKAGE_STEM:
        parts = parts[:-1]
    return ".".join(part for part in parts if part) or None


def test_module_name(relative: str) -> str | None:
    """변경 경로가 테스트 모듈이면 그 점 표기 이름. 아니면 None"""
    parts = relative.split("/")
    if len(parts) < 2 or parts[0] != TESTS_DIR or not parts[-1].startswith(TEST_NAME_PREFIX):
        return None
    return module_name(relative)


def mirror_test_relative(relative: str) -> str | None:
    """`src`/`scripts` 모듈에 대응하는 미러 테스트의 저장소 상대 경로. 대응 규칙 밖이면 None

    - `src/<pkg>/.../<mod>.py`는 `tests/<pkg>/.../test_<mod>.py`
    - `scripts/<mod>.py`와 하위 폴더 `scripts/<sub>/.../<mod>.py`는 도구 스크립트 테스트 위치인
      `tests/tools/test_<mod>.py`
    """
    if not relative.endswith(PYTHON_SUFFIX):
        return None
    parts = relative[: -len(PYTHON_SUFFIX)].split("/")
    if parts[0] == SRC_DIR and len(parts) >= 2:
        mirror = [TESTS_DIR, *parts[1:-1], TEST_NAME_PREFIX + parts[-1]]
    elif parts[0] == SCRIPTS_DIR and len(parts) >= 2:
        mirror = [TESTS_DIR, TOOLS_TEST_DIR_NAME, TEST_NAME_PREFIX + parts[-1]]
    else:
        return None
    return "/".join(mirror) + PYTHON_SUFFIX


def python_sources(root: pathlib.Path) -> dict[str, pathlib.Path]:
    """스캔 대상 `.py` 파일의 점 표기 이름과 경로

    - `src`, `scripts`, `tests` 아래만 보며 캐시 디렉터리는 건너뜀
    """
    sources: dict[str, pathlib.Path] = {}
    for directory in SCAN_DIRS:
        base = root / directory
        if not base.is_dir():
            continue
        for path in sorted(base.rglob(f"*{PYTHON_SUFFIX}")):
            relative = path.relative_to(root).as_posix()
            if CACHE_DIR_NAME in relative.split("/"):
                continue
            name = module_name(relative)
            if name is not None:
                sources[name] = path
    return sources


def import_base(module: str, is_package: bool, level: int, target: str | None) -> str | None:
    """`from ... import ...`의 기준 점 표기 이름. 상대 경로가 저장소 루트를 넘어가면 None

    - `level`은 선행 점 개수로, 1은 현재 패키지, 2는 한 단계 위 패키지
    """
    if level == 0:
        return target
    parts = module.split(".")
    package = parts if is_package else parts[:-1]
    keep = len(package) - (level - 1)
    if keep < 1:
        return None
    base = package[:keep]
    if target:
        base = [*base, *target.split(".")]
    return ".".join(base)


def imported_names(source: str, module: str, is_package: bool) -> set[str]:
    """소스가 import하는 점 표기 이름 집합

    - `from x import y`는 `x`를 담고 `x.y`도 담아 하위 모듈 import를 놓치지 않음(실제 모듈 여부는 호출부에서 거름)
    - 문법 오류가 있는 파일은 빈 집합
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = import_base(module, is_package, node.level, node.module)
            if base is None:
                continue
            names.add(base)
            names.update(f"{base}.{alias.name}" for alias in node.names if alias.name != "*")
    names.discard("")
    return names


def build_import_graph(root: pathlib.Path) -> dict[str, set[str]]:
    """모듈별 직접 import 대상. 스캔 범위에 없는 이름은 버림"""
    sources = python_sources(root)
    graph: dict[str, set[str]] = {name: set() for name in sources}
    for name, path in sources.items():
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for imported in imported_names(source, name, path.name == PACKAGE_FILE):
            if imported in sources:
                graph[name].add(imported)
    return graph


def is_test_module(name: str) -> bool:
    """테스트 실행 대상 모듈 이름인지. `tests` 아래 `test_` 모듈만 해당"""
    parts = name.split(".")
    return len(parts) > 1 and parts[0] == TESTS_DIR and parts[-1].startswith(TEST_NAME_PREFIX)


def selecting_tests(graph: Mapping[str, set[str]], changed: Sequence[str]) -> set[str]:
    """변경 모듈을 직접 또는 간접으로 import하는 테스트 모듈

    - 패키지 변경은 그 아래 모듈을 import해도 같은 `__init__.py`를 실행하므로 하위 모듈도 출발점에 둠
    - 그래프에 없는 테스트 이름은 실행할 파일이 없으므로(삭제, 개명) 제외
    """
    importers: dict[str, set[str]] = {}
    for name, dependencies in graph.items():
        for dependency in dependencies:
            importers.setdefault(dependency, set()).add(name)
    # - 새로 추가한 모듈은 그래프 노드가 아니어도 그 모듈을 import하는 테스트를 찾아야 함
    reached: set[str] = set(changed)
    reached.update(name for name in graph if any(name.startswith(module + ".") for module in changed))
    queue = list(reached)
    while queue:
        for importer in importers.get(queue.pop(), set()):
            if importer not in reached:
                reached.add(importer)
                queue.append(importer)
    return {name for name in reached if is_test_module(name) and name in graph}


def targets_for_changes(root: pathlib.Path, changed: Sequence[str]) -> list[str]:
    """변경 파일에 대응하는 테스트 모듈 이름을 정렬해 반환. 고를 것이 없으면 빈 목록

    - 루트 밖 경로는 판단에서 제외
    - 파이썬 경로도 `src/` 경로도 없으면 import 그래프를 만들지 않고 빈 목록(트리 스캔 비용 회피)
    - 직접 변경한 테스트 모듈은 파일이 남아 있을 때만 선택(삭제, 개명된 경로는 실행 대상이 아님)
    - `src/` 아래 경로는 확장자와 무관하게 architecture 테스트를 함께 실행
    """
    relatives = [relative for relative in (relative_repo_path(root, raw) for raw in changed) if relative is not None]
    if not any(relative.endswith(PYTHON_SUFFIX) or relative.split("/")[0] == SRC_DIR for relative in relatives):
        return []
    graph = build_import_graph(root)
    selected: set[str] = set()
    changed_modules: list[str] = []
    src_changed = False
    for relative in relatives:
        src_changed = src_changed or relative.split("/")[0] == SRC_DIR
        if not relative.endswith(PYTHON_SUFFIX):
            continue
        module = module_name(relative)
        if module is not None:
            changed_modules.append(module)
        own = test_module_name(relative)
        if own is not None and (root / relative).is_file():
            selected.add(own)
        mirror_relative = mirror_test_relative(relative)
        mirror = module_name(mirror_relative) if mirror_relative is not None else None
        if mirror is not None and mirror in graph:
            selected.add(mirror)
    selected |= selecting_tests(graph, changed_modules)
    if src_changed:
        selected.add(ARCHITECTURE_TEST_MODULE)
    return sorted(selected)


def main(argv: Sequence[str] | None = None) -> int:
    """변경 경로를 받아 타깃 테스트 모듈을 한 줄에 하나씩 출력하는 CLI 진입점"""
    parser = argparse.ArgumentParser(description="변경 파일 대응 타깃 테스트 모듈 선택")
    parser.add_argument("paths", nargs="*", help="변경된 파일 경로(저장소 상대 경로 또는 절대 경로)")
    parser.add_argument("--root", default=str(REPO_ROOT), help="저장소 루트 경로(기본값: 이 스크립트가 속한 저장소)")
    args = parser.parse_args(argv)
    for module in targets_for_changes(pathlib.Path(args.root), args.paths):
        print(module)
    return 0


if __name__ == "__main__":
    sys.exit(main())

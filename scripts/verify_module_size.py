"""모듈 줄 수 상한 검사 스크립트

- 소프트 상한 초과는 보고만 함
- 하드 상한 초과는 실패. 화이트리스트(exempt)에 등록된 파일만 예외
- 동결(frozen) 파일은 기록된 상한을 넘을 수 없고, --write는 상한만 낮춤
- 화이트리스트 등록과 기록 줄 수 갱신은 사용자 승인으로만 수행하며 스크립트는 항목을 자동 추가하지 않음
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import sys
from dataclasses import dataclass, field

SOFT_LIMIT: int = 500
HARD_LIMIT: int = 1000
REVIEW_GROWTH_PERCENT: int = 20
SCAN_DIRS: tuple[str, ...] = ("src", "scripts")
EXCEPTIONS_REL_PATH: str = "scripts/module_size_exceptions.json"
FROZEN_KEY: str = "frozen"
EXEMPT_KEY: str = "exempt"
JSON_INDENT: int = 2
FRAGMENT_SOFT_LINE_LIMIT: int = 80
FRAGMENT_MAX_CALLERS: int = 1
SRC_DIR: str = "src"
TOP_LAYERS: tuple[str, ...] = ("core", "service", "gui")
# - 실행 명령(`python -m src`, `python -m src.gui`)이 직접 시작하는 모듈. 호출자 0곳이어도 미참조로 보지 않음
ENTRY_MODULES: tuple[str, ...] = ("src/__main__.py", "src/gui/__main__.py")


@dataclass(frozen=True)
class ExemptEntry:
    """화이트리스트 항목(분류, 등록 사유, 검토 당시 줄 수)"""

    category: str
    reason: str
    lines: int


@dataclass(frozen=True)
class Exceptions:
    """예외 파일: 동결 상한(경로별 최대 줄 수)과 화이트리스트 항목"""

    frozen: dict[str, int] = field(default_factory=dict)
    exempt: dict[str, ExemptEntry] = field(default_factory=dict)


@dataclass(frozen=True)
class SizeReport:
    """줄 수 검사 결과(실패, 보고, 예외 파일 정리 후보)"""

    failures: list[str]
    warnings: list[str]
    stale: list[str]


def count_lines(file_path: pathlib.Path) -> int:
    """파일의 물리적 줄 수(빈 줄, 주석 포함) 반환"""
    return len(file_path.read_text(encoding="utf-8", errors="replace").splitlines())


def collect_module_sizes(repo_root: pathlib.Path) -> dict[str, int]:
    """검사 대상 디렉터리의 `.py` 파일별 줄 수를 POSIX 상대 경로 기준으로 수집"""
    sizes: dict[str, int] = {}
    for scan_dir in SCAN_DIRS:
        for file_path in sorted((repo_root / scan_dir).rglob("*.py")):
            if "__pycache__" in file_path.parts:
                continue
            sizes[file_path.relative_to(repo_root).as_posix()] = count_lines(file_path)
    return sizes


def _require_str_map(raw: object, key: str) -> dict[str, object]:
    if not isinstance(raw, dict) or not all(isinstance(name, str) for name in raw):
        raise ValueError(f"예외 파일 '{key}' 형식 오류: {EXCEPTIONS_REL_PATH}")
    return dict(raw)


def _parse_exempt_entry(path: str, value: object) -> ExemptEntry:
    if not isinstance(value, dict):
        raise ValueError(f"화이트리스트 항목 형식 오류: {path}")
    category = value.get("category")
    reason = value.get("reason")
    lines = value.get("lines")
    if not isinstance(category, str) or not category:
        raise ValueError(f"화이트리스트 분류 누락: {path}")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError(f"화이트리스트 등록 사유 누락: {path}")
    if not isinstance(lines, int) or isinstance(lines, bool):
        raise ValueError(f"화이트리스트 기록 줄 수 누락: {path}")
    return ExemptEntry(category=category, reason=reason, lines=lines)


def load_exceptions(repo_root: pathlib.Path) -> Exceptions:
    """예외 파일 파일을 읽고, 파일이 없으면 빈 목록 반환"""
    path = repo_root / EXCEPTIONS_REL_PATH
    if not path.is_file():
        return Exceptions()
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"예외 파일 형식 오류: {EXCEPTIONS_REL_PATH}")

    frozen_raw = _require_str_map(raw.get(FROZEN_KEY, {}), FROZEN_KEY)
    frozen: dict[str, int] = {}
    for file_path, cap in frozen_raw.items():
        if not isinstance(cap, int) or isinstance(cap, bool):
            raise ValueError(f"동결 기준선 형식 오류: {file_path}")
        frozen[file_path] = cap

    exempt_raw = _require_str_map(raw.get(EXEMPT_KEY, {}), EXEMPT_KEY)
    exempt = {file_path: _parse_exempt_entry(file_path, value) for file_path, value in exempt_raw.items()}
    return Exceptions(frozen=frozen, exempt=exempt)


def _exceeds_review_growth(lines: int, recorded: int) -> bool:
    """기록 줄 수 대비 허용 증가율을 넘었는지 정수 연산으로 판별"""
    return lines * 100 > recorded * (100 + REVIEW_GROWTH_PERCENT)


def check_sizes(sizes: dict[str, int], exceptions: Exceptions) -> SizeReport:
    """줄 수를 상한, 동결 기준선, 화이트리스트와 대조해 결과 분류"""
    failures: list[str] = []
    warnings: list[str] = []
    stale: list[str] = []

    for path, lines in sorted(sizes.items()):
        exempt = exceptions.exempt.get(path)
        if exempt is not None:
            if _exceeds_review_growth(lines, exempt.lines):
                warnings.append(
                    f"{path}: {lines}줄 (화이트리스트 기록 {exempt.lines}줄 대비 "
                    f"{REVIEW_GROWTH_PERCENT}% 초과 증가, 재검토 필요)"
                )
            elif lines <= SOFT_LIMIT:
                stale.append(f"{path}: {lines}줄 (소프트 상한 이하, 화이트리스트 해제 가능)")
            continue

        cap = exceptions.frozen.get(path)
        if cap is not None:
            if lines > cap:
                failures.append(f"{path}: {lines}줄 (동결 기준선 {cap}줄 초과)")
            elif lines < cap:
                stale.append(f"{path}: {lines}줄 (동결 기준선 {cap}줄 하향 가능)")
            continue

        if lines > HARD_LIMIT:
            failures.append(f"{path}: {lines}줄 (하드 상한 {HARD_LIMIT}줄 초과, 화이트리스트 등록 필요)")
        elif lines > SOFT_LIMIT:
            warnings.append(f"{path}: {lines}줄 (소프트 상한 {SOFT_LIMIT}줄 초과, 책임 혼재 여부 검토)")

    registered = set(exceptions.frozen) | set(exceptions.exempt)
    stale.extend(f"{path}: 파일 없음 (예외 파일에서 제거 필요)" for path in sorted(registered) if path not in sizes)
    return SizeReport(failures=failures, warnings=warnings, stale=stale)


def _split_module_relative(rel_path: str) -> tuple[str, bool]:
    """`src/a/b.py` 상대 경로를 점 모듈 이름과 패키지 여부로 분해"""
    parts = rel_path[: -len(".py")].split("/")
    if parts[-1] == "__init__":
        return ".".join(parts[:-1]), True
    return ".".join(parts), False


def _iter_src_modules(repo_root: pathlib.Path) -> list[tuple[str, bool, str, pathlib.Path]]:
    """`src/` 아래 `.py` 모듈을 (점 이름, 패키지 여부, 상대 경로, 경로)로 정렬해 반환"""
    modules: list[tuple[str, bool, str, pathlib.Path]] = []
    src_root = repo_root / SRC_DIR
    if not src_root.is_dir():
        return modules
    for file_path in sorted(src_root.rglob("*.py")):
        if "__pycache__" in file_path.parts:
            continue
        rel_path = file_path.relative_to(repo_root).as_posix()
        dotted, is_package = _split_module_relative(rel_path)
        modules.append((dotted, is_package, rel_path, file_path))
    return modules


def _package_of(dotted: str, is_package: bool) -> str:
    """모듈의 소속 패키지 점 이름(패키지 자신이면 자기 이름)"""
    if is_package:
        return dotted
    return dotted.rsplit(".", 1)[0] if "." in dotted else ""


def _resolve_from_base(importer: str, is_package: bool, node: ast.ImportFrom) -> str | None:
    """`from ...` 구문의 기준 모듈을 절대/상대 임포트 규칙으로 해석"""
    if node.level == 0:
        return node.module
    package = _package_of(importer, is_package)
    parts = package.split(".") if package else []
    levels_up = node.level - 1
    if levels_up > 0:
        parts = parts[: max(len(parts) - levels_up, 0)]
    if node.module:
        parts = parts + node.module.split(".")
    return ".".join(parts) if parts else None


def _import_targets(importer: str, is_package: bool, node: ast.AST) -> list[str]:
    """한 임포트 구문이 가리키는 점 모듈 이름 목록(`from pkg import sub`는 sub도 포함)"""
    targets: list[str] = []
    if isinstance(node, ast.Import):
        targets.extend(alias.name for alias in node.names)
    elif isinstance(node, ast.ImportFrom):
        base = _resolve_from_base(importer, is_package, node)
        if base is None:
            return targets
        targets.append(base)
        targets.extend(f"{base}.{alias.name}" for alias in node.names if alias.name != "*")
    return targets


def _is_init_module(rel_path: str) -> bool:
    """상대 경로가 패키지 `__init__.py`인지 판정"""
    return pathlib.PurePosixPath(rel_path).name == "__init__.py"


def _collect_reexports(
    modules: list[tuple[str, bool, str, pathlib.Path]],
    registry: dict[str, str],
) -> dict[tuple[str, str], str]:
    """패키지 `__init__.py`가 재수출하는 심볼을 정의 모듈 점 이름으로 해석

    - `from pkg import Symbol`을 `Symbol`을 실제 정의한 모듈의 호출로 셈하기 위한 표
    - 재수출이 여러 단계면 정의 모듈까지 따라감
    """
    direct: dict[tuple[str, str], str] = {}
    for dotted, is_package, _rel_path, file_path in modules:
        if not is_package:
            continue
        try:
            tree = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            base = _resolve_from_base(dotted, True, node)
            if base is None:
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                # - 서브모듈 임포트는 심볼 재수출이 아니라 그 모듈 자체의 호출로 처리됨
                if f"{base}.{alias.name}" in registry:
                    continue
                direct[(dotted, alias.name)] = base

    resolved: dict[tuple[str, str], str] = {}
    for key, base in direct.items():
        attr = key[1]
        current = base
        seen: set[str] = set()
        while (current, attr) in direct and current not in seen:
            seen.add(current)
            current = direct[(current, attr)]
        resolved[key] = current
    return resolved


def _used_names(tree: ast.AST) -> set[str]:
    """모듈 본문에서 값으로 읽히는 이름 집합

    - `__all__` 재수출 항목은 문자열이라 이름으로 잡히지 않음. 임포트한 이름이 함수/클래스 본문이나
      실행 문장에서 실제로 쓰였는지만 판별하는 데 씀
    """
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}


def _init_import_targets(
    dotted: str,
    node: ast.Import | ast.ImportFrom,
    registry: dict[str, str],
    packages: set[str],
    reexports: dict[tuple[str, str], str],
    used_names: set[str],
) -> list[str]:
    """`__init__.py` 임포트 구문이 가리키는 모듈 점 이름 중 실제 사용된 이름의 대상만 반환

    - 최상위 재수출(임포트 + `__all__` 항목)만 하는 이름은 호출로 세지 않음
    """
    targets: list[str] = []
    if isinstance(node, ast.Import):
        for alias in node.names:
            if (alias.asname or alias.name.split(".")[0]) in used_names:
                targets.append(alias.name)
        return targets
    base = _resolve_from_base(dotted, True, node)
    if base is None:
        return targets
    for alias in node.names:
        if alias.name == "*" or (alias.asname or alias.name) not in used_names:
            continue
        submodule = f"{base}.{alias.name}"
        targets.append(submodule if submodule in registry else base)
        if base in packages:
            defining = reexports.get((base, alias.name))
            if defining is not None:
                targets.append(defining)
    return targets


def collect_src_importers(repo_root: pathlib.Path) -> dict[str, set[str]]:
    """`src/` 모듈별로 그 모듈을 임포트하는 다른 `src/` 모듈 상대 경로 집합을 수집

    - `__init__.py`는 임포트한 이름을 본문(함수/클래스, 실행 문장)에서 실제로 쓸 때만 호출자로 셈
    - 패키지를 통한 심볼 임포트는 정의 모듈의 호출로 귀속
    """
    modules = _iter_src_modules(repo_root)
    registry = {dotted: rel_path for dotted, _is_package, rel_path, _path in modules}
    packages = {dotted for dotted, is_package, _rel, _path in modules if is_package}
    reexports = _collect_reexports(modules, registry)
    importers: dict[str, set[str]] = {}
    for dotted, is_package, rel_path, file_path in modules:
        try:
            tree = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        is_init = _is_init_module(rel_path)
        used = _used_names(tree) if is_init else set()
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            if is_init:
                targets = _init_import_targets(dotted, node, registry, packages, reexports, used)
            else:
                targets = list(_import_targets(dotted, is_package, node))
                if isinstance(node, ast.ImportFrom):
                    base = _resolve_from_base(dotted, is_package, node)
                    if base in packages:
                        for alias in node.names:
                            if alias.name == "*":
                                continue
                            defining = reexports.get((base, alias.name))
                            if defining is not None:
                                targets.append(defining)
            for target_dotted in targets:
                target_rel = registry.get(target_dotted)
                if target_rel is None or target_rel == rel_path or _is_init_module(target_rel):
                    continue
                importers.setdefault(target_rel, set()).add(rel_path)
    return importers


def _top_layer(rel_path: str) -> str:
    """`src/<계층>/...` 상대 경로의 최상위 계층 이름(`core`, `service`, `gui`)

    - `src/` 직속 모듈이나 패키지는 인정된 3계층이 아니므로 빈 문자열
    """
    parts = pathlib.PurePosixPath(rel_path).parts
    if len(parts) >= 3 and parts[0] == SRC_DIR and parts[1] in TOP_LAYERS:
        return parts[1]
    return ""


def _crosses_layer(module_rel: str, caller_rel: str) -> bool:
    """모듈과 단일 호출자가 서로 다른 인정 계층에 있는지 판정"""
    module_layer = _top_layer(module_rel)
    caller_layer = _top_layer(caller_rel)
    return module_layer != "" and caller_layer != "" and module_layer != caller_layer


def find_fragment_warnings(
    repo_root: pathlib.Path,
    exceptions: Exceptions,
    entry_modules: tuple[str, ...] = ENTRY_MODULES,
) -> list[str]:
    """80줄 미만 단일 호출자와 호출자 0곳 모듈을 미세 파편/미참조 후보로 보고

    - 단일 호출자가 다른 최상위 계층이면 3계층 단방향 경계의 정상 분리로 보고 경고하지 않음
    """
    importers = collect_src_importers(repo_root)
    exempt_paths = set(exceptions.exempt)
    entry_paths = set(entry_modules)
    warnings: list[str] = []
    for _dotted, _is_package, rel_path, file_path in _iter_src_modules(repo_root):
        if pathlib.PurePosixPath(rel_path).name in ("__init__.py", "__main__.py"):
            continue
        if rel_path in entry_paths or rel_path in exempt_paths:
            continue
        lines = count_lines(file_path)
        caller_paths = importers.get(rel_path, set())
        callers = len(caller_paths)
        if callers == 0:
            warnings.append(f"{rel_path}: {lines}줄 (src/ 내 호출자 0곳, 미참조 모듈 후보)")
        elif callers <= FRAGMENT_MAX_CALLERS and lines < FRAGMENT_SOFT_LINE_LIMIT:
            if callers == 1 and _crosses_layer(rel_path, next(iter(caller_paths))):
                continue
            warnings.append(f"{rel_path}: {lines}줄 (src/ 내 호출자 {callers}곳, 미세 파편 후보)")
    return sorted(warnings)


def ratchet_frozen(sizes: dict[str, int], frozen: dict[str, int]) -> dict[str, int]:
    """동결 기준선을 현재 줄 수 이하로만 낮추고, 파일이 사라진 항목만 제거"""
    return {path: min(cap, sizes[path]) for path, cap in frozen.items() if path in sizes}


def write_exceptions(repo_root: pathlib.Path, exceptions: Exceptions) -> None:
    """예외 파일을 경로 정렬 JSON으로 저장"""
    payload = {
        FROZEN_KEY: dict(sorted(exceptions.frozen.items())),
        EXEMPT_KEY: {
            path: {"category": entry.category, "reason": entry.reason, "lines": entry.lines}
            for path, entry in sorted(exceptions.exempt.items())
        },
    }
    text = json.dumps(payload, ensure_ascii=False, indent=JSON_INDENT) + "\n"
    (repo_root / EXCEPTIONS_REL_PATH).write_text(text, encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None, repo_root: pathlib.Path | None = None) -> int:
    """CLI 진입점: 모듈 줄 수 상한을 점검하고 필요 시 동결 기준선을 하향"""
    parser = argparse.ArgumentParser(description="모듈 줄 수 상한과 예외 파일을 점검합니다.")
    parser.add_argument(
        "--write",
        action="store_true",
        help="동결 기준선을 현재 줄 수 이하로 낮춥니다(항목 추가, 상향, 화이트리스트 변경은 하지 않습니다).",
    )
    args = parser.parse_args(argv)

    if repo_root is None:
        repo_root = pathlib.Path(__file__).resolve().parent.parent
    sizes = collect_module_sizes(repo_root)
    exceptions = load_exceptions(repo_root)

    if args.write:
        exceptions = Exceptions(
            frozen=ratchet_frozen(sizes, exceptions.frozen),
            exempt=exceptions.exempt,
        )
        write_exceptions(repo_root, exceptions)

    report = check_sizes(sizes, exceptions)
    fragment_warnings = find_fragment_warnings(repo_root, exceptions)
    for line in report.warnings:
        print(f"[module-size WARN] {line}")
    for line in fragment_warnings:
        print(f"[module-fragment WARN] {line}")
    for line in report.stale:
        print(f"[module-size INFO] {line}")
    for line in report.failures:
        print(f"[module-size FAIL] {line}", file=sys.stderr)
    if report.failures:
        return 1

    print(
        f"[module-size] OK ({len(sizes)} files, 소프트 초과 보고 {len(report.warnings)}건, "
        f"미세 파편/미참조 보고 {len(fragment_warnings)}건, "
        f"화이트리스트 {len(exceptions.exempt)}건, 동결 {len(exceptions.frozen)}건)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

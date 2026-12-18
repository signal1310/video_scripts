"""메타 문서 매니페스트와 위생 규칙 JSON을 기준으로 문서/IDE/아키텍처 정합성을 대조하는 도우미

- `scripts/meta_docs.json`과 `scripts/hygiene_rules.json`을 단일 기준 정의로 읽는다
- 각 검사는 문제 문자열 목록을 돌려주어 실제 저장소와 격리 임시 저장소 양쪽에서 실패 사례를 만들 수 있다
"""

from __future__ import annotations

import ast
import json
import os
import pathlib
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from tests.tools._doc_helpers import anchor_link_problems, exists_exact_case, split_table_row

META_DOCS_REL_PATH = "scripts/meta_docs.json"
HYGIENE_RULES_REL_PATH = "scripts/hygiene_rules.json"
RETIRED_TERMS_REL_PATH = "docs/terminology/retired_terms.json"
ARCH_HEADER: tuple[str, ...] = ("패키지", "책임", "대표 진입점", "의존 방향")
KNOWN_ROLES: frozenset[str] = frozenset(
    {
        "user_doc",
        "terminology",
        "reference",
        "decision_guard",
        "standing_doc",
        "doc_map",
        "index",
        "review_log",
        "architecture",
    }
)
SINGLE_ROLES: tuple[str, ...] = ("index", "review_log", "architecture")
REVIEW_LOG_MAX_ENTRIES = 16
GIT_TIMEOUT_SECONDS = 10
IGNORED_SCAN_DIRS = frozenset({".git", ".venv", ".ruff_cache", "__pycache__", "data", "_ref"})
HASH_MIN_LENGTH = 7
HASH_MAX_LENGTH = 40
# - 두 글자 이하 범위 표기(`6b`)를 해시로 오인하지 않도록 해시 후보 최소 길이를 둠
HASH_CANDIDATE_MIN_LENGTH = 5
_PATH_TOKEN_RE = re.compile(r"`((?:docs/|\.agents/|\.claude/)[^`\s]*)`")
_CITATION_PREFIX = "닫힌 계획 경로(`"
_DOC_MAP_BULLET_RE = re.compile(r"^- `([^`]+)`", re.M)
_HASH_PATTERN = rf"[0-9a-f]{{{HASH_MIN_LENGTH},{HASH_MAX_LENGTH}}}"
_REVIEW_RANGE_RE = re.compile(rf"`({_HASH_PATTERN})`\s*~\s*`({_HASH_PATTERN})`")
_BACKTICK_TOKEN_RE = re.compile(r"`([^`\s]+)`")
_HEX_TOKEN_RE = re.compile(r"^[0-9a-f]+$")
_ENTRY_FILE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*\.py)")
_HEADING_RE = re.compile(r"^(#{1,6}) ")


def load_json_mapping(root: pathlib.Path, rel_path: str) -> dict[str, Any]:
    """저장소 기준 상대 경로의 JSON 객체를 읽음"""
    data: object = json.loads((root / rel_path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{rel_path}: JSON 객체여야 함")
    return data


def load_meta_docs(root: pathlib.Path) -> dict[str, Any]:
    """`scripts/meta_docs.json` 로드"""
    return load_json_mapping(root, META_DOCS_REL_PATH)


def load_hygiene_rules(root: pathlib.Path) -> dict[str, Any]:
    """`scripts/hygiene_rules.json` 로드"""
    return load_json_mapping(root, HYGIENE_RULES_REL_PATH)


def document_entries(meta_docs: Mapping[str, Any]) -> list[dict[str, Any]]:
    """매니페스트의 문서 항목 목록"""
    documents = meta_docs.get("documents")
    if not isinstance(documents, list):
        return []
    return [item for item in documents if isinstance(item, dict)]


def paths_for_role(meta_docs: Mapping[str, Any], role: str) -> tuple[str, ...]:
    """역할 태그를 가진 문서 경로 목록(선언 순서)"""
    paths: list[str] = []
    for document in document_entries(meta_docs):
        roles = document.get("roles")
        path = document.get("path")
        if isinstance(roles, list) and role in roles and isinstance(path, str):
            paths.append(path)
    return tuple(paths)


def path_for_role(meta_docs: Mapping[str, Any], role: str) -> str:
    """역할 태그 문서가 정확히 하나일 때 그 경로, 아니면 오류"""
    paths = paths_for_role(meta_docs, role)
    if len(paths) != 1:
        raise ValueError(f"역할 '{role}' 문서는 1개여야 함: {list(paths)}")
    return paths[0]



def meta_docs_schema_problems(root: pathlib.Path, meta_docs: Mapping[str, Any]) -> list[str]:  # noqa: C901 - 매니페스트 전 항목을 한 번에 훑는 스키마 검사기
    """매니페스트 구조, 역할 태그, 경로 실존, 단일 역할, 예산 형식 검사"""
    problems: list[str] = []
    documents = document_entries(meta_docs)
    raw_documents = meta_docs.get("documents")
    if not documents or not isinstance(raw_documents, list) or len(documents) != len(raw_documents):
        problems.append("documents: 문서 항목 배열이 필요함")
    seen: set[str] = set()
    for index, document in enumerate(documents, 1):
        path = document.get("path")
        roles = document.get("roles")
        budget = document.get("size_budget_kb")
        if not isinstance(path, str) or not _is_relative_posix(path):
            problems.append(f"documents[{index}]: 저장소 기준 상대 경로가 아님")
            continue
        if path in seen:
            problems.append(f"{path}: 문서 경로 중복")
        seen.add(path)
        if not exists_exact_case(root, path) or not (root / path).is_file():
            problems.append(f"{path}: 문서 파일 없음")
        if not isinstance(roles, list) or not roles or not all(isinstance(role, str) for role in roles):
            problems.append(f"{path}: roles는 비어 있지 않은 문자열 배열이어야 함")
        else:
            unknown = sorted(set(roles) - KNOWN_ROLES)
            if unknown:
                problems.append(f"{path}: 알 수 없는 역할 {unknown}")
            if len(roles) != len(set(roles)):
                problems.append(f"{path}: 역할 태그 중복")
        if budget is not None and (not isinstance(budget, int) or budget < 1):
            problems.append(f"{path}: size_budget_kb는 1 이상 정수 또는 null이어야 함")
    for role in SINGLE_ROLES:
        role_paths = paths_for_role(meta_docs, role)
        if len(role_paths) != 1:
            problems.append(f"역할 '{role}' 문서는 1개여야 함: {list(role_paths)}")
    doc_map = meta_docs.get("doc_map")
    if (
        not isinstance(doc_map, dict)
        or not isinstance(doc_map.get("doc"), str)
        or not isinstance(doc_map.get("heading"), str)
    ):
        problems.append("doc_map: doc/heading 문자열이 필요함")
    budgets = meta_docs.get("directory_budgets_kb")
    if not isinstance(budgets, dict) or not budgets:
        problems.append("directory_budgets_kb: 디렉터리 예산이 필요함")
    elif not all(
        isinstance(key, str) and isinstance(value, int) and value >= 1
        for key, value in budgets.items()
    ):
        problems.append("directory_budgets_kb: 경로별 1 이상 정수 KB여야 함")
    baseline = meta_docs.get("non_ascii_baseline")
    if not isinstance(baseline, list):
        problems.append("non_ascii_baseline: 배열이 필요함")
    else:
        for index, item in enumerate(baseline, 1):
            if not (
                isinstance(item, dict)
                and isinstance(item.get("path"), str)
                and isinstance(item.get("label"), str)
                and isinstance(item.get("count"), int)
                and item["count"] >= 1
            ):
                problems.append(f"non_ascii_baseline[{index}]: path/label/count 형식 오류")
    return problems


def doc_map_entries(root: pathlib.Path, meta_docs: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """`AGENTS.md` 문서 지도 절의 백틱 문서 경로와 문제 목록"""
    config = meta_docs.get("doc_map")
    if not isinstance(config, dict):
        return [], ["doc_map: 설정 없음"]
    doc = config.get("doc")
    heading = config.get("heading")
    if not isinstance(doc, str) or not isinstance(heading, str):
        return [], ["doc_map: doc/heading 형식 오류"]
    path = root / doc
    if not exists_exact_case(root, doc) or not path.is_file():
        return [], [f"{doc}: 문서 지도 파일 없음"]
    section = _section_text(path.read_text(encoding="utf-8"), f"### {heading}")
    if not section:
        return [], [f"{doc}: 문서 지도 절 '### {heading}' 없음"]
    return _DOC_MAP_BULLET_RE.findall(section), []


def doc_map_problems(root: pathlib.Path, meta_docs: Mapping[str, Any]) -> list[str]:
    """문서 지도 항목과 `doc_map` 역할 양방향 일치 검사"""
    entries, problems = doc_map_entries(root, meta_docs)
    expected = set(paths_for_role(meta_docs, "doc_map"))
    actual = set(entries)
    problems.extend(
        f"{entry}: 문서 지도에만 있고 매니페스트 doc_map 역할에 없음"
        for entry in sorted(actual - expected)
    )
    problems.extend(
        f"{entry}: 매니페스트 doc_map 역할에만 있고 문서 지도에 없음"
        for entry in sorted(expected - actual)
    )
    duplicates = sorted({entry for entry in entries if entries.count(entry) > 1})
    problems.extend(f"{entry}: 문서 지도 중복" for entry in duplicates)
    return problems


def standing_path_problems(root: pathlib.Path, meta_docs: Mapping[str, Any]) -> list[str]:
    """상시 문서의 백틱 `docs/`, `.agents/`, `.claude/` 경로 실존 검사

    - `AGENTS.md` 4절이 인용 형식으로 예시한 닫힌 계획 경로 한 줄은 예외
    """
    problems: list[str] = []
    for rel_path in paths_for_role(meta_docs, "standing_doc"):
        path = root / rel_path
        if not exists_exact_case(root, rel_path) or not path.is_file():
            problems.append(f"{rel_path}: 상시 문서 없음")
            continue
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for token in _PATH_TOKEN_RE.findall(line):
                target = token.split("#", 1)[0].rstrip(".,);:>").rstrip("/")
                if not target or any(char in target for char in "*<>{}"):
                    continue
                if f"{_CITATION_PREFIX}{token}`)" in line:
                    continue
                if not exists_exact_case(root, target):
                    problems.append(f"{rel_path}:{line_no} 저장소 경로 없음: {token}")
    return problems


def _is_relative_posix(path: str) -> bool:
    """저장소 기준 상대 POSIX 경로인지 판정"""
    return (
        path == path.strip()
        and "\\" not in path
        and not pathlib.PureWindowsPath(path).drive
        and all(part not in {"", ".", ".."} for part in path.split("/"))
    )


def _section_text(text: str, heading_prefix: str) -> str:
    """지정 접두로 시작하는 첫 헤딩 아래 본문(하위 헤딩 포함)"""
    lines = text.splitlines()
    start = next(
        (index for index, line in enumerate(lines) if line.startswith(heading_prefix)),
        None,
    )
    if start is None:
        return ""
    level = len(heading_prefix) - len(heading_prefix.lstrip("#"))
    body: list[str] = []
    for line in lines[start + 1 :]:
        match = _HEADING_RE.match(line)
        if match is not None and len(match.group(1)) <= level:
            break
        body.append(line)
    return "\n".join(body)



_REQUIRES_PYTHON_RE = re.compile(r'requires-python\s*=\s*">=?\s*([0-9]+\.[0-9]+)"')
_RUFF_TARGET_RE = re.compile(r'target-version\s*=\s*"py([0-9])([0-9]+)"')
_PYRIGHT_VERSION_RE = re.compile(r'pythonVersion\s*=\s*"([0-9]+\.[0-9]+)"')


def python_version_problems(root: pathlib.Path) -> list[str]:
    """`pyproject.toml`의 requires-python, Ruff target-version, BasedPyright pythonVersion 3자 일치"""
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    requires = _REQUIRES_PYTHON_RE.search(text)
    ruff = _RUFF_TARGET_RE.search(text)
    pyright = _PYRIGHT_VERSION_RE.search(text)
    problems: list[str] = []
    if requires is None:
        problems.append("pyproject.toml: requires-python 없음")
    if ruff is None:
        problems.append("pyproject.toml: Ruff target-version 없음")
    if pyright is None:
        problems.append("pyproject.toml: BasedPyright pythonVersion 없음")
    if problems:
        return problems
    assert requires is not None and ruff is not None and pyright is not None
    versions = {
        "requires-python": requires.group(1),
        "Ruff target-version": f"{ruff.group(1)}.{ruff.group(2)}",
        "BasedPyright pythonVersion": pyright.group(1),
    }
    if len(set(versions.values())) != 1:
        shown = ", ".join(f"{key}={value}" for key, value in versions.items())
        problems.append(f"pyproject.toml: Python 버전 3자 불일치 ({shown})")
    return problems


def _toml_section(text: str, header: str) -> str:
    """`[header]` 줄부터 다음 테이블 헤더 전까지의 본문"""
    lines = text.splitlines()
    start = next((index for index, line in enumerate(lines) if line.strip() == header), None)
    if start is None:
        return ""
    body: list[str] = []
    for line in lines[start + 1 :]:
        if line.lstrip().startswith("["):
            break
        body.append(line)
    return "\n".join(body)


def _quoted_values(fragment: str) -> list[str]:
    """`[...]` 안의 큰따옴표 문자열 목록"""
    return re.findall(r'"([^"]+)"', fragment)


def _normalize_severity(value: str) -> str:
    """pyproject/IDE 진단 수준을 비교 가능한 문자열로 정규화(false는 none)"""
    token = value.split("#", 1)[0].strip().strip('"').lower()
    return "none" if token == "false" else token


def ide_settings_problems(root: pathlib.Path) -> list[str]:  # noqa: C901 - pyproject과 IDE 설정을 항목별로 대조하는 검사기
    """`.vscode/settings.json`의 제외 경로와 진단 수준이 `pyproject.toml`과 일치하는지 검사

    - `tests` 실행 환경의 `reportPrivateUsage = false` 편의만 `none`으로 허용
    """
    problems: list[str] = []
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    section = _toml_section(pyproject, "[tool.basedpyright]")
    if not section:
        return ["pyproject.toml: [tool.basedpyright] 절 없음"]
    exclude_match = re.search(r"exclude\s*=\s*\[([^\]]*)\]", section)
    if exclude_match is None:
        problems.append("pyproject.toml: BasedPyright exclude 없음")
        project_exclude: list[str] = []
    else:
        project_exclude = _quoted_values(exclude_match.group(1))
    report_settings: dict[str, str] = {}
    for line in section.splitlines():
        match = re.match(r"\s*(report\w+)\s*=\s*(.+)", line)
        if match is not None:
            report_settings[match.group(1)] = _normalize_severity(match.group(2))
    settings = json.loads((root / ".vscode" / "settings.json").read_text(encoding="utf-8"))
    if not isinstance(settings, dict):
        return [".vscode/settings.json: JSON 객체여야 함"]
    ide_exclude = settings.get("python.analysis.exclude")
    if ide_exclude != project_exclude:
        problems.append(
            "python.analysis.exclude가 pyproject.toml exclude와 다름: "
            f"{ide_exclude!r} != {project_exclude!r}"
        )
    for key in ("python.analysis.typeCheckingMode", "basedpyright.analysis.typeCheckingMode"):
        if settings.get(key) != "strict":
            problems.append(f".vscode/settings.json: {key}는 strict여야 함")
    overrides = settings.get("python.analysis.diagnosticSeverityOverrides")
    if not isinstance(overrides, dict):
        return [*problems, ".vscode/settings.json: diagnosticSeverityOverrides 없음"]
    for key, raw_value in overrides.items():
        if not isinstance(key, str) or not key.startswith("report"):
            problems.append(f".vscode/settings.json: 진단 규칙이 아닌 override {key}")
            continue
        value = _normalize_severity(str(raw_value))
        expected = report_settings.get(key)
        if expected is None:
            problems.append(f".vscode/settings.json: pyproject에 없는 진단 규칙 {key}")
            continue
        if key == "reportPrivateUsage":
            if value != "none":
                problems.append("reportPrivateUsage는 테스트 편의 none 외 값을 쓰지 않음")
            continue
        if value != expected:
            problems.append(f"{key}: pyproject {expected}와 IDE {value} 불일치")
    return problems


def user_guide_setting_problems(root: pathlib.Path, core_setting_count: int) -> list[str]:
    """`USER_GUIDE.md` 7.1절 코어 설정 수, 합계, 범주별 항목 수 대조"""
    guide = (root / "docs" / "user_guide.md").read_text(encoding="utf-8")
    section = _section_text(guide, "### 7.1")
    if not section:
        return ["docs/user_guide.md: 7.1절 없음"]
    problems: list[str] = []
    core = [int(value) for value in re.findall(r"코어 설정 (\d+)개", section)]
    totals = [int(value) for value in re.findall(r"합친 (\d+)개 항목", section)]
    categories = dict(
        re.findall(r"^\s*- `(일반|해상도 및 분석|판별 기준|인코딩)`\((\d+)개", section, re.M)
    )
    expected_total = core_setting_count + 2
    if core != [core_setting_count]:
        problems.append(f"7.1절 코어 설정 수 {core} != CORE_SETTING_COUNT {core_setting_count}")
    if totals != [expected_total]:
        problems.append(f"7.1절 합계 {totals} != {expected_total}")
    if len(categories) != 4:
        problems.append(f"7.1절 범주별 항목 수 4개 누락: {sorted(categories)}")
    elif sum(int(value) for value in categories.values()) != expected_total:
        problems.append(
            f"7.1절 범주별 항목 수 합 {sum(int(v) for v in categories.values())} != {expected_total}"
        )
    return problems


def user_guide_preset_problems(root: pathlib.Path, presets: Sequence[str]) -> list[str]:
    """`USER_GUIDE.md` 2.3절 열 프리셋 목록과 순서 대조"""
    guide = (root / "docs" / "user_guide.md").read_text(encoding="utf-8")
    section = _section_text(guide, "### 2.3")
    match = re.search(r"열 프리셋\(([^)]*)\)", section)
    if match is None:
        return ["docs/user_guide.md: 2.3절 열 프리셋 목록 없음"]
    listed = re.findall(r"`([^`]+)`", match.group(1))
    if listed != list(presets):
        return [f"2.3절 열 프리셋 {listed} != 코드 {list(presets)}"]
    return []



def _table_blocks(lines: Sequence[str]) -> list[list[str]]:
    """Markdown 표 블록(헤더부터 연속 `|` 줄) 목록"""
    blocks: list[list[str]] = []
    index = 0
    while index < len(lines):
        if not lines[index].startswith("|"):
            index += 1
            continue
        block: list[str] = []
        while index < len(lines) and lines[index].startswith("|"):
            block.append(lines[index])
            index += 1
        blocks.append(block)
    return blocks


def _architecture_rows(arch_text: str) -> list[list[str]]:
    """`ARCHITECTURE.md` 3절 표(대표 진입점 헤더)의 데이터 행 목록"""
    rows: list[list[str]] = []
    for block in _table_blocks(arch_text.splitlines()):
        header = tuple(split_table_row(block[0]))
        if header != ARCH_HEADER:
            continue
        rows.extend(split_table_row(line) for line in block[2:])
    return rows


def architecture_entry_paths(root: pathlib.Path, arch_rel_path: str) -> tuple[list[str], list[str]]:
    """3절 표 `대표 진입점`의 짧은 `.py`를 패키지 경로와 결합한 경로와 문제 목록"""
    arch_text = (root / arch_rel_path).read_text(encoding="utf-8")
    paths: list[str] = []
    problems: list[str] = []
    for cells in _architecture_rows(arch_text):
        if len(cells) != len(ARCH_HEADER):
            problems.append(f"{arch_rel_path}: 3절 표 열 수 불일치 {cells}")
            continue
        package_tokens = re.findall(r"`([^`]+)`", cells[0])
        if not package_tokens:
            problems.append(f"{arch_rel_path}: 패키지 표기 없음 {cells[0]}")
            continue
        package = package_tokens[0]
        if package.endswith("/"):
            base = f"src/{package.rstrip('/')}/" if "직속" in package else f"src/{package}"
        else:
            base = f"src/{package}/"
        found = 0
        for token in re.findall(r"`([^`]+)`", cells[2]):
            match = _ENTRY_FILE_RE.match(token.split(" ", 1)[0])
            if match is None:
                continue
            found += 1
            rel_path = base + match.group(1)
            paths.append(rel_path)
            if not exists_exact_case(root, rel_path) or not (root / rel_path).is_file():
                problems.append(f"{arch_rel_path}: 대표 진입점 없음: {rel_path}")
        if found == 0:
            problems.append(f"{arch_rel_path}: 대표 진입점 .py 없음 {cells[0]}")
    return paths, problems



def _table_constants(root: pathlib.Path) -> dict[str, str]:
    """`src/service/`의 `*_TABLE*` 문자열 상수 이름 -> 값"""
    mapping: dict[str, str] = {}
    for path in sorted((root / "src" / "service").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            name: str | None = None
            value: ast.AST | None = None
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                name, value = node.targets[0].id, node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                name, value = node.target.id, node.value
            if (
                name is not None
                and "TABLE" in name
                and isinstance(value, ast.Constant)
                and isinstance(value.value, str)
            ):
                mapping[name] = value.value
    return mapping


def _documented_sqlite_tables(arch_text: str) -> tuple[list[str], list[str]]:
    """5.2절 표의 테이블 이름과 개수 표기 문제 목록"""
    lines = arch_text.splitlines()
    start = next((index for index, line in enumerate(lines) if line.startswith("### 5.2")), None)
    if start is None:
        return [], ["ARCHITECTURE.md: 5.2절 없음"]
    names: list[str] = []
    problems: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("### "):
            break
        if not line.startswith("|"):
            continue
        cells = split_table_row(line)
        if len(cells) < 2 or cells[0] == "영역":
            continue
        count_match = re.search(r"총 (\d+)개", cells[1])
        row_names = re.findall(r"`([a-z0-9_]+)`", cells[1])
        if count_match is not None and int(count_match.group(1)) != len(row_names):
            problems.append(f"5.2절 행 개수 {count_match.group(1)} != {len(row_names)}")
        names.extend(row_names)
    return names, problems


def sqlite_table_problems(root: pathlib.Path, arch_rel_path: str) -> list[str]:
    """`ARCHITECTURE.md` 5.2절 테이블 이름과 `src/service/` `*_TABLE*` 상수 양방향 대조"""
    arch_text = (root / arch_rel_path).read_text(encoding="utf-8")
    documented, problems = _documented_sqlite_tables(arch_text)
    code_values = set(_table_constants(root).values())
    documented_set = set(documented)
    problems.extend(
        f"5.2절에만 있고 코드 상수에 없음: {name}" for name in sorted(documented_set - code_values)
    )
    problems.extend(
        f"코드 상수에만 있고 5.2절에 없음: {name}" for name in sorted(code_values - documented_set)
    )
    if len(documented) != len(documented_set):
        problems.append("5.2절 테이블 이름 중복")
    return problems


def shortcut_count_problems(root: pathlib.Path, arch_rel_path: str, expected_count: int) -> list[str]:
    """`ARCHITECTURE.md`의 `N종 단축키` 표기와 `len(SHORTCUT_SPECS)` 대조"""
    arch_text = (root / arch_rel_path).read_text(encoding="utf-8")
    counts = [int(value) for value in re.findall(r"(\d+)종 단축키", arch_text)]
    if counts != [expected_count]:
        return [f"ARCHITECTURE.md 단축키 수 {counts} != SHORTCUT_SPECS {expected_count}"]
    return []


def skill_list_problems(root: pathlib.Path, arch_rel_path: str) -> list[str]:
    """`ARCHITECTURE.md` 6절 스킬 목록과 `.agents/skills/` 폴더 양방향 대조"""
    arch_text = (root / arch_rel_path).read_text(encoding="utf-8")
    row = next((line for line in arch_text.splitlines() if "[.agents/skills/]" in line), None)
    if row is None:
        return ["ARCHITECTURE.md: 6절 스킬 목록 행 없음"]
    documented = set(re.findall(r"`([a-z0-9-]+)`", row))
    skills_dir = root / ".agents" / "skills"
    actual = {path.name for path in skills_dir.iterdir() if path.is_dir()}
    problems = [
        f"ARCHITECTURE.md 6절에만 있고 스킬 폴더가 없음: {name}"
        for name in sorted(documented - actual)
    ]
    problems.extend(
        f"스킬 폴더에만 있고 6절 목록에 없음: {name}" for name in sorted(actual - documented)
    )
    return problems



def markdown_link_problems(root: pathlib.Path, rel_paths: Sequence[str]) -> list[str]:
    """문서와 스킬의 실제 상대 링크, `#` 앵커 대상 검사"""
    problems: list[str] = []
    for rel_path in rel_paths:
        path = root / rel_path
        if not exists_exact_case(root, rel_path) or not path.is_file():
            problems.append(f"{rel_path}: 링크 검사 대상 문서 없음")
            continue
        problems.extend(anchor_link_problems(root, rel_path, path.read_text(encoding="utf-8")))
    return problems


def claude_hook_problems(root: pathlib.Path) -> list[str]:  # noqa: C901 - 훅 설정 형식 검사 분기가 많아 한 흐름에 모음
    """`CLAUDE.md`, `.claude/settings.json`, `command_guard.py` 실행 모드 일치 검사"""
    claude_path = root / "CLAUDE.md"
    settings_path = root / ".claude" / "settings.json"
    guard_path = root / "scripts" / "hooks" / "command_guard.py"
    problems: list[str] = []
    for path, label in (
        (claude_path, "CLAUDE.md"),
        (settings_path, ".claude/settings.json"),
        (guard_path, "scripts/hooks/command_guard.py"),
    ):
        if not path.is_file():
            problems.append(f"{label}: 파일 없음")
    if problems:
        return problems
    claude = claude_path.read_text(encoding="utf-8")
    guard = guard_path.read_text(encoding="utf-8")
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    if "@AGENTS.md" not in claude:
        problems.append("CLAUDE.md: @AGENTS.md 진입점 없음")
    if not (root / "AGENTS.md").is_file():
        problems.append("CLAUDE.md: @AGENTS.md 대상 파일 없음")
    if "command_guard.py" not in claude:
        problems.append("CLAUDE.md: command_guard.py 구현 참조 없음")
    modes = set(re.findall(r'mode == "([a-z-]+)"', guard))
    if not {"pre-bash", "pre-agy"} <= modes:
        problems.append(f"command_guard.py: 지원 모드 누락 {sorted(modes)}")
    if "def check_cline_payload(" not in guard:
        problems.append("command_guard.py: check_cline_payload 진입점 없음")
    hooks = settings.get("hooks", {}).get("PreToolUse") if isinstance(settings, dict) else None
    if not isinstance(hooks, list) or not hooks:
        return [*problems, ".claude/settings.json: PreToolUse 훅 없음"]
    for entry in hooks:
        if not isinstance(entry, dict):
            problems.append(".claude/settings.json: PreToolUse 항목 형식 오류")
            continue
        matcher = entry.get("matcher")
        if not isinstance(matcher, str) or f"PreToolUse({matcher})" not in claude:
            problems.append(f"CLAUDE.md: PreToolUse({matcher}) 표기 없음")
        hook_list = entry.get("hooks")
        if not isinstance(hook_list, list) or not hook_list:
            problems.append(".claude/settings.json: hooks 배열 없음")
            continue
        for hook in hook_list:
            command = hook.get("command") if isinstance(hook, dict) else None
            if not isinstance(command, str) or "scripts/hooks/command_guard.py" not in command:
                problems.append(".claude/settings.json: command_guard.py 호출 없음")
                continue
            mode_match = re.search(r"command_guard\.py\"?\s+([a-z-]+)", command)
            if mode_match is None or mode_match.group(1) not in modes:
                problems.append(f"command_guard.py: 설정 모드 미지원 {command}")
    return problems


_PRECOMMIT_THREADS_RE = re.compile(r"--threads\s+(\d+)")
_RUNNER_THREADS_RE = re.compile(r"PYRIGHT_THREADS\s*:\s*int\s*=\s*(\d+)")


def pyright_threads_problems(root: pathlib.Path) -> list[str]:
    """`scripts/hooks/pre-commit`의 `--threads`와 `scripts/check_runner.py` `PYRIGHT_THREADS` 일치"""
    hook_text = (root / "scripts" / "hooks" / "pre-commit").read_text(encoding="utf-8")
    runner_text = (root / "scripts" / "check_runner.py").read_text(encoding="utf-8")
    hook_match = _PRECOMMIT_THREADS_RE.search(hook_text)
    runner_match = _RUNNER_THREADS_RE.search(runner_text)
    problems: list[str] = []
    if hook_match is None:
        problems.append("scripts/hooks/pre-commit: --threads 값 없음")
    if runner_match is None:
        problems.append("scripts/check_runner.py: PYRIGHT_THREADS 없음")
    if problems:
        return problems
    assert hook_match is not None and runner_match is not None
    if hook_match.group(1) != runner_match.group(1):
        problems.append(
            "pre-commit --threads "
            f"{hook_match.group(1)} != PYRIGHT_THREADS {runner_match.group(1)}"
        )
    return problems



def review_log_entries(text: str) -> list[tuple[int, str, list[tuple[str, str]]]]:
    """`REVIEW_LOG.md` 완료 구간 줄의 (줄 번호, 줄, 해시 범위 목록)"""
    entries: list[tuple[int, str, list[tuple[str, str]]]] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if "**완료 구간" in line:
            entries.append((line_no, line, _REVIEW_RANGE_RE.findall(line)))
    return entries


def git_env() -> dict[str, str]:
    """`GIT_*` 상속 변수를 제거한 Git 서브프로세스 환경

    - `pre-commit` 훅이 자식 프로세스에 넘긴 `GIT_DIR`, `GIT_INDEX_FILE` 등이 남으면
      임시 저장소의 Git 호출이 부모 저장소를 대상으로 실행되어 조회 결과가 뒤바뀜
    """
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def git_command(root: pathlib.Path, *args: str) -> list[str]:
    """저장소 루트를 safe.directory로 신뢰 지정한 Git 명령줄"""
    return ["git", "-c", f"safe.directory={root.resolve().as_posix()}", *args]


def _git_succeeds(root: pathlib.Path, args: Sequence[str]) -> bool:
    """짧은 Git 조회 명령의 성공 여부"""
    try:
        result = subprocess.run(
            git_command(root, *args),
            cwd=str(root),
            env=git_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _is_ancestor(root: pathlib.Path, ancestor: str, descendant: str) -> bool:
    """`ancestor`가 `descendant`의 조상인지 판정"""
    return _git_succeeds(root, ["merge-base", "--is-ancestor", ancestor, descendant])


def review_log_problems(
    root: pathlib.Path, rel_path: str, use_git: bool, max_entries: int = REVIEW_LOG_MAX_ENTRIES
) -> list[str]:
    """`REVIEW_LOG.md` 완료 구간 수, 해시 형식, 커밋 실존과 조상 단조성 검사

    - 한 줄에 재감사 범위가 덧붙은 기존 기록은 첫 범위 시작과 마지막 범위 끝을 구간으로 봄
    - `.git`이 없는 스테이징 사본에서는 수와 형식 검사만 수행
    """
    path = root / rel_path
    if not path.is_file():
        return [f"{rel_path}: 리뷰 기록 파일 없음"]
    entries = review_log_entries(path.read_text(encoding="utf-8"))
    problems: list[str] = []
    if len(entries) > max_entries:
        problems.append(f"{rel_path}: 완료 구간 {len(entries)}건 (상한 {max_entries}건 초과)")
    for line_no, line, found in entries:
        if not found:
            problems.append(f"{rel_path}:{line_no} 완료 구간 해시 범위 없음")
            continue
        for token in _BACKTICK_TOKEN_RE.findall(line):
            if (
                _HEX_TOKEN_RE.fullmatch(token)
                and len(token) >= HASH_CANDIDATE_MIN_LENGTH
                and not HASH_MIN_LENGTH <= len(token) <= HASH_MAX_LENGTH
            ):
                problems.append(f"{rel_path}:{line_no} 해시 길이 형식 오류: {token}")
    if not use_git or not (root / ".git").exists():
        return problems
    previous_end: str | None = None
    for line_no, _line, found in entries:
        if not found:
            continue
        start, end = found[0][0], found[-1][1]
        for ancestor, descendant in found:
            if not _git_succeeds(root, ["cat-file", "-e", f"{ancestor}^{{commit}}"]):
                problems.append(f"{rel_path}:{line_no} 커밋 없음: {ancestor}")
            if not _git_succeeds(root, ["cat-file", "-e", f"{descendant}^{{commit}}"]):
                problems.append(f"{rel_path}:{line_no} 커밋 없음: {descendant}")
            if not _is_ancestor(root, ancestor, descendant):
                problems.append(f"{rel_path}:{line_no} 구간 순서 오류: {ancestor} !<= {descendant}")
        if previous_end is not None and not _is_ancestor(root, previous_end, start):
            problems.append(f"{rel_path}:{line_no} 조상 단조성 오류: {previous_end} !<= {start}")
        previous_end = end
    return problems


def _forbidden_char_labels(root: pathlib.Path) -> dict[str, str]:
    """`retired_terms.json`의 금지 비ASCII 문자 -> 이름"""
    registry = load_json_mapping(root, RETIRED_TERMS_REL_PATH)
    chars = registry.get("forbidden_chars")
    if not isinstance(chars, list):
        return {}
    labels: dict[str, str] = {}
    for item in chars:
        if isinstance(item, dict) and isinstance(item.get("char"), str) and isinstance(item.get("label"), str):
            labels[item["char"]] = item["label"]
    return labels


def _iter_scanned_text_files(root: pathlib.Path) -> list[pathlib.Path]:
    """전역 금지 문자 검사 대상 `.md`와 `src/**/*.py` 파일"""
    files = [
        path
        for path in sorted(root.rglob("*.md"))
        if not any(part in IGNORED_SCAN_DIRS for part in path.parts)
    ]
    files.extend(sorted((root / "src").rglob("*.py")))
    return files


def non_ascii_counts(root: pathlib.Path) -> dict[tuple[str, str], int]:
    """파일과 금지 문자 이름별 출현 횟수"""
    labels = _forbidden_char_labels(root)
    counts: dict[tuple[str, str], int] = {}
    for path in _iter_scanned_text_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        rel_path = path.relative_to(root).as_posix()
        for char, label in labels.items():
            number = text.count(char)
            if number:
                counts[(rel_path, label)] = number
    return counts


def non_ascii_problems(root: pathlib.Path, baseline: Sequence[Mapping[str, Any]]) -> list[str]:
    """금지 비ASCII 문자 회귀 검사

    - 기준선에 없거나 기준선보다 많은 출현만 실패로 보고해 기존 `src/` 위반과 신규 회귀를 구분
    """
    allowed = {
        (str(item.get("path")), str(item.get("label"))): int(item.get("count", 0))
        for item in baseline
    }
    problems: list[str] = []
    for (rel_path, label), count in sorted(non_ascii_counts(root).items()):
        limit = allowed.get((rel_path, label), 0)
        if count > limit:
            problems.append(f"{rel_path}: 금지 문자 '{label}' {count}건 (기준선 {limit}건)")
    return problems



_HYGIENE_LIST_KEYS: tuple[str, ...] = (
    "forbidden_exact_names",
    "forbidden_dir_parts",
    "forbidden_prefixes",
    "forbidden_suffixes",
    "forbidden_substrings",
)


def hygiene_rules_schema_problems(root: pathlib.Path, rules: Mapping[str, Any]) -> list[str]:
    """위생 규칙 JSON의 공용 금지 경로 목록과 `.gitignore` 샘플이 양쪽 소비자에서 일치하는지 검사"""
    from scripts import verify_hygiene
    from scripts.hooks import command_guard

    problems: list[str] = []
    for key in _HYGIENE_LIST_KEYS:
        values = rules.get(key)
        if not isinstance(values, list) or not values or not all(isinstance(item, str) for item in values):
            problems.append(f"{key}: 비어 있지 않은 문자열 배열이어야 함")
    samples = rules.get("gitignore_samples")
    if not isinstance(samples, list) or not samples:
        problems.append("gitignore_samples: 비어 있지 않은 배열이어야 함")
        return problems
    for index, sample in enumerate(samples, 1):
        if (
            isinstance(sample, dict)
            and isinstance(sample.get("path"), str)
            and isinstance(sample.get("rule"), str)
            and sample["path"]
        ):
            sample_path = sample["path"]
            if command_guard._check_add_paths(["--", sample_path]) is None:
                problems.append(f"command_guard: 대표 금지 경로를 막지 못함: {sample_path}")
            if verify_hygiene.is_forbidden_path(sample_path) is None:
                problems.append(f"verify_hygiene: 대표 금지 경로를 막지 못함: {sample_path}")
        else:
            problems.append(f"gitignore_samples[{index}]: path/rule 문자열이 필요함")
    return problems


def forbidden_sample_paths(rules: Mapping[str, Any]) -> list[str]:
    """`.gitignore` 교차 검증에 쓸 대표 금지 경로 목록"""
    samples = rules.get("gitignore_samples")
    if not isinstance(samples, list):
        return []
    return [
        sample["path"]
        for sample in samples
        if isinstance(sample, dict) and isinstance(sample.get("path"), str)
    ]


def _check_ignored(root: pathlib.Path, samples: Sequence[str]) -> set[str] | None:
    """`git check-ignore`로 무시되는 경로 집합, Git 확인 불가 시 None"""
    try:
        result = subprocess.run(
            git_command(root, "check-ignore", "--no-index", "--", *samples),
            cwd=str(root),
            env=git_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode not in (0, 1):
        return None
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


@dataclass(frozen=True)
class _GitignoreRule:
    """`.gitignore` 한 줄의 패턴과 적용 범위"""

    regex: re.Pattern[str]
    negated: bool
    directory_only: bool
    anchored: bool

    def matches(self, path: str, is_dir: bool) -> bool:
        """상대 경로 후보가 규칙에 맞는지 판별"""
        if self.directory_only and not is_dir:
            return False
        target = path if self.anchored else path.rsplit("/", 1)[-1]
        return self.regex.fullmatch(target) is not None


def _trim_gitignore_spaces(line: str) -> str:
    """이스케이프되지 않은 줄 끝 공백 제거"""
    while line.endswith(" ") and not line.endswith("\\ "):
        line = line[:-1]
    return line


def _gitignore_glob_regex(pattern: str) -> str:
    """경로 구분자를 넘지 않는 `.gitignore` 글롭 정규식 조각 변환"""
    parts: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if pattern.startswith("**/", index):
                parts.append("(?:.*/)?")
                index += 3
            elif pattern.startswith("**", index):
                parts.append(".*")
                index += 2
            else:
                parts.append("[^/]*")
                index += 1
        elif char == "?":
            parts.append("[^/]")
            index += 1
        elif char == "[":
            end = pattern.find("]", index + 1)
            if end == -1:
                parts.append(re.escape(char))
                index += 1
            else:
                body = pattern[index + 1:end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                parts.append(f"[{body}]")
                index = end + 1
        elif char == "\\" and index + 1 < len(pattern):
            parts.append(re.escape(pattern[index + 1]))
            index += 2
        else:
            parts.append(re.escape(char))
            index += 1
    return "".join(parts)


def _parse_gitignore_rules(text: str) -> list[_GitignoreRule]:
    """`.gitignore` 본문을 순서 보존 규칙 목록으로 해석"""
    rules: list[_GitignoreRule] = []
    for raw_line in text.splitlines():
        line = _trim_gitignore_spaces(raw_line)
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        if negated:
            line = line[1:]
        directory_only = line.endswith("/")
        if directory_only:
            line = line[:-1]
        if not line:
            continue
        anchored = line.startswith("/") or "/" in line
        line = line.removeprefix("/")
        regex = re.compile(_gitignore_glob_regex(line))
        rules.append(
            _GitignoreRule(
                regex=regex,
                negated=negated,
                directory_only=directory_only,
                anchored=anchored,
            )
        )
    return rules


def _gitignore_ignores_path(rules: Sequence[_GitignoreRule], rel_path: str) -> bool:
    """경로와 조상 디렉터리에 규칙을 순서대로 적용해 무시 여부 판정

    - 마지막 일치 규칙이 이기며 무시된 조상 디렉터리 안쪽은 다시 포함할 수 없음
    """
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm.removeprefix("./")
    parts = [part for part in norm.split("/") if part]
    for index in range(1, len(parts) + 1):
        prefix = "/".join(parts[:index])
        is_dir = index < len(parts)
        ignored = False
        for rule in rules:
            if rule.matches(prefix, is_dir):
                ignored = not rule.negated
        if ignored:
            return True
    return False


def _python_ignored(root: pathlib.Path, samples: Sequence[str]) -> set[str] | None:
    """`.gitignore`를 순수 파이썬 규칙으로 해석한 무시 경로 집합. 파일이 없으면 None"""
    path = root / ".gitignore"
    if not path.is_file():
        return None
    rules = _parse_gitignore_rules(path.read_text(encoding="utf-8", errors="replace"))
    return {sample for sample in samples if _gitignore_ignores_path(rules, sample)}


def gitignore_ignore_problems(root: pathlib.Path, rules: Mapping[str, Any], use_git: bool) -> list[str]:
    """`.gitignore`가 위생 규칙의 대표 금지 경로를 모두 무시하는지 교차 검증

    - `.git`이 없는 스테이징 사본에서는 격리된 `.gitignore`를 순수 파이썬 규칙으로 해석해 검사
    """
    samples = forbidden_sample_paths(rules)
    problems = [f"gitignore_samples 비어 있음: {len(samples)}"] if not samples else []
    if not samples:
        return problems
    if use_git and (root / ".git").exists():
        ignored = _check_ignored(root, samples)
        if ignored is None:
            return [*problems, ".gitignore: git check-ignore 확인 실패"]
    else:
        ignored = _python_ignored(root, samples)
        if ignored is None:
            return [*problems, ".gitignore 파일 없음"]
    problems.extend(f"{path}: .gitignore에서 무시되지 않음" for path in samples if path not in ignored)
    return problems

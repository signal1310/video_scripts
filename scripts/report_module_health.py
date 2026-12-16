"""모듈 건강 리포트 스크립트

- 정기 통합 리뷰가 읽는 읽기 전용 진단 도구이며 `check.ps1` 검증에는 넣지 않음
- Git 핫스팟 규칙: 최근 300커밋 중 한 커밋이 바꾼 전체 파일 수가 20개 초과면 대량 이동/개명으로 보고 제외하고,
  남은 커밋이 바꾼 `src/` 아래 `.py` 파일마다 커밋 수를 세어 파일 전체 분기 수 합계와 곱함
- 클래스 형태는 메서드 50개 이상 또는 `__init__`의 `self.<속성>` 대입 25개 이상, 디미터 체인은 속성 4개 이상,
  테스트 비공개 접근은 `self`가 아닌 객체의 단일 밑줄(`_`) 속성/메서드 접근을 셈
- 테스트 비공개 접근의 모듈 매핑 한계: 임포트 그래프가 아니라 객체 이름과 `src/` 파일 이름의 밑줄 토큰 일치만 봄
  같은 토큰이 여러 모듈에 걸리면 토큰이 더 많이 맞는 쪽, 그다음 이름이 짧은 쪽을 고르고, 맞는 모듈이 없으면
  `(미매핑)` 한 줄로 묶음
- 별칭(`alias = obj`)이나 팩토리 반환 객체는 원래 모듈로 되돌리지 못함
- 출력 임계값은 계획 설계에서 고정한 값이며 바꾸려면 사용자 확인이 필요함
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import subprocess
import sys
from dataclasses import dataclass

REPO_ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.verify_module_size import (  # noqa: E402
    _import_targets,  # pyright: ignore[reportPrivateUsage]
    _split_module_relative,  # pyright: ignore[reportPrivateUsage]
)

GIT_HISTORY_WINDOW: int = 300
BULK_COMMIT_FILES: int = 20
FAN_OUT_THRESHOLD: int = 25
CLASS_METHOD_THRESHOLD: int = 50
INIT_FIELD_THRESHOLD: int = 25
CHAIN_MIN_LENGTH: int = 4
TOP_LIMIT: int = 10
SRC_DIR: str = "src"
TESTS_DIR: str = "tests"
COMMIT_MARKER_PREFIX: str = "commit "
MIN_LABEL_TOKEN_LENGTH: int = 3
UNMAPPED_LABEL: str = "(미매핑)"
SECTION_TITLES: tuple[str, ...] = (
    "1. Git 핫스팟",
    "2. src Fan-Out",
    "3. 클래스 형태",
    "4. 디미터 체인",
    "5. tests 비공개 접근",
)

# - McCabe 유사 분기로 세는 AST 노드. 함수 진입 1은 파일 전체 합계에서 상수가 되므로 세지 않음
BRANCH_NODES: tuple[type[ast.AST], ...] = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.IfExp,
    ast.Assert,
    ast.ExceptHandler,
    ast.match_case,
)


@dataclass(frozen=True)
class GitHotspot:
    """핫스팟 한 줄(경로, 커밋 수, 분기 합계)"""

    path: str
    commits: int
    complexity: int

    @property
    def score(self) -> int:
        """커밋 수와 분기 합계의 곱"""
        return self.commits * self.complexity


@dataclass(frozen=True)
class ClassShape:
    """클래스 형태 한 줄(경로, 클래스 이름, 메서드 수, `__init__` 필드 수)"""

    path: str
    name: str
    methods: int
    init_fields: int


def read_sources(root: pathlib.Path, directory: str) -> dict[str, str]:
    """`root/<directory>` 아래 `.py` 파일을 POSIX 상대 경로별 본문으로 읽음"""
    base = root / directory
    sources: dict[str, str] = {}
    if not base.is_dir():
        return sources
    for file_path in sorted(base.rglob("*.py")):
        if "__pycache__" in file_path.parts:
            continue
        rel_path = file_path.relative_to(root).as_posix()
        sources[rel_path] = file_path.read_text(encoding="utf-8", errors="replace")
    return sources


def _parse(source: str) -> ast.Module | None:
    """구문 오류가 있으면 None, 아니면 AST 반환"""
    try:
        return ast.parse(source)
    except SyntaxError:
        return None


def _record_commit(paths: set[str], bulk_threshold: int, counts: dict[str, int]) -> None:
    """커밋 하나가 바꾼 전체 경로를 대량 변경 여부로 거른 뒤 `src/` `.py`만 집계"""
    if not paths or len(paths) > bulk_threshold:
        return
    for path in paths:
        if path.startswith(f"{SRC_DIR}/") and path.endswith(".py"):
            counts[path] = counts.get(path, 0) + 1


def parse_git_history(log_text: str, bulk_threshold: int = BULK_COMMIT_FILES) -> dict[str, int]:
    """`git log --name-only --pretty=format:commit %H` 출력을 경로별 커밋 수로 집계

    - 빈 줄은 커밋 구분자가 아니며 `commit `로 시작하는 줄마다 새 커밋을 염
    - 전체 변경 파일 수가 `bulk_threshold` 초과인 커밋은 대량 이동/개명으로 보고 제외
    """
    counts: dict[str, int] = {}
    current: set[str] = set()
    for line in log_text.splitlines():
        stripped = line.strip()
        if stripped.startswith(COMMIT_MARKER_PREFIX):
            _record_commit(current, bulk_threshold, counts)
            current = set()
        elif stripped:
            current.add(stripped)
    _record_commit(current, bulk_threshold, counts)
    return counts


def read_git_history(repo_root: pathlib.Path) -> str | None:
    """저장소의 최근 커밋 이름 목록을 읽고, git 실행 실패 시 None 반환"""
    try:
        result = subprocess.run(
            [
                "git",
                "--no-pager",
                "-C",
                str(repo_root),
                "log",
                "--name-only",
                f"--pretty=format:{COMMIT_MARKER_PREFIX}%H",
                "-n",
                str(GIT_HISTORY_WINDOW),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def count_branches(source: str) -> int:
    """파일 전체의 McCabe 유사 분기 수 합계"""
    tree = _parse(source)
    if tree is None:
        return 0
    return sum(isinstance(node, BRANCH_NODES) for node in ast.walk(tree))


def collect_complexity(sources: dict[str, str]) -> dict[str, int]:
    """경로별 분기 수 합계"""
    return {path: count_branches(source) for path, source in sources.items()}


def build_git_hotspots(
    commit_counts: dict[str, int],
    complexity: dict[str, int],
    top: int = TOP_LIMIT,
) -> list[GitHotspot]:
    """커밋 수 x 분기 합계가 큰 순서로 핫스팟 목록을 만듦"""
    hotspots = [
        GitHotspot(path=path, commits=commits, complexity=complexity.get(path, 0))
        for path, commits in commit_counts.items()
    ]
    hotspots = [item for item in hotspots if item.score > 0]
    hotspots.sort(key=lambda item: (-item.score, -item.commits, item.path))
    return hotspots[:top]


def collect_fan_out(sources: dict[str, str]) -> dict[str, int]:
    """`src` 모듈별로 임포트하는 다른 `src` 모듈 수(Ce)를 셈

    - 임포트 구문이 `src/` 모듈 점 이름으로 해석될 때만 세고 자기 자신은 제외
    - 패키지 `__init__.py` 재수출 때문에 생기는 간접 간선은 임포트 문 그대로만 셈
    """
    registry: dict[str, str] = {}
    for rel_path in sources:
        dotted, _is_package = _split_module_relative(rel_path)
        registry[dotted] = rel_path
    fan_out: dict[str, int] = {}
    for rel_path, source in sources.items():
        dotted, is_package = _split_module_relative(rel_path)
        tree = _parse(source)
        targets: set[str] = set()
        if tree is not None:
            for node in ast.walk(tree):
                if not isinstance(node, (ast.Import, ast.ImportFrom)):
                    continue
                for target_dotted in _import_targets(dotted, is_package, node):
                    target_rel = registry.get(target_dotted)
                    if target_rel is not None and target_rel != rel_path:
                        targets.add(target_rel)
        fan_out[rel_path] = len(targets)
    return fan_out


def build_fan_out(sources: dict[str, str], threshold: int = FAN_OUT_THRESHOLD) -> list[tuple[str, int]]:
    """Ce가 임계값 이상인 모듈을 큰 순서로 반환"""
    fan_out = collect_fan_out(sources)
    rows = [(path, count) for path, count in fan_out.items() if count >= threshold]
    rows.sort(key=lambda row: (-row[1], row[0]))
    return rows[:TOP_LIMIT]


def _count_init_fields(init_node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """`__init__`에서 `self.<속성>`으로 대입하는 필드 이름 수(중복 제외)"""
    names: set[str] = set()
    for node in ast.walk(init_node):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store)
            and isinstance(node.value, ast.Name)
            and node.value.id == "self"
        ):
            names.add(node.attr)
    return len(names)


def _class_shape(rel_path: str, class_node: ast.ClassDef) -> ClassShape:
    """클래스 하나의 메서드 수와 `__init__` 필드 수"""
    methods = [node for node in class_node.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    init_node = next((node for node in methods if node.name == "__init__"), None)
    return ClassShape(
        path=rel_path,
        name=class_node.name,
        methods=len(methods),
        init_fields=_count_init_fields(init_node) if init_node is not None else 0,
    )


def collect_class_shapes(sources: dict[str, str]) -> list[ClassShape]:
    """모든 클래스의 형태를 수집"""
    shapes: list[ClassShape] = []
    for rel_path, source in sources.items():
        tree = _parse(source)
        if tree is None:
            continue
        shapes.extend(
            _class_shape(rel_path, node) for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
        )
    return shapes


def build_class_shapes(sources: dict[str, str]) -> list[ClassShape]:
    """메서드 50개 이상 또는 `__init__` 필드 25개 이상인 클래스를 임계값 대비 초과 비율 순으로 반환"""
    shapes = [
        shape
        for shape in collect_class_shapes(sources)
        if shape.methods >= CLASS_METHOD_THRESHOLD or shape.init_fields >= INIT_FIELD_THRESHOLD
    ]

    def _severity(shape: ClassShape) -> tuple[int, int, int, str, str]:
        ratio = max(shape.methods * INIT_FIELD_THRESHOLD, shape.init_fields * CLASS_METHOD_THRESHOLD)
        return (-ratio, -shape.methods, -shape.init_fields, shape.path, shape.name)

    shapes.sort(key=_severity)
    return shapes[:TOP_LIMIT]


def attribute_chain_length(node: ast.Attribute) -> int:
    """속성 노드에서 시작해 뿌리까지 이어지는 속성 개수(`self.a.b.c.d`는 4)"""
    length = 0
    current: ast.expr = node
    while isinstance(current, ast.Attribute):
        length += 1
        current = current.value
    return length


def _parent_map(tree: ast.AST) -> dict[int, ast.AST]:
    """자식 노드 id별 부모 노드 매핑"""
    parents: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
    return parents


def count_long_attribute_chains(source: str, min_length: int = CHAIN_MIN_LENGTH) -> int:
    """`self.a.b.c.d`처럼 속성 4개 이상인 체인 수(바깥쪽 체인 하나로 셈)"""
    tree = _parse(source)
    if tree is None:
        return 0
    parents = _parent_map(tree)
    count = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or attribute_chain_length(node) < min_length:
            continue
        parent = parents.get(id(node))
        if isinstance(parent, ast.Attribute) and parent.value is node:
            continue
        count += 1
    return count


def build_demeter_chains(
    sources: dict[str, str],
    min_length: int = CHAIN_MIN_LENGTH,
) -> list[tuple[str, int]]:
    """체인이 있는 파일을 많은 순서로 반환"""
    rows = [
        (path, count_long_attribute_chains(source, min_length))
        for path, source in sources.items()
    ]
    rows = [row for row in rows if row[1] > 0]
    rows.sort(key=lambda row: (-row[1], row[0]))
    return rows[:TOP_LIMIT]


def _is_single_underscore(attr: str) -> bool:
    """단일 밑줄로 시작하는 이름인지(`_x`는 참, `__x__`는 거짓)"""
    return attr.startswith("_") and not attr.startswith("__")


def _object_label(value: ast.expr) -> str | None:
    """비공개 접근 대상 객체의 이름(`obj`, `self.helper`, `make_client()`)"""
    if isinstance(value, ast.Name):
        return None if value.id == "self" else value.id
    if isinstance(value, ast.Attribute):
        return value.attr
    if isinstance(value, ast.Call):
        if isinstance(value.func, ast.Name):
            return value.func.id
        if isinstance(value.func, ast.Attribute):
            return value.func.attr
    return None


def _stem_tokens(rel_path: str) -> set[str]:
    """파일 줄기 이름의 밑줄 토큰"""
    stem = pathlib.PurePosixPath(rel_path).stem
    return {token for token in stem.lower().split("_") if token}


def _match_src_module(label: str, module_tokens: dict[str, set[str]]) -> str | None:
    """객체 이름의 토큰과 `src` 파일 줄기 토큰이 겹치는 모듈을 고름

    - 토큰이 더 많이 겹치는 쪽, 같으면 줄기 토큰이 적은(이름이 짧은) 쪽, 그다음 경로순
    """
    label_tokens = {token for token in label.lower().split("_") if len(token) >= MIN_LABEL_TOKEN_LENGTH}
    if not label_tokens:
        return None
    candidates: list[tuple[int, int, str]] = []
    for path, stem_tokens in module_tokens.items():
        matched = len(label_tokens & stem_tokens)
        if matched:
            candidates.append((-matched, len(stem_tokens), path))
    if not candidates:
        return None
    return min(candidates)[2]


def collect_private_access(
    tests_sources: dict[str, str],
    src_sources: dict[str, str],
) -> dict[str, int]:
    """`tests`의 비-`self` 단일 밑줄 속성 접근을 `src` 모듈별로 집계

    - 객체 이름 토큰과 `src` 파일 줄기 토큰이 겹치는 모듈로 귀속하고, 못 찾으면 `(미매핑)`
    - 임포트 별칭, 팩토리 반환 객체, 지역 변수 재할당은 구분하지 않는 단순 휴리스틱
    """
    module_tokens = {path: _stem_tokens(path) for path in src_sources}
    counts: dict[str, int] = {}
    for source in tests_sources.values():
        tree = _parse(source)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute) or not _is_single_underscore(node.attr):
                continue
            label = _object_label(node.value)
            if label is None:
                continue
            module = _match_src_module(label, module_tokens)
            key = module if module is not None else UNMAPPED_LABEL
            counts[key] = counts.get(key, 0) + 1
    return counts


def build_private_access(
    tests_sources: dict[str, str],
    src_sources: dict[str, str],
) -> list[tuple[str, int]]:
    """비공개 접근이 많은 `src` 모듈을 큰 순서로 반환"""
    rows = list(collect_private_access(tests_sources, src_sources).items())
    rows.sort(key=lambda row: (-row[1], row[0]))
    return rows[:TOP_LIMIT]


def _section_lines(title: str, header: str, rows: list[str]) -> list[str]:
    """섹션 제목, 열 머리글, 행 목록 또는 `(없음)`을 출력 줄로 만듦"""
    return [f"## {title}", header, *(rows or ["(없음)"]), ""]


def render_report(
    hotspots: list[GitHotspot],
    fan_out: list[tuple[str, int]],
    shapes: list[ClassShape],
    chains: list[tuple[str, int]],
    private_access: list[tuple[str, int]],
    git_note: str | None = None,
) -> list[str]:
    """다섯 섹션을 고정 순서로 출력할 줄 목록으로 만듦"""
    lines = [
        "# 모듈 건강 리포트",
        f"- 임계값: 최근 {GIT_HISTORY_WINDOW}커밋, 대량 변경 {BULK_COMMIT_FILES}파일, "
        f"Ce {FAN_OUT_THRESHOLD}, 메서드 {CLASS_METHOD_THRESHOLD}, "
        f"필드 {INIT_FIELD_THRESHOLD}, 체인 {CHAIN_MIN_LENGTH}, 상위 {TOP_LIMIT}",
        "",
    ]
    hotspot_rows = [
        f"{item.score}  {item.commits}  {item.complexity}  {item.path}" for item in hotspots
    ]
    if git_note is not None:
        hotspot_rows.append(git_note)
    lines.extend(
        _section_lines(
            SECTION_TITLES[0],
            "score  commits  complexity  path",
            hotspot_rows,
        )
    )
    lines.extend(
        _section_lines(
            SECTION_TITLES[1],
            "Ce  path",
            [f"{count}  {path}" for path, count in fan_out],
        )
    )
    lines.extend(
        _section_lines(
            SECTION_TITLES[2],
            "methods  init_fields  path  class",
            [f"{shape.methods}  {shape.init_fields}  {shape.path}  {shape.name}" for shape in shapes],
        )
    )
    lines.extend(
        _section_lines(
            SECTION_TITLES[3],
            "chains  path",
            [f"{count}  {path}" for path, count in chains],
        )
    )
    lines.extend(
        _section_lines(
            SECTION_TITLES[4],
            "count  src_module",
            [f"{count}  {path}" for path, count in private_access],
        )
    )
    return lines


def main(argv: list[str] | None = None, repo_root: pathlib.Path | None = None) -> int:
    """CLI 진입점: 모듈 건강 리포트를 표준 출력으로 인쇄"""
    parser = argparse.ArgumentParser(description="정기 통합 리뷰용 모듈 건강 리포트를 인쇄합니다.")
    parser.parse_args(argv)

    if repo_root is None:
        repo_root = pathlib.Path(__file__).resolve().parent.parent
    src_sources = read_sources(repo_root, SRC_DIR)
    tests_sources = read_sources(repo_root, TESTS_DIR)

    log_text = read_git_history(repo_root)
    git_note: str | None = None
    commit_counts: dict[str, int] = {}
    if log_text is None:
        git_note = "(git 로그를 읽지 못했습니다)"
    else:
        commit_counts = parse_git_history(log_text)

    lines = render_report(
        hotspots=build_git_hotspots(commit_counts, collect_complexity(src_sources)),
        fan_out=build_fan_out(src_sources),
        shapes=build_class_shapes(src_sources),
        chains=build_demeter_chains(src_sources),
        private_access=build_private_access(tests_sources, src_sources),
        git_note=git_note,
    )
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


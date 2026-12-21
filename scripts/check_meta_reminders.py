"""메타 문서 건강 상태를 안내하는 알림 스크립트

- 정기 리뷰 주기, 계획 적용 범위 겹침, 메타 문서 크기/긴 줄/H1 개수를 안내
- 작업 트리에서 바뀐 파일의 모듈 크기, 파편/미참조, 화이트리스트 증가를 안내
- stdout에 한 줄씩만 출력하고 항상 종료 코드 0을 반환. git이나 파일이 없어도 실패하지 않음
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
import re
import subprocess
import sys
import tempfile

REPO_ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.verify_module_size import (  # noqa: E402
    SCAN_DIRS,
    SRC_DIR,
    Exceptions,
    check_sizes,
    count_lines,
    find_fragment_warnings,
    load_exceptions,
)

META_DOCS_REL_PATH: str = "scripts/meta_docs.json"
REVIEW_LOG_ROLE: str = "review_log"
INDEX_ROLE: str = "index"
SCOPE_FILE_NAME: str = "scope.json"
POLICY_CONTRACTS_REL_PATH: str = "docs/policy/contracts.json"
REVIEW_COMMIT_THRESHOLD: int = 5
LONG_LINE_BYTES: int = 1500
KILOBYTE: int = 1024
PLAN_ORDER_HEADER: tuple[str, ...] = (
    "계획",
    "상태",
    "선행 계획",
    "대기 사유",
)
ACTIVE_STATUS_VALUES: tuple[str, ...] = ("idea", "deciding", "ready", "running", "hold")
GIT_TIMEOUT_SECONDS: int = 60
# - `AGENTS.md` 1절의 900줄 이상 선제 검토 기준과 소폭 수정을 거르는 증가량
REVIEW_LINE_THRESHOLD: int = 900
REVIEW_GROWTH_LINES: int = 20
REVIEW_HASH_PATTERN: re.Pattern[str] = re.compile(r"`([0-9a-f]{7,40})`\s*~\s*`([0-9a-f]{7,40})`")
PLAN_LINK_PATTERN: re.Pattern[str] = re.compile(r"\[([a-z0-9-]+)\]\(\1/plan\.md\)")
FENCE_PATTERN: re.Pattern[str] = re.compile(r"(`{3,}|~{3,})")
H1_PATTERN: re.Pattern[str] = re.compile(r"# [^#]")


@dataclasses.dataclass(frozen=True)
class PlanScope:
    """색인의 계획 상태와 계획 폴더에 등록된 경로 글롭"""

    name: str
    status: str
    globs: tuple[str, ...]


def _read_text(path: pathlib.Path) -> str | None:
    """파일을 UTF-8로 읽고 없거나 읽지 못하면 None"""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def load_meta_docs(repo_root: pathlib.Path) -> dict[str, object]:
    """`scripts/meta_docs.json`을 읽고 해석할 수 없으면 빈 매핑

    - 검사 대상 사본에 매니페스트가 없으면 스크립트가 있는 저장소의 정의를 대신 읽음
    - 알림 스크립트이므로 잘못된 입력은 예외 대신 빈 결과로 처리
    """
    for base in (repo_root, REPO_ROOT):
        text = _read_text(base / META_DOCS_REL_PATH)
        if text is None:
            continue
        try:
            data: object = json.loads(text)
        except (ValueError, UnicodeError):
            return {}
        return data if isinstance(data, dict) else {}
    return {}


def _documents(meta_docs: dict[str, object]) -> list[dict[str, object]]:
    """매니페스트의 문서 항목 목록"""
    documents = meta_docs.get("documents")
    if not isinstance(documents, list):
        return []
    return [item for item in documents if isinstance(item, dict)]


def role_paths(meta_docs: dict[str, object], role: str) -> tuple[str, ...]:
    """역할 태그를 가진 문서 경로 목록(선언 순서 유지)"""
    paths: list[str] = []
    for document in _documents(meta_docs):
        roles = document.get("roles")
        path = document.get("path")
        if isinstance(roles, list) and role in roles and isinstance(path, str):
            paths.append(path)
    return tuple(paths)


def role_path(meta_docs: dict[str, object], role: str, default: str) -> str:
    """역할 태그 문서가 정확히 하나면 그 경로, 아니면 기본값"""
    paths = role_paths(meta_docs, role)
    return paths[0] if len(paths) == 1 else default


def doc_budgets(meta_docs: dict[str, object]) -> tuple[tuple[str, int], ...]:
    """문서별 크기 예산(KB)을 바이트 기준으로 변환한 목록"""
    budgets: list[tuple[str, int]] = []
    for document in _documents(meta_docs):
        path = document.get("path")
        kilobytes = document.get("size_budget_kb")
        if isinstance(path, str) and isinstance(kilobytes, int):
            budgets.append((path, kilobytes * KILOBYTE))
    return tuple(budgets)


def directory_budgets(meta_docs: dict[str, object]) -> tuple[tuple[str, int], ...]:
    """디렉터리별 문서 크기 예산(KB)을 바이트 기준으로 변환한 목록"""
    raw = meta_docs.get("directory_budgets_kb")
    if not isinstance(raw, dict):
        return ()
    return tuple(
        (directory, kilobytes * KILOBYTE)
        for directory, kilobytes in raw.items()
        if isinstance(directory, str) and isinstance(kilobytes, int)
    )


_META_DOCS: dict[str, object] = load_meta_docs(REPO_ROOT)
REVIEW_LOG_REL_PATH: str = role_path(
    _META_DOCS, REVIEW_LOG_ROLE, "docs/plans/review_log.md"
)
INDEX_REL_PATH: str = role_path(_META_DOCS, INDEX_ROLE, "docs/plans/index.md")


def _split_row(line: str) -> list[str]:
    """`| a | b |` 표 한 줄을 셀 목록으로 분해"""
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _load_scope_globs(path: pathlib.Path) -> tuple[str, ...]:
    """계획 폴더의 JSON에서 저장소 기준 상대 경로 배열을 읽음"""
    label = f"{path.parent.name}/{path.name}"
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"{label}: 적용 범위 파일을 UTF-8로 읽을 수 없음") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label}: {exc.lineno}행 {exc.colno}열 JSON 구문 오류") from exc
    if not isinstance(data, list):
        raise ValueError(f"{label}: 적용 범위는 경로 문자열 배열이어야 함")

    globs: list[str] = []
    for row, pattern in enumerate(data, 1):
        if (
            not isinstance(pattern, str)
            or pattern.strip() != pattern
            or "\\" in pattern
            or pathlib.PureWindowsPath(pattern).drive
            or any(part in {"", ".", ".."} for part in pattern.split("/"))
        ):
            raise ValueError(f"{label}: {row}번째 항목은 저장소 기준 상대 경로 또는 글롭이어야 함")
        globs.append(pattern)
    if len(globs) != len(set(globs)):
        raise ValueError(f"{label}: 적용 범위 경로 중복")
    return tuple(globs)


def parse_last_reviewed_commit(review_log_text: str) -> str | None:
    """REVIEW_LOG.md의 마지막 완료 구간 범위 끝 해시(`a` ~ `b`의 b)를 반환"""
    last_entry = ""
    for line in review_log_text.splitlines():
        # - 해시 범위가 실제로 적힌 완료 구간 줄만 반영함
        if "완료 구간" in line and REVIEW_HASH_PATTERN.search(line):
            last_entry = line
    if not last_entry:
        return None
    ranges = REVIEW_HASH_PATTERN.findall(last_entry)
    if not ranges:
        return None
    return ranges[-1][1]


def review_reminder(src_commits_since_review: list[str], last_commit: str) -> str | None:
    """마지막 리뷰 뒤 src 변경 커밋이 기준 이상이면 주기 리뷰 안내 한 줄"""
    if len(src_commits_since_review) < REVIEW_COMMIT_THRESHOLD:
        return None
    return (
        f"마지막 정기 리뷰({last_commit[:7]}) 뒤 src 변경 커밋 "
        f"{len(src_commits_since_review)}건, 정기 리뷰를 실행하세요"
    )


def parse_plan_scopes(index_text: str, plans_dir: pathlib.Path) -> list[PlanScope]:
    """처리 순서 표의 계획과 해당 폴더의 scope.json을 결합"""
    blocks = re.split(r"(?m)^## (.+)$", "\n".join(index_text.splitlines()))
    sections = dict(zip(blocks[1::2], blocks[2::2], strict=True))
    table = [line for line in sections.get("처리 순서", "").splitlines() if line.startswith("|")]
    if not table:
        return []
    if (
        tuple(_split_row(table[0])) != PLAN_ORDER_HEADER
        or len(table) < 2
        or _split_row(table[1]) != ["---"] * len(PLAN_ORDER_HEADER)
    ):
        raise ValueError("처리 순서 표의 열 또는 구분선 불일치")

    names: set[str] = set()
    scopes: list[PlanScope] = []
    for line in table[2:]:
        cells = _split_row(line)
        if len(cells) != len(PLAN_ORDER_HEADER):
            raise ValueError(f"처리 순서 표 행의 열 수 불일치: {line}")
        plan = PLAN_LINK_PATTERN.fullmatch(cells[0])
        status = re.fullmatch(r"`([^`]+)`", cells[1])
        if plan is None or status is None:
            raise ValueError(f"처리 순서 표에 계획 링크 또는 상태 누락: {line}")
        name = plan.group(1)
        if name in names:
            raise ValueError(f"처리 순서 표의 계획 중복: {name}")
        names.add(name)
        status_value = status.group(1)
        if status_value not in ACTIVE_STATUS_VALUES:
            raise ValueError(f"처리 순서 표의 상태 값이 허용 범위 밖: {status_value} ({line})")
        if status_value == "hold" and cells[3] in {"", "-"}:
            raise ValueError(f"처리 순서 표의 hold 계획에 대기 사유 누락: {name}")
        globs = _load_scope_globs(plans_dir / name / SCOPE_FILE_NAME)
        if not globs and status_value != "idea":
            raise ValueError(f"{name}/{SCOPE_FILE_NAME}: idea 외 상태에는 적용 범위가 필요함")
        scopes.append(PlanScope(name=name, status=status_value, globs=globs))
    unregistered = sorted(path.parent.name for path in plans_dir.glob(f"*/{SCOPE_FILE_NAME}") if path.parent.name not in names)
    if unregistered:
        raise ValueError(f"처리 순서 표에 없는 적용 범위: {', '.join(unregistered)}")
    return scopes


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """경로 글롭을 세그먼트 의미(`*`는 `/`를 넘지 않음)의 정규식으로 변환"""
    parts: list[str] = ["^"]
    index = 0
    length = len(pattern)
    while index < length:
        if pattern.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            parts.append(".*")
            index += 2
        elif pattern[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    parts.append("$")
    return re.compile("".join(parts))


def _path_in_scope(path: str, globs: tuple[str, ...]) -> bool:
    """경로가 글롭 목록 중 하나에 걸리는지 세그먼트 단위로 판정"""
    return any(_glob_to_regex(pattern).match(path) for pattern in globs)


def plan_scope_reminder(scopes: list[PlanScope], changed_paths: list[str]) -> list[str]:
    """변경 파일이 진행 중 계획의 적용 범위에 걸리면 계획 이름을 안내"""
    matched = [
        scope.name
        for scope in scopes
        if any(_path_in_scope(path, scope.globs) for path in changed_paths)
    ]
    if not matched:
        return []
    return [
        "변경 파일이 진행 중 계획의 적용 범위에 포함됩니다: "
        + ", ".join(matched)
        + " (계획 규칙 절 확인)"
    ]


def _contract_checks(contract: dict[str, object]) -> list[dict[str, object]]:
    """계약의 검사 항목(최상위 checks, threshold_checks, rows[].checks)을 중첩 symbols까지 펼쳐 모음"""
    items: list[dict[str, object]] = []
    for value in (contract.get("checks"), contract.get("threshold_checks")):
        if isinstance(value, list):
            items.extend(item for item in value if isinstance(item, dict))
    rows = contract.get("rows")
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            inner = row.get("checks")
            if isinstance(inner, list):
                items.extend(item for item in inner if isinstance(item, dict))
    flattened: list[dict[str, object]] = []
    for item in items:
        flattened.append(item)
        nested = item.get("symbols")
        if isinstance(nested, list):
            flattened.extend(entry for entry in nested if isinstance(entry, dict))
    return flattened


def load_contract_module_docs(repo_root: pathlib.Path) -> dict[str, tuple[str, ...]]:
    """contracts.json에서 기준 모듈 파일 경로 -> 관련 정책 문서 목록 매핑

    - 읽기나 해석에 실패하면 빈 매핑을 돌려 알림 실패가 검증을 막지 않게 함
    """
    text = _read_text(repo_root / POLICY_CONTRACTS_REL_PATH)
    if text is None:
        return {}
    try:
        data: object = json.loads(text)
    except (ValueError, UnicodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    contracts = data.get("contracts")
    if not isinstance(contracts, list):
        return {}
    mapping: dict[str, set[str]] = {}
    for contract in contracts:
        if not isinstance(contract, dict):
            continue
        doc = contract.get("policy_doc")
        if not isinstance(doc, str):
            continue
        modules = [contract.get("module"), contract.get("config_module")]
        modules.extend(check.get("module") for check in _contract_checks(contract))
        for module in modules:
            if isinstance(module, str):
                mapping.setdefault(module.replace(".", "/") + ".py", set()).add(doc)
    return {path: tuple(sorted(docs)) for path, docs in mapping.items()}


def policy_contract_reminder(
    module_docs: dict[str, tuple[str, ...]], changed_paths: list[str]
) -> list[str]:
    """변경된 기준 모듈 파일에 연결된 정책 문서 동기화 안내 목록"""
    matched: dict[str, set[str]] = {}
    for rel_path in changed_paths:
        docs = module_docs.get(rel_path)
        if docs:
            matched.setdefault(rel_path, set()).update(docs)
    return [
        f"{rel_path}: 정책 계약 기준 코드 변경, 관련 정책 문서 동기화 확인: "
        + ", ".join(sorted(matched[rel_path]))
        for rel_path in sorted(matched)
    ]


def _policy_contract_findings(repo_root: pathlib.Path) -> list[str]:
    """작업 트리에서 바뀐 기준 모듈에 연결된 정책 문서 동기화 안내"""
    module_docs = load_contract_module_docs(repo_root)
    if not module_docs:
        return []
    changed = _changed_paths(repo_root)
    if changed is None:
        return []
    return policy_contract_reminder(module_docs, changed)


def _count_h1(text: str) -> int:
    """펜스 코드 블록을 뺀 H1(`# 제목`) 개수"""
    count = 0
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in text.splitlines():
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        fence_match = FENCE_PATTERN.match(stripped)
        if fence_match is not None and indent <= 3:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif (
                marker[0] == fence_char
                and len(marker) >= fence_len
                and not stripped[len(marker) :].strip()
            ):
                in_fence = False
            continue
        if not in_fence and indent <= 3 and H1_PATTERN.match(stripped):
            count += 1
    return count


def _budget_findings(rel_path: str, path: pathlib.Path, limit: int) -> list[str]:
    """한 문서의 크기 예산, 1,500B 초과 줄, 다중 H1을 검사"""
    try:
        data = path.read_bytes()
    except OSError:
        return []
    findings: list[str] = []
    if len(data) > limit:
        findings.append(f"{rel_path}: {len(data)} bytes (문서 크기 예산 {limit} bytes 초과)")
    text = data.decode("utf-8", errors="replace")
    for line_number, line in enumerate(text.splitlines(), 1):
        size = len(line.encode("utf-8"))
        if size > LONG_LINE_BYTES:
            findings.append(f"{rel_path}:{line_number}: 한 줄 {size} bytes (긴 문단 정리 권장)")
    h1_count = _count_h1(text)
    if h1_count > 1:
        findings.append(f"{rel_path}: H1 제목 {h1_count}개 (1개 권장)")
    return findings


def collect_budget_findings(repo_root: pathlib.Path) -> list[str]:
    """상시 메타 문서, 용어 문서, 동작 정책 문서의 예산/긴 줄/H1 안내 목록

    - 문서 경로와 크기 예산은 `scripts/meta_docs.json`을 기준으로 읽음
    """
    meta_docs = load_meta_docs(repo_root)
    findings: list[str] = []
    for rel_path, limit in doc_budgets(meta_docs):
        path = repo_root / rel_path
        if path.is_file():
            findings.extend(_budget_findings(rel_path, path, limit))
    for rel_dir, limit in directory_budgets(meta_docs):
        directory = repo_root / rel_dir
        if not directory.is_dir():
            continue
        for md_path in sorted(directory.glob("*.md")):
            rel_path = md_path.relative_to(repo_root).as_posix()
            findings.extend(_budget_findings(rel_path, md_path, limit))
    return findings


def _print_failure_notice(message: str) -> None:
    """알림 실패를 한 줄 안내로 출력"""
    print(f"메타 알림 실패: {message}")


def _git_output(repo_root: pathlib.Path, args: list[str]) -> str | None:
    """git 명령 출력. git이 없거나 실패하면 None"""
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        _print_failure_notice(f"git 명령 시간 초과({GIT_TIMEOUT_SECONDS}초), 일부 알림 생략")
        return None
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def _parse_git_status(output: str) -> list[str]:
    """`git status --porcelain -z` 출력에서 변경 및 이름 바뀐 경로 목록"""
    paths: list[str] = []
    entries = output.split("\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        paths.append(entry[3:])
        # - 이름 바꿈/복사 항목은 NUL 뒤에 원래 경로가 한 칸 더 붙음
        if ("R" in status or "C" in status) and index < len(entries):
            old_path = entries[index]
            index += 1
            if old_path:
                paths.append(old_path)
    return paths


def _review_finding(repo_root: pathlib.Path) -> list[str]:
    """마지막 정기 리뷰 뒤 src 변경 커밋 수로 주기 리뷰 안내"""
    text = _read_text(repo_root / REVIEW_LOG_REL_PATH)
    if text is None:
        return []
    last_commit = parse_last_reviewed_commit(text)
    if last_commit is None:
        return []
    output = _git_output(repo_root, ["log", "--format=%H", f"{last_commit}..HEAD", "--", "src"])
    if output is None:
        return []
    commits = [line.strip() for line in output.splitlines() if line.strip()]
    message = review_reminder(commits, last_commit)
    return [message] if message else []


def _plan_scope_finding(repo_root: pathlib.Path) -> list[str]:
    """작업 트리 변경이 진행 중 계획의 적용 범위에 걸리면 안내"""
    index_path = repo_root / INDEX_REL_PATH
    text = _read_text(index_path)
    if text is None:
        return []
    try:
        scopes = parse_plan_scopes(text, index_path.parent)
    except ValueError as exc:
        return [f"{INDEX_REL_PATH}: {exc}"]
    output = _git_output(repo_root, ["-c", "core.quotepath=false", "status", "--porcelain", "-z"])
    if output is None:
        return []
    return plan_scope_reminder(scopes, _parse_git_status(output))


def _changed_paths(repo_root: pathlib.Path) -> list[str] | None:
    """작업 트리에서 변경, 추가, 이름 바뀐 경로 목록. git 실패면 None

    - 새 폴더 안의 파일도 파일 단위로 보이도록 미추적 파일을 전부 나열함
    """
    output = _git_output(
        repo_root,
        ["-c", "core.quotepath=false", "status", "--porcelain", "--untracked-files=all", "-z"],
    )
    if output is None:
        return None
    return _parse_git_status(output)


def _git_batch_contents(repo_root: pathlib.Path, revisions: list[str]) -> dict[str, str] | None:
    """`<리비전>:<경로>` 목록의 내용을 `git cat-file --batch`로 한 번에 읽음

    - 없는 리비전(새 파일)은 결과에서 빠지고, git 실패면 None
    """
    if not revisions:
        return {}
    request = "".join(f"{revision}\n" for revision in revisions).encode("utf-8")
    try:
        result = subprocess.run(
            ["git", "cat-file", "--batch"],
            cwd=str(repo_root),
            input=request,
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        _print_failure_notice(f"git 명령 시간 초과({GIT_TIMEOUT_SECONDS}초), 일부 알림 생략")
        return None
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    contents: dict[str, str] = {}
    data = result.stdout
    offset = 0
    for revision in revisions:
        header_end = data.find(b"\n", offset)
        if header_end < 0:
            return None
        header = data[offset:header_end].split(b" ")
        offset = header_end + 1
        # - 없는 리비전은 `<이름> missing` 한 줄로만 출력됨
        # - 이름에 공백이 있으면 조각 수가 늘어나므로 크기 해석 전에 마지막 조각으로 판정함
        if header[-1] == b"missing":
            continue
        if len(header) != 3:
            continue
        try:
            size = int(header[2].decode("ascii"))
        except ValueError:
            return None
        contents[revision.split(":", 1)[1]] = data[offset : offset + size].decode(
            "utf-8", errors="replace"
        )
        offset += size + 1
    return contents


def _is_scan_module(rel_path: str) -> bool:
    """`src/`나 `scripts/` 아래 `.py` 파일인지 판정"""
    parts = rel_path.split("/")
    return len(parts) >= 2 and parts[0] in SCAN_DIRS and rel_path.endswith(".py")


def _module_size_notices(repo_root: pathlib.Path, changed: list[str]) -> list[str]:
    """변경된 `src/`/`scripts/` 모듈이 900줄에 새로 닿거나 HEAD 대비 20줄 이상 늘면 알림"""
    candidates = [
        rel_path
        for rel_path in changed
        if _is_scan_module(rel_path) and (repo_root / rel_path).is_file()
    ]
    if not candidates:
        return []
    head_contents = _git_batch_contents(repo_root, [f"HEAD:{rel_path}" for rel_path in candidates])
    if head_contents is None:
        return []
    notices: list[str] = []
    for rel_path in candidates:
        lines = count_lines(repo_root / rel_path)
        if lines < REVIEW_LINE_THRESHOLD:
            continue
        head_text = head_contents.get(rel_path)
        if head_text is None:
            notices.append(
                f"{rel_path}: {lines}줄 (신규 파일이 {REVIEW_LINE_THRESHOLD}줄 이상, 분할 검토)"
            )
            continue
        head_lines = len(head_text.splitlines())
        if head_lines < REVIEW_LINE_THRESHOLD:
            notices.append(
                f"{rel_path}: {lines}줄 ({REVIEW_LINE_THRESHOLD}줄 이상 신규 진입, 분할 검토)"
            )
        elif lines - head_lines >= REVIEW_GROWTH_LINES:
            notices.append(
                f"{rel_path}: {lines}줄 (HEAD {head_lines}줄 대비 {lines - head_lines}줄 증가, "
                f"{REVIEW_LINE_THRESHOLD}줄 이상 파일 분할 검토)"
            )
    return notices


def _head_fragment_warnings(
    repo_root: pathlib.Path, exceptions: Exceptions
) -> list[str] | None:
    """HEAD 시점 `src/` 트리를 임시 폴더에 펼쳐 파편/미참조 경고를 다시 계산

    - HEAD 조회에 실패하면 None. 호출부는 이때 파편 알림을 건너뛰어 기존 경고를 신규로 오인하지 않음
    """
    names_output = _git_output(
        repo_root, ["ls-tree", "-r", "--name-only", "-z", "HEAD", "--", SRC_DIR]
    )
    if names_output is None:
        return None
    paths = [name for name in names_output.split("\0") if name.endswith(".py")]
    contents = _git_batch_contents(repo_root, [f"HEAD:{rel_path}" for rel_path in paths])
    if contents is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        for rel_path, text in contents.items():
            target = root / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", errors="replace")
        return find_fragment_warnings(root, exceptions)


def _fragment_warning_key(line: str) -> tuple[str, str]:
    """파편 알림 줄의 경로와 경고 종류

    - 줄 수는 비교하지 않고 경로와 종류만 비교해, 파편이 미참조 모듈로 바뀐 경우를 신규 경고로 봄
    """
    rel_path, _, detail = line.partition(": ")
    kind = "미참조 모듈" if "미참조 모듈" in detail else "미세 파편"
    return rel_path, kind


def _fragment_notices(
    repo_root: pathlib.Path, changed: list[str], exceptions: Exceptions
) -> list[str]:
    """변경/추가된 `src/` 모듈이 HEAD에 없던 파편/미참조 경고를 가지면 그 경고를 알림"""
    candidates = [
        rel_path
        for rel_path in changed
        if rel_path.startswith(f"{SRC_DIR}/") and rel_path.endswith(".py")
    ]
    if not candidates:
        return []
    current = find_fragment_warnings(repo_root, exceptions)
    head_keys: set[tuple[str, str]] | None = None
    notices: list[str] = []
    for rel_path in candidates:
        matches = [line for line in current if line.startswith(f"{rel_path}:")]
        if not matches:
            continue
        if head_keys is None:
            head_warnings = _head_fragment_warnings(repo_root, exceptions)
            if head_warnings is None:
                return []
            head_keys = {_fragment_warning_key(line) for line in head_warnings}
        notices.extend(line for line in matches if _fragment_warning_key(line) not in head_keys)
    return notices


def _exempt_notices(
    repo_root: pathlib.Path, changed: list[str], exceptions: Exceptions
) -> list[str]:
    """변경된 화이트리스트 파일이 기록 줄 수 대비 허용 증가율을 넘으면 알림"""
    sizes = {
        rel_path: count_lines(repo_root / rel_path)
        for rel_path in changed
        if rel_path in exceptions.exempt and (repo_root / rel_path).is_file()
    }
    if not sizes:
        return []
    return check_sizes(sizes, exceptions).warnings


def _module_size_findings(repo_root: pathlib.Path) -> list[str]:
    """작업 트리에서 바뀐 파일만 모듈 크기, 파편, 화이트리스트 증가를 안내

    - git, 예외 파일, 파일 읽기 실패는 알림 없이 넘어가 종료 코드를 바꾸지 않음
    """
    changed = _changed_paths(repo_root)
    if changed is None:
        return []
    try:
        exceptions = load_exceptions(repo_root)
        notices = _module_size_notices(repo_root, changed)
        notices.extend(_fragment_notices(repo_root, changed, exceptions))
        notices.extend(_exempt_notices(repo_root, changed, exceptions))
    except (OSError, ValueError):
        return []
    return notices


def collect_findings(repo_root: pathlib.Path) -> list[str]:
    """모든 알림 항목을 모아 반환"""
    findings: list[str] = []
    findings.extend(_review_finding(repo_root))
    findings.extend(_plan_scope_finding(repo_root))
    findings.extend(collect_budget_findings(repo_root))
    findings.extend(_policy_contract_findings(repo_root))
    findings.extend(_module_size_findings(repo_root))
    return findings


def main(repo_root: pathlib.Path | None = None) -> int:
    """CLI 진입점: 알림을 한 줄씩 출력하고 항상 0을 반환"""
    if repo_root is None:
        repo_root = pathlib.Path(__file__).resolve().parent.parent
    try:
        findings = collect_findings(repo_root)
    except Exception as exc:  # - 알림 실패가 검증 종료 코드를 바꾸지 않게 함
        _print_failure_notice(f"알림 수집 중 예외({type(exc).__name__}), 일부 알림 생략")
        return 0
    for line in findings:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())



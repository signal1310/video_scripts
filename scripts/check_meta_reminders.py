"""메타 문서 건강 상태를 안내하는 알림 스크립트

- 정기 리뷰 주기, 계획 적용 범위 겹침, 메타 문서 크기/긴 줄/H1 개수를 안내
- stdout에 한 줄씩만 출력하고 항상 종료 코드 0을 반환. git이나 파일이 없어도 실패하지 않음
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
import subprocess

REVIEW_LOG_REL_PATH: str = "docs/plans/REVIEW_LOG.md"
INDEX_REL_PATH: str = "docs/plans/INDEX.md"
TERMINOLOGY_DIR: str = "docs/terminology"
REVIEW_COMMIT_THRESHOLD: int = 5
LONG_LINE_BYTES: int = 1500
KILOBYTE: int = 1024
DOC_BUDGETS: tuple[tuple[str, int], ...] = (
    ("AGENTS.md", 20 * KILOBYTE),
    ("ARCHITECTURE.md", 30 * KILOBYTE),
    ("README.md", 20 * KILOBYTE),
)
TERMINOLOGY_BUDGET: int = 30 * KILOBYTE
SCOPE_HEADER: str = "적용 범위"
GIT_TIMEOUT_SECONDS: int = 10
REVIEW_HASH_PATTERN: re.Pattern[str] = re.compile(r"`([0-9a-f]{7,40})`\s*~\s*`([0-9a-f]{7,40})`")
PLAN_LINK_PATTERN: re.Pattern[str] = re.compile(r"\[([^\]]+)\]\([^)]*PLAN\.md\)")
FENCE_PATTERN: re.Pattern[str] = re.compile(r"(`{3,}|~{3,})")
H1_PATTERN: re.Pattern[str] = re.compile(r"# [^#]")


@dataclasses.dataclass(frozen=True)
class PlanScope:
    """INDEX.md 처리 순서 표의 진행 중 계획과 적용 범위 글롭"""

    name: str
    status: str
    globs: tuple[str, ...]


def _read_text(path: pathlib.Path) -> str | None:
    """파일을 UTF-8로 읽고 없거나 읽지 못하면 None"""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _split_row(line: str) -> list[str]:
    """`| a | b |` 표 한 줄을 셀 목록으로 분해"""
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _first_backtick(text: str) -> str | None:
    """문자열에서 첫 번째 백틱 값을 추출"""
    match = re.search(r"`([^`]+)`", text)
    return match.group(1) if match else None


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


def parse_plan_scopes(index_text: str) -> list[PlanScope]:
    """INDEX.md 처리 순서 표에서 계획 이름, 상태, 적용 범위 글롭을 추출"""
    lines = index_text.splitlines()
    header: list[str] = []
    data_lines: list[str] = []
    scope_idx: int | None = None
    for index, line in enumerate(lines):
        if line.strip().startswith("|") and SCOPE_HEADER in line:
            header = _split_row(line)
            if SCOPE_HEADER in header:
                scope_idx = header.index(SCOPE_HEADER)
                data_lines = lines[index + 2 :]
                break
    if scope_idx is None:
        return []
    scopes: list[PlanScope] = []
    for line in data_lines:
        stripped = line.strip()
        if not stripped.startswith("|"):
            break
        cells = _split_row(stripped)
        if len(cells) != len(header):
            continue
        for cell_index, cell in enumerate(cells):
            match = PLAN_LINK_PATTERN.search(cell)
            if match:
                status = (
                    _first_backtick(cells[cell_index + 1]) if cell_index + 1 < len(cells) else None
                )
                globs = tuple(re.findall(r"`([^`]+)`", cells[scope_idx]))
                scopes.append(PlanScope(name=match.group(1), status=status or "", globs=globs))
                break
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
        if scope.status != "done"
        and any(_path_in_scope(path, scope.globs) for path in changed_paths)
    ]
    if not matched:
        return []
    return [
        "변경 파일이 진행 중 계획의 적용 범위에 포함됩니다: "
        + ", ".join(matched)
        + " (계획 규칙 절 확인)"
    ]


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
    """상시 메타 문서와 용어 문서의 예산/긴 줄/H1 안내 목록"""
    findings: list[str] = []
    for rel_path, limit in DOC_BUDGETS:
        path = repo_root / rel_path
        if path.is_file():
            findings.extend(_budget_findings(rel_path, path, limit))
    terminology_dir = repo_root / TERMINOLOGY_DIR
    if terminology_dir.is_dir():
        for md_path in sorted(terminology_dir.glob("*.md")):
            rel_path = md_path.relative_to(repo_root).as_posix()
            findings.extend(_budget_findings(rel_path, md_path, TERMINOLOGY_BUDGET))
    return findings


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
    text = _read_text(repo_root / INDEX_REL_PATH)
    if text is None:
        return []
    scopes = parse_plan_scopes(text)
    output = _git_output(
        repo_root, ["-c", "core.quotepath=false", "status", "--porcelain", "-z"]
    )
    if output is None:
        return []
    return plan_scope_reminder(scopes, _parse_git_status(output))


def collect_findings(repo_root: pathlib.Path) -> list[str]:
    """모든 알림 항목을 모아 반환"""
    findings: list[str] = []
    findings.extend(_review_finding(repo_root))
    findings.extend(_plan_scope_finding(repo_root))
    findings.extend(collect_budget_findings(repo_root))
    return findings


def main(repo_root: pathlib.Path | None = None) -> int:
    """CLI 진입점: 알림을 한 줄씩 출력하고 항상 0을 반환"""
    if repo_root is None:
        repo_root = pathlib.Path(__file__).resolve().parent.parent
    try:
        findings = collect_findings(repo_root)
    except Exception:  # - 알림 실패가 검증 종료 코드를 바꾸지 않게 함
        return 0
    for line in findings:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())



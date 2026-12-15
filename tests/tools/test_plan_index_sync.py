"""계획 색인 상태/선행 관계와 보존 기준 커밋 원문 복원 검사

- 색인 표 규칙은 `scripts/check_meta_reminders.py`의 파서를 공유함
- Git 이력 환경에서만 보존 기준 커밋의 계획 원문 복원을 확인하고, `.git`이 없는
  스테이징 사본에서는 해시 형식과 표 구조만 검사함
- 공유 `pre-commit`은 `GIT_DIR`을 상속하므로 모든 git 호출에서 `GIT_*` 환경변수를
  지우고 저장소 경로를 `safe.directory`로 지정함
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import re
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts.check_meta_reminders import (
    ACTIVE_STATUS_VALUES,
    PLAN_LINK_PATTERN,
    PLAN_ORDER_HEADER,
)

from tests.tools._doc_helpers import exists_exact_case, find_section, split_table_row

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
PLANS_REL_PATH = "docs/plans"
PLANS_PATH_PARTS = tuple(PLANS_REL_PATH.split("/"))
INDEX_REL_PATH = f"{PLANS_REL_PATH}/index.md"
PLAN_FILE_NAME = "plan.md"
SCOPE_FILE_NAME = "scope.json"
SCOPE_REQUIRED_SINCE = "c9ad259"
GIT_TIMEOUT_SECONDS = 10
_GIT_IDENTITY: tuple[str, ...] = (
    "-c",
    "user.name=plan-index-test",
    "-c",
    "user.email=plan-index-test@example.invalid",
)


STAGE_STATUS_VALUES: tuple[str, ...] = ("미착수", "진행", "완료", "병합", "보류")
COMPLETED_HEADER: tuple[str, ...] = ("계획", "완료일", "보존 기준 커밋", "마감 요약")
COMPLETED_DATE_PATTERN: re.Pattern[str] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
COMMIT_PATTERN: re.Pattern[str] = re.compile(r"^[0-9a-f]{7,40}$")
DECISION_WAIT_MARKER: str = "**결정 대기**"


@dataclasses.dataclass(frozen=True)
class PlanEntry:
    """처리 순서 표 한 행의 계획 이름, 상태, 선행 계획, 대기 사유"""

    name: str
    status: str
    prerequisites: tuple[str, ...]
    wait_reason: str


@dataclasses.dataclass(frozen=True)
class CompletedPlan:
    """완료 표 한 행의 계획 이름, 완료일, 보존 기준 커밋"""

    name: str
    completed_date: str
    commit: str


def _section_table(index_text: str, title: str) -> list[str]:
    """`## 제목` 절의 표 줄 목록(`|`로 시작하는 줄). 절이 없으면 ValueError"""
    body, _first_line = find_section(index_text, title)
    return [line for line in body if line.startswith("|")]


def _split_prerequisites(cell: str) -> tuple[str, ...]:
    """`선행 계획` 셀을 쉼표로 나눈 계획 이름 목록(`-`와 빈 값 제외)"""
    names = (part.replace("`", "").strip() for part in cell.split(","))
    return tuple(name for name in names if name and name != "-")


def parse_active_plans(index_text: str) -> list[PlanEntry]:
    """처리 순서 표의 활성 계획 행 목록. 구조가 어긋나면 ValueError"""
    table = _section_table(index_text, "처리 순서")
    if not table:
        raise ValueError("처리 순서 절에 표 없음")
    if (
        tuple(split_table_row(table[0])) != PLAN_ORDER_HEADER
        or len(table) < 2
        or split_table_row(table[1]) != ["---"] * len(PLAN_ORDER_HEADER)
    ):
        raise ValueError("처리 순서 표의 열 또는 구분선 불일치")

    names: set[str] = set()
    entries: list[PlanEntry] = []
    for line in table[2:]:
        cells = split_table_row(line)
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
        entries.append(
            PlanEntry(
                name=name,
                status=status_value,
                prerequisites=_split_prerequisites(cells[2]),
                wait_reason=cells[3],
            )
        )
    return entries


def parse_completed_plans(index_text: str) -> list[CompletedPlan]:
    """완료 표의 계획 행 목록. 형식이 어긋나면 ValueError"""
    table = _section_table(index_text, "완료")
    if not table:
        raise ValueError("완료 절에 표 없음")
    if (
        tuple(split_table_row(table[0])) != COMPLETED_HEADER
        or len(table) < 2
        or split_table_row(table[1]) != ["---"] * len(COMPLETED_HEADER)
    ):
        raise ValueError("완료 표의 열 또는 구분선 불일치")

    names: set[str] = set()
    rows: list[CompletedPlan] = []
    for line in table[2:]:
        cells = split_table_row(line)
        if len(cells) != len(COMPLETED_HEADER):
            raise ValueError(f"완료 표 행의 열 수 불일치: {line}")
        name = cells[0].replace("`", "").strip()
        if not name:
            raise ValueError(f"완료 표의 계획 이름이 비어 있음: {line}")
        if name in names:
            raise ValueError(f"완료 표의 계획 중복: {name}")
        names.add(name)
        completed_date = cells[1].strip()
        if not COMPLETED_DATE_PATTERN.fullmatch(completed_date):
            raise ValueError(f"완료 표의 완료일 형식 불일치: {line}")
        commit = cells[2].replace("`", "").strip()
        if not COMMIT_PATTERN.fullmatch(commit):
            raise ValueError(f"완료 표의 보존 기준 커밋 형식 불일치: {line}")
        rows.append(CompletedPlan(name=name, completed_date=completed_date, commit=commit))
    return rows


def _git_environment() -> dict[str, str]:
    """상속된 `GIT_*` 환경변수를 제거한 환경"""
    return {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}


def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    """`safe.directory`를 지정하고 `GIT_*`를 지운 상태로 git 실행"""
    command = ["git", "-c", f"safe.directory={root.resolve().as_posix()}", *args]
    try:
        return subprocess.run(
            command,
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
            env=_git_environment(),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def resolve_commit(root: pathlib.Path, value: str) -> str | None:
    """보존 기준 해시를 커밋 객체로 해석한 전체 해시, 실패면 None"""
    result = _git(root, "rev-parse", "--verify", "--quiet", f"{value}^{{commit}}")
    if result is None or result.returncode != 0:
        return None
    commit = result.stdout.strip()
    return commit or None


def files_in_commit(root: pathlib.Path, commit: str) -> list[str] | None:
    """커밋 트리의 `docs/plans` 아래 경로 목록, 이력 조회 실패면 None"""
    result = _git(root, "ls-tree", "-r", "--name-only", commit, "--", PLANS_REL_PATH)
    if result is None or result.returncode != 0:
        return None
    return [line for line in result.stdout.splitlines() if line]


def plan_original_files(files: list[str], name: str) -> list[str]:
    """보존 커밋 트리에서 해당 계획 폴더의 `PLAN.md`/`plan.md` 원문 경로"""
    matches: list[str] = []
    for path in files:
        pure = pathlib.PurePosixPath(path)
        if pure.parts[: len(PLANS_PATH_PARTS)] != PLANS_PATH_PARTS:
            continue
        if pure.parent.name != name:
            continue
        if pure.name.lower() == PLAN_FILE_NAME.lower():
            matches.append(path)
    return matches


def _scope_files(files: list[str], plan_path: str) -> list[str]:
    """보존 커밋 트리에서 복원한 계획 원문과 같은 폴더의 `scope.json` 경로"""
    expected = f"{pathlib.PurePosixPath(plan_path).parent}/{SCOPE_FILE_NAME}"
    return [expected] if expected in files else []


def preserved_plan_text(
    root: pathlib.Path, commit: str, name: str, files: list[str] | None = None
) -> tuple[str | None, str | None]:
    """보존 커밋에서 계획 원문 텍스트와 오류 메시지(성공 시 None)"""
    if files is None:
        files = files_in_commit(root, commit)
    if files is None:
        return None, "보존 커밋 이력을 읽을 수 없음"
    candidates = plan_original_files(files, name)
    if not candidates:
        return None, "보존 커밋에 계획 원문 없음"
    path = sorted(candidates, key=len)[0]
    result = _git(root, "show", f"{commit}:{path}")
    if result is None or result.returncode != 0:
        return None, f"계획 원문을 읽을 수 없음: {path}"
    return result.stdout, None


def scope_required(
    root: pathlib.Path, commit: str, since: str | None = None
) -> bool:
    """보존 커밋이 해석된 `since` 커밋 이후면 계획 폴더 `scope.json`이 필수"""
    if since is None:
        return False
    result = _git(root, "merge-base", "--is-ancestor", since, commit)
    return result is not None and result.returncode == 0


def preservation_problems(
    root: pathlib.Path,
    plans: list[CompletedPlan],
    scope_since: str = SCOPE_REQUIRED_SINCE,
) -> list[str]:
    """완료 계획별 보존 커밋 해석, 원문 복원, `scope.json` 존재 문제 목록

    - `scope_since` 해석은 한 번만 수행하고, 해석 실패면 범위 검사를 건너뜀
    """
    problems: list[str] = []
    since = resolve_commit(root, scope_since)
    for plan in plans:
        commit = resolve_commit(root, plan.commit)
        if commit is None:
            problems.append(f"{plan.name}: 보존 기준 커밋을 해석할 수 없음: {plan.commit}")
            continue
        files = files_in_commit(root, commit)
        if files is None:
            problems.append(f"{plan.name}: 보존 커밋 이력을 읽을 수 없음: {plan.commit}")
            continue
        candidates = plan_original_files(files, plan.name)
        text, error = preserved_plan_text(root, commit, plan.name, files)
        if error is not None:
            problems.append(f"{plan.name}: {error}: {plan.commit}")
            continue
        if text is not None and not text.strip():
            problems.append(f"{plan.name}: 보존 커밋의 계획 원문이 비어 있음: {plan.commit}")
        if scope_required(root, commit, since) and not _scope_files(
            files, sorted(candidates, key=len)[0]
        ):
            problems.append(f"{plan.name}: {plan.commit} 시점에 {SCOPE_FILE_NAME} 없음")
    return problems


def _markdown_tables(text: str) -> list[list[str]]:
    """연속된 `|` 줄을 표 블록으로 묶은 목록"""
    tables: list[list[str]] = []
    current: list[str] = []
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            current.append(line)
        elif current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    return tables


def _stage_status_problems(name: str, plan_text: str) -> list[str]:
    """단계표의 `상태` 열 위치를 동적으로 찾아 허용 상태 값만 쓰는지 확인"""
    problems: list[str] = []
    found = False
    for block in _markdown_tables(plan_text):
        if len(block) < 2:
            continue
        header = [cell.replace("`", "").strip() for cell in split_table_row(block[0])]
        if "단계" not in header or "상태" not in header:
            continue
        found = True
        status_column = header.index("상태")
        for line in block[2:]:
            cells = split_table_row(line)
            if len(cells) != len(header):
                problems.append(f"{name}/plan.md: 단계표 행의 열 수 불일치: {line.strip()}")
                continue
            value = cells[status_column].replace("`", "").strip()
            if value not in STAGE_STATUS_VALUES:
                problems.append(
                    f"{name}/plan.md: 단계표 상태 값이 허용 범위 밖: {value or '(빈 값)'}"
                    f" ({line.strip()})"
                )
    if not found:
        problems.append(f"{name}/plan.md: 상태 열이 있는 단계표 없음")
    return problems


def _decision_wait_problems(entry: PlanEntry, plan_text: str) -> list[str]:
    """활성 계획 `한눈에 보기`의 결정 대기 줄 존재와 deciding 상태 내용 확인"""
    try:
        body, _first_line = find_section(plan_text, "한눈에 보기")
    except ValueError:
        return [f"{entry.name}/plan.md: 한눈에 보기 절 없음"]
    markers = [line.strip() for line in body if line.strip().startswith(DECISION_WAIT_MARKER)]
    if not markers:
        return [f"{entry.name}/plan.md: 한눈에 보기에 {DECISION_WAIT_MARKER} 줄 없음"]
    if entry.status != "deciding":
        return []
    # - 결정 대기 줄이 여러 개면 어느 하나라도 '없음'으로 시작하는지 확인함
    for marker in markers:
        raw = marker[len(DECISION_WAIT_MARKER) :].lstrip(": ").strip()
        visible = re.sub(r"<!--.*?-->", "", raw).replace("`", "").strip()
        if not visible or visible.startswith("없음"):
            return [f"{entry.name}/plan.md: deciding 상태인데 결정 대기 줄이 비었거나 '없음'으로 시작함"]
    return []



def _prerequisite_cycle(graph: dict[str, tuple[str, ...]]) -> tuple[str, ...] | None:
    """선행 계획 그래프의 순환 경로 하나, 없으면 None"""
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> tuple[str, ...] | None:
        state[node] = 1
        stack.append(node)
        for dependency in graph.get(node, ()):
            if dependency not in graph:
                continue
            if state.get(dependency, 0) == 0:
                found = visit(dependency)
                if found is not None:
                    return found
            elif state.get(dependency) == 1:
                start = stack.index(dependency)
                return tuple([*stack[start:], dependency])
        stack.pop()
        state[node] = 2
        return None

    for node in graph:
        if state.get(node, 0) == 0:
            found = visit(node)
            if found is not None:
                return found
    return None


def plan_index_problems(index_text: str, plan_texts: dict[str, str]) -> list[str]:
    """활성/완료 표, 선행 관계, 단계표 상태 규칙의 문제 목록

    - `plan_texts`는 활성 계획 이름 -> `PLAN.md` 본문
    - 표 구조가 어긋나면 그 오류 하나를 결과로 돌려 검사를 이어가지 않음
    """
    try:
        active = parse_active_plans(index_text)
        completed = parse_completed_plans(index_text)
    except ValueError as exc:
        return [str(exc)]
    return _index_problems(active, completed, plan_texts)


def _index_problems(
    active: list[PlanEntry], completed: list[CompletedPlan], plan_texts: dict[str, str]
) -> list[str]:
    """파싱한 활성/완료 행으로 계산한 규칙 위반 문제 목록"""
    problems: list[str] = []
    active_names = {entry.name for entry in active}
    completed_names = {row.name for row in completed}
    for name in sorted(active_names & completed_names):
        problems.append(f"활성 표와 완료 표의 계획 중복: {name}")
    known_names = active_names | completed_names

    for entry in active:
        if entry.status == "hold" and entry.wait_reason in {"", "-"}:
            problems.append(f"{entry.name}: hold 상태에는 대기 사유가 필요함")
        for prerequisite in entry.prerequisites:
            if prerequisite == entry.name:
                problems.append(f"{entry.name}: 선행 계획에 자기 참조")
            elif prerequisite not in known_names:
                problems.append(f"{entry.name}: 선행 계획을 찾을 수 없음: {prerequisite}")
        unfinished = [name for name in entry.prerequisites if name in active_names]
        if entry.status in {"ready", "running"} and unfinished:
            problems.append(
                f"{entry.name}: 미완료 선행 계획({', '.join(unfinished)})이 있는데 {entry.status} 상태"
            )
        plan_text = plan_texts.get(entry.name)
        if plan_text is None:
            problems.append(f"{entry.name}: plan.md를 읽을 수 없음")
            continue
        problems.extend(_decision_wait_problems(entry, plan_text))
        problems.extend(_stage_status_problems(entry.name, plan_text))

    graph = {
        entry.name: tuple(
            prerequisite for prerequisite in entry.prerequisites if prerequisite in active_names
        )
        for entry in active
    }
    cycle = _prerequisite_cycle(graph)
    if cycle is not None:
        problems.append("선행 계획 순환 참조: " + " -> ".join(cycle))
    return problems


def _plan_texts(root: pathlib.Path, names: list[str]) -> dict[str, str]:
    """활성 계획 이름별 `PLAN.md` 본문(대소문자까지 일치하는 파일만, 없으면 생략)"""
    texts: dict[str, str] = {}
    for name in names:
        rel_path = f"{PLANS_REL_PATH}/{name}/{PLAN_FILE_NAME}"
        if not exists_exact_case(root, rel_path):
            continue
        try:
            texts[name] = (root / rel_path).read_text(encoding="utf-8")
        except OSError:
            continue
    return texts


def plan_index_problems_for_root(root: pathlib.Path) -> list[str]:
    """저장소 사본의 색인 문제 목록. 이력 환경에서만 보존 커밋 복원을 더함

    - 색인은 한 번만 파싱해 규칙 검사와 보존 커밋 검사에 함께 씀
    """
    if not exists_exact_case(root, INDEX_REL_PATH):
        return [f"{INDEX_REL_PATH}: 대소문자까지 일치하는 색인 파일을 읽을 수 없음"]
    try:
        index_text = (root / INDEX_REL_PATH).read_text(encoding="utf-8")
    except OSError:
        return [f"{INDEX_REL_PATH}: 색인 파일을 읽을 수 없음"]
    try:
        active = parse_active_plans(index_text)
        completed = parse_completed_plans(index_text)
    except ValueError as exc:
        return [str(exc)]
    problems = _index_problems(active, completed, _plan_texts(root, [entry.name for entry in active]))
    if (root / ".git").exists():
        problems.extend(preservation_problems(root, completed))
    return problems


_INDEX_RULE_HEADER = """\
## 처리 순서

| 계획 | 상태 | 선행 계획 | 대기 사유 |
|---|---|---|---|
"""

_COMPLETED_RULE_HEADER = """\
## 완료

| 계획 | 완료일 | 보존 기준 커밋 | 마감 요약 |
|---|---|---|---|
"""


def _minimal_plan(stage_status: str = "`진행`", decision_wait: str = "없음") -> str:
    """최소 `PLAN.md` 본문(단계표 상태 열 포함)"""
    return (
        "# 계획\n\n"
        "## 한눈에 보기\n\n"
        f"**결정 대기**: {decision_wait}\n\n"
        "## 6. 단계\n\n"
        "| 단계 | 내용 | 상태 | 선행 |\n"
        "|---|---|---|---|\n"
        f"| `0-1` | 작업 | {stage_status} | - |\n"
    )


def _write_plan(root: pathlib.Path, name: str, text: str) -> None:
    """`docs/plans/<이름>/PLAN.md` 작성"""
    directory = root / PLANS_REL_PATH / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / PLAN_FILE_NAME).write_text(text, encoding="utf-8")


def _write_index(root: pathlib.Path, body: str) -> None:
    """`docs/plans/index.md` 작성"""
    plans = root / PLANS_REL_PATH
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "index.md").write_text(body, encoding="utf-8")


def _commit(root: pathlib.Path, message: str = "snapshot") -> str:
    """작업 트리 전체를 커밋하고 전체 해시 반환"""
    added = _git(root, "add", "-A")
    assert added is not None and added.returncode == 0, added
    committed = _git(root, *_GIT_IDENTITY, "commit", "-q", "-m", message)
    assert committed is not None and committed.returncode == 0, committed
    head = _git(root, "rev-parse", "HEAD")
    assert head is not None and head.returncode == 0, head
    return head.stdout.strip()


class TestPlanIndexRules(unittest.TestCase):
    """색인 활성/완료 표, 선행 관계, 단계표, 결정 대기 규칙 테스트"""

    def _problems(
        self, active_rows: str = "", completed_rows: str = "", plans: dict[str, str] | None = None
    ) -> list[str]:
        text = _INDEX_RULE_HEADER + active_rows + "\n" + _COMPLETED_RULE_HEADER + completed_rows
        return plan_index_problems(text, {"alpha": _minimal_plan()} if plans is None else plans)

    def test_parses_active_and_completed_rows(self) -> None:
        text = (
            _INDEX_RULE_HEADER
            + "| [alpha](alpha/plan.md) | `running` | - | - |\n"
            + "\n"
            + _COMPLETED_RULE_HEADER
            + "| old-plan | 2026-12-15 | `c9ad259` | 정리 |\n"
        )
        self.assertEqual(parse_active_plans(text), [PlanEntry("alpha", "running", (), "-")])
        self.assertEqual(
            parse_completed_plans(text),
            [CompletedPlan("old-plan", "2026-12-15", "c9ad259")],
        )

    def test_rejects_unknown_active_status(self) -> None:
        with self.assertRaisesRegex(ValueError, "상태 값이 허용 범위 밖"):
            parse_active_plans(
                _INDEX_RULE_HEADER + "| [alpha](alpha/plan.md) | `done` | - | - |\n"
            )

    def test_hold_requires_wait_reason_and_prerequisites_must_exist(self) -> None:
        problems = self._problems(
            "| [alpha](alpha/plan.md) | `hold` | - | - |\n"
            "| [beta](beta/plan.md) | `hold` | ghost, alpha | 기다림 |\n",
            plans={"alpha": _minimal_plan(), "beta": _minimal_plan()},
        )
        self.assertTrue(any("alpha: hold 상태에는 대기 사유" in problem for problem in problems))
        self.assertTrue(any("beta: 선행 계획을 찾을 수 없음: ghost" in problem for problem in problems))

    def test_ready_plan_with_unfinished_prerequisite_is_rejected(self) -> None:
        problems = self._problems(
            "| [alpha](alpha/plan.md) | `ready` | - | - |\n"
            "| [beta](beta/plan.md) | `running` | alpha | - |\n",
            plans={"alpha": _minimal_plan(), "beta": _minimal_plan()},
        )
        self.assertTrue(any("beta: 미완료 선행 계획(alpha)" in problem for problem in problems))

    def test_self_and_cycle_references_are_rejected(self) -> None:
        problems = self._problems(
            "| [alpha](alpha/plan.md) | `hold` | alpha, beta | 기다림 |\n"
            "| [beta](beta/plan.md) | `hold` | alpha | 기다림 |\n",
            plans={"alpha": _minimal_plan(), "beta": _minimal_plan()},
        )
        self.assertTrue(any("alpha: 선행 계획에 자기 참조" in problem for problem in problems))
        self.assertTrue(any("선행 계획 순환 참조" in problem for problem in problems))

    def test_plan_name_shared_by_active_and_completed_tables_is_rejected(self) -> None:
        problems = self._problems(
            "| [alpha](alpha/plan.md) | `running` | - | - |\n",
            "| alpha | 2026-12-15 | `abcdef0` | 정리 |\n",
        )
        self.assertTrue(any("활성 표와 완료 표의 계획 중복: alpha" in problem for problem in problems))


    def test_completed_date_and_commit_formats(self) -> None:
        for completed, error in (
            ("| old | 2026/12/15 | `abcdef0` | 정리 |", "완료일 형식"),
            ("| old | 2026-12-15 | `ABCDEF0` | 정리 |", "보존 기준 커밋 형식"),
        ):
            with self.subTest(error=error):
                problems = self._problems(completed_rows=completed, plans={})
                self.assertTrue(any(error in problem for problem in problems))

    def test_completed_duplicate_is_rejected(self) -> None:
        problems = self._problems(
            completed_rows=(
                "| old | 2026-12-15 | `abcdef0` | 정리 |\n"
                "| old | 2026-12-16 | `abcdef1` | 정리 |\n"
            ),
            plans={},
        )
        self.assertTrue(any("완료 표의 계획 중복" in problem for problem in problems))

    def test_missing_decision_wait_line_and_deciding_placeholder(self) -> None:
        missing = "# 계획\n\n## 한눈에 보기\n\n본문\n"
        self.assertTrue(
            any(
                "**결정 대기** 줄 없음" in problem
                for problem in self._problems(
                    "| [alpha](alpha/plan.md) | `running` | - | - |\n",
                    plans={"alpha": missing},
                )
            )
        )
        placeholder = _minimal_plan().replace("**결정 대기**: 없음", "**결정 대기**: 없음(미정)")
        self.assertTrue(
            any(
                "deciding 상태인데" in problem
                for problem in self._problems(
                    "| [alpha](alpha/plan.md) | `deciding` | - | - |\n",
                    plans={"alpha": placeholder},
                )
            )
        )

    def test_stage_status_column_is_found_dynamically_without_backticks(self) -> None:
        text = (
            _INDEX_RULE_HEADER
            + "| [alpha](alpha/plan.md) | `running` | - | - |\n"
            + "\n"
            + _COMPLETED_RULE_HEADER
        )
        plan = (
            "# 계획\n\n"
            "## 한눈에 보기\n\n"
            "**결정 대기**: 없음\n\n"
            "## 6. 단계\n\n"
            "| 상태 | 단계 | 내용 |\n"
            "|---|---|---|\n"
            "| 병합 | 0-1 | 작업 |\n"
        )
        self.assertEqual(plan_index_problems(text, {"alpha": plan}), [])
        invalid = plan.replace("| 병합 |", "| done |")
        self.assertTrue(
            any(
                "상태 값이 허용 범위 밖" in problem
                for problem in plan_index_problems(text, {"alpha": invalid})
            )
        )

    def test_missing_stage_table_and_plan_text_are_reported(self) -> None:
        text = (
            _INDEX_RULE_HEADER
            + "| [alpha](alpha/plan.md) | `running` | - | - |\n"
            + "\n"
            + _COMPLETED_RULE_HEADER
        )
        problems = plan_index_problems(
            text, {"alpha": "# 계획\n\n## 한눈에 보기\n\n**결정 대기**: 없음\n"}
        )
        self.assertTrue(any("단계표 없음" in problem for problem in problems))
        self.assertTrue(
            any("plan.md를 읽을 수 없음" in problem for problem in plan_index_problems(text, {}))
        )

    def test_missing_index_section_is_reported(self) -> None:
        cases = (
            (parse_active_plans, _COMPLETED_RULE_HEADER, "처리 순서"),
            (parse_completed_plans, _INDEX_RULE_HEADER, "완료"),
        )
        for parser, text, title in cases:
            with self.subTest(title=title):
                with self.assertRaisesRegex(ValueError, title):
                    parser(text)
                problems = plan_index_problems(text, {})
                self.assertEqual(len(problems), 1)
                self.assertIn(title, problems[0])

    def test_every_decision_wait_marker_is_checked(self) -> None:
        plan = _minimal_plan(decision_wait="검토 중").replace(
            "**결정 대기**: 검토 중", "**결정 대기**: 검토 중\n**결정 대기**: 없음"
        )
        problems = self._problems(
            "| [alpha](alpha/plan.md) | `deciding` | - | - |\n",
            plans={"alpha": plan},
        )
        self.assertTrue(any("'없음'으로 시작함" in problem for problem in problems))


class TestRepositoryPlanIndex(unittest.TestCase):
    """실제 저장소 색인과 보존 커밋 복원 검사"""

    def test_index_tables_follow_status_and_prerequisite_rules(self) -> None:
        self.assertEqual(plan_index_problems_for_root(REPO_ROOT), [])


class TestStagingCopy(unittest.TestCase):
    """`.git`이 없는 스테이징 사본은 구조 검사만 수행"""

    def test_completed_hash_without_history_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write_plan(root, "alpha", _minimal_plan())
            _write_index(
                root,
                _INDEX_RULE_HEADER
                + "| [alpha](alpha/plan.md) | `running` | - | - |\n\n"
                + _COMPLETED_RULE_HEADER
                + "| old-plan | 2026-12-15 | `abcdef0` | 정리 |\n",
            )
            self.assertFalse((root / ".git").exists())
            self.assertEqual(plan_index_problems_for_root(root), [])

    def test_structural_failure_is_reported_without_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write_plan(root, "alpha", _minimal_plan())
            _write_index(
                root,
                _INDEX_RULE_HEADER
                + "| [alpha](alpha/plan.md) | `running` | - | - |\n\n"
                + _COMPLETED_RULE_HEADER
                + "| old-plan | 2026-12-15 | `not-a-hash` | 정리 |\n",
            )
            problems = plan_index_problems_for_root(root)
            self.assertTrue(any("보존 기준 커밋 형식 불일치" in problem for problem in problems))

    def test_uppercase_plan_file_is_not_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            directory = root / PLANS_REL_PATH / "alpha"
            directory.mkdir(parents=True)
            (directory / "Plan.md").write_text(_minimal_plan(), encoding="utf-8")
            _write_index(
                root,
                _INDEX_RULE_HEADER
                + "| [alpha](alpha/plan.md) | `running` | - | - |\n\n"
                + _COMPLETED_RULE_HEADER,
            )
            problems = plan_index_problems_for_root(root)
            self.assertTrue(any("plan.md를 읽을 수 없음" in problem for problem in problems))

    def test_uppercase_index_file_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write_plan(root, "alpha", _minimal_plan())
            plans = root / PLANS_REL_PATH
            (plans / "Index.md").write_text(
                _INDEX_RULE_HEADER + "| [alpha](alpha/plan.md) | `running` | - | - |\n",
                encoding="utf-8",
            )
            problems = plan_index_problems_for_root(root)
            self.assertTrue(
                any("대소문자까지 일치하는 색인 파일" in problem for problem in problems)
            )


class TestPreservationRestoration(unittest.TestCase):
    """격리된 임시 Git 저장소에서 보존 커밋 원문 복원 분기 검증"""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        initialized = _git(self.root, "init", "-q")
        assert initialized is not None and initialized.returncode == 0, initialized

    def test_restores_uppercase_plan_original(self) -> None:
        alpha_dir = self.root / PLANS_REL_PATH / "alpha"
        alpha_dir.mkdir(parents=True, exist_ok=True)
        (alpha_dir / "PLAN.md").write_text(_minimal_plan(), encoding="utf-8")
        commit = _commit(self.root)
        files = files_in_commit(self.root, commit)
        assert files is not None
        self.assertEqual(plan_original_files(files, "alpha"), [f"{PLANS_REL_PATH}/alpha/PLAN.md"])
        text, error = preserved_plan_text(self.root, commit, "alpha", files)
        self.assertIsNone(error)
        self.assertIn("**결정 대기**", text or "")

    def test_restores_lowercase_plan_in_nested_archive_folder(self) -> None:
        archive = self.root / PLANS_REL_PATH / "archive-2025" / "beta"
        archive.mkdir(parents=True)
        (archive / "plan.md").write_text(_minimal_plan(), encoding="utf-8")
        commit = _commit(self.root)
        text, error = preserved_plan_text(self.root, commit, "beta")
        self.assertIsNone(error)
        self.assertIn("## 한눈에 보기", text or "")

    def test_ignores_inherited_git_environment(self) -> None:
        _write_plan(self.root, "alpha", _minimal_plan())
        commit = _commit(self.root)
        with mock.patch.dict(
            os.environ,
            {
                "GIT_DIR": str(self.root / "missing.git"),
                "GIT_WORK_TREE": str(self.root / "missing"),
            },
        ):
            text, error = preserved_plan_text(self.root, commit, "alpha")
        self.assertIsNone(error)
        self.assertIn("**결정 대기**", text or "")

    def test_missing_commit_and_missing_original_are_reported(self) -> None:
        _write_plan(self.root, "alpha", _minimal_plan())
        commit = _commit(self.root)
        self.assertIsNone(resolve_commit(self.root, "fffffff"))
        text, error = preserved_plan_text(self.root, commit, "ghost")
        self.assertIsNone(text)
        self.assertIn("계획 원문 없음", error or "")

    def test_preservation_problems_report_unresolvable_commit(self) -> None:
        _write_plan(self.root, "alpha", _minimal_plan())
        _commit(self.root)
        problems = preservation_problems(
            self.root, [CompletedPlan("ghost", "2026-12-15", "fffffff")]
        )
        self.assertTrue(any("해석할 수 없음" in problem for problem in problems))

    def test_scope_json_is_required_after_threshold_commit(self) -> None:
        _write_plan(self.root, "alpha", _minimal_plan())
        threshold = _commit(self.root, "threshold")
        _write_plan(self.root, "beta", _minimal_plan())
        without_scope = _commit(self.root, "complete beta")
        problems = preservation_problems(
            self.root,
            [CompletedPlan("beta", "2026-12-15", without_scope)],
            scope_since=threshold,
        )
        self.assertTrue(any(f"{SCOPE_FILE_NAME} 없음" in problem for problem in problems))

        (self.root / PLANS_REL_PATH / "beta" / SCOPE_FILE_NAME).write_text(
            "[]\n", encoding="utf-8"
        )
        with_scope = _commit(self.root, "add scope")
        self.assertEqual(
            preservation_problems(
                self.root,
                [CompletedPlan("beta", "2026-12-15", with_scope)],
                scope_since=threshold,
            ),
            [],
        )

    def test_index_with_unknown_commit_fails_in_history_environment(self) -> None:
        _write_plan(self.root, "alpha", _minimal_plan())
        _write_index(
            self.root,
            _INDEX_RULE_HEADER
            + "| [alpha](alpha/plan.md) | `running` | - | - |\n\n"
            + _COMPLETED_RULE_HEADER
            + "| old-plan | 2026-12-15 | `abcdef0` | 정리 |\n",
        )
        _commit(self.root)
        self.assertTrue((self.root / ".git").exists())
        problems = plan_index_problems_for_root(self.root)
        self.assertTrue(any("해석할 수 없음" in problem for problem in problems))


if __name__ == "__main__":
    unittest.main()

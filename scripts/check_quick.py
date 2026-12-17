"""워커 완료용 빠른 검사 계획: 변경 경로 수집과 검사 대상 선택

- `scripts/check_runner.py`가 `--quick`으로 부름. 이 모듈은 Git 조회와 계획 생성만 맡고 프로세스는 띄우지 않음
- 변경 경로는 `main`과의 차이와 미추적 파일을 합쳐 저장소 상대 슬래시 경로로 반환. Git 상태는 바꾸지 않음
- Git 조회가 실패하면 검사 대상이 빈 채로 통과하지 않도록 `QuickCheckError`로 중단
- 문서만 바뀐 트리는 위생 검사, Ruff, 문서를 읽는 테스트(`DOC_READING_TESTS`)만 실행
- 그 밖에는 Ruff, 워크트리에 남아 있는 변경 `.py` 파일의 BasedPyright, 위생 검사, 변경 대응 타깃 테스트(`targets_for_changes`)를 실행
- 타깃 테스트를 고르지 못하면 조용히 통과시키지 않고 위생 검사와 Ruff만 실행한다는 안내를 남김
- 공용 코어 계약 파일을 바꾼 변경은 막지 않고 병합 직후 전체 `check.ps1` 실행 안내를 남김
"""

from __future__ import annotations

import math
import os
import pathlib
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from scripts import check_shards, check_targets
from scripts.check_docs_only import DOC_READING_TESTS, is_docs_only

# - 워크트리가 갈라진 기준 브랜치. 전체 검사는 `main`에서 하고 워커 트리는 여기서 갈라짐
BASE_REF: str = "main"
DIFF_ARGS: tuple[str, ...] = ("--no-pager", "diff", "--name-only", "--no-renames", BASE_REF)
UNTRACKED_ARGS: tuple[str, ...] = ("ls-files", "--others", "--exclude-standard")
# - Git 조회가 저장소 잠금 등으로 매달리지 않게 두는 상한
GIT_TIMEOUT_SEC: float = 20.0
PYTHON_SUFFIX: str = ".py"
# - 공용 코어 계약 파일. `AGENTS.md` 5절 불변식(설정 키, 분류 모델, 재인코딩 태그)을 구현하는 모듈이라
#   변경 파급이 커서 병합 직후 전체 검사를 다시 돌림
SHARED_CONTRACT_PATHS: tuple[str, ...] = (
    "src/core/config.py",
    "src/core/encode_tag.py",
    "src/core/models.py",
)
DOCS_ONLY_NOTICE: str = "문서만 바뀌어 문서를 읽는 테스트만 실행함"
NO_CHANGE_NOTICE: str = "main과 다른 경로가 없어 위생 검사와 Ruff만 실행함"
NO_TARGET_NOTICE: str = "변경에 대응하는 타깃 테스트가 없어 위생 검사와 Ruff만 실행함(전체 검사는 단계 완료 시 실행)"
SHARED_CONTRACT_NOTICE: str = "공용 코어 계약 변경이라 병합 직후 전체 check.ps1을 실행해야 함"
QUICK_PLAN_HEADER: str = "빠른 검사(워커 완료용, 검증 기록과 간헐 실패 장부를 남기지 않음):"
STATIC_LINE: str = "  위생 검사, Ruff"
PYRIGHT_PREFIX: str = "  BasedPyright: "
TEST_PREFIX: str = "  타깃 테스트: "
# - 빠른 검사 테스트 샤드 하나의 목표 시간. 샤드 래퍼의 하드 제한 300초의 절반으로 두어
#   부하 변동이 있어도 한 샤드가 300초에 닿지 않게 헤드룸을 남김
QUICK_SHARD_TARGET_SEC: float = 150.0

GitRunner = Callable[[str, Sequence[str]], str | None]
TargetsSelector = Callable[[pathlib.Path, Sequence[str]], list[str]]


class QuickCheckError(RuntimeError):
    """빠른 검사 계획을 만들 수 없을 때. Git 조회 실패로 검사 대상이 빈 채 통과하는 것을 막음"""


def git_failure_message(args: Sequence[str]) -> str:
    """Git 조회 실패 안내. 실패한 명령과 대체 검증 방법을 밝힘"""
    return (
        f"git {' '.join(args)} 실행에 실패해 변경 경로를 확인하지 못함. "
        "Git 상태를 확인한 뒤 전체 check.ps1을 실행하세요"
    )


def git_output(root: str, args: Sequence[str]) -> str | None:
    """Git 명령의 표준 출력. 실패하거나 Git을 실행할 수 없으면 None"""
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=GIT_TIMEOUT_SEC,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout if completed.returncode == 0 else None


def changed_paths(root: str, git: GitRunner = git_output) -> list[str]:
    """`main`과 다른 경로와 미추적 파일의 저장소 상대 슬래시 경로를 정렬해 반환

    - Git 상태를 바꾸지 않는 읽기 명령(`diff`, `ls-files`)만 씀
    - 두 조회 중 하나라도 실패하면 경로를 빠뜨린 채 검사를 통과시키지 않도록 `QuickCheckError`를 냄
    """
    paths: set[str] = set()
    for args in (DIFF_ARGS, UNTRACKED_ARGS):
        text = git(root, args)
        if text is None:
            raise QuickCheckError(git_failure_message(args))
        paths.update(line.strip().replace("\\", "/") for line in text.splitlines() if line.strip())
    return sorted(paths)


@dataclass(frozen=True)
class QuickPlan:
    """빠른 검사 계획. 문서 전용 여부, BasedPyright 대상, 실행할 테스트 모듈, 안내 문구"""

    docs_only: bool
    pyright_files: tuple[str, ...] = ()
    test_modules: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


def shared_contract_paths(changed: Sequence[str]) -> tuple[str, ...]:
    """변경 경로 중 공용 코어 계약 파일만 정렬해 반환"""
    return tuple(sorted(set(changed).intersection(SHARED_CONTRACT_PATHS)))


def quick_plan(
    root: pathlib.Path,
    changed: Sequence[str],
    *,
    targets: TargetsSelector = check_targets.targets_for_changes,
) -> QuickPlan:
    """변경 경로로 빠른 검사 계획을 만듦

    - 문서만 바뀌면 위생 검사, Ruff, 문서를 읽는 테스트만 실행
    - 그 밖에는 Ruff, 변경한 `.py` 파일의 BasedPyright, 위생 검사, 타깃 테스트를 실행
    - 삭제되었거나 이 워크트리에 없는 `.py` 경로는 BasedPyright 대상에서 뺌(없는 경로를 넘기면 basedpyright가 중단함)
    - 타깃 테스트가 없으면 위생 검사와 Ruff만 실행한다는 안내를 남기고, 공용 코어 계약 변경은 따로 알림
    """
    if is_docs_only(changed):
        return QuickPlan(docs_only=True, test_modules=DOC_READING_TESTS, notes=(DOCS_ONLY_NOTICE,))
    python_files = tuple(
        path for path in changed if path.endswith(PYTHON_SUFFIX) and (root / path).is_file()
    )
    selected = tuple(targets(root, changed))
    notes: list[str] = []
    if not changed:
        notes.append(NO_CHANGE_NOTICE)
    elif python_files and not selected:
        notes.append(NO_TARGET_NOTICE)
    contract = shared_contract_paths(changed)
    if contract:
        notes.append(f"{SHARED_CONTRACT_NOTICE}: {', '.join(contract)}")
    return QuickPlan(docs_only=False, pyright_files=python_files, test_modules=selected, notes=tuple(notes))


def format_plan(plan: QuickPlan) -> str:
    """빠른 검사 계획 안내. 실행하는 정적 검사, 대상 파일, 테스트 모듈, 안내 문구를 출력"""
    lines = [QUICK_PLAN_HEADER, STATIC_LINE]
    if plan.pyright_files:
        lines.append(PYRIGHT_PREFIX + ", ".join(plan.pyright_files))
    if plan.test_modules:
        lines.append(TEST_PREFIX + ", ".join(plan.test_modules))
    lines.extend(f"  {note}" for note in plan.notes)
    return "\n".join(lines)


def quick_test_shards(
    root: pathlib.Path,
    test_modules: Sequence[str],
    records: Mapping[str, float],
    *,
    cpu_count: int | None = None,
) -> tuple[tuple[str, ...], ...]:
    """빠른 검사 타깃 테스트를 샤드 래퍼 제한 시간 안에 들도록 샤드로 나눔

    - 빈 대상은 빈 튜플. 하나의 샤드로 끝나면 원래 모듈 순서를 그대로 유지한 단일 튜플
    - 요청한 모듈 중 찾을 수 없는 경로가 있으면 unittest가 임포트 오류를 보고하도록 한 프로세스로 실행
    - 기록 시간 합계가 목표 시간을 넘을 때만 나누고, 기록이 없으면 코어 수 기준으로 나누되 한 모듈은 그대로 둠
    """
    if not test_modules:
        return ()
    discovered = check_shards.discover_test_modules(str(root))
    if any(name not in discovered for name in test_modules):
        return (tuple(test_modules),)
    paths = {name: discovered[name] for name in test_modules}
    has_timing = any(check_shards.module_seconds(name, records) is not None for name in test_modules)
    cores = os.cpu_count() if cpu_count is None else cpu_count
    default_count = check_shards.default_shard_count(cores)
    if has_timing:
        weights = check_shards.estimate_weights(paths, records)
        estimated_total = sum(weights.values())
        if estimated_total <= QUICK_SHARD_TARGET_SEC:
            return (tuple(test_modules),)
        shard_count = max(
            math.ceil(estimated_total / QUICK_SHARD_TARGET_SEC),
            min(default_count, len(test_modules)),
        )
    else:
        if len(test_modules) == 1:
            return (tuple(test_modules),)
        shard_count = min(default_count, len(test_modules))
        if shard_count <= 1:
            return (tuple(test_modules),)
    shards = check_shards.plan_shards(paths, shard_count, records)
    return tuple(tuple(shard) for shard in shards if shard)

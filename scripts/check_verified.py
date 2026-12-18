"""검증 기록 공용 모듈: 검증 지문과 `verified/` 기록의 저장/조회, 커밋 시점 지문 조회 진입점

- 전체 검증을 통과한 트리를 `verified/`에 기록하고, 커밋 훅이 같은 기록을 조회해 무거운 검사를 생략
- 기록 위치는 Git 공용 디렉터리(`git rev-parse --git-common-dir`) 아래라 작업 트리가 달라도 같은 곳을 봄
- `--staged`는 커밋될 인덱스의 트리 해시(`git write-tree`)와 실행 환경 해시가 모두 같은 기록이 있을 때만 0으로 끝남
- `--staged-plan`은 커밋될 경로를 분류해 정적 검사와 메타 동기화 테스트의 실행 여부를 한 줄 토큰으로 출력
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import sysconfig
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

# - `--root`를 주지 않으면 이 스크립트가 속한 저장소를 조회 대상으로 씀(훅은 저장소 루트에서 호출)
REPO_ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parents[1]

LOG_DIR_NAME: str = "video-scripts-check"
# - 통과한 상태의 검증 기록은 로그와 같은 공용 디렉터리 아래 전용 폴더에 두고 최근 것만 보관
VERIFIED_DIR_NAME: str = "verified"
VERIFIED_FILE_PREFIX: str = "verified-"
VERIFIED_TIME_FORMAT: str = "%Y%m%d-%H%M%S-%f"
VERIFIED_FILE_RE: re.Pattern[str] = re.compile(re.escape(VERIFIED_FILE_PREFIX) + r"\d{8}-\d{6}-\d{6}\.json")
VERIFIED_KEEP_COUNT: int = 5
VERIFIED_TIME_LABEL_FORMAT: str = "%Y-%m-%d %H:%M:%S"
SHORT_HASH_LEN: int = 10

# - 경로 분류 상수. 판단이 어려운 경로는 검사를 실행하는 쪽으로 보수적으로 분류함
PYTHON_PATH_SUFFIXES: tuple[str, ...] = (".py", ".pyi")
PY_EXACT_PATHS: frozenset[str] = frozenset({"pyproject.toml"})
SYNC_PATH_SUFFIXES: tuple[str, ...] = (".md",)
SYNC_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "pyproject.toml",
        ".vscode/settings.json",
        ".gitignore",
        "tests/_repo_root.py",
        "requirements.txt",
        "requirements-dev.txt",
    }
)
SYNC_PATH_PREFIXES: tuple[str, ...] = ("docs/", ".agents/", ".claude/", "src/", "scripts/", "tests/tools/")
DELETION_STATUS_PREFIX: str = "D"
VERIFIED_TEMP_PREFIX: str = ".tmp-verified-"
PLAN_PY_TOKEN: str = "py"
PLAN_NO_PY_TOKEN: str = "no-py"
PLAN_SYNC_TOKEN: str = "sync"
PLAN_NO_SYNC_TOKEN: str = "no-sync"


@dataclass(frozen=True)
class Fingerprint:
    """검증 상태의 두 지문. 작업 트리 내용의 트리 해시와 Python, 패키지 환경의 해시"""

    tree: str
    env: str


@dataclass(frozen=True)
class VerifiedRecord:
    """통과한 검사 한 번의 기록. 통과 시각 라벨, 테스트 수, 지문"""

    verified_at: str
    tests: int
    fingerprint: Fingerprint


@dataclass(frozen=True)
class StagedPlan:
    """커밋될 경로의 분류 결과. 파이썬 정적 검사와 메타 동기화 테스트의 실행 여부"""

    run_py: bool
    run_sync: bool


def short_hash(tree: str) -> str:
    """사람이 보는 짧은 트리 해시"""
    return tree[:SHORT_HASH_LEN]


def git_stdout(
    root: str,
    args: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
    strip: bool = False,
) -> str | None:
    """Git 명령의 표준 출력. 저장소가 아니거나 명령이 실패하거나 실행할 수 없으면 None"""
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() if strip else completed.stdout


def git_text(root: str, args: Sequence[str], env: Mapping[str, str] | None = None) -> str | None:
    """git 명령의 표준 출력. 저장소가 아니거나 명령이 실패하면 None"""
    return git_stdout(root, args, env=env, strip=True)


def resolve_common_git_dir(root: str) -> pathlib.Path | None:
    """Git 공용 디렉터리 경로. Git 저장소가 아니면 None

    - 링크드 워크트리에서는 공용 저장소의 Git 디렉터리를 가리켜, 작업 트리가 달라도 같은 기록을 봄
    """
    output = git_text(root, ["rev-parse", "--git-common-dir"])
    if not output:
        return None
    return pathlib.Path(root, output).resolve()


def installed_packages(site_dir: str) -> list[tuple[str, str]]:
    """site-packages의 dist-info 디렉터리 이름에서 패키지 이름과 버전을 읽음. pip을 실행하지 않아 빠름

    - 디렉터리가 없으면 빈 목록(환경 지문은 Python 버전만 반영)
    """
    try:
        with os.scandir(site_dir) as entries:
            found = [entry.name for entry in entries if entry.is_dir() and entry.name.endswith(".dist-info")]
    except OSError:
        return []
    packages: list[tuple[str, str]] = []
    for dist_name in found:
        name, _sep, version = dist_name[: -len(".dist-info")].rpartition("-")
        if name:
            packages.append((name, version))
    return sorted(packages)


def environment_hash(python_version: str, packages: Sequence[tuple[str, str]]) -> str:
    """Python 버전과 패키지 이름, 버전 목록의 해시. 패키지가 바뀌면 달라짐"""
    lines = [python_version, *(f"{name}=={version}" for name, version in sorted(packages))]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def environment_fingerprint() -> str:
    """현재 Python 버전과 설치 패키지의 환경 지문. 같은 실행 환경이면 같은 값"""
    return environment_hash(sys.version, installed_packages(sysconfig.get_paths()["purelib"]))


def save_verified(verified_dir: pathlib.Path, fingerprint: Fingerprint, tests: int, now: datetime) -> None:
    """통과한 상태를 기록하고 최근 VERIFIED_KEEP_COUNT개만 남김

    - 임시 파일을 거쳐 원자적으로 배치해, 같은 폴더를 다른 프로세스가 읽는 중에 반쯤 쓴 JSON을 보지 않게 함
    """
    record = {
        "verified_at": now.strftime(VERIFIED_TIME_LABEL_FORMAT),
        "tests": tests,
        "tree": fingerprint.tree,
        "env": fingerprint.env,
    }
    name = VERIFIED_FILE_PREFIX + now.strftime(VERIFIED_TIME_FORMAT) + ".json"
    verified_dir.mkdir(parents=True, exist_ok=True)
    handle_fd, temp_name = tempfile.mkstemp(prefix=VERIFIED_TEMP_PREFIX, dir=verified_dir)
    try:
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, indent=1))
        os.replace(temp_name, verified_dir / name)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        raise
    names = sorted(
        entry.name for entry in verified_dir.iterdir() if entry.is_file() and VERIFIED_FILE_RE.fullmatch(entry.name)
    )
    for old in names[:-VERIFIED_KEEP_COUNT]:
        with contextlib.suppress(OSError):
            (verified_dir / old).unlink()


def find_verified(verified_dir: pathlib.Path, fingerprint: Fingerprint) -> VerifiedRecord | None:
    """두 지문이 같은 가장 최근 검증 기록. 기록이 없거나 깨졌으면 None

    - JSON 최상위가 객체가 아니거나(`[]`, `null` 등) 테스트 수가 정수가 아니어도 예외 없이 건너뜀
    """
    if not verified_dir.is_dir():
        return None
    for path in sorted(verified_dir.iterdir(), reverse=True):
        if not VERIFIED_FILE_RE.fullmatch(path.name):
            continue
        try:
            raw: object = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        tests = raw.get("tests")
        record = VerifiedRecord(
            verified_at=str(raw.get("verified_at", "")),
            tests=tests if isinstance(tests, int) and not isinstance(tests, bool) else 0,
            fingerprint=Fingerprint(tree=str(raw.get("tree", "")), env=str(raw.get("env", ""))),
        )
        if record.fingerprint == fingerprint:
            return record
    return None


def staged_tree_hash(root: str) -> str | None:
    """커밋될 인덱스의 트리 해시. Git 저장소가 아니거나 인덱스를 읽지 못하면 None

    - `GIT_*` 환경 변수를 그대로 넘겨 `git commit <경로>`가 만든 임시 인덱스와 Git 디렉터리를 따름
    - 인덱스를 바꾸지 않고 읽기만 함
    """
    return git_text(root, ["write-tree"])


def git_nul_paths(root: str, args: Sequence[str]) -> list[str] | None:
    """NUL로 구분된 git 경로 목록. 명령이 실패하면 None

    - `GIT_*` 환경 변수를 상속해 `git commit <경로>`가 만든 임시 인덱스와 Git 디렉터리를 따름
    """
    try:
        completed = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return [part.decode("utf-8", "replace") for part in completed.stdout.split(b"\0") if part]


def staged_changed_paths(root: str) -> list[str] | None:
    """커밋될 변경 경로. 삭제와 이름 변경의 양쪽 경로를 포함하고, Git 정보를 읽지 못하면 None

    - `--diff-filter`를 쓰지 않아 삭제된 `.py`나 `docs/` 경로도 검사 대상으로 남음
    - `--no-renames`로 이름 변경을 삭제와 추가로 나눠 기존 경로도 함께 반환(기본 이름 변경 감지는 새 경로만 남김)
    - 아직 커밋이 없는 저장소는 비교 기준이 없으므로 인덱스 전체를 첫 커밋 대상으로 봄
    """
    paths = git_nul_paths(root, ["diff", "--cached", "--name-only", "--no-renames", "-z"])
    if paths is not None:
        return paths
    if git_text(root, ["rev-parse", "--verify", "--quiet", "HEAD"]) is None:
        return git_nul_paths(root, ["ls-files", "--cached", "-z"])
    return None


def staged_changed_statuses(root: str) -> list[tuple[str, str]] | None:
    """커밋될 변경의 (상태, 경로) 목록. 삭제와 이름 변경의 양쪽 경로를 포함하고, Git 정보를 읽지 못하면 None

    - `--name-status`의 출력은 `상태`와 `경로`가 NUL로 번갈아 오므로 두 칸씩 묶어 읽음
    - 이름 변경 감지를 끄면 `git mv`도 기존 경로 삭제(`D`)와 새 경로 추가(`A`)로 나뉘어 분류에서 빠지지 않음
    - 아직 커밋이 없는 저장소는 인덱스 전체를 추가(`A`)로 봄
    """
    tokens = git_nul_paths(root, ["diff", "--cached", "--name-status", "--no-renames", "-z"])
    if tokens is None:
        if git_text(root, ["rev-parse", "--verify", "--quiet", "HEAD"]) is not None:
            return None
        listed = git_nul_paths(root, ["ls-files", "--cached", "-z"])
        return None if listed is None else [("A", path) for path in listed]
    return [(tokens[index], tokens[index + 1]) for index in range(0, len(tokens) - 1, 2)]


def normalize_repo_path(path: str) -> str:
    """분류용 저장소 상대 경로. 구분자를 `/`로 바꾸고 선행 `./`를 지움"""
    normalized = path.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def classify_staged_paths(paths: Sequence[str]) -> StagedPlan:
    """커밋될 경로에서 실행할 검사 묶음. 판단이 어려운 경로는 실행 쪽으로 분류"""
    run_py = False
    run_sync = False
    for raw in paths:
        path = normalize_repo_path(raw).casefold()
        if path.endswith(PYTHON_PATH_SUFFIXES) or path in PY_EXACT_PATHS:
            run_py = True
        if path.endswith(SYNC_PATH_SUFFIXES) or path in SYNC_EXACT_PATHS or path.startswith(SYNC_PATH_PREFIXES):
            run_sync = True
        if run_py and run_sync:
            break
    return StagedPlan(run_py=run_py, run_sync=run_sync)


def classify_staged_changes(changes: Sequence[tuple[str, str]]) -> StagedPlan:
    """커밋될 (상태, 경로) 목록에서 실행할 검사 묶음

    - 삭제(`D`, 이름 변경의 기존 경로 포함)는 경로만으로 관련 검사를 알 수 없어 동기화 테스트를 함께 실행
    - 경로 분류는 `classify_staged_paths`와 같은 규칙을 씀
    """
    plan = classify_staged_paths([path for _status, path in changes])
    if plan.run_sync:
        return plan
    deleted = any(status.upper().startswith(DELETION_STATUS_PREFIX) for status, _path in changes)
    return StagedPlan(run_py=plan.run_py, run_sync=deleted)


def staged_plan_for_root(root: str) -> StagedPlan:
    """커밋될 경로의 분류 결과. 경로를 읽지 못하면 두 검사를 모두 실행하는 쪽으로 판단"""
    changes = staged_changed_statuses(root)
    if changes is None:
        return StagedPlan(run_py=True, run_sync=True)
    return classify_staged_changes(changes)


def plan_token(plan: StagedPlan) -> str:
    """훅이 읽는 한 줄 토큰. `py`/`no-py`와 `sync`/`no-sync`를 공백으로 나열"""
    py_token = PLAN_PY_TOKEN if plan.run_py else PLAN_NO_PY_TOKEN
    sync_token = PLAN_SYNC_TOKEN if plan.run_sync else PLAN_NO_SYNC_TOKEN
    return f"{py_token} {sync_token}"


def verified_dir_for_root(root: str) -> pathlib.Path | None:
    """Git 공용 디렉터리 아래 검증 기록 폴더. Git 저장소가 아니면 None"""
    common = resolve_common_git_dir(root)
    return common / LOG_DIR_NAME / VERIFIED_DIR_NAME if common is not None else None


def check_staged_verified(root: str) -> VerifiedRecord | None:
    """커밋될 인덱스와 현재 실행 환경의 지문이 같은 검증 기록. 하나라도 다르거나 읽지 못하면 None"""
    tree = staged_tree_hash(root)
    verified_dir = verified_dir_for_root(root)
    if tree is None or verified_dir is None:
        return None
    return find_verified(verified_dir, Fingerprint(tree=tree, env=environment_fingerprint()))


def main(argv: Sequence[str] | None = None) -> int:
    """`--staged` 지문이 검증 기록과 같으면 0, `--staged-plan`은 분류 토큰을 출력하고 0을 반환하는 CLI 진입점"""
    parser = argparse.ArgumentParser(description="검증 기록 조회 진입점")
    parser.add_argument("--staged", action="store_true", help="커밋될 인덱스의 트리 해시로 검증 기록을 조회합니다.")
    parser.add_argument(
        "--staged-plan",
        action="store_true",
        help="커밋될 경로로 정적 검사와 동기화 테스트의 실행 여부를 한 줄로 출력합니다.",
    )
    parser.add_argument(
        "--root",
        default=str(REPO_ROOT),
        help="저장소 루트 경로(기본값: 이 스크립트가 속한 저장소)",
    )
    args = parser.parse_args(argv)
    if args.staged_plan:
        print(plan_token(staged_plan_for_root(args.root)), flush=True)
        return 0
    record = check_staged_verified(args.root) if args.staged else None
    if record is None:
        return 1
    print(
        "[pre-commit] 이미 검증됨: "
        f"{record.verified_at}, 테스트 {record.tests}개, 트리 {short_hash(record.fingerprint.tree)}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

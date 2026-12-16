"""검증 기록 공용 모듈: 검증 지문과 `verified/` 기록의 저장/조회, 커밋 시점 지문 조회 진입점

- 전체 검증을 통과한 트리를 `verified/`에 기록하고, 커밋 훅이 같은 기록을 조회해 무거운 검사를 생략
- 기록 위치는 Git 공용 디렉터리(`git rev-parse --git-common-dir`) 아래라 작업 트리가 달라도 같은 곳을 봄
- `--staged`는 커밋될 인덱스의 트리 해시(`git write-tree`)와 실행 환경 해시가 모두 같은 기록이 있을 때만 0으로 끝남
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


def short_hash(tree: str) -> str:
    """사람이 보는 짧은 트리 해시"""
    return tree[:SHORT_HASH_LEN]


def git_text(root: str, args: Sequence[str], env: Mapping[str, str] | None = None) -> str | None:
    """git 명령의 표준 출력. 저장소가 아니거나 명령이 실패하면 None"""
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
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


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
    """통과한 상태를 기록하고 최근 VERIFIED_KEEP_COUNT개만 남김"""
    record = {
        "verified_at": now.strftime(VERIFIED_TIME_LABEL_FORMAT),
        "tests": tests,
        "tree": fingerprint.tree,
        "env": fingerprint.env,
    }
    name = VERIFIED_FILE_PREFIX + now.strftime(VERIFIED_TIME_FORMAT) + ".json"
    verified_dir.mkdir(parents=True, exist_ok=True)
    (verified_dir / name).write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    names = sorted(
        entry.name for entry in verified_dir.iterdir() if entry.is_file() and VERIFIED_FILE_RE.fullmatch(entry.name)
    )
    for old in names[:-VERIFIED_KEEP_COUNT]:
        with contextlib.suppress(OSError):
            (verified_dir / old).unlink()


def find_verified(verified_dir: pathlib.Path, fingerprint: Fingerprint) -> VerifiedRecord | None:
    """두 지문이 같은 가장 최근 검증 기록. 기록이 없거나 깨졌으면 None"""
    if not verified_dir.is_dir():
        return None
    for path in sorted(verified_dir.iterdir(), reverse=True):
        if not VERIFIED_FILE_RE.fullmatch(path.name):
            continue
        try:
            raw: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tests = raw.get("tests")
        record = VerifiedRecord(
            verified_at=str(raw.get("verified_at", "")),
            tests=tests if isinstance(tests, int) else 0,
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
    """`--staged` 지문이 검증 기록과 같으면 0, 아니면 1을 반환하는 CLI 진입점"""
    parser = argparse.ArgumentParser(description="검증 기록 조회 진입점")
    parser.add_argument("--staged", action="store_true", help="커밋될 인덱스의 트리 해시로 검증 기록을 조회합니다.")
    parser.add_argument(
        "--root",
        default=str(REPO_ROOT),
        help="저장소 루트 경로(기본값: 이 스크립트가 속한 저장소)",
    )
    args = parser.parse_args(argv)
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

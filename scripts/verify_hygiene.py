"""저장소 위생 및 로컬 환경 정보 유출 검사 스크립트"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Any

HYGIENE_RULES_PATH: pathlib.Path = pathlib.Path(__file__).resolve().parent / "hygiene_rules.json"


def _load_rules() -> dict[str, Any]:
    """금지 경로 규칙 JSON을 읽어 검사 목록을 돌려줌

    - `scripts/hygiene_rules.json`이 금지 이름, 디렉터리, 접두/접미의 단일 기준 정의
    """
    data: object = json.loads(HYGIENE_RULES_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{HYGIENE_RULES_PATH.name}: 규칙은 JSON 객체여야 함")
    return data


def _string_list(rules: dict[str, Any], key: str) -> tuple[str, ...]:
    """규칙 JSON의 문자열 배열 항목을 튜플로 변환"""
    value = rules.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{HYGIENE_RULES_PATH.name}: '{key}'는 문자열 배열이어야 함")
    return tuple(value)


_RULES = _load_rules()

FORBIDDEN_EXACT_NAMES: frozenset[str] = frozenset(_string_list(_RULES, "forbidden_exact_names"))

FORBIDDEN_DIR_PARTS: frozenset[str] = frozenset(_string_list(_RULES, "forbidden_dir_parts"))

FORBIDDEN_PREFIXES: tuple[str, ...] = _string_list(_RULES, "forbidden_prefixes")

FORBIDDEN_SUFFIXES: tuple[str, ...] = _string_list(_RULES, "forbidden_suffixes")

FORBIDDEN_SUBSTRINGS: tuple[str, ...] = _string_list(_RULES, "forbidden_substrings")

SCANNABLE_EXACT_NAMES: frozenset[str] = frozenset({
    ".gitignore",
})

SCANNABLE_SUFFIXES: frozenset[str] = frozenset({
    ".py",
    ".ps1",
    ".toml",
    ".json",
    ".txt",
    ".md",
    ".yml",
    ".yaml",
    ".sh",
    ".ipynb",
    ".xml",
    ".ini",
    ".cfg",
    ".svg",
})

WIN_HOME_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Windows 사용자 홈 절대 경로",
        re.compile(r"[A-Za-z]:\\+Users\\+[^\\\s\"'`]+", re.IGNORECASE),
    ),
    (
        "Windows 사용자 홈 슬래시 경로",
        re.compile(r"[A-Za-z]:/Users/[^/\s\"'`]+", re.IGNORECASE),
    ),
)

# http(s):// 등의 URI 스킴과 문자열 끝 줄바꿈 이스케이프(\n, \t, \r) 오탐을 피하면서 모든 드라이브 경로를 탐지
WINDOWS_DRIVE_PATH_RE: re.Pattern[str] = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z]:(?:[/]|\\(?!(?:[ntr](?=[\"'`\s]|$))))"
)

# 패턴 리터럴 자체 오탐 방지를 위해 경계/선행 문맥을 제한
LEAK_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Unix 사용자 홈 절대 경로",
        re.compile(r"(?<![A-Za-z0-9_])/(?:Users|home)/[A-Za-z0-9._-]+"),
    ),
    (
        "Windows UNC 네트워크 절대 경로",
        re.compile(
            r"(?<![A-Za-z0-9_:\\])(?:\\\\\\\\[A-Za-z0-9._-]+\\\\|\\\\[A-Za-z0-9._-]+\\(?!\\))[^\\\s\"'`<>|*?]+"
        ),
    ),
    (
        "사설 IPv4 주소",
        re.compile(
            r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
        ),
    ),
    (
        "풀 스레드/프로세스 수 하드코딩(max_workers)",
        re.compile(r"(?:Process|Thread)PoolExecutor\([^)]*max_workers\s*="),
    ),
)

IGNORE_MARKER: str = "hygiene: ignore"
FAKE_PATH_HELPER_REL_PATH: str = "tests/_fake_paths.py"
FAKE_PATH_BASELINE_REL_PATH: str = "scripts/fake_path_baseline.json"
FAKE_PATH_VIOLATION_REASON: str = "fake drive path outside tests/_fake_paths.py, use the helper"


@dataclass(frozen=True)
class HygieneViolation:
    """저장소 위생 또는 로컬 환경 정보 유출 위반 항목"""

    path: str
    line: int | None
    reason: str
    snippet: str = ""

    def format(self) -> str:
        """위반 항목을 사람이 읽기 쉬운 로그 문자열로 포맷"""
        loc = f"{self.path}:{self.line}" if self.line is not None else self.path
        tail = f" -> {self.snippet}" if self.snippet else ""
        return f"[HYGIENE FAIL] {loc} ({self.reason}){tail}"


SNIPPET_MAX_LEN: int = 120


def _normalize_rel_path(rel_posix_path: str) -> str:
    norm = rel_posix_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm.removeprefix("./")
    return norm


def _is_test_path(norm_posix_path: str) -> bool:
    return norm_posix_path == "tests" or norm_posix_path.startswith("tests/")


def _is_fake_path_baseline_target(norm_posix_path: str) -> bool:
    """가짜 드라이브 경로 기준선을 적용할 테스트 파일인지 판별

    - 가짜 경로 단일 공급 모듈은 기준선 대상에서 제외
    """
    return (
        _is_test_path(norm_posix_path)
        and norm_posix_path != FAKE_PATH_HELPER_REL_PATH
    )


def count_windows_drive_path_matches(text: str) -> int:
    """`hygiene: ignore` 줄을 건너뛰고 드라이브 경로 패턴 일치 수를 셈"""
    return sum(
        len(WINDOWS_DRIVE_PATH_RE.findall(line))
        for line in text.splitlines()
        if IGNORE_MARKER not in line
    )


def fake_path_baseline_path(root: pathlib.Path) -> pathlib.Path:
    """저장소 루트 아래 가짜 드라이브 경로 기준선 JSON 경로를 돌려줌"""
    return root / FAKE_PATH_BASELINE_REL_PATH


def load_fake_path_baseline(path: pathlib.Path) -> dict[str, int]:
    """가짜 드라이브 경로 기준선 JSON을 읽음(파일이 없으면 빈 기준선)"""
    if not path.is_file():
        return {}
    data: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: 기준선은 JSON 객체여야 함")
    baseline: dict[str, int] = {}
    for key, value in data.items():
        if (
            not isinstance(key, str)
            or not isinstance(value, int)
            or isinstance(value, bool)
            or value < 0
        ):
            raise ValueError(f"{path.name}: '{key}' 항목은 음이 아닌 정수여야 함")
        baseline[_normalize_rel_path(key)] = value
    return baseline


def _detect_windows_drive_reason(line: str, norm_posix_path: str) -> str | None:
    """Windows 홈 경로 및(비테스트 파일 대상) 임의 드라이브 절대 경로 유출 여부를 검사"""
    for reason, pattern in WIN_HOME_RULES:
        if pattern.search(line):
            return reason
    if not _is_test_path(norm_posix_path) and WINDOWS_DRIVE_PATH_RE.search(line):
        if norm_posix_path == ".vscode/settings.json":
            return "IDE 설정 내 절대 드라이브 경로(${workspaceFolder} 사용 권장)"
        return "Windows 드라이브 절대 경로"
    return None


def is_scannable_path(file_path: pathlib.Path) -> bool:
    """본문 로컬 정보 유출 스캔 대상 파일 여부(확장자 또는 dotfile 명칭)를 판별"""
    return (
        file_path.suffix.lower() in SCANNABLE_SUFFIXES
        or file_path.name in SCANNABLE_EXACT_NAMES
    )


def is_forbidden_path(rel_posix_path: str) -> str | None:
    """추적, 스테이징되어서는 안 되는 경로인지 검사하고, 위반 사유를 반환"""
    norm = _normalize_rel_path(rel_posix_path)
    p = pathlib.PurePosixPath(norm)
    name = p.name

    if norm in FORBIDDEN_EXACT_NAMES or name in FORBIDDEN_EXACT_NAMES:
        return "로컬 환경/플레이그라운드 전용 파일"
    if any(part in FORBIDDEN_DIR_PARTS for part in p.parts):
        return "가상환경 또는 캐시 디렉터리"
    if any(part.startswith(prefix) for part in p.parts for prefix in FORBIDDEN_PREFIXES):
        return "로컬 캐시/환경 전용 파일"
    if any(name.endswith(suffix) for suffix in FORBIDDEN_SUFFIXES) or any(
        sub in name for sub in FORBIDDEN_SUBSTRINGS
    ):
        return "바이트코드/로그/DB/내보내기 산출물"
    return None


def scan_text(rel_posix_path: str, text: str) -> list[HygieneViolation]:
    """파일 본문에서 로컬 환경 유추 가능한 경로, IP, 하드웨어/스레드 하드코딩을 검사"""
    violations: list[HygieneViolation] = []
    norm = _normalize_rel_path(rel_posix_path)

    for idx, line in enumerate(text.splitlines(), 1):
        if IGNORE_MARKER in line:
            continue
        snippet = line.strip()[:SNIPPET_MAX_LEN]
        win_reason = _detect_windows_drive_reason(line, norm)
        if win_reason is not None:
            violations.append(
                HygieneViolation(
                    path=norm,
                    line=idx,
                    reason=win_reason,
                    snippet=snippet,
                )
            )
        for reason, pattern in LEAK_RULES:
            if pattern.search(line):
                violations.append(
                    HygieneViolation(
                        path=norm,
                        line=idx,
                        reason=reason,
                        snippet=snippet,
                    )
                )
    return violations


def _git_paths(args: list[str]) -> list[str]:
    out = subprocess.check_output(
        ["git", *args],
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return [entry for entry in out.split("\0") if entry]


def collect_target_paths(staged_only: bool) -> list[str]:
    """검사 대상 상대 경로(POSIX 형식) 목록을 수집"""
    if staged_only:
        return _git_paths(["diff", "--cached", "--name-only", "-z", "--diff-filter=ACMRT"])

    tracked = _git_paths(["ls-files", "-z"])
    untracked = _git_paths(["ls-files", "-z", "--others", "--exclude-standard"])
    # 중복 제거 및 순서 보존
    seen: set[str] = set()
    merged: list[str] = []
    for rel in [*tracked, *untracked]:
        norm = rel.replace("\\", "/")
        if norm not in seen:
            seen.add(norm)
            merged.append(norm)
    return merged


def run_hygiene_check(
    repo_root: pathlib.Path,
    staged_only: bool = False,
    content_root: pathlib.Path | None = None,
    baseline_path: pathlib.Path | None = None,
) -> tuple[list[HygieneViolation], int]:
    """대상 파일 목록에 대해 금지 경로와 로컬 정보 유출 규칙을 검증"""
    paths = collect_target_paths(staged_only=staged_only)
    read_root = content_root or repo_root
    baseline = load_fake_path_baseline(baseline_path or fake_path_baseline_path(read_root))
    violations: list[HygieneViolation] = []

    for rel in paths:
        forbidden_reason = is_forbidden_path(rel)
        if forbidden_reason is not None:
            violations.append(HygieneViolation(path=rel, line=None, reason=forbidden_reason))
            continue

        file_path = read_root / rel
        if not file_path.is_file():
            continue
        if not is_scannable_path(file_path):
            continue

        text = file_path.read_text(encoding="utf-8", errors="replace")
        violations.extend(scan_text(rel, text))

        norm = _normalize_rel_path(rel)
        if not _is_fake_path_baseline_target(norm):
            continue
        count = count_windows_drive_path_matches(text)
        allowed = baseline.get(norm, 0)
        if count > allowed:
            violations.append(
                HygieneViolation(
                    path=norm,
                    line=None,
                    reason=FAKE_PATH_VIOLATION_REASON,
                    snippet=f"count {count} > baseline {allowed}",
                )
            )
        elif count < allowed:
            print(
                f"[hygiene] note: {norm} has {count} fake drive path matches below "
                f"baseline {allowed}; lower scripts/fake_path_baseline.json with "
                "--write-fake-path-baseline",
                file=sys.stderr,
            )

    return violations, len(paths)


def write_fake_path_baseline(repo_root: pathlib.Path) -> int:
    """현재 테스트 파일의 드라이브 경로 일치 수로 기준선 JSON을 다시 씀

    - 기존 기준선보다 늘어난 항목이 있으면 쓰지 않고 실패
    - 기준선 파일이 없으면 현재 수치로 새로 만듦
    - 파일이 사라졌거나 수치가 0인 항목은 지움
    """
    baseline_path = fake_path_baseline_path(repo_root)
    existing = (
        load_fake_path_baseline(baseline_path) if baseline_path.is_file() else None
    )
    current: dict[str, int] = {}
    for rel in collect_target_paths(staged_only=False):
        norm = _normalize_rel_path(rel)
        if not _is_fake_path_baseline_target(norm):
            continue
        file_path = repo_root / norm
        if not file_path.is_file() or not is_scannable_path(file_path):
            continue
        text = file_path.read_text(encoding="utf-8", errors="replace")
        count = count_windows_drive_path_matches(text)
        if count > 0:
            current[norm] = count

    if existing is not None:
        raised = [
            f"{path}: {existing.get(path, 0)} -> {count}"
            for path, count in sorted(current.items())
            if count > existing.get(path, 0)
        ]
        if raised:
            for item in raised:
                print(
                    f"[hygiene] fake path baseline cannot be raised ({item}); "
                    "use tests/_fake_paths.py instead",
                    file=sys.stderr,
                )
            return 1

    ordered = dict(sorted(current.items()))
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(
        json.dumps(ordered, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"[hygiene] wrote fake path baseline "
        f"({len(ordered)} files, {sum(ordered.values())} matches)"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점: 저장소 위생 및 로컬 환경 정보 유출 여부를 점검"""
    parser = argparse.ArgumentParser(
        description="비대상 파일 및 로컬 환경 정보 유출 여부를 점검합니다."
    )
    parser.add_argument(
        "--staged",
        action="store_true",
        help="Git 스테이징 영역(--cached) 파일만 대상으로 검사합니다.",
    )
    parser.add_argument(
        "--content-root",
        type=pathlib.Path,
        default=None,
        help="본문을 읽을 루트 디렉터리(스테이징 스냅샷 검사 시 지정).",
    )
    parser.add_argument(
        "--write-fake-path-baseline",
        action="store_true",
        help="현재 테스트 파일의 가짜 드라이브 경로 일치 수로 기준선 JSON을 다시 씁니다(늘리기 불가).",
    )
    args = parser.parse_args(argv)

    repo_root = pathlib.Path(__file__).resolve().parent.parent
    if args.write_fake_path_baseline:
        return write_fake_path_baseline(repo_root)

    baseline_path = fake_path_baseline_path(repo_root)
    if args.content_root is not None:
        stage_baseline = fake_path_baseline_path(args.content_root)
        # - 스테이징 스냅샷에 기준선 파일이 없으면 스크립트 루트, 그다음 작업 트리 기준선을 씀
        if stage_baseline.is_file():
            baseline_path = stage_baseline
        elif not baseline_path.is_file():
            baseline_path = fake_path_baseline_path(pathlib.Path.cwd())
    violations, checked_count = run_hygiene_check(
        repo_root,
        staged_only=bool(args.staged),
        content_root=args.content_root,
        baseline_path=baseline_path,
    )

    if violations:
        for item in violations:
            print(item.format(), file=sys.stderr)
        return 1

    scope = "staged" if args.staged else "workspace"
    print(f"[hygiene] OK ({scope}, {checked_count} files verified, 0 violations)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

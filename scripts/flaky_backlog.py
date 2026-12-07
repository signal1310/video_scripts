"""간헐 실패 장부 정리 도구: 열린 확정 테스트를 모듈 단위로 묶어 목록과 워커 브리프를 만들고, 정리한 테스트를 닫음

- 장부 경로는 `check_runner`와 같은 `resolve_log_path`를 씀(로그 디렉터리의 `flaky-ledger.jsonl`)
- `list`: 열린 확정 백로그를 관련 모듈 그룹으로 묶어 실패 횟수, 확정 횟수, 마지막 시각, 확정 계기와 함께 보여 주고 필요한 워커 수를 한 줄로 알림
- `brief --out <디렉터리>`: 그룹마다 `queue_implementer`에 바로 붙여 넣을 워커 브리프 파일을 씀(브리지를 부르지 않고 파일만 생성)
- `resolve <테스트 id...> --note <설명>`: 정리한 테스트에 `resolved` 사건을 덧붙임
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

REPO_ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.check_runner import resolve_log_path  # noqa: E402
from scripts.flaky_ledger import (  # noqa: E402
    LEDGER_FILE_NAME,
    LedgerRow,
    read_events,
    resolve_tests,
    summarize,
)

# - 워커 한 명이 한 번에 다루는 최대 테스트 수. 그룹이 작으면 그룹 수가 워커 수를 정함
MAX_TESTS_PER_WORKER: int = 25
DEFAULT_TIMES: int = 20
DEFAULT_LOAD: int = 8
WORKER_RULES_FILE: str = "flaky_worker_rules.md"
# - 확정 계기가 없던 옛 확정(다음 실행 통과)은 수동 확정으로 표기
SOURCE_MANUAL_LABEL: str = "manual"


@dataclass(frozen=True)
class BacklogTest:
    """열린 확정 테스트 하나의 정리 정보"""

    test: str
    module: str
    fails: int
    confirmed: int
    last_seen: str
    source: str


@dataclass
class BacklogGroup:
    """관련 모듈을 한데 묶은 정리 단위. 테스트는 실패 많은 순"""

    name: str
    tests: list[BacklogTest] = field(default_factory=lambda: [])

    @property
    def modules(self) -> list[str]:
        """그룹 안 모듈을 실패 합계 많은 순, 이름 순으로 반환. 재현 실행의 앞 모듈 판정에 씀"""
        totals: dict[str, int] = {}
        for test in self.tests:
            totals[test.module] = totals.get(test.module, 0) + test.fails
        return sorted(totals, key=lambda module: (-totals[module], module))


def test_module(test_id: str) -> str:
    """테스트 id(`모듈.클래스.메서드`)에서 모듈 점 경로를 뽑음. 모듈 파일은 `test_`로 시작하는 첫 마디"""
    parts = test_id.split(".")
    for index, part in enumerate(parts):
        if part.startswith("test_") and index < len(parts) - 1:
            return ".".join(parts[: index + 1])
    return ".".join(parts[:-1]) if len(parts) > 1 else test_id


def group_name(module: str) -> str:
    """모듈을 관련 모듈 그룹 이름으로. `tests` 바로 아래 모듈은 자기 자신, 아니면 부모 패키지"""
    parts = module.split(".")
    return module if len(parts) <= 2 else ".".join(parts[:-1])


def collect_backlog(events: Sequence[dict[str, str | None]]) -> list[BacklogGroup]:
    """열린 확정 테스트를 그룹으로 묶고, 그룹은 테스트 수 많은 순, 그룹 안 테스트는 실패 많은 순으로 정렬

    - 확정 계기가 없는 옛 확정은 `manual`로 표기
    """
    groups: dict[str, BacklogGroup] = {}
    for row in _open_rows(events):
        module = test_module(row.test)
        name = group_name(module)
        groups.setdefault(name, BacklogGroup(name))
        groups[name].tests.append(
            BacklogTest(row.test, module, row.fails, row.confirmed, row.last_seen, row.source or SOURCE_MANUAL_LABEL)
        )
    ordered = sorted(groups.values(), key=lambda group: (-len(group.tests), group.name))
    for group in ordered:
        group.tests.sort(key=lambda test: (-test.fails, -test.confirmed, test.test))
    return ordered


def _open_rows(events: Sequence[dict[str, str | None]]) -> list[LedgerRow]:
    """정리 대상 행: 열린 확정만"""
    return [row for row in summarize(events) if row.open]


def needed_workers(groups: Sequence[BacklogGroup]) -> int:
    """배치에 필요한 워커 수: 그룹당 하나, 테스트가 많으면 25개당 하나로 늘림"""
    total = sum(len(group.tests) for group in groups)
    by_size = -(-total // MAX_TESTS_PER_WORKER)
    return max(len(groups), by_size)


def source_label(source: str) -> str:
    """확정 계기를 사람이 읽는 표기로. 자동 재실행이 아니면 수동 확정"""
    return "auto-retry" if source == "auto-retry" else "수동"


def format_list(groups: Sequence[BacklogGroup]) -> str:
    """열린 확정 백로그를 그룹별 목록과 필요한 워커 수 한 줄로 표시"""
    total = sum(len(group.tests) for group in groups)
    if not groups:
        return "간헐 실패 장부: 열린 확정 없음 (정리할 백로그가 없습니다)"
    lines = [f"간헐 실패 장부: 열린 확정 {total}개, 그룹 {len(groups)}개"]
    for group in groups:
        lines.append(f"[{group.name}] 테스트 {len(group.tests)}개")
        for test in group.tests:
            lines.append(
                f"  실패 {test.fails}회, 확정 {test.confirmed}회, 마지막 {test.last_seen}, "
                f"계기 {source_label(test.source)}  {test.test}"
            )
    lines.append(
        f"권장 워커 수: {needed_workers(groups)}개 (그룹당 하나, 워커당 최대 {MAX_TESTS_PER_WORKER}개)"
    )
    return "\n".join(lines)


def repro_lines(module: str, group: BacklogGroup) -> list[str]:
    """`flaky_repeat.py` 재현 줄. 단독 실행과, 앞 모듈이 있으면 순서 의존 확인용 앞 모듈 실행을 함께 만듦"""
    lines = [f".venv\\Scripts\\python.exe scripts/flaky_repeat.py {module} --times {DEFAULT_TIMES} --load {DEFAULT_LOAD}"]
    modules = group.modules
    position = modules.index(module)
    if position > 0:
        preceding = modules[position - 1]
        lines.append(
            f".venv\\Scripts\\python.exe scripts/flaky_repeat.py {preceding} {module}"
            f" --times {DEFAULT_TIMES} --load {DEFAULT_LOAD}"
        )
    return lines


def allowed_paths(group: BacklogGroup) -> list[str]:
    """그룹 테스트가 있는 모듈 파일의 저장소 상대 경로. 워커 `allowed_paths` 제안에 씀"""
    return sorted({module.replace(".", "/") + ".py" for module in group.modules})


def worker_brief(group: BacklogGroup, rules_text: str) -> str:
    """그룹 하나의 워커 브리프 본문. 테스트 id, 횟수, 재현 줄, 강화 규칙, `allowed_paths` 제안을 담음"""
    header = [
        f"# Flaky sweep brief: {group.name}",
        "",
        "Fix the flaky tests below. Tests only: do not edit src/. Do not weaken assertions.",
        "",
        "## allowed_paths",
        "```",
        f"allowed_paths: {allowed_paths(group)}",
        "```",
        "",
        "## Tests (test id | fails | confirmed | source)",
        "```",
    ]
    header.extend(
        f"{test.test} | {test.fails} | {test.confirmed} | {source_label(test.source)}" for test in group.tests
    )
    header.append("```")
    header.append("")
    header.append("## Reproduction lines")
    header.append("```")
    for module in group.modules:
        header.append(f"# module: {module}")
        header.extend(repro_lines(module, group))
    header.append("```")
    header.append("")
    header.append(rules_text.rstrip())
    header.append("")
    return "\n".join(header)


def brief_file_name(group: BacklogGroup) -> str:
    """그룹 이름을 파일 이름으로. 점은 이중 밑줄로 바꿈"""
    return group.name.replace(".", "__") + ".md"


def write_briefs(groups: Sequence[BacklogGroup], out_dir: pathlib.Path, rules_text: str) -> list[pathlib.Path]:
    """그룹마다 브리프 파일을 쓰고 쓴 경로 목록을 반환"""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[pathlib.Path] = []
    for group in groups:
        path = out_dir / brief_file_name(group)
        path.write_text(worker_brief(group, rules_text), encoding="utf-8")
        written.append(path)
    return written


def _read_rules() -> str:
    """워커 공통 강화 규칙 본문. 스크립트 옆 템플릿 파일을 읽음"""
    return (pathlib.Path(__file__).resolve().parent / WORKER_RULES_FILE).read_text(encoding="utf-8")


def _ledger_path(root: pathlib.Path) -> pathlib.Path:
    """`check_runner`와 같은 장부 경로. Git 저장소가 아니면 오류"""
    last_path = resolve_log_path(str(root))
    if last_path is None:
        raise SystemExit("Git 저장소가 아니라 간헐 실패 장부 경로를 찾을 수 없습니다")
    return last_path.parent / LEDGER_FILE_NAME


def _cmd_list(root: pathlib.Path) -> int:
    print(format_list(collect_backlog(read_events(_ledger_path(root)))), flush=True)
    return 0


def _cmd_brief(root: pathlib.Path, out: str) -> int:
    groups = collect_backlog(read_events(_ledger_path(root)))
    if not groups:
        print("간헐 실패 장부: 열린 확정 없음, 브리프를 만들지 않았습니다", flush=True)
        return 0
    written = write_briefs(groups, pathlib.Path(out), _read_rules())
    print(f"브리프 {len(written)}개 생성: {out}", flush=True)
    for path in written:
        print(f"  {path}", flush=True)
    return 0


def _cmd_resolve(root: pathlib.Path, tests: Sequence[str], note: str) -> int:
    closed = resolve_tests(_ledger_path(root), tests, note, datetime.now())
    print(f"정리 처리 {len(closed)}개 (요청 {len(tests)}개): {', '.join(closed) if closed else '없음'}", flush=True)
    return 0


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="간헐 실패 장부 정리 도구")
    parser.add_argument("--root", default=str(REPO_ROOT), help="저장소 루트 경로")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="열린 확정 백로그를 그룹별로 보여 줌")
    brief = sub.add_parser("brief", help="그룹마다 워커 브리프 파일을 씀")
    brief.add_argument("--out", required=True, help="브리프를 쓸 디렉터리")
    resolve = sub.add_parser("resolve", help="정리한 테스트를 닫음")
    resolve.add_argument("tests", nargs="+", help="닫을 테스트 id")
    resolve.add_argument("--note", required=True, help="커밋 해시 같은 근거 설명")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """하위 명령(list, brief, resolve)을 실행하고 종료 코드를 반환"""
    args = _parse_args(argv)
    root = pathlib.Path(args.root)
    if args.command == "list":
        return _cmd_list(root)
    if args.command == "brief":
        return _cmd_brief(root, args.out)
    return _cmd_resolve(root, args.tests, args.note)


if __name__ == "__main__":
    sys.exit(main())

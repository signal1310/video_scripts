"""간헐 실패 장부: 검사 실패를 테스트 이름별로 쌓고, 같은 트리에서 재실행해 통과한 것을 간헐 실패로 확정

- 장부는 로그 디렉터리의 `flaky-ledger.jsonl`에 한 줄에 사건 하나로 덧붙임(커밋하지 않음)
- `fail` 사건: 검사에서 실패한 테스트와 그때의 작업 트리 해시. 트리를 모르는 옛 실패 로그는 트리 없이 가져옴
- `confirmed` 사건: 같은 트리 해시로 다시 실행해 통과한 실패 테스트. 코드가 같은데 결과가 달랐으므로 간헐 실패. 같은 실행 안 재실행(`auto-retry`)과 다음 실행 통과 모두 이 사건으로 기록
- `resolved` 사건: 간헐 실패를 정리 루틴으로 고친 기록. 테스트가 확정된 뒤로만 유효하고, 그 뒤에 다시 실패나 확정이 오면 자동으로 다시 열림
- 열림 판정: 확정 사건이 있고 마지막 `fail`/`confirmed`보다 늦은 `resolved`가 없으면 열린 확정
- 가져오기는 사건 키(시각, 테스트)로 중복을 막아 여러 번 불러도 같은 결과
"""

from __future__ import annotations

import json
import pathlib
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

LEDGER_FILE_NAME: str = "flaky-ledger.jsonl"
KIND_FAIL: str = "fail"
KIND_CONFIRMED: str = "confirmed"
KIND_RESOLVED: str = "resolved"
# - 확정 사건의 계기. 검사 통과(`check-pass`)와 같은 실행 안 재실행(`auto-retry`)을 구분
SOURCE_AUTO_RETRY: str = "auto-retry"
# - 실패 줄 `FAIL: test_x (pkg.mod.Class) (subtest 설명)`에서 테스트 이름과 클래스 경로만 뽑음
FAIL_ID_RE: re.Pattern[str] = re.compile(r"^(?:FAIL|ERROR): (\S+) \(([\w.]+)\)", re.MULTILINE)
TIME_LABEL_FORMAT: str = "%Y-%m-%d %H:%M:%S"
REPORT_TOP_COUNT: int = 15


@dataclass(frozen=True)
class LedgerRow:
    """테스트 하나의 장부 집계

    - `resolved`: 열린 확정이 정리 사건으로 닫혔는지
    - `source`: 마지막 확정 사건의 계기(`auto-retry` 또는 수동 확정이라 빈 문자열)
    """

    test: str
    fails: int
    confirmed: int
    last_seen: str
    resolved: bool = False
    source: str = ""

    @property
    def open(self) -> bool:
        """열린 확정: 확정이 있고 아직 정리되지 않음"""
        return self.confirmed > 0 and not self.resolved


def failed_test_ids(text: str) -> list[str]:
    """출력에서 실패한 테스트의 `모듈.클래스.메서드` 이름. 중복은 한 번만, 등장 순서 유지"""
    seen: dict[str, None] = {}
    for match in FAIL_ID_RE.finditer(text):
        seen[f"{match.group(2)}.{match.group(1)}"] = None
    return list(seen)


def read_events(path: pathlib.Path) -> list[dict[str, str | None]]:
    """장부의 모든 사건. 파일이 없거나 깨진 줄은 건너뜀"""
    if not path.is_file():
        return []
    events: list[dict[str, str | None]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def append_events(path: pathlib.Path, events: Iterable[Mapping[str, str | None]]) -> None:
    """사건을 장부 끝에 덧붙임. 사건이 없으면 파일을 만들지 않음"""
    lines = [json.dumps(event, ensure_ascii=False) for event in events]
    if not lines:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def import_failure_logs(
    ledger_path: pathlib.Path,
    logs: Sequence[tuple[datetime, pathlib.Path]],
    trees: Mapping[pathlib.Path, str],
    excluded_tests: Collection[str] = (),
) -> int:
    """실패 로그의 실패 테스트를 장부에 가져옴. 새로 더한 사건 수를 반환

    - 사건 키는 (실패 로그 시각, 테스트)라 같은 로그를 다시 가져와도 늘지 않음
    - `trees`에 없는 로그는 트리를 모르는 채로 기록(재실행 확정은 트리를 아는 사건만 대상)
    - `excluded_tests`의 테스트는 취소된 실행이 남긴 줄이라 측정을 마치지 못했으므로 실패로 세지 않음
    """
    known = {
        (event.get("time"), event.get("test"))
        for event in read_events(ledger_path)
        if event.get("kind") == KIND_FAIL
    }
    added: list[dict[str, str | None]] = []
    for when, path in logs:
        stamp = when.strftime(TIME_LABEL_FORMAT)
        text = path.read_text(encoding="utf-8", errors="replace")
        for test in failed_test_ids(text):
            if test in excluded_tests or (stamp, test) in known:
                continue
            added.append({"kind": KIND_FAIL, "time": stamp, "test": test, "tree": trees.get(path)})
    append_events(ledger_path, added)
    return len(added)


def confirm_passed_tree(ledger_path: pathlib.Path, tree: str, now: datetime) -> list[str]:
    """이 트리에서 이전에 실패했던 테스트를 간헐 실패로 확정하고 새로 확정한 테스트 이름을 반환

    - 호출은 같은 트리의 전체 검사가 통과한 직후에만 함
    - 같은 (트리, 테스트)는 한 번만 확정
    """
    events = read_events(ledger_path)
    confirmed = {
        event.get("test") for event in events if event.get("kind") == KIND_CONFIRMED and event.get("tree") == tree
    }
    tests = [
        test
        for test in dict.fromkeys(
            event.get("test") for event in events if event.get("kind") == KIND_FAIL and event.get("tree") == tree
        )
        if test is not None and test not in confirmed
    ]
    stamp = now.strftime(TIME_LABEL_FORMAT)
    append_events(
        ledger_path,
        [{"kind": KIND_CONFIRMED, "time": stamp, "test": test, "tree": tree} for test in tests],
    )
    return tests


def confirm_retried_tests(
    ledger_path: pathlib.Path,
    tree: str,
    tests: Sequence[str],
    now: datetime,
    source: str = SOURCE_AUTO_RETRY,
) -> list[str]:
    """같은 실행 안에서 재실행해 통과한 테스트를 간헐 실패로 확정하고 새로 확정한 테스트 이름을 반환

    - 검사가 끝나기 전에 바로 기록해, 다음 전체 통과를 기다리지 않아도 장부에 남음
    - 같은 (트리, 테스트)는 한 번만 확정. 사건 모양은 `confirm_passed_tree`와 같고 계기를 `source`에 담음
    """
    events = read_events(ledger_path)
    confirmed = {
        event.get("test") for event in events if event.get("kind") == KIND_CONFIRMED and event.get("tree") == tree
    }
    stamp = now.strftime(TIME_LABEL_FORMAT)
    fresh = [test for test in dict.fromkeys(tests) if test not in confirmed]
    append_events(
        ledger_path,
        [{"kind": KIND_CONFIRMED, "time": stamp, "test": test, "tree": tree, "source": source} for test in fresh],
    )
    return fresh


def summarize(events: Sequence[Mapping[str, str | None]]) -> list[LedgerRow]:
    """테스트별 실패 횟수, 확정 횟수, 마지막 실패 시각, 정리 여부. 확정 많은 순, 실패 많은 순, 이름 순

    - 정리 여부는 그 테스트의 마지막 사건이 `resolved`이고 확정이 있을 때만 참(뒤에 실패나 확정이 오면 다시 열림)
    """
    fails: dict[str, int] = {}
    confirmed: dict[str, int] = {}
    last_seen: dict[str, str] = {}
    source: dict[str, str] = {}
    resolved: dict[str, bool] = {}
    for event in events:
        test = event.get("test")
        if test is None:
            continue
        kind = event.get("kind")
        if kind == KIND_FAIL:
            fails[test] = fails.get(test, 0) + 1
            last_seen[test] = max(last_seen.get(test, ""), event.get("time") or "")
            resolved[test] = False
        elif kind == KIND_CONFIRMED:
            confirmed[test] = confirmed.get(test, 0) + 1
            source[test] = event.get("source") or ""
            resolved[test] = False
        elif kind == KIND_RESOLVED:
            resolved[test] = True
    rows = [
        LedgerRow(
            test,
            fails.get(test, 0),
            confirmed.get(test, 0),
            last_seen.get(test, ""),
            resolved.get(test, False) and confirmed.get(test, 0) > 0,
            source.get(test, ""),
        )
        for test in fails
    ]
    return sorted(rows, key=lambda row: (-row.confirmed, -row.fails, row.test))


def resolve_tests(ledger_path: pathlib.Path, tests: Sequence[str], note: str, now: datetime) -> list[str]:
    """정리한 테스트를 닫는 `resolved` 사건을 덧붙이고 실제로 닫은 테스트 이름을 반환

    - 열린 확정이 아니면(이미 정리됐거나 확정이 없음) 사건을 남기지 않음
    - `note`에 커밋 해시처럼 근거가 되는 짧은 설명을 담음
    """
    events = read_events(ledger_path)
    open_tests = {row.test for row in summarize(events) if row.open}
    stamp = now.strftime(TIME_LABEL_FORMAT)
    targets = [test for test in dict.fromkeys(tests) if test in open_tests]
    append_events(
        ledger_path,
        [{"kind": KIND_RESOLVED, "time": stamp, "test": test, "note": note} for test in targets],
    )
    return targets


def format_report(rows: Sequence[LedgerRow]) -> str:
    """장부 집계를 열린 확정, 미확정, 정리됨으로 나눠 보여 주는 텍스트

    - 열린 확정을 먼저, 그다음 미확정을 보이고, 정리된 수는 숫자로만 알림
    """
    if not rows:
        return "간헐 실패 장부: 기록 없음"
    open_confirmed = [row for row in rows if row.open]
    resolved = [row for row in rows if row.confirmed > 0 and not row.open]
    unconfirmed = [row for row in rows if row.confirmed == 0]
    lines = [
        f"간헐 실패 장부: 실패한 테스트 {len(rows)}개, 간헐 실패 확정 {len(open_confirmed) + len(resolved)}개"
        f" (열림 {len(open_confirmed)}개, 정리됨 {len(resolved)}개)"
    ]
    lines.append("열린 확정(정리 대상):")
    lines.extend(_row_lines(open_confirmed))
    lines.append("미확정(재실행 기록 없음, 정상 실패일 수 있음):")
    lines.extend(_row_lines(unconfirmed[:REPORT_TOP_COUNT]))
    if len(unconfirmed) > REPORT_TOP_COUNT:
        lines.append(f"  ... 외 {len(unconfirmed) - REPORT_TOP_COUNT}개")
    return "\n".join(lines)


def _row_lines(rows: Sequence[LedgerRow]) -> list[str]:
    """집계 행을 한 줄씩 표시. 없으면 없음 표시"""
    if not rows:
        return ["  없음"]
    return [
        f"  실패 {row.fails}회, 확정 {row.confirmed}회, 마지막 {row.last_seen}  {row.test}" for row in rows
    ]

"""직전 검사 실행 로그에서 실패한 정적 단계와 테스트 대상을 골라 재확인 계획을 만드는 모듈

- `scripts/check_runner.py`가 `--rerun-failed`로 부름. 이 모듈은 로그 텍스트 파싱과 대상 선택만 맡고 프로세스는 띄우지 않음
- 로그 형식은 `scripts/check_shards.render_log`가 남기는 구역(`== 라벨`, `exit:`, `flags:`, `modules:`, `--- output ---`) 기준
- 실패한 정적 단계(Ruff, BasedPyright, 위생)는 같은 단계 명령을 다시 실행하도록 이름만 넘김
- 실패한 테스트는 샤드 출력에서 실패 테스트 id를 모두 뽑았으면 id로, 뽑지 못했으면(픽스처/임포트 실패, 강제 종료)
  샤드가 담고 있던 모듈 이름으로 다시 실행하도록 `scripts/check_shards.retry_targets`를 그대로 씀
- 로그가 없거나 해석할 수 없거나 끝 표식이 없으면(쓰기 중단) 대상을 추측하지 않고 `RerunError`로 알림
- 실패 구역 가운데 재확인 모드가 실행할 수 없는 것(커버리지 검사, 자동 수정 등)은 대상에서 빼지 않고 `unresolved`로 남겨 실패로 끝냄
"""

from __future__ import annotations

import pathlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from scripts.check_shards import (
    LOG_END_MARKER,
    RETRY_LABEL,
    CommandResult,
    CommandSpec,
    retry_targets,
    retryable_test_ids,
)

SECTION_PREFIX: str = "== "
OUTPUT_MARKER: str = "--- output ---"
EXIT_PREFIX: str = "exit: "
FLAGS_PREFIX: str = "flags: "
MODULES_PREFIX: str = "modules: "
MODULES_SEPARATOR: str = ", "
# - 재확인 모드가 같은 명령으로 다시 실행할 수 있는 정적 단계 라벨. 실행기는 이 라벨로 명령 스펙을 만듦
STATIC_STEP_LABELS: tuple[str, str, str] = (
    "[1/5] Running Ruff static linter...",
    "[2/5] Running BasedPyright strict type checker...",
    "[3/5] Running repository hygiene and local-leak check...",
)
# - 테스트 샤드 라벨은 `shard 1/10` 형식
SHARD_LABEL_PREFIX: str = "shard "
FLAG_RE: re.Pattern[str] = re.compile(r"(timed_out|cancelled)=(\w+)")
LOG_MISSING_NOTICE: str = "직전 실행 로그가 없어 실패 항목을 알 수 없음(check.ps1을 한 번 실행한 뒤 재확인할 것)"
LOG_UNREADABLE_NOTICE: str = "직전 실행 로그를 해석할 수 없음"
LOG_TRUNCATED_NOTICE: str = "직전 실행 로그가 끝까지 쓰이지 않아 실패 항목을 알 수 없음(check.ps1을 다시 실행할 것)"
NO_FAILURES_NOTICE: str = "직전 실행에서 실패한 항목이 없어 다시 확인할 대상이 없음"
UNRESOLVED_HINT: str = "  대상을 정하지 못한 항목은 실패 로그의 출력을 확인하고 전체 scripts/check.ps1을 다시 실행할 것"
# - 재확인 모드가 실패 블록 끝에 남기는 로그 안내. 이 모드는 실패 로그를 따로 남기지 않음
RERUN_LOG_NOTE: str = "재확인 모드라 실패 로그를 남기지 않음"


class RerunError(Exception):
    """직전 실행 로그를 읽거나 해석할 수 없어 재확인 대상을 정하지 못한 상태"""


@dataclass(frozen=True)
class LogSection:
    """실행 로그의 구역 하나. 라벨, 종료 코드, 플래그, 샤드가 담았던 모듈과 출력 본문"""

    label: str
    returncode: int
    timed_out: bool
    cancelled: bool
    modules: tuple[str, ...]
    output: str


@dataclass(frozen=True)
class RerunPlan:
    """다시 확인할 대상. 실패한 정적 단계 라벨, 실패 테스트 id, id를 못 뽑은 샤드의 모듈, 대상을 못 정한 구역 라벨"""

    step_labels: tuple[str, ...] = ()
    test_ids: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()
    unresolved: tuple[str, ...] = ()

    @property
    def targets(self) -> tuple[str, ...]:
        """`unittest`에 넘길 재확인 대상. 실패 테스트 id 뒤에 모듈 목록을 이음"""
        return (*self.test_ids, *self.modules)

    @property
    def empty(self) -> bool:
        """다시 실행할 대상이 하나도 없는지 여부"""
        return not (self.step_labels or self.targets or self.unresolved)


def _flag(flags: str, name: str) -> bool:
    """플래그 줄에서 이름 하나의 값을 읽음. 없는 이름은 False"""
    for match in FLAG_RE.finditer(flags):
        if match.group(1) == name:
            return match.group(2) == "True"
    return False


def _section(lines: list[str]) -> LogSection:
    """구역 헤더와 본문 줄로 구역 하나를 만듦. 형식을 벗어난 종료 코드는 0으로 둠"""
    label = lines[0][len(SECTION_PREFIX) :].strip()
    returncode = 0
    flags = ""
    modules: tuple[str, ...] = ()
    body: list[str] = []
    in_output = False
    for line in lines[1:]:
        if in_output:
            body.append(line)
        elif line == OUTPUT_MARKER:
            in_output = True
        elif line.startswith(EXIT_PREFIX):
            first = line[len(EXIT_PREFIX) :].split(" ", 2)[0]
            returncode = int(first) if first.isdigit() else 0
        elif line.startswith(FLAGS_PREFIX):
            flags = line[len(FLAGS_PREFIX) :]
        elif line.startswith(MODULES_PREFIX):
            names = line[len(MODULES_PREFIX) :].split(MODULES_SEPARATOR)
            modules = tuple(name.strip() for name in names if name.strip())
    return LogSection(
        label=label,
        returncode=returncode,
        timed_out=_flag(flags, "timed_out"),
        cancelled=_flag(flags, "cancelled"),
        modules=modules,
        output="\n".join(body).rstrip("\n"),
    )


def parse_log(text: str) -> list[LogSection]:
    """전체 로그 텍스트를 구역 목록으로 나눔. 구역 헤더 앞의 머리말과 끝 표식은 버림"""
    sections: list[LogSection] = []
    current: list[str] = []
    for line in text.splitlines():
        if line == LOG_END_MARKER:
            continue
        if line.startswith(SECTION_PREFIX):
            if current:
                sections.append(_section(current))
            current = [line]
        elif current:
            current.append(line)
    if current:
        sections.append(_section(current))
    return sections


def failed_sections(sections: Sequence[LogSection]) -> list[LogSection]:
    """실패한 구역. 취소된 구역은 `--fail-fast` 중단이므로 실패로 세지 않음"""
    return [section for section in sections if not section.cancelled and (section.timed_out or section.returncode != 0)]


def is_static_step(label: str) -> bool:
    """재확인 모드가 같은 명령으로 다시 실행할 수 있는 정적 검사 단계 라벨인지"""
    return label in STATIC_STEP_LABELS


def is_test_section(label: str) -> bool:
    """테스트 실행 구역 라벨인지. 샤드와 간헐 실패 재실행 구역이 해당"""
    return label.startswith(SHARD_LABEL_PREFIX) or label == RETRY_LABEL


def section_result(section: LogSection) -> CommandResult:
    """구역을 실행 결과로 되살려 재실행 대상 판정 함수에 넘길 수 있게 만듦. 실행 시간은 로그에 없어 0"""
    spec = CommandSpec(label=section.label, command=[], timeout_sec=None, modules=section.modules)
    return CommandResult(
        spec=spec,
        returncode=section.returncode,
        output=section.output,
        elapsed_sec=0.0,
        timed_out=section.timed_out,
        cancelled=section.cancelled,
    )


def has_target(section: LogSection) -> bool:
    """실패한 테스트 구역에서 재실행 대상을 정할 수 있는지. 모듈 목록이 있거나 실패 테스트 id를 모두 뽑았으면 참"""
    return bool(section.modules) or retryable_test_ids(section_result(section)) is not None


def plan_rerun(sections: Sequence[LogSection]) -> RerunPlan:
    """실패 구역에서 정적 단계 라벨과 테스트 재실행 대상을 고름

    - 테스트 id를 다 뽑은 샤드는 id로, 못 뽑은 샤드는 모듈로 다시 실행
    - 재확인 모드가 실행할 수 없는 실패 구역(커버리지 검사, 자동 수정 등)과 모듈도 없는 샤드는
      대상을 추측하지 않고 `unresolved`에 남김
    - 간헐 실패 재실행 구역은 실패한 샤드의 대상을 다시 돌린 결과라, 샤드 구역이 대상을 정했으면 같은 대상이
      픽스처 실패 등으로 id를 못 뽑아도 대상 미정으로 세지 않음
    """
    failed = failed_sections(sections)
    step_labels = tuple(section.label for section in failed if is_static_step(section.label))
    retryable = [section for section in failed if is_test_section(section.label) and has_target(section)]
    test_ids, modules = retry_targets([section_result(section) for section in retryable])
    shard_resolved = any(section.label.startswith(SHARD_LABEL_PREFIX) for section in retryable)
    unresolved = tuple(
        section.label
        for section in failed
        if not is_static_step(section.label)
        and (not is_test_section(section.label) or not has_target(section))
        and not (section.label == RETRY_LABEL and shard_resolved)
    )
    return RerunPlan(
        step_labels=step_labels,
        test_ids=tuple(test_ids),
        modules=tuple(modules),
        unresolved=unresolved,
    )


def log_complete(text: str) -> bool:
    """로그가 끝까지 쓰였는지. 마지막 줄이 실행기가 남기는 로그 끝 표식이어야 참"""
    lines = [line for line in text.splitlines() if line.strip()]
    return bool(lines) and lines[-1].strip() == LOG_END_MARKER


def load_plan(path: pathlib.Path | None) -> RerunPlan:
    """직전 실행 로그를 읽어 재확인 계획을 만듦. 경로가 없거나 읽거나 해석할 수 없거나 잘렸으면 `RerunError`"""
    if path is None:
        raise RerunError(LOG_MISSING_NOTICE)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise RerunError(f"{LOG_MISSING_NOTICE} ({path}: {error.strerror})") from error
    if not log_complete(text):
        raise RerunError(f"{LOG_TRUNCATED_NOTICE} ({path})")
    sections = parse_log(text)
    if not sections:
        raise RerunError(f"{LOG_UNREADABLE_NOTICE} ({path})")
    return plan_rerun(sections)


def format_plan(plan: RerunPlan) -> str:
    """재확인 대상 안내. 대상이 없으면 다시 확인할 것이 없다는 줄 하나"""
    if plan.empty:
        return NO_FAILURES_NOTICE
    lines = ["실패 항목만 다시 확인(검증 기록을 남기지 않음):"]
    lines.extend(f"  정적 단계: {label}" for label in plan.step_labels)
    lines.extend(f"  실패 테스트: {test}" for test in plan.test_ids)
    lines.extend(f"  모듈 재실행: {module}" for module in plan.modules)
    lines.extend(f"  대상을 정하지 못함: {label}" for label in plan.unresolved)
    if plan.unresolved:
        lines.append(UNRESOLVED_HINT)
    return "\n".join(lines)

"""검사 실행기: Ruff 안전 자동 수정 뒤 정적 검사, 위생 검사와 병렬 단위 테스트를 실행하고 실패 원인과 전체 로그를 남김

- `scripts/check.ps1`에서 호출. 인자는 저장소 루트와 상세 출력 여부(`--verbose`)
- 로그는 Git 공용 디렉터리(`git rev-parse --git-common-dir`) 아래에 둬서 작업 트리가 달라도 같은 위치를 봄
- 실패한 샤드의 테스트는 한 번만 재실행. 재실행에 모두 통과하면 간헐 실패로 보고 통과 처리하며 장부에 확정 기록(`--no-retry`는 재실행하지 않음)
  - 샤드 요약의 실패 수와 파싱한 테스트 id 수가 다르거나, 픽스처/임포트 실패 줄이 섞이거나, 샤드가 죽었으면 빠진 실패가 생기므로 그 샤드는 모듈 전체로 재실행하고 장부에 확정하지 않음
- 실패한 테스트는 간헐 실패 장부(`flaky_ledger.py`)에 쌓고, 같은 트리가 다음 실행에서 통과하면 간헐 실패로 확정해 알림. `--flaky-report`는 장부 집계를 출력
- 실행 끝에 열린 확정 백로그가 임계값 이상이면 정리 루틴 안내 한 줄을 덧붙임(종료 코드에는 영향 없음)
- 전체 검사가 스킵 없이 통과하면 작업 트리 지문과 환경 지문을 검증 기록으로 남기고, 같은 지문이면 전체 검사를 생략
"""

from __future__ import annotations

import argparse
import contextlib
import glob
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import sysconfig
import tempfile
import time
from collections.abc import Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime

REPO_ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.flaky_ledger import (  # noqa: E402
    FAIL_ID_RE,
    LEDGER_FILE_NAME,
    confirm_passed_tree,
    confirm_retried_tests,
    format_report,
    import_failure_logs,
    read_events,
    summarize,
)

SHARD_TIMEOUT_SEC: int = 300
# - 바깥 예비 제한 시간은 샤드 안쪽 faulthandler보다 길어야 스택이 먼저 남음
SHARD_KILL_MARGIN_SEC: int = 30
# - 실패한 샤드의 재실행 전체에 주는 제한 시간. 테스트가 다시 느려져도 검사가 끝나게 함
RETRY_TIMEOUT_SEC: int = 300
# - 통과, 실패와 무관하게 실행 끝에 열린 확정 백로그가 이 수 이상이면 정리 루틴을 한 줄로 알림(진행을 막지 않음)
OPEN_BACKLOG_REMINDER_THRESHOLD: int = 5
FAILURE_TAIL_LINES: int = 60
# - 실제 FFmpeg를 쓰는 테스트는 이 변수가 켜져야 돌고 아니면 스킵되어 검증 기록이 남지 않으므로, 검사에서는 기본으로 켬(사용자가 직접 정한 값이 우선)
REAL_FFMPEG_ENV: str = "POLICY_REAL_FFMPEG_TESTS"
LOG_DIR_NAME: str = "video-scripts-check"
LOG_FILE_NAME: str = "last.log"
# - 샤드 수는 논리 코어 수를 이 값으로 나눈 몫(최소 1). 물리 코어 기준은 측정에서 뚜렷이 빠르지 않아 쓰지 않음
SHARD_CORE_DIVISOR: int = 2
PYRIGHT_THREADS: int = 4  # 단일 스레드 약 37초 -> 4개 약 20초, 6개부터는 이득이 없음(커밋 훅과 같은 값)
# - 모듈별 시간은 다음 실행의 배분에 쓰도록 로그 디렉터리에 남김. 기록이 없으면 파일 크기로 배분
TIMINGS_FILE_NAME: str = "timings.json"
TIMINGS_RE: re.Pattern[str] = re.compile(r"TIMINGS_BEGIN (.*?) TIMINGS_END", re.DOTALL)
# - 통과한 상태의 검증 기록은 로그와 같은 공용 디렉터리 아래 전용 폴더에 두고 최근 것만 보관
VERIFIED_DIR_NAME: str = "verified"
VERIFIED_FILE_PREFIX: str = "verified-"
VERIFIED_TIME_FORMAT: str = "%Y%m%d-%H%M%S-%f"
VERIFIED_FILE_RE: re.Pattern[str] = re.compile(re.escape(VERIFIED_FILE_PREFIX) + r"\d{8}-\d{6}-\d{6}\.json")
VERIFIED_KEEP_COUNT: int = 5
VERIFIED_TIME_LABEL_FORMAT: str = "%Y-%m-%d %H:%M:%S"
SHORT_HASH_LEN: int = 10
# - 실패 로그는 시각 순으로 정렬되는 이름을 써서 최근 것만 남길 때 이름 순서로 고를 수 있게 함
LOG_KEEP_COUNT: int = 10
FAILURE_LOG_PREFIX: str = "failure-"
FAILURE_LOG_TIME_FORMAT: str = "%Y%m%d-%H%M%S-%f"
FAILURE_LOG_RE: re.Pattern[str] = re.compile(re.escape(FAILURE_LOG_PREFIX) + r"\d{8}-\d{6}-\d{6}\.log")
UNSIGNED_MASK: int = 0xFFFFFFFF
# - 안전 수정은 기본 설정으로 실행하며 종료 코드 1은 고치지 못한 위반이 남은 상태(검사 단계가 보고)
RUFF_FIX_LABEL: str = "Ruff 자동 수정"
RUFF_VIOLATIONS_EXIT_CODE: int = 1
TEST_SUMMARY_RE: re.Pattern[str] = re.compile(r"^Ran (\d+) tests?", re.MULTILINE)
FAULT_TIMEOUT_RE: re.Pattern[str] = re.compile(r"^Timeout \(\d+:\d{2}:\d{2}\)!", re.MULTILINE)
FAIL_LINE_RE: re.Pattern[str] = re.compile(r"^(?:FAIL|ERROR): .+$", re.MULTILINE)
# - 모듈별 실행이 끝날 때 남는 unittest 요약 줄. 샤드는 모듈을 하나씩 돌리므로 여러 줄일 수 있음
FAILED_SUMMARY_RE: re.Pattern[str] = re.compile(r"^FAILED \([^)\n]*\)\s*$", re.MULTILINE)
SUMMARY_COUNT_RE: re.Pattern[str] = re.compile(r"(?:failures|errors)=(\d+)")
# - 개별 재실행 대상이 될 수 없는 머리 줄. 픽스처 실패나 임포트 실패는 모듈 전체로만 재현됨
FIXTURE_LABELS: frozenset[str] = frozenset({"setUpClass", "tearDownClass", "setUpModule", "tearDownModule"})
LOADER_FAILED_CLASS: str = "unittest.loader._FailedTest"
EXIT_LABELS: dict[int, str] = {
    0x1: "테스트 실패 또는 처리되지 않은 예외",
    0xFFFFFFFF: "바깥에서 강제 종료되었을 수 있음(Stop-Process 등)",
    0xC0000005: "메모리 접근 위반",
    0xC0000409: "중단 호출(STATUS_STACK_BUFFER_OVERRUN)",
}
# - 제한 시간 스택은 샤드 프로세스 안에서 남아야 하므로 래퍼가 faulthandler 타이머를 건 뒤 모듈을 하나씩 실행
# - 모듈별 시간은 표준 출력의 구분 마커 사이 JSON으로 전달. 테스트 샌드박스가 샤드 안의 파일 쓰기를 막음
# - 상세 출력(-v)은 버퍼를 끄고 통과한 테스트의 출력도 남겨, 강제 종료 때 traceback을 잃지 않게 함
# - 환경 변수로 커버리지 데이터 경로를 받으면 src 줄 실행을 기록(함수 실행 검사용, 분기는 보지 않아 부담이 작음)
# - 데이터 경로는 시스템 임시 폴더 아래여야 테스트 샌드박스가 저장을 허용함
COVERAGE_ENV: str = "VIDEO_SCRIPTS_COVERAGE_FILE"
COVERAGE_DIR_NAME: str = "coverage"
COVERAGE_DATA_NAME: str = ".coverage"
# - 재실행은 실패한 테스트만 다시 돌리므로 커버리지도 샤드와 같은 병렬 디렉터리에 별도 파일로 남겨 합치기 대상에 넣음
RETRY_LABEL: str = "간헐 실패 재실행"
RETRY_WARNING_HEADER: str = "간헐 실패 통과(같은 트리에서 재실행 1회에 통과, 장부에 기록함):"
# - id를 뽑지 못해 모듈 전체로 재실행한 경우는 테스트 id가 없어 장부에 확정할 수 없음. 기록하지 않았다는 점을 헤더에 밝힘
RETRY_WARNING_HEADER_MODULES: str = "간헐 실패 통과(같은 트리에서 모듈 전체 재실행 1회에 통과, 장부에 기록하지 않음):"
RETRY_FAILED_NOTE: str = "재실행 1회를 시도했지만 아래 테스트가 계속 실패함"
SHARD_WRAPPER: str = (
    "import faulthandler, json, os, sys, time, unittest\n"
    "faulthandler.dump_traceback_later(float(sys.argv[1]), exit=True)\n"
    "unit_flag, *modules = sys.argv[2:]\n"
    "verbose = unit_flag == '-v'\n"
    f"coverage_file = os.environ.get('{COVERAGE_ENV}')\n"
    "cov = None\n"
    "if coverage_file:\n"
    "    import coverage\n"
    "    cov = coverage.Coverage(data_file=coverage_file, data_suffix=True, source=['src'], branch=False, config_file=False)\n"
    "    cov.start()\n"
    "timings = {}\n"
    "ok = True\n"
    "for name in modules:\n"
    "    started = time.monotonic()\n"
    "    suite = unittest.defaultTestLoader.loadTestsFromName(name)\n"
    "    result = unittest.TextTestRunner(verbosity=2 if verbose else 1, buffer=not verbose).run(suite)\n"
    "    timings[name] = time.monotonic() - started\n"
    "    ok = ok and result.wasSuccessful()\n"
    "if cov is not None:\n"
    "    cov.stop()\n"
    "    cov.save()\n"
    "sys.stdout.write('\\nTIMINGS_BEGIN ' + json.dumps(timings) + ' TIMINGS_END\\n')\n"
    "sys.stdout.flush()\n"
    "sys.exit(0 if ok else 1)\n"
)


@dataclass(frozen=True)
class CommandSpec:
    """실행할 명령, 표시 이름, 제한 시간(없으면 무제한), 샤드가 담은 모듈 목록"""

    label: str
    command: list[str]
    timeout_sec: float | None = None
    modules: tuple[str, ...] = ()


@dataclass(frozen=True)
class CommandResult:
    """명령 실행 결과. 바깥 제한 시간으로 끝났는지와 faulthandler 제한 시간 출력 여부를 구분"""

    spec: CommandSpec
    returncode: int
    output: str
    elapsed_sec: float
    timed_out: bool

    @property
    def fault_timeout(self) -> bool:
        """faulthandler 제한 시간 출력이 있는지 여부"""
        return FAULT_TIMEOUT_RE.search(self.output) is not None

    @property
    def failed(self) -> bool:
        """바깥 제한 시간 또는 0이 아닌 종료 코드인지 여부"""
        return self.timed_out or self.returncode != 0


def format_exit_code(code: int) -> str:
    """종료 코드를 부호 없는 10진수와 16진수로 표시"""
    value = code & UNSIGNED_MASK
    return f"{value} (0x{value:08X})"


def describe_failure(result: CommandResult) -> str:
    """실패 원인 한 줄. faulthandler 제한 시간 출력을 먼저 보고, 바깥 제한 시간을 따로 표시"""
    if result.fault_timeout:
        return f"제한 시간 초과(샤드 안에서 스택을 남기고 종료, 제한 {SHARD_TIMEOUT_SEC}초)"
    if result.timed_out:
        return "제한 시간 초과(바깥 예비 장치로 종료, 샤드 안쪽 스택 없음)"
    value = result.returncode & UNSIGNED_MASK
    label = EXIT_LABELS.get(value, "알 수 없는 종료 코드")
    return f"종료 코드 {format_exit_code(result.returncode)}, {label}"


def default_shard_count(cpu_count: int | None) -> int:
    """논리 코어 수를 나눈 샤드 수(최소 1). 코어 수를 알 수 없으면 1"""
    return max(1, (cpu_count or 1) // SHARD_CORE_DIVISOR)


def parse_timings(output: str) -> dict[str, float]:
    """샤드 출력의 구분 마커 사이 모듈별 시간. 마커가 없으면 빈 매핑"""
    match = TIMINGS_RE.search(output)
    if match is None:
        return {}
    raw: dict[str, float] = json.loads(match.group(1))
    return {name: float(seconds) for name, seconds in raw.items()}


def load_timings(path: pathlib.Path | None) -> dict[str, float]:
    """이전 실행의 모듈별 시간 기록. 없거나 읽을 수 없으면 빈 매핑"""
    if path is None:
        return {}
    try:
        raw: dict[str, float] = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {name: float(seconds) for name, seconds in raw.items()}


def module_name(root: str, path: str) -> str:
    """저장소 루트 기준 파일 경로를 점 경로 모듈 이름으로 바꿈(`tests/core/test_x.py`는 `tests.core.test_x`)"""
    relative = pathlib.PurePath(os.path.relpath(path, root)).with_suffix("")
    return ".".join(relative.parts)


def discover_test_modules(root: str) -> dict[str, str]:
    """`tests/` 아래 모든 깊이의 `test_*.py`를 점 경로 모듈 이름에서 파일 경로로 매핑. 도우미 모듈은 이름 규칙으로 제외됨"""
    found = glob.glob(os.path.join(root, "tests", "**", "test_*.py"), recursive=True)
    return {module_name(root, path): path for path in sorted(found)}


def estimate_weights(test_modules: Mapping[str, str], records: Mapping[str, float]) -> dict[str, float]:
    """모듈별 배분 가중치. 기록이 있으면 기록 시간, 없으면 기록된 초당 비율로 파일 크기에서 추정

    - 기록이 하나도 없으면 파일 크기 자체를 가중치로 씀(상대 순서만 쓰므로 단위는 무관)
    """
    sizes = {name: os.path.getsize(path) for name, path in test_modules.items()}
    known = [name for name in sizes if name in records]
    if not known:
        return {name: float(size) for name, size in sizes.items()}
    ratio = sum(records[name] for name in known) / max(1, sum(sizes[name] for name in known))
    return {name: records[name] if name in records else sizes[name] * ratio for name in sizes}


def plan_shards(
    test_modules: Mapping[str, str],
    shard_count: int,
    records: Mapping[str, float] | None = None,
) -> list[list[str]]:
    """가중치 내림차순 탐욕 배분으로 테스트 모듈을 샤드에 나눔. 같은 가중치는 이름순으로 정해 재현 순서를 고정"""
    weights = estimate_weights(test_modules, records or {})
    ordered = sorted(weights, key=lambda name: (-weights[name], name))
    shards: list[list[str]] = [[] for _ in range(shard_count)]
    loads: list[float] = [0.0] * shard_count
    for name in ordered:
        target = loads.index(min(loads))
        shards[target].append(name)
        loads[target] += weights[name]
    return [shard for shard in shards if shard]


def shard_command(
    python_exe: str,
    modules: Sequence[str],
    unit_flag: str,
    timeout_sec: int = SHARD_TIMEOUT_SEC,
) -> list[str]:
    """faulthandler 래퍼로 단위 테스트 샤드 하나를 실행하는 명령. 단위 플래그(-b, -v)를 래퍼에 그대로 넘김"""
    return [python_exe, "-X", "faulthandler", "-c", SHARD_WRAPPER, str(timeout_sec), unit_flag, *modules]


def run_command(spec: CommandSpec, cwd: str, env: dict[str, str]) -> CommandResult:
    """명령을 실행해 표준 출력과 오류를 합쳐 받고, 바깥 제한 시간을 넘기면 강제 종료"""
    output: str = ""
    timed_out = False
    started = time.monotonic()
    with subprocess.Popen(
        spec.command,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    ) as proc:
        try:
            output, _ = proc.communicate(timeout=spec.timeout_sec)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            output, _ = proc.communicate()
        returncode = proc.wait()
    return CommandResult(
        spec=spec,
        returncode=returncode,
        output=output,
        elapsed_sec=time.monotonic() - started,
        timed_out=timed_out,
    )


def format_failure(result: CommandResult, log_text: str) -> str:
    """실패한 단계 또는 샤드의 원인, 시간, 출력 끝부분, 실패한 테스트 이름, 로그 위치"""
    lines: list[str] = [
        f"FAILED: {result.spec.label}",
        f"  원인: {describe_failure(result)}",
        f"  소요 시간: {result.elapsed_sec:.1f}s, 출력: {len(result.output.encode('utf-8'))} bytes",
    ]
    if result.spec.modules:
        lines.append("  모듈: " + ", ".join(result.spec.modules))
    if not result.output.strip():
        lines.append("  출력 없음")
    else:
        for match in FAIL_LINE_RE.finditer(result.output):
            lines.append("  " + match.group(0))
        tail = result.output.rstrip("\n").splitlines()[-FAILURE_TAIL_LINES:]
        lines.append(f"  출력 마지막 {len(tail)}줄:")
        lines.extend("    " + line for line in tail)
    lines.append(f"  전체 로그: {log_text}")
    return "\n".join(lines)


def render_log(results: Sequence[CommandResult], total_sec: float) -> str:
    """모든 단계와 샤드의 명령, 종료 코드, 플래그, 시간, 전체 출력을 한 파일 텍스트로 만듦"""
    lines: list[str] = [f"total time: {total_sec:.2f}s", ""]
    for res in results:
        command = ["<shard wrapper>" if arg == SHARD_WRAPPER else arg for arg in res.spec.command]
        lines.append(f"== {res.spec.label}")
        lines.append("command: " + " ".join(command))
        lines.append(f"exit: {format_exit_code(res.returncode)}")
        lines.append(f"flags: timed_out={res.timed_out}, fault_timeout={res.fault_timeout}")
        lines.append(f"elapsed: {res.elapsed_sec:.2f}s, output bytes: {len(res.output.encode('utf-8'))}")
        if res.spec.modules:
            lines.append("modules: " + ", ".join(res.spec.modules))
        lines.append("--- output ---")
        lines.append(res.output.rstrip("\n"))
        lines.append("")
    return "\n".join(lines)


def write_log(path: pathlib.Path, text: str) -> None:
    """실행마다 이전 로그를 덮어씀"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def resolve_log_path(root: str) -> pathlib.Path | None:
    """Git 공용 디렉터리 아래 로그 경로. Git 저장소가 아니면 None"""
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except OSError:
        return None
    if completed.returncode != 0 or not completed.stdout.strip():
        return None
    return pathlib.Path(root, completed.stdout.strip()) / LOG_DIR_NAME / LOG_FILE_NAME


def failure_log_name(now: datetime) -> str:
    """실패 로그 파일 이름. 실행 시각을 마이크로초까지 붙여 같은 이름이 겹치지 않게 함"""
    return FAILURE_LOG_PREFIX + now.strftime(FAILURE_LOG_TIME_FORMAT) + ".log"


def failure_log_time(name: str) -> datetime:
    """실패 로그 파일 이름에 담긴 실행 시각"""
    stem = name.removeprefix(FAILURE_LOG_PREFIX).removesuffix(".log")
    return datetime.strptime(stem, FAILURE_LOG_TIME_FORMAT)


def list_failure_logs(log_dir: pathlib.Path) -> list[tuple[datetime, pathlib.Path]]:
    """로그 디렉터리의 실패 로그를 오래된 순으로. 디렉터리가 없으면 빈 목록"""
    if not log_dir.is_dir():
        return []
    names = sorted(entry.name for entry in log_dir.iterdir() if entry.is_file() and FAILURE_LOG_RE.fullmatch(entry.name))
    return [(failure_log_time(name), log_dir / name) for name in names]


def record_flaky_failures(last_path: pathlib.Path | None, tree: str | None, results: Sequence[CommandResult]) -> None:
    """남은 실패 로그를 장부로 가져옴. 이번 실행이 실패했으면 가장 최근 로그에 이 트리를 붙임

    - 이번 실행의 실패 로그는 가져오기 전에 prune이 지우지 않도록 `save_run_logs` 뒤에 호출
    """
    if last_path is None:
        return
    logs = list_failure_logs(last_path.parent)
    trees: dict[pathlib.Path, str] = {}
    if tree is not None and logs and any(res.failed for res in results):
        trees[logs[-1][1]] = tree
    import_failure_logs(last_path.parent / LEDGER_FILE_NAME, logs, trees)


def confirm_flaky_tests(last_path: pathlib.Path | None, tree: str | None, now: datetime) -> str:
    """통과한 트리에서 전에 실패했던 테스트를 간헐 실패로 확정하고 알림 문구를 반환. 없으면 빈 문자열"""
    if last_path is None or tree is None:
        return ""
    tests = confirm_passed_tree(last_path.parent / LEDGER_FILE_NAME, tree, now)
    if not tests:
        return ""
    return "간헐 실패 확정(같은 트리에서 실패 뒤 통과):\n" + "\n".join(f"  {test}" for test in tests) + "\n"


def open_backlog_count(last_path: pathlib.Path | None) -> int:
    """장부의 열린 확정 테스트 수. 로그 경로가 없으면 0"""
    if last_path is None:
        return 0
    ledger = last_path.parent / LEDGER_FILE_NAME
    if not ledger.is_file():
        return 0
    return sum(1 for row in summarize(read_events(ledger)) if row.open)


def flaky_backlog_reminder(last_path: pathlib.Path | None) -> str:
    """실행 끝에 붙일 정리 안내 한 줄. 열린 확정이 임계값 이상일 때만 반환하고 아니면 빈 문자열"""
    count = open_backlog_count(last_path)
    if count < OPEN_BACKLOG_REMINDER_THRESHOLD:
        return ""
    return f"간헐 실패 장부: 열린 확정 {count}개 (정리 루틴: flaky-sweep 스킬)"


def prune_failure_logs(log_dir: pathlib.Path) -> None:
    """실패 로그 이름 형식의 파일 중 최근 LOG_KEEP_COUNT개만 남기고 나머지 삭제. 다른 파일은 건드리지 않음"""
    names = sorted(
        entry.name for entry in log_dir.iterdir() if entry.is_file() and FAILURE_LOG_RE.fullmatch(entry.name)
    )
    for name in names[:-LOG_KEEP_COUNT]:
        with contextlib.suppress(OSError):
            (log_dir / name).unlink()


def save_run_logs(
    last_path: pathlib.Path | None,
    results: Sequence[CommandResult],
    total_sec: float,
    now: datetime,
) -> pathlib.Path | None:
    """전체 로그를 last.log에 덮어쓰고, 실패가 있으면 시각 이름의 실패 로그를 따로 남김. 실패 로그 경로를 반환"""
    if last_path is None:
        return None
    text = render_log(results, total_sec)
    write_log(last_path, text)
    if not any(res.failed for res in results):
        return None
    failure_path = last_path.parent / failure_log_name(now)
    write_log(failure_path, text)
    prune_failure_logs(last_path.parent)
    return failure_path


def venv_script(root: str, name: str) -> str:
    """가상 환경 Scripts 디렉터리 아래 실행 파일 경로"""
    return os.path.join(root, ".venv", "Scripts", name)


def list_ruff_targets(root: str, ruff_exe: str) -> list[str]:
    """Ruff가 검사하는 파일의 절대 경로 목록. Ruff 설정의 제외 규칙을 그대로 따름"""
    completed = subprocess.run(
        [ruff_exe, "check", "--show-files"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return [os.path.join(root, line.strip()) for line in completed.stdout.splitlines() if line.strip()]


def digest_files(paths: Sequence[str]) -> dict[str, bytes]:
    """파일 경로별 내용 해시. 수정 전후 내용 비교에만 쓰므로 해시 함수는 충돌 방지 수준이면 충분"""
    return {path: hashlib.sha256(pathlib.Path(path).read_bytes()).digest() for path in paths}


def changed_files(before: dict[str, bytes], after: dict[str, bytes], root: str) -> list[str]:
    """내용이 달라진 파일의 저장소 기준 슬래시 경로를 정렬해 반환"""
    return sorted(
        pathlib.PurePath(os.path.relpath(path, root)).as_posix()
        for path, digest in after.items()
        if before.get(path) != digest
    )


def apply_ruff_fixes(root: str, ruff_exe: str, env: dict[str, str]) -> tuple[list[str], CommandResult]:
    """Ruff 안전 수정을 실행하고 고쳐진 파일 목록과 실행 결과를 반환

    - 고친 파일은 수정 전후 내용 해시 비교로 찾음. 수정 도구의 출력 형식에 기대지 않기 위함
    """
    targets = list_ruff_targets(root, ruff_exe)
    before = digest_files(targets)
    result = run_command(CommandSpec(label=RUFF_FIX_LABEL, command=[ruff_exe, "check", "--fix"]), root, env)
    after = digest_files(targets)
    return changed_files(before, after, root), result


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


def build_env(base: Mapping[str, str]) -> dict[str, str]:
    """샤드와 단계에 넘길 환경 변수. 실제 FFmpeg 테스트를 기본으로 켜고 UTF-8 모드를 강제"""
    return {REAL_FFMPEG_ENV: "1", **base, "PYTHONUTF8": "1"}


def short_hash(tree: str) -> str:
    """사람이 보는 짧은 트리 해시"""
    return tree[:SHORT_HASH_LEN]


def git_text(root: str, args: Sequence[str], env: dict[str, str] | None = None) -> str | None:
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


def working_tree_hash(root: str) -> str | None:
    """추적 파일과 무시되지 않은 새 파일의 트리 해시. 커밋 여부와 무관하게 같은 내용이면 같은 값

    - 임시 인덱스는 HEAD에서 만들어 시각 정보가 없는 항목으로 시작하므로 `git add -A`가 모든 파일 내용을 해시함
    - 실제 인덱스의 시각 정보를 복사하면 복사본의 새 수정 시각 때문에 Git의 racy 보호가 꺼져 같은 크기의 수정을 놓칠 수 있음
    - HEAD가 없으면 빈 임시 인덱스로 시작
    - 실제 인덱스는 읽지도 바꾸지도 않음
    """
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(tmp, "index")}
        has_head = git_text(root, ["rev-parse", "--verify", "--quiet", "HEAD"]) is not None
        if has_head and git_text(root, ["read-tree", "HEAD"], env) is None:
            return None
        if git_text(root, ["add", "-A"], env) is None:
            return None
        return git_text(root, ["write-tree"], env)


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


def current_fingerprint(root: str) -> Fingerprint | None:
    """작업 트리와 실행 환경의 지문. Git 저장소가 아니면 None"""
    tree = working_tree_hash(root)
    if tree is None:
        return None
    packages = installed_packages(sysconfig.get_paths()["purelib"])
    return Fingerprint(tree=tree, env=environment_hash(sys.version, packages))


def can_record(results: Sequence[CommandResult]) -> bool:
    """전체 검사가 실패나 스킵 없이 통과했는지. 스킵된 테스트가 있으면 기록하지 않음"""
    return not any(res.failed or "skipped=" in res.output for res in results)


def save_verified(verified_dir: pathlib.Path, fingerprint: Fingerprint, tests: int, now: datetime) -> None:
    """통과한 상태를 기록하고 최근 VERIFIED_KEEP_COUNT개만 남김"""
    record = {
        "verified_at": now.strftime(VERIFIED_TIME_LABEL_FORMAT),
        "tests": tests,
        "tree": fingerprint.tree,
        "env": fingerprint.env,
    }
    name = VERIFIED_FILE_PREFIX + now.strftime(VERIFIED_TIME_FORMAT) + ".json"
    write_log(verified_dir / name, json.dumps(record, ensure_ascii=False, indent=1))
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


def build_specs(
    root: str,
    unit_flag: str,
    records: Mapping[str, float],
) -> tuple[list[CommandSpec], list[CommandSpec]]:
    """정적 검사 세 단계와 단위 테스트 샤드 명령. 샤드 수는 코어 수에서, 배분은 이전 실행의 모듈별 시간에서 정함"""
    python_exe = venv_script(root, "python.exe")
    steps = [
        CommandSpec("[1/5] Running Ruff static linter...", [venv_script(root, "ruff.exe"), "check"]),
        CommandSpec(
            "[2/5] Running BasedPyright strict type checker...",
            [venv_script(root, "basedpyright.exe"), "--threads", str(PYRIGHT_THREADS)],
        ),
        CommandSpec(
            "[3/5] Running repository hygiene and local-leak check...",
            [python_exe, os.path.join(root, "scripts", "verify_hygiene.py")],
        ),
    ]
    shard_count = default_shard_count(os.cpu_count())
    shards = plan_shards(discover_test_modules(root), shard_count, records)
    shard_specs = [
        CommandSpec(
            label=f"shard {index}/{len(shards)}",
            command=shard_command(python_exe, modules, unit_flag),
            timeout_sec=SHARD_TIMEOUT_SEC + SHARD_KILL_MARGIN_SEC,
            modules=tuple(modules),
        )
        for index, modules in enumerate(shards, start=1)
    ]
    return steps, shard_specs


def coverage_data_file(last_path: pathlib.Path | None, fallback_dir: str) -> pathlib.Path:
    """합친 커버리지 데이터 위치. 로그 디렉터리 아래에 남겨 예외 파일 정리(`--write`)에 다시 씀"""
    base = last_path.parent / COVERAGE_DIR_NAME if last_path is not None else pathlib.Path(fallback_dir)
    base.mkdir(parents=True, exist_ok=True)
    return base / COVERAGE_DATA_NAME


def coverage_progress_line(root: str) -> str:
    """함수 실행 예외 목록의 진행률 한 줄. 스크립트가 없거나 실패하면 빈 문자열

    - 전체 검사를 생략하는 "이미 검증됨" 경로에서도 진행률이 보이도록 예외 파일만 읽어 출력
    """
    script = os.path.join(root, "scripts", "verify_test_coverage.py")
    try:
        completed = subprocess.run(
            [venv_script(root, "python.exe"), script, "--progress"],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return ""
    return completed.stdout.strip() if completed.returncode == 0 else ""


def coverage_specs(root: str, parallel_dir: str, data_file: pathlib.Path) -> list[CommandSpec]:
    """샤드별 커버리지 데이터를 합치는 명령과 함수 실행을 검사하는 명령"""
    python_exe = venv_script(root, "python.exe")
    return [
        CommandSpec(
            "[5/5] Combining coverage data...",
            [python_exe, "-m", "coverage", "combine", "--quiet", f"--data-file={data_file}", parallel_dir],
        ),
        CommandSpec(
            "[5/5] Checking function execution...",
            [python_exe, os.path.join(root, "scripts", "verify_test_coverage.py"), "--data-file", str(data_file)],
        ),
    ]


def run_all(
    root: str,
    specs: Sequence[CommandSpec],
    followups: Sequence[CommandSpec],
    env: dict[str, str],
) -> list[CommandResult]:
    """정적 검사와 샤드를 병렬로 실행하고, 모두 통과하면 후속 명령을 순서대로 실행(실패하면 거기서 멈춤)"""
    with ThreadPoolExecutor() as pool:
        results = list(pool.map(lambda spec: run_command(spec, root, env), specs))
    if any(res.failed for res in results):
        return results
    for spec in followups:
        res = run_command(spec, root, env)
        results.append(res)
        if res.failed:
            break
    return results


def failure_summary_count(output: str) -> int | None:
    """샤드 출력의 unittest 요약 줄(`FAILED (...)`)이 보고한 실패와 오류 수의 합. 샤드는 모듈을 하나씩 실행하므로 요약을 합산하고, 요약이 없으면 None"""
    summaries = FAILED_SUMMARY_RE.findall(output)
    return sum(int(count) for summary in summaries for count in SUMMARY_COUNT_RE.findall(summary)) if summaries else None


def test_id_from_line(line: str) -> str | None:
    """`FAIL:`/`ERROR:` 머리 줄 하나에서 개별 재실행할 수 있는 테스트 id. 픽스처 실패나 로더 실패는 None

    - `ERROR: setUpClass (pkg.mod.Class)`와 `unittest.loader._FailedTest`는 테스트 id가 아니라 재실행 대상이 될 수 없음
    """
    match = FAIL_ID_RE.match(line)
    if match is None:
        return None
    name, owner = match.group(1), match.group(2)
    return None if name in FIXTURE_LABELS or owner.endswith(LOADER_FAILED_CLASS) else f"{owner}.{name}"


def retryable_test_ids(result: CommandResult) -> list[str] | None:
    """샤드 하나를 실패 테스트 id만으로 재실행해도 되는지 판정. id 목록 또는 None(모듈 전체 재실행)

    - id로만 재실행하면 파싱에서 빠진 실패는 다시 돌지 않고, 재실행 통과만 보고 전체 통과로 처리되어 진짜 실패가 간헐 실패로 섞임
    - 요약의 `N+M`과 구분되는 `FAIL:`/`ERROR:` 머리 줄 수가 같고 모든 머리 줄이 실행 가능한 테스트 id일 때만 id 재실행
    - 픽스처/로더 실패 줄, 요약 없는 출력 잘림, 샤드 사망(`timed_out`, 샤드 안 제한 시간)은 모듈 전체로 재실행
    """
    if result.timed_out or result.fault_timeout or result.returncode != 1:
        return None
    reported = failure_summary_count(result.output)
    headers = list(dict.fromkeys(FAIL_LINE_RE.findall(result.output)))
    if reported is None or reported != len(headers):
        return None
    names = [test_id_from_line(header) for header in headers]
    return None if None in names else [name for name in names if name]


def retry_targets(failed_shards: Sequence[CommandResult]) -> tuple[list[str], list[str]]:
    """실패한 샤드의 재실행 대상. (실패 테스트 id, id만으로 재실행할 수 없어 모듈 목록으로 재실행할 샤드의 모듈)

    - 출력에서 실패한 테스트 id를 모두 뽑았고 샤드 요약의 실패 수와 일치하면 id로 재실행
    - 프로세스 강제 종료나 출력 잘림처럼 id를 다 뽑았는지 확인할 수 없으면 모듈 전체로 재실행
    - 샤드 사이 중복은 한 번만. 두 목록을 이어 하나의 프로세스로 실행
    """
    ids: list[str] = []
    modules: list[str] = []
    seen: set[str] = set()
    for res in failed_shards:
        found = retryable_test_ids(res)
        target = ids if found is not None else modules
        for name in found or list(res.spec.modules):
            if name not in seen:
                seen.add(name)
                target.append(name)
    return ids, modules


def run_retry(root: str, targets: Sequence[str], unit_flag: str, env: dict[str, str]) -> CommandResult:
    """실패한 테스트(또는 모듈)만 샤드 래퍼로 한 번 다시 실행. 커버리지도 같은 병렬 디렉터리에 별도 파일로 남김

    - 커버리지 데이터 이름(`data_suffix=True`)이 프로세스마다 달라 같은 디렉터리에 쌓이고 합치기에 포함됨
    """
    spec = CommandSpec(
        label=RETRY_LABEL,
        command=shard_command(venv_script(root, "python.exe"), targets, unit_flag, timeout_sec=RETRY_TIMEOUT_SEC),
        timeout_sec=RETRY_TIMEOUT_SEC + SHARD_KILL_MARGIN_SEC,
    )
    return run_command(spec, root, env)


def can_record_retried(results: Sequence[CommandResult], retry_result: CommandResult) -> bool:
    """재실행으로 샤드 실패를 해소한 실행의 검증 기록 가능 여부. 재실행 통과와 원래, 재실행 결과의 스킵 없음이 조건"""
    if retry_result.failed or "skipped=" in retry_result.output:
        return False
    return not any("skipped=" in res.output for res in results)

def _print_text(text: str) -> None:
    if text:
        print(text, end="" if text.endswith("\n") else "\n", flush=True)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="정적 검사와 병렬 단위 테스트 실행기")
    parser.add_argument("root", help="저장소 루트 경로")
    parser.add_argument("--verbose", action="store_true", help="통과한 샤드 출력도 표시")
    parser.add_argument("--force", action="store_true", help="검증 기록을 무시하고 전체 검사, 통과하면 기록 갱신")
    parser.add_argument("--flaky-report", action="store_true", help="간헐 실패 장부를 집계해 출력하고 끝냄")
    parser.add_argument("--no-retry", action="store_true", help="실패한 테스트를 재실행하지 않음(기존 동작)")
    return parser.parse_args(argv)


def _save_run(last_path: pathlib.Path | None, results: Sequence[CommandResult], total_sec: float) -> str:
    """실행 로그를 저장하고 실패 로그 위치 또는 저장하지 않은 사유를 반환"""
    failure_path = save_run_logs(last_path, results, total_sec, datetime.now())
    return str(failure_path) if failure_path is not None else "저장하지 않음(Git 저장소가 아님)"


def save_timings(
    last_path: pathlib.Path | None,
    records: Mapping[str, float],
    results: Sequence[CommandResult],
    existing_modules: Collection[str],
) -> None:
    """이번 샤드 출력의 모듈별 시간을 이전 기록에 덮어써 저장. 측정값이 없으면 아무것도 쓰지 않음

    - 더 이상 존재하지 않는 모듈(개명, 삭제)의 기록은 저장할 때 버림
    """
    if last_path is None:
        return
    measured: dict[str, float] = {}
    for res in results:
        measured.update(parse_timings(res.output))
    if not measured:
        return
    merged = {name: seconds for name, seconds in {**records, **measured}.items() if name in existing_modules}
    write_log(last_path.parent / TIMINGS_FILE_NAME, json.dumps(merged, ensure_ascii=False, indent=1))


def main(argv: Sequence[str] | None = None) -> int:
    """검사를 실행하고 종료 코드를 반환. 실행 끝에 열린 확정 백로그가 임계값 이상이면 정리 안내 한 줄을 덧붙임

    - 안내 줄은 종료 코드에 영향을 주지 않고, 장부가 없으면 아무것도 출력하지 않음
    """
    code = _run_checks(argv)
    args = _parse_args(argv)
    if not args.flaky_report:
        _print_text(flaky_backlog_reminder(resolve_log_path(args.root)))
    return code


def _run_checks(argv: Sequence[str] | None = None) -> int:  # noqa: C901 - 검사 단계 분기가 많아 한 순차 흐름에 모음
    """Ruff 안전 자동 수정, 지문 확인, 정적 검사, 위생 검사, 단위 테스트 샤드를 실행하고 종료 코드를 반환

    - 자동 수정은 가장 먼저 순차로 실행해, 지문과 이후 검사가 고친 내용을 보게 함
    - 같은 지문의 검증 기록이 있으면 전체 검사 없이 끝냄(`--force`는 기록을 무시)
    """
    args = _parse_args(argv)
    root: str = args.root
    unit_flag = "-v" if args.verbose else "-b"
    env = build_env(os.environ)
    started = time.monotonic()

    last_path = resolve_log_path(root)
    if args.flaky_report:
        record_flaky_failures(last_path, None, [])
        ledger = last_path.parent / LEDGER_FILE_NAME if last_path is not None else None
        events = read_events(ledger) if ledger is not None else []
        print(format_report(summarize(events)), flush=True)
        return 0
    changed, fix_result = apply_ruff_fixes(root, venv_script(root, "ruff.exe"), env)
    if fix_result.returncode not in (0, RUFF_VIOLATIONS_EXIT_CODE):
        log_text = _save_run(last_path, [fix_result], time.monotonic() - started)
        print(format_failure(fix_result, log_text), flush=True)
        return 1
    if changed:
        print(f"Ruff 자동 수정: {', '.join(changed)}", flush=True)

    fingerprint = current_fingerprint(root)
    verified_dir = last_path.parent / VERIFIED_DIR_NAME if last_path is not None else None
    if fingerprint is not None and verified_dir is not None and not args.force:
        verified = find_verified(verified_dir, fingerprint)
        if verified is not None:
            print(
                f"이미 검증됨: {verified.verified_at}, 테스트 {verified.tests}개, 트리 {short_hash(fingerprint.tree)}",
                flush=True,
            )
            _print_text(coverage_progress_line(root))
            return 0

    records = load_timings(last_path.parent / TIMINGS_FILE_NAME if last_path is not None else None)
    step_specs, shard_specs = build_specs(root, unit_flag, records)
    shard_end = len(step_specs) + len(shard_specs)
    retry_result: CommandResult | None = None
    retried_ids: list[str] = []
    retried_modules: list[str] = []
    with tempfile.TemporaryDirectory() as parallel_dir:
        data_file = coverage_data_file(last_path, parallel_dir)
        run_env = {**env, COVERAGE_ENV: os.path.join(parallel_dir, COVERAGE_DATA_NAME)}
        followups = coverage_specs(root, parallel_dir, data_file)
        results = run_all(root, [*step_specs, *shard_specs], followups, run_env)
        steps_ok = not any(res.failed for res in results[: len(step_specs)])
        failed_shards = [res for res in results[len(step_specs) : shard_end] if res.failed]
        # - 통계/목록 검사 실패가 아니라 실제 테스트 실패일 때만, 정적 검사가 통과했을 때만 재실행
        if failed_shards and steps_ok and not args.no_retry:
            retried_ids, retried_modules = retry_targets(failed_shards)
            targets = [*retried_ids, *retried_modules]
            if targets:
                retry_result = run_retry(root, targets, unit_flag, run_env)
                # - 재실행이 통과하면 실패한 테스트가 커버리지 데이터를 남겼으므로 지금 합치고 대응 검사를 함
                if not retry_result.failed:
                    for spec in followups:
                        res = run_command(spec, root, run_env)
                        results.append(res)
                        if res.failed:
                            break
    total_sec = time.monotonic() - started

    log_results = [*results, *([retry_result] if retry_result is not None else [])]
    log_text = _save_run(last_path, log_results, total_sec)
    record_flaky_failures(
        last_path, fingerprint.tree if fingerprint is not None else None, log_results
    )
    save_timings(last_path, records, results[len(step_specs) : shard_end], discover_test_modules(root).keys())

    step_results = results[: len(step_specs)]
    shard_results = results[len(step_specs) : shard_end]
    coverage_results = results[shard_end:]
    for res in step_results:
        if res.failed:
            print(format_failure(res, log_text), flush=True)
            return 1
        print(res.spec.label, flush=True)
        _print_text(res.output)

    print("[4/5] Running unit test suite...", flush=True)
    if args.verbose:
        for res in shard_results:
            _print_text(res.output)
    failed = [res for res in shard_results if res.failed]
    retried_pass = retry_result is not None and not retry_result.failed
    if failed and not retried_pass:
        if retry_result is not None:
            print(RETRY_FAILED_NOTE, flush=True)
            print(format_failure(retry_result, log_text), flush=True)
        else:
            for res in failed:
                print(format_failure(res, log_text), flush=True)
        return 1
    total = sum(
        int(match.group(1))
        for res in shard_results
        for match in TEST_SUMMARY_RE.finditer(res.output)
    )
    for res in coverage_results:
        if res.failed:
            print(format_failure(res, log_text), flush=True)
            print(
                "  새 항목은 테스트를 추가해 해소하고, 해소된 항목은 다음 명령으로 예외 파일에서 지움: "
                f"{venv_script(root, 'python.exe')} scripts/verify_test_coverage.py --data-file {data_file} --write",
                flush=True,
            )
            return 1
    if coverage_results:
        print(coverage_results[-1].spec.label, flush=True)
        _print_text(coverage_results[-1].output)
    if retried_pass:
        # - 재실행에 통과한 테스트 id만 장부에 확정. 모듈 이름은 테스트가 아니므로 확정 사건으로 남기지 않음
        if fingerprint is not None and last_path is not None:
            confirm_retried_tests(last_path.parent / LEDGER_FILE_NAME, fingerprint.tree, retried_ids, datetime.now())
        # - 긴 출력에 묻히지 않게 눈에 띄는 블록으로 알림. 모듈 재실행만 있었으면 장부 기록이 없다는 점도 밝힘
        _print_text(RETRY_WARNING_HEADER if retried_ids else RETRY_WARNING_HEADER_MODULES)
        _print_text("\n".join(f"  {name}" for name in [*retried_ids, *retried_modules]))
    if fingerprint is not None and verified_dir is not None:
        if retried_pass and retry_result is not None:
            recordable = can_record_retried(results, retry_result)
        else:
            recordable = can_record(results)
        if recordable:
            save_verified(verified_dir, fingerprint, total, datetime.now())
    if fingerprint is not None:
        # - 스킵이 있어 검증 기록을 못 남기는 통과도 같은 트리의 이전 실패는 간헐 실패로 확정
        _print_text(confirm_flaky_tests(last_path, fingerprint.tree, datetime.now()))
    tree_line = f"검증한 트리: {short_hash(fingerprint.tree)}\n" if fingerprint is not None else ""
    print(
        f"Ran {total} tests in {len(shard_results)} parallel shards\n"
        f"Total time: {total_sec:.1f}s\n{tree_line}OK",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

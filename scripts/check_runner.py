"""검사 실행기: Ruff 안전 자동 수정 뒤 정적 검사, 위생 검사와 병렬 단위 테스트를 실행하고 실패 원인과 전체 로그를 남김

- `scripts/check.ps1`에서 호출. 인자는 저장소 루트와 상세 출력 여부(`--verbose`)
- 로그는 Git 공용 디렉터리(`git rev-parse --git-common-dir`) 아래에 둬서 작업 트리가 달라도 같은 위치를 봄
- Ruff 린트와 위생 검사를 선행 게이트로 먼저 끝내, 값싼 검사의 실패를 테스트 샤드를 띄우기 전에 보고
- `--fail-fast`는 첫 실패에서 실행 중인 형제 검사와 샤드를 취소하고 남은 작업을 시작하지 않음(취소는 실패로 세지 않음)
- `--rerun-failed`는 직전 실행 로그(`last.log`)에서 실패한 정적 단계와 테스트만 다시 실행하는 중간 확인 모드
  - 대상 선택은 `scripts/check_rerun.py`의 순수 함수가 맡고, 이 모듈은 실행과 종료 코드만 맡음
  - 중간 확인이므로 검증 기록(`verified/`)과 간헐 실패 장부를 쓰지 않고, 실패 로그도 남기지 않음
- `--quick`은 워커 완료용 경량 검사 모드
  - 대상은 `scripts/check_quick.py`가 변경 경로로 정하고, 이 모듈은 실행과 종료 코드만 맡음
  - 검증 기록(`verified/`)과 간헐 실패 장부를 쓰지 않고, 실패 로그도 남기지 않으며 실제 FFmpeg 테스트를 끔
- 실패한 샤드의 테스트는 한 번만 재실행. 재실행에 모두 통과하면 간헐 실패로 보고 통과 처리하며 장부에 확정 기록(`--no-retry`는 재실행하지 않음)
  - 샤드 요약의 실패 수와 파싱한 테스트 id 수가 다르거나, 픽스처/임포트 실패 줄이 섞이거나, 샤드가 죽었으면 빠진 실패가 생기므로 그 샤드는 모듈 전체로 재실행하고 장부에 확정하지 않음
- 실패한 테스트는 간헐 실패 장부(`flaky_ledger.py`)에 쌓고, 같은 트리가 다음 실행에서 통과하면 간헐 실패로 확정해 알림. `--flaky-report`는 장부 집계를 출력
- 실행 끝에 열린 확정 백로그가 임계값 이상이면 정리 루틴 안내 한 줄을 덧붙임(종료 코드에는 영향 없음)
- 전체 검사가 스킵 없이 통과하면 작업 트리 지문과 환경 지문을 검증 기록으로 남기고, 같은 지문이면 전체 검사를 생략
- 샤드 배분, 실패 로그, 재실행 대상 해석은 `scripts/check_shards.py`에 있음
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime

import psutil

REPO_ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts import check_quick, check_rerun, check_shards  # noqa: E402
from scripts.check_shards import (  # noqa: E402
    COVERAGE_DATA_NAME,
    COVERAGE_DIR_NAME,
    COVERAGE_ENV,
    RETRY_FAILED_NOTE,
    RETRY_LABEL,
    RETRY_TIMEOUT_SEC,
    RETRY_WARNING_HEADER,
    RETRY_WARNING_HEADER_MODULES,
    SHARD_KILL_MARGIN_SEC,
    SHARD_TIMEOUT_SEC,
    STATIC_STEP_LABELS,
    TEST_SUMMARY_RE,
    TIMINGS_FILE_NAME,
    CommandResult,
    CommandSpec,
    can_record_retried,
    default_shard_count,
    discover_test_modules,
    format_failure,
    list_failure_logs,
    load_timings,
    plan_shards,
    resolve_log_path,
    retry_targets,
    save_run_logs,
    save_timings,
    shard_command,
)
from scripts.check_verified import (  # noqa: E402
    VERIFIED_DIR_NAME,
    Fingerprint,
    environment_fingerprint,
    find_verified,
    git_text,
    save_verified,
    short_hash,
)
from scripts.flaky_ledger import (  # noqa: E402
    LEDGER_FILE_NAME,
    confirm_passed_tree,
    confirm_retried_tests,
    failed_test_ids,
    format_report,
    import_failure_logs,
    read_events,
    summarize,
)

# - 통과, 실패와 무관하게 실행 끝에 열린 확정 백로그가 이 수 이상이면 정리 루틴을 한 줄로 알림(진행을 막지 않음)
OPEN_BACKLOG_REMINDER_THRESHOLD: int = 5
# - 실제 FFmpeg를 쓰는 테스트는 이 변수가 켜져야 돌고 아니면 스킵되어 검증 기록이 남지 않으므로, 검사에서는 기본으로 켬(사용자가 직접 정한 값이 우선)
REAL_FFMPEG_ENV: str = "POLICY_REAL_FFMPEG_TESTS"
PYRIGHT_THREADS: int = 4  # 단일 스레드 약 37초 -> 4개 약 20초, 6개부터는 이득이 없음(커밋 훅과 같은 값)
# - 정책 계약(`docs/policy/contracts.json`)이 이 모듈에서 값을 읽으므로 샤드 모듈의 정의를 그대로 노출
SHARD_CORE_DIVISOR: int = check_shards.SHARD_CORE_DIVISOR
# - 안전 수정은 기본 설정으로 실행하며 종료 코드 1은 고치지 못한 위반이 남은 상태(검사 단계가 보고)
RUFF_FIX_LABEL: str = "Ruff 자동 수정"
RUFF_VIOLATIONS_EXIT_CODE: int = 1
# - 검증 기록을 남기지 않은 경우를 조용히 넘기지 않고 밝혀, 같은 트리를 다시 검사하는 이유를 알 수 있게 함
MID_RUN_CHANGE_NOTICE: str = "검증 중 파일 또는 환경이 변경되어 verified/ 기록을 저장하지 않음"
SKIPPED_TEST_NOTICE: str = "스킵된 테스트가 있어 verified/ 기록을 저장하지 않음"
# - 값싼 정적 검사(Ruff)와 위생 검사는 테스트 샤드를 띄우기 전에 끝내 실패를 몇 초 안에 보고
# - 게이트 단계는 정적 단계 라벨의 단계 번호 접두사로 찾아 정적 단계 목록과 어긋나지 않게 함
GATE_STEP_PREFIXES: tuple[str, ...] = tuple(
    STATIC_STEP_LABELS[index].split(" ", 1)[0] for index in (0, 2)
)
FAIL_FAST_CANCELLED_NOTICE: str = "실패가 나와 나머지 실행을 중단함(취소된 항목은 실패로 세지 않음):"
# - 실패 재확인 모드에서 테스트 대상을 한 프로세스로 묶은 명령의 표시 이름
RERUN_TEST_LABEL: str = "실패 테스트 재확인"
# - 빠른 검사에서 변경 대응 타깃 테스트를 한 프로세스로 묶은 명령의 표시 이름
QUICK_TEST_LABEL: str = "빠른 검사 타깃 테스트"
# - 빠른 검사는 워커 완료 게이트라 실패 로그를 따로 남기지 않음
QUICK_LOG_NOTE: str = "빠른 검사라 실패 로그를 남기지 않음"
# - 재확인 모드는 중간 확인이라 실패 로그를 따로 남기지 않음
RERUN_LOG_NOTE: str = "재확인 모드라 실패 로그를 남기지 않음"
# - 취소 이벤트를 확인하는 주기. 자식 출력은 별도 스레드가 계속 읽어 파이프가 차지 않게 함
CANCEL_POLL_SEC: float = 0.05


def record_flaky_failures(last_path: pathlib.Path | None, tree: str | None, results: Sequence[CommandResult]) -> None:
    """남은 실패 로그를 장부로 가져옴. 이번 실행이 실패했으면 가장 최근 로그에 이 트리를 붙임

    - 이번 실행의 실패 로그는 가져오기 전에 prune이 지우지 않도록 `save_run_logs` 뒤에 호출
    - 취소된 결과가 이미 찍은 실패 줄은 측정을 마치지 못한 줄이라 장부에 넣지 않음
    """
    if last_path is None:
        return
    logs = list_failure_logs(last_path.parent)
    trees: dict[pathlib.Path, str] = {}
    if tree is not None and logs and any(res.failed for res in results):
        trees[logs[-1][1]] = tree
    cancelled_tests = {test for res in results if res.cancelled for test in failed_test_ids(res.output)}
    import_failure_logs(last_path.parent / LEDGER_FILE_NAME, logs, trees, cancelled_tests)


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


def build_env(base: Mapping[str, str], *, quick: bool = False) -> dict[str, str]:
    """샤드와 단계에 넘길 환경 변수. 실제 FFmpeg 테스트를 기본으로 켜고 UTF-8 모드를 강제

    - 빠른 검사는 워커 완료 게이트라 실제 FFmpeg 테스트를 끔(사용자가 켠 값도 덮어씀)
    """
    env = {REAL_FFMPEG_ENV: "1", **base, "PYTHONUTF8": "1"}
    if quick:
        env[REAL_FFMPEG_ENV] = "0"
    return env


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


def current_fingerprint(root: str) -> Fingerprint | None:
    """작업 트리와 실행 환경의 지문. Git 저장소가 아니면 None"""
    tree = working_tree_hash(root)
    return None if tree is None else Fingerprint(tree=tree, env=environment_fingerprint())


def can_record(results: Sequence[CommandResult]) -> bool:
    """전체 검사가 실패나 스킵 없이 통과했는지. 스킵된 테스트가 있으면 기록하지 않음"""
    return not any(res.failed or "skipped=" in res.output for res in results)


def static_step_specs(root: str) -> list[CommandSpec]:
    """정적 검사 세 단계의 명령. 전체 검사와 실패 재확인 모드가 같은 명령을 쓰도록 한 곳에 둠

    - 라벨은 `scripts/check_shards.py`의 `STATIC_STEP_LABELS`를 그대로 써 재확인 대상 선택과 어긋나지 않게 함
    """
    python_exe = venv_script(root, "python.exe")
    ruff_label, pyright_label, hygiene_label = STATIC_STEP_LABELS
    return [
        CommandSpec(ruff_label, [venv_script(root, "ruff.exe"), "check"]),
        CommandSpec(
            pyright_label,
            [venv_script(root, "basedpyright.exe"), "--threads", str(PYRIGHT_THREADS)],
        ),
        CommandSpec(
            hygiene_label,
            [python_exe, os.path.join(root, "scripts", "verify_hygiene.py")],
        ),
    ]


def build_specs(
    root: str,
    unit_flag: str,
    records: Mapping[str, float],
) -> tuple[list[CommandSpec], list[CommandSpec]]:
    """정적 검사 세 단계와 단위 테스트 샤드 명령. 샤드 수는 코어 수에서, 배분은 이전 실행의 모듈별 시간에서 정함"""
    python_exe = venv_script(root, "python.exe")
    steps = static_step_specs(root)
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


def _collect_output(proc: subprocess.Popen[str], chunks: list[str]) -> None:
    """자식의 표준 출력을 끝까지 읽어 모음. 자식이 죽어 파이프가 닫히면 끝남"""
    if proc.stdout is not None:
        chunks.append(proc.stdout.read())


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """실행 중인 프로세스와 자식 프로세스를 종료. 이미 끝난 프로세스는 건드리지 않음"""
    if proc.poll() is not None:
        return
    # - 자식이 출력 파이프를 쥐고 있으면 읽기 스레드가 끝나지 않으므로 자식을 먼저 종료
    with contextlib.suppress(psutil.Error):
        for child in psutil.Process(proc.pid).children(recursive=True):
            with contextlib.suppress(psutil.Error):
                child.kill()
    with contextlib.suppress(OSError):
        proc.kill()


def _wait_watched(
    proc: subprocess.Popen[str],
    timeout_sec: float | None,
    cancel_event: threading.Event,
) -> tuple[bool, bool]:
    """프로세스 종료, 바깥 제한 시간, 취소 이벤트 중 먼저 닿는 것을 기다림. (시간 초과, 취소)

    - 취소는 프로세스가 아직 살아 있을 때만 참이라, 같은 순간 끝난 형제 명령의 결과를 덮지 않음
    """
    deadline = None if timeout_sec is None else time.monotonic() + timeout_sec
    while True:
        if cancel_event.wait(CANCEL_POLL_SEC):
            return False, proc.poll() is None
        if proc.poll() is not None:
            return False, False
        if deadline is not None and time.monotonic() >= deadline:
            return True, False


def run_command(
    spec: CommandSpec,
    cwd: str,
    env: dict[str, str],
    cancel_event: threading.Event | None = None,
) -> CommandResult:
    """명령을 실행해 표준 출력과 오류를 합쳐 받고, 바깥 제한 시간을 넘기거나 취소되면 강제 종료

    - 취소 이벤트를 넘기면 폴링하며 기다리고, 이벤트가 서면 프로세스 트리를 종료한 뒤 `cancelled=True`로 돌려줌
    - 취소 경로에서도 출력은 백그라운드 스레드가 계속 읽어 파이프가 차서 멈추지 않음
    """
    output = ""
    timed_out = False
    cancelled = False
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
        if cancel_event is None:
            try:
                output, _ = proc.communicate(timeout=spec.timeout_sec)
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
                output, _ = proc.communicate()
        else:
            chunks: list[str] = []
            reader = threading.Thread(target=_collect_output, args=(proc, chunks), daemon=True)
            reader.start()
            timed_out, cancelled = _wait_watched(proc, spec.timeout_sec, cancel_event)
            if timed_out or cancelled:
                _kill_process_tree(proc)
            reader.join()
            output = "".join(chunks)
        returncode = proc.wait()
    return CommandResult(
        spec=spec,
        returncode=returncode,
        output=output,
        elapsed_sec=time.monotonic() - started,
        timed_out=timed_out,
        cancelled=cancelled,
    )


def _run_watched(
    root: str,
    spec: CommandSpec,
    env: dict[str, str],
    cancel_event: threading.Event,
) -> CommandResult:
    """명령 하나를 취소 이벤트와 함께 실행하고, 실패하면 형제 명령을 멈추도록 이벤트를 세움"""
    result = run_command(spec, root, env, cancel_event)
    if result.failed:
        cancel_event.set()
    return result


def _run_parallel(
    root: str,
    specs: Sequence[CommandSpec],
    env: dict[str, str],
    cancel_event: threading.Event | None,
) -> list[CommandResult]:
    """명령 묶음을 병렬 실행. 취소 이벤트가 있으면 실패가 나온 즉시 나머지 실행을 취소"""
    if not specs:
        return []
    # - 스레드 수 상한은 실행기 기본값에 맡김(샤드 수는 코어 수에서 정해지고 풀 크기는 그보다 작지 않음)
    with ThreadPoolExecutor() as pool:
        if cancel_event is None:
            return list(pool.map(lambda spec: run_command(spec, root, env), specs))
        futures = [pool.submit(_run_watched, root, spec, env, cancel_event) for spec in specs]
        return [future.result() for future in futures]


def _gate_specs(specs: Sequence[CommandSpec]) -> tuple[CommandSpec, ...]:
    """샤드보다 먼저 끝내야 하는 선행 게이트 단계. 게이트 단계가 모두 있을 때만 게이트로 봄"""
    gate = tuple(spec for spec in specs if spec.label.startswith(GATE_STEP_PREFIXES))
    return gate if len(gate) == len(GATE_STEP_PREFIXES) else ()


def run_all(
    root: str,
    specs: Sequence[CommandSpec],
    followups: Sequence[CommandSpec],
    env: dict[str, str],
    *,
    fail_fast: bool = False,
) -> list[CommandResult]:
    """정적 검사와 샤드를 병렬로 실행하고, 모두 통과하면 후속 명령을 순서대로 실행(실패하면 거기서 멈춤)

    - 선행 게이트 단계가 모두 있으면 이 둘만 먼저 실행하고, 실패하면 나머지 단계와 샤드를 시작하지 않음
    - `fail_fast`는 첫 실패에서 실행 중인 형제 명령을 취소(`cancelled=True`)하고 남은 작업을 시작하지 않음
    """
    cancel_event = threading.Event() if fail_fast else None
    results: list[CommandResult] = []
    gate = _gate_specs(specs)
    if gate:
        gate_results = _run_parallel(root, gate, env, cancel_event)
        results.extend(gate_results)
        if any(res.failed for res in gate_results):
            return results
    rest = [spec for spec in specs if spec not in gate]
    results.extend(_run_parallel(root, rest, env, cancel_event))
    if any(res.failed for res in results):
        return results
    results.extend(_run_followups(root, followups, env))
    return results


def _run_followups(root: str, followups: Sequence[CommandSpec], env: dict[str, str]) -> list[CommandResult]:
    """후속 명령을 순서대로 실행하고 실패하면 거기서 멈춤"""
    results: list[CommandResult] = []
    for spec in followups:
        res = run_command(spec, root, env)
        results.append(res)
        if res.failed:
            break
    return results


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


def rerun_specs(root: str, plan: check_rerun.RerunPlan, unit_flag: str) -> list[CommandSpec]:
    """실패 재확인 모드에서 실행할 명령. 실패한 정적 단계 명령과, 테스트 대상을 한 프로세스로 묶은 명령

    - 정적 단계는 전체 검사와 같은 명령을 그대로 다시 실행. 대상은 계획 단계에서 실행 가능한 라벨만 고름
    - 테스트는 실패 id와 모듈 폴백을 한 번에 넘겨 프로세스 하나로 끝냄(1~5초 목표)
    """
    known = {spec.label: spec for spec in static_step_specs(root)}
    specs = [known[label] for label in plan.step_labels]
    targets = list(plan.targets)
    if targets:
        specs.append(
            CommandSpec(
                label=RERUN_TEST_LABEL,
                command=shard_command(
                    venv_script(root, "python.exe"), targets, unit_flag, timeout_sec=RETRY_TIMEOUT_SEC
                ),
                timeout_sec=RETRY_TIMEOUT_SEC + SHARD_KILL_MARGIN_SEC,
                modules=plan.modules,
            )
        )
    return specs


def run_rerun(root: str, unit_flag: str, env: dict[str, str], last_path: pathlib.Path | None) -> int:
    """직전 실행에서 실패한 항목만 다시 확인하고 종료 코드를 반환

    - 중간 확인 모드라 검증 기록(`verified/`)과 간헐 실패 장부를 쓰지 않고, 실패 로그도 남기지 않음
    - 로그가 없거나 해석할 수 없거나 대상을 정하지 못한 실패가 있으면 추측하지 않고 실패로 끝냄
    """
    try:
        plan = check_rerun.load_plan(last_path)
    except check_rerun.RerunError as error:
        print(f"실패 항목 재확인 중단: {error}", flush=True)
        return 1
    _print_text(check_rerun.format_plan(plan))
    if plan.unresolved:
        return 1
    if plan.empty:
        return 0
    return _run_and_report(root, rerun_specs(root, plan, unit_flag), env, RERUN_LOG_NOTE, "재확인 대상")


def quick_specs(
    root: str,
    plan: check_quick.QuickPlan,
    unit_flag: str,
    test_shards: Sequence[Sequence[str]] | None = None,
) -> list[CommandSpec]:
    """빠른 검사 계획의 명령. 정적 단계 라벨은 전체 검사와 공유하고, 테스트는 샤드별 명령으로 나눔

    - BasedPyright는 변경한 `.py` 파일만 검사해 시간을 줄임
    - 테스트 모듈이 없으면 테스트 명령을 만들지 않음
    - 샤드가 하나면 기존 라벨을 유지하고, 여러 샤드면 1부터 번호를 붙임
    """
    python_exe = venv_script(root, "python.exe")
    ruff_label, pyright_label, hygiene_label = STATIC_STEP_LABELS
    known = {spec.label: spec for spec in static_step_specs(root)}
    specs = [known[ruff_label]]
    if plan.pyright_files:
        pyright = known[pyright_label]
        specs.append(replace(pyright, command=[*pyright.command, *plan.pyright_files]))
    specs.append(known[hygiene_label])
    if test_shards is None:
        shards: tuple[tuple[str, ...], ...] = (tuple(plan.test_modules),) if plan.test_modules else ()
    else:
        shards = tuple(tuple(shard) for shard in test_shards)
    total = len(shards)
    for index, shard in enumerate(shards, start=1):
        label = QUICK_TEST_LABEL if total == 1 else f"{QUICK_TEST_LABEL} {index}/{total}"
        specs.append(
            CommandSpec(
                label=label,
                command=shard_command(python_exe, list(shard), unit_flag),
                timeout_sec=SHARD_TIMEOUT_SEC + SHARD_KILL_MARGIN_SEC,
                modules=tuple(shard),
            )
        )
    return specs


def run_quick(root: str, unit_flag: str, env: dict[str, str]) -> int:
    """변경 파일 기준 빠른 검사만 실행하고 종료 코드를 반환

    - 계획은 `scripts/check_quick.py`가 만들고, 이 함수는 실행과 보고만 맡음
    - 타깃 테스트는 이전 시간 기록으로 샤드를 나눠 병렬 실행해 한 샤드의 제한 시간에 몰리지 않게 함
    - 워커 완료 게이트라 검증 기록(`verified/`), 간헐 실패 장부, 실패 로그를 남기지 않음
    - Git 조회가 실패하면 검사를 하나도 실행하지 않고 종료 코드 1로 끝나 조용히 통과하지 않음
    """
    try:
        changed = check_quick.changed_paths(root)
    except check_quick.QuickCheckError as error:
        print(f"빠른 검사 중단: {error}", flush=True)
        return 1
    plan = check_quick.quick_plan(pathlib.Path(root), changed)
    _print_text(check_quick.format_plan(plan))
    log_path = resolve_log_path(root)
    records = load_timings(log_path.parent / TIMINGS_FILE_NAME if log_path is not None else None)
    test_shards = check_quick.quick_test_shards(pathlib.Path(root), plan.test_modules, records)
    specs = quick_specs(root, plan, unit_flag, test_shards)
    return _run_and_report(root, specs, env, QUICK_LOG_NOTE, "빠른 검사", parallel_tail=len(test_shards))


def _run_and_report(
    root: str,
    specs: Sequence[CommandSpec],
    env: dict[str, str],
    log_note: str,
    summary_label: str,
    *,
    parallel_tail: int = 0,
) -> int:
    """명령을 순서대로 실행해 통과 출력과 실패 블록을 보여 주고 종료 코드를 반환. 기록은 남기지 않음

    - 실패한 명령이 있어도 나머지를 끝까지 실행해 한 번에 모든 실패를 보임
    - `parallel_tail`이 양수면 마지막 그 개수만큼은 병렬 실행하고 결과를 스펙 순서로 합침
    """
    started = time.monotonic()
    split = max(0, len(specs) - parallel_tail)
    results = [run_command(spec, root, env) for spec in specs[:split]]
    results.extend(_run_parallel(root, specs[split:], env, None))
    failed = [res for res in results if res.failed]
    for res in results:
        if res.failed:
            print(format_failure(res, log_note), flush=True)
        else:
            print(res.spec.label, flush=True)
            _print_text(res.output)
    print(
        f"{summary_label} {len(results)}개, {time.monotonic() - started:.1f}s, {'FAILED' if failed else 'OK'}",
        flush=True,
    )
    return 1 if failed else 0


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
    parser.add_argument(
        "--fail-fast",
        action="store_true",
        help="첫 실패에서 실행 중인 정적 검사와 테스트 샤드를 취소하고 남은 작업을 시작하지 않음",
    )
    parser.add_argument(
        "--rerun-failed",
        action="store_true",
        help="직전 실행 로그에서 실패한 정적 단계와 테스트만 다시 실행(검증 기록과 간헐 실패 장부 미기록)",
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="변경 파일 기준 빠른 검사(위생, Ruff, 변경 .py의 BasedPyright, 타깃 테스트)만 실행(검증 기록 미기록)",
    )
    return parser.parse_args(argv)


def _save_run(last_path: pathlib.Path | None, results: Sequence[CommandResult], total_sec: float) -> str:
    """실행 로그를 저장하고 실패 로그 위치 또는 저장하지 않은 사유를 반환"""
    failure_path = save_run_logs(last_path, results, total_sec, datetime.now())
    return str(failure_path) if failure_path is not None else "저장하지 않음(Git 저장소가 아님)"


def _select_results(results: Sequence[CommandResult], specs: Sequence[CommandSpec]) -> list[CommandResult]:
    """실행 결과에서 스펙 목록에 속한 것만 스펙 순서대로 고름. 게이트 실패나 취소로 실행되지 않은 스펙은 빠짐"""
    return [res for spec in specs for res in results if res.spec == spec]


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
    - Ruff 린트와 위생 검사는 샤드보다 먼저 끝내 실패를 몇 초 안에 보고하고, `--fail-fast`는 첫 실패에서 남은 작업을 취소
    - `--rerun-failed`는 직전 로그의 실패 대상만 실행하고 검증 기록과 간헐 실패 장부를 남기지 않음
    - `--quick`은 변경 파일 기준 경량 검사만 실행하고 검증 기록, 간헐 실패 장부, 실패 로그를 남기지 않음
    """
    args = _parse_args(argv)
    root: str = args.root
    unit_flag = "-v" if args.verbose else "-b"
    env = build_env(os.environ, quick=args.quick)
    started = time.monotonic()

    last_path = resolve_log_path(root)
    if args.flaky_report:
        record_flaky_failures(last_path, None, [])
        ledger = last_path.parent / LEDGER_FILE_NAME if last_path is not None else None
        events = read_events(ledger) if ledger is not None else []
        print(format_report(summarize(events)), flush=True)
        return 0
    # - 재확인 모드와 빠른 검사 모드는 자동 수정, 지문 조회, 전체 검사를 건너뛰고 선택한 대상만 실행
    if args.rerun_failed:
        return run_rerun(root, unit_flag, env, last_path)
    if args.quick:
        return run_quick(root, unit_flag, env)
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
    retry_result: CommandResult | None = None
    retried_ids: list[str] = []
    retried_modules: list[str] = []
    with tempfile.TemporaryDirectory() as parallel_dir:
        data_file = coverage_data_file(last_path, parallel_dir)
        run_env = {**env, COVERAGE_ENV: os.path.join(parallel_dir, COVERAGE_DATA_NAME)}
        followups = coverage_specs(root, parallel_dir, data_file)
        check_specs = [*step_specs, *shard_specs]
        results = run_all(root, check_specs, followups, run_env, fail_fast=args.fail_fast)
        step_results = _select_results(results, step_specs)
        shard_results = _select_results(results, shard_specs)
        steps_ok = not any(res.failed for res in step_results)
        failed_shards = [res for res in shard_results if res.failed]
        # - 통계/목록 검사 실패가 아니라 실제 테스트 실패일 때만, 정적 검사가 통과했을 때만 재실행
        # - `--fail-fast`는 첫 실패에서 멈추는 옵션이라 실패한 샤드를 다시 돌리지 않음
        if failed_shards and steps_ok and not args.no_retry and not args.fail_fast:
            retried_ids, retried_modules = retry_targets(failed_shards)
            targets = [*retried_ids, *retried_modules]
            if targets:
                retry_result = run_retry(root, targets, unit_flag, run_env)
                # - 재실행이 통과하면 실패한 테스트가 커버리지 데이터를 남겼으므로 지금 합치고 대응 검사를 함
                if not retry_result.failed:
                    results.extend(_run_followups(root, followups, run_env))
    coverage_results = _select_results(results, followups)
    total_sec = time.monotonic() - started

    log_results = [*results, *([retry_result] if retry_result is not None else [])]
    log_text = _save_run(last_path, log_results, total_sec)
    record_flaky_failures(last_path, fingerprint.tree if fingerprint is not None else None, log_results)
    # - 취소된 샤드는 측정을 마치지 못했으므로 다음 배분의 기록에 넣지 않음
    # - 큰 모듈을 클래스나 메서드 단위로 실행한 기록도 다음 배분에 쓰도록 계획된 단위 이름을 넘김
    planned_units = set(discover_test_modules(root))
    for spec in shard_specs:
        planned_units.update(spec.modules)
    save_timings(
        last_path,
        records,
        [res for res in shard_results if not res.cancelled],
        planned_units,
    )

    failed_step = next((res for res in step_results if res.failed), None)
    for res in step_results:
        if res is not failed_step:
            print(res.spec.label, flush=True)
            _print_text(res.output)
    cancelled = [res for res in results if res.cancelled]
    if cancelled:
        print(FAIL_FAST_CANCELLED_NOTICE, flush=True)
        _print_text("\n".join(f"  {res.spec.label}" for res in cancelled))
    if failed_step is not None:
        print(format_failure(failed_step, log_text), flush=True)
        return 1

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
    total = sum(int(match.group(1)) for res in shard_results for match in TEST_SUMMARY_RE.finditer(res.output))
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
            # - 지문 계산 뒤 검사 중에 파일이나 환경이 바뀌었으면 지금 트리는 검증되지 않았으므로 기록을 남기지 않음
            if current_fingerprint(root) == fingerprint:
                save_verified(verified_dir, fingerprint, total, datetime.now())
            else:
                print(MID_RUN_CHANGE_NOTICE, flush=True)
        else:
            print(SKIPPED_TEST_NOTICE, flush=True)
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



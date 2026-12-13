"""간헐 실패 재현 도구: 지정한 테스트 모듈을 여러 번 반복 실행하고, 선택하면 CPU 부하를 걸어 병렬 검사 상황을 흉내 냄

- 사용: `.venv/Scripts/python.exe scripts/flaky_repeat.py tests.gui.widgets.test_row_group_menu --times 50 --load 8`
- 실패는 테스트 이름별로 집계하고, 한 번이라도 실패와 통과가 섞이면 간헐 실패로 판정
- 부하 프로세스는 실행이 끝나면 PID로만 종료
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.flaky_ledger import failed_test_ids  # noqa: E402

DEFAULT_TIMES: int = 20
RUN_TIMEOUT_SEC: int = 300
LOAD_SCRIPT: str = "while True:\n    pass\n"


@dataclass
class RepeatSummary:
    """반복 실행 결과. 실행 횟수, 실패한 실행 횟수, 테스트별 실패 횟수"""

    runs: int = 0
    failed_runs: int = 0
    by_test: dict[str, int] = field(default_factory=lambda: {})

    @property
    def flaky(self) -> bool:
        """통과한 실행과 실패한 실행이 섞였는지"""
        return 0 < self.failed_runs < self.runs


def record_run(summary: RepeatSummary, returncode: int, output: str) -> None:
    """실행 한 번의 결과를 집계에 더함"""
    summary.runs += 1
    if returncode == 0:
        return
    summary.failed_runs += 1
    for test in failed_test_ids(output):
        summary.by_test[test] = summary.by_test.get(test, 0) + 1


def format_summary(summary: RepeatSummary) -> str:
    """집계를 판정과 테스트별 실패 횟수로 표시"""
    if summary.failed_runs == 0:
        verdict = "전부 통과"
    elif summary.flaky:
        verdict = "간헐 실패(통과와 실패가 섞임)"
    else:
        verdict = "매번 실패(간헐 실패가 아님)"
    lines = [f"{summary.runs}회 실행, 실패 {summary.failed_runs}회: {verdict}"]
    lines.extend(
        f"  {count}회  {test}" for test, count in sorted(summary.by_test.items(), key=lambda item: (-item[1], item[0]))
    )
    return "\n".join(lines)


def start_load(count: int) -> list[subprocess.Popen[bytes]]:
    """CPU를 계속 쓰는 부하 프로세스를 count개 띄움

    - 중간에 하나라도 실패하면 이미 띄운 프로세스를 정리한 뒤 예외를 다시 던짐
    """
    processes: list[subprocess.Popen[bytes]] = []
    try:
        for _ in range(count):
            processes.append(subprocess.Popen([sys.executable, "-c", LOAD_SCRIPT]))
    except BaseException:
        stop_load(processes)
        raise
    return processes


def stop_load(processes: Sequence[subprocess.Popen[bytes]]) -> None:
    """띄운 부하 프로세스만 종료"""
    for process in processes:
        process.kill()
    for process in processes:
        process.wait()


def run_once(targets: Sequence[str]) -> tuple[int, str]:
    """대상 모듈을 `unittest -b`로 한 번 실행하고 종료 코드와 출력을 반환"""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1"}
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "unittest", "-b", *targets],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=RUN_TIMEOUT_SEC,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 1, "제한 시간 초과"
    return completed.returncode, completed.stdout + completed.stderr


def positive_int(text: str) -> int:
    """argparse용 1 이상 정수 해석"""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("1 이상의 정수여야 합니다")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    """테스트 모듈을 반복 실행해 집계를 출력. 한 번이라도 실패하면 종료 코드 1"""
    parser = argparse.ArgumentParser(description="간헐 실패 재현용 반복 실행기")
    parser.add_argument("targets", nargs="+", help="점 경로 테스트 모듈 또는 클래스")
    parser.add_argument("--times", type=positive_int, default=DEFAULT_TIMES, help="반복 횟수")
    parser.add_argument("--load", type=int, default=0, help="함께 띄울 CPU 부하 프로세스 수")
    args = parser.parse_args(argv)
    summary = RepeatSummary()
    load = start_load(args.load)
    try:
        for _ in range(args.times):
            record_run(summary, *run_once(args.targets))
    finally:
        stop_load(load)
    print(format_summary(summary), flush=True)
    return 1 if summary.failed_runs else 0


if __name__ == "__main__":
    sys.exit(main())

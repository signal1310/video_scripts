"""화면 멈춤 순간에 앱 프로세스의 스레드별 스택과 GIL 보유 스레드를 py-spy로 떠 두는 수동 진단 도구

- 앱(개발자 모드)이 하트비트마다 갱신하는 파일의 수정 시각이 멈추면 화면 스레드가 못 도는 것으로 보고
  `py-spy dump --nonblocking`을 여러 번 떠서 파일로 남김(GIL을 쥔 스레드가 `active+gil`로 표시됨)
- 기본은 프로세스를 세우지 않는 `--nonblocking`(덤프 한 번 약 0.05초)이며, 네이티브 스택이 필요할 때만 `--native`를 줌
  (`--native`는 프로세스를 세우고 심볼을 읽느라 한 번에 30초 넘게 걸려 멈춤 자체를 늘린 적이 있음)
- 앱 안의 감시 스레드는 GIL이 막히면 같이 멈춰 이 일을 못 하므로 별도 프로세스로 돎
- 사용법
  1. 터미널 A: 환경 변수 `VIDEO_SCRIPTS_STALL_BEAT_FILE`에 임시 폴더 안의 파일 경로를 넣고 `python -m src`
  2. 터미널 B: `python scripts/stall_native_dump.py --beat-file <같은 경로> --out <덤프 폴더>`
  3. 인코딩을 돌린 뒤 덤프 폴더의 `stall-*.txt`를 확인
- py-spy는 `python -m pip install --user py-spy`로 설치하며, 앱 프로세스는 읽기 전용으로만 들여다봄
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import psutil

STALE_AFTER_SEC: float = 0.5
POLL_SEC: float = 0.1
DUMPS_PER_STALL: int = 6
DUMP_GAP_SEC: float = 0.3
DUMP_TIMEOUT_SEC: float = 30.0
APP_CMDLINE_TAIL: tuple[str, str] = ("-m", "src")


def find_app_pid() -> int | None:
    """`python -m src`로 뜬 앱 프로세스 번호. 여러 개면 가장 늦게 시작한 것"""
    found: list[tuple[float, int]] = []
    for proc in psutil.process_iter(["pid", "cmdline", "create_time"]):
        cmdline = proc.info["cmdline"] or []
        if len(cmdline) >= 3 and tuple(cmdline[-2:]) == APP_CMDLINE_TAIL and proc.info["pid"] != os.getpid():
            found.append((float(proc.info["create_time"]), int(proc.info["pid"])))
    return max(found)[1] if found else None


def find_py_spy() -> str | None:
    """PATH 또는 사용자 Python의 Scripts 폴더에서 py-spy 실행 파일을 찾음"""
    on_path = shutil.which("py-spy")
    if on_path:
        return on_path
    candidate = Path(sys.executable).parent / "Scripts" / "py-spy.exe"
    user_scripts = Path(os.environ.get("APPDATA", "")) / "Python" / f"Python{sys.version_info.major}{sys.version_info.minor}" / "Scripts" / "py-spy.exe"
    for path in (candidate, user_scripts):
        if path.exists():
            return str(path)
    return None


def beat_age(beat_file: Path, since: float = 0.0) -> float | None:
    """하트비트 파일이 마지막으로 갱신된 지 몇 초인지. 파일이 없거나 `since`(앱 시작 시각)보다 오래됐으면 None

    - 이전 실행이 남긴 낡은 파일을 멈춤으로 오인하지 않으려는 것
    """
    try:
        modified = beat_file.stat().st_mtime
    except OSError:
        return None
    return None if modified < since else time.time() - modified


def dump_once(py_spy: str, pid: int, *, native: bool = False) -> str:
    """py-spy 덤프 한 번. 실패하면 실패 사유를 문구로 돌려줌"""
    mode = ["--native"] if native else ["--nonblocking"]
    try:
        done = subprocess.run(
            [py_spy, "dump", *mode, "--pid", str(pid)],
            capture_output=True,
            text=True,
            timeout=DUMP_TIMEOUT_SEC,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"(덤프가 {DUMP_TIMEOUT_SEC:.0f}초 안에 끝나지 않음)"
    return done.stdout if done.returncode == 0 else f"(덤프 실패 {done.returncode}) {done.stderr.strip()}"


def watch(py_spy: str, pid: int, beat_file: Path, out_dir: Path, *, native: bool = False) -> None:
    """멈춤을 감지할 때마다 덤프를 파일로 남기고, 멈춤이 끝나면 길이를 한 줄 남김"""
    out_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    app_started = psutil.Process(pid).create_time()
    while psutil.pid_exists(pid):
        age = beat_age(beat_file, app_started)
        if age is None or age < STALE_AFTER_SEC:
            time.sleep(POLL_SEC)
            continue
        count += 1
        began = time.time() - age
        target = out_dir / f"stall-{datetime.now():%H%M%S}-{count:03d}.txt"
        print(f"[감지] 하트비트가 {age:.2f}초째 멈춤 -> {target.name}")
        with target.open("w", encoding="utf-8") as handle:
            for index in range(DUMPS_PER_STALL):
                taken = time.time() - began
                handle.write(f"===== 덤프 {index + 1}/{DUMPS_PER_STALL} (멈춤 시작 후 {taken:.2f}초)\n")
                handle.write(dump_once(py_spy, pid, native=native) + "\n")
                handle.flush()
                time.sleep(DUMP_GAP_SEC)
            while (current := beat_age(beat_file, app_started)) is not None and current >= STALE_AFTER_SEC and psutil.pid_exists(pid):
                time.sleep(POLL_SEC)
            handle.write(f"===== 멈춤 총 길이 약 {time.time() - began:.2f}초\n")
        print(f"[종료] 멈춤 약 {time.time() - began:.2f}초")
    print("앱이 종료되어 감시를 마칩니다.")


def main(argv: Sequence[str] | None = None) -> int:
    """명령줄을 읽어 앱을 찾고 감시를 시작"""
    parser = argparse.ArgumentParser(description="화면 멈춤 순간 네이티브 스택 덤프")
    parser.add_argument("--beat-file", required=True, type=Path, help="앱이 갱신하는 하트비트 파일")
    parser.add_argument("--out", required=True, type=Path, help="덤프를 쓸 폴더")
    parser.add_argument("--native", action="store_true", help="네이티브 스택까지 뜸(느리고 프로세스를 세움)")
    parser.add_argument("--pid", type=int, default=None, help="앱 프로세스 번호(기본: `python -m src` 자동 탐색)")
    args = parser.parse_args(argv)
    py_spy = find_py_spy()
    if py_spy is None:
        print("py-spy를 찾지 못했습니다: python -m pip install --user py-spy", file=sys.stderr)
        return 2
    print("앱 프로세스를 기다리는 중...")
    pid = args.pid
    while pid is None:
        pid = find_app_pid()
        if pid is None:
            time.sleep(1.0)
    print(f"감시 시작: pid={pid}")
    watch(py_spy, pid, args.beat_file, args.out, native=args.native)
    return 0


if __name__ == "__main__":
    sys.exit(main())

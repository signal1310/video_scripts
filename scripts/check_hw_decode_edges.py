"""전후 비교 재생의 하단 줄 복제(깨짐) 확인: 디코더 방식별 같은 미디어 시각 비교

- `_ref` 클립은 받은 경로에서 읽기만 하고, 디코딩은 Qt 멀티미디어 재생기 그대로 씀
- 각 디코더 모드(`none`, `d3d11va`, `d3d12va`)에서 같은 미디어 시각의 프레임을 받아
  아래쪽 몇 줄이 바로 위 줄과 바이트까지 같아지는지(세로 복제) 세고, 모드 사이 차이를 잼
- 회전 표본(코딩 3840x2160, 표시 2160x3840)과 활성 화면이 잘린 4K 표본을 대상으로 함
- 사용 예: python scripts/check_hw_decode_edges.py --ref-dir <클립 폴더>
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import io
import itertools
import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

os.environ["QT_QPA_PLATFORM"] = "windows"

from PyQt6.QtCore import QCoreApplication, QEventLoop, QTimer, QUrl  # noqa: E402
from PyQt6.QtGui import QImage  # noqa: E402
from PyQt6.QtMultimedia import QMediaPlayer, QVideoFrame, QVideoSink  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

MULTIMEDIA_HW_DECODE_ENV_KEY: str = "QT_FFMPEG_DECODING_HW_DEVICE_TYPES"
EDGE_ROWS: int = 8
SEEK_TIMES_SEC: tuple[float, ...] = (1.0, 2.0, 3.0, 4.0)
FRAME_WAIT_SEC: float = 6.0
DEFAULT_MODES: tuple[str, ...] = ("none", "d3d11va", "d3d12va")
# - Windows PowerShell 5.1이 파이프 글자를 디코딩하는 콘솔 입력 코드 페이지(UTF-8)
WINDOWS_UTF8_CODE_PAGE: int = 65001


@dataclass(slots=True)
class FrameFingerprint:
    """프레임 한 장의 아래쪽 줄 지문"""

    width: int
    height: int
    row_means: list[float]
    duplicate_rows: int
    edge_crc: str = ""


@dataclass(slots=True)
class ModeResult:
    """한 디코더 모드의 프레임 지문과 실제 픽셀 형식"""

    mode: str
    env_value: str
    pixels: dict[str, int] = field(default_factory=dict)
    frames: dict[str, FrameFingerprint] = field(default_factory=dict)
    logs: list[str] = field(default_factory=list)


def row_mean(data: bytes) -> float:
    """한 줄 바이트의 평균값"""
    return sum(data) / max(len(data), 1)


def fingerprint(image: QImage) -> FrameFingerprint:
    """아래쪽 `EDGE_ROWS`줄의 평균값과 이웃 줄과 바이트까지 같은 줄 수를 셈

    - 하드웨어 디코더가 아래 줄을 세로로 복제하던 증상은 이웃한 두 줄이 바이트까지 같아짐
    - 평균값만 보면 자연스러운 단색 줄과 구분되지 않으므로 같은 줄 수도 함께 남김
    """
    converted = image.convertToFormat(QImage.Format.Format_RGB32)
    height = converted.height()
    bytes_per_line = converted.bytesPerLine()
    pointer = converted.constBits()
    if pointer is None:
        return FrameFingerprint(width=converted.width(), height=height, row_means=[], duplicate_rows=0)
    raw = bytes(pointer.asstring(converted.sizeInBytes()))
    start = max(height - EDGE_ROWS - 1, 0)
    rows = [raw[index * bytes_per_line : (index + 1) * bytes_per_line] for index in range(start, height)]
    means = [row_mean(row) for row in rows]
    duplicates = sum(1 for previous, current in itertools.pairwise(rows) if previous == current)
    return FrameFingerprint(
        width=converted.width(),
        height=height,
        row_means=means,
        duplicate_rows=duplicates,
        edge_crc=hashlib.sha1(b"".join(rows)).hexdigest()[:16],
    )


def grab_frames(path: Path, times: tuple[float, ...], result: ModeResult) -> None:
    """재생 중에 목표 시각마다 첫 프레임 지문을 모음

    - 시크-정지 경로는 이 Qt 빌드에서 하드웨어 디코더를 쓰지 않아(픽셀 형식이 소프트웨어로 나옴)
      재생 중 프레임만 모음. 그래야 세 디코더 모드의 실제 출력을 비교하게 됨
    - 지문은 프레임 시작 시각으로 키를 잡아 모드 사이에 같은 프레임끼리 비교
    """
    player = QMediaPlayer()
    sink = QVideoSink()
    player.setVideoOutput(sink)
    targets = [int(value * 1_000_000) for value in times]
    labels = [f"{value:g}s" for value in times]
    loop = QEventLoop()
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)

    def on_frame(frame: QVideoFrame) -> None:
        if not frame.isValid() or not targets:
            return
        start_us = frame.startTime()
        if start_us < 0 or start_us < targets[0]:
            return
        image = frame.toImage()
        if image.isNull():
            return
        key = labels.pop(0)
        result.frames[key] = fingerprint(image)
        pixel = str(frame.pixelFormat())
        result.pixels[pixel] = result.pixels.get(pixel, 0) + 1
        result.logs.append(f"{key}: {pixel} (프레임 시작 {start_us / 1e6:.3f}초)")
        targets.pop(0)
        if not targets and loop.isRunning():
            loop.quit()

    sink.videoFrameChanged.connect(on_frame)
    player.setSource(QUrl.fromLocalFile(str(path)))
    player.play()
    deadline.start(int((max(times) + FRAME_WAIT_SEC) * 1000))
    loop.exec()
    deadline.stop()
    player.stop()
    sink.videoFrameChanged.disconnect(on_frame)
    player.setSource(QUrl())
    QApplication.processEvents()
    player.deleteLater()
    sink.deleteLater()
    QCoreApplication.sendPostedEvents()
    QApplication.processEvents()


def run_mode(clip: Path, mode: str) -> ModeResult:
    """현재 프로세스 안에서 한 디코더 모드로 지문을 모음(자식 프로세스 전용)

    - Qt FFmpeg 플러그인은 첫 재생기에서 정한 하드웨어 장치 종류를 프로세스 수명 동안 그대로
      쓰므로, 모드마다 프로세스를 새로 띄워야 환경 변수 변경이 반영됨. 제품도 Qt를 띄우기 전에
      같은 환경 변수를 정하므로 이 방식이 제품 경로와 같음
    """
    result = ModeResult(mode=mode, env_value=os.environ.get(MULTIMEDIA_HW_DECODE_ENV_KEY, ""))
    grab_frames(clip, SEEK_TIMES_SEC, result)
    return result


def mode_payload(result: ModeResult) -> dict[str, object]:
    """자식 프로세스가 부모에 넘길 한 모드 결과(지문은 평균값과 같은 줄 수만)"""
    return {
        "env_value": result.env_value,
        "pixels": result.pixels,
        "frames": {
            key: {
                "width": value.width,
                "height": value.height,
                "rows": value.row_means,
                "duplicate_rows": value.duplicate_rows,
                "edge_crc": value.edge_crc,
            }
            for key, value in result.frames.items()
        },
        "logs": result.logs,
    }


def select_edge_clips(ref_dir: Path, prefix: str) -> list[Path]:
    """하단 깨짐 확인 대상: 회전 표본과 활성 화면이 잘린 4K 표본(접두사로 고름)"""
    wanted = (prefix,) if prefix else ("video10", "video5")
    found: list[Path] = []
    for name in wanted:
        candidates = sorted(path for path in ref_dir.iterdir() if path.is_file() and path.name.startswith(name))
        if candidates:
            found.append(candidates[0])
    return found


def print_rows(clip: Path, results: list[dict[str, object]]) -> None:
    """모드별 지문과 기준(소프트웨어) 대비 아래쪽 줄 차이를 표로 출력"""

    def pixels_of(payload: dict[str, object]) -> str:
        raw = payload.get("pixels")
        if not isinstance(raw, dict) or not raw:
            return "-"
        return ", ".join(f"{name} {count}" for name, count in sorted((str(k), v) for k, v in raw.items()))

    def frames_of(payload: dict[str, object]) -> dict[str, dict[str, object]]:
        raw = payload.get("frames")
        if not isinstance(raw, dict):
            return {}
        return {str(key): value for key, value in raw.items() if isinstance(value, dict)}

    print()
    print(f"### {clip.name}")
    print("| 모드 | 픽셀 형식 | 시각 | 아래 줄 지문 |")
    print("| :--- | :--- | :--- | :--- |")
    for item in results:
        mode = str(item["mode"])
        payload = item["payload"]
        assert isinstance(payload, dict)
        pixels = pixels_of(payload)
        frames = frames_of(payload)
        if not frames:
            print(f"| {mode} | {pixels} | - | 프레임을 받지 못함 |")
        for key, value in sorted(frames.items()):
            rows = value.get("rows") or []
            means = ", ".join(f"{float(row):.1f}" for row in rows) if isinstance(rows, list) else ""
            size = f"{value.get('width')}x{value.get('height')}"
            print(
                f"| {mode} | {pixels} | {key} | {size} 아래 {len(rows) if isinstance(rows, list) else 0}줄 "
                f"평균 [{means}], 이웃 줄과 같은 줄 {value.get('duplicate_rows')} |"
            )
    print()
    edge = edge_matrix(results, frames_of)
    if not edge:
        return
    header = " | ".join(str(item["mode"]) for item in results)
    print(f"| 시각 | {header} |")
    print("| :--- | " + " | ".join(":---:" for _ in results) + " |")
    for key, cells in edge.items():
        print(f"| {key} | " + " | ".join(cells) + " |")
    print()
    print(f"기준(none) 대비 아래쪽 줄 평균 절대 차이({EDGE_ROWS}줄, 0~255)", flush=True)


def edge_matrix(
    results: list[dict[str, object]],
    frames_of: Callable[[dict[str, object]], dict[str, dict[str, object]]],
) -> dict[str, list[str]]:
    """기준 모드(none) 대비 각 모드의 아래 줄 평균 절대 차이를 시각별로 만듦"""
    baseline = next((item for item in results if item["mode"] == "none"), None)
    if baseline is None:
        return {}
    payload = baseline["payload"]
    if not isinstance(payload, dict):
        return {}
    base_frames = frames_of(payload)
    if not base_frames:
        return {}
    matrix: dict[str, list[str]] = {}
    for key in sorted(base_frames):
        cells: list[str] = []
        for item in results:
            other = item["payload"]
            frames = frames_of(other) if isinstance(other, dict) else {}
            if key not in frames:
                cells.append("-")
            elif item is baseline:
                cells.append("0.00")
            else:
                cells.append(f"{row_diff(base_frames[key], frames[key]):.2f}")
        matrix[key] = cells
    return matrix


def row_diff(left: dict[str, object], right: dict[str, object]) -> float:
    """두 지문 행 평균 목록의 평균 절대 차이"""
    left_rows = left.get("rows")
    right_rows = right.get("rows")
    if not isinstance(left_rows, list) or not isinstance(right_rows, list) or len(left_rows) != len(right_rows):
        return -1.0
    diffs = [abs(float(a) - float(b)) for a, b in zip(left_rows, right_rows, strict=False)]
    return sum(diffs) / max(len(diffs), 1)


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점

    - 모드마다 자식 프로세스를 새로 띄워 하드웨어 장치 종류가 고정되는 문제를 피함
    - 자식은 `--mode`로 자기 한 모드만 재고 JSON을 표준 출력으로 돌려줌
    """
    parser = argparse.ArgumentParser(description="전후 비교 재생 디코더별 하단 줄 복제 확인")
    parser.add_argument("--ref-dir", type=Path, required=True, help="클립 폴더(읽기만 함)")
    parser.add_argument("--modes", default=",".join(DEFAULT_MODES), help="쉼표 구분 디코더 모드")
    parser.add_argument("--clip", default="", help="클립 접두사(비우면 회전 표본과 4K 표본)")
    parser.add_argument("--json", type=Path, default=None, help="결과 JSON 저장 경로")
    parser.add_argument("--mode", default="", help="자식 프로세스용: 이 한 모드만 측정")
    args = parser.parse_args(argv)
    if not args.ref_dir.is_dir():
        raise SystemExit(f"클립 폴더가 없습니다: {args.ref_dir}")
    clips = select_edge_clips(args.ref_dir, args.clip)
    if not clips:
        raise SystemExit("대상 클립을 찾지 못했습니다")
    modes = tuple(part.strip() for part in args.modes.split(",") if part.strip())
    if args.mode:
        return child_run(args.mode, clips)
    report: dict[str, dict[str, object]] = {}
    for clip in clips:
        results = [spawn_mode(clip, mode) for mode in modes]
        report[clip.name] = {str(result["mode"]): result["payload"] for result in results}
        print_rows(clip, results)
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def child_run(mode: str, clips: list[Path]) -> int:
    """자식 프로세스: 이 모드로 모든 대상 클립을 재고 결과를 JSON으로 출력"""
    payload: dict[str, object] = {}
    for clip in clips:
        payload[clip.name] = mode_payload(run_mode(clip, mode))
    print(json.dumps({"mode": mode, "clips": payload}, ensure_ascii=False), flush=True)
    return 0


def spawn_mode(clip: Path, mode: str) -> dict[str, object]:
    """모드마다 새 프로세스를 띄워 결과 JSON을 받음

    - 자식 환경 변수는 제품과 같은 이름(`QT_FFMPEG_DECODING_HW_DEVICE_TYPES`)으로 넘김
    """
    command = [
        sys.executable,
        "-X",
        "utf8",
        str(Path(__file__).resolve()),
        "--ref-dir",
        str(clip.parent),
        "--clip",
        clip.name,
        "--mode",
        mode,
    ]
    environment = dict(os.environ)
    environment[MULTIMEDIA_HW_DECODE_ENV_KEY] = mode
    completed = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        env=environment,
    )
    stdout = completed.stdout.decode("utf-8", errors="replace")
    print(f"모드 {mode} 자식 종료 코드 {completed.returncode}", flush=True)
    return parse_child(mode, stdout)


def parse_child(mode: str, stdout: str) -> dict[str, object]:
    """자식 표준 출력의 마지막 JSON 줄을 파싱. 실패하면 빈 결과"""
    for line in reversed(stdout.splitlines()):
        text = line.strip()
        if not text.startswith("{"):
            continue
        raw = json.loads(text)
        if isinstance(raw, dict):
            clips = raw.get("clips")
            first = next(iter(clips.values())) if isinstance(clips, dict) and clips else {}
            return {"mode": mode, "payload": first}
    return {"mode": mode, "payload": {}}


if __name__ == "__main__":
    # - 파이썬 표준 출력을 UTF-8로 바꿔도 Windows PowerShell 5.1은 파이프 글자를 콘솔 코드 페이지로 다시 디코딩해
    #   결과 줄이 깨지므로 파이프로 넘길 때만 콘솔 입력 코드 페이지도 UTF-8로 맞춤(터미널 출력은 건드리지 않음)
    if not sys.stdout.isatty() and sys.platform == "win32":
        ctypes.windll.kernel32.SetConsoleCP(ctypes.c_uint(WINDOWS_UTF8_CODE_PAGE))
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
    _app = QApplication.instance() or QApplication([])
    _code = main()
    _app.quit()
    sys.exit(_code)

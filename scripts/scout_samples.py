"""표본 탐색 도구: 읽기 전용 폴더의 영상 속성을 해시 이름으로만 기록하고 부족한 표본 유형을 요약

- 대상 폴더는 읽기만 함(폴더 순회와 ffprobe 읽기). 쓰기, 삭제, 이동, 이름 변경을 하지 않음
- 출력 폴더가 대상 폴더 안이면 실행을 거부하고, 심볼릭 링크와 재분석 지점은 따라가지 않음
- 화면과 결과 파일(records.jsonl, summary.txt)에는 파일명과 경로를 쓰지 않고 16자 해시만 씀
- 해시는 대상 폴더 기준 상대 경로(슬래시 구분)의 SHA-256 앞 16자라 같은 경로면 다시 계산해도 같음
- 해시와 상대 경로의 대응은 출력 폴더의 map.private.jsonl 한 곳에만 남고, resolve 명령이 해시로 조회
- 명령: scan(속성 수집, 중단 후 이어서 실행 가능), retag(저장된 속성으로 꼬리표 재계산), measure(키프레임 간격과 moov 위치 측정), organize(복사 폴더를 하위 폴더로 나눔), place(다른 폴더의 파일을 복사 폴더 안에 이름 그대로 넣음), summary(유형별 개수와 대표 해시), resolve(해시를 경로로 되돌림),
  copy(선택한 표본을 다른 폴더에 `<해시><확장자>` 이름으로 복사, 기본은 계획만 표시)
- 감사 훅(sys.addaudithook)이 대상 폴더 안의 쓰기 열기, 삭제, 이름 변경, 속성 변경과 허용 밖 외부 프로세스 실행을 막음
- 훅은 이 프로세스 안의 파이썬 동작만 막으며, 지정한 ffprobe 프로세스의 동작은 고정 인자(읽기 전용 입력)에 기댐
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.core.analysis.frame_analysis import (  # noqa: E402
    VR_ASPECT_RATIO_MAX,
    VR_ASPECT_RATIO_MIN,
    VR_MIN_LONG_SIDE,
)

HASH_LENGTH: int = 16
BYTES_PER_MB: int = 1024 * 1024
COPY_CHUNK_BYTES: int = 1024 * 1024
# - 복사 합계 대비 대상 드라이브에 남겨야 하는 여유 배율
COPY_FREE_SPACE_MARGIN: float = 1.05
PROBE_TIMEOUT_SEC: float = 60.0
PROGRESS_EVERY: int = 50
REPARSE_POINT_ATTRIBUTE: int = 0x400
VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp4", ".mkv", ".avi", ".wmv", ".mov", ".webm", ".flv", ".ts", ".m2ts", ".mts", ".3gp", ".mpg", ".mpeg", ".m4v", ".ogv", ".vob"}
)
SKIP_DIR_NAMES: frozenset[str] = frozenset({"$recycle.bin", "system volume information"})
RECORDS_NAME: str = "records.jsonl"
MAP_NAME: str = "map.private.jsonl"
META_NAME: str = "scan_meta.private.json"
SUMMARY_NAME: str = "summary.txt"

# - 선별용 구분이며 화질 판정 기준이 아님. 화소당 비트(비트레이트 / (면적 x FPS))로 낮음, 높음만 가름
BPP_LOW_MAX: float = 0.05
BPP_HIGH_MIN: float = 0.20
# - 평균 프레임률과 기본 프레임률이 이 비율 넘게 다르면 가변 프레임으로 봄
VFR_RATIO_TOLERANCE: float = 0.02
RESOLUTION_LONG_SIDE_LIMITS: tuple[tuple[int, str], ...] = (
    (854, "480p"),
    (1280, "720p"),
    (1920, "1080p"),
    (2560, "1440p"),
    (3840, "2160p"),
)
ABOVE_4K_LABEL: str = "above_4k"
# - 길이 구간(초 상한, 꼬리표 이름). 길이에 의존하는 분석(여러 지점 표본, 시간 예산, 챕터)의 표본 구분용
DURATION_LIMITS: tuple[tuple[float, str], ...] = (
    (120.0, "len_2min_under"),
    (600.0, "len_2_10min"),
    (1800.0, "len_10_30min"),
    (3600.0, "len_30_60min"),
    (7200.0, "len_1_2h"),
)
DURATION_OVER_LABEL: str = "len_2h_over"
# - 판정 정책의 키프레임 초과 기본 간격(초). 측정한 최대 간격이 이보다 크면 초과
KEYFRAME_EXCEEDED_SEC: float = 2.2
# - 키프레임 간격을 읽는 앞쪽 구간(초). 패킷 머리만 읽고 디코딩하지 않음
KEYFRAME_SCAN_WINDOW_SEC: int = 600
MP4_FAMILY_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".m4v", ".mov"})
MP4_BOX_SCAN_LIMIT: int = 64
ORGANIZE_LONG_SEC: float = 120.0
ORGANIZE_MODERN_CODECS: frozenset[str] = frozenset({"h264", "hevc"})
RARE_CODECS: frozenset[str] = frozenset(
    {"av1", "vp9", "vp8", "mpeg2video", "wmv3", "vc1", "flv1", "theora", "mjpeg", "prores", "dnxhd"}
)
WANTED_QUALITY_RESOLUTIONS: tuple[str, ...] = ("480p", "720p", "1080p", "1440p", "2160p")
WANTED_TAGS: tuple[str, ...] = (
    "vr_metadata",
    "aspect_2to1_wide",
    "bit_depth_10",
    "vfr",
    "multi_audio",
    "subtitle",
    "attachment",
    "cover",
    "chapters",
    *(f"quality_{level}_{res}" for level in ("low", "high") for res in WANTED_QUALITY_RESOLUTIONS),
    *(f"codec_{name}" for name in sorted(RARE_CODECS)),
    *(f"container_{name}" for name in ("webm", "mov", "flv", "ts", "3gp")),
    *(label for _, label in DURATION_LIMITS),
    DURATION_OVER_LABEL,
    "hdr_hdr10",
    "hdr_hdr10plus",
    "hdr_hlg",
    "hdr_dovi",
    "rotated",
    "interlaced",
    "kf_exceeded",
    "moov_first",
    "moov_last",
)


class ReadOnlyViolation(RuntimeError):
    """보호 폴더 안에서 쓰기 계열 동작이 시도됨(OSError가 아니라 순회 중 예외 처리에 삼켜지지 않음)"""


# - 감사 이벤트 이름 -> 보호 폴더인지 검사할 인자 위치. 읽는 쪽 인자(복사 원본)는 제외
_PATH_ARG_EVENTS: dict[str, tuple[int, ...]] = {
    "os.remove": (0,),
    "os.rmdir": (0,),
    "os.mkdir": (0,),
    "os.rename": (0, 1),
    "os.truncate": (0,),
    "os.chmod": (0,),
    "os.chown": (0,),
    "os.utime": (0,),
    "os.symlink": (1,),
    "os.link": (0, 1),
    "os.mkfifo": (0,),
    "os.mknod": (0,),
    "shutil.copyfile": (1,),
    "shutil.copymode": (1,),
    "shutil.copystat": (1,),
    "shutil.copytree": (1,),
    "shutil.move": (0, 1),
    "shutil.rmtree": (0,),
    "shutil.chown": (0,),
}
_FORBIDDEN_EVENTS: frozenset[str] = frozenset({"os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile"})
_WRITE_OPEN_FLAGS: int = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_protected_roots: list[str] = []
_write_exempt_dirs: list[str] = []
_allowed_command_prefixes: list[str] = []
_hook_installed: bool = False


def _normalize(path: object) -> str | None:
    """감사 이벤트 인자를 비교용 절대 경로로 바꿈(파일 기술자나 해석 불가는 None)"""
    if path is None or isinstance(path, int):
        return None
    try:
        text = os.fsdecode(path)  # pyright: ignore[reportArgumentType]
    except TypeError:
        return None
    return os.path.normcase(os.path.realpath(text))


def _is_protected(path: object) -> bool:
    normalized = _normalize(path)
    if normalized is None:
        return False
    if any(normalized == exempt or normalized.startswith(exempt + os.sep) for exempt in _write_exempt_dirs):
        return False
    return any(normalized == root or normalized.startswith(root + os.sep) for root in _protected_roots)


def _audit(event: str, args: tuple[Any, ...]) -> None:
    """보호 폴더 안의 쓰기 계열 동작과 허용 밖 외부 프로세스 실행을 막음"""
    if not _protected_roots:
        return
    if event == "open":
        mode, flags = args[1], args[2]
        writes = (isinstance(mode, str) and any(char in mode for char in "wax+")) or (
            isinstance(flags, int) and bool(flags & _WRITE_OPEN_FLAGS)
        )
        if writes and _is_protected(args[0]):
            raise ReadOnlyViolation(event)
    elif event in _PATH_ARG_EVENTS:
        if any(index < len(args) and _is_protected(args[index]) for index in _PATH_ARG_EVENTS[event]):
            raise ReadOnlyViolation(event)
    elif event in _FORBIDDEN_EVENTS:
        raise ReadOnlyViolation(event)
    elif event == "subprocess.Popen":
        raw = args[1]
        command = raw if isinstance(raw, str) else subprocess.list2cmdline([str(part) for part in raw])
        if not any(command.startswith(prefix) for prefix in _allowed_command_prefixes):
            raise ReadOnlyViolation(event)


def activate_read_only_guard(root: Path, ffprobe: str | None = None) -> None:
    """대상 폴더를 보호 목록에 올리고 감사 훅을 설치(한 번 설치하면 프로세스가 끝날 때까지 유지)

    - 보호 폴더 안의 쓰기 열기, 삭제, 이름 변경, 속성 변경 등은 ReadOnlyViolation으로 막음
    - 외부 프로세스는 지정한 ffprobe 실행만 허용. 그 인자는 이 모듈이 고정해 읽기 전용 입력만 줌
    """
    global _hook_installed
    protected = _normalize(root)
    if protected is not None:
        _protected_roots.append(protected.rstrip(os.sep))
    if ffprobe:
        _allowed_command_prefixes.append(subprocess.list2cmdline([ffprobe]))
    if not _hook_installed:
        sys.addaudithook(_audit)
        _hook_installed = True


def allow_writes_inside(folder: Path) -> None:
    """보호 폴더 안에서도 이 폴더 하나(와 그 아래)에만 쓰기를 허용(복사 폴더 전용 예외)"""
    normalized = _normalize(folder)
    if normalized is not None:
        _write_exempt_dirs.append(normalized.rstrip(os.sep))


def deactivate_read_only_guard() -> None:
    """보호 목록과 허용 프로세스를 비움(테스트 정리용. 설치한 훅은 목록이 비면 아무것도 막지 않음)"""
    _protected_roots.clear()
    _write_exempt_dirs.clear()
    _allowed_command_prefixes.clear()


def relative_hash(rel_posix: str) -> str:
    """상대 경로(슬래시 구분)의 SHA-256 앞 16자"""
    return hashlib.sha256(rel_posix.encode("utf-8")).hexdigest()[:HASH_LENGTH]


def _is_reparse_point(entry: os.DirEntry[str]) -> bool:
    """윈도 정션 같은 재분석 지점 여부(순환 순회 방지)"""
    attributes: int = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    return bool(attributes & REPARSE_POINT_ATTRIBUTE)


def iter_video_files(root: Path, skipped: list[int]) -> Iterator[str]:
    """대상 폴더 아래 영상 확장자 파일의 상대 경로(슬래시 구분)를 내보냄

    - 목록 순회만 하고 읽지 못한 폴더나 항목은 이름 없이 개수만 skipped[0]에 더함
    """
    stack: list[str] = [str(root)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as scanner:
                entries = list(scanner)
        except OSError:
            skipped[0] += 1
            continue
        for entry in entries:
            try:
                if entry.is_symlink() or _is_reparse_point(entry):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.lower() not in SKIP_DIR_NAMES:
                        stack.append(entry.path)
                elif entry.is_file(follow_symlinks=False) and os.path.splitext(entry.name)[1].lower() in VIDEO_EXTENSIONS:
                    yield os.path.relpath(entry.path, root).replace(os.sep, "/")
            except OSError:
                skipped[0] += 1


def ensure_output_outside_root(root: Path, out_dir: Path) -> None:
    """출력 폴더가 대상 폴더와 같거나 그 안이면 실행을 거부"""
    resolved_root = root.resolve()
    resolved_out = out_dir.resolve()
    if resolved_out == resolved_root or resolved_root in resolved_out.parents:
        raise SystemExit("출력 폴더가 대상 폴더 안에 있어 중단합니다. 대상 폴더 밖을 지정해 주세요.")


def parse_rate(text: object) -> float:
    """`30000/1001` 또는 `25` 형태의 프레임률 문자열을 숫자로 바꿈(해석 불가는 0.0)"""
    if not isinstance(text, str):
        return 0.0
    numerator, _, denominator = text.partition("/")
    try:
        top = float(numerator)
        bottom = float(denominator) if denominator else 1.0
    except ValueError:
        return 0.0
    return top / bottom if bottom else 0.0


def bit_depth_of(stream: dict[str, Any]) -> int:
    """원시 비트 깊이 또는 화소 형식 이름에서 비트 깊이를 구함(모르면 8)"""
    raw = str(stream.get("bits_per_raw_sample", ""))
    if raw.isdigit():
        return int(raw)
    match = re.search(r"(?:p|yuv\w*?)(\d{2})(?:le|be)?$", str(stream.get("pix_fmt", "")))
    return int(match.group(1)) if match else 8


def resolution_label(width: int, height: int) -> str:
    """긴 변 기준 해상도 구분 이름"""
    long_side = max(width, height)
    for limit, label in RESOLUTION_LONG_SIDE_LIMITS:
        if long_side <= limit:
            return label
    return ABOVE_4K_LABEL


def _side_data_names(stream: dict[str, Any]) -> list[str]:
    """스트림 부가 데이터 종류 이름(소문자)"""
    entries: list[dict[str, Any]] = stream.get("side_data_list", [])
    return [str(entry.get("side_data_type", "")).lower() for entry in entries]


def _rotation_of(stream: dict[str, Any]) -> int:
    """화면 회전 각도(부가 데이터 우선, 없으면 rotate 태그)"""
    entries: list[dict[str, Any]] = stream.get("side_data_list", [])
    for entry in entries:
        if "rotation" in entry:
            return int(float(entry["rotation"]))
    tags: dict[str, Any] = stream.get("tags", {})
    rotate = str(tags.get("rotate", "0"))
    return int(rotate) if rotate.lstrip("-").isdigit() else 0


def hdr_kinds(stream: dict[str, Any]) -> list[str]:
    """HDR 종류 목록(hdr10, hdr10plus, hlg, dovi)"""
    names = _side_data_names(stream)
    kinds: list[str] = []
    transfer = stream.get("color_transfer")
    if transfer == "smpte2084":
        kinds.append("hdr10")
    elif transfer == "arib-std-b67":
        kinds.append("hlg")
    if any("2094-40" in name for name in names):
        kinds.append("hdr10plus")
    if any("dovi" in name or "dolby" in name for name in names):
        kinds.append("dovi")
    return kinds


def summarize_probe(data: dict[str, Any]) -> dict[str, Any] | None:
    """ffprobe 결과에서 분류에 쓰는 속성만 추림(경로와 파일명은 버림). 영상 스트림이 없으면 None"""
    streams: list[dict[str, Any]] = data.get("streams", [])
    videos = [s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]
    if not videos:
        return None
    video = videos[0]
    fmt: dict[str, Any] = data.get("format", {})
    width = int(video.get("width", 0))
    height = int(video.get("height", 0))
    fps = parse_rate(video.get("avg_frame_rate")) or parse_rate(video.get("r_frame_rate"))
    base_fps = parse_rate(video.get("r_frame_rate"))
    bitrate = float(fmt["bit_rate"]) if str(fmt.get("bit_rate", "")).isdigit() else 0.0
    area_rate = width * height * fps
    codec_types = Counter(str(s.get("codec_type")) for s in streams)
    cover = any(s.get("disposition", {}).get("attached_pic") for s in streams)
    return {
        "container": str(fmt.get("format_name", "")).split(",")[0],
        "codec": str(video.get("codec_name", "")),
        "profile": str(video.get("profile", "")),
        "pix_fmt": str(video.get("pix_fmt", "")),
        "bit_depth": bit_depth_of(video),
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "vfr": bool(fps and base_fps and abs(fps - base_fps) / base_fps > VFR_RATIO_TOLERANCE),
        "field_order": str(video.get("field_order", "")),
        "hdr": hdr_kinds(video),
        "rotation": _rotation_of(video),
        "vr_side_data": any("spherical" in name or "stereo" in name for name in _side_data_names(video)),
        "audio": codec_types["audio"],
        "subtitle": codec_types["subtitle"],
        "attachment": codec_types["attachment"],
        "chapters": len(data.get("chapters", [])),
        "cover": cover,
        "duration_sec": round(float(fmt.get("duration", 0.0) or 0.0), 1),
        "bitrate_kbps": round(bitrate / 1000.0),
        "bpp": round(bitrate / area_rate, 4) if area_rate else 0.0,
    }


def duration_label(seconds: float) -> str:
    """영상 길이 구간 꼬리표"""
    for limit, label in DURATION_LIMITS:
        if seconds <= limit:
            return label
    return DURATION_OVER_LABEL


def classify(attrs: dict[str, Any]) -> list[str]:
    """속성에서 표본 유형 꼬리표 목록을 만듦"""
    tags: list[str] = []
    width, height = int(attrs["width"]), int(attrs["height"])
    ratio = width / height if height else 0.0
    if attrs["vr_side_data"]:
        tags.append("vr_metadata")
    elif max(width, height) >= VR_MIN_LONG_SIDE and VR_ASPECT_RATIO_MIN <= ratio <= VR_ASPECT_RATIO_MAX:
        tags.append("aspect_2to1_wide")
    if attrs["bit_depth"] >= 10:
        tags.append("bit_depth_10")
    if attrs["vfr"]:
        tags.append("vfr")
    if attrs["audio"] >= 2:
        tags.append("multi_audio")
    for key in ("subtitle", "attachment", "chapters"):
        if attrs[key]:
            tags.append(key)
    if attrs["cover"]:
        tags.append("cover")
    bpp = float(attrs["bpp"])
    if bpp > 0:
        level = "low" if bpp < BPP_LOW_MAX else "high" if bpp >= BPP_HIGH_MIN else "mid"
        tags.append(f"quality_{level}_{resolution_label(width, height)}")
    tags.append(f"codec_{attrs['codec']}")
    # - ffprobe는 mp4, mov, 3gp를 한 이름으로 알리므로 확장자가 있으면 확장자로 구분
    ext = str(attrs.get("ext", "")).lstrip(".")
    tags.append(f"container_{ext or attrs['container']}")
    tags.append(duration_label(float(attrs.get("duration_sec", 0.0))))
    tags.extend(f"hdr_{kind}" for kind in attrs["hdr"])
    if attrs["rotation"]:
        tags.append("rotated")
    if attrs["field_order"] not in ("", "progressive", "unknown"):
        tags.append("interlaced")
    kf_max = attrs.get("kf_max_sec")
    if kf_max is not None:
        tags.append("kf_exceeded" if float(kf_max) > KEYFRAME_EXCEEDED_SEC else "kf_ok")
    if attrs.get("moov_first") is not None:
        tags.append("moov_first" if attrs["moov_first"] else "moov_last")
    tags.append(f"res_{resolution_label(width, height)}")
    tags.append(f"fps_{round(float(attrs['fps']))}")
    return tags


def probe_file(path: str, ffprobe: str) -> dict[str, Any] | None:
    """ffprobe를 읽기 전용으로 실행해 JSON을 얻음. 실패해도 경로와 오류 문구를 내보내지 않음"""
    command = [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", "-show_chapters", "-i", path]
    flags: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            command, capture_output=True, stdin=subprocess.DEVNULL, timeout=PROBE_TIMEOUT_SEC, check=False, creationflags=flags
        )
        if result.returncode != 0:
            return None
        parsed: dict[str, Any] = json.loads(result.stdout.decode("utf-8", errors="replace"))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return parsed


def build_record(root: Path, rel: str, ffprobe: str) -> dict[str, Any]:
    """한 파일의 기록(경로 없음). 읽기 실패와 영상 없음은 꼬리표로만 남김"""
    full = str(root / rel)
    record: dict[str, Any] = {"hash": relative_hash(rel), "ext": os.path.splitext(rel)[1].lower()}
    try:
        record["size_bytes"] = os.stat(full).st_size
    except OSError:
        record["size_bytes"] = 0
    data = probe_file(full, ffprobe)
    attrs = summarize_probe(data) if data is not None else None
    if attrs is None:
        record["tags"] = ["probe_failed" if data is None else "no_video_stream"]
        return record
    record.update(attrs)
    record["tags"] = classify({**attrs, "ext": record["ext"]})
    return record


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def cmd_scan(args: argparse.Namespace) -> int:
    """대상 폴더를 순회해 해시 대응표와 속성 기록을 이어서 채움"""
    root = Path(args.root)
    out_dir = Path(args.out)
    if not root.is_dir():
        raise SystemExit("대상 폴더를 찾을 수 없습니다.")
    ensure_output_outside_root(root, out_dir)
    activate_read_only_guard(root, args.ffprobe)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / META_NAME).write_text(json.dumps({"root": str(root)}, ensure_ascii=False), encoding="utf-8")
    skipped = [0]
    known: dict[str, str] = {row["hash"]: row["rel"] for row in _read_jsonl(out_dir / MAP_NAME)}
    new_map: list[dict[str, str]] = []
    for rel in iter_video_files(root, skipped):
        digest = relative_hash(rel)
        if digest in known and known[digest] != rel:
            raise SystemExit("해시 충돌이 발견되어 중단합니다.")
        if digest not in known:
            known[digest] = rel
            new_map.append({"hash": digest, "rel": rel})
    with (out_dir / MAP_NAME).open("a", encoding="utf-8") as map_file:
        for row in new_map:
            map_file.write(json.dumps(row, ensure_ascii=False) + "\n")
    done = {row["hash"] for row in _read_jsonl(out_dir / RECORDS_NAME)}
    pending = [rel for digest, rel in known.items() if digest not in done]
    print(f"영상 {len(known)}개 발견, 이미 기록 {len(done)}개, 이번에 읽을 것 {len(pending)}개, 읽지 못한 폴더/항목 {skipped[0]}개")
    pool_size: int = args.workers or os.cpu_count() or 1
    with (
        (out_dir / RECORDS_NAME).open("a", encoding="utf-8") as records_file,
        ThreadPoolExecutor(pool_size) as pool,
    ):
        futures = [pool.submit(build_record, root, rel, args.ffprobe) for rel in pending]
        for count, future in enumerate(as_completed(futures), start=1):
            records_file.write(json.dumps(future.result(), ensure_ascii=False) + "\n")
            records_file.flush()
            if count % PROGRESS_EVERY == 0:
                print(f"진행 {count}/{len(pending)}")
    print("수집 완료. summary 명령으로 요약을 확인하세요.")
    return 0


def pick_spread(rows: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    """크기순으로 정렬한 뒤 고르게 떨어진 대표 행을 고름"""
    ordered = sorted(rows, key=lambda row: int(row.get("size_bytes", 0)))
    if len(ordered) <= count:
        return ordered
    step = (len(ordered) - 1) / (count - 1) if count > 1 else 0
    return [ordered[round(index * step)] for index in range(count)]


def build_summary(records: Sequence[dict[str, Any]], need: int, per_tag: int) -> str:
    """유형별 개수와 대표 해시(경로 없음). 부족하거나 없는 유형을 먼저 보여 줌"""
    by_tag: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        for tag in record.get("tags", []):
            by_tag.setdefault(tag, []).append(record)
    lines = [f"기록 {len(records)}개, 목표 유형 {len(WANTED_TAGS)}개, 유형당 필요 {need}개 이상", ""]
    short = [tag for tag in WANTED_TAGS if len(by_tag.get(tag, [])) < need]
    lines.append(f"## 부족하거나 없는 유형 ({len(short)}개)")
    lines.extend(f"- {tag}: {len(by_tag.get(tag, []))}개" for tag in short)
    lines += ["", "## 유형별 대표 해시(크기순으로 고르게 선택)"]
    for tag in WANTED_TAGS:
        rows = by_tag.get(tag, [])
        if rows:
            lines.append(f"- {tag} ({len(rows)}개): " + ", ".join(row["hash"] for row in pick_spread(rows, per_tag)))
    others = sorted(tag for tag in by_tag if tag not in WANTED_TAGS)
    lines += ["", "## 그 밖의 유형 개수"]
    lines.extend(f"- {tag}: {len(by_tag[tag])}개" for tag in others)
    return "\n".join(lines) + "\n"


def protect_recorded_root(out_dir: Path) -> Path:
    """scan이 기록한 대상 폴더를 보호 목록에 올리고, 출력 폴더가 그 안이면 거부. 대상 폴더를 돌려줌"""
    meta_path = out_dir / META_NAME
    if not meta_path.exists():
        raise SystemExit("scan 기록이 없는 출력 폴더입니다.")
    root = Path(json.loads(meta_path.read_text(encoding="utf-8"))["root"])
    ensure_output_outside_root(root, out_dir)
    activate_read_only_guard(root)
    return root


def rewrite_records(out_dir: Path, updates: dict[str, dict[str, Any]]) -> int:
    """지정한 해시의 속성을 갱신하고 모든 기록의 꼬리표를 다시 계산해 records.jsonl을 교체

    - 새 파일에 쓴 뒤 바꿔 중간에 끊겨도 기존 기록이 남음
    """
    records = _read_jsonl(out_dir / RECORDS_NAME)
    for record in records:
        record.update(updates.get(record["hash"], {}))
        if "codec" in record:
            record["tags"] = classify(record)
    temp = out_dir / (RECORDS_NAME + ".new")
    temp.write_text("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records), encoding="utf-8")
    os.replace(temp, out_dir / RECORDS_NAME)
    return len(records)


def cmd_retag(args: argparse.Namespace) -> int:
    """저장된 속성으로 꼬리표를 다시 계산(대상 폴더는 열지 않음). 분류 규칙을 고친 뒤 재스캔 없이 반영"""
    out_dir = Path(args.out)
    protect_recorded_root(out_dir)
    print(f"꼬리표 다시 계산: {rewrite_records(out_dir, {})}개")
    return 0


def keyframe_gap_stats(flags_lines: Sequence[str]) -> tuple[float | None, float | None]:
    """ffprobe 패킷 줄(`pts_time,flags`)에서 키프레임 간격의 최대, 중앙값(초). 키프레임이 둘 미만이면 None"""
    times: list[float] = []
    for line in flags_lines:
        time_text, _, flags = line.partition(",")
        if "K" in flags:
            try:
                times.append(float(time_text))
            except ValueError:
                continue
    times.sort()
    gaps = sorted(b - a for a, b in itertools.pairwise(times))
    if not gaps:
        return None, None
    return round(gaps[-1], 3), round(gaps[len(gaps) // 2], 3)


def mp4_moov_first(path: Path) -> bool | None:
    """MP4 계열의 최상위 상자를 앞에서부터 읽어 moov가 mdat보다 앞인지 판정(해석 불가는 None)"""
    try:
        with path.open("rb") as handle:
            for _ in range(MP4_BOX_SCAN_LIMIT):
                header = handle.read(8)
                if len(header) < 8:
                    return None
                size, kind = int.from_bytes(header[:4], "big"), header[4:8]
                if kind == b"moov":
                    return True
                if kind == b"mdat":
                    return False
                skip = size - 8
                if size == 1:
                    skip = int.from_bytes(handle.read(8), "big") - 16
                if size == 0 or skip < 0:
                    return None
                handle.seek(skip, os.SEEK_CUR)
    except OSError:
        return None
    return None


def measure_file(path: Path, ffprobe: str) -> dict[str, Any]:
    """키프레임 간격(앞쪽 구간)과 moov 위치를 읽기 전용으로 측정"""
    command = [
        ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
        "-of", "csv=p=0", "-read_intervals", f"%+{KEYFRAME_SCAN_WINDOW_SEC}", "-i", str(path),
    ]  # fmt: skip
    flags: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    kf_max: float | None = None
    kf_median: float | None = None
    try:
        result = subprocess.run(
            command, capture_output=True, stdin=subprocess.DEVNULL, timeout=PROBE_TIMEOUT_SEC, check=False, creationflags=flags
        )
        if result.returncode == 0:
            kf_max, kf_median = keyframe_gap_stats(result.stdout.decode("utf-8", errors="replace").splitlines())
    except (OSError, subprocess.SubprocessError):
        pass
    moov = mp4_moov_first(path) if path.suffix.lower() in MP4_FAMILY_EXTENSIONS else None
    return {"kf_max_sec": kf_max, "kf_median_sec": kf_median, "moov_first": moov}


def cmd_measure(args: argparse.Namespace) -> int:
    """폴더 안(하위 포함)의 파일을 읽어 키프레임 간격과 moov 위치를 기록에 더함(`<해시><확장자>` 복사본 또는 scan한 폴더)"""
    out_dir = Path(args.out)
    root = protect_recorded_root(out_dir)
    activate_read_only_guard(root, args.ffprobe)
    known = {record["hash"] for record in _read_jsonl(out_dir / RECORDS_NAME)}
    targets: dict[str, Path] = {}
    for current, _dirs, names in os.walk(args.dir):
        for name in names:
            path = Path(current) / name
            # - 복사본은 `<해시><확장자>` 이름이고, scan한 폴더 자체는 상대 경로의 해시로 찾음
            digest = next((key for key in (path.stem, relative_hash(path.relative_to(args.dir).as_posix())) if key in known), None)
            if digest is not None:
                targets[digest] = path
    pool_size: int = args.workers or os.cpu_count() or 1
    results: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(pool_size) as pool:
        futures = {pool.submit(measure_file, path, args.ffprobe): digest for digest, path in targets.items()}
        for future in as_completed(futures):
            results[futures[future]] = future.result()
    total = rewrite_records(out_dir, results)
    exceeded = sum(1 for value in results.values() if (value["kf_max_sec"] or 0.0) > KEYFRAME_EXCEEDED_SEC)
    unread = sum(1 for value in results.values() if value["kf_max_sec"] is None)
    first = sum(1 for value in results.values() if value["moov_first"] is True)
    last = sum(1 for value in results.values() if value["moov_first"] is False)
    print(f"측정 {len(results)}개(기록 {total}개): 키프레임 초과 {exceeded}개, 간격 못 읽음 {unread}개, moov 앞 {first}개, moov 뒤 {last}개")
    return 0


def organize_group(record: dict[str, Any], nest_modern: bool = False) -> str:
    """복사 폴더를 나눌 하위 폴더 경로(길이와 코덱 기준, 슬래시 구분)

    - nest_modern이면 짧은 H.264/HEVC를 `코덱/해상도` 2단계 하위 폴더로 더 나눠 깊은 구조를 만듦
    """
    if float(record.get("duration_sec", 0.0)) > ORGANIZE_LONG_SEC:
        return "long_over_2min"
    if record.get("codec") not in ORGANIZE_MODERN_CODECS:
        return "short_other_codecs"
    if not nest_modern:
        return "short_h264_hevc"
    return f"short_h264_hevc/{record['codec']}/{resolution_label(int(record['width']), int(record['height']))}"


def cmd_place(args: argparse.Namespace) -> int:
    """다른 폴더의 파일 묶음을 원래 이름과 하위 구조 그대로 복사 폴더 안의 새 폴더에 넣음(기본은 계획만 표시)

    - 쓰기는 대상 폴더 바로 아래 복사 폴더 한 곳 안으로 한정하고, 기존 파일은 덮어쓰지 않음
    - 원본 폴더(--src)는 읽기만 하며 대상 폴더(scan 기준) 안에 있으면 거부
    """
    out_dir = Path(args.out)
    src_dir, dest_dir, copy_dir = Path(args.src), Path(args.dest), Path(args.within)
    root = protect_recorded_root(out_dir)
    resolved_root, resolved_copy, resolved_dest = root.resolve(), copy_dir.resolve(), dest_dir.resolve()
    if resolved_root in src_dir.resolve().parents or src_dir.resolve() == resolved_root:
        raise SystemExit("원본 폴더가 대상 폴더 안에 있어 중단합니다.")
    if resolved_copy.parent != resolved_root or resolved_copy not in resolved_dest.parents or not resolved_copy.is_dir():
        raise SystemExit("--dest는 대상 폴더 바로 아래 기존 복사 폴더(--within) 안의 새 경로여야 합니다.")
    if resolved_dest.exists() and any(resolved_dest.iterdir()):
        raise SystemExit("넣을 폴더가 이미 있고 비어 있지 않아 중단합니다.")
    allow_writes_inside(resolved_copy)
    files = [Path(current) / name for current, _dirs, names in os.walk(src_dir) for name in names]
    total = sum(path.stat().st_size for path in files)
    print(f"넣을 파일 {len(files)}개, 합계 {total / BYTES_PER_MB:,.1f}MB")
    if shutil.disk_usage(resolved_copy).free < total * COPY_FREE_SPACE_MARGIN:
        raise SystemExit("복사 대상 드라이브의 여유 공간이 부족합니다.")
    if not args.execute:
        print("계획만 표시했습니다. 실제로 넣으려면 --execute를 붙이세요.")
        return 0
    counts: Counter[str] = Counter()
    for path in files:
        target = resolved_dest / path.relative_to(src_dir)
        part = target.with_name(target.name + ".part")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                counts["exists"] += 1
                continue
            shutil.copyfile(path, part)
            if part.stat().st_size != path.stat().st_size:
                raise OSError("size mismatch")
            os.replace(part, target)
            counts["copied"] += 1
        except OSError:
            part.unlink(missing_ok=True)
            counts["failed"] += 1
    print("결과: " + ", ".join(f"{key} {value}" for key, value in sorted(counts.items())))
    return 0 if not counts["failed"] else 1


def cmd_organize(args: argparse.Namespace) -> int:
    """복사 폴더 바로 아래의 `<해시><확장자>` 파일을 하위 폴더로 나눔(하위 폴더 포함, 폴더 안에서만 이동, 기본은 계획만 표시)"""
    out_dir = Path(args.out)
    dest_dir = Path(args.dest)
    root = protect_recorded_root(out_dir)
    resolved_root, resolved_dest = root.resolve(), dest_dir.resolve()
    if resolved_root in resolved_dest.parents or resolved_dest == resolved_root:
        if not args.allow_dest_under_root or resolved_dest.parent != resolved_root:
            raise SystemExit("대상 폴더 안은 허용 옵션이 있고 바로 아래 폴더일 때만 정리할 수 있습니다.")
        allow_writes_inside(resolved_dest)
    if not resolved_dest.is_dir():
        raise SystemExit("정리할 폴더가 없습니다.")
    records = {record["hash"]: record for record in _read_jsonl(out_dir / RECORDS_NAME)}
    moves: list[tuple[Path, str]] = []
    for current, _dirs, names in os.walk(resolved_dest):
        for name in names:
            record = records.get(Path(name).stem)
            if record is None or Path(name).suffix != record["ext"]:
                continue
            group = organize_group(record, args.nest_modern)
            if Path(current).relative_to(resolved_dest).as_posix() != group:
                moves.append((Path(current) / name, group))
    counts = Counter(group for _path, group in moves)
    print("정리 계획: " + ", ".join(f"{group} {count}개" for group, count in sorted(counts.items())))
    if not args.execute:
        print("계획만 표시했습니다. 실제로 옮기려면 --execute를 붙이세요.")
        return 0
    moved = 0
    for path, group in moves:
        target_dir = resolved_dest / group
        target_dir.mkdir(parents=True, exist_ok=True)
        if not (target_dir / path.name).exists():
            os.replace(path, target_dir / path.name)
            moved += 1
    print(f"이동 {moved}개, 건너뜀 {len(moves) - moved}개")
    return 0


def cmd_summary(args: argparse.Namespace) -> int:
    """속성 기록을 요약해 화면과 summary.txt에 씀"""
    out_dir = Path(args.out)
    protect_recorded_root(out_dir)
    text = build_summary(_read_jsonl(out_dir / RECORDS_NAME), args.need, args.per_tag)
    (out_dir / SUMMARY_NAME).write_text(text, encoding="utf-8")
    print(text)
    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    """해시를 대상 폴더 기준 실제 경로로 되돌림(대응표만 읽고 대상 폴더는 열지 않음)"""
    out_dir = Path(args.out)
    root = protect_recorded_root(out_dir)
    mapping = {row["hash"]: row["rel"] for row in _read_jsonl(out_dir / MAP_NAME)}
    for digest in args.hashes:
        rel = mapping.get(digest)
        print(f"{digest}\t{root / rel if rel else '(없음)'}")
    return 0


def select_records(
    records: Sequence[dict[str, Any]], tags: Sequence[str], per_tag: int, hashes: Sequence[str], max_size_bytes: int
) -> tuple[list[dict[str, Any]], list[str]]:
    """꼬리표별 대표(크기순으로 고르게)와 지정 해시를 합쳐 중복 없이 고름. 기록에 없는 해시는 따로 돌려줌"""
    by_hash = {record["hash"]: record for record in records}
    chosen: dict[str, dict[str, Any]] = {}
    for tag in tags:
        tagged = [record for record in records if tag in record.get("tags", []) and _within_size(record, max_size_bytes)]
        for record in pick_spread(tagged, per_tag):
            chosen.setdefault(record["hash"], record)
    missing: list[str] = []
    for digest in hashes:
        record = by_hash.get(digest)
        if record is None:
            missing.append(digest)
        elif _within_size(record, max_size_bytes):
            chosen.setdefault(digest, record)
    return list(chosen.values()), missing


def _within_size(record: dict[str, Any], max_size_bytes: int) -> bool:
    return not max_size_bytes or int(record.get("size_bytes", 0)) <= max_size_bytes


def copy_one(source: Path, dest_dir: Path, record: dict[str, Any]) -> str:
    """원본을 읽기만 해 `<해시><확장자>`로 복사하고 결과 구분을 돌려줌(copied, exists, changed, failed)

    - 기존 파일은 덮어쓰지 않고, `.part`로 복사해 크기를 확인한 뒤에만 최종 이름으로 바꿈
    - 원본 크기가 기록과 다르면 바뀐 파일로 보고 복사하지 않음
    """
    final = dest_dir / f"{record['hash']}{record['ext']}"
    if final.exists():
        return "exists"
    try:
        size = source.stat().st_size
    except OSError:
        return "failed"
    if size != int(record.get("size_bytes", 0)):
        return "changed"
    part = final.with_name(final.name + ".part")
    try:
        with source.open("rb") as reader, part.open("xb") as writer:
            shutil.copyfileobj(reader, writer, COPY_CHUNK_BYTES)
        if part.stat().st_size != size:
            raise OSError("size mismatch")
        os.replace(part, final)
    except OSError:
        part.unlink(missing_ok=True)
        return "failed"
    return "copied"


def check_copy_destination(root: Path, dest_dir: Path, allow_under_root: bool) -> None:
    """복사 폴더가 대상 폴더 밖이거나, 허용 옵션이 있을 때 대상 폴더 바로 아래의 빈 새 폴더인지 검사

    - 예외를 허용해도 쓰기는 그 폴더 하나로 한정하고, 대상 폴더의 기존 파일과 폴더에는 쓰지 않음
    """
    resolved_root = root.resolve()
    resolved_dest = dest_dir.resolve()
    if resolved_dest != resolved_root and resolved_root not in resolved_dest.parents:
        return
    if not allow_under_root:
        ensure_output_outside_root(root, dest_dir)
    if resolved_dest.parent != resolved_root:
        raise SystemExit("대상 폴더 안에 복사하려면 바로 아래의 새 폴더 하나만 허용합니다.")
    if resolved_dest.exists() and (not resolved_dest.is_dir() or any(resolved_dest.iterdir())):
        raise SystemExit("복사 폴더가 이미 있고 비어 있지 않아 중단합니다.")
    allow_writes_inside(resolved_dest)


def read_hash_file(path: Path) -> list[str]:
    """텍스트 파일에서 16자 16진수 해시를 순서대로 읽음(중복은 한 번만)"""
    found = re.findall(rf"\b[0-9a-f]{{{HASH_LENGTH}}}\b", path.read_text(encoding="utf-8"))
    return list(dict.fromkeys(found))


def cmd_copy(args: argparse.Namespace) -> int:
    """선택한 표본을 대상 폴더에서 읽어 다른 폴더로 복사(기본은 계획만 보여 주고 --execute 때만 복사)"""
    out_dir = Path(args.out)
    dest_dir = Path(args.dest)
    root = protect_recorded_root(out_dir)
    check_copy_destination(root, dest_dir, args.allow_dest_under_root)
    hashes: list[str] = list(args.hash or [])
    if args.hashes_from:
        hashes.extend(read_hash_file(Path(args.hashes_from)))
    if not args.tag and not hashes:
        raise SystemExit("--tag, --hash, --hashes-from 중 하나는 필요합니다.")
    max_bytes = int(args.max_size_mb) * BYTES_PER_MB
    selected, missing = select_records(_read_jsonl(out_dir / RECORDS_NAME), args.tag or [], args.per_tag, hashes, max_bytes)
    mapping = {row["hash"]: row["rel"] for row in _read_jsonl(out_dir / MAP_NAME)}
    total = sum(int(record.get("size_bytes", 0)) for record in selected)
    print(f"선택 {len(selected)}개, 합계 {total / BYTES_PER_MB:,.0f}MB, 기록에 없는 해시 {len(missing)}개")
    for record in selected:
        print(f"  {record['hash']}  {int(record.get('size_bytes', 0)) / BYTES_PER_MB:,.0f}MB  {','.join(record.get('tags', [])[:4])}")
    anchor = dest_dir
    while not anchor.exists() and anchor != anchor.parent:
        anchor = anchor.parent
    if shutil.disk_usage(anchor).free < total * COPY_FREE_SPACE_MARGIN:
        raise SystemExit("복사 대상 드라이브의 여유 공간이 부족합니다.")
    if not args.execute:
        print("계획만 표시했습니다. 실제로 복사하려면 --execute를 붙이세요.")
        return 0
    dest_dir.mkdir(parents=True, exist_ok=True)
    counts: Counter[str] = Counter()
    for record in selected:
        rel = mapping.get(record["hash"])
        outcome = copy_one(root / rel, dest_dir, record) if rel else "failed"
        counts[outcome] += 1
        if outcome in ("changed", "failed"):
            print(f"  {record['hash']}: {outcome}")
    print("복사 결과: " + ", ".join(f"{key} {value}" for key, value in sorted(counts.items())))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """명령줄 인자 정의"""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan", help="대상 폴더의 영상 속성을 수집")
    scan.add_argument("--root", required=True, help="읽기 전용으로 순회할 대상 폴더")
    scan.add_argument("--out", required=True, help="결과를 둘 폴더(대상 폴더 밖)")
    scan.add_argument("--ffprobe", default="ffprobe", help="ffprobe 실행 파일")
    scan.add_argument("--workers", type=int, default=0, help="동시 ffprobe 수(0이면 CPU 수)")
    scan.set_defaults(func=cmd_scan)
    retag = sub.add_parser("retag", help="저장된 속성으로 꼬리표를 다시 계산")
    retag.add_argument("--out", required=True)
    retag.set_defaults(func=cmd_retag)
    measure = sub.add_parser("measure", help="폴더의 파일에서 키프레임 간격과 moov 위치를 측정해 기록에 더함")
    measure.add_argument("--out", required=True)
    measure.add_argument("--dir", required=True, help="`<해시><확장자>` 복사본 또는 scan한 폴더(하위 포함)")
    measure.add_argument("--ffprobe", default="ffprobe")
    measure.add_argument("--workers", type=int, default=0)
    measure.set_defaults(func=cmd_measure)
    place = sub.add_parser("place", help="다른 폴더의 파일 묶음을 원래 이름 그대로 복사 폴더 안에 넣음")
    place.add_argument("--out", required=True, help="scan 결과 폴더")
    place.add_argument("--src", required=True, help="넣을 파일이 든 폴더(대상 폴더 밖, 읽기만 함)")
    place.add_argument("--within", required=True, help="대상 폴더 바로 아래 기존 복사 폴더")
    place.add_argument("--dest", required=True, help="복사 폴더 안에 새로 만들 폴더")
    place.add_argument("--execute", action="store_true", help="실제로 복사(없으면 계획만 표시)")
    place.set_defaults(func=cmd_place)
    organize = sub.add_parser("organize", help="복사 폴더의 파일을 하위 폴더로 나눔(길이와 코덱 기준)")
    organize.add_argument("--out", required=True)
    organize.add_argument("--dest", required=True, help="정리할 복사 폴더")
    organize.add_argument("--allow-dest-under-root", action="store_true")
    organize.add_argument("--nest-modern", action="store_true", help="짧은 H.264/HEVC를 `코덱/해상도` 2단계 하위 폴더로 더 나눔")
    organize.add_argument("--execute", action="store_true", help="실제로 이동(없으면 계획만 표시)")
    organize.set_defaults(func=cmd_organize)
    summary = sub.add_parser("summary", help="유형별 개수와 대표 해시 요약")
    summary.add_argument("--out", required=True)
    summary.add_argument("--need", type=int, default=3, help="유형당 필요한 최소 개수")
    summary.add_argument("--per-tag", type=int, default=3, help="유형당 보여 줄 대표 해시 수")
    summary.set_defaults(func=cmd_summary)
    resolve = sub.add_parser("resolve", help="해시를 실제 경로로 되돌림")
    resolve.add_argument("--out", required=True)
    resolve.add_argument("hashes", nargs="+")
    resolve.set_defaults(func=cmd_resolve)
    copy = sub.add_parser("copy", help="선택한 표본을 다른 폴더로 복사(원본은 읽기만)")
    copy.add_argument("--out", required=True, help="scan 결과 폴더")
    copy.add_argument("--dest", required=True, help="복사해 둘 폴더(대상 폴더 밖). 파일명은 `<해시><확장자>`")
    copy.add_argument("--tag", action="append", help="복사할 유형 꼬리표(여러 번 지정 가능)")
    copy.add_argument("--per-tag", type=int, default=2, help="꼬리표당 복사할 개수")
    copy.add_argument("--hash", action="append", help="복사할 해시(여러 번 지정 가능)")
    copy.add_argument("--hashes-from", help="해시가 적힌 텍스트 파일(16자 16진수를 모두 읽음)")
    copy.add_argument(
        "--allow-dest-under-root", action="store_true", help="대상 폴더 바로 아래의 빈 새 폴더 하나에 한해 쓰기를 허용"
    )
    copy.add_argument("--max-size-mb", type=int, default=0, help="이 크기(MB) 넘는 파일은 제외(0이면 제한 없음)")
    copy.add_argument("--execute", action="store_true", help="실제로 복사(없으면 계획만 표시)")
    copy.set_defaults(func=cmd_copy)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """진입점"""
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

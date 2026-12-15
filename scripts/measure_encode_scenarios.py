"""재인코딩 통합 시나리오 검사(docs/policy/calibration.md)

- 합성 입력은 FFmpeg lavfi와 작은 생성 파일로 만들고, 작업 폴더 안에서만 읽고 씀
- 실행은 실제 `EncodeRunner`(보관 정책 기본값)를 사용하고, 실패 주입에만 인자 재작성 공장을 씀
- 검사 항목: 트랙 보존과 사유 기록, 처리 표식 읽기, 일시중지와 재개, 즉시 중지, 실패와 사후 검증 미통과 시 원본 무변경, 미리 보기 중 교체 대기와 재시도
- 실행 예: python -I -X utf8 scripts/measure_encode_scenarios.py all --work <작업 폴더>
"""

import argparse
import base64
import ctypes
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from ctypes import wintypes
from pathlib import Path
from typing import Any

import psutil

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.core import encoder_specs  # noqa: E402
from src.core.analysis.prober import extract_video_props, run_ffprobe  # noqa: E402
from src.core.config import RESULT_POLICY_ARCHIVE  # noqa: E402
from src.core.encode.encode_gate import GatePurpose  # noqa: E402
from src.core.encode.encode_plan import (  # noqa: E402
    ACTION_DROP,
    ACTION_TRANSCODE_AAC,
    ACTION_TRANSCODE_MOV_TEXT,
    plan_stream_actions,
)
from src.core.encode.encode_process import EncodeProcess  # noqa: E402
from src.core.encode.encode_state import EncodeState  # noqa: E402
from src.core.encode.stream_layout import parse_stream_layout  # noqa: E402
from src.core.encode_tag import (  # noqa: E402
    ENCODE_TAG_MODE_HIDDEN,
    ENCODE_TAG_MODE_OFF,
    ENCODE_TAG_MODE_VISIBLE,
    parse_encode_tag,
)
from src.core.mp4_xtra import (  # noqa: E402
    XTRA_ENCODE_DETAIL_NAME,
    XTRA_KEYWORDS_NAME,
    XTRA_RATING_NAME,
    read_mp4_xtra_items,
    text_item,
    uint64_item,
    write_mp4_xtra,
)
from src.service.encode.encode_history import EncodeHistory  # noqa: E402
from src.service.encode.encode_job import EncodeJob, EncodeSettings, create_batch  # noqa: E402
from src.service.encode.encode_service import EncodeRunner  # noqa: E402

SRC_DIR_NAME: str = "src"
PROBE_ARGS: tuple[str, ...] = ("-show_streams", "-show_format")
ENCODE_TAG_FLAGS: tuple[str, ...] = ("-movflags", "-metadata")
AUDIO_MAP_FLAG: str = "-map"
RESULT_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mkv", ".mov"})
RESULT_JSON_NAME: str = "scenarios.json"
REAL_DISCARD_CLIP: str = "video17_legacy_xvid.avi"
PRIORITY_NORMAL: str = "normal"
WAIT_BEFORE_PAUSE_SEC: float = 3.0
PAUSE_HOLD_SEC: float = 3.0
POLL_SEC: float = 0.2
TIMEOUT_SEC: float = 600.0
NVENC_ENCODER: str = "hevc_nvenc"
MEASURE_QUALITY: float = 22.0
LONG_SOURCE_SEC: int = 90


def _ff(*args: str) -> None:
    """FFmpeg 명령을 실행(실패 시 예외)"""
    result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"합성 입력 생성 실패: {result.stderr[-400:]}")


def sha256(path: Path) -> str:
    """파일 전체 바이트의 sha256 16진 문자열"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def make_sources(src: Path) -> None:
    """시나리오 입력 파일을 만듦. 파일 이름은 검사 항목별로 고정"""
    src.mkdir(parents=True, exist_ok=True)
    video = "testsrc2=size=1280x720:rate=30:duration=6"
    tone = "sine=frequency=440:duration=6"
    _ff("-f", "lavfi", "-i", video, "-f", "lavfi", "-i", tone, "-c:v", "libx264", "-preset", "ultrafast",
        "-c:a", "aac", "-shortest", str(src / "s_plain.mp4"))
    _ff("-i", str(src / "s_plain.mp4"), "-c", "copy", "-f", "mov", str(src / "s_plain.mov"))
    _ff("-i", str(src / "s_plain.mp4"), "-c", "copy", "-f", "matroska", str(src / "s_plain.mkv"))
    _ff("-f", "lavfi", "-i", video, "-f", "lavfi", "-i", tone, "-map", "0:v", "-map", "1:a",
        "-c:v", "libx265", "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1",
        "-c:a", "aac", str(src / "s_10bit.mp4"))
    _ff("-f", "lavfi", "-i", "color=c=red:s=320x320", "-frames:v", "1", str(src / "cover.jpg"))
    _ff("-i", str(src / "s_plain.mp4"), "-i", str(src / "cover.jpg"), "-map", "0", "-map", "1", "-c", "copy",
        "-disposition:v:1", "attached_pic", str(src / "s_cover.mp4"))
    _ff("-f", "lavfi", "-i", video, "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
        "-f", "lavfi", "-i", "sine=frequency=880:duration=6", "-f", "lavfi", "-i", "sine=frequency=220:duration=6",
        "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:a", "-c:v", "libx264", "-preset", "ultrafast",
        "-c:a:0", "aac", "-c:a:1", "flac", "-c:a:2", "ac3", str(src / "s_multi_audio.mkv"))
    _ff("-f", "lavfi", "-i", video, "-f", "lavfi", "-i", tone, "-c:v", "wmv2", "-c:a", "wmav2", "-f", "asf",
        str(src / "s_wma.wmv"))
    ass_text = "[Script Info]\nScriptType: v4.00+\n\n[Events]\nFormat: Layer, Start, End, Style, Text\nDialogue: 0,0:00:00.00,0:00:05.00,Default,테스트\n"
    (src / "a.ass").write_text(ass_text, encoding="utf-8")
    (src / "b.ass").write_text(ass_text, encoding="utf-8")
    _ff("-i", str(src / "s_plain.mp4"), "-i", str(src / "a.ass"), "-i", str(src / "b.ass"), "-map", "0", "-map", "1",
        "-map", "2", "-c", "copy", "-c:s", "ass", str(src / "s_subs.mkv"))
    (src / "dummy_font.ttf").write_bytes(os.urandom(2048))
    _ff("-i", str(src / "s_plain.mkv"), "-attach", str(src / "dummy_font.ttf"),
        "-metadata:s:t:0", "mimetype=application/x-truetype-font", "-c", "copy", str(src / "s_font.mkv"))
    _ff("-i", str(src / "s_plain.mp4"), "-c", "copy", "-timecode", "00:00:01:00", "-f", "mov", str(src / "s_data.mov"))
    _ff("-display_rotation:v:0", "90", "-i", str(src / "s_plain.mp4"), "-c", "copy", str(src / "s_rotate.mp4"))
    _ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10:duration=6", "-f", "lavfi", "-i", "sine=duration=9",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(src / "s_long_audio.mp4"))
    _ff("-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate=30:duration={LONG_SOURCE_SEC}",
        "-c:v", "libx264", "-preset", "ultrafast", "-an", str(src / "s_long_1080.mp4"))
    data = (src / "s_plain.mp4").read_bytes()
    (src / "s_broken.mp4").write_bytes(data[:2000])


def _streams(path: str) -> list[dict[str, Any]]:
    raw = run_ffprobe(path, extra_args=PROBE_ARGS)
    streams = raw.get("streams")
    return list(streams) if isinstance(streams, list) else []


def make_job(path: Path, root: Path, purpose: GatePurpose, quality: float = MEASURE_QUALITY) -> EncodeJob:
    """계획 입력을 만듦. 측정용이라 축소와 표식 검사를 제외"""
    props = extract_video_props(str(path), path.name, False)
    stat = path.stat()
    return EncodeJob(
        filename=path.name,
        root_dir=str(root),
        source_path=str(path),
        source_size=stat.st_size,
        source_mtime_ns=stat.st_mtime_ns,
        source_duration_sec=props.duration,
        source_ext=path.suffix.lstrip(".").lower(),
        fps=props.fps,
        quality=quality,
        purpose=purpose,
        output_size=None,
        scale_filter=None,
        maxrate_kbps=None,
    )


def _make_unprobed_job(path: Path, root: Path, purpose: GatePurpose) -> EncodeJob:
    """분석이 실패하는 입력용 계획 입력. 실행기가 계획 단계에서 실패로 기록해야 함"""
    stat = path.stat()
    return EncodeJob(
        filename=path.name,
        root_dir=str(root),
        source_path=str(path),
        source_size=stat.st_size,
        source_mtime_ns=stat.st_mtime_ns,
        source_duration_sec=0.0,
        source_ext=path.suffix.lstrip(".").lower(),
        fps=30.0,
        quality=MEASURE_QUALITY,
        purpose=purpose,
        output_size=None,
        scale_filter=None,
        maxrate_kbps=None,
    )


def settings(concurrency: int, *, tag_mode: str = ENCODE_TAG_MODE_VISIBLE) -> EncodeSettings:
    """측정용 배치 설정 사본(원본 보관, 같은 이름 건너뜀, NVENC)"""
    return EncodeSettings(
        encoder=NVENC_ENCODER,
        container_policy="keep",
        result_policy=RESULT_POLICY_ARCHIVE,
        archive_dirname="_원본보관",
        output_dirname="_재인코딩결과",
        name_conflict="skip",
        process_priority=PRIORITY_NORMAL,
        ffmpeg_path="",
        ffprobe_path="",
        concurrent_jobs=concurrency,
        prevent_sleep=False,
        after_complete="none",
        encode_tag_mode=tag_mode,
        # - 새 배치는 현행 인자 판을 기록해, 나중에 이어서 인코딩할 때 옛 판으로 오인해 제외하지 않게 함
        args_revision=encoder_specs.ENCODE_ARGS_REVISION,
    )


def fresh_folder(base: Path, name: str, sources: Sequence[str], src: Path) -> Path:
    """시나리오마다 입력을 새로 복사한 작업 폴더를 만듦(원본 시나리오 입력은 보존)"""
    folder = base / name
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    for name_in_src in sources:
        shutil.copy2(src / name_in_src, folder / name_in_src)
    return folder


def run_batch(
    history_path: Path,
    settings: EncodeSettings,
    folder: Path,
    jobs: Sequence[EncodeJob],
    factory: Callable[[Sequence[str], Callable[[str], None]], EncodeProcess] | None = None,
) -> tuple[EncodeRunner, EncodeHistory, int]:
    """작업 기록을 열고 배치를 만든 뒤 실행기를 돌려줌(호출자가 run 호출)"""
    history = EncodeHistory(str(history_path))
    batch_id = create_batch(history, settings, str(folder), jobs)
    runner = EncodeRunner(history, settings, process_factory=factory, cpu_count=os.cpu_count() or 1)
    return runner, history, batch_id


def row_states(history: EncodeHistory, batch_id: int) -> dict[str, tuple[str, str]]:
    """원본 파일 이름별 (상태 값, 사유) 사전"""
    return {
        Path(row.source_path).name: (row.state.value, row.reason) for row in history.list_items(batch_id)
    }


def _drop_pair(args: list[str], flag: str) -> list[str]:
    out = list(args)
    while flag in out:
        idx = out.index(flag)
        del out[idx : idx + 2]
    return out


def scenario_tracks(base: Path, src: Path, report: dict[str, Any]) -> None:
    """트랙 보존과 사유 기록: 시나리오 입력마다 실제 실행 결과의 스트림을 계획과 대조"""
    names = [
        "s_10bit.mp4", "s_cover.mp4", "s_multi_audio.mkv", "s_wma.wmv", "s_subs.mkv",
        "s_font.mkv", "s_data.mov", "s_rotate.mp4",
    ]
    folder = fresh_folder(base, "tracks", names, src)
    jobs = [make_job(folder / n, folder, GatePurpose.KEYFRAME_FIX) for n in names]
    history_path = base / "tracks.sqlite3"
    if history_path.exists():
        history_path.unlink()
    runner, history, batch_id = run_batch(history_path, settings(3), folder, jobs)
    runner.run(batch_id)
    states = row_states(history, batch_id)
    history.close()
    rows: list[dict[str, Any]] = []
    for name in names:
        state, reason = states.get(name, ("missing", ""))
        entry: dict[str, Any] = {"source": name, "state": state, "reason": reason}
        output = _find_output(folder, name)
        if output is None or state != EncodeState.DONE.value:
            rows.append(entry)
            continue
        display = extract_video_props(str(src / name), name, False)
        layout = parse_stream_layout(run_ffprobe(str(src / name), extra_args=PROBE_ARGS))
        container = output.suffix.lstrip(".")
        plan = plan_stream_actions(layout, container)
        out_streams = [st for st in _streams(str(output)) if st.get("codec_type") != "data"]
        kept_plan = [a for a in plan if a.action != ACTION_DROP]
        dropped = [a for a in plan if a.action == ACTION_DROP]
        entry.update(
            {
                "container": container,
                "input_streams": len(layout.streams),
                "planned_kept": len(kept_plan),
                "output_streams": len(out_streams),
                "dropped_with_reason": sum(1 for a in dropped if a.reason),
                "dropped_without_reason": sum(1 for a in dropped if not a.reason),
                "transcodes": [f"{a.kind}:{a.action}" for a in plan if a.action in (ACTION_TRANSCODE_AAC, ACTION_TRANSCODE_MOV_TEXT)],
                "output_codecs": [f"{s.get('codec_type')}:{s.get('codec_name')}" for s in out_streams],
                "cover_kept": any(
                    s.get("codec_type") == "video" and bool(s.get("disposition", {}).get("attached_pic", 0))
                    for s in out_streams
                ),
                "output_rotation_tag": any(
                    s.get("side_data_list") and any("rotation" in str(sd) for sd in s.get("side_data_list", []))
                    for s in out_streams
                ),
                "output_pix_fmt": next((s.get("pix_fmt") for s in out_streams if s.get("codec_type") == "video"), None),
                "output_size": [
                    next((s.get("width") for s in out_streams if s.get("codec_type") == "video"), None),
                    next((s.get("height") for s in out_streams if s.get("codec_type") == "video"), None),
                ],
            }
        )
        entry["preserved_ok"] = entry["output_streams"] == entry["planned_kept"] and entry["dropped_without_reason"] == 0
        entry["source_display_size"] = [display.width, display.height]
        entry["display_size_ok"] = entry["output_size"] == [display.width, display.height] and not entry["output_rotation_tag"]
        rows.append(entry)
    report["tracks"] = rows


def _find_output(folder: Path, source_name: str) -> Path | None:
    """결과 파일 찾기(같은 이름, 컨테이너 확장자만 다를 수 있음)"""
    stem = Path(source_name).stem
    for candidate in sorted(folder.iterdir()):
        if candidate.is_file() and candidate.stem == stem and candidate.suffix.lower() in RESULT_EXTENSIONS:
            return candidate
    return None


_WIN_PROP_SCRIPT: str = """
$code = @"
using System;
using System.Runtime.InteropServices;
public class WinPropReader {
    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    public struct PROPERTYKEY { public Guid fmtid; public uint pid; }
    [StructLayout(LayoutKind.Explicit, Size = 24)]
    public struct PROPVARIANT { [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr ptrVal; }
    [ComImport, Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IPropertyStore {
        int GetCount(out uint c); int GetAt(uint i, out PROPERTYKEY k);
        int GetValue(ref PROPERTYKEY k, out PROPVARIANT pv);
        int SetValue(ref PROPERTYKEY k, ref PROPVARIANT pv); int Commit();
    }
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    public static extern void SHGetPropertyStoreFromParsingName(string p, IntPtr pbc, int f, ref Guid riid, out IPropertyStore ppv);
    [DllImport("propsys.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    public static extern void PSGetPropertyKeyFromName(string n, out PROPERTYKEY pk);
    [DllImport("propsys.dll", CharSet = CharSet.Unicode)]
    public static extern int PropVariantToStringAlloc(ref PROPVARIANT pv, out IntPtr psz);
    [DllImport("ole32.dll")]
    public static extern int PropVariantClear(ref PROPVARIANT pv);
    public static string Read(string path, string name) {
        Guid iid = new Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99");
        IPropertyStore store;
        SHGetPropertyStoreFromParsingName(path, IntPtr.Zero, 0, ref iid, out store);
        PROPERTYKEY pk; PSGetPropertyKeyFromName(name, out pk);
        PROPVARIANT pv; store.GetValue(ref pk, out pv);
        IntPtr psz; PropVariantToStringAlloc(ref pv, out psz);
        string res = psz != IntPtr.Zero ? Marshal.PtrToStringUni(psz) : "";
        if (psz != IntPtr.Zero) Marshal.FreeCoTaskMem(psz);
        PropVariantClear(ref pv); Marshal.ReleaseComObject(store);
        return res ?? "";
    }
}
"@
Add-Type -TypeDefinition $code
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[WinPropReader]::Read($env:VS_PROP_PATH, "System.Keywords")
"""


def _read_windows_keywords(path: Path) -> str:
    """Windows 속성 시스템의 System.Keywords를 조회(Windows가 아니면 미확인)"""
    if platform.system() != "Windows":
        return "미확인"
    env = {**os.environ, "VS_PROP_PATH": str(path)}
    encoded = base64.b64encode(_WIN_PROP_SCRIPT.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-EncodedCommand", encoded],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    if result.returncode != 0:
        return f"조회 실패({result.stderr.strip()})"
    return result.stdout.strip()


def _run_tag_case(
    base: Path, case_name: str, source_path: Path, tag_mode: str
) -> tuple[str, Path | None, str]:
    folder = base / f"tags_{case_name}"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    target = folder / source_path.name
    shutil.copy2(source_path, target)
    digest_before = sha256(target)
    job = make_job(target, folder, GatePurpose.KEYFRAME_FIX)
    history_path = base / f"tags_{case_name}.sqlite3"
    if history_path.exists():
        history_path.unlink()
    runner, history, batch_id = run_batch(history_path, settings(1, tag_mode=tag_mode), folder, [job])
    runner.run(batch_id)
    state, _reason = row_states(history, batch_id).get(source_path.name, ("missing", ""))
    history.close()
    archived = folder / "_원본보관" / source_path.name
    archive_ok = archived.exists() and sha256(archived) == digest_before
    if not archive_ok:
        state = f"{state}(archive_mismatch)"
    return state, _find_output(folder, source_path.name), digest_before


def _inspect_output_tags(output: Path) -> dict[str, Any]:
    probe = run_ffprobe(str(output), extra_args=PROBE_ARGS)
    fmt = probe.get("format", {})
    tags = fmt.get("tags", {}) if isinstance(fmt, dict) else {}
    tags_map = tags if isinstance(tags, dict) else {}
    streams = probe.get("streams", [])
    cover_kept = any(
        isinstance(st, dict) and st.get("codec_type") == "video" and bool(st.get("disposition", {}).get("attached_pic", 0))
        for st in (streams if isinstance(streams, list) else [])
    )
    is_mp4_mov = output.suffix.lower() in (".mp4", ".mov")
    info: dict[str, Any] = {
        "output": output.name,
        "windows_keywords": _read_windows_keywords(output),
        "title": tags_map.get("title") or tags_map.get("TITLE"),
        "cover_kept": cover_kept,
        "legacy_tag_present": (
            any(str(k).lower() == "video_scripts_encode" for k in tags_map)
            if is_mp4_mov
            else "video_scripts_encode" in tags_map
        ),
    }
    if is_mp4_mov:
        xtra = {item.name: item for item in read_mp4_xtra_items(str(output))}
        kw_item = xtra.get(XTRA_KEYWORDS_NAME)
        detail_item = xtra.get(XTRA_ENCODE_DETAIL_NAME)
        rating_item = xtra.get(XTRA_RATING_NAME)
        info["xtra_keywords"] = kw_item.texts() if kw_item is not None else []
        info["xtra_detail"] = detail_item.texts() if detail_item is not None else []
        info["xtra_rating"] = rating_item.values[0].as_uint64() if rating_item is not None and rating_item.values else None
    else:
        parsed = parse_encode_tag(tags_map)
        props = extract_video_props(str(output), output.name, False)
        info["mkv_keywords"] = tags_map.get("KEYWORDS")
        info["mkv_detail_encoder"] = None if parsed is None else parsed.encoder
        info["analysis_encode_keywords"] = props.encode_keywords
    return info


def scenario_tags(base: Path, src: Path, report: dict[str, Any]) -> None:
    """재인코딩 태그 통합 검증: MP4/MOV/MKV, 커버+제목, 사용자 태그+별점, WMV 이전, 3모드, 옛 표식 제거"""
    rows: list[dict[str, Any]] = []
    prep = base / "_tag_prep"
    if prep.exists():
        shutil.rmtree(prep)
    prep.mkdir(parents=True)

    # 1. 기본 3종(visible)
    for name in ["s_plain.mp4", "s_plain.mov", "s_plain.mkv"]:
        state, output, _ = _run_tag_case(base, f"vis_{Path(name).suffix.lstrip('.')}", src / name, ENCODE_TAG_MODE_VISIBLE)
        entry: dict[str, Any] = {"case": f"visible_{name}", "state": state}
        if output is not None:
            entry.update(_inspect_output_tags(output))
        rows.append(entry)

    # 2. 커버 + 제목 유지 + 사용자 태그 + 별점 보존(MP4)
    tagged_mp4 = prep / "user_tagged.mp4"
    _ff("-i", str(src / "s_cover.mp4"), "-map", "0", "-c", "copy", "-metadata", "title=보존제목", str(tagged_mp4))
    write_mp4_xtra(str(tagged_mp4), [text_item(XTRA_KEYWORDS_NAME, ["사용자태그"]), uint64_item(XTRA_RATING_NAME, 50)])
    state, output, _ = _run_tag_case(base, "user_tagged_mp4", tagged_mp4, ENCODE_TAG_MODE_VISIBLE)
    entry2: dict[str, Any] = {"case": "cover_title_rating_mp4", "state": state}
    if output is not None:
        entry2.update(_inspect_output_tags(output))
    rows.append(entry2)

    # 2b. +use_metadata_tags로 만든 옛 표식 MP4 제거 확인
    legacy_mp4 = prep / "legacy_tag.mp4"
    _ff("-i", str(src / "s_plain.mp4"), "-c", "copy", "-movflags", "+use_metadata_tags",
        "-metadata", "video_scripts_encode=v=1;enc=old", str(legacy_mp4))
    state_leg, output_leg, _ = _run_tag_case(base, "legacy_tag_mp4", legacy_mp4, ENCODE_TAG_MODE_OFF)
    entry_leg: dict[str, Any] = {"case": "legacy_tag_removed_mp4", "state": state_leg}
    if output_leg is not None:
        entry_leg.update(_inspect_output_tags(output_leg))
    rows.append(entry_leg)

    # 3. WMV 원본 키워드 이전
    wmv_tagged = prep / "wmv_tagged.wmv"
    _ff("-i", str(src / "s_wma.wmv"), "-c", "copy", "-metadata", "WM/Category=wmv원본", str(wmv_tagged))
    state, output, _ = _run_tag_case(base, "wmv_transfer", wmv_tagged, ENCODE_TAG_MODE_VISIBLE)
    entry3: dict[str, Any] = {"case": "wmv_keywords_to_mp4", "state": state}
    if output is not None:
        entry3.update(_inspect_output_tags(output))
    rows.append(entry3)

    # 4. hidden / off 모드(MP4, MKV) + 옛 표식 제거
    legacy_mkv = prep / "legacy.mkv"
    _ff("-i", str(src / "s_plain.mkv"), "-c", "copy", "-metadata", "KEYWORDS=사용자;re_encoded",
        "-metadata", "VIDEO_SCRIPTS_ENCODE=v=1;enc=old", str(legacy_mkv))
    for mode in (ENCODE_TAG_MODE_HIDDEN, ENCODE_TAG_MODE_OFF):
        for label, path in (("mp4", tagged_mp4), ("mkv", legacy_mkv)):
            state, output, _ = _run_tag_case(base, f"{mode}_{label}", path, mode)
            entry4: dict[str, Any] = {"case": f"{mode}_{label}", "state": state}
            if output is not None:
                entry4.update(_inspect_output_tags(output))
            rows.append(entry4)

    # 5. 이동/이름 변경 및 moov 편집 뒤에도 분석+이력 판정이 이미 재인코딩인지 + 전체 디코딩 확인
    from src.core.config import ClassifierConfig
    from src.core.smart_action import SmartAction
    from src.service.analysis_store import AnalysisStore
    from src.service.cache import CacheRegistry
    from src.service.classifier_service import VideoClassifierService

    off_folder = base / "tags_off_mp4"
    off_out = _find_output(off_folder, "user_tagged.mp4")
    if off_out is not None:
        moved_dir = base / "tags_moved_check"
        if moved_dir.exists():
            shutil.rmtree(moved_dir)
        moved_dir.mkdir(parents=True)
        renamed = moved_dir / "renamed_after_edit.mp4"
        shutil.copy2(off_out, renamed)
        # 탐색기 편집 흉내(moov만 변경)
        existing_xtra = read_mp4_xtra_items(str(renamed))
        write_mp4_xtra(str(renamed), [*existing_xtra, text_item("User/Note", ["edited"])])
        decode_res = subprocess.run(
            ["ffmpeg", "-hide_banner", "-v", "error", "-i", str(renamed), "-f", "null", "-"],
            capture_output=True, text=True, check=False,
        )
        store = AnalysisStore(str(base / "tags_off_mp4.sqlite3"))
        try:
            cfg = ClassifierConfig()
            cfg.thresholds.over_bitrate_ratio = 0.01
            svc = VideoClassifierService(str(moved_dir), cfg, registry=CacheRegistry(), store=store)
            rep = svc.evaluate_all()
            action = rep.evaluations[0].smart_action.value if rep.evaluations else "none"
        finally:
            store.close()
        rows.append({
            "case": "moved_moov_edited_history_judgment",
            "smart_action": action,
            "is_already_encoded": action == SmartAction.PASS_ALREADY_ENCODED.value,
            "full_decode_ok": decode_res.returncode == 0 and not decode_res.stderr.strip(),
        })

    report["tags"] = rows


def scenario_pause_stop(base: Path, src: Path, report: dict[str, Any]) -> None:
    """일시중지와 재개, 즉시 중지: FFmpeg 자식 프로세스 상태와 결과 정리를 확인"""
    rows: list[dict[str, Any]] = []
    folder = fresh_folder(base, "pause", ["s_long_1080.mp4"], src)
    source = folder / "s_long_1080.mp4"
    digest_before = sha256(source)
    jobs = [make_job(source, folder, GatePurpose.KEYFRAME_FIX)]
    history_path = base / "pause.sqlite3"
    if history_path.exists():
        history_path.unlink()
    runner, history, batch_id = run_batch(history_path, settings(1), folder, jobs)
    worker = threading.Thread(target=runner.run, args=(batch_id,))
    worker.start()
    time.sleep(WAIT_BEFORE_PAUSE_SEC)
    ffmpeg_children = [p for p in psutil.Process().children(recursive=True) if "ffmpeg" in p.name().lower()]
    runner.pause_all()
    time.sleep(POLL_SEC * 5)
    paused_status = [p.status() for p in ffmpeg_children if p.is_running()]
    time.sleep(PAUSE_HOLD_SEC)
    runner.resume_all()
    worker.join(timeout=TIMEOUT_SEC)
    final_state = row_states(history, batch_id).get("s_long_1080.mp4", ("missing", ""))
    history.close()
    rows.append(
        {
            "scenario": "pause_resume",
            "ffmpeg_children_seen": len(ffmpeg_children),
            "status_while_paused": paused_status,
            "final_state": final_state[0],
            "archive_matches_original": (folder / "_원본보관" / "s_long_1080.mp4").exists()
            and sha256(folder / "_원본보관" / "s_long_1080.mp4") == digest_before,
        }
    )
    folder2 = fresh_folder(base, "stop", ["s_long_1080.mp4"], src)
    source2 = folder2 / "s_long_1080.mp4"
    digest2 = sha256(source2)
    jobs2 = [make_job(source2, folder2, GatePurpose.KEYFRAME_FIX)]
    history2_path = base / "stop.sqlite3"
    if history2_path.exists():
        history2_path.unlink()
    runner2, history2, batch2 = run_batch(history2_path, settings(1), folder2, jobs2)
    worker2 = threading.Thread(target=runner2.run, args=(batch2,))
    worker2.start()
    time.sleep(WAIT_BEFORE_PAUSE_SEC)
    runner2.cancel_all()
    worker2.join(timeout=TIMEOUT_SEC)
    state2 = row_states(history2, batch2).get("s_long_1080.mp4", ("missing", ""))
    history2.close()
    leftover_parts = [p.name for p in folder2.iterdir() if p.name.endswith(".part")]
    alive = [p.name() for p in psutil.Process().children(recursive=True) if "ffmpeg" in p.name().lower()]
    rows.append(
        {
            "scenario": "immediate_stop",
            "final_state": state2[0],
            "leftover_part_files": leftover_parts,
            "ffmpeg_alive_after": alive,
            "source_unchanged": sha256(source2) == digest2,
        }
    )
    report["pause_stop"] = rows


def scenario_failures(base: Path, src: Path, report: dict[str, Any]) -> None:
    """실패와 사후 검증 미통과: 결과 상태와 원본 무변경(sha256 비교)"""
    rows: list[dict[str, Any]] = []

    def strip_tag(args: Sequence[str], _on_line: Callable[[str], None]) -> EncodeProcess:
        rewritten = _drop_pair(_drop_pair(list(args), "-movflags"), "-metadata")
        return EncodeProcess(rewritten, on_progress_line=_on_line)

    def drop_audio(args: Sequence[str], _on_line: Callable[[str], None]) -> EncodeProcess:
        rewritten = list(args)
        for idx in range(len(rewritten) - 1):
            if rewritten[idx] == AUDIO_MAP_FLAG and rewritten[idx + 1] == "0:1":
                del rewritten[idx : idx + 2]
                break
        return EncodeProcess(rewritten, on_progress_line=_on_line)

    cases: list[tuple[str, str, GatePurpose, float, Callable[[Sequence[str], Callable[[str], None]], EncodeProcess] | None]] = [
        ("broken_input", "s_broken.mp4", GatePurpose.KEYFRAME_FIX, MEASURE_QUALITY, None),
        ("fail_tag", "s_plain.mkv", GatePurpose.KEYFRAME_FIX, MEASURE_QUALITY, strip_tag),
        ("fail_integrity", "s_plain.mp4", GatePurpose.KEYFRAME_FIX, MEASURE_QUALITY, drop_audio),
        ("discard_larger", "video17_legacy_xvid.avi", GatePurpose.SAVING, MEASURE_QUALITY, None),
        ("long_audio_gate", "s_long_audio.mp4", GatePurpose.KEYFRAME_FIX, MEASURE_QUALITY, None),
    ]
    for case, name, purpose, quality, factory in cases:
        if not (src / name).exists():
            rows.append({"case": case, "state": "skipped_missing_sample"})
            continue
        folder = fresh_folder(base, case, [name], src)
        source = folder / name
        digest = sha256(source)
        job = (
            _make_unprobed_job(source, folder, purpose)
            if case == "broken_input"
            else make_job(source, folder, purpose, quality)
        )
        history_path = base / f"{case}.sqlite3"
        if history_path.exists():
            history_path.unlink()
        runner, history, batch_id = run_batch(history_path, settings(1), folder, [job], factory)
        runner.run(batch_id)
        state, reason = row_states(history, batch_id).get(name, ("missing", ""))
        history.close()
        leftover = [p.name for p in folder.iterdir() if p.name.endswith(".part")]
        rows.append(
            {
                "case": case,
                "state": state,
                "reason": reason,
                "leftover_part_files": leftover,
                "source_unchanged": sha256(source) == digest if source.exists() else "원본 없음",
                "archive_exists": (folder / "_원본보관" / name).exists(),
            }
        )
    report["failures"] = rows


def scenario_preview_hold(base: Path, src: Path, report: dict[str, Any]) -> None:
    """미리 보기 중 보관 실패와 재시도: 공유 삭제를 허용하지 않는 핸들로 원본을 열어 둔 상태에서 실행"""
    folder = fresh_folder(base, "preview", ["s_plain.mp4"], src)
    source = folder / "s_plain.mp4"
    digest = sha256(source)
    job = make_job(source, folder, GatePurpose.KEYFRAME_FIX)
    history_path = base / "preview.sqlite3"
    if history_path.exists():
        history_path.unlink()
    batch_settings = settings(1)
    runner, history, batch_id = run_batch(history_path, batch_settings, folder, [job])
    handle = _open_shared_no_delete(source)
    try:
        runner.run(batch_id)
        held_state, held_reason = row_states(history, batch_id).get("s_plain.mp4", ("missing", ""))
        held_files = {"source": source.exists(), "part": (folder / "s_plain.mp4.part").exists(),
                      "archive": (folder / "_원본보관" / "s_plain.mp4").exists()}
    finally:
        _close_handle(handle)
    runner.retry_replace_pending(batch_id)
    after_state, after_reason = row_states(history, batch_id).get("s_plain.mp4", ("missing", ""))
    history.close()
    final = folder / "s_plain.mp4"
    report["preview_hold"] = {
        "held_state": held_state,
        "held_reason": held_reason,
        "held_files": held_files,
        "after_retry_state": after_state,
        "after_retry_reason": after_reason,
        "archive_is_original": (folder / "_원본보관" / "s_plain.mp4").exists()
        and sha256(folder / "_원본보관" / "s_plain.mp4") == digest,
        "result_present": final.exists() and final.stat().st_size > 0,
        "part_left": (folder / "s_plain.mp4.part").exists(),
    }


def scenario_manual_preview(base: Path, src: Path, report: dict[str, Any]) -> None:
    """미리 보기 실물 확인(사용자 조작): 내장 창으로 원본을 연 상태에서 배치하고, 닫은 뒤 재시도"""
    folder = fresh_folder(base, "manual", ["s_plain.mp4"], src)
    source = folder / "s_plain.mp4"
    job = make_job(source, folder, GatePurpose.KEYFRAME_FIX)
    history_path = base / "manual.sqlite3"
    if history_path.exists():
        history_path.unlink()
    runner, history, batch_id = run_batch(history_path, settings(1), folder, [job])
    print("1단계: 내장 창으로 다음 파일을 열고 재생을 시작한 뒤 Enter", flush=True)
    print(source, flush=True)
    input()
    runner.run(batch_id)
    held = row_states(history, batch_id).get("s_plain.mp4", ("missing", ""))
    print(f"배치 결과(재생 중): {held[0]} {held[1]}", flush=True)
    print("2단계: 미리 보기 창에서 파일을 닫은 뒤 Enter", flush=True)
    input()
    runner.retry_replace_pending(batch_id)
    after = row_states(history, batch_id).get("s_plain.mp4", ("missing", ""))
    history.close()
    report["manual_preview"] = {"during_playback": held[0], "after_close": after[0], "after_reason": after[1]}


GENERIC_READ: int = 0x80000000
FILE_SHARE_READ: int = 0x00000001
FILE_SHARE_WRITE: int = 0x00000002
OPEN_EXISTING: int = 3
FILE_ATTRIBUTE_NORMAL: int = 0x80
INVALID_HANDLE: int = -1


def _open_shared_no_delete(path: Path) -> int:
    """삭제와 이름 바꾸기를 막는 핸들을 연다(미리 보기 프로그램이 파일을 열어 둔 상태와 같음)"""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                       wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(str(path), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING,
                    FILE_ATTRIBUTE_NORMAL, None)
    if handle is None or int(handle) == INVALID_HANDLE:
        raise OSError(ctypes.get_last_error(), "핸들을 열지 못했습니다")
    return int(handle)


def _close_handle(handle: int) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    close = kernel32.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    if not close(handle):
        raise OSError(ctypes.get_last_error(), "핸들을 닫지 못했습니다")


def main() -> None:
    """시나리오 명령 진입점(all 또는 개별 시나리오 이름)"""
    parser = argparse.ArgumentParser(description="재인코딩 통합 시나리오 검사")
    parser.add_argument("command", choices=["make", "tracks", "tags", "pause", "failures", "preview", "manual", "all"])
    parser.add_argument("--work", required=True)
    args = parser.parse_args()
    work = Path(args.work)
    src = work / SRC_DIR_NAME
    scenario_root = work / "scenarios"
    scenario_root.mkdir(parents=True, exist_ok=True)
    if args.command in ("make", "all") and not (src / "s_plain.mp4").exists():
        make_sources(src)
    real_clip = work / "input" / REAL_DISCARD_CLIP
    if not (src / REAL_DISCARD_CLIP).exists() and real_clip.exists():
        shutil.copy2(real_clip, src / REAL_DISCARD_CLIP)
    if args.command == "make":
        return
    report: dict[str, Any] = {}
    steps: dict[str, Callable[[Path, Path, dict[str, Any]], None]] = {
        "tracks": scenario_tracks,
        "tags": scenario_tags,
        "pause": scenario_pause_stop,
        "failures": scenario_failures,
        "preview": scenario_preview_hold,
        "manual": scenario_manual_preview,
    }
    selected = list(steps) if args.command == "all" else [args.command]
    for name in selected:
        steps[name](scenario_root, src, report)
    out = scenario_root / RESULT_JSON_NAME
    existing: dict[str, Any] = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    existing.update(report)
    out.write_text(json.dumps(existing, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

"""합성 표본 생성 도구: 실제 영상 폴더에 없는 유형을 FFmpeg lavfi로 만들어 새 폴더에 모음

- 출력 폴더는 없거나 비어 있어야 하며 그 안에서만 씀. 입력은 lavfi 합성과 글꼴 한 개(읽기)뿐
- 만들지 못한 항목(인코더 없음 등)은 이름과 사유를 manifest.json에 남기고 나머지는 계속 진행
- 실제 촬영본이 필요한 유형(VR sv3d, 돌비 비전, 실제 카메라 10비트)은 만들지 않음. 근사 항목은 covers에 한계를 적음
- 실행 예: python scripts/make_synthetic_samples.py --out <빈 폴더>
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

FFMPEG_TIMEOUT_SEC: float = 180.0
FONT_CANDIDATES: tuple[str, ...] = (
    os.path.join(os.environ.get("WINDIR", ""), "Fonts", "arial.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
MANY_FILES_COUNT: int = 300
TRUNCATE_KEEP_RATIO: float = 0.6
HEADER_ONLY_BYTES: int = 4096
GARBAGE_BYTES: int = 200_000
RANDOM_SEED: int = 7
# - 키프레임 초과 기본 간격(2.2초)을 넘기는 긴 키프레임 간격(프레임 수, 30fps 기준 10초)
LONG_GOP_FRAMES: int = 300
X264: tuple[str, ...] = ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p")
BASE_META_FFMETADATA: str = (
    ";FFMETADATA1\ntitle=synthetic\n"
    "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=2000\ntitle=Intro\n"
    "[CHAPTER]\nTIMEBASE=1/1000\nSTART=2000\nEND=5000\ntitle=Main\n"
)
SRT_TEXT: str = "1\n00:00:00,000 --> 00:00:02,000\nsubtitle one\n\n2\n00:00:02,000 --> 00:00:04,000\nsubtitle two\n"
# - 방송 규격에 가까운 HDR10 정적 메타데이터(마스터링 디스플레이, 최대 밝기)
HDR10_X265: str = (
    "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:"
    "master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1):max-cll=1000,400"
)
HLG_X265: str = "colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc"


@dataclass(frozen=True)
class Item:
    """생성할 표본 하나: 출력 상대 경로, 덮는 유형, FFmpeg 인자(입력 포함, 출력 경로 제외)"""

    path: str
    covers: str
    args: tuple[str, ...]


def video(size: str = "640x360", rate: int = 30, seconds: float = 3.0, pattern: str = "testsrc2") -> tuple[str, ...]:
    """lavfi 영상 입력 인자"""
    return ("-f", "lavfi", "-i", f"{pattern}={size}:rate={rate}:duration={seconds}")


def tone(freq: int = 440, seconds: float = 3.0) -> tuple[str, ...]:
    """lavfi 소리 입력 인자"""
    return ("-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}")


def bars(label: str, color: str, inner: str, outer: str) -> Item:
    """내용 크기(inner)를 바깥 크기(outer)에 여백 색으로 채운 영상"""
    width, height = outer.split("x")
    return Item(
        f"bars/{label}.mp4",
        f"여백 감지: {color} 여백",
        (*video(inner, seconds=6), "-vf", f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={color}", *X264),
    )


def build_items() -> list[Item]:
    """생성 목록(그룹별 하위 폴더)"""
    items: list[Item] = [
        Item("length/tiny_1s.mp4", "길이 1초", (*video(seconds=1), *X264)),
        Item("length/short_5s.mp4", "길이 5초", (*video(seconds=5), *X264)),
        Item("codec/mpeg2.mpg", "MPEG-2(고정 가중치 1.60)", (*video(), "-c:v", "mpeg2video", "-q:v", "4")),
        Item("codec/mjpeg.avi", "MJPEG(인트라 전용)", (*video(), "-c:v", "mjpeg", "-q:v", "5")),
        Item("codec/prores.mov", "ProRes(인트라 전용)", (*video(), "-c:v", "prores_ks", "-profile:v", "1")),
        Item(
            "codec/dnxhd.mov",
            "DNxHD(인트라 전용, 1080p 규격)",
            (*video("1920x1080", 25, 2), "-c:v", "dnxhd", "-b:v", "36M", "-pix_fmt", "yuv422p"),
        ),
        Item("codec/vp8.webm", "VP8(구형 코덱)", (*video(), "-c:v", "libvpx", "-b:v", "500k")),
        Item("codec/flv1.flv", "FLV1(구형 코덱, .flv)", (*video(), "-c:v", "flv", "-q:v", "5")),
        Item("codec/theora.ogv", "Theora(구형 코덱, .ogv)", (*video(), "-c:v", "libtheora", "-q:v", "5")),
        Item("codec/h263.3gp", "H.263 + .3gp", (*video("352x288"), "-c:v", "h263", "-f", "3gp")),
        Item("codec/xvid.avi", "XviD(MPEG-4 Part 2)", (*video(), "-c:v", "libxvid", "-q:v", "5")),
        Item("codec/wmv2.wmv", "WMV2(고정 가중치 1.60, .wmv)", (*video(), "-c:v", "wmv2", "-b:v", "800k")),
        Item("container/h264.mov", "H.264 + .mov 입력", (*video(), *X264)),
        Item("container/h264.ts", "H.264 + .ts", (*video(), *X264, "-f", "mpegts")),
        Item("container/h264_faststart.mp4", "MP4 moov 앞(+faststart)", (*video(), *X264, "-movflags", "+faststart")),
        Item("container/h264_moov_last.mp4", "MP4 moov 뒤(기본)", (*video(), *X264)),
        Item("depth/hevc_10bit.mp4", "HEVC 10비트(합성)", (*video(), "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le")),
        Item("depth/h264_10bit.mkv", "H.264 High10(합성)", (*video(), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le")),
        Item(
            "hdr/hdr10_pq.mp4",
            "HDR10 PQ(정적 메타데이터 근사)",
            (*video(), "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le", "-x265-params", HDR10_X265, "-tag:v", "hvc1"),
        ),
        Item(
            "hdr/hlg_10bit.mp4",
            "HLG 10비트(실제 비트 깊이)",
            (*video(), "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le", "-x265-params", HLG_X265, "-tag:v", "hvc1"),
        ),
        Item(
            "interlaced/interlaced_tff.mp4",
            "인터레이스 TFF",
            (*video("720x576", 25), "-vf", "interlace=scan=tff", "-c:v", "libx264", "-preset", "ultrafast", "-flags", "+ilme+ildct", "-pix_fmt", "yuv420p"),
        ),
        Item(
            "interlaced/interlaced_1080i.ts",
            "인터레이스 1080i + .ts",
            (*video("1920x1080", 25, 2), "-vf", "interlace=scan=tff", "-c:v", "libx264", "-preset", "ultrafast", "-flags", "+ilme+ildct", "-pix_fmt", "yuv420p", "-f", "mpegts"),
        ),
        Item("tracks/multi_audio.mkv", "다중 오디오", (*video(), *tone(440), *tone(880), "-map", "0:v", "-map", "1:a", "-map", "2:a", *X264, "-c:a", "aac")),
        Item("tracks/no_audio.mp4", "오디오 없음", (*video(), *X264, "-an")),
        Item("tracks/audio_only.m4a", "영상 없음(오디오만): 건너뜀 사유 확인", (*tone(seconds=3), "-c:a", "aac")),
        Item("vfr/vfr.mp4", "가변 프레임(VFR)", (*video(rate=30, seconds=6), "-vf", "select='lt(mod(n,9),4)'", "-fps_mode", "vfr", *X264)),
        Item("keyframe/gop_long_10s.mp4", "키프레임 초과(10초 간격)", (*video(seconds=25), "-g", str(LONG_GOP_FRAMES), "-keyint_min", str(LONG_GOP_FRAMES), "-sc_threshold", "0", *X264)),
        Item("keyframe/gop_1s.mp4", "키프레임 정상(1초 간격)", (*video(seconds=6), "-g", "30", "-keyint_min", "30", *X264)),
        Item("wide/aspect_2to1_5120.mp4", "VR 아닌 2:1, 긴 변 5120(VR 오탐 후보)", (*video("5120x2560", 24, 2, "gradients"), *X264)),
        Item("wide/ultrawide_2560x1080.mp4", "21:9 울트라와이드", (*video("2560x1080", 30, 2), *X264)),
        Item("stereo/stereo_left_right.mkv", "Stereo 3D 컨테이너 메타데이터(합성)", (*video("1280x360"), "-metadata:s:v:0", "stereo_mode=left_right", *X264)),
        bars("letterbox_black", "black", "1280x536", "1280x720"),
        bars("pillarbox_black", "black", "960x720", "1280x720"),
        bars("letterbox_gray", "gray", "1280x536", "1280x720"),
        bars("letterbox_white", "white", "1280x536", "1280x720"),
        Item(
            "bars/logo_start_black.mp4",
            "20초 미만 로고 시작(검은 화면에 작은 로고 뒤 본 영상)",
            (
                *video("1280x720", 30, 40),
                "-vf",
                "drawbox=x=0:y=0:w=iw:h=ih:color=black@1:t=fill:enable='lt(t,8)',"
                "drawbox=x=540:y=320:w=200:h=80:color=white@1:t=fill:enable='between(t,1,7)'",
                *X264,
            ),
        ),
    ]
    return items


def font_path() -> str | None:
    """첨부할 글꼴 파일(읽기 전용). 없으면 None"""
    return next((path for path in FONT_CANDIDATES if os.path.exists(path)), None)


def run_ffmpeg(args: Sequence[str], output: Path) -> str | None:
    """FFmpeg 실행. 실패하면 사유 한 줄, 성공하면 None"""
    output.parent.mkdir(parents=True, exist_ok=True)
    command = ["ffmpeg", "-hide_banner", "-v", "error", "-nostdin", "-n", *args, str(output)]
    try:
        result = subprocess.run(command, capture_output=True, timeout=FFMPEG_TIMEOUT_SEC, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        return type(error).__name__
    if result.returncode != 0 or not output.exists():
        lines = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        return lines[-1][:160] if lines else f"exit {result.returncode}"
    return None


def make_rotation(out: Path) -> str | None:
    """세로 영상을 만든 뒤 스트림 복사로 회전 표시 90도를 입힘(회전 표시는 입력 옵션이라 두 단계). 실패 사유 또는 None"""
    upright = out / "_work" / "upright.mp4"
    error = run_ffmpeg((*video("720x1280", seconds=3), *X264), upright)
    if error is None:
        error = run_ffmpeg(("-display_rotation:v:0", "90", "-i", str(upright), "-c", "copy"), out / "rotation" / "rotated_90.mp4")
    shutil.rmtree(out / "_work", ignore_errors=True)
    return error


def make_special(out: Path) -> dict[str, str | None]:
    """FFmpeg 한 번으로 못 만드는 항목(파일명, 손상, 챕터, 첨부, 표지, 대량 폴더)"""
    results: dict[str, str | None] = {}
    base = out / "length" / "tiny_1s.mp4"
    names_dir = out / "names"
    special_names = ("한글 이름 있음.mp4", "with space and (parens) [brackets].mp4", "emoji_\U0001f600_clip.mp4", "-leading_dash.mp4", "=leading_equals.mp4", "+leading_plus.mp4", "@leading_at.mp4", "UPPER_CASE.MP4", "semi;colon&amp,comma'quote.mp4", "x" * 120 + ".mp4")
    if base.exists():
        names_dir.mkdir(parents=True, exist_ok=True)
        for name in special_names:
            try:
                shutil.copyfile(base, names_dir / name)
                results[f"names/{name[:30]}"] = None
            except OSError as error:
                results[f"names/{name[:30]}"] = type(error).__name__
        (names_dir / "case_a").mkdir(exist_ok=True)
        (names_dir / "case_b").mkdir(exist_ok=True)
        shutil.copyfile(base, names_dir / "case_a" / "Same.mp4")
        shutil.copyfile(base, names_dir / "case_b" / "same.mp4")
        results["names/같은 이름 폴더 둘(대소문자 다름)"] = None
        many = out / "many"
        many.mkdir(exist_ok=True)
        for index in range(MANY_FILES_COUNT):
            shutil.copyfile(base, many / f"clip_{index:04d}.mp4")
        results[f"many/{MANY_FILES_COUNT}개"] = None
        damaged = out / "damaged"
        damaged.mkdir(exist_ok=True)
        data = base.read_bytes()
        (damaged / "truncated.mp4").write_bytes(data[: int(len(data) * TRUNCATE_KEEP_RATIO)])
        (damaged / "header_only.mp4").write_bytes(data[:HEADER_ONLY_BYTES])
        (damaged / "zero_bytes.mp4").write_bytes(b"")
        (damaged / "garbage.mp4").write_bytes(random.Random(RANDOM_SEED).randbytes(GARBAGE_BYTES))
        (damaged / "not_a_video.mp4").write_text("plain text renamed to mp4\n", encoding="utf-8")
        results["damaged/5종"] = None
    tracks = out / "tracks"
    source = ("-f", "lavfi", "-i", "testsrc2=640x360:rate=30:duration=5")
    srt = out / "_work" / "sub.srt"
    meta = out / "_work" / "chapters.ffmeta"
    srt.parent.mkdir(parents=True, exist_ok=True)
    srt.write_text(SRT_TEXT, encoding="utf-8")
    meta.write_text(BASE_META_FFMETADATA, encoding="utf-8")
    results["tracks/subtitle.mkv"] = run_ffmpeg((*source, "-i", str(srt), "-map", "0:v", "-map", "1:s", *X264, "-c:s", "srt"), tracks / "subtitle.mkv")
    results["tracks/chapters.mkv"] = run_ffmpeg((*source, "-i", str(meta), "-map_metadata", "1", "-map", "0:v", *X264), tracks / "chapters.mkv")
    results["tracks/chapters.mp4"] = run_ffmpeg((*source, "-i", str(meta), "-map_metadata", "1", "-map", "0:v", *X264), tracks / "chapters.mp4")
    font = font_path()
    if font is None:
        results["tracks/attachment_font.mkv"] = "글꼴 파일 없음"
    else:
        results["tracks/attachment_font.mkv"] = run_ffmpeg(
            (*source, "-attach", font, "-metadata:s:t", "mimetype=application/x-truetype-font", *X264), tracks / "attachment_font.mkv"
        )
    cover = out / "_work" / "cover.png"
    cover_error = run_ffmpeg(("-f", "lavfi", "-i", "color=c=orange:s=300x300:d=1", "-frames:v", "1"), cover)
    if cover_error is None:
        results["tracks/cover.mp4"] = run_ffmpeg(
            (*source, "-i", str(cover), "-map", "0:v", "-map", "1:v", *X264, "-c:v:1", "png", "-disposition:v:1", "attached_pic"), tracks / "cover.mp4"
        )
    else:
        results["tracks/cover.mp4"] = f"표지 이미지 실패: {cover_error}"
    results["rotation/rotated_90.mp4"] = make_rotation(out)
    shutil.rmtree(out / "_work", ignore_errors=True)
    return results


def generate(out: Path, only: Sequence[str] = (), log: Callable[[str], None] = print) -> dict[str, str | None]:
    """목록을 차례로 만들고 항목별 결과(None이면 성공)를 돌려줌"""
    results: dict[str, str | None] = {}
    for item in build_items():
        if only and not any(key in item.path for key in only):
            continue
        results[item.path] = run_ffmpeg(item.args, out / item.path)
        log(f"{'OK  ' if results[item.path] is None else 'FAIL'} {item.path}")
    if not only:
        results.update(make_special(out))
    return results


def main(argv: Sequence[str] | None = None) -> int:
    """진입점"""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="없거나 빈 출력 폴더")
    parser.add_argument("--only", action="append", default=[], help="경로에 이 문자열이 든 항목만 생성(여러 번 지정 가능)")
    args = parser.parse_args(argv)
    out = Path(args.out)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        print("출력 폴더가 이미 있고 비어 있지 않아 중단합니다.", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    results = generate(out, args.only)
    covers = {item.path: item.covers for item in build_items()}
    manifest = [{"path": path, "status": "ok" if error is None else "failed", "reason": error, "covers": covers.get(path, "")} for path, error in results.items()]
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    failed = [entry for entry in manifest if entry["status"] == "failed"]
    print(f"생성 {len(manifest) - len(failed)}개, 실패 {len(failed)}개. 목록은 manifest.json")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""정책 측정의 순수 계산: 지표 로그 해석, 구간/크기 환산, 화질 축 보간, 행 이어 쓰기

- 외부 프로세스나 캐시를 다루지 않아 단위 테스트에서 그대로 부를 수 있음
- `measure_policy`가 곡선 한 점을 기록할 때 이 함수들만 씀
- 측정 구간 상수와 제품 인자 사본을 다루는 헬퍼도 여기서 한 번만 정의해 모든 측정 도구가 공유
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.core.quality_probe import VMAF_THREADS

SEGMENT_START_SEC: float = 10.0
SEGMENT_SEC: float = 6.0
LOW5_FRACTION: float = 0.05
# - 비교 변형 인자에서 빌드가 넣는 덮어쓰기 방지 플래그. 다시 쓰는 비교 행은 이 플래그를 뺌
VARIANT_DROP_FLAGS: tuple[str, ...] = ("-n",)
BYTES_PER_KBPS_NUMERATOR: float = 8.0
BASELINE_QUALITY: float = 22.0
TEN_BIT_PIXEL_FORMAT: str = "yuv420p10le"
SCALE_FLAGS: str = "bicubic"
FAILURE_TAIL_CHARS: int = 400
# - ADOPT 판정에 쓰는 필수 지표: 하나라도 없으면 그 점은 실패로 보고 캐시하지 않음
REQUIRED_METRIC_FIELDS: tuple[str, ...] = ("vmaf", "neg", "vmaf_low5", "xpsnr_y", "ssim", "cambi")


@dataclass(frozen=True, slots=True)
class CurveMetrics:
    """화질 곡선 한 점의 지표 묶음(실패한 지표는 None)"""

    vmaf: float | None = None
    neg: float | None = None
    vmaf_low5: float | None = None
    xpsnr_y: float | None = None
    ssim: float | None = None
    cambi: float | None = None

    def as_fields(self) -> dict[str, float | None]:
        """결과 행에 붙일 지표 키"""
        return {
            "vmaf": self.vmaf,
            "neg": self.neg,
            "vmaf_low5": self.vmaf_low5,
            "xpsnr_y": self.xpsnr_y,
            "ssim": self.ssim,
            "cambi": self.cambi,
        }


def common_geometry(width: int | None, height: int | None) -> str:
    """두 비교 스트림을 같은 크기로 맞추는 필터 조각

    - 축소 변형은 기준 구간과 geometry가 달라 libvmaf와 xpsnr이 프레임 크기 불일치로 실패함
    - 왜곡 스트림을 원본(기준 구간) 크기로 되돌려 같은 크기에서 비교함(docs/policy/calibration.md)
    - 기준 스트림도 같은 필터를 거치지만 원본 크기라 화소는 그대로임
    """
    if width and height:
        return f"scale={width}:{height}:flags={SCALE_FLAGS},"
    return ""


def precision_convert(ten_bit: bool) -> str:
    """10비트 비교에서 양쪽 정밀도를 `yuv420p10le`로 맞추는 조각(docs/policy/calibration.md)"""
    return f"format={TEN_BIT_PIXEL_FORMAT}," if ten_bit else ""


def xpsnr_filter(*, width: int | None = None, height: int | None = None, ten_bit: bool = False) -> str:
    """XPSNR 그래프. `setpts` 없이 크기와 정밀도만 맞춤

    - 실제 mp4에서 `setpts`를 붙이면 FFmpeg가 죽음(0xC0000409)
    """
    geometry = common_geometry(width, height)
    depth = precision_convert(ten_bit)
    return f"[0:v]{geometry}{depth}settb=AVTB[d];[1:v]{geometry}{depth}settb=AVTB[r];[d][r]xpsnr"


def metric_filter(
    model: str,
    log_name: str,
    *,
    width: int | None = None,
    height: int | None = None,
    ten_bit: bool = False,
) -> str:
    """주/보조 지표(VMAF-NEG, VMAF, CAMBI, SSIM)를 한 번에 재는 lavfi 필터 그래프

    - `width`/`height`를 주면 두 스트림을 그 크기로 맞춰 축소 변형도 비교 가능하게 함
    - `ten_bit`이면 양쪽을 `yuv420p10le`로 맞춰 정밀도를 지킴

    - 모델 목록 구분자 `:`는 필터 옵션 값 안에서 역슬래시 한 번만 붙여 이스케이프해야 함(두 번이면 `Option not found`)
    """
    models = f"version={model}\\:name=vmaf|version={model}neg\\:name=neg"
    features = "name=cambi|name=float_ssim"
    geometry = common_geometry(width, height)
    depth = precision_convert(ten_bit)
    return (
        f"[0:v]{geometry}{depth}settb=AVTB,setpts=PTS-STARTPTS[d];"
        f"[1:v]{geometry}{depth}settb=AVTB,setpts=PTS-STARTPTS[r];"
        f"[d][r]libvmaf=model='{models}':feature='{features}':"
        f"log_fmt=json:log_path={log_name}:n_threads={VMAF_THREADS}"
    )

def low5(frames: object) -> float | None:
    """프레임별 VMAF를 오름차순 정렬해 하위 5% 평균(최소 1프레임)"""
    if not isinstance(frames, list):
        return None
    scores: list[float] = []
    for frame in frames:
        if not isinstance(frame, dict):
            continue
        metrics = frame.get("metrics")
        value = metrics.get("vmaf") if isinstance(metrics, dict) else None
        if isinstance(value, (int, float)):
            scores.append(float(value))
    if not scores:
        return None
    scores.sort()
    count = max(1, int(len(scores) * LOW5_FRACTION))
    return sum(scores[:count]) / count


def parse_curve_log(text: str) -> CurveMetrics:
    """libvmaf JSON 로그에서 VMAF, VMAF-NEG, CAMBI, SSIM 평균과 하위 5% VMAF를 읽음"""
    try:
        data: object = json.loads(text)
    except json.JSONDecodeError:
        return CurveMetrics()
    if not isinstance(data, dict):
        return CurveMetrics()
    pooled = data.get("pooled_metrics")
    pooled = pooled if isinstance(pooled, dict) else {}

    def mean(name: str) -> float | None:
        entry = pooled.get(name)
        value = entry.get("mean") if isinstance(entry, dict) else None
        return float(value) if isinstance(value, (int, float)) else None

    return CurveMetrics(
        vmaf=mean("vmaf"),
        neg=mean("neg"),
        vmaf_low5=low5(data.get("frames")),
        ssim=mean("float_ssim"),
        cambi=mean("cambi"),
    )


def parse_xpsnr_y(text: str) -> float | None:
    """xpsnr 필터 stderr의 `XPSNR  y:` 값(FFmpeg는 `XPSNR` 뒤에 공백 두 칸)"""
    match = re.search(r"XPSNR\s+y:[ \t]*([0-9.]+)", text)
    if match is None:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def missing_metrics(metrics: CurveMetrics) -> list[str]:
    """필수 지표 중 값이 없는 항목 이름"""
    fields = metrics.as_fields()
    return [name for name in REQUIRED_METRIC_FIELDS if fields.get(name) is None]


def point_measured(row: dict[str, Any]) -> bool:
    """곡선 행이 성공한 점인지(모든 필수 지표와 양의 패킷 크기)

    - 확장 여부를 정하는 실행 시점 판단과 캐시에서 읽는 요약이 같은 기준을 씀
    - 지표 하나가 빠지거나 실패한 행은 유효점이 아니므로 34, 38 확장과 점 수에 넣지 않음
    """
    code = row.get("exit_code")
    if isinstance(code, int) and code != 0:
        return False
    kbps = row.get("kbps")
    if not isinstance(kbps, (int, float)) or kbps <= 0:
        return False
    return all(isinstance(row.get(name), (int, float)) for name in REQUIRED_METRIC_FIELDS)


def metric_failure_detail(prefix: str, stderr: str) -> str:
    """지표 실패 사유에 실패한 명령의 stderr를 남김(다음 실행에서 원인을 볼 수 있게 함)"""
    tail = stderr.strip()[-FAILURE_TAIL_CHARS:]
    return f"{prefix}\n{tail}" if tail else prefix


def missing_metric_detail(stage: str, stderr: str, missing: Sequence[str]) -> str:
    """필수 지표 누락 사유(무엇이 없고 그 명령이 무엇을 냈는지)"""
    return metric_failure_detail(f"{stage} 누락: {','.join(missing)}", stderr)


def kbps_of(size_bytes: int, duration_sec: float = SEGMENT_SEC) -> float | None:
    """주 영상 패킷 합을 실제 구간 길이로 kbps 환산"""
    if size_bytes <= 0 or duration_sec <= 0:
        return None
    return round(size_bytes * BYTES_PER_KBPS_NUMERATOR / duration_sec / 1000.0, 1)


def segment_bounds(duration_sec: float | None) -> tuple[float, float]:
    """측정 구간: 10초 지점 6초, 16초보다 짧으면 `min(10, 길이 - 6)`, 6초 이하면 전체

    - 길이를 모르면 기본 구간(10초 지점 6초)을 씀
    """
    if duration_sec is None:
        return SEGMENT_START_SEC, SEGMENT_SEC
    if duration_sec <= SEGMENT_SEC:
        return 0.0, duration_sec
    return min(SEGMENT_START_SEC, duration_sec - SEGMENT_SEC), SEGMENT_SEC


def drop_overwrite_flags(args: list[str]) -> list[str]:
    """제품 인자 사본에서 덮어쓰기 방지 플래그(`-n`)를 뺀 목록

    - 변형 비교는 같은 이름의 출력 파일을 다시 쓰므로 `-n`이 있으면 두 번째 실행부터 실패함
    """
    return [argument for argument in args if argument not in VARIANT_DROP_FLAGS]


def set_video_option(args: list[str], flag: str, value: str) -> None:
    """출력 영상 옵션 값 하나를 바꾸고, 없던 옵션이면 인코더 이름 바로 뒤에 넣음"""
    if flag in args:
        args[args.index(flag) + 1] = value
        return
    codec_index = args.index("-c:v:0")
    args[codec_index + 2 : codec_index + 2] = [flag, value]


def parse_packet_bytes(text: str) -> int:
    """`ffprobe -show_entries packet=size` 출력의 패킷 크기 합"""
    total = 0
    for line in text.splitlines():
        token = line.strip()
        if not token:
            continue
        try:
            total += int(token)
        except ValueError:
            return 0
    return total


def parse_packet_times(text: str) -> list[tuple[float, bool]]:
    """`ffprobe -show_entries packet=pts_time,flags -of csv=p=0` 출력을 (시각, 키프레임) 목록으로 해석"""
    entries: list[tuple[float, bool]] = []
    for line in text.splitlines():
        parts = [part.strip() for part in line.strip().split(",")]
        if len(parts) < 2:
            continue
        try:
            moment = float(parts[0])
        except ValueError:
            continue
        entries.append((moment, "K" in parts[1]))
    return entries


def max_keyframe_gap(entries: Sequence[tuple[float, bool]]) -> float | None:
    """키프레임 시각 사이 최대 간격(초). 키프레임이 2개 미만이면 None"""
    moments = sorted(moment for moment, is_key in entries if is_key)
    if len(moments) < 2:
        return None
    return round(max(later - earlier for earlier, later in itertools.pairwise(moments)), 3)


def parse_md5_line(text: str) -> str | None:
    """`ffmpeg -f md5 -` 출력의 마지막 `MD5=...` 값"""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1].split("=")[-1] if lines else None


def points(rows: Sequence[dict[str, Any]], key: str = "neg") -> list[tuple[float, float]]:
    """곡선 행을 (kbps, 지표) 점으로 변환. 값이 없는 행은 버림"""
    result: list[tuple[float, float]] = []
    for row in rows:
        kbps = row.get("kbps")
        metric = row.get(key)
        if isinstance(kbps, (int, float)) and isinstance(metric, (int, float)):
            result.append((float(kbps), float(metric)))
    return result


def metric_pairs(rows: Sequence[dict[str, Any]], key: str) -> list[tuple[float, float]]:
    """곡선 행을 (VMAF-NEG, 지표) 점으로 변환. 둘 중 하나라도 없는 행은 버림"""
    pairs: list[tuple[float, float]] = []
    for row in rows:
        neg = row.get("neg")
        value = row.get(key)
        if isinstance(neg, (int, float)) and isinstance(value, (int, float)):
            pairs.append((float(neg), float(value)))
    return pairs


def interpolate(points_in: Sequence[tuple[float, float]], metric: float) -> float | None:
    """(지표, 값) 점 목록에서 지표 위치의 값을 선형 보간(범위 밖은 None)"""
    ordered = sorted(points_in, key=lambda point: point[0])
    for index in range(len(ordered) - 1):
        low_metric, low_value = ordered[index]
        high_metric, high_value = ordered[index + 1]
        if low_metric <= metric <= high_metric and high_metric > low_metric:
            ratio = (metric - low_metric) / (high_metric - low_metric)
            return low_value + (high_value - low_value) * ratio
    return None


def baseline_neg(base_rows: Sequence[dict[str, Any]]) -> float | None:
    """현행 곡선의 기준 품질값(22) VMAF-NEG. 그 품질값을 잰 행이 없으면 None

    - 다른 품질값에서 보간하지 않음: CAMBI와 하위 5%의 비교 기준은 실제로 잰 현행 22 행이어야 함
    """
    for row in base_rows:
        quality = row.get("quality")
        neg = row.get("neg")
        if isinstance(quality, (int, float)) and float(quality) == BASELINE_QUALITY:
            return float(neg) if isinstance(neg, (int, float)) else None
    return None


def cambi_delta(
    base_rows: Sequence[dict[str, Any]],
    cand_rows: Sequence[dict[str, Any]],
    key: str = "cambi",
    *,
    anchor_neg: float | None = None,
) -> float | None:
    """현행 22의 VMAF-NEG와 같은 화질에서 보간한 후보 지표와 현행 지표의 차(후보 - 현행)

    - 같은 화질 점은 `anchor_neg`(현행 22의 VMAF-NEG)이며, 기준 행이 없어 앵커가 없으면 보조 비교를 하지 않음
    """
    if anchor_neg is None:
        return None
    base_pairs = metric_pairs(base_rows, key)
    cand_pairs = metric_pairs(cand_rows, key)
    if len(base_pairs) < 2 or len(cand_pairs) < 2:
        return None
    cand_value = interpolate(cand_pairs, anchor_neg)
    base_value = interpolate(base_pairs, anchor_neg)
    if cand_value is None or base_value is None:
        return None
    return cand_value - base_value


def paired_time_seconds(
    base_rows: Sequence[dict[str, Any]], cand_rows: Sequence[dict[str, Any]]
) -> tuple[float, float]:
    """양쪽에 모두 측정된 품질값에서만 더한 (현행, 후보) 소요 시간 합

    - 34, 38처럼 한쪽만 늘린 점은 어느 쪽 합에도 넣지 않아 같은 조건의 시간을 비교함
    - 품질값이 없는 행은 짝을 지을 수 없으므로 두 합 모두에서 뺌
    """
    base_seconds: dict[float, float] = {}
    for row in base_rows:
        quality = row.get("quality")
        if isinstance(quality, (int, float)):
            base_seconds[float(quality)] = float(row.get("encode_sec") or 0.0)
    base_total = 0.0
    cand_total = 0.0
    for row in cand_rows:
        quality = row.get("quality")
        if not isinstance(quality, (int, float)) or float(quality) not in base_seconds:
            continue
        base_total += base_seconds.pop(float(quality))
        cand_total += float(row.get("encode_sec") or 0.0)
    return base_total, cand_total


def time_ratio_of(rows: Sequence[dict[str, Any]]) -> float:
    """조정용 합계 기준 후보/현행 시간 비율(현행 합계가 0이면 1.0)"""
    base = sum(float(row.get("base_seconds") or 0.0) for row in rows)
    candidate = sum(float(row.get("candidate_seconds") or 0.0) for row in rows)
    return candidate / base if base > 0 else 1.0


def worst_of(rows: Sequence[dict[str, Any]]) -> float | None:
    """BD-Rate 최댓값(가장 나쁜 표본)"""
    values = [float(row["bd_rate"]) for row in rows if row.get("bd_rate") is not None]
    return max(values) if values else None


def median_bd_rate(rows: Sequence[dict[str, Any]]) -> float | None:
    """BD-Rate 중앙값"""
    values = [float(row["bd_rate"]) for row in rows if row.get("bd_rate") is not None]
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 == 1 else (ordered[middle - 1] + ordered[middle]) / 2.0


def row_identity(row: dict[str, Any]) -> tuple[Any, ...]:
    """이어 쓰기에서 같은 측정으로 볼 키

    - 곡선 행은 (표본, 인코더, 변형, 품질)
    - decode 행은 표본마다 한 행이라 `clip`만 씀(변형/품질 열이 없음)
    - constants 행은 인코더마다 한 행이라 `encoder`만 씀(인코더별로 돌려도 행이 남게)
    - summary 행은 변형마다 한 행이라 `variant`만 씀
    """
    if "quality" in row:
        return (row.get("clip"), row.get("encoder"), row.get("variant"), row.get("quality"))
    if "hw_md5" in row or "sw_md5" in row:
        return ("decode", row.get("clip"))
    if "variant" in row:
        return (row.get("variant"),)
    if "encoder" in row:
        return ("constants", row.get("encoder"))
    return ("variant",)


def merge_records(path: Path, records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """이전 결과 파일의 행을 유지한 채 새 행으로 덮어씀(새 행이 없으면 빈 목록을 돌려줌)"""
    previous: list[dict[str, Any]] = []
    if path.is_file():
        try:
            loaded: object = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            loaded = None
        if isinstance(loaded, list):
            previous = [row for row in loaded if isinstance(row, dict)]
    merged: dict[tuple[Any, ...], dict[str, Any]] = {row_identity(row): row for row in previous}
    for row in records:
        merged[row_identity(row)] = row
    return list(merged.values())

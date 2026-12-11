"""6b 검토 실행 검증(E2E) 측정: 결과 정책, 게이트 목적, 이름 충돌, 디스크 부족, 중단과 재개

- 입력은 `measure_encode_scenarios.make_sources`가 만든 합성 파일을 작업 폴더 안에서만 복사해 씀
- 실행은 실제 `EncodeRunner`를 쓰고, 테스트는 실행 함수를 바꿔 끼워 FFmpeg 없이 행 구성만 검증
- 결과는 `<work>/e2e_6b.json`에 모으고 행마다 한 줄씩 출력
- 실행 예: python -I -X utf8 scripts/measure_e2e_6b.py all --work <작업 폴더>
"""

import argparse
import json
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, TypeAlias
from unittest import mock

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.measure_encode_scenarios import (  # noqa: E402
    PROBE_ARGS,
    fresh_folder,
    make_job,
    run_batch,
    settings,
    sha256,
)

from src.core.analysis.prober import run_ffprobe  # noqa: E402
from src.core.config import (  # noqa: E402
    RESULT_POLICY_ARCHIVE,
    RESULT_POLICY_SEPARATE,
    VALID_NAME_CONFLICT_POLICIES,
    VALID_RESULT_POLICIES,
)
from src.core.encode.encode_gate import GatePurpose  # noqa: E402
from src.core.encode.encode_paths import archive_path_of, in_place_output_path, resolve_output_path  # noqa: E402
from src.core.encode_tag import parse_encode_tag  # noqa: E402
from src.core.mp4_xtra import XTRA_ENCODE_DETAIL_NAME, read_mp4_xtra_items  # noqa: E402
from src.service.encode.encode_history import EncodeHistory  # noqa: E402
from src.service.encode.encode_job import EncodeJob, EncodeSettings  # noqa: E402
from src.service.encode.encode_resume import prepare_resume  # noqa: E402
from src.service.encode.encode_service import EncodeRunner  # noqa: E402

RESULT_JSON_NAME: str = "e2e_6b.json"
WORK_SECTION: str = "e2e"
DB_DIRNAME: str = "_db"
SOURCE_DIRNAME: str = "src"
INPUT_DIRNAME: str = "input"
PLAIN_SOURCE: str = "s_plain.mp4"
LONG_SOURCE: str = "s_long_1080.mp4"
PART_SUFFIX: str = ".part"
MP4_MOV_SUFFIXES: frozenset[str] = frozenset({".mp4", ".mov"})
PREEXISTING_BYTES: bytes = b"0123456789"
CANCEL_AFTER_SEC: float = 3.0
RESUME_TIMEOUT_SEC: float = 600.0
DISK_USAGE_TARGET: str = "src.service.encode.encode_service.shutil.disk_usage"
# - 별도 출력의 이름 충돌 행에서 쓰는 배치 하위 폴더 이름(시각 표기와 같은 모양, 실행 사이에 고정)
BATCH_SUBDIR: str = "2026-01-01_0000_hevc_cq22"
# - 별도 출력의 이름 충돌은 설정 기본값(끔)과 배치 하위 폴더를 켠 경우를 모두 측정
CONFLICT_BATCH_DIRNAMES: tuple[str, ...] = ("", BATCH_SUBDIR)


@dataclass(frozen=True, slots=True)
class ItemResult:
    """배치 한 항목의 끝 상태와 기록된 경로(실행기 기록에서 옮긴 값)"""

    state: str
    reason: str
    output_path: str | None
    archive_path: str | None


ExecuteBatch: TypeAlias = Callable[[Path, Path, EncodeSettings, EncodeJob], ItemResult]
JobFactory: TypeAlias = Callable[[Path, Path, GatePurpose], EncodeJob]


def source_dir(work: Path) -> Path:
    """합성 입력이 있는 폴더(측정 스크립트가 만든 `src`, 없으면 `input`)"""
    src = work / SOURCE_DIRNAME
    if (src / PLAIN_SOURCE).exists():
        return src
    return work / INPUT_DIRNAME


def run_batch_one(work: Path, folder: Path, batch_settings: EncodeSettings, job: EncodeJob) -> ItemResult:
    """항목 하나짜리 배치를 실행하고 기록된 끝 상태를 돌려줌"""
    history_path = work / WORK_SECTION / DB_DIRNAME / f"{folder.name}.sqlite3"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    if history_path.exists():
        history_path.unlink()
    runner, history, batch_id = run_batch(history_path, batch_settings, folder, [job])
    try:
        runner.run(batch_id)
        row = history.get_item(batch_id, job.source_path)
    finally:
        history.close()
    if row is None:
        return ItemResult("missing", "", None, None)
    return ItemResult(row.state.value, row.reason, row.output_path, row.archive_path)


def leftover_parts(folder: Path) -> list[str]:
    """폴더 아래 남은 임시 파일 경로(그 폴더 기준 상대 posix 표기)"""
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob(f"*{PART_SUFFIX}"))


def output_has_encode_tag(path: Path) -> bool:
    """결과 파일에 처리 표식이 있는지(MP4/MOV는 Xtra 상세 값, 그 밖은 컨테이너 태그)"""
    if path.suffix.lower() in MP4_MOV_SUFFIXES:
        return any(
            item.name == XTRA_ENCODE_DETAIL_NAME and bool(item.texts())
            for item in read_mp4_xtra_items(str(path))
        )
    probe = run_ffprobe(str(path), extra_args=PROBE_ARGS)
    fmt = probe.get("format")
    tags = fmt.get("tags") if isinstance(fmt, dict) else None
    tag_map = tags if isinstance(tags, dict) else {}
    return parse_encode_tag(tag_map) is not None


def rel_path(work: Path, path: str | None) -> str | None:
    """기록 경로를 작업 폴더 기준 상대 posix 표기로 바꿈(폴더 밖이면 그대로)"""
    if path is None:
        return None
    try:
        return Path(path).resolve().relative_to(work.resolve()).as_posix()
    except ValueError:
        return path


def policy_row(
    work: Path,
    folder: Path,
    result_policy: str,
    purpose_value: str,
    source: Path,
    digest_before: str,
    outcome: ItemResult,
) -> dict[str, Any]:
    """원본과 결과의 해시, 경로, 크기, 임시 파일, 처리 표식을 한 행으로 모음"""
    archive = Path(outcome.archive_path) if outcome.archive_path is not None else None
    output = Path(outcome.output_path) if outcome.output_path is not None else None
    archive_exists = archive is not None and archive.exists()
    output_exists = output is not None and output.exists()
    return {
        "result_policy": result_policy,
        "purpose": purpose_value,
        "state": outcome.state,
        "reason": outcome.reason,
        "source": source.name,
        "source_sha256_before": digest_before,
        "source_sha256_after": sha256(source) if source.exists() else None,
        "archive_path": rel_path(work, outcome.archive_path),
        "archive_sha256": sha256(archive) if archive is not None and archive_exists else None,
        "output_path": rel_path(work, outcome.output_path),
        "output_size": output.stat().st_size if output_exists and output is not None else None,
        "leftover_parts": leftover_parts(folder),
        "output_has_tag": output_has_encode_tag(output) if output_exists and output is not None else None,
    }


def missing_row(result_policy: str, purpose_value: str, name: str) -> dict[str, Any]:
    """입력 파일이 없을 때 자리 표시 행(다른 행과 같은 키를 유지)"""
    return {
        "result_policy": result_policy,
        "purpose": purpose_value,
        "state": "missing_source",
        "reason": f"{name} 없음",
        "source": name,
        "source_sha256_before": None,
        "source_sha256_after": None,
        "archive_path": None,
        "archive_sha256": None,
        "output_path": None,
        "output_size": None,
        "leftover_parts": [],
        "output_has_tag": None,
    }


def policy_rows(
    work: Path,
    execute: ExecuteBatch = run_batch_one,
    job_factory: JobFactory = make_job,
    clip: Path | None = None,
) -> list[dict[str, Any]]:
    """결과 정책 3종 x 게이트 목적 4종 행을 만듦

    - clip을 주면 원본 보관 x 키프레임 교정 행만 그 사본으로 실행(실물 확인용)
    """
    src = source_dir(work)
    base = work / WORK_SECTION / "policies"
    rows: list[dict[str, Any]] = []
    for policy in VALID_RESULT_POLICIES:
        for purpose in GatePurpose:
            use_clip = clip is not None and policy == RESULT_POLICY_ARCHIVE and purpose is GatePurpose.KEYFRAME_FIX
            name = clip.name if use_clip and clip is not None else PLAIN_SOURCE
            row_src = work / INPUT_DIRNAME if use_clip else src
            if not (row_src / name).exists():
                rows.append(missing_row(policy, purpose.value, name))
                continue
            folder = fresh_folder(base, f"{policy}_{purpose.value}", [name], row_src)
            source = folder / name
            digest_before = sha256(source)
            outcome = execute(work, folder, replace(settings(1), result_policy=policy), job_factory(source, folder, purpose))
            rows.append(policy_row(work, folder, policy, purpose.value, source, digest_before, outcome))
    return rows


def computed_output_path(job: EncodeJob, batch_settings: EncodeSettings, container: str) -> str:
    """같은 이름 정책을 반영하지 않은 기준 결과 경로(배치 하위 폴더만 적용)

    - 실제 결과 경로를 정할 때와 같은 함수에 exists 미검출을 넣어 기준 후보를 얻음
    """
    return resolve_output_path(
        source_path=job.source_path,
        root_dir=job.root_dir,
        output_dirname=batch_settings.output_dirname,
        container=container,
        name_conflict=batch_settings.name_conflict,
        result_policy=batch_settings.result_policy,
        batch_dirname=batch_settings.batch_dirname,
        exists=lambda _path: False,
    ) or in_place_output_path(job.source_path, container)


def conflict_rows(
    work: Path,
    execute: ExecuteBatch = run_batch_one,
    job_factory: JobFactory = make_job,
    container: str = "mp4",
) -> list[dict[str, Any]]:
    """결과 정책(별도 출력, 원본 보관) x 이름 충돌 정책 3종 행을 만듦

    - 배치 전에 별도 출력은 기준 결과 경로, 원본 보관은 보관 경로에 10바이트 파일을 미리 둠
    - 원본 경로에는 미리 두지 않음(원본 보관의 결과 경로가 원본 경로이므로 이름 충돌이 적용되지 않음)
    - 별도 출력 행은 배치 하위 폴더 설정 기본값(끔)과 켠 경우를 모두 실행해, 폴더가 한 단계 들어간
      자리에서도 같은 이름 처리 정책이 적용되는지 확인
    """
    src = source_dir(work)
    base = work / WORK_SECTION / "conflicts"
    rows: list[dict[str, Any]] = []
    for policy in (RESULT_POLICY_SEPARATE, RESULT_POLICY_ARCHIVE):
        batch_dirnames = CONFLICT_BATCH_DIRNAMES if policy == RESULT_POLICY_SEPARATE else ("",)
        for batch_dirname in batch_dirnames:
            for conflict in VALID_NAME_CONFLICT_POLICIES:
                if not (src / PLAIN_SOURCE).exists():
                    row = missing_row(policy, GatePurpose.KEYFRAME_FIX.value, PLAIN_SOURCE)
                    row.update({"name_conflict": conflict, "preexisting_path": None,
                                "preexisting_sha256_before": None, "preexisting_sha256_after": None})
                    rows.append(row)
                    continue
                label = f"{policy}_{conflict}" if not batch_dirname else f"{policy}_{conflict}_subdir"
                folder = fresh_folder(base, label, [PLAIN_SOURCE], src)
                source = folder / PLAIN_SOURCE
                digest_before = sha256(source)
                batch_settings = replace(settings(1), result_policy=policy, name_conflict=conflict)
                if batch_dirname:
                    batch_settings = replace(batch_settings, batch_dirname=batch_dirname)
                job = job_factory(source, folder, GatePurpose.KEYFRAME_FIX)
                if policy == RESULT_POLICY_ARCHIVE:
                    preexisting = Path(archive_path_of(str(source), batch_settings.archive_dirname))
                else:
                    preexisting = Path(computed_output_path(job, batch_settings, container))
                preexisting.parent.mkdir(parents=True, exist_ok=True)
                preexisting.write_bytes(PREEXISTING_BYTES)
                digest_preexisting = sha256(preexisting)
                outcome = execute(work, folder, batch_settings, job)
                row = policy_row(work, folder, policy, GatePurpose.KEYFRAME_FIX.value, source, digest_before, outcome)
                row["name_conflict"] = conflict
                row["preexisting_path"] = rel_path(work, str(preexisting))
                row["preexisting_sha256_before"] = digest_preexisting
                row["preexisting_sha256_after"] = sha256(preexisting) if preexisting.exists() else None
                rows.append(row)
    return rows


def disk_rows(
    work: Path,
    execute: ExecuteBatch = run_batch_one,
    job_factory: JobFactory = make_job,
) -> list[dict[str, Any]]:
    """디스크 여유 공간을 0으로 보고하는 한 배치의 결과 행을 만듦"""
    src = source_dir(work)
    rows: list[dict[str, Any]] = []
    if not (src / PLAIN_SOURCE).exists():
        return [{
            "result_policy": RESULT_POLICY_SEPARATE,
            "state": "missing_source",
            "reason": f"{PLAIN_SOURCE} 없음",
            "source": PLAIN_SOURCE,
            "source_sha256_before": None,
            "source_sha256_after": None,
            "leftover_parts": [],
        }]
    folder = fresh_folder(work / WORK_SECTION, "disk", [PLAIN_SOURCE], src)
    source = folder / PLAIN_SOURCE
    digest_before = sha256(source)
    batch_settings = replace(settings(1), result_policy=RESULT_POLICY_SEPARATE)
    job = job_factory(source, folder, GatePurpose.KEYFRAME_FIX)
    with zero_disk_usage():
        outcome = execute(work, folder, batch_settings, job)
    rows.append({
        "result_policy": RESULT_POLICY_SEPARATE,
        "state": outcome.state,
        "reason": outcome.reason,
        "source": source.name,
        "source_sha256_before": digest_before,
        "source_sha256_after": sha256(source) if source.exists() else None,
        "leftover_parts": leftover_parts(folder),
    })
    return rows


@contextmanager
def zero_disk_usage() -> Generator[None, None, None]:
    """`encode_service`가 보는 disk_usage를 여유 공간 0으로 바꿔 끼우고 끝나면 되돌림"""
    real_disk_usage = shutil.disk_usage

    def fake(path: str) -> Any:
        return real_disk_usage(path)._replace(free=0)

    with mock.patch(DISK_USAGE_TARGET, side_effect=fake):
        yield


def resume_row(
    work: Path,
    folder: Path,
    source: Path,
    digest_before: str,
    archive_dirname: str,
    state: str,
    reason: str,
) -> dict[str, Any]:
    """재개 뒤 상태, 보관 파일 해시 대조, 남은 임시 파일을 한 행으로 모음"""
    archive = Path(archive_path_of(str(source), archive_dirname))
    return {
        "purpose": GatePurpose.KEYFRAME_FIX.value,
        "state": state,
        "reason": reason,
        "source": source.name,
        "archive_path": rel_path(work, str(archive)),
        "archive_sha256": sha256(archive) if archive.exists() else None,
        "archive_matches_original": archive.exists() and sha256(archive) == digest_before,
        "leftover_parts": leftover_parts(folder),
    }


def resume_rows(
    work: Path,
    job_factory: JobFactory = make_job,
) -> list[dict[str, Any]]:
    """즉시 중지 뒤 이어서 인코딩: 원본 보관 해시와 남은 임시 파일을 확인

    - 적어도 하나의 항목이 배치에서 실제로 실행되기 전에 취소되면 재개 대상이 남음
    - 이력 연결을 닫았다 다시 열어 앱 재시작과 같은 조건에서 prepare_resume을 부름
    """
    src = source_dir(work)
    rows: list[dict[str, Any]] = []
    if not (src / LONG_SOURCE).exists():
        return [{
            "purpose": GatePurpose.KEYFRAME_FIX.value,
            "state": "missing_source",
            "reason": f"{LONG_SOURCE} 없음",
            "source": LONG_SOURCE,
            "archive_path": None,
            "archive_sha256": None,
            "archive_matches_original": None,
            "leftover_parts": [],
        }]
    folder = fresh_folder(work / WORK_SECTION, "resume", [LONG_SOURCE], src)
    source = folder / LONG_SOURCE
    digest_before = sha256(source)
    history_path = work / WORK_SECTION / DB_DIRNAME / "resume.sqlite3"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    if history_path.exists():
        history_path.unlink()
    job = job_factory(source, folder, GatePurpose.KEYFRAME_FIX)
    batch_settings = replace(settings(1), result_policy=RESULT_POLICY_ARCHIVE)
    runner, history, batch_id = run_batch(history_path, batch_settings, folder, [job])
    worker = threading.Thread(target=runner.run, args=(batch_id,))
    worker.start()
    time.sleep(CANCEL_AFTER_SEC)
    runner.cancel_all()
    worker.join(timeout=RESUME_TIMEOUT_SEC)
    history.close()
    history = EncodeHistory(str(history_path))
    try:
        prepare_resume(history, batch_id, batch_settings.args_revision)
        runner2 = EncodeRunner(history, batch_settings, cpu_count=os.cpu_count() or 1)
        runner2.run(batch_id)
        row = history.get_item(batch_id, str(source))
    finally:
        history.close()
    rows.append(resume_row(work, folder, source, digest_before, batch_settings.archive_dirname,
                           row.state.value if row is not None else "missing",
                           row.reason if row is not None else ""))
    return rows


def write_report(work: Path, report: dict[str, Any]) -> Path:
    """행 묶음을 `<work>/e2e_6b.json`에 합쳐 씀(기존 묶음은 유지)"""
    out = work / RESULT_JSON_NAME
    existing: dict[str, Any] = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    existing.update(report)
    out.write_text(json.dumps(existing, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def print_rows(name: str, rows: list[dict[str, Any]]) -> None:
    """행마다 한 줄씩 출력"""
    for row in rows:
        print(f"{name} {json.dumps(row, ensure_ascii=False)}", flush=True)


def copy_clip(work: Path, clip: Path) -> Path:
    """클립 사본을 `<work>/input/`에 두고 그 경로를 돌려줌"""
    target_dir = work / INPUT_DIRNAME
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / clip.name
    if clip.resolve() != target.resolve():
        target.write_bytes(clip.read_bytes())
    return target


def main() -> None:
    """E2E 하위 명령 진입점(policies, conflicts, disk, resume, all)"""
    parser = argparse.ArgumentParser(description="6b 실행 검증 측정")
    parser.add_argument("command", choices=["policies", "conflicts", "disk", "resume", "all"])
    parser.add_argument("--work", required=True)
    parser.add_argument("--clip", default=None)
    args = parser.parse_args()
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    clip = copy_clip(work, Path(args.clip)) if args.clip else None
    steps: dict[str, Callable[[], list[dict[str, Any]]]] = {
        "policies": lambda: policy_rows(work, clip=clip),
        "conflicts": lambda: conflict_rows(work),
        "disk": lambda: disk_rows(work),
        "resume": lambda: resume_rows(work),
    }
    selected = list(steps) if args.command == "all" else [args.command]
    report: dict[str, Any] = {}
    for name in selected:
        rows = steps[name]()
        report[name] = rows
        print_rows(name, rows)
    write_report(work, report)


if __name__ == "__main__":
    main()

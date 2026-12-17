"""인코딩 결과, 보관, 같은 이름 처리 경로 계산 모듈

- 순수 계산만 포함하며 파일 존재 여부는 호출자가 `exists`로 주입
- 결과 파일은 `<이름>.<확장자>.part` 임시 파일을 거쳐 최종 경로로 배치
"""

import os
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import datetime

from src.core.config import (
    NAME_CONFLICT_NUMBER,
    NAME_CONFLICT_OVERWRITE,
    NAME_CONFLICT_SKIP,
    PREVIOUS_OUTPUT_DIRNAME,
    RESULT_POLICY_SEPARATE,
    ExecutionConfig,
)
from src.core.encoder_specs import get_encode_codec_family, get_encoder_spec

PART_SUFFIX: str = ".part"
MAX_NUMBERED_CANDIDATES: int = 999
CONTAINER_EXTENSIONS: dict[str, str] = {"mp4": ".mp4", "mkv": ".mkv", "mov": ".mov"}
# - 인코더 정의에 품질 옵션이 없을 때 배치 하위 폴더 이름에 쓰는 기본 표식
DEFAULT_QUALITY_TOKEN: str = "cq"
# - 배치 하위 폴더 이름의 날짜와 시각 토큰 형식(로컬 시각)
BATCH_DATE_FORMAT: str = "%Y-%m-%d"
BATCH_TIME_FORMAT: str = "%H%M"
# - 배치 하위 폴더 이름 템플릿의 토큰 이름. 템플릿 문자열은 이 토큰을 자리표시자로 씀
BATCH_TOKEN_DATE: str = "date"
BATCH_TOKEN_TIME: str = "time"
BATCH_TOKEN_CODEC: str = "codec"
BATCH_TOKEN_QUALITY: str = "quality"
BATCH_DIRNAME_TEMPLATE: str = (
    f"{{{BATCH_TOKEN_DATE}}}_{{{BATCH_TOKEN_TIME}}}_{{{BATCH_TOKEN_CODEC}}}_{{{BATCH_TOKEN_QUALITY}}}"
)
# - 파일 이름에 쓸 수 없는 문자(경로 구분자, Windows 예약 문자, 공백, 점). 이름에 들어오면 밑줄로 바꿈
FORBIDDEN_FILENAME_CHARS: frozenset[str] = frozenset('<>:"/\\|?* .')


def excluded_folder_names(execution: ExecutionConfig) -> tuple[str, ...]:
    """스캔에서 빼야 할 인코딩 폴더 이름(보관 폴더, 별도 출력 폴더, 예전 기본 출력 폴더)"""
    names = (
        execution.archive_dirname.strip(),
        execution.output_dirname.strip(),
        PREVIOUS_OUTPUT_DIRNAME,
    )
    return tuple(dict.fromkeys(name for name in names if name))


def in_place_output_path(source_path: str, container: str) -> str:
    """원본과 같은 폴더에 확장자만 컨테이너에 맞춘 결과 경로"""
    stem = os.path.splitext(os.path.basename(source_path))[0]
    return os.path.join(os.path.dirname(source_path), stem + CONTAINER_EXTENSIONS[container])


def archive_path_of(source_path: str, archive_dirname: str) -> str:
    """원본을 옮겨 둘 보관 폴더 경로(같은 폴더 하위)"""
    return os.path.join(os.path.dirname(source_path), archive_dirname, os.path.basename(source_path))


def separate_output_path(
    source_path: str,
    root_dir: str,
    output_dirname: str,
    container: str,
    batch_dirname: str = "",
) -> str:
    """작업 폴더 기준 상대 경로를 그대로 살린 별도 출력 폴더 경로

    - batch_dirname이 있으면 출력 폴더 바로 아래에 그 이름의 하위 폴더를 한 단계 넣음
    """
    relative_dir, name = os.path.split(os.path.relpath(source_path, root_dir))
    stem = os.path.splitext(name)[0]
    return os.path.join(
        root_dir,
        output_dirname,
        batch_dirname,
        relative_dir,
        stem + CONTAINER_EXTENSIONS[container],
    )


def _quality_token(quality: float) -> str:
    """폴더 이름에 쓰도록 품질값을 정규화. 소수점은 p, 음수 부호는 m으로 바꿈(22.5 -> 22p5)"""
    text = f"{quality:.2f}".rstrip("0").rstrip(".")
    return text.replace(".", "p").replace("-", "m")


@dataclass(frozen=True, slots=True)
class _BatchDirInput:
    """배치 하위 폴더 이름 토큰에 넘기는 입력 값"""

    started: datetime
    encoder: str
    baseline_cq: float


def _quality_prefix(encoder: str) -> str:
    """배치 하위 폴더 이름의 품질 표식. 인코더 품질 옵션이 없으면 기본 표식"""
    spec = get_encoder_spec(encoder)
    if spec is None or not spec.quality_option:
        return DEFAULT_QUALITY_TOKEN
    return spec.quality_option.strip("-").split(":")[0] or DEFAULT_QUALITY_TOKEN


def _date_token(values: _BatchDirInput) -> str:
    """배치 하위 폴더 날짜 토큰(YYYY-MM-DD)"""
    return values.started.strftime(BATCH_DATE_FORMAT)


def _time_token(values: _BatchDirInput) -> str:
    """배치 하위 폴더 시각 토큰(HHMM)"""
    return values.started.strftime(BATCH_TIME_FORMAT)


def _codec_token(values: _BatchDirInput) -> str:
    """배치 하위 폴더 코덱 계열 토큰"""
    return get_encode_codec_family(values.encoder)


def _quality_dir_token(values: _BatchDirInput) -> str:
    """배치 하위 폴더 품질 토큰. 품질 옵션 표식과 정규화한 화질 기준값을 붙임"""
    return f"{_quality_prefix(values.encoder)}{_quality_token(values.baseline_cq)}"


_BATCH_TOKEN_RESOLVERS: dict[str, Callable[[_BatchDirInput], str]] = {
    BATCH_TOKEN_DATE: _date_token,
    BATCH_TOKEN_TIME: _time_token,
    BATCH_TOKEN_CODEC: _codec_token,
    BATCH_TOKEN_QUALITY: _quality_dir_token,
}


def _safe_batch_dirname(name: str) -> str:
    """파일 이름에 쓸 수 없는 문자를 밑줄로 바꿔 배치 하위 폴더 이름에 넣지 않음"""
    return "".join(
        "_" if char in FORBIDDEN_FILENAME_CHARS or ord(char) < 32 else char
        for char in name
    )


def _assemble_batch_subdir(template: str, values: _BatchDirInput) -> str:
    """토큰 변환기로 템플릿의 자리표시자를 채워 배치 하위 폴더 이름을 만듦"""
    resolved = {token: resolver(values) for token, resolver in _BATCH_TOKEN_RESOLVERS.items()}
    return _safe_batch_dirname(template.format_map(resolved))


def batch_subdir_for(
    encoder: str, baseline_cq: float, started_at: datetime | None = None
) -> str:
    """배치 결과를 모을 하위 폴더 이름(예: 2026-12-11_1430_hevc_cq22)

    - 토큰 변환기로 배치를 시작한 로컬 시각, 코덱 계열, 품질 옵션 표식과 화질 기준값을 채움
    - 영상별 적용 품질값이 저화질 보호로 달라도 한 배치의 결과가 한 폴더에 모이도록 기준값만 씀
    - 파일 이름에 쓸 수 없는 문자는 넣지 않음
    """
    started = datetime.now() if started_at is None else started_at
    values = _BatchDirInput(started=started, encoder=encoder, baseline_cq=baseline_cq)
    return _assemble_batch_subdir(BATCH_DIRNAME_TEMPLATE, values)


def unique_batch_subdir(
    subdir: str,
    output_dirname: str,
    root_dirs: Iterable[str],
    exists: Callable[[str], bool],
) -> str:
    """이번 배치가 쓸 하위 폴더 이름. 작업 폴더의 출력 폴더 아래에 같은 이름이 있으면 _2, _3을 붙임"""
    roots = tuple(dict.fromkeys(root_dirs))
    name = subdir
    number = 2
    while any(exists(os.path.join(root, output_dirname, name)) for root in roots):
        name = f"{subdir}_{number}"
        number += 1
    return name


def path_key(path: str) -> str:
    """경로 비교용 키(대소문자와 구분자 차이 무시). 배치 안에서 이미 쓴 결과 경로 표시에 씀"""
    return os.path.normcase(os.path.normpath(path))


def numbered_candidate(path: str, number: int) -> str:
    """번호를 붙인 후보 경로, 예: `영상.mp4` -> `영상 (1).mp4`"""
    directory, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    return os.path.join(directory, f"{stem} ({number}){ext}")


def choose_free_path(
    candidate: str,
    name_conflict: str,
    exists: Callable[[str], bool],
) -> str | None:
    """같은 이름 처리 정책에 따라 쓸 수 있는 경로를 고름. 쓸 수 없으면 None

    - 건너뜀 정책: 이름이 있으면 None
    - 번호 정책: 번호를 붙여 비어 있는 첫 경로, 후보가 모두 찼으면 None
    - 그 밖의 값과 덮어쓰기 정책: 기존 파일을 지키기 위해 None(덮어쓰기는 `resolve_output_path`가 처리)
    """
    if not exists(candidate):
        return candidate
    if name_conflict == NAME_CONFLICT_SKIP:
        return None
    if name_conflict != NAME_CONFLICT_NUMBER:
        return None
    for number in range(1, MAX_NUMBERED_CANDIDATES + 1):
        numbered = numbered_candidate(candidate, number)
        if not exists(numbered):
            return numbered
    return None


def resolve_output_path(
    *,
    source_path: str,
    root_dir: str,
    output_dirname: str,
    container: str,
    name_conflict: str,
    result_policy: str,
    batch_dirname: str = "",
    exists: Callable[[str], bool],
    reserved: Collection[str] = (),
) -> str | None:
    """같은 이름 처리 정책까지 반영한 결과 파일 최종 경로. 쓸 수 있는 경로가 없으면 None

    - 덮어쓰기는 별도 폴더에 저장 결과 파일에만 적용하고, 다른 결과 처리 방식에서는 무시해 기존
      번호 규칙으로 동작(원본 보관 폴더와 원본은 어떤 경우에도 덮어쓰지 않음)
    - 배치 하위 폴더는 호출자가 정한 이름(batch_dirname)을 별도 폴더에 저장 결과에만 넣고, 그 안에도
      같은 이름 처리 선택을 그대로 적용
    - 덮어쓰기는 이번 배치 전부터 있던 파일만 교체한다. reserved(이번 배치가 이미 쓴 경로 키)에
      든 경로는 번호 규칙으로 물러나 같은 배치의 다른 항목 결과를 지우지 않음
    - 덮어쓰기는 경로만 돌려주며, 실제 교체는 사후 검증을 통과한 뒤 배치 단계가 함
    """
    effective = name_conflict
    if result_policy != RESULT_POLICY_SEPARATE:
        batch_dirname = ""
        if effective == NAME_CONFLICT_OVERWRITE:
            effective = NAME_CONFLICT_NUMBER
    if result_policy == RESULT_POLICY_SEPARATE:
        candidate = separate_output_path(
            source_path, root_dir, output_dirname, container, batch_dirname=batch_dirname
        )
    else:
        candidate = in_place_output_path(source_path, container)
    if path_key(candidate) == path_key(source_path):
        return candidate
    if effective == NAME_CONFLICT_OVERWRITE and path_key(candidate) not in reserved:
        return candidate
    if effective == NAME_CONFLICT_OVERWRITE:
        effective = NAME_CONFLICT_NUMBER
    return choose_free_path(candidate, effective, exists)


def part_path_of(output_path: str) -> str:
    """결과 임시 파일 경로(같은 폴더, 최종 이름 뒤에 .part)"""
    return output_path + PART_SUFFIX

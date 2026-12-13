"""결과 파일 배치: 덮어쓰기 없이 옮기고, 실패하면 원본과 결과가 모두 남도록 되돌림

- 대상 이름이 이미 있으면 FileExistsError로 실패하며, 그 시점까지 바꾼 파일은 원래 자리로 되돌림(AGENTS.md 5절)
- 원본 교체 정책에서 결과 경로가 원본과 같을 때만 덮어씀(설계상 의도)
- 별도 폴더에 저장 + 덮어쓰기 정책일 때만 결과 경로의 기존 결과 파일을 원자적으로 교체(사용자 승인 예외)
- 임시 파일이 이미 사라진 재시도는 최종 경로의 파일이 배치 전에 잰 결과 크기와 같을 때만 마무리하고,
  확인할 수 없으면 원본과 수정 시각을 건드리지 않고 실패함(교체 대기 재시도)
"""

import os
import time

from src.core.config import (
    NAME_CONFLICT_OVERWRITE,
    RESULT_POLICY_ARCHIVE,
    RESULT_POLICY_REPLACE,
    RESULT_POLICY_SEPARATE,
)
from src.core.encode.encode_paths import archive_path_of, path_key
from src.service.encode import encode_reasons as reasons


def move_without_overwrite(source: str, destination: str) -> None:
    """대상이 없을 때만 이름을 바꿈. 대상이 있으면 FileExistsError"""
    if os.path.exists(destination):
        raise FileExistsError(f"대상 파일이 이미 있습니다: {destination}")
    os.rename(source, destination)


def overwrites_existing_result(policy: str, name_conflict: str) -> bool:
    """배치 단계가 기존 결과 파일을 교체해도 되는지(별도 폴더에 저장 + 덮어쓰기 정책만)"""
    return policy == RESULT_POLICY_SEPARATE and name_conflict == NAME_CONFLICT_OVERWRITE


def _is_placed_result(final: str, expected_size: int | None) -> bool:
    """임시 파일이 사라진 뒤 남은 최종 경로 파일이 앞선 배치의 결과인지 크기로 확인

    - 크기를 모르는 예전 기록은 확인할 수 없으므로 결과로 보지 않음
    """
    if expected_size is None or not os.path.isfile(final):
        return False
    return os.path.getsize(final) == expected_size


def place_result(
    *,
    source: str,
    part: str,
    final: str,
    archive_dirname: str,
    policy: str,
    mtime_ns: int,
    name_conflict: str = "",
    expected_size: int | None = None,
) -> None:
    """결과 임시 파일을 최종 경로로 배치하고 수정 시각을 원본 값으로 맞춤

    - 원본 보관: 원본을 보관 폴더로 옮긴 뒤 결과를 배치. 결과 배치가 실패하면 원본을 되돌림
    - 별도 출력과 원본 교체(경로가 다른 경우): 결과만 옮기고, 원본 교체는 결과 배치 뒤에 원본을 지움
    - 별도 출력 + 덮어쓰기: 기존 결과 파일을 os.replace로 원자적 교체(보관 폴더와 원본은 대상이 아님)
    - 임시 파일이 없으면 최종 경로의 파일 크기가 expected_size와 같을 때만 앞선 배치의 마무리로 보고 진행.
      크기를 모르거나 다르면 원본을 지우지 않고 FileNotFoundError로 실패해 교체 대기를 유지함
    """
    if os.path.exists(part):
        if policy == RESULT_POLICY_ARCHIVE and os.path.exists(source):
            archive = archive_path_of(source, archive_dirname)
            os.makedirs(os.path.dirname(archive), exist_ok=True)
            move_without_overwrite(source, archive)
            try:
                move_without_overwrite(part, final)
            except OSError:
                move_without_overwrite(archive, source)
                raise
        else:
            os.makedirs(os.path.dirname(final), exist_ok=True)
            replace_target = (
                path_key(final) == path_key(source) and policy == RESULT_POLICY_REPLACE
            ) or overwrites_existing_result(policy, name_conflict)
            if replace_target:
                os.replace(part, final)
            else:
                move_without_overwrite(part, final)
    elif not _is_placed_result(final, expected_size):
        raise FileNotFoundError(reasons.PART_MISSING_UNVERIFIED)
    if (
        policy == RESULT_POLICY_REPLACE
        and path_key(final) != path_key(source)
        and os.path.exists(source)
    ):
        os.remove(source)
    os.utime(final, ns=(time.time_ns(), mtime_ns))

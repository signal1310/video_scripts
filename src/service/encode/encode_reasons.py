"""인코딩 항목 결과 사유 문구 모음(docs/terminology/encode.md 3절)

- 사유는 항목 상태와 함께 기록되고 결과 열에 그대로 표시되므로 문구는 이 모듈에서만 정의
- 세부 원인(예외 메시지, 태그 기록 실패 이유)은 사유 문구 대신 로그에 남김
"""

import errno

from src.core.encode.encode_gate import (
    TRANSFORM_SIZE_SURGE as SURGE_TEMPLATE,
)
from src.core.encode.encode_gate import TRANSFORM_SIZE_SURGE_PREFIX as SURGE_PREFIX
from src.core.encode.encode_gate import (
    GateVerdict,
    is_transform_surge_reason,
    transform_surge_percent,
)
from src.core.encode.encode_state import EncodeState
from src.core.paths import strip_paths

SOURCE_CHANGED: str = "원본 변경 또는 없음"
SOURCE_CONTENT_CHANGED: str = "원본 내용이 바뀌어 다시 분석해야 합니다"
NO_DISK_SPACE: str = "공간 부족"
NO_PRIMARY_VIDEO: str = "주 영상 스트림이 없음"
INTERLACED: str = "인터레이스 원본"
NAME_EXISTS: str = "같은 이름의 파일이 있음"
ARCHIVE_EXISTS: str = "보관 폴더에 같은 이름의 파일이 있음"
PART_LEFT: str = "임시 파일이 남아 있음(정리 필요)"
PATH_IN_USE: str = "같은 결과 경로를 다른 항목이 사용 중"
TAG_NOT_RECORDED: str = "인코딩 태그를 기록하지 못함(지원하지 않는 파일 구조)"
TAG_MISSING: str = "인코딩 태그 누락"
LARGER_THAN_SOURCE: str = "결과가 원본보다 큼"
INTEGRITY_FAILED: str = "결과 파일 손상 검사 실패"
RESUME_SOURCE_CHANGED: str = "원본이 바뀌어 재개 제외"
RESUME_ARGS_CHANGED: str = "인코딩 방식이 바뀌어 재개 제외"
ARCHIVE_INTERRUPTED: str = "중단으로 교체 미완료"
EARLY_STOP_REASON: str = "진행 중 중단(예상 크기 초과)"
SAMPLE_PREDICT_REASON: str = "사전 예측(예상 크기 초과)"
REPLACE_FORFEITED: str = "교체를 포기했습니다. 두 파일 모두 남아 있습니다."
# - 예전 이력에 저장된 교체 포기 사유. 저장된 행을 보호하려고 계속 인식함
REPLACE_FORFEITED_LEGACY: str = "교체를 포기했습니다. 원본과 결과 파일이 모두 남아 있습니다."
# - 임시 결과 파일이 이미 사라진 교체 대기 항목의 포기 사유. 남은 파일이 원본뿐이라 위 문구를 쓰지 않음
REPLACE_FORFEITED_PART_MISSING: str = (
    "교체를 포기했습니다. 원본은 그대로 두었고 임시 결과 파일은 남아 있지 않습니다."
)
# - 포기로 실패한 항목의 사유. 결과물이 원본 자리를 기다리는 상태라 정리 대상에서 보호함
FORFEITED_REASONS: frozenset[str] = frozenset(
    {REPLACE_FORFEITED, REPLACE_FORFEITED_LEGACY, REPLACE_FORFEITED_PART_MISSING}
)
PART_MISSING_UNVERIFIED: str = (
    "임시 결과 파일이 없어 결과 파일이 앞선 배치의 결과인지 확인할 수 없습니다. 원본은 그대로 두었습니다."
)
TRANSFORM_PRIORITY: str = "변환 우선"
TRANSFORM_SIZE_SURGE_PREFIX: str = SURGE_PREFIX
TRANSFORM_SIZE_SURGE: str = SURGE_TEMPLATE
# - 사용자가 그대로 교체를 고른 교체 대기 항목의 사유. 급증 표식을 앞에 유지해 자동 재시도가 다시 건드리지 않게 함
REPLACED_DESIGNATED: str = "사용자 확인 후 원본을 결과 파일로 교체했습니다"
# - 사용자가 폐기를 고른 교체 대기 항목의 사유
DISCARDED_BY_USER: str = "임시 결과 파일을 삭제하고 원본을 그대로 유지했습니다"


FILE_IN_USE: str = "다른 프로그램이 파일을 사용 중"
ACCESS_DENIED: str = "파일 접근 권한 없음"
FILE_NOT_FOUND: str = "파일이나 폴더를 찾을 수 없음"
UNKNOWN_SYSTEM_ERROR: str = "시스템 오류(코드 {code})"
# - Windows 오류 번호와 POSIX errno를 사용자 문구로 바꾸는 표. winerror가 있으면 errno보다 먼저 봄
_WINERROR_CAUSES: dict[int, str] = {
    2: FILE_NOT_FOUND,
    3: FILE_NOT_FOUND,
    5: ACCESS_DENIED,
    32: FILE_IN_USE,
    33: FILE_IN_USE,
    39: NO_DISK_SPACE,
    80: NAME_EXISTS,
    112: NO_DISK_SPACE,
    183: NAME_EXISTS,
}
_ERRNO_CAUSES: dict[int, str] = {
    errno.ENOENT: FILE_NOT_FOUND,
    errno.EACCES: ACCESS_DENIED,
    errno.EPERM: ACCESS_DENIED,
    errno.ENOSPC: NO_DISK_SPACE,
    errno.EEXIST: NAME_EXISTS,
}


def file_error_cause(error: Exception) -> str:
    """파일 조작 예외를 사유 줄에 쓸 우리말 원인으로 바꿈

    - 시스템이 만든 예외 메시지는 영문이라 번호로 바꿔 보여 주고, 원문은 호출자가 로그에 남김
    - 번호가 없는 예외는 앱이 만든 문구이므로 경로만 이름으로 줄여 그대로 씀
    """
    if isinstance(error, OSError):
        winerror: int | None = getattr(error, "winerror", None)
        if winerror is not None:
            return _WINERROR_CAUSES.get(winerror, UNKNOWN_SYSTEM_ERROR.format(code=winerror))
        if error.errno is not None:
            return _ERRNO_CAUSES.get(error.errno, UNKNOWN_SYSTEM_ERROR.format(code=error.errno))
    return strip_paths(str(error))


def join_reasons(*reasons: str) -> str:
    """결과 사유 줄에 남길 문구를 빈 값 없이 이어 붙임

    - 화질 시험, 사전 예측, 사후 검증, 배치가 만든 사유를 한 줄로 합침
    """
    return " / ".join(reason for reason in reasons if reason)


def discard_failed(error: Exception) -> str:
    """교체 대기 항목의 임시 결과를 지우지 못한 사유"""
    return f"임시 결과 파일을 삭제하지 못했습니다: {file_error_cause(error)}"


def _surge_percent(output_size_bytes: int, source_size_bytes: int) -> int:
    return transform_surge_percent(output_size_bytes, source_size_bytes)


def transform_priority_reason(output_size_bytes: int, source_size_bytes: int) -> str:
    """변환 우선 인코딩 결과가 원본보다 커졌을 때 사유(변환 우선 급증 상한 안)"""
    return f"{TRANSFORM_PRIORITY}({TRANSFORM_SIZE_SURGE_PREFIX}{_surge_percent(output_size_bytes, source_size_bytes)}%)"


def transform_surge_reason(output_size_bytes: int, source_size_bytes: int) -> str:
    """변환 우선 결과가 급증 상한을 넘었을 때 사유(변환 우선 급증 상한 초과)"""
    return TRANSFORM_SIZE_SURGE.format(percent=_surge_percent(output_size_bytes, source_size_bytes))


def processing_error(error: Exception) -> str:
    """예상하지 못한 예외로 항목이 중단된 사유

    - 이력에 남는 사유이므로 예외 메시지에 박힌 경로는 이름만 남김
    """
    return f"처리 중 오류: {strip_paths(str(error))}"


def tag_write_failed(error: Exception) -> str:
    """결과 태그 기록 중 예외가 난 사유"""
    return f"결과 태그 기록 실패: {strip_paths(str(error))}"


def encode_failed(returncode: int | None) -> str:
    """FFmpeg 종료 코드가 0이 아닌 사유"""
    return f"인코딩 실패(종료 코드 {returncode})"


def encode_retry_failed(returncode: int | None) -> str:
    """하드웨어 디코딩 실패 뒤 CPU 디코딩 재시도도 실패한 사유"""
    return f"인코딩 실패(CPU 디코딩 재시도 후 종료 코드 {returncode})"


REPLACE_PENDING_PREFIX: str = "교체 대기: "


def replace_pending(error: Exception) -> str:
    """결과 배치에 실패해 교체 대기로 둘 때의 사유"""
    return f"교체 대기: {file_error_cause(error)}"


def is_move_failure_reason(reason: str) -> bool:
    """사유가 결과 파일 이동 실패로 교체 대기에 남았음을 나타내는지. 급증 표식이 앞에 붙어도 찾음"""
    return any(part.startswith(REPLACE_PENDING_PREFIX) for part in reason.split(" / "))


def replaced_designated(previous_reason: str) -> str:
    """사용자가 그대로 교체를 고른 교체 대기 항목의 완료 사유. 급증 표식을 앞에 유지"""
    if is_transform_surge_reason(previous_reason):
        return f"{previous_reason} / {REPLACED_DESIGNATED}"
    return REPLACED_DESIGNATED


def replace_pending_after_retry(previous_reason: str, error: Exception) -> str:
    """교체 재시도가 실패해 사유를 갱신할 때 이전 사유의 급증 표식을 유지

    - 급증 보류는 사용자가 판단할 항목이므로, 재시도 실패로 표식이 사라지면 뒤따르는
      자동 교체 재시도가 원본을 바꿔 버림. 표식을 앞에 남겨 `is_transform_surge_reason`이 계속 참이 되게 함
    """
    pending = replace_pending(error)
    if is_transform_surge_reason(previous_reason):
        return f"{previous_reason} / {pending}"
    return pending


def gate_failure(verdict: GateVerdict) -> tuple[EncodeState, str]:
    """사후 검증 불통과 판정의 상태와 사유. PASS는 호출하지 않음"""
    if verdict is GateVerdict.DISCARD_LARGER:
        return EncodeState.DISCARDED, LARGER_THAN_SOURCE
    if verdict is GateVerdict.FAIL_TAG:
        return EncodeState.FAILED, TAG_MISSING
    return EncodeState.FAILED, INTEGRITY_FAILED

"""인코딩 작업 항목의 상태 코드와 재개 대상 판별 모듈

- 저장 값은 영문 코드이며 화면 표기는 승인 용어를 GUI가 매핑
"""

from enum import Enum
from typing import NoReturn


class EncodeState(Enum):
    """인코딩 항목 상태. 값은 작업 기록 테이블에 저장되는 코드"""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    DISCARDED = "discarded"
    FAILED = "failed"
    SKIPPED = "skipped"
    REPLACE_PENDING = "replace_pending"


BATCH_STATE_OPEN: str = "open"
BATCH_STATE_CLOSED: str = "closed"
UNFINISHED_STATES: frozenset[EncodeState] = frozenset({EncodeState.PENDING, EncodeState.RUNNING})


def assert_never(value: NoReturn) -> NoReturn:
    """도달할 수 없는 분기를 검사함. 열거형 값 누락은 정적 검사가 잡고 실행 중에는 오류를 냄"""
    raise AssertionError(f"Unexpected value: {value!r}")

"""SQLite 저장소 공용 연결 상수와 잠금 재시도 정책

- 저장소들이 같은 잠금 대기 시간과 locked/busy 재시도 횟수, 지수 간격을 공유
- 연결을 열거나 트랜잭션을 관리하지 않고 호출자가 넘긴 작업만 재시도
"""

import sqlite3
import time
from collections.abc import Callable
from typing import TypeVar

_T = TypeVar("_T")

SQLITE_BUSY_TIMEOUT_SEC: float = 5.0
WRITE_RETRY_ATTEMPTS: int = 5
WRITE_RETRY_BASE_SEC: float = 0.05
_LOCKED_MARKERS: tuple[str, ...] = ("locked", "busy")


def is_locked_error(error: sqlite3.OperationalError) -> bool:
    """잠금이나 사용 중 때문에 난 오류인지. 다른 운영 오류는 재시도하지 않음"""
    text = str(error).lower()
    return any(marker in text for marker in _LOCKED_MARKERS)


def retry_on_locked(
    action: Callable[[], _T],
    *,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: Callable[[float], None] | None = None,
) -> _T:
    """잠금이나 사용 중 오류만 지수 간격으로 다시 시도

    - 최초 실행을 포함해 WRITE_RETRY_ATTEMPTS번까지 시도하고, 모두 잠겨 있으면 마지막 오류를 올림
    - 재시도 간격은 WRITE_RETRY_BASE_SEC * 2^attempt초
    - on_retry가 있으면 잠들기 직전에 간격을 넘겨 호출
    """
    attempt = 0
    while True:
        try:
            return action()
        except sqlite3.OperationalError as error:
            if not is_locked_error(error) or attempt + 1 >= WRITE_RETRY_ATTEMPTS:
                raise
            delay = WRITE_RETRY_BASE_SEC * (2**attempt)
            if on_retry is not None:
                on_retry(delay)
            sleep(delay)
            attempt += 1

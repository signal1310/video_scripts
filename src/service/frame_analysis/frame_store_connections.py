"""화질 분석 저장소의 SQLite 연결 소유자

- 경로, 스레드별 연결 맵과 그 잠금, 잠금 재시도 대기를 한 곳에 모음
- 첫 사용 때 표 준비를 수행하고, 닫을 때 등록된 모든 스레드의 연결을 정리
- 조회가 곁들이는 행 정리는 잠금을 오래 기다리지 않는 별도 단기 연결(`run_cleanup`)로 수행
- 저장소는 이 소유자의 `run`에 행 입출력 함수만 넘기고 연결 수명은 신경 쓰지 않음
"""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import TypeVar

from src.service.frame_analysis.frame_analysis_schema import prepare_cache_tables

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

SQLITE_BUSY_TIMEOUT_SEC: float = 5.0
WRITE_RETRY_ATTEMPTS: int = 5
WRITE_RETRY_BASE_SEC: float = 0.05
# - 조회 중 곁들이는 행 정리는 화면 스레드에서 돌므로 잠금을 오래 기다리지 않고 포기함
ROW_CLEANUP_BUSY_TIMEOUT_SEC: float = 0.2
_LOCKED_MARKERS: tuple[str, ...] = ("locked", "busy")


def is_locked_error(error: sqlite3.OperationalError) -> bool:
    """잠금이나 사용 중 때문에 난 오류인지. 다른 운영 오류는 재시도하지 않음"""
    text = str(error).lower()
    return any(marker in text for marker in _LOCKED_MARKERS)


class FrameStoreConnections:
    """화질 분석 캐시 DB의 스레드별 연결과 잠금 재시도를 소유하는 객체

    - 스레드마다 연결을 하나씩 만들어 재사용하고, 잠금 오류는 지수 간격으로 재시도
    - 연결 초기화는 첫 사용 때 표 구성을 마쳐 공유 DB의 스키마 준비를 보장
    - 다른 스레드에서 `close`해도 되도록 `check_same_thread=False`로 염
    """

    def __init__(self, db_path: str, *, sleep: Callable[[float], None] = time.sleep) -> None:
        self._db_path: str = db_path
        self._sleep: Callable[[float], None] = sleep
        self._lock: threading.Lock = threading.Lock()
        self._connections: dict[int, sqlite3.Connection] = {}

    @property
    def db_path(self) -> str:
        """저장소 DB 파일 경로 반환"""
        return self._db_path

    @property
    def connections(self) -> dict[int, sqlite3.Connection]:
        """스레드 ID별로 등록된 연결 맵(검사용, 직접 바꾸지 않음)"""
        return self._connections

    def run(self, action: Callable[[sqlite3.Connection], _T]) -> _T:
        """스레드 연결로 작업하고, 잠금이나 사용 중 오류면 지수 간격으로 재시도

        - 작업이 트랜잭션을 남긴 채 끝나면(정상 반환, 예외, 재시도 전) 그 연결을 등록에서 빼고 닫아
          다음 시도가 중첩 BEGIN 없이 깨끗한 연결을 얻음
        """
        attempt = 0
        while True:
            conn = self.connection()
            try:
                result = action(conn)
            except sqlite3.OperationalError as error:
                if not is_locked_error(error) or attempt + 1 >= WRITE_RETRY_ATTEMPTS:
                    self._discard_dirty(conn)
                    raise
                self._discard_dirty(conn)
                self._sleep(WRITE_RETRY_BASE_SEC * (2**attempt))
                attempt += 1
                continue
            except BaseException:
                self._discard_dirty(conn)
                raise
            self._discard_dirty(conn)
            return result

    def _discard_dirty(self, conn: sqlite3.Connection) -> None:
        """트랜잭션에 남은 연결을 등록에서 빼고 닫음

        - COMMIT과 ROLLBACK이 함께 실패하면 연결이 트랜잭션에 남아 다음 BEGIN이 중첩으로 실패하므로,
          남은 연결은 닫아 다음 호출이 새로 엶
        """
        if not conn.in_transaction:
            return
        with self._lock:
            for ident, existing in list(self._connections.items()):
                if existing is conn:
                    del self._connections[ident]
                    break
        with contextlib.suppress(sqlite3.Error):
            conn.close()

    def run_cleanup(self, action: Callable[[sqlite3.Connection], _T]) -> _T | None:
        """짧은 잠금 대기 연결로 조회가 걸러 낸 행 정리를 시도하고 실패는 경고만 남김

        - 조회는 화면 스레드에서 돌아 분석 워커가 쓰는 동안 잠금을 오래 기다릴 수 없으므로,
          공유 연결 대신 별도 연결을 열어 짧게 기다리다 포기함(공유 연결의 대기 시간은 건드리지 않음)
        - 잠금이나 읽기 전용 DB 때문에 실패해도 조회 결과에는 영향이 없음
        - 정리되지 않은 행은 다음 조회에서 다시 걸러 내거나 채움
        """
        try:
            conn = sqlite3.connect(
                self._db_path,
                timeout=ROW_CLEANUP_BUSY_TIMEOUT_SEC,
                isolation_level=None,
            )
        except sqlite3.Error as error:
            logger.warning("걸러 낸 지정 행을 정리하지 못했습니다. 다음 조회에서 다시 시도합니다: %s", error)
            return None
        try:
            return action(conn)
        except sqlite3.Error as error:
            logger.warning("걸러 낸 지정 행을 정리하지 못했습니다. 다음 조회에서 다시 시도합니다: %s", error)
            return None
        finally:
            conn.close()

    def connection(self) -> sqlite3.Connection:
        """지금 스레드의 연결을 반환하고, 처음이면 열어 표 구성을 마침"""
        ident = threading.get_ident()
        with self._lock:
            existing = self._connections.get(ident)
        if existing is not None:
            return existing
        os.makedirs(os.path.dirname(self._db_path) or ".", exist_ok=True)
        conn = sqlite3.connect(
            self._db_path,
            timeout=SQLITE_BUSY_TIMEOUT_SEC,
            check_same_thread=False,
            isolation_level=None,
        )
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            prepare_cache_tables(conn)
        except BaseException:
            conn.close()
            raise
        with self._lock:
            self._connections[ident] = conn
        return conn

    def close(self) -> None:
        """열려 있는 모든 스레드의 연결을 닫음"""
        with self._lock:
            for conn in self._connections.values():
                conn.close()
            self._connections.clear()

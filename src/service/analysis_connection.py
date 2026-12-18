"""분석 캐시 SQLite 연결을 소유하는 모듈

- 생성은 디스크에 접근하지 않고 첫 작업 때 연결과 스키마 검증을 수행
- 연결 하나를 잠금 아래 함께 쓰고, DB 오류는 호출별 기본값으로 흡수
- 손상된 DB는 지우지 않고 .corrupt-<나노초> 이름으로 옮겨 보존한 뒤 새로 만듦
"""

import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import TypeVar

from src.service.analysis_store_schema import ensure_schema
from src.service.sqlite_connection import SQLITE_BUSY_TIMEOUT_SEC

_T = TypeVar("_T")

SQLITE_SIDE_FILE_SUFFIXES: tuple[str, ...] = ("", "-wal", "-shm", "-journal")
DB_DISABLED_TEXT: str = "분석 캐시 DB를 사용할 수 없습니다"


def _preserve_corrupt_db_files(db_path: str) -> str:
    """손상된 DB와 보조 파일을 삭제하지 않고 .corrupt-<나노초> 이름으로 옮겨 보존하고, 붙인 접미사를 반환

    - 작업 기록 테이블이 같은 파일에 있으므로 손상 복구에서도 파일을 지우지 않음
    """
    stamp = f".corrupt-{time.time_ns()}"
    for suffix in SQLITE_SIDE_FILE_SUFFIXES:
        path = db_path + suffix
        if os.path.exists(path):
            os.replace(path, path + stamp)
    return stamp


class AnalysisConnection:
    """경로, 잠금, 지연 생성한 공유 연결, 비활성 상태를 가진 분석 캐시 연결 소유자

    - 생성은 디스크에 접근하지 않으며 첫 작업 때 연결과 스키마 검증을 수행
    - 연결이 열리지 않은 경우만 이후 작업을 비활성화하고, 그 밖의 DB 오류는 호출별 기본값으로 흡수
    - 본문과 ROLLBACK이 함께 실패해 트랜잭션이 남은 연결은 버려 다음 작업이 깨끗한 연결을 얻음
    """

    def __init__(self, db_path: str, log: logging.Logger) -> None:
        self._db_path: str = db_path
        self._log: logging.Logger = log
        self._conn: sqlite3.Connection | None = None
        self._disabled: bool = False
        self._lock: threading.Lock = threading.Lock()

    @property
    def db_path(self) -> str:
        """DB 파일 경로 반환"""
        return self._db_path

    def run(self, action: Callable[[sqlite3.Connection], _T], default: _T) -> _T:
        """잠금 아래 공유 연결로 작업하고, DB 오류면 호출별 기본값을 반환

        - 연결 자체가 열리지 않은 경우만 이후 작업을 비활성화
        - 실패한 작업이 트랜잭션을 남기면 그 연결을 등록에서 빼고 닫음
        """
        with self._lock:
            if self._disabled:
                return default
            try:
                return self._invoke(action)
            except (sqlite3.Error, OSError) as e:
                self._log.warning("분석 캐시 DB 작업에 실패해 캐시 없이 계속합니다: %s", e)
                return default

    def run_strict(self, action: Callable[[sqlite3.Connection], _T]) -> _T:
        """잠금 아래 공유 연결로 작업하고, DB 오류를 기본값으로 바꾸지 않고 올림

        - 저장소 삭제처럼 실패를 호출자에게 알려야 하는 작업이 씀
        - 비활성화된 저장소나 열지 못한 연결은 OperationalError로 알림
        """
        with self._lock:
            if self._disabled:
                raise sqlite3.OperationalError(DB_DISABLED_TEXT)
            try:
                return self._invoke(action)
            except (sqlite3.Error, OSError) as e:
                self._log.warning("분석 캐시 DB 작업에 실패했습니다: %s", e)
                raise

    def _invoke(self, action: Callable[[sqlite3.Connection], _T]) -> _T:
        """공유 연결을 준비해 작업하고, 실패한 연결은 버린 뒤 예외를 올림

        - 연결 자체가 열리지 않은 경우만 이후 작업을 비활성화
        - 실패한 작업이 트랜잭션을 남기면 그 연결을 등록에서 빼고 닫음
        """
        conn: sqlite3.Connection | None = self._conn
        try:
            if conn is None:
                conn = self._open_with_recovery()
                self._conn = conn
            return action(conn)
        except (sqlite3.Error, OSError):
            self._discard_stale_connection(conn)
            if conn is None:
                self._disabled = True
            raise
        except BaseException:
            self._discard_stale_connection(conn)
            raise

    def run_isolated(self, action: Callable[[sqlite3.Connection], _T], default: _T) -> _T:
        """이번 호출 전용 연결로 작업하고 바로 닫음

        - 판정, 스캔처럼 한 번 부르는 조회에 오래 사는 연결을 쓰면 DB 파일 핸들이 남아
          작업 폴더 정리와 테스트 정리 단계를 막음
        - 열기 실패는 경고만 남기고 기본값을 돌려줌(저장소 자체는 비활성화하지 않음)
        """
        with self._lock:
            if self._disabled:
                return default
            try:
                conn = self._open_with_recovery()
            except (sqlite3.Error, OSError) as e:
                self._log.warning("분석 캐시 DB 작업에 실패해 캐시 없이 계속합니다: %s", e)
                return default
            try:
                return action(conn)
            except (sqlite3.Error, OSError) as e:
                self._log.warning("분석 캐시 DB 작업에 실패해 캐시 없이 계속합니다: %s", e)
                return default
            finally:
                conn.close()

    def close(self) -> None:
        """열려 있는 DB 연결을 닫으며 이후 작업 시 다시 연결"""
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _discard_stale_connection(self, conn: sqlite3.Connection | None) -> None:
        """실패한 작업이 트랜잭션을 남긴 연결을 등록에서 빼고 닫음

        - 본문이나 COMMIT 실패 뒤 ROLLBACK까지 실패하면 연결이 그 트랜잭션에 남아 다음 쓰기와 섞임
        """
        if conn is None or not conn.in_transaction:
            return
        self._log.warning("분석 캐시 DB 연결이 트랜잭션에 남아 닫고 다음 작업에서 새로 연결합니다")
        self._conn = None
        try:
            conn.close()
        except (sqlite3.Error, OSError) as e:
            self._log.warning("분석 캐시 DB 연결을 닫지 못했습니다: %s", e)

    def _open_with_recovery(self) -> sqlite3.Connection:
        try:
            return self._open()
        except sqlite3.OperationalError:
            # - 잠금, 경로 오류는 파일 손상이 아니므로 삭제하지 않고 상위에서 비활성화
            raise
        except sqlite3.DatabaseError as e:
            stamp = _preserve_corrupt_db_files(self._db_path)
            self._log.warning("분석 캐시 DB가 손상되어 손상본을 %s 이름으로 보존하고 다시 만듭니다: %s", stamp, e)
            return self._open()

    def _open(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(self._db_path), exist_ok=True)
        conn = sqlite3.connect(
            self._db_path,
            timeout=SQLITE_BUSY_TIMEOUT_SEC,
            check_same_thread=False,
            isolation_level=None,
        )
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            ensure_schema(conn, log=self._log)
        except BaseException:
            conn.close()
            raise
        return conn

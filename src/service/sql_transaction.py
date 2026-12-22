"""SQLite 쓰기를 BEGIN IMMEDIATE 트랜잭션으로 감싸는 공용 컨텍스트 모듈

- 분석 캐시 저장소와 작업 기록 테이블이 같은 규칙(잠금 대기 시작, 예외 시 롤백)을 써야 하므로 정의를 한 곳에 둠
"""

import logging
import sqlite3
import threading

logger = logging.getLogger(__name__)


class transaction:
    """BEGIN IMMEDIATE로 시작해 정상 종료 시 COMMIT, 예외나 COMMIT 실패 시 ROLLBACK 하는 컨텍스트

    - BEGIN이 실패하면 트랜잭션을 소유하지 않으므로 이미 열린 트랜잭션을 건드리지 않음
    - COMMIT 실패도 트랜잭션이 남아 있으면 롤백해, 연결을 다시 쓸 때 이전 쓰기가 남지 않게 함
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn: sqlite3.Connection = conn
        self._owns_transaction: bool = False

    def __enter__(self) -> None:
        self._conn.execute("BEGIN IMMEDIATE")
        self._owns_transaction = True

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if not self._owns_transaction:
            return
        if exc_type is None:
            try:
                self._conn.execute("COMMIT")
            except BaseException:
                self._rollback_after_failure()
                raise
            return
        self._rollback_after_failure()

    def _rollback_after_failure(self) -> None:
        """남은 트랜잭션을 롤백하되, 롤백 실패는 원래 예외를 가리지 않게 기록만 남김"""
        if not self._conn.in_transaction:
            return
        try:
            self._conn.execute("ROLLBACK")
        except BaseException as cleanup_error:
            logger.warning("트랜잭션 롤백에 실패했습니다. 원래 오류를 그대로 올립니다: %s", cleanup_error)


def discard_dirty_connection(
    connections: dict[int, sqlite3.Connection],
    lock: threading.Lock,
    *,
    log: logging.Logger,
    label: str,
) -> None:
    """실패한 작업이 트랜잭션을 남긴 현재 스레드 연결을 맵에서 빼고 닫음

    - COMMIT 실패 뒤 ROLLBACK까지 실패하면 연결이 그 트랜잭션에 남아 다음 쓰기와 섞임
    - 저장소마다 연결 풀과 로그 이름은 달라도 판정과 폐기 순서는 이 한 곳을 따름
    """
    ident = threading.get_ident()
    with lock:
        conn = connections.get(ident)
        if conn is None or not conn.in_transaction:
            return
        connections.pop(ident, None)
    log.warning("%s 연결이 트랜잭션에 남아 닫고 다음 작업에서 새로 연결합니다", label)
    try:
        conn.close()
    except (sqlite3.Error, OSError) as error:
        log.warning("%s 연결을 닫지 못했습니다: %s", label, error)

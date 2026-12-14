"""SQLite 쓰기를 BEGIN IMMEDIATE 트랜잭션으로 감싸는 공용 컨텍스트 모듈

- 분석 캐시 저장소와 작업 기록 테이블이 같은 규칙(잠금 대기 시작, 예외 시 롤백)을 써야 하므로 정의를 한 곳에 둠
"""

import logging
import sqlite3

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

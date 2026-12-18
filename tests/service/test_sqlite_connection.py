"""SQLite 공용 잠금 오류 판별과 재시도 정책 검증"""

import sqlite3
import unittest

from src.service.sqlite_connection import (
    WRITE_RETRY_ATTEMPTS,
    WRITE_RETRY_BASE_SEC,
    is_locked_error,
    retry_on_locked,
)


class TestLockedErrorClassification(unittest.TestCase):
    """locked/busy 문구만 잠금 오류로 분류하는지 검증"""

    def test_locked_and_busy_messages_are_classified(self) -> None:
        self.assertTrue(is_locked_error(sqlite3.OperationalError("database is locked")))
        self.assertTrue(is_locked_error(sqlite3.OperationalError("database table is busy")))
        self.assertTrue(is_locked_error(sqlite3.OperationalError("DATABASE IS LOCKED")))
        self.assertFalse(is_locked_error(sqlite3.OperationalError("disk I/O error")))


class TestRetryOnLocked(unittest.TestCase):
    """잠금 오류의 재시도 횟수, 지수 간격과 오류 전파 검증"""

    def test_retries_lock_error_with_exponential_backoff_then_succeeds(self) -> None:
        sleeps: list[float] = []
        retry_delays: list[float] = []
        calls: list[int] = []

        def action() -> str:
            calls.append(1)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")
            return "done"

        result = retry_on_locked(action, sleep=sleeps.append, on_retry=retry_delays.append)
        self.assertEqual(result, "done")
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [WRITE_RETRY_BASE_SEC])
        self.assertEqual(retry_delays, sleeps)

    def test_persistent_lock_raises_after_all_attempts_with_backoff(self) -> None:
        sleeps: list[float] = []
        calls: list[int] = []

        def action() -> None:
            calls.append(1)
            raise sqlite3.OperationalError("database table is busy")

        with self.assertRaises(sqlite3.OperationalError):
            retry_on_locked(action, sleep=sleeps.append)
        self.assertEqual(len(calls), WRITE_RETRY_ATTEMPTS)
        self.assertEqual(
            sleeps,
            [WRITE_RETRY_BASE_SEC * (2**attempt) for attempt in range(WRITE_RETRY_ATTEMPTS - 1)],
        )

    def test_non_lock_error_is_not_retried(self) -> None:
        sleeps: list[float] = []
        calls: list[int] = []

        def action() -> None:
            calls.append(1)
            raise sqlite3.OperationalError("disk I/O error")

        with self.assertRaises(sqlite3.OperationalError):
            retry_on_locked(action, sleep=sleeps.append)
        self.assertEqual(len(calls), 1)
        self.assertEqual(sleeps, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)

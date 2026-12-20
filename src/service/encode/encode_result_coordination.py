"""교체 대기 사용자 동작과 배치 자동 재시도의 행 단위 조정

- 같은 행에서 파일 이동/삭제와 상태 기록이 겹치지 않도록 행 예약을 관리함
- 배치 끝에서는 새 사용자 동작을 받지 않고 이미 받아들인 동작이 끝날 때까지 기다림
- SQLite 트랜잭션을 잡지 않고 짧은 메모리 잠금만 사용함
"""

import threading
from dataclasses import dataclass

USER_ACTION_DUPLICATE: str = "duplicate"
USER_ACTION_CLOSING: str = "closing"


@dataclass(frozen=True, slots=True)
class UserActionGrant:
    """배치가 받아들인 사용자 동작 하나. 동작이 끝나면 해제"""

    batch_id: int
    source_path: str | None
    token: int


@dataclass(frozen=True, slots=True)
class RowReservation:
    """파일 작업과 DB 확정을 독점하는 행 예약"""

    batch_id: int
    source_path: str
    token: int


@dataclass(frozen=True, slots=True)
class UserActionDecision:
    """사용자 동작 접수 결과. 거부 사유는 duplicate 또는 closing"""

    grant: UserActionGrant | None
    reason: str = ""


class ResultActionCoordinator:
    """사용자 교체 동작 접수와 행 단위 작업 예약을 조정

    - 사용자 동작은 접수 시점에 같은 행의 중복을 막고, 배치 마무리는 접수된 동작을 기다림
    - 행 예약은 실제 파일 작업과 DB 확정을 감싸 자동 재시도와 수동 동작이 겹치지 않게 함
    - 조건 변수 잠금은 짧게 잡고 파일 작업이나 SQLite 트랜잭션은 잡지 않음
    """

    def __init__(self) -> None:
        self._condition: threading.Condition = threading.Condition(threading.Lock())
        self._accepting_user: bool = True
        self._accepted: dict[tuple[int, str | None], UserActionGrant] = {}
        self._row_tokens: dict[tuple[int, str], int] = {}
        self._next_token: int = 0

    def _new_token(self) -> int:
        self._next_token += 1
        return self._next_token

    def accept_user_action(self, batch_id: int, source_path: str | None) -> UserActionDecision:
        """사용자 동작을 접수. 배치 마무리 중이거나 같은 행에 동작이 있으면 거절"""
        with self._condition:
            if not self._accepting_user:
                return UserActionDecision(None, USER_ACTION_CLOSING)
            key = (batch_id, source_path)
            if source_path is None:
                busy = any(existing_batch == batch_id for existing_batch, _source in self._accepted)
            else:
                busy = (batch_id, None) in self._accepted or key in self._accepted
            if busy:
                return UserActionDecision(None, USER_ACTION_DUPLICATE)
            grant = UserActionGrant(batch_id, source_path, self._new_token())
            self._accepted[key] = grant
            return UserActionDecision(grant, "")

    def finish_user_action(self, grant: UserActionGrant) -> None:
        """접수한 사용자 동작이 끝났다고 알림. 기다리던 자동 재시도와 배치 마무리를 깨움"""
        with self._condition:
            key = (grant.batch_id, grant.source_path)
            current = self._accepted.get(key)
            if current is not None and current.token == grant.token:
                del self._accepted[key]
                self._condition.notify_all()

    def reserve_row(self, batch_id: int, source_path: str, *, wait: bool = False) -> RowReservation | None:
        """행 예약을 잡음. wait이면 다른 예약이 풀릴 때까지 기다린 뒤 잡음"""
        key = (batch_id, source_path)
        with self._condition:
            while wait and key in self._row_tokens:
                self._condition.wait()
            if key in self._row_tokens:
                return None
            token = self._new_token()
            self._row_tokens[key] = token
            return RowReservation(batch_id, source_path, token)

    def release_row(self, reservation: RowReservation) -> None:
        """행 예약을 풂. 기다리던 예약자를 깨움"""
        key = (reservation.batch_id, reservation.source_path)
        with self._condition:
            if self._row_tokens.get(key) == reservation.token:
                del self._row_tokens[key]
                self._condition.notify_all()

    def wait_for_user_action(self, batch_id: int, source_path: str | None) -> None:
        """그 행의 사용자 동작이 끝날 때까지 기다림. 배치 전체 재시도가 접수 중이면 그것도 기다림"""
        key = (batch_id, source_path)
        all_rows = (batch_id, None)
        with self._condition:
            while key in self._accepted or all_rows in self._accepted:
                self._condition.wait()

    def stop_accepting_user_actions(self) -> None:
        """배치 마무리를 시작해 새 사용자 동작 접수를 막음"""
        with self._condition:
            self._accepting_user = False

    def resume_accepting_user_actions(self) -> None:
        """배치 마무리가 끝나 사용자 동작을 다시 받음"""
        with self._condition:
            self._accepting_user = True

    def wait_for_user_actions(self) -> None:
        """이미 접수한 사용자 동작이 모두 끝날 때까지 기다림"""
        with self._condition:
            while self._accepted:
                self._condition.wait()

    def has_pending_user_actions(self) -> bool:
        """접수했지만 아직 끝나지 않은 사용자 동작이 있으면 참"""
        with self._condition:
            return bool(self._accepted)

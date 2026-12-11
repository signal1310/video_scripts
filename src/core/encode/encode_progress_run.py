"""인코딩 진행 창의 이번 실행 범위: 시작 때 대기나 진행 중인 항목만 이번 실행의 대상으로 셈

- 작업량 가중 진행 비율과 평균 속도의 처리한 영상 길이를 같은 범위로 맞춤
- 이전 실행에서 끝난 항목과 건너뜀은 범위에서 뺌
"""

from collections.abc import Iterable, Mapping

from src.core.encode.encode_batch_book import ENCODED_STATES
from src.core.encode.encode_state import EncodeState

RUN_START_STATES: frozenset[EncodeState] = frozenset({EncodeState.PENDING, EncodeState.RUNNING})
RunItem = tuple[str, EncodeState, str]


class RunScope:
    """이번 실행의 대상 경로 집합. 새 실행을 시작할 때 한 번 정하고, 이후 상태 변화는 같은 집합 안에서만 셈"""

    def __init__(self) -> None:
        self._paths: frozenset[str] = frozenset()
        self._cancelled: set[str] = set()

    def start(self, items: Iterable[RunItem]) -> None:
        """새 실행을 시작할 때 대기나 진행 중인 항목을 이번 실행의 대상으로 기록"""
        self._paths = frozenset(path for path, state, _reason in items if state in RUN_START_STATES)
        self._cancelled = set()

    def mark_cancelled(self, path: str) -> None:
        """이번 실행에서 개별 중지로 대기로 돌아간 항목을 기록해 남은 작업에서 뺌

        - 본 인코딩 진입 전(정밀 결정 등)에 중지된 항목은 진행 위치가 없어 위치 기반 판별만으로는 걸러지지 않음
        """
        if path in self._paths:
            self._cancelled.add(path)

    def encoded_positions(self, items: Iterable[RunItem], positions: Mapping[str, float]) -> list[float]:
        """이번 실행에서 인코딩을 거친 항목이 도달한 마지막 진행 위치(초). 원본 길이가 아니라 실제로 처리한 길이이며, 위치가 없는 항목은 뺌"""
        return [
            positions[path]
            for path, state, _reason in items
            if path in self._paths and state in ENCODED_STATES and path in positions
        ]

    def active_paths(self, items: Iterable[RunItem], positions: Mapping[str, float]) -> list[str]:
        """이번 실행 대상 경로. 건너뜀, 인코딩을 시작하지 않고 끝난 항목, 개별 중지로 대기로 돌아간 항목은 뺌

        - 작업량 가중 진행 비율과 남은 시간, 막대가 같은 대상을 셈
        - 위치가 없으면 0에서 시작한 것으로 보고, 대기 상태인데 위치가 있으면 이번 실행에서 개별 중지된 항목으로 봄
        - 대기 위치는 실행 시작 때 비우므로, 이전 실행에서 남은 위치가 이번 실행의 대기 항목에 붙지 않음
        """
        paths: list[str] = []
        for path, state, _reason in items:
            if path not in self._paths or path in self._cancelled:
                continue
            started = path in positions
            if state is EncodeState.SKIPPED or (state in ENCODED_STATES and not started):
                continue
            if state is EncodeState.PENDING and started:
                continue
            paths.append(path)
        return paths

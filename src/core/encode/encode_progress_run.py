"""인코딩 진행 창의 이번 실행 범위: 시작 때 대기나 진행 중인 항목만 이번 실행의 대상으로 셈

- 길이 가중 진행 비율의 입력과 평균 속도의 처리한 영상 길이를 같은 범위로 맞춤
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

    def start(self, items: Iterable[RunItem]) -> None:
        """새 실행을 시작할 때 대기나 진행 중인 항목을 이번 실행의 대상으로 기록"""
        self._paths = frozenset(path for path, state, _reason in items if state in RUN_START_STATES)

    def encoded_positions(self, items: Iterable[RunItem], positions: Mapping[str, float]) -> list[float]:
        """이번 실행에서 인코딩을 거친 항목이 도달한 마지막 진행 위치(초). 원본 길이가 아니라 실제로 처리한 길이이며, 위치가 없는 항목은 뺌"""
        return [
            positions[path]
            for path, state, _reason in items
            if path in self._paths and state in ENCODED_STATES and path in positions
        ]

    def progress_inputs(
        self,
        items: Iterable[RunItem],
        durations: Mapping[str, float],
        positions: Mapping[str, float],
    ) -> tuple[list[float], list[bool], list[float]]:
        """길이 가중 진행 비율의 입력 (길이, 끝났는지, 처리한 위치). 이번 실행 대상만 대상 순서대로 셈

        - 길이를 모르는 항목은 0으로 넘겨 호출 쪽 가중 계산이 평균 길이로 채우게 함
        - 건너뜀과, 인코딩을 시작하지 않고 끝난 항목은 빼서 전체 길이에 넣지 않음. 넣으면 막대가 100에 닿지 못함
        - 위치가 없는 항목은 0에서 시작한 것으로 봄
        """
        durations_sec: list[float] = []
        finished: list[bool] = []
        positions_sec: list[float] = []
        for path, state, _reason in items:
            if path not in self._paths:
                continue
            started = path in positions
            if state is EncodeState.SKIPPED or (state in ENCODED_STATES and not started):
                continue
            durations_sec.append(durations.get(path, 0.0))
            finished.append(state in ENCODED_STATES)
            positions_sec.append(positions.get(path, 0.0))
        return durations_sec, finished, positions_sec

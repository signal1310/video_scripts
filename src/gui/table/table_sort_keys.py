"""인코딩 상태와 활성 화면 열의 내림차순 정렬 키 도우미

- 두 열은 사용자 결정으로 오름차순, 내림차순 모두 빈칸 행을 가장 뒤에 둠
- 그 밖의 열은 순위 정수만 뒤집는 기존 방식을 그대로 쓰므로 이 모듈을 거치지 않음
"""

from collections.abc import Callable, Sequence
from typing import Any

from src.gui.table.frame_analysis_columns import ACTIVE_FRAME_SORT_RANK_BLANK
from src.gui.table.table_columns import ENCODE_STATE_BLANK_SORT_RANK


def is_blank_encode_state(rank: int) -> bool:
    """인코딩 상태 정렬 값이 빈칸 표기인지 여부"""
    return rank == ENCODE_STATE_BLANK_SORT_RANK


def is_blank_active_frame(value: Any) -> bool:
    """활성 화면 정렬 값이 빈칸 묶음인지 여부"""
    return value[0] == ACTIVE_FRAME_SORT_RANK_BLANK


def descending_sort_keys(
    ranks: Sequence[int],
    values: Sequence[Any],
    *,
    is_blank: Callable[[Any], bool],
) -> list[tuple[int, int]]:
    """내림차순 정렬 키 목록. 빈칸 행은 순위와 상관없이 가장 뒤에 놓이도록 따로 표시

    - 빈칸이 아닌 행의 순위를 음수로 뒤집어, 안정 정렬 한 번으로 내림차순과 빈칸 마지막을 함께 얻음
    """
    return [
        (1, 0) if is_blank(value) else (0, -rank)
        for rank, value in zip(ranks, values, strict=True)
    ]

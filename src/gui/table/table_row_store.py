"""VideoTableModel의 행 순서, 정렬 캐시, 검색 문자열을 소유하는 Qt 비의존 저장소

- 표시 순서 배열과 파일명 -> 행 매핑은 항상 같은 `_order`에서 파생해 어긋나지 않게 유지
- 정렬 키와 순위는 적재 순서 기준으로 열마다 한 번만 계산하고 값이 바뀐 열만 버림
- Qt 정렬 방향은 bool(내림차순)로 보관해 Qt 없이도 직접 시험할 수 있게 함
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from src.core.models import VideoEvaluation
from src.gui.table.frame_analysis_columns import ACTIVE_FRAME_SORT_RANK_BLANK
from src.gui.table.table_columns import ENCODE_STATE_BLANK_SORT_RANK
from src.gui.table.table_display_values import comparable_sort_key

# - (열 번호, 내림차순 여부). bool로 두어 Qt 정렬 방향에 의존하지 않음
SortEntry = tuple[int, bool]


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


class TableRowStore:
    """행 목록, 표시 순서, 정렬 캐시, 검색 문자열 상태를 소유하는 저장소"""

    def __init__(
        self,
        sort_value: Callable[[VideoEvaluation, int], Any],
        *,
        blank_last: Mapping[int, Callable[[Any], bool]] | None = None,
    ) -> None:
        self._sort_value = sort_value
        self._blank_last = dict(blank_last or {})
        self.base_evaluations: list[VideoEvaluation] = []
        # - 표시 순서 목록과 적재 순서 목록. data()가 행 번호로 바로 찾도록 공개 속성으로 둠
        self.evaluations: list[VideoEvaluation] = []
        self._order: list[int] = []
        self._root_dir: str = ""
        self._filenames: list[str] = []
        self._name_list_changed: bool = False
        self._row_of_filename: dict[str, int] = {}
        self._base_blobs: list[str] = []
        self._search_blobs: list[str] = []
        self._sort_stack: list[SortEntry] = []
        # - 열별 정렬 키 목록(적재 순서). 데이터 교체 시 한 번만 계산하고 정렬 순위 계산에 재사용
        self._sort_keys_by_col: dict[int, list[Any]] = {}
        # - 열별 정렬 순위(적재 순서). 정렬은 순위 정수로만 비교해 Python 콜백 없이 수행
        self._rank_by_col: dict[int, list[int]] = {}

    @property
    def order(self) -> list[int]:
        """적재 인덱스 기준 표시 순서 목록"""
        return self._order

    @property
    def root_dir(self) -> str:
        """지금 적재된 평가 결과의 작업 폴더 경로"""
        return self._root_dir

    @property
    def name_list_changed(self) -> bool:
        """마지막 적재에서 파일명 목록이 바뀌었는지 여부"""
        return self._name_list_changed

    @property
    def sort_stack(self) -> list[SortEntry]:
        """최근 클릭 순서로 누적된 정렬 우선순위 목록 사본"""
        return list(self._sort_stack)

    def is_in_place(self, evaluations: Sequence[VideoEvaluation], root_dir: str) -> bool:
        """같은 폴더의 같은 파일명 목록을 다시 적재하는지 여부"""
        if not self.base_evaluations or root_dir != self._root_dir:
            return False
        if len(evaluations) != len(self._filenames):
            return False
        return all(
            ev.video.filename == name
            for ev, name in zip(evaluations, self._filenames, strict=True)
        )

    def load(
        self,
        evaluations: Sequence[VideoEvaluation],
        root_dir: str,
        *,
        in_place: bool,
    ) -> None:
        """평가 결과를 적재하고 파생 상태를 초기화. 표시 순서는 호출자가 따로 적용"""
        base = list(evaluations)
        filenames = [ev.video.filename for ev in base]
        self._name_list_changed = not in_place and filenames != self._filenames
        self.base_evaluations = base
        self._filenames = filenames
        self._root_dir = root_dir
        self._sort_keys_by_col = {}
        self._rank_by_col = {}
        self._base_blobs = [self._blob_for(ev) for ev in base]

    def apply_order(self, order: Sequence[int]) -> None:
        """표시 순서와 행 단위 캐시를 적재 인덱스 순서에 맞춰 교체(시그널 없음)"""
        self._order = list(order)
        self.evaluations = [self.base_evaluations[idx] for idx in self._order]
        self._search_blobs = [self._base_blobs[idx] for idx in self._order]
        self._row_of_filename = {
            ev.video.filename: row for row, ev in enumerate(self.evaluations)
        }

    def set_sort_stack(self, stack: Sequence[SortEntry]) -> None:
        """정렬 우선순위 목록을 교체. 순서 재계산은 호출자가 함"""
        self._sort_stack = list(stack)

    def compute_order(self) -> list[int]:
        """정렬 우선순위를 적용한 적재 인덱스 순서 계산

        - 우선순위의 역순으로 안정 정렬을 반복하므로 동률은 적재 순서를 유지
        - 빈칸을 뒤에 두는 열은 내림차순에서도 빈칸 행을 마지막에 남김
        """
        order = list(range(len(self.base_evaluations)))
        for col, descending in reversed(self._sort_stack):
            ranks = self.rank_for(col)
            is_blank = self._blank_last.get(col) if descending else None
            if is_blank is None:
                order.sort(key=ranks.__getitem__, reverse=descending)
                continue
            keys = descending_sort_keys(
                ranks, self.sort_keys_for(col), is_blank=is_blank
            )
            order.sort(key=keys.__getitem__)
        return order

    def sort_keys_for(self, col: int) -> list[Any]:
        """열의 적재 순서 정렬 키 목록(데이터 교체 전까지 캐시)"""
        keys = self._sort_keys_by_col.get(col)
        if keys is None:
            keys = [self._sort_value(ev, col) for ev in self.base_evaluations]
            self._sort_keys_by_col[col] = keys
        return keys

    def rank_for(self, col: int) -> list[int]:
        """열의 정렬 키를 순위 정수로 바꾼 목록(적재 순서), 같은 값은 같은 순위"""
        rank = self._rank_by_col.get(col)
        if rank is None:
            comparable = [
                comparable_sort_key(value) for value in self.sort_keys_for(col)
            ]
            position = {key: idx for idx, key in enumerate(sorted(set(comparable)))}
            rank = [position[key] for key in comparable]
            self._rank_by_col[col] = rank
        return rank

    def get_sort_value(self, row: int, col: int) -> Any:
        """지정 표시 행, 열의 정렬 기준 값"""
        if not 0 <= row < len(self._order):
            return None
        return self.sort_keys_for(col)[self._order[row]]

    def clear_sort_cache(self, columns: Iterable[int]) -> None:
        """지정 열의 정렬 키와 순위 캐시를 비움"""
        for col in columns:
            self._sort_keys_by_col.pop(col, None)
            self._rank_by_col.pop(col, None)

    def get_search_blob(self, row: int) -> str:
        """지정 행의 사전 계산된 소문자 검색 대상 문자열"""
        if 0 <= row < len(self._search_blobs):
            return self._search_blobs[row]
        return ""

    def rows_for_filenames(self, filenames: Iterable[str]) -> set[int]:
        """파일명에 대응하는 현재 표시 행 번호 집합. 없는 이름은 뺌"""
        return {
            self._row_of_filename[name]
            for name in filenames
            if name in self._row_of_filename
        }

    @staticmethod
    def _blob_for(ev: VideoEvaluation) -> str:
        return (
            f"{ev.video.filename} {ev.video.codec} "
            f"{ev.action_label} {ev.reason_label} "
            f"{ev.option_label} {ev.planned_cq or ''}"
        ).lower()


__all__ = [
    "SortEntry",
    "TableRowStore",
    "descending_sort_keys",
    "is_blank_active_frame",
    "is_blank_encode_state",
]

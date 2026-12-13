"""그룹 프록시가 쓰는 그룹 구성, 표시 행 색인, 그룹 합계, 접힘 상태를 홀로 소유하는 모듈

- Qt 객체, 프록시, 화면을 참조하지 않아 위젯 없이 단위 테스트로 검증
- 그룹 집합과 표시 행 목록을 바꾸는 유일한 지점이라 프록시는 읽기와 위임만 함
- 표시 행 구성 요소는 (행 종류 값, 그룹 번호 또는 소스 행 번호) 튜플로 유지해 셀 조회에서 임시 객체를 만들지 않음
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from src.core.settings.ui_state import GROUP_BY_NONE, MAX_COLLAPSED_GROUP_LABELS

__all__ = ["HEADER_ROW", "PLAIN_ROW", "GroupRecord", "GroupRowState"]

# - 표시 행 구성 요소의 첫 값: 머리글이면 HEADER_ROW, 묶기가 없으면 PLAIN_ROW, 묶인 영상 행이면 그룹 번호
# - 둘째 값은 머리글이면 그룹 번호, 영상 행이면 소스 행 번호
HEADER_ROW: int = -1
PLAIN_ROW: int = -2


@dataclass(slots=True)
class GroupRecord:
    """그룹 머리글에 표시할 이름, 영상 수, 예상 절약 합계"""

    label: str
    count: int = 0
    saved_mb: float = 0.0


class GroupRowState:
    """그룹 구성, 표시 행 색인, 그룹 합계, 접힘 상태의 단일 소유자

    - 전체 재구성은 원본 행 순서대로 받은 (그룹 이름, 예상 절약) 쌍으로 그룹을 만듦
    - 묶기가 없으면 쌍을 읽지 않고 소스 행과 1:1 대응하는 표시 행만 만듦
    - 접힘 이름은 지금 그룹에 없어도 예약으로 남겨 부분 재구성에서 빠지지 않게 함
    """

    def __init__(self, group_by: str) -> None:
        self._group_by: str = group_by
        self._groups: list[GroupRecord] = []
        # - 소스 행마다 속한 그룹 번호와 그룹 이름, 데이터 변경이 그룹 구성을 바꿨는지 비교하는 기준
        self._video_rows: list[int] = []
        self._group_keys: list[str] = []
        # - 소스 행마다 지금 합계에 넣은 예상 절약 값, 데이터 변경 시 차이만 더하고 빼기 위한 캐시
        self._row_saved: list[float] = []
        # - 그룹마다 속한 소스 행 목록, 접기와 펼치기를 다시 계산할 때 전체 행을 훑지 않기 위한 색인
        self._rows_by_group: list[list[int]] = []
        # - 소스 행과 그룹 머리글 행의 표시 행 위치, 상수 시간 조회
        self._display_rows: dict[int, int] = {}
        self._header_rows: dict[int, int] = {}
        self._rows: list[tuple[int, int]] = []
        self._collapsed: set[str] = set()
        # - 저장 상태에서 받은 접힌 그룹 이름, 행이 아직 없어 적용하지 못했으면 다음 그룹 구성 때 반영
        self._pending_collapsed: set[str] | None = None

    @property
    def group_by(self) -> str:
        """현재 행 묶기 키, 없음은 빈 문자열"""
        return self._group_by

    def set_group_by(self, group_by: str) -> None:
        """묶기 키를 바꾸고 이전 키의 접힘과 복원 예약을 버림"""
        self._group_by = group_by
        self._collapsed.clear()
        self._pending_collapsed = None

    @property
    def group_count(self) -> int:
        """지금 만들어진 그룹 수, 묶기가 없으면 0"""
        return len(self._groups)

    @property
    def row_count(self) -> int:
        """표시 행 수, 그룹 머리글과 펼쳐진 영상 행을 포함"""
        return len(self._rows)

    @property
    def collapsed_labels(self) -> list[str]:
        """접힌 그룹 이름, 저장 상한까지만 정렬해 반환

        - 필터로 잠시 사라진 그룹의 이름도 유지해 필터를 풀면 접힘이 되살아나게 함
        """
        return sorted(self._collapsed)[:MAX_COLLAPSED_GROUP_LABELS]

    @property
    def saved_collapsed_labels(self) -> list[str]:
        """저장할 접힌 그룹 이름, 아직 행이 없어 적용하지 못한 예약 이름도 포함

        - 검색으로 숨겨진 그룹의 이름을 저장 목록에서 빼면, 그사이 다른 그룹을 접었을 때
          그 접힘이 저장에서 사라져 검색을 풀면 펼쳐진 채로 나타남
        """
        labels = set(self._collapsed)
        labels.update(self._pending_collapsed or ())
        return sorted(labels)[:MAX_COLLAPSED_GROUP_LABELS]

    def set_collapsed_labels(self, labels: Iterable[str]) -> bool:
        """저장한 접힌 그룹 이름을 적용하고 아직 없는 이름은 다음 재구성 때 반영

        - 사라진 그룹 이름은 무시해 폴더 내용이 바뀌어도 나머지 접힘은 유지
        - 시작 복원 중에는 행이 일부만 도착하므로, 지금 없는 이름을 버리지 않고 예약으로 남겨
          뒤이은 그룹 구성에서 적용(일부만 소비하면 나머지 접힘이 사라짐)
        - 반환값은 접힘 집합이 바뀌었는지 여부
        """
        wanted = {label for label in labels if label}
        existing = {group.label for group in self._groups}
        target = wanted & existing
        self._pending_collapsed = wanted - existing or None
        if target == self._collapsed:
            return False
        self._collapsed = target
        return True

    def reset_collapsed(self) -> bool:
        """접힘 상태와 남아 있는 복원 예약을 모두 버려 모든 그룹을 펼친 상태로 되돌림"""
        self._pending_collapsed = None
        if not self._collapsed:
            return False
        self._collapsed = set()
        return True

    def rebuild(self, count: int, pairs: Iterable[tuple[str, float]]) -> None:
        """원본 행 순서대로 그룹과 표시 행을 처음부터 다시 만듦

        - 묶기가 없으면 `pairs`를 소비하지 않고 소스 행과 1:1 대응하는 표시 행만 만듦
        - 묶기가 있으면 행마다 한 번 받은 그룹 이름과 예상 절약으로 그룹 합계와 색인을 채움
        """
        self._groups = []
        self._video_rows = []
        self._group_keys = []
        self._row_saved = []
        self._rows_by_group = []
        if self._group_by == GROUP_BY_NONE:
            self._rows = [(PLAIN_ROW, row) for row in range(count)]
            self._pending_collapsed = None
            self._reindex()
            return
        group_index_by_label: dict[str, int] = {}
        for source_row, (label, saved) in enumerate(pairs):
            group_index = group_index_by_label.get(label)
            if group_index is None:
                group_index = len(self._groups)
                group_index_by_label[label] = group_index
                self._groups.append(GroupRecord(label))
                self._rows_by_group.append([])
            group = self._groups[group_index]
            group.count += 1
            group.saved_mb += saved
            self._row_saved.append(saved)
            self._video_rows.append(group_index)
            self._group_keys.append(label)
            self._rows_by_group[group_index].append(source_row)
        self._apply_pending_collapsed()
        self._rows = self._expanded_rows()
        self._reindex()

    def project(self) -> None:
        """지금 접힘 상태에서 표시 행과 역색인만 다시 만듦, 그룹 구성은 그대로"""
        self._rows = self._expanded_rows()
        self._reindex()

    def toggle_row(self, row: int) -> bool:
        """그룹 머리글 행의 접힘을 뒤집고 접힘 집합이 바뀌었는지 반환

        - 사용자가 직접 접고 펴는 그룹만 바꾸고, 아직 행이 없어 적용하지 못한 다른 그룹의
          복원 예약은 그대로 두어 저장 목록에서 사라지지 않게 함
        """
        if not self.is_header_row(row):
            return False
        label = self._groups[self._rows[row][1]].label
        if self._pending_collapsed is not None:
            self._pending_collapsed.discard(label)
        if label in self._collapsed:
            self._collapsed.discard(label)
        else:
            self._collapsed.add(label)
        return True

    def expand_all(self) -> bool:
        """접힌 그룹을 모두 펼침, 반환값은 화면 접힘 집합이 바뀌었는지 여부

        - 행이 없어 적용하지 못한 복원 예약만 버린 경우는 False이므로, 호출자는
          `saved_collapsed_labels`가 바뀌었는지 따로 확인해야 저장 목록이 어긋나지 않음
        """
        self._pending_collapsed = None
        if not self._collapsed:
            return False
        self._collapsed.clear()
        return True

    def collapse_all(self) -> bool:
        """모든 그룹을 접어 머리글 행만 남김, 반환값은 화면 접힘 집합이 바뀌었는지 여부

        - 지금 그룹이 이미 모두 접혀 있고 복원 예약만 버린 경우는 False이므로, 호출자는
          `saved_collapsed_labels`가 바뀌었는지 따로 확인해야 저장 목록이 어긋나지 않음
        """
        self._pending_collapsed = None
        if self._group_by == GROUP_BY_NONE:
            return False
        labels = {group.label for group in self._groups}
        if labels == self._collapsed:
            return False
        self._collapsed = labels
        return True

    def keys_changed(self, top_row: int, labels: Iterable[str]) -> bool:
        """바뀐 행 범위의 그룹 이름이 하나라도 달라졌는지 확인

        - 이름을 그때그때 받아 비교하므로 첫 차이가 나면 남은 행의 이름은 만들지 않음
        """
        return any(
            self._group_keys[top_row + offset] != label
            for offset, label in enumerate(labels)
        )

    def apply_saved(self, top_row: int, savings: Iterable[float]) -> set[int]:
        """바뀐 행의 예상 절약 차이를 그룹 합계에 반영하고 바뀐 그룹 번호를 반환"""
        changed: set[int] = set()
        for offset, saved in enumerate(savings):
            row = top_row + offset
            previous = self._row_saved[row]
            if saved == previous:
                continue
            self._row_saved[row] = saved
            group_index = self._video_rows[row]
            self._groups[group_index].saved_mb += saved - previous
            changed.add(group_index)
        return changed

    def row_entry(self, row: int) -> tuple[int, int]:
        """표시 행의 (행 종류 값, 그룹 번호 또는 소스 행 번호)"""
        return self._rows[row]

    def is_header_row(self, row: int) -> bool:
        """표시 행이 그룹 머리글 행인지"""
        return 0 <= row < len(self._rows) and self._rows[row][0] == HEADER_ROW

    def is_collapsed_row(self, row: int) -> bool:
        """표시 행이 접힌 그룹의 머리글인지"""
        if not self.is_header_row(row):
            return False
        return self._groups[self._rows[row][1]].label in self._collapsed

    def group(self, group_index: int) -> GroupRecord:
        """그룹 번호의 머리글 이름, 영상 수, 예상 절약 합계"""
        return self._groups[group_index]

    def is_expanded(self, group_index: int) -> bool:
        """그룹 번호의 그룹이 지금 펼쳐져 있는지"""
        return self._groups[group_index].label not in self._collapsed

    def display_row_of_source(self, source_row: int) -> int | None:
        """소스 행의 표시 행 번호, 그룹 머리글이거나 접힌 행이면 None"""
        return self._display_rows.get(source_row)

    def header_row_of_group(self, group_index: int) -> int | None:
        """그룹 번호의 머리글 표시 행 번호, 아직 만들지 않았으면 None"""
        return self._header_rows.get(group_index)

    def header_row_positions(self) -> tuple[int, ...]:
        """그룹 머리글 행의 표시 위치, 병합 서명 비교에 씀"""
        return tuple(sorted(self._header_rows.values()))

    def _expanded_rows(self) -> list[tuple[int, int]]:
        """그룹 머리글과 펼쳐진 그룹의 영상 행을 표시 순서로 나열

        - 그룹별 소스 행 목록을 그대로 이어 붙여 전체 행 수에 비례한 시간만 씀
        """
        rows: list[tuple[int, int]] = []
        for group_index, group in enumerate(self._groups):
            rows.append((HEADER_ROW, group_index))
            if group.label in self._collapsed:
                continue
            rows.extend(
                (group_index, source_row) for source_row in self._rows_by_group[group_index]
            )
        return rows

    def _reindex(self) -> None:
        """표시 행 목록에서 소스 행과 그룹 머리글 행의 위치를 다시 색인"""
        self._display_rows = {}
        self._header_rows = {}
        for row, (kind, payload) in enumerate(self._rows):
            if kind == HEADER_ROW:
                self._header_rows[payload] = row
            else:
                self._display_rows[payload] = row

    def _apply_pending_collapsed(self) -> None:
        """예약한 접힘 이름 중 지금 있는 그룹만 반영하고 남은 이름은 예약에 유지

        - 시작 복원은 행이 일부만 도착한 재구성을 여러 번 거치므로, 첫 재구성에서 예약을 모두
          버리면 뒤에 도착한 그룹의 접힘이 사라짐. 하나도 맞지 않으면 예약을 그대로 남겨 둠
        """
        pending = self._pending_collapsed
        if pending is None:
            return
        existing = {group.label for group in self._groups}
        matched = pending & existing
        if not matched:
            return
        self._collapsed |= matched
        self._pending_collapsed = pending - matched or None

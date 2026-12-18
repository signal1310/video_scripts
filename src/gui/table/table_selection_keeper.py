"""행 초기화 전후로 표 선택과 포커스를 파일명으로 이어 주는 도우미 모듈

- 부분 분석 결과 반영이 행 집합을 다시 만들어 초기화할 때 선택이 지워지지 않게 함
- 시작, 폴더 전환 복원 예약이 있으면 그 흐름이 선택을 다시 정하므로 따로 이어 주지 않음
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from PyQt6.QtCore import QItemSelectionModel

__all__ = ["PendingSelectionRestore", "SelectionHistory", "SelectionKeeper"]


class SelectionHistory:
    """선택 되돌리기 이력과 동기화 보호 깊이를 관리하는 Qt 비의존 상태 객체

    - 선택 파일명 집합만 다뤄 표시 행 번호와 무관하게 재사용
    - 되돌리기, 다시 실행 스택과 마지막 기록 선택을 한 곳에서 갱신
    """

    __slots__ = ("_last_recorded", "_max_entries", "_redo", "_sync_depth", "_undo")

    def __init__(self, max_entries: int) -> None:
        self._max_entries = max_entries
        self._undo: list[frozenset[str]] = []
        self._redo: list[frozenset[str]] = []
        self._last_recorded: frozenset[str] = frozenset()
        self._sync_depth: int = 0

    @property
    def can_restore(self) -> bool:
        """복원 가능한 직전 다중 선택 기록이 있는지"""
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        """되돌릴 수 있는 선택 복원 다시 실행 기록이 있는지"""
        return bool(self._redo)

    @property
    def is_syncing(self) -> bool:
        """내부 선택 동기화 보호가 걸려 있는지"""
        return self._sync_depth > 0

    def begin_sync(self) -> None:
        """내부 선택 동기화 보호를 시작하고 깊이를 올림"""
        self._sync_depth += 1

    def end_sync(self, current: Iterable[str]) -> bool:
        """보호 깊이를 내리고 0이 되면 마지막 기록 선택을 현재 선택으로 맞춤

        - 바깥 보호가 남아 있으면 False를 돌려 이력만 유지
        """
        if self._sync_depth <= 0:
            return False
        self._sync_depth -= 1
        if self._sync_depth != 0:
            return False
        self._last_recorded = frozenset(current)
        return True

    def record(self, current: Iterable[str]) -> bool:
        """보호 밖에서 바뀐 선택을 기록하고 되돌리기 상태가 바뀌었는지 반환

        - 다시 실행 기록은 선택이 바뀐 순간 비움
        - 이전 선택이 다중(2개 이상)이고 현재 선택에 그대로 남지 않았을 때만 되돌리기 스택에 넣음
        """
        if self._sync_depth > 0:
            return False
        curr = frozenset(current)
        prev = self._last_recorded
        if curr == prev:
            return False
        history_dirty = bool(self._redo)
        self._redo.clear()
        if len(prev) >= 2 and not prev.issubset(curr):
            before_len = len(self._undo)
            self._push(self._undo, prev)
            history_dirty = history_dirty or len(self._undo) != before_len
        self._last_recorded = curr
        return history_dirty

    def clear(self, current: Iterable[str]) -> bool:
        """되돌리기, 다시 실행 기록을 비우고 마지막 기록 선택을 현재 선택으로 맞춤

        - 지우기 전에 기록이 있었는지 반환
        """
        had_history = bool(self._undo or self._redo)
        self._undo.clear()
        self._redo.clear()
        self._last_recorded = frozenset(current)
        return had_history

    def step(self, current: Iterable[str], available: set[str], *, forward: bool) -> set[str] | None:
        """되돌리기(forward=False) 또는 다시 실행(forward=True) 한 단계를 꺼냄

        - 현재 표시 가능한 파일명으로 좁혀 바뀌지 않는 후보는 건너뜀
        - 다시 실행에서 빈 집합 후보는 전체 해제 단계로 취급
        - 고른 단계의 현재 선택을 반대 스택에 넣고 대상 집합을 반환, 없으면 None
        """
        src = self._redo if forward else self._undo
        dst = self._undo if forward else self._redo
        curr = frozenset(current)
        while src:
            candidate = src.pop()
            if candidate:
                target = candidate & available
                if not target or target == curr:
                    continue
            elif not forward or not curr:
                continue
            else:
                target = set()
            self._push(dst, curr)
            return set(target)
        return None

    def _push(self, stack: list[frozenset[str]], entry: frozenset[str]) -> None:
        if not stack or stack[-1] != entry:
            stack.append(entry)
            if len(stack) > self._max_entries:
                del stack[0]


class SelectionKeeper:
    """행 초기화 전 선택과 포커스 행의 파일명을 기억해 뒤에 복원"""

    def __init__(self, view: Any) -> None:
        self._view = view
        self.filenames: set[str] | None = None
        self.current: str = ""
        self.dropping: bool = False
        # - 부분 결과 반영이 행 집합을 다시 만들어 초기화할 때 선택과 포커스를 파일명으로 이어 받음
        # - 작업 폴더가 바뀌면 이전 폴더의 선택을 이어 주지 않도록 표 모델에 연결
        # - 생성은 그룹 프록시 reset 연결(그룹 머리글 병합) 뒤에 이루어져야 슬롯 순서가 지켜짐
        view.group_model.modelAboutToBeReset.connect(self.capture)
        view.group_model.modelReset.connect(self.restore)
        view.table_model.root_changed.connect(self.drop)

    def capture(self) -> None:
        """행 초기화 전 선택과 포커스 행의 파일명을 기억"""
        view = self._view
        self.filenames = None
        self.current = ""
        if view.has_pending_selection():
            # - 이번 초기화는 예약 복원이 맡으므로 앞서 남은 해제 표시를 다음 초기화로 넘기지 않음
            self.dropping = False
            return
        selected = view.get_selected_filenames()
        self.filenames = selected or None
        current = view.get_evaluation_at(view.currentIndex())
        if current is not None:
            self.current = current.video.filename

    def drop(self) -> None:
        """작업 폴더가 바뀌었으므로 이번 초기화에서 이전 선택을 이어 주지 않음"""
        self.dropping = True
        self.filenames = None
        self.current = ""

    def restore(self) -> None:
        """행 초기화 뒤 기억한 선택과 포커스를 파일명으로 복원

        - 복원은 선택 기록과 미리 보기 알림을 내지 않도록 보호 안에서 진행
        - 파일명별 표시 행 색인을 직접 만들어 뷰 도우미를 거치지 않음
        """
        view = self._view
        filenames = self.filenames
        current = self.current
        self.filenames = None
        self.current = ""
        dropping = self.dropping
        self.dropping = False
        if dropping or view.has_pending_selection():
            return
        if not filenames and not current:
            return
        group_model = view.group_model
        rows = self.rows_of_filenames()
        # - 포커스 복원 setCurrentIndex가 실행하는 뷰 자동 스크롤이 기준 영상의 맨 위 위치와
        #   가로 스크롤을 덮어쓰지 않도록 복원 전후 스크롤 값을 원래대로 둠
        scroll_bars = [
            bar
            for bar in (view.verticalScrollBar(), view.horizontalScrollBar())
            if bar is not None
        ]
        scroll_values = [bar.value() for bar in scroll_bars]
        view.set_selection_sync_guard(True)
        try:
            sel_model = view.selectionModel()
            if sel_model is None:
                return
            if filenames:
                sel_model.clearSelection()
                for filename, row in rows.items():
                    if filename in filenames:
                        sel_model.select(
                            group_model.index(row, 0),
                            QItemSelectionModel.SelectionFlag.Select
                            | QItemSelectionModel.SelectionFlag.Rows,
                        )
            if current and current in rows:
                sel_model.setCurrentIndex(
                    group_model.index(rows[current], 0),
                    QItemSelectionModel.SelectionFlag.NoUpdate,
                )
        finally:
            for bar, value in zip(scroll_bars, scroll_values, strict=True):
                if bar.value() != value:
                    bar.setValue(value)
            view.set_selection_sync_guard(False)

    def select_filenames(self, filenames: set[str]) -> None:
        """파일명이 일치하는 행만 선택 상태로 복원(재평가로 모델이 초기화된 뒤 선택 유지용)"""
        view = self._view
        sel_model = view.selectionModel()
        if sel_model is None:
            return
        group_model = view.group_model
        rows = [
            row for filename, row in self.rows_of_filenames().items() if filename in filenames
        ]
        view.set_selection_sync_guard(True)
        try:
            sel_model.clearSelection()
            for row in rows:
                sel_model.select(
                    group_model.index(row, 0),
                    QItemSelectionModel.SelectionFlag.Select
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
        finally:
            view.set_selection_sync_guard(False)

    def rows_of_filenames(self) -> dict[str, int]:
        """파일명별 표시 행 색인, 그룹 머리글 행은 빠짐"""
        rows: dict[str, int] = {}
        group_model = self._view.group_model
        for row in range(group_model.rowCount()):
            if group_model.is_group_row(row):
                continue
            ev = self._view.get_evaluation_at(group_model.index(row, 0))
            if ev is not None:
                rows[ev.video.filename] = row
        return rows


class PendingSelectionRestore:
    """행이 채워질 때 저장해 둔 선택 파일명 집합을 한 번만 복원하는 예약"""

    def __init__(self, view: Any) -> None:
        self._view = view
        self._pending: set[str] | None = None

    def request(self, filenames: Iterable[str]) -> None:
        """다음에 행이 채워질 때 복원할 파일명 집합을 예약"""
        names = {name for name in filenames if name}
        self._pending = names or None

    def take(self) -> set[str] | None:
        """예약된 시작, 폴더 전환 선택 복원 목록을 꺼내 반환하고 비움"""
        pending = self._pending
        self._pending = None
        return pending

    def has_pending(self) -> bool:
        """예약된 시작, 폴더 전환 선택 복원이 남아 있는지"""
        return self._pending is not None

    def apply(self) -> None:
        """행이 생기거나 순서가 바뀐 뒤 남은 예약 복원을 적용"""
        if self._pending is None or self._view.is_selection_syncing() or self._view.group_model.rowCount() == 0:
            return
        if pending := self.take():
            self._view.select_filenames(pending)


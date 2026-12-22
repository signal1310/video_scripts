"""표 가로 스크롤 위치와 포커스 행을 저장 상태에서 복원하는 모듈

- 가로 스크롤 범위는 열 폭과 뷰포트 너비가 정해진 뒤에 생기므로 범위가 생길 때까지 예약을 유지
- 포커스 행은 파일명으로 찾아 선택을 건드리지 않고 포커스만 옮기며, 표가 키보드 포커스를 가져가지 않음
"""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QItemSelectionModel, QObject, QTimer

from src.gui.table.table_grouping import filename_at_row, nearest_video_row
from src.gui.table.table_top_restore import preserve_scroll_positions

# - 행이 처음 만들어진 뒤 이만큼 지나도 가로 스크롤 범위가 없으면 저장값을 버림.
#   범위가 계속 0이면 저장값이 의미가 없고, 나중에 사용자가 열 폭을 바꿀 때 화면을 가로채지 않기 위함
VIEWPORT_RESTORE_DEADLINE_MS: int = 1500
# - 저장한 포커스 영상이 없는 채로 행 재구성이 이만큼 조용하면 복원이 끝난 것으로 보고 예약을 버림.
#   화질 분석 결과는 묶어서 반영되므로, 재구성이 이어지는 동안에는 시계를 다시 돌려 기다림
FOCUS_RESTORE_SETTLE_MS: int = 5000

__all__ = [
    "FOCUS_RESTORE_SETTLE_MS",
    "VIEWPORT_RESTORE_DEADLINE_MS",
    "TableViewportRestoreController",
    "attach_viewport_restore",
    "capture_viewport_state",
]


def capture_viewport_state(view: Any) -> tuple[int, str]:
    """현재 표의 가로 스크롤 위치(픽셀)와 포커스 행 영상 파일명"""
    bar = view.horizontalScrollBar()
    left = 0 if bar is None else max(bar.value(), 0)
    return left, filename_at_row(view, view.currentIndex().row())


class TableViewportRestoreController(QObject):
    """저장한 가로 스크롤 위치와 포커스 행을 행 구성이 준비된 뒤 한 번 복원"""

    def __init__(self, view: Any) -> None:
        super().__init__(view)
        # - 표 뷰와의 순환 import를 피하려고 뷰 형식은 느슨하게 받음(table_top_restore와 같은 방식)
        self._view: Any = view
        self._left: int | None = None
        self._filename: str = ""
        # - 저장한 포커스 영상이 표에 없을 때 맨 위 영상으로 대체할지 여부(폴더 전환 복원)
        self._fallback_to_top: bool = False
        # - 맨 위 대체 포커스를 이미 옮겼는지 여부. 저장한 영상이 뒤 재구성에서 들어올 수 있어
        #   예약은 유지한 채 대체만 한 번으로 제한
        self._fallback_applied: bool = False
        # - 복원이 직접 옮기는 포커스 변경을 사용자 조작으로 오인하지 않도록 잠그는 표시
        self._applying: bool = False
        # - 행 초기화 중에 옮긴 포커스는 뒤이은 Qt 선택 모델 초기화가 지우므로 적용을 미루는 표시
        self._resetting: bool = False
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.setInterval(VIEWPORT_RESTORE_DEADLINE_MS)
        self._deadline.timeout.connect(self.settle)
        self._focus_deadline = QTimer(self)
        self._focus_deadline.setSingleShot(True)
        self._focus_deadline.setInterval(FOCUS_RESTORE_SETTLE_MS)
        self._focus_deadline.timeout.connect(self.drop_focus)
        view.group_model.modelAboutToBeReset.connect(self._on_reset_started)
        view.group_model.modelReset.connect(self._on_reset_finished)
        view.group_model.layoutChanged.connect(self._apply)
        sel_model = view.selectionModel()
        if sel_model is not None:
            # - 사용자가 포커스를 직접 옮기면 남은 포커스 예약으로 화면을 되돌리지 않음
            sel_model.currentChanged.connect(self._on_current_changed)
        bar = view.horizontalScrollBar()
        if bar is not None:
            bar.rangeChanged.connect(lambda _min, _max: self._apply())
            # - 사용자가 직접 움직인 뒤에는 저장값으로 화면을 되돌리지 않음
            bar.actionTriggered.connect(self._drop_left)
            bar.sliderPressed.connect(self._drop_left)
        vertical = view.verticalScrollBar()
        if vertical is not None:
            # - 사용자가 세로로 스크롤하면 남은 포커스 예약으로 화면을 되돌리지 않음
            vertical.actionTriggered.connect(self._drop_focus_on_scroll)
            vertical.sliderPressed.connect(self.drop_focus)

    @property
    def pending_left(self) -> int | None:
        """아직 적용하지 못한 가로 스크롤 위치, 예약이 없으면 None"""
        return self._left

    def request(self, left: int, filename: str, *, fallback_to_top: bool = False) -> None:
        """행 구성이 준비되면 적용할 가로 스크롤 위치와 포커스 파일명을 예약

        - 표에 이미 행이 있으면 바로 적용
        - fallback_to_top이면 저장한 포커스 영상이 없을 때 맨 위 영상으로 포커스를 옮김
        """
        self._left = left if left > 0 else None
        self._filename = filename
        self._fallback_to_top = fallback_to_top
        self._fallback_applied = False
        self._deadline.stop()
        self._focus_deadline.stop()
        self._apply()

    def release(self) -> None:
        """남은 복원 예약을 버려 이후 행 재구성이 화면을 옮기지 않게 함"""
        self._deadline.stop()
        self._focus_deadline.stop()
        self._left = None
        self._filename = ""
        self._fallback_to_top = False
        self._fallback_applied = False

    def drop_focus(self) -> None:
        """포커스 행 예약만 버림

        - 저장한 영상을 찾지 못한 채 행 재구성이 잠잠해졌거나 사용자가 직접 포커스, 스크롤을 옮겼을 때 호출
        """
        self._focus_deadline.stop()
        self._filename = ""
        self._fallback_to_top = False
        self._fallback_applied = False

    def settle(self) -> None:
        """가로 스크롤 범위가 끝내 생기지 않았으므로 그 예약만 버림"""
        self._deadline.stop()
        self._left = None

    def _drop_left(self, *_args: int) -> None:
        self.settle()

    def _drop_focus_on_scroll(self, *_args: int) -> None:
        self.drop_focus()

    def _on_current_changed(self, current: object, _previous: object) -> None:
        """사용자가 포커스 행을 직접 옮겼으면 남은 포커스 예약을 버림

        - 모델 재구성은 포커스를 무효 인덱스로 비우거나 선택 복원 보호 안에서
          이전 포커스를 되살리므로 그 신호는 사용자 조작으로 보지 않음
        """
        if self._applying:
            return
        is_valid = getattr(current, "isValid", None)
        if callable(is_valid) and not is_valid():
            return
        is_syncing = getattr(self._view, "is_selection_syncing", None)
        if callable(is_syncing) and is_syncing():
            return
        self.drop_focus()

    def _on_reset_started(self) -> None:
        self._resetting = True

    def _on_reset_finished(self) -> None:
        self._resetting = False
        self._apply()

    def _apply(self) -> None:
        """행이 준비되었으면 남은 예약을 적용

        - 가로 스크롤 예약은 적용 전에 비워, 적용 중에 나오는 재구성 신호가 같은 값을 다시 적용하지 않게 함
        - 포커스 예약은 저장한 영상을 찾아 포커스를 옮겼을 때만 비움. 첫 행 집합에 없으면 뒤이은
          재구성에서 다시 찾아야 하므로, 찾지 못한 동안에는 정착 시간을 되풀이해 기다림
        """
        if self._resetting:
            return
        if self._view.group_model.rowCount() == 0:
            self._focus_deadline.stop()
            return
        left, self._left = self._left, None
        # - 포커스 행을 옮기면 그 행이 보이도록 가로 스크롤도 움직이므로 저장한 가로 위치는 그 뒤에 적용
        if self._filename and self._apply_current(self._filename):
            self.drop_focus()
        elif self._filename:
            # - 폴더 전환 복원은 맨 위 행으로 한 번만 대체하고, 저장한 영상은 뒤 재구성에서 다시 찾음
            # - 영상 행이 아직 없으면(모든 그룹 접힘) 대체를 미뤄 다음 재구성에서 다시 시도
            if (
                self._fallback_to_top
                and not self._fallback_applied
                and self._apply_fallback_top()
            ):
                self._fallback_applied = True
            # - 저장한 영상이 아직 없으면 정착 시간을 되풀이해 기다리고, 시간이 지나면 예약을 버림
            # - 영상 행이 하나도 없는 접힘 상태에서는 기다리는 영상이 보이지 않으므로 시간을 흘려보내지 않음
            if self._has_video_rows():
                self._focus_deadline.start()
            else:
                self._focus_deadline.stop()
        if left is not None:
            self._apply_left(left)

    def _has_video_rows(self) -> bool:
        """표시 행 중 영상 행이 하나 이상 있는지 확인(그룹 머리글만 있으면 거짓)"""
        model = self._view.group_model
        return any(not model.is_group_row(row) for row in range(model.rowCount()))

    def _apply_left(self, left: int) -> None:
        bar = self._view.horizontalScrollBar()
        if bar is None:
            return
        if bar.maximum() <= bar.minimum():
            # - 열 폭 계산 전에는 스크롤 범위가 없으므로 범위가 생길 때까지 예약을 유지
            self._left = left
            if not self._deadline.isActive():
                self._deadline.start()
            return
        self._view.updateGeometries()
        bar.setValue(min(left, bar.maximum()))

    def _apply_current(self, filename: str) -> bool:
        """저장한 파일명 행을 찾아 포커스만 옮김, 찾았으면 True

        - 저장한 영상이 표에 없으면 포커스를 다른 행으로 옮기지 않음
        """
        row = _find_filename_row(self._view, filename)
        if row is None:
            return False
        sel_model = self._view.selectionModel()
        if sel_model is None:
            return False
        # - 맨 위 기준이 살아 있을 때만 포커스 복원의 자동 스크롤이 기준 위치를 덮어쓰지 않게 막음
        top_restore = getattr(self._view, "top_restore", None)
        self._applying = True
        try:
            with preserve_scroll_positions(
                self._view, enabled=bool(getattr(top_restore, "active", False))
            ):
                sel_model.setCurrentIndex(
                    self._view.group_model.index(row, 0),
                    QItemSelectionModel.SelectionFlag.NoUpdate,
                )
        finally:
            self._applying = False
        return True

    def _apply_fallback_top(self) -> bool:
        """저장한 포커스 영상이 없을 때 맨 위에 보이는 영상 행으로 포커스만 옮김, 영상 행이 없으면 False

        - 살아 있는 맨 위 기준이나 지금 뷰포트 맨 위 영상 행을 목표로 삼아 포커스가 화면 밖에 놓이지 않게 함
        - 포커스 이동이 자동 스크롤로 맨 위 위치를 덮어쓰지 않게 항상 스크롤을 보존
        """
        if self._view.group_model.rowCount() == 0:
            return False
        row = self._fallback_top_row()
        if row is None:
            return False
        sel_model = self._view.selectionModel()
        if sel_model is None:
            return False
        self._applying = True
        try:
            with preserve_scroll_positions(self._view):
                sel_model.setCurrentIndex(
                    self._view.group_model.index(row, 0),
                    QItemSelectionModel.SelectionFlag.NoUpdate,
                )
        finally:
            self._applying = False
        return True

    def _fallback_top_row(self) -> int | None:
        """맨 위 기준이나 뷰포트 맨 위 영상 행, 영상 행이 하나도 없으면 None"""
        top_key = getattr(self._view, "top_visible_row_key", None)
        key = top_key() if callable(top_key) else None
        if (
            isinstance(key, tuple)
            and len(key) == 2
            and isinstance(key[0], str)
            and isinstance(key[1], int)
        ):
            row = nearest_video_row(self._view, key[0], key[1])
        else:
            row = nearest_video_row(self._view, "", 0)
        return None if self._view.group_model.is_group_row(row) else row


def _find_filename_row(view: Any, filename: str) -> int | None:
    """표시 행 중 파일명이 같은 영상 행, 없으면 None"""
    model = view.group_model
    for row in range(model.rowCount()):
        if filename_at_row(view, row) == filename:
            return row
    return None


def attach_viewport_restore(
    view: Any, layout: Any, *, fallback_to_top: bool = False
) -> TableViewportRestoreController:
    """저장된 가로 스크롤 위치와 포커스 파일명을 표에 다시 적용하도록 연결

    - 레이아웃 형식은 호출부가 정하므로 느슨하게 받음
    - 표마다 컨트롤러를 하나만 두어, 저장 상태를 다시 적용해도 신호 연결이 쌓이지 않게 함
    """
    controller = getattr(view, "_viewport_restore", None)
    if not isinstance(controller, TableViewportRestoreController):
        controller = TableViewportRestoreController(view)
        view._viewport_restore = controller
    controller.request(
        int(layout.table_left_scroll),
        str(layout.table_current_filename),
        fallback_to_top=fallback_to_top,
    )
    return controller

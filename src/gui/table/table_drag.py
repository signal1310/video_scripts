"""테이블 선택 행의 외부 파일 드래그 MIME 생성, 복사 전용 OS 커서 드래그 실행, 끌기 상태 관리 모듈"""

import os
from collections.abc import Callable, Sequence

from PyQt6.QtCore import QItemSelectionModel, QMimeData, QModelIndex, QPoint, Qt, QUrl
from PyQt6.QtGui import QDrag, QMouseEvent
from PyQt6.QtWidgets import QAbstractItemView, QApplication, QWidget

from src.core.analysis.file_manager import resolve_video_filepath
from src.core.models import VideoEvaluation


def collect_draggable_file_paths(
    root_dir: str,
    evals: Sequence[VideoEvaluation],
) -> list[str]:
    """선택된 평가 항목에서 실제로 존재하는 로컬 영상 파일 절대 경로 목록 추출

    - 작업 폴더 기준 물리 경로를 사용
    - 동일 물리 경로 중복은 제거하고 선택 순서를 유지
    """
    if not root_dir:
        return []
    paths: list[str] = []
    seen: set[str] = set()
    for ev in evals:
        resolved = resolve_video_filepath(root_dir, ev.video)
        norm_path = os.path.normpath(os.path.abspath(resolved))
        norm_key = os.path.normcase(norm_path)
        if norm_key in seen or not os.path.isfile(norm_path):
            continue
        seen.add(norm_key)
        paths.append(norm_path)
    return paths


def build_file_drag_mime_data(file_paths: Sequence[str]) -> QMimeData:
    """로컬 파일 경로 목록을 외부 앱 드롭용 file:// URL MIME 데이터로 구성"""
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(os.path.normpath(path)) for path in file_paths])
    return mime


def start_table_file_drag(
    widget: QWidget,
    file_paths: Sequence[str],
) -> Qt.DropAction:
    """선택된 파일 경로 목록으로 복사 전용 외부 드래그 세션을 시작하고 결과를 반환

    - 별도 드래그 픽스맵 창을 띄우지 않고 OS 커서만 사용해 원격 제어 환경 지연을 방지
    - MoveAction을 제외해 탐색기 드롭 시 원본 이동과 매니페스트 불일치를 방지
    """
    if not file_paths:
        return Qt.DropAction.IgnoreAction
    drag = QDrag(widget)
    drag.setMimeData(build_file_drag_mime_data(file_paths))
    return drag.exec(Qt.DropAction.CopyAction)


class TableDragController:
    """선택 행 외부 드래그 후보와 지연 단일 선택 상태를 관리

    - 마우스 누름에서 기록한 시작 위치와 지연 단일 선택 인덱스는 항상 함께 지움
    """

    __slots__ = (
        "_can_start_drag_provider",
        "_drag_start_pos",
        "_pending_single_select_index",
        "_start_drag",
        "_view",
    )

    def __init__(
        self,
        view: QAbstractItemView,
        can_start_drag_provider: Callable[[], bool] | None,
        start_drag: Callable[[], list[str]],
    ) -> None:
        self._view = view
        self._can_start_drag_provider = can_start_drag_provider
        # - 드래그 시작과 완료 신호는 뷰가 맡고, 여기서는 시작 요청만 보냄(순환 참조 방지)
        self._start_drag = start_drag
        self._drag_start_pos: QPoint | None = None
        self._pending_single_select_index: QModelIndex | None = None

    def reset(self) -> None:
        """끌기 시작 위치와 지연 단일 선택 인덱스를 함께 비움"""
        self._drag_start_pos = None
        self._pending_single_select_index = None

    def can_start(self) -> bool:
        """외부 드래그를 시작해도 되는지"""
        return self._can_start_drag_provider is None or self._can_start_drag_provider()

    def handle_mouse_press(self, event: QMouseEvent, idx: QModelIndex) -> bool:
        """선택 행 좌클릭을 끌기 후보로 기록하고 이 컨트롤러가 처리했는지 반환

        - 이미 선택된 행은 다중 선택을 유지한 채로 두고 놓을 때 단일 선택으로 바꿀 후보를 남김
        """
        self.reset()
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        sel_model = self._view.selectionModel()
        if event.modifiers() != Qt.KeyboardModifier.NoModifier or sel_model is None:
            return False
        if sel_model.isSelected(idx):
            self._pending_single_select_index = idx
        else:
            sel_model.setCurrentIndex(
                idx,
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
            )
        self._drag_start_pos = event.pos()
        self._view.setFocus()
        event.accept()
        return True

    def handle_mouse_move(self, event: QMouseEvent) -> bool:
        """끌기 후보 상태에서 시작 거리를 넘으면 외부 드래그를 시작하고 처리 여부 반환"""
        if self._drag_start_pos is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            return False
        if (event.pos() - self._drag_start_pos).manhattanLength() >= QApplication.startDragDistance():
            self.reset()
            self._start_drag()
            self._view.setState(QAbstractItemView.State.NoState)
        event.accept()
        return True

    def handle_mouse_release(self, event: QMouseEvent) -> bool:
        """끌지 않고 놓은 선택 행을 단일 선택으로 바꾸고 처리 여부 반환"""
        pending_idx = self._pending_single_select_index
        was_drag_candidate = self._drag_start_pos is not None
        self.reset()
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        if pending_idx is not None and pending_idx.isValid():
            sel_model = self._view.selectionModel()
            if sel_model is not None:
                sel_model.setCurrentIndex(
                    pending_idx,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
                )
            self._view.setState(QAbstractItemView.State.NoState)
            event.accept()
            return True
        if was_drag_candidate:
            self._view.setState(QAbstractItemView.State.NoState)
            event.accept()
            return True
        return False

    def collect_paths(self, root_dir: str, selected: Sequence[VideoEvaluation]) -> list[str]:
        """선택 평가의 실존 파일 경로 목록 반환"""
        return collect_draggable_file_paths(root_dir, selected)

    def start_drag(self, paths: Sequence[str]) -> None:
        """미리 모은 실존 파일 경로 목록으로 외부 드래그 시작"""
        start_table_file_drag(self._view, paths)

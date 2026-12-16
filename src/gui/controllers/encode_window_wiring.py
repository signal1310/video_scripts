"""인코딩 진행 창과 메인 표 임시 보기의 생성과 조작을 잇는 모듈

- 진행 창은 메인 창의 자식이 아닌 독립 창이며, 처음 만들 때만 메인 창 가운데에 둠
- 창을 만드는 시점의 설정과 콜백을 넘겨, 창을 쓰는 쪽은 이 모듈의 메서드만 부름
"""

from collections.abc import Callable, Mapping
from typing import Protocol

from PyQt6.QtWidgets import QWidget

from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.settings.shortcuts import resolve_shortcuts
from src.gui.controllers.batch_view_controller import BatchViewCoordinator, BatchViewHost
from src.gui.controllers.encode_controller import EncodeController
from src.gui.controllers.encode_item_actions import EncodeItemActions
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.encode.encode_progress_window import EncodeProgressWindow


class CompareOpener(Protocol):
    """진행 창의 결과 목록에서 요청한 전후 비교를 미리 보기 창의 비교 모드로 넘기는 열기 함수"""

    def __call__(self, source: str, *, owner: QWidget | None = None) -> None:
        """원본 경로와 비교를 요청한 창을 받아 비교 모드를 엶"""
        ...


class EncodeWindowWiring:
    """인코딩 진행 창과 메인 표 임시 보기를 만들어 창 조작을 잇는 협력 객체

    - 진행 창은 배치 시작 때 미리 만들어 첫 이벤트를 놓치지 않게 하고, 한 번 만든 창을 재사용함
    - 메인 표 임시 보기는 표 위젯이 연결되고 배치 항목이 있을 때만 엶
    """

    def __init__(
        self,
        parent: QWidget,
        controller: EncodeController,
        book: EncodeBatchBook,
        session: SessionCoordinator,
        items: Callable[[], EncodeItemActions],
        start_requested: Callable[[frozenset[str]], None],
        get_open_settings: Callable[[], Callable[[], None]],
        get_batch_view_host: Callable[[], BatchViewHost | None],
        get_refresh_counts: Callable[[], Callable[[], None]],
        on_close_cancel: Callable[[], None],
        compare_files: CompareOpener | None = None,
    ) -> None:
        self._parent: QWidget = parent
        self._controller: EncodeController = controller
        self._book: EncodeBatchBook = book
        self._session: SessionCoordinator = session
        self._items: Callable[[], EncodeItemActions] = items
        self._start_requested: Callable[[frozenset[str]], None] = start_requested
        self._get_open_settings: Callable[[], Callable[[], None]] = get_open_settings
        self._get_batch_view_host: Callable[[], BatchViewHost | None] = get_batch_view_host
        self._get_refresh_counts: Callable[[], Callable[[], None]] = get_refresh_counts
        self._on_close_cancel: Callable[[], None] = on_close_cancel
        self._compare_files: CompareOpener | None = compare_files
        self._window: EncodeProgressWindow | None = None
        self._main_table_view: BatchViewCoordinator | None = None
        # - 진행 창도 표, 미리 보기와 같은 전후 비교 전환 단축키를 읽도록 최신 설정을 넘김
        self._get_shortcuts: Callable[[], Mapping[str, str]] = lambda: resolve_shortcuts(
            session.state.ui.shortcuts
        )

    def progress_window(self) -> EncodeProgressWindow:
        """진행 창을 돌려주고, 아직 없으면 만들어 재사용. 처음 만들 때만 메인 창 가운데에 둠"""
        if self._window is None:
            window = EncodeProgressWindow(
                self._controller,
                self._book,
                self._items(),
                None,
                start_requested=self._start_requested,
                open_settings=self._get_open_settings(),
                get_shortcuts=self._get_shortcuts,
                show_in_table=self.show_in_main_table,
            )
            window.close_cancel_requested.connect(self._on_close_cancel)
            if self._parent.isVisible():
                center = self._parent.frameGeometry().center()
                window.move(center.x() - window.width() // 2, center.y() - window.height() // 2)
            self._window = window
        return self._window

    def existing_progress_window(self) -> EncodeProgressWindow | None:
        """이미 만든 진행 창. 아직 만들지 않았으면 없음"""
        return self._window

    def open_progress_window(self) -> None:
        """인코딩 진행 창을 보이게 함. 배치가 없으면 빈 상태로 열림"""
        window = self.progress_window()
        window.show()
        window.raise_()
        window.activateWindow()

    def hide_progress_window(self) -> None:
        """독립 창인 진행 창을 숨김. 창을 아직 만들지 않았으면 아무 것도 하지 않음"""
        if self._window is not None:
            self._window.hide()

    def show_in_main_table(self) -> None:
        """메인 창을 앞으로 가져와 이번 배치 영상과 인코딩 열만 보는 임시 보기를 엶

        - 진행 창은 모달이 아니므로 닫지 않고 그대로 둠
        """
        if self._get_batch_view_host() is None or self._book.total() <= 0:
            return
        self._main_table_view_coordinator().show(self._book)

    def update_main_table(self) -> None:
        """메인 표 임시 보기가 열려 있으면 배치 상태를 다시 씀. 열린 보기가 없으면 무시"""
        if self._main_table_view is not None:
            self._main_table_view.update(self._book)

    def compare_from_progress(self, source: str) -> None:
        """진행 창의 결과 목록에서 요청한 전후 비교를 진행 창을 소유자로 넘겨 엶

        - 미리 보기 창의 소유자를 진행 창으로 두어, 미리 보기 활성화가 메인 창을 진행 창 위로 올리지 않게 함
        """
        opener = self._compare_files
        if opener is None:
            return
        opener(source, owner=self.progress_window())

    def _main_table_view_coordinator(self) -> BatchViewCoordinator:
        """메인 표 임시 보기 조율자를 한 번만 만들고 재사용. 첫 요청 때 창의 위젯을 읽음"""
        if self._main_table_view is None:
            host = self._get_batch_view_host()
            if host is None:
                raise RuntimeError("메인 표 임시 보기 위젯이 연결되지 않았습니다.")
            self._main_table_view = BatchViewCoordinator(
                self._parent, host, self._session, self._get_refresh_counts()
            )
        return self._main_table_view


__all__ = ["CompareOpener", "EncodeWindowWiring"]

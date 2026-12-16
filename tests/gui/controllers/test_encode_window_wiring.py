"""인코딩 진행 창과 메인 표 임시 보기 배선의 생성, 표시, 위임을 검증

- 진행 창 클래스와 메인 표 조율자는 가짜로 바꿔 실제 창이나 FFmpeg에 닿지 않음
"""

import os
from typing import Any
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QWidget

from src.core.encode.encode_batch_book import EncodeBatchBook
from src.gui.controllers import encode_window_wiring as wiring_module
from src.gui.controllers.encode_window_wiring import CompareOpener, EncodeWindowWiring
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


class EncodeWindowWiringTests(GuiTestCase):
    """진행 창과 메인 표 임시 보기를 만드는 배선 하나의 동작을 검증"""

    def setUp(self) -> None:
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.controller = mock.Mock()
        self.book = EncodeBatchBook()
        self.session = mock.Mock()
        self.items = mock.Mock()
        self.host: Any = None
        self.refresh = mock.Mock()
        self.on_close_cancel = mock.Mock()
        self.start_requested = mock.Mock()
        self.open_settings = mock.Mock()
        self.wiring = self._make_wiring()

    def _make_wiring(self, compare_files: CompareOpener | None = None) -> EncodeWindowWiring:
        """진행 창 위젯과 표 호스트를 테스트가 바꿔 끼울 수 있는 배선 하나"""
        return EncodeWindowWiring(
            self.parent,
            self.controller,
            self.book,
            self.session,
            items=lambda: self.items,
            start_requested=self.start_requested,
            get_open_settings=lambda: self.open_settings,
            get_batch_view_host=lambda: self.host,
            get_refresh_counts=lambda: self.refresh,
            on_close_cancel=self.on_close_cancel,
            compare_files=compare_files,
        )

    def test_open_progress_window_creates_the_window_once_and_shows_it(self) -> None:
        """진행 창을 두 번 열어도 창은 하나만 만들고, 콜백 배선과 표시 동작이 그 창에 닿는지 검증"""
        self.assertIsNone(self.wiring.existing_progress_window())
        with mock.patch.object(wiring_module, "EncodeProgressWindow") as window_class:
            self.wiring.open_progress_window()
            self.wiring.open_progress_window()
        window_class.assert_called_once()
        window = window_class.return_value
        self.assertEqual(
            window_class.call_args.args, (self.controller, self.book, self.items, None)
        )
        kwargs = window_class.call_args.kwargs
        self.assertEqual(
            sorted(kwargs),
            ["get_shortcuts", "open_settings", "show_in_table", "start_requested"],
        )
        self.assertIs(kwargs["start_requested"], self.start_requested)
        self.assertIs(kwargs["open_settings"], self.open_settings)
        # - 단축키 접근자는 배선이 최신 설정으로 만든 하나만 넘어가야 함
        self.session.state.ui.shortcuts = {"classify.compare_selected": "Ctrl+Shift+X"}
        shortcuts = kwargs["get_shortcuts"]()
        self.assertEqual(shortcuts["classify.compare_selected"], "Ctrl+Shift+X")
        self.assertEqual(kwargs["show_in_table"], self.wiring.show_in_main_table)
        window.close_cancel_requested.connect.assert_called_once_with(self.on_close_cancel)
        self.assertIs(self.wiring.progress_window(), window)
        self.assertIs(self.wiring.existing_progress_window(), window)
        self.assertEqual(window.show.call_count, 2)
        self.assertEqual(window.raise_.call_count, 2)
        self.assertEqual(window.activateWindow.call_count, 2)

    def test_show_in_main_table_delegates_the_batch_to_the_view(self) -> None:
        """표 아이콘 동작이 메인 표 임시 보기 조율자에 지금 배치를 넘기고, 위젯이 없으면 만들지 않는지 검증"""
        self.book.start(["C:/work/a.mp4"])
        with mock.patch.object(wiring_module, "BatchViewCoordinator") as unlinked:
            self.wiring.show_in_main_table()
        unlinked.assert_not_called()

        self.host = mock.Mock()
        with mock.patch.object(wiring_module, "BatchViewCoordinator") as view_class:
            self.wiring.show_in_main_table()
        view_class.assert_called_once_with(self.parent, self.host, self.session, self.refresh)
        view_class.return_value.show.assert_called_once_with(self.book)

    def test_compare_from_progress_passes_the_source_and_the_window_as_owner(self) -> None:
        """진행 창의 비교 요청이 원본 경로와 진행 창을 소유자로 비교 열기 함수에 넘어가는지 검증"""
        calls: list[tuple[str, object]] = []

        def open_compare(source: str, *, owner: QWidget | None = None) -> None:
            calls.append((source, owner))

        wiring = self._make_wiring(compare_files=open_compare)
        with mock.patch.object(wiring_module, "EncodeProgressWindow") as window_class:
            wiring.compare_from_progress("C:/work/a.mp4")
        self.assertEqual(calls, [("C:/work/a.mp4", window_class.return_value)])

    def test_compare_from_progress_without_an_opener_opens_no_window(self) -> None:
        """비교 열기 함수가 없으면 진행 창도 만들지 않고 조용히 넘어가는지 검증"""
        with mock.patch.object(wiring_module, "EncodeProgressWindow") as window_class:
            self.wiring.compare_from_progress("C:/work/a.mp4")
        window_class.assert_not_called()

    def test_update_and_hide_do_nothing_before_the_window_and_view_exist(self) -> None:
        """진행 창과 임시 보기를 만들기 전에는 갱신과 숨김이 아무 것도 만들지 않는지 검증"""
        with (
            mock.patch.object(wiring_module, "EncodeProgressWindow") as window_class,
            mock.patch.object(wiring_module, "BatchViewCoordinator") as view_class,
        ):
            self.wiring.update_main_table()
            self.wiring.hide_progress_window()
        window_class.assert_not_called()
        view_class.assert_not_called()

    def test_update_reaches_the_open_view_and_hide_reaches_the_open_window(self) -> None:
        """임시 보기와 진행 창이 열린 뒤에는 갱신과 숨김이 각각 그 객체에 닿는지 검증"""
        self.book.start(["C:/work/a.mp4"])
        self.host = mock.Mock()
        with (
            mock.patch.object(wiring_module, "EncodeProgressWindow") as window_class,
            mock.patch.object(wiring_module, "BatchViewCoordinator") as view_class,
        ):
            self.wiring.open_progress_window()
            self.wiring.show_in_main_table()
            self.wiring.update_main_table()
            self.wiring.hide_progress_window()
        view_class.return_value.update.assert_called_once_with(self.book)
        self.assertEqual(window_class.return_value.hide.call_count, 1)

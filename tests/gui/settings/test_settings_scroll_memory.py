"""설정 범주 페이지 세로 스크롤 기억 조정자 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QScrollArea,
    QScrollBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.gui.settings.settings_scroll_memory import SettingsScrollMemory
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])

# - 세로 스크롤 범위가 생기는 본문 높이, 범위가 남지 않는 본문 높이
_TALL_BODY_HEIGHT: int = 3000
_SHORT_BODY_HEIGHT: int = 20
# - 새 창에서 범위가 크게 줄어드는지 보려고 첫 창과 높이를 나눠 두는 값
_FIRST_BODY_HEIGHT: int = 6000
_NARROW_BODY_HEIGHT: int = 600
_DIALOG_WIDTH: int = 480
_DIALOG_HEIGHT: int = 360


def _build_dialog(
    body_heights: tuple[int, ...],
) -> tuple[QDialog, QTabWidget, list[QScrollArea], list[QWidget]]:
    """본문 높이만 다른 스크롤 페이지로 구성한 대역 설정 창을 만듦"""
    dialog = QDialog()
    layout = QVBoxLayout(dialog)
    tabs = QTabWidget(dialog)
    layout.addWidget(tabs)
    scrolls: list[QScrollArea] = []
    bodies: list[QWidget] = []
    for height in body_heights:
        page = QWidget(tabs)
        page_layout = QVBoxLayout(page)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        body = QWidget(scroll)
        body.setMinimumHeight(height)
        scroll.setWidget(body)
        page_layout.addWidget(scroll)
        tabs.addTab(page, "페이지")
        scrolls.append(scroll)
        bodies.append(body)
    dialog.resize(_DIALOG_WIDTH, _DIALOG_HEIGHT)
    return dialog, tabs, scrolls, bodies


class SettingsScrollMemoryTests(GuiTestCase):
    """탭 이탈, 숨김, 새 창에서의 기록과 복원, 범위 보정 검증"""

    def _open(
        self,
        body_heights: tuple[int, ...] = (_TALL_BODY_HEIGHT, _TALL_BODY_HEIGHT),
        memory: SettingsScrollMemory | None = None,
    ) -> tuple[QDialog, QTabWidget, list[QScrollArea], list[QWidget], SettingsScrollMemory]:
        """스크롤 페이지 대역 창을 띄우고 기억을 배선"""
        dialog, tabs, scrolls, bodies = _build_dialog(body_heights)
        self.addCleanup(dialog.close)
        owner = memory if memory is not None else SettingsScrollMemory()
        owner.bind(dialog, tabs)
        dialog.show()
        _APP.processEvents()
        return dialog, tabs, scrolls, bodies, owner

    @staticmethod
    def _bar(scroll: QScrollArea) -> QScrollBar:
        """스크롤 영역의 세로 막대(항상 있으므로 없으면 실패)"""
        bar = scroll.verticalScrollBar()
        assert bar is not None
        return bar

    @classmethod
    def _scroll_to(cls, scroll: QScrollArea, value: int) -> int:
        """스크롤 값을 지정하고 실제로 반영된 값을 반환"""
        bar = cls._bar(scroll)
        bar.setValue(value)
        return bar.value()

    def test_tab_leave_records_the_value_and_return_restores_it(self) -> None:
        """탭을 떠날 때 값을 기록하고 돌아오면 같은 위치로 복원하는지 검증"""
        _dialog, tabs, scrolls, _bodies, memory = self._open()
        self.assertEqual(self._scroll_to(scrolls[0], 500), 500)

        tabs.setCurrentIndex(1)
        _APP.processEvents()
        self.assertEqual(memory.value(0), 500)

        tabs.setCurrentIndex(0)
        _APP.processEvents()
        self.assertEqual(self._bar(scrolls[0]).value(), 500)

    def test_hide_records_the_current_page(self) -> None:
        """창을 닫아 숨길 때 지금 페이지의 값을 기록하는지 검증"""
        dialog, tabs, scrolls, _bodies, memory = self._open()
        tabs.setCurrentIndex(1)
        _APP.processEvents()
        scrolled = self._scroll_to(scrolls[1], 420)

        dialog.hide()
        _APP.processEvents()

        self.assertEqual(memory.value(1), scrolled)
        self.assertEqual(memory.value(0), 0)

    def test_new_dialog_built_by_the_same_memory_restores_the_value(self) -> None:
        """같은 기억으로 새로 만든 창이 앞 창의 스크롤 값을 이어받는지 검증"""
        first, first_tabs, first_scrolls, _bodies, memory = self._open()
        scrolled = self._scroll_to(first_scrolls[0], 640)
        first_tabs.setCurrentIndex(1)
        _APP.processEvents()
        first.close()
        _APP.processEvents()

        _dialog, _tabs, scrolls, _bodies, _owner = self._open(memory=memory)

        self.assertEqual(self._bar(scrolls[0]).value(), scrolled)

    def test_value_is_clamped_to_the_new_range(self) -> None:
        """새 창의 스크롤 범위가 줄면 기억 값을 범위 끝으로 자르는지 검증"""
        first, first_tabs, first_scrolls, _bodies, memory = self._open((_FIRST_BODY_HEIGHT, _FIRST_BODY_HEIGHT))
        scrolled = self._scroll_to(first_scrolls[0], 900)
        first_tabs.setCurrentIndex(1)
        _APP.processEvents()
        first.close()
        _APP.processEvents()

        _dialog, _tabs, scrolls, _bodies, _owner = self._open((_NARROW_BODY_HEIGHT, _NARROW_BODY_HEIGHT), memory=memory)
        bar = self._bar(scrolls[0])

        self.assertGreater(bar.maximum(), bar.minimum())
        self.assertLess(bar.maximum(), scrolled)
        self.assertEqual(bar.value(), bar.maximum())

    def test_page_without_range_keeps_the_value_and_applies_it_on_show(self) -> None:
        """범위가 아직 없는 페이지는 기록도 복원도 건너뛰고 다음 표시 때 적용하는지 검증"""
        first, first_tabs, first_scrolls, _bodies, memory = self._open()
        scrolled = self._scroll_to(first_scrolls[0], 400)
        first_tabs.setCurrentIndex(1)
        _APP.processEvents()
        first.close()
        _APP.processEvents()

        second, _tabs, scrolls, bodies, _owner = self._open((_SHORT_BODY_HEIGHT, _SHORT_BODY_HEIGHT), memory=memory)
        bar = self._bar(scrolls[0])
        self.assertEqual(bar.maximum(), bar.minimum())

        second.hide()
        _APP.processEvents()
        self.assertEqual(memory.value(0), scrolled)

        bodies[0].setMinimumHeight(_TALL_BODY_HEIGHT)
        second.show()
        _APP.processEvents()

        self.assertEqual(bar.value(), scrolled)

    def test_filter_passes_other_events_through(self) -> None:
        """배선한 필터가 관계없는 이벤트를 소비하지 않고 지금 탭 위젯을 기억하는지 검증"""
        dialog, tabs, _scrolls, _bodies, memory = self._open()

        self.assertFalse(memory.eventFilter(dialog, QEvent(QEvent.Type.Resize)))
        self.assertFalse(memory.eventFilter(dialog, None))
        self.assertFalse(memory.eventFilter(None, QEvent(QEvent.Type.Show)))
        self.assertIs(memory._tab_widget, tabs)


if __name__ == "__main__":
    unittest.main()

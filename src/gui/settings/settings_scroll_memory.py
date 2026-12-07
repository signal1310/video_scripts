"""환경 설정 범주 페이지의 세로 스크롤 위치를 실행 중에 기억하는 모듈

- 값을 대화상자 밖(설정 조정자)에 두어 창을 닫고 새로 만들어도 이어서 복원
- 탭을 떠날 때와 창을 닫을 때 현재 값을 기록하고, 탭이 보이거나 창이 열릴 때 새 범위로 잘라 적용
- 검색 결과에서 행으로 이동하는 명시적 점프는 복원 뒤에 일어나므로 그쪽 위치가 우선
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtWidgets import QDialog, QScrollArea, QScrollBar, QTabWidget


class SettingsScrollMemory(QObject):
    """범주 페이지별 세로 스크롤 값을 기억하고 복원하는 조정자"""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._values: dict[int, int] = {}
        self._scrolls: dict[int, QScrollArea] = {}
        self._tab_widget: QTabWidget | None = None
        self._current_page: int = 0

    def bind(self, dialog: QDialog, tab_widget: QTabWidget) -> SettingsScrollMemory:
        """대화상자의 탭 전환, 표시, 숨김을 배선하고 지금 페이지의 값을 복원

        - 대화상자를 만들 때마다 다시 부르므로 같은 기억으로 새로 만든 창도 값을 이어받음
        - 배선한 페이지는 마지막 대화상자 기준으로 교체되므로 닫힌 창의 페이지는 더 이상 쓰지 않음
        """
        self._scrolls = self._collect_scrolls(tab_widget)
        self._tab_widget = tab_widget
        self._current_page = tab_widget.currentIndex()
        dialog.installEventFilter(self)
        tab_widget.currentChanged.connect(self._on_page_changed)
        self.restore_current()
        return self

    def value(self, page: int) -> int | None:
        """기억해 둔 페이지의 세로 스크롤 값(기록 전이면 None)"""
        return self._values.get(page)

    def restore_current(self) -> None:
        """지금 페이지의 기억 값을 적용"""
        if self._tab_widget is not None:
            self.restore(self._tab_widget.currentIndex())

    def restore(self, page: int) -> None:
        """페이지의 기억 값을 지금 범위로 잘라 적용

        - 아직 배치 전이라 스크롤 범위가 없으면 값을 버리지 않고 다음 표시 때 다시 적용
        """
        bar = self._bar(page)
        remembered = self._values.get(page)
        if bar is None or remembered is None:
            return
        if bar.maximum() <= bar.minimum():
            return
        bar.setValue(max(bar.minimum(), min(remembered, bar.maximum())))

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """창이 열리면 지금 페이지를 복원하고, 닫히면 지금 페이지 값을 기록"""
        if a1 is not None and a1.type() == QEvent.Type.Show:
            self.restore_current()
        elif a1 is not None and a1.type() == QEvent.Type.Hide:
            self._remember(self._current_page)
        return False

    def _on_page_changed(self, index: int) -> None:
        """떠나는 페이지의 값을 기록하고 들어오는 페이지의 값을 복원"""
        self._remember(self._current_page)
        self._current_page = index
        self.restore(index)

    def _remember(self, page: int) -> None:
        """페이지의 지금 세로 스크롤 값을 기억

        - 아직 배치 전이라 범위가 없으면 값이 항상 0이므로 기억해 둔 값을 0으로 덮지 않고 건너뜀
        """
        bar = self._bar(page)
        if bar is None or bar.maximum() <= bar.minimum():
            return
        self._values[page] = bar.value()

    def _bar(self, page: int) -> QScrollBar | None:
        """페이지의 세로 스크롤 막대(스크롤 영역이 없으면 None)"""
        scroll = self._scrolls.get(page)
        if scroll is None:
            return None
        return scroll.verticalScrollBar()

    @staticmethod
    def _collect_scrolls(tab_widget: QTabWidget) -> dict[int, QScrollArea]:
        """탭 페이지마다 세로 스크롤을 담당하는 자식 스크롤 영역을 찾음"""
        scrolls: dict[int, QScrollArea] = {}
        for page in range(tab_widget.count()):
            widget = tab_widget.widget(page)
            if widget is None:
                continue
            scroll = widget.findChild(QScrollArea)
            if scroll is not None:
                scrolls[page] = scroll
        return scrolls

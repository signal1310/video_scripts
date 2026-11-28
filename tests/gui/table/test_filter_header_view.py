"""FilterHeaderView의 필터 버튼 배치, 클릭 판정, 활성 표시, 호버 렌더링 검증"""

import os
import unittest

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt6.QtGui import QColor, QImage, QMouseEvent, QStandardItemModel
from PyQt6.QtWidgets import QApplication, QHeaderView

from src.gui.styles.icons import get_active_palette
from src.gui.table.filter_header_view import (
    _ACTIVE_DOT_EDGE_MARGIN,
    _ACTIVE_DOT_SIZE,
    FilterHeaderView,
)
from tests._gui_helpers import GuiTestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = QApplication.instance() or QApplication([])

_HEIGHT = 34
_WIDE, _NARROW, _TOO_NARROW = 80, 40, 37


def _mouse(event_type: QMouseEvent.Type, pos: QPoint, *, button: Qt.MouseButton = Qt.MouseButton.LeftButton) -> QMouseEvent:
    point = QPointF(pos)
    held = Qt.MouseButton.NoButton if event_type == QMouseEvent.Type.MouseButtonRelease else button
    return QMouseEvent(event_type, point, point, button, held, Qt.KeyboardModifier.NoModifier)


def _hover(header: FilterHeaderView, pos: QPoint) -> None:
    """깔때기 버튼은 호버 중인 섹션에만 그려지므로 누르기 전에 마우스 이동을 흉내 냄"""
    header.mouseMoveEvent(_mouse(QMouseEvent.Type.MouseMove, pos, button=Qt.MouseButton.NoButton))


class TestFilterHeaderView(GuiTestCase):
    """열 폭과 헤더 높이에 따른 필터 버튼 영역과 상호작용을 검증"""

    def _header(self, widths: tuple[int, ...] = (_WIDE, _NARROW, _TOO_NARROW), height: int = _HEIGHT) -> FilterHeaderView:
        header = FilterHeaderView()
        model = QStandardItemModel(0, len(widths))
        model.setHorizontalHeaderLabels([f"열{i}" for i in range(len(widths))])
        header.setModel(model)
        header.setFixedHeight(height)
        header.setStretchLastSection(False)
        for col, width in enumerate(widths):
            header.resizeSection(col, width)
        header.resize(sum(widths) + 10, height)
        header.show()
        _APP.processEvents()
        self.addCleanup(header.close)
        return header

    def test_button_rect_size_and_position_by_section_width_and_height(self) -> None:
        """버튼 크기가 열 폭과 헤더 높이로 결정되고 우하단 여백에 맞춰 배치됨을 검증"""
        header = self._header()
        self.assertEqual(header.filter_button_rect(0), QRect(58, 11, 15, 15))
        narrow_x = header.sectionViewportPosition(1)
        self.assertEqual(header.filter_button_rect(1), QRect(narrow_x + 21, 14, 12, 12))
        self.assertFalse(header.filter_button_rect(2).isValid())

        short = self._header(height=20)
        self.assertEqual(short.filter_button_rect(0), QRect(61, 4, 12, 12))

    def test_button_rect_is_invalid_for_hidden_or_unknown_columns(self) -> None:
        """숨김 열과 범위 밖 열에는 버튼 영역이 없음을 검증"""
        header = self._header()
        header.setSectionHidden(0, True)
        for col in (0, -1, 99):
            with self.subTest(col=col):
                self.assertFalse(header.filter_button_rect(col).isValid())
                self.assertFalse(header.filter_button_global_rect(col).isValid())

    def test_boundary_widths_for_button_visibility_and_size(self) -> None:
        """버튼이 보이는 최소 폭(38)과 소형 버튼 최대 폭(55), 대형 전환 폭(56)의 경계를 검증"""
        header = self._header(widths=(37, 38, 55, 56))
        sizes = [header.filter_button_rect(col).width() if header.filter_button_rect(col).isValid() else 0 for col in range(4)]
        self.assertEqual(sizes, [0, 12, 12, 15])

    def test_global_rect_and_popover_anchor_map_from_viewport(self) -> None:
        """전역 버튼 영역과 팝오버 기준점이 뷰포트 좌표에서 올바르게 변환됨을 검증"""
        header = self._header()
        local = header.filter_button_rect(0)
        global_rect = header.filter_button_global_rect(0)
        self.assertEqual(global_rect.topLeft(), header.mapToGlobal(local.topLeft()))
        self.assertEqual(global_rect.size(), local.size())

        second_x = header.sectionViewportPosition(1)
        self.assertEqual(header.section_anchor_global(1), header.mapToGlobal(QPoint(second_x, _HEIGHT)))
        header.setSectionHidden(1, True)
        self.assertEqual(header.section_anchor_global(1), header.mapToGlobal(QPoint(0, _HEIGHT)))

    def test_click_on_button_emits_only_for_left_press_and_release_on_same_button(self) -> None:
        """좌클릭을 같은 버튼에서 떼야 시그널이 방출되고, 다른 곳에서 떼거나 우클릭이면 방출하지 않음을 검증"""
        header = self._header()
        clicked: list[int] = []
        header.filter_clicked.connect(lambda col, _pt: clicked.append(col))
        on_button = header.filter_button_rect(0).center()
        elsewhere = QPoint(30, 10)
        press, release = QMouseEvent.Type.MouseButtonPress, QMouseEvent.Type.MouseButtonRelease

        _hover(header, on_button)
        header.mousePressEvent(_mouse(press, on_button))
        header.mouseReleaseEvent(_mouse(release, on_button))
        self.assertEqual(clicked, [0])

        header.mousePressEvent(_mouse(press, on_button))
        header.mouseReleaseEvent(_mouse(release, elsewhere))
        header.mousePressEvent(_mouse(press, on_button, button=Qt.MouseButton.RightButton))
        header.mouseReleaseEvent(_mouse(release, on_button, button=Qt.MouseButton.RightButton))
        self.assertEqual(clicked, [0])

        narrow_center = header.filter_button_rect(1).center()
        _hover(header, narrow_center)
        header.mousePressEvent(_mouse(press, narrow_center))
        header.mouseReleaseEvent(_mouse(release, narrow_center))
        self.assertEqual(clicked, [0, 1])

    def test_press_on_unhovered_funnel_area_does_not_emit_filter_click(self) -> None:
        """버튼이 그려지지 않은 섹션의 깔때기 자리를 눌러도 필터 신호 없이 정렬로 넘어감을 검증"""
        header = self._header()
        clicked: list[int] = []
        resized: list[bool] = []
        header.filter_clicked.connect(lambda col, _pt: clicked.append(col))
        header.layout_edit_started.connect(lambda: resized.append(True))
        on_button = header.filter_button_rect(0).center()
        press, release = QMouseEvent.Type.MouseButtonPress, QMouseEvent.Type.MouseButtonRelease

        self.assertEqual(header._filter_button_column_at(on_button), 0)
        self.assertEqual(header._hit_filter_button(on_button), -1)
        header.mousePressEvent(_mouse(press, on_button))
        header.mouseReleaseEvent(_mouse(release, on_button))
        self.assertEqual(clicked, [])
        # - 누름을 가로채지 않았으므로 헤더 기본 정렬 처리가 시작됨
        self.assertEqual(resized, [True])

    def test_hovered_funnel_click_consumes_the_paired_release(self) -> None:
        """호버로 버튼이 그려진 자리에서 누르면 필터 신호를 내고 짝이 맞는 떼기를 헤더 정렬에서 소비함을 검증"""
        header = self._header()
        clicked: list[int] = []
        finished: list[bool] = []
        header.filter_clicked.connect(lambda col, _pt: clicked.append(col))
        header.layout_edit_finished.connect(lambda: finished.append(True))
        on_button = header.filter_button_rect(0).center()
        press, release = QMouseEvent.Type.MouseButtonPress, QMouseEvent.Type.MouseButtonRelease

        _hover(header, on_button)
        self.assertEqual(header._hit_filter_button(on_button), 0)
        header.mousePressEvent(_mouse(press, on_button))
        header.mouseReleaseEvent(_mouse(release, on_button))
        self.assertEqual(clicked, [0])
        self.assertEqual(finished, [])

        # - 누른 뒤 마우스가 다른 열로 옮겨졌다면 떼기에서도 방출하지 않음
        _hover(header, on_button)
        header.mousePressEvent(_mouse(press, on_button))
        header.leaveEvent(QEvent(QEvent.Type.Leave))
        header.mouseReleaseEvent(_mouse(release, on_button))
        self.assertEqual(clicked, [0])

    def test_active_columns_are_copied_and_deduplicated(self) -> None:
        """활성 열 집합은 사본으로 반환되고 같은 집합 재설정은 변경으로 취급하지 않음을 검증"""
        header = self._header()
        header.set_active_filter_columns({1, 2})
        snapshot = header.active_filter_columns()
        snapshot.add(0)
        self.assertEqual(header.active_filter_columns(), {1, 2})
        header.set_active_filter_columns({2, 1})
        self.assertEqual(header.active_filter_columns(), {1, 2})

    def _titled_header(self, title: str, width: int) -> FilterHeaderView:
        header = self._header(widths=(width,))
        header_model = header.model()
        assert isinstance(header_model, QStandardItemModel)
        header_model.setHorizontalHeaderLabels([title])
        return header

    def test_section_height_grows_when_title_wraps(self) -> None:
        """긴 제목은 좁은 열에서 여러 줄로 감싸 높이가 커지고, 넓은 열에서는 줄어듦을 검증"""
        title = "아주 긴 헤더 제목 문구 테스트"
        narrow = self._titled_header(title, 60).sectionSizeFromContents(0).height()
        wide = self._titled_header(title, 600).sectionSizeFromContents(0).height()
        self.assertGreater(narrow, wide)

    def test_empty_title_keeps_base_section_size(self) -> None:
        """제목이 없으면 기본 섹션 크기를 그대로 사용함을 검증"""
        header = self._titled_header("", 60)
        self.assertEqual(header.sectionSizeFromContents(0), QHeaderView.sectionSizeFromContents(header, 0))

    def test_sort_indicator_reserves_width_and_never_shrinks_height(self) -> None:
        """정렬 표시가 있는 열은 화살표 폭만큼 줄바꿈이 앞당겨져 높이가 같거나 커지며, 어떤 폭에서는 실제로 커짐을 검증"""
        header = self._titled_header("가나다라 마바사아", 60)
        grew = False
        for width in range(40, 300, 2):
            header.resizeSection(0, width)
            header.setSortIndicatorShown(False)
            plain = header.sectionSizeFromContents(0).height()
            header.setSortIndicatorShown(True)
            header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
            marked = header.sectionSizeFromContents(0).height()
            self.assertGreaterEqual(marked, plain, width)
            grew = grew or marked > plain
        self.assertTrue(grew)

    def _render(self, header: FilterHeaderView) -> QImage:
        _APP.processEvents()
        return header.grab().toImage()

    def test_active_column_draws_accent_bar_at_bottom(self) -> None:
        """활성 필터 열만 하단에 강조선을 그림을 검증"""
        header = self._header()
        accent = QColor(get_active_palette().accent_blue).name()
        probe = QPoint(5, _HEIGHT - 1)

        self.assertNotEqual(self._render(header).pixelColor(probe).name(), accent)
        header.set_active_filter_columns({0})
        self.assertEqual(self._render(header).pixelColor(probe).name(), accent)
        other = QPoint(header.sectionViewportPosition(1) + 5, _HEIGHT - 1)
        self.assertNotEqual(self._render(header).pixelColor(other).name(), accent)

    def test_double_click_wraps_the_layout_edit_signals(self) -> None:
        """더블클릭 한 번이 열 너비 편집 시작과 종료 신호를 짝으로 내보내는지 검증"""
        header = self._header()
        events: list[str] = []
        header.layout_edit_started.connect(lambda: events.append("started"))
        header.layout_edit_finished.connect(lambda: events.append("finished"))

        center = QPoint(header.sectionSize(0) // 2, _HEIGHT // 2)
        header.mouseDoubleClickEvent(_mouse(QMouseEvent.Type.MouseButtonDblClick, center))
        self.assertEqual(events, ["started", "finished"])

    def test_hover_draws_filter_button_and_leave_removes_it(self) -> None:
        """섹션 위로 마우스를 올리면 필터 버튼이 그려지고 헤더를 벗어나면 사라짐을 검증"""
        header = self._header()
        center = header.filter_button_rect(0).center()
        idle = self._render(header).pixelColor(center)

        header.mouseMoveEvent(_mouse(QMouseEvent.Type.MouseMove, center, button=Qt.MouseButton.NoButton))
        self.assertNotEqual(self._render(header).pixelColor(center), idle)

        header.leaveEvent(QEvent(QEvent.Type.Leave))
        self.assertEqual(self._render(header).pixelColor(center), idle)

    def _dot_rect(self, header: FilterHeaderView, col: int) -> QRect:
        """패스가 그리는 우상단 활성 점 영역을 같은 계산으로 구함"""
        rect = header._section_rect(col)
        size = _ACTIVE_DOT_SIZE
        return QRect(
            rect.right() - _ACTIVE_DOT_EDGE_MARGIN - size + 1,
            rect.top() + _ACTIVE_DOT_EDGE_MARGIN,
            size,
            size,
        )

    def test_active_filter_draws_top_right_dot_when_not_hovered(self) -> None:
        """비호버 활성 필터 열은 우상단 6px 점으로만 표시하고 헤더 글자를 덮지 않는지 검증"""
        header = self._header()
        accent = QColor(get_active_palette().accent_blue).name()
        dot_center = self._dot_rect(header, 0).center()

        self.assertNotEqual(self._render(header).pixelColor(dot_center).name(), accent)
        header.set_active_filter_columns({0})
        self.assertEqual(self._render(header).pixelColor(dot_center).name(), accent)

        # - 점이 그려져도 헤더 글자 영역은 그대로 남아 있어야 함
        rect = header._section_rect(0)
        self.assertTrue(rect.contains(dot_center))
        self.assertGreater(dot_center.x(), rect.center().x())

        # - 다른 열에는 점이 없음
        other_dot = self._dot_rect(header, 1).center()
        self.assertNotEqual(self._render(header).pixelColor(other_dot).name(), accent)

    def test_hovered_active_column_shows_the_clickable_funnel(self) -> None:
        """활성 필터 열도 호버하면 깔때기 버튼을 그려 `_hit_filter_button`과 클릭이 그대로 동작하는지 검증"""
        header = self._header()
        accent = QColor(get_active_palette().accent_blue).name()
        header.set_active_filter_columns({0})
        dot_center = self._dot_rect(header, 0).center()
        self.assertEqual(self._render(header).pixelColor(dot_center).name(), accent)

        button_center = header.filter_button_rect(0).center()
        header.mouseMoveEvent(
            _mouse(QMouseEvent.Type.MouseMove, button_center, button=Qt.MouseButton.NoButton)
        )
        self.assertEqual(header._hit_filter_button(button_center), 0)
        # - 호버 중에는 점 대신 깔때기 버튼이 그려짐
        self.assertNotEqual(self._render(header).pixelColor(dot_center).name(), accent)

        clicked: list[int] = []
        header.filter_clicked.connect(lambda col, _pt: clicked.append(col))
        header.mousePressEvent(_mouse(QMouseEvent.Type.MouseButtonPress, button_center))
        header.mouseReleaseEvent(_mouse(QMouseEvent.Type.MouseButtonRelease, button_center))
        self.assertEqual(clicked, [0])


if __name__ == "__main__":
    unittest.main()

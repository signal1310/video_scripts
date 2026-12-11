"""행 강조가 있는 셀의 호버 배경이 강조를 유지하는지 픽셀 렌더링으로 검증"""

import os
import unittest
from collections.abc import Callable, Iterator
from typing import Any

from PyQt6.QtCore import QModelIndex, QRect, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QStandardItem, QStandardItemModel
from PyQt6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem, QTableView

from src.gui.styles.qss_table import build_table_qss
from src.gui.table.cell_background import (
    HOVER_TINT_TEXT_SHARE,
    cell_background,
    hover_tint_color,
)
from src.gui.table.delegates import NameAccentDelegate, PlainTextDelegate
from src.gui.table.reanalysis_blur_delegate import (
    _paint_cell_background,
    install_table_delegates,
)
from src.gui.table.table_columns import COL_DEFS
from src.gui.table.table_grouping import GroupHeaderDelegate
from src.gui.table.table_search_highlight import (
    SEARCH_QUERY_ATTRIBUTE,
    SearchHighlightDelegate,
)
from src.gui.theme import ThemeManager

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = QApplication.instance() or QApplication([])

_UNPAINTED = "#ff00ff"
_MOUSE_OVER = QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_MouseOver
_KEEP: list[QStandardItemModel] = []


def _index(text: str, background: QColor | None) -> QModelIndex:
    """배경 역할을 지정한 한 칸짜리 항목 모델의 인덱스를 돌려줌(테스트가 끝날 때까지 보관)"""
    model = QStandardItemModel(1, 1)
    item = QStandardItem(text)
    if background is not None:
        item.setData(background, int(Qt.ItemDataRole.BackgroundRole))
    model.setItem(0, 0, item)
    _KEEP.append(model)
    return model.index(0, 0)


def _option(
    state: QStyle.StateFlag, widget: QTableView | None = None
) -> QStyleOptionViewItem:
    """셀 크기와 상태를 담은 그리기 옵션"""
    option = QStyleOptionViewItem()
    option.rect = QRect(0, 0, 160, 30)
    option.font = QFont()
    option.state = state
    if widget is not None:
        option.widget = widget
    return option


def _paint(
    delegate: Any, index: QModelIndex, state: QStyle.StateFlag, widget: QTableView | None = None
) -> QColor:
    """델리게이트로 셀을 그린 뒤 배경만 보이는 왼쪽 위 점을 읽음"""
    image = QImage(160, 30, QImage.Format.Format_ARGB32)
    image.fill(QColor(_UNPAINTED))
    painter = QPainter(image)
    delegate.paint(painter, _option(state, widget), index)
    painter.end()
    return image.pixelColor(2, 2)


class HoverTintColorTests(unittest.TestCase):
    """행 강조색과 호버색 계산이 두 테마에서 강조와 호버를 구분하는지 검증"""

    def test_mix_stays_between_tint_and_hover(self) -> None:
        """호버색이 강조색도 기본 호버색도 아니고 글자색 쪽으로 조금 이동함을 검증"""
        for mode in (ThemeManager.MODE_DARK, ThemeManager.MODE_LIGHT):
            manager = ThemeManager()
            self.addCleanup(manager.set_mode, manager.mode)
            manager.set_mode(mode)
            palette = manager.current_palette
            tint = QColor(palette.row_running_bg)
            hover = hover_tint_color(tint, palette)
            text = QColor(palette.text_primary)
            self.assertNotEqual(hover.name(), tint.name())
            self.assertNotEqual(hover.name(), QColor(palette.bg_hover).name())
            before = abs(tint.red() - text.red()) + abs(tint.green() - text.green())
            after = abs(hover.red() - text.red()) + abs(hover.green() - text.green())
            self.assertLess(after, before)
            self.assertGreater(HOVER_TINT_TEXT_SHARE, 0.0)

    def test_cell_background_reads_only_color_role(self) -> None:
        """배경 역할에 색이 있으면 그 색을, 없으면 None을 돌려줌을 검증"""
        tint = QColor("#123829")
        self.assertEqual(cell_background(_index("값", tint)), tint)
        self.assertIsNone(cell_background(_index("값", None)))



class HoverKeepsTintTests(unittest.TestCase):
    """행 강조가 있는 셀을 호버해도 강조가 남는지 그리기 경로별로 검증"""

    def setUp(self) -> None:
        manager = ThemeManager()
        self.addCleanup(manager.set_mode, manager.mode)
        self._manager = manager

    def _palettes(self) -> Iterator[tuple[str, Any]]:
        """다크, 라이트 팔레트를 차례로 적용하며 이름과 팔레트를 돌려줌"""
        for mode in (ThemeManager.MODE_DARK, ThemeManager.MODE_LIGHT):
            self._manager.set_mode(mode)
            yield mode, self._manager.current_palette

    def _view(self, palette: Any, query: str = "") -> QTableView:
        """표 스타일시트를 입혀 스타일이 셀 배경을 그리게 하는 뷰"""
        view = QTableView()
        self.addCleanup(view.deleteLater)
        view.setStyleSheet(build_table_qss(palette))
        setattr(view, SEARCH_QUERY_ATTRIBUTE, query)
        return view

    def _assert_tinted_hover(
        self, sample: QColor, palette: Any, tint: QColor, label: str
    ) -> None:
        """호버 배경이 강조 호버색이고 기본 호버색, 강조색과 다름을 검증"""
        expected = hover_tint_color(tint, palette).name()
        self.assertEqual(sample.name(), expected, label)
        self.assertNotEqual(sample.name(), QColor(palette.bg_hover).name(), label)
        self.assertNotEqual(sample.name(), tint.name(), label)

    def test_state_background_keeps_tint_on_hover(self) -> None:
        """델리게이트가 직접 칠하는 셀도 호버하면 강조가 남음을 검증"""
        delegate = PlainTextDelegate()
        for mode, palette in self._palettes():
            tint = QColor(palette.row_running_bg)
            sample = _paint(delegate, _index("값", tint), _MOUSE_OVER)
            self._assert_tinted_hover(sample, palette, tint, mode)

    def test_blur_cell_background_keeps_tint_on_hover(self) -> None:
        """블러 셀 배경 함수도 호버하면 강조가 남음을 검증"""
        for mode, palette in self._palettes():
            tint = QColor(palette.row_paused_bg)
            image = QImage(160, 30, QImage.Format.Format_ARGB32)
            image.fill(QColor(_UNPAINTED))
            painter = QPainter(image)
            _paint_cell_background(
                painter, _option(_MOUSE_OVER), _index("값", tint), palette
            )
            painter.end()
            self._assert_tinted_hover(image.pixelColor(2, 2), palette, tint, mode)

    def test_style_painted_cells_keep_tint_on_hover(self) -> None:
        """스타일시트로 배경을 그리는 열들도 호버하면 강조가 남음을 검증"""
        factories: list[tuple[str, Callable[[QTableView], Any], str]] = [
            ("검색 강조", lambda view: SearchHighlightDelegate(view), "값"),
            ("파일명", lambda view: NameAccentDelegate(view), ""),
            ("그룹 머리글", lambda view: GroupHeaderDelegate(view), ""),
        ]
        for mode, palette in self._palettes():
            tint = QColor(palette.row_running_bg)
            for label, factory, query in factories:
                view = self._view(palette, query)
                sample = _paint(factory(view), _index("값", tint), _MOUSE_OVER, view)
                self._assert_tinted_hover(sample, palette, tint, f"{mode}/{label}")

    def test_every_table_column_keeps_tint_on_hover(self) -> None:
        """표의 모든 열이 연결된 델리게이트로 그려도 호버에서 강조가 남음을 검증"""
        for mode, palette in self._palettes():
            tint = QColor(palette.row_running_bg)
            view = self._view(palette)
            view.setItemDelegate(SearchHighlightDelegate(view))
            model = QStandardItemModel(1, len(COL_DEFS), view)
            for col in range(len(COL_DEFS)):
                item = QStandardItem("값")
                item.setData(tint, int(Qt.ItemDataRole.BackgroundRole))
                model.setItem(0, col, item)
            view.setModel(model)
            install_table_delegates(view)
            expected = hover_tint_color(tint, palette).name()
            failed = [
                col
                for col in range(len(COL_DEFS))
                if _paint(
                    view.itemDelegateForColumn(col) or view.itemDelegate(),
                    model.index(0, col),
                    _MOUSE_OVER,
                    view,
                ).name()
                != expected
            ]
            self.assertEqual(failed, [], mode)

    def test_untinted_hover_uses_plain_hover_color(self) -> None:
        """행 강조가 없는 셀은 지금처럼 기본 호버색을 씀을 검증"""
        for mode, palette in self._palettes():
            view = self._view(palette)
            for delegate in (PlainTextDelegate(), SearchHighlightDelegate(view)):
                sample = _paint(delegate, _index("값", None), _MOUSE_OVER, view)
                self.assertEqual(
                    sample.name(), QColor(palette.bg_hover).name(), mode
                )

    def test_selected_tinted_cell_uses_selected_color(self) -> None:
        """선택된 셀은 호버 여부와 관계없이 선택색을 씀을 검증"""
        delegate = PlainTextDelegate()
        for mode, palette in self._palettes():
            tint = QColor(palette.row_running_bg)
            sample = _paint(
                delegate,
                _index("값", tint),
                QStyle.StateFlag.State_Enabled
                | QStyle.StateFlag.State_Selected
                | QStyle.StateFlag.State_MouseOver,
            )
            self.assertEqual(
                sample.name(), QColor(palette.bg_selected).name(), mode
            )

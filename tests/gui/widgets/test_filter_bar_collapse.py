"""필터 바 접힘 객체가 자체 상태로 폭에 맞춰 접힘 단계, 문구, 배지, 최소 폭을 관리하는지 검증"""

from __future__ import annotations

import os
from dataclasses import dataclass

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLayout, QLineEdit, QPushButton, QWidget

from src.gui.styles.icons import get_active_palette
from src.gui.styles.palettes import DARK_PALETTE
from src.gui.widgets.filter_bar_chips import (
    REVIEW_CHIP_LABEL,
    REVIEW_CHIP_TOOLTIP,
    VARY_CHIP_LABEL,
    VARY_CHIP_TOOLTIP,
    FilterBarCountBadge,
)
from src.gui.widgets.filter_bar_collapse import (
    COLLAPSE_LEVEL_CHIPS,
    COLLAPSE_LEVEL_DROPDOWNS,
    COLLAPSE_LEVEL_FULL,
    SEARCH_COMPACT_MIN_WIDTH_PX,
    SEARCH_MIN_WIDTH_PX,
    FilterBarCollapse,
)
from src.gui.widgets.row_group_menu import RowGroupButton
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


@dataclass
class _CollapseFixture:
    """직접 만든 접힘 객체와 그 측정 위젯, 대상 수"""

    collapse: FilterBarCollapse
    host: QWidget
    search: QLineEdit
    review: QPushButton
    vary: QPushButton
    column: QPushButton
    row_group: RowGroupButton
    compact: QPushButton
    review_badge: FilterBarCountBadge
    vary_badge: FilterBarCountBadge
    counts: dict[str, int]


class FilterBarCollapseDirectTests(GuiTestCase):
    """필터 바 없이 접힘 객체만 만들어 최소 폭, 단계 적용, 툴팁과 아이콘 갱신을 검증"""

    def _build(self, *, width: int = 1400) -> _CollapseFixture:
        """접힘 객체가 측정하는 위젯 묶음과 접힘 객체를 직접 만듦"""
        host = QWidget()
        self.addCleanup(host.close)
        layout = QHBoxLayout(host)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(8)
        search = QLineEdit(host)
        search.setMinimumWidth(SEARCH_MIN_WIDTH_PX)
        reset = QPushButton("", host)
        review = QPushButton("", host)
        review.setCheckable(True)
        review.setToolTip(REVIEW_CHIP_TOOLTIP)
        vary = QPushButton("", host)
        vary.setCheckable(True)
        vary.setToolTip(VARY_CHIP_TOOLTIP)
        divider = QWidget(host)
        column = QPushButton("열: 기본", host)
        column.setToolTip("열 프리셋 설명")
        row_group = RowGroupButton(host, palette=get_active_palette())
        row_group.setToolTip("행 묶기 설명")
        auto_fit = QPushButton("", host)
        compact = QPushButton("", host)
        widgets: list[QWidget] = [
            search,
            reset,
            review,
            vary,
            divider,
            column,
            row_group,
            auto_fit,
            compact,
        ]
        for widget in widgets:
            layout.addWidget(widget, stretch=1 if widget is search else 0)
        review_badge = FilterBarCountBadge(review)
        vary_badge = FilterBarCountBadge(vary)
        counts = {"review": 3, "vary": 1}
        collapse = FilterBarCollapse(
            host=host,
            row_layout=layout,
            search_edit=search,
            row_widgets=widgets,
            review_button=review,
            vary_button=vary,
            column_preset_button=column,
            row_group_button=row_group,
            auto_fit_button=auto_fit,
            compact_button=compact,
            review_badge=review_badge,
            vary_badge=vary_badge,
            review_count=lambda: counts["review"],
            vary_count=lambda: counts["vary"],
            palette=DARK_PALETTE,
        )
        host.show()
        host.resize(width, 44)
        _APP.processEvents()
        return _CollapseFixture(
            collapse=collapse,
            host=host,
            search=search,
            review=review,
            vary=vary,
            column=column,
            row_group=row_group,
            compact=compact,
            review_badge=review_badge,
            vary_badge=vary_badge,
            counts=counts,
        )

    def test_ready_gate_and_minimal_width(self) -> None:
        """준비 전에는 최소 폭을 계산하지 않고, 준비 뒤 한 번 계산해 유지함"""
        fixture = self._build()
        collapse = fixture.collapse
        self.assertFalse(collapse.ready)
        collapse.ensure_minimal_width()
        self.assertEqual(collapse.minimal_width, 0)
        self.assertEqual(collapse.collapse_level, COLLAPSE_LEVEL_FULL)

        collapse.mark_ready()
        collapse.ensure_minimal_width()
        minimal = collapse.minimal_width
        self.assertTrue(collapse.ready)
        self.assertGreater(minimal, 0)
        self.assertLess(minimal, collapse.required_width())
        collapse.ensure_minimal_width()
        self.assertEqual(collapse.minimal_width, minimal)

    def test_row_order_and_labels_follow_collapse_level(self) -> None:
        """행 위젯 순서를 보존하고 단계가 깊어지면 대상 버튼 글자만 비움"""
        fixture = self._build()
        collapse = fixture.collapse
        collapse.set_button_label(fixture.column, "열: 화질")
        fixture.row_group.set_selection("folder", label="폴더", count=2)
        collapse.set_button_label(fixture.row_group, fixture.row_group.full_label)
        self.assertIs(collapse.row_widgets()[0], fixture.search)

        collapse.evaluate()
        self.assertEqual(collapse.collapse_level, COLLAPSE_LEVEL_FULL)
        self.assertEqual(fixture.column.text(), "열: 화질")
        self.assertEqual(fixture.row_group.text(), "그룹: 폴더")

        fixture.host.resize(300, 44)
        _APP.processEvents()
        collapse.evaluate()
        self.assertEqual(collapse.collapse_level, COLLAPSE_LEVEL_DROPDOWNS)
        self.assertEqual(fixture.review.text(), "")
        self.assertEqual(fixture.vary.text(), "")
        self.assertEqual(fixture.column.text(), "")
        self.assertEqual(fixture.row_group.text(), "")
        self.assertEqual(fixture.search.minimumWidth(), SEARCH_COMPACT_MIN_WIDTH_PX)

        fixture.host.resize(1400, 44)
        _APP.processEvents()
        collapse.evaluate()
        self.assertEqual(collapse.collapse_level, COLLAPSE_LEVEL_FULL)
        self.assertEqual(fixture.column.text(), "열: 화질")
        self.assertEqual(fixture.row_group.text(), "그룹: 폴더")
        self.assertEqual(fixture.search.minimumWidth(), SEARCH_MIN_WIDTH_PX)

    def test_chip_labels_keep_accessible_name_and_badges_follow_collapse(self) -> None:
        """칩 전체 문구는 개수를 담고 접근성 이름은 유지하며, 배지는 접힌 동안 개수가 있을 때만 보임"""
        fixture = self._build()
        collapse = fixture.collapse
        collapse.set_button_label(fixture.review, f"{REVIEW_CHIP_LABEL} 3")
        collapse.set_button_label(fixture.vary, f"{VARY_CHIP_LABEL} 1")
        self.assertEqual(fixture.review.accessibleName(), REVIEW_CHIP_LABEL)
        self.assertEqual(fixture.review.text(), f"{REVIEW_CHIP_LABEL} 3")

        collapse.evaluate()
        self.assertFalse(fixture.review_badge.isVisible())
        self.assertEqual(fixture.review.minimumWidth(), 0)

        fixture.host.resize(300, 44)
        _APP.processEvents()
        collapse.evaluate()
        self.assertTrue(fixture.review_badge.isVisible())
        self.assertEqual(fixture.review_badge.count, 3)
        self.assertGreater(fixture.review.minimumWidth(), 0)

        fixture.host.resize(1400, 44)
        _APP.processEvents()
        collapse.evaluate()
        self.assertFalse(fixture.review_badge.isVisible())
        self.assertEqual(fixture.review.text(), f"{REVIEW_CHIP_LABEL} 3")
        self.assertEqual(fixture.review.accessibleName(), REVIEW_CHIP_LABEL)

    def test_tooltips_append_current_value_only_while_collapsed(self) -> None:
        """접힌 버튼 툴팁에는 기본 설명 아래 현재 값이 붙고 펼치면 기본 설명만 남음"""
        fixture = self._build()
        collapse = fixture.collapse
        collapse.set_button_label(fixture.column, "열: 기본")
        collapse.set_button_label(fixture.vary, f"{VARY_CHIP_LABEL} 1")

        collapse.evaluate()
        self.assertEqual(fixture.column.toolTip(), "열 프리셋 설명")
        self.assertEqual(fixture.row_group.toolTip(), "행 묶기 설명")
        self.assertEqual(fixture.review.toolTip(), REVIEW_CHIP_TOOLTIP)
        self.assertEqual(fixture.vary.toolTip(), VARY_CHIP_TOOLTIP)

        fixture.host.resize(300, 44)
        _APP.processEvents()
        collapse.evaluate()
        self.assertIn("현재 값: 열: 기본", fixture.column.toolTip())
        self.assertIn("현재 값: 그룹: 없음", fixture.row_group.toolTip())
        self.assertIn(f"현재 값: {REVIEW_CHIP_LABEL} 3", fixture.review.toolTip())
        self.assertIn(f"현재 값: {VARY_CHIP_LABEL} 1", fixture.vary.toolTip())

        fixture.host.resize(1400, 44)
        _APP.processEvents()
        collapse.evaluate()
        self.assertEqual(fixture.column.toolTip(), "열 프리셋 설명")

    def test_hidden_host_stays_at_full_level(self) -> None:
        """화면에 보이기 전에는 폭이 실제 창 폭이 아니므로 전체 문구 단계로 둠"""
        fixture = self._build(width=300)
        fixture.host.hide()
        fixture.collapse.evaluate()
        self.assertEqual(fixture.collapse.collapse_level, COLLAPSE_LEVEL_FULL)
        self.assertEqual(fixture.column.text(), "열: 기본")

    def test_icon_spec_update_and_theme_refresh(self) -> None:
        """좁게 보기 아이콘 사양을 바꾸고 테마를 바꿔도 아이콘을 잃지 않음"""
        fixture = self._build()
        fixture.collapse.update_icon_spec(fixture.compact, "maximize-2", 0)
        self.assertFalse(fixture.compact.icon().isNull())
        fixture.collapse.apply_theme(get_active_palette())
        self.assertFalse(fixture.compact.icon().isNull())

    def test_counts_update_badges_and_tooltips(self) -> None:
        """대상 수가 바뀌면 칩 배지와 접힌 툴팁의 현재 값이 함께 바뀜"""
        fixture = self._build(width=300)
        fixture.collapse.evaluate()
        self.assertTrue(fixture.review_badge.isVisible())
        fixture.counts["review"] = 0
        fixture.collapse.evaluate()
        self.assertFalse(fixture.review_badge.isVisible())
        self.assertIn(f"현재 값: {REVIEW_CHIP_LABEL} 0", fixture.review.toolTip())
        self.assertGreaterEqual(fixture.collapse.collapse_level, COLLAPSE_LEVEL_CHIPS)

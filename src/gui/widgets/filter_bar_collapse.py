"""필터 바의 폭에 따른 단계별 접힘과 최소 폭 계산 모듈

- 필터 바는 Qt 이벤트 훅에서 이 객체에 접힘 재판단만 맡기고, 접힘 단계와 버튼 문구, 아이콘 여백은 이 객체가 소유함
- 접힌 버튼의 툴팁과 칩 배지 폭은 접힘 단계에 맞춰 함께 갱신함
"""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QWidget

from src.gui.styles.icons import set_button_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.widgets.filter_bar_chips import (
    REVIEW_CHIP_LABEL,
    REVIEW_CHIP_TOOLTIP,
    VARY_CHIP_LABEL,
    VARY_CHIP_TOOLTIP,
    FilterBarCountBadge,
    place_badge,
)
from src.gui.widgets.row_group_menu import RowGroupButton

__all__ = [
    "COLLAPSE_LEVEL_CHIPS",
    "COLLAPSE_LEVEL_DROPDOWNS",
    "COLLAPSE_LEVEL_FULL",
    "COLLAPSE_SAFETY_MARGIN_PX",
    "CURRENT_VALUE_TOOLTIP_TEMPLATE",
    "SEARCH_COMPACT_MIN_WIDTH_PX",
    "SEARCH_MIN_WIDTH_PX",
    "FilterBarCollapse",
]

# - 좁은 창 단계별 접힘: 1단계 필터 초기화/칩, 2단계 열/그룹 드롭다운. 좁게 보기와 예외 규칙은 늘 아이콘만 씀
COLLAPSE_LEVEL_FULL: int = 0
COLLAPSE_LEVEL_CHIPS: int = 1
COLLAPSE_LEVEL_DROPDOWNS: int = 2
# - 1단계에서 검색창은 기본 최소 폭을 지키고, 2단계에서 모두 접힌 뒤에야 더 줄어듦
SEARCH_MIN_WIDTH_PX: int = 220
SEARCH_COMPACT_MIN_WIDTH_PX: int = 140
# - 글자 폭 합계가 가용 폭과 같아지는 경계에서 잘리지 않도록 남기는 여유
COLLAPSE_SAFETY_MARGIN_PX: int = 6
CURRENT_VALUE_TOOLTIP_TEMPLATE: str = "{base}\n현재 값: {value}"
COLLAPSE_ICON_SIZE_PX: int = 14


class FilterBarCollapse:
    """필터 바의 접힘 단계와 최소 폭을 소유하며 위젯 문구, 아이콘, 배지를 단계에 맞춤"""

    def __init__(
        self,
        *,
        host: QWidget,
        row_layout: QHBoxLayout,
        search_edit: QLineEdit,
        row_widgets: list[QWidget],
        review_button: QPushButton,
        vary_button: QPushButton,
        column_preset_button: QPushButton,
        row_group_button: RowGroupButton,
        auto_fit_button: QPushButton,
        compact_button: QPushButton,
        review_badge: FilterBarCountBadge,
        vary_badge: FilterBarCountBadge,
        review_count: Callable[[], int],
        vary_count: Callable[[], int],
        palette: ThemePalette,
    ) -> None:
        self._host = host
        self._row_layout = row_layout
        self._search_edit = search_edit
        self._row_widget_order = list(row_widgets)
        self._review_button = review_button
        self._vary_button = vary_button
        self._column_preset_button = column_preset_button
        self._row_group_button = row_group_button
        self._review_badge = review_badge
        self._vary_badge = vary_badge
        self._review_count = review_count
        self._vary_count = vary_count
        self._palette = palette
        # - 접힘 단계(0..2)와 재진입 방지. 화면에 보이기 전에는 폭이 실제 창 폭이 아님
        self._collapse_level: int = COLLAPSE_LEVEL_FULL
        self._evaluating_collapse: bool = False
        self._minimal_width: int = 0
        self._measuring_minimum: bool = False
        self._collapse_ready: bool = False
        # - 버튼별 전체 문구와 접힌 칩 배지 폭 기준을 기억했다가 접힘 단계에 맞춰 씀
        self._accessible_names: dict[QPushButton, str] = {
            review_button: REVIEW_CHIP_LABEL,
            vary_button: VARY_CHIP_LABEL,
        }
        self._full_labels: dict[QPushButton, str] = {
            column_preset_button: column_preset_button.text(),
            row_group_button: row_group_button.full_label,
        }
        for button, text in self._full_labels.items():
            button.setAccessibleName(text)
        self._button_steps: dict[QPushButton, int] = {
            review_button: COLLAPSE_LEVEL_CHIPS,
            vary_button: COLLAPSE_LEVEL_CHIPS,
            column_preset_button: COLLAPSE_LEVEL_DROPDOWNS,
            row_group_button: COLLAPSE_LEVEL_DROPDOWNS,
        }
        self._icon_specs: dict[QPushButton, tuple[str, int]] = {
            column_preset_button: ("eye", 6),
            row_group_button: ("folder-tree", 6),
            auto_fit_button: ("fit-columns-width", 0),
            compact_button: ("minimize-2", 0),
            review_button: ("alert-triangle", 0),
            vary_button: ("margins-vary", 0),
        }
        self._icon_pads: dict[QPushButton, int] = {
            button: pad for button, (_name, pad) in self._icon_specs.items()
        }
        self._chip_base_widths: dict[QPushButton, int] = {}
        self._preset_base_tooltip: str = column_preset_button.toolTip()
        self._row_group_base_tooltip: str = row_group_button.toolTip()

    @property
    def collapse_level(self) -> int:
        """지금 적용된 접힘 단계(0이면 모든 글자 표시)"""
        return self._collapse_level

    @property
    def ready(self) -> bool:
        """접힘 판단에 필요한 초기 바인딩이 끝났는지"""
        return self._collapse_ready

    @property
    def minimal_width(self) -> int:
        """가장 깊이 접었을 때 필요한 폭. 아직 계산 전이면 0"""
        return self._minimal_width

    def mark_ready(self) -> None:
        """초기 바인딩을 마쳐 최소 크기 질의가 접힌 폭 기준으로 답하게 함"""
        self._collapse_ready = True

    def ensure_minimal_width(self) -> None:
        """최소 폭이 아직 없으면 지금 위젯 기준으로 계산"""
        if not self._collapse_ready:
            return
        if self._minimal_width <= 0 and not self._measuring_minimum:
            self._measuring_minimum = True
            try:
                self._update_minimal_width()
            finally:
                self._measuring_minimum = False

    def row_widgets(self) -> list[QWidget]:
        """한 줄에 놓인 위젯을 줄 순서대로 반환"""
        return list(self._row_widget_order)

    def set_button_label(self, button: QPushButton, text: str) -> None:
        """전체 문구를 기억하고, 지금 단계가 이 버튼을 접었다면 빈 글자로 그림"""
        self._full_labels[button] = text
        button.setAccessibleName(self._accessible_names.get(button, text))
        self._sync_button_label(button)

    def update_icon_spec(self, button: QPushButton, name: str, pad_right: int = 0) -> None:
        """버튼 아이콘 사양을 바꾸고 지금 팔레트로 그림"""
        self._icon_specs[button] = (name, pad_right)
        self._icon_pads[button] = pad_right
        set_button_icon(
            button,
            name,
            palette=self._palette,
            size=COLLAPSE_ICON_SIZE_PX,
            pad_right=pad_right,
        )

    def apply_theme(self, palette: ThemePalette) -> None:
        """버튼 아이콘을 새 팔레트로 다시 그리고 접힌 버튼은 여백 없이 유지"""
        self._palette = palette
        for button, (name, pad_right) in self._icon_specs.items():
            set_button_icon(
                button,
                name,
                palette=palette,
                size=COLLAPSE_ICON_SIZE_PX,
                pad_right=0 if self._is_collapsed(button) else pad_right,
            )

    def required_width(self) -> int:
        """지금 표시 중인 위젯을 글자 잘림 없이 한 줄에 놓는 데 필요한 폭

        - 검색창은 늘어나는 칸이라 최소 폭을 기준으로 함
        - 나머지는 전체 글자 폭과 최소 폭 중 큰 값으로 계산
        """
        widgets = [widget for widget in self._row_widget_order if not widget.isHidden()]
        if not widgets:
            return 0
        total = 0
        for widget in widgets:
            if widget is self._search_edit:
                total += self._search_edit.minimumWidth()
                continue
            total += max(widget.sizeHint().width(), widget.minimumWidth())
        margins = self._row_layout.contentsMargins()
        total += self._row_layout.spacing() * (len(widgets) - 1)
        total += margins.left() + margins.right()
        return total

    def evaluate(self) -> None:
        """폭에 맞는 가장 얕은 접힘 단계를 골라 적용

        - 화면에 보이기 전에는 폭이 실제 창 폭이 아니므로 모든 글자를 그대로 둠
        - 단계마다 필요한 폭을 다시 계산해, 그 단계로도 넘치면 다음 단계로 넘어감
        """
        if self._evaluating_collapse:
            return
        if not self._host.isVisible():
            self._apply_collapse_parts(COLLAPSE_LEVEL_FULL)
            return
        self._evaluating_collapse = True
        try:
            # - 창이 좁아질 수 있는 하한은 가장 깊이 접었을 때 필요한 폭이어야 함
            self._update_minimal_width()
            available = self._host.width() - COLLAPSE_SAFETY_MARGIN_PX
            level = COLLAPSE_LEVEL_DROPDOWNS
            for candidate in range(COLLAPSE_LEVEL_FULL, COLLAPSE_LEVEL_DROPDOWNS + 1):
                self._apply_collapse_parts(candidate)
                level = candidate
                if self.required_width() <= available:
                    break
            self._apply_collapse_parts(level)
        finally:
            self._evaluating_collapse = False

    def _collapse_step_for(self, button: QPushButton) -> int:
        """그 버튼이 아이콘만 남는 접힘 단계. 접힘 대상이 아니면 단계 밖 값"""
        return self._button_steps.get(button, COLLAPSE_LEVEL_DROPDOWNS + 1)

    def _sync_button_label(self, button: QPushButton) -> None:
        """접힘 단계에 맞춰 이 버튼의 글자를 전체 문구 또는 빈 값으로 맞춤"""
        full = self._full_labels.get(button, "")
        collapsed = self._collapse_level >= self._collapse_step_for(button)
        button.setText("" if collapsed else full)

    def _update_minimal_width(self) -> None:
        """가장 깊이 접었을 때 필요한 폭을 다시 계산하고 원래 표시 단계로 되돌림"""
        previous = self._collapse_level
        self._apply_collapse_parts(COLLAPSE_LEVEL_DROPDOWNS)
        minimal = self.required_width()
        self._apply_collapse_parts(previous)
        if minimal == self._minimal_width:
            return
        self._minimal_width = minimal
        self._host.updateGeometry()

    def _apply_collapse_parts(self, level: int) -> None:
        """단계에 맞춰 버튼 글자, 검색창 최소 폭, 개수 배지, 아이콘 여백을 맞춤"""
        self._collapse_level = level
        for button in self._full_labels:
            self._sync_button_label(button)
        self._search_edit.setMinimumWidth(
            SEARCH_COMPACT_MIN_WIDTH_PX if level >= COLLAPSE_LEVEL_DROPDOWNS else SEARCH_MIN_WIDTH_PX
        )
        chips_collapsed = level >= COLLAPSE_LEVEL_CHIPS
        self._update_badge(
            self._review_button,
            self._review_badge,
            self._review_count(),
            chips_collapsed,
        )
        self._update_badge(
            self._vary_button,
            self._vary_badge,
            self._vary_count(),
            chips_collapsed,
        )
        self._sync_icon_padding()
        self._row_group_button.refresh_badge()
        self._refresh_collapsed_tooltips()

    def _sync_icon_padding(self) -> None:
        """아이콘 여백이 필요한 버튼만 다시 그려 잦은 폭 변경에서 SVG 렌더링을 반복하지 않음"""
        for button, (name, pad_right) in self._icon_specs.items():
            target = 0 if self._is_collapsed(button) else pad_right
            if self._icon_pads.get(button) == target:
                continue
            self._icon_pads[button] = target
            set_button_icon(
                button,
                name,
                palette=self._palette,
                size=COLLAPSE_ICON_SIZE_PX,
                pad_right=target,
            )

    def _is_collapsed(self, button: QPushButton) -> bool:
        """이 버튼이 지금 단계에서 글자 없이 아이콘만 보이는지"""
        return self._collapse_level >= self._collapse_step_for(button)

    def _update_badge(
        self,
        button: QPushButton,
        badge: FilterBarCountBadge,
        count: int,
        collapsed: bool,
    ) -> None:
        """개수가 있고 칩이 접힌 동안에만 버튼 오른쪽 위 배지를 보임

        - 배지가 아이콘을 덮지 않도록 그만큼 버튼 최소 폭을 늘리고, 펼치면 되돌림
        """
        badge.set_count(count)
        show_badge = collapsed and count > 0 and not button.isHidden()
        badge.setVisible(show_badge)
        if show_badge and button not in self._chip_base_widths:
            # - 글자를 비운 상태의 폭은 아이콘과 좌우 여백만 담으므로 배지 폭을 더할 기준으로 씀
            self._chip_base_widths[button] = button.sizeHint().width()
        base = self._chip_base_widths.get(button, 0)
        button.setMinimumWidth(base + badge.width() if show_badge else 0)
        place_badge(button, badge)

    def _refresh_collapsed_tooltips(self) -> None:
        """접힌 버튼의 툴팁에 지금 값을 덧붙여 글자 없이도 현재 상태를 알 수 있게 함"""
        self._column_preset_button.setToolTip(
            self._tooltip_with_value(
                self._preset_base_tooltip,
                self._full_labels.get(self._column_preset_button, ""),
                COLLAPSE_LEVEL_DROPDOWNS,
            )
        )
        self._row_group_button.setToolTip(
            self._tooltip_with_value(
                self._row_group_base_tooltip,
                self._row_group_button.selection_text,
                COLLAPSE_LEVEL_DROPDOWNS,
            )
        )
        self._review_button.setToolTip(
            self._tooltip_with_value(
                REVIEW_CHIP_TOOLTIP,
                f"{REVIEW_CHIP_LABEL} {self._review_count()}",
                COLLAPSE_LEVEL_CHIPS,
            )
        )
        self._vary_button.setToolTip(
            self._tooltip_with_value(
                VARY_CHIP_TOOLTIP,
                f"{VARY_CHIP_LABEL} {self._vary_count()}",
                COLLAPSE_LEVEL_CHIPS,
            )
        )

    def _tooltip_with_value(self, base: str, value: str, step: int) -> str:
        """이 버튼이 접힌 단계면 기본 툴팁 아래에 현재 값을 덧붙임"""
        if self._collapse_level < step:
            return base
        return CURRENT_VALUE_TOOLTIP_TEMPLATE.format(base=base, value=value)

"""환경 설정 범주 페이지 조립과 통합 검색 색인 소유 모듈

- 범주 폼, 판별 기준, 인코딩, 단축키, 전체 결과 페이지를 기존 순서로 탭에 넣음
- 설정 행, 행의 페이지와 카드, 접힌 고급 구역, 페이지별 스크롤, 검색 항목을 한 곳에 보관
- 대화상자는 조립 결과의 위젯 참조만 받아 저장과 외부 동기화를 맡음
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from PyQt6.QtWidgets import (
    QComboBox,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.core.config import ClassifierConfig
from src.core.settings.app_state import AppState
from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.criteria_tuner_panel import CriteriaTunerPanel
from src.gui.settings.execution_sections import ExecutionTabPanel
from src.gui.settings.setting_controls import build_help_link_row, build_scroll_tab_shell
from src.gui.settings.setting_row import SettingRow
from src.gui.settings.settings_field_bindings import NON_CONFIG_SETTING_KEYS
from src.gui.settings.settings_group_card import SettingsGroupCard
from src.gui.settings.settings_nav import NAV_CATEGORIES, RESULTS_INDEX, RESULTS_LABEL
from src.gui.settings.settings_search import SearchEntry
from src.gui.settings.settings_search_view import SearchResultsView
from src.gui.settings.settings_sections import (
    GENERAL_PAGE_TITLE,
    RESOLUTION_PAGE_TITLE,
    SettingsPageForm,
    build_general_page,
    build_resolution_page,
)
from src.gui.settings.shortcuts_panel import ShortcutsPanel
from src.gui.settings.tuner_slider_row import TunerSliderRow

_INTERNAL_REFERENCE_TEXT: str = "내부 기준값 보기"
_INTERNAL_REFERENCE_TOOLTIP: str = "사용 가이드 판정 원리 탭의 내부 고정 기준값 안내로 이동합니다."
_INTERNAL_REFERENCE_ANCHOR: str = "internal-thresholds"

_WidgetT = TypeVar("_WidgetT", bound=QWidget)


def _ancestor_of_type(widget: QWidget, cls: type[QWidget]) -> QWidget | None:
    """위젯의 부모 사슬에서 지정한 클래스의 첫 조상을 찾음"""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, cls):
            return parent
        parent = parent.parentWidget()
    return None


@dataclass(frozen=True, slots=True)
class SettingsPageCallbacks:
    """페이지 조립에서 대화상자 동작으로 넘기는 콜백 묶음"""

    on_reset_defaults: Callable[[], None]
    on_browse_root_dir: Callable[[], None]
    on_open_diagnostics: Callable[[], None]
    on_create_report: Callable[[], None]
    on_help: Callable[[str], None]


class SettingsPages:
    """설정 범주 페이지와 검색 색인의 생성, 등록 소유자"""

    def __init__(
        self,
        owner: QWidget,
        *,
        tab_widget: QTabWidget,
        config: ClassifierConfig,
        app_state: AppState,
        busy: bool,
        callbacks: SettingsPageCallbacks,
    ) -> None:
        self.tab_widget = tab_widget
        self._config = config
        self._app_state = app_state
        self._callbacks = callbacks
        self.rows: dict[str, SettingRow | TunerSliderRow] = {}
        self.form_rows: dict[str, SettingRow | TunerSliderRow] = {}
        self.row_pages: dict[str, int] = {}
        self.row_cards: dict[str, SettingsGroupCard] = {}
        self.section_rows: dict[CollapsibleSection, list[str]] = {}
        self.advanced_sections: list[CollapsibleSection] = []
        self.page_scrolls: dict[int, QScrollArea] = {}
        self.entries: list[SearchEntry] = []
        self.page_forms: dict[int, SettingsPageForm] = {}
        self.results_view = SearchResultsView(owner)
        self._build_pages(busy)
        self._collect_search_entries()

    def row(self, key: str) -> SettingRow | TunerSliderRow | None:
        """키에 해당하는 설정 행"""
        return self.rows.get(key)

    def scroll_area(self, page: int) -> QScrollArea | None:
        """범주 페이지의 세로 스크롤 영역"""
        return self.page_scrolls.get(page)

    def connect_value_changes(self, handler: Callable[[], None]) -> None:
        """일반, 해상도 페이지 폼 행의 값 변경을 저장 경로에 연결"""
        for form in self.page_forms.values():
            for key, row in form.rows.items():
                if isinstance(row, SettingRow) and key not in NON_CONFIG_SETTING_KEYS:
                    row.value_changed.connect(handler)

    @staticmethod
    def _reset_tooltip() -> str:
        return (
            "모든 분석 설정, 필터, 예외 규칙, 인코딩 설정 및 화면 테마를 기본값으로 되돌립니다. "
            "(작업 폴더 경로는 유지됩니다.)"
        )

    def _new_config_page(
        self,
        title: str,
        reset_text: str,
        reset_tooltip: str,
        on_reset: Callable[[], None],
    ) -> tuple[QWidget, QVBoxLayout, QScrollArea, QPushButton]:
        page = QWidget(self.tab_widget)
        scroll, _body, body_layout, btn_reset = build_scroll_tab_shell(
            page,
            reset_button_text=reset_text,
            reset_tooltip=reset_tooltip,
            on_reset=on_reset,
        )
        self.tab_widget.addTab(page, title)
        return page, body_layout, scroll, btn_reset

    def _add_internal_reference(self, advanced: CollapsibleSection) -> None:
        advanced.add_widget(
            build_help_link_row(
                _INTERNAL_REFERENCE_TEXT,
                _INTERNAL_REFERENCE_TOOLTIP,
                lambda: self._callbacks.on_help(_INTERNAL_REFERENCE_ANCHOR),
            )
        )

    def _build_pages(self, busy: bool) -> None:
        _page, body, scroll, self.btn_reset_defaults = self._new_config_page(
            GENERAL_PAGE_TITLE,
            "전체 초기화",
            self._reset_tooltip(),
            self._callbacks.on_reset_defaults,
        )
        general_advanced = CollapsibleSection(
            title="고급 설정", subtitle="(표 서식, 진단)", is_expanded=False
        )
        general_form = build_general_page(
            body,
            general_advanced,
            self._callbacks.on_browse_root_dir,
            self._callbacks.on_open_diagnostics,
            self._callbacks.on_create_report,
        )
        body.addWidget(general_advanced)
        body.addStretch(1)
        self._add_internal_reference(general_advanced)
        self.page_forms[0] = general_form
        self.page_scrolls[0] = scroll
        self.combo_theme = self._extra_widget(general_form, "combo_theme", QComboBox)
        self.edit_root_dir = self._extra_widget(general_form, "edit_root_dir", QLineEdit)
        self.btn_browse_root = self._extra_widget(
            general_form, "btn_browse_root", QPushButton
        )

        _page2, body2, scroll2, btn_reset_resolution = self._new_config_page(
            RESOLUTION_PAGE_TITLE, "", "", lambda: None
        )
        btn_reset_resolution.hide()
        resolution_advanced = CollapsibleSection(
            title="고급 설정", subtitle="(화질 분석 기준, 여백 기준)", is_expanded=False
        )
        resolution_form = build_resolution_page(body2, resolution_advanced)
        body2.addWidget(resolution_advanced)
        body2.addStretch(1)
        self._add_internal_reference(resolution_advanced)
        self.page_forms[1] = resolution_form
        self.page_scrolls[1] = scroll2

        self.criteria_panel = CriteriaTunerPanel(
            thresholds=self._config.thresholds,
            savings=self._config.savings,
            parent=self.tab_widget,
            config=self._config,
            show_hints=bool(self._app_state.ui.show_setting_hints),
        )
        self.criteria_panel.set_busy(busy)
        self.tab_widget.addTab(self.criteria_panel, "판별 기준")
        self.page_scrolls[2] = self.criteria_panel.scroll_area
        if self.criteria_panel.section_advanced is not None:
            self._add_internal_reference(self.criteria_panel.section_advanced)

        self.execution_panel = ExecutionTabPanel(
            self._config.execution, self._config.encode, self.tab_widget
        )
        self.tab_widget.addTab(self.execution_panel, "인코딩")
        execution_scroll = self.execution_panel.findChild(QScrollArea)
        if execution_scroll is not None:
            self.page_scrolls[3] = execution_scroll
        if self.execution_panel.section_advanced is not None:
            self._add_internal_reference(self.execution_panel.section_advanced)

        self.shortcuts_panel = ShortcutsPanel(
            overrides=self._app_state.ui.shortcuts,
            show_hints=bool(self._app_state.ui.show_setting_hints),
            show_search=False,
            parent=self.tab_widget,
        )
        self.tab_widget.addTab(self.shortcuts_panel, "단축키")


        self._build_results_page()
        self._register_form_rows(0, general_form)
        self._register_form_rows(1, resolution_form)
        self._register_panel_rows(2, self.criteria_panel)
        for key, row in self.execution_panel.rows.items():
            self.rows[key] = row
            self.row_pages[key] = 3
        cards: list[SettingsGroupCard] = [
            *general_form.cards,
            *resolution_form.cards,
            *self.criteria_panel.cards,
            *self.execution_panel.findChildren(SettingsGroupCard),
            *self.shortcuts_panel.findChildren(SettingsGroupCard),
        ]
        self.advanced_sections = [
            section
            for section in (
                general_advanced,
                resolution_advanced,
                self.criteria_panel.section_advanced,
                self.criteria_panel.section_basis,
                self.execution_panel.section_advanced,
            )
            if section is not None
        ]
        for card in cards:
            card.help_requested.connect(self._callbacks.on_help)
        for key, row in self.rows.items():
            card = _ancestor_of_type(row, SettingsGroupCard)
            if isinstance(card, SettingsGroupCard):
                self.row_cards[key] = card
            section = _ancestor_of_type(row, CollapsibleSection)
            if isinstance(section, CollapsibleSection):
                self.section_rows.setdefault(section, []).append(key)

    @staticmethod
    def _extra_widget(form: SettingsPageForm, name: str, cls: type[_WidgetT]) -> _WidgetT:
        widget = form.extras.get(name)
        if not isinstance(widget, cls):
            raise TypeError(f"페이지 준비물 {name} 형식이 올바르지 않습니다")
        return widget

    def _register_form_rows(self, page_index: int, form: SettingsPageForm) -> None:
        """일반 페이지 폼의 행을 범주 색인과 함께 등록"""
        for key, row in form.rows.items():
            self.rows[key] = row
            self.form_rows[key] = row
            self.row_pages[key] = page_index

    def _register_panel_rows(self, page_index: int, panel: CriteriaTunerPanel) -> None:
        """판별 기준 패널의 행을 범주 색인과 함께 등록"""
        for key, row in panel.setting_rows.items():
            self.rows[key] = row
            self.row_pages[key] = page_index
        for key, row in panel.standard_rows.items():
            self.form_rows[key] = row

    def _build_results_page(self) -> None:
        self.tab_widget.addTab(self.results_view, RESULTS_LABEL)
        self.page_scrolls[RESULTS_INDEX] = self.results_view.scroll_area

    def _collect_search_entries(self) -> None:
        entries: list[SearchEntry] = []
        for key, row in self.rows.items():
            page = self.row_pages.get(key, 0)
            title = self._row_title(row)
            card = self.row_cards.get(key)
            card_title = card.title_text if card is not None else ""
            text = " ".join(
                part
                for part in (title, self._row_desc(row), card_title, self._category_label(page))
                if part
            )
            entries.append(SearchEntry(key=key, category=page, title=title, text=text))
        self.entries = entries

    @staticmethod
    def _row_title(row: SettingRow | TunerSliderRow) -> str:
        if isinstance(row, TunerSliderRow):
            return row.spec.title
        return row.title

    @staticmethod
    def _row_desc(row: SettingRow | TunerSliderRow) -> str:
        if isinstance(row, TunerSliderRow):
            return f"{row.spec.desc} {row.spec.hint}".strip()
        return row.desc

    @staticmethod
    def _category_label(page: int) -> str:
        for category in NAV_CATEGORIES:
            if category.index == page:
                return category.label
        return ""


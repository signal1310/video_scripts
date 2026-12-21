"""설정 대화상자의 5범주 배치, 63개 설정 바인딩, 검색, 반응형 폭, 저장과 초기화 검증"""

import os
import tempfile
import unittest
from collections.abc import Callable
from dataclasses import fields
from typing import Any, ClassVar, cast
from unittest.mock import patch

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QWidget,
)

from src.core.config import (
    DEFAULT_BITRATE_MODEL,
    DEFAULT_SAVINGS,
    DEFAULT_THRESHOLDS,
    NAME_CONFLICT_NUMBER,
    NAME_CONFLICT_SKIP,
    AnalysisConfig,
    BitrateModelConfig,
    ClassifierConfig,
    CodecWeightsConfig,
    DiagnosticsConfig,
    DisplayConfig,
    ExecutionConfig,
    PathsConfig,
    SavingsConfig,
    ThresholdsConfig,
)
from src.core.evaluation.quality_metrics import reference_codec_weight
from src.core.paths import ROOTDIR_FILENAME, get_root_dir
from src.core.quality_target import (
    quality_for_expected_output_kbps,
)
from src.core.settings.app_state import CONFIG_FILENAME, DATA_DIR_NAME, AppState, load_app_state, save_app_state
from src.core.settings.ui_state import UiFilterState, UiState
from src.gui.settings.base_bitrate_unit import (
    BaseTargetKbpsRow,
    codec_unit_kbps,
)
from src.gui.settings.baseline_bitrate_link import (
    BASE_CODEC_ROW_KEY,
    BASE_TARGET_KBPS_ROW_KEY,
    EXPECTED_BITRATE_ROW_KEY,
    bitrate_range_for_encoder,
    display_kbps,
    snap_quality,
)
from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.resolution_pair_editor import ResolutionSettingRow
from src.gui.settings.setting_row import SettingRow, resolve_field_default
from src.gui.settings.settings_dialog import SettingsDialog
from src.gui.settings.settings_field_bindings import (
    SETTING_SECTION_TYPES,
    read_setting_value,
    set_row_value,
    split_setting_key,
)
from src.gui.settings.settings_group_card import SettingsGroupCard
from src.gui.settings.settings_nav import WIDTH_EXPANDED
from src.gui.settings.tuner_slider_row import TunerSliderRow
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.theme import ThemeManager
from tests._gui_helpers import isolate_app_state, wait_until
from tests._gui_settings_base import GuiSettingsTestCase, count_pixels_by_lightness

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest 키 전송을 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_key_clicks: Callable[..., None] = QTest.keyClicks
_send_key_click: Callable[..., None] = QTest.keyClick


def _general_keys() -> set[str]:
    return {
        "ui.theme_mode",
        "root_dir",
        *(f"display.{f.name}" for f in fields(DisplayConfig)),
        *(f"diagnostics.{f.name}" for f in fields(DiagnosticsConfig)),
    }


def _resolution_keys() -> set[str]:
    return {
        "analysis.encode.crop_black_bars",
        "analysis.encode.scale_algorithm",
        "analysis.encode.frame_analysis_mode",
        "analysis.encode.frame_analysis_min_tier",
        "analysis.encode.auto_apply_frame_target",
        "analysis.encode.max_resolution_tier",
        "analysis.encode.max_resolution_basis",
        "analysis.encode.auto_downscale_by_bitrate",
        "analysis.encode.roundtrip_vmaf_threshold",
        "analysis.encode.roundtrip_ssim_threshold",
        "analysis.encode.active_area_no_bars_ratio",
    }


def _criteria_keys() -> set[str]:
    return {
        *(f"analysis.thresholds.{f.name}" for f in fields(ThresholdsConfig)),
        *(f"analysis.savings.{f.name}" for f in fields(SavingsConfig)),
        "analysis.encode.baseline_cq",
        # - 예상 출력 비트레이트는 화질 기준값을 kbps로 보여 주는 표시 전용 행(설정 키 아님)
        "ui.expected_output_kbps",
        "analysis.encode.force_legacy_compat",
        *(f"analysis.codec_weights.{f.name}" for f in fields(CodecWeightsConfig)),
        # - 해상도 높이는 너비와 한 행(해상도)으로 묶여 검색 목록에서는 너비 키로만 잡힘
        *(f"analysis.bitrate_model.{f.name}" for f in fields(BitrateModelConfig)),
    } - {"analysis.bitrate_model.base_height"}


def _execution_keys() -> set[str]:
    return {
        *(f"execution.{f.name}" for f in fields(ExecutionConfig)),
        "analysis.encode.encode_codec",
        "analysis.encode.encode_speed_factor",
        "analysis.encode.precise_quality_mode",
    }


def _rows_by_key(dialog: SettingsDialog) -> dict[str, SettingRow | TunerSliderRow]:
    """조립된 설정 행을 위젯 탐색으로 모아 키로 찾을 수 있게 함"""
    widget_rows: list[SettingRow | TunerSliderRow] = [
        *dialog.findChildren(SettingRow),
        *dialog.findChildren(TunerSliderRow),
    ]
    keys = [row.key for row in widget_rows]
    duplicated = sorted({key for key in keys if keys.count(key) > 1})
    if duplicated:
        raise AssertionError(f"중복된 설정 행 키: {duplicated}")
    return {row.key: row for row in widget_rows}


def _row(dialog: SettingsDialog, key: str) -> SettingRow | TunerSliderRow:
    """키에 해당하는 설정 행"""
    return _rows_by_key(dialog)[key]


def _page_scroll(dialog: SettingsDialog, page: int) -> QScrollArea:
    """탭 페이지 안의 세로 스크롤 영역"""
    widget = dialog.tab_widget.widget(page)
    assert widget is not None
    scroll = widget.findChild(QScrollArea)
    assert scroll is not None
    return scroll


def _page_of_row(dialog: SettingsDialog, row: QWidget) -> int:
    """행이 놓인 범주 페이지 인덱스"""
    for page in SettingsDialog.CATEGORY_TABS:
        widget = dialog.tab_widget.widget(page)
        if widget is not None and widget.isAncestorOf(row):
            return page
    raise AssertionError("범주 페이지에 없는 행")


def _section_of(dialog: SettingsDialog, key: str) -> CollapsibleSection:
    """행을 담은 접이식 구역"""
    parent = _row(dialog, key).parentWidget()
    while parent is not None:
        if isinstance(parent, CollapsibleSection):
            return parent
        parent = parent.parentWidget()
    raise AssertionError(f"접이식 구역에 없는 행: {key}")


def _shown(dialog: SettingsDialog, key: str) -> float:
    """행 입력 위젯에 표시된 값 조회(퍼센트 행은 퍼센트 값)"""
    widget = _row(dialog, key).value_widget
    value = getattr(widget, "value", None)
    if value is None:
        raise AssertionError(f"값 위젯이 아닌 행: {key}")
    return float(value())


def _set_row(dialog: SettingsDialog, key: str, value: object) -> None:
    """행 값을 공용 변환 함수로 설정(퍼센트 표시 위젯도 배수로 바꿔 저장)"""
    set_row_value(_row(dialog, key), value)


def _get_row(dialog: SettingsDialog, key: str) -> object:
    """행의 현재 저장 값 조회"""
    return read_setting_value(dialog._cfg, key)


def _change_row(dialog: SettingsDialog, key: str) -> tuple[object, object]:
    """행 하나의 값을 기본값과 다르게 바꾸고 (변경 전, 변경 후) 설정 값을 돌려줌"""
    row = _row(dialog, key)
    before = _get_row(dialog, key)
    if isinstance(row, TunerSliderRow):
        # - 튜너 행은 set_value가 신호를 막으므로 스핀박스를 직접 올려 저장 경로를 태움
        spin = row.spin
        new_value = spin.value() + spin.singleStep()
        spin.setValue(new_value)
        after = _get_row(dialog, key)
        return before, after
    widget = row.value_widget
    if isinstance(widget, QComboBox):
        index = (widget.currentIndex() + 1) % widget.count()
        _set_row(dialog, key, widget.itemData(index))
    elif isinstance(widget, QLineEdit):
        widget.setText(f"{widget.text()}x")
        widget.editingFinished.emit()
    elif hasattr(widget, "singleStep") and isinstance(before, (int, float)) and not isinstance(before, bool):
        # - 퍼센트 표시 위젯은 표시 증감폭을 배율로 나눠 저장 값 기준 증감폭을 구함
        spinner = cast("Any", widget)
        scale = spinner.property("settingScale")
        factor = float(scale) if scale else 1.0
        step = float(spinner.singleStep()) / factor
        new_value = float(before) + step
        _set_row(dialog, key, int(new_value) if isinstance(before, int) else new_value)
    else:
        raise AssertionError(f"값을 바꿀 수 없는 위젯: {key}")
    after = _get_row(dialog, key)
    return before, after


class _ClassCleanupTarget:
    """테스트 인스턴스 정리를 클래스 정리로 넘기는 대역

    - `isolate_app_state`가 인스턴스의 `addCleanup`으로 패치를 되돌리므로, 클래스 수명 동안 유지할 패치를 여기에 등록함
    """

    def __init__(self, case: type[unittest.TestCase]) -> None:
        self._case = case

    def addCleanup(self, function: Callable[..., None], /, *args: Any, **kwargs: Any) -> None:
        """정리 함수를 클래스 정리 목록에 등록"""
        self._case.addClassCleanup(function, *args, **kwargs)


class TestGUISettingsDialog(GuiSettingsTestCase):
    """설정 대화상자의 배치, 바인딩, 검색, 저장과 초기화 검증"""

    _shared_dialog: ClassVar[SettingsDialog | None] = None

    @classmethod
    def setUpClass(cls) -> None:
        """위젯만 읽는 테스트가 함께 쓰는 설정 창을 클래스당 한 번 만듦

        - 창을 바꾸지 않는 테스트만 이 창을 쓰고, 값을 바꾸는 테스트는 테스트마다 새 창을 만듦
        - 행 71개를 다시 만드는 비용(약 0.5초)을 5개 테스트에서 한 번으로 줄임
        - 테마 구독을 끊어 다른 테스트의 테마 전환이 이 창을 다시 칠하지 않게 함(이 창의 스타일은 단언하지 않음)
        """
        super().setUpClass()
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        isolate_app_state(cast("unittest.TestCase", _ClassCleanupTarget(cls)), work.name)
        # - `_isolated_dialog`와 같은 격리 조건(키프레임 오버헤드 0.08, 3000kbps)으로 만듦
        config = ClassifierConfig(
            thresholds=ThresholdsConfig(keyframe_1s_increase_rate=0.08),
            bitrate_model=BitrateModelConfig(base_target_kbps=3000),
        )
        dialog = SettingsDialog(current_config=config, current_root_dir=work.name)
        cls.addClassCleanup(dialog.close)
        ThemeManager().theme_changed.disconnect(dialog.apply_theme)
        cls._shared_dialog = dialog

    @classmethod
    def _read_only_dialog(cls) -> SettingsDialog:
        """클래스에서 한 번 만든 읽기 전용 설정 창"""
        dialog = cls._shared_dialog
        assert dialog is not None
        return dialog

    def test_rows_cover_every_setting_by_category(self) -> None:
        """범주별 행이 71개 행(코어 69 설정에서 병합한 기준 높이 1개를 빼고 화면 전용 3행: 테마, 작업 폴더, 예상 출력 비트레이트)을 빠짐없이 덮는지 검증"""
        dialog = self._read_only_dialog()

        expected = {
            SettingsDialog.TAB_GENERAL: _general_keys(),
            SettingsDialog.TAB_RESOLUTION: _resolution_keys(),
            SettingsDialog.TAB_CRITERIA: _criteria_keys(),
            SettingsDialog.TAB_EXECUTION: _execution_keys(),
        }
        every_key = set().union(*expected.values())
        self.assertEqual(len(every_key), 71)
        rows = _rows_by_key(dialog)
        expected_pages = {
            key: page for page, keys in expected.items() for key in keys
        }
        # - 저장 값을 다루지 않는 화면 전용 행은 검색 키 집합에 넣지 않고 행 집합에만 둠
        expected_pages["diagnostics.actions"] = SettingsDialog.TAB_GENERAL
        expected_pages["analysis.bitrate_model.base_height"] = SettingsDialog.TAB_CRITERIA
        self.assertEqual(set(rows), set(expected_pages))
        actual_pages = {key: _page_of_row(dialog, row) for key, row in rows.items()}
        self.assertEqual(actual_pages, expected_pages)
        self.assertEqual(dialog.shortcuts_panel.matching_count(""), len(dialog.shortcuts_panel._rows))

    def test_every_setting_round_trips_to_the_config(self) -> None:
        """설정 64개를 모두 바꾸면 설정 객체에 반영되고, 화면 값과 저장 값이 같은지 검증"""
        dialog, _root, _state_path = self._isolated_dialog()
        for key in _general_keys() | _resolution_keys() | _criteria_keys() | _execution_keys():
            if split_setting_key(key) is None:
                continue
            with self.subTest(key=key):
                before, after = _change_row(dialog, key)
                self.assertNotEqual(before, after)
                self.assertEqual(after, read_setting_value(dialog._cfg, key))

    def test_empty_text_row_falls_back_to_the_field_default(self) -> None:
        """빈 문자열로 지운 텍스트 행이 그 필드의 기본값으로 저장되는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        for key in ("execution.archive_dirname", "execution.output_dirname", "execution.encode_tag_name"):
            with self.subTest(key=key):
                row = _row(dialog, key)
                widget = row.value_widget
                assert isinstance(widget, QLineEdit)
                widget.setText("")
                widget.editingFinished.emit()
                field = split_setting_key(key)
                assert field is not None
                section, name = field
                default = resolve_field_default(SETTING_SECTION_TYPES[section], name)
                self.assertEqual(read_setting_value(dialog._cfg, key), default)

    def test_percent_rows_store_ratios(self) -> None:
        """퍼센트로 보여 주는 행이 배수로 저장되는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        _set_row(dialog, "analysis.encode.active_area_no_bars_ratio", 0.95)
        self.assertAlmostEqual(dialog._cfg.encode.active_area_no_bars_ratio, 0.95)
        self.assertEqual(_shown(dialog, "analysis.encode.active_area_no_bars_ratio"), 95.0)
        _set_row(dialog, "execution.early_stop_margin", 1.5)
        self.assertAlmostEqual(dialog._cfg.execution.early_stop_margin, 1.5)
        self.assertEqual(_shown(dialog, "execution.early_stop_margin"), 150.0)

    def test_category_tabs_and_entry_points(self) -> None:
        """환경 설정, 판별 기준, 인코딩, 단축키 진입점이 각 범주로 열리는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        titles = [dialog.tab_widget.tabText(i) for i in range(dialog.tab_widget.count())]
        self.assertEqual(
            titles,
            ["일반", "해상도 및 분석", "판별 기준", "인코딩", "단축키", "전체 결과"],
        )
        for page in (
            SettingsDialog.TAB_CRITERIA,
            SettingsDialog.TAB_EXECUTION,
            SettingsDialog.TAB_SHORTCUTS,
        ):
            with self.subTest(page=page):
                dialog.set_active_tab(page)
                self.assertEqual(dialog.tab_widget.currentIndex(), page)
                self.assertEqual(dialog._app_state.ui.layout.settings_tab, page)
        self.assertEqual(SettingsDialog.normalize_tab_index(99), SettingsDialog.TAB_GENERAL)

    def test_responsive_sidebar_switches_at_620_px(self) -> None:
        """기본 720px에서는 158px 사이드바, 620px 미만에서는 52px 아이콘 레일인지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()
        _APP.processEvents()
        self.assertEqual(dialog.sidebar.width(), WIDTH_EXPANDED)
        self.assertFalse(dialog.sidebar.is_compact())

        dialog.resize(560, 620)
        _APP.processEvents()
        self.assertEqual(dialog.width(), 560)
        self.assertEqual(dialog.sidebar.width(), 52)
        self.assertTrue(dialog.sidebar.is_compact())
        self.assertEqual(dialog.sidebar.button(2).text(), "판별 기준")
        self.assertEqual(dialog.sidebar.button(2).toolTip(), "판별 기준 설정을 엽니다.")

        dialog.resize(720, 620)
        _APP.processEvents()
        self.assertEqual(dialog.sidebar.width(), WIDTH_EXPANDED)

    def test_manual_sidebar_toggle_collapses_and_expands(self) -> None:
        """수동 접기 버튼이 아이콘 레일과 이름 표시를 오가는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()
        _APP.processEvents()
        dialog.sidebar.toggle_collapsed()
        self.assertEqual(dialog.sidebar.width(), 52)
        self.assertEqual(dialog.sidebar.btn_toggle.accessibleName(), "사이드바 펼치기")
        dialog.sidebar.toggle_collapsed()
        self.assertEqual(dialog.sidebar.width(), WIDTH_EXPANDED)
        dialog.resize(560, 620)
        _APP.processEvents()
        dialog.sidebar.toggle_collapsed()
        self.assertEqual(dialog.sidebar.width(), 52)
        self.assertFalse(dialog.sidebar.btn_toggle.isEnabled())

    def test_sidebar_sits_flush_under_the_divider(self) -> None:
        """13pt 큰 글꼴에서도 사이드바가 창 왼쪽과 아래에 밀착하고 내용 칸은 여백을 지키는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()
        _APP.processEvents()
        font = QFont(dialog.font())
        font.setPointSize(13)
        for widget in (dialog, *dialog.findChildren(QWidget)):
            widget.setFont(font)
        divider = dialog.findChild(QFrame, "SettingsHeaderDivider")
        assert divider is not None
        sidebar = dialog.sidebar
        content = dialog.tab_widget.parentWidget()
        assert content is not None

        def layout_is_settled() -> bool:
            """크기 변경이 레이아웃 처리까지 끝나 사이드바와 내용 칸 좌표가 확정되었는지"""
            return (
                sidebar.geometry().bottom() == dialog.rect().bottom()
                and content.x() == sidebar.geometry().right() + 1
                and content.geometry().right() == dialog.rect().right()
            )

        for width, height in ((720, 620), (560, 620)):
            with self.subTest(width=width):
                dialog.resize(width, height)
                # - 크기 변경 뒤 배치는 레이아웃 처리를 거쳐 확정되므로 조건이 될 때까지 기다림
                self.assertTrue(wait_until(layout_is_settled))
                self.assertEqual(sidebar.x(), 0)
                self.assertEqual(sidebar.geometry().bottom(), dialog.rect().bottom())
                self.assertEqual(divider.width(), dialog.width())
                self.assertEqual(divider.height(), 1)
                self.assertEqual(divider.geometry().bottom(), sidebar.geometry().top() - 1)
                self.assertEqual(sidebar.width(), WIDTH_EXPANDED if width >= 620 else 52)
                self.assertEqual(content.x(), sidebar.geometry().right() + 1)
                self.assertEqual(content.geometry().right(), dialog.rect().right())

    def test_sidebar_stylesheet_uses_card_tokens(self) -> None:
        """사이드바와 머리글 구분선 스타일이 카드 바탕과 경계선 토큰만 쓰는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(palette=palette.name):
                dialog.apply_theme(palette)
                sheet = dialog.styleSheet()
                self.assertIn(
                    f"QWidget#SettingsSidebar {{\n    background-color: {palette.bg_card};",
                    sheet,
                )
                self.assertIn(
                    f"QFrame#SettingsHeaderDivider {{\n    background-color: {palette.border_subtle};",
                    sheet,
                )
                self.assertIn("border-radius: 6px", sheet)
                self.assertIn(f"background-color: {palette.bg_selected};", sheet)

    def test_sidebar_selection_switches_the_page(self) -> None:
        """사이드바 범주 버튼을 누르면 해당 페이지로 전환되는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()

        dialog.sidebar.button(SettingsDialog.TAB_EXECUTION).click()
        self.assertEqual(dialog.tab_widget.currentIndex(), SettingsDialog.TAB_EXECUTION)
        self.assertTrue(dialog.sidebar.button(SettingsDialog.TAB_EXECUTION).isChecked())

    def test_sync_preview_settings_keeps_the_compare_top_bar_collapsed(self) -> None:
        """미리 보기 설정 동기화가 전후 비교 상단 바 접힘 상태를 옛 값으로 덮지 않는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        ui = dialog._app_state.ui.copy()
        ui.compare_top_bar_collapsed = True
        dialog.sync_preview_settings(ui)
        self.assertTrue(dialog._app_state.ui.compare_top_bar_collapsed)

    def test_sync_preview_settings_keeps_the_stage_background_and_outline(self) -> None:
        """미리 보기 설정 동기화가 미리 보기에서 바꾼 배경 색과 테두리를 옛 값으로 덮지 않는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog._app_state.ui.preview_background = "black"
        dialog._app_state.ui.preview_frame_outline = False
        ui = dialog._app_state.ui.copy()
        ui.preview_background = "white"
        ui.preview_frame_outline = True
        dialog.sync_preview_settings(ui)
        self.assertEqual(dialog._app_state.ui.preview_background, "white")
        self.assertTrue(dialog._app_state.ui.preview_frame_outline)

    def test_sync_preview_settings_keeps_the_magnify_filter(self) -> None:
        """미리 보기 설정 동기화가 미리 보기에서 바꾼 확대 표시 방식을 옛 값으로 덮지 않는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog._app_state.ui.compare_magnify_filter = "bicubic"
        ui = dialog._app_state.ui.copy()
        ui.compare_magnify_filter = "nearest"
        dialog.sync_preview_settings(ui)
        self.assertEqual(dialog._app_state.ui.compare_magnify_filter, "nearest")

    def test_forced_hidden_folder_rows_are_synced_on_open(self) -> None:
        """설정 창을 열 때 결과 파일 처리로 숨긴 폴더 이름 행이 곧바로 검색 조정자에 반영되는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        hidden = dialog.execution_panel.hidden_row_keys
        self.assertEqual(
            hidden, frozenset({"execution.output_dirname", "execution.batch_subdir"})
        )

        dialog.search_edit.setText("폴더 이름")
        _APP.processEvents()

        self.assertFalse(_row(dialog, "execution.archive_dirname").isHidden())
        self.assertTrue(_row(dialog, "execution.output_dirname").isHidden())
        buttons = dialog.results_view.findChildren(QPushButton)
        self.assertEqual(len(buttons), 1)
        self.assertIn("원본 보관 폴더 이름", buttons[0].text())
        self.assertEqual(dialog.sidebar.btn_results.badge.text(), "1")

    def test_forced_hidden_counts_follow_result_policy_while_searching(self) -> None:
        """검색 중 결과 파일 처리를 바꾸면 숨김 행이 배지와 전체 결과 목록에서 빠지거나 돌아오는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.search_edit.setText("폴더 이름")
        _APP.processEvents()
        self.assertEqual(dialog.sidebar.btn_results.badge.text(), "1")

        dialog.execution_panel.combo_result_policy.setCurrentIndex(
            dialog.execution_panel.combo_result_policy.findData("separate_output")
        )
        _APP.processEvents()

        self.assertEqual(dialog.sidebar.btn_results.badge.text(), "2")
        self.assertTrue(_row(dialog, "execution.archive_dirname").isHidden())
        self.assertFalse(_row(dialog, "execution.output_dirname").isHidden())
        self.assertFalse(_row(dialog, "execution.batch_subdir").isHidden())
        buttons = dialog.results_view.findChildren(QPushButton)
        self.assertEqual(len(buttons), 2)
        labels = {button.text() for button in buttons}
        self.assertIn("별도 출력 폴더 이름  (인코딩)", labels)
        self.assertIn("배치별 하위 폴더  (인코딩)", labels)

    def test_batch_subdir_row_follows_the_result_policy_during_search(self) -> None:
        """검색 중에도 배치별 하위 폴더 행이 결과 파일 처리에 따라 결과에 나타나거나 빠지는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.search_edit.setText("배치별")
        _APP.processEvents()
        self.assertEqual(dialog.sidebar.btn_results.badge.text(), "0")
        self.assertTrue(_row(dialog, "execution.batch_subdir").isHidden())

        dialog.execution_panel.combo_result_policy.setCurrentIndex(
            dialog.execution_panel.combo_result_policy.findData("separate_output")
        )
        _APP.processEvents()

        self.assertEqual(dialog.sidebar.btn_results.badge.text(), "1")
        self.assertFalse(_row(dialog, "execution.batch_subdir").isHidden())
        buttons = dialog.results_view.findChildren(QPushButton)
        self.assertEqual(len(buttons), 1)
        self.assertIn("배치별 하위 폴더", buttons[0].text())

    def test_settings_dialog_restores_the_shortcuts_category_after_restart(self) -> None:
        """단축키 범주를 보다 닫으면 앱 상태에 4가 저장되고 다시 열 때 그 범주로 복원되는지 검증"""
        dialog, root, _path = self._isolated_dialog()
        events: list[int] = []
        dialog.tab_changed.connect(events.append)

        dialog.set_active_tab(SettingsDialog.TAB_SHORTCUTS)

        self.assertEqual(events, [SettingsDialog.TAB_SHORTCUTS])
        self.assertEqual(dialog._app_state.ui.layout.settings_tab, SettingsDialog.TAB_SHORTCUTS)
        reopened = SettingsDialog(current_root_dir=root, app_state=dialog._app_state)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.tab_widget.currentIndex(), SettingsDialog.TAB_SHORTCUTS)

    def test_results_page_is_never_saved_as_the_settings_tab(self) -> None:
        """전체 결과 페이지를 보는 동안에도 ui.layout.settings_tab에 5가 저장되지 않는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.set_active_tab(SettingsDialog.TAB_CRITERIA)
        events: list[int] = []
        dialog.tab_changed.connect(events.append)

        dialog.set_active_tab(SettingsDialog.TAB_RESULTS)

        self.assertEqual(dialog._app_state.ui.layout.settings_tab, SettingsDialog.TAB_CRITERIA)
        self.assertEqual(events, [])
        self.assertEqual(dialog.tab_widget.currentIndex(), SettingsDialog.TAB_RESULTS)

    def test_tab_changed_is_silent_for_the_results_page(self) -> None:
        """탭 위젯이 전체 결과로 바뀌어도 상위에 5를 알리지 않는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        events: list[int] = []
        dialog.tab_changed.connect(events.append)

        dialog.tab_widget.setCurrentIndex(SettingsDialog.TAB_RESULTS)
        _APP.processEvents()

        self.assertEqual(events, [])

    def test_shortcut_results_jump_to_the_row_without_overwriting_the_query(self) -> None:
        """전체 결과의 단축키 결과 버튼을 누르면 검색어를 덮지 않고 해당 행으로 스크롤 이동하는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()
        _APP.processEvents()
        dialog.search_edit.setText("되돌리기")
        _APP.processEvents()
        query_before = dialog.search_edit.text()

        undo_button = next(
            (
                btn
                for btn in dialog.results_view.findChildren(QPushButton)
                if btn.property("resultKey") == "shortcut:edit.undo"
            ),
            None,
        )
        assert undo_button is not None
        with patch.object(dialog.shortcuts_panel, "reveal_row", wraps=dialog.shortcuts_panel.reveal_row) as reveal:
            undo_button.click()

        reveal.assert_called_once_with("edit.undo")
        self.assertEqual(dialog.tab_widget.currentIndex(), SettingsDialog.TAB_SHORTCUTS)
        self.assertEqual(dialog.search_edit.text(), query_before)
        self.assertTrue(dialog.shortcuts_panel.is_row_visible("edit.undo"))
        self.assertFalse(dialog.shortcuts_panel.is_row_visible("view.show_logs"))

    def test_pin_applies_owner_even_when_the_dialog_is_not_visible_yet(self) -> None:
        """창을 아직 표시하지 않아도 소유자가 있으면 부모 전환으로 앱 범위 고정을 준비하는지 검증"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        owner = QWidget()
        self.addCleanup(owner.deleteLater)
        dialog = SettingsDialog(current_root_dir=tmp.name, parent=owner)
        self.addCleanup(dialog.close)
        self.assertFalse(dialog.isVisible())

        dialog.btn_pin.click()

        self.assertEqual(dialog.parentWidget(), owner)
        self.assertFalse(dialog.isVisible())
        self.assertTrue(dialog.btn_pin.isChecked())

        dialog.btn_pin.click()
        self.assertIsNone(dialog.parentWidget())

    def test_create_report_button_path_emits_name_and_opens_the_folder_only_on_success(self) -> None:
        """진단 보고서 만들기가 성공하면 파일 이름을 알리고 폴더를 열며, 실패하면 빈 이름만 알리고 열지 않는지 검증"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        opened: list[bool] = []
        archives = [os.path.join(tmp.name, "diag.zip"), ""]
        dialog = SettingsDialog(
            current_root_dir=tmp.name,
            on_open_diagnostics=lambda: opened.append(True),
            on_create_report=lambda: archives.pop(0),
        )
        self.addCleanup(dialog.close)
        names: list[str] = []
        dialog.diagnostics_report_created.connect(names.append)

        dialog._on_create_report()
        dialog._on_create_report()

        self.assertEqual(names, ["diag.zip", ""])
        self.assertEqual(opened, [True])

    def test_resolution_page_has_no_empty_header_row(self) -> None:
        """복원 버튼 문구가 빈 페이지는 상단 빈 줄 없이 스크롤 본문이 바로 시작하는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.set_active_tab(SettingsDialog.TAB_RESOLUTION)
        dialog.show()
        _APP.processEvents()

        page = dialog.tab_widget.widget(SettingsDialog.TAB_RESOLUTION)
        assert page is not None
        layout = page.layout()
        assert layout is not None
        self.assertEqual(layout.count(), 1)
        first_item = layout.itemAt(0)
        assert first_item is not None
        scroll = _page_scroll(dialog, SettingsDialog.TAB_RESOLUTION)
        self.assertEqual(first_item.widget(), scroll)

    def test_general_page_keeps_the_reset_header_row(self) -> None:
        """복원 버튼이 있는 페이지는 상단 버튼 줄과 스크롤 본문 두 항목을 가지는지 검증"""
        dialog = self._read_only_dialog()

        page = dialog.tab_widget.widget(SettingsDialog.TAB_GENERAL)
        assert page is not None
        layout = page.layout()
        assert layout is not None
        self.assertEqual(layout.count(), 2)
        header_item = layout.itemAt(0)
        assert header_item is not None
        self.assertIsNotNone(header_item.layout())
        self.assertTrue(dialog.btn_reset_defaults.isVisibleTo(page))

    def test_search_hides_empty_categories_and_shows_badges(self) -> None:
        """검색 중 일치 항목이 있는 범주만 남기고 파란 개수 배지를 보이는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()
        _APP.processEvents()
        dialog.search_edit.setText("VMAF")
        _APP.processEvents()

        visible = [i for i in SettingsDialog.CATEGORY_TABS if not dialog.sidebar.button(i).isHidden()]
        self.assertEqual(visible, [SettingsDialog.TAB_RESOLUTION])
        self.assertEqual(dialog.sidebar.button(SettingsDialog.TAB_RESOLUTION).badge.text(), "2")
        self.assertFalse(dialog.sidebar.btn_results.isHidden())
        self.assertEqual(dialog.sidebar.btn_results.badge.text(), "2")

    def test_search_expands_advanced_and_restores_it_on_clear(self) -> None:
        """접힌 고급 설정 안의 항목이 검색에 걸리면 펼쳐지고, 검색을 비우면 원래 접힘으로 돌아가는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()
        _APP.processEvents()
        resolution_advanced = _section_of(dialog, "analysis.encode.roundtrip_vmaf_threshold")
        self.assertFalse(resolution_advanced.is_expanded())

        dialog.search_edit.setText("VMAF")
        _APP.processEvents()
        self.assertTrue(resolution_advanced.is_expanded())
        self.assertFalse(_row(dialog, "analysis.encode.roundtrip_vmaf_threshold").isHidden())
        self.assertTrue(_row(dialog, "analysis.encode.crop_black_bars").isHidden())

        dialog.search_edit.clear()
        _APP.processEvents()
        self.assertFalse(resolution_advanced.is_expanded())
        self.assertFalse(_row(dialog, "analysis.encode.crop_black_bars").isHidden())
        self.assertTrue(dialog.sidebar.btn_results.isHidden())
        for i in SettingsDialog.CATEGORY_TABS:
            self.assertFalse(dialog.sidebar.button(i).isHidden())

    def test_search_zero_result_hides_every_category(self) -> None:
        """0건 검색이면 모든 범주를 숨기고 전체 결과에 안내만 남기는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()
        _APP.processEvents()
        dialog.search_edit.setText("존재하지않는설정검색어")
        _APP.processEvents()

        self.assertTrue(all(dialog.sidebar.button(i).isHidden() for i in SettingsDialog.CATEGORY_TABS))
        self.assertEqual(dialog.tab_widget.currentIndex(), SettingsDialog.TAB_RESULTS)
        self.assertEqual(dialog.sidebar.btn_results.badge.text(), "0")
        message = dialog.results_view.findChild(QLabel)
        assert message is not None
        self.assertIn("일치하는 설정이 없습니다", message.text())

    def test_search_results_page_lists_matches_and_jumps(self) -> None:
        """전체 결과 항목을 누르면 그 설정의 범주로 이동하는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()
        _APP.processEvents()
        dialog.search_edit.setText("축소 후보 VMAF")
        _APP.processEvents()

        buttons = [
            button for button in dialog.results_view.findChildren(QPushButton) if "단축키 /" not in button.text()
        ]
        self.assertGreaterEqual(len(buttons), 1)
        buttons[0].click()
        self.assertEqual(dialog.tab_widget.currentIndex(), SettingsDialog.TAB_RESOLUTION)
        self.assertFalse(_row(dialog, "analysis.encode.roundtrip_vmaf_threshold").isHidden())

    def test_search_includes_shortcut_commands(self) -> None:
        """단축키 명령 이름도 통합 검색에 걸리고 결과에서 단축키 범주로 이동하는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()
        _APP.processEvents()
        label = dialog.shortcuts_panel._rows["view.show_logs"].spec.label
        dialog.search_edit.setText(label)
        _APP.processEvents()

        self.assertFalse(dialog.sidebar.button(SettingsDialog.TAB_SHORTCUTS).isHidden())
        shortcut_buttons = [
            button for button in dialog.results_view.findChildren(QPushButton) if "단축키 /" in button.text()
        ]
        self.assertTrue(shortcut_buttons)
        shortcut_buttons[0].click()
        self.assertEqual(dialog.tab_widget.currentIndex(), SettingsDialog.TAB_SHORTCUTS)
        self.assertEqual(dialog.shortcuts_panel.search_edit.text(), label)

    def test_pin_button_states_and_owner_switch(self) -> None:
        """항상 위에 표시 버튼이 접근성 이름과 아이콘을 바꾸고 소유자 전환을 적용하는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.show()
        _APP.processEvents()
        owner = QWidget()
        self.addCleanup(owner.deleteLater)
        dialog.set_owner(owner)
        dialog.btn_pin.click()
        self.assertTrue(dialog._pinned)
        self.assertEqual(dialog.btn_pin.accessibleName(), "항상 위에 표시 해제")
        self.assertEqual(dialog.btn_pin.toolTip(), "항상 위에 표시 해제")
        self.assertIs(dialog.parentWidget(), owner)
        dialog.btn_pin.click()
        self.assertFalse(dialog._pinned)
        self.assertEqual(dialog.btn_pin.accessibleName(), "항상 위에 표시")
        self.assertIsNone(dialog.parentWidget())

    def test_help_buttons_emit_help_anchor(self) -> None:
        """상단 사용 가이드, 카드 물음표, 고급 설정 내부 기준값 버튼이 같은 도움말 신호를 보내는지 검증"""
        dialog = self._read_only_dialog()
        anchors: list[tuple[object, str]] = []
        dialog.help_requested.connect(lambda cfg, anchor: anchors.append((cfg, anchor)))

        self.assertEqual(dialog.btn_help.accessibleName(), "사용 가이드")
        self.assertEqual(dialog.btn_help.toolTip(), "사용 가이드 (F1)")
        self.assertEqual(dialog.btn_browse_root.accessibleName(), "작업 폴더 선택")
        self.assertEqual(dialog.btn_browse_root.toolTip(), "작업 폴더 선택")
        dialog.btn_help.click()
        cards = dialog.findChildren(SettingsGroupCard)
        help_card = next(card for card in cards if card.help_anchor == "optimal-bitrate")
        assert help_card.btn_help is not None
        help_card.btn_help.click()
        internal = [
            button
            for button in dialog.findChildren(QPushButton)
            if button.objectName() == "HelpLinkButton" and button.text() == "내부 기준값 보기"
        ]
        internal[0].click()

        self.assertEqual([anchor for _cfg, anchor in anchors], ["", "optimal-bitrate", "internal-thresholds"])
        self.assertIsInstance(anchors[0][0], ClassifierConfig)

    def test_large_font_layout_keeps_rows_inside_the_dialog(self) -> None:
        """13pt 큰 글꼴에서도 기본 폭 720px 안에서 행이 잘리지 않고 배치되는지 검증"""
        dialog, _root, _path = self._isolated_dialog()
        dialog.set_active_tab(SettingsDialog.TAB_GENERAL)
        dialog.show()
        font = QFont(dialog.font())
        font.setPointSize(13)
        for widget in (dialog, *dialog.findChildren(QWidget)):
            widget.setFont(font)
        dialog.resize(720, 620)

        scroll = _page_scroll(dialog, SettingsDialog.TAB_GENERAL)
        viewport = scroll.viewport()
        assert viewport is not None
        divider = dialog.findChild(QFrame, "SettingsHeaderDivider")
        assert divider is not None
        # - 글꼴 변경과 크기 조정은 레이아웃 처리를 거쳐 반영되고, 세로 스크롤바가 생기면 뷰포트 폭이 다시 줄어드므로
        #   행 폭까지 함께 확정될 때까지 기다림
        def rows_fit_the_viewport() -> bool:
            if dialog.sidebar.width() != WIDTH_EXPANDED:
                return False
            if dialog.sidebar.geometry().bottom() != dialog.rect().bottom():
                return False
            if divider.geometry().bottom() > dialog.sidebar.geometry().top():
                return False
            if viewport.width() < 380:
                return False
            for key in _general_keys():
                row = _row(dialog, key)
                if not row.isVisible():
                    continue
                if row.minimumSizeHint().width() > row.width() or row.width() > viewport.width():
                    return False
            return True

        self.assertTrue(wait_until(rows_fit_the_viewport))
        self.assertLessEqual(dialog.minimumSizeHint().width(), 720)
        self.assertEqual(dialog.sidebar.width(), WIDTH_EXPANDED)
        self.assertLessEqual(divider.geometry().bottom(), dialog.sidebar.geometry().top())
        self.assertEqual(dialog.sidebar.x(), 0)
        self.assertEqual(dialog.sidebar.geometry().bottom(), dialog.rect().bottom())

        self.assertGreaterEqual(viewport.width(), 380)
        for key in _general_keys():
            row = _row(dialog, key)
            if not row.isVisible():
                continue
            self.assertLessEqual(row.minimumSizeHint().width(), row.width(), key)
            self.assertLessEqual(row.width(), viewport.width(), key)

    def test_combo_default_labels_match_config_field_defaults(self) -> None:
        """(기본) 표시가 붙은 선택 항목이 그 설정 필드의 실제 기본값인지 검증"""
        dialog = self._read_only_dialog()
        checked = 0
        for key, row in _rows_by_key(dialog).items():
            widget = row.value_widget
            if not isinstance(widget, QComboBox):
                continue
            target = split_setting_key(key)
            if target is None:
                continue
            section, field_name = target
            default = resolve_field_default(SETTING_SECTION_TYPES[section], field_name)
            for index in range(widget.count()):
                if "(기본)" not in widget.itemText(index):
                    continue
                checked += 1
                with self.subTest(key=key, label=widget.itemText(index)):
                    self.assertEqual(widget.itemData(index), default)
        self.assertGreater(checked, 0)

        combo = dialog.execution_panel.combo_name_conflict
        self.assertEqual(combo.itemText(combo.findData(NAME_CONFLICT_SKIP)), "건너뜀 (기본)")
        self.assertEqual(combo.itemText(combo.findData(NAME_CONFLICT_NUMBER)), "번호 붙여 저장")

    def test_autosave_writes_changes_and_settings_applied(self) -> None:
        """행 값을 바꾸면 저장 버튼 없이 signals와 data/config.json에 반영되는지 검증"""
        dialog, _root, state_path = self._isolated_dialog()
        applied: list[ClassifierConfig] = []
        dialog.settings_applied.connect(lambda cfg, _root: applied.append(cfg))

        _set_row(dialog, "analysis.bitrate_model.base_target_kbps", 4500)
        self.assertEqual(applied[-1].bitrate_model.base_target_kbps, 4500)
        self.assertEqual(
            self._read_saved(state_path)["analysis"]["bitrate_model"]["base_target_kbps"],
            4500,
        )

        _row(dialog, "analysis.bitrate_model.base_target_kbps").btn_reset.click()
        default_kbps = DEFAULT_BITRATE_MODEL.base_target_kbps
        self.assertEqual(dialog._cfg.bitrate_model.base_target_kbps, default_kbps)
        self.assertEqual(
            self._read_saved(state_path)["analysis"]["bitrate_model"]["base_target_kbps"],
            default_kbps,
        )

    def test_expected_bitrate_row_follows_and_rewrites_the_quality_value(self) -> None:
        """예상 출력 비트레이트 행이 화질 기준값과 양방향으로 맞춰지고 저장 키를 새로 만들지 않는지 검증"""
        dialog, _root, state_path = self._isolated_dialog()
        link = dialog.criteria_panel.baseline_link
        base_target = dialog._cfg.bitrate_model.base_target_kbps
        self.assertEqual(
            link.bitrate_spin.value(),
            display_kbps(
                dialog._cfg.encode.baseline_cq,
                dialog._cfg.encode.encode_codec,
                base_target,
            ),
        )

        # 화질 기준값을 바꾸면 예상 출력 비트레이트 표시만 따라 바뀜
        _set_row(dialog, "analysis.encode.baseline_cq", 19.0)
        self.assertAlmostEqual(dialog._cfg.encode.baseline_cq, 19.0, places=2)
        self.assertEqual(
            link.bitrate_spin.value(),
            display_kbps(19.0, dialog._cfg.encode.encode_codec, base_target),
        )

        # 예상 출력 비트레이트를 바꾸면 화질 기준값이 0.25 눈금으로 저장됨
        link.bitrate_spin.setValue(6000)
        stored = dialog._cfg.encode.baseline_cq
        self.assertAlmostEqual(
            stored,
            snap_quality(quality_for_expected_output_kbps(6000.0, dialog._cfg.encode.encode_codec, base_target)),
            places=2,
        )
        saved = self._read_saved(state_path)
        self.assertAlmostEqual(saved["analysis"]["encode"]["baseline_cq"], stored, places=2)
        # 표시 행은 저장 파일의 설정 키로 남지 않음(ui는 화면 상태라 따로 저장됨)
        self.assertNotIn("expected_output_kbps", saved["analysis"]["encode"])
        self.assertNotIn("expected_output_kbps", str(saved.get("analysis", {})))

    def test_out_of_range_bitrate_typed_with_real_keys_is_clamped_and_noticed(self) -> None:
        """예상 출력 비트레이트 행에서 범위 밖 값을 실제 키로 입력하고 Enter를 눌러도 보정과 안내가 되는지 검증"""
        dialog, _root, _state_path = self._isolated_dialog()
        link = dialog.criteria_panel.baseline_link
        row = dialog.criteria_panel.standard_rows[EXPECTED_BITRATE_ROW_KEY]
        low, _high = bitrate_range_for_encoder(
            dialog._cfg.encode.encode_codec, dialog._cfg.bitrate_model.base_target_kbps
        )
        self.assertEqual(row.lbl_notice.text(), "")

        edit = link.bitrate_spin.edit
        link.bitrate_spin.show()
        self.addCleanup(link.bitrate_spin.close)
        _APP.processEvents()
        edit.setFocus()
        _APP.processEvents()
        edit.selectAll()
        _send_key_clicks(edit, "700")
        _send_key_click(edit, Qt.Key.Key_Return)

        self.assertEqual(link.bitrate_spin.value(), low)
        self.assertEqual(edit.text(), str(low))
        self.assertIn("700 kbps", row.lbl_notice.text())
        self.assertIn("밖이라", row.lbl_notice.text())
        self.assertFalse(row.lbl_notice.isHidden())

    def test_out_of_range_bitrate_input_shows_an_inline_notice(self) -> None:
        """예상 출력 비트레이트 행이 범위를 벗어난 입력을 조정했을 때 행 아래에 안내를 남기는지 검증"""
        dialog, _root, _state_path = self._isolated_dialog()
        link = dialog.criteria_panel.baseline_link
        row = dialog.criteria_panel.standard_rows[EXPECTED_BITRATE_ROW_KEY]
        low = link.bitrate_spin.minimum()
        self.assertTrue(row.lbl_notice.isHidden())

        link.bitrate_spin.edit.selectAll()
        link.bitrate_spin.edit.insert("100")
        link.bitrate_spin.edit.editingFinished.emit()

        self.assertEqual(link.bitrate_spin.value(), low)
        self.assertIn(f"{low:,} kbps", row.lbl_notice.text())
        self.assertIn("밖이라", row.lbl_notice.text())
        self.assertFalse(row.lbl_notice.isHidden())

        # 화질 기준값을 바꾸면 안내를 지움
        _set_row(dialog, "analysis.encode.baseline_cq", 25.0)
        self.assertEqual(row.lbl_notice.text(), "")
        self.assertTrue(row.lbl_notice.isHidden())

    def test_encoder_change_refreshes_only_the_expected_bitrate(self) -> None:
        """목표 인코딩 방식을 바꾸면 화질 기준값은 그대로이고 예상 출력 비트레이트만 새 기준이 되는지 검증"""
        dialog, _root, _state_path = self._isolated_dialog()
        dialog.set_active_tab(SettingsDialog.TAB_EXECUTION)
        _set_row(dialog, "analysis.encode.baseline_cq", 20.0)
        before_quality = dialog._cfg.encode.baseline_cq
        base_target = dialog._cfg.bitrate_model.base_target_kbps
        combo = dialog.execution_panel.combo_encode_codec
        combo.setCurrentIndex(combo.findData("libx264"))
        _APP.processEvents()

        link = dialog.criteria_panel.baseline_link
        self.assertAlmostEqual(dialog._cfg.encode.baseline_cq, before_quality, places=2)
        self.assertAlmostEqual(link._quality_spin.value(), before_quality, places=2)
        self.assertEqual(
            link.bitrate_spin.value(),
            display_kbps(before_quality, "libx264", base_target),
        )

    def test_base_target_change_refreshes_the_expected_bitrate(self) -> None:
        """목표 비트레이트를 바꾸면 같은 화질 기준값의 예상 출력 비트레이트 표시가 새 값 기준이 되는지 검증"""
        dialog, _root, _state_path = self._isolated_dialog()
        link = dialog.criteria_panel.baseline_link
        quality = dialog._cfg.encode.baseline_cq
        encoder = dialog._cfg.encode.encode_codec
        self.assertEqual(
            link.bitrate_spin.value(),
            display_kbps(quality, encoder, 3000),
        )

        _set_row(dialog, "analysis.bitrate_model.base_target_kbps", 6000)
        self.assertAlmostEqual(dialog._cfg.encode.baseline_cq, quality, places=2)
        self.assertEqual(
            link.bitrate_spin.value(),
            display_kbps(quality, encoder, 6000),
        )

    def test_base_target_row_shows_the_codec_unit_and_saves_the_neutral_value(self) -> None:
        """목표 비트레이트 행이 고른 코덱 단위로 보이고 저장 값은 코덱 중립 단위인지 검증

        - HEVC / VP9(가중치 0.80)를 고르면 저장 3000이 2,400 kbps로 보임
        - 화면에서 입력한 값은 코덱 중립 단위로 되돌려 저장되어 기존 설정 키가 그대로 유지됨
        """
        dialog, _root, state_path = self._isolated_dialog()
        row = dialog.criteria_panel.standard_rows[BASE_TARGET_KBPS_ROW_KEY]
        assert isinstance(row, BaseTargetKbpsRow)
        combo = dialog.criteria_panel.standard_rows[BASE_CODEC_ROW_KEY].value_widget
        assert isinstance(combo, QComboBox)
        _set_row(dialog, "analysis.bitrate_model.base_codec", "hevc_vp9")

        weight = reference_codec_weight(CodecWeightsConfig(), "hevc_vp9")
        self.assertEqual(row.stored_spin.value(), 3000)
        self.assertEqual(row.display_spin.value(), codec_unit_kbps(3000, weight))
        self.assertEqual(row.chip_label.text(), "HEVC / VP9 환산")

        row.display_spin.setValue(1200)
        _APP.processEvents()
        self.assertEqual(row.stored_spin.value(), 1500)
        self.assertEqual(
            self._read_saved(state_path)["analysis"]["bitrate_model"]["base_target_kbps"],
            1500,
        )

        row.display_spin.setValue(800)
        _APP.processEvents()
        self.assertEqual(row.stored_spin.value(), 1000)
        self.assertEqual(dialog._cfg.bitrate_model.base_target_kbps, 1000)

    def test_basis_resolution_change_refreshes_the_bitrate_descriptions(self) -> None:
        """기준 영상 구역의 해상도와 FPS를 바꾸면 기준 영상 문구와 툴팁이 그 값으로 다시 만들어지는지 검증"""
        dialog, _root, _state_path = self._isolated_dialog()
        row = dialog.criteria_panel.standard_rows[EXPECTED_BITRATE_ROW_KEY]
        target_row = dialog.criteria_panel.standard_rows["analysis.bitrate_model.base_target_kbps"]
        self.assertIn("(1280x720, 30fps)", row.desc)
        self.assertIn("(1280x720, 30fps)", target_row.desc)

        resolution = dialog.criteria_panel.standard_rows["analysis.bitrate_model.base_width"]
        assert isinstance(resolution, ResolutionSettingRow)
        resolution.width_spin.setValue(1920)
        _APP.processEvents()
        resolution.height_spin.setValue(1080)
        _APP.processEvents()
        _set_row(dialog, "analysis.bitrate_model.base_fps", 60.0)

        self.assertIn("(1920x1080, 60fps)", row.desc)
        self.assertIn("(1920x1080, 60fps)", row.toolTip())
        self.assertIn("(1920x1080, 60fps)", target_row.desc)
        self.assertIn("(1920x1080, 60fps)", target_row.toolTip())
        self.assertNotIn("1280x720", row.toolTip())

    def test_resolution_row_saves_and_resets_both_keys(self) -> None:
        """해상도 한 행의 두 스핀 변경이 두 저장 키에 함께 반영되고 복원이 둘을 되돌리는지 검증"""
        dialog, _root, state_path = self._isolated_dialog()
        row = dialog.criteria_panel.standard_rows["analysis.bitrate_model.base_width"]
        assert isinstance(row, ResolutionSettingRow)

        row.width_spin.setValue(1920)
        _APP.processEvents()
        saved = self._read_saved(state_path)["analysis"]["bitrate_model"]
        self.assertEqual(saved["base_width"], 1920)
        self.assertEqual(saved["base_height"], BitrateModelConfig().base_height)

        row.height_spin.setValue(1080)
        _APP.processEvents()
        saved = self._read_saved(state_path)["analysis"]["bitrate_model"]
        self.assertEqual(saved["base_width"], 1920)
        self.assertEqual(saved["base_height"], 1080)
        self.assertEqual(dialog._cfg.bitrate_model.base_width, 1920)
        self.assertEqual(dialog._cfg.bitrate_model.base_height, 1080)

        row.btn_reset.click()
        _APP.processEvents()
        model = BitrateModelConfig()
        saved = self._read_saved(state_path)["analysis"]["bitrate_model"]
        self.assertEqual(saved["base_width"], model.base_width)
        self.assertEqual(saved["base_height"], model.base_height)
        self.assertEqual(row.width_spin.value(), model.base_width)
        self.assertEqual(row.height_spin.value(), model.base_height)

    def test_basis_rows_live_in_a_collapsed_reference_section(self) -> None:
        """기준 영상 값이 기본으로 접힌 기준 영상 구역에 있고 행 키는 그대로인지 검증

        - 구역은 접힌 채 시작하고, 펼치면 구역 본문 안에 네 행이 그대로 있음
        """
        dialog, _root, _path = self._isolated_dialog()
        section = dialog.criteria_panel.section_basis
        assert section is not None
        self.assertFalse(section.is_expanded())
        self.assertEqual(section.lbl_title.text(), "기준 영상")
        section.set_expanded(True)
        for key in (
            "analysis.bitrate_model.base_target_kbps",
            "analysis.bitrate_model.base_width",
            "analysis.bitrate_model.base_height",
            "analysis.bitrate_model.base_fps",
        ):
            with self.subTest(key=key):
                self.assertIsNotNone(dialog.criteria_panel.standard_rows[key])
                self.assertTrue(section.content_widget.isAncestorOf(dialog.criteria_panel.standard_rows[key].lbl_title))

    def test_reset_defaults_persists_unified_state(self) -> None:
        """전체 초기화 확인 시 data/config.json, 테마, 위젯 값이 초기화되고 취소 시 유지됨을 검증"""
        tm = ThemeManager()
        prev_mode = tm.mode
        self.addCleanup(tm.set_mode, prev_mode)
        tm.set_mode(ThemeManager.MODE_DARK)

        with tempfile.TemporaryDirectory() as tmpdir:
            dummy_root = os.path.join(tmpdir, DATA_DIR_NAME, ROOTDIR_FILENAME)
            dummy_state = os.path.join(tmpdir, DATA_DIR_NAME, CONFIG_FILENAME)
            with (
                patch("src.core.paths.get_rootdir_path", return_value=dummy_root),
                patch("src.core.settings.app_state.get_state_path", return_value=dummy_state),
            ):
                initial_state = AppState(
                    paths=PathsConfig(recent_dirs=[tmpdir]),
                    analysis=AnalysisConfig(
                        thresholds=ThresholdsConfig(over_bitrate_ratio=1.65),
                        bitrate_model=BitrateModelConfig(base_target_kbps=4200),
                    ),
                    ui=UiState(
                        theme_mode=ThemeManager.MODE_DARK,
                        analyze_mode="full",
                        exception_tokens=["@h264"],
                        filters=UiFilterState(search="clip"),
                    ),
                )
                save_app_state(initial_state, root_dir=tmpdir)

                dlg = SettingsDialog(app_state=initial_state)
                self.addCleanup(dlg.close)
                reset_events: list[AppState] = []
                dlg.settings_reset.connect(reset_events.append)

                with patch.object(
                    QMessageBox,
                    "question",
                    return_value=QMessageBox.StandardButton.No,
                ):
                    dlg.btn_reset_defaults.click()
                self.assertEqual(len(reset_events), 0)
                self.assertEqual(_shown(dlg, "analysis.bitrate_model.base_target_kbps"), 4200)

                dlg.search_edit.setText("VMAF")
                self.assertEqual(dlg.search_edit.text(), "VMAF")
                with patch.object(
                    QMessageBox,
                    "question",
                    return_value=QMessageBox.StandardButton.Yes,
                ):
                    dlg.btn_reset_defaults.click()

                self.assertEqual(len(reset_events), 1)
                self.assertEqual(
                    _shown(dlg, "analysis.bitrate_model.base_target_kbps"),
                    DEFAULT_BITRATE_MODEL.base_target_kbps,
                )
                self.assertEqual(tm.mode, ThemeManager.MODE_SYSTEM)
                self.assertEqual(dlg.search_edit.text(), "")

                reloaded = load_app_state()
                self.assertEqual(get_root_dir(), tmpdir)
                self.assertEqual(reloaded.paths.recent_dirs, [tmpdir])
                self.assertAlmostEqual(
                    reloaded.analysis.thresholds.over_bitrate_ratio,
                    DEFAULT_THRESHOLDS.over_bitrate_ratio,
                )
                self.assertAlmostEqual(
                    reloaded.analysis.savings.min_saved_mb,
                    DEFAULT_SAVINGS.min_saved_mb,
                )
                self.assertEqual(reloaded.ui.exception_tokens, [])
                self.assertEqual(reloaded.ui.analyze_mode, "fast")
                self.assertEqual(reloaded.ui.filters.search, "")
                self.assertEqual(reloaded.ui.theme_mode, "system")

    def test_reset_defaults_blocks_while_busy_without_question_save_or_signals(self) -> None:
        """백그라운드 작업 중에는 전체 초기화 버튼이 잠기고 직접 호출도 확인, 저장, 신호 방출 없이 끝나는지 검증"""
        tm = ThemeManager()
        prev_mode = tm.mode
        self.addCleanup(tm.set_mode, prev_mode)
        tm.set_mode(ThemeManager.MODE_DARK)

        with tempfile.TemporaryDirectory() as tmpdir:
            dummy_root = os.path.join(tmpdir, DATA_DIR_NAME, ROOTDIR_FILENAME)
            dummy_state = os.path.join(tmpdir, DATA_DIR_NAME, CONFIG_FILENAME)
            with (
                patch("src.core.paths.get_rootdir_path", return_value=dummy_root),
                patch("src.core.settings.app_state.get_state_path", return_value=dummy_state),
            ):
                initial_state = AppState(
                    paths=PathsConfig(recent_dirs=[tmpdir]),
                    analysis=AnalysisConfig(
                        thresholds=ThresholdsConfig(over_bitrate_ratio=1.65),
                        bitrate_model=BitrateModelConfig(base_target_kbps=4200),
                    ),
                    ui=UiState(
                        theme_mode=ThemeManager.MODE_DARK,
                        analyze_mode="full",
                        exception_tokens=["@h264"],
                        filters=UiFilterState(search="clip"),
                    ),
                )
                save_app_state(initial_state, root_dir=tmpdir)
                dlg = SettingsDialog(app_state=initial_state, current_root_dir=tmpdir)
                self.addCleanup(dlg.close)
                reset_confirmed: list[bool] = []
                reset_events: list[AppState] = []
                dlg.settings_reset_confirmed.connect(lambda: reset_confirmed.append(True))
                dlg.settings_reset.connect(reset_events.append)

                self.assertTrue(dlg.btn_reset_defaults.isEnabled())
                dlg.set_busy(True)
                self.assertFalse(dlg.btn_reset_defaults.isEnabled())
                with (
                    patch.object(QMessageBox, "question") as question,
                    patch("src.gui.settings.settings_dialog.save_app_state") as save_mock,
                    patch("src.gui.settings.settings_dialog.reset_app_state") as reset_mock,
                ):
                    dlg.btn_reset_defaults.click()
                    dlg._on_reset_defaults_clicked()

                question.assert_not_called()
                save_mock.assert_not_called()
                reset_mock.assert_not_called()
                self.assertEqual(reset_confirmed, [])
                self.assertEqual(reset_events, [])
                self.assertEqual(_shown(dlg, "analysis.bitrate_model.base_target_kbps"), 4200)
                self.assertAlmostEqual(dlg._cfg.thresholds.over_bitrate_ratio, 1.65)
                self.assertEqual(dlg._app_state.ui.analyze_mode, "full")
                self.assertEqual(dlg._app_state.ui.exception_tokens, ["@h264"])
                self.assertEqual(tm.mode, ThemeManager.MODE_DARK)

    def test_busy_started_during_reset_confirmation_aborts_before_mutating_or_saving(self) -> None:
        """확인 창을 띄운 사이 작업이 시작되면 승인해도 초기화와 저장을 하지 않는지 검증"""
        tm = ThemeManager()
        prev_mode = tm.mode
        self.addCleanup(tm.set_mode, prev_mode)
        tm.set_mode(ThemeManager.MODE_DARK)

        with tempfile.TemporaryDirectory() as tmpdir:
            dummy_root = os.path.join(tmpdir, DATA_DIR_NAME, ROOTDIR_FILENAME)
            dummy_state = os.path.join(tmpdir, DATA_DIR_NAME, CONFIG_FILENAME)
            with (
                patch("src.core.paths.get_rootdir_path", return_value=dummy_root),
                patch("src.core.settings.app_state.get_state_path", return_value=dummy_state),
            ):
                initial_state = AppState(
                    paths=PathsConfig(recent_dirs=[tmpdir]),
                    analysis=AnalysisConfig(
                        thresholds=ThresholdsConfig(over_bitrate_ratio=1.65),
                        bitrate_model=BitrateModelConfig(base_target_kbps=4200),
                    ),
                    ui=UiState(
                        theme_mode=ThemeManager.MODE_DARK,
                        analyze_mode="full",
                        exception_tokens=["@h264"],
                        filters=UiFilterState(search="clip"),
                    ),
                )
                save_app_state(initial_state, root_dir=tmpdir)
                dlg = SettingsDialog(app_state=initial_state, current_root_dir=tmpdir)
                self.addCleanup(dlg.close)
                reset_confirmed: list[bool] = []
                reset_events: list[AppState] = []
                dlg.settings_reset_confirmed.connect(lambda: reset_confirmed.append(True))
                dlg.settings_reset.connect(reset_events.append)
                dlg.search_edit.setText("VMAF")
                self.assertEqual(dlg.search_edit.text(), "VMAF")

                def _accept_after_busy(
                    *_args: object, **_kwargs: object
                ) -> QMessageBox.StandardButton:
                    dlg.set_busy(True)
                    return QMessageBox.StandardButton.Yes

                with (
                    patch.object(
                        QMessageBox, "question", side_effect=_accept_after_busy
                    ) as question,
                    patch(
                        "src.gui.settings.settings_dialog.save_app_state",
                        wraps=save_app_state,
                    ) as persist,
                    patch("src.gui.settings.settings_dialog.reset_app_state") as reset_mock,
                ):
                    dlg._on_reset_defaults_clicked()

                question.assert_called_once()
                persist.assert_not_called()
                reset_mock.assert_not_called()
                self.assertEqual(reset_confirmed, [])
                self.assertEqual(reset_events, [])
                self.assertFalse(dlg.btn_reset_defaults.isEnabled())
                self.assertEqual(_shown(dlg, "analysis.bitrate_model.base_target_kbps"), 4200)
                self.assertEqual(dlg._app_state.ui.analyze_mode, "full")
                self.assertEqual(dlg._app_state.ui.exception_tokens, ["@h264"])
                self.assertEqual(dlg.search_edit.text(), "VMAF")
                self.assertEqual(tm.mode, ThemeManager.MODE_DARK)

    def test_reset_defaults_availability_follows_busy_open_and_reload(self) -> None:
        """작업 중 열기와 상태 동기화, 작업 종료가 전체 초기화 버튼 잠금에 반영되는지 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            isolate_app_state(self, tmpdir)
            dlg = SettingsDialog(
                current_config=ClassifierConfig(),
                current_root_dir=tmpdir,
                busy=True,
            )
            self.addCleanup(dlg.close)
            self.assertFalse(dlg.btn_reset_defaults.isEnabled())

            dlg.reload_state(
                dlg._cfg,
                tmpdir,
                AppState(),
                active_tab=SettingsDialog.TAB_GENERAL,
                busy=True,
            )
            self.assertFalse(dlg.btn_reset_defaults.isEnabled())

            dlg.reload_state(
                dlg._cfg,
                tmpdir,
                AppState(),
                active_tab=SettingsDialog.TAB_GENERAL,
                busy=False,
            )
            self.assertTrue(dlg.btn_reset_defaults.isEnabled())

            dlg.set_busy(True)
            self.assertFalse(dlg.btn_reset_defaults.isEnabled())
            dlg.set_busy(False)
            self.assertTrue(dlg.btn_reset_defaults.isEnabled())

    def test_theme_switch_updates_icons(self) -> None:
        """테마 전환 시 콤보박스, 탐색 버튼, 설정 행 복원 버튼 아이콘이 고대비로 바뀌는지 검증"""
        tm = ThemeManager()
        prev_mode = tm.mode
        self.addCleanup(tm.set_mode, prev_mode)
        tm.set_mode(ThemeManager.MODE_DARK)

        with tempfile.TemporaryDirectory() as tmpdir:
            dummy_root = os.path.join(tmpdir, DATA_DIR_NAME, ROOTDIR_FILENAME)
            dummy_state = os.path.join(tmpdir, DATA_DIR_NAME, CONFIG_FILENAME)
            with (
                patch("src.core.paths.get_rootdir_path", return_value=dummy_root),
                patch("src.core.settings.app_state.get_state_path", return_value=dummy_state),
            ):
                dlg = SettingsDialog(current_root_dir=tmpdir)
                self.addCleanup(dlg.close)
                dlg.combo_theme.setCurrentIndex(dlg.combo_theme.findData(ThemeManager.MODE_LIGHT))
                self.assertEqual(tm.current_palette.name, "light")
                for i in range(3):
                    self.assertGreater(
                        count_pixels_by_lightness(dlg.combo_theme.itemIcon(i), max_lightness=50),
                        0,
                    )
                self.assertGreater(
                    count_pixels_by_lightness(dlg.btn_browse_root.icon(), max_lightness=50),
                    0,
                )
                for key in _general_keys() | _resolution_keys() | _criteria_keys() | _execution_keys():
                    self.assertGreater(
                        count_pixels_by_lightness(_row(dlg, key).btn_reset.icon(), max_lightness=50),
                        0,
                        key,
                    )

                dlg.combo_theme.setCurrentIndex(dlg.combo_theme.findData(ThemeManager.MODE_DARK))
                self.assertEqual(tm.current_palette.name, "dark")
                for i in range(3):
                    self.assertGreater(
                        count_pixels_by_lightness(dlg.combo_theme.itemIcon(i), min_lightness=200),
                        0,
                    )

    def test_theme_change_applies_stylesheet_and_icons_once(self) -> None:
        """테마 변경 신호가 설정 창 스타일시트와 아이콘을 한 번에 갱신하는지 검증"""
        tm = ThemeManager()
        prev_mode = tm.mode
        self.addCleanup(tm.set_mode, prev_mode)
        tm.set_mode(ThemeManager.MODE_DARK)

        with tempfile.TemporaryDirectory() as tmpdir:
            dummy_root = os.path.join(tmpdir, DATA_DIR_NAME, ROOTDIR_FILENAME)
            dummy_state = os.path.join(tmpdir, DATA_DIR_NAME, CONFIG_FILENAME)
            with (
                patch("src.core.paths.get_rootdir_path", return_value=dummy_root),
                patch("src.core.settings.app_state.get_state_path", return_value=dummy_state),
            ):
                dlg = SettingsDialog(current_root_dir=tmpdir)
                self.addCleanup(dlg.close)
                self.assertIn(tm.current_palette.bg_card, dlg.styleSheet())

                tm.set_mode(ThemeManager.MODE_LIGHT)

                self.assertIn(tm.current_palette.bg_card, dlg.styleSheet())
                self.assertGreater(count_pixels_by_lightness(dlg.btn_help.icon(), max_lightness=50), 0)
                self.assertGreater(
                    count_pixels_by_lightness(dlg.sidebar.btn_toggle.icon(), max_lightness=50),
                    0,
                )
                tm.set_mode(ThemeManager.MODE_DARK)
                self.assertGreater(count_pixels_by_lightness(dlg.btn_help.icon(), min_lightness=200), 0)
                self.assertGreater(
                    count_pixels_by_lightness(dlg.sidebar.button(1).icon(), min_lightness=200),
                    0,
                )

    def test_no_orphan_window_flash_during_init(self) -> None:
        """설정 창 생성 중 부모 없는 임시 최상위 위젯이 Show 깜박임을 유발하지 않음을 검증"""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = os.path.join(tmpdir, DATA_DIR_NAME, CONFIG_FILENAME)
            rootdir_path = os.path.join(tmpdir, DATA_DIR_NAME, ROOTDIR_FILENAME)
            flash_events: list[tuple[str, str, str]] = []

            class _WindowFlashWatcher(QObject):
                def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
                    if (
                        isinstance(a0, QWidget)
                        and a0.isWindow()
                        and a1 is not None
                        and a1.type() in (QEvent.Type.Show, QEvent.Type.WinIdChange)
                    ):
                        flash_events.append((a1.type().name, type(a0).__name__, a0.objectName()))
                    return False

            watcher = _WindowFlashWatcher()
            _APP.installEventFilter(watcher)
            try:
                with (
                    patch("src.core.settings.app_state.get_state_path", return_value=state_path),
                    patch("src.core.paths.get_rootdir_path", return_value=rootdir_path),
                ):
                    dlg = SettingsDialog(current_root_dir=tmpdir)
                    self.addCleanup(dlg.close)
                    self.assertEqual(flash_events, [])
            finally:
                _APP.removeEventFilter(watcher)

    def test_dialog_buttons_do_not_take_enter_as_default(self) -> None:
        """입력칸에서 Enter를 눌러도 전체 초기화 등 버튼이 기본 버튼으로 눌리지 않도록 자동 기본 설정이 꺼져 있음"""
        dialog = self._read_only_dialog()
        buttons = dialog.findChildren(QPushButton)
        self.assertTrue(buttons)
        for button in buttons:
            self.assertFalse(button.autoDefault(), button.toolTip())
            self.assertFalse(button.isDefault(), button.toolTip())

    def test_search_jump_and_clear_keep_page_rows_and_scroll(self) -> None:
        """검색, 결과 이동, 검색 해제, 범주 복귀가 페이지와 행, 스크롤 위치를 기준대로 유지하는지 검증"""
        dialog, _root, _state_path = self._isolated_dialog()
        dialog.show()
        dialog.resize(460, 420)
        _APP.processEvents()
        dialog.set_active_tab(SettingsDialog.TAB_CRITERIA)
        _APP.processEvents()

        dialog.search_edit.setText("VMAF")
        _APP.processEvents()
        self.assertEqual(dialog.tab_widget.currentIndex(), SettingsDialog.TAB_RESOLUTION)
        advanced = _section_of(dialog, "analysis.encode.roundtrip_vmaf_threshold")
        self.assertTrue(advanced.is_expanded())
        result_texts = [button.text() for button in dialog.results_view.findChildren(QPushButton)]
        self.assertEqual(
            result_texts,
            ["축소 후보 VMAF 기준  (해상도 및 분석)", "축소 후보 SSIM 기준  (해상도 및 분석)"],
        )

        next(
            button
            for button in dialog.results_view.findChildren(QPushButton)
            if button.text().startswith("축소 후보 SSIM 기준")
        ).click()
        _APP.processEvents()
        self.assertEqual(dialog.tab_widget.currentIndex(), SettingsDialog.TAB_RESOLUTION)

        dialog.search_edit.clear()
        _APP.processEvents()
        self.assertEqual(dialog.tab_widget.currentIndex(), SettingsDialog.TAB_RESOLUTION)
        self.assertFalse(advanced.is_expanded())
        self.assertFalse(_row(dialog, "analysis.encode.roundtrip_vmaf_threshold").isHidden())
        resolution_bar = _page_scroll(dialog, SettingsDialog.TAB_RESOLUTION).verticalScrollBar()
        assert resolution_bar is not None
        self.assertGreater(resolution_bar.maximum(), 0)
        resolution_bar.setValue(200)

        dialog.set_active_tab(SettingsDialog.TAB_GENERAL)
        dialog.set_active_tab(SettingsDialog.TAB_RESOLUTION)
        self.assertEqual(dialog.tab_widget.currentIndex(), SettingsDialog.TAB_RESOLUTION)
        self.assertEqual(resolution_bar.value(), 200)

    def test_root_sync_reload_and_reset_keep_emit_and_persist_counts(self) -> None:
        """작업 폴더 동기화와 상태 reload가 신호, 저장을 내지 않고 사용자 입력과 초기화만 내는지 검증"""
        dialog, root, _state_path = self._isolated_dialog()
        dir_a = os.path.join(root, "a")
        dir_b = os.path.join(root, "b")
        os.makedirs(dir_a, exist_ok=True)
        os.makedirs(dir_b, exist_ok=True)
        applied: list[tuple[ClassifierConfig, str]] = []
        reset_confirmed: list[bool] = []
        reset_events: list[AppState] = []
        dialog.settings_applied.connect(lambda cfg, path: applied.append((cfg, path)))
        dialog.settings_reset_confirmed.connect(lambda: reset_confirmed.append(True))
        dialog.settings_reset.connect(reset_events.append)

        with patch("src.gui.settings.settings_dialog.save_app_state", wraps=save_app_state) as persist:
            dialog.sync_root_dir(root)
            dialog.sync_root_dir(dir_a)
            self.assertEqual(dialog.edit_root_dir.text(), dir_a)
            self.assertEqual(applied, [])
            self.assertEqual(persist.call_count, 0)

            dialog.reload_state(
                dialog._cfg,
                dir_b,
                None,
                active_tab=SettingsDialog.TAB_GENERAL,
                busy=True,
            )
            self.assertEqual(dialog.edit_root_dir.text(), dir_b)
            self.assertFalse(dialog.criteria_panel.spin_over_ratio.isEnabled())
            self.assertFalse(dialog.btn_reset_defaults.isEnabled())
            self.assertEqual(applied, [])
            self.assertEqual(persist.call_count, 0)

            dialog.set_busy(False)
            self.assertTrue(dialog.btn_reset_defaults.isEnabled())
            dialog.edit_root_dir.setText(dir_a)
            self.assertEqual(len(applied), 1)
            self.assertEqual(applied[0][1], dir_a)
            self.assertEqual(persist.call_count, 1)

            with patch.object(
                QMessageBox,
                "question",
                return_value=QMessageBox.StandardButton.Yes,
            ):
                dialog.btn_reset_defaults.click()

        self.assertEqual(reset_confirmed, [True])
        self.assertEqual(len(reset_events), 1)
        self.assertEqual(len(applied), 1)
        self.assertEqual(persist.call_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

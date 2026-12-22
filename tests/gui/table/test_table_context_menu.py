"""테이블 헤더, 행 컨텍스트 메뉴의 항목 구성과 호스트 호출, FFmpeg 명령 복사 동작 검증"""

import os
import unittest
from collections.abc import Callable
from typing import cast
from unittest.mock import patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

from src.core.config import ClassifierConfig
from src.core.models import VideoEvaluation
from src.core.settings.shortcuts import (
    DEFAULT_SHORTCUTS,
    RESET_COLUMN_PRESET_DESCRIPTION,
    RESET_COLUMN_PRESET_TEXT,
    RESET_COLUMNS_DESCRIPTION,
    RESET_COLUMNS_TEXT,
    RESET_SORT_DESCRIPTION,
)
from src.core.smart_action import SmartAction
from src.gui.constants import (
    COLUMN_PRESETS,
    PRESET_ALL,
    PRESET_DEFAULT,
    PRESET_ENCODE,
    PRESET_QUALITY,
    PRESET_SPECS,
    PRESET_STRUCTURE,
    preset_tooltip,
)
from src.gui.menus.manual_target_menu import (
    ENCODE_DESIGNATION_LABEL,
    ENCODE_EXCLUDE_LABEL,
    MANUAL_TARGET_BUSY_TIP,
    MANUAL_TARGET_CLEAR_ALL_LABEL,
    MANUAL_TARGET_CLEAR_ALL_TIP,
    MANUAL_TARGET_MENU_TIP,
    MANUAL_TARGET_MENU_TITLE,
    fill_manual_target_menu,
)
from src.gui.menus.scale_algorithm_menu import (
    SCALE_ALGORITHM_MENU_TIP,
    SCALE_ALGORITHM_MENU_TITLE,
    fill_scale_algorithm_menu,
)
from src.gui.styles.palettes import LIGHT_PALETTE
from src.gui.styles.stylesheet import build_stylesheet
from src.gui.table.column_filter_popover import ColumnFilterPopover
from src.gui.table.column_filters import ColumnFilterRule
from src.gui.table.column_history import COLUMN_PRESET_HISTORY_LABEL
from src.gui.table.column_presets import (
    PRESET_COL_ORDERS,
    hidden_columns_for_preset,
)
from src.gui.table.filter_header_view import FilterHeaderView
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_clear_all_hook import clear_all_hook_of
from src.gui.table.table_context_menu import (
    COPIED_NOTICE,
    NO_COMMAND_NOTICE,
    add_menu_action,
    apply_scale_algorithm,
    copy_ffmpeg_commands,
    planned_command_lines,
    set_busy_provider,
    set_column_preset_applier,
    set_column_preset_provider,
    set_column_preset_reset_applier,
    set_column_reset_applier,
    set_row_compare_opener,
    set_row_frame_analysis_opener,
    set_scale_algorithm_applier,
    show_header_context_menu,
    show_row_context_menu,
)
from src.gui.table.table_model import VideoTableModel
from src.gui.table.table_tooltips import set_scale_override_provider
from tests._factories import make_eval, make_video
from tests._gui_helpers import GuiTestCase, isolate_clipboard
from tests._gui_window_base import GuiWindowTestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = QApplication.instance() or QApplication([])

_CODEC = VideoTableModel.COL_CODEC


class _Footer:
    """하단 상태 줄 호출을 기록하는 가짜 바"""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def set_status_text(self, text: str, tooltip: str = "") -> None:
        self.texts.append(text)


class _TopLevelWindow(QWidget):
    """상태 줄을 가진 최상위 창 대역"""

    def __init__(self, footer: _Footer) -> None:
        super().__init__()
        self.footer_bar = footer


class _Model:
    """영상별 명령줄을 돌려주는 가짜 표 모델"""

    def __init__(self, lines: dict[str, str | None]) -> None:
        self._lines = lines

    def planned_command_line(self, ev: VideoEvaluation) -> str | None:
        return self._lines.get(ev.video.filename)


class _Window:
    """상태 줄만 갖는 창 대역"""

    def __init__(self, footer: _Footer | None) -> None:
        if footer is not None:
            self.footer_bar = footer


class _ChildWidget:
    """상태 줄을 직접 갖지 않고 최상위 창만 가지는 자식 위젯 대역"""

    def __init__(self, window: _Window) -> None:
        self._window = window

    def window(self) -> _Window:
        return self._window


_COPY_TARGET = make_eval(make_video(filename="a.mp4"))
_COPY_KEPT = make_eval(make_video(filename="b.mp4"))


class _Host(QWidget):
    """TableContextHost 프로토콜을 만족하며 호출을 기록하는 테스트용 호스트"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.table_model = VideoTableModel(config=ClassifierConfig())
        self.proxy_model = VideoSortFilterProxyModel()
        self.proxy_model.setSourceModel(self.table_model)
        self.filter_header = FilterHeaderView()
        self.filter_header.setModel(self.proxy_model)
        self.filter_header.show()
        self.hidden: set[int] = set()
        self.calls: list[tuple[str, object]] = []
        self.viewport_widget = QWidget()
        # - 직접 지정 모두 해제 배관은 표 뷰 밖에 있으므로 테스트 호스트가 직접 등록
        clear_all_hook_of(self).set_handler(
            lambda: self.calls.append(("clear_all", None))
        )

    def isColumnHidden(self, column: int, /) -> bool:
        return column in self.hidden

    def setColumnHidden(self, column: int, hide: bool, /) -> None:
        self.calls.append(("hide", (column, hide)))
        (self.hidden.add if hide else self.hidden.discard)(column)

    def open_column_filter_popover(self, col: int, anchor_global: QPoint | None = None) -> ColumnFilterPopover | None:
        self.calls.append(("popover", col))
        return None

    def reset_table_sort(self) -> None:
        self.calls.append(("reset_sort", None))

    def reset_columns(self) -> None:
        self.calls.append(("reset_columns", None))

    def play_selected(self, evals: list[VideoEvaluation] | None = None) -> int:
        self.calls.append(("play", evals))
        return 0

    def reveal_selected(self, target: VideoEvaluation | None = None) -> bool:
        self.calls.append(("reveal", target))
        return True

    def copy_selected_names(self, evals: list[VideoEvaluation] | None = None) -> int:
        self.calls.append(("names", evals))
        return 0

    def copy_selected_paths(self, evals: list[VideoEvaluation] | None = None) -> int:
        self.calls.append(("paths", evals))
        return 0

    def remove_selected_from_exceptions(self, evals: list[VideoEvaluation] | None = None) -> int:
        self.calls.append(("remove_exc", evals))
        return 0

    def set_manual_target_for(self, evals: list[VideoEvaluation] | None = None, value: str | None = None) -> int:
        self.calls.append(("manual", (evals, value)))
        return 0

    def viewport(self) -> QWidget | None:
        return self.viewport_widget


_LIVE_MENUS: list[QMenu] = []


def _capture_menu(show: Callable[[], None]) -> QMenu:
    """메뉴 실행(exec)을 가로채 표시된 메뉴를 반환

    부모 없는 메뉴가 반환 직후 해제되지 않도록 다음 캡처 전까지 참조를 유지
    """
    captured: list[QMenu] = []
    with patch.object(QMenu, "exec", new=lambda menu, *_a: captured.append(menu)):
        show()
    assert len(captured) == 1
    _LIVE_MENUS.append(captured[0])
    return captured[0]


def _actions_by_text(menu: QMenu) -> dict[str, QAction]:
    """메뉴의 구분선 밖 항목을 텍스트 기준 사전으로 반환"""
    return {action.text(): action for action in menu.actions() if not action.isSeparator()}


def _capture(show: Callable[[], None]) -> dict[str, QAction]:
    """메뉴 실행(exec)을 가로채 표시된 항목을 텍스트 기준 사전으로 반환"""
    return _actions_by_text(_capture_menu(show))


def _menu_structure(menu: QMenu) -> list[str]:
    """구분선을 `---`로 바꾼 메뉴 항목 순서 목록"""
    return ["---" if action.isSeparator() else action.text() for action in menu.actions()]


def _submenu_actions(actions: dict[str, QAction], title: str) -> tuple[QMenu, dict[str, QAction]]:
    """하위 메뉴와 그 항목 텍스트 기준 사전 반환"""
    submenu = actions[title].menu()
    assert submenu is not None
    return submenu, {
        action.text(): action for action in submenu.actions() if not action.isSeparator()
    }


class TestHeaderContextMenu(GuiTestCase):
    """헤더 우클릭 메뉴의 항목 순서, 열 표시와 열 프리셋 하위 메뉴, 복원 항목을 검증"""

    def setUp(self) -> None:
        """2500px 폭 헤더와 코덱 열 위 클릭 좌표를 준비"""
        self.host = _Host()
        self.addCleanup(self.host.filter_header.close)
        self.addCleanup(set_column_preset_applier, None)
        self.addCleanup(set_column_preset_provider, None)
        self.addCleanup(set_column_preset_reset_applier, None)
        self.addCleanup(set_column_reset_applier, None)
        set_column_preset_applier(None)
        set_column_preset_provider(None)
        set_column_preset_reset_applier(None)
        set_column_reset_applier(None)
        self.host.filter_header.resize(2500, 30)
        _APP.processEvents()
        header = self.host.filter_header
        self.codec_pos = QPoint(header.sectionViewportPosition(_CODEC) + 5, 5)

    def _header_menu(self, pos: QPoint | None = None) -> dict[str, QAction]:
        return _capture(lambda: show_header_context_menu(self.host, pos or self.codec_pos))

    def test_menu_structure_matches_column_click_blank_area_and_filter_states(self) -> None:
        """열 클릭, 필터 적용, 빈 영역 클릭 상태의 메뉴 항목과 구분선 순서를 검증"""
        title = VideoTableModel.MENU_HEADERS[_CODEC]
        self._header_menu()
        self.assertEqual(
            _menu_structure(_LIVE_MENUS[-1]),
            [
                f"'{title}' 열 필터...",
                "---",
                "열 표시",
                "열 프리셋",
                "---",
                "정렬 초기화",
                RESET_COLUMNS_TEXT,
            ],
        )

        self.host.proxy_model.set_column_filter(
            _CODEC, ColumnFilterRule(selected_values=frozenset({"h264"}))
        )
        self._header_menu()
        self.assertEqual(
            _menu_structure(_LIVE_MENUS[-1]),
            [
                f"'{title}' 열 필터...",
                f"'{title}' 열 필터 해제",
                "모든 열 필터 초기화",
                "---",
                "열 표시",
                "열 프리셋",
                "---",
                "정렬 초기화",
                RESET_COLUMNS_TEXT,
            ],
        )

        other_col = VideoTableModel.COL_SIZE
        self.host.proxy_model.clear_column_filter(_CODEC)
        self.host.proxy_model.set_column_filter(
            other_col, ColumnFilterRule(selected_values=frozenset({"1"}))
        )
        self._header_menu()
        self.assertEqual(
            _menu_structure(_LIVE_MENUS[-1]),
            [
                f"'{title}' 열 필터...",
                "모든 열 필터 초기화",
                "---",
                "열 표시",
                "열 프리셋",
                "---",
                "정렬 초기화",
                RESET_COLUMNS_TEXT,
            ],
        )

        self._header_menu(QPoint(5000, 5))
        self.assertEqual(
            _menu_structure(_LIVE_MENUS[-1]),
            ["열 표시", "열 프리셋", "---", "정렬 초기화", RESET_COLUMNS_TEXT],
        )

    def test_filter_entry_targets_clicked_column_and_clear_entries_need_active_filters(self) -> None:
        """클릭한 열의 필터 항목이 호스트 팝오버를 열고, 해제 항목은 필터가 있을 때만 나타남을 검증"""
        title = VideoTableModel.MENU_HEADERS[_CODEC]
        actions = self._header_menu()
        self.assertNotIn(f"'{title}' 열 필터 해제", actions)
        self.assertNotIn("모든 열 필터 초기화", actions)
        actions[f"'{title}' 열 필터..."].trigger()
        self.assertEqual(self.host.calls, [("popover", _CODEC)])

        self.host.proxy_model.set_column_filter(_CODEC, ColumnFilterRule(selected_values=frozenset({"h264"})))
        actions = self._header_menu()
        actions[f"'{title}' 열 필터 해제"].trigger()
        self.assertIsNone(self.host.proxy_model.get_column_filter(_CODEC))

        self.host.proxy_model.set_column_filter(_CODEC, ColumnFilterRule(selected_values=frozenset({"h264"})))
        self._header_menu()["모든 열 필터 초기화"].trigger()
        self.assertEqual(self.host.proxy_model.active_column_filter_count(), 0)

    def test_first_column_click_still_offers_its_filter(self) -> None:
        """첫 번째 열(이름)을 클릭해도 해당 열 필터 항목이 나옴을 검증"""
        actions = self._header_menu(QPoint(5, 5))
        self.assertIn(f"'{VideoTableModel.MENU_HEADERS[0]}' 열 필터...", actions)

    def test_click_outside_any_column_omits_filter_entries(self) -> None:
        """열 밖을 클릭하면 필터 항목과 앞 구분선 없이 하위 메뉴와 복원 항목만 나옴을 검증"""
        actions = self._header_menu(QPoint(5000, 5))
        self.assertFalse([text for text in actions if "열 필터" in text])
        self.assertIn("열 표시", actions)
        self.assertIn("정렬 초기화", actions)

    def test_columns_submenu_lists_current_order_and_toggles_like_flat_item(self) -> None:
        """열 표시 하위 메뉴가 현재 열 순서를 따르고, 이름과 마지막 표시 열을 잠그며 토글을 전달함을 검증"""
        header = self.host.filter_header
        header.moveSection(header.visualIndex(_CODEC), 0)
        actions = self._header_menu()
        _columns_menu, columns = _submenu_actions(actions, "열 표시")
        expected = [
            VideoTableModel.MENU_HEADERS[header.logicalIndex(index)]
            for index in range(header.count())
        ]
        self.assertEqual(list(columns), expected)
        self.assertEqual(set(columns), set(VideoTableModel.MENU_HEADERS))
        self.assertEqual(expected[0], VideoTableModel.MENU_HEADERS[_CODEC])

        name_action = columns[VideoTableModel.MENU_HEADERS[VideoTableModel.COL_NAME]]
        codec_action = columns[VideoTableModel.MENU_HEADERS[_CODEC]]
        self.assertTrue(name_action.isChecked())
        self.assertFalse(name_action.isEnabled())
        self.assertTrue(codec_action.isCheckable())
        self.assertTrue(codec_action.isChecked())
        self.assertTrue(codec_action.isEnabled())

        codec_action.trigger()
        self.assertEqual(self.host.calls[-1], ("hide", (_CODEC, True)))
        _columns_menu, columns = _submenu_actions(self._header_menu(), "열 표시")
        self.assertFalse(columns[VideoTableModel.MENU_HEADERS[_CODEC]].isChecked())
        columns[VideoTableModel.MENU_HEADERS[_CODEC]].trigger()
        self.assertEqual(self.host.calls[-1], ("hide", (_CODEC, False)))

        self.host.hidden = {col for col in range(len(VideoTableModel.MENU_HEADERS)) if col != _CODEC}
        _columns_menu, columns = _submenu_actions(self._header_menu(), "열 표시")
        only_visible = columns[VideoTableModel.MENU_HEADERS[_CODEC]]
        self.assertTrue(only_visible.isChecked())
        self.assertFalse(only_visible.isEnabled())

    def test_preset_submenu_lists_presets_checks_active_and_applies_via_hook(self) -> None:
        """열 프리셋 하위 메뉴가 라디오 항목으로 모든 프리셋을 나열하고 활성 프리셋을 체크하며 적용을 연결함을 검증"""
        active = PRESET_DEFAULT
        set_column_preset_provider(lambda: active)
        applied: list[str] = []
        set_column_preset_applier(applied.append)

        actions = self._header_menu()
        preset_menu, presets = _submenu_actions(actions, "열 프리셋")
        self.assertEqual(
            [label for label in presets if label != RESET_COLUMN_PRESET_TEXT],
            list(COLUMN_PRESETS.values()),
        )
        self.assertIn(COLUMN_PRESETS[PRESET_STRUCTURE], presets)
        self.assertEqual(
            _menu_structure(preset_menu)[-2:],
            ["---", RESET_COLUMN_PRESET_TEXT],
        )
        for label, preset_action in presets.items():
            if label == RESET_COLUMN_PRESET_TEXT:
                continue
            self.assertTrue(preset_action.isCheckable())
            group = preset_action.actionGroup()
            self.assertIsNotNone(group)
            assert group is not None
            self.assertTrue(group.isExclusive())
        checked = [
            label
            for label, action in presets.items()
            if action.isChecked()
        ]
        self.assertEqual(checked, [COLUMN_PRESETS[PRESET_DEFAULT]])

        active = PRESET_ALL
        _preset_menu, presets = _submenu_actions(self._header_menu(), "열 프리셋")
        checked = [
            label
            for label, action in presets.items()
            if action.isChecked()
        ]
        self.assertEqual(checked, [COLUMN_PRESETS[PRESET_ALL]])

        self.host.hidden = set(hidden_columns_for_preset(PRESET_DEFAULT))
        self.host.hidden.discard(VideoTableModel.COL_ROTATE)
        _preset_menu, presets = _submenu_actions(self._header_menu(), "열 프리셋")
        checked = [
            label
            for label, action in presets.items()
            if action.isChecked()
        ]
        self.assertEqual(checked, [COLUMN_PRESETS[PRESET_ALL]])

        presets[COLUMN_PRESETS[PRESET_SPECS]].trigger()
        self.assertEqual(applied, [PRESET_SPECS])

    def test_columns_submenu_scrolls_with_sixty_columns_while_top_menu_height_is_fixed(self) -> None:
        """열이 60개여도 열 표시 하위 메뉴만 스크롤되고 상위 메뉴 높이는 열 수와 무관함을 검증"""
        self._header_menu(QPoint(5000, 5))
        fixed_height = _LIVE_MENUS[-1].sizeHint().height()
        self.assertEqual(len(_LIVE_MENUS[-1].actions()), 5)

        fake_titles = [f"가짜 열 {index}" for index in range(60)]
        with (
            patch.object(VideoTableModel, "HEADERS", list(fake_titles)),
            patch.object(VideoTableModel, "MENU_HEADERS", list(fake_titles)),
        ):
            host = _Host()
            self.addCleanup(host.filter_header.close)
            host.filter_header.resize(2500, 30)
            _APP.processEvents()
            actions = _capture(lambda: show_header_context_menu(host, QPoint(-5, 5)))
            top_menu = _LIVE_MENUS[-1]
            columns_menu, columns = _submenu_actions(actions, "열 표시")
            self.assertEqual(len(columns), 60)
            self.assertEqual(list(columns), fake_titles)
            screen = columns_menu.screen()
            assert screen is not None
            self.assertLessEqual(
                columns_menu.maximumHeight(), screen.availableGeometry().height()
            )
            self.assertEqual(len(top_menu.actions()), 5)
            self.assertEqual(top_menu.sizeHint().height(), fixed_height)

    def test_columns_submenu_stays_single_column_with_the_app_stylesheet(self) -> None:
        """앱 전체 스타일시트가 적용되어도 화면 높이를 넘는 열 표시 하위 메뉴가 여러 열로 쪼개지지 않고 한 열로 펼쳐짐을 검증"""
        app = QApplication.instance()
        assert isinstance(app, QApplication)
        old_sheet = app.styleSheet()
        self.addCleanup(app.setStyleSheet, old_sheet)
        app.setStyleSheet(build_stylesheet(LIGHT_PALETTE))

        fake_titles = [f"가짜 열 {index}" for index in range(60)]
        with (
            patch.object(VideoTableModel, "HEADERS", list(fake_titles)),
            patch.object(VideoTableModel, "MENU_HEADERS", list(fake_titles)),
        ):
            host = _Host()
            self.addCleanup(host.filter_header.close)
            host.filter_header.resize(2500, 30)
            _APP.processEvents()
            actions = _capture(lambda: show_header_context_menu(host, QPoint(-5, 5)))
            columns_menu, columns = _submenu_actions(actions, "열 표시")
            self.assertEqual(len(columns), 60)
            self.addCleanup(columns_menu.close)
            columns_menu.popup(QPoint(10, 10))
            _APP.processEvents()

            screen = columns_menu.screen()
            assert screen is not None
            screen_height = screen.availableGeometry().height()
            geometries = [
                columns_menu.actionGeometry(action)
                for action in columns_menu.actions()
                if not action.isSeparator()
            ]
            self.assertEqual(len(geometries), 60)
            self.assertGreater(sum(geometry.height() for geometry in geometries), screen_height)
            self.assertEqual(
                len({geometry.x() for geometry in geometries}),
                1,
            )

    def test_header_menu_and_submenus_show_tooltips_with_header_and_reset_texts(self) -> None:
        """헤더 메뉴와 하위 메뉴가 툴팁을 표시하고 열 항목, 프리셋, 복원 항목의 설명을 채우는지 검증"""
        actions = self._header_menu()
        menu = _LIVE_MENUS[-1]
        self.assertTrue(menu.toolTipsVisible())
        columns_menu, columns = _submenu_actions(actions, "열 표시")
        self.assertTrue(columns_menu.toolTipsVisible())
        preset_menu, presets = _submenu_actions(actions, "열 프리셋")
        self.assertTrue(preset_menu.toolTipsVisible())

        for col in range(self.host.table_model.columnCount()):
            title = VideoTableModel.MENU_HEADERS[col]
            expected = self.host.table_model.headerData(
                col, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole
            )
            act = columns[title]
            self.assertEqual(act.toolTip(), expected)
            self.assertEqual(act.statusTip(), expected)
        for preset_key, label in COLUMN_PRESETS.items():
            tip = preset_tooltip(preset_key)
            self.assertEqual(presets[label].toolTip(), tip)
            self.assertEqual(presets[label].statusTip(), tip)
        self.assertEqual(presets[RESET_COLUMN_PRESET_TEXT].toolTip(), RESET_COLUMN_PRESET_DESCRIPTION)
        self.assertEqual(actions["정렬 초기화"].statusTip(), RESET_SORT_DESCRIPTION)
        self.assertEqual(actions[RESET_COLUMNS_TEXT].statusTip(), RESET_COLUMNS_DESCRIPTION)

        title = VideoTableModel.MENU_HEADERS[_CODEC]
        filter_action = actions[f"'{title}' 열 필터..."]
        self.assertEqual(filter_action.statusTip(), "")
        self.assertEqual(filter_action.toolTip(), f"'{title}' 열 필터")

    def test_reset_sort_is_enabled_only_when_sorted_and_reset_columns_always(self) -> None:
        """정렬 복원은 정렬 상태가 있을 때만 활성화되고, 열 구성 복원은 항상 호출 가능함을 검증"""
        actions = self._header_menu()
        self.assertFalse(actions["정렬 초기화"].isEnabled())
        self.host.proxy_model.sort(VideoTableModel.COL_SIZE, Qt.SortOrder.DescendingOrder)
        actions = self._header_menu()
        self.assertTrue(actions["정렬 초기화"].isEnabled())

        resets: list[bool] = []
        set_column_reset_applier(lambda: resets.append(True))
        actions["정렬 초기화"].trigger()
        actions[RESET_COLUMNS_TEXT].trigger()
        self.assertEqual(self.host.calls, [("reset_sort", None)])
        self.assertEqual(resets, [True])

    def test_header_menu_uses_the_same_palette_for_the_preset_reset_entry(self) -> None:
        """헤더 메뉴는 활성 팔레트를 한 번만 읽어 프리셋 복원 항목 아이콘에도 넘김"""
        from src.gui.table import table_context_menu

        with (
            patch.object(table_context_menu, "get_active_palette", return_value=LIGHT_PALETTE) as palette,
            patch.object(
                table_context_menu, "get_icon", wraps=table_context_menu.get_icon
            ) as get_icon,
        ):
            actions = self._header_menu()
        self.assertEqual(palette.call_count, 1)
        _preset_menu, presets = _submenu_actions(actions, "열 프리셋")
        self.assertFalse(presets[RESET_COLUMN_PRESET_TEXT].icon().isNull())
        self.assertTrue(get_icon.call_args_list)
        for call in get_icon.call_args_list:
            self.assertIs(call.kwargs.get("palette"), LIGHT_PALETTE)

    def test_reset_columns_entry_has_an_icon_like_the_view_menu(self) -> None:
        """열 구성 복원 항목이 보기 메뉴와 같은 복원 아이콘을 가지는지 검증"""
        action = self._header_menu()[RESET_COLUMNS_TEXT]
        self.assertFalse(action.icon().isNull())

    def test_unregistered_preset_applier_ignores_the_choice(self) -> None:
        """열 프리셋 적용 함수를 등록하기 전에는 항목을 눌러도 아무 일도 없음"""
        actions = self._header_menu()
        _preset_menu, presets = _submenu_actions(actions, "열 프리셋")
        self.assertFalse(any(action.isChecked() for action in presets.values()))
        presets[COLUMN_PRESETS[PRESET_SPECS]].trigger()


class TestHeaderPresetMenuWithWindow(GuiWindowTestCase):
    """실제 메인 창에서 헤더 우클릭 열 프리셋이 보기 메뉴와 같은 경로와 결과를 쓰는지 검증"""

    def test_header_preset_apply_matches_view_menu_and_uses_shared_path(self) -> None:
        """헤더 우클릭 열 프리셋 적용이 보기 메뉴 조율자 경로를 불러 같은 배치를 만듦을 검증"""
        mw, _dir_a, _dir_b = self._menu_window()
        view = mw.table_view

        def snapshot() -> tuple[list[int], frozenset[int], str, str]:
            header = view.filter_header
            order = [header.logicalIndex(index) for index in range(header.count())]
            hidden = frozenset(
                col
                for col in range(view.table_model.columnCount())
                if view.isColumnHidden(col)
            )
            return (
                order,
                hidden,
                mw.filter_bar.btn_column_preset.text(),
                mw._app_state.ui.layout.column_preset,
            )

        menu = _capture_menu(
            lambda: show_header_context_menu(view, QPoint(10000, 5))
        )
        actions = _actions_by_text(menu)
        _preset_menu, presets = _submenu_actions(actions, "열 프리셋")
        presets[COLUMN_PRESETS[PRESET_SPECS]].trigger()
        header_snapshot = snapshot()
        self.assertEqual(
            header_snapshot[0], list(PRESET_COL_ORDERS[PRESET_SPECS])
        )
        self.assertEqual(
            header_snapshot[1], frozenset(hidden_columns_for_preset(PRESET_SPECS))
        )
        self.assertEqual(header_snapshot[2], f"열: {COLUMN_PRESETS[PRESET_SPECS]}")
        self.assertEqual(header_snapshot[3], PRESET_SPECS)
        self.assertEqual(
            mw.menu.act_undo.text(), f"되돌리기 ({COLUMN_PRESET_HISTORY_LABEL})"
        )

        mw.table_display.apply_preset(PRESET_DEFAULT)
        mw.menu._preset_actions[PRESET_SPECS].trigger()
        self.assertEqual(snapshot(), header_snapshot)

    def test_header_reset_columns_switches_to_default_without_saving_encode_layout(self) -> None:
        """인코딩 프리셋에서 헤더 메뉴 기본 열 복원을 누르면 기본 프리셋으로 바뀌고 인코딩 배치가 저장되지 않음"""
        mw, _dir_a, _dir_b = self._menu_window()
        view = mw.table_view
        mw.table_display.apply_preset(PRESET_ENCODE)
        self.assertEqual(mw._app_state.ui.layout.column_preset, PRESET_ENCODE)

        menu = _capture_menu(lambda: show_header_context_menu(view, QPoint(10000, 5)))
        _actions_by_text(menu)[RESET_COLUMNS_TEXT].trigger()

        self.assertNotIn(PRESET_ENCODE, mw._app_state.ui.layout.column_preset_layouts)
        self.assertEqual(mw._app_state.ui.layout.column_preset, PRESET_DEFAULT)
        self.assertEqual(
            mw.filter_bar.btn_column_preset.text(),
            f"열: {COLUMN_PRESETS[PRESET_DEFAULT]}",
        )

        mw.table_display.apply_preset(PRESET_ENCODE)
        header = view.filter_header
        self.assertEqual(
            [header.logicalIndex(index) for index in range(header.count())],
            list(PRESET_COL_ORDERS[PRESET_ENCODE]),
        )
        self.assertEqual(
            frozenset(
                col for col in range(view.table_model.columnCount()) if view.isColumnHidden(col)
            ),
            frozenset(hidden_columns_for_preset(PRESET_ENCODE)),
        )

    def test_header_reset_preset_entry_follows_layout_and_restores_the_preset_default(self) -> None:
        """헤더 메뉴 프리셋 기본 배치 복원 항목이 기본 배치일 때 비활성이고, 편집 뒤 활성화되어 되돌리는지 검증"""
        mw, _dir_a, _dir_b = self._menu_window()
        view = mw.table_view
        mw.table_display.apply_preset(PRESET_QUALITY)

        def reset_entry() -> QAction:
            menu = _capture_menu(
                lambda: show_header_context_menu(view, QPoint(10000, 5))
            )
            _preset_menu, presets = _submenu_actions(_actions_by_text(menu), "열 프리셋")
            return presets[RESET_COLUMN_PRESET_TEXT]

        action = reset_entry()
        self.assertFalse(action.isEnabled())
        self.assertEqual(action.toolTip(), RESET_COLUMN_PRESET_DESCRIPTION)
        self.assertEqual(action.statusTip(), RESET_COLUMN_PRESET_DESCRIPTION)

        header = view.filter_header
        header.layout_edit_started.emit()
        header.moveSection(header.visualIndex(VideoTableModel.COL_REASON), 1)
        header.layout_edit_finished.emit()
        self.assertIn(PRESET_QUALITY, mw._app_state.ui.layout.column_preset_layouts)

        action = reset_entry()
        self.assertTrue(action.isEnabled())
        action.trigger()
        self.assertEqual(
            [header.logicalIndex(index) for index in range(header.count())],
            list(PRESET_COL_ORDERS[PRESET_QUALITY]),
        )
        self.assertNotIn(PRESET_QUALITY, mw._app_state.ui.layout.column_preset_layouts)
        self.assertFalse(reset_entry().isEnabled())

    def test_header_preset_check_follows_the_active_preset_after_edits_and_switches(self) -> None:
        """헤더 메뉴 열 프리셋 체크가 열 숨김 변경과 프리셋 전환 뒤에도 활성 프리셋을 따름을 검증"""
        mw, _dir_a, _dir_b = self._menu_window()
        view = mw.table_view

        def checked_presets() -> list[str]:
            menu = _capture_menu(
                lambda: show_header_context_menu(view, QPoint(10000, 5))
            )
            _preset_menu, presets = _submenu_actions(_actions_by_text(menu), "열 프리셋")
            return [
                label
                for label, action in presets.items()
                if label != RESET_COLUMN_PRESET_TEXT and action.isChecked()
            ]

        self.assertEqual(checked_presets(), [COLUMN_PRESETS[PRESET_DEFAULT]])
        menu = _capture_menu(
            lambda: show_header_context_menu(view, QPoint(10000, 5))
        )
        _columns_menu, columns = _submenu_actions(_actions_by_text(menu), "열 표시")
        columns[VideoTableModel.MENU_HEADERS[VideoTableModel.COL_CODEC]].trigger()
        self.assertTrue(view.isColumnHidden(VideoTableModel.COL_CODEC))
        self.assertEqual(checked_presets(), [COLUMN_PRESETS[PRESET_DEFAULT]])

        mw.table_display.apply_preset(PRESET_SPECS)
        self.assertEqual(checked_presets(), [COLUMN_PRESETS[PRESET_SPECS]])
        mw.table_display.apply_preset(PRESET_DEFAULT)
        self.assertEqual(checked_presets(), [COLUMN_PRESETS[PRESET_DEFAULT]])


_FFMPEG_COPY_SINGLE = "FFmpeg 명령 복사"
_FFMPEG_COPY_MULTI = "선택한 2개 FFmpeg 명령 복사"
# - 우클릭 메뉴의 직접 지정 모두 해제 항목은 라벨 뒤에 단축키를 탭으로 붙여 표시
_CLEAR_ALL_ENTRY = f"{MANUAL_TARGET_CLEAR_ALL_LABEL}\t{DEFAULT_SHORTCUTS['manual_target.clear_all']}"


class TestRowContextMenu(GuiTestCase):
    """행 우클릭 메뉴의 단수, 복수 문구와 호스트 호출을 검증"""

    def setUp(self) -> None:
        """호스트와 클릭한 행, 다른 행 평가를 준비"""
        self.host = _Host()
        self.addCleanup(self.host.filter_header.close)
        self.addCleanup(set_row_compare_opener, None)
        set_row_compare_opener(None)
        # - 실제 클립보드를 건드리지 않도록 복사 호출만 가로챔
        self.copy_patch = patch(
            "src.gui.table.table_context_menu.copy_ffmpeg_commands", return_value=1
        )
        self.copy_mock = self.copy_patch.start()
        self.addCleanup(self.copy_patch.stop)
        self.clicked = make_eval(make_video(filename="clicked.mp4"))
        self.other = make_eval(make_video(filename="other.mp4"))

    def _row_menu(self, targets: list[VideoEvaluation], *, to_remove: list[str]) -> dict[str, QAction]:
        return _capture(lambda: show_row_context_menu(self.host, QPoint(3, 3), self.clicked, targets, to_remove))

    def test_context_menus_belong_to_the_table_top_level_window(self) -> None:
        window = QWidget()
        self.addCleanup(window.close)
        self.host.setParent(window)
        header_menu = _capture_menu(lambda: show_header_context_menu(self.host, QPoint(0, 0)))
        row_menu = _capture_menu(
            lambda: show_row_context_menu(self.host, QPoint(0, 0), self.clicked, [self.clicked], [])
        )
        self.assertIs(header_menu.parentWidget(), window)
        self.assertIs(row_menu.parentWidget(), window)

    def test_single_target_uses_singular_labels_and_forwards_calls(self) -> None:
        """대상이 1개면 단수 문구를 쓰고 각 항목이 대상 목록, 클릭한 행을 호스트에 전달함을 검증"""
        targets = [self.clicked]
        actions = self._row_menu(targets, to_remove=[])
        self.assertEqual(
            list(actions),
            [
                "선택 영상 재생",
                "전후 비교...",
                "선택 영상 화질 분석",
                "선택 영상 여백 감지",
                "탐색기에서 위치 열기",
                "선택 파일명 복사",
                "선택 전체 경로 복사",
                _FFMPEG_COPY_SINGLE,
                ENCODE_DESIGNATION_LABEL,
                ENCODE_EXCLUDE_LABEL,
                MANUAL_TARGET_MENU_TITLE,
                SCALE_ALGORITHM_MENU_TITLE,
                _CLEAR_ALL_ENTRY,
                "VR 영상으로 보호",
                "여백 잘라내기 제외",
            ],
        )
        for text, action in actions.items():
            if text not in (
                MANUAL_TARGET_MENU_TITLE,
                SCALE_ALGORITHM_MENU_TITLE,
                ENCODE_DESIGNATION_LABEL,
                ENCODE_EXCLUDE_LABEL,
            ):
                action.trigger()
        self.assertEqual(
            self.host.calls,
            [
                ("play", targets),
                ("reveal", self.clicked),
                ("names", targets),
                ("paths", targets),
                ("clear_all", None),
            ],
        )

    def test_multiple_targets_use_counts_and_removal_entry(self) -> None:
        """대상이 여러 개면 개수를 문구에 넣고, 제거할 키워드가 있을 때만 제거 항목이 나타남을 검증"""
        targets = [self.clicked, self.other]
        actions = self._row_menu(targets, to_remove=["c", "d", "e"])
        self.assertEqual(
            list(actions),
            [
                "선택한 2개 영상 재생",
                "전후 비교...",
                "선택 영상 화질 분석",
                "선택 영상 여백 감지",
                "탐색기에서 위치 열기",
                "선택한 2개 파일명 복사",
                "선택한 2개 전체 경로 복사",
                _FFMPEG_COPY_MULTI,
                "선택한 3개 항목을 예외 규칙에서 제거",
                ENCODE_DESIGNATION_LABEL,
                ENCODE_EXCLUDE_LABEL,
                MANUAL_TARGET_MENU_TITLE,
                SCALE_ALGORITHM_MENU_TITLE,
                _CLEAR_ALL_ENTRY,
                "VR 영상으로 보호",
                "여백 잘라내기 제외",
            ],
        )
        actions["선택한 3개 항목을 예외 규칙에서 제거"].trigger()
        self.assertEqual(self.host.calls, [("remove_exc", targets)])

        # - 예외 규칙이 아닌 행을 우클릭해도 추가 항목은 나오지 않고, 예외 규칙 행만 제거 항목을 받음
        not_exception = self._row_menu([self.clicked], to_remove=[])
        self.assertFalse([text for text in not_exception if "예외 규칙" in text])
        exception_row = self._row_menu([self.clicked], to_remove=["c"])
        self.assertIn("선택 항목 예외 규칙에서 제거", exception_row)
        self.assertFalse([text for text in exception_row if "추가" in text])

    def test_crop_exclusion_check_reflects_selection_and_toggles(self) -> None:
        """잘라내기 제외 체크가 선택 영상의 저장 상태를 따르고 전환을 모델에 넘기는지 검증"""
        calls: list[tuple[list[VideoEvaluation], bool]] = []
        self.host.table_model.set_frame_action_handlers(
            apply_candidates=lambda _evals: None,
            toggle_vr=lambda _evals, _protected: None,
            toggle_crop_exclusion=lambda evals, excluded: calls.append((list(evals), excluded)),
        )
        self.host.table_model.apply_frame_snapshot(crop_excluded=["clicked.mp4"])
        actions = self._row_menu([self.clicked], to_remove=[])
        self.assertTrue(actions["여백 잘라내기 제외"].isChecked())
        actions["여백 잘라내기 제외"].trigger()
        self.assertEqual(calls, [([self.clicked], False)])

        mixed = self._row_menu([self.clicked, self.other], to_remove=[])
        self.assertFalse(mixed["여백 잘라내기 제외"].isChecked())

    def test_ffmpeg_copy_entry_is_enabled_from_selection_without_planning(self) -> None:
        """메뉴를 열 때 예정 명령을 계산하지 않고 선택 상태만으로 항목을 활성화함을 검증"""
        with patch.object(
            self.host.table_model,
            "planned_command_line",
            side_effect=AssertionError("메뉴 생성 중 예정 명령을 계산하면 안 됩니다"),
        ):
            actions = self._row_menu([self.clicked, self.other], to_remove=[])
        self.assertTrue(actions[_FFMPEG_COPY_MULTI].isEnabled())
        self.copy_mock.assert_not_called()

        actions[_FFMPEG_COPY_MULTI].trigger()
        self.copy_mock.assert_called_once()

    def test_ffmpeg_copy_entry_is_disabled_without_targets(self) -> None:
        """선택 영상이 없으면 복사 항목을 비활성화함을 검증"""
        actions = self._row_menu([], to_remove=[])
        self.assertFalse(actions["선택한 0개 FFmpeg 명령 복사"].isEnabled())

    def test_row_menu_and_submenus_show_tooltips(self) -> None:
        """행 메뉴와 출력 해상도, 크기 조절 방식 하위 메뉴가 항목 툴팁을 표시하도록 설정됨을 검증"""
        actions = self._row_menu([self.clicked], to_remove=[])
        self.assertTrue(_LIVE_MENUS[-1].toolTipsVisible())
        for title in (MANUAL_TARGET_MENU_TITLE, SCALE_ALGORITHM_MENU_TITLE):
            submenu = actions[title].menu()
            assert submenu is not None
            self.assertTrue(submenu.toolTipsVisible())

    def test_every_row_menu_action_has_a_tooltip_and_status_tip(self) -> None:
        """단수, 복수 선택과 예외 규칙 제거 유무의 모든 행 메뉴 항목이 툴팁과 상태 팁을 가짐을 검증"""
        cases = (
            ([self.clicked], []),
            ([self.clicked, self.other], []),
            ([self.clicked], ["c"]),
            ([self.clicked, self.other], ["c", "d"]),
        )
        for targets, to_remove in cases:
            actions = self._row_menu(targets, to_remove=to_remove)
            self.assertTrue(actions)
            for text, action in actions.items():
                self.assertTrue(action.toolTip().strip(), text)
                self.assertEqual(action.statusTip(), action.toolTip(), text)
        single = self._row_menu([self.clicked], to_remove=[])
        self.assertIn("선택한 영상을", single["선택 영상 재생"].toolTip())
        multiple = self._row_menu([self.clicked, self.other], to_remove=[])
        self.assertIn("선택한 2개 영상", multiple["선택한 2개 영상 재생"].toolTip())
        self.assertIn("명령줄", multiple[_FFMPEG_COPY_MULTI].toolTip())

    def test_submenus_start_with_disabled_explanation_and_keep_entries(self) -> None:
        """두 하위 메뉴가 첫 줄에 비활성 설명과 구분선을 두고 뒤쪽 항목 구성은 그대로임을 검증"""
        self.addCleanup(set_scale_override_provider, None)
        set_scale_override_provider(lambda _name: None)
        targets = [self.clicked]
        actions = self._row_menu(targets, to_remove=[])
        self.assertEqual(actions[MANUAL_TARGET_MENU_TITLE].toolTip(), MANUAL_TARGET_MENU_TIP)
        self.assertEqual(actions[SCALE_ALGORITHM_MENU_TITLE].toolTip(), SCALE_ALGORITHM_MENU_TIP)
        expected_manual = QMenu()
        self.addCleanup(expected_manual.deleteLater)
        fill_manual_target_menu(
            expected_manual,
            targets,
            lambda _value: None,
            on_apply_candidates=lambda: None,
            include_encode_designation=False,
            note_encode_replacement=True,
        )
        manual_submenu = actions[MANUAL_TARGET_MENU_TITLE].menu()
        assert manual_submenu is not None
        self._assert_intro_row(manual_submenu, MANUAL_TARGET_MENU_TIP, expected_manual)
        expected_scale = QMenu()
        self.addCleanup(expected_scale.deleteLater)
        fill_scale_algorithm_menu(
            expected_scale, targets, lambda _value: None, override_of=lambda _name: None
        )
        scale_submenu = actions[SCALE_ALGORITHM_MENU_TITLE].menu()
        assert scale_submenu is not None
        self._assert_intro_row(scale_submenu, SCALE_ALGORITHM_MENU_TIP, expected_scale)

    def _assert_intro_row(self, submenu: QMenu, expected_text: str, expected_menu: QMenu) -> None:
        """하위 메뉴 첫 줄이 비활성 설명이고 둘째 줄이 구분선이며 뒤 항목이 직접 채운 메뉴와 같은지 확인"""
        actions = submenu.actions()
        self.assertEqual(actions[0].text(), expected_text)
        self.assertFalse(actions[0].isSeparator())
        self.assertFalse(actions[0].isEnabled())
        self.assertTrue(actions[1].isSeparator())
        following = [
            "---" if action.isSeparator() else action.text() for action in actions[2:]
        ]
        expected = [
            "---" if action.isSeparator() else action.text()
            for action in expected_menu.actions()
        ]
        self.assertEqual(following, expected)

    def test_designation_entries_are_disabled_with_the_busy_reason(self) -> None:
        """작업 중에는 행 우클릭 메뉴의 다섯 지정 항목과 하위 메뉴 항목이 비활성과 공용 사유를 보이는지 검증"""
        busy = True
        self.addCleanup(set_busy_provider, None)
        set_busy_provider(lambda: busy)
        actions = self._row_menu([self.clicked], to_remove=[])
        labels = (
            ENCODE_DESIGNATION_LABEL,
            ENCODE_EXCLUDE_LABEL,
            MANUAL_TARGET_MENU_TITLE,
            SCALE_ALGORITHM_MENU_TITLE,
            _CLEAR_ALL_ENTRY,
        )
        for label in labels:
            self.assertFalse(actions[label].isEnabled())
            self.assertEqual(actions[label].toolTip(), MANUAL_TARGET_BUSY_TIP)
            self.assertEqual(actions[label].statusTip(), MANUAL_TARGET_BUSY_TIP)
            self.assertNotEqual(actions[label].toolTip(), "작업 중에는 출력 해상도를 지정할 수 없습니다.")
        for title in (MANUAL_TARGET_MENU_TITLE, SCALE_ALGORITHM_MENU_TITLE):
            submenu = actions[title].menu()
            assert submenu is not None
            # - 첫 줄은 클릭되지 않는 설명 행이므로 그 뒤 실행 항목 모두를 검사
            entries = [action for action in submenu.actions() if not action.isSeparator()][1:]
            self.assertTrue(entries)
            for action in entries:
                self.assertFalse(action.isEnabled(), action.text())
                self.assertEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP, action.text())
                self.assertEqual(action.statusTip(), MANUAL_TARGET_BUSY_TIP, action.text())
        self.assertEqual(MANUAL_TARGET_BUSY_TIP, "작업 중에는 직접 지정을 변경할 수 없습니다.")
        busy = False
        actions = self._row_menu([self.clicked], to_remove=[])
        for label in labels:
            self.assertTrue(actions[label].isEnabled())
        self.assertEqual(actions[MANUAL_TARGET_MENU_TITLE].toolTip(), MANUAL_TARGET_MENU_TIP)
        self.assertNotEqual(actions[SCALE_ALGORITHM_MENU_TITLE].toolTip(), MANUAL_TARGET_BUSY_TIP)
        self.assertEqual(actions[_CLEAR_ALL_ENTRY].toolTip(), MANUAL_TARGET_CLEAR_ALL_TIP)
        for title in (MANUAL_TARGET_MENU_TITLE, SCALE_ALGORITHM_MENU_TITLE):
            submenu = actions[title].menu()
            assert submenu is not None
            entries = [action for action in submenu.actions() if not action.isSeparator()][1:]
            for action in entries:
                self.assertNotEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP, action.text())
            if title == SCALE_ALGORITHM_MENU_TITLE:
                self.assertTrue(all(action.isEnabled() for action in entries))

    def test_menu_is_not_shown_without_viewport(self) -> None:
        """뷰포트가 없으면 메뉴를 띄우지 않음을 검증"""
        self.host.viewport = lambda: None
        with patch.object(QMenu, "exec") as exec_mock:
            show_row_context_menu(self.host, QPoint(0, 0), self.clicked, [self.clicked], [])
        exec_mock.assert_not_called()


class TestRowContextMenuCopyFeedback(GuiTestCase):
    """행 우클릭 FFmpeg 명령 복사가 실제 복사 경로에서 하단 상태 줄에 결과를 알리는지 검증"""

    def setUp(self) -> None:
        """상태 줄을 가진 최상위 창 안에 표 뷰 대역 호스트를 둠"""
        # - 복사 항목이 실제 시스템 클립보드를 덮어쓰지 않도록 창 생성 전에 메모리 대역으로 바꿈
        self.clipboard = isolate_clipboard(self)
        self.window = _TopLevelWindow(_Footer())
        self.host = _Host(self.window)
        self.addCleanup(self.host.filter_header.close)
        self.addCleanup(self.window.close)
        self.clicked = make_eval(make_video(filename="clicked.mp4"))
        self.other = make_eval(make_video(filename="other.mp4"))

    def _row_menu(self, targets: list[VideoEvaluation]) -> dict[str, QAction]:
        return _capture(
            lambda: show_row_context_menu(self.host, QPoint(3, 3), self.clicked, targets, [])
        )

    def test_copy_reports_the_count_through_the_top_level_footer(self) -> None:
        """상태 줄이 표 뷰가 아니라 최상위 창에 있어도 복사 건수를 알림"""
        with patch.object(
            self.host.table_model, "planned_command_line", return_value="ffmpeg -i clicked.mp4"
        ):
            actions = self._row_menu([self.clicked])
            actions[_FFMPEG_COPY_SINGLE].trigger()
        self.assertEqual(self.window.footer_bar.texts, [COPIED_NOTICE.format(count=1)])

    def test_skipped_targets_leave_the_clipboard_and_report_no_command(self) -> None:
        """모든 선택 영상이 건너뛰면 클립보드를 그대로 두고 복사할 명령이 없음을 알림"""
        clipboard = self.clipboard
        clipboard.setText("sentinel")
        with patch.object(self.host.table_model, "planned_command_line", return_value=None):
            actions = self._row_menu([self.clicked, self.other])
            actions[_FFMPEG_COPY_MULTI].trigger()
        self.assertEqual(clipboard.text(), "sentinel")
        self.assertEqual(self.window.footer_bar.texts, [NO_COMMAND_NOTICE])


class TestRowCompareEntry(GuiTestCase):
    """행 우클릭 전후 비교 항목이 등록한 열기 함수를 우클릭한 영상 하나로 부르는지"""

    def setUp(self) -> None:
        self.host = _Host()
        self.addCleanup(self.host.filter_header.close)
        self.addCleanup(set_row_compare_opener, None)
        self.clicked = make_eval(make_video(filename="clicked.mp4"))
        self.other = make_eval(make_video(filename="other.mp4"))

    def _actions(self, targets: list[VideoEvaluation]) -> dict[str, QAction]:
        return _capture(
            lambda: show_row_context_menu(self.host, QPoint(3, 3), self.clicked, targets, [])
        )

    def test_entry_opens_the_clicked_video_even_with_multiple_selected(self) -> None:
        opened: list[VideoEvaluation] = []
        set_row_compare_opener(opened.append)
        self._actions([self.clicked, self.other])["전후 비교..."].trigger()
        self.assertEqual(opened, [self.clicked])

    def test_entry_does_nothing_without_a_registered_opener(self) -> None:
        set_row_compare_opener(None)
        actions = self._actions([self.clicked])
        self.assertIn("전후 비교...", actions)
        actions["전후 비교..."].trigger()


class TestRowFrameAnalysisEntries(GuiTestCase):
    """행 우클릭 화질 분석, 여백 감지 항목이 등록한 실행 함수를 우클릭한 영상으로 부르는지"""

    def setUp(self) -> None:
        self.host = _Host()
        self.addCleanup(self.host.filter_header.close)
        self.addCleanup(set_row_frame_analysis_opener, None)
        self.clicked = make_eval(make_video(filename="clicked.mp4"))
        self.other = make_eval(make_video(filename="other.mp4"))

    def _actions(self, targets: list[VideoEvaluation]) -> dict[str, QAction]:
        return _capture(
            lambda: show_row_context_menu(self.host, QPoint(3, 3), self.clicked, targets, [])
        )

    def test_entries_run_all_selected_videos_with_the_right_mode(self) -> None:
        """두 항목 모두 선택된 영상 전체를 넘기고 감지 항목은 화면 여백만 감지로 요청"""
        calls: list[tuple[list[VideoEvaluation], bool]] = []
        set_row_frame_analysis_opener(lambda evals, crop_only: calls.append((evals, crop_only)))
        actions = self._actions([self.clicked, self.other])
        actions["선택 영상 화질 분석"].trigger()
        actions["선택 영상 여백 감지"].trigger()
        self.assertEqual(calls, [([self.clicked, self.other], False), ([self.clicked, self.other], True)])

    def test_entries_do_nothing_without_a_registered_opener(self) -> None:
        """실행 함수를 등록하기 전에는 항목을 눌러도 아무 일도 없음"""
        set_row_frame_analysis_opener(None)
        actions = self._actions([self.clicked])
        actions["선택 영상 화질 분석"].trigger()
        actions["선택 영상 여백 감지"].trigger()


class TestScaleAlgorithmSubmenu(GuiTestCase):
    """행 우클릭 크기 조절 방식 지정 하위 메뉴의 체크 표시와 지정 전달을 검증"""

    def setUp(self) -> None:
        """호스트를 준비하고 종료 시 등록 함수와 헤더 필터 위젯을 정리"""
        self.host = _Host()
        self.calls: list[tuple[list[VideoEvaluation], str | None]] = []
        self.addCleanup(self.host.filter_header.close)
        self.addCleanup(set_scale_algorithm_applier, None)
        self.addCleanup(set_scale_override_provider, None)
        set_scale_algorithm_applier(lambda evals, value: self.calls.append((evals, value)))

    def _submenu(self, targets: list[VideoEvaluation], overrides: dict[str, str]) -> dict[str, QAction]:
        set_scale_override_provider(lambda name: overrides.get(name))
        actions = _capture(
            lambda: show_row_context_menu(self.host, QPoint(3, 3), targets[0], targets, [])
        )
        submenu = actions[SCALE_ALGORITHM_MENU_TITLE].menu()
        assert submenu is not None
        return {action.text(): action for action in submenu.actions() if not action.isSeparator()}

    def test_check_state_follows_the_common_override(self) -> None:
        """선택 행이 모두 같은 지정이면 그 항목만, 섞이면 아무 항목도 체크하지 않는지 검증"""
        targets = [make_eval(make_video(filename="a.mp4")), make_eval(make_video(filename="b.mp4"))]
        same = self._submenu(targets, {"a.mp4": "lanczos", "b.mp4": "lanczos"})
        self.assertTrue(same["란초스"].isChecked())
        self.assertFalse(same["자동"].isChecked())

        mixed = self._submenu(targets, {"a.mp4": "lanczos"})
        self.assertFalse(any(action.isChecked() for action in mixed.values()))

        untouched = self._submenu(targets, {})
        self.assertTrue(untouched["자동"].isChecked())

    def test_choosing_a_value_forwards_targets_and_value(self) -> None:
        """항목 선택 시 대상 목록과 지정 값(자동은 None)이 등록 함수로 전달되는지 검증"""
        targets = [make_eval(make_video(filename="a.mp4")), make_eval(make_video(filename="b.mp4"))]
        items = self._submenu(targets, {})
        items["영역 평균"].trigger()
        items["자동"].trigger()
        self.assertEqual(self.calls, [(targets, "area"), (targets, None)])

    def test_unregistered_applier_ignores_the_choice(self) -> None:
        """지정 처리 함수를 등록하기 전에는 항목을 눌러도 아무 일도 없고 예외도 나지 않는지 검증"""
        set_scale_algorithm_applier(None)
        items = self._submenu([make_eval(make_video(filename="a.mp4"))], {})
        items["영역 평균"].trigger()
        self.assertEqual(apply_scale_algorithm([], "area"), 0)
        self.assertEqual(self.calls, [])


class TestManualTargetSubmenu(GuiTestCase):
    """출력 해상도 지정 하위 메뉴의 체크 표시, 비활성화 규칙과 호스트 전달을 검증"""

    _NO_SHRINK_TIP = "선택한 영상 중 이 규격으로 의미 있게 축소되는 영상이 없습니다."
    _EXCEPTION_TIP = "예외 규칙 대상이라 처리하지 않습니다."
    _HDR_TIP = "HDR 영상은 색 정보 보호를 위해 처리하지 않습니다."
    _TIER_720 = "720p (1280x720)"
    _TIER_1080 = "1080p (1920x1080)"

    def setUp(self) -> None:
        """호스트를 준비하고 종료 시 헤더 필터 위젯을 닫음"""
        self.host = _Host()
        self.addCleanup(self.host.filter_header.close)

    def _submenu(self, targets: list[VideoEvaluation]) -> dict[str, QAction]:
        actions = _capture(
            lambda: show_row_context_menu(self.host, QPoint(3, 3), targets[0], targets, [])
        )
        submenu = actions[MANUAL_TARGET_MENU_TITLE].menu()
        assert submenu is not None
        return {action.text(): action for action in submenu.actions() if not action.isSeparator()}

    def test_check_mark_only_when_all_rows_share_the_value(self) -> None:
        """선택 행이 모두 같은 값이면 그 항목에만 체크, 섞이면 체크 없음을 검증"""
        same = [
            make_eval(make_video(filename="a.mp4"), manual_target="720p"),
            make_eval(make_video(filename="b.mp4"), manual_target="720p"),
        ]
        items = self._submenu(same)
        self.assertTrue(items[self._TIER_720].isChecked())
        self.assertFalse(items["자동"].isChecked())

        mixed = [same[0], make_eval(make_video(filename="c.mp4"))]
        self.assertFalse(any(action.isChecked() for action in self._submenu(mixed).values()))

        keep = self._submenu([make_eval(make_video(), manual_target="keep")])
        self.assertTrue(keep["축소 안 함"].isChecked())

    def test_check_mark_ignores_blocked_rows_for_values_and_auto_uses_all_rows(self) -> None:
        """보존 행은 값을 받지 않으므로 규격 체크 기준에서 제외하고, 자동 체크는 보존 행의 옛 값까지 고려함을 검증"""
        exception = make_eval(
            make_video(filename="e.mp4"), smart_action=SmartAction.PASS_EXCEPTION)
        normal = make_eval(make_video(filename="n.mp4"), manual_target="720p")
        items = self._submenu([exception, normal])
        self.assertTrue(items[self._TIER_720].isChecked())
        self.assertFalse(items["자동"].isChecked())

        stale_exception = make_eval(
            make_video(filename="s.mp4"),
            smart_action=SmartAction.PASS_EXCEPTION,
            manual_target="720p",
        )
        items = self._submenu([stale_exception, make_eval(make_video(filename="a.mp4"))])
        self.assertTrue(items["자동"].isChecked())
        self.assertFalse(items[self._TIER_720].isChecked())

    def test_blocked_only_selection_shows_no_check_on_disabled_values(self) -> None:
        """보존 행만 선택하면 옛 값이 남아 있어도 비활성 규격 항목에 체크를 표시하지 않음을 검증"""
        stale = make_eval(
            make_video(filename="s.mp4"),
            smart_action=SmartAction.PASS_HDR,
            manual_target="720p",
        )
        items = self._submenu([stale])
        self.assertFalse(items[self._TIER_720].isEnabled())
        self.assertFalse(items[self._TIER_720].isChecked())

    def test_exception_and_hdr_rows_disable_every_value_except_auto(self) -> None:
        """예외 규칙, HDR 행만 선택하면 자동을 제외한 항목을 비활성화하고 사유 툴팁을 표시함을 검증"""
        exception = make_eval(make_video(), smart_action=SmartAction.PASS_EXCEPTION)
        items = self._submenu([exception])
        self.assertTrue(items["자동"].isEnabled())
        self.assertFalse(items["축소 안 함"].isEnabled())
        self.assertFalse(items[self._TIER_720].isEnabled())
        self.assertEqual(items[self._TIER_720].toolTip(), self._EXCEPTION_TIP)

        hdr = make_eval(make_video(is_hdr=True), smart_action=SmartAction.PASS_HDR)
        items = self._submenu([hdr])
        self.assertFalse(items["360p (640x360)"].isEnabled())
        self.assertEqual(items["360p (640x360)"].toolTip(), self._HDR_TIP)

    def test_exclude_entry_is_top_level_checked_and_forwards_value(self) -> None:
        """행 우클릭 메뉴의 최상위 `인코딩 제외`가 선택 행이 모두 제외면 체크되고 그 값을 호스트로 넘김을 검증"""
        from src.core.resolution_tiers import ENCODE_EXCLUDE_KEY
        from src.gui.menus.manual_target_menu import ENCODE_EXCLUDE_TIP

        excluded = make_eval(make_video(), manual_target=ENCODE_EXCLUDE_KEY)
        actions = _capture(
            lambda: show_row_context_menu(
                self.host,
                QPoint(3, 3),
                excluded,
                [excluded],
                [],
            )
        )
        exclude = actions[ENCODE_EXCLUDE_LABEL]
        self.assertTrue(exclude.isChecked())
        self.assertTrue(exclude.isEnabled())
        self.assertEqual(exclude.toolTip(), ENCODE_EXCLUDE_TIP)
        exclude.trigger()
        method, args = self.host.calls[-1]
        payload = cast("tuple[list[VideoEvaluation], str | None]", args)
        self.assertEqual((method, payload[1]), ("manual", ENCODE_EXCLUDE_KEY))

    def test_encode_designation_entries_have_icons(self) -> None:
        """행 우클릭 메뉴의 인코딩 지정, 인코딩 제외 최상위 항목이 테마 아이콘을 가지는지 검증"""
        target = make_eval(make_video(filename="a.mp4"))
        actions = _capture(
            lambda: show_row_context_menu(self.host, QPoint(3, 3), target, [target], [])
        )
        for label in (ENCODE_DESIGNATION_LABEL, ENCODE_EXCLUDE_LABEL):
            icon = actions[label].icon()
            self.assertFalse(icon.isNull(), label)
            self.assertFalse(icon.pixmap(14, 14).isNull(), label)

    def test_small_source_disables_only_tiers_it_cannot_shrink_to(self) -> None:
        """박스 안의 원본은 의미 있는 축소 대상이 아니므로 규격만 비활성화하고 축소 안 함, 자동은 유지함을 검증"""
        small = make_eval(make_video(width=640, height=360, filename="s.mp4"))
        items = self._submenu([small])
        self.assertTrue(items["자동"].isEnabled())
        self.assertTrue(items["축소 안 함"].isEnabled())
        self.assertFalse(items["360p (640x360)"].isEnabled())
        self.assertFalse(items[self._TIER_720].isEnabled())
        self.assertEqual(items[self._TIER_720].toolTip(), self._NO_SHRINK_TIP)

    def test_mixed_selection_keeps_blocked_rows_out_of_the_size_rule(self) -> None:
        """예외 행이 섞이면 메뉴는 활성화하되 예외 행은 규격 가능 여부 계산에서 제외함을 검증"""
        exception = make_eval(
            make_video(filename="e.mp4"), smart_action=SmartAction.PASS_EXCEPTION)
        full_hd = make_eval(make_video(filename="h.mp4"))
        items = self._submenu([exception, full_hd])
        self.assertTrue(items["축소 안 함"].isEnabled())
        self.assertTrue(items[self._TIER_720].isEnabled())
        self.assertFalse(items[self._TIER_1080].isEnabled())
        self.assertEqual(items[self._TIER_1080].toolTip(), self._NO_SHRINK_TIP)

    def test_choosing_a_value_forwards_targets_and_value_to_host(self) -> None:
        """항목 선택 시 대상 목록과 지정 값(자동은 None)이 호스트에 전달됨을 검증"""
        targets = [make_eval(make_video(filename="a.mp4")), make_eval(make_video(filename="b.mp4"))]
        items = self._submenu(targets)
        items[self._TIER_720].trigger()
        items["자동"].trigger()
        self.assertEqual(self.host.calls, [("manual", (targets, "720p")), ("manual", (targets, None))])


class TestAddMenuAction(GuiTestCase):
    """add_menu_action의 아이콘, 활성 상태, 슬롯 연결을 검증"""

    def test_action_enabled_state_icon_and_slot(self) -> None:
        """팔레트와 아이콘 이름이 모두 있어야 아이콘이 붙고, 슬롯은 체크 인자 없이 호출됨을 검증"""
        from src.gui.styles.icons import get_active_palette

        menu = QMenu()
        self.addCleanup(menu.close)
        calls: list[str] = []
        with_icon = add_menu_action(
            menu,
            "재생",
            lambda: calls.append("play"),
            icon_name="play",
            palette=get_active_palette(),
            tooltip="재생 문장입니다.",
        )
        no_palette = add_menu_action(menu, "복사", lambda: calls.append("copy"), icon_name="copy")
        disabled = add_menu_action(menu, "불가", lambda: calls.append("never"), enabled=False)

        self.assertFalse(with_icon.icon().isNull())
        self.assertEqual(with_icon.toolTip(), "재생 문장입니다.")
        self.assertEqual(with_icon.statusTip(), "재생 문장입니다.")
        self.assertTrue(no_palette.icon().isNull())
        self.assertEqual(no_palette.toolTip(), "복사")
        self.assertEqual(no_palette.statusTip(), "")
        self.assertFalse(disabled.isEnabled())
        with_icon.trigger()
        no_palette.trigger()
        self.assertEqual(calls, ["play", "copy"])
        self.assertEqual(menu.actions(), [with_icon, no_palette, disabled])


class PlannedCommandLineTests(unittest.TestCase):
    """선택 영상의 명령줄 목록 규칙 검증"""

    def test_missing_and_duplicate_commands_are_dropped(self) -> None:
        """명령을 만들 수 없는 영상은 빼고, 같은 명령은 한 번만 남김"""
        model = _Model({"a.mp4": "ffmpeg -i a.mp4", "b.mp4": None})
        lines = planned_command_lines(model, [_COPY_TARGET, _COPY_KEPT, _COPY_TARGET])
        self.assertEqual(lines, ["ffmpeg -i a.mp4"])

    def test_each_selected_video_keeps_its_own_command(self) -> None:
        """선택한 영상마다 자기 명령이 선택 순서대로 들어감"""
        model = _Model({"a.mp4": "ffmpeg -i a.mp4", "b.mp4": "ffmpeg -i b.mp4"})
        self.assertEqual(
            planned_command_lines(model, [_COPY_KEPT, _COPY_TARGET]),
            ["ffmpeg -i b.mp4", "ffmpeg -i a.mp4"],
        )


class CopyFfmpegCommandsTests(unittest.TestCase):
    """클립보드 복사와 하단 안내 검증"""

    def test_copies_lines_and_reports_the_count(self) -> None:
        """줄바꿈으로 복사하고 복사 건수를 알리며 하단 상태 줄에 알림"""
        model = _Model({"a.mp4": "ffmpeg -i a.mp4", "b.mp4": "ffmpeg -i b.mp4"})
        footer = _Footer()
        with patch(
            "src.gui.table.table_context_menu.copy_lines_to_clipboard",
            return_value=2,
        ) as copy:
            count = copy_ffmpeg_commands(model, [_COPY_TARGET, _COPY_KEPT], _Window(footer))
        self.assertEqual(count, 2)
        copy.assert_called_once_with(["ffmpeg -i a.mp4", "ffmpeg -i b.mp4"])
        self.assertEqual(footer.texts, [COPIED_NOTICE.format(count=2)])
        self.assertEqual(COPIED_NOTICE.format(count=2), "FFmpeg 명령 2개를 복사했습니다.")

    def test_copies_through_child_widget_resolving_the_top_level_footer(self) -> None:
        """표 뷰처럼 상태 줄을 직접 갖지 않는 자식 위젯에서도 최상위 창의 상태 줄에 알림"""
        model = _Model({"a.mp4": "ffmpeg -i a.mp4"})
        footer = _Footer()
        with patch(
            "src.gui.table.table_context_menu.copy_lines_to_clipboard",
            return_value=1,
        ):
            count = copy_ffmpeg_commands(model, [_COPY_TARGET], _ChildWidget(_Window(footer)))
        self.assertEqual(count, 1)
        self.assertEqual(footer.texts, [COPIED_NOTICE.format(count=1)])

    def test_empty_copy_keeps_the_clipboard_and_reports_why(self) -> None:
        """모든 선택 영상이 건너뛰어 0건이면 클립보드는 그대로 두고 복사할 명령이 없음을 알림"""
        model = _Model({"b.mp4": None})
        footer = _Footer()
        with patch(
            "src.gui.table.table_context_menu.copy_lines_to_clipboard",
            return_value=0,
        ) as copy:
            count = copy_ffmpeg_commands(model, [_COPY_KEPT], _Window(footer))
        self.assertEqual(count, 0)
        copy.assert_called_once_with([])
        self.assertEqual(footer.texts, [NO_COMMAND_NOTICE])
        self.assertEqual(NO_COMMAND_NOTICE, "복사할 FFmpeg 명령이 없습니다.")

    def test_window_without_footer_still_copies(self) -> None:
        """하단 상태 줄이 없는 창에서도 복사는 수행"""
        model = _Model({"a.mp4": "ffmpeg -i a.mp4"})
        with patch(
            "src.gui.table.table_context_menu.copy_lines_to_clipboard",
            return_value=1,
        ):
            self.assertEqual(copy_ffmpeg_commands(model, [_COPY_TARGET], _Window(None)), 1)


class PreservedRowsAreNotCopiedTests(unittest.TestCase):
    """원본 보존 행만 골랐을 때 클립보드를 건드리지 않는지 실제 표 모델로 검증"""

    def test_preserved_rows_copy_nothing(self) -> None:
        """보존 행은 예정 명령이 없으므로 클립보드를 그대로 두고 복사할 명령이 없음을 알림"""
        model = VideoTableModel()
        preserved = [
            make_eval(make_video(filename="keep1.mp4"), smart_action=SmartAction.PASS_OPTIMAL),
            make_eval(make_video(filename="keep2.mp4"), smart_action=SmartAction.PASS_LOW),
        ]
        model.set_data_source(preserved, root_dir="work")
        footer = _Footer()
        clipboard = isolate_clipboard(self)
        clipboard.setText("sentinel")

        count = copy_ffmpeg_commands(model, preserved, _Window(footer))

        self.assertEqual(count, 0)
        self.assertEqual(clipboard.text(), "sentinel")
        self.assertEqual(footer.texts, [NO_COMMAND_NOTICE])


if __name__ == "__main__":
    unittest.main()

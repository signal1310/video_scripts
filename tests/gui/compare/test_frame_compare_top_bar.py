"""전후 비교 상단 2줄 조작 바 검증: 도킹, 접기, 호버 오버레이, 안전장치, 툴팁, 배율"""

import os
import unittest
from collections.abc import Callable
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, QSize, Qt
from PyQt6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QToolButton, QWidget

from src.core.analysis.frame_compare import resolve_compare_plan, result_target
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.gui.compare import frame_compare_layout as layout
from src.gui.compare.frame_compare_canvas import MODE_SIDE, MODE_SPLIT, MODE_TOGGLE
from src.gui.compare.frame_compare_meta import sync_target_labels
from src.gui.compare.frame_compare_top_bar import TOP_HOTZONE_PX, CompareTopBar
from src.gui.styles.icons import get_icon
from src.gui.styles.palettes import LIGHT_PALETTE
from src.gui.widgets.label_value_button import PADDING_X_PX, PADDING_Y_PX
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest.mouseClick을 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_mouse_click: Callable[..., None] = QTest.mouseClick


def _image() -> QImage:
    image = QImage(80, 40, QImage.Format.Format_RGB32)
    image.fill(QColor("#FF0000"))
    return image


class CompareTopBarTests(GuiTestCase):
    """상단 바 구성과 접기, 오버레이, 배율 조작"""

    def setUp(self) -> None:
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)
        self.window.resize(900, 600)
        self.modes: list[str] = []
        self.zooms: list[str] = []
        self.targets: list[str] = []
        self.collapsed_changes: list[bool] = []
        self.magnify_changes: list[str] = []
        self.stage = layout.build_stage(self.window, lambda _scale: None, lambda _side: None)
        self.top = CompareTopBar(
            self.window,
            self.stage.canvas,
            on_mode=self.modes.append,
            on_zoom=self.zooms.append,
            on_target=self.targets.append,
            on_collapsed_changed=self.collapsed_changes.append,
            on_magnify_filter=self.magnify_changes.append,
        )
        self.window.show()
        _APP.processEvents()

    def _margins(self) -> tuple[int, int, int, int]:
        wrap = self.stage.canvas.parentWidget()
        assert wrap is not None
        layout_obj = wrap.layout()
        assert layout_obj is not None
        margins = layout_obj.contentsMargins()
        return margins.left(), margins.top(), margins.right(), margins.bottom()

    def _assert_canvas_refits_on_resize(self) -> None:
        """맞춤 상태가 유지되어 캔버스 크기를 바꾸면 새 크기로 다시 맞추는지 확인"""
        canvas = self.stage.canvas
        canvas.resize(400, 200)
        QApplication.sendEvent(canvas, QEvent(QEvent.Type.Resize))
        expected = min(canvas.width() / 80, canvas.height() / 40)
        self.assertAlmostEqual(canvas.scale(), expected)

    def _move_canvas(self, pos: QPoint) -> None:
        """캔버스 좌표로 마우스 이동 사건을 보내 상단 바의 반응을 확인"""
        event = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(pos),
            QPointF(self.stage.canvas.mapToGlobal(pos)),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(self.stage.canvas, event)

    def test_default_expanded_bar_is_docked_above_the_canvas(self) -> None:
        self.assertFalse(self.top.is_collapsed())
        self.assertTrue(self.top.container.isVisible())
        self.assertGreater(self._margins()[1], 0)
        self.assertFalse(self.top.is_overlay_visible())
        self.assertEqual(self.top.filename.text(), "")
        self.assertEqual(self.top.collapse_button.accessibleName(), "조작 바 접기")

    def test_mode_zoom_and_mode_buttons_call_back(self) -> None:
        self.top.mode_buttons[MODE_SPLIT].click()
        self.top.mode_buttons[MODE_TOGGLE].click()
        self.top.mode_buttons[MODE_SIDE].click()
        self.top.zoom_buttons["200"].click()
        self.assertEqual(self.modes, [MODE_SPLIT, MODE_TOGGLE, MODE_SIDE])
        self.assertEqual(self.zooms, ["200"])

    def test_collapse_removes_the_docking_margin_and_shows_overlay_on_activity(self) -> None:
        """접으면 도킹 여백이 사라지고 마우스 움직임에 반투명 오버레이가 뜨는지 검증"""
        expanded_top = self._margins()[1]
        self.top.set_collapsed(True)
        self.assertTrue(self.top.is_collapsed())
        self.assertTrue(self.top.container.isHidden())
        self.assertLess(self._margins()[1], expanded_top)
        self.assertEqual(self.top.collapse_button.accessibleName(), "조작 바 펼치기")
        self.assertEqual(self.top.collapse_button.toolTip(), "조작 바 펼치기")
        self.top.note_mouse_activity(QPoint(120, TOP_HOTZONE_PX // 2))
        self.assertTrue(self.top.is_overlay_visible())
        self.assertTrue(self.top.container.isVisible())
        self.assertEqual(self.top.container.property("overlay"), True)
        self.assertGreater(self.stage.canvas._top_inset, 0)

    def test_mouse_moves_below_the_top_hotzone_keep_the_overlay_hidden(self) -> None:
        """캔버스 중앙과 하단을 움직여도 상단 오버레이가 뜨지 않는지 검증"""
        self.top.set_collapsed(True)
        self._move_canvas(QPoint(200, self.stage.canvas.height() - 20))
        self._move_canvas(QPoint(200, self.stage.canvas.height() // 2))
        self._move_canvas(QPoint(200, TOP_HOTZONE_PX + 1))
        self.assertFalse(self.top.is_overlay_visible())
        self.assertTrue(self.top.container.isHidden())
        self.assertEqual(self.stage.canvas._top_inset, 0)

    def test_mouse_at_the_top_edge_hotzone_reveals_the_overlay(self) -> None:
        """캔버스 위쪽 가장자리 안에서만 오버레이를 띄우는지 검증"""
        self.top.set_collapsed(True)
        self._move_canvas(QPoint(200, TOP_HOTZONE_PX))
        self.assertTrue(self.top.is_overlay_visible())
        self.assertTrue(self.top.container.isVisible())

    def test_open_overlay_holds_the_hide_timer_inside_the_hotzone(self) -> None:
        """오버레이가 열린 동안 상단 핫존에 머물면 숨김 타이머를 멈추는지 검증"""
        self.top.set_collapsed(True)
        self.top.reveal()
        self._move_canvas(QPoint(200, TOP_HOTZONE_PX // 2))
        self.assertFalse(self.top._hide_timer.isActive())
        self._move_canvas(QPoint(200, self.stage.canvas.height() // 2))
        self.assertTrue(self.top._hide_timer.isActive())

    def test_mouse_over_the_open_overlay_keeps_it_and_leaving_starts_the_timer(self) -> None:
        """오버레이 위에서는 유지하고 밖으로 나가면 짧은 지연 뒤 숨기는지 검증"""
        self.top.set_collapsed(True)
        self.top.reveal()
        self.top._hide_timer.start()
        QApplication.sendEvent(self.top.container, QEvent(QEvent.Type.Enter))
        self.assertFalse(self.top._hide_timer.isActive())
        QApplication.sendEvent(self.top.container, QEvent(QEvent.Type.Leave))
        self.assertTrue(self.top._hide_timer.isActive())

    def test_safety_check_blocks_auto_hide_until_released(self) -> None:
        allowed = [False]
        self.top.set_collapsed(True)
        self.top.set_safety_check(lambda: allowed[0])
        self.top.reveal()
        self.top.hide_overlay_if_allowed()
        self.assertTrue(self.top.is_overlay_visible())
        allowed[0] = True
        self.top.hide_overlay_if_allowed()
        self.assertFalse(self.top.is_overlay_visible())
        self.assertTrue(self.top.container.isHidden())
        self.assertEqual(self.stage.canvas._top_inset, 0)

    def test_toggle_collapsed_flips_the_state_and_reports_it(self) -> None:
        self.top.toggle_collapsed()
        self.assertTrue(self.top.is_collapsed())
        self.top.toggle_collapsed()
        self.assertFalse(self.top.is_collapsed())
        self.assertEqual(self.collapsed_changes, [True, False])

    def test_initial_collapsed_state_is_applied_without_saving(self) -> None:
        """저장된 접힘 상태로 처음 만들 때는 저장을 부르지 않고, 버튼을 누를 때만 알리는지 검증"""
        changes: list[bool] = []
        host = QWidget()
        self.addCleanup(host.deleteLater)
        stage = layout.build_stage(host, lambda _scale: None, lambda _side: None)
        top = CompareTopBar(
            host,
            stage.canvas,
            on_mode=lambda _mode: None,
            on_zoom=lambda _zoom: None,
            on_target=lambda _target: None,
            collapsed=True,
            on_collapsed_changed=changes.append,
        )
        self.assertTrue(top.is_collapsed())
        self.assertEqual(changes, [])
        top.collapse_button.click()
        self.assertFalse(top.is_collapsed())
        self.assertEqual(changes, [False])

    def test_shortcut_tooltips_include_custom_keys(self) -> None:
        """사용자가 바꾼 키가 상단 버튼 툴팁에 반영되는지 검증"""
        shortcuts = dict(DEFAULT_SHORTCUTS)
        shortcuts["compare.mode_split"] = "F2"
        shortcuts["compare.zoom_fit"] = "Z"
        shortcuts["compare.toggle_controls"] = "G"
        self.top.sync_shortcut_tooltips(shortcuts)
        self.assertIn("[F2]", self.top.mode_buttons[MODE_SPLIT].toolTip())
        self.assertIn("[Z]", self.top.zoom_buttons["fit"].toolTip())
        self.assertEqual(
            self.top.collapse_button.toolTip(),
            "상단 조작 바를 접어 영상을 넓게 봅니다. [G]",
        )
        self.assertEqual(self.top.target_button.toolTip(), layout.TARGET_MENU_TIP)

    def test_target_menu_is_rebuilt_and_triggers_the_callback(self) -> None:
        plan = resolve_compare_plan(source_path=__file__, width=3840, height=2160, size_bytes=1024)
        self.top.rebuild_target_menu(plan)
        actions = self.top.target_menu.actions()
        self.assertTrue(actions)
        self.assertTrue(actions[0].isChecked())
        actions[0].trigger()
        self.assertEqual(self.targets, [plan.targets[0].key])

    def test_target_menu_shows_the_result_resolution_and_keeps_downscale_names(self) -> None:
        """결과 항목은 이름에 실제 해상도를 붙이고, 축소 항목 이름은 그대로인지 검증"""
        plan = resolve_compare_plan(
            source_path=__file__,
            width=3840,
            height=2160,
            size_bytes=1024,
            result=result_target("out.mp4", width=1280, height=720, size_bytes=1024),
        )
        self.top.rebuild_target_menu(plan)
        labels = [action.text() for action in self.top.target_menu.actions()]
        self.assertEqual(labels[0], "인코딩 결과 (1280x720)")
        self.assertIn("1080p 축소", labels)
        self.assertNotIn("(1280x720)", labels[1])

    def test_target_menu_marks_the_frame_analysis_candidate(self) -> None:
        """화질 분석 축소 후보 규격만 메뉴에서 (축소 후보)로 표시되고 기본 선택인지 검증"""
        plan = resolve_compare_plan(
            source_path=__file__, width=3840, height=2160, size_bytes=1024, candidate_tier="1080p"
        )
        self.top.rebuild_target_menu(plan)
        labels = [action.text() for action in self.top.target_menu.actions()]
        self.assertIn("1080p 축소 (축소 후보)", labels)
        self.assertNotIn("1440p 축소 (축소 후보)", labels)
        action = next(a for a in self.top.target_menu.actions() if a.data() == "1080p")
        self.assertTrue(action.isChecked())
        action.trigger()
        self.assertEqual(self.targets, ["1080p"])

    def test_magnify_menu_is_icon_only_and_choosing_moves_the_check(self) -> None:
        """확대 표시 방식 메뉴가 아이콘 전용 접근성 이름과 툴팁을 갖고, 고르면 체크가 옮겨지며 알리는지 검증"""
        button = self.top.magnify_button
        self.assertEqual(button.accessibleName(), "확대 표시 방식")
        self.assertEqual(
            button.toolTip(),
            "100% 이상으로 확대할 때 화면에 그리는 방식을 선택합니다. 인코딩 결과에는 영향이 없습니다.",
        )
        self.assertEqual(
            self.top.zoom_input.toolTip(),
            "현재 화면 배율입니다. 마우스 휠로 변경하거나 10%~800% 값을 직접 입력할 수 있습니다.",
        )
        self.assertEqual(button.text(), "")
        self.assertFalse(button.icon().isNull())
        self.assertEqual(button.toolButtonStyle(), Qt.ToolButtonStyle.ToolButtonIconOnly)
        actions = self.top.magnify_menu.actions()
        self.assertEqual(
            [action.text() for action in actions],
            ["픽셀 그대로", "부드럽게", "선명하게 (기본)", "가장 선명하게"],
        )
        checked = [action.data() for action in actions if action.isChecked()]
        self.assertEqual(checked, ["bicubic"])
        self.assertEqual(actions[0].toolTip(), "최근접(Nearest) 보간입니다. 화소를 정사각형 그대로 확대합니다. 1:1 픽셀 비교에 적합합니다.")
        actions[0].trigger()
        self.assertEqual(self.magnify_changes, ["nearest"])
        checked = [action.data() for action in actions if action.isChecked()]
        self.assertEqual(checked, ["nearest"])

    def test_magnify_menu_shows_its_item_tooltips(self) -> None:
        """확대 표시 방식 메뉴가 항목 툴팁을 표시하도록 켜져 있는지 검증"""
        self.assertTrue(self.top.magnify_menu.toolTipsVisible())

    def test_set_magnify_filter_keeps_the_menu_check_in_sync(self) -> None:
        """설정 팝업에서 바뀐 값이 메뉴 체크에 반영되고, 같은 값이면 다시 그리지 않는지 검증"""
        self.top.set_magnify_filter("lanczos")
        checked = [action.data() for action in self.top.magnify_menu.actions() if action.isChecked()]
        self.assertEqual(checked, ["lanczos"])
        self.top.set_magnify_filter("lanczos")
        checked = [action.data() for action in self.top.magnify_menu.actions() if action.isChecked()]
        self.assertEqual(checked, ["lanczos"])

    def test_output_row_shows_the_value_and_apply_button_state(self) -> None:
        """출력 드롭다운 문구와 이 규격으로 지정 버튼의 활성, 툴팁, 클릭 연결을 검증"""
        applied: list[bool] = []
        top = CompareTopBar(
            self.window,
            self.stage.canvas,
            on_mode=lambda _mode: None,
            on_zoom=lambda _zoom: None,
            on_target=lambda _target: None,
            on_apply_output=lambda: applied.append(True),
        )
        self.assertEqual(top.output_button.value_label.text(), "-")
        self.assertFalse(top.output_button.isEnabled())
        self.assertFalse(top.apply_output_button.isEnabled())
        self.assertEqual(top.apply_output_button.accessibleName(), layout.APPLY_OUTPUT_NAME)
        self.assertEqual(top.output_button.accessibleName(), "출력 해상도")
        top.set_output_state(
            "자동 (1080p)", enabled=True, action_enabled=True, tip="열기", action_tip="지정"
        )
        self.assertEqual(top.output_button.value_label.text(), "자동 (1080p)")
        self.assertTrue(top.output_button.isEnabled())
        self.assertEqual(top.output_button.toolTip(), "열기")
        self.assertTrue(top.apply_output_button.isEnabled())
        self.assertEqual(top.apply_output_button.toolTip(), "지정")
        self.assertFalse(top.apply_output_button.icon().isNull())
        top.apply_output_button.click()
        self.assertEqual(applied, [True])
        top.set_output_state(
            "축소 안 함", enabled=False, action_enabled=False, tip="닫기", action_tip="사유"
        )
        self.assertFalse(top.apply_output_button.isEnabled())
        self.assertEqual(top.output_button.toolTip(), "닫기")
        top.apply_theme(LIGHT_PALETTE)
        self.assertFalse(top.output_button.icon().isNull())
        self.assertFalse(top.apply_output_button.icon().isNull())

    def test_close_open_menu_reports_whether_it_closed(self) -> None:
        self.assertFalse(self.top.close_open_menu())
        with (
            mock.patch.object(self.top.output_menu, "isVisible", return_value=True),
            mock.patch.object(self.top.output_menu, "close") as output_close,
        ):
            self.assertTrue(self.top.close_open_menu())
        output_close.assert_called_once()
        with (
            mock.patch.object(self.top.target_menu, "isVisible", return_value=True),
            mock.patch.object(self.top.target_menu, "close") as close,
        ):
            self.assertTrue(self.top.close_open_menu())
        close.assert_called_once()

    def test_zoom_input_and_manual_zoom_update_checks_and_value(self) -> None:
        self.stage.canvas.set_images(_image(), _image())
        self.top.set_zoom_checks("1")
        self.assertTrue(self.top.zoom_buttons["1"].isChecked())
        self.top.zoom_input.setValue(250)
        self.assertTrue(self.top.apply_zoom_input())
        self.assertAlmostEqual(self.stage.canvas.scale(), 2.5)
        self.assertFalse(any(button.isChecked() for button in self.top.zoom_buttons.values()))
        self.top.manual_zoom(1)
        self.assertAlmostEqual(self.stage.canvas.scale(), 2.5 * 1.25)
        self.assertEqual(self.top.zoom_input.value(), round(self.stage.canvas.scale() * 100))
        self.top.sync_zoom_input()
        self.assertEqual(self.top.zoom_input.value(), round(self.stage.canvas.scale() * 100))

    def test_target_and_zoom_inputs_do_not_take_the_tab_focus(self) -> None:
        """대상 버튼과 배율 입력이 창 활성화 때 자동으로 포커스를 가져가지 않는지 검증"""
        self.assertEqual(self.top.target_button.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(self.top.zoom_input.focusPolicy(), Qt.FocusPolicy.ClickFocus)
        editor = self.top.zoom_input.lineEdit()
        assert editor is not None
        self.assertEqual(editor.focusPolicy(), Qt.FocusPolicy.ClickFocus)

    def test_commit_zoom_input_applies_the_value_and_returns_focus(self) -> None:
        """입력 확정이 배율을 적용하고 입력 칸에 포커스가 있으면 창으로 돌려주는지 검증"""
        self.stage.canvas.set_images(_image(), _image())
        self.top.zoom_input.setValue(250)
        with (
            mock.patch.object(self.top.zoom_input, "hasFocus", return_value=True),
            mock.patch.object(self.window, "setFocus") as set_focus,
        ):
            self.top.commit_zoom_input()
        self.assertAlmostEqual(self.stage.canvas.scale(), 2.5)
        set_focus.assert_called_once()

    def test_unedited_zoom_input_keeps_fit_mode_and_preset_checks(self) -> None:
        """편집 없이 확정해도 맞춤 상태와 프리셋 체크가 유지되는지 검증"""
        self.stage.canvas.set_images(_image(), _image())
        self.top.set_zoom_checks("fit")
        before = self.stage.canvas.scale()
        with mock.patch.object(self.stage.canvas, "apply_zoom_scale") as apply_scale:
            self.assertTrue(self.top.apply_zoom_input())
            self.top.commit_zoom_input()
        apply_scale.assert_not_called()
        self.assertAlmostEqual(self.stage.canvas.scale(), before)
        self.assertTrue(self.top.zoom_buttons["fit"].isChecked())
        self._assert_canvas_refits_on_resize()

    def test_zoom_input_below_the_minimum_is_not_applied(self) -> None:
        """최소 배율보다 작아 입력 칸이 10%로 보일 때 확정해도 배율을 바꾸지 않는지 검증"""
        self.stage.canvas.set_images(_image(), _image())
        self.top.set_zoom_checks("fit")
        before = self.stage.canvas.scale()
        with (
            mock.patch.object(self.stage.canvas, "scale", return_value=0.073),
            mock.patch.object(self.stage.canvas, "apply_zoom_scale") as apply_scale,
        ):
            self.assertEqual(self.top._displayed_zoom_percent(), layout.ZOOM_INPUT_MIN_PERCENT)
            self.top.zoom_input.setValue(layout.ZOOM_INPUT_MIN_PERCENT)
            self.assertTrue(self.top.apply_zoom_input())
        apply_scale.assert_not_called()
        self.assertAlmostEqual(self.stage.canvas.scale(), before)
        self.assertTrue(self.top.zoom_buttons["fit"].isChecked())
        self._assert_canvas_refits_on_resize()

    def test_zoom_input_change_after_an_unedited_commit_is_applied(self) -> None:
        """같은 값으로 한 번 확정한 뒤 실제로 고친 값은 적용되는지 검증"""
        self.stage.canvas.set_images(_image(), _image())
        self.top.set_zoom_checks("fit")
        self.assertTrue(self.top.apply_zoom_input())
        self.top.zoom_input.setValue(250)
        self.assertTrue(self.top.apply_zoom_input())
        self.assertAlmostEqual(self.stage.canvas.scale(), 2.5)
        self.assertFalse(any(button.isChecked() for button in self.top.zoom_buttons.values()))

    def test_manual_zoom_clears_the_preset_checks(self) -> None:
        """휠이나 드래그로 배율이 바뀌면 프리셋 체크를 풀고 입력 칸을 맞추는지 검증"""
        self.stage.canvas.set_images(_image(), _image())
        self.top.set_zoom_checks("1")
        self.stage.canvas.zoom_step(1)
        self.top.on_manual_zoom()
        self.assertFalse(any(button.isChecked() for button in self.top.zoom_buttons.values()))
        self.assertEqual(self.top.zoom_input.value(), round(self.stage.canvas.scale() * 100))

    def test_escape_in_the_zoom_input_restores_the_canvas_scale(self) -> None:
        """배율 입력에서 Esc를 누르면 캔버스 배율로 되돌리고 창에 포커스를 돌려주는지 검증"""
        self.stage.canvas.set_images(_image(), _image())
        editor = self.top.zoom_input.lineEdit()
        assert editor is not None
        self.top.zoom_input.setValue(250)
        with mock.patch.object(self.window, "setFocus") as set_focus:
            QApplication.sendEvent(
                editor,
                QKeyEvent(
                    QEvent.Type.KeyPress,
                    Qt.Key.Key_Escape,
                    Qt.KeyboardModifier.NoModifier,
                    "",
                ),
            )
        set_focus.assert_called_once()
        self.assertEqual(self.top.zoom_input.value(), round(self.stage.canvas.scale() * 100))

    def test_mode_checks_follow_the_current_mode(self) -> None:
        self.top.set_mode_checks(MODE_SIDE)
        self.assertTrue(self.top.mode_buttons[MODE_SIDE].isChecked())
        self.assertFalse(self.top.mode_buttons[MODE_SPLIT].isChecked())

    def test_apply_theme_and_resize_keep_the_bar_aligned(self) -> None:
        self.top.apply_theme(LIGHT_PALETTE)
        self.assertFalse(self.top.collapse_button.icon().isNull())
        self.assertFalse(self.top.target_button.icon().isNull())
        self.assertFalse(self.top.output_button.icon().isNull())
        self.assertFalse(self.top.magnify_button.icon().isNull())
        self.assertFalse(self.top.arrow_icon.pixmap().isNull())
        self.assertEqual(self.top.arrow_icon.accessibleName(), "")
        self.stage.canvas.resize(500, 300)
        QApplication.sendEvent(self.stage.canvas, QEvent(QEvent.Type.Resize))
        self.assertLessEqual(self.top.container.width(), max(self.stage.canvas.width(), 1))

    def test_row1_keeps_only_view_controls(self) -> None:
        """1줄은 파일명, 모드, 배율 상자, 접기 버튼만 담고 비교 버튼은 없는지 검증"""
        row1 = self.top.first_row
        widgets: list[QWidget | None] = []
        for index in range(row1.count()):
            item = row1.itemAt(index)
            assert item is not None
            widgets.append(item.widget())
        self.assertIn(self.top.filename, widgets)
        self.assertIn(self.top.mode_buttons["split"].parentWidget(), widgets)
        self.assertIn(self.top.zoom_group, widgets)
        self.assertIn(self.top.collapse_button, widgets)
        self.assertNotIn(self.top.target_button, widgets)
        self.assertNotIn(self.top.output_button, widgets)

    def test_row2_orders_target_arrow_output_and_apply(self) -> None:
        """2줄이 메타 다음에 비교, 화살표, 출력, 지정 버튼 순서로 놓이는지 검증"""
        row2 = self.top.second_row
        order: list[QWidget] = []
        for index in range(row2.count()):
            item = row2.itemAt(index)
            assert item is not None
            widget = item.widget()
            if widget is not None:
                order.append(widget)
        target_index = order.index(self.top.target_button)
        self.assertLess(target_index, order.index(self.top.arrow_icon))
        self.assertLess(order.index(self.top.arrow_icon), order.index(self.top.output_button))
        self.assertLess(order.index(self.top.output_button), order.index(self.top.apply_output_button))

    def test_magnify_button_sits_inside_the_zoom_group(self) -> None:
        """확대 표시 방식 버튼이 배율 상자 안에 들어 있는지 검증"""
        self.assertEqual(self.top.magnify_button.parent(), self.top.zoom_group)
        self.assertEqual(self.top.zoom_input.parent(), self.top.zoom_group)

    def _activate_bar_layout(self) -> None:
        """상단 바를 펼친 폭으로 배치해 자식 위젯의 실제 geometry를 확정"""
        container_layout = self.top.container.layout()
        assert container_layout is not None
        self.top.container.resize(900, self.top.container.sizeHint().height())
        container_layout.activate()
        _APP.processEvents()

    def test_label_and_value_are_split_by_a_divider_within_the_width_budget(self) -> None:
        """값 버튼이 흐린 라벨, 세로 구분선, 접두 없는 값으로 나뉘고 폭 증가가 예산 안인지 검증

        - 라벨은 `비교`, `출력` 한 단어만 두고 값에는 접두를 붙이지 않음
        - 이전 `비교: ` 콜론 표기보다 버튼 폭이 버튼당 14px 넘게 늘지 않아야 720px 창 예산이 유지됨
        """
        plan = resolve_compare_plan(
            source_path=__file__,
            width=3840,
            height=2160,
            size_bytes=1024,
            result=result_target("out.mp4", width=1280, height=720, size_bytes=1024),
        )
        self.top.rebuild_target_menu(plan)
        target = next(t for t in plan.targets if t.key == plan.default_key)
        sync_target_labels(
            self.top.meta, self.top.target_button, self.stage.canvas, plan, target
        )
        self.top.set_output_state(
            "자동 (1080p)", enabled=True, action_enabled=True, tip="열기", action_tip="지정"
        )
        self._activate_bar_layout()
        buttons = (self.top.target_button, self.top.output_button)
        for button, label, value in zip(
            buttons, ("비교", "출력"), ("인코딩 결과", "자동 (1080p)"), strict=True
        ):
            self.assertEqual(button.name_label.text(), label)
            self.assertEqual(button.value_label.text(), value)
            self.assertNotIn(":", button.value_label.text())
            self.assertEqual(button.text(), "")
            self.assertIs(button.divider.parentWidget(), button)
            self.assertGreater(
                button.divider.geometry().left(), button.name_label.geometry().right()
            )
            self.assertLess(
                button.divider.geometry().left(), button.value_label.geometry().left()
            )
            self.assertEqual(button.divider.width(), 1)
        prefix_width_allowance = 14
        for button, prefix_value, icon_name in zip(
            buttons,
            ("비교: 인코딩 결과", "출력: 자동 (1080p)"),
            ("eye", "download"),
            strict=True,
        ):
            reference = QToolButton(self.window)
            reference.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            reference.setIconSize(QSize(layout.ICON_SIZE, layout.ICON_SIZE))
            reference.setIcon(
                get_icon(icon_name, color=LIGHT_PALETTE.media_fg, size=layout.ICON_SIZE)
            )
            reference.setText(prefix_value)
            reference.setStyleSheet(
                f"padding: {PADDING_Y_PX}px {PADDING_X_PX}px;"
            )
            self.addCleanup(reference.deleteLater)
            self.assertLessEqual(
                button.sizeHint().width() - reference.sizeHint().width(),
                prefix_width_allowance,
            )

    def test_clicking_the_dim_label_opens_the_menu(self) -> None:
        """라벨과 값 위젯이 마우스를 통과시켜 버튼처럼 메뉴를 여는지 검증"""
        self.top.rebuild_target_menu(
            resolve_compare_plan(
                source_path=__file__, width=3840, height=2160, size_bytes=1024
            )
        )
        self._activate_bar_layout()
        button = self.top.target_button
        for child in (button.name_label, button.value_label):
            self.assertTrue(
                child.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            )
            _send_mouse_click(
                child,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                QPoint(child.width() // 2, child.height() // 2),
            )
            _APP.processEvents()
            self.assertTrue(self.top.target_menu.isVisible())
            self.top.close_open_menu()
            _APP.processEvents()

    def test_row1_fits_a_narrow_korean_window(self) -> None:
        """한글 720px 폭 창에서도 1줄 고정 조작이 넘치지 않는지 측정으로 검증(오프스크린은 글자가 네모)

        - 상단 바는 캔버스 폭을 따라가므로, 720px 창의 캔버스 폭에서 무대 틀 좌우 여백과 상단 바 여백을 뺀 값과 비교
        """
        from src.gui.compare.frame_compare_styles import build_compare_qss
        from src.gui.styles.palettes import DARK_PALETTE

        self.top.apply_theme(DARK_PALETTE)
        self.window.setStyleSheet(build_compare_qss(DARK_PALETTE))
        wrap = self.stage.canvas.parentWidget()
        assert wrap is not None
        wrap_layout = wrap.layout()
        assert wrap_layout is not None
        wrap_margins = wrap_layout.contentsMargins()
        side_margins = wrap_margins.left() + wrap_margins.right()
        canvas_width = layout.WINDOW_MIN_WIDTH_PX - side_margins
        container_layout = self.top.container.layout()
        assert container_layout is not None
        bar_margins = container_layout.contentsMargins()
        available = canvas_width - bar_margins.left() - bar_margins.right()
        self.assertGreater(available, 0)
        _APP.processEvents()
        self.assertLessEqual(self.top.first_row.minimumSize().width(), available)




if __name__ == "__main__":
    unittest.main(verbosity=2)

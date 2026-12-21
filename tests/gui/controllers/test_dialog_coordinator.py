"""비모달 창 조율자의 로그 버퍼 초기화, 최근 폴더 경고, 예외 규칙 팝오버 위치 추적 검증"""

import os
import tempfile
import unittest
from typing import cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint
from PyQt6.QtGui import QStandardItemModel
from PyQt6.QtWidgets import QApplication, QScrollArea, QScrollBar, QWidget

from src.core.config import ClassifierConfig
from src.gui.controllers import dialog_coordinator as module
from src.gui.controllers.dialog_coordinator import DialogCoordinator
from src.gui.widgets.header_bar import HeaderBar
from tests._gui_helpers import GuiTestCase, isolate_app_state, wait_until

_APP = QApplication.instance() or QApplication([])
# - QApplication.instance()의 스텁 반환형은 QCoreApplication이라 화면 조회는 앱 인스턴스로 받음
_APP_GUI = cast("QApplication", _APP)
_MISSING_DIR: str = "C:/gone_folder"


class DialogCoordinatorLogTests(GuiTestCase):
    """로그 이력 초기화와 존재하지 않는 최근 폴더 경고를 검증"""

    def setUp(self) -> None:
        self.parent = QWidget()
        self.parent.setGeometry(100, 100, 900, 600)
        self.parent.show()
        self.addCleanup(self.parent.close)
        _APP.processEvents()
        self.coordinator = DialogCoordinator(
            parent=self.parent,
            on_status=lambda _text: None,
            on_settings_applied=lambda _config, _root: None,
        )
        self.addCleanup(self.coordinator.close_all)

    def test_clear_logs_empties_the_buffer(self) -> None:
        """로그를 쌓은 뒤 작업 기록 창에서 비우면 화면과 보관 이력이 함께 비는지 검증"""
        self.coordinator.append_log("첫 줄")
        self.coordinator.append_log("둘째 줄")
        model = QStandardItemModel(self.parent)
        dialog = self.coordinator.show_log_dialog(
            export_model=model, base_dir_provider=lambda: ""
        )
        shown = dialog.text_edit.toPlainText()
        self.assertIn("첫 줄", shown)
        self.assertIn("둘째 줄", shown)

        dialog.log_panel.btn_clear.click()

        cleared = dialog.text_edit.toPlainText()
        self.assertNotIn("첫 줄", cleared)
        self.assertNotIn("둘째 줄", cleared)
        # - 이력이 남아 있으면 다시 연 창에 옛 줄이 나타나므로 재사용 창으로 보관 상태를 확인
        dialog.close()
        reopened = self.coordinator.show_log_dialog(
            export_model=model, base_dir_provider=lambda: ""
        )
        self.assertNotIn("첫 줄", reopened.text_edit.toPlainText())
        self.assertNotIn("둘째 줄", reopened.text_edit.toPlainText())

    def test_warn_missing_recent_dir_shows_a_warning_with_the_path(self) -> None:
        """없는 최근 폴더 경고가 부모 위젯, 제목, 경로를 담아 뜨는지 검증"""
        with mock.patch.object(module.QMessageBox, "warning") as warning:
            self.coordinator.warn_missing_recent_dir(_MISSING_DIR)

        warning.assert_called_once()
        parent, title, message = warning.call_args.args
        self.assertIs(parent, self.parent)
        self.assertEqual(title, "폴더를 찾을 수 없음")
        self.assertIn(_MISSING_DIR, message)


class DialogCoordinatorExceptionPopoverTests(GuiTestCase):
    """예외 규칙 팝오버가 헤더 바 버튼 또는 창 가운데를 기준으로 열리고 따라가는지 검증"""

    def setUp(self) -> None:
        self.parent = QWidget()
        self.parent.setGeometry(100, 100, 900, 600)
        self.parent.show()
        self.addCleanup(self.parent.close)
        _APP.processEvents()
        self.coordinator = DialogCoordinator(
            parent=self.parent,
            on_status=lambda _text: None,
            on_settings_applied=lambda _config, _root: None,
        )
        self.addCleanup(self.coordinator.close_all)

    def _open(self) -> module.ExceptionRulesDialog:
        dialog = self.coordinator.open_exception_editor(["sample"], [])
        _APP.processEvents()
        return dialog

    def test_anchor_point_sits_below_the_header_button(self) -> None:
        """헤더 바 버튼이 보이면 그 아래 간격만큼 내린 좌표와 토글 영역을 내는지 검증"""
        header = HeaderBar(parent=self.parent)
        header.setGeometry(0, 0, 820, 44)
        header.show()
        _APP.processEvents()
        dialog = self._open()

        point = self.coordinator._exception_anchor_point(dialog)

        self.assertIsNotNone(point)
        assert point is not None
        button_rect = dialog._toggle_rect_global
        self.assertTrue(button_rect.isValid())
        self.assertEqual(point.y(), button_rect.bottom() + module.EXCEPTION_POPOVER_GAP_PX)
        self.assertTrue(dialog.isVisible())
        self.assertIsNotNone(dialog._anchor_provider)

    def _expected_center_x(self, dialog: module.ExceptionRulesDialog) -> int:
        """창 가운데를 기준으로 놓은 팝오버 좌상단 x. 화면과 창의 교차 경계 안으로 보정한 값

        - 오프스크린 화면이 창보다 좁으면 경계 오른쪽 끝에 맞춰 안쪽으로 밀리므로 보정값으로 비교
        """
        screen = _APP_GUI.primaryScreen()
        assert screen is not None
        bounds = dialog._bounds_rect(screen.availableGeometry())
        assert bounds is not None
        center_x = self.parent.frameGeometry().center().x()
        return max(
            bounds.left(),
            min(center_x - module.POPOVER_WIDTH_PX // 2, bounds.right() - dialog.width() + 1),
        )

    def test_missing_header_button_falls_back_to_the_window_center(self) -> None:
        """헤더 바가 없으면 토글 영역을 비우고 창 가운데를 기준으로 여는지 검증"""
        dialog = self._open()

        self.assertIsNone(self.coordinator._exception_anchor_point(dialog))
        self.assertTrue(dialog._toggle_rect_global.isNull())
        self.assertTrue(dialog.isVisible())
        self.assertIsNotNone(dialog._anchor_provider)
        self.assertEqual(
            dialog.mapToGlobal(QPoint(0, 0)).x(), self._expected_center_x(dialog)
        )

    def test_set_tuner_busy_locks_open_exception_editor(self) -> None:
        """작업 중 잠금 상태가 열린 예외 규칙 편집기와 줄 조작부에 전달되는지 검증"""
        dialog = self._open()
        applied: list[tuple[list[str], list[str]]] = []
        dialog.rules_applied.connect(lambda a, b: applied.append((a, b)))
        self.coordinator.set_tuner_busy(True)
        self.assertFalse(dialog.input_rule.isEnabled())
        for row in dialog.rule_rows():
            self.assertFalse(row.switch.isEnabled())
            self.assertFalse(row.text.isEnabled())
            self.assertFalse(row.btn_delete.isEnabled())
        self.assertFalse(dialog.add_rule("other"))
        self.assertEqual(applied, [])
        self.coordinator.set_tuner_busy(False)
        self.assertTrue(dialog.input_rule.isEnabled())
        for row in dialog.rule_rows():
            self.assertTrue(row.switch.isEnabled())
            self.assertTrue(row.text.isEnabled())
            self.assertTrue(row.btn_delete.isEnabled())
        self.assertTrue(dialog.add_rule("other"))
        self.assertEqual(applied[-1], (["sample", "other"], []))

    def test_window_center_popover_follows_the_parent_window(self) -> None:
        """헤더 바 없이 연 팝오버가 부모 창을 옮기면 새 창 가운데를 기준으로 다시 놓이는지 검증

        - 오프스크린 창의 프레임 사각형은 첫 표시 뒤에 확정되므로 절대 이동량 대신 두 시점의 가운데와 비교
        - 표시와 이동 반영은 이벤트 처리를 거쳐 확정되므로 한 번의 처리로 단정하지 않고 조건이 될 때까지 기다림
        """
        dialog = self._open()
        self.assertTrue(
            wait_until(lambda: dialog.mapToGlobal(QPoint(0, 0)).x() == self._expected_center_x(dialog))
        )
        before_x = dialog.mapToGlobal(QPoint(0, 0)).x()

        self.parent.move(-200, 140)
        self.assertTrue(
            wait_until(lambda: dialog.mapToGlobal(QPoint(0, 0)).x() == self._expected_center_x(dialog))
        )

        after_x = dialog.mapToGlobal(QPoint(0, 0)).x()
        self.assertLess(after_x, before_x)
        self.assertEqual(after_x, self._expected_center_x(dialog))
        self.assertTrue(dialog.isVisible())


class DialogCoordinatorSettingsScrollTests(GuiTestCase):
    """설정 창을 다시 열 때 마지막 페이지의 세로 스크롤이 복원되는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        isolate_app_state(self, self._tmp.name)
        self.parent = QWidget()
        self.parent.setGeometry(100, 100, 900, 600)
        self.parent.show()
        self.addCleanup(self.parent.close)
        _APP.processEvents()
        self.coordinator = DialogCoordinator(
            parent=self.parent,
            on_status=lambda _text: None,
            on_settings_applied=lambda _config, _root: None,
        )
        self.addCleanup(self.coordinator.close_all)

    def _open(self) -> module.SettingsDialog:
        dialog = self.coordinator.open_settings(
            ClassifierConfig(),
            self._tmp.name,
            active_tab=module.SettingsDialog.TAB_RESOLUTION,
        )
        _APP.processEvents()
        return dialog

    def _bar(self, dialog: module.SettingsDialog) -> QScrollBar:
        """해상도 및 분석 페이지의 세로 스크롤 막대"""
        page = dialog.tab_widget.widget(module.SettingsDialog.TAB_RESOLUTION)
        assert page is not None
        scroll = page.findChild(QScrollArea)
        assert scroll is not None
        bar = scroll.verticalScrollBar()
        assert bar is not None
        return bar

    def test_second_open_restores_the_scroll_of_the_last_page(self) -> None:
        """첫 창에서 스크롤한 페이지 값을 창을 닫은 뒤 새로 열어도 복원하는지 검증"""
        first = self._open()
        bar = self._bar(first)
        self.assertTrue(wait_until(lambda: bar.maximum() > 0))
        bar.setValue(80)
        scrolled = bar.value()
        self.assertGreater(scrolled, 0)

        first.close()
        _APP.processEvents()
        self.coordinator._settings_dialog = None

        second = self._open()

        self.assertIsNot(second, first)
        self.assertEqual(self._bar(second).value(), scrolled)


if __name__ == "__main__":
    unittest.main()

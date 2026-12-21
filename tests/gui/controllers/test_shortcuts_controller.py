"""단축키 컨트롤러의 직접 지정 팝업 메뉴 구성과 명령 연결 검증"""

import os
import unittest
from typing import cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication, QLineEdit, QMenu, QPlainTextEdit, QSpinBox, QTextEdit, QWidget

from src.core.config import ClassifierConfig
from src.core.models import VideoEvaluation
from src.gui.controllers.shortcuts_controller import ShortcutHost, ShortcutsController, _is_text_input
from src.gui.menus.scale_algorithm_menu import SCALE_ALGORITHM_AUTO_LABEL
from src.gui.table.table_context_menu import set_scale_algorithm_applier
from src.gui.table.table_model import VideoTableModel
from tests._factories import make_eval, make_video

_APP = QApplication.instance() or QApplication([])


class _View:
    """선택 평가와 지정 요청을 기록하는 표 뷰 대역"""

    def __init__(self) -> None:
        self.evals = [make_eval(video=make_video(filename="a.mp4"))]
        self.table_model = VideoTableModel(config=ClassifierConfig())
        self.scale_calls: list[str | None] = []

    def get_selected_evaluations(self) -> list[VideoEvaluation]:
        return list(self.evals)

    def set_scale_algorithm_for(
        self, evals: list[VideoEvaluation] | None = None, value: str | None = None
    ) -> int:
        self.scale_calls.append(value)
        return len(self.evals)

    def viewport(self) -> QWidget:
        """선택이 없을 때 쓰는 표 위쪽 기준을 계산하도록 실제 위젯을 돌려줌"""
        return _VIEWPORT

    def selectionModel(self) -> None:
        """선택 행이 없는 상태를 흉내 냄"""
        return None

    def mapToGlobal(self, point: QPoint) -> QPoint:
        return point


_VIEWPORT = QWidget()
_VIEWPORT.resize(200, 100)


def _controller(view: _View) -> ShortcutsController:
    """팝업 구성에 필요한 호스트만 채운 컨트롤러(단축키 해석은 기본값)"""
    controller = ShortcutsController.__new__(ShortcutsController)
    host = mock.Mock(
        spec=[
            "window",
            "menu",
            "session",
            "header_bar",
            "top_area",
            "filter_bar",
            "footer_bar",
            "table_view",
            "dialogs",
            "is_busy",
            "request_manual_target",
            "refresh_after_restore",
            "refresh_folder",
            "set_theme_mode",
            "clear_manual_targets",
            "clear_column_filters",
            "notify",
            "toggle_compare",
            "sync_preset",
        ]
    )
    host.table_view = view
    host.is_busy = lambda: False
    host.request_manual_target = lambda value: True
    host.window = None
    controller._host = cast("ShortcutHost", host)
    controller._effective = {"scale_algorithm.open_menu": ""}
    controller._hidden_actions = {}
    return controller


class PopupMenuTests(unittest.TestCase):
    """두 직접 지정 팝업이 같은 진입점에서 메뉴를 채우고 지정을 표 뷰로 넘기는지 검증"""

    def setUp(self) -> None:
        self.view = _View()
        self.controller = _controller(self.view)

    def _popup(self, name: str) -> QMenu:
        shown: list[QMenu] = []
        with mock.patch.object(QMenu, "popup", new=lambda menu, *_a: shown.append(menu)):
            getattr(self.controller, name)()
        self.assertEqual(len(shown), 1)
        menu = shown[0]
        self.addCleanup(menu.deleteLater)
        return menu

    def test_manual_target_popup_is_filled_and_busy_disables_items_with_reason(self) -> None:
        """출력 해상도 팝업이 항목을 채우고, 작업 중에는 두 팝업 항목을 사유 툴팁과 함께 비활성으로 두는지 검증"""
        from src.gui.menus.manual_target_menu import MANUAL_TARGET_BUSY_TIP

        menu = self._popup("popup_manual_target_menu")
        texts = [action.text() for action in menu.actions() if not action.isSeparator()]
        self.assertIn(SCALE_ALGORITHM_AUTO_LABEL, texts)
        self.assertIsInstance(menu, QMenu)
        cast("mock.Mock", self.controller._host).is_busy = lambda: True
        for name in ("popup_manual_target_menu", "popup_scale_algorithm_menu"):
            busy_menu = self._popup(name)
            actions = [action for action in busy_menu.actions() if not action.isSeparator()]
            self.assertTrue(actions)
            for action in actions:
                self.assertFalse(action.isEnabled(), action.text())
                self.assertEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP, action.text())

    def test_manual_target_shortcut_status_line_follows_the_request_result(self) -> None:
        """직접 지정 단축키가 요청이 거절되면 지정 완료 상태 문구를 쓰지 않는지 검증"""
        host = cast("mock.Mock", self.controller._host)
        host.request_manual_target = lambda value: False
        self.assertFalse(self.controller.trigger_manual_target("720p"))
        host.footer_bar.set_status_text.assert_not_called()
        host.request_manual_target = lambda value: True
        self.assertTrue(self.controller.trigger_manual_target("720p"))
        message = host.footer_bar.set_status_text.call_args.args[0]
        self.assertIn("1개 영상에 지정했습니다", message)

    def test_manual_target_popup_shows_the_encode_designation_items_on_top(self) -> None:
        """직접 지정 팝업이 인코딩 지정, 인코딩 제외를 맨 위 최상위 항목으로 보여 주는지 검증"""
        from src.gui.menus.manual_target_menu import ENCODE_DESIGNATION_LABEL, ENCODE_EXCLUDE_LABEL

        menu = self._popup("popup_manual_target_menu")
        texts = [action.text() for action in menu.actions() if not action.isSeparator()]
        self.assertEqual(texts[:2], [ENCODE_DESIGNATION_LABEL, ENCODE_EXCLUDE_LABEL])
        self.assertTrue(menu.actions()[0].isCheckable())


        """크기 조절 방식 팝업이 선택 값을 등록된 지정 처리 함수로 넘기는지 검증"""
        applied: list[tuple[list[VideoEvaluation], str | None]] = []
        set_scale_algorithm_applier(lambda evals, value: applied.append((evals, value)))
        self.addCleanup(set_scale_algorithm_applier, None)
        menu = self._popup("popup_scale_algorithm_menu")
        texts = [action.text() for action in menu.actions() if not action.isSeparator()]
        self.assertEqual(texts[0], SCALE_ALGORITHM_AUTO_LABEL)
        next(action for action in menu.actions() if action.text() == "란초스").trigger()
        self.assertEqual(applied, [(self.view.evals, "lanczos")])

    def test_scale_algorithm_popup_shows_tooltips(self) -> None:
        """크기 조절 방식 팝업 항목이 호버 툴팁을 표시하도록 설정됨을 검증"""
        menu = self._popup("popup_scale_algorithm_menu")
        self.assertTrue(menu.toolTipsVisible())

    def test_open_handlers_delegate_to_the_popups(self) -> None:
        """숨김 명령 처리기가 각 팝업 열기로 이어지는지 검증"""
        with mock.patch.object(ShortcutsController, "popup_manual_target_menu") as manual, mock.patch.object(
            ShortcutsController, "popup_scale_algorithm_menu"
        ) as scale:
            self.controller._hidden_handler("manual_target.open_menu")()
            self.controller._hidden_handler("scale_algorithm.open_menu")()
        manual.assert_called_once_with()
        scale.assert_called_once_with()

    def test_popup_anchor_uses_the_table_top_without_a_selection(self) -> None:
        """선택 행이 없으면 표 위쪽 가운데를 팝업 기준점으로 삼는지 검증"""
        anchor = self.controller._popup_anchor()
        self.assertGreaterEqual(anchor.x(), 0)


class TextInputGuardTests(unittest.TestCase):
    """앱 되돌리기와 입력창 되돌리기를 가르는 텍스트 입력창 판정 검증"""

    def test_editable_text_widgets_are_text_inputs(self) -> None:
        """줄 편집기와 여러 줄 편집기는 입력창으로 보는지 검증"""
        for widget in (QLineEdit(), QTextEdit(), QPlainTextEdit()):
            self.addCleanup(widget.deleteLater)
            self.assertTrue(_is_text_input(widget))

    def test_spin_box_inner_editor_and_other_widgets_are_not(self) -> None:
        """스핀박스 안쪽 편집칸, 일반 위젯, None은 앱 되돌리기 대상으로 두는지 검증"""
        spin = QSpinBox()
        self.addCleanup(spin.deleteLater)
        self.assertFalse(_is_text_input(spin.lineEdit()))
        plain = QWidget()
        self.addCleanup(plain.deleteLater)
        self.assertFalse(_is_text_input(plain))
        self.assertFalse(_is_text_input(None))


if __name__ == "__main__":
    unittest.main()

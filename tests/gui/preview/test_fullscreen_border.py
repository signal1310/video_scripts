"""전체화면에서 팝업이 보이도록 미리 보기 창을 준비하는 절차 검증"""

import os
import unittest
from typing import TYPE_CHECKING, cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.gui.preview import fullscreen_border
from src.gui.preview.fullscreen_border import FULLSCREEN_BORDER_PROPERTY, prepare_fullscreen_border
from tests._gui_helpers import GuiTestCase, make_preview_window

if TYPE_CHECKING:
    from PyQt6.QtWidgets import QWidget

_APP = QApplication.instance() or QApplication([])


class PrepareFullscreenBorderTests(unittest.TestCase):
    """네이티브 창 옵션을 켜고 다시 만드는 순서"""

    def test_windows_sets_the_option_then_recreates_the_native_window(self) -> None:
        """OpenGL 자식을 숨겨 둔 뒤 창 속성을 켜고 네이티브 창만 다시 만듦"""
        window = mock.Mock()
        handle = window.windowHandle.return_value
        with (
            mock.patch.object(fullscreen_border, "_platform_name", return_value="windows"),
            mock.patch.object(fullscreen_border, "QOpenGLWidget") as surface,
        ):
            self.assertTrue(prepare_fullscreen_border(cast("QWidget", window)))
        surface.assert_called_once_with(window)
        surface.return_value.hide.assert_called_once_with()
        window.winId.assert_called_once_with()
        self.assertEqual(
            handle.method_calls,
            [mock.call.setProperty(FULLSCREEN_BORDER_PROPERTY, True), mock.call.destroy(), mock.call.create()],
        )

    def test_missing_window_handle_changes_nothing(self) -> None:
        """네이티브 창 객체가 없으면 거짓을 돌려줌"""
        window = mock.Mock()
        window.windowHandle.return_value = None
        with (
            mock.patch.object(fullscreen_border, "_platform_name", return_value="windows"),
            mock.patch.object(fullscreen_border, "QOpenGLWidget"),
        ):
            self.assertFalse(prepare_fullscreen_border(cast("QWidget", window)))

    def test_other_platform_touches_nothing(self) -> None:
        """다른 플랫폼에서는 창에 손대지 않음"""
        window = mock.Mock()
        with mock.patch.object(fullscreen_border, "_platform_name", return_value="xcb"):
            self.assertFalse(prepare_fullscreen_border(cast("QWidget", window)))
        self.assertEqual(window.method_calls, [])


class PreviewWindowPreparationTests(GuiTestCase):
    """미리 보기 창이 처음 표시하기 전에 준비하는지"""

    def test_window_is_prepared_once_while_still_hidden(self) -> None:
        """창 생성 때 한 번만, 표시하기 전에 부름"""
        hidden: list[bool] = []
        with mock.patch.object(
            fullscreen_border,
            "prepare_fullscreen_border",
            side_effect=lambda window: hidden.append(not window.isVisible()),
        ) as prepare:
            window = make_preview_window()
            self.addCleanup(window.deleteLater)
        prepare.assert_called_once_with(window)
        self.assertEqual(hidden, [True])


if __name__ == "__main__":
    unittest.main()

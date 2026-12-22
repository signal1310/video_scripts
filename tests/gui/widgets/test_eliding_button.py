"""말줄임 누름 버튼의 전체 문구 보관, 폭 정책, 툴팁, 다시 줄이기, 권장 폭을 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QWidget

from src.gui.settings.setting_controls import RESET_ICON_SIZE
from src.gui.styles.icons import get_icon
from src.gui.styles.palettes import LIGHT_PALETTE
from src.gui.styles.stylesheet import build_stylesheet
from src.gui.widgets.eliding_button import ElidingPushButton

_APP = QApplication.instance() or QApplication([])
_LONG_TEXT: str = "사용할 수 없음: FFmpeg를 찾을 수 없습니다. 설정에서 경로를 지정하세요"


class ElidingPushButtonTests(unittest.TestCase):
    """말줄임 누름 버튼의 동작 검증"""

    def _button(self, text: str = _LONG_TEXT) -> ElidingPushButton:
        button = ElidingPushButton(text)
        self.addCleanup(button.deleteLater)
        return button

    def test_full_text_is_kept_and_minimum_width_is_free(self) -> None:
        """전체 문구를 보관하고 최소 폭을 비워 좁은 자리에서 줄어들게 하는지 검증"""
        button = self._button()
        self.assertEqual(button.full_text, _LONG_TEXT)
        self.assertEqual(button.minimumSizeHint().width(), 0)
        self.assertGreater(button.minimumSizeHint().height(), 0)

    def test_narrow_width_elides_and_prepends_the_full_text_to_the_tooltip(self) -> None:
        """좁은 폭에서 문구를 줄이고 전체 문구를 툴팁 앞에 붙이는지 검증"""
        button = self._button()
        button.set_tooltip_text("안내")
        button.resize(120, button.sizeHint().height())
        button.show()
        _APP.processEvents()

        self.assertNotEqual(button.text(), _LONG_TEXT)
        self.assertTrue(button.text().endswith("…"))
        self.assertTrue(button.toolTip().startswith(_LONG_TEXT))
        self.assertTrue(button.toolTip().endswith("안내"))

    def test_wide_width_keeps_the_full_text_and_plain_tooltip(self) -> None:
        """넓은 폭에서는 문구를 줄이지 않고 툴팁도 그대로 두는지 검증"""
        button = self._button()
        button.set_tooltip_text("안내")
        button.show()
        button.resize(900, button.sizeHint().height())
        _APP.processEvents()

        self.assertEqual(button.text(), _LONG_TEXT)
        self.assertEqual(button.toolTip(), "안내")

    def test_setting_the_full_text_again_re_elides_at_the_current_width(self) -> None:
        """문구를 다시 지정하면 지금 폭에 맞춰 다시 줄이거나 그대로 두는지 검증"""
        button = self._button()
        button.resize(120, button.sizeHint().height())
        button.show()
        _APP.processEvents()

        button.set_full_text("사용 가능: FFmpeg (VMAF 지원)")

        self.assertEqual(button.full_text, "사용 가능: FFmpeg (VMAF 지원)")
        self.assertTrue(button.text().endswith("…"))
        self.assertNotEqual(button.text(), button.full_text)

    def test_size_hint_uses_the_whole_text_even_when_displayed_elided(self) -> None:
        """표시 문구가 줄어도 권장 폭은 전체 문구 기준으로 유지되는지 검증"""
        button = self._button()
        button.resize(120, button.sizeHint().height())
        button.show()
        _APP.processEvents()

        self.assertGreaterEqual(button.sizeHint().width(), button.width())

    def test_icon_change_re_elides_at_the_current_width(self) -> None:
        """아이콘을 없애 글자 영역이 넓어지면 그 폭으로 다시 줄이는지 검증"""
        button = self._button()
        button.setIcon(get_icon("check-circle", size=RESET_ICON_SIZE))
        button.show()
        button.resize(320, button.sizeHint().height())
        _APP.processEvents()
        with_icon = button.text()

        button.setIcon(QIcon())

        self.assertGreaterEqual(len(button.text()), len(with_icon))
        self.assertNotEqual(button.text(), with_icon)

    def test_badge_with_stylesheet_shows_longer_full_text_after_relayout(self) -> None:
        """배지 스타일에서 긴 문구로 바꿔 배치하면 남는 폭만큼 늘어나 전체 문구를 보여 주는지 검증"""
        host = QWidget()
        self.addCleanup(host.deleteLater)
        host.setStyleSheet(build_stylesheet(LIGHT_PALETTE))
        row = QHBoxLayout(host)
        row.addStretch(1)
        button = ElidingPushButton("FFmpeg 상태 확인 중", host)
        self.addCleanup(button.deleteLater)
        button.setObjectName("FfmpegStatusBadge")
        row.addWidget(button)
        host.resize(600, 48)
        host.show()
        _APP.processEvents()

        button.set_full_text("사용 가능: FFmpeg (VMAF 지원)")
        row.activate()
        _APP.processEvents()

        self.assertEqual(button.text(), button.full_text)

    def test_badge_with_stylesheet_elides_at_narrow_width_with_full_text_tooltip(self) -> None:
        """좁은 폭에서는 배지 문구가 말줄임되고 전체 문구가 툴팁에 남는지 검증"""
        button = ElidingPushButton()
        self.addCleanup(button.deleteLater)
        button.setObjectName("FfmpegStatusBadge")
        button.setStyleSheet(build_stylesheet(LIGHT_PALETTE))
        button.set_tooltip_text("안내")
        button.show()
        button.set_full_text("사용 가능: FFmpeg (VMAF 지원)")
        button.resize(120, button.sizeHint().height())
        _APP.processEvents()

        self.assertNotEqual(button.text(), button.full_text)
        self.assertTrue(button.text().endswith("…"))
        self.assertTrue(button.toolTip().startswith(button.full_text))
        self.assertTrue(button.toolTip().endswith("안내"))

    def test_refresh_text_reapplies_elision(self) -> None:
        """스타일이 바뀐 뒤 다시 줄이기를 요청하면 지금 폭 기준으로 문구를 맞추는지 검증"""
        button = self._button()
        button.resize(120, button.sizeHint().height())
        button.show()
        _APP.processEvents()
        button.setText(_LONG_TEXT)

        button.refresh_text()

        self.assertTrue(button.text().endswith("…"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

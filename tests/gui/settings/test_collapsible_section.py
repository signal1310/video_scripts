"""접이식 섹션 헤더의 클릭, 키보드 토글, 자동 반복 무시, 접근성 이름 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QLabel

from src.gui.settings.collapsible_section import CollapsibleSection, TwistieHeader
from src.gui.styles.palettes import DARK_PALETTE

_APP = QApplication.instance() or QApplication([])


def _mouse_press(widget: TwistieHeader, button: Qt.MouseButton) -> None:
    """위젯에 마우스 누름 이벤트를 직접 보냄"""
    event = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(4.0, 4.0),
        QPointF(4.0, 4.0),
        button,
        button,
        Qt.KeyboardModifier.NoModifier,
    )
    widget.mousePressEvent(event)


def _key_press(widget: TwistieHeader, key: Qt.Key, auto_repeat: bool = False) -> None:
    """위젯에 키 누름 이벤트를 직접 보냄"""
    widget.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            key,
            Qt.KeyboardModifier.NoModifier,
            "",
            auto_repeat,
        )
    )


class TwistieHeaderTests(unittest.TestCase):
    """헤더가 마우스와 키보드로 토글을 요청하는지 검증"""

    def setUp(self) -> None:
        self.header = TwistieHeader("제목")
        self.addCleanup(self.header.deleteLater)
        self.clicks: list[bool] = []
        self.header.clicked.connect(lambda: self.clicks.append(True))

    def test_header_has_a_noun_phrase_accessible_name(self) -> None:
        """헤더 접근성 이름이 섹션 제목과 지금 누르면 일어날 동작을 알리는지 검증"""
        self.assertEqual(self.header.accessibleName(), "제목 펼치기")
        self.assertEqual(self.header.focusPolicy(), Qt.FocusPolicy.StrongFocus)

    def test_left_click_emits_once_and_right_click_does_not(self) -> None:
        """왼쪽 클릭만 토글 요청을 내는지 검증"""
        _mouse_press(self.header, Qt.MouseButton.RightButton)
        self.assertEqual(self.clicks, [])
        _mouse_press(self.header, Qt.MouseButton.LeftButton)
        self.assertEqual(self.clicks, [True])

    def test_space_and_enter_toggle_but_hold_repeat_is_ignored(self) -> None:
        """Space, Enter는 토글을 요청하고 자동 반복 입력은 무시하는지 검증"""
        _key_press(self.header, Qt.Key.Key_Space)
        _key_press(self.header, Qt.Key.Key_Return)
        _key_press(self.header, Qt.Key.Key_Enter)
        self.assertEqual(self.clicks, [True, True, True])
        _key_press(self.header, Qt.Key.Key_Space, auto_repeat=True)
        self.assertEqual(self.clicks, [True, True, True])
        # - 토글과 무관한 키는 요청을 내지 않음
        _key_press(self.header, Qt.Key.Key_A)
        self.assertEqual(self.clicks, [True, True, True])

    def test_auto_repeat_guard_covers_only_the_toggle_keys(self) -> None:
        """자동 반복 이동 키는 수락하지 않고 넘겨 스크롤, 포커스 이동을 막지 않는지 검증"""
        # - 토글 키의 자동 반복은 한 번만 처리하도록 수락 상태로 닫음
        repeat_space = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Space,
            Qt.KeyboardModifier.NoModifier,
            "",
            True,
        )
        self.header.keyPressEvent(repeat_space)
        self.assertTrue(repeat_space.isAccepted())
        self.assertEqual(self.clicks, [])
        # - 이동 키의 자동 반복은 기본 구현으로 넘겨 수락 상태로 닫지 않음
        for key in (Qt.Key.Key_PageDown, Qt.Key.Key_Down, Qt.Key.Key_Tab):
            repeat_move = QKeyEvent(
                QKeyEvent.Type.KeyPress,
                key,
                Qt.KeyboardModifier.NoModifier,
                "",
                True,
            )
            repeat_move.setAccepted(False)
            self.header.keyPressEvent(repeat_move)
            self.assertFalse(repeat_move.isAccepted(), key)
        self.assertEqual(self.clicks, [])


class CollapsibleSectionTests(unittest.TestCase):
    """섹션의 펼침 상태 전환과 테마 반영을 검증"""

    def setUp(self) -> None:
        self.section = CollapsibleSection("제목", "설명", is_expanded=False)
        self.addCleanup(self.section.deleteLater)

    def test_toggle_flips_state_and_visibility(self) -> None:
        """토글이 본문 표시, 펼침 상태, 상태별 접근성 이름을 함께 바꾸는지 검증"""
        toggled: list[bool] = []
        self.section.toggled.connect(toggled.append)
        self.assertFalse(self.section.is_expanded())
        self.assertEqual(self.section.header.accessibleName(), "제목 펼치기")
        self.section.toggle()
        self.assertTrue(self.section.is_expanded())
        self.assertFalse(self.section.content_widget.isHidden())
        self.assertEqual(self.section.header.accessibleName(), "제목 접기")
        self.section.header.clicked.emit()
        self.assertFalse(self.section.is_expanded())
        self.assertEqual(self.section.header.accessibleName(), "제목 펼치기")
        self.assertEqual(toggled, [True, False])

    def test_theme_change_repaints_the_chevron(self) -> None:
        """테마를 바꾸면 화살표 아이콘을 새 팔레트로 다시 그리는지 검증"""
        self.section.set_expanded(True)
        self.section.apply_theme(DARK_PALETTE)
        pixmap = self.section.lbl_chevron.pixmap()
        assert pixmap is not None
        self.assertFalse(pixmap.isNull())

    def test_add_widget_puts_content_in_the_body(self) -> None:
        """본문 위젯이 접이식 본문 배치에 들어가는지 검증"""
        label = QLabel("본문")
        self.addCleanup(label.deleteLater)
        self.section.add_widget(label)
        self.assertEqual(self.section.content_layout.count(), 1)
        item = self.section.content_layout.itemAt(0)
        assert item is not None
        self.assertIs(item.widget(), label)


class CollapsibleSectionSummaryTests(unittest.TestCase):
    """헤더 요약 문장 라벨의 줄바꿈, 툴팁, 갱신, 생략 조건 검증"""

    _SUMMARY = "H.264 1280x720, 30fps, 화질 기준값 22.0에서 1,500 kbps"

    def test_summary_label_wraps_and_shows_full_text_as_tooltip(self) -> None:
        """요약 라벨이 줄바꿈을 허용하고 툴팁에 전문을 담는지 검증"""
        section = CollapsibleSection("기준 영상", is_expanded=True, summary=self._SUMMARY)
        self.addCleanup(section.deleteLater)
        label = section.lbl_summary
        assert label is not None
        self.assertTrue(label.wordWrap())
        self.assertEqual(label.text(), self._SUMMARY)
        self.assertEqual(label.toolTip(), self._SUMMARY)
        self.assertFalse(label.isHidden())

    def test_summary_stays_visible_when_the_section_collapses(self) -> None:
        """요약 라벨이 본문이 아니라 헤더에 있어 접힌 상태에서도 보이는지 검증"""
        section = CollapsibleSection("기준 영상", is_expanded=True, summary=self._SUMMARY)
        self.addCleanup(section.deleteLater)
        section.toggle()
        label = section.lbl_summary
        assert label is not None
        self.assertFalse(section.is_expanded())
        self.assertFalse(label.isHidden())
        self.assertFalse(section.content_widget.isVisible())

    def test_set_summary_updates_the_text_and_the_tooltip(self) -> None:
        """set_summary가 라벨 문구와 툴팁을 함께 바꾸는지 검증"""
        section = CollapsibleSection("기준 영상", summary=self._SUMMARY)
        self.addCleanup(section.deleteLater)
        label = section.lbl_summary
        assert label is not None
        new_text = "AV1 1920x1080, 60fps, 화질 기준값 22.0에서 3,000 kbps"
        section.set_summary(new_text)
        self.assertEqual(label.text(), new_text)
        self.assertEqual(label.toolTip(), new_text)

    def test_section_without_a_summary_has_no_summary_label(self) -> None:
        """요약 없이 만든 구역에 요약 라벨을 두지 않는지 검증"""
        section = CollapsibleSection("제목", "설명")
        self.addCleanup(section.deleteLater)
        self.assertIsNone(section.lbl_summary)
        self.assertIsNone(section.findChild(QLabel, "TwistieSummary"))


class CollapsibleSectionHeaderTooltipTests(unittest.TestCase):
    """헤더 툴팁 설정이 접기 헤더 위에 그대로 붙는지 검증"""

    _TOOLTIP = "기준 영상은 판정의 잣대로 삼는 영상입니다."

    def test_set_header_tooltip_lands_on_the_collapse_header(self) -> None:
        """set_header_tooltip이 접기 헤더 위젯의 툴팁을 바꾸는지 검증"""
        section = CollapsibleSection("기준 영상")
        self.addCleanup(section.deleteLater)
        self.assertEqual(section.header.toolTip(), "")
        section.set_header_tooltip(self._TOOLTIP)
        self.assertEqual(section.header.toolTip(), self._TOOLTIP)
        # - 헤더 안 라벨은 마우스 이벤트를 헤더로 넘기므로 헤더 위에서 툴팁이 뜸
        self.assertTrue(section.lbl_title.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))


if __name__ == "__main__":
    unittest.main(verbosity=2)

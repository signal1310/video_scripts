"""해상도 한 행(너비, 높이 복합 입력)과 캐리어 행의 배치, 변경 알림, 복원 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget

from src.core.config import BitrateModelConfig
from src.gui.settings.baseline_bitrate_link import (
    BASE_HEIGHT_ROW_KEY,
    BASE_WIDTH_ROW_KEY,
)
from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.resolution_pair_editor import (
    RESOLUTION_CARRIER_KEYS,
    ResolutionCarrierRow,
    ResolutionPairEditor,
    ResolutionSettingRow,
    make_resolution_row,
)
from src.gui.settings.setting_row import SettingRow
from src.gui.settings.settings_advanced_cards import build_bitrate_base_card
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])

_DESC = "비트레이트 모델이 기준으로 삼는 해상도입니다."
_HEIGHT_DESC = "해상도 높이를 바꾸면 화면 면적이 달라집니다."
# - 기준 영상 구역이 실제로 놓이는 카드 내용 폭 세 가지(좁은 창, 기본 창, 넓은 창)
_CARD_WIDTHS: tuple[int, ...] = (368, 396, 520)


def _build_rows() -> tuple[dict[str, SettingRow], ResolutionSettingRow, QWidget]:
    rows: dict[str, SettingRow] = {}
    host = QWidget()
    layout = QVBoxLayout(host)
    row = make_resolution_row(rows, layout, "해상도", _DESC, _HEIGHT_DESC)
    return rows, row, host


class ResolutionPairEditorTests(unittest.TestCase):
    """복합 입력이 두 스핀을 한 줄에 묶는지 검증"""

    def test_pair_editor_holds_both_spins(self) -> None:
        """복합 입력이 너비, 높이 스핀을 모두 담는지 검증"""
        _rows, row, host = _build_rows()
        self.addCleanup(host.deleteLater)
        pair = row.editor
        self.assertIsInstance(pair, ResolutionPairEditor)
        assert isinstance(pair, ResolutionPairEditor)
        self.assertIs(pair.width_spin, row.width_spin)
        self.assertIs(pair.height_spin, row.height_spin)
        self.assertIs(row.value_widget, row.width_spin)


class ResolutionSettingRowTests(unittest.TestCase):
    """해상도 행의 변경 알림, 기본값 판정, 복원 검증"""

    def setUp(self) -> None:
        self.rows, self.row, self.host = _build_rows()
        self.addCleanup(self.host.deleteLater)
        self.changes: list[bool] = []
        self.row.value_changed.connect(lambda: self.changes.append(True))

    def test_changing_the_width_marks_the_row_changed(self) -> None:
        """너비 스핀이 바뀌면 행 값 변경을 알리는지 검증"""
        self.assertTrue(self.row.is_default_value())
        self.row.width_spin.setValue(1920)
        self.assertEqual(self.changes, [True])
        self.assertFalse(self.row.is_default_value())

    def test_changing_the_height_marks_the_row_changed(self) -> None:
        """높이 스핀이 바뀌어도 같은 행의 값 변경으로 알리는지 검증"""
        self.row.height_spin.setValue(1080)
        self.assertEqual(self.changes, [True])
        self.assertFalse(self.row.is_default_value())

    def test_reset_restores_both_spins(self) -> None:
        """복원이 너비와 높이를 함께 기본값으로 되돌리는지 검증"""
        model = BitrateModelConfig()
        self.row.width_spin.setValue(model.base_width + 100)
        self.row.height_spin.setValue(model.base_height + 100)
        self.changes.clear()
        self.row.btn_reset.click()
        self.assertEqual(self.row.width_spin.value(), model.base_width)
        self.assertEqual(self.row.height_spin.value(), model.base_height)
        self.assertTrue(self.row.is_default_value())
        # - 복원도 행 값 변경으로 알려 저장 경로를 태움
        self.assertEqual(self.changes, [True])

    def test_carrier_row_is_hidden_and_carries_the_height_spin(self) -> None:
        """높이 키가 화면에 없는 캐리어 행으로 등록되고 높이 스핀을 가리키는지 검증"""
        self.assertEqual(set(RESOLUTION_CARRIER_KEYS), {BASE_HEIGHT_ROW_KEY})
        carry = self.rows[BASE_HEIGHT_ROW_KEY]
        self.assertIsInstance(carry, ResolutionCarrierRow)
        self.assertTrue(carry.isHidden())
        self.assertIs(carry.value_widget, self.row.height_spin)
        self.assertEqual(carry.default_val, BitrateModelConfig().base_height)
        # - 캐리어 행은 스스로 값 변경을 알리지 않음(해상도 행이 한 번만 알림)
        carry_changes: list[bool] = []
        carry.value_changed.connect(lambda: carry_changes.append(True))
        self.row.height_spin.setValue(1080)
        self.assertEqual(carry_changes, [])


class ResolutionRowLayoutTests(GuiTestCase):
    """좁은 폭에서도 두 스핀이 같은 줄에 남는지 오프스크린 배치로 검증"""

    def _layout_card(self, width: int) -> ResolutionSettingRow:
        """카드 내용 폭을 맞춘 뒤 해상도 행을 돌려줌"""
        rows: dict[str, SettingRow] = {}
        card = build_bitrate_base_card(rows)
        self.addCleanup(card.deleteLater)
        section = card.findChild(CollapsibleSection)
        assert section is not None
        # - 구역은 접힌 채 시작하므로 행 배치를 재려면 먼저 펼침
        section.set_expanded(True)
        card.resize(width, 900)
        card.show()
        _APP.processEvents()
        card.setFixedWidth(width)
        _APP.processEvents()
        row = rows[BASE_WIDTH_ROW_KEY]
        assert isinstance(row, ResolutionSettingRow)
        return row

    def test_both_spins_share_one_line_at_narrow_content_widths(self) -> None:
        """카드 내용 폭 368, 396, 520에서 두 스핀이 같은 y에 놓이는지 검증"""
        for width in _CARD_WIDTHS:
            with self.subTest(width=width):
                self.row = self._layout_card(width)
                row = self.row
                width_y = row.width_spin.mapTo(row, QPoint(0, 0)).y()
                height_y = row.height_spin.mapTo(row, QPoint(0, 0)).y()
                self.assertEqual(width_y, height_y)
                # - 두 스핀이 서로 다른 x에 나란히 놓여 구분 글자로 갈라짐
                self.assertLess(
                    row.width_spin.mapTo(row, QPoint(0, 0)).x(),
                    row.height_spin.mapTo(row, QPoint(0, 0)).x(),
                )
                # - 네 자리 해상도 값이 입력란에서 잘리지 않게 스핀 폭이 값 폭(최소 크기 힌트) 이상임
                for spin in (row.width_spin, row.height_spin):
                    with self.subTest(spin=spin.edit.text()):
                        self.assertGreaterEqual(
                            spin.width(), spin.minimumSizeHint().width()
                        )
                        self.assertGreaterEqual(
                            spin.edit.width(),
                            spin.edit.fontMetrics().horizontalAdvance("1920"),
                        )

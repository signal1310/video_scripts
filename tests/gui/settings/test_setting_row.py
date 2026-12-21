"""설정 행의 제목/칩/컨트롤 배치 규칙 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication, QComboBox, QVBoxLayout, QWidget

from src.gui.settings.setting_row import SettingRow

_APP = QApplication.instance() or QApplication([])

# - 감사에서 제목이 세 줄로 쪼개졌다고 재현된 제목
LONG_TITLE: str = "10비트 색으로 저장(원본이 8비트 SDR일 때)"
# - 설정 창 폭 460, 520, 620, 720에서 남는 행 폭
ROW_WIDTHS: tuple[int, ...] = (368, 396, 520, 620)
# - 줄 수를 셀 때 쓰는 한 줄 높이 허용 오차(px)
_LINE_TOLERANCE: int = 2
# - 칩 폭 임계값 탐색에서 볼 최대 행 폭(px)
_MAX_PROBE_WIDTH: int = 1600


class StackedTitleTests(unittest.TestCase):
    """제목이 한 줄에 들어가거나 컨트롤 위 줄로 올라가고, 짧은 여러 줄로 쪼개지지 않는지 검증"""

    def setUp(self) -> None:
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        layout = QVBoxLayout(self.host)
        layout.setContentsMargins(0, 0, 0, 0)
        self.combo = QComboBox()
        self.combo.addItems(("첫째 선택지", "설정별 하위 폴더에 저장 (별도 폴더만)"))
        self.row = SettingRow(
            key="setting.row.check",
            title=LONG_TITLE,
            desc="",
            editor=self.combo,
            default_val=0,
        )
        layout.addWidget(self.row)
        self.row.enable_stacked_title()
        self.host.show()
        _APP.processEvents()

    def test_reset_button_has_an_accessible_name(self) -> None:
        """행 기본값 복원 아이콘 버튼이 기본값으로 복원 접근성 이름을 갖는지 검증"""
        self.assertEqual(self.row.btn_reset.accessibleName(), "기본값으로 복원")
        self.assertTrue(self.row.btn_reset.toolTip())

    def _layout_at(self, width: int) -> None:
        """호스트 폭을 바꾸고 배치를 다시 계산"""
        self.host.setFixedWidth(width)
        _APP.processEvents()

    def _title_line_count(self) -> int:
        """현재 제목 라벨 폭에서 제목이 차지하는 줄 수"""
        line_height = self.row.lbl_title.fontMetrics().height()
        needed = self.row.lbl_title.heightForWidth(self.row.lbl_title.width())
        return max(1, round(needed / line_height))

    def _first_width_that_fits_inline(self) -> int:
        """제목과 칩이 한 줄에 들어가는 가장 작은 행 폭(이진 탐색)"""
        low, high = 1, _MAX_PROBE_WIDTH
        while low < high:
            middle = (low + high) // 2
            self._layout_at(middle)
            if self.row._title_fits_inline():
                high = middle
            else:
                low = middle + 1
        self._layout_at(low)
        return low

    def test_title_is_inline_or_stacked_but_never_three_lines(self) -> None:
        """카드 폭 네 가지에서 제목이 한 줄에 들어가거나 컨트롤 위 줄로 올라가고 세 줄이 되지 않는지 검증"""
        line_height = self.row.lbl_title.fontMetrics().height()
        for width in ROW_WIDTHS:
            with self.subTest(width=width):
                self._layout_at(width)
                if self.row._title_inline:
                    # - 한 줄 배치면 제목 폭이 줄바꿈 전 자연 폭을 담아야 함
                    self.assertGreaterEqual(
                        self.row.lbl_title.width() + _LINE_TOLERANCE,
                        self.row.lbl_title.fontMetrics().horizontalAdvance(LONG_TITLE),
                    )
                else:
                    # - 두 줄 배치면 컨트롤이 제목 아랫줄에 놓임
                    self.assertGreater(
                        self.row.editor.mapTo(self.row, QPoint(0, 0)).y(),
                        self.row.lbl_title.geometry().bottom(),
                    )
                self.assertLessEqual(
                    self.row.lbl_title.heightForWidth(self.row.lbl_title.width()),
                    2 * line_height + _LINE_TOLERANCE,
                )
                self.assertLessEqual(self._title_line_count(), 2)

    def test_regression_width_540_stacks_the_title(self) -> None:
        """감사에서 세 줄로 쪼개진 폭 540에서 제목이 컨트롤 위 줄로 올라가는지 검증"""
        self._layout_at(540)
        self.assertFalse(self.row._title_fits_inline())
        self.assertFalse(self.row._title_inline)
        self.assertEqual(self._title_line_count(), 1)

    def test_chip_width_counts_toward_the_inline_rule(self) -> None:
        """단위 칩 폭이 한 줄 배치 판정에 더해지는지 검증"""
        self.row.set_chip("")
        _APP.processEvents()
        without_chip = self._first_width_that_fits_inline()

        self.row.set_chip("환산 기준", kind="codec")
        _APP.processEvents()
        with_chip = self._first_width_that_fits_inline()

        chip_width = self.row.chip_label.sizeHint().width()
        self.assertGreaterEqual(chip_width, 1)
        self.assertGreaterEqual(with_chip, without_chip + chip_width)

    def test_chip_stays_visible_and_outside_the_wrapped_title(self) -> None:
        """좁은 폭에서도 칩이 제목과 함께 보이고 제목 줄바꿈에 잘리지 않는지 검증"""
        self.row.set_chip("인코더 출력", kind="output")
        self._layout_at(ROW_WIDTHS[0])
        self.assertTrue(self.row.chip_label.isVisibleTo(self.row))
        self.assertLessEqual(self.row.chip_label.geometry().right(), self.row._title_box.width())
        self.assertLessEqual(self.row._title_box.width(), self.row.width())


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""두 필터 칩이 실제 창의 프록시, 표 모델, 필터 요약에 반영되는지 검증"""

import unittest

from PyQt6.QtCore import Qt

from src.gui.main_window import MainWindow
from src.gui.table.frame_analysis_columns import ACK_ICON_ACCESSIBLE_NAME, ACK_MANUAL_TIP
from src.gui.table.table_model import VideoTableModel
from tests._gui_window_base import GuiWindowTestCase


class ChipFilterSyncTests(GuiWindowTestCase):
    """칩 변화가 프록시와 표 모델, 푸터 요약에 함께 전달되는지 검증"""

    def _row_of(self, mw: MainWindow, filename: str) -> int:
        """표 모델에서 파일명에 해당하는 원본 행 번호 반환"""
        for row in range(mw.table_model.rowCount()):
            evaluation = mw.table_model.get_evaluation_row(row)
            assert evaluation is not None
            if evaluation.video.filename == filename:
                return row
        raise AssertionError(f"표에서 파일을 찾지 못함: {filename}")

    def _accessible_name(self, mw: MainWindow, filename: str) -> str | None:
        """이름 열의 접근성 이름. 확인 아이콘 상태가 여기에 드러남"""
        index = mw.table_model.index(self._row_of(mw, filename), VideoTableModel.COL_NAME)
        return mw.table_model.data(index, Qt.ItemDataRole.AccessibleTextRole)

    def _loaded_flagged_window(self) -> tuple[MainWindow, str, str]:
        """여백 확인 필요 한 행과 구간별 여백 차이 한 행을 표시한 창 반환"""
        mw, _ = self._loaded_window()
        review_name = self.videos[0].filename
        vary_name = self.videos[1].filename
        mw.table_model.apply_frame_snapshot(
            review_flagged=[review_name], vary_flagged=[vary_name]
        )
        mw.proxy_model.refilter()
        self.assertEqual(mw.proxy_model.rowCount(), 3)
        return mw, review_name, vary_name

    def test_chip_toggle_updates_proxy_table_model_and_summary(self) -> None:
        """칩을 켜면 프록시가 거르고, 표 모델 확인 상태와 푸터 요약이 함께 갱신되는지 검증"""
        mw, review_name, vary_name = self._loaded_flagged_window()
        mw.filter_bar.chip_filters_changed.emit(True, False)
        self.assertEqual(mw.proxy_model.rowCount(), 1)
        self.assertEqual(mw.proxy_model.sticky_acknowledged(), {})
        self.assertNotIn(ACK_ICON_ACCESSIBLE_NAME, self._accessible_name(mw, review_name) or "")
        self.assertIsNone(self._accessible_name(mw, vary_name))
        self.assertIn("표시 1개", mw.footer_bar.lbl_summary.text())

    def test_sticky_change_republishes_acknowledged_kinds(self) -> None:
        """고정 목록이 바뀌면 표 모델 이름 열이 확인 아이콘과 확인 방법 툴팁으로 다시 그려지는지 검증"""
        mw, review_name, _ = self._loaded_flagged_window()
        mw.filter_bar.chip_filters_changed.emit(True, False)
        mw.proxy_model.add_sticky({review_name: "manual"})
        self.assertEqual(mw.proxy_model.sticky_acknowledged(), {review_name: "manual"})
        self.assertIn(ACK_ICON_ACCESSIBLE_NAME, self._accessible_name(mw, review_name) or "")
        tooltip = mw.table_model.data(
            mw.table_model.index(self._row_of(mw, review_name), VideoTableModel.COL_NAME),
            Qt.ItemDataRole.ToolTipRole,
        )
        self.assertIn(ACK_MANUAL_TIP, tooltip or "")

    def test_turning_both_chips_off_reports_inactive_cells(self) -> None:
        """두 칩을 모두 끄면 프록시 고정 목록과 표 모델 확인 표시가 함께 풀리는지 검증"""
        mw, review_name, vary_name = self._loaded_flagged_window()
        mw.filter_bar.chip_filters_changed.emit(True, True)
        mw.proxy_model.add_sticky({review_name: "reset", vary_name: "manual"})
        self.assertIn(ACK_ICON_ACCESSIBLE_NAME, self._accessible_name(mw, review_name) or "")
        mw.filter_bar.chip_filters_changed.emit(False, False)
        self.assertEqual(mw.proxy_model.sticky_acknowledged(), {})
        self.assertNotIn(ACK_ICON_ACCESSIBLE_NAME, self._accessible_name(mw, review_name) or "")
        self.assertNotIn(ACK_ICON_ACCESSIBLE_NAME, self._accessible_name(mw, vary_name) or "")
        self.assertEqual(mw.proxy_model.rowCount(), 3)


if __name__ == "__main__":
    unittest.main()

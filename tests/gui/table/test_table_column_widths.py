"""열 폭 컨트롤러의 폭 기억, 지연 계산, 사용자 조절 보존, 재진입 보호를 검증하는 GUI 테스트"""

import os
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from src.core.config import ClassifierConfig
from src.core.evaluation.evaluator import VideoEvaluator
from src.core.models import VideoEvaluation
from src.gui.table import table_column_widths
from src.gui.table.table_column_widths import TableColumnWidthController
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from tests._factories import make_video
from tests._gui_helpers import GuiTestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = QApplication.instance() or QApplication([])

_ROW_COUNT: int = 20


def _evaluations(count: int) -> list[VideoEvaluation]:
    videos = [make_video(filename=f"clip{i:03d}.mp4") for i in range(count)]
    return VideoEvaluator.evaluate_all("C:/work", videos, ClassifierConfig()).evaluations


class TableColumnWidthControllerTests(GuiTestCase):
    """열 폭 컨트롤러가 뷰 수명에 묶여 폭 상태와 재계산을 관리함을 검증"""

    def setUp(self) -> None:
        self.view = VideoTableView()
        self.view.resize(1200, 600)
        self.view.show()
        self.addCleanup(self.view.close)
        controller = self.view.findChild(TableColumnWidthController)
        assert controller is not None
        self.controller = controller
        _APP.processEvents()

    def test_controller_is_parented_to_the_view(self) -> None:
        """컨트롤러가 표 뷰를 Qt 부모로 두어 뷰 파괴 시 함께 정리됨을 검증"""
        self.assertIs(self.controller.parent(), self.view)

    def test_column_width_is_remembered_across_hide_and_unhide(self) -> None:
        """숨긴 열이 폭 0을 보고해도 다시 펼 때 숨기기 전 폭을 복원함을 검증"""
        col = VideoTableModel.COL_CODEC
        self.view.setColumnWidth(col, 155)
        self.view.setColumnHidden(col, True)
        self.view.setColumnHidden(col, False)
        self.assertEqual(self.view.columnWidth(col), 155)

    def test_burst_resets_coalesce_into_one_content_width_pass(self) -> None:
        """연속 데이터 반영은 한 번의 이벤트 루프 처리에서 내용 폭을 한 번만 잼을 검증"""
        evals = _evaluations(_ROW_COUNT)
        original = table_column_widths.measure_column_content_widths
        with patch.object(
            table_column_widths, "measure_column_content_widths", wraps=original
        ) as measure:
            for _ in range(3):
                self.view.table_model.set_data_source(list(evals), root_dir="C:/work")
            self.assertEqual(measure.call_count, 0)
            _APP.processEvents()
            self.assertEqual(measure.call_count, 1)

    def test_user_resized_column_keeps_width_after_content_refresh(self) -> None:
        """사용자가 넓힌 열은 데이터 로드 뒤 내용 폭 계산에서 줄지 않음을 검증"""
        col = VideoTableModel.COL_ACTION
        self.view.setColumnWidth(col, 260)
        self.assertTrue(self.view.has_user_resized_columns())
        self.view.table_model.set_data_source(_evaluations(_ROW_COUNT), root_dir="C:/work")
        _APP.processEvents()
        self.assertGreaterEqual(self.view.columnWidth(col), 260)

    def test_fit_name_column_guard_blocks_reentrant_measurement(self) -> None:
        """이름 열 자동 맞춤 중 다시 들어온 호출은 측정을 반복하지 않음을 검증"""
        # - 데이터 로드 없이 재측정 경로를 타도록 이름 폭 캐시만 비움
        self.controller._name_content_width = None
        original = table_column_widths.measure_name_content_width
        calls: list[int] = []

        def measuring(*args: object, **kwargs: object) -> int:
            calls.append(1)
            self.view.fit_name_column_to_contents(force=True)
            return original(*args, **kwargs)  # type: ignore[arg-type]

        with patch.object(
            table_column_widths, "measure_name_content_width", side_effect=measuring
        ):
            self.view.fit_name_column_to_contents(force=True)
        self.assertEqual(len(calls), 1)

    def test_reset_columns_clears_user_resize_and_default_visibility(self) -> None:
        """열 초기화가 사용자 조절 표시를 지우고 기본 표시 상태로 되돌림을 검증"""
        self.view.setColumnWidth(VideoTableModel.COL_ACTION, 260)
        self.view.setColumnHidden(VideoTableModel.COL_CODEC, True)
        self.assertTrue(self.view.has_user_resized_columns())

        self.view.reset_columns()

        self.assertFalse(self.view.has_user_resized_columns())
        self.assertFalse(self.view.isColumnHidden(VideoTableModel.COL_CODEC))
        self.assertTrue(self.view.isColumnHidden(VideoTableModel.COL_FFMPEG_ARGS))

    def test_clear_user_resize_flags_keeps_width_but_forgets_resize(self) -> None:
        """사용자 조절 표시만 지우고 지금 열 폭은 그대로 둠을 검증"""
        col = VideoTableModel.COL_ACTION
        self.view.setColumnWidth(col, 260)
        self.view.clear_user_resize_flags()
        self.assertFalse(self.view.has_user_resized_columns())
        self.assertEqual(self.view.columnWidth(col), 260)


if __name__ == "__main__":
    unittest.main()

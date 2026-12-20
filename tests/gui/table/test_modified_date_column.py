"""수정 날짜 열의 이름, 숨김 프리셋, 로컬 시각 표시, 필터, 정렬과 툴팁을 검증"""

import os
import unittest
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from src.core.messages import COLUMN_LABELS, ColumnId
from src.core.models import VideoProps
from src.gui.constants import (
    PRESET_ALL,
    PRESET_DEFAULT,
    PRESET_ENCODE,
    PRESET_QUALITY,
    PRESET_SPECS,
    PRESET_STRUCTURE,
)
from src.gui.table.column_filters import ColumnDataType, ColumnFilterRule
from src.gui.table.column_layout_state import COL_INDEX_TO_ID
from src.gui.table.column_presets import (
    PRESET_VISIBLE_ORDERS,
    apply_preset_default,
    hidden_columns_for_preset,
)
from src.gui.table.column_sizing import DEFAULT_COL_ORDER, DEFAULT_HIDDEN_COLS
from src.gui.table.table_column_formats import (
    NANOSECONDS_PER_SECOND,
    format_modified_date_text,
)
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from tests._factories import make_eval, make_video
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])
_ROOT = "C:/work"
_DISPLAY = int(Qt.ItemDataRole.DisplayRole)
_TOOLTIP = int(Qt.ItemDataRole.ToolTipRole)
_MTIME_NS = 1_700_000_000_123_456_789


def _model_for(*videos: VideoProps) -> VideoTableModel:
    model = VideoTableModel()
    model.set_data_source([make_eval(video) for video in videos], root_dir=_ROOT)
    return model


def _cell(model: VideoTableModel, row: int, role: int = _DISPLAY) -> object:
    return model.data(model.index(row, VideoTableModel.COL_MODIFIED_DATE), role)


def _sorted_names(model: VideoTableModel, order: Qt.SortOrder) -> list[str]:
    model.set_sort_stack([(VideoTableModel.COL_MODIFIED_DATE, order)])
    return [
        str(model.data(model.index(row, VideoTableModel.COL_NAME), _DISPLAY))
        for row in range(model.rowCount())
    ]


class ModifiedDateColumnContractTests(unittest.TestCase):
    """새 열의 이름, 타입, 기본 순서와 프리셋 숨김을 검증"""

    def test_labels_and_column_id_match_the_approved_wording(self) -> None:
        self.assertEqual(COLUMN_LABELS[ColumnId.MODIFIED_DATE].full, "수정 날짜")
        self.assertEqual(COLUMN_LABELS[ColumnId.MODIFIED_DATE].short, "수정일")
        self.assertEqual(VideoTableModel.COL_MODIFIED_DATE, 41)
        self.assertEqual(COL_INDEX_TO_ID[VideoTableModel.COL_MODIFIED_DATE], ColumnId.MODIFIED_DATE)
        self.assertEqual(
            DEFAULT_COL_ORDER[DEFAULT_COL_ORDER.index(VideoTableModel.COL_FILE_EXT) + 1],
            VideoTableModel.COL_MODIFIED_DATE,
        )

    def test_column_is_text_filter_and_hidden_outside_all_and_structure_presets(self) -> None:
        spec = VideoTableModel.get_column_spec(VideoTableModel.COL_MODIFIED_DATE)
        self.assertIs(spec.data_type, ColumnDataType.TEXT)
        self.assertIn(VideoTableModel.COL_MODIFIED_DATE, DEFAULT_HIDDEN_COLS)
        for preset_key in (PRESET_DEFAULT, PRESET_QUALITY, PRESET_SPECS, PRESET_ENCODE):
            with self.subTest(preset=preset_key):
                self.assertIn(
                    VideoTableModel.COL_MODIFIED_DATE, hidden_columns_for_preset(preset_key)
                )
                self.assertNotIn(
                    VideoTableModel.COL_MODIFIED_DATE, PRESET_VISIBLE_ORDERS[preset_key]
                )
        for preset_key in (PRESET_STRUCTURE, PRESET_ALL):
            with self.subTest(preset=preset_key):
                self.assertNotIn(
                    VideoTableModel.COL_MODIFIED_DATE, hidden_columns_for_preset(preset_key)
                )
                self.assertIn(
                    VideoTableModel.COL_MODIFIED_DATE, PRESET_VISIBLE_ORDERS[preset_key]
                )
        self.assertEqual(hidden_columns_for_preset(PRESET_ALL), frozenset())


class ModifiedDateColumnPresetApplyTests(GuiTestCase):
    """기본 프리셋에서 숨고 전체 프리셋에서 보이는지 표에 적용해 검증"""

    def test_default_preset_hides_column_and_all_preset_shows_it(self) -> None:
        view = VideoTableView()
        self.addCleanup(view.close)
        apply_preset_default(view, PRESET_DEFAULT)
        self.assertTrue(view.isColumnHidden(VideoTableModel.COL_MODIFIED_DATE))
        apply_preset_default(view, PRESET_STRUCTURE)
        self.assertFalse(view.isColumnHidden(VideoTableModel.COL_MODIFIED_DATE))
        apply_preset_default(view, PRESET_ALL)
        self.assertFalse(view.isColumnHidden(VideoTableModel.COL_MODIFIED_DATE))


class ModifiedDateColumnDisplayTests(unittest.TestCase):
    """로컬 시각 표시, 빈칸, 필터 값과 툴팁을 검증"""

    def setUp(self) -> None:
        self.model = _model_for(
            make_video(filename="dated.mp4", mtime_ns=_MTIME_NS),
            make_video(filename="missing.mp4", mtime_ns=None),
        )

    def test_display_uses_local_time_format_and_blank_when_missing(self) -> None:
        expected = datetime.fromtimestamp(_MTIME_NS // NANOSECONDS_PER_SECOND).strftime(
            "%Y-%m-%d %H:%M"
        )
        self.assertEqual(format_modified_date_text(_MTIME_NS), expected)
        self.assertEqual(format_modified_date_text(None), "")
        self.assertEqual(_cell(self.model, 0), expected)
        self.assertEqual(_cell(self.model, 1), "")

    def test_filter_value_matches_display_text_for_text_contains(self) -> None:
        dated = self.model.evaluations[0]
        missing = self.model.evaluations[1]
        displayed = str(_cell(self.model, 0))
        self.assertEqual(
            VideoTableModel.get_filter_value(dated, VideoTableModel.COL_MODIFIED_DATE), displayed
        )
        self.assertEqual(
            VideoTableModel.get_filter_value(missing, VideoTableModel.COL_MODIFIED_DATE), ""
        )
        spec = VideoTableModel.get_column_spec(VideoTableModel.COL_MODIFIED_DATE)
        rule = ColumnFilterRule(text_query=displayed[:10])
        self.assertTrue(rule.matches(displayed, spec))
        self.assertFalse(rule.matches("", spec))

    def test_header_and_cell_tooltips_explain_last_modification_not_recording_date(self) -> None:
        header_tip = str(
            self.model.headerData(
                VideoTableModel.COL_MODIFIED_DATE, Qt.Orientation.Horizontal, _TOOLTIP
            )
        )
        self.assertIn("마지막으로 수정한 시각", header_tip)
        self.assertIn("촬영하거나 저장한 날짜가 아닙니다", header_tip)
        self.assertTrue(header_tip.endswith("."))
        cell_tip = str(_cell(self.model, 0, _TOOLTIP))
        self.assertIn("마지막으로 수정한 시각", cell_tip)
        self.assertIn("촬영하거나 저장한 날짜가 아닙니다", cell_tip)
        self.assertTrue(cell_tip.endswith("."))
        missing_tip = str(_cell(self.model, 1, _TOOLTIP))
        self.assertIn("없습니다", missing_tip)
        self.assertTrue(missing_tip.endswith("."))


class ModifiedDateColumnSortTests(unittest.TestCase):
    """수정 시각 오름차순, 내림차순 정렬과 빈칸 마지막 규칙을 검증"""

    def test_sort_uses_timestamp_with_blanks_last_both_directions(self) -> None:
        model = _model_for(
            make_video(filename="blank.mp4", mtime_ns=None),
            make_video(filename="old.mp4", mtime_ns=1_700_000_000_000_000_000),
            make_video(filename="new.mp4", mtime_ns=1_700_000_100_000_000_000),
        )
        self.assertEqual(
            _sorted_names(model, Qt.SortOrder.AscendingOrder),
            ["old.mp4", "new.mp4", "blank.mp4"],
        )
        self.assertEqual(
            _sorted_names(model, Qt.SortOrder.DescendingOrder),
            ["new.mp4", "old.mp4", "blank.mp4"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

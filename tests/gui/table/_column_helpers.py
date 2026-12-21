"""표 열 테스트가 공유하는 모델, 셀, 정렬과 프리셋 확인 헬퍼"""

import unittest
from typing import cast

from PyQt6.QtCore import Qt

from src.core.models import VideoProps
from src.gui.constants import PRESET_ALL, PRESET_DEFAULT
from src.gui.table.column_presets import apply_preset_default
from src.gui.table.column_sizing import DEFAULT_COL_ORDER
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from tests._factories import make_eval

_ROOT = "C:/work"
_DISPLAY = int(Qt.ItemDataRole.DisplayRole)


def model_for(*videos: VideoProps) -> VideoTableModel:
    """지정한 VideoProps로 만든 평가 행을 담은 표 모델"""
    model = VideoTableModel()
    model.set_data_source([make_eval(video) for video in videos], root_dir=_ROOT)
    return model


def cell(model: VideoTableModel, row: int, col: int, role: int = _DISPLAY) -> object:
    """표 모델의 지정 행, 열, 역할 값"""
    return model.data(model.index(row, col), role)


def sorted_names(model: VideoTableModel, col: int, order: Qt.SortOrder) -> list[str]:
    """열 하나로 정렬한 뒤 표시 순서의 파일명 목록"""
    model.set_sort_stack([(col, order)])
    return [str(cell(model, row, VideoTableModel.COL_NAME)) for row in range(model.rowCount())]


class NewColumnPresetVisibilityMixin:
    """기본 프리셋은 새 열을 숨기고 전체 프리셋은 모두 보이는지 검증하는 믹스인"""

    NEW_COLUMNS: tuple[int, ...] = ()

    def test_default_preset_hides_new_columns_and_all_preset_shows_them(self) -> None:
        case = cast("unittest.TestCase", self)
        view = VideoTableView()
        case.addCleanup(view.close)
        apply_preset_default(view, PRESET_DEFAULT)
        for col in self.NEW_COLUMNS:
            case.assertTrue(view.isColumnHidden(col), col)
        apply_preset_default(view, PRESET_ALL)
        for col in self.NEW_COLUMNS:
            case.assertFalse(view.isColumnHidden(col), col)
        case.assertEqual(
            [view.filter_header.logicalIndex(i) for i in range(view.table_model.columnCount())],
            list(DEFAULT_COL_ORDER),
        )

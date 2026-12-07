"""인코딩 진행 상태 갱신이 전 행 다시 그리기를 부르지 않는지 200행 규모에서 검증하는 회귀 테스트

- 벽시계 시간이 아니라 시그널 구간으로 판정해 느린 기계에서도 흔들리지 않게 함
- 전 행 `dataChanged`는 파일명 델리게이트를 모두 다시 그려 사용자 화면에서 1초 이상 멈췄음
"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.encode.encode_state import EncodeState
from src.core.workspace_paths import resolve_source_filepath
from src.gui.table.table_model import VideoTableModel
from tests._factories import make_eval, make_video

_APP = QApplication.instance() or QApplication([])
_ROOT: str = os.path.join("work", "root")
# - 실제 배치 규모와 같은 200행에서 전 행 다시 그리기가 다시 생기는지 봄
_ROW_COUNT: int = 200


class EncodeRepaintCostRegressionTests(unittest.TestCase):
    """200행 표에서 한 행 진행 갱신이 그 행만 다시 그리라고 알리는지 검증"""

    def setUp(self) -> None:
        self.model = VideoTableModel()
        self.model.set_data_source(
            [make_eval(make_video(filename=f"v{i:03d}.mp4")) for i in range(_ROW_COUNT)],
            root_dir=_ROOT,
        )
        self.paths = [
            resolve_source_filepath(_ROOT, f"v{i:03d}.mp4") for i in range(_ROW_COUNT)
        ]
        self.book = EncodeBatchBook()
        self.book.start(self.paths)
        self.model.set_encode_book(self.book)
        for row in range(_ROW_COUNT):
            self.model.data(self.model.index(row, VideoTableModel.COL_ENCODE_STATE), 0)
        self.ranges: list[tuple[int, int]] = []
        self.model.dataChanged.connect(
            lambda top, bottom, _roles: self.ranges.append((top.row(), bottom.row()))
        )

    def test_single_row_progress_update_never_covers_all_rows(self) -> None:
        """한 행의 진행 상태 갱신이 전체 행 구간을 알리지 않는지 검증"""
        target = 37
        self.book.apply(self.paths[target], EncodeState.RUNNING, "")
        self.model.set_encode_book(self.book)
        self.assertEqual(self.ranges, [(target, target)])
        self.book.apply(self.paths[target], EncodeState.DONE, "")
        self.ranges.clear()
        self.model.set_encode_book(self.book)
        self.assertEqual(self.ranges, [(target, target)])

    def test_full_range_emit_would_be_detected(self) -> None:
        """전 행 구간이 실제로 잡히는지 확인해 위 검사가 전 행 다시 그리기를 놓치지 않게 함"""
        last_col = self.model.columnCount() - 1
        self.model.dataChanged.emit(self.model.index(0, 0), self.model.index(_ROW_COUNT - 1, last_col))
        self.assertEqual(self.ranges, [(0, _ROW_COUNT - 1)])


if __name__ == "__main__":
    unittest.main()

"""표 정렬을 원본 모델의 파이썬 정렬로 옮긴 뒤의 순서, 안정성, 선택 유지를 검증하는 GUI 테스트"""

import os
import unittest

from PyQt6.QtCore import QPersistentModelIndex, Qt
from PyQt6.QtWidgets import QApplication

from src.core.config import ClassifierConfig
from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.encode.encode_state import EncodeState
from src.core.evaluation.evaluator import VideoEvaluator
from src.core.models import VideoEvaluation
from src.core.smart_action import SmartAction
from src.core.sorting import natural_sort_key
from src.core.workspace_paths import resolve_source_filepath
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_model import VideoTableModel
from tests._factories import make_eval, make_video

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = QApplication.instance() or QApplication([])


def _evaluations(names: list[str]) -> list[VideoEvaluation]:
    videos = [make_video(filename=name) for name in names]
    return VideoEvaluator.evaluate_all("C:/work", videos, ClassifierConfig()).evaluations


def _visible_names(proxy: VideoSortFilterProxyModel) -> list[str]:
    return [
        proxy.index(row, VideoTableModel.COL_NAME).data(Qt.ItemDataRole.DisplayRole)
        for row in range(proxy.rowCount())
    ]


class TestPythonSortOrder(unittest.TestCase):
    """단일 정렬이 자연 정렬과 같은 순서를 내고 정렬 해제 시 적재 순서로 돌아가는지 검증"""

    def setUp(self) -> None:
        self.names = ["clip10.mp4", "clip2.mp4", "Clip1.mp4", "clip1.mp4", "a.mp4"]
        self.model = VideoTableModel()
        self.model.set_data_source(_evaluations(self.names), root_dir="C:/work")
        self.proxy = VideoSortFilterProxyModel()
        self.proxy.setSourceModel(self.model)

    def test_ascending_name_sort_matches_natural_order(self) -> None:
        """이름 열 오름차순이 자연 정렬 기준과 같은 순서인지 확인"""
        self.proxy.sort(VideoTableModel.COL_NAME, Qt.SortOrder.AscendingOrder)
        expected = sorted(self.names, key=lambda n: natural_sort_key(n))
        self.assertEqual([ev.video.filename for ev in self.model.evaluations], expected)
        self.assertEqual(_visible_names(self.proxy), expected)

    def test_descending_name_sort_keeps_load_order_for_ties(self) -> None:
        """이름 열 내림차순이 자연 정렬 역순이며 동률(대소문자만 다른 이름)은 적재 순서를 유지하는지 확인"""
        self.proxy.sort(VideoTableModel.COL_NAME, Qt.SortOrder.DescendingOrder)
        expected = sorted(self.names, key=lambda n: natural_sort_key(n), reverse=True)
        self.assertEqual(_visible_names(self.proxy), expected)

    def test_clear_sort_restores_load_order(self) -> None:
        """정렬 해제 후 표시 순서가 분석 결과의 적재 순서로 돌아가는지 확인"""
        self.proxy.sort(VideoTableModel.COL_NAME, Qt.SortOrder.DescendingOrder)
        self.proxy.sort(-1)
        self.assertEqual(_visible_names(self.proxy), self.names)
        self.assertEqual(self.proxy.sort_stack, [])


class TestMultiColumnStability(unittest.TestCase):
    """다중 열 정렬이 주 정렬 뒤 보조 정렬을 따르고, 동률은 적재 순서를 유지하는지 검증"""

    def test_equal_keys_keep_load_order_across_sort_passes(self) -> None:
        """동률 행 두 개가 적재 순서대로 남고, 보조 열 정렬을 더해도 같은 순서를 유지하는지 확인"""
        model = VideoTableModel()
        first, second, other = _evaluations(["same.mp4", "same.mp4", "other.mp4"])
        model.set_data_source([first, second, other], root_dir="C:/work")
        proxy = VideoSortFilterProxyModel()
        proxy.setSourceModel(model)
        proxy.sort(VideoTableModel.COL_NAME, Qt.SortOrder.AscendingOrder)
        expected = [other, first, second]
        self.assertTrue(all(a is b for a, b in zip(model.evaluations, expected, strict=True)))
        proxy.sort(VideoTableModel.COL_SIZE, Qt.SortOrder.AscendingOrder)
        self.assertEqual(
            proxy.sort_stack,
            [
                (VideoTableModel.COL_SIZE, Qt.SortOrder.AscendingOrder),
                (VideoTableModel.COL_NAME, Qt.SortOrder.AscendingOrder),
            ],
        )
        self.assertTrue(all(a is b for a, b in zip(model.evaluations, expected, strict=True)))


class TestEncodeStateColumnSort(unittest.TestCase):
    """인코딩 상태 열 정렬이 같은 상태끼리 묶고 표기가 없는 행을 오름차순에서 가장 뒤에 두는지 검증"""

    _ROOT = "C:/work"

    def _model_with_states(self) -> VideoTableModel:
        # - 표기가 없는 행을 사이사이에 두어 오름차순, 내림차순 모두 행 순서를 실제로 바꾸게 함
        self.evals = [
            make_eval(make_video(filename="a.mp4")),
            make_eval(make_video(filename="b.mp4"), smart_action=SmartAction.PASS_OPTIMAL),
            make_eval(make_video(filename="c.mp4")),
            make_eval(make_video(filename="d.mp4")),
            make_eval(make_video(filename="e.mp4"), smart_action=SmartAction.PASS_OPTIMAL),
            make_eval(make_video(filename="f.mp4")),
        ]
        self.paths = {
            ev.video.filename: resolve_source_filepath(self._ROOT, ev.video.filename)
            for ev in self.evals
        }
        model = VideoTableModel()
        model.set_data_source(self.evals, root_dir=self._ROOT)
        self.proxy = VideoSortFilterProxyModel()
        self.proxy.setSourceModel(model)
        return model

    def _labels(self, model: VideoTableModel) -> list[str]:
        return [
            model.display_data(ev, VideoTableModel.COL_ENCODE_STATE) or ""
            for ev in model.evaluations
        ]

    def test_ascending_groups_states_and_puts_blank_rows_last_before_a_batch(self) -> None:
        """배치가 없을 때 오름차순이 대상 행을 앞에 모으고 빈칸 행을 맨 뒤에 두는지 검증"""
        model = self._model_with_states()
        self.proxy.sort(VideoTableModel.COL_ENCODE_STATE, Qt.SortOrder.AscendingOrder)
        self.assertEqual(self._labels(model), ["대상", "대상", "대상", "대상", "", ""])
        self.assertEqual(
            [ev.video.filename for ev in model.evaluations],
            ["a.mp4", "c.mp4", "d.mp4", "f.mp4", "b.mp4", "e.mp4"],
        )

    def test_descending_keeps_blank_rows_last(self) -> None:
        """내림차순에서도 빈칸 행이 맨 뒤에 남는지 검증"""
        model = self._model_with_states()
        self.proxy.sort(VideoTableModel.COL_ENCODE_STATE, Qt.SortOrder.DescendingOrder)
        self.assertEqual(self._labels(model), ["대상", "대상", "대상", "대상", "", ""])
        self.assertEqual(
            [ev.video.filename for ev in model.evaluations],
            ["a.mp4", "c.mp4", "d.mp4", "f.mp4", "b.mp4", "e.mp4"],
        )

    def test_ascending_groups_states_with_a_batch_attached(self) -> None:
        """배치가 붙은 뒤 오름차순이 진행 중, 대기, 완료, 대상, 빈칸 순으로 묶는지 검증"""
        model = self._model_with_states()
        book = EncodeBatchBook()
        book.start([self.paths["a.mp4"], self.paths["b.mp4"], self.paths["c.mp4"]])
        book.apply(self.paths["a.mp4"], EncodeState.RUNNING, "")
        book.apply(self.paths["b.mp4"], EncodeState.DONE, "")
        model.set_encode_book(book)
        self.proxy.sort(VideoTableModel.COL_ENCODE_STATE, Qt.SortOrder.AscendingOrder)
        self.assertEqual(self._labels(model), ["진행 중", "대기", "완료", "대상", "대상", ""])
        self.assertEqual(
            [ev.video.filename for ev in model.evaluations],
            ["a.mp4", "c.mp4", "b.mp4", "d.mp4", "f.mp4", "e.mp4"],
        )

    def test_rows_with_the_same_state_keep_load_order(self) -> None:
        """같은 표기 행끼리는 적재 순서를 유지해 정렬이 흔들리지 않는지 검증"""
        model = self._model_with_states()
        self.proxy.sort(VideoTableModel.COL_ENCODE_STATE, Qt.SortOrder.DescendingOrder)
        self.assertEqual(
            [ev.video.filename for ev in model.evaluations],
            ["a.mp4", "c.mp4", "d.mp4", "f.mp4", "b.mp4", "e.mp4"],
        )

    def test_active_sort_reacts_to_a_batch_state_change(self) -> None:
        """이 열로 정렬한 상태에서 배치 상태가 바뀌면 표시 순서를 다시 맞추는지 검증"""
        model = self._model_with_states()
        self.proxy.sort(VideoTableModel.COL_ENCODE_STATE, Qt.SortOrder.AscendingOrder)
        book = EncodeBatchBook()
        book.start([self.paths["d.mp4"]])
        book.apply(self.paths["d.mp4"], EncodeState.RUNNING, "")
        model.set_encode_book(book)
        self.assertEqual(
            [ev.video.filename for ev in model.evaluations],
            ["d.mp4", "a.mp4", "c.mp4", "f.mp4", "b.mp4", "e.mp4"],
        )
        self.assertEqual(self._labels(model), ["진행 중", "대상", "대상", "대상", "", ""])


class TestSelectionFollowsRow(unittest.TestCase):
    """정렬이 바뀌어도 선택한 영상의 영구 인덱스가 같은 영상을 가리키는지 검증"""

    def test_persistent_index_follows_same_evaluation(self) -> None:
        """정렬 뒤에도 선택 인덱스가 원래 선택한 영상 행을 가리키는지 확인"""
        model = VideoTableModel()
        model.set_data_source(_evaluations(["c.mp4", "a.mp4", "b.mp4"]), root_dir="C:/work")
        proxy = VideoSortFilterProxyModel()
        proxy.setSourceModel(model)
        target_row = 0
        persistent = QPersistentModelIndex(proxy.index(target_row, VideoTableModel.COL_NAME))
        selected_name = persistent.data(Qt.ItemDataRole.DisplayRole)
        proxy.sort(VideoTableModel.COL_NAME, Qt.SortOrder.AscendingOrder)
        self.assertTrue(persistent.isValid())
        self.assertEqual(persistent.data(Qt.ItemDataRole.DisplayRole), selected_name)


if __name__ == "__main__":
    unittest.main()

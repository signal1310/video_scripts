"""QApplication 없이 TableRowStore의 순서, 캐시, 검색 문자열 상태를 검증"""

import unittest
from typing import Any

from src.core.models import VideoEvaluation
from src.gui.table.table_row_store import TableRowStore
from tests._factories import make_eval, make_video

_ROOT = "C:/work"


def _ev(filename: str) -> VideoEvaluation:
    return make_eval(make_video(filename=filename))


def _by_filename(ev: VideoEvaluation, col: int) -> Any:
    """열 0은 파일명, 열 1은 이름 길이를 키로 쓰는 시험용 정렬 값"""
    return ev.video.filename if col == 0 else len(ev.video.filename)


class TableRowStoreTests(unittest.TestCase):
    """행 저장소가 표시 순서와 파생 캐시를 같은 순서에서 유지하는지 검증"""

    def _loaded(self, names: list[str]) -> TableRowStore:
        store = TableRowStore(_by_filename)
        store.load([_ev(name) for name in names], _ROOT, in_place=False)
        store.apply_order(store.compute_order())
        return store

    def test_load_and_apply_order_keep_display_arrays_in_sync(self) -> None:
        store = self._loaded(["b.mp4", "a.mp4", "c.mp4"])
        store.apply_order([1, 2, 0])

        self.assertEqual(store.order, [1, 2, 0])
        self.assertEqual(
            [ev.video.filename for ev in store.evaluations],
            ["a.mp4", "c.mp4", "b.mp4"],
        )
        self.assertEqual(store.root_dir, _ROOT)
        self.assertIn("a.mp4", store.get_search_blob(0))
        self.assertEqual(store.get_search_blob(99), "")

    def test_in_place_detection_and_name_list_changed(self) -> None:
        store = TableRowStore(_by_filename)
        store.load([_ev("a.mp4")], _ROOT, in_place=False)
        self.assertTrue(store.name_list_changed)

        store.load([_ev("a.mp4")], _ROOT, in_place=True)
        self.assertFalse(store.name_list_changed)
        self.assertTrue(store.is_in_place([_ev("a.mp4")], _ROOT))
        self.assertFalse(store.is_in_place([_ev("a.mp4")], "C:/other"))
        self.assertFalse(store.is_in_place([_ev("b.mp4")], _ROOT))

        # - 같은 이름 목록을 폴더만 바꿔 다시 적재하면 이름 열 폭은 다시 재지 않음
        store.load([_ev("a.mp4")], "C:/other", in_place=False)
        self.assertFalse(store.name_list_changed)

    def test_sort_key_cache_is_lazy_and_selective(self) -> None:
        calls: list[int] = []

        def counted(ev: VideoEvaluation, col: int) -> Any:
            calls.append(col)
            return _by_filename(ev, col)

        store = TableRowStore(counted)
        store.load([_ev("a.mp4"), _ev("bc.mp4")], _ROOT, in_place=False)

        store.sort_keys_for(0)
        store.sort_keys_for(0)
        store.rank_for(0)
        self.assertEqual(calls, [0, 0])

        store.clear_sort_cache((0,))
        store.sort_keys_for(0)
        self.assertEqual(calls, [0, 0, 0, 0])

    def test_single_column_order_keeps_ties_stable(self) -> None:
        store = TableRowStore(lambda ev, col: 0)
        store.load([_ev("a.mp4"), _ev("b.mp4"), _ev("c.mp4")], _ROOT, in_place=False)
        store.set_sort_stack([(0, False)])
        self.assertEqual(store.compute_order(), [0, 1, 2])
        store.set_sort_stack([(0, True)])
        self.assertEqual(store.compute_order(), [0, 1, 2])

    def test_multi_column_order_applies_priority(self) -> None:
        store = TableRowStore(_by_filename)
        # - 이름 길이가 같은 zz.mp4, aa.mp4를 보조 키의 역순으로 적재하고, 길이가 다른 mmm.mp4를 섞음
        store.load(
            [_ev("zz.mp4"), _ev("aa.mp4"), _ev("mmm.mp4")], _ROOT, in_place=False
        )
        # - 낮은 우선순위(이름 길이)부터 넣고 파일명 오름차순을 마지막에 적용
        store.set_sort_stack([(1, True), (0, False)])
        # - 주 키(길이 내림차순)가 mmm.mp4를 먼저 놓고, 동률은 보조 키(파일명 오름차순)로 aa.mp4를 앞세움
        self.assertEqual(store.compute_order(), [2, 1, 0])

    def test_blank_sort_value_stays_last_in_both_directions(self) -> None:
        values = {"a.mp4": 1, "b.mp4": 2, "c.mp4": None}
        store = TableRowStore(lambda ev, col: values[ev.video.filename])
        store.load([_ev("a.mp4"), _ev("b.mp4"), _ev("c.mp4")], _ROOT, in_place=False)
        store.set_sort_stack([(0, False)])
        self.assertEqual(store.compute_order(), [0, 1, 2])
        store.set_sort_stack([(0, True)])
        self.assertEqual(store.compute_order(), [1, 0, 2])

    def test_rows_for_filenames_follow_the_current_order(self) -> None:
        store = self._loaded(["a.mp4", "b.mp4", "c.mp4"])
        store.apply_order([2, 0, 1])
        self.assertEqual(store.rows_for_filenames(["a.mp4", "c.mp4"]), {1, 0})
        self.assertEqual(store.rows_for_filenames(["missing.mp4"]), set())

    def test_get_sort_value_uses_the_display_row(self) -> None:
        store = self._loaded(["a.mp4", "b.mp4"])
        store.apply_order([1, 0])
        self.assertEqual(store.get_sort_value(0, 0), "b.mp4")
        self.assertIsNone(store.get_sort_value(5, 0))


if __name__ == "__main__":
    unittest.main()

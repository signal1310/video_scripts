"""그룹 행 상태의 그룹 구성, 표시 행 색인, 접힘 상태 단위 검증"""

import unittest
from collections.abc import Iterator

from src.core.settings.ui_state import (
    GROUP_BY_FOLDER,
    GROUP_BY_NONE,
    MAX_COLLAPSED_GROUP_LABELS,
)
from src.gui.table.group_row_state import HEADER_ROW, PLAIN_ROW, GroupRowState


def _pairs(*items: tuple[str, float]) -> list[tuple[str, float]]:
    """(그룹 이름, 예상 절약) 짝 목록"""
    return list(items)


class _UnreadablePairs:
    """묶기가 없을 때 소비하면 실패하는 짝 이터러블"""

    def __iter__(self) -> Iterator[tuple[str, float]]:
        raise AssertionError("묶기 없음에서는 평가 짝을 읽지 않아야 함")


class GroupRowStateTests(unittest.TestCase):
    """그룹 구성, 표시 행 매핑, 접힘 상태의 순수 단위 검증"""

    def test_plain_build_maps_rows_one_to_one_without_reading_pairs(self) -> None:
        state = GroupRowState(GROUP_BY_NONE)
        state.rebuild(3, _UnreadablePairs())
        self.assertEqual(state.group_by, GROUP_BY_NONE)
        self.assertEqual(state.group_count, 0)
        self.assertEqual(state.row_count, 3)
        self.assertEqual(state.header_row_positions(), ())
        for row in range(3):
            self.assertEqual(state.row_entry(row), (PLAIN_ROW, row))
            self.assertFalse(state.is_header_row(row))
            self.assertEqual(state.display_row_of_source(row), row)

    def test_grouped_build_orders_groups_by_first_occurrence(self) -> None:
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(3, _pairs(("b", 1.0), ("a", 2.0), ("b", 3.0)))
        self.assertEqual(state.group_count, 2)
        first, second = state.group(0), state.group(1)
        self.assertEqual((first.label, first.count, first.saved_mb), ("b", 2, 4.0))
        self.assertEqual((second.label, second.count, second.saved_mb), ("a", 1, 2.0))
        self.assertEqual(state.row_count, 5)
        self.assertEqual(state.header_row_positions(), (0, 3))
        self.assertEqual(state.row_entry(0), (HEADER_ROW, 0))
        self.assertEqual(state.row_entry(2), (0, 2))
        self.assertEqual(state.display_row_of_source(0), 1)
        self.assertEqual(state.display_row_of_source(2), 2)
        self.assertEqual(state.display_row_of_source(1), 4)
        self.assertEqual(state.header_row_of_group(1), 3)
        self.assertTrue(state.is_expanded(0))

    def test_toggle_row_hides_only_that_group(self) -> None:
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(3, _pairs(("a", 1.0), ("a", 2.0), ("b", 3.0)))
        self.assertFalse(state.toggle_row(1))
        self.assertTrue(state.toggle_row(0))
        state.project()
        self.assertTrue(state.is_collapsed_row(0))
        self.assertEqual(state.collapsed_labels, ["a"])
        self.assertEqual(state.row_count, 3)
        self.assertIsNone(state.display_row_of_source(0))
        self.assertEqual(state.display_row_of_source(2), 2)
        self.assertTrue(state.toggle_row(0))
        state.project()
        self.assertFalse(state.is_collapsed_row(0))
        self.assertEqual(state.collapsed_labels, [])
        self.assertEqual(state.row_count, 5)

    def test_set_collapsed_labels_keeps_missing_names_as_pending(self) -> None:
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(2, _pairs(("a", 1.0), ("b", 2.0)))
        self.assertTrue(state.set_collapsed_labels(["b", "c"]))
        self.assertEqual(state.collapsed_labels, ["b"])
        self.assertEqual(state.saved_collapsed_labels, ["b", "c"])
        self.assertFalse(state.set_collapsed_labels(["b", "c"]))

        state.rebuild(1, _pairs(("a", 1.0)))
        self.assertEqual(state.collapsed_labels, ["b"])
        self.assertEqual(state.saved_collapsed_labels, ["b", "c"])

        state.rebuild(3, _pairs(("a", 1.0), ("b", 2.0), ("c", 3.0)))
        self.assertEqual(state.collapsed_labels, ["b", "c"])
        self.assertEqual(state.saved_collapsed_labels, ["b", "c"])

    def test_reset_collapsed_clears_pending_even_without_collapsed(self) -> None:
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(1, _pairs(("a", 1.0)))
        state.set_collapsed_labels(["missing"])
        self.assertEqual(state.saved_collapsed_labels, ["missing"])
        self.assertFalse(state.reset_collapsed())
        self.assertEqual(state.saved_collapsed_labels, [])

        state.set_collapsed_labels(["a"])
        self.assertTrue(state.reset_collapsed())
        self.assertEqual(state.saved_collapsed_labels, [])
        self.assertTrue(state.is_expanded(0))

    def test_expand_and_collapse_all_report_changes(self) -> None:
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(3, _pairs(("a", 1.0), ("b", 2.0), ("a", 3.0)))
        self.assertFalse(state.expand_all())
        self.assertTrue(state.collapse_all())
        state.project()
        self.assertEqual(state.row_count, 2)
        self.assertEqual(state.collapsed_labels, ["a", "b"])
        self.assertFalse(state.collapse_all())
        self.assertTrue(state.expand_all())
        state.project()
        self.assertFalse(state.expand_all())
        self.assertEqual(state.row_count, 5)

    def test_bulk_actions_drop_pending_restore_without_a_visible_change(self) -> None:
        """화면 접힘이 그대로여도 남은 복원 예약을 버리면 저장 목록이 바뀌는지 검증"""
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(1, _pairs(("a", 1.0)))
        state.set_collapsed_labels(["b"])
        self.assertEqual(state.saved_collapsed_labels, ["b"])
        self.assertFalse(state.expand_all())
        self.assertEqual(state.saved_collapsed_labels, [])

        state.set_collapsed_labels(["a", "b"])
        self.assertEqual(state.collapsed_labels, ["a"])
        self.assertEqual(state.saved_collapsed_labels, ["a", "b"])
        self.assertFalse(state.collapse_all())
        self.assertEqual(state.saved_collapsed_labels, ["a"])

    def test_collapse_all_clears_pending_in_plain_mode(self) -> None:
        state = GroupRowState(GROUP_BY_NONE)
        state.rebuild(1, _UnreadablePairs())
        state.set_collapsed_labels(["x"])
        self.assertEqual(state.saved_collapsed_labels, ["x"])
        self.assertFalse(state.collapse_all())
        self.assertEqual(state.saved_collapsed_labels, [])

    def test_set_group_by_clears_collapsed_state(self) -> None:
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(1, _pairs(("a", 1.0)))
        state.set_collapsed_labels(["a"])
        state.set_group_by("column:4")
        self.assertEqual(state.group_by, "column:4")
        self.assertEqual(state.collapsed_labels, [])
        self.assertEqual(state.saved_collapsed_labels, [])

    def test_keys_changed_and_apply_saved_update_group_totals(self) -> None:
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(3, _pairs(("a", 1.0), ("a", 2.0), ("b", 3.0)))
        self.assertFalse(state.keys_changed(0, ["a"]))
        self.assertFalse(state.keys_changed(1, ["a", "b"]))
        self.assertTrue(state.keys_changed(1, ["a", "c"]))

        self.assertEqual(state.apply_saved(1, [5.0]), {0})
        self.assertEqual(state.group(0).saved_mb, 6.0)
        self.assertEqual(state.apply_saved(1, [5.0]), set())

    def test_keys_changed_stops_at_first_changed_label(self) -> None:
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(3, _pairs(("a", 1.0), ("a", 2.0), ("b", 3.0)))
        read_rows: list[int] = []

        def labels() -> Iterator[str]:
            for row, label in enumerate(("c", "a", "b")):
                read_rows.append(row)
                yield label

        self.assertTrue(state.keys_changed(0, labels()))
        self.assertEqual(read_rows, [0])

    def test_collapsed_child_still_updates_header_total(self) -> None:
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(2, _pairs(("a", 1.0), ("b", 2.0)))
        state.toggle_row(0)
        state.project()
        self.assertIsNone(state.display_row_of_source(0))
        self.assertEqual(state.apply_saved(0, [4.0]), {0})
        self.assertEqual(state.group(0).saved_mb, 4.0)
        self.assertEqual(state.header_row_of_group(0), 0)

    def test_collapsed_labels_are_capped_for_storage(self) -> None:
        count = MAX_COLLAPSED_GROUP_LABELS + 5
        state = GroupRowState(GROUP_BY_FOLDER)
        state.rebuild(count, _pairs(*((f"g{index}", 1.0) for index in range(count))))
        self.assertTrue(state.collapse_all())
        self.assertEqual(len(state.collapsed_labels), MAX_COLLAPSED_GROUP_LABELS)
        self.assertEqual(len(state.saved_collapsed_labels), MAX_COLLAPSED_GROUP_LABELS)

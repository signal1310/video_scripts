"""인코딩 상태 배치 이벤트에서 다시 그릴 행 구간만 고르는 판정을 검증"""

import unittest

from src.gui.table.table_encode_changes import changed_encode_row_spans


class ChangedEncodeRowSpansTests(unittest.TestCase):
    def test_unchanged_labels_produce_no_span(self) -> None:
        """표기가 하나도 바뀌지 않으면 다시 그릴 행이 없음을 검증"""
        self.assertEqual(changed_encode_row_spans(["대기", None, "완료"], ["대기", None, "완료"], repaint_all=False), [])

    def test_single_changed_row_produces_one_span(self) -> None:
        """한 행만 바뀌면 그 행만 구간으로 나오는지 검증"""
        spans = changed_encode_row_spans(["대기", "대기", "대기"], ["대기", "진행 중", "대기"], repaint_all=False)
        self.assertEqual(spans, [(1, 1)])

    def test_two_non_adjacent_rows_produce_two_spans(self) -> None:
        """떨어진 두 행이 바뀌면 사이의 같은 행을 빼고 구간 두 개로 나오는지 검증"""
        spans = changed_encode_row_spans(
            ["대기", "대기", "대기", "대기"], ["완료", "대기", "대기", "실패"], repaint_all=False
        )
        self.assertEqual(spans, [(0, 0), (3, 3)])

    def test_adjacent_changed_rows_merge_into_one_span(self) -> None:
        """이어진 여러 행이 바뀌면 한 구간으로 합쳐지는지 검증"""
        spans = changed_encode_row_spans(["대기", "대기", "대기"], ["진행 중", "완료", "대기"], repaint_all=False)
        self.assertEqual(spans, [(0, 1)])

    def test_repaint_all_covers_every_row(self) -> None:
        """처음 연결이나 이전 폐기 집합 변경은 같은 표기여도 전체 행 구간을 돌려주는지 검증"""
        labels = ["대기", None, "완료"]
        self.assertEqual(changed_encode_row_spans(labels, labels, repaint_all=True), [(0, 2)])

    def test_empty_labels_produce_no_span(self) -> None:
        """행이 없으면 전체 다시 그리기 요청도 빈 목록인지 검증"""
        self.assertEqual(changed_encode_row_spans([], [], repaint_all=True), [])


if __name__ == "__main__":
    unittest.main()

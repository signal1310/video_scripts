"""인코딩 상태 열의 표기, 툴팁, 정렬 순위, 다시 그릴 행 구간 도우미를 직접 검증"""

import unittest

from src.core.encode.encode_batch_book import (
    STATUS_DONE,
    STATUS_ENCODE_TARGET,
    STATUS_PENDING,
    EncodeBatchBook,
)
from src.core.encode.encode_previous_discard import PREVIOUS_DISCARD_LABEL, PREVIOUS_DISCARD_TIP
from src.core.encode.encode_state import EncodeState
from src.core.models import VideoEvaluation
from src.core.smart_action import SmartAction
from src.core.workspace_paths import resolve_source_filepath
from src.gui.styles.palettes import DARK_PALETTE
from src.gui.table.table_columns import (
    ENCODE_STATE_BLANK_SORT_RANK,
    ENCODE_STATE_SORT_RANK,
)
from src.gui.table.table_encode_labels import EncodeStateLabels, changed_encode_row_spans
from tests._factories import make_eval, make_video

_ROOT = "C:/work"


def _ev(filename: str, *, is_encode: bool = True) -> VideoEvaluation:
    """파일명과 인코딩 대상 판정만 지정한 평가 결과"""
    action = SmartAction.ENCODE_OVER if is_encode else SmartAction.PASS_OPTIMAL
    return make_eval(make_video(filename=filename), smart_action=action)


def _path(filename: str) -> str:
    return resolve_source_filepath(_ROOT, filename)


class EncodeStateLabelRuleTests(unittest.TestCase):
    """표기 규칙(배치, 이전 폐기, 대상, 빈칸)을 검증"""

    def setUp(self) -> None:
        self.labels = EncodeStateLabels()
        self.evals = [_ev("a.mp4"), _ev("b.mp4"), _ev("c.mp4", is_encode=False)]
        self.labels.reset(self.evals, _ROOT)

    def test_target_without_a_batch_shows_the_target_label(self) -> None:
        """배치가 붙기 전에도 인코딩 대상 판정이 나온 행이 대상인지 검증"""
        self.assertEqual(self.labels.label_of(self.evals[0]), STATUS_ENCODE_TARGET)
        self.assertEqual(
            self.labels.labels(self.evals),
            [STATUS_ENCODE_TARGET, STATUS_ENCODE_TARGET, None],
        )

    def test_non_target_row_is_blank(self) -> None:
        """인코딩 대상이 아닌 행의 표기가 빈칸인지 검증"""
        self.assertIsNone(self.labels.label_of(self.evals[2]))

    def test_target_outside_the_batch_keeps_the_target_label_after_attaching(self) -> None:
        """배치를 붙여도 배치 밖 인코딩 대상은 대상 표기를 유지하는지 검증"""
        book = EncodeBatchBook()
        book.start([_path("a.mp4")])
        self.labels.attach_book(book, self.evals)
        self.assertEqual(self.labels.label_of(self.evals[0]), STATUS_PENDING)
        self.assertEqual(self.labels.label_of(self.evals[1]), STATUS_ENCODE_TARGET)

    def test_batch_label_wins_over_the_target_label(self) -> None:
        """배치 상태가 있는 행은 대상이 아니라 그 배치 상태를 보이는지 검증"""
        book = EncodeBatchBook()
        book.start([_path("a.mp4")])
        book.apply(_path("a.mp4"), EncodeState.DONE, "")
        self.labels.attach_book(book, self.evals)
        self.assertEqual(self.labels.label_of(self.evals[0]), STATUS_DONE)

    def test_previous_discard_wins_over_the_target_label(self) -> None:
        """이전 폐기 기록이 있는 행은 대상이 아니라 이전 폐기를 보이는지 검증"""
        self.labels.set_previous_discard_provider(lambda _evals, _root: frozenset({_path("a.mp4")}))
        self.labels.reset(self.evals, _ROOT)
        self.assertEqual(self.labels.label_of(self.evals[0]), PREVIOUS_DISCARD_LABEL)
        self.assertEqual(self.labels.label_of(self.evals[1]), STATUS_ENCODE_TARGET)

    def test_batch_label_wins_over_the_previous_discard(self) -> None:
        """배치 상태가 있으면 이전 폐기보다 배치 상태를 보이는지 검증"""
        self.labels.set_previous_discard_provider(lambda _evals, _root: frozenset({_path("a.mp4")}))
        self.labels.reset(self.evals, _ROOT)
        book = EncodeBatchBook()
        book.start([_path("a.mp4")])
        self.labels.attach_book(book, self.evals)
        self.assertEqual(self.labels.label_of(self.evals[0]), STATUS_PENDING)


class EncodeStateCacheTests(unittest.TestCase):
    """표기 캐시가 판정 변화를 따라가고 비우기, 새 배치 연결에 반응하는지 검증"""

    def test_label_refreshes_when_the_encode_verdict_changes(self) -> None:
        """캐시를 비우지 않아도 판정이 바뀐 행의 표기를 다시 계산하는지 검증"""
        labels = EncodeStateLabels()
        ev = _ev("a.mp4", is_encode=False)
        labels.reset([ev], _ROOT)
        self.assertIsNone(labels.label_of(ev))
        ev.smart_action = SmartAction.ENCODE_OVER
        self.assertEqual(labels.label_of(ev), STATUS_ENCODE_TARGET)

    def test_clear_forgets_cached_labels(self) -> None:
        """캐시를 비우면 다음 조회가 판정을 다시 보는지 검증"""
        labels = EncodeStateLabels()
        ev = _ev("a.mp4")
        labels.reset([ev], _ROOT)
        self.assertEqual(labels.label_of(ev), STATUS_ENCODE_TARGET)
        labels.clear()
        ev.smart_action = SmartAction.PASS_OPTIMAL
        self.assertIsNone(labels.label_of(ev))

    def test_attaching_a_new_book_reports_a_full_repaint(self) -> None:
        """처음 배치를 붙이면 전 행 다시 그리기를 요청하고 같은 배치는 요청하지 않는지 검증"""
        labels = EncodeStateLabels()
        evals = [_ev("a.mp4"), _ev("b.mp4")]
        labels.reset(evals, _ROOT)
        book = EncodeBatchBook()
        self.assertTrue(labels.attach_book(book, evals))
        self.assertFalse(labels.attach_book(book, evals))

    def test_changed_previous_discards_report_a_full_repaint(self) -> None:
        """이전 폐기 집합이 바뀌면 같은 배치라도 전 행 다시 그리기를 요청하는지 검증"""
        labels = EncodeStateLabels()
        evals = [_ev("a.mp4"), _ev("b.mp4")]
        labels.reset(evals, _ROOT)
        book = EncodeBatchBook()
        labels.attach_book(book, evals)
        labels.set_previous_discard_provider(lambda _evals, _root: frozenset({_path("a.mp4")}))
        self.assertTrue(labels.attach_book(book, evals))
        self.assertEqual(labels.label_of(evals[0]), PREVIOUS_DISCARD_LABEL)


class EncodeStateTooltipTests(unittest.TestCase):
    """표기 툴팁이 배치 상태와 이전 폐기를 따르는지 검증"""

    def test_batch_tooltip_wins(self) -> None:
        """배치 상태가 있으면 그 상태의 툴팁을 돌려주는지 검증"""
        labels = EncodeStateLabels()
        ev = _ev("a.mp4")
        labels.reset([ev], _ROOT)
        book = EncodeBatchBook()
        book.start([_path("a.mp4")])
        labels.attach_book(book, [ev])
        self.assertEqual(labels.tooltip_of(ev), book.tooltip_of(_path("a.mp4")))

    def test_previous_discard_tooltip_without_a_batch(self) -> None:
        """배치가 없고 이전 폐기 대상이면 이전 폐기 안내 문장을 돌려주는지 검증"""
        labels = EncodeStateLabels()
        ev = _ev("a.mp4")
        labels.set_previous_discard_provider(lambda _evals, _root: frozenset({_path("a.mp4")}))
        labels.reset([ev], _ROOT)
        self.assertEqual(labels.tooltip_of(ev), PREVIOUS_DISCARD_TIP)

    def test_no_tooltip_for_a_plain_target(self) -> None:
        """배치도 이전 폐기도 없는 행의 툴팁이 없는지 검증"""
        labels = EncodeStateLabels()
        ev = _ev("a.mp4")
        labels.reset([ev], _ROOT)
        self.assertIsNone(labels.tooltip_of(ev))

    def test_book_without_a_state_falls_back_to_the_previous_discard_tip(self) -> None:
        """배치에 없는 행은 배치 툴팁 대신 이전 폐기 안내를 돌려주는지 검증"""
        labels = EncodeStateLabels()
        ev = _ev("a.mp4")
        labels.set_previous_discard_provider(lambda _evals, _root: frozenset({_path("a.mp4")}))
        labels.reset([ev], _ROOT)
        book = EncodeBatchBook()
        book.start([_path("b.mp4")])
        labels.attach_book(book, [ev])
        self.assertEqual(labels.tooltip_of(ev), PREVIOUS_DISCARD_TIP)

    def test_book_without_a_state_and_no_discard_has_no_tooltip(self) -> None:
        """배치에도 이전 폐기에도 없는 행의 툴팁이 없는지 검증"""
        labels = EncodeStateLabels()
        ev = _ev("a.mp4")
        labels.reset([ev], _ROOT)
        book = EncodeBatchBook()
        book.start([_path("b.mp4")])
        labels.attach_book(book, [ev])
        self.assertIsNone(labels.tooltip_of(ev))


class EncodeStateSortRankTests(unittest.TestCase):
    """정렬 순위가 승인된 표기 순서를 따르는지 검증"""

    def test_rank_follows_the_label_order(self) -> None:
        """각 표기의 순위가 `ENCODE_STATE_SORT_RANK` 값과 같은지 검증"""
        labels = EncodeStateLabels()
        evals = [_ev("a.mp4"), _ev("b.mp4")]
        labels.reset(evals, _ROOT)
        book = EncodeBatchBook()
        book.start([_path("a.mp4")])
        book.apply(_path("a.mp4"), EncodeState.DONE, "")
        labels.attach_book(book, evals)
        self.assertEqual(labels.sort_rank_of(evals[0]), ENCODE_STATE_SORT_RANK[STATUS_DONE])
        self.assertEqual(labels.sort_rank_of(evals[1]), ENCODE_STATE_SORT_RANK[STATUS_ENCODE_TARGET])

    def test_blank_rows_get_the_last_rank(self) -> None:
        """표기가 없는 행이 빈칸 순위로 맨 뒤에 놓이는지 검증"""
        labels = EncodeStateLabels()
        ev = _ev("a.mp4", is_encode=False)
        labels.reset([ev], _ROOT)
        self.assertEqual(labels.sort_rank_of(ev), ENCODE_STATE_BLANK_SORT_RANK)

    def test_pending_ranks_before_target(self) -> None:
        """대기 순위가 대상보다 앞이라 오름차순에서 처리 중인 대기가 먼저 오는지 검증"""
        self.assertLess(
            ENCODE_STATE_SORT_RANK[STATUS_PENDING],
            ENCODE_STATE_SORT_RANK[STATUS_ENCODE_TARGET],
        )


class EncodeStateRowToneTests(unittest.TestCase):
    """행 강조 색이 진행 중과 일시중지 상태에서만 나오는지 검증"""

    def test_running_and_paused_rows_get_a_tone(self) -> None:
        """진행 중과 일시중지 행이 팔레트의 강조 색을 돌려주는지 검증"""
        labels = EncodeStateLabels()
        running, paused = _ev("a.mp4"), _ev("b.mp4")
        labels.reset([running, paused], _ROOT)
        book = EncodeBatchBook()
        book.start([_path("a.mp4"), _path("b.mp4")])
        book.apply(_path("a.mp4"), EncodeState.RUNNING, "")
        book.apply(_path("b.mp4"), EncodeState.RUNNING, "")
        book.set_item_paused(_path("b.mp4"), True)
        labels.attach_book(book, [running, paused])
        self.assertEqual(
            labels.row_tone_of(running, DARK_PALETTE),
            (DARK_PALETTE.row_running_bg, DARK_PALETTE.row_running_accent),
        )
        self.assertEqual(
            labels.row_tone_of(paused, DARK_PALETTE),
            (DARK_PALETTE.row_paused_bg, DARK_PALETTE.row_paused_accent),
        )

    def test_other_rows_have_no_tone(self) -> None:
        """진행 중도 일시중지도 아닌 행은 강조 색이 없는지 검증"""
        labels = EncodeStateLabels()
        pending, blank = _ev("a.mp4"), _ev("b.mp4", is_encode=False)
        labels.reset([pending, blank], _ROOT)
        book = EncodeBatchBook()
        book.start([_path("a.mp4")])
        labels.attach_book(book, [pending, blank])
        self.assertIsNone(labels.row_tone_of(pending, DARK_PALETTE))
        self.assertIsNone(labels.row_tone_of(blank, DARK_PALETTE))


class ChangedEncodeRowSpansTests(unittest.TestCase):
    """배치 이벤트에서 다시 그릴 행 구간 판정을 검증"""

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

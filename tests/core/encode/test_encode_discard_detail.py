"""결과 폐기 상세(encode_discard_detail)의 단위 테스트: 단계 판정, 값이 없는 항목 빼기, 원본보다 작은 결과"""

import unittest

from src.core.encode.encode_discard_detail import (
    DIFFERENCE_TEMPLATE,
    HINT_TEXT,
    OUTCOME_BASE_TEXT,
    OUTCOME_TEXT,
    STAGE_EARLY_STOP,
    STAGE_ORDER,
    STAGE_POST_CHECK,
    STAGE_SAMPLE,
    DiscardReasons,
    detail_fields,
    detail_summary,
    detail_tooltip,
    discard_detail,
)
from src.core.encode.encode_previous_discard import PREVIOUS_DISCARD_TIP
from src.core.encode.encode_progress_values import DiscardRow

MB_BYTES: int = 1024 * 1024
REASONS = DiscardReasons(
    early_stop="진행 중 중단, 예상 크기가 원본보다 큼",
    sample_predict="사전 예측, 예상 크기가 원본보다 큼",
    larger_than_source="결과가 원본보다 큼",
)


def _row(
    expected: int | None = 60 * MB_BYTES,
    measured: int | None = 130 * MB_BYTES,
    *,
    estimated: bool = False,
    sample_predicted: bool = False,
    source: int = 100 * MB_BYTES,
    user_discarded: bool = False,
) -> DiscardRow:
    return DiscardRow("a.mp4", source, expected, measured, estimated, sample_predicted, user_discarded)


class StageTests(unittest.TestCase):
    """세 단계 판정: 사전 예측, 진행 중 판정, 사후 검사"""

    def test_sample_prediction_is_the_first_stage(self) -> None:
        """사전 예측 표시가 있는 행은 사전 예측 단계이고 측정 값 이름도 사전 예측"""
        detail = discard_detail(_row(estimated=False, sample_predicted=True), REASONS.sample_predict, REASONS)
        self.assertEqual(detail.stage, STAGE_SAMPLE)
        self.assertEqual(detail.measured_label, "사전 예측")

    def test_early_stop_is_the_middle_stage_even_from_the_reason_only(self) -> None:
        """추정 표시가 없어도 사유가 조기 중단이면 진행 중 판정 단계"""
        detail = discard_detail(_row(estimated=False), REASONS.early_stop, REASONS)
        self.assertEqual(detail.stage, STAGE_EARLY_STOP)
        self.assertEqual(detail.measured_label, "추정")

    def test_larger_than_source_after_the_check_is_the_last_stage(self) -> None:
        """측정 값이 실제 결과인 행은 사후 검사 단계이고 측정 값 이름은 결과"""
        detail = discard_detail(_row(estimated=False), REASONS.larger_than_source, REASONS)
        self.assertEqual(detail.stage, STAGE_POST_CHECK)
        self.assertEqual(detail.measured_label, "결과")

    def test_stage_is_one_of_the_three_named_constants(self) -> None:
        """모든 판정 결과가 세 단계 이름 중 하나"""
        for row, reason in (
            (_row(sample_predicted=True), ""),
            (_row(estimated=True), ""),
            (_row(), ""),
        ):
            self.assertIn(discard_detail(row, reason, REASONS).stage, STAGE_ORDER)


class FieldTests(unittest.TestCase):
    """격자 값: 원본, 판정 예상, 측정, 그 뒤, 해볼 수 있는 것"""

    def test_all_values_are_filled_for_a_full_row(self) -> None:
        """값이 다 있으면 다섯 줄을 이름 순서대로 채우고 원본 대비 차이를 괄호 없이 붙임"""
        detail = discard_detail(_row(estimated=True), REASONS.early_stop, REASONS)
        self.assertEqual(detail.source_text, "100.0 MB")
        self.assertEqual(detail.expected_text, "60.0 MB")
        self.assertEqual(detail.measured_text, "130.0 MB")
        self.assertEqual(detail.difference_text, DIFFERENCE_TEMPLATE.format(size="30.0 MB", word="큼"))
        self.assertEqual((detail.outcome_text, detail.hint_text), (OUTCOME_TEXT, HINT_TEXT))
        labels = [field.label for field in detail_fields(detail)]
        self.assertEqual(labels, ["원본 크기", "판정 예상", "추정", "그 뒤", "해볼 수 있는 것"])
        self.assertNotIn("(", detail_fields(detail)[2].value)

    def test_missing_expected_and_measured_numbers_are_left_out(self) -> None:
        """판정 예상과 잰 크기가 없으면 그 줄과 차이 문구를 빼고 나머지 줄만 남김"""
        detail = discard_detail(_row(expected=None, measured=None), REASONS.early_stop, REASONS)
        self.assertEqual((detail.expected_text, detail.measured_text, detail.difference_text), ("", "", ""))
        labels = [field.label for field in detail_fields(detail)]
        self.assertEqual(labels, ["원본 크기", "그 뒤", "해볼 수 있는 것"])

    def test_result_smaller_than_the_source_reads_as_smaller(self) -> None:
        """잰 결과가 원본보다 작으면 차이 문구가 작음으로 나감"""
        detail = discard_detail(_row(measured=90 * MB_BYTES), REASONS.larger_than_source, REASONS)
        self.assertEqual(detail.difference_text, DIFFERENCE_TEMPLATE.format(size="10.0 MB", word="작음"))

    def test_same_size_has_no_difference_text(self) -> None:
        """잰 크기가 원본과 같으면 차이 문구는 빈 문자열"""
        detail = discard_detail(_row(measured=100 * MB_BYTES), REASONS.larger_than_source, REASONS)
        self.assertEqual(detail.difference_text, "")

    def test_every_label_carries_a_tooltip(self) -> None:
        """판정 예상과 측정 값 이름에 뜻을 풀어 주는 툴팁이 붙음"""
        detail = discard_detail(_row(estimated=True), REASONS.early_stop, REASONS)
        fields = {field.label: field for field in detail_fields(detail)}
        self.assertTrue(fields["판정 예상"].label_tip)
        self.assertTrue(fields["추정"].label_tip)
        self.assertTrue(fields["원본 크기"].label_tip)
        self.assertIn("환산", fields["추정"].label_tip)

    def test_tooltip_lists_the_stage_and_every_field(self) -> None:
        """행 툴팁은 단계 이름과 각 격자 줄을 줄바꿈으로 담음"""
        detail = discard_detail(_row(estimated=True), REASONS.early_stop, REASONS)
        lines = detail_tooltip(detail).split("\n")
        self.assertIn(STAGE_EARLY_STOP, lines[0])
        self.assertEqual(len(lines), 1 + len(detail_fields(detail)))
        self.assertIn("해볼 수 있는 것", lines[-1])

    def test_reasons_can_be_omitted(self) -> None:
        """사유 문구를 넘기지 않아도 행의 표시만으로 단계를 정함"""
        detail = discard_detail(_row(estimated=True), "")
        self.assertEqual(detail.stage, STAGE_EARLY_STOP)

    def test_summary_is_one_line_with_stage_size_and_difference(self) -> None:
        """상자 한 줄 요약은 단계와 잰 크기, 원본 대비 차이를 괄호 없이 이어 씀"""
        detail = discard_detail(_row(estimated=True), REASONS.early_stop, REASONS)
        summary = detail_summary(detail)
        self.assertNotIn("\n", summary)
        self.assertNotIn("(", summary)
        self.assertEqual(
            summary,
            "진행 중 판정, 추정 130.0 MB, 원본보다 30.0 MB 큼",
        )

    def test_summary_without_a_measure_keeps_only_the_outcome(self) -> None:
        """잰 크기가 없으면 단계와 그 뒤 처리 첫 문장만 남겨 크기를 지어내지 않음"""
        detail = discard_detail(_row(expected=None, measured=None), REASONS.early_stop, REASONS)
        self.assertEqual(detail_summary(detail), "진행 중 판정, 임시 결과 파일은 지웠고 원본은 그대로입니다")


class UserDiscardTests(unittest.TestCase):
    """사용자가 직접 폐기한 행은 다음 인코딩 안내와 해볼 수 있는 것, 이전 폐기 툴팁을 쓰지 않음"""

    def test_user_discard_has_no_next_run_sentence_hint_or_previous_tooltip(self) -> None:
        """사용자 폐기 행은 원본 보존 문장만 쓰고 해볼 수 있는 것 줄과 이전 폐기 툴팁을 뺌"""
        detail = discard_detail(_row(user_discarded=True), "", REASONS)
        self.assertEqual(detail.outcome_text, OUTCOME_BASE_TEXT)
        self.assertNotIn("다음 인코딩", detail.outcome_text)
        self.assertEqual(detail.hint_text, "")
        fields = {field.label: field for field in detail_fields(detail)}
        self.assertNotIn("해볼 수 있는 것", fields)
        self.assertEqual(fields["그 뒤"].label_tip, "")

    def test_gate_discard_keeps_next_run_sentence_hint_and_previous_tooltip(self) -> None:
        """사후 검증에서 폐기한 행은 다음 인코딩 안내, 해볼 수 있는 것, 이전 폐기 툴팁을 그대로 씀"""
        detail = discard_detail(_row(), REASONS.larger_than_source, REASONS)
        self.assertEqual(detail.outcome_text, OUTCOME_TEXT)
        fields = {field.label: field for field in detail_fields(detail)}
        self.assertIn("해볼 수 있는 것", fields)
        self.assertEqual(fields["그 뒤"].label_tip, PREVIOUS_DISCARD_TIP)


if __name__ == "__main__":
    unittest.main(verbosity=2)

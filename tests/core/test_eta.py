import math
import unittest

from src.core.eta import (
    FULL_PERCENT,
    MIN_SAMPLE_COUNT,
    RESTORE_EVALUATION_RANGE,
    RESTORE_SCAN_RANGE,
    RESTORE_STAGE_WEIGHTS,
    ProgressEstimator,
    format_approx_duration,
    format_estimate_label,
    format_rate,
    format_remaining,
    scale_progress,
    stage_progress_range,
)


class _FakeClock:
    """테스트에서 시각을 직접 진행시키는 가짜 시계"""

    def __init__(self) -> None:
        self.now: float = 0.0

    def __call__(self) -> float:
        return self.now


class TestProgressEstimator(unittest.TestCase):
    """표본 부족 구간 보류와 누적 평균 속도 기반 남은 시간 계산을 검증"""

    def setUp(self) -> None:
        self.clock = _FakeClock()
        self.estimator = ProgressEstimator(clock=self.clock)

    def test_estimate_withheld_until_min_sample_count(self) -> None:
        self.clock.now = 10.0
        self.estimator.estimate(0, 100)
        self.clock.now = 20.0
        result = self.estimator.estimate(MIN_SAMPLE_COUNT - 1, 100)
        self.assertIsNone(result.rate_per_sec)
        self.assertIsNone(result.remaining_sec)
        self.assertEqual(result.done, MIN_SAMPLE_COUNT - 1)

    def test_estimate_withheld_until_min_elapsed(self) -> None:
        self.clock.now = 0.0
        self.estimator.estimate(0, 100)
        self.clock.now = 1.0
        result = self.estimator.estimate(MIN_SAMPLE_COUNT, 100)
        self.assertIsNone(result.remaining_sec)

    def test_remaining_from_rate_since_anchor(self) -> None:
        # 기준점(0초, 0개) 이후 10초에 20개 완료 -> 2개/초, 남은 80개는 40초
        self.clock.now = 0.0
        self.estimator.estimate(0, 100)
        self.clock.now = 10.0
        result = self.estimator.estimate(20, 100)
        self.assertAlmostEqual(result.rate_per_sec or 0.0, 2.0)
        self.assertAlmostEqual(result.remaining_sec or 0.0, 40.0)

    def test_skipped_burst_before_anchor_does_not_inflate_rate(self) -> None:
        # 키프레임 보강은 건너뛴 40개를 시작 직후 한꺼번에 보고하므로 속도 계산에서 제외되어야 함
        self.clock.now = 0.0
        self.estimator.estimate(40, 100)
        self.clock.now = 10.0
        result = self.estimator.estimate(50, 100)
        self.assertAlmostEqual(result.rate_per_sec or 0.0, 1.0)
        self.assertAlmostEqual(result.remaining_sec or 0.0, 50.0)

    def test_remaining_zero_when_done(self) -> None:
        self.clock.now = 0.0
        self.estimator.estimate(0, 50)
        self.clock.now = 10.0
        result = self.estimator.estimate(50, 50)
        self.assertEqual(result.remaining_sec, 0.0)

    def test_fractional_done_updates_remaining_within_one_item(self) -> None:
        """세부 단계를 반영한 소수 완료 수가 한 항목 안에서도 남은 시간을 갱신하는지 검증"""
        self.clock.now = 0.0
        self.estimator.estimate(0.0, 10)
        self.clock.now = 10.0
        result = self.estimator.estimate(1.5, 10)
        self.assertAlmostEqual(result.rate_per_sec or 0.0, 0.15)
        self.assertAlmostEqual(result.remaining_sec or 0.0, 8.5 / 0.15)

    def test_fractional_done_waits_for_elapsed_threshold(self) -> None:
        """소수 진행이라도 경과 시간이 짧으면 추정을 보류해 초반 흔들림을 막는지 검증"""
        self.clock.now = 0.0
        self.estimator.estimate(0.0, 10)
        self.clock.now = 1.0
        result = self.estimator.estimate(0.5, 10)
        self.assertIsNone(result.remaining_sec)

    def test_fractional_done_requires_minimum_gain(self) -> None:
        """소수 진행이라도 최소 증가분에 못 미치면 추정하지 않는지 검증"""
        self.clock.now = 0.0
        self.estimator.estimate(0.0, 10)
        self.clock.now = 10.0
        result = self.estimator.estimate(0.05, 10)
        self.assertIsNone(result.remaining_sec)

    def test_fractional_done_estimates_well_inside_one_item(self) -> None:
        """한 항목 안의 작은 소수 진행에서도 남은 시간이 갱신되는지 검증"""
        self.clock.now = 0.0
        self.estimator.estimate(0.0, 10)
        self.clock.now = 10.0
        result = self.estimator.estimate(0.2, 10)
        self.assertAlmostEqual(result.rate_per_sec or 0.0, 0.02)
        self.assertAlmostEqual(result.remaining_sec or 0.0, 9.8 / 0.02)

    def test_fractional_done_reaches_zero_remaining_at_total(self) -> None:
        """소수 진행이 전체에 닿으면 남은 시간이 0인지 검증"""
        self.clock.now = 0.0
        self.estimator.estimate(0.0, 3)
        self.clock.now = 10.0
        result = self.estimator.estimate(3.0, 3)
        self.assertEqual(result.remaining_sec, 0.0)

    def test_elapsed_counts_from_start(self) -> None:
        self.clock.now = 100.0
        self.estimator.start()
        self.clock.now = 110.0
        result = self.estimator.estimate(0, 40)
        self.assertAlmostEqual(result.elapsed_sec, 10.0)

    def test_elapsed_sec_available_without_estimate(self) -> None:
        self.clock.now = 5.0
        self.estimator.start()
        self.clock.now = 9.5
        self.assertAlmostEqual(self.estimator.elapsed_sec(), 4.5)

    def test_seconds_per_item_excludes_anchor_items(self) -> None:
        self.clock.now = 0.0
        self.estimator.estimate(10, 100)
        self.clock.now = 30.0
        # 기준점 이전 10개는 시간과 항목 수 모두에서 제외
        self.assertAlmostEqual(self.estimator.seconds_per_item(100) or 0.0, 30.0 / 90)

    def test_seconds_per_item_none_without_anchor(self) -> None:
        self.assertIsNone(self.estimator.seconds_per_item(10))


class TestScaleProgress(unittest.TestCase):
    """진행 구간 환산이 구간 안으로 클램프되고 복원 구간이 이어 붙는지 검증"""

    def test_restore_ranges_are_derived_from_one_anchor(self) -> None:
        # 판정 0..60%, 평가는 판정 끝(60)에서 100까지 이어짐
        self.assertEqual(RESTORE_SCAN_RANGE, (0, 60))
        self.assertEqual(RESTORE_EVALUATION_RANGE, (60, 40))

    def test_scale_progress_maps_into_the_range(self) -> None:
        self.assertEqual(scale_progress(0, 100, (0, 60)), 0)
        self.assertEqual(scale_progress(50, 100, (0, 60)), 30)
        self.assertEqual(scale_progress(100, 100, (0, 60)), 60)
        self.assertEqual(scale_progress(50, 100, (60, 40)), 80)
        self.assertEqual(scale_progress(100, 100, (60, 40)), 100)

    def test_scale_progress_clamps_out_of_range_inputs(self) -> None:
        self.assertEqual(scale_progress(200, 100, (60, 40)), 100)
        self.assertEqual(scale_progress(-5, 100, (0, 60)), 0)

    def test_zero_total_does_not_divide_by_zero(self) -> None:
        self.assertEqual(scale_progress(0, 0, (60, 40)), 60)


class TestStageProgressRange(unittest.TestCase):
    """복원 2단계 하위 단계 구간이 60..100을 겹치지 않게 나눠 채우는지 검증"""

    def test_stage_ranges_are_contiguous_and_fill_the_whole_range(self) -> None:
        previous_end = RESTORE_EVALUATION_RANGE[0]
        for stage, _weight in RESTORE_STAGE_WEIGHTS:
            start, span = stage_progress_range(stage)
            self.assertEqual(start, previous_end)
            self.assertGreater(span, 0)
            previous_end = start + span
        self.assertEqual(previous_end, RESTORE_EVALUATION_RANGE[0] + RESTORE_EVALUATION_RANGE[1])

    def test_stage_ranges_never_start_before_the_evaluation_range(self) -> None:
        for stage, _weight in RESTORE_STAGE_WEIGHTS:
            start, _span = stage_progress_range(stage)
            self.assertGreaterEqual(start, RESTORE_EVALUATION_RANGE[0])

    def test_unknown_stage_returns_the_full_range(self) -> None:
        self.assertEqual(stage_progress_range("unknown"), RESTORE_EVALUATION_RANGE)

    def test_last_stage_reaches_the_full_percent(self) -> None:
        start, span = stage_progress_range(RESTORE_STAGE_WEIGHTS[-1][0])
        self.assertEqual(start + span, FULL_PERCENT)


class TestApproxFormatting(unittest.TestCase):
    """추정 시간과 속도 표기의 반올림 경계를 검증"""

    def test_seconds_rounded_up_to_step(self) -> None:
        cases = [(0.0, "약 5초"), (1.0, "약 5초"), (5.0, "약 5초"), (5.1, "약 10초"), (29.3, "약 30초"), ]
        for seconds, expected in cases:
            with self.subTest(seconds=seconds):
                self.assertEqual(format_approx_duration(seconds), expected)

    def test_non_finite_and_non_positive_values_use_minimum_step(self) -> None:
        """NaN, 무한대, 0 이하 추정값이 예외 없이 최소 표시 단위로 대체됨을 검증"""
        for value in (math.nan, math.inf, -math.inf, 0.0, -5.0):
            with self.subTest(value=value):
                self.assertEqual(format_approx_duration(value), "약 5초")

    def test_minutes_use_korean_summary(self) -> None:
        self.assertEqual(format_approx_duration(59.9), "약 1분")
        self.assertEqual(format_approx_duration(60.0), "약 1분")
        self.assertEqual(format_approx_duration(3700.0), "약 1시간 1분")

    def test_rate_one_decimal(self) -> None:
        self.assertEqual(format_rate(1.84), "1.8개/초")
        self.assertEqual(format_rate(2.0), "2.0개/초")

    def test_remaining_text_states(self) -> None:
        self.assertEqual(format_remaining(None), "남은 시간 계산 중")
        self.assertEqual(format_remaining(28.0), "약 30초 남음")

    def test_estimate_label_states(self) -> None:
        self.assertEqual(format_estimate_label(0, 0.0), "분석할 영상 없음")
        self.assertEqual(format_estimate_label(0, None), "분석할 영상 없음")
        self.assertEqual(format_estimate_label(31, None), "31개, 측정 전")
        self.assertEqual(format_estimate_label(1200, 65.0), "1,200개, 약 1분")


if __name__ == "__main__":
    unittest.main()

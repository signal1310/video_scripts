"""BD-Rate 계산과 4.3절 채택 판정의 합성 곡선 단위 테스트"""

import unittest

from scripts.policy_bdrate import Criteria, bd_rate, decide, judge

# - 화질 축이 고르게 오르고 비트레이트가 지수로 오르는 기준 곡선
REFERENCE: list[tuple[float, float]] = [
    (800.0, 70.0),
    (1200.0, 76.0),
    (1900.0, 82.0),
    (3000.0, 87.0),
    (4800.0, 91.0),
    (7600.0, 94.0),
]


def scaled(points: list[tuple[float, float]], factor: float) -> list[tuple[float, float]]:
    """비트레이트만 배수로 바꾼 곡선"""
    return [(kbps * factor, metric) for kbps, metric in points]


def tune_rows(rates: list[float | None], **extra: float | None) -> list[dict[str, float | None]]:
    """조정용 행 목록. None은 측정 실패"""
    return [{"bd_rate": rate, **extra} for rate in rates]


class BdRateTests(unittest.TestCase):
    """BD-Rate 수용 기준: 동일, 10%차, 겹침 없음, 3점, 좌우 교환, 경계 겹침"""

    def test_identical_curves_are_zero(self) -> None:
        value = bd_rate(REFERENCE, REFERENCE)
        self.assertIsNotNone(value)
        assert value is not None
        self.assertAlmostEqual(value, 0.0, delta=1e-6)

    def test_ten_percent_less_bitrate_is_minus_ten(self) -> None:
        value = bd_rate(REFERENCE, scaled(REFERENCE, 0.9))
        self.assertIsNotNone(value)
        assert value is not None
        self.assertAlmostEqual(value, -10.0, delta=0.01)

    def test_swapped_sides_are_plus_eleven_point_eleven(self) -> None:
        value = bd_rate(scaled(REFERENCE, 0.9), REFERENCE)
        self.assertIsNotNone(value)
        assert value is not None
        self.assertAlmostEqual(value, 11.11, delta=0.02)

    def test_non_overlapping_curves_are_none(self) -> None:
        other = [(kbps, metric + 40.0) for kbps, metric in REFERENCE]
        self.assertIsNone(bd_rate(REFERENCE, other))

    def test_empty_curve_is_none(self) -> None:
        self.assertIsNone(bd_rate([], REFERENCE))
        self.assertIsNone(bd_rate(REFERENCE, []))

    def test_three_point_curves_are_none(self) -> None:
        self.assertIsNone(bd_rate(REFERENCE[:3], scaled(REFERENCE[:3], 0.9)))

    def test_points_that_do_not_increase_are_dropped(self) -> None:
        saturated = [*REFERENCE, (8000.0, 94.0)]
        value = bd_rate(REFERENCE, saturated)
        self.assertIsNotNone(value)
        assert value is not None
        self.assertAlmostEqual(value, 0.0, delta=1e-6)

    def test_exact_half_overlap_is_accepted(self) -> None:
        # - 짧은 곡선 범위(30)의 정확히 50%(15)만 겹치면 통과(경계는 이상 포함)
        reference = [(1000.0, 70.0), (1500.0, 80.0), (2000.0, 90.0), (2500.0, 100.0)]
        candidate = [(900.0, 85.0), (1300.0, 95.0), (1900.0, 105.0), (2900.0, 115.0)]
        self.assertIsNotNone(bd_rate(reference, candidate))
        # - 겹침이 15에 못 미치면(14.9) None
        narrow = [(900.0, 85.1), (1300.0, 95.0), (1900.0, 105.0), (2900.0, 115.2)]
        self.assertIsNone(bd_rate(reference, narrow))


class JudgeTests(unittest.TestCase):
    """4.3절 판정 표의 행마다 한 테스트와 경계값"""

    def test_sample_shortage_keeps(self) -> None:
        rows = tune_rows([-10.0] * 6 + [None] * 4)
        self.assertEqual(judge(rows, [], 1.0), "KEEP")
        self.assertEqual(decide(rows, [], 1.0)[1], "sample-shortage")

    def test_gain_too_small_keeps(self) -> None:
        self.assertEqual(judge(tune_rows([-2.0] * 10), [], 1.0), "KEEP")

    def test_allocated_missing_clips_block_adopt(self) -> None:
        # - 11개 배정 중 7개만 측정(64%)이면, 행 7개만 보면 100%라 ADOPT가 나옴
        rows = tune_rows([-9.0] * 7)
        self.assertEqual(judge(rows, [], 1.0, allocated_tune=11), "KEEP")
        self.assertEqual(decide(rows, [], 1.0, allocated_tune=11)[1], "sample-shortage")

    def test_allocated_exact_threshold_still_adopts(self) -> None:
        # - 11 * 0.70 = 7.7, 측정 8개는 통과(경계는 이상 포함)
        self.assertEqual(judge(tune_rows([-9.0] * 8), [], 1.0, allocated_tune=11), "ADOPT")

    def test_allocated_default_is_row_count(self) -> None:
        self.assertEqual(judge(tune_rows([-9.0] * 7), [], 1.0), "ADOPT")

    def test_allocation_ten_needs_seven_measured(self) -> None:
        # - 10 * 0.70 = 7.0, 측정 7개는 통과(경계는 이상 포함), 6개는 표본 부족
        self.assertEqual(judge(tune_rows([-9.0] * 7), [], 1.0, allocated_tune=10), "ADOPT")
        self.assertEqual(decide(tune_rows([-9.0] * 6), [], 1.0, allocated_tune=10)[1], "sample-shortage")

    def test_empty_tune_rows_are_sample_shortage(self) -> None:
        self.assertEqual(decide([], [], 1.0), ("KEEP", "sample-shortage"))
        self.assertEqual(decide([], [], 1.0, allocated_tune=10), ("KEEP", "sample-shortage"))

    def test_exact_three_percent_is_not_small_gain(self) -> None:
        self.assertEqual(judge(tune_rows([-3.0] * 10), [], 1.0), "ADOPT")

    def test_two_holdout_regressions_keep(self) -> None:
        self.assertEqual(judge(tune_rows([-9.0] * 10), tune_rows([3.0, 2.5]), 1.0), "KEEP")

    def test_exact_two_percent_holdout_is_not_regression(self) -> None:
        self.assertEqual(judge(tune_rows([-9.0] * 10), tune_rows([2.0, 2.0]), 1.0), "ADOPT")

    def test_exact_double_time_is_not_too_slow(self) -> None:
        verdict, reason = decide(tune_rows([-9.0] * 10), [], 2.00)
        self.assertNotEqual(reason, "too-slow")
        self.assertEqual(verdict, "SPLIT")

    def test_over_double_time_keeps(self) -> None:
        self.assertEqual(decide(tune_rows([-9.0] * 10), [], 2.01)[1], "too-slow")

    def test_moderate_slowdown_with_small_gain_keeps(self) -> None:
        self.assertEqual(judge(tune_rows([-5.0] * 10), [], 1.31), "KEEP")

    def test_moderate_slowdown_with_big_gain_splits(self) -> None:
        self.assertEqual(judge(tune_rows([-9.0] * 10), [], 1.31), "SPLIT")

    def test_exact_thirty_percent_is_not_moderate(self) -> None:
        self.assertEqual(judge(tune_rows([-5.0] * 10), [], 1.30), "ADOPT")

    def test_exact_eight_percent_gain_splits_at_moderate_slowdown(self) -> None:
        self.assertEqual(judge(tune_rows([-8.0] * 10), [], 1.40), "SPLIT")

    def test_auxiliary_opposite_splits(self) -> None:
        self.assertEqual(judge(tune_rows([-9.0] * 10, xpsnr=2.5), [], 1.0), "SPLIT")
        self.assertEqual(judge(tune_rows([-9.0] * 10, ssim=2.5), [], 1.0), "SPLIT")
        self.assertEqual(judge(tune_rows([-9.0] * 10, cambi=0.6), [], 1.0), "SPLIT")
        self.assertEqual(judge(tune_rows([-9.0] * 10, vmaf_low5=-0.6), [], 1.0), "SPLIT")

    def test_auxiliary_boundary_is_not_opposite(self) -> None:
        self.assertEqual(judge(tune_rows([-9.0] * 10, xpsnr=2.0), [], 1.0), "ADOPT")
        self.assertEqual(judge(tune_rows([-9.0] * 10, cambi=0.5), [], 1.0), "ADOPT")
        self.assertEqual(judge(tune_rows([-9.0] * 10, vmaf_low5=-0.5), [], 1.0), "ADOPT")

    def test_otherwise_adopts(self) -> None:
        self.assertEqual(judge(tune_rows([-9.0] * 10), [], 1.0), "ADOPT")

    def test_custom_criteria_changes_boundaries(self) -> None:
        criteria = Criteria(min_bd_gain=-5.0)
        self.assertEqual(judge(tune_rows([-4.0] * 10), [], 1.0, criteria), "KEEP")


if __name__ == "__main__":
    unittest.main()

"""길이 가중 진행 비율: 끝난 항목은 길이 전체, 진행 중 항목은 처리한 위치를 세고, 비율이 1을 넘거나 줄지 않는지 검증"""

import unittest

from src.core.encode.encode_progress_estimate import (
    CALCULATING_TEXT,
    RateWindow,
    consistent_remaining_sec,
    estimate_ready,
    remaining_by_rate,
    remaining_text,
    weighted_durations,
    weighted_fraction,
    weighted_progress,
)
from src.core.encode.encode_progress_view import NO_VALUE_TEXT


class WeightedDurationsTests(unittest.TestCase):
    """길이를 모르는 항목은 아는 항목 평균 길이로 채우고, 아는 길이가 없으면 0으로 둠"""

    def test_unknown_duration_falls_back_to_the_average_of_known_items(self) -> None:
        self.assertEqual(weighted_durations([600.0, 60.0, 60.0, 0.0]), (600.0, 60.0, 60.0, 240.0))

    def test_no_known_duration_gives_zeros(self) -> None:
        self.assertEqual(weighted_durations([0.0, -5.0]), (0.0, 0.0))
        self.assertEqual(weighted_durations([]), ())


class WeightedProgressTests(unittest.TestCase):
    """처리한 길이와 전체 길이, 가중 비율의 값과 한계 조건을 검증"""

    def test_finished_long_item_carries_its_full_duration(self) -> None:
        """600초 영상 하나만 끝나고 60초 영상 넷이 남았으면 처리한 길이는 600초, 비율은 600/840"""
        processed, total = weighted_progress(
            [600.0, 60.0, 60.0, 60.0, 60.0], [True, False, False, False, False], [0.0] * 5
        )
        self.assertEqual(processed, 600.0)
        self.assertEqual(total, 840.0)
        fraction = weighted_fraction([600.0, 60.0, 60.0, 60.0, 60.0], [True, False, False, False, False], [0.0] * 5)
        assert fraction is not None
        self.assertAlmostEqual(fraction, 600.0 / 840.0)

    def test_running_item_counts_the_position_it_reached(self) -> None:
        """진행 중 항목은 길이 전체가 아니라 처리한 위치만 셈. 위치가 길이를 넘으면 길이로 자름"""
        self.assertEqual(weighted_progress([100.0], [False], [40.0]), (40.0, 100.0))
        self.assertEqual(weighted_progress([100.0], [False], [140.0]), (100.0, 100.0))
        self.assertEqual(weighted_progress([100.0], [False], [-10.0]), (0.0, 100.0))

    def test_fraction_never_exceeds_one_and_ends_at_one(self) -> None:
        self.assertEqual(weighted_fraction([60.0, 60.0], [True, True], [60.0, 60.0]), 1.0)
        self.assertEqual(weighted_fraction([60.0], [True], [600.0]), 1.0)

    def test_fraction_keeps_the_previous_value_when_a_restart_drops_the_position(self) -> None:
        """재시작으로 위치가 0으로 돌아가면 이전 비율을 유지해 막대가 되돌아가지 않음"""
        self.assertEqual(weighted_fraction([100.0], [False], [0.0], previous_fraction=0.4), 0.4)
        self.assertEqual(weighted_fraction([100.0], [False], [10.0], previous_fraction=0.4), 0.4)

    def test_unknown_total_returns_the_previous_fraction(self) -> None:
        self.assertIsNone(weighted_fraction([0.0], [False], [0.0]))
        self.assertEqual(weighted_fraction([0.0], [False], [0.0], previous_fraction=0.25), 0.25)

    def test_mismatched_sequence_lengths_raise(self) -> None:
        with self.assertRaises(ValueError):
            weighted_progress([60.0, 60.0], [True], [0.0, 0.0])


class RateWindowTests(unittest.TestCase):
    """최근 창 속도가 최근 구간만 반영하고, 표본이 모자라면 시작부터 평균을 쓰며, 창 밖 정체 시간을 빼는지 검증"""

    def test_needs_two_samples_before_reporting_a_rate(self) -> None:
        window = RateWindow()
        self.assertIsNone(window.rate())
        window.add(0.0, 0.0)
        self.assertIsNone(window.rate())
        window.add(10.0, 20.0)
        self.assertEqual(window.rate(), 2.0)

    def test_speed_doubling_adapts_inside_the_window(self) -> None:
        """절반 지점에서 속도가 두 배가 되면 창이 지난 뒤 추정이 새 속도를 따름"""
        window = RateWindow(window_sec=45.0)
        window.add(0.0, 0.0)
        window.add(10.0, 10.0)
        self.assertAlmostEqual(window.rate() or 0.0, 1.0)
        window.add(20.0, 20.0)
        window.add(30.0, 40.0)
        window.add(40.0, 60.0)
        window.add(50.0, 80.0)
        rate = window.rate()
        assert rate is not None
        self.assertAlmostEqual(rate, 1.75)
        window.add(60.0, 100.0)
        rate = window.rate()
        assert rate is not None
        self.assertGreater(rate, 1.5)

    def test_idle_startup_leaves_the_window_and_stops_inflating_the_estimate(self) -> None:
        """시작 30초 동안 진행이 없으면 속도를 모르는 것으로 보고, 그 구간이 창 밖으로 나가면 남은 시간이 부풀지 않음"""
        window = RateWindow(window_sec=45.0)
        window.add(0.0, 0.0)
        window.add(30.0, 0.0)
        self.assertIsNone(remaining_by_rate(600.0, 0.0, window.rate()))
        window.add(40.0, 10.0)
        window.add(60.0, 30.0)
        window.add(80.0, 50.0)
        rate = window.rate()
        assert rate is not None
        self.assertAlmostEqual(rate, 1.0)
        late = remaining_by_rate(600.0, 50.0, rate)
        assert late is not None
        self.assertAlmostEqual(late, 550.0)

    def test_restart_with_a_smaller_position_does_not_lower_the_processed_length(self) -> None:
        window = RateWindow()
        window.add(0.0, 0.0)
        window.add(10.0, 30.0)
        window.add(20.0, 5.0)
        self.assertEqual(window.last_sample(), (20.0, 30.0))
        rate = window.rate()
        assert rate is not None
        self.assertAlmostEqual(rate, 1.5)

    def test_same_timestamp_samples_keep_the_last_rate(self) -> None:
        window = RateWindow()
        window.add(0.0, 0.0)
        window.add(10.0, 10.0)
        window.add(10.0, 10.0)
        self.assertEqual(window.rate(), 1.0)

    def test_capacity_drops_the_oldest_samples(self) -> None:
        window = RateWindow(capacity=2)
        window.add(0.0, 0.0)
        window.add(10.0, 10.0)
        window.add(20.0, 20.0)
        self.assertEqual(window.last_sample(), (20.0, 20.0))
        self.assertAlmostEqual(window.rate() or 0.0, 1.0)


class RemainingByRateTests(unittest.TestCase):
    """남은 시간이 남은 길이를 최근 속도로 나눈 값이고, 표본 뒤로 흐른 시간만큼 줄어드는지 검증"""

    def test_remaining_time_uses_the_rate_and_shrinks_with_time_since_the_sample(self) -> None:
        self.assertEqual(remaining_by_rate(600.0, 100.0, 2.0), 250.0)
        self.assertEqual(remaining_by_rate(600.0, 100.0, 2.0, elapsed_since_sample_sec=10.0), 240.0)
        self.assertEqual(remaining_by_rate(600.0, 700.0, 2.0), 0.0)
        self.assertIsNone(remaining_by_rate(600.0, 100.0, None))
        self.assertIsNone(remaining_by_rate(600.0, 100.0, 0.0))


class EstimateReadyTests(unittest.TestCase):
    """남은 시간 숫자를 보여 줄 시점: 진행 3% 또는 인코딩 20초를 넘어야 하고, 그 전에는 계산 중으로 표기"""

    def test_below_the_thresholds_is_not_ready(self) -> None:
        self.assertFalse(estimate_ready(0.02, 10.0))
        self.assertFalse(estimate_ready(0.0, 19.9))
        self.assertFalse(estimate_ready(None, 5.0))

    def test_fraction_threshold_alone_makes_it_ready(self) -> None:
        self.assertTrue(estimate_ready(0.03, 1.0))
        self.assertTrue(estimate_ready(0.5, 0.0))

    def test_encode_time_threshold_alone_makes_it_ready(self) -> None:
        self.assertTrue(estimate_ready(0.001, 20.0))
        self.assertTrue(estimate_ready(None, 25.0))

    def test_text_is_calculating_until_ready_and_no_value_without_an_estimate(self) -> None:
        self.assertEqual(remaining_text(120.0, ready=False), CALCULATING_TEXT)
        self.assertEqual(CALCULATING_TEXT, "계산 중")
        self.assertEqual(remaining_text(120.0, ready=True), "02:00")
        self.assertEqual(remaining_text(None, ready=True), NO_VALUE_TEXT)


class ConsistentRemainingTests(unittest.TestCase):
    """전체 남은 시간은 진행 중 항목의 가장 긴 남은 시간보다 작아지지 않음"""

    def test_overall_is_lifted_to_the_longest_running_item(self) -> None:
        self.assertEqual(consistent_remaining_sec(12.0, [40.0]), 40.0)
        self.assertEqual(consistent_remaining_sec(12.0, [5.0, 40.0]), 40.0)
        self.assertEqual(consistent_remaining_sec(90.0, [40.0]), 90.0)

    def test_missing_values_leave_the_overall_estimate(self) -> None:
        self.assertEqual(consistent_remaining_sec(30.0, []), 30.0)
        self.assertEqual(consistent_remaining_sec(30.0, [None]), 30.0)
        self.assertIsNone(consistent_remaining_sec(None, [40.0]))


if __name__ == "__main__":
    unittest.main()

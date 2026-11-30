"""재생 실측 통계 요약 검증: 표본 수 보존, 짝 후보 판정, 허용 폭 초과"""

import unittest

from scripts.measure_compare_playback_stats import (
    gate_stats,
    interval_stats,
)


class IntervalStatsTests(unittest.TestCase):
    """도착 간격 요약이 표본 0, 1, 2장 이상을 구분하는지"""

    def test_no_samples_keeps_zero_count(self) -> None:
        stats = interval_stats([])
        self.assertEqual(stats.count, 0)
        self.assertEqual(stats.per_sec, 0.0)
        self.assertIn("표본 0", stats.text())

    def test_single_sample_keeps_one_count_and_no_interval(self) -> None:
        stats = interval_stats([5.0])
        self.assertEqual(stats.count, 1)
        self.assertEqual(stats.per_sec, 0.0)
        self.assertEqual(stats.max_ms, 0.0)
        self.assertIn("표본 1", stats.text())

    def test_two_samples_report_one_interval(self) -> None:
        stats = interval_stats([1.0, 1.5])
        self.assertEqual(stats.count, 2)
        self.assertAlmostEqual(stats.per_sec, 2.0)
        self.assertAlmostEqual(stats.median_ms, 500.0)
        self.assertIn("표본 2", stats.text())

    def test_noticeable_and_stutter_gaps_are_counted(self) -> None:
        stats = interval_stats([0.0, 0.080, 0.36])
        self.assertEqual(stats.over_50ms, 2)
        self.assertEqual(stats.over_200ms, 1)
        self.assertAlmostEqual(stats.max_ms, 280.0)


class GateStatsTests(unittest.TestCase):
    """공개 신호만으로 짝 후보 기회와 버림을 복원하는지"""

    def test_primary_arrival_without_close_secondary_has_no_candidate(self) -> None:
        events = [(0.0, 1, 0), (0.1, 0, 1_000_000)]
        stats = gate_stats(events, [], tolerance_us=16_667, buffer_frames=6)
        self.assertEqual(stats.arrivals, 1)
        self.assertEqual(stats.with_candidate, 0)
        self.assertEqual(stats.dropped(), 0)

    def test_candidate_chances_beyond_emitted_are_dropped(self) -> None:
        events = [(0.0, 1, 0), (0.1, 0, 0), (0.11, 0, 10_000)]
        stats = gate_stats(events, [0.1], tolerance_us=16_667, buffer_frames=6)
        self.assertEqual(stats.arrivals, 2)
        self.assertEqual(stats.with_candidate, 2)
        self.assertEqual(stats.emitted, 1)
        self.assertEqual(stats.dropped(), 1)
        self.assertIn("내보냄 1", stats.text())

    def test_secondary_arrival_without_primary_is_not_a_chance(self) -> None:
        events = [(0.0, 1, 0), (0.1, 1, 1_000_000), (0.2, 0, 0)]
        stats = gate_stats(events, [], tolerance_us=16_667, buffer_frames=1)
        self.assertEqual(stats.arrivals, 1)
        self.assertEqual(stats.with_candidate, 0)

    def test_secondary_buffer_limit_drops_old_candidates(self) -> None:
        events = [(0.0, 0, 0), (0.1, 1, 1_000_000), (0.2, 1, 2_000_000), (0.3, 0, 0)]
        stats = gate_stats(events, [], tolerance_us=16_667, buffer_frames=1)
        self.assertEqual(stats.arrivals, 4)
        self.assertEqual(stats.with_candidate, 2)


if __name__ == "__main__":
    unittest.main()

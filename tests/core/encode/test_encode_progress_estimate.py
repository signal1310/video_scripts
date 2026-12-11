"""길이 가중 진행 비율: 끝난 항목은 길이 전체, 진행 중 항목은 처리한 위치를 세고, 비율이 1을 넘거나 줄지 않는지 검증"""

import itertools
import unittest

from src.core.encode.encode_progress_estimate import (
    CALCULATING_TEXT,
    DEFAULT_TUNE_ESTIMATE_SEC,
    STALE_SAMPLE_SEC,
    RateWindow,
    RemainingEstimator,
    VideoWork,
    estimate_ready,
    remaining_by_rate,
    remaining_text,
    weighted_durations,
    work_fraction,
    work_plan,
    work_plan_by_path,
    work_progress,
)
from src.core.encode.encode_progress_view import NO_VALUE_TEXT


class WeightedDurationsTests(unittest.TestCase):
    """길이를 모르는 항목은 아는 항목 평균 길이로 채우고, 아는 길이가 없으면 0으로 둠"""

    def test_unknown_duration_falls_back_to_the_average_of_known_items(self) -> None:
        self.assertEqual(weighted_durations([600.0, 60.0, 60.0, 0.0]), (600.0, 60.0, 60.0, 240.0))

    def test_no_known_duration_gives_zeros(self) -> None:
        self.assertEqual(weighted_durations([0.0, -5.0]), (0.0, 0.0))
        self.assertEqual(weighted_durations([]), ())


class WorkPlanTests(unittest.TestCase):
    """작업량은 길이 x 출력 화소 x fps이며, 화소를 모르는 항목은 아는 항목의 초당 작업량으로 채움"""

    def test_output_size_comes_before_crop_and_source_size(self) -> None:
        self.assertEqual(VideoWork(60.0, 30.0, output_size=(1280, 720)).pixels(), 1280 * 720)
        self.assertEqual(
            VideoWork(60.0, 30.0, output_size=None, crop_filter="crop=508:900:0:0", source_width=3840).pixels(),
            508 * 900,
        )
        self.assertEqual(VideoWork(60.0, 30.0, source_width=1920, source_height=1080).pixels(), 1920 * 1080)
        self.assertIsNone(VideoWork(60.0, 30.0).pixels())

    def test_work_weight_scales_with_duration_pixels_and_fps(self) -> None:
        plan = work_plan([VideoWork(100.0, 30.0, source_width=3840, source_height=2160)])
        self.assertEqual(plan, ((100.0 * 3840 * 2160 * 30.0, 100.0),))

    def test_4k_at_slow_speed_and_1080p_at_fast_speed_can_carry_equal_work(self) -> None:
        """4K와 1080p는 화소가 4배 차이라, 같은 작업량이면 4K 쪽 길이를 4분의 1로 둠"""
        four_k = VideoWork(25.0, 30.0, source_width=3840, source_height=2160)
        full_hd = VideoWork(100.0, 30.0, source_width=1920, source_height=1080)
        self.assertEqual(work_plan([four_k])[0][0], work_plan([full_hd])[0][0])

    def test_unknown_pixels_fall_back_to_the_average_work_per_second(self) -> None:
        """화소를 모르는 항목은 아는 항목의 초당 작업량 x 자기 길이"""
        known = VideoWork(100.0, 30.0, source_width=1920, source_height=1080)
        unknown = VideoWork(50.0, 30.0)
        known_plan, unknown_plan = work_plan([known, unknown])
        self.assertAlmostEqual(unknown_plan[0], known_plan[0] * 0.5)

    def test_no_known_work_gives_zero_weights(self) -> None:
        self.assertEqual(work_plan([VideoWork(60.0, 30.0)]), ((0.0, 60.0),))
        self.assertEqual(work_plan([]), ())

    def test_plan_by_path_keeps_the_job_order(self) -> None:
        plans = work_plan_by_path(
            {
                "a.mp4": VideoWork(10.0, 30.0, source_width=1920, source_height=1080),
                "b.mp4": VideoWork(20.0, 30.0, source_width=1920, source_height=1080),
            }
        )
        self.assertEqual(list(plans), ["a.mp4", "b.mp4"])
        self.assertAlmostEqual(plans["b.mp4"][0], plans["a.mp4"][0] * 2.0)


class WorkProgressTests(unittest.TestCase):
    """작업량 가중 진행: 끝난 항목은 작업량 전체, 진행 중 항목은 길이 대비 도달 비율만큼"""

    def test_finished_item_carries_its_whole_work(self) -> None:
        plan = [(300.0, 60.0), (100.0, 60.0)]
        self.assertEqual(work_progress(plan, [True, False], [0.0, 0.0]), (300.0, 400.0))

    def test_running_item_counts_its_work_share_not_its_length(self) -> None:
        """1311초 저해상도 영상과 25초 4K 영상의 대기 작업량은 길이가 아니라 작업량 비율을 따름"""
        plan = work_plan(
            [
                VideoWork(25.0, 30.0, source_width=3840, source_height=2160),
                VideoWork(1311.0, 30.0, crop_filter="crop=508:900:0:0"),
            ]
        )
        short_work, long_work = plan[0][0], plan[1][0]
        self.assertLess(long_work, short_work * 3.0)
        processed, total = work_progress(plan, [True, False], [0.0, 0.0])
        self.assertEqual(processed, short_work)
        self.assertEqual(total, short_work + long_work)

    def test_position_is_clipped_and_negative_positions_count_zero(self) -> None:
        self.assertEqual(work_progress([(100.0, 100.0)], [False], [140.0]), (100.0, 100.0))
        self.assertEqual(work_progress([(100.0, 100.0)], [False], [-10.0]), (0.0, 100.0))

    def test_fraction_never_moves_back_and_unknown_total_keeps_the_previous(self) -> None:
        self.assertEqual(work_fraction([(100.0, 100.0)], [False], [0.0], previous_fraction=0.4), 0.4)
        self.assertIsNone(work_fraction([(0.0, 100.0)], [False], [0.0]))
        self.assertEqual(work_fraction([(0.0, 100.0)], [False], [0.0], previous_fraction=0.25), 0.25)
        self.assertEqual(work_fraction([(100.0, 60.0), (100.0, 60.0)], [True, True], [60.0, 60.0]), 1.0)

    def test_mismatched_sequence_lengths_raise(self) -> None:
        with self.assertRaises(ValueError):
            work_progress([(100.0, 60.0), (100.0, 60.0)], [True], [0.0, 0.0])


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


class RemainingEstimatorTests(unittest.TestCase):
    """작업량 가중 남은 시간: 속도 보정, 정밀 결정 시간, 평활, 마지막 추정 유지를 검증"""

    def _estimator(self, workers: int = 1, plans: dict[str, tuple[float, float]] | None = None) -> RemainingEstimator:
        estimator = RemainingEstimator(workers=workers)
        estimator.start({"a": (1000.0, 100.0)} if plans is None else plans, set())
        return estimator

    def test_tuning_estimate_follows_the_configured_budget(self) -> None:
        """정밀 결정 예산이 10초면 아직 끝난 단계가 없어도 예상 소요를 10초로 봄"""
        estimator = RemainingEstimator(workers=1)
        estimator.start({"a": (1000.0, 100.0)}, {"a"}, tune_budget_sec=10.0)
        estimator.mark_started("a", 0.0)
        estimate = estimator.update(0.0, ["a"], [False], [0.0])
        assert estimate is not None
        self.assertAlmostEqual(estimate.tuning_left_sec, 10.0)

    def test_configured_budget_caps_a_long_finished_tune(self) -> None:
        """예산 300초에서 200초 걸린 정밀 결정이 하나 끝났으면 시작 시점의 남은 정밀 결정 시간은 200초"""
        estimator = RemainingEstimator(workers=1)
        estimator.start({"a": (1000.0, 100.0), "c": (1000.0, 100.0)}, {"a", "c"}, tune_budget_sec=300.0)
        estimator.mark_started("a", 0.0)
        estimator.mark_main("a", 200.0)
        estimator.mark_started("c", 200.0)
        estimate = estimator.update(200.0, ["a", "c"], [False, False], [200.0, 0.0])
        assert estimate is not None
        self.assertAlmostEqual(estimate.tuning_left_sec, 200.0)

    def test_discarded_item_counts_only_the_work_it_reached_in_the_rate(self) -> None:
        """폐기된 영상의 남은 작업량이 한꺼번에 끝난 것으로 잡혀 작업 속도를 부풀리지 않음

        - 600초 영상이 60초에서 폐기되면 도달한 작업량만 표본에 넣어 속도가 3초에 한 단위씩으로 유지됨
        - 대기 중인 s3의 작업량은 아직 표본에 들지 않음
        """
        estimator = RemainingEstimator(workers=3)
        plans = {"big": (600.0, 600.0), "s1": (100.0, 100.0), "s2": (100.0, 100.0), "s3": (300.0, 300.0)}
        estimator.start(plans, set())
        paths = ["big", "s1", "s2", "s3"]
        for path in paths[:3]:
            estimator.mark_main(path, 0.0)
        for second in range(0, 61):
            estimator.update(
                float(second), paths, [False, False, False, False], [float(second), float(second), float(second), 0.0]
            )
        estimate = estimator.update(61.0, paths, [True, False, False, False], [60.0, 60.0, 60.0, 0.0])
        assert estimate is not None
        self.assertAlmostEqual(estimate.work_rate or 0.0, 3.0)
        self.assertGreaterEqual(estimate.raw_seconds or 0.0, 100.0)

    def test_stalled_main_encoding_stops_shrinking_the_remaining_work(self) -> None:
        """본 인코딩이 멈추고 한 영상만 정밀 결정을 도는 동안 남은 작업 시간이 0으로 주저앉지 않음

        - 1슬롯에서 a가 60초를 다 돌고 b가 정밀 결정에 들어가면, 표본이 없는 갱신에서 작업 몫은
          STALE_SAMPLE_SEC까지만 줄고 정밀 결정 몫만 줄어듦
        """
        estimator = RemainingEstimator(workers=1)
        estimator.start({"a": (60.0, 60.0), "b": (60.0, 60.0)}, {"b"})
        estimator.mark_main("a", 0.0)
        for second in range(0, 61):
            estimator.update(float(second), ["a", "b"], [False, False], [float(second), 0.0])
        estimator.mark_started("b", 60.0)
        estimator.update(60.0, ["a", "b"], [True, False], [60.0, 0.0])
        start = estimator.update(61.0, ["a", "b"], [True, False], [60.0, 0.0])
        assert start is not None
        end = start
        for second in range(62, 101):
            end = estimator.update(float(second), ["a", "b"], [True, False], [60.0, 0.0])
            assert end is not None
        self.assertGreaterEqual(end.raw_seconds or 0.0, (start.raw_seconds or 0.0) - 42.0)

    def test_running_item_without_new_positions_keeps_the_remaining_work(self) -> None:
        """진행 위치가 60초 동안 오지 않아도 남은 시간은 STALE_SAMPLE_SEC만큼만 줄어듦"""
        estimator = self._estimator()
        estimator.mark_main("a", 0.0)
        for second in range(0, 11):
            estimator.update(float(second), ["a"], [False], [float(second)])
        start = estimator.update(10.0, ["a"], [False], [10.0])
        assert start is not None
        end = start
        for second in range(11, 71):
            end = estimator.update(float(second), ["a"], [False], [10.0])
            assert end is not None
        self.assertGreaterEqual(end.raw_seconds or 0.0, (start.raw_seconds or 0.0) - STALE_SAMPLE_SEC - 1.0)

    def test_equal_work_weights_give_the_same_remaining_per_unit_of_work(self) -> None:
        """4K 0.75 s/s와 1080p 13 s/s가 같은 작업량이면 남은 작업 한 단위의 시간이 같음"""
        four_k = RemainingEstimator()
        four_k.start(work_plan_by_path({"a": VideoWork(25.0, 30.0, source_width=3840, source_height=2160)}), set())
        full_hd = RemainingEstimator()
        full_hd.start(work_plan_by_path({"a": VideoWork(100.0, 30.0, source_width=1920, source_height=1080)}), set())
        four_k.mark_main("a", 0.0)
        full_hd.mark_main("a", 0.0)
        four_k.update(20.0, ["a"], [False], [12.5])
        full_hd.update(20.0, ["a"], [False], [50.0])
        four_k_estimate = four_k.update(30.0, ["a"], [False], [18.75])
        full_hd_estimate = full_hd.update(30.0, ["a"], [False], [75.0])
        assert four_k_estimate is not None and full_hd_estimate is not None
        self.assertAlmostEqual(four_k_estimate.raw_seconds or 0.0, full_hd_estimate.raw_seconds or 0.0)

    def test_rate_is_scaled_to_the_slots_that_will_run(self) -> None:
        """3슬롯 중 2개가 정밀 결정이면 본 인코딩 한 영상의 속도를 3배로 봄"""
        estimator = RemainingEstimator(workers=3)
        estimator.start({"a": (1000.0, 100.0), "b": (1000.0, 100.0), "c": (1000.0, 100.0)}, {"b", "c"})
        estimator.mark_started("b", 0.0)
        estimator.mark_started("c", 0.0)
        estimator.mark_main("a", 0.0)
        estimator.update(10.0, ["a", "b", "c"], [False, False, False], [10.0, 0.0, 0.0])
        estimate = estimator.update(20.0, ["a", "b", "c"], [False, False, False], [20.0, 0.0, 0.0])
        assert estimate is not None
        self.assertAlmostEqual(estimate.busy, 1.0)
        self.assertAlmostEqual(estimate.work_rate or 0.0, 10.0)
        self.assertAlmostEqual(estimate.scaled_rate or 0.0, 30.0)

    def test_running_alone_is_not_floored_by_the_video_own_remaining(self) -> None:
        """도는 영상 하나의 남은 시간보다 전체를 길게 잡는 floor가 없음"""
        estimator = self._estimator()
        estimator.mark_main("a", 0.0)
        estimator.update(10.0, ["a"], [False], [10.0])
        estimate = estimator.update(20.0, ["a"], [False], [20.0])
        assert estimate is not None
        self.assertAlmostEqual(estimate.raw_seconds or 0.0, 80.0)

    def test_cache_hit_does_not_lower_the_expected_tuning_time(self) -> None:
        """3초 안에 끝난 정밀 결정은 예상 소요 평균에서 빠져 기본 45초가 유지됨"""
        estimator = RemainingEstimator(workers=1)
        estimator.start({"a": (1000.0, 100.0), "c": (0.0, 0.0)}, {"a", "c"})
        estimator.mark_started("a", 0.0)
        estimator.mark_main("a", 1.0)
        estimator.mark_started("c", 0.0)
        estimator.update(10.0, ["a", "c"], [False, False], [10.0, 0.0])
        estimate = estimator.update(20.0, ["a", "c"], [False, False], [20.0, 0.0])
        assert estimate is not None
        self.assertAlmostEqual(estimate.tuning_left_sec, DEFAULT_TUNE_ESTIMATE_SEC - 20.0)
        self.assertAlmostEqual(estimate.raw_seconds or 0.0, 80.0 + DEFAULT_TUNE_ESTIMATE_SEC - 20.0)

    def test_slow_tuning_stage_lowers_the_expected_tuning_time(self) -> None:
        estimator = RemainingEstimator(workers=1)
        estimator.start({"a": (1000.0, 100.0), "c": (0.0, 0.0)}, {"a", "c"})
        estimator.mark_started("a", 0.0)
        estimator.mark_main("a", 30.0)
        estimator.mark_started("c", 0.0)
        estimator.update(30.0, ["a", "c"], [False, False], [30.0, 0.0])
        estimate = estimator.update(40.0, ["a", "c"], [False, False], [40.0, 0.0])
        assert estimate is not None
        self.assertAlmostEqual(estimate.tuning_left_sec, 0.0)
        self.assertAlmostEqual(estimate.raw_seconds or 0.0, 60.0)

    def test_constant_estimate_counts_down_one_second_per_second(self) -> None:
        """진행이 1초에 1초씩 늘면 끝난 예상 시각이 고정되어 화면 값이 1초에 1초씩 줄어듦"""
        estimator = self._estimator()
        estimator.mark_main("a", 0.0)
        estimator.update(10.0, ["a"], [False], [10.0])
        estimate = estimator.update(20.0, ["a"], [False], [20.0])
        assert estimate is not None
        seconds = [estimate.seconds or 0.0]
        for second in range(21, 31):
            estimate = estimator.update(float(second), ["a"], [False], [float(second)])
            assert estimate is not None
            seconds.append(estimate.seconds or 0.0)
        for before, after in itertools.pairwise(seconds):
            self.assertAlmostEqual(before - after, 1.0, places=6)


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


class RemainingSmoothingTests(unittest.TestCase):
    """남은 시간 평활: 급락을 첫 1초에 20% 이하로 따라가고 30초 안에 90% 이상 따라감"""

    def test_sudden_drop_is_smoothed(self) -> None:
        estimator = RemainingEstimator(window_sec=1.0)
        estimator.start({"a": (211.0, 211.0)}, set())
        estimator.mark_main("a", 0.0)
        estimator.update(10.0, ["a"], [False], [10.0])
        before = estimator.update(11.0, ["a"], [False], [11.0])
        assert before is not None
        first = estimator.update(12.0, ["a"], [False], [161.0])
        assert first is not None
        self.assertLessEqual(((before.seconds or 0.0) - (first.seconds or 0.0)) / 150.0, 0.2)
        estimate = first
        for second in range(13, 45):
            estimate = estimator.update(float(second), ["a"], [False], [float(second) + 149.0])
            assert estimate is not None
        self.assertGreaterEqual(((before.seconds or 0.0) - (estimate.seconds or 0.0)) / 150.0, 0.9)
        self.assertLessEqual(((estimate.seconds or 0.0) - (estimate.raw_seconds or 0.0)) / 150.0, 0.1)


if __name__ == "__main__":
    unittest.main()

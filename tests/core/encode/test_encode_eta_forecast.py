"""전체 배치 완료 시각 예측의 슬롯 배정, 준비, 동시 실행, 관측, 재현성 검증"""

import time
import unittest

from src.core.encode.encode_eta_forecast import (
    CONCURRENT_SLOT_FACTOR,
    ETA_FRAME_WEIGHT,
    ETA_OUTPUT_PIXEL_WEIGHT,
    ETA_SOURCE_PIXEL_WEIGHT,
    PRIOR_WEIGHT_SEC_ITEM,
    REFERENCE_WORK_PER_SEC,
    EtaTracker,
    ForecastInput,
    ForecastItem,
    ForecastPhase,
    PrepObservation,
    RateObservation,
    _item_rate,
    _machine_rate,
    _rate_table,
    baseline_rate_from_speed_factor,
    eta_work,
    forecast_finish,
    prep_estimates,
    slot_rate_factor,
)

REFERENCE_SIZE = (1920, 1080)


def _item(
    key: str,
    work: float,
    phase: ForecastPhase = ForecastPhase.QUEUED,
    *,
    duration: float = 100.0,
    position: float = 0.0,
    precise: bool = False,
    prep_elapsed: float = 0.0,
) -> ForecastItem:
    return ForecastItem(
        key=key,
        work=work,
        duration_sec=duration,
        precise_tune=precise,
        phase=phase,
        position_sec=position,
        prep_elapsed_sec=prep_elapsed,
    )


def _run(
    items: tuple[ForecastItem, ...],
    *,
    now: float = 0.0,
    slots: int = 1,
    baseline: float = 1.0,
    rates: tuple[RateObservation, ...] = (),
    prep: tuple[PrepObservation, ...] = (),
) -> float:
    forecast = forecast_finish(
        ForecastInput(
            now_sec=now,
            slots=slots,
            baseline_rate=baseline,
            items=items,
            rate_observations=rates,
            prep_observations=prep,
        )
    )
    return forecast.remaining_sec


class ForecastScheduleTests(unittest.TestCase):
    """제출 순서, 첫 빈 슬롯, 준비 중첩, 단독 전환, 알 수 없는 입력을 검증"""

    def test_single_worker_adds_prep_and_work_in_submission_order(self) -> None:
        items = (_item("a", 100.0), _item("b", 50.0))
        self.assertAlmostEqual(_run(items), 5.0 + 100.0 + 5.0 + 50.0)

    def test_one_long_and_two_short_fill_the_first_free_slot(self) -> None:
        items = (_item("long", 100.0), _item("s1", 5.0), _item("s2", 5.0))
        # - 긴 항목은 둘과 함께 5/초로 1초, s1이 끝난 뒤 단독 10/초로 5초를 처리
        # - s2가 s1이 비운 슬롯에서 준비 5초와 본 인코딩 1초를 쓰므로 마지막 1초는 다시 둘이 함께 돎
        self.assertAlmostEqual(_run(items, slots=2, baseline=10.0), 16.0)

    def test_queued_tuning_overlaps_a_running_long_job(self) -> None:
        items = (
            _item("long", 100.0, ForecastPhase.MAIN),
            _item("tuned", 20.0, precise=True),
        )
        rates = (RateObservation("long", 1, 100.0, 10.0),)
        prep = (PrepObservation(True, 40.0),)
        # - long은 10초 뒤 끝나고, tuned는 준비 40초와 본 인코딩 2초로 42초에 끝남
        self.assertAlmostEqual(_run(items, slots=2, baseline=10.0, rates=rates, prep=prep), 42.0)

    def test_tuning_on_the_critical_path_extends_the_finish(self) -> None:
        items = (
            _item("quick", 1.0, ForecastPhase.MAIN),
            _item("tuned", 20.0, precise=True),
        )
        rates = (RateObservation("quick", 1, 1.0, 1.0),)
        prep = (PrepObservation(True, 40.0),)
        self.assertAlmostEqual(_run(items, slots=2, baseline=1.0, rates=rates, prep=prep), 60.0)

    def test_skipped_item_does_not_hold_a_slot(self) -> None:
        items = (_item("a", 10.0), _item("gone", 999.0, ForecastPhase.SKIPPED))
        self.assertAlmostEqual(_run(items), 15.0)

    def test_zero_baseline_rate_uses_a_sane_finite_fallback(self) -> None:
        items = (_item("a", 100.0), _item("b", 100.0))
        # - 기준 속도가 0이면 속도를 알 수 없으므로 기준 배속 1로 계산하고 1e11초를 내지 않음
        self.assertAlmostEqual(_run(items, slots=1, baseline=0.0), 10.0 + 200.0 / REFERENCE_WORK_PER_SEC)




    def test_concurrent_to_solo_transition_uses_solo_observation(self) -> None:
        items = (
            _item("long", 200.0, ForecastPhase.MAIN),
            _item("short", 100.0, ForecastPhase.MAIN),
        )
        rates = (
            RateObservation("long", 2, 100.0, 10.0),
            RateObservation("long", 1, 40.0, 2.0),
            RateObservation("short", 2, 100.0, 10.0),
        )
        # - 처음 10초는 둘이 함께 돌아 long이 100을 처리, 남은 100은 단독 20/초로 5초
        self.assertAlmostEqual(_run(items, slots=2, baseline=20.0, rates=rates), 15.0)

    def test_unobserved_solo_load_scales_from_the_slot_factor(self) -> None:
        items = (
            _item("long", 200.0, ForecastPhase.MAIN),
            _item("short", 100.0, ForecastPhase.MAIN),
        )
        rates = (
            RateObservation("long", 2, 100.0, 10.0),
            RateObservation("short", 2, 100.0, 10.0),
        )
        solo_rate = 10.0 / CONCURRENT_SLOT_FACTOR
        self.assertAlmostEqual(_run(items, slots=2, baseline=20.0, rates=rates), 10.0 + 100.0 / solo_rate)

    def test_unobserved_item_uses_baseline_when_it_runs_alone(self) -> None:
        items = (_item("queued", 100.0),)
        self.assertAlmostEqual(_run(items, slots=2, baseline=10.0), 5.0 + 10.0)

    def test_zero_work_items_finish_after_prep_only(self) -> None:
        self.assertAlmostEqual(_run((_item("empty", 0.0),)), 5.0)

    def test_finish_never_moves_before_now(self) -> None:
        forecast = forecast_finish(
            ForecastInput(now_sec=30.0, slots=1, baseline_rate=1.0, items=(_item("a", 0.0, ForecastPhase.DONE),))
        )
        self.assertAlmostEqual(forecast.remaining_sec, 0.0)
        self.assertAlmostEqual(forecast.finish_sec, 30.0)

    def test_large_queue_keeps_the_last_item_finish_time(self) -> None:
        # - 항목 하나당 준비와 본 인코딩 두 단계라 5,000개를 넘는 대기열이 단계 상한에
        #   걸려 꼬리가 잘리면 마지막 큰 작업량이 완료 시각에 반영되지 않음
        count = 6_000
        huge_work = 1e9
        items = tuple(
            _item(str(index), huge_work if index == count - 1 else 1.0) for index in range(count)
        )
        expected = count * 5.0 + (count - 1) * 1.0 + huge_work
        started = time.perf_counter()
        remaining = _run(items, slots=1, baseline=1.0)
        elapsed = time.perf_counter() - started
        self.assertAlmostEqual(remaining, expected, delta=1e-3)
        self.assertLess(elapsed, 1.0)


class ForecastObservationTests(unittest.TestCase):
    """관측 신뢰도, 준비 중앙값, 갱신 빈도 무관성, 미래 사건 비누출을 검증"""

    def test_reliability_grows_with_observed_seconds(self) -> None:
        items = (_item("a", 100.0, ForecastPhase.MAIN),)
        rates = (RateObservation("a", 1, 30.0, 15.0),)
        forecast = forecast_finish(
            ForecastInput(now_sec=0.0, slots=1, baseline_rate=1.0, items=items, rate_observations=rates)
        )
        self.assertAlmostEqual(dict(forecast.reliability)["a"], 0.5)

    def test_prep_estimates_prefer_observations_and_cap_the_default_by_budget(self) -> None:
        precise, simple = prep_estimates(
            (PrepObservation(True, 30.0), PrepObservation(True, 40.0), PrepObservation(False, 7.0)), 120.0
        )
        self.assertAlmostEqual(precise, 35.0)
        self.assertAlmostEqual(simple, 7.0)
        capped, plain = prep_estimates((), 10.0)
        self.assertAlmostEqual(capped, 10.0)
        self.assertAlmostEqual(plain, 5.0)

    def test_prep_estimates_prefer_the_matching_concurrent_prep_count(self) -> None:
        observations = (
            PrepObservation(False, 4.0, 1),
            PrepObservation(False, 10.0, 3),
            PrepObservation(True, 30.0, 1),
        )
        self.assertAlmostEqual(prep_estimates(observations, 120.0, 1)[1], 4.0)
        self.assertAlmostEqual(prep_estimates(observations, 120.0, 3)[1], 10.0)
        # - 같은 수 관측이 없으면 수와 무관한 전체 관측 중앙값, 그것도 없으면 기본값
        self.assertAlmostEqual(prep_estimates(observations, 120.0, 2)[1], 7.0)
        self.assertAlmostEqual(prep_estimates(observations, 120.0)[1], 7.0)
        self.assertAlmostEqual(prep_estimates((), 120.0, 3)[1], 5.0)

    def test_forecast_uses_the_prep_count_that_starts_together(self) -> None:
        prep = (PrepObservation(False, 4.0, 1), PrepObservation(False, 10.0, 3))
        one = (_item("a", 0.0),)
        two = (_item("a", 0.0), _item("b", 0.0))
        three = (_item("a", 0.0), _item("b", 0.0), _item("c", 0.0))
        self.assertAlmostEqual(_run(one, slots=1, prep=prep), 4.0)
        self.assertAlmostEqual(_run(two, slots=2, prep=prep), 7.0)
        self.assertAlmostEqual(_run(three, slots=3, prep=prep), 10.0)

    def test_tracker_records_the_concurrent_prep_count_of_each_observation(self) -> None:
        items = (_item("a", 0.0), _item("b", 0.0))
        tracker = EtaTracker(items, slots=2, baseline_rate=1.0)
        tracker.record_item_start(0.0, "a")
        tracker.record_item_start(0.0, "b")
        tracker.record_main_start(1.0, "a")
        tracker.record_main_start(10.0, "b")
        observations = tracker.snapshot(10.0).prep_observations
        # - a는 둘이 함께 준비한 1초(수 2), b는 a가 본 인코딩으로 옮긴 뒤 단독 10초(수 1)
        self.assertEqual([(item.sec, item.load) for item in observations], [(1.0, 2), (10.0, 1)])

    def test_splitting_the_same_observations_does_not_change_the_forecast(self) -> None:
        items = (_item("a", 200.0, ForecastPhase.MAIN), _item("b", 50.0))
        split = (
            RateObservation("a", 1, 50.0, 5.0),
            RateObservation("a", 1, 50.0, 5.0),
        )
        combined = (RateObservation("a", 1, 100.0, 10.0),)
        self.assertAlmostEqual(
            _run(items, slots=1, baseline=1.0, rates=split),
            _run(items, slots=1, baseline=1.0, rates=combined),
        )

    def test_future_events_after_a_cutoff_leave_the_prediction_identical(self) -> None:
        items = (_item("a", 100.0, duration=100.0), _item("b", 100.0, duration=100.0))
        tracker = EtaTracker(items, slots=1, baseline_rate=1.0)
        limited = EtaTracker(items, slots=1, baseline_rate=1.0)
        for target, at, position in (("a", 0.0, None), ("a", 5.0, None), ("a", 10.0, 10.0), ("a", 15.0, 20.0)):
            if position is None:
                if at == 0.0:
                    tracker.record_item_start(at, target)
                    limited.record_item_start(at, target)
                else:
                    tracker.record_main_start(at, target)
                    limited.record_main_start(at, target)
            else:
                tracker.record_progress(at, target, position)
                limited.record_progress(at, target, position)
        cutoff = tracker.forecast(15.0)
        # - 자른 뒤의 사건을 넣어도 같은 시각에 다시 계산한 값이 자르기 전 예측과 같아야 함
        tracker.record_progress(20.0, "a", 60.0)
        tracker.record_item_end(20.0, "a", done=True)
        self.assertEqual(cutoff, limited.forecast(15.0))

    def test_tracker_ignores_unknown_keys_and_duplicate_main_start(self) -> None:
        tracker = EtaTracker((_item("a", 10.0),), slots=1, baseline_rate=1.0)
        tracker.record_progress(1.0, "missing", 5.0)
        tracker.record_item_start(0.0, "a")
        tracker.record_main_start(1.0, "a")
        tracker.record_main_start(2.0, "a")
        self.assertEqual(len(tracker.snapshot(2.0).prep_observations), 1)


class MachineRateTests(unittest.TestCase):
    """기기 공통 속도, 관측 시간 가중 블렌드, 동시 수 환산, 관측 없음의 기준 속도 검증"""

    def test_unobserved_item_uses_the_machine_rate_for_its_load(self) -> None:
        rates, seconds = _rate_table((RateObservation("a", 1, 100.0, 10.0),), 2)
        machine = _machine_rate(rates, seconds, 4.0)
        self.assertAlmostEqual(
            _item_rate("other", 2, rates, seconds, machine, 2), machine * CONCURRENT_SLOT_FACTOR
        )

    def test_machine_rate_does_not_depend_on_which_file_was_observed(self) -> None:
        first, first_sec = _rate_table((RateObservation("a", 1, 100.0, 10.0),), 2)
        second, second_sec = _rate_table((RateObservation("b", 1, 100.0, 10.0),), 2)
        self.assertAlmostEqual(
            _machine_rate(first, first_sec, 4.0), _machine_rate(second, second_sec, 4.0)
        )

    def test_own_observation_blends_in_continuously_by_observed_seconds(self) -> None:
        baseline = 4.0
        prior_rates, prior_seconds = _rate_table((), 1)
        prior = _machine_rate(prior_rates, prior_seconds, baseline)
        # - 관측이 없으면 자기 관측 0초의 값인 기기 공통 속도(기준 속도)
        self.assertAlmostEqual(_item_rate("a", 1, prior_rates, prior_seconds, prior, 1), prior)
        # - 관측 초가 기준과 같은 지점(관측 초 = PRIOR_WEIGHT_SEC_ITEM)에서는 정확히 중간
        own_rate = 10.0
        half_rates, half_seconds = _rate_table(
            (RateObservation("a", 1, own_rate * PRIOR_WEIGHT_SEC_ITEM, PRIOR_WEIGHT_SEC_ITEM),), 1
        )
        half_prior = _machine_rate(half_rates, half_seconds, baseline)
        half = _item_rate("a", 1, half_rates, half_seconds, half_prior, 1)
        self.assertAlmostEqual(half, (half_prior + own_rate) / 2.0)
        self.assertGreater(half, min(half_prior, own_rate))
        self.assertLess(half, max(half_prior, own_rate))
        # - 관측 초가 많아질수록 자기 관측에 가까워짐
        long_rates, long_seconds = _rate_table((RateObservation("a", 1, own_rate * 1000.0, 1000.0),), 1)
        long_prior = _machine_rate(long_rates, long_seconds, baseline)
        near = _item_rate("a", 1, long_rates, long_seconds, long_prior, 1)
        self.assertAlmostEqual(near, own_rate, places=2)
        self.assertLess(abs(near - own_rate), abs(prior - own_rate))

    def test_observation_at_load_two_scales_to_a_solo_slot(self) -> None:
        rates, seconds = _rate_table((RateObservation("a", 2, 50.0, 10.0),), 2)
        machine = _machine_rate(rates, seconds, 4.0)
        own_solo = (50.0 / 10.0) / CONCURRENT_SLOT_FACTOR
        expected = (machine * PRIOR_WEIGHT_SEC_ITEM + own_solo * 10.0) / (PRIOR_WEIGHT_SEC_ITEM + 10.0)
        self.assertAlmostEqual(own_solo, 10.0)
        self.assertAlmostEqual(_item_rate("a", 1, rates, seconds, machine, 2), expected)

    def test_no_observations_fall_back_to_the_baseline_for_every_load(self) -> None:
        rates, seconds = _rate_table((), 3)
        machine = _machine_rate(rates, seconds, 7.0)
        self.assertAlmostEqual(machine, 7.0)
        self.assertAlmostEqual(_item_rate("x", 1, rates, seconds, machine, 3), 7.0)
        self.assertAlmostEqual(
            _item_rate("x", 3, rates, seconds, machine, 3), 7.0 * CONCURRENT_SLOT_FACTOR
        )


class EtaWorkTests(unittest.TestCase):
    """영상별 작업량의 기준 정규화, 화소 증가, 디코딩 비용, 출력 크기 순서, 알 수 없는 입력 검증"""

    def test_reference_size_at_1080p30_matches_reference_work(self) -> None:
        work = eta_work(600.0, 30.0, REFERENCE_SIZE, REFERENCE_SIZE)
        self.assertIsNotNone(work)
        self.assertAlmostEqual(work or 0.0, REFERENCE_WORK_PER_SEC * 600.0)

    def test_work_grows_with_source_pixels_at_equal_output(self) -> None:
        hd = eta_work(60.0, 30.0, REFERENCE_SIZE, (1280, 720)) or 0.0
        uhd = eta_work(60.0, 30.0, (3840, 2160), (1280, 720)) or 0.0
        self.assertGreater(uhd, hd)

    def test_work_grows_with_output_pixels_at_equal_source(self) -> None:
        small = eta_work(60.0, 30.0, REFERENCE_SIZE, (1280, 720)) or 0.0
        large = eta_work(60.0, 30.0, REFERENCE_SIZE, REFERENCE_SIZE) or 0.0
        self.assertGreater(large, small)

    def test_4k_source_downscaled_to_720p_costs_more_than_720p_source(self) -> None:
        downscaled = eta_work(60.0, 30.0, (3840, 2160), (1280, 720)) or 0.0
        direct = eta_work(60.0, 30.0, (1280, 720), (1280, 720)) or 0.0
        self.assertGreater(downscaled, direct)

    def test_output_size_wins_over_crop_and_crop_wins_over_source(self) -> None:
        cropped = eta_work(60.0, 30.0, REFERENCE_SIZE, None, (640, 360))
        both = eta_work(60.0, 30.0, REFERENCE_SIZE, (1280, 720), (640, 360))
        output_only = eta_work(60.0, 30.0, REFERENCE_SIZE, (1280, 720), None)
        self.assertNotEqual(cropped, eta_work(60.0, 30.0, REFERENCE_SIZE, None, None))
        self.assertEqual(both, output_only)

    def test_unknown_duration_fps_or_source_returns_none(self) -> None:
        self.assertIsNone(eta_work(0.0, 30.0, REFERENCE_SIZE, REFERENCE_SIZE))
        self.assertIsNone(eta_work(60.0, 0.0, REFERENCE_SIZE, REFERENCE_SIZE))
        self.assertIsNone(eta_work(60.0, 30.0, None, REFERENCE_SIZE))
        self.assertIsNone(eta_work(60.0, 30.0, (0, 0), REFERENCE_SIZE))

    def test_non_finite_duration_or_fps_returns_none(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            self.assertIsNone(eta_work(bad, 30.0, REFERENCE_SIZE, REFERENCE_SIZE))
            self.assertIsNone(eta_work(60.0, bad, REFERENCE_SIZE, REFERENCE_SIZE))

    def test_frame_cost_weights_are_not_negative(self) -> None:
        self.assertGreaterEqual(ETA_SOURCE_PIXEL_WEIGHT, 0.0)
        self.assertGreaterEqual(ETA_OUTPUT_PIXEL_WEIGHT, 0.0)
        self.assertGreaterEqual(ETA_FRAME_WEIGHT, 0.0)

    def test_explicit_weights_override_constants_and_none_keeps_them(self) -> None:
        default = eta_work(60.0, 30.0, (3840, 2160), (1280, 720))
        explicit_default = eta_work(
            60.0,
            30.0,
            (3840, 2160),
            (1280, 720),
            weights=(ETA_SOURCE_PIXEL_WEIGHT, ETA_OUTPUT_PIXEL_WEIGHT, ETA_FRAME_WEIGHT),
        )
        self.assertIsNotNone(default)
        self.assertEqual(default, explicit_default)
        # - 다른 계수 표는 기본 상수와 다른 작업량을 냄(대체가 실제로 반영됨)
        cpu_like = eta_work(60.0, 30.0, (3840, 2160), (1280, 720), weights=(0.0, 1.0, 0.0))
        decode_heavy = eta_work(60.0, 30.0, (3840, 2160), (1280, 720), weights=(0.8, 0.3, 10.23))
        self.assertNotEqual(cpu_like, default)
        self.assertNotEqual(decode_heavy, default)
        self.assertNotEqual(cpu_like, decode_heavy)



class LoadAttributionTests(unittest.TestCase):
    """동시 실행 수가 바뀐 구간의 지배 상태 귀속과 75% 미달 구간 제거 검증"""

    def _tracker(self) -> EtaTracker:
        items = (
            ForecastItem("a", 100.0, 100.0),
            ForecastItem("b", 100.0, 100.0),
        )
        tracker = EtaTracker(items, 2, REFERENCE_WORK_PER_SEC)
        tracker.record_item_start(0.0, "a")
        tracker.record_main_start(0.0, "a")
        tracker.record_progress(0.0, "a", 0.0)
        return tracker

    def test_interval_spanning_a_load_change_goes_to_the_dominant_regime(self) -> None:
        tracker = self._tracker()
        tracker.record_item_start(1.0, "b")
        tracker.record_main_start(1.0, "b")
        tracker.record_progress(10.0, "a", 50.0)
        observations = tracker.snapshot(10.0).rate_observations
        self.assertEqual([(item.key, item.load) for item in observations], [("a", 2)])
        self.assertAlmostEqual(observations[0].sec, 10.0)
        self.assertAlmostEqual(observations[0].work, 50.0)

    def test_interval_is_dropped_when_no_regime_reaches_the_share(self) -> None:
        tracker = self._tracker()
        tracker.record_item_start(5.0, "b")
        tracker.record_main_start(5.0, "b")
        tracker.record_progress(10.0, "a", 50.0)
        self.assertEqual(tracker.snapshot(10.0).rate_observations, ())

    def test_skipping_a_main_item_recomputes_the_concurrent_load(self) -> None:
        tracker = self._tracker()
        tracker.record_item_start(1.0, "b")
        tracker.record_main_start(1.0, "b")
        tracker.record_item_end(10.0, "b", done=False)
        tracker.record_progress(20.0, "a", 40.0)
        observations = tracker.snapshot(20.0).rate_observations
        self.assertEqual([(item.key, item.load) for item in observations], [("a", 1)])

    def test_load_change_at_the_anchor_start_switches_the_regime(self) -> None:
        items = (ForecastItem("a", 100.0, 100.0), ForecastItem("b", 100.0, 100.0))
        tracker = EtaTracker(items, 2, REFERENCE_WORK_PER_SEC)
        tracker.record_item_start(0.0, "a")
        tracker.record_main_start(0.0, "a")
        tracker.record_progress(100.0, "a", 0.0)
        # - 앵커와 같은 시각(100)에 b가 시작하면 그 시각부터 동시 실행 수는 2임
        tracker.record_item_start(100.0, "b")
        tracker.record_main_start(100.0, "b")
        tracker.record_progress(110.0, "a", 10.0)
        observations = tracker.snapshot(110.0).rate_observations
        self.assertEqual([(item.key, item.load) for item in observations], [("a", 2)])


class TrackerSeedTests(unittest.TestCase):
    """생성자에서 받은 PREP 경과와 MAIN 진행 위치를 사건 없이도 반영하는지 검증"""

    def test_prep_elapsed_is_seeded_from_the_item_when_no_start_event_arrived(self) -> None:
        tracker = EtaTracker((_item("a", 100.0, ForecastPhase.PREP, prep_elapsed=4.0),), 1, 1.0)
        self.assertAlmostEqual(tracker.snapshot(0.0).items[0].prep_elapsed_sec, 4.0)
        # - 준비 기본 5초 중 4초가 지났으므로 남은 준비 1초 + 본 인코딩 100초
        self.assertAlmostEqual(tracker.forecast(0.0).remaining_sec, 101.0)

    def test_seeded_main_item_accepts_progress_events(self) -> None:
        tracker = EtaTracker((_item("a", 100.0, ForecastPhase.MAIN, position=50.0),), 1, 1.0)
        tracker.record_progress(10.0, "a", 70.0)
        self.assertAlmostEqual(tracker.snapshot(10.0).items[0].position_sec, 70.0)
        # - 남은 작업 30을 기준 속도 1로 처리
        self.assertAlmostEqual(tracker.forecast(10.0).remaining_sec, 30.0)

    def test_seeded_main_items_count_toward_the_concurrent_load(self) -> None:
        items = (
            _item("a", 100.0, ForecastPhase.MAIN),
            _item("b", 100.0, ForecastPhase.MAIN),
        )
        tracker = EtaTracker(items, 2, 1.0)
        tracker.record_progress(10.0, "a", 10.0)
        tracker.record_progress(20.0, "a", 20.0)
        observations = tracker.snapshot(20.0).rate_observations
        self.assertEqual([(item.key, item.load) for item in observations], [("a", 2)])


class ForecastUnitTests(unittest.TestCase):
    """단위 변환과 슬롯 계수 상수 검증"""

    def test_baseline_rate_scales_reference_work(self) -> None:
        self.assertAlmostEqual(baseline_rate_from_speed_factor(2.0), 2.0 * REFERENCE_WORK_PER_SEC)
        self.assertEqual(baseline_rate_from_speed_factor(-1.0), 0.0)

    def test_slot_factor_is_one_alone_and_sublinear_together(self) -> None:
        self.assertEqual(slot_rate_factor(1), 1.0)
        self.assertEqual(slot_rate_factor(2), CONCURRENT_SLOT_FACTOR)
        self.assertEqual(slot_rate_factor(3), CONCURRENT_SLOT_FACTOR)
        self.assertLess(CONCURRENT_SLOT_FACTOR * 3, 3.0)


if __name__ == "__main__":
    unittest.main()


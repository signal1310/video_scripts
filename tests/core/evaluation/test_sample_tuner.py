"""품질값 정밀 결정 이진 탐색과 축소 비교 순수 규칙 검증(결정 18)

- 단조 감소 합성 측정 곡선으로 수렴, 실패 전량, 통과 전량, 정수 눈금, 점수 없음 경로를 확인
"""

import unittest
from collections.abc import Callable

from src.core.evaluation.sample_tuner import (
    CAUSE_MEASURE_ERROR,
    CAUSE_NO_SEGMENTS,
    CAUSE_TIME_BUDGET,
    COMPARE_CANDIDATE_SMALLER,
    REASON_CONVERGED,
    REASON_FALLBACK_BASELINE,
    REASON_UNMEASURABLE,
    TUNE_MAX_PROBES,
    TUNE_PROGRESS_TOTAL,
    DownscaleComparison,
    QualityProbe,
    TuneResult,
    TuneTarget,
    compare_downscale,
    format_comparison_reason,
    format_result_reason,
    gate_quality,
    probe_passes,
    quality_granularity,
    relative_bitrate_saving_percent,
    search_quality,
    tune_bounds,
)
from src.core.quality_target import snap_quality, to_encoder_quality


def _curve(vmaf_at_baseline: float, slope: float, *, baseline: float = 22.0):
    """품질값이 오르면 VMAF가 단조 감소하는 합성 측정 함수"""

    def _measure(quality: float) -> QualityProbe:
        vmaf = vmaf_at_baseline - slope * (quality - baseline)
        return QualityProbe(quality=quality, vmaf=vmaf, ssim=0.999, bitrate_kbps=4000.0)

    return _measure


def _pass_up_to(passing_quality: float) -> Callable[[float], QualityProbe]:
    """그 품질값까지는 통과하고 그 위는 실패하는 합성 측정 함수"""

    def _measure(quality: float) -> QualityProbe:
        vmaf = 99.0 if quality <= passing_quality else 90.0
        return QualityProbe(quality=quality, vmaf=vmaf, ssim=0.999, bitrate_kbps=4000.0)

    return _measure


def _bisection_without_gate(
    measure: Callable[[float], QualityProbe],
    low: float,
    high: float,
    *,
    max_probes: int = TUNE_MAX_PROBES,
) -> TuneResult:
    """게이트 도입 전의 이진 탐색. 같은 곡선에서 고른 값이 그대로인지 대조하려고 테스트에 남김"""
    target = TuneTarget()
    low_bound, high_bound = (low, high) if high >= low else (high, low)
    granularity = quality_granularity(False)
    probes: list[QualityProbe] = []
    seen: set[float] = set()

    def _snap(value: float) -> float:
        return snap_quality(value, q_min=low_bound, q_max=high_bound, integer_scale=False)

    lo = low_bound
    hi = high_bound
    ceiling_untested = True
    jump_to_ceiling = False
    best_pass: float | None = None
    candidate = _snap((lo + hi) / 2.0)
    while candidate not in seen and len(probes) < max_probes:
        seen.add(candidate)
        probe = measure(candidate)
        probes.append(probe)
        if probe_passes(probe, target):
            best_pass = candidate
            lo = candidate
            jump_to_ceiling = ceiling_untested
        else:
            hi = candidate
            ceiling_untested = False
            jump_to_ceiling = False
        if hi - lo < granularity:
            break
        candidate = _snap(hi) if jump_to_ceiling else _snap((lo + hi) / 2.0)
    if best_pass is None:
        return TuneResult(low_bound, tuple(probes), False, REASON_FALLBACK_BASELINE)
    return TuneResult(best_pass, tuple(probes), True, REASON_CONVERGED)


class TestSearchQuality(unittest.TestCase):
    """이진 탐색의 수렴, 상한, 실패 전량, 점수 없음 처리"""

    def test_converges_within_four_probes(self) -> None:
        calls: list[float] = []

        def _measure(quality: float) -> QualityProbe:
            calls.append(quality)
            vmaf = 99.5 - 2.0 * (quality - 22.0)
            return QualityProbe(quality=quality, vmaf=vmaf, ssim=0.999, bitrate_kbps=4000.0)

        low, high = tune_bounds(22.0, delta_max=6.0)
        result = search_quality(_measure, low, high)
        self.assertTrue(result.converged)
        self.assertEqual(result.reason, REASON_CONVERGED)
        self.assertLessEqual(len(calls), TUNE_PROGRESS_TOTAL)
        self.assertLessEqual(abs(result.best_quality - 22.75), 0.4)
        self.assertTrue(probe_passes(result.best_probe, TuneTarget()))

    def test_failed_probe_is_never_returned(self) -> None:
        result = search_quality(_curve(99.0, 2.0), 22.0, 28.0)
        self.assertTrue(result.converged)
        for probe in result.probes:
            if probe.quality == result.best_quality:
                self.assertTrue(probe_passes(probe, TuneTarget()))
        self.assertLess(result.best_quality, 22.5)

    def test_fails_all_returns_baseline_without_convergence(self) -> None:
        result = search_quality(_curve(50.0, 1.0), 22.0, 28.0)
        self.assertFalse(result.converged)
        self.assertEqual(result.reason, REASON_FALLBACK_BASELINE)
        self.assertEqual(result.best_quality, 22.0)

    def test_passes_all_returns_high_bound(self) -> None:
        result = search_quality(_curve(100.0, 0.1), 22.0, 28.0)
        self.assertTrue(result.converged)
        self.assertEqual(result.best_quality, 28.0)
        # - 게이트 프로브와 상한까지 두 번을 더 잼
        self.assertEqual(len(result.probes), 3)

    def test_integer_scale_stops_at_whole_value(self) -> None:
        result = search_quality(_curve(99.9, 0.6), 20.0, 26.0, integer_scale=True)
        self.assertTrue(result.converged)
        self.assertEqual(result.best_quality, float(int(result.best_quality)))
        self.assertTrue(all(probe.quality == int(probe.quality) for probe in result.probes))
        self.assertEqual(quality_granularity(True), 1.0)
        self.assertEqual(quality_granularity(False), 0.1)

    def test_mapped_integer_scale_probes_use_encoder_ticks(self) -> None:
        """libsvtav1 정밀 시험은 기준 척도 정수가 아니라 인코더 척도 1눈금 간격으로 잼"""
        result = search_quality(
            _curve(99.9, 0.6), 20.0, 26.0, integer_scale=True, encoder="libsvtav1"
        )
        self.assertTrue(result.converged)
        for probe in result.probes:
            mapped = to_encoder_quality(probe.quality, encoder="libsvtav1", integer_scale=True)
            self.assertEqual(mapped, float(int(mapped)))
            self.assertAlmostEqual(
                to_encoder_quality(probe.quality, encoder="libsvtav1"), mapped, places=9
            )
        self.assertAlmostEqual(quality_granularity(True, "libsvtav1"), 1.0 / 2.380)
        self.assertEqual(quality_granularity(True), 1.0)

    def test_granularity_limit_stops_early(self) -> None:
        result = search_quality(_curve(99.0, 2.0), 22.0, 22.6)
        self.assertTrue(result.converged)
        self.assertLessEqual(len(result.probes), TUNE_PROGRESS_TOTAL)
        self.assertGreaterEqual(result.best_quality, 22.5)

    def test_none_scores_are_unmeasurable(self) -> None:
        result = search_quality(lambda quality: None, 22.0, 28.0)
        self.assertFalse(result.converged)
        self.assertEqual(result.reason, REASON_UNMEASURABLE)
        self.assertEqual(result.cause, CAUSE_MEASURE_ERROR)
        self.assertEqual(result.best_quality, 22.0)
        self.assertFalse(any(probe.measurable for probe in result.probes))

    def test_measure_probe_cause_is_carried_through(self) -> None:
        """측정 함수가 돌려준 원인 코드를 프로브에 보존하는지 확인"""
        result = search_quality(lambda quality: QualityProbe(quality=quality, cause=CAUSE_NO_SEGMENTS), 22.0, 28.0)
        self.assertEqual(result.reason, REASON_UNMEASURABLE)
        self.assertEqual(result.cause, CAUSE_NO_SEGMENTS)

    def test_budget_without_any_probe_reports_the_time_cause(self) -> None:
        """첫 프로브도 시작할 수 없을 만큼 예산이 없으면 시간 예산 원인 코드를 남기는지 확인"""
        result = search_quality(_curve(99.0, 2.0), 22.0, 28.0, max_elapsed_sec=0.0)
        self.assertEqual(result.reason, REASON_UNMEASURABLE)
        self.assertEqual(result.cause, CAUSE_TIME_BUDGET)
        self.assertEqual(result.probes, ())

    def test_missing_vmaf_uses_ssim_only(self) -> None:
        def _measure(quality: float) -> QualityProbe:
            ssim = 0.999 - 0.001 * (quality - 22.0)
            return QualityProbe(quality=quality, ssim=ssim, bitrate_kbps=1000.0)

        result = search_quality(_measure, 22.0, 28.0)
        self.assertTrue(result.converged)
        self.assertEqual(result.best_quality, 25.0)

    def test_measure_exception_is_treated_as_failure(self) -> None:
        def _measure(_quality: float) -> QualityProbe:
            raise RuntimeError("샘플 인코딩 실패")

        result = search_quality(_measure, 22.0, 28.0)
        self.assertFalse(result.converged)
        self.assertEqual(result.reason, REASON_UNMEASURABLE)
        self.assertEqual(result.cause, CAUSE_MEASURE_ERROR)

    def test_max_probes_caps_measurement_count(self) -> None:
        calls: list[float] = []

        def _measure(quality: float) -> QualityProbe:
            calls.append(quality)
            return QualityProbe(quality=quality, vmaf=99.0)

        search_quality(_measure, 22.0, 28.0, max_probes=2)
        # - 게이트 프로브는 상한에 넣지 않으므로 상한 + 1회까지 잼
        self.assertEqual(len(calls), 2 + 1)

    def test_time_budget_stops_before_the_next_probe(self) -> None:
        """첫 프로브를 재는 동안 예산을 넘기면 두 번째 프로브를 시작하지 않는지 확인"""
        elapsed = {"now": 0.0}
        calls: list[float] = []

        def _clock() -> float:
            return elapsed["now"]

        def _measure(quality: float) -> QualityProbe:
            calls.append(quality)
            elapsed["now"] += 130.0
            return QualityProbe(quality=quality, vmaf=99.0 - 3.0 * (quality - 22.0))

        result = search_quality(_measure, 22.0, 28.0, max_elapsed_sec=120.0, clock=_clock)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(result.probes), 1)

    def test_probe_shorter_than_remaining_budget_still_starts(self) -> None:
        """남은 예산이 직전 프로브 소요 시간 이상이면 다음 프로브를 시작하는지 확인"""
        elapsed = {"now": 0.0}

        def _clock() -> float:
            return elapsed["now"]

        def _measure(quality: float) -> QualityProbe:
            elapsed["now"] += 50.0
            return QualityProbe(quality=quality, vmaf=99.0, ssim=0.999, bitrate_kbps=1000.0)

        result = search_quality(_measure, 22.0, 28.0, max_elapsed_sec=120.0, clock=_clock)
        self.assertEqual([probe.quality for probe in result.probes], [22.4, 25.0])
        self.assertTrue(result.converged)
        self.assertEqual(result.best_quality, 25.0)

    def test_probe_that_could_not_finish_is_not_started(self) -> None:
        """남은 예산이 직전 프로브 소요 시간보다 짧으면 그 프로브를 시작하지 않는지 확인"""
        elapsed = {"now": 0.0}

        def _clock() -> float:
            return elapsed["now"]

        def _measure(quality: float) -> QualityProbe:
            elapsed["now"] += 70.0
            return QualityProbe(quality=quality, vmaf=99.0, ssim=0.999, bitrate_kbps=1000.0)

        result = search_quality(_measure, 22.0, 28.0, max_elapsed_sec=120.0, clock=_clock)
        # - 게이트 70초 뒤 남은 50초가 직전 프로브보다 짧아 두 번째 프로브를 시작하지 않음
        self.assertEqual([probe.quality for probe in result.probes], [22.4])
        self.assertTrue(result.converged)
        self.assertEqual(result.best_quality, 22.4)

    def test_time_budget_keeps_earlier_passing_probe(self) -> None:
        """예산을 넘겨 멈출 때 게이트가 통과했으면 그 값을 유지하는지 확인"""
        elapsed = {"now": 0.0}
        calls: list[float] = []

        def _clock() -> float:
            return elapsed["now"]

        def _measure(quality: float) -> QualityProbe:
            calls.append(quality)
            elapsed["now"] += 200.0
            return QualityProbe(quality=quality, vmaf=99.0, ssim=0.999, bitrate_kbps=1000.0)

        low, high = tune_bounds(22.0, delta_max=6.0)
        result = search_quality(_measure, low, high, max_elapsed_sec=120.0, clock=_clock)
        self.assertEqual(calls, [22.4])
        self.assertTrue(result.converged)
        self.assertEqual(result.best_quality, 22.4)

    def test_time_budget_falls_back_cleanly_when_not_measured(self) -> None:
        """예산을 넘겨 아무 값도 재지 못하면 기준 품질값으로 되돌리는지 확인"""
        elapsed = {"now": 0.0}

        def _clock() -> float:
            return elapsed["now"]

        def _measure(quality: float) -> QualityProbe:
            elapsed["now"] += 200.0
            raise RuntimeError("샘플 인코딩 실패")

        result = search_quality(_measure, 22.0, 28.0, max_elapsed_sec=120.0, clock=_clock)
        self.assertFalse(result.converged)
        self.assertEqual(result.reason, REASON_UNMEASURABLE)
        self.assertEqual(result.best_quality, 22.0)

    def test_bounds_follow_protect_limit(self) -> None:
        self.assertEqual(tune_bounds(21.5, delta_max=4.0), (21.5, 25.5))

    def test_bounds_respect_absolute_cap(self) -> None:
        """한도를 그대로 더하면 절대 상한을 넘는 기준값에서도 40에서 멈춤을 검증"""
        self.assertEqual(tune_bounds(36.0, delta_max=6.0), (36.0, 40.0))
        self.assertEqual(tune_bounds(36.0, delta_max=15.0), (36.0, 40.0))
        self.assertEqual(tune_bounds(30.0, delta_max=6.0), (30.0, 36.0))


class TestGateProbe(unittest.TestCase):
    """게이트 프로브가 실패 전량을 1회로 줄이면서 통과한 값은 잃지 않는지 확인"""

    def test_gate_is_the_lowest_all_fail_candidate(self) -> None:
        """모든 프로브가 실패할 때 상한 안의 탐색이 닿는 가장 낮은 후보인지 확인"""
        self.assertEqual(gate_quality(22.0, 28.0), 22.4)
        self.assertEqual(gate_quality(28.0, 22.0), 22.4)
        self.assertEqual(gate_quality(22.0, 28.0, integer_scale=True), 23.0)

    def test_all_fail_measures_only_the_gate(self) -> None:
        calls: list[float] = []

        def _measure(quality: float) -> QualityProbe:
            calls.append(quality)
            return QualityProbe(quality=quality, vmaf=60.0, ssim=0.98, bitrate_kbps=900.0)

        result = search_quality(_measure, 22.0, 28.0)
        self.assertEqual(calls, [22.4])
        self.assertEqual(len(result.probes), 1)
        self.assertFalse(result.converged)
        self.assertEqual(result.reason, REASON_FALLBACK_BASELINE)
        self.assertEqual(result.best_quality, 22.0)

    def test_unmeasurable_gate_reports_unmeasurable(self) -> None:
        result = search_quality(lambda _quality: None, 22.0, 28.0)
        self.assertEqual(len(result.probes), 1)
        self.assertFalse(result.converged)
        self.assertEqual(result.reason, REASON_UNMEASURABLE)
        self.assertEqual(result.best_quality, 22.0)

    def test_gate_value_is_reused_instead_of_remeasured(self) -> None:
        """게이트가 통과하고 탐색이 같은 후보에 닿으면 그 결과를 그대로 쓰는지 확인"""
        calls: list[float] = []

        def _measure(quality: float) -> QualityProbe:
            calls.append(quality)
            vmaf = 98.4 if quality <= 22.4 else 90.0
            return QualityProbe(quality=quality, vmaf=vmaf, ssim=0.999, bitrate_kbps=4000.0)

        result = search_quality(_measure, 22.0, 28.0)
        self.assertEqual(calls.count(22.4), 1)
        self.assertTrue(result.converged)
        self.assertEqual(result.best_quality, 22.4)

    def test_chosen_value_matches_bisection_without_gate(self) -> None:
        """게이트를 붙여도 통과 구간마다 고른 값이 게이트 이전 탐색과 같은지 확인"""
        step = 0.1
        passing = [22.0 + step * index for index in range(round(6.0 / step) + 1)]
        for quality in passing:
            with self.subTest(passing_quality=quality):
                today = _bisection_without_gate(_pass_up_to(quality), 22.0, 28.0)
                result = search_quality(_pass_up_to(quality), 22.0, 28.0)
                self.assertEqual(result.best_quality, today.best_quality)
                self.assertEqual(result.converged, today.converged)


    """축소 후보와 원본 규격의 승자 판정 표"""

    def _probe(self, vmaf: float | None, ssim: float | None, kbps: float) -> QualityProbe:
        return QualityProbe(quality=22.0, vmaf=vmaf, ssim=ssim, bitrate_kbps=kbps)

    def test_table(self) -> None:
        cases = (
            # (후보 통과, 후보 kbps, 원본 통과, 원본 kbps, 축소 여부, 사유)
            (True, 900.0, True, 1200.0, True, "candidate_smaller"),
            (True, 900.0, True, 900.0, False, "original_not_larger"),
            (True, 1500.0, True, 1200.0, False, "original_not_larger"),
            (True, 900.0, False, 1200.0, True, "candidate_only_pass"),
            (False, 150.0, True, 1200.0, False, "candidate_failed"),
            (False, 150.0, False, 1200.0, False, "candidate_failed"),
        )
        for candidate_ok, candidate_kbps, original_ok, original_kbps, expected, reason in cases:
            with self.subTest(candidate_ok=candidate_ok, original_ok=original_ok):
                candidate = self._probe(99.0 if candidate_ok else 90.0, 0.999, candidate_kbps)
                original = self._probe(99.0 if original_ok else 90.0, 0.999, original_kbps)
                comparison = compare_downscale(candidate, original)
                self.assertEqual(comparison.use_downscale, expected)
                self.assertEqual(comparison.reason, reason)

    def test_ssim_below_target_fails_even_with_high_vmaf(self) -> None:
        probe = self._probe(99.9, 0.990, 800.0)
        self.assertFalse(probe_passes(probe, TuneTarget()))
        self.assertFalse(compare_downscale(probe, self._probe(99.0, 0.999, 1200.0)).use_downscale)

    def test_missing_vmaf_falls_back_to_ssim(self) -> None:
        probe = self._probe(None, 0.999, 800.0)
        self.assertTrue(probe_passes(probe, TuneTarget()))
        self.assertTrue(compare_downscale(probe, self._probe(None, 0.999, 1200.0)).use_downscale)

    def test_unmeasurable_original_is_undecided_not_candidate_only_pass(self) -> None:
        """원본 규격을 재지 못하면 후보 통과만으로 축소를 고르지 않고 판정 불가로 미루는지 확인

        - 점수가 낮아 실패한 것(candidate_failed)과 구분해 원본 유지 사유가 측정 불가를 밝히게 함
        """
        candidate_passing = self._probe(99.0, 0.999, 900.0)
        unmeasurable = QualityProbe(quality=26.0)
        comparison = compare_downscale(candidate_passing, unmeasurable)
        self.assertFalse(comparison.use_downscale)
        self.assertEqual(comparison.reason, REASON_UNMEASURABLE)
        self.assertEqual(
            format_comparison_reason(comparison),
            "품질값 정밀 결정: 원본 해상도 유지 (화질 측정 불가)",
        )
        scored_failure = compare_downscale(candidate_passing, self._probe(90.0, 0.999, 1200.0))
        self.assertEqual(scored_failure.reason, "candidate_only_pass")
        self.assertNotEqual(comparison.reason, scored_failure.reason)
        self.assertEqual(compare_downscale(unmeasurable, self._probe(99.0, 0.999, 1200.0)).reason, REASON_UNMEASURABLE)

    def test_custom_target_thresholds_apply(self) -> None:
        target = TuneTarget(vmaf_min=95.0, ssim_min=0.99)
        probe = self._probe(95.5, 0.995, 800.0)
        self.assertTrue(probe_passes(probe, target))
        self.assertEqual(target.cache_key, "95.000/0.990000")


class TestFormatResultReason(unittest.TestCase):
    """결과 사유 문구가 고른 품질값과 사유 코드를 반영하는지 확인"""

    def test_converged_reason_counts_probes(self) -> None:
        result = search_quality(_curve(100.0, 0.1), 22.0, 28.0)
        self.assertEqual(format_result_reason(result), "품질값 28.0 확인 (정밀 시험 3회)")

    def test_fallback_and_unmeasurable_reasons(self) -> None:
        fallback = search_quality(_curve(50.0, 1.0), 22.0, 28.0)
        self.assertEqual(format_result_reason(fallback), "품질값 22.0 유지 (기준 미달)")
        unmeasurable = search_quality(lambda _quality: None, 22.0, 28.0)
        self.assertEqual(format_result_reason(unmeasurable), "품질값 22.0 유지 (화질 측정 불가)")

    def test_ssim_only_converged_reason_notes_substitution(self) -> None:
        """VMAF 없이 SSIM으로 통과를 판정하면 사유에 SSIM 대체를 밝히는지 확인"""

        def _measure(quality: float) -> QualityProbe:
            ssim = 0.999 - 0.001 * (quality - 22.0)
            return QualityProbe(quality=quality, ssim=ssim, bitrate_kbps=1000.0)

        result = search_quality(_measure, 22.0, 28.0)
        self.assertEqual(format_result_reason(result), "품질값 25.0 확인 (정밀 시험 5회, SSIM 대체)")

    def test_ssim_only_fallback_reason_notes_substitution(self) -> None:
        """SSIM으로 기준 미달 판정도 사유에 SSIM 대체를 덧붙이는지 확인"""

        def _measure(quality: float) -> QualityProbe:
            return QualityProbe(quality=quality, ssim=0.990, bitrate_kbps=1000.0)

        result = search_quality(_measure, 22.0, 28.0)
        self.assertEqual(result.reason, REASON_FALLBACK_BASELINE)
        self.assertEqual(format_result_reason(result), "품질값 22.0 유지 (기준 미달, SSIM 대체)")

    def test_vmaf_decision_ignores_ssim_only_probe(self) -> None:
        """VMAF로 판정한 프로브가 이기면 다른 프로브가 SSIM만이어도 SSIM 대체를 붙이지 않는지 확인"""
        result = TuneResult(
            best_quality=28.0,
            probes=(
                QualityProbe(quality=22.0, ssim=0.999, bitrate_kbps=1000.0),
                QualityProbe(quality=28.0, vmaf=97.0, ssim=0.997, bitrate_kbps=600.0),
            ),
            converged=True,
            reason=REASON_CONVERGED,
        )
        self.assertEqual(format_result_reason(result), "품질값 28.0 확인 (정밀 시험 2회)")

    def test_fallback_reason_notes_substitution_only_when_every_probe_is_ssim(self) -> None:
        """기준 미달로 되돌린 결과는 측정 프로브가 모두 SSIM일 때만 SSIM 대체를 붙이는지 확인"""
        mixed = TuneResult(
            best_quality=22.0,
            probes=(
                QualityProbe(quality=25.0, vmaf=80.0, ssim=0.995, bitrate_kbps=900.0),
                QualityProbe(quality=28.0, ssim=0.990, bitrate_kbps=700.0),
            ),
            converged=False,
            reason=REASON_FALLBACK_BASELINE,
        )
        self.assertEqual(format_result_reason(mixed), "품질값 22.0 유지 (기준 미달)")
        ssim_only = TuneResult(
            best_quality=22.0,
            probes=(
                QualityProbe(quality=25.0, ssim=0.990, bitrate_kbps=900.0),
                QualityProbe(quality=28.0, ssim=0.985, bitrate_kbps=700.0),
            ),
            converged=False,
            reason=REASON_FALLBACK_BASELINE,
        )
        self.assertEqual(format_result_reason(ssim_only), "품질값 22.0 유지 (기준 미달, SSIM 대체)")


class TestFormatComparisonReason(unittest.TestCase):
    """축소 비교 사유 문구가 확정 해상도와 비트레이트 차이를 반영하는지 확인"""

    def _probe(self, kbps: float, *, vmaf: float = 99.0) -> QualityProbe:
        return QualityProbe(quality=22.0, vmaf=vmaf, ssim=0.999, bitrate_kbps=kbps)

    def test_original_kept_for_both_reasons(self) -> None:
        failed = compare_downscale(self._probe(100.0, vmaf=90.0), self._probe(1200.0))
        self.assertEqual(
            format_comparison_reason(failed),
            "품질값 정밀 결정: 원본 해상도 유지 (축소 시 화질 기준 미달)",
        )
        not_larger = compare_downscale(self._probe(1300.0), self._probe(1200.0))
        self.assertEqual(
            format_comparison_reason(not_larger),
            "품질값 정밀 결정: 원본 해상도 유지 (축소 이득 없음)",
        )

    def test_downscale_kept_reports_saving_percent(self) -> None:
        smaller = compare_downscale(self._probe(900.0), self._probe(1200.0))
        self.assertEqual(smaller.reason, COMPARE_CANDIDATE_SMALLER)
        self.assertEqual(
            format_comparison_reason(smaller),
            "품질값 정밀 결정: 축소 유지 (원본 해상도 대비 25% 작음)",
        )
        only_pass = compare_downscale(self._probe(900.0), self._probe(1200.0, vmaf=90.0))
        self.assertEqual(
            format_comparison_reason(only_pass),
            "품질값 정밀 결정: 축소 유지 (원본 해상도는 화질 기준 미달)",
        )

    def test_missing_reference_size_reason(self) -> None:
        unmeasurable = DownscaleComparison(
            False,
            QualityProbe(quality=22.0),
            QualityProbe(quality=26.0),
            REASON_UNMEASURABLE,
        )
        self.assertEqual(
            format_comparison_reason(unmeasurable),
            "품질값 정밀 결정: 원본 해상도 유지 (화질 측정 불가)",
        )

    def test_zero_original_bitrate_reports_zero_percent(self) -> None:
        comparison = compare_downscale(self._probe(900.0), self._probe(0.0))
        self.assertEqual(relative_bitrate_saving_percent(comparison), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

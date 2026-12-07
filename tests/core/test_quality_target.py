"""화질 기준값, 품질값 차이 계수, 기준 비트레이트, 인코더 척도 매핑과 품질값 표기를 검증하는 단위 테스트"""

import math
import unittest

from src.core.encoder_specs import AVAILABLE_ENCODER_NAMES, get_encode_codec_family
from src.core.quality_target import (
    BASELINE_CQ_DEFAULT,
    BASELINE_CQ_MAX,
    BASELINE_CQ_MIN,
    DEFAULT_NATIVE_QUALITY_KIND,
    ENCODER_SIZE_FACTORS,
    PROTECT_CQ_ABSOLUTE_MAX,
    PROTECT_CQ_DELTA_MAX,
    PROTECT_CQ_OFFSET,
    QUALITY_BITRATE_K,
    REFERENCE_OUTPUT_TARGET_KBPS,
    TEN_BIT_OUTPUT_SIZE_FACTORS,
    base_kbps_from_codec_unit,
    calc_base_bitrate_kbps,
    clamp_baseline_cq,
    corrected_target_kbps,
    effective_quality_bitrate_k,
    encoder_quality_kind,
    encoder_size_factor,
    expected_output_kbps_for_quality,
    expected_output_kbps_per_encoder,
    format_cq_value,
    general_maxrate_kbps,
    native_encoder_quality,
    protect_cq_continuous,
    protect_cq_upper_bound,
    protect_cq_value,
    quality_bitrate_k,
    quality_for_expected_output_kbps,
    quality_size_factor,
    reference_kbps_in_codec_unit,
    reference_video_optimal_kbps,
    round_display_kbps,
    snap_quality,
    ten_bit_output_applies,
    ten_bit_output_size_factor,
    ten_bit_output_size_factor_for,
    to_encoder_quality,
)
from src.core.smart_action import SmartAction
from tests._factories import make_eval


class TestBaselineClamp(unittest.TestCase):
    """설정 로드 시 화질 기준값 범위 제한과 비유한 값의 기본값 대체를 검증"""

    def test_values_outside_range_are_clamped(self) -> None:
        """범위 밖 값은 최소, 최대 경계로 제한됨을 검증"""
        self.assertEqual(clamp_baseline_cq(BASELINE_CQ_MAX + 100.0), BASELINE_CQ_MAX)
        self.assertEqual(clamp_baseline_cq(BASELINE_CQ_MIN - 100.0), BASELINE_CQ_MIN)

    def test_in_range_value_is_kept(self) -> None:
        """범위 안의 소수 값은 그대로 유지됨을 검증"""
        self.assertEqual(clamp_baseline_cq(23.9), 23.9)

    def test_non_finite_values_fall_back_to_default(self) -> None:
        """NaN과 무한대는 기본값으로 대체됨을 검증"""
        self.assertEqual(clamp_baseline_cq(float("nan")), BASELINE_CQ_DEFAULT)
        self.assertEqual(clamp_baseline_cq(float("inf")), BASELINE_CQ_DEFAULT)
        self.assertEqual(clamp_baseline_cq(float("-inf")), BASELINE_CQ_DEFAULT)


class TestBaseBitrate(unittest.TestCase):
    """B_base(Q) = B_ref * 2^((22.0 - Q) / K) 환산 경계를 검증"""

    def test_reference_bitrate_is_kept_at_default_baseline(self) -> None:
        """기본 기준 품질값 22.0에서는 기준 비트레이트가 그대로 유지됨을 검증"""
        self.assertAlmostEqual(calc_base_bitrate_kbps(1500, BASELINE_CQ_DEFAULT), 1500.0)

    def test_bitrate_doubles_per_k_steps_toward_higher_quality(self) -> None:
        """품질값이 K만큼 낮아지면 기준 비트레이트가 2배, K만큼 높아지면 절반이 됨을 검증"""
        self.assertAlmostEqual(
            calc_base_bitrate_kbps(1500, BASELINE_CQ_DEFAULT - QUALITY_BITRATE_K), 3000.0
        )
        self.assertAlmostEqual(
            calc_base_bitrate_kbps(1500, BASELINE_CQ_DEFAULT + QUALITY_BITRATE_K), 750.0
        )

    def test_fractional_quality_is_not_rounded(self) -> None:
        """소수 품질값 23.9를 정수로 반올림하지 않고 그대로 환산함을 검증"""
        expected = 1500 * 2.0 ** ((22.0 - 23.9) / QUALITY_BITRATE_K)
        self.assertAlmostEqual(calc_base_bitrate_kbps(1500, 23.9), expected)


class TestQualitySizeFactor(unittest.TestCase):
    """용량 계수 2^(-delta/K)의 경계값과 보호 품질값 계수를 검증"""

    def test_zero_difference_keeps_size(self) -> None:
        """품질값 차이가 0이면 계수가 1임을 검증"""
        self.assertEqual(quality_size_factor(0.0), 1.0)

    def test_k_step_halves_and_negative_step_doubles(self) -> None:
        """차이가 K이면 계수 0.5, -K이면 2.0임을 검증"""
        self.assertAlmostEqual(quality_size_factor(QUALITY_BITRATE_K), 0.5)
        self.assertAlmostEqual(quality_size_factor(-QUALITY_BITRATE_K), 2.0)

    def test_protect_offset_factor(self) -> None:
        """저화질 보호 오프셋 4.0의 계수가 2^(-4/6)임을 검증"""
        self.assertAlmostEqual(quality_size_factor(PROTECT_CQ_OFFSET), 2.0 ** (-4.0 / 6.0))


class TestEncoderQualityAndFormat(unittest.TestCase):
    """보호 품질값, 정수 척도 반올림, 소수 첫째 자리 표기를 검증"""

    def test_protect_value_adds_offset_to_baseline(self) -> None:
        """보호 품질값은 기준 품질값에 보호 오프셋을 더한 값임을 검증"""
        self.assertEqual(protect_cq_value(22.0), 26.0)
        self.assertAlmostEqual(protect_cq_value(23.9), 27.9)

    def test_integer_scale_rounds_only_at_the_end(self) -> None:
        """정수 척도 인코더만 마지막 단계에서 반올림하고 소수 척도 인코더는 그대로 둠을 검증"""
        self.assertEqual(to_encoder_quality(23.9, integer_scale=True), 24.0)
        self.assertEqual(to_encoder_quality(23.4, integer_scale=True), 23.0)
        self.assertEqual(to_encoder_quality(23.9, integer_scale=False), 23.9)

    def test_quality_value_is_shown_with_one_decimal(self) -> None:
        """품질값 표기가 0.5 눈금 값에서는 소수 첫째 자리로 고정됨을 검증"""
        self.assertEqual(format_cq_value(22.0), "22.0")
        self.assertEqual(format_cq_value(23.9), "23.9")
        self.assertEqual(format_cq_value(22.5), "22.5")

    def test_quarter_grid_value_is_shown_with_two_decimals(self) -> None:
        """0.25 눈금 중 0.5 눈금에 없는 값만 소수 둘째 자리로 표기되는지 검증"""
        self.assertEqual(format_cq_value(22.25), "22.25")
        self.assertEqual(format_cq_value(22.75), "22.75")
        self.assertEqual(format_cq_value(36.25), "36.25")


class TestEncoderCalibration(unittest.TestCase):
    """인코더별 K, 크기 보정 계수, 같은 VMAF 척도 매핑을 검증"""

    def test_k_and_size_factor_lookup(self) -> None:
        self.assertEqual(quality_bitrate_k("hevc_nvenc"), 5.8)
        self.assertEqual(quality_bitrate_k("libsvtav1"), 9.145)
        self.assertEqual(quality_bitrate_k("unknown"), QUALITY_BITRATE_K)
        self.assertEqual(quality_bitrate_k(), QUALITY_BITRATE_K)
        self.assertEqual(encoder_size_factor("hevc_nvenc"), 3.25)
        self.assertEqual(encoder_size_factor("h264_nvenc"), 2.41)
        self.assertEqual(encoder_size_factor("libx265"), 2.56)
        self.assertEqual(encoder_size_factor("libx264"), 2.32)
        self.assertEqual(encoder_size_factor("libsvtav1"), 4.305)
        self.assertEqual(encoder_size_factor("unknown"), 1.0)
        self.assertEqual(encoder_size_factor(), 1.0)

    def test_same_vmaf_mapping_scales_and_offsets(self) -> None:
        self.assertAlmostEqual(to_encoder_quality(22.0, encoder="libx265"), 18.26)
        self.assertAlmostEqual(to_encoder_quality(22.0, encoder="libx264"), 19.35)
        self.assertAlmostEqual(to_encoder_quality(22.0, encoder="h264_nvenc"), 23.41)
        self.assertAlmostEqual(to_encoder_quality(22.0, encoder="libsvtav1"), 10.685)
        self.assertEqual(to_encoder_quality(22.0, encoder="hevc_nvenc"), 22.0)
        self.assertEqual(to_encoder_quality(22.0), 22.0)

    def test_svt_av1_measured_qualities_map_to_crf_11_and_20(self) -> None:
        """프리셋 4에서 기준 품질값 22/26이 같은 VMAF의 CRF 11/20으로 매핑됨을 검증(12.25절 200 재검산)"""
        self.assertEqual(to_encoder_quality(22.0, encoder="libsvtav1", integer_scale=True), 11.0)
        self.assertEqual(to_encoder_quality(26.0, encoder="libsvtav1", integer_scale=True), 20.0)

    def test_mapping_clamps_to_encoder_range_and_rounds_last(self) -> None:
        self.assertEqual(to_encoder_quality(0.0, encoder="libsvtav1"), 0.0)
        self.assertEqual(to_encoder_quality(100.0, encoder="libsvtav1"), 63.0)
        self.assertEqual(to_encoder_quality(100.0, encoder="libx265"), 51.0)
        self.assertEqual(to_encoder_quality(22.0, encoder="libsvtav1", integer_scale=True), 11.0)
        self.assertEqual(
            to_encoder_quality(100.0, encoder="libx265", quality_min=0.0, quality_max=30.0), 30.0
        )

    def test_base_bitrate_and_quality_factor_use_encoder_k(self) -> None:
        self.assertAlmostEqual(
            calc_base_bitrate_kbps(1500, BASELINE_CQ_DEFAULT - 5.8, encoder="hevc_nvenc"), 3000.0
        )
        self.assertAlmostEqual(quality_size_factor(5.8, encoder="hevc_nvenc"), 0.5)
        self.assertAlmostEqual(
            quality_size_factor(PROTECT_CQ_OFFSET, encoder="hevc_nvenc"),
            2.0 ** (-4.0 / 5.8),
        )


class TestEncoderScaleSlope(unittest.TestCase):
    """기준 척도 품질값 이동이 인코더 척도 기울기만큼 환산되는지 검증"""

    def test_size_factor_applies_encoder_scale_slope(self) -> None:
        """기준 척도 +4.0 이동은 libx265 CRF +1.72 이동이므로 계수가 2^(-1.72/5.7)임을 검증"""
        expected = 2.0 ** (-(PROTECT_CQ_OFFSET * 0.43) / 5.7)
        self.assertAlmostEqual(quality_size_factor(PROTECT_CQ_OFFSET, encoder="libx265"), expected)
        self.assertAlmostEqual(quality_size_factor(PROTECT_CQ_OFFSET, encoder="libx265"), 0.811, places=3)

    def test_base_bitrate_applies_encoder_scale_slope(self) -> None:
        """libx265 기준 비트레이트도 용량 계수와 같은 비율로 줄어듦을 검증"""
        expected = 1500.0 * 2.0 ** (-(PROTECT_CQ_OFFSET * 0.43) / 5.7)
        self.assertAlmostEqual(
            calc_base_bitrate_kbps(1500.0, BASELINE_CQ_DEFAULT + PROTECT_CQ_OFFSET, encoder="libx265"),
            expected,
        )

    def test_baseline_encoder_and_none_keep_previous_values(self) -> None:
        """hevc_nvenc와 None은 기울기 1.0이라 기존 지수 그대로임을 검증"""
        self.assertAlmostEqual(
            quality_size_factor(PROTECT_CQ_OFFSET, encoder="hevc_nvenc"), 2.0 ** (-4.0 / 5.8)
        )
        self.assertAlmostEqual(quality_size_factor(PROTECT_CQ_OFFSET), 2.0 ** (-4.0 / 6.0))
        self.assertAlmostEqual(
            calc_base_bitrate_kbps(1500.0, BASELINE_CQ_DEFAULT + PROTECT_CQ_OFFSET, encoder="hevc_nvenc"),
            1500.0 * 2.0 ** (-4.0 / 5.8),
        )
        self.assertAlmostEqual(
            calc_base_bitrate_kbps(1500.0, BASELINE_CQ_DEFAULT + PROTECT_CQ_OFFSET),
            1500.0 * 2.0 ** (-4.0 / 6.0),
        )

    def test_effective_k_divides_by_encoder_scale_slope(self) -> None:
        """유효 지수는 K / scale이며 매핑 없는 인코더는 K 그대로임을 검증"""
        self.assertAlmostEqual(effective_quality_bitrate_k("libx265"), 5.7 / 0.43)
        self.assertAlmostEqual(effective_quality_bitrate_k("libsvtav1"), 9.145 / 2.380)
        self.assertEqual(effective_quality_bitrate_k("hevc_nvenc"), 5.8)
        self.assertEqual(effective_quality_bitrate_k("unknown"), QUALITY_BITRATE_K)
        self.assertEqual(effective_quality_bitrate_k(), QUALITY_BITRATE_K)


class TestSnapQuality(unittest.TestCase):
    """정수 척도 스냅이 인코더 척도 1눈금 격자에 맞는지 검증"""

    def test_non_integer_scale_rounds_to_one_decimal(self) -> None:
        self.assertEqual(snap_quality(24.44, q_min=22.0, q_max=28.0, integer_scale=False), 24.4)
        self.assertEqual(snap_quality(30.0, q_min=22.0, q_max=28.0, integer_scale=False), 28.0)

    def test_integer_scale_without_mapping_rounds_to_whole_number(self) -> None:
        """매핑이 없는 정수 척도는 기준 척도를 그대로 정수로 반올림"""
        self.assertEqual(snap_quality(24.4, q_min=22.0, q_max=28.0, integer_scale=True), 24.0)

    def test_mapped_integer_scale_uses_every_encoder_tick(self) -> None:
        """libsvtav1은 기준 22~28에서 CRF 11~24의 모든 눈금에 닿고, 마지막 매핑에서 값이 바뀌지 않음"""
        reached: set[float] = set()
        # - 기준 척도를 1/scale 간격으로 훑어 22~28 안에서 실제로 나올 수 있는 인코더 눈금을 모음
        quality = 22.0
        while quality <= 28.0:
            snapped = snap_quality(
                quality, q_min=22.0, q_max=28.0, integer_scale=True, encoder="libsvtav1"
            )
            mapped = to_encoder_quality(snapped, encoder="libsvtav1", integer_scale=True)
            self.assertEqual(mapped, float(int(mapped)))
            # 실제 FFmpeg 인자도 같은 정수로 나옴(부동소수 오차만 허용)
            self.assertAlmostEqual(to_encoder_quality(snapped, encoder="libsvtav1"), mapped, places=9)
            reached.add(mapped)
            quality += 0.01
        # - 옛 기준 척도 정수 반올림은 CRF 11, 13, 15, 18, 20, 23, 25만 냈음
        self.assertEqual(reached, set(range(11, 25)))

    def test_mapped_integer_scale_snaps_to_nearest_tick(self) -> None:
        """기준 척도 값은 인코더 척도에서 가장 가까운 정수 눈금으로 옮겨짐"""
        self.assertEqual(
            to_encoder_quality(
                snap_quality(22.0, q_min=22.0, q_max=28.0, integer_scale=True, encoder="libsvtav1"),
                encoder="libsvtav1",
                integer_scale=True,
            ),
            11.0,
        )
        self.assertEqual(
            to_encoder_quality(
                snap_quality(24.0, q_min=22.0, q_max=28.0, integer_scale=True, encoder="libsvtav1"),
                encoder="libsvtav1",
                integer_scale=True,
            ),
            15.0,
        )

    def test_mapped_integer_scale_keeps_bounds(self) -> None:
        """격자에 맞춘 값도 [q_min, q_max] 밖으로 나가지 않음"""
        for quality in (0.0, 18.0, 22.0, 25.3, 28.0, 33.0, 60.0):
            snapped = snap_quality(
                quality, q_min=22.0, q_max=28.0, integer_scale=True, encoder="libsvtav1"
            )
            self.assertGreaterEqual(snapped, 22.0)
            self.assertLessEqual(snapped, 28.0)


class TestCorrectedTargetAndMaxrate(unittest.TestCase):
    """보정 목표 비트레이트, 최대 비트레이트 여유와 올림, 규격 상한 적용을 검증"""

    def test_corrected_target_applies_encoder_size_factor(self) -> None:
        """보정 목표는 모델 목표에 인코더 크기 계수를 곱한 값임을 검증"""
        self.assertAlmostEqual(
            corrected_target_kbps(1500, "hevc_nvenc"), 1500 * encoder_size_factor("hevc_nvenc")
        )
        self.assertAlmostEqual(
            corrected_target_kbps(1500, "libx265"), 1500 * encoder_size_factor("libx265")
        )
        self.assertAlmostEqual(corrected_target_kbps(1500), 1500.0)
        self.assertAlmostEqual(corrected_target_kbps(1500, "unknown"), 1500.0)

    def test_general_maxrate_adds_headroom_and_rounds_up_to_100k(self) -> None:
        """여유 배수를 곱한 뒤 100k 단위로 올림하고, 규격 상한을 넘지 않음을 검증"""
        self.assertEqual(general_maxrate_kbps(1000.0), 1500)
        self.assertEqual(general_maxrate_kbps(1001.0), 1600)
        self.assertEqual(general_maxrate_kbps(2000.0, 2800), 2800)
        self.assertEqual(general_maxrate_kbps(3000.0, 2800), 2800)
        self.assertEqual(general_maxrate_kbps(1234.5, None), 1900)

    def test_general_maxrate_without_usable_target_returns_zero(self) -> None:
        """목표가 0 이하이거나 비유한 값이면 최대 비트레이트를 걸 수 없어 0임을 검증"""
        self.assertEqual(general_maxrate_kbps(0.0, 2800), 0)
        self.assertEqual(general_maxrate_kbps(-100.0), 0)
        self.assertEqual(general_maxrate_kbps(float("nan")), 0)


class TestExpectedOutputBitrate(unittest.TestCase):
    """720p 30fps 기준 화질 기준값과 예상 출력 비트레이트의 양방향 환산을 검증"""

    _CQ_STEPS: tuple[float, ...] = tuple(
        BASELINE_CQ_MIN + step * 0.5 for step in range(int((BASELINE_CQ_MAX - BASELINE_CQ_MIN) / 0.5) + 1)
    )

    def test_default_baseline_matches_reference_target_times_size_factor(self) -> None:
        """기본 화질 기준값의 예상 출력은 기준 비트레이트에 인코더 크기 계수를 곱한 값임을 검증"""
        for encoder in ENCODER_SIZE_FACTORS:
            with self.subTest(encoder=encoder):
                self.assertAlmostEqual(
                    expected_output_kbps_for_quality(BASELINE_CQ_DEFAULT, encoder),
                    REFERENCE_OUTPUT_TARGET_KBPS * encoder_size_factor(encoder),
                )
        self.assertAlmostEqual(
            expected_output_kbps_for_quality(BASELINE_CQ_DEFAULT), float(REFERENCE_OUTPUT_TARGET_KBPS)
        )

    def test_round_trip_error_stays_within_tenth_of_a_cq_step(self) -> None:
        """허용 화질 기준값 범위의 모든 격자점에서 왕복 오차가 0.1 CQ 이하임을 검증"""
        for encoder in (None, *ENCODER_SIZE_FACTORS):
            for baseline_cq in self._CQ_STEPS:
                with self.subTest(encoder=encoder, baseline_cq=baseline_cq):
                    kbps = expected_output_kbps_for_quality(baseline_cq, encoder)
                    self.assertAlmostEqual(
                        quality_for_expected_output_kbps(kbps, encoder), baseline_cq, delta=0.1
                    )
                    back = expected_output_kbps_for_quality(
                        quality_for_expected_output_kbps(kbps, encoder), encoder
                    )
                    self.assertAlmostEqual(back / kbps, 1.0, delta=0.01)

    def test_higher_cq_lowers_expected_output(self) -> None:
        """화질 기준값이 커질수록 예상 출력 비트레이트가 낮아짐을 검증"""
        for encoder in ENCODER_SIZE_FACTORS:
            with self.subTest(encoder=encoder):
                previous = expected_output_kbps_for_quality(BASELINE_CQ_MIN, encoder)
                for baseline_cq in self._CQ_STEPS[1:]:
                    current = expected_output_kbps_for_quality(baseline_cq, encoder)
                    self.assertLess(current, previous)
                    previous = current

    def test_encoder_size_factor_scales_the_expected_output(self) -> None:
        """같은 화질 기준값에서 인코더 크기 계수가 큰 인코더는 예상 출력이 그만큼 큼을 검증"""
        plain = expected_output_kbps_for_quality(BASELINE_CQ_DEFAULT)
        for encoder in ENCODER_SIZE_FACTORS:
            with self.subTest(encoder=encoder):
                self.assertAlmostEqual(
                    expected_output_kbps_for_quality(BASELINE_CQ_DEFAULT, encoder) / plain,
                    encoder_size_factor(encoder),
                )

    def test_unusable_bitrate_falls_back_to_default_quality(self) -> None:
        """0 이하이거나 비유한 비트레이트는 화질 기준값을 정할 수 없어 기본값을 씀을 검증"""
        self.assertEqual(quality_for_expected_output_kbps(0.0, "hevc_nvenc"), BASELINE_CQ_DEFAULT)
        self.assertEqual(quality_for_expected_output_kbps(-1.0), BASELINE_CQ_DEFAULT)
        self.assertEqual(quality_for_expected_output_kbps(float("nan")), BASELINE_CQ_DEFAULT)
        self.assertEqual(quality_for_expected_output_kbps(float("inf")), BASELINE_CQ_DEFAULT)

    def test_default_base_target_keeps_the_reference_numbers(self) -> None:
        """기준 목표 비트레이트를 주지 않으면 모델 기준 상수와 같은 값을 씀을 검증

        - 설정 기본값(1500 kbps)에서 hevc_nvenc cq 22.0의 예상 출력은 4875 kbps
        """
        self.assertAlmostEqual(
            expected_output_kbps_for_quality(BASELINE_CQ_DEFAULT, "hevc_nvenc"),
            expected_output_kbps_for_quality(
                BASELINE_CQ_DEFAULT, "hevc_nvenc", REFERENCE_OUTPUT_TARGET_KBPS
            ),
        )
        self.assertAlmostEqual(
            expected_output_kbps_for_quality(
                BASELINE_CQ_DEFAULT, "hevc_nvenc", REFERENCE_OUTPUT_TARGET_KBPS
            ),
            REFERENCE_OUTPUT_TARGET_KBPS * encoder_size_factor("hevc_nvenc"),
        )

    def test_configured_base_target_scales_the_expected_output(self) -> None:
        """설정의 기준 목표 비트레이트가 예상 출력 비트레이트를 그 비율만큼 키움을 검증"""
        self.assertAlmostEqual(
            expected_output_kbps_for_quality(BASELINE_CQ_DEFAULT, "hevc_nvenc", 3000),
            2 * REFERENCE_OUTPUT_TARGET_KBPS * encoder_size_factor("hevc_nvenc"),
        )
        for encoder in (None, *ENCODER_SIZE_FACTORS):
            with self.subTest(encoder=encoder):
                plain = expected_output_kbps_for_quality(BASELINE_CQ_DEFAULT, encoder)
                doubled = expected_output_kbps_for_quality(
                    BASELINE_CQ_DEFAULT, encoder, REFERENCE_OUTPUT_TARGET_KBPS * 2
                )
                self.assertAlmostEqual(doubled / plain, 2.0, delta=1e-9)

    def test_configured_base_target_round_trips_within_tenth_of_a_cq_step(self) -> None:
        """기준 목표 비트레이트를 3000으로 둔 경우에도 왕복 오차가 0.1 CQ 이하임을 검증"""
        for encoder in (None, *ENCODER_SIZE_FACTORS):
            for baseline_cq in self._CQ_STEPS:
                with self.subTest(encoder=encoder, baseline_cq=baseline_cq):
                    kbps = expected_output_kbps_for_quality(baseline_cq, encoder, 3000)
                    self.assertAlmostEqual(
                        quality_for_expected_output_kbps(kbps, encoder, 3000),
                        baseline_cq,
                        delta=0.1,
                    )
        # - 기준 목표와 비트레이트를 같은 배수로 두면 화질 기준값이 같으므로 고정 상수 없이 비교
        doubled_target = quality_for_expected_output_kbps(6000.0, "hevc_nvenc", 3000)
        self.assertAlmostEqual(
            doubled_target,
            quality_for_expected_output_kbps(3000.0, "hevc_nvenc"),
            delta=0.001,
        )
        # - 같은 6000 kbps라도 기준 목표가 기본값이면 비율이 커져 유효 지수와 log2(배수)만큼 화질 기준값이 낮아짐
        self.assertAlmostEqual(
            quality_for_expected_output_kbps(6000.0, "hevc_nvenc"),
            doubled_target
            - effective_quality_bitrate_k("hevc_nvenc")
            * math.log2(3000 / REFERENCE_OUTPUT_TARGET_KBPS),
            delta=0.001,
        )


class TestReferenceCodecUnit(unittest.TestCase):
    """코덱 단위 환산과 기준 영상 최적 비트레이트, 예상 출력 상수의 실측값을 검증"""

    def test_reference_video_optimal_matches_defaults(self) -> None:
        """기본 기준(1500 kbps, Q 22.0, 가중치 1.0)의 기준 영상 최적은 1500임을 검증"""
        self.assertAlmostEqual(
            reference_video_optimal_kbps(1500, BASELINE_CQ_DEFAULT, 1.0), 1500.0
        )
        # - hevc_vp9 가중치 0.8이면 1500 x 0.8 = 1200
        self.assertAlmostEqual(
            reference_video_optimal_kbps(1500, BASELINE_CQ_DEFAULT, 0.8), 1200.0
        )

    def test_reference_video_optimal_rounds_at_higher_quality(self) -> None:
        """Q 28.0, hevc_nvenc, 가중치 1.0이면 732 kbps로 반올림됨을 검증"""
        value = reference_video_optimal_kbps(
            1500, 28.0, 1.0, encoder="hevc_nvenc"
        )
        self.assertEqual(round(value), 732)

    def test_reference_video_optimal_scales_with_codec_weight(self) -> None:
        """코덱 가중치가 기준 영상 최적 비트레이트에 그대로 곱해짐을 검증"""
        for weight in (0.65, 0.8, 1.0, 1.3):
            with self.subTest(weight=weight):
                self.assertAlmostEqual(
                    reference_video_optimal_kbps(1500, BASELINE_CQ_DEFAULT, weight),
                    1500 * weight,
                )

    def test_expected_output_constants_match_measurements(self) -> None:
        """인코더별 Q 22.0 예상 출력이 실측 상수(4875, 3480, 6457.5)와 일치함을 검증"""
        self.assertAlmostEqual(expected_output_kbps_for_quality(22.0, "hevc_nvenc"), 4875.0)
        self.assertAlmostEqual(expected_output_kbps_for_quality(22.0, "libx264"), 3480.0)
        self.assertAlmostEqual(expected_output_kbps_for_quality(22.0, "libsvtav1"), 6457.5)

    def test_unit_conversion_round_trips_within_tight_tolerance(self) -> None:
        """코덱 단위 환산과 역환산이 1e-9 이내로 왕복함을 검증"""
        for weight in (0.65, 0.8, 1.0, 1.3):
            with self.subTest(weight=weight):
                shown = reference_kbps_in_codec_unit(1500.0, weight)
                back = base_kbps_from_codec_unit(shown, weight)
                self.assertAlmostEqual(back, 1500.0, delta=1e-9)

    def test_unusable_weight_returns_input_unchanged(self) -> None:
        """가중치가 0 이하이거나 비유한 값이면 되돌릴 수 없어 입력을 그대로 돌려줌을 검증"""
        self.assertEqual(base_kbps_from_codec_unit(1500.0, 0.0), 1500.0)
        self.assertEqual(base_kbps_from_codec_unit(1500.0, -0.5), 1500.0)
        self.assertEqual(base_kbps_from_codec_unit(1500.0, float("nan")), 1500.0)
        self.assertEqual(base_kbps_from_codec_unit(1500.0, float("inf")), 1500.0)


class TestContinuousProtectQuality(unittest.TestCase):
    """비트레이트 비율에 따른 연속 보호 품질값의 경계와 상한을 검증"""

    def test_ratio_at_target_keeps_baseline(self) -> None:
        """비율이 1이면 보호 오프셋이 0이라 기준 품질값 그대로임을 검증"""
        self.assertEqual(protect_cq_continuous(22.0, 1.0), 22.0)
        self.assertEqual(protect_cq_continuous(22.0, 1.0, "libx265"), 22.0)

    def test_ratio_above_target_clamps_at_baseline(self) -> None:
        """비율이 1보다 크면 오프셋이 음수이므로 기준 품질값으로 제한됨을 검증"""
        self.assertEqual(protect_cq_continuous(22.0, 1.4), 22.0)
        self.assertEqual(protect_cq_continuous(23.5, 4.0, "libsvtav1"), 23.5)

    def test_very_low_ratio_clamps_at_delta_max(self) -> None:
        """비율이 아주 작으면 기준 + PROTECT_CQ_DELTA_MAX에서 멈춤을 검증"""
        self.assertEqual(protect_cq_continuous(22.0, 1e-6), 22.0 + PROTECT_CQ_DELTA_MAX)
        self.assertEqual(
            protect_cq_continuous(22.0, 0.01, "libx265"), 22.0 + PROTECT_CQ_DELTA_MAX
        )

    def test_absolute_cap_limits_high_baseline(self) -> None:
        """화질 기준값이 높으면 기준 + 한도 대신 절대 상한 40에서 멈춤을 검증"""
        self.assertEqual(
            protect_cq_continuous(BASELINE_CQ_MAX, 1e-6), PROTECT_CQ_ABSOLUTE_MAX
        )
        # - 기준 30 + 6 = 36은 절대 상한 아래라 그대로 36
        self.assertEqual(protect_cq_continuous(30.0, 1e-6), 36.0)
        # - 기준 36 + 2 = 38은 절대 상한 아래라 그대로 38
        self.assertEqual(protect_cq_upper_bound(BASELINE_CQ_MAX, 2.0), 38.0)

    def test_absolute_cap_never_lowers_baseline_above_it(self) -> None:
        """설정 범위 밖 기준값이 절대 상한 위여도 기준보다 낮추지 않음을 검증"""
        self.assertEqual(protect_cq_continuous(44.0, 1e-6), 44.0)
        self.assertEqual(protect_cq_upper_bound(44.0), 44.0)

    def test_ratio_between_uses_effective_k(self) -> None:
        """경계 사이 값은 유효 지수 K * log2(1/r)만큼 기준에서 올라감을 검증"""
        expected = 22.0 + QUALITY_BITRATE_K * math.log2(1.0 / 0.85)
        self.assertAlmostEqual(protect_cq_continuous(22.0, 0.85), expected)
        expected_encoder = 22.0 + effective_quality_bitrate_k("libx265") * math.log2(1.0 / 0.85)
        self.assertAlmostEqual(protect_cq_continuous(22.0, 0.85, "libx265"), expected_encoder)

    def test_unusable_ratio_keeps_baseline(self) -> None:
        """비율이 0 이하이거나 비유한 값이면 기준 품질값 그대로임을 검증"""
        self.assertEqual(protect_cq_continuous(22.0, 0.0), 22.0)
        self.assertEqual(protect_cq_continuous(22.0, -0.5), 22.0)
        self.assertEqual(protect_cq_continuous(22.0, float("nan")), 22.0)
        self.assertEqual(protect_cq_continuous(22.0, float("inf")), 22.0)


class TestActionLabelRendering(unittest.TestCase):
    """권장 처리 명칭은 처리 종류이고 품질값은 품질값 열이 따로 표시하는지 검증"""

    def test_standard_action_shows_only_the_kind(self) -> None:
        """적용 품질값 23.9인 과화질 인코딩의 권장 처리가 품질 인코딩이고 품질값은 23.9로 분리됨을 검증"""
        ev = make_eval(smart_action=SmartAction.ENCODE_OVER, output_cq=23.9)
        self.assertEqual(ev.action_label, "품질 인코딩")
        self.assertEqual(ev.planned_cq, 23.9)
        self.assertEqual(ev.option_label, "품질 23.9 + 1초 키프레임")

    def test_protected_route_keeps_the_kind_and_the_protect_quality(self) -> None:
        """저화질 보호 라우팅도 품질 인코딩이며 품질값 열에 보호 품질값 27.9가 나옴을 검증"""
        ev = make_eval(
            smart_action=SmartAction.ENCODE_LOW_KF,
            use_low_quality_preset=True,
            output_cq=protect_cq_value(23.9),
        )
        self.assertEqual(ev.action_label, "품질 인코딩")
        self.assertEqual(ev.planned_cq, 27.9)

    def test_kept_rows_have_no_quality_value(self) -> None:
        """보존 판정은 품질값이 없고 적용 품질값은 기본 설정 값을 유지함을 검증"""
        ev = make_eval(smart_action=SmartAction.PASS_OPTIMAL)
        self.assertEqual(ev.action_label, "보존")
        self.assertIsNone(ev.planned_cq)

    def test_default_labels_are_numbers_free(self) -> None:
        """기본 설정 명칭이 숫자 없는 처리 종류이고 옵션에만 품질값이 남음을 검증"""
        self.assertEqual(SmartAction.ENCODE_OVER.action_label, "품질 인코딩")
        self.assertEqual(SmartAction.ENCODE_LOW_KF.action_label, "품질 인코딩")
        self.assertEqual(SmartAction.ENCODE_COMPAT.action_label, "코덱 호환 인코딩")
        self.assertEqual(SmartAction.ENCODE_DOWNSCALE.action_label, "축소 재인코딩")
        self.assertEqual(SmartAction.ENCODE_OVER.option_label, "품질 22.0 + 1초 키프레임")


class TestTenBitOutputSizeFactor(unittest.TestCase):
    """8비트 SDR 원본의 10비트 출력 설정이 예상 크기 계수에 적용되는 범위를 검증"""

    def test_only_hevc_and_av1_families_apply(self) -> None:
        """켜짐, 8비트 SDR 조건에서 HEVC와 AV1 계열만 적용되고 H.264는 적용되지 않음을 검증"""
        for encoder in ENCODER_SIZE_FACTORS:
            family = get_encode_codec_family(encoder)
            applies = ten_bit_output_applies(family, False, False, True)
            self.assertEqual(applies, family in ("hevc", "av1"), encoder)
            applied = ten_bit_output_size_factor(encoder, applies)
            if family in ("hevc", "av1"):
                self.assertEqual(applied, TEN_BIT_OUTPUT_SIZE_FACTORS[encoder], encoder)
            else:
                self.assertEqual(applied, 1.0, encoder)

    def test_setting_off_keeps_every_encoder_unchanged(self) -> None:
        """설정이 꺼져 있으면 모든 인코더의 계수가 1.0임을 검증"""
        for encoder in ENCODER_SIZE_FACTORS:
            self.assertEqual(
                ten_bit_output_size_factor_for(encoder, False, False, False), 1.0, encoder
            )

    def test_ten_bit_and_hdr_sources_are_not_double_counted(self) -> None:
        """이미 10비트인 SDR 원본과 HDR 원본은 모든 인코더에서 계수가 1.0임을 검증"""
        for encoder in ENCODER_SIZE_FACTORS:
            self.assertEqual(
                ten_bit_output_size_factor_for(encoder, True, False, True), 1.0, encoder
            )
            self.assertEqual(
                ten_bit_output_size_factor_for(encoder, False, True, True), 1.0, encoder
            )
            self.assertEqual(
                ten_bit_output_size_factor_for(encoder, True, True, True), 1.0, encoder
            )

    def test_h264_stays_unchanged_when_setting_is_on(self) -> None:
        """H.264 인코더는 설정이 켜져도 10비트 출력이 적용되지 않아 1.0임을 검증"""
        for encoder in ("h264_nvenc", "libx264"):
            self.assertFalse(ten_bit_output_applies("h264", False, False, True))
            self.assertEqual(ten_bit_output_size_factor(encoder, False), 1.0)

    def test_measured_factors_match_the_12_35_savings(self) -> None:
        """실측 절약률(hevc_nvenc 5.5%, libx265 9.8%, libsvtav1 4.7%)을 1 - 절약률로 둔 값을 검증"""
        self.assertAlmostEqual(TEN_BIT_OUTPUT_SIZE_FACTORS["hevc_nvenc"], 1.0 - 0.055)
        self.assertAlmostEqual(TEN_BIT_OUTPUT_SIZE_FACTORS["libx265"], 1.0 - 0.098)
        self.assertAlmostEqual(TEN_BIT_OUTPUT_SIZE_FACTORS["libsvtav1"], 1.0 - 0.047)

    def test_unregistered_encoder_and_none_stay_unchanged(self) -> None:
        """측정하지 않은 인코더와 인코더 미지정은 계수 1.0임을 검증"""
        self.assertEqual(ten_bit_output_size_factor("hevc_qsv", True), 1.0)
        self.assertEqual(ten_bit_output_size_factor_for(None, False, False, True), 1.0)
        self.assertEqual(ten_bit_output_size_factor_for("unknown", False, False, True), 1.0)


class EncoderQualityKindTests(unittest.TestCase):
    """인코더가 받는 품질 옵션 표기(CQ, CRF) 검증"""

    def test_nvenc_encoders_use_cq_and_cpu_encoders_use_crf(self) -> None:
        """NVENC 인코더는 CQ, x264, x265, SVT-AV1은 CRF로 표기되는지 검증"""
        for encoder in ("hevc_nvenc", "h264_nvenc", "av1_nvenc"):
            with self.subTest(encoder=encoder):
                self.assertEqual(encoder_quality_kind(encoder), "CQ")
        for encoder in ("libx265", "libx264", "libsvtav1"):
            with self.subTest(encoder=encoder):
                self.assertEqual(encoder_quality_kind(encoder), "CRF")

    def test_unregistered_encoder_and_none_fall_back_to_generic_kind(self) -> None:
        """미등록 인코더와 인코더 미지정은 CQ, CRF를 지어내지 않는지 검증"""
        self.assertEqual(encoder_quality_kind("unknown"), DEFAULT_NATIVE_QUALITY_KIND)
        self.assertEqual(encoder_quality_kind(None), DEFAULT_NATIVE_QUALITY_KIND)


class NativeEncoderQualityTests(unittest.TestCase):
    """기준 척도 품질값을 목표 인코더 척도로 옮기는 규칙 검증"""

    def test_baseline_encoder_keeps_the_value(self) -> None:
        """기준 인코더(hevc_nvenc)는 값이 그대로인지 검증"""
        self.assertAlmostEqual(native_encoder_quality(22.0, "hevc_nvenc"), 22.0)

    def test_other_encoders_use_the_same_mapping_as_to_encoder_quality(self) -> None:
        """다른 인코더는 `to_encoder_quality`와 같은 값을 내는지 검증"""
        for encoder in ("libx265", "libx264", "h264_nvenc"):
            with self.subTest(encoder=encoder):
                self.assertAlmostEqual(
                    native_encoder_quality(22.0, encoder),
                    to_encoder_quality(22.0, encoder=encoder),
                )

    def test_integer_scale_encoders_are_rounded(self) -> None:
        """정수 눈금 인코더(libsvtav1)는 정수로 반올림되는지 검증"""
        self.assertEqual(
            native_encoder_quality(22.0, "libsvtav1"),
            to_encoder_quality(22.0, encoder="libsvtav1", integer_scale=True),
        )

    def test_unregistered_encoder_keeps_the_value(self) -> None:
        """인코더 정의가 없으면 기준 척도 값을 그대로 돌려주는지 검증"""
        self.assertEqual(native_encoder_quality(24.5, "unknown"), 24.5)


class ExpectedOutputPerEncoderTests(unittest.TestCase):
    """같은 화질 기준값에서 인코더별 예상 출력 목록 검증"""

    def test_one_entry_per_available_encoder_in_definition_order(self) -> None:
        """고를 수 있는 인코더마다 한 항목씩 정의 순서대로 나오는지 검증"""
        pairs = expected_output_kbps_per_encoder(22.0)
        self.assertEqual([name for name, _ in pairs], list(AVAILABLE_ENCODER_NAMES))

    def test_av1_nvenc_is_listed_even_without_a_measured_size_factor(self) -> None:
        """크기 보정 계수 표에 없는 지원 인코더(av1_nvenc)도 목록에 나오는지 검증

        - 목록에서 빠지면 그 인코더를 골랐을 때 해설 목록의 강조가 사라짐
        """
        self.assertNotIn("av1_nvenc", ENCODER_SIZE_FACTORS)
        names = [name for name, _ in expected_output_kbps_per_encoder(22.0)]
        self.assertIn("av1_nvenc", names)
        self.assertEqual(dict(expected_output_kbps_per_encoder(22.0))["av1_nvenc"], 1500)

    def test_reference_video_values_match_the_size_factors(self) -> None:
        """기본 설정에서 알려진 예상 출력 값과 같은지 검증

        - 표시 규칙(10 kbps 단위 반올림)을 목록에도 그대로 적용해 4,875는 4,880으로 보임
        """
        self.assertEqual(
            dict(expected_output_kbps_per_encoder(22.0)),
            {
                "hevc_nvenc": 4880,
                "libx265": 3840,
                "h264_nvenc": 3620,
                "libx264": 3480,
                "av1_nvenc": 1500,
                "libsvtav1": 6460,
            },
        )

    def test_values_follow_the_quality_and_target_bitrate(self) -> None:
        """화질 기준값과 목표 비트레이트가 바뀌면 값도 함께 바뀌는지 검증"""
        higher = dict(expected_output_kbps_per_encoder(20.0))
        self.assertGreater(higher["hevc_nvenc"], 4880)
        doubled = dict(expected_output_kbps_per_encoder(22.0, 3000.0))
        self.assertEqual(doubled["hevc_nvenc"], 9750)

    def test_values_use_the_shared_display_rounding(self) -> None:
        """목록 값이 표시 단위 반올림과 같은 규칙을 쓰는지 검증(4,875가 4,875로 남지 않음)"""
        self.assertEqual(round_display_kbps(4875.0), 4880)
        self.assertEqual(
            dict(expected_output_kbps_per_encoder(22.0)),
            {
                name: round_display_kbps(expected_output_kbps_for_quality(22.0, name))
                for name in AVAILABLE_ENCODER_NAMES
            },
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

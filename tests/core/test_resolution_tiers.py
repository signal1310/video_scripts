import math
import unittest

from src.core.config import BitrateModelConfig, CodecWeightsConfig
from src.core.evaluation import quality_metrics
from src.core.resolution_tiers import (
    BITRATE_FIT_KEY,
    DEFAULT_MAX_RESOLUTION_BASIS,
    DEFAULT_SCALE_ALGORITHM,
    ENCODE_DESIGNATION_KEY,
    ENCODE_EXCLUDE_KEY,
    KEEP_RESOLUTION_KEY,
    MAX_RESOLUTION_BASIS_CHOICES,
    RESOLUTION_TIERS,
    SCALE_ALGORITHM_CHOICES,
    SCALE_ALGORITHM_VALUES,
    SCALE_ALGORITHMS,
    TIER_BOUNDARIES,
    VALID_MAX_RESOLUTION_BASES,
    Orientation,
    ResolutionTier,
    build_output_scale_expression,
    build_scale_expression,
    calc_scaled_dimensions,
    continuous_dimensions,
    copy_manual_targets,
    exceeds_resolution_limit,
    find_source_tier,
    is_meaningful_downscale,
    is_near_same_size,
    is_valid_manual_target,
    max_resolution_dimensions,
    normalize_scale_algorithm,
    orientation_of,
    scale_filter,
    tier_box_constrains,
)

_TIER_BY_KEY = {tier.key: tier for tier in RESOLUTION_TIERS}
_SAMPLE_SIDES = (
    320, 360, 480, 640, 720, 854, 960, 1000, 1079, 1080, 1279, 1280, 1440, 1600, 1919, 1920,
    2048, 2159, 2160, 2560, 3000, 3839, 3840, 4096, 7680,
)


def _ffmpeg_emulated_dimensions(iw: int, ih: int, tier: ResolutionTier) -> tuple[int, int]:
    """build_scale_expression의 식을 Python float로 재현한 출력 크기"""
    long_side, short_side = float(tier.long_side), float(tier.short_side)
    landscape = iw >= ih
    fit = min(
        1.0,
        min(
            (long_side if landscape else short_side) / iw,
            (short_side if landscape else long_side) / ih,
        ),
    )
    return (
        math.trunc(iw * fit / 4 + 0.000001) * 4,
        math.trunc(ih * fit / 4 + 0.000001) * 4,
    )


class TestCalcScaledDimensions(unittest.TestCase):
    """출력 크기 계산의 규격 예시, 방향, 확대 금지, 4의 배수 내림을 검증"""

    def test_documented_examples(self) -> None:
        """계획 2절 예시와 Phase 0 시험 영상의 기대 출력 크기 일치"""
        cases = [
            ((1920, 1080, "480p"), (852, 480)),
            ((2560, 1080, "720p"), (1280, 540)),
            ((1080, 1920, "720p"), (720, 1280)),
            ((2048, 1080, "1080p"), (1920, 1012)),
            ((854, 480, "480p"), (852, 480)),
        ]
        for (width, height, key), expected in cases:
            with self.subTest(width=width, height=height, key=key):
                self.assertEqual(calc_scaled_dimensions(width, height, _TIER_BY_KEY[key]), expected)

    def test_square_is_landscape_and_keeps_size_within_box(self) -> None:
        """정방형은 가로형으로 보고 1080p 박스(1920x1080)에 맞춰 원본 크기를 유지"""
        self.assertIs(orientation_of(1080, 1080), Orientation.LANDSCAPE)
        self.assertEqual(calc_scaled_dimensions(1080, 1080, _TIER_BY_KEY["1080p"]), (1080, 1080))

    def test_never_upscales(self) -> None:
        """원본이 규격보다 작으면 확대하지 않고 4의 배수 내림만 적용"""
        self.assertEqual(calc_scaled_dimensions(640, 360, _TIER_BY_KEY["1440p"]), (640, 360))
        self.assertEqual(calc_scaled_dimensions(1278, 718, _TIER_BY_KEY["720p"]), (1276, 716))


class TestDownscaleJudgement(unittest.TestCase):
    """95% 화소 기준의 직전, 직후 경계와 원본 규격 판정을 검증"""

    def test_area_ratio_boundary(self) -> None:
        """1280x735는 95% 초과로 축소 아님, 1280x740은 95% 미만으로 축소"""
        tier = _TIER_BY_KEY["720p"]
        self.assertFalse(is_meaningful_downscale(1280, 735, tier))
        self.assertTrue(is_meaningful_downscale(1280, 740, tier))

    def test_four_multiple_loss_is_not_downscale(self) -> None:
        """864x480은 480p로 4의 배수 내림(852x472)만 생겨 축소로 보지 않음"""
        tier = _TIER_BY_KEY["480p"]
        self.assertEqual(calc_scaled_dimensions(864, 480, tier), (852, 472))
        self.assertFalse(is_meaningful_downscale(864, 480, tier))

    def test_box_constrains_only_when_the_box_really_shrinks(self) -> None:
        """박스가 원본보다 크면 4의 배수 내림만 생겨 거짓, 한 변이라도 작으면 참"""
        tier_4k = _TIER_BY_KEY["2160p"]
        self.assertFalse(tier_box_constrains(242, 180, tier_4k))
        self.assertFalse(tier_box_constrains(3840, 2160, tier_4k))
        self.assertTrue(tier_box_constrains(3844, 2160, tier_4k))
        tier_360 = _TIER_BY_KEY["360p"]
        self.assertFalse(tier_box_constrains(640, 360, tier_360))
        self.assertTrue(tier_box_constrains(644, 360, tier_360))
        self.assertTrue(tier_box_constrains(360, 644, tier_360))
        self.assertFalse(tier_box_constrains(180, 242, tier_360))

    def test_source_tier_examples(self) -> None:
        """원본을 축소 없이 담는 가장 작은 규격과 세로형, 장변 초과 사례 판정"""
        cases = [
            ((864, 480), "480p"),
            ((854, 480), "480p"),
            ((2560, 1080), "1440p"),
            ((1080, 1920), "1080p"),
            ((1920, 1080), "1080p"),
            ((1930, 1080), "1080p"),
        ]
        for (width, height), expected_key in cases:
            with self.subTest(width=width, height=height):
                tier = find_source_tier(width, height)
                self.assertIsNotNone(tier)
                assert tier is not None
                self.assertEqual(tier.key, expected_key)

    def test_source_tier_none_above_top_tier(self) -> None:
        """최상위 4K 박스를 넘는 원본은 규격이 없어 None"""
        self.assertIsNone(find_source_tier(7680, 4320))
        self.assertIsNone(find_source_tier(4096, 2160))

    def test_tiny_source_within_box_is_not_downscale(self) -> None:
        """박스 안의 작은 원본은 4의 배수 내림 손실이 커도 축소가 아니고 최하위 규격으로 판정"""
        tier = _TIER_BY_KEY["360p"]
        for width, height in ((1, 1), (50, 50), (62, 62)):
            with self.subTest(width=width, height=height):
                self.assertFalse(is_meaningful_downscale(width, height, tier))
                source_tier = find_source_tier(width, height)
                assert source_tier is not None
                self.assertEqual(source_tier.key, "360p")


class TestFfmpegExpression(unittest.TestCase):
    """FFmpeg 식이 Phase 0 검증 문자열과 같고, Python 계산과 격자 전체에서 일치함을 검증"""

    def test_720p_expression_matches_phase0_string(self) -> None:
        """720p 기본 식이 Phase 0 검증 문자열에 기본 보간 방식 flags만 더한 값과 같음"""
        expected = (
            "scale='trunc(iw*min(1,min(if(gte(iw,ih),1280,720)/iw,if(gte(iw,ih),720,1280)/ih))/4+0.000001)*4'"
            ":'trunc(ih*min(1,min(if(gte(iw,ih),1280,720)/iw,if(gte(iw,ih),720,1280)/ih))/4+0.000001)*4'"
            ":flags=bicubic"
        )
        self.assertEqual(build_scale_expression(_TIER_BY_KEY["720p"]), expected)

    def test_expression_carries_the_requested_flags(self) -> None:
        """모든 보간 방식이 scale 식의 flags 값으로 그대로 들어가는지 검증"""
        tier = _TIER_BY_KEY["720p"]
        for algorithm in SCALE_ALGORITHM_VALUES:
            with self.subTest(algorithm=algorithm):
                self.assertTrue(build_scale_expression(tier, algorithm).endswith(f":flags={algorithm}"))
        self.assertTrue(build_scale_expression(tier, "bogus").endswith(":flags=bicubic"))

    def test_output_expression_uses_the_exact_size(self) -> None:
        """확정 크기 식은 규격 박스 식과 달리 원본 크기와 무관하게 지정한 크기를 그대로 씀"""
        self.assertEqual(
            build_output_scale_expression(1276, 716), "scale=1276:716:flags=bicubic"
        )
        self.assertEqual(
            build_output_scale_expression(3120, 1752, "lanczos"), "scale=3120:1752:flags=lanczos"
        )
        self.assertEqual(
            build_output_scale_expression(3120, 1752, "bogus"), "scale=3120:1752:flags=bicubic"
        )

    def test_scale_algorithm_list_is_complete_and_described(self) -> None:
        """보간 방식 11개가 모두 있고 표시 이름과 설명이 비어 있지 않은지 검증"""
        self.assertEqual(
            SCALE_ALGORITHM_VALUES,
            (
                "fast_bilinear",
                "bilinear",
                "bicubic",
                "experimental",
                "neighbor",
                "area",
                "bicublin",
                "gauss",
                "sinc",
                "lanczos",
                "spline",
            ),
        )
        self.assertEqual(DEFAULT_SCALE_ALGORITHM, "bicubic")
        self.assertEqual(len(SCALE_ALGORITHM_CHOICES), len(SCALE_ALGORITHMS))
        for algorithm in SCALE_ALGORITHMS:
            with self.subTest(algorithm=algorithm.value):
                self.assertTrue(algorithm.label.strip())
                self.assertTrue(algorithm.tooltip.strip())
                self.assertEqual(normalize_scale_algorithm(algorithm.value), algorithm.value)
        self.assertEqual(normalize_scale_algorithm("bogus"), DEFAULT_SCALE_ALGORITHM)
        self.assertEqual(scale_filter("1280", "720", "lanczos"), "scale=1280:720:flags=lanczos")

    def test_float_emulation_matches_exact_dimensions(self) -> None:
        """모든 규격과 해상도 격자에서 float로 재현한 식 결과가 Fraction 계산과 같음"""
        for tier in RESOLUTION_TIERS:
            for width in _SAMPLE_SIDES:
                for height in _SAMPLE_SIDES:
                    with self.subTest(tier=tier.key, width=width, height=height):
                        self.assertEqual(
                            _ffmpeg_emulated_dimensions(width, height, tier),
                            calc_scaled_dimensions(width, height, tier),
                        )


class TestTierDefinitions(unittest.TestCase):
    """규격 경계, 방향 박스, 최대 비트레이트 상수가 기준 정의와 맞는지 검증"""

    def test_boundaries_are_unique_sorted_and_cover_all_tiers(self) -> None:
        """경계 16개가 겹치지 않고 오름차순이며 단변과 장변이 모두 포함됨"""
        values = [boundary.value for boundary in TIER_BOUNDARIES]
        self.assertEqual(len(values), 16)
        self.assertEqual(values, sorted(set(values)))
        self.assertEqual(sum(1 for b in TIER_BOUNDARIES if b.is_long_side), 8)

    def test_box_orientation(self) -> None:
        """가로형은 장변이 너비, 세로형은 장변이 높이"""
        tier = _TIER_BY_KEY["720p"]
        self.assertEqual(tier.box(Orientation.LANDSCAPE), (1280, 720))
        self.assertEqual(tier.box(Orientation.PORTRAIT), (720, 1280))

    def test_max_bitrate_is_hevc60_optimal_times_1_5_rounded_up(self) -> None:
        """최대 비트레이트가 기본 설정 HEVC 60fps 최적값 x 1.5의 100k 단위 올림과 같음"""
        bitrate_model = BitrateModelConfig()
        codec_weights = CodecWeightsConfig()
        for tier in RESOLUTION_TIERS:
            with self.subTest(tier=tier.key):
                optimal = quality_metrics.calc_optimal_bitrate(
                    tier.long_side, tier.short_side, bitrate_model, codec_weights, 60.0, "hevc"
                )
                expected = math.ceil(optimal * 1.5 / 100) * 100
                self.assertEqual(tier.max_bitrate_kbps, expected)

    def test_bufsize_is_twice_max_bitrate(self) -> None:
        """VBV 버퍼 크기가 최대 비트레이트의 2배"""
        for tier in RESOLUTION_TIERS:
            with self.subTest(tier=tier.key):
                self.assertEqual(tier.bufsize_kbps, tier.max_bitrate_kbps * 2)


class TestMaxResolutionBasisGeometry(unittest.TestCase):
    """최대 해상도 기준 세 가지의 상한 크기와 초과 판정을 검증"""

    def test_basis_choices_and_contract_values(self) -> None:
        """기준 세 값이 저장 계약값과 표시 문구로 모두 정의되고 기본값은 짧은 변"""
        self.assertEqual(
            VALID_MAX_RESOLUTION_BASES, ("short_side", "pixel_area", "box")
        )
        self.assertEqual(DEFAULT_MAX_RESOLUTION_BASIS, "short_side")
        self.assertEqual([value for _label, value in MAX_RESOLUTION_BASIS_CHOICES], ["short_side", "pixel_area", "box"])

    def test_ultrawide_source_differs_by_basis(self) -> None:
        """2560x1080은 1080p 상한에서 짧은 변 기준만 줄이지 않고 두 기준은 비율대로 줄임"""
        tier = _TIER_BY_KEY["1080p"]
        self.assertEqual(max_resolution_dimensions(2560, 1080, tier, "short_side"), (2560, 1080))
        self.assertEqual(max_resolution_dimensions(2560, 1080, tier, "pixel_area"), (2216, 932))
        self.assertEqual(max_resolution_dimensions(2560, 1080, tier, "box"), (1920, 808))
        self.assertFalse(exceeds_resolution_limit(2560, 1080, tier, "short_side"))
        self.assertTrue(exceeds_resolution_limit(2560, 1080, tier, "pixel_area"))
        self.assertTrue(exceeds_resolution_limit(2560, 1080, tier, "box"))

    def test_limit_fit_exactly_is_not_exceeded(self) -> None:
        """규격 경계에 정확히 맞는 원본은 4의 배수 내림 손실이 있어도 상한을 넘지 않은 것으로 봄"""
        self.assertFalse(
            exceeds_resolution_limit(854, 480, _TIER_BY_KEY["480p"], "short_side")
        )
        self.assertFalse(
            exceeds_resolution_limit(854, 480, _TIER_BY_KEY["480p"], "pixel_area")
        )
        self.assertFalse(exceeds_resolution_limit(854, 480, _TIER_BY_KEY["480p"], "box"))
        self.assertFalse(
            exceeds_resolution_limit(2560, 1080, _TIER_BY_KEY["1080p"], "short_side")
        )
        self.assertFalse(
            exceeds_resolution_limit(1282, 720, _TIER_BY_KEY["720p"], "short_side")
        )
        self.assertTrue(exceeds_resolution_limit(866, 480, _TIER_BY_KEY["480p"], "box"))
        self.assertTrue(exceeds_resolution_limit(854, 482, _TIER_BY_KEY["480p"], "short_side"))

    def test_default_basis_matches_box_for_16_9(self) -> None:
        """16:9 원본에서는 짧은 변 기준과 박스 기준의 축소 여부가 같음(3840x2160, 1080p)"""
        tier = _TIER_BY_KEY["1080p"]
        for basis in VALID_MAX_RESOLUTION_BASES:
            with self.subTest(basis=basis):
                self.assertEqual(max_resolution_dimensions(3840, 2160, tier, basis), (1920, 1080))

    def test_unknown_basis_raises(self) -> None:
        """모르는 기준 값은 조용히 넘기지 않고 ValueError"""
        with self.assertRaises(ValueError):
            max_resolution_dimensions(1920, 1080, _TIER_BY_KEY["720p"], "bogus")


class TestContinuousDimensions(unittest.TestCase):
    """결정 5 연속 배율 크기의 활성 화면 기준, 4의 배수 내림, 축소 불가 조건을 검증"""

    def test_measured_clips_keep_aspect_and_align(self) -> None:
        """12.25절 실측 표본(3840x2160 r 0.5694, 1920x1080 r 0.638)의 크기를 재현"""
        self.assertEqual(continuous_dimensions(3840, 2160, 0.5694, 0.8, 0.82), (3120, 1752))
        self.assertEqual(continuous_dimensions(1920, 1080, 0.638, 0.8, 0.82), (1672, 940))

    def test_no_scale_at_or_above_one(self) -> None:
        """저화질이 아닌 원본은 배율이 1 이상이라 None"""
        self.assertIsNone(continuous_dimensions(3840, 2160, 1.0495, 0.8, 0.82))
        self.assertIsNone(continuous_dimensions(1920, 1080, 0.8, 0.8, 0.82))

    def test_guard_compares_area_ratio_only(self) -> None:
        """미세 축소 가드는 화소 수 95% 초과만 막고 연속 크기 자체는 비율만 본다"""
        self.assertFalse(is_near_same_size(1920, 1080, 1276, 716))
        size = continuous_dimensions(1920, 1080, 0.411, 0.8, 0.82)
        assert size is not None
        self.assertFalse(is_near_same_size(1920, 1080, *size))


class TestCopyManualTargets(unittest.TestCase):
    """직접 지정 맵 복사가 원본과 독립적이고 빈 폴더 제외 옵션을 따르는지 검증"""

    def test_copy_is_independent_of_source(self) -> None:
        """복사본을 바꿔도 원본의 안쪽 맵이 바뀌지 않음을 검증"""
        source = {"C:/work": {"a.mp4": "720p"}}
        copied = copy_manual_targets(source)
        copied["C:/work"]["a.mp4"] = "keep"
        copied["C:/other"] = {"b.mp4": "480p"}
        self.assertEqual(source, {"C:/work": {"a.mp4": "720p"}})

    def test_empty_folders_are_kept_by_default_and_dropped_on_request(self) -> None:
        """항목이 없는 폴더는 기본으로 유지하고 drop_empty일 때만 제외함을 검증"""
        source = {"C:/work": {"a.mp4": "720p"}, "C:/empty": {}}
        self.assertEqual(copy_manual_targets(source), source)
        self.assertEqual(copy_manual_targets(source, drop_empty=True), {"C:/work": {"a.mp4": "720p"}})


class TestManualTargetValidation(unittest.TestCase):
    """영상별 직접 지정 값 판별이 규격, 축소 안 함, 비트레이트 맞춤, 인코딩 지정, 인코딩 제외를 모두 받는지 검증"""

    def test_valid_values_cover_tiers_and_special_keys(self) -> None:
        for tier in RESOLUTION_TIERS:
            with self.subTest(value=tier.key):
                self.assertTrue(is_valid_manual_target(tier.key))
        for value in (
            KEEP_RESOLUTION_KEY,
            BITRATE_FIT_KEY,
            ENCODE_DESIGNATION_KEY,
            ENCODE_EXCLUDE_KEY,
        ):
            with self.subTest(value=value):
                self.assertTrue(is_valid_manual_target(value))

    def test_unknown_value_is_rejected(self) -> None:
        for value in ("", "encode_exclude", "720", "keep ", "excluded"):
            with self.subTest(value=value):
                self.assertFalse(is_valid_manual_target(value))


if __name__ == "__main__":
    unittest.main()

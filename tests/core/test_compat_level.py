"""호환성 기준(자동 / 레벨 6.2 + 품질값 보정)의 정규화, 레벨 인자, 품질값 보정 계산을 검증하는 단위 테스트"""

import math
import unittest

from src.core.compat_level import (
    COMPAT_LEVEL_AUTO,
    COMPAT_LEVEL_CHOICES,
    COMPAT_LEVEL_L62,
    COMPAT_SIZE_MATCH_TOLERANCE,
    DEFAULT_COMPAT_LEVEL,
    LEVEL_AUTO_VALUE,
    LEVEL_L62_VALUE,
    VALID_COMPAT_LEVELS,
    estimate_l62_quality_offset,
    format_compat_adjustment,
    is_l62,
    is_size_matched,
    level_argument,
    model_size_after_quality,
    next_compat_quality,
    normalize_compat_level,
)
from src.core.quality_target import quality_size_factor


class TestCompatLevelValues(unittest.TestCase):
    """선택지, 정규화, 레벨 인자 값이 정의 표와 일치하는지 검증"""

    def test_choices_and_default(self) -> None:
        """선택지 값이 auto, l62 두 가지이고 기본이 자동인지 검증"""
        self.assertEqual(VALID_COMPAT_LEVELS, ("auto", "l62"))
        self.assertEqual(tuple(value for _label, value in COMPAT_LEVEL_CHOICES), VALID_COMPAT_LEVELS)
        self.assertEqual(DEFAULT_COMPAT_LEVEL, COMPAT_LEVEL_AUTO)
        self.assertEqual(COMPAT_LEVEL_AUTO, "auto")
        self.assertEqual(COMPAT_LEVEL_L62, "l62")

    def test_normalize_falls_back_to_auto(self) -> None:
        """유효한 값은 그대로 두고 모르는 값, 대소문자가 다른 값, 빈 값은 자동으로 바꾸는지 검증"""
        self.assertEqual(normalize_compat_level(COMPAT_LEVEL_L62), COMPAT_LEVEL_L62)
        self.assertEqual(normalize_compat_level(COMPAT_LEVEL_AUTO), COMPAT_LEVEL_AUTO)
        for raw in ("6.2", "L62", "", " level "):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_compat_level(raw), COMPAT_LEVEL_AUTO)

    def test_level_argument_only_explicit_at_l62(self) -> None:
        """자동은 `auto`, 6.2는 `6.2`를 FFmpeg 레벨 값으로 쓰는지 검증"""
        self.assertEqual(level_argument(COMPAT_LEVEL_AUTO), LEVEL_AUTO_VALUE)
        self.assertEqual(level_argument(COMPAT_LEVEL_L62), LEVEL_L62_VALUE)
        self.assertEqual(LEVEL_L62_VALUE, "6.2")
        self.assertFalse(is_l62(COMPAT_LEVEL_AUTO))
        self.assertTrue(is_l62(COMPAT_LEVEL_L62))



class TestCompatQualityOffset(unittest.TestCase):
    """12.25절 크기 비(5.78 x log2)와 허용 오차 판정을 검증"""

    def test_offset_scales_with_size_ratio(self) -> None:
        """같은 크기면 0, 6.2가 자동의 두 배면 기울기(5.78)만큼 오르는지 검증"""
        self.assertTrue(estimate_l62_quality_offset(100.0, 100.0) == 0.0)
        self.assertAlmostEqual(estimate_l62_quality_offset(200.0, 100.0) or 0.0, 5.78)
        self.assertAlmostEqual(estimate_l62_quality_offset(100.0, 200.0) or 0.0, -5.78)

    def test_offset_is_none_without_size(self) -> None:
        """크기가 0 이하이면 비를 알 수 없어 None인지 검증"""
        self.assertIsNone(estimate_l62_quality_offset(0.0, 100.0))
        self.assertIsNone(estimate_l62_quality_offset(100.0, 0.0))
        self.assertIsNone(estimate_l62_quality_offset(-1.0, 100.0))

    def test_size_match_uses_two_percent_tolerance(self) -> None:
        """2% 안쪽은 맞음, 경계 밖과 측정 실패(0 이하)는 맞지 않음으로 판정하는지 검증"""
        self.assertEqual(COMPAT_SIZE_MATCH_TOLERANCE, 0.02)
        self.assertTrue(is_size_matched(101.9, 100.0))
        self.assertTrue(is_size_matched(98.1, 100.0))
        self.assertFalse(is_size_matched(102.1, 100.0))
        self.assertFalse(is_size_matched(97.9, 100.0))
        self.assertFalse(is_size_matched(0.0, 100.0))
        self.assertFalse(is_size_matched(100.0, 0.0))

    def test_next_quality_moves_toward_auto_size(self) -> None:
        """6.2 결과가 크면 품질값을 올리고 작으면 내리며 소수 첫째 자리로 반올림하는지 검증"""
        bigger = next_compat_quality(
            current_quality=22.0, measured_size=130.0, auto_size=100.0,
            quality_min=16.0, quality_max=30.0, integer_scale=False,
        )
        assert bigger is not None
        self.assertAlmostEqual(bigger, round(22.0 + 5.78 * math.log2(1.3), 1))
        self.assertGreater(bigger, 22.0)

        smaller = next_compat_quality(
            current_quality=22.0, measured_size=80.0, auto_size=100.0,
            quality_min=16.0, quality_max=30.0, integer_scale=False,
        )
        assert smaller is not None
        self.assertLess(smaller, 22.0)

    def test_next_quality_respects_range_and_integer_scale(self) -> None:
        """품질값 범위를 넘지 않고 정수 척도 인코더는 정수로 맞추는지 검증"""
        capped = next_compat_quality(
            current_quality=29.4, measured_size=400.0, auto_size=100.0,
            quality_min=16.0, quality_max=30.0, integer_scale=False,
        )
        self.assertEqual(capped, 30.0)
        integer = next_compat_quality(
            current_quality=17.0, measured_size=140.0, auto_size=100.0,
            quality_min=16.0, quality_max=30.0, integer_scale=True,
        )
        assert integer is not None
        self.assertEqual(integer, float(round(integer)))

    def test_next_quality_is_none_when_no_further_step(self) -> None:
        """이미 같은 크기이거나 반올림 뒤 값이 그대로면 None인지 검증"""
        self.assertIsNone(next_compat_quality(
            current_quality=22.0, measured_size=100.0, auto_size=100.0,
            quality_min=16.0, quality_max=30.0, integer_scale=False,
        ))
        self.assertIsNone(next_compat_quality(
            current_quality=22.0, measured_size=100.05, auto_size=100.0,
            quality_min=16.0, quality_max=30.0, integer_scale=False,
        ))
        self.assertIsNone(next_compat_quality(
            current_quality=22.0, measured_size=0.0, auto_size=100.0,
            quality_min=16.0, quality_max=30.0, integer_scale=False,
        ))


class TestCompatFormatting(unittest.TestCase):
    """예상 크기 모델과 결과 사유 줄 문구를 검증"""

    def test_model_size_follows_quality_size_factor(self) -> None:
        """품질값 차이의 용량 계수를 측정 크기에 그대로 곱하는지 검증"""
        self.assertAlmostEqual(model_size_after_quality(1000.0, 0.0, "hevc_nvenc"), 1000.0)
        expected = 1000.0 * quality_size_factor(2.0, encoder="hevc_nvenc")
        self.assertAlmostEqual(model_size_after_quality(1000.0, 2.0, "hevc_nvenc"), expected)
        self.assertLess(model_size_after_quality(1000.0, 2.0, "hevc_nvenc"), 1000.0)

    def test_adjustment_reason_uses_standard_wording(self) -> None:
        """사유 줄이 `호환성 기준 품질값 보정: 이전 -> 새값 (레벨 6.2)` 형식인지 검증"""
        self.assertEqual(
            format_compat_adjustment(22.0, 26.4),
            "호환성 기준 품질값 보정: 22.0 -> 26.4 (레벨 6.2)",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""FFmpeg가 거부하는 원본 색 태그 처리 검증"""

import unittest

from src.core.color_tags import (
    RESET_COLOR_TAGS_FILTER,
    encoder_color_value,
    has_rejected_color_tags,
)


class EncoderColorValueTests(unittest.TestCase):
    """ffprobe 이름을 인코더 옵션 이름으로 바꾸거나 전달 불가 값을 거름"""

    def test_reserved_is_dropped_for_every_flag(self) -> None:
        for flag in ("-color_primaries", "-color_trc", "-colorspace", "-color_range"):
            with self.subTest(flag=flag):
                self.assertEqual(encoder_color_value(flag, "reserved"), "")
                self.assertEqual(encoder_color_value(flag, " Reserved "), "")

    def test_empty_value_stays_empty(self) -> None:
        self.assertEqual(encoder_color_value("-color_trc", ""), "")

    def test_ffprobe_names_are_renamed_to_encoder_option_names(self) -> None:
        self.assertEqual(encoder_color_value("-color_trc", "bt470m"), "gamma22")
        self.assertEqual(encoder_color_value("-color_trc", "bt470bg"), "gamma28")
        self.assertEqual(encoder_color_value("-colorspace", "gbr"), "rgb")

    def test_alias_is_scoped_to_its_flag(self) -> None:
        """같은 이름이라도 다른 옵션에서는 바꾸지 않음(bt470bg는 원색, 색 공간에서 유효)"""
        self.assertEqual(encoder_color_value("-color_primaries", "bt470bg"), "bt470bg")
        self.assertEqual(encoder_color_value("-colorspace", "bt470bg"), "bt470bg")

    def test_valid_values_pass_through(self) -> None:
        self.assertEqual(encoder_color_value("-color_primaries", "bt709"), "bt709")
        self.assertEqual(encoder_color_value("-color_trc", "smpte2084"), "smpte2084")
        self.assertEqual(encoder_color_value("-color_range", "tv"), "tv")


class RejectedColorTagsTests(unittest.TestCase):
    """필터가 거부하는 태그 판정과 재설정 필터"""

    def test_only_reserved_primaries_or_transfer_are_rejected(self) -> None:
        self.assertTrue(has_rejected_color_tags("reserved", "reserved"))
        self.assertTrue(has_rejected_color_tags("bt709", "Reserved"))
        self.assertTrue(has_rejected_color_tags("reserved", ""))
        self.assertFalse(has_rejected_color_tags("bt709", "bt709"))
        self.assertFalse(has_rejected_color_tags("", ""))

    def test_reset_filter_sets_unknown_for_primaries_and_transfer_only(self) -> None:
        self.assertEqual(RESET_COLOR_TAGS_FILTER, "setparams=color_primaries=unknown:color_trc=unknown")


if __name__ == "__main__":
    unittest.main(verbosity=2)

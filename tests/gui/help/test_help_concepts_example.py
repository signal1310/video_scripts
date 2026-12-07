"""판정 원리 예시 표본 영상과 비트레이트 배율 도우미 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.config import ClassifierConfig
from src.core.evaluation.quality_metrics import REFERENCE_ENCODE_FPS, REFERENCE_ENCODE_HEIGHT, REFERENCE_ENCODE_WIDTH
from src.gui.help.help_concepts_example import (
    EXAMPLE_AUD_KBPS,
    EXAMPLE_DURATION_MIN,
    EXAMPLE_FPS,
    EXAMPLE_HEIGHT,
    EXAMPLE_KEYFRAME_SEC,
    EXAMPLE_WIDTH,
    area_factor,
    cap_label,
    example_video,
    fps_factor,
    workload_ratio,
)

_APP = QApplication.instance() or QApplication([])


class HelpConceptsExampleTests(unittest.TestCase):
    """표본 영상과 배율 도우미가 코어 모델과 같은 값을 내는지 검증"""

    def test_example_video_matches_the_declared_constants(self) -> None:
        """표본 영상이 예시 상수 그대로의 해상도, 길이, 코덱을 갖는지 검증"""
        video = example_video(ClassifierConfig())
        self.assertEqual((video.width, video.height), (EXAMPLE_WIDTH, EXAMPLE_HEIGHT))
        self.assertEqual(video.fps, EXAMPLE_FPS)
        self.assertEqual(video.aud_kbps, EXAMPLE_AUD_KBPS)
        self.assertEqual(video.duration, EXAMPLE_DURATION_MIN * 60.0)
        self.assertEqual(video.keyframe_interval, EXAMPLE_KEYFRAME_SEC)
        self.assertEqual(video.codec, "h264")

    def test_area_factor_scales_with_the_area_exponent(self) -> None:
        """면적 배수가 기준 영상에서 1.0이고 2배 면적에서 지수를 따르는지 검증"""
        bm = ClassifierConfig().bitrate_model
        self.assertAlmostEqual(area_factor(bm, bm.base_width, bm.base_height), 1.0)
        doubled = area_factor(bm, bm.base_width * 2, bm.base_height)
        self.assertAlmostEqual(doubled, 2.0**bm.area_scaling_exponent)

    def test_fps_factor_ignores_the_hysteresis_band(self) -> None:
        """기준 영상의 FPS 근처는 1.0이고 크게 넘으면 지수를 따르는지 검증"""
        bm = ClassifierConfig().bitrate_model
        self.assertEqual(fps_factor(bm, bm.base_fps), 1.0)
        self.assertAlmostEqual(
            fps_factor(bm, bm.base_fps * 2.0), 2.0**bm.fps_scaling_exponent
        )

    def test_workload_ratio_uses_the_reference_geometry(self) -> None:
        """1080p 30fps 기준 영상의 작업량 배수가 1.0인지 검증"""
        ratio = workload_ratio(
            REFERENCE_ENCODE_WIDTH, REFERENCE_ENCODE_HEIGHT, REFERENCE_ENCODE_FPS
        )
        self.assertAlmostEqual(ratio, 1.0)

    def test_cap_label_picks_the_smaller_cap(self) -> None:
        """레벨 상한이 없거나 더 작을 때와 최대 비트레이트가 더 작을 때를 구분하는지 검증"""
        self.assertEqual(cap_label(None, 12000), "레벨 상한")
        self.assertEqual(cap_label(20000, 12000), "레벨 상한")
        self.assertEqual(cap_label(9000, 12000), "최대 비트레이트 상한")
        self.assertEqual(cap_label(9000, None), "최대 비트레이트 상한")


if __name__ == "__main__":
    unittest.main(verbosity=2)

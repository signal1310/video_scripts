"""판정 원리 6 ~ 9절 판정 순서, 축소 판정, 화질 분석, 내부 기준값 절 HTML 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.analysis.frame_scan import BLACK_LUMA_THRESHOLD
from src.core.config import ClassifierConfig
from src.core.quality_target import (
    expected_output_kbps_for_quality,
    format_cq_value,
    protect_cq_upper_bound,
)
from src.gui.help.help_concepts_rules import (
    downscale_html,
    frame_analysis_html,
    internal_thresholds_html,
    order_html,
)
from src.gui.settings.base_bitrate_unit import base_target_display_kbps
from src.gui.styles.palettes import LIGHT_PALETTE

_APP = QApplication.instance() or QApplication([])


class HelpConceptsRulesTests(unittest.TestCase):
    """네 절이 앵커, 현재 설정값, 코어 상수를 반영하는지 검증"""

    def test_order_html_shows_the_protect_limit(self) -> None:
        """6절이 앵커와 연속 규칙 보호 품질값 상한을 보여 주는지 검증"""
        cfg = ClassifierConfig()
        html = order_html(cfg)
        self.assertIn('<a name="order"></a><h3>6. 한 영상이 판정되는 순서</h3>', html)
        for baseline in (22.0, 36.0):
            with self.subTest(baseline=baseline):
                cfg.encode.baseline_cq = baseline
                updated = order_html(cfg)
                limit = format_cq_value(protect_cq_upper_bound(baseline))
                self.assertIn(f"상한은 {limit}입니다", updated)
        self.assertIn("상한은 40.0입니다", updated)

    def test_order_html_active_area_item_is_terse(self) -> None:
        """6절 활성 화면 항목이 이웃 항목과 같은 간결한 끝맺음인지 검증"""
        html = order_html(ClassifierConfig())
        expected = (
            "<li><b>활성 화면</b>: 화면 여백을 뺀 크기로 기준 비트레이트를 다시 계산. "
            "전역 잘라내기가 꺼져 있으면 자동 감지 영역과 VR 보호 영상은 자르지 않고, "
            "사용자 지정 활성 화면은 설정과 무관하게 적용</li>"
        )
        self.assertIn(expected, html)
        self.assertNotIn("다시 계산합니다", html)
        self.assertNotIn("그 영역을 씁니다", html)

    def test_downscale_html_names_the_resolution_bases(self) -> None:
        """7절이 앵커와 세 가지 최대 해상도 기준의 예시 크기를 보여 주는지 검증"""
        html = downscale_html()
        self.assertIn('<a name="downscale"></a><h3>7. 최대 해상도 축소 인코딩 판정</h3>', html)
        self.assertIn("짧은 변이면", html)
        self.assertIn("전체 픽셀 수면", html)
        self.assertIn("가로 / 세로 한도면", html)

    def test_frame_analysis_html_reflects_the_encode_settings(self) -> None:
        """8절이 앵커와 현재 축소 후보 기준, 자동 적용 상태를 보여 주는지 검증"""
        cfg = ClassifierConfig()
        html = frame_analysis_html(LIGHT_PALETTE, cfg)
        self.assertIn('<a name="frame-analysis"></a><h3>8. 화질 분석', html)
        self.assertIn(f"SSIM {cfg.encode.roundtrip_ssim_threshold:.3f} 이상", html)
        self.assertIn("화질 분석 축소 후보 자동 적용: ", html)

    def test_internal_thresholds_html_names_the_output_bitrate_pair(self) -> None:
        """9절 끝 문단이 예상 출력 비트레이트와 목표 비트레이트를 함수 값으로 보여 주는지 검증"""
        cfg = ClassifierConfig()
        codec = cfg.encode.encode_codec
        base_target = cfg.bitrate_model.base_target_kbps
        html = internal_thresholds_html(LIGHT_PALETTE, cfg)
        expected_kbps = round(
            expected_output_kbps_for_quality(cfg.encode.baseline_cq, codec, base_target)
        )
        self.assertIn("<b>예상 출력 비트레이트</b>", html)
        self.assertIn(
            "기준 영상 구역의 해상도와 FPS(1280x720, 30fps)를 지닌 기준 영상", html
        )
        self.assertIn(f"<b>{expected_kbps:,} kbps</b>", html)
        self.assertIn(f"<b>{base_target:,} kbps</b>", html)
        # - 기준 영상 구역의 해상도와 FPS를 바꾸면 문구의 기준 영상도 그 값으로 바뀌는지 확인
        cfg.bitrate_model.base_width = 1920
        cfg.bitrate_model.base_height = 1080
        cfg.bitrate_model.base_fps = 60.0
        resized = internal_thresholds_html(LIGHT_PALETTE, cfg)
        self.assertIn(
            "기준 영상 구역의 해상도와 FPS(1920x1080, 60fps)를 지닌 기준 영상", resized
        )
        # - 목표 비트레이트를 바꾸면 표시도 그 값에서 다시 계산되는지 확인
        cfg.bitrate_model.base_target_kbps = 1600
        other = internal_thresholds_html(LIGHT_PALETTE, cfg)
        other_kbps = round(
            expected_output_kbps_for_quality(
                cfg.encode.baseline_cq, codec, cfg.bitrate_model.base_target_kbps
            )
        )
        self.assertIn(f"<b>{other_kbps:,} kbps</b>", other)
        self.assertIn("<b>1,600 kbps</b>", other)
        cfg.bitrate_model.base_codec = "hevc_vp9"
        converted = internal_thresholds_html(LIGHT_PALETTE, cfg)
        self.assertIn(
            f"출발점인 <b>목표 비트레이트</b>는 "
            f"<b>{base_target_display_kbps(cfg):,} kbps</b>입니다",
            converted,
        )

    def test_internal_thresholds_html_reads_core_constants(self) -> None:
        """9절이 앵커와 코어 상수, 현재 화질 기준값을 보여 주는지 검증"""
        cfg = ClassifierConfig()
        html = internal_thresholds_html(LIGHT_PALETTE, cfg)
        self.assertIn('<a name="internal-thresholds"></a><h3>9. 내부 고정 기준값 안내</h3>', html)
        self.assertIn(f"평균 휘도 {BLACK_LUMA_THRESHOLD} 미만", html)
        self.assertIn(f"현재 화질 기준값은 <b>{format_cq_value(cfg.encode.baseline_cq)}</b>", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)

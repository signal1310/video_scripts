"""판정 원리 3 ~ 5절 용량, 절약, 예상 시간 절 HTML 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.config import ClassifierConfig
from src.core.evaluation.evaluator import VideoEvaluator
from src.gui.help.help_blocks import render_styles
from src.gui.help.help_concepts_cost import savings_html, size_html, time_html
from src.gui.help.help_concepts_example import example_video
from src.gui.styles.palettes import LIGHT_PALETTE

_APP = QApplication.instance() or QApplication([])


class HelpConceptsCostTests(unittest.TestCase):
    """세 절이 앵커, 현재 설정값, 평가 엔진 결과를 반영하는지 검증"""

    def test_size_html_reports_the_evaluation_estimate(self) -> None:
        """3절이 앵커와 판정 예상 용량, 절약 값을 평가 결과와 함께 보여 주는지 검증"""
        cfg = ClassifierConfig()
        evaluation = VideoEvaluator.evaluate_video(example_video(cfg), cfg)
        html = size_html(LIGHT_PALETTE, cfg)
        self.assertIn('<a name="size"></a><h3>3. 예상 용량', html)
        self.assertIn(f"판정 예상 용량 = <b>{evaluation.expected_after_mb:,.1f} MB</b>", html)
        self.assertIn(f"절약 ΔS = <b>{evaluation.expected_delta_mb:,.1f} MB</b>", html)

    def test_savings_html_shows_the_selected_basis(self) -> None:
        """4절이 앵커와 선택한 분당 절약 기준 이름을 보여 주는지 검증"""
        html = savings_html(LIGHT_PALETTE, ClassifierConfig())
        self.assertIn('<a name="savings"></a><h3>4. 분당 절약', html)
        self.assertIn("현재 선택은 <b>재생 시간 기준</b>", html)

    def test_time_html_uses_the_encode_speed_factor(self) -> None:
        """5절이 앵커와 설정 배속에서 계산한 예상 시간을 보여 주는지 검증"""
        cfg = ClassifierConfig()
        html = time_html(LIGHT_PALETTE, cfg)
        self.assertIn('<a name="time"></a><h3>5. 예상 시간', html)
        self.assertIn(f"기준 배속({cfg.encode.encode_speed_factor:.1f}배속)", html)

    def test_palette_styles_are_not_part_of_the_section(self) -> None:
        """절 조각이 공통 스타일 블록을 스스로 붙이지 않는지 검증"""
        html = size_html(LIGHT_PALETTE, ClassifierConfig())
        self.assertNotIn(render_styles(LIGHT_PALETTE), html)


if __name__ == "__main__":
    unittest.main(verbosity=2)

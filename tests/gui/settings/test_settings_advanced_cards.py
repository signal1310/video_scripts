"""고급 설정 카드: 카드 구성과 최대 해상도 기준 선택지 툴팁 검증"""

import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QComboBox

from src.core.resolution_tiers import MAX_RESOLUTION_BASIS_CHOICES
from src.gui.settings.setting_row import SettingRow
from src.gui.settings.settings_advanced_cards import (
    MAX_RESOLUTION_BASIS_TOOLTIPS,
    build_bitrate_base_card,
    build_codecs_card,
    build_console_card,
    build_criteria_margin_card,
    build_display_format_card,
    build_frame_threshold_card,
    build_max_resolution_basis_card,
    build_scale_algorithm_card,
    build_scaling_card,
)
from src.gui.settings.settings_group_card import SettingsGroupCard

_APP = QApplication.instance() or QApplication([])

_BASIS_KEY: str = "analysis.encode.max_resolution_basis"
_CARD_BUILDERS: tuple[Callable[[dict[str, SettingRow]], SettingsGroupCard], ...] = (
    build_display_format_card,
    build_scale_algorithm_card,
    build_max_resolution_basis_card,
    build_frame_threshold_card,
    build_bitrate_base_card,
    build_console_card,
    build_criteria_margin_card,
    build_codecs_card,
    build_scaling_card,
)


class AdvancedCardsTests(unittest.TestCase):
    """고급 설정 카드 빌더가 행을 등록하며 카드를 만드는지 검증"""

    def test_every_card_builder_registers_rows(self) -> None:
        """모든 카드 빌더가 카드와 설정 행을 만드는지 검증"""
        for builder in _CARD_BUILDERS:
            with self.subTest(builder=builder.__name__):
                rows: dict[str, SettingRow] = {}
                card = builder(rows)
                self.addCleanup(card.deleteLater)
                self.assertTrue(rows)


class MaxResolutionBasisCardTests(unittest.TestCase):
    """최대 해상도 기준 선택지마다 결과 크기 예시 툴팁이 붙는지 검증"""

    def setUp(self) -> None:
        self.rows: dict[str, SettingRow] = {}
        self.card = build_max_resolution_basis_card(self.rows)
        self.addCleanup(self.card.deleteLater)

    def test_each_choice_carries_its_example_tooltip(self) -> None:
        """선택지 항목마다 기준별 2560x1080 예시 툴팁이 설정되는지 검증"""
        combo = self.rows[_BASIS_KEY].value_widget
        self.assertIsInstance(combo, QComboBox)
        assert isinstance(combo, QComboBox)
        self.assertEqual(combo.count(), len(MAX_RESOLUTION_BASIS_CHOICES))
        for index, (_label, value) in enumerate(MAX_RESOLUTION_BASIS_CHOICES):
            with self.subTest(value=value):
                tip = combo.itemData(index, Qt.ItemDataRole.ToolTipRole)
                self.assertEqual(tip, MAX_RESOLUTION_BASIS_TOOLTIPS[value])

    def test_tooltips_state_the_computed_sizes(self) -> None:
        """툴팁이 1080p 상한에서 2560x1080 영상의 기준별 결과 크기를 적는지 검증"""
        joined = " ".join(MAX_RESOLUTION_BASIS_TOOLTIPS.values())
        for size in ("2216x932", "1920x808", "2560x1080"):
            with self.subTest(size=size):
                self.assertIn(size, joined)


class TenBitSdrMarginCardTests(unittest.TestCase):
    """10비트 SDR 과화질 여유 설정 설명이 인코더별 출력 비트 깊이를 정확히 적는지 검증"""

    _ROW_KEY: str = "analysis.thresholds.ten_bit_sdr_over_margin"

    def setUp(self) -> None:
        self.rows: dict[str, SettingRow] = {}
        self.card = build_criteria_margin_card(self.rows)
        self.addCleanup(self.card.deleteLater)

    def test_description_states_output_bit_depth_per_codec(self) -> None:
        """설명이 H.264만 8비트로 내리고 HEVC, AV1은 10비트를 유지한다고 적는지 검증"""
        desc = self.rows[self._ROW_KEY].desc
        self.assertIn("H.264", desc)
        self.assertIn("HEVC", desc)
        self.assertIn("AV1", desc)
        self.assertIn("10비트를 그대로 유지", desc)

    def test_description_drops_the_blanket_eight_bit_downscale_claim(self) -> None:
        """설명이 모든 인코더가 8비트로 줄어든다고 단정하는 예전 문구를 쓰지 않는지 검증"""
        desc = self.rows[self._ROW_KEY].desc
        self.assertNotIn("색 경계가 뭉개질 수 있어", desc)
        self.assertNotIn("비-HDR 10비트 영상은 8비트로 줄일 때", desc)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""고급 설정 카드: 카드 구성과 최대 해상도 기준 선택지 툴팁 검증"""

import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QComboBox

from src.core.config import DEFAULT_ENCODE_CODEC
from src.core.quality_target import BASELINE_CQ_MAX, BASELINE_CQ_MIN
from src.core.resolution_tiers import MAX_RESOLUTION_BASIS_CHOICES
from src.gui.settings.baseline_bitrate_link import (
    BASELINE_CQ_ROW_KEY,
    EXPECTED_BITRATE_ROW_KEY,
    QUALITY_STEP,
    bitrate_range_for_encoder,
)
from src.gui.settings.collapsible_section import CollapsibleSection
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


class BitrateBaseCardTests(unittest.TestCase):
    """비트레이트 기준점 카드의 예상 출력 비트레이트 행과 고급 기준 구역 검증"""

    def setUp(self) -> None:
        self.rows: dict[str, SettingRow] = {}
        self.card = build_bitrate_base_card(self.rows)
        self.addCleanup(self.card.deleteLater)

    def test_expected_bitrate_row_is_registered_next_to_the_quality_row(self) -> None:
        """화질 기준값 바로 다음에 예상 출력 비트레이트 표시 행이 붙는지 검증"""
        self.assertIn(BASELINE_CQ_ROW_KEY, self.rows)
        self.assertIn(EXPECTED_BITRATE_ROW_KEY, self.rows)
        row = self.rows[EXPECTED_BITRATE_ROW_KEY]
        self.assertEqual(row.title, "예상 출력 비트레이트")
        # - 기준 영상이 고급 기준의 해상도와 FPS를 따르고 그 값을 그대로 보여 준다는 근거를 설명
        self.assertIn("고급 기준의 기준 영상(1280x720, 30fps)", row.desc)
        self.assertIn("화질 기준값", row.desc)
        # - 기준 목표 비트레이트에서 환산한다는 근거를 설명
        self.assertIn("기준 목표 비트레이트", row.desc)
        # - 저장 키가 없는 표시 행이라 툴팁에도 설정 키를 넣지 않음
        self.assertNotIn("설정 키", row.toolTip())

    def test_expected_bitrate_desc_states_the_reference_and_the_encoder_range(self) -> None:
        """설명이 기준 영상 대표값, 화질 기준값 범위, 현재 인코더의 허용 범위를 밝히는지 검증

        - 비트레이트는 영상 내용에 따라 달라지는 대표값임을 알림
        - 화질 기준값 범위 때문에 허용 범위가 인코더마다 달라짐을 알림
        - 지금 목표 인코딩 방식의 범위를 숫자로 보여 줌
        """
        desc = self.rows[EXPECTED_BITRATE_ROW_KEY].desc
        low, high = bitrate_range_for_encoder(DEFAULT_ENCODE_CODEC)
        self.assertIn("대표값이라 실제 비트레이트는 영상 내용에 따라 달라집니다", desc)
        self.assertIn(f"{BASELINE_CQ_MIN}~{BASELINE_CQ_MAX} 범위", desc)
        self.assertIn("인코더마다 다르며", desc)
        self.assertIn(f"{low:,}~{high:,} kbps", desc)
        self.assertIn("HEVC (NVENC GPU, 기본)", desc)

    def test_expected_bitrate_desc_states_the_arrow_follows_the_quality_grid(self) -> None:
        """설명이 화살표, 휠, 방향키 증감이 화질 기준값 눈금을 따르고 kbps 고정 단위가 아님을 밝히는지 검증"""
        desc = self.rows[EXPECTED_BITRATE_ROW_KEY].desc
        self.assertIn(
            f"화살표, 휠, 방향키로 조절하면 화질 기준값 눈금({QUALITY_STEP:g} 단위)만큼 함께 움직입니다",
            desc,
        )
        self.assertNotIn("100 kbps", desc)

    def test_basis_rows_are_inside_a_collapsed_section(self) -> None:
        """기준점 네 값이 기본으로 접힌 고급 기준 구역 안에 있고 부제를 두지 않는지 검증"""
        section = self.card.findChild(CollapsibleSection)
        assert section is not None
        self.assertEqual(section.lbl_title.text(), "고급 기준")
        self.assertFalse(section.is_expanded())
        # - TERMINOLOGY.md에 없는 부제("(모델 출발점)")는 두지 않음
        self.assertFalse(hasattr(section, "lbl_sub"))
        for key in (
            "analysis.bitrate_model.base_target_kbps",
            "analysis.bitrate_model.base_width",
            "analysis.bitrate_model.base_height",
            "analysis.bitrate_model.base_fps",
        ):
            with self.subTest(key=key):
                self.assertTrue(section.isAncestorOf(self.rows[key]))

    def test_basis_descriptions_state_what_changing_them_does(self) -> None:
        """기준점 설명이 저화질 보호 판정과 모델 기준이라는 뜻, 값에 따라 판정이 달라진다는 뜻을 적는지 검증"""
        target = self.rows["analysis.bitrate_model.base_target_kbps"].desc
        self.assertIn("저화질 보호 판정", target)
        self.assertIn("올리면 최적 비트레이트가 커져 저화질 보호 대상이 늘고 내리면 줄어듭니다", target)
        # - 해상도 규격별 최대 비트레이트 상한은 이 값과 따로 움직이는 고정값임을 밝힘
        self.assertIn(
            "해상도 규격별 최대 비트레이트 상한은 기본 기준으로 계산한 고정값이라 이 값을 따르지 않습니다",
            target,
        )
        # - 기준 영상은 고정 문구 대신 설정값을 담아 보여 줌
        self.assertIn("고급 기준의 기준 해상도와 FPS(1280x720, 30fps)", target)
        self.assertNotIn("기본 720p 30fps", target)
        for key in (
            "analysis.bitrate_model.base_width",
            "analysis.bitrate_model.base_height",
            "analysis.bitrate_model.base_fps",
        ):
            with self.subTest(key=key):
                self.assertIn("바꾸면", self.rows[key].desc)

    def test_base_codec_row_is_a_combo_with_the_four_codec_labels(self) -> None:
        """기준 코덱 행이 코덱 가중치 카드와 같은 네 선택지를 가진 콤보인지 검증"""
        key = "analysis.bitrate_model.base_codec"
        self.assertIn(key, self.rows)
        combo = self.rows[key].value_widget
        self.assertIsInstance(combo, QComboBox)
        assert isinstance(combo, QComboBox)
        labels = [combo.itemText(i) for i in range(combo.count())]
        values = [combo.itemData(i) for i in range(combo.count())]
        self.assertEqual(labels, ["AV1", "HEVC / VP9", "H.264", "구형 코덱"])
        self.assertEqual(values, ["av1", "hevc_vp9", "h264", "legacy"])
        # - 행의 기준 기본값은 h264이며 값 주입은 설정 대화상자가 함
        self.assertEqual(self.rows[key].default_val, "h264")

    def test_base_codec_row_lives_inside_the_basis_section_with_a_plain_language_desc(self) -> None:
        """기준 코덱 행이 접힌 구역 안에 있고 판정과 저장 값이 바뀌지 않는다고 적는지 검증"""
        key = "analysis.bitrate_model.base_codec"
        section = self.card.findChild(CollapsibleSection)
        assert section is not None
        self.assertTrue(section.isAncestorOf(self.rows[key]))
        self.assertEqual(self.rows[key].title, "코덱")
        desc = self.rows[key].desc
        self.assertIn("목표 비트레이트를 이 코덱 단위로 보여 줄 뿐", desc)
        self.assertIn("저장되는 값은 바뀌지 않습니다", desc)
        self.assertNotIn("고급 기준", desc)


if __name__ == "__main__":
    unittest.main(verbosity=2)

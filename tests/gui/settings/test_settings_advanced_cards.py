"""고급 설정 카드: 카드 구성과 최대 해상도 기준 선택지 툴팁 검증"""

import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox

from src.core.config import DEFAULT_ENCODE_CODEC, CodecWeightsConfig
from src.core.quality_target import BASELINE_CQ_MAX, BASELINE_CQ_MIN
from src.core.resolution_tiers import MAX_RESOLUTION_BASIS_CHOICES
from src.gui.settings.base_bitrate_unit import BaseReferenceSummary
from src.gui.settings.baseline_bitrate_link import (
    BASE_CODEC_ROW_KEY,
    BASE_FPS_ROW_KEY,
    BASE_HEIGHT_ROW_KEY,
    BASE_TARGET_KBPS_ROW_KEY,
    BASE_WIDTH_ROW_KEY,
    BASELINE_CQ_ROW_KEY,
    EXPECTED_BITRATE_ROW_KEY,
    QUALITY_STEP,
    bitrate_range_for_encoder,
)
from src.gui.settings.bitrate_explainer import IntentGuide
from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.resolution_pair_editor import ResolutionSettingRow
from src.gui.settings.setting_row import SettingRow
from src.gui.settings.settings_advanced_cards import (
    MAX_RESOLUTION_BASIS_TOOLTIPS,
    REFERENCE_SECTION_TOOLTIP,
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
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox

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
    """비트레이트 기준점 카드의 예상 출력 비트레이트 행과 기준 영상 구역 검증"""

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
        # - 기준 영상이 기준 영상 구역의 해상도와 FPS를 따르고 그 값을 그대로 보여 준다는 근거를 설명
        self.assertIn("기준 영상(1280x720, 30fps)", row.desc)
        self.assertIn("화질 기준값", row.desc)
        # - 목표 비트레이트에서 환산한다는 근거를 설명
        self.assertIn("목표 비트레이트", row.desc)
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

    def test_basis_rows_are_inside_a_collapsed_reference_section(self) -> None:
        """기준 영상 값이 기본으로 접힌 기준 영상 구역 안에 있고 부제를 두지 않는지 검증"""
        section = self.card.findChild(CollapsibleSection)
        assert section is not None
        self.assertEqual(section.lbl_title.text(), "기준 영상")
        # - 구역은 접힌 채 시작하고, 접힌 헤더 줄에 구역 내용 요약을 그대로 보여 줌
        self.assertFalse(section.is_expanded())
        self.assertIsNotNone(section.lbl_summary)
        # - TERMINOLOGY.md에 없는 부제는 두지 않음
        self.assertFalse(hasattr(section, "lbl_sub"))
        for key in (
            BASE_CODEC_ROW_KEY,
            BASE_WIDTH_ROW_KEY,
            BASE_HEIGHT_ROW_KEY,
            BASE_FPS_ROW_KEY,
            BASE_TARGET_KBPS_ROW_KEY,
        ):
            with self.subTest(key=key):
                self.assertTrue(section.isAncestorOf(self.rows[key]))

    def test_reference_section_header_explains_the_term(self) -> None:
        """접힌 구역 헤더 툴팁이 기준 영상의 뜻을 존댓말로 풀어 쓰는지 검증"""
        section = self.card.findChild(CollapsibleSection)
        assert section is not None
        tooltip = section.header.toolTip()
        self.assertEqual(tooltip, REFERENCE_SECTION_TOOLTIP)
        # - 표준어 `기준 영상`을 그대로 쓰고, 인코딩 결과물이 아닌 판정 기준값임을 밝힘
        self.assertIn("기준 영상", tooltip)
        self.assertIn("인코딩 결과물이 아니라", tooltip)
        self.assertIn("판단합니다", tooltip)

    def test_intent_target_button_expands_the_collapsed_section_before_focus(self) -> None:
        """목표 비트레이트로 이동 버튼이 접힌 구역을 펼친 뒤 목표 비트레이트 입력칸에 포커스를 주는지 검증"""
        from PyQt6.QtWidgets import QVBoxLayout, QWidget

        section = self.card.findChild(CollapsibleSection)
        intent = self.card.findChild(IntentGuide)
        assert section is not None
        assert intent is not None
        # - 포커스는 보이는 위젯에만 갈 수 있으므로 카드를 화면에 올린 뒤 누름
        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QVBoxLayout(host)
        layout.addWidget(self.card)
        host.resize(520, 1200)
        host.show()
        _APP.processEvents()
        self.assertFalse(section.is_expanded())
        intent.row_target.btn_action.click()
        _APP.processEvents()
        self.assertTrue(section.is_expanded())
        focused = QApplication.focusWidget()
        self.assertIsNotNone(focused)
        assert focused is not None
        # - 목표 비트레이트 행의 화면 입력칸은 코덱 단위 스핀을 감싼 편집 위젯이라 그 안쪽에 포커스가 감
        self.assertTrue(intent._target_editor.isAncestorOf(focused))

    def test_basis_descriptions_state_what_changing_them_does(self) -> None:
        """설명이 저화질 보호 판정과 모델 기준이라는 뜻, 값에 따라 판정이 달라진다는 뜻을 적는지 검증"""
        target = self.rows[BASE_TARGET_KBPS_ROW_KEY].desc
        self.assertIn("저화질 보호 판정", target)
        self.assertIn("올리면 최적 비트레이트가 커져 저화질 보호 대상이 늘고 내리면 줄어듭니다", target)
        # - 해상도 규격별 최대 비트레이트 상한은 이 값과 따로 움직이는 고정값임을 밝힘
        self.assertIn(
            "해상도 규격별 최대 비트레이트 상한은 기본 기준으로 계산한 고정값이라 이 값을 따르지 않습니다",
            target,
        )
        # - 기준 영상은 고정 문구 대신 설정값을 담아 보여 줌
        self.assertIn("기준 영상(1280x720, 30fps)", target)
        self.assertNotIn("기본 720p 30fps", target)
        for key in (BASE_WIDTH_ROW_KEY, BASE_HEIGHT_ROW_KEY, BASE_FPS_ROW_KEY):
            with self.subTest(key=key):
                self.assertIn("바꾸면", self.rows[key].desc)

    def test_reference_section_keeps_the_codec_resolution_fps_target_order(self) -> None:
        """구역 안 행 순서가 코덱, 해상도, FPS, 목표 비트레이트이고 제목에 기준을 쓰지 않는지 검증"""
        rows_in_order = [
            self.rows[key]
            for key in (
                BASE_CODEC_ROW_KEY,
                BASE_WIDTH_ROW_KEY,
                BASE_FPS_ROW_KEY,
                BASE_TARGET_KBPS_ROW_KEY,
            )
        ]
        self.assertEqual(
            [row.title for row in rows_in_order],
            ["코덱", "해상도", "FPS", "목표 비트레이트"],
        )
        for row in rows_in_order:
            with self.subTest(title=row.title):
                self.assertNotIn("기준", row.title)

    def test_resolution_row_pairs_two_spins_on_one_visual_line(self) -> None:
        """해상도 행이 너비와 높이 두 스핀을 한 복합 입력으로 묶는지 검증"""
        row = self.rows[BASE_WIDTH_ROW_KEY]
        self.assertIsInstance(row, ResolutionSettingRow)
        assert isinstance(row, ResolutionSettingRow)
        self.assertEqual(row.title, "해상도")
        self.assertEqual(row.value_widget, row.width_spin)
        # - 저장 키는 기존 두 값 그대로이고 높이는 화면에 넣지 않는 캐리어 행이 담당
        carry = self.rows[BASE_HEIGHT_ROW_KEY]
        self.assertEqual(carry.key, BASE_HEIGHT_ROW_KEY)
        self.assertTrue(carry.isHidden())
        self.assertEqual(carry.value_widget, row.height_spin)

    def test_reference_section_summary_states_the_defaults(self) -> None:
        """요약이 기본 기준 영상의 코덱, 해상도, FPS, 화질 기준값과 kbps를 한 문장으로 담는지 검증"""
        section = self.card.findChild(CollapsibleSection)
        assert section is not None
        label = section.lbl_summary
        assert label is not None
        self.assertEqual(
            label.text(),
            "H.264 1280x720, 30fps, 화질 기준값 22.0에서 1,500 kbps",
        )
        self.assertEqual(label.toolTip(), label.text())

    def test_reference_section_summary_follows_a_value_change(self) -> None:
        """구역 안 값이 바뀌면 요약 문장도 그 값과 코덱 가중치로 다시 만들어지는지 검증"""
        section = self.card.findChild(CollapsibleSection)
        assert section is not None
        summary = BaseReferenceSummary(
            section, self.rows, codec_weights_provider=CodecWeightsConfig
        )
        self.addCleanup(summary.deleteLater)
        label = section.lbl_summary
        assert label is not None

        resolution = self.rows[BASE_WIDTH_ROW_KEY]
        assert isinstance(resolution, ResolutionSettingRow)
        resolution.width_spin.setValue(1920)
        resolution.height_spin.setValue(1080)
        fps_spin = self.rows[BASE_FPS_ROW_KEY].value_widget
        assert isinstance(fps_spin, QDoubleSpinBox)
        fps_spin.setValue(60)
        kbps_spin = self.rows[BASE_TARGET_KBPS_ROW_KEY].value_widget
        assert isinstance(kbps_spin, CustomIntegerSpinBox)
        kbps_spin.setValue(3000)
        self.assertEqual(
            label.text(),
            "H.264 1920x1080, 60fps, 화질 기준값 22.0에서 3,000 kbps",
        )

        combo = self.rows[BASE_CODEC_ROW_KEY].value_widget
        assert isinstance(combo, QComboBox)
        combo.setCurrentIndex(combo.findData("hevc_vp9"))
        # - HEVC / VP9 가중치 0.80을 곱한 값을 코덱 단위 kbps로 보여 줌
        self.assertEqual(
            label.text(),
            "HEVC / VP9 1920x1080, 60fps, 화질 기준값 22.0에서 2,400 kbps",
        )

    def test_base_codec_row_is_a_combo_with_the_four_codec_labels(self) -> None:
        """기준 코덱 행이 코덱 가중치 카드와 같은 네 선택지를 가진 콤보인지 검증"""
        key = BASE_CODEC_ROW_KEY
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
        """기준 코덱 행이 기준 영상 구역 안에 있고 판정과 저장 값이 바뀌지 않는다고 적는지 검증"""
        key = BASE_CODEC_ROW_KEY
        section = self.card.findChild(CollapsibleSection)
        assert section is not None
        self.assertTrue(section.isAncestorOf(self.rows[key]))
        self.assertEqual(self.rows[key].title, "코덱")
        desc = self.rows[key].desc
        self.assertIn("목표 비트레이트를 이 코덱 단위로 보여 줄 뿐", desc)
        self.assertIn("저장되는 값은 바뀌지 않습니다", desc)
        self.assertNotIn("고급 기준", desc)


class BitrateRowChipTests(unittest.TestCase):
    """품질 행 단위 칩이 행 입력칸과 같은 높이에 서는지 검증"""

    def setUp(self) -> None:
        from PyQt6.QtWidgets import QVBoxLayout, QWidget

        self.rows: dict[str, SettingRow] = {}
        self.card = build_bitrate_base_card(self.rows)
        self.addCleanup(self.card.deleteLater)
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        layout = QVBoxLayout(self.host)
        layout.addWidget(self.card)
        layout.addStretch(1)
        self.host.resize(520, 1400)
        self.host.show()
        _APP.processEvents()
        section = self.card.findChild(CollapsibleSection)
        assert section is not None
        section.set_expanded(True)
        _APP.processEvents()

    def test_chips_are_vertically_centered_against_the_row_editor(self) -> None:
        """세 품질 행의 칩 세로 중심이 그 행 입력칸 세로 중심과 1px 안에서 맞는지 검증"""
        for key in (
            BASELINE_CQ_ROW_KEY,
            EXPECTED_BITRATE_ROW_KEY,
            BASE_TARGET_KBPS_ROW_KEY,
        ):
            with self.subTest(key=key):
                row = self.rows[key]
                chip = row.chip_label
                editor = row.editor
                self.assertTrue(chip.isVisibleTo(row))
                chip_center = chip.mapTo(row, chip.rect().center()).y()
                editor_center = editor.mapTo(row, editor.rect().center()).y()
                self.assertLessEqual(abs(chip_center - editor_center), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""기준 영상 구역의 코덱 단위 환산, 요약 문장과 요약 갱신 조정자 검증"""

import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox

from src.core.config import CodecWeightsConfig
from src.core.evaluation.quality_metrics import reference_codec_weight
from src.core.quality_target import (
    REFERENCE_CQ,
    format_cq_value,
    reference_kbps_in_codec_unit,
)
from src.gui.settings.base_bitrate_unit import (
    BaseBitrateCodecLink,
    BaseReferenceSummary,
    BaseTargetKbpsRow,
    codec_label,
    codec_unit_chip_text,
    codec_unit_kbps,
    codec_unit_roundtrip_notice,
    nearest_kbps,
    reference_summary_text,
)
from src.gui.settings.baseline_bitrate_link import (
    BASE_CODEC_ROW_KEY,
    BASE_FPS_ROW_KEY,
    BASE_TARGET_KBPS_ROW_KEY,
    round_display_kbps,
)
from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.setting_row import SettingRow
from src.gui.settings.settings_advanced_cards import build_bitrate_base_card
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest 키 전송을 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_key_clicks: Callable[..., None] = QTest.keyClicks



class CodecLabelTests(unittest.TestCase):
    """기준 코덱 값의 화면 표기 이름 검증"""

    def test_known_values_map_to_their_choice_labels(self) -> None:
        """선택지에 있는 네 값이 선택지와 같은 이름으로 표기되는지 검증"""
        self.assertEqual(codec_label("av1"), "AV1")
        self.assertEqual(codec_label("hevc_vp9"), "HEVC / VP9")
        self.assertEqual(codec_label("h264"), "H.264")
        self.assertEqual(codec_label("legacy"), "구형 코덱")

    def test_unknown_value_is_shown_as_is(self) -> None:
        """목록에 없는 값은 이름을 지어내지 않고 값 그대로 보이는지 검증"""
        self.assertEqual(codec_label("prores"), "prores")
        self.assertEqual(codec_label(""), "")


class CodecUnitKbpsTests(unittest.TestCase):
    """코덱 중립 저장 값을 코덱 단위 표시 kbps로 환산하는 규칙 검증"""

    def test_weight_one_keeps_the_stored_value(self) -> None:
        """가중치 1.0(기본 H.264)이면 저장 값이 그대로 보이는지 검증"""
        self.assertEqual(codec_unit_kbps(1500, 1.0), 1500)

    def test_codec_weight_scales_the_shown_value(self) -> None:
        """코덱 가중치만큼 곱한 값을 보여 주는지 검증"""
        for codec, stored in (("hevc_vp9", 1500), ("av1", 2000), ("legacy", 1200)):
            with self.subTest(codec=codec):
                weight = reference_codec_weight(CodecWeightsConfig(), codec)
                self.assertEqual(
                    codec_unit_kbps(stored, weight),
                    round_display_kbps(reference_kbps_in_codec_unit(stored, weight)),
                )

    def test_half_unit_values_round_up_like_the_display_unit(self) -> None:
        """정확히 표시 단위 중간인 값도 아래가 아니라 위 배수로 붙는지 검증

        - 파이썬 round의 짝수 반올림을 쓰면 1005가 1000으로 내려가 표시가 흔들림
        """
        self.assertEqual(codec_unit_kbps(1005, 1.0), 1010)
        self.assertEqual(codec_unit_kbps(1004, 1.0), 1000)
        self.assertEqual(codec_unit_kbps(1995, 1.0), 2000)

    def test_shown_value_is_a_multiple_of_the_display_unit(self) -> None:
        """어떤 가중치에서도 표시 값이 표시 단위의 배수인지 검증"""
        for weight in (0.65, 0.8, 1.0, 1.2, 1.5):
            for stored in (950, 1234, 1500, 2001, 4321):
                with self.subTest(weight=weight, stored=stored):
                    self.assertEqual(codec_unit_kbps(stored, weight) % 10, 0)


class ReferenceSummaryTextTests(unittest.TestCase):
    """헤더 요약 문장 구성 검증"""

    def test_summary_states_codec_size_fps_and_bitrate(self) -> None:
        """코덱, 해상도, FPS와 화질 기준값에서의 kbps를 한 문장으로 담는지 검증"""
        text = reference_summary_text(codec="hevc_vp9", width=1920, height=1080, fps=60.0, kbps=2400)
        self.assertEqual(
            text,
            f"HEVC / VP9 1920x1080, 60fps, 화질 기준값 {format_cq_value(REFERENCE_CQ)}에서 2,400 kbps",
        )

    def test_summary_uses_thousands_separators_and_plain_fps(self) -> None:
        """kbps에 천 단위 쉼표를 쓰고 FPS는 불필요한 소수를 붙이지 않는지 검증"""
        text = reference_summary_text(codec="h264", width=1280, height=720, fps=30.0, kbps=12500)
        self.assertIn("30fps", text)
        self.assertIn("12,500 kbps", text)
        self.assertNotIn("30.0fps", text)


class BaseReferenceSummaryTests(GuiTestCase):
    """행 입력값이 바뀔 때 헤더 요약을 다시 만드는지 검증"""

    def setUp(self) -> None:
        self.rows: dict[str, SettingRow] = {}
        self.card = build_bitrate_base_card(self.rows)
        self.addCleanup(self.card.deleteLater)
        # - 실수 스핀은 만든 뒤 값이 비어 있으므로, 설정을 불러온 상태처럼 기본 FPS를 채워 둠
        fps_spin = self.rows[BASE_FPS_ROW_KEY].value_widget
        assert isinstance(fps_spin, QDoubleSpinBox)
        fps_spin.setValue(30.0)
        section = self.card.findChild(CollapsibleSection)
        assert section is not None
        self.section = section
        self.summary = BaseReferenceSummary(self.section, self.rows, codec_weights_provider=CodecWeightsConfig)
        self.addCleanup(self.summary.deleteLater)

    def _label_text(self) -> str:
        label = self.section.lbl_summary
        assert label is not None
        return label.text()

    def _kbps_spin(self) -> CustomIntegerSpinBox:
        spin = self.rows[BASE_TARGET_KBPS_ROW_KEY].value_widget
        assert isinstance(spin, CustomIntegerSpinBox)
        return spin

    def test_summary_matches_the_defaults_before_any_change(self) -> None:
        """행을 만들자마자 요약이 기본 기준 영상 값으로 채워지는지 검증"""
        self.assertEqual(
            self._label_text(),
            f"H.264 1280x720, 30fps, 화질 기준값 {format_cq_value(REFERENCE_CQ)}에서 1,500 kbps",
        )

    def test_summary_follows_a_value_change(self) -> None:
        """목표 비트레이트를 바꾸면 요약의 kbps도 그 값으로 다시 만들어지는지 검증"""
        self._kbps_spin().setValue(3000)
        self.assertEqual(
            self._label_text(),
            f"H.264 1280x720, 30fps, 화질 기준값 {format_cq_value(REFERENCE_CQ)}에서 3,000 kbps",
        )

    def test_summary_follows_the_codec_weight(self) -> None:
        """코덱을 바꾸면 같은 저장 값을 그 코덱 단위로 환산한 값으로 보이는지 검증"""
        combo = self.rows[BASE_CODEC_ROW_KEY].value_widget
        assert isinstance(combo, QComboBox)
        combo.setCurrentIndex(combo.findData("av1"))
        shown = codec_unit_kbps(1500, reference_codec_weight(CodecWeightsConfig(), "av1"))
        self.assertEqual(
            self._label_text(),
            f"AV1 1280x720, 30fps, 화질 기준값 {format_cq_value(REFERENCE_CQ)}에서 {shown:,} kbps",
        )

    def test_summary_follows_the_fps_value(self) -> None:
        """FPS를 바꾸면 요약의 FPS도 그 값으로 다시 만들어지는지 검증"""
        fps_spin = self.rows[BASE_FPS_ROW_KEY].value_widget
        assert isinstance(fps_spin, QDoubleSpinBox)
        fps_spin.setValue(24)
        self.assertIn("24fps", self._label_text())

    def test_signal_blocked_codec_load_needs_an_explicit_refresh(self) -> None:
        """시그널을 막고 코덱을 채우면 요약이 그대로이고, refresh 뒤에만 새 값을 따르는지 검증

        - 설정을 행에 채우는 경로가 시그널을 막아도 `set_config`의 마지막 refresh 한 번으로
          요약이 저장 값과 같아짐을 고정
        """
        combo = self.rows[BASE_CODEC_ROW_KEY].value_widget
        assert isinstance(combo, QComboBox)
        before = self._label_text()
        blocked = combo.blockSignals(True)
        try:
            combo.setCurrentIndex(combo.findData("legacy"))
        finally:
            combo.blockSignals(blocked)
        self.assertEqual(self._label_text(), before)
        self.summary.refresh()
        self.assertTrue(self._label_text().startswith("구형 코덱 1280x720, 30fps"))


class BaseBitrateCodecLinkTests(GuiTestCase):
    """목표 비트레이트 행의 코덱 단위 표시와 저장 값 왕복 검증"""

    def setUp(self) -> None:
        self.rows: dict[str, SettingRow] = {}
        self.card = build_bitrate_base_card(self.rows)
        self.addCleanup(self.card.deleteLater)
        fps_spin = self.rows[BASE_FPS_ROW_KEY].value_widget
        assert isinstance(fps_spin, QDoubleSpinBox)
        fps_spin.setValue(30.0)
        row = self.rows[BASE_TARGET_KBPS_ROW_KEY]
        assert isinstance(row, BaseTargetKbpsRow)
        self.row = row
        combo = self.rows[BASE_CODEC_ROW_KEY].value_widget
        assert isinstance(combo, QComboBox)
        self.combo: QComboBox = combo
        self.notices: list[str] = []
        self.link = BaseBitrateCodecLink(
            self.row,
            codec_provider=lambda: str(combo.currentData()),
            codec_weights_provider=CodecWeightsConfig,
            notice_provider=self.notices.append,
        )
        self.addCleanup(self.link.deleteLater)

    def _select(self, codec: str) -> None:
        self.combo.setCurrentIndex(self.combo.findData(codec))
        self.link.refresh()

    def test_row_shows_the_display_spin_and_keeps_the_stored_spin_as_value(self) -> None:
        """행의 값 위젯이 코덱 중립 저장 스핀이고 화면에는 코덱 단위 스핀이 보이는지 검증"""
        self.assertIs(self.row.value_widget, self.row.stored_spin)
        self.assertIs(self.link.display_spin, self.row.display_spin)
        self.assertEqual(self.row.title, "목표 비트레이트")
        self.assertEqual(self.row.key, BASE_TARGET_KBPS_ROW_KEY)

    def test_display_value_follows_the_selected_codec(self) -> None:
        """코덱마다 저장 값 1500을 그 코덱 단위로 환산한 값을 보여 주는지 검증"""
        for codec in ("av1", "hevc_vp9", "h264", "legacy"):
            with self.subTest(codec=codec):
                self._select(codec)
                weight = reference_codec_weight(CodecWeightsConfig(), codec)
                self.assertEqual(self.row.display_spin.value(), codec_unit_kbps(1500, weight))
                # - 저장 값은 코덱을 바꿔도 그대로(코덱 중립 단위)
                self.assertEqual(self.row.stored_spin.value(), 1500)

    def test_chip_text_follows_the_codec(self) -> None:
        """단위 칩 문구가 고른 코덱 이름을 따라 바뀌는지 검증"""
        cases = (
            ("av1", "AV1 환산"),
            ("hevc_vp9", "HEVC / VP9 환산"),
            ("h264", "H.264 환산"),
            ("legacy", "구형 코덱 환산"),
        )
        self.assertEqual(self.link.chip_text, "H.264 환산")
        for codec, expected in cases:
            with self.subTest(codec=codec):
                self._select(codec)
                self.assertEqual(self.link.chip_text, expected)
                self.assertEqual(self.row.chip_label.text(), codec_unit_chip_text(codec))

    def test_typed_codec_unit_value_is_stored_in_neutral_units(self) -> None:
        """HEVC 단위로 입력한 1600이 코덱 중립 저장 값 2000으로 되돌아 저장되는지 검증"""
        self._select("hevc_vp9")
        self.row.display_spin.setValue(1600)
        self.assertEqual(self.row.stored_spin.value(), 2000)
        self.assertEqual(self.row.display_spin.value(), 1600)
        # - 왕복에서 값이 그대로면 안내하지 않음
        self.assertEqual(self.notices[-1], "")

    def test_typed_value_that_changes_in_roundtrip_is_announced(self) -> None:
        """왕복에서 값이 달라지는 입력은 조정된 값과 그 이유를 안내하는지 검증"""
        self._select("av1")
        typed = 977
        self.row.display_spin.setValue(typed)
        reshown = self.row.display_spin.value()
        self.assertNotEqual(reshown, typed)
        self.assertIn(f"입력하신 {typed:,} kbps", self.notices[-1])
        self.assertIn(f"{reshown:,} kbps로 맞췄습니다", self.notices[-1])
        self.assertIn("AV1 환산", self.notices[-1])

    def test_restore_returns_the_default_in_both_spins(self) -> None:
        """복원 버튼이 저장 스핀을 기본값으로 되돌리고 화면 값도 그에 맞추는지 검증"""
        self._select("hevc_vp9")
        self.row.display_spin.setValue(2000)
        self.assertNotEqual(self.row.stored_spin.value(), 1500)
        self.row.btn_reset.click()
        self.assertEqual(self.row.stored_spin.value(), 1500)
        self.assertEqual(
            self.row.display_spin.value(),
            codec_unit_kbps(1500, reference_codec_weight(CodecWeightsConfig(), "hevc_vp9")),
        )

    def test_stored_change_from_outside_moves_only_the_display(self) -> None:
        """설정 복원처럼 저장 스핀이 바뀌면 화면 값만 새 저장 값을 따라가는지 검증"""
        self._select("av1")
        self.row.stored_spin.setValue(2200)
        weight = reference_codec_weight(CodecWeightsConfig(), "av1")
        self.assertEqual(self.row.display_spin.value(), codec_unit_kbps(2200, weight))

    def _type_display(self, text: str) -> None:
        """표시 스핀 편집란에 사용자처럼 자리마다 글자를 입력"""
        edit = self.row.display_spin.edit
        edit.selectAll()
        for ch in text:
            _send_key_clicks(edit, ch)

    def test_typing_never_rewrites_the_edit_text(self) -> None:
        """비트레이트를 자리마다 입력하는 동안 편집란 글자와 저장 값이 흔들리지 않는지 검증"""
        edit = self.row.display_spin.edit
        edit.selectAll()
        typed = ""
        for ch in "1400":
            _send_key_clicks(edit, ch)
            typed += ch
            # - 프로그램이 자릿수마다 값을 되쓰지 않아 입력한 글자가 그대로 남음
            self.assertEqual(edit.text(), typed)
        self.assertEqual(edit.text(), "1400")
        # - 입력 중에는 저장 값을 건드리지 않음
        self.assertEqual(self.row.stored_spin.value(), 1500)

    def test_finishing_the_typed_value_writes_the_stored_spin_once(self) -> None:
        """입력을 확정하면 저장 스핀과 저장 값 변경 알림이 한 번만 일어나는지 검증"""
        stored_events: list[int] = []
        row_events: list[int] = []
        self.row.stored_spin.valueChanged.connect(stored_events.append)
        self.row.value_changed.connect(lambda: row_events.append(1))
        self._type_display("1400")
        self.assertEqual(stored_events, [])
        self.assertEqual(row_events, [])
        self.row.display_spin.edit.editingFinished.emit()
        self.assertEqual(stored_events, [1400])
        # - 설정 창의 자동 저장과 기준 초기화 상태가 키 입력마다 흔들리지 않게 한 번만 알림
        self.assertEqual(len(row_events), 1)
        self.assertEqual(self.row.stored_spin.value(), 1400)
        self.assertEqual(self.row.display_spin.edit.text(), "1400")

    def test_step_moves_one_display_step_and_drops_pending_text(self) -> None:
        """화살표, 휠 증감이 입력 중 글자를 버리고 표시 단위 한 단계 움직이는지 검증"""
        start = self.row.display_spin.value()
        self._type_display("9")
        self.row.display_spin._step_by(1)
        self.assertEqual(self.row.display_spin.value(), start + 50)
        self.assertEqual(self.row.display_spin.edit.text(), str(start + 50))
        self.assertEqual(self.row.stored_spin.value(), start + 50)
        self.row.display_spin._step_by(-1)
        self.assertEqual(self.row.display_spin.value(), start)

    def test_step_at_the_limit_changes_nothing(self) -> None:
        """허용 범위 끝에서 증감해도 값과 안내가 그대로인지 검증"""
        low = self.row.display_spin.minimum()
        self._type_display(str(low))
        self.row.display_spin.edit.editingFinished.emit()
        self.notices.clear()
        self.row.display_spin._step_by(-1)
        self.assertEqual(self.row.display_spin.value(), low)
        self.assertEqual(self.notices, [])

    def test_typing_in_codec_units_stores_the_neutral_value(self) -> None:
        """코덱 단위로 입력한 값을 확정하면 코덱 중립 저장 값으로 한 번만 환산하는지 검증"""
        self._select("hevc_vp9")
        stored_events: list[int] = []
        self.row.stored_spin.valueChanged.connect(stored_events.append)
        self._type_display("1600")
        self.assertEqual(stored_events, [])
        self.row.display_spin.edit.editingFinished.emit()
        self.assertEqual(stored_events, [2000])
        self.assertEqual(self.row.stored_spin.value(), 2000)
        self.assertEqual(self.row.display_spin.value(), 1600)

    def test_out_of_range_typed_value_is_clamped_on_finish(self) -> None:
        """허용 범위를 넘는 입력은 입력 중에는 그대로이고 확정할 때 범위로 잘리는지 검증"""
        self._type_display("99999")
        self.assertEqual(self.row.display_spin.edit.text(), "99999")
        self.row.display_spin.edit.editingFinished.emit()
        self.assertEqual(self.row.stored_spin.value(), self.row.stored_spin.maximum())
        self.assertEqual(self.row.display_spin.value(), self.row.display_spin.maximum())

    def test_roundtrip_notice_shows_only_after_finishing_typed_input(self) -> None:
        """직접 입력이 왕복에서 달라지면 확정 뒤에만 안내하는지 검증"""
        self._select("av1")
        self._type_display("977")
        self.assertEqual(self.notices[-1], "")
        self.row.display_spin.edit.editingFinished.emit()
        self.assertIn("977 kbps", self.notices[-1])
        self.assertIn("AV1 환산", self.notices[-1])

    def test_refresh_clears_the_roundtrip_notice(self) -> None:
        """코덱을 바꾸면 이전 코덱 기준 왕복 안내를 지우는지 검증"""
        self._select("av1")
        self._type_display("977")
        self.row.display_spin.edit.editingFinished.emit()
        self.assertNotEqual(self.notices[-1], "")
        self._select("h264")
        self.assertEqual(self.notices[-1], "")

    def test_restore_clears_the_roundtrip_notice(self) -> None:
        """기본값 복원이 저장 값을 바꿔 이전 왕복 안내를 지우는지 검증"""
        self._select("av1")
        self._type_display("977")
        self.row.display_spin.edit.editingFinished.emit()
        self.assertNotEqual(self.notices[-1], "")
        self.row.btn_reset.click()
        self.assertEqual(self.notices[-1], "")
        self.assertEqual(self.row.stored_spin.value(), 1500)

    def test_default_value_shown_in_each_codec_unit(self) -> None:
        """복원 버튼 툴팁이 코덱마다 기본값을 그 코덱 단위로 환산해 보여 주는지 검증"""
        for codec in ("av1", "hevc_vp9", "h264", "legacy"):
            with self.subTest(codec=codec):
                self._select(codec)
                weight = reference_codec_weight(CodecWeightsConfig(), codec)
                shown_default = codec_unit_kbps(1500, weight)
                chip = codec_unit_chip_text(codec)
                expected = f"{shown_default:,} kbps, {chip}"
                self.assertIn(f"기본값({expected})", self.row.btn_reset.toolTip())
                self.assertIn(f"기본값: {expected}", self.row.toolTip())
                self.assertIn(expected, self.row.lbl_title.toolTip())
                # - 복원은 여전히 코덱 중립 저장 기본값(1500)으로 되돌림
                self.assertEqual(self.row.default_val, 1500)

    def test_desc_refresh_keeps_the_codec_unit_default(self) -> None:
        """설명을 다시 만들어도 툴팁의 기본값이 코덱 단위 표기를 유지하는지 검증"""
        self._select("hevc_vp9")
        weight = reference_codec_weight(CodecWeightsConfig(), "hevc_vp9")
        expected = f"{codec_unit_kbps(1500, weight):,} kbps, {codec_unit_chip_text('hevc_vp9')}"
        self.row.set_desc("새 설명")
        self.assertIn(f"기본값({expected})", self.row.btn_reset.toolTip())
        self.assertIn(f"기본값: {expected}", self.row.toolTip())
        self.assertIn(expected, self.row.lbl_title.toolTip())

    def test_display_spin_range_covers_the_stored_range_in_codec_units(self) -> None:
        """화면 스핀 범위가 저장 허용 범위를 코덱 단위로 환산한 범위인지 검증"""
        self._select("legacy")
        weight = reference_codec_weight(CodecWeightsConfig(), "legacy")
        self.assertEqual(
            (self.row.display_spin.minimum(), self.row.display_spin.maximum()),
            (
                round_display_kbps(self.row.stored_spin.minimum() * weight),
                round_display_kbps(self.row.stored_spin.maximum() * weight),
            ),
        )


class CodecUnitNoticeTests(unittest.TestCase):
    """왕복 보정 안내 문구와 정수 반올림 규칙 검증"""

    def test_same_value_makes_no_notice(self) -> None:
        """입력값과 왕복 결과가 같으면 안내하지 않는지 검증"""
        self.assertEqual(codec_unit_roundtrip_notice(1200, 1200, "HEVC / VP9 환산"), "")

    def test_changed_value_states_the_chip_and_both_values(self) -> None:
        """값이 달라지면 입력값, 칩 문구와 맞춘 값을 문장에 담는지 검증"""
        text = codec_unit_roundtrip_notice(977, 980, "AV1 환산")
        self.assertIn("977 kbps", text)
        self.assertIn("980 kbps", text)
        self.assertIn("AV1 환산", text)

    def test_nearest_kbps_rounds_half_up(self) -> None:
        """되돌린 소수 kbps가 위쪽 반올림으로 정수화되는지 검증"""
        self.assertEqual(nearest_kbps(1499.4), 1499)
        self.assertEqual(nearest_kbps(1499.5), 1500)
        self.assertEqual(nearest_kbps(1500.5), 1501)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""화질 기준값/예상 출력 비트레이트 양방향 동기화와 기준 영상 구역 검증"""

import math
import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLineEdit

from src.core.quality_target import (
    BASELINE_CQ_DEFAULT,
    BASELINE_CQ_MAX,
    BASELINE_CQ_MIN,
    REFERENCE_OUTPUT_TARGET_KBPS,
    expected_output_kbps_for_quality,
    quality_for_expected_output_kbps,
)
from src.gui.settings.baseline_bitrate_link import (
    BITRATE_DISPLAY_KBPS,
    QUALITY_STEP,
    BaselineBitrateLink,
    bitrate_range_for_encoder,
    display_kbps,
    format_range,
    round_display_kbps,
    snap_quality,
)
from src.gui.settings.setting_controls import ScrollSafeDoubleSpinBox
from src.gui.widgets.custom_spinbox import PAGE_STEP_MULTIPLIER, CustomIntegerSpinBox
from tests._gui_helpers import GuiTestCase

APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest 키 전송을 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_key_clicks: Callable[..., None] = QTest.keyClicks
_send_key_click: Callable[..., None] = QTest.keyClick


def _display(quality: float, encoder: str | None = "hevc_nvenc") -> int:
    """화질 기준값에서 보여 줄 예상 출력 비트레이트(표시 단위 반올림)"""
    return display_kbps(quality, encoder, REFERENCE_OUTPUT_TARGET_KBPS)


class _LinkHarness:
    """화질 기준값, 예상 출력 비트레이트 두 입력과 링크를 묶은 시험용 묶음"""

    def __init__(self, encoder: str | None = "hevc_nvenc") -> None:
        self.encoder = encoder
        self.notices: list[str] = []
        self.quality = ScrollSafeDoubleSpinBox()
        self.quality.setRange(BASELINE_CQ_MIN, BASELINE_CQ_MAX)
        self.quality.setSingleStep(QUALITY_STEP)
        self.quality.setDecimals(2)
        # - 설정 화면의 비트레이트 입력과 같은 넓은 입력 검증기를 씀(실제 Enter, 포커스 이탈 검증)
        self.bitrate = CustomIntegerSpinBox(
            minimum=0,
            maximum=1,
            value=0,
            lenient_input=True,
        )
        self.quality.setValue(BASELINE_CQ_DEFAULT)
        self.link = BaselineBitrateLink(
            quality_spin=self.quality,
            bitrate_spin=self.bitrate,
            encoder_provider=lambda: self.encoder,
            notice_provider=self.notices.append,
        )
        self.link.refresh()

    @property
    def notice(self) -> str:
        """마지막으로 표시한 안내 문구 반환(없으면 빈 문자열)"""
        return self.notices[-1] if self.notices else ""


class BitrateRangeTests(unittest.TestCase):
    """화질 기준값 범위와 예상 출력 비트레이트 범위의 환산 검증"""

    def test_range_spans_quality_bounds_in_reverse(self) -> None:
        """화질 기준값이 낮을수록 비트레이트가 커지므로 범위 양 끝이 뒤집혀 대응하는지 검증"""
        low, high = bitrate_range_for_encoder("hevc_nvenc")
        self.assertEqual(
            low,
            math.ceil(
                expected_output_kbps_for_quality(BASELINE_CQ_MAX, "hevc_nvenc")
                / BITRATE_DISPLAY_KBPS
            )
            * BITRATE_DISPLAY_KBPS,
        )
        self.assertEqual(
            high,
            math.floor(
                expected_output_kbps_for_quality(BASELINE_CQ_MIN, "hevc_nvenc")
                / BITRATE_DISPLAY_KBPS
            )
            * BITRATE_DISPLAY_KBPS,
        )
        self.assertLess(low, high)

    def test_range_ends_are_multiples_of_the_display_unit(self) -> None:
        """허용 범위의 양 끝이 표시 단위의 배수라 화면에 보이는 값을 그대로 입력할 수 있는지 검증"""
        for encoder in ("hevc_nvenc", "libx264", "libx265", "libsvtav1", None):
            with self.subTest(encoder=encoder):
                low, high = bitrate_range_for_encoder(encoder)
                self.assertEqual(low % BITRATE_DISPLAY_KBPS, 0)
                self.assertEqual(high % BITRATE_DISPLAY_KBPS, 0)
                # - 하한은 환산값을 올림해 범위 밖 값을 받지 않고, 상한은 내림해 범위 안에 머묾
                self.assertGreaterEqual(
                    low,
                    expected_output_kbps_for_quality(BASELINE_CQ_MAX, encoder),
                )
                self.assertLessEqual(
                    high,
                    expected_output_kbps_for_quality(BASELINE_CQ_MIN, encoder),
                )

    def test_encoder_changes_the_range(self) -> None:
        """인코더가 바뀌면 같은 화질 기준값의 비트레이트 범위도 달라지는지 검증"""
        self.assertNotEqual(
            bitrate_range_for_encoder("hevc_nvenc"),
            bitrate_range_for_encoder("libx264"),
        )


class SnapQualityTests(unittest.TestCase):
    """비트레이트에서 되돌린 화질 기준값의 눈금 맞춤 검증"""

    def test_rounds_to_quarter_step(self) -> None:
        """화질 기준값이 0.25 눈금으로 반올림되는지 검증"""
        self.assertEqual(snap_quality(22.1), 22.0)
        self.assertEqual(snap_quality(22.13), 22.25)
        self.assertEqual(snap_quality(22.24), 22.25)
        self.assertEqual(snap_quality(22.26), 22.25)
        self.assertEqual(snap_quality(22.4), 22.5)
        self.assertEqual(snap_quality(22.63), 22.75)

    def test_clamps_to_baseline_bounds(self) -> None:
        """범위를 벗어난 값이 화질 기준값 허용 범위로 잘리는지 검증"""
        self.assertEqual(snap_quality(5.0), BASELINE_CQ_MIN)
        self.assertEqual(snap_quality(99.0), BASELINE_CQ_MAX)


class LinkSyncTests(GuiTestCase):
    """두 입력이 되돌이 없이 서로를 갱신하는지 검증"""

    def _type(self, harness: _LinkHarness, text: str) -> None:
        """사용자가 직접 입력한 것처럼 편집란 글자를 바꿈(시그널을 그대로 발생시키는 경로)"""
        harness.bitrate.edit.selectAll()
        harness.bitrate.edit.insert(text)

    def test_quality_edit_updates_the_bitrate(self) -> None:
        """화질 기준값을 바꾸면 예상 출력 비트레이트가 그 값 기준으로 다시 계산되는지 검증"""
        harness = _LinkHarness()
        harness.quality.setValue(18.0)
        self.assertEqual(
            harness.bitrate.value(),
            _display(18.0),
        )

    def test_bitrate_edit_stores_the_matching_quality(self) -> None:
        """예상 출력 비트레이트를 바꾸면 화질 기준값이 0.25 눈금 값으로 함께 바뀌는지 검증"""
        harness = _LinkHarness()
        target_kbps = 4000
        harness.bitrate.setValue(target_kbps)
        expected_quality = snap_quality(
            quality_for_expected_output_kbps(float(target_kbps), "hevc_nvenc")
        )
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=2)
        # - 다시 표시한 비트레이트는 저장된 화질 기준값에서 계산한 값이라 왕복해도 화질 기준값이 흔들리지 않음
        self.assertEqual(
            harness.bitrate.value(),
            _display(expected_quality),
        )
        harness.bitrate.setValue(harness.bitrate.value())
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=2)

    def test_typing_waits_for_the_edit_to_finish(self) -> None:
        """키보드로 입력하는 동안에는 화질 기준값과 입력 글자를 건드리지 않고 확정 때 반영하는지 검증"""
        harness = _LinkHarness()
        before = harness.quality.value()
        edit = harness.bitrate.edit
        edit.selectAll()
        edit.insert("4000")
        self.assertEqual(edit.text(), "4000")
        self.assertEqual(harness.quality.value(), before)
        edit.editingFinished.emit()
        expected_quality = snap_quality(quality_for_expected_output_kbps(4000.0, "hevc_nvenc"))
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=2)
        self.assertEqual(
            harness.bitrate.value(),
            _display(expected_quality),
        )

    def test_uncommitted_typing_survives_a_refresh(self) -> None:
        """입력 중 글자가 있는데 다른 행이 프로그램 갱신을 일으켜도 그 글자를 지우지 않는지 검증"""
        harness = _LinkHarness()
        self._type(harness, "4000")
        harness.link.refresh()
        self.assertEqual(harness.bitrate.edit.text(), "4000")
        self.assertEqual(harness.bitrate.value(), 4000)
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_DEFAULT, places=1)
        harness.bitrate.edit.editingFinished.emit()
        self.assertAlmostEqual(
            harness.quality.value(),
            snap_quality(quality_for_expected_output_kbps(4000.0, "hevc_nvenc")),
            places=1,
        )

    def test_uncommitted_typing_survives_an_encoder_change(self) -> None:
        """입력 중에 목표 인코딩 방식이 바뀌어도 글자를 지우지 않고, 확정 때 그 인코더 기준으로 반영하는지 검증"""
        harness = _LinkHarness("hevc_nvenc")
        self._type(harness, "3300")
        harness.encoder = "libx264"
        harness.link.refresh()
        self.assertEqual(harness.bitrate.edit.text(), "3300")
        self.assertEqual(harness.bitrate.value(), 3300)
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_DEFAULT, places=1)
        harness.bitrate.edit.editingFinished.emit()
        expected_quality = snap_quality(
            quality_for_expected_output_kbps(3300.0, "libx264")
        )
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=1)
        self.assertEqual(
            harness.bitrate.value(),
            _display(expected_quality, "libx264"),
        )

    def test_typing_is_discarded_when_the_quality_changes_from_outside(self) -> None:
        """입력 중에 화질 기준값이 바깥에서 바뀌면 낡은 글자를 버리고 새 화질 기준값 표시로 채우는지 검증"""
        harness = _LinkHarness()
        self._type(harness, "4000")
        harness.quality.setValue(19.0)
        self.assertEqual(
            harness.bitrate.value(),
            _display(19.0),
        )
        harness.bitrate.edit.editingFinished.emit()
        self.assertAlmostEqual(harness.quality.value(), 19.0, places=2)

    def test_typing_outside_the_new_range_is_discarded(self) -> None:
        """입력 중인 글자가 바뀐 허용 범위를 벗어나면 버리고 계산된 값으로 채우는지 검증"""
        harness = _LinkHarness("hevc_nvenc")
        _, high = bitrate_range_for_encoder("hevc_nvenc")
        self._type(harness, str(high))
        harness.encoder = "libx264"
        harness.link.refresh()
        new_low, new_high = bitrate_range_for_encoder("libx264")
        self.assertLess(new_high, high)
        self.assertEqual(
            harness.bitrate.value(),
            _display(BASELINE_CQ_DEFAULT, "libx264"),
        )
        harness.bitrate.edit.editingFinished.emit()
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_DEFAULT, places=2)
        self.assertLessEqual(new_low, harness.bitrate.value())

    def test_step_while_typing_uses_the_stepped_value_not_the_old_display(self) -> None:
        """입력 중 증감 조작을 하면 입력 중이던 글자 대신 화질 기준값 한 눈금 증감 값을 확정하는지 검증"""
        harness = _LinkHarness()
        self._type(harness, "4000")
        harness.bitrate.stepDown()
        expected_quality = snap_quality(BASELINE_CQ_DEFAULT + QUALITY_STEP)
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=2)
        expected_display = _display(expected_quality)
        self.assertEqual(harness.bitrate.value(), expected_display)
        self.assertEqual(harness.bitrate.edit.text(), str(expected_display))
        # - 입력 중이던 4000이 그대로 확정되지 않았음을 확인(확정됐다면 화질 기준값이 22.0 그대로)
        self.assertNotAlmostEqual(harness.quality.value(), BASELINE_CQ_DEFAULT, places=2)

    def test_rounding_does_not_drift_over_repeated_edits(self) -> None:
        """같은 비트레이트를 여러 번 다시 넣어도 화질 기준값이 한 방향으로 밀리지 않는지 검증"""
        harness = _LinkHarness()
        harness.bitrate.setValue(2500)
        first = harness.quality.value()
        for _ in range(5):
            harness.bitrate.setValue(harness.bitrate.value())
        self.assertAlmostEqual(harness.quality.value(), first, places=2)

    def test_one_step_up_moves_quality_one_notch_to_higher_quality(self) -> None:
        """기본값에서 한 단계 올리면 화질 기준값이 한 눈금 낮아지고 표시 비트레이트가 커지는지 검증"""
        harness = _LinkHarness()
        before_display = harness.bitrate.value()
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_DEFAULT, places=2)
        harness.bitrate.stepUp()
        self.assertAlmostEqual(
            harness.quality.value(), BASELINE_CQ_DEFAULT - QUALITY_STEP, places=2
        )
        self.assertGreater(harness.bitrate.value(), before_display)
        self.assertEqual(
            harness.bitrate.value(),
            _display(BASELINE_CQ_DEFAULT - QUALITY_STEP),
        )

    def test_one_step_down_moves_quality_one_notch_to_lower_quality(self) -> None:
        """기본값에서 한 단계 내리면 화질 기준값이 한 눈금 높아지고 표시 비트레이트가 작아지는지 검증"""
        harness = _LinkHarness()
        before_display = harness.bitrate.value()
        harness.bitrate.stepDown()
        self.assertAlmostEqual(
            harness.quality.value(), BASELINE_CQ_DEFAULT + QUALITY_STEP, places=2
        )
        self.assertLess(harness.bitrate.value(), before_display)
        self.assertEqual(
            harness.bitrate.value(),
            _display(BASELINE_CQ_DEFAULT + QUALITY_STEP),
        )

    def test_typed_input_still_uses_the_bitrate_inverse(self) -> None:
        """직접 입력한 값을 확정하면 증감 보정 없이 비트레이트 역산 값으로 화질 기준값을 정하는지 검증"""
        harness = _LinkHarness()
        typed = _display(BASELINE_CQ_DEFAULT)
        edit = harness.bitrate.edit
        edit.selectAll()
        edit.insert(str(typed))
        edit.editingFinished.emit()
        expected_quality = snap_quality(
            quality_for_expected_output_kbps(float(typed), "hevc_nvenc")
        )
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=2)
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_DEFAULT, places=2)
        self.assertEqual(
            harness.bitrate.value(),
            _display(expected_quality),
        )

    def test_arrow_step_moves_quality_exactly_one_grid_step(self) -> None:
        """화살표 증감이 화질 기준값을 정확히 한 눈금(0.25)씩 움직이는지 검증

        - 인코더 크기 보정이 커서 한 눈금의 kbps 폭이 큰 libsvtav1도 같은 눈금으로 움직여야 함
        """
        encoders = ("hevc_nvenc", "libx264", "libsvtav1", "libx265", "h264_nvenc")
        for encoder in encoders:
            for direction in (1, -1):
                with self.subTest(encoder=encoder, direction=direction):
                    harness = _LinkHarness(encoder)
                    expected = BASELINE_CQ_DEFAULT
                    for _ in range(3):
                        if direction > 0:
                            harness.bitrate.stepUp()
                        else:
                            harness.bitrate.stepDown()
                        expected -= direction * QUALITY_STEP
                        self.assertAlmostEqual(
                            harness.quality.value(), expected, places=2
                        )
                        self.assertEqual(
                            harness.bitrate.value(), _display(expected, encoder)
                        )

    def test_repeated_steps_stop_at_the_quality_range_ends(self) -> None:
        """같은 방향으로 계속 증감해도 화질 기준값이 허용 범위를 넘지 않는지 검증"""
        harness = _LinkHarness()
        for _ in range(60):
            harness.bitrate.stepDown()
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_MAX, places=2)
        self.assertGreaterEqual(harness.bitrate.value(), harness.bitrate.minimum())
        harness = _LinkHarness()
        for _ in range(60):
            harness.bitrate.stepUp()
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_MIN, places=2)
        self.assertLessEqual(harness.bitrate.value(), harness.bitrate.maximum())

    def test_five_steps_up_then_down_returns_to_the_start(self) -> None:
        """다섯 번 올린 뒤 다섯 번 내리면 화질 기준값과 표시가 처음과 정확히 같은지 검증"""
        for encoder in ("hevc_nvenc", "libx264", "libsvtav1"):
            with self.subTest(encoder=encoder):
                harness = _LinkHarness(encoder)
                start_quality = harness.quality.value()
                start_display = harness.bitrate.value()
                for _ in range(5):
                    harness.bitrate.stepUp()
                for _ in range(5):
                    harness.bitrate.stepDown()
                self.assertAlmostEqual(harness.quality.value(), start_quality, places=6)
                self.assertEqual(harness.bitrate.value(), start_display)

    def test_steps_at_the_quality_bounds_do_nothing(self) -> None:
        """화질 기준값 상한과 하한에서는 증감이 값을 바꾸지 않고 안내도 남기지 않는지 검증"""
        harness = _LinkHarness("libsvtav1")
        harness.quality.setValue(BASELINE_CQ_MAX)
        harness.link.refresh()
        display_at_max = harness.bitrate.value()
        harness.bitrate.stepDown()
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_MAX, places=2)
        self.assertEqual(harness.bitrate.value(), display_at_max)
        self.assertEqual(harness.notice, "")

        harness.quality.setValue(BASELINE_CQ_MIN)
        harness.link.refresh()
        display_at_min = harness.bitrate.value()
        harness.bitrate.stepUp()
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_MIN, places=2)
        self.assertEqual(harness.bitrate.value(), display_at_min)
        self.assertEqual(harness.notice, "")

    def test_page_steps_move_ten_grid_steps(self) -> None:
        """PageUp, PageDown은 한 번에 열 눈금(2.5)만큼 화질 기준값을 움직이는지 검증"""
        harness = _LinkHarness("libx264")
        harness.bitrate._step_by(PAGE_STEP_MULTIPLIER)
        self.assertAlmostEqual(
            harness.quality.value(),
            BASELINE_CQ_DEFAULT - PAGE_STEP_MULTIPLIER * QUALITY_STEP,
            places=2,
        )
        self.assertEqual(
            harness.bitrate.value(),
            _display(BASELINE_CQ_DEFAULT - PAGE_STEP_MULTIPLIER * QUALITY_STEP, "libx264"),
        )

    def test_step_handler_leaves_other_spin_boxes_alone(self) -> None:
        """증감 대체 처리를 등록하지 않은 정수 스핀박스는 예전처럼 singleStep으로 움직이는지 검증"""
        spin = CustomIntegerSpinBox(minimum=0, maximum=1000, step=100, value=500)
        spin.stepUp()
        self.assertEqual(spin.value(), 600)
        spin._step_by(-PAGE_STEP_MULTIPLIER)
        self.assertEqual(spin.value(), 0)

        """인코더에 따라 예상 출력 비트레이트 입력의 허용 범위가 다시 잡히는지 검증"""
        harness = _LinkHarness("libx264")
        self.assertEqual(
            (harness.bitrate.minimum(), harness.bitrate.maximum()),
            bitrate_range_for_encoder("libx264"),
        )

    def test_refresh_keeps_quality_and_moves_only_the_display(self) -> None:
        """인코더만 바뀌었을 때 화질 기준값은 그대로이고 비트레이트 표시만 새 기준이 되는지 검증"""
        harness = _LinkHarness("hevc_nvenc")
        harness.quality.setValue(20.0)
        before = harness.bitrate.value()
        harness.encoder = "libx264"
        harness.link.refresh()
        self.assertAlmostEqual(harness.quality.value(), 20.0, places=2)
        self.assertNotEqual(harness.bitrate.value(), before)
        self.assertEqual(
            harness.bitrate.value(),
            _display(20.0, "libx264"),
        )


class DisplayRoundingTests(GuiTestCase):
    """예상 출력 비트레이트 표시를 10 kbps 단위로 반올림하는 규칙 검증"""

    def test_rounds_to_the_nearest_display_unit(self) -> None:
        """표시 값이 가장 가까운 10 kbps 배수로 반올림되는지 검증"""
        self.assertEqual(round_display_kbps(1003), 1000)
        self.assertEqual(round_display_kbps(1005), 1010)
        self.assertEqual(round_display_kbps(1004), 1000)
        self.assertEqual(round_display_kbps(1006), 1010)
        self.assertEqual(round_display_kbps(999.6), 1000)

    def test_display_value_is_a_multiple_of_the_display_unit(self) -> None:
        """어떤 화질 기준값에서도 표시 비트레이트가 표시 단위의 배수인지 검증"""
        for encoder in ("hevc_nvenc", "libx264", "libx265", "libsvtav1", None):
            for quality in (16.0, 18.25, 22.0, 22.75, 30.5, 36.0):
                with self.subTest(encoder=encoder, quality=quality):
                    shown = display_kbps(quality, encoder, REFERENCE_OUTPUT_TARGET_KBPS)
                    self.assertEqual(shown % BITRATE_DISPLAY_KBPS, 0)

    def test_in_range_typed_value_shows_without_snapping_to_the_old_grid(self) -> None:
        """허용 범위 안의 1000처럼 표시 단위에 맞는 값은 조정 없이 그대로 보이는지 검증"""
        harness = _LinkHarness("hevc_nvenc")
        low, high = bitrate_range_for_encoder("hevc_nvenc")
        typed = max(low, 1000)
        self.assertTrue(low <= typed <= high)
        harness.bitrate.edit.selectAll()
        harness.bitrate.edit.insert(str(typed))
        harness.bitrate.edit.editingFinished.emit()
        self.assertEqual(harness.bitrate.edit.text(), str(typed))
        self.assertEqual(harness.bitrate.value(), typed)
        self.assertEqual(harness.notice, "")


class RealKeyEventTests(GuiTestCase):
    """실제 키 입력과 포커스 이탈로 범위 보정이 확정되는지 검증"""

    def setUp(self) -> None:
        self.harness = _LinkHarness("hevc_nvenc")
        self.harness.bitrate.show()
        self.addCleanup(self.harness.bitrate.close)
        APP.processEvents()
        edit = self.harness.bitrate.edit
        edit.setFocus()
        APP.processEvents()
        edit.selectAll()

    def _type_and_confirm(self, text: str, *, focus_out: bool = False) -> None:
        """실제 키 입력으로 글자를 넣고 Enter 또는 포커스 이탈로 확정"""
        edit = self.harness.bitrate.edit
        edit.selectAll()
        _send_key_clicks(edit, text)
        if focus_out:
            other = QLineEdit()
            self.addCleanup(other.deleteLater)
            other.show()
            self.addCleanup(other.close)
            other.setFocus()
            # - 포커스 이탈 신호는 이벤트 루프에서 처리되므로 커밋 시점까지 돌려 줌
            APP.processEvents()
            self.assertFalse(edit.hasFocus())
        else:
            _send_key_click(edit, Qt.Key.Key_Return)

    def test_typing_does_not_move_the_quality_before_confirm(self) -> None:
        """입력하는 동안에는 범위 보정이 값에만 반영되고 화질 기준값은 확정 전까지 그대로인지 검증"""
        self.harness.quality.setValue(22.0)
        edit = self.harness.bitrate.edit
        _send_key_clicks(edit, "700")
        self.assertEqual(edit.text(), "700")
        self.assertAlmostEqual(self.harness.quality.value(), 22.0, places=2)

    def test_too_low_value_is_clamped_and_reported(self) -> None:
        """범위보다 낮은 700을 입력하고 Enter를 누르면 하한으로 맞추고 안내하는지 검증"""
        low, high = bitrate_range_for_encoder("hevc_nvenc")
        self._type_and_confirm("700")
        self.assertEqual(self.harness.bitrate.value(), low)
        self.assertEqual(self.harness.bitrate.edit.text(), str(low))
        self.assertIn("700 kbps", self.harness.notice)
        self.assertIn(format_range(low, high), self.harness.notice)
        self.assertIn("밖이라", self.harness.notice)
        self.assertAlmostEqual(self.harness.quality.value(), BASELINE_CQ_MAX, places=2)

    def test_too_low_value_is_clamped_on_focus_out(self) -> None:
        """범위보다 낮은 700을 입력한 채 포커스를 옮겨도 하한으로 맞추고 안내하는지 검증"""
        low, high = bitrate_range_for_encoder("hevc_nvenc")
        self._type_and_confirm("700", focus_out=True)
        self.assertEqual(self.harness.bitrate.value(), low)
        self.assertEqual(self.harness.bitrate.edit.text(), str(low))
        self.assertIn("700 kbps", self.harness.notice)
        self.assertIn(format_range(low, high), self.harness.notice)

    def test_too_high_value_is_clamped_and_reported(self) -> None:
        """범위보다 높은 값을 입력하면 상한으로 맞추고 안내하는지 검증"""
        low, high = bitrate_range_for_encoder("hevc_nvenc")
        typed = high + 1000
        self._type_and_confirm(str(typed))
        self.assertEqual(self.harness.bitrate.value(), high)
        self.assertEqual(self.harness.bitrate.edit.text(), str(high))
        self.assertIn(f"{typed:,} kbps", self.harness.notice)
        self.assertIn(format_range(low, high), self.harness.notice)
        self.assertAlmostEqual(self.harness.quality.value(), BASELINE_CQ_MIN, places=2)

    def test_too_high_value_is_clamped_on_focus_out(self) -> None:
        """범위보다 높은 값을 입력한 채 포커스를 옮겨도 상한으로 맞추고 안내하는지 검증"""
        _, high = bitrate_range_for_encoder("hevc_nvenc")
        typed = high + 1000
        self._type_and_confirm(str(typed), focus_out=True)
        self.assertEqual(self.harness.bitrate.value(), high)
        self.assertEqual(self.harness.bitrate.edit.text(), str(high))
        self.assertIn(f"{typed:,} kbps", self.harness.notice)

    def test_in_range_off_grid_value_is_snapped_and_reported(self) -> None:
        """범위 안이지만 눈금에 없는 값을 입력하면 화질 기준값을 맞추고 안내하는지 검증"""
        self.harness.quality.setValue(22.0)
        typed = _display(22.0) + 100
        self._type_and_confirm(str(typed))
        self.assertIn("0.25 단위", self.harness.notice)
        self.assertNotEqual(self.harness.bitrate.value(), typed)
        self.assertEqual(
            self.harness.bitrate.edit.text(), str(self.harness.bitrate.value())
        )
        self.assertAlmostEqual(
            self.harness.quality.value(),
            snap_quality(quality_for_expected_output_kbps(float(typed), "hevc_nvenc")),
            places=2,
        )

    def test_in_range_exact_value_commits_without_notice(self) -> None:
        """범위 안이고 눈금에 그대로 맞는 값은 조정 없이 확정되고 안내를 남기지 않는지 검증"""
        self.harness.quality.setValue(22.0)
        typed = _display(22.0)
        self._type_and_confirm(str(typed))
        self.assertEqual(self.harness.bitrate.value(), typed)
        self.assertEqual(self.harness.bitrate.edit.text(), str(typed))
        self.assertAlmostEqual(self.harness.quality.value(), 22.0, places=2)
        self.assertEqual(self.harness.notice, "")


class InputCorrectionNoticeTests(GuiTestCase):
    """직접 입력값이 범위나 눈금에 맞춰 조정될 때 인라인 안내를 남기는지 검증"""

    def _type(self, harness: _LinkHarness, text: str) -> None:
        """사용자가 직접 입력하고 입력을 마친 것처럼 편집란 글자를 바꿈"""
        harness.bitrate.edit.selectAll()
        harness.bitrate.edit.insert(text)
        harness.bitrate.edit.editingFinished.emit()

    def test_low_out_of_range_input_reports_the_range_and_the_adjusted_value(self) -> None:
        """범위보다 낮은 값을 넣으면 허용 범위와 맞춘 값을 안내하는지 검증"""
        harness = _LinkHarness("hevc_nvenc")
        low, high = bitrate_range_for_encoder("hevc_nvenc")
        harness.quality.setValue(22.0)
        typed = low - 100
        self._type(harness, str(typed))
        self.assertEqual(harness.bitrate.value(), low)
        self.assertIn(f"{typed} kbps", harness.notice.replace(",", ""))
        self.assertIn(format_range(low, high), harness.notice)
        self.assertIn("밖이라", harness.notice)
        self.assertIn("맞췄습니다", harness.notice)

    def test_high_out_of_range_input_reports_the_range_and_the_adjusted_value(self) -> None:
        """범위보다 높은 값을 넣으면 허용 범위와 맞춘 값을 안내하는지 검증

        - 입력 검증기가 최댓값과 같은 자릿수까지만 받아 주므로 그 자릿수의 최대 수를 넣음
        """
        harness = _LinkHarness("hevc_nvenc")
        low, high = bitrate_range_for_encoder("hevc_nvenc")
        harness.quality.setValue(22.0)
        self._type(harness, "9" * len(str(high)))
        self.assertEqual(harness.bitrate.value(), high)
        self.assertIn(format_range(low, high), harness.notice)
        self.assertIn("밖이라", harness.notice)

    def test_in_range_input_shows_no_notice(self) -> None:
        """허용 범위 안이면서 눈금에 그대로 맞는 값은 안내를 남기지 않는지 검증"""
        harness = _LinkHarness("hevc_nvenc")
        harness.quality.setValue(22.0)
        typed = harness.bitrate.value()
        self._type(harness, str(typed))
        self.assertEqual(harness.bitrate.value(), typed)
        self.assertEqual(harness.notice, "")

    def test_snapped_input_reports_the_quality_step_adjustment(self) -> None:
        """범위 안이지만 화질 기준값 눈금에 맞춰 조정되면 그 사실을 안내하는지 검증"""
        harness = _LinkHarness("hevc_nvenc")
        harness.quality.setValue(22.0)
        typed = harness.bitrate.value() + 100
        self._type(harness, str(typed))
        self.assertNotEqual(harness.bitrate.value(), typed)
        self.assertIn("0.25 단위", harness.notice)
        self.assertIn("조정되었습니다", harness.notice)

    def test_notice_is_cleared_when_the_quality_changes(self) -> None:
        """화질 기준값이 다시 바뀌면 앞서 남긴 안내를 지우는지 검증"""
        harness = _LinkHarness("hevc_nvenc")
        harness.quality.setValue(22.0)
        self._type(harness, "1500")
        self.assertNotEqual(harness.notice, "")
        harness.quality.setValue(24.0)
        self.assertEqual(harness.notice, "")

    def test_encoder_change_announces_the_new_range(self) -> None:
        """목표 인코딩 방식이 바뀌어 허용 범위가 달라지면 새 범위를 안내하는지 검증"""
        harness = _LinkHarness("hevc_nvenc")
        harness.encoder = "libx264"
        harness.link.refresh()
        low, high = bitrate_range_for_encoder("libx264")
        self.assertIn(format_range(low, high), harness.notice)
        # - 같은 인코더로 다시 맞추면 안내를 되풀이하지 않음
        harness.link.refresh()
        self.assertEqual(harness.notice, "")


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    unittest.main(verbosity=2)

"""화질 기준값/예상 출력 비트레이트 양방향 동기화와 고급 기준 구역 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.quality_target import (
    BASELINE_CQ_DEFAULT,
    BASELINE_CQ_MAX,
    BASELINE_CQ_MIN,
    expected_output_kbps_for_quality,
    quality_for_expected_output_kbps,
)
from src.gui.settings.baseline_bitrate_link import (
    BITRATE_STEP_KBPS,
    QUALITY_STEP,
    BaselineBitrateLink,
    bitrate_range_for_encoder,
    format_range,
    snap_quality,
)
from src.gui.settings.setting_controls import ScrollSafeDoubleSpinBox
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox

APP = QApplication.instance() or QApplication([])


class _LinkHarness:
    """화질 기준값, 예상 출력 비트레이트 두 입력과 링크를 묶은 시험용 묶음"""

    def __init__(self, encoder: str | None = "hevc_nvenc") -> None:
        self.encoder = encoder
        self.notices: list[str] = []
        self.quality = ScrollSafeDoubleSpinBox()
        self.quality.setRange(BASELINE_CQ_MIN, BASELINE_CQ_MAX)
        self.quality.setSingleStep(QUALITY_STEP)
        self.quality.setDecimals(1)
        self.bitrate = CustomIntegerSpinBox(
            minimum=0, maximum=1, step=BITRATE_STEP_KBPS, value=0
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
        self.assertEqual(low, round(expected_output_kbps_for_quality(BASELINE_CQ_MAX, "hevc_nvenc")))
        self.assertEqual(high, round(expected_output_kbps_for_quality(BASELINE_CQ_MIN, "hevc_nvenc")))
        self.assertLess(low, high)

    def test_encoder_changes_the_range(self) -> None:
        """인코더가 바뀌면 같은 화질 기준값의 비트레이트 범위도 달라지는지 검증"""
        self.assertNotEqual(
            bitrate_range_for_encoder("hevc_nvenc"),
            bitrate_range_for_encoder("libx264"),
        )


class SnapQualityTests(unittest.TestCase):
    """비트레이트에서 되돌린 화질 기준값의 눈금 맞춤 검증"""

    def test_rounds_to_half_step(self) -> None:
        """화질 기준값이 0.5 눈금으로 반올림되는지 검증"""
        self.assertEqual(snap_quality(22.24), 22.0)
        self.assertEqual(snap_quality(22.26), 22.5)

    def test_clamps_to_baseline_bounds(self) -> None:
        """범위를 벗어난 값이 화질 기준값 허용 범위로 잘리는지 검증"""
        self.assertEqual(snap_quality(5.0), BASELINE_CQ_MIN)
        self.assertEqual(snap_quality(99.0), BASELINE_CQ_MAX)


class LinkSyncTests(unittest.TestCase):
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
            round(expected_output_kbps_for_quality(18.0, "hevc_nvenc")),
        )

    def test_bitrate_edit_stores_the_matching_quality(self) -> None:
        """예상 출력 비트레이트를 바꾸면 화질 기준값이 0.5 눈금 값으로 함께 바뀌는지 검증"""
        harness = _LinkHarness()
        target_kbps = 4000
        harness.bitrate.setValue(target_kbps)
        expected_quality = snap_quality(
            quality_for_expected_output_kbps(float(target_kbps), "hevc_nvenc")
        )
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=1)
        # - 다시 표시한 비트레이트는 저장된 화질 기준값에서 계산한 값이라 왕복해도 화질 기준값이 흔들리지 않음
        self.assertEqual(
            harness.bitrate.value(),
            round(expected_output_kbps_for_quality(expected_quality, "hevc_nvenc")),
        )
        harness.bitrate.setValue(harness.bitrate.value())
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=1)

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
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=1)
        self.assertEqual(
            harness.bitrate.value(),
            round(expected_output_kbps_for_quality(expected_quality, "hevc_nvenc")),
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
            round(expected_output_kbps_for_quality(expected_quality, "libx264")),
        )

    def test_typing_is_discarded_when_the_quality_changes_from_outside(self) -> None:
        """입력 중에 화질 기준값이 바깥에서 바뀌면 낡은 글자를 버리고 새 화질 기준값 표시로 채우는지 검증"""
        harness = _LinkHarness()
        self._type(harness, "4000")
        harness.quality.setValue(19.0)
        self.assertEqual(
            harness.bitrate.value(),
            round(expected_output_kbps_for_quality(19.0, "hevc_nvenc")),
        )
        harness.bitrate.edit.editingFinished.emit()
        self.assertAlmostEqual(harness.quality.value(), 19.0, places=1)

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
            round(expected_output_kbps_for_quality(BASELINE_CQ_DEFAULT, "libx264")),
        )
        harness.bitrate.edit.editingFinished.emit()
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_DEFAULT, places=1)
        self.assertLessEqual(new_low, harness.bitrate.value())

    def test_step_while_typing_uses_the_stepped_value_not_the_old_display(self) -> None:
        """입력 중 증감 조작을 하면 입력 중이던 글자 대신 증감된 값을 확정하는지 검증"""
        harness = _LinkHarness()
        self._type(harness, "4000")
        harness.bitrate.stepDown()
        stepped = 4000 - BITRATE_STEP_KBPS
        expected_quality = snap_quality(
            quality_for_expected_output_kbps(float(stepped), "hevc_nvenc")
        )
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=1)
        expected_display = round(
            expected_output_kbps_for_quality(expected_quality, "hevc_nvenc")
        )
        self.assertEqual(harness.bitrate.value(), expected_display)
        self.assertEqual(harness.bitrate.edit.text(), str(expected_display))
        # - 입력 중이던 4000이 그대로 확정되지 않았음을 확인(확정됐다면 화질 기준값이 22.0 그대로)
        self.assertNotAlmostEqual(harness.quality.value(), BASELINE_CQ_DEFAULT, places=1)

    def test_rounding_does_not_drift_over_repeated_edits(self) -> None:
        """같은 비트레이트를 여러 번 다시 넣어도 화질 기준값이 한 방향으로 밀리지 않는지 검증"""
        harness = _LinkHarness()
        harness.bitrate.setValue(2500)
        first = harness.quality.value()
        for _ in range(5):
            harness.bitrate.setValue(harness.bitrate.value())
        self.assertAlmostEqual(harness.quality.value(), first, places=1)

    def test_one_step_up_moves_quality_one_notch_to_higher_quality(self) -> None:
        """기본값에서 한 단계 올리면 화질 기준값이 한 눈금 낮아지고 표시 비트레이트가 커지는지 검증"""
        harness = _LinkHarness()
        before_display = harness.bitrate.value()
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_DEFAULT, places=1)
        harness.bitrate.stepUp()
        self.assertAlmostEqual(
            harness.quality.value(), BASELINE_CQ_DEFAULT - QUALITY_STEP, places=1
        )
        self.assertGreater(harness.bitrate.value(), before_display)
        self.assertEqual(
            harness.bitrate.value(),
            round(
                expected_output_kbps_for_quality(
                    BASELINE_CQ_DEFAULT - QUALITY_STEP, "hevc_nvenc"
                )
            ),
        )

    def test_one_step_down_moves_quality_one_notch_to_lower_quality(self) -> None:
        """기본값에서 한 단계 내리면 화질 기준값이 한 눈금 높아지고 표시 비트레이트가 작아지는지 검증"""
        harness = _LinkHarness()
        before_display = harness.bitrate.value()
        harness.bitrate.stepDown()
        self.assertAlmostEqual(
            harness.quality.value(), BASELINE_CQ_DEFAULT + QUALITY_STEP, places=1
        )
        self.assertLess(harness.bitrate.value(), before_display)
        self.assertEqual(
            harness.bitrate.value(),
            round(
                expected_output_kbps_for_quality(
                    BASELINE_CQ_DEFAULT + QUALITY_STEP, "hevc_nvenc"
                )
            ),
        )

    def test_typed_input_still_uses_the_bitrate_inverse(self) -> None:
        """직접 입력한 값을 확정하면 증감 보정 없이 비트레이트 역산 값으로 화질 기준값을 정하는지 검증"""
        harness = _LinkHarness()
        edit = harness.bitrate.edit
        edit.selectAll()
        edit.insert("4800")
        edit.editingFinished.emit()
        expected_quality = snap_quality(
            quality_for_expected_output_kbps(4800.0, "hevc_nvenc")
        )
        self.assertAlmostEqual(harness.quality.value(), expected_quality, places=1)
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_DEFAULT, places=1)
        self.assertEqual(
            harness.bitrate.value(),
            round(expected_output_kbps_for_quality(expected_quality, "hevc_nvenc")),
        )

    def test_repeated_steps_stop_at_the_quality_range_ends(self) -> None:
        """같은 방향으로 계속 증감해도 화질 기준값이 허용 범위를 넘지 않는지 검증"""
        harness = _LinkHarness()
        for _ in range(60):
            harness.bitrate.stepDown()
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_MAX, places=1)
        self.assertGreaterEqual(harness.bitrate.value(), harness.bitrate.minimum())
        harness = _LinkHarness()
        for _ in range(60):
            harness.bitrate.stepUp()
        self.assertAlmostEqual(harness.quality.value(), BASELINE_CQ_MIN, places=1)
        self.assertLessEqual(harness.bitrate.value(), harness.bitrate.maximum())

    def test_bitrate_range_follows_the_encoder(self) -> None:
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
        self.assertAlmostEqual(harness.quality.value(), 20.0, places=1)
        self.assertNotEqual(harness.bitrate.value(), before)
        self.assertEqual(
            harness.bitrate.value(),
            round(expected_output_kbps_for_quality(20.0, "libx264")),
        )


class InputCorrectionNoticeTests(unittest.TestCase):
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
        self.assertIn("0.5 단위", harness.notice)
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

"""상단 요약 카드의 재계산 중 배지와 흐림 표시를 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QApplication, QGraphicsOpacityEffect

from src.core.config import SAVINGS_BASIS_ENCODE
from src.core.models import SavingsSummary
from src.core.smart_action import SmartAction
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.stylesheet import build_stylesheet
from src.gui.widgets.bento_dashboard import CALC_BADGE_TEXT, BentoCard, BentoDashboard
from tests._factories import make_eval, make_report, make_video

_APP = QApplication.instance() or QApplication([])
_REEVALUATING_OPACITY = 0.55


def _wheel_event(dx: int, dy: int) -> QWheelEvent:
    """가로/세로 휠 이동량만 가진 휠 이벤트"""
    return QWheelEvent(
        QPointF(10.0, 10.0),
        QPointF(10.0, 10.0),
        QPoint(0, 0),
        QPoint(dx, dy),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )


def _opacity(label: object) -> float:
    """라벨에 걸린 불투명도 효과의 값"""
    effect = label.graphicsEffect()  # type: ignore[attr-defined]
    assert isinstance(effect, QGraphicsOpacityEffect)
    return effect.opacity()


class BentoCardReevaluatingTests(unittest.TestCase):
    """카드의 재계산 중 배지와 흐림 표시가 켜고 꺼지는지 검증"""

    def setUp(self) -> None:
        self.card = BentoCard("분석한 영상", "총 4개", "인코딩 1개, 보존 3개")
        self.addCleanup(self.card.deleteLater)

    def test_badge_is_hidden_until_reevaluating(self) -> None:
        """처음에는 배지가 숨겨져 있고 흐림 효과도 없는지 검증"""
        self.assertTrue(self.card.calc_badge.isHidden())
        self.assertFalse(self.card.reevaluating)

    def test_reevaluating_shows_badge_and_dims_values(self) -> None:
        """재계산 중이면 승인 문구 배지를 띄우고 값과 보조 줄을 흐리게 하는지 검증"""
        self.card.set_reevaluating(True)
        self.assertFalse(self.card.calc_badge.isHidden())
        self.assertEqual(self.card.calc_badge.text(), CALC_BADGE_TEXT)
        self.assertTrue(self.card.reevaluating)
        self.assertAlmostEqual(_opacity(self.card.value_label), _REEVALUATING_OPACITY)
        self.assertAlmostEqual(_opacity(self.card.sub_label), _REEVALUATING_OPACITY)

    def test_finish_hides_badge_and_keeps_previous_values(self) -> None:
        """끝나면 배지를 숨기고 이전 수치를 그대로 둔 채 불투명도만 되돌리는지 검증"""
        self.card.set_reevaluating(True)
        self.card.set_reevaluating(False)
        self.assertTrue(self.card.calc_badge.isHidden())
        self.assertEqual(self.card.value_label.text(), "총 4개")
        self.assertEqual(self.card.sub_label.text(), "인코딩 1개, 보존 3개")
        self.assertAlmostEqual(_opacity(self.card.value_label), 1.0)
        self.assertAlmostEqual(_opacity(self.card.sub_label), 1.0)


class BentoDashboardReevaluatingTests(unittest.TestCase):
    """4개 카드를 한 번에 재계산 중 상태로 바꾸는지 검증"""

    def setUp(self) -> None:
        self.dashboard = BentoDashboard()
        self.addCleanup(self.dashboard.deleteLater)

    def _cards(self) -> tuple[BentoCard, ...]:
        return (
            self.dashboard.card_files,
            self.dashboard.card_net_saved,
            self.dashboard.card_workload,
            self.dashboard.card_excluded,
        )

    def test_set_reevaluating_toggles_every_card(self) -> None:
        """일괄 전환이 4개 카드의 배지와 흐림을 모두 바꾸는지 검증"""
        self.dashboard.set_reevaluating(True)
        for card in self._cards():
            self.assertTrue(card.reevaluating)
            self.assertAlmostEqual(_opacity(card.value_label), _REEVALUATING_OPACITY)
        self.dashboard.set_reevaluating(False)
        for card in self._cards():
            self.assertFalse(card.reevaluating)
            self.assertAlmostEqual(_opacity(card.value_label), 1.0)

    def test_badge_toggle_does_not_change_size_hints(self) -> None:
        """배지가 켜지고 꺼져도 카드와 대시보드 크기 힌트가 그대로인지 검증

        - 배지가 제목 줄 폭을 차지하면 좁은 창에서 카드 폭과 가로 스크롤 범위가 흔들림
        """
        hint_before = self.dashboard.sizeHint()
        card_before = self.dashboard.card_workload.minimumSizeHint()
        self.dashboard.set_reevaluating(True)
        _APP.processEvents()
        self.assertEqual(self.dashboard.sizeHint(), hint_before)
        self.assertEqual(self.dashboard.card_workload.minimumSizeHint(), card_before)
        self.dashboard.set_reevaluating(False)
        _APP.processEvents()
        self.assertEqual(self.dashboard.sizeHint(), hint_before)
        self.assertEqual(self.dashboard.card_workload.minimumSizeHint(), card_before)

    def test_badge_stylesheet_uses_palette_tokens(self) -> None:
        """배지 스타일이 두 테마 팔레트 토큰으로 만들어지는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            self.assertIn("QLabel#CardCalcBadge", qss)
            self.assertIn(palette.subtitle_bg, qss)
            self.assertIn(palette.accent_blue, qss)


class BentoDashboardLayoutTests(unittest.TestCase):
    """대시보드의 크기 힌트, 보고서 반영, 초기화, 휠 스크롤, 드래그 처리를 검증"""

    def setUp(self) -> None:
        self.dashboard = BentoDashboard()
        self.addCleanup(self.dashboard.deleteLater)

    def test_size_hints_keep_a_usable_minimum_width(self) -> None:
        """최소 폭이 창 축소를 가로막지 않고 권장 크기는 카드 내용을 담는지 검증"""
        self.assertGreater(self.dashboard.minimumSizeHint().width(), 0)
        self.assertGreater(self.dashboard.sizeHint().width(), 0)
        self.assertGreater(self.dashboard.card_files.minimumSizeHint().width(), 0)

    def test_reset_puts_every_card_back_to_placeholder_values(self) -> None:
        """초기화가 네 카드를 대기 문구로 되돌리고 미측정 값을 0이 아닌 -로 두는지 검증"""
        self.dashboard.reset()
        self.assertEqual(self.dashboard.card_files.value_label.text(), "-")
        self.assertEqual(self.dashboard.card_files.sub_label.text(), "폴더 분석 대기 중")
        self.assertEqual(
            self.dashboard.card_files.toolTip(),
            "폴더를 분석하면 인코딩할 영상 수를 표시합니다.",
        )
        self.assertEqual(self.dashboard.card_net_saved.value_label.text(), "-")
        self.assertEqual(
            self.dashboard.card_net_saved.toolTip(),
            "과화질 인코딩 절약에서 키프레임 인코딩 증가분을 뺀 순 절약량입니다.",
        )
        self.assertEqual(self.dashboard.card_workload.value_label.text(), "-")
        self.assertEqual(
            self.dashboard.card_workload.sub_label.text(), "대상 재생 길이 집계 대기"
        )
        self.assertEqual(
            self.dashboard.card_workload.toolTip(),
            "동시 인코딩을 가정한 예상 시간입니다.",
        )
        self.assertEqual(self.dashboard.card_excluded.value_label.text(), "-")
        self.assertEqual(self.dashboard.card_excluded.sub_label.text(), "제외 영상 집계 대기")
        self.assertEqual(
            self.dashboard.card_excluded.toolTip(),
            "절약 효과가 작아 인코딩에서 제외한 과화질 영상 수입니다.",
        )
        self.assertNotIn("0.00 GB 절약", self.dashboard.card_net_saved.value_label.text())
        self.assertNotIn("0개", self.dashboard.card_files.value_label.text())

    def test_card_one_counts_preserved_videos_per_reason(self) -> None:
        """인코딩 대상 카드가 전체와 보존 수를 보이고 보존 사유를 사유별로 세는지 검증"""
        report = make_report(
            [
                make_eval(video=make_video(filename="a.mp4")),
                make_eval(
                    video=make_video(filename="b.mp4"),
                    smart_action=SmartAction.PASS_OPTIMAL,
                ),
                make_eval(
                    video=make_video(filename="c.mp4"),
                    smart_action=SmartAction.PASS_LOW_SAVED,
                ),
            ]
        )
        self.dashboard.update_from_report(report)
        self.assertEqual(self.dashboard.card_files.value_label.text(), "1개")
        self.assertEqual(self.dashboard.card_files.sub_label.text(), "전체 3개, 보존 2개")
        tooltip = self.dashboard.card_files.toolTip()
        self.assertIn("• 적정: 1개", tooltip)
        self.assertIn("• 절약 미달: 1개", tooltip)

    def test_card_three_shows_estimate_slots_measurement_and_sum(self) -> None:
        """인코딩 예상 시간 카드가 동시 인코딩 수, 측정 시간, 영상별 합계를 보이는지 검증"""
        report = make_report(
            [make_eval(video=make_video(filename="a.mp4"))],
            total_estimated_encode_sec=700.0,
            estimated_encode_sum_sec=1500.0,
            measurement_estimate_sec=300.0,
            concurrent_slots=3,
            savings_rate_mb_per_min=21.7,
        )
        self.dashboard.update_from_report(report)
        self.assertEqual(self.dashboard.card_workload.value_label.text(), "약 11분")
        self.assertEqual(
            self.dashboard.card_workload.sub_label.text(), "동시 인코딩 3개 기준"
        )
        tooltip = self.dashboard.card_workload.toolTip()
        self.assertIn("동시 인코딩 3개", tooltip)
        self.assertIn("품질 측정 약 5분", tooltip)
        self.assertIn("영상별 예상 시간 합계: 25분", tooltip)
        self.assertIn("재생 시간 1분당", tooltip)

    def test_card_three_omits_measurement_when_zero_and_uses_encode_basis(self) -> None:
        """측정 시간이 0이면 그 줄을 빼고, 인코딩 시간 기준이면 그 기준을 적는지 검증"""
        report = make_report(
            [make_eval(video=make_video(filename="a.mp4"))],
            total_estimated_encode_sec=100.0,
            measurement_estimate_sec=0.0,
            savings_rate_basis=SAVINGS_BASIS_ENCODE,
        )
        self.dashboard.update_from_report(report)
        tooltip = self.dashboard.card_workload.toolTip()
        self.assertNotIn("품질 측정", tooltip)
        self.assertIn("예상 인코딩 시간 1분당", tooltip)

    def test_card_three_without_targets_shows_placeholder(self) -> None:
        """인코딩 대상이 없으면 예상 시간 카드가 대기 문구를 보이는지 검증"""
        report = make_report(
            [
                make_eval(
                    video=make_video(filename="a.mp4"),
                    smart_action=SmartAction.PASS_OPTIMAL,
                )
            ]
        )
        self.dashboard.update_from_report(report)
        self.assertEqual(self.dashboard.card_workload.value_label.text(), "-")
        self.assertEqual(self.dashboard.card_workload.sub_label.text(), "인코딩 대상 없음")

    def test_negative_net_saving_reads_as_increase(self) -> None:
        """순 변화가 늘어난 보고서는 음수 절약이 아니라 증가로 표기하는지 검증"""
        report = make_report(
            [make_eval(video=make_video(filename="a.mp4"))],
            net_saved_mb=-512.0,
        )
        self.dashboard.update_from_report(report)
        text = self.dashboard.card_net_saved.value_label.text()
        self.assertIn("GB 증가", text)
        self.assertNotIn("-", text.split("GB")[0])
        self.assertNotIn("절약", text)

    def test_update_from_report_fills_all_cards(self) -> None:
        """평가 결과가 네 카드의 값과 보조 줄을 채우고 툴팁을 남기는지 검증"""
        report = make_report(
            [
                make_eval(video=make_video(filename="a.mp4")),
                make_eval(video=make_video(filename="b.mp4"), smart_action=SmartAction.PASS_OPTIMAL),
            ]
        )
        self.dashboard.update_from_report(report)
        self.assertEqual(self.dashboard.card_files.title_label.text(), "인코딩 대상")
        self.assertEqual(self.dashboard.card_net_saved.title_label.text(), "예상 순 용량 절약")
        self.assertEqual(self.dashboard.card_workload.title_label.text(), "인코딩 예상 시간")
        self.assertEqual(self.dashboard.card_excluded.title_label.text(), "제외된 과화질")
        self.assertEqual(self.dashboard.card_files.value_label.text(), "1개")
        self.assertEqual(self.dashboard.card_files.sub_label.text(), "전체 2개, 보존 1개")
        self.assertIn("GB 절약", self.dashboard.card_net_saved.value_label.text())
        self.assertTrue(self.dashboard.card_workload.toolTip())

    def test_card_four_without_excluded_shows_zero(self) -> None:
        """제외 영상이 없으면 0개와 제외 영상 없음 문구를 보이는지 검증"""
        report = make_report([make_eval(video=make_video(filename="a.mp4"))])
        self.dashboard.update_from_report(report)
        self.assertEqual(self.dashboard.card_excluded.value_label.text(), "0개")
        self.assertEqual(self.dashboard.card_excluded.sub_label.text(), "제외 영상 없음")

    def _excluded_report(self, saved_sec: float):
        summary = SavingsSummary(
            min_saved_mb=5.0,
            min_mb_per_min=3.0,
            exempt_saved_mb=50.0,
            encode_duration_sec=600.0,
            low_saved_count=2,
            low_per_min_count=1,
            excluded_over_duration_sec=180.0,
            excluded_over_potential_saved_mb=38.2,
        )
        return make_report(
            [make_eval(video=make_video(filename="a.mp4"))],
            savings_summary=summary,
            excluded_saved_sec=saved_sec,
            concurrent_slots=2,
        )

    def test_card_four_shows_excluded_count_saved_time_and_forgone_size(self) -> None:
        """제외 카드가 개수, 단축 시간, 포기한 용량을 보이는지 검증"""
        self.dashboard.update_from_report(self._excluded_report(900.0))
        self.assertEqual(self.dashboard.card_excluded.value_label.text(), "3개")
        self.assertEqual(
            self.dashboard.card_excluded.sub_label.text(), "15분 단축, 38.2 MB 포기"
        )
        tooltip = self.dashboard.card_excluded.toolTip()
        self.assertIn("동시 인코딩 2개", tooltip)
        self.assertIn("• 제외한 영상의 재생 길이: 3분", tooltip)
        self.assertIn("• 절약 미달: 2개", tooltip)
        self.assertIn("• 분당 미달: 1개", tooltip)

    def test_card_four_says_no_reduction_under_one_second(self) -> None:
        """제외 영상이 빈 슬롯에 들어가 단축이 1초 미만이면 단축 없음으로 보이는지 검증"""
        self.dashboard.update_from_report(self._excluded_report(0.4))
        self.assertEqual(
            self.dashboard.card_excluded.sub_label.text(), "단축 없음, 38.2 MB 포기"
        )

    def test_update_content_keeps_previous_tooltip_when_blank(self) -> None:
        """툴팁이 비면 이전 툴팁을 그대로 두는지 검증"""
        card = self.dashboard.card_files
        card.update_content("1개", "보조", tooltip="설명")
        card.update_content("2개", "보조2")
        self.assertEqual(card.toolTip(), "설명")
        self.assertEqual(card.value_label.text(), "2개")

    def test_wheel_is_ignored_when_there_is_nothing_to_scroll(self) -> None:
        """가로 스크롤 여지가 없으면 휠 이벤트를 소비하지 않는지 검증"""
        self.assertFalse(self.dashboard._handle_wheel_scroll(_wheel_event(0, 0)))

    def test_wheel_scrolls_the_dashboard_horizontally(self) -> None:
        """가로 스크롤 여지가 있으면 휠 이동이 스크롤 값을 바꾸는지 검증"""
        self.dashboard.resize(120, 120)
        self.dashboard._content.setMinimumWidth(2000)
        self.dashboard.show()
        self.addCleanup(self.dashboard.hide)
        bar = self.dashboard._scroll_area.horizontalScrollBar()
        assert bar is not None
        bar.setValue(100)
        self.assertTrue(self.dashboard._handle_wheel_scroll(_wheel_event(0, -120)))
        self.assertGreater(bar.value(), 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)

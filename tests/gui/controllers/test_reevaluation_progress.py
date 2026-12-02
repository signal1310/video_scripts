"""재계산 진행을 카드 배지와 하단 진행 표시에 반영하는지 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.gui.controllers.reevaluation_progress import ReevaluationProgress
from src.gui.widgets.bento_dashboard import BentoDashboard
from src.gui.widgets.footer_bar import REEVALUATION_STATUS_TEXT, FooterBar

_APP = QApplication.instance() or QApplication([])


class _Clock:
    """경과 시간을 직접 밀어 추정 문구를 결정적으로 검증하는 시계"""

    def __init__(self) -> None:
        self.now: float = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        """경과 시간을 더함"""
        self.now += seconds


class ReevaluationProgressTests(unittest.TestCase):
    """시작, 진행, 완료가 카드와 하단 표시에 반영되는지 검증"""

    def setUp(self) -> None:
        self.dashboard = BentoDashboard()
        self.addCleanup(self.dashboard.deleteLater)
        self.footer_bar = FooterBar()
        self.addCleanup(self.footer_bar.deleteLater)
        self.clock = _Clock()
        self.progress = ReevaluationProgress(self.dashboard, self.footer_bar, self.clock)

    def test_start_shows_badges_and_status_line(self) -> None:
        """시작하면 4개 카드가 재계산 중이 되고 하단 상태 줄과 진행 막대가 뜨는지 검증"""
        self.progress.start()
        self.assertTrue(self.dashboard.card_files.reevaluating)
        self.assertTrue(self.dashboard.card_excluded.reevaluating)
        self.assertEqual(self.footer_bar.lbl_status.text(), REEVALUATION_STATUS_TEXT)
        self.assertFalse(self.footer_bar.progress_bar.isHidden())
        self.assertEqual(self.footer_bar.progress_bar.value(), 0)
        self.assertEqual(self.footer_bar.progress_bar.format(), "%p%, 남은 시간 계산 중")

    def test_update_sets_percent_and_never_goes_back(self) -> None:
        """진행이 퍼센트로 환산되고 뒤로 들어온 진행에도 막대가 후퇴하지 않는지 검증"""
        self.progress.start()
        self.progress.update(5, 10)
        self.assertEqual(self.footer_bar.progress_bar.value(), 50)
        self.progress.update(2, 10)
        self.assertEqual(self.footer_bar.progress_bar.value(), 50)
        self.progress.update(10, 10)
        self.assertEqual(self.footer_bar.progress_bar.value(), 100)

    def test_update_with_no_videos_stays_at_zero(self) -> None:
        """전체 수가 0이면 퍼센트를 0으로 두는지 검증"""
        self.progress.start()
        self.progress.update(0, 0)
        self.assertEqual(self.footer_bar.progress_bar.value(), 0)

    def test_estimate_text_appears_after_two_samples(self) -> None:
        """표본이 쌓이면 남은 시간과 툴팁이 진행 막대에 표시되는지 검증"""
        self.progress.start()
        self.progress.update(4, 40)
        self.clock.advance(4.0)
        self.progress.update(8, 40)
        self.assertIn("남음", self.footer_bar.progress_bar.format())
        tooltip = self.footer_bar.progress_bar.toolTip()
        self.assertIn("경과", tooltip)
        self.assertIn("분석 속도", tooltip)

    def test_finish_restores_cards_and_clears_footer(self) -> None:
        """완료하면 카드 배지와 하단 재계산 표시가 모두 사라지는지 검증"""
        self.progress.start()
        self.progress.update(3, 4)
        self.progress.finish()
        self.assertFalse(self.dashboard.card_files.reevaluating)
        self.assertEqual(self.footer_bar.lbl_status.text(), "")
        self.assertTrue(self.footer_bar.progress_bar.isHidden())
        self.assertEqual(self.footer_bar.progress_bar.value(), 0)
        self.assertEqual(self.footer_bar.progress_bar.format(), "")

    def test_progress_waits_while_busy_work_owns_the_bar(self) -> None:
        """일반 작업이 진행 막대를 쓰는 동안에는 재계산 표시가 덮지 않고, 끝나면 다시 그리는지 검증"""
        self.footer_bar.set_busy(True, "분석 중...")
        self.progress.start()
        self.progress.update(2, 4)
        self.assertEqual(self.footer_bar.lbl_status.text(), "분석 중...")
        self.footer_bar.set_busy(False)
        self.assertEqual(self.footer_bar.lbl_status.text(), REEVALUATION_STATUS_TEXT)
        self.assertEqual(self.footer_bar.progress_bar.value(), 50)

    def test_first_update_keeps_the_pending_remaining_text(self) -> None:
        """표본이 없을 때 첫 update도 `남은 시간 계산 중`을 유지하는지 검증"""
        self.progress.start()
        self.progress.update(4, 40)
        self.assertEqual(self.footer_bar.progress_bar.format(), "%p%, 남은 시간 계산 중")
        self.assertIn("경과", self.footer_bar.progress_bar.toolTip())

    def test_restart_keeps_the_current_percent_instead_of_resetting(self) -> None:
        """진행 중에 새 재계산을 시작해도 막대가 0%로 되돌아가지 않는지 검증"""
        self.progress.start()
        self.progress.update(6, 10)
        self.assertEqual(self.footer_bar.progress_bar.value(), 60)

        restarted = ReevaluationProgress(self.dashboard, self.footer_bar, self.clock)
        restarted.start()
        self.assertEqual(restarted._last_pct, 60)
        self.assertEqual(self.footer_bar.progress_bar.value(), 60)
        restarted.update(1, 10)
        self.assertEqual(self.footer_bar.progress_bar.value(), 60)
        restarted.update(8, 10)
        self.assertEqual(self.footer_bar.progress_bar.value(), 80)


if __name__ == "__main__":
    unittest.main(verbosity=2)

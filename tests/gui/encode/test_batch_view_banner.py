"""이번 배치 보기 막대의 문구, 복원 신호, 테마 적용 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QLabel

from src.gui.encode.batch_view_banner import (
    BANNER_SUMMARY_OBJECT_NAME,
    BANNER_TITLE_OBJECT_NAME,
    BANNER_TITLE_TEMPLATE,
    RESTORE_NAME,
    RESTORE_TIP,
    BatchViewBanner,
)
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE

_APP = QApplication.instance() or QApplication([])


class BatchViewBannerTests(unittest.TestCase):
    """막대가 배치 개수, 상태 요약, 복원 단추를 올바르게 다루는지 검증"""

    def setUp(self) -> None:
        self.banner = BatchViewBanner()
        self.addCleanup(self.banner.deleteLater)

    def test_summary_shows_batch_count_and_status_counts(self) -> None:
        """제목은 배치 전체 개수를, 두 번째 칸은 상태별 개수 문구를 보여 줌"""
        self.banner.set_summary(12, "실패 1, 진행 중 1, 대기 7, 완료 3")
        title = self.banner.findChild(QLabel, BANNER_TITLE_OBJECT_NAME)
        summary = self.banner.findChild(QLabel, BANNER_SUMMARY_OBJECT_NAME)
        assert title is not None and summary is not None
        self.assertEqual(title.text(), BANNER_TITLE_TEMPLATE.format(count=12))
        self.assertEqual(summary.text(), "실패 1, 진행 중 1, 대기 7, 완료 3")
        self.assertFalse(summary.isHidden())

        self.banner.set_summary(3, "")
        self.assertTrue(summary.isHidden())

    def test_restore_button_has_accessibility_text_and_emits(self) -> None:
        """닫기 단추의 접근성 이름, 툴팁이 승인 문구이고 누르면 복원 신호를 냄"""
        received: list[bool] = []
        self.banner.restore_requested.connect(lambda: received.append(True))
        self.assertEqual(self.banner.restore_button.accessibleName(), RESTORE_NAME)
        self.assertEqual(self.banner.restore_button.toolTip(), RESTORE_TIP)
        self.assertEqual(
            RESTORE_TIP,
            "이번 배치 보기를 닫고 이전 보기 상태를 되돌립니다.",
        )
        self.banner.restore_button.click()
        self.assertEqual(received, [True])

    def test_theme_uses_palette_tokens_for_both_modes(self) -> None:
        """다크와 라이트 팔레트 모두 막대 배경, 테두리, 요약 글자색을 그 팔레트 값으로 씀"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            self.banner.apply_theme(palette)
            sheet = self.banner.styleSheet()
            self.assertIn(palette.bg_elevated, sheet)
            self.assertIn(palette.accent_blue, sheet)
            self.assertIn(palette.fg_accent, sheet)


if __name__ == "__main__":
    unittest.main()

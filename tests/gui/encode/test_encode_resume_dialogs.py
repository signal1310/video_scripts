"""이어서 인코딩 확인 대화상자와 교체 포기 확인: 본문 문장, 선택 기록, 기록 밖 임시 파일 목록 표시, 모달 호출 경로

- 모달 실행은 exec를 대역으로 바꿔 즉시 반환하게 하고, 선택은 choose로 직접 기록
"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QDialog, QListWidget, QMessageBox, QPushButton, QWidget

from src.gui.encode import encode_resume_dialogs
from src.gui.encode.encode_resume_dialogs import (
    EXCLUDED_LINE,
    REPLACE_LINE,
    RESUME_LINE,
    RESUME_SCOPE_LINE,
    ResumeChoice,
    ResumeDialog,
    ask_forfeit,
    ask_resume,
    resume_body_lines,
)
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.service.encode.encode_resume import ResumeCount

_APP = QApplication.instance() or QApplication([])


class ResumeBodyTests(unittest.TestCase):
    """본문 문장: 제외 문장은 제외 영상이 있을 때만, 임시 파일 범위 문장은 항상"""

    def test_excluded_line_appears_only_when_something_is_excluded(self) -> None:
        with_excluded = resume_body_lines(ResumeCount(resumable=12, excluded=3))
        without = resume_body_lines(ResumeCount(resumable=12, excluded=0))
        self.assertIn(EXCLUDED_LINE.format(count=3), with_excluded)
        self.assertNotIn(EXCLUDED_LINE.format(count=3), without)
        self.assertEqual(with_excluded[-1], RESUME_SCOPE_LINE)
        self.assertEqual(without[-1], RESUME_SCOPE_LINE)

    def test_excluded_line_does_not_claim_the_source_changed(self) -> None:
        """제외 개수에는 인자 판이 바뀐 항목도 들어가므로 원본이 바뀌었다고 단정하지 않음"""
        line = EXCLUDED_LINE.format(count=3)
        self.assertNotIn("원본", line)
        self.assertNotIn("이어 하지 않음", line)
        self.assertIn("건너뜀", line)
        self.assertIn("3개", line)

    def test_replace_only_batch_does_not_say_zero_videos_can_be_resumed(self) -> None:
        """재개할 영상이 없고 교체 대기만 있으면 '0개 이어서 인코딩' 문장 대신 교체 대기 개수를 말함"""
        lines = resume_body_lines(ResumeCount(resumable=0, excluded=0, replace_pending=2))
        self.assertFalse(any("0개" in line for line in lines))
        self.assertIn(REPLACE_LINE.format(count=2), lines)


    def test_all_excluded_batch_keeps_the_current_lines(self) -> None:
        """재개 대상이 모두 제외된 배치는 지금처럼 재개 0개 문장과 제외 문장을 함께 보여 줌"""
        lines = resume_body_lines(ResumeCount(resumable=0, excluded=2, replace_pending=0))
        self.assertIn(RESUME_LINE.format(count=0), lines)
        self.assertIn(EXCLUDED_LINE.format(count=2), lines)


class ResumeDialogTests(unittest.TestCase):
    """대화상자 선택과 목록: 이어서 인코딩만 수락으로 닫히고, 기록 밖 목록은 스크롤 목록으로 보임"""

    def setUp(self) -> None:
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)

    def test_choosing_resume_accepts_and_the_others_reject(self) -> None:
        dialog = ResumeDialog(ResumeCount(resumable=1, excluded=0), [], self.parent)
        dialog.choose(ResumeChoice.LATER)
        self.assertEqual((dialog.choice, dialog.result()), (ResumeChoice.LATER, QDialog.DialogCode.Rejected))
        dialog.choose(ResumeChoice.RESUME)
        self.assertEqual((dialog.choice, dialog.result()), (ResumeChoice.RESUME, QDialog.DialogCode.Accepted))

    def test_unrecorded_parts_are_listed_in_a_scrollable_list(self) -> None:
        dialog = ResumeDialog(ResumeCount(resumable=1, excluded=0), ["a.part", "b.part"], self.parent)
        listings = dialog.findChildren(QListWidget)
        self.assertEqual([listing.count() for listing in listings], [2])

    def test_no_unrecorded_parts_means_no_list(self) -> None:
        dialog = ResumeDialog(ResumeCount(resumable=1, excluded=0), [], self.parent)
        self.assertEqual(dialog.findChildren(QListWidget), [])

    def test_dialog_applies_the_theme_stylesheet(self) -> None:
        """독립 확인 대화상자가 앱 테마 QSS를 받는지 검증"""
        dialog = ResumeDialog(ResumeCount(resumable=1, excluded=0), [], self.parent)
        self.addCleanup(dialog.deleteLater)
        dialog.apply_theme(LIGHT_PALETTE)
        self.assertIn(f"background-color: {LIGHT_PALETTE.bg_base};", dialog.styleSheet())
        dialog.apply_theme(DARK_PALETTE)
        self.assertIn(f"background-color: {DARK_PALETTE.bg_base};", dialog.styleSheet())


    def test_ask_resume_returns_the_chosen_value_from_the_modal_run(self) -> None:
        def _exec_choosing_discard(dialog: ResumeDialog) -> int:
            dialog.choose(ResumeChoice.DISCARD)
            return 0

        with mock.patch.object(ResumeDialog, "exec", new=_exec_choosing_discard):
            choice = ask_resume(self.parent, ResumeCount(resumable=1, excluded=0), [])
        self.assertIs(choice, ResumeChoice.DISCARD)

    def test_ask_resume_without_a_choice_keeps_the_batch(self) -> None:
        with mock.patch.object(ResumeDialog, "exec", return_value=0):
            choice = ask_resume(self.parent, ResumeCount(resumable=1, excluded=0), ["a.part"])
        self.assertIs(choice, ResumeChoice.LATER)

    def test_forfeit_without_clicking_forfeit_keeps_the_item(self) -> None:
        with mock.patch.object(QMessageBox, "exec", return_value=0):
            self.assertFalse(ask_forfeit(self.parent))

    def test_discard_replace_confirmation_asks_before_discarding(self) -> None:
        """결과 폐기 확인은 폐기 버튼을 만들고, 닫기나 취소는 거짓을 돌려줌"""
        from src.gui.encode.encode_resume_dialogs import ask_discard_replace

        with mock.patch.object(QMessageBox, "exec", return_value=0) as exec_box:
            self.assertFalse(ask_discard_replace(self.parent))
        exec_box.assert_called_once()

    def test_replace_designated_confirmation_explains_irreversible_replace(self) -> None:
        """그대로 교체 확인은 되돌릴 수 없는 교체를 알리고, 닫기나 취소는 거짓을 돌려줌"""
        from src.gui.encode import encode_resume_dialogs as module

        with (
            mock.patch.object(QMessageBox, "exec", return_value=0) as exec_box,
            mock.patch.object(QMessageBox, "setText") as set_text,
        ):
            self.assertFalse(module.ask_replace_designated(self.parent))
        exec_box.assert_called_once()
        self.assertEqual(module.REPLACE_DESIGNATED_BUTTON_TEXT, "그대로 교체")
        self.assertTrue(module.REPLACE_DESIGNATED_BODY.endswith("배치합니다."))
        self.assertTrue(module.REPLACE_DESIGNATED_BODY.startswith("결과 파일을 원본 자리에 배치해"))
        self.assertIn("되돌릴 수 없으며", module.REPLACE_DESIGNATED_BODY)
        self.assertTrue(set_text.called)


class ResumeCleanupChoiceTests(unittest.TestCase):
    """기록 밖 임시 파일이 있을 때만 정리 버튼이 있고, 누르면 정리 선택을 돌려줌"""

    def test_cleanup_button_appears_only_with_unrecorded_parts_and_returns_the_cleanup_choice(self) -> None:
        plain = ResumeDialog(ResumeCount(resumable=1, excluded=0), [])
        self.addCleanup(plain.deleteLater)
        self.assertEqual([b for b in plain.findChildren(QPushButton) if b.accessibleName() == "임시 파일 정리"], [])
        dialog = ResumeDialog(ResumeCount(resumable=1, excluded=0), ["/x/a.mp4.part"])
        self.addCleanup(dialog.deleteLater)
        cleanup = [b for b in dialog.findChildren(QPushButton) if b.accessibleName() == "임시 파일 정리"]
        self.assertEqual(len(cleanup), 1)
        cleanup[0].click()
        self.assertIs(dialog.choice, ResumeChoice.CLEANUP)


class ResumeUnrecordedRevealTests(unittest.TestCase):
    """기록 밖 목록을 더블클릭하면 그 파일의 위치를 탐색기에서 선택"""

    def test_unrecorded_list_double_click_reveals_the_file(self) -> None:
        dialog = ResumeDialog(ResumeCount(resumable=1, excluded=0), ["/x/a.mp4.part"])
        self.addCleanup(dialog.deleteLater)
        listing = dialog.findChildren(QListWidget)[0]
        with mock.patch.object(encode_resume_dialogs, "reveal_paths", return_value=0) as reveal:
            listing.itemDoubleClicked.emit(listing.item(0))
        reveal.assert_called_once_with(["/x/a.mp4.part"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

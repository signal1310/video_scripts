"""칩 필터 안에서 마지막 표시 행을 확인 처리하는 모든 경로의 고정 검증

- 컨트롤러 직접 경로, 미리보기 여백 편집기 끌기, 되돌리기/전체 화면 버튼 경로를 실제 표와 함께 확인
- 확인 아이콘이 보이고 칩이 켜진 상태를 유지하며, 칩을 끄면 고정이 풀리는지까지 검증
"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QToolButton

from src.core.config import ClassifierConfig
from src.core.models import ActiveFrame
from src.core.settings.ui_state import UiState
from src.gui.main_window import MainWindow
from src.gui.preview.preview_bindings import PreviewPolicy
from src.gui.preview.preview_controller import PreviewPositionMemory
from src.gui.preview.preview_info_items import PreviewVideoInfo
from src.gui.preview.video_preview_window import VideoPreviewWindow
from src.gui.table.frame_analysis_columns import (
    ACK_FULL,
    ACK_ICON_ACCESSIBLE_NAME,
    ACK_MANUAL,
    ACK_RESET,
)
from src.gui.table.table_model import VideoTableModel
from tests._gui_helpers import (
    make_playback_environment,
    make_window_presentation,
    release_media_sources,
)
from tests._gui_window_base import GuiWindowTestCase

_APP = QApplication.instance() or QApplication([])
_MANUAL_FRAME = ActiveFrame(1000, 600, 10, 10)


class ChipPinPathTests(GuiWindowTestCase):
    """칩별 마지막 표시 행 확인 처리 경로와 고정 수명 검증"""

    def _row_of(self, mw: MainWindow, filename: str) -> int:
        for row in range(mw.table_model.rowCount()):
            evaluation = mw.table_model.get_evaluation_row(row)
            assert evaluation is not None
            if evaluation.video.filename == filename:
                return row
        raise AssertionError(f"표에서 파일을 찾지 못함: {filename}")

    def _accessible_name(self, mw: MainWindow, filename: str) -> str | None:
        index = mw.table_model.index(self._row_of(mw, filename), VideoTableModel.COL_NAME)
        return mw.table_model.data(index, Qt.ItemDataRole.AccessibleTextRole)

    def _visible(self, mw: MainWindow) -> list[str]:
        return [ev.video.filename for ev in mw.proxy_model.iter_visible_evaluations()]

    def _primed_window(self, chip: str) -> tuple[MainWindow, str]:
        """칩 하나에 표시 행 한 개만 남긴 창과 그 파일명을 반환"""
        mw, _ = self._loaded_window()
        mw.frame_analysis._cache.cancel()
        review_name = self.videos[0].filename
        vary_name = self.videos[1].filename
        review = [review_name] if chip == "review" else []
        vary = [vary_name] if chip == "vary" else []
        mw.frame_analysis._result_state.flags.set(frozenset(review), frozenset(vary))
        mw.table_model.apply_frame_snapshot(
            review_flagged=review, vary_flagged=vary
        )
        mw.proxy_model.refilter()
        mw.filter_bar.set_review_flagged_count(len(review))
        mw.filter_bar.set_vary_flagged_count(len(vary))
        if chip == "review":
            mw.filter_bar.btn_review_filter.setChecked(True)
            return mw, review_name
        mw.filter_bar.btn_vary_filter.setChecked(True)
        return mw, vary_name

    def _evaluation(self, mw: MainWindow, filename: str):
        for ev in mw.table_model.evaluations:
            if ev.video.filename == filename:
                return ev
        raise AssertionError(f"평가 결과를 찾지 못함: {filename}")

    def _preview_window(self, mw: MainWindow, filename: str) -> VideoPreviewWindow:
        """실제 컨트롤러 저장 경로에 연결한 미리보기 여백 편집 창"""
        state = UiState(
            preview_volume=80,
            preview_playback_rate=1.0,
            preview_always_on_top=True,
        )
        window = VideoPreviewWindow(
            make_playback_environment(state),
            make_window_presentation(state),
            PreviewPositionMemory(),
            policy=PreviewPolicy(
                apply_manual_active_frame=lambda ev, frame: mw.frame_analysis.set_manual_active_frame(
                    [ev], frame
                ),
                apply_crop_exclusion=lambda ev, excluded: mw.frame_analysis.toggle_crop_exclusion(
                    [ev], excluded
                ),
                crop_enabled_provider=lambda: True,
            ),
        )
        self.addCleanup(window.close)
        self.addCleanup(release_media_sources, window)
        window.set_video_info(
            PreviewVideoInfo(self._evaluation(mw, filename), ClassifierConfig(), {}, 1)
        )
        window.show()
        _APP.processEvents()
        window._controls.crop_button.setChecked(True)
        _APP.processEvents()
        return window

    def _assert_pinned(
        self, mw: MainWindow, name: str, kind: str, *, chip: str
    ) -> None:
        self.assertTrue(mw.proxy_model.chip_filter_active)
        if chip == "review":
            self.assertTrue(mw.proxy_model.review_only)
        else:
            self.assertTrue(mw.proxy_model.vary_only)
        self.assertIn(name, self._visible(mw))
        self.assertEqual(mw.proxy_model.sticky_acknowledged(), {name: kind})
        self.assertEqual(mw.table_model.acknowledged_kind(name), kind)
        self.assertIn(ACK_ICON_ACCESSIBLE_NAME, self._accessible_name(mw, name) or "")

    def test_manual_frame_pins_the_last_vary_row(self) -> None:
        mw, name = self._primed_window("vary")
        mw.frame_analysis.set_manual_active_frame([self._evaluation(mw, name)], _MANUAL_FRAME)
        self._assert_pinned(mw, name, ACK_MANUAL, chip="vary")

    def test_manual_frame_pins_the_last_review_row(self) -> None:
        """같은 문제가 여백 확인 필요 칩에도 있는지 검증"""
        mw, name = self._primed_window("review")
        mw.frame_analysis.set_manual_active_frame([self._evaluation(mw, name)], _MANUAL_FRAME)
        self._assert_pinned(mw, name, ACK_MANUAL, chip="review")

    def test_manual_reset_pins_the_last_vary_row_as_reset(self) -> None:
        mw, name = self._primed_window("vary")
        mw.frame_analysis.set_manual_active_frame([self._evaluation(mw, name)], None)
        self._assert_pinned(mw, name, ACK_RESET, chip="vary")

    def test_crop_exclusion_pins_the_last_row_for_both_chips(self) -> None:
        for chip in ("review", "vary"):
            with self.subTest(chip=chip):
                mw, name = self._primed_window(chip)
                mw.frame_analysis.toggle_crop_exclusion(
                    [self._evaluation(mw, name)], True
                )
                self._assert_pinned(mw, name, ACK_FULL, chip=chip)

    def test_preview_commit_pins_the_last_vary_row(self) -> None:
        """미리보기 편집 세션의 저장 신호가 컨트롤러 고정 경로로 이어지는지 검증"""
        mw, name = self._primed_window("vary")
        window = self._preview_window(mw, name)
        window._crop.session.commit_requested.emit(_MANUAL_FRAME)
        self._assert_pinned(mw, name, ACK_MANUAL, chip="vary")

    def test_preview_reset_button_updates_the_pinned_kind(self) -> None:
        """수동 지정 뒤 되돌리기 버튼 경로가 이미 고정된 행의 확인 방법을 갱신하는지 검증"""
        mw, name = self._primed_window("vary")
        window = self._preview_window(mw, name)
        window._crop._on_commit(_MANUAL_FRAME)
        self._assert_pinned(mw, name, ACK_MANUAL, chip="vary")
        button = window.findChild(QToolButton, "PreviewCropResetButton")
        assert button is not None
        button.click()
        self._assert_pinned(mw, name, ACK_RESET, chip="vary")

    def test_preview_undo_to_auto_updates_the_pinned_kind(self) -> None:
        """미리보기 되돌리기 요청이 이미 고정된 행의 확인 방법을 자동 복귀로 바꾸는지 검증"""
        mw, name = self._primed_window("vary")
        window = self._preview_window(mw, name)
        window._crop.session.commit_requested.emit(_MANUAL_FRAME)
        self._assert_pinned(mw, name, ACK_MANUAL, chip="vary")
        window._crop.session.undo_requested.emit(None)
        self._assert_pinned(mw, name, ACK_RESET, chip="vary")

    def test_preview_keep_full_button_pins_the_last_row_as_full(self) -> None:
        for chip in ("review", "vary"):
            with self.subTest(chip=chip):
                mw, name = self._primed_window(chip)
                window = self._preview_window(mw, name)
                button = window.findChild(QToolButton, "PreviewCropFullButton")
                assert button is not None
                button.click()
                self._assert_pinned(mw, name, ACK_FULL, chip=chip)

    def test_turning_the_pinned_chip_off_releases_the_pin(self) -> None:
        for chip in ("review", "vary"):
            with self.subTest(chip=chip):
                mw, name = self._primed_window(chip)
                mw.frame_analysis.set_manual_active_frame(
                    [self._evaluation(mw, name)], _MANUAL_FRAME
                )
                self._assert_pinned(mw, name, ACK_MANUAL, chip=chip)
                button = (
                    mw.filter_bar.btn_review_filter
                    if chip == "review"
                    else mw.filter_bar.btn_vary_filter
                )
                button.click()
                self.assertFalse(mw.proxy_model.chip_filter_active)
                self.assertEqual(mw.proxy_model.sticky_acknowledged(), {})
                self.assertIsNone(mw.table_model.acknowledged_kind(name))
                self.assertIn(name, self._visible(mw))

    def test_unadjusted_rows_disappear_when_they_leave_the_chip_set(self) -> None:
        mw, _ = self._loaded_window()
        mw.frame_analysis._cache.cancel()
        adjusted = self.videos[0].filename
        other = self.videos[1].filename
        mw.frame_analysis._result_state.flags.set(frozenset(), frozenset({adjusted, other}))
        mw.table_model.apply_frame_snapshot(vary_flagged=[adjusted, other])
        mw.proxy_model.refilter()
        mw.filter_bar.set_vary_flagged_count(2)
        mw.filter_bar.btn_vary_filter.setChecked(True)
        mw.frame_analysis.set_manual_active_frame(
            [self._evaluation(mw, adjusted)], _MANUAL_FRAME
        )
        mw.table_model.apply_frame_snapshot(vary_flagged=[other])
        mw.proxy_model.refilter()
        self.assertIn(adjusted, self._visible(mw))
        self.assertIn(other, self._visible(mw))
        mw.table_model.apply_frame_snapshot(vary_flagged=[])
        mw.proxy_model.refilter()
        self.assertIn(adjusted, self._visible(mw))
        self.assertNotIn(other, self._visible(mw))


if __name__ == "__main__":
    unittest.main()

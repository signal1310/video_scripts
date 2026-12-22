"""표 가로 스크롤 위치와 포커스 행 복원의 저장, 지연 적용, 사용자 조작 뒤 해제를 검증하는 GUI 테스트"""

import os
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QAbstractSlider, QApplication

from src.core.config import ClassifierConfig
from src.core.evaluation.evaluator import VideoEvaluator
from src.core.models import VideoEvaluation
from src.core.settings.ui_state import UiLayoutState
from src.gui.table.table_grouping import filename_at_row
from src.gui.table.table_viewport_restore import (
    FOCUS_RESTORE_SETTLE_MS,
    VIEWPORT_RESTORE_DEADLINE_MS,
    TableViewportRestoreController,
    attach_viewport_restore,
    capture_viewport_state,
)
from src.gui.table.video_table_view import VideoTableView
from tests._factories import make_video
from tests._gui_helpers import GuiTestCase, wait_until

# 헤드리스 테스트 환경을 위한 오프스크린 설정
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APP = QApplication.instance() or QApplication([])

_ROW_COUNT: int = 120
_ROOT_DIR: str = "C:/work"
# - 모델 재구성 뒤 뷰포트 위치가 자리를 잡기를 기다리는 상한. 정착 시간보다 짧게 두어
#   이 대기가 포커스 예약 타이머를 울리지 않게 함
_LAYOUT_SETTLE_MS: int = 1000


def _evaluations(count: int = _ROW_COUNT) -> list[VideoEvaluation]:
    """파일명이 fNNN.mp4 꼴로 붙은 평가 결과 목록"""
    videos = [make_video(filename=f"f{index:03d}.mp4") for index in range(count)]
    return VideoEvaluator.evaluate_all(_ROOT_DIR, videos, ClassifierConfig()).evaluations


class TableViewportRestoreTests(GuiTestCase):
    """가로 스크롤 위치와 포커스 행의 저장과 복원을 검증"""

    def setUp(self) -> None:
        self.view = VideoTableView()
        self.view.resize(400, 300)
        self.view.show()
        self.addCleanup(self.view.close)
        self.evals = _evaluations()
        self.controller = attach_viewport_restore(self.view, UiLayoutState())

    def _load(self) -> None:
        self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
        # - 열 폭 계산이 이벤트 루프에서 끝나야 가로 스크롤 범위가 생기므로, 단발 processEvents 대신 그 범위를 기다림
        bar = self.view.horizontalScrollBar()
        assert bar is not None
        self.assertTrue(
            wait_until(lambda: bar.maximum() > 0, timeout_ms=_LAYOUT_SETTLE_MS),
            "행 반영 뒤 가로 스크롤 범위가 생기지 않음",
        )

    def test_capture_returns_zero_and_empty_name_for_empty_table(self) -> None:
        """행이 없으면 가로 스크롤 0과 빈 파일명을 저장함을 검증"""
        self.assertEqual(capture_viewport_state(self.view), (0, ""))

    def test_capture_reads_scroll_offset_and_focus_filename(self) -> None:
        """가로 스크롤 값과 포커스 행 파일명을 함께 저장함을 검증"""
        self._load()
        bar = self.view.horizontalScrollBar()
        assert bar is not None
        self.assertGreater(bar.maximum(), 0)
        # - 포커스 행 이동은 그 행이 보이도록 스크롤하므로 가로 위치는 그 뒤에 옮김
        self.view.set_current_row(7)
        bar.setValue(40)

        self.assertEqual(capture_viewport_state(self.view), (40, "f007.mp4"))

    def test_restore_applies_scroll_after_rows_arrive(self) -> None:
        """행이 아직 없을 때 예약한 가로 스크롤이 데이터 반영 뒤 적용됨을 검증"""
        self.controller.request(60, "")
        self._load()

        bar = self.view.horizontalScrollBar()
        assert bar is not None
        self.assertEqual(bar.value(), 60)
        self.assertIsNone(self.controller.pending_left)

    def test_scroll_beyond_range_clamps_into_range(self) -> None:
        """저장한 위치가 현재 스크롤 범위보다 크면 범위 안으로 잘림을 검증"""
        self.controller.request(10_000, "")
        self._load()

        bar = self.view.horizontalScrollBar()
        assert bar is not None
        self.assertGreater(bar.value(), 0)
        self.assertLessEqual(bar.value(), bar.maximum())

    def test_restore_moves_focus_without_touching_selection(self) -> None:
        """포커스 행을 파일명으로 복원하면서 선택은 그대로 두는지 검증"""
        self._load()
        self.view.select_filenames({"f001.mp4"})

        self.controller.request(0, "f042.mp4")
        _APP.processEvents()

        self.assertEqual(self.view.currentIndex().row(), 42)
        self.assertEqual(self.view.get_selected_filenames(), {"f001.mp4"})

    def test_restore_does_not_steal_keyboard_focus(self) -> None:
        """포커스 행 복원이 표에 키보드 포커스를 주지 않음을 검증"""
        self.view.clearFocus()
        self._load()

        attach_viewport_restore(self.view, UiLayoutState(table_current_filename="f042.mp4"))
        _APP.processEvents()

        self.assertEqual(self.view.currentIndex().row(), 42)
        self.assertIsNot(self.view.focusWidget(), self.view)

    def test_missing_focus_filename_keeps_current_row(self) -> None:
        """저장한 영상이 표에 없으면 포커스 행을 옮기지 않음을 검증"""
        self._load()
        self.view.set_current_row(3)

        attach_viewport_restore(self.view, UiLayoutState(table_current_filename="gone.mp4"))
        _APP.processEvents()

        self.assertEqual(self.view.currentIndex().row(), 3)

    def test_user_scroll_drops_the_pending_offset(self) -> None:
        """사용자가 스크롤바를 직접 움직이면 예약한 위치를 버림을 검증"""
        self.controller.request(60, "")
        bar = self.view.horizontalScrollBar()
        assert bar is not None
        bar.triggerAction(QAbstractSlider.SliderAction.SliderPageStepAdd)
        moved = bar.value()

        self.assertIsNone(self.controller.pending_left)

        self._load()
        # - 예약을 버렸으므로 데이터가 들어와도 사용자가 옮긴 위치에 머묾
        self.assertEqual(bar.value(), moved)

    def test_deadline_drops_offset_that_has_no_scroll_range(self) -> None:
        """행이 생겨도 스크롤 범위가 없으면 정한 시간 뒤 예약을 버림을 검증"""
        self.controller.request(60, "")
        self._load()
        bar = self.view.horizontalScrollBar()
        assert bar is not None
        bar.setMaximum(0)
        bar.setValue(0)

        self.controller.settle()

        self.assertIsNone(self.controller.pending_left)
        bar.setMaximum(500)
        _APP.processEvents()
        self.assertEqual(bar.value(), 0)

    def test_deadline_interval_is_bounded(self) -> None:
        """버리는 시각이 열 폭 계산 지연보다 여유 있게 길지 않음을 검증"""
        self.assertLessEqual(VIEWPORT_RESTORE_DEADLINE_MS, 3000)

    def test_attach_reuses_one_controller_per_view(self) -> None:
        """같은 표에 다시 연결해도 컨트롤러가 쌓이지 않음을 검증"""
        first = attach_viewport_restore(self.view, UiLayoutState())
        second = attach_viewport_restore(self.view, UiLayoutState())
        self.assertIs(first, second)

    def test_new_controller_starts_without_pending_restore(self) -> None:
        """새 컨트롤러는 예약 없이 만들어지고 해제는 예약을 모두 버림을 검증"""
        fresh = TableViewportRestoreController(self.view)
        self.assertIsNone(fresh.pending_left)
        fresh.request(30, "f001.mp4")
        fresh.release()
        self.assertIsNone(fresh.pending_left)
        self.assertEqual(self.view.currentIndex().row(), -1)

    def test_focus_survives_a_scroll_range_change_while_the_rows_are_being_reset(self) -> None:
        """행 초기화 도중 가로 스크롤 범위가 바뀌어도 저장한 포커스 행이 남음을 검증"""
        self.view.request_top_restore("f090.mp4", 90)
        attach_viewport_restore(self.view, UiLayoutState(table_current_filename="f010.mp4"))
        bar = self.view.horizontalScrollBar()
        assert bar is not None
        controller = self.view.top_restore
        scroll_row_to_top = controller._scroll_row_to_top

        def change_range_then_scroll(row: int) -> None:
            bar.rangeChanged.emit(bar.minimum(), bar.maximum())
            scroll_row_to_top(row)

        with patch.object(controller, "_scroll_row_to_top", change_range_then_scroll):
            self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
        _APP.processEvents()

        self.assertEqual(self._current_filename(), "f010.mp4")

    def test_focus_restores_when_saved_video_arrives_in_a_later_rebuild(self) -> None:
        """저장한 포커스 영상이 첫 행 집합에 없다가 뒤 재구성에서 들어오면 그때 포커스를 옮김을 검증"""
        self.controller.request(0, "f100.mp4")
        self.view.table_model.set_data_source(self.evals[:10], root_dir=_ROOT_DIR)
        _APP.processEvents()
        self.assertNotEqual(self._current_filename(), "f100.mp4")

        self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
        _APP.processEvents()

        self.assertEqual(self._current_filename(), "f100.mp4")

    def test_focus_reservation_is_dropped_when_the_settle_timer_fires(self) -> None:
        """정착 시간 타이머가 울리면 예약을 버려 뒤에 그 영상이 들어와도 포커스를 옮기지 않음을 검증"""
        self.controller.request(0, "f100.mp4")
        # - 저장한 영상이 없는 행 집합을 넣어 예약을 살린 채 정착 대기를 시작
        self.view.table_model.set_data_source(self.evals[:10], root_dir=_ROOT_DIR)
        _APP.processEvents()
        deadline = self.controller._focus_deadline
        self.assertTrue(deadline.isActive())
        self.assertTrue(deadline.isSingleShot())
        self.assertEqual(deadline.interval(), FOCUS_RESTORE_SETTLE_MS)

        deadline.timeout.emit()

        self.assertFalse(deadline.isActive())
        self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
        _APP.processEvents()

        self.assertNotEqual(self._current_filename(), "f100.mp4")

    def test_user_focus_change_drops_the_focus_reservation(self) -> None:
        """포커스 예약이 남은 채 사용자가 다른 행을 고르면 그 예약을 버림을 검증

        - 행이 이미 있으면 request가 곧바로 예약을 소비하므로, 저장한 영상이 없는 행 집합을
          먼저 넣어 예약을 살려 둔 채 사용자 선택을 흉내 냄
        """
        self.controller.request(0, "f100.mp4")
        self.view.table_model.set_data_source(self.evals[:10], root_dir=_ROOT_DIR)
        _APP.processEvents()
        self.assertNotEqual(self._current_filename(), "f100.mp4")
        self.assertTrue(self.controller._focus_deadline.isActive())

        self.view.set_current_row(3)

        self.assertFalse(self.controller._focus_deadline.isActive())
        self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
        _APP.processEvents()

        self.assertNotEqual(self._current_filename(), "f100.mp4")

    def test_focus_settle_time_is_bounded(self) -> None:
        """포커스 예약을 버리는 시각이 시작 복원 분석 간격보다 여유 있게 길지 않음을 검증"""
        self.assertLessEqual(FOCUS_RESTORE_SETTLE_MS, 10_000)
        self.assertGreater(FOCUS_RESTORE_SETTLE_MS, VIEWPORT_RESTORE_DEADLINE_MS)

    def test_release_drops_the_focus_reservation(self) -> None:
        """해제가 포커스 예약까지 버려 이후 재구성에서 포커스를 옮기지 않음을 검증"""
        self.controller.request(0, "f042.mp4")
        self.controller.release()

        self._load()

        self.assertNotEqual(self._current_filename(), "f042.mp4")

    def test_focus_restore_keeps_the_anchored_top_row_at_viewport_top(self) -> None:
        """저장한 포커스 행 복원이 살아 있는 맨 위 기준 스크롤을 덮어쓰지 않음을 검증"""
        self.view.request_top_restore("f090.mp4", 90)
        attach_viewport_restore(self.view, UiLayoutState(table_current_filename="f010.mp4"))
        self._load()
        _APP.processEvents()
        self.assertTrue(
            wait_until(lambda: self.view.rowAt(0) == 90, timeout_ms=_LAYOUT_SETTLE_MS),
            f"기준 영상이 맨 위에 오지 않음: {self.view.rowAt(0)}",
        )
        self.assertEqual(self._current_filename(), "f010.mp4")

        self.view.top_restore.settle()

        self.assertEqual(self.view.rowAt(0), 90)
        self.assertEqual(self.view.top_visible_row_key(), ("f090.mp4", 90))
        self.assertEqual(self._current_filename(), "f010.mp4")

    def test_fallback_focus_postponed_when_only_group_headers_exist(self) -> None:
        """모든 그룹이 접혀 영상 행이 없으면 대체 포커스를 머리글에 두지 않고 펼친 뒤 재구성에서 옮김"""
        self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
        self.view.group_model.set_group_by("folder")
        self.view.group_model.collapse_all_groups()
        _APP.processEvents()
        self.assertGreater(self.view.group_model.rowCount(), 0)
        self.assertTrue(
            all(
                self.view.group_model.is_group_row(row)
                for row in range(self.view.group_model.rowCount())
            )
        )
        attach_viewport_restore(
            self.view,
            UiLayoutState(table_current_filename="gone.mp4"),
            fallback_to_top=True,
        )
        _APP.processEvents()
        self.assertEqual(self.view.currentIndex().row(), -1)

        self.view.group_model.expand_all_groups()
        _APP.processEvents()

        self.assertFalse(self.view.group_model.is_group_row(self.view.currentIndex().row()))
        self.assertEqual(self._current_filename(), "f000.mp4")

    def test_fallback_focus_targets_anchored_top_row_not_first_row(self) -> None:
        """맨 위 기준이 살아 있고 저장한 포커스 영상이 없으면 기준 행에 포커스를 둠을 검증"""
        self.view.request_top_restore("f090.mp4", 90)
        attach_viewport_restore(
            self.view,
            UiLayoutState(table_current_filename="gone.mp4"),
            fallback_to_top=True,
        )

        self._load()
        _APP.processEvents()

        self.assertTrue(
            wait_until(lambda: self.view.rowAt(0) == 90, timeout_ms=_LAYOUT_SETTLE_MS),
            f"기준 영상이 맨 위에 오지 않음: {self.view.rowAt(0)}",
        )
        self.assertEqual(self.view.currentIndex().row(), 90)
        self.assertNotEqual(self._current_filename(), "f000.mp4")
        self.assertEqual(self.view.top_visible_row_key(), ("f090.mp4", 90))

    def _load_subset(self, count: int) -> None:
        """저장한 영상이 아직 없는 앞부분 행 집합을 반영하고 배치를 기다림"""
        self.view.table_model.set_data_source(self.evals[:count], root_dir=_ROOT_DIR)
        bar = self.view.horizontalScrollBar()
        assert bar is not None
        self.assertTrue(
            wait_until(lambda: bar.maximum() > 0, timeout_ms=_LAYOUT_SETTLE_MS),
            "부분 행 반영 뒤 가로 스크롤 범위가 생기지 않음",
        )
        _APP.processEvents()

    def test_collapsed_groups_keep_pending_focus_past_settle_deadline_until_expand(self) -> None:
        """모든 그룹이 접힌 동안에는 포커스 예약이 만료되지 않고 펼치면 저장한 영상을 복원함"""
        self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
        self.view.group_model.set_group_by("folder")
        self.view.group_model.collapse_all_groups()
        _APP.processEvents()
        controller = attach_viewport_restore(
            self.view,
            UiLayoutState(table_current_filename="f042.mp4"),
        )
        _APP.processEvents()
        self.assertTrue(
            all(
                self.view.group_model.is_group_row(row)
                for row in range(self.view.group_model.rowCount())
            )
        )
        controller._focus_deadline.setInterval(0)
        _APP.processEvents()
        self.assertFalse(controller._focus_deadline.isActive())
        self.assertNotEqual(self._current_filename(), "f042.mp4")

        self.view.group_model.expand_all_groups()
        _APP.processEvents()

        self.assertEqual(self._current_filename(), "f042.mp4")

    def test_user_vertical_scroll_drops_pending_focus_reservation(self) -> None:
        """포커스 예약이 남은 채 사용자가 세로 스크롤하면 예약을 버려 뒤 재구성에서 포커스를 옮기지 않음을 검증"""
        controller = attach_viewport_restore(
            self.view,
            UiLayoutState(table_current_filename="f100.mp4"),
            fallback_to_top=True,
        )
        self._load_subset(100)
        self.assertNotEqual(self._current_filename(), "f100.mp4")
        self.assertTrue(controller._focus_deadline.isActive())

        vertical = self.view.verticalScrollBar()
        assert vertical is not None
        self.assertTrue(
            wait_until(lambda: vertical.maximum() > 0, timeout_ms=_LAYOUT_SETTLE_MS),
            "세로 스크롤 범위가 생기지 않음",
        )
        vertical.triggerAction(QAbstractSlider.SliderAction.SliderPageStepAdd)
        _APP.processEvents()
        self.assertFalse(controller._focus_deadline.isActive())
        scrolled = vertical.value()
        self.assertGreater(scrolled, 0)
        focused = self.view.currentIndex().row()

        self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
        _APP.processEvents()

        self.assertEqual(vertical.value(), scrolled)
        self.assertEqual(self.view.currentIndex().row(), focused)
        self.assertNotEqual(self._current_filename(), "f100.mp4")

    def test_vertical_slider_press_drops_pending_focus_reservation(self) -> None:
        """포커스 예약이 남은 채 사용자가 세로 스크롤바를 누르면 예약을 버림을 검증"""
        controller = attach_viewport_restore(
            self.view,
            UiLayoutState(table_current_filename="f100.mp4"),
            fallback_to_top=True,
        )
        self._load_subset(100)
        vertical = self.view.verticalScrollBar()
        assert vertical is not None
        self.assertTrue(controller._focus_deadline.isActive())

        vertical.sliderPressed.emit()
        _APP.processEvents()
        self.assertFalse(controller._focus_deadline.isActive())

        self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
        _APP.processEvents()

        self.assertNotEqual(self._current_filename(), "f100.mp4")

    def test_fallback_focus_applies_once_across_rebuilds_without_scroll(self) -> None:
        """사용자 스크롤 없이 재구성해도 대체 포커스는 한 번만 적용되고 저장한 영상이 들어오면 포커스를 옮김을 검증"""
        controller = attach_viewport_restore(
            self.view,
            UiLayoutState(table_current_filename="f100.mp4"),
            fallback_to_top=True,
        )
        with patch.object(
            controller,
            "_apply_fallback_top",
            wraps=controller._apply_fallback_top,
        ) as fallback:
            self._load_subset(100)
            self.assertEqual(fallback.call_count, 1)
            self.assertTrue(controller._focus_deadline.isActive())

            self._load_subset(95)
            self.assertEqual(fallback.call_count, 1)
            self.assertTrue(controller._focus_deadline.isActive())
            self.assertNotEqual(self._current_filename(), "f100.mp4")

            self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
            _APP.processEvents()
            self.assertEqual(fallback.call_count, 1)
            self.assertFalse(controller._focus_deadline.isActive())
            self.assertEqual(self._current_filename(), "f100.mp4")

    def test_fallback_restores_saved_focus_when_it_arrives_in_a_later_batch(self) -> None:
        """맨 위 대체 뒤에도 저장한 포커스 영상이 뒤 행 집합에 들어오면 그때 포커스를 옮김을 검증"""
        controller = attach_viewport_restore(
            self.view,
            UiLayoutState(table_current_filename="f100.mp4"),
            fallback_to_top=True,
        )
        self._load_subset(100)
        self.assertTrue(controller._focus_deadline.isActive())
        self.assertNotEqual(self._current_filename(), "f100.mp4")

        self.view.table_model.set_data_source(self.evals, root_dir=_ROOT_DIR)
        _APP.processEvents()

        self.assertFalse(controller._focus_deadline.isActive())
        self.assertEqual(self._current_filename(), "f100.mp4")

    def _current_filename(self) -> str:
        return filename_at_row(self.view, self.view.currentIndex().row())


if __name__ == "__main__":
    unittest.main()

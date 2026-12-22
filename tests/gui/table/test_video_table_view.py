"""표 뷰의 행, 헤더 우클릭, 더블클릭, 파일 표시, 선택 기록, 현재 영상 경로 동작 검증"""

import os
import tempfile
import unittest
from collections.abc import Callable
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent, QResizeEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QTableView

from src.core.smart_action import SmartAction
from src.gui.table import table_actions
from src.gui.table import video_table_view as module
from src.gui.table.table_actions import MSG_MISSING_REFRESH, EvaluationPathLookup
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from tests._factories import make_eval, make_video
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])
# - PyQt6 스텁이 QTest 함수를 인스턴스 메서드로 선언해 정적 호출의 형식 검사가 실패하므로 호출 가능한 형태로 받음
_send_mouse_click: Callable[..., None] = QTest.mouseClick
_EXISTING: str = "keep.mp4"
_SECOND: str = "second.mp4"
_MISSING: tuple[str, ...] = ("gone.mp4", "gone2.mp4")


def _resize_without_name_refit(view: VideoTableView, event: QResizeEvent | None) -> None:
    """뷰 자체 resizeEvent에서 이름 열 재계산만 빼고 기본 처리를 하는 대역

    - 뷰포트 신호로만 이름 열이 다시 채워지는지 검증할 때 뷰 리사이즈 경로를 막음
    """
    QTableView.resizeEvent(view, event)


class VideoTableViewActionTests(GuiTestCase):
    """표 행 대상 파일 동작과 선택 기록, 현재 경로 조회를 실제 임시 폴더로 검증"""

    def setUp(self) -> None:
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = self.work.name
        for name in (_EXISTING, _SECOND):
            with open(os.path.join(self.root, name), "wb") as handle:
                handle.write(b"video")
        self.view = VideoTableView(root_dir_provider=lambda: self.root)
        self.view.resize(720, 420)
        self.view.show()
        self.addCleanup(self.view.close)
        names = (_EXISTING, _SECOND, *_MISSING)
        self.view.table_model.set_data_source(
            [make_eval(make_video(filename=name)) for name in names], root_dir=self.root
        )
        _APP.processEvents()

    def _row_center(self, row: int) -> QPoint:
        return self.view.visualRect(self.view.group_model.index(row, 0)).center()

    def _expected_path(self, name: str) -> str:
        return os.path.normpath(os.path.join(self.root, name))

    def test_row_context_menu_forwards_the_clicked_row_and_targets(self) -> None:
        """행 우클릭이 클릭한 평가 결과와 선택 대상을 메뉴에 넘기는지 검증"""
        with mock.patch.object(module, "show_row_context_menu") as menu:
            self.view.customContextMenuRequested.emit(self._row_center(0))

        menu.assert_called_once()
        view, _pos, clicked, targets, to_remove = menu.call_args.args
        self.assertIs(view, self.view)
        self.assertEqual(clicked.video.filename, _EXISTING)
        self.assertEqual([ev.video.filename for ev in targets], [_EXISTING])
        self.assertEqual(to_remove, [])

    def test_row_context_menu_ignores_empty_space_and_missing_root(self) -> None:
        """행이 없는 곳이나 작업 폴더가 없으면 메뉴를 열지 않는지 검증"""
        with mock.patch.object(module, "show_row_context_menu") as menu:
            self.view.customContextMenuRequested.emit(QPoint(600, 400))
            self.root = ""
            self.view.customContextMenuRequested.emit(self._row_center(0))

        menu.assert_not_called()

    def test_header_context_menu_opens_the_column_menu_at_the_position(self) -> None:
        """헤더 우클릭이 같은 뷰와 좌표로 열 메뉴에 전달되는지 검증"""
        pos = QPoint(40, 6)
        with mock.patch.object(module, "show_header_context_menu") as menu:
            self.view.filter_header.customContextMenuRequested.emit(pos)

        menu.assert_called_once_with(self.view, pos)

    def test_double_click_launches_the_row_video(self) -> None:
        """더블클릭이 그 행의 영상 실행을 요청하는지 검증"""
        with mock.patch.object(module, "launch_video_file", return_value=True) as launch:
            self.view.doubleClicked.emit(self.view.group_model.index(0, 0))

        launch.assert_called_once()
        root_dir, ev = launch.call_args.args
        self.assertEqual(root_dir, self.root)
        self.assertEqual(ev.video.filename, _EXISTING)

    def test_real_double_click_event_sequence_launches_only_the_clicked_video(self) -> None:
        """끌기 후보 처리가 누름을 소비해도 Qt가 보내는 더블클릭 사건 순서로 누른 영상을 재생함을 검증"""
        viewport = self.view.viewport()
        assert viewport is not None
        pos = self._row_center(1)
        sequence = (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.MouseButtonRelease,
        )
        with mock.patch.object(module, "launch_video_file", return_value=True) as launch:
            for kind in sequence:
                held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
                event = QMouseEvent(
                    kind,
                    QPointF(pos),
                    QPointF(viewport.mapToGlobal(pos)),
                    Qt.MouseButton.LeftButton,
                    held,
                    Qt.KeyboardModifier.NoModifier,
                )
                QApplication.sendEvent(viewport, event)

        launch.assert_called_once()
        self.assertEqual(launch.call_args.args[1].video.filename, _SECOND)

    def test_double_click_on_an_unlaunchable_video_reports_a_notice(self) -> None:
        """영상 파일이 없어 실행하지 못하면 목록 확인 안내 한 건을 내보내는지 검증"""
        notices: list[str] = []
        self.view.file_notice.connect(notices.append)
        with mock.patch.object(module, "launch_video_file", return_value=False):
            self.view.doubleClicked.emit(self.view.group_model.index(2, 0))

        self.assertEqual(notices, [MSG_MISSING_REFRESH])


    def test_plain_left_click_remembers_clicked_video_as_focused(self) -> None:
        """저장된 포커스가 없는 표에서 수식키 없는 좌클릭도 클릭한 영상 행을 포커스로 기억함을 검증"""
        self.assertEqual(self.view.focused_video_filename, "")
        viewport = self.view.viewport()
        assert viewport is not None
        _send_mouse_click(viewport, Qt.MouseButton.LeftButton, pos=self._row_center(1))
        _APP.processEvents()
        self.assertEqual(self.view.focused_video_filename, _SECOND)

    def test_current_video_path_returns_the_focused_row_file(self) -> None:
        """포커스 행의 영상 절대 경로를 돌려주고, 파일이 없거나 행이 없으면 None인지 검증"""
        self.view.set_current_row(0)
        self.assertEqual(self.view.current_video_path(), self._expected_path(_EXISTING))

        self.view.set_current_row(2)
        self.assertIsNone(self.view.current_video_path())
        self.view.set_current_row(99)
        self.assertIsNone(self.view.current_video_path())

    def test_notify_current_missing_announces_only_a_missing_focused_video(self) -> None:
        """포커스 행의 영상이 없을 때만 안내를 내보내는지 검증"""
        notices: list[str] = []
        self.view.file_notice.connect(notices.append)

        self.view.set_current_row(0)
        self.view.notify_current_missing()
        self.assertEqual(notices, [])

        self.view.set_current_row(2)
        self.view.notify_current_missing()
        self.assertEqual(notices, [MSG_MISSING_REFRESH])

    def test_topmost_selected_video_row_picks_the_first_present_file(self) -> None:
        """선택 행 중 파일이 있는 가장 위 행을 돌려주고, 모두 없으면 None인지 검증"""
        self.view.select_filenames(set(_MISSING))
        self.assertIsNone(self.view.topmost_selected_video_row())

        self.view.select_filenames({_MISSING[0], _EXISTING})
        self.assertEqual(self.view.topmost_selected_video_row(), 0)

    def test_reveal_selected_uses_the_first_selected_video(self) -> None:
        """선택된 첫 영상의 탐색기 표시를 요청하고, 선택이 없으면 False인지 검증"""
        self.view.select_filenames({_EXISTING})
        with mock.patch.object(module, "reveal_video_file", return_value=True) as reveal:
            self.assertTrue(self.view.reveal_selected())

        reveal.assert_called_once()
        self.assertEqual(reveal.call_args.args[1].video.filename, _EXISTING)

        self.view.clearSelection()
        self.assertFalse(self.view.reveal_selected())

    def test_reveal_selected_reports_a_missing_target(self) -> None:
        """탐색기 표시에 실패하면 안내를 내보내고 False를 돌려주는지 검증"""
        notices: list[str] = []
        self.view.file_notice.connect(notices.append)
        missing_ev = make_eval(make_video(filename=_MISSING[1]))

        with mock.patch.object(module, "reveal_video_file", return_value=False):
            self.assertFalse(self.view.reveal_selected(missing_ev))

        self.assertEqual(notices, [MSG_MISSING_REFRESH])

    def test_reveal_selected_without_root_dir_returns_false(self) -> None:
        """작업 폴더가 없으면 탐색기 표시 없이 False를 돌려주는지 검증"""
        self.root = ""
        with mock.patch.object(module, "reveal_video_file") as reveal:
            self.assertFalse(self.view.reveal_selected())

        reveal.assert_not_called()

    def test_selection_history_flags_follow_restore_and_redo(self) -> None:
        """다중 선택이 풀리면 복원 가능 표시가 켜지고, 복원과 되돌리기에 따라 서로 뒤집히는지 검증"""
        self.assertFalse(self.view.can_restore_selection)
        self.assertFalse(self.view.can_redo_selection)

        self.view.select_filenames({_EXISTING, _SECOND})
        _APP.processEvents()
        self.view.clearSelection()
        _APP.processEvents()
        self.assertTrue(self.view.can_restore_selection)
        self.assertFalse(self.view.can_redo_selection)

        self.assertEqual(self.view.restore_previous_selection(), 2)
        self.assertFalse(self.view.can_restore_selection)
        self.assertTrue(self.view.can_redo_selection)

        self.assertIsNotNone(self.view.redo_selection_restore())
        self.assertTrue(self.view.can_restore_selection)
        self.assertFalse(self.view.can_redo_selection)

    def test_user_resize_flags_report_and_clear_columns_and_name(self) -> None:
        """사용자 조절 표시가 복원 표시와 이름 열 조절을 반영하고 지우기로 모두 사라지는지 검증"""
        self.assertFalse(self.view.has_user_resized_columns())

        self.view.keep_restored_column_widths()
        self.assertTrue(self.view.has_user_resized_columns())
        self.view.clear_user_resize_flags()
        self.assertFalse(self.view.has_user_resized_columns())

        self.view.filter_header.sectionResized.emit(VideoTableModel.COL_NAME, 100, 180)
        self.assertTrue(self.view.has_user_resized_columns())
        self.view.clear_user_resize_flags()
        self.assertFalse(self.view.has_user_resized_columns())

    def test_evaluation_path_lookup_rebuilds_when_the_list_or_root_changes(self) -> None:
        """같은 목록은 색인을 한 번만 만들고 목록이나 작업 폴더가 바뀌면 다시 만드는지 검증"""
        with tempfile.TemporaryDirectory() as root_a, tempfile.TemporaryDirectory() as root_b:
            ev_a = make_eval(make_video(filename="a.mp4"))
            ev_b = make_eval(make_video(filename="b.mp4"))
            first = [ev_a]
            second = [ev_b]
            lookup = EvaluationPathLookup()

            with mock.patch.object(
                table_actions, "EvaluationPathIndex", wraps=table_actions.EvaluationPathIndex
            ) as index_cls:
                self.assertIs(lookup.find(root_a, first, os.path.join(root_a, "a.mp4")), ev_a)
                self.assertIs(lookup.find(root_a, first, os.path.join(root_a, "a.mp4")), ev_a)
                self.assertEqual(index_cls.call_count, 1)

                self.assertIs(lookup.find(root_b, first, os.path.join(root_b, "a.mp4")), ev_a)
                self.assertEqual(index_cls.call_count, 2)

                self.assertIs(lookup.find(root_b, second, os.path.join(root_b, "b.mp4")), ev_b)
                self.assertEqual(index_cls.call_count, 3)

    def test_overlays_emit_viewport_resized_only_for_viewport_resize_events(self) -> None:
        """오버레이가 뷰포트 리사이즈에서만 신호를 내고 이벤트를 소비하지 않는지 검증"""
        overlays = self.view._overlays
        assert overlays is not None
        emitted: list[int] = []
        overlays.viewport_resized.connect(lambda: emitted.append(1))
        vp = self.view.viewport()
        assert vp is not None
        header_vp = self.view.filter_header.viewport()
        assert header_vp is not None

        self.assertFalse(overlays.eventFilter(vp, QEvent(QEvent.Type.Move)))
        self.assertFalse(overlays.eventFilter(header_vp, QEvent(QEvent.Type.Resize)))
        self.assertEqual(emitted, [])

        self.assertFalse(overlays.eventFilter(vp, QEvent(QEvent.Type.Resize)))
        self.assertEqual(emitted, [1])
        self.assertFalse(overlays.eventFilter(vp, QEvent(QEvent.Type.Show)))
        self.assertEqual(emitted, [1])

    def test_overlays_follow_scrollbar_changes_and_empty_overlay_visibility(self) -> None:
        """스크롤바 신호가 페이드 갱신으로 이어지고 빈 상태일 때만 스크롤 동기화를 하는지 검증"""
        overlays = self.view._overlays
        assert overlays is not None
        hbar = self.view.horizontalScrollBar()
        assert hbar is not None

        with mock.patch.object(overlays, "sync_edge_fades") as sync_fades:
            hbar.setRange(0, 10)
            hbar.setValue(3)
        self.assertTrue(sync_fades.called)

        overlays.empty.hide()
        with mock.patch.object(overlays, "sync_geometry") as sync_geometry:
            overlays.sync_on_scroll()
            sync_geometry.assert_not_called()
            overlays.empty.show()
            overlays.sync_on_scroll()
        sync_geometry.assert_called_once()

    def test_viewport_only_resize_refits_the_name_column(self) -> None:
        """뷰포트만 리사이즈해도 오버레이 신호로 이름 열이 다시 채워지는지 검증"""
        # - 표가 넓어 다른 열이 다 들어가야 이름 열이 뷰포트 남는 너비를 채우는 상태가 됨
        self.view.resize(2400, 420)
        _APP.processEvents()
        self.assertFalse(self.view.has_user_resized_columns())
        vp = self.view.viewport()
        assert vp is not None
        before = self.view.columnWidth(VideoTableModel.COL_NAME)

        # - 뷰 자체 resizeEvent도 이름 열을 다시 맞추므로 뷰포트 신호 경로만 남기고 막음
        with mock.patch.object(VideoTableView, "resizeEvent", _resize_without_name_refit):
            # - 스크롤 영역이 viewport().resize()를 되돌리므로 고정 폭으로 뷰포트만 키움
            vp.setFixedWidth(vp.width() + 200)
            _APP.processEvents()

        self.assertGreater(self.view.columnWidth(VideoTableModel.COL_NAME), before)

    def test_empty_overlay_mode_and_action_state_follow_view_helpers(self) -> None:
        """빈 상태 안내의 분석 모드와 액션 활성화가 뷰 도우미를 거쳐 반영되는지 검증"""
        self.view.set_empty_analyze_mode("full")
        self.assertEqual(self.view.empty_overlay.btn_analyze.current_mode, "full")
        self.view.set_empty_action_enabled(False)
        self.assertFalse(self.view.empty_overlay.btn_action.isEnabled())

    def test_header_click_sorts_by_encode_state_and_shows_the_indicator(self) -> None:
        """인코딩 상태 머리글 클릭이 그 열 정렬을 켜고 정렬 화살표를 보이는지 검증"""
        self.view.table_model.set_data_source(
            [
                make_eval(make_video(filename=_SECOND), smart_action=SmartAction.PASS_OPTIMAL),
                make_eval(make_video(filename=_EXISTING)),
            ],
            root_dir=self.root,
        )
        _APP.processEvents()
        self.view.filter_header.sectionClicked.emit(VideoTableModel.COL_ENCODE_STATE)
        _APP.processEvents()
        self.assertTrue(self.view.filter_header.isSortIndicatorShown())
        self.assertEqual(
            self.view.filter_header.sortIndicatorSection(), VideoTableModel.COL_ENCODE_STATE
        )
        self.assertEqual(
            self.view.proxy_model.sort_stack,
            [(VideoTableModel.COL_ENCODE_STATE, Qt.SortOrder.AscendingOrder)],
        )
        self.assertEqual(
            [ev.video.filename for ev in self.view.table_model.evaluations],
            [_EXISTING, _SECOND],
        )


if __name__ == "__main__":
    unittest.main()

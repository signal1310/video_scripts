"""파일 메뉴의 메뉴 전용 명령이 실제 창 동작으로 연결되는지 검증"""

import unittest
from typing import Any
from unittest.mock import PropertyMock, patch

from PyQt6.QtGui import QAction

from src.gui.controllers.encode_coordinator import EncodeCoordinator
from src.gui.menus.manual_target_menu import (
    MANUAL_TARGET_BUSY_TIP,
    MANUAL_TARGET_CLEAR_ALL_TIP,
    MANUAL_TARGET_MENU_TIP,
)
from src.gui.menus.scale_algorithm_menu import SCALE_ALGORITHM_MENU_TIP
from tests._gui_window_base import GuiWindowTestCase


class MenuOnlyCommandWiringTests(GuiWindowTestCase):
    """메뉴 액션 트리거가 새로고침, 전후 비교, 위치 열기 동작을 실행하는지 검증"""

    def test_refresh_action_requests_an_immediate_resync(self) -> None:
        """현재 작업 폴더 새로고침 메뉴가 즉시 폴더 재점검을 요청하는지 검증"""
        mw, _ = self._loaded_window(with_report=False)
        with patch.object(mw._external_resync, "request") as request:
            mw.menu.act_refresh.trigger()
        request.assert_called_once_with(immediate=True)

    def test_compare_action_toggles_the_compare_view(self) -> None:
        """전후 비교 전환 메뉴가 미리 보기 컨트롤러의 비교 전환을 한 번 부르는지 검증"""
        mw, _ = self._loaded_window()
        mw.table_view.selectRow(0)
        self.assertTrue(mw.menu.act_compare.isEnabled())
        with patch.object(mw._preview, "toggle_compare") as toggle:
            mw.menu.act_compare.trigger()
        toggle.assert_called_once_with()

    def test_reveal_action_reveals_the_selected_file(self) -> None:
        """탐색기에서 위치 열기 메뉴가 선택 행의 파일 위치 열기를 실행하는지 검증"""
        mw, _ = self._loaded_window()
        mw.table_view.selectRow(0)
        self.assertTrue(mw.menu.act_reveal_selected.isEnabled())
        with patch(
            "src.gui.table.video_table_view.reveal_video_file", return_value=True
        ) as reveal:
            mw.menu.act_reveal_selected.trigger()
        reveal.assert_called_once()
        self.assertEqual(
            reveal.call_args[0][1].video.filename,
            mw.table_view.get_selected_evaluations()[0].video.filename,
        )


class ManualTargetLockWiringTests(GuiWindowTestCase):
    """공용 작업 상태가 실제 메인 창의 메뉴, 직접 지정 컨트롤러, 하위 메뉴에 연결되는지 검증"""

    def _locked_actions(self, mw: Any) -> dict[str, QAction]:
        """직접 지정 다섯 메뉴 항목을 이름별로 반환"""
        menu = mw.menu
        target_action = menu.manual_target_menu.menuAction()
        scale_action = menu.scale_algorithm_menu.menuAction()
        assert target_action is not None
        assert scale_action is not None
        encode = menu.action_for("manual_target.encode")
        exclude = menu.action_for("manual_target.exclude")
        assert encode is not None
        assert exclude is not None
        return {
            "encode": encode,
            "exclude": exclude,
            "target": target_action,
            "scale": scale_action,
            "clear": menu.act_clear_manual_targets,
        }

    def _assert_locked(self, mw: Any, actions: dict[str, QAction], busy: bool) -> None:
        """다섯 항목과 하위 메뉴 실행 항목의 활성과 공용 사유 툴팁을 검증"""
        menu = mw.menu
        for name, action in actions.items():
            self.assertEqual(action.isEnabled(), not busy, name)
            if busy:
                self.assertEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP, name)
                self.assertEqual(action.statusTip(), MANUAL_TARGET_BUSY_TIP, name)
        if not busy:
            self.assertEqual(actions["target"].toolTip(), MANUAL_TARGET_MENU_TIP)
            self.assertEqual(actions["scale"].toolTip(), SCALE_ALGORITHM_MENU_TIP)
            self.assertEqual(actions["clear"].toolTip(), MANUAL_TARGET_CLEAR_ALL_TIP)
        for submenu in (menu.manual_target_menu, menu.scale_algorithm_menu):
            submenu.aboutToShow.emit()
            entries = [action for action in submenu.actions() if not action.isSeparator()][1:]
            self.assertTrue(entries)
            for action in entries:
                if busy:
                    self.assertFalse(action.isEnabled(), action.text())
                    self.assertEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP, action.text())
                    self.assertEqual(action.statusTip(), MANUAL_TARGET_BUSY_TIP, action.text())
                else:
                    self.assertNotEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP, action.text())
                    if submenu is menu.scale_algorithm_menu:
                        self.assertTrue(action.isEnabled(), action.text())

    def _assert_controller_rejects_all(self, mw: Any, selected: list[Any]) -> None:
        """직접 지정 컨트롤러의 네 진입점이 작업 중 세션과 되돌리기를 바꾸지 않는지 검증"""
        classifier = mw.classifier
        assert classifier is not None
        tiers = dict(classifier.manual_target_tiers)
        scales = dict(classifier.scale_algorithms)
        undo_count = mw.shortcuts._history.undo_count
        with patch(
            "src.gui.controllers.manual_target_controller.QMessageBox.question"
        ) as ask:
            self.assertFalse(mw.manual_targets.request(selected, "720p"))
            self.assertFalse(mw.manual_targets.request_scale_algorithm(selected, "area"))
            mw.manual_targets.apply_candidates(selected)
            mw.manual_targets.clear()
        ask.assert_not_called()
        self.assertEqual(classifier.manual_target_tiers, tiers)
        self.assertEqual(classifier.scale_algorithms, scales)
        self.assertEqual(mw.shortcuts._history.undo_count, undo_count)

    def test_encoding_batch_locks_manual_targets_until_it_ends(self) -> None:
        """인코딩 배치 중에는 메뉴 다섯 항목과 컨트롤러가 잠기고, 끝나면 다시 풀리는지 검증"""
        mw, _ = self._loaded_window()
        mw.table_view.selectRow(0)
        selected = mw.table_view.get_selected_evaluations()
        self.assertTrue(selected)
        actions = self._locked_actions(mw)
        with patch.object(
            EncodeCoordinator, "is_running", new_callable=PropertyMock, return_value=True
        ):
            self.assertTrue(mw._is_work_busy())
            mw._encode._notify_changed()
            self._assert_locked(mw, actions, True)
            self._assert_controller_rejects_all(mw, selected)
        self.assertFalse(mw._is_work_busy())
        mw._encode._notify_changed()
        self._assert_locked(mw, actions, False)

    def test_frame_analysis_locks_manual_targets_until_it_ends(self) -> None:
        """화질 분석 중에는 메뉴 다섯 항목과 컨트롤러가 잠기고, 끝나면 다시 풀리는지 검증"""
        mw, _ = self._loaded_window()
        mw.table_view.selectRow(0)
        selected = mw.table_view.get_selected_evaluations()
        self.assertTrue(selected)
        actions = self._locked_actions(mw)
        with patch.object(
            type(mw.frame_analysis), "is_running", new_callable=PropertyMock, return_value=True
        ):
            self.assertTrue(mw._is_work_busy())
            mw.frame_analysis.refresh_actions()
            self._assert_locked(mw, actions, True)
            self._assert_controller_rejects_all(mw, selected)
        self.assertFalse(mw._is_work_busy())
        mw.frame_analysis.refresh_actions()
        self._assert_locked(mw, actions, False)

    def test_analysis_busy_locks_manual_targets_until_it_ends(self) -> None:
        """일반 분석 중에는 메뉴 다섯 항목과 컨트롤러가 잠기고, 끝나면 다시 풀리는지 검증"""
        mw, _ = self._loaded_window()
        mw.table_view.selectRow(0)
        selected = mw.table_view.get_selected_evaluations()
        self.assertTrue(selected)
        actions = self._locked_actions(mw)
        with patch.object(mw._tasks, "is_running", return_value=True):
            self.assertTrue(mw._is_work_busy())
            mw.set_busy_state(True)
            self._assert_locked(mw, actions, True)
            self._assert_controller_rejects_all(mw, selected)
        self.assertFalse(mw._is_work_busy())
        mw.set_busy_state(False)
        self._assert_locked(mw, actions, False)


if __name__ == "__main__":
    unittest.main(verbosity=2)

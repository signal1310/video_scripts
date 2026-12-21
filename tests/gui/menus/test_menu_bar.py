"""메뉴바 컨트롤러의 메뉴 순서, 인코딩 시작 항목 상태 갱신 시점, 인코더 시험 중 주기 확인을 검증"""

import os
import time
import unittest
from collections.abc import Callable
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMainWindow

from src.core.encode.encode_start_state import ENCODE_RUNNING_TEXT, ENCODER_CHECKING_TEXT, StartState
from src.gui.menus.menu_bar import MainMenuController
from src.gui.widgets.header_bar import HeaderBar
from tests._factories import make_eval, make_video
from tests._gui_helpers import make_menu_callbacks, menu_bar_of

_APP = QApplication.instance() or QApplication([])
_WAIT_SEC: float = 3.0


def _wait_until(predicate: Callable[[], bool], timeout_sec: float = _WAIT_SEC) -> bool:
    """이벤트를 처리하며 조건이 참이 될 때까지 기다리고, 시간 안에 참이면 참을 돌려줌"""
    end = time.monotonic() + timeout_sec
    while not predicate():
        if time.monotonic() > end:
            return False
        _APP.processEvents()
        time.sleep(0.01)
    return True


class MainMenuControllerEncodeTests(unittest.TestCase):
    """메뉴바 조립 순서와 인코딩 시작 항목 상태 연동을 검증"""

    def setUp(self) -> None:
        self.window = QMainWindow()
        self.addCleanup(self.window.deleteLater)
        self.state = StartState(enabled=True, reason="", pending=False)
        self.state_calls = 0
        callbacks = make_menu_callbacks()

        def get_state() -> StartState:
            self.state_calls += 1
            return self.state

        callbacks.get_encode_state = get_state
        self.menu = MainMenuController(self.window, callbacks)

    def test_menu_bar_order_places_encode_between_analysis_and_help(self) -> None:
        """메뉴 막대 순서가 파일, 편집, 보기, 분석, 인코딩, 도움말인지 검증"""
        titles = [action.text() for action in menu_bar_of(self.window).actions()]
        self.assertEqual(titles, ["파일(&F)", "편집(&E)", "보기(&V)", "분석(&A)", "인코딩(&N)", "도움말(&H)"])

    def test_encode_menu_has_no_duplicate_progress_item(self) -> None:
        """인코딩 메뉴가 창 열기 항목 하나만 두고 진행 창 항목을 따로 두지 않는지 검증"""
        menu = menu_bar_of(self.window).actions()[4].menu()
        assert menu is not None
        texts = [action.text() for action in menu.actions()]
        self.assertEqual(texts.count("인코딩 진행 창 열기"), 0)
        self.assertEqual(texts.count("인코딩 창 열기"), 1)
        self.assertFalse(hasattr(self.menu, "act_open_encode_progress"))

    def test_refresh_applies_the_disabled_reason_to_the_start_item(self) -> None:
        """비활성 상태를 계산하면 시작 항목이 비활성이고 사유를 툴팁으로 가지는지 검증"""
        self.state = StartState(enabled=False, reason=ENCODE_RUNNING_TEXT, pending=False)
        self.menu.refresh_encode_state()
        self.assertFalse(self.menu.act_start_encode.isEnabled())
        self.assertEqual(self.menu.act_start_encode.toolTip(), ENCODE_RUNNING_TEXT)

    def test_busy_change_refreshes_the_start_item(self) -> None:
        """분석 중 상태가 바뀌면 시작 항목 상태를 다시 계산하는지 검증"""
        before = self.state_calls
        self.menu.set_busy(True)
        self.assertGreater(self.state_calls, before)

    def test_opening_the_encode_menu_refreshes_the_start_item(self) -> None:
        """인코딩 메뉴가 열릴 때 시작 항목 상태를 다시 계산하는지 검증"""
        before = self.state_calls
        encode_menu = menu_bar_of(self.window).actions()[4].menu()
        assert encode_menu is not None
        encode_menu.aboutToShow.emit()
        self.assertGreater(self.state_calls, before)

    def test_pending_trial_is_rechecked_until_it_finishes(self) -> None:
        """인코더 시험이 끝나지 않은 동안 주기 확인으로 상태를 다시 계산하고, 끝나면 활성으로 바뀌는지 검증"""
        self.state = StartState(enabled=False, reason=ENCODER_CHECKING_TEXT, pending=True)
        self.menu.refresh_encode_state()
        self.assertFalse(self.menu.act_start_encode.isEnabled())
        self.state = StartState(enabled=True, reason="", pending=False)
        self.assertTrue(_wait_until(lambda: self.menu.act_start_encode.isEnabled()))

    def test_refresh_forwards_the_start_state_to_the_header_button(self) -> None:
        """메뉴 시작 상태 계산이 상단 인코딩 시작 버튼에도 같은 상태로 전달되는지 검증"""
        header = mock.Mock(spec=HeaderBar)
        self.window.header_bar = header  # type: ignore[attr-defined]
        self.state = StartState(enabled=False, reason=ENCODE_RUNNING_TEXT, pending=False)
        self.menu.refresh_encode_state()
        header.set_encode_start_state.assert_called_once_with(self.state)

    def test_sync_frame_analysis_state_recalculates_the_encode_start_item(self) -> None:
        """화질 분석 실행 상태가 바뀌면 인코딩 시작 항목 상태도 다시 계산하는지 검증"""
        before = self.state_calls
        self.menu.sync_frame_analysis_state(has_list=True, has_selection=False, running=True)
        self.assertGreater(self.state_calls, before)

    def test_sync_frame_analysis_state_switches_the_header_stop_button(self) -> None:
        """화질 분석 실행 상태가 바뀔 때 헤더 중단 버튼에 실행 여부와 작업 종류를 전달하는지 검증"""
        header = mock.Mock(spec=HeaderBar)
        self.window.header_bar = header  # type: ignore[attr-defined]
        self.menu.sync_frame_analysis_state(
            has_list=True, has_selection=False, running=True, crop_running=True
        )
        header.set_frame_analysis_running.assert_called_once_with(True, True)
        self.menu.sync_frame_analysis_state(has_list=True, has_selection=False, running=False)
        header.set_frame_analysis_running.assert_called_with(False, False)

    def test_selection_only_update_does_not_recompute_the_encode_start_item(self) -> None:
        """선택만 바뀐 화질 분석 상태 갱신은 인코딩 시작 항목을 다시 계산하지 않는지 검증"""
        self.menu.sync_frame_analysis_state(has_list=True, has_selection=False, running=False)
        before = self.state_calls
        self.menu.sync_frame_analysis_state(has_list=True, has_selection=True, running=False)
        self.assertEqual(self.state_calls, before)
        self.menu.sync_frame_analysis_state(
            has_list=True, has_selection=True, running=False, crop_running=True
        )
        self.assertGreater(self.state_calls, before)

    def test_sync_analyze_mode_checks_all_three_ladder_items(self) -> None:
        """기본 분석 모드 동기화가 빠른 분석, 정밀 분석, 화질 분석 세 항목을 모두 반영하는지 검증"""
        for mode in ("fast", "full", "frame"):
            self.menu.sync_analyze_mode(mode)
            self.assertIn(mode, self.menu._analyze_mode_actions)
            self.assertTrue(self.menu._analyze_mode_actions[mode].isChecked())

    def test_frame_analysis_actions_follow_list_selection_and_running_state(self) -> None:
        """화질 분석과 여백 감지 항목이 목록, 선택, 실행 상태에 맞춰 비활성 사유와 함께 바뀌는지 검증"""
        from src.gui.menus.menu_bar import (
            FRAME_ANALYSIS_NO_LIST_TEXT,
            FRAME_ANALYSIS_NO_SELECTION_TEXT,
            FRAME_ANALYSIS_RUNNING_TEXT,
        )

        self.menu.sync_frame_analysis_state(has_list=False, has_selection=False, running=False)
        self.assertFalse(self.menu.act_frame_all.isEnabled())
        self.assertFalse(self.menu.act_crop_all.isEnabled())
        self.assertEqual(self.menu.act_frame_all.toolTip(), FRAME_ANALYSIS_NO_LIST_TEXT)
        self.assertEqual(self.menu.act_frame_selected.toolTip(), FRAME_ANALYSIS_NO_LIST_TEXT)
        self.assertEqual(self.menu.act_crop_all.toolTip(), FRAME_ANALYSIS_NO_LIST_TEXT)
        self.menu.sync_frame_analysis_state(has_list=True, has_selection=False, running=False)
        self.assertTrue(self.menu.act_frame_all.isEnabled())
        self.assertTrue(self.menu.act_crop_all.isEnabled())
        self.assertFalse(self.menu.act_frame_selected.isEnabled())
        self.assertFalse(self.menu.act_crop_selected.isEnabled())
        self.assertEqual(self.menu.act_frame_selected.toolTip(), FRAME_ANALYSIS_NO_SELECTION_TEXT)
        self.menu.sync_frame_analysis_state(has_list=True, has_selection=True, running=True)
        for action in (
            self.menu.act_frame_selected,
            self.menu.act_frame_all,
            self.menu.act_crop_selected,
            self.menu.act_crop_all,
        ):
            self.assertFalse(action.isEnabled())
            self.assertEqual(action.toolTip(), FRAME_ANALYSIS_RUNNING_TEXT)
        self.menu.set_busy(True)
        self.assertFalse(self.menu.act_frame_all.isEnabled())

    def test_crop_scan_running_disables_all_four_actions_with_the_crop_reason(self) -> None:
        """여백 감지가 실행 중이면 네 항목 모두 감지 중 사유로 비활성화하는지 검증"""
        from src.gui.menus.menu_bar import CROP_SCAN_RUNNING_TEXT

        self.menu.sync_frame_analysis_state(
            has_list=True, has_selection=True, running=True, crop_running=True
        )
        for action in (
            self.menu.act_frame_selected,
            self.menu.act_frame_all,
            self.menu.act_crop_selected,
            self.menu.act_crop_all,
        ):
            self.assertFalse(action.isEnabled())
            self.assertEqual(action.toolTip(), CROP_SCAN_RUNNING_TEXT)
            self.assertEqual(action.statusTip(), CROP_SCAN_RUNNING_TEXT)

    def test_busy_analysis_shows_the_analysis_reason_for_both_frame_actions(self) -> None:
        """목록과 선택이 있어도 일반 분석 중에는 두 화질 분석 항목이 분석 중 사유를 보이는지 검증"""
        from src.gui.menus.menu_bar import FRAME_ANALYSIS_BUSY_TEXT

        self.menu.sync_frame_analysis_state(has_list=True, has_selection=True, running=False)
        self.menu.set_busy(True)
        for action in (
            self.menu.act_frame_selected,
            self.menu.act_frame_all,
            self.menu.act_crop_selected,
            self.menu.act_crop_all,
        ):
            self.assertFalse(action.isEnabled())
            self.assertEqual(action.toolTip(), FRAME_ANALYSIS_BUSY_TEXT)
            self.assertEqual(action.statusTip(), FRAME_ANALYSIS_BUSY_TEXT)
    def test_data_cleanup_item_is_disabled_while_busy(self) -> None:
        """작업 실행 중에는 파일 메뉴의 데이터 정리 항목이 비활성화되는지 검증"""
        self.menu.set_busy(True)
        self.assertFalse(self.menu.act_open_data_cleanup.isEnabled())
        self.assertFalse(self.menu.act_refresh.isEnabled())
        self.menu.set_busy(False)
        self.assertTrue(self.menu.act_open_data_cleanup.isEnabled())
        self.assertTrue(self.menu.act_refresh.isEnabled())

    def test_compare_item_follows_selection_state(self) -> None:
        """전후 비교 항목이 선택 행 유무에 맞춰 활성 상태를 바꾸는지 검증"""
        self.assertFalse(self.menu.act_compare.isEnabled())
        self.menu.update_selection_state(2)
        self.assertTrue(self.menu.act_compare.isEnabled())
        self.menu.update_selection_state(0)
        self.assertFalse(self.menu.act_compare.isEnabled())

    def test_menu_bar_matches_the_approved_menu_b_structure(self) -> None:
        """여섯 최상위 메뉴와 각 메뉴 항목 문구, 구분선이 승인된 구성과 같은지 검증"""
        bar = menu_bar_of(self.window)
        self.assertEqual(
            [action.text() for action in bar.actions()],
            ["파일(&F)", "편집(&E)", "보기(&V)", "분석(&A)", "인코딩(&N)", "도움말(&H)"],
        )
        texts = {action.text(): action.menu() for action in bar.actions()}
        helper_menu = texts["도움말(&H)"]
        assert helper_menu is not None
        self.assertEqual(
            [action.text() for action in helper_menu.actions()],
            ["사용 가이드...", "작업 기록 보기"],
        )
        self.assertEqual(helper_menu.actions()[0].statusTip(), "")
        encode_menu = texts["인코딩(&N)"]
        assert encode_menu is not None
        self.assertEqual(
            [action.text() for action in encode_menu.actions() if not action.isSeparator()],
            [
                "인코딩 창 열기",
                "인코딩 지정",
                "인코딩 제외",
                "출력 해상도 지정",
                "크기 조절 방식 지정",
                "직접 지정 모두 해제",
            ],
        )
        file_menu = texts["파일(&F)"]
        assert file_menu is not None
        file_texts = [action.text() for action in file_menu.actions()]
        for expected in (
            "현재 작업 폴더 새로고침",
            "전후 비교...",
            "설정...",
            "미리 보기 설정...",
            "데이터 정리 및 초기화...",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, file_texts)

    def test_opening_the_scale_algorithm_menu_refills_it_from_the_selection(self) -> None:
        """하위 메뉴를 열면 선택 영상 기준으로 항목을 다시 채우고, 적용 콜백이 없으면 비워 두는지 검증"""
        callbacks = make_menu_callbacks()
        chosen: list[str | None] = []
        callbacks.on_set_scale_algorithm = chosen.append
        callbacks.get_scale_algorithm_override = lambda _name: "area"
        callbacks.get_selected_evaluations = lambda: [make_eval(video=make_video(filename="a.mp4"))]
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        controller = MainMenuController(window, callbacks)
        controller.scale_algorithm_menu.aboutToShow.emit()
        actions = controller.scale_algorithm_menu.actions()
        self.assertTrue(actions)
        self.assertTrue(all(action.isEnabled() for action in actions))
        self.assertEqual([action.text() for action in actions if action.isChecked()], ["영역 평균"])
        callbacks.on_set_scale_algorithm = None
        controller.scale_algorithm_menu.aboutToShow.emit()
        self.assertEqual(
            [action.text() for action in controller.scale_algorithm_menu.actions()],
            [action.text() for action in actions],
        )

    def test_opening_the_encode_menu_syncs_the_designation_items(self) -> None:
        """인코딩 메뉴를 열면 선택 행 값에 맞춰 인코딩 지정, 인코딩 제외 체크 상태를 다시 맞추는지 검증"""
        from src.core.resolution_tiers import ENCODE_EXCLUDE_KEY

        callbacks = make_menu_callbacks()
        callbacks.get_selected_evaluations = lambda: [
            make_eval(video=make_video(filename="a.mp4"), manual_target=ENCODE_EXCLUDE_KEY)
        ]
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        controller = MainMenuController(window, callbacks)
        encode_menu = next(
            action.menu()
            for action in menu_bar_of(window).actions()
            if action.text() == "인코딩(&N)"
        )
        assert encode_menu is not None
        encode_menu.aboutToShow.emit()
        items = {
            action.text(): action
            for action in encode_menu.actions()
            if action.text() in ("인코딩 지정", "인코딩 제외")
        }
        self.assertTrue(items["인코딩 제외"].isChecked())
        self.assertFalse(items["인코딩 지정"].isChecked())
        # - 컨트롤러가 살아 있는 동안 메뉴 액션이 같은 객체를 가리킴
        self.assertIsNotNone(controller.menu_bar)

    def test_encode_designation_tooltip_follows_the_current_result_policy(self) -> None:
        """인코딩 지정 툴팁이 현재 저장 모드 조회 콜백 결과에 따라 급증 보류 문장을 붙이는지 검증"""
        from src.core.config import RESULT_POLICY_REPLACE
        from src.core.encode.encode_summary import transform_surge_percent

        callbacks = make_menu_callbacks()
        policy = RESULT_POLICY_REPLACE
        callbacks.get_selected_evaluations = lambda: [make_eval(video=make_video(filename="a.mp4"))]
        callbacks.get_result_policy = lambda: policy
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        controller = MainMenuController(window, callbacks)
        encode_menu = next(
            action.menu()
            for action in menu_bar_of(window).actions()
            if action.text() == "인코딩(&N)"
        )
        assert encode_menu is not None
        encode_menu.aboutToShow.emit()
        designation = controller.action_for("manual_target.encode")
        assert designation is not None
        self.assertIn(
            f"원본 용량보다 {transform_surge_percent()}% 넘게 커지면 교체 대기로 보류합니다.",
            designation.toolTip(),
        )
        policy = "archive_original"
        encode_menu.aboutToShow.emit()
        self.assertNotIn("교체 대기", designation.toolTip())

    def test_opening_the_encode_menu_keeps_the_designation_items_locked_while_busy(self) -> None:
        """작업 중에는 인코딩 메뉴의 직접 지정 다섯 항목과 하위 메뉴 항목이 비활성과 공용 사유를 유지하고, 끝나면 다시 활성인지 검증"""
        from src.gui.menus.manual_target_menu import (
            MANUAL_TARGET_BUSY_TIP,
            MANUAL_TARGET_CLEAR_ALL_TIP,
            MANUAL_TARGET_MENU_TIP,
        )
        from src.gui.menus.scale_algorithm_menu import SCALE_ALGORITHM_MENU_TIP

        callbacks = make_menu_callbacks()
        callbacks.get_selected_evaluations = lambda: [make_eval(video=make_video(filename="a.mp4"))]
        callbacks.on_set_scale_algorithm = lambda _value: None
        callbacks.get_scale_algorithm_override = lambda _name: None
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        controller = MainMenuController(window, callbacks)
        controller.update_selection_state(1)
        encode_menu = next(
            action.menu()
            for action in menu_bar_of(window).actions()
            if action.text() == "인코딩(&N)"
        )
        assert encode_menu is not None
        target_action = controller.manual_target_menu.menuAction()
        scale_action = controller.scale_algorithm_menu.menuAction()
        assert target_action is not None
        assert scale_action is not None
        locked = [
            controller.action_for("manual_target.encode"),
            controller.action_for("manual_target.exclude"),
            target_action,
            scale_action,
            controller.act_clear_manual_targets,
        ]
        assert all(action is not None for action in locked)
        controller.set_busy(True)
        encode_menu.aboutToShow.emit()
        for action in locked:
            assert action is not None
            self.assertFalse(action.isEnabled())
            self.assertEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP)
            self.assertEqual(action.statusTip(), MANUAL_TARGET_BUSY_TIP)
            self.assertNotEqual(action.toolTip(), "작업 중에는 출력 해상도를 지정할 수 없습니다.")
        self.assertEqual(MANUAL_TARGET_BUSY_TIP, "작업 중에는 직접 지정을 변경할 수 없습니다.")
        for submenu in (controller.manual_target_menu, controller.scale_algorithm_menu):
            submenu.aboutToShow.emit()
            entries = [action for action in submenu.actions() if not action.isSeparator()][1:]
            self.assertTrue(entries)
            for action in entries:
                self.assertFalse(action.isEnabled(), action.text())
                self.assertEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP, action.text())
                self.assertEqual(action.statusTip(), MANUAL_TARGET_BUSY_TIP, action.text())
        controller.set_busy(False)
        encode_menu.aboutToShow.emit()
        for action in locked:
            assert action is not None
            self.assertTrue(action.isEnabled())
        self.assertEqual(target_action.toolTip(), MANUAL_TARGET_MENU_TIP)
        self.assertEqual(scale_action.toolTip(), SCALE_ALGORITHM_MENU_TIP)
        self.assertEqual(controller.act_clear_manual_targets.toolTip(), MANUAL_TARGET_CLEAR_ALL_TIP)
        for submenu in (controller.manual_target_menu, controller.scale_algorithm_menu):
            submenu.aboutToShow.emit()
            entries = [action for action in submenu.actions() if not action.isSeparator()][1:]
            self.assertTrue(entries)
            for action in entries:
                self.assertNotEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP, action.text())
            if submenu is controller.scale_algorithm_menu:
                self.assertTrue(all(action.isEnabled() for action in entries))

    def test_manual_target_busy_query_locks_only_direct_designation_items(self) -> None:
        """별도 작업 상태 조회가 켜지면 직접 지정 다섯 항목만 잠기고 다른 메뉴 항목은 유지되는지 검증"""
        from src.gui.menus.manual_target_menu import MANUAL_TARGET_BUSY_TIP

        callbacks = make_menu_callbacks()
        callbacks.get_selected_evaluations = lambda: [make_eval(video=make_video(filename="a.mp4"))]
        callbacks.on_set_scale_algorithm = lambda _value: None
        callbacks.get_scale_algorithm_override = lambda _name: None
        manual_busy = False
        callbacks.get_manual_target_busy = lambda: manual_busy
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        controller = MainMenuController(window, callbacks)
        controller.update_selection_state(1)
        target_action = controller.manual_target_menu.menuAction()
        scale_action = controller.scale_algorithm_menu.menuAction()
        assert target_action is not None
        assert scale_action is not None
        locked = [
            controller.action_for("manual_target.encode"),
            controller.action_for("manual_target.exclude"),
            target_action,
            scale_action,
            controller.act_clear_manual_targets,
        ]
        assert all(action is not None for action in locked)
        manual_busy = True
        controller.sync_frame_analysis_state(has_list=True, has_selection=True, running=True)
        for action in locked:
            assert action is not None
            self.assertFalse(action.isEnabled())
            self.assertEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP)
        self.assertTrue(controller.act_refresh.isEnabled())
        self.assertTrue(controller.act_open_data_cleanup.isEnabled())
        manual_busy = False
        controller.sync_frame_analysis_state(has_list=True, has_selection=True, running=False)
        for action in locked:
            assert action is not None
            self.assertTrue(action.isEnabled())


if __name__ == "__main__":
    unittest.main(verbosity=2)



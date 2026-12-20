"""크기 조절 방식 지정 메뉴의 항목 구성, 체크 상태, 가운뎃점 없는 문구 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMenu

from src.core.resolution_tiers import SCALE_ALGORITHMS
from src.gui.menus.scale_algorithm_menu import (
    SCALE_ALGORITHM_AUTO_LABEL,
    SCALE_ALGORITHM_AUTO_TIP,
    SCALE_ALGORITHM_MENU_TITLE,
    build_scale_algorithm_options,
    fill_scale_algorithm_menu,
    scale_algorithm_action_id,
    scale_algorithm_history_label,
    scale_algorithm_label,
)
from tests._factories import make_eval, make_video

_APP = QApplication.instance() or QApplication([])
_MIDDLE_DOT = "\u00b7"


def _override_of(mapping: dict[str, str]):
    """파일명 -> 지정 값 사전을 조회 함수로 바꿈"""
    return lambda name: mapping.get(name)


class ScaleAlgorithmMenuTests(unittest.TestCase):
    """메뉴 제목, 항목 순서, 체크 규칙과 표시 문구"""

    def test_menu_title_matches_the_approved_term(self) -> None:
        """메뉴 제목이 승인한 표준어이고 가운뎃점을 쓰지 않는지 검증"""
        self.assertEqual(SCALE_ALGORITHM_MENU_TITLE, "크기 조절 방식 지정")
        self.assertNotIn(_MIDDLE_DOT, SCALE_ALGORITHM_MENU_TITLE)

    def test_options_start_with_auto_then_every_algorithm_in_order(self) -> None:
        """자동이 맨 앞이고 이어서 SCALE_ALGORITHMS 순서와 표시 이름, 툴팁을 그대로 쓰는지 검증"""
        options = build_scale_algorithm_options([make_eval()], _override_of({}))
        self.assertEqual(options[0].value, None)
        self.assertEqual(options[0].label, SCALE_ALGORITHM_AUTO_LABEL)
        self.assertEqual(options[0].tooltip, SCALE_ALGORITHM_AUTO_TIP)
        self.assertEqual(
            [(option.value, option.label, option.tooltip) for option in options[1:]],
            [(a.value, a.label, a.tooltip) for a in SCALE_ALGORITHMS],
        )

    def test_auto_is_checked_only_when_no_row_has_an_override(self) -> None:
        """지정이 하나도 없을 때만 자동이 체크되고, 지정이 있으면 그 항목이 체크되는지 검증"""
        evals = [make_eval(video=make_video(filename="a.mp4"))]
        untouched = build_scale_algorithm_options(evals, _override_of({}))
        self.assertTrue(untouched[0].checked)
        self.assertFalse(any(option.checked for option in untouched[1:]))

        designated = build_scale_algorithm_options(evals, _override_of({"a.mp4": "lanczos"}))
        self.assertFalse(designated[0].checked)
        checked = [option.value for option in designated if option.checked]
        self.assertEqual(checked, ["lanczos"])

    def test_mixed_selection_has_no_check_mark(self) -> None:
        """선택 행의 지정이 섞여 있으면 어느 항목도 체크하지 않는지 검증"""
        evals = [
            make_eval(video=make_video(filename="a.mp4")),
            make_eval(video=make_video(filename="b.mp4")),
        ]
        same = build_scale_algorithm_options(evals, _override_of({"a.mp4": "area", "b.mp4": "area"}))
        self.assertEqual([o.value for o in same if o.checked], ["area"])
        mixed = build_scale_algorithm_options(evals, _override_of({"a.mp4": "area"}))
        self.assertFalse(any(option.checked for option in mixed))
        different = build_scale_algorithm_options(
            evals, _override_of({"a.mp4": "area", "b.mp4": "sinc"})
        )
        self.assertFalse(any(option.checked for option in different))

    def test_action_ids_and_labels(self) -> None:
        """자동은 None으로, 지정 값은 그대로 명령 ID와 표시 이름을 만드는지 검증"""
        self.assertEqual(scale_algorithm_action_id(None), "scale_algorithm.auto")
        self.assertEqual(scale_algorithm_action_id("lanczos"), "scale_algorithm.lanczos")
        self.assertEqual(scale_algorithm_label(None), SCALE_ALGORITHM_AUTO_LABEL)
        self.assertEqual(scale_algorithm_label("lanczos"), "란초스")

    def test_history_label_matches_output_resolution_format(self) -> None:
        """되돌리기 단계 라벨이 출력 해상도 지정과 같은 형식으로 값과 개수를 담는지 검증"""
        self.assertEqual(scale_algorithm_history_label("lanczos", 2), "크기 조절 방식 지정 (란초스, 2개)")
        self.assertEqual(scale_algorithm_history_label(None, 1), "크기 조절 방식 지정 (자동, 1개)")
        self.assertEqual(scale_algorithm_history_label("area", 3), "크기 조절 방식 지정 (영역 평균, 3개)")
        self.assertNotIn(_MIDDLE_DOT, scale_algorithm_history_label("lanczos", 2))

    def test_fill_builds_checkable_actions_without_middle_dot(self) -> None:
        """채운 메뉴가 체크 가능한 항목이고 어떤 문구에도 가운뎃점이 없는지 검증"""
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        chosen: list[str | None] = []
        fill_scale_algorithm_menu(
            menu,
            [make_eval(video=make_video(filename="a.mp4"))],
            chosen.append,
            override_of=_override_of({"a.mp4": "area"}),
            shortcuts={"scale_algorithm.auto": "Ctrl+Alt+0"},
        )
        actions = menu.actions()
        self.assertTrue(all(action.isCheckable() for action in actions))
        self.assertEqual(actions[0].text(), f"{SCALE_ALGORITHM_AUTO_LABEL}\tCtrl+Alt+0")
        for action in actions:
            self.assertNotIn(_MIDDLE_DOT, action.text())
            self.assertNotIn(_MIDDLE_DOT, action.toolTip())
        next(action for action in actions if action.text() == "영역 평균").trigger()
        next(action for action in actions if action.text().startswith(SCALE_ALGORITHM_AUTO_LABEL)).trigger()
        self.assertEqual(chosen, ["area", None])

    def test_items_are_disabled_when_no_video_is_selected(self) -> None:
        """선택한 영상이 없으면 모든 항목이 비활성이고, 있으면 모두 활성인지 검증"""
        empty = QMenu()
        self.addCleanup(empty.deleteLater)
        fill_scale_algorithm_menu(empty, [], lambda _value: None, override_of=_override_of({}))
        self.assertFalse(any(action.isEnabled() for action in empty.actions()))
        filled = QMenu()
        self.addCleanup(filled.deleteLater)
        fill_scale_algorithm_menu(
            filled,
            [make_eval(video=make_video(filename="a.mp4"))],
            lambda _value: None,
            override_of=_override_of({}),
        )
        self.assertTrue(all(action.isEnabled() for action in filled.actions()))

    def test_blocked_reason_overrides_enabled_items_and_tooltips(self) -> None:
        """작업 중 사유가 있으면 선택이 있어도 모든 항목이 비활성이고 그 사유를 툴팁으로 보여 주는지 검증"""
        from src.gui.menus.manual_target_menu import MANUAL_TARGET_BUSY_TIP

        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        fill_scale_algorithm_menu(
            menu,
            [make_eval(video=make_video(filename="a.mp4"))],
            lambda _value: None,
            override_of=_override_of({}),
            blocked_reason=MANUAL_TARGET_BUSY_TIP,
        )
        actions = menu.actions()
        self.assertTrue(actions)
        for action in actions:
            self.assertFalse(action.isEnabled(), action.text())
            self.assertEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP, action.text())
            self.assertEqual(action.statusTip(), MANUAL_TARGET_BUSY_TIP, action.text())


if __name__ == "__main__":
    unittest.main()

"""출력 해상도 지정 메뉴의 항목 상태와 화질 분석 후보 적용 항목 검증"""

import os
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMenu

from src.core.models import ActiveFrame
from src.core.resolution_tiers import KEEP_RESOLUTION_KEY, RESOLUTION_TIERS
from src.core.smart_action import SmartAction
from src.gui.menus.manual_target_menu import (
    FRAME_CANDIDATE_SUFFIX,
    FRAME_CANDIDATES_LABEL,
    MANUAL_TARGET_AUTO_LABEL,
    MANUAL_TARGET_CLEAR_ALL_LABEL,
    MANUAL_TARGET_KEEP_LABEL,
    build_manual_target_options,
    fill_manual_target_menu,
    is_manual_target_blocked,
    manual_target_action_id,
    manual_target_label,
    menu_text,
    tier_menu_label,
)
from tests._factories import make_eval, make_video

_APP = QApplication.instance() or QApplication([])


class ManualTargetMenuTests(unittest.TestCase):
    """직접 지정 항목의 체크, 활성, 비활성 사유와 추가 항목 검증"""

    def test_options_cover_auto_keep_and_tiers(self) -> None:
        options = build_manual_target_options([make_eval()])
        labels = [option.label for option in options]
        self.assertEqual(
            labels[:4],
            ["인코딩 지정", "인코딩 제외", MANUAL_TARGET_AUTO_LABEL, MANUAL_TARGET_KEEP_LABEL],
        )
        self.assertTrue(build_manual_target_options([])[0].enabled is False)
        self.assertTrue(any(option.value == "720p" for option in options))
        self.assertEqual(tier_menu_label(next(t for t in RESOLUTION_TIERS if t.key == "720p")), "720p (1280x720)")

    def test_blocked_rows_disable_specs(self) -> None:
        hdr = make_eval(video=make_video(filename="hdr.mp4"), smart_action=SmartAction.PASS_HDR)
        exception = make_eval(video=make_video(filename="exc.mp4"), smart_action=SmartAction.PASS_EXCEPTION)
        self.assertTrue(is_manual_target_blocked(hdr))
        self.assertTrue(is_manual_target_blocked(exception))
        options = build_manual_target_options([hdr, exception])
        self.assertFalse(options[0].enabled)
        self.assertFalse(options[3].enabled)
        self.assertIn("예외 규칙", options[3].tooltip)

    def test_active_frame_sets_the_meaningful_downscale_limit(self) -> None:
        """잘라내기 확정 행은 원본 해상도가 아니라 활성 화면 크기로 규격 항목을 여는지 검증"""
        ev = make_eval(
            video=make_video(filename="crop.mp4", width=3840, height=2160),
            active_frame=ActiveFrame(1216, 2160, 1312, 0),
        )
        options = {option.value: option for option in build_manual_target_options([ev])}
        self.assertFalse(options["1440p"].enabled)
        self.assertTrue(options["1080p"].enabled)
        self.assertTrue(options["720p"].enabled)

    def test_bitrate_fit_option_follows_keep_and_needs_a_candidate(self) -> None:
        """비트레이트 맞춤 항목이 축소 안 함 바로 뒤에 있고, 후보가 있는 선택 행에서만 활성화되는지 검증"""
        from src.core.resolution_tiers import BITRATE_FIT_KEY
        from src.gui.menus.manual_target_menu import (
            MANUAL_TARGET_BITRATE_FIT_LABEL,
            MANUAL_TARGET_BITRATE_FIT_NONE_TIP,
            MANUAL_TARGET_BITRATE_FIT_TIP,
        )

        options = build_manual_target_options([make_eval()])
        self.assertEqual(options[4].value, BITRATE_FIT_KEY)
        self.assertEqual(options[4].label, MANUAL_TARGET_BITRATE_FIT_LABEL)
        self.assertFalse(options[4].enabled)
        self.assertFalse(options[4].checked)
        self.assertEqual(options[4].tooltip, MANUAL_TARGET_BITRATE_FIT_NONE_TIP)

        candidate = make_eval(bitrate_fit_available=True)
        option = build_manual_target_options([candidate])[4]
        self.assertTrue(option.enabled)
        self.assertEqual(option.tooltip, MANUAL_TARGET_BITRATE_FIT_TIP)

        mixed = build_manual_target_options([make_eval(), candidate])[4]
        self.assertTrue(mixed.enabled)
        self.assertFalse(mixed.checked)

        designated = make_eval(
            manual_target=BITRATE_FIT_KEY, bitrate_fit_available=True
        )
        self.assertTrue(build_manual_target_options([designated])[4].checked)
        self.assertFalse(build_manual_target_options([designated, make_eval()])[4].checked)
        self.assertEqual(manual_target_label(BITRATE_FIT_KEY), MANUAL_TARGET_BITRATE_FIT_LABEL)
        self.assertEqual(manual_target_action_id(BITRATE_FIT_KEY), "manual_target.bitrate_fit")

    def test_blocked_rows_keep_the_existing_exception_text_for_bitrate_fit(self) -> None:
        """보존 대상만 선택하면 비트레이트 맞춤 항목도 기존 예외, HDR 사유로 비활성화되는지 검증"""
        from src.gui.menus.manual_target_menu import _HDR_BLOCK_TEXT

        hdr = make_eval(
            video=make_video(filename="hdr.mp4"),
            smart_action=SmartAction.PASS_HDR,
            bitrate_fit_available=True,
        )
        self.assertEqual(build_manual_target_options([hdr])[4].tooltip, _HDR_BLOCK_TEXT)

    def test_bitrate_fit_shortcut_spec_has_no_default_key(self) -> None:
        """비트레이트 맞춤 명령이 출력 해상도 지정 그룹에 기본 키 없이 등록되는지 검증"""
        from src.core.settings.shortcuts import DEFAULT_SHORTCUTS, SHORTCUT_SPEC_BY_ID

        spec = SHORTCUT_SPEC_BY_ID["manual_target.bitrate_fit"]
        self.assertEqual(spec.group_key, "manual_target")
        self.assertEqual(spec.label, "출력 해상도 지정: 비트레이트 맞춤")
        self.assertEqual(DEFAULT_SHORTCUTS["manual_target.bitrate_fit"], "")

    def test_fill_adds_the_bitrate_fit_entry_after_keep(self) -> None:
        """공유 메뉴 구성에 비트레이트 맞춤 항목이 축소 안 함과 규격 사이에 들어가는지 검증"""
        from src.gui.menus.manual_target_menu import MANUAL_TARGET_BITRATE_FIT_LABEL

        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        fill_manual_target_menu(menu, [make_eval(bitrate_fit_available=True)], lambda _value: None)
        texts = [action.text() for action in menu.actions() if not action.isSeparator()]
        self.assertEqual(texts[4], MANUAL_TARGET_BITRATE_FIT_LABEL)

    def test_action_ids_and_menu_text(self) -> None:
        self.assertEqual(manual_target_action_id(None), "manual_target.auto")
        self.assertEqual(manual_target_action_id("keep"), "manual_target.keep")
        self.assertEqual(manual_target_action_id("encode"), "manual_target.encode")
        self.assertEqual(manual_target_action_id("720p"), "manual_target.720p")
        self.assertEqual(menu_text("자동", "Ctrl+0"), "자동\tCtrl+0")
        self.assertEqual(menu_text("자동", ""), "자동")

    def test_encode_designation_option_state_and_tooltip(self) -> None:
        """인코딩 지정 항목이 자동보다 위에 있고, 선택 행이 모두 지정됐을 때만 체크되며 승인 툴팁을 가짐"""
        from src.core.config import RESULT_POLICY_ARCHIVE
        from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY
        from src.gui.menus.manual_target_menu import (
            ENCODE_DESIGNATION_LABEL,
            encode_designation_tip,
        )

        options = build_manual_target_options([make_eval()])
        self.assertEqual(options[0].value, ENCODE_DESIGNATION_KEY)
        self.assertEqual(options[0].label, ENCODE_DESIGNATION_LABEL)
        self.assertTrue(options[0].enabled)
        self.assertFalse(options[0].checked)
        designated = make_eval(manual_target=ENCODE_DESIGNATION_KEY)
        options = build_manual_target_options([designated])
        self.assertTrue(options[0].checked)
        options = build_manual_target_options([designated, make_eval()])
        self.assertFalse(options[0].checked)
        hdr = make_eval(video=make_video(filename="hdr.mp4"), smart_action=SmartAction.PASS_HDR)
        self.assertFalse(build_manual_target_options([hdr])[0].enabled)
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        fill_manual_target_menu(menu, [make_eval()], lambda _value: None)
        encode_action = next(
            action for action in menu.actions() if action.text().split("\t")[0] == ENCODE_DESIGNATION_LABEL
        )
        self.assertTrue(encode_action.isCheckable())
        self.assertEqual(encode_action.toolTip(), encode_designation_tip(RESULT_POLICY_ARCHIVE))
        self.assertEqual(
            encode_action.toolTip(),
            "자동 판정과 관계없이 원본 해상도로 인코딩하도록 지정합니다. "
            "용량 절약 인코딩과 달리 결과 용량이 원본보다 커도 결과를 폐기하지 않습니다.",
        )

    def test_encode_designation_tip_appends_surge_limit_only_for_replace_policy(self) -> None:
        """인코딩 지정 툴팁이 원본 교체 모드에서만 급증 보류 문장을 붙이고 상한은 함수에서 읽는지 검증"""
        from src.core.config import RESULT_POLICY_ARCHIVE, RESULT_POLICY_REPLACE
        from src.core.encode.encode_summary import transform_surge_percent
        from src.gui.menus import manual_target_menu
        from src.gui.menus.manual_target_menu import (
            ENCODE_DESIGNATION_LABEL,
            encode_designation_tip,
        )

        archive_tip = encode_designation_tip(RESULT_POLICY_ARCHIVE)
        self.assertNotIn("교체 대기", archive_tip)
        replace_tip = encode_designation_tip(RESULT_POLICY_REPLACE)
        self.assertIn(
            f" 원본 용량보다 {transform_surge_percent()}% 넘게 커지면 교체 대기로 보류합니다.",
            replace_tip,
        )
        self.assertNotIn("다시 누르면", replace_tip)
        with mock.patch.object(manual_target_menu, "transform_surge_percent", return_value=47):
            changed = encode_designation_tip(RESULT_POLICY_REPLACE)
        self.assertIn("원본 용량보다 47% 넘게", changed)
        self.assertNotIn(f"{transform_surge_percent()}%", changed)
        source_path = Path(str(manual_target_menu.__file__))
        self.assertNotIn("30%", source_path.read_text(encoding="utf-8"))

        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        fill_manual_target_menu(
            menu,
            [make_eval()],
            lambda _value: None,
            result_policy=RESULT_POLICY_REPLACE,
        )
        encode_action = next(
            action for action in menu.actions() if action.text().split("\t")[0] == ENCODE_DESIGNATION_LABEL
        )
        self.assertEqual(encode_action.toolTip(), replace_tip)

    def test_encode_exclude_option_state_and_tooltip(self) -> None:
        """인코딩 제외 항목이 인코딩 지정 바로 뒤에 있고, 선택 행이 모두 제외면 체크되며 해제 안내 툴팁을 가짐"""
        from src.core.resolution_tiers import ENCODE_EXCLUDE_KEY
        from src.gui.menus.manual_target_menu import ENCODE_EXCLUDE_LABEL, ENCODE_EXCLUDE_TIP

        options = build_manual_target_options([make_eval()])
        self.assertEqual(options[1].value, ENCODE_EXCLUDE_KEY)
        self.assertEqual(options[1].label, ENCODE_EXCLUDE_LABEL)
        self.assertTrue(options[1].enabled)
        self.assertFalse(options[1].checked)
        excluded = make_eval(manual_target=ENCODE_EXCLUDE_KEY)
        self.assertTrue(build_manual_target_options([excluded])[1].checked)
        self.assertFalse(build_manual_target_options([excluded, make_eval()])[1].checked)
        hdr = make_eval(video=make_video(filename="hdr.mp4"), smart_action=SmartAction.PASS_HDR)
        self.assertFalse(build_manual_target_options([hdr])[1].enabled)
        self.assertEqual(manual_target_label(ENCODE_EXCLUDE_KEY), ENCODE_EXCLUDE_LABEL)
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        fill_manual_target_menu(menu, [excluded], lambda _value: None)
        exclude_action = next(
            action for action in menu.actions() if action.text().split("\t")[0] == ENCODE_EXCLUDE_LABEL
        )
        self.assertTrue(exclude_action.isCheckable())
        self.assertTrue(exclude_action.isChecked())
        self.assertEqual(exclude_action.toolTip(), ENCODE_EXCLUDE_TIP)

    def test_clear_all_tip_mentions_the_exclusion(self) -> None:
        """직접 지정 모두 해제 툴팁이 인코딩 제외도 지운다는 것을 알리는지 검증"""
        from src.gui.menus.manual_target_menu import MANUAL_TARGET_CLEAR_ALL_TIP

        self.assertIn("인코딩 제외", MANUAL_TARGET_CLEAR_ALL_TIP)

    def test_encode_designation_action_id_has_no_default_key(self) -> None:
        """인코딩 지정 명령이 `인코딩 대상 지정` 그룹에 ID를 유지한 채 기본 키 없이 등록되는지 검증"""
        from src.core.settings.shortcuts import DEFAULT_SHORTCUTS, SHORTCUT_SPEC_BY_ID

        spec = SHORTCUT_SPEC_BY_ID["manual_target.encode"]
        self.assertEqual(spec.group_key, "encode_designation")
        self.assertEqual(DEFAULT_SHORTCUTS["manual_target.encode"], "")

    def test_scale_algorithm_open_menu_spec_has_no_default_key(self) -> None:
        """크기 조절 방식 메뉴 열기 명령이 전용 그룹에 기본 키 없이 등록되는지 검증"""
        from src.core.settings.shortcuts import DEFAULT_SHORTCUTS, SHORTCUT_GROUPS, SHORTCUT_SPECS

        spec = next(s for s in SHORTCUT_SPECS if s.action_id == "scale_algorithm.open_menu")
        self.assertEqual(spec.group_key, "scale_algorithm")
        self.assertEqual(spec.label, "크기 조절 방식 지정 메뉴 열기")
        self.assertEqual(DEFAULT_SHORTCUTS["scale_algorithm.open_menu"], "")
        group = next(group for group in SHORTCUT_GROUPS if group.key == "scale_algorithm")
        self.assertEqual(group.title, "크기 조절 방식 지정")
        # - 명령이 새 그룹으로 옮겨가 옛 출력 해상도 그룹에는 더 이상 없다는 것을 함께 확인
        manual_ids = [s.action_id for s in SHORTCUT_SPECS if s.group_key == "manual_target"]
        self.assertNotIn("scale_algorithm.open_menu", manual_ids)
        self.assertEqual(
            [s.action_id for s in SHORTCUT_SPECS if s.group_key == "scale_algorithm"],
            ["scale_algorithm.open_menu"],
        )

    def test_fill_marks_the_frame_analysis_candidate_tier(self) -> None:
        """비교 창 출력 드롭다운에서 후보 규격만 (축소 후보) 표기를 받는지 검증"""
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        fill_manual_target_menu(menu, [make_eval()], lambda _value: None, candidate_tier="720p")
        texts = [action.text() for action in menu.actions() if not action.isSeparator()]
        self.assertEqual(sum(FRAME_CANDIDATE_SUFFIX.strip() in text for text in texts), 1)
        marked = [text for text in texts if FRAME_CANDIDATE_SUFFIX.strip() in text]
        self.assertTrue(marked[0].startswith("720p"))
        self.assertEqual(manual_target_label("720p"), "720p")
        self.assertEqual(manual_target_label(KEEP_RESOLUTION_KEY), MANUAL_TARGET_KEEP_LABEL)
        self.assertEqual(manual_target_label(None), MANUAL_TARGET_AUTO_LABEL)

    def test_fill_excludes_encode_designation_when_requested(self) -> None:
        """기본 호출에는 `인코딩 지정`, `인코딩 제외`가 있고, 제외를 요청하면 둘 다 빠지며 그 값은 자동으로 보는지 검증"""
        from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY, ENCODE_EXCLUDE_KEY
        from src.gui.menus.manual_target_menu import ENCODE_DESIGNATION_LABEL, ENCODE_EXCLUDE_LABEL

        default_menu = QMenu()
        self.addCleanup(default_menu.deleteLater)
        fill_manual_target_menu(default_menu, [make_eval()], lambda _value: None)
        default_texts = [a.text() for a in default_menu.actions() if not a.isSeparator()]
        self.assertIn(ENCODE_DESIGNATION_LABEL, default_texts)
        self.assertIn(ENCODE_EXCLUDE_LABEL, default_texts)

        compare_menu = QMenu()
        self.addCleanup(compare_menu.deleteLater)
        designated = make_eval(manual_target=ENCODE_DESIGNATION_KEY)
        fill_manual_target_menu(
            compare_menu,
            [designated, make_eval(manual_target=ENCODE_EXCLUDE_KEY)],
            lambda _value: None,
            include_encode_designation=False,
        )
        texts = [a.text() for a in compare_menu.actions() if not a.isSeparator()]
        self.assertNotIn(ENCODE_DESIGNATION_LABEL, texts)
        self.assertNotIn(ENCODE_EXCLUDE_LABEL, texts)
        checked = [
            a.text().split("\t")[0] for a in compare_menu.actions() if a.isChecked()
        ]
        self.assertEqual(checked, [MANUAL_TARGET_AUTO_LABEL])

    def test_fill_hides_the_bitrate_fit_item_when_requested(self) -> None:
        """고정 규격만 보이는 메뉴에서는 비트레이트 맞춤 항목을 빼고 그 값으로 지정된 행을 자동으로 보는지 검증"""
        from src.core.resolution_tiers import BITRATE_FIT_KEY
        from src.gui.menus.manual_target_menu import MANUAL_TARGET_BITRATE_FIT_LABEL

        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        fill_manual_target_menu(
            menu,
            [make_eval(manual_target=BITRATE_FIT_KEY, bitrate_fit_available=True)],
            lambda _value: None,
            hide_bitrate_fit=True,
        )
        texts = [action.text().split("\t")[0] for action in menu.actions() if not action.isSeparator()]
        self.assertNotIn(MANUAL_TARGET_BITRATE_FIT_LABEL, texts)
        checked = [
            action.text().split("\t")[0] for action in menu.actions() if action.isChecked()
        ]
        self.assertEqual(checked, [MANUAL_TARGET_AUTO_LABEL])

    def test_fill_keeps_one_separator_before_the_tiers(self) -> None:
        """인코딩 지정/제외를 담아도, 빼도 규격 묶음 앞에 구분선이 한 번만 들어가는지 검증"""
        for include in (True, False):
            menu = QMenu()
            self.addCleanup(menu.deleteLater)
            fill_manual_target_menu(
                menu,
                [make_eval()],
                lambda _value: None,
                include_encode_designation=include,
            )
            pattern = [action.isSeparator() for action in menu.actions()]
            self.assertEqual(pattern.count(True), 1, include)
            first_tier = next(
                index for index, action in enumerate(menu.actions()) if action.text().startswith("4K")
            )
            self.assertTrue(pattern[first_tier - 1])

    def test_auto_tooltip_notes_that_a_resolution_replaces_the_designations(self) -> None:
        """인코딩 지정/제외가 하위 메뉴 밖에 있을 때 `자동` 툴팁이 대체 관계를 알리는지 검증"""
        from src.gui.menus.manual_target_menu import MANUAL_TARGET_MENU_TIP

        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        fill_manual_target_menu(
            menu,
            [make_eval()],
            lambda _value: None,
            include_encode_designation=False,
            note_encode_replacement=True,
        )
        auto = next(action for action in menu.actions() if action.text() == MANUAL_TARGET_AUTO_LABEL)
        self.assertEqual(auto.toolTip(), MANUAL_TARGET_MENU_TIP)
        self.assertIn("인코딩 지정", MANUAL_TARGET_MENU_TIP)
        self.assertIn("인코딩 제외", MANUAL_TARGET_MENU_TIP)
        self.assertNotIn("기존 직접 지정", MANUAL_TARGET_MENU_TIP)
        plain = QMenu()
        self.addCleanup(plain.deleteLater)
        fill_manual_target_menu(plain, [make_eval()], lambda _value: None)
        plain_auto = next(
            action for action in plain.actions() if action.text() == MANUAL_TARGET_AUTO_LABEL
        )
        self.assertNotEqual(plain_auto.toolTip(), MANUAL_TARGET_MENU_TIP)

    def test_fill_adds_candidate_and_clear_entries(self) -> None:
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        chosen: list[str | None] = []
        clears: list[bool] = []
        applies: list[bool] = []
        fill_manual_target_menu(
            menu,
            [make_eval()],
            chosen.append,
            on_clear_all=lambda: clears.append(True),
            on_apply_candidates=lambda: applies.append(True),
            shortcuts={"manual_target.auto": "Ctrl+0"},
        )
        texts = [action.text() for action in menu.actions() if not action.isSeparator()]
        self.assertIn(FRAME_CANDIDATES_LABEL, texts)
        self.assertIn(MANUAL_TARGET_CLEAR_ALL_LABEL, texts)
        next(action for action in menu.actions() if action.text().startswith(FRAME_CANDIDATES_LABEL)).trigger()
        next(action for action in menu.actions() if action.text() == MANUAL_TARGET_CLEAR_ALL_LABEL).trigger()
        self.assertEqual((applies, clears), ([True], [True]))

    def test_blocked_reason_disables_every_entry_with_the_shared_reason(self) -> None:
        """작업 중 사유가 있으면 후보 적용과 모두 해제를 포함한 모든 실행 항목이 사유 툴팁과 함께 비활성인지 검증"""
        from src.gui.menus.manual_target_menu import MANUAL_TARGET_BUSY_TIP

        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        fill_manual_target_menu(
            menu,
            [make_eval()],
            lambda _value: None,
            on_clear_all=lambda: None,
            on_apply_candidates=lambda: None,
            blocked_reason=MANUAL_TARGET_BUSY_TIP,
        )
        entries = [action for action in menu.actions() if not action.isSeparator()]
        self.assertTrue(entries)
        for action in entries:
            self.assertFalse(action.isEnabled(), action.text())
            self.assertEqual(action.toolTip(), MANUAL_TARGET_BUSY_TIP, action.text())
            self.assertEqual(action.statusTip(), MANUAL_TARGET_BUSY_TIP, action.text())


if __name__ == "__main__":
    unittest.main()

"""필터 바의 외부 동작(시그널 순서, 지연 반영, 메뉴, 예외 규칙, 복원)을 고정하는 특성화 테스트

- 모든 단언은 현재 제품 코드의 공개 위젯과 메서드만으로 관찰한 값이다
- 시그널은 (시그널 이름, 인자, 슬롯 안에서 읽은 공개 상태) 목록으로 순서를 비교한다
"""

from __future__ import annotations

import os
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from src.gui.constants import COLUMN_PRESETS, PRESET_TOOLTIPS
from src.gui.styles.icons import get_active_palette, get_icon
from src.gui.widgets.filter_bar import (
    RESET_BUTTON_TEXT,
    RESET_TOOLTIP_HINT,
    SEARCH_DEBOUNCE_MS,
    FilterTuningBar,
)
from src.gui.widgets.filter_bar_chips import REVIEW_CHIP_LABEL, VARY_CHIP_LABEL
from src.gui.widgets.header_bar import HeaderBar
from src.gui.widgets.row_group_menu import row_group_action_row
from tests._gui_helpers import (
    GuiTestCase,
    button_menu,
    button_menu_action,
    button_menu_actions,
    filter_bar_badge,
)

_APP = QApplication.instance() or QApplication([])

# - (시그널 이름, 시그널 인자, 슬롯 안에서 읽은 공개 상태) 한 항목
TraceEntry = tuple[str, tuple[object, ...], object]


def _make_bar() -> FilterTuningBar:
    """정리를 등록하고 필터 활성으로 표시한 필터 바를 만듦"""
    bar = FilterTuningBar()
    bar.set_any_filter_active(True)
    return bar


def _search_timer(bar: FilterTuningBar) -> QTimer:
    """필터 바가 가진 검색 지연 타이머(단발, 150ms)를 찾아 반환"""
    timers = [
        timer
        for timer in bar.findChildren(QTimer)
        if timer.isSingleShot() and timer.interval() == SEARCH_DEBOUNCE_MS
    ]
    if len(timers) != 1:
        raise AssertionError(f"검색 지연 타이머가 하나가 아님: {len(timers)}")
    return timers[0]


def _reset_tooltip(count: int, labels: list[str]) -> list[str]:
    """초기화 버튼 툴팁을 활성 필터 개수와 이름 목록으로 조립"""
    lines = [RESET_BUTTON_TEXT]
    if labels:
        lines.append(f"적용 중인 필터 ({count}개)")
        lines.extend(f"- {label}" for label in labels)
    lines.append(RESET_TOOLTIP_HINT)
    return lines


def _row_group_option_states(bar: FilterTuningBar) -> tuple[tuple[str, int, bool], ...]:
    """행 묶기 메뉴의 선택 가능한 항목별 (이름, 개수, 알약 숨김) 목록"""
    states: list[tuple[str, int, bool]] = []
    for action in button_menu_actions(bar.btn_row_group):
        if not action.isCheckable():
            continue
        row = row_group_action_row(action)
        if row is None:
            states.append((action.text(), 0, True))
            continue
        states.append((action.text(), row.badge.count, row.badge.isHidden()))
    return tuple(states)


class FilterBarDebounceTests(GuiTestCase):
    """검색 입력의 지연 반영과 빈 입력, 대기 반영의 시그널 횟수를 검증"""

    def test_typing_emits_once_after_the_last_input(self) -> None:
        """빠르게 이어 친 글자는 즉시 알리지 않고 마지막 입력 뒤 한 번만 알림"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        trace: list[TraceEntry] = []
        bar.filter_changed.connect(
            lambda: trace.append(("filter_changed", (), bar.search_edit.text()))
        )

        bar.search_edit.setText("c")
        bar.search_edit.setText("cl")
        bar.search_edit.setText("clip")
        self.assertEqual(trace, [])

        timer = _search_timer(bar)
        self.assertTrue(timer.isActive())
        self.assertEqual(timer.interval(), SEARCH_DEBOUNCE_MS)
        self.assertTrue(timer.isSingleShot())

        # - 스케줄러 시각을 기다리지 않고 만기 시그널을 직접 보내 지연 반영을 실행
        timer.stop()
        timer.timeout.emit()
        _APP.processEvents()
        self.assertEqual(trace, [("filter_changed", (), "clip")])

    def test_second_input_restarts_the_timer(self) -> None:
        """두 번째 입력이 대기 타이머를 처음부터 다시 시작함"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        trace: list[TraceEntry] = []
        bar.filter_changed.connect(
            lambda: trace.append(("filter_changed", (), bar.search_edit.text()))
        )

        timer = _search_timer(bar)
        starts: list[None] = []
        original_start = timer.start

        def record_start() -> None:
            starts.append(None)
            original_start()

        patcher = mock.patch.object(timer, "start", new=record_start)
        patcher.start()
        self.addCleanup(patcher.stop)

        bar.search_edit.setText("c")
        self.assertEqual(starts, [None])
        bar.search_edit.setText("cl")
        self.assertEqual(starts, [None, None])
        self.assertTrue(timer.isActive())

        timer.stop()
        timer.timeout.emit()
        _APP.processEvents()
        self.assertEqual(trace, [("filter_changed", (), "cl")])

    def test_empty_string_emits_synchronously_and_a_second_clear_does_nothing(self) -> None:
        """검색어를 비우면 기다리지 않고 한 번 알리고, 같은 빈 값 재설정은 알리지 않음"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        trace: list[TraceEntry] = []
        bar.filter_changed.connect(
            lambda: trace.append(("filter_changed", (), bar.search_edit.text()))
        )

        bar.search_edit.setText("clip")
        bar.search_edit.setText("")
        self.assertEqual(trace, [("filter_changed", (), "")])
        bar.search_edit.setText("")
        _APP.processEvents()
        self.assertEqual(trace, [("filter_changed", (), "")])

        # - 즉시 알리면서 대기 타이머를 멈췄으므로 예정 시각에 더 알릴 것이 남지 않음
        self.assertFalse(_search_timer(bar).isActive())

    def test_flush_pending_twice_emits_once(self) -> None:
        """대기 반영을 연달아 요청해도 한 번만 알리고 이후 타이머는 남지 않음"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        trace: list[TraceEntry] = []
        bar.filter_changed.connect(
            lambda: trace.append(("filter_changed", (), bar.search_edit.text()))
        )

        bar.search_edit.setText("clip")
        self.assertEqual(trace, [])
        bar.flush_pending()
        bar.flush_pending()
        self.assertEqual(trace, [("filter_changed", (), "clip")])
        self.assertFalse(_search_timer(bar).isActive())

    def test_blank_only_input_goes_through_the_delay_and_counts_zero(self) -> None:
        """공백만 입력하면 지연 경로를 거치고 활성 검색 필터로는 세지 않음"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        trace: list[TraceEntry] = []
        bar.filter_changed.connect(
            lambda: trace.append(
                (
                    "filter_changed",
                    (),
                    (
                        filter_bar_badge(bar.btn_reset_filters).count,
                        bar.btn_reset_filters.toolTip().splitlines(),
                    ),
                )
            )
        )

        bar.search_edit.setText("   ")
        self.assertEqual(trace, [])
        timer = _search_timer(bar)
        self.assertTrue(timer.isActive())

        timer.stop()
        timer.timeout.emit()
        _APP.processEvents()
        self.assertEqual(trace, [("filter_changed", (), (0, _reset_tooltip(0, [])))])



class FilterBarChipResetTests(GuiTestCase):
    """두 필터 칩과 통합 초기화 버튼의 집계, 노출, 시그널 동작을 검증"""

    def _chip_snapshot(self, bar: FilterTuningBar) -> tuple[object, ...]:
        """슬롯 안에서 읽는 칩 상태와 초기화 버튼 집계"""
        return (
            bar.review_filter_enabled,
            bar.vary_filter_enabled,
            filter_bar_badge(bar.btn_reset_filters).count,
            bar.btn_reset_filters.toolTip().splitlines(),
            bar.btn_review_filter.isHidden(),
            bar.btn_vary_filter.isHidden(),
        )

    def test_chip_signals_report_counts_and_visibility(self) -> None:
        """칩 클릭과 대상 소멸이 한 번씩 알리고, 알리는 동안 집계가 이미 갱신됨"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(3)
        bar.set_vary_flagged_count(1)
        trace: list[TraceEntry] = []
        bar.chip_filters_changed.connect(
            lambda review, vary: trace.append(
                ("chip_filters_changed", (review, vary), self._chip_snapshot(bar))
            )
        )

        bar.btn_review_filter.click()
        expected = [
            (
                "chip_filters_changed",
                (True, False),
                (
                    True,
                    False,
                    1,
                    _reset_tooltip(1, [REVIEW_CHIP_LABEL]),
                    False,
                    False,
                ),
            )
        ]
        self.assertEqual(trace, expected)
        _APP.processEvents()
        self.assertEqual(trace, expected)

        bar.btn_vary_filter.click()
        expected.append(
            (
                "chip_filters_changed",
                (True, True),
                (
                    True,
                    True,
                    2,
                    _reset_tooltip(2, [REVIEW_CHIP_LABEL, VARY_CHIP_LABEL]),
                    False,
                    False,
                ),
            )
        )
        self.assertEqual(trace, expected)

        # - 대상 수가 0이 되면 알리는 동안에는 칩이 보이고, 반환 뒤에 숨김
        bar.set_review_flagged_count(0)
        expected.append(
            (
                "chip_filters_changed",
                (False, True),
                (
                    False,
                    True,
                    1,
                    _reset_tooltip(1, [VARY_CHIP_LABEL]),
                    False,
                    False,
                ),
            )
        )
        self.assertEqual(trace, expected)
        self.assertTrue(bar.btn_review_filter.isHidden())
        _APP.processEvents()
        self.assertEqual(trace, expected)

        bar.set_review_flagged_count(0)
        self.assertEqual(trace, expected)

    def test_restore_paths_do_not_emit_and_respect_missing_targets(self) -> None:
        """초기화와 복원은 칩 시그널을 내지 않고, 대상이 0인 칩은 켜지 않음"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(3)
        bar.set_vary_flagged_count(1)
        trace: list[TraceEntry] = []
        bar.chip_filters_changed.connect(
            lambda review, vary: trace.append(("chip_filters_changed", (review, vary), None))
        )

        bar.clear_chip_filters()
        self.assertEqual(trace, [])
        bar.set_chip_filters(review=True, vary=True)
        self.assertEqual(trace, [])
        self.assertTrue(bar.review_filter_enabled)
        self.assertTrue(bar.vary_filter_enabled)

        bar.set_review_flagged_count(0)
        trace.clear()
        bar.set_chip_filters(review=True, vary=False)
        self.assertEqual(trace, [])
        self.assertFalse(bar.review_filter_enabled)

    def test_committed_restore_unchecks_zero_target_chips(self) -> None:
        """첫 표 반영 뒤 대상이 0인 복원 칩은 꺼지고 숨으며 꺼짐을 한 번 알림"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(0)
        bar.set_vary_flagged_count(0)
        trace: list[TraceEntry] = []
        bar.chip_filters_changed.connect(
            lambda review, vary: trace.append(("chip_filters_changed", (review, vary), None))
        )

        bar.restore_chip_filters(review=True, vary=True, hold=True)
        self.assertTrue(bar.review_filter_enabled)
        self.assertTrue(bar.vary_filter_enabled)
        bar.commit_restored_chip_filters()

        self.assertFalse(bar.review_filter_enabled)
        self.assertFalse(bar.vary_filter_enabled)
        self.assertTrue(bar.btn_review_filter.isHidden())
        self.assertTrue(bar.btn_vary_filter.isHidden())
        self.assertEqual(trace, [("chip_filters_changed", (False, False), None)])

    def test_committed_restore_rechecks_chip_when_targets_arrive(self) -> None:
        """표 반영 뒤 대상 수가 양수로 갱신되면 복원한 칩 켜짐을 다시 적용하고 알림"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(0)
        trace: list[TraceEntry] = []
        bar.chip_filters_changed.connect(
            lambda review, vary: trace.append(("chip_filters_changed", (review, vary), None))
        )
        bar.restore_chip_filters(review=True, vary=False, hold=True)

        bar.commit_restored_chip_filters()
        self.assertFalse(bar.review_filter_enabled)
        self.assertEqual(trace, [("chip_filters_changed", (False, False), None)])

        bar.set_review_flagged_count(1)
        self.assertTrue(bar.review_filter_enabled)
        self.assertFalse(bar.btn_review_filter.isHidden())
        self.assertEqual(
            trace,
            [
                ("chip_filters_changed", (False, False), None),
                ("chip_filters_changed", (True, False), None),
            ],
        )

    def test_pinned_chip_stays_checked_after_restore_commit(self) -> None:
        """대상 수 0 고정 칩은 두 칩 모두 복원 확정 뒤에도 켜진 채로 남고 고정이 풀리면 숨겨짐"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(0)
        bar.set_vary_flagged_count(0)
        trace: list[TraceEntry] = []
        bar.chip_filters_changed.connect(
            lambda review, vary: trace.append(("chip_filters_changed", (review, vary), None))
        )
        bar.restore_chip_filters(review=True, vary=True, hold=True)
        bar.set_review_flagged_count(0, pinned=True)
        bar.set_vary_flagged_count(0, pinned=True)
        bar.commit_restored_chip_filters()

        self.assertTrue(bar.review_filter_enabled)
        self.assertTrue(bar.vary_filter_enabled)
        self.assertFalse(bar.btn_review_filter.isHidden())
        self.assertFalse(bar.btn_vary_filter.isHidden())
        self.assertEqual(trace, [])

        bar.set_review_flagged_count(0, pinned=False)
        self.assertFalse(bar.review_filter_enabled)
        self.assertTrue(bar.btn_review_filter.isHidden())
        self.assertTrue(bar.vary_filter_enabled)
        self.assertFalse(bar.btn_vary_filter.isHidden())
        self.assertEqual(trace, [("chip_filters_changed", (False, True), None)])

        bar.set_vary_flagged_count(0, pinned=False)
        self.assertFalse(bar.vary_filter_enabled)
        self.assertTrue(bar.btn_vary_filter.isHidden())
        self.assertEqual(
            trace,
            [
                ("chip_filters_changed", (False, True), None),
                ("chip_filters_changed", (False, False), None),
            ],
        )

    def test_restore_both_chips_then_counts_arrive_in_either_order(self) -> None:
        """두 칩을 복원한 뒤 두 칩의 양수 대상 수가 어느 순서로 도착해도 둘 다 켜짐"""
        for first in ("review", "vary"):
            with self.subTest(first=first):
                bar = _make_bar()
                self.addCleanup(bar.close)
                bar.set_review_flagged_count(0)
                bar.set_vary_flagged_count(0)
                bar.restore_chip_filters(review=True, vary=True, hold=True)
                if first == "review":
                    bar.set_review_flagged_count(1)
                    bar.set_vary_flagged_count(2)
                else:
                    bar.set_vary_flagged_count(2)
                    bar.set_review_flagged_count(1)
                bar.commit_restored_chip_filters()

                self.assertTrue(bar.review_filter_enabled)
                self.assertTrue(bar.vary_filter_enabled)
                self.assertFalse(bar.btn_review_filter.isHidden())
                self.assertFalse(bar.btn_vary_filter.isHidden())
                self.assertEqual(bar.chip_filters_for_snapshot(), (True, True))

    def test_restore_with_zero_counts_commit_turns_chips_off_and_drops_saved_flag(self) -> None:
        """대상 수 0으로 복원을 확정하면 칩을 끄고 숨기며 저장 스냅샷의 켜짐도 버림"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(0)
        bar.set_vary_flagged_count(0)
        trace: list[TraceEntry] = []
        bar.chip_filters_changed.connect(
            lambda review, vary: trace.append(("chip_filters_changed", (review, vary), None))
        )
        bar.restore_chip_filters(review=True, vary=True, hold=True)
        self.assertEqual(bar.chip_filters_for_snapshot(), (True, True))

        bar.commit_restored_chip_filters()

        self.assertFalse(bar.review_filter_enabled)
        self.assertFalse(bar.vary_filter_enabled)
        self.assertTrue(bar.btn_review_filter.isHidden())
        self.assertTrue(bar.btn_vary_filter.isHidden())
        self.assertEqual(bar.chip_filters_for_snapshot(), (False, False))
        self.assertEqual(trace, [("chip_filters_changed", (False, False), None)])

    def test_transient_positive_or_pinned_count_before_commit_keeps_restore_intent(self) -> None:
        """commit 전 양수나 고정이 잠시 지나가고 0이 되어도 복원 의도가 남아 뒤 양수에 다시 켜짐"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(0)
        bar.restore_chip_filters(review=True, vary=False, hold=True)
        trace: list[TraceEntry] = []
        bar.chip_filters_changed.connect(
            lambda review, vary: trace.append(("chip_filters_changed", (review, vary), None))
        )

        bar.set_review_flagged_count(1)
        bar.set_review_flagged_count(0)
        bar.commit_restored_chip_filters()
        self.assertFalse(bar.review_filter_enabled)
        self.assertTrue(bar.btn_review_filter.isHidden())

        bar.set_review_flagged_count(1)
        self.assertTrue(bar.review_filter_enabled)
        self.assertFalse(bar.btn_review_filter.isHidden())
        self.assertEqual(
            trace,
            [
                ("chip_filters_changed", (False, False), None),
                ("chip_filters_changed", (True, False), None),
            ],
        )

    def test_transient_pin_before_commit_keeps_restore_intent(self) -> None:
        """commit 전 잠시 고정된 칩도 고정이 풀린 뒤 0이 되었다가 다시 양수가 오면 켜짐"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(0)
        bar.restore_chip_filters(review=True, vary=False, hold=True)

        bar.set_review_flagged_count(0, pinned=True)
        bar.set_review_flagged_count(0, pinned=False)
        bar.commit_restored_chip_filters()
        self.assertFalse(bar.review_filter_enabled)
        self.assertTrue(bar.btn_review_filter.isHidden())

        bar.set_review_flagged_count(1)
        self.assertTrue(bar.review_filter_enabled)
        self.assertFalse(bar.btn_review_filter.isHidden())

    def test_programmatic_zero_uncheck_keeps_other_chip_restore_state(self) -> None:
        """대상 수 0으로 다른 칩이 내부에서 꺼져도 복원 중인 칩의 의도가 지워지지 않음"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(0)
        bar.set_vary_flagged_count(0)
        bar.restore_chip_filters(review=True, vary=True, hold=True)

        bar.set_review_flagged_count(1)
        bar.set_review_flagged_count(0)
        bar.commit_restored_chip_filters()

        self.assertFalse(bar.review_filter_enabled)
        self.assertFalse(bar.vary_filter_enabled)
        self.assertTrue(bar.btn_review_filter.isHidden())
        self.assertTrue(bar.btn_vary_filter.isHidden())
        self.assertEqual(bar.chip_filters_for_snapshot(), (False, False))

        bar.set_vary_flagged_count(1)
        self.assertTrue(bar.vary_filter_enabled)
        self.assertFalse(bar.btn_vary_filter.isHidden())

    def test_user_toggle_clears_both_restore_intents(self) -> None:
        """복원 중 사용자가 한 칩을 누르면 두 칩의 복원 의도가 지워져 뒤 갱신이 칩을 켜지 않음"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(0)
        bar.set_vary_flagged_count(0)
        bar.restore_chip_filters(review=True, vary=True, hold=True)

        bar.btn_review_filter.click()
        self.assertFalse(bar.review_filter_enabled)
        self.assertTrue(bar.vary_filter_enabled)

        # - 의도가 지워졌으므로 대상 수 0 갱신이 남은 vary 칩도 정상 규칙으로 끔
        bar.set_vary_flagged_count(0)
        self.assertFalse(bar.vary_filter_enabled)
        self.assertTrue(bar.btn_vary_filter.isHidden())

        bar.set_vary_flagged_count(1)
        bar.commit_restored_chip_filters()
        self.assertFalse(bar.review_filter_enabled)
        self.assertFalse(bar.vary_filter_enabled)
        self.assertEqual(bar.chip_filters_for_snapshot(), (False, False))

    def test_snapshot_reports_pending_restore_before_commit(self) -> None:
        """첫 표 반영 전 복원 중인 칩은 내부 체크 변화 없이도 저장 스냅샷에서 켜짐으로 보임"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_review_flagged_count(0)
        bar.set_vary_flagged_count(0)
        bar.restore_chip_filters(review=True, vary=True, hold=True)
        self.assertEqual(bar.chip_filters_for_snapshot(), (True, True))

        bar.commit_restored_chip_filters()
        self.assertEqual(bar.chip_filters_for_snapshot(), (False, False))

    def test_reset_tooltip_lists_active_filters_in_order(self) -> None:
        """검색어, 열 필터, 두 칩 순서로 총 개수와 툴팁을 만듦"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_active_column_filter_count(2)
        bar.set_review_flagged_count(3)
        bar.set_vary_flagged_count(1)
        bar.btn_review_filter.click()
        bar.btn_vary_filter.click()
        bar.search_edit.setText("clip")

        self.assertEqual(filter_bar_badge(bar.btn_reset_filters).count, 5)
        self.assertEqual(
            bar.btn_reset_filters.toolTip().splitlines(),
            _reset_tooltip(
                5,
                ["검색어: clip", "열 필터 2개", REVIEW_CHIP_LABEL, VARY_CHIP_LABEL],
            ),
        )

    def test_inactive_any_filter_hides_reset_button_despite_counts(self) -> None:
        """프록시가 비활성으로 알리면 개수가 있어도 초기화 버튼을 숨김"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_active_column_filter_count(2)
        bar.set_review_flagged_count(3)
        bar.btn_review_filter.click()
        self.assertFalse(bar.btn_reset_filters.isHidden())

        bar.set_any_filter_active(False)
        self.assertTrue(bar.btn_reset_filters.isHidden())



class FilterBarCommandSignalTests(GuiTestCase):
    """초기화, 크기 맞춤, 프리셋, 좁게 보기가 내는 요청 시그널을 검증"""

    def test_each_command_button_emits_only_its_own_request_once(self) -> None:
        """두 버튼이 각자 하나의 요청만 한 번 내보냄"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        trace: list[TraceEntry] = []
        bar.reset_filters_requested.connect(
            lambda: trace.append(("reset_filters_requested", (), None))
        )
        bar.auto_fit_requested.connect(
            lambda: trace.append(("auto_fit_requested", (), None))
        )

        bar.btn_reset_filters.click()
        self.assertEqual([entry[0] for entry in trace], ["reset_filters_requested"])
        _APP.processEvents()
        self.assertEqual(len(trace), 1)

        bar.btn_auto_fit.click()
        self.assertEqual(
            [entry[0] for entry in trace],
            ["reset_filters_requested", "auto_fit_requested"],
        )
        _APP.processEvents()
        self.assertEqual(len(trace), 2)

    def test_preset_click_emits_after_label_and_check_update(self) -> None:
        """프리셋 항목 클릭은 라벨과 체크를 먼저 바꾼 뒤 키를 한 번 알림"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        trace: list[TraceEntry] = []
        bar.column_preset_selected.connect(
            lambda key: trace.append(
                (
                    "column_preset_selected",
                    (key,),
                    (
                        bar.btn_column_preset.text(),
                        [
                            action.text()
                            for action in button_menu_actions(bar.btn_column_preset)
                            if action.isChecked()
                        ],
                    ),
                )
            )
        )

        button_menu_action(bar.btn_column_preset, "인코딩").trigger()
        expected = [("column_preset_selected", ("encode",), ("열: 인코딩", ["인코딩"]))]
        self.assertEqual(trace, expected)
        _APP.processEvents()
        self.assertEqual(trace, expected)

        # - 저장값 복원 경로는 키를 바꾸되 시그널을 내지 않음
        bar.set_column_preset("all")
        self.assertEqual(trace, expected)
        self.assertEqual(bar.btn_column_preset.text(), "열: 전체")

    def test_compact_click_emits_after_appearance_update(self) -> None:
        """좁게 보기 클릭은 아이콘, 접근성 이름, 상태를 먼저 바꾼 뒤 새 상태를 한 번 알림"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        trace: list[TraceEntry] = []
        bar.compact_toggled.connect(
            lambda enabled: trace.append(
                (
                    "compact_toggled",
                    (enabled,),
                    (
                        bar.is_compact(),
                        bar.btn_compact.accessibleName(),
                        bar.btn_compact.icon().pixmap(14, 14).toImage(),
                    ),
                )
            )
        )

        bar.btn_compact.click()
        expected = [
            (
                "compact_toggled",
                (True,),
                (
                    True,
                    "기본 크기로 보기",
                    get_icon("maximize-2", palette=get_active_palette(), size=14)
                    .pixmap(14, 14)
                    .toImage(),
                ),
            )
        ]
        self.assertEqual(trace, expected)
        _APP.processEvents()
        self.assertEqual(trace, expected)

        bar.set_compact(False)
        self.assertEqual(trace, expected)
        self.assertFalse(bar.is_compact())
        self.assertEqual(bar.btn_compact.accessibleName(), "좁게 보기")



class FilterBarMenuTests(GuiTestCase):
    """열 프리셋과 행 묶기 메뉴의 항목, 개수, 시그널 순서를 검증"""

    def test_every_preset_menu_action_has_a_purpose_tooltip(self) -> None:
        """필터 바 열 프리셋 드롭다운의 모든 항목이 비어 있지 않은 목적 툴팁을 갖는지 검증"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        actions = {
            action.text(): action
            for action in button_menu_actions(bar.btn_column_preset)
        }
        self.assertEqual(set(actions), set(COLUMN_PRESETS.values()))
        for preset_key, label in COLUMN_PRESETS.items():
            with self.subTest(preset=preset_key):
                self.assertTrue(actions[label].toolTip().strip())
                self.assertEqual(actions[label].toolTip(), PRESET_TOOLTIPS[preset_key])

    def test_opening_emits_once_and_applies_counts_in_the_same_opening(self) -> None:
        """메뉴를 열 때 한 번 알리고, 슬롯이 공급한 개수가 같은 열기에서 알약으로 보임"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_row_group_options([("folder", "폴더"), ("column:4", "코덱")])
        trace: list[TraceEntry] = []

        def on_opening() -> None:
            bar.set_row_group_counts({"folder": 2, "column:4": 5})
            trace.append(("row_group_menu_opening", (), _row_group_option_states(bar)))

        bar.row_group_menu_opening.connect(on_opening)
        button_menu(bar.btn_row_group).aboutToShow.emit()
        expected_states = (
            ("없음", 0, True),
            ("폴더", 2, False),
            ("코덱", 5, False),
        )
        self.assertEqual(trace, [("row_group_menu_opening", (), expected_states)])
        # - 다시 만들어진 항목도 같은 개수를 이어서 가짐
        self.assertEqual(_row_group_option_states(bar), expected_states)

    def test_selection_updates_options_emits_once_and_keeps_action(self) -> None:
        """선택 슬롯이 항목과 현재 키를 다시 반영해도 실행 항목이 살아 있고 한 번만 알림"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_row_group_options([("folder", "폴더"), ("column:4", "코덱")])
        target = button_menu_action(bar.btn_row_group, "코덱")
        trace: list[TraceEntry] = []

        def on_selected(key: str) -> None:
            bar.set_row_group_options([("folder", "폴더"), ("column:4", "코덱")])
            bar.set_row_group(key, label="코덱", count=2)
            trace.append(
                (
                    "row_group_selected",
                    (key,),
                    (target.isChecked(), bar.btn_row_group.text()),
                )
            )

        bar.row_group_selected.connect(on_selected)
        target.trigger()
        expected = [("row_group_selected", ("column:4",), (True, "그룹: 코덱"))]
        self.assertEqual(trace, expected)
        self.assertIn(
            "코덱", [action.text() for action in button_menu_actions(bar.btn_row_group)]
        )
        _APP.processEvents()
        self.assertEqual(trace, expected)

    def test_expand_and_collapse_emit_once_without_selection(self) -> None:
        """펼치기와 접기는 각각 한 번만 알리고 묶기 선택 시그널은 내지 않음"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        bar.set_row_group_options([("folder", "폴더"), ("column:4", "코덱")])
        bar.set_row_group("column:4", label="코덱", count=2)
        trace: list[TraceEntry] = []
        bar.row_group_selected.connect(
            lambda key: trace.append(("row_group_selected", (key,), None))
        )
        bar.expand_all_groups_requested.connect(
            lambda: trace.append(("expand_all_groups_requested", (), None))
        )
        bar.collapse_all_groups_requested.connect(
            lambda: trace.append(("collapse_all_groups_requested", (), None))
        )

        button_menu_action(bar.btn_row_group, "모든 그룹 펼치기").trigger()
        button_menu_action(bar.btn_row_group, "모든 그룹 접기").trigger()
        self.assertEqual(
            [entry[0] for entry in trace],
            ["expand_all_groups_requested", "collapse_all_groups_requested"],
        )
        _APP.processEvents()
        self.assertEqual(len(trace), 2)



class FilterBarExceptionRestoreTests(GuiTestCase):
    """예외 규칙 토큰 정규화와 저장값 복원의 시그널, 헤더 반영을 검증"""

    def _attached_bar(self) -> tuple[FilterTuningBar, HeaderBar]:
        """예외 규칙 버튼을 붙인 필터 바와 그 헤더 바를 만듦"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        header = HeaderBar(parent=bar)
        self.addCleanup(header.close)
        bar.attach_exception_button(header)
        return bar, header

    def test_tokens_are_trimmed_deduplicated_and_emit_each_call(self) -> None:
        """앞뒤 공백과 빈 값은 걷어내고 같은 목록을 다시 설정해도 호출마다 한 번 알림"""
        bar, header = self._attached_bar()
        trace: list[TraceEntry] = []
        bar.exceptions_changed.connect(
            lambda: trace.append(
                (
                    "exceptions_changed",
                    (),
                    (
                        bar.get_exception_tokens(),
                        "활성 규칙 (2개): @hevc, @hevc"
                        in header.btn_edit_exceptions.toolTip(),
                    ),
                )
            )
        )

        bar.set_exception_tokens([" @hevc ", "", "@hevc"])
        expected = [("exceptions_changed", (), (["@hevc", "@hevc"], True))]
        self.assertEqual(trace, expected)
        self.assertEqual(bar.get_exception_tokens(), ["@hevc", "@hevc"])

        bar.set_exception_tokens([" @hevc ", "", "@hevc"])
        self.assertEqual(len(trace), 2)
        _APP.processEvents()
        self.assertEqual(len(trace), 2)

    def test_get_exception_tokens_returns_a_copy(self) -> None:
        """반환 목록을 고쳐도 필터 바가 가진 토큰은 바뀌지 않음"""
        bar, _header = self._attached_bar()
        bar.set_exception_tokens(["@hevc"])
        returned = bar.get_exception_tokens()
        returned.append("junk")

        self.assertEqual(bar.get_exception_tokens(), ["@hevc"])

    def test_disabled_count_and_header_attach_emit_nothing(self) -> None:
        """비활성 수 변경과 헤더 바 연결은 예외 규칙 변경 시그널을 내지 않음"""
        bar = _make_bar()
        self.addCleanup(bar.close)
        trace: list[TraceEntry] = []
        bar.exceptions_changed.connect(
            lambda: trace.append(("exceptions_changed", (), None))
        )

        bar.set_disabled_exception_count(3)
        header = HeaderBar(parent=bar)
        self.addCleanup(header.close)
        bar.attach_exception_button(header)
        _APP.processEvents()
        self.assertEqual(trace, [])

    def test_sync_filter_state_restores_without_emitting(self) -> None:
        """대기 입력이 있어도 저장값 복원은 검색어, 토큰, 헤더, 집계를 바로 맞추고 알리지 않음"""
        bar, header = self._attached_bar()
        bar.set_exception_tokens(["old"])
        trace: list[TraceEntry] = []
        bar.filter_changed.connect(
            lambda: trace.append(("filter_changed", (), bar.search_edit.text()))
        )
        bar.exceptions_changed.connect(
            lambda: trace.append(("exceptions_changed", (), bar.get_exception_tokens()))
        )

        # - 아직 반영하지 않은 입력이 남은 상태
        bar.search_edit.setText("typed")
        bar.sync_filter_state(search="  saved  ", exception_tokens=["@hevc", " v.x < 5 "])

        self.assertEqual(bar.search_edit.text(), "  saved  ")
        self.assertEqual(bar.get_exception_tokens(), ["@hevc", "v.x < 5"])
        self.assertEqual(header._exception_badge.count, 2)
        self.assertIn("활성 규칙 (2개)", header.btn_edit_exceptions.toolTip())
        self.assertEqual(filter_bar_badge(bar.btn_reset_filters).count, 1)
        self.assertEqual(
            bar.btn_reset_filters.toolTip().splitlines(),
            _reset_tooltip(1, ["검색어: saved"]),
        )
        self.assertEqual(trace, [])

        bar.flush_pending()
        self.assertFalse(_search_timer(bar).isActive())
        _APP.processEvents()
        self.assertEqual(trace, [])


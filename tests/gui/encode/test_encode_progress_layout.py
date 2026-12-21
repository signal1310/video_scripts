"""인코딩 진행 창 위젯 배치 검증: 머리글 버튼과 종료 배너의 동작 연결, 상단 접기, 진행과 결과 탭 전환, 빈 상태 안내 문구"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QWidget

from src.gui.encode.encode_progress_card import JobCard
from src.gui.encode.encode_progress_layout import (
    COLLAPSE_ICON_COLLAPSED,
    COLLAPSE_ICON_EXPANDED,
    COLLAPSE_NAME,
    EXPAND_NAME,
    HEADER_FINISHED_TIP,
    HEADER_RUNNING_TIP,
    HEADER_WAITING_TIP,
    IDLE_TEXT,
    PRIMARY_BUTTON_WIDTH_PX,
    REMAINING_TIP,
    START_NAME,
    START_TIP,
    SUMMARY_TAB_INDEX,
    ProgressActions,
    build_progress_widgets,
    build_progress_window_qss,
    set_collapse_look,
    set_top_area_collapsed,
)
from src.gui.encode.encode_summary_cards import CARD_RADIUS_PX
from src.gui.styles.palettes import LIGHT_PALETTE
from tests._gui_helpers import wait_until

_APP = QApplication.instance() or QApplication([])
_WIDTH_PX: int = 600
_TALL_HEIGHT_PX: int = 700
_TALLER_HEIGHT_PX: int = 1100


def _shortcuts() -> dict[str, str]:
    """전후 비교 전환 기본 단축키만 담은 설정"""
    return {"classify.compare_selected": "Ctrl+B"}


class _FakeMedia:
    """요약 탭 영상 행이 쓰는 동작을 받기만 하는 대역"""

    def open_file(self, path: str) -> None:
        """영상 열기"""

    def preview_file(self, path: str) -> None:
        """영상 미리 보기"""

    def compare_files(self, source: str) -> None:
        """전후 비교"""


class ProgressLayoutTests(unittest.TestCase):
    """배치 위젯이 받은 동작을 버튼과 배너에 연결하고, 탭 이름과 쪽 전환을 기본값으로 만드는지 검증"""

    def setUp(self) -> None:
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.toggle = mock.Mock()
        self.stop_after = mock.Mock()
        self.stop_all = mock.Mock()
        self.cancel_close = mock.Mock()
        self.toggle_collapsed = mock.Mock()
        self.show_in_table = mock.Mock()
        self.actions = ProgressActions(
            toggle_start=self.toggle,
            request_stop_after=self.stop_after,
            stop_all=self.stop_all,
            cancel_close=self.cancel_close,
            show_in_table=self.show_in_table,
        )
        self.widgets = build_progress_widgets(
            self.parent, self.actions, _FakeMedia(), self.toggle_collapsed, _shortcuts
        )

    def test_header_buttons_call_their_actions(self) -> None:
        """시작/일시중지, 현재 영상 후 중지, 전체 중지 버튼이 각 동작을 한 번씩 호출함"""
        self.assertEqual(self.widgets.after_btn.accessibleName(), "현재 영상 후 중지")
        self.assertEqual(self.widgets.after_btn.toolTip(), "현재 영상 후 중지")
        self.widgets.start_btn.click()
        self.widgets.after_btn.setEnabled(True)
        self.widgets.stop_all_btn.setEnabled(True)
        self.widgets.after_btn.click()
        self.widgets.stop_all_btn.click()
        self.toggle.assert_called_once()
        self.stop_after.assert_called_once()
        self.stop_all.assert_called_once()

    def test_show_in_table_button_is_disabled_until_a_batch_runs(self) -> None:
        """메인 표에서 보기 버튼은 배치 전에는 비활성이고, 활성화하면 받은 동작을 한 번 호출함"""
        self.assertFalse(self.widgets.show_table_btn.isEnabled())
        self.widgets.show_table_btn.setEnabled(True)
        self.widgets.show_table_btn.click()
        self.show_in_table.assert_called_once()

    def test_collapse_button_has_its_own_callback_and_accessible_name(self) -> None:
        """상단 접기 버튼은 따로 받은 동작을 부르고 접힘 전에는 접기 이름과 닫기 아이콘을 씀"""
        self.assertEqual(self.widgets.collapse_btn.accessibleName(), COLLAPSE_NAME)
        self.widgets.collapse_btn.click()
        # - clicked 시그널은 눌림 상태를 함께 넘기므로 인자 수신 여부 대신 호출 횟수만 확인
        self.assertEqual(self.toggle_collapsed.call_count, 1)
        self.toggle.assert_not_called()

    def test_collapse_look_switches_icon_and_tooltip(self) -> None:
        """접힘 상태에 따라 접기 버튼의 접근성 이름과 툴팁이 같은 명사구로 바뀌고 되돌아옴"""
        button = self.widgets.collapse_btn
        set_collapse_look(button, collapsed=True)
        self.assertEqual(button.accessibleName(), EXPAND_NAME)
        self.assertEqual(button.toolTip(), EXPAND_NAME)
        self.assertEqual(button.toolTip(), "상단 영역 펼치기")
        set_collapse_look(button, collapsed=False)
        self.assertEqual(button.accessibleName(), COLLAPSE_NAME)
        self.assertEqual(button.toolTip(), COLLAPSE_NAME)
        self.assertEqual(button.toolTip(), "상단 영역 접기")
        self.assertNotEqual(COLLAPSE_ICON_EXPANDED, COLLAPSE_ICON_COLLAPSED)

    def test_set_top_area_collapsed_keeps_only_the_percent_in_the_slim_bar(self) -> None:
        """펼친 상태는 시간 줄과 전체 막대를, 접힌 상태는 진행률만 보이고 배치 전에는 모두 숨김"""
        set_top_area_collapsed(self.widgets, visible=True, collapsed=False)
        self.assertFalse(self.widgets.elapsed.isHidden())
        self.assertFalse(self.widgets.remaining.isHidden())
        self.assertFalse(self.widgets.overall_bar.isHidden())
        self.assertTrue(self.widgets.percent.isHidden())
        set_top_area_collapsed(self.widgets, visible=True, collapsed=True)
        self.assertTrue(self.widgets.elapsed.isHidden())
        self.assertTrue(self.widgets.remaining.isHidden())
        self.assertTrue(self.widgets.overall_bar.isHidden())
        self.assertFalse(self.widgets.percent.isHidden())
        set_top_area_collapsed(self.widgets, visible=False, collapsed=False)
        self.assertTrue(self.widgets.elapsed.isHidden())
        self.assertTrue(self.widgets.overall_bar.isHidden())
        self.assertTrue(self.widgets.percent.isHidden())

    def test_totals_panel_sits_inside_the_progress_page(self) -> None:
        """합계 칸은 진행 탭 안쪽에 있어 창 바깥 여백이 늘지 않음"""
        progress_page = self.widgets.pages.widget(1)
        self.assertIsNotNone(progress_page)
        assert progress_page is not None
        self.assertIn(self.widgets.totals, progress_page.findChildren(type(self.widgets.totals)))

    def test_totals_and_idle_notice_keep_their_height_and_align_to_the_top(self) -> None:
        """창 높이가 달라져도 합계 칸과 안내 문구는 내용 높이를 지키고 진행 탭 위쪽에 붙음

        - 남는 높이는 진행 탭 아래 빈 자리로 두어 두 칸이 창 높이에 끌려 늘어나지 않음
        """
        progress_page = self.widgets.pages.widget(1)
        assert progress_page is not None
        self.widgets.totals.set_values("평균 8.28배", "실제 3.2 GB, 예상 2.6 GB")
        self.widgets.pages.setCurrentIndex(1)
        self.parent.resize(_WIDTH_PX, _TALL_HEIGHT_PX)
        self.parent.show()
        self.addCleanup(self.parent.hide)
        self.assertTrue(wait_until(lambda: self.widgets.totals.height() > 0))
        totals_top = self.widgets.totals.geometry().top()
        short = (self.widgets.totals.height(), self.widgets.idle.height(), self.widgets.idle.geometry().top())
        self.parent.resize(_WIDTH_PX, _TALLER_HEIGHT_PX)
        self.assertTrue(wait_until(lambda: progress_page.height() > short[2] + short[1]))
        tall = (self.widgets.totals.height(), self.widgets.idle.height(), self.widgets.idle.geometry().top())
        self.assertEqual(short, tall)
        self.assertEqual(self.widgets.totals.geometry().top(), totals_top)
        self.assertLessEqual(self.widgets.totals.height(), self.widgets.totals.sizeHint().height())
        self.assertLessEqual(self.widgets.idle.height(), self.widgets.idle.sizeHint().height())
        self.assertLess(self.widgets.totals.geometry().top(), self.widgets.idle.geometry().top())
        # - 남는 높이는 안내 문구 아래 빈 자리로 남음
        self.assertLess(
            self.widgets.idle.geometry().bottom(), progress_page.height()
        )

    def test_start_button_is_the_emphasized_primary_button(self) -> None:
        """첫 버튼은 강조 상태이고 폭이 좁은 대신, 두 번째와 세 번째 버튼은 진행 전에 비활성인지 검증"""
        self.assertEqual(self.widgets.start_btn.property("primary"), "true")
        self.assertEqual(self.widgets.start_btn.minimumWidth(), PRIMARY_BUTTON_WIDTH_PX)
        self.assertLessEqual(self.widgets.start_btn.minimumWidth(), self.widgets.start_btn.maximumWidth())
        self.assertEqual(self.widgets.start_btn.accessibleName(), START_NAME)
        self.assertEqual(self.widgets.start_btn.toolTip(), START_TIP)
        self.assertEqual(START_TIP, "인코딩 시작")
        self.assertFalse(self.widgets.after_btn.isEnabled())
        self.assertFalse(self.widgets.stop_all_btn.isEnabled())

    def test_brief_tile_rule_draws_each_tile_as_a_bordered_card(self) -> None:
        """브리핑 2x2 타일은 창 QSS에서 올린 바탕과 테두리, 카드 모서리 반경으로 칠함"""
        sheet = build_progress_window_qss(LIGHT_PALETTE)
        self.assertIn("QFrame#EncodeBriefTile {", sheet)
        self.assertIn(f"background-color: {LIGHT_PALETTE.bg_elevated};", sheet)
        self.assertIn(f"border: 1px solid {LIGHT_PALETTE.border_subtle};", sheet)
        self.assertIn(f"border-radius: {CARD_RADIUS_PX}px;", sheet)

    def test_close_banner_buttons_reach_their_actions(self) -> None:
        """종료 배너의 전체 중지와 종료 예약 취소 신호가 동작에 연결됨"""
        self.widgets.banner.stop_now_requested.emit()
        self.widgets.banner.cancel_requested.emit()
        self.stop_all.assert_called_once_with()
        self.cancel_close.assert_called_once_with()

    def test_view_switch_starts_on_summary_and_changes_the_page(self) -> None:
        """요약 탭이 처음 선택되고, 진행과 결과 탭으로 바꾸면 해당 쪽이 보임. 결과 탭 이름은 개수를 붙임"""
        self.assertEqual(self.widgets.view_switch.tabText(SUMMARY_TAB_INDEX), "요약")
        self.assertEqual(self.widgets.view_switch.tabText(1), "진행")
        self.assertEqual(self.widgets.view_switch.tabText(2), "결과 0")
        self.assertEqual(self.widgets.view_switch.toolTip(), "")
        self.assertEqual(self.widgets.pages.currentIndex(), 0)
        self.widgets.view_switch.setCurrentIndex(1)
        self.assertEqual(self.widgets.pages.currentIndex(), 1)
        self.widgets.view_switch.setCurrentIndex(2)
        self.assertEqual(self.widgets.pages.currentIndex(), 2)

    def test_idle_notice_text_is_the_approved_sentence(self) -> None:
        """진행 중인 영상이 없을 때의 안내 문구는 승인된 문장을 그대로 씀"""
        self.assertEqual(self.widgets.idle.text(), IDLE_TEXT)

    def test_header_and_remaining_labels_carry_approved_tooltips(self) -> None:
        """머리글과 남은 시간 라벨은 승인된 툴팁을 씀"""
        self.assertEqual(self.widgets.header.toolTip(), HEADER_WAITING_TIP)
        self.assertEqual(self.widgets.remaining.toolTip(), REMAINING_TIP)
        self.assertEqual(REMAINING_TIP, "남은 영상을 모두 처리하는 데 걸릴 예상 시간입니다.")
        self.assertEqual(HEADER_WAITING_TIP, "이번에 인코딩할 영상 수입니다.")
        self.assertEqual(HEADER_RUNNING_TIP, "처리가 끝난 영상 수이며, 성공 여부와 관계없이 집계합니다.")
        self.assertEqual(HEADER_FINISHED_TIP, "영상별 결과는 결과 탭에서 확인할 수 있습니다.")

    def test_card_height_stays_the_same_when_the_window_grows(self) -> None:
        """카드가 있을 때도 창 높이를 늘려도 카드 높이는 내용 높이 그대로임

        - 카드가 창 높이를 따라 늘어나면 수치 사이가 벌어지므로, 남는 높이는 아래 빈 자리로 둠
        """
        self.widgets.pages.setCurrentIndex(1)
        card = JobCard("a.mp4", self.widgets.tabs)
        self.addCleanup(card.deleteLater)
        self.widgets.tabs.add_card(card, 1, "a.mp4")
        self.parent.resize(_WIDTH_PX, _TALL_HEIGHT_PX)
        self.parent.show()
        self.addCleanup(self.parent.hide)
        self.assertTrue(wait_until(lambda: card.height() > 0))
        short_height = card.height()
        short_pages_height = self.widgets.pages.height()
        self.parent.resize(_WIDTH_PX, _TALLER_HEIGHT_PX)
        # - 창 높이 변경이 레이아웃에 반영돼 진행 쪽이 자란 뒤에 카드 높이를 비교
        self.assertTrue(wait_until(lambda: self.widgets.pages.height() > short_pages_height))
        self.assertEqual(card.height(), short_height)
        self.assertLessEqual(card.height(), self.widgets.tabs.sizeHint().height())


if __name__ == "__main__":
    unittest.main()

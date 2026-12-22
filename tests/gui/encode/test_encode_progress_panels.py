"""인코딩 진행 창 하단 패널 검증: 전체 속도 칸, 결과 목록의 행 내용과 필터, 바뀐 행만 갈기, 폭에 따른 행 높이, 조작 버튼과 신호

- 화면은 띄우지 않고 목록 위젯의 항목과 위젯 속성으로 확인. 폭 변화는 목록 크기를 바꾸고 이벤트를 보내 확인
"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from src.core.encode.encode_discard_detail import discard_detail
from src.core.encode.encode_progress_values import TONE_GREW, TONE_SAVED, DiscardRow, ResultLine
from src.gui.encode.encode_discard_panel import DiscardDetailPanel
from src.gui.encode.encode_progress_panels import (
    COLLAPSE_ACCESSIBLE_NAME,
    COLLAPSE_TIP,
    COMPARE_DISABLED_TIP,
    COMPARE_TIP,
    DECODE_RETRY_BADGE,
    DECODE_RETRY_TIP,
    DISCARD_TIP,
    EXPAND_ACCESSIBLE_NAME,
    EXPAND_TIP,
    FORFEIT_TIP,
    REPLACE_TIP,
    RETRY_TIP,
    TOTALS_TIPS,
    TRASH_TIP,
    ResultList,
    TotalsPanel,
    finished_speed_text,
)
from src.gui.styles.palettes import LIGHT_PALETTE

_APP = QApplication.instance() or QApplication([])
MB_BYTES: int = 1024 * 1024


def _shortcuts() -> dict[str, str]:
    """전후 비교 전환 기본 단축키만 담은 설정"""
    return {"classify.compare_selected": "Ctrl+B"}


def _done(name: str = "a.mp4") -> ResultLine:
    return ResultLine(
        name,
        "결과: _인코딩결과/" + name,
        "완료",
        "100.0 MB → 40.0 MB",
        "",
        source_path=f"root/{name}",
        delta="-60.0 MB (-60%)",
        tone=TONE_SAVED,
    )


def _at(name: str, status: str = "완료") -> ResultLine:
    """원본 경로가 이름과 같은 줄. 같은 자리 비교와 선택 유지는 원본 경로로 맞춤"""
    return ResultLine(name, "", status, "", "", source_path=f"root/{name}", replace_pending=status == "교체 대기")


class TotalsPanelTests(unittest.TestCase):
    """전체 속도와 완료분 절약 칸이 받은 문구를 그대로 보여 주고, 이름과 값 색을 팔레트 토큰으로 칠함"""

    def test_values_are_shown_as_given(self) -> None:
        panel = TotalsPanel()
        panel.set_values("현재 1.00배, 평균 0.50배", "실제 1.0 GB, 예상 1.2 GB")
        self.assertEqual(panel.speed_text(), "현재 1.00배, 평균 0.50배")
        self.assertEqual(panel.saving_text(), "실제 1.0 GB, 예상 1.2 GB")
        self.assertEqual(
            TOTALS_TIPS[0],
            "영상 길이 대비 인코딩 속도입니다. 현재는 진행 중인 영상, 평균은 배치 시작 후 전체의 값입니다.",
        )
        self.assertEqual(panel._captions[0].toolTip(), TOTALS_TIPS[0])
        self.assertEqual(panel._speed.toolTip(), TOTALS_TIPS[0])

    def test_two_cells_sit_side_by_side_and_clear_the_empty_initial_text(self) -> None:
        """두 지표는 가로 2열 카드로 나란히 놓이고, 처음에는 빈 문구로 시작해 더미 문구가 없음"""
        panel = TotalsPanel()
        self.assertEqual((panel.speed_text(), panel.saving_text()), ("", ""))
        cells = panel.findChildren(QFrame, "EncodeTotalsCell")
        self.assertEqual(len(cells), 2)
        layout = panel.layout()
        assert layout is not None
        self.assertIsInstance(layout, QHBoxLayout)
        self.assertEqual(layout.indexOf(cells[0]) >= 0, True)
        self.assertEqual(layout.indexOf(cells[1]) >= 0, True)
        self.assertNotIn("현재 정보 없음", panel.speed_text())

    def test_finished_speed_text_uses_only_the_average(self) -> None:
        """배치가 끝난 뒤 전체 속도 문구는 현재 속도를 빼고 평균만 씀"""
        panel = TotalsPanel()
        panel.set_values(finished_speed_text(1.25), "실제 60.0 MB, 예상 50.0 MB")
        self.assertEqual(panel.speed_text(), "평균 1.25배")
        self.assertNotIn("현재", panel.speed_text())
        self.assertNotIn("정보 없음", panel.speed_text())
        self.assertEqual(finished_speed_text(None), "평균 정보 없음")

    def test_palette_colors_captions_muted_and_values_primary(self) -> None:
        panel = TotalsPanel()
        panel.apply_palette(LIGHT_PALETTE)
        self.assertIn(f"color: {LIGHT_PALETTE.text_muted}", panel._captions[0].styleSheet())
        self.assertIn(f"color: {LIGHT_PALETTE.text_primary}", panel._saving.styleSheet())
        self.assertIn(f"background: {LIGHT_PALETTE.bg_card}", panel.styleSheet())

    def test_wrapped_values_raise_the_minimum_height(self) -> None:
        """값이 두 줄로 접히면 그 높이가 최소 높이에 들어가 카드 영역을 빼앗지 않음"""
        panel = TotalsPanel()
        panel.set_values("현재 정보 없음, 평균 정보 없음", "실제 정보 없음, 예상 정보 없음")
        self.assertTrue(panel.hasHeightForWidth())
        single_line = panel.minimumSizeHint().height()
        panel.resize(200, single_line)
        self.assertGreaterEqual(panel.minimumSizeHint().height(), panel.heightForWidth(200))
        self.assertGreater(panel.heightForWidth(200), panel.heightForWidth(2000))


class ResultListTests(unittest.TestCase):
    """결과 목록의 행 내용: 이름, 상태 배지 글자, 크기 줄(변화 부분 강조), 사유 줄, 결과 경로 툴팁"""

    def setUp(self) -> None:
        self.results = ResultList(_shortcuts)
        self.addCleanup(self.results.deleteLater)

    def test_rows_show_name_status_size_and_reason_and_keep_the_result_path_in_the_tooltip(self) -> None:
        self.results.set_lines(
            [
                _done(),
                ResultLine("b.mp4", "", "실패", "", "인코딩 실패(종료 코드 1)"),
            ]
        )
        self.assertEqual(self.results.row_count(), 2)
        self.assertEqual(self.results.name_text(0), "a.mp4")
        self.assertEqual(self.results.status_text(0), "완료")
        self.assertEqual(self.results.size_text(0), "100.0 MB → 40.0 MB -60.0 MB (-60%)")
        self.assertEqual(self.results.reason_text(0), "")
        self.assertEqual(self.results.name_text(1), "b.mp4")
        self.assertEqual(self.results.size_text(1), "")
        self.assertEqual(self.results.reason_text(1), "인코딩 실패(종료 코드 1)")
        item = self.results._list.item(0)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        self.assertEqual(widget.toolTip(), "결과: _인코딩결과/a.mp4")
        self.results.set_lines([])
        self.assertEqual(self.results.row_count(), 0)
        self.assertEqual(self.results.name_text(0), "")

    def test_size_line_marks_the_change_with_the_tone_color_on_the_palette(self) -> None:
        """절약은 절약 색, 증가는 증가 색으로 변화 부분만 칠함"""
        self.results.apply_palette(LIGHT_PALETTE)
        self.results.set_lines(
            [
                _done(),
                ResultLine("c.mp4", "", "결과 폐기", "판정 예상 22.2 MB, 결과 81.3 MB", "", delta="(원본보다 6.3 MB 큼)", tone=TONE_GREW),
            ]
        )
        self.assertIn(f'color: {LIGHT_PALETTE.fg_saved_pos}', self._size_label(0).text())
        self.assertIn(f'color: {LIGHT_PALETTE.fg_saved_neg}', self._size_label(1).text())

    def test_reason_line_is_hidden_when_empty_and_shown_when_present(self) -> None:
        self.results.set_lines([_done(), ResultLine("b.mp4", "", "건너뜀", "", "같은 이름의 파일이 있음")])
        self.assertTrue(self._reason_label(0).isHidden())
        self.assertFalse(self._reason_label(1).isHidden())

    def _size_label(self, row: int) -> QLabel:
        return self._row_labels(row)[2]

    def _reason_label(self, row: int) -> QLabel:
        return self._row_labels(row)[3]

    def _row_labels(self, row: int) -> list[QLabel]:
        """행 위젯의 글자 칸: 배지, 이름, 크기 줄, 사유 줄 순서"""
        item = self.results._list.item(row)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        return widget.findChildren(QLabel)


class ResultRefreshTests(unittest.TestCase):
    """갱신 때 바뀐 행만 다시 만들어 선택과 스크롤을 지키고, 폭이 바뀌면 행 높이를 다시 잼"""

    def setUp(self) -> None:
        self.results = ResultList(_shortcuts)
        self.addCleanup(self.results.deleteLater)
        self.lines = [_done("a.mp4"), _done("b.mp4"), _done("c.mp4")]
        self.results.set_lines(self.lines)

    def _widget(self, row: int) -> QWidget | None:
        item = self.results._list.item(row)
        assert item is not None
        return self.results._list.itemWidget(item)

    def test_unchanged_rows_keep_their_widgets_and_the_selection(self) -> None:
        """같은 자리의 같은 줄은 위젯을 바꾸지 않고, 선택한 행도 그대로 남음"""
        self.results._list.setCurrentRow(1)
        before = self._widget(0)
        changed = [self.lines[0], ResultLine("b.mp4", "", "실패", "", "사유", source_path="root/b.mp4"), self.lines[2]]
        self.results.set_lines(changed)
        self.assertIs(self._widget(0), before)
        self.assertEqual(self.results._list.currentRow(), 1)
        self.assertEqual(self.results.status_text(1), "실패")

    def test_adding_and_removing_rows_at_the_end_keeps_the_leading_rows(self) -> None:
        first = self._widget(0)
        self.results.set_lines(self.lines[:1])
        self.assertEqual(self.results.row_count(), 1)
        self.assertIs(self._widget(0), first)
        self.results.set_lines([*self.lines, _done("d.mp4")])
        self.assertEqual(self.results.row_count(), 4)
        self.assertEqual(self.results.name_text(3), "d.mp4")

    def test_selected_source_stays_selected_when_a_row_is_inserted_before_it(self) -> None:
        """둘째 행을 고른 상태에서 그 앞에 새 행이 끼어들어도 같은 영상이 계속 선택됨"""
        self.results.set_lines([_at("a.mp4"), _at("b.mp4"), _at("c.mp4")])
        self.results._list.setCurrentRow(1)
        self.results.set_lines([_at("a.mp4"), _at("a0.mp4"), _at("b.mp4"), _at("c.mp4")])
        self.assertEqual(self.results._list.currentRow(), 2)
        self.assertEqual(self.results.name_text(self.results._list.currentRow()), "b.mp4")

    def test_narrow_width_gives_wrapped_rows_a_taller_height(self) -> None:
        """창 폭이 줄면 줄바꿈된 사유가 더 많은 높이를 차지하도록 행 높이를 다시 잼"""
        long_reason = "인코딩 실패(종료 코드 1), " * 12
        self.results.set_lines([ResultLine("long.mp4", "", "실패", "", long_reason)])
        self.results.resize(640, 400)
        self.results.show()
        self.results._refit_rows()
        wide = self._row_height(0)
        self.results.resize(220, 400)
        QApplication.processEvents()
        self.results._refit_rows()
        narrow = self._row_height(0)
        self.assertGreater(narrow, wide)

    def test_row_height_covers_the_wrapped_reason_at_the_laid_out_width(self) -> None:
        """행 위젯이 목록보다 좁게 배치되어도 줄바꿈된 사유가 잘리지 않음"""
        reason = "교체 대기: 다른 프로세스가 파일을 사용 중이라 옮기지 못했습니다 clip_name.mp4 " * 2
        self.results.set_lines([ResultLine("long.mp4", "", "실패", "", reason)])
        # - 실제 Windows 스타일은 항목 좌우에 여백을 두므로 같은 조건을 스타일로 만듦
        self.results._list.setStyleSheet("QListWidget::item { padding: 0px 8px; }")
        self.results.show()
        for width in range(300, 520, 3):
            self.results.resize(width, 400)
            QApplication.processEvents()
            item = self.results._list.item(0)
            assert item is not None
            widget = self.results._list.itemWidget(item)
            assert widget is not None
            with self.subTest(width=width):
                self.assertGreaterEqual(widget.height(), widget.heightForWidth(widget.width()))

    def _row_height(self, row: int) -> int:
        item = self.results._list.item(row)
        assert item is not None
        return item.sizeHint().height()


class ResultFilterTests(unittest.TestCase):
    """상태 칩은 전체와 상태별 개수를 보여 주고, 고른 상태의 행만 보이게 함. 없는 상태를 고르면 전체"""

    def setUp(self) -> None:
        self.results = ResultList(_shortcuts)
        self.addCleanup(self.results.deleteLater)
        self.results.set_lines(
            [
                _done("a.mp4"),
                ResultLine("b.mp4", "", "실패", "", "사유", source_path="root/b.mp4"),
                _done("c.mp4"),
            ]
        )

    def test_chips_show_all_then_each_status_with_its_count(self) -> None:
        self.assertEqual(self.results.filter_chip_texts(), ["전체 3", "실패 1", "완료 2"])

    def test_choosing_a_status_hides_the_other_rows_and_all_shows_everything_again(self) -> None:
        self.results.set_filter("완료")
        self.assertEqual(self.results.visible_rows(), [0, 2])
        self.results.set_filter("")
        self.assertEqual(self.results.visible_rows(), [0, 1, 2])

    def test_unknown_status_falls_back_to_all(self) -> None:
        self.results.set_filter("교체 대기")
        self.assertEqual(self.results.visible_rows(), [0, 1, 2])

    def test_filter_falls_back_to_all_when_its_status_disappears(self) -> None:
        """교체 대기 필터를 고른 채 그 행이 완료로 바뀌면 전체 필터로 돌아가고 모든 행이 보임"""
        self.results.set_lines([_at("a.mp4"), _at("b.mp4", "교체 대기"), _at("c.mp4")])
        self.results.set_filter("교체 대기")
        self.assertEqual(self.results.visible_rows(), [1])
        self.results.set_lines([_at("a.mp4"), _at("b.mp4"), _at("c.mp4")])
        self.assertEqual(self.results.visible_rows(), [0, 1, 2])
        self.assertTrue(self.results._all_chip.isChecked())

    def test_status_chips_follow_the_fixed_order_not_the_first_appearance(self) -> None:
        """상태 칩은 교체 대기, 실패, 결과 폐기, 완료, 건너뜀 순서로 고정됨"""
        self.results.set_lines(
            [_at("a.mp4", "건너뜀"), _at("b.mp4", "완료"), _at("c.mp4", "실패"), _at("d.mp4", "결과 폐기"), _at("e.mp4", "교체 대기")]
        )
        self.assertEqual(
            self.results.filter_chip_texts(),
            ["전체 5", "교체 대기 1", "실패 1", "결과 폐기 1", "완료 1", "건너뜀 1"],
        )

    def test_status_chip_appearing_later_takes_its_fixed_place(self) -> None:
        """나중에 나타난 상태 칩도 고정 순서의 자리에 들어감"""
        self.results.set_lines([_at("a.mp4", "완료")])
        self.results.set_lines([_at("a.mp4", "완료"), _at("b.mp4", "교체 대기")])
        self.assertEqual(self.results.filter_chip_texts(), ["전체 2", "교체 대기 1", "완료 1"])

    def test_chip_click_applies_the_filter(self) -> None:
        self.results._chips["실패"].click()
        self.assertEqual(self.results.visible_rows(), [1])

    def test_result_filter_chips_have_no_tooltips(self) -> None:
        """결과 상태 필터 칩에는 툴팁을 두지 않음"""
        self.results.set_lines([_at("a.mp4", "완료"), _at("b.mp4", "실패")])
        self.assertTrue(self.results._chip_order())
        for chip in self.results._chip_order():
            self.assertEqual(chip.toolTip(), "")


class ResultDiscardDetailTests(unittest.TestCase):
    """결과 폐기 행의 펼침: 자세히 버튼, 펼침/접힘 높이 변화, 갱신 뒤 유지, 다른 상태에는 버튼 없음"""

    def setUp(self) -> None:
        self.results = ResultList(_shortcuts)
        self.addCleanup(self.results.deleteLater)
        self.source = "root/discard.mp4"
        self.detail = discard_detail(
            DiscardRow(self.source, 100 * MB_BYTES, 60 * MB_BYTES, 130 * MB_BYTES, estimated=True), ""
        )

    def _discard_line(self) -> ResultLine:
        return ResultLine(
            "discard.mp4",
            "",
            "결과 폐기",
            "판정 예상 60.0 MB, 추정 130.0 MB",
            "진행 중 중단(예상 크기 초과)",
            source_path=self.source,
            delta="원본보다 30.0 MB 큼",
            tone=TONE_GREW,
            discard_detail=self.detail,
        )

    def _row_height(self, row: int) -> int:
        item = self.results._list.item(row)
        assert item is not None
        return item.sizeHint().height()

    def _panel(self) -> DiscardDetailPanel | None:
        item = self.results._list.item(0)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        return widget.findChild(DiscardDetailPanel)

    def test_discard_row_has_the_expand_button_with_accessible_name_and_tip(self) -> None:
        """폐기 행 머리에 아이콘만 있는 펼침 버튼이 상태별 접근성 이름과 툴팁을 가지고 붙음"""
        self.results.set_lines([self._discard_line()])
        buttons = [b for b in self.results.action_buttons(0) if b.accessibleName() == EXPAND_ACCESSIBLE_NAME]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].accessibleName(), "결과 폐기 상세 펼치기")
        self.assertEqual(buttons[0].text(), "")
        self.assertEqual(buttons[0].toolTip(), EXPAND_TIP)
        self.assertEqual(buttons[0].toolTip(), "결과 폐기 상세 펼치기")
        self.results.toggle_discard(self.source)
        self.assertEqual(buttons[0].accessibleName(), COLLAPSE_ACCESSIBLE_NAME)
        self.assertEqual(buttons[0].accessibleName(), "결과 폐기 상세 접기")
        self.assertEqual(buttons[0].toolTip(), COLLAPSE_TIP)
        self.assertEqual(buttons[0].toolTip(), "결과 폐기 상세 접기")
        self.results.toggle_discard(self.source)
        self.assertEqual(buttons[0].accessibleName(), EXPAND_ACCESSIBLE_NAME)
        self.assertEqual(buttons[0].toolTip(), EXPAND_TIP)

    def test_non_discard_rows_have_no_expand_button_and_no_panel(self) -> None:
        """완료, 실패 행에는 자세히 버튼도 상세 패널도 없음"""
        self.results.set_lines(
            [
                _done(),
                ResultLine("b.mp4", "", "실패", "", "인코딩 실패", source_path="root/b.mp4"),
            ]
        )
        self.assertEqual(self.results.action_buttons(0), [])
        self.assertEqual(self.results.action_buttons(1), [])
        item = self.results._list.item(0)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        self.assertIsNone(widget.findChild(DiscardDetailPanel))

    def test_expanding_and_collapsing_changes_the_row_height(self) -> None:
        """펼치면 행 높이가 커지고 다시 접으면 줄어듦"""
        self.results.set_lines([self._discard_line()])
        self.results.resize(480, 400)
        self.results.show()
        self.results._refit_rows()
        collapsed = self._row_height(0)
        self.results.toggle_discard(self.source)
        QApplication.processEvents()
        expanded = self._row_height(0)
        self.assertGreater(expanded, collapsed)
        self.results.toggle_discard(self.source)
        QApplication.processEvents()
        self.assertEqual(self._row_height(0), collapsed)

    def test_expansion_state_survives_a_refresh_of_the_same_source(self) -> None:
        """같은 원본 경로로 다시 갱신해도 펼침이 유지되고 다른 영상이 들어오면 접힌 채로 시작"""
        self.results.set_lines([self._discard_line()])
        self.results.toggle_discard(self.source)
        self.assertTrue(self.results.is_expanded(self.source))
        self.results.set_lines([self._discard_line()])
        self.assertTrue(self.results.is_expanded(self.source))
        panel = self._panel()
        assert panel is not None
        self.assertFalse(panel.isHidden())

    def test_row_tooltip_carries_the_same_detail_text(self) -> None:
        """펼치지 않아도 행 툴팁에 단계와 격자 문구가 들어감"""
        self.results.set_lines([self._discard_line()])
        item = self.results._list.item(0)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        tip = widget.toolTip()
        self.assertIn("진행 중 판정", tip)
        self.assertIn("해볼 수 있는 것", tip)

    def test_clicking_the_row_toggles_the_panel(self) -> None:
        """줄 왼쪽 버튼을 떼면 펼침이 바뀌고, 상세가 없는 줄을 눌러도 아무 일도 없음"""
        self.results.set_lines([_done("b.mp4"), self._discard_line()])
        item = self.results._list.item(1)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        QApplication.sendEvent(widget, self._release_event())
        self.assertTrue(self.results.is_expanded(self.source))
        QApplication.sendEvent(widget, self._release_event())
        self.assertFalse(self.results.is_expanded(self.source))
        done_item = self.results._list.item(0)
        assert done_item is not None
        done_widget = self.results._list.itemWidget(done_item)
        assert done_widget is not None
        QApplication.sendEvent(done_widget, self._release_event())
        self.assertEqual(self.results.row_count(), 2)

    def test_expand_button_click_flips_the_state_once(self) -> None:
        """펼침 버튼을 눌러도 펼침이 한 번만 바뀌고 접근성 이름과 툴팁이 상태를 따름"""
        self.results.set_lines([self._discard_line()])
        self.results.resize(480, 400)
        self.results.show()
        QApplication.processEvents()
        buttons = [b for b in self.results.action_buttons(0) if b.accessibleName() == EXPAND_ACCESSIBLE_NAME]
        buttons[0].click()
        self.assertTrue(self.results.is_expanded(self.source))
        self.assertEqual(buttons[0].accessibleName(), COLLAPSE_ACCESSIBLE_NAME)
        self.assertEqual(buttons[0].toolTip(), COLLAPSE_TIP)
        buttons[0].click()
        self.assertFalse(self.results.is_expanded(self.source))
        self.assertEqual(buttons[0].accessibleName(), EXPAND_ACCESSIBLE_NAME)
        self.assertEqual(buttons[0].toolTip(), EXPAND_TIP)

    def _release_event(self) -> QMouseEvent:
        return QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(5.0, 5.0),
            QPointF(5.0, 5.0),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )


class ResultActionTests(unittest.TestCase):
    """교체 대기 행의 재시도와 교체 포기 버튼, 행 더블클릭과 스페이스바의 원본 경로 전달"""

    def setUp(self) -> None:
        self.results = ResultList(_shortcuts)
        self.addCleanup(self.results.deleteLater)
        self.pending = os.path.join("work", "a.mp4")
        self.done = os.path.join("work", "b.mp4")
        self.results.set_lines(
            [
                ResultLine("a.mp4", "", "교체 대기", "", "교체 실패", source_path=self.pending, replace_pending=True),
                ResultLine("b.mp4", "", "완료", "", "", source_path=self.done),
            ]
        )

    def test_only_replace_pending_rows_have_retry_forfeit_and_discard_buttons(self) -> None:
        buttons = self.results.action_buttons(0)
        self.assertEqual([b.accessibleName() for b in buttons], ["재시도", "교체 포기", "결과 폐기"])
        self.assertEqual([b.toolTip() for b in buttons], [RETRY_TIP, FORFEIT_TIP, DISCARD_TIP])
        self.assertEqual(self.results.action_buttons(1), [])

    def test_surge_pending_row_adds_the_replace_designated_button_after_retry(self) -> None:
        """급증 상한을 넘어 보류한 교체 대기 행만 그대로 교체 버튼을 받고 원본 경로를 보냄(docs/terminology/encode.md 1절)"""
        self.results.set_lines(
            [
                ResultLine(
                    "a.mp4",
                    "",
                    "교체 대기",
                    "",
                    "원본 대비 +42% 급증",
                    source_path=self.pending,
                    replace_pending=True,
                    surge_pending=True,
                )
            ]
        )
        buttons = self.results.action_buttons(0)
        self.assertEqual(
            [b.accessibleName() for b in buttons],
            ["재시도", "그대로 교체", "교체 포기", "결과 폐기"],
        )
        self.assertEqual(
            [b.toolTip() for b in buttons],
            [RETRY_TIP, REPLACE_TIP, FORFEIT_TIP, DISCARD_TIP],
        )
        replaced: list[str] = []
        self.results.replace_requested.connect(replaced.append)
        self.results.action_buttons(0)[1].click()
        self.assertEqual(replaced, [self.pending])

    def test_buttons_emit_the_source_path_of_their_row(self) -> None:
        retried: list[str] = []
        forfeited: list[str] = []
        discarded: list[str] = []
        self.results.retry_requested.connect(retried.append)
        self.results.forfeit_requested.connect(forfeited.append)
        self.results.discard_requested.connect(discarded.append)
        retry, forfeit, discard = self.results.action_buttons(0)
        retry.click()
        forfeit.click()
        discard.click()
        self.assertEqual((retried, forfeited, discarded), ([self.pending], [self.pending], [self.pending]))

    def test_surge_done_row_shows_the_caution_badge_text_and_pending_colors(self) -> None:
        """급증 상한을 넘은 완료 행은 주의 배지 글자를 쓰고 주의 배지 색으로 칠해지는지 검증"""
        self.results.set_lines([ResultLine("a.mp4", "", "완료", "", "원본 대비 +42% 급증", source_path=self.done, surge_done=True)])
        # - 상태 표기 자체는 완료로 두고, 행 배지 글자만 주의 배지로 바꿔 씀
        self.assertEqual(self.results._lines[0].status, "완료")
        from src.gui.styles.palettes import DARK_PALETTE

        self.results.apply_palette(DARK_PALETTE)
        item = self.results._list.item(0)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        badge = widget.findChildren(QLabel, "EncodeStatusBadge")[0]
        palette = DARK_PALETTE
        self.assertIn(palette.badge_pending[0], badge.styleSheet())
        self.assertIn(palette.badge_pending[1], badge.styleSheet())

    def test_decode_retry_row_shows_the_cpu_decode_retry_badge(self) -> None:
        """CPU 디코딩 재시도로 완료한 행은 배지와 안내 툴팁으로 그 사실을 보여 줌"""
        self.results.set_lines(
            [ResultLine("a.mp4", "", "완료", "", "", source_path=self.done, decode_retry=True)]
        )
        item = self.results._list.item(0)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        badges = widget.findChildren(QLabel, "EncodeDecodeRetryBadge")
        self.assertEqual(len(badges), 1)
        self.assertEqual(badges[0].text(), DECODE_RETRY_BADGE)
        self.assertEqual(badges[0].toolTip(), DECODE_RETRY_TIP)

    def test_decode_retry_badge_is_styled_as_a_pill_with_palette_tokens(self) -> None:
        """디코드 재시도 배지가 일반 글자가 아니라 팔레트 대기색 알약으로 칠해지는지 검증"""
        from src.gui.styles.palettes import DARK_PALETTE

        self.results.apply_palette(DARK_PALETTE)
        self.results.set_lines(
            [ResultLine("a.mp4", "", "완료", "", "", source_path=self.done, decode_retry=True)]
        )
        item = self.results._list.item(0)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        badge = widget.findChildren(QLabel, "EncodeDecodeRetryBadge")[0]
        sheet = badge.styleSheet()
        self.assertIn("QLabel#EncodeDecodeRetryBadge", sheet)
        self.assertIn(DARK_PALETTE.badge_pending[0], sheet)
        self.assertIn(DARK_PALETTE.badge_pending[1], sheet)
        self.assertIn("border-radius", sheet)

    def test_row_without_decode_retry_has_no_badge(self) -> None:
        """CPU 디코딩 재시도가 없는 행에는 배지를 두지 않음"""
        self.results.set_lines([ResultLine("a.mp4", "", "완료", "", "", source_path=self.done)])
        item = self.results._list.item(0)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        self.assertEqual(widget.findChildren(QLabel, "EncodeDecodeRetryBadge"), [])

    def test_refreshing_without_replace_pending_removes_the_buttons(self) -> None:
        self.results.set_lines([ResultLine("a.mp4", "", "실패", "", "", source_path=self.pending)])
        self.assertEqual(self.results.action_buttons(0), [])

    def test_double_click_and_space_hand_the_row_source_to_the_window(self) -> None:
        activated: list[str] = []
        previews: list[str] = []
        self.results.activated.connect(activated.append)
        self.results.preview_requested.connect(previews.append)
        listing = self.results._list
        listing.itemDoubleClicked.emit(listing.item(1))
        listing.setCurrentRow(1)
        QApplication.sendEvent(listing, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
        self.assertEqual((activated, previews), ([self.done], [self.done]))


class ResultLeftoverActionTests(unittest.TestCase):
    """임시 파일이 남은 행은 위치 열기, 같은 자리 임시 파일 실패 행은 휴지통 이동 버튼을 주고, 누르면 원본 경로를 보냄"""

    def setUp(self) -> None:
        self.list = ResultList(_shortcuts)
        self.addCleanup(self.list.deleteLater)
        self.reveal: list[str] = []
        self.trash: list[str] = []
        self.list.reveal_requested.connect(self.reveal.append)
        self.list.trash_requested.connect(self.trash.append)

    def _button(self, row: int, accessible_name: str) -> QPushButton:
        matches = [b for b in self.list.action_buttons(row) if b.accessibleName() == accessible_name]
        self.assertEqual(len(matches), 1)
        return matches[0]

    def test_part_left_row_offers_reveal_and_trash_and_sends_the_source(self) -> None:
        self.list.set_lines(
            [ResultLine("a.mp4", "", "실패", "", "임시 파일이 남아 있음", source_path="/r/a.mp4", leftover=True, part_left=True)]
        )
        self.assertEqual(len(self.list.action_buttons(0)), 2)
        trash = self._button(0, "휴지통으로 이동")
        self.assertEqual(trash.toolTip(), TRASH_TIP)
        trash.click()
        self._button(0, "위치 열기").click()
        self.assertEqual(self.trash, ["/r/a.mp4"])
        self.assertEqual(self.reveal, ["/r/a.mp4"])

    def test_replace_row_adds_reveal_after_retry_and_forfeit_and_plain_rows_have_none(self) -> None:
        self.list.set_lines(
            [
                ResultLine("b.mp4", "", "교체 대기", "", "사유", source_path="/r/b.mp4", replace_pending=True, leftover=True),
                ResultLine("c.mp4", "", "완료", "", "", source_path="/r/c.mp4"),
            ]
        )
        self.assertEqual([b.accessibleName() for b in self.list.action_buttons(0)], ["재시도", "교체 포기", "결과 폐기", "위치 열기"])
        self.assertEqual(self.list.action_buttons(1), [])


class ResultCompareTests(unittest.TestCase):
    """완료, 교체 대기 행의 전후 비교 버튼: 표시 조건, 순서, 활성과 비활성 사유, 원본 경로 신호"""

    def setUp(self) -> None:
        self.results = ResultList(_shortcuts)
        self.addCleanup(self.results.deleteLater)

    def _button(self, row: int) -> QPushButton:
        matches = [b for b in self.results.action_buttons(row) if b.accessibleName() == "전후 비교"]
        self.assertEqual(len(matches), 1)
        return matches[0]

    def test_done_and_pending_rows_show_compare_and_pending_keeps_its_order(self) -> None:
        self.results.set_lines(
            [
                ResultLine(
                    "a.mp4", "", "완료", "", "", source_path="/r/a.mp4", compare_target=True, compare_ready=True
                ),
                ResultLine(
                    "b.mp4",
                    "",
                    "교체 대기",
                    "",
                    "교체 실패",
                    source_path="/r/b.mp4",
                    replace_pending=True,
                    leftover=True,
                    compare_target=True,
                ),
            ]
        )
        self.assertEqual([b.accessibleName() for b in self.results.action_buttons(0)], ["전후 비교"])
        self.assertEqual(
            [b.accessibleName() for b in self.results.action_buttons(1)],
            ["전후 비교", "재시도", "교체 포기", "결과 폐기", "위치 열기"],
        )

    def test_compare_button_enabled_state_and_reason(self) -> None:
        self.results.set_lines(
            [
                ResultLine(
                    "a.mp4", "", "완료", "", "", source_path="/r/a.mp4", compare_target=True, compare_ready=True
                ),
                ResultLine(
                    "b.mp4", "", "완료", "", "", source_path="/r/b.mp4", compare_target=True, compare_ready=False
                ),
            ]
        )
        ready = self._button(0)
        self.assertTrue(ready.isEnabled())
        self.assertEqual(ready.toolTip(), COMPARE_TIP)
        self.assertEqual(COMPARE_TIP, "전후 비교")
        blocked = self._button(1)
        self.assertFalse(blocked.isEnabled())
        self.assertEqual(blocked.toolTip(), COMPARE_DISABLED_TIP)
        item = self.results._list.item(1)
        assert item is not None
        widget = self.results._list.itemWidget(item)
        assert widget is not None
        tips = [child.toolTip() for child in widget.findChildren(QWidget)]
        self.assertIn(COMPARE_DISABLED_TIP, tips)

    def test_compare_button_sends_the_row_source(self) -> None:
        requested: list[str] = []
        self.results.compare_requested.connect(requested.append)
        self.results.set_lines(
            [
                ResultLine(
                    "a.mp4", "", "완료", "", "", source_path="/r/a.mp4", compare_target=True, compare_ready=True
                )
            ]
        )
        self._button(0).click()
        self.assertEqual(requested, ["/r/a.mp4"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

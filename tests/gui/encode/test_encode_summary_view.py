"""인코딩 창 요약 탭(encode_summary_view)의 브리핑, 상태 칩, 성적, 설정 링크와 테마 검증"""

import dataclasses
import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication, QLabel, QScrollArea, QWidget

from src.core.config import CONTAINER_POLICY_KEEP, RESULT_POLICY_REPLACE, ClassifierConfig
from src.core.encode.encode_impact import summarize_encode_impact
from src.core.encode.encode_progress_values import DiscardRow, ResultRow
from src.core.encode.encode_state import EncodeState
from src.core.encode.encode_summary import BRIEF_NET_CAPTION, attention_box
from src.core.encode_tag import ENCODE_TAG_MODE_HIDDEN, ENCODE_TAG_MODE_OFF, ENCODE_TAG_MODE_VISIBLE
from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY
from src.gui.encode.encode_summary_brief import (
    BRIEF_ENCODER_TIP,
    BRIEF_NET_TIP,
    BRIEF_TARGET_TIP,
    BRIEF_TOGGLE_COLLAPSE_NAME,
    BRIEF_TOGGLE_COLLAPSE_TIP,
    BRIEF_TOGGLE_EXPAND_NAME,
    BRIEF_TOGGLE_EXPAND_TIP,
    SETTINGS_LINK_TEXT,
)
from src.gui.encode.encode_summary_cards import (
    FINAL_NET_SAVED_CAPTION,
    NET_VALUE_PX,
    RESULT_COMPARE_TIP,
    RESULT_NET_TIP,
)
from src.gui.encode.encode_summary_view import (
    TAG_GLOSSARY_LINE,
    TAG_NAME_LINE,
    TREE_MIN_HEIGHT_PX,
    EncodeStartPlan,
    EncodeSummaryView,
    result_policy_label,
)
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.theme import ThemeAwareMixin
from src.service.encode.encode_job import EncodeSettings
from tests._factories import make_eval, make_video
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


def _shortcuts() -> dict[str, str]:
    """전후 비교 전환 기본 단축키만 담은 설정"""
    return {"classify.compare_selected": "Ctrl+B"}
_LARGE_FONT_PT: float = 13.0
# - 바뀌기 전 2x2 카드의 기본 글꼴 높이와 13pt 최소 폭. 새 카드가 넘지 않아야 함
_OLD_CARD_HEIGHT_PX: int = 170
_OLD_VIEW_MIN_WIDTH_13PT_PX: int = 447
# - 12개 영상 계획(24.2GB -> 21.2GB)의 기대 문구
_EXPECTED_TARGET_LINE: str = "대상 12개, 24.2 GB -> 21.2 GB"
_EXPECTED_ENCODER_LINE: str = "HEVC (NVENC), 화질 기준값 28.0"
# - 세로 여유를 줬을 때 카드가 내용 높이를 지키고 트리가 늘어나는지 재는 창 크기
_VIEW_WIDTH_PX: int = 900
_SHORT_VIEW_HEIGHT_PX: int = 640
_TALL_VIEW_HEIGHT_PX: int = 1000
_CARD_HEIGHT_TOLERANCE_PX: int = 2
# - 완료 화면 검증: 사용자 화면과 같은 16개, 480x720 창, 평균 배속과 경과
_FINISHED_COUNT: int = 16
_NARROW_VIEW_WIDTH_PX: int = 480
_PAGE_HEIGHT_PX: int = 660
_OLD_TREE_HEIGHT_PX: int = 314
_AVERAGE_SPEED: float = 8.28
_ELAPSED_TEXT: str = "13:03"


class _FakeMedia:
    """요약 탭 트리의 비교 요청을 기록하는 대역"""

    def __init__(self) -> None:
        self.opened: list[str] = []
        self.previewed: list[str] = []
        self.compared: list[str] = []

    def open_file(self, path: str) -> None:
        self.opened.append(path)

    def preview_file(self, path: str) -> None:
        self.previewed.append(path)

    def compare_files(self, source: str) -> None:
        self.compared.append(source)


def _plan(
    path: str, *, result_policy: str = "archive_original", tag_mode: str = ENCODE_TAG_MODE_VISIBLE
) -> EncodeStartPlan:
    """시작 전 브리핑 테스트용 계획"""
    ev = make_eval(
        video=make_video(filename=os.path.basename(path), width=1920, height=1080),
        expected_after_mb=50.0,
        expected_delta_mb=50.0,
    )
    settings = dataclasses.replace(
        EncodeSettings.from_config(ClassifierConfig()), result_policy=result_policy, encode_tag_mode=tag_mode
    )
    summary = summarize_encode_impact([ev], CONTAINER_POLICY_KEEP, "h264")
    return EncodeStartPlan(
        evaluations=(ev,),
        paths=(path,),
        summary=summary,
        settings=settings,
        root_dir=os.path.dirname(path),
        target_codec_label="HEVC NVENC",
        baseline_quality=22.0,
    )


def _multi_plan(root: str, count: int) -> EncodeStartPlan:
    """여러 영상을 담은 계획. 대상 줄과 용량 변화 문구를 확인할 때 씀"""
    paths = [os.path.join(root, f"clip{index}.mp4") for index in range(count)]
    for path in paths:
        open(path, "wb").close()
    evaluations = [
        make_eval(
            video=make_video(filename=os.path.basename(path), vid_size_MB=2066.0),
            expected_after_mb=1808.0,
            expected_delta_mb=258.0,
        )
        for path in paths
    ]
    summary = summarize_encode_impact(evaluations, CONTAINER_POLICY_KEEP, "h264")
    return EncodeStartPlan(
        evaluations=tuple(evaluations),
        paths=tuple(paths),
        summary=summary,
        settings=EncodeSettings.from_config(ClassifierConfig()),
        root_dir=root,
        target_codec_label="HEVC (NVENC)",
        baseline_quality=28.0,
    )


class EncodeSummaryViewTests(unittest.TestCase):
    """요약 탭이 시작 전, 진행 중, 완료 후 상태를 올바른 문구와 표시로 바꾸는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.path = os.path.join(self.root, "clip.mp4")
        open(self.path, "wb").close()
        self.media = _FakeMedia()
        self.view = EncodeSummaryView(self.media, get_shortcuts=_shortcuts)
        self.addCleanup(self.view.deleteLater)

    def test_set_plan_fills_brief_tag_tree_and_settings_link(self) -> None:
        """시작 전 계획이 브리핑 타일, 보조 두 줄, 태그 안내, 영상 변환 트리, 설정 링크를 채움"""
        plan = _plan(self.path)
        self.view.set_plan(plan)
        self.assertFalse(self.view.brief.isHidden())
        self.assertEqual(self.view.brief.net_caption.text(), BRIEF_NET_CAPTION)
        self.assertIn("절약", self.view.brief.net_value.text())
        self.assertEqual(self.view.brief.target_line.text(), "대상 1개, 100.0 MB -> 50.0 MB")
        self.assertEqual(self.view.brief.encoder_line.text(), "HEVC NVENC, 화질 기준값 22.0")
        self.assertIn("인코딩 태그를 기록합니다", self.view.tag_label.text())
        self.assertIn(TAG_GLOSSARY_LINE, self.view.tag_label.toolTip())
        self.assertIn(TAG_NAME_LINE.format(tag_name=plan.settings.encode_tag_name), self.view.tag_label.toolTip())
        self.assertFalse(self.view.tree.isHidden())
        self.assertFalse(self.view.tree_head.isHidden())
        self.assertEqual(self.view.brief.btn_settings.text(), SETTINGS_LINK_TEXT)
        self.assertIn("화질 기준값 22.0", self.view.brief.btn_settings.toolTip())
        self.assertIn("HEVC NVENC", self.view.brief.btn_settings.toolTip())
        self.assertTrue(self.view.status_host.isHidden())
        self.assertTrue(self.view.attention.isHidden())
        self.assertTrue(self.view.badge.isHidden())

    def test_brief_card_has_one_highlighted_tile_and_two_secondary_lines(self) -> None:
        """배치 요약 카드는 예상 순 절약 타일 하나와 대상, 인코더 보조 두 줄만 둠"""
        self.view.set_plan(_multi_plan(self.root, 12))
        self.assertEqual(self.view.brief.net_caption.text(), BRIEF_NET_CAPTION)
        self.assertEqual(self.view.brief.net_value.text(), "3.0 GB 절약")
        self.assertEqual(self.view.brief.target_line.text(), _EXPECTED_TARGET_LINE)
        self.assertEqual(self.view.brief.encoder_line.text(), _EXPECTED_ENCODER_LINE)
        # - 결과 파일 처리와 옛 2x2 타일 값은 더 이상 카드에 없음
        self.assertFalse(hasattr(self.view, "brief_values"))
        self.assertFalse(hasattr(self.view, "_brief_captions"))

    def test_two_video_plan_shows_the_full_tile_and_line_texts(self) -> None:
        """영상 두 개 계획에서 타일 이름과 값, 보조 두 줄이 승인된 문장 그대로 나옴"""
        plan = _multi_plan(self.root, 2)
        self.view.set_plan(plan)
        self.assertEqual(self.view.brief.net_caption.text(), "예상 순 절약")
        self.assertEqual(self.view.brief.net_value.text(), "516.0 MB 절약")
        self.assertEqual(self.view.brief.target_line.text(), "대상 2개, 4.0 GB -> 3.5 GB")
        self.assertEqual(self.view.brief.encoder_line.text(), "HEVC (NVENC), 화질 기준값 28.0")

    def test_designation_chips_split_targets_and_hide_when_empty(self) -> None:
        """변환 우선이 있으면 두 목적 칩을, 표식이 섞였으면 주의 줄을 보이고 없으면 칩 줄을 숨김"""
        from src.core.smart_action import SmartAction

        plain = make_eval(
            video=make_video(filename="plain.mp4", width=1920, height=1080),
            expected_after_mb=50.0,
            expected_delta_mb=50.0,
        )
        manual = make_eval(
            video=make_video(filename="manual.mp4", width=1920, height=1080, has_encode_tag=True),
            smart_action=SmartAction.ENCODE_MANUAL,
            manual_target=ENCODE_DESIGNATION_KEY,
            encoded_evidence=True,
        )
        settings = EncodeSettings.from_config(ClassifierConfig())
        summary = summarize_encode_impact([plain, manual], CONTAINER_POLICY_KEEP, "h264")
        plan = EncodeStartPlan(
            evaluations=(plain, manual),
            paths=(os.path.join(self.root, "plain.mp4"), os.path.join(self.root, "manual.mp4")),
            summary=summary,
            settings=settings,
            root_dir=self.root,
            target_codec_label="HEVC NVENC",
            baseline_quality=22.0,
        )
        self.view.set_plan(plan)
        self.assertFalse(self.view.brief.chips.isHidden())
        saving_chip = self.view.brief.chips.saving_chip
        transform_chip = self.view.brief.chips.transform_chip
        self.assertEqual(saving_chip.full_text(), "용량 절약 1개")
        self.assertEqual(transform_chip.full_text(), "변환 우선 1개 최대 +30%")
        self.assertTrue(transform_chip.warn_label.isVisibleTo(transform_chip))
        self.assertEqual(
            saving_chip.toolTip(),
            "용량 절약이 목적인 대상 1개입니다. 결과가 원본보다 작을 때만 배치하고, 크면 원본을 그대로 둡니다.",
        )
        self.assertEqual(
            transform_chip.toolTip(),
            "변환 우선 1개 내역 (목적 기준)\n인코딩 지정 1개\n\n"
            "용량이 늘 수 있습니다. 결과가 원본보다 최대 30%까지 커도 배치합니다.",
        )
        self.assertEqual(
            self.view.brief.designation_caution.text(),
            "⚠ 이미 인코딩한 영상 1개 포함 (직접 지정으로 대상에 들어감)",
        )
        self.assertFalse(self.view.brief.designation_caution.isHidden())
        # - 팔레트 토큰으로 주의색을 칠함
        self.view.apply_theme(DARK_PALETTE)
        self.assertIn(DARK_PALETTE.fg_maxrate_warn, self.view.brief.designation_caution.styleSheet())
        self.assertIn(DARK_PALETTE.fg_maxrate_warn, self.view.styleSheet())
        self.view.set_plan(_plan(self.path))
        self.assertTrue(self.view.brief.chips.isHidden())
        self.assertTrue(self.view.brief.designation_caution.isHidden())

    def test_chip_row_keeps_both_chips_when_only_transform_targets_exist(self) -> None:
        """변환 우선만 있으면 용량 절약 칩도 0개로 함께 보임"""
        from src.core.smart_action import SmartAction

        manual = make_eval(
            video=make_video(filename="manual.mp4", width=1920, height=1080),
            smart_action=SmartAction.ENCODE_MANUAL,
            manual_target=ENCODE_DESIGNATION_KEY,
            expected_after_mb=50.0,
            expected_delta_mb=50.0,
        )
        summary = summarize_encode_impact([manual], CONTAINER_POLICY_KEEP, "h264")
        self.view.set_plan(
            EncodeStartPlan(
                evaluations=(manual,),
                paths=(self.path,),
                summary=summary,
                settings=EncodeSettings.from_config(ClassifierConfig()),
                root_dir=self.root,
                target_codec_label="HEVC NVENC",
                baseline_quality=22.0,
            )
        )
        self.assertFalse(self.view.brief.chips.isHidden())
        self.assertEqual(self.view.brief.chips.saving_chip.full_text(), "용량 절약 0개")
        self.assertEqual(self.view.brief.chips.transform_chip.full_text(), "변환 우선 1개 최대 +30%")

    def test_chip_row_wraps_instead_of_clipping_on_a_narrow_card(self) -> None:
        """좁은 폭에서는 두 칩이 다음 줄로 넘어가고, 넓은 폭에서는 한 줄에 놓임"""
        self.view.set_plan(_multi_plan(self.root, 12))
        row = self.view.brief.chips
        row.saving_chip.set_content("용량 절약 10개")
        row.transform_chip.set_content("변환 우선 6개", warn_text="최대 +30%")
        row.setVisible(True)
        wide = row.saving_chip.sizeHint().width() + row.transform_chip.sizeHint().width() + 60
        self.assertTrue(row.hasHeightForWidth())
        self.assertEqual(row.sizeHint().height(), row.saving_chip.sizeHint().height())
        self.assertEqual(row.heightForWidth(wide), row.saving_chip.sizeHint().height())
        self.assertEqual(row.flow.heightForWidth(wide), row.saving_chip.sizeHint().height())
        narrow = row.saving_chip.sizeHint().width() + 8
        self.assertGreater(row.flow.heightForWidth(narrow), row.saving_chip.sizeHint().height())

    def test_old_designation_line_labels_are_gone(self) -> None:
        """옛 두 줄 라벨과 그 속성은 카드에서 사라지고 보조 줄은 대상, 인코더 두 개만 남음"""
        self.assertFalse(hasattr(self.view, "designation_saving_line"))
        self.assertFalse(hasattr(self.view, "designation_transform_line"))
        lines = [
            label
            for label in self.view.brief.findChildren(QLabel)
            if label.objectName() == "EncodeBriefLine"
        ]
        self.assertEqual([label.text() for label in lines], ["", ""])

    def test_card_height_growth_stays_within_two_lines(self) -> None:
        """두 줄을 더해도 카드 높이가 두 줄 분량을 넘지 않는지 검증(글자 줄 높이 두 배 이내)"""
        from src.core.smart_action import SmartAction

        self.view.set_plan(_plan(self.path))
        base = self.view.brief.sizeHint().height()
        line_height = self.view.brief.target_line.sizeHint().height()
        manual = make_eval(
            video=make_video(filename="manual.mp4", width=1920, height=1080),
            smart_action=SmartAction.ENCODE_MANUAL,
            expected_after_mb=50.0,
            expected_delta_mb=50.0,
        )
        plain = make_eval(
            video=make_video(filename="plain.mp4", width=1920, height=1080),
            expected_after_mb=50.0,
            expected_delta_mb=50.0,
        )
        settings = EncodeSettings.from_config(ClassifierConfig())
        summary = summarize_encode_impact([plain, manual], CONTAINER_POLICY_KEEP, "h264")
        self.view.set_plan(
            EncodeStartPlan(
                evaluations=(plain, manual),
                paths=(self.path, self.path),
                summary=summary,
                settings=settings,
                root_dir=self.root,
                target_codec_label="HEVC NVENC",
                baseline_quality=22.0,
            )
        )
        self.assertLessEqual(self.view.brief.sizeHint().height() - base, 2 * line_height)

    def test_brief_net_value_font_uses_the_approved_pixel_size(self) -> None:
        """큰 순 절약 값 글꼴은 승인된 20px 크기를 씀"""
        self.assertEqual(NET_VALUE_PX, 20)
        font = self.view.brief.net_value.font()
        self.assertEqual(font.pixelSize(), NET_VALUE_PX)
        self.assertTrue(font.bold())

    def test_brief_widgets_carry_the_exact_tooltips(self) -> None:
        """큰 타일과 보조 두 줄의 툴팁이 승인된 문장과 같음"""
        self.view.set_plan(_plan(self.path))
        self.assertEqual(
            self.view.brief.tile.toolTip(),
            "이번 인코딩으로 줄어들 것으로 예상하는 용량입니다. 음수는 오히려 늘어남을 뜻합니다.",
        )
        self.assertEqual(self.view.brief.net_caption.toolTip(), BRIEF_NET_TIP)
        self.assertEqual(self.view.brief.net_value.toolTip(), BRIEF_NET_TIP)
        self.assertEqual(
            self.view.brief.target_line.toolTip(),
            "이번 인코딩 대상 영상 수와, 대상 영상의 현재 용량 합계 및 판정 단계의 예상 용량입니다.\n"
            "전체 인코딩 대상: 1개 (용량 절약 1개, 변환 우선 0개)",
        )
        self.assertEqual(
            self.view.brief.encoder_line.toolTip(),
            "이번 배치에 적용할 인코딩 설정입니다.",
        )
        self.assertEqual(self.view.brief.target_line.toolTip(), BRIEF_TARGET_TIP + "\n전체 인코딩 대상: 1개 (용량 절약 1개, 변환 우선 0개)")
        self.assertEqual(self.view.brief.encoder_line.toolTip(), BRIEF_ENCODER_TIP)

    def test_new_card_is_shorter_and_not_wider_than_the_old_grid(self) -> None:
        """새 카드는 기본 글꼴에서 옛 2x2 카드보다 낮고, 13pt 최소 폭이 옛 값보다 넓지 않음"""
        self.view.set_plan(_multi_plan(self.root, 12))
        self.assertLess(self.view.brief.sizeHint().height(), 110)
        self.assertLess(self.view.brief.sizeHint().height(), _OLD_CARD_HEIGHT_PX)
        # - 옛 최소 폭을 잰 조건과 같이 테마를 먼저 적용하고 13pt 글꼴로 다시 잼
        self.view.apply_theme(DARK_PALETTE)
        font = QFont(self.view.font())
        font.setPointSizeF(_LARGE_FONT_PT)
        self.view.setFont(font)
        self.view.set_plan(_multi_plan(self.root, 12))
        _APP.processEvents()
        self.assertLessEqual(self.view.minimumSizeHint().width(), _OLD_VIEW_MIN_WIDTH_13PT_PX)
        # - 13pt에서도 보조 줄은 줄바꿈으로 좁은 폭을 견딤
        self.assertTrue(self.view.brief.target_line.wordWrap())
        self.assertTrue(self.view.brief.encoder_line.wordWrap())

    def test_live_running_state_shows_chips_savings_speed_attention_and_badge(self) -> None:
        """진행 중에는 상태 칩, 완료분 절약 대조, 현재 속도, 주의 안내, 진행 배지를 보여 줌"""
        self.view.set_plan(_plan(self.path))
        rows = {
            self.path: ResultRow(
                source_path=self.path,
                output_path=os.path.join(self.root, "out.mp4"),
                source_bytes=100 * 1024 * 1024,
                output_bytes=40 * 1024 * 1024,
                expected_delta_mb=50.0,
            )
        }
        items = [
            (self.path, EncodeState.DONE, ""),
            ("b.mp4", EncodeState.FAILED, "오류"),
            ("c.mp4", EncodeState.PENDING, ""),
        ]
        self.view.set_live(items, rows, "현재 1.25배, 평균 0.50배", 0.5, "00:30", finished=False)
        self.assertFalse(self.view.status_host.isHidden())
        self.assertEqual(list(self.view._status_chips), ["완료", "대기", "실패"])
        self.assertEqual(self.view._status_chips["완료"].text(), "완료 1")
        self.assertIn("완료분 절약: 실제", self.view.live_saving.text())
        self.assertEqual(self.view.live_speed.text(), "현재 1.25배, 평균 0.50배")
        self.assertFalse(self.view.attention.isHidden())
        self.assertEqual(self.view.lbl_attention.text(), "주의가 필요한 영상 1개: 실패 1")
        self.assertEqual(self.view.badge.text(), "1/3개 완료")
        self.assertFalse(self.view.badge.isHidden())

    def test_finished_state_shows_the_final_scorecard_and_drops_zero_chips(self) -> None:
        """완료 후에는 최종 성적과 총 소요를 쓰고, 0개가 된 상태 칩을 지움"""
        self.view.set_plan(_plan(self.path))
        self.view.set_live(
            [(self.path, EncodeState.DONE, ""), ("b.mp4", EncodeState.FAILED, "오류")],
            {},
            "현재 정보 없음, 평균 2.00배",
            2.0,
            "02:30",
            finished=False,
        )
        self.assertEqual(list(self.view._status_chips), ["완료", "실패"])
        self.view.set_live(
            [(self.path, EncodeState.DONE, "")],
            {
                self.path: ResultRow(
                    source_path=self.path,
                    output_path=os.path.join(self.root, "out.mp4"),
                    source_bytes=100 * 1024 * 1024,
                    output_bytes=40 * 1024 * 1024,
                    expected_delta_mb=None,
                )
            },
            "현재 정보 없음, 평균 2.00배",
            2.0,
            "02:30",
            finished=True,
        )
        self.assertEqual(list(self.view._status_chips), ["완료"])
        self.assertEqual(self.view.result.net_caption.text(), FINAL_NET_SAVED_CAPTION)
        self.assertEqual(self.view.result.net_value.text(), "60.0 MB 절약")
        self.assertEqual(self.view.result.size_line.text(), "100.0 MB -> 40.0 MB")
        self.assertIn("실제 60.0 MB, 예상 정보 없음", self.view.result.size_line.toolTip())
        self.assertEqual(self.view.live_speed.text(), "총 소요 02:30, 평균 2.00배")
        self.assertTrue(self.view.attention.isHidden())

    def test_chips_and_banner_emit_their_requests(self) -> None:
        """상태 칩, 설정 링크, 주의 안내 버튼이 각각 이동과 설정 열기 요청을 보냄"""
        received: list[tuple[str, str]] = []
        self.view.status_requested.connect(lambda status: received.append(("status", status)))
        self.view.settings_requested.connect(lambda: received.append(("settings", "")))
        self.view.results_requested.connect(lambda: received.append(("results", "")))
        self.view.set_plan(_plan(self.path))
        self.view.brief.btn_settings.click()
        self.view.set_live([(self.path, EncodeState.FAILED, "오류")], {}, "", None, "00:10", finished=False)
        self.view._status_chips["실패"].click()
        self.view.btn_attention.click()
        self.assertEqual(
            received,
            [("settings", ""), ("status", "실패"), ("results", "")],
        )
        self.assertEqual(self.view.brief.btn_settings.accessibleName(), SETTINGS_LINK_TEXT)

    def test_excluded_count_and_resumed_view(self) -> None:
        """제외한 영상 수를 대상 수에 반영하고, 이어서 시작한 배치는 브리핑과 설정 링크를 숨김"""
        self.view.set_plan(_plan(self.path))
        self.view.set_excluded_count(0, 1)
        self.assertEqual(self.view.target_text, "0/1개")
        self.assertEqual(self.view.brief.target_line.text(), "대상 0/1개, 100.0 MB -> 50.0 MB")
        self.assertIn("전체 인코딩 대상: 1개", self.view.brief.target_line.toolTip())
        self.view.set_excluded_count(1, 2)
        self.assertEqual(self.view.brief.target_line.text(), "대상 1/2개, 100.0 MB -> 50.0 MB")
        self.assertIn("전체 인코딩 대상: 1개", self.view.brief.target_line.toolTip())
        self.view.set_resumed()
        self.assertTrue(self.view.brief.isHidden())
        self.assertTrue(self.view.tree.isHidden())
        self.assertTrue(self.view.tree_head.isHidden())
        self.view.set_live([(self.path, EncodeState.RUNNING, "")], {}, "", None, "00:01", finished=False)
        self.assertTrue(self.view.badge.isHidden())

    def test_compare_current_uses_the_tree_row(self) -> None:
        """현재 트리 영상의 전후 비교가 미디어 대역으로 넘어감"""
        self.view.set_plan(_plan(self.path))
        group = self.view.tree.tree.topLevelItem(0)
        assert group is not None
        child = group.child(0)
        assert child is not None
        self.view.tree.tree.setCurrentItem(child)
        self.view.compare_current()
        self.assertEqual(self.media.compared, [self.path])

    def test_theme_applies_palette_tokens_and_icons(self) -> None:
        """다크와 라이트 팔레트 모두에서 카드와 칩 스타일, 순 절약 초록, 경고 아이콘이 팔레트 토큰을 씀"""
        self.view.set_plan(_plan(self.path, result_policy=RESULT_POLICY_REPLACE))
        self.view.set_live([(self.path, EncodeState.FAILED, "오류")], {}, "", None, "00:01", finished=False)
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(palette=palette.name):
                self.view.apply_theme(palette)
                self.assertIn(palette.bg_card, self.view.styleSheet())
                self.assertIn(palette.fg_maxrate_warn, self.view.styleSheet())
                self.assertFalse(self.view.lbl_warning_icon.pixmap().isNull())
                self.assertFalse(self.view.lbl_attention_icon.pixmap().isNull())
                self.assertIn(palette.accent_blue, self.view.brief.btn_settings.styleSheet())
                self.assertIn(palette.bg_card, self.view._status_chips["실패"].styleSheet())
                self.assertEqual(
                    self.view.brief.net_value.styleSheet(),
                    f"color: {palette.fg_saved_pos};",
                )

    def test_net_saved_tile_turns_green_and_uses_the_final_value_after_finish(self) -> None:
        """예상 순 절약 타일은 절약이면 초록, 완료 뒤에는 이름과 값을 최종 순 절약으로 바꿈"""
        self.view.apply_theme(DARK_PALETTE)
        self.view.set_plan(_plan(self.path))
        self.assertEqual(
            self.view.brief.net_value.styleSheet(),
            f"color: {DARK_PALETTE.fg_saved_pos};",
        )
        self.view.set_live(
            [(self.path, EncodeState.DONE, "")],
            {
                self.path: ResultRow(
                    source_path=self.path,
                    output_path=os.path.join(self.root, "out.mp4"),
                    source_bytes=100 * 1024 * 1024,
                    output_bytes=40 * 1024 * 1024,
                    expected_delta_mb=50.0,
                )
            },
            "",
            None,
            "01:00",
            finished=True,
        )
        self.assertEqual(self.view.brief.net_caption.text(), FINAL_NET_SAVED_CAPTION)
        self.assertEqual(self.view.brief.net_value.text(), "60.0 MB 절약")
        self.assertEqual(
            self.view.brief.net_value.styleSheet(),
            f"color: {DARK_PALETTE.fg_saved_pos};",
        )

    def test_grown_final_net_saved_uses_the_warning_color_and_restart_restores_estimate(self) -> None:
        """완료 결과가 늘어났으면 순 절약 타일을 주의색으로 칠하고, 새 계획은 예상 이름과 초록으로 되돌림"""
        self.view.apply_theme(LIGHT_PALETTE)
        self.view.set_plan(_plan(self.path))
        self.view.set_live(
            [(self.path, EncodeState.DONE, "")],
            {
                self.path: ResultRow(
                    source_path=self.path,
                    output_path=os.path.join(self.root, "out.mp4"),
                    source_bytes=40 * 1024 * 1024,
                    output_bytes=100 * 1024 * 1024,
                    expected_delta_mb=None,
                )
            },
            "",
            None,
            "01:00",
            finished=True,
        )
        self.assertEqual(self.view.brief.net_value.text(), "60.0 MB 증가")
        self.assertEqual(
            self.view.brief.net_value.styleSheet(),
            f"color: {LIGHT_PALETTE.fg_maxrate_warn};",
        )
        self.view.set_plan(_plan(self.path))
        self.assertEqual(self.view.brief.net_caption.text(), BRIEF_NET_CAPTION)
        self.assertEqual(
            self.view.brief.net_value.styleSheet(),
            f"color: {LIGHT_PALETTE.fg_saved_pos};",
        )

    def test_estimated_growth_paints_the_caution_color_before_any_result(self) -> None:
        """시작 전 예상이 늘어남이면 타일 값을 주의색으로 칠함"""
        self.view.apply_theme(DARK_PALETTE)
        plan = dataclasses.replace(
            _plan(self.path),
            evaluations=(make_eval(video=make_video(filename="clip.mp4", vid_size_MB=100.0), expected_after_mb=150.0, expected_delta_mb=-50.0),),
        )
        self.view.set_plan(plan)
        self.assertEqual(self.view.brief.net_value.text(), "50.0 MB 증가")
        self.assertEqual(
            self.view.brief.net_value.styleSheet(),
            f"color: {DARK_PALETTE.fg_maxrate_warn};",
        )

    def test_replace_plan_shows_the_warning_and_hidden_tag_uses_its_notice(self) -> None:
        """원본 교체 계획만 경고를 보이고, 숨은 기록 방식은 그에 맞는 태그 안내를 씀"""
        self.view.set_plan(_plan(self.path, result_policy=RESULT_POLICY_REPLACE, tag_mode=ENCODE_TAG_MODE_HIDDEN))
        self.assertFalse(self.view.warning_box.isHidden())
        self.assertEqual(
            self.view.lbl_warning.text(),
            "원본 1개가 결과 파일로 바뀝니다. 원본은 보관되지 않아 되돌릴 수 없습니다.",
        )
        self.assertIn("숨은 기록만", self.view.tag_label.text())
        self.assertIn("이 방식에서는 숨은 기록과 인코딩 이력이 남습니다.", self.view.tag_label.toolTip())
        self.assertIn(TAG_GLOSSARY_LINE, self.view.tag_label.toolTip())
        self.assertNotIn("탐색기 태그 이름은", self.view.tag_label.toolTip())

    def test_tag_tooltip_shows_the_tag_name_only_for_the_visible_tag_mode(self) -> None:
        """태그 안내 툴팁은 용어 사전 안내를 쓰고, 태그 이름 줄은 태그와 숨은 기록 방식에만 둠"""
        for mode, has_name in (
            (ENCODE_TAG_MODE_VISIBLE, True),
            (ENCODE_TAG_MODE_HIDDEN, False),
            (ENCODE_TAG_MODE_OFF, False),
        ):
            with self.subTest(mode=mode):
                plan = _plan(self.path, tag_mode=mode)
                self.view.set_plan(plan)
                tip = self.view.tag_label.toolTip()
                self.assertIn("이 방식에서는", tip)
                self.assertIn(TAG_GLOSSARY_LINE, tip)
                self.assertEqual(TAG_GLOSSARY_LINE, "각 기록의 뜻은 사용 가이드의 용어 사전에서 확인할 수 있습니다.")
                name_line = TAG_NAME_LINE.format(tag_name=plan.settings.encode_tag_name)
                if has_name:
                    self.assertIn(name_line, tip)
                else:
                    self.assertNotIn("탐색기 태그 이름은", tip)

    def test_archive_plan_hides_the_warning(self) -> None:
        """원본 보관 계획은 경고 상자를 숨김"""
        self.view.set_plan(_plan(self.path))
        self.assertTrue(self.view.warning_box.isHidden())

    def test_settings_link_tooltip_follows_the_record_mode(self) -> None:
        """설정 링크 툴팁의 인코딩 태그 문구가 기록 방식마다 다름"""
        plan = _plan(self.path, tag_mode=ENCODE_TAG_MODE_VISIBLE)
        self.view.set_plan(plan)
        self.assertIn(f"인코딩 태그 {plan.settings.encode_tag_name}", self.view.brief.btn_settings.toolTip())
        self.view.set_plan(_plan(self.path, tag_mode=ENCODE_TAG_MODE_HIDDEN))
        self.assertIn("인코딩 태그 숨은 기록만", self.view.brief.btn_settings.toolTip())
        self.view.set_plan(_plan(self.path, tag_mode=ENCODE_TAG_MODE_OFF))
        self.assertIn("인코딩 태그 기록 안 함", self.view.brief.btn_settings.toolTip())
        self.assertTrue(self.view.brief.btn_settings.toolTip().startswith("환경 설정의 인코딩 탭을 엽니다."))

    def test_finished_hides_the_warning_and_shows_the_final_size_change(self) -> None:
        """완료 후에는 원본 교체 경고를 숨기고 최종 성적에 원본 총합과 결과 총합을 함께 씀"""
        self.view.set_plan(_plan(self.path, result_policy=RESULT_POLICY_REPLACE))
        self.assertFalse(self.view.warning_box.isHidden())
        self.view.set_live(
            [(self.path, EncodeState.DONE, "")],
            {
                self.path: ResultRow(
                    source_path=self.path,
                    output_path=os.path.join(self.root, "out.mp4"),
                    source_bytes=100 * 1024 * 1024,
                    output_bytes=40 * 1024 * 1024,
                    expected_delta_mb=50.0,
                )
            },
            "현재 정보 없음, 평균 정보 없음",
            None,
            "01:00",
            finished=True,
        )
        self.assertTrue(self.view.warning_box.isHidden())
        self.assertEqual(self.view.result.net_caption.text(), FINAL_NET_SAVED_CAPTION)
        self.assertEqual(self.view.result.net_value.text(), "60.0 MB 절약")
        self.assertEqual(self.view.result.size_line.text(), "100.0 MB -> 40.0 MB")
        self.assertIn("실제 60.0 MB, 예상 50.0 MB", self.view.result.size_line.toolTip())
        self.assertEqual(self.view.live_speed.text(), "총 소요 01:00, 평균 정보 없음")

    def test_finished_speed_uses_the_given_average_instead_of_the_summary_text(self) -> None:
        """완료 후 평균 속도는 넘겨받은 값을 포맷하고 전체 속도 문구를 파싱하지 않음"""
        self.view.set_plan(_plan(self.path))
        self.view.set_live(
            [(self.path, EncodeState.DONE, "")], {}, "현재 정보 없음, 평균 9.99배", 1.5, "02:00", finished=True
        )
        self.assertEqual(self.view.live_speed.text(), "총 소요 02:00, 평균 1.50배")

    def test_widgets_have_parents_and_the_view_has_no_theme_listener(self) -> None:
        """요약 탭 위젯은 모두 부모가 있고, 테마 반영은 진행 창 한 경로로 통일됨"""
        self.assertNotIsInstance(self.view, ThemeAwareMixin)
        for widget in self.view.findChildren(QWidget):
            self.assertIsNotNone(widget.parentWidget())


class _FinishedCase(GuiTestCase):
    """완료 뒤 화면 검증대: 계획과 항목, 폐기 값을 만드는 도우미

    - test_ 메서드는 아래 두 검증 클래스가 나누어 담음
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.view = EncodeSummaryView(_FakeMedia(), get_shortcuts=_shortcuts)
        self.addCleanup(self.view.deleteLater)
        self.plan = _multi_plan(self.root, _FINISHED_COUNT)
        self.view.set_plan(self.plan)

    def _finish(self, items: list[tuple[str, EncodeState, str]], discards: dict[str, DiscardRow] | None = None) -> None:
        """주어진 항목으로 완료 상태를 채움"""
        rows = {
            path: ResultRow(
                source_path=path,
                output_path=os.path.join(self.root, f"out{index}.mp4"),
                source_bytes=300 * 1024 * 1024,
                output_bytes=100 * 1024 * 1024,
                expected_delta_mb=200.0,
            )
            for index, (path, state, _reason) in enumerate(items)
            if state is EncodeState.DONE
        }
        self.view.set_live(
            items,
            rows,
            "",
            _AVERAGE_SPEED,
            _ELAPSED_TEXT,
            finished=True,
            attention=attention_box(items, discards or {}),
        )
        _APP.processEvents()

    def _items(self, *, discarded: int = 1) -> list[tuple[str, EncodeState, str]]:
        """완료 개수에서 폐기 몇 개를 뺀 항목 목록"""
        paths = self.plan.paths
        done_count = _FINISHED_COUNT - discarded
        return [(path, EncodeState.DONE, "") for path in paths[:done_count]] + [
            (path, EncodeState.DISCARDED, "결과가 원본보다 큼") for path in paths[done_count:_FINISHED_COUNT]
        ]

    def _layout_widgets(self) -> list[QWidget]:
        """배치에 놓인 위젯을 순서대로 모음"""
        layout = self.view.layout()
        assert layout is not None
        widgets: list[QWidget] = []
        for index in range(layout.count()):
            item = layout.itemAt(index)
            assert item is not None
            widget = item.widget()
            assert widget is not None
            widgets.append(widget)
        return widgets

    def _discards(self, count: int) -> dict[str, DiscardRow]:
        """폐기 항목의 잰 크기 값 묶음"""
        return {
            path: DiscardRow(
                source_path=path,
                source_bytes=300 * 1024 * 1024,
                expected_bytes=100 * 1024 * 1024,
                measured_bytes=330 * 1024 * 1024,
                estimated=True,
            )
            for path in self.plan.paths[_FINISHED_COUNT - count : _FINISHED_COUNT]
        }


class EncodeSummaryFinishedResultTests(_FinishedCase):
    """완료 성적 카드와 주의 상자의 문구와 표시를 검증"""

    def test_finished_result_card_sits_first_and_has_no_parentheses(self) -> None:
        """완료 뒤에는 성적 카드가 맨 위에 서고, 타일과 두 줄에 괄호 설명이 없음"""
        self._finish(self._items())
        first = self._layout_widgets()[0]
        self.assertIs(first, self.view.result)
        self.assertFalse(self.view.result.isHidden())
        self.assertEqual(self.view.result.net_caption.text(), FINAL_NET_SAVED_CAPTION)
        self.assertTrue(self.view.result.net_value.text())
        for widget in (
            self.view.result.net_caption,
            self.view.result.net_value,
            self.view.result.size_line,
            self.view.result.speed_line,
            self.view.attention_box.title,
        ):
            with self.subTest(widget=widget.objectName()):
                self.assertNotIn("(", widget.text())
                self.assertNotIn(")", widget.text())
        self.assertIn(f"총 소요 {_ELAPSED_TEXT}", self.view.result.speed_line.text())
        self.assertIn("평균", self.view.result.speed_line.text())
        self.assertIn(RESULT_COMPARE_TIP, self.view.result.size_line.toolTip())
        self.assertIn("예상 절약은 판정 단계에서 계산한 값입니다.", self.view.result.size_line.toolTip())
        self.assertIn("실제", self.view.result.size_line.toolTip())
        self.assertIn("예상", self.view.result.size_line.toolTip())
        self.assertEqual(self.view.result.tile.toolTip(), RESULT_NET_TIP)

    def test_second_batch_without_results_resets_the_net_saved_tiles(self) -> None:
        """결과 줄이 없는 두 번째 배치를 마치면 지난 배치의 최종 순 절약을 남기지 않고 새 창과 같은 상태로 보여 줌"""
        self._finish(self._items())
        stale = self.view.result.net_value.text()
        self.assertTrue(stale)
        self.view.set_plan(self.plan)
        self._finish([(self.plan.paths[0], EncodeState.FAILED, "오류")])
        fresh = EncodeSummaryView(_FakeMedia(), get_shortcuts=_shortcuts)
        self.addCleanup(fresh.deleteLater)
        fresh.set_plan(self.plan)
        fresh.set_live(
            [(self.plan.paths[0], EncodeState.FAILED, "오류")],
            {},
            "",
            _AVERAGE_SPEED,
            _ELAPSED_TEXT,
            finished=True,
        )
        _APP.processEvents()
        self.assertNotEqual(self.view.result.net_value.text(), stale)
        self.assertEqual(self.view.result.net_value.text(), fresh.result.net_value.text())
        self.assertEqual(self.view.brief.net_value.text(), fresh.brief.net_value.text())

    def test_finished_hides_live_labels_tag_sentence_and_warning(self) -> None:
        """완료 뒤에는 진행 중 한 줄 값, 태그 문장, 원본 교체 경고를 화면에서 뺌"""
        self._finish(self._items())
        self.assertTrue(self.view.live_saving.isHidden())
        self.assertTrue(self.view.live_speed.isHidden())
        self.assertTrue(self.view.tag_label.isHidden())
        self.assertTrue(self.view.warning_box.isHidden())
        self.assertIn("인코딩 태그를 기록합니다", self.view.tree_head.toolTip())

    def test_attention_box_replaces_the_single_count_banner(self) -> None:
        """완료 뒤 주의 상자는 항목 줄을 보여 주고, 기존 개수 배너는 숨김"""
        self._finish(self._items(discarded=2), self._discards(2))
        self.assertTrue(self.view.attention.isHidden())
        self.assertFalse(self.view.attention_box.isHidden())
        self.assertEqual(self.view.attention_box.title.text(), "주의가 필요한 영상 2개")
        self.assertEqual(self.view.attention_box.item_count(), 2)

    def test_attention_row_button_reaches_the_status_signal(self) -> None:
        """주의 상자 줄 버튼이 보기 요청을 그 상태와 함께 넘김"""
        received: list[tuple[str, str]] = []
        self.view.status_requested.connect(lambda status: received.append(("status", status)))
        self._finish(self._items(discarded=3), self._discards(3))
        self.view.attention_box.rows[0].button.click()
        self.view.attention_box.rows[1].button.click()
        self.assertEqual(received, [("status", "결과 폐기"), ("status", "결과 폐기")])


class EncodeSummaryFinishedLayoutTests(_FinishedCase):
    """완료 뒤 배치: 시작 때 카드 접기와 트리가 남는 높이를 받는지 검증"""

    def test_brief_card_is_collapsed_and_shorter_after_finish(self) -> None:
        """시작 때 카드는 완료 뒤 한 줄로 접혀 내용만 있는 카드보다 낮고, 버튼으로 다시 펼 수 있음"""
        self.view.resize(_VIEW_WIDTH_PX, _TALL_VIEW_HEIGHT_PX)
        self.view.show()
        _APP.processEvents()
        expanded = self.view.brief.height()
        self.assertFalse(self.view.is_brief_collapsed())
        self.assertFalse(self.view.brief.body.isHidden())
        self._finish(self._items(discarded=3))
        collapsed = self.view.brief.height()
        self.assertTrue(self.view.is_brief_collapsed())
        self.assertTrue(self.view.brief.body.isHidden())
        self.assertFalse(self.view.brief.summary.isHidden())
        self.assertLess(collapsed, expanded)
        self.assertEqual(self.view.brief.btn_toggle.accessibleName(), BRIEF_TOGGLE_EXPAND_NAME)
        self.assertEqual(self.view.brief.btn_toggle.accessibleName(), "배치 요약 펼치기")
        self.assertEqual(self.view.brief.btn_toggle.toolTip(), BRIEF_TOGGLE_EXPAND_TIP)
        self.assertEqual(self.view.brief.btn_toggle.toolTip(), "배치 요약 펼치기")
        self.assertIn("화질 기준값", self.view.brief.summary.text())
        self.assertIn("대상", self.view.brief.summary.text())
        self.view.brief.btn_toggle.click()
        _APP.processEvents()
        self.assertFalse(self.view.is_brief_collapsed())
        self.assertFalse(self.view.brief.body.isHidden())
        self.assertEqual(self.view.brief.btn_toggle.accessibleName(), BRIEF_TOGGLE_COLLAPSE_NAME)
        self.assertEqual(self.view.brief.btn_toggle.accessibleName(), "배치 요약 접기")
        self.assertEqual(self.view.brief.btn_toggle.toolTip(), BRIEF_TOGGLE_COLLAPSE_TIP)
        self.assertEqual(self.view.brief.btn_toggle.toolTip(), "배치 요약 접기")

    def test_expanded_brief_card_stays_open_when_a_finished_update_repeats(self) -> None:
        """배치가 끝난 뒤 결과 재시도로 완료 갱신이 다시 와도 사용자가 펼친 시작 카드는 접히지 않음"""
        self._finish(self._items())
        self.view.brief.btn_toggle.click()
        self.assertFalse(self.view.is_brief_collapsed())
        self._finish(self._items())
        self.assertFalse(self.view.is_brief_collapsed())
        self.assertFalse(self.view.brief.body.isHidden())
        self.assertEqual(self.view.brief.btn_toggle.accessibleName(), BRIEF_TOGGLE_COLLAPSE_NAME)

    def test_new_plan_expands_the_card_again(self) -> None:
        """완료 뒤 새 계획을 받으면 카드를 다시 펼치고 성적 카드를 숨김"""
        self._finish(self._items())
        self.view.set_plan(self.plan)
        self.assertFalse(self.view.is_brief_collapsed())
        self.assertFalse(self.view.brief.body.isHidden())
        self.assertTrue(self.view.result.isHidden())
        self.assertTrue(self.view.attention_box.isHidden())

    def test_tree_keeps_its_minimum_height_at_a_small_window(self) -> None:
        """480x720 창에서 트리가 최소 높이 이상이고, 바뀌기 전보다 높으며 페이지가 스크롤되지 않음"""
        page = QScrollArea()
        self.addCleanup(page.deleteLater)
        page.setWidgetResizable(True)
        page.setWidget(self.view)
        page.resize(_NARROW_VIEW_WIDTH_PX, _PAGE_HEIGHT_PX)
        page.show()
        _APP.processEvents()
        self.view.set_plan(self.plan)
        self._finish(self._items(discarded=3))
        _APP.processEvents()
        self.assertGreaterEqual(self.view.tree.minimumHeight(), TREE_MIN_HEIGHT_PX)
        self.assertGreaterEqual(self.view.tree.geometry().height(), TREE_MIN_HEIGHT_PX)
        # - 바뀌기 전 같은 창에서 잰 값(메인 1de38a1, 314px)보다 높고, 페이지가 넘쳐 스크롤되지 않음
        self.assertGreater(self.view.tree.geometry().height(), _OLD_TREE_HEIGHT_PX)
        viewport = page.viewport()
        assert viewport is not None
        self.assertLessEqual(self.view.minimumSizeHint().height(), viewport.height())
        # - 완료 뒤 순서는 성적 카드, 주의 상자, 상태 칩, 트리 제목, 트리, 접힌 배치 요약
        self.assertEqual(
            self._layout_widgets(),
            [
                self.view.result,
                self.view.attention_box,
                self.view.status_host,
                self.view.tree_head,
                self.view.tree,
                self.view.brief,
            ],
        )

    def test_start_wait_and_running_layouts_stay_the_same(self) -> None:
        """시작 대기와 진행 중 배치는 기존 순서 그대로이고 성적 카드와 주의 상자를 두지 않음"""
        start_widgets = self._layout_widgets()
        self.assertEqual(
            start_widgets,
            [
                self.view.brief,
                self.view.live_saving,
                self.view.live_speed,
                self.view.status_host,
                self.view.attention,
                self.view.warning_box,
                self.view.tag_label,
                self.view.tree_head,
                self.view.tree,
                self.view.result,
                self.view.attention_box,
            ],
        )
        self.assertTrue(self.view.result.isHidden())
        self.assertTrue(self.view.attention_box.isHidden())
        self.view.set_live(
            [(self.plan.paths[0], EncodeState.RUNNING, "")], {}, "현재 1.00배, 평균 1.00배", 1.0, "00:10", finished=False
        )
        _APP.processEvents()
        self.assertFalse(self.view.live_saving.isHidden())
        self.assertFalse(self.view.live_speed.isHidden())
        self.assertTrue(self.view.result.isHidden())
        self.assertTrue(self.view.attention_box.isHidden())
        self.assertEqual(self._layout_widgets(), start_widgets)


class EncodeSummaryViewLayoutTests(GuiTestCase):
    """세로 여유가 생겨도 배치 요약 카드는 내용 높이를 지키고 트리가 남는 높이를 받는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.view = EncodeSummaryView(_FakeMedia(), get_shortcuts=_shortcuts)
        self.addCleanup(self.view.deleteLater)
        self.view.set_plan(_multi_plan(self.root, 12))

    def _layout_at(self, height: int) -> tuple[QWidget, QWidget]:
        """뷰를 보여 주고 지정 높이로 맞춘 뒤 배치를 반영한 카드와 트리를 돌려줌"""
        self.view.resize(_VIEW_WIDTH_PX, height)
        self.view.show()
        _APP.processEvents()
        return self.view.brief, self.view.tree

    def test_tall_view_keeps_the_card_at_its_size_hint_and_grows_the_tree(self) -> None:
        """높이 1000 px에서도 카드는 내용 높이를 유지하고, 늘어난 높이는 트리가 받음"""
        short_card, short_tree = self._layout_at(_SHORT_VIEW_HEIGHT_PX)
        short_card_height = short_card.geometry().height()
        short_tree_height = short_tree.geometry().height()
        self.view.hide()
        tall_card, tall_tree = self._layout_at(_TALL_VIEW_HEIGHT_PX)
        tall_card_height = tall_card.geometry().height()
        self.assertGreater(tall_card_height, 0)
        self.assertLessEqual(tall_card_height, tall_card.sizeHint().height())
        self.assertLessEqual(abs(tall_card_height - short_card_height), _CARD_HEIGHT_TOLERANCE_PX)
        content_height = tall_card.heightForWidth(tall_card.width())
        self.assertLessEqual(abs(tall_card_height - content_height), _CARD_HEIGHT_TOLERANCE_PX)
        self.assertGreater(tall_tree.geometry().height(), short_tree_height)


class SummaryHelpersTests(unittest.TestCase):
    """결과 파일 처리 표기 도우미 검증"""

    def test_result_policy_labels(self) -> None:
        """결과 파일 처리 세 값을 승인된 화면 표기로 바꿈"""
        self.assertEqual(result_policy_label(RESULT_POLICY_REPLACE), "원본 교체")
        self.assertEqual(result_policy_label("separate_output"), "별도 폴더에 저장")
        self.assertEqual(result_policy_label("archive_original"), "원본 보관 후 교체")


if __name__ == "__main__":
    unittest.main(verbosity=2)

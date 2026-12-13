"""비트레이트 기준점 해설 상자와 의도 안내의 문구, 배치, 테마 검증"""

import os
import re
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QWidget

from src.core.config import (
    DEFAULT_ENCODE_CODEC,
    ClassifierConfig,
    EncodeConfig,
    SavingsConfig,
    ThresholdsConfig,
)
from src.core.quality_target import (
    expected_output_kbps_per_encoder,
    format_cq_value,
    to_encoder_quality,
)
from src.gui.settings.base_bitrate_unit import codec_unit_chip_text
from src.gui.settings.baseline_bitrate_link import display_kbps
from src.gui.settings.bitrate_explainer import (
    ENCODER_LIST_SEPARATOR,
    INTENT_ROW_GAP,
    OUTPUT_CHIP_TEXT,
    QUALITY_CHIP_TEXT,
    BitrateExplainer,
    ExplainerInput,
    IntentGuide,
    encoder_list_html,
    explain_content,
)
from src.gui.settings.criteria_tuner_panel import CriteriaTunerPanel
from src.gui.settings.setting_row import SettingRow
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.stylesheet import build_stylesheet
from src.gui.widgets.custom_spinbox import CustomIntegerSpinBox
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])

# - 설정 창 폭 720, 620(사이드바 유지), 460(최소)에서 남는 카드 내용 폭
CARD_WIDTHS: tuple[int, ...] = (368, 396, 520, 720)


def _default_input(**overrides: object) -> ExplainerInput:
    """기본 설정 값으로 만든 해설 입력. 개별 필드만 덮어써 씀"""
    values: dict[str, object] = {
        "baseline_cq": 22.0,
        "encoder": DEFAULT_ENCODE_CODEC,
        "base_target_kbps": 1500.0,
        "codec": "h264",
        "codec_weight": 1.0,
        "width": 1280,
        "height": 720,
        "fps": 30.0,
    }
    values.update(overrides)
    return ExplainerInput(**values)  # type: ignore[arg-type]


class ExplainContentTests(unittest.TestCase):
    """해설 상자 문구가 현재 설정 값에서 만들어지는지 검증"""

    def test_header_names_the_reference_video(self) -> None:
        """머리글이 기준 영상의 코덱, 해상도, FPS를 그대로 담는지 검증"""
        content = explain_content(_default_input())
        self.assertEqual(
            content.header,
            "지금 설정을 기준 영상(H.264 1280x720, 30fps) 기준으로 kbps로 풀면",
        )

    def test_quality_line_states_the_native_scale_of_the_encoder(self) -> None:
        """첫 줄이 화질 기준값과 목표 인코딩 방식의 CQ 값을 담는지 검증"""
        content = explain_content(_default_input())
        line = content.lines[0]
        self.assertEqual(line.chip_text, QUALITY_CHIP_TEXT)
        self.assertEqual(
            line.text,
            "화질 기준값 22.0 (목표 인코딩 방식 hevc_nvenc에서는 CQ 22.0, 낮을수록 고화질)",
        )

    def test_quality_line_uses_crf_with_approximation_for_cpu_encoders(self) -> None:
        """CRF 인코더는 약 표기와 함께 CRF 값을 담는지 검증"""
        content = explain_content(_default_input(encoder="libx264"))
        expected = format_cq_value(to_encoder_quality(22.0, encoder="libx264"))
        self.assertEqual(
            content.lines[0].text,
            f"화질 기준값 22.0 (목표 인코딩 방식 libx264에서는 CRF 약 {expected}, 낮을수록 고화질)",
        )

    def test_optimal_line_states_the_codec_neutral_basis(self) -> None:
        """둘째 줄이 코덱 단위 최적 비트레이트와 판정 기준임을 밝히는지 검증"""
        content = explain_content(_default_input())
        line = content.lines[1]
        self.assertEqual(line.chip_text, codec_unit_chip_text("h264"))
        self.assertEqual(
            line.text,
            "기준 영상의 최적 비트레이트 1,500 kbps. "
            "저화질/과화질 판정에 쓰는 코덱 중립 계산 기준이며 인코더가 내는 값이 아닙니다.",
        )

    def test_optimal_line_follows_the_base_codec(self) -> None:
        """기준 코덱을 바꾸면 칩 이름과 최적 비트레이트가 함께 바뀌는지 검증"""
        content = explain_content(_default_input(codec="av1", codec_weight=0.65))
        self.assertEqual(content.lines[1].chip_text, "AV1 환산")
        self.assertIn("980 kbps", content.lines[1].text)

    def test_output_line_states_the_ratio_and_the_size_correction(self) -> None:
        """셋째 줄이 예상 출력과 인코더 크기 보정 배수를 담는지 검증"""
        content = explain_content(_default_input())
        line = content.lines[2]
        self.assertEqual(line.chip_text, OUTPUT_CHIP_TEXT)
        self.assertEqual(
            line.text,
            "hevc_nvenc로 인코딩하면 약 4,880 kbps. 위 값의 3.25배입니다(인코더 크기 보정).",
        )

    def test_output_line_uses_the_same_rounding_as_the_expected_bitrate_row(self) -> None:
        """해설의 예상 출력이 카드의 예상 출력 비트레이트 행과 같은 숫자로 보이는지 검증

        - 4,875를 1 kbps 단위로 반올림하면 행(4,880)과 다른 값이 되므로 표시 단위를 공유해야 함
        """
        data = _default_input()
        content = explain_content(data)
        shown = display_kbps(data.baseline_cq, data.encoder, data.base_target_kbps)
        self.assertEqual(shown, 4880)
        self.assertIn(f"약 {shown:,} kbps", content.lines[2].text)
        list_value = dict(content.encoders)[data.encoder]
        self.assertEqual(list_value, shown)

    def test_output_line_mentions_the_codec_weight_when_it_is_not_one(self) -> None:
        """코덱 가중치가 1.0이 아니면 보정 문구에 코덱 가중치를 함께 적는지 검증"""
        content = explain_content(_default_input(codec="av1", codec_weight=0.65))
        self.assertIn("인코더 크기 보정과 코덱 가중치", content.lines[2].text)

    def test_encoder_list_matches_the_shared_core_helper(self) -> None:
        """인코더별 목록이 코어 헬퍼와 같은 값을 같은 순서로 담는지 검증"""
        content = explain_content(_default_input())
        self.assertEqual(content.encoders, tuple(expected_output_kbps_per_encoder(22.0)))
        self.assertEqual(content.current_encoder, DEFAULT_ENCODE_CODEC)
        self.assertEqual(
            content.list_heading, "같은 화질 기준값에서 인코더별 예상 출력(kbps)입니다."
        )

    def test_content_has_no_self_narrating_text(self) -> None:
        """문구가 화면 동작을 스스로 설명하는 말을 쓰지 않는지 검증"""
        content = explain_content(_default_input())
        joined = " ".join(
            [content.header, content.list_heading, *(line.text for line in content.lines)]
        )
        for banned in ("실시간", "아래에서 확인", "해설 줄에 반영"):
            with self.subTest(banned=banned):
                self.assertNotIn(banned, joined)


class EncoderListHtmlTests(unittest.TestCase):
    """인코더별 목록의 서식 있는 글자 생성 검증"""

    def test_every_encoder_appears_with_its_value(self) -> None:
        """등록된 모든 인코더와 값이 목록에 나오는지 검증"""
        html = encoder_list_html(
            tuple(expected_output_kbps_per_encoder(22.0)),
            DEFAULT_ENCODE_CODEC,
            accent_color="#FF0000",
            muted_color="#808080",
        )
        for item in (
            "hevc_nvenc 4,880",
            "h264_nvenc 3,620",
            "libx265 3,840",
            "libx264 3,480",
            "av1_nvenc 1,500",
            "libsvtav1 6,460",
        ):
            with self.subTest(item=item):
                self.assertIn(item, html)

    def test_current_encoder_is_emphasized(self) -> None:
        """현재 목표 인코딩 방식만 강조 색으로 감싸는지 검증"""
        html = encoder_list_html(
            (("hevc_nvenc", 4880), ("libx264", 3480)),
            "libx264",
            accent_color="#FF0000",
            muted_color="#808080",
        )
        parts = html.split(ENCODER_LIST_SEPARATOR)
        self.assertIn("#808080", parts[0])
        self.assertIn("#FF0000", parts[1])

    def test_av1_nvenc_selection_is_emphasized_in_the_full_list(self) -> None:
        """선택지에 있는 av1_nvenc를 골라도 목록에 그 이름이 있어 강조가 유지되는지 검증"""
        content = explain_content(_default_input(encoder="av1_nvenc"))
        html = encoder_list_html(
            content.encoders,
            content.current_encoder,
            accent_color="#FF0000",
            muted_color="#808080",
        )
        self.assertIn('#FF0000;">av1_nvenc', html)


class BitrateExplainerWidgetTests(unittest.TestCase):
    """해설 상자 위젯이 문구를 그대로 보여 주는지 검증"""

    def setUp(self) -> None:
        self.widget = BitrateExplainer()
        self.anchor = self.widget
        self.addCleanup(self.widget.deleteLater)

    def test_set_content_fills_header_lines_and_list(self) -> None:
        """머리글, 세 줄의 칩과 본문, 목록이 모두 화면 라벨에 들어가는지 검증"""
        content = explain_content(_default_input())
        self.widget.set_content(content)
        self.assertEqual(self.widget.lbl_header.text(), content.header)
        for widget, line in zip(self.widget.lines, content.lines, strict=True):
            self.assertEqual(widget.chip.text(), line.chip_text)
            self.assertEqual(widget.lbl_text.text(), line.text)
            self.assertTrue(widget.chip.isVisibleTo(self.anchor))
        self.assertEqual(self.widget.lbl_list_heading.text(), content.list_heading)
        self.assertIn("hevc_nvenc 4,880", self.widget.lbl_encoder_list.text())

    def test_widget_starts_empty_before_any_content(self) -> None:
        """값을 넣기 전에는 계산하지 않은 문구를 보여 주지 않는지 검증"""
        self.assertIsNone(self.widget.content)
        self.assertEqual(self.widget.lbl_header.text(), "")


class IntentGuideTests(unittest.TestCase):
    """의도 안내 상자의 문구와 버튼 동작 검증"""

    def setUp(self) -> None:
        from PyQt6.QtWidgets import QVBoxLayout, QWidget

        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        layout = QVBoxLayout(self.host)
        self.expected = CustomIntegerSpinBox()
        self.target = CustomIntegerSpinBox()
        layout.addWidget(self.expected)
        layout.addWidget(self.target)
        self.expanded: list[bool] = []
        self.guide = IntentGuide(
            self.expected,
            self.target,
            expand_target=lambda: self.expanded.append(True),
        )
        layout.addWidget(self.guide)
        self.host.show()
        _APP.processEvents()

    def test_title_and_two_rows_use_the_approved_copy(self) -> None:
        """제목과 두 목적의 목적, 설명, 버튼 문구가 승인 문구와 같은지 검증"""
        self.assertEqual(
            self.guide.lbl_title.text(),
            "어떤 일을 하려고 하시나요? 목적에 맞는 칸으로 안내합니다.",
        )
        self.assertEqual(self.guide.row_output.lbl_goal.text(), "원하는 결과 크기가 있습니다")
        self.assertEqual(
            self.guide.row_output.lbl_how.text(),
            "예상 출력 비트레이트에 kbps를 입력하면 화질 기준값이 맞춰집니다.",
        )
        self.assertEqual(self.guide.row_output.btn_action.text(), "예상 출력으로 이동")
        self.assertEqual(
            self.guide.row_target.lbl_goal.text(), "내 기준의 적정 비트레이트가 있습니다"
        )
        self.assertIn("720p는 1,500 kbps면 충분하다고", self.guide.row_target.lbl_how.text())
        self.assertIn(
            "저화질/과화질 판정이 그 기준을 따릅니다", self.guide.row_target.lbl_how.text()
        )
        self.assertEqual(self.guide.row_target.btn_action.text(), "목표 비트레이트로 이동")

    def test_buttons_keep_accessible_names_and_tooltips(self) -> None:
        """텍스트 버튼도 접근성 이름과 툴팁을 갖는지 검증"""
        for row in (self.guide.row_output, self.guide.row_target):
            with self.subTest(button=row.btn_action.text()):
                self.assertTrue(row.btn_action.accessibleName())
                self.assertTrue(row.btn_action.toolTip())

    def test_output_button_focuses_the_expected_bitrate_editor(self) -> None:
        """첫 버튼이 예상 출력 비트레이트 입력칸으로 포커스를 옮기는지 검증"""
        self.guide.row_output.btn_action.click()
        self.assertIs(QApplication.focusWidget(), self.expected.edit)
        self.assertEqual(self.expanded, [])

    def test_target_button_expands_the_section_and_focuses_the_target_editor(self) -> None:
        """둘째 버튼이 기준 영상 구역을 펼치고 목표 비트레이트 입력칸으로 이동하는지 검증"""
        self.guide.row_target.btn_action.click()
        self.assertEqual(self.expanded, [True])
        self.assertIs(QApplication.focusWidget(), self.target.edit)

    def test_rows_move_the_description_below_the_goal_when_narrow(self) -> None:
        """좁은 폭에서는 목적과 설명이 세로로 놓이고 넓으면 한 줄에 놓이는지 검증"""
        row = self.guide.row_output
        self.host.setFixedWidth(300)
        _APP.processEvents()
        self.assertFalse(row._fits_inline())
        self.host.setFixedWidth(900)
        _APP.processEvents()
        self.assertTrue(row._fits_inline())

    def test_rows_fill_the_same_width_with_the_named_gap(self) -> None:
        """두 목적 행이 서로 같은 폭으로 상자를 가득 채우고 사이 여백이 명명 상수인지 검증"""
        self.assertEqual(self.guide.rows_layout.spacing(), INTENT_ROW_GAP)
        self.host.setFixedWidth(720)
        _APP.processEvents()
        output = self.guide.row_output.geometry()
        target = self.guide.row_target.geometry()
        # - 한 행이 다른 행보다 좁으면 버튼 정렬이 어긋나 보이므로 두 행 폭을 같게 유지
        self.assertEqual(output.width(), target.width())
        self.assertEqual(output.x(), target.x())
        self.assertEqual(output.width(), self.guide.rows_layout.geometry().width())
        self.assertEqual(target.y() - (output.y() + output.height()), INTENT_ROW_GAP)


class IntentGuideScrollTests(GuiTestCase):
    """의도 안내 버튼이 입력칸을 화면 안으로 스크롤하는지 검증"""

    def setUp(self) -> None:
        from PyQt6.QtWidgets import QFrame, QScrollArea, QVBoxLayout, QWidget

        from src.gui.settings.baseline_bitrate_link import (
            BASE_TARGET_KBPS_ROW_KEY,
            EXPECTED_BITRATE_ROW_KEY,
        )
        from src.gui.settings.collapsible_section import CollapsibleSection as _Section
        from src.gui.settings.settings_advanced_cards import build_bitrate_base_card

        self.rows: dict[str, SettingRow] = {}
        self.card = build_bitrate_base_card(self.rows)
        self.addCleanup(self.card.deleteLater)

        self.scroll = QScrollArea()
        self.addCleanup(self.scroll.deleteLater)
        self.scroll.setWidgetResizable(True)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(self.card)
        spacer = QFrame()
        # - 카드 아래를 길게 비워 접힌 구역을 펼칠 때 스크롤 범위가 남도록 함
        spacer.setMinimumHeight(3000)
        layout.addWidget(spacer)
        self.scroll.setWidget(body)
        self.scroll.resize(420, 260)
        self.scroll.show()
        _APP.processEvents()

        found_viewport = self.scroll.viewport()
        found_bar = self.scroll.verticalScrollBar()
        found_section = self.card.findChild(_Section)
        found_intent = self.card.findChild(IntentGuide)
        assert found_viewport is not None
        assert found_bar is not None
        assert found_section is not None
        assert found_intent is not None
        self.viewport: QWidget = found_viewport
        self.bar = found_bar
        self.section: _Section = found_section
        self.intent: IntentGuide = found_intent
        self.intent.setVisible(True)
        _APP.processEvents()
        self._expected = self.rows[EXPECTED_BITRATE_ROW_KEY].editor
        self._target = self.rows[BASE_TARGET_KBPS_ROW_KEY].editor

    def _assert_inside_viewport(self, editor: QWidget) -> None:
        """입력칸이 스크롤 영역 안에 완전히 들어왔는지 검증"""
        top = editor.mapTo(self.viewport, editor.rect().topLeft()).y()
        bottom = top + editor.height()
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(bottom, self.viewport.height())

    def _assert_focus_inside(self, editor: QWidget) -> None:
        """포커스가 그 입력칸이나 그 안쪽 위젯으로 옮겨졌는지 검증"""
        focused = QApplication.focusWidget()
        self.assertIsNotNone(focused)
        assert focused is not None
        self.assertTrue(focused is editor or editor.isAncestorOf(focused))

    def test_expected_button_scrolls_the_editor_into_view(self) -> None:
        """예상 출력으로 이동 버튼이 입력칸을 화면 안으로 스크롤하고 포커스를 주는지 검증"""
        self.bar.setValue(0)
        _APP.processEvents()
        self.intent.row_output.btn_action.click()
        _APP.processEvents()
        self._assert_inside_viewport(self._expected)
        self._assert_focus_inside(self._expected)

    def test_target_button_expands_scrolls_and_focuses(self) -> None:
        """목표 비트레이트로 이동 버튼이 구역을 펼치고 입력칸을 화면 안으로 스크롤하는지 검증"""
        self.bar.setValue(0)
        _APP.processEvents()
        self.assertFalse(self.section.is_expanded())
        self.intent.row_target.btn_action.click()
        _APP.processEvents()
        self.assertTrue(self.section.is_expanded())
        self._assert_inside_viewport(self._target)
        self._assert_focus_inside(self._target)


class PanelHintsAndChipTests(GuiTestCase):
    """카드의 단위 칩 표시와 쉬운 설명 연동 검증"""

    def setUp(self) -> None:
        self.panel = CriteriaTunerPanel(ThresholdsConfig(), SavingsConfig())
        self.addCleanup(self.panel.close)
        self.panel.show()
        _APP.processEvents()

    def test_all_three_chips_are_visible_with_hints_off(self) -> None:
        """쉬운 설명을 꺼도 세 단위 칩은 그대로 보이는지 검증

        - 기준 영상 구역은 접힌 채 시작하므로 그 안의 목표 비트레이트 칩은 구역을 펼친 뒤 확인
        """
        self.panel.set_hints_visible(False)
        section = self.panel.section_basis
        assert section is not None
        section.set_expanded(True)
        _APP.processEvents()
        rows = self.panel.standard_rows
        for key, text in (
            ("analysis.encode.baseline_cq", QUALITY_CHIP_TEXT),
            ("ui.expected_output_kbps", OUTPUT_CHIP_TEXT),
            ("analysis.bitrate_model.base_target_kbps", "H.264 환산"),
        ):
            with self.subTest(key=key):
                chip = rows[key].chip_label
                self.assertEqual(chip.text(), text)
                self.assertTrue(chip.isVisibleTo(self.panel))
                self.assertTrue(chip.toolTip())

    def test_hints_toggle_shows_and_hides_the_explainer_and_intent(self) -> None:
        """쉬운 설명 토글이 해설 상자와 의도 안내를 함께 보이고 숨기는지 검증"""
        explainer = self.panel.bitrate_explainer
        intent = self.panel.intent_guide
        assert explainer is not None
        assert intent is not None
        self.assertTrue(explainer.isVisibleTo(self.panel))
        self.assertTrue(intent.isVisibleTo(self.panel))

        self.panel.set_hints_visible(False)
        _APP.processEvents()
        self.assertFalse(explainer.isVisibleTo(self.panel))
        self.assertFalse(intent.isVisibleTo(self.panel))

        self.panel.set_hints_visible(True)
        _APP.processEvents()
        self.assertTrue(explainer.isVisibleTo(self.panel))
        self.assertTrue(intent.isVisibleTo(self.panel))

    def test_explainer_follows_value_and_encoder_changes(self) -> None:
        """화질 기준값, 목표 인코딩 방식, 코덱 변경이 해설 문구에 반영되는지 검증"""
        explainer = self.panel.bitrate_explainer
        assert explainer is not None
        rows = self.panel.standard_rows
        baseline = rows["analysis.encode.baseline_cq"].value_widget
        assert isinstance(baseline, QDoubleSpinBox)
        baseline.setValue(20.0)
        _APP.processEvents()
        assert explainer.content is not None
        self.assertIn("화질 기준값 20.0", explainer.content.lines[0].text)

        config = ClassifierConfig(encode=EncodeConfig(encode_codec="libx264"))
        self.panel.set_config(config)
        _APP.processEvents()
        assert explainer.content is not None
        self.assertIn("libx264", explainer.content.lines[0].text)
        self.assertEqual(explainer.content.current_encoder, "libx264")

        combo = rows["analysis.bitrate_model.base_codec"].value_widget
        assert isinstance(combo, QComboBox)
        combo.setCurrentIndex(combo.findData("av1"))
        _APP.processEvents()
        assert explainer.content is not None
        self.assertEqual(explainer.content.lines[1].chip_text, "AV1 환산")

    def test_target_button_expands_the_reference_section(self) -> None:
        """목표 비트레이트로 이동 버튼이 접힌 기준 영상 구역을 펼치는지 검증"""
        intent = self.panel.intent_guide
        section = self.panel.section_basis
        assert intent is not None
        assert section is not None
        section.set_expanded(False)
        _APP.processEvents()
        intent.row_target.btn_action.click()
        _APP.processEvents()
        self.assertTrue(section.is_expanded())


class NarrowWidthLayoutTests(GuiTestCase):
    """카드 내용 폭 368, 396, 520, 720에서 잘리지 않고 줄바꿈되는지 검증"""

    def setUp(self) -> None:
        self.panel = CriteriaTunerPanel(ThresholdsConfig(), SavingsConfig())
        self.addCleanup(self.panel.close)
        self.panel.show()
        _APP.processEvents()

    def _parts(self) -> tuple[BitrateExplainer, IntentGuide]:
        """좁은 폭 검사에 쓰는 해설 상자와 의도 안내를 꺼냄"""
        explainer = self.panel.bitrate_explainer
        intent = self.panel.intent_guide
        assert explainer is not None
        assert intent is not None
        return explainer, intent

    def test_explainer_and_intent_fit_every_card_width(self) -> None:
        """모든 폭에서 해설 줄과 인코더 목록, 의도 안내가 카드 폭을 넘지 않는지 검증"""
        explainer, intent = self._parts()
        card = explainer.parentWidget()
        assert card is not None
        for width in CARD_WIDTHS:
            with self.subTest(width=width):
                card.setFixedWidth(width)
                _APP.processEvents()
                available = card.width()
                self.assertLessEqual(explainer.minimumSizeHint().width(), available)
                self.assertLessEqual(intent.minimumSizeHint().width(), available)
                for line in explainer.lines:
                    self.assertLessEqual(line.minimumSizeHint().width(), available)
                self.assertLessEqual(
                    explainer.lbl_encoder_list.minimumSizeHint().width(), available
                )

    def test_encoder_list_wraps_instead_of_growing_wider(self) -> None:
        """좁은 폭에서 인코더별 목록이 여러 줄로 늘어나는지 검증"""
        explainer, _intent = self._parts()
        label = explainer.lbl_encoder_list
        wide = label.heightForWidth(2000)
        narrow = label.heightForWidth(CARD_WIDTHS[0])
        self.assertGreater(narrow, wide)

    def test_chip_and_text_wrap_inside_the_row(self) -> None:
        """단위 칩과 행 제목이 좁은 폭에서 행 폭을 넘지 않는지 검증"""
        explainer, _intent = self._parts()
        card = explainer.parentWidget()
        assert card is not None
        card.setFixedWidth(CARD_WIDTHS[0])
        row = self.panel.standard_rows["analysis.encode.baseline_cq"]
        _APP.processEvents()
        self.assertLessEqual(row.chip_label.width(), row.width())
        self.assertLessEqual(row._title_box.width(), row.width())

    def test_goal_and_how_wrap_inside_the_intent_box(self) -> None:
        """의도 안내의 목적과 설명이 좁은 폭에서 상자 폭을 넘지 않는지 검증"""
        explainer, intent = self._parts()
        card = explainer.parentWidget()
        assert card is not None
        card.setFixedWidth(CARD_WIDTHS[0])
        _APP.processEvents()
        for row in (intent.row_output, intent.row_target):
            with self.subTest(goal=row.lbl_goal.text()):
                self.assertLessEqual(row.minimumSizeHint().width(), intent.width())


class ThemeTokenTests(unittest.TestCase):
    """단위 칩과 안내 상자의 팔레트 토큰이 두 테마에 모두 있는지 검증"""

    def test_chip_and_box_rules_build_for_both_themes(self) -> None:
        """다크, 라이트 테마 스타일시트가 칩 종류별 규칙과 안내 상자 규칙을 담는지 검증"""
        for name, palette in (("dark", DARK_PALETTE), ("light", LIGHT_PALETTE)):
            with self.subTest(theme=name):
                qss = build_stylesheet(palette)
                for rule in (
                    'QLabel#SettingUnitChip[chipKind="quality"]',
                    'QLabel#SettingUnitChip[chipKind="output"]',
                    'QLabel#SettingUnitChip[chipKind="codec"]',
                    "QFrame#BitrateExplainerBox",
                    "QFrame#IntentGuideBox",
                ):
                    self.assertIn(rule, qss)
                for token in (
                    palette.badge_low,
                    palette.badge_pending,
                    palette.badge_optimal,
                ):
                    self.assertIn(token[0], qss)
                    self.assertIn(token[1], qss)

    def test_three_chip_kinds_use_different_tokens(self) -> None:
        """세 칩 종류가 실제 스타일시트에서 서로 다른 팔레트 토큰을 쓰는지 검증

        - 규칙 본문의 color와 background-color가 종류별로 다른 팔레트 토큰을 가리키는지 확인
        """
        kinds = ("quality", "output", "codec")
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            qss = build_stylesheet(palette)
            bodies: dict[str, str] = {}
            for kind in kinds:
                with self.subTest(theme=palette.name, kind=kind):
                    match = re.search(
                        r'QLabel#SettingUnitChip\[chipKind="' + re.escape(kind) + r'"\]\s*\{(.*?)\}',
                        qss,
                        re.DOTALL,
                    )
                    self.assertIsNotNone(match)
                    assert match is not None
                    bodies[kind] = match.group(1)
            with self.subTest(theme=palette.name):
                self.assertEqual(len(set(bodies.values())), len(kinds))
                # - 종류별 규칙이 서로 다른 팔레트 토큰 세 쌍을 가리키는지 확인
                token_pairs = {
                    kind: (
                        body.split("color:", 1)[1].split(";", 1)[0].strip(),
                        body.split("background-color:", 1)[1].split(";", 1)[0].strip(),
                    )
                    for kind, body in bodies.items()
                }
                self.assertEqual(len({value[0] for value in token_pairs.values()}), len(kinds))
                self.assertEqual(len({value[1] for value in token_pairs.values()}), len(kinds))
                expected = {
                    "quality": palette.badge_low[1],
                    "output": palette.badge_pending[1],
                    "codec": palette.badge_optimal[1],
                }
                for kind, color in expected.items():
                    self.assertEqual(token_pairs[kind][0], color)
                    self.assertEqual(token_pairs[kind][1], {
                        "quality": palette.badge_low[0],
                        "output": palette.badge_pending[0],
                        "codec": palette.badge_optimal[0],
                    }[kind])


if __name__ == "__main__":
    unittest.main(verbosity=2)

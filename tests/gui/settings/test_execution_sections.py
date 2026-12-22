"""인코딩 설정 탭의 행 구성, 값 왕복, FFmpeg 상태 확인 시점, 목표 인코딩 방식 연결, 출력 형식 설명, 태그 이름 검증, 대화상자 자동 저장과 전체 초기화 검증"""

import dataclasses
import os
import time
import unittest
from collections.abc import Callable
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QColor, QIcon, QImage
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QMessageBox

from src.core.analysis.system_probe import SystemSpeedRecommendation
from src.core.config import (
    CONTAINER_POLICY_MP4,
    ENCODE_CODEC_CHOICES,
    NAME_CONFLICT_SKIP,
    PRECISE_QUALITY_MODE_CHOICES,
    PRECISE_QUALITY_MODE_SELECTIVE,
    RESULT_POLICY_ARCHIVE,
    RESULT_POLICY_REPLACE,
    RESULT_POLICY_SEPARATE,
    EncodeConfig,
    ExecutionConfig,
)
from src.core.encode.encoder_trial import NOT_LISTED_REASON, TRIAL_FAILED_REASON, EncoderTrialCache
from src.core.encode.ffmpeg_capability import FfmpegCapability
from src.core.encode_tag import ENCODE_TAG_MODE_HIDDEN
from src.gui.settings import settings_dialog as dialog_module
from src.gui.settings.collapsible_section import CollapsibleSection
from src.gui.settings.execution_ffmpeg_probe import FfmpegProbeThread, run_probe_thread_now
from src.gui.settings.execution_sections import ExecutionTabPanel
from src.gui.settings.execution_texts import (
    CODEC_AVAILABLE_TEXT,
    CODEC_CHECKING_TEXT,
    CODEC_UNAVAILABLE_PREFIX,
    TOOLTIP_SPEED_DETECT,
)
from src.gui.settings.setting_controls import RESET_ICON_SIZE
from src.gui.settings.settings_group_card import SettingsGroupCard
from src.gui.styles.palettes import LIGHT_PALETTE
from tests._gui_helpers import GuiTestCase
from tests._gui_settings_base import GuiSettingsTestCase

_APP = QApplication.instance() or QApplication([])
_TAB_TITLE: str = "인코딩"
_CODEC_KEY: str = "analysis.encode.encode_codec"
_SPEED_KEY: str = "analysis.encode.encode_speed_factor"
_PRECISE_MODE_KEY: str = "analysis.encode.precise_quality_mode"
_ENCODE_KEYS: frozenset[str] = frozenset({_CODEC_KEY, _SPEED_KEY, _PRECISE_MODE_KEY})
_CONTAINER_KEY: str = "execution.container_policy"
_TEN_BIT_OUTPUT_KEY: str = "execution.ten_bit_output"
_EXECUTION_KEYS: frozenset[str] = frozenset(f"execution.{f.name}" for f in dataclasses.fields(ExecutionConfig))
_RECOMMEND_TARGET: str = "src.gui.settings.execution_sections.detect_recommended_encode_speed"
_POLL_WAIT_SEC: float = 3.0
_POLL_STEP_SEC: float = 0.01
_COLOR_TOLERANCE: int = 24
_SAME_ROW_TOLERANCE_PX: int = 4
_NARROW_PANEL_WIDTH: int = 420
_NORMAL_PANEL_WIDTH: int = 700
_PANEL_HEIGHT: int = 640


def _trial_returning(returncode: int = 0) -> EncoderTrialCache:
    """시험 인코딩을 바로 끝내고 지정한 종료 코드를 결과로 쓰는 가짜 캐시(FFmpeg 없이 동작)"""

    def runner(_command: list[str], _timeout_sec: float) -> int | None:
        return returncode

    return EncoderTrialCache(runner=runner, spawn=_run_now)


def _run_now(task: Callable[[], None]) -> None:
    task()


def _wait_for(condition: Callable[[], bool]) -> bool:
    """주기 확인 타이머가 조건을 만족할 때까지 이벤트를 처리하며 기다리고, 시간 안에 만족하면 참을 돌려줌"""
    waited = 0.0
    while not condition() and waited < _POLL_WAIT_SEC:
        _APP.processEvents()
        time.sleep(_POLL_STEP_SEC)
        waited += _POLL_STEP_SEC
    return condition()


def _probe_returning(capability: FfmpegCapability) -> Callable[[str], FfmpegCapability]:
    """경로와 관계없이 지정한 확인 결과를 돌려주는 가짜 FFmpeg 확인 함수"""

    def probe(_path: str) -> FfmpegCapability:
        return capability

    return probe


def _icon_image(icon: QIcon) -> QImage:
    """아이콘을 픽셀 이미지로 그려 색을 검사할 수 있게 함"""
    return icon.pixmap(RESET_ICON_SIZE, RESET_ICON_SIZE).toImage()


def _contains_color(image: QImage, color: str) -> bool:
    """이미지에 지정한 색(투명 제외) 픽셀이 있는지 확인"""
    target = QColor(color)
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)
            if pixel.alpha() <= 100:
                continue
            if (
                abs(pixel.red() - target.red()) <= _COLOR_TOLERANCE
                and abs(pixel.green() - target.green()) <= _COLOR_TOLERANCE
                and abs(pixel.blue() - target.blue()) <= _COLOR_TOLERANCE
            ):
                return True
    return False


def _fake_recommend(target_codec: str = "hevc_nvenc") -> SystemSpeedRecommendation:
    """시스템 자원을 조회하지 않고 코덱별로 고정 배속을 돌려주는 추천 함수"""
    speed = 1.9 if target_codec == "libx264" else 4.5
    return SystemSpeedRecommendation(
        recommended_speed_factor=speed,
        encoder_label=target_codec,
        detail_summary=f"추천: {target_codec} -> {speed:.1f}배속",
    )


def _usable(version: tuple[int, int] | None = (6, 1)) -> FfmpegCapability:
    return FfmpegCapability("ffmpeg", "6.1", version, usable=True)


def _non_default_config() -> ExecutionConfig:
    return ExecutionConfig(
        ffmpeg_path="tools/ffmpeg.exe",
        ffprobe_path="tools/ffprobe.exe",
        result_policy=RESULT_POLICY_SEPARATE,
        archive_dirname="archive_test",
        output_dirname="output_test",
        container_policy=CONTAINER_POLICY_MP4,
        concurrent_jobs=3,
        prevent_sleep=False,
        after_complete="sleep",
        process_priority="below_normal",
        name_conflict=NAME_CONFLICT_SKIP,
        batch_subdir=True,
        encode_tag_mode=ENCODE_TAG_MODE_HIDDEN,
        encode_tag_name="sample_tag",
        ten_bit_output=True,
    )


def _non_default_encode() -> EncodeConfig:
    return EncodeConfig(encode_codec="libx264", encode_speed_factor=2.5, precise_quality_mode="all")


class ExecutionTabPanelTests(GuiTestCase):
    """패널 단위의 행 구성, 값 왕복, 상태 확인, 목표 인코딩 방식 연결, 검증 동작을 검증"""

    def setUp(self) -> None:
        """추천 배속은 실제 시스템을 조회하지 않도록 고정 함수로 바꿈

        - FFmpeg 상태 확인은 기본적으로 같은 흐름에서 실행해 결과를 바로 확인하고, 배경 실행 동작은 따로 주입해 검증
        """
        patcher = mock.patch(_RECOMMEND_TARGET, side_effect=_fake_recommend)
        self.recommend = patcher.start()
        self.addCleanup(patcher.stop)
        spawn_patcher = mock.patch(
            "src.gui.settings.execution_sections.start_probe_thread", run_probe_thread_now
        )
        spawn_patcher.start()
        self.addCleanup(spawn_patcher.stop)

    def _panel(self, cfg: ExecutionConfig | None = None, encode: EncodeConfig | None = None) -> ExecutionTabPanel:
        return ExecutionTabPanel(
            cfg or ExecutionConfig(), encode or EncodeConfig(), probe=_probe_returning(_usable()), trial=_trial_returning(),
        )

    def test_rows_cover_every_execution_key_and_the_two_encode_keys(self) -> None:
        """실행 설정 20개 필드마다 행이 있고, 목표 인코딩 방식, 기준 배속, 품질값 정밀 결정 행이 추가로 있는지 검증"""
        panel = self._panel()
        self.assertEqual(panel.row_keys, _EXECUTION_KEYS | _ENCODE_KEYS)
        self.assertEqual(len(_EXECUTION_KEYS), 20)

    def test_every_row_has_a_tooltip(self) -> None:
        """모든 설정 행에 세부 설명 툴팁이 있는지 검증"""
        panel = self._panel()
        for key, row in panel.rows.items():
            with self.subTest(key=key):
                self.assertTrue(row.toolTip() or row.editor.toolTip())

    def test_load_then_read_round_trips_every_value(self) -> None:
        """입력 위젯에 값을 불러온 뒤 다시 읽으면 같은 설정이 나오는지 검증"""
        cfg = _non_default_config()
        panel = self._panel()

        panel.load(cfg, _non_default_encode())

        self.assertEqual(panel.read(), cfg)
        self.assertEqual(
            panel.encode_values(),
            {
                "encode_codec": "libx264",
                "encode_speed_factor": 2.5,
                "precise_quality_mode": "all",
            },
        )

    def test_load_does_not_emit_changed_or_recommend_speed(self) -> None:
        """값을 불러오는 동안에는 변경 신호를 보내지 않고, 저장된 배속을 추천값으로 바꾸지 않는지 검증"""
        emitted: list[bool] = []
        panel = self._panel()
        panel.changed.connect(lambda: emitted.append(True))

        panel.load(_non_default_config(), _non_default_encode())

        self.assertEqual(emitted, [])
        self.assertEqual(self.recommend.call_count, 0)
        self.assertAlmostEqual(panel.spin_encode_speed.value(), 2.5)

    def test_changing_the_codec_applies_recommended_speed_and_saves_once(self) -> None:
        """목표 인코딩 방식을 바꾸면 추천 배속을 먼저 맞추고 변경 신호를 한 번만 보내는지 검증"""
        panel = self._panel()
        emitted: list[float] = []
        panel.changed.connect(lambda: emitted.append(panel.spin_encode_speed.value()))

        panel.combo_encode_codec.setCurrentIndex(panel.combo_encode_codec.findData("libx264"))

        self.assertEqual(emitted, [1.9])
        self.assertAlmostEqual(panel.spin_encode_speed.value(), 1.9)
        self.recommend.assert_called_with("libx264")

    def test_recommend_button_sets_the_speed_and_saves(self) -> None:
        """시스템 추천 버튼을 누르면 추천 배속을 입력하고 저장 신호를 보내는지 검증"""
        panel = self._panel()
        emitted: list[bool] = []
        panel.changed.connect(lambda: emitted.append(True))

        panel.btn_detect_encode_speed.click()

        self.assertAlmostEqual(panel.spin_encode_speed.value(), 4.5)
        self.assertEqual(emitted, [True])

    def test_ten_bit_output_row_loads_saves_and_explains_the_trade_off(self) -> None:
        """8비트 원본의 10비트 출력 행이 기본 끄기, 값 왕복, 크기 절약과 구형 기기 경고 문구를 갖는지 검증"""
        panel = self._panel()
        combo = panel.combo_ten_bit_output
        self.assertEqual(combo.currentText(), "사용 안 함 (기본)")
        self.assertFalse(panel.read().ten_bit_output)
        tooltip = panel.rows[_TEN_BIT_OUTPUT_KEY].toolTip()
        self.assertIn("파일 크기가 약 5~10% 감소하고", tooltip)
        self.assertIn("구형 TV, 휴대폰, VR 기기에서는 재생되지 않을 수 있", tooltip)

        combo.setCurrentIndex(combo.findData(True))
        self.assertTrue(panel.read().ten_bit_output)

        panel.load(_non_default_config(), _non_default_encode())
        self.assertTrue(panel.read().ten_bit_output)
        self.assertEqual(combo.currentText(), "사용")

        panel.rows[_TEN_BIT_OUTPUT_KEY].reset_to_default()
        self.assertFalse(panel.read().ten_bit_output)
        self.assertEqual(combo.currentText(), "사용 안 함 (기본)")

    def test_output_format_description_follows_the_target_codec(self) -> None:
        """출력 형식 설명이 목표 인코딩 방식에 따라 바뀌고, 비트맵 자막 문장을 항상 포함하는지 검증"""
        panel = self._panel()
        row = panel.rows[_CONTAINER_KEY]

        panel.load(ExecutionConfig(), EncodeConfig(encode_codec="hevc_nvenc"))
        self.assertIn("현재 목표 인코딩 방식의 계열 이름(HEVC)", row.desc)
        self.assertIn("AVI(HEVC 코덱을 표준으로 담지 못함)", row.desc)
        self.assertIn("TS(인코딩 태그를 기록할 수 없음)", row.desc)
        self.assertIn("비트맵 자막(PGS, VobSub 등)이 있는 영상은 두 방식 모두 MKV로 저장합니다", row.desc)
        self.assertIn("WMV", row.desc)

        panel.combo_encode_codec.setCurrentIndex(panel.combo_encode_codec.findData("libx264"))
        self.assertIn("현재 목표 인코딩 방식의 계열 이름(H.264)", row.desc)
        self.assertIn("WMV(H.264 코덱을 표준으로 담지 못함)", row.desc)
        self.assertIn("AVI(인코딩 태그를 기록할 수 없음)", row.desc)
        self.assertIn("WebM(H.264 코덱을 표준으로 담지 못함)", row.desc)
        self.assertIn("비트맵 자막", row.desc)

    def test_folder_name_row_shows_only_the_one_in_use(self) -> None:
        """결과 처리 방식에 따라 쓰이는 폴더 이름 행과 배치별 하위 폴더 행만 보이는지 검증"""
        panel = self._panel()
        hidden = lambda: panel.hidden_row_keys  # noqa: E731

        panel.combo_result_policy.setCurrentIndex(panel.combo_result_policy.findData(RESULT_POLICY_ARCHIVE))
        self.assertFalse(panel.rows["execution.archive_dirname"].isHidden())
        self.assertTrue(panel.rows["execution.output_dirname"].isHidden())
        self.assertTrue(panel.rows["execution.batch_subdir"].isHidden())
        self.assertFalse(panel.rows["execution.name_conflict"].isHidden())
        self.assertEqual(
            hidden(), {"execution.output_dirname", "execution.batch_subdir"}
        )

        panel.combo_result_policy.setCurrentIndex(panel.combo_result_policy.findData(RESULT_POLICY_SEPARATE))
        self.assertTrue(panel.rows["execution.archive_dirname"].isHidden())
        self.assertFalse(panel.rows["execution.output_dirname"].isHidden())
        self.assertFalse(panel.rows["execution.batch_subdir"].isHidden())
        self.assertFalse(panel.rows["execution.name_conflict"].isHidden())
        self.assertEqual(hidden(), {"execution.archive_dirname"})

        panel.combo_result_policy.setCurrentIndex(panel.combo_result_policy.findData(RESULT_POLICY_REPLACE))
        self.assertTrue(panel.rows["execution.archive_dirname"].isHidden())
        self.assertTrue(panel.rows["execution.output_dirname"].isHidden())
        self.assertTrue(panel.rows["execution.batch_subdir"].isHidden())
        self.assertFalse(panel.rows["execution.name_conflict"].isHidden())
        self.assertEqual(
            hidden(), {"execution.archive_dirname", "execution.output_dirname", "execution.batch_subdir"}
        )

    def test_batch_subdir_choices_load_and_save_as_a_boolean(self) -> None:
        """배치별 하위 폴더 행의 선택지가 사용 안 함/사용이고, 켠 값이 저장·복원되는지 검증"""
        panel = self._panel()
        combo = panel.combo_batch_subdir
        self.assertEqual(
            [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())],
            [("사용 안 함 (기본)", False), ("사용", True)],
        )
        self.assertFalse(panel.read().batch_subdir)

        combo.setCurrentIndex(combo.findData(True))
        self.assertTrue(panel.read().batch_subdir)

        panel.load(ExecutionConfig(batch_subdir=True), EncodeConfig())
        self.assertTrue(panel.read().batch_subdir)
        self.assertEqual(combo.currentText(), "사용")

        panel.rows["execution.batch_subdir"].reset_to_default()
        self.assertFalse(panel.read().batch_subdir)
        self.assertEqual(combo.currentText(), "사용 안 함 (기본)")

    def test_hints_follow_the_show_hints_setting(self) -> None:
        """쉬운 설명 보기 설정에 따라 인코딩 탭의 설명 줄이 켜지고 꺼지는지 검증"""
        panel = self._panel()
        row = panel.rows[_CONTAINER_KEY]

        panel.set_hints_visible(True)
        self.assertFalse(row.lbl_hint.isHidden())

        panel.set_hints_visible(False)
        self.assertTrue(row.lbl_hint.isHidden())

    def test_baseline_label_and_criteria_link_share_one_row(self) -> None:
        """적용 화질 기준값 라벨과 판별 기준 이동 버튼이 한 줄에 나란히 놓이는지 검증"""
        panel = self._panel()
        panel.show()
        self.addCleanup(panel.close)
        _APP.processEvents()

        label_pos = panel.lbl_baseline.mapTo(panel, panel.lbl_baseline.rect().topLeft())
        button_pos = panel.btn_edit_criteria.mapTo(
            panel, panel.btn_edit_criteria.rect().topLeft()
        )

        self.assertLessEqual(abs(label_pos.y() - button_pos.y()), _SAME_ROW_TOLERANCE_PX)
        self.assertGreater(button_pos.x(), label_pos.x())

    def test_codec_status_and_baseline_rows_align_with_setting_row_titles(self) -> None:
        """인코딩 카드의 코덱 상태 줄과 기준값 행 왼쪽 끝이 설정 행 제목과 같은지 검증"""
        capability = FfmpegCapability(
            "ffmpeg", "ffmpeg version 6.1", (6, 1),
            encoders=frozenset({"hevc_nvenc"}), usable=True,
        )
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(encode_codec="hevc_nvenc"),
            probe=_probe_returning(capability), trial=_trial_returning(),
        )
        self.addCleanup(panel.close)
        panel.resize(_NORMAL_PANEL_WIDTH, _PANEL_HEIGHT)
        panel.show()
        _APP.processEvents()
        panel.refresh_ffmpeg_status()
        _APP.processEvents()

        card = _ancestor_of_type(panel.rows[_CODEC_KEY], SettingsGroupCard)
        assert isinstance(card, SettingsGroupCard)
        title_left = panel.rows[_CODEC_KEY].lbl_title.mapTo(card, QPoint(0, 0)).x()
        self.assertFalse(panel.lbl_codec_status.isHidden())
        self.assertEqual(panel.lbl_codec_status.mapTo(card, QPoint(0, 0)).x(), title_left)
        self.assertEqual(panel.lbl_baseline.mapTo(card, QPoint(0, 0)).x(), title_left)

    def test_hidden_codec_status_does_not_leave_a_padded_gap(self) -> None:
        """표시할 코덱 상태 문구가 없으면 상태 줄 자체가 숨겨져 빈 여백을 남기지 않는지 검증"""
        panel = self._panel()

        self.assertTrue(panel.lbl_codec_status.isHidden())
        parent = panel.lbl_codec_status.parentWidget()
        assert parent is not None
        self.assertTrue(parent.isHidden())

    def test_status_badge_icons_follow_the_palette(self) -> None:
        """상태 배지 아이콘이 정상은 저장 증가 색, 오류는 위험 테두리 색으로 그려지는지 검증"""
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=_probe_returning(_usable((6, 1))), trial=_trial_returning(),
        )
        self.addCleanup(panel.close)
        # - 활성 팔레트는 OS 색상 모드를 따르므로 라이트 팔레트로 고정해 렌더링 색을 검사
        with mock.patch(
            "src.gui.settings.execution_sections.get_active_palette",
            return_value=LIGHT_PALETTE,
        ):
            panel.refresh_ffmpeg_status()

            ok_image = _icon_image(panel.btn_ffmpeg_status.icon())
            self.assertTrue(_contains_color(ok_image, LIGHT_PALETTE.fg_saved_pos))

        missing = FfmpegCapability("ffmpeg", "", None, usable=False, reason="찾을 수 없습니다")
        error_panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=_probe_returning(missing), trial=_trial_returning(),
        )
        self.addCleanup(error_panel.close)
        with mock.patch(
            "src.gui.settings.execution_sections.get_active_palette",
            return_value=LIGHT_PALETTE,
        ):
            error_panel.refresh_ffmpeg_status()
            error_image = _icon_image(error_panel.btn_ffmpeg_status.icon())
        self.assertTrue(_contains_color(error_image, LIGHT_PALETTE.action_danger_border))

    def test_auto_quality_card_has_help_anchor(self) -> None:
        """자동 품질 조절 카드가 내부 기준값 앵커 도움말 버튼을 가지는지 검증"""
        panel = self._panel()
        card = _ancestor_of_type(panel.rows["execution.protect_cq_delta_max"], SettingsGroupCard)
        assert isinstance(card, SettingsGroupCard)

        self.assertEqual(card.help_anchor, "internal-thresholds")
        self.assertIsNotNone(card.btn_help)

        anchors: list[str] = []
        card.help_requested.connect(anchors.append)
        assert card.btn_help is not None
        card.btn_help.click()
        self.assertEqual(anchors, ["internal-thresholds"])

    def test_precise_quality_mode_row_is_in_the_auto_quality_card(self) -> None:
        """품질값 정밀 결정 행이 자동 품질 조절 카드 안에 있고 선택지 세 개를 그대로 노출하는지 검증"""
        panel = self._panel()
        row = panel.rows[_PRECISE_MODE_KEY]
        card = _ancestor_of_type(row, SettingsGroupCard)
        self.assertIsInstance(card, SettingsGroupCard)
        combo = panel.combo_precise_mode
        self.assertEqual(
            [(combo.itemText(index), combo.itemData(index)) for index in range(combo.count())],
            list(PRECISE_QUALITY_MODE_CHOICES),
        )
        self.assertIn("화질 기준을 충족하는 가장 높은 품질값", row.desc)
        self.assertIn("키프레임 교정 영상은 어느 선택에서도 제외합니다", row.desc)
        selective = combo.findData(PRECISE_QUALITY_MODE_SELECTIVE)
        self.assertEqual(
            combo.itemData(selective, Qt.ItemDataRole.ToolTipRole),
            "정밀 결정의 효과가 큰 영상에만 적용합니다.",
        )

    def test_precise_time_budget_row_is_in_the_auto_quality_card(self) -> None:
        """정밀 결정 제한 시간 행이 자동 품질 조절 및 중단 기준 카드 안에서 값 왕복과 초기화를 지원하는지 검증"""
        panel = self._panel()
        row = panel.rows["execution.precise_tune_time_budget_sec"]
        card = _ancestor_of_type(row, SettingsGroupCard)
        self.assertIsInstance(card, SettingsGroupCard)
        assert isinstance(card, SettingsGroupCard)
        self.assertEqual(card.title_text, "자동 품질 조절 및 중단 기준")
        self.assertEqual(panel.spin_precise_time_budget.value(), 120.0)
        self.assertIn("영상 한 개의 품질값 정밀 결정에 사용하는 최대 시간입니다", row.desc)
        self.assertNotIn("기본값은", row.desc)
        self.assertNotIn("다시 잽니다", row.desc)

        cfg = _non_default_config()
        cfg.precise_tune_time_budget_sec = 180.0
        panel.load(cfg, _non_default_encode())
        self.assertEqual(panel.spin_precise_time_budget.value(), 180.0)
        self.assertEqual(panel.read().precise_tune_time_budget_sec, 180.0)

        row.reset_to_default()
        self.assertEqual(panel.spin_precise_time_budget.value(), 120.0)
        self.assertEqual(panel.read().precise_tune_time_budget_sec, 120.0)

    def test_priority_and_tag_name_are_in_the_advanced_section(self) -> None:
        """인코딩 우선순위, 태그 이름, FFmpeg 경로가 고급 설정 접이식 영역 안에 있고 같은 이름은 아닌지 검증"""
        panel = self._panel()

        for key in (
            "execution.process_priority",
            "execution.encode_tag_name",
            "execution.ffmpeg_path",
        ):
            with self.subTest(key=key):
                self.assertIsNotNone(_ancestor_of_type(panel.rows[key], CollapsibleSection))
        for key in ("execution.concurrent_jobs", "execution.name_conflict", "execution.batch_subdir"):
            with self.subTest(key=key):
                self.assertIsNone(_ancestor_of_type(panel.rows[key], CollapsibleSection))

    def test_result_card_rows_keep_the_planned_order(self) -> None:
        """결과 파일 카드 안에서 결과 처리, 폴더 이름, 배치별 하위 폴더, 같은 이름, 출력 형식, 지정 유지 순인지 검증"""
        panel = self._panel()
        card = _ancestor_of_type(panel.rows["execution.result_policy"], SettingsGroupCard)
        assert isinstance(card, SettingsGroupCard)
        self.assertEqual(card.title_text, "결과 파일")
        order: list[str] = []
        keys = (
            "execution.result_policy",
            "execution.archive_dirname",
            "execution.output_dirname",
            "execution.batch_subdir",
            "execution.name_conflict",
            "execution.container_policy",
            "execution.keep_encode_designation_separate",
        )
        for key in keys:
            row_card = _ancestor_of_type(panel.rows[key], SettingsGroupCard)
            self.assertIs(row_card, card, key)
            order.append(key)
        self.assertEqual(list(keys), order)
        # - 카드가 실제로 붙인 행 순서도 같은지 확인(경고 영역은 행 사이에 끼어 있음)
        positions = [card._rows.index(panel.rows[key]) for key in keys]
        self.assertEqual(positions, sorted(positions))

    def test_usable_ffmpeg_shows_version_on_the_status_badge(self) -> None:
        """사용 가능한 FFmpeg는 상태 배지에 확인한 버전과 VMAF 지원 여부를 보여 주는지 검증"""
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=_probe_returning(_usable((6, 1))), trial=_trial_returning(),
        )

        panel.refresh_ffmpeg_status()

        # - 배치 전에는 폭이 좁은 기본값이라 표시 문구가 말줄임되므로, 줄이기 전 문구로 확인
        self.assertEqual(panel.btn_ffmpeg_status.full_text, "사용 가능: FFmpeg (VMAF 미지원)")
        self.assertEqual(
            panel.btn_ffmpeg_status.accessibleName(),
            "FFmpeg 상태: 사용 가능: FFmpeg (VMAF 미지원)",
        )
        self.assertEqual(panel.btn_ffmpeg_status.property("statusKind"), "ok")
        self.assertFalse(panel.btn_ffmpeg_status.icon().isNull())

    def test_status_badge_tooltip_reports_the_executable_version_and_vmaf(self) -> None:
        """상태 배지 툴팁이 실행 파일 경로, 버전, VMAF 지원을 담는지 검증"""
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=_probe_returning(_usable((6, 1))), trial=_trial_returning(),
        )

        panel.refresh_ffmpeg_status()

        tooltip = panel.btn_ffmpeg_status.toolTip()
        self.assertIn("실행 파일: ffmpeg", tooltip)
        self.assertIn("버전: 6.1", tooltip)
        self.assertIn("VMAF 미지원", tooltip)

    def test_status_badge_elides_a_long_reason_within_a_narrow_panel(self) -> None:
        """좁은 폭에서 긴 사유를 가진 오류 배지가 카드 안으로 줄어들고, 전체 문구는 툴팁과 접근성 이름에 남는지 검증"""
        reason = "FFmpeg를 찾을 수 없습니다. 설정에서 경로를 지정하고 다시 확인하세요"
        missing = FfmpegCapability("ffmpeg", "", None, usable=False, reason=reason)
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=_probe_returning(missing), trial=_trial_returning(),
        )
        self.addCleanup(panel.close)
        panel.resize(_NARROW_PANEL_WIDTH, _PANEL_HEIGHT)
        panel.show()
        _APP.processEvents()
        panel.refresh_ffmpeg_status()
        _APP.processEvents()

        button = panel.btn_ffmpeg_status
        self.assertLessEqual(button.width(), panel.width())
        self.assertTrue(button.text().endswith("…"))
        self.assertIn(f"사용할 수 없음: {reason}", button.toolTip())
        self.assertEqual(button.accessibleName(), f"FFmpeg 상태: 사용할 수 없음: {reason}")

    def test_status_badge_keeps_the_ok_text_whole_at_a_normal_width(self) -> None:
        """보통 폭에서는 정상 배지 문구가 줄지 않고 그대로 보이는지 검증"""
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=_probe_returning(_usable((6, 1))), trial=_trial_returning(),
        )
        self.addCleanup(panel.close)
        panel.resize(_NORMAL_PANEL_WIDTH, _PANEL_HEIGHT)
        panel.show()
        _APP.processEvents()
        with mock.patch(
            "src.gui.settings.execution_sections.get_active_palette",
            return_value=LIGHT_PALETTE,
        ):
            panel.refresh_ffmpeg_status()
        _APP.processEvents()

        self.assertEqual(panel.btn_ffmpeg_status.text(), "사용 가능: FFmpeg (VMAF 미지원)")
        self.assertLessEqual(panel.btn_ffmpeg_status.width(), panel.width())

    def test_unusable_ffmpeg_shows_reason_and_expands_advanced(self) -> None:
        """사용할 수 없는 FFmpeg는 사유를 오류 상태로 보이고 고급 설정을 펼치는지 검증"""
        missing = FfmpegCapability(
            "ffmpeg", "", None, usable=False, reason="FFmpeg를 찾을 수 없습니다. 설정에서 경로를 지정하세요"
        )
        panel = ExecutionTabPanel(ExecutionConfig(), EncodeConfig(), probe=_probe_returning(missing), trial=_trial_returning())

        panel.refresh_ffmpeg_status()

        # - 배치 전에는 폭이 좁은 기본값이라 표시 문구가 말줄임되므로, 줄이기 전 문구로 확인
        self.assertEqual(
            panel.btn_ffmpeg_status.full_text,
            "사용할 수 없음: FFmpeg를 찾을 수 없습니다. 설정에서 경로를 지정하세요",
        )
        self.assertEqual(panel.btn_ffmpeg_status.property("statusKind"), "error")
        assert panel.section_advanced is not None
        self.assertTrue(panel.section_advanced.is_expanded())

    def test_status_badge_click_rechecks_and_expands_advanced(self) -> None:
        """상태 배지를 누르면 FFmpeg를 다시 확인하고 고급 설정을 펼치는지 검증"""
        calls: list[str] = []

        def recording(path: str) -> FfmpegCapability:
            calls.append(path)
            return _usable()

        panel = ExecutionTabPanel(ExecutionConfig(), EncodeConfig(), probe=recording, trial=_trial_returning())
        panel.btn_ffmpeg_status.click()

        self.assertEqual(calls, [""])
        assert panel.section_advanced is not None
        self.assertTrue(panel.section_advanced.is_expanded())

    def test_status_badge_shows_pending_text_until_the_probe_finishes(self) -> None:
        """배경 확인이 끝나기 전에는 중립 문구를 보이고, 결과가 오면 배지가 바뀌는지 검증"""
        pending: list[FfmpegProbeThread] = []
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=_probe_returning(_usable((6, 1))),
            trial=_trial_returning(), probe_spawn=pending.append,
        )
        self.addCleanup(panel.close)

        panel.refresh_ffmpeg_status()

        self.assertEqual(panel.btn_ffmpeg_status.full_text, "FFmpeg 상태 확인 중")
        self.assertEqual(panel.btn_ffmpeg_status.accessibleName(), "FFmpeg 상태 확인 중")
        self.assertEqual(panel.btn_ffmpeg_status.property("statusKind"), "")
        self.assertEqual(len(pending), 1)

        pending[0].run()

        self.assertEqual(panel.btn_ffmpeg_status.full_text, "사용 가능: FFmpeg (VMAF 미지원)")
        self.assertEqual(
            panel.btn_ffmpeg_status.accessibleName(),
            "FFmpeg 상태: 사용 가능: FFmpeg (VMAF 미지원)",
        )
        self.assertEqual(panel.btn_ffmpeg_status.property("statusKind"), "ok")

    def test_stale_path_probe_result_is_ignored(self) -> None:
        """확인 중 경로가 바뀌면 이전 경로의 결과를 버리고 새 경로 결과만 반영하는지 검증"""
        pending: list[FfmpegProbeThread] = []
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=_probe_returning(_usable((6, 1))),
            trial=_trial_returning(), probe_spawn=pending.append,
        )
        self.addCleanup(panel.close)

        panel.refresh_ffmpeg_status()
        panel.edit_ffmpeg.setText("tools/other_ffmpeg.exe")
        panel.refresh_ffmpeg_status()
        self.assertEqual(len(pending), 2)

        pending[0].run()
        self.assertEqual(panel.btn_ffmpeg_status.full_text, "FFmpeg 상태 확인 중")

        pending[1].run()
        self.assertEqual(panel.btn_ffmpeg_status.full_text, "사용 가능: FFmpeg (VMAF 미지원)")

    def test_clicking_the_badge_forces_a_new_probe_despite_the_cache(self) -> None:
        """확인 결과가 캐시에 있어도 배지를 누르면 다시 확인하는지 검증"""
        calls: list[str] = []

        def recording(path: str) -> FfmpegCapability:
            calls.append(path)
            return _usable()

        panel = ExecutionTabPanel(ExecutionConfig(), EncodeConfig(), probe=recording, trial=_trial_returning())
        self.addCleanup(panel.close)

        panel.refresh_ffmpeg_status()
        self.assertEqual(calls, [""])
        panel.refresh_ffmpeg_status()
        self.assertEqual(calls, [""])

        panel.btn_ffmpeg_status.click()

        self.assertEqual(calls, ["", ""])

    def test_panel_leaves_pending_state_when_the_probe_raises(self) -> None:
        """확인 함수가 예외를 던져도 상태 배지가 확인 중에 머물지 않고 사용 불가를 보이는지 검증"""

        def failing(_path: str) -> FfmpegCapability:
            raise ValueError("잘못된 경로")

        pending: list[FfmpegProbeThread] = []
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=failing,
            trial=_trial_returning(), probe_spawn=pending.append,
        )
        self.addCleanup(panel.close)

        panel.refresh_ffmpeg_status()
        self.assertEqual(panel.btn_ffmpeg_status.full_text, "FFmpeg 상태 확인 중")

        pending[0].run()

        self.assertEqual(panel.btn_ffmpeg_status.property("statusKind"), "error")
        self.assertIn("FFmpeg 상태를 확인하지 못했습니다", panel.btn_ffmpeg_status.full_text)

    def test_forced_recheck_keeps_the_filtered_codec_list_until_the_result_arrives(self) -> None:
        """같은 경로를 다시 확인하는 동안 이전 결과의 인코더 목록과 상태 문구를 유지하는지 검증"""
        capability = FfmpegCapability(
            "ffmpeg", "ffmpeg version 6.1", (6, 1), encoders=frozenset({"hevc_nvenc"}), usable=True,
        )
        pending: list[FfmpegProbeThread] = []
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=_probe_returning(capability),
            trial=_trial_returning(), probe_spawn=pending.append,
        )
        self.addCleanup(panel.close)
        panel.refresh_ffmpeg_status()
        pending[0].run()
        before = [panel.combo_encode_codec.itemData(i) for i in range(panel.combo_encode_codec.count())]
        self.assertEqual(before, ["hevc_nvenc"])

        panel.btn_ffmpeg_status.click()

        self.assertEqual(panel.btn_ffmpeg_status.full_text, "FFmpeg 상태 확인 중")
        self.assertEqual(
            [panel.combo_encode_codec.itemData(i) for i in range(panel.combo_encode_codec.count())],
            before,
        )
        self.assertEqual(panel.lbl_codec_status.text(), CODEC_AVAILABLE_TEXT)

    def test_changed_path_clears_the_previous_capability_while_checking(self) -> None:
        """경로가 바뀌면 이전 결과를 버려 새 경로를 확인하는 동안 목록을 전체로 되돌리는지 검증"""
        capability = FfmpegCapability(
            "ffmpeg", "ffmpeg version 6.1", (6, 1), encoders=frozenset({"hevc_nvenc"}), usable=True,
        )
        pending: list[FfmpegProbeThread] = []
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=_probe_returning(capability),
            trial=_trial_returning(), probe_spawn=pending.append,
        )
        self.addCleanup(panel.close)
        panel.refresh_ffmpeg_status()
        pending[0].run()

        panel.edit_ffmpeg.setText("tools/other_ffmpeg.exe")
        panel.refresh_ffmpeg_status()

        self.assertEqual(
            len([panel.combo_encode_codec.itemData(i) for i in range(panel.combo_encode_codec.count())]),
            len(ENCODE_CODEC_CHOICES),
        )
        self.assertEqual(panel.lbl_codec_status.text(), "")

    def test_cached_path_applies_without_spawning_a_probe(self) -> None:
        """같은 경로를 이미 확인했으면 배경 확인을 다시 시작하지 않고 바로 적용하는지 검증"""
        calls: list[str] = []

        def recording(path: str) -> FfmpegCapability:
            calls.append(path)
            return _usable()

        first_spawns: list[FfmpegProbeThread] = []
        first = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=recording, trial=_trial_returning(),
            probe_spawn=first_spawns.append,
        )
        self.addCleanup(first.close)
        first.refresh_ffmpeg_status()
        self.assertEqual(len(first_spawns), 1)
        first_spawns[0].run()

        second_spawns: list[FfmpegProbeThread] = []
        second = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(), probe=recording, trial=_trial_returning(),
            probe_spawn=second_spawns.append,
        )
        self.addCleanup(second.close)
        second.refresh_ffmpeg_status()

        self.assertEqual(second_spawns, [])
        self.assertEqual(second.btn_ffmpeg_status.full_text, "사용 가능: FFmpeg (VMAF 미지원)")

    def test_codec_status_follows_the_encoder_list_and_the_trial_result(self) -> None:
        """목표 인코딩 방식이 목록에 있고 시험에 성공하면 사용 가능을 보여 주는지 검증"""
        capability = FfmpegCapability(
            "ffmpeg", "ffmpeg version 6.1", (6, 1),
            encoders=frozenset({"hevc_nvenc", "libx264"}), usable=True,
        )
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(encode_codec="hevc_nvenc"),
            probe=_probe_returning(capability), trial=_trial_returning(),
        )

        panel.refresh_ffmpeg_status()
        self.assertEqual(panel.lbl_codec_status.text(), CODEC_AVAILABLE_TEXT)
        self.assertFalse(panel.lbl_codec_status.isHidden())

        panel.combo_encode_codec.setCurrentIndex(panel.combo_encode_codec.findData("libx264"))
        self.assertEqual(panel.lbl_codec_status.text(), CODEC_AVAILABLE_TEXT)

    def test_saved_encoder_missing_from_the_listing_stays_selected_with_reason(self) -> None:
        """저장된 선택이 FFmpeg 목록에 없으면 선택지에 남겨 두고 목록 사유를 오류 스타일로 보여 주는지 검증"""
        capability = FfmpegCapability(
            "ffmpeg", "ffmpeg version 6.1", (6, 1), encoders=frozenset({"hevc_nvenc"}), usable=True,
        )
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(encode_codec="libx265"),
            probe=_probe_returning(capability), trial=_trial_returning(),
        )

        panel.refresh_ffmpeg_status()

        self.assertEqual(panel.combo_encode_codec.currentData(), "libx265")
        self.assertEqual(panel.lbl_codec_status.text(), f"{CODEC_UNAVAILABLE_PREFIX}{NOT_LISTED_REASON}")
        self.assertEqual(panel.lbl_codec_status.objectName(), "ErrorHintLabel")

    def test_av1_choices_appear_when_the_trial_passes_and_default_hevc_stays(self) -> None:
        """시험을 통과한 AV1 두 인코더가 선택지에 나타나고 기본 선택은 HEVC로 남는지 검증"""
        names = frozenset(name for _, name in ENCODE_CODEC_CHOICES)
        capability = FfmpegCapability(
            "ffmpeg", "ffmpeg version 6.1", (6, 1), encoders=names, usable=True,
        )
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(),
            probe=_probe_returning(capability), trial=_trial_returning(),
        )

        panel.refresh_ffmpeg_status()

        data = [panel.combo_encode_codec.itemData(i) for i in range(panel.combo_encode_codec.count())]
        self.assertIn("av1_nvenc", data)
        self.assertIn("libsvtav1", data)
        self.assertEqual(panel.combo_encode_codec.currentData(), "hevc_nvenc")
        self.assertEqual(panel.lbl_codec_status.text(), CODEC_AVAILABLE_TEXT)

    def test_encoder_that_fails_the_trial_is_hidden_from_choices(self) -> None:
        """시험에 실패한 인코더는 목록에 있어도 선택지에서 빠지고 성공한 인코더는 남는지 검증"""
        names = frozenset(name for _, name in ENCODE_CODEC_CHOICES)

        def runner(command: list[str], _timeout: float) -> int:
            encoder = command[command.index("-c:v") + 1]
            return 1 if encoder == "av1_nvenc" else 0

        capability = FfmpegCapability(
            "ffmpeg", "ffmpeg version 6.1", (6, 1), encoders=names, usable=True,
        )
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(),
            probe=_probe_returning(capability),
            trial=EncoderTrialCache(runner=runner, spawn=_run_now),
        )

        panel.refresh_ffmpeg_status()

        data = [panel.combo_encode_codec.itemData(i) for i in range(panel.combo_encode_codec.count())]
        self.assertNotIn("av1_nvenc", data)
        self.assertIn("libsvtav1", data)
        self.assertEqual(panel.combo_encode_codec.currentData(), "hevc_nvenc")

    def test_trial_failure_shows_its_reason_in_error_style(self) -> None:
        """시험 인코딩에 실패한 목표 인코딩 방식은 시험 실패 사유를 오류 스타일로 보여 주는지 검증"""
        capability = FfmpegCapability(
            "ffmpeg", "ffmpeg version 6.1", (6, 1), encoders=frozenset({"hevc_nvenc"}), usable=True,
        )
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(encode_codec="hevc_nvenc"),
            probe=_probe_returning(capability), trial=_trial_returning(returncode=1),
        )

        panel.refresh_ffmpeg_status()

        self.assertEqual(panel.lbl_codec_status.text(), f"{CODEC_UNAVAILABLE_PREFIX}{TRIAL_FAILED_REASON}")
        self.assertEqual(panel.lbl_codec_status.objectName(), "ErrorHintLabel")

    def test_pending_trial_shows_checking_and_updates_when_it_finishes(self) -> None:
        """시험이 끝나기 전에는 확인 중을 보이고, 끝나면 주기 확인으로 결과가 바뀌는지 검증"""
        capability = FfmpegCapability(
            "ffmpeg", "ffmpeg version 6.1", (6, 1), encoders=frozenset({"hevc_nvenc"}), usable=True,
        )
        pending_tasks: list[Callable[[], None]] = []
        trial = EncoderTrialCache(runner=lambda _command, _timeout: 0, spawn=pending_tasks.append)
        panel = ExecutionTabPanel(
            ExecutionConfig(), EncodeConfig(encode_codec="hevc_nvenc"),
            probe=_probe_returning(capability), trial=trial,
        )

        panel.refresh_ffmpeg_status()
        self.assertEqual(panel.lbl_codec_status.text(), CODEC_CHECKING_TEXT)
        self.assertFalse(panel.lbl_codec_status.isHidden())

        for task in pending_tasks:
            task()

        self.assertTrue(_wait_for(lambda: panel.lbl_codec_status.text() == CODEC_AVAILABLE_TEXT))

    def test_unusable_ffmpeg_gives_its_reason_to_the_codec_status(self) -> None:
        """FFmpeg를 쓸 수 없으면 목표 인코딩 방식 줄에도 FFmpeg 사유를 오류 스타일로 보여 주는지 검증"""
        missing = FfmpegCapability(
            "ffmpeg", "", None, usable=False, reason="FFmpeg를 찾을 수 없습니다. 설정에서 경로를 지정하세요"
        )
        panel = ExecutionTabPanel(ExecutionConfig(), EncodeConfig(), probe=_probe_returning(missing), trial=_trial_returning())

        panel.refresh_ffmpeg_status()

        self.assertEqual(
            panel.lbl_codec_status.text(),
            f"{CODEC_UNAVAILABLE_PREFIX}FFmpeg를 찾을 수 없습니다. 설정에서 경로를 지정하세요",
        )
        self.assertEqual(panel.lbl_codec_status.objectName(), "ErrorHintLabel")

    def test_speed_value_and_recommend_button_share_one_line(self) -> None:
        """기준 인코딩 배속 값과 시스템 추천 버튼이 한 가로 줄에 있고, 버튼은 아이콘만 두되 접근성 이름과 툴팁을 가지는지 검증"""
        panel = self._panel()
        spin = panel.spin_encode_speed
        button = panel.btn_detect_encode_speed
        row_box = button.parentWidget()
        assert row_box is not None
        self.assertIs(spin.parentWidget(), row_box)
        self.assertIsInstance(row_box.layout(), QHBoxLayout)
        self.assertEqual(button.text(), "")
        self.assertEqual(button.accessibleName(), "시스템 자동 감지")
        self.assertEqual(button.toolTip(), TOOLTIP_SPEED_DETECT)

    def test_advanced_cards_group_paths_auto_stop_and_run_details(self) -> None:
        """고급 설정 안 카드가 FFmpeg 경로, 자동 품질 조절, 실행 세부 순으로 놓이는지 검증"""
        panel = self._panel()
        titles: list[str] = []
        for key in (
            "execution.ffmpeg_path",
            "execution.protect_cq_delta_max",
            "execution.process_priority",
        ):
            card = _ancestor_of_type(panel.rows[key], SettingsGroupCard)
            assert isinstance(card, SettingsGroupCard)
            titles.append(card.title_text)

        self.assertEqual(
            titles,
            ["FFmpeg / FFprobe 경로", "자동 품질 조절 및 중단 기준", "실행 및 파일 세부"],
        )

    def test_ffmpeg_is_checked_only_when_the_tab_is_shown(self) -> None:
        """탭을 보이기 전에는 FFmpeg를 실행하지 않고, 보이는 순간 한 번 확인하는지 검증"""
        calls: list[str] = []

        def recording(path: str) -> FfmpegCapability:
            calls.append(path)
            return _usable()

        panel = ExecutionTabPanel(_non_default_config(), _non_default_encode(), probe=recording, trial=_trial_returning())
        self.assertEqual(calls, [])

        panel.show()

        self.assertEqual(calls, ["tools/ffmpeg.exe"])

    def test_editing_the_ffmpeg_path_rechecks_only_when_the_tab_is_visible(self) -> None:
        """FFmpeg 경로 편집이 끝났을 때 탭이 보이면 새 경로로 다시 확인하고, 숨겨진 상태면 확인하지 않는지 검증"""
        calls: list[str] = []

        def recording(path: str) -> FfmpegCapability:
            calls.append(path)
            return _usable()

        panel = ExecutionTabPanel(ExecutionConfig(), EncodeConfig(), probe=recording, trial=_trial_returning())
        panel.edit_ffmpeg.setText("tools/other_ffmpeg.exe")
        panel.edit_ffmpeg.editingFinished.emit()
        self.assertEqual(calls, [])

        panel.show()
        self.assertEqual(calls, ["tools/other_ffmpeg.exe"])
        panel.edit_ffmpeg.setText("tools/newer_ffmpeg.exe")
        panel.edit_ffmpeg.editingFinished.emit()

        self.assertEqual(calls, ["tools/other_ffmpeg.exe", "tools/newer_ffmpeg.exe"])

    def test_invalid_tag_name_is_not_saved_and_keeps_the_last_valid_name(self) -> None:
        """검증에 실패한 태그 이름은 저장 대상에 넣지 않고 오류를 보이며, 정상 이름은 공백을 뗀 뒤 반영하는지 검증"""
        emitted: list[bool] = []
        panel = self._panel()
        panel.changed.connect(lambda: emitted.append(True))

        panel.edit_tag_name.setText("bad;name")
        panel.edit_tag_name.editingFinished.emit()

        self.assertEqual(emitted, [])
        self.assertFalse(panel.lbl_tag_error.isHidden())
        self.assertEqual(panel.read().encode_tag_name, ExecutionConfig().encode_tag_name)

        panel.edit_tag_name.setText("  ok_tag  ")
        panel.edit_tag_name.editingFinished.emit()

        self.assertTrue(panel.lbl_tag_error.isHidden())
        self.assertEqual(panel.read().encode_tag_name, "ok_tag")
        self.assertEqual(emitted, [True])


def _ancestor_of_type(widget: object, cls: type) -> object | None:
    """위젯의 부모 사슬에서 지정한 클래스의 첫 조상을 찾음"""
    parent = getattr(widget, "parentWidget", lambda: None)()
    while parent is not None:
        if isinstance(parent, cls):
            return parent
        parent = parent.parentWidget()
    return None


class ExecutionSettingsDialogTests(GuiSettingsTestCase):
    """설정 대화상자 안의 인코딩 탭 등록, 자동 저장, 목표 인코딩 방식 저장, 전체 초기화 동작을 검증"""

    def setUp(self) -> None:
        """추천 배속은 실제 시스템을 조회하지 않도록 고정 함수로 바꿈"""
        patcher = mock.patch(_RECOMMEND_TARGET, side_effect=_fake_recommend)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_execution_page_and_tab_registration(self) -> None:
        """인코딩 범주가 판별 기준 뒤, 단축키 앞에 놓이고 범주 이름이 유지되는지 검증"""
        dialog, _root, _state_path = self._isolated_dialog()

        titles = [dialog.tab_widget.tabText(i) for i in range(dialog.tab_widget.count())]

        self.assertEqual(
            titles,
            ["일반", "해상도 및 분석", "판별 기준", _TAB_TITLE, "단축키", "전체 결과"],
        )
        self.assertEqual(dialog.tab_widget.tabText(dialog.TAB_EXECUTION), _TAB_TITLE)
        self.assertEqual(dialog.tab_widget.tabText(dialog.TAB_SHORTCUTS), "단축키")

    def test_execution_tab_index_is_remembered(self) -> None:
        """인코딩 탭 번호가 탭 기억 정규화를 통과해 다음에 같은 탭으로 열리는지 검증"""
        dialog, _root, _state_path = self._isolated_dialog()

        self.assertEqual(dialog.normalize_tab_index(dialog.TAB_EXECUTION), dialog.TAB_EXECUTION)
        dialog.set_active_tab(dialog.TAB_EXECUTION)
        self.assertEqual(dialog.tab_widget.currentIndex(), dialog.TAB_EXECUTION)
        self.assertEqual(dialog._app_state.ui.layout.settings_tab, dialog.TAB_EXECUTION)

    def test_changing_an_execution_row_is_saved_to_the_state_file(self) -> None:
        """인코딩 탭의 값을 바꾸면 설정 파일에 바로 저장되는지 검증"""
        dialog, _root, state_path = self._isolated_dialog()
        combo = dialog.execution_panel.combo_result_policy

        combo.setCurrentIndex(combo.findData(RESULT_POLICY_REPLACE))

        saved = self._read_saved(state_path)
        self.assertEqual(saved["execution"]["result_policy"], RESULT_POLICY_REPLACE)

    def test_changing_the_codec_is_saved_with_the_recommended_speed(self) -> None:
        """목표 인코딩 방식 변경이 인코딩 설정 키로 저장되고 추천 배속과 함께 기록되는지 검증"""
        dialog, _root, state_path = self._isolated_dialog()
        panel = dialog.execution_panel

        panel.combo_encode_codec.setCurrentIndex(panel.combo_encode_codec.findData("libx264"))

        saved = self._read_saved(state_path)
        encode = saved["analysis"]["encode"]
        self.assertEqual(encode["encode_codec"], "libx264")
        self.assertAlmostEqual(encode["encode_speed_factor"], 1.9)

    def test_reset_defaults_restores_execution_and_encode_values(self) -> None:
        """전체 초기화가 인코딩 탭의 실행 값과 목표 인코딩 방식, 배속까지 기본값으로 되돌리는지 검증"""
        dialog, _root, _state_path = self._isolated_dialog()
        dialog.execution_panel.spin_concurrent.setValue(3)
        dialog.execution_panel.combo_encode_codec.setCurrentIndex(
            dialog.execution_panel.combo_encode_codec.findData("libx264")
        )
        self.assertEqual(dialog.execution_panel.read().concurrent_jobs, 3)

        with mock.patch.object(dialog_module.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as ask:
            dialog._on_reset_defaults_clicked()

        self.assertIn("인코딩 설정", ask.call_args.args[2])
        self.assertEqual(dialog.execution_panel.read(), ExecutionConfig())
        self.assertEqual(dialog.execution_panel.encode_values()["encode_codec"], EncodeConfig().encode_codec)


if __name__ == "__main__":
    unittest.main(verbosity=2)

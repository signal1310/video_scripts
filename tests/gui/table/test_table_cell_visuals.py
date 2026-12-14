"""표 셀 표시 도우미의 배지, 글자색, 아이콘, 글꼴, 배경, 띠, 툴팁 해석 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QColor, QFont, QIcon
from PyQt6.QtWidgets import QApplication

from src.core.analysis.frame_analysis_runner import FrameAnalysisResult
from src.core.analysis.frame_crop_region import ActiveRegion
from src.core.config import ClassifierConfig
from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.encode.encode_state import EncodeState
from src.core.encoder_specs import get_encode_codec_label
from src.core.models import VideoEvaluation
from src.core.workspace_paths import resolve_source_filepath
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.table.frame_analysis_cells import FrameAnalysisCells
from src.gui.table.frame_analysis_columns import FrameAnalysisResults
from src.gui.table.table_cell_visuals import TableCellColumns, TableCellVisuals
from src.gui.table.table_column_formats import BADGE_BY_ZONE
from src.gui.table.table_columns import COL_DEF_MAP
from src.gui.table.table_encode_labels import EncodeStateLabels
from src.gui.table.table_model import VideoTableModel
from src.gui.table.table_tooltips import format_output_res_tooltip, format_row_tooltip
from tests._factories import make_eval, make_video

_APP = QApplication.instance() or QApplication([])
_ROOT: str = os.path.join("work", "root")
_ICON_PX: int = 12


def _result(has_black_bars: bool = True) -> FrameAnalysisResult:
    """활성 화면 결과 한 건을 만듦"""
    return FrameAnalysisResult(
        active_region=ActiveRegion(1920, 1080, 0, 0, has_black_bars),
        metric_used="ssim",
        vmaf_model="vmaf_v0.6.1",
        tier_scores=(),
        candidate_tier="720p",
        valid_segment_count=5,
        total_segment_count=5,
        unmeasurable=False,
        is_vr_protected=False,
    )


class TableCellVisualsTests(unittest.TestCase):
    """셀 표시 도우미가 팔레트와 상태를 그대로 반영하고 캐시를 재사용하는지 검증"""

    def setUp(self) -> None:
        self.palette_box = [LIGHT_PALETTE]
        self.crop_enabled = True
        self.config = ClassifierConfig()
        self.ev: VideoEvaluation = make_eval(make_video(filename="a.mp4"))
        self.frame_view = FrameAnalysisResults()
        self.cells = FrameAnalysisCells(
            self.frame_view,
            crop_enabled=lambda: self.crop_enabled,
            name_column=VideoTableModel.COL_NAME,
            active_frame_column=VideoTableModel.COL_ACTIVE_FRAME,
        )
        self.labels = EncodeStateLabels()
        self.labels.reset([self.ev], _ROOT)
        self.book = EncodeBatchBook()
        self.path = resolve_source_filepath(_ROOT, "a.mp4")
        self.visuals = TableCellVisuals(
            frame_view=self.frame_view,
            cells=self.cells,
            encode_labels=self.labels,
            planned=lambda ev: None,
            palette=lambda: self.palette_box[0],
            columns=TableCellColumns(
                name=VideoTableModel.COL_NAME,
                active_frame=VideoTableModel.COL_ACTIVE_FRAME,
                encode_state=VideoTableModel.COL_ENCODE_STATE,
                output_res=VideoTableModel.COL_OUTPUT_RES,
                action=VideoTableModel.COL_ACTION,
                ffmpeg_args=VideoTableModel.COL_FFMPEG_ARGS,
            ),
        )

    def _apply_review(self, *, vary: bool = False) -> None:
        self.frame_view.set_results({"a.mp4": _result()})
        self.frame_view.set_review_flagged(["a.mp4"])
        if vary:
            self.frame_view.set_vary_flagged(["a.mp4"])

    def _attach_book(self, state: EncodeState | None = None) -> None:
        """배치 저장소를 연결하고 필요하면 항목 상태를 바꾼 뒤 표기 캐시를 비움"""
        self.book.start([self.path])
        self.labels.attach_book(self.book, [self.ev])
        if state is not None:
            self._set_state(state)

    def _set_state(self, state: EncodeState) -> None:
        """항목 상태를 바꾸고 표기 캐시를 비워 새 상태가 즉시 보이게 함"""
        self.book.apply(self.path, state, "")
        self.labels.clear()

    def _icon_colors(self, icon: QIcon) -> set[str]:
        image = icon.pixmap(_ICON_PX, _ICON_PX).toImage()
        return {
            image.pixelColor(x, y).name().lower()
            for x in range(image.width())
            for y in range(image.height())
            if image.pixelColor(x, y).alpha() == 255
        }

    def test_badge_uses_encode_state_label_and_column_badge(self) -> None:
        """인코딩 상태 열은 상태 배지를, 열 정의가 있는 열은 그 배지를 돌려주는지 검증"""
        self._attach_book(EncodeState.DONE)
        self.assertEqual(
            self.visuals.badge(self.ev, VideoTableModel.COL_ENCODE_STATE),
            LIGHT_PALETTE.badge_pass,
        )
        zone_col = VideoTableModel.COL_ZONE
        self.assertEqual(
            self.visuals.badge(self.ev, zone_col),
            BADGE_BY_ZONE[self.ev.quality_zone](LIGHT_PALETTE),
        )
        self.assertIsNone(self.visuals.badge(self.ev, VideoTableModel.COL_WIDTH))

    def test_foreground_is_cached_and_follows_the_palette(self) -> None:
        """대기 표기 글자색이 캐시되고 테마를 바꾸면 새 팔레트 색으로 바뀌는지 검증"""
        self._attach_book(EncodeState.PENDING)
        col = VideoTableModel.COL_ENCODE_STATE
        first = self.visuals.foreground(self.ev, col, crop_enabled=True)
        second = self.visuals.foreground(self.ev, col, crop_enabled=True)
        assert isinstance(first, QColor) and isinstance(second, QColor)
        self.assertEqual(first.name(), QColor(LIGHT_PALETTE.text_muted).name())
        self.assertIs(first, second)
        self.palette_box[0] = DARK_PALETTE
        dark = self.visuals.foreground(self.ev, col, crop_enabled=True)
        assert isinstance(dark, QColor)
        self.assertEqual(dark.name(), QColor(DARK_PALETTE.text_muted).name())

    def test_foreground_is_none_for_labels_without_a_color(self) -> None:
        """색이 없는 진행 중 표기는 글자색을 정하지 않는지 검증"""
        self._attach_book(EncodeState.RUNNING)
        self.assertIsNone(
            self.visuals.foreground(
                self.ev, VideoTableModel.COL_ENCODE_STATE, crop_enabled=True
            )
        )

    def test_decoration_caches_the_done_check_icon(self) -> None:
        """완료 표기의 체크 아이콘이 같은 객체로 재사용되고 배지 글자색으로 그려지는지 검증"""
        self._attach_book(EncodeState.DONE)
        col = VideoTableModel.COL_ENCODE_STATE
        icon = self.visuals.decoration(self.ev, col)
        assert isinstance(icon, QIcon)
        self.assertIs(icon, self.visuals.decoration(self.ev, col))
        self.assertIn(LIGHT_PALETTE.badge_pass[1].lower(), self._icon_colors(icon))
        self._set_state(EncodeState.PENDING)
        self.assertIsNone(self.visuals.decoration(self.ev, col))

    def test_review_and_vary_flags_stack_into_one_icon(self) -> None:
        """여백 확인과 구간별 차이가 함께면 겹친 아이콘 하나를 캐시하고 폭을 알리는지 검증"""
        self._apply_review(vary=True)
        col = VideoTableModel.COL_ACTIVE_FRAME
        stacked = self.visuals.decoration(self.ev, col)
        assert isinstance(stacked, QIcon)
        self.assertIs(stacked, self.visuals.decoration(self.ev, col))
        self.assertEqual(self.visuals.icon_width(self.ev, col), _ICON_PX * 2)
        self.assertIsNone(self.visuals.icon_width(self.ev, VideoTableModel.COL_NAME))

    def test_font_uses_strikeout_and_column_font_kinds(self) -> None:
        """취소선 글꼴과 열 글꼴이 캐시되고, 알 수 없는 열은 글꼴이 없는지 검증"""
        self._apply_review()
        strike = self.visuals.font(
            self.ev, VideoTableModel.COL_ACTIVE_FRAME, crop_enabled=False
        )
        assert isinstance(strike, QFont)
        self.assertTrue(strike.strikeOut())
        self.assertIs(
            strike,
            self.visuals.font(self.ev, VideoTableModel.COL_ACTIVE_FRAME, crop_enabled=False),
        )
        width_font = self.visuals.font(
            self.ev, VideoTableModel.COL_WIDTH, crop_enabled=True
        )
        assert isinstance(width_font, QFont)
        self.assertIs(
            width_font, self.visuals.font(self.ev, VideoTableModel.COL_WIDTH, crop_enabled=True)
        )
        self.assertIsNone(self.visuals.font(self.ev, 99, crop_enabled=True))

    def test_column_font_varies_for_value_font_columns_only(self) -> None:
        """값에 따라 글꼴이 바뀌는 열만 True인지 검증"""
        self.assertTrue(self.visuals.column_font_varies(VideoTableModel.COL_ACTIVE_FRAME))
        self.assertTrue(self.visuals.column_font_varies(VideoTableModel.COL_SAVED_SIZE))
        self.assertFalse(self.visuals.column_font_varies(VideoTableModel.COL_WIDTH))
        self.assertFalse(self.visuals.column_font_varies(99))

    def test_background_and_accent_come_from_flags_and_row_tone(self) -> None:
        """플래그 배경과 인코딩 진행 행 강조가 각각의 색으로 나오는지 검증"""
        self._apply_review()
        active = VideoTableModel.COL_ACTIVE_FRAME
        background = self.visuals.background(self.ev, active)
        assert isinstance(background, QColor)
        self.assertEqual(background.name(), QColor(LIGHT_PALETTE.badge_pending[0]).name())
        self.assertIs(background, self.visuals.background(self.ev, active))
        self._attach_book(EncodeState.RUNNING)
        tone_bg = self.visuals.background(self.ev, VideoTableModel.COL_NAME)
        accent = self.visuals.accent(self.ev)
        assert isinstance(tone_bg, QColor) and isinstance(accent, QColor)
        self.assertEqual(tone_bg.name(), QColor(LIGHT_PALETTE.row_running_bg).name())
        self.assertEqual(accent.name(), QColor(LIGHT_PALETTE.row_running_accent).name())
        self._set_state(EncodeState.DONE)
        self.assertIsNone(self.visuals.accent(self.ev))

    def test_tooltips_cover_row_state_and_column_cells(self) -> None:
        """이름, 인코딩 상태, 예정 명령, 출력 해상도, 권장 처리 셀 툴팁이 같은 문구인지 검증"""
        name_tip = self.visuals.tooltip(
            self.ev,
            VideoTableModel.COL_NAME,
            config=self.config,
            root_dir=_ROOT,
            crop_enabled=True,
        )
        self.assertEqual(
            name_tip,
            format_row_tooltip(
                self.ev, _ROOT, get_encode_codec_label(self.config.encode.encode_codec)
            ),
        )
        self.assertEqual(
            self.visuals.tooltip(
                self.ev,
                VideoTableModel.COL_ENCODE_STATE,
                config=self.config,
                root_dir=_ROOT,
                crop_enabled=True,
            ),
            "이번 인코딩 대상입니다. 인코딩을 시작하면 진행 상태를 보여 줍니다.",
        )
        args_col = VideoTableModel.COL_FFMPEG_ARGS
        self.assertEqual(
            self.visuals.tooltip(
                self.ev, args_col, config=self.config, root_dir=_ROOT, crop_enabled=True
            ),
            COL_DEF_MAP[args_col].tooltip_factory(self.config),
        )
        self.assertEqual(
            self.visuals.tooltip(
                self.ev,
                VideoTableModel.COL_OUTPUT_RES,
                config=self.config,
                root_dir=_ROOT,
                crop_enabled=True,
            ),
            format_output_res_tooltip(self.ev, self.config),
        )
        action_col = VideoTableModel.COL_ACTION
        action_tip = COL_DEF_MAP[action_col].cell_tooltip
        assert action_tip is not None
        self.assertEqual(
            self.visuals.tooltip(
                self.ev, action_col, config=self.config, root_dir=_ROOT, crop_enabled=True
            ),
            action_tip(self.ev),
        )

    def test_tooltips_include_flag_notices_for_flagged_rows(self) -> None:
        """여백 확인과 구간별 차이 안내가 붙고, 화질 분석 열은 결과 툴팁을 따르는지 검증"""
        self._apply_review(vary=True)
        active = VideoTableModel.COL_ACTIVE_FRAME
        tip = self.visuals.tooltip(
            self.ev, active, config=self.config, root_dir=_ROOT, crop_enabled=True
        )
        assert tip is not None
        self.assertIn("여백", tip)
        metric_col = VideoTableModel.COL_QUALITY_METRIC
        self.assertEqual(
            self.visuals.tooltip(
                self.ev, metric_col, config=self.config, root_dir=_ROOT, crop_enabled=True
            ),
            self.frame_view.tooltip("a.mp4", metric_col),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

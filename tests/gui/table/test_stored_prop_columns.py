"""저장된 VideoProps 속성으로 채우는 다섯 표 열의 표시, 필터, 정렬, 툴팁과 프리셋 숨김을 검증"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from src.core.messages import COLUMN_LABELS, ColumnId
from src.core.models import VideoProps
from src.gui.constants import (
    PRESET_ALL,
    PRESET_DEFAULT,
    PRESET_ENCODE,
    PRESET_QUALITY,
    PRESET_SPECS,
    PRESET_STRUCTURE,
)
from src.gui.table.column_filters import ColumnDataType
from src.gui.table.column_presets import (
    PRESET_VISIBLE_ORDERS,
    apply_preset_default,
    hidden_columns_for_preset,
)
from src.gui.table.column_sizing import DEFAULT_COL_ORDER, DEFAULT_HIDDEN_COLS
from src.gui.table.numeric_buckets import NumericBucketKind
from src.gui.table.table_column_formats import BOOL_FILTER_LABELS
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from tests._factories import make_eval, make_video

_APP = QApplication.instance() or QApplication([])
_ROOT = "C:/work"
_DISPLAY = int(Qt.ItemDataRole.DisplayRole)
_TOOLTIP = int(Qt.ItemDataRole.ToolTipRole)
_NEW_COLS = (
    VideoTableModel.COL_AUDIO_BITRATE,
    VideoTableModel.COL_AUDIO_SHARE,
    VideoTableModel.COL_TEN_BIT,
    VideoTableModel.COL_HDR,
    VideoTableModel.COL_ENCODE_TAG,
)


def _model_for(*videos: VideoProps) -> VideoTableModel:
    """지정한 VideoProps로 만든 평가 행을 담은 표 모델"""
    evaluations = [make_eval(video) for video in videos]
    model = VideoTableModel()
    model.set_data_source(evaluations, root_dir=_ROOT)
    return model


def _cell(model: VideoTableModel, row: int, col: int, role: int = _DISPLAY) -> object:
    return model.data(model.index(row, col), role)


def _sorted_names(
    model: VideoTableModel, col: int, order: Qt.SortOrder
) -> list[str]:
    """열 하나로 정렬한 뒤 표시 순서의 파일명 목록"""
    model.set_sort_stack([(col, order)])
    return [str(_cell(model, row, VideoTableModel.COL_NAME)) for row in range(model.rowCount())]


class StoredPropColumnContractTests(unittest.TestCase):
    """새 열의 이름, 스펙, 프리셋 표시와 기본 순서를 검증"""

    def test_labels_and_column_ids_match_the_approved_wording(self) -> None:
        self.assertEqual(COLUMN_LABELS[ColumnId.AUDIO_BITRATE].full, "오디오 비트레이트")
        self.assertEqual(COLUMN_LABELS[ColumnId.AUDIO_BITRATE].short, "오디오 BR")
        self.assertEqual(COLUMN_LABELS[ColumnId.AUDIO_SHARE].full, "오디오 비율")
        self.assertEqual(COLUMN_LABELS[ColumnId.AUDIO_SHARE].short, "오디오 %")
        self.assertEqual(COLUMN_LABELS[ColumnId.TEN_BIT].full, "10비트")
        self.assertEqual(COLUMN_LABELS[ColumnId.TEN_BIT].short, "10비트")
        self.assertEqual(COLUMN_LABELS[ColumnId.HDR].full, "HDR")
        self.assertEqual(COLUMN_LABELS[ColumnId.HDR].short, "HDR")
        self.assertEqual(COLUMN_LABELS[ColumnId.ENCODE_TAG].full, "인코딩 태그")
        self.assertEqual(COLUMN_LABELS[ColumnId.ENCODE_TAG].short, "태그")
        for col in _NEW_COLS:
            self.assertIn(col, DEFAULT_COL_ORDER)

    def test_filter_specs_follow_existing_numeric_text_and_boolean_types(self) -> None:
        bitrate = VideoTableModel.get_column_spec(VideoTableModel.COL_AUDIO_BITRATE)
        self.assertIs(bitrate.data_type, ColumnDataType.NUMBER)
        self.assertEqual(bitrate.unit, "kbps")
        self.assertIs(bitrate.bucket_kind, NumericBucketKind.BITRATE)
        share = VideoTableModel.get_column_spec(VideoTableModel.COL_AUDIO_SHARE)
        self.assertIs(share.data_type, ColumnDataType.NUMBER)
        self.assertEqual(share.unit, "%")
        self.assertIs(share.bucket_kind, NumericBucketKind.NONE)
        for col in (VideoTableModel.COL_TEN_BIT, VideoTableModel.COL_HDR):
            with self.subTest(col=col):
                spec = VideoTableModel.get_column_spec(col)
                self.assertIs(spec.data_type, ColumnDataType.ENUM)
                self.assertEqual(spec.preset_values, BOOL_FILTER_LABELS)
        tag = VideoTableModel.get_column_spec(VideoTableModel.COL_ENCODE_TAG)
        self.assertIs(tag.data_type, ColumnDataType.TEXT)

    def test_new_columns_follow_their_preset_visibility_and_specs_order(self) -> None:
        specs_additions = (
            VideoTableModel.COL_AUDIO_BITRATE,
            VideoTableModel.COL_TEN_BIT,
            VideoTableModel.COL_HDR,
        )
        for col in _NEW_COLS:
            with self.subTest(col=col):
                self.assertIn(col, DEFAULT_HIDDEN_COLS)
                self.assertIn(col, PRESET_VISIBLE_ORDERS[PRESET_ALL])
                self.assertIn(col, PRESET_VISIBLE_ORDERS[PRESET_STRUCTURE])
                for preset_key in (PRESET_DEFAULT, PRESET_QUALITY):
                    self.assertIn(col, hidden_columns_for_preset(preset_key))
                    self.assertNotIn(col, PRESET_VISIBLE_ORDERS[preset_key])
        for col in specs_additions:
            with self.subTest(col=col, preset=PRESET_SPECS):
                self.assertNotIn(col, hidden_columns_for_preset(PRESET_SPECS))
                self.assertIn(col, PRESET_VISIBLE_ORDERS[PRESET_SPECS])
            with self.subTest(col=col, preset=PRESET_ENCODE):
                self.assertIn(col, hidden_columns_for_preset(PRESET_ENCODE))
                self.assertNotIn(col, PRESET_VISIBLE_ORDERS[PRESET_ENCODE])
        with self.subTest(col=VideoTableModel.COL_AUDIO_SHARE):
            self.assertIn(
                VideoTableModel.COL_AUDIO_SHARE, hidden_columns_for_preset(PRESET_SPECS)
            )
            self.assertNotIn(
                VideoTableModel.COL_AUDIO_SHARE, PRESET_VISIBLE_ORDERS[PRESET_SPECS]
            )
            self.assertIn(
                VideoTableModel.COL_AUDIO_SHARE, hidden_columns_for_preset(PRESET_ENCODE)
            )
            self.assertNotIn(
                VideoTableModel.COL_AUDIO_SHARE, PRESET_VISIBLE_ORDERS[PRESET_ENCODE]
            )
        with self.subTest(col=VideoTableModel.COL_ENCODE_TAG):
            self.assertIn(
                VideoTableModel.COL_ENCODE_TAG, hidden_columns_for_preset(PRESET_SPECS)
            )
            self.assertNotIn(
                VideoTableModel.COL_ENCODE_TAG, PRESET_VISIBLE_ORDERS[PRESET_SPECS]
            )
            self.assertNotIn(
                VideoTableModel.COL_ENCODE_TAG, hidden_columns_for_preset(PRESET_ENCODE)
            )
            self.assertIn(
                VideoTableModel.COL_ENCODE_TAG, PRESET_VISIBLE_ORDERS[PRESET_ENCODE]
            )
        self.assertEqual(hidden_columns_for_preset(PRESET_ALL), frozenset())
        self.assertEqual(
            PRESET_VISIBLE_ORDERS[PRESET_SPECS],
            (
                VideoTableModel.COL_NAME,
                VideoTableModel.COL_CODEC,
                VideoTableModel.COL_WIDTH,
                VideoTableModel.COL_HEIGHT,
                VideoTableModel.COL_FPS,
                VideoTableModel.COL_ROTATE,
                VideoTableModel.COL_TEN_BIT,
                VideoTableModel.COL_HDR,
                VideoTableModel.COL_INTERLACED,
                VideoTableModel.COL_KEYFRAME,
                VideoTableModel.COL_DURATION,
                VideoTableModel.COL_BITRATE,
                VideoTableModel.COL_AUDIO_BITRATE,
                VideoTableModel.COL_OPT_BITRATE,
                VideoTableModel.COL_RATIO,
                VideoTableModel.COL_TARGET_RATIO,
                VideoTableModel.COL_OUT_BITRATE,
                VideoTableModel.COL_SIZE,
                VideoTableModel.COL_AFTER_SIZE,
            ),
        )

    def test_default_preset_hides_new_columns_and_all_preset_shows_them(self) -> None:
        view = VideoTableView()
        self.addCleanup(view.close)
        apply_preset_default(view, PRESET_DEFAULT)
        for col in _NEW_COLS:
            self.assertTrue(view.isColumnHidden(col), col)
        apply_preset_default(view, PRESET_ALL)
        for col in _NEW_COLS:
            self.assertFalse(view.isColumnHidden(col), col)
        self.assertEqual(
            [view.filter_header.logicalIndex(i) for i in range(view.table_model.columnCount())],
            list(DEFAULT_COL_ORDER),
        )


class StoredPropColumnDisplayTests(unittest.TestCase):
    """각 열의 값 표시, 필터 값과 셀·머리글 툴팁을 검증"""

    def setUp(self) -> None:
        self.model = _model_for(
            make_video(
                filename="full.mp4",
                aud_kbps=192,
                vid_kbps=3808,
                is_10bit=True,
                is_hdr=True,
                has_encode_tag=True,
                encode_keywords="re_encoded;family",
            ),
            make_video(
                filename="none.mp4",
                aud_kbps=0,
                vid_kbps=4000,
                is_10bit=False,
                is_hdr=False,
                has_encode_tag=False,
                encode_keywords="",
            ),
        )

    def test_values_show_with_and_without_data(self) -> None:
        expected_full = {
            VideoTableModel.COL_AUDIO_BITRATE: "192",
            VideoTableModel.COL_AUDIO_SHARE: "4.8",
            VideoTableModel.COL_TEN_BIT: "예",
            VideoTableModel.COL_HDR: "예",
            VideoTableModel.COL_ENCODE_TAG: "re_encoded;family",
        }
        expected_none = {
            VideoTableModel.COL_AUDIO_BITRATE: "",
            VideoTableModel.COL_AUDIO_SHARE: "",
            VideoTableModel.COL_TEN_BIT: "아니오",
            VideoTableModel.COL_HDR: "아니오",
            VideoTableModel.COL_ENCODE_TAG: "",
        }
        for col, expected in expected_full.items():
            with self.subTest(row="full", col=col):
                self.assertEqual(_cell(self.model, 0, col), expected)
        for col, expected in expected_none.items():
            with self.subTest(row="none", col=col):
                self.assertEqual(_cell(self.model, 1, col), expected)

    def test_filter_values_match_the_displayed_data(self) -> None:
        full = self.model.evaluations[0]
        none = self.model.evaluations[1]
        self.assertEqual(VideoTableModel.get_filter_value(full, VideoTableModel.COL_AUDIO_BITRATE), 192.0)
        self.assertIsNone(VideoTableModel.get_filter_value(none, VideoTableModel.COL_AUDIO_BITRATE))
        share = VideoTableModel.get_filter_value(full, VideoTableModel.COL_AUDIO_SHARE)
        self.assertIsInstance(share, float)
        assert isinstance(share, float)
        self.assertAlmostEqual(share, 192 / 4000 * 100)
        self.assertIsNone(VideoTableModel.get_filter_value(none, VideoTableModel.COL_AUDIO_SHARE))
        self.assertEqual(
            VideoTableModel.get_filter_value(full, VideoTableModel.COL_ENCODE_TAG),
            "re_encoded;family",
        )
        self.assertEqual(VideoTableModel.get_filter_value(none, VideoTableModel.COL_TEN_BIT), "아니오")
        self.assertEqual(VideoTableModel.get_filter_value(full, VideoTableModel.COL_HDR), "예")

    def test_header_tooltips_are_polite_and_explain_units_and_audio_share(self) -> None:
        tips = {
            col: str(self.model.headerData(col, Qt.Orientation.Horizontal, _TOOLTIP))
            for col in _NEW_COLS
        }
        for col, tip in tips.items():
            with self.subTest(col=col):
                self.assertTrue(tip.endswith("."), tip)
        self.assertIn("kbps", tips[VideoTableModel.COL_AUDIO_BITRATE])
        self.assertIn("BR(오디오 비트레이트)", tips[VideoTableModel.COL_AUDIO_BITRATE])
        share_tip = tips[VideoTableModel.COL_AUDIO_SHARE]
        self.assertIn("%", share_tip)
        self.assertIn("비디오와 오디오 비트레이트를 합한 전체 비트레이트", share_tip)
        self.assertIn("비트레이트 비율과는 다릅니다", share_tip)
        self.assertIn("최적 비트레이트와 비교", share_tip)
        self.assertIn("10비트 이상", tips[VideoTableModel.COL_TEN_BIT])
        self.assertIn("HDR", tips[VideoTableModel.COL_HDR])
        self.assertIn("키워드", tips[VideoTableModel.COL_ENCODE_TAG])

    def test_cell_tooltips_explain_values_and_units(self) -> None:
        bitrate_tip = str(_cell(self.model, 0, VideoTableModel.COL_AUDIO_BITRATE, _TOOLTIP))
        self.assertIn("192 kbps", bitrate_tip)
        self.assertTrue(bitrate_tip.endswith("."))
        blank_bitrate_tip = str(
            _cell(self.model, 1, VideoTableModel.COL_AUDIO_BITRATE, _TOOLTIP)
        )
        self.assertIn("없습니다", blank_bitrate_tip)
        share_tip = str(_cell(self.model, 0, VideoTableModel.COL_AUDIO_SHARE, _TOOLTIP))
        self.assertIn("4.8%", share_tip)
        self.assertIn("최적 비트레이트와 비교하는 비트레이트 비율과는 다릅니다", share_tip)
        self.assertIn("없습니다", str(_cell(self.model, 1, VideoTableModel.COL_AUDIO_SHARE, _TOOLTIP)))
        self.assertIn("10비트 이상", str(_cell(self.model, 0, VideoTableModel.COL_TEN_BIT, _TOOLTIP)))
        self.assertIn("8비트", str(_cell(self.model, 1, VideoTableModel.COL_TEN_BIT, _TOOLTIP)))
        self.assertIn("HDR 영상입니다", str(_cell(self.model, 0, VideoTableModel.COL_HDR, _TOOLTIP)))
        self.assertIn("아닙니다", str(_cell(self.model, 1, VideoTableModel.COL_HDR, _TOOLTIP)))
        tag_tip = str(_cell(self.model, 0, VideoTableModel.COL_ENCODE_TAG, _TOOLTIP))
        self.assertIn("re_encoded;family", tag_tip)
        self.assertIn("없습니다", str(_cell(self.model, 1, VideoTableModel.COL_ENCODE_TAG, _TOOLTIP)))

    def test_tag_with_only_detail_tag_shows_blank_and_explains_it(self) -> None:
        model = _model_for(
            make_video(filename="hidden.mp4", has_encode_tag=True, encode_keywords="")
        )
        self.assertEqual(_cell(model, 0, VideoTableModel.COL_ENCODE_TAG), "")
        self.assertIn(
            "태그가 있지만 표시할 키워드가 없습니다",
            str(_cell(model, 0, VideoTableModel.COL_ENCODE_TAG, _TOOLTIP)),
        )


class StoredPropColumnSortTests(unittest.TestCase):
    """오디오 수치 열의 빈칸 마지막 정렬과 불리언, 태그 정렬을 검증"""

    def test_audio_bitrate_sorts_numerically_with_blanks_last_both_directions(self) -> None:
        model = _model_for(
            make_video(filename="blank.mp4", aud_kbps=0),
            make_video(filename="mid.mp4", aud_kbps=128),
            make_video(filename="high.mp4", aud_kbps=320),
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_AUDIO_BITRATE, Qt.SortOrder.AscendingOrder),
            ["mid.mp4", "high.mp4", "blank.mp4"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_AUDIO_BITRATE, Qt.SortOrder.DescendingOrder),
            ["high.mp4", "mid.mp4", "blank.mp4"],
        )

    def test_audio_share_sorts_numerically_with_blanks_last_both_directions(self) -> None:
        model = _model_for(
            make_video(filename="blank.mp4", aud_kbps=0, vid_kbps=4000),
            make_video(filename="low.mp4", aud_kbps=100, vid_kbps=1900),
            make_video(filename="high.mp4", aud_kbps=300, vid_kbps=1700),
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_AUDIO_SHARE, Qt.SortOrder.AscendingOrder),
            ["low.mp4", "high.mp4", "blank.mp4"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_AUDIO_SHARE, Qt.SortOrder.DescendingOrder),
            ["high.mp4", "low.mp4", "blank.mp4"],
        )

    def test_boolean_columns_sort_by_yes_and_no(self) -> None:
        model = _model_for(
            make_video(filename="a_no.mp4", is_10bit=False, is_hdr=False),
            make_video(filename="b_yes.mp4", is_10bit=True, is_hdr=True),
            make_video(filename="c_no.mp4", is_10bit=False, is_hdr=False),
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_TEN_BIT, Qt.SortOrder.AscendingOrder),
            ["a_no.mp4", "c_no.mp4", "b_yes.mp4"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_TEN_BIT, Qt.SortOrder.DescendingOrder),
            ["b_yes.mp4", "a_no.mp4", "c_no.mp4"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_HDR, Qt.SortOrder.DescendingOrder),
            ["b_yes.mp4", "a_no.mp4", "c_no.mp4"],
        )

    def test_encode_tag_sorts_by_keyword_text_with_blanks_last_both_directions(self) -> None:
        model = _model_for(
            make_video(filename="z_none.mp4", has_encode_tag=False, encode_keywords=""),
            make_video(filename="y_tag.mp4", has_encode_tag=True, encode_keywords=""),
            make_video(filename="x_kw.mp4", has_encode_tag=False, encode_keywords="re_encoded"),
            make_video(filename="w_kw.mp4", has_encode_tag=False, encode_keywords="alpha"),
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_ENCODE_TAG, Qt.SortOrder.AscendingOrder),
            ["w_kw.mp4", "x_kw.mp4", "z_none.mp4", "y_tag.mp4"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_ENCODE_TAG, Qt.SortOrder.DescendingOrder),
            ["x_kw.mp4", "w_kw.mp4", "z_none.mp4", "y_tag.mp4"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

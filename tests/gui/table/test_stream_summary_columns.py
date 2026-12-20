"""저장된 stream_summary와 파일 이름으로 채우는 여덟 표 열의 표시, 필터, 정렬, 툴팁, 숨김을 검증"""

import json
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
from src.gui.table.table_column_formats import (
    BOOL_FILTER_LABELS,
    interlaced_sort_key,
    vr_info_sort_key,
)
from src.gui.table.table_model import VideoTableModel
from src.gui.table.video_table_view import VideoTableView
from tests._factories import make_eval, make_video

_APP = QApplication.instance() or QApplication([])
_ROOT = "C:/work"
_DISPLAY = int(Qt.ItemDataRole.DisplayRole)
_TOOLTIP = int(Qt.ItemDataRole.ToolTipRole)
_NEW_COLS = (
    VideoTableModel.COL_AUDIO_CODEC,
    VideoTableModel.COL_AUDIO_TRACKS,
    VideoTableModel.COL_SUBTITLE_COUNT,
    VideoTableModel.COL_ATTACHMENT_COUNT,
    VideoTableModel.COL_COVER_IMAGE,
    VideoTableModel.COL_INTERLACED,
    VideoTableModel.COL_VR_INFO,
    VideoTableModel.COL_FILE_EXT,
)
_RICH_SUMMARY = json.dumps(
    [
        {
            "kind": "video",
            "codec": "h264",
            "attached_pic": False,
            "field_order": "tt",
            "side_data_types": ["Stereo 3D"],
        },
        {"kind": "audio", "codec": "aac", "attached_pic": False},
        {"kind": "audio", "codec": "aac", "attached_pic": False},
        {"kind": "subtitle", "codec": "subrip", "attached_pic": False},
        {"kind": "attachment", "codec": "ttf", "attached_pic": False},
        {"kind": "video", "codec": "mjpeg", "attached_pic": True},
    ]
)


def _model_for(*videos: VideoProps) -> VideoTableModel:
    """지정한 VideoProps로 만든 평가 행을 담은 표 모델"""
    evaluations = [make_eval(video) for video in videos]
    model = VideoTableModel()
    model.set_data_source(evaluations, root_dir=_ROOT)
    return model


def _cell(model: VideoTableModel, row: int, col: int, role: int = _DISPLAY) -> object:
    return model.data(model.index(row, col), role)


def _sorted_names(model: VideoTableModel, col: int, order: Qt.SortOrder) -> list[str]:
    """열 하나로 정렬한 뒤 표시 순서의 파일명 목록"""
    model.set_sort_stack([(col, order)])
    return [str(_cell(model, row, VideoTableModel.COL_NAME)) for row in range(model.rowCount())]


class StreamSummaryColumnContractTests(unittest.TestCase):
    """새 열의 이름, 스펙, 프리셋 표시와 기본 순서를 검증"""

    def test_labels_and_column_ids_match_the_approved_wording(self) -> None:
        self.assertEqual(COLUMN_LABELS[ColumnId.AUDIO_CODEC].full, "오디오 코덱")
        self.assertEqual(COLUMN_LABELS[ColumnId.AUDIO_CODEC].short, "오디오 코덱")
        self.assertEqual(COLUMN_LABELS[ColumnId.AUDIO_TRACKS].full, "오디오 트랙 수")
        self.assertEqual(COLUMN_LABELS[ColumnId.AUDIO_TRACKS].short, "오디오 트랙")
        self.assertEqual(COLUMN_LABELS[ColumnId.SUBTITLE_COUNT].full, "자막 수")
        self.assertEqual(COLUMN_LABELS[ColumnId.SUBTITLE_COUNT].short, "자막")
        self.assertEqual(COLUMN_LABELS[ColumnId.ATTACHMENT_COUNT].full, "첨부 수")
        self.assertEqual(COLUMN_LABELS[ColumnId.ATTACHMENT_COUNT].short, "첨부")
        self.assertEqual(COLUMN_LABELS[ColumnId.COVER_IMAGE].full, "표지 이미지")
        self.assertEqual(COLUMN_LABELS[ColumnId.COVER_IMAGE].short, "표지")
        self.assertEqual(COLUMN_LABELS[ColumnId.INTERLACED].full, "인터레이스")
        self.assertEqual(COLUMN_LABELS[ColumnId.INTERLACED].short, "인터레이스")
        self.assertEqual(COLUMN_LABELS[ColumnId.VR_INFO].full, "VR 부가 정보")
        self.assertEqual(COLUMN_LABELS[ColumnId.VR_INFO].short, "VR")
        self.assertEqual(COLUMN_LABELS[ColumnId.FILE_EXT].full, "확장자")
        self.assertEqual(COLUMN_LABELS[ColumnId.FILE_EXT].short, "확장자")
        for col in _NEW_COLS:
            self.assertIn(col, DEFAULT_COL_ORDER)

    def test_filter_specs_follow_existing_category_numeric_and_boolean_types(self) -> None:
        for col in (
            VideoTableModel.COL_AUDIO_CODEC,
            VideoTableModel.COL_VR_INFO,
            VideoTableModel.COL_FILE_EXT,
        ):
            with self.subTest(col=col):
                self.assertIs(VideoTableModel.get_column_spec(col).data_type, ColumnDataType.CATEGORY)
        for col in (
            VideoTableModel.COL_AUDIO_TRACKS,
            VideoTableModel.COL_SUBTITLE_COUNT,
            VideoTableModel.COL_ATTACHMENT_COUNT,
        ):
            with self.subTest(col=col):
                self.assertIs(VideoTableModel.get_column_spec(col).data_type, ColumnDataType.NUMBER)
        for col in (VideoTableModel.COL_COVER_IMAGE, VideoTableModel.COL_INTERLACED):
            with self.subTest(col=col):
                spec = VideoTableModel.get_column_spec(col)
                self.assertIs(spec.data_type, ColumnDataType.ENUM)
                self.assertEqual(spec.preset_values, BOOL_FILTER_LABELS)

    def test_columns_follow_preset_visibility_and_only_interlaced_joins_specs(self) -> None:
        for col in _NEW_COLS:
            with self.subTest(col=col):
                self.assertIn(col, DEFAULT_HIDDEN_COLS)
                self.assertIn(col, PRESET_VISIBLE_ORDERS[PRESET_ALL])
                self.assertIn(col, PRESET_VISIBLE_ORDERS[PRESET_STRUCTURE])
                for preset_key in (PRESET_DEFAULT, PRESET_QUALITY, PRESET_ENCODE):
                    self.assertIn(col, hidden_columns_for_preset(preset_key))
                    self.assertNotIn(col, PRESET_VISIBLE_ORDERS[preset_key])
                if col == VideoTableModel.COL_INTERLACED:
                    self.assertNotIn(col, hidden_columns_for_preset(PRESET_SPECS))
                    self.assertIn(col, PRESET_VISIBLE_ORDERS[PRESET_SPECS])
                else:
                    self.assertIn(col, hidden_columns_for_preset(PRESET_SPECS))
                    self.assertNotIn(col, PRESET_VISIBLE_ORDERS[PRESET_SPECS])
        self.assertEqual(hidden_columns_for_preset(PRESET_ALL), frozenset())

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


class StreamSummaryColumnDisplayTests(unittest.TestCase):
    """각 열의 값 표시, 필터 값과 셀, 머리글 툴팁을 검증"""

    def setUp(self) -> None:
        self.model = _model_for(
            make_video(filename="full.MKV", stream_summary=_RICH_SUMMARY),
            make_video(filename="plain.mp4", stream_summary=""),
        )

    def test_rich_summary_shows_expected_values(self) -> None:
        expected = {
            VideoTableModel.COL_AUDIO_CODEC: "aac",
            VideoTableModel.COL_AUDIO_TRACKS: "2",
            VideoTableModel.COL_SUBTITLE_COUNT: "1",
            VideoTableModel.COL_ATTACHMENT_COUNT: "1",
            VideoTableModel.COL_COVER_IMAGE: "예",
            VideoTableModel.COL_INTERLACED: "예",
            VideoTableModel.COL_VR_INFO: "Stereo 3D",
            VideoTableModel.COL_FILE_EXT: "MKV",
        }
        for col, text in expected.items():
            with self.subTest(col=col):
                self.assertEqual(_cell(self.model, 0, col), text)

    def test_empty_invalid_and_missing_summary_gives_blanks_without_exceptions(self) -> None:
        model = _model_for(
            make_video(filename="empty.mp4", stream_summary=""),
            make_video(filename="invalid.mp4", stream_summary="not-json"),
            make_video(filename="missing.mp4"),
        )
        for row in range(model.rowCount()):
            for col in _NEW_COLS[:-1]:
                with self.subTest(row=row, col=col):
                    self.assertEqual(_cell(model, row, col), "")
            self.assertEqual(_cell(model, row, VideoTableModel.COL_FILE_EXT), "MP4")

    def test_extension_is_derived_from_file_name_uppercase_without_dot(self) -> None:
        model = _model_for(
            make_video(filename="a.MKV"),
            make_video(filename="noext"),
            make_video(filename="nested/b.mp4"),
            make_video(filename="trailing."),
        )
        expected = {0: "MKV", 1: "", 2: "MP4", 3: ""}
        for row, text in expected.items():
            with self.subTest(row=row):
                self.assertEqual(_cell(model, row, VideoTableModel.COL_FILE_EXT), text)

    def test_filter_values_match_the_displayed_data(self) -> None:
        full = self.model.evaluations[0]
        plain = self.model.evaluations[1]
        self.assertEqual(VideoTableModel.get_filter_value(full, VideoTableModel.COL_AUDIO_CODEC), "aac")
        self.assertEqual(VideoTableModel.get_filter_value(full, VideoTableModel.COL_AUDIO_TRACKS), 2.0)
        self.assertEqual(VideoTableModel.get_filter_value(full, VideoTableModel.COL_SUBTITLE_COUNT), 1.0)
        self.assertEqual(VideoTableModel.get_filter_value(full, VideoTableModel.COL_ATTACHMENT_COUNT), 1.0)
        self.assertEqual(VideoTableModel.get_filter_value(full, VideoTableModel.COL_COVER_IMAGE), "예")
        self.assertEqual(VideoTableModel.get_filter_value(full, VideoTableModel.COL_INTERLACED), "예")
        self.assertEqual(VideoTableModel.get_filter_value(full, VideoTableModel.COL_VR_INFO), "Stereo 3D")
        self.assertEqual(VideoTableModel.get_filter_value(full, VideoTableModel.COL_FILE_EXT), "MKV")
        self.assertIsNone(VideoTableModel.get_filter_value(plain, VideoTableModel.COL_AUDIO_TRACKS))
        self.assertIsNone(VideoTableModel.get_filter_value(plain, VideoTableModel.COL_ATTACHMENT_COUNT))
        self.assertIsNone(VideoTableModel.get_filter_value(plain, VideoTableModel.COL_COVER_IMAGE))
        self.assertIsNone(VideoTableModel.get_filter_value(plain, VideoTableModel.COL_INTERLACED))
        self.assertEqual(VideoTableModel.get_filter_value(plain, VideoTableModel.COL_AUDIO_CODEC), "")
        self.assertEqual(VideoTableModel.get_filter_value(plain, VideoTableModel.COL_FILE_EXT), "MP4")

    def test_header_tooltips_are_polite_and_explain_values(self) -> None:
        tips = {
            col: str(self.model.headerData(col, Qt.Orientation.Horizontal, _TOOLTIP))
            for col in _NEW_COLS
        }
        for col, tip in tips.items():
            with self.subTest(col=col):
                self.assertTrue(tip.endswith("."), tip)
        attachment_tip = tips[VideoTableModel.COL_ATTACHMENT_COUNT]
        self.assertIn("영상 파일 안에 함께 들어 있는", attachment_tip)
        self.assertIn("글꼴", attachment_tip)
        self.assertIn("표지 이미지는 세지 않습니다", attachment_tip)
        self.assertIn("전자 메일의 첨부 파일과는 다릅니다", attachment_tip)
        extension_tip = tips[VideoTableModel.COL_FILE_EXT]
        self.assertIn("파일 이름의 확장자", extension_tip)
        self.assertIn("내부 컨테이너 형식", extension_tip)
        self.assertIn("FFmpeg", extension_tip)
        self.assertIn("인터레이스", tips[VideoTableModel.COL_INTERLACED])
        self.assertIn("Spherical Mapping", tips[VideoTableModel.COL_VR_INFO])
        self.assertIn("Stereo 3D", tips[VideoTableModel.COL_VR_INFO])

    def test_cell_tooltips_explain_values_missing_data_and_container_caveat(self) -> None:
        attachments = str(_cell(self.model, 0, VideoTableModel.COL_ATTACHMENT_COUNT, _TOOLTIP))
        self.assertIn("첨부 1개", attachments)
        self.assertIn("글꼴", attachments)
        self.assertIn("표지 이미지는 세지 않습니다", attachments)
        self.assertIn("전자 메일의 첨부 파일과는 다릅니다", attachments)
        extension = str(_cell(self.model, 0, VideoTableModel.COL_FILE_EXT, _TOOLTIP))
        self.assertIn("MKV", extension)
        self.assertIn("FFmpeg", extension)
        no_extension = str(_cell(
            _model_for(make_video(filename="noext")), 0, VideoTableModel.COL_FILE_EXT, _TOOLTIP
        ))
        self.assertIn("확장자가 없습니다", no_extension)
        interlaced = str(_cell(self.model, 0, VideoTableModel.COL_INTERLACED, _TOOLTIP))
        self.assertIn("홀수 줄과 짝수 줄", interlaced)
        vr_tip = str(_cell(self.model, 0, VideoTableModel.COL_VR_INFO, _TOOLTIP))
        self.assertIn("Stereo 3D", vr_tip)
        self.assertIn("입체 3D", vr_tip)
        for col in _NEW_COLS[:-1]:
            with self.subTest(col=col):
                tip = str(_cell(self.model, 1, col, _TOOLTIP))
                self.assertTrue(tip.endswith("."), tip)
                self.assertIn("없", tip)

    def test_zero_counts_and_no_vr_are_shown_as_valid_values(self) -> None:
        summary = json.dumps([{
            "kind": "video", "codec": "h264", "attached_pic": False,
            "field_order": "progressive",
        }])
        model = _model_for(make_video(filename="silent.mp4", stream_summary=summary))
        self.assertEqual(_cell(model, 0, VideoTableModel.COL_AUDIO_CODEC), "")
        self.assertEqual(_cell(model, 0, VideoTableModel.COL_AUDIO_TRACKS), "0")
        self.assertEqual(_cell(model, 0, VideoTableModel.COL_SUBTITLE_COUNT), "0")
        self.assertEqual(_cell(model, 0, VideoTableModel.COL_ATTACHMENT_COUNT), "0")
        self.assertEqual(_cell(model, 0, VideoTableModel.COL_COVER_IMAGE), "아니오")
        self.assertEqual(_cell(model, 0, VideoTableModel.COL_INTERLACED), "아니오")
        self.assertEqual(_cell(model, 0, VideoTableModel.COL_VR_INFO), "")
        self.assertIn("없습니다", str(_cell(model, 0, VideoTableModel.COL_VR_INFO, _TOOLTIP)))

    def test_interlaced_shows_yes_no_and_blank_for_missing_field_order(self) -> None:
        """tt는 예, progressive는 아니오, field_order 키가 없는 요약은 빈칸과 미확인으로 표시"""
        tt = json.dumps([{"kind": "video", "codec": "h264", "attached_pic": False, "field_order": "tt"}])
        progressive = json.dumps([
            {"kind": "video", "codec": "h264", "attached_pic": False, "field_order": "progressive"}
        ])
        missing = json.dumps([{"kind": "video", "codec": "h264", "attached_pic": False}])
        model = _model_for(
            make_video(filename="tt.mp4", stream_summary=tt),
            make_video(filename="progressive.mp4", stream_summary=progressive),
            make_video(filename="missing.mp4", stream_summary=missing),
        )
        self.assertEqual(_cell(model, 0, VideoTableModel.COL_INTERLACED), "예")
        self.assertEqual(_cell(model, 1, VideoTableModel.COL_INTERLACED), "아니오")
        self.assertEqual(_cell(model, 2, VideoTableModel.COL_INTERLACED), "")
        missing_eval = model.evaluations[2]
        self.assertIsNone(
            VideoTableModel.get_filter_value(missing_eval, VideoTableModel.COL_INTERLACED)
        )
        self.assertIsNone(interlaced_sort_key(missing_eval))
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_INTERLACED, Qt.SortOrder.AscendingOrder),
            ["progressive.mp4", "tt.mp4", "missing.mp4"],
        )


class StreamSummaryColumnSortTests(unittest.TestCase):
    """수치, 문자, 예과 아니오 정렬과 빈칸 마지막 규칙을 검증"""

    def test_counts_sort_numerically_with_blanks_last_both_directions(self) -> None:
        model = _model_for(
            make_video(filename="blank.mp4", stream_summary=""),
            make_video(
                filename="one.mp4",
                stream_summary=json.dumps([{"kind": "audio", "codec": "aac", "attached_pic": False}]),
            ),
            make_video(
                filename="three.mp4",
                stream_summary=json.dumps([
                    {"kind": "audio", "codec": "aac", "attached_pic": False},
                    {"kind": "audio", "codec": "ac3", "attached_pic": False},
                    {"kind": "audio", "codec": "aac", "attached_pic": False},
                ]),
            ),
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_AUDIO_TRACKS, Qt.SortOrder.AscendingOrder),
            ["one.mp4", "three.mp4", "blank.mp4"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_AUDIO_TRACKS, Qt.SortOrder.DescendingOrder),
            ["three.mp4", "one.mp4", "blank.mp4"],
        )

    def test_text_columns_sort_as_text_with_blanks_last_both_directions(self) -> None:
        model = _model_for(
            make_video(filename="blank.mkv", stream_summary=""),
            make_video(
                filename="b.mp4",
                stream_summary=json.dumps([
                    {"kind": "audio", "codec": "ac3", "attached_pic": False},
                    {"kind": "video", "codec": "h264", "attached_pic": False,
                     "side_data_types": ["Stereo 3D"]},
                ]),
            ),
            make_video(
                filename="a.webm",
                stream_summary=json.dumps([
                    {"kind": "audio", "codec": "opus", "attached_pic": False},
                    {"kind": "video", "codec": "vp9", "attached_pic": False,
                     "side_data_types": ["Spherical Mapping"]},
                ]),
            ),
            make_video(filename="c.noext", stream_summary=""),
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_AUDIO_CODEC, Qt.SortOrder.AscendingOrder),
            ["b.mp4", "a.webm", "blank.mkv", "c.noext"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_AUDIO_CODEC, Qt.SortOrder.DescendingOrder),
            ["a.webm", "b.mp4", "blank.mkv", "c.noext"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_FILE_EXT, Qt.SortOrder.AscendingOrder),
            ["blank.mkv", "b.mp4", "c.noext", "a.webm"],
        )

    def test_vr_info_sorts_by_casefolded_type_text_with_blanks_last_both_directions(self) -> None:
        def video_summary(*side_data_types: str) -> str:
            video: dict[str, object] = {
                "kind": "video",
                "codec": "h264",
                "attached_pic": False,
            }
            if side_data_types:
                video["side_data_types"] = list(side_data_types)
            return json.dumps([video])

        model = _model_for(
            make_video(filename="blank_invalid.mp4", stream_summary="not-json"),
            make_video(
                filename="stereo.mp4",
                stream_summary=video_summary("Stereo 3D"),
            ),
            make_video(filename="blank_empty.mp4", stream_summary=""),
            make_video(
                filename="both.mp4",
                stream_summary=video_summary("Spherical Mapping", "Stereo 3D"),
            ),
            make_video(
                filename="spherical.mp4",
                stream_summary=video_summary("Spherical Mapping"),
            ),
            make_video(filename="plain.mp4", stream_summary=video_summary()),
        )
        by_name = {ev.video.filename: ev for ev in model.evaluations}
        self.assertEqual(vr_info_sort_key(by_name["spherical.mp4"]), "spherical mapping")
        self.assertEqual(vr_info_sort_key(by_name["stereo.mp4"]), "stereo 3d")
        self.assertEqual(
            vr_info_sort_key(by_name["both.mp4"]),
            "spherical mapping, stereo 3d",
        )
        for name in ("blank_invalid.mp4", "blank_empty.mp4", "plain.mp4"):
            with self.subTest(name=name):
                self.assertIsNone(vr_info_sort_key(by_name[name]))
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_VR_INFO, Qt.SortOrder.AscendingOrder),
            [
                "spherical.mp4",
                "both.mp4",
                "stereo.mp4",
                "blank_invalid.mp4",
                "blank_empty.mp4",
                "plain.mp4",
            ],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_VR_INFO, Qt.SortOrder.DescendingOrder),
            [
                "stereo.mp4",
                "both.mp4",
                "spherical.mp4",
                "blank_invalid.mp4",
                "blank_empty.mp4",
                "plain.mp4",
            ],
        )

    def test_boolean_columns_sort_no_before_yes_with_blanks_last(self) -> None:
        model = _model_for(
            make_video(filename="blank.mp4", stream_summary=""),
            make_video(
                filename="no.mp4",
                stream_summary=json.dumps([
                    {"kind": "video", "codec": "h264", "attached_pic": False,
                     "field_order": "progressive"},
                ]),
            ),
            make_video(
                filename="yes.mp4",
                stream_summary=json.dumps([
                    {"kind": "video", "codec": "h264", "attached_pic": False, "field_order": "tt"},
                    {"kind": "video", "codec": "mjpeg", "attached_pic": True},
                ]),
            ),
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_COVER_IMAGE, Qt.SortOrder.AscendingOrder),
            ["no.mp4", "yes.mp4", "blank.mp4"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_COVER_IMAGE, Qt.SortOrder.DescendingOrder),
            ["yes.mp4", "no.mp4", "blank.mp4"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_INTERLACED, Qt.SortOrder.AscendingOrder),
            ["no.mp4", "yes.mp4", "blank.mp4"],
        )
        self.assertEqual(
            _sorted_names(model, VideoTableModel.COL_INTERLACED, Qt.SortOrder.DescendingOrder),
            ["yes.mp4", "no.mp4", "blank.mp4"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

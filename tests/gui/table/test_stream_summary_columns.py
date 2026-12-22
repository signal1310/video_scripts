"""저장된 stream_summary와 파일 이름으로 채우는 여덟 표 열의 표시, 필터, 정렬, 툴팁, 숨김을 검증"""

import json
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from src.core.messages import COLUMN_LABELS
from src.gui.constants import (
    PRESET_ALL,
    PRESET_DEFAULT,
    PRESET_ENCODE,
    PRESET_QUALITY,
    PRESET_SPECS,
    PRESET_STRUCTURE,
)
from src.gui.table.column_filters import ColumnDataType
from src.gui.table.column_layout_state import COL_INDEX_TO_ID
from src.gui.table.column_presets import (
    PRESET_VISIBLE_ORDERS,
    hidden_columns_for_preset,
)
from src.gui.table.column_sizing import DEFAULT_COL_ORDER, DEFAULT_HIDDEN_COLS
from src.gui.table.table_column_formats import (
    BOOL_FILTER_LABELS,
    interlaced_sort_key,
    vr_info_sort_key,
)
from src.gui.table.table_columns import COL_DEF_MAP
from src.gui.table.table_model import VideoTableModel
from tests._factories import make_video
from tests._gui_helpers import GuiTestCase
from tests.gui.table._column_helpers import (
    NewColumnPresetVisibilityMixin,
    cell,
    model_for,
    sorted_names,
)

_APP = QApplication.instance() or QApplication([])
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


class StreamSummaryColumnContractTests(NewColumnPresetVisibilityMixin, GuiTestCase):
    """새 열의 이름, 스펙, 프리셋 표시와 기본 순서를 검증"""

    NEW_COLUMNS = _NEW_COLS

    def test_labels_and_column_ids_match_the_approved_wording(self) -> None:
        for col in _NEW_COLS:
            with self.subTest(col=col):
                label = COLUMN_LABELS[COL_INDEX_TO_ID[col]]
                col_def = COL_DEF_MAP[col]
                self.assertEqual(col_def.header, label.short)
                self.assertEqual(col_def.menu_title, label.full)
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


class StreamSummaryColumnDisplayTests(unittest.TestCase):
    """각 열의 값 표시, 필터 값과 셀, 머리글 툴팁을 검증"""

    def setUp(self) -> None:
        self.model = model_for(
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
                self.assertEqual(cell(self.model, 0, col), text)

    def test_empty_invalid_and_missing_summary_gives_blanks_without_exceptions(self) -> None:
        model = model_for(
            make_video(filename="empty.mp4", stream_summary=""),
            make_video(filename="invalid.mp4", stream_summary="not-json"),
            make_video(filename="missing.mp4"),
        )
        for row in range(model.rowCount()):
            for col in _NEW_COLS[:-1]:
                with self.subTest(row=row, col=col):
                    self.assertEqual(cell(model, row, col), "")
            self.assertEqual(cell(model, row, VideoTableModel.COL_FILE_EXT), "MP4")

    def test_extension_is_derived_from_file_name_uppercase_without_dot(self) -> None:
        model = model_for(
            make_video(filename="a.MKV"),
            make_video(filename="noext"),
            make_video(filename="nested/b.mp4"),
            make_video(filename="trailing."),
        )
        expected = {0: "MKV", 1: "", 2: "MP4", 3: ""}
        for row, text in expected.items():
            with self.subTest(row=row):
                self.assertEqual(cell(model, row, VideoTableModel.COL_FILE_EXT), text)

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
        self.assertEqual(
            attachment_tip,
            "영상 파일에 내장된 첨부 파일 수입니다. 자막용 글꼴 등이 해당하며 "
            "표지 이미지는 제외합니다. 전자 메일의 첨부 파일과는 다릅니다.",
        )
        self.assertNotIn("함께 들어 있는", attachment_tip)
        extension_tip = tips[VideoTableModel.COL_FILE_EXT]
        self.assertEqual(
            extension_tip,
            "파일 이름의 확장자이며, FFmpeg가 인식한 내부 컨테이너 형식과 다를 수 있습니다.",
        )
        self.assertEqual(
            tips[VideoTableModel.COL_INTERLACED],
            "인터레이스(홀수 줄과 짝수 줄을 번갈아 표시하는 방식) 영상인지 나타냅니다.",
        )
        self.assertEqual(
            tips[VideoTableModel.COL_COVER_IMAGE],
            "영상과 별도로 내장된 표지 이미지가 있는지 나타냅니다.",
        )
        self.assertEqual(
            tips[VideoTableModel.COL_VR_INFO],
            "VR 재생용 부가 정보의 종류입니다. "
            "Spherical Mapping은 360도 구면 투영, Stereo 3D는 입체 영상 정보입니다.",
        )
        for col, expected in (
            (VideoTableModel.COL_AUDIO_CODEC, "영상에 포함된 오디오 스트림의 코덱입니다."),
            (VideoTableModel.COL_AUDIO_SHARE, "오디오 %(오디오 비율)는 전체 비트레이트 중 오디오가 차지하는 비율입니다. 판정에 쓰는 비트레이트 비율과는 다른 값입니다."),
            (VideoTableModel.COL_TEN_BIT, "색 깊이가 10비트 이상인 영상인지 나타냅니다."),
            (VideoTableModel.COL_HDR, "고명암비(HDR) 영상인지 나타냅니다."),
            (VideoTableModel.COL_MODIFIED_DATE, "파일을 마지막으로 수정한 시각입니다."),
        ):
            with self.subTest(col=col):
                self.assertEqual(
                    str(self.model.headerData(col, Qt.Orientation.Horizontal, _TOOLTIP)),
                    expected,
                )

    def test_cell_tooltips_explain_values_missing_data_and_container_caveat(self) -> None:
        attachments = str(cell(self.model, 0, VideoTableModel.COL_ATTACHMENT_COUNT, _TOOLTIP))
        self.assertEqual(
            attachments,
            "영상 파일에 내장된 첨부 파일 수입니다. 자막용 글꼴 등이 해당하며 "
            "표지 이미지는 제외합니다. 전자 메일의 첨부 파일과는 다릅니다.",
        )
        self.assertNotIn("첨부 1개", attachments)
        extension = str(cell(self.model, 0, VideoTableModel.COL_FILE_EXT, _TOOLTIP))
        self.assertIn("MKV", extension)
        self.assertIn("FFmpeg", extension)
        no_extension = str(cell(
            model_for(make_video(filename="noext")), 0, VideoTableModel.COL_FILE_EXT, _TOOLTIP
        ))
        self.assertIn("확장자가 없습니다", no_extension)
        interlaced = str(cell(self.model, 0, VideoTableModel.COL_INTERLACED, _TOOLTIP))
        self.assertIn("홀수 줄과 짝수 줄", interlaced)
        vr_tip = str(cell(self.model, 0, VideoTableModel.COL_VR_INFO, _TOOLTIP))
        self.assertIn("Stereo 3D", vr_tip)
        self.assertIn("입체 3D", vr_tip)
        for col in _NEW_COLS[:-1]:
            with self.subTest(col=col):
                tip = str(cell(self.model, 1, col, _TOOLTIP))
                self.assertTrue(tip.endswith("."), tip)
                if col in (
                    VideoTableModel.COL_AUDIO_CODEC,
                    VideoTableModel.COL_AUDIO_TRACKS,
                    VideoTableModel.COL_SUBTITLE_COUNT,
                    VideoTableModel.COL_ATTACHMENT_COUNT,
                    VideoTableModel.COL_COVER_IMAGE,
                    VideoTableModel.COL_INTERLACED,
                    VideoTableModel.COL_VR_INFO,
                ) and not tip.startswith("영상 파일에"):
                    self.assertEqual(tip, "저장된 스트림 정보가 없습니다.", col)
                else:
                    self.assertIn("없", tip)

    def test_zero_counts_and_no_vr_are_shown_as_valid_values(self) -> None:
        summary = json.dumps([{
            "kind": "video", "codec": "h264", "attached_pic": False,
            "field_order": "progressive",
        }])
        model = model_for(make_video(filename="silent.mp4", stream_summary=summary))
        self.assertEqual(cell(model, 0, VideoTableModel.COL_AUDIO_CODEC), "")
        self.assertEqual(cell(model, 0, VideoTableModel.COL_AUDIO_TRACKS), "0")
        self.assertEqual(cell(model, 0, VideoTableModel.COL_SUBTITLE_COUNT), "0")
        self.assertEqual(cell(model, 0, VideoTableModel.COL_ATTACHMENT_COUNT), "0")
        self.assertEqual(cell(model, 0, VideoTableModel.COL_COVER_IMAGE), "아니오")
        self.assertEqual(cell(model, 0, VideoTableModel.COL_INTERLACED), "아니오")
        self.assertEqual(cell(model, 0, VideoTableModel.COL_VR_INFO), "")
        self.assertIn("없습니다", str(cell(model, 0, VideoTableModel.COL_VR_INFO, _TOOLTIP)))

    def test_interlaced_shows_yes_no_and_blank_for_missing_field_order(self) -> None:
        """tt는 예, progressive는 아니오, field_order 키가 없는 요약은 빈칸과 미확인으로 표시"""
        tt = json.dumps([{"kind": "video", "codec": "h264", "attached_pic": False, "field_order": "tt"}])
        progressive = json.dumps([
            {"kind": "video", "codec": "h264", "attached_pic": False, "field_order": "progressive"}
        ])
        missing = json.dumps([{"kind": "video", "codec": "h264", "attached_pic": False}])
        model = model_for(
            make_video(filename="tt.mp4", stream_summary=tt),
            make_video(filename="progressive.mp4", stream_summary=progressive),
            make_video(filename="missing.mp4", stream_summary=missing),
        )
        self.assertEqual(cell(model, 0, VideoTableModel.COL_INTERLACED), "예")
        self.assertEqual(cell(model, 1, VideoTableModel.COL_INTERLACED), "아니오")
        self.assertEqual(cell(model, 2, VideoTableModel.COL_INTERLACED), "")
        missing_eval = model.evaluations[2]
        self.assertIsNone(
            VideoTableModel.get_filter_value(missing_eval, VideoTableModel.COL_INTERLACED)
        )
        self.assertIsNone(interlaced_sort_key(missing_eval))
        self.assertEqual(
            sorted_names(model, VideoTableModel.COL_INTERLACED, Qt.SortOrder.AscendingOrder),
            ["tt.mp4", "progressive.mp4", "missing.mp4"],
        )


class StreamSummaryColumnSortTests(unittest.TestCase):
    """수치, 문자, 예과 아니오 정렬과 빈칸 마지막 규칙을 검증"""

    def test_counts_sort_numerically_with_blanks_last_both_directions(self) -> None:
        model = model_for(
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
            sorted_names(model, VideoTableModel.COL_AUDIO_TRACKS, Qt.SortOrder.AscendingOrder),
            ["one.mp4", "three.mp4", "blank.mp4"],
        )
        self.assertEqual(
            sorted_names(model, VideoTableModel.COL_AUDIO_TRACKS, Qt.SortOrder.DescendingOrder),
            ["three.mp4", "one.mp4", "blank.mp4"],
        )

    def test_text_columns_sort_as_text_with_blanks_last_both_directions(self) -> None:
        model = model_for(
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
            sorted_names(model, VideoTableModel.COL_AUDIO_CODEC, Qt.SortOrder.AscendingOrder),
            ["b.mp4", "a.webm", "blank.mkv", "c.noext"],
        )
        self.assertEqual(
            sorted_names(model, VideoTableModel.COL_AUDIO_CODEC, Qt.SortOrder.DescendingOrder),
            ["a.webm", "b.mp4", "blank.mkv", "c.noext"],
        )
        self.assertEqual(
            sorted_names(model, VideoTableModel.COL_FILE_EXT, Qt.SortOrder.AscendingOrder),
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

        model = model_for(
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
            sorted_names(model, VideoTableModel.COL_VR_INFO, Qt.SortOrder.AscendingOrder),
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
            sorted_names(model, VideoTableModel.COL_VR_INFO, Qt.SortOrder.DescendingOrder),
            [
                "stereo.mp4",
                "both.mp4",
                "spherical.mp4",
                "blank_invalid.mp4",
                "blank_empty.mp4",
                "plain.mp4",
            ],
        )

    def test_boolean_columns_sort_yes_first_and_no_with_blanks_last(self) -> None:
        model = model_for(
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
            sorted_names(model, VideoTableModel.COL_COVER_IMAGE, Qt.SortOrder.AscendingOrder),
            ["yes.mp4", "blank.mp4", "no.mp4"],
        )
        self.assertEqual(
            sorted_names(model, VideoTableModel.COL_COVER_IMAGE, Qt.SortOrder.DescendingOrder),
            ["yes.mp4", "blank.mp4", "no.mp4"],
        )
        self.assertEqual(
            sorted_names(model, VideoTableModel.COL_INTERLACED, Qt.SortOrder.AscendingOrder),
            ["yes.mp4", "blank.mp4", "no.mp4"],
        )
        self.assertEqual(
            sorted_names(model, VideoTableModel.COL_INTERLACED, Qt.SortOrder.DescendingOrder),
            ["yes.mp4", "blank.mp4", "no.mp4"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

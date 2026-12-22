"""메인 표 예/아니오 열의 빈칸 그리기, 정렬과 수 열 글자색 검증"""

import json
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QFont, QImage, QPainter
from PyQt6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem, QTableView

from src.core.config import ClassifierConfig
from src.gui.dialogs.exporters import resolve_csv_headers, snapshot_table_rows
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.reanalysis_blur_delegate import install_table_delegates
from src.gui.table.table_column_formats import BOOL_LABEL_NO, BOOL_LABEL_YES
from src.gui.table.table_display_values import display_text_for
from src.gui.table.table_model import VideoTableModel
from src.gui.theme import ThemeManager
from tests._factories import make_eval, make_video
from tests._fake_paths import FAKE_ROOT
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])
_ROOT = FAKE_ROOT
_WHITE = "#ffffff"
_BOOL_COLS = (
    VideoTableModel.COL_TEN_BIT,
    VideoTableModel.COL_HDR,
    VideoTableModel.COL_COVER_IMAGE,
    VideoTableModel.COL_INTERLACED,
)
_STREAM_BOOL_COLS = (
    VideoTableModel.COL_COVER_IMAGE,
    VideoTableModel.COL_INTERLACED,
)
_COUNT_COLS = (
    VideoTableModel.COL_AUDIO_TRACKS,
    VideoTableModel.COL_SUBTITLE_COUNT,
    VideoTableModel.COL_ATTACHMENT_COUNT,
)
_MUTED_SUMMARY = json.dumps(
    [{"kind": "audio", "codec": "aac", "attached_pic": False}]
)
_OTHER_SUMMARY = json.dumps(
    [
        {"kind": "audio", "codec": "aac", "attached_pic": False},
        {"kind": "audio", "codec": "ac3", "attached_pic": False},
        {"kind": "subtitle", "codec": "subrip", "attached_pic": False},
        {"kind": "attachment", "codec": "ttf", "attached_pic": False},
    ]
)


def _bool_summary(*, cover: bool = False, interlaced: bool = False) -> str:
    """표지와 인터레이스 값만 지정한 저장 스트림 요약"""
    streams: list[dict[str, object]] = [
        {
            "kind": "video",
            "codec": "h264",
            "attached_pic": False,
            "field_order": "tt" if interlaced else "progressive",
        }
    ]
    if cover:
        streams.append({"kind": "video", "codec": "mjpeg", "attached_pic": True})
    return json.dumps(streams)


def _bool_video(col: int, filename: str, value: bool | None):
    """열에 맞는 예/아니오/미확인 영상 속성"""
    if col == VideoTableModel.COL_TEN_BIT:
        assert value is not None
        return make_video(filename=filename, is_10bit=value)
    if col == VideoTableModel.COL_HDR:
        assert value is not None
        return make_video(filename=filename, is_hdr=value)
    if value is None:
        return make_video(filename=filename, stream_summary="")
    if col == VideoTableModel.COL_COVER_IMAGE:
        return make_video(filename=filename, stream_summary=_bool_summary(cover=value))
    return make_video(
        filename=filename, stream_summary=_bool_summary(interlaced=value)
    )


def _model_for_col(col: int, rows: list[tuple[str, bool | None]]) -> VideoTableModel:
    model = VideoTableModel(config=ClassifierConfig())
    model.set_data_source(
        [make_eval(_bool_video(col, filename, value)) for filename, value in rows],
        root_dir=_ROOT,
    )
    return model


def _paint_cell(
    view: QTableView, model: VideoTableModel, row: int, col: int
) -> QImage:
    image = QImage(140, 30, QImage.Format.Format_ARGB32)
    image.fill(QColor(_WHITE))
    painter = QPainter(image)
    try:
        option = QStyleOptionViewItem()
        option.rect = QRect(0, 0, 140, 30)
        option.font = QFont()
        option.state = QStyle.StateFlag.State_Enabled
        delegate = view.itemDelegateForColumn(col)
        assert delegate is not None
        delegate.paint(painter, option, model.index(row, col))
    finally:
        painter.end()
    return image


def _has_ink(image: QImage) -> bool:
    """흰 배경이 아닌 글자 픽셀이 있는지 판정"""
    white = QColor(_WHITE)
    return any(
        image.pixelColor(x, y) != white
        for x in range(image.width())
        for y in range(image.height())
    )


class BlankBoolCellTests(GuiTestCase):
    """예/아니오 열은 표시 값을 유지하면서 아니오만 빈칸으로 그리고 예만 먼저 정렬하는지 검증"""

    def setUp(self) -> None:
        mgr = ThemeManager()
        self.addCleanup(mgr.set_mode, mgr.mode)
        mgr.set_mode(ThemeManager.MODE_LIGHT)

    def test_display_role_display_text_filter_and_csv_keep_both_labels(self) -> None:
        for col in _BOOL_COLS:
            with self.subTest(col=col):
                model = _model_for_col(col, [("yes.mp4", True), ("no.mp4", False)])
                self.assertEqual(model.data(model.index(0, col)), BOOL_LABEL_YES)
                self.assertEqual(model.data(model.index(1, col)), BOOL_LABEL_NO)
                yes_ev = model.get_evaluation_row(0)
                no_ev = model.get_evaluation_row(1)
                assert yes_ev is not None and no_ev is not None
                cfg = ClassifierConfig()
                self.assertEqual(display_text_for(yes_ev, col, cfg, {}), BOOL_LABEL_YES)
                self.assertEqual(display_text_for(no_ev, col, cfg, {}), BOOL_LABEL_NO)
                self.assertEqual(
                    VideoTableModel.get_filter_value(yes_ev, col), BOOL_LABEL_YES
                )
                self.assertEqual(
                    VideoTableModel.get_filter_value(no_ev, col), BOOL_LABEL_NO
                )
                proxy = VideoSortFilterProxyModel()
                proxy.setSourceModel(model)
                rows = snapshot_table_rows(
                    proxy, resolve_csv_headers(proxy)
                ).render_rows()
                self.assertEqual(rows[0][col], BOOL_LABEL_YES)
                self.assertEqual(rows[1][col], BOOL_LABEL_NO)

    def test_painted_cell_blanks_no_and_keeps_yes_for_all_four_columns(self) -> None:
        for col in _BOOL_COLS:
            with self.subTest(col=col):
                model = _model_for_col(col, [("yes.mp4", True), ("no.mp4", False)])
                view = QTableView()
                self.addCleanup(view.deleteLater)
                view.setModel(model)
                install_table_delegates(view)
                self.assertTrue(_has_ink(_paint_cell(view, model, 0, col)))
                self.assertFalse(_has_ink(_paint_cell(view, model, 1, col)))
                self.assertEqual(model.data(model.index(1, col)), BOOL_LABEL_NO)

    def test_yes_sorts_first_and_no_with_unknown_last_both_directions(self) -> None:
        for col in _BOOL_COLS:
            with self.subTest(col=col):
                rows: list[tuple[str, bool | None]] = [
                    ("no.mp4", False),
                    ("yes.mp4", True),
                ]
                expected = ["yes.mp4", "no.mp4"]
                if col in _STREAM_BOOL_COLS:
                    rows.append(("unknown.mp4", None))
                    expected.append("unknown.mp4")
                model = _model_for_col(col, rows)
                for order in (
                    Qt.SortOrder.AscendingOrder,
                    Qt.SortOrder.DescendingOrder,
                ):
                    with self.subTest(order=order):
                        model.set_sort_stack([(col, order)])
                        names = [
                            str(model.data(model.index(row, VideoTableModel.COL_NAME)))
                            for row in range(model.rowCount())
                        ]
                        self.assertEqual(names, expected)

    def test_count_columns_use_muted_color_only_at_their_muted_value(self) -> None:
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(
            [
                make_eval(
                    make_video(filename="muted.mp4", stream_summary=_MUTED_SUMMARY)
                ),
                make_eval(
                    make_video(filename="other.mp4", stream_summary=_OTHER_SUMMARY)
                ),
            ],
            root_dir=_ROOT,
        )
        palette = ThemeManager().current_palette
        muted = QColor(palette.fg_cell_muted)
        fg_role = int(Qt.ItemDataRole.ForegroundRole)
        for col in _COUNT_COLS:
            with self.subTest(col=col):
                muted_color = model.data(model.index(0, col), fg_role)
                self.assertIsInstance(muted_color, QColor)
                assert isinstance(muted_color, QColor)
                self.assertEqual(muted_color.name(), muted.name())
                self.assertIsNone(model.data(model.index(1, col), fg_role))


if __name__ == "__main__":
    unittest.main()

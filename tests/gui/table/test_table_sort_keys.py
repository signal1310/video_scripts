"""인코딩 상태와 활성 화면 열의 정렬 순서, 빈칸 마지막 규칙 검증"""

import os
import unittest
from typing import ClassVar

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from src.core.analysis.frame_analysis import (
    CROP_SCAN_VERSION,
    FRAME_ANALYSIS_VERSION,
)
from src.core.analysis.frame_analysis_runner import FrameAnalysisResult
from src.core.analysis.frame_crop_region import ActiveRegion
from src.core.config import ClassifierConfig
from src.core.encode.encode_batch_book import (
    STATUS_ENCODE_TARGET,
    STATUS_REPLACE_PENDING,
    EncodeBatchBook,
)
from src.core.encode.encode_gate import TRANSFORM_SIZE_SURGE_PREFIX
from src.core.encode.encode_state import EncodeState
from src.core.models import VideoEvaluation
from src.core.smart_action import SmartAction
from src.core.workspace_paths import resolve_source_filepath
from src.gui.table.frame_analysis_columns import ACTIVE_FRAME_COLUMN
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_model import VideoTableModel
from src.gui.table.table_row_store import directional_sort_keys
from tests._factories import make_eval, make_video

_ROOT = "C:/work"
_APP = QApplication.instance() or QApplication([])


def _path(filename: str) -> str:
    return resolve_source_filepath(_ROOT, filename)


def _ev(
    filename: str, *, encode: bool = True, width: int = 1920, height: int = 1080, fps: float = 30.0
) -> VideoEvaluation:
    """파일명과 인코딩 대상 판정, 프레임 크기, fps만 지정한 평가 결과"""
    action = SmartAction.ENCODE_OVER if encode else SmartAction.PASS_OPTIMAL
    return make_eval(
        make_video(filename=filename, width=width, height=height, fps=fps),
        smart_action=action,
    )


def _hdr_ev(filename: str, *, width: int = 1920, height: int = 1080) -> VideoEvaluation:
    """자동 배치가 HDR 보존으로 건너뛰는 평가 결과"""
    return make_eval(
        make_video(filename=filename, width=width, height=height),
        smart_action=SmartAction.PASS_HDR,
    )


def _result(
    *, active: ActiveRegion | None = None, vr: bool = False, failed: bool = False
) -> FrameAnalysisResult:
    """활성 화면 영역과 VR 보호, 감지 실패만 지정한 분석 결과"""
    return FrameAnalysisResult(
        active_region=active or ActiveRegion(1920, 1080, 0, 0, False),
        metric_used="vmaf",
        vmaf_model="",
        tier_scores=(),
        candidate_tier="1080p",
        valid_segment_count=1,
        total_segment_count=1,
        unmeasurable=False,
        is_vr_protected=vr,
        crop_scan_failed=failed,
    )


def _sort_result(
    *,
    candidate: str | None = "720p",
    metric: str = "vmaf",
    unmeasurable: bool = False,
    failed: bool = False,
    crop_only: bool = False,
) -> FrameAnalysisResult:
    """축소 후보와 측정 지표 정렬 값만 지정한 분석 결과"""
    return FrameAnalysisResult(
        active_region=ActiveRegion(1920, 1080, 0, 0, False),
        metric_used=metric,
        vmaf_model="",
        tier_scores=(),
        candidate_tier=candidate,
        valid_segment_count=1,
        total_segment_count=1,
        unmeasurable=unmeasurable,
        is_vr_protected=False,
        crop_scan_failed=failed,
        analysis_version=CROP_SCAN_VERSION if crop_only else FRAME_ANALYSIS_VERSION,
    )


def _names(model: VideoTableModel, col: int, order: Qt.SortOrder) -> list[str]:
    """모델 정렬을 적용한 뒤 표시 순서의 파일명 목록"""
    model.set_sort_stack([(col, order)])
    return [
        str(model.data(model.index(row, VideoTableModel.COL_NAME)))
        for row in range(model.rowCount())
    ]


def _proxy_names(model: VideoTableModel, stack: list[tuple[int, Qt.SortOrder]]) -> list[str]:
    """우선순위가 낮은 열부터 넣은 정렬 목록을 적용한 뒤 표시 순서의 파일명 목록"""
    proxy = VideoSortFilterProxyModel()
    proxy.setSourceModel(model)
    for col, order in stack:
        proxy.sort(col, order)
    return [
        str(proxy.data(proxy.index(row, VideoTableModel.COL_NAME)))
        for row in range(proxy.rowCount())
    ]



class SortKeyHelperTests(unittest.TestCase):
    """방향별 정렬 키가 빈칸 정렬 값(None)을 양방향 모두 마지막에 두는지 검증"""

    def test_keys_reverse_ranks_in_descending_and_keep_blanks_last(self) -> None:
        ranks = [0, 1, 2, 0]
        values = [10, 20, None, None]
        ascending = directional_sort_keys(ranks, values, descending=False)
        self.assertEqual(ascending, [(0, 0), (0, 1), (1, 0), (1, 0)])
        self.assertEqual(sorted(range(4), key=ascending.__getitem__), [0, 1, 2, 3])
        descending = directional_sort_keys(ranks, values, descending=True)
        self.assertEqual(descending, [(0, 0), (0, -1), (1, 0), (1, 0)])
        self.assertEqual(sorted(range(4), key=descending.__getitem__), [1, 0, 2, 3])


class EncodeStateSortOrderTests(unittest.TestCase):
    """인코딩 상태 열이 사용자 결정 순서로 정렬되고 빈칸이 내림차순에서도 마지막인지 검증"""

    ascending: ClassVar[list[str]] = [
        "replace.mp4",
        "failed.mp4",
        "surge.mp4",
        "running.mp4",
        "paused.mp4",
        "pending.mp4",
        "done.mp4",
        "discarded.mp4",
        "skipped.mp4",
        "target.mp4",
        "previous.mp4",
        "blank.mp4",
    ]
    # - 배치에 넣을 상태. 일시중지는 진행 중 항목에만 덧붙는 표시라 따로 처리
    _STATES: ClassVar[dict[str, EncodeState]] = {
        "replace.mp4": EncodeState.REPLACE_PENDING,
        "failed.mp4": EncodeState.FAILED,
        "surge.mp4": EncodeState.DONE,
        "running.mp4": EncodeState.RUNNING,
        "paused.mp4": EncodeState.RUNNING,
        "pending.mp4": EncodeState.PENDING,
        "done.mp4": EncodeState.DONE,
        "discarded.mp4": EncodeState.DISCARDED,
        "skipped.mp4": EncodeState.SKIPPED,
    }

    def _model(self) -> VideoTableModel:
        loaded = [_ev(name) for name in reversed(self.ascending[:-1])]
        loaded.append(_ev("blank.mp4", encode=False))
        model = VideoTableModel(config=ClassifierConfig())
        model.set_previous_discard_provider(
            lambda _evals, _root: frozenset({_path("previous.mp4")})
        )
        model.set_data_source(loaded, root_dir=_ROOT)
        book = EncodeBatchBook()
        book.start([_path(name) for name in self._STATES])
        for name, state in self._STATES.items():
            reason = TRANSFORM_SIZE_SURGE_PREFIX + "20%" if name == "surge.mp4" else ""
            book.apply(_path(name), state, reason)
        book.set_item_paused(_path("paused.mp4"), True)
        model.set_encode_book(book)
        return model

    def test_ascending_follows_the_decided_order(self) -> None:
        self.assertEqual(
            _names(self._model(), VideoTableModel.COL_ENCODE_STATE, Qt.SortOrder.AscendingOrder),
            self.ascending,
        )

    def test_descending_reverses_but_keeps_the_blank_row_last(self) -> None:
        self.assertEqual(
            _names(self._model(), VideoTableModel.COL_ENCODE_STATE, Qt.SortOrder.DescendingOrder),
            [*reversed(self.ascending[:-1]), self.ascending[-1]],
        )

    def test_labels_stay_the_preset_order(self) -> None:
        """정렬만 바뀌고 필터 선택지 순서(표기 목록)는 그대로인지 검증"""
        spec = VideoTableModel.get_column_spec(VideoTableModel.COL_ENCODE_STATE)
        self.assertEqual(spec.preset_values[0], STATUS_ENCODE_TARGET)
        self.assertEqual(spec.preset_values[-1], STATUS_REPLACE_PENDING)



class ActiveFrameSortOrderTests(unittest.TestCase):
    """활성 화면 열이 셀에 보이는 묶음과 면적으로 정렬되고 빈칸이 마지막인지 검증"""

    ascending: ClassVar[list[str]] = [
        "review.mp4",
        "failed.mp4",
        "sized_small.mp4",
        "sized_large.mp4",
        "keep_full.mp4",
        "vr.mp4",
        "hdr.mp4",
        "full_small.mp4",
        "full_large.mp4",
        "blank.mp4",
    ]

    def _model(self) -> VideoTableModel:
        evals = [
            _ev("review.mp4", width=1280, height=720),
            _ev("failed.mp4", width=3840, height=2160, encode=False),
            _ev("sized_small.mp4", width=3840, height=2160, encode=False),
            _ev("sized_large.mp4", width=1280, height=720, encode=False),
            _ev("keep_full.mp4", encode=False),
            _ev("vr.mp4", width=3840, height=2160, encode=False),
            _hdr_ev("hdr.mp4"),
            _ev("full_small.mp4", width=1280, height=720, encode=False),
            _ev("full_large.mp4", width=3840, height=2160, encode=False),
            _ev("blank.mp4", encode=False),
        ]
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(evals, root_dir=_ROOT)
        model.set_frame_analysis_results(
            {
                "review.mp4": _result(),
                "failed.mp4": _result(failed=True),
                "sized_small.mp4": _result(active=ActiveRegion(1280, 720, 0, 360, True)),
                "sized_large.mp4": _result(active=ActiveRegion(1920, 1080, 0, 0, True)),
                "keep_full.mp4": _result(active=ActiveRegion(1600, 1000, 0, 40, True)),
                "vr.mp4": _result(vr=True),
                "full_small.mp4": _result(),
                "full_large.mp4": _result(),
            }
        )
        model.apply_frame_snapshot(
            crop_excluded=["keep_full.mp4"], review_flagged=["review.mp4"]
        )
        return model

    def test_ascending_follows_the_group_order(self) -> None:
        self.assertEqual(
            _names(self._model(), ACTIVE_FRAME_COLUMN, Qt.SortOrder.AscendingOrder),
            self.ascending,
        )

    def test_descending_reverses_groups_with_the_blank_row_last(self) -> None:
        self.assertEqual(
            _names(self._model(), ACTIVE_FRAME_COLUMN, Qt.SortOrder.DescendingOrder),
            [*reversed(self.ascending[:-1]), self.ascending[-1]],
        )



class ThreeColumnBlankLastTests(unittest.TestCase):
    """품질값, 축소 후보, 측정 지표 빈칸 행이 양방향 모두 마지막인지 검증"""

    def test_quality_value_blank_rows_sort_last_both_orders(self) -> None:
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(
            [
                make_eval(make_video(filename="q25.mp4"), output_cq=25.0),
                _ev("blank_a.mp4", encode=False),
                make_eval(make_video(filename="q18.mp4"), output_cq=18.0),
                _ev("blank_b.mp4", encode=False),
                make_eval(make_video(filename="q30.mp4"), output_cq=30.0),
            ],
            root_dir=_ROOT,
        )
        col = VideoTableModel.COL_QUALITY_VALUE
        self.assertEqual(
            _names(model, col, Qt.SortOrder.AscendingOrder),
            ["q18.mp4", "q25.mp4", "q30.mp4", "blank_a.mp4", "blank_b.mp4"],
        )
        self.assertEqual(
            _names(model, col, Qt.SortOrder.DescendingOrder),
            ["q30.mp4", "q25.mp4", "q18.mp4", "blank_a.mp4", "blank_b.mp4"],
        )

    def test_downscale_candidate_blank_rows_sort_last_both_orders(self) -> None:
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(
            [
                _ev("keep.mp4"),
                _ev("blank_none.mp4"),
                _ev("candidate1080.mp4"),
                _ev("unmeasurable.mp4"),
                _ev("crop_only.mp4"),
                _ev("candidate720.mp4"),
                _ev("blank_other.mp4"),
            ],
            root_dir=_ROOT,
        )
        model.set_frame_analysis_results(
            {
                "keep.mp4": _sort_result(candidate=None),
                "candidate1080.mp4": _sort_result(candidate="1080p"),
                "unmeasurable.mp4": _sort_result(candidate=None, unmeasurable=True),
                "crop_only.mp4": _sort_result(candidate=None, metric="", crop_only=True),
                "candidate720.mp4": _sort_result(candidate="720p"),
            }
        )
        col = VideoTableModel.COL_DOWNSCALE_CANDIDATE
        self.assertEqual(
            _names(model, col, Qt.SortOrder.AscendingOrder),
            [
                "unmeasurable.mp4",
                "keep.mp4",
                "candidate720.mp4",
                "candidate1080.mp4",
                "blank_none.mp4",
                "crop_only.mp4",
                "blank_other.mp4",
            ],
        )
        self.assertEqual(
            _names(model, col, Qt.SortOrder.DescendingOrder),
            [
                "candidate1080.mp4",
                "candidate720.mp4",
                "keep.mp4",
                "unmeasurable.mp4",
                "blank_none.mp4",
                "crop_only.mp4",
                "blank_other.mp4",
            ],
        )

    def test_quality_metric_blank_rows_sort_last_both_orders(self) -> None:
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(
            [
                _ev("vmaf.mp4"),
                _ev("blank_none.mp4"),
                _ev("ssim.mp4"),
                _ev("crop_only.mp4"),
                _ev("failed.mp4"),
                _ev("vmaf2.mp4"),
            ],
            root_dir=_ROOT,
        )
        model.set_frame_analysis_results(
            {
                "vmaf.mp4": _sort_result(metric="vmaf"),
                "ssim.mp4": _sort_result(metric="ssim"),
                "crop_only.mp4": _sort_result(metric="", candidate=None, crop_only=True),
                "failed.mp4": _sort_result(candidate=None, failed=True),
                "vmaf2.mp4": _sort_result(metric="vmaf"),
            }
        )
        col = VideoTableModel.COL_QUALITY_METRIC
        self.assertEqual(
            _names(model, col, Qt.SortOrder.AscendingOrder),
            [
                "ssim.mp4",
                "vmaf.mp4",
                "vmaf2.mp4",
                "blank_none.mp4",
                "crop_only.mp4",
                "failed.mp4",
            ],
        )
        self.assertEqual(
            _names(model, col, Qt.SortOrder.DescendingOrder),
            [
                "vmaf.mp4",
                "vmaf2.mp4",
                "ssim.mp4",
                "blank_none.mp4",
                "crop_only.mp4",
                "failed.mp4",
            ],
        )


class ZeroValueSortTests(unittest.TestCase):
    """0 정렬 값이 빈칸이 아니라 일반 값으로 정렬되는지 검증"""

    def test_rotate_zero_sorts_between_neighboring_angles(self) -> None:
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(
            [
                make_eval(make_video(filename="r90.mp4", rotate_type=90)),
                make_eval(make_video(filename="r270.mp4", rotate_type=270)),
                make_eval(make_video(filename="r0.mp4", rotate_type=0)),
            ],
            root_dir=_ROOT,
        )
        col = VideoTableModel.COL_ROTATE
        self.assertEqual(
            _names(model, col, Qt.SortOrder.AscendingOrder),
            ["r0.mp4", "r90.mp4", "r270.mp4"],
        )
        self.assertEqual(
            _names(model, col, Qt.SortOrder.DescendingOrder),
            ["r270.mp4", "r90.mp4", "r0.mp4"],
        )

    def test_saved_per_min_zero_sorts_between_negative_and_positive(self) -> None:
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(
            [
                make_eval(make_video(filename="zero.mp4"), expected_delta_mb=0.0),
                make_eval(make_video(filename="pos.mp4"), expected_delta_mb=120.0),
                make_eval(make_video(filename="neg.mp4"), expected_delta_mb=-60.0),
            ],
            root_dir=_ROOT,
        )
        col = VideoTableModel.COL_SAVED_PER_MIN
        self.assertEqual(
            _names(model, col, Qt.SortOrder.AscendingOrder),
            ["neg.mp4", "zero.mp4", "pos.mp4"],
        )
        self.assertEqual(
            _names(model, col, Qt.SortOrder.DescendingOrder),
            ["pos.mp4", "zero.mp4", "neg.mp4"],
        )


class FfmpegArgsUnsortableTests(unittest.TestCase):
    """인자 열이 정렬 값 없이 의도대로 정렬 불가 상태인지 검증"""

    def test_args_column_sort_leaves_load_order_and_has_no_sort_values(self) -> None:
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source([_ev("b.mp4"), _ev("a.mp4")], root_dir=_ROOT)
        col = VideoTableModel.COL_FFMPEG_ARGS
        for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
            self.assertEqual(_names(model, col, order), ["b.mp4", "a.mp4"])
            self.assertEqual(
                [model.get_sort_value(row, col) for row in range(model.rowCount())],
                [None, None],
            )


class MultiColumnBlankLastTests(unittest.TestCase):
    """두 열이 하위 정렬 키일 때도 각 동률 묶음 안에서 빈칸 행이 마지막인지 검증"""

    _ENCODE_ROWS: ClassVar[list[str]] = [
        "f30_done.mp4",
        "f30_failed.mp4",
        "f30_blank.mp4",
        "f60_done.mp4",
        "f60_failed.mp4",
        "f60_blank.mp4",
    ]

    def _encode_model(self) -> VideoTableModel:
        evals = [
            _ev("f30_done.mp4", fps=30.0),
            _ev("f30_failed.mp4", fps=30.0),
            _ev("f30_blank.mp4", fps=30.0, encode=False),
            _ev("f60_done.mp4", fps=60.0),
            _ev("f60_failed.mp4", fps=60.0),
            _ev("f60_blank.mp4", fps=60.0, encode=False),
        ]
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(evals, root_dir=_ROOT)
        book = EncodeBatchBook()
        book.start([_path(name) for name in self._ENCODE_ROWS if "blank" not in name])
        for name, state in (
            ("f30_done.mp4", EncodeState.DONE),
            ("f60_done.mp4", EncodeState.DONE),
            ("f30_failed.mp4", EncodeState.FAILED),
            ("f60_failed.mp4", EncodeState.FAILED),
        ):
            book.apply(_path(name), state)
        model.set_encode_book(book)
        return model

    def test_encode_state_keeps_blanks_last_inside_each_tie(self) -> None:
        encode = VideoTableModel.COL_ENCODE_STATE
        fps = VideoTableModel.COL_FPS
        self.assertEqual(
            _proxy_names(
                self._encode_model(),
                [(encode, Qt.SortOrder.AscendingOrder), (fps, Qt.SortOrder.AscendingOrder)],
            ),
            [
                "f30_failed.mp4",
                "f30_done.mp4",
                "f30_blank.mp4",
                "f60_failed.mp4",
                "f60_done.mp4",
                "f60_blank.mp4",
            ],
        )
        self.assertEqual(
            _proxy_names(
                self._encode_model(),
                [(encode, Qt.SortOrder.DescendingOrder), (fps, Qt.SortOrder.AscendingOrder)],
            ),
            [
                "f30_done.mp4",
                "f30_failed.mp4",
                "f30_blank.mp4",
                "f60_done.mp4",
                "f60_failed.mp4",
                "f60_blank.mp4",
            ],
        )
        self.assertEqual(
            _proxy_names(
                self._encode_model(),
                [(encode, Qt.SortOrder.AscendingOrder), (fps, Qt.SortOrder.DescendingOrder)],
            ),
            [
                "f60_failed.mp4",
                "f60_done.mp4",
                "f60_blank.mp4",
                "f30_failed.mp4",
                "f30_done.mp4",
                "f30_blank.mp4",
            ],
        )


    def _active_model(self) -> VideoTableModel:
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(
            [
                _ev("f30_sized.mp4", fps=30.0, encode=False),
                _ev("f30_full.mp4", fps=30.0, encode=False),
                _ev("f30_blank.mp4", fps=30.0, encode=False),
                _ev("f60_sized.mp4", fps=60.0, encode=False),
                _ev("f60_full.mp4", fps=60.0, encode=False),
                _ev("f60_blank.mp4", fps=60.0, encode=False),
            ],
            root_dir=_ROOT,
        )
        model.set_frame_analysis_results(
            {
                "f30_sized.mp4": _result(active=ActiveRegion(1280, 720, 0, 360, True)),
                "f30_full.mp4": _result(),
                "f60_sized.mp4": _result(active=ActiveRegion(1920, 1080, 0, 0, True)),
                "f60_full.mp4": _result(),
            }
        )
        return model

    def test_active_frame_keeps_blanks_last_inside_each_tie(self) -> None:
        fps = VideoTableModel.COL_FPS
        self.assertEqual(
            _proxy_names(
                self._active_model(),
                [(ACTIVE_FRAME_COLUMN, Qt.SortOrder.AscendingOrder), (fps, Qt.SortOrder.AscendingOrder)],
            ),
            [
                "f30_sized.mp4",
                "f30_full.mp4",
                "f30_blank.mp4",
                "f60_sized.mp4",
                "f60_full.mp4",
                "f60_blank.mp4",
            ],
        )
        self.assertEqual(
            _proxy_names(
                self._active_model(),
                [(ACTIVE_FRAME_COLUMN, Qt.SortOrder.DescendingOrder), (fps, Qt.SortOrder.AscendingOrder)],
            ),
            [
                "f30_full.mp4",
                "f30_sized.mp4",
                "f30_blank.mp4",
                "f60_full.mp4",
                "f60_sized.mp4",
                "f60_blank.mp4",
            ],
        )
        self.assertEqual(
            _proxy_names(
                self._active_model(),
                [(ACTIVE_FRAME_COLUMN, Qt.SortOrder.AscendingOrder), (fps, Qt.SortOrder.DescendingOrder)],
            ),
            [
                "f60_sized.mp4",
                "f60_full.mp4",
                "f60_blank.mp4",
                "f30_sized.mp4",
                "f30_full.mp4",
                "f30_blank.mp4",
            ],
        )


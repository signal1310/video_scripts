"""인코딩 상태와 활성 화면 열의 정렬 순서, 빈칸 마지막 규칙 검증"""

import os
import unittest
from typing import ClassVar

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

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
from src.gui.table.frame_analysis_columns import (
    ACTIVE_FRAME_COLUMN,
    ACTIVE_FRAME_SORT_RANK_BLANK,
)
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_columns import ENCODE_STATE_BLANK_SORT_RANK
from src.gui.table.table_model import VideoTableModel
from src.gui.table.table_row_store import (
    descending_sort_keys,
    is_blank_active_frame,
    is_blank_encode_state,
)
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
    """빈칸 판정과 내림차순 키 변환 검증"""

    def test_blank_predicates_follow_the_blank_ranks(self) -> None:
        self.assertTrue(is_blank_encode_state(ENCODE_STATE_BLANK_SORT_RANK))
        self.assertFalse(is_blank_encode_state(ENCODE_STATE_BLANK_SORT_RANK - 1))
        self.assertTrue(is_blank_active_frame((ACTIVE_FRAME_SORT_RANK_BLANK, 0)))
        self.assertFalse(is_blank_active_frame((ACTIVE_FRAME_SORT_RANK_BLANK - 1, 0)))

    def test_descending_keys_reverse_ranks_but_keep_blanks_last(self) -> None:
        keys = descending_sort_keys([0, 1, 2], [0, 1, 2], is_blank=lambda value: value == 2)
        self.assertEqual(keys, [(0, 0), (0, -1), (1, 0)])
        # - 순위 1이 먼저, 순위 0이 다음, 빈칸이 마지막
        self.assertEqual(sorted(range(3), key=keys.__getitem__), [1, 0, 2])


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


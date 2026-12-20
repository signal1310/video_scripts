"""작업 중 분류 설정이 바뀔 때 사라진 열 필터 선택 값 정리를 검증"""

import json
import os
import unittest
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.analysis.frame_analysis_runner import FrameAnalysisResult
from src.core.analysis.frame_crop_region import ActiveRegion
from src.core.config import ClassifierConfig
from src.core.messages import LABEL_FULL_FRAME_CELL
from src.core.models import ActiveFrame
from src.core.settings.ui_state import ColumnFilterSnapshot
from src.gui.table.column_filter_values import prune_stale_values
from src.gui.table.column_filters import ColumnFilterRule, rule_to_snapshot
from src.gui.table.frame_analysis_columns import (
    ACTIVE_FRAME_COLUMN,
    ACTIVE_FRAME_FAILED_TEXT,
    ACTIVE_FRAME_FULL_TEXT,
    ACTIVE_FRAME_KEEP_FULL_TEXT,
    CROP_REVIEW_TEXT,
)
from src.gui.table.numeric_buckets import NumericBucketKind, build_numeric_buckets, resolve_numeric_bucket
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_model import VideoTableModel
from src.gui.table.table_state_sync import apply_saved_filters
from tests._factories import make_eval, make_video

_APP = QApplication.instance() or QApplication([])
_LOGGER_NAME: str = "src.gui.table.column_filter_values"


def _build_proxy(config: ClassifierConfig) -> VideoSortFilterProxyModel:
    """과화질 판정 대상 영상 한 개를 담은 표 모델에 연결한 프록시 생성"""
    model = VideoTableModel(config=config)
    model.set_data_source(
        [make_eval(video=make_video(filename="a.mp4"))], root_dir="C:/work"
    )
    proxy = VideoSortFilterProxyModel()
    proxy.setSourceModel(model)
    return proxy


def _ratio_filter_key(config: ClassifierConfig, ratio: float) -> str:
    """측정 비트레이트 비율이 현재 설정에서 속하는 구간 키"""
    bucket = resolve_numeric_bucket(
        ratio, build_numeric_buckets(NumericBucketKind.RATIO, config)
    )
    assert bucket is not None
    return bucket.key


def _barred_result() -> FrameAnalysisResult:
    """화면 여백가 있는 활성 화면 결과. 전체 화면 유지 필터 확인에 씀"""
    return FrameAnalysisResult(
        active_region=ActiveRegion(734, 444, 593, 138, True),
        metric_used="vmaf",
        vmaf_model="vmaf_v0.6.1",
        tier_scores=(),
        candidate_tier=None,
        valid_segment_count=5,
        total_segment_count=5,
        unmeasurable=False,
        is_vr_protected=False,
    )


def _full_frame_result() -> FrameAnalysisResult:
    """화면 여백이 없어 활성 화면이 원본 전체인 결과. `전체` 필터 확인에 씀"""
    return FrameAnalysisResult(
        active_region=ActiveRegion(1280, 720, 0, 0, False),
        metric_used="vmaf",
        vmaf_model="vmaf_v0.6.1",
        tier_scores=(),
        candidate_tier=None,
        valid_segment_count=5,
        total_segment_count=5,
        unmeasurable=False,
        is_vr_protected=False,
    )


class ConfigChangePruneTests(unittest.TestCase):
    """설정 변경으로 구간 키가 사라져도 활성 열 필터가 표를 비우지 않는지 검증"""

    def test_stale_bucket_key_is_dropped_when_the_config_changes(self) -> None:
        """과화질 배수를 3.0으로 바꿔 구간 키가 사라져도 행이 남고 필터가 꺼지는지 검증"""
        base = ClassifierConfig()
        proxy = _build_proxy(base)
        key = _ratio_filter_key(base, 2.0)
        proxy.set_column_filter(
            VideoTableModel.COL_RATIO,
            ColumnFilterRule(selected_values=frozenset({key})),
        )
        self.assertEqual(proxy.rowCount(), 1)
        changes: list[bool] = []
        proxy.column_filters_changed.connect(lambda: changes.append(True))
        changed = replace(
            base, thresholds=replace(base.thresholds, over_bitrate_ratio=3.0)
        )
        with self.assertLogs(_LOGGER_NAME, level="INFO") as logs:
            proxy.sourceModel().set_config(changed)  # type: ignore[union-attr]
        self.assertEqual(proxy.rowCount(), 1)
        self.assertIsNone(proxy.get_column_filter(VideoTableModel.COL_RATIO))
        self.assertEqual(proxy.active_column_filter_count(), 0)
        self.assertIn("비트레이트 비율", logs.output[0])
        # - 필터가 꺼진 사실을 창이 저장 상태에 반영하도록 변경 신호를 냄
        self.assertTrue(changes)

    def test_numeric_bounds_survive_when_every_bucket_key_is_dropped(self) -> None:
        """구간 키가 모두 사라져도 수치 범위는 남겨 필터가 유지되는지 검증"""
        base = ClassifierConfig()
        proxy = _build_proxy(base)
        key = _ratio_filter_key(base, 2.0)
        proxy.set_column_filter(
            VideoTableModel.COL_RATIO,
            ColumnFilterRule(
                selected_values=frozenset({key}),
                min_value=1.5,
                max_value=3.0,
                include_null=False,
            ),
        )
        changed = replace(
            base, thresholds=replace(base.thresholds, over_bitrate_ratio=3.0)
        )
        with self.assertLogs(_LOGGER_NAME, level="INFO"):
            proxy.sourceModel().set_config(changed)  # type: ignore[union-attr]
        rule = proxy.get_column_filter(VideoTableModel.COL_RATIO)
        self.assertIsNotNone(rule)
        assert rule is not None
        self.assertIsNone(rule.selected_values)
        self.assertEqual(rule.min_value, 1.5)
        self.assertEqual(rule.max_value, 3.0)
        self.assertFalse(rule.include_null)
        self.assertEqual(proxy.rowCount(), 1)

    def test_bucket_key_that_still_exists_survives_a_config_change(self) -> None:
        """수치 구간 키를 만들지 않는 설정 변경은 구간 필터를 그대로 두는지 검증"""
        base = ClassifierConfig()
        proxy = _build_proxy(base)
        key = _ratio_filter_key(base, 2.0)
        rule = ColumnFilterRule(selected_values=frozenset({key}))
        proxy.set_column_filter(VideoTableModel.COL_RATIO, rule)
        changed = replace(
            base, thresholds=replace(base.thresholds, keyframe_interval_sec=5.0)
        )
        with self.assertNoLogs(_LOGGER_NAME, level="INFO"):
            proxy.sourceModel().set_config(changed)  # type: ignore[union-attr]
        self.assertEqual(proxy.get_column_filter(VideoTableModel.COL_RATIO), rule)
        self.assertEqual(proxy.rowCount(), 1)

    def test_live_and_stale_bucket_keys_keep_only_the_live_one(self) -> None:
        """여러 구간 키 중 새 설정에도 있는 키만 남아 필터가 유지되는지 검증"""
        base = ClassifierConfig()
        proxy = _build_proxy(base)
        stale = _ratio_filter_key(base, 2.0)
        live = _ratio_filter_key(base, 0.5)
        self.assertNotEqual(stale, live)
        proxy.set_column_filter(
            VideoTableModel.COL_RATIO,
            ColumnFilterRule(selected_values=frozenset({stale, live})),
        )
        changed = replace(
            base, thresholds=replace(base.thresholds, over_bitrate_ratio=3.0)
        )
        with self.assertLogs(_LOGGER_NAME, level="INFO"):
            proxy.sourceModel().set_config(changed)  # type: ignore[union-attr]
        rule = proxy.get_column_filter(VideoTableModel.COL_RATIO)
        self.assertIsNotNone(rule)
        assert rule is not None
        self.assertEqual(rule_to_snapshot(rule).selected_values, (live,))
        # - 2.0 비율 행이 3.0 이상 구간으로 옮겨 가 더는 선택 구간에 들지 않음
        self.assertEqual(proxy.rowCount(), 0)


class ActiveFrameFilterValueTests(unittest.TestCase):
    """활성 화면 열 필터가 현재 표시 문구를 사라진 값으로 버리지 않는지 검증"""

    def test_failed_detection_label_is_kept(self) -> None:
        """감지 실패 문구만 고른 필터가 복원, 설정 변경에서 살아남는지 검증"""
        snapshot = ColumnFilterSnapshot(selected_values=(ACTIVE_FRAME_FAILED_TEXT,))
        kept = prune_stale_values(snapshot, ACTIVE_FRAME_COLUMN, None)
        self.assertIsNotNone(kept)
        assert kept is not None
        self.assertEqual(kept.selected_values, (ACTIVE_FRAME_FAILED_TEXT,))

    def test_failed_detection_label_survives_with_full_text(self) -> None:
        """감지 실패 문구와 닫힌 문구를 함께 고른 필터가 모두 남는지 검증"""
        snapshot = ColumnFilterSnapshot(
            selected_values=(ACTIVE_FRAME_FAILED_TEXT, ACTIVE_FRAME_FULL_TEXT)
        )
        kept = prune_stale_values(snapshot, ACTIVE_FRAME_COLUMN, None)
        self.assertEqual(
            None if kept is None else kept.selected_values,
            (ACTIVE_FRAME_FAILED_TEXT, ACTIVE_FRAME_FULL_TEXT),
        )


    def test_review_name_survives_restore_with_its_size(self) -> None:
        """여백 확인 필요 값이 저장 필터 복원에서 크기와 함께 유지되는지 검증"""
        snapshot = ColumnFilterSnapshot(selected_values=(CROP_REVIEW_TEXT, "1836x1008"))
        kept = prune_stale_values(snapshot, ACTIVE_FRAME_COLUMN, None)
        assert kept is not None
        self.assertEqual(kept.selected_values, (CROP_REVIEW_TEXT, "1836x1008"))

    def test_review_name_alone_is_kept(self) -> None:
        """여백 확인 필요 값만 고른 필터도 복원에서 버리지 않는지 검증"""
        snapshot = ColumnFilterSnapshot(selected_values=(CROP_REVIEW_TEXT,))
        kept = prune_stale_values(snapshot, ACTIVE_FRAME_COLUMN, None)
        assert kept is not None
        self.assertEqual(kept.selected_values, (CROP_REVIEW_TEXT,))

    def test_keep_full_text_survives_restore(self) -> None:
        """전체 화면 유지 값이 저장 필터 복원에서 사라지지 않는지 검증"""
        snapshot = ColumnFilterSnapshot(selected_values=(ACTIVE_FRAME_KEEP_FULL_TEXT,))
        kept = prune_stale_values(snapshot, ACTIVE_FRAME_COLUMN, None)
        assert kept is not None
        self.assertEqual(kept.selected_values, (ACTIVE_FRAME_KEEP_FULL_TEXT,))

    def test_keep_full_text_is_dropped_when_crop_is_off(self) -> None:
        """잘라내기 설정이 꺼져 전체 화면 유지 문구가 사라지면 그 값을 버리는지 검증"""
        config = ClassifierConfig()
        config.encode.crop_black_bars = False
        snapshot = ColumnFilterSnapshot(selected_values=(ACTIVE_FRAME_KEEP_FULL_TEXT,))
        self.assertIsNone(prune_stale_values(snapshot, ACTIVE_FRAME_COLUMN, config))

    def test_keep_full_text_survives_while_crop_is_on(self) -> None:
        """잘라내기 설정이 켜져 있으면 전체 화면 유지 값을 그대로 두는지 검증"""
        snapshot = ColumnFilterSnapshot(selected_values=(ACTIVE_FRAME_KEEP_FULL_TEXT,))
        kept = prune_stale_values(snapshot, ACTIVE_FRAME_COLUMN, ClassifierConfig())
        assert kept is not None
        self.assertEqual(kept.selected_values, (ACTIVE_FRAME_KEEP_FULL_TEXT,))


class KeepFullFilterConfigChangeTests(unittest.TestCase):
    """잘라내기 설정을 끄면 전체 화면 유지 필터가 사라져 표가 비지 않는지 검증"""

    def test_keep_full_filter_is_dropped_when_crop_is_turned_off(self) -> None:
        """전체 화면 유지 필터가 걸린 채 잘라내기를 끄면 필터를 버리고 행을 남기는지 검증"""
        base = ClassifierConfig()
        model = VideoTableModel(config=base)
        model.set_data_source(
            [make_eval(video=make_video(filename="a.mp4"))], root_dir="C:/work"
        )
        model.set_frame_analysis_results({"a.mp4": _barred_result()})
        model.apply_frame_snapshot(crop_excluded=["a.mp4"])
        proxy = VideoSortFilterProxyModel()
        proxy.setSourceModel(model)
        proxy.set_column_filter(
            ACTIVE_FRAME_COLUMN,
            ColumnFilterRule(selected_values=frozenset({ACTIVE_FRAME_KEEP_FULL_TEXT})),
        )
        self.assertEqual(proxy.rowCount(), 1)
        changed = replace(base, encode=replace(base.encode, crop_black_bars=False))
        with self.assertLogs(_LOGGER_NAME, level="INFO"):
            model.set_config(changed)
        self.assertIsNone(proxy.get_column_filter(ACTIVE_FRAME_COLUMN))
        self.assertEqual(proxy.rowCount(), 1)

    def test_unrelated_text_is_still_dropped(self) -> None:
        """여백 확인 필요가 유효 값이 되어도 다른 임의 문구는 그대로 버리는지 검증"""
        snapshot = ColumnFilterSnapshot(selected_values=("사라진 값",))
        self.assertIsNone(prune_stale_values(snapshot, ACTIVE_FRAME_COLUMN, None))


class LegacyFullFrameFilterRestoreTests(unittest.TestCase):
    """예전 `-` 값으로 저장한 필터가 `전체`와 같은 행을 남기는지 검증"""

    def test_active_frame_dash_is_renamed_to_full_frame(self) -> None:
        snapshot = ColumnFilterSnapshot(selected_values=("-",))
        kept = prune_stale_values(snapshot, ACTIVE_FRAME_COLUMN, None)
        assert kept is not None
        self.assertEqual(kept.selected_values, (ACTIVE_FRAME_FULL_TEXT,))

    def test_output_res_dash_is_renamed_to_full_frame(self) -> None:
        snapshot = ColumnFilterSnapshot(selected_values=("-",))
        kept = prune_stale_values(snapshot, VideoTableModel.COL_OUTPUT_RES, None)
        assert kept is not None
        self.assertEqual(kept.selected_values, (LABEL_FULL_FRAME_CELL,))

    def test_restored_dash_filter_matches_the_same_rows_as_full_frame(self) -> None:
        """`-`를 담아 저장한 필터가 `전체` 필터와 같은 행을 남기는지 검증"""
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(
            [
                make_eval(video=make_video(filename="a.mp4")),
                make_eval(
                    video=make_video(filename="b.mp4", width=1920, height=1080),
                    active_frame=ActiveFrame(1600, 1000, 260, 40),
                ),
            ],
            root_dir="C:/work",
        )
        model.set_frame_analysis_results(
            {"a.mp4": _full_frame_result(), "b.mp4": _barred_result()}
        )
        rows: list[int] = []
        for column, value in (
            ("output_res", "-"),
            ("output_res", LABEL_FULL_FRAME_CELL),
            ("active_frame", "-"),
            ("active_frame", ACTIVE_FRAME_FULL_TEXT),
        ):
            proxy = VideoSortFilterProxyModel()
            proxy.setSourceModel(model)
            apply_saved_filters(
                proxy,
                {column: ColumnFilterSnapshot(selected_values=(value,))},
            )
            rows.append(proxy.rowCount())
        # - 예전 `-`는 `전체`로 옮겨진 뒤 같은 행을 남김(출력 해상도는 크기가 바뀌지 않은 행 전체)
        self.assertEqual(rows[0], rows[1])
        self.assertEqual(rows[2], rows[3])
        self.assertEqual(rows[2], 1)


class BlankEnumFilterRestoreTests(unittest.TestCase):
    """빈칸을 고른 표지 이미지와 인터레이스 필터가 복원에서 사라지지 않는지 검증"""

    def test_blank_only_value_survives_restore(self) -> None:
        """빈칸만 고른 필터가 닫힌 값 집합 정리에서 통째로 사라지지 않음"""
        for col in (VideoTableModel.COL_COVER_IMAGE, VideoTableModel.COL_INTERLACED):
            with self.subTest(col=col):
                snapshot = ColumnFilterSnapshot(selected_values=("",))
                kept = prune_stale_values(snapshot, col, None)
                assert kept is not None
                self.assertEqual(kept.selected_values, ("",))

    def test_blank_and_yes_values_survive_restore(self) -> None:
        """빈칸과 예를 함께 고른 필터가 복원에서 빈칸을 잃지 않음"""
        for col in (VideoTableModel.COL_COVER_IMAGE, VideoTableModel.COL_INTERLACED):
            with self.subTest(col=col):
                snapshot = ColumnFilterSnapshot(selected_values=("", "예"))
                kept = prune_stale_values(snapshot, col, ClassifierConfig())
                assert kept is not None
                self.assertEqual(kept.selected_values, ("", "예"))

    def test_restored_blank_filter_matches_only_blank_rows(self) -> None:
        """apply_saved_filters로 복원한 빈칸 필터가 빈칸 행만 남기고 유지되는지 검증"""
        summary = json.dumps([
            {"kind": "video", "codec": "h264", "attached_pic": False, "field_order": "progressive"}
        ])
        model = VideoTableModel(config=ClassifierConfig())
        model.set_data_source(
            [
                make_eval(video=make_video(filename="known.mp4", stream_summary=summary)),
                make_eval(video=make_video(filename="unknown.mp4", stream_summary="")),
            ],
            root_dir="C:/work",
        )
        proxy = VideoSortFilterProxyModel()
        proxy.setSourceModel(model)
        changes = apply_saved_filters(
            proxy,
            {
                "interlaced": ColumnFilterSnapshot(selected_values=("",)),
                "cover_image": ColumnFilterSnapshot(selected_values=("", "예")),
            },
        )
        self.assertEqual(changes, {})
        rule = proxy.get_column_filter(VideoTableModel.COL_INTERLACED)
        assert rule is not None
        self.assertEqual(rule.selected_values, frozenset({""}))
        cover_rule = proxy.get_column_filter(VideoTableModel.COL_COVER_IMAGE)
        assert cover_rule is not None
        self.assertEqual(cover_rule.selected_values, frozenset({"", "예"}))
        self.assertEqual(proxy.rowCount(), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

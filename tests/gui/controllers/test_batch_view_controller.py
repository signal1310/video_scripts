"""메인 표의 이번 배치 임시 보기: 범위, 스냅샷, 복원, 작업 폴더 전환 검증"""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel

from src.core.config import ClassifierConfig
from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.encode.encode_state import EncodeState
from src.core.models import QualityZone, SummaryReport
from src.core.settings.app_state import load_app_state
from src.core.settings.ui_state import GROUP_BY_FOLDER, GROUP_BY_NONE
from src.core.smart_action import SmartAction
from src.core.workspace_paths import resolve_source_filepath
from src.gui.constants import PRESET_ENCODE, PRESET_QUALITY
from src.gui.controllers import session_persistence as persistence_module
from src.gui.controllers.batch_view_controller import BatchViewCoordinator, batch_summary_text
from src.gui.encode.batch_view_banner import BANNER_TITLE_OBJECT_NAME, BANNER_TITLE_TEMPLATE, BatchViewBanner
from src.gui.main_window import MainWindow
from src.gui.table.column_filters import ColumnFilterRule
from src.gui.table.column_layout_state import capture_column_state
from src.gui.table.table_grouping import filename_at_row
from src.gui.table.table_model import VideoTableModel
from src.service.analysis_store import AnalysisStore, load_table_view_state
from src.service.analysis_table_records import (
    VIEW_STATE_FOCUS_FILENAME_KEY,
    VIEW_STATE_VIEW_FILTERS_KEY,
)
from src.service.session import ClassifierSession, normalize_root_key
from tests._factories import make_eval, make_report, make_video
from tests._gui_helpers import GuiTestCase, isolate_app_state

_APP = QApplication.instance() or QApplication([])
_BATCH_NAMES: tuple[str, ...] = ("b1.mp4", "b2.mp4", "b3.mp4")


class BatchViewCoordinatorTests(GuiTestCase):
    """임시 보기의 범위, 첫 화면 정렬, 스냅샷 보존, 복원과 폴더 전환을 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        isolate_app_state(self, self.root)
        store = AnalysisStore(os.path.join(self.root, "data", "analysis.sqlite3"))
        classifier = ClassifierSession(root_dir=self.root, config=ClassifierConfig(), store=store)
        self.window = MainWindow(classifier=classifier)
        self.addCleanup(self.window.close)
        self.batch_evals = [make_eval(video=make_video(filename=name)) for name in _BATCH_NAMES]
        # - 배치 밖의 대상 후보와 판정 제외 행은 범위에서 빠져야 함
        self.outside = [
            make_eval(video=make_video(filename="candidate.mp4")),
            make_eval(
                video=make_video(filename="passed.mp4"),
                smart_action=SmartAction.PASS_OPTIMAL,
                quality_zone=QualityZone.OPTIMAL,
                bitrate_ratio=1.0,
            ),
        ]
        self.window.table_model.set_data_source(
            [*self.batch_evals, *self.outside], root_dir=self.root, config=ClassifierConfig()
        )
        self.book = EncodeBatchBook()
        self.book.start(resolve_source_filepath(self.root, name) for name in _BATCH_NAMES)
        self.window.table_model.set_encode_book(self.book)
        self.coordinator = BatchViewCoordinator(
            self.window, self.window, self.window._session, self.window._update_filter_count_label
        )

    def _batch_path(self, name: str) -> str:
        return resolve_source_filepath(self.root, name)

    def _visible_names(self) -> list[str]:
        return [ev.video.filename for ev in self.window.proxy_model.iter_visible_evaluations()]

    def _banner(self) -> BatchViewBanner:
        banner = self.window.findChild(BatchViewBanner)
        assert banner is not None
        return banner

    def _set_current_filename(self, filename: str) -> None:
        view = self.window.table_view
        row = next(
            row
            for row in range(view.group_model.rowCount())
            if filename_at_row(view, row) == filename
        )
        view.set_current_row(row)
        _APP.processEvents()

    def _report(self) -> SummaryReport:
        return make_report([*self.batch_evals, *self.outside], root_dir=self.root)

    def _collapse_groups(self) -> None:
        grouping = self.window.table_display.row_grouping
        assert grouping is not None
        grouping.apply_group_by(GROUP_BY_FOLDER)
        _APP.processEvents()
        self.window.table_view.group_model.collapse_all_groups()
        _APP.processEvents()

    def _prepare_ordinary_view(self) -> None:
        """평소 보기를 사용자 지정 상태로 만들어 두고 스냅샷 기준으로 씀"""
        self.window.table_display.apply_preset(PRESET_QUALITY)
        self.window.filter_bar.sync_filter_state(search="b1", exception_tokens=[])
        self.window.proxy_model.set_search_text("b1")
        self.window.proxy_model.set_column_filter(
            VideoTableModel.COL_CODEC, ColumnFilterRule(selected_values=frozenset({"h264"}))
        )
        self.window.proxy_model.sort(VideoTableModel.COL_NAME, Qt.SortOrder.DescendingOrder)
        self.window.table_view.select_filenames({"b1.mp4"})

    def test_show_limits_rows_to_batch_paths_and_sorts_by_encode_state(self) -> None:
        """임시 보기가 배치 원본 경로만 남기고 인코딩 상태 오름차순, 맨 위 위치로 전환하는지 검증"""
        self._prepare_ordinary_view()
        self.book.apply(self._batch_path("b2.mp4"), EncodeState.FAILED)
        self.book.apply(self._batch_path("b1.mp4"), EncodeState.RUNNING)
        self.book.apply(self._batch_path("b3.mp4"), EncodeState.PENDING)
        self.window.table_model.set_encode_book(self.book)

        self.coordinator.show(self.book)

        self.assertTrue(self.coordinator.is_active)
        self.assertTrue(self.window.proxy_model.path_scope_active)
        # - 배치 밖 대상 후보와 판정 제외 행은 범위에서 빠짐
        self.assertEqual(self._visible_names(), ["b2.mp4", "b1.mp4", "b3.mp4"])
        self.assertEqual(self.window.proxy_model.active_column_filter_count(), 0)
        self.assertEqual(self.window.filter_bar.search_edit.text(), "")
        self.assertEqual(self.window.table_display.displayed_preset(), PRESET_ENCODE)
        vertical = self.window.table_view.verticalScrollBar()
        assert vertical is not None
        self.assertEqual(vertical.value(), 0)
        banner = self._banner()
        self.assertFalse(banner.isHidden())
        title = banner.findChild(QLabel, BANNER_TITLE_OBJECT_NAME)
        assert title is not None
        self.assertEqual(title.text(), BANNER_TITLE_TEMPLATE.format(count=3))
        self.assertEqual(batch_summary_text(self.book), "대기 1, 진행 중 1, 실패 1")

    def test_reenter_keeps_snapshot_and_temporary_edits(self) -> None:
        """같은 임시 보기를 다시 열면 스냅샷을 새로 만들지 않고 임시 변경을 유지하는지 검증"""
        self._prepare_ordinary_view()
        self.coordinator.show(self.book)
        snapshot = self.coordinator.snapshot
        self.window.proxy_model.set_search_text("b2")
        self.window.table_display.apply_preset(PRESET_QUALITY)

        self.coordinator.show(self.book)

        self.assertIs(self.coordinator.snapshot, snapshot)
        self.assertEqual(self.window.proxy_model.search_text, "b2")
        self.assertEqual(self.window.table_display.displayed_preset(), PRESET_QUALITY)
        self.assertFalse(self._banner().isHidden())

    def test_restore_returns_the_saved_view(self) -> None:
        """복원이 범위를 풀고 열 프리셋, 검색, 열 필터, 정렬, 선택을 원래대로 되돌리는지 검증"""
        self._prepare_ordinary_view()
        self.coordinator.show(self.book)
        self.window.proxy_model.set_search_text("b2")
        self.window.table_display.apply_preset(PRESET_ENCODE)

        self.coordinator.restore()

        self.assertFalse(self.coordinator.is_active)
        self.assertFalse(self.window.proxy_model.path_scope_active)
        # - 평소 검색어 "b1"이 되살아나 범위 밖 행도 그 검색 조건대로 다시 거름
        self.assertEqual(self._visible_names(), ["b1.mp4"])
        source = self.window.proxy_model.sourceModel()
        assert source is not None
        self.assertEqual(source.rowCount(), 5)
        self.assertEqual(self.window.filter_bar.search_edit.text(), "b1")
        self.assertEqual(self.window.proxy_model.search_text, "b1")
        self.assertEqual(self.window.proxy_model.active_column_filter_count(), 1)
        self.assertEqual(self.window.proxy_model.sort_stack, [(VideoTableModel.COL_NAME, Qt.SortOrder.DescendingOrder)])
        self.assertEqual(self.window.table_display.displayed_preset(), PRESET_QUALITY)
        self.assertEqual(self.window.table_view.get_selected_filenames(), {"b1.mp4"})
        self.assertTrue(self._banner().isHidden())
        self.assertFalse(self.window._session.view_override_active)



    def test_restore_keeps_normal_focus_memory_and_saves_it(self) -> None:
        """접힌 그룹과 포커스 A가 있는 평소 보기에서 임시 보기가 B를 기억해도 복원과 저장은 A를 유지"""
        self._set_current_filename("b1.mp4")
        self._collapse_groups()
        view = self.window.table_view
        self.assertEqual(view.focused_video_filename, "b1.mp4")

        self.coordinator.show(self.book)
        self._set_current_filename("b2.mp4")
        self.assertEqual(view.focused_video_filename, "b2.mp4")

        self.coordinator.restore()

        self.assertEqual(view.focused_video_filename, "b1.mp4")
        self.assertTrue(
            all(
                view.group_model.is_group_row(row)
                for row in range(view.group_model.rowCount())
            )
        )
        self.window._session.persistence.save_window_state(
            self.window, view, report=self._report()
        )
        self.assertEqual(load_app_state().ui.layout.table_current_filename, "b1.mp4")
        record = load_table_view_state(normalize_root_key(self.root))
        self.assertEqual(record[VIEW_STATE_FOCUS_FILENAME_KEY], "b1.mp4")

    def test_restore_keeps_the_visible_normal_current_video_and_saves_it(self) -> None:
        """묶기와 필터가 없는 평소 보기에서 임시 보기의 클릭이 현재 행과 저장값을 덮지 않음"""
        view = self.window.table_view
        self.assertEqual(view.group_model.group_by, GROUP_BY_NONE)
        self._set_current_filename("b1.mp4")
        self.assertEqual(view.focused_video_filename, "b1.mp4")

        self.coordinator.show(self.book)
        self._set_current_filename("b2.mp4")
        self.assertEqual(view.focused_video_filename, "b2.mp4")

        self.coordinator.restore()

        self.assertEqual(filename_at_row(view, view.currentIndex().row()), "b1.mp4")
        self.assertEqual(view.focused_video_filename, "b1.mp4")
        self.window._session.persistence.save_window_state(
            self.window, view, report=self._report()
        )
        self.assertEqual(load_app_state().ui.layout.table_current_filename, "b1.mp4")
        record = load_table_view_state(normalize_root_key(self.root))
        self.assertEqual(record[VIEW_STATE_FOCUS_FILENAME_KEY], "b1.mp4")

    def test_restore_keeps_empty_normal_focus_empty(self) -> None:
        """평소 보기 포커스 기억이 비어 있으면 임시 보기의 클릭이 남지 않고 복원 뒤에도 비어 있음"""
        self._collapse_groups()
        view = self.window.table_view
        self.assertEqual(view.focused_video_filename, "")

        self.coordinator.show(self.book)
        self._set_current_filename("b2.mp4")
        self.assertEqual(view.focused_video_filename, "b2.mp4")

        self.coordinator.restore()

        self.assertEqual(view.focused_video_filename, "")
        self.window._session.persistence.save_window_state(
            self.window, view, report=self._report()
        )
        self.assertEqual(load_app_state().ui.layout.table_current_filename, "")
        record = load_table_view_state(normalize_root_key(self.root))
        self.assertNotEqual(record.get(VIEW_STATE_FOCUS_FILENAME_KEY), "b2.mp4")

    def test_temporary_edits_do_not_reach_saved_settings(self) -> None:
        """임시 보기의 검색, 정렬, 열 필터, 프리셋 변경이 저장 상태와 프리셋 배치를 덮지 않는지 검증"""
        self._prepare_ordinary_view()
        self.window._session.persistence.sync_filters_to_state(self.window.filter_bar)
        saved_search = self.window._session.view_filters.search
        saved_columns = dict(self.window._session.view_filters.columns)
        saved_sort = list(self.window._session.view_filters.sort_keys)
        self.coordinator.show(self.book)

        self.window.filter_bar.search_edit.setText("b2")
        self.window._session.persistence.sync_filters_to_state(self.window.filter_bar)
        self.window._session.persistence.sync_sort_keys(self.window.proxy_model)
        self.window._session.persistence.sync_column_filters(self.window.proxy_model)

        self.assertEqual(self.window._session.view_filters.search, saved_search)
        self.assertEqual(dict(self.window._session.view_filters.columns), saved_columns)
        self.assertEqual(list(self.window._session.view_filters.sort_keys), saved_sort)
        self.assertEqual(self.window._session.state.ui.layout.column_preset, PRESET_QUALITY)
        self.assertNotIn(PRESET_ENCODE, self.window._session.state.ui.layout.column_preset_layouts)

    def test_batch_view_override_never_reads_or_writes_the_folder_record(self) -> None:
        """임시 보기 진입부터 복원, 버리기까지 임시 편집과 조작이 폴더 보기 상태 레코드를 읽거나 쓰지 않음"""
        self._prepare_ordinary_view()
        persistence = self.window._session.persistence
        persistence.snapshot_folder_view_state(
            self.window.filter_bar, self.window.proxy_model, self.window.table_view
        )
        persistence.flush_folder_view_state()
        key = normalize_root_key(self.root)
        baseline = load_table_view_state(key)
        self.assertIn(VIEW_STATE_VIEW_FILTERS_KEY, baseline)
        with (
            mock.patch.object(
                persistence_module,
                "save_table_view_state",
                side_effect=AssertionError("임시 보기 중 레코드 쓰기"),
            ),
            mock.patch.object(
                persistence_module,
                "load_table_view_state",
                side_effect=AssertionError("임시 보기 중 레코드 읽기"),
            ),
        ):
            self.coordinator.show(self.book)
            self.window.filter_bar.search_edit.setText("temp")
            self.window.filter_bar.flush_pending()
            self.window.proxy_model.set_column_filter(
                VideoTableModel.COL_CODEC,
                ColumnFilterRule(selected_values=frozenset({"hevc"})),
            )
            self.window.proxy_model.sort(VideoTableModel.COL_BITRATE, Qt.SortOrder.AscendingOrder)
            self.window.filter_bar.chip_filters_changed.emit(True, False)
            self.coordinator.restore()

            self.coordinator.show(self.book)
            self.window.proxy_model.set_search_text("other")
            self.window.filter_bar.chip_filters_changed.emit(False, True)
            self.coordinator.discard()

        self.assertEqual(load_table_view_state(key), baseline)
        self.assertEqual(self.window._session.view_filters.search, "b1")
        self.assertEqual(self.window._session.view_filters.sort_keys, [("name", False)])
        self.assertIn("codec", self.window._session.view_filters.columns)

    def test_recursive_toggle_during_temporary_view_keeps_temporary_filters(self) -> None:
        """같은 루트의 하위 폴더 포함 전환이 임시 보기 위에 평소 필터와 묶기를 다시 적용하지 않는지 검증"""
        self._prepare_ordinary_view()
        grouping = self.window.table_display.row_grouping
        assert grouping is not None
        grouping.apply_group_by(GROUP_BY_FOLDER)
        self.coordinator.show(self.book)
        self.assertTrue(self.window._session.view_override_active)
        temporary_sort = list(self.window.proxy_model.sort_stack)
        self.assertEqual(
            temporary_sort[0], (VideoTableModel.COL_ENCODE_STATE, Qt.SortOrder.AscendingOrder)
        )

        with mock.patch.object(self.window._restore_flow, "start"):
            self.window._on_recursive_toggled(True)
        _APP.processEvents()

        self.assertTrue(self.coordinator.is_active)
        self.assertTrue(self.window._session.view_override_active)
        self.assertTrue(self.window.proxy_model.path_scope_active)
        self.assertEqual(self.window.filter_bar.search_edit.text(), "")
        self.assertEqual(self.window.proxy_model.search_text, "")
        self.assertEqual(self.window.proxy_model.active_column_filter_count(), 0)
        self.assertEqual(self.window.proxy_model.sort_stack, temporary_sort)
        self.assertEqual(grouping.group_by, "")
        self.assertFalse(self.window.filter_bar.review_filter_enabled)
        self.assertFalse(self.window.proxy_model.review_only)

    def test_folder_change_discards_scope_banner_and_snapshot(self) -> None:
        """작업 폴더가 바뀌면 스냅샷을 버리고 범위와 막대를 걷되 평소 열 배치를 되돌리는지 검증"""
        self._prepare_ordinary_view()
        self.coordinator.show(self.book)
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)

        self.window.table_model.set_data_source([], root_dir=other.name, config=ClassifierConfig())

        self.assertFalse(self.coordinator.is_active)
        self.assertIsNone(self.coordinator.snapshot)
        self.assertFalse(self.window.proxy_model.path_scope_active)
        self.assertTrue(self._banner().isHidden())
        self.assertEqual(self.window.table_display.displayed_preset(), PRESET_QUALITY)
        self.assertFalse(self.window._session.view_override_active)

    def test_completion_keeps_the_open_view_until_restore(self) -> None:
        """조회한 배치가 끝나도 열린 임시 보기와 마지막 상태 요약을 그대로 두는지 검증"""
        self.coordinator.show(self.book)
        for name in _BATCH_NAMES:
            self.book.apply(self._batch_path(name), EncodeState.DONE)
        self.window.table_model.set_encode_book(self.book)

        self.coordinator.update(self.book)

        self.assertTrue(self.coordinator.is_active)
        self.assertFalse(self._banner().isHidden())
        self.assertIn("완료 3", batch_summary_text(self.book))

    def test_show_flushes_a_pending_search_before_locking_the_state(self) -> None:
        """입력 직후 들어온 검색어를 잠금 전에 평소 검색으로 저장하는지 검증"""
        self.window.filter_bar.search_edit.setText("b2")

        self.coordinator.show(self.book)

        self.assertEqual(self.window._session.view_filters.search, "b2")

    def test_restore_returns_the_chip_filters_and_compact_mode(self) -> None:
        """복원이 평소 칩 필터와 좁게 보기를 화면에 되돌리는지 검증"""
        self.window.filter_bar.set_review_flagged_count(1)
        self.window.filter_bar.btn_review_filter.setChecked(True)
        self.window.table_display.set_compact(True)
        self.coordinator.show(self.book)
        self.window.filter_bar.btn_review_filter.setChecked(False)
        self.window.table_display.set_compact(False)

        self.coordinator.restore()

        self.assertTrue(self.window.filter_bar.review_filter_enabled)
        self.assertTrue(self.window.proxy_model.chip_filter_active)
        self.assertTrue(self.window.filter_bar.is_compact())

    def test_restore_leaves_chip_off_when_its_target_disappeared(self) -> None:
        """임시 보기 동안 칩 대상이 0이 되면 복원해도 칩과 프록시가 함께 꺼진 채로 남는지 검증"""
        self._prepare_ordinary_view()
        self.window.filter_bar.set_review_flagged_count(1)
        self.window.filter_bar.btn_review_filter.setChecked(True)
        self.assertTrue(self.window.proxy_model.chip_filter_active)
        self.coordinator.show(self.book)
        self.assertFalse(self.window.filter_bar.review_filter_enabled)

        # - 배치 보기 중 대상 수가 사라짐
        self.window.filter_bar.set_review_flagged_count(0)
        self.coordinator.restore()

        self.assertFalse(self.window.filter_bar.review_filter_enabled)
        self.assertFalse(self.window.proxy_model.chip_filter_active)

    def test_new_batch_reapplies_the_scope_and_keeps_the_snapshot(self) -> None:
        """같은 배치 저장소에 새 배치가 들어오면 범위만 새 경로로 다시 맞추는지 검증"""
        self._prepare_ordinary_view()
        self.coordinator.show(self.book)
        snapshot = self.coordinator.snapshot
        self.book.start(
            [self._batch_path("b1.mp4"), self._batch_path("b2.mp4")]
        )
        self.window.table_model.set_encode_book(self.book)

        self.coordinator.show(self.book)

        self.assertIs(self.coordinator.snapshot, snapshot)
        self.assertEqual(sorted(self._visible_names()), ["b1.mp4", "b2.mp4"])
        title = self._banner().findChild(QLabel, BANNER_TITLE_OBJECT_NAME)
        assert title is not None
        self.assertEqual(title.text(), BANNER_TITLE_TEMPLATE.format(count=2))

        self.book.start([self._batch_path("b3.mp4")])
        self.coordinator.update(self.book)

        self.assertEqual(self._visible_names(), ["b3.mp4"])

    def test_show_ignores_a_batch_outside_the_current_folder(self) -> None:
        """작업 폴더가 바뀐 뒤 남은 배치로는 임시 보기에 들어가지 않는지 검증"""
        self._prepare_ordinary_view()
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        self.window.table_model.set_data_source(
            [make_eval(video=make_video(filename="b1.mp4"))],
            root_dir=other.name,
            config=ClassifierConfig(),
        )

        self.coordinator.show(self.book)

        self.assertFalse(self.coordinator.is_active)
        self.assertFalse(self.window.proxy_model.path_scope_active)
        self.assertIsNone(self.window.findChild(BatchViewBanner))

    def test_restore_requests_the_top_anchor_before_rebuilding_rows(self) -> None:
        """복원이 행 재구성 전에 맨 위 기준 행을 예약하는지 검증"""
        self._prepare_ordinary_view()
        view = self.window.table_view
        with mock.patch.object(view, "top_visible_row_key", return_value=("b2.mp4", 1)):
            self.coordinator.show(self.book)
        calls: list[str] = []
        original_request = view.request_top_restore
        original_scope = self.window.proxy_model.set_path_scope

        def request(filename: str, row: int) -> None:
            calls.append("anchor")
            original_request(filename, row)

        def set_scope(paths: frozenset[str] | None) -> None:
            if paths is None:
                calls.append("scope")
            original_scope(paths)

        with (
            mock.patch.object(view, "request_top_restore", side_effect=request),
            mock.patch.object(self.window.proxy_model, "set_path_scope", side_effect=set_scope),
        ):
            self.coordinator.restore()

        self.assertEqual(calls, ["anchor", "scope"])

    def test_discard_restores_search_chips_compact_and_clears_the_sort_arrow(self) -> None:
        """폴더 전환 시 평소 검색, 칩 필터, 좁게 보기를 남기고 화면의 열 필터와 정렬 표시만 비우는지 검증"""
        self._prepare_ordinary_view()
        self.window.table_view.reset_table_sort()
        self.window.table_display.set_compact(True)
        self.window.filter_bar.set_review_flagged_count(1)
        self.window.filter_bar.btn_review_filter.setChecked(True)
        self.coordinator.show(self.book)
        self.window.table_display.set_compact(False)

        self.coordinator.discard()

        self.assertFalse(self.coordinator.is_active)
        self.assertEqual(self.window.filter_bar.search_edit.text(), "b1")
        self.assertEqual(self.window.proxy_model.search_text, "b1")
        self.assertTrue(self.window.filter_bar.review_filter_enabled)
        self.assertEqual(self.window.proxy_model.active_column_filter_count(), 0)
        self.assertIn("codec", self.window._session.view_filters.columns)
        self.assertFalse(self.window.table_view.filter_header.isSortIndicatorShown())
        self.assertTrue(self.window.filter_bar.is_compact())


    def test_temporary_column_commands_do_not_touch_undo_or_saved_layout(self) -> None:
        """임시 보기의 프리셋, 크기 맞춤, 헤더 편집이 되돌리기 기록과 저장 열 배치를 건드리지 않는지 검증"""
        self._prepare_ordinary_view()
        history = self.window.shortcuts._history
        # - 다시 실행 스택에 남길 단계 하나를 만들고 되돌림
        self.window.table_display.fit_all()
        self.window.shortcuts.trigger_undo()
        self.assertEqual(history.redo_count, 1)
        undo_count = history.undo_count
        normal_layout = capture_column_state(self.window.table_view)
        saved_header_state = self.window._session.state.ui.layout.table_header_state

        self.coordinator.show(self.book)
        self.window.table_display.apply_preset(PRESET_ENCODE)
        self.window.table_display.fit_all()
        header = self.window.table_view.filter_header
        header.layout_edit_started.emit()
        self.window.table_view.setColumnWidth(VideoTableModel.COL_NAME, 523)
        header.layout_edit_finished.emit()
        temporary_layout = capture_column_state(self.window.table_view)
        self.coordinator.restore()

        self.assertEqual(history.undo_count, undo_count)
        self.assertEqual(history.redo_count, 1)
        self.assertEqual(capture_column_state(self.window.table_view), normal_layout)
        self.assertEqual(
            self.window._session.state.ui.layout.table_header_state, saved_header_state
        )

        # - 남아 있던 다시 실행 단계는 임시 보기의 열 배치가 아니라 그 단계의 배치를 복원
        self.window.shortcuts.trigger_redo()
        self.assertNotEqual(
            self.window._session.state.ui.layout.table_header_state, temporary_layout
        )
        self.assertEqual(
            self.window._session.state.ui.layout.table_header_state,
            capture_column_state(self.window.table_view),
        )

    def _column_state_and_saved_layout(self) -> tuple[object, ...]:
        layout = self.window._session.state.ui.layout
        history = self.window.shortcuts._history
        return (
            capture_column_state(self.window.table_view),
            layout.column_preset,
            dict(layout.column_preset_layouts),
            layout.table_header_state,
            history.undo_count,
            history.redo_count,
        )

    def test_view_changing_undo_and_redo_wait_until_the_view_is_restored(self) -> None:
        """임시 보기 중 열 배치 단계는 적용도 이동도 하지 않고 안내하며, 복원 뒤에는 적용하는지 검증"""
        self._prepare_ordinary_view()
        # - 프리셋 적용 단계는 되돌리기에, 크기 맞춤 단계는 다시 실행에 남김
        self.window.table_display.fit_all()
        self.window.shortcuts.trigger_undo()
        history = self.window.shortcuts._history
        self.assertTrue(history.can_undo and history.can_redo)
        self.coordinator.show(self.book)
        status = self.window.footer_bar.lbl_status
        for trigger, message in (
            (
                self.window.shortcuts.trigger_undo,
                "이번 배치 보기를 닫고 이전 보기로 돌아가면 이 변경을 되돌릴 수 있습니다.",
            ),
            (
                self.window.shortcuts.trigger_redo,
                "이번 배치 보기를 닫고 이전 보기로 돌아가면 이 변경을 다시 실행할 수 있습니다.",
            ),
        ):
            with self.subTest(message=message):
                before = self._column_state_and_saved_layout()

                trigger()

                self.assertEqual(self._column_state_and_saved_layout(), before)
                self.assertEqual(status.text(), message)

        self.coordinator.restore()
        restored = self._column_state_and_saved_layout()
        self.window.shortcuts.trigger_redo()
        redone = self._column_state_and_saved_layout()
        self.assertNotEqual(redone[0], restored[0])
        self.assertEqual(redone[-2:], (history.undo_count, history.redo_count))
        self.assertFalse(history.can_redo)
        self.window.shortcuts.trigger_undo()
        self.assertEqual(capture_column_state(self.window.table_view), restored[0])
        self.assertTrue(history.can_redo)

    def test_designation_steps_still_undo_and_redo_in_the_temporary_view(self) -> None:
        """표 화면을 바꾸지 않는 출력 해상도 지정 단계는 임시 보기 중에도 되돌리고 다시 실행하는지 검증"""
        self.window.table_view.select_filenames({"b1.mp4"})
        self.window.table_view.set_manual_target_for(None, "720p")
        ui = self.window._session.state.ui
        designated = {root: dict(tiers) for root, tiers in ui.manual_target_tiers.items()}
        self.assertTrue(designated)
        self.coordinator.show(self.book)
        columns = capture_column_state(self.window.table_view)

        self.window.shortcuts.trigger_undo()

        self.assertNotEqual(ui.manual_target_tiers, designated)
        self.window.shortcuts.trigger_redo()
        self.assertEqual(ui.manual_target_tiers, designated)
        self.assertTrue(self.coordinator.is_active)
        self.assertTrue(self.window.proxy_model.path_scope_active)
        self.assertEqual(capture_column_state(self.window.table_view), columns)

    def test_set_view_override_suppresses_column_history(self) -> None:
        """임시 보기 잠금을 직접 켠 동안 열 변경이 기록되지 않는지 검증"""
        self._prepare_ordinary_view()
        history = self.window.shortcuts._history
        undo_count = history.undo_count
        redo_count = history.redo_count
        saved_header_state = self.window._session.state.ui.layout.table_header_state

        self.window._session.set_view_override(True)
        try:
            self.window.table_display.apply_preset(PRESET_ENCODE)
            self.window.table_display.fit_all()
            self.window.table_display.set_column_visible(VideoTableModel.COL_CODEC, False)
        finally:
            self.window._session.set_view_override(False)

        self.assertEqual(history.undo_count, undo_count)
        self.assertEqual(history.redo_count, redo_count)
        self.assertEqual(
            self.window._session.state.ui.layout.table_header_state, saved_header_state
        )

    def test_compact_toggle_in_temporary_view_updates_the_menu_without_saving(self) -> None:
        """임시 보기의 좁게 보기 토글이 화면과 메뉴만 맞추고 저장 값은 두는지 검증"""
        saved_compact = self.window._session.state.ui.compact_table
        self.coordinator.show(self.book)

        self.window.table_display.set_compact(not saved_compact)

        self.assertEqual(self.window.filter_bar.is_compact(), not saved_compact)
        self.assertEqual(self.window.menu.act_compact_table.isChecked(), not saved_compact)

        self.coordinator.restore()

        self.assertEqual(self.window._session.state.ui.compact_table, saved_compact)
        self.assertEqual(self.window.menu.act_compact_table.isChecked(), saved_compact)


if __name__ == "__main__":
    unittest.main()

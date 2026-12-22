"""세션 코디네이터의 설정 반영 단위 테스트"""

import contextlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from collections.abc import Callable, Generator
from typing import ClassVar, cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtWidgets import QApplication, QHeaderView, QWidget

from src.core.analysis.frame_analysis_runner import FrameAnalysisResult
from src.core.analysis.frame_crop_region import ActiveRegion
from src.core.messages import ColumnId
from src.core.models import SummaryReport
from src.core.settings.app_state import AppState, load_app_state, save_app_state
from src.core.settings.state_codec import filter_state_from_dict
from src.core.settings.ui_state import ColumnFilterSnapshot
from src.core.workspace_paths import normalize_root_spec
from src.gui.controllers import session_persistence as persistence_module
from src.gui.controllers.report_evaluator import ReportEvaluator
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.controllers.session_reevaluation import CachedReevaluation
from src.gui.table.column_filters import ColumnFilterRule
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_model import VideoTableModel
from src.gui.widgets.bento_dashboard import BentoDashboard
from src.gui.widgets.footer_bar import REEVALUATION_STATUS_TEXT, FooterBar
from src.service.analysis_store import (
    load_manual_target_store,
    load_scale_algorithm_store,
    load_table_selection,
    load_table_view_state,
    save_manual_target_store,
    save_scale_algorithm_store,
    save_table_selection,
)
from src.service.analysis_table_records import (
    VIEW_STATE_CHIP_FILTERS_KEY,
    VIEW_STATE_VIEW_FILTERS_KEY,
)
from src.service.session import ClassifierSession, normalize_root_key
from tests._factories import make_eval, make_report, make_video
from tests._gui_helpers import isolate_app_state

_APP = QApplication.instance() or QApplication([])
_STALE_ACTION_VALUE: str = "품질 23.9 인코딩"
_LOGGER_NAME: str = "src.gui.table.table_state_sync"
_TIMER_TARGET: str = "src.gui.controllers.session_persistence.QTimer"


def _visible(proxy: VideoSortFilterProxyModel) -> list[str]:
    """프록시가 보여 주는 파일 이름 목록"""
    return [ev.video.filename for ev in proxy.iter_visible_evaluations()]


class _TimerSignal:
    """`QTimer.timeout` 대역. 연결한 슬롯을 테스트가 직접 발동"""

    def __init__(self) -> None:
        self._slots: list[Callable[[], None]] = []

    def connect(self, slot: Callable[[], None]) -> None:
        """타임아웃 슬롯 연결"""
        self._slots.append(slot)

    def emit(self) -> None:
        """연결된 슬롯을 순서대로 실행"""
        for slot in list(self._slots):
            slot()


class _RecordingTimer:
    """`session_controller.QTimer` 대역. 생성 시점을 남겨 저장 예약을 관찰하고 timeout을 직접 발동"""

    created: ClassVar[list["_RecordingTimer"]] = []

    def __init__(self) -> None:
        self.timeout = _TimerSignal()
        self.single_shot = False
        self.interval_ms = 0
        self.start_count = 0
        self.stop_count = 0
        _RecordingTimer.created.append(self)

    def setSingleShot(self, enabled: bool) -> None:
        """단발 타이머 여부 기록"""
        self.single_shot = enabled

    def setInterval(self, interval_ms: int) -> None:
        """예약 간격 기록"""
        self.interval_ms = interval_ms

    def start(self) -> None:
        """시작 횟수 기록"""
        self.start_count += 1

    def stop(self) -> None:
        """정지 횟수 기록"""
        self.stop_count += 1

    def fire(self) -> None:
        """타임아웃을 직접 발동"""
        self.timeout.emit()


@contextlib.contextmanager
def _recording_timers() -> Generator[type[_RecordingTimer], None, None]:
    """세션 모듈의 QTimer를 생성 시점 기록 대역으로 바꾸고 테스트 뒤 되돌림"""
    _RecordingTimer.created.clear()
    with mock.patch(_TIMER_TARGET, _RecordingTimer):
        yield _RecordingTimer


def _only_timer(timers: type[_RecordingTimer]) -> _RecordingTimer:
    """이번 작업에서 만든 단발 500ms 타이머 하나를 반환"""
    assert len(timers.created) == 1, f"생성된 타이머 수: {len(timers.created)}"
    timer = timers.created[0]
    assert timer.single_shot
    assert timer.interval_ms == 500
    assert timer.start_count >= 1
    return timer


def _report(root_dir: str, names: list[str] | None = None) -> SummaryReport:
    """지정 작업 폴더와 파일 목록을 가진 리포트"""
    evaluations = [make_eval(video=make_video(filename=name)) for name in (names or ["a.mp4"])]
    return make_report(evaluations, root_dir=root_dir)


def _view_selection(names: set[str]) -> mock.Mock:
    """선택 파일명만 돌려주는 표 뷰 대역"""
    view = mock.Mock()
    view.get_selected_filenames.return_value = set(names)
    return view


class _StorageTestCase(unittest.TestCase):
    """임시 설정 파일과 임시 분석 DB를 쓰는 저장 테스트 기반"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        isolate_app_state(self, self.root)

    def _coordinator(self, initial_dir: str = "") -> SessionCoordinator:
        """격리된 설정과 DB를 쓰는 세션 조율자, 임시 폴더 정리 전에 닫음"""
        coordinator = SessionCoordinator(None, initial_dir)
        self.addCleanup(coordinator.close)
        return coordinator

    def _directory(self, name: str) -> str:
        """임시 루트 아래 폴더를 만들고 절대 경로 반환"""
        path = os.path.join(self.root, name)
        os.makedirs(path, exist_ok=True)
        return path


class RestoreTableStateTests(_StorageTestCase):
    """복원할 때 사라진 선택 값을 저장 상태에서도 지워 같은 안내가 반복되지 않는지 검증"""

    def _coordinator_with_columns(
        self,
        columns: dict[str, ColumnFilterSnapshot],
        sort_keys: list[tuple[str, bool]] | None = None,
    ) -> SessionCoordinator:
        """폴더 레코드에 열 필터와 정렬을 가진 세션 조율자"""
        coordinator = super()._coordinator()
        coordinator.persistence.load_folder_view_state(self.root)
        coordinator.persistence.view_filters.columns = dict(columns)
        coordinator.persistence.view_filters.sort_keys = list(sort_keys or [])
        coordinator.persistence.persist_folder_view_state()
        return coordinator

    def _saved_columns(self, coordinator: SessionCoordinator) -> dict[str, ColumnFilterSnapshot]:
        """폴더 레코드에 저장된 열 필터 조건"""
        record = load_table_view_state(normalize_root_key(self.root))
        saved = filter_state_from_dict(record.get(VIEW_STATE_VIEW_FILTERS_KEY))
        return saved.columns

    def _table_view(self) -> mock.Mock:
        """정렬 화살표만 쓰는 표 뷰 대역"""
        header = QHeaderView(Qt.Orientation.Horizontal)
        self.addCleanup(header.deleteLater)
        view = mock.Mock()
        view.filter_header = header
        return view

    def _proxy(self, frame_results: dict[str, FrameAnalysisResult] | None = None) -> VideoSortFilterProxyModel:
        model = VideoTableModel()
        model.set_data_source(
            [make_eval(video=make_video(filename="a.mp4", codec="h264"))], root_dir="C:/work"
        )
        if frame_results is not None:
            model.set_frame_analysis_results(frame_results)
        proxy = VideoSortFilterProxyModel()
        proxy.setSourceModel(model)
        return proxy

    def test_stale_column_is_removed_from_the_saved_state_and_written(self) -> None:
        """사라진 선택 값만 있던 열은 현재 폴더 상태와 레코드에서 지우는지 검증"""
        coordinator = self._coordinator_with_columns(
            {"action": ColumnFilterSnapshot(selected_values=(_STALE_ACTION_VALUE,))}
        )
        with self.assertLogs(_LOGGER_NAME, level="INFO"):
            coordinator.persistence.restore_table_state(self._proxy(), self._table_view())
        self.assertEqual(coordinator.persistence.view_filters.columns, {})
        self.assertEqual(self._saved_columns(coordinator), {})

    def test_second_restore_keeps_the_cleaned_state_and_does_not_log(self) -> None:
        """한 번 복원한 뒤에는 폴더 레코드에 사라진 값이 없어 두 번째 복원이 기록을 남기지 않는지 검증"""
        coordinator = self._coordinator_with_columns(
            {
                "action": ColumnFilterSnapshot(
                    selected_values=(make_eval().action_label, _STALE_ACTION_VALUE)
                )
            }
        )
        with self.assertLogs(_LOGGER_NAME, level="INFO"):
            coordinator.persistence.restore_table_state(self._proxy(), self._table_view())
        saved = coordinator.persistence.view_filters.columns
        self.assertEqual(
            saved, {"action": ColumnFilterSnapshot(selected_values=(make_eval().action_label,))}
        )
        self.assertEqual(self._saved_columns(coordinator), saved)
        with _recording_timers() as timers, self.assertNoLogs(_LOGGER_NAME, level="INFO"):
            coordinator.persistence.restore_table_state(self._proxy(), self._table_view())
        self.assertEqual(timers.created, [])
        self.assertEqual(coordinator.persistence.view_filters.columns, saved)
        self.assertEqual(self._saved_columns(coordinator), saved)

    def test_unchanged_state_does_not_schedule_a_save(self) -> None:
        """버릴 값이 없으면 현재 폴더 상태를 건드리지도 저장을 예약하지도 않는지 검증"""
        live = make_eval().action_label
        coordinator = self._coordinator_with_columns(
            {"action": ColumnFilterSnapshot(selected_values=(live,))}
        )
        with _recording_timers() as timers, self.assertNoLogs(_LOGGER_NAME, level="INFO"):
            coordinator.persistence.restore_table_state(self._proxy(), self._table_view())
        self.assertEqual(timers.created, [])
        self.assertEqual(
            coordinator.persistence.view_filters.columns,
            {"action": ColumnFilterSnapshot(selected_values=(live,))},
        )
        self.assertFalse(os.path.exists(os.path.join(self.root, "data", "config.json")))

    def test_stale_active_frame_filter_is_removed_and_persisted(self) -> None:
        """이전 표기의 활성 화면 선택은 복원 뒤 현재 폴더 상태와 레코드에서도 지우는지 검증"""
        coordinator = self._coordinator_with_columns(
            {"active_frame": ColumnFilterSnapshot(selected_values=("옛 표기",))}
        )
        result = FrameAnalysisResult(
            active_region=ActiveRegion(1920, 1080, 0, 0, False),
            metric_used="vmaf",
            vmaf_model="vmaf_v0.6.1",
            tier_scores=(),
            candidate_tier="1080p",
            valid_segment_count=5,
            total_segment_count=5,
            unmeasurable=False,
            is_vr_protected=False,
        )
        proxy = self._proxy({"a.mp4": result})
        with self.assertLogs(_LOGGER_NAME, level="INFO"):
            coordinator.persistence.restore_table_state(proxy, self._table_view())
        self.assertEqual(coordinator.persistence.view_filters.columns, {})
        self.assertEqual(self._saved_columns(coordinator), {})
        self.assertIsNone(proxy.get_column_filter(VideoTableModel.COL_ACTIVE_FRAME))
        self.assertEqual(_visible(proxy), ["a.mp4"])

    def test_saved_sort_is_applied_and_kept_in_the_saved_state(self) -> None:
        """저장된 정렬 우선순위를 프록시에 다시 적용하고 현재 폴더 상태를 바꾸지 않는지 검증"""
        live = make_eval().action_label
        sort_keys = [(ColumnId.BITRATE.value, False)]
        coordinator = self._coordinator_with_columns(
            {"action": ColumnFilterSnapshot(selected_values=(live,))}, sort_keys=sort_keys
        )
        proxy = self._proxy()
        with _recording_timers() as timers:
            coordinator.persistence.restore_table_state(proxy, self._table_view())
        self.assertEqual(proxy.sort_stack, [(VideoTableModel.COL_BITRATE, Qt.SortOrder.DescendingOrder)])
        self.assertEqual(coordinator.persistence.view_filters.sort_keys, sort_keys)
        self.assertEqual(timers.created, [])



class ApplyFrameMinTierTests(_StorageTestCase):
    """화질 분석 대상 해상도 변경이 세션 상태, 분류기, 저장에 반영되는지 검증"""

    def test_updates_state_classifier_and_persists(self) -> None:
        """새 측정 대상 값이 반환 설정과 상태에 담기고 분류기, 설정 파일이 함께 갱신됨"""
        coordinator = self._coordinator()
        classifier = mock.Mock()
        coordinator.load.classifier = cast("ClassifierSession", classifier)
        result = coordinator.apply_frame_min_tier("720p")
        self.assertEqual(result.encode.frame_analysis_min_tier, "720p")
        self.assertEqual(
            coordinator.state.to_classifier_config().encode.frame_analysis_min_tier, "720p"
        )
        classifier.set_config.assert_called_once_with(result)
        self.assertEqual(
            load_app_state().to_classifier_config().encode.frame_analysis_min_tier, "720p"
        )


class ApplySettingsClassifierLifecycleTests(_StorageTestCase):
    """설정 확정으로 분류기가 바뀌거나 사라지면 이전 인스턴스를 닫는지 검증"""

    def _coordinator_with_previous(self) -> tuple[SessionCoordinator, mock.Mock]:
        """실제 상태와 이전 분류기 대역을 가진 세션 조율자"""
        coordinator = self._coordinator()
        previous = mock.Mock()
        previous.root_dir = "C:/work"
        coordinator.load.classifier = cast("ClassifierSession", previous)
        return coordinator, previous

    def _apply(self, coordinator: SessionCoordinator, new_root: str) -> None:
        header_bar = mock.Mock()
        header_bar.path_edit.text.return_value = "C:/work"
        coordinator.apply_settings(
            coordinator.state.to_classifier_config(),
            new_root,
            header_bar,
            mock.Mock(),
            mock.Mock(),
            mock.Mock(),
            coordinator.state.ui.theme_mode,
        )

    def test_clearing_the_root_closes_the_previous_classifier(self) -> None:
        """작업 폴더를 비우면 사라지는 이전 분류기의 DB 연결을 닫는지 검증"""
        coordinator, previous = self._coordinator_with_previous()

        self._apply(coordinator, "")

        previous.close.assert_called_once()
        self.assertIsNone(coordinator.classifier)

    def test_keeping_the_same_classifier_does_not_close_it(self) -> None:
        """같은 분류기를 그대로 쓰는 폴더 변경에서는 닫지 않는지 검증"""
        coordinator, previous = self._coordinator_with_previous()
        with mock.patch("src.gui.controllers.session_load.are_all_valid_dirs", return_value=True):
            self._apply(coordinator, "C:/other")

        previous.close.assert_not_called()
        self.assertIs(coordinator.classifier, previous)


class ExternalResyncCallbackBindingTests(_StorageTestCase):
    """외부 재동기화 콜백이 경로 비우기와 폴더 전환 뒤에도 현재 분류기를 보는지 검증"""

    def test_callbacks_follow_the_current_classifier_after_clear_and_switch(self) -> None:
        """설정에서 경로를 비운 뒤 폴더를 전환해도 미리 넘긴 콜백이 새 분류기를 쓰고 이전 인스턴스는 한 번만 닫히는지 검증"""
        first = self._directory("first")
        second = self._directory("second")
        coordinator = self._coordinator(first)
        previous = coordinator.load.classifier
        assert previous is not None
        # - 메인 창이 연결하는 것과 같은 로드 객체의 메서드를 콜백으로 미리 넘김
        get_scan_inputs = coordinator.load.external_scan_inputs
        prune = coordinator.load.prune_external
        header = mock.Mock()
        header.path_edit.text.return_value = first
        filter_bar = mock.Mock()
        filter_bar.get_exception_tokens.return_value = []
        table, menu = mock.Mock(), mock.Mock()

        with mock.patch.object(previous, "close", wraps=previous.close) as closed:
            coordinator.apply_settings(
                coordinator.state.to_classifier_config(),
                "",
                header,
                filter_bar,
                table,
                menu,
                coordinator.state.ui.theme_mode,
            )

        closed.assert_called_once_with()
        self.assertIsNone(coordinator.classifier)
        self.assertIsNone(get_scan_inputs())

        header.committed_path = first
        coordinator.switch_directory(second, header, filter_bar, table, menu)
        current = coordinator.load.classifier
        self.assertIsNotNone(current)
        self.assertIsNot(current, previous)
        assert current is not None
        self.assertEqual(coordinator.load.current_root_dir(""), normalize_root_spec(second))
        with (
            mock.patch.object(previous.service, "external_scan_inputs") as stale_inputs,
            mock.patch.object(
                current.service, "external_scan_inputs", return_value="current-inputs"
            ) as current_inputs,
        ):
            self.assertEqual(get_scan_inputs(), "current-inputs")
        stale_inputs.assert_not_called()
        current_inputs.assert_called_once_with()

        signature = (("a.mp4", 1, 1),)
        with (
            mock.patch.object(previous.service, "prune_missing") as stale_prune,
            mock.patch.object(current.service, "prune_missing") as prune_missing,
        ):
            prune(signature)
        stale_prune.assert_not_called()
        prune_missing.assert_called_once_with(signature)


class SetRecursiveScanTests(_StorageTestCase):
    """하위 폴더 포함 변경이 상태, 분류기, 헤더, 메뉴, 저장에 모두 반영되는지 검증"""

    def test_false_to_true_to_true_returns_change_and_applies_effects(self) -> None:
        """처음 켜면 True, 같은 값으로 다시 켜면 False를 반환하고 두 번 모두 효과가 적용되는지 검증"""
        coordinator = self._coordinator(self.root)
        classifier = coordinator.classifier
        assert classifier is not None
        self.assertFalse(coordinator.state.ui.recursive_scan)
        header_bar = mock.Mock()
        menu = mock.Mock()

        self.assertTrue(coordinator.set_recursive_scan(True, header_bar, menu))
        self.assertTrue(coordinator.state.ui.recursive_scan)
        self.assertTrue(classifier.recursive)
        header_bar.set_recursive.assert_called_with(True)
        menu.sync_recursive.assert_called_with(True)
        self.assertTrue(load_app_state().ui.recursive_scan)

        self.assertFalse(coordinator.set_recursive_scan(True, header_bar, menu))
        header_bar.set_recursive.assert_called_with(True)
        menu.sync_recursive.assert_called_with(True)
        self.assertEqual(header_bar.set_recursive.call_count, 2)
        self.assertEqual(menu.sync_recursive.call_count, 2)
        self.assertTrue(load_app_state().ui.recursive_scan)


class RemoveMissingRecentDirTests(_StorageTestCase):
    """없는 최근 폴더 제거가 같은 경로의 다른 표기를 정규화해 목록, 저장, 메뉴에 반영되는지 검증"""

    def test_other_spelling_removes_only_that_path_and_keeps_order(self) -> None:
        """같은 폴더의 다른 표기로 제거해도 그 항목만 빠지고 나머지 순서가 유지되는지 검증"""
        first = self._directory("first")
        second = self._directory("second")
        third = self._directory("third")
        coordinator = self._coordinator()
        coordinator.state.paths.recent_dirs = [first, second, third]
        coordinator.persist()
        menu = mock.Mock()
        # - 구분자와 상위 참조가 섞인 표기: abspath/normcase 정규화가 같은 폴더로 판정
        other_spelling = os.path.join(first, "nested", "..") + os.sep

        coordinator.remove_missing_recent_dir(other_spelling, menu, f" {second} ")

        self.assertEqual(coordinator.state.paths.recent_dirs, [second, third])
        menu.update_recent_dirs.assert_called_once_with([second, third], second)
        reloaded = self._coordinator()
        self.assertEqual(reloaded.state.paths.recent_dirs, [second, third])


class PreviewPersistTests(_StorageTestCase):
    """미리 보기 설정의 지연 저장 예약이 단발 타이머 만료 때 설정 파일에 기록되는지 검증"""

    def test_schedule_preview_persist_writes_the_changed_state_when_fired(self) -> None:
        """변경 전에는 파일이 없고 타이머를 발동한 뒤에만 새 값이 기록되는지 검증"""
        coordinator = self._coordinator()
        coordinator.state.ui.preview_volume = 33
        coordinator.state.ui.preview_muted = True
        config_path = os.path.join(self.root, "data", "config.json")
        with _recording_timers() as timers:
            coordinator.persistence.schedule_preview_persist()
            self.assertFalse(os.path.exists(config_path))
            timer = _only_timer(timers)
            timer.fire()
        saved = load_app_state()
        self.assertEqual((saved.ui.preview_volume, saved.ui.preview_muted), (33, True))



class ManualTargetAndSelectionResetTests(_StorageTestCase):
    """정리 뒤 직접 지정과 선택 기억을 DB 기준으로 다시 맞추는지 검증"""

    def test_reload_manual_targets_reads_both_maps_and_resets_saved_baselines(self) -> None:
        """DB에서 두 맵을 다시 읽어 상태와 분류기에 반영하고, 저장 기준도 바꿔 지운 지정이 되살아나지 않는지 검증"""
        root_key = normalize_root_key(self.root)
        save_scale_algorithm_store({root_key: {"a.mp4": "lanczos"}})
        coordinator = self._coordinator()
        coordinator.state.ui.manual_target_tiers = {"stale": {"x.mp4": "720p"}}
        classifier = mock.Mock()
        coordinator.load.classifier = cast("ClassifierSession", classifier)
        with mock.patch.object(
            persistence_module, "save_manual_target_store", wraps=save_manual_target_store
        ) as writer:
            coordinator.reload_manual_targets()
            self.assertEqual(coordinator.state.ui.manual_target_tiers, {})
            self.assertEqual(
                coordinator.state.ui.scale_algorithms, {root_key: {"a.mp4": "lanczos"}}
            )
            classifier.set_manual_target_store.assert_called_once_with({})
            classifier.set_scale_algorithm_store.assert_called_once_with(
                {root_key: {"a.mp4": "lanczos"}}
            )
            coordinator.state.ui.manual_target_tiers = {"fresh": {"b.mp4": "720p"}}
            coordinator.persist()
        self.assertEqual(writer.call_count, 1)
        self.assertEqual(load_manual_target_store({}), {"fresh": {"b.mp4": "720p"}})

    def test_reload_manual_targets_keeps_memory_maps_when_read_fails(self) -> None:
        """다시 읽기가 실패하면 빈 기본값으로 바꾸지 않고 메모리의 지정을 유지하는지 검증"""
        root_key = normalize_root_key(self.root)
        coordinator = self._coordinator()
        coordinator.state.ui.manual_target_tiers = {root_key: {"a.mp4": "720p"}}
        coordinator.state.ui.scale_algorithms = {root_key: {"a.mp4": "lanczos"}}
        classifier = mock.Mock()
        coordinator.load.classifier = cast("ClassifierSession", classifier)
        with (
            mock.patch.object(
                persistence_module,
                "load_manual_target_store",
                side_effect=sqlite3.OperationalError("database is locked"),
            ),
            self.assertLogs("src.gui.controllers.session_controller", level="WARNING"),
        ):
            coordinator.reload_manual_targets()
        self.assertEqual(coordinator.state.ui.manual_target_tiers, {root_key: {"a.mp4": "720p"}})
        self.assertEqual(coordinator.state.ui.scale_algorithms, {root_key: {"a.mp4": "lanczos"}})
        classifier.set_manual_target_store.assert_called_once_with({root_key: {"a.mp4": "720p"}})
        classifier.set_scale_algorithm_store.assert_called_once_with({root_key: {"a.mp4": "lanczos"}})

    def test_reload_manual_targets_drops_unsaved_change_deleted_in_db(self) -> None:
        """정리로 DB에서 지운 지정이 미저장 변경이어도 다시 읽기 뒤 메모리와 기준에서 사라져 다음 저장이 되살리지 않는지 검증"""
        root_key = normalize_root_key(self.root)
        coordinator = self._coordinator()
        persistence = coordinator.persistence
        coordinator.state.ui.manual_target_tiers = {root_key: {"a.mp4": "720p"}}
        coordinator.persist()
        self.assertEqual(persistence.saved_manual_targets, {root_key: {"a.mp4": "720p"}})
        coordinator.state.ui.manual_target_tiers = {root_key: {"a.mp4": "1080p"}}
        with (
            mock.patch.object(persistence_module, "save_app_state"),
            mock.patch.object(
                persistence_module, "save_manual_target_store", return_value=False
            ),
            mock.patch.object(persistence_module, "save_scale_algorithm_store"),
            self.assertLogs("src.gui.controllers.session_controller", level="WARNING"),
        ):
            persistence.persist()
        self.assertEqual(persistence.saved_manual_targets, {root_key: {"a.mp4": "720p"}})

        save_manual_target_store({})
        with mock.patch.object(
            persistence_module, "save_manual_target_store", wraps=save_manual_target_store
        ) as writer:
            coordinator.reload_manual_targets()
            self.assertEqual(coordinator.state.ui.manual_target_tiers, {})
            self.assertEqual(persistence.saved_manual_targets, {})
            coordinator.persist()
        writer.assert_not_called()
        self.assertEqual(load_manual_target_store({}), {})

    def test_clear_saved_selections_drops_cached_and_pending_selection_without_writing(self) -> None:
        """선택 기억을 비우면 세션이 기억한 값과 대기 중인 저장이 사라지고 DB는 그대로인지 검증"""
        first = self._directory("first")
        second = self._directory("second")
        save_table_selection(normalize_root_key(first), {"a.mp4"})
        save_table_selection(normalize_root_key(second), {"b.mp4"})
        coordinator = self._coordinator()
        coordinator.persistence.restore_pending_selection(first, mock.Mock())
        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection({"other.mp4"}))
            self.assertEqual(len(timers.created), 1)
            coordinator.clear_saved_selections()
            with mock.patch.object(
                persistence_module, "save_table_selection", wraps=save_table_selection
            ) as writer:
                coordinator.persistence.flush_pending_selection()
            writer.assert_not_called()
        self.assertEqual(load_table_selection(normalize_root_key(first)), {"a.mp4"})
        self.assertEqual(load_table_selection(normalize_root_key(second)), {"b.mp4"})

    def test_clear_saved_selections_flushes_pending_folder_view_state(self) -> None:
        """선택 기억 정리 전에 대기 중인 폴더 보기 검색과 칩 변경을 레코드에 기록하는지 검증"""
        first = self._directory("first")
        coordinator = self._coordinator()
        coordinator.persistence.load_folder_view_state(first)
        coordinator.persistence.set_view_filter_search("pending")
        coordinator.persistence.sync_chip_filters(review=True, vary=False)

        coordinator.clear_saved_selections()

        record = load_table_view_state(normalize_root_key(first))
        saved = filter_state_from_dict(record[VIEW_STATE_VIEW_FILTERS_KEY])
        self.assertEqual(saved.search, "pending")
        self.assertEqual(record[VIEW_STATE_CHIP_FILTERS_KEY], {"review": True, "vary": False})


class ScaleAlgorithmDesignationTests(_StorageTestCase):
    """영상별 크기 조절 방식 지정이 세션에 설정되고 상태와 DB에 반영되는지 검증"""

    def _root_key(self) -> str:
        return normalize_root_key(self.root)

    def _coordinator_with_maps(
        self,
        manual: dict[str, dict[str, str]],
        algorithms: dict[str, dict[str, str]],
    ) -> SessionCoordinator:
        """두 지정 맵을 DB에 심은 뒤 같은 루트의 실제 분류 세션으로 조율자 생성"""
        save_manual_target_store(manual)
        save_scale_algorithm_store(algorithms)
        coordinator = self._coordinator(self.root)
        self.assertIsNotNone(coordinator.classifier)
        return coordinator


    def test_apply_sets_the_algorithm_and_persists_both_maps(self) -> None:
        """지정하면 세션에 값을 넣고 두 지정 맵을 상태와 DB에 옮겨 저장하는지 검증"""
        root_key = self._root_key()
        coordinator = self._coordinator_with_maps(
            {root_key: {"a.mp4": "720p"}}, {root_key: {"a.mp4": "bilinear"}}
        )
        with (
            mock.patch.object(
                persistence_module, "save_manual_target_store", wraps=save_manual_target_store
            ) as manual_writer,
            mock.patch.object(
                persistence_module, "save_scale_algorithm_store", wraps=save_scale_algorithm_store
            ) as scale_writer,
            mock.patch.object(persistence_module, "save_app_state", wraps=save_app_state) as state_writer,
        ):
            coordinator.apply_scale_algorithm(["a.mp4"], "lanczos")
        self.assertEqual(coordinator.state.ui.scale_algorithms, {root_key: {"a.mp4": "lanczos"}})
        self.assertEqual(coordinator.state.ui.manual_target_tiers, {root_key: {"a.mp4": "720p"}})
        # - 시작 때 두 맵 모두 DB에서 읽어 저장 기준과 같으므로 바뀐 크기 조절 방식만 기록
        manual_writer.assert_not_called()
        scale_writer.assert_called_once()
        state_writer.assert_called_once()
        self.assertEqual(load_manual_target_store({}), {root_key: {"a.mp4": "720p"}})
        self.assertEqual(load_scale_algorithm_store(), {root_key: {"a.mp4": "lanczos"}})

    def test_clear_removes_every_algorithm_and_persists(self) -> None:
        """모두 해제하면 세션에서 비우고 빈 맵을 상태와 DB에 옮겨 저장하는지 검증"""
        root_key = self._root_key()
        coordinator = self._coordinator_with_maps(
            {root_key: {"a.mp4": "720p"}}, {root_key: {"a.mp4": "lanczos"}}
        )
        coordinator.clear_scale_algorithms()
        self.assertEqual(coordinator.state.ui.scale_algorithms, {})
        self.assertEqual(load_scale_algorithm_store(), {})
        self.assertEqual(load_manual_target_store({}), {root_key: {"a.mp4": "720p"}})

    def test_without_a_session_nothing_happens(self) -> None:
        """세션이 없으면 두 동작 모두 저장하지 않는지 검증"""
        coordinator = self._coordinator()
        with (
            mock.patch.object(
                persistence_module, "save_manual_target_store", wraps=save_manual_target_store
            ) as manual_writer,
            mock.patch.object(
                persistence_module, "save_scale_algorithm_store", wraps=save_scale_algorithm_store
            ) as scale_writer,
            mock.patch.object(persistence_module, "save_app_state", wraps=save_app_state) as state_writer,
        ):
            coordinator.apply_scale_algorithm(["a.mp4"], "lanczos")
            coordinator.clear_scale_algorithms()
        manual_writer.assert_not_called()
        scale_writer.assert_not_called()
        state_writer.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(self.root, "data", "config.json")))

    def test_designation_changes_invalidate_the_planned_commands(self) -> None:
        """지정을 바꾸면 표의 예정 명령 캐시를 비우도록 연결한 콜백을 부르는지 검증

        인자 열이 지정 전 방식으로 만든 명령을 그대로 보여 주지 않게 하려면 캐시를 비워야 함
        """
        root_key = self._root_key()
        coordinator = self._coordinator_with_maps({}, {root_key: {"a.mp4": "lanczos"}})
        invalidated: list[bool] = []
        coordinator.planned_commands_changed = lambda: invalidated.append(True)
        coordinator.apply_scale_algorithm([], "lanczos")
        coordinator.clear_scale_algorithms()
        self.assertEqual(len(invalidated), 2)

    def test_missing_invalidation_hook_is_tolerated(self) -> None:
        """캐시 무효화 연결이 없어도 지정 변경이 실패하지 않는지 검증"""
        coordinator = self._coordinator_with_maps({}, {})
        coordinator.planned_commands_changed = None
        coordinator.apply_scale_algorithm(["a.mp4"], "lanczos")
        self.assertEqual(load_scale_algorithm_store(), {self._root_key(): {"a.mp4": "lanczos"}})

    def test_reloaded_maps_attach_before_invalidation_and_persist_writes_nothing(self) -> None:
        """다시 읽은 맵을 적용하면 분류기에 먼저 붙은 뒤 캐시를 비우고, 이어 저장해도 DB에 다시 쓰지 않는지 검증"""
        root_key = self._root_key()
        coordinator = self._coordinator_with_maps(
            {root_key: {"a.mp4": "720p"}}, {root_key: {"a.mp4": "bilinear"}}
        )
        coordinator.persist()
        classifier = coordinator.classifier
        assert classifier is not None
        observed: list[tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]] = []

        def invalidate() -> None:
            observed.append(
                (classifier.manual_target_store, classifier.scale_algorithm_store)
            )

        coordinator.planned_commands_changed = invalidate
        coordinator.apply_reloaded_manual_targets(
            {root_key: {"b.mp4": "1080p"}}, {root_key: {"b.mp4": "lanczos"}}
        )
        self.assertEqual(
            observed,
            [({root_key: {"b.mp4": "1080p"}}, {root_key: {"b.mp4": "lanczos"}})],
        )
        with (
            mock.patch.object(persistence_module, "save_manual_target_store") as manual_writer,
            mock.patch.object(persistence_module, "save_scale_algorithm_store") as algorithm_writer,
        ):
            coordinator.persistence.persist()
        manual_writer.assert_not_called()
        algorithm_writer.assert_not_called()




class SubmitCachedReevaluationTests(_StorageTestCase):
    """캐시 재평가 제출이 진행 표시를 만들고 결과와 실패에서 정리하는지 검증"""

    class _FakeEvaluator:
        """제출 인자를 붙잡아 두고 호출자가 결과 적용과 실패 정리를 직접 흉내 내는 대역"""

        def __init__(self, started: bool = True) -> None:
            self.started = started
            self.build_job: Callable[[Callable[[int, int], None]], Callable[[], SummaryReport] | None] | None = None
            self.on_done: Callable[[SummaryReport], None] | None = None
            self.on_progress: Callable[[int, int], None] | None = None
            self.on_dropped: Callable[[], None] | None = None
            self.on_start: Callable[[], None] | None = None
            self.start_calls: int = 0

        def submit_with_progress(
            self,
            build_job: Callable[[Callable[[int, int], None]], Callable[[], SummaryReport] | None],
            on_done: Callable[[SummaryReport], None],
            *,
            cancel_event: threading.Event | None = None,
            on_progress: Callable[[int, int], None] | None = None,
            on_dropped: Callable[[], None] | None = None,
            on_start: Callable[[], None] | None = None,
        ) -> bool:
            """넘어온 콜백을 붙잡아 두고 시작 여부만 돌려줌

            - 실제 구현처럼 작업이 확정된 뒤에만 on_start를 불러, 닫힌 창에서 진행 표시를 켜지 않는지 볼 수 있음
            """
            self.build_job = build_job
            self.on_done = on_done
            self.on_progress = on_progress
            self.on_dropped = on_dropped
            self.on_start = on_start
            if self.started and on_start is not None:
                self.start_calls += 1
                on_start()
            return self.started

    def _request_with_classifier(
        self,
        classifier: object,
        on_report: Callable[[SummaryReport], None],
        on_done: Callable[[], None],
        *,
        dashboard: BentoDashboard | None = None,
        footer_bar: FooterBar | None = None,
    ) -> CachedReevaluation:
        """분류기 대역과 진행 위젯으로 요청 객체를 만듦"""
        return CachedReevaluation(
            cast("ClassifierSession | None", classifier),
            on_report,
            on_done,
            dashboard=dashboard,
            footer_bar=footer_bar,
        )

    def _progress_widgets(self) -> tuple[BentoDashboard, FooterBar]:
        dashboard = BentoDashboard()
        self.addCleanup(dashboard.deleteLater)
        footer_bar = FooterBar()
        self.addCleanup(footer_bar.deleteLater)
        return dashboard, footer_bar

    def test_started_job_shows_progress_and_finishes_after_apply(self) -> None:
        """제출이 진행 표시를 켜고, 결과 적용 전에 배지와 상태 줄을 되돌리는지 검증"""
        report = make_report([])
        classifier = mock.Mock()
        classifier.cached_report_job.return_value = lambda: report
        dashboard, footer_bar = self._progress_widgets()
        evaluator = self._FakeEvaluator()
        applied: list[SummaryReport] = []
        done: list[bool] = []

        request = self._request_with_classifier(
            classifier,
            applied.append,
            lambda: done.append(True),
            dashboard=dashboard,
            footer_bar=footer_bar,
        )
        progress = request.submit(cast("ReportEvaluator", evaluator))

        self.assertIsNotNone(progress)
        self.assertTrue(dashboard.card_files.reevaluating)
        self.assertEqual(footer_bar.lbl_status.text(), REEVALUATION_STATUS_TEXT)
        self.assertEqual(evaluator.start_calls, 1)
        assert evaluator.build_job is not None
        self.assertIsNotNone(evaluator.build_job(lambda _d, _t: None))
        assert evaluator.on_progress is not None
        evaluator.on_progress(2, 4)
        self.assertEqual(footer_bar.progress_bar.value(), 50)
        assert evaluator.on_done is not None
        evaluator.on_done(report)
        self.assertEqual(applied, [report])
        self.assertEqual(done, [True])
        self.assertFalse(dashboard.card_files.reevaluating)
        self.assertEqual(footer_bar.lbl_status.text(), "")

    def test_not_started_job_finishes_immediately(self) -> None:
        """캐시가 없어 시작하지 못하면 진행 표시를 바로 되돌리고 on_done만 부르는지 검증"""
        classifier = mock.Mock()
        dashboard, footer_bar = self._progress_widgets()
        evaluator = self._FakeEvaluator(started=False)
        done: list[bool] = []
        applied: list[SummaryReport] = []

        request = self._request_with_classifier(
            classifier,
            applied.append,
            lambda: done.append(True),
            dashboard=dashboard,
            footer_bar=footer_bar,
        )
        progress = request.submit(cast("ReportEvaluator", evaluator))

        self.assertIsNone(progress)
        self.assertEqual(done, [True])
        self.assertEqual(applied, [])
        self.assertEqual(evaluator.start_calls, 0)
        self.assertFalse(dashboard.card_files.reevaluating)
        self.assertEqual(footer_bar.lbl_status.text(), "")


    def test_failure_cleans_up_the_progress_display(self) -> None:
        """작업이 결과 없이 끝나면 실패 정리 콜백이 진행 표시를 되돌리는지 검증"""
        classifier = mock.Mock()
        dashboard, footer_bar = self._progress_widgets()
        evaluator = self._FakeEvaluator()

        self._request_with_classifier(
            classifier,
            lambda _report: None,
            lambda: None,
            dashboard=dashboard,
            footer_bar=footer_bar,
        ).submit(cast("ReportEvaluator", evaluator))
        assert evaluator.on_dropped is not None
        evaluator.on_dropped()
        self.assertFalse(dashboard.card_files.reevaluating)
        self.assertEqual(footer_bar.lbl_status.text(), "")

    def test_without_widgets_no_progress_is_shown(self) -> None:
        """진행 위젯을 넘기지 않으면 진행 표시 없이 제출하는지 검증"""
        classifier = mock.Mock()
        classifier.cached_report_job.return_value = lambda: make_report([])
        evaluator = self._FakeEvaluator()

        progress = self._request_with_classifier(
            classifier, lambda _report: None, lambda: None
        ).submit(cast("ReportEvaluator", evaluator))

        self.assertIsNone(progress)
        self.assertIsNone(evaluator.on_progress)

    def test_closed_evaluator_does_not_touch_the_progress_widgets(self) -> None:
        """창이 닫힌 평가기에 늦게 도착한 제출은 위젯을 건드리지 않고 on_done만 부르는지 검증

        - 닫힌 창의 위젯을 늦은 신호가 건드리면 삭제된 Qt 객체 접근으로 프로세스가 중단됨
        """
        classifier = mock.Mock()
        classifier.cached_report_job.return_value = lambda: make_report([])
        dashboard, footer_bar = self._progress_widgets()
        evaluator = ReportEvaluator()
        evaluator.shutdown()
        done: list[bool] = []

        progress = self._request_with_classifier(
            classifier,
            lambda _report: None,
            lambda: done.append(True),
            dashboard=dashboard,
            footer_bar=footer_bar,
        ).submit(evaluator)

        self.assertIsNone(progress)
        self.assertEqual(done, [True])
        self.assertFalse(dashboard.card_files.reevaluating)
        self.assertEqual(footer_bar.lbl_status.text(), "")
        classifier.cached_report_job.assert_not_called()

    def test_disposed_progress_widgets_are_not_touched_after_close(self) -> None:
        """위젯이 실제로 파괴된 뒤 늦은 제출이 와도 예외 없이 on_done만 부르는지 검증

        - 창을 닫고 지연 삭제가 처리된 뒤 외부 스캔 신호가 도착하는 순서를 재현함
        """
        classifier = mock.Mock()
        classifier.cached_report_job.return_value = lambda: make_report([])
        holder = QWidget()
        dashboard = BentoDashboard(holder)
        footer_bar = FooterBar(holder)
        evaluator = ReportEvaluator()
        evaluator.shutdown()
        done: list[bool] = []

        holder.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        progress = self._request_with_classifier(
            classifier,
            lambda _report: None,
            lambda: done.append(True),
            dashboard=dashboard,
            footer_bar=footer_bar,
        ).submit(evaluator)

        self.assertIsNone(progress)
        self.assertEqual(done, [True])
        classifier.cached_report_job.assert_not_called()



class ViewOverrideTests(_StorageTestCase):
    """인코딩 임시 보기 동안 표시 설정과 선택 저장, 종료 저장이 평소 보기를 덮지 않는지 검증"""

    def _proxy(self) -> VideoSortFilterProxyModel:
        model = VideoTableModel()
        model.set_data_source(
            [make_eval(video=make_video(filename="a.mp4")), make_eval(video=make_video(filename="b.mp4"))],
            root_dir="C:/work",
        )
        proxy = VideoSortFilterProxyModel()
        proxy.setSourceModel(model)
        return proxy

    def test_view_override_keeps_ordinary_filters_and_sort(self) -> None:
        """임시 보기의 검색, 열 필터, 정렬이 현재 폴더 상태와 레코드에 반영되지 않는지 검증"""
        first = self._directory("first")
        first_key = normalize_root_key(first)
        coordinator = self._coordinator()
        coordinator.persistence.load_folder_view_state(first)
        proxy = self._proxy()
        proxy.set_search_text("a")
        proxy.set_column_filter(
            VideoTableModel.COL_CODEC, ColumnFilterRule(selected_values=frozenset({"h264"}))
        )
        bar = mock.Mock()
        bar.search_edit.text.return_value = "a"
        coordinator.set_view_override(True)
        self.assertTrue(coordinator.view_override_active)

        with _recording_timers() as timers:
            coordinator.persistence.sync_filters_to_state(bar)
            coordinator.persistence.sync_sort_keys(proxy)
            coordinator.persistence.sync_column_filters(proxy)
            coordinator.persistence.flush_folder_view_state()
            self.assertEqual(timers.created, [])

        self.assertEqual(coordinator.view_filters.search, "")
        self.assertEqual(coordinator.view_filters.columns, {})
        self.assertEqual(coordinator.view_filters.sort_keys, [])
        self.assertEqual(load_table_view_state(first_key), {})

        coordinator.set_view_override(False)
        coordinator.persistence.sync_filters_to_state(bar)
        self.assertEqual(coordinator.view_filters.search, "a")
        coordinator.persistence.flush_folder_view_state()
        saved = filter_state_from_dict(
            load_table_view_state(first_key).get(VIEW_STATE_VIEW_FILTERS_KEY)
        )
        self.assertEqual(saved.search, "a")

    def test_view_override_skips_selection_persistence(self) -> None:
        """임시 보기의 선택이 작업 폴더 선택 DB 저장 예약으로 넘어가지 않는지 검증"""
        first = self._directory("first")
        coordinator = self._coordinator()
        coordinator.set_view_override(True)
        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection({"a.mp4"}))
            coordinator.persistence.flush_pending_selection()
            self.assertEqual(timers.created, [])
        self.assertEqual(load_table_selection(normalize_root_key(first)), set())

    def test_view_override_skips_the_immediate_save_and_keeps_the_pending_one(self) -> None:
        """폴더 전환의 즉시 선택 저장이 임시 보기 선택을 쓰지 않고 대기 저장도 취소하지 않는지 검증"""
        first = self._directory("first")
        root_key = normalize_root_key(first)
        coordinator = self._coordinator()
        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection({"a.mp4"}))
            timer = _only_timer(timers)
            coordinator.set_view_override(True)

            coordinator.persistence.save_current_selection(_report(first), _view_selection({"b.mp4"}))

            self.assertEqual(load_table_selection(root_key), set())
            self.assertEqual(timer.stop_count, 0)
            coordinator.set_view_override(False)
            timer.fire()
        self.assertEqual(load_table_selection(root_key), {"a.mp4"})



class SelectionPersistTests(_StorageTestCase):
    """표 선택 저장 예약이 마지막 값 한 번만, 해당 루트에만 기록되는지 검증"""

    def test_two_schedules_for_one_root_write_once_with_the_last_value(self) -> None:
        """A 루트의 예약을 두 번 바꾼 뒤 flush를 두 번 불러도 마지막 값 한 번만 쓰고 B 행은 남는지 검증"""
        first = self._directory("first")
        second = self._directory("second")
        first_key = normalize_root_key(first)
        second_key = normalize_root_key(second)
        save_table_selection(first_key, {"old.mp4"})
        save_table_selection(second_key, {"keep.mp4"})
        coordinator = self._coordinator()

        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection({"a.mp4"}))
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection({"c.mp4"}))
            timer = _only_timer(timers)
            self.assertEqual(timer.start_count, 2)
            with mock.patch.object(
                persistence_module, "save_table_selection", wraps=save_table_selection
            ) as writer:
                coordinator.persistence.flush_pending_selection()
                coordinator.persistence.flush_pending_selection()
            self.assertEqual(writer.call_count, 1)
            self.assertEqual(writer.call_args.args[0], first_key)
            self.assertEqual(writer.call_args.args[1], frozenset({"c.mp4"}))

        self.assertEqual(load_table_selection(first_key), {"c.mp4"})
        self.assertEqual(load_table_selection(second_key), {"keep.mp4"})

    def test_timer_timeout_reaches_the_flush_slot(self) -> None:
        """예약 때 만든 단발 타이머의 timeout을 발동하면 실제 flush 슬롯이 DB에 기록하는지 검증"""
        first = self._directory("first")
        first_key = normalize_root_key(first)
        coordinator = self._coordinator()
        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection({"a.mp4"}))
            _only_timer(timers).fire()
        self.assertEqual(load_table_selection(first_key), {"a.mp4"})

    def test_reverting_to_the_saved_selection_does_not_write(self) -> None:
        """저장 기준과 같은 선택으로 되돌리면 예약을 만들지 않고 flush도 쓰지 않는지 검증"""
        first = self._directory("first")
        first_key = normalize_root_key(first)
        save_table_selection(first_key, {"a.mp4"})
        coordinator = self._coordinator()
        coordinator.persistence.restore_pending_selection(first, mock.Mock())
        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection({"a.mp4"}))
            self.assertEqual(timers.created, [])
            with mock.patch.object(
                persistence_module, "save_table_selection", wraps=save_table_selection
            ) as writer:
                coordinator.persistence.flush_pending_selection()
            writer.assert_not_called()
        self.assertEqual(load_table_selection(first_key), {"a.mp4"})

    def test_empty_selection_clears_only_that_root(self) -> None:
        """빈 선택을 저장하면 그 루트의 행만 지우고 다른 루트 선택은 남는지 검증"""
        first = self._directory("first")
        second = self._directory("second")
        first_key = normalize_root_key(first)
        second_key = normalize_root_key(second)
        save_table_selection(first_key, {"a.mp4"})
        save_table_selection(second_key, {"b.mp4"})
        coordinator = self._coordinator()
        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection(set()))
            _only_timer(timers).fire()
        self.assertEqual(load_table_selection(first_key), set())
        self.assertEqual(load_table_selection(second_key), {"b.mp4"})

    def test_cancel_drops_the_pending_selection(self) -> None:
        """대기 저장을 취소하면 예약을 없애고 DB를 건드리지 않는지 검증"""
        first = self._directory("first")
        first_key = normalize_root_key(first)
        save_table_selection(first_key, {"a.mp4"})
        coordinator = self._coordinator()
        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection({"x.mp4"}))
            timer = _only_timer(timers)
            coordinator.persistence.cancel_selection_persist()
            self.assertEqual(timer.stop_count, 1)
            with mock.patch.object(
                persistence_module, "save_table_selection", wraps=save_table_selection
            ) as writer:
                coordinator.persistence.flush_pending_selection()
            writer.assert_not_called()
        self.assertEqual(load_table_selection(first_key), {"a.mp4"})


    def test_pending_selection_survives_the_temporary_view(self) -> None:
        """임시 보기로 들어가 즉시 저장을 건너뛰어도 대기 중인 평소 선택 예약은 그대로 실행되는지 검증"""
        first = self._directory("first")
        first_key = normalize_root_key(first)
        coordinator = self._coordinator()
        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection({"a.mp4"}))
            timer = _only_timer(timers)
            coordinator.set_view_override(True)
            coordinator.persistence.save_current_selection(_report(first), _view_selection({"b.mp4"}))
            self.assertEqual(load_table_selection(first_key), set())
            coordinator.set_view_override(False)
            timer.fire()
        self.assertEqual(load_table_selection(first_key), {"a.mp4"})

    def test_without_a_report_nothing_is_scheduled_or_written(self) -> None:
        """리포트가 없으면 선택 저장을 예약하지 않고 flush도 쓰지 않는지 검증"""
        coordinator = self._coordinator()
        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(None, _view_selection({"a.mp4"}))
            coordinator.persistence.flush_pending_selection()
            self.assertEqual(timers.created, [])

    def test_normal_view_saves_immediately_and_cancels_the_pending_value(self) -> None:
        """일반 보기의 즉시 저장은 대기 값을 버리고 현재 선택을 바로 기록해 이후 flush가 쓰지 않는지 검증"""
        first = self._directory("first")
        first_key = normalize_root_key(first)
        coordinator = self._coordinator()
        with _recording_timers() as timers:
            coordinator.persistence.schedule_selection_persist(_report(first), _view_selection({"a.mp4"}))
            timer = _only_timer(timers)
            with mock.patch.object(
                persistence_module, "save_table_selection", wraps=save_table_selection
            ) as writer:
                coordinator.persistence.save_current_selection(_report(first), _view_selection({"b.mp4"}))
                timer.fire()
            self.assertEqual(writer.call_count, 1)
        self.assertEqual(load_table_selection(first_key), {"b.mp4"})



class RecordPreservationTests(_StorageTestCase):
    """정리와 재기록에서 다른 루트의 지정과 선택, 경고, 상태 교체 수명을 보존하는지 검증"""

    def test_legacy_designation_map_is_migrated_on_first_read(self) -> None:
        """설정 파일에만 남은 옛 직접 지정 맵이 처음 DB를 만들 때 옮겨지는지 검증"""
        legacy_root = self._directory("legacy")
        legacy_key = normalize_root_key(legacy_root)
        config_path = os.path.join(self.root, "data", "config.json")
        os.makedirs(os.path.dirname(config_path), exist_ok=True)
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump({"ui": {"manual_target_tiers": {legacy_key: {"same.mp4": "720p"}}}}, handle)

        coordinator = self._coordinator()

        self.assertEqual(coordinator.state.ui.manual_target_tiers, {legacy_key: {"same.mp4": "720p"}})
        self.assertEqual(load_manual_target_store({}), {legacy_key: {"same.mp4": "720p"}})

    def test_clearing_one_root_keeps_other_rows_and_does_not_resurrect_them(self) -> None:
        """한 루트의 지정과 선택을 지운 뒤 reload와 persist를 거쳐도 다른 루트 기록만 남는지 검증"""
        first = self._directory("first")
        second = self._directory("second")
        first_key = normalize_root_key(first)
        second_key = normalize_root_key(second)
        save_manual_target_store(
            {
                first_key: {"same.mp4": "720p", "a_only.mp4": "1080p"},
                second_key: {"same.mp4": "encode"},
            }
        )
        save_scale_algorithm_store(
            {
                first_key: {"same.mp4": "lanczos"},
                second_key: {"same.mp4": "bilinear"},
            }
        )
        save_table_selection(first_key, {"same.mp4", "a_only.mp4"})
        save_table_selection(second_key, {"same.mp4"})
        coordinator = self._coordinator(first)
        self.assertEqual(
            coordinator.state.ui.manual_target_tiers,
            {
                first_key: {"same.mp4": "720p", "a_only.mp4": "1080p"},
                second_key: {"same.mp4": "encode"},
            },
        )

        coordinator.apply_manual_targets(["same.mp4", "a_only.mp4"], None)
        coordinator.clear_scale_algorithms()
        coordinator.persistence.save_current_selection(
            _report(first, ["same.mp4", "a_only.mp4"]), _view_selection(set())
        )

        self.assertEqual(load_manual_target_store({}), {second_key: {"same.mp4": "encode"}})
        self.assertEqual(load_scale_algorithm_store(), {second_key: {"same.mp4": "bilinear"}})
        self.assertEqual(load_table_selection(first_key), set())
        self.assertEqual(load_table_selection(second_key), {"same.mp4"})

        with (
            mock.patch.object(
                persistence_module, "save_manual_target_store", wraps=save_manual_target_store
            ) as manual_writer,
            mock.patch.object(
                persistence_module, "save_scale_algorithm_store", wraps=save_scale_algorithm_store
            ) as scale_writer,
        ):
            coordinator.reload_manual_targets()
            coordinator.persist()
            coordinator.persist()
        manual_writer.assert_not_called()
        scale_writer.assert_not_called()
        self.assertEqual(load_manual_target_store({}), {second_key: {"same.mp4": "encode"}})
        self.assertEqual(load_scale_algorithm_store(), {second_key: {"same.mp4": "bilinear"}})
        self.assertEqual(load_table_selection(first_key), set())

        restarted = self._coordinator(first)
        self.assertEqual(restarted.state.ui.manual_target_tiers, {second_key: {"same.mp4": "encode"}})
        self.assertEqual(
            restarted.state.ui.scale_algorithms, {second_key: {"same.mp4": "bilinear"}}
        )


    def test_setting_write_failure_keeps_the_warning_and_still_writes_designations(self) -> None:
        """설정 파일 저장이 실패하면 경고를 남기고 뒤따르는 지정 DB 저장은 계속하는지 검증"""
        first = self._directory("first")
        first_key = normalize_root_key(first)
        save_manual_target_store({first_key: {"same.mp4": "720p"}})
        coordinator = self._coordinator(first)

        with (
            mock.patch.object(
                persistence_module, "save_app_state", side_effect=OSError("디스크 가득 참")
            ),
            self.assertLogs("src.gui.controllers.session_controller", level="WARNING") as logs,
        ):
            coordinator.apply_manual_targets(["same.mp4"], "1080p")

        self.assertTrue(any("통합 설정 파일 저장 실패" in line for line in logs.output))
        self.assertEqual(load_manual_target_store({}), {first_key: {"same.mp4": "1080p"}})

    def test_state_replaced_after_a_scheduled_persist_writes_the_new_state(self) -> None:
        """설정 저장을 예약한 뒤 상태 객체를 교체하면 타이머가 실행 순간의 새 상태를 기록하는지 검증"""
        coordinator = self._coordinator()
        coordinator.state.ui.preview_volume = 10
        with _recording_timers() as timers:
            coordinator.persistence.schedule_preview_persist()
            timer = _only_timer(timers)
            fresh = AppState()
            fresh.ui.preview_volume = 42
            coordinator.state = fresh
            timer.fire()
        self.assertEqual(load_app_state().ui.preview_volume, 42)


if __name__ == "__main__":
    unittest.main()


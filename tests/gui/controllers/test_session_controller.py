"""세션 코디네이터의 설정 반영 단위 테스트"""

import os
import threading
import unittest
from collections.abc import Callable
from typing import cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtWidgets import QApplication, QHeaderView, QWidget

from src.core.analysis.frame_analysis import ActiveRegion
from src.core.analysis.frame_analysis_runner import FrameAnalysisResult
from src.core.models import SummaryReport
from src.core.settings.state_codec import AppState
from src.core.settings.ui_state import ColumnFilterSnapshot
from src.gui.controllers.report_evaluator import ReportEvaluator
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.table.column_filters import ColumnFilterRule
from src.gui.table.proxy_model import VideoSortFilterProxyModel
from src.gui.table.table_model import VideoTableModel
from src.gui.widgets.bento_dashboard import BentoDashboard
from src.gui.widgets.footer_bar import REEVALUATION_STATUS_TEXT, FooterBar
from src.service.session import ClassifierSession
from tests._factories import make_eval, make_report, make_video

_APP = QApplication.instance() or QApplication([])
_STALE_ACTION_VALUE: str = "품질 23.9 인코딩"
_LOGGER_NAME: str = "src.gui.table.table_state_sync"


def _visible(proxy: VideoSortFilterProxyModel) -> list[str]:
    """프록시가 보여 주는 파일 이름 목록"""
    return [ev.video.filename for ev in proxy.iter_visible_evaluations()]


class RestoreTableStateTests(unittest.TestCase):
    """복원할 때 사라진 선택 값을 저장 상태에서도 지워 같은 안내가 반복되지 않는지 검증"""

    def _coordinator(self, columns: dict[str, ColumnFilterSnapshot]) -> SessionCoordinator:
        """열 필터 저장값만 가진 세션 조율자, 저장 예약은 대역"""
        coordinator = SessionCoordinator.__new__(SessionCoordinator)
        coordinator.state = AppState()
        coordinator.state.ui.filters.columns = dict(columns)
        coordinator.state.ui.filters.sort_keys = []
        coordinator._schedule_persist = mock.Mock()
        return coordinator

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

    def test_stale_column_is_removed_from_the_saved_state(self) -> None:
        """사라진 선택 값만 있던 열은 저장 상태에서 지우고 저장을 예약하는지 검증"""
        coordinator = self._coordinator(
            {"action": ColumnFilterSnapshot(selected_values=(_STALE_ACTION_VALUE,))}
        )
        with self.assertLogs(_LOGGER_NAME, level="INFO"):
            coordinator.restore_table_state(self._proxy(), self._table_view())
        self.assertEqual(coordinator.state.ui.filters.columns, {})
        cast("mock.Mock", coordinator._schedule_persist).assert_called_once()

    def test_second_restore_keeps_the_cleaned_state_and_does_not_log(self) -> None:
        """한 번 복원한 뒤에는 저장 상태에 사라진 값이 없어 두 번째 복원이 기록을 남기지 않는지 검증"""
        coordinator = self._coordinator(
            {
                "action": ColumnFilterSnapshot(
                    selected_values=(make_eval().action_label, _STALE_ACTION_VALUE)
                )
            }
        )
        with self.assertLogs(_LOGGER_NAME, level="INFO"):
            coordinator.restore_table_state(self._proxy(), self._table_view())
        saved = coordinator.state.ui.filters.columns
        self.assertEqual(
            saved, {"action": ColumnFilterSnapshot(selected_values=(make_eval().action_label,))}
        )
        with self.assertNoLogs(_LOGGER_NAME, level="INFO"):
            coordinator.restore_table_state(self._proxy(), self._table_view())
        self.assertEqual(coordinator.state.ui.filters.columns, saved)

    def test_unchanged_state_does_not_schedule_a_save(self) -> None:
        """버릴 값이 없으면 저장 상태를 건드리지도 저장을 예약하지도 않는지 검증"""
        live = make_eval().action_label
        coordinator = self._coordinator(
            {"action": ColumnFilterSnapshot(selected_values=(live,))}
        )
        with self.assertNoLogs(_LOGGER_NAME, level="INFO"):
            coordinator.restore_table_state(self._proxy(), self._table_view())
        self.assertEqual(
            coordinator.state.ui.filters.columns,
            {"action": ColumnFilterSnapshot(selected_values=(live,))},
        )
        cast("mock.Mock", coordinator._schedule_persist).assert_not_called()

    def test_stale_active_frame_filter_is_removed_and_persisted(self) -> None:
        """이전 표기의 활성 화면 선택은 복원 뒤 저장 상태에서도 지우고 저장을 예약하는지 검증"""
        coordinator = self._coordinator(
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
            coordinator.restore_table_state(proxy, self._table_view())
        self.assertEqual(coordinator.state.ui.filters.columns, {})
        self.assertIsNone(proxy.get_column_filter(VideoTableModel.COL_ACTIVE_FRAME))
        self.assertEqual(_visible(proxy), ["a.mp4"])
        cast("mock.Mock", coordinator._schedule_persist).assert_called_once()


class ApplyFrameMinTierTests(unittest.TestCase):
    """화질 분석 대상 해상도 변경이 세션 상태, 분류기, 저장에 반영되는지 검증"""

    def test_updates_state_classifier_and_persists(self) -> None:
        """새 측정 대상 값이 반환 설정과 상태에 담기고 분류기, 저장이 함께 갱신됨"""
        fake = mock.Mock()
        fake.state = AppState()
        result = SessionCoordinator.apply_frame_min_tier(
            cast("SessionCoordinator", fake), "720p"
        )
        self.assertEqual(result.encode.frame_analysis_min_tier, "720p")
        self.assertEqual(
            fake.state.to_classifier_config().encode.frame_analysis_min_tier, "720p"
        )
        fake.classifier.set_config.assert_called_once_with(result)
        fake.persist.assert_called_once()


class ApplySettingsClassifierLifecycleTests(unittest.TestCase):
    """설정 확정으로 분류기가 바뀌거나 사라지면 이전 인스턴스를 닫는지 검증"""

    def _coordinator(self) -> tuple[SessionCoordinator, mock.Mock]:
        """실제 상태와 대역 위젯을 가진 세션 조율자, 이전 분류기는 DB 연결을 닫는 대역"""
        coordinator = SessionCoordinator.__new__(SessionCoordinator)
        coordinator.state = AppState()
        previous = mock.Mock()
        previous.root_dir = "C:/work"
        coordinator.classifier = previous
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
        coordinator, previous = self._coordinator()

        self._apply(coordinator, "")

        previous.close.assert_called_once()
        self.assertIsNone(coordinator.classifier)

    def test_keeping_the_same_classifier_does_not_close_it(self) -> None:
        """같은 분류기를 그대로 쓰는 폴더 변경에서는 닫지 않는지 검증"""
        coordinator, previous = self._coordinator()
        with mock.patch("src.gui.controllers.session_controller.are_all_valid_dirs", return_value=True):
            self._apply(coordinator, "C:/other")

        previous.close.assert_not_called()
        self.assertIs(coordinator.classifier, previous)


class ManualTargetAndSelectionResetTests(unittest.TestCase):
    """정리 뒤 직접 지정과 선택 기억을 DB 기준으로 다시 맞추는지 검증"""

    def _coordinator(self) -> SessionCoordinator:
        """DB와 설정 저장을 대역으로 바꾼 세션 조율자"""
        coordinator = SessionCoordinator.__new__(SessionCoordinator)
        coordinator.state = AppState()
        coordinator.state.ui.manual_target_tiers = {"root": {"a.mp4": "720p"}}
        coordinator._saved_manual_targets = {"root": {"a.mp4": "720p"}}
        coordinator.classifier = mock.Mock()
        coordinator._saved_selections_by_root = {"root": frozenset({"a.mp4"})}
        coordinator._pending_selection_save = ("root", frozenset({"a.mp4"}))
        coordinator._selection_persist_timer = None
        return coordinator

    def test_reload_manual_targets_clears_memory_and_resets_saved_baseline(self) -> None:
        """직접 지정을 DB에서 다시 읽어 빈 값을 반영하고 저장 기준도 맞추는지 검증"""
        coordinator = self._coordinator()
        with mock.patch(
            "src.gui.controllers.session_controller.load_manual_target_store", return_value={}
        ) as load:
            coordinator.reload_manual_targets()
        load.assert_called_once_with({})
        self.assertEqual(coordinator.state.ui.manual_target_tiers, {})
        self.assertEqual(coordinator._saved_manual_targets, {})
        classifier = cast("mock.Mock", coordinator.classifier)
        classifier.set_manual_target_store.assert_called_once_with({})

    def test_clear_saved_selections_drops_cached_and_pending_selection(self) -> None:
        """선택 기억을 비우면 세션이 기억한 값과 대기 중인 저장이 사라지는지 검증"""
        coordinator = self._coordinator()
        coordinator.clear_saved_selections()
        self.assertEqual(coordinator._saved_selections_by_root, {})
        self.assertIsNone(coordinator._pending_selection_save)


class ScaleAlgorithmDesignationTests(unittest.TestCase):
    """영상별 크기 조절 방식 지정이 세션에 설정되고 상태에 반영되어 저장되는지 검증"""

    def _coordinator(self, classifier: mock.Mock | None) -> SessionCoordinator:
        coordinator = SessionCoordinator.__new__(SessionCoordinator)
        coordinator.state = AppState()
        coordinator.classifier = cast("ClassifierSession | None", classifier)
        return coordinator

    def test_apply_sets_the_algorithm_and_persists_both_maps(self) -> None:
        """지정하면 세션에 값을 넣고 두 지정 맵을 상태에 옮겨 저장하는지 검증"""
        classifier = mock.Mock()
        classifier.manual_target_store = {"root": {"a.mp4": "720p"}}
        classifier.scale_algorithm_store = {"root": {"a.mp4": "lanczos"}}
        coordinator = self._coordinator(classifier)
        with mock.patch.object(SessionCoordinator, "persist") as persist:
            coordinator.apply_scale_algorithm(["a.mp4"], "lanczos")
        classifier.set_scale_algorithm.assert_called_once_with(["a.mp4"], "lanczos")
        self.assertEqual(coordinator.state.ui.scale_algorithms, {"root": {"a.mp4": "lanczos"}})
        self.assertEqual(coordinator.state.ui.manual_target_tiers, {"root": {"a.mp4": "720p"}})
        persist.assert_called_once_with()

    def test_clear_removes_every_algorithm_and_persists(self) -> None:
        """모두 해제하면 세션에서 비우고 빈 맵을 상태에 옮겨 저장하는지 검증"""
        classifier = mock.Mock()
        classifier.manual_target_store = {}
        classifier.scale_algorithm_store = {}
        coordinator = self._coordinator(classifier)
        coordinator.state.ui.scale_algorithms = {"root": {"a.mp4": "lanczos"}}
        with mock.patch.object(SessionCoordinator, "persist") as persist:
            coordinator.clear_scale_algorithms()
        classifier.clear_scale_algorithms.assert_called_once_with()
        self.assertEqual(coordinator.state.ui.scale_algorithms, {})
        persist.assert_called_once_with()

    def test_without_a_session_nothing_happens(self) -> None:
        """세션이 없으면 두 동작 모두 저장하지 않는지 검증"""
        coordinator = self._coordinator(None)
        with mock.patch.object(SessionCoordinator, "persist") as persist:
            coordinator.apply_scale_algorithm(["a.mp4"], "lanczos")
            coordinator.clear_scale_algorithms()
        persist.assert_not_called()

    def test_designation_changes_invalidate_the_planned_commands(self) -> None:
        """지정을 바꾸면 표의 예정 명령 캐시를 비우도록 연결한 콜백을 부르는지 검증

        인자 열이 지정 전 방식으로 만든 명령을 그대로 보여 주지 않게 하려면 캐시를 비워야 함
        """
        classifier = mock.Mock()
        classifier.manual_target_store = {}
        classifier.scale_algorithm_store = {}
        coordinator = self._coordinator(classifier)
        invalidated: list[bool] = []
        coordinator.planned_commands_changed = lambda: invalidated.append(True)
        with mock.patch.object(SessionCoordinator, "persist"):
            coordinator.apply_scale_algorithm(["a.mp4"], "lanczos")
            coordinator.clear_scale_algorithms()
        self.assertEqual(len(invalidated), 2)

    def test_missing_invalidation_hook_is_tolerated(self) -> None:
        """캐시 무효화 연결이 없어도 지정 변경이 실패하지 않는지 검증"""
        classifier = mock.Mock()
        classifier.manual_target_store = {}
        classifier.scale_algorithm_store = {}
        coordinator = self._coordinator(classifier)
        coordinator.planned_commands_changed = None
        with mock.patch.object(SessionCoordinator, "persist"):
            coordinator.apply_scale_algorithm(["a.mp4"], "lanczos")


class SubmitCachedReevaluationTests(unittest.TestCase):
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

    def _coordinator(self, classifier: object) -> SessionCoordinator:
        """분류기와 상태만 가진 세션 조율자"""
        coordinator = SessionCoordinator.__new__(SessionCoordinator)
        coordinator.state = AppState()
        coordinator.classifier = cast("ClassifierSession | None", classifier)
        return coordinator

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
        coordinator = self._coordinator(classifier)
        dashboard, footer_bar = self._progress_widgets()
        evaluator = self._FakeEvaluator()
        applied: list[SummaryReport] = []
        done: list[bool] = []

        progress = coordinator.submit_cached_reevaluation(
            cast("ReportEvaluator", evaluator),
            applied.append,
            lambda: done.append(True),
            dashboard=dashboard,
            footer_bar=footer_bar,
        )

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
        coordinator = self._coordinator(mock.Mock())
        dashboard, footer_bar = self._progress_widgets()
        evaluator = self._FakeEvaluator(started=False)
        done: list[bool] = []
        applied: list[SummaryReport] = []

        progress = coordinator.submit_cached_reevaluation(
            cast("ReportEvaluator", evaluator),
            applied.append,
            lambda: done.append(True),
            dashboard=dashboard,
            footer_bar=footer_bar,
        )

        self.assertIsNone(progress)
        self.assertEqual(done, [True])
        self.assertEqual(applied, [])
        self.assertEqual(evaluator.start_calls, 0)
        self.assertFalse(dashboard.card_files.reevaluating)
        self.assertEqual(footer_bar.lbl_status.text(), "")

    def test_failure_cleans_up_the_progress_display(self) -> None:
        """작업이 결과 없이 끝나면 실패 정리 콜백이 진행 표시를 되돌리는지 검증"""
        coordinator = self._coordinator(mock.Mock())
        dashboard, footer_bar = self._progress_widgets()
        evaluator = self._FakeEvaluator()

        coordinator.submit_cached_reevaluation(
            cast("ReportEvaluator", evaluator),
            lambda _report: None,
            lambda: None,
            dashboard=dashboard,
            footer_bar=footer_bar,
        )
        assert evaluator.on_dropped is not None
        evaluator.on_dropped()
        self.assertFalse(dashboard.card_files.reevaluating)
        self.assertEqual(footer_bar.lbl_status.text(), "")

    def test_without_widgets_no_progress_is_shown(self) -> None:
        """진행 위젯을 넘기지 않으면 진행 표시 없이 제출하는지 검증"""
        classifier = mock.Mock()
        classifier.cached_report_job.return_value = lambda: make_report([])
        coordinator = self._coordinator(classifier)
        evaluator = self._FakeEvaluator()

        progress = coordinator.submit_cached_reevaluation(
            cast("ReportEvaluator", evaluator), lambda _report: None, lambda: None
        )

        self.assertIsNone(progress)
        self.assertIsNone(evaluator.on_progress)

    def test_closed_evaluator_does_not_touch_the_progress_widgets(self) -> None:
        """창이 닫힌 평가기에 늦게 도착한 제출은 위젯을 건드리지 않고 on_done만 부르는지 검증

        - 닫힌 창의 위젯을 늦은 신호가 건드리면 삭제된 Qt 객체 접근으로 프로세스가 중단됨
        """
        classifier = mock.Mock()
        classifier.cached_report_job.return_value = lambda: make_report([])
        coordinator = self._coordinator(classifier)
        dashboard, footer_bar = self._progress_widgets()
        evaluator = ReportEvaluator()
        evaluator.shutdown()
        done: list[bool] = []

        progress = coordinator.submit_cached_reevaluation(
            evaluator,
            lambda _report: None,
            lambda: done.append(True),
            dashboard=dashboard,
            footer_bar=footer_bar,
        )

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
        coordinator = self._coordinator(classifier)
        holder = QWidget()
        dashboard = BentoDashboard(holder)
        footer_bar = FooterBar(holder)
        evaluator = ReportEvaluator()
        evaluator.shutdown()
        done: list[bool] = []

        holder.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        progress = coordinator.submit_cached_reevaluation(
            evaluator,
            lambda _report: None,
            lambda: done.append(True),
            dashboard=dashboard,
            footer_bar=footer_bar,
        )

        self.assertIsNone(progress)
        self.assertEqual(done, [True])
        classifier.cached_report_job.assert_not_called()


class ViewOverrideTests(unittest.TestCase):
    """인코딩 임시 보기 동안 표시 설정과 선택 저장, 종료 저장이 평소 보기를 덮지 않는지 검증"""

    def _coordinator(self) -> SessionCoordinator:
        coordinator = SessionCoordinator.__new__(SessionCoordinator)
        coordinator.state = AppState()
        coordinator._view_override = False
        coordinator._pending_selection_save = None
        coordinator._selection_persist_timer = None
        coordinator._saved_selections_by_root = {}
        coordinator._schedule_persist = mock.Mock()
        coordinator.persist = mock.Mock()
        return coordinator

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
        """임시 보기의 검색, 열 필터, 정렬이 저장 상태와 지연 저장에 반영되지 않는지 검증"""
        coordinator = self._coordinator()
        proxy = self._proxy()
        proxy.set_search_text("a")
        proxy.set_column_filter(
            VideoTableModel.COL_CODEC, ColumnFilterRule(selected_values=frozenset({"h264"}))
        )
        bar = mock.Mock()
        bar.search_edit.text.return_value = "a"
        coordinator.set_view_override(True)
        self.assertTrue(coordinator.view_override_active)

        coordinator.sync_filters_to_state(bar)
        coordinator.sync_sort_keys(proxy)
        coordinator.sync_column_filters(proxy)

        self.assertEqual(coordinator.state.ui.filters.search, "")
        self.assertEqual(coordinator.state.ui.filters.columns, {})
        self.assertEqual(coordinator.state.ui.filters.sort_keys, [])
        schedule = cast("mock.Mock", coordinator._schedule_persist)
        schedule.assert_not_called()

        coordinator.set_view_override(False)
        coordinator.sync_filters_to_state(bar)
        self.assertEqual(coordinator.state.ui.filters.search, "a")
        self.assertEqual(schedule.call_count, 1)

    def test_view_override_skips_selection_persistence(self) -> None:
        """임시 보기의 선택이 작업 폴더 선택 DB 저장 예약으로 넘어가지 않는지 검증"""
        coordinator = self._coordinator()
        table_view = mock.Mock()
        table_view.get_selected_filenames.return_value = {"a.mp4"}
        coordinator.set_view_override(True)
        coordinator.schedule_selection_persist(make_report([]), table_view)
        self.assertIsNone(coordinator._pending_selection_save)

    def test_view_override_skips_the_immediate_save_and_keeps_the_pending_one(self) -> None:
        """폴더 전환의 즉시 선택 저장이 임시 보기 선택을 쓰지 않고 대기 저장도 취소하지 않는지 검증"""
        coordinator = self._coordinator()
        table_view = mock.Mock()
        table_view.get_selected_filenames.return_value = {"a.mp4"}
        pending = ("C:/work", frozenset({"b.mp4"}))
        coordinator._pending_selection_save = pending
        timer = mock.Mock()
        coordinator._selection_persist_timer = timer
        coordinator.set_view_override(True)

        with mock.patch.object(coordinator, "_write_selection_if_changed") as write:
            coordinator.save_current_selection(make_report([]), table_view)

        write.assert_not_called()
        timer.stop.assert_not_called()
        self.assertEqual(coordinator._pending_selection_save, pending)


if __name__ == "__main__":
    unittest.main()



if __name__ == "__main__":
    unittest.main()

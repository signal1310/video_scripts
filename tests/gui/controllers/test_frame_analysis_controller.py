"""화질 분석 컨트롤러의 요청 구성, 진행, 결과 반영, VR 보호, 후보 적용 검증"""

import os
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import ClassVar, NamedTuple, cast
from unittest import mock

from PyQt6 import sip
from PyQt6.QtWidgets import QApplication, QWidget

from src.core.analysis.file_fingerprint import compute_fingerprint
from src.core.analysis.frame_analysis import TierScore
from src.core.analysis.frame_analysis_runner import FrameAnalysisResult
from src.core.config import ClassifierConfig
from src.core.encode.ffmpeg_capability import FfmpegCapability
from src.core.models import ActiveFrame, SummaryReport, VideoEvaluation
from src.core.smart_action import SmartAction
from src.gui.controllers.frame_analysis_controller import (
    FRAME_ANALYSIS_FLUSH_MS,
    FrameAnalysisController,
    FrameAnalysisHost,
)
from src.gui.controllers.frame_analysis_events import (
    FrameAnalysisFinished,
    completion_status_text,
)
from src.gui.controllers.frame_analysis_targets import build_requests
from src.gui.controllers.frame_analysis_wiring import (
    FrameAnalysisWindow,
    attach_frame_analysis,
)
from src.gui.controllers.frame_analysis_worker import FrameAnalysisWorker
from src.gui.controllers.frame_cache_loader import (
    FrameCacheSnapshot,
    run_frame_cache_load,
)
from src.gui.frame_analysis_skip import SkipKind, skip_reason_for_batch_analysis
from src.gui.menus.menu_bar import MainMenuController
from src.gui.table.frame_analysis_columns import ACK_FULL, ACK_MANUAL, ACK_RESET
from src.gui.table.video_table_view import VideoTableView
from src.gui.widgets.filter_bar import FilterTuningBar
from src.gui.widgets.footer_bar import FooterBar
from src.service.frame_analysis.frame_analysis_record import FrameAnalysisRecord
from src.service.frame_analysis.frame_analysis_store import FrameAnalysisStore
from src.service.session import ClassifierSession
from tests._factories import make_eval, make_report, make_video
from tests._frame_analysis_fakes import make_failed_crop_result, make_frame_record, make_result
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


class _Signal:
    """connect한 슬롯을 기록하고 emit으로 직접 부르는 신호 대역"""

    def __init__(self) -> None:
        self.slots: list[Callable[..., None]] = []

    def connect(self, slot: Callable[..., None]) -> None:
        self.slots.append(slot)

    def emit(self, *args: object) -> None:
        for slot in list(self.slots):
            slot(*args)


class _SnapshotRecord(NamedTuple):
    """표에 넘긴 스냅샷 한 벌. 컨트롤러가 항목을 한 번에 묶어 넘기는지 확인용"""

    results: dict[str, FrameAnalysisResult] | None
    manual_vr: Iterable[str] | None
    crop_excluded: Iterable[str] | None
    manual_frames: dict[str, object] | None
    review_flagged: Iterable[str] | None
    vary_flagged: Iterable[str] | None


class _FakeModel:
    def __init__(self) -> None:
        self.modelReset = _Signal()
        self.results: dict[str, FrameAnalysisResult] = {}
        self.partial_calls: list[dict[str, FrameAnalysisResult]] = []
        self.manual_vr: frozenset[str] = frozenset()
        self.crop_excluded: frozenset[str] = frozenset()
        self.manual_frames: dict[str, object] = {}
        self.review_flagged: frozenset[str] = frozenset()
        self.vary_flagged: frozenset[str] = frozenset()
        self.snapshots: list[_SnapshotRecord] = []
        self.handlers: dict[str, object] = {}

    def set_frame_analysis_results(self, results: dict[str, FrameAnalysisResult]) -> None:
        self.results = dict(results)

    def update_frame_analysis_results(self, partial: dict[str, FrameAnalysisResult]) -> None:
        self.partial_calls.append(dict(partial))
        self.results.update(partial)

    def apply_frame_snapshot(
        self,
        results: dict[str, FrameAnalysisResult] | None = None,
        *,
        manual_vr: Iterable[str] | None = None,
        crop_excluded: Iterable[str] | None = None,
        manual_frames: dict[str, object] | None = None,
        review_flagged: Iterable[str] | None = None,
        vary_flagged: Iterable[str] | None = None,
    ) -> None:
        self.snapshots.append(
            _SnapshotRecord(
                results, manual_vr, crop_excluded, manual_frames, review_flagged, vary_flagged
            )
        )
        if results is not None:
            self.results = dict(results)
        if manual_vr is not None:
            self.manual_vr = frozenset(manual_vr)
        if crop_excluded is not None:
            self.crop_excluded = frozenset(crop_excluded)
        if manual_frames is not None:
            self.manual_frames = dict(manual_frames)
        if review_flagged is not None:
            self.review_flagged = frozenset(review_flagged)
        if vary_flagged is not None:
            self.vary_flagged = frozenset(vary_flagged)

    def is_manual_vr(self, filename: str) -> bool:
        return filename in self.manual_vr

    def set_frame_action_handlers(self, **handlers: object) -> None:
        self.handlers.update(handlers)

    def frame_candidates(self, evals: list[VideoEvaluation]) -> dict[str, str]:
        return {"a.mp4": "720p"}


class _FakeProxy:
    def __init__(self) -> None:
        self.sticky: dict[str, str] = {}
        self.active: bool = False
        self.review_only: bool = False
        self.vary_only: bool = False

    def add_sticky(self, kinds: dict[str, str]) -> None:
        self.sticky.update(kinds)

    def discard_sticky(self, names: Iterable[str], *, kind: str) -> None:
        for name in list(names):
            if self.sticky.get(name) == kind:
                del self.sticky[name]

    def sticky_acknowledged(self) -> dict[str, str]:
        return dict(self.sticky)


class _FakeView:
    def __init__(self) -> None:
        self.selection_changed = _Signal()
        self.table_model = _FakeModel()
        self.proxy_model = _FakeProxy()
        self.selected: list[VideoEvaluation] = []
        self.hidden: set[int] = set()

    def get_selected_evaluations(self) -> list[VideoEvaluation]:
        return list(self.selected)

    def get_selected_filenames(self) -> set[str]:
        return {ev.video.filename for ev in self.selected}

    def select_filenames(self, names: set[str]) -> None:
        self.selected = [ev for ev in self.selected if ev.video.filename in names]

    def isColumnHidden(self, col: int) -> bool:
        return col in self.hidden

    def setColumnHidden(self, col: int, hidden: bool) -> None:
        (self.hidden.add if hidden else self.hidden.discard)(col)


class _FakeFooter:
    def __init__(self) -> None:
        self.frame_analysis_cancel_requested = _Signal()
        self.destroyed = _Signal()
        self.progress: tuple[int, int, str] | None = None
        self.detail: str = ""
        self.remaining: str = ""
        self.effective: float | None = None
        self.tooltip: str = ""
        self.crop_only: bool = False
        self.cleared: int = 0
        # - 준비 중 표시가 켜져 있는지, 마지막 요청이 감지 전용이었는지
        self.preparing: bool = False
        self.preparing_crop_only: bool = False
        self.preparing_calls: int = 0

    def set_frame_analysis_preparing(self, *, crop_only: bool = False) -> None:
        self.preparing = True
        self.preparing_crop_only = crop_only
        self.preparing_calls += 1

    def set_frame_analysis_progress(
        self,
        completed: int,
        total: int,
        filename: str,
        *,
        detail: str = "",
        remaining: str = "",
        work_dir: str = "",
        crop_only: bool = False,
        effective_completed: float | None = None,
    ) -> None:
        self.progress = (completed, total, filename)
        self.detail = detail
        self.remaining = remaining
        self.crop_only = crop_only
        self.effective = effective_completed
        self.tooltip = f"임시 작업 폴더: {work_dir}" if work_dir else ""

    def clear_frame_analysis_progress(self) -> None:
        self.cleared += 1
        self.preparing = False


class _FakeMenu:
    def __init__(self) -> None:
        self.act_frame_selected = mock.Mock()
        self.act_frame_all = mock.Mock()
        self.act_crop_selected = mock.Mock()
        self.act_crop_all = mock.Mock()
        self.act_cancel = mock.Mock()
        self.act_frame_selected.triggered = _Signal()
        self.act_frame_all.triggered = _Signal()
        self.act_crop_selected.triggered = _Signal()
        self.act_crop_all.triggered = _Signal()
        self.act_cancel.triggered = _Signal()
        self.calls: list[dict[str, object]] = []

    def sync_frame_analysis_state(self, **state: object) -> None:
        self.calls.append(state)


class _FakeHistory:
    def __init__(self) -> None:
        self.commands: list[Callable[[], None]] = []

    def run_command(self, _label: str, action: Callable[[], None]) -> None:
        self.commands.append(action)
        action()


def _result() -> FrameAnalysisResult:
    """표에 반영할 대표 화질 분석 결과"""
    return make_result()


def _failed_crop_result() -> FrameAnalysisResult:
    """스캔에 실패한 여백 감지 전용 결과"""
    return make_failed_crop_result()


def _sync_snapshot(root_dir: str) -> FrameCacheSnapshot:
    """파일을 읽지 않고 표에 반영할 값을 직접 만든 캐시 스냅샷(적재 완료 경로 검증용)"""
    return FrameCacheSnapshot(
        root_dir=root_dir,
        requests=[],
        results={"a.mp4": _result()},
        manual_vr=frozenset({"a.mp4"}),
        crop_excluded=frozenset(),
        manual_frames={},
        review_flagged=frozenset({"a.mp4"}),
        vary_flagged=frozenset(),
    )


class _FakeWorker:
    def __init__(self, *_args: object, **_kwargs: object) -> None:
        self.progress = _Signal()
        self.stage_progress = _Signal()
        self.completed = _Signal()
        self.kwargs = _kwargs
        self.started = 0
        self.waited = 0
        self.cancelled = 0

    def start(self) -> None:
        self.started += 1

    def wait(self) -> None:
        self.waited += 1

    def cancel(self) -> None:
        self.cancelled += 1


class _SyncCacheWorker:
    """캐시 적재를 시작하는 자리에서 바로 끝내는 워커 대역(컨트롤러 테스트를 결정적으로 유지)"""

    instances: ClassVar[list["_SyncCacheWorker"]] = []

    def __init__(
        self,
        store: FrameAnalysisStore,
        evaluations: Iterable[VideoEvaluation],
        root_dir: str,
        config: ClassifierConfig,
        token: int,
        **_: object,
    ) -> None:
        self.completed = _Signal()
        self.cancelled = 0
        self.store = store
        self.evaluations = list(evaluations)
        self.root_dir = root_dir
        self.config = config
        self.token = token
        self.snapshot = run_frame_cache_load(
            store, self.evaluations, root_dir, config, threading.Event()
        )
        _SyncCacheWorker.instances.append(self)

    def start(self) -> None:
        self.completed.emit(self.token, self.snapshot)

    def isFinished(self) -> bool:
        return True

    def wait(self) -> None:
        return

    def cancel(self) -> None:
        self.cancelled += 1


class _DeferredCacheWorker(_SyncCacheWorker):
    """적재를 끝내지 않고 기다리다가 테스트가 finish를 부르면 결과를 보내는 워커 대역"""

    def __init__(
        self,
        store: FrameAnalysisStore,
        evaluations: Iterable[VideoEvaluation],
        root_dir: str,
        config: ClassifierConfig,
        token: int,
        **_: object,
    ) -> None:
        # - 시작 시점에는 읽지 않아 화면 스레드 경로가 파일을 읽지 않는지 확인할 수 있게 함
        self.completed = _Signal()
        self.cancelled = 0
        self.store = store
        self.evaluations = list(evaluations)
        self.root_dir = root_dir
        self.config = config
        self.token = token
        self.snapshot = None
        self.finished = False
        _SyncCacheWorker.instances.append(self)

    def start(self) -> None:
        return

    def finish(self) -> None:
        """적재를 마치고 결과를 보냄"""
        self.finished = True
        self.snapshot = run_frame_cache_load(
            self.store, self.evaluations, self.root_dir, self.config, threading.Event()
        )
        self.completed.emit(self.token, self.snapshot)

    def isFinished(self) -> bool:
        return self.finished


class _ControllerCase(GuiTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        with open(os.path.join(self.root, "a.mp4"), "wb") as handle:
            handle.write(b"video")
        self.ev = make_eval(video=make_video(filename="a.mp4"))
        self.report = make_report([self.ev], root_dir=self.root)
        self.store = FrameAnalysisStore(os.path.join(self.root, "video_cache.sqlite3"))
        self.addCleanup(self.store.close)
        self.view = _FakeView()
        self.footer = _FakeFooter()
        self.menu = _FakeMenu()
        self.filter_bar = _FakeFilterBar()
        self.shown = 0
        self.shown_modes: list[bool] = []
        self.notifications: list[str] = []
        self.reevaluated = 0
        self.started: list[bool] = []
        # - 캐시 적재를 테스트 안에서 바로 끝내 결정적으로 검증(실제 스레드 경로는 frame_cache_loader 테스트가 확인)
        sync_worker = mock.patch(
            "src.gui.controllers.frame_cache_loader.FrameCacheLoadWorker", _SyncCacheWorker
        )
        sync_worker.start()
        self.addCleanup(sync_worker.stop)
        _SyncCacheWorker.instances = []

    def _write_video(self, directory: str, filename: str) -> str:
        path = os.path.join(directory, filename)
        with open(path, "wb") as handle:
            handle.write(b"video")
        return path

    def _two_eval_report(self) -> tuple[VideoEvaluation, SummaryReport]:
        other = make_eval(video=make_video(filename="b.mp4"))
        self._write_video(self.root, "b.mp4")
        return other, make_report([self.ev, other], root_dir=self.root)

    def _record_for(self, filename: str, **overrides: object) -> FrameAnalysisRecord:
        """지금 파일의 식별 값에 맞춘 캐시 행, 지정 필드만 덮어씀"""
        path = os.path.join(self.root, filename)
        stat = os.stat(path)
        record = make_frame_record(
            filename,
            size=stat.st_size,
            mtime=stat.st_mtime_ns,
            fingerprint=compute_fingerprint(path, stat.st_size),
        )
        return replace(record, **overrides) if overrides else record

    def _re_evaluate(self, _done: Callable[[], None]) -> None:
        self.reevaluated += 1

    def _record_columns(self, crop_only: bool) -> None:
        self.shown += 1
        self.shown_modes.append(crop_only)

    def make_controller(
        self,
        *,
        report: SummaryReport | None = None,
        config: ClassifierConfig | None = None,
    ) -> FrameAnalysisController:
        host = FrameAnalysisHost(
            parent=QWidget(),
            table_view=cast("VideoTableView", self.view),
            footer=cast("FooterBar", self.footer),
            menu=cast("MainMenuController", self.menu),
            filter_bar=cast("FilterTuningBar", self.filter_bar),
            report_provider=lambda: report if report is not None else self.report,
            config_provider=(lambda: config) if config is not None else ClassifierConfig,
            classifier_provider=lambda: None,
            start_analysis=lambda include_keyframe: self.started.append(include_keyframe),
            is_busy=lambda: False,
            re_evaluate=self._re_evaluate,
            apply_candidates=lambda evals: self.notifications.append(f"apply:{len(evals)}"),
            show_columns=self._record_columns,
            notify=self.notifications.append,
        )
        return FrameAnalysisController(host, self.store)


class RequestBuildingTests(_ControllerCase):
    """평가 결과에서 화질 분석 요청을 만들고 VR 메타데이터와 수동 보호를 반영하는지 검증"""

    def test_build_requests_reads_stat_stream_summary_and_overrides(self) -> None:
        vr_summary = '[{"kind":"video","codec":"h264","attached_pic":false,"side_data_types":["Spherical Mapping"]}]'
        ev = make_eval(video=make_video(filename="a.mp4", stream_summary=vr_summary))
        requests = build_requests([ev], self.root, frozenset({os.path.join(self.root, "a.mp4")}))
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0].has_vr_metadata)
        self.assertTrue(requests[0].manual_vr)
        self.assertEqual(requests[0].filesize_bytes, 5)
        self.assertEqual(build_requests([ev], self.root, frozenset()), build_requests([ev], self.root, frozenset()))

    def test_build_requests_skips_missing_files(self) -> None:
        missing = make_eval(video=make_video(filename="missing.mp4"))
        self.assertEqual(build_requests([missing], self.root, frozenset()), [])





class ControllerTests(_ControllerCase):
    """컨트롤러가 캐시 반영, 메뉴 상태, 시작, 완료, VR 보호, 후보 적용을 조율하는지 검증"""

    def test_completion_status_text_mentions_cache_reuse(self) -> None:
        """완료 상태 줄이 요청 수와 캐시 재사용 수를 승인 문구로 알리는지 검증"""
        reused = FrameAnalysisFinished({"a.mp4": _result()}, total=1, cached_count=1)
        fresh = FrameAnalysisFinished({"a.mp4": _result()}, total=1)
        self.assertEqual(
            completion_status_text(reused), "화질 분석 완료: 1개 (캐시 재사용 1개)"
        )
        self.assertEqual(completion_status_text(fresh), "화질 분석 완료: 1개")
        self.assertEqual(completion_status_text(FrameAnalysisFinished({})), "")

    def test_completion_status_text_mentions_detection_failures(self) -> None:
        """감지에 실패한 영상이 있으면 완료 상태 줄에 실패 수를 함께 알리는지 검증"""
        failed = FrameAnalysisFinished({"a.mp4": _failed_crop_result()}, total=2)
        self.assertEqual(
            completion_status_text(failed, label="여백 감지"),
            "여백 감지 완료: 2개 (감지 실패 1개)",
        )
        both = FrameAnalysisFinished(
            {"a.mp4": _failed_crop_result(), "b.mp4": _failed_crop_result()},
            total=3,
            cached_count=1,
        )
        self.assertEqual(
            completion_status_text(both, label="여백 감지"),
            "여백 감지 완료: 3개 (캐시 재사용 1개, 감지 실패 2개)",
        )

    def test_completion_status_text_mentions_skip_counts(self) -> None:
        """배치가 영상을 건너뛰면 완료 상태 줄에 건너뜀 수와 주요 사유를 함께 알림"""
        finished = FrameAnalysisFinished({"a.mp4": _result()}, total=4)
        counts = {SkipKind.HDR: 1, SkipKind.EXCEPTION: 2}
        self.assertEqual(
            completion_status_text(finished, skip_counts=counts),
            "화질 분석 완료: 4개 (건너뜀 3개(HDR 1, 예외 규칙 2))",
        )
        self.assertEqual(
            completion_status_text(finished, skip_counts={SkipKind.MANUAL_TARGET: 1}),
            "화질 분석 완료: 4개 (건너뜀 1개(직접 지정 1))",
        )
        # - 건너뛴 영상이 없으면 기존 문구를 그대로 씀
        self.assertEqual(completion_status_text(finished), "화질 분석 완료: 4개")

    def test_completion_status_text_mentions_failed_scans_for_a_crop_run(self) -> None:
        """감지 전용 완료 상태 줄이 감지 실패 수를 함께 알리는지 검증"""
        finished = FrameAnalysisFinished(
            {"a.mp4": _failed_crop_result()}, total=1, crop_only=True
        )
        self.assertEqual(
            completion_status_text(finished, label="여백 감지"),
            "여백 감지 완료: 1개 (감지 실패 1개)",
        )

    def test_completion_announces_the_request_and_cache_reuse(self) -> None:
        """캐시만으로 끝난 분석도 상태 표시줄에서 완료와 재사용 수를 알리는지 검증"""
        controller = self.make_controller()
        controller._start_root = self.root
        controller._on_completed(FrameAnalysisFinished({"a.mp4": _result()}, total=1, cached_count=1))
        self.assertEqual(self.notifications[-1], "화질 분석 완료: 1개 (캐시 재사용 1개)")

    def test_reload_cached_reflects_empty_and_loaded_results(self) -> None:
        controller = self.make_controller()
        controller.reload_cached()
        self.assertEqual(self.view.table_model.results, {})
        self.view.table_model.modelReset.emit()
        self.assertTrue(self.menu.calls)
        controller.refresh_actions()

    def test_folder_scale_algorithms_reads_effective_values(self) -> None:
        """지정 맵에 남은 값이 아니라 실행 경로와 같은 유효값을 넘기는지 검증

        낡음으로 빠진 지정(b.mp4)은 전역 방식으로 바뀌어 요청에 담겨야 함
        """

        class _Classifier:
            scale_algorithms: ClassVar[dict[str, str]] = {"a.mp4": "lanczos", "b.mp4": "sinc"}

            def effective_scale_algorithm(self, filename: str) -> str:
                return "bicubic" if filename == "b.mp4" else self.scale_algorithms[filename]

        controller = self.make_controller()
        controller._host = replace(
            controller._host, classifier_provider=lambda: cast("ClassifierSession", _Classifier())
        )
        self.assertEqual(
            controller._folder_scale_algorithms(), {"a.mp4": "lanczos", "b.mp4": "bicubic"}
        )

    def test_folder_scale_algorithms_is_empty_without_a_session(self) -> None:
        """세션이 없으면 빈 사본을 돌려주는지 검증"""
        self.assertEqual(self.make_controller()._folder_scale_algorithms(), {})

    def test_reload_cached_applies_manual_vr_names(self) -> None:
        self.store.set_vr_override(
            source_path=os.path.join(self.root, "a.mp4"), filename="a.mp4", manual_vr=True
        )
        controller = self.make_controller()
        controller.reload_cached()
        self.assertEqual(self.view.table_model.manual_vr, frozenset({"a.mp4"}))

    def test_fingerprinting_stays_on_the_loader_thread(self) -> None:
        """복원 뒤 표를 다시 채울 때 파일 지문을 화면 스레드에서 계산하지 않는지 검증"""
        controller = self.make_controller()
        with mock.patch(
            "src.gui.controllers.frame_cache_loader.FrameCacheLoadWorker", _DeferredCacheWorker
        ), mock.patch(
            "src.gui.controllers.frame_analysis_targets.compute_fingerprint"
        ) as fingerprint:
            controller.reload_cached()
            fingerprint.assert_not_called()
            self.assertEqual(controller._requests, [])
        worker = cast("_DeferredCacheWorker", _SyncCacheWorker.instances[-1])
        worker.finish()
        self.assertEqual([request.filename for request in controller._requests], ["a.mp4"])

    def test_analysis_started_during_a_load_waits_and_reuses_its_requests(self) -> None:
        """캐시 적재 중 시작한 분석은 적재가 끝난 뒤 같은 요청으로 시작해 지문을 두 번 읽지 않음"""
        controller = self.make_controller()
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_cache_loader.FrameCacheLoadWorker", _DeferredCacheWorker
        ):
            controller.reload_cached()
            controller.analyze_all()
            self.assertIsNone(controller._worker)
            self.assertIsNotNone(controller._pending_start)
            worker = cast("_DeferredCacheWorker", _SyncCacheWorker.instances[-1])
            with mock.patch(
                "src.gui.controllers.frame_analysis_targets.compute_fingerprint",
                side_effect=compute_fingerprint,
            ) as fingerprint, mock.patch(
                "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
                return_value=capability,
            ), mock.patch(
                "src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker
            ):
                worker.finish()
            # - 적재가 파일마다 한 번만 읽고, 시작은 그 요청을 그대로 재사용
            self.assertEqual(fingerprint.call_count, 1)
        self.assertIsNotNone(controller._worker)
        self.assertIsNone(controller._pending_start)
        self.assertEqual(
            [(request.filename, request.fingerprint) for request in controller._requests],
            [("a.mp4", compute_fingerprint(os.path.join(self.root, "a.mp4"), 5))],
        )

    def test_start_while_cache_loads_shows_preparing_and_ignores_repeated_clicks(self) -> None:
        """캐시 적재를 기다리는 시작은 하단 준비 표시로 알리고, 다시 누른 클릭은 무시하는지 검증"""
        controller = self.make_controller()
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_cache_loader.FrameCacheLoadWorker", _DeferredCacheWorker
        ), mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch(
            "src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker
        ):
            controller.reload_cached()
            controller.analyze_all()
            self.assertEqual(self.footer.preparing_calls, 1)
            self.assertFalse(self.footer.preparing_crop_only)
            self.assertTrue(controller.is_running)
            self.assertTrue(self.menu.calls[-1]["running"])
            pending = controller._pending_start
            # - 준비 중에 다시 눌러도 실행이 겹치지 않고 기다리던 시작을 그대로 둠
            controller.analyze_all()
            controller.detect_crop_all()
            self.assertEqual(self.footer.preparing_calls, 1)
            self.assertEqual(controller._pending_start, pending)
            self.assertIsNone(controller._worker)
            # - 취소하면 기다리던 시작을 버리고 준비 표시와 메뉴 잠금을 푸는지 확인
            controller.cancel()
            self.assertIsNone(controller._pending_start)
            self.assertFalse(self.footer.preparing)
            self.assertFalse(controller.is_running)
            self.assertFalse(self.menu.calls[-1]["running"])
            self.assertIsNone(controller._worker)

    def test_preparing_state_turns_into_the_run_when_the_load_finishes(self) -> None:
        """적재가 끝나면 준비 표시를 지우고 같은 요청으로 실행을 시작하는지 검증"""
        controller = self.make_controller()
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_cache_loader.FrameCacheLoadWorker", _DeferredCacheWorker
        ):
            controller.reload_cached()
            self.view.selected = [self.ev]
            controller.detect_crop_selected()
            self.assertTrue(self.footer.preparing_crop_only)
            worker = cast("_DeferredCacheWorker", _SyncCacheWorker.instances[-1])
            with mock.patch(
                "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
                return_value=capability,
            ), mock.patch(
                "src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker
            ):
                worker.finish()
        self.assertIsNotNone(controller._worker)
        self.assertIsNone(controller._pending_start)
        # - 준비 표시가 실행 진행 표시로 바뀌어 준비 문구가 남지 않음
        self.assertFalse(self.footer.preparing)
        self.assertTrue(self.footer.crop_only)
        self.assertTrue(controller.is_running)

    def test_start_after_the_load_reuses_loaded_fingerprints(self) -> None:
        """적재가 끝난 뒤 같은 폴더에서 시작하면 파일 지문을 다시 계산하지 않는지 검증"""
        controller = self.make_controller()
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        controller.reload_cached()
        self.assertEqual([request.filename for request in controller._result_state.report_requests], ["a.mp4"])
        with mock.patch(
            "src.gui.controllers.frame_analysis_targets.compute_fingerprint"
        ) as fingerprint, mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch(
            "src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker
        ):
            controller.analyze_all()
            fingerprint.assert_not_called()
        self.assertTrue(controller.is_running)
        self.assertEqual(
            [(request.filename, request.fingerprint) for request in controller._requests],
            [("a.mp4", compute_fingerprint(os.path.join(self.root, "a.mp4"), 5))],
        )

    def test_stale_load_result_is_dropped_when_a_second_load_starts(self) -> None:
        """적재가 끝나기 전에 다시 적재하면 앞선 결과는 표에 반영되지 않음"""
        self.store.save(self._flagged_record())
        controller = self.make_controller()
        with mock.patch(
            "src.gui.controllers.frame_cache_loader.FrameCacheLoadWorker", _DeferredCacheWorker
        ):
            controller.reload_cached()
            first = cast("_DeferredCacheWorker", _SyncCacheWorker.instances[-1])
            controller.reload_cached()
            second = cast("_DeferredCacheWorker", _SyncCacheWorker.instances[-1])
            self.assertIsNot(first, second)
            self.assertEqual(first.cancelled, 1)
            first.finish()
            self.assertEqual(controller._result_state.results, {})
            self.assertEqual(self.view.table_model.results, {})
            second.finish()
        self.assertEqual(set(controller._result_state.results), {"a.mp4"})
        self.assertEqual(set(self.view.table_model.results), {"a.mp4"})
        self.assertEqual(self.filter_bar.review_count, 1)

    def test_root_switch_during_a_load_drops_the_previous_root_snapshot(self) -> None:
        """A 폴더 적재 중 B 폴더로 바꾸면 앞선 결과는 버리고 같은 이름의 새 경로 결과만 남는지 검증"""
        self.store.save(self._record_for("a.mp4", dark_outliers_ignored=True))
        new_root = os.path.join(self.root, "new")
        os.makedirs(new_root)
        new_path = os.path.join(new_root, "a.mp4")
        with open(new_path, "wb") as handle:
            handle.write(b"different-video")
        stat = os.stat(new_path)
        self.store.save(
            replace(
                make_frame_record(
                    "a.mp4",
                    size=stat.st_size,
                    mtime=stat.st_mtime_ns,
                    fingerprint=compute_fingerprint(new_path, stat.st_size),
                ),
                candidate_tier="1080p",
                tier_scores=(TierScore("1080p", 0.997, 98.5),),
            )
        )
        controller = self.make_controller()
        with mock.patch(
            "src.gui.controllers.frame_cache_loader.FrameCacheLoadWorker", _DeferredCacheWorker
        ):
            controller.reload_cached()
            previous = cast("_DeferredCacheWorker", _SyncCacheWorker.instances[-1])
            self.report = make_report(
                [make_eval(video=make_video(filename="a.mp4"))], root_dir=new_root
            )
            controller.reload_cached()
            current = cast("_DeferredCacheWorker", _SyncCacheWorker.instances[-1])
            self.assertEqual(previous.cancelled, 2)
            previous.finish()
            self.assertEqual(controller._result_state.results, {})
            self.assertEqual(self.view.table_model.review_flagged, frozenset())
            self.assertEqual(self.filter_bar.review_count, 0)
            current.finish()
        self.assertEqual(set(controller._result_state.results), {"a.mp4"})
        self.assertEqual(set(self.view.table_model.results), {"a.mp4"})
        self.assertEqual(self.view.table_model.results["a.mp4"].candidate_tier, "1080p")
        self.assertEqual(self.view.table_model.review_flagged, frozenset())
        self.assertEqual(self.filter_bar.review_count, 0)

    def test_failed_load_clears_the_preparing_state_and_still_starts(self) -> None:
        """적재가 결과 없이 끝나면 준비 표시를 지우고 기다리던 시작을 같은 폴더에서 이어서 실행하는지 검증"""
        controller = self.make_controller()
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_cache_loader.FrameCacheLoadWorker", _DeferredCacheWorker
        ):
            controller.reload_cached()
            controller.analyze_all()
            self.assertTrue(controller.is_running)
            worker = cast("_DeferredCacheWorker", _SyncCacheWorker.instances[-1])
            snapshots = len(self.view.table_model.snapshots)
            with mock.patch(
                "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
                return_value=capability,
            ), mock.patch(
                "src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker
            ):
                worker.completed.emit(worker.token, None)
        self.assertIsNone(controller._pending_start)
        self.assertFalse(self.footer.preparing)
        self.assertIsNotNone(controller._worker)
        self.assertTrue(controller.is_running)
        # - 결과 없이 끝난 적재는 표에 스냅샷을 남기지 않음
        self.assertEqual(len(self.view.table_model.snapshots), snapshots)
        self.assertEqual(self.view.table_model.results, {})

    def _flagged_record(self) -> FrameAnalysisRecord:
        """지금 a.mp4 파일의 식별 값에 맞춘 여백 확인 필요 캐시 행"""
        path = os.path.join(self.root, "a.mp4")
        stat = os.stat(path)
        return replace(
            make_frame_record(
                "a.mp4",
                size=stat.st_size,
                mtime=stat.st_mtime_ns,
                fingerprint=compute_fingerprint(path, stat.st_size),
            ),
            dark_outliers_ignored=True,
        )

    def test_reload_cached_publishes_review_flags_and_chip_count(self) -> None:
        """여백 확인 필요 영상이 표 표시 집합과 필터 칩 개수로 함께 드러나는지 검증"""
        self.store.save(self._flagged_record())
        controller = self.make_controller()
        controller.reload_cached()
        self.assertEqual(self.view.table_model.review_flagged, frozenset({"a.mp4"}))
        self.assertEqual(self.filter_bar.review_count, 1)

    def test_manual_frame_keeps_the_other_flag_chip_and_signal_count(self) -> None:
        """수동 활성 화면 적용이 다른 표시 집합, sticky 조치와 칩 수를 보존하고 같은 집합 재적용에 신호를 내지 않는지 검증"""
        _other, report = self._two_eval_report()
        with open(os.path.join(self.root, "b.mp4"), "wb") as handle:
            handle.write(b"other-video")
        self.store.save(self._record_for("a.mp4", dark_outliers_ignored=True))
        self.store.save(self._record_for("b.mp4", margins_vary=True))
        controller = self.make_controller(report=report)
        controller.reload_cached()
        self.assertEqual(self.view.table_model.review_flagged, frozenset({"a.mp4"}))
        self.assertEqual(self.view.table_model.vary_flagged, frozenset({"b.mp4"}))
        self.assertEqual((self.filter_bar.review_count, self.filter_bar.vary_count), (1, 1))
        applied = len(self.view.table_model.snapshots)

        controller.set_manual_active_frame([self.ev], ActiveFrame(1280, 720, 0, 180))
        # - 직접 지정으로 확인한 행은 여백 확인 필요에서 빠지고 구간별 여백 차이는 남음
        self.assertEqual(self.view.table_model.review_flagged, frozenset())
        self.assertEqual(self.view.table_model.vary_flagged, frozenset({"b.mp4"}))
        self.assertEqual((self.filter_bar.review_count, self.filter_bar.vary_count), (0, 1))
        self.assertEqual(self.view.proxy_model.sticky, {"a.mp4": ACK_MANUAL})
        # - 수동 지정 스냅샷과 바뀐 표시 집합 스냅샷 한 번씩만 표에 넘김
        self.assertEqual(len(self.view.table_model.snapshots), applied + 2)
        controller._result_state.apply_review_flags()
        self.assertEqual(len(self.view.table_model.snapshots), applied + 2)

    def test_saving_a_manual_frame_clears_the_review_flag_and_holds_it_off(self) -> None:
        """직접 지정을 저장하면 여백 확인 필요 표시와 보류가 함께 풀리고 저장되는지 검증"""
        path = os.path.join(self.root, "a.mp4")
        self.store.save(self._flagged_record())
        controller = self.make_controller()
        controller.reload_cached()
        self.assertEqual(self.filter_bar.review_count, 1)

        manual = ActiveFrame(1280, 720, 0, 180)
        controller.set_manual_active_frame([self.ev], manual)
        self.assertEqual(self.view.table_model.review_flagged, frozenset())
        self.assertEqual(self.filter_bar.review_count, 0)
        self.assertEqual(
            self.store.load_manual_active_frames({path: (1920, 1080)}), {path: manual}
        )
        # 직접 지정을 지워도 확인 표시가 남아 자동 감지로 되돌리기가 다시 경고를 띄우지 않음
        controller.set_manual_active_frame([self.ev], None)
        self.assertEqual(self.filter_bar.review_count, 0)
        self.assertEqual(self.view.table_model.review_flagged, frozenset())

    def test_apply_results_shows_columns_once_per_root(self) -> None:
        controller = self.make_controller()
        controller._result_state.results = {"a.mp4": _result()}
        controller._apply_results()
        controller._apply_results()
        self.assertEqual(self.shown, 1)
        self.assertEqual(self.shown_modes, [False])
        self.assertEqual(set(self.view.table_model.results), {"a.mp4"})

    def test_crop_and_quality_column_modes_are_tracked_separately(self) -> None:
        """감지 전용은 활성 화면 열만, 화질 분석은 두 열을 각각 한 번씩 표시하는지 검증"""
        controller = self.make_controller()
        controller._result_state.results = {"a.mp4": _result()}
        controller._apply_results(crop_only=True)
        controller._apply_results(crop_only=True)
        controller._apply_results(crop_only=False)
        self.assertEqual(self.shown_modes, [True, False])

    def test_toggle_manual_vr_updates_store_notice_and_results(self) -> None:
        controller = self.make_controller()
        controller._result_state.results = {"a.mp4": _result()}
        controller.toggle_manual_vr([self.ev], True)
        self.assertEqual(self.store.load_vr_overrides([os.path.join(self.root, "a.mp4")]), frozenset({os.path.join(self.root, "a.mp4")}))
        self.assertEqual(controller._result_state.results, {})
        self.assertIn("보호를 켰습니다", self.notifications[-1])
        controller.toggle_manual_vr([self.ev], False)
        self.assertIn("보호를 껐습니다", self.notifications[-1])

    def test_toggle_crop_exclusion_updates_store_model_and_notice(self) -> None:
        """잘라내기 제외 전환이 저장, 표 체크, 캐시 보존, 안내와 재평가를 함께 처리하는지 검증"""
        controller = self.make_controller()
        controller._result_state.results = {"a.mp4": _result()}
        path = os.path.join(self.root, "a.mp4")
        controller.toggle_crop_exclusion([self.ev], True)
        self.assertEqual(self.store.load_crop_exclusions([path]), frozenset({path}))
        self.assertEqual(self.view.table_model.crop_excluded, frozenset({"a.mp4"}))
        self.assertEqual(set(controller._result_state.results), {"a.mp4"})
        self.assertEqual(self.reevaluated, 1)
        self.assertEqual(
            self.notifications[-1],
            "여백 잘라내기 제외를 켰습니다. 이 영상은 인코딩할 때 화면 여백을 잘라내지 않습니다.",
        )
        controller.toggle_crop_exclusion([self.ev], False)
        self.assertEqual(self.store.load_crop_exclusions([path]), frozenset())
        self.assertEqual(self.view.table_model.crop_excluded, frozenset())
        self.assertEqual(self.reevaluated, 2)
        self.assertEqual(
            self.notifications[-1],
            "여백 잘라내기 제외를 껐습니다. 이 영상은 화면 여백이 감지되면 자동으로 잘라냅니다.",
        )

    def test_reload_cached_applies_crop_exclusions(self) -> None:
        """캐시 다시 읽기에서 저장된 잘라내기 제외가 표 체크 상태로 반영되는지 검증"""
        self.store.set_crop_exclusion(os.path.join(self.root, "a.mp4"), True)
        controller = self.make_controller()
        controller.reload_cached()
        self.assertEqual(self.view.table_model.crop_excluded, frozenset({"a.mp4"}))

    def test_set_manual_active_frame_saves_refreshes_and_clears(self) -> None:
        """사용자 지정 활성 화면이 저장, 표 반영, 재평가, 안내까지 처리되고 해제로 되돌아가는지 검증"""
        controller = self.make_controller()
        controller._result_state.results = {"a.mp4": _result()}
        manual = ActiveFrame(1280, 720, 0, 180)
        controller.set_manual_active_frame([self.ev], manual)
        path = os.path.join(self.root, "a.mp4")
        self.assertEqual(self.store.load_manual_active_frames({path: (1920, 1080)}), {path: manual})
        self.assertEqual(self.view.table_model.manual_frames, {"a.mp4": manual})
        self.assertEqual(set(controller._result_state.results), {"a.mp4"})
        self.assertEqual(self.reevaluated, 1)
        self.assertEqual(
            self.notifications[-1],
            "사용자 지정 활성 화면을 저장했습니다. 이 영상은 인코딩할 때 지정한 영역을 잘라냅니다.",
        )
        controller.set_manual_active_frame([self.ev], None)
        self.assertEqual(self.store.load_manual_active_frames({path: (1920, 1080)}), {})
        self.assertEqual(self.view.table_model.manual_frames, {})
        self.assertEqual(self.reevaluated, 2)
        self.assertEqual(
            self.notifications[-1],
            "사용자 지정 활성 화면을 지웠습니다. 이 영상은 자동으로 감지한 활성 화면을 씁니다.",
        )

    def test_set_manual_active_frame_returns_early_without_targets(self) -> None:
        """대상이 없으면 저장하지 않음"""
        controller = self.make_controller()
        controller.set_manual_active_frame([], ActiveFrame(1280, 720))
        self.assertEqual(self.reevaluated, 0)
        self.assertEqual(self.store.count_manual_active_frames(), 0)

    def test_set_manual_active_frame_relays_the_global_crop_setting(self) -> None:
        """직접 지정을 지울 때 표 갱신과 재평가를 그대로 요청하는지 검증

        - 재평가 뒤 미리 보기 창은 바뀐 활성 화면을 다시 받고, 설정을 따른 그 값을 겹침에 그대로 그림
        """
        self.store.save(self._flagged_record())
        config = ClassifierConfig()
        config.encode.crop_black_bars = False
        controller = self.make_controller(config=config)
        controller.set_manual_active_frame([self.ev], None)
        self.assertEqual(self.reevaluated, 1)
        self.assertEqual(self.view.table_model.manual_frames, {})
        self.assertEqual(self.filter_bar.review_count, 0)

    def test_reload_cached_applies_manual_active_frames(self) -> None:
        """캐시 다시 읽기에서 저장된 사용자 지정 활성 화면이 표에 반영되는지 검증"""
        manual = ActiveFrame(1280, 720, 0, 180)
        self.store.set_manual_active_frame(
            os.path.join(self.root, "a.mp4"), manual, frame_width=1920, frame_height=1080
        )
        controller = self.make_controller()
        controller.reload_cached()
        self.assertEqual(self.view.table_model.manual_frames, {"a.mp4": manual})

    def test_reload_cached_applies_one_batched_snapshot(self) -> None:
        """캐시 다시 읽기가 결과와 영상별 지정을 스냅샷 한 번으로 넘기고 표시 집합은 따로 한 번만 넘기는지 검증"""
        _other, report = self._two_eval_report()
        self.store.set_vr_override(
            source_path=os.path.join(self.root, "b.mp4"), filename="b.mp4", manual_vr=True
        )
        self.store.set_crop_exclusion(os.path.join(self.root, "b.mp4"), True)
        self.store.save(self._flagged_record())
        controller = self.make_controller(report=report)
        controller.reload_cached()
        snapshots = self.view.table_model.snapshots
        self.assertEqual(len(snapshots), 2)
        combined = snapshots[0]
        self.assertIn("a.mp4", combined.results or {})
        self.assertEqual(combined.manual_vr, frozenset({"b.mp4"}))
        self.assertEqual(combined.crop_excluded, frozenset({"b.mp4"}))
        # - 표시 집합은 배치 반영 뒤 따로 한 번만 넘겨 같은 행 구간을 다시 그리지 않음
        self.assertIsNone(combined.review_flagged)
        self.assertIsNone(combined.vary_flagged)
        self.assertEqual(snapshots[1].review_flagged, frozenset({"a.mp4"}))
        self.assertEqual(self.view.table_model.review_flagged, frozenset({"a.mp4"}))
        self.assertEqual(self.filter_bar.review_count, 1)

    def test_apply_snapshot_emits_the_batched_snapshot_once(self) -> None:
        """캐시 적재 완료가 스냅샷을 한 번만 반영하고, 같은 표시 집합을 다시 넘기지 않는지 검증"""
        controller = self.make_controller()
        controller._apply_snapshot(_sync_snapshot(self.root))
        self.assertEqual(len(self.view.table_model.snapshots), 2)
        controller._result_state.apply_review_flags()
        self.assertEqual(len(self.view.table_model.snapshots), 2)

    def test_apply_snapshot_skips_a_report_from_another_root(self) -> None:
        """다른 작업 폴더의 적재 결과는 표에 반영하지 않는지 검증"""
        controller = self.make_controller()
        controller._apply_snapshot(_sync_snapshot(os.path.join(self.root, "other")))
        self.assertEqual(self.view.table_model.snapshots, [])

    def test_set_manual_active_frame_pins_the_row_while_a_chip_filter_is_active(self) -> None:
        """칩 필터가 켜진 동안 확인한 영상은 확인 방법과 함께 고정 목록에 담기는지 검증"""
        controller = self.make_controller()
        controller._result_state.flags.set(frozenset({"a.mp4"}), frozenset())
        manual = ActiveFrame(1280, 720, 0, 180)

        controller.set_manual_active_frame([self.ev], manual)
        self.assertEqual(self.view.proxy_model.sticky, {"a.mp4": ACK_MANUAL})

        controller._result_state.flags.set(frozenset(), frozenset({"a.mp4"}))
        controller.set_manual_active_frame([self.ev], None)
        self.assertEqual(self.view.proxy_model.sticky["a.mp4"], ACK_RESET)

    def test_manual_frame_repins_an_already_sticky_row_with_the_new_kind(self) -> None:
        """이미 고정돼 표시 집합에서 빠진 행도 다시 조정하면 확인 방법이 갱신되는지 검증"""
        controller = self.make_controller()
        controller._result_state.flags.set(frozenset(), frozenset({"a.mp4"}))
        controller.set_manual_active_frame([self.ev], ActiveFrame(1280, 720, 0, 180))
        self.assertEqual(self.view.proxy_model.sticky, {"a.mp4": ACK_MANUAL})

        controller._result_state.flags.set(frozenset(), frozenset())
        controller.set_manual_active_frame([self.ev], None)
        self.assertEqual(self.view.proxy_model.sticky, {"a.mp4": ACK_RESET})

    def test_manual_frame_pins_before_the_re_evaluate_callback(self) -> None:
        """조정 뒤 표시 집합이 바뀌는 재평가 전에 고정이 이미 끝났는지 검증"""
        seen: list[dict[str, str]] = []

        def re_evaluate(_done: Callable[[], None]) -> None:
            seen.append(dict(self.view.proxy_model.sticky))
            controller._result_state.flags.set(frozenset(), frozenset())
            self.view.table_model.apply_frame_snapshot(vary_flagged=[])

        self._re_evaluate = re_evaluate
        controller = self.make_controller()
        controller._result_state.flags.set(frozenset(), frozenset({"a.mp4"}))
        controller.set_manual_active_frame([self.ev], ActiveFrame(1280, 720, 0, 180))
        self.assertEqual(seen, [{"a.mp4": ACK_MANUAL}])
        self.assertEqual(self.view.proxy_model.sticky, {"a.mp4": ACK_MANUAL})

    def test_toggle_crop_exclusion_pins_flagged_rows_on_enable(self) -> None:
        """잘라내기 제외를 켜면 표시 대상이던 영상을 전체 화면 유지로 고정하는지 검증"""
        controller = self.make_controller()
        controller._result_state.flags.set(frozenset({"a.mp4"}), frozenset({"a.mp4"}))

        controller.toggle_crop_exclusion([self.ev], True)
        self.assertEqual(self.view.proxy_model.sticky, {"a.mp4": ACK_FULL})

    def test_toggle_crop_exclusion_unpins_full_acknowledged_rows_on_disable(self) -> None:
        """제외를 끄면 전체 화면 유지로 고정한 행을 풀어 다시 표시 대상이 되게 하는지 검증"""
        controller = self.make_controller()
        controller._result_state.flags.set(frozenset({"a.mp4"}), frozenset({"a.mp4"}))
        controller.toggle_crop_exclusion([self.ev], True)
        self.assertEqual(self.view.proxy_model.sticky, {"a.mp4": ACK_FULL})

        controller.toggle_crop_exclusion([self.ev], False)
        self.assertEqual(self.view.proxy_model.sticky, {})

    def test_toggle_crop_exclusion_keeps_manual_acknowledgement_on_disable(self) -> None:
        """직접 지정으로 확인한 고정 행은 제외를 꺼도 그대로 남는지 검증"""
        controller = self.make_controller()
        self.view.proxy_model.add_sticky({"a.mp4": ACK_MANUAL})

        controller.toggle_crop_exclusion([self.ev], False)
        self.assertEqual(self.view.proxy_model.sticky, {"a.mp4": ACK_MANUAL})

    def test_ignore_untracked_rows_when_pinning(self) -> None:
        """표시 대상이 아니던 영상은 확인 처리해도 고정하지 않는지 검증"""
        controller = self.make_controller()
        controller.set_manual_active_frame([self.ev], ActiveFrame(1280, 720))
        self.assertEqual(self.view.proxy_model.sticky, {})

    def test_apply_candidates_delegates_to_host(self) -> None:
        controller = self.make_controller()
        controller.apply_candidates([self.ev])
        self.assertEqual(self.notifications, ["apply:1"])

    def test_start_early_returns_for_no_targets_or_error_capability(self) -> None:
        controller = self.make_controller()
        controller.analyze_selected()
        self.assertIsNone(controller._worker)
        self.view.selected = [self.ev]
        failed = FfmpegCapability(executable="ffmpeg", version_text="", version=None, usable=False, reason="없음")
        with mock.patch("src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=failed):
            controller.analyze_selected()
        self.assertIn("FFmpeg를 쓸 수 없어", self.notifications[-1])
        with mock.patch("src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=failed), mock.patch(
            "src.gui.controllers.frame_analysis_controller.build_requests", return_value=[]
        ):
            controller.analyze_all()
        self.assertIn("찾지 못했습니다", self.notifications[-1])

    def test_start_runs_worker_and_completion_clears_progress(self) -> None:
        controller = self.make_controller()
        self.view.selected = [self.ev]
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_selected()
        self.assertTrue(controller.is_running)
        self.assertEqual(self.footer.progress, (0, 1, "a.mp4"))
        self.assertIn("임시 작업 폴더", self.footer.tooltip)
        self.assertTrue(self.menu.calls[-1]["running"])
        controller._on_stage(0, 0, "", "scan", 1, 9)
        controller._stage_buffer.flush()
        self.assertEqual(self.footer.progress, (0, 1, "a.mp4"))
        self.assertEqual(self.footer.detail, "여백 확인")
        controller._on_stage(0, 1, "a.mp4", "vmaf", 3, 9)
        controller._stage_buffer.flush()
        self.assertEqual(self.footer.detail, "VMAF 정밀 확인 (3/9)")
        controller._on_progress(1, 1, "a.mp4")
        self.assertEqual(self.footer.progress, (1, 1, "a.mp4"))
        controller._on_completed(FrameAnalysisFinished({"a.mp4": _result()}))
        self.assertFalse(controller.is_running)
        self.assertEqual(self.footer.cleared, 1)
        self.assertEqual(self.reevaluated, 1)
        self.assertFalse(self.menu.calls[-1]["running"])

    def test_stage_progress_keeps_current_stage_filename(self) -> None:
        """완료 수 이벤트의 직전 영상 이름 대신 세부 단계가 알린 현재 영상 이름을 표시하는지 검증"""
        controller = self.make_controller()
        controller._on_progress(1, 3, "a.mp4")
        controller._on_stage(0, 0, "b.mp4", "ssim", 1, 9)
        controller._stage_buffer.flush()
        self.assertEqual(self.footer.progress, (1, 3, "b.mp4"))
        self.assertEqual(self.footer.detail, "축소 후보 선별 (1/9)")

    def test_detect_crop_selected_reports_crop_progress_and_completion(self) -> None:
        """여백 감지 단독 실행이 전용 진행 문구와 완료 문구, 활성 화면 열만 쓰는지 검증"""
        controller = self.make_controller()
        self.view.selected = [self.ev]
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.detect_crop_selected()
        self.assertTrue(controller.is_running)
        self.assertTrue(self.footer.crop_only)
        self.assertTrue(self.menu.calls[-1]["crop_running"])
        controller._on_stage(0, 0, "", "scan", 1, 9)
        controller._stage_buffer.flush()
        self.assertEqual(self.footer.detail, "")
        self.assertTrue(self.footer.crop_only)
        controller._on_completed(
            FrameAnalysisFinished({"a.mp4": _result()}, total=1, crop_only=True)
        )
        self.assertFalse(controller.is_running)
        self.assertEqual(self.notifications[-1], "여백 감지 완료: 1개")
        self.assertEqual(self.shown_modes, [True])
        self.assertFalse(self.menu.calls[-1]["crop_running"])
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.detect_crop_all()
        self.assertTrue(controller.is_running)
        self.assertTrue(controller._crop_scan)
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True, crop_only=True))

    def test_crop_completion_mentions_cache_reuse(self) -> None:
        controller = self.make_controller()
        controller._start_root = self.root
        controller._on_completed(
            FrameAnalysisFinished(
                {"a.mp4": _result()}, total=1, cached_count=1, crop_only=True
            )
        )
        self.assertEqual(
            self.notifications[-1], "여백 감지 완료: 1개 (캐시 재사용 1개)"
        )

    def test_crop_progress_hides_remaining_time_below_three_videos(self) -> None:
        """감지 전용 실행은 영상이 2개 이하일 때 남은 시간을 붙이지 않는지 검증"""
        controller = self.make_controller()
        controller._crop_scan = True
        controller._estimator = mock.Mock()
        controller._estimator.estimate.return_value = mock.Mock(remaining_sec=5.0)
        controller._on_progress(1, 2, "a.mp4")
        self.assertEqual(self.footer.remaining, "")
        controller._on_progress(1, 3, "a.mp4")
        self.assertTrue(self.footer.remaining)

    def test_crop_start_blocked_by_ffmpeg_uses_the_crop_reason(self) -> None:
        controller = self.make_controller()
        self.view.selected = [self.ev]
        failed = FfmpegCapability(executable="ffmpeg", version_text="", version=None, usable=False, reason="없음")
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=failed
        ):
            controller.detect_crop_selected()
        self.assertIn("여백 감지를 시작할 수 없습니다", self.notifications[-1])

    def test_cancel_keeps_previous_results_and_reevaluates_partial_results(self) -> None:
        """선택 영상 분석을 취소해도 기존 다른 영상 결과를 유지하고 완료분은 재평가하는지 검증"""
        other, report = self._two_eval_report()
        self.report = report
        controller = self.make_controller()
        controller._result_state.results = {"a.mp4": _result()}
        self.view.selected = [other]
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_selected()
        controller._on_completed(FrameAnalysisFinished({"b.mp4": _result()}, cancelled=True))
        self.assertEqual(set(controller._result_state.results), {"a.mp4", "b.mp4"})
        self.assertEqual(set(self.view.table_model.results), {"a.mp4", "b.mp4"})
        self.assertEqual(self.reevaluated, 1)
        self.assertEqual(self.notifications[-1], "작업이 중단되었습니다.")

    def test_manual_vr_after_stopped_selection_analysis_updates_other_rows(self) -> None:
        """선택 분석이 오류로 끝난 뒤 다른 행의 VR 보호를 켜도 표 체크 상태가 반영되는지 검증"""
        other, report = self._two_eval_report()
        self.report = report
        controller = self.make_controller()
        self.view.selected = [self.ev]
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_selected()
        controller._on_completed(FrameAnalysisFinished({}, error="boom"))
        controller.toggle_manual_vr([other], True)
        self.assertTrue(self.view.table_model.is_manual_vr("b.mp4"))
        self.assertFalse(self.view.table_model.is_manual_vr("a.mp4"))

    def test_folder_switch_cancels_running_analysis_and_ignores_stale_results(self) -> None:
        """작업 폴더가 바뀌면 실행 중인 화질 분석을 취소하고 이전 폴더의 지연 완료를 반영하지 않는지 검증"""
        _other, report = self._two_eval_report()
        self.report = report
        controller = self.make_controller()
        self.view.selected = [self.ev]
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_selected()
        worker = cast("_FakeWorker", controller._worker)
        other_root = os.path.join(self.root, "other")
        os.makedirs(other_root)
        self._write_video(other_root, "c.mp4")
        other = make_eval(video=make_video(filename="c.mp4"))
        self.report = make_report([other], root_dir=other_root)
        controller.reload_cached()
        self.assertEqual(worker.cancelled, 1)
        controller._on_completed(FrameAnalysisFinished({"a.mp4": _result()}))
        self.assertEqual(controller._result_state.results, {})
        self.assertEqual(self.view.table_model.results, {})
        self.assertEqual(self.reevaluated, 0)
        self.assertEqual(self.notifications, [])

    def test_error_without_a_message_still_shows_the_error_notice(self) -> None:
        """메시지 없는 예외로 끝난 분석도 성공으로 보지 않고 오류를 알리는지 검증"""
        controller = self.make_controller()
        controller._start_root = self.root
        controller._on_completed(FrameAnalysisFinished({}, error="RuntimeError"))
        self.assertIn("오류가 발생했습니다", self.notifications[-1])
        self.assertIn("RuntimeError", self.notifications[-1])
        self.assertEqual(self.reevaluated, 0)

    def test_completion_cancel_error_and_shutdown(self) -> None:
        controller = self.make_controller()
        controller._start_root = self.root
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True))
        self.assertEqual(self.notifications[-1], "작업이 중단되었습니다.")
        controller._on_completed(FrameAnalysisFinished({}, error="boom"))
        self.assertIn("오류가 발생했습니다", self.notifications[-1])
        controller._on_completed(object())
        self.assertEqual(self.footer.cleared, 3)
        worker = _FakeWorker()
        controller._worker = cast("FrameAnalysisWorker", worker)
        controller.cancel()
        controller._pending_results = {"a.mp4": _result()}
        controller._flush_timer.start()
        controller.shutdown()
        self.assertEqual((worker.cancelled, worker.waited), (2, 1))
        # - 닫힌 창의 표로 결과를 밀어 넣지 않도록 묶음 타이머와 대기 결과를 비움
        self.assertFalse(controller._flush_timer.isActive())
        self.assertEqual(controller._pending_results, {})
        self.assertEqual(self.view.table_model.partial_calls, [])

    def test_shutdown_without_worker_still_stops_the_flush_timer(self) -> None:
        """실행 중인 워커가 없어도 종료 시 묶음 타이머를 멈추는지 검증"""
        controller = self.make_controller()
        controller._pending_results = {"a.mp4": _result()}
        controller._flush_timer.start()
        controller.shutdown()
        self.assertFalse(controller._flush_timer.isActive())
        self.assertEqual(controller._pending_results, {})


class LiveRefreshTests(_ControllerCase):
    """화질 분석 결과가 도착하는 대로 짧은 묶음으로 표에 반영되는지 검증"""

    def _start_with_fake_worker(self, *, crop_only: bool = False) -> tuple[FrameAnalysisController, _FakeWorker]:
        controller = self.make_controller()
        self.view.selected = [self.ev]
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=capability,
        ), mock.patch(
            "src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker
        ):
            if crop_only:
                controller.detect_crop_selected()
            else:
                controller.analyze_selected()
        return controller, cast("_FakeWorker", controller._worker)

    def test_progress_events_are_flushed_once_per_debounce_window(self) -> None:
        """묶음 구간 안에 도착한 5건이 한 번의 부분 갱신으로 표에 반영되고, 완료에서 전체가 적용되는지 검증"""
        controller, worker = self._start_with_fake_worker()
        for index in range(5):
            worker.progress.emit(index + 1, 5, f"v{index}.mp4", _result())
        self.assertEqual(self.view.table_model.partial_calls, [])
        self.assertTrue(controller._flush_timer.isActive())
        self.assertEqual(controller._flush_timer.interval(), FRAME_ANALYSIS_FLUSH_MS)
        controller._flush_timer.timeout.emit()
        self.assertEqual(len(self.view.table_model.partial_calls), 1)
        self.assertEqual(len(self.view.table_model.partial_calls[0]), 5)
        self.assertFalse(controller._flush_timer.isActive())
        controller._on_completed(FrameAnalysisFinished({"a.mp4": _result()}, total=1))
        self.assertEqual(set(self.view.table_model.results), {"a.mp4"})

    def test_cancel_flushes_arrived_rows_and_stops_the_timer(self) -> None:
        """취소로 끝나도 도착한 결과를 남기고 묶음 타이머를 멈추는지 검증"""
        controller, worker = self._start_with_fake_worker()
        worker.progress.emit(1, 3, "a.mp4", _result())
        self.assertTrue(controller._flush_timer.isActive())
        controller._on_completed(FrameAnalysisFinished({"a.mp4": _result()}, cancelled=True))
        self.assertFalse(controller._flush_timer.isActive())
        self.assertEqual(set(self.view.table_model.results), {"a.mp4"})
        self.assertEqual(self.notifications[-1], "작업이 중단되었습니다.")

    def test_flushed_results_are_logged_per_video(self) -> None:
        """플러시된 영상마다 화질 분석 결과 줄을 남기고 표 문구를 그대로 쓰는지 검증"""
        controller, worker = self._start_with_fake_worker()
        with self.assertLogs("src.gui.controllers.frame_analysis_controller", level="INFO") as logs:
            worker.progress.emit(1, 1, "a.mp4", _result())
            controller._flush_timer.timeout.emit()
        self.assertEqual(logs.output, ["INFO:src.gui.controllers.frame_analysis_controller:화질 분석 결과: a.mp4, 전체, 720p, VMAF"])

    def test_crop_scan_results_are_logged_as_crop_scan_including_the_final_flush(self) -> None:
        """여백 감지의 결과 줄이 타이머 플러시와 완료 시 마지막 플러시 모두 여백 감지 이름으로 남는지 검증"""
        controller, worker = self._start_with_fake_worker(crop_only=True)
        with self.assertLogs("src.gui.controllers.frame_analysis_controller", level="INFO") as logs:
            worker.progress.emit(1, 2, "a.mp4", _result())
            controller._flush_timer.timeout.emit()
            worker.progress.emit(2, 2, "b.mp4", _result())
            controller._on_completed(FrameAnalysisFinished({"b.mp4": _result()}, crop_only=True, total=2))
        prefix = "INFO:src.gui.controllers.frame_analysis_controller:여백 감지 결과: "
        self.assertEqual(len(logs.output), 2)
        self.assertTrue(all(line.startswith(prefix) for line in logs.output))

    def test_error_completion_keeps_rows_but_logs_no_result_lines(self) -> None:
        """오류로 끝난 실행은 도착분을 표에만 남기고 영상별 결과 줄은 기록하지 않는지 검증"""
        controller, worker = self._start_with_fake_worker()
        worker.progress.emit(1, 2, "a.mp4", _result())
        with self.assertNoLogs(
            "src.gui.controllers.frame_analysis_controller", level="INFO"
        ):
            controller._on_completed(FrameAnalysisFinished({}, error="boom"))
        self.assertEqual(set(self.view.table_model.results), {"a.mp4"})
        self.assertFalse(controller._flush_timer.isActive())

    def test_stage_events_are_flushed_once_per_window(self) -> None:
        """영상 하나의 단계 이벤트 여러 건이 한 번의 하단 표시 갱신으로 묶이고 마지막 단계가 남는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        calls: list[str] = []
        original = self.footer.set_frame_analysis_progress

        def _record(*args: object, **kwargs: object) -> None:
            calls.append(str(kwargs.get("detail", "")))
            original(*args, **kwargs)  # type: ignore[arg-type]

        with mock.patch.object(self.footer, "set_frame_analysis_progress", side_effect=_record):
            for done in range(1, 10):
                controller._on_stage(0, 0, "a.mp4", "vmaf", done, 9)
            self.assertEqual(calls, [])
            self.assertTrue(controller._stage_buffer.is_bundling())
            self.assertEqual(controller._stage_buffer.interval_ms, FRAME_ANALYSIS_FLUSH_MS)
            controller._stage_buffer.flush()
        self.assertEqual(calls, ["VMAF 정밀 확인 (9/9)"])
        self.assertFalse(controller._stage_buffer.is_bundling())

    def test_substage_events_advance_fraction_and_remaining_before_completion(self) -> None:
        """영상이 끝나기 전 세부 단계 이벤트가 소수 진행과 남은 시간을 갱신하고 줄지 않는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        calls: list[float] = []

        def _estimate(done: float, total: int) -> mock.Mock:
            calls.append(done)
            return mock.Mock(remaining_sec=100.0 if done > 0 else None)

        controller._estimator = mock.Mock(estimate=mock.Mock(side_effect=_estimate))
        options = [("scan", 1), ("scan", 2), ("ssim", 1), ("ssim", 2), ("vmaf", 1), ("vmaf", 2)]
        fractions: list[float] = []
        for stage, done in options:
            controller._on_stage(0, 0, "a.mp4", stage, done, 2)
            controller._stage_buffer.flush()
            assert self.footer.effective is not None
            fractions.append(self.footer.effective)
        self.assertEqual(fractions, sorted(fractions))
        self.assertLess(fractions[0], fractions[-1])
        self.assertEqual(self.footer.progress, (0, 1, "a.mp4"))
        self.assertAlmostEqual(fractions[-1], 0.98)
        self.assertTrue(any(not float(value).is_integer() for value in calls))
        self.assertTrue(any(value > 0 for value in calls))
        self.assertTrue(self.footer.remaining)

    def test_substage_fraction_does_not_move_backward_across_late_events(self) -> None:
        """같은 영상에서 늦게 도착한 이전 단계 이벤트가 진행을 되돌리지 않는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        controller._on_stage(0, 0, "a.mp4", "vmaf", 2, 2)
        controller._stage_buffer.flush()
        high = self.footer.effective
        controller._on_stage(0, 0, "a.mp4", "scan", 0, 2)
        controller._stage_buffer.flush()
        self.assertEqual(self.footer.effective, high)

    def test_progress_event_moves_fraction_to_next_video(self) -> None:
        """영상 완료 이벤트가 소수 진행을 다음 영상의 정수 기준으로 올리는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        controller._on_stage(0, 0, "a.mp4", "vmaf", 2, 2)
        controller._stage_buffer.flush()
        controller._on_progress(1, 2, "b.mp4")
        self.assertEqual(self.footer.effective, 1.0)
        self.assertEqual(self.footer.progress, (1, 2, "b.mp4"))

    def test_new_progress_drops_the_bundled_stage_update(self) -> None:
        """묶여 있던 단계 표시보다 새 진행 값이 먼저 오면 오래된 단계 표시를 버리는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        controller._on_stage(0, 0, "a.mp4", "vmaf", 1, 9)
        self.assertTrue(controller._stage_buffer.is_bundling())
        controller._on_progress(1, 1, "a.mp4")
        self.assertFalse(controller._stage_buffer.is_bundling())
        controller._stage_buffer.flush()
        self.assertEqual(self.footer.progress, (1, 1, "a.mp4"))
        self.assertEqual(self.footer.detail, "")

    def test_completion_drops_the_bundled_stage_update(self) -> None:
        """완료로 끝나면 묶여 있던 단계 표시를 버리고 지운 진행 문구를 되살리지 않는지 검증"""
        controller, _worker = self._start_with_fake_worker()
        controller._on_stage(0, 0, "a.mp4", "scan", 1, 9)
        self.assertTrue(controller._stage_buffer.is_bundling())
        controller._on_completed(FrameAnalysisFinished({"a.mp4": _result()}, total=1, crop_only=True))
        self.assertFalse(controller._stage_buffer.is_bundling())
        self.assertEqual(self.footer.cleared, 1)
        self.assertEqual(self.footer.progress, (0, 1, "a.mp4"))
        self.assertEqual(self.footer.detail, "")

    def _switch_to_other_root(self) -> str:
        """같은 파일명이 있는 다른 작업 폴더로 바꾸고 표 재적재까지 마침"""
        other_root = os.path.join(self.root, "other")
        os.makedirs(other_root, exist_ok=True)
        self._write_video(other_root, "a.mp4")
        self.report = make_report([self.ev], root_dir=other_root)
        return other_root

    def _capability(self) -> FfmpegCapability:
        return FfmpegCapability(
            executable="ffmpeg",
            version_text="",
            version=None,
            filters=frozenset({"libvmaf"}),
            usable=True,
        )

    def test_folder_switch_ignores_stale_progress_results_and_stage_updates(self) -> None:
        """폴더 전환 뒤 이전 실행의 진행, 결과, 단계 이벤트는 새 화면과 대기 버퍼에 반영되지 않음"""
        controller, worker = self._start_with_fake_worker()
        self._switch_to_other_root()
        self.view.table_model.modelReset.emit()
        self.assertEqual(worker.cancelled, 1)
        progress = self.footer.progress
        cleared = self.footer.cleared
        self.assertEqual(controller._current_completed, 0)
        worker.progress.emit(1, 1, "a.mp4", _result())
        worker.stage_progress.emit(0, 1, "a.mp4", "scan", 1, 9)
        self.assertEqual(self.footer.progress, progress)
        self.assertEqual(self.footer.cleared, cleared)
        self.assertEqual(controller._current_completed, 0)
        self.assertEqual(controller._pending_results, {})
        self.assertFalse(controller._flush_timer.isActive())
        self.assertFalse(controller._stage_buffer.is_bundling())
        controller._flush_timer.timeout.emit()
        self.assertEqual(self.view.table_model.partial_calls, [])
        self.assertEqual(self.view.table_model.results, {})

    def test_folder_switch_discards_a_scheduled_flush_and_stale_completion(self) -> None:
        """폴더 전환 전에 예약된 묶음 플러시가 전환 뒤 실행돼도 옛 결과와 안내가 새 폴더에 남지 않음"""
        controller, worker = self._start_with_fake_worker()
        worker.progress.emit(1, 1, "a.mp4", _result())
        self.assertTrue(controller._flush_timer.isActive())
        self.assertIn("a.mp4", controller._pending_results)
        self._switch_to_other_root()
        self.view.table_model.modelReset.emit()
        self.assertFalse(controller._flush_timer.isActive())
        self.assertEqual(controller._pending_results, {})
        controller._flush_timer.timeout.emit()
        self.assertEqual(self.view.table_model.partial_calls, [])
        self.assertEqual(self.view.table_model.results, {})
        worker.completed.emit(
            FrameAnalysisFinished({"a.mp4": _result()}, total=1, cached_count=1)
        )
        self.assertFalse(controller.is_running)
        self.assertIsNone(controller._worker)
        self.assertEqual(self.view.table_model.results, {})
        self.assertEqual(self.notifications, [])
        self.assertEqual(self.reevaluated, 0)

    def test_stale_completion_after_folder_switch_allows_a_new_run_on_the_new_root(self) -> None:
        """폴더 전환 뒤 이전 완료가 상태를 비우고 안내를 내지 않으며 새 폴더 분석이 정상 동작함"""
        controller, old_worker = self._start_with_fake_worker()
        self._switch_to_other_root()
        controller.reload_cached()
        self.assertEqual(old_worker.cancelled, 1)
        old_worker.completed.emit(
            FrameAnalysisFinished({"a.mp4": _result()}, total=1, cached_count=1)
        )
        self.assertFalse(controller.is_running)
        self.assertIsNone(controller._worker)
        self.assertFalse(controller._crop_scan)
        self.assertEqual(self.view.table_model.results, {})
        self.assertEqual(self.notifications, [])
        self.assertEqual(self.reevaluated, 0)
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch(
            "src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker
        ):
            controller.analyze_selected()
        self.assertTrue(controller.is_running)
        new_worker = cast("_FakeWorker", controller._worker)
        self.assertIsNot(new_worker, old_worker)
        self.assertEqual(self.footer.progress, (0, 1, "a.mp4"))
        new_worker.progress.emit(1, 1, "a.mp4", _result())
        controller._flush_timer.timeout.emit()
        self.assertEqual(len(self.view.table_model.partial_calls), 1)
        new_worker.completed.emit(FrameAnalysisFinished({"a.mp4": _result()}, total=1))
        self.assertEqual(set(self.view.table_model.results), {"a.mp4"})
        self.assertEqual(self.notifications[-1], "화질 분석 완료: 1개")

    def test_late_completion_after_returning_to_run_folder_reloads_results_once(self) -> None:
        """A -> B -> A로 돌아온 뒤 이전 A 실행이 결과와 함께 늦게 끝나면 한 번 다시 적재해 표시"""
        controller, old_worker = self._start_with_fake_worker()
        self._switch_to_other_root()
        controller.reload_cached()
        self.assertEqual(old_worker.cancelled, 1)
        self.report = make_report([self.ev], root_dir=self.root)
        controller.reload_cached()
        self.assertEqual(self.view.table_model.results, {})
        self.store.save(self._record_for("a.mp4", dark_outliers_ignored=True))

        with mock.patch.object(controller, "reload_cached", wraps=controller.reload_cached) as reload:
            old_worker.completed.emit(
                FrameAnalysisFinished({"a.mp4": _result()}, total=1, cancelled=True)
            )

        self.assertEqual(reload.call_count, 1)
        self.assertIn("a.mp4", self.view.table_model.results)
        self.assertEqual(self.view.table_model.review_flagged, frozenset({"a.mp4"}))
        self.assertEqual(self.filter_bar.review_count, 1)
        self.assertEqual(self.notifications, [])

    def test_stale_error_and_cancel_after_folder_switch_are_ignored(self) -> None:
        """폴더 전환 뒤 이전 실행의 오류와 취소 완료도 안내 없이 상태만 정리함"""
        for finished in (
            FrameAnalysisFinished({}, error="boom"),
            FrameAnalysisFinished({"a.mp4": _result()}, cancelled=True),
        ):
            with self.subTest(error=finished.error, cancelled=finished.cancelled):
                self.notifications.clear()
                self.reevaluated = 0
                self.view.table_model.results = {}
                self.view.table_model.partial_calls = []
                self.report = make_report([self.ev], root_dir=self.root)
                controller, worker = self._start_with_fake_worker()
                self._switch_to_other_root()
                controller.reload_cached()
                self.assertEqual(worker.cancelled, 1)
                worker.completed.emit(finished)
                self.assertFalse(controller.is_running)
                self.assertIsNone(controller._worker)
                self.assertEqual(self.notifications, [])
                self.assertEqual(self.reevaluated, 0)
                self.assertEqual(self.view.table_model.results, {})
                self.assertEqual(controller._pending_results, {})
                self.assertFalse(controller._flush_timer.isActive())

    def test_volume_guard_keeps_a_large_flush_cheap(self) -> None:
        """영상 결과 3000건을 한 번에 반영해도 기록과 표 갱신이 1초 미만인지 검증"""
        controller = self.make_controller()
        self._start_with_fake_worker()
        results = {f"v{index}.mp4": _result() for index in range(3000)}
        with self.assertLogs(
            "src.gui.controllers.frame_analysis_controller", level="INFO"
        ) as logs:
            started = time.perf_counter()
            controller._pending_results = dict(results)
            controller._flush_on_stop()
            self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual(len(logs.output), 3000)
        self.assertEqual(set(self.view.table_model.results), set(results))


class _FakeSplitAnalyze:
    def __init__(self) -> None:
        self.estimate_provider: Callable[[str], str] | None = None

    def set_estimate_provider(self, provider: Callable[[str], str]) -> None:
        self.estimate_provider = provider


class _FakeHeader:
    def __init__(self) -> None:
        self.analyze_frame_clicked = _Signal()
        self.frame_min_tier_changed = _Signal()
        self.split_analyze = _FakeSplitAnalyze()
        self.min_tier: str = ""
        self.saved_tier: str = ""

    def set_min_tier_provider(self, provider: Callable[[], str]) -> None:
        self.min_tier = provider()

    def set_frame_min_tier(self, tier_key: str) -> None:
        self.saved_tier = tier_key


class _FakeFilterBar:
    """필터 바 대역: 두 칩 개수 반영과 복원 확정 호출만 기록"""

    def __init__(self) -> None:
        self.review_count: int = 0
        self.vary_count: int = 0
        self.commits: int = 0

    def set_flagged_counts(
        self,
        *,
        review: int,
        vary: int,
        review_pinned: bool = False,
        vary_pinned: bool = False,
    ) -> None:
        self.review_count = review
        self.vary_count = vary

    def commit_restored_chip_filters(self) -> None:
        self.commits += 1


class _FakeWindow:
    def __init__(self, case: _ControllerCase) -> None:
        self.table_view = case.view
        self.footer_bar = case.footer
        self.menu = case.menu
        self.filter_bar = _FakeFilterBar()
        self.manual_targets = mock.Mock()
        self.column_history = _FakeHistory()
        self.header_bar = _FakeHeader()
        self.current_report: SummaryReport | None = case.report
        self.classifier: object | None = mock.Mock(config=ClassifierConfig())
        self.statuses: list[str] = []
        self.started: list[bool] = []
        self.preset_syncs: int = 0

    def sync_preset(self) -> None:
        self.preset_syncs += 1

    def set_status_text(self, text: str, tooltip: str = "") -> None:
        self.statuses.append(text)

    def start_analyze(self, include_keyframe: bool = True) -> None:
        self.started.append(include_keyframe)


class AttachTests(_ControllerCase):
    """메인 창에 붙일 때 메뉴, 하단 취소, 우클릭 요청을 연결하고 열 표시를 실행하는지 검증"""

    def test_attach_wires_actions_and_shows_columns(self) -> None:
        window = _FakeWindow(self)
        with mock.patch(
            "src.gui.controllers.frame_analysis_wiring.open_default_store",
            return_value=mock.Mock(db_path=os.path.join(self.root, "video_cache.sqlite3")),
        ):
            controller = attach_frame_analysis(cast("FrameAnalysisWindow", window), self._re_evaluate, lambda: False)
        self.assertEqual(
            set(self.view.table_model.handlers),
            {"apply_candidates", "toggle_vr", "toggle_crop_exclusion", "set_manual_active_frame"},
        )
        self.view.hidden = {19, 20}
        controller._result_state.results = {"a.mp4": _result()}
        controller._apply_results()
        self.assertFalse(self.view.hidden)
        self.assertEqual(window.preset_syncs, 1)
        self.view.hidden = {19, 20}
        controller._apply_results(crop_only=True)
        self.assertEqual(self.view.hidden, {20})
        self.assertEqual(window.preset_syncs, 2)
        self.assertEqual(window.column_history.commands, [])
        capability = FfmpegCapability(
            executable="ffmpeg", version_text="", version=None, filters=frozenset({"libvmaf"}), usable=True
        )
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            window.menu.act_frame_all.triggered.emit()
        self.assertTrue(controller.is_running)
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True))
        self.assertEqual(window.statuses[-1], "작업이 중단되었습니다.")
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability", return_value=capability
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            window.menu.act_crop_all.triggered.emit()
        self.assertTrue(controller.is_running)
        self.assertTrue(controller._crop_scan)
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True, crop_only=True))
        controller.shutdown()


class FrameAnalysisStartRulesTests(_ControllerCase):
    """전체 화질 분석의 자동 건너뛰기와 대상 해상도 필터 검증"""

    def _capability(self) -> FfmpegCapability:
        return FfmpegCapability(
            executable="ffmpeg", version_text="", version=None,
            filters=frozenset({"libvmaf"}), usable=True,
        )

    def test_analyze_all_skips_excluded_and_marks_low_resolution_crop_only(self) -> None:
        """전체 분석은 건너뛸 영상을 빼고, 대상 해상도 미만 영상은 화면 여백만 감지로 넘김"""
        low = make_eval(video=make_video(filename="b.mp4", width=1280, height=720))
        self._write_video(self.root, "b.mp4")
        excluded = make_eval(
            video=make_video(filename="c.mp4"), smart_action=SmartAction.PASS_EXCEPTION
        )
        self._write_video(self.root, "c.mp4")
        report = make_report([self.ev, low, excluded], root_dir=self.root)
        controller = self.make_controller(report=report)
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_all()
        self.assertEqual([request.filename for request in controller._requests], ["a.mp4", "b.mp4"])
        worker = cast("_FakeWorker", controller._worker)
        self.assertEqual(worker.kwargs["crop_only_names"], frozenset({"b.mp4"}))
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True))

    def test_manual_analysis_ignores_skip_rules(self) -> None:
        """수동 지정 분석은 건너뛰기 규칙과 대상 해상도 필터를 적용하지 않음"""
        excluded = make_eval(
            video=make_video(filename="c.mp4"), smart_action=SmartAction.PASS_ALREADY_ENCODED
        )
        self._write_video(self.root, "c.mp4")
        controller = self.make_controller()
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_evaluations([excluded], crop_only=False)
        self.assertEqual([request.filename for request in controller._requests], ["c.mp4"])
        worker = cast("_FakeWorker", controller._worker)
        self.assertEqual(worker.kwargs["crop_only_names"], frozenset())
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True))

    def test_manual_analysis_measures_hdr_without_a_skip_notice(self) -> None:
        """수동 분석은 HDR도 톤 매핑으로 측정하고 건너뜀 안내를 내지 않음"""
        hdr = make_eval(video=make_video(filename="h.mp4"), smart_action=SmartAction.PASS_HDR)
        encoded = make_eval(
            video=make_video(filename="e.mp4"), smart_action=SmartAction.PASS_ALREADY_ENCODED
        )
        self._write_video(self.root, "h.mp4")
        self._write_video(self.root, "e.mp4")
        controller = self.make_controller()
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_evaluations([hdr, encoded], crop_only=False)
        self.assertEqual(
            [request.filename for request in controller._requests], ["h.mp4", "e.mp4"]
        )
        self.assertEqual(self.notifications, [])
        controller._on_completed(FrameAnalysisFinished({}, total=2))
        self.assertEqual(self.notifications[-1], "화질 분석 완료: 2개")

    def test_forced_crop_detection_measures_hdr_rows(self) -> None:
        """수동 여백 감지는 HDR 영상도 측정하고 HDR 건너뜀을 안내하지 않음"""
        hdr = make_eval(video=make_video(filename="h.mp4"), smart_action=SmartAction.PASS_HDR)
        encoded = make_eval(
            video=make_video(filename="e.mp4"), smart_action=SmartAction.PASS_ALREADY_ENCODED
        )
        self._write_video(self.root, "h.mp4")
        self._write_video(self.root, "e.mp4")
        controller = self.make_controller()
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_evaluations([hdr, encoded], crop_only=True)
        self.assertEqual(
            [request.filename for request in controller._requests], ["h.mp4", "e.mp4"]
        )
        self.assertEqual(self.notifications, [])
        controller._on_completed(FrameAnalysisFinished({}, total=2, crop_only=True))

    def test_start_evaluates_skip_reason_once_per_video(self) -> None:
        """실행 시작은 영상마다 건너뜀 사유를 한 번만 계산해 스트림 요약 해석을 되풀이하지 않음"""
        excluded = make_eval(
            video=make_video(filename="c.mp4"), smart_action=SmartAction.PASS_EXCEPTION
        )
        self._write_video(self.root, "c.mp4")
        report = make_report([self.ev, excluded], root_dir=self.root)
        controller = self.make_controller(report=report)
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch(
            "src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker
        ), mock.patch(
            "src.gui.controllers.frame_analysis_controller.skip_reason_for_batch_analysis",
            wraps=skip_reason_for_batch_analysis,
        ) as reason_of:
            controller.analyze_all()
        self.assertEqual(reason_of.call_count, 2)
        self.assertEqual(controller._skipped_counts, {SkipKind.EXCEPTION: 1})
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True))

    def test_manual_analysis_measures_hdr_rows(self) -> None:
        """우클릭 수동 화질 분석은 HDR도 톤 매핑 측정 대상에 넣음"""
        hdr = make_eval(video=make_video(filename="h.mp4"), smart_action=SmartAction.PASS_HDR)
        self._write_video(self.root, "h.mp4")
        report = make_report([hdr], root_dir=self.root)
        controller = self.make_controller(report=report)
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_evaluations([hdr], crop_only=False)
        self.assertEqual([request.filename for request in controller._requests], ["h.mp4"])
        controller._on_completed(FrameAnalysisFinished({}, total=1))

    def test_batch_analysis_still_skips_hdr_rows(self) -> None:
        """자동 전체 화질 분석은 HDR을 건너뛰고 그 사유를 완료 줄에 남김"""
        hdr = make_eval(video=make_video(filename="h.mp4"), smart_action=SmartAction.PASS_HDR)
        self._write_video(self.root, "h.mp4")
        report = make_report([self.ev, hdr], root_dir=self.root)
        controller = self.make_controller(report=report)
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_all()
        self.assertEqual([request.filename for request in controller._requests], ["a.mp4"])
        self.assertEqual(controller._skipped_counts, {SkipKind.HDR: 1})
        controller._on_completed(FrameAnalysisFinished({}, total=2))
        self.assertEqual(self.notifications[-1], "화질 분석 완료: 2개 (건너뜀 1개(HDR 1))")

    def test_skip_counts_do_not_leak_into_the_next_batch(self) -> None:
        """취소, 오류, 폴더 전환으로 끝난 실행의 건너뜀 수가 다음 배치 완료 줄로 새지 않음"""
        excluded = make_eval(
            video=make_video(filename="c.mp4"), smart_action=SmartAction.PASS_EXCEPTION
        )
        self._write_video(self.root, "c.mp4")
        report = make_report([self.ev, excluded], root_dir=self.root)
        controller = self.make_controller(report=report)
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.analyze_all()
            self.assertEqual(controller._skipped_counts, {SkipKind.EXCEPTION: 1})
            controller._on_completed(FrameAnalysisFinished({}, cancelled=True))
            self.assertEqual(controller._skipped_counts, {})
            # - 건너뛴 영상이 없는 다음 실행은 앞 배치의 건너뜀 수를 완료 줄에 쓰지 않음
            controller.analyze_evaluations([self.ev], crop_only=False)
            self.assertEqual(controller._skipped_counts, {})
        controller._on_completed(FrameAnalysisFinished({}, total=1))
        self.assertEqual(self.notifications[-1], "화질 분석 완료: 1개")
        self.assertEqual(controller._skipped_counts, {})

    def test_all_targets_skipped_announces_nothing_to_measure(self) -> None:
        """대상이 모두 빠지면 측정할 영상이 없다는 안내를 남김"""
        excluded = make_eval(
            video=make_video(filename="c.mp4"), smart_action=SmartAction.PASS_HDR
        )
        self._write_video(self.root, "c.mp4")
        report = make_report([excluded], root_dir=self.root)
        controller = self.make_controller(report=report)
        controller.analyze_all()
        self.assertEqual(
            self.notifications[-1],
            "화질 분석 대상이 없습니다. "
            "예외 규칙, 이미 인코딩, HDR, 인터레이스, 직접 지정 영상은 건너뜁니다.",
        )

    def test_detect_crop_all_keeps_manual_target_videos(self) -> None:
        """전체 여백 감지는 직접 지정 영상도 대상에 넣는지 검증"""
        manual = make_eval(video=make_video(filename="b.mp4"), manual_target="720p")
        self._write_video(self.root, "b.mp4")
        report = make_report([self.ev, manual], root_dir=self.root)
        controller = self.make_controller(report=report)
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.detect_crop_all()
        self.assertEqual(
            [request.filename for request in controller._requests], ["a.mp4", "b.mp4"]
        )
        self.assertTrue(controller._crop_scan)
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True, crop_only=True))

    def test_run_frame_mode_chains_precise_analysis_when_keyframes_are_missing(self) -> None:
        """키프레임이 없으면 정밀 분석을 먼저 시작하고, 완료 뒤 전체 화질 분석을 잇는지 검증"""
        ev = make_eval(video=make_video(filename="a.mp4", keyframe_interval=None))
        controller = self.make_controller(report=make_report([ev], root_dir=self.root))
        controller.run_frame_mode()
        self.assertEqual(self.started, [True])
        self.assertFalse(controller.is_running)
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.on_analysis_finished()
        self.assertTrue(controller.is_running)
        self.assertEqual([request.filename for request in controller._requests], ["a.mp4"])
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True))

    def test_run_frame_mode_analyzes_immediately_when_keyframes_exist(self) -> None:
        controller = self.make_controller()
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.run_frame_mode()
        self.assertEqual(self.started, [])
        self.assertTrue(controller.is_running)
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True))

    def test_run_full_analysis_chains_crop_detection_only_when_enabled(self) -> None:
        """정밀 분석 뒤 여백 감지 연속 실행이 설정을 따르는지 검증"""
        enabled = ClassifierConfig()
        enabled.encode.crop_black_bars = True
        controller = self.make_controller(config=enabled)
        controller.run_full_analysis()
        self.assertEqual(self.started, [True])
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.probe_ffmpeg_capability",
            return_value=self._capability(),
        ), mock.patch("src.gui.controllers.frame_analysis_controller.FrameAnalysisWorker", _FakeWorker):
            controller.on_analysis_finished()
        self.assertTrue(controller.is_running)
        self.assertTrue(controller._crop_scan)
        controller._on_completed(FrameAnalysisFinished({}, cancelled=True, crop_only=True))

        disabled = ClassifierConfig()
        disabled.encode.crop_black_bars = False
        controller = self.make_controller(config=disabled)
        controller.run_full_analysis()
        controller.on_analysis_finished()
        self.assertFalse(controller.is_running)

    def test_run_mode_dispatches_by_header_mode(self) -> None:
        """상단 분할 버튼 모드별로 화질 분석, 정밀 분석, 빠른 분석을 고르는지 검증"""
        controller = self.make_controller()
        controller.run_mode("fast")
        self.assertEqual(self.started, [False])
        controller = self.make_controller()
        controller.run_full_analysis = mock.Mock()
        controller.run_mode("full")
        controller.run_full_analysis.assert_called_once_with()
        controller = self.make_controller()
        controller.run_frame_mode = mock.Mock()
        controller.run_mode("frame")
        controller.run_frame_mode.assert_called_once_with()

    def test_cancel_clears_the_pending_follow_up_stage(self) -> None:
        """정밀 분석이 중단되면 예약된 후속 단계가 실행되지 않는지 검증"""
        ev = make_eval(video=make_video(filename="a.mp4", keyframe_interval=None))
        controller = self.make_controller(report=make_report([ev], root_dir=self.root))
        controller.run_frame_mode()
        self.assertEqual(self.started, [True])
        controller.clear_pending_followup()
        controller.on_analysis_finished()
        self.assertFalse(controller.is_running)
        self.assertEqual(self.notifications, [])

    def test_estimates_count_frame_targets_and_delegate_other_modes(self) -> None:
        """화질 분석 예상은 대상 수를, 나머지 모드는 분류 세션 예상값을 쓰는지 검증"""
        low = make_eval(video=make_video(filename="b.mp4", width=1280, height=720))
        self._write_video(self.root, "b.mp4")
        controller = self.make_controller(
            report=make_report([self.ev, low], root_dir=self.root)
        )
        self.assertEqual(controller.frame_estimate_text(), "대상 1개")
        self.assertEqual(controller.analysis_estimate_text("frame"), "대상 1개")
        self.assertEqual(controller.analysis_estimate_text("fast"), "")

    def test_estimate_text_uses_the_shared_target_rule(self) -> None:
        """컨트롤러가 대상 수 규칙을 다시 구현하지 않고 공용 함수에 맡기는지 검증"""
        controller = self.make_controller(report=make_report([self.ev], root_dir=self.root))
        with mock.patch(
            "src.gui.controllers.frame_analysis_controller.targets_frame_estimate_text",
            return_value="대상 9개",
        ) as shared:
            self.assertEqual(controller.frame_estimate_text(), "대상 9개")
        shared.assert_called_once()
        evaluations, min_tier = shared.call_args.args
        self.assertEqual(list(evaluations), [self.ev])
        self.assertEqual(min_tier, ClassifierConfig().encode.frame_analysis_min_tier)

    def test_shutdown_is_idempotent_and_tolerates_deleted_qtimer(self) -> None:
        """closeEvent 뒤 destroyed 재호출이나 QTimer 삭제 뒤에도 shutdown이 RuntimeError를 내지 않는지 검증"""
        controller = self.make_controller()
        sip.delete(controller._flush_timer)
        sip.delete(controller._stage_buffer._timer)
        controller.shutdown()
        controller.shutdown()


if __name__ == "__main__":
    unittest.main()


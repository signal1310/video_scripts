"""인코딩 진행 창이 작업 카드, 조작 신호, 중지 확인, 결과 목록, 닫기 숨김을 올바르게 다루는지 검증"""

import dataclasses
import logging
import os
import tempfile
import unittest
from typing import cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QObject, QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QFrame, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QWidget

from src.core.config import CONTAINER_POLICY_KEEP, RESULT_POLICY_REPLACE, ClassifierConfig
from src.core.encode.encode_batch_book import EncodeBatchBook
from src.core.encode.encode_discard_detail import STAGE_EARLY_STOP
from src.core.encode.encode_impact import summarize_encode_impact
from src.core.encode.encode_progress import ProgressSample
from src.core.encode.encode_progress_estimate import VideoWork, work_plan_by_path
from src.core.encode.encode_progress_values import DiscardRow, ResultRow
from src.core.encode.encode_state import EncodeState
from src.core.encode.encode_summary import brief_values, target_line
from src.core.workspace_paths import resolve_source_filepath
from src.gui.controllers.encode_controller import EncodeController
from src.gui.encode import encode_progress_window as window_module
from src.gui.encode.encode_confirm_dialogs import ask_stop
from src.gui.encode.encode_progress_card import NO_POSITION_TIP, PROGRESS_STEPS
from src.gui.encode.encode_progress_layout import (
    COLLAPSE_ICON_EXPANDED,
    COLLAPSE_NAME,
    EXPAND_NAME,
    HEADER_FINISHED_TIP,
    HEADER_RUNNING_TIP,
    HEADER_WAITING_TIP,
    PAUSE_ALL_TIP,
    RESUME_ALL_TIP,
    SHOW_IN_TABLE_NAME,
    SHOW_IN_TABLE_TIP,
)
from src.gui.encode.encode_progress_panels import EXPAND_ACCESSIBLE_NAME
from src.gui.encode.encode_progress_window import (
    ALL_STOP_CONFIRM_TEXT,
    ITEM_STOP_CONFIRM_TEXT,
    OVERWRITE_CONFIRM_TEMPLATE,
    START_NAME,
    START_TIP,
    WINDOW_INITIAL_HEIGHT_PX,
    WINDOW_MIN_WIDTH_PX,
    BatchInfo,
    EncodeProgressWindow,
    ask_replace,
)
from src.gui.encode.encode_summary_view import EncodeStartPlan
from src.gui.styles.icons import get_icon
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.service.encode.encode_events import (
    EVENT_LONG_PAUSE,
    EVENT_PHASE,
    EVENT_PROGRESS,
    EVENT_STATE,
    PHASE_MAIN,
    PHASE_RETRY,
    PHASE_SAMPLE_PREDICT,
    PHASE_SAMPLING,
    EncodeEvent,
    TuningPhase,
)
from src.service.encode.encode_job import EncodeSettings, jobs_from_evaluations
from src.service.encode.encode_reasons import EARLY_STOP_REASON
from src.service.encode.encode_trace import TRACE_LOGGER_NAME
from tests._factories import make_eval, make_video
from tests._gui_helpers import release_modifier_keys, wait_until

_APP = QApplication.instance() or QApplication([])
_NAME: str = "a.mp4"
_LARGE_FONT_PT: float = 13.0
_ICON_SIZE_PX: int = 14
_EXTRA_NAMES: tuple[str, ...] = ("b.mp4", "c.mp4")
_TALL_HEIGHT_PX: int = 700
_TALLER_HEIGHT_PX: int = 1100
# - 카드 테두리와 여백은 스타일시트가 그리므로 권장 크기에 몇 픽셀 여유를 둠
_CARD_FRAME_ALLOWANCE_PX: int = 2


class _TraceLogCapture(logging.Handler):
    """추적 로거의 기록을 목록으로 모으는 테스트용 핸들러"""

    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        """기록 하나의 완성된 문구를 보관"""
        self.messages.append(record.getMessage())


class _FakeController(QObject):
    """화면이 쓰는 컨트롤러 신호와 제어 메서드를 흉내 내고, 호출을 기록하는 가짜"""

    event_received = pyqtSignal(object)
    batch_finished = pyqtSignal(object)
    pause_changed = pyqtSignal(bool)
    item_pause_changed = pyqtSignal(str, bool)

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def pause_all(self) -> None:
        self.calls.append("pause_all")

    def resume_all(self) -> None:
        self.calls.append("resume_all")

    def cancel_all(self) -> None:
        self.calls.append("cancel_all")

    def request_stop_after_current(self) -> None:
        self.calls.append("stop_after")

    def pause_one(self, source: str) -> None:
        self.calls.append(f"pause_one:{source}")

    def resume_one(self, source: str) -> None:
        self.calls.append(f"resume_one:{source}")

    def cancel_one(self, source: str) -> None:
        self.calls.append(f"cancel_one:{source}")


class _FakeMedia:
    """영상 열기, 미리 보기, 교체 대기 조작 요청을 기록만 하는 대역"""

    def __init__(self) -> None:
        self.opened: list[str] = []
        self.previewed: list[str] = []
        self.retried: list[str] = []
        self.replaced: list[str] = []
        self.forfeited: list[str] = []
        self.discarded: list[str] = []
        self.leftovers: set[str] = set()
        self.revealed: list[str] = []
        self.trashed: list[str] = []
        self.compared: list[str] = []

    def open_file(self, path: str) -> None:
        self.opened.append(path)

    def preview_file(self, path: str) -> None:
        self.previewed.append(path)

    def reveal_leftover(self, source: str) -> bool:
        if source not in self.leftovers:
            return False
        self.revealed.append(source)
        return True

    def retry_replace(self, source: str) -> None:
        self.retried.append(source)

    def replace_designated(self, source: str) -> None:
        self.replaced.append(source)

    def forfeit_replace(self, source: str) -> None:
        self.forfeited.append(source)

    def discard_replace(self, source: str) -> None:
        self.discarded.append(source)

    def trash_leftover(self, source: str) -> None:
        self.trashed.append(source)

    def compare_files(self, source: str) -> None:
        self.compared.append(source)


def _info(single_panel: bool = False, workers: int = 1) -> BatchInfo:
    return BatchInfo(total=1, single_panel=single_panel, encoder_label="HEVC NVENC", workers=workers)


def _plan(path: str, *, result_policy: str = "archive_original", extra_path: str = "") -> EncodeStartPlan:
    """시작 전 브리핑 테스트용 계획. 대상 한 개 또는 두 개와 기본 설정을 씀"""
    names = [os.path.basename(path)]
    paths = [path]
    if extra_path:
        names.append(os.path.basename(extra_path))
        paths.append(extra_path)
    evaluations = [
        make_eval(
            video=make_video(filename=name),
            expected_after_mb=50.0,
            expected_delta_mb=50.0,
        )
        for name in names
    ]
    settings = EncodeSettings.from_config(ClassifierConfig())
    if result_policy != settings.result_policy:
        settings = dataclasses.replace(settings, result_policy=result_policy)
    summary = summarize_encode_impact(evaluations, CONTAINER_POLICY_KEEP, "h264")
    return EncodeStartPlan(
        evaluations=tuple(evaluations),
        paths=tuple(paths),
        summary=summary,
        settings=settings,
        root_dir=os.path.dirname(path),
        target_codec_label="HEVC NVENC",
        baseline_quality=22.0,
    )


def _sample(out_time: float | None, speed: float, frame: int | None = None) -> ProgressSample:
    return ProgressSample(
        frame=frame,
        fps=None,
        quality=None,
        bitrate_kbps=None,
        total_size_bytes=None,
        out_time_sec=out_time,
        speed=speed,
        finished=False,
    )


class EncodeProgressWindowTests(unittest.TestCase):
    """진행 창이 배치 이벤트를 카드와 결과 목록으로 바꾸고 조작을 컨트롤러에 넘기는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root: str = self._tmp.name
        with open(os.path.join(self.root, _NAME), "wb") as handle:
            handle.write(b"source")
        jobs = jobs_from_evaluations([make_eval(video=make_video(filename=_NAME))], self.root)
        self.job_path: str = jobs[0].source_path
        self.jobs = {self.job_path: jobs[0]}
        self.book = EncodeBatchBook()
        self.book.start([self.job_path])
        self.controller = _FakeController()
        self.asked: list[str] = []
        self.answer: bool = False
        self.media = _FakeMedia()
        self.window = EncodeProgressWindow(
            cast("EncodeController", self.controller), self.book, self.media, None, confirm=self._confirm
        )
        self.window.start_batch(self.jobs, _info())

    def tearDown(self) -> None:
        self.window.deleteLater()
        self._tmp.cleanup()

    def test_table_button_is_offered_only_while_the_batch_runs(self) -> None:
        """표 아이콘이 배치 실행 중에만 켜지고, 눌러 메인 표 보기를 요청하며 접근성 이름을 갖는지 검증"""
        requested: list[bool] = []
        window = EncodeProgressWindow(
            cast("EncodeController", self.controller),
            self.book,
            self.media,
            None,
            confirm=self._confirm,
            show_in_table=lambda: requested.append(True),
        )
        self.addCleanup(window.deleteLater)
        self.assertFalse(window._show_table_btn.isEnabled())
        window.start_batch(self.jobs, _info())
        self.assertTrue(window._show_table_btn.isEnabled())
        self.assertEqual(window._show_table_btn.accessibleName(), SHOW_IN_TABLE_NAME)
        self.assertEqual(window._show_table_btn.toolTip(), SHOW_IN_TABLE_TIP)
        window._show_table_btn.click()
        self.assertEqual(requested, [True])
        self.controller.batch_finished.emit(object())
        self.assertFalse(window._show_table_btn.isEnabled())

    def test_table_button_sits_between_the_capsule_and_the_collapse_button(self) -> None:
        """머리글 조작 순서가 진행률, 3버튼 캡슐, 표 아이콘, 접기 버튼 순인지 검증"""
        self.window.show()
        QApplication.processEvents()
        capsule = self.window.findChild(QFrame, "EncodeControlCapsule")
        assert capsule is not None
        xs = [
            widget.mapTo(self.window, QPoint(0, 0)).x()
            for widget in (capsule, self.window._show_table_btn, self.window._collapse_btn)
        ]
        self.assertLess(xs[0], xs[1])
        self.assertLess(xs[1], xs[2])

    def test_theme_stylesheet_covers_the_confirmation_dialog_and_tooltips(self) -> None:
        """진행 창 QSS가 확인 대화상자 글자색, 툴팁, 메뉴 색을 앱 테마로 고정하는지 검증"""
        self.window.apply_theme(LIGHT_PALETTE)
        sheet = self.window.styleSheet()
        self.assertIn(f"EncodeProgressWindow {{\n    background: {LIGHT_PALETTE.bg_base};", sheet)
        self.assertIn(f"QMessageBox {{\n    background-color: {LIGHT_PALETTE.bg_card};", sheet)
        self.assertIn(f"QMessageBox QPushButton {{\n    background-color: {LIGHT_PALETTE.btn_bg};", sheet)
        self.assertIn(f"color: {LIGHT_PALETTE.text_primary};", sheet)
        self.assertIn("QMessageBox QPushButton:hover", sheet)
        self.assertIn("QToolTip {", sheet)
        self.assertIn("QMenu::item:selected", sheet)

        self.window.apply_theme(DARK_PALETTE)
        dark_sheet = self.window.styleSheet()
        self.assertIn(DARK_PALETTE.bg_base, dark_sheet)
        self.assertIn(DARK_PALETTE.btn_border, dark_sheet)
        self.assertNotIn(LIGHT_PALETTE.bg_base, dark_sheet)

    def test_apply_theme_repaints_the_collapse_button_icon(self) -> None:
        """테마를 바꾸면 접기 버튼 아이콘도 새 팔레트 글자색으로 다시 그려 대비를 유지함"""
        expected = get_icon(COLLAPSE_ICON_EXPANDED, palette=LIGHT_PALETTE, size=_ICON_SIZE_PX, pad_right=0)
        self.window.apply_theme(LIGHT_PALETTE)
        self.assertEqual(
            self.window._collapse_btn.icon().pixmap(_ICON_SIZE_PX, _ICON_SIZE_PX).toImage(),
            expected.pixmap(_ICON_SIZE_PX, _ICON_SIZE_PX).toImage(),
        )

    def _feed_progress(self, path: str, at_sec: float, out_time: float, speed: float = 1.0) -> None:
        """진행 이벤트 하나를 주고 같은 시각에 화면을 갱신

        - 남은 시간은 최근 구간 표본 두 개를 모아 구하므로 테스트는 진행 이벤트를 여러 번 준다
        """
        with mock.patch.object(self.window, "_now", return_value=at_sec):
            self.controller.event_received.emit(
                EncodeEvent(
                    EVENT_PROGRESS,
                    1,
                    path,
                    sample=_sample(out_time=out_time, speed=speed),
                    elapsed_sec=at_sec,
                )
            )
            self.window._refresh_all()

    def test_discarding_a_replace_pending_result_drops_it_from_totals_and_summary(self) -> None:
        """교체 대기 결과를 폐기하면 그 결과가 완료분 절약 합계와 요약 카드에서 빠짐"""
        self.window.set_result(
            ResultRow(
                source_path=self.job_path,
                output_path=os.path.join(self.root, "result.part.mp4"),
                source_bytes=100 * 1024 * 1024,
                output_bytes=40 * 1024 * 1024,
                expected_delta_mb=50.0,
            )
        )
        self.assertEqual(self.window._totals._saving.text(), "실제 60.0 MB, 예상 50.0 MB")
        self.assertEqual(self.window._summary.live_saving.text(), "완료분 절약: 실제 60.0 MB, 예상 50.0 MB")
        self.window.set_discard(
            DiscardRow(
                source_path=self.job_path,
                source_bytes=100 * 1024 * 1024,
                expected_bytes=60 * 1024 * 1024,
                measured_bytes=40 * 1024 * 1024,
                estimated=False,
            )
        )
        self.assertEqual(dict(self.window._state.result_rows), {})
        self.assertEqual(self.window._totals._saving.text(), "실제 정보 없음, 예상 정보 없음")
        self.assertEqual(
            self.window._summary.live_saving.text(), "완료분 절약: 실제 정보 없음, 예상 정보 없음"
        )

    def test_discarded_item_shows_the_detail_panel_with_stage_and_numbers(self) -> None:
        """폐기 항목이 결과 목록에 들어오면 사유 문구로 단계를 가려 상세 패널과 자세히 버튼을 붙임"""
        self.window.set_discard(
            DiscardRow(self.job_path, 100 * 1024 * 1024, 60 * 1024 * 1024, 130 * 1024 * 1024, estimated=True)
        )
        self.book.apply(self.job_path, EncodeState.DISCARDED, EARLY_STOP_REASON)
        self.window.refresh_rows()
        self.assertEqual(self.window._results.status_text(0), "결과 폐기")
        line = self.window._results._lines[0]
        assert line.discard_detail is not None
        self.assertEqual(line.discard_detail.stage, STAGE_EARLY_STOP)
        names = [b.accessibleName() for b in self.window._results.action_buttons(0)]
        self.assertIn(EXPAND_ACCESSIBLE_NAME, names)

    def test_batch_info_workers_and_tune_budget_reach_the_remaining_estimate(self) -> None:
        """배치 정보의 동시 실행 슬롯 수는 전체 남은 시간을 슬롯 수로 나누고, 정밀 결정 시간 예산은 남은 정밀 결정 시간을 제한함

        - 60초 영상 여덟 중 하나만 20초까지 1배속으로 진행: 남은 작업 460초를 슬롯 1이면 그대로, 슬롯 4면 1/4인 115초로 셈
        - 정밀 결정 중인 영상은 예산 40초에서 20초를 썼으므로 남은 정밀 결정 시간 20초, 예산 120초면 25초
        """
        self.assertEqual(_info().workers, 1)
        names = [_NAME, "b.mp4", "c.mp4", "d.mp4", "e.mp4", "f.mp4", "g.mp4", "h.mp4"]
        jobs = jobs_from_evaluations([make_eval(video=make_video(filename=name)) for name in names], self.root)
        self.jobs = {job.source_path: job for job in jobs}
        paths = list(self.jobs)
        self.assertEqual(self._remaining_after_first_of_eight(paths, workers=1), "남은 시간 07:40")
        self.assertEqual(self._remaining_after_first_of_eight(paths, workers=4), "남은 시간 01:55")
        self.assertIn("tune_left=20.000", self._last_remaining_line(40.0))
        self.assertIn("tune_left=25.000", self._last_remaining_line(120.0))

    def _remaining_after_first_of_eight(self, paths: list[str], *, workers: int) -> str:
        """영상 여덟 배치에서 첫 영상만 60초 중 20초까지 1배속으로 진행된 시점의 남은 시간 문구"""
        self.book.start(paths)
        self.window.start_batch(
            self.jobs,
            BatchInfo(total=len(paths), single_panel=False, encoder_label="HEVC NVENC", workers=workers),
        )
        self.book.apply(paths[0], EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, paths[0], state=EncodeState.RUNNING))
        self._feed_progress(paths[0], 10.0, 10.0)
        self._feed_progress(paths[0], 20.0, 20.0)
        return self.window._remaining.text()

    def _last_remaining_line(self, tune_budget_sec: float) -> str:
        """첫 영상이 돌고 둘째 영상이 정밀 결정 중일 때 남은 시간 추적 줄의 마지막 기록"""
        paths = list(self.jobs)
        self.jobs = {
            path: dataclasses.replace(job, precise_tune=path == paths[1]) for path, job in self.jobs.items()
        }
        self.book.start(paths)
        self.window.start_batch(
            self.jobs,
            BatchInfo(
                total=len(paths), single_panel=False, encoder_label="HEVC NVENC", tune_budget_sec=tune_budget_sec
            ),
        )
        self.book.apply(paths[0], EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, paths[0], state=EncodeState.RUNNING))
        with mock.patch.object(self.window, "_now", return_value=0.0):
            self.controller.event_received.emit(
                EncodeEvent(
                    EVENT_PHASE,
                    1,
                    paths[1],
                    phase=TuningPhase(
                        stage=PHASE_SAMPLING,
                        sample_pass=1,
                        sample_total=2,
                        segment_done=1,
                        segment_total=5,
                    ),
                )
            )
        with self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG") as captured:
            self._feed_progress(paths[0], 10.0, 10.0)
            self._feed_progress(paths[0], 20.0, 20.0)
        lines = [record.getMessage() for record in captured.records if "stage=remaining" in record.getMessage()]
        self.assertTrue(lines)
        return lines[-1]

    def test_only_normal_completions_lift_to_planned_duration(self) -> None:
        """완료와 교체 대기만 계획 길이를 처리한 것으로 올리고, 폐기와 실패는 도달한 위치를 그대로 둠

        - 60초 영상 다섯이 10초씩 진행한 뒤 완료, 교체 대기, 폐기, 실패가 되고 하나는 계속 돎
        - 전체 막대는 끝난 넷을 작업량 전체로 세고 도는 하나만 10초로 세어 83%
        - 남은 시간은 완료 둘만 60초를 처리한 것으로 센 작업 속도를 써서 약 7초. 완료를 10초로 두면
          작업 속도 표본이 늘지 않아 정보 없음, 폐기와 실패를 60초로 올리면 약 4초가 됨
        """
        names = [_NAME, "b.mp4", "c.mp4", "d.mp4", "e.mp4"]
        jobs = jobs_from_evaluations([make_eval(video=make_video(filename=n)) for n in names], self.root)
        paths = [job.source_path for job in jobs]
        self.book.start(paths)
        self.window.start_batch(
            {job.source_path: job for job in jobs},
            BatchInfo(total=len(jobs), single_panel=False, encoder_label="HEVC NVENC"),
        )
        for path in paths:
            self.book.apply(path, EncodeState.RUNNING)
            self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.RUNNING))
        for path in paths:
            self._feed_progress(path, 10.0, 10.0)
        self.book.apply(paths[0], EncodeState.DONE)
        self.book.apply(paths[1], EncodeState.REPLACE_PENDING)
        self.book.apply(paths[2], EncodeState.DISCARDED, EARLY_STOP_REASON)
        self.book.apply(paths[3], EncodeState.FAILED, "오류")
        with mock.patch.object(self.window, "_now", return_value=30.0):
            self.window._refresh_all()
        self.assertEqual(self.window._percent.text(), "83%")
        self.assertEqual(self.window._remaining.text(), "남은 시간 00:07")

    def test_item_cancelled_before_progress_leaves_the_remaining_work(self) -> None:
        """진행 이벤트 전(정밀 결정 등)에 개별 중지로 대기로 돌아간 영상도 남은 작업에서 빠짐

        - 첫 영상이 60초 중 30초를 처리했을 때 둘이 남아 있으면 25%, 대기로 돌아간 영상이 빠지면 50%
        """
        names = [_NAME, "b.mp4"]
        jobs = jobs_from_evaluations([make_eval(video=make_video(filename=n)) for n in names], self.root)
        a_path, b_path = jobs[0].source_path, jobs[1].source_path
        self.book.start([a_path, b_path])
        self.window.start_batch(
            {job.source_path: job for job in jobs},
            BatchInfo(total=2, single_panel=False, encoder_label="HEVC NVENC"),
        )
        self.book.apply(a_path, EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, a_path, state=EncodeState.RUNNING))
        self.book.apply(b_path, EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, b_path, state=EncodeState.RUNNING))
        self._feed_progress(a_path, 10.0, 30.0)
        self.assertEqual(self.window._percent.text(), "25%")
        self.book.apply(b_path, EncodeState.PENDING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, b_path, state=EncodeState.PENDING))
        with mock.patch.object(self.window, "_now", return_value=10.0):
            self.window._refresh_all()
        self.assertEqual(self.window._percent.text(), "50%")

    def test_overall_remaining_uses_running_progress_so_it_shrinks_as_the_encode_advances(self) -> None:
        """완료 항목이 없어도 진행 중 영상의 최근 속도로 전체 남은 시간을 추정하고, 진행이 늘면 남은 시간이 줄어듦"""
        self._start_running()
        self._feed_progress(self.job_path, 10.0, 10.0)
        self._feed_progress(self.job_path, 20.0, 20.0)
        self.assertEqual(self.window._remaining.text(), "남은 시간 00:40")
        self._feed_progress(self.job_path, 30.0, 30.0)
        self.assertEqual(self.window._remaining.text(), "남은 시간 00:30")

    def test_batch_pause_keeps_the_remaining_time_and_leaves_paused_time_out(self) -> None:
        """전체 일시중지 동안 남은 시간은 고정되고, 재개한 뒤에도 멈춘 구간이 속도를 깎지 않음"""
        self._start_running()
        self._feed_progress(self.job_path, 10.0, 10.0)
        self._feed_progress(self.job_path, 20.0, 20.0)
        self.assertEqual(self.window._remaining.text(), "남은 시간 00:40")
        with mock.patch.object(self.window, "_now", return_value=20.0):
            self.controller.pause_changed.emit(True)
        for at_sec in (21.0, 23.0, 25.0):
            with mock.patch.object(self.window, "_now", return_value=at_sec):
                self.window._refresh_all()
            self.assertEqual(self.window._remaining.text(), "남은 시간 00:40")
        with mock.patch.object(self.window, "_now", return_value=25.0):
            self.controller.pause_changed.emit(False)
            self.window._refresh_all()
        self.assertEqual(self.window._remaining.text(), "남은 시간 00:40")

    def test_item_remaining_time_right_after_a_long_pause_matches_the_value_before_it(self) -> None:
        """40초 일시중지 뒤 재개한 첫 진행 갱신에도 카드의 영상별 남은 시간이 멈추기 전과 같음

        - 표본 시각과 지금 시각이 일시중지 구간을 빼고 같은 시간 축이어야 속도가 멈춘 구간만큼 깎이지 않음
        """
        self._start_running()
        self._feed_progress(self.job_path, 10.0, 10.0)
        self._feed_progress(self.job_path, 20.0, 20.0)
        card = self.window._cards[self.job_path]
        self.assertEqual(card._values[5].text(), "00:40")
        with mock.patch.object(self.window, "_now", return_value=20.0):
            self.controller.pause_changed.emit(True)
        with mock.patch.object(self.window, "_now", return_value=60.0):
            self.controller.pause_changed.emit(False)
            self.controller.event_received.emit(
                EncodeEvent(
                    EVENT_PROGRESS,
                    1,
                    self.job_path,
                    sample=_sample(out_time=20.0, speed=1.0),
                    elapsed_sec=20.0,
                )
            )
        self.assertEqual(card._values[5].text(), "00:40")

    def test_item_remaining_time_leaves_out_a_single_item_pause(self) -> None:
        """영상 하나를 40초 일시중지했다가 재개한 뒤의 영상별 남은 시간이 멈춘 구간만큼 늘지 않음

        - 진행 이벤트의 경과 시간은 개별 일시중지를 빼고 오고, 화면의 배치 시계는 그동안 계속 흐름
        """
        self._start_running()
        self._feed_progress(self.job_path, 10.0, 10.0)
        self._feed_progress(self.job_path, 20.0, 20.0)
        card = self.window._cards[self.job_path]
        self.assertEqual(card._values[5].text(), "00:40")
        with mock.patch.object(self.window, "_now", return_value=20.0):
            self.controller.item_pause_changed.emit(self.job_path, True)
        with mock.patch.object(self.window, "_now", return_value=60.0):
            self.controller.item_pause_changed.emit(self.job_path, False)
        with mock.patch.object(self.window, "_now", return_value=61.0):
            self.controller.event_received.emit(
                EncodeEvent(
                    EVENT_PROGRESS,
                    1,
                    self.job_path,
                    sample=_sample(out_time=21.0, speed=1.0),
                    elapsed_sec=21.0,
                )
            )
        self.assertEqual(card._values[5].text(), "00:39")

    def test_remaining_time_lines_are_throttled_and_carry_the_numbers(self) -> None:
        """남은 시간 추적 줄이 5초에 한 번, 배치 번호와 경과, 비율, 영상별 속도와 남은 초를 남김"""
        self._start_running()
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs:
            self._feed_progress(self.job_path, 10.0, 10.0)
            self._feed_progress(self.job_path, 12.0, 12.0)
            self._feed_progress(self.job_path, 20.0, 20.0)
        lines = [record.getMessage() for record in logs.records if "stage=remaining" in record.getMessage()]
        self.assertEqual(len(lines), 2)
        self.assertIn('b=1 v="-" stage=remaining', lines[0])
        self.assertIn("sec=10.00", lines[0])
        self.assertIn("fraction=", lines[0])
        self.assertIn("rate=", lines[0])
        self.assertIn('remaining="남은 시간', lines[0])
        self.assertIn("v1=a.mp4", lines[0])
        self.assertIn("v1_rate=", lines[0])
        self.assertIn("v1_remain=", lines[0])
        self.assertIn("work_rate=", lines[1])
        self.assertIn("busy=", lines[1])
        self.assertIn("scaled_rate=", lines[1])
        self.assertIn("tune_left=", lines[1])
        self.assertIn("raw_sec=", lines[1])
        self.assertIn("smooth_sec=", lines[1])
        self.assertIn("sec=20.00", lines[1])

    def test_second_batch_on_the_same_window_traces_remaining_time_again(self) -> None:
        """같은 창에서 새 배치를 시작하면 경과 시간이 앞 배치보다 짧아도 남은 시간 줄을 새로 남김"""
        self._start_running()
        captured = self.assertLogs(TRACE_LOGGER_NAME, level="DEBUG")
        with captured as logs:
            self._feed_progress(self.job_path, 60.0, 10.0)
            self.window.start_batch(
                self.jobs,
                BatchInfo(total=1, single_panel=False, encoder_label="HEVC NVENC", batch_id=2),
            )
        lines = [record.getMessage() for record in logs.records if "stage=remaining" in record.getMessage()]
        self.assertTrue(any('b=1 v="-" stage=remaining' in line for line in lines))
        second = [line for line in lines if 'b=2 v="-" stage=remaining' in line]
        self.assertTrue(second)
        self.assertNotIn("sec=60.00", second[0])

    def test_finished_batch_stops_writing_remaining_time_lines(self) -> None:
        """배치가 끝난 뒤에는 갱신 타이머가 돌아도 같은 남은 시간 줄을 되풀이하지 않음"""
        self._start_running()
        self._feed_progress(self.job_path, 10.0, 10.0)
        self.controller.batch_finished.emit(object())
        capture = _TraceLogCapture()
        trace_logger = logging.getLogger(TRACE_LOGGER_NAME)
        trace_logger.addHandler(capture)
        level = trace_logger.level
        trace_logger.setLevel(logging.DEBUG)
        try:
            for at_sec in (20.0, 30.0, 40.0, 50.0):
                with mock.patch.object(self.window, "_now", return_value=at_sec):
                    self.window._refresh_all()
        finally:
            trace_logger.setLevel(level)
            trace_logger.removeHandler(capture)
        self.assertEqual([message for message in capture.messages if "stage=remaining" in message], [])

    def test_overall_bar_is_full_only_after_the_batch_finishes(self) -> None:
        """길이 가중 막대는 끝나기 직전까지 100 아래에서 오르고, 배치가 끝나야 정확히 100이 됨"""
        self._start_running()
        values: list[int] = []
        for out_time in (10.0, 20.0, 30.0, 40.0, 50.0, 59.0):
            self._feed_progress(self.job_path, out_time, out_time)
            values.append(self.window._overall_bar.value())
        self.assertEqual(values, sorted(values))
        self.assertEqual(len(set(values)), len(values))
        self.assertLess(values[-1], PROGRESS_STEPS)
        self.assertEqual(self.window._percent.text(), "98%")
        self.controller.batch_finished.emit(object())
        self.assertEqual(self.window._overall_bar.value(), PROGRESS_STEPS)
        self.assertEqual(self.window._percent.text(), "100%")

    def test_overall_bar_moves_by_work_share_not_by_length(self) -> None:
        """1311초 저해상도 영상과 25초 4K 영상의 막대는 길이 비율이 아니라 작업량 비율을 따르고, 완료 항목은 작업량 전체로 셈

        - 짧은 영상을 10초까지만 처리해 막대를 10%로 둔 뒤 완료가 되면 작업량 비율 26%로 올라감
        - 길이 비율(25/1336)로 세면 2% 아래
        """
        names = ("short_4k.mp4", "long_phone.mp4")
        specs = ({"width": 3840, "height": 2160, "duration": 25.0}, {"width": 508, "height": 900, "duration": 1311.0})
        evaluations = [make_eval(video=make_video(filename=name, **spec)) for name, spec in zip(names, specs, strict=True)]
        for name in names:
            with open(os.path.join(self.root, name), "wb") as handle:
                handle.write(b"source")
        jobs = jobs_from_evaluations(evaluations, self.root)
        self.jobs = {job.source_path: job for job in jobs}
        self.book.start(list(self.jobs))
        self.window.start_batch(self.jobs, BatchInfo(total=2, single_panel=False, encoder_label="HEVC NVENC"))
        plans = work_plan_by_path(
            {
                path: VideoWork(
                    duration_sec=job.source_duration_sec,
                    fps=job.fps,
                    source_width=job.source_width,
                    source_height=job.source_height,
                )
                for path, job in self.jobs.items()
            }
        )
        short_work, long_work = (plans[path][0] for path in self.jobs)
        finished_share = short_work / (short_work + long_work)
        short_path = jobs[0].source_path
        self.book.apply(short_path, EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, short_path, state=EncodeState.RUNNING))
        self._feed_progress(short_path, 10.0, 10.0)
        self.assertLess(self.window._overall_bar.value(), round(finished_share * PROGRESS_STEPS))
        self.book.apply(short_path, EncodeState.DONE)
        self.window._refresh_all()
        self.assertEqual(self.window._percent.text(), f"{round(finished_share * 100)}%")
        self.assertGreater(finished_share, 0.2)
        self.assertLess(25.0 / 1336.0, 0.05)

    def _resumed_four_item_batch(self) -> list[str]:
        """이전 실행에서 첫 영상이 끝나고 둘째 영상이 건너뛰어진 상태로 네 영상 배치를 다시 시작하고 대상 경로를 돌려줌"""
        names = ["a.mp4", "b.mp4", "c.mp4", "d.mp4"]
        for name in names:
            with open(os.path.join(self.root, name), "wb") as handle:
                handle.write(b"source")
        jobs = jobs_from_evaluations([make_eval(video=make_video(filename=name)) for name in names], self.root)
        paths = [job.source_path for job in jobs]
        self.jobs = {job.source_path: job for job in jobs}
        self.book.start(paths)
        self.book.apply(paths[0], EncodeState.DONE, "")
        self.book.apply(paths[1], EncodeState.SKIPPED, "")
        self.window.start_batch(self.jobs, BatchInfo(total=4, single_panel=False, encoder_label="HEVC NVENC"))
        return paths

    def _run_first_part_of_the_third_item(self, path: str) -> None:
        """셋째 영상이 1분 길이 중 40초까지 1배속으로 인코딩되고, 표본 두 개와 경과 50초 화면 갱신을 마침

        - 남은 시간은 최근 구간 표본 두 개가 있어야 구하므로 진행 이벤트를 두 번 준다
        """
        self.book.apply(path, EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.RUNNING))
        self._feed_progress(path, 20.0, 20.0)
        self._feed_progress(path, 40.0, 40.0)
        with mock.patch.object(self.window, "_now", return_value=50.0):
            self.window._refresh_all()

    def test_speed_average_and_remaining_count_only_items_encoded_in_this_run(self) -> None:
        """평균 속도와 전체 남은 시간은 이번 실행 대상만 셈. 이전 실행에서 끝난 영상과 건너뜀은 빼야 함

        - 이번 실행 대상은 길이 60초 두 개(도는 영상, 대기 영상)라 40초를 처리한 지금 남은 길이는 80초
        """
        _done, _skipped, running, _pending = self._resumed_four_item_batch()
        self._run_first_part_of_the_third_item(running)
        self.assertTrue(self.window._totals.speed_text().endswith("평균 0.80배"))
        self.assertEqual(self.window._remaining.text(), "남은 시간 01:14")
        self.assertEqual(self.window._percent.text(), "33%")

    def test_item_that_failed_before_encoding_changes_neither_speed_nor_remaining_time(self) -> None:
        """인코딩을 시작하지 않고 실패한 항목은 평균 속도에도 남은 작업에도 들지 않음

        - 대기 중일 때는 남은 길이에 넣지만, 실패하면 건너뜀과 같이 빼서 도는 영상 하나의 몫만 남음
        - 실패로 처리한 길이가 늘지 않으므로 평균 속도는 그대로임
        """
        _done, _skipped, running, pending = self._resumed_four_item_batch()
        self._run_first_part_of_the_third_item(running)
        self.assertTrue(self.window._totals.speed_text().endswith("평균 0.80배"))
        self.assertEqual(self.window._remaining.text(), "남은 시간 01:14")
        self.book.apply(pending, EncodeState.FAILED, "")
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, pending, state=EncodeState.FAILED))
        with mock.patch.object(self.window, "_now", return_value=50.0):
            self.window._refresh_all()
        self.assertTrue(self.window._totals.speed_text().endswith("평균 0.80배"))
        self.assertEqual(self.window._remaining.text(), "남은 시간 00:17")

    def test_early_stopped_item_counts_only_the_position_it_reached(self) -> None:
        """6분 25초 영상이 40초 위치에서 조기 중단되면 평균 속도의 처리한 길이는 원본 길이가 아니라 40초"""
        self._use_long_item(duration=385.0)
        self.book.apply(self.job_path, EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.RUNNING))
        with mock.patch.object(self.window, "_now", return_value=50.0):
            self.controller.event_received.emit(
                EncodeEvent(EVENT_PROGRESS, 1, self.job_path, sample=_sample(out_time=40.0, speed=1.0), elapsed_sec=50.0)
            )
        self.book.apply(self.job_path, EncodeState.DISCARDED, "")
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.DISCARDED))
        with mock.patch.object(self.window, "_now", return_value=100.0):
            self.window._refresh_all()
        self.assertTrue(self.window._totals.speed_text().endswith("평균 0.40배"))

    def _use_long_item(self, duration: float) -> None:
        """테스트 영상 하나의 길이를 바꿔 같은 배치를 다시 시작함"""
        jobs = jobs_from_evaluations([make_eval(video=make_video(filename=_NAME, duration=duration))], self.root)
        self.jobs = {jobs[0].source_path: jobs[0]}
        self.window.start_batch(self.jobs, _info())

    def test_frame_only_item_counts_its_frame_position_in_the_average(self) -> None:
        """진행 위치 없이 프레임만 오는 영상(30fps, 900프레임에서 완료)은 처리한 길이를 30초로 셈"""
        self._use_long_item(duration=60.0)
        self.book.apply(self.job_path, EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.RUNNING))
        with mock.patch.object(self.window, "_now", return_value=50.0):
            self.controller.event_received.emit(
                EncodeEvent(EVENT_PROGRESS, 1, self.job_path, sample=_sample(None, 1.0, frame=900), elapsed_sec=50.0)
            )
        self.book.apply(self.job_path, EncodeState.DONE, "")
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.DONE))
        with mock.patch.object(self.window, "_now", return_value=100.0):
            self.window._refresh_all()
        self.assertTrue(self.window._totals.speed_text().endswith("평균 0.30배"))

    def test_running_frame_only_item_counts_its_frame_position_while_encoding(self) -> None:
        """진행 중인 프레임 전용 영상도 프레임 위치(450프레임, 15초)를 평균 속도의 처리한 길이에 넣음"""
        self._use_long_item(duration=60.0)
        self.book.apply(self.job_path, EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.RUNNING))
        with mock.patch.object(self.window, "_now", return_value=100.0):
            self.controller.event_received.emit(
                EncodeEvent(EVENT_PROGRESS, 1, self.job_path, sample=_sample(None, 1.0, frame=450), elapsed_sec=100.0)
            )
            self.window._refresh_all()
        self.assertTrue(self.window._totals.speed_text().endswith("평균 0.15배"))

    def test_item_skipped_during_this_run_leaves_the_remaining_count(self) -> None:
        """이번 실행 중 건너뜀이 된 영상은 전체 남은 길이와 막대 분모에서 빠짐

        - 대기 중일 때는 남은 길이 80초를 셌지만, 건너뜀이 되면 도는 영상의 남은 10초만 남음
        """
        _done, _skipped, running, pending = self._resumed_four_item_batch()
        self._run_first_part_of_the_third_item(running)
        self.assertEqual(self.window._remaining.text(), "남은 시간 01:14")
        self.assertEqual(self.window._percent.text(), "33%")
        self.book.apply(pending, EncodeState.SKIPPED, "")
        with mock.patch.object(self.window, "_now", return_value=50.0):
            self.window._refresh_all()
        # - 시간이 흐르지 않은 갱신이라 남은 시간은 직전 값을 유지하고 막대만 새 작업량을 반영
        self.assertEqual(self.window._remaining.text(), "남은 시간 01:14")
        self.assertEqual(self.window._percent.text(), "67%")
        with mock.patch.object(self.window, "_now", return_value=100.0):
            self.window._refresh_all()
        # - 표본이 없는 구간의 작업 몫은 STALE_SAMPLE_SEC까지만 줄어 0으로 주저앉지 않음
        self.assertEqual(self.window._remaining.text(), "남은 시간 00:17")

    def test_item_cancelled_during_this_run_leaves_the_remaining_work(self) -> None:
        """개별 중지로 대기로 돌아간 영상은 위치가 남아 있어도 전체 남은 작업에서 빠짐

        - 도는 영상의 남은 작업 20초가 빠져 남은 작업이 80초에서 60초로 줄어듦
        - 평활이 수렴한 뒤 값을 봄. 그대로 두면 남은 시간이 01:17로 남음
        """
        _done, _skipped, running, _pending = self._resumed_four_item_batch()
        self._run_first_part_of_the_third_item(running)
        self.book.apply(running, EncodeState.PENDING, "")
        with mock.patch.object(self.window, "_now", return_value=50.0):
            self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, running, state=EncodeState.PENDING))
            self.window._refresh_all()
        self.assertEqual(self.window._remaining.text(), "남은 시간 01:14")
        with mock.patch.object(self.window, "_now", return_value=300.0):
            self.window._refresh_all()
        self.assertEqual(self.window._remaining.text(), "남은 시간 00:57")

    def test_window_switches_between_summary_progress_and_results_tabs(self) -> None:
        """배치 시작 후 진행 탭이 보이고, 요약과 결과 탭을 자유롭게 전환하며 결과 탭은 결과 줄 수를 이름에 붙임"""
        self.assertEqual(self.window._view_switch.currentIndex(), 1)
        self.assertEqual(self.window._pages.currentIndex(), 1)
        self.assertEqual(self.window._view_switch.tabText(0), "요약")
        self.assertEqual(self.window._view_switch.tabText(2), "결과 0")
        self.book.apply(self.job_path, EncodeState.DONE, "")
        self.window.refresh_rows()
        self.assertEqual(self.window._view_switch.tabText(2), "결과 1")
        self.window._view_switch.setCurrentIndex(2)
        self.assertEqual(self.window._pages.currentIndex(), 2)
        self.window._view_switch.setCurrentIndex(0)
        self.assertEqual(self.window._pages.currentIndex(), 0)

    def test_idle_notice_shows_only_while_no_card_is_running(self) -> None:
        """진행 중인 카드가 없을 때만 빈 상태 안내를 보이고, 카드가 생기면 숨김"""
        self.assertFalse(self.window._idle.isHidden())
        self.book.apply(self.job_path, EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.RUNNING))
        self.assertTrue(self.window._idle.isHidden())
        self.book.apply(self.job_path, EncodeState.DONE)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.DONE))
        self.assertFalse(self.window._idle.isHidden())

    def _confirm(self, _parent: QWidget, text: str) -> bool:
        self.asked.append(text)
        return self.answer

    def _fresh_window(self) -> EncodeProgressWindow:
        """배치를 시작하지 않은 진행 창. 시작 전 상태를 보는 테스트가 씀"""
        window = EncodeProgressWindow(
            cast("EncodeController", self.controller), self.book, self.media, None, confirm=self._confirm
        )
        self.addCleanup(window.deleteLater)
        return window

    def _pending_item(self, window: EncodeProgressWindow, index: int = 0) -> QListWidgetItem:
        """진행 창 시작 전 대기열의 행 항목"""
        pending_list = window._pending.findChild(QListWidget, "EncodePendingList")
        assert pending_list is not None
        item = pending_list.item(index)
        assert item is not None
        return item

    def _start_running(self) -> None:
        self.book.apply(self.job_path, EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.RUNNING))

    def test_running_event_adds_a_card_and_progress_fills_its_values(self) -> None:
        """실행 시작 이벤트가 카드를 만들고, 진행 이벤트가 위치, 속도, 막대, 그래프 기록을 채우는지 검증"""
        self._start_running()
        card = self.window._cards[self.job_path]
        self.controller.event_received.emit(
            EncodeEvent(
                EVENT_PROGRESS,
                1,
                self.job_path,
                sample=_sample(out_time=30.0, speed=1.25),
                instant_kbps=2100.0,
                elapsed_sec=24.0,
            )
        )
        self.assertEqual(card._values[0].text(), "00:30 / 01:00")
        self.assertEqual(card._values[1].text(), "1.25배")
        self.assertEqual(card._values[12].text(), "2100kbps")
        self.assertEqual(card._bar.value(), 500)
        self.assertEqual(len(card.series.points()), 1)

    def test_phase_events_update_chip_card_and_retry_notice(self) -> None:
        """샘플 확인, 본 인코딩, 재시도 단계 이벤트가 칩 배지와 카드 안내, 목표 품질값을 갱신하는지 검증"""
        self._start_running()
        card = self.window._cards[self.job_path]
        self.controller.event_received.emit(
            EncodeEvent(
                EVENT_PHASE,
                1,
                self.job_path,
                phase=TuningPhase(
                    stage=PHASE_SAMPLE_PREDICT,
                    segment_done=2,
                    segment_total=5,
                    baseline_quality=22.0,
                    current_quality=22.0,
                ),
            )
        )
        self.assertEqual(card._values[0].text(), "사전 예측 (2/5)")
        self.assertEqual(card._values[9].text(), "22.0")
        chip = self.window._tabs._entries[0][1]
        self.assertEqual(chip._percent.text(), "사전 예측")
        self.controller.event_received.emit(
            EncodeEvent(
                EVENT_PHASE,
                1,
                self.job_path,
                phase=TuningPhase(
                    stage=PHASE_SAMPLING,
                    sample_pass=1,
                    sample_total=2,
                    segment_done=3,
                    segment_total=5,
                    baseline_quality=22.0,
                    current_quality=22.0,
                ),
            )
        )
        self.assertEqual(card._values[0].text(), "품질 시험 1/2 (3/5)")
        self.assertEqual(card._values[9].text(), "계산 중 (기준 22.0)")
        self.assertTrue(card._retry_notice.isHidden())

        self.controller.event_received.emit(
            EncodeEvent(
                EVENT_PHASE,
                1,
                self.job_path,
                phase=TuningPhase(
                    stage=PHASE_RETRY,
                    baseline_quality=22.0,
                    current_quality=27.6,
                    previous_quality=26.9,
                    retry_count=1,
                ),
            )
        )
        self.assertFalse(card._retry_notice.isHidden())
        self.assertIn("26.9", card._retry_notice.text())
        self.assertEqual(card._values[9].text(), "27.6 (기준 22.0)")

        self.controller.event_received.emit(
            EncodeEvent(
                EVENT_PHASE,
                1,
                self.job_path,
                phase=TuningPhase(stage=PHASE_MAIN, baseline_quality=22.0, current_quality=26.6),
            )
        )
        self.assertTrue(card._retry_notice.isHidden())
        self.assertEqual(card._values[9].text(), "26.6 (기준 22.0)")

    def test_main_phase_event_updates_the_card_graph_max_line(self) -> None:
        """정밀 결정이 원본 해상도를 채택해 상한이 바뀌면 본 인코딩 단계 이벤트로 그래프 최대 기준선을 고침

        - 배치 계획의 최대 비트레이트가 5400이면 그래프는 그 값을 먼저 보이고,
          본 인코딩 단계 이벤트가 3000을 알리면 기준선을 그 값으로 바꿈
        """
        self.jobs = {self.job_path: dataclasses.replace(self.jobs[self.job_path], maxrate_kbps=5400)}
        self.window.start_batch(self.jobs, _info())
        self._start_running()
        card = self.window._cards[self.job_path]
        self.assertIn("최대 5400kbps", [entry.text for entry in card._legend.entries()])
        self.controller.event_received.emit(
            EncodeEvent(
                EVENT_PHASE,
                1,
                self.job_path,
                phase=TuningPhase(stage=PHASE_MAIN, baseline_quality=26.0, current_quality=26.0, maxrate_kbps=3000),
            )
        )
        texts = [entry.text for entry in card._legend.entries()]
        self.assertIn("최대 3000kbps", texts)
        self.assertNotIn("최대 5400kbps", texts)

    def test_long_pause_notice_and_item_pause_signal_update_the_card(self) -> None:
        """장시간 안내 이벤트가 안내를 보이게 하고, 개별 일시중지 신호가 카드 상태와 기록을 바꾸는지 검증"""
        self._start_running()
        card = self.window._cards[self.job_path]
        self.controller.event_received.emit(EncodeEvent(EVENT_LONG_PAUSE, 1, self.job_path))
        self.assertFalse(card._notice.isHidden())
        self.controller.item_pause_changed.emit(self.job_path, True)
        self.assertTrue(card.is_paused)
        self.assertEqual(len(card.series.points()), 1)
        self.controller.item_pause_changed.emit(self.job_path, False)
        self.assertFalse(card.is_paused)
        self.assertTrue(card._notice.isHidden())

    def test_item_buttons_call_the_controller_and_stop_asks_first(self) -> None:
        """영상 일시중지와 재개는 바로 호출하고, 중지는 확인 창의 답을 따르는지 검증"""
        self._start_running()
        card = self.window._cards[self.job_path]
        card._pause_btn.click()
        self.assertEqual(self.controller.calls, [f"pause_one:{self.job_path}"])
        self.controller.item_pause_changed.emit(self.job_path, True)
        card._pause_btn.click()
        self.assertEqual(self.controller.calls[-1], f"resume_one:{self.job_path}")
        card._stop_btn.click()
        self.assertEqual(self.asked, [ITEM_STOP_CONFIRM_TEXT])
        self.assertNotIn(f"cancel_one:{self.job_path}", self.controller.calls)
        self.answer = True
        card._stop_btn.click()
        self.assertEqual(self.controller.calls[-1], f"cancel_one:{self.job_path}")

    def test_batch_pause_and_stop_controls_follow_the_batch_state(self) -> None:
        """첫 버튼이 일시중지와 재개를 오가고, 현재 영상 후 중지와 전체 중지가 배치 상태에 맞게 호출되는지 검증"""
        self._start_running()
        self.window._start_btn.click()
        self.assertEqual(self.controller.calls[-1], "pause_all")
        self.controller.pause_changed.emit(True)
        self.assertEqual(self.window._start_btn.accessibleName(), "전체 재개")
        self.assertEqual(self.window._start_btn.toolTip(), RESUME_ALL_TIP)
        self.assertEqual(RESUME_ALL_TIP, "전체 재개")
        self.assertTrue(self.window._cards[self.job_path].is_paused)
        self.window._start_btn.click()
        self.assertEqual(self.controller.calls[-1], "resume_all")
        self.controller.pause_changed.emit(False)
        self.window._after_btn.click()
        self.assertEqual(self.controller.calls[-1], "stop_after")
        self.window._stop_all_btn.click()
        self.assertEqual(self.asked[-1], ALL_STOP_CONFIRM_TEXT)
        self.assertNotIn("cancel_all", self.controller.calls)
        self.answer = True
        self.window._stop_all_btn.click()
        self.assertEqual(self.controller.calls[-1], "cancel_all")

    def test_long_pause_link_stops_after_current_and_resumes_all_when_an_item_is_paused(self) -> None:
        """개별 일시중지 중 장시간 안내 링크도 현재 영상 후 중지를 예약하고 멈춘 영상을 전체 재개하는지 검증"""
        self._start_running()
        card = self.window._cards[self.job_path]
        self.controller.item_pause_changed.emit(self.job_path, True)
        card._notice.linkActivated.emit("stop-after")
        self.assertEqual(self.controller.calls, ["stop_after", "resume_all"])

    def test_header_stop_after_button_resumes_all_when_batch_or_item_is_paused(self) -> None:
        """머리글 현재 영상 후 중지 버튼은 전체 또는 개별 일시중지 중에 예약과 전체 재개를 함께 부르고, 멈춘 것이 없으면 예약만 하는지 검증"""
        self._start_running()
        self.window._after_btn.click()
        self.assertEqual(self.controller.calls, ["stop_after"])
        self.controller.pause_changed.emit(True)
        self.window._after_btn.click()
        self.assertEqual(self.controller.calls[-2:], ["stop_after", "resume_all"])
        self.controller.pause_changed.emit(False)
        self.controller.item_pause_changed.emit(self.job_path, True)
        self.window._after_btn.click()
        self.assertEqual(self.controller.calls[-2:], ["stop_after", "resume_all"])

    def test_next_batch_starts_with_the_start_button_back_in_start_state(self) -> None:
        """전체 일시중지 상태로 배치가 끝나면 첫 버튼이 시작 아이콘과 안내로 돌아가고, 다음 배치에도 그대로인지 검증"""
        self._start_running()
        self.controller.pause_changed.emit(True)
        self.controller.batch_finished.emit(object())
        self.assertEqual(self.window._start_btn.toolTip(), START_TIP)
        self.assertEqual(self.window._start_btn.accessibleName(), START_NAME)
        self.window.start_batch(self.jobs, _info())
        self.assertEqual(self.window._start_btn.accessibleName(), "전체 일시중지")
        self.assertEqual(self.window._start_btn.toolTip(), PAUSE_ALL_TIP)
        self.assertEqual(PAUSE_ALL_TIP, "전체 일시중지")

    def test_long_pause_link_resumes_the_whole_batch_when_it_is_paused(self) -> None:
        """전체 일시중지 중 장시간 안내 링크는 현재 영상 후 중지를 예약하고 전체를 재개하는지 검증"""
        self._start_running()
        card = self.window._cards[self.job_path]
        self.controller.pause_changed.emit(True)
        card._notice.linkActivated.emit("stop-after")
        self.assertEqual(self.controller.calls, ["stop_after", "resume_all"])

    def test_batch_pause_disables_item_buttons_until_the_batch_resumes(self) -> None:
        """전체 일시중지 중에는 카드의 일시중지 버튼이 꺼지고 전체 재개 뒤 다시 켜지는지 검증"""
        self._start_running()
        card = self.window._cards[self.job_path]
        self.controller.pause_changed.emit(True)
        self.assertFalse(card._pause_btn.isEnabled())
        card._pause_btn.click()
        self.assertEqual(self.controller.calls, [])
        self.controller.pause_changed.emit(False)
        self.assertTrue(card._pause_btn.isEnabled())

    def test_card_started_during_a_batch_pause_starts_paused_and_locked(self) -> None:
        """전체 일시중지 중에 시작한 영상 카드는 멈춘 상태로 나타나고 개별 버튼이 꺼져 있는지 검증"""
        self.controller.pause_changed.emit(True)
        self._start_running()
        card = self.window._cards[self.job_path]
        self.assertTrue(card.is_paused)
        self.assertFalse(card._pause_btn.isEnabled())

    def test_finished_item_moves_to_results_and_batch_finish_updates_the_header(self) -> None:
        """끝난 항목이 카드에서 빠져 결과 목록에 상태와 함께 나오고, 배치 종료가 머리글을 바꾸는지 검증"""
        self._start_running()
        self.book.apply(self.job_path, EncodeState.DONE)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.DONE))
        self.assertNotIn(self.job_path, self.window._cards)
        self.assertEqual(self.window._results.row_count(), 1)
        self.assertEqual(self.window._results.status_text(0), "완료")
        self.assertEqual(self.window._header.text(), "전체 1/1 처리")
        self.assertEqual(self.window._header.toolTip(), HEADER_RUNNING_TIP)
        self.controller.batch_finished.emit(object())
        self.assertEqual(self.window._header.text(), "인코딩을 마쳤습니다. 완료 1개")
        self.assertEqual(self.window._header.toolTip(), HEADER_FINISHED_TIP)

    def test_finished_batch_freezes_elapsed_time_and_disables_batch_controls(self) -> None:
        """배치가 끝나면 경과 시간이 끝난 시점에 고정되고, 남은 시간과 전체 조작 버튼이 비활성화되는지 검증"""
        self._start_running()
        self.controller.batch_finished.emit(object())
        frozen = self.window._elapsed.text()
        self.assertFalse(self.window._after_btn.isEnabled())
        self.assertFalse(self.window._stop_all_btn.isEnabled())
        self.assertEqual(self.window._remaining.text(), "")
        with mock.patch("src.gui.encode.encode_progress_window.time.monotonic", return_value=1e9):
            self.window._refresh_all()
        self.assertEqual(self.window._elapsed.text(), frozen)
        self.window.start_batch(self.jobs, _info())
        self.assertTrue(self.window._stop_all_btn.isEnabled())

    def test_stopped_batch_says_stopped_and_window_opens_at_initial_size(self) -> None:
        """전체 중지로 끝나면 머리글이 중지 문구가 되고, 창은 폭만 고정한 초기 크기로 열리는지 검증"""
        self.assertEqual(self.window.minimumWidth(), WINDOW_MIN_WIDTH_PX)
        self.assertEqual(self.window.size(), QSize(WINDOW_MIN_WIDTH_PX, WINDOW_INITIAL_HEIGHT_PX))
        self._start_running()
        self.answer = True
        self.window._stop_all_btn.click()
        self.controller.batch_finished.emit(object())
        self.assertEqual(self.window._header.text(), "인코딩을 중지했습니다. 완료 0개")

    def test_large_font_window_is_tall_enough_for_the_card_values(self) -> None:
        """글꼴이 클 때 창 높이가 레이아웃 최소 높이 이상이어서 카드의 수치 칸이 눌리지 않는지 검증"""
        self._use_large_font()
        for path in (self.job_path, *(os.path.join(self.root, name) for name in _EXTRA_NAMES)):
            self.window._add_card(path)
        self.window.show()
        self.addCleanup(self.window.hide)
        _APP.processEvents()
        layout = self.window.layout()
        assert layout is not None
        self.assertGreaterEqual(self.window.height(), layout.totalMinimumSize().height())
        for card in self.window._cards.values():
            for value in card._values:
                self.assertGreaterEqual(value.height(), value.sizeHint().height())
        for _, chip in self.window._tabs._entries:
            self.assertGreaterEqual(chip.width(), chip.minimumSizeHint().width())

    def test_reopened_window_keeps_the_size_the_user_set(self) -> None:
        """숨겼다 다시 여는 창이 사용자가 정한 크기를 유지하는지 검증"""
        self.window.show()
        self.window.resize(520, 700)
        self.window.close()
        self.assertFalse(self.window.isVisible())
        self.window.show()
        self.addCleanup(self.window.hide)
        self.assertTrue(wait_until(lambda: self.window.size() == QSize(520, 700)))
        self.assertEqual(self.window.size(), QSize(520, 700))

    def _use_large_font(self) -> None:
        """테스트 중 앱 글꼴을 키우고 끝나면 원래 글꼴로 되돌림"""
        original = QApplication.font()
        self.addCleanup(QApplication.setFont, original)
        large = QApplication.font()
        large.setPointSizeF(_LARGE_FONT_PT)
        QApplication.setFont(large)

    def test_each_running_item_gets_a_tab_named_by_its_file(self) -> None:
        """진행 중인 영상마다 파일 이름의 탭이 생기고, 끝나면 탭이 사라지는지 검증"""
        self._start_running()
        self.assertEqual(self.window._tabs.chip_count(), 1)
        chip = self.window._tabs._entries[0][1]
        self.assertEqual(chip.toolTip(), f"1. {_NAME}")
        self.book.apply(self.job_path, EncodeState.DONE)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.DONE))
        self.assertEqual(self.window._tabs.chip_count(), 0)
        self.assertTrue(self.window._tabs.isHidden())

    def test_new_batch_clears_the_previous_cards(self) -> None:
        """새 배치를 시작하면 이전 카드가 지워지는지 검증"""
        self._start_running()
        self.window.start_batch(self.jobs, _info())
        self.assertEqual(self.window._cards, {})

    def test_pre_encode_phase_paints_the_card_and_chip_bars_orange(self) -> None:
        """품질 시험 단계 이벤트는 진행 카드와 그 칩의 진행 막대를 주황으로, 본 인코딩은 기본 채움색으로 되돌림"""
        self.window.apply_theme(DARK_PALETTE)
        self._start_running()
        card = self.window._cards[self.job_path]
        chip = self.window._tabs._entries[0][1]
        self.controller.event_received.emit(
            EncodeEvent(
                EVENT_PHASE,
                1,
                self.job_path,
                phase=TuningPhase(stage=PHASE_SAMPLING, sample_pass=1, sample_total=2, segment_done=1, segment_total=5),
            )
        )
        self.assertIn(DARK_PALETTE.accent_orange, card._bar.styleSheet())
        self.assertIn(DARK_PALETTE.accent_orange, chip._bar.styleSheet())
        self.controller.event_received.emit(
            EncodeEvent(EVENT_PHASE, 1, self.job_path, phase=TuningPhase(stage=PHASE_MAIN, baseline_quality=22.0))
        )
        self.assertIn(DARK_PALETTE.progress_fill, card._bar.styleSheet())
        self.assertIn(DARK_PALETTE.progress_fill, chip._bar.styleSheet())

    def test_finished_batch_switches_to_the_summary_tab_and_drops_the_current_speed(self) -> None:
        """배치가 끝나면 요약 탭으로 자동 전환하고, 전체 속도 칸은 현재 속도 없이 평균만 씀"""
        self._start_running()
        self.window._view_switch.setCurrentIndex(1)
        self.controller.batch_finished.emit(object())
        self.assertEqual(self.window._view_switch.currentIndex(), 0)
        self.assertNotIn("현재", self.window._totals.speed_text())
        self.assertTrue(self.window._totals.speed_text().startswith("평균 "))

    def test_top_collapse_toggle_hides_the_timing_row_and_switches_the_icon(self) -> None:
        """상단 접기 버튼은 시간 줄과 전체 막대를 숨기고 진행률만 남기며, 다시 누르면 되돌림"""
        self._start_running()
        self.assertFalse(self.window._elapsed.isHidden())
        self.window._collapse_btn.click()
        self.assertTrue(self.window._elapsed.isHidden())
        self.assertTrue(self.window._remaining.isHidden())
        self.assertTrue(self.window._overall_bar.isHidden())
        self.assertFalse(self.window._percent.isHidden())
        self.assertEqual(self.window._collapse_btn.accessibleName(), EXPAND_NAME)
        self.window._collapse_btn.click()
        self.assertFalse(self.window._elapsed.isHidden())
        self.assertTrue(self.window._percent.isHidden())
        self.assertEqual(self.window._collapse_btn.accessibleName(), COLLAPSE_NAME)

    def test_collapse_toggle_keeps_the_timing_row_hidden_before_a_batch_starts(self) -> None:
        """시작 전에는 접기 버튼이 꺼져 있고, 상태를 바꿔도 숨긴 시간 줄이 나타나지 않음"""
        window = self._fresh_window()
        window.set_plan(_plan(self.job_path))
        self.assertFalse(window._collapse_btn.isEnabled())
        window._toggle_top_collapsed()
        self.assertTrue(window._elapsed.isHidden())
        self.assertTrue(window._overall_bar.isHidden())
        self.assertTrue(window._percent.isHidden())

    def test_totals_panel_stays_inside_the_progress_tab(self) -> None:
        """합계 칸은 진행 탭 안쪽에 있어 요약이나 결과 탭에서는 보이지 않음"""
        progress_page = self.window._pages.widget(1)
        assert progress_page is not None
        self.assertIs(self.window._totals.parentWidget(), progress_page)
        self.window._view_switch.setCurrentIndex(0)
        self.assertFalse(self.window._totals.isVisible())

    def test_running_card_heights_do_not_change_when_the_window_grows(self) -> None:
        """영상 하나가 돌 때와 둘이 함께 돌 때 모두, 창 높이를 늘려도 카드와 합계 칸 높이는 그대로임"""
        self._start_running()
        self.assertEqual(self._card_heights_on_resize(), 1)
        self._start_two_running()
        self.assertEqual(self._card_heights_on_resize(), 2)

    def _start_two_running(self) -> None:
        """영상 두 개를 함께 실행해 카드 두 개가 있는 상태로 만듦"""
        names = _EXTRA_NAMES
        for name in names:
            with open(os.path.join(self.root, name), "wb") as handle:
                handle.write(b"source")
        jobs = jobs_from_evaluations([make_eval(video=make_video(filename=name)) for name in names], self.root)
        self.jobs = {job.source_path: job for job in jobs}
        self.book.start(list(self.jobs))
        self.window.start_batch(self.jobs, BatchInfo(total=2, single_panel=False, encoder_label="HEVC NVENC"))
        for path in self.jobs:
            self.book.apply(path, EncodeState.RUNNING)
            self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, path, state=EncodeState.RUNNING))

    def _card_heights_on_resize(self) -> int:
        """창 높이 700과 1100에서 카드와 합계 칸 높이가 같은지 확인하고 카드 수를 돌려줌"""
        self.window.show()
        self.addCleanup(self.window.hide)
        self.window.resize(WINDOW_MIN_WIDTH_PX, _TALL_HEIGHT_PX)
        self.assertTrue(wait_until(lambda: self.window._totals.height() > 0))
        short = (self.window._totals.height(), *[card.height() for card in self.window._cards.values()])
        self.window.resize(WINDOW_MIN_WIDTH_PX, _TALLER_HEIGHT_PX)
        self.assertTrue(wait_until(lambda: self.window.height() >= _TALLER_HEIGHT_PX))
        tall = (self.window._totals.height(), *[card.height() for card in self.window._cards.values()])
        self.assertEqual(short, tall)
        for card in self.window._cards.values():
            self.assertLessEqual(card.height(), card.sizeHint().height() + _CARD_FRAME_ALLOWANCE_PX)
        self.assertLess(
            self.window._totals.geometry().top(), self.window._tabs.geometry().top()
        )
        return len(self.window._cards)

    def test_ask_stop_is_false_when_the_dialog_is_closed_without_a_choice(self) -> None:
        """확인 창을 선택 없이 닫으면 중지로 보지 않는지 검증"""
        with mock.patch.object(QMessageBox, "exec", return_value=0):
            self.assertFalse(ask_stop(self.window, ITEM_STOP_CONFIRM_TEXT))

    def test_ask_replace_defaults_to_cancel(self) -> None:
        """원본 교체 재확인은 기본 선택이 취소이고, 예를 고르면 참인지 검증"""
        with mock.patch.object(
            window_module.QMessageBox, "question", return_value=QMessageBox.StandardButton.No
        ) as question:
            self.assertFalse(ask_replace(self.window, "바꿀까요?"))
        self.assertEqual(question.call_args.args[4], QMessageBox.StandardButton.No)
        with mock.patch.object(
            window_module.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
        ):
            self.assertTrue(ask_replace(self.window, "바꿀까요?"))

    def _banner_button(self, accessible_name: str) -> QPushButton:
        buttons = [b for b in self.window._banner.findChildren(QPushButton) if b.accessibleName() == accessible_name]
        self.assertEqual(len(buttons), 1)
        return buttons[0]

    def test_close_pending_banner_shows_and_cancel_button_requests_the_cancel(self) -> None:
        """종료 예약 배너가 예약 상태에 따라 보이고, 종료 예약 취소 버튼이 취소 신호를 보내는지 검증"""
        received: list[bool] = []
        self.window.close_cancel_requested.connect(lambda: received.append(True))
        self.assertTrue(self.window._banner.isHidden())
        self.window.set_close_pending(True)
        self.assertFalse(self.window._banner.isHidden())
        self._banner_button("종료 예약 취소").click()
        self.assertEqual(received, [True])
        self.window.set_close_pending(False)
        self.assertTrue(self.window._banner.isHidden())

    def test_banner_stop_now_button_confirms_then_cancels_the_batch(self) -> None:
        """배너의 즉시 중지로 전환은 확인 창을 거친 뒤 전체 중지를 부르는지 검증"""
        self._start_running()
        self.window.set_close_pending(True)
        self._banner_button("즉시 중지로 전환").click()
        self.assertEqual(self.asked[-1], ALL_STOP_CONFIRM_TEXT)
        self.assertNotIn("cancel_all", self.controller.calls)
        self.answer = True
        self._banner_button("즉시 중지로 전환").click()
        self.assertEqual(self.controller.calls[-1], "cancel_all")

    def test_cancelled_stop_after_lets_the_finished_header_read_completed(self) -> None:
        """현재 영상 후 중지 예약을 취소한 뒤 배치가 끝나면 끝난 머리글이 마쳤습니다 문구인지 검증"""
        self._start_running()
        self.window._after_btn.click()
        self.window.clear_stop_after_request()
        self.controller.batch_finished.emit(object())
        self.assertEqual(self.window._header.text(), "인코딩을 마쳤습니다. 완료 0개")

    def test_close_hides_the_window_and_keeps_the_batch_running(self) -> None:
        """닫기 버튼 동작은 창을 숨기기만 하고 컨트롤러 중지를 부르지 않는지 검증"""
        self.window.show()
        self.window.close()
        self.assertTrue(self.window.isHidden())
        self.assertEqual(self.controller.calls, [])


    def test_single_panel_hides_the_tab_bar_and_multi_panel_keeps_it(self) -> None:
        """동시 실행이 1개면 탭 막대를 숨기고, 여러 개면 탭 막대를 보이는 설정으로 두는지 검증"""
        chip_row = self.window._tabs._chip_host
        self.window.start_batch(self.jobs, _info(single_panel=True))
        self.assertTrue(chip_row.isHidden())
        self.window.start_batch(self.jobs, _info(single_panel=False))
        self.assertFalse(chip_row.isHidden())

    def test_missing_position_shows_no_value_and_the_frame_based_reason(self) -> None:
        """진행 위치가 없는 영상은 진행 위치를 정보 없음으로 두고, 막대 툴팁에 프레임 기준 사유를 보이는지 검증"""
        self._start_running()
        card = self.window._cards[self.job_path]
        sample = ProgressSample(
            frame=900,
            fps=None,
            quality=22.0,
            bitrate_kbps=None,
            total_size_bytes=None,
            out_time_sec=None,
            speed=None,
            finished=False,
        )
        self.controller.event_received.emit(EncodeEvent(EVENT_PROGRESS, 1, self.job_path, sample=sample))
        self.assertEqual(card._values[0].text(), "정보 없음")
        self.assertEqual(card._bar.toolTip(), NO_POSITION_TIP)
        self.assertEqual(card._values[2].text(), "900")

    def test_speed_summary_follows_running_items_and_saved_totals_follow_results(self) -> None:
        """전체 속도는 진행 중 영상의 배속을, 완료분 절약은 결과 행의 실제 크기 차이를 보여 주는지 검증"""
        self._start_running()
        self.controller.event_received.emit(
            EncodeEvent(
                EVENT_PROGRESS,
                1,
                self.job_path,
                sample=_sample(out_time=30.0, speed=1.25),
                instant_kbps=2100.0,
                elapsed_sec=24.0,
            )
        )
        self.window._refresh_all()
        self.assertTrue(self.window._totals.speed_text().startswith("현재 1.25배, 평균 "))
        self.assertEqual(self.window._totals.saving_text(), "실제 정보 없음, 예상 정보 없음")
        self.book.apply(self.job_path, EncodeState.DONE)
        self.window.set_result(
            ResultRow(
                source_path=self.job_path,
                output_path=os.path.join(self.root, "_인코딩결과", _NAME),
                source_bytes=100 * 1024 * 1024,
                output_bytes=40 * 1024 * 1024,
                expected_delta_mb=None,
            )
        )
        self.assertEqual(self.window._totals.saving_text(), "실제 60.0 MB, 예상 정보 없음")
        self.assertEqual(self.window._results.name_text(0), _NAME)
        result_item = self.window._results._list.item(0)
        assert result_item is not None
        result_widget = self.window._results._list.itemWidget(result_item)
        assert result_widget is not None
        self.assertEqual(result_widget.toolTip(), f"결과: {os.path.join('_인코딩결과', _NAME)}")
        self.assertIn("→", self.window._results.size_text(0))

    def test_result_row_actions_forward_retry_and_forfeit_for_the_source(self) -> None:
        """교체 대기 행의 재시도, 그대로 교체, 교체 포기 신호는 원본 경로와 함께 미디어 조정자로 전달됨"""
        self.window._results.retry_requested.emit(self.job_path)
        self.window._results.replace_requested.emit(self.job_path)
        self.window._results.forfeit_requested.emit(self.job_path)
        self.assertEqual(self.media.retried, [self.job_path])
        self.assertEqual(self.media.replaced, [self.job_path])
        self.assertEqual(self.media.forfeited, [self.job_path])

    def test_open_and_preview_use_the_result_file_once_the_item_is_done(self) -> None:
        """완료된 항목의 더블클릭과 스페이스바는 결과 파일을 열고, 진행 중 항목은 원본을 씀"""
        output = os.path.join(self._tmp.name, "out.mp4")
        self.book.apply(self.job_path, EncodeState.RUNNING)
        self.window._results.activated.emit(self.job_path)
        self.assertEqual(self.media.opened, [self.job_path])
        self.book.apply(self.job_path, EncodeState.DONE)
        self.window.set_result(ResultRow(self.job_path, output, 2000, 800, None))
        self.window._results.activated.emit(self.job_path)
        self.window._results.preview_requested.emit(self.job_path)
        self.assertEqual(self.media.opened, [self.job_path, output])
        self.assertEqual(self.media.previewed, [output])

    def test_leftover_rows_reveal_their_part_on_double_click_and_space_instead_of_the_source(self) -> None:
        """임시 파일이 남은 행(교체 대기, 임시 파일 실패)은 더블클릭과 스페이스 모두 임시 파일 위치 선택으로 넘어가고, 원본은 열지 않음"""
        self.media.leftovers.add(self.job_path)
        self.window._results.activated.emit(self.job_path)
        self.window._results.preview_requested.emit(self.job_path)
        self.assertEqual(self.media.revealed, [self.job_path, self.job_path])
        self.assertEqual(self.media.opened, [])
        self.assertEqual(self.media.previewed, [])

    def test_result_row_reveal_and_trash_actions_reach_the_media(self) -> None:
        """결과 행의 위치 열기 신호는 임시 파일 위치 선택으로, 휴지통 신호는 같은 자리 임시 파일 정리로 넘어감"""
        self.media.leftovers.add(self.job_path)
        self.window._results.reveal_requested.emit(self.job_path)
        self.window._results.trash_requested.emit(self.job_path)
        self.assertEqual(self.media.revealed, [self.job_path])
        self.assertEqual(self.media.trashed, [self.job_path])

    def test_result_row_compare_action_reaches_the_media(self) -> None:
        """결과 행의 전후 비교 신호는 원본 경로와 함께 미디어 조정자로 전달됨"""
        self.window._results.compare_requested.emit(self.job_path)
        self.assertEqual(self.media.compared, [self.job_path])

    def test_shift_space_on_a_result_row_opens_the_compare_window(self) -> None:
        """결과 목록에서 Shift+Space를 누르면 선택한 행의 원본으로 전후 비교를 요청하는지 검증"""
        self.book.apply(self.job_path, EncodeState.DONE)
        self.window.refresh_rows()
        self.window._view_switch.setCurrentIndex(2)
        self.window._results._list.setCurrentRow(0)
        QApplication.sendEvent(
            self.window._results._list,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier),
        )
        self.assertEqual(self.media.compared, [self.job_path])
        self.assertEqual(self.media.previewed, [])
        release_modifier_keys()

    def test_ctrl_b_on_a_result_row_does_nothing_by_default(self) -> None:
        """기본 단축키가 Shift+Space로 돌아온 뒤 Ctrl+B는 비교를 요청하지 않는지 검증"""
        self.book.apply(self.job_path, EncodeState.DONE)
        self.window.refresh_rows()
        self.window._view_switch.setCurrentIndex(2)
        self.window._results._list.setCurrentRow(0)
        QApplication.sendEvent(
            self.window._results._list,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier),
        )
        self.assertEqual(self.media.compared, [])
        self.assertEqual(self.media.previewed, [])
        release_modifier_keys()

    def test_shift_space_on_the_progress_card_opens_the_compare_window(self) -> None:
        """진행 카드가 보이는 상태에서 Shift+Space를 누르면 그 영상의 전후 비교를 요청하는지 검증"""
        self._start_running()
        self.window._view_switch.setCurrentIndex(1)
        QApplication.sendEvent(
            self.window,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier),
        )
        self.assertEqual(self.media.compared, [self.job_path])
        release_modifier_keys()

    def test_custom_compare_shortcut_replaces_the_default(self) -> None:
        """전후 비교 전환 키를 바꾸면 진행 창도 그 키만 받고 Shift+Space는 무시하는지 검증"""
        window = EncodeProgressWindow(
            cast("EncodeController", self.controller),
            self.book,
            self.media,
            None,
            confirm=self._confirm,
            get_shortcuts=lambda: {"classify.compare_selected": "F5"},
        )
        self.addCleanup(window.deleteLater)
        window.start_batch(self.jobs, _info())
        self.book.apply(self.job_path, EncodeState.RUNNING)
        self.controller.event_received.emit(EncodeEvent(EVENT_STATE, 1, self.job_path, state=EncodeState.RUNNING))
        window._view_switch.setCurrentIndex(1)
        QApplication.sendEvent(
            window,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier),
        )
        release_modifier_keys()
        self.assertEqual(self.media.compared, [])
        QApplication.sendEvent(
            window, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F5, Qt.KeyboardModifier.NoModifier)
        )
        self.assertEqual(self.media.compared, [self.job_path])

    def test_refresh_rows_updates_the_result_list_without_an_event(self) -> None:
        """조정자가 기록을 다시 읽은 뒤 refresh_rows를 부르면 교체 대기 행이 나타남"""
        self.book.apply(self.job_path, EncodeState.REPLACE_PENDING, "교체 실패")
        self.window.refresh_rows()
        self.assertEqual(self.window._results.row_count(), 1)
        self.assertEqual(len(self.window._results.action_buttons(0)), 5)

    def test_empty_progress_event_keeps_previous_last_position(self) -> None:
        """진행 위치와 프레임이 모두 없는 이벤트는 이전 도달 위치를 0으로 덮지 않고, 처음 받으면 0으로 둠

        - 평균 배속은 도달 위치를 경과 시간으로 나눈 값이라 위치가 0으로 돌아가면 정보 없음이 됨
        """
        self._start_running()
        empty = ProgressSample(
            frame=None,
            fps=None,
            quality=None,
            bitrate_kbps=None,
            total_size_bytes=None,
            out_time_sec=None,
            speed=None,
            finished=False,
        )
        with mock.patch.object(self.window, "_now", return_value=10.0):
            self.controller.event_received.emit(
                EncodeEvent(EVENT_PROGRESS, 1, self.job_path, sample=empty, elapsed_sec=10.0)
            )
            self.window._refresh_all()
        self.assertTrue(self.window._totals.speed_text().endswith("평균 정보 없음"))

        with mock.patch.object(self.window, "_now", return_value=20.0):
            self.controller.event_received.emit(
                EncodeEvent(
                    EVENT_PROGRESS, 1, self.job_path, sample=_sample(out_time=30.0, speed=1.0), elapsed_sec=20.0
                )
            )
            self.window._refresh_all()
        self.assertTrue(self.window._totals.speed_text().endswith("평균 1.50배"))

        with mock.patch.object(self.window, "_now", return_value=30.0):
            self.controller.event_received.emit(
                EncodeEvent(EVENT_PROGRESS, 1, self.job_path, sample=empty, elapsed_sec=30.0)
            )
            self.window._refresh_all()
        self.assertTrue(self.window._totals.speed_text().endswith("평균 1.00배"))

    def test_result_row_widgets_all_have_parent_and_same_window(self) -> None:
        """결과 목록 행 위젯과 그 하위 위젯이 모두 명시적 부모와 진행 창 최상위 창을 가지는지 검증"""
        self.book.apply(self.job_path, EncodeState.REPLACE_PENDING, "교체 실패")
        self.window.refresh_rows()
        item = self.window._results._list.item(0)
        assert item is not None
        row_widget = self.window._results._list.itemWidget(item)
        assert row_widget is not None
        self.assertIsNotNone(row_widget.parentWidget())
        self.assertIs(row_widget.window(), self.window.window())
        for child in row_widget.findChildren(QWidget):
            self.assertIsNotNone(child.parentWidget())
            self.assertIs(child.window(), self.window.window())


    def test_set_plan_fills_the_summary_and_pending_and_switches_to_the_summary_tab(self) -> None:
        """계획을 받으면 요약 탭, 대기열, 브리핑 카드가 채워지고 첫 버튼이 시작 상태인지 검증"""
        self.window.set_plan(_plan(self.job_path))
        self.assertEqual(self.window._view_switch.currentIndex(), 0)
        self.assertEqual(self.window._pending.count(), 1)
        self.assertEqual(self.window._pending.names(), [_NAME])
        self.assertFalse(self.window._summary.brief.isHidden())
        self.assertEqual(self.window._summary.target_text, "1개")
        self.assertEqual(self.window._start_btn.accessibleName(), START_NAME)
        self.window._view_switch.setCurrentIndex(2)
        self.window.show_summary()
        self.assertEqual(self.window._view_switch.currentIndex(), 0)

    def test_start_button_passes_the_excluded_paths(self) -> None:
        """시작 버튼이 체크를 해제한 경로를 그대로 넘기고, 시작 판단과 원본 교체 확인은 조정자가 맡음"""
        received: list[frozenset[str]] = []
        extra = os.path.join(self.root, "b.mp4")
        open(extra, "wb").close()
        window = EncodeProgressWindow(
            cast("EncodeController", self.controller),
            self.book,
            self.media,
            None,
            confirm=self._confirm,
            start_requested=received.append,
        )
        self.addCleanup(window.deleteLater)
        window.set_plan(_plan(self.job_path, result_policy=RESULT_POLICY_REPLACE, extra_path=extra))
        pending_list = window._pending.findChild(QListWidget, "EncodePendingList")
        assert pending_list is not None
        pending_item = pending_list.item(0)
        assert pending_item is not None
        pending_item.setCheckState(Qt.CheckState.Unchecked)
        window._start_btn.click()
        self.assertEqual(received, [frozenset({self.job_path})])
        self.assertEqual(self.asked, [])

    def test_confirm_replace_uses_the_given_count(self) -> None:
        """원본 교체 재확인은 조정자가 넘긴 포함 대상 수로 문구를 만들고 기본 선택은 취소"""
        window = EncodeProgressWindow(
            cast("EncodeController", self.controller),
            self.book,
            self.media,
            None,
            confirm=self._confirm,
            replace_confirm=self._confirm,
        )
        self.addCleanup(window.deleteLater)
        self.answer = False
        self.assertFalse(window.confirm_replace(2))
        self.answer = True
        self.assertTrue(window.confirm_replace(2))
        question = "원본 2개를 결과 파일로 바꿉니다. 원본은 보관되지 않으며 되돌릴 수 없습니다. 그래도 시작하시겠습니까?"
        self.assertEqual(self.asked, [question, question])

    def test_confirm_separate_overwrite_uses_the_given_count(self) -> None:
        """별도 폴더 덮어쓰기 재확인은 대상 수로 문구를 만들고 교체가 되돌릴 수 없음을 알림"""
        window = EncodeProgressWindow(
            cast("EncodeController", self.controller),
            self.book,
            self.media,
            None,
            confirm=self._confirm,
            replace_confirm=self._confirm,
        )
        self.addCleanup(window.deleteLater)
        self.answer = False
        self.assertFalse(window.confirm_separate_overwrite(3))
        self.answer = True
        self.assertTrue(window.confirm_separate_overwrite(3))
        question = OVERWRITE_CONFIRM_TEMPLATE.format(count=3)
        self.assertIn("되돌릴 수 없", question)
        self.assertIn("원본 데이터는 원본 보관 폴더를 포함해 변경되지 않습니다", question)
        self.assertEqual(self.asked, [question, question])

    def test_set_resumed_hides_the_brief_and_keeps_the_live_summary(self) -> None:
        """이어서 시작한 배치는 브리핑을 숨기고 상태 칩과 성적만 보여 주는지 검증"""
        self.window.set_plan(_plan(self.job_path))
        self.window.set_resumed()
        self.assertTrue(self.window._summary.brief.isHidden())
        self.assertEqual(self.window._pending.count(), 0)
        self.assertTrue(self.window._summary.status_host.isHidden())

    def test_plan_mode_shows_the_waiting_header_and_hides_progress_values(self) -> None:
        """시작 전에는 시작 대기 머리글만 쓰고 경과, 남은 시간, 막대, 전체 칸을 숨기며 타이머를 멈춤"""
        window = self._fresh_window()
        window.set_plan(_plan(self.job_path))
        self.assertEqual(window._header.text(), "시작 대기 (1개)")
        self.assertEqual(window._header.toolTip(), HEADER_WAITING_TIP)
        for widget in (window._elapsed, window._remaining, window._overall_bar, window._totals):
            self.assertTrue(widget.isHidden())
        self.assertFalse(window._timer.isActive())
        self.assertEqual(window._elapsed.text(), "")
        self.assertEqual(window._remaining.text(), "")
        self.assertEqual(window._totals.speed_text(), "")
        self.assertFalse(window._summary.brief.isHidden())
        window.start_batch(self.jobs, _info())
        self.assertEqual(window._header.text(), "전체 0/1 처리")
        self.assertEqual(window._header.toolTip(), HEADER_RUNNING_TIP)
        self.assertFalse(window._overall_bar.isHidden())
        self.assertFalse(window._totals.isHidden())
        self.assertTrue(window._timer.isActive())

    def test_plan_mode_after_a_finished_batch_keeps_the_new_brief(self) -> None:
        """배치를 마친 뒤 새 계획을 받아도 진행 상태 갱신이 새 브리핑을 덮어쓰지 않음"""
        self._start_running()
        self.controller.batch_finished.emit(object())
        self.assertFalse(self.window._summary.result.isHidden())
        self.window.set_plan(_plan(self.job_path))
        self.window._refresh_all()
        self.assertFalse(self.window._summary.brief.isHidden())
        self.assertTrue(self.window._summary.status_host.isHidden())
        self.assertTrue(self.window._summary.live_saving.isHidden())
        self.assertTrue(self.window._summary.result.isHidden())
        self.assertEqual(self.window._header.text(), "시작 대기 (1개)")

    def test_idle_notice_hides_while_the_pending_queue_has_rows(self) -> None:
        """시작 전 대기열에 행이 있으면 진행 탭의 빈 상태 안내를 숨김"""
        window = self._fresh_window()
        self.assertFalse(window._idle.isHidden())
        window.set_plan(_plan(self.job_path))
        self.assertTrue(window._idle.isHidden())
        window.start_batch(self.jobs, _info())
        self.assertFalse(window._idle.isHidden())

    def test_start_button_is_disabled_when_every_pending_row_is_unchecked(self) -> None:
        """대기열 체크를 모두 풀면 시작 버튼을 비활성으로 두고 사유 툴팁을 보여 줌"""
        window = self._fresh_window()
        window.set_plan(_plan(self.job_path))
        self.assertTrue(window._start_btn.isEnabled())
        self.assertEqual(window._start_btn.toolTip(), START_TIP)
        item = self._pending_item(window)
        item.setCheckState(Qt.CheckState.Unchecked)
        self.assertFalse(window._start_btn.isEnabled())
        self.assertEqual(window._start_btn.toolTip(), "인코딩할 영상이 선택되지 않았습니다.")
        self.assertEqual(window._header.text(), "시작 대기 (0개)")
        item.setCheckState(Qt.CheckState.Checked)
        self.assertTrue(window._start_btn.isEnabled())
        self.assertEqual(window._header.text(), "시작 대기 (1개)")

    def test_set_start_available_blocks_the_start_button(self) -> None:
        """완료 뒤 새 대상이 없다고 알리면 시작 버튼을 비활성으로 바꿈"""
        window = self._fresh_window()
        window.set_start_available(False)
        self.assertFalse(window._start_btn.isEnabled())
        window.set_start_available(True)
        self.assertTrue(window._start_btn.isEnabled())
        self.assertEqual(window._start_btn.toolTip(), START_TIP)

    def test_plan_exclusion_updates_the_whole_brief(self) -> None:
        """체크를 풀면 대상 수, 예상 용량, 예상 순 절약, 교체 경고, 변환 트리가 포함 대상 기준으로 줄어듦"""
        extra = os.path.join(self.root, "b.mp4")
        open(extra, "wb").close()
        window = self._fresh_window()
        plan = _plan(self.job_path, result_policy=RESULT_POLICY_REPLACE, extra_path=extra)
        window.set_plan(plan)
        self.assertEqual(window._summary.target_text, "2개")
        self._pending_item(window, 1).setCheckState(Qt.CheckState.Unchecked)
        included = plan.evaluations[0]
        expected = brief_values(
            [included],
            baseline_quality=plan.baseline_quality,
            encoder_label=plan.target_codec_label,
            result_policy_label="원본 교체",
        )
        self.assertEqual(window._summary.target_text, "1/2개")
        self.assertEqual(
            window._summary.brief.target_line.text(), target_line("1/2개", expected.size_change)
        )
        self.assertEqual(window._summary.brief.net_value.text(), expected.net_saved)
        self.assertEqual(window._summary.brief.encoder_line.text(), expected.encoder)
        self.assertEqual(
            window._summary.lbl_warning.text(),
            "원본 1개가 결과 파일로 바뀝니다. 원본은 보관되지 않아 되돌릴 수 없습니다.",
        )
        summary_plan = window._summary._plan
        assert summary_plan is not None
        self.assertEqual(summary_plan.evaluations, (included,))
        self.assertEqual(summary_plan.summary.total_count, 1)

    def test_pending_rows_show_relative_paths_and_detailed_tooltips(self) -> None:
        """시작 전 대기열 행은 상대 경로 이름과 표 행 상세 툴팁, 체크 해제 안내를 씀"""
        ev = make_eval(video=make_video(filename=os.path.join("sub", "a.mp4")))
        path = resolve_source_filepath(self.root, ev.video.filename)
        plan = EncodeStartPlan(
            evaluations=(ev,),
            paths=(path,),
            summary=summarize_encode_impact([ev], CONTAINER_POLICY_KEEP, "h264"),
            settings=EncodeSettings.from_config(ClassifierConfig()),
            root_dir=self.root,
            target_codec_label="HEVC NVENC",
            baseline_quality=22.0,
        )
        window = self._fresh_window()
        window.set_plan(plan)
        self.assertEqual(window._pending.names(), [os.path.join("sub", "a.mp4")])
        tooltip = self._pending_item(window).toolTip()
        self.assertIn("파일명:", tooltip)
        self.assertIn("체크를 해제하면 이번 배치에서 제외합니다.", tooltip)

    def test_compare_current_on_the_selected_pending_row_opens_the_compare_window(self) -> None:
        """시작 전 진행 탭에서 선택한 대기열 영상은 전후 비교 전환으로 전후 비교를 엶"""
        window = self._fresh_window()
        window.set_plan(_plan(self.job_path))
        pending_list = window._pending.findChild(QListWidget, "EncodePendingList")
        assert pending_list is not None
        pending_list.setCurrentRow(0)
        window._view_switch.setCurrentIndex(1)
        window._compare_current()
        self.assertEqual(self.media.compared, [self.job_path])

    def test_theme_redraws_the_capsule_icons_with_the_palette(self) -> None:
        """테마를 바꾸면 캡슐의 전체 중지와 현재 영상 후 중지 아이콘도 새 팔레트 색으로 다시 그림"""
        with mock.patch.object(window_module, "set_button_icon") as set_icon:
            self.window.apply_theme(LIGHT_PALETTE)
        colors = {call.args[1]: call.kwargs.get("color") for call in set_icon.call_args_list}
        self.assertEqual(colors["square"], LIGHT_PALETTE.text_primary)
        self.assertEqual(colors["ban"], LIGHT_PALETTE.text_primary)

    def test_summary_results_button_and_status_chip_move_to_the_result_tab(self) -> None:
        """요약 탭의 주의 안내 버튼과 끝난 상태 칩이 결과 탭과 필터로 이동하는지 검증"""
        self.window.set_plan(_plan(self.job_path))
        self.book.apply(self.job_path, EncodeState.FAILED, "사유")
        self.window.refresh_rows()
        self.window._view_switch.setCurrentIndex(0)
        self.window._summary.btn_attention.click()
        self.assertEqual(self.window._view_switch.currentIndex(), 2)
        self.window._view_switch.setCurrentIndex(0)
        self.window._show_status("실패")
        self.assertEqual(self.window._view_switch.currentIndex(), 2)
        self.assertEqual(self.window._results.visible_rows(), [0])
        self.window._view_switch.setCurrentIndex(0)
        self.window._show_status("대기")
        self.assertEqual(self.window._view_switch.currentIndex(), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""인코딩 진행 창: 영상별 카드(또는 단일 패널), 실시간 비트레이트, 전체 조작, 전체 속도와 결과 목록

- 비모달 창이며 닫기는 숨김. 배치는 계속 돌고, 하단 요약 칸으로 다시 연다
- 화면 스레드에서만 쓴다. 이벤트와 일시중지 신호는 컨트롤러가 화면 스레드로 보낸다
- 중지 확인 문구는 계획서 승인 문구를 그대로 쓴다(개별 중지와 전체 중지 두 종류)
"""

import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QKeyEvent
from PyQt6.QtWidgets import (
    QMessageBox,
    QWidget,
)

from src.core.encode.encode_batch_book import (
    ENCODED_STATES,
    STATUS_BY_STATE,
    STATUS_PENDING,
    STATUS_RUNNING,
    EncodeBatchBook,
)
from src.core.encode.encode_discard_detail import DiscardReasons
from src.core.encode.encode_impact import restrict_summary
from src.core.encode.encode_progress import PausableClock, ProgressSample
from src.core.encode.encode_progress_estimate import (
    RateWindow,
    RemainingEstimate,
    RemainingEstimator,
    VideoWork,
    estimate_ready,
    monotonic_position,
    remaining_by_rate,
    remaining_text,
    work_fraction,
    work_plan_by_path,
)
from src.core.encode.encode_progress_run import RunScope
from src.core.encode.encode_progress_values import (
    DiscardRow,
    ResultRow,
    batch_speed_values,
    display_fraction,
    original_kbps,
    reached_position_sec,
    result_lines,
    saved_summary_text,
    saved_totals,
    speed_summary_text,
)
from src.core.encode.encode_progress_view import clock_text
from src.core.encode.encode_state import EncodeState
from src.core.encode.encode_summary import attention_box
from src.core.quality_target import TUNE_TIME_BUDGET_SEC
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.gui.dialogs.encode_confirm_dialogs import ask_stop
from src.gui.dialogs.encode_pending_list import PENDING_TIP, PendingRow
from src.gui.dialogs.encode_progress_card import (
    NO_POSITION_TIP,
    PROGRESS_STEPS,
    JobCard,
    apply_card_phase,
    card_fields,
)
from src.gui.dialogs.encode_progress_layout import (
    PAUSE_ALL_TIP,
    PROGRESS_TAB_INDEX,
    RESULT_TAB_INDEX,
    RESULT_TAB_TEMPLATE,
    RESUME_ALL_TIP,
    SHOW_IN_TABLE_ICON,
    START_NAME,
    START_TIP,
    SUMMARY_TAB_INDEX,
    EncodeSummaryView,
    ProgressActions,
    ProgressController,
    ProgressMedia,
    ProgressWidgets,
    build_progress_widgets,
    build_progress_window_qss,
    set_collapse_look,
    set_top_area_collapsed,
)
from src.gui.dialogs.encode_progress_panels import finished_speed_text
from src.gui.dialogs.encode_summary_view import EncodeStartPlan
from src.gui.dialogs.frame_compare_shortcuts import compare_shortcut_pressed
from src.gui.styles.icons import get_active_palette, set_button_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.styles.stylesheet import set_state_property
from src.gui.table.table_tooltips import format_row_tooltip
from src.gui.theme import ThemeAwareMixin
from src.service.encode.encode_events import (
    EVENT_LONG_PAUSE,
    EVENT_PHASE,
    EVENT_PROGRESS,
    EVENT_STATE,
    PHASE_MAIN,
    EncodeEvent,
    TuningPhase,
)
from src.service.encode.encode_job import EncodeJob
from src.service.encode.encode_reasons import (
    EARLY_STOP_REASON,
    LARGER_THAN_SOURCE,
    PART_LEFT,
    SAMPLE_PREDICT_REASON,
)
from src.service.encode.encode_trace import RemainingTrace

REFRESH_INTERVAL_MS: int = 1000
WINDOW_MIN_WIDTH_PX: int = 460
WINDOW_INITIAL_HEIGHT_PX: int = 560
WINDOW_TITLE: str = "인코딩"

ITEM_STOP_CONFIRM_TEXT: str = "이 영상을 중지할까요? 처음부터 다시 시작해야 하며, 원본 파일은 바뀌지 않습니다."
ALL_STOP_CONFIRM_TEXT: str = "인코딩을 중지할까요? 진행 중인 영상은 처음부터 다시 시작해야 합니다. 원본 파일은 바뀌지 않습니다."
REPLACE_CONFIRM_TEMPLATE: str = (
    "원본 {count}개를 결과 파일로 바꿉니다. 원본은 보관되지 않으며 되돌릴 수 없습니다. 그래도 시작하시겠습니까?"
)
OVERWRITE_CONFIRM_TEMPLATE: str = (
    "별도 출력 폴더에 같은 이름의 기존 결과 파일이 있으면 인코딩을 마치고 검사를 통과한 뒤 그 파일을 "
    "교체합니다. 교체된 결과 파일은 되돌릴 수 없으며, 원본과 원본 보관 폴더는 바뀌지 않습니다. "
    "대상 {count}개로 시작하시겠습니까?"
)
FINISHED_HEADER_TEMPLATE: str = "인코딩을 마쳤습니다. 완료 {done}개"
STOPPED_HEADER_TEMPLATE: str = "인코딩을 중지했습니다. 완료 {done}개"
PROCESSING_HEADER_TEMPLATE: str = "전체 {processed}/{total} 처리"
# - 정상 완료로 보는 상태. 처리한 작업량을 계획 길이 전체로 셈(폐기와 실패는 도달한 위치만 셈)
WHOLE_WORK_STATES: frozenset[EncodeState] = frozenset({EncodeState.DONE, EncodeState.REPLACE_PENDING})
WAITING_HEADER_TEMPLATE: str = "시작 대기 ({included}개)"
START_BLOCKED_TEXT: str = "인코딩할 영상이 선택되지 않았습니다."
# - 폐기 단계를 사유 문구로 가릴 때 쓰는 서비스 문구 묶음. core는 service를 가져오지 않으므로 여기서 넘김
DISCARD_REASONS: DiscardReasons = DiscardReasons(
    early_stop=EARLY_STOP_REASON,
    sample_predict=SAMPLE_PREDICT_REASON,
    larger_than_source=LARGER_THAN_SOURCE,
)


def pending_rows(plan: EncodeStartPlan) -> list[PendingRow]:
    """계획의 대상으로 시작 전 대기열 행을 만듦. 이름은 상대 경로, 툴팁은 표 행 상세와 제외 안내"""
    return [
        PendingRow(
            path=path,
            label=ev.video.filename,
            tooltip=f"{format_row_tooltip(ev, plan.root_dir, plan.target_codec_label)}\n{PENDING_TIP}",
        )
        for ev, path in zip(plan.evaluations, plan.paths, strict=True)
    ]


def ask_replace(parent: QWidget, text: str) -> bool:
    """원본 교체 재확인 창. 기본 선택은 취소"""
    answer = QMessageBox.question(
        parent,
        WINDOW_TITLE,
        text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


@dataclass(frozen=True, slots=True)
class BatchInfo:
    """배치를 시작할 때 창에 알리는 값: 대상 수, 단일 패널 여부(동시 실행 1개), 인코더 표기, 실행 슬롯 수"""

    total: int
    single_panel: bool
    encoder_label: str
    # - 남은 시간 추적 줄이 어느 배치인지 적을 수 있게 넘기는 배치 번호. 모르면 0
    batch_id: int = 0
    # - 동시에 돌릴 수 있는 인코딩 수. 남은 시간을 지금 도는 영상 수에 맞춰 보정할 때 씀
    workers: int = 1
    # - 설정의 정밀 결정 시간 예산(초). 정밀 결정 중인 영상의 남은 시간 상한으로 씀
    tune_budget_sec: float = TUNE_TIME_BUDGET_SEC


class EncodeProgressWindow(QWidget, ThemeAwareMixin):
    """인코딩 배치의 진행 상황과 조작을 보여 주는 비모달 창"""

    # - 종료 예약 배너의 "종료 예약 취소"를 누르면 보냄. 실제 취소는 조정자가 맡음
    close_cancel_requested = pyqtSignal()

    def __init__(
        self,
        controller: ProgressController,
        book: EncodeBatchBook,
        media: ProgressMedia,
        parent: QWidget | None = None,
        confirm: Callable[[QWidget, str], bool] | None = None,
        start_requested: Callable[[frozenset[str]], None] | None = None,
        open_settings: Callable[[], None] | None = None,
        replace_confirm: Callable[[QWidget, str], bool] | None = None,
        get_shortcuts: Callable[[], Mapping[str, str]] | None = None,
        show_in_table: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle(WINDOW_TITLE)
        # - 높이 최소값은 두지 않음. 고정하면 글꼴이 커서 레이아웃이 더 높이를 요구할 때 카드 수치 칸이 눌림
        self.setMinimumWidth(WINDOW_MIN_WIDTH_PX)
        self.resize(WINDOW_MIN_WIDTH_PX, WINDOW_INITIAL_HEIGHT_PX)
        self._get_shortcuts: Callable[[], Mapping[str, str]] = (
            get_shortcuts if get_shortcuts is not None else lambda: DEFAULT_SHORTCUTS
        )
        self._controller: ProgressController = controller
        self._book: EncodeBatchBook = book
        self._media: ProgressMedia = media
        self._confirm: Callable[[QWidget, str], bool] = ask_stop if confirm is None else confirm
        self._start_requested: Callable[[frozenset[str]], None] = (
            start_requested if start_requested is not None else (lambda _excluded: None)
        )
        self._open_settings: Callable[[], None] = (
            open_settings if open_settings is not None else (lambda: None)
        )
        self._replace_confirm: Callable[[QWidget, str], bool] = (
            replace_confirm if replace_confirm is not None else ask_replace
        )
        self._show_in_table: Callable[[], None] = (
            show_in_table if show_in_table is not None else (lambda: None)
        )
        self._jobs: dict[str, EncodeJob] = {}
        self._cards: dict[str, JobCard] = {}
        self._speeds: dict[str, float | None] = {}
        self._last_positions: dict[str, float] = {}
        self._fractions: dict[str, float] = {}
        self._item_rates: dict[str, RateWindow] = {}
        self._plans: dict[str, tuple[float, float]] = {}
        self._estimator: RemainingEstimator = RemainingEstimator()
        # - 일시중지 시간을 뺀 배치 경과. 남은 시간 창과 작업 속도의 시간 축
        self._active_clock: PausableClock = PausableClock(0.0)
        self._overall_fraction: float | None = None
        # - 첫 진행 이벤트의 활성 경과 초. 준비 단계를 뺀 인코딩 경과 시간의 기준
        self._encode_started_at: float | None = None
        self._phases: dict[str, TuningPhase] = {}
        # - 정밀 결정이 원본 해상도를 채택해 바뀐 최대 비트레이트. 본 인코딩 단계 이벤트가 채움
        self._maxrates: dict[str, int | None] = {}
        self._result_rows: dict[str, ResultRow] = {}
        self._discard_rows: dict[str, DiscardRow] = {}
        self._run: RunScope = RunScope()
        self._total: int = 0
        self._encoder_label: str = ""
        self._order: dict[str, int] = {}
        self._started_at: float = time.monotonic()
        self._batch_paused: bool = False
        self._finished: bool = False
        self._stopped: bool = False
        self._ended_at: float | None = None
        self._stop_all_requested: bool = False
        self._plan: EncodeStartPlan | None = None
        self._in_plan_mode: bool = False
        self._start_blocked: str = START_BLOCKED_TEXT
        self._top_collapsed: bool = False
        self._top_visible: bool = False
        self._build()
        controller.event_received.connect(self._on_event)
        controller.batch_finished.connect(self._on_batch_finished)
        controller.pause_changed.connect(self._on_batch_pause_changed)
        controller.item_pause_changed.connect(self._on_item_pause_changed)
        self._timer: QTimer = QTimer(self)
        self._timer.setInterval(REFRESH_INTERVAL_MS)
        self._timer.timeout.connect(self._refresh_all)
        self._remaining_trace: RemainingTrace = RemainingTrace()
        self._batch_id: int = 0
        # - 배치를 시작하기 전에는 경과 시간과 전체 수치를 감춰 초기 더미 문구와 매초 갱신을 막음
        self._set_plan_controls_visible(False)
        self._sync_idle()
        self.init_theme_listener()

    def set_plan(self, plan: EncodeStartPlan) -> None:
        """시작 전 브리핑을 채우고 요약 탭으로 전환. 대기열은 모두 포함으로 되돌림

        - 이전 배치가 끝난 뒤에도 부를 수 있어, 시작 전에는 진행 수치를 감추고 타이머를 멈춤
        """
        self._plan = plan
        self._in_plan_mode = True
        self._total = 0
        self._finished = False
        self._stopped = False
        self._batch_paused = False
        self._timer.stop()
        self._pending.set_rows(pending_rows(plan), notify=False)
        self._sync_plan_state()
        self._set_plan_controls_visible(False)
        self._sync_idle()
        self._view_switch.setCurrentIndex(SUMMARY_TAB_INDEX)
        self._apply_start_button_look()

    def set_resumed(self) -> None:
        """작업 기록에서 이어서 시작한 배치는 브리핑 없이 진행 상태만 보여 줌"""
        self._plan = None
        self._in_plan_mode = False
        self._start_blocked = ""
        self._pending.clear()
        self._summary.set_resumed()
        self._sync_idle()
        self._apply_start_button_look()

    def set_start_available(self, available: bool) -> None:
        """새 배치를 시작할 대상이 있는지 알려 시작 버튼 상태와 사유를 맞춤. 배치가 끝난 뒤 조정자가 부름"""
        self._start_blocked = "" if available else START_BLOCKED_TEXT
        self._apply_start_button_look()

    def show_summary(self) -> None:
        """요약 탭을 보이게 함"""
        self._view_switch.setCurrentIndex(SUMMARY_TAB_INDEX)

    def start_batch(self, jobs: Mapping[str, EncodeJob], info: BatchInfo) -> None:
        """새 배치를 시작할 때 항목별 계획 입력과 배치 값을 받고 이전 카드와 결과를 지움"""
        self._order = {path: index for index, path in enumerate(jobs, start=1)}
        self._jobs = dict(jobs)
        self._plans = work_plan_by_path(
            {
                path: VideoWork(
                    duration_sec=job.source_duration_sec,
                    fps=job.fps,
                    output_size=job.output_size,
                    crop_filter=job.crop_filter,
                    source_width=job.source_width,
                    source_height=job.source_height,
                )
                for path, job in self._jobs.items()
            }
        )
        self._estimator = RemainingEstimator(info.workers)
        self._estimator.start(
            self._plans,
            {path for path, job in self._jobs.items() if job.precise_tune},
            info.tune_budget_sec,
        )
        self._active_clock = PausableClock(0.0)
        self._run.start(self._book.items())
        self._total = info.total
        self._encoder_label = info.encoder_label
        self._batch_id = info.batch_id
        self._result_rows = {}
        self._discard_rows = {}
        self._last_positions = {}
        self._phases = {}
        self._item_rates = {}
        # - 배치마다 경과 시간이 0에서 다시 시작하므로 추적 주기도 새로 셈
        self._remaining_trace = RemainingTrace()
        self._overall_fraction = None
        self._encode_started_at = None
        self._maxrates = {path: job.maxrate_kbps for path, job in self._jobs.items()}
        self._started_at = time.monotonic()
        self._batch_paused = False
        self._finished = False
        self._stopped = False
        self._in_plan_mode = False
        self._start_blocked = ""
        self._ended_at = None
        self._stop_all_requested = False
        self._pending.clear()
        self._tabs.set_tab_bar_visible(not info.single_panel)
        for path in list(self._cards):
            self._remove_card(path)
        self._timer.start()
        self._set_plan_controls_visible(True)
        self._sync_idle()
        self._view_switch.setCurrentIndex(PROGRESS_TAB_INDEX)
        self._apply_start_button_look()
        self._refresh_results()
        self._refresh_all()

    def set_result(self, row: ResultRow) -> None:
        """완료 항목의 결과 경로와 크기를 받아 결과 목록과 완료분 절약을 갱신"""
        self._result_rows[row.source_path] = row
        self._refresh_results()
        self._refresh_all()

    def set_discard(self, row: DiscardRow) -> None:
        """폐기 항목의 예상, 결과 크기를 받아 결과 목록의 크기 변화 칸을 갱신"""
        self._discard_rows[row.source_path] = row
        self._refresh_results()
        self._refresh_all()

    def refresh_rows(self) -> None:
        """조정자가 기록을 다시 읽어 상태 저장소를 맞춘 뒤 결과 목록과 요약을 갱신"""
        self._refresh_results()
        self._refresh_all()

    def closeEvent(self, event: QCloseEvent | None) -> None:
        """닫기는 창만 숨김. 배치는 계속 돌아감"""
        if event is not None:
            event.ignore()
        self.hide()

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        """전후 비교 전환 단축키는 지금 보는 영상을 전후 비교 창으로 엶"""
        if event is not None and compare_shortcut_pressed(event, self._get_shortcuts()):
            self._compare_current()
            event.accept()
            return
        super().keyPressEvent(event)

    def _compare_current(self) -> None:
        """요약 탭은 현재 트리 행, 진행 탭은 선택한 대기열 행이나 지금 보이는 카드의 영상을 비교로 넘김"""
        index = self._view_switch.currentIndex()
        if index == RESULT_TAB_INDEX:
            return
        if index == SUMMARY_TAB_INDEX:
            self._summary.compare_current()
            return
        pending_path = self._pending.current_path()
        if pending_path is not None:
            self._media.compare_files(pending_path)
            return
        card = self._tabs.current_card()
        source = next((path for path, item in self._cards.items() if item is card), None)
        if source:
            self._media.compare_files(source)

    def set_close_pending(self, pending: bool) -> None:
        """종료 예약 배너를 보이거나 숨김"""
        self._banner.setVisible(pending)

    def clear_stop_after_request(self) -> None:
        """현재 영상 후 중지 예약을 취소한 뒤 머리글이 중지 문구를 쓰지 않도록, 전체 중지 여부만 남김"""
        self._stopped = self._stop_all_requested

    def _build(self) -> None:
        widgets = build_progress_widgets(
            self,
            ProgressActions(
                toggle_start=self._toggle_start,
                request_stop_after=self._request_stop_after,
                stop_all=self._stop_all,
                cancel_close=lambda: self.close_cancel_requested.emit(),
                show_in_table=self._show_in_table_requested,
            ),
            self._media,
            self._toggle_top_collapsed,
            self._get_shortcuts,
        )
        self._banner = widgets.banner
        self._header = widgets.header
        self._percent = widgets.percent
        self._elapsed = widgets.elapsed
        self._remaining = widgets.remaining
        self._overall_bar = widgets.overall_bar
        self._start_btn = widgets.start_btn
        self._after_btn = widgets.after_btn
        self._stop_all_btn = widgets.stop_all_btn
        self._show_table_btn = widgets.show_table_btn
        self._collapse_btn = widgets.collapse_btn
        self._totals = widgets.totals
        self._tabs = widgets.tabs
        self._results = widgets.results
        self._idle = widgets.idle
        self._view_switch = widgets.view_switch
        self._pages = widgets.pages
        self._summary: EncodeSummaryView = widgets.summary
        self._pending = widgets.pending
        self._widgets: ProgressWidgets = widgets
        self._summary.settings_requested.connect(self._open_settings)
        self._summary.results_requested.connect(self._show_results)
        self._summary.status_requested.connect(self._show_status)
        self._pending.exclusion_changed.connect(self._on_excluded_changed)
        self._results.activated.connect(self._open_source)
        self._results.preview_requested.connect(self._preview_source)
        self._results.retry_requested.connect(self._media.retry_replace)
        self._results.replace_requested.connect(self._media.replace_designated)
        self._results.forfeit_requested.connect(self._media.forfeit_replace)
        self._results.discard_requested.connect(self._media.discard_replace)
        self._results.reveal_requested.connect(self._media.reveal_leftover)
        self._results.trash_requested.connect(self._media.trash_leftover)
        self._results.compare_requested.connect(self._media.compare_files)

    def _show_results(self) -> None:
        """결과 탭으로 이동"""
        self._view_switch.setCurrentIndex(RESULT_TAB_INDEX)

    def _show_in_table_requested(self) -> None:
        """표 아이콘: 메인 표의 이번 배치 임시 보기를 염. 이 창은 모달이 아니므로 그대로 둠"""
        self._show_in_table()

    def _show_status(self, status: str) -> None:
        """상태 칩: 진행 계열은 진행 탭, 끝난 상태는 결과 탭의 해당 필터로 이동"""
        if status in (STATUS_RUNNING, STATUS_PENDING):
            self._view_switch.setCurrentIndex(PROGRESS_TAB_INDEX)
            return
        self._view_switch.setCurrentIndex(RESULT_TAB_INDEX)
        self._results.set_filter(status)

    def _on_excluded_changed(self) -> None:
        """시작 전 대기열의 체크가 바뀌면 브리핑과 시작 버튼을 포함 대상 기준으로 다시 맞춤"""
        if self._in_plan_mode:
            self._sync_plan_state()

    def _sync_plan_state(self) -> None:
        """브리핑 전체를 지금 포함된 대상 기준으로 다시 그림: 대상 수, 예상 용량, 교체 경고, 변환 트리, 머리글"""
        plan = self._plan
        if plan is None:
            return
        included = self._restrict_plan(plan, self._pending.excluded_paths())
        self._summary.set_plan(included)
        self._summary.set_excluded_count(len(included.evaluations), len(plan.evaluations))
        self._start_blocked = "" if included.evaluations else START_BLOCKED_TEXT
        self._apply_start_button_look()
        self._refresh_all()

    def _restrict_plan(self, plan: EncodeStartPlan, excluded: frozenset[str]) -> EncodeStartPlan:
        """제외한 영상을 뺀 브리핑 계획. 대상 수와 예상 용량, 변환 트리가 함께 줄어듦"""
        pairs = [
            (ev, path)
            for ev, path in zip(plan.evaluations, plan.paths, strict=True)
            if path not in excluded
        ]
        evaluations = tuple(ev for ev, _path in pairs)
        return EncodeStartPlan(
            evaluations=evaluations,
            paths=tuple(path for _ev, path in pairs),
            summary=restrict_summary(plan.summary, [ev.video.filename for ev in evaluations]),
            settings=plan.settings,
            root_dir=plan.root_dir,
            target_codec_label=plan.target_codec_label,
            baseline_quality=plan.baseline_quality,
        )

    def _included_count(self) -> int:
        """지금 시작하면 포함되는 대상 수"""
        total = 0 if self._plan is None else len(self._plan.evaluations)
        return max(0, total - len(self._pending.excluded_paths()))

    def _waiting_header_text(self) -> str:
        """시작 전 머리글. 계획이 없으면 빈 문구로 두어 더미 문구가 나오지 않게 함"""
        if self._plan is None:
            return ""
        return WAITING_HEADER_TEMPLATE.format(included=self._included_count())

    def _set_plan_controls_visible(self, visible: bool) -> None:
        """시작 전에는 경과, 남은 시간, 전체 막대와 합계 칸을 감추고 접힘 상태를 다시 반영"""
        self._top_visible = visible
        set_top_area_collapsed(self._widgets, visible=visible, collapsed=self._top_collapsed)
        self._totals.setVisible(visible)
        self._collapse_btn.setEnabled(visible)

    def _toggle_top_collapsed(self) -> None:
        """상단 접기 버튼: 시간 줄과 전체 막대를 숨기고 1줄 슬림 바만 남기거나 되돌림"""
        self._top_collapsed = not self._top_collapsed
        set_collapse_look(self._collapse_btn, collapsed=self._top_collapsed)
        set_top_area_collapsed(self._widgets, visible=self._top_visible, collapsed=self._top_collapsed)

    def _sync_idle(self) -> None:
        """진행 탭의 빈 상태 안내는 진행 중 카드도 대기열도 없을 때만 보임"""
        self._idle.setVisible(not self._cards and self._pending.count() == 0)

    def _add_card(self, path: str) -> JobCard:
        card = JobCard(os.path.basename(path), self._tabs)
        card.pause_toggled.connect(lambda: self._toggle_item(path))
        card.stop_requested.connect(lambda: self._stop_item(path))
        card.stop_after_requested.connect(self._request_stop_after)
        card.activated.connect(lambda: self._open_source(path))
        card.preview_requested.connect(lambda: self._preview_source(path))
        card.set_paused(self._batch_paused)
        card.set_pause_enabled(not self._batch_paused)
        self._cards[path] = card
        self._sync_idle()
        self._tabs.add_card(card, self._order.get(path, 0), os.path.basename(path))
        return card

    def apply_theme(self, palette: ThemePalette) -> None:
        """진행 창 바탕과 확인 대화상자를 테마에 맞추고, 하위 위젯의 꾸밈은 각 위젯이 맡음"""
        self.setStyleSheet(build_progress_window_qss(palette))
        self._tabs.apply_palette(palette)
        self._totals.apply_palette(palette)
        self._results.apply_palette(palette)
        self._view_switch.apply_palette(palette)
        self._summary.apply_theme(palette)
        self._pending.apply_palette(palette)
        self._apply_start_button_look(palette)
        set_collapse_look(self._collapse_btn, collapsed=self._top_collapsed, palette=palette)

    def _remove_card(self, path: str) -> None:
        self._speeds.pop(path, None)
        self._fractions.pop(path, None)
        self._phases.pop(path, None)
        self._item_rates.pop(path, None)
        card = self._cards.pop(path, None)
        self._sync_idle()
        if card is not None:
            self._tabs.remove_card(card)

    def _now(self) -> float:
        return time.monotonic() - self._started_at

    def _active_elapsed(self) -> float:
        """일시중지 시간을 뺀 배치 경과 초. 남은 시간 창과 작업 속도를 이 시간 축으로 셈"""
        return self._active_clock.elapsed(self._now())

    def _batch_elapsed(self) -> float:
        """배치 경과 시간. 배치가 끝나면 끝난 시점에 고정해 더 늘어나지 않게 함"""
        return self._now() if self._ended_at is None else self._ended_at

    def _work_rows(self) -> tuple[list[str], list[bool], list[float]]:
        """이번 실행 대상의 (경로, 끝났는지, 처리한 위치). 남은 시간 추정과 작업량 막대의 입력

        - 정상 완료는 계획 길이를 처리한 위치로 올려 작업량 전체를 세게 함
        - 폐기와 실패는 실제로 도달한 위치를 그대로 둬 처리하지 못한 몫이 속도를 부풀리지 않게 함
        """
        paths = self._run.active_paths(self._book.items(), self._last_positions)
        states = [self._book.state_of(path) for path in paths]
        finished = [state in ENCODED_STATES for state in states]
        positions = [
            self._plans.get(path, (0.0, 0.0))[1]
            if state in WHOLE_WORK_STATES
            else self._last_positions.get(path, 0.0)
            for path, state in zip(paths, states, strict=True)
        ]
        return paths, finished, positions

    def _overall_fraction_now(
        self, paths: Sequence[str], finished: Sequence[bool], positions: Sequence[float]
    ) -> float | None:
        """이번 실행의 작업량 가중 진행 비율. 배치를 끝까지 마쳤으면 1, 진행할 대상이 없으면 None

        - 갱신마다 줄지 않도록 직전 값을 함께 넘겨 재시작으로 위치가 줄어도 막대가 되돌아가지 않게 함
        """
        if self._finished:
            self._overall_fraction = 1.0 if self._total > 0 else None
            return self._overall_fraction
        plan = [self._plans.get(path, (0.0, 0.0)) for path in paths]
        fraction = work_fraction(plan, finished, positions, previous_fraction=self._overall_fraction)
        self._overall_fraction = fraction
        return fraction

    def _remaining_estimate(
        self, paths: Sequence[str], finished: Sequence[bool], positions: Sequence[float]
    ) -> RemainingEstimate | None:
        """지금 상태의 작업량 가중 남은 시간 추정. 작업 속도를 아직 모르면 None"""
        return self._estimator.update(self._active_elapsed(), paths, finished, positions)

    def _item_remaining_sec(self, path: str, active_sec: float) -> float | None:
        """항목 하나의 남은 시간. 그 항목의 최근 속도로 남은 길이를 나눔. 시각은 활성 경과 초 축"""
        job = self._jobs.get(path)
        window = self._item_rates.get(path)
        if job is None or window is None:
            return None
        sample = window.last_sample()
        if sample is None:
            return None
        sample_at, processed = sample
        return remaining_by_rate(job.source_duration_sec, processed, window.rate(), max(active_sec - sample_at, 0.0))

    def _overall_remaining_text(self, estimate: RemainingEstimate | None, fraction: float | None) -> str:
        """전체 남은 시간 문구. 작업량 가중 추정이 준비되기 전에는 계산 중"""
        ready = estimate_ready(fraction, self._encode_elapsed(self._active_elapsed()))
        if not ready:
            return remaining_text(None, ready=False)
        seconds = None if estimate is None else estimate.seconds
        return remaining_text(seconds, ready=True)

    def _encode_elapsed(self, elapsed: float) -> float:
        """준비 단계를 뺀 인코딩 경과 시간. 일시중지 구간을 뺀 활성 축으로 셈. 첫 진행 이벤트 전에는 0"""
        if self._encode_started_at is None:
            return 0.0
        return max(elapsed - self._encode_started_at, 0.0)

    def _apply_start_button_look(self, palette: ThemePalette | None = None) -> None:
        """첫 버튼을 대기/완료는 시작, 진행 중은 일시중지, 일시중지 중은 재개로 바꿈

        - 두 번째와 세 번째 버튼은 진행 중에만 활성
        - 대기와 완료에는 시작할 대상이 있을 때만 첫 버튼을 활성으로 두고 사유를 툴팁에 씀
        - 캡슐의 세 아이콘을 모두 지금 팔레트 색으로 다시 그려 테마 전환 뒤 대비를 유지
        """
        active = self._total > 0 and not self._finished
        tone = get_active_palette() if palette is None else palette
        if active and self._batch_paused:
            icon, name, tip, primary, color = "play", "전체 재개", RESUME_ALL_TIP, True, tone.text_on_accent
        elif active:
            icon, name, tip, primary, color = "pause", "전체 일시중지", PAUSE_ALL_TIP, False, tone.text_primary
        else:
            icon, name, primary, color = "play", START_NAME, True, tone.text_on_accent
            tip = self._start_blocked or START_TIP
        set_button_icon(self._start_btn, icon, color=color, pad_right=0)
        set_button_icon(self._after_btn, "square", color=tone.text_primary, pad_right=0)
        set_button_icon(self._stop_all_btn, "ban", color=tone.text_primary, pad_right=0)
        set_button_icon(self._show_table_btn, SHOW_IN_TABLE_ICON, color=tone.text_primary, pad_right=0)
        self._start_btn.setAccessibleName(name)
        self._start_btn.setToolTip(tip)
        self._start_btn.setEnabled(active or not self._start_blocked)
        set_state_property(self._start_btn, "primary", primary)
        self._after_btn.setEnabled(active)
        self._stop_all_btn.setEnabled(active)
        # - 메인 표에서 보기는 배치가 도는 동안만 제공하고, 일시중지도 진행 중으로 봄
        self._show_table_btn.setEnabled(active)

    def _toggle_start(self) -> None:
        """첫 버튼: 대기/완료면 시작, 진행 중이면 전체 일시중지, 일시중지 중이면 전체 재개"""
        if not (self._total > 0 and not self._finished):
            self._start_new_batch()
            return
        if self._batch_paused:
            self._controller.resume_all()
        else:
            self._controller.pause_all()

    def _start_new_batch(self) -> None:
        """새 배치를 시작. 대상 유무 확인과 원본 교체 재확인은 조정자가 시작 시점 설정과 대상으로 함"""
        if self._start_blocked:
            return
        self._start_requested(self._pending.excluded_paths())

    def confirm_replace(self, count: int) -> bool:
        """원본 교체 재확인. 조정자가 시작 시점 설정과 포함 대상 수로 부름. 기본 선택은 취소"""
        return self._replace_confirm(self, REPLACE_CONFIRM_TEMPLATE.format(count=count))

    def confirm_separate_overwrite(self, count: int) -> bool:
        """별도 폴더 덮어쓰기 재확인. 기존 결과 파일 교체가 되돌릴 수 없음을 시작 때 다시 알림"""
        return self._replace_confirm(self, OVERWRITE_CONFIRM_TEMPLATE.format(count=count))

    def _on_event(self, event: object) -> None:
        if not isinstance(event, EncodeEvent):
            return
        # - 남은 시간 추적 줄이 어느 배치의 추정인지 적도록 마지막 이벤트의 배치 번호를 기억
        self._batch_id = event.batch_id
        if event.kind == EVENT_PROGRESS and event.sample is not None:
            self._on_progress(event, event.sample)
        elif event.kind == EVENT_PHASE and event.phase is not None:
            self._on_phase(event.source_path, event.phase)
        elif event.kind == EVENT_STATE and event.state is not None:
            self._on_state(event.source_path, event.state)
        elif event.kind == EVENT_LONG_PAUSE:
            card = self._cards.get(event.source_path)
            if card is not None:
                card.set_long_pause(True)

    def _on_phase(self, path: str, phase: TuningPhase) -> None:
        job = self._jobs.get(path)
        if job is None:
            return
        self._phases[path] = phase
        if phase.stage == PHASE_MAIN:
            self._estimator.mark_main(path, self._active_elapsed())
            # - 정밀 결정이 원본 해상도를 채택하면 계획의 상한이 바뀌므로 카드 그래프 기준선도 함께 고침
            self._maxrates[path] = phase.maxrate_kbps
        else:
            self._estimator.mark_started(path, self._active_elapsed())
        card = self._cards.get(path) or self._add_card(path)
        apply_card_phase(
            card,
            job,
            self._encoder_label,
            phase,
            set_chip_phase=lambda badge, tip: self._tabs.set_phase(card, badge, tip),
            set_chip_progress=lambda frac: self._tabs.set_progress(card, frac),
            set_chip_pre_encode=lambda pre: self._tabs.set_pre_encode(card, pre),
        )
        if phase.stage == PHASE_MAIN:
            self._refresh_card_graph(path, card, self._now())

    def _on_progress(self, event: EncodeEvent, sample: ProgressSample) -> None:
        path = event.source_path
        job = self._jobs.get(path)
        if job is None:
            return
        card = self._cards.get(path) or self._add_card(path)
        now = self._now()
        active = self._active_elapsed()
        # - 진행 이벤트는 본 인코딩에서만 오므로 단계 이벤트를 놓쳐도 본 인코딩 시작으로 봄. 남은 시간은 활성 축, 그래프만 실제 시각
        self._estimator.mark_main(path, active)
        if self._encode_started_at is None:
            self._encode_started_at = active
        duration = job.source_duration_sec
        fraction = display_fraction(sample.out_time_sec, sample.frame, duration, job.fps)
        self._speeds[path] = sample.speed
        if fraction is not None:
            self._fractions[path] = fraction
        if sample.out_time_sec is not None or sample.frame is not None:
            position = reached_position_sec(sample.out_time_sec, sample.frame, duration, job.fps)
            # - 재시작으로 위치가 줄어도 앞서 인정한 위치를 유지해 남은 시간과 막대가 되돌아가지 않게 함
            self._last_positions[path] = monotonic_position(self._last_positions.get(path), position)
        else:
            self._last_positions.setdefault(path, 0.0)
        self._item_rates.setdefault(path, RateWindow()).add(active, self._last_positions[path])
        card.set_progress(fraction, "" if sample.out_time_sec is not None else NO_POSITION_TIP)
        self._tabs.set_progress(card, fraction)
        card.set_fields(
            card_fields(
                sample,
                job,
                event.elapsed_sec,
                fraction,
                event.instant_kbps,
                event.projected_bytes,
                self._encoder_label,
                phase=self._phases.get(path),
                remaining_sec=self._item_remaining_sec(path, active),
                remaining_ready=estimate_ready(fraction, event.elapsed_sec),
            )
        )
        card.series.add_sample(now, event.instant_kbps)
        self._refresh_card_graph(path, card, now)

    def _on_state(self, path: str, state: EncodeState) -> None:
        if state is EncodeState.RUNNING:
            if path not in self._cards:
                self._add_card(path)
        else:
            if state is EncodeState.PENDING:
                self._run.mark_cancelled(path)
            self._remove_card(path)
        self._refresh_results()
        self._refresh_all()

    def _on_item_pause_changed(self, path: str, paused: bool) -> None:
        card = self._cards.get(path)
        if card is None:
            return
        if paused and not card.is_paused:
            card.series.add_pause(self._now())
        card.set_paused(paused)

    def _on_batch_pause_changed(self, paused: bool) -> None:
        """전체 일시중지 상태를 카드와 머리글 버튼에 반영. 전체 일시중지 중에는 개별 버튼을 끔

        - 남은 시간 창과 작업 속도는 일시중지 구간을 빼고 셈
        """
        self._batch_paused = paused
        if paused:
            self._active_clock.pause(self._now())
        else:
            self._active_clock.resume(self._now())
        self._apply_start_button_look()
        for card in self._cards.values():
            if paused and not card.is_paused:
                card.series.add_pause(self._now())
            card.set_paused(paused)
            card.set_pause_enabled(not paused)

    def _on_batch_finished(self, _finished: object) -> None:
        self._finished = True
        self._ended_at = self._now()
        self._batch_paused = False
        self._apply_start_button_look()
        self._refresh_results()
        self._refresh_all()
        # - 배치가 끝나면 최종 성적표를 바로 볼 수 있게 요약 탭으로 전환
        self._view_switch.setCurrentIndex(SUMMARY_TAB_INDEX)

    def _toggle_item(self, path: str) -> None:
        card = self._cards.get(path)
        if card is None:
            return
        if card.is_paused:
            self._controller.resume_one(path)
        else:
            self._controller.pause_one(path)

    def _stop_item(self, path: str) -> None:
        if self._confirm(self, ITEM_STOP_CONFIRM_TEXT):
            self._controller.cancel_one(path)

    def _stop_all(self) -> None:
        if self._confirm(self, ALL_STOP_CONFIRM_TEXT):
            self._stopped = True
            self._stop_all_requested = True
            self._controller.cancel_all()

    def _request_stop_after(self) -> None:
        """현재 영상 후 중지를 예약하고, 멈춘 영상이 있으면 전체 재개. 머리글 버튼과 장시간 안내 링크가 함께 씀

        - 배치가 중지로 끝나므로 끝난 뒤 머리글을 중지 문구로 바꿈
        """
        self._stopped = True
        self._controller.request_stop_after_current()
        if self._batch_paused or any(card.is_paused for card in self._cards.values()):
            self._controller.resume_all()

    def _refresh_all(self) -> None:
        if self._in_plan_mode:
            self._header.setText(self._waiting_header_text())
            return
        processed = self._book.processed()
        counts = self._book.counts_by_status()
        if self._finished:
            template = STOPPED_HEADER_TEMPLATE if self._stopped else FINISHED_HEADER_TEMPLATE
            header = template.format(done=counts[STATUS_BY_STATE[EncodeState.DONE]])
        else:
            header = PROCESSING_HEADER_TEMPLATE.format(processed=processed, total=self._total)
        elapsed = self._batch_elapsed()
        self._header.setText(header)
        self._elapsed.setText(f"경과 {clock_text(elapsed)}")
        paths, finished, positions = self._work_rows()
        fraction = self._overall_fraction_now(paths, finished, positions)
        estimate = None if self._finished else self._remaining_estimate(paths, finished, positions)
        remaining = "" if self._finished else f"남은 시간 {self._overall_remaining_text(estimate, fraction)}"
        self._remaining.setText(remaining)
        self._trace_remaining(elapsed, fraction, remaining, estimate)
        # - 막대는 작업량(길이, 출력 화소, fps)으로 가중한 비율을 써서 진행 중 영상의 분량도 반영하고, 배치가 끝나야 100이 됨
        overall = 0 if fraction is None else round(fraction * PROGRESS_STEPS)
        self._overall_bar.setValue(overall)
        self._percent.setText(f"{round(overall / PROGRESS_STEPS * 100)}%")
        speed_summary, average_speed = self._refresh_totals(elapsed)
        if self._book.has_batch:
            items = self._book.items()
            self._summary.set_live(
                items,
                self._result_rows,
                speed_summary,
                average_speed,
                clock_text(elapsed),
                finished=self._finished,
                attention=attention_box(items, self._discard_rows, DISCARD_REASONS),
            )
        for path, card in self._cards.items():
            self._refresh_card_graph(path, card, elapsed)

    def _trace_remaining(
        self, elapsed: float, fraction: float | None, remaining: str, estimate: RemainingEstimate | None
    ) -> None:
        """화면이 보여 주는 남은 시간 추정을 5초에 한 번 추적 로그로 남김

        - 작업 속도, busy, 슬롯 보정 속도, 남은 정밀 결정 시간, 원본과 평활 남은 초를 함께 적어
          다음 배치의 추정을 되짚을 수 있게 함
        - 배치가 끝나면 경과와 남은 시간이 고정이라 같은 줄만 되풀이되므로 남기지 않음
        """
        if self._finished or self._batch_id <= 0:
            return
        now = self._now()
        items = {
            path: (window.rate(), self._item_remaining_sec(path, self._active_elapsed()))
            for path, window in self._item_rates.items()
        }
        self._remaining_trace.feed(
            self._batch_id, clock=lambda: now, elapsed=elapsed, fraction=fraction,
            batch_rate=None if estimate is None else estimate.work_rate,
            work_rate=None if estimate is None else estimate.work_rate,
            busy=None if estimate is None else estimate.busy,
            scaled_rate=None if estimate is None else estimate.scaled_rate,
            tuning_left_sec=None if estimate is None else estimate.tuning_left_sec,
            raw_sec=None if estimate is None else estimate.raw_seconds,
            smooth_sec=None if estimate is None else estimate.seconds,
            remaining=remaining, items=items,
        )

    def _refresh_totals(self, elapsed: float) -> tuple[str, float | None]:
        """합계 칸에 전체 속도와 완료분 절약을 채우고, 요약 탭에 넘길 속도 문구와 평균 배속을 돌려줌"""
        current_speed, average_speed = self._speed_values(elapsed)
        speed_summary = (
            finished_speed_text(average_speed) if self._finished else speed_summary_text(current_speed, average_speed)
        )
        self._totals.set_values(speed_summary, saved_summary_text(*saved_totals(self._result_rows.values())))
        return speed_summary, average_speed

    def _speed_values(self, elapsed: float) -> tuple[float | None, float | None]:
        """진행 중 영상의 배속 평균과, 이번 실행에서 처리한 영상 길이를 경과 시간으로 나눈 평균 배속"""
        processed = self._run.encoded_positions(self._book.items(), self._last_positions)
        return batch_speed_values(
            [self._speeds.get(path) for path in self._cards],
            [self._last_positions.get(path, 0.0) for path in self._cards],
            processed,
            elapsed,
        )

    def _refresh_card_graph(self, path: str, card: JobCard, now_sec: float) -> None:
        job = self._jobs.get(path)
        if job is None:
            return
        maxrate = self._maxrates.get(path, job.maxrate_kbps)
        max_kbps = None if maxrate is None else float(maxrate)
        card.refresh_graph(now_sec, max_kbps, original_kbps(job.source_size, job.source_duration_sec))

    def _refresh_results(self) -> None:
        roots = {path: job.root_dir for path, job in self._jobs.items()}
        self._results.set_lines(
            result_lines(
                self._book.items(),
                self._result_rows,
                roots,
                PART_LEFT,
                discards=self._discard_rows,
                larger_reason=LARGER_THAN_SOURCE,
                discard_reasons=DISCARD_REASONS,
            )
        )
        self._view_switch.setTabText(RESULT_TAB_INDEX, RESULT_TAB_TEMPLATE.format(count=self._results.row_count()))

    def _open_source(self, source: str) -> None:
        """더블클릭: 임시 파일이 남은 행은 그 위치를 선택하고, 그 밖은 완료 영상의 결과 파일이나 원본을 연다"""
        if not self._media.reveal_leftover(source):
            self._media.open_file(self._target_of(source))

    def _preview_source(self, source: str) -> None:
        """스페이스바: 임시 파일이 남은 행은 열기와 같은 위치를 보여 주고, 그 밖은 열기와 같은 대상을 미리 본다"""
        if not self._media.reveal_leftover(source):
            self._media.preview_file(self._target_of(source))

    def _target_of(self, source: str) -> str:
        """영상 행이 가리키는 파일. 완료된 항목은 결과 파일이 있으면 결과, 아니면 원본"""
        row = self._result_rows.get(source)
        if self._book.state_of(source) is EncodeState.DONE and row is not None:
            return row.output_path
        return source

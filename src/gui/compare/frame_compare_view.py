"""전후 비교 뷰: 다크 시네마 캔버스, 2줄 상단 바, PyAV 정밀 프레임, 비교 재생 엔진

- 단일 미리 보기 창의 한 페이지로 임베드되므로 창 제목, 크기, 전체화면, 하단 바를 직접 갖지 않음
- 하단 재생 바는 부모 창의 공용 `PlaybackControls` 하나뿐이며, 재생 상태와 위치, 길이를 신호로 내보내 맞춤
- 배치는 `frame_compare_layout.py`, 상단 접기와 오버레이는 `frame_compare_top_bar.py`가 맡음
- 시점 프레임은 `frame_compare_worker.py` 실행기가 추출하고 재생은 `frame_compare_player.py` 엔진이 맡음
- 키 입력은 `frame_compare_shortcuts.py`가 단축키 설정과 대조해 동작으로 바꿈
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace

from PyQt6.QtCore import QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QVBoxLayout, QWidget

from src.core.analysis.frame_compare import (
    MISSING_ORIGINAL_REASON,
    ZOOM_FIT,
    ComparePlan,
    FrameSource,
    clamp_time_sec,
    frame_step_seconds,
    is_same_file_path,
    shift_time_sec,
)
from src.core.models import SummaryReport, VideoEvaluation
from src.core.resolution_tiers import (
    BITRATE_FIT_KEY,
    ENCODE_DESIGNATION_KEYS,
    KEEP_RESOLUTION_KEY,
    RESOLUTION_TIER_BY_KEY,
)
from src.core.settings.shortcuts import format_tooltip_with_shortcut
from src.core.settings.ui_state import (
    DEFAULT_COMPARE_MAGNIFY_FILTER,
    DEFAULT_PREVIEW_BACKGROUND,
    DEFAULT_PREVIEW_PLAYBACK_RATE,
    PREVIEW_LARGE_SEEK_MULTIPLIER,
    shift_playback_rate,
)
from src.core.smart_action import DownscaleReason
from src.core.workspace_paths import resolve_source_filepath
from src.gui.compare import frame_compare_layout as layout
from src.gui.compare import frame_compare_meta as compare_meta
from src.gui.compare.frame_compare_canvas import MODE_TOGGLE
from src.gui.compare.frame_compare_meta import CompareSession
from src.gui.compare.frame_compare_player import ComparePlaybackEngine, FramePair, FramePayload
from src.gui.compare.frame_compare_shortcuts import (
    CompareKeyController,
    CompareShortcutHandlers,
    shortcut_notice_state,
)
from src.gui.compare.frame_compare_status import CompareStatusIndicator
from src.gui.compare.frame_compare_top_bar import CompareTopBar
from src.gui.compare.frame_compare_worker import (
    ExtractionRequest,
    ExtractOutcome,
    FrameCompareExtraction,
    FrameExtractor,
)
from src.gui.menus.manual_target_menu import (
    MANUAL_TARGET_AUTO_LABEL,
    MANUAL_TARGET_BUSY_TIP,
    fill_manual_target_menu,
    is_manual_target_blocked,
    manual_target_label,
)
from src.gui.styles.palettes import DARK_PALETTE, ThemePalette

IMAGE_DECODE_ERROR: str = "추출한 프레임 이미지를 읽지 못했습니다."
OUTPUT_APPLIED_TEMPLATE: str = "출력 해상도 지정: {label}"
OUTPUT_BLOCKED_NOTICE: str = "예외 규칙 대상이거나 HDR 영상은 출력 해상도를 지정하지 않습니다."
OUTPUT_BUSY_NOTICE: str = MANUAL_TARGET_BUSY_TIP
_MS_PER_SECOND: int = 1000


def _output_text(ev: VideoEvaluation) -> str:
    """출력 드롭다운에 보여 줄 현재 값, 자동 판정이면 판정된 규격을 괄호로 덧붙임

    - 인코딩 지정, 인코딩 제외는 해상도 지정이 아니므로 자동처럼 보이고, 판정 규격이 있으면 괄호로 덧붙임
    - 비트레이트 맞춤은 목록에 없는 값이므로 실제 적용된 규격을 자동과 같은 모양으로 보여 줌
    """
    manual = ev.manual_target
    if manual is not None and manual not in ENCODE_DESIGNATION_KEYS and manual != BITRATE_FIT_KEY:
        return manual_target_label(manual)
    tier = ev.target_tier
    if tier is None:
        return MANUAL_TARGET_AUTO_LABEL
    return f"{MANUAL_TARGET_AUTO_LABEL} ({tier.display})"


def _effective_output_tier(ev: VideoEvaluation | None) -> str | None:
    """지금 적용 중인 출력 규격 키. 직접 지정이 있으면 그 값, 자동이면 판정된 규격

    - 인코딩 지정, 인코딩 제외는 해상도가 아니므로 자동과 같이 판정 규격을 적용 중인 것으로 봄
    - 비트레이트 맞춤은 규격 키가 아니므로 판정된 규격을 적용 중인 것으로 봄
    """
    if ev is None:
        return None
    manual = ev.manual_target
    if manual == BITRATE_FIT_KEY:
        return None if ev.target_tier is None else ev.target_tier.key
    if manual is not None and manual not in ENCODE_DESIGNATION_KEYS:
        return None if manual == KEEP_RESOLUTION_KEY else manual
    return None if ev.target_tier is None else ev.target_tier.key


def _applied_reason(ev: VideoEvaluation) -> str:
    """지금 출력 규격이 정해진 사유 표기"""
    manual = ev.manual_target
    if manual is not None and manual not in ENCODE_DESIGNATION_KEYS:
        return DownscaleReason.MANUAL.value
    return "자동 판정" if ev.downscale_reason is None else ev.downscale_reason.value


class FrameCompareView(QWidget):
    """임베디드 전후 비교 뷰: 비교 대상 전환, 3모드 캔버스, 상단 접기, 재생과 단축키

    - 재생 엔진을 직접 제어하고 위치, 길이, 재생 여부, 배속, 음소거 변경을 신호로 알림
    - 닫기와 전체화면, 미리 보기 복귀는 부모 창이 처리하도록 신호로 요청
    """

    step_requested = pyqtSignal(int)
    position_changed = pyqtSignal(float)
    duration_changed = pyqtSignal(float)
    playing_changed = pyqtSignal(bool)
    rate_changed = pyqtSignal(float)
    mute_toggled = pyqtSignal(bool)
    notice_requested = pyqtSignal(str)
    close_requested = pyqtSignal()
    preview_requested = pyqtSignal()
    fullscreen_requested = pyqtSignal()
    controls_collapsed_changed = pyqtSignal(bool)

    def __init__(
        self,
        extractor: FrameExtractor,
        get_seek_seconds: Callable[[], int],
        get_shortcuts: Callable[[], Mapping[str, str]],
        close_guide: Callable[[], bool],
        is_guide_open: Callable[[], bool],
        parent: QWidget | None = None,
        *,
        collapsed: bool = False,
        on_collapsed_changed: Callable[[bool], None] | None = None,
        apply_manual_target: Callable[[VideoEvaluation, str | None], bool] | None = None,
        cycle_background: Callable[[], str] | None = None,
        magnify_filter: Callable[[], str] | None = None,
        on_magnify_filter_changed: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._get_seek_seconds = get_seek_seconds
        self._get_shortcuts = get_shortcuts
        self._close_guide = close_guide
        self._is_guide_open = is_guide_open
        self._initial_collapsed = collapsed
        self._on_collapsed_changed = on_collapsed_changed
        self._apply_manual_target = apply_manual_target
        # - 배경 색 전환은 저장까지 맡은 부모 창이 하고, 뷰는 새 색으로 다시 칠하기만 함
        self._cycle_background = cycle_background
        self._session: CompareSession | None = None
        self._target_key: str | None = None
        self._position_sec: float = 0.0
        self._playback_start_sec: float = 0.0
        self._reset_view_pending: bool = True
        self._evaluation: VideoEvaluation | None = None
        # - 미리 보기 설정의 배경 색과 영상 테두리를 캔버스에 그대로 넘김
        self._palette: ThemePalette = DARK_PALETTE
        self._stage_background: str = DEFAULT_PREVIEW_BACKGROUND
        self._stage_outline: bool = False
        # - 확대 표시 방식은 저장까지 부모 창이 맡고, 뷰는 값 읽기와 캔버스 반영만 함
        self._get_magnify_filter = magnify_filter
        self._on_magnify_filter_changed = on_magnify_filter_changed
        self._magnify_filter: str = (
            DEFAULT_COMPARE_MAGNIFY_FILTER if magnify_filter is None else magnify_filter()
        )
        self._build()
        self._status = CompareStatusIndicator(self._stage, self)
        self._extraction = FrameCompareExtraction(extractor, self)
        self._extraction.started.connect(self._show_loading)
        self._extraction.loaded.connect(self._on_frames_extracted)
        self._extraction.failed.connect(self._on_extraction_failed)
        self._engine = ComparePlaybackEngine(self)
        self._engine.frames_ready.connect(self._on_playback_frames)
        self._engine.position_changed.connect(self._on_playback_position)
        self._engine.playing_changed.connect(self._on_playing_changed)
        self._engine.end_reached.connect(self._on_playback_end)
        self._engine.playback_failed.connect(self._on_playback_failed)
        # - 두 파일 비교의 4K 변환은 캔버스 그리기 안에서 일어나므로, 그 소요 시간을 엔진에 넘겨
        #   화면 갱신 간격을 실제 비용에 맞춤
        self._canvas.frame_painted.connect(self._engine.note_paint_cost)
        self._top.set_safety_check(self._can_auto_hide)
        self.set_mode(layout.MODE_LABELS[0][0])
        self.set_zoom_preset(ZOOM_FIT)
        self.sync_shortcuts(dict(get_shortcuts()))
        self._keys = CompareKeyController(
            get_shortcuts=get_shortcuts,
            get_handlers=self._handlers,
            focus_in_editor=lambda: self._top.zoom_input.hasFocus(),
            close_menu=self._top.close_open_menu,
            close_guide=self._close_guide,
            is_fullscreen=self._window_is_fullscreen,
            toggle_fullscreen=self._request_fullscreen,
            close_window=self.close_requested.emit,
        )

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._stage = layout.build_stage(
            self, lambda _scale: self._top.sync_zoom_input(), lambda _show: None
        )
        self._canvas = self._stage.canvas
        wrap = self._canvas.parentWidget()
        if wrap is not None:
            wrap.setProperty("stagebg", self._stage_background)
        outer.addWidget(self._canvas.parentWidget(), stretch=1)
        self._top = CompareTopBar(
            self,
            self._canvas,
            on_mode=self.set_mode,
            on_zoom=self.set_zoom_preset,
            on_target=self.set_target,
            collapsed=self._initial_collapsed,
            on_collapsed_changed=self._notify_collapsed,
            on_apply_output=self._apply_selected_target,
            on_magnify_filter=self.set_magnify_filter,
            magnify_filter=self._magnify_filter,
        )
        self._canvas.zoomed_manually.connect(self._top.on_manual_zoom)
        self._top.zoom_input.editingFinished.connect(self._top.commit_zoom_input)
        self._canvas.set_magnify_filter(self._magnify_filter)

    @property
    def controls_collapsed(self) -> bool:
        """조작 바를 접어 둔 상태인지"""
        return self._top.is_collapsed()

    @property
    def stage_canvas(self) -> QWidget:
        """영상이 그려지는 위젯, 창이 하단 재생 바를 겹쳐 띄울 때 마우스 움직임을 읽음"""
        return self._canvas

    def _notify_collapsed(self, collapsed: bool) -> None:
        """바뀐 접힘 상태를 저장 쪽과 창에 알림"""
        if self._on_collapsed_changed is not None:
            self._on_collapsed_changed(collapsed)
        self.controls_collapsed_changed.emit(collapsed)

    def apply_theme(self, palette: ThemePalette) -> None:
        """팔레트 토큰으로 캔버스와 상단 바 색, 아이콘을 맞춤"""
        self._palette = palette
        self._canvas.apply_stage_style(palette, self._stage_background, self._stage_outline)
        self._top.apply_theme(palette)

    def set_stage_style(self, background: str, outline: bool) -> None:
        """미리 보기 설정의 배경 색과 영상 테두리를 캔버스와 무대 틀에 바로 반영

        - 무대 틀은 캔버스 가장자리의 얇은 띠라 배경 색에 맞춰 QSS 동적 속성을 바꿈
        - 영상 테두리는 점선 표시만 바꾸므로 프레임을 다시 읽지 않고 다시 칠함
        """
        self._stage_background = background
        self._stage_outline = outline
        self._canvas.apply_stage_style(self._palette, background, outline)
        wrap = self._canvas.parentWidget()
        if wrap is not None:
            wrap.setProperty("stagebg", background)
            style = wrap.style()
            if style is not None:
                style.unpolish(wrap)
                style.polish(wrap)
            wrap.update()

    def set_magnify_filter(self, magnify_filter: str) -> None:
        """100% 이상으로 확대할 때의 그리기 방식을 캔버스와 상단 바 메뉴에 반영하고 저장을 요청

        - 프레임을 다시 읽지 않고 다음 그리기부터 새 방식으로 그려, 설정 팝업과 메뉴가 같은 값을 보임
        """
        self._magnify_filter = magnify_filter
        self._canvas.set_magnify_filter(magnify_filter)
        self._top.set_magnify_filter(magnify_filter)
        if self._on_magnify_filter_changed is not None:
            self._on_magnify_filter_changed(magnify_filter)

    def magnify_filter(self) -> str:
        """지금 쓰는 확대 표시 방식"""
        return self._magnify_filter

    def sync_magnify_filter(self) -> None:
        """부모 창에서 바뀐 설정을 다시 읽어 캔버스와 상단 바 메뉴에 반영

        - 설정 팝업 콤보로 바꾼 값을 위쪽 메뉴 체크와 맞추기 위함
        """
        if self._get_magnify_filter is None:
            return
        magnify_filter = self._get_magnify_filter()
        if magnify_filter == self._magnify_filter:
            return
        self._magnify_filter = magnify_filter
        self._canvas.set_magnify_filter(magnify_filter)
        self._top.set_magnify_filter(magnify_filter)

    def load_session(self, session: CompareSession, *, auto_play: bool = False) -> None:
        """새 비교 대상을 뷰에 올리고 재생 엔진과 프레임을 그 대상으로 다시 엶

        - auto_play가 참이면 로드한 시점에서 바로 재생을 시작
        - 다른 영상으로 바뀌면 이전 영상의 프레임을 지우고 재사용 상태도 풀어
          같은 영상으로 곧바로 돌아와도 이전 프레임을 건너뛰지 않게 함
        """
        self.stop_playback()
        self._hide_overlay()
        previous_path = "" if self._session is None else self._session.source_path
        self._session = session
        if session.source_path != previous_path:
            self._canvas.clear_images()
            self._extraction.invalidate_loaded()
        self._target_key = session.plan.default_key
        self._position_sec = clamp_time_sec(session.position_sec, session.duration_sec)
        self._reset_view_pending = True
        self._evaluation = session.evaluation
        self._top.filename.setText(session.filename)
        self._top.filename.setToolTip(session.filename)
        self._top.rebuild_target_menu(session.plan)
        self._refresh_output_controls()
        self._canvas.fit()
        self.set_zoom_preset(ZOOM_FIT)
        self.duration_changed.emit(session.duration_sec)
        self._sync_position_widgets()
        self._sync_target_static()
        if not session.plan.can_compare:
            self._show_plan_error(session.plan.reason)
            return
        self._reload_playback()
        if auto_play:
            self.start_playback()
            return
        self._request_precise_frame()

    def set_target(self, key: str) -> None:
        """비교 대상을 바꾸고 재생기를 새 대상으로 다시 엶"""
        plan = self._plan()
        if plan is None:
            return
        target = plan.target(key)
        if target is None:
            return
        was_playing = self._engine.is_playing()
        self._target_key = key
        for action in self._top.target_menu.actions():
            action.setChecked(action.data() == key)
        self._sync_target_static()
        self._sync_output_state()
        self._reload_playback()
        if was_playing:
            self._playback_start_sec = self._position_sec
            self._engine.play()
            return
        self._request_precise_frame()

    def set_mode(self, mode: str) -> None:
        """비교 모드를 바꾸고 버튼 체크를 맞춤"""
        self._canvas.set_mode(mode)
        self._top.set_mode_checks(mode)

    def set_zoom_preset(self, preset: str) -> None:
        """확대 배율 버튼을 적용하고 버튼 체크와 배율 입력 칸을 맞춤"""
        self._canvas.apply_zoom_preset(preset)
        self._top.set_zoom_checks(preset)
        self._top.sync_zoom_input()

    def _refresh_output_controls(self) -> None:
        """현재 판정 결과로 출력 메뉴 체크와 이 규격으로 지정 상태를 다시 맞춤

        - 직접 지정을 바꾼 직후에도 드롭다운 체크 표시가 새 값을 따르게 함
        - 화질 분석 축소 후보 규격은 메뉴에서 (축소 후보)로 표시
        """
        ev = self._evaluation
        candidate = None if self._session is None else self._session.plan.candidate_tier
        fill_manual_target_menu(
            self._top.output_menu,
            () if ev is None else (ev,),
            self._apply_output,
            shortcuts=self._get_shortcuts(),
            candidate_tier=candidate,
            include_encode_designation=False,
            hide_bitrate_fit=True,
        )
        self._sync_output_state()

    def _sync_output_state(self) -> None:
        """현재 판정과 비교 대상에 맞춰 출력 드롭다운 문구, 지정 버튼 활성과 툴팁을 맞춤"""
        ev = self._evaluation
        target = self._target()
        tier_key = None if target is None else target.tier_key
        blocked = ev is not None and is_manual_target_blocked(ev)
        effective = _effective_output_tier(ev)
        can_apply = (
            ev is not None
            and self._apply_manual_target is not None
            and tier_key is not None
            and not blocked
            and effective != tier_key
        )
        self._top.set_output_state(
            "-" if ev is None else _output_text(ev),
            enabled=ev is not None and self._apply_manual_target is not None,
            action_enabled=can_apply,
            tip=layout.OUTPUT_MENU_TIP if ev is not None else layout.OUTPUT_UNAVAILABLE_TIP,
            action_tip=self._apply_output_tip(ev, tier_key, blocked, effective),
        )

    def _apply_output_tip(
        self, ev: VideoEvaluation | None, tier_key: str | None, blocked: bool, effective: str | None
    ) -> str:
        """이 규격으로 지정 버튼의 툴팁, 지정할 수 없을 때는 사유"""
        if ev is None or self._apply_manual_target is None:
            return layout.APPLY_OUTPUT_NO_EVAL_TIP
        if blocked:
            return layout.APPLY_OUTPUT_BLOCKED_TIP
        if tier_key is None:
            return layout.APPLY_OUTPUT_RESULT_TIP
        tier = RESOLUTION_TIER_BY_KEY.get(tier_key)
        display = "" if tier is None else tier.display
        if effective == tier_key:
            return layout.APPLY_OUTPUT_SAME_TIP_TEMPLATE.format(
                tier=display, reason=_applied_reason(ev)
            )
        tip = layout.APPLY_OUTPUT_TIP_TEMPLATE.format(tier=display)
        return format_tooltip_with_shortcut(tip, self._get_shortcuts().get("edit.undo", ""))

    def _apply_selected_target(self) -> None:
        """지금 비교 중인 축소 비교 규격을 이 영상의 출력 해상도로 지정"""
        target = self._target()
        if target is not None and target.tier_key is not None:
            self._apply_output(target.tier_key)

    def _apply_output(self, value: str | None) -> None:
        """고른 출력 해상도를 표와 같은 직접 지정, 되돌리기 경로로 넘김"""
        ev = self._evaluation
        if ev is None or self._apply_manual_target is None:
            return
        if is_manual_target_blocked(ev):
            self.notice_requested.emit(OUTPUT_BLOCKED_NOTICE)
            return
        if ev.manual_target == value:
            return
        if value is None and ev.manual_target in ENCODE_DESIGNATION_KEYS:
            return
        if not self._apply_manual_target(ev, value):
            self.notice_requested.emit(OUTPUT_BUSY_NOTICE)
            return
        self._evaluation = replace(
            ev,
            manual_target=value,
            target_tier=None if value is None else RESOLUTION_TIER_BY_KEY.get(value),
            downscale_reason=DownscaleReason.MANUAL if value is not None else None,
            target_width=None,
            target_height=None,
        )
        self._refresh_output_controls()
        self.notice_requested.emit(
            OUTPUT_APPLIED_TEMPLATE.format(label=manual_target_label(value))
        )

    def sync_report(self, report: SummaryReport) -> None:
        """표 리포트에서 지금 비교 중인 영상의 판정 결과를 다시 찾아 넘김

        - 논리 파일명이 하위 폴더를 포함할 수 있으므로 원본 경로로 먼저 대조하고, 경로를 맞출 수 없으면
          표시 파일명으로 대조함
        - 갱신 중인 리포트에 이 영상이 아직 없으면 지금 판정을 그대로 두어 출력 상태가 빈 값으로 바뀌지 않게 함
        """
        session = self._session
        if session is None:
            return
        evaluation = self._find_report_evaluation(report, session.filename, session.source_path)
        if evaluation is None:
            return
        self.sync_evaluation(evaluation)

    @staticmethod
    def _find_report_evaluation(
        report: SummaryReport, filename: str, source_path: str
    ) -> VideoEvaluation | None:
        """리포트에서 비교 중인 영상의 판정 결과를 경로 우선, 파일명 차선으로 찾음"""
        for ev in report.evaluations:
            if source_path and is_same_file_path(
                resolve_source_filepath(report.root_dir, ev.video.filename), source_path
            ):
                return ev
        return next((ev for ev in report.evaluations if ev.video.filename == filename), None)

    def sync_evaluation(self, ev: VideoEvaluation | None) -> None:
        """바뀐 판정 결과로 출력 메뉴 체크, 문구, 이 규격으로 지정 상태를 다시 맞춤

        - 비교 창에서 전역 단축키나 되돌리기로 바꾼 값도 표와 같은 상태로 돌아오게 함
        """
        if self._session is None:
            return
        self._evaluation = ev
        self._session = replace(self._session, evaluation=ev)
        self._refresh_output_controls()

    def set_time(self, seconds: float, *, immediate: bool = False) -> None:
        """시점을 옮기고, 재생 중이면 이어서 재생하고 아니면 그 시점 프레임을 다시 불러옴"""
        self._position_sec = clamp_time_sec(seconds, self._duration)
        self._sync_position_widgets()
        if self._engine.is_playing():
            self._engine.seek(round(self._position_sec * _MS_PER_SECOND))
            return
        self._request_precise_frame(immediate=immediate)

    def step_frame(self, delta: int) -> None:
        """한 프레임 앞이나 뒤로 이동, 재생 중이면 먼저 멈춤"""
        if self._engine.is_playing():
            self._engine.pause()
        step = frame_step_seconds(0.0 if self._session is None else self._session.fps)
        self.set_time(self._position_sec + step * delta, immediate=True)

    def toggle_playback(self) -> None:
        """재생과 일시중지를 전환, 멈출 때는 현재 시점의 정확한 프레임으로 안착"""
        if self._engine.is_playing():
            self.pause_playback()
            return
        self.start_playback()

    def pause_playback(self) -> None:
        """재생을 멈추고 현재 시점의 정확한 프레임을 추출해 표시"""
        pair_sec = self._engine.last_pair_position_sec()
        position_ms = self._engine.position_ms()
        self._engine.pause()
        raw_sec = pair_sec if pair_sec is not None else position_ms / _MS_PER_SECOND
        self._position_sec = clamp_time_sec(raw_sec, self._duration)
        self._sync_position_widgets()
        self._request_precise_frame()

    def start_playback(self) -> None:
        """현재 시점에서 재생을 시작, 이미 재생 중이면 아무것도 하지 않음"""
        if self._engine.is_playing():
            return
        self._extraction.cancel()
        self._hide_overlay()
        self._playback_start_sec = self._position_sec
        self._engine.seek(round(self._position_sec * _MS_PER_SECOND))
        self._engine.play()

    def set_playback_rate(self, rate: float) -> None:
        """부모 창이 저장값에서 읽은 배속을 재생 엔진에 적용"""
        self._engine.set_rate(rate)

    def set_audio(self, volume_percent: int, muted: bool) -> None:
        """부모 창의 음량과 음소거를 재생 엔진 오디오에 적용"""
        self._engine.apply_audio(volume_percent, muted)

    def stop_playback(self) -> None:
        """재생과 진행 중인 추출을 멈추고 열린 디코더와 공유 파일 핸들을 놓음"""
        self._engine.stop()
        self._extraction.release()
        self._hide_overlay()

    def handle_key_event(self, event: QKeyEvent) -> bool:
        """비교 뷰 단축키로 처리했으면 참"""
        return self._keys.handle(event)

    def sync_shortcuts(self, shortcuts: Mapping[str, str]) -> None:
        """상단 바 버튼 툴팁과 출력 메뉴, 열린 단축키 안내를 최신 설정으로 맞춤"""
        self._top.sync_shortcut_tooltips(dict(shortcuts))
        if self._session is not None:
            self._refresh_output_controls()

    def notice_area_global(self) -> QRect:
        """공용 토스트를 놓을 캔버스 전역 영역, 상단 오버레이와 로딩 알약 아래로 내림"""
        canvas = self._canvas
        top_left = canvas.mapToGlobal(QPoint(0, 0))
        return QRect(top_left, canvas.size()).adjusted(0, self._status.notice_top_offset(), 0, 0)

    @property
    def is_playing(self) -> bool:
        """지금 재생 중인지, 일반 모드로 돌아갈 때 넘김"""
        return self._engine.is_playing()

    @property
    def position_sec(self) -> float:
        """지금 보고 있는 시점(초). 일반 모드로 돌아갈 때 넘김"""
        return self._position_sec

    @property
    def duration_sec(self) -> float:
        """지금 비교 대상의 길이(초)"""
        return self._duration

    @property
    def source_path(self) -> str:
        """비교 중인 표 영상의 경로. 일반 모드로 돌아갈 때 넘김"""
        return "" if self._session is None else self._session.source_path

    def _on_playback_frames(self, pair: object) -> None:
        """재생 중 프레임 쌍을 캔버스에 그림

        - 재생 원본은 자르지 않은 디코딩 프레임이고 `crop`은 결과 자리를 정하는 사각형이라,
          결과 비교의 여백 표시가 같은 사각형으로 원본 전체와 결과 영역을 함께 그림
        """
        if not isinstance(pair, FramePair):
            return
        self._apply_frames(pair.original, pair.compared, crop=pair.crop)

    def _on_playback_position(self, position_ms: int) -> None:
        """재생 중 위치를 메타 줄에 반영하고 부모 창의 재생 바에 알림"""
        if not self._engine.is_playing():
            return
        self._position_sec = clamp_time_sec(position_ms / _MS_PER_SECOND, self._duration)
        self._sync_position_widgets()

    def _on_playing_changed(self, playing: bool) -> None:
        """재생이 시작되면 정지 화면용 로딩 오버레이를 숨기고 부모 창에 상태를 알림"""
        if playing:
            self._hide_overlay()
        self.playing_changed.emit(playing)

    def _on_playback_end(self) -> None:
        """끝까지 재생하면 일시중지 상태로 마지막 위치에 머묾"""
        self._position_sec = self._duration
        self._sync_position_widgets()

    def _on_playback_failed(self, message: str) -> None:
        """재생을 시작하지 못하면 시작 전 시점으로 되돌리고 오류 안내를 표시"""
        self._position_sec = clamp_time_sec(self._playback_start_sec, self._duration)
        self._sync_position_widgets()
        self._status.show_playback_error(message)

    def _on_frames_extracted(self, outcome: object) -> None:
        """정밀 추출 프레임을 캔버스에 반영, 읽지 못한 이미지는 오류로 표시

        - 결과 비교의 여백 표시에서는 원본 이미지가 자르지 않은 전체라, 자를 사각형을 함께 넘겨
          결과 영역만 결과 파일 자리에 그리게 함
        """
        if not isinstance(outcome, ExtractOutcome) or outcome.frames is None:
            return
        original = compare_meta.frame_image(
            outcome.frames.original_frame, outcome.frames.original_bytes
        )
        compared = compare_meta.frame_image(
            outcome.frames.compared_frame, outcome.frames.compared_bytes
        )
        if original.isNull() or compared.isNull():
            self._show_error(IMAGE_DECODE_ERROR)
            return
        self._apply_frames(
            FramePayload.of_image(original),
            FramePayload.of_image(compared),
            crop=self._margin_crop_rect(self._target()),
        )

    def _on_extraction_failed(self, outcome: object) -> None:
        """추출 실패 사유를 오버레이에 표시"""
        if isinstance(outcome, ExtractOutcome):
            self._show_error(outcome.error)

    def _apply_frames(
        self,
        original: FramePayload,
        compared: FramePayload,
        *,
        crop: QRect | None = None,
    ) -> None:
        """프레임 쌍을 캔버스에 넘기고, 새 세션의 첫 프레임만 맞춤으로 다시 맞춤

        - 재생 쌍은 디코딩 프레임을 그대로, 정밀 추출 프레임은 이미 잘린 이미지를 받음
        """
        reset_view = self._reset_view_pending
        self._reset_view_pending = False
        self._canvas.set_images(original, compared, reset_view=reset_view, crop=crop)
        self._hide_overlay()

    def _request_precise_frame(self, *, immediate: bool = True) -> None:
        """현재 시점과 대상의 정확한 프레임을 추출에 요청"""
        plan = self._plan()
        target = self._target()
        session = self._session
        if plan is None or target is None or session is None:
            return
        self._extraction.request(
            ExtractionRequest(
                original=plan.original_for(target, full_frame=self._show_full_margin(target)),
                compared=target,
                frame_width=session.width,
                frame_height=session.height,
                time_sec=round(self._position_sec, 3),
                target_key=target.key,
                immediate=immediate,
            )
        )

    def _show_full_margin(self, target: FrameSource | None) -> bool:
        """인코딩 결과의 잘린 여백까지 원본에서 함께 보여 줄지

        - 결과를 만든 계획에 크롭이 있으면 영상 테두리 설정과 무관하게 원본을 자르지 않음
        - 축소 비교는 두 쪽을 같은 영역으로 맞춰야 하므로 대상이 아님
        """
        plan = self._plan()
        if plan is None or target is None:
            return False
        if target.tier_key is not None:
            return False
        return plan.original.crop is not None

    def _margin_crop_rect(self, target: FrameSource | None) -> QRect | None:
        """여백 표시 중일 때 캔버스에 넘길 원본의 활성 화면 사각형"""
        plan = self._plan()
        if plan is None or not self._show_full_margin(target):
            return None
        crop = plan.original.crop
        if crop is None:
            return None
        return QRect(crop.x, crop.y, crop.width, crop.height)

    def _reload_playback(self) -> None:
        """현재 대상의 원본과 비교 파일로 재생 엔진을 채움

        - 재생 프레임은 항상 자르지 않은 전체 디코딩 프레임이라, 크롭은 캔버스가 그릴 사각형으로만 쓰임
        """
        plan = self._plan()
        target = self._target()
        session = self._session
        if plan is None or target is None or session is None:
            return
        original = plan.original_for(target)
        self._engine.load(
            original_path=original.path,
            compared_path=target.path,
            tier_key=target.tier_key,
            frame_width=session.width,
            frame_height=session.height,
            position_ms=round(self._position_sec * _MS_PER_SECOND),
            crop=original.crop,
            scale_algorithm=session.scale_algorithm,
        )

    def _show_loading(self) -> None:
        """추출이 늦어질 때만 로딩을 표시, 프레임이 있으면 화면을 가리지 않음"""
        self._status.show_loading()

    def _hide_overlay(self) -> None:
        """로딩 알약과 오버레이, 지연 타이머를 숨김"""
        self._status.hide()

    def _show_error(self, body: str) -> None:
        """오류 오버레이를 표시"""
        self._status.show_error(body)

    def _show_plan_error(self, body: str) -> None:
        """비교 계획 사유 오버레이를 표시, 원본이 없으면 그에 맞는 제목을 씀"""
        title = (
            layout.COMPARE_UNAVAILABLE_TITLE
            if body == MISSING_ORIGINAL_REASON
            else layout.PLAN_ERROR_TITLE
        )
        self._status.show_plan_error(body, title)

    def _sync_position_widgets(self) -> None:
        """현재 시점을 메타 줄에 반영하고 부모 창의 재생 바에 알림"""
        compare_meta.sync_position(self._top.meta, self._position_sec)
        self.position_changed.emit(self._position_sec)

    def _sync_target_static(self) -> None:
        """비교 대상 라벨, 경로 툴팁, 캔버스 라벨, 점수 칩을 맞춤"""
        plan = self._plan()
        if plan is None:
            return
        target = self._target()
        if target is None:
            compare_meta.clear_target(self._top.meta, self._top.target_button, self._canvas, plan)
            self._top.score.hide()
            return
        compare_meta.sync_target_labels(
            self._top.meta, self._top.target_button, self._canvas, plan, target
        )
        scores = () if self._session is None else self._session.scores
        compare_meta.show_score(self._top.score, target, scores)

    def _plan(self) -> ComparePlan | None:
        return None if self._session is None else self._session.plan

    def _target(self) -> FrameSource | None:
        plan = self._plan()
        return None if plan is None else plan.target(self._target_key)

    @property
    def _duration(self) -> float:
        return 0.0 if self._session is None else self._session.duration_sec

    def _window_is_fullscreen(self) -> bool:
        """부모 최상위 창이 전체화면인지"""
        window = self.window()
        return isinstance(window, QWidget) and window.isFullScreen()

    def _request_fullscreen(self) -> None:
        """전체화면 전환을 부모 창에 요청"""
        self.fullscreen_requested.emit()

    def _seek_direction(self, direction: int, large: bool) -> None:
        """구간 이동 간격만큼 앞뒤로 옮기고, 크게 이동은 여러 배 간격을 씀"""
        factor = PREVIEW_LARGE_SEEK_MULTIPLIER if large else 1
        self.set_time(
            shift_time_sec(
                self._position_sec, direction * self._get_seek_seconds() * factor, self._duration
            ),
            immediate=True,
        )

    def _toggle_original(self) -> None:
        """즉시 전환 모드에서만 원본 고정을 뒤집음"""
        if self._canvas.mode() == MODE_TOGGLE:
            self._canvas.set_original_pinned(not self._canvas.original_pinned())

    def _step_rate(self, step: int) -> None:
        """재생 배속을 한 단계 바꾸고 부모 창에 저장을 요청"""
        self._change_rate(shift_playback_rate(self._engine.rate(), step))

    def _reset_rate(self) -> None:
        """재생 배속을 1배로 되돌리고 부모 창에 저장을 요청"""
        self._change_rate(DEFAULT_PREVIEW_PLAYBACK_RATE)

    def _change_rate(self, rate: float) -> None:
        """바뀐 배속을 엔진에 적용하고 부모 창이 저장하도록 알림"""
        self._engine.set_rate(rate)
        self.rate_changed.emit(rate)

    def _toggle_mute(self) -> None:
        """음소거를 뒤집고 부모 창이 저장하도록 알림"""
        muted = not self._engine.muted()
        self._engine.apply_audio(self._engine.volume_percent(), muted)
        self.mute_toggled.emit(muted)

    def _cycle_stage_background(self) -> str:
        """부모 창이 고른 다음 배경 색을 받아 캔버스에 맞추고 그 값을 돌려줌

        - 부모 창이 없으면 지금 배경 색을 그대로 돌려 저장값을 바꾸지 않음
        """
        if self._cycle_background is None:
            return self._stage_background
        background = self._cycle_background()
        self.set_stage_style(background, self._stage_outline)
        return background

    def _handlers(self) -> CompareShortcutHandlers:
        """단축키 명령이 부를 비교 뷰 동작 묶음"""
        return CompareShortcutHandlers(
            set_mode=self.set_mode,
            toggle_original=self._toggle_original,
            zoom_fit=lambda: self.set_zoom_preset(ZOOM_FIT),
            zoom_in=lambda: self._top.manual_zoom(1),
            zoom_out=lambda: self._top.manual_zoom(-1),
            toggle_controls=self._top.toggle_collapsed,
            seek=self._seek_direction,
            step_frame=self.step_frame,
            toggle_playback=self.toggle_playback,
            rate_step=self._step_rate,
            rate_reset=self._reset_rate,
            toggle_mute=self._toggle_mute,
            toggle_fullscreen=self._request_fullscreen,
            request_preview=self.preview_requested.emit,
            cycle_background=self._cycle_stage_background,
            notify=self.notice_requested.emit,
            notice_state=lambda: shortcut_notice_state(
                self._canvas, self._top, self._engine, self._get_seek_seconds()
            ),
            step_video=self.step_requested.emit,
        )

    def _can_auto_hide(self) -> bool:
        """상단 오버레이 자동 숨김을 막아야 하는 조작이 열려 있는지"""
        return not (
            self._top.target_menu.isVisible()
            or self._top.output_menu.isVisible()
            or self._top.magnify_menu.isVisible()
            or self._top.zoom_input.hasFocus()
            or self._is_guide_open()
        )

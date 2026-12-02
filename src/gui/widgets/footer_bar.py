"""하단 진행률, 상태 표시줄 위젯 모듈"""

import html
from collections.abc import Callable

from PyQt6.QtCore import QEvent, QObject, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent, QMouseEvent, QShowEvent
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.core.encode.encode_batch_book import (
    ACTIVE_CHIP_STATES,
    CHIP_STATE_IDLE,
    EncodeChipStatus,
    chip_state_text,
)
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS, format_tooltip_with_shortcut
from src.gui.footer_summary import FooterSummaryGroup, FooterSummarySpec
from src.gui.styles.icons import (
    create_icon_button,
    get_active_palette,
    set_button_icon,
)
from src.gui.styles.palettes import ThemePalette
from src.gui.styles.stylesheet import set_state_value
from src.gui.theme import ThemeAwareMixin
from src.gui.widgets.progress_fill_bar import FillProgressBar

_SCOPE_SELECTED: str = "selected"
_SCOPE_VISIBLE: str = "visible"
_PROGRESS_MAX_PERCENT: int = 100
# - 세부 단계 소수 진행을 그리는 막대 위치 해상도(1000분율)와 최대 채움 비율
_FRACTION_SCALE: int = 1000
_FRACTION_MAX: float = 1.0
_PERCENT_DECIMALS: int = 1
_LOGS_TOOLTIP_BASE: str = "작업 기록을 엽니다."
_TEXT_LINE_SPACING: int = 2
# - 하단 인코딩 칩의 QSS 상태 속성 이름과 진행 막대 크기
CHIP_STATE_PROPERTY: str = "chipState"
_CHIP_BAR_WIDTH_PX: int = 44
_CHIP_BAR_HEIGHT_PX: int = 6
_CHIP_PADDING_X_PX: int = 10
_CHIP_PADDING_Y_PX: int = 4
_CHIP_GAP_PX: int = 8


ENCODE_WINDOW_TIP: str = "인코딩 창을 엽니다."
FRAME_ANALYSIS_STATUS_PREFIX: str = "화질 분석 진행 중..."
CROP_SCAN_STATUS_PREFIX: str = "여백 감지 진행 중..."
FRAME_ANALYSIS_PREPARING_TEXT: str = "화질 분석 준비 중..."
CROP_SCAN_PREPARING_TEXT: str = "여백 감지 준비 중..."
FRAME_ANALYSIS_CANCEL_TIP: str = "진행 중인 화질 분석을 중단합니다."
CROP_SCAN_CANCEL_TIP: str = "진행 중인 여백 감지를 중단합니다."
FRAME_ANALYSIS_CANCEL_NAME: str = "화질 분석 중단"
CROP_SCAN_CANCEL_NAME: str = "여백 감지 중단"
REEVALUATION_STATUS_TEXT: str = "판별 기준 재계산 중..."
CHIP_ACCESSIBLE_NAME: str = "인코딩 진행 상황"
SUMMARY_TOGGLE_ACCESSIBLE_NAME: str = "상세 합계 전환"


class EncodeFooterChip(QFrame, ThemeAwareMixin):
    """인코딩 배치 상태를 한 캡슐로 보여 주고, 누르면 인코딩 창을 요청하는 칩

    - 실행 중에는 미니 진행 막대와 퍼센트를 함께 보이고, 일시중지와 완료는 배색과 문구로 구분
    - 안쪽 진행 막대와 글자를 눌러도 칩 전체 클릭과 같은 요청을 냄
    """

    encode_window_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("EncodeFooterChip")
        # - QSS 배경색을 그리려면 스타일 배경 속성이 필요
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # - 키보드로도 인코딩 창을 열 수 있도록 포커스를 받고 접근성 이름을 둠
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(CHIP_ACCESSIBLE_NAME)
        self._status: EncodeChipStatus = EncodeChipStatus(
            state=CHIP_STATE_IDLE, done=0, total=0, percent=0, tooltip=""
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(
            _CHIP_PADDING_X_PX, _CHIP_PADDING_Y_PX, _CHIP_PADDING_X_PX, _CHIP_PADDING_Y_PX
        )
        layout.setSpacing(_CHIP_GAP_PX)

        self.progress_bar = FillProgressBar(self)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedSize(_CHIP_BAR_WIDTH_PX, _CHIP_BAR_HEIGHT_PX)
        self.progress_bar.setRange(0, _PROGRESS_MAX_PERCENT)
        self.progress_bar.setValue(0)

        self.lbl_text = QLabel("", self)
        self.lbl_text.setObjectName("EncodeFooterChipText")

        layout.addWidget(self.progress_bar, alignment=Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.lbl_text, alignment=Qt.AlignmentFlag.AlignVCenter)
        for child in (self.progress_bar, self.lbl_text):
            child.installEventFilter(self)
        self.setVisible(False)
        self.init_theme_listener()

    @property
    def state(self) -> str:
        """칩의 현재 상태 값"""
        return self._status.state

    def set_status(self, status: EncodeChipStatus) -> None:
        """상태, 처리 수, 진행률, 툴팁을 반영하고 배치가 없으면 숨김"""
        self._status = status
        state = status.state
        text = chip_state_text(state, status.done, status.total)
        self.lbl_text.setText(text)
        self.progress_bar.setValue(status.percent)
        self.progress_bar.setVisible(state in ACTIVE_CHIP_STATES)
        self.setToolTip(status.tooltip or text)
        set_state_value(self, CHIP_STATE_PROPERTY, state)
        self.setVisible(state != CHIP_STATE_IDLE)

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        """왼쪽 버튼 누름을 인코딩 창 열기 요청으로 바꿈"""
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            self.encode_window_requested.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        """Space/Enter 키 입력을 인코딩 창 열기 요청으로 바꿈"""
        if event is not None and event.key() in (
            Qt.Key.Key_Space,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            self.encode_window_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """안쪽 진행 막대와 글자를 눌러도 같은 요청을 내고 부모로 넘기지 않음"""
        if isinstance(a1, QMouseEvent) and a1.type() == QEvent.Type.MouseButtonPress:
            if a1.button() == Qt.MouseButton.LeftButton:
                self.encode_window_requested.emit()
            a1.accept()
            return True
        return super().eventFilter(a0, a1)

    def apply_theme(self, palette: ThemePalette) -> None:
        """활성 테마 팔레트를 미니 진행 막대에 반영하고 상태 배색을 다시 적용"""
        self.progress_bar.set_palette(palette)
        set_state_value(self, CHIP_STATE_PROPERTY, self._status.state)


class _ToggleSummaryLabel(QLabel):
    """표시와 선택 요약이 함께 있을 때 좌클릭으로 상세 범위를 전환하는 라벨

    - 전환 가능한 동안에는 포커스를 받아 Space, Enter로도 같은 전환을 할 수 있음
    """

    def __init__(self, on_click: Callable[[], None], parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._on_click = on_click
        self._toggleable: bool = False
        self.setObjectName("FooterSummaryText")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(SUMMARY_TOGGLE_ACCESSIBLE_NAME)

    def set_toggleable(self, enabled: bool) -> None:
        """전환 가능 여부에 따라 포인터 커서와 포커스 정책을 맞춤"""
        self._toggleable = enabled
        self.setCursor(
            Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor
        )
        self.setFocusPolicy(
            Qt.FocusPolicy.StrongFocus if enabled else Qt.FocusPolicy.NoFocus
        )

    def mousePressEvent(self, ev: QMouseEvent | None) -> None:
        """좌클릭 시 푸터 요약 상세 범위 전환"""
        if self._toggleable and ev is not None and ev.button() == Qt.MouseButton.LeftButton:
            self._on_click()
            ev.accept()
            return
        super().mousePressEvent(ev)

    def keyPressEvent(self, ev: QKeyEvent | None) -> None:
        """Space/Enter 키 입력을 상세 범위 전환으로 처리"""
        if (
            self._toggleable
            and ev is not None
            and ev.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)
        ):
            self._on_click()
            ev.accept()
            return
        super().keyPressEvent(ev)


class FooterBar(QFrame, ThemeAwareMixin):
    """구간 합계 요약, 진행률 표시줄, 상태 안내 및 액션 버튼을 제공하는 하단 바 위젯"""

    logs_clicked = pyqtSignal()
    encode_window_requested = pyqtSignal()
    frame_analysis_cancel_requested = pyqtSignal()

    _COMPACT_ICON_BTN_SIZE: int = 34

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FooterBar")
        self._palette: ThemePalette = get_active_palette()
        self._summary_spec: FooterSummarySpec | None = None
        self._detail_scope: str = _SCOPE_SELECTED
        # - 바쁨 상태에서 띄운 문구. 바쁨이 끝날 때 아직 그대로면 지워서 이전 문구가 남지 않게 함
        self._busy_status_text: str = ""
        self._frame_progress_text: str = ""
        # - 재계산 진행은 일반 작업이나 화질 분석이 막대를 쓰는 동안은 미뤄 두었다가 그 작업이 끝나면 그린다
        self._busy: bool = False
        self._reevaluation_active: bool = False
        self._reevaluation_percent: int = 0
        self._reevaluation_remaining: str = ""
        self._reevaluation_tooltip: str = ""
        # - 재계산이 덮어쓰기 전에 보이던 안내. 재계산이 끝나면 이 문구로 되돌려 복원 안내 같은 문구가 사라지지 않게 함
        self._pre_reevaluation_status: tuple[str, str] | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(12)

        left_slot = QWidget(self)
        left_slot.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._text_slot: QWidget = left_slot
        left_col = QVBoxLayout(left_slot)
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(_TEXT_LINE_SPACING)

        self.lbl_summary = _ToggleSummaryLabel(self._toggle_summary_scope, left_slot)
        self.lbl_summary.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.lbl_summary.setVisible(False)

        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("StatusText")
        self.lbl_status.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.lbl_status.setVisible(False)

        # - 신축 공간으로 감싸 보이는 줄만 세로 가운데에 오게 함(숨긴 상태 줄은 공간을 차지하지 않음)
        left_col.addStretch(1)
        left_col.addWidget(self.lbl_summary)
        left_col.addWidget(self.lbl_status)
        left_col.addStretch(1)

        self.progress_bar = FillProgressBar()
        self.progress_bar.set_palette(self._palette)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedWidth(220)
        self.progress_bar.setVisible(False)

        self.btn_frame_cancel = create_icon_button(
            self,
            FRAME_ANALYSIS_CANCEL_TIP,
            lambda: self.frame_analysis_cancel_requested.emit(),
            accessible_name=FRAME_ANALYSIS_CANCEL_NAME,
            fixed_size=24,
        )
        set_button_icon(self.btn_frame_cancel, "x-circle", pad_right=0)
        self.btn_frame_cancel.setVisible(False)

        # - 인코딩 상태 칩은 어디를 눌러도 인코딩 창 열기를 요청
        self.encode_chip = EncodeFooterChip(self)
        self.encode_chip.encode_window_requested.connect(self.encode_window_requested.emit)

        layout.addWidget(left_slot, stretch=1)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.btn_frame_cancel, alignment=Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.encode_chip, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.btn_logs = create_icon_button(
            self,
            format_tooltip_with_shortcut(_LOGS_TOOLTIP_BASE, DEFAULT_SHORTCUTS["view.show_logs"]),
            self.logs_clicked.emit,
            accessible_name="작업 기록",
            fixed_size=self._COMPACT_ICON_BTN_SIZE,
        )
        # - 레이아웃에 넣어야 버튼 높이가 바 높이에 반영되고, 상태 문구 옆 자리를 비워 두어 겹치지 않음
        layout.addWidget(self.btn_logs, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.init_theme_listener()

    @staticmethod
    def _render_group_html(group: FooterSummaryGroup, p: ThemePalette) -> str:
        """범위 라벨과 지표 쌍을 한 줄 HTML로 렌더링"""
        scope_html = f"<span style='color:{p.accent_blue};'>{html.escape(group.scope_label)}</span>"
        if not group.metrics:
            return scope_html
        sep = f"<span style='color:{p.text_muted};'>,&nbsp;&nbsp;</span>"
        metric_parts = [
            f"<span style='color:{p.text_secondary};'>{html.escape(label)}</span> "
            f"<span style='color:{p.text_primary};'>{html.escape(value)}</span>"
            for label, value in group.metrics
        ]
        return scope_html + sep + sep.join(metric_parts)

    def _toggle_summary_scope(self) -> None:
        if self._summary_spec is None or len(self._summary_spec.groups) < 2:
            return
        self._detail_scope = (
            _SCOPE_VISIBLE if self._detail_scope == _SCOPE_SELECTED else _SCOPE_SELECTED
        )
        self._render_summary_view(self._summary_spec, self._palette)

    def _render_summary_view(self, spec: FooterSummarySpec, p: ThemePalette) -> None:
        groups = spec.groups
        if not groups:
            return
        if len(groups) == 1:
            body_html = self._render_group_html(groups[0], p)
            tooltip = spec.tooltip
            toggleable = False
        else:
            visible_group, selected_group = groups[0], groups[1]
            detail_group, alt_group = (
                (visible_group, selected_group)
                if self._detail_scope == _SCOPE_VISIBLE
                else (selected_group, visible_group)
            )
            alt_html = (
                f"<span style='color:{p.text_muted};'>"
                f"{html.escape(alt_group.scope_label)}&nbsp;&nbsp;/&nbsp;&nbsp;</span>"
            )
            body_html = alt_html + self._render_group_html(detail_group, p)
            toggle_hint = f"• 클릭하면 {alt_group.scope_label} 상세 합계로 전환합니다."
            tooltip = f"{spec.tooltip}\n{toggle_hint}" if spec.tooltip else toggle_hint
            toggleable = True
        self.lbl_summary.set_toggleable(toggleable)
        self.lbl_summary.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_summary.setText(body_html)
        self.lbl_summary.setToolTip(tooltip)
        self.lbl_summary.setVisible(True)

    def set_summary_spec(self, spec: FooterSummarySpec) -> None:
        """범위 그룹 명세를 테마 색상이 반영된 한 줄 요약 라벨로 렌더링"""
        if not spec.groups:
            self._summary_spec = None
            self._detail_scope = _SCOPE_SELECTED
            self.lbl_summary.set_toggleable(False)
            self.lbl_summary.setTextFormat(Qt.TextFormat.PlainText)
            self.lbl_summary.setText("")
            self.lbl_summary.setToolTip("")
            self.lbl_summary.setVisible(False)
            return
        if len(spec.groups) < 2:
            self._detail_scope = _SCOPE_SELECTED
        self._summary_spec = spec
        self._render_summary_view(spec, self._palette)

    def update_shortcut_tooltips(
        self,
        *,
        logs_key: str,
    ) -> None:
        """단축키 설정 변경을 하단 버튼 툴팁의 단축키 표기에 반영"""
        self.btn_logs.setToolTip(format_tooltip_with_shortcut(_LOGS_TOOLTIP_BASE, logs_key))

    def set_encode_status(self, status: EncodeChipStatus) -> None:
        """인코딩 배치 상태를 칩에 반영. 배치가 없으면 칩을 숨김"""
        self.encode_chip.set_status(status)

    def set_status_text(self, text: str, tooltip: str = "") -> None:
        """진행 상태 안내 문구와 툴팁을 갱신하고 빈 문자열이면 보조 줄을 숨김. 툴팁은 문구를 바꿀 때마다 새로 설정"""
        self.lbl_status.setText(text)
        self.lbl_status.setToolTip(tooltip)
        self.lbl_status.setVisible(bool(text))

    def _other_progress_active(self) -> bool:
        """일반 작업이나 화질 분석이 같은 진행 막대나 상태 줄을 쓰는 중인지"""
        return self._busy or bool(self._frame_progress_text)

    def active_reevaluation_percent(self) -> int:
        """재계산 진행 막대가 지금까지 그린 퍼센트, 재계산 중이 아니면 0"""
        return self._reevaluation_percent if self._reevaluation_active else 0

    def set_reevaluation_progress(
        self, percent: int, remaining: str = "", tooltip: str = ""
    ) -> None:
        """판별 기준 재계산 진행을 하단 상태 줄과 진행 막대에 표시

        - 일반 작업이나 화질 분석이 진행 중이면 그 표시를 덮지 않고, 그 작업이 끝난 뒤 이어서 그린다
        - 표시를 시작할 때 보이던 안내 문구는 저장해 두었다가 정리할 때 되돌려, 복원 안내 같은 문구가 사라지지 않게 한다
        - 진행 중에 다른 작업이 새 안내를 띄우면 그 문구를 덮지 않고, 정리할 때도 그 새 문구를 그대로 둔다
        """
        if not self._reevaluation_active:
            self._pre_reevaluation_status = None
            if not self._other_progress_active():
                # - 다른 작업의 진행 문구는 그 작업이 끝나며 지워지므로 되살리지 않음
                self._pre_reevaluation_status = (
                    self.lbl_status.text(),
                    self.lbl_status.toolTip(),
                )
                self.set_status_text(REEVALUATION_STATUS_TEXT, tooltip)
        self._reevaluation_active = True
        self._reevaluation_percent = max(0, min(percent, _PROGRESS_MAX_PERCENT))
        self._reevaluation_remaining = remaining
        self._reevaluation_tooltip = tooltip
        self._apply_reevaluation_display()

    def clear_reevaluation_progress(self) -> None:
        """재계산 진행 표시를 지우고, 덮어쓰기 전 안내가 있으면 되돌리며, 다른 작업이 막대를 쓰는 중이면 그 표시는 건드리지 않음"""
        if not self._reevaluation_active:
            return
        had_focus_text = self.lbl_status.text() == REEVALUATION_STATUS_TEXT
        previous_status = self._pre_reevaluation_status
        self._pre_reevaluation_status = None
        self._reevaluation_active = False
        self._reevaluation_percent = 0
        self._reevaluation_remaining = ""
        self._reevaluation_tooltip = ""
        if had_focus_text and not self._other_progress_active():
            if previous_status is None:
                self.set_status_text("")
            else:
                self.set_status_text(previous_status[0], previous_status[1])
        if not self._other_progress_active():
            self.progress_bar.setVisible(False)
            self.progress_bar.setValue(0)
            self.progress_bar.setFormat("")
            self.progress_bar.setToolTip("")

    def _apply_reevaluation_display(self) -> None:
        """다른 작업이 막대를 쓰지 않을 때만 재계산 상태 줄과 진행 막대를 다시 그림

        - 상태 줄은 비었거나 이미 재계산 문구일 때만 다시 써서, 진행 중에 다른 작업이 띄운 오류, 중단, 알림 문구를 덮지 않음
        - 그런 새 문구가 들어오면 완료 때 되돌릴 문구를 비워 그 문구를 보존
        """
        if not self._reevaluation_active or self._other_progress_active():
            return
        if self.lbl_status.text() in ("", REEVALUATION_STATUS_TEXT):
            self.set_status_text(REEVALUATION_STATUS_TEXT, self._reevaluation_tooltip)
        else:
            self._pre_reevaluation_status = None
        self.progress_bar.setRange(0, _PROGRESS_MAX_PERCENT)
        self.progress_bar.setValue(self._reevaluation_percent)
        self.progress_bar.setFormat(
            f"%p%, {self._reevaluation_remaining}" if self._reevaluation_remaining else "%p%"
        )
        self.progress_bar.setToolTip(self._reevaluation_tooltip)
        self.progress_bar.setVisible(True)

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
        """화질 분석 또는 검은 여백 감지 진행 상태 줄, 진행 막대, 중단 버튼과 임시 작업 폴더, 남은 시간 툴팁 표시

        - 남은 시간은 긴 파일명이 잘려도 보이도록 상태 줄 대신 진행 막대 문구와 툴팁에 함께 둠
        - 툴팁은 임시 작업 폴더 줄 아래에 남은 시간 줄을 붙여 두 값을 한 번에 확인하게 함
        - 소수 진행을 받으면 막대를 세부 단계 단위로 채우고 퍼센트 문구는 소수 한 자리로 표시
        """
        prefix = CROP_SCAN_STATUS_PREFIX if crop_only else FRAME_ANALYSIS_STATUS_PREFIX
        text = f"{prefix} ({completed}/{total}) {filename}"
        if detail:
            text += f" / {detail}"
        self._frame_progress_text = text
        tooltip_lines = [f"임시 작업 폴더: {work_dir}"] if work_dir else []
        if remaining:
            tooltip_lines.append(remaining)
        tooltip = "\n".join(tooltip_lines)
        self.set_status_text(text, tooltip)
        if effective_completed is None:
            self.progress_bar.setRange(0, max(total, 1))
            self.progress_bar.setValue(completed)
            self.progress_bar.setFormat(f"%p%, {remaining}" if remaining else "%p%")
        else:
            self._set_fractional_progress(effective_completed, total, remaining)
        self.progress_bar.setToolTip(tooltip)
        self.progress_bar.setVisible(True)
        self.btn_frame_cancel.setAccessibleName(
            CROP_SCAN_CANCEL_NAME if crop_only else FRAME_ANALYSIS_CANCEL_NAME
        )
        self.btn_frame_cancel.setToolTip(CROP_SCAN_CANCEL_TIP if crop_only else FRAME_ANALYSIS_CANCEL_TIP)
        self.btn_frame_cancel.setVisible(True)

    def _set_fractional_progress(self, effective_completed: float, total: int, remaining: str) -> None:
        """소수 진행을 0~1000 위치로 반영해 영상 안에서도 막대가 조금씩 차게 함

        - 퍼센트 문구는 소수 한 자리까지 쓰고 소수부가 0이면 정수로 줄여 읽기 쉽게 함
        """
        span = max(total, 1)
        fraction = min(max(effective_completed / span, 0.0), _FRACTION_MAX)
        self.progress_bar.setRange(0, _FRACTION_SCALE)
        self.progress_bar.setValue(round(fraction * _FRACTION_SCALE))
        percent = f"{fraction * _PROGRESS_MAX_PERCENT:.{_PERCENT_DECIMALS}f}".rstrip("0").rstrip(".")
        percent_text = f"{percent}%"
        self.progress_bar.setFormat(f"{percent_text}, {remaining}" if remaining else percent_text)

    def set_frame_analysis_preparing(self, *, crop_only: bool = False) -> None:
        """캐시 적재를 기다리는 동안 준비 중 문구와 무한 진행 막대, 중단 버튼을 표시

        - 아직 대상 수를 알 수 없어 진행 막대를 무한 진행 상태로 두고 퍼센트 문구를 비움
        - 중단 버튼은 실행 전 대기만 풀 뿐이라 같은 접근성 이름과 툴팁을 씀
        """
        text = CROP_SCAN_PREPARING_TEXT if crop_only else FRAME_ANALYSIS_PREPARING_TEXT
        self._frame_progress_text = text
        self.set_status_text(text)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat("")
        self.progress_bar.setToolTip("")
        self.progress_bar.setVisible(True)
        self.btn_frame_cancel.setAccessibleName(
            CROP_SCAN_CANCEL_NAME if crop_only else FRAME_ANALYSIS_CANCEL_NAME
        )
        self.btn_frame_cancel.setToolTip(CROP_SCAN_CANCEL_TIP if crop_only else FRAME_ANALYSIS_CANCEL_TIP)
        self.btn_frame_cancel.setVisible(True)

    def clear_frame_analysis_progress(self) -> None:
        """화질 분석 진행 표시를 지우고, 남아 있는 진행 문구만 비움"""
        self.progress_bar.setVisible(False)
        self.progress_bar.setValue(0)
        self.progress_bar.setToolTip("")
        self.btn_frame_cancel.setVisible(False)
        self.btn_frame_cancel.setAccessibleName(FRAME_ANALYSIS_CANCEL_NAME)
        self.btn_frame_cancel.setToolTip(FRAME_ANALYSIS_CANCEL_TIP)
        if self._frame_progress_text and self.lbl_status.text() == self._frame_progress_text:
            self.set_status_text("")
        self._frame_progress_text = ""
        # - 화질 분석이 막대를 놓았으니 미뤄 둔 재계산 진행을 이어서 그림
        self._apply_reevaluation_display()

    def set_progress(self, value: int, detail: str = "", tooltip: str = "") -> None:
        """진행률 값, 막대 안 문구, 툴팁을 설정하며 무한 진행 상태를 해제"""
        self.progress_bar.setRange(0, _PROGRESS_MAX_PERCENT)
        self.progress_bar.setValue(value)
        self.progress_bar.setFormat(detail)
        self.progress_bar.setToolTip(tooltip)

    def set_progress_pending(self) -> None:
        """완료 개수를 아직 알 수 없는 구간을 무한 진행 막대로 표시"""
        self.progress_bar.setRange(0, 0)

    def set_busy(self, busy: bool, status_msg: str = "") -> None:
        """작업 진행 여부에 따라 프로그레스 바 가시성, 버튼 활성화 상태 및 상태 메시지를 갱신"""
        self._busy = busy
        self.progress_bar.setVisible(busy)
        if not busy:
            self.progress_bar.setValue(0)
        if status_msg:
            self.set_status_text(status_msg)
        elif not busy:
            self._clear_busy_status_text()
        self._busy_status_text = status_msg if busy else ""
        # - 일반 작업이 막대를 놓은 뒤 미뤄 둔 재계산 진행을 이어서 그림
        if not busy:
            self._apply_reevaluation_display()

    def _clear_busy_status_text(self) -> None:
        """바쁨 상태 문구가 그대로 남아 있을 때만 지움. 다른 작업이 설정한 완료, 취소 문구는 보존"""
        if self._busy_status_text and self.lbl_status.text() == self._busy_status_text:
            self.set_status_text("")

    def showEvent(self, event: QShowEvent | None) -> None:
        """글꼴이 적용된 뒤 요약과 상태 줄을 모두 담을 높이를 확보"""
        self._reserve_text_height()
        super().showEvent(event)

    def _reserve_text_height(self) -> None:
        """요약과 상태 줄이 모두 보일 때의 높이를 텍스트 영역 최소 높이로 잡아, 문구와 요약 표시 여부에 따라 바 높이가 바뀌지 않게 함"""
        self._text_slot.setMinimumHeight(
            self.lbl_summary.sizeHint().height()
            + _TEXT_LINE_SPACING
            + self.lbl_status.fontMetrics().height()
        )

    def apply_theme(self, palette: ThemePalette) -> None:
        """활성 테마 팔레트에 맞춰 버튼 아이콘 및 요약 라벨 색상을 갱신"""
        self._palette = palette
        self._reserve_text_height()
        self.progress_bar.set_palette(palette)
        if self._summary_spec is not None and self._summary_spec.groups:
            self._render_summary_view(self._summary_spec, palette)
        set_button_icon(
            self.btn_logs,
            "file-text",
            palette=palette,
            size=15,
            pad_right=0,
        )
        set_button_icon(
            self.btn_frame_cancel,
            "x-circle",
            palette=palette,
            size=15,
            pad_right=0,
        )

"""상단 핵심 지표 카드와 대시보드 레이아웃 위젯 모듈"""

from PyQt6.QtCore import QEvent, QObject, QSize, Qt
from PyQt6.QtGui import QMouseEvent, QWheelEvent
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.core.config import SAVINGS_BASIS_ENCODE
from src.core.formatting import format_duration_ko
from src.core.models import MB_PER_GB, SavingsSummary, SummaryReport, VideoEvaluation
from src.core.smart_action import SmartAction
from src.gui.widgets.edge_fade_overlay import (
    HorizontalEdgeFadeOverlay,
    sync_edge_overlay_from_scrollbar,
)

_DASHBOARD_MIN_WIDTH_PX = 240
_CARD_SPACING_PX = 10
_CARD_MIN_WIDTH_PX = 180
_WHEEL_ANGLE_DIVISOR = 120
_WHEEL_STEP_PX = 48
# - 제외로 줄어든 예상 시간이 이보다 짧으면 표시에 단축 없음으로 적음
_MIN_EXCLUDED_SAVED_SEC: float = 1.0
# - 재계산 중 이전 기준 수치를 유지한 채 흐리게 보이는 불투명도
_REEVALUATING_OPACITY: float = 0.55
_NORMAL_OPACITY: float = 1.0
CALC_BADGE_TEXT: str = "계산 중"
CALC_BADGE_TIP: str = "판별 기준을 다시 계산하는 동안 이전 결과를 보여 줍니다."


def _set_label_opacity(label: QLabel, opacity: float) -> None:
    """라벨에 불투명도 효과를 적용해 재계산 중 이전 수치를 흐리게 표시"""
    effect = label.graphicsEffect()
    if not isinstance(effect, QGraphicsOpacityEffect):
        effect = QGraphicsOpacityEffect(label)
        label.setGraphicsEffect(effect)
    effect.setOpacity(opacity)


def _preserved_reason_lines(evaluations: list[VideoEvaluation]) -> list[str]:
    """원본 보존 영상을 판정 사유별로 센 줄. 0건인 사유는 넣지 않음"""
    counts: dict[SmartAction, int] = {}
    for ev in evaluations:
        if not ev.is_encode_target:
            counts[ev.smart_action] = counts.get(ev.smart_action, 0) + 1
    return [
        f"• {action.reason_label}: {counts[action]:,}개"
        for action in SmartAction
        if counts.get(action, 0) > 0
    ]


def _savings_basis_label(basis: str) -> str:
    """분당 절약의 작업 시간 기준 표기"""
    return "예상 인코딩 시간 1분당" if basis == SAVINGS_BASIS_ENCODE else "재생 시간 1분당"


class BentoCard(QFrame):
    """상단 대시보드의 개별 지표를 표시하는 카드 위젯"""

    def __init__(
        self,
        title: str,
        initial_value: str = "-",
        initial_sub: str = "",
        highlight: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("BentoCardHighlight" if highlight else "BentoCard")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(4)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("CardTitle")

        # - 재계산 중에만 제목 줄 오른쪽에 뜨는 배지, 숨겨도 폭을 유지해 카드 폭이 흔들리지 않게 함
        self.calc_badge = QLabel(CALC_BADGE_TEXT)
        self.calc_badge.setObjectName("CardCalcBadge")
        self.calc_badge.setToolTip(CALC_BADGE_TIP)
        badge_policy = self.calc_badge.sizePolicy()
        badge_policy.setRetainSizeWhenHidden(True)
        self.calc_badge.setSizePolicy(badge_policy)
        self.calc_badge.setVisible(False)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        title_row.addWidget(self.title_label)
        title_row.addStretch(1)
        title_row.addWidget(self.calc_badge, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.value_label = QLabel(initial_value)
        self.value_label.setObjectName(
            "CardValueHighlight" if highlight else "CardValue"
        )

        self.sub_label = QLabel(initial_sub)
        self.sub_label.setObjectName("CardSubtext")
        self.sub_label.setWordWrap(False)

        layout.addLayout(title_row)
        layout.addWidget(self.value_label)
        layout.addWidget(self.sub_label)

    def set_reevaluating(self, active: bool) -> None:
        """재계산 중이면 배지를 띄우고 이전 수치를 흐리게, 끝나면 원래 불투명도로 복구"""
        self.calc_badge.setVisible(active)
        opacity = _REEVALUATING_OPACITY if active else _NORMAL_OPACITY
        _set_label_opacity(self.value_label, opacity)
        _set_label_opacity(self.sub_label, opacity)

    @property
    def reevaluating(self) -> bool:
        """이 카드가 재계산 중 표시 상태인지 여부"""
        return not self.calc_badge.isHidden()

    def minimumSizeHint(self) -> QSize:
        """텍스트가 잘리지 않도록 라벨 폭을 최소 폭에 반영하고, 부족한 폭은 대시보드 가로 스크롤로 처리"""
        hint = super().minimumSizeHint()
        return QSize(max(hint.width(), _CARD_MIN_WIDTH_PX), hint.height())

    def update_content(
        self, value: str, subtext: str = "", tooltip: str = ""
    ) -> None:
        """카드의 주 수치, 보조 설명 및 툴팁 갱신"""
        self.value_label.setText(value)
        self.sub_label.setText(subtext)
        if tooltip:
            self.setToolTip(tooltip)


class BentoDashboard(QWidget):
    """핵심 지표 카드를 수평으로 배치하고 SummaryReport 데이터를 표시하는 대시보드 위젯"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll_area = QScrollArea(self)
        self._scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._content = QWidget()
        grid = QHBoxLayout(self._content)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(_CARD_SPACING_PX)

        self.card_files = BentoCard("인코딩 대상")
        self.card_net_saved = BentoCard("예상 순 용량 절약", highlight=True)
        self.card_workload = BentoCard("인코딩 예상 시간")
        self.card_excluded = BentoCard("제외된 과화질")

        for card in (
            self.card_files,
            self.card_net_saved,
            self.card_workload,
            self.card_excluded,
        ):
            grid.addWidget(card, stretch=1)

        self._scroll_area.setWidget(self._content)
        outer.addWidget(self._scroll_area)

        viewport = self._scroll_area.viewport()
        self._fade_overlay = (
            HorizontalEdgeFadeOverlay(viewport, lambda p: p.bg_base)
            if viewport is not None
            else None
        )
        self._drag_origin_x: int | None = None
        self._drag_scroll_start = 0
        self._dragging = False

        if viewport is not None:
            viewport.installEventFilter(self)
        h_bar = self._scroll_area.horizontalScrollBar()
        if h_bar is not None:
            h_bar.valueChanged.connect(self._sync_fade_overlay)
            h_bar.rangeChanged.connect(self._sync_fade_overlay)

        self.reset()
        self._sync_fade_overlay()

    def minimumSizeHint(self) -> QSize:
        """창 폭 축소 시 대시보드가 가로 최소 크기를 가로막지 않도록 축소된 최소 폭 반환"""
        return QSize(_DASHBOARD_MIN_WIDTH_PX, self._content.minimumSizeHint().height())

    def sizeHint(self) -> QSize:
        """4개 카드가 모두 보이는 기본 권장 크기 반환"""
        return self._content.sizeHint()

    def _sync_fade_overlay(self) -> None:
        sync_edge_overlay_from_scrollbar(
            self._fade_overlay, self._scroll_area.horizontalScrollBar()
        )

    def _handle_wheel_scroll(self, event: QWheelEvent) -> bool:
        h_bar = self._scroll_area.horizontalScrollBar()
        if h_bar is None or h_bar.maximum() <= h_bar.minimum():
            return False
        px_delta = event.pixelDelta().x()
        ang_delta = event.angleDelta().x() or event.angleDelta().y()
        if px_delta != 0:
            step = -px_delta
        elif ang_delta != 0:
            step = round(-ang_delta * _WHEEL_STEP_PX / _WHEEL_ANGLE_DIVISOR)
        else:
            return False
        if step == 0:
            return False
        h_bar.setValue(h_bar.value() + step)
        event.accept()
        return True

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """뷰포트 크기 동기화, 휠 가로 스크롤, 드래그 패닝 처리"""
        viewport = self._scroll_area.viewport()
        if a0 is not viewport or a1 is None or viewport is None:
            return super().eventFilter(a0, a1)

        ev_type = a1.type()
        if ev_type in (QEvent.Type.Resize, QEvent.Type.Show):
            if self._fade_overlay is not None:
                self._fade_overlay.setGeometry(viewport.rect())
                self._fade_overlay.raise_()
            self._sync_fade_overlay()
            return False

        if ev_type == QEvent.Type.Wheel and isinstance(a1, QWheelEvent):
            return self._handle_wheel_scroll(a1)

        h_bar = self._scroll_area.horizontalScrollBar()
        if h_bar is None:
            return False

        if ev_type == QEvent.Type.MouseButtonPress and isinstance(a1, QMouseEvent):
            if a1.button() == Qt.MouseButton.LeftButton and h_bar.maximum() > h_bar.minimum():
                self._drag_origin_x = int(a1.position().x())
                self._drag_scroll_start = h_bar.value()
                self._dragging = False
            return False

        if ev_type == QEvent.Type.MouseMove and isinstance(a1, QMouseEvent):
            if self._drag_origin_x is not None:
                dx = int(a1.position().x()) - self._drag_origin_x
                if not self._dragging and abs(dx) >= QApplication.startDragDistance():
                    self._dragging = True
                    viewport.setCursor(Qt.CursorShape.ClosedHandCursor)
                if self._dragging:
                    h_bar.setValue(self._drag_scroll_start - dx)
                    a1.accept()
                    return True
            return False

        if ev_type == QEvent.Type.MouseButtonRelease and isinstance(a1, QMouseEvent):
            if self._drag_origin_x is not None:
                was_dragging = self._dragging
                self._drag_origin_x = None
                self._dragging = False
                viewport.unsetCursor()
                if was_dragging:
                    a1.accept()
                    return True
            return False

        return super().eventFilter(a0, a1)

    def set_reevaluating(self, active: bool) -> None:
        """4개 카드의 재계산 중 배지와 흐림 표시를 일괄 전환"""
        for card in (
            self.card_files,
            self.card_net_saved,
            self.card_workload,
            self.card_excluded,
        ):
            card.set_reevaluating(active)

    def reset(self) -> None:
        """대시보드 4개 핵심 지표 카드를 초기 대기 상태로 초기화"""
        self.card_files.update_content(
            "-",
            "폴더 분석 대기 중",
            tooltip=(
                "인코딩 대상과 원본 보존 영상 수입니다.\n"
                "• 인코딩 대상: 과화질, 키프레임 간격 초과, 축소 인코딩 등으로 다시 인코딩할 영상\n"
                "• 원본 보존: 화질이 적정하거나 절약 효과가 작아 원본을 그대로 두는 영상"
            ),
        )
        # - 분석 전에는 측정값이 없으므로 0이 아니라 "-"로 표시해 실제 0과 구분
        self.card_net_saved.update_content(
            "-",
            "과화질 절약 − 키프레임 인코딩 증가",
            tooltip=(
                "과화질 인코딩 절약(+)에서 키프레임 인코딩 증가분(-)을 뺀 순 절약량입니다.\n"
                "• 과화질(-MB): 화질 기준값으로 인코딩해 과도한 비트레이트를 낮춥니다.\n"
                "• 키프레임 인코딩 증가(-MB): 비트레이트는 낮지만 구간 이동이 느린 영상은 키프레임 인코딩으로 용량이 소폭 늘 수 있습니다."
            ),
        )
        self.card_workload.update_content(
            "-",
            "대상 재생 길이 집계 대기",
            tooltip=(
                "인코딩 대상만 동시에 인코딩한다고 가정한 예상 시간입니다.\n"
                "• 영상별 예상 시간을 빈 슬롯에 차례로 배정하므로, 가장 긴 영상 하나가 전체 시간을 정할 수 있습니다.\n"
                "• 인코딩 전 품질 측정을 쓰는 영상은 측정 시간도 함께 더합니다."
            ),
        )
        self.card_excluded.update_content(
            "-",
            "제외 영상 집계 대기",
            tooltip=(
                "과화질이지만 절약 효과가 작아 인코딩에서 자동으로 제외한 영상입니다.\n"
                "• 절약 미달: 예상 절약량이 최소 총 절약량 미만인 영상\n"
                "• 분당 미달: 분당 최소 절약량 미만이라 재생 시간 대비 절약이 적은 영상\n"
                "• 제외한 영상 수와, 제외로 줄어든 예상 시간, 포기한 절약 용량을 보여 줍니다."
            ),
        )

    def update_from_report(self, report: SummaryReport) -> None:
        """SummaryReport 평가 결과를 바탕으로 4개 핵심 지표 카드를 일괄 갱신"""
        reason_lines = _preserved_reason_lines(report.evaluations)
        self.card_files.update_content(
            f"{report.encoded_count:,}개",
            f"전체 {report.total_count:,}개, 보존 {report.passed_count:,}개",
            tooltip="\n".join(
                [
                    f"인코딩 대상: {report.encoded_count:,}개 (과화질, 키프레임, 축소 인코딩 포함)",
                    f"원본 보존: {report.passed_count:,}개",
                    *reason_lines,
                ]
            ),
        )

        orig_gb = report.total_orig_mb / MB_PER_GB
        after_gb = report.total_expected_after_mb / MB_PER_GB
        net_gb = report.net_saved_mb / MB_PER_GB
        # - 순 변화가 늘어난 경우 음수 "절약" 대신 "증가"로 표기해 방향을 오해하지 않게 함
        if report.net_saved_mb < 0:
            net_text = f"{abs(net_gb):,.2f} GB 증가 ({abs(report.net_saved_pct):.1f}%)"
        else:
            net_text = f"{net_gb:,.2f} GB 절약 ({report.net_saved_pct:.1f}%)"
        self.card_net_saved.update_content(
            net_text,
            f"{orig_gb:,.2f} → {after_gb:,.2f} GB",
            tooltip=(
                f"현재 총 용량: {report.total_orig_mb:,.1f} MB ({orig_gb:,.2f} GB)\n"
                f"인코딩 후 예상: {report.total_expected_after_mb:,.1f} MB ({after_gb:,.2f} GB)\n"
                f"과화질 인코딩 절약: +{report.gross_saved_mb:,.1f} MB / "
                f"키프레임 인코딩 증가: -{report.keyframe_increase_mb:,.1f} MB\n"
                f"순 절약: {report.net_saved_mb:,.1f} MB ({report.net_saved_pct:.1f}%)\n"
                "※ 과화질은 화질 기준값 인코딩으로 용량을 줄이고(+), 키프레임 인코딩은 구간 이동 성능을 위해 소폭 증가(-)할 수 있습니다."
            ),
        )

        summary = report.savings_summary
        play_dur = format_duration_ko(summary.encode_duration_sec)
        self._update_workload_card(report, play_dur, summary)
        self._update_excluded_card(report, summary)

    def _update_workload_card(
        self, report: SummaryReport, play_dur: str, summary: SavingsSummary
    ) -> None:
        """인코딩 예상 시간 카드의 값, 보조 줄, 툴팁 갱신"""
        exempt_note = (
            f"\n대용량 절약 예외: {summary.exempt_saved_mb:.0f} MB 이상"
            if summary.exempt_saved_mb > 0
            else "\n대용량 절약 예외: 사용 안 함"
        )
        if report.encoded_count <= 0:
            self.card_workload.update_content(
                "-",
                "인코딩 대상 없음",
                tooltip="인코딩 대상이 없어 예상 시간을 계산하지 않았습니다.",
            )
            return
        est_str = format_duration_ko(report.total_estimated_encode_sec)
        measurement_str = format_duration_ko(report.measurement_estimate_sec)
        lines = [f"동시 인코딩 {report.concurrent_slots:,}개를 가정한 예상 시간입니다."]
        if report.measurement_estimate_sec > 0:
            lines.append(f"인코딩 전 품질 측정 약 {measurement_str}을 포함합니다.")
        lines.extend(
            [
                f"영상별 예상 시간 합계: {format_duration_ko(report.estimated_encode_sum_sec)} (동시 인코딩 미반영)",
                f"대상 재생 길이: {play_dur}",
                f"분당 절약: {report.savings_rate_mb_per_min:.1f} MB/분 "
                f"({_savings_basis_label(report.savings_rate_basis)})",
                f"적용 기준: 총 {summary.min_saved_mb:.1f} MB, "
                f"분당 {summary.min_mb_per_min:.1f} MB/분 이상{exempt_note}",
            ]
        )
        self.card_workload.update_content(
            f"약 {est_str}",
            f"재생 {play_dur}, 절약량 {report.savings_rate_mb_per_min:.1f} MB/분",
            tooltip="\n".join(lines),
        )

    def _update_excluded_card(self, report: SummaryReport, summary: SavingsSummary) -> None:
        """제외된 과화질 카드의 값, 보조 줄, 툴팁 갱신"""
        if summary.excluded_over_count <= 0:
            self.card_excluded.update_content(
                "0개",
                "제외 영상 없음",
                tooltip="절약, 분당 절약 미달로 인코딩에서 제외한 과화질 영상이 없습니다.",
            )
            return
        saved_sec = report.excluded_saved_sec
        if saved_sec < _MIN_EXCLUDED_SAVED_SEC:
            saved_text = "단축 없음"
            reduction_text = "줄지 않습니다"
        else:
            saved_dur = format_duration_ko(saved_sec)
            saved_text = f"{saved_dur} 단축"
            reduction_text = f"{saved_dur} 짧아집니다"
        self.card_excluded.update_content(
            f"{summary.excluded_over_count:,}개",
            f"{saved_text}, {summary.excluded_over_potential_saved_mb:,.1f} MB 포기",
            tooltip="\n".join(
                [
                    f"절약, 분당 절약 미달로 인코딩에서 제외한 과화질 {summary.excluded_over_count:,}개입니다.",
                    f"• 단축: 이 영상들을 인코딩 대상에 넣었을 때보다 예상 시간이 {reduction_text}"
                    f"(동시 인코딩 {report.concurrent_slots:,}개 반영).",
                    f"• 제외한 영상의 재생 길이: {format_duration_ko(summary.excluded_over_duration_sec)}",
                    f"• 절약 미달: {summary.low_saved_count:,}개 (< {summary.min_saved_mb:.1f} MB)",
                    f"• 분당 미달: {summary.low_per_min_count:,}개 (< {summary.min_mb_per_min:.1f} MB/분)",
                ]
            ),
        )

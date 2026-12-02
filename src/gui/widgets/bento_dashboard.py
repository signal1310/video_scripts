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

from src.core.formatting import format_duration_ko
from src.core.models import MB_PER_GB, SummaryReport
from src.gui.widgets.edge_fade_overlay import (
    HorizontalEdgeFadeOverlay,
    sync_edge_overlay_from_scrollbar,
)

_DASHBOARD_MIN_WIDTH_PX = 240
_CARD_SPACING_PX = 10
_CARD_MIN_WIDTH_PX = 180
_WHEEL_ANGLE_DIVISOR = 120
_WHEEL_STEP_PX = 48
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

        self.card_files = BentoCard("전체 대상 영상")
        self.card_net_saved = BentoCard("예상 순 용량 절약", highlight=True)
        self.card_workload = BentoCard("인코딩 작업 분량 (재생 길이)")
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
            "0개",
            "폴더 분석 대기 중",
            tooltip=(
                "분석한 영상 중 인코딩 대상(이동)과 원본 보존 파일 수입니다.\n"
                "• 과화질: 최적 비트레이트보다 용량이 과도해 눈에 띄는 화질 손실 없이 줄일 수 있는 영상\n"
                "• 키프레임 인코딩: 구간 이동이 끊기지 않도록 키프레임 간격을 1초로 인코딩하는 영상"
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
            "실제 처리 길이 집계 대기",
            tooltip=(
                "파일 용량(MB)이 아니라, 실제로 인코딩할 영상들의 총 재생 길이(작업량)입니다.\n"
                "인코딩 예상 시간과 분당 절약(MB/분)을 가늠할 때 참고하세요."
            ),
        )
        self.card_excluded.update_content(
            "-",
            "제외분 절약 가능 -",
            tooltip=(
                "과화질이지만 절약 효과가 작아 인코딩에서 자동으로 제외한 파일입니다.\n"
                "• 절약 미달: 예상 절약량이 '최소 총 절약량' 미만인 파일\n"
                "• 분당 미달: '분당 최소 절약량' 미만이라 재생 시간 대비 절약이 적은 파일\n"
                "• 상단 값(N분 절약)은 이 파일들을 건너뛰어 아낀 작업 길이입니다."
            ),
        )

    def update_from_report(self, report: SummaryReport) -> None:
        """SummaryReport 평가 결과를 바탕으로 4개 핵심 지표 카드를 일괄 갱신"""
        self.card_files.update_content(
            f"총 {report.total_count:,}개",
            f"인코딩 {report.encoded_count:,}개, 보존 {report.passed_count:,}개",
            tooltip=(
                f"전체 분석 영상 {report.total_count:,}개 중 인코딩 대상 요약입니다.\n"
                f"• 인코딩 대상: {report.encoded_count:,}개 (과화질, 키프레임, 축소 인코딩 포함)\n"
                f"• 원본 보존: {report.passed_count:,}개 (적정, 분당 미달, 예외 규칙 포함)"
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
        workload_dur = format_duration_ko(summary.encode_duration_sec)
        est_encode_str = format_duration_ko(report.total_estimated_encode_sec)
        exempt_note = (
            f"\n대용량 절약 예외: {summary.exempt_saved_mb:.0f} MB 이상"
            if summary.exempt_saved_mb > 0
            else "\n대용량 절약 예외: 사용 안 함"
        )
        workload_sub = (
            f"인코딩 예상 시간 {est_encode_str}, {report.encode_avg_mb_per_min:.1f} MB/분"
            if report.total_estimated_encode_sec > 0
            else f"평균 분당 절약 {report.encode_avg_mb_per_min:.1f} MB/분, {report.encoded_count:,}개"
        )
        self.card_workload.update_content(
            workload_dur,
            workload_sub,
            tooltip=(
                f"실제로 인코딩할 영상 {report.encoded_count:,}개의 총 재생 길이(작업량): {workload_dur}\n"
                f"• 예상 인코딩 시간: 약 {est_encode_str} "
                "(설정된 목표 코덱, 1080p 기준 배속 및 해상도, FPS 작업량 배수 반영, 분석 시간이 아님)\n"
                f"• 평균 분당 절약: {report.encode_avg_mb_per_min:.1f} MB/분 "
                "(재생 길이 1분당 순 용량 절약량)\n"
                f"• 적용 기준: 총 {summary.min_saved_mb:.1f} MB, "
                f"분당 {summary.min_mb_per_min:.1f} MB/분 이상{exempt_note}"
            ),
        )

        excluded_dur = format_duration_ko(summary.excluded_over_duration_sec)
        self.card_excluded.update_content(
            f"{excluded_dur} 절약",
            f"제외분 절약 가능 +{summary.excluded_over_potential_saved_mb:,.1f} MB",
            tooltip=(
                f"절약, 분당 절약 미달로 인코딩에서 제외한 과화질 {summary.excluded_over_count:,}개입니다.\n"
                f"• 절약한 작업 길이: {excluded_dur} / 제외분 절약 가능: {summary.excluded_over_potential_saved_mb:,.1f} MB\n"
                f"• 절약 미달: {summary.low_saved_count:,}개 (< {summary.min_saved_mb:.1f} MB)\n"
                f"• 분당 미달: {summary.low_per_min_count:,}개 (< {summary.min_mb_per_min:.1f} MB/분)"
            ),
        )

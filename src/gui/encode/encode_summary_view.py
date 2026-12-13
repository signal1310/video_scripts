"""인코딩 창 요약 탭: 시작 전 브리핑, 진행 중 대조, 완료 후 성적표와 영상 변환 트리

- 시작 전에는 배치 요약 카드(강조 타일 하나와 보조 두 줄), 원본 교체 경고, 인코딩 태그 안내, 영상 변환 트리, 설정 링크 하나를 보여 줌
- 진행 중에는 상태 분포 칩, 완료분 절약 대조, 현재/평균 속도, 주의 안내, 진행 배지를 보여 줌
- 완료 후에는 성적 카드와 주의 상자를 앞에 두고 시작 때 카드를 한 줄로 접어, 남는 높이를 영상 변환 트리에 넘김
- 색은 팔레트 토큰만 쓰고, 문구는 docs/terminology/encode.md 4절이 기준 정의
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.core.config import RESULT_POLICY_REPLACE
from src.core.encode.encode_batch_book import EncodeState
from src.core.encode.encode_impact import EncodeImpactSummary
from src.core.encode.encode_progress_values import (
    ResultRow,
    saved_summary_text,
    saved_totals,
    total_size_change_text,
)
from src.core.encode.encode_progress_view import speed_text
from src.core.encode.encode_summary import (
    AttentionBox,
    attention_text,
    brief_values,
    done_badge,
    done_count,
    final_speed_text,
    net_saved_grew,
    saving_text,
    status_chips,
    status_counts,
    target_count,
)
from src.core.encode_tag import ENCODE_TAG_MODE_HIDDEN, ENCODE_TAG_MODE_OFF, ENCODE_TAG_MODE_VISIBLE
from src.core.models import VideoEvaluation
from src.gui.encode.encode_attention_box import AttentionItemsBox
from src.gui.encode.encode_impact_tree import EncodeImpactTree, SummaryMedia
from src.gui.encode.encode_progress_chips import FilterChip
from src.gui.encode.encode_summary_brief import EncodeBriefCard, result_policy_label
from src.gui.encode.encode_summary_cards import BUTTON_PX, EncodeResultCard
from src.gui.styles.icons import create_icon_button, get_icon, set_button_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.theme import build_stylesheet
from src.gui.widgets.flow_layout import FlowLayout
from src.service.encode.encode_job import EncodeSettings

SECTION_TITLE: str = "인코딩으로 바뀌는 항목"
SECTION_SUBTITLE: str = "중복 포함, 해당 영상만 표시"
TAG_NOTICES: dict[str, str] = {
    ENCODE_TAG_MODE_VISIBLE: "결과에 인코딩 태그를 기록합니다. 설정에서 바꿀 수 있습니다.",
    ENCODE_TAG_MODE_HIDDEN: "결과에 숨은 기록만 남깁니다. 탐색기 태그 칸에는 보이지 않습니다. 설정에서 바꿀 수 있습니다.",
    ENCODE_TAG_MODE_OFF: (
        "결과에 인코딩 태그를 기록하지 않습니다. 이미 인코딩한 영상은 인코딩 이력으로만 가려냅니다. "
        "설정에서 바꿀 수 있습니다."
    ),
}
TAG_RECORD_LINES: dict[str, str] = {
    ENCODE_TAG_MODE_VISIBLE: "이 방식에서는 탐색기 태그와 숨은 기록, 인코딩 이력이 남습니다.",
    ENCODE_TAG_MODE_HIDDEN: "이 방식에서는 숨은 기록과 인코딩 이력이 남습니다. 탐색기 태그는 남지 않습니다.",
    ENCODE_TAG_MODE_OFF: "이 방식에서는 인코딩 이력만 남습니다. 탐색기 태그와 숨은 기록은 남지 않습니다.",
}
TAG_TERM_LINES: tuple[str, ...] = (
    "인코딩 태그: 이 프로그램이 인코딩한 결과임을 알리는 표시입니다. 같은 영상을 다시 인코딩하지 않도록 막는 데 씁니다.",
    "탐색기 태그: 파일 속성 창(Alt+Enter)의 태그 칸에 보이는 키워드입니다. 현재 이름은 {tag_name}입니다. 탐색기에서 검색하고 묶어 볼 수 있습니다.",
    "숨은 기록: 파일 안에 남기는 보이지 않는 기록입니다. 인코더, 품질값, 시각, 프로그램 버전이 들어 있으며, 탐색기에서 태그를 고쳐도 남습니다.",
    "인코딩 이력: 이 PC의 프로그램 데이터에 항상 남는 기록입니다.",
)
WARNING_TEMPLATE: str = "원본 {count}개가 결과 파일로 바뀝니다. 원본은 보관되지 않아 되돌릴 수 없습니다."
WARNING_ICON_NAME: str = "alert-triangle"
WARNING_ICON_SIZE: int = 18
SUMMARY_ICON_SIZE: int = 16
ATTENTION_ACCESSIBLE_NAME: str = "결과 탭 열기"
ATTENTION_TIP: str = "결과 탭으로 이동해 주의가 필요한 영상을 확인합니다."
RESULT_TAB_ICON: str = "file-text"
# - 완료 뒤 트리가 받는 최소 높이. 표 행 여덟 줄 남짓으로, 창이 작으면 페이지만 스크롤됨
TREE_MIN_HEIGHT_PX: int = 200


@dataclass(frozen=True, slots=True)
class EncodeStartPlan:
    """시작 전 브리핑과 영상 변환 트리에 필요한 값 묶음"""

    evaluations: tuple[VideoEvaluation, ...]
    paths: tuple[str, ...]
    summary: EncodeImpactSummary
    settings: EncodeSettings
    root_dir: str
    target_codec_label: str
    baseline_quality: float


class EncodeSummaryView(QWidget):
    """요약 탭 한 페이지. 시작 전 브리핑과 진행/완료 상태를 한 위젯에서 갱신"""

    settings_requested = pyqtSignal()
    results_requested = pyqtSignal()
    status_requested = pyqtSignal(str)

    def __init__(
        self,
        media: SummaryMedia,
        parent: QWidget | None = None,
        *,
        get_shortcuts: Callable[[], Mapping[str, str]],
    ) -> None:
        super().__init__(parent)
        self._media: SummaryMedia = media
        self._palette: ThemePalette | None = None
        self._plan: EncodeStartPlan | None = None
        self._status_chips: dict[str, FilterChip] = {}
        self.brief = EncodeBriefCard(self)
        self.brief.settings_requested.connect(self.settings_requested.emit)
        self.live_saving = self._build_live_label()
        self.live_speed = self._build_live_label()
        self.result = EncodeResultCard(self)
        self.status_host, self.status_flow = self._build_chip_host()
        self.attention, self.lbl_attention_icon, self.lbl_attention, self.btn_attention = self._build_attention()
        self.attention_box = AttentionItemsBox(self)
        self.attention_box.status_requested.connect(self.status_requested.emit)
        self.attention_box.results_requested.connect(self.results_requested.emit)
        self.warning_box, self.lbl_warning_icon, self.lbl_warning = self._build_warning_box()
        self.tag_label = self._build_tag_label()
        self.tree_head, self.lbl_section, self.lbl_subtitle, self.badge = self._build_tree_head()
        self.tree = EncodeImpactTree(self._media, self, get_shortcuts=get_shortcuts)
        self.tree.setVisible(False)
        self.tree.setMinimumHeight(TREE_MIN_HEIGHT_PX)
        self._finished: bool = False
        self._layout_body()

    def _layout_body(self) -> None:
        """브리핑 카드, 상태 칩, 경고, 태그, 트리를 위에서 아래로 배치

        - 남는 세로 공간은 트리만 받도록 스트레치를 트리에만 줌
        """
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._body_layout: QVBoxLayout = layout
        for widget in self._layout_widgets():
            layout.addWidget(widget)
        self.tree_head.setVisible(False)
        self._lay_out(finished=False)

    def _layout_widgets(self) -> tuple[QWidget, ...]:
        """배치에 참여하는 모든 위젯. `_lay_out`이 이 목록을 먼저 걷어 내고 다시 놓음"""
        return (
            self.brief,
            self.live_saving,
            self.live_speed,
            self.result,
            self.status_host,
            self.attention,
            self.attention_box,
            self.warning_box,
            self.tag_label,
            self.tree_head,
            self.tree,
        )

    def _lay_out(self, *, finished: bool) -> None:
        """완료 전과 완료 후의 위젯 순서를 정함. 남는 높이는 어느 쪽이든 트리가 받음

        - 완료 후: 성적 카드, 주의 상자, 상태 칩, 트리 순서로 쌓고 시작 때 카드는 맨 아래로 접어 둠
        - 완료 전: 기존 순서 그대로 두어 시작 대기와 진행 중 화면을 바꾸지 않음
        """
        if finished:
            order = (
                self.result,
                self.attention_box,
                self.status_host,
                self.tree_head,
                self.tree,
                self.brief,
            )
        else:
            order = (
                self.brief,
                self.live_saving,
                self.live_speed,
                self.status_host,
                self.attention,
                self.warning_box,
                self.tag_label,
                self.tree_head,
                self.tree,
                self.result,
                self.attention_box,
            )
        self._finished = finished
        self.brief.set_finished(finished)
        for widget in self._layout_widgets():
            self._body_layout.removeWidget(widget)
        for widget in order:
            self._body_layout.addWidget(widget, 1 if widget is self.tree else 0)

    def _build_live_label(self) -> QLabel:
        """진행 중과 완료 후에만 보이는 한 줄 값 라벨"""
        label = QLabel(self)
        label.setObjectName("EncodeSummaryLive")
        label.setWordWrap(True)
        label.setVisible(False)
        return label

    def _build_chip_host(self) -> tuple[QWidget, FlowLayout]:
        """칩을 담는 칸과 칸 폭에 맞춘 흐름 배치. 칩이 없으면 숨김"""
        host = QWidget(self)
        host.setVisible(False)
        return host, FlowLayout(host)

    def _build_tag_label(self) -> QLabel:
        """인코딩 태그 안내 문장 라벨"""
        label = QLabel(self)
        label.setWordWrap(True)
        return label

    def _build_tree_head(self) -> tuple[QWidget, QLabel, QLabel, QLabel]:
        """영상 변환 트리 제목 줄: 제목, 부제, 진행 배지"""
        head = QWidget(self)
        row = QHBoxLayout(head)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        section = QLabel(SECTION_TITLE, head)
        section.setObjectName("GroupHeaderTitle")
        subtitle = QLabel(SECTION_SUBTITLE, head)
        subtitle.setObjectName("EncodeSummarySubtitle")
        badge = QLabel(head)
        badge.setObjectName("EncodeSummaryBadge")
        row.addWidget(section)
        row.addWidget(subtitle)
        row.addStretch(1)
        row.addWidget(badge)
        return head, section, subtitle, badge

    def _build_attention(self) -> tuple[QFrame, QLabel, QLabel, QPushButton]:
        """주의 필요 배너와 그 안의 아이콘, 문구, 결과 탭 버튼을 만듦"""
        banner = QFrame(self)
        banner.setObjectName("EncodeAttentionBanner")
        row = QHBoxLayout(banner)
        row.setContentsMargins(10, 6, 8, 6)
        row.setSpacing(6)
        icon = QLabel(banner)
        icon.setFixedSize(WARNING_ICON_SIZE, WARNING_ICON_SIZE)
        text = QLabel(banner)
        text.setWordWrap(True)
        button = create_icon_button(
            banner,
            ATTENTION_TIP,
            self.results_requested.emit,
            accessible_name=ATTENTION_ACCESSIBLE_NAME,
            fixed_size=BUTTON_PX,
        )
        set_button_icon(button, RESULT_TAB_ICON, pad_right=0)
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(text, 1)
        row.addWidget(button)
        banner.setVisible(False)
        return banner, icon, text, button

    def _build_warning_box(self) -> tuple[QFrame, QLabel, QLabel]:
        """원본 교체 경고 상자와 그 안의 아이콘, 문구를 만듦"""
        box = QFrame(self)
        box.setObjectName("EncodeWarningBox")
        row = QHBoxLayout(box)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(8)
        icon = QLabel(box)
        icon.setFixedSize(WARNING_ICON_SIZE, WARNING_ICON_SIZE)
        text = QLabel(box)
        text.setObjectName("WarningHintLabel")
        text.setWordWrap(True)
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(text, 1)
        box.setVisible(False)
        return box, icon, text

    def set_plan(self, plan: EncodeStartPlan) -> None:
        """시작 전 브리핑으로 되돌리고 새 배치 값을 채움"""
        self._plan = plan
        values = brief_values(
            plan.evaluations,
            baseline_quality=plan.baseline_quality,
            encoder_label=plan.target_codec_label,
            result_policy_label=result_policy_label(plan.settings.result_policy),
        )
        self.brief.set_values(values, plan.evaluations)
        self.brief.setVisible(True)
        self.tree.set_summary(plan.summary, plan.evaluations, plan.root_dir, plan.target_codec_label)
        has_items = plan.summary.unknown_count > 0 or any(bucket.count > 0 for bucket in plan.summary.buckets)
        self.tree.setVisible(has_items)
        self.tree_head.setVisible(has_items)
        self._set_tag(plan.settings)
        self._set_warning(plan.settings, len(plan.evaluations))
        self.brief.set_settings_tip(
            baseline_quality=plan.baseline_quality,
            target_codec_label=plan.target_codec_label,
            settings=plan.settings,
        )
        self.result.setVisible(False)
        self.live_saving.setVisible(False)
        self.live_speed.setVisible(False)
        self.status_host.setVisible(False)
        self.attention.setVisible(False)
        self.attention_box.setVisible(False)
        self.badge.setVisible(False)
        self._lay_out(finished=False)
        self.set_brief_collapsed(False)

    def set_resumed(self) -> None:
        """작업 기록에서 이어서 시작한 배치는 브리핑 없이 상태 칩과 성적만 보여 줌"""
        self._plan = None
        self.brief.setVisible(False)
        self.result.setVisible(False)
        self.attention_box.setVisible(False)
        self.warning_box.setVisible(False)
        self.tag_label.setVisible(False)
        self.tree.setVisible(False)
        self.tree_head.setVisible(False)
        self.badge.setVisible(False)
        self._lay_out(finished=False)

    def set_live(
        self,
        items: Sequence[tuple[str, EncodeState, str]],
        results: Mapping[str, ResultRow],
        speed_summary: str,
        average_speed: float | None,
        elapsed_text: str,
        *,
        finished: bool,
        attention: AttentionBox | None = None,
    ) -> None:
        """진행 중 또는 완료 후 상태 분포, 절약 대조, 속도, 주의 안내, 진행 배지를 갱신

        - 완료 후에는 원본 교체 경고를 숨기고 최종 성적을 성적 카드로 옮기며, 시작 때 카드를 한 줄로 접음
        - attention을 넘기면 주의 상자를 그 값으로 채우고, 없으면 기존 한 줄 안내를 씀
        """
        counts = status_counts(items)
        self._refresh_status_chips(counts)
        self.status_host.setVisible(True)
        actual_mb, expected_mb = saved_totals(results.values())
        comparison = saved_summary_text(actual_mb, expected_mb)
        size_change = total_size_change_text(results.values()) if finished else ""
        self.live_saving.setText(saving_text(actual_mb, expected_mb, finished=finished, size_change=size_change))
        self.live_speed.setText(
            final_speed_text(elapsed_text, speed_text(average_speed)) if finished else speed_summary
        )
        if finished:
            self._set_finished_layout(size_change, elapsed_text, average_speed, comparison, attention)
        else:
            self.attention_box.setVisible(False)
            self.live_saving.setVisible(True)
            self.live_speed.setVisible(True)
            text = attention_text(counts)
            self.attention.setVisible(bool(text))
            self.lbl_attention.setText(text)
        self._set_net_saved(finished, results.values())
        if self._plan is not None:
            self.badge.setText(done_badge(done_count(items), target_count(items)))
            self.badge.setVisible(True)

    def _set_finished_layout(
        self,
        size_change: str,
        elapsed_text: str,
        average_speed: float | None,
        comparison: str,
        attention: AttentionBox | None,
    ) -> None:
        """완료 뒤 화면: 성적 카드를 맨 위에 세우고 시작 때 카드를 한 줄로 접음

        - 성적 카드에는 최종 용량 변화와 총 소요, 평균 배속을 줄마다 씀
        - 예상과 실제의 비교는 괄호 대신 용량 줄 툴팁에 담고, 원본 교체 경고와 인코딩 태그 문장은 화면에서 뺌
        - 완료로 넘어가는 첫 호출에서만 카드 순서를 바꾸고 시작 때 카드를 접음. 끝난 뒤 결과 재시도로 다시 불려도 사용자가 펼친 카드를 유지
        """
        was_finished = self._finished
        self.live_saving.setVisible(False)
        self.live_speed.setVisible(False)
        self.attention.setVisible(False)
        self.warning_box.setVisible(False)
        self.tag_label.setVisible(False)
        self._show_attention_box(attention)
        self.result.set_values(
            size_change=size_change,
            elapsed_text=elapsed_text,
            average_speed=average_speed,
            comparison=comparison,
        )
        self.result.setVisible(True)
        if not was_finished:
            self._lay_out(finished=True)
            self.set_brief_collapsed(True)

    def _show_attention_box(self, attention: AttentionBox | None) -> None:
        """주의 상자를 주어진 값으로 채우거나, 값이 없으면 숨김"""
        if attention is None:
            self.attention_box.setVisible(False)
            return
        self.attention_box.set_box(attention)

    @property
    def target_text(self) -> str:
        """브리핑 대상 줄에 보이는 대상 수 문구(예: 12개, 1/2개)"""
        return self.brief.target_text

    def set_excluded_count(self, included: int, total: int) -> None:
        """시작 전 대기열에서 제외한 영상 수를 반영해 대상 수를 다시 표시"""
        self.brief.set_excluded_count(included, total)

    def set_brief_collapsed(self, collapsed: bool) -> None:
        """시작 때 배치 요약 카드를 한 줄 요약으로 접거나 다시 펼침"""
        self.brief.set_collapsed(collapsed)

    def is_brief_collapsed(self) -> bool:
        """지금 시작 때 카드가 접혀 있는지"""
        return self.brief.is_collapsed()

    def compare_current(self) -> None:
        """현재 트리 영상의 전후 비교를 요청"""
        self.tree.compare_current()

    def apply_theme(self, palette: ThemePalette) -> None:
        """팔레트 토큰으로 카드, 목록, 칩, 설정 링크를 칠하고 경고 아이콘을 다시 그림"""
        self._palette = palette
        self.setStyleSheet(build_stylesheet(palette))
        icon = get_icon(WARNING_ICON_NAME, color=palette.fg_maxrate_warn, size=WARNING_ICON_SIZE)
        pixmap = icon.pixmap(WARNING_ICON_SIZE, WARNING_ICON_SIZE)
        self.lbl_warning_icon.setPixmap(pixmap)
        self.lbl_attention_icon.setPixmap(pixmap)
        set_button_icon(self.btn_attention, RESULT_TAB_ICON, palette=palette, size=SUMMARY_ICON_SIZE, pad_right=0)
        self.attention_box.apply_palette(palette)
        for chip in self._status_chips.values():
            chip.apply_palette(palette)
        self.brief.apply_theme(palette)
        self.result.apply_theme(palette)

    def _set_net_saved(self, finished: bool, rows: Iterable[ResultRow]) -> None:
        """완료 후에는 두 카드의 순 절약 타일을 최종 값으로 바꾸고, 결과가 없으면 새 배치의 초기 값으로 되돌림

        - 진행 중에는 예상 값을 그대로 둠
        """
        completed = list(rows)
        if not finished:
            return
        if not completed:
            self.brief.reset_net()
            self.result.reset_net()
            return
        actual_mb, _expected_mb = saved_totals(completed)
        delta_mb = 0.0 if actual_mb is None else actual_mb
        grew = net_saved_grew(delta_mb)
        self.brief.show_final_net(delta_mb, grew=grew)
        self.result.show_final_net(delta_mb, grew=grew)

    def _set_tag(self, settings: EncodeSettings) -> None:
        """태그 안내 문장과 툴팁을 기록 방식에 맞춤

        - 완료 뒤에는 이 문장을 화면에서 숨기고 트리 제목 툴팁에 함께 담음
        """
        self.tag_label.setText(TAG_NOTICES[settings.encode_tag_mode])
        terms = [line.format(tag_name=settings.encode_tag_name) for line in TAG_TERM_LINES]
        tooltip = "\n".join([TAG_RECORD_LINES[settings.encode_tag_mode], "", *terms])
        self.tag_label.setToolTip(tooltip)
        self.tree_head.setToolTip(f"{TAG_NOTICES[settings.encode_tag_mode]}\n{tooltip}")
        self.tag_label.setVisible(True)

    def _set_warning(self, settings: EncodeSettings, count: int) -> None:
        """원본 교체일 때만 경고 상자를 보이고 원본 개수를 넣음"""
        self.lbl_warning.setText(WARNING_TEMPLATE.format(count=count))
        self.warning_box.setVisible(settings.result_policy == RESULT_POLICY_REPLACE)

    def _refresh_status_chips(self, counts: Mapping[str, int]) -> None:
        """0개가 된 상태 칩을 지우고 남은 칩의 개수와 순서를 맞춤"""
        wanted = dict(status_chips(counts))
        for status in list(self._status_chips):
            if status not in wanted:
                chip = self._status_chips.pop(status)
                self.status_flow.removeWidget(chip)
                chip.hide()
                chip.deleteLater()
        for chip in self._status_chips.values():
            self.status_flow.removeWidget(chip)
        for status, count in wanted.items():
            chip = self._status_chips.get(status)
            if chip is None:
                chip = self._make_status_chip(status)
                self._status_chips[status] = chip
            chip.setText(f"{status} {count}")
            self.status_flow.addWidget(chip)

    def _make_status_chip(self, status: str) -> FilterChip:
        """상태 칩 하나를 만들고 누르면 그 상태의 탭이나 필터로 이동하게 함"""
        chip = FilterChip(status, self.status_host)
        chip.setCheckable(False)
        chip.setToolTip(f"{status} 상태 영상으로 이동합니다.")
        chip.clicked.connect(lambda _checked=False, key=status: self.status_requested.emit(key))
        if self._palette is not None:
            chip.apply_palette(self._palette)
        return chip

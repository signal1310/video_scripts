"""인코딩 진행 창의 위젯 배치: 머리글과 전체 조작 버튼, 시간 줄, 전체 막대, 하단 칸, 진행과 결과 탭 전환

- 위젯과 배치만 만들고, 상태 갱신과 조작 처리는 진행 창이 맡음
- 머리글 버튼은 생성 때 동작을 받아 연결함
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.gui.constants import CORNER_RADIUS_MEDIUM_PX, CORNER_RADIUS_SMALL_PX
from src.gui.encode.encode_pending_list import PendingQueueList
from src.gui.encode.encode_progress_banner import CloseBanner
from src.gui.encode.encode_progress_card import PROGRESS_STEPS
from src.gui.encode.encode_progress_chips import CardChips, SegmentSwitch
from src.gui.encode.encode_progress_panels import ResultList, TotalsPanel
from src.gui.encode.encode_summary_cards import CARD_RADIUS_PX
from src.gui.encode.encode_summary_view import EncodeSummaryView, SummaryMedia
from src.gui.styles.icons import create_icon_button, set_button_icon
from src.gui.styles.palettes import ThemePalette
from src.gui.styles.stylesheet import build_menu_qss, set_state_property

SUMMARY_TAB_TEXT: str = "요약"
PROGRESS_TAB_TEXT: str = "진행"
RESULT_TAB_TEMPLATE: str = "결과 {count}"
SUMMARY_TAB_INDEX: int = 0
PROGRESS_TAB_INDEX: int = 1
RESULT_TAB_INDEX: int = 2
IDLE_TEXT: str = "진행 중인 영상이 없습니다. 결과는 결과 탭에서 볼 수 있습니다."
HEADER_BUTTON_PX: int = 28
PRIMARY_BUTTON_WIDTH_PX: int = 44
# - 진행 창 위 조작 줄을 감싸는 알약의 둥글기. 높이 28px의 절반이라 눈금 밖 값을 씀
CAPSULE_RADIUS_PX: int = 14
# - 알약 안 버튼의 둥글기. 버튼 높이 26px의 절반에 맞춰 눈금 밖 값을 씀
CAPSULE_BUTTON_RADIUS_PX: int = 12
CAPSULE_MARGIN_PX: int = 1
OVERALL_BAR_HEIGHT_PX: int = 8
COLLAPSE_NAME: str = "상단 영역 접기"
COLLAPSE_TIP: str = COLLAPSE_NAME
EXPAND_NAME: str = "상단 영역 펼치기"
EXPAND_TIP: str = EXPAND_NAME
COLLAPSE_ICON_EXPANDED: str = "panel-top-close"
COLLAPSE_ICON_COLLAPSED: str = "panel-top-open"
SHOW_IN_TABLE_NAME: str = "메인 표에서 보기"
SHOW_IN_TABLE_TIP: str = "이번 배치를 메인 표의 임시 보기로 엽니다."
SHOW_IN_TABLE_ICON: str = "table"
PERCENT_SAMPLE_TEXT: str = "100%"
START_NAME: str = "인코딩 시작"
START_TIP: str = START_NAME
HEADER_WAITING_TIP: str = "이번에 인코딩할 영상 수입니다."
HEADER_RUNNING_TIP: str = "처리가 끝난 영상 수이며, 성공 여부와 관계없이 집계합니다."
HEADER_FINISHED_TIP: str = "영상별 결과는 결과 탭에서 확인할 수 있습니다."
REMAINING_TIP: str = "남은 영상을 모두 처리하는 데 걸릴 예상 시간입니다."
PAUSE_ALL_NAME: str = "전체 일시중지"
PAUSE_ALL_TIP: str = PAUSE_ALL_NAME
RESUME_ALL_NAME: str = "전체 재개"
RESUME_ALL_TIP: str = RESUME_ALL_NAME
AFTER_CURRENT_NAME: str = "현재 영상 후 중지"
AFTER_CURRENT_TIP: str = AFTER_CURRENT_NAME
STOP_ALL_TIP: str = "진행 중인 영상을 즉시 멈추고 대기로 되돌립니다. 확인 창을 한 번 거칩니다."


class ProgressController(Protocol):
    """진행 창이 쓰는 컨트롤러 신호와 제어 메서드. 구체 컨트롤러 모듈을 가져오지 않아 패키지 순환을 막음"""

    event_received: Any
    batch_finished: Any
    pause_changed: Any
    item_pause_changed: Any

    def pause_all(self) -> None:
        """전체 일시중지"""

    def resume_all(self) -> None:
        """전체 재개"""

    def cancel_all(self) -> None:
        """전체 즉시 중지"""

    def request_stop_after_current(self) -> None:
        """현재 영상 후 중지"""

    def pause_one(self, source: str) -> None:
        """영상 하나 일시중지"""

    def resume_one(self, source: str) -> None:
        """영상 하나 재개"""

    def cancel_one(self, source: str) -> None:
        """영상 하나 즉시 중지"""


class ProgressMedia(Protocol):
    """영상 열기, 미리 보기, 교체 대기 조작을 조정자가 맡는 인터페이스. 파일 확인과 확인 창도 조정자가 처리"""

    def open_file(self, path: str) -> None:
        """영상 파일을 기본 플레이어로 연다"""

    def preview_file(self, path: str) -> None:
        """영상 파일을 미리 보기 창으로 연다"""

    def reveal_leftover(self, source: str) -> bool:
        """임시 파일이 남은 행이면 그 파일을 탐색기에서 선택하고 참을 돌려줌. 그 밖의 행은 거짓"""
        ...

    def retry_replace(self, source: str) -> None:
        """교체 대기 항목 하나를 다시 배치"""

    def replace_designated(self, source: str) -> None:
        """교체 대기 항목 하나를 그대로 교체 확인 뒤 그대로 교체"""

    def forfeit_replace(self, source: str) -> None:
        """교체 대기 항목 하나를 포기해 실패로 바꿈"""

    def discard_replace(self, source: str) -> None:
        """교체 대기 항목의 임시 결과를 확인 뒤 지우고 폐기로 바꿈"""

    def trash_leftover(self, source: str) -> None:
        """같은 자리 임시 파일 때문에 실패한 항목이 쓰려던 임시 파일을 확인 뒤 휴지통으로 옮김"""

    def compare_files(self, source: str) -> None:
        """완료, 교체 대기 항목의 원본과 결과 파일을 전후 비교 창으로 엶"""


@dataclass(frozen=True, slots=True)
class ProgressActions:
    """머리글 버튼과 종료 예약 배너가 누르면 실행할 동작"""

    toggle_start: Callable[[], None]
    request_stop_after: Callable[[], None]
    stop_all: Callable[[], None]
    cancel_close: Callable[[], None]
    show_in_table: Callable[[], None]


@dataclass(frozen=True, slots=True)
class ProgressWidgets:
    """진행 창이 상태를 갱신할 위젯 묶음"""

    banner: CloseBanner
    header: QLabel
    percent: QLabel
    elapsed: QLabel
    remaining: QLabel
    overall_bar: QProgressBar
    start_btn: QPushButton
    after_btn: QPushButton
    stop_all_btn: QPushButton
    show_table_btn: QPushButton
    collapse_btn: QPushButton
    totals: TotalsPanel
    tabs: CardChips
    results: ResultList
    idle: QLabel
    view_switch: SegmentSwitch
    pages: QStackedWidget
    summary: EncodeSummaryView
    pending: PendingQueueList


def _build_control_capsule(parent: QWidget, actions: ProgressActions) -> tuple[QFrame, QPushButton, QPushButton, QPushButton]:
    """상단 우측 3버튼 캡슐 제어 바를 만들고 버튼을 돌려줌"""
    capsule = QFrame(parent)
    capsule.setObjectName("EncodeControlCapsule")
    row = QHBoxLayout(capsule)
    row.setContentsMargins(CAPSULE_MARGIN_PX, CAPSULE_MARGIN_PX, CAPSULE_MARGIN_PX, CAPSULE_MARGIN_PX)
    row.setSpacing(0)
    start_btn = create_icon_button(
        capsule,
        START_TIP,
        actions.toggle_start,
        accessible_name=START_NAME,
        fixed_size=HEADER_BUTTON_PX,
        object_name="EncodeControlPrimary",
    )
    start_btn.setFixedSize(PRIMARY_BUTTON_WIDTH_PX, HEADER_BUTTON_PX)
    set_button_icon(start_btn, "play", pad_right=0)
    after_btn = create_icon_button(
        capsule,
        AFTER_CURRENT_TIP,
        actions.request_stop_after,
        accessible_name=AFTER_CURRENT_NAME,
        fixed_size=HEADER_BUTTON_PX,
        object_name="EncodeControlSecondary",
    )
    stop_all_btn = create_icon_button(
        capsule,
        STOP_ALL_TIP,
        actions.stop_all,
        accessible_name="전체 중지",
        fixed_size=HEADER_BUTTON_PX,
        object_name="EncodeControlDanger",
    )
    set_button_icon(after_btn, "square", pad_right=0)
    set_button_icon(stop_all_btn, "ban", pad_right=0)
    row.addWidget(start_btn)
    row.addWidget(after_btn)
    row.addWidget(stop_all_btn)
    set_state_property(start_btn, "primary", True)
    after_btn.setEnabled(False)
    stop_all_btn.setEnabled(False)
    return capsule, start_btn, after_btn, stop_all_btn


def set_collapse_look(button: QPushButton, *, collapsed: bool, palette: ThemePalette | None = None) -> None:
    """접기 버튼의 아이콘, 접근성 이름, 툴팁을 접힘 상태에 맞춤. 팔레트를 주면 아이콘을 그 색으로 다시 그림"""
    set_button_icon(
        button,
        COLLAPSE_ICON_COLLAPSED if collapsed else COLLAPSE_ICON_EXPANDED,
        palette=palette,
        pad_right=0,
    )
    button.setAccessibleName(EXPAND_NAME if collapsed else COLLAPSE_NAME)
    button.setToolTip(EXPAND_TIP if collapsed else COLLAPSE_TIP)


def set_top_area_collapsed(widgets: ProgressWidgets, *, visible: bool, collapsed: bool) -> None:
    """상단 보조 정보 표시. 배치 전에는 모두 숨기고, 접힌 동안에는 진행률 %만 남김

    - 접힌 1줄 바는 상태 문구, 진행률, 제어 캡슐, 접기 버튼만 남김
    """
    timing = visible and not collapsed
    for widget in (widgets.elapsed, widgets.remaining, widgets.overall_bar):
        widget.setVisible(timing)
    widgets.percent.setVisible(visible and collapsed)


def build_progress_widgets(
    parent: QWidget,
    actions: ProgressActions,
    media: SummaryMedia,
    toggle_collapsed: Callable[[], None],
    get_shortcuts: Callable[[], Mapping[str, str]],
) -> ProgressWidgets:
    """진행 창 본문을 만들고 `parent`의 레이아웃으로 배치. 탭 전환과 상단 접기는 여기서 연결함"""
    banner = CloseBanner(parent)
    banner.stop_now_requested.connect(actions.stop_all)
    banner.cancel_requested.connect(actions.cancel_close)
    header = QLabel(parent)
    header.setToolTip(HEADER_WAITING_TIP)
    percent = QLabel(parent)
    percent.setObjectName("EncodeHeaderPercent")
    percent.setToolTip("전체 배치의 진행률입니다.")
    percent.setMinimumWidth(percent.fontMetrics().horizontalAdvance(PERCENT_SAMPLE_TEXT))
    percent.setVisible(False)
    elapsed = QLabel(parent)
    elapsed.setToolTip("배치 전체를 시작한 뒤 흐른 시간입니다.")
    remaining = QLabel(parent)
    remaining.setToolTip(REMAINING_TIP)
    overall_bar = QProgressBar(parent)
    overall_bar.setToolTip("전체 배치의 진행률입니다.")
    overall_bar.setRange(0, PROGRESS_STEPS)
    overall_bar.setTextVisible(False)
    overall_bar.setFixedHeight(OVERALL_BAR_HEIGHT_PX)
    capsule, start_btn, after_btn, stop_all_btn = _build_control_capsule(parent, actions)
    # - 표 아이콘은 3버튼 캡슐 오른쪽, 상단 접기 버튼 왼쪽에 두어 보조 동작끼리 묶음
    show_table_btn = create_icon_button(
        parent,
        SHOW_IN_TABLE_TIP,
        actions.show_in_table,
        accessible_name=SHOW_IN_TABLE_NAME,
        fixed_size=HEADER_BUTTON_PX,
        object_name="EncodeShowInTable",
    )
    set_button_icon(show_table_btn, SHOW_IN_TABLE_ICON, pad_right=0)
    show_table_btn.setEnabled(False)
    collapse_btn = create_icon_button(
        parent,
        COLLAPSE_TIP,
        toggle_collapsed,
        accessible_name=COLLAPSE_NAME,
        fixed_size=HEADER_BUTTON_PX,
        object_name="EncodeTopCollapse",
    )
    set_button_icon(collapse_btn, COLLAPSE_ICON_EXPANDED, pad_right=0)
    # - 접힌 1줄 바는 상태 문구, 진행률, 제어 캡슐, 접기 버튼만 남김
    slim = QHBoxLayout()
    slim.addWidget(header, stretch=1)
    slim.addWidget(percent)
    slim.addWidget(capsule)
    slim.addWidget(show_table_btn)
    slim.addWidget(collapse_btn)
    timing = QHBoxLayout()
    timing.addWidget(elapsed)
    timing.addStretch(1)
    timing.addWidget(remaining)
    totals = TotalsPanel(parent)
    tabs = CardChips(parent)
    results = ResultList(get_shortcuts, parent)
    summary = EncodeSummaryView(media, parent, get_shortcuts=get_shortcuts)
    pending = PendingQueueList(media, parent, get_shortcuts=get_shortcuts)
    pages = QStackedWidget(parent)
    summary_scroll = QScrollArea(pages)
    # - 요약 탭은 내용의 최소 높이를 지키고, 창이 그보다 작을 때만 페이지 전체가 스크롤됨.
    #   창이 넉넉하면 트리가 남는 높이를 다 받아 제 스크롤만 씀
    summary_scroll.setWidgetResizable(True)
    summary_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    summary_scroll.setFrameShape(QFrame.Shape.NoFrame)
    summary_scroll.setWidget(summary)
    progress_page = QWidget(pages)
    idle = QLabel(IDLE_TEXT, progress_page)
    idle.setWordWrap(True)
    # - 합계 칸과 안내는 내용 높이만 쓰고, 창이 커지면 남는 높이는 아래 빈 자리로 둠
    idle.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    totals.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    # - 합계 칸은 진행 탭 안쪽, 대기열과 카드 사이에 두어 창 바깥 여백을 늘리지 않음
    progress_layout = QVBoxLayout(progress_page)
    progress_layout.setContentsMargins(0, 0, 0, 0)
    progress_layout.addWidget(pending)
    progress_layout.addWidget(totals)
    progress_layout.addWidget(tabs)
    progress_layout.addWidget(idle)
    # - 남는 높이는 빈 자리로 두어 위쪽 내용이 창 높이에 끌려 늘어나지 않게 함
    progress_layout.addStretch(1)
    view_switch = SegmentSwitch(parent)
    view_switch.addTab(SUMMARY_TAB_TEXT)
    view_switch.addTab(PROGRESS_TAB_TEXT)
    view_switch.addTab(RESULT_TAB_TEMPLATE.format(count=0))
    pages.addWidget(summary_scroll)
    pages.addWidget(progress_page)
    pages.addWidget(results)
    view_switch.currentChanged.connect(pages.setCurrentIndex)
    layout = QVBoxLayout(parent)
    layout.addWidget(banner)
    layout.addLayout(slim)
    layout.addLayout(timing)
    layout.addWidget(overall_bar)
    layout.addWidget(view_switch)
    layout.addWidget(pages, stretch=1)
    return ProgressWidgets(
        banner=banner,
        header=header,
        percent=percent,
        elapsed=elapsed,
        remaining=remaining,
        overall_bar=overall_bar,
        start_btn=start_btn,
        after_btn=after_btn,
        stop_all_btn=stop_all_btn,
        show_table_btn=show_table_btn,
        collapse_btn=collapse_btn,
        totals=totals,
        tabs=tabs,
        results=results,
        idle=idle,
        view_switch=view_switch,
        pages=pages,
        summary=summary,
        pending=pending,
    )


def build_progress_window_qss(palette: ThemePalette) -> str:
    """진행 창 바탕과 진행 창에서 여는 확인 대화상자, 툴팁, 메뉴 QSS 문자열 반환

    - Windows 11 네이티브 스타일은 OS 색상 모드로 대화상자 버튼 글자색을 그려, 앱 테마와
      어긋나면 밝은 버튼에 흰 글자가 나오므로 확인 대화상자 색을 앱 테마로 고정함
    - 선택자를 QMessageBox로 한정해 진행 창의 아이콘 버튼과 칩 스타일은 건드리지 않음
    - 진행 창은 앱 공통 시트를 쓰지 않으므로 메뉴 규칙은 공통 시트와 같은 함수에서 가져옴
    """
    return f"""
EncodeProgressWindow {{
    background: {palette.bg_base};
}}
QFrame#EncodeControlCapsule {{
    background: {palette.bg_elevated};
    border: 1px solid {palette.border_subtle};
    border-radius: {CAPSULE_RADIUS_PX}px;
}}
QPushButton#EncodeControlPrimary,
QPushButton#EncodeControlSecondary,
QPushButton#EncodeControlDanger {{
    background: transparent;
    border: none;
    border-radius: {CAPSULE_BUTTON_RADIUS_PX}px;
    padding: 0px;
}}
QPushButton#EncodeControlPrimary[primary="true"] {{
    background: {palette.action_primary_bg};
    border: 1px solid {palette.action_primary_border};
}}
QPushButton#EncodeControlPrimary[primary="true"]:hover {{
    background: {palette.action_primary_hover};
}}
QPushButton#EncodeControlPrimary[primary="false"]:hover,
QPushButton#EncodeControlSecondary:hover {{
    background: {palette.bg_hover};
}}
QPushButton#EncodeControlDanger:hover {{
    background: {palette.action_danger_hover};
}}
QPushButton#EncodeControlPrimary:disabled,
QPushButton#EncodeControlSecondary:disabled,
QPushButton#EncodeControlDanger:disabled {{
    background: transparent;
}}
QPushButton#EncodeTopCollapse {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {CAPSULE_BUTTON_RADIUS_PX}px;
    padding: 0px;
}}
QPushButton#EncodeTopCollapse:hover {{
    background: {palette.bg_hover};
    border: 1px solid {palette.border_subtle};
}}
QFrame#EncodeBriefTile {{
    background-color: {palette.bg_elevated};
    border: 1px solid {palette.border_subtle};
    border-radius: {CARD_RADIUS_PX}px;
}}
QLabel#EncodeHeaderPercent {{
    color: {palette.text_primary};
    font-weight: 600;
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QMessageBox {{
    background-color: {palette.bg_card};
}}
QMessageBox QLabel {{
    color: {palette.text_primary};
}}
QMessageBox QPushButton {{
    background-color: {palette.btn_bg};
    color: {palette.text_primary};
    border: 1px solid {palette.btn_border};
    border-radius: {CORNER_RADIUS_MEDIUM_PX}px;
    padding: 5px 14px;
    min-height: 22px;
}}
QMessageBox QPushButton:hover {{
    background-color: {palette.btn_hover};
}}
QMessageBox QPushButton:pressed {{
    background-color: {palette.bg_hover};
}}
QMessageBox QPushButton:disabled {{
    background-color: {palette.bg_elevated};
    color: {palette.text_muted};
    border-color: {palette.border_subtle};
}}
QToolTip {{
    background-color: {palette.bg_card};
    color: {palette.text_primary};
    border: 1px solid {palette.border_focus};
    border-radius: {CORNER_RADIUS_SMALL_PX}px;
    padding: 6px;
}}
{build_menu_qss(palette)}
"""


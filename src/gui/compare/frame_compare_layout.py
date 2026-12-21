"""전후 비교 뷰의 캔버스 배치와 문구

- 상단 2줄 조작 바는 `frame_compare_top_bar.py`, 하단 재생 바는 부모 창의 공용 `PlaybackControls`, 뷰 동작은 `frame_compare_view.py`가 맡음
- 화면 문구와 배치는 `docs/terminology/frame_analysis.md` 5절을 따름
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from src.core.analysis.frame_compare import RESULT_TARGET_KEY, ZOOM_FIT, FrameSource
from src.gui.compare.frame_compare_canvas import (
    MODE_SIDE,
    MODE_SPLIT,
    MODE_TOGGLE,
    FrameCompareCanvas,
)

WINDOW_TITLE: str = "전후 비교"
WINDOW_WIDTH_PX: int = 1180
WINDOW_HEIGHT_PX: int = 820
WINDOW_MIN_WIDTH_PX: int = 720
WINDOW_MIN_HEIGHT_PX: int = 520
CANVAS_MIN_HEIGHT_PX: int = 300
ICON_SIZE: int = 16
BUTTON_SIZE: int = 28
ARROW_ICON_SIZE: int = 14
TARGET_MENU_TIP: str = (
    "원본과 나란히 볼 화면을 고릅니다. 인코딩 결과는 실제로 인코딩한 파일이라 코덱 압축으로 생긴 "
    "화질 차이가 담겨 있고, 축소 항목은 원본을 그 해상도로 줄였다 되돌린 화면이라 해상도 변화만 흉내 냅니다. "
    "보기만 하며 저장되지 않습니다."
)
# - 버튼의 라벨과 현재 값을 세로 구분선으로 갈라 드롭다운 항목 이름과 같은 모양으로 읽히지 않게 함
TARGET_LABEL_TEXT: str = "비교"
COMPARE_TARGET_LABEL_TEMPLATE: str = "{tier} 축소"
RESULT_MENU_LABEL_TEMPLATE: str = "{label} ({resolution})"

MODE_TIPS: dict[str, str] = {
    MODE_SPLIT: "세로 분할선을 드래그해 원본과 비교 대상을 나눠 봅니다.",
    MODE_TOGGLE: "같은 자리에서 원본과 비교 대상을 바꿔 봅니다. 마우스를 누르고 있는 동안에는 원본이 보입니다.",
    MODE_SIDE: "두 화면을 나란히 두고 같은 위치와 배율로 봅니다.",
}
MODE_LABELS: tuple[tuple[str, str], ...] = (
    (MODE_SPLIT, "분할선"),
    (MODE_TOGGLE, "즉시 전환"),
    (MODE_SIDE, "좌우 비교"),
)
ZOOM_TIPS: dict[str, str] = {
    ZOOM_FIT: "영상 전체가 보이도록 맞춥니다.",
    "1": "원본 픽셀 100% 크기로 표시합니다.",
    "200": "원본 픽셀을 2배로 확대합니다.",
    "400": "원본 픽셀을 4배로 확대합니다.",
}
ZOOM_INPUT_MIN_PERCENT: int = 10
ZOOM_INPUT_MAX_PERCENT: int = 800
ZOOM_BADGE_TIP: str = (
    "현재 화면 배율입니다. 마우스 휠로 변경하거나 "
    f"{ZOOM_INPUT_MIN_PERCENT}%~{ZOOM_INPUT_MAX_PERCENT}% 값을 직접 입력할 수 있습니다."
)
ZOOM_INPUT_WIDTH_PX: int = 48
COLLAPSE_TIP: str = "상단 조작 바를 접어 영상을 넓게 봅니다."
EXPAND_TIP: str = "상단 조작 바를 다시 펼칩니다."
OUTPUT_LABEL_TEXT: str = "출력"
OUTPUT_MENU_TIP: str = (
    "이 영상을 인코딩할 해상도를 정합니다. 자동은 화질 분석 판정을 따르고, "
    "규격을 고르면 표에 직접 지정으로 저장됩니다(되돌리기 가능). "
    "화질 분석에서 잰 축소 후보 규격은 (축소 후보)로 표시합니다."
)
OUTPUT_UNAVAILABLE_TIP: str = "표에 판정 결과가 있어야 출력 해상도를 지정할 수 있습니다."
APPLY_OUTPUT_NAME: str = "이 규격으로 지정"
APPLY_OUTPUT_TIP_TEMPLATE: str = "지금 비교 중인 {tier} 규격을 이 영상의 출력 해상도로 지정합니다."
APPLY_OUTPUT_SAME_TIP_TEMPLATE: str = "이미 {tier} 규격으로 적용되어 있습니다 ({reason})."
APPLY_OUTPUT_RESULT_TIP: str = "결과 파일을 비교할 때는 규격을 지정할 수 없습니다. 축소 항목을 선택해 주세요."
APPLY_OUTPUT_BLOCKED_TIP: str = "예외 규칙 대상이거나 HDR 영상은 출력 해상도를 지정하지 않습니다."
APPLY_OUTPUT_NO_EVAL_TIP: str = "표에 판정 결과가 있어야 출력 해상도를 지정할 수 있습니다."
GUIDE_TITLE: str = "전후 비교 창 단축키"
MODE_ACTION_IDS: dict[str, str] = {
    MODE_SPLIT: "compare.mode_split",
    MODE_TOGGLE: "compare.mode_toggle",
    MODE_SIDE: "compare.mode_side",
}
ZOOM_ACTION_IDS: dict[str, str] = {
    ZOOM_FIT: "compare.zoom_fit",
    "1": "",
    "200": "",
    "400": "",
}
# - 전후 비교 창이 받는 명령 순서: 전후 비교 전용이 미리 보기 공용 키보다 우선함
COMPARE_ACTION_ORDER: tuple[str, ...] = (
    "compare.mode_split",
    "compare.mode_toggle",
    "compare.mode_side",
    "compare.toggle_original",
    "compare.zoom_fit",
    "compare.zoom_in",
    "compare.zoom_out",
    "compare.toggle_controls",
    "classify.compare_selected",
    "preview.seek_backward",
    "preview.seek_forward",
    "preview.seek_backward_large",
    "preview.seek_forward_large",
    "preview.previous",
    "preview.next",
    "preview.frame_backward",
    "preview.frame_forward",
    "preview.rate_down",
    "preview.rate_up",
    "preview.rate_reset",
    "preview.toggle_playback",
    "preview.toggle_mute",
    "preview.cycle_background",
    "preview.toggle_fullscreen",
)
COMPARE_GUIDE_ACTIONS: tuple[str, ...] = COMPARE_ACTION_ORDER
ORIGINAL_PATH_TIP: str = "원본 파일: {path}"
RESULT_PATH_TIP: str = "결과 파일: {path}"
LOADING_TEXT: str = "프레임을 불러오는 중..."
ERROR_TITLE: str = "프레임을 불러오지 못했습니다."
PLAYBACK_ERROR_TITLE: str = "재생하지 못했습니다."
PLAN_ERROR_TITLE: str = "비교할 대상이 없습니다."
COMPARE_UNAVAILABLE_TITLE: str = "비교할 수 없습니다."
PILL_MARGIN_PX: int = 10


def compare_target_name(target: FrameSource) -> str:
    """비교 버튼에 쓰는 이름, 결과는 `인코딩 결과`, 축소는 `{규격} 축소`

    - 캔버스 라벨(`FrameSource.label`, `{규격} 축소 비교`)은 그대로 두고 버튼 문구만 짧게 씀
    """
    tier = target.tier
    if tier is None:
        return target.label
    return COMPARE_TARGET_LABEL_TEMPLATE.format(tier=tier.display)


def compare_target_menu_name(target: FrameSource) -> str:
    """비교 드롭다운 항목 이름. 결과는 실제로 나온 해상도를 함께 보여 줌

    - 결과 항목은 코덱 압축 결과라 어느 규격으로 인코딩되었는지 이름에 드러내야 축소 항목과 구분됨
    - 상세 문구의 첫 토큰이 `{너비}x{높이}`, 두 번째 토큰은 파일 크기
    """
    if target.key == RESULT_TARGET_KEY:
        resolution = target.detail.split(" ", 1)[0]
        label = compare_target_name(target)
        return RESULT_MENU_LABEL_TEMPLATE.format(label=label, resolution=resolution)
    return compare_target_name(target)


@dataclass(frozen=True, slots=True)
class CompareStage:
    """캔버스와 로딩 알약, 로딩과 오류 오버레이 위젯 묶음"""

    canvas: FrameCompareCanvas
    overlay: QWidget
    title: QLabel
    body: QLabel
    pill: QLabel


class CompareLoadingPill(QLabel):
    """캔버스를 가리지 않고 상단 가운데에 잠깐 뜨는 로딩 알약 배지

    - 마우스 사건을 통과시켜 아래 캔버스 조작을 막지 않음
    - 부모 캔버스 크기가 바뀌면 가운데 위치를 다시 잡음
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(LOADING_TEXT, parent)
        self.setObjectName("CompareLoadingPill")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.adjustSize()
        parent.installEventFilter(self)

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """부모 캔버스 크기가 바뀌면 가운데 위치를 다시 잡음"""
        if a1 is not None and a1.type() == QEvent.Type.Resize:
            self.reposition()
        return super().eventFilter(a0, a1)

    def reposition(self) -> None:
        """캔버스 상단 가운데로 옮김"""
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        self.move(max(0, (parent.width() - self.width()) // 2), PILL_MARGIN_PX)

    def show(self) -> None:
        """표시할 때마다 가운데 위치를 다시 계산"""
        self.reposition()
        super().show()


def build_stage(
    parent: QWidget,
    on_scale: Callable[[float], None],
    on_side: Callable[[bool], None],
) -> CompareStage:
    """캔버스와 그 위에 겹치는 로딩, 오류 오버레이"""
    wrap = QWidget(parent)
    wrap.setObjectName("CompareStageWrap")
    layout = QVBoxLayout(wrap)
    layout.setContentsMargins(14, 12, 14, 0)
    canvas = FrameCompareCanvas(wrap)
    canvas.setMinimumHeight(CANVAS_MIN_HEIGHT_PX)
    canvas.scale_changed.connect(on_scale)
    canvas.side_changed.connect(on_side)
    layout.addWidget(canvas)
    overlay = QWidget(canvas)
    overlay.setObjectName("CompareOverlay")
    overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    overlay_layout = QVBoxLayout(overlay)
    overlay_layout.setContentsMargins(24, 24, 24, 24)
    overlay_layout.addStretch(1)
    title = QLabel("", overlay)
    title.setObjectName("CompareOverlayTitle")
    title.setAlignment(Qt.AlignmentFlag.AlignCenter)
    title.setWordWrap(True)
    body = QLabel("", overlay)
    body.setObjectName("CompareOverlayBody")
    body.setAlignment(Qt.AlignmentFlag.AlignCenter)
    body.setWordWrap(True)
    overlay_layout.addWidget(title)
    overlay_layout.addWidget(body)
    overlay_layout.addStretch(1)
    canvas_layout = QVBoxLayout(canvas)
    canvas_layout.setContentsMargins(0, 0, 0, 0)
    canvas_layout.addWidget(overlay)
    overlay.hide()
    pill = CompareLoadingPill(canvas)
    pill.hide()
    return CompareStage(canvas, overlay, title, body, pill)


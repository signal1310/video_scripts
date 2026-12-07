"""비트레이트 기준점 카드의 해설 상자와 의도 안내 위젯 모듈

- 세 숫자 체계(품질 척도, 코덱 환산 목표 비트레이트, 인코더 출력)를 패널 안에서 설명
- 문장은 숫자에서 만드는 순수 함수(`explain_content`)가 만들고 위젯은 배치만 담당
"""

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from src.core.quality_target import (
    encoder_quality_kind,
    expected_output_kbps_for_quality,
    expected_output_kbps_per_encoder,
    format_cq_value,
    native_encoder_quality,
    reference_video_optimal_kbps,
    round_display_kbps,
)
from src.gui.settings.base_bitrate_unit import codec_label, codec_unit_chip_text
from src.gui.settings.setting_row import (
    CHIP_KIND_CODEC,
    CHIP_KIND_OUTPUT,
    CHIP_KIND_PROPERTY,
    CHIP_KIND_QUALITY,
)
from src.gui.styles.icons import get_active_palette
from src.gui.styles.palettes import ThemePalette
from src.gui.styles.stylesheet import set_state_value
from src.gui.theme import ThemeAwareMixin

# - 해설 상자와 의도 안내의 칩 문구. 행 제목 옆 칩과 같은 표준어를 씀
QUALITY_CHIP_TEXT: str = "품질 척도"
OUTPUT_CHIP_TEXT: str = "인코더 출력"
# - 인코더 척도로 옮긴 품질값이 기준 척도와 다를 때 붙이는 근사 표기
APPROXIMATE_PREFIX: str = "약 "
# - 인코더별 예상 출력 목록의 구분자
ENCODER_LIST_SEPARATOR: str = " / "
# - 배수 표기 자릿수
RATIO_DECIMAL_PLACES: int = 2
# - 근사 표기와 코덱 가중치 언급을 가르는 부동소수 허용 오차
_VALUE_EPSILON: float = 1e-9
# - 상자 안 여백과 요소 사이 간격
_BOX_MARGINS: tuple[int, int, int, int] = (10, 8, 10, 8)
_BOX_SPACING: int = 5
_CHIP_TEXT_SPACING: int = 8
# - 의도 안내에서 목적과 설명을 한 줄에 두는 최소 여유 폭. 이보다 좁으면 설명을 아래 줄로 내림
_INTENT_INLINE_EXTRA: int = 220
_INTENT_SPACING: int = 6
# - 두 의도 사이 세로 여백. 첫 줄 설명과 둘째 줄 목적이 붙어 보이지 않게 상자 기본 간격의 두 배로 둠
INTENT_ROW_GAP: int = 10


@dataclass(frozen=True)
class ExplainerInput:
    """해설 상자 문장을 만드는 데 필요한 현재 설정 값"""

    baseline_cq: float
    encoder: str
    base_target_kbps: float
    codec: str
    codec_weight: float
    width: int
    height: int
    fps: float


@dataclass(frozen=True)
class ExplainerLine:
    """해설 한 줄. 단위 칩 문구와 칩 색 종류, 그 줄의 본문"""

    chip_text: str
    chip_kind: str
    text: str


@dataclass(frozen=True)
class ExplainerContent:
    """해설 상자 전체 문구. 숫자에서 만들어 테스트가 문자열로 확인할 수 있게 함"""

    header: str
    lines: tuple[ExplainerLine, ...]
    list_heading: str
    encoders: tuple[tuple[str, int], ...]
    current_encoder: str


def explain_content(data: ExplainerInput) -> ExplainerContent:
    """현재 설정 값에서 해설 상자의 머리글, 세 줄, 인코더 목록 문구를 만듦

    - (a) 화질 기준값과 목표 인코딩 방식의 척도, (b) 기준 영상 최적 비트레이트, (c) 예상 출력
    - 세 값의 단위가 다르다는 점을 각 줄의 칩과 문장으로 밝힘
    """
    reference = f"{codec_label(data.codec)} {data.width}x{data.height}, {data.fps:g}fps"
    optimal_chip = codec_unit_chip_text(data.codec)

    mapped = native_encoder_quality(data.baseline_cq, data.encoder)
    kind = encoder_quality_kind(data.encoder)
    approximate = "" if abs(mapped - data.baseline_cq) < _VALUE_EPSILON else APPROXIMATE_PREFIX
    quality_text = (
        f"화질 기준값 {format_cq_value(data.baseline_cq)}"
        f" (목표 인코딩 방식 {data.encoder}에서는 {kind} {approximate}"
        f"{format_cq_value(mapped)}, 낮을수록 고화질)"
    )

    optimal_kbps = round_display_kbps(
        reference_video_optimal_kbps(data.base_target_kbps, data.baseline_cq, data.codec_weight, encoder=data.encoder)
    )
    optimal_text = (
        f"기준 영상의 최적 비트레이트 {optimal_kbps:,} kbps. "
        "저화질/과화질 판정에 쓰는 코덱 중립 계산 기준이며 인코더가 내는 값이 아닙니다."
    )

    output_kbps = round_display_kbps(
        expected_output_kbps_for_quality(data.baseline_cq, data.encoder, data.base_target_kbps)
    )
    ratio = output_kbps / optimal_kbps if optimal_kbps > 0 else 0.0
    correction = "인코더 크기 보정"
    if abs(data.codec_weight - 1.0) > _VALUE_EPSILON:
        correction = f"{correction}과 코덱 가중치"
    output_text = (
        f"{data.encoder}로 인코딩하면 약 {output_kbps:,} kbps. "
        f"위 값의 {ratio:.{RATIO_DECIMAL_PLACES}f}배입니다({correction})."
    )

    return ExplainerContent(
        header=f"지금 설정을 기준 영상({reference}) 기준으로 kbps로 풀면",
        lines=(
            ExplainerLine(QUALITY_CHIP_TEXT, CHIP_KIND_QUALITY, quality_text),
            ExplainerLine(optimal_chip, CHIP_KIND_CODEC, optimal_text),
            ExplainerLine(OUTPUT_CHIP_TEXT, CHIP_KIND_OUTPUT, output_text),
        ),
        list_heading="같은 화질 기준값에서 인코더별 예상 출력(kbps)입니다.",
        encoders=tuple(expected_output_kbps_per_encoder(data.baseline_cq, data.base_target_kbps)),
        current_encoder=data.encoder,
    )


def encoder_list_html(
    encoders: tuple[tuple[str, int], ...],
    current: str,
    *,
    accent_color: str,
    muted_color: str,
) -> str:
    """인코더별 예상 출력 목록을 한 줄로 줄바꿈되는 서식 있는 글자로 만듦

    - 현재 목표 인코딩 방식을 색으로 강조하고 나머지는 흐린 색으로 둠
    """
    parts: list[str] = []
    for name, kbps in encoders:
        item = f"{name} {kbps:,}"
        if name == current:
            parts.append(f'<b style="color:{accent_color};">{item}</b>')
        else:
            parts.append(f'<span style="color:{muted_color};">{item}</span>')
    return ENCODER_LIST_SEPARATOR.join(parts)


class _ExplainerLine(QWidget):
    """단위 칩과 줄바꿈되는 본문 한 줄"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(_CHIP_TEXT_SPACING)
        self.chip = QLabel("", self)
        self.chip.setObjectName("SettingUnitChip")
        self.chip.setVisible(False)
        layout.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignTop)
        self.lbl_text = QLabel("", self)
        self.lbl_text.setObjectName("BitrateExplainerText")
        self.lbl_text.setWordWrap(True)
        layout.addWidget(self.lbl_text, 1)

    def set_line(self, line: ExplainerLine) -> None:
        """칩 문구와 색 종류, 본문을 바꿈"""
        self.chip.setText(line.chip_text)
        self.chip.setToolTip(line.chip_text)
        set_state_value(self.chip, CHIP_KIND_PROPERTY, line.chip_kind)
        self.chip.setVisible(True)
        self.lbl_text.setText(line.text)


class BitrateExplainer(QFrame, ThemeAwareMixin):
    """세 숫자 체계를 현재 설정 값으로 풀어 보여 주는 해설 상자"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("BitrateExplainerBox")
        self._content: ExplainerContent | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(*_BOX_MARGINS)
        layout.setSpacing(_BOX_SPACING)

        self.lbl_header = QLabel("", self)
        self.lbl_header.setObjectName("BitrateExplainerHeader")
        self.lbl_header.setWordWrap(True)
        layout.addWidget(self.lbl_header)

        self.lines: list[_ExplainerLine] = []
        for _ in range(3):
            line = _ExplainerLine(self)
            self.lines.append(line)
            layout.addWidget(line)

        self.lbl_list_heading = QLabel("", self)
        self.lbl_list_heading.setObjectName("BitrateExplainerListHeading")
        self.lbl_list_heading.setWordWrap(True)
        layout.addWidget(self.lbl_list_heading)

        # - 인코더별 목록은 흐름 배치 대신 줄바꿈되는 서식 있는 라벨 하나로 둠
        self.lbl_encoder_list = QLabel("", self)
        self.lbl_encoder_list.setObjectName("BitrateExplainerEncoderList")
        self.lbl_encoder_list.setWordWrap(True)
        self.lbl_encoder_list.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.lbl_encoder_list)

        self.init_theme_listener()

    @property
    def content(self) -> ExplainerContent | None:
        """마지막으로 채운 해설 문구 반환(테스트와 호출자 확인용)"""
        return self._content

    def set_content(self, content: ExplainerContent) -> None:
        """해설 상자의 모든 문구를 새 값으로 채움"""
        self._content = content
        self.lbl_header.setText(content.header)
        for widget, line in zip(self.lines, content.lines, strict=False):
            widget.set_line(line)
        self.lbl_list_heading.setText(content.list_heading)
        self._render_encoder_list(get_active_palette())

    def _render_encoder_list(self, palette: ThemePalette) -> None:
        """인코더별 목록을 현재 테마 색으로 다시 그림"""
        if self._content is None:
            return
        self.lbl_encoder_list.setText(
            encoder_list_html(
                self._content.encoders,
                self._content.current_encoder,
                accent_color=palette.accent_orange,
                muted_color=palette.text_muted,
            )
        )

    def apply_theme(self, palette: ThemePalette) -> None:
        """테마가 바뀌면 인코더별 목록의 강조 색을 새 팔레트로 다시 그림"""
        self._render_encoder_list(palette)


def _focus_editor(widget: QWidget) -> None:
    """입력 위젯에 포커스를 주고, 글자 입력칸이면 내용을 골라 바로 덮어쓸 수 있게 함

    - 입력칸이 화면 밖에 있으면 보이도록 스크롤해, 포커스만 옮겨 아무것도 보이지 않는 일을 막음
    """
    widget.setFocus()
    edit = getattr(widget, "edit", None)
    if isinstance(edit, QLineEdit):
        edit.selectAll()
    _scroll_into_view(widget)


def _scroll_into_view(widget: QWidget) -> None:
    """위젯을 담은 설정 스크롤 영역이 그 위젯을 보이도록 스크롤

    - 접힌 구역을 펼친 직후에는 대기 중인 배치 요청이 남아 위치가 아직 이전 값이라 먼저 처리함
    """
    scroll = _enclosing_scroll_area(widget)
    if scroll is None:
        return
    QApplication.sendPostedEvents(None, int(QEvent.Type.LayoutRequest))
    scroll.ensureWidgetVisible(widget)


def _enclosing_scroll_area(widget: QWidget) -> QScrollArea | None:
    """위젯을 감싸는 가장 가까운 설정 스크롤 영역(없으면 None)"""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea):
            return parent
        parent = parent.parentWidget()
    return None


class _IntentRow(QWidget):
    """의도 한 줄: 굵은 목적, 한 문장 설명, 오른쪽 정렬 버튼

    - 넓으면 목적과 설명을 한 줄에, 좁으면 설명을 목적 아래 줄로 내려 잘리지 않게 함
    """

    def __init__(
        self,
        goal: str,
        how: str,
        button_text: str,
        *,
        accessible_name: str,
        tooltip: str,
        on_clicked: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(2)

        self._text_box = QWidget(self)
        self._text_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self._text_box)
        self._text_layout.setContentsMargins(0, 0, 0, 0)
        self._text_layout.setSpacing(_INTENT_SPACING)

        self.lbl_goal = QLabel(goal, self._text_box)
        self.lbl_goal.setObjectName("IntentGoalLabel")
        self.lbl_goal.setWordWrap(True)
        self.lbl_how = QLabel(how, self._text_box)
        self.lbl_how.setObjectName("IntentHowLabel")
        self.lbl_how.setWordWrap(True)
        self._text_layout.addWidget(self.lbl_goal, 0)
        self._text_layout.addWidget(self.lbl_how, 1)
        root.addWidget(self._text_box)

        self.btn_action = QPushButton(button_text, self)
        self.btn_action.setObjectName("IntentActionButton")
        self.btn_action.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_action.setAccessibleName(accessible_name)
        self.btn_action.setToolTip(tooltip)
        self.btn_action.clicked.connect(lambda: on_clicked())
        root.addWidget(self.btn_action, 0, Qt.AlignmentFlag.AlignRight)

    def _fits_inline(self) -> bool:
        """목적과 설명이 한 줄에 들어가는지 여부"""
        return self.width() >= self.lbl_goal.sizeHint().width() + _INTENT_INLINE_EXTRA

    def _apply_placement(self, *, inline: bool) -> None:
        """목적과 설명을 한 줄에 둘지 설명을 아래 줄로 내릴지 정함"""
        direction = QBoxLayout.Direction.LeftToRight if inline else QBoxLayout.Direction.TopToBottom
        if self._text_layout.direction() is direction:
            return
        self._text_layout.setDirection(direction)
        self._text_layout.setStretch(0, 0)
        self._text_layout.setStretch(1, 1)
        self._text_layout.invalidate()

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        """폭이 바뀌면 목적과 설명 배치를 다시 정함"""
        super().resizeEvent(event)
        self._apply_placement(inline=self._fits_inline())


class IntentGuide(QFrame):
    """카드 맨 위에서 목적에 맞는 입력칸으로 안내하는 상자

    - 목적을 고른 뒤 버튼으로 해당 입력칸에 포커스를 줌
    """

    def __init__(
        self,
        expected_editor: QWidget,
        target_editor: QWidget,
        *,
        expand_target: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("IntentGuideBox")
        self._expected_editor = expected_editor
        self._target_editor = target_editor
        self._expand_target = expand_target

        layout = QVBoxLayout(self)
        layout.setContentsMargins(*_BOX_MARGINS)
        layout.setSpacing(_BOX_SPACING)

        self.lbl_title = QLabel("어떤 일을 하려고 하시나요? 목적에 맞는 칸으로 안내합니다.", self)
        self.lbl_title.setObjectName("IntentGuideTitle")
        self.lbl_title.setWordWrap(True)
        layout.addWidget(self.lbl_title)

        # - 두 목적은 따로 묶어 상자 폭을 가득 채우게 하고, 사이 여백만 상자 기본 간격보다 넓게 둠
        self.rows_layout = QVBoxLayout()
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(INTENT_ROW_GAP)

        self.row_output = _IntentRow(
            "원하는 결과 크기가 있습니다",
            "예상 출력 비트레이트에 kbps를 입력하면 화질 기준값이 맞춰집니다.",
            "예상 출력으로 이동",
            accessible_name="예상 출력 비트레이트 입력으로 이동",
            tooltip="예상 출력 비트레이트 입력칸으로 이동해 바로 입력할 수 있게 합니다.",
            on_clicked=self.focus_expected,
            parent=self,
        )
        self.rows_layout.addWidget(self.row_output)

        self.row_target = _IntentRow(
            "내 기준의 적정 비트레이트가 있습니다",
            "예를 들어 720p는 1,500 kbps면 충분하다고 보신다면 기준 영상의 목표 비트레이트에 입력하세요. "
            "저화질/과화질 판정이 그 기준을 따릅니다.",
            "목표 비트레이트로 이동",
            accessible_name="목표 비트레이트 입력으로 이동",
            tooltip="기준 영상 구역을 펼치고 목표 비트레이트 입력칸으로 이동합니다.",
            on_clicked=self.focus_target,
            parent=self,
        )
        self.rows_layout.addWidget(self.row_target)
        layout.addLayout(self.rows_layout)

    def focus_expected(self) -> None:
        """예상 출력 비트레이트 입력칸으로 이동해 바로 입력할 수 있게 함"""
        _focus_editor(self._expected_editor)

    def focus_target(self) -> None:
        """기준 영상 구역을 펼친 뒤 목표 비트레이트 입력칸으로 이동함"""
        self._expand_target()
        _focus_editor(self._target_editor)

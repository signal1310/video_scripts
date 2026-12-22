"""실화면 UX 자동 탐색 공용 Finding 스키마와 위젯 트리 규칙 오라클(R1~R3) 모듈

- 임계값은 명명 상수로 두고, 순수 판정 함수와 Qt 위젯 수집 함수를 분리해 단위 테스트 가능하게 함
- R1 글자 잘림, R2 형제 겹침, R3 화면 밖 창과 공용 대기/위젯 경로 헬퍼를 둠
"""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from typing import Any, cast

from PyQt6 import sip
from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QFont, QFontInfo, QFontMetrics, QGuiApplication, QRawFont
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QDockWidget,
    QLabel,
    QMenu,
    QPushButton,
    QRadioButton,
    QStyle,
    QStyleOptionButton,
    QTabBar,
    QToolButton,
    QWidget,
)

RULE_TEXT_CLIPPING: str = "R1_TEXT_CLIPPING"
RULE_SIBLING_OVERLAP: str = "R2_SIBLING_OVERLAP"
RULE_OFFSCREEN: str = "R3_OFFSCREEN"
RULE_ESC_CLOSE: str = "R4_ESC_CLOSE"
RULE_RUNTIME_STALL: str = "R5_RUNTIME_STALL"
RULE_THEME_CONTRAST: str = "R6_THEME_CONTRAST"

SEVERITY_ERROR: str = "error"
SEVERITY_WARNING: str = "warning"
SEVERITY_INFO: str = "info"

OVERLAP_MIN_AREA_PX2: int = 24
CLIP_TOLERANCE_PX: int = 1
SCREEN_BOUNDS_TOLERANCE_PX: int = 1
TAB_TEXT_H_PADDING_PX: int = 8
WORD_WRAP_BOUNDING_HEIGHT_PX: int = 100_000

CLIPPING_CLASS_TOKENS: frozenset[str] = frozenset(
    {"eliding", "jobchip", "navbutton"}
)
CLIPPING_OBJECT_TOKENS: tuple[str, ...] = (
    "eliding",
    "filename",
    "file_name",
    "intentional_elide",
)
OVERLAP_CLASS_TOKENS: frozenset[str] = frozenset(
    {"floatingpopupframe", "previewtoast", "edgefadeoverlay", "previewloadingpill"}
)
OVERLAP_OBJECT_TOKENS: tuple[str, ...] = (
    "overlay",
    "toast",
    "badge",
    "popup",
    "floating",
    "dock",
    "hud",
)
GULIM_FONT_TOKENS: tuple[str, ...] = ("gulim", "굴림")
_RICH_TEXT_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9]*(?:\s+[^>]*)?>")
_qt_wait: Callable[[int], None] = cast("Callable[[int], None]", QTest.qWait)
_stall_excluded_ms: float = 0.0
_stall_exclude_depth: int = 0


def reset_stall_excluded_ms() -> None:
    """단계 시작 전 의도적 대기/캡처 제외 시간 누적치를 초기화"""
    global _stall_excluded_ms
    _stall_excluded_ms = 0.0


def consume_stall_excluded_ms() -> float:
    """누적된 의도적 대기/캡처 제외 시간(ms)을 반환하고 0으로 초기화"""
    global _stall_excluded_ms
    value = _stall_excluded_ms
    _stall_excluded_ms = 0.0
    return value


@contextlib.contextmanager
def exclude_from_stall() -> Generator[None, None, None]:
    """의도적 대기, 위젯 캡처 I/O, 픽스처 로딩 시간을 UI 멈춤 측정에서 제외"""
    global _stall_excluded_ms, _stall_exclude_depth
    _stall_exclude_depth += 1
    started = time.perf_counter()
    try:
        yield
    finally:
        elapsed = (time.perf_counter() - started) * 1000.0
        _stall_exclude_depth -= 1
        if _stall_exclude_depth == 0:
            _stall_excluded_ms += elapsed


def wait_events(ms: int) -> None:
    """이벤트 루프를 지정 밀리초만큼 돌리고 요청 대기 시간만 멈춤 측정에서 제외"""
    global _stall_excluded_ms
    _qt_wait(ms)
    if _stall_exclude_depth == 0 and ms > 0:
        _stall_excluded_ms += float(ms)


@dataclass(frozen=True)
class Finding:
    """규칙 검사가 찾은 문제 하나의 구조화된 기록"""

    rule_id: str
    severity: str
    detail: str
    widget: str = ""
    widget_class: str = ""
    text: str = ""
    path: str = ""
    geometry: str = ""
    scenario: str = ""
    step: str = ""
    capture: str = ""
    condition: str = ""

    def to_dict(self) -> dict[str, str]:
        """report.json에 넣을 문자열 사전으로 변환"""
        return asdict(self)


def finding_from_dict(data: Mapping[str, Any]) -> Finding:
    """직렬화된 Finding 사전을 Finding으로 복원"""
    keys = (
        "rule_id",
        "severity",
        "detail",
        "widget",
        "widget_class",
        "text",
        "path",
        "geometry",
        "scenario",
        "step",
        "capture",
        "condition",
    )
    values = {key: str(data.get(key, "")) for key in keys}
    return Finding(**values)


def stamp_finding_condition(items: Sequence[Finding], condition: str) -> list[Finding]:
    """조건 라벨이 비어 있는 Finding에 현재 조건을 채움"""
    return [item if item.condition else replace(item, condition=condition) for item in items]


def dedupe_findings(items: Sequence[Finding]) -> list[Finding]:
    """순서를 유지하면서 같은 단계의 중복 발견(capture 제외)을 제거해 첫 캡처 링크를 보존"""
    seen: set[tuple[str, ...]] = set()
    unique: list[Finding] = []
    for item in items:
        key = (
            item.rule_id,
            item.widget_class,
            item.path,
            item.geometry,
            item.text,
            item.detail,
            item.scenario,
            item.step,
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def format_geometry(rect: QRect) -> str:
    """QRect를 x,y,w,h 문자열로 요약"""
    return f"x={rect.x()},y={rect.y()},w={rect.width()},h={rect.height()}"


def widget_path(widget: QWidget) -> str:
    """위젯의 상위 클래스와 objectName을 조합한 경로 문자열"""
    parts: list[str] = []
    current: QWidget | None = widget
    depth = 0
    while current is not None and depth < 8:
        name = current.objectName()
        token = type(current).__name__ + (f"#{name}" if name else "")
        parts.append(token)
        current = current.parentWidget()
        depth += 1
    return "/".join(reversed(parts))


def widget_fields(widget: QWidget) -> dict[str, str]:
    """Finding의 위젯 식별 필드 묶음"""
    return {
        "widget": widget.objectName() or type(widget).__name__,
        "widget_class": type(widget).__name__,
        "path": widget_path(widget),
        "geometry": format_geometry(widget.frameGeometry() if widget.isWindow() else widget.geometry()),
    }


def iter_widgets(roots: Sequence[QWidget]) -> Iterable[QWidget]:
    """루트와 그 하위 위젯을 중복 없이 순회"""
    seen: set[int] = set()
    for root in roots:
        if sip.isdeleted(root):
            continue
        candidates: list[QWidget] = [root, *root.findChildren(QWidget)]
        for widget in candidates:
            if sip.isdeleted(widget):
                continue
            ident = id(widget)
            if ident in seen:
                continue
            seen.add(ident)
            yield widget


def _normalize_tokens(widget: QWidget) -> tuple[str, str]:
    """위젯 클래스 이름과 objectName을 소문자 비교용으로 반환"""
    return type(widget).__name__.lower(), widget.objectName().lower()


def is_text_clipping_whitelisted(widget: QWidget) -> bool:
    """의도된 말줄임 버튼/라벨, 파일명 열 등 잘림 허용 위젯인지 판별"""
    class_key, name_key = _normalize_tokens(widget)
    if any(token in class_key for token in CLIPPING_CLASS_TOKENS):
        return True
    if any(token in name_key for token in CLIPPING_OBJECT_TOKENS):
        return True
    return bool(widget.property("intentional_elide"))


def is_overlap_whitelisted(widget: QWidget) -> bool:
    """의도된 오버레이, 토스트, 도크, 플로팅 팝업 위젯인지 판별"""
    if isinstance(widget, (QMenu, QDockWidget)):
        return True
    flags = widget.windowFlags()
    overlay_flags = (
        Qt.WindowType.Popup
        | Qt.WindowType.ToolTip
        | Qt.WindowType.Tool
        | Qt.WindowType.SplashScreen
    )
    if bool(flags & overlay_flags):
        return True
    if widget.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents):
        return True
    class_key, name_key = _normalize_tokens(widget)
    if class_key in OVERLAP_CLASS_TOKENS:
        return True
    if any(token in class_key for token in ("overlay", "toast", "popup", "badge", "dock")):
        return True
    return any(token in name_key for token in OVERLAP_OBJECT_TOKENS)


def _display_button_text(text: str) -> str:
    """버튼 mnemonic 표시 문자(&)를 걷어낸 표시 문자열"""
    return text.replace("&&", "\ue000").replace("&", "").replace("\ue000", "&")


def _text_need_size(text: str, metrics: QFontMetrics) -> tuple[int, int]:
    """줄바꿈 없는 텍스트의 필요한 폭과 높이 계산"""
    lines = text.splitlines() or [text]
    width = max((metrics.horizontalAdvance(line) for line in lines), default=0)
    line_count = max(1, len(lines))
    height = metrics.height() if line_count == 1 else metrics.lineSpacing() * (line_count - 1) + metrics.height()
    return width, height


def _button_contents_rect(widget: QAbstractButton) -> QRect:
    """버튼 종류에 맞는 글자 표시 영역 계산"""
    contents = widget.contentsRect()
    style = widget.style()
    if style is None:
        return contents
    if isinstance(widget, QPushButton):
        opt = QStyleOptionButton()
        widget.initStyleOption(opt)
        rect = style.subElementRect(
            QStyle.SubElement.SE_PushButtonContents,
            opt,
            widget,
        )
        if rect.isValid() and rect.width() > 0 and rect.height() > 0:
            return rect
    if isinstance(widget, (QCheckBox, QRadioButton)):
        indicator = style.pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, None, widget)
        spacing_metric = (
            QStyle.PixelMetric.PM_RadioButtonLabelSpacing
            if isinstance(widget, QRadioButton)
            else QStyle.PixelMetric.PM_CheckBoxLabelSpacing
        )
        spacing = style.pixelMetric(spacing_metric, None, widget)
        return contents.adjusted(indicator + spacing, 0, 0, 0)
    return contents


def _tab_text_rect(tab_bar: QTabBar, index: int) -> QRect:
    """탭 하나의 글자 표시 영역 계산. 막대 밖으로 넘친 탭 사각형은 막대 안으로 자름"""
    tab_rect = tab_bar.tabRect(index).intersected(tab_bar.rect())
    if not tab_rect.isValid():
        return QRect()
    if tab_bar.elideMode() != Qt.TextElideMode.ElideNone:
        return tab_rect
    return tab_rect.adjusted(TAB_TEXT_H_PADDING_PX // 2, 0, -(TAB_TEXT_H_PADDING_PX // 2), 0)


def _tab_width_follows_stylesheet(tab_bar: QTabBar) -> bool:
    """탭 크기를 QSS의 탭 규칙이 정하는지 판별

    - `QTabBar::tab` 글꼴은 `widget.font()`에 반영되지 않아 위젯 글꼴로 잰 필요 폭이 실제와 다름
    """
    current: QWidget | None = tab_bar
    while current is not None:
        if "QTabBar::tab" in current.styleSheet():
            return True
        current = current.parentWidget()
    app = QApplication.instance()
    return isinstance(app, QApplication) and "QTabBar::tab" in app.styleSheet()


def find_text_clipping_findings(  # noqa: C901
    roots: Sequence[QWidget],
    *,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> list[Finding]:
    """R1: 가시 텍스트 위젯의 필요 폭/높이가 표시 영역을 넘는 경우 탐지"""
    findings: list[Finding] = []
    for widget in iter_widgets(roots):
        if not widget.isVisible() or widget.width() <= 0 or widget.height() <= 0:
            continue
        if is_text_clipping_whitelisted(widget):
            continue
        metrics = QFontMetrics(widget.font())
        if isinstance(widget, QLabel):
            if not widget.pixmap().isNull():
                continue
            text = widget.text()
            if not text:
                continue
            if widget.textFormat() == Qt.TextFormat.RichText or (
                widget.textFormat() == Qt.TextFormat.AutoText
                and _RICH_TEXT_TAG_RE.search(text) is not None
            ):
                continue
            margin = widget.margin()
            avail = widget.contentsRect().adjusted(margin, margin, -margin, -margin)
            if avail.width() <= 0 or avail.height() <= 0:
                continue
            if widget.wordWrap():
                bounds = metrics.boundingRect(
                    QRect(0, 0, avail.width(), WORD_WRAP_BOUNDING_HEIGHT_PX),
                    Qt.TextFlag.TextWordWrap,
                    text,
                )
                needed_w, needed_h = avail.width(), bounds.height()
            else:
                needed_w, needed_h = _text_need_size(text, metrics)
            if (
                needed_w > avail.width() + CLIP_TOLERANCE_PX
                or needed_h > avail.height() + CLIP_TOLERANCE_PX
            ):
                findings.append(
                    Finding(
                        rule_id=RULE_TEXT_CLIPPING,
                        severity=SEVERITY_ERROR,
                        detail=(
                            f"라벨 글자가 표시 영역을 넘습니다: 필요 {needed_w}x{needed_h}, "
                            f"영역 {avail.width()}x{avail.height()}"
                        ),
                        text=text[:200],
                        scenario=scenario,
                        step=step,
                        capture=capture,
                        **widget_fields(widget),
                    )
                )
        elif isinstance(widget, QTabBar):
            elides = widget.elideMode() != Qt.TextElideMode.ElideNone
            styled = _tab_width_follows_stylesheet(widget)
            for index in range(widget.count()):
                text = widget.tabText(index)
                if not text:
                    continue
                rect = _tab_text_rect(widget, index)
                if rect.width() <= 0 or rect.height() <= 0:
                    continue
                needed_w, needed_h = _text_need_size(text, metrics)
                if styled:
                    # - Qt가 QSS 글꼴로 탭 크기를 정하므로 막대 끝에서 잘리고 넘겨 볼 수 없는 탭만 탐지
                    width_clipped = (
                        not elides
                        and not widget.usesScrollButtons()
                        and not widget.rect().contains(widget.tabRect(index))
                    )
                else:
                    width_clipped = (not elides) and needed_w > rect.width() + CLIP_TOLERANCE_PX
                height_clipped = needed_h > rect.height() + CLIP_TOLERANCE_PX
                if width_clipped or height_clipped:
                    findings.append(
                        Finding(
                            rule_id=RULE_TEXT_CLIPPING,
                            severity=SEVERITY_ERROR,
                            detail=(
                                f"탭 글자가 표시 영역을 넘습니다: 필요 {needed_w}x{needed_h}, "
                                f"영역 {rect.width()}x{rect.height()}"
                            ),
                            text=text[:200],
                            scenario=scenario,
                            step=step,
                            capture=capture,
                            **widget_fields(widget),
                        )
                    )
        elif isinstance(widget, QAbstractButton):
            if (
                isinstance(widget, QToolButton)
                and widget.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
                and not widget.icon().isNull()
            ):
                continue
            text = _display_button_text(widget.text())
            if not text:
                continue
            rect = _button_contents_rect(widget)
            if rect.width() <= 0 or rect.height() <= 0:
                continue
            needed_w, needed_h = _text_need_size(text, metrics)
            icon_extra = 0
            if not widget.icon().isNull():
                icon_extra = widget.iconSize().width() + 4
            if (
                needed_w + icon_extra > rect.width() + CLIP_TOLERANCE_PX
                or needed_h > rect.height() + CLIP_TOLERANCE_PX
            ):
                findings.append(
                    Finding(
                        rule_id=RULE_TEXT_CLIPPING,
                        severity=SEVERITY_ERROR,
                        detail=(
                            f"버튼 글자가 표시 영역을 넘습니다: 필요 {needed_w + icon_extra}x{needed_h}, "
                            f"영역 {rect.width()}x{rect.height()}"
                        ),
                        text=text[:200],
                        scenario=scenario,
                        step=step,
                        capture=capture,
                        **widget_fields(widget),
                    )
                )
    return findings


def is_gulim_font_family(family: str) -> bool:
    """실제 해석된 글꼴 이름이 시스템 대체 굴림 계열인지 판별"""
    lowered = family.strip().lower()
    return any(token in lowered for token in GULIM_FONT_TOKENS)


def find_unsupported_glyph_char(font: QFont, text: str) -> str | None:
    """해석된 기본 글꼴이 지원하지 않아 시스템 대체 글꼴을 쓰게 되는 첫 문자 반환"""
    raw_font = QRawFont.fromFont(font)
    if not raw_font.isValid():
        return None
    for ch in text:
        if not ch.isalnum():
            continue
        if not raw_font.supportsCharacter(ord(ch)):
            return ch
    return None


def find_fallback_font_findings(
    roots: Sequence[QWidget],
    *,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> list[Finding]:
    """R1 보조: 앱 글꼴 적용 뒤에도 시스템 대체 글꼴(굴림 또는 글리프 미지원)로 그려지는 텍스트 위젯 탐지"""
    findings: list[Finding] = []
    for widget in iter_widgets(roots):
        if not widget.isVisible() or widget.width() <= 0 or widget.height() <= 0:
            continue
        text = ""
        if isinstance(widget, QLabel):
            if not widget.pixmap().isNull():
                continue
            text = widget.text()
        elif isinstance(widget, QAbstractButton):
            if (
                isinstance(widget, QToolButton)
                and widget.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
                and not widget.icon().isNull()
            ):
                continue
            text = _display_button_text(widget.text())
        elif isinstance(widget, QTabBar):
            text = " ".join(widget.tabText(i) for i in range(widget.count())).strip()
        if not text:
            continue
        resolved_family = QFontInfo(widget.font()).family()
        if is_gulim_font_family(resolved_family):
            detail = f"앱 글꼴 대신 시스템 대체 글꼴({resolved_family})로 렌더링됩니다"
        else:
            missing_char = find_unsupported_glyph_char(widget.font(), text)
            if missing_char is None:
                continue
            detail = (
                f"해석된 글꼴({resolved_family})이 문자 '{missing_char}'를 지원하지 않아 "
                "시스템 대체 글꼴로 렌더링됩니다"
            )
        findings.append(
            Finding(
                rule_id=RULE_TEXT_CLIPPING,
                severity=SEVERITY_ERROR,
                detail=detail,
                text=text[:200],
                scenario=scenario,
                step=step,
                capture=capture,
                **widget_fields(widget),
            )
        )
    return findings


def overlap_area(a: QRect, b: QRect) -> int:
    """두 사각형 교집합의 면적(픽셀 제곱)"""
    intersection = a.intersected(b)
    if not intersection.isValid():
        return 0
    return intersection.width() * intersection.height()


def find_sibling_overlap_findings(
    roots: Sequence[QWidget],
    *,
    min_area: int = OVERLAP_MIN_AREA_PX2,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> list[Finding]:
    """R2: 같은 부모의 가시 형제 위젯이 임계 면적을 넘게 겹치는 경우 탐지"""
    findings: list[Finding] = []
    checked_parents: set[int] = set()
    for widget in iter_widgets(roots):
        if not widget.isVisible():
            continue
        children = [
            child
            for child in widget.children()
            if isinstance(child, QWidget)
            and not child.isWindow()
            and child.isVisible()
            and not is_overlap_whitelisted(child)
        ]
        parent_id = id(widget)
        if parent_id in checked_parents:
            continue
        checked_parents.add(parent_id)
        for first_index in range(len(children)):
            first = children[first_index]
            for second in children[first_index + 1 :]:
                area = overlap_area(first.geometry(), second.geometry())
                if area <= min_area:
                    continue
                findings.append(
                    Finding(
                        rule_id=RULE_SIBLING_OVERLAP,
                        severity=SEVERITY_ERROR,
                        detail=(
                            f"형제 위젯이 {area}px^2 겹칩니다: "
                            f"{first.objectName() or type(first).__name__}와 "
                            f"{second.objectName() or type(second).__name__}"
                        ),
                        widget=first.objectName() or type(first).__name__,
                        widget_class=type(first).__name__,
                        path=widget_path(first),
                        geometry=format_geometry(first.geometry().intersected(second.geometry())),
                        scenario=scenario,
                        step=step,
                        capture=capture,
                    )
                )
    return findings


def is_rect_outside_screen(
    rect: QRect,
    available: QRect,
    *,
    tolerance: int = SCREEN_BOUNDS_TOLERANCE_PX,
) -> bool:
    """사각형이 화면 가용 영역 밖으로 허용 오차 이상 나갔는지 판별"""
    if rect.width() <= 0 or rect.height() <= 0 or available.width() <= 0 or available.height() <= 0:
        return False
    return (
        rect.left() < available.left() - tolerance
        or rect.top() < available.top() - tolerance
        or rect.right() > available.right() + tolerance
        or rect.bottom() > available.bottom() + tolerance
    )


def _visible_top_level_widgets() -> list[QWidget]:
    """가시 최상위 창, 활성 팝업, 가시 메뉴 목록"""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return []
    widgets: list[QWidget] = []
    seen: set[int] = set()
    for widget in app.topLevelWidgets():
        if sip.isdeleted(widget) or not widget.isVisible():
            continue
        ident = id(widget)
        if ident not in seen:
            seen.add(ident)
            widgets.append(widget)
    popup = app.activePopupWidget()
    if popup is not None and not sip.isdeleted(popup) and popup.isVisible() and id(popup) not in seen:
        seen.add(id(popup))
        widgets.append(popup)
    for widget in app.allWidgets():
        if isinstance(widget, QMenu) and widget.isVisible() and id(widget) not in seen:
            seen.add(id(widget))
            widgets.append(widget)
    return widgets


def offscreen_bounds(widget: QWidget, screen: Any) -> QRect:
    """창이 벗어나면 안 되는 화면 영역

    - 전체화면 창과 Qt 팝업 메뉴는 화면 전체가 기준. Windows에서 Qt는 메뉴를 작업 표시줄 위까지
      최상위 창으로 배치하므로 가용 영역을 기준으로 하면 정상 배치를 이탈로 판정함
    """
    if widget.isFullScreen() or isinstance(widget, QMenu):
        return screen.geometry()
    return screen.availableGeometry()


def find_offscreen_findings(
    roots: Sequence[QWidget],
    *,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> list[Finding]:
    """R3: 가시 최상위 창, 팝업, 메뉴가 속한 화면 영역 밖으로 나가는 경우 탐지"""
    findings: list[Finding] = []
    candidates = _visible_top_level_widgets()
    candidate_ids = {id(item) for item in candidates}
    for root in roots:
        if sip.isdeleted(root):
            continue
        window = root.window()
        if window is None or sip.isdeleted(window):
            continue
        if window.isVisible() and id(window) not in candidate_ids:
            candidates.append(window)
            candidate_ids.add(id(window))
    primary = QGuiApplication.primaryScreen()
    for widget in candidates:
        rect = widget.geometry()
        screen = QGuiApplication.screenAt(rect.center()) or widget.screen() or primary
        if screen is None:
            continue
        bounds = offscreen_bounds(widget, screen)
        if not is_rect_outside_screen(rect, bounds):
            continue
        findings.append(
            Finding(
                rule_id=RULE_OFFSCREEN,
                severity=SEVERITY_ERROR,
                detail=(
                    f"창이 화면 영역({bounds.x()},{bounds.y()},"
                    f"{bounds.width()}x{bounds.height()}) 밖으로 나갑니다"
                ),
                scenario=scenario,
                step=step,
                capture=capture,
                **widget_fields(widget),
            )
        )
    return findings


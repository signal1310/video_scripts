"""실화면 UX 자동 탐색 테마 규칙 오라클: 명도 대비와 전환 뒤 스타일/팔레트 갱신(R6)

- WCAG 상대 휘도 비율 계산은 순수 함수로 분리해 단위 테스트 가능하게 함
- 대비 기준은 3.0:1이며 위젯 자체 스타일시트 색이 있으면 팔레트보다 우선함
- 색 정보상 미달인 위젯만 실제로 그려 다시 판정함
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from typing import Any

from PyQt6 import sip
from PyQt6.QtCore import QRect
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QTextEdit,
    QWidget,
)
from scripts.ux_probe_rules import (
    RULE_THEME_CONTRAST,
    SEVERITY_ERROR,
    SEVERITY_WARNING,
    Finding,
    exclude_from_stall,
    find_fallback_font_findings,
    find_offscreen_findings,
    find_sibling_overlap_findings,
    find_text_clipping_findings,
    iter_widgets,
    widget_fields,
)

CONTRAST_MIN_RATIO: float = 3.0
CONTRAST_IGNORED_OBJECT_TOKENS: tuple[str, ...] = ("separator", "divider")
RENDERED_OPAQUE_MIN_ALPHA: int = 128
# - 경계선이나 안티앨리어싱의 고립 화소를 글자색으로 보지 않는 최소 화소 수
RENDERED_FOREGROUND_MIN_PIXELS: int = 4
_PSEUDO_BLOCK_RE = re.compile(
    r"[^{}]*:(?:hover|pressed|disabled|checked|focus|selected)[^{}]*\{[^{}]*\}",
    re.IGNORECASE,
)
_QSS_COLOR_RE = re.compile(
    r"(?i)(?<![a-zA-Z-])(color|background(?:-color)?)\s*:\s*(#[0-9a-f]{3,6}|rgb\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\))"
)
_RGB_FUNC_RE = re.compile(r"^rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$", re.IGNORECASE)


def parse_color(value: str) -> tuple[int, int, int] | None:
    """#RRGGBB, #RGB, rgb(r, g, b) 색상 문자열을 RGB 정수 삼중쌍으로 변환. 해석 실패 시 None"""
    text = value.strip()
    if text.startswith("#"):
        if len(text) == 7:
            try:
                return int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16)
            except ValueError:
                return None
        if len(text) == 4:
            try:
                return (
                    int(text[1] * 2, 16),
                    int(text[2] * 2, 16),
                    int(text[3] * 2, 16),
                )
            except ValueError:
                return None
        return None
    rgb_match = _RGB_FUNC_RE.match(text)
    if rgb_match is not None:
        r, g, b = (int(rgb_match.group(i)) for i in (1, 2, 3))
        if all(0 <= channel <= 255 for channel in (r, g, b)):
            return r, g, b
    return None


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    """sRGB 상대 휘도 계산"""
    channels: list[float] = []
    for value in rgb:
        c = value / 255.0
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    """두 색의 명도 대비 비율(1~21)"""
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def contrast_meets_minimum(
    fg: tuple[int, int, int],
    bg: tuple[int, int, int],
    *,
    minimum: float = CONTRAST_MIN_RATIO,
) -> bool:
    """명도 대비가 기준 이상인지 판별"""
    return contrast_ratio(fg, bg) >= minimum


def _color_tuple(color: QColor) -> tuple[int, int, int]:
    return color.red(), color.green(), color.blue()


def _color_from_sheet(sheet: str) -> tuple[tuple[int, int, int] | None, tuple[int, int, int] | None]:
    """위젯 자체 스타일시트의 일반 상태 블록에서 color/background-color 색 추출"""
    cleaned = _PSEUDO_BLOCK_RE.sub("", sheet)
    fg: tuple[int, int, int] | None = None
    bg: tuple[int, int, int] | None = None
    for match in _QSS_COLOR_RE.finditer(cleaned):
        key = match.group(1).lower()
        rgb = parse_color(match.group(2))
        if rgb is None:
            continue
        if key == "color":
            fg = rgb
        else:
            bg = rgb
    return fg, bg


def _blend_rgb(
    fg: tuple[int, int, int],
    bg: tuple[int, int, int],
    alpha: int,
) -> tuple[int, int, int]:
    """알파(0..255) 비율로 전경색을 배경색 위에 합성"""
    ratio = max(0.0, min(1.0, alpha / 255.0))
    return (
        round(fg[0] * ratio + bg[0] * (1.0 - ratio)),
        round(fg[1] * ratio + bg[1] * (1.0 - ratio)),
        round(fg[2] * ratio + bg[2] * (1.0 - ratio)),
    )


def _resolve_ancestor_bg(widget: QWidget) -> tuple[int, int, int]:
    """투명 배경 위젯의 실제 불투명 조상 배경색을 탐색"""
    group = QPalette.ColorGroup.Active
    current: QWidget | None = widget.parentWidget()
    while current is not None and not sip.isdeleted(current):
        _, sheet_bg = _color_from_sheet(current.styleSheet())
        if sheet_bg is not None:
            return sheet_bg
        bg = current.palette().color(group, QPalette.ColorRole.Window)
        if bg.alpha() > 0:
            return _color_tuple(bg)
        current = current.parentWidget()
    fallback = widget.palette().color(group, QPalette.ColorRole.Window)
    return _color_tuple(fallback)


def _widget_colors(widget: QWidget) -> tuple[tuple[int, int, int], tuple[int, int, int]] | None:
    """위젯의 가시 텍스트 전경색과 배경색 추출"""
    palette = widget.palette()
    group = QPalette.ColorGroup.Active
    if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QComboBox)):
        fg_role = QPalette.ColorRole.Text
        bg_role = QPalette.ColorRole.Base
    elif isinstance(widget, QAbstractButton):
        fg_role = QPalette.ColorRole.ButtonText
        bg_role = QPalette.ColorRole.Button
    else:
        fg_role = QPalette.ColorRole.WindowText
        bg_role = QPalette.ColorRole.Window
    fg_color = palette.color(group, fg_role)
    bg_color = palette.color(group, bg_role)
    fg_rgb = _color_tuple(fg_color)
    sheet_fg, sheet_bg = _color_from_sheet(widget.styleSheet())
    if sheet_fg is not None:
        fg_rgb = sheet_fg
    if sheet_bg is not None:
        bg_rgb = sheet_bg
    elif bg_color.alpha() == 0:
        bg_rgb = _resolve_ancestor_bg(widget)
    elif bg_color.alpha() < 255:
        bg_rgb = _blend_rgb(_color_tuple(bg_color), _resolve_ancestor_bg(widget), bg_color.alpha())
    else:
        bg_rgb = _color_tuple(bg_color)
    if fg_color.alpha() == 0 and sheet_fg is None:
        return None
    return fg_rgb, bg_rgb


def _is_readable_text(text: str) -> bool:
    """구분 기호만 있는 장식 문자가 아니라 읽을 수 있는 글자가 들어 있는지 판별"""
    return any(ch.isalnum() for ch in text)


def _widget_has_text(widget: QWidget) -> bool:
    """대비 검사 대상 텍스트가 있는 위젯인지 판별"""
    name_lower = widget.objectName().lower()
    if any(token in name_lower for token in CONTRAST_IGNORED_OBJECT_TOKENS):
        return False
    if isinstance(widget, QLabel):
        return _is_readable_text(widget.text())
    if isinstance(widget, QAbstractButton):
        return _is_readable_text(widget.text())
    if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit)):
        raw = widget.toPlainText() if not isinstance(widget, QLineEdit) else widget.text()
        return _is_readable_text(raw)
    if isinstance(widget, QComboBox):
        return _is_readable_text(widget.currentText())
    return False


def rendered_contrast_ratio(widget: QWidget) -> float | None:
    """위젯 글자 영역을 실제로 그려 배경(최다 색)과 가장 대비되는 글자색의 비율을 반환

    - 항상 어두운 영상 위 화면처럼 QSS 선택자나 직접 그리기로 정한 배경은 팔레트로 알 수 없음
    - 그릴 영역이나 불투명 화소가 없으면 None
    """
    rect = widget.contentsRect().adjusted(1, 1, -1, -1)
    window = widget.window()
    if window is None or not rect.isValid():
        return None
    image = window.grab(QRect(widget.mapTo(window, rect.topLeft()), rect.size())).toImage()
    counts: Counter[tuple[int, int, int]] = Counter()
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.alpha() >= RENDERED_OPAQUE_MIN_ALPHA:
                counts[_color_tuple(color)] += 1
    if not counts:
        return None
    background = counts.most_common(1)[0][0]
    return max(
        (
            contrast_ratio(color, background)
            for color, count in counts.items()
            if count >= RENDERED_FOREGROUND_MIN_PIXELS
        ),
        default=None,
    )


def find_contrast_findings(
    roots: Sequence[QWidget],
    *,
    minimum: float = CONTRAST_MIN_RATIO,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> list[Finding]:
    """R6: 가시 텍스트 위젯의 전경/배경 명도 대비가 기준 미달인 경우 탐지"""
    findings: list[Finding] = []
    for widget in iter_widgets(roots):
        if not widget.isVisible() or not widget.isEnabled():
            continue
        if not _widget_has_text(widget):
            continue
        colors = _widget_colors(widget)
        if colors is None:
            continue
        fg_rgb, bg_rgb = colors
        ratio = contrast_ratio(fg_rgb, bg_rgb)
        if ratio >= minimum:
            continue
        with exclude_from_stall():
            rendered = rendered_contrast_ratio(widget)
        if rendered is not None and rendered >= minimum:
            continue
        text = ""
        if isinstance(widget, (QLabel, QAbstractButton, QLineEdit)):
            text = widget.text()[:120]
        elif isinstance(widget, QComboBox):
            text = widget.currentText()[:120]
        findings.append(
            Finding(
                rule_id=RULE_THEME_CONTRAST,
                severity=SEVERITY_ERROR,
                detail=(
                    f"텍스트 명도 대비 {ratio:.2f}:1이 기준 {minimum:.1f}:1 미만입니다 "
                    f"(전경 {fg_rgb}, 배경 {bg_rgb})"
                ),
                text=text,
                scenario=scenario,
                step=step,
                capture=capture,
                **widget_fields(widget),
            )
        )
    return findings


def find_stale_theme_findings(
    active_palette: Any,
    previous_palette: Any | None,
    roots: Sequence[QWidget],
    *,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> list[Finding]:
    """R6: 테마 전환 뒤 이전 배경색 스타일시트나 팔레트가 남은 위젯 탐지"""
    findings: list[Finding] = []
    active_bg = str(getattr(active_palette, "bg_base", "")).lower()
    previous_bg = str(getattr(previous_palette, "bg_base", "")).lower() if previous_palette is not None else ""
    if previous_palette is None or not previous_bg or previous_bg == active_bg:
        return findings
    for widget in iter_widgets(roots):
        if sip.isdeleted(widget) or not widget.isVisible():
            continue
        sheet = widget.styleSheet().lower()
        if sheet and previous_bg in sheet and active_bg not in sheet:
            findings.append(
                Finding(
                    rule_id=RULE_THEME_CONTRAST,
                    severity=SEVERITY_ERROR,
                    detail="테마 전환 뒤 이전 테마 배경색 스타일시트가 남아 있습니다",
                    scenario=scenario,
                    step=step,
                    capture=capture,
                    **widget_fields(widget),
                )
            )
            continue
        if widget.isWindow():
            window_color = widget.palette().color(
                QPalette.ColorGroup.Active, QPalette.ColorRole.Window
            )
            actual_hex = f"#{window_color.red():02x}{window_color.green():02x}{window_color.blue():02x}"
            if actual_hex == previous_bg and actual_hex != active_bg:
                findings.append(
                    Finding(
                        rule_id=RULE_THEME_CONTRAST,
                        severity=SEVERITY_WARNING,
                        detail="테마 전환 뒤 위젯 팔레트가 이전 테마 배경색을 유지합니다",
                        scenario=scenario,
                        step=step,
                        capture=capture,
                        **widget_fields(widget),
                    )
                )
    return findings


def collect_tree_findings(
    roots: Sequence[QWidget],
    *,
    scenario: str = "",
    step: str = "",
    capture: str = "",
) -> list[Finding]:
    """R1(잘림/굴림 대체), R2, R3, R6 대비 검사를 한 번에 수행"""
    findings: list[Finding] = []
    findings.extend(find_text_clipping_findings(roots, scenario=scenario, step=step, capture=capture))
    findings.extend(find_fallback_font_findings(roots, scenario=scenario, step=step, capture=capture))
    findings.extend(find_sibling_overlap_findings(roots, scenario=scenario, step=step, capture=capture))
    findings.extend(find_offscreen_findings(roots, scenario=scenario, step=step, capture=capture))
    findings.extend(find_contrast_findings(roots, scenario=scenario, step=step, capture=capture))
    return findings

"""메뉴 항목의 체크 상태를 아이콘 칸 안 그림으로 그리는 모듈"""

from typing import Literal

from PyQt6.QtCore import QRect, QRectF, QSize, Qt
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QMenu, QPushButton, QToolButton, QWidgetAction

from src.gui.constants import CORNER_RADIUS_SMALL_PX, CORNER_RADIUS_SMALLEST_PX
from src.gui.styles.icons import MENU_CHECK_MARK_PX, get_active_palette, get_icon
from src.gui.styles.palettes import ThemePalette

# - 메뉴 아이콘 칸 폭. 체크 상자, 라디오 버튼, 강조한 아이콘을 모두 이 칸에 그려
#   글자 시작 자리가 항목 종류와 무관하게 같아짐
MENU_ICON_CANVAS_PX: int = 20
# - 칸 안에 그리는 실제 그림 크기와 가장자리 여백
MENU_ICON_ART_PX: int = 14
MENU_ICON_INSET_PX: int = (MENU_ICON_CANVAS_PX - MENU_ICON_ART_PX) // 2
# - 체크한 아이콘을 감싸는 강조 상자의 모서리 둥글기. 눈금의 작게 단계를 쓰고, 체크 상자는 MENU_BOX_RADIUS_PX를 씀
MENU_HIGHLIGHT_RADIUS_PX: int = CORNER_RADIUS_SMALL_PX
# - 체크 상자 모서리 둥글기. 앱의 QCheckBox 표시와 같은 눈금 단계를 써 두 곳이 같은 모양으로 보이게 함
MENU_BOX_RADIUS_PX: int = CORNER_RADIUS_SMALLEST_PX
# - 체크 상자와 라디오 버튼을 그리는 칸 크기. 아이콘 그림보다 키워 누르기 쉬운 크기로 보이게 하고,
#   글자 시작 자리는 칸 폭이 그대로라 움직이지 않음
MENU_TOGGLE_CELL_PX: int = 16
MENU_TOGGLE_INSET_PX: int = (MENU_ICON_CANVAS_PX - MENU_TOGGLE_CELL_PX) // 2
MENU_RADIO_DOT_PX: int = 7
MENU_BOX_CHECK_PX: int = 12
# - 강조 상자 크기. 아이콘 칸 전체를 감싸 아이콘 그림과 사방 3px 떨어지고,
#   테두리는 칸 가장자리 안쪽에 남겨 잘리지 않게 함
MENU_HIGHLIGHT_BOX_PX: int = MENU_ICON_CANVAS_PX
# - 드롭다운에서 아이콘 위에 얹는 체크 표시 크기. 칸 오른쪽 아래에 붙여 아이콘을 가리지 않음
MENU_ICON_OVERLAY_CHECK_PX: int = 9
# - 그 체크 표시 뒤에 까는 배경 원판 지름. 아이콘 획이 체크 표시와 섞이지 않게 함
MENU_ICON_OVERLAY_BADGE_PX: int = MENU_ICON_OVERLAY_CHECK_PX + 1

# - 같은 메뉴를 다시 표시할 때 이미 감싼 아이콘을 거듭 감싸지 않도록,
#   원본 아이콘과 감싼 결과의 cacheKey를 액션에 남김
_ORIGINAL_ICON_PROPERTY: str = "_menuCheckOriginalIcon"
_APPLIED_KEY_PROPERTY: str = "_menuCheckAppliedKey"
# - 액션 그림에 영향을 주는 값(테마 이름, 그림 종류, 원본 cacheKey)을 서명으로 남겨
#   같은 메뉴를 다시 표시할 때 바뀐 항목만 다시 그림. 40행 메뉴 기준 다시 그리기에 16ms가 들어감
# - 활성 여부는 QIcon.Mode.Disabled 픽스맵이 담당하므로 서명에 넣지 않고, 켜고 끌 때 다시 그리지 않음
_APPLIED_SIGNATURE_PROPERTY: str = "_menuCheckAppliedSignature"
# - 메뉴 크기는 글자와 항목 구성에도 달려 있어, 서명과 글자를 함께 남겨 달라졌을 때만 크기를 다시 잼
_MENU_SIGNATURE_PROPERTY: str = "_menuCheckMenuSignature"

MenuIconKind = Literal["icon", "box", "radio", "mark", "mark-icon", "pad"]
MenuIconSignature = tuple[str, MenuIconKind, int]
MenuEntrySignature = tuple[str, MenuIconSignature | None]


def apply_menu_check_indicators(menu: QMenu, palette: ThemePalette | None = None) -> None:
    """체크 가능한 항목이 있는 메뉴의 아이콘 칸에 체크 상태 그림을 채움

    - 아이콘이 있는 체크 항목은 체크 때만 아이콘 둘레에 강조 상자를 그림
    - 아이콘 없는 켜고 끄기 항목은 체크박스, 하나만 고르는 항목은 라디오 버튼
    - 버튼에 달린 드롭다운은 상자나 라디오 없이 체크 표시만 쓰고, 아이콘이 있으면 그 아이콘 위에
      메뉴 배경색 원판과 함께 얹음
    - QIcon의 On/Off 상태 그림이라 체크가 바뀌어도 다시 적용할 필요가 없음
    - 테마, 그림 종류, 원본 아이콘이 그대로면 그 항목을 다시 그리지 않고,
      메뉴 구성과 글자가 그대로면 크기 계산도 건너뜀
    """
    if not any(action.isCheckable() for action in menu.actions()):
        return
    active = palette if palette is not None else get_active_palette()
    dropdown = _is_button_dropdown(menu)
    entries: list[MenuEntrySignature] = []
    for action in menu.actions():
        if action.isSeparator() or isinstance(action, QWidgetAction):
            entries.append((action.text(), None))
            continue
        original = _original_icon(action)
        kind = _menu_icon_kind(action, original, dropdown)
        if kind is None:
            entries.append((action.text(), None))
            continue
        signature: MenuIconSignature = (
            active.name,
            kind,
            original.cacheKey(),
        )
        entries.append((action.text(), signature))
        if action.property(_APPLIED_SIGNATURE_PROPERTY) == signature:
            continue
        icon = _build_state_icon(original, active, kind)
        action.setIcon(icon)
        action.setProperty(_ORIGINAL_ICON_PROPERTY, original)
        action.setProperty(_APPLIED_KEY_PROPERTY, icon.cacheKey())
        action.setProperty(_APPLIED_SIGNATURE_PROPERTY, signature)
    menu_signature = tuple(entries)
    if menu.property(_MENU_SIGNATURE_PROPERTY) == menu_signature:
        return
    menu.setProperty(_MENU_SIGNATURE_PROPERTY, menu_signature)
    menu.adjustSize()


def _is_button_dropdown(menu: QMenu) -> bool:
    """툴바나 오버레이 버튼이 여는 드롭다운 메뉴인지 판정"""
    parent = menu.parent()
    if not isinstance(parent, (QPushButton, QToolButton)):
        return False
    return parent.menu() is menu


def _menu_icon_kind(
    action: QAction, original: QIcon, dropdown: bool
) -> MenuIconKind | None:
    """액션 하나에 그릴 그림 종류를 정하고, 그릴 것이 없으면 None

    - 감싼 결과가 아닌 원본 아이콘으로 판단해, 다시 적용해도 상자 항목이 아이콘 항목으로 바뀌지 않음
    """
    has_icon = not original.isNull()
    if not action.isCheckable():
        return "pad" if has_icon else None
    if dropdown:
        return "mark-icon" if has_icon else "mark"
    if has_icon:
        return "icon"
    group = action.actionGroup()
    return "radio" if group is not None and group.isExclusive() else "box"


def _original_icon(action: QAction) -> QIcon:
    """지금 아이콘이 이 모듈이 감싼 결과면 감싸기 전 원본을 돌려줌

    - 테마 전환이나 메뉴 재구성으로 앱이 아이콘을 다시 심으면 그 아이콘을 새 원본으로 씀
    """
    current = action.icon()
    applied_key = action.property(_APPLIED_KEY_PROPERTY)
    if isinstance(applied_key, int) and current.cacheKey() == applied_key:
        stored = action.property(_ORIGINAL_ICON_PROPERTY)
        if isinstance(stored, QIcon):
            return stored
    return current


def _build_state_icon(
    original: QIcon, palette: ThemePalette, kind: MenuIconKind
) -> QIcon:
    """해제, 체크 상태와 비활성 모드의 그림을 모두 담은 QIcon 생성

    두 상태를 함께 담아 두면 체크가 바뀔 때 Qt가 알아서 골라 그림
    """
    icon = QIcon()
    for scale in (1, 2):
        for checked, state in ((False, QIcon.State.Off), (True, QIcon.State.On)):
            for disabled, mode in (
                (False, QIcon.Mode.Normal),
                (True, QIcon.Mode.Disabled),
            ):
                pixmap = _render_state_pixmap(
                    original, palette, kind, checked, disabled, scale
                )
                icon.addPixmap(pixmap, mode, state)
    return icon


def _render_state_pixmap(
    original: QIcon,
    palette: ThemePalette,
    kind: MenuIconKind,
    checked: bool,
    disabled: bool,
    scale: int,
) -> QPixmap:
    """배율별 아이콘 칸 한 장을 그려 반환"""
    pixmap = QPixmap(QSize(MENU_ICON_CANVAS_PX * scale, MENU_ICON_CANVAS_PX * scale))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(scale, scale)
    if kind in ("box", "radio"):
        _paint_toggle(painter, palette, kind, checked, disabled)
    elif kind == "mark":
        if checked:
            color = palette.text_muted if disabled else palette.accent_blue
            _paint_check(painter, color, MENU_CHECK_MARK_PX)
    elif kind == "mark-icon":
        _paint_original_icon(painter, original, disabled)
        if checked:
            color = palette.text_muted if disabled else palette.accent_blue
            _paint_corner_check(painter, palette, color)
    elif kind == "icon" and checked:
        _paint_highlight_fill(painter, palette, disabled)
        _paint_original_icon(painter, original, disabled)
        _paint_highlight_border(painter, palette, disabled)
    else:
        _paint_original_icon(painter, original, disabled)
    painter.end()
    return pixmap


def _paint_original_icon(painter: QPainter, original: QIcon, disabled: bool) -> None:
    """아이콘 칸 가운데에 원본 아이콘을 그림"""
    if original.isNull():
        return
    rect = QRect(
        MENU_ICON_INSET_PX,
        MENU_ICON_INSET_PX,
        MENU_ICON_ART_PX,
        MENU_ICON_ART_PX,
    )
    mode = QIcon.Mode.Disabled if disabled else QIcon.Mode.Normal
    original.paint(painter, rect, Qt.AlignmentFlag.AlignCenter, mode)


def _highlight_rect() -> QRectF:
    """강조 상자가 그릴 사각형

    - 테두리 중심선을 반 픽셀 안쪽에 두어 1px 테두리가 칸 가장자리에 잘리지 않고 남게 함
    """
    return QRectF(0.5, 0.5, MENU_HIGHLIGHT_BOX_PX - 1.0, MENU_HIGHLIGHT_BOX_PX - 1.0)


def _paint_highlight_fill(
    painter: QPainter, palette: ThemePalette, disabled: bool
) -> None:
    """체크한 아이콘 뒤에 선택 배경을 깖

    - 비활성 항목은 채움 없이 테두리만 그려 활성 항목과 구분
    """
    if disabled:
        return
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(palette.bg_selected))
    painter.drawRoundedRect(
        _highlight_rect(),
        MENU_HIGHLIGHT_RADIUS_PX,
        MENU_HIGHLIGHT_RADIUS_PX,
    )


def _paint_highlight_border(
    painter: QPainter, palette: ThemePalette, disabled: bool
) -> None:
    """강조 상자 테두리를 아이콘 위에 그림

    - 아이콘 획에 지워지지 않도록 아이콘을 그린 뒤에 그리고, 상자를 아이콘 그림보다 크게 잡아
      테두리가 아이콘 획과 겹치지 않게 함
    - 이 상자는 체크 상자가 아니라 아이콘에 체크되었다는 표시 테두리라 둥근 모서리를 유지함
    """
    border = palette.text_muted if disabled else palette.accent_blue
    painter.setPen(QPen(QColor(border), 1))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(
        _highlight_rect(),
        MENU_HIGHLIGHT_RADIUS_PX,
        MENU_HIGHLIGHT_RADIUS_PX,
    )


def _paint_toggle(
    painter: QPainter,
    palette: ThemePalette,
    kind: MenuIconKind,
    checked: bool,
    disabled: bool,
) -> None:
    """체크박스나 라디오 버튼을 그리고, 체크 상태면 체크 표시나 가운데 점을 넣음

    - 체크박스는 모서리를 살짝 둥글린 사각형으로 그리고, 라디오 버튼만 원으로 그림
    - 비활성 항목의 해제 상자는 활성보다 배경에 가까운 테두리 토큰을 써서 꺼진 느낌을 냄
    """
    checked_border = palette.text_muted if disabled else palette.accent_blue
    unchecked_border = palette.fg_cell_inactive if disabled else palette.text_muted
    border = checked_border if checked else unchecked_border
    painter.setPen(QPen(QColor(border), 1))
    painter.setBrush(
        QColor(palette.bg_selected)
        if checked and not disabled
        else Qt.BrushStyle.NoBrush
    )
    rect = QRectF(
        MENU_TOGGLE_INSET_PX + 0.5,
        MENU_TOGGLE_INSET_PX + 0.5,
        MENU_TOGGLE_CELL_PX - 1.0,
        MENU_TOGGLE_CELL_PX - 1.0,
    )
    if kind == "radio":
        painter.drawEllipse(rect)
    else:
        painter.drawRoundedRect(
            rect, MENU_BOX_RADIUS_PX, MENU_BOX_RADIUS_PX
        )
    if checked:
        _paint_mark(painter, palette, kind, disabled)


def _paint_mark(
    painter: QPainter, palette: ThemePalette, kind: MenuIconKind, disabled: bool
) -> None:
    """체크 표시나 라디오 가운데 점을 칸 가운데에 그림"""
    color = palette.text_muted if disabled else palette.accent_blue
    if kind == "radio":
        center = MENU_ICON_CANVAS_PX / 2
        start = center - MENU_RADIO_DOT_PX / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(
            QRectF(start, start, float(MENU_RADIO_DOT_PX), float(MENU_RADIO_DOT_PX))
        )
        return
    _paint_check(painter, color, MENU_BOX_CHECK_PX)


def _paint_check(painter: QPainter, color: str, size_px: int) -> None:
    """아이콘 칸 가운데에 지정 색, 크기의 체크 표시를 그림"""
    inset = (MENU_ICON_CANVAS_PX - size_px) // 2
    get_icon("check", color=color, size=size_px).paint(
        painter, QRect(inset, inset, size_px, size_px)
    )


def _paint_corner_check(painter: QPainter, palette: ThemePalette, color: str) -> None:
    """아이콘 칸 오른쪽 아래에 아이콘 위로 얹는 작은 체크 표시를 그림

    - 아이콘 획 위에 바로 그리면 모양이 섞이므로 메뉴 배경색 원판을 먼저 깔아 체크 표시를 떼어 냄
    """
    radius = MENU_ICON_OVERLAY_BADGE_PX / 2
    center = MENU_ICON_CANVAS_PX - radius
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(palette.bg_card))
    painter.drawEllipse(
        QRectF(center - radius, center - radius, radius * 2, radius * 2)
    )
    inset = MENU_ICON_CANVAS_PX - MENU_ICON_OVERLAY_CHECK_PX
    get_icon("check", color=color, size=MENU_ICON_OVERLAY_CHECK_PX).paint(
        painter,
        QRect(inset, inset, MENU_ICON_OVERLAY_CHECK_PX, MENU_ICON_OVERLAY_CHECK_PX),
    )

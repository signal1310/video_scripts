"""메뉴 항목의 체크 상태를 아이콘 칸이나 고른 값 막대로 그리는 모듈"""

from typing import Literal

from PyQt6.QtCore import QEvent, QObject, QRect, QRectF, QSize, Qt
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPaintEvent, QPen, QPixmap
from PyQt6.QtWidgets import QMenu, QPushButton, QToolButton, QWidget, QWidgetAction

from src.gui.constants import CORNER_RADIUS_SMALLEST_PX
from src.gui.styles.choice_marker import choice_bar_rect, paint_choice_bar
from src.gui.styles.icons import CHECK_QSS_STROKE_WIDTH, get_active_palette, get_icon
from src.gui.styles.palettes import ThemePalette

# - 메뉴 아이콘 칸 폭. Qt QMenu 기본 아이콘 크기(PM_SmallIconSize = 16)에 맞춰
#   체크 항목이 없는 일반 메뉴와 아이콘 크기가 동일하게 유지되고, 체크박스도 QCheckBox(16px)와 같아짐
MENU_ICON_CANVAS_PX: int = 16
# - 칸 안에 그리는 실제 그림 크기와 가장자리 여백
MENU_ICON_ART_PX: int = 14
MENU_ICON_INSET_PX: int = (MENU_ICON_CANVAS_PX - MENU_ICON_ART_PX) // 2
# - 체크한 아이콘을 감싸는 강조 상자의 모서리 둥글기. 16px 칸에서 과하게 둥글지 않도록 가장 작은 단계를 씀
MENU_HIGHLIGHT_RADIUS_PX: int = CORNER_RADIUS_SMALLEST_PX
# - 체크 상자 모서리 둥글기. 앱의 QCheckBox 표시와 같은 눈금 단계를 써 두 곳이 같은 모양으로 보이게 함
MENU_BOX_RADIUS_PX: int = CORNER_RADIUS_SMALLEST_PX
# - 체크 상자와 라디오 버튼을 그리는 칸 크기. 16px 캔버스 안의 일반 아이콘(14px)과 같은 시각 크기로 맞춤
MENU_TOGGLE_CELL_PX: int = 14
MENU_TOGGLE_INSET_PX: int = (MENU_ICON_CANVAS_PX - MENU_TOGGLE_CELL_PX) // 2
MENU_RADIO_DOT_PX: int = 6
MENU_BOX_CHECK_PX: int = 10
# - 강조 상자 크기. 아이콘 칸 전체를 감싸고, 체크된 아이콘 그림은 사방 3px 안쪽에 두어
#   1px 테두리와 아이콘 사이에 2px 빈 여백을 남김
MENU_HIGHLIGHT_BOX_PX: int = MENU_ICON_CANVAS_PX
MENU_HIGHLIGHT_ICON_PX: int = 10
MENU_HIGHLIGHT_ICON_INSET_PX: int = (MENU_ICON_CANVAS_PX - MENU_HIGHLIGHT_ICON_PX) // 2
# - 버튼 드롭다운에서 체크 표시를 오른쪽 끝 대신 고른 값 행의 왼쪽 막대로 그리는 메뉴임을
#   알리는 동적 속성과 값. QSS가 이 속성으로 고른 값 행과 마우스가 가리키는 행을 같은 배경으로 칠함
MENU_DROPDOWN_PROPERTY: str = "menuDropdownChoice"
MENU_DROPDOWN_VALUE: str = "true"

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

MenuIconKind = Literal["icon", "box", "radio", "pad"]
MenuIconSignature = tuple[str, MenuIconKind, int]
MenuEntrySignature = tuple[str, MenuIconSignature | None]


def apply_menu_check_indicators(menu: QMenu, palette: ThemePalette | None = None) -> None:
    """메뉴 아이콘 칸에 체크 상태 그림과 통일된 16px 아이콘 캔버스를 채움

    - 아이콘이 있는 체크 항목은 체크 때만 아이콘 둘레에 강조 상자를 그림
    - 아이콘 없는 켜고 끄기 항목은 체크박스, 하나만 고르는 항목은 라디오 버튼
    - 체크 항목이 없는 메뉴의 아이콘도 16px 캔버스 안 14px 그림으로 맞춰 Qt 14->16 확대 흐림과 크기 차이를 없앰
    - 버튼에 달린 드롭다운은 아이콘 칸을 쓰지 않고 고른 값 행의 왼쪽에 막대를 그림
    - QIcon의 On/Off 상태 그림이라 체크가 바뀌어도 다시 적용할 필요가 없음
    - 테마, 그림 종류, 원본 아이콘이 그대로면 그 항목을 다시 그리지 않고,
      메뉴 구성과 글자가 그대로면 크기 계산도 건너뜀
    """
    active = palette if palette is not None else get_active_palette()
    if _is_button_dropdown(menu):
        _apply_dropdown_choice(menu, active)
        return
    if not any(
        action.isCheckable() or not _original_icon(action).isNull()
        for action in menu.actions()
        if not action.isSeparator() and not isinstance(action, QWidgetAction)
    ):
        return
    entries: list[MenuEntrySignature] = []
    for action in menu.actions():
        if action.isSeparator() or isinstance(action, QWidgetAction):
            entries.append((action.text(), None))
            continue
        original = _original_icon(action)
        kind = _menu_icon_kind(action, original)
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


def _dropdown_checked_action(action: QAction) -> bool:
    """고른 값 막대를 그릴 수 있는 드롭다운 항목인지 판정

    - 행 전체를 위젯으로 그리는 항목은 그 위젯이 막대를 직접 맡음
    """
    if action.isSeparator() or isinstance(action, QWidgetAction):
        return False
    return action.isCheckable()


def _apply_dropdown_choice(menu: QMenu, palette: ThemePalette) -> None:
    """버튼 드롭다운의 고른 값 표시를 아이콘 칸 대신 행 왼쪽 막대로 그림

    - 항목 아이콘은 감싸지 않고 그대로 두어 왼쪽 아이콘 칸을 차지하지 않게 함
    - 막대는 메뉴가 직접 그리는 항목 위에 겹친 위젯이 그리므로 항목 아이콘을 바꾸지 않음
    """
    if not any(_dropdown_checked_action(action) for action in menu.actions()):
        _reset_dropdown_choice(menu)
        return
    for action in menu.actions():
        if _dropdown_checked_action(action):
            _restore_original_icon(action)
    _set_dropdown_property(menu)
    overlay = _ensure_overlay(menu)
    overlay.sync(palette)
    menu_signature = tuple(action.text() for action in menu.actions())
    if menu.property(_MENU_SIGNATURE_PROPERTY) == menu_signature:
        return
    menu.setProperty(_MENU_SIGNATURE_PROPERTY, menu_signature)
    menu.adjustSize()


def _reset_dropdown_choice(menu: QMenu) -> None:
    """체크 가능한 항목이 사라진 드롭다운에서 고른 값 표시 속성과 위젯을 걷어냄"""
    if menu.property(MENU_DROPDOWN_PROPERTY) == MENU_DROPDOWN_VALUE:
        menu.setProperty(MENU_DROPDOWN_PROPERTY, None)
        _repolish(menu)
    overlay = menu.findChild(_MenuChoiceOverlay)
    if overlay is not None:
        overlay.hide()
        # - 지연 삭제는 이벤트 루프가 처리할 때 일어나므로, 그 전에 다시 적용하면 findChild가
        #   삭제될 위젯을 찾아 재사용함. 붙이기 전에 부모에서 떼어 다시 찾히지 않게 함
        overlay.setParent(None)
        overlay.deleteLater()


def _set_dropdown_property(menu: QMenu) -> None:
    """고른 값 행 배경을 칠하는 QSS 규칙이 적용되도록 속성을 세움"""
    if menu.property(MENU_DROPDOWN_PROPERTY) == MENU_DROPDOWN_VALUE:
        return
    menu.setProperty(MENU_DROPDOWN_PROPERTY, MENU_DROPDOWN_VALUE)
    _repolish(menu)


def _repolish(widget: QWidget) -> None:
    """바뀐 동적 속성으로 스타일시트를 다시 적용"""
    style = widget.style()
    if style is None:
        return
    style.unpolish(widget)
    style.polish(widget)


def _ensure_overlay(menu: QMenu) -> "_MenuChoiceOverlay":
    """메뉴에 붙은 고른 값 막대 위젯을 반환하고, 없으면 만들어 붙임"""
    overlay = menu.findChild(_MenuChoiceOverlay)
    if overlay is None:
        overlay = _MenuChoiceOverlay(menu)
    overlay.show()
    return overlay


def menu_choice_overlay(menu: QMenu) -> QWidget | None:
    """메뉴의 고른 값 막대를 그리는 겹침 위젯. 없으면 None"""
    return menu.findChild(_MenuChoiceOverlay)


def dropdown_choice_bar_rect(menu: QMenu, action: QAction) -> QRect | None:
    """버튼 드롭다운에서 고른 항목의 왼쪽 막대 자리. 그릴 것이 없으면 None

    - 항목 사각형 왼쪽 안쪽에 두어 행 배경 위에 놓임
    """
    if not action.isCheckable() or not action.isChecked():
        return None
    if action.isSeparator() or isinstance(action, QWidgetAction) or not action.isVisible():
        return None
    geometry = menu.actionGeometry(action)
    if geometry.isEmpty():
        return None
    return choice_bar_rect(geometry)


def _menu_icon_kind(action: QAction, original: QIcon) -> MenuIconKind | None:
    """액션 하나에 그릴 그림 종류를 정하고, 그릴 것이 없으면 None

    - 감싼 결과가 아닌 원본 아이콘으로 판단해, 다시 적용해도 상자 항목이 아이콘 항목으로 바뀌지 않음
    """
    has_icon = not original.isNull()
    if not action.isCheckable():
        return "pad" if has_icon else None
    if has_icon:
        return "icon"
    group = action.actionGroup()
    return "radio" if group is not None and group.isExclusive() else "box"


def _restore_original_icon(action: QAction) -> None:
    """이 모듈이 감쌌던 아이콘을 원본으로 되돌려 왼쪽 아이콘으로 그대로 쓰게 함"""
    applied_key = action.property(_APPLIED_KEY_PROPERTY)
    if isinstance(applied_key, int) and action.icon().cacheKey() == applied_key:
        action.setIcon(_original_icon(action))
    action.setProperty(_ORIGINAL_ICON_PROPERTY, None)
    action.setProperty(_APPLIED_KEY_PROPERTY, None)
    action.setProperty(_APPLIED_SIGNATURE_PROPERTY, None)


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
    """배율별 아이콘 칸 한 장을 그려 반환

    - HiDPI 배율을 먼저 지정해 QIcon.paint가 1배율을 늘리지 않고 해당 배율 픽스맵을 고르게 함
    """
    pixmap = QPixmap(QSize(MENU_ICON_CANVAS_PX * scale, MENU_ICON_CANVAS_PX * scale))
    pixmap.setDevicePixelRatio(float(scale))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if kind in ("box", "radio"):
        _paint_toggle(painter, palette, kind, checked, disabled)
    elif kind == "icon" and checked:
        _paint_highlight_fill(painter, palette, disabled)
        _paint_original_icon(painter, original, disabled, MENU_HIGHLIGHT_ICON_PX)
        _paint_highlight_border(painter, palette, disabled)
    else:
        _paint_original_icon(painter, original, disabled)
    painter.end()
    return pixmap


def _paint_original_icon(
    painter: QPainter,
    original: QIcon,
    disabled: bool,
    art_px: int = MENU_ICON_ART_PX,
) -> None:
    """아이콘 칸 가운데에 원본 아이콘을 그림"""
    if original.isNull():
        return
    inset = (MENU_ICON_CANVAS_PX - art_px) // 2
    rect = QRect(inset, inset, art_px, art_px)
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

    - 체크박스는 모서리를 살짝 둥글린 사각형으로 채우고, 라디오 버튼만 원으로 그림
    - 체크된 체크박스는 앱 일반 QCheckBox와 같이 강조색 채움 + 흰 체크로 대비를 확보
    - 비활성 항목의 해제 상자는 활성보다 배경에 가까운 테두리 토큰을 써서 꺼진 느낌을 냄
    """
    checked_border = palette.text_muted if disabled else palette.accent_blue
    unchecked_border = palette.fg_cell_inactive if disabled else palette.text_muted
    border = checked_border if checked else unchecked_border
    if checked and kind == "box":
        fill: QColor | Qt.BrushStyle = QColor(checked_border)
    elif checked and not disabled:
        fill = QColor(palette.bg_selected)
    else:
        fill = Qt.BrushStyle.NoBrush
    painter.setPen(QPen(QColor(border), 1))
    painter.setBrush(fill)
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
    if kind == "radio":
        color = palette.text_muted if disabled else palette.accent_blue
        center = MENU_ICON_CANVAS_PX / 2
        start = center - MENU_RADIO_DOT_PX / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(
            QRectF(start, start, float(MENU_RADIO_DOT_PX), float(MENU_RADIO_DOT_PX))
        )
        return
    _paint_check(painter, palette.text_on_accent, MENU_BOX_CHECK_PX)


def _paint_check(painter: QPainter, color: str, size_px: int) -> None:
    """아이콘 칸 가운데에 지정 색, 크기의 체크 표시를 그림"""
    inset = (MENU_ICON_CANVAS_PX - size_px) // 2
    get_icon(
        "check", color=color, size=size_px, stroke_width=CHECK_QSS_STROKE_WIDTH
    ).paint(painter, QRect(inset, inset, size_px, size_px))


class _MenuChoiceOverlay(QWidget):
    """메뉴 위에 겹쳐 고른 항목 왼쪽에 막대를 그리는 마우스 통과 위젯

    - Qt 메뉴 항목에는 고른 값 막대 자리가 없어 항목 위에 겹쳐 직접 그림
    - 클릭, hover, 키보드 처리는 메뉴가 그대로 맡도록 마우스를 통과시킴
    - 표시 중 체크가 바뀌면 메뉴가 받는 액션 변경 이벤트로 다시 그림
    """

    def __init__(self, menu: QMenu) -> None:
        super().__init__(menu)
        self._palette: ThemePalette = get_active_palette()
        self.setObjectName("MenuChoiceOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        menu.installEventFilter(self)

    def sync(self, palette: ThemePalette | None = None) -> None:
        """메뉴 크기에 맞춰 자리를 잡고 다시 그림"""
        if palette is not None:
            self._palette = palette
        menu = self.parentWidget()
        if not isinstance(menu, QMenu):
            return
        self.setGeometry(menu.rect())
        self.raise_()
        self.update()

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """메뉴 크기나 항목이 바뀌면 자리를 다시 잡고 막대를 다시 그림"""
        if isinstance(a0, QMenu) and a0 is self.parentWidget() and a1 is not None:
            event_type = a1.type()
            if event_type == QEvent.Type.Resize:
                self.setGeometry(a0.rect())
                self.update()
            elif event_type in (
                QEvent.Type.ActionChanged,
                QEvent.Type.ActionAdded,
                QEvent.Type.ActionRemoved,
            ):
                self.update()
        return super().eventFilter(a0, a1)

    def paintEvent(self, a0: QPaintEvent | None) -> None:
        """고른 항목마다 왼쪽에 세로 막대를 그림"""
        menu = self.parentWidget()
        if not isinstance(menu, QMenu):
            return
        painter = QPainter(self)
        for action in menu.actions():
            rect = dropdown_choice_bar_rect(menu, action)
            if rect is None:
                continue
            paint_choice_bar(painter, menu.actionGeometry(action), self._palette)


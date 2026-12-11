"""메뉴 체크 상태를 아이콘 칸 안에 그리는 동작을 오프스크린 렌더로 검증하는 테스트"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QAction, QActionGroup, QColor, QIcon, QImage, QPixmap
from PyQt6.QtWidgets import QApplication, QMenu, QToolButton

from src.gui.styles.icons import get_icon
from src.gui.styles.menu_indicators import (
    MENU_BOX_CHECK_PX,
    MENU_BOX_RADIUS_PX,
    MENU_HIGHLIGHT_BOX_PX,
    MENU_ICON_ART_PX,
    MENU_ICON_CANVAS_PX,
    MENU_ICON_INSET_PX,
    MENU_ICON_OVERLAY_BADGE_PX,
    MENU_ICON_OVERLAY_CHECK_PX,
    MENU_RADIO_DOT_PX,
    MENU_TOGGLE_CELL_PX,
    MENU_TOGGLE_INSET_PX,
    apply_menu_check_indicators,
)
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE, ThemePalette
from src.gui.styles.stylesheet import build_stylesheet
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])

# - 글자 시작 자리를 재려고 항목 글자만 초록색으로 덮어쓰는 규칙. 체크 강조색 규칙보다
#   선택자가 같거나 더 구체적이어야 체크 행에도 적용됨
_TEXT_PROBE_QSS: str = """
QMenu::item { color: #12B886; }
QMenu::item:checked { color: #12B886; }
QMenu::item:selected { color: #12B886; }
QMenu::item:disabled { color: #12B886; }
"""


def _color_matches(color: str, pixel: QColor, tolerance: int = 40) -> bool:
    """16진수 색과 픽셀 색이 허용 오차 안에서 같은지 판정"""
    target = QColor(color)
    return (
        abs(pixel.red() - target.red()) < tolerance
        and abs(pixel.green() - target.green()) < tolerance
        and abs(pixel.blue() - target.blue()) < tolerance
        and pixel.alpha() > 100
    )


def _is_probe_text(image: QImage, x: int, y: int) -> bool:
    """초록색 글자 픽셀인지 판정"""
    pixel = image.pixelColor(x, y)
    return (
        pixel.green() > 80
        and pixel.green() - pixel.red() > 60
        and pixel.green() - pixel.blue() > 20
    )


def _show(menu: QMenu, qss: str) -> QImage:
    """메뉴를 스타일과 함께 표시하고 화면에 그린 결과를 반환"""
    menu.setStyleSheet(qss)
    menu.adjustSize()
    menu.show()
    _APP.processEvents()
    image = menu.grab().toImage()
    menu.close()
    return image


def _first_text_column(image: QImage, menu: QMenu, action: QAction) -> int:
    """한 행에서 초록색 글자가 처음 나타나는 열을 찾음"""
    rect = menu.actionGeometry(action)
    for x in range(rect.left(), rect.right() + 1):
        for y in range(rect.top() + 3, rect.bottom() - 2):
            if _is_probe_text(image, x, y):
                return x
    return -1


def _icon_column_accent_count(
    image: QImage, menu: QMenu, action: QAction, palette: ThemePalette
) -> int:
    """한 행의 아이콘 칸 안에서 액센트 색 픽셀 수를 셈"""
    rect = menu.actionGeometry(action)
    count = 0
    for x in range(rect.left(), rect.left() + MENU_ICON_CANVAS_PX + 12):
        for y in range(rect.top() + 2, rect.bottom() - 1):
            if _color_matches(palette.accent_blue, image.pixelColor(x, y)):
                count += 1
    return count


def _state_pixmap(action: QAction, checked: bool) -> QPixmap:
    """액션 아이콘에서 체크 또는 해제 상태 그림을 꺼냄"""
    state = QIcon.State.On if checked else QIcon.State.Off
    return action.icon().pixmap(
        QSize(MENU_ICON_CANVAS_PX, MENU_ICON_CANVAS_PX), QIcon.Mode.Normal, state
    )


def _pixmap_matches(pixmap: QPixmap, x: int, y: int, color: str) -> bool:
    """픽스맵의 한 점이 지정 색과 가까운지 판정"""
    return _color_matches(color, pixmap.toImage().pixelColor(x, y))


def _pixmap_accent_count(pixmap: QPixmap, color: str) -> int:
    """픽스맵 전체에서 지정 색 픽셀 수를 셈"""
    image = pixmap.toImage()
    return sum(
        1
        for x in range(image.width())
        for y in range(image.height())
        if _color_matches(color, image.pixelColor(x, y))
    )


def _pixmap_region_matches(
    pixmap: QPixmap, rect: tuple[int, int, int, int], color: str
) -> int:
    """픽스맵의 지정 사각형 안에서 색이 맞는 픽셀 수를 셈"""
    image = pixmap.toImage()
    left, top, width, height = rect
    return sum(
        1
        for x in range(left, left + width)
        for y in range(top, top + height)
        if _color_matches(color, image.pixelColor(x, y))
    )


def _first_accent_column(pixmap: QPixmap, row: int, color: str) -> int:
    """한 행에서 지정 색이 처음 나타나는 열을 찾음"""
    image = pixmap.toImage()
    for x in range(image.width()):
        if _color_matches(color, image.pixelColor(x, row)):
            return x
    return -1


def _last_accent_column(pixmap: QPixmap, row: int, color: str) -> int:
    """한 행에서 지정 색이 마지막으로 나타나는 열을 찾음"""
    image = pixmap.toImage()
    for x in range(image.width() - 1, -1, -1):
        if _color_matches(color, image.pixelColor(x, row)):
            return x
    return -1


def _color_distance(color: str, pixel: QColor) -> int:
    """16진수 색과 픽셀 색의 채널별 차이 합"""
    target = QColor(color)
    return (
        abs(pixel.red() - target.red())
        + abs(pixel.green() - target.green())
        + abs(pixel.blue() - target.blue())
    )


def _first_opaque_column(pixmap: QPixmap, row: int) -> int:
    """한 행에서 처음으로 불투명하게 그려진 열을 찾음"""
    image = pixmap.toImage()
    for x in range(image.width()):
        if image.pixelColor(x, row).alpha() > 200:
            return x
    return -1


def _opaque_bounds(pixmap: QPixmap) -> tuple[int, int, int, int]:
    """픽스맵에서 투명하지 않은 픽셀이 차지하는 (왼쪽, 위, 폭, 높이)"""
    image = pixmap.toImage()
    points = [
        (x, y)
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() > 0
    ]
    left = min(x for x, _ in points)
    top = min(y for _, y in points)
    right = max(x for x, _ in points)
    bottom = max(y for _, y in points)
    return left, top, right - left + 1, bottom - top + 1


def _blank_icon() -> QIcon:
    """그림이 없는 투명 아이콘: 강조 상자나 상자 테두리 자리만 재도록 씀"""
    pixmap = QPixmap(QSize(MENU_ICON_ART_PX, MENU_ICON_ART_PX))
    pixmap.fill(Qt.GlobalColor.transparent)
    return QIcon(pixmap)


def _highlight_border_count(pixmap: QPixmap, palette: ThemePalette) -> int:
    """아이콘 그림 바깥 띠에서 흐린 강조 테두리 픽셀 수를 셈

    - 아이콘 그림 자리를 빼고 세어, 아이콘 획 색이 테두리 색과 비슷한 테마에서도 가려짐을 잼
    """
    image = pixmap.toImage()
    return sum(
        1
        for y in range(MENU_ICON_CANVAS_PX)
        for x in range(MENU_ICON_CANVAS_PX)
        if (
            x < MENU_ICON_INSET_PX
            or x >= MENU_ICON_CANVAS_PX - MENU_ICON_INSET_PX
            or y < MENU_ICON_INSET_PX
            or y >= MENU_ICON_CANVAS_PX - MENU_ICON_INSET_PX
        )
        and _color_matches(palette.text_muted, image.pixelColor(x, y))
    )


def _pixmap_blue_count(pixmap: QPixmap, rect: tuple[int, int, int, int]) -> int:
    """픽스맵의 지정 사각형 안에서 파란 기가 도드라지는 불투명 픽셀 수를 셈

    - 아이콘 위에 얹은 체크 표시는 가장자리가 배경색과 섞여 정확한 액센트 색으로 남지 않음
    """
    image = pixmap.toImage()
    left, top, width, height = rect
    count = 0
    for x in range(left, left + width):
        for y in range(top, top + height):
            pixel = image.pixelColor(x, y)
            if (
                pixel.alpha() > 200
                and pixel.blue() - pixel.red() > 30
                and pixel.blue() - pixel.green() > 20
            ):
                count += 1
    return count


def _badge_card_count(pixmap: QPixmap, palette: ThemePalette) -> int:
    """드롭다운 체크 표시 뒤 원판 자리에서 메뉴 배경색 픽셀 수를 셈"""
    image = pixmap.toImage()
    radius = MENU_ICON_OVERLAY_BADGE_PX // 2
    center = MENU_ICON_CANVAS_PX - radius
    return sum(
        1
        for y in range(MENU_ICON_CANVAS_PX)
        for x in range(MENU_ICON_CANVAS_PX)
        if (x - center) ** 2 + (y - center) ** 2 <= radius * radius
        and _color_matches(palette.bg_card, image.pixelColor(x, y))
    )


class MenuIndicatorRenderTests(GuiTestCase):
    """메뉴 아이콘 칸 그림의 정렬, 상태 구분, 드롭다운 예외를 검증"""

    def test_all_rows_share_the_same_text_start(self) -> None:
        """아이콘, 체크 상자, 일반 행이 섞여도 글자 시작 자리가 같은지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=palette.name):
                menu = QMenu()
                self.addCleanup(menu.close)
                with_icon = QAction("AAAAAAAA", menu)
                with_icon.setCheckable(True)
                with_icon.setChecked(True)
                with_icon.setIcon(get_icon("encode-clapper", palette=palette, size=14))
                menu.addAction(with_icon)
                with_icon_off = QAction("BBBBBBBB", menu)
                with_icon_off.setCheckable(True)
                with_icon_off.setIcon(get_icon("encode-clapper", palette=palette, size=14))
                menu.addAction(with_icon_off)
                box_on = QAction("CCCCCCCC", menu)
                box_on.setCheckable(True)
                box_on.setChecked(True)
                menu.addAction(box_on)
                box_off = QAction("DDDDDDDD", menu)
                box_off.setCheckable(True)
                menu.addAction(box_off)
                plain = QAction("EEEEEEEE", menu)
                menu.addAction(plain)
                plain_icon = QAction("FFFFFFFF", menu)
                plain_icon.setIcon(get_icon("copy", palette=palette, size=14))
                menu.addAction(plain_icon)

                apply_menu_check_indicators(menu, palette)
                image = _show(menu, build_stylesheet(palette) + _TEXT_PROBE_QSS)

                starts = {
                    action.text(): _first_text_column(image, menu, action)
                    for action in menu.actions()
                }
                values = set(starts.values())
                self.assertEqual(len(values), 1, starts)
                start = values.pop()
                self.assertGreater(start, MENU_ICON_CANVAS_PX, starts)
                self.assertLessEqual(start, MENU_ICON_CANVAS_PX + 20, starts)

    def test_checked_and_unchecked_render_differently_with_and_without_icon(self) -> None:
        """아이콘 유무와 관계없이 체크 행이 해제 행보다 액센트 픽셀을 많이 그리는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            for with_icon in (False, True):
                with self.subTest(theme=palette.name, with_icon=with_icon):
                    menu = QMenu()
                    self.addCleanup(menu.close)
                    on = QAction("체크", menu)
                    on.setCheckable(True)
                    on.setChecked(True)
                    off = QAction("해제", menu)
                    off.setCheckable(True)
                    if with_icon:
                        icon = get_icon("encode-clapper", palette=palette, size=14)
                        on.setIcon(icon)
                        off.setIcon(icon)
                    menu.addAction(on)
                    menu.addAction(off)

                    apply_menu_check_indicators(menu, palette)
                    image = _show(menu, build_stylesheet(palette))
                    on_count = _icon_column_accent_count(image, menu, on, palette)
                    off_count = _icon_column_accent_count(image, menu, off, palette)
                    self.assertEqual(off_count, 0)
                    self.assertGreaterEqual(on_count, 5)

    def test_on_off_without_icon_draws_checkbox_and_exclusive_draws_radio(self) -> None:
        """아이콘 없는 항목이 켜고 끄기는 상자, 배타 그룹은 라디오로 그려지는지 검증"""
        palette = DARK_PALETTE
        menu = QMenu()
        self.addCleanup(menu.close)
        group = QActionGroup(menu)
        group.setExclusive(True)
        radio_on = QAction("라디오 체크", menu)
        radio_on.setCheckable(True)
        radio_on.setChecked(True)
        group.addAction(radio_on)
        menu.addAction(radio_on)
        box_on = QAction("상자 체크", menu)
        box_on.setCheckable(True)
        box_on.setChecked(True)
        menu.addAction(box_on)

        apply_menu_check_indicators(menu, palette)
        radio = _state_pixmap(radio_on, True)
        box = _state_pixmap(box_on, True)
        # - 상자의 둥근 모서리는 대각선 자리에 테두리가 있고, 원은 그 자리를 비움
        self.assertTrue(_pixmap_matches(box, MENU_TOGGLE_INSET_PX, MENU_TOGGLE_INSET_PX + 2, palette.accent_blue))
        self.assertFalse(_pixmap_matches(radio, MENU_TOGGLE_INSET_PX, MENU_TOGGLE_INSET_PX + 2, palette.accent_blue))
        # - 체크한 라디오는 가운데 채운 점이 있음
        self.assertTrue(_pixmap_matches(radio, 10, 10, palette.accent_blue))

    def test_checkbox_and_radio_fill_the_toggle_cell(self) -> None:
        """체크 상자와 라디오 버튼이 아이콘 그림보다 큰 16px 칸을 채워 그려지는지 검증

        - 글자 시작 자리를 지키려고 아이콘 칸 폭은 그대로 두고 토글 칸만 키움
        - 체크 표시와 가운데 점도 토글 칸 안에 들어가는 크기여야 함
        """
        self.assertEqual(MENU_ICON_CANVAS_PX, 20)
        self.assertEqual(MENU_TOGGLE_CELL_PX, 16)
        self.assertGreater(MENU_TOGGLE_CELL_PX, MENU_ICON_ART_PX)
        self.assertGreaterEqual(MENU_TOGGLE_INSET_PX, 1)
        self.assertLessEqual(
            MENU_BOX_CHECK_PX + 2 * MENU_TOGGLE_INSET_PX, MENU_ICON_CANVAS_PX
        )
        expected = (
            MENU_TOGGLE_INSET_PX,
            MENU_TOGGLE_INSET_PX,
            MENU_TOGGLE_CELL_PX,
            MENU_TOGGLE_CELL_PX,
        )
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=palette.name):
                menu = QMenu()
                self.addCleanup(menu.close)
                group = QActionGroup(menu)
                group.setExclusive(True)
                radio = QAction("라디오", menu)
                radio.setCheckable(True)
                group.addAction(radio)
                menu.addAction(radio)
                box = QAction("상자", menu)
                box.setCheckable(True)
                menu.addAction(box)

                apply_menu_check_indicators(menu, palette)
                for action in (box, radio):
                    for checked in (False, True):
                        with self.subTest(action=action.text(), checked=checked):
                            self.assertEqual(
                                _state_pixmap(action, checked).size(),
                                QSize(MENU_ICON_CANVAS_PX, MENU_ICON_CANVAS_PX),
                            )
                            self.assertEqual(
                                _opaque_bounds(_state_pixmap(action, checked)), expected
                            )
                # - 가운데 점은 7px 남짓으로 그려짐
                row = MENU_ICON_CANVAS_PX // 2
                radio_image = _state_pixmap(radio, True).toImage()
                dot = sum(
                    1
                    for x in range(MENU_ICON_CANVAS_PX)
                    if _color_matches(
                        palette.accent_blue, radio_image.pixelColor(x, row), tolerance=20
                    )
                )
                self.assertGreaterEqual(dot, MENU_RADIO_DOT_PX - 1)
                self.assertLessEqual(dot, MENU_RADIO_DOT_PX + 1)

    def test_checkbox_corners_are_rounded_at_two_px(self) -> None:
        """체크 상자가 해제, 체크, 비활성 상태 모두에서 모서리가 2px 둥근지 검증

        - 둥글기 때문에 모서리 끝은 테두리가 비고, 가장자리를 따라 2px 들어간 자리부터 테두리가 칠해짐
        - 라디오 버튼은 원이라 모서리 자리가 비어 있어 상자와 구분됨
        """
        self.assertEqual(MENU_BOX_RADIUS_PX, 2)
        inset = MENU_TOGGLE_INSET_PX
        far = MENU_ICON_CANVAS_PX - 1 - MENU_TOGGLE_INSET_PX
        corners = ((inset, inset), (inset, far), (far, inset), (far, far))
        edges = (
            (inset + MENU_BOX_RADIUS_PX, inset),
            (inset, inset + MENU_BOX_RADIUS_PX),
            (far - MENU_BOX_RADIUS_PX, far),
            (far, far - MENU_BOX_RADIUS_PX),
        )
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            for checked in (False, True):
                for disabled in (False, True):
                    with self.subTest(
                        theme=palette.name, checked=checked, disabled=disabled
                    ):
                        menu = QMenu()
                        self.addCleanup(menu.close)
                        box = QAction("상자", menu)
                        box.setCheckable(True)
                        box.setChecked(checked)
                        box.setEnabled(not disabled)
                        menu.addAction(box)

                        apply_menu_check_indicators(menu, palette)
                        pixmap = box.icon().pixmap(
                            QSize(MENU_ICON_CANVAS_PX, MENU_ICON_CANVAS_PX),
                            QIcon.Mode.Disabled if disabled else QIcon.Mode.Normal,
                            QIcon.State.On if checked else QIcon.State.Off,
                        )
                        if checked:
                            border = (
                                palette.text_muted if disabled else palette.accent_blue
                            )
                        else:
                            border = (
                                palette.fg_cell_inactive
                                if disabled
                                else palette.text_muted
                            )
                        for x, y in corners:
                            self.assertFalse(
                                _pixmap_matches(pixmap, x, y, border), (x, y)
                            )
                        for x, y in edges:
                            self.assertTrue(
                                _pixmap_matches(pixmap, x, y, border), (x, y)
                            )

    def test_radio_keeps_round_corners(self) -> None:
        """라디오 버튼은 상자와 달리 모서리 자리를 비워 원으로 남는지 검증"""
        palette = DARK_PALETTE
        menu = QMenu()
        self.addCleanup(menu.close)
        group = QActionGroup(menu)
        group.setExclusive(True)
        radio = QAction("라디오", menu)
        radio.setCheckable(True)
        radio.setChecked(True)
        group.addAction(radio)
        menu.addAction(radio)

        apply_menu_check_indicators(menu, palette)
        pixmap = _state_pixmap(radio, True)
        inset = MENU_TOGGLE_INSET_PX
        self.assertFalse(_pixmap_matches(pixmap, inset, inset, palette.accent_blue))
        self.assertTrue(
            _pixmap_matches(
                pixmap,
                MENU_ICON_CANVAS_PX // 2,
                inset,
                palette.accent_blue,
            )
        )

    def test_button_dropdown_draws_plain_check_mark_without_box(self) -> None:
        """버튼 드롭다운의 체크 항목이 상자나 라디오 없이 체크 표시만 쓰는지 검증"""
        palette = DARK_PALETTE
        button = QToolButton()
        self.addCleanup(button.deleteLater)
        menu = QMenu(button)
        self.addCleanup(menu.close)
        button.setMenu(menu)
        on = QAction("체크", menu)
        on.setCheckable(True)
        on.setChecked(True)
        off = QAction("해제", menu)
        off.setCheckable(True)
        menu.addAction(on)
        menu.addAction(off)

        apply_menu_check_indicators(menu, palette)
        on_pixmap = _state_pixmap(on, True)
        # - 상자나 라디오 테두리는 모서리 자리에 있지만, 체크 표시는 가운데 획만 씀
        self.assertFalse(_pixmap_matches(on_pixmap, 4, 4, palette.accent_blue))
        self.assertGreater(_pixmap_accent_count(on_pixmap, palette.accent_blue), 10)
        self.assertEqual(
            _pixmap_accent_count(_state_pixmap(off, False), palette.accent_blue), 0
        )

    def test_highlight_box_surrounds_icon_art(self) -> None:
        """강조 상자 테두리가 아이콘 그림과 겹치지 않게 그 바깥에 그려지는지 검증"""
        palette = DARK_PALETTE
        menu = QMenu()
        self.addCleanup(menu.close)
        icon_action = QAction("아이콘", menu)
        icon_action.setCheckable(True)
        icon_action.setChecked(True)
        icon_action.setIcon(_blank_icon())
        menu.addAction(icon_action)
        box_action = QAction("상자", menu)
        box_action.setCheckable(True)
        box_action.setChecked(True)
        menu.addAction(box_action)

        apply_menu_check_indicators(menu, palette)
        highlight = _state_pixmap(icon_action, True)
        box = _state_pixmap(box_action, True)
        mid = MENU_ICON_CANVAS_PX // 2
        left = _first_accent_column(highlight, mid, palette.accent_blue)
        # - 체크 상자는 토글 칸 왼쪽 열에, 강조 상자는 아이콘 칸 전체를 감싸 그려
        #   아이콘 획이 테두리를 지우지 못하게 함
        self.assertEqual(
            _first_accent_column(box, mid, palette.accent_blue), MENU_TOGGLE_INSET_PX
        )
        self.assertEqual(left, MENU_ICON_CANVAS_PX - MENU_HIGHLIGHT_BOX_PX)
        # - 네 변 가운데에 테두리가 있고 칸 모서리는 비어 있음
        for x, y in (
            (left, mid),
            (MENU_ICON_CANVAS_PX - 1 - left, mid),
            (mid, left),
            (mid, MENU_ICON_CANVAS_PX - 1 - left),
        ):
            self.assertTrue(
                _pixmap_matches(highlight, x, y, palette.accent_blue), (x, y)
            )
        self.assertFalse(_pixmap_matches(highlight, 0, 0, palette.accent_blue))
        # - 선택 배경은 아이콘 뒤에 깔림
        self.assertTrue(_pixmap_matches(highlight, mid, mid, palette.bg_selected))

    def test_highlight_box_covers_canvas_and_keeps_gap_from_icon_art(self) -> None:
        """강조 상자가 칸 전체를 감싸 테두리가 잘리지 않고 아이콘 그림과 3px 떨어지는지 검증

        - 상자 바깥 경계가 칸 첫 열에 닿아도 테두리 픽셀은 그 안쪽에 남음
        """
        self.assertEqual(MENU_HIGHLIGHT_BOX_PX, MENU_ICON_CANVAS_PX)
        self.assertGreaterEqual(MENU_ICON_INSET_PX, 3)
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=palette.name):
                menu = QMenu()
                self.addCleanup(menu.close)
                action = QAction("아이콘", menu)
                action.setCheckable(True)
                action.setChecked(True)
                action.setIcon(_blank_icon())
                menu.addAction(action)

                apply_menu_check_indicators(menu, palette)
                highlight = _state_pixmap(action, True)
                mid = MENU_ICON_CANVAS_PX // 2
                first = _first_accent_column(highlight, mid, palette.accent_blue)
                last = _last_accent_column(highlight, mid, palette.accent_blue)
                # - 테두리는 칸 첫 열부터 끝 열까지 그려지고 그 밖으로 나가지 않음
                self.assertEqual(first, MENU_ICON_CANVAS_PX - MENU_HIGHLIGHT_BOX_PX)
                self.assertEqual(last, MENU_ICON_CANVAS_PX - 1)
                # - 테두리 픽셀과 아이콘 그림 첫 열 사이가 3px 이상 비어 있음
                for x in range(first + 1, MENU_ICON_INSET_PX):
                    self.assertFalse(
                        _pixmap_matches(highlight, x, mid, palette.accent_blue), x
                    )
                self.assertGreaterEqual(MENU_ICON_INSET_PX - first, 3)

    def test_highlight_border_survives_dense_icon(self) -> None:
        """촘촘한 아이콘 위에도 비활성 강조 테두리가 지워지지 않고 남는지 검증

        - 비활성 체크 표시는 테두리만으로 구분하므로 테두리가 아이콘 획에 가려지면 안 됨
        """
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=palette.name):
                counts: dict[str, int] = {}
                for label, icon in (
                    ("blank", _blank_icon()),
                    ("dense", get_icon("copy", palette=palette, size=14)),
                ):
                    menu = QMenu()
                    self.addCleanup(menu.close)
                    action = QAction(label, menu)
                    action.setCheckable(True)
                    action.setChecked(True)
                    action.setEnabled(False)
                    action.setIcon(icon)
                    menu.addAction(action)
                    apply_menu_check_indicators(menu, palette)
                    counts[label] = _highlight_border_count(
                        action.icon().pixmap(
                            QSize(MENU_ICON_CANVAS_PX, MENU_ICON_CANVAS_PX),
                            QIcon.Mode.Disabled,
                            QIcon.State.On,
                        ),
                        palette,
                    )
                self.assertGreater(counts["blank"], 40)
                self.assertEqual(counts["dense"], counts["blank"])

    def test_dropdown_badge_lays_card_backdrop(self) -> None:
        """드롭다운 체크 표시가 아이콘 획 위가 아니라 메뉴 배경색 원판 위에 그려지는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            for label, icon in (
                ("blank", _blank_icon()),
                ("dense", get_icon("copy", palette=palette, size=14)),
            ):
                with self.subTest(theme=palette.name, icon=label):
                    button = QToolButton()
                    self.addCleanup(button.deleteLater)
                    menu = QMenu(button)
                    self.addCleanup(menu.close)
                    button.setMenu(menu)
                    action = QAction("체크", menu)
                    action.setCheckable(True)
                    action.setChecked(True)
                    action.setIcon(icon)
                    menu.addAction(action)

                    apply_menu_check_indicators(menu, palette)
                    on = _state_pixmap(action, True)
                    self.assertGreater(_badge_card_count(on, palette), 20)
                    if label == "blank":
                        self.assertEqual(_badge_card_count(_state_pixmap(action, False), palette), 0)
                    corner = MENU_ICON_CANVAS_PX - MENU_ICON_OVERLAY_CHECK_PX
                    self.assertGreater(
                        _pixmap_blue_count(
                            on,
                            (
                                corner,
                                corner,
                                MENU_ICON_OVERLAY_CHECK_PX,
                                MENU_ICON_OVERLAY_CHECK_PX,
                            ),
                        ),
                        2,
                    )

    def test_button_dropdown_keeps_icon_of_checked_action(self) -> None:
        """버튼 드롭다운에서 아이콘이 있는 체크 항목이 아이콘을 유지하는지 검증"""
        palette = DARK_PALETTE
        button = QToolButton()
        self.addCleanup(button.deleteLater)
        menu = QMenu(button)
        self.addCleanup(menu.close)
        button.setMenu(menu)
        on = QAction("체크", menu)
        on.setCheckable(True)
        on.setChecked(True)
        on.setIcon(get_icon("encode-clapper", palette=palette, size=14))
        menu.addAction(on)

        apply_menu_check_indicators(menu, palette)
        on_image = _state_pixmap(on, True).toImage()
        off_image = _state_pixmap(on, False).toImage()
        # - 체크 표시는 칸 오른쪽 아래에만 얹히고, 왼쪽 위 아이콘 그림은 그대로 남음
        self.assertEqual(on_image.copy(0, 0, 10, 10), off_image.copy(0, 0, 10, 10))
        corner = MENU_ICON_CANVAS_PX - MENU_ICON_OVERLAY_CHECK_PX
        self.assertGreater(
            _pixmap_blue_count(
                _state_pixmap(on, True),
                (corner, corner, MENU_ICON_OVERLAY_CHECK_PX, MENU_ICON_OVERLAY_CHECK_PX),
            ),
            2,
        )
        # - 체크하지 않은 항목에는 체크 표시가 없음
        self.assertEqual(
            _pixmap_accent_count(_state_pixmap(on, False), palette.accent_blue), 0
        )

    def test_checked_icon_keeps_icon_inside_highlight_box(self) -> None:
        """아이콘이 있는 체크 항목이 아이콘을 유지하면서 강조 상자를 두르는지 검증"""
        palette = LIGHT_PALETTE
        menu = QMenu()
        self.addCleanup(menu.close)
        action = QAction("인코딩 지정", menu)
        action.setCheckable(True)
        action.setIcon(get_icon("encode-clapper", palette=palette, size=14))
        menu.addAction(action)

        apply_menu_check_indicators(menu, palette)
        off = _state_pixmap(action, False)
        on = _state_pixmap(action, True)
        self.assertGreater(
            _pixmap_region_matches(on, (4, 0, 12, 5), palette.accent_blue), 3
        )
        self.assertEqual(
            _pixmap_region_matches(off, (4, 0, 12, 5), palette.accent_blue), 0
        )
        # - 아이콘은 두 상태 모두 칸 가운데에 남음
        self.assertGreater(off.toImage().pixelColor(10, 10).alpha(), 0)
        self.assertGreater(on.toImage().pixelColor(10, 10).alpha(), 0)

    def test_disabled_checked_box_uses_muted_border(self) -> None:
        """비활성 체크 상자가 액센트 대신 흐린 테두리로 그려지는지 검증"""
        palette = LIGHT_PALETTE
        menu = QMenu()
        self.addCleanup(menu.close)
        action = QAction("표시할 열", menu)
        action.setCheckable(True)
        action.setChecked(True)
        action.setEnabled(False)
        menu.addAction(action)

        apply_menu_check_indicators(menu, palette)
        disabled = action.icon().pixmap(
            QSize(MENU_ICON_CANVAS_PX, MENU_ICON_CANVAS_PX),
            QIcon.Mode.Disabled,
            QIcon.State.On,
        )
        self.assertEqual(_pixmap_accent_count(disabled, palette.accent_blue), 0)
        self.assertGreater(_pixmap_accent_count(disabled, palette.text_muted), 10)

    def test_disabled_checked_icon_uses_muted_highlight(self) -> None:
        """비활성으로 체크된 아이콘 항목이 흐린 테두리와 투명 배경으로 그려지는지 검증"""
        palette = DARK_PALETTE
        menu = QMenu()
        self.addCleanup(menu.close)
        enabled = QAction("활성", menu)
        enabled.setCheckable(True)
        enabled.setChecked(True)
        enabled.setIcon(_blank_icon())
        menu.addAction(enabled)
        inactive = QAction("비활성", menu)
        inactive.setCheckable(True)
        inactive.setChecked(True)
        inactive.setIcon(_blank_icon())
        inactive.setEnabled(False)
        menu.addAction(inactive)

        apply_menu_check_indicators(menu, palette)
        enabled_on = _state_pixmap(enabled, True)
        disabled_on = inactive.icon().pixmap(
            QSize(MENU_ICON_CANVAS_PX, MENU_ICON_CANVAS_PX),
            QIcon.Mode.Disabled,
            QIcon.State.On,
        )
        self.assertGreater(_pixmap_accent_count(enabled_on, palette.accent_blue), 5)
        self.assertGreater(_pixmap_accent_count(enabled_on, palette.bg_selected), 5)
        self.assertEqual(_pixmap_accent_count(disabled_on, palette.accent_blue), 0)
        self.assertEqual(_pixmap_accent_count(disabled_on, palette.bg_selected), 0)
        self.assertGreater(_pixmap_accent_count(disabled_on, palette.text_muted), 5)

    def test_enable_toggle_keeps_pixmaps(self) -> None:
        """활성 여부가 바뀌어도 픽스맵을 다시 그리지 않고 이미 담긴 그림을 쓰는지 검증

        - 비활성 그림은 QIcon.Mode.Disabled 픽스맵이 담당하므로 서명에 활성 여부가 필요 없음
        """
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=palette.name):
                menu = QMenu()
                self.addCleanup(menu.close)
                action = QAction("인코딩 지정", menu)
                action.setCheckable(True)
                action.setChecked(True)
                action.setEnabled(False)
                action.setIcon(get_icon("encode-clapper", palette=palette, size=14))
                menu.addAction(action)

                apply_menu_check_indicators(menu, palette)
                key = action.icon().cacheKey()
                disabled_on = action.icon().pixmap(
                    QSize(MENU_ICON_CANVAS_PX, MENU_ICON_CANVAS_PX),
                    QIcon.Mode.Disabled,
                    QIcon.State.On,
                )
                self.assertEqual(_pixmap_accent_count(disabled_on, palette.accent_blue), 0)
                self.assertGreater(_pixmap_accent_count(disabled_on, palette.text_muted), 5)

                action.setEnabled(True)
                apply_menu_check_indicators(menu, palette)
                self.assertEqual(action.icon().cacheKey(), key)
                self.assertGreater(
                    _pixmap_accent_count(_state_pixmap(action, True), palette.accent_blue),
                    5,
                )

    def test_disabled_row_renders_muted_indicator_on_screen(self) -> None:
        """비활성 항목이 화면에서도 흐린 강조 상자로 그려지는지 검증"""
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            with self.subTest(theme=palette.name):
                menu = QMenu()
                self.addCleanup(menu.close)
                enabled = QAction("활성", menu)
                enabled.setCheckable(True)
                enabled.setChecked(True)
                enabled.setIcon(get_icon("copy", palette=palette, size=14))
                menu.addAction(enabled)
                inactive = QAction("비활성", menu)
                inactive.setCheckable(True)
                inactive.setChecked(True)
                inactive.setEnabled(False)
                inactive.setIcon(get_icon("copy", palette=palette, size=14))
                menu.addAction(inactive)

                apply_menu_check_indicators(menu, palette)
                image = _show(menu, build_stylesheet(palette))
                self.assertEqual(
                    _icon_column_accent_count(image, menu, inactive, palette), 0
                )
                self.assertGreater(
                    _icon_column_accent_count(image, menu, enabled, palette), 5
                )

    def test_disabled_unchecked_box_border_is_weaker_than_enabled(self) -> None:
        """비활성 해제 상자 테두리가 활성보다 배경에 가까운 토큰으로 그려지는지 검증"""
        palette = DARK_PALETTE
        menu = QMenu()
        self.addCleanup(menu.close)
        enabled = QAction("활성", menu)
        enabled.setCheckable(True)
        menu.addAction(enabled)
        inactive = QAction("비활성", menu)
        inactive.setCheckable(True)
        inactive.setEnabled(False)
        menu.addAction(inactive)

        apply_menu_check_indicators(menu, palette)
        enabled_off = _state_pixmap(enabled, False)
        disabled_off = inactive.icon().pixmap(
            QSize(MENU_ICON_CANVAS_PX, MENU_ICON_CANVAS_PX),
            QIcon.Mode.Disabled,
            QIcon.State.Off,
        )
        row = MENU_ICON_CANVAS_PX // 2
        enabled_pixel = enabled_off.toImage().pixelColor(
            _first_opaque_column(enabled_off, row), row
        )
        disabled_pixel = disabled_off.toImage().pixelColor(
            _first_opaque_column(disabled_off, row), row
        )
        self.assertLess(
            _color_distance(palette.text_muted, enabled_pixel),
            _color_distance(palette.fg_cell_inactive, enabled_pixel),
        )
        self.assertLess(
            _color_distance(palette.fg_cell_inactive, disabled_pixel),
            _color_distance(palette.text_muted, disabled_pixel),
        )

    def test_apply_twice_keeps_canvas_and_reuses_replaced_icon(self) -> None:
        """두 번 적용해도 칸이 커지지 않고, 앱이 바꾼 아이콘을 새 원본으로 받는지 검증"""
        palette = DARK_PALETTE
        menu = QMenu()
        self.addCleanup(menu.close)
        action = QAction("인코딩 지정", menu)
        action.setCheckable(True)
        action.setIcon(get_icon("encode-clapper", palette=palette, size=14))
        menu.addAction(action)

        apply_menu_check_indicators(menu, palette)
        apply_menu_check_indicators(menu, palette)
        expected_sizes = {
            QSize(MENU_ICON_CANVAS_PX, MENU_ICON_CANVAS_PX),
            QSize(MENU_ICON_CANVAS_PX * 2, MENU_ICON_CANVAS_PX * 2),
        }
        self.assertEqual(set(action.icon().availableSizes()), expected_sizes)
        before = _state_pixmap(action, False).toImage()

        replacement = get_icon("copy", palette=palette, size=14)
        action.setIcon(replacement)
        apply_menu_check_indicators(menu, palette)
        self.assertEqual(set(action.icon().availableSizes()), expected_sizes)
        self.assertNotEqual(_state_pixmap(action, False).toImage(), before)

    def test_reapply_skips_unchanged_and_redraws_on_theme_or_icon_change(self) -> None:
        """바뀐 것이 없으면 다시 그리지 않고, 테마나 원본 아이콘이 바뀌면 다시 그리는지 검증"""
        menu = QMenu()
        self.addCleanup(menu.close)
        action = QAction("인코딩 지정", menu)
        action.setCheckable(True)
        action.setChecked(True)
        action.setIcon(get_icon("encode-clapper", palette=DARK_PALETTE, size=14))
        menu.addAction(action)

        apply_menu_check_indicators(menu, DARK_PALETTE)
        applied_key = action.icon().cacheKey()
        dark_on = _state_pixmap(action, True).toImage()
        apply_menu_check_indicators(menu, DARK_PALETTE)
        self.assertEqual(action.icon().cacheKey(), applied_key)

        apply_menu_check_indicators(menu, LIGHT_PALETTE)
        self.assertNotEqual(action.icon().cacheKey(), applied_key)
        self.assertNotEqual(_state_pixmap(action, True).toImage(), dark_on)

        light_key = action.icon().cacheKey()
        light_on = _state_pixmap(action, True).toImage()
        action.setIcon(get_icon("copy", palette=LIGHT_PALETTE, size=14))
        apply_menu_check_indicators(menu, LIGHT_PALETTE)
        self.assertNotEqual(action.icon().cacheKey(), light_key)
        self.assertNotEqual(_state_pixmap(action, True).toImage(), light_on)

    def test_reapply_keeps_box_for_action_without_icon(self) -> None:
        """아이콘 없는 체크 항목을 다시 적용해도 상자 그림이 그대로인지 검증"""
        menu = QMenu()
        self.addCleanup(menu.close)
        action = QAction("표시할 열", menu)
        action.setCheckable(True)
        action.setChecked(True)
        menu.addAction(action)

        apply_menu_check_indicators(menu, DARK_PALETTE)
        box_key = action.icon().cacheKey()
        apply_menu_check_indicators(menu, DARK_PALETTE)
        self.assertEqual(action.icon().cacheKey(), box_key)

    def test_menu_without_checkable_actions_keeps_icons(self) -> None:
        """체크 가능한 항목이 없는 메뉴는 아이콘을 바꾸지 않는지 검증"""
        palette = DARK_PALETTE
        menu = QMenu()
        self.addCleanup(menu.close)
        plain = QAction("일반", menu)
        menu.addAction(plain)
        with_icon = QAction("아이콘", menu)
        original = get_icon("folder", palette=palette, size=14)
        with_icon.setIcon(original)
        menu.addAction(with_icon)

        apply_menu_check_indicators(menu, palette)
        self.assertTrue(plain.icon().isNull())
        self.assertEqual(with_icon.icon().cacheKey(), original.cacheKey())


if __name__ == "__main__":
    unittest.main()

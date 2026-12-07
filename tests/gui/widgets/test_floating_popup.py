"""공용 부동 팝업 기반 검증: 창 플래그, 카드 구성, 화면 안 보정, 표시 중 이벤트 처리, 숨김 정리"""

import os
import unittest
from typing import cast
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent, QShowEvent
from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QScrollArea, QVBoxLayout, QWidget

from src.gui.widgets import floating_popup as module
from src.gui.widgets.analyze_mode_popup import FRAME_MODE, AnalyzeModePopup
from src.gui.widgets.floating_popup import (
    FLOATING_POPUP_SCREEN_MARGIN,
    FloatingPopupFrame,
    inherit_stays_on_top,
)
from tests._gui_helpers import GuiTestCase, activate_and_focus, wait_until

_APP = QApplication.instance() or QApplication([])
# - QApplication.instance()의 스텁 반환형은 QCoreApplication이라 화면, 포커스 조회는 앱 인스턴스로 받음
_APP_GUI = cast("QApplication", _APP)


def _screen_bounds() -> QRect:
    """테스트가 도는 화면의 가용 영역. 클램핑 기대값을 이 영역으로 계산"""
    screen = _APP_GUI.primaryScreen()
    assert screen is not None
    return screen.availableGeometry()
_WINDOW_FLAGS = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint


class InheritStaysOnTopTests(unittest.TestCase):
    """부모 창의 항상 맨 위 플래그를 팝업 플래그에 이어받는지 검증"""

    def test_without_a_parent_the_flags_are_unchanged(self) -> None:
        self.assertEqual(inherit_stays_on_top(None, _WINDOW_FLAGS), _WINDOW_FLAGS)

    def test_parent_always_on_top_is_inherited(self) -> None:
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        parent.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        flags = inherit_stays_on_top(parent, _WINDOW_FLAGS)
        self.assertTrue(flags & Qt.WindowType.WindowStaysOnTopHint)

    def test_parent_without_always_on_top_keeps_the_flags(self) -> None:
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        self.assertEqual(inherit_stays_on_top(parent, _WINDOW_FLAGS), _WINDOW_FLAGS)


class _TrackingPopup(FloatingPopupFrame):
    """숨김 훅 호출을 기록하는 팝업"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.hidden_count: int = 0

    def _on_hidden(self) -> None:
        self.hidden_count += 1


class _GrowingPopup(FloatingPopupFrame):
    """첫 표시 전에는 크기 힌트가 작았다가 표시 뒤 커지는 줄바꿈 라벨을 담은 팝업"""

    _LONG_TEXT = (
        "표시 뒤 폴리시가 끝나면 줄바꿈 라벨의 높이가 늘어나는 상황을 흉내 내는 긴 문구입니다. "
        "두 줄 이상으로 접혀 팝업 높이가 커집니다."
    )

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        card, body = self._build_card("GrowingCard", 6)
        self.label = _ShowDependentLabel("짧은 문구", card)
        self.label.setWordWrap(True)
        self.label.setFixedWidth(180)
        body.addWidget(self.label)


class _PostedLayoutPopup(FloatingPopupFrame):
    """표시 직후 이벤트 루프로 넘어가는 레이아웃 요청으로 크기 힌트가 커지는 팝업"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        card, body = self._build_card("PostedCard", 6)
        self.label = QLabel("짧은 문구", card)
        self.label.setWordWrap(False)
        body.addWidget(self.label)

    def showEvent(self, a0: QShowEvent | None) -> None:
        super().showEvent(a0)
        self.label.setText("표시 직후 예약된 레이아웃 요청으로 폭이 넓어지는 아주 긴 한 줄 문구입니다 " * 2)


class _ShowDependentLabel(QLabel):
    """표시 전에는 늘어난 높이를 힌트에 넣지 않는 라벨. 표시 뒤 힌트가 커짐"""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._expanded: bool = False

    def showEvent(self, a0: QShowEvent | None) -> None:
        """첫 표시 뒤 긴 문구로 바꾸고 크기 힌트를 다시 계산하게 함"""
        if not self._expanded:
            self._expanded = True
            self.setText(_GrowingPopup._LONG_TEXT)
            self.updateGeometry()
        super().showEvent(a0)


class FloatingPopupFrameTests(GuiTestCase):
    """부동 팝업의 구성, 표시 위치 보정, 이벤트 필터 처리를 검증"""

    def setUp(self) -> None:
        self.host = QWidget()
        self.host.resize(500, 400)
        self.host.show()
        self.addCleanup(self.host.deleteLater)
        self.popup = FloatingPopupFrame(self.host)
        self.popup.resize(120, 80)
        self.addCleanup(self.popup.deleteLater)
        _APP.processEvents()

    def _show(self) -> None:
        self.popup.show()
        _APP.processEvents()

    def _mouse_press(self, global_pos: QPoint) -> QMouseEvent:
        return QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(1, 1),
            QPointF(global_pos),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )

    def test_constructor_uses_a_frameless_translucent_tool_window(self) -> None:
        flags = self.popup.windowFlags()
        self.assertTrue(flags & Qt.WindowType.Tool)
        self.assertTrue(flags & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(flags & Qt.WindowType.NoDropShadowWindowHint)
        self.assertTrue(self.popup.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))

    def test_build_card_applies_object_name_padding_and_styled_background(self) -> None:
        card, body = self.popup._build_card("TestCard", 7)
        self.assertEqual(card.objectName(), "TestCard")
        self.assertTrue(card.testAttribute(Qt.WidgetAttribute.WA_StyledBackground))
        margins = body.contentsMargins()
        self.assertEqual(
            (margins.left(), margins.top(), margins.right(), margins.bottom()), (7, 7, 7, 7)
        )

    def test_set_toggle_rect_stores_a_copy(self) -> None:
        rect = QRect(QPoint(10, 20), QSize(30, 40))
        self.popup.set_toggle_rect(rect)
        rect.moveTo(0, 0)
        self.assertEqual(self.popup._toggle_rect_global, QRect(QPoint(10, 20), QSize(30, 40)))

    def test_clamped_at_requested_point_is_used_when_inside(self) -> None:
        avail = _screen_bounds()
        target = QPoint(avail.left() + 20, avail.top() + 20)
        self.popup.show_clamped_at(target)
        self.assertEqual(self.popup.mapToGlobal(QPoint(0, 0)), target)
        screen = mock.Mock()
        screen.availableGeometry.return_value = _screen_bounds()
        avail = _screen_bounds()
        with (
            mock.patch.object(module.QApplication, "screenAt", return_value=None),
            mock.patch.object(module.QApplication, "primaryScreen", return_value=screen),
            mock.patch.object(self.popup, "adjustSize"),
        ):
            self.popup.show_clamped_at(QPoint(avail.right() - 10, avail.bottom() - 10))
        bottom_right = self.popup.mapToGlobal(self.popup.rect().bottomRight())
        self.assertEqual(bottom_right.x(), avail.right() - FLOATING_POPUP_SCREEN_MARGIN)
        self.assertEqual(bottom_right.y(), avail.bottom() - FLOATING_POPUP_SCREEN_MARGIN)
        self.popup.hide()
        with (
            mock.patch.object(module.QApplication, "screenAt", return_value=None),
            mock.patch.object(module.QApplication, "primaryScreen", return_value=screen),
            mock.patch.object(self.popup, "adjustSize"),
        ):
            self.popup.show_clamped_at(QPoint(avail.left() - 50, avail.top() - 50))
        self.assertEqual(
            self.popup.mapToGlobal(QPoint(0, 0)),
            QPoint(
                avail.left() + FLOATING_POPUP_SCREEN_MARGIN,
                avail.top() + FLOATING_POPUP_SCREEN_MARGIN,
            ),
        )

    def test_show_clamped_at_fits_the_size_hint_of_a_freshly_built_popup(self) -> None:
        """새로 만든 팝업을 한 번만 열어도 표시 뒤 크기가 크기 힌트와 같음(첫 열림 잘림 방지) 검증"""
        popup = _GrowingPopup(self.host)
        self.addCleanup(popup.deleteLater)
        popup.show_clamped_at(QPoint(20, 20))
        try:
            self.assertTrue(popup.isVisible())
            self.assertEqual(popup.size(), popup.sizeHint())
        finally:
            popup.close()

    def test_show_clamped_at_delivers_posted_layout_requests_before_the_second_fit(self) -> None:
        """표시 직후 예약된 레이아웃 요청을 두 번째 크기 맞춤 전에 처리하는지 검증(실제 화면 첫 열림 폭 어긋남 방지)"""
        popup = _PostedLayoutPopup(self.host)
        self.addCleanup(popup.deleteLater)
        calls: list[str] = []
        real_fit = popup._fit_and_place
        with (
            mock.patch.object(popup, "_fit_and_place", side_effect=lambda pos: (calls.append("fit"), real_fit(pos))),
            mock.patch.object(
                module.QApplication,
                "sendPostedEvents",
                side_effect=lambda receiver, event_type: calls.append(f"posted:{event_type}"),
            ),
        ):
            popup.show_clamped_at(QPoint(20, 20))
        try:
            self.assertEqual(calls, ["fit", f"posted:{int(QEvent.Type.LayoutRequest)}", "fit"])
        finally:
            popup.close()

    def test_first_open_analyze_popup_matches_its_size_hint(self) -> None:
        """앱 시작 뒤 처음 연 분석 모드 팝업도 표시 직후 크기 힌트와 같음을 검증"""
        popup = AnalyzeModePopup(self.host)
        self.addCleanup(popup.deleteLater)
        popup.set_estimates(
            {"fast": "12개, 약 4초", "full": "12개, 약 40초", "frame": "8개, 약 1분"}
        )
        popup.set_current_mode(FRAME_MODE)
        popup.show_clamped_at(QPoint(20, 20))
        try:
            self.assertTrue(popup.isVisible())
            self.assertEqual(popup.size(), popup.sizeHint())
        finally:
            popup.close()

    def test_show_installs_the_app_filter_and_hide_removes_it(self) -> None:
        self._show()
        self.assertTrue(self.popup._app_filter_installed)
        self.popup.hide()
        _APP.processEvents()
        self.assertFalse(self.popup._app_filter_installed)

    def test_hide_calls_the_on_hidden_hook(self) -> None:
        popup = _TrackingPopup(self.host)
        self.addCleanup(popup.deleteLater)
        popup.show()
        _APP.processEvents()
        popup.hide()
        _APP.processEvents()
        self.assertEqual(popup.hidden_count, 1)

    def test_has_active_child_popup_only_counts_descendants(self) -> None:
        child = QWidget(self.popup)
        self.addCleanup(child.deleteLater)
        other = QWidget()
        self.addCleanup(other.deleteLater)
        with mock.patch.object(module.QApplication, "activePopupWidget", return_value=child):
            self.assertTrue(self.popup._has_active_child_popup())
        with mock.patch.object(module.QApplication, "activePopupWidget", return_value=other):
            self.assertFalse(self.popup._has_active_child_popup())
        with mock.patch.object(module.QApplication, "activePopupWidget", return_value=None):
            self.assertFalse(self.popup._has_active_child_popup())

    def test_event_filter_ignores_missing_events_and_hidden_popups(self) -> None:
        self.assertFalse(self.popup.eventFilter(None, None))
        self.assertFalse(self.popup.eventFilter(self.host, QEvent(QEvent.Type.KeyPress)))

    def test_application_deactivate_closes_without_consuming(self) -> None:
        self._show()
        self.assertFalse(
            self.popup.eventFilter(self.host, QEvent(QEvent.Type.ApplicationDeactivate))
        )
        self.assertFalse(self.popup.isVisible())

    def test_escape_closes_when_no_child_popup_is_active(self) -> None:
        self._show()
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        self.assertTrue(self.popup.eventFilter(self.host, event))
        self.assertFalse(self.popup.isVisible())

    def test_escape_is_ignored_while_a_child_popup_is_active(self) -> None:
        self._show()
        child = QWidget(self.popup)
        self.addCleanup(child.deleteLater)
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        with mock.patch.object(module.QApplication, "activePopupWidget", return_value=child):
            self.assertFalse(self.popup.eventFilter(self.host, event))
        self.assertTrue(self.popup.isVisible())

    def test_other_keys_and_events_are_not_consumed(self) -> None:
        self._show()
        key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier)
        self.assertFalse(self.popup.eventFilter(self.host, key))
        self.assertFalse(self.popup.eventFilter(self.host, QEvent(QEvent.Type.HoverMove)))
        self.assertTrue(self.popup.isVisible())

    def test_press_inside_the_popup_is_not_consumed(self) -> None:
        self._show()
        event = self._mouse_press(self.popup.mapToGlobal(self.popup.rect().center()))
        self.assertFalse(self.popup.eventFilter(self.host, event))
        self.assertTrue(self.popup.isVisible())

    def test_press_on_a_descendant_widget_is_not_consumed(self) -> None:
        self._show()
        child = QWidget(self.popup)
        self.addCleanup(child.deleteLater)
        with mock.patch.object(module.QApplication, "widgetAt", return_value=child):
            self.assertFalse(
                self.popup.eventFilter(self.host, self._mouse_press(QPoint(4000, 4000)))
            )
        self.assertTrue(self.popup.isVisible())

    def test_press_on_an_active_child_popup_is_not_consumed(self) -> None:
        self._show()
        child = QWidget(self.popup)
        self.addCleanup(child.deleteLater)
        with mock.patch.object(module.QApplication, "activePopupWidget", return_value=child):
            self.assertFalse(
                self.popup.eventFilter(self.host, self._mouse_press(QPoint(4000, 4000)))
            )
        self.assertTrue(self.popup.isVisible())

    def test_child_popup_window_counts_as_own_widget(self) -> None:
        """별도 최상위 창으로 뜬 자식 팝업도 이 팝업의 위젯으로 판정하는지 검증

        - QComboBox 목록처럼 Popup 창으로 뜨는 자식은 `isAncestorOf`가 False라 바깥 클릭으로 오인됨
        """
        self._show()
        child_window = QWidget(self.popup, Qt.WindowType.Popup)
        self.addCleanup(child_window.deleteLater)
        self.assertTrue(child_window.isWindow())
        self.assertFalse(self.popup.isAncestorOf(child_window))
        self.assertTrue(self.popup._is_own_widget(child_window))
        with mock.patch.object(module.QApplication, "activePopupWidget", return_value=child_window):
            self.assertFalse(
                self.popup.eventFilter(self.host, self._mouse_press(QPoint(4000, 4000)))
            )
        self.assertTrue(self.popup.isVisible())

    def test_combo_popup_click_does_not_close_the_popover(self) -> None:
        """팝오버 안 콤보 목록 창을 누르면 팝오버가 닫히지 않는지 검증(품질값 열 유/무 선택)

        - 실제 QComboBox 목록은 별도 창으로 뜨므로 활성 팝업과 클릭 지점 위젯 판정 모두 부모 사슬로 찾아야 함
        """
        combo = QComboBox(self.popup)
        combo.addItems(["기본", "측정된 항목만"])
        self._show()
        combo.showPopup()
        try:
            view = combo.view()
            self.assertIsNotNone(view)
            assert view is not None
            self.assertTrue(view.isVisible())
            self.assertTrue(self.popup._has_active_child_popup())
            with mock.patch.object(module.QApplication, "widgetAt", return_value=view):
                self.assertFalse(
                    self.popup.eventFilter(self.host, self._mouse_press(QPoint(4000, 4000)))
                )
            self.assertTrue(self.popup.isVisible())
        finally:
            combo.hidePopup()

    def test_press_on_the_toggle_rect_closes_and_is_consumed(self) -> None:
        self._show()
        self.popup.set_toggle_rect(QRect(QPoint(100, 100), QSize(40, 20)))
        with mock.patch.object(module.QApplication, "widgetAt", return_value=None):
            consumed = self.popup.eventFilter(self.host, self._mouse_press(QPoint(110, 110)))
        self.assertTrue(consumed)
        self.assertFalse(self.popup.isVisible())

    def test_press_outside_closes_without_consuming(self) -> None:
        self._show()
        with mock.patch.object(module.QApplication, "widgetAt", return_value=None):
            consumed = self.popup.eventFilter(self.host, self._mouse_press(QPoint(4000, 4000)))
        self.assertFalse(consumed)
        self.assertFalse(self.popup.isVisible())


class _HeightTrackingPopup(FloatingPopupFrame):
    """높이 경계를 받을 때 남기는 팝업"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.height_limits: list[int] = []

    def _fit_height(self, height_limit: int) -> None:
        self.height_limits.append(height_limit)
        self.resize(self.width(), height_limit)


class _ScrollablePopup(FloatingPopupFrame):
    """경계보다 내용이 길어 스크롤로 줄어드는 팝업"""

    _SCROLL_MIN_HEIGHT: int = 48
    _SCROLL_ROW_COUNT: int = 30

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        card, body = self._build_card("ScrollCard", 6)
        self.scroll_area = QScrollArea(card)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setMinimumHeight(self._SCROLL_MIN_HEIGHT)
        rows = QWidget(self.scroll_area)
        rows_layout = QVBoxLayout(rows)
        for index in range(self._SCROLL_ROW_COUNT):
            rows_layout.addWidget(QLabel(f"줄 {index}", rows))
        rows_layout.addStretch(1)
        self.scroll_area.setWidget(rows)
        body.addWidget(self.scroll_area)


class AnchoredFollowingTests(GuiTestCase):
    """앵커 추적: 호스트 창 이동, 크기 변경 시 표시, 내용, 포커스 유지, 경계 맞춤, 정리 검증"""

    def setUp(self) -> None:
        self.host = QWidget()
        self.host.setGeometry(100, 100, 500, 400)
        self.host.show()
        self.addCleanup(self.host.deleteLater)
        self.popup = FloatingPopupFrame(self.host)
        self.popup.resize(120, 80)
        self.addCleanup(self.popup.deleteLater)
        _APP.processEvents()

    def _point(self) -> QPoint:
        return self.host.mapToGlobal(QPoint(10, self.host.height()))

    def _show_anchored(self) -> None:
        self.popup.show_anchored(self._point)
        _APP.processEvents()

    def test_host_move_and_resize_move_the_popup_to_the_anchor(self) -> None:
        self._show_anchored()
        shown: list[bool] = []
        self.popup.showEvent = lambda _event: shown.append(True)  # type: ignore[method-assign]
        self.host.move(300, 200)

        def follows_the_anchor() -> bool:
            anchor = self.host.mapToGlobal(QPoint(10, self.host.height()))
            return self.popup.mapToGlobal(QPoint(0, 0)) == QPoint(
                anchor.x(), anchor.y() - self.popup.height()
            )

        # - 호스트 이동은 이벤트 루프를 거쳐 팝업에 전달되므로 좌표가 맞을 때까지 기다림
        self.assertTrue(wait_until(follows_the_anchor))
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(shown, [])
        self.host.resize(600, 300)

        def x_follows_the_anchor() -> bool:
            anchor = self.host.mapToGlobal(QPoint(10, self.host.height()))
            return self.popup.mapToGlobal(QPoint(0, 0)).x() == anchor.x()

        self.assertTrue(wait_until(x_follows_the_anchor))
        self.assertTrue(self.popup.isVisible())

    def test_reposition_keeps_content_and_focus(self) -> None:
        field = QLabel("입력 중", self.popup)
        self.addCleanup(field.deleteLater)
        self._show_anchored()
        field.setFocus()
        self.assertTrue(activate_and_focus(field))
        self.host.move(200, 150)
        _APP.processEvents()
        self.assertEqual(field.text(), "입력 중")
        self.assertIs(_APP_GUI.focusWidget(), field)
        self.assertTrue(self.popup.reposition_to_anchor())

    def test_reposition_without_anchor_or_with_dead_anchor(self) -> None:
        self.assertFalse(self.popup.reposition_to_anchor())
        self._show_anchored()
        self.popup.release_anchor()
        self.assertFalse(self.popup.reposition_to_anchor())
        self.popup._anchor_provider = lambda: None
        self.assertFalse(self.popup.reposition_to_anchor())
        self.assertFalse(self.popup.isVisible())

    def test_show_anchored_without_a_point_closes_and_releases(self) -> None:
        self._show_anchored()
        self.popup._host_window = self.host
        self.popup.show_anchored(lambda: None)
        self.assertFalse(self.popup.isVisible())
        self.assertIsNone(self.popup._anchor_provider)
        self.assertIsNone(self.popup._host_window)

    def test_hide_releases_the_anchor(self) -> None:
        self._show_anchored()
        self.popup.hide()
        _APP.processEvents()
        self.assertIsNone(self.popup._anchor_provider)
        self.assertIsNone(self.popup._host_window)
        self.host.move(400, 300)
        _APP.processEvents()

    def test_hide_keeps_the_anchor_released(self) -> None:
        host = QWidget()
        host.setGeometry(100, 100, 400, 300)
        popup = FloatingPopupFrame(host)
        popup.show_anchored(lambda: QPoint(10, 10))
        popup.hide()

    def test_many_popups_keep_the_app_alive(self) -> None:
        """팝업을 여러 개 만들고 숨겨도 앱 이벤트 필터 정리가 안전한지 검증"""
        host = QWidget()
        host.setGeometry(100, 100, 400, 300)
        points = [QPoint(10, 10) + QPoint(variant, variant) for variant in range(3)]
        for point in points:
            popup = FloatingPopupFrame(host)
            popup.show_anchored(lambda bound=point: bound)
            popup.hide()
            del popup

    def test_app_filter_is_installed_once_and_removed_on_hide(self) -> None:
        """앱 이벤트 필터는 표시 중에만 설치되어 있고 숨기면 풀리는지 검증

        - 앱 이벤트 필터는 findChildren으로 열거되지 않으므로 설치 플래그로 확인
        """
        self._show_anchored()
        self.assertTrue(self.popup._app_filter_installed)
        self.popup.hide()
        self.assertFalse(self.popup._app_filter_installed)
        self.popup.show_anchored(self._point)
        self.assertTrue(self.popup._app_filter_installed)

    def test_unparented_popup_has_no_host_window(self) -> None:
        popup = FloatingPopupFrame()
        self.addCleanup(popup.deleteLater)
        self.assertIsNone(popup._resolve_host_window())
        popup.close()

    def test_popup_stays_inside_the_host_window_client_area(self) -> None:
        self.host.setGeometry(300, 100, 400, 300)
        _APP.processEvents()
        self.popup.show_anchored(lambda: self.host.mapToGlobal(QPoint(250, 0)))
        _APP.processEvents()
        x = self.popup.mapToGlobal(QPoint(0, 0)).x() - self.host.mapToGlobal(QPoint(0, 0)).x()
        self.assertEqual(x, 250)
        self.host.resize(200, 150)
        _APP.processEvents()
        x = self.popup.mapToGlobal(QPoint(0, 0)).x() - self.host.mapToGlobal(QPoint(0, 0)).x()
        self.assertEqual(x, 80)

    def test_screen_clamp_uses_the_available_screen_without_a_host_window(self) -> None:
        avail = _screen_bounds()
        popup = FloatingPopupFrame()
        self.addCleanup(popup.deleteLater)
        popup.resize(120, 80)
        popup.show_clamped_at(QPoint(10_000, 10_000))
        try:
            # - 표시 직후에는 창 프레임이 확정되기 전이므로 화면 안으로 보정된 상태가 될 때까지 기다림
            def clamped_inside() -> bool:
                x = popup.mapToGlobal(QPoint(0, 0)).x()
                return (
                    avail.contains(popup.mapToGlobal(popup.rect().center()))
                    and x + popup.width() <= avail.right()
                    and x > avail.left()
                )

            self.assertTrue(wait_until(clamped_inside))
            x = popup.mapToGlobal(QPoint(0, 0)).x()
            self.assertTrue(avail.contains(popup.mapToGlobal(popup.rect().center())))
            self.assertLessEqual(x + popup.width(), avail.right())
            self.assertGreater(x, avail.left())
        finally:
            popup.close()

    def test_host_shrink_clamps_the_popup_height_and_keeps_it_inside(self) -> None:
        """호스트 창을 낮추면 팝업을 경계 높이로 줄여 창 안에 두는지 검증

        - 크기를 맞춘 뒤 다시 `adjustSize`를 부르면 늘어난 높이가 되살아나 창 밖으로 나감
        - 호스트 크기 변경은 이벤트 루프를 거쳐 팝업에 닿으므로 높이가 줄 때까지 기다림
        """
        self.host.setGeometry(100, 100, 900, 420)
        _APP.processEvents()
        popup = _ScrollablePopup(self.host)
        self.addCleanup(popup.deleteLater)
        popup.show_anchored(lambda: self.host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        try:
            self.assertEqual(self._outside_host(popup), 0)
            open_height = popup.height()
            self.host.resize(900, 300)
            self.assertTrue(
                wait_until(lambda: popup.height() <= 300 and self._outside_host(popup) == 0)
            )
            self.assertLessEqual(popup.height(), 300)
            self.assertEqual(self._outside_host(popup), 0)
            self.host.resize(900, 200)
            self.assertTrue(
                wait_until(lambda: popup.height() < open_height and self._outside_host(popup) == 0)
            )
            self.assertLess(popup.height(), open_height)
            self.assertEqual(self._outside_host(popup), 0)
        finally:
            popup.close()

    def test_bounds_rect_intersects_the_screen_with_the_host_window(self) -> None:
        """경계는 화면 가용 영역과 앵커 창 안쪽의 교차이며, 화면 밖 창에서는 창 안쪽을 그대로 씀"""
        self.host.setGeometry(100, 100, 900, 420)
        _APP.processEvents()
        popup = _ScrollablePopup(self.host)
        self.addCleanup(popup.deleteLater)
        popup.show_anchored(lambda: self.host.mapToGlobal(QPoint(20, 60)))
        _APP.processEvents()
        try:
            avail = _screen_bounds()
            screen_rect = avail.adjusted(
                FLOATING_POPUP_SCREEN_MARGIN,
                FLOATING_POPUP_SCREEN_MARGIN,
                -FLOATING_POPUP_SCREEN_MARGIN,
                -FLOATING_POPUP_SCREEN_MARGIN,
            )
            window = popup._window_rect()
            self.assertTrue(window.isValid())
            self.assertEqual(popup._bounds_rect(avail), window.intersected(screen_rect))

            self.host.move(avail.right() + 100, avail.top())
            _APP.processEvents()
            self.assertEqual(popup._bounds_rect(avail), popup._window_rect())
            self.assertEqual(popup._bounds_rect(None), popup._window_rect())
        finally:
            popup.close()

    def _outside_host(self, popup: FloatingPopupFrame) -> int:
        """팝업이 호스트 창 안쪽 아래 끝을 넘은 픽셀 수. 넘지 않으면 0"""
        bottom = popup.mapToGlobal(QPoint(0, popup.height() - 1)).y()
        host_bottom = self.host.mapToGlobal(QPoint(0, self.host.height() - 1)).y()
        return max(0, bottom - host_bottom)

    def test_short_host_window_reports_a_height_limit(self) -> None:
        popup = _HeightTrackingPopup(self.host)
        self.addCleanup(popup.deleteLater)
        self.host.setGeometry(200, 200, 500, 400)
        _APP.processEvents()
        popup.show_anchored(lambda: self.host.mapToGlobal(QPoint(10, 0)))
        self.host.move(200, 200)
        popup.resize(120, 400)
        self.host.resize(500, 200)
        _APP.processEvents()
        try:
            self.assertTrue(popup.height_limits)
            limit = popup.height_limits[-1]
            host_height = self.host.height()
            self.assertLessEqual(limit, host_height)
            self.assertGreaterEqual(limit, host_height - 10)
        finally:
            popup.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)

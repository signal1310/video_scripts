"""마우스 그랩 없이 앵커 옆에 띄우는 팝업의 공통 기반 모듈"""

from collections.abc import Callable

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt
from PyQt6.QtGui import QHideEvent, QKeyEvent, QMouseEvent, QShowEvent
from PyQt6.QtWidgets import QApplication, QFrame, QVBoxLayout, QWidget

FLOATING_POPUP_SCREEN_MARGIN: int = 4
AnchorPointProvider = Callable[[], QPoint | None]


def is_widget_alive(widget: QWidget | None) -> bool:
    """위젯의 C++ 객체가 아직 살아 있는지

    - 지연 삭제가 예약된 위젯을 만지면 RuntimeError가 되므로 앵커 추적 전에 거름
    """
    return widget is not None and not sip.isdeleted(widget)


def _window_id(widget: QWidget) -> int:
    """위젯이 속한 최상위 창의 식별자. 창이 아직 화면에 없으면 0

    - 창은 처음 나타날 때 네이티브 창을 새로 만들 수 있어 위젯 객체 대신 지금 창 식별자로 같은 창을 판별함
    """
    window = widget.window()
    handle = window.windowHandle() if window is not None else None
    return 0 if handle is None else int(handle.winId())


def _inset(rect: QRect, margin: int) -> QRect:
    """사각형을 네 변에서 안쪽으로 줄임"""
    return rect.adjusted(margin, margin, -margin, -margin)


def _place_inside(bounds: QRect | None, pos: QPoint, size: QSize) -> QPoint:
    """사각형 안으로 보정한 좌상단 좌표

    - 화면 가용 영역(`bounds`)이 있으면 그 안으로 보정하고, 없으면 지금 창의 로컬 좌표를 그대로 씀
      (최상위 팝업 창은 setGeometry로 부모 로컬 좌표를 받음)
    """
    if bounds is None:
        return pos
    x = min(pos.x(), bounds.right() - size.width() + 1)
    y = min(pos.y(), bounds.bottom() - size.height() + 1)
    return QPoint(max(bounds.left(), x), max(bounds.top(), y))


def inherit_stays_on_top(parent: QWidget | None, flags: Qt.WindowType) -> Qt.WindowType:
    """부모 창이 항상 맨 위 창이면 겹쳐 뜨는 팝업도 항상 맨 위로 두는 플래그 반환"""
    if parent is not None and parent.windowFlags() & Qt.WindowType.WindowStaysOnTopHint:
        return flags | Qt.WindowType.WindowStaysOnTopHint
    return flags


class FloatingPopupFrame(QFrame):
    """외부 클릭, Esc, 앱 비활성화 시 닫히는 Tool 창 팝업의 공통 기반

    - QMenu.exec과 달리 마우스를 그랩하지 않아 배경 위젯의 호버와 클릭이 막히지 않음
    - 표시 중에만 앱 이벤트 필터를 설치하고 숨김 시 해제
    - 토글 영역 클릭은 닫기만 하고 해당 클릭을 소비해 같은 앵커가 바로 다시 열리지 않게 함
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            inherit_stays_on_top(
                parent,
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.NoDropShadowWindowHint,
            ),
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._app_filter_installed = False
        self._toggle_rect_global = QRect()
        self._anchor_provider: AnchorPointProvider | None = None
        self._host_window: QWidget | None = None

    def _build_card(self, object_name: str, padding: int) -> tuple[QFrame, QVBoxLayout]:
        """팝업 안쪽에 QSS 배경을 그리는 카드를 만들어 카드와 카드 내용 레이아웃을 반환

        반투명 창에서는 최상위 프레임의 QSS 배경이 그려지지 않으므로 카드를 자식으로 둠
        """
        card = QFrame(self)
        card.setObjectName(object_name)
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(card)
        body = QVBoxLayout(card)
        body.setContentsMargins(padding, padding, padding, padding)
        return card, body

    def set_toggle_rect(self, rect_global: QRect) -> None:
        """앵커 토글 영역(전역 좌표)을 지정해 해당 영역 클릭을 닫기 전용으로 처리"""
        self._toggle_rect_global = QRect(rect_global)

    def show_anchored(self, anchor_point: AnchorPointProvider) -> None:
        """앵커 좌표 공급자를 붙여 표시하고, 호스트 창 이동, 크기 변경 시 같은 앵커를 따라가게 함

        - 공급자는 열 때뿐 아니라 호스트 창이 움직일 때마다 다시 불려 지금 앵커 좌표를 냄
        - 공급자가 None을 내면 앵커 위젯이 사라진 것이므로 닫기 정책을 그대로 적용
        - 표시 뒤 앵커를 따라가는 이동은 표시, 포커스, 내용을 건드리지 않고 위치만 다시 맞춤
        """
        point = anchor_point()
        if point is None:
            self.release_anchor()
            self.close()
            return
        self._anchor_provider = anchor_point
        self._host_window = self._resolve_host_window()
        self.show_clamped_at(point)

    def release_anchor(self) -> None:
        """앵커 추적을 놓아 이후 호스트 창 이동에 위치를 바꾸지 않게 함"""
        self._anchor_provider = None
        self._host_window = None

    def reposition_to_anchor(self) -> bool:
        """지금 앵커 좌표로 위치만 다시 맞춤. 추적 중이 아니면 False

        - 앵커 위젯이 사라졌으면 닫고 False
        """
        provider = self._anchor_provider
        if provider is None:
            return False
        point = provider()
        if point is None:
            self.release_anchor()
            self.close()
            return False
        self._fit_and_place(point)
        return True

    def _resolve_host_window(self) -> QWidget | None:
        """앵커가 움직이는 기준이 되는 최상위 창. 부모가 없으면 None"""
        parent = self.parentWidget()
        if not is_widget_alive(parent):
            return None
        assert parent is not None
        window = parent.window()
        return window if is_widget_alive(window) else None

    def _resolve_event_host(self, event_target: QObject | None) -> QWidget | None:
        """이동, 크기 변경 이벤트의 대상이 앵커 창이면 그 창을, 아니면 추적 중인 앵커 창 반환

        - 창은 처음 화면에 나타날 때 네이티브 창을 새로 만들 수 있어 객체 동일성 대신 창 식별자로 비교함
        - 표시 전 창을 숨긴 채 크기와 위치를 정한 호스트는 표시 뒤에 그 이동을 보내므로 지금 기준으로 찾음
        - 앵커를 잃은 뒤 들어온 앵커 창 이동은 앵커 추적 없이 위치만 옮길 근거가 없으므로 무시함
        """
        window = self._resolve_host_window()
        same_window = (
            isinstance(event_target, QWidget)
            and window is not None
            and _window_id(event_target) == _window_id(window)
        )
        return window if same_window else self._host_window

    def show_clamped_at(self, pos_global: QPoint) -> None:
        """가용 화면과 앵커 창 안으로 보정한 전역 좌표에 팝업 표시

        - 닫힌 동안 자식 위젯을 숨겨 두었어도 내용 크기로 다시 맞춰 여는 높이가 남지 않게 함
        - 첫 표시에서야 폴리시가 끝나 크기 힌트가 확정되므로, 표시 직후 같은 턴에서 크기와 위치를 다시 맞춤
          (이벤트 루프를 넘기지 않아 잘못된 크기가 보이지 않음)
        - 표시가 예약한 레이아웃 요청은 이벤트 루프를 돌아야 크기 힌트에 반영되므로(실제 화면에서 첫 열림만 좁게 보임),
          다시 맞추기 전에 예약된 레이아웃 요청을 이 자리에서 처리함
        """
        self._fit_and_place(pos_global)
        self.show()
        QApplication.sendPostedEvents(None, int(QEvent.Type.LayoutRequest))
        self._fit_and_place(pos_global)

    def _fit_and_place(self, pos_global: QPoint) -> None:
        """내용 크기로 맞춘 뒤 가용 화면과 앵커 창 안으로 보정한 전역 좌표로 이동

        - 앵커 창이 있으면 화면 가용 영역과 창의 안쪽 영역을 교차한 범위가 최종 경계
        - 경계가 있으면 늘 `_fit_height`로 높이를 경계에 맞춘 뒤 그 높이 그대로 배치함
        - 경계에 맞춘 뒤 `adjustSize`를 다시 부르면 크기 힌트가 늘려 놓은 높이를 되살려
          앵커 창 밖으로 다시 커지므로, 맞춘 뒤에는 레이아웃을 다시 맞추지 않음
        """
        lay = self.layout()
        if lay is not None:
            lay.activate()
        self.adjustSize()
        bounds = self._bounds_for(pos_global)
        if bounds is not None:
            self._fit_height(bounds.height())
        self.setGeometry(
            QRect(_place_inside(bounds, pos_global, self.size()), self.size())
        )

    def _bounds_for(self, pos_global: QPoint) -> QRect | None:
        """지정 좌표가 놓인 화면의 가용 영역과 앵커 창으로 정한 경계"""
        screen = QApplication.screenAt(pos_global) or QApplication.primaryScreen()
        return self._bounds_rect(screen.availableGeometry() if screen is not None else None)

    def _bounds_rect(self, screen_rect: QRect | None) -> QRect | None:
        """팝업을 두어야 하는 전역 사각형. 화면 가용 영역과 앵커 창 안쪽의 교차

        - 앵커 창이 화면 밖으로 나가 교차가 비면 보정 근거가 없으므로 창 안쪽을 그대로 씀
        - 추적 중이 아니면 화면 가용 영역만 쓰고, 화면도 없으면 None(보정 없음)
        """
        window = self._window_rect()
        screen_bounds = (
            None if screen_rect is None else _inset(screen_rect, FLOATING_POPUP_SCREEN_MARGIN)
        )
        if not window.isValid():
            return screen_bounds
        if screen_bounds is None:
            return window
        overlap = window.intersected(screen_bounds)
        return window if overlap.isEmpty() else overlap

    def _window_rect(self) -> QRect:
        """앵커 창의 전역 안쪽 영역. 추적 중이 아니거나 창이 사라졌으면 빈 사각형"""
        window = self._host_window
        if not is_widget_alive(window):
            return QRect()
        assert window is not None
        return QRect(window.mapToGlobal(QPoint(0, 0)), window.rect().size())

    def _fit_height(self, height_limit: int) -> None:
        """경계 높이에 맞춰 내용 높이를 줄일 때 하위 클래스가 재정의하는 훅

        - 기본은 줄일 내용을 모르므로 창 높이만 경계에 맞춤(레이아웃 최소 높이 아래로는 줄지 않음)
        - 배치 뒤에 `adjustSize`를 다시 부르지 않으므로 여기서 줄인 높이가 유지됨
        """
        if self.height() > height_limit:
            self.resize(self.width(), height_limit)

    def _on_hidden(self) -> None:
        """숨김 직후 하위 클래스가 대기 중인 작업을 반영할 때 재정의하는 훅"""

    def _is_own_widget(self, widget: QWidget | None) -> bool:
        """이 팝업에 속한 위젯인지 부모 위젯 사슬로 판정

        - `isAncestorOf`는 같은 창 안의 자식만 인정하므로, QComboBox 목록처럼 별도 최상위 창으로
          뜨는 자식 창이 False가 되어 그 클릭을 바깥 클릭으로 오인함
        """
        current = widget
        while current is not None:
            if current is self:
                return True
            current = current.parentWidget()
        return False

    def _has_active_child_popup(self) -> bool:
        return self._is_own_widget(QApplication.activePopupWidget())

    def _remove_app_event_filter(self) -> None:
        app = QApplication.instance()
        if app is not None and self._app_filter_installed:
            app.removeEventFilter(self)
            self._app_filter_installed = False

    def showEvent(self, a0: QShowEvent | None) -> None:
        """표시 시 마우스 그랩 없이 외부 클릭, Esc, 앱 비활성화를 감지하는 필터 등록"""
        super().showEvent(a0)
        app = QApplication.instance()
        if app is not None and not self._app_filter_installed:
            app.installEventFilter(self)
            self._app_filter_installed = True

    def hideEvent(self, a0: QHideEvent | None) -> None:
        """숨김 시 이벤트 필터를 해제한 뒤 하위 클래스 훅 호출"""
        self._remove_app_event_filter()
        self.release_anchor()
        self._on_hidden()
        super().hideEvent(a0)

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """외부 클릭, Esc, 앱 비활성화 시 팝업을 닫고 토글 영역 클릭은 소비하며 그 외 호버와 클릭은 차단하지 않음"""
        if a1 is None or not self.isVisible():
            return False

        etype = a1.type()
        # - 호스트 창이 움직이거나 크기가 바뀌면 앵커가 따라 움직이므로 위치만 다시 맞춤
        #   (표시 전 크기와 위치를 정한 호스트가 표시 뒤에 보내는 이동은 표시 때 앵커를 잃지 않게 그때 찾음)
        if etype in (QEvent.Type.Move, QEvent.Type.Resize) and a0 is self._resolve_event_host(a0):
            self.reposition_to_anchor()
            return False
        if etype == QEvent.Type.ApplicationDeactivate:
            self.close()
            return False
        if etype == QEvent.Type.KeyPress and isinstance(a1, QKeyEvent):
            if a1.key() == Qt.Key.Key_Escape and not self._has_active_child_popup():
                self.close()
                return True
            return False
        if etype == QEvent.Type.MouseButtonPress and isinstance(a1, QMouseEvent):
            global_pos = a1.globalPosition().toPoint()
            if self.rect().contains(self.mapFromGlobal(global_pos)) or self._has_active_child_popup():
                return False
            if self._is_own_widget(QApplication.widgetAt(global_pos)):
                return False
            self.close()
            return bool(
                self._toggle_rect_global.isValid() and self._toggle_rect_global.contains(global_pos)
            )
        return False

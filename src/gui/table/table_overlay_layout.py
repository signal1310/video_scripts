"""테이블 뷰 위에 얹는 빈 상태 오버레이와 가로 끝 페이드 오버레이의 생성과 위치 동기화 모듈

- 오버레이의 그리기 로직은 각 위젯 모듈에 두고, 여기서는 뷰 크기와 스크롤 상태에 맞춘 배치만 담당
- 뷰포트 이벤트 필터와 스크롤바 연결을 이 객체가 소유해 뷰가 파괴될 때 함께 정리됨
"""

from PyQt6.QtCore import QEvent, QObject, pyqtSignal
from PyQt6.QtWidgets import QAbstractItemView, QWidget

from src.gui.table.table_empty_overlay import TableEmptyOverlay
from src.gui.widgets.edge_fade_overlay import HorizontalEdgeFadeOverlay, sync_edge_overlay_from_scrollbar


class TableOverlays(QObject):
    """뷰의 빈 상태 오버레이와 뷰포트, 헤더 뷰포트의 가로 끝 페이드 오버레이를 묶어 관리"""

    viewport_resized = pyqtSignal()

    def __init__(self, view: QAbstractItemView, header_viewport: QWidget | None) -> None:
        super().__init__(view)
        self._view = view
        self._header_viewport = header_viewport
        vp = view.viewport()
        self.empty: TableEmptyOverlay = TableEmptyOverlay(vp)
        self.vp_fade: HorizontalEdgeFadeOverlay | None = (
            HorizontalEdgeFadeOverlay(vp, lambda p: p.bg_card) if vp is not None else None
        )
        self.header_fade: HorizontalEdgeFadeOverlay | None = (
            HorizontalEdgeFadeOverlay(header_viewport, lambda p: p.header_bg) if header_viewport is not None else None
        )
        if vp is not None:
            vp.installEventFilter(self)
        if header_viewport is not None:
            header_viewport.installEventFilter(self)
        h_bar = view.horizontalScrollBar()
        if h_bar is not None:
            h_bar.valueChanged.connect(self._on_scrollbar_changed)
            h_bar.rangeChanged.connect(self._on_scrollbar_changed)

    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        """뷰포트와 헤더 뷰포트의 이동, 리사이즈, 표시 시 오버레이 배치를 동기화

        - 뷰포트 리사이즈는 이름 열 자동 채움도 다시 계산하도록 신호로 알림
        - 이벤트는 소비하지 않고 항상 기본 처리로 넘김
        """
        if a1 is not None and a1.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
            QEvent.Type.Show,
        ):
            if a0 is self._view.viewport():
                self.sync_geometry()
                if a1.type() == QEvent.Type.Resize:
                    self.viewport_resized.emit()
            elif a0 is self._header_viewport:
                self.sync_geometry()
        return super().eventFilter(a0, a1)

    def _on_scrollbar_changed(self, *_args: int) -> None:
        self.sync_edge_fades()

    def sync_edge_fades(self) -> None:
        """빈 상태 오버레이가 보이는 동안에는 뷰포트 페이드를 끄고, 스크롤바 상태에 맞춰 페이드를 갱신"""
        h_bar = self._view.horizontalScrollBar()
        show_vp_fade = not self.empty.isVisible()
        sync_edge_overlay_from_scrollbar(self.vp_fade, h_bar, enabled=show_vp_fade)
        sync_edge_overlay_from_scrollbar(self.header_fade, h_bar, enabled=True)

    def sync_geometry(self) -> None:
        """빈 상태 오버레이와 페이드 오버레이를 뷰포트 크기에 맞추고 페이드 상태를 갱신"""
        vp = self._view.viewport()
        if vp is not None:
            self.empty.setGeometry(vp.rect())
        for overlay, target_vp in ((self.vp_fade, vp), (self.header_fade, self._header_viewport)):
            if overlay is not None and target_vp is not None:
                overlay.setGeometry(target_vp.rect())
                overlay.raise_()
        self.sync_edge_fades()

    def sync_on_scroll(self) -> None:
        """빈 상태 오버레이가 보이는 동안 스크롤 이동분을 상쇄해 위치를 다시 맞춤"""
        if self.empty.isVisible():
            self.sync_geometry()

    def set_analyze_mode(self, mode: str) -> None:
        """빈 데이터 안내 스플릿 버튼의 스캔 모드를 동기화"""
        self.empty.set_analyze_mode(mode)

    def set_actions_enabled(self, enabled: bool) -> None:
        """빈 상태 오버레이 내 유도 액션 버튼 활성화 여부 설정"""
        self.empty.set_actions_enabled(enabled)

    def update_empty_state(self, total_count: int, visible_count: int) -> None:
        """가시 행 수에 맞춰 빈 데이터 또는 필터 결과 없음 오버레이를 전환"""
        if visible_count > 0:
            self.empty.hide()
            self.sync_edge_fades()
            return
        self.empty.apply_state(total_count)
        self.sync_geometry()
        self.empty.raise_()
        self.empty.show()
        self.sync_edge_fades()


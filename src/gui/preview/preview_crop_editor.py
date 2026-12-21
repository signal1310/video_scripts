"""미리 보기 창의 활성 화면 직접 편집 화면을 묶는 모듈

- 겹침, 편집 도구 모음, 끌기 세션을 한 수명 객체가 소유해 영상 교체와 창 이동 때 함께 갱신
- 끌기, 되돌리기, 메뉴 상태는 기존 `CropEditSession`만 맡고, 표 저장은 창이 넘긴 콜백으로 요청
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtMultimediaWidgets import QVideoWidget
from PyQt6.QtWidgets import QVBoxLayout, QWidget

from src.core.models import ActiveFrame, VideoEvaluation
from src.gui.preview import preview_keys as preview
from src.gui.preview.crop_edit import CROP_EDIT_MARGIN_PX, full_active_frame, kept_label
from src.gui.preview.crop_edit_session import UNDO_DONE_NOTICE, CropEditSession
from src.gui.preview.crop_hud import CropEditHud
from src.gui.preview.crop_overlay import CropOverlay
from src.gui.preview.preview_info_items import PreviewVideoInfo
from src.gui.preview.stage import PreviewStage
from src.gui.preview.video_preview_controls import PlaybackControls

SAVED_MANUAL_FRAME_TEXT: str = "사용자 지정 활성 화면을 저장했습니다. 인코딩할 때 지정한 영역을 잘라냅니다."
RESET_AUTO_NOTICE: str = "자동으로 감지한 활성 화면으로 되돌립니다."
KEEP_FULL_NOTICE: str = "이 영상은 잘라내지 않고 전체 화면을 유지합니다."


@dataclass(frozen=True, slots=True)
class CropEditSources:
    """여백 편집 화면이 현재 영상을 읽는 조회 함수 묶음

    - 창이 값을 매번 사본으로 만들지 않고 한 번 만들어 넘김
    - `is_blocked`는 비교 뷰처럼 편집 대상이 아닌 모드를 창이 알려 주는 자리
    """

    get_info: Callable[[], PreviewVideoInfo | None]
    get_frame_size: Callable[[], tuple[int, int] | None]
    get_path: Callable[[], str]
    is_blocked: Callable[[], bool]


class PreviewCropEditor(QObject):
    """영상 위 여백 편집 겹침, 편집 도구 모음, 끌기 세션을 창 수명 동안 소유"""

    notice_requested = pyqtSignal(str)

    def __init__(
        self,
        window: QWidget,
        stage: PreviewStage,
        video: QVideoWidget,
        controls: PlaybackControls,
        layout: QVBoxLayout,
        sources: CropEditSources,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._video = video
        self._controls = controls
        self._layout = layout
        self._sources = sources
        self.overlay = CropOverlay(window, self.video_area)
        self.hud = CropEditHud(window, self.video_area)
        self.session = CropEditSession(video, window)
        # - 테스트와 후속 설정이 바꿀 수 있는 콜백은 값 객체에서 꺼내 둠
        self._apply_manual_active_frame: Callable[[VideoEvaluation, ActiveFrame | None], None] | None = None
        self._apply_crop_exclusion: Callable[[VideoEvaluation, bool], None] | None = None
        self.crop_enabled_provider: Callable[[], bool] | None = None
        self._enabled: bool = False
        # - 겹침 갱신이 편집 여백을 바꿔 영상 위젯 크기를 다시 바꾸므로, 그 안쪽 사건은 다시 처리하지 않음
        self._syncing_geometry: bool = False
        self.session.preview_changed.connect(self.update_overlay)
        self.session.commit_requested.connect(self._on_commit)
        self.session.undo_requested.connect(self._on_undo)
        self.session.reset_auto_requested.connect(self._on_reset_auto)
        self.session.keep_full_requested.connect(self._on_keep_full)
        controls.crop_preview_toggled.connect(self._on_toggled)
        self.hud.action_buttons.reset_requested.connect(self.session.request_reset_auto)
        self.hud.action_buttons.keep_full_requested.connect(self.session.request_keep_full)
        stage.video_moved.connect(self._on_geometry_committed)

    @property
    def editing(self) -> bool:
        """여백 편집 중인지, 창의 테두리 적중 판정이 이 값을 봄"""
        return self._enabled

    def kept_rect_global(self) -> QRect | None:
        """지금 유지 영역의 화면 전역 사각형, 그릴 것이 없으면 None"""
        return self.session.kept_rect_global()

    def video_area(self) -> QRect:
        """영상 위젯의 지금 화면 전역 영역, 겹침, 도구 모음, 창 테두리 적중 판정이 함께 씀"""
        return self._video_area()

    def set_targets(
        self,
        apply_manual_active_frame: Callable[[VideoEvaluation, ActiveFrame | None], None] | None,
        apply_crop_exclusion: Callable[[VideoEvaluation, bool], None] | None,
        *,
        crop_enabled: Callable[[], bool] | None = None,
    ) -> None:
        """사용자 지정 활성 화면 저장과 잘라내기 제외 전환 대상, 전역 잘라내기 설정 조회를 바꿈"""
        self._apply_manual_active_frame = apply_manual_active_frame
        self._apply_crop_exclusion = apply_crop_exclusion
        self.crop_enabled_provider = crop_enabled

    def sync(self) -> None:
        """여백 미리 보기 버튼 표시와 겹침 상태를 지금 영상과 모드에 맞춤

        - 영상 크기를 모르는 동안에는 버튼을 꺼 둔 채 켤 수 없는 이유를 툴팁으로 알림
        """
        active = self._active_frame()
        unknown_size = (
            self._sources.get_info() is not None
            and not self._sources.is_blocked()
            and active is None
        )
        self._controls.set_crop_available(active is not None, unknown_size=unknown_size)
        # - 대상이 아닌 영상으로 바뀌면 켜 둔 표시도 함께 끔
        self._enabled = active is not None and self._controls.crop_button.isChecked()
        self.update_overlay()

    def update_overlay(self) -> None:
        """겹침에 그릴 배치를 지금 영상과 창 크기로 계산해 넘기고, 그릴 것이 없으면 숨김"""
        active = self._active_frame()
        info = self._sources.get_info()
        if not self._enabled or active is None or not self._window.isVisible() or info is None:
            self._set_editing(False)
            return
        self._set_editing(True)
        provider = self.crop_enabled_provider
        on = provider is None or provider()
        self.session.set_video(
            self._sources.get_path(),
            (info.ev.video.width, info.ev.video.height),
            active,
            crop_enabled=on,
            review_candidate=info.review_candidate,
            manual_applied=info.ev.manual_active_frame_applied,
        )
        self.session.set_enabled(True)
        self.overlay.set_size_label(kept_label(self.session.frame))
        self.hud.set_kept(self.session.frame)
        if self.hud.isVisible():
            self.hud.reposition()
        else:
            self.hud.show_hud()
        hud_rect = QRect(self.hud.mapToGlobal(QPoint(0, 0)), self.hud.size())
        self.overlay.set_crop(self.session.rects(), hud_rect=hud_rect)
        self.hud.raise_()

    def reset(self) -> None:
        """여백 미리 보기를 끄고 버튼 체크와 끌기 상태도 풀어 새로 연 창이나 다른 영상이 꺼진 상태에서 시작하게 함"""
        self._enabled = False
        self._controls.crop_button.setChecked(False)
        self._set_editing(False)

    def hide_views(self) -> None:
        """영상 위에 띄운 겹침과 편집 도구 모음을 내림(편집 상태와 버튼 체크는 그대로)"""
        self.hud.hide()
        self.overlay.set_crop(None)

    def reposition(self) -> None:
        """창이 움직이면 화면 전역 좌표로 놓인 겹침과 도구 모음이 따라가게 함"""
        if self.overlay.isVisible():
            self.overlay.reposition()
        self.hud.reposition()

    def refresh_icons(self) -> None:
        """테마가 바뀌면 도구 모음 아이콘을 새 팔레트로 다시 그림"""
        self.hud.refresh_icons()

    def toggle_preview(self) -> None:
        """여백 미리 보기 단축키: 편집 대상이 아니거나 비교 모드면 아무것도 하지 않음

        - 버튼 토글 한 경로만 써서 아이콘, 겹침, 상태가 함께 바뀌게 함
        - 알림은 키로 바꿨을 때만 띄워, 영상 전환이나 창 닫기로 꺼질 때 토스트가 남지 않게 함
        - 영상 크기를 몰라 켤 수 없는 이유는 버튼 툴팁이 알림
        """
        if self._active_frame() is None:
            return
        button = self._controls.crop_button
        button.toggle()
        self.notice_requested.emit(preview.crop_notice(button.isChecked()))

    def handle_key(self, event: QKeyEvent) -> bool:
        """여백 편집 중 Esc는 끌기 취소, Ctrl+Z는 이 창의 마지막 변경 되돌리기로 처리

        - 끌기 중이 아닌 Esc와 다른 키는 기존 닫기/단축키 동작으로 넘김
        - Esc는 앱 이벤트 필터에서도 먼저 받아 창 닫기로 새지 않게 함
        """
        if not self._enabled:
            return False
        if event.key() == Qt.Key.Key_Escape and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            return self.session.cancel_drag()
        if event.key() == Qt.Key.Key_Z and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            return self.session.undo()
        return False

    def _active_frame(self) -> ActiveFrame | None:
        """지금 영상의 잘라내기 기준 영역, 편집 대상이 아니거나 비교 모드면 None

        - 화질 분석 결과가 없어도 영상 크기를 알면 전체 프레임을 편집 영역으로 씀
        - 표 값 갱신과 버튼 토글이 모두 여기로 옴
        """
        info = self._sources.get_info()
        frame_size = self._sources.get_frame_size()
        if info is None or frame_size is None or self._sources.is_blocked():
            return None
        return info.ev.active_frame or full_active_frame(frame_size)

    def _video_area(self) -> QRect:
        """영상 위젯의 지금 화면 전역 영역, 영상 내용은 이 안에서 영상비로 가운데 배치됨"""
        return QRect(self._video.mapToGlobal(QPoint(0, 0)), self._video.size())

    def _set_editing(self, editing: bool) -> None:
        """편집 중 여부에 맞춰 영상 둘레 여백과 겹침, 편집 도구 모음 표시를 함께 맞춤

        - 여백은 유지 영역 손잡이가 창 테두리 크기 조절 영역에 닿지 않게 영상을 안쪽으로 들임
        - 여백이 이미 같으면 레이아웃을 다시 풀지 않아 끌기 중 매번 재배치하지 않음
        """
        margin = CROP_EDIT_MARGIN_PX if editing else 0
        if self._layout.contentsMargins().left() != margin:
            self._layout.setContentsMargins(margin, margin, margin, margin)
            self._layout.activate()
        if editing:
            return
        self.session.set_enabled(False)
        self.overlay.set_crop(None)
        self.hud.hide()

    def _on_geometry_committed(self) -> None:
        """영상 위젯이 실제로 새 크기로 놓이면 여백 겹침과 편집 도구 모음을 그 자리로 즉시 맞춤

        - 창 크기 변경과 전체 화면 전환은 레이아웃 확정이 늦어 창 사건 시점의 영상 영역이 낡으므로,
          무대가 영상 위젯을 새 영역에 놓는 순간 이 경로로 따라오게 함
        - 갱신 중 편집 여백 변경으로 다시 들어온 사건은 건너뛰어 무한 반복을 막음
        """
        if self._syncing_geometry or not self.overlay.isVisible():
            return
        self._syncing_geometry = True
        try:
            self.update_overlay()
        finally:
            self._syncing_geometry = False

    def _on_toggled(self, enabled: bool) -> None:
        """여백 미리 보기 버튼 상태를 따라 겹침을 켜고 끔"""
        self._enabled = enabled
        self.update_overlay()

    def _current_eval(self) -> VideoEvaluation | None:
        """지금 영상의 평가 결과, 표에 없는 영상이면 None"""
        info = self._sources.get_info()
        return info.ev if info is not None else None

    def _on_commit(self, frame: ActiveFrame) -> None:
        """끌기를 마친 유지 영역을 영상별 직접 지정으로 저장하고 알림"""
        ev = self._current_eval()
        if ev is None or self._apply_manual_active_frame is None:
            return
        self._apply_manual_active_frame(ev, frame)
        self.notice_requested.emit(SAVED_MANUAL_FRAME_TEXT)

    def _on_undo(self, frame: ActiveFrame | None) -> None:
        """창 세션에서 마지막으로 바꾼 값을 다시 저장 요청"""
        ev = self._current_eval()
        if ev is None or self._apply_manual_active_frame is None:
            return
        self._apply_manual_active_frame(ev, frame)
        self.notice_requested.emit(UNDO_DONE_NOTICE)

    def _on_reset_auto(self) -> None:
        """자동 감지로 되돌리고 잘라내기 제외도 해제. 전역 잘라내기 설정이 꺼진 동안이면 대신 설정 안내"""
        ev = self._current_eval()
        provider = self.crop_enabled_provider
        off = provider is not None and not provider()
        if ev is None or self._apply_manual_active_frame is None:
            return
        if self._apply_crop_exclusion is not None:
            self._apply_crop_exclusion(ev, False)
        self._apply_manual_active_frame(ev, None)
        self.notice_requested.emit(
            preview.CROP_SETTING_OFF_NOTICE if off else RESET_AUTO_NOTICE
        )

    def _on_keep_full(self) -> None:
        """이 영상을 자르지 않도록 지정을 지우고 잘라내기 제외를 켬"""
        ev = self._current_eval()
        if ev is None or self._apply_crop_exclusion is None:
            return
        if self._apply_manual_active_frame is not None:
            self._apply_manual_active_frame(ev, None)
        self._apply_crop_exclusion(ev, True)
        self.notice_requested.emit(KEEP_FULL_NOTICE)

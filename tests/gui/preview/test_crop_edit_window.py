"""미리 보기 창의 활성 화면 직접 편집 배선, 되돌리기 단축키, 되돌리기 버튼 검증"""

import os
import tempfile
from collections.abc import Callable
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QToolButton, QWidget

from src.core.config import ClassifierConfig
from src.core.models import ActiveFrame, VideoEvaluation
from src.core.settings.ui_state import UiState
from src.gui.preview import preview_keys as preview
from src.gui.preview.crop_edit import CROP_EDIT_MARGIN_PX
from src.gui.preview.crop_edit_session import CROP_RESET_TIP
from src.gui.preview.crop_resize_guard import HTCLIENT, WM_NCHITTEST
from src.gui.preview.preview_bindings import PreviewPolicy
from src.gui.preview.preview_controller import PreviewPositionMemory
from src.gui.preview.preview_info_items import PreviewVideoInfo
from src.gui.preview.video_preview_window import VideoPreviewWindow
from src.gui.styles.icons import SVG_TEMPLATES, get_icon
from tests._factories import make_eval, make_video
from tests._gui_helpers import (
    GuiTestCase,
    make_playback_environment,
    make_window_presentation,
    release_media_sources,
    release_modifier_keys,
)
from tests.gui.preview.test_crop_resize_guard import _message

_APP = QApplication.instance() or QApplication([])
_DEFAULT_FRAME = ActiveFrame(1920, 800, 0, 140)


def _crop_state() -> UiState:
    """여백 끌기 시험이 따르는 음량, 배속, 핀 값을 기본값 대신 고정값으로 못박음"""
    return UiState(
        preview_volume=80,
        preview_playback_rate=1.0,
        preview_always_on_top=True,
    )


def _window(
    on_manual: list[tuple[VideoEvaluation, ActiveFrame | None]] | None = None,
    on_exclusion: list[tuple[VideoEvaluation, bool]] | None = None,
    crop_enabled: Callable[[], bool] | None = None,
) -> VideoPreviewWindow:
    """직접 지정 저장과 잘라내기 제외 요청을 기록하는 미리 보기 창"""
    state = _crop_state()
    manual = on_manual if on_manual is not None else []
    exclusion = on_exclusion if on_exclusion is not None else []
    return VideoPreviewWindow(
        make_playback_environment(state),
        make_window_presentation(state),
        PreviewPositionMemory(),
        policy=PreviewPolicy(
            apply_manual_active_frame=lambda ev, frame: manual.append((ev, frame)),
            apply_crop_exclusion=lambda ev, excluded: exclusion.append((ev, excluded)),
            crop_enabled_provider=crop_enabled,
        ),
    )


def _info(active_frame: ActiveFrame | None = _DEFAULT_FRAME) -> PreviewVideoInfo:
    ev = make_eval(make_video(), active_frame=active_frame)
    return PreviewVideoInfo(ev, ClassifierConfig(), {}, 1)


def _overlay_info() -> PreviewVideoInfo:
    """화면 여백가 없어 활성 화면이 비어 있는 영상"""
    return _info(active_frame=None)


def _mouse(event_type: QEvent.Type, point: QPoint) -> QMouseEvent:
    button = Qt.MouseButton.LeftButton
    return QMouseEvent(
        event_type,
        QPointF(point),
        QPointF(point),
        button,
        button if event_type != QEvent.Type.MouseMove else Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _drag(video: QWidget, start: QPoint, end: QPoint) -> None:
    """영상 위젯에 누름, 이동, 뗌을 순서대로 보냄"""
    QApplication.sendEvent(video, _mouse(QEvent.Type.MouseButtonPress, start))
    QApplication.sendEvent(video, _mouse(QEvent.Type.MouseMove, end))
    QApplication.sendEvent(video, _mouse(QEvent.Type.MouseButtonRelease, end))



class CropEditWindowTests(GuiTestCase):
    """창이 버튼과 마우스 요청을 컨트롤러 경로로 넘기는지 검증"""

    def setUp(self) -> None:
        self.manual: list[tuple[VideoEvaluation, ActiveFrame | None]] = []
        self.exclusion: list[tuple[VideoEvaluation, bool]] = []
        self.window = _window(self.manual, self.exclusion)
        self.addCleanup(self.window.close)
        self.window.set_video_info(_info())
        self.window.show()
        _APP.processEvents()
        self.window._controls.crop_button.setChecked(True)
        _APP.processEvents()

    def test_dragging_inside_the_overlay_saves_the_new_frame(self) -> None:
        rects = self.window._crop.session.rects()
        assert rects is not None
        center = rects.kept.center()
        _drag(self.window._video, center, QPoint(center.x(), center.y() + 20))
        self.assertEqual(len(self.manual), 1)
        ev, frame = self.manual[0]
        self.assertEqual(ev.video.filename, "clip.mp4")
        assert frame is not None
        self.assertGreater(frame.y, 140)

    def test_dragging_a_handle_resizes_the_frame(self) -> None:
        rects = self.window._crop.session.rects()
        assert rects is not None
        edge = QPoint(rects.kept.left() + rects.kept.width(), rects.kept.center().y())
        _drag(self.window._video, edge, QPoint(edge.x() - 40, edge.y()))
        _, frame = self.manual[0]
        assert frame is not None
        self.assertLess(frame.width, 1920)

    def test_full_frame_target_shows_the_whole_frame_and_saves_the_drag(self) -> None:
        self.manual.clear()
        self.window.set_video_info(_overlay_info())
        _APP.processEvents()
        rects = self.window._crop.session.rects()
        assert rects is not None
        self.assertEqual(rects.kept, rects.content)
        edge = QPoint(rects.content.left() + rects.content.width(), rects.content.center().y())
        _drag(self.window._video, edge, QPoint(edge.x() - 100, edge.y()))
        self.assertEqual(len(self.manual), 1)
        saved = self.manual[0][1]
        assert saved is not None
        self.assertLess(saved.width, 1920)

    def test_b_key_then_drag_saves_a_manual_frame_on_a_video_without_margins(self) -> None:
        """여백이 감지되지 않은 영상에서도 B 키로 편집을 켜고 끌면 지정 값이 저장되는지 검증"""
        self.window._controls.crop_button.setChecked(False)
        _APP.processEvents()
        self.window.set_video_info(_overlay_info())
        _APP.processEvents()
        QApplication.sendEvent(
            self.window,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_B, Qt.KeyboardModifier.NoModifier, ""),
        )
        _APP.processEvents()
        self.assertTrue(self.window._controls.crop_button.isChecked())
        rects = self.window._crop.session.rects()
        assert rects is not None
        self.assertEqual(rects.kept, rects.content)
        edge = QPoint(rects.content.left() + rects.content.width(), rects.content.center().y())
        _drag(self.window._video, edge, QPoint(edge.x() - 100, edge.y()))
        self.assertEqual(len(self.manual), 1)
        saved = self.manual[0][1]
        assert saved is not None
        self.assertEqual(saved.y, 0)
        self.assertLess(saved.width, 1920)

    def test_escape_cancels_a_drag_without_saving(self) -> None:
        rects = self.window._crop.session.rects()
        assert rects is not None
        center = rects.kept.center()
        video = self.window._video
        QApplication.sendEvent(video, _mouse(QEvent.Type.MouseButtonPress, center))
        QApplication.sendEvent(
            video, _mouse(QEvent.Type.MouseMove, QPoint(center.x() + 30, center.y()))
        )
        QApplication.sendEvent(
            self.window,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier, ""),
        )
        QApplication.sendEvent(video, _mouse(QEvent.Type.MouseButtonRelease, center))
        self.assertEqual(self.manual, [])
        self.assertEqual(self.window._crop.session.frame, _DEFAULT_FRAME)
        self.assertTrue(self.window.isVisible())

    def test_disabling_with_b_key_during_a_drag_discards_the_dragged_rectangle(self) -> None:
        """끌기 도중 B 키로 편집을 끄면 시작 값으로 되돌아가고 다시 켜도 저장되지 않은 사각형이 남지 않는지 검증"""
        rects = self.window._crop.session.rects()
        assert rects is not None
        center = rects.kept.center()
        video = self.window._video
        QApplication.sendEvent(video, _mouse(QEvent.Type.MouseButtonPress, center))
        QApplication.sendEvent(
            video, _mouse(QEvent.Type.MouseMove, QPoint(center.x() + 30, center.y() + 20))
        )
        self.assertNotEqual(self.window._crop.session.frame, _DEFAULT_FRAME)
        QApplication.sendEvent(
            self.window,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_B, Qt.KeyboardModifier.NoModifier, ""),
        )
        _APP.processEvents()
        self.assertFalse(self.window._controls.crop_button.isChecked())
        self.assertFalse(self.window._crop.session.is_dragging)
        self.assertEqual(self.window._crop.session.frame, _DEFAULT_FRAME)
        QApplication.sendEvent(video, _mouse(QEvent.Type.MouseButtonRelease, center))
        _APP.processEvents()
        self.assertEqual(self.manual, [])
        QApplication.sendEvent(
            self.window,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_B, Qt.KeyboardModifier.NoModifier, ""),
        )
        _APP.processEvents()
        self.assertTrue(self.window._controls.crop_button.isChecked())
        self.assertEqual(self.window._crop.session.frame, _DEFAULT_FRAME)

    def test_disabling_with_the_button_during_a_drag_discards_the_dragged_rectangle(self) -> None:
        """끌기 도중 여백 버튼으로 편집을 끄면 시작 값으로 되돌아가고 다시 켜도 저장되지 않은 사각형이 남지 않는지 검증"""
        rects = self.window._crop.session.rects()
        assert rects is not None
        center = rects.kept.center()
        video = self.window._video
        QApplication.sendEvent(video, _mouse(QEvent.Type.MouseButtonPress, center))
        QApplication.sendEvent(
            video, _mouse(QEvent.Type.MouseMove, QPoint(center.x() + 30, center.y() + 20))
        )
        self.assertNotEqual(self.window._crop.session.frame, _DEFAULT_FRAME)
        self.window._controls.crop_button.setChecked(False)
        _APP.processEvents()
        self.assertFalse(self.window._crop.session.is_dragging)
        self.assertEqual(self.window._crop.session.frame, _DEFAULT_FRAME)
        QApplication.sendEvent(video, _mouse(QEvent.Type.MouseButtonRelease, center))
        _APP.processEvents()
        self.assertEqual(self.manual, [])
        self.window._controls.crop_button.setChecked(True)
        _APP.processEvents()
        self.assertFalse(self.window._crop.session.is_dragging)
        self.assertEqual(self.window._crop.session.frame, _DEFAULT_FRAME)

    def test_loading_another_video_turns_crop_editing_off(self) -> None:
        """편집 중 다른 영상 경로를 열면 편집과 끌기 상태가 풀리고 새 영상 정보가 와도 다시 켜지지 않는지 검증"""
        with tempfile.TemporaryDirectory() as root:
            first = os.path.join(root, "first.mp4")
            second = os.path.join(root, "second.mp4")
            for path in (first, second):
                with open(path, "wb") as handle:
                    handle.write(b"not a real video")
            window = _window(self.manual, self.exclusion)
            self.addCleanup(window.close)
            self.addCleanup(release_media_sources, window)
            window.load_path(first)
            window.set_video_info(_info())
            window.show()
            _APP.processEvents()
            window._controls.crop_button.setChecked(True)
            _APP.processEvents()
            rects = window._crop.session.rects()
            assert rects is not None
            center = rects.kept.center()
            video = window._video
            QApplication.sendEvent(video, _mouse(QEvent.Type.MouseButtonPress, center))
            QApplication.sendEvent(
                video, _mouse(QEvent.Type.MouseMove, QPoint(center.x() + 30, center.y() + 20))
            )
            self.assertTrue(window._crop.editing)
            self.assertTrue(window._crop.session.is_dragging)
            window.load_path(second)
            QApplication.sendEvent(video, _mouse(QEvent.Type.MouseButtonRelease, center))
            _APP.processEvents()
            self.assertFalse(window._crop.editing)
            self.assertFalse(window._controls.crop_button.isChecked())
            self.assertFalse(window._crop.overlay.isVisible())
            self.assertFalse(window._crop.hud.isVisible())
            self.assertFalse(window._crop.session.is_dragging)
            self.assertEqual(self.manual, [])
            window.set_video_info(_info(active_frame=ActiveFrame(1920, 1080, 0, 0)))
            _APP.processEvents()
            self.assertFalse(window._crop.editing)
            self.assertFalse(window._controls.crop_button.isChecked())
            self.assertFalse(window._crop.overlay.isVisible())
            window.load_path(first)
            window.set_video_info(_info())
            _APP.processEvents()
            self.assertFalse(window._crop.editing)
            self.assertFalse(window._controls.crop_button.isChecked())
            self.assertFalse(window._crop.overlay.isVisible())

    def test_ctrl_z_undoes_the_last_change(self) -> None:
        rects = self.window._crop.session.rects()
        assert rects is not None
        center = rects.kept.center()
        _drag(self.window._video, center, QPoint(center.x(), center.y() + 20))
        self.assertEqual(len(self.manual), 1)
        self.addCleanup(release_modifier_keys)
        QApplication.sendEvent(
            self.window,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier, ""),
        )
        self.assertEqual(len(self.manual), 2)
        self.assertEqual(self.manual[1][1], _DEFAULT_FRAME)

    def test_reset_button_clears_manual_and_exclusion(self) -> None:
        button = self.window.findChild(QToolButton, "PreviewCropResetButton")
        assert button is not None
        button.click()
        self.assertIsNone(self.manual[-1][1])
        self.assertFalse(self.exclusion[-1][1])

    def test_keep_full_button_clears_manual_and_sets_exclusion(self) -> None:
        button = self.window.findChild(QToolButton, "PreviewCropFullButton")
        assert button is not None
        button.click()
        self.assertIsNone(self.manual[-1][1])
        self.assertTrue(self.exclusion[-1][1])

    def test_reset_buttons_are_hidden_until_crop_preview(self) -> None:
        self.window._controls.crop_button.setChecked(False)
        _APP.processEvents()
        button = self.window.findChild(QToolButton, "PreviewCropResetButton")
        assert button is not None
        self.assertFalse(button.isVisible())

    def test_reset_buttons_use_icon_only_accessible_names(self) -> None:
        reset = self.window.findChild(QToolButton, "PreviewCropResetButton")
        full = self.window.findChild(QToolButton, "PreviewCropFullButton")
        assert reset is not None and full is not None
        self.assertEqual(reset.text(), "")
        self.assertEqual(full.text(), "")
        self.assertEqual(reset.accessibleName(), "자동 감지로 되돌리기")
        self.assertEqual(full.accessibleName(), "전체 화면 유지")
        self.assertEqual(reset.toolTip(), "자동으로 감지한 활성 화면으로 되돌립니다.")
        self.assertEqual(full.toolTip(), "이 영상은 잘라내지 않고 전체 화면을 유지합니다.")

    def test_new_crop_icons_exist_and_render(self) -> None:
        for name in ("crop-reset", "crop-full"):
            with self.subTest(name=name):
                self.assertIn(name, SVG_TEMPLATES)
                self.assertFalse(get_icon(name).pixmap(16, 16).isNull())

    def test_no_crop_preview_means_no_mouse_edit(self) -> None:
        self.window._controls.crop_button.setChecked(False)
        _APP.processEvents()
        rects = self.window._crop.session.rects()
        assert rects is not None
        center = rects.kept.center()
        _drag(self.window._video, center, QPoint(center.x() + 20, center.y()))
        self.assertEqual(self.manual, [])

    def test_bottom_bar_keeps_only_the_crop_toggle(self) -> None:
        """하단 바에는 여백 미리 보기 토글만 남고 두 아이콘 버튼은 HUD로 옮겨졌는지 검증"""
        layout = self.window._controls.layout()
        assert layout is not None
        bottom_widgets: list[QWidget] = []
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                bottom_widgets.append(widget)
        reset = self.window.findChild(QToolButton, "PreviewCropResetButton")
        full = self.window.findChild(QToolButton, "PreviewCropFullButton")
        assert reset is not None and full is not None
        self.assertNotIn(reset, bottom_widgets)
        self.assertNotIn(full, bottom_widgets)
        self.assertIn(self.window._controls.crop_button, bottom_widgets)

    def test_reset_auto_then_refreshed_report_shows_the_automatic_frame(self) -> None:
        """직접 지정 뒤 자동 감지로 되돌리면, 재평가로 새 활성 화면이 오면 겹침도 그 값을 따르는지 검증

        - 되돌리기로 지정을 지워 캐시의 자동 감지 영역이 확인 표시를 받아 활성 화면으로 확정됨
        - 표 값이 바뀌었으므로 세션의 변경 표시와 무관하게 새 값을 받아들여야 방금 값을 되살리지 않음
        """
        self.window.set_video_info(_info(active_frame=ActiveFrame(1920, 1080, 0, 0)))
        _APP.processEvents()
        reset = self.window.findChild(QToolButton, "PreviewCropResetButton")
        assert reset is not None
        reset.click()
        _APP.processEvents()
        manual_before = len(self.manual)
        self.assertIsNone(self.manual[-1][1])
        self.window.set_video_info(_info())
        _APP.processEvents()
        self.assertEqual(self.window._crop.session.frame, _DEFAULT_FRAME)
        rects = self.window._crop.session.rects()
        assert rects is not None
        self.assertEqual(len(rects.cuts), 2)
        self.assertEqual(self.window._crop.hud.size_label.text(), "1920 x 800")
        self.assertEqual(len(self.manual), manual_before)

    def test_global_crop_setting_off_keeps_the_automatic_frame_in_the_overlay(self) -> None:
        """설정에서 자동 여백 잘라내기를 끈 동안에는 겹침이 자동 감지 영역 대신 전체 프레임을 그리는지 검증

        - 직접 지정이 없는 영상은 설정을 따르므로 재평가 값과 같은 전체 프레임이 겹침에 그대로 남아야 함
        """
        self.window._controls.crop_button.setChecked(False)
        _APP.processEvents()
        window = _window(self.manual, self.exclusion, crop_enabled=lambda: False)
        self.addCleanup(window.close)
        window.set_video_info(_info())
        window.show()
        _APP.processEvents()
        window._controls.crop_button.setChecked(True)
        _APP.processEvents()
        self.assertEqual(
            window._crop.session.frame, ActiveFrame(1920, 1080, 0, 0)
        )
        rects = window._crop.session.rects()
        assert rects is not None
        self.assertEqual(rects.cuts, ())

    def test_manual_frame_applied_is_drawn_even_when_the_crop_setting_is_off(self) -> None:
        """전역 잘라내기 설정이 꺼져 있어도 사용자 지정이 적용된 영상은 겹침에 그 사각형을 그리는지 검증

        - 설정 끔은 자동 감지 영역만 멈추므로, 인코딩에 실제로 적용된 사용자 지정은 재평가와 창 다시 열기 뒤에도 남아야 함
        """
        window = _window(self.manual, self.exclusion, crop_enabled=lambda: False)
        self.addCleanup(window.close)
        ev = make_eval(
            make_video(), active_frame=_DEFAULT_FRAME, manual_active_frame_applied=True
        )
        info = PreviewVideoInfo(ev, ClassifierConfig(), {}, 1)
        window.set_video_info(info)
        window.show()
        _APP.processEvents()
        window._controls.crop_button.setChecked(True)
        _APP.processEvents()
        self.assertEqual(window._crop.session.frame, _DEFAULT_FRAME)
        rects = window._crop.session.rects()
        assert rects is not None
        self.assertEqual(len(rects.cuts), 2)
        self.assertEqual(window._crop.hud.size_label.text(), "1920 x 800")

        window.set_video_info(info)
        _APP.processEvents()
        self.assertEqual(window._crop.session.frame, _DEFAULT_FRAME)

        window.hide()
        window.show()
        _APP.processEvents()
        self.assertEqual(window._crop.session.frame, _DEFAULT_FRAME)

    def test_reset_auto_notice_reports_the_crop_setting_when_it_is_off(self) -> None:
        """전역 자동 여백 잘라내기 설정이 꺼진 동안 자동 감지로 되돌리면 그 이유를 알리는지 검증"""
        window = _window(self.manual, self.exclusion, crop_enabled=lambda: False)
        self.addCleanup(window.close)
        self.addCleanup(release_media_sources, window)
        window.set_video_info(_info())
        window.show()
        _APP.processEvents()
        window._controls.crop_button.setChecked(True)
        _APP.processEvents()
        with mock.patch.object(window, "show_notice") as notice:
            window._crop.session.request_reset_auto()
            _APP.processEvents()
        notice.assert_called_once_with(
            "자동 감지로 되돌렸습니다. 여백 잘라내기 설정이 꺼져 있어 인코딩할 때 여백을 자르지 않습니다.",
            duration_ms=preview.FEEDBACK_MS,
        )
        self.assertIsNone(self.manual[-1][1])
        self.assertEqual(window._crop.session.frame, ActiveFrame(1920, 1080, 0, 0))

    def test_reset_auto_notice_reports_the_automatic_frame_when_the_setting_is_on(self) -> None:
        """설정이 켜진 동안 자동 감지로 되돌리면 기존 자동 감지 복귀 알림을 그대로 띄우는지 검증"""
        with mock.patch.object(self.window, "show_notice") as notice:
            self.window._crop.session.request_reset_auto()
            _APP.processEvents()
        notice.assert_called_once_with(CROP_RESET_TIP, duration_ms=preview.FEEDBACK_MS)

    def test_hud_appears_only_while_crop_editing(self) -> None:
        """편집을 켜면 영상 위 도구 모음이 뜨고, 끄면 함께 사라지는지 검증"""
        self.assertTrue(self.window._crop.hud.isVisible())
        self.assertEqual(self.window._crop.hud.size_label.text(), "1920 x 800")
        self.window._controls.crop_button.setChecked(False)
        _APP.processEvents()
        self.assertFalse(self.window._crop.hud.isVisible())
        self.window._controls.crop_button.setChecked(True)
        _APP.processEvents()
        self.assertTrue(self.window._crop.hud.isVisible())

    def test_crop_editing_insets_the_video_away_from_the_window_edge(self) -> None:
        """편집 중 영상 위젯이 창 변에서 안쪽으로 들고, 끄면 원래 여백으로 돌아오는지 검증"""
        margins = self.window._normal_layout.contentsMargins()
        self.assertEqual(margins.left(), CROP_EDIT_MARGIN_PX)
        self.assertEqual(margins.top(), CROP_EDIT_MARGIN_PX)
        self.window._controls.crop_button.setChecked(False)
        _APP.processEvents()
        cleared = self.window._normal_layout.contentsMargins()
        self.assertEqual((cleared.left(), cleared.top()), (0, 0))

    def test_full_frame_side_handles_sit_inside_the_video_and_keep_window_size(self) -> None:
        """전체 프레임 유지 영역의 좌우 손잡이를 끌어도 창 크기는 그대로인지 검증

        - 영상 위젯은 이제 영상비로 무대 안에 놓여 위아래 여백이 무대 배경으로 칠해짐
        - 편집 중에는 무대가 창 변에서 안쪽으로 들므로 손잡이가 창 크기 조절 영역에 닿지 않음
        """
        self.manual.clear()
        self.window.set_video_info(_overlay_info())
        _APP.processEvents()
        rects = self.window._crop.session.rects()
        assert rects is not None
        before = self.window.geometry()
        video = self.window._video
        video_left = video.mapTo(self.window, QPoint(0, 0)).x()
        self.assertGreater(video_left, 0)
        self.assertEqual(rects.kept.left(), 0)
        self.assertEqual(rects.kept.width(), video.width())
        left_edge = QPoint(rects.kept.left(), rects.kept.center().y())
        _drag(video, left_edge, QPoint(left_edge.x() + 120, left_edge.y()))
        self.assertEqual(self.window.geometry(), before)
        self.assertEqual(len(self.manual), 1)
        saved = self.manual[0][1]
        assert saved is not None
        self.assertGreater(saved.x, 0)
        self.assertLess(saved.width, 1920)
        right_edge = QPoint(rects.kept.left() + rects.kept.width(), rects.kept.center().y())
        _drag(video, right_edge, QPoint(right_edge.x() - 120, right_edge.y()))
        self.assertEqual(self.window.geometry(), before)
        self.assertEqual(len(self.manual), 2)
        latest = self.manual[1][1]
        assert latest is not None
        self.assertLess(latest.width, 1920)

    def test_kept_rect_global_follows_the_video_widget_position(self) -> None:
        rects = self.window._crop.session.rects()
        assert rects is not None
        kept = self.window._crop.session.kept_rect_global()
        assert kept is not None
        self.assertEqual(kept.size(), rects.kept.size())
        self.assertEqual(kept.topLeft(), self.window._video.mapToGlobal(rects.kept.topLeft()))

    def test_native_hit_test_inside_the_video_is_answered_as_client(self) -> None:
        inside = self.window._crop.video_area().center()
        _buf, pointer = _message(WM_NCHITTEST, inside)
        handled, result = self.window.nativeEvent(b"windows_generic_MSG", pointer)
        self.assertTrue(handled)
        self.assertEqual(int(result), HTCLIENT)

    def test_native_hit_test_is_left_alone_when_not_editing(self) -> None:
        self.window._controls.crop_button.setChecked(False)
        _APP.processEvents()
        inside = self.window._crop.video_area().center()
        _buf, pointer = _message(WM_NCHITTEST, inside)
        handled, _result = self.window.nativeEvent(b"windows_generic_MSG", pointer)
        self.assertFalse(handled)

    def test_targets_set_after_creation_receive_the_drag(self) -> None:
        """창을 만든 뒤 연결한 대상도 끌기 저장과 제외 요청을 받는지 검증"""
        manual: list[tuple[VideoEvaluation, ActiveFrame | None]] = []
        exclusion: list[tuple[VideoEvaluation, bool]] = []
        state = _crop_state()
        window = VideoPreviewWindow(
            make_playback_environment(state),
            make_window_presentation(state),
            PreviewPositionMemory(),
        )
        self.addCleanup(window.close)
        window.set_crop_edit_targets(
            lambda ev, frame: manual.append((ev, frame)),
            lambda ev, excluded: exclusion.append((ev, excluded)),
            crop_enabled=lambda: True,
        )
        window.set_video_info(_info())
        window.show()
        _APP.processEvents()
        window._controls.crop_button.setChecked(True)
        _APP.processEvents()
        rects = window._crop.session.rects()
        assert rects is not None
        center = rects.kept.center()
        _drag(window._video, center, QPoint(center.x(), center.y() + 20))
        self.assertEqual(len(manual), 1)
        window._crop.session.request_keep_full()
        self.assertTrue(exclusion[-1][1])

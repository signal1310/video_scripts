"""미리 보기 여백 겹침의 배치 계산과 그림, 창 안 버튼과 겹침 상태를 검증"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PyQt6.QtGui import QImage, QKeyEvent
from PyQt6.QtWidgets import QApplication, QLabel, QToolButton

from src.core.config import ClassifierConfig
from src.core.models import ActiveFrame
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.core.settings.ui_state import UiState
from src.gui.preview.crop_overlay import (
    OVERLAY_INK_COLOR,
    OVERLAY_PILL_BG_COLOR,
    OVERLAY_PILL_BORDER_COLOR,
    OVERLAY_WARN_COLOR,
    CropOverlay,
    CropOverlayRects,
    crop_label_pill_rect,
    crop_overlay_rects,
    css_rgba_color,
)
from src.gui.preview.preview_bindings import PlaybackEnvironment, WindowPresentation
from src.gui.preview.preview_controller import PreviewPositionMemory
from src.gui.preview.preview_info_items import PreviewVideoInfo
from src.gui.preview.video_preview_controls import CROP_UNKNOWN_SIZE_TIP, PlaybackControls
from src.gui.preview.video_preview_window import VideoPreviewWindow
from src.gui.styles.icons import get_active_palette, get_icon
from src.gui.styles.palettes import DARK_PALETTE
from tests._factories import make_eval, make_video
from tests._gui_helpers import GuiTestCase, wait_until

_APP = QApplication.instance() or QApplication([])


def _total_area(rects: CropOverlayRects) -> int:
    """유지 영역과 잘라낼 여백 면적의 합"""
    return rects.kept.width() * rects.kept.height() + sum(
        rect.width() * rect.height() for rect in rects.cuts
    )


def _margins(rects: CropOverlayRects) -> tuple[int, int, int, int]:
    """내용 영역 기준으로 남는 좌, 우, 위, 아래 여백"""
    content = rects.content
    kept = rects.kept
    return (
        kept.left() - content.left(),
        content.right() - kept.right(),
        kept.top() - content.top(),
        content.bottom() - kept.bottom(),
    )


def _ratio_margins(
    margins: tuple[int, int, int, int],
    content: QRect,
    video_size: tuple[int, int],
) -> tuple[int, int, int, int]:
    """표시 배율로 줄어든 여백을 원본 픽셀로 되돌림"""
    video_w, video_h = video_size
    left, right, top, bottom = margins
    return (
        round(left * video_w / content.width()),
        round(right * video_w / content.width()),
        round(top * video_h / content.height()),
        round(bottom * video_h / content.height()),
    )


class CropOverlayRectsTests(unittest.TestCase):
    """영상 위 내용 영역, 유지 영역, 잘라낼 여백 계산"""

    def test_full_frame_has_no_cut_margins(self) -> None:
        rects = crop_overlay_rects((1920, 1080), (1920, 1080), ActiveFrame(1920, 1080, 0, 0))
        self.assertEqual(rects.content, QRect(0, 0, 1920, 1080))
        self.assertEqual(rects.kept, QRect(0, 0, 1920, 1080))
        self.assertEqual(rects.cuts, ())

    def test_top_and_bottom_bars_are_cut(self) -> None:
        rects = crop_overlay_rects((1920, 1080), (1920, 1080), ActiveFrame(1920, 800, 0, 140))
        self.assertEqual(rects.kept, QRect(0, 140, 1920, 800))
        self.assertEqual(rects.cuts, (QRect(0, 0, 1920, 140), QRect(0, 940, 1920, 140)))
        self.assertEqual(_total_area(rects), 1920 * 1080)

    def test_left_and_right_bars_are_cut(self) -> None:
        rects = crop_overlay_rects((1920, 1080), (1920, 1080), ActiveFrame(1600, 1080, 160, 0))
        self.assertEqual(rects.kept, QRect(160, 0, 1600, 1080))
        self.assertEqual(rects.cuts, (QRect(0, 0, 160, 1080), QRect(1760, 0, 160, 1080)))
        self.assertEqual(_total_area(rects), 1920 * 1080)

    def test_view_aspect_difference_letterboxes_the_content(self) -> None:
        rects = crop_overlay_rects((1000, 1000), (1920, 1080), ActiveFrame(1920, 1080, 0, 0))
        self.assertEqual(rects.content, QRect(0, 219, 1000, 562))
        # - 내용 영역은 위아래가 같은 여백으로 가운데 놓임
        self.assertEqual(rects.content.top(), 1000 - rects.content.top() - rects.content.height())

    def test_non_integer_scale_rounds_margins(self) -> None:
        rects = crop_overlay_rects((800, 450), (1920, 1080), ActiveFrame(1800, 1000, 60, 40))
        self.assertEqual(rects.content, QRect(0, 0, 800, 450))
        self.assertEqual(rects.kept, QRect(25, 17, 750, 416))
        self.assertEqual(_total_area(rects), 800 * 450)

    def test_margins_plus_kept_fill_the_content_rect(self) -> None:
        cases: tuple[tuple[tuple[int, int], tuple[int, int], ActiveFrame], ...] = (
            ((640, 480), (1920, 1080), ActiveFrame(1920, 800, 0, 140)),
            ((1280, 720), (1440, 1080), ActiveFrame(1200, 1000, 120, 40)),
            ((333, 777), (1080, 1920), ActiveFrame(1000, 1800, 40, 60)),
        )
        for view, video, active in cases:
            with self.subTest(view=view, video=video):
                rects = crop_overlay_rects(view, video, active)
                self.assertEqual(
                    _total_area(rects),
                    rects.content.width() * rects.content.height(),
                )
                for cut in rects.cuts:
                    self.assertTrue(rects.content.contains(cut))
                self.assertTrue(rects.content.contains(rects.kept))

    def test_active_frame_outside_the_video_is_clamped(self) -> None:
        rects = crop_overlay_rects((1920, 1080), (1920, 1080), ActiveFrame(1920, 1080, 200, 200))
        self.assertEqual(rects.kept.right(), 1919)
        self.assertEqual(rects.kept.bottom(), 1079)
        self.assertEqual(_total_area(rects), 1920 * 1080)


class AsymmetricMarginTests(unittest.TestCase):
    """좌우, 상하 여백이 서로 다른 활성 화면의 유지 영역과 잘라낼 여백"""

    def test_source_pixels_keep_the_asymmetric_margins(self) -> None:
        rects = crop_overlay_rects((1920, 1080), (1920, 1080), ActiveFrame(1600, 1000, 100, 30))
        self.assertEqual(rects.content, QRect(0, 0, 1920, 1080))
        self.assertEqual(rects.kept, QRect(100, 30, 1600, 1000))
        # - 원본 픽셀 기준 좌 100, 우 220, 위 30, 아래 50
        self.assertEqual(_margins(rects), (100, 220, 30, 50))
        self.assertEqual(
            rects.cuts,
            (
                QRect(0, 0, 1920, 30),
                QRect(0, 1030, 1920, 50),
                QRect(0, 30, 100, 1000),
                QRect(1700, 30, 220, 1000),
            ),
        )
        self.assertEqual(_total_area(rects), 1920 * 1080)

    def test_letterboxed_view_scales_the_asymmetric_margins(self) -> None:
        # - 1920x1080 영상을 0.5배로 줄이고 위아래에 레터박스를 둔 위젯
        rects = crop_overlay_rects((960, 1080), (1920, 1080), ActiveFrame(1600, 1000, 100, 30))
        content = QRect(0, 270, 960, 540)
        self.assertEqual(rects.content, content)
        self.assertEqual(rects.content.top(), 1080 - rects.content.top() - rects.content.height())
        self.assertEqual(rects.kept, QRect(50, 285, 800, 500))
        self.assertEqual(_ratio_margins(_margins(rects), content, (1920, 1080)), (100, 220, 30, 50))
        self.assertEqual(
            rects.cuts,
            (
                QRect(0, 270, 960, 15),
                QRect(0, 785, 960, 25),
                QRect(0, 285, 50, 500),
                QRect(850, 285, 110, 500),
            ),
        )
        self.assertEqual(_total_area(rects), content.width() * content.height())

    def test_pillarboxed_view_scales_the_asymmetric_margins(self) -> None:
        # - 1920x1080 영상을 0.5배로 줄이고 양옆에 플레이어 레터박스를 둔 위젯
        rects = crop_overlay_rects((2560, 540), (1920, 1080), ActiveFrame(1600, 1000, 100, 30))
        content = QRect(800, 0, 960, 540)
        self.assertEqual(rects.content, content)
        self.assertEqual(rects.content.left(), 2560 - rects.content.left() - rects.content.width())
        self.assertEqual(rects.kept, QRect(850, 15, 800, 500))
        self.assertEqual(_ratio_margins(_margins(rects), content, (1920, 1080)), (100, 220, 30, 50))
        self.assertEqual(
            rects.cuts,
            (
                QRect(800, 0, 960, 15),
                QRect(800, 515, 960, 25),
                QRect(800, 15, 50, 500),
                QRect(1650, 15, 110, 500),
            ),
        )
        self.assertEqual(_total_area(rects), content.width() * content.height())

    def test_symmetric_margins_stay_unchanged(self) -> None:
        rects = crop_overlay_rects((1920, 1080), (1920, 1080), ActiveFrame(1600, 1000, 160, 40))
        self.assertEqual(rects.kept, QRect(160, 40, 1600, 1000))
        # - 좌우와 상하가 각각 같은 여백으로 가운데 놓임
        self.assertEqual(_margins(rects), (160, 160, 40, 40))

    def test_full_frame_in_a_letterboxed_view_has_no_margins(self) -> None:
        rects = crop_overlay_rects((1000, 1000), (1920, 1080), ActiveFrame(1920, 1080, 0, 0))
        self.assertEqual(rects.kept, rects.content)
        self.assertEqual(_margins(rects), (0, 0, 0, 0))
        self.assertEqual(rects.cuts, ())


class CropOverlayWidgetTests(GuiTestCase):
    """겹침 창의 표시와 그림"""

    def setUp(self) -> None:
        self.overlay = CropOverlay(None, lambda: QRect(10, 20, 400, 300))
        self.addCleanup(self.overlay.deleteLater)

    def test_setting_crop_shows_the_overlay_and_none_hides_it(self) -> None:
        self.assertFalse(self.overlay.isVisible())
        rects = crop_overlay_rects((400, 300), (400, 300), ActiveFrame(400, 200, 0, 50))
        self.overlay.set_crop(rects)
        self.assertTrue(self.overlay.isVisible())
        self.assertEqual(self.overlay.geometry(), QRect(10, 20, 400, 300))
        self.overlay.set_crop(None)
        self.assertFalse(self.overlay.isVisible())

    def test_reposition_follows_the_video_rect(self) -> None:
        areas: list[QRect] = [QRect(0, 0, 100, 100)]
        overlay = CropOverlay(None, lambda: areas[0])
        self.addCleanup(overlay.deleteLater)
        overlay.set_crop(crop_overlay_rects((100, 100), (100, 100), ActiveFrame(100, 80, 0, 10)))
        self.assertEqual(overlay.geometry(), QRect(0, 0, 100, 100))
        areas[0] = QRect(30, 40, 200, 150)
        overlay.reposition()
        self.assertEqual(overlay.geometry(), QRect(30, 40, 200, 150))

    def test_painting_margins_border_and_label_does_not_fail(self) -> None:
        cases: tuple[ActiveFrame, ...] = (
            ActiveFrame(1920, 800, 0, 140),
            ActiveFrame(1000, 1080, 0, 0),
            ActiveFrame(1920, 1080, 0, 0),
        )
        self.overlay.resize(400, 300)
        for active in cases:
            with self.subTest(active=active):
                self.overlay.set_crop(crop_overlay_rects((400, 300), (1920, 1080), active))
                self.assertFalse(self.overlay.grab().isNull())

    def test_overlay_ignores_mouse_input(self) -> None:
        self.assertTrue(self.overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertTrue(self.overlay.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))

    def test_marks_over_the_video_keep_the_dark_stage_contrast(self) -> None:
        """무대 색과 무관하게 영상 위 표시는 검정 배경 기준 잉크와 경고색을 쓰는지 검증

        - 겹침 창은 영상 위젯 영역에만 놓이므로 회색, 흰색 무대에서도 화면 여백 위에 그려짐
        """
        self.assertEqual(OVERLAY_WARN_COLOR, DARK_PALETTE.fg_maxrate_warn)
        self.assertEqual(OVERLAY_INK_COLOR, DARK_PALETTE.media_fg)
        self.overlay.resize(400, 300)
        rects = crop_overlay_rects((400, 300), (1920, 1080), ActiveFrame(1800, 800, 60, 140))
        self.overlay.set_crop(rects)
        image = self.overlay.grab().toImage()
        largest = max(rects.cuts, key=lambda rect: rect.width() * rect.height())
        # - 잘림 글자는 가장 넓은 화면 여백 가운데에 밝은 잉크로 그려짐
        center = largest.center()
        nearby = [
            image.pixelColor(center.x() + dx, center.y() + dy).name().upper()
            for dx in range(-6, 7)
            for dy in range(-6, 7)
        ]
        self.assertIn(OVERLAY_INK_COLOR.upper(), nearby)

    def test_overlay_does_not_change_with_the_stage_background(self) -> None:
        """배경 색 설정이 겹침 표시 색을 바꾸지 않는지 검증"""
        self.assertFalse(hasattr(self.overlay, "set_stage_background"))

    def test_crop_label_pill_avoids_the_hud_rect(self) -> None:
        """잘림 표기 알약이 HUD 사각형과 겹치지 않는 자리로 밀리는지 검증

        - 위 여백이 가장 넓고 HUD가 그 가운데를 덮으므로, 가운데 대신 위나 아래로 밀려야 함
        """
        rects = crop_overlay_rects((1920, 1080), (1920, 1080), ActiveFrame(1920, 800, 0, 200))
        size = QSize(40, 18)
        top_cut = max(rects.cuts, key=lambda rect: rect.width() * rect.height())
        center = top_cut.center()
        hud = QRect(center.x() - 60, center.y() - 15, 120, 30)
        pill = crop_label_pill_rect(rects.cuts, size, hud_rect=hud)
        assert pill is not None
        self.assertFalse(pill.intersects(hud))
        self.assertTrue(top_cut.contains(pill))
        # - 가운데에 그대로 두면 HUD에 가려지므로 그 자리를 피했음
        self.assertTrue(hud.intersects(QRect(center, size)))
        self.assertNotEqual(pill.topLeft(), QRect(center, size).topLeft())

    def test_crop_label_pill_without_hud_sits_in_the_largest_margin(self) -> None:
        """HUD를 피할 필요가 없으면 가장 넓은 여백 가운데에 놓는지 검증"""
        rects = crop_overlay_rects((1920, 1080), (1920, 1080), ActiveFrame(1920, 800, 0, 140))
        pill = crop_label_pill_rect(rects.cuts, QSize(40, 18))
        assert pill is not None
        largest = max(rects.cuts, key=lambda rect: rect.width() * rect.height())
        self.assertTrue(largest.contains(pill))
        self.assertEqual(pill.center().x(), largest.center().x())

    def test_crop_label_pill_is_omitted_when_no_space_avoids_the_hud(self) -> None:
        """모든 여백이 HUD로 가득 차면 잘림 표기를 생략하는지 검증"""
        rects = CropOverlayRects(
            content=QRect(0, 0, 200, 100),
            kept=QRect(0, 40, 200, 20),
            cuts=(QRect(0, 0, 200, 40), QRect(0, 60, 200, 40)),
        )
        hud = QRect(0, 0, 200, 100)
        self.assertIsNone(crop_label_pill_rect(rects.cuts, QSize(40, 18), hud_rect=hud))

    def test_css_rgba_color_reads_the_palette_tokens(self) -> None:
        """팔레트의 `rgba(...)` 표기를 알약 배경과 테두리 색으로 풀어 쓰는지 검증"""
        self.assertEqual(OVERLAY_PILL_BG_COLOR, DARK_PALETTE.media_hud_bg)
        self.assertEqual(OVERLAY_PILL_BORDER_COLOR, DARK_PALETTE.media_keycap_border)
        bg = css_rgba_color(OVERLAY_PILL_BG_COLOR)
        self.assertTrue(bg.isValid())
        self.assertEqual((bg.red(), bg.green(), bg.blue(), bg.alpha()), (11, 11, 11, 196))
        border = css_rgba_color(OVERLAY_PILL_BORDER_COLOR)
        self.assertEqual(border.alpha(), 42)


class CropButtonTests(GuiTestCase):
    """하단 바의 여백 미리 보기 버튼"""

    def setUp(self) -> None:
        self.controls = PlaybackControls()
        self.addCleanup(self.controls.deleteLater)
        self.controls.show()
        _APP.processEvents()

    def _icon_image(self, name: str) -> QImage:
        """같은 크기로 렌더링한 기준 아이콘 그림"""
        palette = get_active_palette()
        return get_icon(name, color=palette.media_fg, size=16).pixmap(16, 16).toImage()

    def test_button_has_accessible_name_and_approved_tooltip(self) -> None:
        button = self.controls.crop_button
        self.assertEqual(button.accessibleName(), "여백 미리 보기")
        self.assertEqual(button.toolTip(), "인코딩할 때 잘라낼 화면 여백을 영상 위에 표시합니다.")
        self.assertEqual(button.objectName(), "PreviewCropButton")
        self.assertTrue(button.isCheckable())
        self.assertFalse(button.icon().isNull())
        self.assertEqual(button.icon().pixmap(16, 16).toImage(), self._icon_image("crop"))

    def test_button_swaps_icon_name_and_tooltip_with_the_checked_state(self) -> None:
        """켜면 해제 아이콘, 해제 이름, 끄는 툴팁으로 바뀌고 다시 끄면 되돌아오는지 검증"""
        button = self.controls.crop_button
        button.setChecked(True)
        self.assertEqual(button.accessibleName(), "여백 미리 보기 해제")
        self.assertEqual(button.toolTip(), "여백 표시를 끕니다.")
        self.assertEqual(button.icon().pixmap(16, 16).toImage(), self._icon_image("crop-off"))
        button.setChecked(False)
        self.assertEqual(button.accessibleName(), "여백 미리 보기")
        self.assertEqual(button.toolTip(), "인코딩할 때 잘라낼 화면 여백을 영상 위에 표시합니다.")
        self.assertEqual(button.icon().pixmap(16, 16).toImage(), self._icon_image("crop"))

    def test_theme_refresh_keeps_the_icon_for_the_checked_state(self) -> None:
        """테마 갱신이 켜짐 상태의 해제 아이콘을 꺼짐 아이콘으로 되돌리지 않는지 검증"""
        button = self.controls.crop_button
        button.setChecked(True)
        self.controls.refresh_icons()
        self.assertEqual(button.icon().pixmap(16, 16).toImage(), self._icon_image("crop-off"))
        button.setChecked(False)
        self.controls.refresh_icons()
        self.assertEqual(button.icon().pixmap(16, 16).toImage(), self._icon_image("crop"))

    def test_tooltip_keeps_the_custom_shortcut_in_both_states(self) -> None:
        """사용자 지정 단축키가 켜고 끈 양쪽 툴팁에 붙는지 검증"""
        shortcuts = dict(DEFAULT_SHORTCUTS)
        shortcuts["preview.toggle_crop"] = "Shift+C"
        self.controls.set_shortcut_tooltips(shortcuts)
        button = self.controls.crop_button
        self.assertEqual(
            button.toolTip(), "인코딩할 때 잘라낼 화면 여백을 영상 위에 표시합니다. [Shift+C]"
        )
        button.setChecked(True)
        self.assertEqual(button.toolTip(), "여백 표시를 끕니다. [Shift+C]")

    def test_button_is_hidden_until_a_crop_target_appears(self) -> None:
        button = self.controls.crop_button
        self.assertTrue(button.isHidden())
        self.controls.set_crop_available(True)
        self.assertFalse(button.isHidden())
        button.setChecked(True)
        self.controls.set_crop_available(False)
        self.assertTrue(button.isHidden())
        self.assertFalse(button.isChecked())

    def test_unchecking_on_hide_restores_the_off_icon_and_name(self) -> None:
        """대상이 아닌 영상으로 바뀌어 체크가 풀리면 꺼짐 표시로 돌아가는지 검증"""
        self.controls.set_crop_available(True)
        button = self.controls.crop_button
        button.setChecked(True)
        self.controls.set_crop_available(False)
        self.assertEqual(button.accessibleName(), "여백 미리 보기")
        self.assertEqual(button.icon().pixmap(16, 16).toImage(), self._icon_image("crop"))

    def test_unknown_size_keeps_the_button_disabled_with_the_reason(self) -> None:
        """영상 크기를 모르면 버튼을 꺼 둔 채 켤 수 없는 이유만 툴팁으로 보여 주는지 검증

        - 실행할 수 없는 단축키를 붙이지 않음
        - 나중에 켤 수 있게 되면 꺼짐 상태의 단축키 툴팁으로 돌아옴
        """
        self.controls.set_crop_available(False, unknown_size=True)
        button = self.controls.crop_button
        self.assertFalse(button.isHidden())
        self.assertFalse(button.isEnabled())
        self.assertEqual(button.toolTip(), CROP_UNKNOWN_SIZE_TIP)
        self.controls.set_crop_available(True)
        self.assertTrue(button.isEnabled())
        self.assertEqual(button.toolTip(), "인코딩할 때 잘라낼 화면 여백을 영상 위에 표시합니다.")

    def test_toggle_emits_the_new_state(self) -> None:
        states: list[bool] = []
        self.controls.crop_preview_toggled.connect(states.append)
        self.controls.crop_button.setChecked(True)
        self.controls.crop_button.setChecked(False)
        self.assertEqual(states, [True, False])


def _window() -> VideoPreviewWindow:
    state = UiState()
    return VideoPreviewWindow(
        PlaybackEnvironment(
            get_seek_seconds=lambda: state.preview_seek_seconds,
            get_audio=lambda: (state.preview_volume, state.preview_muted),
            set_audio=lambda _volume, _muted: None,
            get_shortcuts=lambda: DEFAULT_SHORTCUTS,
            forward_key=lambda _text: False,
            get_playback_rate=lambda: state.preview_playback_rate,
            set_playback_rate=lambda _rate: None,
        ),
        WindowPresentation(
            get_info_state=lambda: state.preview_info,
            on_info_changed=lambda: None,
            get_fullscreen=lambda: state.preview_fullscreen,
            on_fullscreen_changed=lambda _fullscreen: None,
            get_always_on_top=lambda: state.preview_always_on_top,
            on_always_on_top_changed=lambda _pinned: None,
        ),
        PreviewPositionMemory(),
    )


def _crop_info() -> PreviewVideoInfo:
    ev = make_eval(make_video(), active_frame=ActiveFrame(1920, 800, 0, 140))
    return PreviewVideoInfo(ev, ClassifierConfig(), {}, 1)


def _plain_info() -> PreviewVideoInfo:
    """화면 여백이 감지되지 않아 활성 화면이 비어 있는 행"""
    return PreviewVideoInfo(make_eval(), ClassifierConfig(), {}, 1)


def _unknown_size_info() -> PreviewVideoInfo:
    """영상 크기를 아직 모르는 행"""
    return PreviewVideoInfo(make_eval(make_video(width=0, height=0)), ClassifierConfig(), {}, 1)


def _crop_button(window: VideoPreviewWindow) -> QToolButton:
    """창의 여백 미리 보기 버튼"""
    button = window.findChild(QToolButton, "PreviewCropButton")
    assert button is not None
    return button


def _overlay(window: VideoPreviewWindow) -> CropOverlay:
    """창의 여백 겹침 위젯"""
    overlay = window.findChild(CropOverlay)
    assert overlay is not None
    return overlay


def _press(window: VideoPreviewWindow, key: Qt.Key) -> None:
    """창에 키 누름 사건을 보내 창의 키 처리만 확인"""
    QApplication.sendEvent(
        window, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, "")
    )


class CropPreviewWindowTests(GuiTestCase):
    """창의 버튼 표시와 겹침 상태"""

    def setUp(self) -> None:
        self.window = _window()
        self.addCleanup(self.window.close)
        self.window.show()
        _APP.processEvents()

    def test_button_hidden_when_the_video_has_no_crop(self) -> None:
        self.window.set_video_info(_plain_info())
        button = _crop_button(self.window)
        self.assertFalse(button.isHidden())
        self.assertTrue(button.isEnabled())

    def test_button_disabled_with_a_reason_tooltip_when_the_frame_size_is_unknown(self) -> None:
        """영상 크기를 모르면 버튼을 꺼 둔 채 켤 수 없는 이유를 툴팁으로 보여 주는지 검증"""
        self.window.set_video_info(_unknown_size_info())
        button = _crop_button(self.window)
        self.assertFalse(button.isHidden())
        self.assertFalse(button.isEnabled())
        self.assertEqual(button.toolTip(), CROP_UNKNOWN_SIZE_TIP)

    def test_hiding_the_button_clears_the_disabled_reason(self) -> None:
        """대상이 아닌 상태로 돌아가면 이유 툴팁 없이 숨기고 단축키 툴팁을 되살리는지 검증"""
        self.window.set_video_info(_unknown_size_info())
        button = _crop_button(self.window)
        self.window.set_video_info(None)
        self.assertTrue(button.isHidden())
        self.assertEqual(
            button.toolTip(), "인코딩할 때 잘라낼 화면 여백을 영상 위에 표시합니다. [B]"
        )

    def test_button_visible_and_checkable_for_a_crop_target(self) -> None:
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        self.assertFalse(button.isHidden())
        self.assertTrue(button.isCheckable())

    def test_toggling_shows_and_hides_the_overlay(self) -> None:
        self.window.set_video_info(_crop_info())
        overlay = _overlay(self.window)
        button = _crop_button(self.window)
        self.assertFalse(overlay.isVisible())
        button.setChecked(True)
        _APP.processEvents()
        self.assertTrue(overlay.isVisible())
        button.setChecked(False)
        _APP.processEvents()
        self.assertFalse(overlay.isVisible())

    def test_switching_to_a_video_outside_the_table_hides_button_and_overlay(self) -> None:
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        overlay = _overlay(self.window)
        button.setChecked(True)
        _APP.processEvents()
        self.assertTrue(overlay.isVisible())
        self.window.set_video_info(None)
        _APP.processEvents()
        self.assertTrue(button.isHidden())
        self.assertFalse(overlay.isVisible())

    def test_no_margin_row_keeps_the_button_and_switching_into_it_shows_the_full_frame(
        self,
    ) -> None:
        """여백이 없는 행으로 넘어가면 버튼과 겹침이 유지되고 유지 영역이 전체 프레임이 되는지 검증"""
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        overlay = _overlay(self.window)
        button.setChecked(True)
        _APP.processEvents()
        self.window.set_video_info(_plain_info())
        _APP.processEvents()
        self.assertFalse(button.isHidden())
        self.assertTrue(button.isChecked())
        self.assertTrue(overlay.isVisible())
        rects = self.window._crop_edit.rects()
        assert rects is not None
        self.assertEqual(rects.kept, rects.content)
        self.assertEqual(rects.cuts, ())

    def test_state_survives_switching_between_crop_targets(self) -> None:
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        overlay = _overlay(self.window)
        button.setChecked(True)
        _APP.processEvents()
        self.window.set_video_info(_crop_info())
        _APP.processEvents()
        self.assertTrue(button.isChecked())
        self.assertTrue(overlay.isVisible())

    def test_compare_mode_hides_the_button_and_the_overlay(self) -> None:
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        overlay = _overlay(self.window)
        button.setChecked(True)
        _APP.processEvents()
        with mock.patch.object(
            VideoPreviewWindow, "compare_mode", new_callable=mock.PropertyMock, return_value=True
        ):
            self.window.set_video_info(_crop_info())
            _APP.processEvents()
            self.assertTrue(button.isHidden())
            self.assertFalse(overlay.isVisible())
        self.window.set_video_info(_crop_info())
        _APP.processEvents()
        self.assertFalse(button.isHidden())
        self.assertFalse(overlay.isVisible())

    def test_hiding_the_window_hides_the_overlay(self) -> None:
        self.window.set_video_info(_crop_info())
        overlay = _overlay(self.window)
        button = _crop_button(self.window)
        button.setChecked(True)
        _APP.processEvents()
        self.assertTrue(overlay.isVisible())
        self.window.hide()
        _APP.processEvents()
        self.assertFalse(overlay.isVisible())
        self.assertFalse(button.isChecked())

    def test_b_key_toggles_the_overlay_for_a_crop_target(self) -> None:
        """B 키가 대상 영상에서 겹침을 켜고 끄며 그때만 알림을 띄우는지 검증"""
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        overlay = _overlay(self.window)
        toast = self.window.findChild(QLabel, "PreviewToast")
        assert toast is not None
        _press(self.window, Qt.Key.Key_B)
        _APP.processEvents()
        self.assertTrue(button.isChecked())
        self.assertTrue(overlay.isVisible())
        self.assertEqual(button.accessibleName(), "여백 미리 보기 해제")
        self.assertEqual(toast.text(), "여백 미리 보기")
        _press(self.window, Qt.Key.Key_B)
        _APP.processEvents()
        self.assertFalse(button.isChecked())
        self.assertFalse(overlay.isVisible())
        self.assertEqual(button.accessibleName(), "여백 미리 보기")
        self.assertEqual(toast.text(), "여백 미리 보기 해제")

    def test_b_key_is_ignored_for_a_video_without_analysis(self) -> None:
        """표에 없는 영상에서는 B 키가 상태와 알림을 바꾸지 않는지 검증"""
        self.window.set_video_info(None)
        button = _crop_button(self.window)
        with mock.patch.object(self.window, "show_notice") as notice:
            _press(self.window, Qt.Key.Key_B)
            _APP.processEvents()
        notice.assert_not_called()
        self.assertFalse(button.isChecked())

    def test_b_key_toggles_the_overlay_for_a_video_with_no_detected_margins(self) -> None:
        """화면 여백이 감지되지 않은 행에서도 B 키가 전체 프레임 편집을 켜는지 검증"""
        self.window.set_video_info(_plain_info())
        button = _crop_button(self.window)
        overlay = _overlay(self.window)
        _press(self.window, Qt.Key.Key_B)
        _APP.processEvents()
        self.assertTrue(button.isChecked())
        self.assertTrue(overlay.isVisible())
        self.assertEqual(self.window._crop_hud.size_label.text(), "1920 x 1080")
        for name in ("PreviewCropResetButton", "PreviewCropFullButton"):
            hud_button = self.window.findChild(QToolButton, name)
            assert hud_button is not None
            self.assertTrue(hud_button.isVisible())
        rects = self.window._crop_edit.rects()
        assert rects is not None
        self.assertEqual(rects.kept, rects.content)
        self.assertEqual(rects.cuts, ())
        _press(self.window, Qt.Key.Key_B)
        _APP.processEvents()
        self.assertFalse(button.isChecked())
        self.assertFalse(overlay.isVisible())

    def test_b_key_is_ignored_while_the_frame_size_is_unknown(self) -> None:
        """영상 크기를 모르면 B 키가 겹침을 켜지 않고 상태를 그대로 두는지 검증"""
        self.window.set_video_info(_unknown_size_info())
        button = _crop_button(self.window)
        with mock.patch.object(self.window, "show_notice") as notice:
            _press(self.window, Qt.Key.Key_B)
            _APP.processEvents()
        notice.assert_not_called()
        self.assertFalse(button.isChecked())
        self.assertFalse(_overlay(self.window).isVisible())

    def test_b_key_is_ignored_in_compare_mode(self) -> None:
        """비교 모드에서는 대상 영상이어도 B 키가 겹침과 알림을 바꾸지 않는지 검증"""
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        with (
            mock.patch.object(
                VideoPreviewWindow, "compare_mode", new_callable=mock.PropertyMock, return_value=True
            ),
            mock.patch.object(self.window, "show_notice") as notice,
        ):
            _press(self.window, Qt.Key.Key_B)
            _APP.processEvents()
        notice.assert_not_called()
        self.assertFalse(button.isChecked())
        self.assertFalse(_overlay(self.window).isVisible())

    def test_crop_updates_keep_the_hud_above_the_overlay(self) -> None:
        """겹침 갱신마다 HUD를 다시 위로 올려 사선 무늬에 가려지지 않는지 검증

        - `CropOverlay.set_crop`이 `raise_()`를 부르므로 반대 순서로 HUD를 올려야 함
        """
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        button.setChecked(True)
        _APP.processEvents()
        hud = self.window._crop_hud
        calls: list[str] = []
        with (
            mock.patch.object(CropOverlay, "raise_", side_effect=lambda: calls.append("overlay")),
            mock.patch.object(type(hud), "raise_", side_effect=lambda: calls.append("hud")),
        ):
            self.window._update_crop_overlay()
            self.window._update_crop_overlay()
            _APP.processEvents()
        self.assertGreaterEqual(calls.count("overlay"), 2)
        self.assertGreaterEqual(calls.count("hud"), 2)
        self.assertEqual(calls[-1], "hud")
        self.assertEqual(hud.size_label.text(), "1920 x 800")

    def test_overlay_pill_is_told_where_the_hud_is(self) -> None:
        """겹침이 잘림 표기용으로 HUD 사각형을 받아 그 위에 그리지 않는지 검증"""
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        button.setChecked(True)
        _APP.processEvents()
        overlay = _overlay(self.window)
        hud = self.window._crop_hud
        hud_rect = QRect(hud.mapToGlobal(QPoint(0, 0)), hud.size())
        self.assertEqual(overlay._hud_rect, hud_rect)
        rects = self.window._crop_edit.rects()
        assert rects is not None
        hud_local = QRect(overlay.mapFromGlobal(hud_rect.topLeft()), hud_rect.size())
        pill = crop_label_pill_rect(rects.cuts, QSize(40, 18), hud_rect=hud_local)
        if pill is not None:
            self.assertFalse(pill.intersects(hud_local))

    def test_overlay_follows_window_resize_and_move(self) -> None:
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        overlay = _overlay(self.window)
        button.setChecked(True)
        _APP.processEvents()
        self.window.resize(1000, 700)

        def overlay_matches_video() -> bool:
            video_rect = QRect(self.window._video.mapToGlobal(QPoint(0, 0)), self.window._video.size())
            return overlay.geometry() == video_rect

        # - 크기 변경과 이동은 무대 레이아웃을 거쳐 겹침에 반영되므로 조건이 될 때까지 기다림
        self.assertTrue(wait_until(overlay_matches_video))
        video_rect = QRect(self.window._video.mapToGlobal(QPoint(0, 0)), self.window._video.size())
        self.assertEqual(overlay.geometry(), video_rect)
        self.window.move(self.window.pos() + QPoint(40, 30))
        self.assertTrue(wait_until(overlay_matches_video))
        moved_rect = QRect(self.window._video.mapToGlobal(QPoint(0, 0)), self.window._video.size())
        self.assertEqual(overlay.geometry(), moved_rect)

    def test_overlay_follows_the_video_geometry_in_the_same_event_turn(self) -> None:
        """영상 위젯이 새 영역에 놓이는 그 순간 겹침이 같은 자리로 맞춰지는지 검증

        - 창 크기 사건 시점에는 레이아웃이 영상 위젯을 아직 새 크기로 확정하지 않아
          창 사건에서 바로 맞추면 한 박자 늦음. 무대가 영상 위젯을 놓는 신호에서 겹침을 다시 맞춰야 함
        """
        self.window.set_video_info(_crop_info())
        button = _crop_button(self.window)
        overlay = _overlay(self.window)
        button.setChecked(True)
        _APP.processEvents()
        matched: list[bool] = []
        self.window._stage.video_moved.connect(
            lambda: matched.append(
                overlay.geometry()
                == QRect(self.window._video.mapToGlobal(QPoint(0, 0)), self.window._video.size())
            )
        )
        self.window.resize(1010, 705)
        _APP.processEvents()
        self.assertTrue(matched)
        self.assertTrue(all(matched))


if __name__ == "__main__":
    unittest.main()


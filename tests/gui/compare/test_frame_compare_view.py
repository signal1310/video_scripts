"""전후 비교 뷰 검증: 세션 적재, 상단 접기, 사용자 지정 단축키, 재생 신호, 전체화면 요청, 오류, 정리

- 추출기는 가짜로 바꿔 실제 미디어와 FFmpeg 없이 확인
- 재생은 가짜 엔진으로 바꿔 시점, 재생 상태, 배속, 음소거 신호만 확인
"""

import os
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QBuffer, QEvent, QIODevice, QObject, QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QKeyEvent
from PyQt6.QtMultimedia import QVideoFrame
from PyQt6.QtWidgets import QApplication, QLabel

from src.core.analysis.frame_analysis import TierScore
from src.core.analysis.frame_compare import (
    NO_TARGET_REASON,
    ComparePlan,
    FrameSource,
    clamp_scale,
    resolve_compare_plan,
    result_target,
)
from src.core.models import ActiveFrame, VideoEvaluation
from src.core.resolution_tiers import KEEP_RESOLUTION_KEY, RESOLUTION_TIER_BY_KEY
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.core.smart_action import DownscaleReason, SmartAction
from src.gui.compare import frame_compare_layout as layout
from src.gui.compare import frame_compare_view as view_module
from src.gui.compare.frame_compare_canvas import MODE_SIDE, MODE_SPLIT, MODE_TOGGLE
from src.gui.compare.frame_compare_meta import CompareSession
from src.gui.compare.frame_compare_player import FramePair, FramePayload
from src.gui.compare.frame_compare_view import FrameCompareView
from src.gui.compare.frame_compare_viewport import SIDE_GAP_PX
from src.gui.compare.frame_compare_worker import ExtractOutcome
from src.gui.playback_failure import PlaybackFailure, playback_failure_message
from src.gui.styles.palettes import LIGHT_PALETTE
from src.service.frame_analysis.frame_compare_decoder import DecodedFrame
from src.service.frame_analysis.frame_compare_service import (
    ExtractedFrames,
    FrameCompareExecutionError,
    FrameCompareFileMissing,
)
from tests._factories import make_eval, make_report, make_video
from tests._gui_helpers import GuiTestCase, activate_and_focus, release_modifier_keys, wait_until

_APP = QApplication.instance() or QApplication([])
_WAIT_SECONDS: float = 5.0


def _bmp(color: str) -> bytes:
    image = QImage(40, 20, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "BMP")
    return bytes(buffer.data())


_ORIGINAL_BYTES: bytes = _bmp("#FF0000")
_COMPARED_BYTES: bytes = _bmp("#0000FF")


class _Extractor:
    """호출을 기록하고 정해진 프레임 바이트나 오류를 돌려주는 가짜 추출기"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, float, int, int]] = []
        self.crops: list[tuple[object, object]] = []
        self.full_frames: list[bool] = []
        self.failure: Exception | None = None
        self.released: int = 0

    def extract_pair(
        self,
        original: FrameSource,
        compared: FrameSource,
        *,
        time_sec: float,
        frame_width: int,
        frame_height: int,
        cancel_event: threading.Event,
    ) -> ExtractedFrames:
        self.calls.append((original.path, compared.path, time_sec, frame_width, frame_height))
        self.crops.append((original.crop, compared.crop))
        self.full_frames.append(original.full_frame)
        if self.failure is not None:
            raise self.failure
        return ExtractedFrames(original_bytes=_ORIGINAL_BYTES, compared_bytes=_COMPARED_BYTES)

    def release_decoders(self) -> None:
        self.released += 1


class _FakeEngine(QObject):
    """재생 엔진 없이 뷰의 재생 분기와 신호만 확인하는 가짜 엔진"""

    frames_ready = pyqtSignal(object)
    position_changed = pyqtSignal(int)
    playing_changed = pyqtSignal(bool)
    end_reached = pyqtSignal()
    playback_failed = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []
        self.playing: bool = False
        self.position: int = 0
        self.rate_value: float = 1.0
        self.muted_value: bool = False
        self.volume: int = 100
        self.loaded: dict[str, object] = {}
        self.paint_costs: list[float] = []

    def load(
        self,
        *,
        original_path: str,
        compared_path: str,
        tier_key: str | None,
        frame_width: int,
        frame_height: int,
        position_ms: int,
        crop: object = None,
        scale_algorithm: str = "bicubic",
    ) -> None:
        self.loaded = {
            "original_path": original_path,
            "compared_path": compared_path,
            "tier_key": tier_key,
            "position_ms": position_ms,
            "crop": crop,
            "scale_algorithm": scale_algorithm,
        }
        self.calls.append("load")

    def play(self) -> None:
        self.playing = True
        self.calls.append("play")
        self.playing_changed.emit(True)

    def pause(self) -> None:
        self.playing = False
        self.calls.append("pause")
        self.playing_changed.emit(False)

    def seek(self, position_ms: int) -> None:
        self.position = position_ms
        self.calls.append("seek")

    def stop(self) -> None:
        self.playing = False
        self.calls.append("stop")

    def is_playing(self) -> bool:
        return self.playing

    def position_ms(self) -> int:
        return self.position

    def last_pair_position_sec(self) -> float | None:
        return None

    def rate(self) -> float:
        return self.rate_value

    def muted(self) -> bool:
        return self.muted_value

    def volume_percent(self) -> int:
        return self.volume

    def set_rate(self, rate: float) -> None:
        self.rate_value = rate
        self.calls.append("set_rate")

    def apply_audio(self, volume_percent: int, muted: bool) -> None:
        self.volume = volume_percent
        self.muted_value = muted
        self.calls.append("apply_audio")

    def note_paint_cost(self, elapsed_sec: float) -> None:
        """캔버스 그리기 시간 피드백을 기록"""
        self.paint_costs.append(elapsed_sec)
        self.calls.append("note_paint_cost")


def _wait(view: FrameCompareView) -> None:
    """진행 중인 추출이 끝날 때까지 이벤트 루프를 돌림"""
    wait_until(lambda: not view._extraction.busy, timeout_ms=int(_WAIT_SECONDS * 1000))
    _APP.processEvents()


def _press(
    view: FrameCompareView,
    key: Qt.Key,
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
    *,
    repeat: bool = False,
) -> bool:
    handled = view.handle_key_event(QKeyEvent(QEvent.Type.KeyPress, key, modifier, "", repeat))
    if modifier != Qt.KeyboardModifier.NoModifier:
        release_modifier_keys()
    return handled


class _ViewCase(GuiTestCase):
    """임시 미디어 파일과 비교 계획, 세션을 준비하는 기반"""

    fake_engine: _FakeEngine | None = None

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = os.path.join(self.tmp.name, "video.mp4")
        self.result = os.path.join(self.tmp.name, "video_out.mp4")
        for path in (self.source, self.result):
            with open(path, "wb") as handle:
                handle.write(b"x")
        self.extractor = _Extractor()
        self.shortcuts: dict[str, str] = dict(DEFAULT_SHORTCUTS)
        self.guide_state = {"open": False}
        self.applied: list[tuple[VideoEvaluation, str | None]] = []
        self.apply_result: bool = True
        self.view = self._create_view()
        self.addCleanup(self.view.deleteLater)
        self.view.show()
        _APP.processEvents()

    def _apply_target(self, ev: VideoEvaluation, value: str | None) -> bool:
        """비교 창의 1클릭 지정을 표 대신 기록"""
        self.applied.append((ev, value))
        return self.apply_result

    def _create_view(self) -> FrameCompareView:
        def close_guide() -> bool:
            if not self.guide_state["open"]:
                return False
            self.guide_state["open"] = False
            return True

        def is_guide_open() -> bool:
            return self.guide_state["open"]

        if self.fake_engine is None:
            return FrameCompareView(
                self.extractor,
                lambda: 5,
                lambda: self.shortcuts,
                close_guide,
                is_guide_open,
                apply_manual_target=self._apply_target,
            )
        with mock.patch.object(view_module, "ComparePlaybackEngine", return_value=self.fake_engine):
            return FrameCompareView(
                self.extractor,
                lambda: 5,
                lambda: self.shortcuts,
                close_guide,
                is_guide_open,
                apply_manual_target=self._apply_target,
            )

    def session(
        self,
        *,
        with_result: bool = True,
        scores: tuple[TierScore, ...] = (),
        active_frame: ActiveFrame | None = None,
        result_crop: ActiveFrame | None = None,
        evaluation: VideoEvaluation | None = None,
        scale_algorithm: str = "bicubic",
        source_path: str | None = None,
        filename: str = "video.mp4",
        position_sec: float = 10.0,
    ) -> CompareSession:
        source = self.source if source_path is None else source_path
        result = (
            result_target(self.result, width=1920, height=1080, size_bytes=580 * 1024 * 1024)
            if with_result
            else None
        )
        plan = resolve_compare_plan(
            source_path=source,
            width=3840,
            height=2160,
            size_bytes=1024**3,
            result=result,
            candidate_tier="1080p",
            active_frame=active_frame,
            result_crop=result_crop,
        )
        return CompareSession(
            plan=plan,
            duration_sec=100.0,
            fps=30.0,
            filename=filename,
            position_sec=position_sec,
            scores=scores,
            width=3840 if active_frame is None else active_frame.width,
            height=2160 if active_frame is None else active_frame.height,
            source_path=source,
            active_frame=active_frame,
            scale_algorithm=scale_algorithm,
            evaluation=evaluation,
        )

    def load(
        self,
        *,
        with_result: bool = True,
        scores: tuple[TierScore, ...] = (),
        active_frame: ActiveFrame | None = None,
        result_crop: ActiveFrame | None = None,
        evaluation: VideoEvaluation | None = None,
        scale_algorithm: str = "bicubic",
    ) -> None:
        self.view.load_session(
            self.session(
                with_result=with_result,
                scores=scores,
                active_frame=active_frame,
                result_crop=result_crop,
                evaluation=evaluation,
                scale_algorithm=scale_algorithm,
            )
        )
        _wait(self.view)

    def make_view(self, extractor: _Extractor) -> FrameCompareView:
        """다른 추출기로 뷰를 하나 더 만들어 오류와 로딩 분기를 확인"""
        view = FrameCompareView(
            extractor,
            lambda: 5,
            lambda: self.shortcuts,
            lambda: False,
            lambda: False,
            apply_manual_target=self._apply_target,
        )
        self.addCleanup(view.deleteLater)
        return view



class LoadSessionTests(_ViewCase):
    """세션 적재 뒤 상단 바, 메타, 대상, 프레임 상태"""

    def test_default_target_is_result_and_frames_load(self) -> None:
        self.load()
        self.assertEqual(self.view._top.filename.text(), "video.mp4")
        self.assertEqual(self.view._top.target_button.value_label.text(), "인코딩 결과")
        self.assertIn("원본 3840x2160", self.view._top.meta.original.text())
        self.assertIn("인코딩 결과 1920x1080", self.view._top.meta.target.text())
        self.assertEqual(self.view._top.meta.time.text(), "시점 00:10.000")
        labels = [action.text() for action in self.view._top.target_menu.actions()]
        self.assertIn("인코딩 결과", labels[0])
        self.assertIn("1920x1080", labels[0])
        self.assertIn("1080p 축소 (축소 후보)", labels)
        self.assertIn("900p 축소", labels)
        self.assertIsNotNone(self.view._canvas._original)
        self.assertTrue(self.view._stage.overlay.isHidden())
        self.assertEqual(self.extractor.calls[0][2], 10.0)
        self.assertEqual(self.extractor.calls[0][3:], (3840, 2160))
        self.assertEqual(self.view.source_path, self.source)
        self.assertAlmostEqual(self.view.duration_sec, 100.0)

    def test_open_a_second_video_replaces_the_previous_frame(self) -> None:
        """다른 영상을 열면 이전 영상의 프레임을 지우고 새 프레임을 그리는지 검증"""
        other = os.path.join(self.tmp.name, "other.mp4")
        with open(other, "wb") as handle:
            handle.write(b"x")
        arrived = threading.Event()
        released = threading.Event()
        self.addCleanup(released.set)

        class _NewVideo(_Extractor):
            def extract_pair(
                self,
                original: FrameSource,
                compared: FrameSource,
                *,
                time_sec: float,
                frame_width: int,
                frame_height: int,
                cancel_event: threading.Event,
            ) -> ExtractedFrames:
                del frame_width, frame_height, cancel_event
                if original.path == other:
                    arrived.set()
                    released.wait(_WAIT_SECONDS)
                self.calls.append((original.path, compared.path, time_sec, 0, 0))
                return ExtractedFrames(
                    original_bytes=_bmp("#00FF00"), compared_bytes=_bmp("#0000FF")
                )

        view = self.make_view(_NewVideo())
        view.load_session(self.session(position_sec=0.0))
        _wait(view)
        self.assertTrue(view._canvas.has_image())
        view.load_session(self.session(source_path=other, filename="other.mp4", position_sec=0.0))
        self.assertTrue(wait_until(arrived.is_set, timeout_ms=int(_WAIT_SECONDS * 1000)))
        self.assertFalse(view._canvas.has_image())
        released.set()
        _wait(view)
        image = view._canvas._original
        self.assertIsNotNone(image)
        assert image is not None
        assert image.image is not None
        self.assertEqual(image.image.pixelColor(0, 0).name(), "#00ff00")

    def test_returning_to_the_previous_video_while_the_other_is_pending_redelivers_its_frame(self) -> None:
        """A를 본 뒤 B 추출이 끝나기 전에 A로 돌아와도 빈 화면에 머물지 않는지 검증

        - 캔버스를 비운 뒤에는 이미 불러온 요청 재사용 상태도 풀려 A를 다시 추출해야 함
        - 취소된 B가 뒤늦게 보낸 결과는 버려져 A 프레임을 덮지 않음
        """
        other = os.path.join(self.tmp.name, "other.mp4")
        with open(other, "wb") as handle:
            handle.write(b"x")
        other_started = threading.Event()

        class _LateOther(_Extractor):
            def extract_pair(
                self,
                original: FrameSource,
                compared: FrameSource,
                *,
                time_sec: float,
                frame_width: int,
                frame_height: int,
                cancel_event: threading.Event,
            ) -> ExtractedFrames:
                self.calls.append(
                    (original.path, compared.path, time_sec, frame_width, frame_height)
                )
                self.crops.append((original.crop, compared.crop))
                self.full_frames.append(original.full_frame)
                if original.path == other:
                    other_started.set()
                    cancel_event.wait(_WAIT_SECONDS)
                    # - 취소 표시가 와도 결과를 돌려 늦게 도착한 응답을 흉내 냄
                    return ExtractedFrames(
                        original_bytes=_bmp("#00FF00"), compared_bytes=_bmp("#0000FF")
                    )
                return ExtractedFrames(
                    original_bytes=_ORIGINAL_BYTES, compared_bytes=_COMPARED_BYTES
                )

        extractor = _LateOther()
        view = self.make_view(extractor)
        view.load_session(self.session(position_sec=0.0))
        _wait(view)
        self.assertTrue(view._canvas.has_image())
        self.assertEqual(len(extractor.calls), 1)
        view.load_session(self.session(source_path=other, filename="other.mp4", position_sec=0.0))
        self.assertTrue(wait_until(other_started.is_set, timeout_ms=int(_WAIT_SECONDS * 1000)))
        self.assertFalse(view._canvas.has_image())
        # - B가 아직 대기 중일 때 같은 시점의 A로 돌아감
        view.load_session(self.session(position_sec=0.0))
        _wait(view)
        self.assertTrue(view._canvas.has_image())
        a_calls = [call for call in extractor.calls if call[0] == self.source]
        self.assertEqual(len(a_calls), 2)
        image = view._canvas._original
        self.assertIsNotNone(image)
        assert image is not None and image.image is not None
        self.assertEqual(image.image.pixelColor(0, 0).name(), "#ff0000")
        # - 같은 세션에서 같은 요청을 다시 해도 중복 추출하지 않음
        view.set_time(0.0)
        _APP.processEvents()
        self.assertEqual(len([call for call in extractor.calls if call[0] == self.source]), 2)
        self.assertFalse(view._extraction.busy)

    def test_seeking_inside_one_video_keeps_the_previous_frame(self) -> None:
        """같은 영상에서 시점을 옮길 때는 새 프레임이 올 때까지 이전 프레임을 남기는지 검증"""
        arrived = threading.Event()
        released = threading.Event()
        self.addCleanup(released.set)
        extractor = self.extractor

        class _Blocking(_Extractor):
            def extract_pair(
                self,
                original: FrameSource,
                compared: FrameSource,
                *,
                time_sec: float,
                frame_width: int,
                frame_height: int,
                cancel_event: threading.Event,
            ) -> ExtractedFrames:
                if time_sec >= 5.0:
                    arrived.set()
                    released.wait(_WAIT_SECONDS)
                return extractor.extract_pair(
                    original,
                    compared,
                    time_sec=time_sec,
                    frame_width=frame_width,
                    frame_height=frame_height,
                    cancel_event=cancel_event,
                )

        view = self.make_view(_Blocking())
        view.load_session(self.session(position_sec=0.0))
        _wait(view)
        self.assertTrue(view._canvas.has_image())
        view.set_time(5.0, immediate=True)
        self.assertTrue(wait_until(arrived.is_set, timeout_ms=int(_WAIT_SECONDS * 1000)))
        self.assertTrue(view._canvas.has_image())
        released.set()
        _wait(view)

    def test_cached_score_is_shown_inline_only_for_its_tier(self) -> None:
        scores = (TierScore(tier="1080p", ssim=0.9983, vmaf=98.7),)
        self.load(scores=scores)
        self.assertTrue(self.view._top.score.isHidden())
        self.view.set_target("1080p")
        _wait(self.view)
        self.assertFalse(self.view._top.score.isHidden())
        self.assertEqual(self.view._top.score.text(), "화질 분석 1080p: VMAF 98.7, SSIM 0.9983")
        self.assertIn("VMAF는 100에 가까울수록", self.view._top.score.toolTip())
        self.assertEqual(self.view._top.target_button.value_label.text(), "1080p 축소")

    def test_plan_without_target_clears_the_previous_session_values(self) -> None:
        """대상 없는 계획을 열면 이전 세션의 비교 대상 문구와 점수 칩이 남지 않는지 검증"""
        self.load(scores=(TierScore(tier="1080p", ssim=0.9983, vmaf=98.7),))
        self.view.set_target("1080p")
        _wait(self.view)
        self.assertEqual(self.view._top.target_button.value_label.text(), "1080p 축소")
        self.assertFalse(self.view._top.score.isHidden())
        plan = ComparePlan(
            original=FrameSource(key="원본", path=self.source, label="원본", detail="640x360 5 MB"),
            targets=(),
            default_key=None,
            reason=NO_TARGET_REASON,
        )
        self.view.load_session(
            CompareSession(plan=plan, duration_sec=100.0, fps=30.0, filename="small.mp4")
        )
        self.assertEqual(self.view._top.meta.original.text(), "원본 640x360 5 MB")
        self.assertEqual(self.view._top.meta.target.text(), "")
        self.assertEqual(self.view._top.meta.target.toolTip(), "")
        self.assertEqual(self.view._top.target_button.value_label.text(), "")
        self.assertEqual(self.view._canvas._left_label.text(), "원본")
        self.assertEqual(self.view._canvas._right_label.text(), "")
        self.assertNotIn("인코딩 결과", self.view._top.meta.original.text())
        self.assertTrue(self.view._top.score.isHidden())

    def test_plan_without_target_shows_error_overlay(self) -> None:
        plan = ComparePlan(
            original=FrameSource(key="원본", path=self.source, label="원본"),
            targets=(),
            default_key=None,
            reason=NO_TARGET_REASON,
        )
        session = CompareSession(plan=plan, duration_sec=100.0, fps=30.0, filename="video.mp4")
        self.view.load_session(session)
        self.assertFalse(self.view._stage.overlay.isHidden())
        self.assertEqual(self.view._stage.title.text(), layout.PLAN_ERROR_TITLE)
        self.assertEqual(self.view._stage.body.text(), NO_TARGET_REASON)

    def test_missing_original_uses_the_approved_reason(self) -> None:
        os.remove(self.source)
        self.view.load_session(self.session())
        self.assertEqual(self.view._stage.title.text(), layout.COMPARE_UNAVAILABLE_TITLE)
        self.assertEqual(self.view._stage.body.text(), "원본 파일이 없어 비교할 수 없습니다.")

    def test_meta_tooltips_show_the_full_paths_of_both_files(self) -> None:
        self.load()
        self.assertEqual(self.view._top.meta.original.toolTip(), f"원본 파일: {self.source}")
        self.assertEqual(self.view._top.meta.target.toolTip(), f"결과 파일: {self.result}")

    def test_downscale_target_keeps_its_roundtrip_tooltip(self) -> None:
        self.load()
        self.view.set_target("1080p")
        _wait(self.view)
        self.assertIn("축소", self.view._top.meta.target.toolTip())
        self.assertEqual(self.view._top.target_button.value_label.text(), "1080p 축소")

    def test_notice_area_starts_below_the_top_inset(self) -> None:
        self.load()
        self.view._canvas.set_top_inset(40)
        area = self.view.notice_area_global()
        canvas_top = self.view._canvas.mapToGlobal(QPoint(0, 0)).y()
        self.assertEqual(area.top(), canvas_top + 40 + 10)
        self.assertEqual(area.width(), self.view._canvas.width())
        self.assertIsInstance(area, QRect)



class InteractionTests(_ViewCase):
    """모드, 배율, 시점, 사용자 지정 단축키"""

    def test_mode_keys_switch_three_modes(self) -> None:
        self.load()
        _press(self.view, Qt.Key.Key_2)
        self.assertEqual(self.view._canvas.mode(), MODE_TOGGLE)
        self.assertTrue(self.view._top.mode_buttons[MODE_TOGGLE].isChecked())
        _press(self.view, Qt.Key.Key_3)
        self.assertEqual(self.view._canvas.mode(), MODE_SIDE)
        _press(self.view, Qt.Key.Key_1)
        self.assertEqual(self.view._canvas.mode(), MODE_SPLIT)

    def test_mode_switch_refits_fit_and_syncs_the_zoom_input(self) -> None:
        """맞춤 상태로 모드를 바꾸면 다시 맞춘 배율이 상단 바 입력 칸에 반영되는지 검증"""
        self.view.resize(360, 240)
        _APP.processEvents()
        self.load()
        self.view.set_zoom_preset("fit")
        canvas = self.view._canvas
        split_scale = canvas.scale()
        self.view.set_mode(MODE_SIDE)
        side_scale = canvas.scale()
        half = (canvas.width() - SIDE_GAP_PX) / 2
        self.assertAlmostEqual(
            side_scale, clamp_scale(min(half / 40, canvas.height() / 20)), places=4
        )
        self.assertLess(side_scale, split_scale)
        self.assertEqual(self.view._top.zoom_input.value(), round(side_scale * 100))
        self.view.set_mode(MODE_TOGGLE)
        self.assertAlmostEqual(canvas.scale(), split_scale, places=4)
        self.assertEqual(self.view._top.zoom_input.value(), round(split_scale * 100))
        self.view.set_mode(MODE_SPLIT)
        self.assertEqual(self.view._top.zoom_input.value(), round(split_scale * 100))

    def test_c_key_toggles_original_only_in_toggle_mode(self) -> None:
        self.load()
        _press(self.view, Qt.Key.Key_C)
        self.assertFalse(self.view._canvas.original_pinned())
        _press(self.view, Qt.Key.Key_2)
        _press(self.view, Qt.Key.Key_C)
        self.assertTrue(self.view._canvas.original_pinned())
        _press(self.view, Qt.Key.Key_C)
        self.assertFalse(self.view._canvas.original_pinned())

    def test_auto_repeat_does_not_flip_the_pinned_original(self) -> None:
        self.load()
        self.view.set_mode(MODE_TOGGLE)
        _press(self.view, Qt.Key.Key_C, repeat=True)
        self.assertFalse(self.view._canvas.original_pinned())

    def test_zero_and_plus_minus_change_zoom(self) -> None:
        self.load()
        self.view.set_zoom_preset("1")
        _press(self.view, Qt.Key.Key_Equal, Qt.KeyboardModifier.ShiftModifier)
        self.assertAlmostEqual(self.view._canvas.scale(), 1.25)
        self.assertFalse(any(button.isChecked() for button in self.view._top.zoom_buttons.values()))
        _press(self.view, Qt.Key.Key_Equal)
        self.assertAlmostEqual(self.view._canvas.scale(), 1.25 * 1.25)
        _press(self.view, Qt.Key.Key_Minus)
        self.assertAlmostEqual(self.view._canvas.scale(), 1.25)
        _press(self.view, Qt.Key.Key_0)
        self.assertTrue(self.view._top.zoom_buttons["fit"].isChecked())

    def test_custom_mode_key_replaces_the_default(self) -> None:
        """사용자가 모드 키를 바꾸면 기본 숫자 키 대신 새 키로 동작하는지 검증"""
        self.load()
        self.view.set_mode(MODE_TOGGLE)
        self.shortcuts["compare.mode_split"] = "F2"
        _press(self.view, Qt.Key.Key_1)
        self.assertEqual(self.view._canvas.mode(), MODE_TOGGLE)
        _press(self.view, Qt.Key.Key_F2)
        self.assertEqual(self.view._canvas.mode(), MODE_SPLIT)

    def test_arrow_keys_seek_by_preview_interval_and_shift_is_six_times(self) -> None:
        self.load()
        _press(self.view, Qt.Key.Key_Right)
        self.assertAlmostEqual(self.view.position_sec, 15.0)
        _press(self.view, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        self.assertAlmostEqual(self.view.position_sec, 45.0)
        _press(self.view, Qt.Key.Key_Left)
        self.assertAlmostEqual(self.view.position_sec, 40.0)
        _press(self.view, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        self.assertAlmostEqual(self.view.position_sec, 10.0)

    def test_comma_and_period_step_one_frame(self) -> None:
        self.load()
        _press(self.view, Qt.Key.Key_Period)
        self.assertAlmostEqual(self.view.position_sec, 10.0 + 1 / 30)
        _press(self.view, Qt.Key.Key_Comma)
        self.assertAlmostEqual(self.view.position_sec, 10.0)

    def test_custom_frame_keys_are_used(self) -> None:
        self.load()
        self.shortcuts["preview.frame_forward"] = "X"
        _press(self.view, Qt.Key.Key_Period)
        self.assertAlmostEqual(self.view.position_sec, 10.0)
        _press(self.view, Qt.Key.Key_X)
        self.assertAlmostEqual(self.view.position_sec, 10.0 + 1 / 30)

    def test_typed_zoom_applies_and_clears_preset_checks(self) -> None:
        self.load()
        self.view.set_zoom_preset("1")
        spin = self.view._top.zoom_input
        spin.setValue(250)
        self.view._top.commit_zoom_input()
        self.assertAlmostEqual(self.view._canvas.scale(), 2.5)
        self.assertFalse(any(button.isChecked() for button in self.view._top.zoom_buttons.values()))

    def test_manual_zoom_and_sync_keep_the_input_in_step(self) -> None:
        self.load()
        self.view._canvas.zoom_step(1)
        self.view._top.on_manual_zoom()
        self.assertEqual(
            self.view._top.zoom_input.value(), round(self.view._canvas.scale() * 100)
        )

    def test_shortcut_keys_report_state_through_the_shared_notice(self) -> None:
        """키보드로 실행한 명령의 결과가 공용 토스트 요청으로 나가는지 검증"""
        self.load()
        notices: list[str] = []
        self.view.notice_requested.connect(notices.append)
        _press(self.view, Qt.Key.Key_2)
        _press(self.view, Qt.Key.Key_C)
        _press(self.view, Qt.Key.Key_Right)
        _press(self.view, Qt.Key.Key_Period)
        _press(self.view, Qt.Key.Key_H)
        _press(self.view, Qt.Key.Key_H)
        _press(self.view, Qt.Key.Key_M)
        self.assertEqual(
            notices,
            [
                "즉시 전환 모드",
                "원본 고정",
                "구간 이동 +5초",
                "다음 프레임",
                "조작 바 접기",
                "조작 바 펼치기",
                "음소거",
            ],
        )

    def test_previous_and_next_request_the_table_step(self) -> None:
        """비교 모드에서도 위아래 방향키가 이전, 다음 영상 전환을 요청하는지 검증"""
        self.load()
        steps: list[int] = []
        self.view.step_requested.connect(steps.append)
        _press(self.view, Qt.Key.Key_Down)
        _press(self.view, Qt.Key.Key_Up)
        self.assertEqual(steps, [1, -1])



class BackgroundCycleViewTests(_ViewCase):
    """전후 비교 뷰의 Shift+B 배경 색 전환이 캔버스와 무대 틀에 반영되는지"""

    def test_shift_b_without_a_parent_keeps_the_current_background(self) -> None:
        """부모 콜백 없이 Shift+B를 눌러도 배경 색이 바뀌지 않는지 검증"""
        self.load()
        self.assertEqual(self.view._stage_background, "black")
        self.assertTrue(_press(self.view, Qt.Key.Key_B, Qt.KeyboardModifier.ShiftModifier))
        self.assertEqual(self.view._stage_background, "black")
        self.assertEqual(self.view._canvas._background, "black")

    def test_shift_b_uses_the_parent_cycle_and_repaints_the_canvas(self) -> None:
        """부모가 돌려준 새 색을 캔버스와 무대 틀에 바로 적용하는지 검증"""
        self.view._cycle_background = lambda: "white"
        self.load()
        self.assertTrue(_press(self.view, Qt.Key.Key_B, Qt.KeyboardModifier.ShiftModifier))
        self.assertEqual(self.view._stage_background, "white")
        self.assertEqual(self.view._canvas._background, "white")
        wrap = self.view._canvas.parentWidget()
        assert wrap is not None
        self.assertEqual(wrap.property("stagebg"), "white")

    def test_shift_b_repaints_the_margin_background_with_the_outline_off(self) -> None:
        """여백 표시 중 영상 테두리를 꺼 둔 상태에서도 Shift+B가 캔버스를 다시 칠하는지 검증"""
        small = ActiveFrame(20, 10, 10, 5)
        self.view.set_stage_style("black", False)
        self.load(active_frame=small, result_crop=small)
        self.view._cycle_background = lambda: "white"
        repaints: list[int] = []
        original_update = self.view._canvas.update

        def record(*args: object) -> None:
            repaints.append(1)
            original_update(*args)

        self.view._canvas.update = record
        self.assertTrue(_press(self.view, Qt.Key.Key_B, Qt.KeyboardModifier.ShiftModifier))
        self.assertEqual(self.view._canvas._background, "white")
        self.assertTrue(repaints)
        self.assertTrue(self.view._canvas._viewport.margin_mode())


class MarginStageViewTests(_ViewCase):
    """여백이 잘린 결과 비교에서 영상 테두리와 무관하게 원본 전체를 유지하는지"""

    CROP = ActiveFrame(1216, 2160, 1312, 0)
    SMALL_CROP = ActiveFrame(20, 10, 10, 5)

    def test_result_comparison_extracts_the_full_original_with_the_outline_off(self) -> None:
        self.load(active_frame=self.CROP, result_crop=self.CROP)
        self.assertEqual(self.extractor.crops[-1], (self.CROP, None))
        self.assertTrue(self.extractor.full_frames[-1])
        # - 캔버스에는 같은 사각형을 함께 넘겨 결과 영역만 결과 자리에 그리게 함
        #   (가짜 프레임은 40x20이라 범위를 벗어나 캔버스가 사각형을 버림)
        rect = self.view._margin_crop_rect(self.view._target())
        assert rect is not None
        self.assertEqual((rect.x(), rect.y(), rect.width(), rect.height()), (1312, 0, 1216, 2160))

    def test_result_comparison_keeps_the_full_original_with_the_outline_on(self) -> None:
        self.view.set_stage_style("black", True)
        self.load(active_frame=self.CROP, result_crop=self.CROP)
        self.assertEqual(self.extractor.crops[-1], (self.CROP, None))
        self.assertTrue(self.extractor.full_frames[-1])
        rect = self.view._margin_crop_rect(self.view._target())
        assert rect is not None
        self.assertEqual((rect.x(), rect.y(), rect.width(), rect.height()), (1312, 0, 1216, 2160))

    def test_precise_frames_keep_margin_display_with_the_outline_off(self) -> None:
        """영상 테두리를 꺼도 정밀 프레임이 활성 화면 사각형과 함께 원본 전체를 표시하는지 검증"""
        self.view.set_stage_style("black", False)
        self.load(active_frame=self.SMALL_CROP, result_crop=self.SMALL_CROP)
        canvas = self.view._canvas
        assert canvas._original is not None
        self.assertEqual((canvas._original.width(), canvas._original.height()), (40, 20))
        self.assertEqual(canvas._original_crop, QRect(10, 5, 20, 10))
        self.assertTrue(canvas._viewport.margin_mode())

    def test_downscale_comparison_is_never_full_frame(self) -> None:
        """축소 비교는 두 쪽을 같은 영역으로 맞춰야 하므로 여백 표시 대상이 아님을 검증"""
        for outline in (False, True):
            with self.subTest(outline=outline):
                self.view.set_stage_style("black", outline)
                self.load(active_frame=self.CROP, result_crop=self.CROP)
                self.view.set_target("1080p")
                _wait(self.view)
                self.assertEqual(self.extractor.crops[-1], (self.CROP, self.CROP))
                self.assertFalse(self.extractor.full_frames[-1])

    def test_toggling_the_outline_does_not_reload_or_crop_the_source(self) -> None:
        """열어 둔 결과 비교에서 테두리 표시를 바꿔도 추출을 다시 하지 않고 원본 전체를 유지하는지 검증"""
        self.load(active_frame=self.CROP, result_crop=self.CROP)
        self.assertEqual(len(self.extractor.full_frames), 1)
        with mock.patch.object(self.view, "_request_precise_frame") as request:
            self.view.set_stage_style("black", True)
            self.view.set_stage_style("black", False)
        request.assert_not_called()
        self.assertEqual(len(self.extractor.full_frames), 1)
        self.assertTrue(self.extractor.full_frames[-1])
        # - 바꾼 뒤 새로 읽는 프레임도 잘린 원본이 아니라 전체 원본이어야 함
        self.view.set_time(20.0)
        _wait(self.view)
        self.assertTrue(self.extractor.full_frames[-1])

    def test_outline_change_without_a_session_does_nothing(self) -> None:
        self.view.set_stage_style("black", True)
        self.assertEqual(self.extractor.full_frames, [])

    def test_outline_change_while_playing_keeps_the_margin_frame_on_pause(self) -> None:
        """재생 중 테두리를 바꿔도 프레임을 다시 읽지 않고 일시중지 프레임도 원본 전체인지 검증"""
        self.load(active_frame=self.CROP, result_crop=self.CROP)
        with mock.patch.object(self.view._engine, "is_playing", return_value=True):
            self.view.set_stage_style("black", True)
        self.assertEqual(len(self.extractor.full_frames), 1)
        _wait(self.view)
        self.view.pause_playback()
        _wait(self.view)
        self.assertTrue(self.extractor.full_frames[-1])


class CloseAndFullscreenTests(_ViewCase):
    """Space, Esc 닫기 순서와 전체화면 요청"""

    def test_space_requests_the_window_close(self) -> None:
        self.load()
        closes: list[bool] = []
        self.view.close_requested.connect(lambda: closes.append(True))
        _press(self.view, Qt.Key.Key_Space)
        self.assertEqual(closes, [True])

    def test_escape_requests_the_window_close(self) -> None:
        self.load()
        closes: list[bool] = []
        self.view.close_requested.connect(lambda: closes.append(True))
        _press(self.view, Qt.Key.Key_Escape)
        self.assertEqual(closes, [True])

    def test_space_closes_the_open_target_menu_first(self) -> None:
        self.load()
        self.view._top.target_menu.popup(QPoint(10, 10))
        _APP.processEvents()
        closes: list[bool] = []
        self.view.close_requested.connect(lambda: closes.append(True))
        _press(self.view, Qt.Key.Key_Space)
        _APP.processEvents()
        self.assertFalse(self.view._top.target_menu.isVisible())
        self.assertEqual(closes, [])

    def test_escape_leaves_fullscreen_before_closing(self) -> None:
        self.load()
        self.view.showFullScreen()
        _APP.processEvents()
        self.assertTrue(self.view.isFullScreen())
        requests: list[bool] = []
        closes: list[bool] = []
        self.view.fullscreen_requested.connect(lambda: (requests.append(True), self.view.showNormal()))
        self.view.close_requested.connect(lambda: closes.append(True))
        _press(self.view, Qt.Key.Key_Escape)
        _APP.processEvents()
        self.assertEqual(requests, [True])
        self.assertFalse(self.view.isFullScreen())
        self.assertEqual(closes, [])
        _press(self.view, Qt.Key.Key_Escape)
        self.assertEqual(closes, [True])

    def test_space_closes_the_open_shortcut_guide_first(self) -> None:
        self.load()
        self.guide_state["open"] = True
        closes: list[bool] = []
        self.view.close_requested.connect(lambda: closes.append(True))
        _press(self.view, Qt.Key.Key_Space)
        self.assertFalse(self.guide_state["open"])
        self.assertEqual(closes, [])

    def test_shift_space_requests_the_preview_with_time_and_path(self) -> None:
        self.load()
        self.view.set_time(30.0)
        requests: list[bool] = []
        self.view.preview_requested.connect(lambda: requests.append(True))
        _press(self.view, Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(requests, [True])
        self.assertAlmostEqual(self.view.position_sec, 30.0)
        self.assertEqual(self.view.source_path, self.source)

    def test_fullscreen_key_requests_the_parent_window(self) -> None:
        self.load()
        requests: list[bool] = []
        self.view.fullscreen_requested.connect(lambda: requests.append(True))
        _press(self.view, Qt.Key.Key_F)
        self.assertEqual(requests, [True])

    def test_auto_hide_is_blocked_while_menu_or_editor_is_open(self) -> None:
        self.load()
        self.assertTrue(self.view._can_auto_hide())
        self.view._top.target_menu.popup(QPoint(10, 10))
        _APP.processEvents()
        self.assertFalse(self.view._can_auto_hide())
        self.view._top.target_menu.close()
        self.guide_state["open"] = True
        self.assertFalse(self.view._can_auto_hide())
        self.guide_state["open"] = False
        self.assertTrue(self.view._can_auto_hide())

    def test_h_key_collapses_and_reveals_the_top_bar(self) -> None:
        self.load()
        _press(self.view, Qt.Key.Key_H)
        self.assertTrue(self.view._top.is_collapsed())
        self.view._top.note_mouse_activity(QPoint(10, 10))
        self.assertTrue(self.view._top.is_overlay_visible())
        _press(self.view, Qt.Key.Key_H)
        self.assertFalse(self.view._top.is_collapsed())

    def test_escape_in_the_zoom_input_restores_the_value_and_the_focus(self) -> None:
        """배율 입력에서 Esc를 누르면 값이 되돌아가고 뷰가 다시 단축키를 받는지 검증"""
        self.load()
        top = self.view._top
        self.view.set_zoom_preset("1")
        top.zoom_input.setValue(250)
        self.assertTrue(activate_and_focus(top.zoom_input))
        QApplication.sendEvent(
            top.zoom_input, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        )
        self.assertTrue(wait_until(lambda: not top.zoom_input.hasFocus()))
        self.assertEqual(top.zoom_input.value(), 100)
        self.assertAlmostEqual(self.view._canvas.scale(), 1.0)
        self.assertTrue(top.zoom_buttons["1"].isChecked())
        requests: list[bool] = []
        self.view.preview_requested.connect(lambda: requests.append(True))
        _press(self.view, Qt.Key.Key_Space, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(requests, [True])



    def test_top_bar_menu_choice_updates_the_canvas_and_reports_it(self) -> None:
        """상단 바 메뉴에서 고른 확대 표시 방식이 캔버스에 넘어가고 부모 창에 알려지는지 검증"""
        changes: list[str] = []
        view = FrameCompareView(
            self.extractor,
            lambda: 5,
            lambda: self.shortcuts,
            lambda: False,
            lambda: False,
            magnify_filter=lambda: "bicubic",
            on_magnify_filter_changed=changes.append,
        )
        self.addCleanup(view.deleteLater)
        action = next(a for a in view._top.magnify_menu.actions() if a.data() == "nearest")
        action.trigger()
        self.assertEqual(changes, ["nearest"])
        self.assertEqual(view.magnify_filter(), "nearest")
        self.assertEqual(view._canvas.magnify_filter(), "nearest")

    def test_sync_magnify_filter_reads_the_parent_value(self) -> None:
        """설정 팝업에서 바뀐 값이 뷰를 다시 만들지 않고 캔버스와 메뉴 체크에 반영되는지 검증"""
        state = {"value": "bicubic"}
        view = FrameCompareView(
            self.extractor,
            lambda: 5,
            lambda: self.shortcuts,
            lambda: False,
            lambda: False,
            magnify_filter=lambda: state["value"],
        )
        self.addCleanup(view.deleteLater)
        self.assertEqual(view._canvas.magnify_filter(), "bicubic")
        state["value"] = "lanczos"
        view.sync_magnify_filter()
        self.assertEqual(view._canvas.magnify_filter(), "lanczos")
        checked = [a.data() for a in view._top.magnify_menu.actions() if a.isChecked()]
        self.assertEqual(checked, ["lanczos"])


class PlaybackTests(_ViewCase):
    """재생 단축키, 일시중지 정밀 프레임, 재생 중 이동, 끝 도달, 정리"""

    def setUp(self) -> None:
        self.fake_engine = _FakeEngine()
        super().setUp()
        self.engine = self.fake_engine
        assert self.engine is not None

    def test_load_session_loads_the_engine_at_the_session_time(self) -> None:
        self.load()
        self.assertEqual(self.engine.loaded["original_path"], self.source)
        self.assertEqual(self.engine.loaded["compared_path"], self.result)
        self.assertIsNone(self.engine.loaded["tier_key"])
        self.assertEqual(self.engine.loaded["position_ms"], 10_000)

    def test_load_session_passes_the_configured_scale_algorithm_to_playback(self) -> None:
        """세션의 축소 보간 방식을 재생 엔진 로드에 넘기는지 검증"""
        self.load(scale_algorithm="lanczos")
        self.assertEqual(self.engine.loaded["scale_algorithm"], "lanczos")

    def test_result_comparison_crops_the_original_for_extraction_and_playback(self) -> None:
        """결과 비교가 기록된 활성 화면 크롭을 정밀 프레임과 원본 재생에 넘기는지 검증"""
        active = ActiveFrame(1216, 2160, 1312, 0)
        self.load(active_frame=active, result_crop=active)
        self.assertEqual(self.extractor.crops[-1], (active, None))
        self.assertEqual(self.engine.loaded["crop"], active)
        self.view.set_target("1080p")
        _wait(self.view)
        self.assertEqual(self.extractor.crops[-1], (active, active))
        self.assertEqual(self.engine.loaded["crop"], active)

    def test_legacy_result_without_a_crop_keeps_the_original_full_frame(self) -> None:
        """crop 필터가 없는 과거 결과는 원본을 자르지 않고, 축소 비교만 활성 화면을 쓰는지 검증"""
        active = ActiveFrame(1216, 2160, 1312, 0)
        self.load(active_frame=active)
        self.assertEqual(self.extractor.crops[-1], (None, None))
        self.assertIsNone(self.engine.loaded["crop"])
        self.view.set_target("1080p")
        _wait(self.view)
        self.assertEqual(self.extractor.crops[-1], (active, active))
        self.assertEqual(self.engine.loaded["crop"], active)

    def test_k_starts_and_pauses_keeping_the_current_position(self) -> None:
        self.load()
        _press(self.view, Qt.Key.Key_K)
        self.assertIn("play", self.engine.calls)
        self.assertTrue(self.view.is_playing)
        self.view.set_time(50.0)
        self.assertIn("seek", self.engine.calls)
        self.engine.position = 50_000
        _press(self.view, Qt.Key.Key_K)
        self.assertIn("pause", self.engine.calls)
        self.assertAlmostEqual(self.view.position_sec, 50.0)

    def test_pause_requests_a_precise_frame(self) -> None:
        self.load()
        self.engine.playing = True
        self.engine.position = 12_000
        with mock.patch.object(self.view, "_request_precise_frame") as request:
            self.view.toggle_playback()
        request.assert_called_once()

    def test_step_keys_pause_before_moving(self) -> None:
        self.load()
        self.engine.playing = True
        _press(self.view, Qt.Key.Key_Period)
        self.assertIn("pause", self.engine.calls)
        self.assertAlmostEqual(self.view.position_sec, 10.0 + 1 / 30)

    def test_rate_and_mute_keys_update_the_engine_and_report(self) -> None:
        self.load()
        rates: list[float] = []
        mutes: list[bool] = []
        self.view.rate_changed.connect(rates.append)
        self.view.mute_toggled.connect(mutes.append)
        _press(self.view, Qt.Key.Key_BracketRight)
        _press(self.view, Qt.Key.Key_BracketLeft)
        _press(self.view, Qt.Key.Key_Backslash)
        _press(self.view, Qt.Key.Key_M)
        self.assertEqual(rates, [1.25, 1.0, 1.0])
        self.assertEqual(self.engine.rate_value, 1.0)
        self.assertEqual(mutes, [True])
        self.assertTrue(self.engine.muted_value)

    def test_shared_settings_are_applied_to_the_engine(self) -> None:
        self.load()
        self.view.set_playback_rate(2.5)
        self.view.set_audio(35, True)
        self.assertEqual(self.engine.rate_value, 2.5)
        self.assertEqual(self.engine.volume, 35)
        self.assertTrue(self.engine.muted_value)

    def test_target_change_while_playing_keeps_playing(self) -> None:
        self.load()
        self.engine.playing = True
        self.view.set_target("1080p")
        self.assertEqual(self.engine.loaded["tier_key"], "1080p")
        self.assertIn("play", self.engine.calls)

    def test_playback_frames_and_position_update_the_view(self) -> None:
        self.load()
        image = QImage(40, 20, QImage.Format.Format_RGB32)
        image.fill(QColor("#00FF00"))
        self.engine.playing = True
        self.engine.frames_ready.emit(
            FramePair(FramePayload.of_image(image), FramePayload.of_image(image))
        )
        self.assertIsNotNone(self.view._canvas._compared)
        self.engine.position_changed.emit(20_000)
        self.assertAlmostEqual(self.view.position_sec, 20.0)
        self.engine.frames_ready.emit("잘못된 값")
        self.engine.playing = False
        self.engine.position_changed.emit(30_000)
        self.assertAlmostEqual(self.view.position_sec, 20.0)

    def test_playback_pair_crop_is_passed_to_the_canvas(self) -> None:
        """재생 짝의 원본 사각형을 캔버스에 그대로 넘겨, 잘라 복사하지 않고 그 영역만 그리는지 검증"""
        self.load()
        image = QImage(160, 90, QImage.Format.Format_RGB32)
        image.fill(QColor("#00FF00"))
        crop = QRect(20, 10, 80, 45)
        payload = FramePayload.of_image(image)
        self.engine.frames_ready.emit(FramePair(payload, payload, crop))
        canvas = self.view._canvas
        self.assertEqual(canvas._original_crop, crop)
        # - 크롭 80x45가 기준이면 맞춤 배율이 그 크기로 화면을 채움
        self.assertAlmostEqual(canvas.scale(), min(canvas.width() / 80, canvas.height() / 45))

    def test_playback_frames_keep_margin_display_with_the_outline_off(self) -> None:
        """영상 테두리를 꺼도 결과 비교 재생 프레임이 원본 전체와 활성 화면 사각형을 유지하는지 검증"""
        small = ActiveFrame(20, 10, 10, 5)
        self.load(active_frame=small, result_crop=small)
        self.assertEqual(self.engine.loaded["crop"], small)
        original = QImage(40, 20, QImage.Format.Format_RGB32)
        original.fill(QColor("#FF0000"))
        compared = QImage(40, 20, QImage.Format.Format_RGB32)
        compared.fill(QColor("#0000FF"))
        crop = QRect(10, 5, 20, 10)
        self.engine.frames_ready.emit(
            FramePair(
                FramePayload.of_image(original),
                FramePayload.of_image(compared),
                crop,
            )
        )
        canvas = self.view._canvas
        self.assertEqual(canvas._original_crop, crop)
        self.assertTrue(canvas._viewport.margin_mode())
        self.assertAlmostEqual(canvas.scale(), min(canvas.width() / 20, canvas.height() / 10))

    def test_still_frames_reach_the_canvas_without_a_source_rect(self) -> None:
        """정밀 추출 프레임은 이미 잘려 있으므로 캔버스에 사각형 없이 그대로 가는지 검증"""
        self.load()
        image = QImage(40, 20, QImage.Format.Format_RGB32)
        image.fill(QColor("#FF0000"))
        self.view._apply_frames(FramePayload.of_image(image), FramePayload.of_image(image))
        self.assertIsNone(self.view._canvas._original_crop)

    def test_playback_and_still_frames_reach_the_same_reference_state(self) -> None:
        """같은 논리 프레임이면 재생 프레임과 정지 프레임이 캔버스에서 같은 기준 크기, 배율을 내는지 검증"""
        self.load()
        full = QImage(80, 45, QImage.Format.Format_RGB32)
        full.fill(QColor("#FF0000"))
        compared = QImage(80, 45, QImage.Format.Format_RGB32)
        compared.fill(QColor("#0000FF"))
        self.engine.frames_ready.emit(
            FramePair(
                FramePayload.of_frame(QVideoFrame(full)),
                FramePayload.of_frame(QVideoFrame(compared)),
            )
        )
        playback_scale = self.view._canvas.scale()
        playback_original = self.view._canvas._original
        assert playback_original is not None
        self.assertTrue(playback_original.is_frame())
        self.assertIsNone(self.view._canvas._original_crop)
        # - 80x45가 기준이라 맞춤 배율이 그 크기로 화면을 채움
        canvas = self.view._canvas
        self.assertAlmostEqual(playback_scale, min(canvas.width() / 80, canvas.height() / 45))
        # - 정밀 추출은 이미 잘린 프레임을 그대로 넘기므로 재생 쌍과 같은 기준과 배율이어야 함
        self.view._on_frames_extracted(
            ExtractOutcome(
                1,
                ExtractedFrames(
                    original_bytes=_ORIGINAL_BYTES,
                    compared_bytes=_COMPARED_BYTES,
                    original_frame=DecodedFrame(
                        width=80, height=45, bytes_per_line=240, data=bytes([255, 0, 0]) * (80 * 45)
                    ),
                    compared_frame=DecodedFrame(
                        width=80, height=45, bytes_per_line=240, data=bytes([0, 0, 255]) * (80 * 45)
                    ),
                ),
            )
        )
        still_original = self.view._canvas._original
        assert still_original is not None
        self.assertFalse(still_original.is_frame())
        self.assertIsNone(self.view._canvas._original_crop)
        self.assertAlmostEqual(self.view._canvas.scale(), playback_scale)

    def test_wrong_playback_payload_is_ignored_without_raising(self) -> None:
        """재생 프레임 신호에 엉뚱한 값이 와도 캔버스 상태를 건드리지 않는지 검증"""
        self.load()
        before = self.view._canvas._original
        self.engine.frames_ready.emit("잘못된 값")
        self.engine.frames_ready.emit(FramePayload.of_image(QImage(40, 20, QImage.Format.Format_RGB32)))
        self.assertIs(self.view._canvas._original, before)

    def test_playing_state_is_reported_to_the_parent(self) -> None:
        states: list[bool] = []
        self.view.playing_changed.connect(states.append)
        self.view.start_playback()
        self.view.pause_playback()
        self.assertEqual(states, [True, False])

    def test_end_of_media_keeps_the_last_position(self) -> None:
        self.load()
        self.engine.end_reached.emit()
        self.assertAlmostEqual(self.view.position_sec, 100.0)
        self.assertEqual(self.view._top.meta.time.text(), "시점 01:40.000")

    def test_playback_failure_shows_overlay_and_restores_start_position(self) -> None:
        """재생 실패는 시작 시점을 유지한 채 전용 제목과 안내 문구를 오버레이로 표시"""
        self.load()
        _press(self.view, Qt.Key.Key_K)
        self.engine.position_changed.emit(40_000)
        self.engine.playing_changed.emit(False)
        message = playback_failure_message(PlaybackFailure.NO_FRAMES)
        self.engine.playback_failed.emit(message)
        self.assertFalse(self.view._stage.overlay.isHidden())
        self.assertEqual(self.view._stage.title.text(), layout.PLAYBACK_ERROR_TITLE)
        self.assertEqual(self.view._stage.body.text(), message)
        self.assertAlmostEqual(self.view.position_sec, 10.0)
        self.assertEqual(self.view._top.meta.time.text(), "시점 00:10.000")

    def test_target_change_while_playing_restores_failure_to_current_position(self) -> None:
        """재생 중 대상을 바꾼 뒤 실패하면 바꾼 때 위치로 되돌림"""
        self.load()
        _press(self.view, Qt.Key.Key_K)
        self.engine.position_changed.emit(20_000)
        self.view.set_target("1080p")
        self.engine.playback_failed.emit(playback_failure_message(PlaybackFailure.NO_FRAMES))
        self.assertAlmostEqual(self.view.position_sec, 20.0)
        self.assertEqual(self.view._top.meta.time.text(), "시점 00:20.000")

    def test_stop_playback_stops_the_engine_and_releases_the_extraction(self) -> None:
        self.load()
        self.engine.playing = True
        self.view.stop_playback()
        self.assertIn("stop", self.engine.calls)
        self.assertFalse(self.view._extraction.busy)
        self.assertGreaterEqual(self.extractor.released, 1)

    def test_duration_is_reported_after_loading(self) -> None:
        durations: list[float] = []
        self.view.duration_changed.connect(durations.append)
        self.load()
        self.assertEqual(durations, [100.0])

    def test_canvas_paint_cost_reaches_the_engine(self) -> None:
        """캔버스가 알린 그리기 시간이 재생 엔진으로 전달되는지 검증"""
        self.view._canvas.frame_painted.emit(0.030)
        self.assertEqual(self.engine.paint_costs, [0.030])



class ErrorAndThreadTests(_ViewCase):
    """원인별 오류 표시, 지연 결과 폐기와 종료 시 취소, 로딩 배지"""

    def test_file_missing_and_execution_errors_use_different_bodies(self) -> None:
        self.extractor.failure = FrameCompareFileMissing("파일이 이동되었거나 삭제되었는지 확인해 주세요.")
        self.load()
        self.assertEqual(self.view._stage.title.text(), layout.ERROR_TITLE)
        self.assertEqual(
            self.view._stage.body.text(), "파일이 이동되었거나 삭제되었는지 확인해 주세요."
        )
        self.extractor.failure = FrameCompareExecutionError(
            "FFmpeg로 프레임을 추출하지 못했습니다: boom"
        )
        self.view.set_time(20.0)
        self.view._request_precise_frame()
        _wait(self.view)
        self.assertIn("boom", self.view._stage.body.text())
        self.extractor.failure = None
        self.view.set_time(30.0)
        self.view._request_precise_frame()
        _wait(self.view)
        self.assertTrue(self.view._stage.overlay.isHidden())

    def test_loading_overlay_uses_the_approved_text_when_no_frame(self) -> None:
        view = self.make_view(_Extractor())
        view._show_loading()
        self.assertFalse(view._stage.overlay.isHidden())
        self.assertEqual(view._stage.title.text(), "프레임을 불러오는 중...")
        self.assertEqual(view._stage.body.text(), "")

    def test_loading_after_a_frame_shows_only_the_pill(self) -> None:
        """프레임이 있는 상태에서는 전체 오버레이 대신 알약 배지만 쓰는지 검증"""
        self.load()
        self.view._show_loading()
        self.assertTrue(self.view._stage.overlay.isHidden())
        self.assertTrue(self.view._stage.pill.isHidden())
        self.view._status.reveal()
        self.assertFalse(self.view._stage.pill.isHidden())
        self.assertTrue(self.view._stage.overlay.isHidden())
        self.view._hide_overlay()
        self.assertTrue(self.view._stage.pill.isHidden())

    def test_raw_rgb_frames_from_the_memory_decoder_are_shown(self) -> None:
        """BMP 바이트 없이 RGB24 프레임만 와도 캔버스에 픽셀 그대로 표시하는지 검증"""
        frame = DecodedFrame(
            width=2, height=1, bytes_per_line=6, data=bytes([255, 0, 0, 0, 255, 0])
        )

        class _Raw(_Extractor):
            def extract_pair(
                self,
                original: FrameSource,
                compared: FrameSource,
                *,
                time_sec: float,
                frame_width: int,
                frame_height: int,
                cancel_event: threading.Event,
            ) -> ExtractedFrames:
                del original, compared, time_sec, frame_width, frame_height, cancel_event
                return ExtractedFrames(
                    original_bytes=b"",
                    compared_bytes=b"",
                    original_frame=frame,
                    compared_frame=frame,
                )

        view = self.make_view(_Raw())
        view.load_session(self.session())
        _wait(view)
        image = view._canvas._original
        self.assertIsNotNone(image)
        assert image is not None and image.image is not None
        self.assertEqual(image.image.pixelColor(0, 0).name(), "#ff0000")
        self.assertEqual(image.image.pixelColor(1, 0).name(), "#00ff00")

    def test_unreadable_frame_bytes_show_a_decode_error(self) -> None:
        class _Broken(_Extractor):
            def extract_pair(
                self,
                original: FrameSource,
                compared: FrameSource,
                *,
                time_sec: float,
                frame_width: int,
                frame_height: int,
                cancel_event: threading.Event,
            ) -> ExtractedFrames:
                del original, compared, time_sec, frame_width, frame_height, cancel_event
                return ExtractedFrames(
                    original_bytes=b"not an image", compared_bytes=b"not an image"
                )

        view = self.make_view(_Broken())
        view.load_session(self.session())
        _wait(view)
        self.assertEqual(view._stage.title.text(), layout.ERROR_TITLE)
        self.assertEqual(view._stage.body.text(), "추출한 프레임 이미지를 읽지 못했습니다.")

    def test_malformed_outcomes_are_ignored(self) -> None:
        self.load()
        before = self.view._canvas._original
        self.view._on_frames_extracted("잘못된 값")
        self.view._on_extraction_failed("잘못된 값")
        self.view._on_frames_extracted(ExtractOutcome(1, None))
        self.assertIs(self.view._canvas._original, before)



    def test_stop_playback_cancels_a_running_extraction(self) -> None:
        started = threading.Event()
        cancelled: list[bool] = []

        class _Blocking(_Extractor):
            def extract_pair(
                self,
                original: FrameSource,
                compared: FrameSource,
                *,
                time_sec: float,
                frame_width: int,
                frame_height: int,
                cancel_event: threading.Event,
            ) -> ExtractedFrames:
                del original, compared, time_sec, frame_width, frame_height
                started.set()
                cancel_event.wait(_WAIT_SECONDS)
                cancelled.append(cancel_event.is_set())
                raise InterruptedError("취소")

        view = self.make_view(_Blocking())
        view.load_session(self.session())
        self.assertTrue(wait_until(started.is_set, timeout_ms=int(_WAIT_SECONDS * 1000)))
        view.stop_playback()
        self.assertFalse(view._extraction.busy)
        self.assertTrue(cancelled)


class ThemeAndLayoutTests(_ViewCase):
    """다크 시네마 스타일과 상단 바 구성"""

    def test_theme_applies_the_canvas_and_top_bar_palette(self) -> None:
        self.load()
        self.view.apply_theme(LIGHT_PALETTE)
        self.assertIs(self.view._canvas._palette, LIGHT_PALETTE)
        self.assertFalse(self.view._top.collapse_button.icon().isNull())

    def test_top_bar_has_two_rows_and_no_extra_score_row(self) -> None:
        self.load()
        self.assertTrue(self.view._top.score.parent() is not None)
        self.assertIsNone(self.view.findChild(QLabel, "CompareScore"))
        self.assertIsNone(self.view.findChild(QLabel, "CompareShortcuts"))
        self.assertEqual(self.view._top.collapse_button.accessibleName(), "조작 바 접기")

    def test_zoom_input_has_a_visible_inner_editor(self) -> None:
        """전역 입력 규칙이 겹쳐도 배율 숫자 칸이 최소 높이를 갖는지 검증"""
        self.load()
        spin = self.view._top.zoom_input
        editor = spin.lineEdit()
        self.assertIsNotNone(editor)
        assert editor is not None
        self.assertGreaterEqual(editor.sizeHint().height(), editor.fontMetrics().height())
        self.assertGreaterEqual(spin.sizeHint().height(), spin.fontMetrics().height())

    def test_minimum_width_fits_the_default_font(self) -> None:
        self.load()
        self.view.resize(720, 520)
        _APP.processEvents()
        self.assertLessEqual(self.view.minimumSizeHint().width(), 720)


class ShortcutSyncTests(_ViewCase):
    """단축키 변경이 상단 바 툴팁에 반영되는지"""

    def test_sync_shortcuts_updates_top_bar_tooltips(self) -> None:
        self.load(
            evaluation=make_eval(
                make_video(filename="video.mp4"),
                target_tier=RESOLUTION_TIER_BY_KEY["1080p"],
                target_width=1920,
                target_height=1080,
            )
        )
        self.view.set_target("720p")
        effective = dict(self.shortcuts)
        effective["compare.mode_split"] = "F2"
        effective["edit.undo"] = "Ctrl+Alt+Z"
        effective["manual_target.keep"] = "Ctrl+Shift+K"
        self.shortcuts.update(effective)
        self.view.sync_shortcuts(effective)
        _APP.processEvents()
        self.assertIn("[F2]", self.view._top.mode_buttons[MODE_SPLIT].toolTip())
        self.assertIn("[Ctrl+Alt+Z]", self.view._top.apply_output_button.toolTip())
        labels = [action.text() for action in self.view._top.output_menu.actions()]
        self.assertTrue(any("Ctrl+Shift+K" in label for label in labels))


class OutputControlTests(_ViewCase):
    """전후 비교 창 출력 해상도 드롭다운과 이 규격으로 지정 버튼"""

    def evaluation(self, **overrides: object) -> VideoEvaluation:
        """표 판정 결과 대역, 기본은 화질 분석에서 1080p 축소 후보가 나온 영상"""
        fields: dict[str, object] = {
            "target_tier": RESOLUTION_TIER_BY_KEY["1080p"],
            "target_width": 1920,
            "target_height": 1080,
            **overrides,
        }
        return make_eval(make_video(filename="video.mp4"), **fields)

    def test_without_a_report_the_output_controls_stay_disabled(self) -> None:
        self.load()
        top = self.view._top
        self.assertEqual(top.output_button.value_label.text(), "-")
        self.assertFalse(top.output_button.isEnabled())
        self.assertEqual(top.output_button.toolTip(), layout.OUTPUT_UNAVAILABLE_TIP)
        self.assertFalse(top.apply_output_button.isEnabled())
        self.assertEqual(top.apply_output_button.toolTip(), layout.APPLY_OUTPUT_NO_EVAL_TIP)
        self.view._apply_output("1080p")
        self.assertEqual(self.applied, [])

    def test_auto_output_shows_the_judged_tier_and_marks_the_candidate(self) -> None:
        """자동 판정 규격을 함께 보이고, 후보 규격과 단축키를 출력 메뉴에 표시하는지 검증"""
        self.load(evaluation=self.evaluation())
        top = self.view._top
        self.assertEqual(top.output_button.value_label.text(), "자동 (1080p)")
        labels = [action.text() for action in top.output_menu.actions()]
        marked = [label for label in labels if "(축소 후보)" in label]
        self.assertEqual(len(marked), 1)
        self.assertTrue(marked[0].startswith("1080p"))
        self.assertTrue(any("\t" in label for label in labels))
        self.assertFalse(top.apply_output_button.isEnabled())
        self.assertEqual(top.apply_output_button.toolTip(), layout.APPLY_OUTPUT_RESULT_TIP)

    def test_apply_button_writes_the_compared_tier_through_the_table(self) -> None:
        """이 규격으로 지정이 비교 중인 규격과 되돌리기 단축키를 안내하고 한 번에 적용하는지 검증"""
        ev = self.evaluation()
        self.load(evaluation=ev)
        self.view.set_target("720p")
        top = self.view._top
        self.assertTrue(top.apply_output_button.isEnabled())
        self.assertIn("720p", top.apply_output_button.toolTip())
        self.assertIn("[Ctrl+Z]", top.apply_output_button.toolTip())
        notices: list[str] = []
        self.view.notice_requested.connect(notices.append)
        top.apply_output_button.click()
        self.assertEqual(self.applied, [(ev, "720p")])
        self.assertEqual(notices, ["출력 해상도 지정: 720p"])
        self.assertEqual(top.output_button.value_label.text(), "720p")
        self.assertFalse(top.apply_output_button.isEnabled())
        self.assertEqual(
            top.apply_output_button.toolTip(),
            layout.APPLY_OUTPUT_SAME_TIP_TEMPLATE.format(tier="720p", reason="직접 지정"),
        )

    def test_keep_and_auto_values_from_the_menu_are_applied(self) -> None:
        """같은 값을 다시 고르면 요청하지 않고 축소 안 함과 자동은 그대로 지정하는지 검증"""
        ev = self.evaluation()
        self.load(evaluation=ev)
        self.view.set_target("720p")
        self.view._apply_output(None)
        self.view._apply_output(KEEP_RESOLUTION_KEY)
        self.view._apply_output(None)
        self.assertEqual(
            [value for _ev, value in self.applied], [KEEP_RESOLUTION_KEY, None]
        )
        self.assertEqual(self.view._top.output_button.value_label.text(), "자동")
        self.assertTrue(self.view._top.apply_output_button.isEnabled())

    def test_busy_table_keeps_the_previous_value(self) -> None:
        self.apply_result = False
        self.load(evaluation=self.evaluation())
        self.view.set_target("720p")
        notices: list[str] = []
        self.view.notice_requested.connect(notices.append)
        self.view._top.apply_output_button.click()
        self.assertEqual(notices, [view_module.OUTPUT_BUSY_NOTICE])
        self.assertEqual(self.view._top.output_button.value_label.text(), "자동 (1080p)")

    def test_blocked_rows_show_the_reason_and_ignore_the_button(self) -> None:
        self.load(evaluation=self.evaluation(smart_action=SmartAction.PASS_EXCEPTION))
        self.view.set_target("720p")
        top = self.view._top
        self.assertFalse(top.apply_output_button.isEnabled())
        self.assertEqual(top.apply_output_button.toolTip(), layout.APPLY_OUTPUT_BLOCKED_TIP)
        notices: list[str] = []
        self.view.notice_requested.connect(notices.append)
        self.view._apply_selected_target()
        self.assertEqual(notices, [view_module.OUTPUT_BLOCKED_NOTICE])
        self.assertEqual(self.applied, [])

    def test_manual_target_value_is_shown_and_disables_the_same_tier(self) -> None:
        self.load(evaluation=self.evaluation(manual_target="720p"))
        self.view.set_target("720p")
        self.assertEqual(self.view._top.output_button.value_label.text(), "720p")
        self.assertFalse(self.view._top.apply_output_button.isEnabled())
        self.assertEqual(
            self.view._top.apply_output_button.toolTip(),
            layout.APPLY_OUTPUT_SAME_TIP_TEMPLATE.format(tier="720p", reason="직접 지정"),
        )

    def test_auto_applied_tier_disables_the_same_tier_with_the_reason(self) -> None:
        """자동 판정으로 이미 같은 규격이면 사유와 함께 버튼을 비활성화하는지 검증"""
        self.load(evaluation=self.evaluation(downscale_reason=DownscaleReason.FRAME_ANALYSIS))
        self.view.set_target("1080p")
        self.assertFalse(self.view._top.apply_output_button.isEnabled())
        self.assertEqual(
            self.view._top.apply_output_button.toolTip(),
            layout.APPLY_OUTPUT_SAME_TIP_TEMPLATE.format(tier="1080p", reason="화질 분석 축소"),
        )

    def test_apply_on_the_result_target_does_nothing(self) -> None:
        self.load(evaluation=self.evaluation())
        self.view._apply_selected_target()
        self.assertEqual(self.applied, [])

    def test_output_menu_excludes_encode_designation(self) -> None:
        """비교 창 출력 드롭다운에는 `인코딩 지정` 항목이 없는지 검증"""
        from src.gui.menus.manual_target_menu import ENCODE_DESIGNATION_LABEL

        self.load(evaluation=self.evaluation())
        texts = [
            action.text().split("\t")[0]
            for action in self.view._top.output_menu.actions()
            if not action.isSeparator()
        ]
        self.assertNotIn(ENCODE_DESIGNATION_LABEL, texts)

    def test_encode_designation_target_shows_the_automatic_text(self) -> None:
        """직접 지정이 인코딩 지정 키면 출력 버튼이 자동 문구를 보이고, 규격 항목은 자동만 체크되는지 검증"""
        from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY
        from src.gui.menus.manual_target_menu import ENCODE_DESIGNATION_LABEL

        self.load(evaluation=self.evaluation(manual_target=ENCODE_DESIGNATION_KEY))
        top = self.view._top
        self.assertEqual(top.output_button.value_label.text(), "자동 (1080p)")
        checked = [
            action.text().split("\t")[0]
            for action in top.output_menu.actions()
            if action.isChecked()
        ]
        self.assertEqual(checked, ["자동"])
        self.assertNotIn(ENCODE_DESIGNATION_LABEL, [a.text() for a in top.output_menu.actions()])

    def test_auto_on_an_encode_designated_row_does_nothing(self) -> None:
        """직접 지정이 인코딩 지정이면 이미 자동으로 보이므로 자동 선택이 표를 지우지 않는지 검증"""
        from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY

        ev = self.evaluation(manual_target=ENCODE_DESIGNATION_KEY)
        self.load(evaluation=ev)
        notices: list[str] = []
        self.view.notice_requested.connect(notices.append)
        self.view._apply_output(None)
        self.assertEqual(self.applied, [])
        self.assertEqual(notices, [])
        self.assertEqual(self.view._evaluation, ev)

    def test_bitrate_fit_target_shows_the_applied_tier_and_hides_the_item(self) -> None:
        """비트레이트 맞춤 지정 영상은 적용 규격과 직접 지정 사유를 보이고, 고정 규격 메뉴에는 그 항목이 없는지 검증"""
        from src.core.resolution_tiers import BITRATE_FIT_KEY
        from src.gui.menus.manual_target_menu import MANUAL_TARGET_BITRATE_FIT_LABEL

        self.load(evaluation=self.evaluation(manual_target=BITRATE_FIT_KEY))
        top = self.view._top
        self.assertEqual(top.output_button.value_label.text(), "자동 (1080p)")
        texts = [
            action.text().split("\t")[0]
            for action in top.output_menu.actions()
            if not action.isSeparator()
        ]
        self.assertNotIn(MANUAL_TARGET_BITRATE_FIT_LABEL, texts)
        checked = [
            action.text().split("\t")[0]
            for action in top.output_menu.actions()
            if action.isChecked()
        ]
        self.assertEqual(checked, ["자동"])
        self.view.set_target("1080p")
        self.assertFalse(top.apply_output_button.isEnabled())
        self.assertEqual(
            top.apply_output_button.toolTip(),
            layout.APPLY_OUTPUT_SAME_TIP_TEMPLATE.format(tier="1080p", reason="직접 지정"),
        )

    def test_auto_on_a_tier_row_still_clears_the_manual_target(self) -> None:
        """직접 지정이 규격 키인 행에서는 자동 선택이 여전히 지정을 지우는지 검증"""
        ev = self.evaluation(manual_target="720p")
        self.load(evaluation=ev)
        self.view._apply_output(None)
        self.assertEqual(self.applied, [(ev, None)])
        updated = self.view._evaluation
        assert updated is not None
        self.assertIsNone(updated.manual_target)

    def test_open_output_menu_blocks_auto_hide(self) -> None:
        self.load(evaluation=self.evaluation())
        self.view._top.output_menu.popup(QPoint(10, 10))
        _APP.processEvents()
        self.assertFalse(self.view._can_auto_hide())
        self.assertTrue(self.view._top.close_open_menu())
        _APP.processEvents()
        self.assertTrue(self.view._can_auto_hide())

    def test_sync_report_matches_the_table_state(self) -> None:
        """표 재평가 결과가 출력 문구, 메뉴 체크, 지정 버튼 상태에 반영되는지 검증"""
        self.load(evaluation=self.evaluation())
        self.view.set_target("720p")
        self.view._apply_output("720p")
        self.assertEqual(self.view._top.output_button.value_label.text(), "720p")
        updated = make_eval(
            make_video(filename="video.mp4"),
            target_tier=RESOLUTION_TIER_BY_KEY["720p"],
            target_width=1280,
            target_height=720,
            downscale_reason=DownscaleReason.FRAME_ANALYSIS,
        )
        self.view.sync_report(make_report([updated]))
        self.assertEqual(self.view._top.output_button.value_label.text(), "자동 (720p)")
        self.assertFalse(self.view._top.apply_output_button.isEnabled())
        self.assertEqual(
            self.view._top.apply_output_button.toolTip(),
            layout.APPLY_OUTPUT_SAME_TIP_TEMPLATE.format(tier="720p", reason="화질 분석 축소"),
        )
        checked = [
            action.text() for action in self.view._top.output_menu.actions() if action.isChecked()
        ]
        self.assertEqual(len(checked), 1)
        self.assertTrue(checked[0].startswith("자동"))

    def test_cross_tier_sync_reenables_the_apply_button(self) -> None:
        """표에서 직접 지정이 다른 규격으로 바뀌면 지정 버튼이 다시 활성화되는지 검증"""
        self.load(evaluation=self.evaluation(manual_target="1080p"))
        self.view.set_target("720p")
        self.assertTrue(self.view._top.apply_output_button.isEnabled())
        self.view.sync_evaluation(self.evaluation(manual_target="720p"))
        self.assertFalse(self.view._top.apply_output_button.isEnabled())
        self.assertEqual(self.view._top.output_button.value_label.text(), "720p")

    def test_dropdown_tier_change_through_host_refresh_keeps_the_selected_tier(self) -> None:
        """드롭다운에서 규격을 바꾼 뒤 하위 폴더 논리 파일명의 재평가 결과가 와도 출력 문구와 버튼 상태가 맞는지 검증"""
        from src.gui.menus.manual_target_menu import tier_menu_label

        nested_source = os.path.join(self.tmp.name, "nested", "video.mp4")
        os.makedirs(os.path.dirname(nested_source), exist_ok=True)
        with open(nested_source, "wb") as handle:
            handle.write(b"x")
        nested_video = make_video(filename="nested/video.mp4")
        ev = make_eval(
            nested_video,
            target_tier=RESOLUTION_TIER_BY_KEY["1080p"],
            target_width=1920,
            target_height=1080,
        )
        self.view.load_session(
            self.session(evaluation=ev, source_path=nested_source, filename="video.mp4")
        )
        _wait(self.view)
        self.view.set_target("720p")
        pending: list[VideoEvaluation] = []

        def fake_host(current: VideoEvaluation, value: str | None) -> bool:
            self.applied.append((current, value))
            tier = RESOLUTION_TIER_BY_KEY["900p"]
            pending.append(
                make_eval(
                    current.video,
                    manual_target=value,
                    target_tier=tier,
                    target_width=1600,
                    target_height=900,
                    downscale_reason=DownscaleReason.MANUAL,
                )
            )
            return True

        self.view._apply_manual_target = fake_host
        action = next(
            a
            for a in self.view._top.output_menu.actions()
            if a.text().split("\t")[0] == tier_menu_label(RESOLUTION_TIER_BY_KEY["900p"])
        )
        action.trigger()
        top = self.view._top
        self.assertEqual(self.applied[-1][1], "900p")
        self.assertEqual(top.output_button.value_label.text(), "900p")
        self.assertTrue(top.apply_output_button.isEnabled())
        self.assertIn("720p", top.apply_output_button.toolTip())
        self.view.sync_report(make_report(pending, root_dir=self.tmp.name))
        self.assertEqual(top.output_button.value_label.text(), "900p")
        self.assertNotEqual(top.output_button.value_label.text(), "-")
        self.assertTrue(top.apply_output_button.isEnabled())
        self.assertIn("720p", top.apply_output_button.toolTip())

    def test_report_without_the_compared_video_keeps_the_current_output_state(self) -> None:
        """재평가 리포트에 비교 중인 영상이 없으면 출력 문구를 빈 값으로 바꾸지 않고 유지하는지 검증"""
        self.load(evaluation=self.evaluation())
        self.view.sync_report(
            make_report(
                [make_eval(make_video(filename="other.mp4"))],
                root_dir=self.tmp.name,
            )
        )
        self.assertEqual(self.view._top.output_button.value_label.text(), "자동 (1080p)")
        self.assertFalse(self.view._top.apply_output_button.isEnabled())


class CompareTopBarStateTests(GuiTestCase):
    """비교 뷰가 저장된 상단 조작 바 접힘 상태를 적용하고 변경을 저장 쪽에 알리는지"""

    def test_initial_collapsed_state_is_restored_and_h_toggle_is_reported(self) -> None:
        changes: list[bool] = []
        view = FrameCompareView(
            _Extractor(),
            lambda: 5,
            lambda: DEFAULT_SHORTCUTS,
            lambda: False,
            lambda: False,
            collapsed=True,
            on_collapsed_changed=changes.append,
        )
        self.addCleanup(view.deleteLater)
        self.assertTrue(view._top.is_collapsed())
        self.assertEqual(changes, [])
        self.assertTrue(_press(view, Qt.Key.Key_H))
        self.assertFalse(view._top.is_collapsed())
        self.assertEqual(changes, [False])

    def test_toggle_is_announced_to_the_window_with_the_canvas_to_watch(self) -> None:
        """접힘 상태가 바뀌면 창에 알리고, 마우스를 읽을 영상 위젯을 내줌"""
        view = FrameCompareView(
            _Extractor(), lambda: 5, lambda: DEFAULT_SHORTCUTS, lambda: False, lambda: False
        )
        self.addCleanup(view.deleteLater)
        announced: list[bool] = []
        view.controls_collapsed_changed.connect(announced.append)
        self.assertFalse(view.controls_collapsed)
        self.assertTrue(_press(view, Qt.Key.Key_H))
        self.assertTrue(view.controls_collapsed)
        self.assertEqual(announced, [True])
        self.assertIs(view.stage_canvas, view._canvas)


if __name__ == "__main__":
    unittest.main(verbosity=2)


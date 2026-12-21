"""전후 비교 재생 엔진 검증: 드리프트 판정, 축소 왕복 이미지, 재생 전이, 프레임 쌍, 위치 보정

- 실제 미디어 대신 합성 QImage와 QVideoFrame, 임시 더미 파일로 확인
"""

import os
import tempfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSize
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtMultimedia import QMediaPlayer, QtVideo, QVideoFrame, QVideoFrameFormat
from PyQt6.QtWidgets import QApplication

from src.core.models import ActiveFrame
from src.gui.compare.frame_compare_playback_rules import (
    MIN_RENDER_INTERVAL_SEC,
    PAIR_BUFFER_FRAMES,
    RENDER_COST_SAFETY,
    RENDER_STEP_FPS,
    SYNC_RATE_NUDGE_RATIO,
)
from src.gui.compare.frame_compare_player import (
    ComparePlaybackEngine,
    FramePair,
    FramePayload,
    crop_active_frame,
    frame_display_size,
)
from src.gui.playback_failure import PlaybackFailure, playback_failure_message
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])

# - 30fps 원본 한 프레임의 마이크로초. 합성 프레임 시각을 실제 재생과 같게 맞춤
_FRAME_US = 33_333
# - 결과 파일이 같은 화면을 원본보다 늦은 시각으로 싣는 차(실측 5.8ms)
_ENCODE_OFFSET_US = 5_800


def _image(width: int = 320, height: int = 180, color: str = "#FF0000") -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    return image


def _counter_frame(index: int, width: int = 64, height: int = 36) -> QVideoFrame:
    """프레임 번호를 좌상단 색에 실은 합성 프레임. 시작 시각도 번호에 맞춤"""
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(index % 256, index // 256, 0))
    frame = QVideoFrame(image)
    frame.setStartTime(index * _FRAME_US)
    return frame


def _counter(image: QImage) -> int:
    """합성 프레임에 실린 번호를 읽음"""
    color = image.pixelColor(0, 0)
    return color.red() + color.green() * 256


def _payload_image(payload: FramePayload) -> QImage:
    """페이로드를 픽셀을 읽을 수 있는 이미지로 풀어냄, 프레임은 시험에서만 변환"""
    if payload.image is not None:
        return payload.image
    assert payload.frame is not None
    return payload.frame.toImage()


def _rotated_frame(
    width: int = 3840, height: int = 2160, rotation: QtVideo.Rotation = QtVideo.Rotation.Clockwise90
) -> QVideoFrame:
    """회전 메타데이터가 붙은 디코딩 프레임. 휴대폰 세로 영상이 저장 크기와 다르게 보이는 상황"""
    fmt = QVideoFrameFormat(QSize(width, height), QVideoFrameFormat.PixelFormat.Format_NV12)
    fmt.setRotation(rotation)
    return QVideoFrame(fmt)


def _sixty_fps_frame(index: int, width: int = 64, height: int = 36) -> QVideoFrame:
    """60fps 원본 한 장. 시작 시각을 1/60초 간격으로 맞춤"""
    frame = _counter_frame(index, width, height)
    frame.setStartTime(round(index * 1_000_000 / 60))
    return frame


def _sixty_fps_offset_frame(index: int, offset_us: int = 0, width: int = 64, height: int = 36) -> QVideoFrame:
    """60fps 원본 한 장. 시작 시각을 1/60초 간격에 `offset_us`만큼 더해 맞춤"""
    frame = _counter_frame(index, width, height)
    frame.setStartTime(round(index * 1_000_000 / 60) + offset_us)
    return frame


def _frame_counters(pair: FramePair) -> tuple[int, int]:
    """짝에 실린 두 프레임의 번호를 픽셀에서 읽음"""
    assert pair.original.frame is not None
    assert pair.compared.frame is not None
    return _counter(pair.original.frame.toImage()), _counter(pair.compared.frame.toImage())


def _timed_frame(start_us: int, width: int = 64, height: int = 36) -> QVideoFrame:
    """시작 시각만 지정한 합성 프레임. 동기화 판정의 양쪽 시각 차를 직접 만듦"""
    frame = _counter_frame(0, width, height)
    frame.setStartTime(start_us)
    return frame


class _Clock:
    """time.monotonic을 대신하는 시험용 시계"""

    def __init__(self, start: float = 100.0) -> None:
        self.value = start

    def now(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class EngineTests(GuiTestCase):
    """재생 엔진의 프레임 쌍, 상태 전이, 위치 보정, 공유 핸들 정리"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.original = os.path.join(self.root, "a.mp4")
        self.compared = os.path.join(self.root, "b.mp4")
        for path in (self.original, self.compared):
            with open(path, "wb") as handle:
                handle.write(b"x")
        self.engine = ComparePlaybackEngine()
        self.addCleanup(self.engine.deleteLater)
        # - 소스를 쥔 채 재생기를 파괴하면 Qt FFmpeg 백엔드가 접근 위반으로 죽으므로 먼저 비움
        self.addCleanup(self.engine.stop)
        self.frames: list[tuple[QImage, QImage]] = []
        self.pairs: list[FramePair] = []
        self.engine.frames_ready.connect(self._collect_pair)

    def _collect_pair(self, pair: object) -> None:
        assert isinstance(pair, FramePair)
        self.pairs.append(pair)
        self.frames.append((_payload_image(pair.original), _payload_image(pair.compared)))

    def _load(
        self,
        tier_key: str | None = "720p",
        *,
        crop: ActiveFrame | None = None,
        frame_width: int = 1600,
        frame_height: int = 900,
    ) -> None:
        self.engine.load(
            original_path=self.original,
            compared_path=self.compared,
            tier_key=tier_key,
            frame_width=frame_width,
            frame_height=frame_height,
            position_ms=0,
            crop=crop,
        )
        self.engine._last_render_at = 0.0
        self.engine._last_render_us = None

    def test_downscale_mode_emits_the_roundtrip_pair(self) -> None:
        self._load()
        self.engine._playing = True
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.assertEqual(len(self.frames), 1)
        self.assertEqual(self.frames[0][0].size(), self.frames[0][1].size())
        # - 축소 왕복은 이미 변환된 이미지를 실어 보내는 경로라 페이로드도 이미지
        self.assertFalse(self.pairs[0].original.is_frame())
        self.assertIsNotNone(self.pairs[0].original.image)

    def test_dual_mode_pair_carries_frames_not_converted_images(self) -> None:
        """두 파일 재생 짝이 변환된 이미지가 아니라 디코딩 프레임을 그대로 싣는지 검증"""
        self._load(None)
        self.engine._playing = True
        primary = QVideoFrame(_image(1600, 900))
        secondary = QVideoFrame(_image(1280, 720, "#00FF00"))
        self.engine._on_primary_frame(primary)
        self.engine._last_render_at = 0.0
        self.engine._last_render_us = None
        self.engine._on_secondary_frame(secondary)
        self.assertEqual(len(self.pairs), 1)
        pair = self.pairs[0]
        self.assertTrue(pair.original.is_frame())
        self.assertTrue(pair.compared.is_frame())
        self.assertIsNone(pair.original.image)
        self.assertIsNone(pair.compared.image)
        self.assertIs(pair.original.frame, self.engine._primary_frames[-1])
        self.assertIs(pair.compared.frame, self.engine._secondary_frames[-1])

    def test_rotated_frame_reports_its_display_size_not_the_stored_size(self) -> None:
        """회전이 붙은 프레임은 저장 크기가 아니라 화면에 나타나는 크기를 알려 주는지 검증

        - 세로로 찍은 휴대폰 영상은 저장이 3840x2160이어도 화면에는 2160x3840으로 나타남
        - 저장 크기를 쓰면 기준 크기가 어긋나 비교 프레임이 늘어나 그리기 비용이 커짐
        """
        frame = _rotated_frame()
        self.assertEqual((frame.width(), frame.height()), (3840, 2160))
        payload = FramePayload.of_frame(frame)
        self.assertEqual((payload.width(), payload.height()), (2160, 3840))
        self.assertEqual(payload.size(), QSize(2160, 3840))
        self.assertEqual(
            frame_display_size(frame),
            (frame.toImage().width(), frame.toImage().height()),
        )

    def test_unrotated_frame_display_size_matches_the_stored_size(self) -> None:
        """회전이 없으면 저장 크기를 그대로 쓰는지 검증"""
        frame = _rotated_frame(rotation=QtVideo.Rotation.None_)
        self.assertEqual(frame_display_size(frame), (3840, 2160))
        self.assertEqual(
            FramePayload.of_frame(frame).size(),
            QSize(frame.toImage().width(), frame.toImage().height()),
        )

    def test_half_turn_keeps_the_stored_size(self) -> None:
        """180도 회전은 폭과 높이를 바꾸지 않는지 검증"""
        frame = _rotated_frame(rotation=QtVideo.Rotation.Clockwise180)
        self.assertEqual(frame_display_size(frame), (3840, 2160))

    def test_quarter_turn_the_other_way_also_swaps(self) -> None:
        """270도 회전도 폭과 높이를 바꾸는지 검증"""
        frame = _rotated_frame(rotation=QtVideo.Rotation.Clockwise270)
        self.assertEqual(frame_display_size(frame), (2160, 3840))

    def test_pair_payload_reports_frame_and_image_sizes(self) -> None:
        """페이로드가 프레임과 이미지 모두에서 한 장 크기를 알려 주는지 검증"""
        frame_payload = FramePayload.of_frame(QVideoFrame(_image(1600, 900)))
        self.assertEqual((frame_payload.width(), frame_payload.height()), (1600, 900))
        self.assertEqual(frame_payload.size(), QSize(1600, 900))
        self.assertTrue(frame_payload.is_frame())
        image_payload = FramePayload.of_image(_image(320, 180))
        self.assertEqual((image_payload.width(), image_payload.height()), (320, 180))
        self.assertFalse(image_payload.is_frame())
        self.assertIs(FramePayload.coerce(None), None)
        coerced_image = FramePayload.coerce(_image(10, 10))
        assert coerced_image is not None
        self.assertFalse(coerced_image.is_frame())
        coerced_frame = FramePayload.coerce(QVideoFrame(_image(10, 10)))
        assert coerced_frame is not None
        self.assertTrue(coerced_frame.is_frame())
        same = FramePayload.of_frame(QVideoFrame(_image(10, 10)))
        self.assertIs(FramePayload.coerce(same), same)

    def test_downscale_mode_crops_the_active_region_before_the_roundtrip(self) -> None:
        """축소 재생도 잘라낸 활성 화면에서 왕복 프레임을 만드는지 검증"""
        self._load(crop=ActiveFrame(800, 450, 400, 200), frame_width=800, frame_height=450)
        self.engine._playing = True
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.assertEqual(len(self.frames), 1)
        original, compared = self.frames[0]
        self.assertEqual((original.width(), original.height()), (800, 450))
        self.assertEqual((compared.width(), compared.height()), (800, 450))

    def test_dual_mode_crops_only_the_primary_frame(self) -> None:
        """결과 파일과의 재생 비교는 원본에만 활성 화면 사각형을 붙이고 비교 프레임은 그대로 두는지 검증

        - 원본은 자르지 않고 넘기고 그릴 사각형만 함께 넘겨, 캔버스가 그 영역만 그리게 함
        """
        self._load(None, crop=ActiveFrame(800, 450, 400, 200), frame_width=800, frame_height=450)
        self.engine._playing = True
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.engine._last_render_at = 0.0
        self.engine._last_render_us = None
        self.engine._on_secondary_frame(QVideoFrame(_image(1216, 2160, "#00FF00")))
        self.assertEqual(len(self.pairs), 1)
        pair = self.pairs[0]
        self.assertEqual((pair.original.width(), pair.original.height()), (1600, 900))
        self.assertEqual((pair.compared.width(), pair.compared.height()), (1216, 2160))
        self.assertIsNotNone(pair.crop)
        crop = pair.crop
        assert crop is not None
        self.assertEqual((crop.x(), crop.y(), crop.width(), crop.height()), (400, 200, 800, 450))

    def test_dual_mode_without_a_crop_sends_no_source_rect(self) -> None:
        """활성 화면이 없거나 전체 프레임이면 원본 전체를 그리도록 사각형을 보내지 않는지 검증"""
        self._load(None)
        self.engine._playing = True
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.engine._last_render_at = 0.0
        self.engine._last_render_us = None
        self.engine._on_secondary_frame(QVideoFrame(_image(1280, 720)))
        self.assertIsNone(self.pairs[0].crop)

    def test_out_of_range_crop_keeps_the_original_frame_size(self) -> None:
        """범위를 벗어난 활성 화면 크롭이 들어와도 원본 프레임을 그대로 쓰는지 검증"""
        self._load(crop=ActiveFrame(800, 450, 1000, 700), frame_width=800, frame_height=450)
        self.engine._playing = True
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.assertEqual(len(self.frames), 1)
        original, compared = self.frames[0]
        self.assertEqual((original.width(), original.height()), (1600, 900))
        self.assertEqual((compared.width(), compared.height()), (800, 450))

    def test_crop_equal_to_the_frame_bounds_returns_the_same_image(self) -> None:
        """전체 프레임과 같은 크롭은 화소가 같으므로 복사 없이 받은 이미지를 그대로 돌려주는지 검증"""
        image = _image(1600, 900)
        self.assertIs(crop_active_frame(image, ActiveFrame(1600, 900)), image)
        self.assertIs(crop_active_frame(image, ActiveFrame(1600, 900, 0, 0)), image)

    def test_inner_crop_returns_a_cropped_copy(self) -> None:
        """프레임 안쪽 크롭은 요청 크기만 남긴 별도 이미지를 돌려주는지 검증"""
        image = _image(1600, 900)
        cropped = crop_active_frame(image, ActiveFrame(800, 450, 100, 200))
        self.assertIsNot(cropped, image)
        self.assertEqual((cropped.width(), cropped.height()), (800, 450))
        self.assertEqual(cropped.pixelColor(0, 0), image.pixelColor(100, 200))

    def test_reentrant_frame_keeps_only_the_latest(self) -> None:
        self._load()
        self.engine._playing = True
        sizes: list[tuple[int, int]] = []

        def collect(pair: object) -> None:
            assert isinstance(pair, FramePair)
            sizes.append((pair.original.width(), pair.original.height()))
            if len(sizes) == 1:
                self.engine._last_render_at = 0.0
                self.engine._last_render_us = None
                self.engine._on_primary_frame(QVideoFrame(_image(800, 450, "#0000FF")))

        self.engine.frames_ready.connect(collect)
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.assertEqual(sizes, [(1600, 900), (800, 450)])

    def test_frames_within_the_same_source_step_are_dropped(self) -> None:
        """같은 원본 시각 단계에 들어온 프레임은 변환 없이 버리는지 검증"""
        self._load()
        self.engine._playing = True
        self.engine._last_render_us = _FRAME_US
        self.engine._on_primary_frame(_counter_frame(1))
        self.assertEqual(self.frames, [])

    def test_frames_are_rendered_again_after_the_source_step(self) -> None:
        """원본 시각이 목표 단계만큼 진행한 프레임은 다시 화면에 넘기는지 검증"""
        self._load()
        self.engine._playing = True
        self.engine._last_render_us = 0
        self.engine._on_primary_frame(_counter_frame(1))
        self.assertEqual(len(self.frames), 1)

    def test_frames_are_rendered_after_seeking_backwards(self) -> None:
        """직전에 그린 시각보다 뒤로 되감은 프레임은 단계를 따지지 않고 바로 그리는지 검증"""
        self._load()
        self.engine._playing = True
        self.engine._last_render_at = 0.0
        self.engine._last_render_us = 5 * _FRAME_US
        self.engine._on_primary_frame(_counter_frame(1))
        self.assertEqual(len(self.frames), 1)

    def test_source_step_scales_with_playback_rate(self) -> None:
        """배속이 올라가면 원본 시각 단계도 커져 벽시계 기준 갱신 수가 유지되는지 검증"""
        self._load()
        self.engine.set_rate(1.0)
        single = self.engine._render_step_us()
        self.engine.set_rate(5.0)
        fifth = self.engine._render_step_us()
        self.assertGreater(fifth, single)
        self.assertLess(fifth / 5.0, single / 1.0 * 1.1)

    def test_public_accessors_report_rate_and_pair_cost(self) -> None:
        """측정 도구가 읽는 원본 fps, 짝 변환 비용, 벽시계 간격 접근자가 내부 상태와 맞는지 검증"""
        self._load()
        self.assertEqual(self.engine.frame_rate(), 0.0)
        self.assertEqual(self.engine.pair_cost_sec(), 0.0)
        self.assertEqual(self.engine.render_interval(), 0.0)
        self.engine._note_pair_cost(0.01)
        self.assertAlmostEqual(self.engine.pair_cost_sec(), 0.01)
        self.assertGreater(self.engine.render_interval(), 0.0)

    def test_burst_of_one_side_does_not_starve_the_other_side(self) -> None:
        """5배속처럼 양쪽이 계속 프레임을 보내면 어느 쪽도 멈추지 않는지 검증

        - 수정 전에는 두 재생기가 같은 30fps 갱신 제한을 다투어, 먼저 갱신한 쪽만 갱신되고
          반대쪽은 직전 이미지를 되풀이해 한쪽만 움직였다
        """
        self._load(None)
        self.engine._playing = True
        clock = _Clock()
        with mock.patch("src.gui.compare.frame_compare_player.time.monotonic", side_effect=clock.now):
            for tick in range(5):
                for offset in range(5):
                    index = tick * 5 + offset
                    self.engine._on_primary_frame(_counter_frame(index))
                    self.engine._on_secondary_frame(_counter_frame(index))
                clock.advance(MIN_RENDER_INTERVAL_SEC * 1.5)
        counters = [(_counter(original), _counter(compared)) for original, compared in self.frames]
        self.assertGreaterEqual(len(counters), 5)
        for original, compared in counters:
            self.assertLessEqual(abs(original - compared), 1)
        emitted = [original for original, _compared in counters]
        self.assertEqual(emitted, sorted(emitted))
        self.assertEqual(len(emitted), len(set(emitted)))

    def test_newest_frame_of_each_side_is_paired_on_every_tick(self) -> None:
        """한 틱에서 양쪽이 여러 장을 보내도 내보낸 짝은 각 쪽 최신 프레임인지 검증"""
        self._load(None)
        self.engine._playing = True
        clock = _Clock()
        with mock.patch("src.gui.compare.frame_compare_player.time.monotonic", side_effect=clock.now):
            for index in range(3):
                self.engine._on_secondary_frame(_counter_frame(index))
            for index in range(3):
                self.engine._on_primary_frame(_counter_frame(index))
                clock.advance(MIN_RENDER_INTERVAL_SEC * 1.5)
        counters = [(_counter(original), _counter(compared)) for original, compared in self.frames]
        self.assertEqual(counters, [(0, 0), (1, 1), (2, 2)])

    def test_pair_takes_the_closest_secondary_frame_in_time(self) -> None:
        """종 프레임이 여러 장 쌓이면 주 프레임과 시작 시각이 가장 가까운 한 장을 고르는지 검증"""
        self._load(None)
        self.engine._playing = True
        self.engine._last_render_at = 0.0
        self.engine._last_render_us = None
        for index in (10, 11, 12, 13, 14, 15):
            self.engine._on_secondary_frame(_counter_frame(index))
        self.engine._on_primary_frame(_counter_frame(13))
        self.assertEqual(len(self.frames), 1)
        original, compared = self.frames[0]
        self.assertEqual(_counter(original), 13)
        self.assertEqual(_counter(compared), 13)

    def test_pair_is_skipped_when_no_secondary_frame_matches_in_time(self) -> None:
        """허용 폭을 넘게 어긋난 종 프레임만 있으면 어긋난 짝 대신 직전 화면을 두는지 검증"""
        self._load(None)
        self.engine._playing = True
        self.engine._last_render_at = 0.0
        self.engine._last_render_us = None
        self.engine._on_secondary_frame(_counter_frame(0))
        self.engine._on_primary_frame(_counter_frame(30))
        self.assertEqual(self.frames, [])

    def _drive_dual_stream(self, *, arrivals: int, wall_step: float, fps: float = 60.0) -> int:
        """정해진 도착 수만큼 두 쪽 프레임을 흘려보내고 내보낸 짝 수를 셈"""
        self._load(None)
        self.engine._playing = True
        clock = _Clock()
        with (
            mock.patch("src.gui.compare.frame_compare_player.time.monotonic", side_effect=clock.now),
            mock.patch.object(self.engine, "_frame_rate", return_value=fps),
        ):
            for index in range(arrivals):
                self.engine._on_primary_frame(_sixty_fps_frame(index))
                self.engine._on_secondary_frame(_sixty_fps_frame(index))
                clock.advance(wall_step)
        return len(self.pairs)

    def test_rotated_primary_with_an_active_crop_uses_display_dimensions(self) -> None:
        """세로 영상(저장 3840x2160, 표시 2160x3840) 활성 화면이 잘리지 않고 그려지는지 검증

        - 저장 크기로 범위를 판정하면 1800x3200 크롭이 프레임 밖으로 나가 사각형이 사라짐
        """
        self._load(None, crop=ActiveFrame(width=1800, height=3200, x=180, y=320))
        self.engine._playing = True
        primary = _rotated_frame()
        self.assertEqual((primary.width(), primary.height()), (3840, 2160))
        self.engine._on_primary_frame(primary)
        self.engine._last_render_at = 0.0
        self.engine._last_render_us = None
        self.engine._on_secondary_frame(QVideoFrame(_image(2160, 3840, "#00FF00")))
        self.assertEqual(len(self.pairs), 1)
        crop = self.pairs[0].crop
        self.assertIsNotNone(crop)
        assert crop is not None
        self.assertEqual((crop.x(), crop.y(), crop.width(), crop.height()), (180, 320, 1800, 3200))

    def _drive_offset_stream(
        self, arrivals: int, *, secondary_pts_offset_us: int, secondary_lag_frames: int = 0
    ) -> list[tuple[int, int]]:
        """원본이 먼저, 결과가 뒤에 도착하는 60fps 흐름에서 짝을 수집

        - 결과 파일은 같은 화면을 원본보다 `secondary_pts_offset_us` 늦은 시각으로 실음
        - `orig#N`이 `enc#N`보다 먼저 도착하므로 도착 순서를 그대로 지켜, 원본 N이 올 때
          결과는 N-1까지만 와 있는 실제 상황을 만듦
        """
        self._load(None)
        self.engine._playing = True
        clock = _Clock()
        emitted: list[tuple[int, int]] = []

        def collect(pair: object) -> None:
            assert isinstance(pair, FramePair)
            emitted.append(_frame_counters(pair))

        self.engine.frames_ready.connect(collect)
        with (
            mock.patch("src.gui.compare.frame_compare_player.time.monotonic", side_effect=clock.now),
            mock.patch.object(self.engine, "_frame_rate", return_value=60.0),
        ):
            for index in range(arrivals):
                delayed = index - 1 - secondary_lag_frames
                if delayed >= 0:
                    self.engine._on_secondary_frame(
                        _sixty_fps_offset_frame(delayed, secondary_pts_offset_us)
                    )
                self.engine._on_primary_frame(_sixty_fps_offset_frame(index))
                clock.advance(1.0 / 60.0)
        return emitted

    def test_leading_primary_pairs_with_its_own_secondary_frame(self) -> None:
        """원본이 먼저 도착해도 한 장 어긋난 짝 대신 자기 짝을 그리는지 검증

        - `enc#N`이 `orig#N`보다 5.8ms 늦은 시각이라 `orig#N - enc#(N-1)`이 10.9ms로
          허용 폭(16.7ms) 안이 됨. 수정 전에는 `enc#N`이 오기 전에 `(orig#N, enc#(N-1))`을 그리고,
          `enc#N`이 와도 `orig#N`의 원본 시각 단계는 이미 지나 진짜 짝을 버려 모든 짝이 어긋남
        """
        emitted = self._drive_offset_stream(60, secondary_pts_offset_us=_ENCODE_OFFSET_US)
        self.assertGreaterEqual(len(emitted), 50)
        for original, compared in emitted:
            self.assertEqual(original, compared)

    def test_secondary_lagging_three_frames_still_emits_matched_pairs(self) -> None:
        """결과가 세 장 늦게 따라와도 버린 원본과 짝지어 빠짐없이 내보내는지 검증"""
        emitted = self._drive_offset_stream(
            60, secondary_pts_offset_us=_ENCODE_OFFSET_US, secondary_lag_frames=3
        )
        self.assertGreaterEqual(len(emitted), 45)
        for original, compared in emitted:
            self.assertEqual(original, compared)
        firsts = [original for original, _compared in emitted]
        self.assertEqual(firsts, sorted(firsts))
        self.assertEqual(len(firsts), len(set(firsts)))

    def test_sixty_arrivals_per_second_at_1x_keep_every_frame(self) -> None:
        """1배속에서 60fps 원본이 초당 60장 들어오면 거의 모든 장을 짝으로 내보내는지 검증

        - 프레임 변환이 사라져 짝 비용이 0에 가까워져도 원본 시각 단계가 갱신 수를 정함
        """
        emitted = self._drive_dual_stream(arrivals=60, wall_step=1.0 / 60.0)
        self.assertGreaterEqual(emitted, 55)
        self.assertLessEqual(emitted, 60)

    def test_five_times_rate_keeps_the_emission_bounded(self) -> None:
        """5배속처럼 초당 300장이 들어와도 내보내는 짝이 이벤트 루프를 범람시키지 않는지 검증"""
        self._load(None)
        self.engine._playing = True
        self.engine.set_rate(5.0)
        clock = _Clock()
        with (
            mock.patch("src.gui.compare.frame_compare_player.time.monotonic", side_effect=clock.now),
            mock.patch.object(self.engine, "_frame_rate", return_value=60.0),
        ):
            for index in range(300):
                self.engine._on_primary_frame(_sixty_fps_frame(index))
                self.engine._on_secondary_frame(_sixty_fps_frame(index))
                clock.advance(1.0 / 300.0)
        emitted = len(self.pairs)
        # - 들어온 300장보다 확실히 적게 묶이고, 원본 시각 단계가 허용하는 상한을 넘지 않음
        self.assertLess(emitted, 300)
        self.assertGreaterEqual(emitted, 55)
        self.assertLessEqual(emitted, RENDER_STEP_FPS + 1)

    def test_source_step_gate_still_limits_two_file_pairs(self) -> None:
        """두 파일 비교도 같은 원본 시각 단계 안에서는 두 번 그리지 않는지 검증"""
        self._load(None)
        self.engine._playing = True
        self.engine._last_render_us = 0
        self.engine._on_primary_frame(_counter_frame(0))
        self.engine._on_secondary_frame(_counter_frame(0))
        self.assertEqual(self.frames, [])

    def test_same_pair_is_not_rendered_twice(self) -> None:
        """이미 내보낸 짝을 다시 변환해 그리지 않는지 검증"""
        self._load(None)
        self.engine._playing = True
        clock = _Clock()
        with mock.patch("src.gui.compare.frame_compare_player.time.monotonic", side_effect=clock.now):
            self.engine._on_primary_frame(_counter_frame(0))
            self.engine._on_secondary_frame(_counter_frame(0))
            clock.advance(MIN_RENDER_INTERVAL_SEC * 1.5)
            self.engine._on_secondary_frame(_counter_frame(0))
        self.assertEqual(len(self.frames), 1)

    def test_secondary_buffer_keeps_only_recent_frames(self) -> None:
        """종 프레임 보관이 정해진 장수를 넘지 않는지 검증"""
        self._load(None)
        self.engine._playing = True
        for index in range(PAIR_BUFFER_FRAMES + 5):
            self.engine._on_secondary_frame(_counter_frame(index))
        self.assertEqual(len(self.engine._secondary_frames), PAIR_BUFFER_FRAMES)

    def test_dual_mode_pairs_primary_and_secondary_frames(self) -> None:
        self._load(None)
        self.engine._playing = True
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.assertEqual(self.frames, [])
        self.engine._last_render_at = 0.0
        self.engine._last_render_us = None
        self.engine._on_secondary_frame(QVideoFrame(_image(1280, 720, "#0000FF")))
        self.assertEqual(len(self.frames), 1)
        self.engine._on_secondary_frame(QVideoFrame())
        self.assertEqual(len(self.frames), 1)
        self.engine._last_render_at = 0.0
        self.engine._last_render_us = None
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.assertEqual(len(self.frames), 2)

    def test_frames_are_ignored_while_paused_or_invalid(self) -> None:
        self._load()
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.engine._on_secondary_frame(QVideoFrame(_image(1600, 900)))
        self.engine._playing = True
        self.engine._on_primary_frame(QVideoFrame())
        self.assertEqual(self.frames, [])

    def test_paused_raw_frames_are_skipped_in_dual_mode(self) -> None:
        self._load(None)
        self.engine._playing = True
        self.engine._on_secondary_frame(QVideoFrame(_image(1280, 720)))
        self.assertEqual(self.frames, [])
        self.engine._playing = False
        self.engine._on_secondary_frame(QVideoFrame(_image(1280, 720)))
        self.assertEqual(self.frames, [])

    def test_playback_state_and_position_signals(self) -> None:
        positions: list[int] = []
        states: list[bool] = []
        self.engine.position_changed.connect(positions.append)
        self.engine.playing_changed.connect(states.append)
        self.engine._ready = True
        self.engine._on_playback_state(QMediaPlayer.PlaybackState.PlayingState)
        self.engine._on_primary_position(1200)
        self.engine._on_playback_state(QMediaPlayer.PlaybackState.PausedState)
        self.engine._ready = False
        self.engine._on_primary_position(1300)
        self.assertEqual(states, [True, False])
        self.assertEqual(positions, [1200])
        self.assertFalse(self.engine.is_playing())

    def test_end_of_media_and_secondary_status(self) -> None:
        ends: list[bool] = []
        self.engine.end_reached.connect(lambda: ends.append(True))
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        with mock.patch.object(self.engine._primary, "duration", return_value=8000):
            self.engine._on_primary_status(QMediaPlayer.MediaStatus.EndOfMedia)
            self.engine._on_secondary_status(QMediaPlayer.MediaStatus.EndOfMedia)
        self.engine._on_secondary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertEqual(ends, [True])

    def test_end_of_media_parks_one_frame_inside_the_end(self) -> None:
        """끝에 정확히 두지 않아 마지막 프레임이 남는지 검증"""
        with (
            mock.patch.object(self.engine._primary, "duration", return_value=8000),
            mock.patch.object(self.engine._primary, "setPosition") as set_position,
        ):
            self.engine._on_primary_status(QMediaPlayer.MediaStatus.EndOfMedia)
        set_position.assert_called_once()
        parked = set_position.call_args.args[0]
        self.assertLess(parked, 8000)
        self.assertGreaterEqual(parked, 8000 - 34)

    def test_seek_clamps_one_frame_before_the_end(self) -> None:
        """끝을 넘는 이동 요청도 마지막 프레임 안쪽으로 제한하는지 검증"""
        with (
            mock.patch.object(self.engine._primary, "duration", return_value=8000),
            mock.patch.object(self.engine._primary, "setPosition") as set_position,
        ):
            self.engine.seek(99_000)
        self.assertEqual(set_position.call_args.args[0], 8000 - 33)

    def test_loaded_media_applies_the_position_requested_by_load_once(self) -> None:
        """로드 전에 지정한 시점을 미디어를 읽은 뒤 한 번만 적용하는지 검증"""
        with mock.patch.object(self.engine, "seek") as seek:
            self.engine.load(
                original_path=self.original,
                compared_path=self.compared,
                tier_key="720p",
                frame_width=1600,
                frame_height=900,
                position_ms=25000,
            )
            self.engine._on_primary_status(QMediaPlayer.MediaStatus.BufferedMedia)
            self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        seek.assert_called_once_with(25000)

    def test_seek_while_loading_replaces_the_pending_position(self) -> None:
        """로딩 중 이동 요청이 대기 시점을 바꾸고 재생기는 건드리지 않는지 검증"""
        with mock.patch.object(self.engine._primary, "setPosition") as primary_seek:
            self.engine.load(
                original_path=self.original,
                compared_path=self.compared,
                tier_key="720p",
                frame_width=1600,
                frame_height=900,
                position_ms=25000,
            )
            self.engine.seek(40000)
            self.assertEqual(self.engine._pending_position_ms, 40000)
            primary_seek.assert_not_called()
            # - 읽기 완료 신호는 BufferedMedia와 LoadedMedia에서 모두 오지만 대기 시점은 한 번만 씀
            self.engine._on_primary_status(QMediaPlayer.MediaStatus.BufferedMedia)
            self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        primary_seek.assert_called_once_with(40000)
        self.assertIsNone(self.engine._pending_position_ms)

    def test_roundtrip_uses_the_configured_scale_algorithm(self) -> None:
        """재생 축소 왕복이 지정한 보간 방식을 그대로 넘기는지 검증"""
        self._load()
        self.engine._scale_algorithm = "lanczos"
        self.engine._playing = True
        with mock.patch(
            "src.gui.compare.frame_compare_player.roundtrip_compare_frame",
            side_effect=lambda image, *_a, **_k: image,
        ) as roundtrip:
            self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.assertEqual(roundtrip.call_args.kwargs["algorithm"], "lanczos")

    def test_load_keeps_the_scale_algorithm_for_playback(self) -> None:
        """세션이 넘긴 보간 방식을 로드가 보관하는지 검증"""
        self.engine.load(
            original_path=self.original,
            compared_path=self.compared,
            tier_key="720p",
            frame_width=1600,
            frame_height=900,
            position_ms=0,
            scale_algorithm="spline",
        )
        self.assertEqual(self.engine._scale_algorithm, "spline")

    def test_stop_clears_the_playing_flag_before_releasing_the_players(self) -> None:
        """정지 중 위치 신호가 창 시점을 덮어쓰지 않게 재생 상태를 먼저 내리는지 검증"""
        seen: list[bool] = []
        self.engine._playing = True
        with mock.patch.object(
            self.engine, "_release_player", side_effect=lambda _player: seen.append(self.engine._playing)
        ):
            self.engine.stop()
        self.assertEqual(seen, [False, False])
        self.assertIsNone(self.engine._pending_position_ms)

    def test_sync_secondary_needs_dual_playback(self) -> None:
        self.engine._dual = True
        self.engine._playing = True
        self.engine._sync_secondary()
        self.engine._dual = False
        self.engine._sync_secondary()
        self.engine._dual = True
        self.engine._playing = False
        self.engine._sync_secondary()
        self.assertFalse(self.engine.is_playing())

    def test_secondary_sync_waits_for_the_cooldown(self) -> None:
        """보정 시크 뒤 쿨다운 동안에는 다시 시크하지 않는지 검증"""
        self.engine._dual = True
        self.engine._playing = True
        self.engine._secondary_frames.append(_counter_frame(0))
        with (
            mock.patch.object(self.engine._primary, "position", return_value=5000),
            mock.patch.object(self.engine._secondary, "setPosition") as set_position,
            mock.patch("src.gui.compare.frame_compare_player.time.monotonic", side_effect=[100.0, 100.1]),
        ):
            self.engine._sync_secondary()
            self.engine._sync_secondary()
        set_position.assert_called_once_with(5000)

    def test_secondary_sync_ignores_small_frame_time_gaps(self) -> None:
        """원본 두 장 안쪽의 시각 차는 보정하지 않는지 검증"""
        self.engine._dual = True
        self.engine._playing = True
        self.engine._secondary_frames.append(_counter_frame(0))
        with (
            mock.patch.object(self.engine._primary, "position", return_value=50),
            mock.patch.object(self.engine._secondary, "setPosition") as set_position,
        ):
            self.engine._sync_secondary()
        set_position.assert_not_called()

    def test_secondary_sync_seeks_to_the_primary_frame_time_and_drops_stale_frames(self) -> None:
        """보정은 주 프레임 시각으로 이동하고 이전 위치의 종 프레임을 버리는지 검증"""
        self.engine._dual = True
        self.engine._playing = True
        self.engine._primary_frames.append(_counter_frame(100))
        self.engine._secondary_frames.append(_counter_frame(10))
        with mock.patch.object(self.engine._secondary, "setPosition") as set_position:
            self.engine._sync_secondary()
        set_position.assert_called_once_with(3_333)
        self.assertEqual(len(self.engine._secondary_frames), 0)

    def _sync_once(
        self,
        *,
        gap_us: int,
        rate: float = 1.0,
        fps: float = 60.0,
        now: float = 100.0,
        lead_us: int = 5_000_000,
    ) -> None:
        """주/종 시각 차가 `gap_us`인 상태로 동기화 틱을 한 번 돌림

        - `set_rate`를 부르면 재생기에 배속을 한 번 더 넘기므로, 배속 상태만 직접 맞춤
        """
        self.engine._dual = True
        self.engine._playing = True
        self.engine._rate = rate
        self.engine._effective_primary_rate = rate
        self.engine._effective_secondary_rate = rate
        self.engine._consecutive_lag_ticks = 0
        self.engine._secondary_frames.clear()
        self.engine._secondary_frames.append(_timed_frame(lead_us - gap_us))
        with (
            mock.patch.object(self.engine, "_primary_frame_us", return_value=lead_us),
            mock.patch.object(self.engine, "_frame_rate", return_value=fps),
            mock.patch(
                "src.gui.compare.frame_compare_player.time.monotonic", return_value=now
            ),
        ):
            self.engine._sync_secondary()

    def test_brief_drift_at_1x_nudges_the_secondary_rate_without_a_seek(self) -> None:
        """1배속 60fps에서 44ms 밀리면 시크 없이 종 배속만 조금 올리는지 검증

        - 예전 33ms 하드 시크는 인코딩 부하 순간마다 키프레임 시크로 화면을 0.5~1.0초 멈춤
        """
        with (
            mock.patch.object(self.engine._secondary, "setPosition") as set_position,
            mock.patch.object(self.engine._secondary, "setPlaybackRate") as set_rate,
        ):
            self._sync_once(gap_us=44_000)
        set_position.assert_not_called()
        self.assertEqual(len(self.engine._secondary_frames), 1)
        set_rate.assert_called_once()
        self.assertAlmostEqual(
            set_rate.call_args.args[0], 1.0 + SYNC_RATE_NUDGE_RATIO
        )
        self.assertAlmostEqual(self.engine._effective_secondary_rate, 1.0 + SYNC_RATE_NUDGE_RATIO)

    def test_high_rate_sustained_lag_lowers_the_primary_effective_rate(self) -> None:
        """5배속에서 주 재생기가 계속 앞서면 두 재생기 배속을 함께 낮추고 요청 배속은 그대로 두는지 검증"""
        self.engine._dual = True
        self.engine._playing = True
        self.engine.set_rate(5.0)
        self.engine._secondary_frames.append(_timed_frame(4_000_000))
        with (
            mock.patch.object(self.engine, "_primary_frame_us", return_value=5_000_000),
            mock.patch.object(self.engine, "_frame_rate", return_value=60.0),
            mock.patch.object(self.engine._secondary, "setPosition") as set_position,
            mock.patch(
                "src.gui.compare.frame_compare_player.time.monotonic", return_value=100.0
            ),
        ):
            for _tick in range(3):
                self.engine._sync_secondary()
        set_position.assert_not_called()
        self.assertEqual(self.engine.rate(), 5.0)
        self.assertLess(self.engine._effective_primary_rate, 5.0)
        self.assertAlmostEqual(
            self.engine._effective_secondary_rate, self.engine._effective_primary_rate
        )

    def test_high_rate_hard_seek_aligns_both_players_and_clears_both_buffers(self) -> None:
        """고배속 시크는 주/종 재생기를 같은 지점으로 함께 옮기고 양쪽 보관분을 비우는지 검증"""
        self.engine._dual = True
        self.engine._playing = True
        self.engine.set_rate(5.0)
        self.engine._primary_frames.append(_timed_frame(8_000_000))
        self.engine._secondary_frames.append(_timed_frame(5_000_000))
        self.engine._last_primary_us = 7_900_000
        self.engine._last_render_us = 7_900_000
        with (
            mock.patch.object(self.engine, "_frame_rate", return_value=60.0),
            mock.patch.object(self.engine._primary, "setPosition") as primary_seek,
            mock.patch.object(self.engine._secondary, "setPosition") as secondary_seek,
            mock.patch("src.gui.compare.frame_compare_player.time.monotonic", return_value=100.0),
        ):
            self.engine._sync_secondary()
        primary_seek.assert_called_once_with(8_000)
        secondary_seek.assert_called_once_with(8_000)
        self.assertEqual(len(self.engine._primary_frames), 0)
        self.assertEqual(len(self.engine._secondary_frames), 0)
        self.assertIsNone(self.engine._last_primary_us)
        self.assertIsNone(self.engine._last_render_us)
        self.assertIsNone(self.engine._last_sync_gap_us)
        self.assertLess(self.engine._effective_primary_rate, 5.0)
        self.assertAlmostEqual(
            self.engine._effective_secondary_rate, self.engine._effective_primary_rate
        )

    def test_redundant_rate_updates_are_not_sent_to_qt(self) -> None:
        """같은 동기화 결과가 이어져도 재생기에 같은 배속을 되풀이하지 않는지 검증"""
        self.engine._dual = True
        self.engine._playing = True
        self.engine._secondary_frames.append(_timed_frame(4_956_000))
        with (
            mock.patch.object(self.engine, "_primary_frame_us", return_value=5_000_000),
            mock.patch.object(self.engine, "_frame_rate", return_value=60.0),
            mock.patch.object(self.engine._secondary, "setPosition"),
            mock.patch.object(self.engine._secondary, "setPlaybackRate") as set_rate,
            mock.patch("src.gui.compare.frame_compare_player.time.monotonic", return_value=100.0),
        ):
            self.engine._sync_secondary()
            self.engine._sync_secondary()
        self.assertEqual(set_rate.call_count, 1)

    def test_set_rate_and_seek_restore_the_requested_rates(self) -> None:
        """배속 변경과 이동 뒤에는 두 재생기 배속이 요청 배속으로 돌아오는지 검증"""
        self._sync_once(gap_us=44_000)
        self.assertGreater(self.engine._effective_secondary_rate, 1.0)
        self.engine.set_rate(2.0)
        self.assertEqual(self.engine._effective_primary_rate, 2.0)
        self.assertEqual(self.engine._effective_secondary_rate, 2.0)
        self.engine._effective_secondary_rate = 2.5
        self.engine._consecutive_lag_ticks = 4
        self.engine.seek(1000)
        self.assertEqual(self.engine._effective_primary_rate, 2.0)
        self.assertEqual(self.engine._effective_secondary_rate, 2.0)
        self.assertEqual(self.engine._consecutive_lag_ticks, 0)

    def test_pause_and_stop_reset_the_sync_rates(self) -> None:
        """일시중지와 정지도 동기화가 건드린 배속을 요청 배속으로 되돌리는지 검증"""
        self._sync_once(gap_us=44_000)
        self.engine.pause()
        self.assertEqual(self.engine._effective_secondary_rate, 1.0)
        self.engine._effective_secondary_rate = 1.2
        self.engine._consecutive_lag_ticks = 3
        self.engine.stop()
        self.assertEqual(self.engine._effective_secondary_rate, 1.0)
        self.assertEqual(self.engine._consecutive_lag_ticks, 0)

    def test_audio_rate_and_getters(self) -> None:
        self.engine.apply_audio(50, True)
        self.engine.set_rate(2.5)
        self.assertEqual(self.engine.volume_percent(), 50)
        self.assertTrue(self.engine.muted())
        self.assertEqual(self.engine.rate(), 2.5)
        self.assertEqual(self.engine.position_ms(), 0)
        self.assertIsNone(self.engine.last_pair_position_sec())
        self.engine._dual = True
        self.engine._last_primary_us = 5_010_000
        self.assertAlmostEqual(self.engine.last_pair_position_sec() or 0.0, 5.01)

    def test_play_pause_toggle_seek_and_stop(self) -> None:
        self._load(None)
        self.engine.seek(1500)
        self.engine.play()
        self.engine._playing = True
        self.engine.toggle()
        self.engine._playing = False
        self.engine.toggle()
        self.engine.pause()
        self.engine.stop()
        self.assertFalse(self.engine.is_playing())
        self.assertEqual(self.engine._source_files, [])

    def test_unready_play_is_ignored(self) -> None:
        self.engine.play()
        self.assertFalse(self.engine.is_playing())

    def _play_without_starting_qt(self, *, tier_key: str | None = "720p") -> list[str]:
        """가짜 파일 재생기를 실제로 돌리지 않고 재생 감시만 켬"""
        self._load(tier_key)
        failures: list[str] = []
        self.engine.playback_failed.connect(failures.append)
        with mock.patch.object(self.engine._primary, "play"), mock.patch.object(
            self.engine._secondary, "play"
        ):
            self.engine.play()
        return failures

    def test_player_error_reports_failure_and_disarms_the_watch(self) -> None:
        failures = self._play_without_starting_qt()
        self.engine._on_primary_error(QMediaPlayer.Error.FormatError, "boom")
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])
        self.assertFalse(self.engine._watch.armed)
        self.engine._on_primary_error(QMediaPlayer.Error.FormatError, "again")
        self.assertEqual(len(failures), 1)

    def test_no_frame_timeout_reports_failure_once(self) -> None:
        failures = self._play_without_starting_qt()
        self.assertFalse(self.engine._watch.no_frame_timer_active)
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertTrue(self.engine._watch.no_frame_timer_active)
        self.engine._watch._on_no_frame_timeout()
        self.engine._watch._on_no_frame_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])
        self.assertFalse(self.engine._watch.no_frame_timer_active)

    def test_play_without_loaded_media_does_not_time_out(self) -> None:
        """미디어를 읽기 전에는 제한 시간이 지나도 무프레임 실패로 판정하지 않음"""
        failures = self._play_without_starting_qt()
        self.assertFalse(self.engine._watch.no_frame_timer_active)
        self.engine._watch._on_no_frame_timeout()
        self.assertEqual(failures, [])

    def test_dual_waits_for_both_players_to_load_before_timing(self) -> None:
        """두 파일 비교는 양쪽 재생기가 미디어를 읽은 뒤에만 무프레임 제한 시간을 셈"""
        failures = self._play_without_starting_qt(tier_key=None)
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertFalse(self.engine._watch.no_frame_timer_active)
        self.engine._watch._on_no_frame_timeout()
        self.assertEqual(failures, [])
        self.engine._on_secondary_status(QMediaPlayer.MediaStatus.BufferedMedia)
        self.assertTrue(self.engine._watch.no_frame_timer_active)
        self.engine._watch._on_no_frame_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])

    def test_valid_primary_frame_ends_the_watch_in_single_source_mode(self) -> None:
        failures = self._play_without_starting_qt(tier_key="720p")
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertTrue(self.engine._watch.no_frame_timer_active)
        self.engine._playing = True
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.engine._watch._on_no_frame_timeout()
        self.assertEqual(failures, [])
        self.assertFalse(self.engine._watch.no_frame_timer_active)

    def test_dual_mode_waits_for_both_sides_before_ending_the_watch(self) -> None:
        failures = self._play_without_starting_qt(tier_key=None)
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.engine._on_secondary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertTrue(self.engine._watch.no_frame_timer_active)
        self.engine._playing = True
        self.engine._on_primary_frame(_counter_frame(0))
        self.engine._watch._on_no_frame_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])
        failures.clear()
        self._load(None)
        self.engine.playback_failed.connect(failures.append)
        with mock.patch.object(self.engine._primary, "play"), mock.patch.object(
            self.engine._secondary, "play"
        ):
            self.engine.play()
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.engine._on_secondary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.engine._playing = True
        self.engine._on_primary_frame(_counter_frame(0))
        self.engine._on_secondary_frame(_counter_frame(0))
        self.engine._watch._on_no_frame_timeout()
        self.assertEqual(failures, [])
        self.assertFalse(self.engine._watch.no_frame_timer_active)

    def test_never_loading_media_reports_load_stall_failure_once(self) -> None:
        """로드 신호 없이 멈춘 미디어는 로딩 지연 시간 초과로 한 번만 실패 보고"""
        failures = self._play_without_starting_qt()
        self.assertTrue(self.engine._watch.load_stall_timer_active)
        self.assertFalse(self.engine._watch.no_frame_timer_active)
        self.engine._watch._on_load_stall_timeout()
        self.engine._watch._on_load_stall_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])
        self.assertFalse(self.engine._watch.load_stall_timer_active)

    def test_load_then_frame_cancels_the_load_stall_watch(self) -> None:
        """로드를 읽고 유효 프레임이 오면 로딩 지연 실패가 나지 않음"""
        failures = self._play_without_starting_qt()
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertFalse(self.engine._watch.load_stall_timer_active)
        self.assertTrue(self.engine._watch.no_frame_timer_active)
        self.engine._playing = True
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        self.engine._watch._on_load_stall_timeout()
        self.engine._watch._on_no_frame_timeout()
        self.assertEqual(failures, [])

    def test_playing_state_before_loaded_keeps_the_load_stall_watch(self) -> None:
        """두 재생기가 재생 상태에 들어가도 미디어를 읽기 전에는 무프레임 감시를 세지 않음"""
        failures = self._play_without_starting_qt(tier_key=None)
        self.engine._primary.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PlayingState)
        self.engine._secondary.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PlayingState)
        self.assertFalse(self.engine._watch.no_frame_timer_active)
        self.assertTrue(self.engine._watch.load_stall_timer_active)
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertFalse(self.engine._watch.no_frame_timer_active)
        self.assertTrue(self.engine._watch.load_stall_timer_active)
        self.engine._on_secondary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertTrue(self.engine._watch.no_frame_timer_active)
        self.assertFalse(self.engine._watch.load_stall_timer_active)
        self.engine._watch._on_no_frame_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])

    def test_pause_and_stop_stop_the_load_stall_watch(self) -> None:
        """일시중지하거나 정지하면 로딩 지연 실패가 나지 않음"""
        failures = self._play_without_starting_qt()
        self.engine.pause()
        self.assertFalse(self.engine._watch.load_stall_timer_active)
        self.engine._watch._on_load_stall_timeout()
        failures = self._play_without_starting_qt()
        self.engine.stop()
        self.assertFalse(self.engine._watch.load_stall_timer_active)
        self.engine._watch._on_load_stall_timeout()
        self.assertEqual(failures, [])

    def test_end_of_media_without_frames_reports_failure_instead_of_end(self) -> None:
        failures = self._play_without_starting_qt()
        ends: list[bool] = []
        self.engine.end_reached.connect(lambda: ends.append(True))
        with mock.patch.object(self.engine._primary, "setPosition") as set_position:
            self.engine._on_primary_status(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])
        self.assertEqual(ends, [])
        set_position.assert_not_called()

    def test_secondary_error_reports_failure_only_in_dual_mode(self) -> None:
        failures = self._play_without_starting_qt(tier_key="720p")
        self.engine._on_secondary_error(QMediaPlayer.Error.FormatError, "boom")
        self.assertEqual(failures, [])
        failures = self._play_without_starting_qt(tier_key=None)
        self.engine._on_secondary_error(QMediaPlayer.Error.FormatError, "boom")
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])

    def test_secondary_end_keeps_watch_alive_for_primary_error(self) -> None:
        failures = self._play_without_starting_qt(tier_key=None)
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.engine._on_secondary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.engine._playing = True
        self.engine._on_primary_frame(_counter_frame(0))
        self.engine._on_secondary_frame(_counter_frame(0))
        self.engine._on_secondary_status(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertTrue(self.engine._watch._watching)
        self.engine._on_primary_error(QMediaPlayer.Error.ResourceError, "late")
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])

    def test_primary_end_after_its_own_frame_keeps_the_secondary_watch_alive(self) -> None:
        failures = self._play_without_starting_qt(tier_key=None)
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.engine._on_secondary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.engine._playing = True
        self.engine._on_primary_frame(_counter_frame(0))
        with (
            mock.patch.object(self.engine._primary, "duration", return_value=8000),
            mock.patch.object(self.engine._primary, "setPosition"),
        ):
            self.engine._on_primary_status(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertEqual(failures, [])
        self.assertTrue(self.engine._watch._watching)
        self.assertTrue(self.engine._watch.armed)
        self.assertTrue(self.engine._watch.no_frame_timer_active)
        self.engine._watch._on_no_frame_timeout()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.NO_FRAMES)])

    def test_idle_error_after_end_of_media_waits_for_next_play(self) -> None:
        failures = self._play_without_starting_qt()
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        self.engine._playing = True
        self.engine._on_primary_frame(QVideoFrame(_image(1600, 900)))
        with (
            mock.patch.object(self.engine._primary, "duration", return_value=8000),
            mock.patch.object(self.engine._primary, "setPosition"),
        ):
            self.engine._on_primary_status(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertFalse(self.engine._watch._watching)
        self.engine._on_primary_error(QMediaPlayer.Error.ResourceError, "late")
        self.assertEqual(failures, [])
        with mock.patch.object(self.engine._primary, "play") as play:
            self.engine.play()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])
        play.assert_not_called()

    def test_secondary_error_after_primary_failure_blocks_next_play(self) -> None:
        failures = self._play_without_starting_qt(tier_key=None)
        self.engine._on_primary_error(QMediaPlayer.Error.FormatError, "primary")
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])
        self.engine._on_secondary_error(QMediaPlayer.Error.FormatError, "secondary")
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])
        with (
            mock.patch.object(self.engine._primary, "play") as primary_play,
            mock.patch.object(self.engine._secondary, "play") as secondary_play,
        ):
            self.engine.play()
        self.assertEqual(
            failures,
            [playback_failure_message(PlaybackFailure.ERROR), playback_failure_message(PlaybackFailure.ERROR)],
        )
        primary_play.assert_not_called()
        secondary_play.assert_not_called()
        with (
            mock.patch.object(self.engine._primary, "play") as primary_play,
            mock.patch.object(self.engine._secondary, "play") as secondary_play,
        ):
            self.engine.play()
        primary_play.assert_called_once()
        secondary_play.assert_called_once()

    def test_error_seen_before_play_is_reported_when_play_starts(self) -> None:
        self._load()
        failures: list[str] = []
        self.engine.playback_failed.connect(failures.append)
        self.engine._on_primary_error(QMediaPlayer.Error.ResourceError, "missing")
        self.assertEqual(failures, [])
        with mock.patch.object(self.engine._primary, "play") as play:
            self.engine.play()
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])
        play.assert_not_called()
        with mock.patch.object(self.engine._primary, "play") as replay:
            self.engine.play()
        replay.assert_called_once()

    def test_transient_error_does_not_block_a_later_replay(self) -> None:
        """재생 중 일시 오류로 실패한 뒤 다시 재생하면 이전 오류 때문에 막히지 않음"""
        failures = self._play_without_starting_qt()
        self.engine._on_primary_error(QMediaPlayer.Error.FormatError, "boom")
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])
        with mock.patch.object(self.engine._primary, "play") as replay:
            self.engine.play()
        replay.assert_called_once()

    def test_secondary_invalid_media_does_not_block_a_later_replay(self) -> None:
        """두 파일 비교에서 종 미디어 오류가 일시적으로 나도 뒤의 재생을 막지 않음"""
        failures = self._play_without_starting_qt(tier_key=None)
        self.engine._on_secondary_status(QMediaPlayer.MediaStatus.InvalidMedia)
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])
        with (
            mock.patch.object(self.engine._primary, "play") as primary_play,
            mock.patch.object(self.engine._secondary, "play") as secondary_play,
        ):
            self.engine.play()
        primary_play.assert_called_once()
        secondary_play.assert_called_once()

    def test_loaded_media_clears_a_pending_error_so_reload_succeeds(self) -> None:
        """재생 전 오류 뒤 미디어를 다시 읽으면 이전 오류를 지우고 재생을 시도"""
        self._load()
        failures: list[str] = []
        self.engine.playback_failed.connect(failures.append)
        self.engine._on_primary_error(QMediaPlayer.Error.ResourceError, "transient")
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.LoadedMedia)
        with mock.patch.object(self.engine._primary, "play") as play:
            self.engine.play()
        play.assert_called_once()
        self.assertEqual(failures, [])

    def test_invalid_media_while_playing_reports_failure(self) -> None:
        failures = self._play_without_starting_qt()
        self.engine._on_primary_status(QMediaPlayer.MediaStatus.InvalidMedia)
        self.assertEqual(failures, [playback_failure_message(PlaybackFailure.ERROR)])

    def test_shared_handle_fallback_when_open_fails(self) -> None:
        with mock.patch("src.gui.compare.frame_compare_player.open_shared_read_file", return_value=None):
            self._load()
        self.assertEqual(self.engine._source_files, [])
        self.engine.stop()

    def test_stop_closes_open_shared_handles(self) -> None:
        self._load()
        self.engine.stop()
        self.assertEqual(self.engine._source_files, [])

    def test_paint_cost_sets_the_render_interval_and_throttles_pair_renders(self) -> None:
        """캔버스 그리기 시간이 갱신 간격이 되고, 그 간격 안의 짝은 그리지 않는지 검증"""
        self._load(None)
        self.engine._playing = True
        self.engine.note_paint_cost(0.030)
        self.assertAlmostEqual(self.engine.pair_cost_sec(), 0.030)
        self.assertAlmostEqual(self.engine.render_interval(), 0.030 * RENDER_COST_SAFETY)
        clock = _Clock()
        with mock.patch("src.gui.compare.frame_compare_player.time.monotonic", side_effect=clock.now):
            self.engine._on_secondary_frame(_counter_frame(0))
            self.engine._on_primary_frame(_counter_frame(0))
            self.assertEqual(len(self.pairs), 1)
            clock.advance(0.010)
            self.engine._on_secondary_frame(_counter_frame(1))
            self.engine._on_primary_frame(_counter_frame(1))
            self.assertEqual(len(self.pairs), 1)
            clock.advance(0.040)
            self.engine._on_primary_frame(_counter_frame(2))
            self.engine._on_secondary_frame(_counter_frame(3))
        self.assertEqual(len(self.pairs), 2)
        # - 간격이 지난 뒤의 짝은 같은 장면끼리 맞춰 그려짐
        original, compared = _frame_counters(self.pairs[-1])
        self.assertEqual(original, compared)

    def test_rendered_pairs_do_not_drag_the_paint_cost_down(self) -> None:
        """짝을 내보내는 것만으로 캔버스가 알린 비용이 0으로 덮이지 않는지 검증"""
        self._load(None)
        self.engine._playing = True
        self.engine.note_paint_cost(0.030)
        clock = _Clock()
        with mock.patch("src.gui.compare.frame_compare_player.time.monotonic", side_effect=clock.now):
            for index in range(3):
                self.engine._on_secondary_frame(_counter_frame(index))
                self.engine._on_primary_frame(_counter_frame(index))
                clock.advance(0.050)
        self.assertGreaterEqual(len(self.pairs), 1)
        self.assertAlmostEqual(self.engine.pair_cost_sec(), 0.030)

    def test_paint_cost_is_ignored_outside_dual_playback(self) -> None:
        """재생 중이 아니거나 축소 비교면 그리기 시간을 반영하지 않는지 검증"""
        self._load(None)
        self.engine.note_paint_cost(0.030)
        self.assertEqual(self.engine.pair_cost_sec(), 0.0)
        self.engine._playing = True
        self.engine.note_paint_cost(0.0)
        self.assertEqual(self.engine.pair_cost_sec(), 0.0)
        self.engine._dual = False
        self.engine.note_paint_cost(0.030)
        self.assertEqual(self.engine.pair_cost_sec(), 0.0)

    def test_stop_resets_the_pair_cost(self) -> None:
        """정지하면 앞 영상의 그리기 비용이 다음 영상에 남지 않는지 검증"""
        self._load(None)
        self.engine._playing = True
        self.engine.note_paint_cost(0.030)
        self.assertNotEqual(self.engine.pair_cost_sec(), 0.0)
        self.engine.stop()
        self.assertEqual(self.engine.pair_cost_sec(), 0.0)

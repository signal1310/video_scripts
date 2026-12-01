"""재생 순수 규칙 검증: 원본 프레임 시각 맞춤, 드리프트 판정, 끝 도달, 실시간 축소 왕복 이미지"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage

from src.gui.dialogs.frame_compare_playback_rules import (
    DEFAULT_SOURCE_FPS,
    PAIR_BUFFER_FRAMES,
    SYNC_DRIFT_FRAMES,
    closest_frame_index,
    pair_tolerance_us,
    qt_transformation_mode,
    restart_from_start,
    roundtrip_compare_frame,
    select_best_pair,
    source_frame_us,
    sync_drift_exceeded,
)

# - 60fps 원본 한 장(마이크로초). 1배속 비교 재생의 실제 도착 간격
_FRAME_60US = source_frame_us(60.0)
# - 원본 프레임이 결과보다 5.8ms 먼저 도착하는 실제 시작 시각 차
_ENCODE_OFFSET_US = 5_800


def _image(width: int = 320, height: int = 180, color: str = "#FF0000") -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    return image


class FrameTimingTests(unittest.TestCase):
    """원본 프레임 시각 단위와 짝 허용 폭"""

    def test_source_frame_length_falls_back_to_the_default_rate(self) -> None:
        self.assertEqual(source_frame_us(30.0), 33_333)
        self.assertEqual(source_frame_us(60.0), 16_667)
        self.assertEqual(source_frame_us(0.0), source_frame_us(DEFAULT_SOURCE_FPS))
        self.assertEqual(source_frame_us(-1.0), source_frame_us(DEFAULT_SOURCE_FPS))

    def test_pair_tolerance_covers_one_source_frame(self) -> None:
        self.assertEqual(pair_tolerance_us(30.0), 33_333)
        self.assertEqual(pair_tolerance_us(0.0), source_frame_us(DEFAULT_SOURCE_FPS))

    def test_buffer_holds_more_frames_than_the_drift_limit(self) -> None:
        """보정 기준보다 보관 장수가 많아야 보정이 늦어도 맞출 후보가 남음"""
        self.assertGreater(PAIR_BUFFER_FRAMES, SYNC_DRIFT_FRAMES)


class ClosestFrameTests(unittest.TestCase):
    """주 프레임 시각과 가장 가까운 종 프레임 고르기"""

    def test_closest_frame_is_chosen_inside_the_tolerance(self) -> None:
        frames = [100_000, 133_333, 166_666]
        self.assertEqual(closest_frame_index(140_000, frames, pair_tolerance_us(30.0)), 1)

    def test_out_of_tolerance_frames_are_rejected(self) -> None:
        frames = [0, 33_333]
        self.assertIsNone(closest_frame_index(200_000, frames, pair_tolerance_us(30.0)))

    def test_empty_buffer_has_no_candidate(self) -> None:
        self.assertIsNone(closest_frame_index(0, [], pair_tolerance_us(30.0)))


class SelectPairTests(unittest.TestCase):
    """양쪽 보관분에서 한 장 어긋나지 않는 짝 고르기"""

    def _origin(self, index: int) -> int:
        """원본 N번 프레임의 시작 시각(60fps)"""
        return index * _FRAME_60US

    def _encoded(self, index: int) -> int:
        """결과 N번 프레임의 시작 시각(원본보다 5.8ms 늦게 도착)"""
        return index * _FRAME_60US + _ENCODE_OFFSET_US

    def test_leading_primary_waits_for_its_own_secondary_frame(self) -> None:
        """원본이 한 장 앞서 도착하면 앞 장과 짝짓지 않고 자기 짝이 올 때까지 기다리는지 검증

        - `orig#147 - enc#146`은 10.9ms로 60fps 허용 폭(16.7ms) 안이라,
          기다리지 않으면 `(orig#147, enc#146)`을 먼저 그려 진짜 짝을 버리게 됨
        """
        tolerance = pair_tolerance_us(60.0)
        primary = [self._origin(147)]
        secondary = [self._encoded(146)]
        self.assertIsNone(select_best_pair(primary, secondary, tolerance))
        secondary.append(self._encoded(147))
        self.assertEqual(select_best_pair(primary, secondary, tolerance), (0, 1))

    def test_primary_leading_by_three_frames_still_pairs_exactly(self) -> None:
        """원본이 세 장 앞선 동안 기다렸다가 각 장을 자기 짝과 맞추는지 검증"""
        tolerance = pair_tolerance_us(60.0)
        primary = [self._origin(index) for index in (145, 146, 147)]
        secondary = [self._encoded(146)]
        self.assertEqual(select_best_pair(primary, secondary, tolerance), (1, 0))
        secondary.append(self._encoded(147))
        self.assertEqual(select_best_pair(primary, secondary, tolerance), (2, 1))

    def test_lagging_secondary_pairs_against_the_retained_primary(self) -> None:
        """결과가 4장(약 67ms) 늦게 따라오면 남겨 둔 원본과 짝지어 내보내는지 검증"""
        tolerance = pair_tolerance_us(60.0)
        primary = [self._origin(index) for index in (10, 11, 12, 13)]
        # - 결과가 9번까지만 와 있으면 아직 그릴 짝이 없어 기다림
        self.assertIsNone(select_best_pair(primary, [self._encoded(9)], tolerance))
        # - 늦게 도착한 결과 10번이 버려지지 않은 원본 10번과 짝지음
        self.assertEqual(select_best_pair(primary, [self._encoded(10)], tolerance), (0, 0))
        # - 따라잡으면 최신 원본과 자기 짝으로 맞춤
        secondary = [self._encoded(10), self._encoded(11), self._encoded(12)]
        self.assertEqual(select_best_pair(primary, secondary, tolerance), (2, 2))

    def test_selected_pair_is_newer_than_the_last_one(self) -> None:
        """이미 지난 원본 프레임을 다시 짝지어 같은 장을 되풀이하지 않는지 검증"""
        tolerance = pair_tolerance_us(60.0)
        primary = [self._origin(index) for index in (10, 11)]
        secondary = [self._encoded(10), self._encoded(11)]
        self.assertEqual(select_best_pair(primary, secondary, tolerance, self._origin(10)), (1, 1))
        self.assertIsNone(select_best_pair(primary, secondary, tolerance, self._origin(11)))
        self.assertEqual(select_best_pair([], secondary, tolerance), None)
        self.assertEqual(select_best_pair(primary, [], tolerance), None)

    def test_full_buffer_still_emits_the_frame_about_to_be_evicted(self) -> None:
        """결과가 멈춰 보관분이 가득 차면 곧 밀려날 원본으로 짝을 지어 장을 잃지 않는지 검증"""
        tolerance = pair_tolerance_us(60.0)
        first = 100
        primary = [self._origin(first + index) for index in range(PAIR_BUFFER_FRAMES)]
        self.assertEqual(select_best_pair(primary, [self._encoded(first - 1)], tolerance), (0, 0))
        # - 보관분에 여유가 있으면 같은 상황에서도 기다림
        self.assertIsNone(select_best_pair(primary[:-1], [self._encoded(first - 1)], tolerance))

    def test_rewind_selects_the_rewound_pair_at_once(self) -> None:
        """뒤로 되감으면 기다리지 않고 되감긴 위치의 짝을 바로 고르는지 검증"""
        tolerance = pair_tolerance_us(60.0)
        primary = [self._origin(10)]
        secondary = [self._encoded(10), self._encoded(200)]
        self.assertEqual(select_best_pair(primary, secondary, tolerance, self._origin(200)), (0, 0))
        # - 되감긴 위치에 맞는 결과가 아직 없으면 어긋난 짝 대신 기다림
        self.assertIsNone(select_best_pair(primary, [self._encoded(50)], tolerance, self._origin(300)))


class DriftTests(unittest.TestCase):
    """원본 프레임 단위로 판정하는 위치 보정 기준"""

    def test_sync_drift_uses_the_frame_threshold(self) -> None:
        limit = source_frame_us(30.0) * SYNC_DRIFT_FRAMES
        self.assertFalse(sync_drift_exceeded(limit, 30.0))
        self.assertTrue(sync_drift_exceeded(limit + 1, 30.0))
        self.assertFalse(sync_drift_exceeded(-limit, 30.0))

    def test_sync_drift_threshold_shrinks_with_a_higher_source_rate(self) -> None:
        """원본 fps가 높으면 한 프레임이 짧아 보정 기준도 함께 줄어드는지 검증"""
        gap = source_frame_us(60.0) * SYNC_DRIFT_FRAMES + 1
        self.assertTrue(sync_drift_exceeded(gap, 60.0))
        self.assertFalse(sync_drift_exceeded(gap, 30.0))

    def test_restart_from_start_only_when_duration_is_known(self) -> None:
        self.assertFalse(restart_from_start(0, 0))
        self.assertFalse(restart_from_start(900, 1000))
        self.assertTrue(restart_from_start(1000, 1000))
        # - 재생기는 끝에서 한 프레임 안쪽에 머무르므로 그 안쪽도 끝으로 봄
        self.assertTrue(restart_from_start(1000 - 33, 1000, 30.0))
        self.assertFalse(restart_from_start(1000 - 34, 1000, 30.0))


class RoundtripTests(unittest.TestCase):
    """축소 왕복 이미지의 크기 유지와 규격 없음 대체"""

    def test_roundtrip_frame_keeps_the_original_size(self) -> None:
        frame = _image(1600, 900)
        result = roundtrip_compare_frame(frame, 1600, 900, "720p")
        self.assertEqual(result.size(), frame.size())
        self.assertIsNot(result, frame)

    def test_fast_algorithms_use_the_fast_transformation(self) -> None:
        """계단 현상이 의도인 보간 방식만 빠른 변환으로 사상하는지 검증"""
        self.assertEqual(
            qt_transformation_mode("neighbor"), Qt.TransformationMode.FastTransformation
        )
        self.assertEqual(
            qt_transformation_mode("fast_bilinear"),
            Qt.TransformationMode.FastTransformation,
        )

    def test_smooth_algorithms_use_the_smooth_transformation(self) -> None:
        """정밀 보간 방식과 모르는 값은 부드러운 변환으로 사상하는지 검증"""
        for algorithm in ("bicubic", "lanczos", "spline", "area", "unknown"):
            with self.subTest(algorithm=algorithm):
                self.assertEqual(
                    qt_transformation_mode(algorithm),
                    Qt.TransformationMode.SmoothTransformation,
                )
        frame = _image(800, 450)
        self.assertEqual(
            roundtrip_compare_frame(frame, 800, 450, "480p", algorithm="lanczos").size(),
            frame.size(),
        )

    def test_roundtrip_frame_falls_back_to_the_original(self) -> None:
        frame = _image(320, 180)
        self.assertIs(roundtrip_compare_frame(frame, 320, 180, "unknown"), frame)
        self.assertIs(roundtrip_compare_frame(frame, 0, 180, "720p"), frame)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""재생 순수 규칙 검증: 원본 프레임 시각 맞춤, 드리프트 판정, 끝 도달, 실시간 축소 왕복 이미지"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage

from src.gui.dialogs.frame_compare_playback_rules import (
    DEFAULT_SOURCE_FPS,
    PAIR_BUFFER_FRAMES,
    SYNC_HARD_SEEK_COOLDOWN_SEC,
    SYNC_HARD_SEEK_MIN_US,
    SYNC_MASTER_SLOWDOWN_MIN_RATIO,
    SYNC_NUDGE_DRIFT_FRAMES,
    SYNC_RATE_NUDGE_RATIO,
    closest_frame_index,
    hard_seek_threshold_us,
    pair_tolerance_us,
    plan_sync_adjustment,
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
        self.assertGreater(PAIR_BUFFER_FRAMES, SYNC_NUDGE_DRIFT_FRAMES)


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
        limit = source_frame_us(30.0) * SYNC_NUDGE_DRIFT_FRAMES
        self.assertFalse(sync_drift_exceeded(limit, 30.0))
        self.assertTrue(sync_drift_exceeded(limit + 1, 30.0))
        self.assertFalse(sync_drift_exceeded(-limit, 30.0))

    def test_sync_drift_threshold_shrinks_with_a_higher_source_rate(self) -> None:
        """원본 fps가 높으면 한 프레임이 짧아 보정 기준도 함께 줄어드는지 검증"""
        gap = source_frame_us(60.0) * SYNC_NUDGE_DRIFT_FRAMES + 1
        self.assertTrue(sync_drift_exceeded(gap, 60.0))
        self.assertFalse(sync_drift_exceeded(gap, 30.0))

    def test_restart_from_start_only_when_duration_is_known(self) -> None:
        self.assertFalse(restart_from_start(0, 0))
        self.assertFalse(restart_from_start(900, 1000))
        self.assertTrue(restart_from_start(1000, 1000))
        # - 재생기는 끝에서 한 프레임 안쪽에 머무르므로 그 안쪽도 끝으로 봄
        self.assertTrue(restart_from_start(1000 - 33, 1000, 30.0))
        self.assertFalse(restart_from_start(1000 - 34, 1000, 30.0))


class SyncPlanTests(unittest.TestCase):
    """두 파일 비교의 배속 미세 조정과 시크 판정"""

    def test_hard_seek_threshold_scales_with_the_rate_up_to_a_cap(self) -> None:
        """시크 기준이 배속을 따라 늘되 상한에서 멈추는지 검증"""
        self.assertEqual(hard_seek_threshold_us(1.0), SYNC_HARD_SEEK_MIN_US)
        self.assertEqual(hard_seek_threshold_us(0.5), SYNC_HARD_SEEK_MIN_US)
        self.assertGreater(hard_seek_threshold_us(2.0), SYNC_HARD_SEEK_MIN_US)
        self.assertEqual(hard_seek_threshold_us(10.0), hard_seek_threshold_us(50.0))

    def test_one_times_brief_drift_nudges_the_secondary_instead_of_seeking(self) -> None:
        """1배속 60fps에서 44ms 밀리면 시크 대신 종 배속만 조금 올리는지 검증

        - 44ms는 두 프레임(33ms)보다 크지만 시크 기준(0.5s)보다 작음
        - 33ms 하드 시크로 되돌리던 예전 동작이면 인코딩 부하 순간마다 화면이 멈춤
        """
        plan = plan_sync_adjustment(44_000, 1.0, 60.0, 0)
        self.assertFalse(plan.should_seek)
        self.assertAlmostEqual(plan.primary_rate, 1.0)
        self.assertAlmostEqual(plan.secondary_rate, 1.0 + SYNC_RATE_NUDGE_RATIO)

    def test_one_times_large_drift_requests_a_hard_seek(self) -> None:
        """1배속에서 0.6초 벌어지면 키프레임 시크로 다시 맞추는지 검증"""
        plan = plan_sync_adjustment(600_000, 1.0, 60.0, 0)
        self.assertTrue(plan.should_seek)
        self.assertAlmostEqual(plan.primary_rate, 1.0)
        self.assertAlmostEqual(plan.secondary_rate, 1.0)

    def test_one_times_drift_below_the_nudge_limit_changes_nothing(self) -> None:
        """두 장 안쪽의 시각 차는 배속도 시크도 건드리지 않는지 검증"""
        plan = plan_sync_adjustment(int(SYNC_HARD_SEEK_MIN_US * 0.001), 1.0, 60.0, 0)
        self.assertFalse(plan.should_seek)
        self.assertEqual((plan.primary_rate, plan.secondary_rate), (1.0, 1.0))
        self.assertTrue(plan.reset_lag_ticks)

    def test_high_rate_sustained_lag_lowers_the_master_rate(self) -> None:
        """5배속에서 주 재생기가 계속 앞서면 주 배속을 낮추는지 검증

        - 4K HEVC 종 재생기가 2.4배속 처리량일 때 주만 5배속으로 달리면 짝이 0이 됨
        - 시크 폭풍 대신 두 재생기가 처리량 근처에서 만나도록 주 배속을 단계적으로 낮춤
        """
        gaps = [200_000 + 100_000 * tick for tick in range(6)]
        rates = [
            plan_sync_adjustment(gap, 5.0, 60.0, tick).primary_rate
            for tick, gap in enumerate(gaps)
        ]
        self.assertAlmostEqual(rates[0], 5.0)
        # - 연속 지연이 기준을 넘긴 뒤부터 단계적으로 낮아지고, 한 번 낮춘 값을 되돌리지 않음
        self.assertLess(rates[-1], 5.0)
        for tick, rate in enumerate(rates[1:], start=1):
            self.assertLessEqual(rate, rates[tick - 1])
        self.assertGreaterEqual(min(rates), 5.0 * SYNC_MASTER_SLOWDOWN_MIN_RATIO)

    def test_high_rate_hard_seek_also_caps_the_master_rate(self) -> None:
        """고배속 시크 기준을 넘어도 두 재생기 배속을 함께 낮춰 시크 반복을 끊는지 검증"""
        plan = plan_sync_adjustment(3_000_000, 5.0, 60.0, 4)
        self.assertTrue(plan.should_seek)
        self.assertLess(plan.primary_rate, 5.0)
        self.assertAlmostEqual(plan.secondary_rate, plan.primary_rate)
        self.assertFalse(plan.reset_lag_ticks)

    def test_high_rate_nudge_is_not_used_for_secondary_side_drift(self) -> None:
        """고배속에서 종 재생기가 앞선 경우는 주 배속을 낮추지 않고 종만 늦추는지 검증"""
        plan = plan_sync_adjustment(-200_000, 5.0, 60.0, 3)
        self.assertFalse(plan.should_seek)
        self.assertAlmostEqual(plan.primary_rate, 5.0)
        self.assertLess(plan.secondary_rate, 5.0)

    def test_drift_back_within_two_frames_restores_both_rates(self) -> None:
        """감속 이력이 없는 상태에서 두 장 안으로 줄면 두 배속이 요청 배속으로 돌아오는지 검증"""
        lagging = plan_sync_adjustment(400_000, 5.0, 60.0, 5)
        self.assertLess(lagging.primary_rate, 5.0)
        restored = plan_sync_adjustment(10_000, 5.0, 60.0, 6)
        self.assertEqual((restored.primary_rate, restored.secondary_rate), (5.0, 5.0))
        self.assertFalse(restored.should_seek)
        self.assertTrue(restored.reset_lag_ticks)

    def test_high_rate_hysteresis_holds_converged_rate_and_avoids_over_slowing(self) -> None:
        """고배속 감속 뒤 수렴한 배속을 유지하고, 시각 차가 이미 줄면 추가 감속을 멈추는지 검증"""
        # - 이미 2.5배속으로 수렴한 뒤 두 장 안으로 들어와도 5배속으로 되튀지 않음
        held = plan_sync_adjustment(10_000, 5.0, 60.0, 3, effective_primary_rate=2.5)
        self.assertEqual((held.primary_rate, held.secondary_rate), (2.5, 2.5))
        self.assertFalse(held.should_seek)
        self.assertTrue(held.reset_lag_ticks)
        # - 시각 차가 직전 틱보다 줄고 있으면 따라잡는 중이므로 현재 배속을 유지
        catching_up = plan_sync_adjustment(
            600_000, 5.0, 60.0, 4, effective_primary_rate=2.5, previous_gap_us=900_000
        )
        self.assertEqual((catching_up.primary_rate, catching_up.secondary_rate), (2.5, 2.5))
        self.assertFalse(catching_up.should_seek)
        # - 시각 차가 계속 벌어지면 두 재생기 배속을 함께 낮춰 내부 시계 어긋남을 막음
        still_growing = plan_sync_adjustment(
            700_000, 5.0, 60.0, 4, effective_primary_rate=2.5, previous_gap_us=600_000
        )
        self.assertLess(still_growing.primary_rate, 2.5)
        self.assertAlmostEqual(still_growing.secondary_rate, still_growing.primary_rate)
        # - 감속 상태에서 종이 앞서면 현재 기준 배속 주변에서 종만 -4% 미세 조정
        sec_ahead = plan_sync_adjustment(-200_000, 5.0, 60.0, 0, effective_primary_rate=2.5)
        self.assertAlmostEqual(sec_ahead.primary_rate, 2.5)
        self.assertAlmostEqual(sec_ahead.secondary_rate, 2.5 * (1.0 - SYNC_RATE_NUDGE_RATIO))
        # - 고배속에서 종이 시크 기준 넘게 앞서도 감속 배속으로 시크
        sec_far = plan_sync_adjustment(-3_000_000, 5.0, 60.0, 0, effective_primary_rate=2.5)
        self.assertTrue(sec_far.should_seek)
        self.assertEqual((sec_far.primary_rate, sec_far.secondary_rate), (2.5, 2.5))

    def test_cooldown_is_long_enough_to_stop_a_high_rate_seek_storm(self) -> None:
        """고배속 보정 시크가 다시 몰아치지 않을 만큼 쿨다운이 긴지 검증"""
        self.assertGreaterEqual(SYNC_HARD_SEEK_COOLDOWN_SEC, 1.0)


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

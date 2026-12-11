"""동시 인코딩 수 계산과 완료 시각(makespan) 추정: 설정 값 우선, 자동 값은 인코더 종류와 코어 수로 제한"""

import unittest

from src.core.config import CONCURRENT_JOBS_MAX
from src.core.encode.encode_concurrency import (
    AUTO_JOBS_CPU,
    AUTO_JOBS_HARDWARE,
    makespan_sec,
    resolve_concurrency,
)


class TestResolveConcurrency(unittest.TestCase):
    """설정 값과 자동 규칙"""

    def test_explicit_setting_is_used_as_is(self) -> None:
        self.assertEqual(resolve_concurrency(2, is_hardware=True, cpu_count=16), 2)

    def test_explicit_setting_is_capped_at_input_maximum(self) -> None:
        self.assertEqual(resolve_concurrency(CONCURRENT_JOBS_MAX + 5, is_hardware=False, cpu_count=16), CONCURRENT_JOBS_MAX)

    def test_auto_uses_hardware_default_for_hardware_encoders(self) -> None:
        self.assertEqual(resolve_concurrency(0, is_hardware=True, cpu_count=16), AUTO_JOBS_HARDWARE)

    def test_auto_uses_cpu_default_for_software_encoders(self) -> None:
        self.assertEqual(resolve_concurrency(0, is_hardware=False, cpu_count=16), AUTO_JOBS_CPU)

    def test_auto_is_limited_by_core_count_and_never_below_one(self) -> None:
        self.assertEqual(resolve_concurrency(0, is_hardware=True, cpu_count=1), 1)
        self.assertEqual(resolve_concurrency(0, is_hardware=False, cpu_count=0), 1)


class TestMakespan(unittest.TestCase):
    """동시 인코딩 슬롯 배정으로 구한 완료 시각"""

    def test_single_slot_sums_every_video(self) -> None:
        self.assertAlmostEqual(makespan_sec([100.0, 200.0, 300.0], 1), 600.0)

    def test_more_slots_than_videos_uses_the_longest(self) -> None:
        self.assertAlmostEqual(makespan_sec([100.0, 600.0], 3), 600.0)

    def test_long_video_bounds_the_total(self) -> None:
        """긴 영상 하나가 전체 시간을 정하며 합계를 슬롯 수로 나눈 값과 다름"""
        self.assertAlmostEqual(makespan_sec([100.0, 100.0, 100.0, 600.0], 3), 700.0)

    def test_empty_and_zero_values_give_zero(self) -> None:
        self.assertEqual(makespan_sec([], 3), 0.0)
        self.assertEqual(makespan_sec([0.0, 0.0], 2), 0.0)

    def test_non_positive_slot_count_runs_one_at_a_time(self) -> None:
        self.assertAlmostEqual(makespan_sec([100.0, 200.0], 0), 300.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

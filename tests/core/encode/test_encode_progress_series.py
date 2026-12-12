"""본 인코딩 진행 샘플을 제한된 점 수의 비트레이트 시계열로 줄이는 수집기와 JSON 저장 형식 검증"""

import unittest

from src.core.encode.encode_progress import ProgressSample
from src.core.encode.encode_progress_series import (
    PROGRESS_SERIES_MAX_POINTS,
    ProgressSeries,
    ProgressSeriesCollector,
    ProgressSeriesPoint,
    series_from_json,
    series_to_json,
)


def _sample(
    *,
    out_time: float | None,
    size: int | None,
    frame: int | None = None,
) -> ProgressSample:
    return ProgressSample(
        frame=frame,
        fps=None,
        quality=None,
        bitrate_kbps=None,
        total_size_bytes=size,
        out_time_sec=out_time,
        speed=None,
        finished=False,
    )


class TestProgressSeriesCollector(unittest.TestCase):
    """구간 나누기, 점 수 상한, 값이 없을 때 점을 지어내지 않는지"""

    def test_long_run_is_capped_at_the_maximum_point_count(self) -> None:
        """0.5초 간격으로 긴 구간을 채워도 점 수가 상한을 넘지 않고 모든 구간을 채우는지"""
        duration = 1000.0
        collector = ProgressSeriesCollector(duration)
        for step in range(0, 2001):
            out_time = step * 0.5
            collector.add(
                _sample(out_time=out_time, size=int(out_time * 1000), frame=step),
                out_time / 2.0 + 1.0,
            )
        series = collector.build()
        self.assertEqual(len(series.points), PROGRESS_SERIES_MAX_POINTS)
        self.assertEqual(series.last_frame, 2000)
        assert series.average_speed is not None
        self.assertAlmostEqual(series.average_speed, duration / 501.0)
        self.assertAlmostEqual(series.points[0].bitrate_kbps, 8.0, delta=0.1)
        self.assertAlmostEqual(series.points[-1].bitrate_kbps, 8.0, delta=0.1)

    def test_short_run_keeps_only_observed_buckets(self) -> None:
        """샘플이 구간 수보다 적으면 지나간 구간의 점만 만들고 나머지는 비우는지"""
        collector = ProgressSeriesCollector(10.0)
        collector.add(_sample(out_time=0.0, size=0), 1.0)
        collector.add(_sample(out_time=1.0, size=1000), 2.0)
        collector.add(_sample(out_time=2.0, size=2000), 3.0)
        series = collector.build()
        self.assertEqual(len(series.points), 2)
        self.assertLess(len(series.points), PROGRESS_SERIES_MAX_POINTS)
        for point in series.points:
            self.assertAlmostEqual(point.bitrate_kbps, 8.0)
        assert series.average_speed is not None
        self.assertAlmostEqual(series.average_speed, 2.0 / 3.0)

    def test_missing_size_makes_no_points_but_keeps_speed(self) -> None:
        """누적 크기가 없는 샘플은 점을 만들지 않고, 출력 위치와 경과 시간으로 속도만 남기는지"""
        collector = ProgressSeriesCollector(10.0)
        collector.add(_sample(out_time=1.0, size=None), 2.0)
        collector.add(_sample(out_time=2.0, size=None), 4.0)
        series = collector.build()
        self.assertEqual(series.points, ())
        self.assertIsNone(series.last_frame)
        assert series.average_speed is not None
        self.assertAlmostEqual(series.average_speed, 0.5)

    def test_missing_time_makes_no_points_or_speed_but_keeps_frame(self) -> None:
        """출력 위치가 없는 샘플은 점과 속도를 만들지 않고 마지막 프레임 수만 남기는지"""
        collector = ProgressSeriesCollector(10.0)
        collector.add(_sample(out_time=None, size=100, frame=42), 1.0)
        collector.add(_sample(out_time=None, size=200, frame=84), 2.0)
        series = collector.build()
        self.assertEqual(series.points, ())
        self.assertIsNone(series.average_speed)
        self.assertEqual(series.last_frame, 84)

    def test_unknown_duration_makes_no_points(self) -> None:
        """원본 길이를 모르면 구간을 나누지 않고 점을 지어내지 않는지"""
        collector = ProgressSeriesCollector(0.0)
        collector.add(_sample(out_time=1.0, size=1000), 1.0)
        collector.add(_sample(out_time=2.0, size=2000), 2.0)
        series = collector.build()
        self.assertEqual(series.points, ())
        assert series.average_speed is not None
        self.assertAlmostEqual(series.average_speed, 1.0)


class TestProgressSeriesJson(unittest.TestCase):
    """저장한 JSON과 시계열의 왕복"""

    def test_series_round_trips_through_json(self) -> None:
        """점, 평균 속도, 마지막 프레임 수가 JSON을 거쳐 그대로 돌아오는지"""
        series = ProgressSeries(
            points=(ProgressSeriesPoint(1.5, 8.0), ProgressSeriesPoint(3.0, 4.5)),
            average_speed=1.25,
            last_frame=300,
        )
        restored = series_from_json(series_to_json(series))
        self.assertEqual(restored, series)

    def test_unreadable_entries_are_dropped(self) -> None:
        """해석할 수 없는 점과 값은 빼고 읽는지"""
        raw = '{"points": [[1.0, 2.0], ["x", 3.0], [4.0]], "average_speed": "fast", "last_frame": true}'
        self.assertEqual(series_from_json(raw), ProgressSeries(points=(ProgressSeriesPoint(1.0, 2.0),)))


if __name__ == "__main__":
    unittest.main(verbosity=2)

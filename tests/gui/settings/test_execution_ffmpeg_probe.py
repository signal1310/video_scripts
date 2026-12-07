"""인코딩 설정 페이지의 FFmpeg 상태 확인을 배경으로 넘기는 캐시, 스레드, 로더 검증"""

import os
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.encode.ffmpeg_capability import FfmpegCapability
from src.gui.settings.execution_ffmpeg_probe import (
    FfmpegProbeCache,
    FfmpegProbeLoader,
    FfmpegProbeThread,
    run_probe_thread_now,
    start_probe_thread,
)

_APP = QApplication.instance() or QApplication([])
_THREAD_WAIT_MS: int = 5000


def _usable(version_text: str = "6.1") -> FfmpegCapability:
    return FfmpegCapability("ffmpeg", version_text, (6, 1), usable=True)


def _probe_by_path(
    results: dict[str, FfmpegCapability], calls: list[str] | None = None
) -> Callable[[str], FfmpegCapability]:
    """경로별로 미리 정한 결과를 돌려주고, 호출한 경로를 기록하는 가짜 확인 함수"""

    def probe(path: str) -> FfmpegCapability:
        if calls is not None:
            calls.append(path)
        return results[path]

    return probe


class FfmpegProbeCacheTests(unittest.TestCase):
    """확인 함수와 경로별 결과 캐시 검증"""

    def test_put_then_get_returns_the_recorded_result(self) -> None:
        """넣은 결과를 같은 확인 함수와 경로로 꺼내는지 검증"""
        cache = FfmpegProbeCache()
        probe = _probe_by_path({})

        self.assertIsNone(cache.get(probe, "ffmpeg"))
        cache.put(probe, "ffmpeg", _usable())
        self.assertEqual(cache.get(probe, "ffmpeg"), _usable())

    def test_other_probe_or_path_is_not_a_hit(self) -> None:
        """확인 함수나 경로가 다르면 기록을 돌려주지 않는지 검증"""
        cache = FfmpegProbeCache()
        cache.put(_probe_by_path({}), "ffmpeg", _usable())
        other_probe = _probe_by_path({})

        self.assertIsNone(cache.get(other_probe, "ffmpeg"))
        self.assertIsNone(cache.get(_probe_by_path({}), "ffmpeg"))

    def test_clear_drops_every_record(self) -> None:
        """비우면 기록한 결과가 모두 사라지는지 검증"""
        cache = FfmpegProbeCache()
        probe = _probe_by_path({})
        cache.put(probe, "ffmpeg", _usable())

        cache.clear()

        self.assertIsNone(cache.get(probe, "ffmpeg"))


class FfmpegProbeLoaderTests(unittest.TestCase):
    """세대별 결과 전달과 캐시 기록 검증"""

    def test_result_is_delivered_once_and_cached(self) -> None:
        """확인이 끝나면 경로와 결과를 한 번 전달하고 캐시에 기록하는지 검증"""
        pending: list[FfmpegProbeThread] = []
        loaded: list[tuple[str, FfmpegCapability]] = []
        probe = _probe_by_path({"ffmpeg": _usable()})
        loader = FfmpegProbeLoader(probe, spawn=pending.append)
        loader.ready.connect(lambda path, result: loaded.append((path, result)))

        loader.start("ffmpeg")
        self.assertEqual(loaded, [])
        self.assertIsNone(loader.cached("ffmpeg"))

        pending[0].run()

        self.assertEqual(loaded, [("ffmpeg", _usable())])
        self.assertEqual(loader.cached("ffmpeg"), _usable())

    def test_stale_generation_result_is_dropped(self) -> None:
        """새 확인을 시작한 뒤 도착한 이전 세대 결과는 버리는지 검증"""
        pending: list[FfmpegProbeThread] = []
        loaded: list[tuple[str, FfmpegCapability]] = []
        probe = _probe_by_path({"old": _usable("5.1"), "new": _usable("6.1")})
        loader = FfmpegProbeLoader(probe, spawn=pending.append)
        loader.ready.connect(lambda path, result: loaded.append((path, result)))

        loader.start("old")
        loader.start("new")

        pending[0].run()
        self.assertEqual(loaded, [])
        self.assertIsNone(loader.cached("old"))

        pending[1].run()
        self.assertEqual(loaded, [("new", _usable("6.1"))])
        self.assertEqual(loader.cached("new"), _usable("6.1"))

    def test_probe_exception_becomes_an_unusable_result(self) -> None:
        """확인 함수가 처리하지 못한 예외를 던져도 사용 불가 결과로 전달되는지 검증"""

        def failing(_path: str) -> FfmpegCapability:
            raise ValueError("잘못된 경로")

        loaded: list[tuple[int, str, object]] = []
        thread = FfmpegProbeThread(1, "tools/ffmpeg.exe", failing)
        thread.loaded.connect(lambda generation, path, result: loaded.append((generation, path, result)))

        thread.run()

        self.assertEqual(len(loaded), 1)
        generation, path, result = loaded[0]
        self.assertEqual((generation, path), (1, "tools/ffmpeg.exe"))
        assert isinstance(result, FfmpegCapability)
        self.assertFalse(result.usable)
        self.assertIn("잘못된 경로", result.reason)

    def test_run_probe_thread_now_delivers_without_starting_a_thread(self) -> None:
        """주입한 즉시 실행기가 스레드를 띄우지 않고 같은 흐름에서 결과를 전달하는지 검증"""
        loaded: list[tuple[str, FfmpegCapability]] = []
        probe = _probe_by_path({"ffmpeg": _usable()})
        loader = FfmpegProbeLoader(probe, spawn=run_probe_thread_now)
        loader.ready.connect(lambda path, result: loaded.append((path, result)))

        loader.start("ffmpeg")

        self.assertEqual(loaded, [("ffmpeg", _usable())])
        self.assertEqual(loader.cached("ffmpeg"), _usable())

    def test_start_probe_thread_runs_the_probe_in_a_thread(self) -> None:
        """실제 실행기가 스레드를 띄워 확인을 실행하고 결과를 내보내는지 검증"""
        loaded: list[tuple[int, str, object]] = []
        thread = FfmpegProbeThread(3, "ffmpeg", _probe_by_path({"ffmpeg": _usable()}))
        thread.loaded.connect(lambda generation, path, result: loaded.append((generation, path, result)))

        start_probe_thread(thread)
        try:
            self.assertTrue(thread.wait(_THREAD_WAIT_MS))
        finally:
            _APP.processEvents()

        self.assertEqual(loaded, [(3, "ffmpeg", _usable())])


if __name__ == "__main__":
    unittest.main()

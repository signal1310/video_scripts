"""설정 대화상자 인코딩 페이지의 FFmpeg 상태 확인을 화면 스레드 밖에서 실행하는 모듈

- `ffmpeg -version`, `-encoders`, `-filters` 실행은 인코딩으로 부하가 걸린 PC에서 1초를 넘기므로 화면 스레드에서 직접 부르지 않음
- 경로별 결과를 캐시에 두어 페이지를 다시 보이거나 대화상자를 다시 열 때 같은 경로를 다시 확인하지 않음
- 워커는 주입한 확인 함수만 부르고 Qt 위젯을 만지지 않음(결과 전달은 신호)
- 새 확인을 시작하면 세대 번호가 달라져 늦게 도착한 이전 결과를 버림
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import cast

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from src.core.encode.ffmpeg_capability import FfmpegCapability

ProbeFn = Callable[[str], FfmpegCapability]
logger = logging.getLogger(__name__)

# - 페이지가 먼저 닫혀도 실행 중 스레드가 수거되지 않도록 모듈에서 참조를 붙들고, 끝나면 놓음
_LIVE_THREADS: set[FfmpegProbeThread] = set()


class FfmpegProbeCache:
    """확인 함수와 경로별 FFmpeg 확인 결과 캐시

    - 화면 스레드에서만 읽고 씀
    - 확인 함수까지 키에 넣어 시험용 주입 함수가 제품 함수의 결과를 받지 않게 함
    """

    def __init__(self) -> None:
        self._results: dict[tuple[ProbeFn, str], FfmpegCapability] = {}

    def get(self, probe: ProbeFn, path: str) -> FfmpegCapability | None:
        """확인 함수와 경로로 이미 확인한 결과. 아직 확인하지 않았으면 None"""
        return self._results.get((probe, path))

    def put(self, probe: ProbeFn, path: str, capability: FfmpegCapability) -> None:
        """확인 함수와 경로로 확인한 결과를 기록"""
        self._results[(probe, path)] = capability

    def clear(self) -> None:
        """기록한 결과를 모두 버림"""
        self._results.clear()


SHARED_FFMPEG_PROBE_CACHE: FfmpegProbeCache = FfmpegProbeCache()


class FfmpegProbeThread(QThread):
    """FFmpeg 확인을 한 번 실행해 세대 번호와 경로를 함께 내보내는 스레드"""

    loaded = pyqtSignal(int, str, object)

    def __init__(self, generation: int, path: str, probe: ProbeFn) -> None:
        super().__init__()
        self._generation: int = generation
        self._path: str = path
        self._probe: ProbeFn = probe

    def run(self) -> None:
        """확인을 실행해 결과를 내보냄

        - 확인 함수가 처리하지 못한 예외를 그대로 두면 QThread.run 밖으로 나가 프로세스가 중단되므로 여기서 막음
        - 막은 예외는 사용 불가 결과로 바꿔 상태 배지가 확인 중에 머물지 않게 함
        """
        try:
            capability = self._probe(self._path)
        except Exception as exc:
            logger.exception("FFmpeg 상태 확인 중 처리하지 못한 예외")
            capability = FfmpegCapability(
                self._path.strip() or "ffmpeg",
                "",
                None,
                usable=False,
                reason=f"FFmpeg 상태를 확인하지 못했습니다: {exc}",
            )
        self.loaded.emit(self._generation, self._path, capability)


def start_probe_thread(thread: FfmpegProbeThread) -> None:
    """스레드를 시작하고 끝날 때까지 모듈에서 참조를 유지"""
    _LIVE_THREADS.add(thread)
    thread.finished.connect(lambda: _LIVE_THREADS.discard(thread))
    thread.start()


def run_probe_thread_now(thread: FfmpegProbeThread) -> None:
    """스레드를 띄우지 않고 같은 스레드에서 본문을 실행(시험이 결정적으로 결과를 확인할 때 씀)"""
    thread.run()


class FfmpegProbeLoader(QObject):
    """FFmpeg 상태 확인을 배경에서 실행하고 최신 세대의 결과만 화면 스레드로 전달"""

    ready = pyqtSignal(str, object)

    def __init__(
        self,
        probe: ProbeFn,
        *,
        spawn: Callable[[FfmpegProbeThread], None] = start_probe_thread,
        cache: FfmpegProbeCache = SHARED_FFMPEG_PROBE_CACHE,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._probe: ProbeFn = probe
        self._spawn: Callable[[FfmpegProbeThread], None] = spawn
        self._cache: FfmpegProbeCache = cache
        self._generation: int = 0

    def cached(self, path: str) -> FfmpegCapability | None:
        """경로로 이미 확인한 결과. 아직 확인하지 않았으면 None"""
        return self._cache.get(self._probe, path)

    def start(self, path: str) -> None:
        """경로 확인을 새 세대로 시작. 세대가 바뀌므로 진행 중이던 이전 결과는 버려짐"""
        self._generation += 1
        thread = FfmpegProbeThread(self._generation, path, self._probe)
        thread.loaded.connect(self._on_loaded)
        self._spawn(thread)

    def _on_loaded(self, generation: int, path: str, capability: object) -> None:
        """최신 세대의 결과만 캐시에 기록하고 전달"""
        if generation != self._generation:
            return
        result = cast("FfmpegCapability", capability)
        self._cache.put(self._probe, path, result)
        self.ready.emit(path, result)

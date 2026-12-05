"""표의 예정 FFmpeg 명령 행별 캐시 모듈

- 인자 열, 셀 툴팁, 명령 복사가 같은 계획을 재사용하도록 파일명마다 한 번만 계산
- 축소 보간 방식은 실제 배치와 같이 영상별 지정을 먼저 보고, 공급 함수가 없으면 전역 설정을 씀
"""

from collections.abc import Callable

from src.core.config import ClassifierConfig
from src.core.models import VideoEvaluation
from src.service.encode.encode_preview import PlannedCommand

PlannedCommandFn = Callable[..., PlannedCommand | None]


class PlannedCommandCache:
    """영상별 예정 명령 캐시. 데이터나 설정이 바뀌면 `clear`로 비움"""

    def __init__(self) -> None:
        self._cache: dict[str, PlannedCommand | None] = {}
        self.scale_algorithm_provider: Callable[[str], str] | None = None

    def clear(self) -> None:
        """모든 행의 계획을 버럼"""
        self._cache.clear()

    def for_evaluation(
        self,
        ev: VideoEvaluation,
        config: ClassifierConfig,
        root_dir: str,
        planned_fn: PlannedCommandFn,
    ) -> PlannedCommand | None:
        """영상의 예정 FFmpeg 명령. 계획을 만들 수 없으면 None(만든 결과도 캐시해 다시 계산하지 않음)"""
        filename = ev.video.filename
        if filename in self._cache:
            return self._cache[filename]
        planned = planned_fn(
            ev,
            config,
            root_dir=root_dir,
            scale_algorithm=self._scale_algorithm_for(filename, config),
        )
        self._cache[filename] = planned
        return planned

    def _scale_algorithm_for(self, filename: str, config: ClassifierConfig) -> str:
        """영상 한 개의 축소 보간 방식. 공급 함수가 없으면 전역 설정"""
        if self.scale_algorithm_provider is not None:
            return self.scale_algorithm_provider(filename)
        return config.encode.scale_algorithm

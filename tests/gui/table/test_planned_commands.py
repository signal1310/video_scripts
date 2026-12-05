"""표의 예정 명령 캐시가 영상별 축소 보간 방식을 반영하고 행마다 한 번만 계산하는지 검증"""

import unittest
from unittest import mock

from src.core.config import ClassifierConfig
from src.gui.table.planned_commands import PlannedCommandCache
from src.service.encode.encode_preview import PlannedCommand
from tests._factories import make_eval, make_video

_PLANNED = PlannedCommand(command_line="ffmpeg -i a.mp4", summary="hevc cq 22.0", approximate=False)


class PlannedCommandCacheTests(unittest.TestCase):
    """계획 캐시의 재사용, 영상별 방식 선택, 캐시 비우기"""

    def test_planned_function_is_called_once_per_row(self) -> None:
        """같은 행은 한 번만 계산해 인자 열과 툴팁이 값을 재사용하는지 검증"""
        cache = PlannedCommandCache()
        ev = make_eval(make_video(filename="a.mp4"))
        planned = mock.Mock(return_value=_PLANNED)
        self.assertIs(cache.for_evaluation(ev, ClassifierConfig(), "", planned), _PLANNED)
        self.assertIs(cache.for_evaluation(ev, ClassifierConfig(), "", planned), _PLANNED)
        planned.assert_called_once()

    def test_provider_algorithm_is_passed_to_the_planned_function(self) -> None:
        """공급 함수가 돌려준 영상별 방식이 계획 입력으로 넘어가는지 검증"""
        cache = PlannedCommandCache()
        cache.scale_algorithm_provider = lambda name: "lanczos" if name == "a.mp4" else "area"
        ev = make_eval(make_video(filename="a.mp4"))
        planned = mock.Mock(return_value=_PLANNED)
        cache.for_evaluation(ev, ClassifierConfig(), "", planned)
        self.assertEqual(planned.call_args.kwargs["scale_algorithm"], "lanczos")

    def test_missing_provider_uses_the_global_setting(self) -> None:
        """공급 함수가 없으면 전역 설정 방식을 쓰는지 검증"""
        cache = PlannedCommandCache()
        config = ClassifierConfig()
        ev = make_eval(make_video(filename="a.mp4"))
        planned = mock.Mock(return_value=_PLANNED)
        cache.for_evaluation(ev, config, "", planned)
        self.assertEqual(planned.call_args.kwargs["scale_algorithm"], config.encode.scale_algorithm)

    def test_clear_forgets_cached_plans(self) -> None:
        """캐시를 비우면 다음 조회에서 다시 계산하는지 검증"""
        cache = PlannedCommandCache()
        ev = make_eval(make_video(filename="a.mp4"))
        planned = mock.Mock(return_value=_PLANNED)
        cache.for_evaluation(ev, ClassifierConfig(), "", planned)
        cache.clear()
        cache.for_evaluation(ev, ClassifierConfig(), "", planned)
        self.assertEqual(planned.call_count, 2)

    def test_missing_plan_is_cached_too(self) -> None:
        """계획을 만들 수 없는 행도 결과를 캐시해 다시 계산하지 않는지 검증"""
        cache = PlannedCommandCache()
        ev = make_eval(make_video(filename="a.mp4"))
        planned = mock.Mock(return_value=None)
        self.assertIsNone(cache.for_evaluation(ev, ClassifierConfig(), "", planned))
        self.assertIsNone(cache.for_evaluation(ev, ClassifierConfig(), "", planned))
        planned.assert_called_once()


if __name__ == "__main__":
    unittest.main()

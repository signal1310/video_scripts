"""동시 인코딩 수 계산과 완료 시각(makespan) 추정 모듈(4.5절)

- 설정 값 1 이상은 그대로 쓰고(상한 적용), 0은 인코더 종류별 자동 값을 씀
- 자동 값(NVENC 3, x265 2)은 커밋 4 실측에서 변경 근거가 없어 유지
"""

from collections.abc import Sequence

from src.core.config import CONCURRENT_JOBS_MAX

AUTO_JOBS_HARDWARE: int = 3
AUTO_JOBS_CPU: int = 2


def resolve_concurrency(configured: int, *, is_hardware: bool, cpu_count: int) -> int:
    """설정과 인코더 종류, 논리 코어 수로 실제 동시 실행 수를 정함(최소 1)"""
    if configured > 0:
        return min(configured, CONCURRENT_JOBS_MAX)
    automatic = AUTO_JOBS_HARDWARE if is_hardware else AUTO_JOBS_CPU
    return max(1, min(automatic, cpu_count))


def makespan_sec(durations_sec: Sequence[float], slots: int) -> float:
    """영상별 소요 시간을 순서대로 빈 슬롯에 배정할 때 마지막 슬롯이 끝나는 시각(초)

    - 영상마다 가장 먼저 비는 슬롯에 넣는 탐욕 배정이므로, 긴 영상 하나가 전체 시간을 정하게 됨
    - 합계를 슬롯 수로 나누는 방식과 달리 동시 실행이 실제로 겹치는 만큼만 줄어듦
    - 슬롯 수가 영상 수보다 많으면 가장 긴 영상 하나의 시간이 전체 시간
    """
    count = max(slots, 1)
    free = [0.0] * count
    for duration in durations_sec:
        index = free.index(min(free))
        free[index] += max(0.0, duration)
    return max(free)

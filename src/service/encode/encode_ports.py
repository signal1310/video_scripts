"""인코딩 실행부의 외부 인터페이스와 기본 구현: FFmpeg 프로세스와 ffprobe 호출

- 서비스는 이 인터페이스만 보고, 단위 테스트는 같은 시그니처의 가짜 구현을 주입함
"""

import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from src.core.analysis.prober import run_ffprobe
from src.core.encode.encode_process import EncodeProcess, ProcessOutcome
from src.core.encode.encode_state import EncodeState
from src.core.exceptions import DomainInterruptedError, DomainRuntimeError, DomainTimeoutError


class EncodeProcessLike(Protocol):
    """인코딩 프로세스의 실행과 제어 인터페이스(EncodeProcess와 동일 시그니처)"""

    def start(self) -> None:
        """프로세스를 시작"""
        ...

    def pause(self) -> None:
        """프로세스를 일시중지"""
        ...

    def resume(self) -> None:
        """일시중지한 프로세스를 재개"""
        ...

    def set_priority(self, name: str) -> None:
        """설정 우선순위 이름을 프로세스에 적용"""
        ...

    def cancel(self) -> None:
        """프로세스를 취소(종료)"""
        ...

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        """종료를 기다려 결과를 반환"""
        ...



ProcessFactory = Callable[[Sequence[str], Callable[[str], None]], EncodeProcessLike]


ProbeFn = Callable[[str, tuple[str, ...], threading.Event], dict[str, Any]]

# - 원본과 결과의 스트림 배치를 읽는 ffprobe 인자. 두 검사가 같은 정의를 씀
LAYOUT_PROBE_ARGS: tuple[str, ...] = ("-show_streams", "-show_format", "-show_chapters")

# - 기록 행 하나의 필드 갱신 호출 계약(EncodeRunner._update와 같은 시그니처)
UpdateFields = Callable[[int, str, Mapping[str, object]], None]
# - 기대 상태인 행만 갱신하는 호출 계약. 실제로 바뀌었으면 참
UpdateFieldsIfState = Callable[[int, str, Mapping[str, object], EncodeState], bool]

# - 항목 실행 중 회복 가능한 오류: 배치를 멈추지 않고 그 항목만 실패나 대기로 기록
RECOVERABLE_ERRORS: tuple[type[Exception], ...] = (
    DomainRuntimeError,
    DomainTimeoutError,
    DomainInterruptedError,
    OSError,
    ValueError,
)



def default_probe(ffprobe: str) -> ProbeFn:
    """ffprobe 실행 파일 경로로 실제 probe 함수를 만듦"""
    def probe(path: str, args: tuple[str, ...], cancel: threading.Event) -> dict[str, Any]:
        return run_ffprobe(path, extra_args=args, cancel_event=cancel, ffprobe=ffprobe)

    return probe



def default_process_factory(args: Sequence[str], on_line: Callable[[str], None]) -> EncodeProcessLike:
    """실제 FFmpeg 인코딩 프로세스를 만듦"""
    return EncodeProcess(args, on_progress_line=on_line)

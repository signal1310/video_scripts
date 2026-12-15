"""대표 구간 병렬 시험 인코딩 실행 엔진(절약 사전 예측과 품질 자동 조정 공용)

- 본 인코딩 인자 빌더(`build_sample_ffmpeg_args`)를 그대로 받아 구간만 다르게 실행
- 병렬 샘플 프로세스 묶음을 `PauseControl` 항목 하나로 등록해 중지와 일시중지를 전파
- 산출물은 임시 폴더에만 쓰고 호출이 끝나면 지움
"""

import concurrent.futures
import logging
import os
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass

import psutil

from src.core.command_history import STAGE_SAMPLE_ENCODE, command_scope
from src.core.encode.encode_plan import EncodePlan
from src.core.encode.encode_process import ProcessOutcome
from src.core.encode.quality_tuning import SAMPLE_PARALLEL_WORKERS
from src.service.encode.encode_pause import PauseControl
from src.service.encode.encode_ports import EncodeProcessLike, ProcessFactory

logger = logging.getLogger(__name__)
SampleArgsBuilder = Callable[..., list[str]]
# - 샘플 산출물 파일 이름: 인코더가 쓰는 경로와 지표 측정이 읽는 경로가 어긋나지 않도록 한 곳에서 생성
SAMPLE_SEGMENT_NAME_TEMPLATE: str = "seg_{index}.mp4"


def sample_segment_path(directory: str, index: int) -> str:
    """샘플 구간 산출물 경로 생성

    - 샘플 엔진이 쓰는 파일과 지표 측정이 읽는 파일이 같은 이름이 되게 호출자가 함께 씀
    """
    return os.path.join(directory, SAMPLE_SEGMENT_NAME_TEMPLATE.format(index=index))


@dataclass(frozen=True, slots=True)
class SamplePassOutcome:
    """샘플 구간 한 번의 실행 결과: 출력 바이트 합계, 성공 구간 수, 취소 여부"""

    total_bytes: int
    succeeded_segments: int
    segment_count: int
    cancelled: bool


class SampleGroupProcess:
    """병렬 샘플 프로세스 묶음을 PauseControl 항목 하나로 연결해 중지, 일시중지를 전파"""

    def __init__(self, priority: str | None = None) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._procs: set[EncodeProcessLike] = set()
        self._paused_procs: set[EncodeProcessLike] = set()
        self._paused: bool = False
        self._cancelled: bool = False
        self._priority: str | None = priority

    @property
    def is_cancelled(self) -> bool:
        """중지 요청을 받았으면 참"""
        with self._lock:
            return self._cancelled

    def launch(self, proc: EncodeProcessLike) -> bool:
        """프로세스를 시작하고 등록. 이미 중지됨이면 시작하지 않고 취소해 거짓

        - 일시중지 상태에서 시작한 프로세스는 시작 직후 한 번 멈추고 `_paused_procs`에 넣어,
          다음 재개 한 번이 이 프로세스를 정확히 한 번 되돌리게 함
        - 시작, 등록, 첫 멈춤을 모두 잠금 안에서 처리해 재개가 멈춤보다 먼저 실행되는 경쟁을 막음
          (멈춤은 대기가 아니라 즉시 끝나는 정지 요청)
        - 설정 우선순위가 있으면 시작 직후 적용해 병렬 샘플도 본 인코딩과 같은 순위로 돎
        """
        with self._lock:
            if self._cancelled:
                proc.cancel()
                return False
            proc.start()
            self._procs.add(proc)
            if self._priority is not None:
                _apply_priority(proc, self._priority)
            if self._paused:
                proc.pause()
                self._paused_procs.add(proc)
            return True

    def unregister(self, proc: EncodeProcessLike) -> None:
        """완료된 샘플 프로세스를 목록에서 제거"""
        with self._lock:
            self._procs.discard(proc)
            self._paused_procs.discard(proc)

    def start(self) -> None:
        """개별 샘플 프로세스가 시작을 맡으므로 묶음 시작은 동작 없음"""

    def wait(self, timeout: float | None = None) -> ProcessOutcome:
        """개별 샘플 스레드가 종료 대기를 맡음"""
        return ProcessOutcome(returncode=0, cancelled=self.is_cancelled, stderr_tail=())

    def cancel(self) -> None:
        """실행 중인 모든 샘플 프로세스에 즉시 중지 전달"""
        with self._lock:
            self._cancelled = True
            procs = list(self._procs)
        for proc in procs:
            proc.cancel()

    def pause(self) -> None:
        """실행 중인 샘플 프로세스를 일시중지하고 일시중지 상태를 기억

        - 일시중지 상태에서 시작하는 프로세스도 `launch`가 같은 상태를 보고 멈추게 함
        """
        with self._lock:
            self._paused = True
            procs = [proc for proc in self._procs if proc not in self._paused_procs]
            self._paused_procs.update(procs)
        for proc in procs:
            proc.pause()

    def resume(self) -> None:
        """일시중지 상태를 풀고 멈춘 샘플 프로세스만 다시 실행해 멈춤과 재개 횟수를 맞춤"""
        with self._lock:
            self._paused = False
            procs = list(self._paused_procs)
            self._paused_procs.clear()
        for proc in procs:
            proc.resume()

    def set_priority(self, name: str) -> None:
        """우선순위를 기억하고 실행 중인 샘플 프로세스 전체에 적용

        - 이후 시작하는 프로세스도 `launch`가 같은 값을 적용해 병렬 샘플 전체가 같은 순위로 돎
        - 한 프로세스의 우선순위 변경 실패는 나머지 프로세스 적용을 막지 않음
        """
        with self._lock:
            self._priority = name
            procs = list(self._procs)
        for proc in procs:
            _apply_priority(proc, name)

    @property
    def pid(self) -> int | None:
        """묶음 프로세스는 단일 PID가 없음"""
        return None


def _apply_priority(proc: EncodeProcessLike, name: str) -> None:
    """프로세스 하나에 우선순위를 적용하고 실패는 경고만 남김

    - 우선순위 변경 실패가 샘플 인코딩 자체를 막지 않게 본 인코딩과 같은 처리
    """
    try:
        proc.set_priority(name)
    except (OSError, psutil.Error) as error:
        logger.warning("샘플 인코딩 프로세스 우선순위를 바꾸지 못했습니다: %s", error)


def run_sample_pass(
    *,
    batch_id: int,
    source_path: str,
    plan: EncodePlan,
    ffmpeg_exec: str,
    process_factory: ProcessFactory,
    abort: threading.Event,
    segments: tuple[tuple[float, float], ...],
    quality: float,
    build_args: SampleArgsBuilder,
    control: PauseControl | None = None,
    on_segment_done: Callable[[int], None] | None = None,
    temp_prefix: str = "sample_",
    output_dir: str | None = None,
    process_priority: str | None = None,
) -> SamplePassOutcome:
    """대표 구간들을 병렬로 인코딩하고 출력 바이트 합계와 성공 구간 수를 반환

    - 취소되면 `cancelled`가 참이고 그때까지의 바이트만 담음
    - 프로세스 실패 구간은 성공으로 세지 않고 0바이트로 둠
    - `on_segment_done`은 구간 하나가 끝날 때마다 완료 수를 받음
    - `output_dir`을 주면 그 폴더에 `seg_{번호}.mp4`를 남겨 호출자가 지표 측정에 쓰고 지우지 않음
    - `process_priority`를 주면 병렬 샘플 프로세스도 본 인코딩과 같은 우선순위로 시작
    """
    total_segs = len(segments)
    if abort.is_set() or total_segs == 0:
        return SamplePassOutcome(
            total_bytes=0,
            succeeded_segments=0,
            segment_count=total_segs,
            cancelled=abort.is_set(),
        )

    group = SampleGroupProcess(priority=process_priority)
    if control is not None and not control.launch(source_path, batch_id, group):
        return SamplePassOutcome(
            total_bytes=0,
            succeeded_segments=0,
            segment_count=total_segs,
            cancelled=True,
        )
    if output_dir is not None:
        try:
            return _run_segments(
                output_dir,
                source_path=source_path,
                segments=segments,
                plan=plan,
                ffmpeg_exec=ffmpeg_exec,
                process_factory=process_factory,
                abort=abort,
                quality=quality,
                build_args=build_args,
                group=group,
                on_segment_done=on_segment_done,
            )
        finally:
            if control is not None:
                control.release(source_path)
    try:
        with tempfile.TemporaryDirectory(prefix=temp_prefix) as tmp_dir:
            return _run_segments(
                tmp_dir,
                source_path=source_path,
                segments=segments,
                plan=plan,
                ffmpeg_exec=ffmpeg_exec,
                process_factory=process_factory,
                abort=abort,
                quality=quality,
                build_args=build_args,
                group=group,
                on_segment_done=on_segment_done,
            )
    finally:
        if control is not None:
            control.release(source_path)


def _run_segments(
    tmp_dir: str,
    *,
    source_path: str,
    segments: tuple[tuple[float, float], ...],
    plan: EncodePlan,
    ffmpeg_exec: str,
    process_factory: ProcessFactory,
    abort: threading.Event,
    quality: float,
    build_args: SampleArgsBuilder,
    group: SampleGroupProcess,
    on_segment_done: Callable[[int], None] | None,
) -> SamplePassOutcome:
    """구간들을 병렬 실행해 출력 바이트를 합산. 취소 구간은 성공으로 세지 않음"""
    total_segs = len(segments)

    def _encode_one(index_seg: tuple[int, tuple[float, float]]) -> tuple[bool, bool, int]:
        idx, (start_sec, seg_sec) = index_seg
        if abort.is_set() or group.is_cancelled:
            return True, False, 0
        out_path = sample_segment_path(tmp_dir, idx)
        args = build_args(
            plan,
            start_sec=start_sec,
            duration_sec=seg_sec,
            part_path=out_path,
            quality=quality,
            ffmpeg_executable=ffmpeg_exec,
        )
        proc = process_factory(args, lambda _line: None)
        if not group.launch(proc):
            return True, False, 0
        try:
            with command_scope(
                STAGE_SAMPLE_ENCODE, args, target=source_path, source_path=source_path
            ) as handle:
                outcome = proc.wait()
                handle.exit_code = None if outcome.cancelled else outcome.returncode
        finally:
            group.unregister(proc)
        if outcome.cancelled or abort.is_set() or group.is_cancelled:
            return True, False, 0
        if outcome.returncode != 0 or not os.path.exists(out_path):
            return False, False, 0
        return False, True, os.path.getsize(out_path)

    total_bytes = 0
    succeeded = 0
    done_count = 0
    cancelled_any = False
    workers = min(SAMPLE_PARALLEL_WORKERS, total_segs, os.cpu_count() or 1)
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(_encode_one, item) for item in enumerate(segments)]
        for future in concurrent.futures.as_completed(futures):
            cancelled, ok, seg_bytes = future.result()
            if cancelled:
                cancelled_any = True
                group.cancel()
                continue
            done_count += 1
            if ok:
                succeeded += 1
                total_bytes += seg_bytes
            if on_segment_done is not None:
                on_segment_done(done_count)
    return SamplePassOutcome(
        total_bytes=total_bytes,
        succeeded_segments=succeeded,
        segment_count=total_segs,
        cancelled=cancelled_any,
    )



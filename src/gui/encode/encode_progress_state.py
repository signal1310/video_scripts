"""인코딩 진행 창의 진행 집계와 상태 전이 (Qt 비의존)

- 창은 위젯, 신호 연결, 그리기를 맡고, 진행 표본의 집계와 배치/항목 상태 전이는 이 객체가 소유
- 시각은 생성자로 받은 시계 호출자를 통해서만 읽어, 창의 시계 테스트 대역이 그대로 쓰임
- 상태를 바꾸는 메서드가 그 상태를 소유하고, 창은 읽기 속성과 조회 메서드로 값만 가져감
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from src.core.encode.encode_batch_book import ENCODED_STATES, EncodeBatchBook
from src.core.encode.encode_progress import PausableClock, ProgressSample
from src.core.encode.encode_progress_estimate import (
    RateWindow,
    RemainingEstimate,
    RemainingEstimator,
    VideoWork,
    estimate_ready,
    monotonic_position,
    remaining_by_rate,
    remaining_text,
    work_fraction,
    work_plan_by_path,
)
from src.core.encode.encode_progress_run import RunScope
from src.core.encode.encode_progress_values import (
    DiscardRow,
    ResultRow,
    batch_speed_values,
    display_fraction,
    reached_position_sec,
)
from src.core.encode.encode_state import EncodeState
from src.service.encode.encode_events import PHASE_MAIN, TuningPhase
from src.service.encode.encode_job import EncodeJob

# - 정상 완료로 보는 상태. 처리한 작업량을 계획 길이 전체로 셈(폐기와 실패는 도달한 위치만 셈)
WHOLE_WORK_STATES: frozenset[EncodeState] = frozenset({EncodeState.DONE, EncodeState.REPLACE_PENDING})


@dataclass(frozen=True, slots=True)
class ProgressObservation:
    """진행 표본 하나를 집계한 뒤 카드 그리기에 넘기는 값"""

    job: EncodeJob
    fraction: float | None
    encoder_label: str
    phase: TuningPhase | None
    remaining_sec: float | None
    remaining_ready: bool


class EncodeProgressState:
    """인코딩 배치의 항목별 계획, 진행 위치, 속도, 남은 시간과 배치 상태를 소유"""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock: Callable[[], float] = clock
        self._jobs: dict[str, EncodeJob] = {}
        self._speeds: dict[str, float | None] = {}
        self._last_positions: dict[str, float] = {}
        self._item_rates: dict[str, RateWindow] = {}
        self._plans: dict[str, tuple[float, float]] = {}
        self._estimator: RemainingEstimator = RemainingEstimator()
        # - 일시중지 시간을 뺀 배치 경과. 남은 시간 창과 작업 속도의 시간 축
        self._active_clock: PausableClock = PausableClock(0.0)
        self._overall_fraction: float | None = None
        # - 첫 진행 이벤트의 활성 경과 초. 준비 단계를 뺀 인코딩 경과 시간의 기준
        self._encode_started_at: float | None = None
        self._phases: dict[str, TuningPhase] = {}
        # - 정밀 결정이 원본 해상도를 채택해 바뀐 최대 비트레이트. 본 인코딩 단계 이벤트가 채움
        self._maxrates: dict[str, int | None] = {}
        self._result_rows: dict[str, ResultRow] = {}
        self._discard_rows: dict[str, DiscardRow] = {}
        self._run: RunScope = RunScope()
        self._order: dict[str, int] = {}
        self._total: int = 0
        self._encoder_label: str = ""
        self._batch_id: int = 0
        self._batch_paused: bool = False
        self._finished: bool = False
        self._stopped: bool = False
        self._ended_at: float | None = None
        self._stop_all_requested: bool = False

    @property
    def jobs(self) -> Mapping[str, EncodeJob]:
        """이번 배치의 영상별 작업"""
        return self._jobs

    @property
    def result_rows(self) -> Mapping[str, ResultRow]:
        """영상별 완료 결과 값"""
        return self._result_rows

    @property
    def discard_rows(self) -> Mapping[str, DiscardRow]:
        """영상별 폐기 결과 값"""
        return self._discard_rows

    @property
    def total(self) -> int:
        """배치 대상 수"""
        return self._total

    @property
    def encoder_label(self) -> str:
        """인코더 표기"""
        return self._encoder_label

    @property
    def batch_id(self) -> int:
        """진행 이벤트에서 받은 배치 번호. 모르면 0"""
        return self._batch_id

    @property
    def batch_paused(self) -> bool:
        """전체 일시중지 상태인지 여부"""
        return self._batch_paused

    @property
    def finished(self) -> bool:
        """배치가 끝났는지 여부"""
        return self._finished

    @property
    def stopped(self) -> bool:
        """배치가 중지로 끝났는지 여부"""
        return self._stopped

    def is_active(self) -> bool:
        """배치가 돌고 있는지. 대상이 있고 아직 끝나지 않았으면 참"""
        return self._total > 0 and not self._finished

    def order(self, path: str) -> int:
        """카드 정렬에 쓰는 항목 순번. 모르면 0"""
        return self._order.get(path, 0)

    def begin_plan(self) -> None:
        """브리핑 단계로 되돌려 진행 수치와 완료/중지 상태를 초기화"""
        self._total = 0
        self._finished = False
        self._stopped = False
        self._batch_paused = False
        # - 지난 배치의 종료 시각이 남아 있으면 경과가 그 값에 고정되므로 함께 지움
        self._ended_at = None

    def start_batch(
        self,
        jobs: Mapping[str, EncodeJob],
        *,
        total: int,
        encoder_label: str,
        batch_id: int,
        workers: int,
        tune_budget_sec: float,
        book: EncodeBatchBook,
    ) -> None:
        """새 배치의 항목 계획과 배치 값을 받고 진행 상태를 새로 시작"""
        self._order = {path: index for index, path in enumerate(jobs, start=1)}
        self._jobs = dict(jobs)
        self._plans = work_plan_by_path(
            {
                path: VideoWork(
                    duration_sec=job.source_duration_sec,
                    fps=job.fps,
                    output_size=job.output_size,
                    crop_filter=job.crop_filter,
                    source_width=job.source_width,
                    source_height=job.source_height,
                )
                for path, job in self._jobs.items()
            }
        )
        self._estimator = RemainingEstimator(workers)
        self._estimator.start(
            self._plans,
            {path for path, job in self._jobs.items() if job.precise_tune},
            tune_budget_sec,
        )
        self._active_clock = PausableClock(0.0)
        self._run.start(book.items())
        self._total = total
        self._encoder_label = encoder_label
        self._batch_id = batch_id
        self._result_rows = {}
        self._discard_rows = {}
        self._last_positions = {}
        self._speeds = {}
        self._phases = {}
        self._item_rates = {}
        self._overall_fraction = None
        self._encode_started_at = None
        self._maxrates = {path: job.maxrate_kbps for path, job in self._jobs.items()}
        self._batch_paused = False
        self._finished = False
        self._stopped = False
        self._ended_at = None
        self._stop_all_requested = False

    def note_batch_id(self, batch_id: int) -> None:
        """마지막 이벤트의 배치 번호를 기억. 남은 시간 추적 줄이 어느 배치인지 적는 데 씀"""
        self._batch_id = batch_id

    def set_result(self, row: ResultRow) -> None:
        """완료 항목의 결과 값 저장"""
        self._result_rows[row.source_path] = row

    def set_discard(self, row: DiscardRow) -> None:
        """폐기 항목의 크기 값 저장

        - 같은 항목의 앞선 결과 줄은 지워, 지운 결과를 완료분 절약 합계가 계속 세지 않게 함
        """
        self._result_rows.pop(row.source_path, None)
        self._discard_rows[row.source_path] = row

    def forget_path(self, path: str) -> None:
        """카드가 사라진 항목의 진행 수치를 버림. 남은 시간과 결과 표시에는 이력이 필요 없음"""
        self._speeds.pop(path, None)
        self._phases.pop(path, None)
        self._item_rates.pop(path, None)


    def observe_phase(self, path: str, phase: TuningPhase) -> EncodeJob | None:
        """단계 이벤트를 반영하고, 대상 작업이 있으면 돌려줌. 본 인코딩이면 최대 비트레이트도 기록"""
        job = self._jobs.get(path)
        if job is None:
            return None
        self._phases[path] = phase
        if phase.stage == PHASE_MAIN:
            self._estimator.mark_main(path, self.active_elapsed())
            # - 정밀 결정이 원본 해상도를 채택하면 계획의 상한이 바뀌므로 카드 그래프 기준선도 함께 고침
            self._maxrates[path] = phase.maxrate_kbps
        else:
            self._estimator.mark_started(path, self.active_elapsed())
        return job

    def observe_progress(self, path: str, sample: ProgressSample, elapsed_sec: float) -> ProgressObservation | None:
        """진행 표본을 집계하고 카드 그리기에 필요한 값을 돌려줌. 대상 작업이 없으면 None"""
        job = self._jobs.get(path)
        if job is None:
            return None
        # - 진행 이벤트는 본 인코딩에서만 오므로 단계 이벤트를 놓쳐도 본 인코딩 시작으로 봄
        self._estimator.mark_main(path, self.active_elapsed())
        if self._encode_started_at is None:
            self._encode_started_at = self.active_elapsed()
        duration = job.source_duration_sec
        fraction = display_fraction(sample.out_time_sec, sample.frame, duration, job.fps)
        self._speeds[path] = sample.speed
        if sample.out_time_sec is not None or sample.frame is not None:
            position = reached_position_sec(sample.out_time_sec, sample.frame, duration, job.fps)
            # - 재시작으로 위치가 줄어도 앞서 인정한 위치를 유지해 남은 시간과 막대가 되돌아가지 않게 함
            self._last_positions[path] = monotonic_position(self._last_positions.get(path), position)
        else:
            self._last_positions.setdefault(path, 0.0)
        # - 영상별 속도는 개별, 전체 일시중지를 모두 뺀 항목 경과 시간으로 셈
        self._item_rates.setdefault(path, RateWindow()).add(elapsed_sec, self._last_positions[path])
        return ProgressObservation(
            job=job,
            fraction=fraction,
            encoder_label=self._encoder_label,
            phase=self._phases.get(path),
            remaining_sec=self.item_remaining_sec(path),
            remaining_ready=estimate_ready(fraction, elapsed_sec),
        )

    def cancel_in_run(self, path: str) -> None:
        """개별 중지로 대기로 돌아간 항목을 이번 실행의 남은 작업에서 뺌"""
        self._run.mark_cancelled(path)

    def set_batch_paused(self, paused: bool) -> None:
        """전체 일시중지 상태를 기록하고 일시중지 구간을 배치 시계에서 뺌"""
        self._batch_paused = paused
        if paused:
            self._active_clock.pause(self._clock())
        else:
            self._active_clock.resume(self._clock())

    def finish_batch(self) -> None:
        """배치 종료를 기록. 경과를 끝난 시점에 고정하고 일시중지 상태를 푸름"""
        self._finished = True
        self._ended_at = self._clock()
        self._batch_paused = False

    def stop_all(self) -> None:
        """전체 중지 요청을 기록"""
        self._stopped = True
        self._stop_all_requested = True

    def request_stop_after(self) -> None:
        """현재 영상 후 중지 예약을 기록. 끝난 뒤 머리글을 중지 문구로 바꿈"""
        self._stopped = True

    def clear_stop_after_request(self) -> None:
        """현재 영상 후 중지 예약을 취소한 뒤, 전체 중지 여부만 남김"""
        self._stopped = self._stop_all_requested

    def active_elapsed(self) -> float:
        """일시중지 시간을 뺀 배치 경과 초. 전체 남은 시간과 작업 속도를 이 시간 축으로 셈"""
        return self._active_clock.elapsed(self._clock())

    def batch_elapsed(self) -> float:
        """배치 경과 시간. 배치가 끝나면 끝난 시점에 고정해 더 늘어나지 않게 함"""
        return self._clock() if self._ended_at is None else self._ended_at

    def encode_elapsed(self, elapsed: float) -> float:
        """준비 단계를 뺀 인코딩 경과 시간. 첫 진행 이벤트 전에는 0"""
        if self._encode_started_at is None:
            return 0.0
        return max(elapsed - self._encode_started_at, 0.0)


    def work_rows(self, book: EncodeBatchBook) -> tuple[list[str], list[bool], list[float]]:
        """이번 실행 대상의 (경로, 끝났는지, 처리한 위치). 남은 시간 추정과 작업량 막대의 입력

        - 정상 완료는 계획 길이를 처리한 위치로 올려 작업량 전체를 세게 함
        - 폐기와 실패는 실제로 도달한 위치를 그대로 둬 처리하지 못한 몫이 속도를 부풀리지 않게 함
        """
        paths = self._run.active_paths(book.items(), self._last_positions)
        states = [book.state_of(path) for path in paths]
        finished = [state in ENCODED_STATES for state in states]
        positions = [
            self._plans.get(path, (0.0, 0.0))[1]
            if state in WHOLE_WORK_STATES
            else self._last_positions.get(path, 0.0)
            for path, state in zip(paths, states, strict=True)
        ]
        return paths, finished, positions

    def overall_fraction_now(
        self, paths: Sequence[str], finished: Sequence[bool], positions: Sequence[float]
    ) -> float | None:
        """이번 실행의 작업량 가중 진행 비율. 배치를 끝까지 마쳤으면 1, 진행할 대상이 없으면 None

        - 갱신마다 줄지 않도록 직전 값을 함께 넘겨 재시작으로 위치가 줄어도 막대가 되돌아가지 않게 함
        """
        if self._finished:
            self._overall_fraction = 1.0 if self._total > 0 else None
            return self._overall_fraction
        plan = [self._plans.get(path, (0.0, 0.0)) for path in paths]
        fraction = work_fraction(plan, finished, positions, previous_fraction=self._overall_fraction)
        self._overall_fraction = fraction
        return fraction

    def remaining_estimate(
        self, paths: Sequence[str], finished: Sequence[bool], positions: Sequence[float]
    ) -> RemainingEstimate | None:
        """지금 상태의 작업량 가중 남은 시간 추정. 작업 속도를 아직 모르면 None"""
        return self._estimator.update(self.active_elapsed(), paths, finished, positions)

    def item_remaining_sec(self, path: str) -> float | None:
        """항목 하나의 남은 시간. 그 항목의 최근 속도로 마지막 표본의 남은 길이를 나눔"""
        job = self._jobs.get(path)
        window = self._item_rates.get(path)
        if job is None or window is None:
            return None
        sample = window.last_sample()
        if sample is None:
            return None
        _sample_at, processed = sample
        return remaining_by_rate(job.source_duration_sec, processed, window.rate())

    def overall_remaining_text(self, estimate: RemainingEstimate | None, fraction: float | None) -> str:
        """전체 남은 시간 문구. 작업량 가중 추정이 준비되기 전에는 계산 중"""
        ready = estimate_ready(fraction, self.encode_elapsed(self.active_elapsed()))
        if not ready:
            return remaining_text(None, ready=False)
        seconds = None if estimate is None else estimate.seconds
        return remaining_text(seconds, ready=True)

    def speed_values(
        self, card_paths: Sequence[str], book: EncodeBatchBook, elapsed: float
    ) -> tuple[float | None, float | None]:
        """진행 중 영상의 배속 평균과, 이번 실행에서 처리한 영상 길이를 경과 시간으로 나눈 평균 배속"""
        processed = self._run.encoded_positions(book.items(), self._last_positions)
        return batch_speed_values(
            [self._speeds.get(path) for path in card_paths],
            [self._last_positions.get(path, 0.0) for path in card_paths],
            processed,
            elapsed,
        )

    def maxrate_for(self, path: str, job: EncodeJob) -> int | None:
        """카드 그래프 기준선에 쓰는 최대 비트레이트. 바뀐 값이 없으면 계획 값"""
        return self._maxrates.get(path, job.maxrate_kbps)

    def trace_items(self) -> dict[str, tuple[float | None, float | None]]:
        """남은 시간 추적 줄에 적을 항목별 (최근 속도, 남은 초)"""
        return {path: (window.rate(), self.item_remaining_sec(path)) for path, window in self._item_rates.items()}


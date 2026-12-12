"""인코딩 실행 컨트롤러: 배치 생성, 전용 워커 시작, 큐 배출과 실행 중 제어를 맡음

- 화면 스레드에서만 호출. 워커가 채운 큐는 화면 스레드 타이머가 주기적으로 비움(쟁점 C)
- 시작 확인과 원본 교체 확인은 통합 창의 시작 흐름이 맡고, 이 컨트롤러는 확인하지 않음
"""

import logging
import os
import queue
from collections.abc import Callable, Sequence
from functools import partial
from typing import Protocol

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from src.core.config import ClassifierConfig
from src.core.encode.ffmpeg_capability import read_ffmpeg_version
from src.core.models import VideoEvaluation
from src.gui.controllers.encode_worker import BatchFinished, EncodeWorker, QueueItem, QueueSink, error_text
from src.service.analysis_store import AnalysisStore
from src.service.encode.encode_history import EncodeHistory
from src.service.encode.encode_job import (
    EncodeJob,
    EncodeSettings,
    create_batch,
    jobs_from_evaluations,
    settings_with_batch_dirname,
)
from src.service.encode.encode_service import EncodeRunner
from src.service.encode.encode_trace import size_text, trace

EVENT_DRAIN_INTERVAL_MS: int = 100

logger = logging.getLogger(__name__)


class ControllableRunner(Protocol):
    """배치 실행과 실행 중 제어 메서드를 가진 실행기 인터페이스"""

    def run(self, batch_id: int) -> None:
        """배치를 끝까지 실행"""

    def pause_all(self) -> None:
        """실행 중인 모든 영상을 일시중지"""

    def resume_all(self) -> None:
        """일시중지한 영상을 다시 실행"""

    def cancel_all(self) -> None:
        """실행 중인 영상을 즉시 중지"""

    def request_stop_after_current(self) -> None:
        """현재 영상 후 중지"""

    def cancel_stop_after_current(self) -> None:
        """현재 영상 후 중지 예약 취소"""

    def pause_one(self, source: str) -> bool:
        """실행 중인 영상 하나를 일시중지. 적용하면 참"""
        ...

    def resume_one(self, source: str) -> bool:
        """개별 일시중지한 영상 하나를 다시 실행. 적용하면 참"""
        ...

    def cancel_one(self, source: str) -> None:
        """실행 중인 영상 하나를 즉시 중지하고 대기로 되돌림"""

    def retry_replace_pending(self, batch_id: int, only_source: str | None = None) -> None:
        """교체 대기 항목을 다시 배치(only_source가 있으면 그 항목만)"""

    def forfeit_replace_pending(self, batch_id: int, source_path: str) -> bool:
        """교체 대기 항목을 실패로 바꿈. 바꾸면 참"""
        ...

    def replace_designated_pending(self, batch_id: int, source_path: str) -> bool:
        """교체 대기 항목을 그대로 교체(사용자 확인). 배치면 참"""
        ...

    def discard_replace_pending(self, batch_id: int, source_path: str) -> tuple[bool, str]:
        """교체 대기 항목의 임시 결과를 지우고 폐기로 바꿈. (성공 여부, 실패 사유)를 돌려줌"""
        ...


RunnerFactory = Callable[[EncodeSettings, QueueSink], ControllableRunner]


def make_encode_runner(
    history: EncodeHistory,
    store: AnalysisStore | None,
    settings: EncodeSettings,
    sink: QueueSink,
) -> EncodeRunner:
    """배치 설정 사본으로 실행기를 만듦. 실행은 하지 않음"""
    return EncodeRunner(
        history, settings, on_event=sink, store=store, ffmpeg_version=read_ffmpeg_version
    )


def _discard_event(_item: QueueItem) -> None:
    """배치 밖에서 만든 실행기(재시도, 포기)의 이벤트는 화면에 보내지 않음. 상태는 기록 DB로 다시 읽음"""


class ReplaceRetryWorker(QThread):
    """교체 대기 재시도를 화면 스레드 밖에서 실행. 파일 옮기기가 오래 걸릴 수 있어 막지 않게 함"""

    def __init__(
        self,
        runner: ControllableRunner,
        batch_id: int,
        only_source: str | None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._runner: ControllableRunner = runner
        self._batch_id: int = batch_id
        self._only_source: str | None = only_source
        self.error: str = ""

    def run(self) -> None:
        """교체 대기 항목을 다시 배치. 예외는 스레드 밖으로 내보내지 않고 오류 문구로 남김(처리되지 않은 예외는 앱을 끝냄)"""
        try:
            self._runner.retry_replace_pending(self._batch_id, self._only_source)
        except Exception as error:
            logger.exception("교체 대기 재시도가 중단되었습니다: %s", self._batch_id)
            self.error = error_text(error)


class EncodeController(QObject):
    """인코딩 배치 하나의 시작, 실행 중 제어, 이벤트 전달을 맡음

    - event_received는 진행과 상태 이벤트를 화면 스레드에서 보냄
    - batch_finished는 배치가 끝나 상태가 정리된 뒤 한 번 보냄
    """

    event_received = pyqtSignal(object)
    batch_finished = pyqtSignal(object)
    pause_changed = pyqtSignal(bool)
    item_pause_changed = pyqtSignal(str, bool)
    replace_retry_finished = pyqtSignal(str)

    def __init__(
        self,
        history: EncodeHistory,
        *,
        store: AnalysisStore | None = None,
        make_runner: RunnerFactory | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._make_runner: RunnerFactory = (
            make_runner if make_runner is not None else partial(make_encode_runner, history, store)
        )
        self._history: EncodeHistory = history
        self._queue: queue.SimpleQueue[QueueItem] = queue.SimpleQueue()
        self._timer: QTimer = QTimer(self)
        self._timer.setInterval(EVENT_DRAIN_INTERVAL_MS)
        self._timer.timeout.connect(self._drain)
        self._runner: ControllableRunner | None = None
        self._worker: EncodeWorker | None = None
        self._retry_worker: ReplaceRetryWorker | None = None
        self._stop_after: bool = False
        self._cancelled: bool = False

    @property
    def is_running(self) -> bool:
        """배치가 실행 중이면 참. 워커가 끝난 뒤 종료 항목을 배출하기 전까지도 실행 중으로 봄"""
        return self._worker is not None

    @property
    def is_retrying(self) -> bool:
        """교체 대기 재시도 워커가 실행 중이면 참"""
        return self._retry_worker is not None

    @property
    def interrupted(self) -> bool:
        """마지막 배치가 즉시 중지나 현재 영상 후 중지로 끝났는지. 완료 후 동작은 정상 종료일 때만 실행"""
        return self._cancelled or self._stop_after

    def start(
        self,
        config: ClassifierConfig,
        evaluations: Sequence[VideoEvaluation],
        root_spec: str,
        root_dir: str,
        *,
        settings: EncodeSettings | None = None,
        scale_algorithm_for: Callable[[str], str] | None = None,
    ) -> int | None:
        """대상 판정으로 배치를 기록하고 워커를 시작. 대상이 없으면 기록하지 않고 None

        - settings를 주면 그 사본을 그대로 씀(시작 창이 브리핑에 쓴 배치 하위 폴더 이름을 유지)
        - scale_algorithm_for는 영상별 축소 보간 방식을 파일명으로 묻는 함수. 없으면 전역 설정을 씀
        """
        if self.is_running:
            raise RuntimeError("인코딩이 이미 실행 중입니다")
        jobs = jobs_from_evaluations(
            evaluations,
            root_spec,
            keyframe_increase_rate=config.thresholds.keyframe_1s_increase_rate,
            base_fps=config.bitrate_model.base_fps,
            scale_algorithm=config.encode.scale_algorithm,
            scale_algorithm_for=scale_algorithm_for,
            encoder=config.encode.encode_codec,
            baseline_quality=config.encode.baseline_cq,
            config=config,
        )
        if not jobs:
            return None
        if settings is None:
            settings = settings_with_batch_dirname(
                EncodeSettings.from_config(config),
                batch_subdir=config.execution.batch_subdir,
                baseline_cq=config.encode.baseline_cq,
                root_dirs=(job.root_dir for job in jobs),
                exists=os.path.exists,
            )
        batch_id = create_batch(self._history, settings, root_dir, jobs)
        self._trace_plan(batch_id, evaluations, jobs, config)
        self._launch(batch_id, settings)
        return batch_id

    def _trace_plan(
        self,
        batch_id: int,
        evaluations: Sequence[VideoEvaluation],
        jobs: Sequence[EncodeJob],
        config: ClassifierConfig,
    ) -> None:
        """배치를 만든 직후 영상별 판정과 계획을 추적 로그에 한 줄씩 남김

        - 판정이 고른 축소와 인코딩 계획의 scale, 출력 크기를 같은 줄에 적어 둘이 어긋나는지 로그만으로 확인
        - 정밀 결정 대상은 설정 방식과 판정 입력(축소 여부, 비율, 경계값)을 함께 남겨 적용 규칙을 되짚을 수 있게 함
        """
        by_name = {ev.video.filename: ev for ev in evaluations}
        mode = config.encode.precise_quality_mode
        thresholds = config.thresholds
        for job in jobs:
            ev = by_name.get(job.filename)
            output_size = job.output_size
            trace(
                batch_id,
                job.filename,
                "plan",
                verdict="-" if ev is None else ev.smart_action.value,
                bitrate_ratio=None if ev is None else ev.bitrate_ratio,
                downscaled=False if ev is None else ev.is_downscaled,
                purpose=job.purpose.value,
                precise_tune=job.precise_tune,
                precise_mode=mode,
                over_ratio=thresholds.over_bitrate_ratio,
                low_ratio=thresholds.low_bitrate_ratio,
                source_bytes=job.source_size,
                source_res=size_text(
                    (job.source_width, job.source_height)
                    if job.source_width and job.source_height
                    else None
                ),
                output_size=size_text(output_size),
                scale_filter=job.scale_filter,
                maxrate=job.maxrate_kbps,
                quality=job.quality,
                baseline_quality=job.baseline_quality,
                target_kbps=job.corrected_target_kbps,
                manual_downscale=job.manual_downscale,
                downscale_decision=job.downscale_decision,
            )

    def resume(self, batch_id: int, settings: EncodeSettings) -> None:
        """기록된 배치를 이어서 실행. 재개 준비(대기 되돌림, 원본 변경 제외)는 호출자가 먼저 끝냄"""
        if self.is_running:
            raise RuntimeError("인코딩이 이미 실행 중입니다")
        self._launch(batch_id, settings)

    def forfeit_replace(self, batch_id: int, settings: EncodeSettings, source: str) -> bool:
        """교체 대기 항목을 실패로 바꿈. 배치나 교체 재시도가 실행 중이면 바꾸지 않고 거짓을 돌려줌

        - 재시도 워커가 같은 임시 파일을 옮기는 중이면 기록이 뒤섞이므로 함께 막음
        """
        if self.is_running or self._retry_worker is not None:
            return False
        return self._make_runner(settings, _discard_event).forfeit_replace_pending(batch_id, source)

    def replace_designated(self, batch_id: int, settings: EncodeSettings, source: str) -> bool:
        """교체 대기 항목을 그대로 교체. 배치나 교체 재시도가 실행 중이면 바꾸지 않고 거짓을 돌려줌"""
        if self.is_running or self._retry_worker is not None:
            return False
        return self._make_runner(settings, _discard_event).replace_designated_pending(batch_id, source)

    def discard_replace(self, batch_id: int, settings: EncodeSettings, source: str) -> tuple[bool, str]:
        """교체 대기 항목의 임시 결과를 지우고 폐기로 바꿈. (성공 여부, 실패 사유)를 돌려줌

        - 배치나 교체 재시도가 실행 중이면 (거짓, 빈 문구)로 거부하고, 임시 파일을 지우지 못하면 사유를 돌려줌
        - 화면 슬롯에서 바로 불리므로 지우기 실패(OSError)를 예외가 아니라 사유로 돌려줌
        """
        if self.is_running or self._retry_worker is not None:
            return False, ""
        return self._make_runner(settings, _discard_event).discard_replace_pending(batch_id, source)

    def retry_replace(self, batch_id: int, settings: EncodeSettings, only_source: str | None) -> bool:
        """교체 대기 재시도를 워커에서 시작. 배치나 다른 재시도가 실행 중이면 시작하지 않고 거짓을 돌려줌"""
        if self.is_running or self._retry_worker is not None:
            return False
        worker = ReplaceRetryWorker(self._make_runner(settings, _discard_event), batch_id, only_source, self)
        worker.finished.connect(self._on_retry_finished)
        self._retry_worker = worker
        worker.start()
        return True

    def _on_retry_finished(self) -> None:
        worker = self._retry_worker
        if worker is None:
            # - 종료 정리가 연결을 끊고 워커를 비운 뒤 늦게 도착한 완료 신호는 이미 닫은 DB를 건드리지 않게 버림
            return
        self._retry_worker = None
        self.replace_retry_finished.emit(worker.error)

    def _launch(self, batch_id: int, settings: EncodeSettings) -> None:
        self._stop_after = False
        self._cancelled = False
        runner = self._make_runner(settings, self._queue.put)
        self._runner = runner
        self._worker = EncodeWorker(runner, batch_id, self._queue.put, self)
        self._timer.start()
        self._worker.start()

    def pause_all(self) -> None:
        """실행 중인 모든 영상을 일시중지"""
        if self._runner is not None:
            self._runner.pause_all()
            self.pause_changed.emit(True)

    def resume_all(self) -> None:
        """일시중지한 영상을 다시 실행"""
        if self._runner is not None:
            self._runner.resume_all()
            self.pause_changed.emit(False)

    def pause_one(self, source: str) -> None:
        """실행 중인 영상 하나를 일시중지하고 그 항목의 일시중지 변화를 알림"""
        if self._runner is not None and self._runner.pause_one(source):
            self.item_pause_changed.emit(source, True)

    def resume_one(self, source: str) -> None:
        """개별 일시중지한 영상 하나를 다시 실행하고 그 항목의 일시중지 변화를 알림"""
        if self._runner is not None and self._runner.resume_one(source):
            self.item_pause_changed.emit(source, False)

    def cancel_one(self, source: str) -> None:
        """실행 중인 영상 하나를 즉시 중지. 대기로 되돌아가는 상태 변화는 이벤트로 전달됨"""
        if self._runner is not None:
            self._runner.cancel_one(source)

    def cancel_all(self) -> None:
        """실행 중인 영상을 즉시 중지하고 대기로 되돌림"""
        if self._runner is not None:
            self._cancelled = True
            self._runner.cancel_all()

    def request_stop_after_current(self) -> None:
        """실행 중인 영상이 끝나면 새 영상을 시작하지 않고 멈춤"""
        if self._runner is not None:
            self._stop_after = True
            self._runner.request_stop_after_current()

    def cancel_stop_after_current(self) -> None:
        """현재 영상 후 중지 예약을 취소하고 대기 영상을 이어서 시작하게 함"""
        if self._runner is not None:
            self._stop_after = False
            self._runner.cancel_stop_after_current()

    def shutdown(self) -> None:
        """실행 중인 배치를 즉시 중지하고 워커가 끝날 때까지 기다림. 남은 큐 항목은 버림

        - 화면 닫기는 조정자가 실행 중이 아닐 때만 이 함수에 도달하게 함. 여기서 기다리는 것은 워커가 남아 있을 때의 안전장치
        - 교체 대기 재시도는 취소할 수 없으므로 완료 신호를 끊고 끝날 때까지 기다린 뒤, 이력과 분석 DB를 닫는 조정자 정리로 넘김
        - 중지는 즉시 중지와 같아 원본은 바뀌지 않고 영상은 대기로 되돌아감
        """
        worker = self._worker
        retry_worker = self._retry_worker
        if worker is None and retry_worker is None:
            return
        self.cancel_all()
        if worker is not None:
            worker.wait()
            self._timer.stop()
            self._worker = None
            self._runner = None
        if retry_worker is not None:
            # - 기다린 뒤 늦게 도착한 완료 신호가 이미 닫은 이력 DB를 다시 읽지 않게 연결을 끊고 먼저 비움
            retry_worker.finished.disconnect(self._on_retry_finished)
            self._retry_worker = None
            retry_worker.wait()

    def _drain(self) -> None:
        """큐의 항목을 순서대로 전달하고, 종료 항목이 나오면 배치 상태를 정리"""
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                return
            if isinstance(item, BatchFinished):
                self._finish(item)
                return
            self.event_received.emit(item)

    def _finish(self, finished: BatchFinished) -> None:
        self._timer.stop()
        worker = self._worker
        self._worker = None
        self._runner = None
        if worker is not None:
            worker.wait()
        self.batch_finished.emit(finished)

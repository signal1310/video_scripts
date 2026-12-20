"""인코딩 배치 실행 서비스: 실행기 조립과 공개 제어 API

- 항목은 동시 실행 수만큼 워커 스레드에서 처리하며, 워커는 화면 객체에 접근하지 않음
- 상태와 진행 변화는 on_event 콜백으로 전달하고, 호출자가 화면 스레드로 옮김
- FFmpeg 프로세스, ffprobe 실행, 분석 캐시 저장소는 주입 가능. 단위 테스트는 가짜 구현을 씀
- 배치 루프와 중지/일시중지 상태는 encode_batch_control, 항목 실행은 encode_item_execution,
  사후 검증과 배치는 encode_gate_placement가 소유하고, 이 클래스는 협력자를 조립하고 공개 API를 노출
"""

import logging
import os
import time
from collections.abc import Callable, Mapping

from src.core.analysis.prober import resolve_ffprobe_executable
from src.core.config import RESULT_POLICY_SEPARATE
from src.core.encode.encode_snapshot import environment_json
from src.core.encode.encode_state import EncodeState
from src.core.encode.ffmpeg_command import resolve_ffmpeg_executable
from src.core.evaluation.sample_tuner import SAMPLE_TUNER_VERSION
from src.service.analysis_store import AnalysisStore
from src.service.encode.encode_batch_control import BatchControl
from src.service.encode.encode_events import EVENT_STATE, EncodeEvent, EventSink
from src.service.encode.encode_gate_placement import GatePlacement, GatePlacementDeps
from src.service.encode.encode_history import EncodeHistory
from src.service.encode.encode_item_execution import (
    ItemExecutor,
    ItemExecutorDeps,
)
from src.service.encode.encode_job import EncodeJob, EncodeSettings
from src.service.encode.encode_output_history import EncodeOutputHistory
from src.service.encode.encode_path_claims import ResultPathClaims
from src.service.encode.encode_ports import ProbeFn, ProcessFactory, default_probe, default_process_factory
from src.service.encode.encode_precise_tune import PreciseQualityTuner
from src.service.encode.encode_replace_pending import DesignateOutcome
from src.service.encode.encode_result_coordination import ResultActionCoordinator

logger = logging.getLogger(__name__)

ItemExecutorFactory = Callable[[ItemExecutorDeps], ItemExecutor]


class EncodeRunner:
    """배치 하나의 대기 항목을 실행하는 협력자를 조립하고 제어 API를 노출

    - run은 호출한 스레드를 점유하므로 화면에서는 워커 스레드에서 호출
    - pause_all, resume_all, cancel_all, request_stop_after_current는 다른 스레드에서 호출 가능
    """

    def __init__(
        self,
        history: EncodeHistory,
        settings: EncodeSettings,
        *,
        probe: ProbeFn | None = None,
        process_factory: ProcessFactory | None = None,
        on_event: EventSink | None = None,
        store: AnalysisStore | None = None,
        output_history: EncodeOutputHistory | None = None,
        cpu_count: int | None = None,
        clock: Callable[[], float] = time.monotonic,
        ffmpeg_version: Callable[[str], str] | None = None,
        item_executor_factory: ItemExecutorFactory = ItemExecutor,
        claims: ResultPathClaims | None = None,
        coordination: ResultActionCoordinator | None = None,
    ) -> None:
        self._history: EncodeHistory = history
        self._owns_output_history: bool = output_history is None
        self._output_history: EncodeOutputHistory = output_history or EncodeOutputHistory(history.db_path)
        self._settings: EncodeSettings = settings
        self._ffmpeg: str = resolve_ffmpeg_executable(settings.ffmpeg_path)
        self._probe: ProbeFn = probe if probe is not None else default_probe(resolve_ffprobe_executable(settings.ffprobe_path))
        self._factory: ProcessFactory = process_factory if process_factory is not None else default_process_factory
        self._on_event: EventSink | None = on_event
        self._store: AnalysisStore | None = store
        self._cpu_count: int = cpu_count if cpu_count is not None else (os.cpu_count() or 1)
        # - 실행 환경 값은 재현성 기록용이라 FFmpeg 버전 확인이 실패해도 인코딩을 막지 않음
        self._version_probe: Callable[[str], str] | None = ffmpeg_version
        self._environment_json: str = ""
        self._environment_ready: bool = False
        # - 결과 경로 예약과 교체 대기 조정은 배치 실행기와 수동 결과 실행기가 공유함
        self._claims: ResultPathClaims = claims if claims is not None else ResultPathClaims()
        self._coordination: ResultActionCoordinator = (
            coordination if coordination is not None else ResultActionCoordinator()
        )
        batch = BatchControl(
            history=history,
            settings=settings,
            store=store,
            cpu_count=self._cpu_count,
            clock=clock,
            emit=self._emit,
            update=self._update,
            environment=self._environment,
            forget_analysis_row=self._forget_analysis_row,
            coordination=self._coordination,
        )
        gate = GatePlacement(GatePlacementDeps(
            history=history,
            settings=settings,
            output_history=self._output_history,
            owns_output_history=self._owns_output_history,
            claims=self._claims,
            coordination=self._coordination,
            update=self._update,
            update_if_state=self._update_if_state,
            forget_analysis_row=self._forget_analysis_row,
            clear_encode_designation=self._clear_encode_designation,
            remove_part=self._remove_part,
            probe=self._probe,
            abort=batch.abort,
        ))
        items = item_executor_factory(ItemExecutorDeps(
            history=history,
            settings=settings,
            output_history=self._output_history,
            claims=self._claims,
            abort=batch.abort,
            control=batch.control,
            emit=self._emit,
            update=self._update,
            environment=self._environment,
            gate=gate,
            remove_part=self._remove_part,
            forget_analysis_row=self._forget_analysis_row,
            clear_encode_designation=self._clear_encode_designation,
            probe=self._probe,
            process_factory=self._factory,
            ffmpeg_exec=self._ffmpeg,
            clock=clock,
            stop_requested=batch.stop_requested,
        ))
        self._batch: BatchControl = batch
        self._gate: GatePlacement = gate
        # - 항목 실행기는 테스트가 인코딩 단계를 관찰할 수 있게 공개 협력자로 노출
        self.item_executor: ItemExecutor = items

    def set_precise_tuner(self, tuner: PreciseQualityTuner) -> None:
        """품질값 정밀 결정 실행기를 바꿔 끼움(단위 테스트가 실제 샘플 인코딩 없이 검증)"""
        self.item_executor.set_precise_tuner(tuner)

    def close_output_history(self) -> None:
        """결과 이력 DB의 현재 스레드 연결을 닫음. 배치 밖에서 항목을 배치한 뒤 호출자의 정리용"""
        self._gate.close_output_history()

    def _environment(self) -> str:
        """이 실행기의 환경 값 JSON. FFmpeg 버전은 실행기마다 한 번만 확인"""
        if not self._environment_ready:
            self._environment_ready = True
            self._environment_json = environment_json(
                self._ffmpeg_version(), self._settings.encoder, SAMPLE_TUNER_VERSION
            )
        return self._environment_json

    def _ffmpeg_version(self) -> str:
        """FFmpeg 버전 문자열. 확인 함수가 없거나 실패하면 빈 문자열"""
        if self._version_probe is None:
            return ""
        try:
            return self._version_probe(self._ffmpeg)
        except Exception as error:  # - 기록용 값이라 확인 실패가 배치를 멈추지 않게 함
            logger.warning("FFmpeg 버전을 확인하지 못했습니다: %s", error)
            return ""

    def run(self, batch_id: int) -> None:
        """배치의 대기 항목을 동시 실행하고, 중지하지 않았다면 교체 대기 항목을 다시 시도한 뒤 끝난 배치를 닫음"""
        self._batch.run(
            batch_id,
            process_item=self.item_executor.process,
            retry_replace_pending=self.retry_replace_pending,
            close_output_history=self._close_owned_output_history,
        )

    def _close_owned_output_history(self) -> None:
        """이 실행기가 연 결과 이력 연결을 닫음. 밖에서 받은 연결은 호출자가 정리"""
        if self._owns_output_history:
            self._output_history.close()

    def request_stop_after_current(self) -> None:
        """진행 중인 항목은 끝내고 새 항목은 시작하지 않음(현재 영상 후 중지)"""
        self._batch.request_stop_after_current()

    def cancel_stop_after_current(self) -> None:
        """현재 영상 후 중지 예약을 취소해, 아직 시작하지 않은 항목부터 다시 시작하게 함"""
        self._batch.cancel_stop_after_current()

    def cancel_all(self) -> None:
        """진행 중인 프로세스를 종료하고 해당 항목은 대기로 되돌림(즉시 중지)"""
        self._batch.cancel_all()

    def pause_all(self) -> None:
        """진행 중인 모든 프로세스를 일시중지하고 장시간 안내 타이머를 시작"""
        self._batch.pause_all()

    def pause_one(self, source: str) -> bool:
        """실행 중인 영상 하나만 일시중지하고, 멈춘 시간이 기준을 넘으면 안내 이벤트를 보냄. 적용하면 참"""
        return self._batch.pause_one(source)

    def resume_one(self, source: str) -> bool:
        """개별 일시중지한 영상 하나를 다시 실행. 전체 일시중지 중이거나 해당 항목이 없으면 거짓"""
        return self._batch.resume_one(source)

    def cancel_one(self, source: str) -> None:
        """실행 중인 영상 하나를 즉시 중지해 대기로 되돌리고, 나머지 항목은 계속 진행"""
        self._batch.cancel_one(source)

    def resume_all(self) -> None:
        """일시중지한 프로세스를 모두 다시 실행. 전체 일시중지 뒤에는 개별 일시중지 항목도 함께 실행"""
        self._batch.resume_all()

    def check_long_pause(self) -> None:
        """현재 일시중지 지속 시간이 안내 기준을 넘은 항목마다 장시간 일시중지 안내 이벤트를 보냄"""
        self._batch.check_long_pause()

    def retry_replace_pending(
        self, batch_id: int, only_source: str | None = None, *, automatic: bool = False
    ) -> bool:
        """교체 대기 항목을 한 번 더 배치. 행을 바꿨으면 참"""
        return self._gate.retry_replace_pending(batch_id, only_source, automatic=automatic)

    def forfeit_replace_pending(self, batch_id: int, source_path: str) -> bool:
        """교체 대기 항목을 실패로 바꿔 더 시도하지 않음"""
        return self._gate.forfeit_replace_pending(batch_id, source_path)

    def replace_designated_pending(self, batch_id: int, source_path: str) -> DesignateOutcome:
        """사용자가 그대로 교체를 고른 교체 대기 항목을 배치"""
        return self._gate.replace_designated_pending(batch_id, source_path)

    def discard_replace_pending(self, batch_id: int, source_path: str) -> tuple[bool, str]:
        """사용자가 폐기를 고른 교체 대기 항목의 임시 결과를 지움"""
        return self._gate.discard_replace_pending(batch_id, source_path)

    def _clear_encode_designation(self, job: EncodeJob) -> None:
        """인코딩 지정 영상이 결과를 배치해 완료되면 지정을 해제

        - 원본 교체, 원본 보관 후 교체 모드는 결과가 원본을 대체하므로 2중 재압축을 막으려면 항상 해제
        - 별도 폴더에 저장 모드는 설정을 켠 경우에만 유지하고, 꺼진 기본값에서는 해제
        - 출력 해상도 직접 지정과 크기 조절 방식 지정을 함께 해제해, 남은 행이 다음 스캔에서
          낡은 지정으로 쌓이지 않게 함
        """
        if not job.encode_designation:
            return
        keep = (
            self._settings.result_policy == RESULT_POLICY_SEPARATE
            and self._settings.keep_encode_designation_separate
        )
        if keep:
            return
        if self._store is None:
            return
        self._store.clear_manual_targets([job.root_dir], [job.filename])
        self._store.clear_scale_algorithms([job.root_dir], [job.filename])

    def _forget_analysis_row(self, job: EncodeJob) -> None:
        """원본 행을 분석 캐시에서 지워 다음 분석이 결과 파일을 새로 읽게 함

        - 저장 범위를 함께 넘겨 같은 이름, 크기, 수정 시각의 다른 작업 폴더 행은 남김
        """
        if self._store is not None:
            self._store.apply([(job.filename, job.source_size, job.source_mtime_ns)], [], job.root_dir)

    def _update(self, batch_id: int, source_path: str, fields: Mapping[str, object]) -> None:
        self._history.update_item(batch_id, source_path, fields)
        if isinstance(state := fields.get("state"), EncodeState):
            self._emit(EncodeEvent(EVENT_STATE, batch_id, source_path, state=state))

    def _update_if_state(
        self,
        batch_id: int,
        source_path: str,
        fields: Mapping[str, object],
        expected_state: EncodeState,
    ) -> bool:
        updated = self._history.update_item(
            batch_id, source_path, fields, expected_state=expected_state
        )
        if updated and isinstance(state := fields.get("state"), EncodeState):
            self._emit(EncodeEvent(EVENT_STATE, batch_id, source_path, state=state))
        return updated

    def _emit(self, event: EncodeEvent) -> None:
        if self._on_event is not None:
            self._on_event(event)

    def _remove_part(self, part: str) -> None:
        if part and os.path.exists(part):
            os.remove(part)


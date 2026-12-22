"""사후 검증과 결과 배치: 태그 기록, 결과 검사, 비파괴 배치, 교체 대기 처리

- 결과 이력 연결과 배치/교체 대기 동작을 이 클래스가 맡고, 파일 배치는 place_result 경계를 씀
- 검증 판정 값과 파티션은 core의 encode_gate가 만들고, 이 클래스는 실행 순서와 기록만 담당
- 항목 추적 단계는 항목 실행기가 넘긴 ItemTrace에 남겨 추적 상태 소유를 한 곳에 둠
"""

import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass

from src.core.config import RESULT_POLICY_REPLACE
from src.core.encode.encode_decision import (
    CAUSE_PLACED,
    CAUSE_REPLACE_PENDING,
    CAUSE_TAG_WRITE_FAILED,
    CAUSE_TRANSFORM_SURGE,
    RESULT_FAIL,
    RESULT_OK,
    RESULT_PENDING,
    STAGE_PLACEMENT,
    STAGE_POST_CHECK,
    DecisionRecord,
    decision,
    gate_result,
    gate_values,
)
from src.core.encode.encode_gate import GatePurpose, GateVerdict, OutputSummary, judge_result, summarize_probe
from src.core.encode.encode_plan import ACTION_DROP, EncodePlan
from src.core.encode.encode_snapshot import snapshot_json
from src.core.encode.encode_state import EncodeState
from src.service.encode import encode_reasons as reasons
from src.service.encode import encode_replace_pending as replace_pending
from src.service.encode.encode_history import EncodeHistory
from src.service.encode.encode_job import EncodeJob, EncodeSettings
from src.service.encode.encode_outcome import EncodeAttempt, ItemOutcome, outcome_with_tuning
from src.service.encode.encode_output_history import EncodeOutputHistory, record_done_output
from src.service.encode.encode_path_claims import ResultPathClaims
from src.service.encode.encode_placement import place_result
from src.service.encode.encode_ports import (
    LAYOUT_PROBE_ARGS,
    RECOVERABLE_ERRORS,
    ProbeFn,
    UpdateFields,
    UpdateFieldsIfState,
)
from src.service.encode.encode_reasons import join_reasons
from src.service.encode.encode_result_coordination import ResultActionCoordinator
from src.service.encode.encode_tag_io import merge_mp4_output_tags, write_result_tags
from src.service.encode.encode_trace import EV_END, ItemTrace, trace

logger = logging.getLogger(__name__)


def _expected_stream_count(plan: EncodePlan) -> int:
    return sum(1 for action in plan.streams if action.action != ACTION_DROP)


@dataclass(frozen=True, slots=True)
class GatePlacementDeps:
    """사후 검증과 배치에 필요한 실행기 의존성. 실행기 사적 속성 대신 명시적 콜백으로 받음"""

    history: EncodeHistory
    settings: EncodeSettings
    output_history: EncodeOutputHistory
    owns_output_history: bool
    claims: ResultPathClaims
    coordination: ResultActionCoordinator
    update: UpdateFields
    update_if_state: UpdateFieldsIfState
    forget_analysis_row: Callable[[EncodeJob], None]
    clear_encode_designation: Callable[[EncodeJob], None]
    remove_part: Callable[[str], None]
    probe: ProbeFn
    abort: threading.Event


class GatePlacement:
    """사후 검증 판정, 결과 배치와 교체 대기 재시도를 실행

    - 사후 검증을 통과하면 place_result로 배치하고, 배치가 실패하면 교체 대기로 남김
    - 결과 이력 연결을 닫는 것은 이 실행기가 연 경우에만 호출자가 맡김
    """

    def __init__(self, deps: GatePlacementDeps) -> None:
        self._deps: GatePlacementDeps = deps

    def close_output_history(self) -> None:
        """결과 이력 DB의 현재 스레드 연결을 닫음"""
        self._deps.output_history.close_output_history()

    def gate_and_place(
        self,
        *,
        batch_id: int,
        job: EncodeJob,
        plan: EncodePlan,
        attempt: EncodeAttempt,
        source_rating: int | None,
        decisions: list[DecisionRecord],
        trace_log: ItemTrace,
    ) -> ItemOutcome:
        """사후 검증을 통과하면 배치하고, 아니면 결과를 지우고 판정에 맞는 상태를 돌려줌"""
        deps = self._deps
        part = plan.part_path
        try:
            with trace_log.stage("tag_write") as stage:
                tag_exempt, tag_notice = write_result_tags(plan, source_rating=source_rating)
                stage.add(exempt=tag_exempt, notice=tag_notice)
        except RECOVERABLE_ERRORS as error:
            logger.warning("결과 태그 기록 실패: %s (%s)", part, error)
            deps.remove_part(part)
            decisions.append(decision(STAGE_POST_CHECK, RESULT_FAIL, CAUSE_TAG_WRITE_FAILED))
            return ItemOutcome(EncodeState.FAILED, reasons.tag_write_failed(error), decode_retry=attempt.decode_retry)
        with trace_log.stage("output_probe", container=plan.container) as stage:
            output, info_json = self._probe_output(part, plan.container)
            output_bytes = os.path.getsize(part) if os.path.exists(part) else 0
            # - 결과 스냅샷은 배치나 폐기로 파일이 사라지기 전에 읽은 값을 남김
            if info_json is not None:
                deps.update(batch_id, job.source_path, {"result_info_json": info_json})
            stage.add(streams=None if output is None else output.stream_count, bytes=output_bytes)
        verdict = judge_result(
            output=output,
            expected_stream_count=_expected_stream_count(plan),
            source_duration_sec=job.source_duration_sec,
            source_size_bytes=job.source_size,
            output_size_bytes=output_bytes,
            purpose=job.purpose,
            tag_mode=plan.tag_mode,
            tag_name=plan.tag_name,
            tag_exempt=tag_exempt,
        )
        trace(batch_id, job.filename, "gate", event=EV_END, verdict=verdict.value,
              purpose=job.purpose.value, output_bytes=output_bytes, source_bytes=job.source_size,
              ratio=output_bytes / job.source_size if job.source_size else None,
              streams=None if output is None else output.stream_count,
              expected=_expected_stream_count(plan), tag_exempt=tag_exempt)
        decisions.append(decision(STAGE_POST_CHECK, gate_result(verdict), verdict.value, gate_values(
            source_size=job.source_size, output_bytes=output_bytes,
            stream_count=None if output is None else output.stream_count,
            expected_streams=_expected_stream_count(plan), tag_exempt=tag_exempt)))
        if verdict is GateVerdict.PASS:
            # - 태그 미기록 안내와 품질값 조정 사유를 함께 남겨, 한쪽 문구가 다른 쪽을 지우지 않게 함
            done_reason = join_reasons(attempt.tuning_reason, tag_notice)
            if plan.downgrade_reason:
                # - 10비트 원본을 8비트로 저장한 사유를 결과 사유에 남김
                done_reason = join_reasons(plan.downgrade_reason, done_reason)
            surge = self._transform_surge_reason(job, output_bytes)
            if surge is not None:
                return outcome_with_tuning(
                    self._place(job=job, plan=plan, decode_retry=attempt.decode_retry,
                                reason=join_reasons(done_reason, surge), decisions=decisions, trace_log=trace_log),
                    attempt)
            return outcome_with_tuning(self._place(
                job=job, plan=plan, decode_retry=attempt.decode_retry, reason=done_reason,
                decisions=decisions, trace_log=trace_log), attempt)
        if verdict is GateVerdict.PASS_SURGE:
            # - 원본 교체는 결과가 상한을 넘었으므로 원본을 건드리지 않고 교체 대기로 남겨 사용자가 판단하게 함
            #   (강제 교체는 기존 교체 대기 재시도 경로를 그대로 씀)
            surge_reason = reasons.transform_surge_reason(output_bytes, job.source_size)
            if deps.settings.result_policy == RESULT_POLICY_REPLACE:
                decisions.append(decision(STAGE_PLACEMENT, RESULT_PENDING, CAUSE_TRANSFORM_SURGE))
                return outcome_with_tuning(ItemOutcome(
                    EncodeState.REPLACE_PENDING,
                    surge_reason,
                    decode_retry=attempt.decode_retry,
                    output_size=output_bytes), attempt)
            # - 원본을 남기는 모드는 배치해도 되돌릴 수 있으므로 완료로 두고 사유에 급증 폭을 남김
            # - 급증 사유를 앞에 두어 `is_transform_surge_reason`(접두사 판정)이 다른 사유가 붙어도 참이 되게 함
            reason = join_reasons(
                surge_reason, plan.downgrade_reason, attempt.tuning_reason, tag_notice)
            return outcome_with_tuning(self._place(
                job=job, plan=plan, decode_retry=attempt.decode_retry, reason=reason,
                decisions=decisions, trace_log=trace_log), attempt)
        deps.remove_part(part)
        state, reason = reasons.gate_failure(verdict)
        # - 폐기 항목은 지운 결과 크기를 기록해 원본보다 얼마나 컸는지 결과 목록에 보임
        measured = output_bytes if state is EncodeState.DISCARDED else None
        return outcome_with_tuning(
            ItemOutcome(state, reason, decode_retry=attempt.decode_retry, output_size=measured), attempt
        )

    def _transform_surge_reason(self, job: EncodeJob, output_bytes: int) -> str | None:
        """변환 우선 결과가 원본보다 커졌지만 급증 상한 안이면 그 폭을 사유로 남김

        - 변환 우선 목적만 해당. 절약 목적은 사전 예측과 사후 검증이 커진 결과를 이미 막고,
          키프레임 교정과 호환 인코딩은 증가를 원래 수용하며 사유가 따로 있음
        - 원본보다 크지 않으면 None
        """
        if job.purpose is not GatePurpose.TRANSFORM or output_bytes <= job.source_size:
            return None
        return reasons.transform_priority_reason(output_bytes, job.source_size)

    def _probe_output(self, part: str, container: str) -> tuple[OutputSummary | None, str | None]:
        """결과 파일 probe 요약과 저장용 스냅샷 JSON. 검사에 실패하면 둘 다 None"""
        try:
            probe = self._deps.probe(part, LAYOUT_PROBE_ARGS, self._deps.abort)
            return merge_mp4_output_tags(part, container, summarize_probe(probe)), snapshot_json(probe)
        except RECOVERABLE_ERRORS as error:
            logger.warning("결과 파일 검사 실패: %s (%s)", part, error)
            return None, None

    def _place(
        self,
        *,
        job: EncodeJob,
        plan: EncodePlan,
        decode_retry: bool,
        reason: str,
        decisions: list[DecisionRecord],
        trace_log: ItemTrace,
    ) -> ItemOutcome:
        deps = self._deps
        with trace_log.stage("placement", target=plan.output_path) as stage:
            # - 배치 전에 결과 크기를 재 둬야, 임시 파일이 사라진 재시도가 최종 경로의 파일을 결과로 확인할 수 있음
            part_size = os.path.getsize(plan.part_path) if os.path.exists(plan.part_path) else None
            try:
                self._move_into_place(job, plan.part_path, plan.output_path)
            except OSError as error:
                logger.warning("결과 파일 이동 실패: %s (%s)", plan.part_path, error)
                stage.add(end="fail", reason=reasons.replace_pending(error))
                decisions.append(decision(STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING))
                return ItemOutcome(
                    EncodeState.REPLACE_PENDING, reasons.replace_pending(error),
                    decode_retry=decode_retry, output_size=part_size,
                )
            record_done_output(
                deps.output_history, output_path=plan.output_path, encoder=plan.encoder,
                quality=plan.quality, tag_mode=plan.tag_mode, tag_name=plan.tag_name)
            output_size = os.path.getsize(plan.output_path)
        decisions.append(decision(STAGE_PLACEMENT, RESULT_OK, CAUSE_PLACED))
        return ItemOutcome(EncodeState.DONE, reason=reason, decode_retry=decode_retry, output_size=output_size)

    def _move_into_place(
        self, job: EncodeJob, part: str, final: str, expected_size: int | None = None
    ) -> None:
        """결과 임시 파일을 최종 경로로 배치(덮어쓰기 없음, 실패 시 원본 되돌림은 encode_placement가 담당)"""
        settings = self._deps.settings
        place_result(
            source=job.source_path, part=part, final=final,
            archive_dirname=settings.archive_dirname, policy=settings.result_policy,
            mtime_ns=job.source_mtime_ns, name_conflict=settings.name_conflict,
            expected_size=expected_size)

    def retry_replace_pending(
        self, batch_id: int, only_source: str | None = None, *, automatic: bool = False
    ) -> bool:
        """교체 대기 항목을 한 번 더 배치(실행은 encode_replace_pending에 위임)"""
        return replace_pending.retry_replace_pending(
            self._replace_pending_deps(), batch_id, only_source, automatic=automatic
        )

    def forfeit_replace_pending(self, batch_id: int, source_path: str) -> bool:
        """교체 대기 항목을 실패로 바꿔 더 시도하지 않음(실행은 encode_replace_pending에 위임)"""
        return replace_pending.forfeit_replace_pending(self._replace_pending_deps(), batch_id, source_path)

    def replace_designated_pending(
        self, batch_id: int, source_path: str
    ) -> replace_pending.DesignateOutcome:
        """사용자가 그대로 교체를 고른 교체 대기 항목을 배치(실행은 encode_replace_pending에 위임)"""
        return replace_pending.replace_designated_pending(self._replace_pending_deps(), batch_id, source_path)

    def discard_replace_pending(self, batch_id: int, source_path: str) -> tuple[bool, str]:
        """사용자가 폐기를 고른 교체 대기 항목의 임시 결과를 지움(실행은 encode_replace_pending에 위임)"""
        return replace_pending.discard_replace_pending(self._replace_pending_deps(), batch_id, source_path)

    def _replace_pending_deps(self) -> replace_pending.ReplacePendingContext:
        """교체 대기 처리에 넘길 실행기 의존성 묶음"""
        deps = self._deps
        return replace_pending.ReplacePendingContext(
            history=deps.history,
            settings=deps.settings,
            output_history=deps.output_history,
            owns_output_history=deps.owns_output_history,
            claims=deps.claims,
            coordination=deps.coordination,
            move_into_place=self._move_into_place,
            update=deps.update,
            update_if_state=deps.update_if_state,
            forget_analysis_row=deps.forget_analysis_row,
            clear_encode_designation=deps.clear_encode_designation,
            remove_part=deps.remove_part,
        )


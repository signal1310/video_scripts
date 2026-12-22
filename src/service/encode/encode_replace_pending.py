"""교체 대기 항목 처리: 자동, 행 단위 재시도와 그대로 교체, 포기, 폐기

- 실행기가 넘긴 의존성 묶음으로 동작하고 실행기의 사적 속성을 직접 읽지 않음
- 행 예약을 잡은 뒤 상태를 다시 읽어 파일 작업과 DB 확정을 한 행에서만 실행함
- 배치에 성공하면 결과 이력과 분석 캐시, 인코딩 지정을 정리
- 되돌릴 수 없는 폐기는 호출자가 사용자 확인을 먼저 받음
"""

import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import ClassVar

from src.core.config import RESULT_POLICY_ARCHIVE
from src.core.encode.encode_decision import (
    CAUSE_DISCARDED_BY_USER,
    CAUSE_PLACED,
    CAUSE_REPLACE_FORFEITED,
    CAUSE_REPLACE_PENDING,
    RESULT_DISCARD,
    RESULT_FAIL,
    RESULT_OK,
    RESULT_PENDING,
    STAGE_PLACEMENT,
    DecisionRecord,
    appended_decisions_json,
    decision,
)
from src.core.encode.encode_paths import archive_path_of, path_key
from src.core.encode.encode_state import EncodeState
from src.service.encode import encode_reasons as reasons
from src.service.encode.encode_history import EncodeHistory, ItemRow, utc_now_iso
from src.service.encode.encode_job import EncodeJob, EncodeSettings, job_from_json
from src.service.encode.encode_output_history import EncodeOutputHistory, record_done_output
from src.service.encode.encode_path_claims import ResultPathClaims
from src.service.encode.encode_placement import is_placed_result
from src.service.encode.encode_ports import UpdateFieldsIfState
from src.service.encode.encode_result_coordination import ResultActionCoordinator
from src.service.encode.encode_trace import register_item_trace, trace_replace

logger = logging.getLogger(__name__)


class DesignateStatus(Enum):
    """그대로 교체 결과 종류"""

    PLACED = "placed"
    BLOCKED = "blocked"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class DesignateOutcome:
    """그대로 교체 결과: 결과 배치 완료, 상태나 경로 예약으로 막힘, 배치 실패와 실패 사유"""

    status: DesignateStatus
    failure: str = ""
    PLACED: ClassVar["DesignateOutcome"]
    BLOCKED: ClassVar["DesignateOutcome"]

    @property
    def placed(self) -> bool:
        """결과를 원본 자리에 배치하고 완료로 기록했는지"""
        return self.status is DesignateStatus.PLACED

    @property
    def blocked(self) -> bool:
        """행 상태 변화나 경로 예약으로 동작하지 않았는지"""
        return self.status is DesignateStatus.BLOCKED

    @property
    def failed(self) -> bool:
        """결과 배치에 실패해 교체 대기로 남았는지"""
        return self.status is DesignateStatus.FAILED


DesignateOutcome.PLACED = DesignateOutcome(DesignateStatus.PLACED)
DesignateOutcome.BLOCKED = DesignateOutcome(DesignateStatus.BLOCKED)


@dataclass(frozen=True, slots=True)
class ReplacePendingContext:
    """교체 대기 처리에 필요한 실행기 의존성. 실행기의 사적 속성 대신 명시적 콜백으로 받음"""

    history: EncodeHistory
    settings: EncodeSettings
    output_history: EncodeOutputHistory
    owns_output_history: bool
    claims: ResultPathClaims
    coordination: ResultActionCoordinator
    move_into_place: Callable[[EncodeJob, str, str, int | None], None]
    update: Callable[[int, str, Mapping[str, object]], None]
    update_if_state: UpdateFieldsIfState
    forget_analysis_row: Callable[[EncodeJob], None]
    clear_encode_designation: Callable[[EncodeJob], None]
    remove_part: Callable[[str], None]


def _register_ui_item_trace(batch_id: int, source_path: str, job: EncodeJob) -> None:
    """화면 슬롯에서 부른 교체 대기 동작의 추적 신원 등록. 원본 내용 지문은 읽지 않음"""
    register_item_trace(
        batch_id, source_path, job.filename, job.source_size, read_fingerprint=False
    )


def _with_decision(
    row: ItemRow, fields: Mapping[str, object], record: DecisionRecord
) -> dict[str, object]:
    """갱신 필드에 기존 기록 뒤로 덧붙인 결정 기록을 더해 반환"""
    merged = dict(fields)
    merged["decisions_json"] = appended_decisions_json(row.decisions_json, record)
    return merged


def _claim_keys(ctx: ReplacePendingContext, row: ItemRow) -> tuple[str, ...]:
    """이 행의 파일 작업이 건드릴 수 있는 경로: 원본, 최종 결과, 임시 파일, 보관 경로"""
    paths: list[str] = [row.source_path]
    if row.output_path:
        paths.append(row.output_path)
    if row.part_path:
        paths.append(row.part_path)
    if row.archive_path:
        paths.append(row.archive_path)
    elif ctx.settings.result_policy == RESULT_POLICY_ARCHIVE:
        paths.append(archive_path_of(row.source_path, ctx.settings.archive_dirname))
    return tuple(paths)


def _move_pending(
    ctx: ReplacePendingContext, batch_id: int, row: ItemRow, job: EncodeJob, output_path: str
) -> bool:
    """교체 대기 항목의 임시 결과를 배치. DB의 행 상태가 바뀌었으면 거짓

    - 결과 크기 기록이 없는 항목은 옮기기 전에 재어 저장함. 옮긴 뒤 실패하거나 중단되어도
      다음 재시도가 최종 경로의 파일을 결과로 확인할 수 있어야 함
    """
    expected_size = row.output_size
    if expected_size is None and row.part_path and os.path.exists(row.part_path):
        expected_size = os.path.getsize(row.part_path)
        if not ctx.update_if_state(
            batch_id, row.source_path, {"output_size": expected_size}, EncodeState.REPLACE_PENDING
        ):
            return False
    ctx.move_into_place(job, row.part_path or "", output_path, expected_size)
    return True


def _update_failure(
    ctx: ReplacePendingContext,
    batch_id: int,
    row: ItemRow,
    fields: Mapping[str, object],
) -> bool:
    """교체 대기 상태인 행만 실패 사유로 갱신"""
    if ctx.update_if_state(batch_id, row.source_path, fields, EncodeState.REPLACE_PENDING):
        return True
    logger.warning("교체 대기 항목 상태가 이미 바뀌어 실패 사유를 기록하지 않습니다: %s", row.source_path)
    return False


def _finish_done_followups(
    ctx: ReplacePendingContext, row: ItemRow, job: EncodeJob, output_path: str
) -> None:
    """완료로 확정한 뒤 결과 이력, 분석 캐시, 인코딩 지정 정리를 각각 따로 실행해 하나가 실패해도 나머지를 마침"""
    quality = row.tuned_quality if row.tuned_quality is not None else job.quality
    steps: tuple[tuple[str, Callable[[], object]], ...] = (
        (
            "결과 이력 기록",
            lambda: record_done_output(
                ctx.output_history,
                output_path=output_path,
                encoder=ctx.settings.encoder,
                quality=quality,
                tag_mode=ctx.settings.encode_tag_mode,
                tag_name=ctx.settings.encode_tag_name,
            ),
        ),
        ("분석 캐시 정리", lambda: ctx.forget_analysis_row(job)),
        ("인코딩 지정 해제", lambda: ctx.clear_encode_designation(job)),
    )
    for label, step in steps:
        try:
            step()
        except Exception as error:
            logger.warning("교체 대기 완료 뒤 %s 실패: %s (%s)", label, row.source_path, error)


def retry_replace_pending(
    ctx: ReplacePendingContext,
    batch_id: int,
    only_source: str | None = None,
    *,
    automatic: bool = False,
) -> bool:
    """교체 대기 항목을 한 번 더 배치. 여전히 실패하면 사유만 갱신하고 대기 상태를 유지

    - only_source를 주면 그 원본 경로의 항목만 다시 배치(결과 목록의 행 단위 재시도)
    - 행을 예약한 뒤 최신 상태를 다시 읽어, 사용자가 이미 끝낸 행은 건너뛰고 진행 중인 동작은 기다림
    - 전체 재시도는 처음 목록에서 교체 대기 행만 후보로 골라 예약한 행만 다시 읽음
    - 크기 급증으로 보류한 항목은 배치 끝 자동 재시도에서만 건너뛰어, 사용자가 다시 시도를 고르면 교체함
    - 완료하면 `_finish`와 같이 인코딩 지정을 해제해 교체된 결과에 지정이 남지 않게 함
    - 행을 하나라도 바꿨거나 실패 사유를 기록했으면 참, 경로 충돌이나 상태 변화로 모두 건너뛰었으면 거짓
    """
    changed = False
    try:
        if only_source is not None:
            sources = [only_source]
        else:
            sources = [
                row.source_path
                for row in ctx.history.list_items(batch_id)
                if row.state is EncodeState.REPLACE_PENDING
            ]
        for source in sources:
            if automatic:
                ctx.coordination.wait_for_user_action(batch_id, source)
            reservation = ctx.coordination.reserve_row(batch_id, source, wait=automatic)
            if reservation is None:
                continue
            claimed_source: str | None = None
            try:
                row = ctx.history.get_item(batch_id, source)
                if row is None or row.state is not EncodeState.REPLACE_PENDING or row.output_path is None:
                    continue
                if automatic and reasons.is_transform_surge_reason(row.reason):
                    continue
                if not ctx.claims.claim(row.source_path, _claim_keys(ctx, row)):
                    logger.warning("같은 결과 경로를 다른 항목이 사용 중이라 교체 재시도를 건너뜁니다: %s", source)
                    continue
                claimed_source = row.source_path
                job = job_from_json(row.plan_json)
                register_item_trace(batch_id, row.source_path, job.filename, job.source_size)
                try:
                    moved = _move_pending(ctx, batch_id, row, job, row.output_path)
                except OSError as error:
                    logger.warning("교체 재시도 실패: %s (%s)", row.part_path, error)
                    failure = reasons.replace_pending_after_retry(row.reason, error)
                    if _update_failure(ctx, batch_id, row, _with_decision(
                        row, {"reason": failure}, decision(STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING))):
                        changed = True
                    trace_replace(batch_id, row.source_path, action="retry", end="fail", reason=failure)
                    continue
                if not moved:
                    continue
                # - 급증 보류 항목은 사용자가 교체를 골랐으므로 완료 사유에 급증 표식을 유지해 주의 배지와 사유를 남김
                done_reason = reasons.replaced_designated(row.reason) if reasons.is_transform_surge_reason(row.reason) else ""
                done = {"state": EncodeState.DONE, "reason": done_reason, "part_path": None, "ended_at": utc_now_iso(), "output_size": os.path.getsize(row.output_path)}
                if not ctx.update_if_state(
                    batch_id, row.source_path,
                    _with_decision(row, done, decision(STAGE_PLACEMENT, RESULT_OK, CAUSE_PLACED)),
                    EncodeState.REPLACE_PENDING,
                ):
                    logger.warning("교체 대기 항목 상태가 이미 바뀌어 완료로 기록하지 않습니다: %s", row.source_path)
                    continue
                _finish_done_followups(ctx, row, job, row.output_path)
                trace_replace(batch_id, row.source_path, action="retry", end="ok")
                changed = True
            finally:
                if claimed_source is not None:
                    ctx.claims.release(claimed_source)
                ctx.coordination.release_row(reservation)
    finally:
        if ctx.owns_output_history:
            ctx.output_history.close()
    return changed


def forfeit_replace_pending(ctx: ReplacePendingContext, batch_id: int, source_path: str) -> bool:
    """교체 대기 항목을 실패로 바꿔 더 시도하지 않음. 원본은 그대로 두고 결과 임시 파일도 지우지 않음

    - 임시 결과 파일이 이미 사라진 항목은 그 사실을 담은 사유를 남김
    - 임시 파일이 없어도 원본과 다른 최종 경로에 배치된 결과가 있으면(원본 삭제만 실패) 결과가 남은 것으로 봄
    - 교체 대기가 아니거나 다른 작업이 같은 행을 처리 중이면 바꾸지 않고 거짓을 돌려줌
    """
    reservation = ctx.coordination.reserve_row(batch_id, source_path)
    if reservation is None:
        return False
    claimed_source: str | None = None
    try:
        row = ctx.history.get_item(batch_id, source_path)
        if row is None or row.state is not EncodeState.REPLACE_PENDING:
            return False
        if not ctx.claims.claim(row.source_path, _claim_keys(ctx, row)):
            return False
        claimed_source = row.source_path
        job = job_from_json(row.plan_json)
        _register_ui_item_trace(batch_id, source_path, job)
        result_left = bool(row.part_path and os.path.exists(row.part_path)) or (
            row.output_path is not None
            and path_key(row.output_path) != path_key(job.source_path)
            and is_placed_result(row.output_path, row.output_size)
        )
        reason = reasons.REPLACE_FORFEITED if result_left else reasons.REPLACE_FORFEITED_PART_MISSING
        fields = _with_decision(row, {
            "state": EncodeState.FAILED, "reason": reason, "ended_at": utc_now_iso(),
        }, decision(STAGE_PLACEMENT, RESULT_FAIL, CAUSE_REPLACE_FORFEITED))
        if not ctx.update_if_state(batch_id, source_path, fields, EncodeState.REPLACE_PENDING):
            logger.warning("교체 대기 항목 상태가 이미 바뀌어 포기를 기록하지 않습니다: %s", source_path)
            return False
        trace_replace(batch_id, source_path, action="forfeit", end="ok")
        return True
    finally:
        if claimed_source is not None:
            ctx.claims.release(claimed_source)
        ctx.coordination.release_row(reservation)


def replace_designated_pending(
    ctx: ReplacePendingContext, batch_id: int, source_path: str
) -> DesignateOutcome:
    """사용자가 그대로 교체를 고른 교체 대기 항목을 배치하고 완료로 둠

    - 급증 상한 초과 항목이므로 완료 사유에 급증 표식을 유지해 재처리 방지 표식이 남게 함
    - 교체 대기가 아니거나 다른 작업이 같은 행을 처리 중이거나 경로 예약이 막히면 BLOCKED
    - 결과를 옮기지 못하면 사유를 갱신하고 그 사유를 담아 FAILED, 결과를 배치하고 완료로 기록하면 PLACED
    - 옮기기 실패 사유를 기록하는 사이 행 상태가 바뀌면 BLOCKED로 실제 상태를 다시 읽게 함
    - 완료 뒤에는 `_finish`와 같이 인코딩 지정을 해제하고, 이 실행기가 연 결과 이력 연결을 닫음
    """
    reservation = ctx.coordination.reserve_row(batch_id, source_path)
    if reservation is None:
        return DesignateOutcome.BLOCKED
    claimed_source: str | None = None
    try:
        row = ctx.history.get_item(batch_id, source_path)
        if row is None or row.state is not EncodeState.REPLACE_PENDING:
            return DesignateOutcome.BLOCKED
        if row.output_path is None:
            return DesignateOutcome.BLOCKED
        if not ctx.claims.claim(row.source_path, _claim_keys(ctx, row)):
            return DesignateOutcome.BLOCKED
        claimed_source = row.source_path
        job = job_from_json(row.plan_json)
        _register_ui_item_trace(batch_id, source_path, job)
        try:
            moved = _move_pending(ctx, batch_id, row, job, row.output_path)
        except OSError as error:
            logger.warning("그대로 교체 실패: %s (%s)", row.part_path, error)
            failure = reasons.replace_pending_after_retry(row.reason, error)
            updated = _update_failure(ctx, batch_id, row, _with_decision(
                row, {"reason": failure}, decision(STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING)))
            trace_replace(batch_id, row.source_path, action="designated", end="fail", reason=failure)
            if not updated:
                return DesignateOutcome.BLOCKED
            return DesignateOutcome(DesignateStatus.FAILED, failure)
        if not moved:
            return DesignateOutcome.BLOCKED
        done = {
            "state": EncodeState.DONE,
            "reason": reasons.replaced_designated(row.reason),
            "part_path": None,
            "ended_at": utc_now_iso(),
            "output_size": os.path.getsize(row.output_path),
        }
        if not ctx.update_if_state(
            batch_id, row.source_path,
            _with_decision(row, done, decision(STAGE_PLACEMENT, RESULT_OK, CAUSE_PLACED)),
            EncodeState.REPLACE_PENDING,
        ):
            logger.warning("교체 대기 항목 상태가 이미 바뀌어 완료로 기록하지 않습니다: %s", row.source_path)
            return DesignateOutcome.BLOCKED
        try:
            _finish_done_followups(ctx, row, job, row.output_path)
        finally:
            if ctx.owns_output_history:
                ctx.output_history.close_output_history()
        trace_replace(batch_id, source_path, action="designated", end="ok")
        return DesignateOutcome.PLACED
    finally:
        if claimed_source is not None:
            ctx.claims.release(claimed_source)
        ctx.coordination.release_row(reservation)


def discard_replace_pending(ctx: ReplacePendingContext, batch_id: int, source_path: str) -> tuple[bool, str]:
    """사용자가 폐기를 고른 교체 대기 항목의 임시 결과를 지우고 폐기로 둠. 원본은 그대로

    - 되돌릴 수 없는 동작이므로 호출자가 먼저 사용자 확인을 받음
    - 교체 대기가 아니거나 다른 작업이 같은 행을 처리 중이면 바꾸지 않고 (거짓, 빈 문구)를 돌려줌
    - 임시 파일을 지우지 못해도 예외를 올리지 않고 사유 문구를 돌려줌
    """
    reservation = ctx.coordination.reserve_row(batch_id, source_path)
    if reservation is None:
        return False, ""
    claimed_source: str | None = None
    try:
        row = ctx.history.get_item(batch_id, source_path)
        if row is None or row.state is not EncodeState.REPLACE_PENDING:
            return False, ""
        if not ctx.claims.claim(row.source_path, _claim_keys(ctx, row)):
            return False, ""
        claimed_source = row.source_path
        job = job_from_json(row.plan_json)
        _register_ui_item_trace(batch_id, source_path, job)
        try:
            ctx.remove_part(row.part_path or "")
        except OSError as error:
            logger.warning("임시 결과 파일을 지우지 못했습니다: %s (%s)", row.part_path, error)
            trace_replace(batch_id, source_path, action="discard", end="fail", reason=reasons.discard_failed(error))
            return False, reasons.discard_failed(error)
        fields = _with_decision(row, {
            "state": EncodeState.DISCARDED, "reason": reasons.DISCARDED_BY_USER, "part_path": None,
            "ended_at": utc_now_iso(),
        }, decision(STAGE_PLACEMENT, RESULT_DISCARD, CAUSE_DISCARDED_BY_USER))
        if not ctx.update_if_state(batch_id, source_path, fields, EncodeState.REPLACE_PENDING):
            logger.warning("교체 대기 항목 상태가 이미 바뀌어 폐기를 기록하지 않습니다: %s", source_path)
            return False, ""
        trace_replace(batch_id, source_path, action="discard", end="ok")
        return True, ""
    finally:
        if claimed_source is not None:
            ctx.claims.release(claimed_source)
        ctx.coordination.release_row(reservation)

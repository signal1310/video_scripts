"""교체 대기 처리(encode_replace_pending) 단위 테스트: 재시도, 그대로 교체, 포기, 폐기

- 실제 인코딩 없이 가짜 기록과 콜백으로 각 분기와 정리 호출을 확인
"""

import dataclasses
import logging
import os
import tempfile
import unittest
from collections.abc import Mapping
from typing import cast
from unittest import mock

from src.core.config import RESULT_POLICY_ARCHIVE
from src.core.diagnostics.encode_trace_log import (
    install_encode_trace_log,
    remove_encode_trace_log,
)
from src.core.diagnostics.encode_trace_tokens import TraceTokenRegistry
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
    decision,
    decisions_from_json,
    decisions_to_json,
)
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.encode_state import EncodeState
from src.service.encode import encode_reasons as reasons
from src.service.encode import encode_trace
from src.service.encode.encode_history import EncodeHistory, ItemRow
from src.service.encode.encode_job import EncodeJob, EncodeSettings, job_to_json
from src.service.encode.encode_output_history import EncodeOutputHistory
from src.service.encode.encode_path_claims import ResultPathClaims
from src.service.encode.encode_placement import place_result
from src.service.encode.encode_replace_pending import (
    DesignateOutcome,
    DesignateStatus,
    ReplacePendingContext,
    discard_replace_pending,
    forfeit_replace_pending,
    replace_designated_pending,
    retry_replace_pending,
)
from src.service.encode.encode_result_coordination import ResultActionCoordinator
from src.service.encode.encode_trace import TRACE_LOGGER_NAME, FingerprintCache, TraceIdentityRegistry

_ROOT: str = "root"
_PATH: str = "root/clip.mp4"
_PART: str = "root/clip.mp4.part"


def _job() -> EncodeJob:
    return EncodeJob(
        filename="clip.mp4",
        root_dir=_ROOT,
        source_path=_PATH,
        source_size=1000,
        source_mtime_ns=1,
        source_duration_sec=10.0,
        source_ext="mp4",
        fps=30.0,
        quality=22.0,
        purpose=GatePurpose.SAVING,
        output_size=None,
        scale_filter=None,
        maxrate_kbps=None,
    )


def _row(
    *,
    state: EncodeState = EncodeState.REPLACE_PENDING,
    output_path: str | None = "root/out/clip.mp4",
    reason: str = "",
    decisions_json: str | None = None,
    part_path: str | None = _PART,
) -> ItemRow:
    return ItemRow(
        batch_id=1,
        source_path=_PATH,
        source_size=1000,
        source_mtime_ns=1,
        plan_json=job_to_json(_job()),
        state=state,
        reason=reason,
        part_path=part_path,
        output_path=output_path,
        archive_path=None,
        started_at=None,
        ended_at=None,
        output_size=None,
        decode_retry=False,
        stderr_tail="",
        decisions_json=decisions_json,
    )


def _last_record(fields: Mapping[str, object]) -> tuple[str, str, str]:
    """갱신 필드에 덧붙은 마지막 결정 기록의 (단계, 결과, 원인)"""
    records = decisions_from_json(cast("str | None", fields["decisions_json"]))
    last = records[-1]
    return last.stage, last.result, last.cause


class _FakeHistory:
    """메모리 위의 항목 기록. 갱신 필드를 순서대로 기록"""

    def __init__(self, rows: list[ItemRow]) -> None:
        self.rows: list[ItemRow] = rows
        self.updates: list[tuple[str, dict[str, object]]] = []

    def list_items(self, batch_id: int) -> list[ItemRow]:
        return list(self.rows)

    def get_item(self, batch_id: int, source_path: str) -> ItemRow | None:
        return next((row for row in self.rows if row.source_path == source_path), None)

    def matching_row(self, source_path: str, expected_state: EncodeState | None) -> ItemRow | None:
        """갱신 대상 행. 기대 상태가 있으면 그 상태인 행만 고름"""
        row = self.get_item(0, source_path)
        if row is None:
            return None
        if expected_state is not None and row.state is not expected_state:
            return None
        return row

    def update_item(
        self,
        batch_id: int,
        source_path: str,
        fields: Mapping[str, object],
        *,
        expected_state: EncodeState | None = None,
    ) -> bool:
        if self.matching_row(source_path, expected_state) is None:
            return False
        self.updates.append((source_path, dict(fields)))
        return True


class _RecordingHistory(_FakeHistory):
    """행 조회 횟수를 기록하는 기록 대역"""

    def __init__(self, rows: list[ItemRow]) -> None:
        super().__init__(rows)
        self.reads: list[tuple[int, str]] = []

    def get_item(self, batch_id: int, source_path: str) -> ItemRow | None:
        self.reads.append((batch_id, source_path))
        return super().get_item(batch_id, source_path)


class _RejectingHistory(_FakeHistory):
    """갱신을 거부해 동시 상태 변화를 흉내 내는 기록"""

    def update_item(
        self,
        batch_id: int,
        source_path: str,
        fields: Mapping[str, object],
        *,
        expected_state: EncodeState | None = None,
    ) -> bool:
        return False


class _ApplyingHistory(_FakeHistory):
    """갱신 필드를 행에도 반영해 다음 시도가 앞선 저장 값을 읽게 함"""

    def update_item(
        self,
        batch_id: int,
        source_path: str,
        fields: Mapping[str, object],
        *,
        expected_state: EncodeState | None = None,
    ) -> bool:
        if not super().update_item(batch_id, source_path, fields, expected_state=expected_state):
            return False
        self.rows = [
            dataclasses.replace(row, **dict(fields))
            if row.source_path == source_path else row
            for row in self.rows
        ]
        return True


def _update(history: _FakeHistory, batch_id: int, source_path: str, fields: Mapping[str, object]) -> None:
    history.update_item(batch_id, source_path, fields)


def _update_if_state(
    history: _FakeHistory,
    batch_id: int,
    source_path: str,
    fields: Mapping[str, object],
    expected_state: EncodeState,
) -> bool:
    return history.update_item(batch_id, source_path, fields, expected_state=expected_state)


def _ctx(
    history: _FakeHistory,
    *,
    output_history: mock.Mock | None = None,
    owns_output_history: bool = True,
    move_into_place: mock.Mock | None = None,
    remove_part: mock.Mock | None = None,
    forget_analysis_row: mock.Mock | None = None,
    clear_encode_designation: mock.Mock | None = None,
    claims: ResultPathClaims | None = None,
    coordination: ResultActionCoordinator | None = None,
) -> ReplacePendingContext:
    return ReplacePendingContext(
        history=cast("EncodeHistory", history),
        settings=cast(
            "EncodeSettings",
            mock.Mock(
                encoder="libx264", encode_tag_mode="visible", encode_tag_name="tag",
                result_policy=RESULT_POLICY_ARCHIVE, archive_dirname="_원본보관",
            ),
        ),
        output_history=cast("EncodeOutputHistory", output_history or mock.Mock()),
        owns_output_history=owns_output_history,
        claims=claims if claims is not None else ResultPathClaims(),
        coordination=coordination if coordination is not None else ResultActionCoordinator(),
        move_into_place=move_into_place or mock.Mock(),
        update=lambda batch_id, source_path, fields: _update(history, batch_id, source_path, fields),
        update_if_state=lambda batch_id, source_path, fields, expected_state: _update_if_state(
            history, batch_id, source_path, fields, expected_state
        ),
        forget_analysis_row=forget_analysis_row or mock.Mock(),
        clear_encode_designation=clear_encode_designation or mock.Mock(),
        remove_part=remove_part or mock.Mock(),
    )


class TestReplacePending(unittest.TestCase):
    """교체 대기 네 동작의 성공, 분기와 정리 호출을 확인"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.output_path = os.path.join(self._tmp.name, "clip.mp4")
        with open(self.output_path, "wb") as handle:
            handle.write(b"r" * 40)
        self.part_path = os.path.join(self._tmp.name, "clip.mp4.part")
        with open(self.part_path, "wb") as handle:
            handle.write(b"p" * 20)

    def test_retry_success_marks_done_and_cleans_up(self) -> None:
        """재시도가 배치에 성공하면 완료로 두고 결과 이력, 분석 캐시, 인코딩 지정을 정리"""
        history = _FakeHistory([_row(output_path=self.output_path)])
        output_history = mock.Mock()
        move = mock.Mock()
        forget = mock.Mock()
        clear = mock.Mock()
        ctx = _ctx(
            history, output_history=output_history, move_into_place=move,
            forget_analysis_row=forget, clear_encode_designation=clear,
        )
        self.assertTrue(retry_replace_pending(ctx, 1))
        move.assert_called_once()
        _, fields = history.updates[0]
        self.assertEqual(fields["state"], EncodeState.DONE)
        self.assertIsNone(fields["part_path"])
        self.assertEqual(fields["output_size"], 40)
        self.assertEqual(_last_record(fields), (STAGE_PLACEMENT, RESULT_OK, CAUSE_PLACED))
        output_history.close.assert_called_once_with()
        forget.assert_called_once()
        clear.assert_called_once()

    def test_done_followups_run_each_when_the_history_write_fails(self) -> None:
        """완료 확정 뒤 결과 이력 기록이 실패해도 분석 캐시 정리와 지정 해제를 마치고 동작을 바꾼 것으로 보고"""
        for label, call in (
            ("retry", lambda ctx: retry_replace_pending(ctx, 1)),
            ("designate", lambda ctx: replace_designated_pending(ctx, 1, _PATH)),
        ):
            with self.subTest(action=label):
                history = _FakeHistory([_row(output_path=self.output_path)])
                output_history = mock.Mock()
                output_history.record_output.side_effect = RuntimeError("DB 잠김")
                forget = mock.Mock()
                clear = mock.Mock()
                ctx = _ctx(
                    history, output_history=output_history, move_into_place=mock.Mock(),
                    forget_analysis_row=forget, clear_encode_designation=clear,
                )
                with self.assertLogs("src.service.encode.encode_replace_pending", level="WARNING") as logs:
                    result = call(ctx)
                self.assertIs(history.updates[0][1]["state"], EncodeState.DONE)
                forget.assert_called_once()
                clear.assert_called_once()
                if label == "retry":
                    self.assertTrue(result)
                else:
                    self.assertIs(result, DesignateOutcome.PLACED)
                self.assertTrue(any("결과 이력 기록 실패" in line for line in logs.output))

    def test_done_followups_clear_designation_when_forgetting_analysis_fails(self) -> None:
        """분석 캐시 정리가 실패해도 인코딩 지정 해제를 계속하고 완료 동작으로 보고"""
        history = _FakeHistory([_row(output_path=self.output_path)])
        forget = mock.Mock(side_effect=RuntimeError("캐시 잠김"))
        clear = mock.Mock()
        ctx = _ctx(
            history, move_into_place=mock.Mock(), forget_analysis_row=forget, clear_encode_designation=clear
        )
        with self.assertLogs("src.service.encode.encode_replace_pending", level="WARNING") as logs:
            outcome = replace_designated_pending(ctx, 1, _PATH)
        self.assertIs(outcome, DesignateOutcome.PLACED)
        clear.assert_called_once()
        self.assertTrue(any("분석 캐시 정리 실패" in line for line in logs.output))

    def test_retry_automatic_skips_surge_held_item(self) -> None:
        """배치 끝 자동 재시도는 급증 보류 항목을 건너뛰어 사용자 판단을 기다림"""
        surge = reasons.transform_surge_reason(2000, 1000)
        history = _FakeHistory([_row(output_path=self.output_path, reason=surge)])
        move = mock.Mock()
        ctx = _ctx(history, move_into_place=move)
        self.assertFalse(retry_replace_pending(ctx, 1, automatic=True))
        move.assert_not_called()
        self.assertEqual(history.updates, [])

    def test_retry_failure_updates_reason_and_keeps_pending(self) -> None:
        """재시도가 여전히 실패하면 상태를 바꾸지 않고 사유만 갱신"""
        history = _FakeHistory([_row(output_path=self.output_path)])
        move = mock.Mock(side_effect=OSError("공유 위반"))
        output_history = mock.Mock()
        ctx = _ctx(history, output_history=output_history, move_into_place=move)
        self.assertTrue(retry_replace_pending(ctx, 1))
        _, fields = history.updates[0]
        self.assertNotIn("state", fields)
        self.assertIn("reason", fields)
        self.assertEqual(_last_record(fields), (STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING))
        output_history.close.assert_called_once_with()

    def test_retry_failure_with_the_same_reason_still_records_a_new_attempt(self) -> None:
        """같은 실패 사유가 반복되어도 상태는 교체 대기로 두고 새 시도 기록과 사유를 갱신"""
        previous_reason = reasons.replace_pending(OSError("공유 위반"))
        prior = decisions_to_json([decision(STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING)])
        history = _ApplyingHistory([
            _row(output_path=self.output_path, reason=previous_reason, decisions_json=prior)
        ])
        move = mock.Mock(side_effect=OSError("공유 위반"))
        ctx = _ctx(history, move_into_place=move)
        self.assertTrue(retry_replace_pending(ctx, 1, _PATH))
        self.assertIs(history.rows[0].state, EncodeState.REPLACE_PENDING)
        self.assertEqual(history.rows[0].reason, previous_reason)
        records = decisions_from_json(history.rows[0].decisions_json)
        self.assertEqual(len(records), 2)
        self.assertEqual(
            (records[-1].stage, records[-1].result, records[-1].cause),
            (STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING),
        )

    def test_retry_reads_only_replace_pending_candidates_from_the_batch(self) -> None:
        """전체 재시도는 처음 목록에서 교체 대기 행만 후보로 삼아 완료 등 다른 상태의 행은 다시 읽지 않음"""
        done_path = "root/done.mp4"
        for automatic in (False, True):
            with self.subTest(automatic=automatic):
                done = dataclasses.replace(_row(state=EncodeState.DONE), source_path=done_path)
                pending = _row(output_path=self.output_path)
                history = _RecordingHistory([done, pending])
                ctx = _ctx(history, move_into_place=mock.Mock())
                self.assertTrue(retry_replace_pending(ctx, 1, automatic=automatic))
                self.assertNotIn((1, done_path), history.reads)
                self.assertIn((1, _PATH), history.reads)
                self.assertEqual([source for source, _fields in history.updates], [_PATH])

    def test_retry_reports_false_when_no_row_changes(self) -> None:
        """재시도가 상태가 다른 행이나 경로 예약이 막힌 행을 건너뛰면 바꾼 행이 없다고 돌려줌"""
        history = _FakeHistory([_row(state=EncodeState.DONE)])
        claims = ResultPathClaims()
        ctx = _ctx(history, claims=claims)
        self.assertFalse(retry_replace_pending(ctx, 1))
        pending = _FakeHistory([_row(output_path=self.output_path)])
        claims.claim(_PATH, (_PATH,))
        self.addCleanup(claims.release, _PATH)
        self.assertFalse(retry_replace_pending(_ctx(pending, claims=claims), 1))
        self.assertEqual(pending.updates, [])

    def test_forfeit_turns_pending_into_failed(self) -> None:
        """포기는 교체 대기 항목을 실패로 바꾸고, 교체 대기가 아니면 거짓을 돌려줌"""
        history = _FakeHistory([_row(part_path=self.part_path)])
        ctx = _ctx(history)
        self.assertTrue(forfeit_replace_pending(ctx, 1, _PATH))
        _, fields = history.updates[0]
        self.assertEqual(fields["state"], EncodeState.FAILED)
        self.assertEqual(fields["reason"], reasons.REPLACE_FORFEITED)
        self.assertEqual(_last_record(fields), (STAGE_PLACEMENT, RESULT_FAIL, CAUSE_REPLACE_FORFEITED))
        self.assertFalse(forfeit_replace_pending(ctx, 1, "root/other.mp4"))

    def test_forfeit_without_part_reports_no_temporary_result_left(self) -> None:
        """임시 결과 파일이 없거나 기록에 없으면 둘 다 남았다는 문구 대신 그 사실을 담은 사유를 남김"""
        missing = os.path.join(self._tmp.name, "gone.mp4.part")
        history = _FakeHistory([_row(part_path=missing)])
        ctx = _ctx(history)
        self.assertTrue(forfeit_replace_pending(ctx, 1, _PATH))
        _, fields = history.updates[0]
        self.assertEqual(fields["state"], EncodeState.FAILED)
        self.assertEqual(fields["reason"], reasons.REPLACE_FORFEITED_PART_MISSING)
        self.assertEqual(_last_record(fields), (STAGE_PLACEMENT, RESULT_FAIL, CAUSE_REPLACE_FORFEITED))

        no_record = _FakeHistory([_row(part_path=None)])
        self.assertTrue(forfeit_replace_pending(_ctx(no_record), 1, _PATH))
        _, unrecorded = no_record.updates[0]
        self.assertEqual(unrecorded["reason"], reasons.REPLACE_FORFEITED_PART_MISSING)

    def _placing_move(self) -> mock.Mock:
        """실제 파일을 원본 보관 정책의 배치 함수로 옮기는 대역"""

        def move(_job: EncodeJob, part: str, final: str, expected_size: int | None) -> None:
            place_result(
                source=os.path.join(self._tmp.name, "gone-source.mp4"), part=part, final=final,
                archive_dirname="archive", policy=RESULT_POLICY_ARCHIVE, mtime_ns=1, expected_size=expected_size)

        return mock.Mock(side_effect=move)

    def _unsized_history(self) -> tuple[_ApplyingHistory, str]:
        """결과 크기 기록이 없는 교체 대기 항목과 아직 비어 있는 최종 경로"""
        final = os.path.join(self._tmp.name, "placed.mp4")
        return _ApplyingHistory([_row(output_path=final, part_path=self.part_path)]), final

    def test_retry_after_a_failure_past_the_move_completes_an_unsized_row(self) -> None:
        """크기 기록이 없는 항목이 임시 파일을 옮긴 뒤 실패해도 다음 재시도에서 완료됨"""
        history, final = self._unsized_history()
        ctx = _ctx(history, move_into_place=self._placing_move())
        with mock.patch("src.service.encode.encode_placement.os.utime", side_effect=OSError("공유 위반")):
            retry_replace_pending(ctx, 1)
        self.assertFalse(os.path.exists(self.part_path))
        self.assertIs(history.rows[0].state, EncodeState.REPLACE_PENDING)
        self.assertEqual(history.rows[0].output_size, 20)
        retry_replace_pending(ctx, 1)
        self.assertIs(history.rows[0].state, EncodeState.DONE)
        self.assertEqual(os.path.getsize(final), 20)

    def test_replace_designated_after_a_failure_past_the_move_completes_an_unsized_row(self) -> None:
        """그대로 교체도 크기 기록이 없는 항목의 크기를 옮기기 전에 저장해 다시 고르면 완료됨"""
        history, _final = self._unsized_history()
        ctx = _ctx(history, move_into_place=self._placing_move())
        with mock.patch("src.service.encode.encode_placement.os.utime", side_effect=OSError("공유 위반")):
            failed = replace_designated_pending(ctx, 1, _PATH)
        self.assertIs(failed.status, DesignateStatus.FAILED)
        self.assertIn("공유 위반", failed.failure)
        self.assertEqual(history.rows[0].output_size, 20)
        self.assertIs(replace_designated_pending(ctx, 1, _PATH), DesignateOutcome.PLACED)
        self.assertIs(history.rows[0].state, EncodeState.DONE)

    def test_forfeit_with_a_placed_result_reports_the_result_left(self) -> None:
        """임시 파일을 최종 경로로 옮긴 뒤 원본 삭제만 실패한 항목의 포기는 결과가 남았다고 기록"""
        cases = (
            (self.output_path, 40, reasons.REPLACE_FORFEITED),
            (self.output_path, 41, reasons.REPLACE_FORFEITED_PART_MISSING),
            (self.output_path, None, reasons.REPLACE_FORFEITED_PART_MISSING),
        )
        missing = os.path.join(self._tmp.name, "gone.mp4.part")
        for output_path, output_size, expected in cases:
            with self.subTest(output_size=output_size):
                row = dataclasses.replace(
                    _row(output_path=output_path, part_path=missing), output_size=output_size)
                history = _FakeHistory([row])
                self.assertTrue(forfeit_replace_pending(_ctx(history), 1, _PATH))
                self.assertEqual(history.updates[0][1]["reason"], expected)

    def test_forfeit_does_not_count_the_source_itself_as_a_placed_result(self) -> None:
        """최종 경로가 원본과 같으면 크기가 같은 파일이 있어도 결과가 남았다고 보지 않음"""
        job = dataclasses.replace(_job(), source_path=self.output_path)
        row = dataclasses.replace(
            _row(output_path=self.output_path, part_path=None), plan_json=job_to_json(job), output_size=40)
        history = _FakeHistory([row])
        self.assertTrue(forfeit_replace_pending(_ctx(history), 1, _PATH))
        self.assertEqual(history.updates[0][1]["reason"], reasons.REPLACE_FORFEITED_PART_MISSING)

    def test_replace_designated_success_places_and_closes(self) -> None:
        """그대로 교체는 결과를 배치하고 완료로 두며 결과 이력 연결을 닫음"""
        history = _FakeHistory([_row(output_path=self.output_path, reason=reasons.transform_surge_reason(2000, 1000))])
        output_history = mock.Mock()
        move = mock.Mock()
        ctx = _ctx(history, output_history=output_history, move_into_place=move)
        self.assertIs(replace_designated_pending(ctx, 1, _PATH), DesignateOutcome.PLACED)
        move.assert_called_once()
        _, fields = history.updates[0]
        self.assertEqual(fields["state"], EncodeState.DONE)
        self.assertIn("reason", fields)
        self.assertEqual(_last_record(fields), (STAGE_PLACEMENT, RESULT_OK, CAUSE_PLACED))
        output_history.close_output_history.assert_called_once_with()

    def test_replace_designated_failure_keeps_pending_and_returns_its_reason(self) -> None:
        """그대로 교체가 실패하면 상태는 교체 대기로 두고 갱신한 사유를 결과에 담아 돌려줌"""
        history = _FakeHistory([_row(output_path=self.output_path)])
        move = mock.Mock(side_effect=OSError("공유 위반"))
        ctx = _ctx(history, move_into_place=move)
        outcome = replace_designated_pending(ctx, 1, _PATH)
        self.assertIs(outcome.status, DesignateStatus.FAILED)
        self.assertTrue(outcome.failed)
        self.assertFalse(outcome.blocked)
        self.assertFalse(outcome.placed)
        _, fields = history.updates[0]
        self.assertNotIn("state", fields)
        self.assertEqual(fields["reason"], outcome.failure)
        self.assertIn("공유 위반", outcome.failure)
        self.assertEqual(_last_record(fields), (STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING))

    def test_replace_designated_failure_keeps_the_surge_prefix_in_its_reason(self) -> None:
        """급증 보류 항목의 그대로 교체 실패 사유는 배치 끝 자동 재시도를 막는 급증 표식을 유지함"""
        surge = reasons.transform_surge_reason(2000, 1000)
        history = _FakeHistory([_row(output_path=self.output_path, reason=surge)])
        ctx = _ctx(history, move_into_place=mock.Mock(side_effect=OSError("공유 위반")))
        outcome = replace_designated_pending(ctx, 1, _PATH)
        self.assertIs(outcome.status, DesignateStatus.FAILED)
        self.assertTrue(outcome.failure.startswith(surge))
        self.assertIn("공유 위반", outcome.failure)

    def test_replace_designated_failure_reports_blocked_when_the_row_changes_while_recording(self) -> None:
        """옮기기 실패 사유를 기록하는 사이 행이 바뀌면 실패가 아니라 막힌 결과로 돌려줌"""
        history = _RejectingHistory([_row(output_path=self.output_path)])
        ctx = _ctx(history, move_into_place=mock.Mock(side_effect=OSError("공유 위반")))
        self.assertIs(replace_designated_pending(ctx, 1, _PATH), DesignateOutcome.BLOCKED)
        self.assertEqual(history.updates, [])

    def test_replace_designated_reports_blocked_when_claim_or_row_cannot_be_used(self) -> None:
        """그대로 교체가 경로 예약이나 행 예약, 쓸 수 없는 행에 막히면 배치 실패와 구분해 BLOCKED를 돌려줌"""
        history = _FakeHistory([_row(output_path=self.output_path)])
        claims = ResultPathClaims()
        claims.claim(_PATH, (_PATH,))
        self.addCleanup(claims.release, _PATH)
        self.assertIs(
            replace_designated_pending(_ctx(history, claims=claims), 1, _PATH),
            DesignateOutcome.BLOCKED,
        )
        coordinator = ResultActionCoordinator()
        reservation = coordinator.reserve_row(1, _PATH)
        self.assertIsNotNone(reservation)
        self.assertIs(
            replace_designated_pending(_ctx(history, coordination=coordinator), 1, _PATH),
            DesignateOutcome.BLOCKED,
        )
        assert reservation is not None
        coordinator.release_row(reservation)
        self.assertIs(
            replace_designated_pending(_ctx(_FakeHistory([_row(output_path=None)])), 1, _PATH),
            DesignateOutcome.BLOCKED,
        )
        self.assertEqual(history.updates, [])

    def test_discard_success_marks_discarded(self) -> None:
        """폐기는 임시 결과를 지우고 폐기로 두며, 교체 대기가 아니면 (거짓, 빈 문구)를 돌려줌"""
        history = _FakeHistory([_row()])
        remove = mock.Mock()
        ctx = _ctx(history, remove_part=remove)
        self.assertEqual(discard_replace_pending(ctx, 1, _PATH), (True, ""))
        remove.assert_called_once_with(_PART)
        _, fields = history.updates[0]
        self.assertEqual(fields["state"], EncodeState.DISCARDED)
        self.assertEqual(fields["reason"], reasons.DISCARDED_BY_USER)
        self.assertEqual(_last_record(fields), (STAGE_PLACEMENT, RESULT_DISCARD, CAUSE_DISCARDED_BY_USER))
        self.assertEqual(discard_replace_pending(ctx, 1, "root/other.mp4"), (False, ""))

    def test_discard_remove_failure_keeps_pending(self) -> None:
        """임시 파일을 지우지 못하면 예외를 올리지 않고 실패 사유를 돌려줌"""
        history = _FakeHistory([_row()])
        remove = mock.Mock(side_effect=OSError("공유 위반"))
        ctx = _ctx(history, remove_part=remove)
        changed, failure = discard_replace_pending(ctx, 1, _PATH)
        self.assertFalse(changed)
        self.assertIn("공유 위반", failure)
        self.assertEqual(history.updates, [])

    def test_ui_operations_do_not_read_source_content_for_trace_tokens(self) -> None:
        """화면 슬롯에서 부른 포기, 그대로 교체, 폐기는 추적 토큰 때문에 원본 내용을 읽지 않음"""
        trace_logger = logging.getLogger(TRACE_LOGGER_NAME)
        previous_level = trace_logger.level
        trace_logger.setLevel(logging.DEBUG)
        self.addCleanup(trace_logger.setLevel, previous_level)
        session = install_encode_trace_log(self._tmp.name)
        self.addCleanup(remove_encode_trace_log, session)
        with (
            mock.patch.object(encode_trace, "_IDENTITIES", TraceIdentityRegistry()),
            mock.patch.object(encode_trace, "_FINGERPRINTS", FingerprintCache()),
            mock.patch("src.core.diagnostics.encode_trace_tokens.TRACE_TOKENS", TraceTokenRegistry()),
            mock.patch.object(
                encode_trace, "compute_fingerprint", side_effect=AssertionError("원본을 읽음")
            ) as fingerprint,
        ):
            forfeit_history = _FakeHistory([_row(part_path=self.part_path)])
            self.assertTrue(forfeit_replace_pending(_ctx(forfeit_history), 1, _PATH))
            designated_history = _FakeHistory([_row(output_path=self.output_path)])
            self.assertIs(
                replace_designated_pending(
                    _ctx(designated_history, move_into_place=mock.Mock()), 1, _PATH
                ),
                DesignateOutcome.PLACED,
            )
            discard_history = _FakeHistory([_row()])
            self.assertEqual(
                discard_replace_pending(_ctx(discard_history, remove_part=mock.Mock()), 1, _PATH),
                (True, ""),
            )
        fingerprint.assert_not_called()

    def test_operation_appends_to_existing_records_instead_of_replacing(self) -> None:
        """이미 기록이 있는 항목의 교체 동작은 기존 기록을 유지하고 새 배치 기록을 뒤에 덧붙임"""
        prior = decisions_to_json([decision(STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING)])
        history = _FakeHistory([_row(output_path=self.output_path, decisions_json=prior)])
        ctx = _ctx(history, move_into_place=mock.Mock())
        retry_replace_pending(ctx, 1)
        _, fields = history.updates[0]
        records = decisions_from_json(cast("str | None", fields["decisions_json"]))
        self.assertEqual(
            [(record.stage, record.result, record.cause) for record in records],
            [
                (STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING),
                (STAGE_PLACEMENT, RESULT_OK, CAUSE_PLACED),
            ],
        )


if __name__ == "__main__":
    unittest.main()


"""이어서 인코딩 준비 검증: 보관 뒤 중단 항목의 교체 대기 전환, 원본 변경 제외, 기록 밖 임시 파일 목록"""

import os
import tempfile
import unittest
from unittest import mock

from src.core import encoder_specs
from src.core.encode.encode_decision import (
    CAUSE_ARGS_CHANGED,
    CAUSE_REPLACE_PENDING,
    CAUSE_SOURCE_CHANGED,
    RESULT_PENDING,
    RESULT_SKIP,
    STAGE_PLACEMENT,
    STAGE_PRECHECK,
    decisions_from_json,
)
from src.core.encode.encode_state import EncodeState
from src.service.encode.encode_history import EncodeHistory, ItemRow, NewItem
from src.service.encode.encode_reasons import (
    ARCHIVE_INTERRUPTED,
    PART_LEFT,
    RESUME_ARGS_CHANGED,
    RESUME_SOURCE_CHANGED,
)
from src.service.encode.encode_resume import (
    ResumeCount,
    count_resume,
    find_unrecorded_parts,
    leftover_part_path,
    prepare_resume,
)

SOURCE_SIZE: int = 4
SOURCE_MTIME_NS: int = 1_600_000_000_000_000_000


class ResumeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root: str = self._tmp.name
        self.history = EncodeHistory(os.path.join(self.root, "video_cache.sqlite3"), sleep=lambda _s: None)

    def tearDown(self) -> None:
        self.history.close()
        self._tmp.cleanup()

    def test_interrupted_after_archive_becomes_replace_pending(self) -> None:
        """원본이 보관 폴더로 옮겨진 뒤 끊긴 진행 중 항목은 결과를 지우지 않고 교체 대기로 둠"""
        source = os.path.join(self.root, "a.mp4")
        archive = os.path.join(self.root, "_orig", "a.mp4")
        part = os.path.join(self.root, "a.mp4.part")
        os.makedirs(os.path.dirname(archive))
        for path in (archive, part):
            with open(path, "wb") as handle:
                handle.write(b"data")
        batch_id = self.history.create_batch(self.root, "{}", [NewItem(source, SOURCE_SIZE, SOURCE_MTIME_NS, "{}")])
        self.history.update_item(
            batch_id,
            source,
            {"state": EncodeState.RUNNING, "part_path": part, "archive_path": archive},
        )

        prepare_resume(self.history, batch_id, 0)

        row = self.history.list_items(batch_id)[0]
        self.assertIs(row.state, EncodeState.REPLACE_PENDING)
        self.assertEqual(row.reason, ARCHIVE_INTERRUPTED)
        self.assertTrue(os.path.exists(part))
        records = decisions_from_json(row.decisions_json)
        self.assertEqual(
            (records[-1].stage, records[-1].result, records[-1].cause),
            (STAGE_PLACEMENT, RESULT_PENDING, CAUSE_REPLACE_PENDING),
        )

    def test_changed_source_is_skipped_and_unrecorded_parts_are_listed(self) -> None:
        """원본 크기가 기록과 다르면 건너뜀으로 바꾸고, 기록 밖 임시 파일은 삭제하지 않고 목록으로만 돌려줌"""
        source = os.path.join(self.root, "b.mp4")
        with open(source, "wb") as handle:
            handle.write(b"changed-bytes")
        batch_id = self.history.create_batch(self.root, "{}", [NewItem(source, SOURCE_SIZE, SOURCE_MTIME_NS, "{}")])
        self.history.update_item(
            batch_id,
            source,
            {
                "source_info_json": "{\"container\":\"mp4\"}",
                "result_info_json": "{\"container\":\"mp4\"}",
                "environment_json": "{\"app_version\":\"0.1.0\"}",
            },
        )
        orphan = os.path.join(self.root, "orphan.mp4.part")
        with open(orphan, "wb") as handle:
            handle.write(b"o")

        report = prepare_resume(self.history, batch_id, 0)

        self.assertEqual((report.resumable, report.excluded, report.removed_parts), (0, 1, 0))
        row = self.history.list_items(batch_id)[0]
        self.assertIs(row.state, EncodeState.SKIPPED)
        self.assertEqual(row.reason, RESUME_SOURCE_CHANGED)
        self.assertIsNone(row.source_info_json)
        self.assertIsNone(row.result_info_json)
        self.assertIsNone(row.environment_json)
        self.assertEqual(find_unrecorded_parts([self.root], recorded=set()), [orphan])
        self.assertTrue(os.path.exists(orphan))

    def test_count_resume_matches_prepare_and_does_not_change_rows(self) -> None:
        """대화상자용 개수는 기록을 바꾸지 않고, 같은 조건의 준비 결과와 같아야 함"""
        same = _make_source(self.root, "same.mp4", b"data", SOURCE_MTIME_NS)
        changed = _make_source(self.root, "changed.mp4", b"longer-data", SOURCE_MTIME_NS)
        batch_id = self.history.create_batch(
            self.root,
            "{}",
            [
                NewItem(same, SOURCE_SIZE, SOURCE_MTIME_NS, "{}"),
                NewItem(changed, SOURCE_SIZE, SOURCE_MTIME_NS, "{}"),
            ],
        )

        before = count_resume(self.history, batch_id, 0)

        self.assertEqual((before.resumable, before.excluded), (1, 1))
        self.assertTrue(all(row.state is EncodeState.PENDING for row in self.history.list_items(batch_id)))
        report = prepare_resume(self.history, batch_id, 0)
        self.assertEqual((report.resumable, report.excluded), (before.resumable, before.excluded))

    def test_count_resume_skips_items_interrupted_after_archive(self) -> None:
        """보관 뒤 끊긴 항목은 교체 대기로 바뀌므로 재개 개수에 넣지 않음"""
        source = os.path.join(self.root, "c.mp4")
        archive = os.path.join(self.root, "_orig", "c.mp4")
        part = os.path.join(self.root, "c.mp4.part")
        os.makedirs(os.path.dirname(archive))
        for path in (archive, part):
            with open(path, "wb") as handle:
                handle.write(b"data")
        batch_id = self.history.create_batch(self.root, "{}", [NewItem(source, SOURCE_SIZE, SOURCE_MTIME_NS, "{}")])
        self.history.update_item(batch_id, source, {"state": EncodeState.RUNNING, "part_path": part, "archive_path": archive})

        self.assertEqual(count_resume(self.history, batch_id, 0), ResumeCount(resumable=0, excluded=0, replace_pending=1))

    def test_count_resume_counts_replace_pending_items_apart_from_resumable_ones(self) -> None:
        """교체 대기 항목은 재개 개수에 넣지 않고 교체 대기 개수로 따로 셈(교체만 남은 배치의 문장용)"""
        pending = os.path.join(self.root, "pending.mp4")
        batch_id = self.history.create_batch(self.root, "{}", [NewItem(pending, SOURCE_SIZE, SOURCE_MTIME_NS, "{}")])
        self.history.update_item(batch_id, pending, {"state": EncodeState.REPLACE_PENDING, "reason": "교체 실패"})

        self.assertEqual(count_resume(self.history, batch_id, 0), ResumeCount(resumable=0, excluded=0, replace_pending=1))

    def test_count_resume_counts_every_pending_item_as_excluded_when_the_revision_changed(self) -> None:
        """배치의 인자 판이 현행과 다르면 대기 항목은 재개가 아니라 제외 개수로 셈"""
        same = _make_source(self.root, "same.mp4", b"data", SOURCE_MTIME_NS)
        batch_id = self.history.create_batch(self.root, "{}", [NewItem(same, SOURCE_SIZE, SOURCE_MTIME_NS, "{}")])

        with mock.patch.object(encoder_specs, "ENCODE_ARGS_REVISION", 1):
            changed = count_resume(self.history, batch_id, 0)
            unchanged = count_resume(self.history, batch_id, 1)

        self.assertEqual((changed.resumable, changed.excluded), (0, 1))
        self.assertEqual((unchanged.resumable, unchanged.excluded), (1, 0))

    def test_changed_revision_skips_pending_items_and_removes_only_recorded_parts(self) -> None:
        """인자 판이 바뀌면 대기 항목을 모두 건너뜀으로 바꾸고, 그 항목이 기록한 임시 파일만 지우며 원본은 두드리지 않음"""
        first = _make_source(self.root, "first.mp4", b"data", SOURCE_MTIME_NS)
        second = _make_source(self.root, "second.mp4", b"data", SOURCE_MTIME_NS)
        recorded = _make_source(self.root, "first.mp4.part", b"partial", SOURCE_MTIME_NS)
        orphan = _make_source(self.root, "orphan.mp4.part", b"orphan", SOURCE_MTIME_NS)
        batch_id = self.history.create_batch(
            self.root,
            "{}",
            [
                NewItem(first, SOURCE_SIZE, SOURCE_MTIME_NS, "{}"),
                NewItem(second, SOURCE_SIZE, SOURCE_MTIME_NS, "{}"),
            ],
        )
        self.history.update_item(
            batch_id,
            first,
            {
                "state": EncodeState.RUNNING,
                "part_path": recorded,
                "source_info_json": "{\"container\":\"mp4\"}",
                "result_info_json": "{\"container\":\"mp4\"}",
                "environment_json": "{\"app_version\":\"0.1.0\"}",
            },
        )

        with mock.patch.object(encoder_specs, "ENCODE_ARGS_REVISION", 1):
            report = prepare_resume(self.history, batch_id, 0)

        self.assertEqual((report.resumable, report.excluded, report.removed_parts), (0, 2, 1))
        rows = {row.source_path: row for row in self.history.list_items(batch_id)}
        for source in (first, second):
            self.assertIs(rows[source].state, EncodeState.SKIPPED)
            self.assertEqual(rows[source].reason, RESUME_ARGS_CHANGED)
            self.assertIsNone(rows[source].source_info_json)
            self.assertIsNone(rows[source].result_info_json)
            self.assertIsNone(rows[source].environment_json)
            records = decisions_from_json(rows[source].decisions_json)
            self.assertEqual(
                (records[-1].stage, records[-1].result, records[-1].cause),
                (STAGE_PRECHECK, RESULT_SKIP, CAUSE_ARGS_CHANGED),
            )
            self.assertEqual(os.path.getsize(source), SOURCE_SIZE)
            self.assertEqual(os.stat(source).st_mtime_ns, SOURCE_MTIME_NS)
        self.assertFalse(os.path.exists(recorded))
        self.assertTrue(os.path.exists(orphan))

    def test_same_revision_keeps_the_current_behavior(self) -> None:
        """판이 같으면 지금까지처럼 원본이 같은 항목은 재개하고 원본이 바뀐 항목만 제외"""
        same = _make_source(self.root, "same.mp4", b"data", SOURCE_MTIME_NS)
        changed = _make_source(self.root, "changed.mp4", b"longer-data", SOURCE_MTIME_NS)
        batch_id = self.history.create_batch(
            self.root,
            "{}",
            [
                NewItem(same, SOURCE_SIZE, SOURCE_MTIME_NS, "{}"),
                NewItem(changed, SOURCE_SIZE, SOURCE_MTIME_NS, "{}"),
            ],
        )

        with mock.patch.object(encoder_specs, "ENCODE_ARGS_REVISION", 1):
            report = prepare_resume(self.history, batch_id, 1)

        self.assertEqual((report.resumable, report.excluded), (1, 1))
        rows = {row.source_path: row for row in self.history.list_items(batch_id)}
        self.assertIs(rows[same].state, EncodeState.PENDING)
        self.assertIs(rows[changed].state, EncodeState.SKIPPED)
        self.assertEqual(rows[changed].reason, RESUME_SOURCE_CHANGED)
        records = decisions_from_json(rows[changed].decisions_json)
        self.assertEqual(
            (records[-1].stage, records[-1].result, records[-1].cause),
            (STAGE_PRECHECK, RESULT_SKIP, CAUSE_SOURCE_CHANGED),
        )
        self.assertIsNone(rows[same].decisions_json)

    def test_resumable_item_clears_interrupted_attempt_records(self) -> None:
        """재개할 항목은 중단된 시도의 결정 기록과 스냅샷, 환경 값을 남기지 않음"""
        same = _make_source(self.root, "same.mp4", b"data", SOURCE_MTIME_NS)
        batch_id = self.history.create_batch(self.root, "{}", [NewItem(same, SOURCE_SIZE, SOURCE_MTIME_NS, "{}")])
        self.history.update_item(
            batch_id,
            same,
            {
                "state": EncodeState.RUNNING,
                "part_path": os.path.join(self.root, "same.mp4.part"),
                "decisions_json": "[{\"stage\":\"main_encode\",\"result\":\"ok\"}]",
                "source_info_json": "{\"container\":\"mp4\"}",
                "result_info_json": "{\"container\":\"mp4\"}",
                "environment_json": "{\"app_version\":\"0.1.0\"}",
            },
        )

        report = prepare_resume(self.history, batch_id, 0)

        self.assertEqual(report.resumable, 1)
        row = self.history.list_items(batch_id)[0]
        self.assertIs(row.state, EncodeState.PENDING)
        self.assertIsNone(row.decisions_json)
        self.assertIsNone(row.source_info_json)
        self.assertIsNone(row.result_info_json)
        self.assertIsNone(row.environment_json)

    def test_changed_revision_leaves_done_failed_and_replace_pending_rows_untouched(self) -> None:
        """인자 판이 바뀌어도 완료, 실패, 교체 대기 행은 상태와 사유를 바꾸지 않음"""
        pending = _make_source(self.root, "pending.mp4", b"data", SOURCE_MTIME_NS)
        done = _make_source(self.root, "done.mp4", b"data", SOURCE_MTIME_NS)
        failed = _make_source(self.root, "failed.mp4", b"data", SOURCE_MTIME_NS)
        replacing = _make_source(self.root, "replacing.mp4", b"data", SOURCE_MTIME_NS)
        batch_id = self.history.create_batch(
            self.root,
            "{}",
            [
                NewItem(path, SOURCE_SIZE, SOURCE_MTIME_NS, "{}")
                for path in (pending, done, failed, replacing)
            ],
        )
        self.history.update_item(batch_id, done, {"state": EncodeState.DONE, "reason": "완료"})
        self.history.update_item(batch_id, failed, {"state": EncodeState.FAILED, "reason": "실패"})
        self.history.update_item(batch_id, replacing, {"state": EncodeState.REPLACE_PENDING, "reason": "교체 대기"})

        with mock.patch.object(encoder_specs, "ENCODE_ARGS_REVISION", 1):
            report = prepare_resume(self.history, batch_id, 0)

        self.assertEqual((report.resumable, report.excluded), (0, 1))
        rows = {row.source_path: row for row in self.history.list_items(batch_id)}
        self.assertIs(rows[pending].state, EncodeState.SKIPPED)
        self.assertIs(rows[done].state, EncodeState.DONE)
        self.assertEqual(rows[done].reason, "완료")
        self.assertIs(rows[failed].state, EncodeState.FAILED)
        self.assertEqual(rows[failed].reason, "실패")
        self.assertIs(rows[replacing].state, EncodeState.REPLACE_PENDING)
        self.assertEqual(rows[replacing].reason, "교체 대기")

        """인자 판이 바뀌어도 보관 뒤 끊긴 항목은 결과를 지우거나 건너뛰지 않고 교체 대기로 둠"""
        source = os.path.join(self.root, "e.mp4")
        archive = os.path.join(self.root, "_orig", "e.mp4")
        part = os.path.join(self.root, "e.mp4.part")
        os.makedirs(os.path.dirname(archive))
        for path in (archive, part):
            with open(path, "wb") as handle:
                handle.write(b"data")
        batch_id = self.history.create_batch(self.root, "{}", [NewItem(source, SOURCE_SIZE, SOURCE_MTIME_NS, "{}")])
        self.history.update_item(
            batch_id,
            source,
            {"state": EncodeState.RUNNING, "part_path": part, "archive_path": archive},
        )

        with mock.patch.object(encoder_specs, "ENCODE_ARGS_REVISION", 1):
            report = prepare_resume(self.history, batch_id, 0)

        self.assertEqual((report.resumable, report.excluded, report.removed_parts), (0, 0, 0))
        row = self.history.list_items(batch_id)[0]
        self.assertIs(row.state, EncodeState.REPLACE_PENDING)
        self.assertEqual(row.reason, ARCHIVE_INTERRUPTED)
        self.assertTrue(os.path.exists(part))
        self.assertTrue(os.path.exists(archive))

    def test_leftover_part_is_the_recorded_part_or_the_planned_part_of_a_part_left_failure(self) -> None:
        """교체 대기와 실패 행이 가리키는 임시 파일: 기록된 임시 파일, 또는 임시 파일 때문에 실패한 행의 결과 경로에 붙은 임시 파일"""
        source = os.path.join(self.root, "d.mp4")
        batch_id = self.history.create_batch(self.root, "{}", [NewItem(source, SOURCE_SIZE, SOURCE_MTIME_NS, "{}")])

        def row_after(fields: dict[str, object]) -> ItemRow:
            self.history.update_item(batch_id, source, fields)
            return self.history.list_items(batch_id)[0]

        recorded = os.path.join(self.root, "d.mp4.part")
        self.assertEqual(leftover_part_path(row_after({"state": EncodeState.REPLACE_PENDING, "part_path": recorded})), recorded)
        self.assertEqual(leftover_part_path(row_after({"state": EncodeState.FAILED, "part_path": recorded})), recorded)
        planned = os.path.join(self.root, "_인코딩결과", "d.mp4")
        self.assertEqual(
            leftover_part_path(row_after({"state": EncodeState.FAILED, "reason": PART_LEFT, "part_path": None, "output_path": planned})),
            planned + ".part",
        )
        self.assertIsNone(leftover_part_path(row_after({"state": EncodeState.DONE, "part_path": None, "output_path": planned})))

    def test_uppercase_part_suffix_is_listed_as_unrecorded_and_matches_recorded_paths(self) -> None:
        """대문자 .PART도 기록 밖 임시 파일로 안내하고, 기록 경로와는 대소문자 차이를 무시해 비교"""
        upper = os.path.join(self.root, "orphan.mp4.PART")
        with open(upper, "wb") as handle:
            handle.write(b"o")
        lower = os.path.join(self.root, "orphan.mp4.part")
        self.assertEqual(find_unrecorded_parts([self.root], recorded=set()), [upper])
        self.assertEqual(find_unrecorded_parts([self.root], recorded={lower}), [])
        self.assertEqual(find_unrecorded_parts([self.root], recorded={upper}), [])

    def test_recorded_parts_include_closed_batches_and_unrecorded_list_ignores_same_path(self) -> None:
        """닫힌 배치의 임시 파일도 기록된 것으로 보고, 기록 경로는 구분자 차이와 무관하게 같은 파일로 봄"""
        source = os.path.join(self.root, "d.mp4")
        part = os.path.join(self.root, "d.mp4.part")
        with open(part, "wb") as handle:
            handle.write(b"p")
        batch_id = self.history.create_batch(self.root, "{}", [NewItem(source, SOURCE_SIZE, SOURCE_MTIME_NS, "{}")])
        self.history.update_item(batch_id, source, {"part_path": part})
        self.history.close_batch(batch_id)

        recorded = self.history.recorded_part_paths()

        self.assertEqual(recorded, {part})
        self.assertEqual(find_unrecorded_parts([self.root], recorded=recorded), [])
        dotted = os.path.join(self.root, ".", "d.mp4.part")
        self.assertEqual(find_unrecorded_parts([self.root], recorded={dotted}), [])


def _make_source(root: str, name: str, data: bytes, mtime_ns: int) -> str:
    """기록과 같은 크기와 수정 시각을 가진 원본 파일을 만듦"""
    path = os.path.join(root, name)
    with open(path, "wb") as handle:
        handle.write(data)
    os.utime(path, ns=(mtime_ns, mtime_ns))
    return path


if __name__ == "__main__":
    unittest.main(verbosity=2)

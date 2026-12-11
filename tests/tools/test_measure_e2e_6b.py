"""6b E2E 측정 스크립트 검증: 행 구성, 결과 정책/목적 행렬, 이름 충돌 행렬, 디스크 패치 복구, JSON 키

- FFmpeg 없이 실행 함수와 작업 입력 공장을 바꿔 끼워 행 구성만 검증
"""

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts import measure_e2e_6b as e2e

from src.core.encode.encode_gate import GatePurpose
from src.service.encode.encode_job import EncodeJob


def fake_job(path: Path, root: Path, purpose: GatePurpose) -> EncodeJob:
    stat = path.stat()
    return EncodeJob(
        filename=path.name,
        root_dir=str(root),
        source_path=str(path),
        source_size=stat.st_size,
        source_mtime_ns=stat.st_mtime_ns,
        source_duration_sec=6.0,
        source_ext=path.suffix.lstrip(".").lower(),
        fps=30.0,
        quality=22.0,
        purpose=purpose,
        output_size=None,
        scale_filter=None,
        maxrate_kbps=None,
    )


PUBLIC_KEYS: set[str] = {
    "result_policy", "purpose", "state", "reason", "source",
    "source_sha256_before", "source_sha256_after", "archive_path", "archive_sha256",
    "output_path", "output_size", "leftover_parts", "output_has_tag",
}
DISK_KEYS: set[str] = {
    "result_policy", "state", "reason", "source",
    "source_sha256_before", "source_sha256_after", "leftover_parts",
}
RESUME_KEYS: set[str] = {
    "purpose", "state", "reason", "source", "archive_path",
    "archive_sha256", "archive_matches_original", "leftover_parts",
}


class AcceptanceTests(unittest.TestCase):
    """E2E 인수 조건: 행렬 크기, 디스크 패치 복구, JSON 키 일치"""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.work = Path(self.tmp)
        src = self.work / "src"
        src.mkdir(parents=True)
        (src / "s_plain.mp4").write_bytes(b"plain")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_json_sections_have_expected_keys_and_counts(self) -> None:
        def execute(work: Path, folder: Path, settings: object, job: EncodeJob) -> e2e.ItemResult:
            return e2e.ItemResult("done", "", str(folder / "out.mp4"), None)

        with mock.patch.object(e2e, "output_has_encode_tag", return_value=None):
            policies = e2e.policy_rows(self.work, execute=execute, job_factory=fake_job)
        with mock.patch.object(e2e, "output_has_encode_tag", return_value=None):
            conflicts = e2e.conflict_rows(self.work, execute=execute, job_factory=fake_job)
        disk = e2e.disk_rows(self.work, execute=execute, job_factory=fake_job)
        resume = e2e.resume_rows(self.work, job_factory=fake_job)
        out = e2e.write_report(
            self.work, {"policies": policies, "conflicts": conflicts, "disk": disk, "resume": resume}
        )

        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual({"policies", "conflicts", "disk", "resume"}, set(data))
        self.assertEqual((12, 9, 1, 1), (len(data["policies"]), len(data["conflicts"]),
                                        len(data["disk"]), len(data["resume"])))
        self.assertEqual(PUBLIC_KEYS, set(data["policies"][0]))
        self.assertEqual(PUBLIC_KEYS | {"name_conflict", "preexisting_path",
                                        "preexisting_sha256_before", "preexisting_sha256_after"},
                         set(data["conflicts"][0]))
        self.assertEqual(DISK_KEYS, set(data["disk"][0]))
        self.assertEqual(RESUME_KEYS, set(data["resume"][0]))


class PolicyMatrixTests(unittest.TestCase):
    """결과 정책 3종 x 게이트 목적 4종 행렬"""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.work = Path(self.tmp)
        src = self.work / "src"
        src.mkdir(parents=True)
        (src / "s_plain.mp4").write_bytes(b"plain")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_policy_purpose_matrix_has_twelve_rows(self) -> None:
        def execute(work: Path, folder: Path, settings: object, job: EncodeJob) -> e2e.ItemResult:
            output = folder / "out.mp4"
            output.write_bytes(b"result")
            return e2e.ItemResult("done", "", str(output), None)

        with mock.patch.object(e2e, "output_has_encode_tag", return_value=True):
            rows = e2e.policy_rows(self.work, execute=execute, job_factory=fake_job)

        self.assertEqual(12, len(rows))
        self.assertEqual(
            [p for p in e2e.VALID_RESULT_POLICIES for _ in GatePurpose],
            [row["result_policy"] for row in rows],
        )
        self.assertEqual(
            [purpose.value for _ in e2e.VALID_RESULT_POLICIES for purpose in GatePurpose],
            [row["purpose"] for row in rows],
        )
        self.assertEqual(PUBLIC_KEYS, set(rows[0]))
        self.assertTrue(all(row["output_size"] == len(b"result") for row in rows))

    def test_policy_rows_record_missing_source(self) -> None:
        (self.work / "src" / "s_plain.mp4").unlink()
        rows = e2e.policy_rows(
            self.work,
            execute=lambda *_: e2e.ItemResult("done", "", None, None),
            job_factory=fake_job,
        )
        self.assertEqual(12, len(rows))
        self.assertEqual({"missing_source"}, {row["state"] for row in rows})


class ConflictMatrixTests(unittest.TestCase):
    """결과 정책 2종 x 이름 충돌 3종 행렬(별도 출력은 배치 하위 폴더 끔/켬 두 경우)"""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.work = Path(self.tmp)
        src = self.work / "src"
        src.mkdir(parents=True)
        (src / "s_plain.mp4").write_bytes(b"plain")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_conflict_matrix_has_nine_rows(self) -> None:
        preexisting: list[Path] = []

        def execute(work: Path, folder: Path, settings: object, job: EncodeJob) -> e2e.ItemResult:
            found = sorted(folder.rglob("*.mp4")) + sorted(folder.rglob("*.part"))
            preexisting.extend(p for p in found if p.read_bytes() == e2e.PREEXISTING_BYTES)
            return e2e.ItemResult("skipped", "same name", None, None)

        with mock.patch.object(e2e, "output_has_encode_tag", return_value=None):
            rows = e2e.conflict_rows(self.work, execute=execute, job_factory=fake_job)

        self.assertEqual(9, len(rows))
        self.assertEqual(
            [e2e.RESULT_POLICY_SEPARATE] * 6 + [e2e.RESULT_POLICY_ARCHIVE] * 3,
            [row["result_policy"] for row in rows],
        )
        self.assertEqual(
            [c for _ in range(2) for c in e2e.VALID_NAME_CONFLICT_POLICIES]
            + [c for c in e2e.VALID_NAME_CONFLICT_POLICIES],
            [row["name_conflict"] for row in rows],
        )
        for row in rows:
            preexisting_path = self.work / str(row["preexisting_path"])
            self.assertTrue(preexisting_path.exists())
            self.assertEqual(e2e.PREEXISTING_BYTES, preexisting_path.read_bytes())
            self.assertEqual(row["preexisting_sha256_before"], row["preexisting_sha256_after"])
        self.assertEqual(9, len(preexisting))
        # 별도 출력은 배치 하위 폴더를 켠 행만 폴더 안에서 같은 이름 처리를 확인
        expected_subdir = (
            [bool(batch) for batch in e2e.CONFLICT_BATCH_DIRNAMES
             for _ in e2e.VALID_NAME_CONFLICT_POLICIES]
            + [False for _ in e2e.VALID_NAME_CONFLICT_POLICIES]
        )
        for row, uses_subdir in zip(rows, expected_subdir, strict=True):
            self.assertEqual(
                uses_subdir, f"/{e2e.BATCH_SUBDIR}/" in str(row["preexisting_path"]).replace("\\", "/")
            )
        # 원본 경로에는 미리 둔 파일이 없어야 함
        source_paths = {str(self.work / "e2e" / "conflicts" / folder / "s_plain.mp4")
                        for folder in [
                            f"{policy}_{conflict}{suffix}"
                            for policy in (e2e.RESULT_POLICY_SEPARATE, e2e.RESULT_POLICY_ARCHIVE)
                            for conflict in e2e.VALID_NAME_CONFLICT_POLICIES
                            for suffix in ("", "_subdir")
                        ]}
        for row in rows:
            self.assertNotIn(str(self.work / str(row["preexisting_path"])), source_paths)

    def test_archive_rows_keep_preexisting_archive_untouched(self) -> None:
        def execute(work: Path, folder: Path, settings: object, job: EncodeJob) -> e2e.ItemResult:
            archive = folder / "_원본보관" / "s_plain.mp4"
            return e2e.ItemResult("failed", "보관 폴더에 같은 이름의 파일이 있음", str(folder / "s_plain.mp4"), str(archive))

        with mock.patch.object(e2e, "output_has_encode_tag", return_value=None):
            rows = e2e.conflict_rows(self.work, execute=execute, job_factory=fake_job)

        archive_rows = [row for row in rows if row["result_policy"] == e2e.RESULT_POLICY_ARCHIVE]
        self.assertEqual(3, len(archive_rows))
        for row in archive_rows:
            self.assertEqual("failed", row["state"])
            self.assertEqual(row["source_sha256_before"], row["source_sha256_after"])
            self.assertEqual(row["preexisting_sha256_before"], row["preexisting_sha256_after"])



class DiskRowsTests(unittest.TestCase):
    """디스크 여유 공간 0 주입이 호출 뒤 원래대로 돌아오는지"""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.work = Path(self.tmp)
        src = self.work / "src"
        src.mkdir(parents=True)
        (src / "s_plain.mp4").write_bytes(b"plain")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_disk_patch_reports_zero_free_and_is_undone(self) -> None:
        from src.service.encode import encode_service

        seen_free: list[int] = []

        def execute(work: Path, folder: Path, settings: object, job: EncodeJob) -> e2e.ItemResult:
            seen_free.append(encode_service.shutil.disk_usage(str(folder)).free)
            return e2e.ItemResult("skipped", "공간 부족", None, None)

        real_disk_usage = encode_service.shutil.disk_usage
        rows = e2e.disk_rows(self.work, execute=execute, job_factory=fake_job)

        self.assertEqual([0], seen_free)
        self.assertEqual(1, len(rows))
        self.assertEqual(
            {"result_policy", "state", "reason", "source",
             "source_sha256_before", "source_sha256_after", "leftover_parts"},
            set(rows[0]),
        )
        self.assertEqual("skipped", rows[0]["state"])
        self.assertEqual(rows[0]["source_sha256_before"], rows[0]["source_sha256_after"])
        self.assertIs(real_disk_usage, encode_service.shutil.disk_usage)
        self.assertGreater(encode_service.shutil.disk_usage(str(self.work)).free, 0)


class ResumeRowsTests(unittest.TestCase):
    """재개 행의 보관 파일 대조와 JSON 기록"""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.work = Path(self.tmp)
        src = self.work / "src"
        src.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_long_source_reports_skip_row(self) -> None:
        rows = e2e.resume_rows(self.work, job_factory=fake_job)
        self.assertEqual(1, len(rows))
        self.assertEqual("missing_source", rows[0]["state"])

    def test_resume_row_compares_archive_hash(self) -> None:
        folder = self.work / "e2e" / "resume"
        archive_dir = folder / "_원본보관"
        archive_dir.mkdir(parents=True)
        source = folder / "s_long_1080.mp4"
        source.write_bytes(b"original")
        (archive_dir / "s_long_1080.mp4").write_bytes(b"original")

        row = e2e.resume_row(self.work, folder, source, e2e.sha256(source), "_원본보관", "done", "")

        self.assertEqual(
            {"purpose", "state", "reason", "source", "archive_path",
             "archive_sha256", "archive_matches_original", "leftover_parts"},
            set(row),
        )
        self.assertEqual("done", row["state"])
        self.assertTrue(row["archive_matches_original"])
        self.assertEqual(e2e.sha256(source), row["archive_sha256"])
        self.assertEqual([], row["leftover_parts"])

    def test_write_report_merges_sections(self) -> None:
        section = [{"purpose": "keyframe_fix", "state": "done", "reason": "",
                    "source": "a.mp4", "archive_path": None, "archive_sha256": None,
                    "archive_matches_original": True, "leftover_parts": []}]
        e2e.write_report(self.work, {"resume": section})
        out = e2e.write_report(self.work, {"policies": []})

        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual({"resume", "policies"}, set(data))
        self.assertEqual(e2e.RESULT_JSON_NAME, out.name)

    def test_print_rows_writes_one_line_per_row(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            e2e.print_rows("disk", [{"state": "skipped"}, {"state": "failed"}])
        lines = buffer.getvalue().splitlines()
        self.assertEqual(2, len(lines))
        self.assertTrue(lines[0].startswith("disk "))
        self.assertIn("skipped", lines[0])


if __name__ == "__main__":
    unittest.main()



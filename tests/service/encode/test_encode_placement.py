"""결과 파일 배치(encode_placement) 단위 테스트: 원자적 교체 조건과 보관 폴더, 원본 보존"""

import os
import tempfile
import unittest
from unittest import mock

from src.core.config import (
    NAME_CONFLICT_NUMBER,
    NAME_CONFLICT_OVERWRITE,
    RESULT_POLICY_ARCHIVE,
    RESULT_POLICY_REPLACE,
    RESULT_POLICY_SEPARATE,
)
from src.service.encode.encode_placement import (
    move_without_overwrite,
    overwrites_existing_result,
    place_result,
)

SOURCE_BYTES: int = 500
RESULT_BYTES: int = 120
OLD_RESULT_BYTES: int = 40
MTIME_NS: int = 1_600_000_000 * 1_000_000_000


class _PlacementCase(unittest.TestCase):
    """임시 폴더에 원본, 기존 결과, 임시 결과 파일을 만드는 도우미"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name

    def _write(self, relative: str, size: int) -> str:
        path = os.path.join(self.root, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(b"s" * size)
        return path

    def _place(
        self,
        *,
        source: str,
        part: str,
        final: str,
        policy: str,
        name_conflict: str,
        expected_size: int | None = None,
    ) -> None:
        place_result(
            source=source,
            part=part,
            final=final,
            archive_dirname="_원본보관",
            policy=policy,
            mtime_ns=MTIME_NS,
            name_conflict=name_conflict,
            expected_size=expected_size,
        )


class TestMoveWithoutOverwrite(_PlacementCase):
    """덮어쓰지 않는 이동의 기본 규칙"""

    def test_existing_destination_raises_and_keeps_both_files(self) -> None:
        source = self._write("a.tmp", SOURCE_BYTES)
        destination = self._write("a.mp4", OLD_RESULT_BYTES)
        with self.assertRaises(FileExistsError):
            move_without_overwrite(source, destination)
        self.assertTrue(os.path.exists(source))
        self.assertEqual(os.path.getsize(destination), OLD_RESULT_BYTES)

    def test_missing_destination_is_renamed(self) -> None:
        source = self._write("a.tmp", SOURCE_BYTES)
        destination = os.path.join(self.root, "a.mp4")
        move_without_overwrite(source, destination)
        self.assertFalse(os.path.exists(source))
        self.assertEqual(os.path.getsize(destination), SOURCE_BYTES)


class TestOverwriteGate(_PlacementCase):
    """덮어쓰기 허용 조건은 별도 폴더에 저장 + 덮어쓰기 정책뿐"""

    def test_only_separate_policy_with_overwrite_is_allowed(self) -> None:
        self.assertTrue(overwrites_existing_result(RESULT_POLICY_SEPARATE, NAME_CONFLICT_OVERWRITE))
        for policy in (RESULT_POLICY_ARCHIVE, RESULT_POLICY_REPLACE):
            with self.subTest(policy=policy):
                self.assertFalse(overwrites_existing_result(policy, NAME_CONFLICT_OVERWRITE))
        for name_conflict in (NAME_CONFLICT_NUMBER, "skip", ""):
            with self.subTest(name_conflict=name_conflict):
                self.assertFalse(overwrites_existing_result(RESULT_POLICY_SEPARATE, name_conflict))


class TestAtomicReplace(_PlacementCase):
    """별도 폴더 + 덮어쓰기에서 임시 결과가 기존 결과를 원자적으로 교체"""

    def test_part_replaces_existing_result_and_source_is_untouched(self) -> None:
        source = self._write("clip.mp4", SOURCE_BYTES)
        final = self._write(os.path.join("_인코딩결과", "clip.mp4"), OLD_RESULT_BYTES)
        part = self._write(os.path.join("_인코딩결과", "clip.mp4.part"), RESULT_BYTES)

        self._place(
            source=source,
            part=part,
            final=final,
            policy=RESULT_POLICY_SEPARATE,
            name_conflict=NAME_CONFLICT_OVERWRITE,
        )

        self.assertEqual(os.path.getsize(final), RESULT_BYTES)
        self.assertFalse(os.path.exists(part))
        self.assertEqual(os.path.getsize(source), SOURCE_BYTES)
        self.assertEqual(os.stat(final).st_mtime_ns, MTIME_NS)

    def test_without_overwrite_policy_existing_result_is_kept(self) -> None:
        """덮어쓰기 정책이 아니면 기존 결과를 교체하지 않고 실패하며 두 파일 모두 남음"""
        source = self._write("clip.mp4", SOURCE_BYTES)
        final = self._write(os.path.join("_인코딩결과", "clip.mp4"), OLD_RESULT_BYTES)
        part = self._write(os.path.join("_인코딩결과", "clip.mp4.part"), RESULT_BYTES)

        with self.assertRaises(FileExistsError):
            self._place(
                source=source,
                part=part,
                final=final,
                policy=RESULT_POLICY_SEPARATE,
                name_conflict=NAME_CONFLICT_NUMBER,
            )
        self.assertEqual(os.path.getsize(final), OLD_RESULT_BYTES)
        self.assertTrue(os.path.exists(part))
        self.assertEqual(os.path.getsize(source), SOURCE_BYTES)


class TestArchiveUntouched(_PlacementCase):
    """원본 보관 폴더와 원본은 같은 이름 처리 값과 무관하게 덮어쓰지 않음"""

    def test_overwrite_value_does_not_replace_archived_original(self) -> None:
        source = self._write("clip.mp4", SOURCE_BYTES)
        archived = self._write(os.path.join("_원본보관", "clip.mp4"), OLD_RESULT_BYTES)
        part = self._write("clip.mp4.part", RESULT_BYTES)

        with self.assertRaises(FileExistsError):
            self._place(
                source=source,
                part=part,
                final=source,
                policy=RESULT_POLICY_ARCHIVE,
                name_conflict=NAME_CONFLICT_OVERWRITE,
            )
        self.assertEqual(os.path.getsize(archived), OLD_RESULT_BYTES)
        self.assertEqual(os.path.getsize(source), SOURCE_BYTES)
        self.assertTrue(os.path.exists(part))

    def test_overwrite_value_cannot_replace_an_existing_result_in_replace_policy(self) -> None:
        """원본 교체에서 결과 경로에 이미 파일이 있으면 덮어쓰지 않고 원본도 그대로 둠"""
        source = self._write("clip.mp4", SOURCE_BYTES)
        final = self._write("clip.mkv", OLD_RESULT_BYTES)
        part = self._write("clip.mkv.part", RESULT_BYTES)

        with self.assertRaises(FileExistsError):
            self._place(
                source=source,
                part=part,
                final=final,
                policy=RESULT_POLICY_REPLACE,
                name_conflict=NAME_CONFLICT_OVERWRITE,
            )
        self.assertEqual(os.path.getsize(source), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(final), OLD_RESULT_BYTES)


class TestCaseInsensitiveSourceMatch(_PlacementCase):
    """대소문자만 다른 결과 경로를 원본과 같은 파일로 보고 원본 교체로 처리(P3-A-D2)"""

    def _fake_case_insensitive_fs(self, files: dict[str, int]) -> dict[str, list[tuple[str, str]]]:
        """대소문자 무시 파일 시스템을 흉내 내는 os 함수 묶음과 호출 기록"""
        entries = {os.path.normcase(path).lower(): (path, size) for path, size in files.items()}
        calls: dict[str, list[tuple[str, str]]] = {"rename": [], "replace": [], "remove": []}

        def exists(path: str) -> bool:
            return path.lower() in entries

        def rename(src: str, dst: str) -> None:
            calls["rename"].append((src, dst))
            entries[dst.lower()] = entries.pop(src.lower())

        def replace(src: str, dst: str) -> None:
            calls["replace"].append((src, dst))
            entries[dst.lower()] = entries.pop(src.lower())

        def remove(path: str) -> None:
            calls["remove"].append((path, ""))
            entries.pop(path.lower(), None)

        patches = (
            mock.patch("os.path.exists", side_effect=exists),
            mock.patch("os.path.normcase", str.lower),
            mock.patch("src.service.encode.encode_placement.os.rename", side_effect=rename),
            mock.patch("src.service.encode.encode_placement.os.replace", side_effect=replace),
            mock.patch("src.service.encode.encode_placement.os.remove", side_effect=remove),
            mock.patch("src.service.encode.encode_placement.os.makedirs"),
            mock.patch("src.service.encode.encode_placement.os.utime"),
        )
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self._entries = entries
        return calls

    def test_uppercase_extension_source_is_replaced_in_place(self) -> None:
        """`clip.MP4` 원본도 대소문자만 다른 결과 경로면 덮어쓰기 대상으로 보고 원본을 지우지 않음"""
        source = os.path.join(self.root, "clip.MP4")
        final = os.path.join(self.root, "clip.mp4")
        part = final + ".part"
        calls = self._fake_case_insensitive_fs({source: SOURCE_BYTES, part: RESULT_BYTES})

        self._place(source=source, part=part, final=final, policy=RESULT_POLICY_REPLACE,
                    name_conflict=NAME_CONFLICT_OVERWRITE)

        self.assertEqual(calls["replace"], [(part, final)])
        self.assertEqual(calls["rename"], [])
        self.assertEqual(calls["remove"], [])
        self.assertEqual(self._entries[final.lower()][1], RESULT_BYTES)

    def test_different_extension_source_is_removed_after_placing(self) -> None:
        """확장자가 실제로 다르면 결과를 배치한 뒤 원본을 지움(같은 파일로 오인하지 않음)"""
        source = os.path.join(self.root, "clip.mkv")
        final = os.path.join(self.root, "clip.mp4")
        part = final + ".part"
        calls = self._fake_case_insensitive_fs({source: SOURCE_BYTES, part: RESULT_BYTES})

        self._place(source=source, part=part, final=final, policy=RESULT_POLICY_REPLACE,
                    name_conflict=NAME_CONFLICT_OVERWRITE)

        self.assertEqual(calls["rename"], [(part, final)])
        self.assertEqual(calls["replace"], [])
        self.assertEqual(calls["remove"], [(source, "")])


class TestMissingPartRetry(_PlacementCase):
    """임시 파일이 사라진 재시도는 최종 경로의 파일을 결과로 확인할 때만 마무리(원본 보존)"""

    def test_different_extension_replace_without_part_or_final_keeps_source(self) -> None:
        """확장자가 다른 교체에서 임시 파일과 결과가 모두 없으면 원본을 지우지 않고 실패"""
        source = self._write("clip.mkv", SOURCE_BYTES)
        final = os.path.join(self.root, "clip.mp4")
        before = os.stat(source).st_mtime_ns

        with self.assertRaises(OSError):
            self._place(
                source=source,
                part=final + ".part",
                final=final,
                policy=RESULT_POLICY_REPLACE,
                name_conflict=NAME_CONFLICT_OVERWRITE,
                expected_size=RESULT_BYTES,
            )

        self.assertEqual(os.path.getsize(source), SOURCE_BYTES)
        self.assertEqual(os.stat(source).st_mtime_ns, before)
        self.assertFalse(os.path.exists(final))

    def test_same_extension_replace_without_part_keeps_source(self) -> None:
        """같은 확장자 교체에서 임시 파일이 없고 원본이 그대로면 결과로 보지 않고 실패"""
        source = self._write("clip.mp4", SOURCE_BYTES)
        before = os.stat(source).st_mtime_ns

        with self.assertRaises(OSError):
            self._place(
                source=source,
                part=source + ".part",
                final=source,
                policy=RESULT_POLICY_REPLACE,
                name_conflict=NAME_CONFLICT_OVERWRITE,
                expected_size=RESULT_BYTES,
            )

        self.assertEqual(os.path.getsize(source), SOURCE_BYTES)
        self.assertEqual(os.stat(source).st_mtime_ns, before)

    def test_unknown_expected_size_is_not_verified(self) -> None:
        """배치 전에 잰 크기가 없는 예전 기록은 최종 파일이 있어도 결과로 보지 않음"""
        source = self._write("clip.mkv", SOURCE_BYTES)
        final = self._write("clip.mp4", RESULT_BYTES)

        with self.assertRaises(OSError):
            self._place(
                source=source,
                part=final + ".part",
                final=final,
                policy=RESULT_POLICY_REPLACE,
                name_conflict=NAME_CONFLICT_OVERWRITE,
            )

        self.assertEqual(os.path.getsize(source), SOURCE_BYTES)

    def test_unrelated_final_with_other_size_keeps_source(self) -> None:
        """최종 경로의 파일 크기가 배치 전 결과 크기와 다르면 남의 파일로 보고 실패"""
        source = self._write("clip.mkv", SOURCE_BYTES)
        final = self._write("clip.mp4", OLD_RESULT_BYTES)

        with self.assertRaises(OSError):
            self._place(
                source=source,
                part=final + ".part",
                final=final,
                policy=RESULT_POLICY_REPLACE,
                name_conflict=NAME_CONFLICT_OVERWRITE,
                expected_size=RESULT_BYTES,
            )

        self.assertEqual(os.path.getsize(source), SOURCE_BYTES)
        self.assertEqual(os.path.getsize(final), OLD_RESULT_BYTES)

    def test_retry_removes_source_after_part_was_already_moved(self) -> None:
        """임시 파일을 옮긴 뒤 원본 삭제가 실패한 재시도는 원본을 지우고 수정 시각을 맞춤"""
        source = self._write("clip.mkv", SOURCE_BYTES)
        final = self._write("clip.mp4", RESULT_BYTES)

        self._place(
            source=source,
            part=final + ".part",
            final=final,
            policy=RESULT_POLICY_REPLACE,
            name_conflict=NAME_CONFLICT_OVERWRITE,
            expected_size=RESULT_BYTES,
        )

        self.assertFalse(os.path.exists(source))
        self.assertEqual(os.path.getsize(final), RESULT_BYTES)
        self.assertEqual(os.stat(final).st_mtime_ns, MTIME_NS)

    def test_retry_after_utime_failure_finishes_same_extension_replace(self) -> None:
        """같은 확장자 교체에서 수정 시각 설정만 실패한 재시도는 원본을 지우지 않고 완료"""
        source = self._write("clip.mp4", RESULT_BYTES)

        with mock.patch(
            "src.service.encode.encode_placement.os.utime", side_effect=PermissionError("공유 위반")
        ), self.assertRaises(OSError):
            self._place(
                source=source,
                part=source + ".part",
                final=source,
                policy=RESULT_POLICY_REPLACE,
                name_conflict=NAME_CONFLICT_OVERWRITE,
                expected_size=RESULT_BYTES,
            )
        self.assertEqual(os.path.getsize(source), RESULT_BYTES)

        self._place(
            source=source,
            part=source + ".part",
            final=source,
            policy=RESULT_POLICY_REPLACE,
            name_conflict=NAME_CONFLICT_OVERWRITE,
            expected_size=RESULT_BYTES,
        )
        self.assertEqual(os.path.getsize(source), RESULT_BYTES)
        self.assertEqual(os.stat(source).st_mtime_ns, MTIME_NS)


if __name__ == "__main__":
    unittest.main(verbosity=2)


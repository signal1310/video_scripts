"""인코딩 경로 계산: 보관 폴더, 별도 출력 폴더의 상대 경로, 같은 이름 처리, 임시 파일, 제외 폴더"""

import os
import tempfile
import unittest
from datetime import datetime
from unittest import mock

from src.core.analysis.file_manager import get_video_filenames
from src.core.config import (
    NAME_CONFLICT_NUMBER,
    NAME_CONFLICT_OVERWRITE,
    NAME_CONFLICT_SKIP,
    RESULT_POLICY_ARCHIVE,
    RESULT_POLICY_REPLACE,
    RESULT_POLICY_SEPARATE,
    ExecutionConfig,
)
from src.core.encode.encode_paths import (
    archive_path_of,
    batch_subdir_for,
    choose_free_path,
    excluded_folder_names,
    in_place_output_path,
    numbered_candidate,
    part_path_of,
    path_key,
    resolve_output_path,
    separate_output_path,
    unique_batch_subdir,
)

_ROOT = os.path.join("work", "root")


class TestResultPaths(unittest.TestCase):
    """결과 경로와 보관 경로는 원본 폴더 기준으로 계산"""

    def test_in_place_output_changes_only_the_extension(self) -> None:
        source = os.path.join(_ROOT, "sub", "clip.avi")
        self.assertEqual(in_place_output_path(source, "mp4"), os.path.join(_ROOT, "sub", "clip.mp4"))
        self.assertEqual(in_place_output_path(source, "mkv"), os.path.join(_ROOT, "sub", "clip.mkv"))

    def test_archive_path_sits_under_archive_folder_of_the_source_directory(self) -> None:
        source = os.path.join(_ROOT, "sub", "clip.mp4")
        self.assertEqual(
            archive_path_of(source, "_원본보관"),
            os.path.join(_ROOT, "sub", "_원본보관", "clip.mp4"),
        )

    def test_separate_output_keeps_relative_folder_layout(self) -> None:
        """작업 폴더 기준 하위 폴더 계층을 출력 폴더 아래에 그대로 재현"""
        source = os.path.join(_ROOT, "a", "b", "clip.avi")
        self.assertEqual(
            separate_output_path(source, _ROOT, "_인코딩결과", "mp4"),
            os.path.join(_ROOT, "_인코딩결과", "a", "b", "clip.mp4"),
        )

    def test_separate_output_for_root_level_file(self) -> None:
        source = os.path.join(_ROOT, "clip.mkv")
        self.assertEqual(
            separate_output_path(source, _ROOT, "_인코딩결과", "mkv"),
            os.path.join(_ROOT, "_인코딩결과", "clip.mkv"),
        )

    def test_part_file_is_named_after_the_final_path(self) -> None:
        self.assertEqual(part_path_of(os.path.join(_ROOT, "clip.mp4")), os.path.join(_ROOT, "clip.mp4.part"))


class TestNameConflict(unittest.TestCase):
    """같은 이름 처리: 건너뜀은 충돌 시 None, 번호 정책은 비어 있는 첫 번호 사용"""

    def test_free_candidate_is_used_as_is(self) -> None:
        candidate = os.path.join(_ROOT, "clip.mp4")
        self.assertEqual(choose_free_path(candidate, NAME_CONFLICT_SKIP, lambda _p: False), candidate)

    def test_skip_policy_returns_none_on_conflict(self) -> None:
        candidate = os.path.join(_ROOT, "clip.mp4")
        self.assertIsNone(choose_free_path(candidate, NAME_CONFLICT_SKIP, lambda _p: True))

    def test_number_policy_takes_first_free_number(self) -> None:
        taken = {os.path.join(_ROOT, "clip.mp4"), os.path.join(_ROOT, "clip (1).mp4")}
        candidate = os.path.join(_ROOT, "clip.mp4")
        self.assertEqual(
            choose_free_path(candidate, NAME_CONFLICT_NUMBER, lambda p: p in taken),
            os.path.join(_ROOT, "clip (2).mp4"),
        )

    def test_numbered_candidate_keeps_stem_and_extension(self) -> None:
        self.assertEqual(numbered_candidate(os.path.join(_ROOT, "영상 a.mp4"), 3), os.path.join(_ROOT, "영상 a (3).mp4"))

    def test_unknown_policy_never_overwrites(self) -> None:
        self.assertIsNone(choose_free_path(os.path.join(_ROOT, "clip.mp4"), "overwrite", lambda _p: True))


class TestBatchDefinedOutput(unittest.TestCase):
    """별도 폴더에 저장에서 배치 하위 폴더와 덮어쓰기의 경로 계산"""

    def _resolve(
        self,
        *,
        name_conflict: str,
        taken: tuple[str, ...] = (),
        policy: str = RESULT_POLICY_SEPARATE,
        batch_dirname: str = "",
    ) -> str | None:
        taken_set = set(taken)
        return resolve_output_path(
            source_path=os.path.join(_ROOT, "clip.mp4"),
            root_dir=_ROOT,
            output_dirname="_인코딩결과",
            container="mp4",
            name_conflict=name_conflict,
            result_policy=policy,
            batch_dirname=batch_dirname,
            exists=lambda path: path in taken_set,
        )

    def test_batch_subdir_name_uses_start_time_codec_and_baseline_quality(self) -> None:
        """배치 하위 폴더 이름이 시작 시각, 코덱 계열, 화질 기준값으로 정해지고 금지 문자를 쓰지 않음"""
        started = datetime(2026, 12, 11, 14, 30)
        names = (
            batch_subdir_for("hevc_nvenc", 22.0, started),
            batch_subdir_for("libx264", 23.0, started),
            batch_subdir_for("hevc_nvenc", 22.5, started),
            batch_subdir_for("libx265", 19.75, started),
            batch_subdir_for("av1_nvenc", 30.0, started),
        )
        self.assertEqual(names[0], "2026-12-11_1430_hevc_cq22")
        self.assertEqual(names[1], "2026-12-11_1430_h264_crf23")
        self.assertEqual(names[2], "2026-12-11_1430_hevc_cq22p5")
        for name in names:
            with self.subTest(name=name):
                for forbidden in ('<', '>', ':', '"', '/', '\\', '|', '?', '*', ' ', '.'):
                    self.assertNotIn(forbidden, name)

    def test_batch_subdir_pins_fixed_start_time_encoder_and_default_quality_token(self) -> None:
        """고정 시작 시각과 품질 옵션이 없는 인코더에서 기본 이름이 시각, 계열, cq 표식 순서로 고정되는지 검증"""
        started = datetime(2026, 12, 11, 9, 5)
        self.assertEqual(batch_subdir_for("hevc_amf", 22.5, started), "2026-12-11_0905_hevc_cq22p5")

    def test_existing_batch_folder_under_any_root_gets_a_number(self) -> None:
        """작업 폴더 어느 쪽 출력 폴더에든 같은 이름의 폴더가 있으면 _2, _3을 붙임"""
        taken = {os.path.join("other", "_인코딩결과", "2026-12-11_1430_hevc_cq22")}
        name = unique_batch_subdir(
            "2026-12-11_1430_hevc_cq22", "_인코딩결과", ("work", "other"), lambda path: path in taken
        )
        self.assertEqual(name, "2026-12-11_1430_hevc_cq22_2")
        taken.add(os.path.join("work", "_인코딩결과", "2026-12-11_1430_hevc_cq22_2"))
        self.assertEqual(
            unique_batch_subdir(
                "2026-12-11_1430_hevc_cq22", "_인코딩결과", ("work", "other"), lambda path: path in taken
            ),
            "2026-12-11_1430_hevc_cq22_3",
        )

    def test_batch_subdir_inserts_one_folder_under_output_root(self) -> None:
        """출력 폴더 바로 아래에 배치 하위 폴더 한 단계가 들어감"""
        path = self._resolve(name_conflict=NAME_CONFLICT_NUMBER, batch_dirname="2026-12-11_1430_h264_crf23")
        self.assertEqual(
            path,
            os.path.join(_ROOT, "_인코딩결과", "2026-12-11_1430_h264_crf23", "clip.mp4"),
        )

    def test_batch_subdir_keeps_relative_layout_below_it(self) -> None:
        """배치 하위 폴더 아래에 원본의 하위 폴더 구조를 유지함"""
        source = os.path.join(_ROOT, "a", "b", "clip.mkv")
        self.assertEqual(
            separate_output_path(source, _ROOT, "_인코딩결과", "mkv", batch_dirname="2026-12-11_1430_hevc_cq22"),
            os.path.join(_ROOT, "_인코딩결과", "2026-12-11_1430_hevc_cq22", "a", "b", "clip.mkv"),
        )

    def test_number_policy_numbers_inside_the_batch_folder(self) -> None:
        """배치 하위 폴더 안에 같은 이름이 있으면 번호를 붙이고 기존 파일은 그대로 둠"""
        existing = os.path.join(_ROOT, "_인코딩결과", "2026-12-11_1430_hevc_cq22", "clip.mp4")
        path = self._resolve(
            name_conflict=NAME_CONFLICT_NUMBER,
            taken=(existing,),
            batch_dirname="2026-12-11_1430_hevc_cq22",
        )
        self.assertEqual(
            path,
            os.path.join(_ROOT, "_인코딩결과", "2026-12-11_1430_hevc_cq22", "clip (1).mp4"),
        )

    def test_skip_policy_skips_a_name_inside_the_batch_folder(self) -> None:
        """배치 하위 폴더 안에서도 건너뜀은 같은 이름이 있으면 쓸 수 있는 경로가 없음"""
        existing = os.path.join(_ROOT, "_인코딩결과", "2026-12-11_1430_hevc_cq22", "clip.mp4")
        self.assertIsNone(
            self._resolve(
                name_conflict=NAME_CONFLICT_SKIP,
                taken=(existing,),
                batch_dirname="2026-12-11_1430_hevc_cq22",
            )
        )

    def test_overwrite_keeps_the_target_path_even_when_it_exists(self) -> None:
        """덮어쓰기는 기존 결과 파일이 있어도 그 대상 경로를 돌려줌(교체는 배치 단계가 함)"""
        existing = os.path.join(_ROOT, "_인코딩결과", "clip.mp4")
        path = self._resolve(name_conflict=NAME_CONFLICT_OVERWRITE, taken=(existing,))
        self.assertEqual(path, existing)

    def test_overwrite_falls_back_to_number_for_a_path_already_taken_this_batch(self) -> None:
        """이번 배치가 이미 고른 결과 경로는 덮어쓰지 않고 번호를 붙여 다른 항목 결과를 지키기"""
        existing = os.path.join(_ROOT, "_인코딩결과", "clip.mp4")
        path = resolve_output_path(
            source_path=os.path.join(_ROOT, "clip.avi"),
            root_dir=_ROOT,
            output_dirname="_인코딩결과",
            container="mp4",
            name_conflict=NAME_CONFLICT_OVERWRITE,
            result_policy=RESULT_POLICY_SEPARATE,
            exists=lambda candidate: candidate == existing,
            reserved=(path_key(existing),),
        )
        self.assertEqual(path, os.path.join(_ROOT, "_인코딩결과", "clip (1).mp4"))

    def test_overwrite_falls_back_to_number_for_other_policies(self) -> None:
        """별도 폴더가 아닌 결과 처리 방식에서는 덮어쓰기를 무시하고 번호 규칙으로 동작"""
        existing = os.path.join(_ROOT, "clip.mp4")
        path = resolve_output_path(
            source_path=os.path.join(_ROOT, "clip.avi"),
            root_dir=_ROOT,
            output_dirname="_인코딩결과",
            container="mp4",
            name_conflict=NAME_CONFLICT_OVERWRITE,
            result_policy=RESULT_POLICY_ARCHIVE,
            exists=lambda candidate: candidate == existing,
        )
        self.assertEqual(path, os.path.join(_ROOT, "clip (1).mp4"))

    def test_other_policies_ignore_the_batch_folder_name(self) -> None:
        """별도 폴더가 아니면 배치 하위 폴더 이름이 있어도 원본 옆에 결과를 둠"""
        path = self._resolve(
            name_conflict=NAME_CONFLICT_NUMBER,
            policy=RESULT_POLICY_ARCHIVE,
            batch_dirname="2026-12-11_1430_hevc_cq22",
        )
        self.assertEqual(path, os.path.join(_ROOT, "clip.mp4"))


class TestCaseInsensitiveSourceMatch(unittest.TestCase):
    """대문자 확장자 원본도 같은 파일로 보고 결과 경로를 건너뛰지 않음(P3-A-D2)"""

    def test_uppercase_extension_source_keeps_the_in_place_candidate(self) -> None:
        """`clip.MP4` 원본이면 `clip.mp4` 결과가 같은 파일이므로 이름 충돌로 건너뛰지 않음"""
        source = os.path.join(_ROOT, "clip.MP4")
        existing = {source.lower()}
        with mock.patch("os.path.normcase", str.lower):
            path = resolve_output_path(
                source_path=source,
                root_dir=_ROOT,
                output_dirname="_인코딩결과",
                container="mp4",
                name_conflict=NAME_CONFLICT_SKIP,
                result_policy=RESULT_POLICY_REPLACE,
                exists=lambda candidate: candidate.lower() in existing,
            )
        self.assertEqual(path, os.path.join(_ROOT, "clip.mp4"))


class TestScanSkipsEncodeFolders(unittest.TestCase):
    """재귀 스캔이 보관 폴더와 출력 폴더의 영상을 대상으로 다시 잡지 않음(재처리 방지)"""

    def _tree(self, root: str, relatives: tuple[str, ...]) -> list[str]:
        for relative in relatives:
            path = os.path.join(root, relative)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(b"v")
        return get_video_filenames(
            root, recursive=True, excluded_dirnames=excluded_folder_names(ExecutionConfig())
        )

    def test_recursive_scan_ignores_archive_and_output_folders(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            names = self._tree(
                root,
                ("clip.mp4", os.path.join("_원본보관", "old.mp4"), os.path.join("_인코딩결과", "new.mkv")),
            )
        self.assertEqual(names, ["clip.mp4"])

    def test_recursive_scan_ignores_previous_default_output_folder(self) -> None:
        """기본값을 쓰던 작업에 남은 예전 기본 출력 폴더의 결과도 다시 잡지 않음"""
        with tempfile.TemporaryDirectory() as root:
            names = self._tree(
                root,
                (
                    "clip.mp4",
                    os.path.join("_인코딩결과", "new.mkv"),
                    os.path.join("_재인코딩결과", "sub", "old.mkv"),
                ),
            )
        self.assertEqual(names, ["clip.mp4"])


class TestExcludedFolderNames(unittest.TestCase):
    """스캔 제외 목록은 보관 폴더, 출력 폴더, 예전 기본 출력 폴더 이름(빈 이름과 중복은 제외)"""

    def test_both_folder_names_are_excluded(self) -> None:
        execution = ExecutionConfig()
        self.assertEqual(
            excluded_folder_names(execution), ("_원본보관", "_인코딩결과", "_재인코딩결과")
        )

    def test_blank_names_are_not_excluded(self) -> None:
        execution = ExecutionConfig(archive_dirname=" ", output_dirname="out")
        self.assertEqual(excluded_folder_names(execution), ("out", "_재인코딩결과"))

    def test_previous_default_saved_as_current_output_is_not_duplicated(self) -> None:
        execution = ExecutionConfig(output_dirname="_재인코딩결과")
        self.assertEqual(excluded_folder_names(execution), ("_원본보관", "_재인코딩결과"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

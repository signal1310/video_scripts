"""4.1절 표본 배정과 `--clips` 요청 해석 검증: 이름 경계, 중복, 배정 충돌"""

import tempfile
import unittest
from pathlib import Path

from scripts.frame_analysis_common import Env
from scripts.policy_alloc import (
    TUNE_CLIPS,
    allocation_names,
    clip_selection,
    select_clips,
    summary_selection,
    tune_allocation,
)


def make_env(directory: Path) -> Env:
    """클립 폴더만 가리키는 측정 환경"""
    return Env(clips_dir=directory, out_dir=directory, ffmpeg="ffmpeg", ffprobe="ffprobe")


class SelectionTests(unittest.TestCase):
    """4.1절 배정 표본은 이름 경계를 지키고 `--clips`는 접두사로 고르는지"""

    def _clips(self, directory: Path) -> None:
        for name in ("video1_4k24.mp4", "video10_phone.mp4", "video11.mp4", "video12.mp4", "video15.mp4"):
            (directory / name).write_bytes(b"0" * 4)

    def test_assignment_does_not_match_longer_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self._clips(directory)
            env = make_env(directory)
            selected = select_clips(env, ("video1",), exact=True)
            self.assertEqual([path.name for path in selected], ["video1_4k24.mp4"])

    def test_tune_and_holdout_sets_are_disjoint_and_skip_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self._clips(directory)
            env = make_env(directory)
            tune = [path.name for path in clip_selection(env, "tune", ())]
            holdout = [path.name for path in clip_selection(env, "holdout", ())]
            self.assertEqual(tune, ["video10_phone.mp4", "video1_4k24.mp4"])
            self.assertEqual(holdout, ["video11.mp4", "video15.mp4"])
            self.assertNotIn("video12.mp4", tune + holdout)

    def test_user_clips_keep_prefix_matching(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self._clips(directory)
            env = make_env(directory)
            selected = [path.name for path in clip_selection(env, "tune", ("video1",))]
            expected = ["video10_phone.mp4", "video11.mp4", "video12.mp4", "video15.mp4", "video1_4k24.mp4"]
            self.assertEqual(selected, expected)


class AllocationTests(unittest.TestCase):
    """커버리지 분모가 4.1절 배정 id와 `--clips` 요청을 따르는지"""

    def test_default_allocation_is_full_tune_set(self) -> None:
        self.assertEqual(tune_allocation(()), len(TUNE_CLIPS))

    def test_assigned_id_counts_missing_files(self) -> None:
        self.assertEqual(tune_allocation(("video7",)), 1)
        self.assertEqual(tune_allocation(("video7", "video9")), 2)
        # - 표본 id 단위이므로 video1은 video1 하나만 셈(video10, video11, video13 등은 아님)
        self.assertEqual(tune_allocation(("video1",)), 1)
        self.assertEqual(tune_allocation(("video1_4k24",)), 1)

    def test_duplicate_ids_count_once(self) -> None:
        self.assertEqual(tune_allocation(("video7", "video7")), 1)
        self.assertEqual(allocation_names("tune", ("video7", "video7")), ("video7",))

    def test_unassigned_prefix_counts_as_one_clip(self) -> None:
        self.assertEqual(tune_allocation(("custom_clip",)), 1)

    def test_prefix_collision_selects_only_exact_sample_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            for name in ("video1.mp4", "video10.mp4", "video11.mp4", "video13.mp4"):
                (directory / name).write_bytes(b"0" * 4)
            selected, allocated = summary_selection(make_env(directory), ("video1",))
            self.assertEqual([path.name for path in selected], ["video1.mp4"])
            self.assertEqual(allocated, 1)

    def test_holdout_id_in_tune_summary_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            allocation_names("tune", ("video11",))

    def test_clip_prefix_request_maps_to_the_allocated_sample(self) -> None:
        # - 파일 이름 접두사(`video1_4k24`)를 줘도 배정 id `video1` 하나로 해석
        self.assertEqual(allocation_names("tune", ("video1_4k24",)), ("video1",))
        self.assertEqual(tune_allocation(("video1_4k24",)), 1)

    def test_holdout_request_for_holdout_set_is_allowed(self) -> None:
        self.assertEqual(allocation_names("holdout", ("video11",)), ("video11",))


if __name__ == "__main__":
    unittest.main()

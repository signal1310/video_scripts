"""표본 탐색 도구의 읽기 전용 보호, 해시, 선택, 복사 동작을 임시 폴더로 검증"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from typing import Any

from scripts import scout_samples as scout


class ReadOnlyGuardTests(unittest.TestCase):
    """보호 폴더 안의 쓰기 계열 동작만 막고 읽기와 폴더 밖 쓰기는 허용"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(scout.deactivate_read_only_guard)
        base = Path(self._tmp.name)
        self.root = base / "protected"
        self.outside = base / "outside"
        self.root.mkdir()
        self.outside.mkdir()
        self.target = self.root / "a.mp4"
        self.target.write_bytes(b"data")
        scout.activate_read_only_guard(self.root, sys.executable)

    def test_reads_and_listing_are_allowed(self) -> None:
        self.assertEqual(self.target.read_bytes(), b"data")
        self.assertEqual([entry.name for entry in os.scandir(self.root)], ["a.mp4"])
        self.assertEqual(self.target.stat().st_size, 4)

    def test_writes_under_the_protected_root_are_blocked(self) -> None:
        sibling = self.root / "b.mp4"
        attempts = {
            "overwrite": lambda: self.target.write_bytes(b"x"),
            "append": lambda: open(self.target, "ab").close(),
            "create": lambda: sibling.write_bytes(b"x"),
            "remove": lambda: self.target.unlink(),
            "rename": lambda: self.target.rename(sibling),
            "replace_into": lambda: os.replace(self.outside / "none", self.target),
            "mkdir": lambda: (self.root / "d").mkdir(),
            "utime": lambda: os.utime(self.target, (0, 0)),
            "chmod": lambda: os.chmod(self.target, 0o666),
            "copy_into": lambda: shutil.copyfile(self.outside / "none", sibling),
            "rmtree": lambda: shutil.rmtree(self.root),
        }
        for name, attempt in attempts.items():
            with self.subTest(name), self.assertRaises(scout.ReadOnlyViolation):
                attempt()
        self.assertEqual(self.target.read_bytes(), b"data")
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["a.mp4"])

    def test_writes_outside_the_protected_root_are_allowed(self) -> None:
        copied = self.outside / "copy.mp4"
        shutil.copyfile(self.target, copied)
        copied.unlink()
        (self.outside / "note.txt").write_text("ok", encoding="utf-8")
        self.assertTrue((self.outside / "note.txt").exists())

    def test_only_the_allowed_executable_may_start(self) -> None:
        subprocess.run([sys.executable, "-c", "pass"], check=True)
        other = shutil.which("cmd") or shutil.which("sh") or "unknown"
        with self.assertRaises(scout.ReadOnlyViolation):
            subprocess.run([other, "-c", "exit"], check=False)
        with self.assertRaises(scout.ReadOnlyViolation):
            os.system("exit")  # pyright: ignore[reportDeprecated]

    def test_output_inside_the_root_is_refused(self) -> None:
        with self.assertRaises(SystemExit):
            scout.ensure_output_outside_root(self.root, self.root / "out")
        with self.assertRaises(SystemExit):
            scout.ensure_output_outside_root(self.root, self.root)
        scout.ensure_output_outside_root(self.root, self.outside)


class HashAndSelectionTests(unittest.TestCase):
    """해시 안정성과 표본 선택"""

    def test_hash_is_sixteen_hex_and_stable(self) -> None:
        digest = scout.relative_hash("a/b/c.mp4")
        self.assertEqual(len(digest), scout.HASH_LENGTH)
        self.assertEqual(digest, scout.relative_hash("a/b/c.mp4"))
        self.assertNotEqual(digest, scout.relative_hash("a/b/d.mp4"))
        int(digest, 16)

    def test_select_unions_tags_and_hashes_and_reports_unknown(self) -> None:
        records: list[dict[str, Any]] = [
            {"hash": f"h{i}", "size_bytes": (i + 1) * 100, "tags": ["vfr"] if i < 4 else ["hdr_hlg"]} for i in range(6)
        ]
        chosen, missing = scout.select_records(records, ["vfr"], 2, ["h5", "h5", "zzz"], 0)
        self.assertEqual([record["hash"] for record in chosen], ["h0", "h3", "h5"])
        self.assertEqual(missing, ["zzz"])
        limited, _ = scout.select_records(records, ["vfr"], 4, [], 250)
        self.assertEqual([record["hash"] for record in limited], ["h0", "h1"])

    def test_classify_marks_vr_lookalike_without_metadata(self) -> None:
        attrs: dict[str, Any] = {
            "width": 5120, "height": 2560, "vr_side_data": False, "bit_depth": 10, "vfr": False, "audio": 1,
            "subtitle": 0, "attachment": 0, "chapters": 0, "cover": False, "bpp": 0.01, "codec": "hevc",
            "container": "mov", "ext": ".mp4", "duration_sec": 5400.0, "hdr": ["hlg"], "rotation": 90, "field_order": "tt", "fps": 29.97,
        }
        tags = scout.classify(attrs)
        for expected in ("container_mp4", "len_1_2h", "aspect_2to1_wide", "bit_depth_10", "quality_low_above_4k", "hdr_hlg", "rotated", "interlaced", "fps_30"):
            self.assertIn(expected, tags)
        self.assertNotIn("vr_metadata", tags)


class RetagTests(unittest.TestCase):
    """retag는 저장된 속성으로 꼬리표만 바꾸고 해시와 속성은 그대로 둔다"""

    def test_duration_labels_cover_every_range(self) -> None:
        cases = {0.0: "len_2min_under", 120.0: "len_2min_under", 121.0: "len_2_10min", 1800.0: "len_10_30min",
                 3600.0: "len_30_60min", 7200.0: "len_1_2h", 7200.1: "len_2h_over"}
        for seconds, label in cases.items():
            with self.subTest(seconds):
                self.assertEqual(scout.duration_label(seconds), label)

    def test_retag_rewrites_tags_and_skips_failed_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            out, root = base / "out", base / "src"
            out.mkdir()
            root.mkdir()
            (out / scout.META_NAME).write_text(json.dumps({"root": str(root)}), encoding="utf-8")
            good = {"hash": "h1", "ext": ".webm", "size_bytes": 1, "codec": "vp9", "container": "matroska", "width": 640,
                    "height": 360, "fps": 30.0, "vfr": False, "field_order": "progressive", "hdr": [], "rotation": 0,
                    "vr_side_data": False, "bit_depth": 8, "audio": 1, "subtitle": 0, "attachment": 0, "chapters": 0,
                    "cover": False, "duration_sec": 30.0, "bpp": 0.1, "tags": ["old"]}
            failed = {"hash": "h2", "ext": ".mp4", "size_bytes": 0, "tags": ["probe_failed"]}
            (out / scout.RECORDS_NAME).write_text("\n".join(json.dumps(row) for row in (good, failed)) + "\n", encoding="utf-8")
            args = scout.build_parser().parse_args(["retag", "--out", str(out)])
            self.assertEqual(int(args.func(args)), 0)
            rows = [json.loads(line) for line in (out / scout.RECORDS_NAME).read_text(encoding="utf-8").splitlines()]
            self.assertIn("container_webm", rows[0]["tags"])
            self.assertIn("len_2min_under", rows[0]["tags"])
            self.assertNotIn("old", rows[0]["tags"])
            self.assertEqual(rows[1]["tags"], ["probe_failed"])
            self.assertFalse((out / (scout.RECORDS_NAME + ".new")).exists())
            scout.deactivate_read_only_guard()


class MeasureTests(unittest.TestCase):
    """키프레임 간격 계산과 moov 위치 판정, 폴더 나누기 규칙"""

    def test_keyframe_gap_stats_reads_flags_and_ignores_non_keyframes(self) -> None:
        lines = ["0.0,K__", "1.0,___", "2.0,K__", "5.0,K__", "6.0,___", "x,K__", "9.0,K_"]
        self.assertEqual(scout.keyframe_gap_stats(lines), (4.0, 3.0))
        self.assertEqual(scout.keyframe_gap_stats(["0.0,K__", "1.0,___"]), (None, None))

    def test_moov_position_from_top_level_boxes(self) -> None:
        def box(kind: bytes, size: int) -> bytes:
            return size.to_bytes(4, "big") + kind + bytes(size - 8)

        with tempfile.TemporaryDirectory() as tmp:
            front, back, junk = Path(tmp) / "a.mp4", Path(tmp) / "b.mp4", Path(tmp) / "c.mp4"
            front.write_bytes(box(b"ftyp", 16) + box(b"moov", 24) + box(b"mdat", 32))
            back.write_bytes(box(b"ftyp", 16) + box(b"free", 12) + box(b"mdat", 32) + box(b"moov", 24))
            junk.write_bytes(b"short")
            self.assertIs(scout.mp4_moov_first(front), True)
            self.assertIs(scout.mp4_moov_first(back), False)
            self.assertIsNone(scout.mp4_moov_first(junk))

    def test_keyframe_tags_follow_the_policy_threshold(self) -> None:
        base: dict[str, Any] = {
            "width": 1280, "height": 720, "vr_side_data": False, "bit_depth": 8, "vfr": False, "audio": 1, "subtitle": 0,
            "attachment": 0, "chapters": 0, "cover": False, "bpp": 0.1, "codec": "h264", "container": "mov", "ext": ".mp4",
            "duration_sec": 10.0, "hdr": [], "rotation": 0, "field_order": "progressive", "fps": 30.0,
        }
        self.assertIn("kf_exceeded", scout.classify({**base, "kf_max_sec": 2.3, "moov_first": False}))
        ok = scout.classify({**base, "kf_max_sec": 2.2, "moov_first": True})
        self.assertIn("kf_ok", ok)
        self.assertIn("moov_first", ok)
        self.assertNotIn("kf_ok", scout.classify(base))

    def test_organize_groups_by_length_then_codec(self) -> None:
        self.assertEqual(scout.organize_group({"duration_sec": 3600.0, "codec": "h264"}), "long_over_2min")
        self.assertEqual(scout.organize_group({"duration_sec": 60.0, "codec": "hevc"}), "short_h264_hevc")
        self.assertEqual(scout.organize_group({"duration_sec": 60.0, "codec": "vc1"}), "short_other_codecs")
        nested = scout.organize_group({"duration_sec": 60.0, "codec": "hevc", "width": 1920, "height": 1080}, True)
        self.assertEqual(nested, "short_h264_hevc/hevc/1080p")
        self.assertEqual(scout.organize_group({"duration_sec": 600.0, "codec": "h264"}, True), "long_over_2min")


class MeasureTargetTests(unittest.TestCase):
    """measure는 해시 이름 복사본과 scan한 폴더를 모두 기록의 해시와 맞춘다"""

    def test_targets_match_hash_named_copies_and_relative_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            out, scanned, copies = base / "out", base / "scanned", base / "copies"
            for folder in (out, scanned / "sub", copies):
                folder.mkdir(parents=True)
            (scanned / "sub" / "a.mp4").write_bytes(b"x")
            digest_a = scout.relative_hash("sub/a.mp4")
            (copies / f"{digest_a}.mp4").write_bytes(b"y")
            (out / scout.META_NAME).write_text(json.dumps({"root": str(scanned)}), encoding="utf-8")
            row = {"hash": digest_a, "ext": ".mp4", "codec": "h264", "tags": [], "width": 64, "height": 64, "fps": 30.0,
                   "vfr": False, "vr_side_data": False, "bit_depth": 8, "audio": 0, "subtitle": 0, "attachment": 0,
                   "chapters": 0, "cover": False, "bpp": 0.0, "container": "mov", "duration_sec": 1.0, "hdr": [],
                   "rotation": 0, "field_order": "progressive"}
            (out / scout.RECORDS_NAME).write_text(json.dumps(row) + "\n", encoding="utf-8")
            self.addCleanup(scout.deactivate_read_only_guard)
            with unittest.mock.patch.object(scout, "measure_file", return_value={"kf_max_sec": 3.0, "kf_median_sec": 1.0, "moov_first": True}):
                for folder in (scanned, copies):
                    args = scout.build_parser().parse_args(["measure", "--out", str(out), "--dir", str(folder)])
                    self.assertEqual(int(args.func(args)), 0)
                    saved = json.loads((out / scout.RECORDS_NAME).read_text(encoding="utf-8"))
                    self.assertIn("kf_exceeded", saved["tags"])
                    saved.pop("kf_max_sec")
                    (out / scout.RECORDS_NAME).write_text(json.dumps(saved) + "\n", encoding="utf-8")
            scout.deactivate_read_only_guard()


class OrganizeTests(unittest.TestCase):
    """복사 폴더 안에서만 파일을 이동한다"""

    def test_moves_only_inside_the_copy_folder_under_the_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root, out = base / "src", base / "out"
            copies = root / "copies"
            copies.mkdir(parents=True)
            out.mkdir()
            (root / "original.mp4").write_bytes(b"orig")
            (copies / "aaaaaaaaaaaaaaaa.mp4").write_bytes(b"1")
            (copies / "bbbbbbbbbbbbbbbb.mp4").write_bytes(b"2")
            (copies / "stranger.mp4").write_bytes(b"3")
            (out / scout.META_NAME).write_text(json.dumps({"root": str(root)}), encoding="utf-8")
            rows = [
                {"hash": "aaaaaaaaaaaaaaaa", "ext": ".mp4", "duration_sec": 500.0, "codec": "h264", "tags": []},
                {"hash": "bbbbbbbbbbbbbbbb", "ext": ".mp4", "duration_sec": 5.0, "codec": "vp9", "tags": []},
            ]
            (out / scout.RECORDS_NAME).write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
            self.addCleanup(scout.deactivate_read_only_guard)
            parser = scout.build_parser()
            refused = parser.parse_args(["organize", "--out", str(out), "--dest", str(copies), "--execute"])
            with self.assertRaises(SystemExit):
                refused.func(refused)
            scout.deactivate_read_only_guard()
            args = parser.parse_args(["organize", "--out", str(out), "--dest", str(copies), "--allow-dest-under-root", "--execute"])
            self.assertEqual(int(args.func(args)), 0)
            self.assertTrue((copies / "long_over_2min" / "aaaaaaaaaaaaaaaa.mp4").exists())
            self.assertTrue((copies / "short_other_codecs" / "bbbbbbbbbbbbbbbb.mp4").exists())
            self.assertTrue((copies / "stranger.mp4").exists())
            self.assertEqual((root / "original.mp4").read_bytes(), b"orig")
            with self.assertRaises(scout.ReadOnlyViolation):
                (root / "new.mp4").write_bytes(b"x")
            scout.deactivate_read_only_guard()

    def test_nest_regroups_files_that_are_already_in_subfolders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root, out = base / "src", base / "out"
            flat = root / "copies" / "short_h264_hevc"
            flat.mkdir(parents=True)
            out.mkdir()
            (flat / "aaaaaaaaaaaaaaaa.mp4").write_bytes(b"1")
            (out / scout.META_NAME).write_text(json.dumps({"root": str(root)}), encoding="utf-8")
            row = {"hash": "aaaaaaaaaaaaaaaa", "ext": ".mp4", "duration_sec": 5.0, "codec": "h264", "width": 1280, "height": 720, "tags": []}
            (out / scout.RECORDS_NAME).write_text(json.dumps(row) + "\n", encoding="utf-8")
            self.addCleanup(scout.deactivate_read_only_guard)
            parser = scout.build_parser()
            argv = ["organize", "--out", str(out), "--dest", str(root / "copies"), "--allow-dest-under-root", "--nest-modern", "--execute"]
            args = parser.parse_args(argv)
            self.assertEqual(int(args.func(args)), 0)
            self.assertTrue((root / "copies" / "short_h264_hevc" / "h264" / "720p" / "aaaaaaaaaaaaaaaa.mp4").exists())
            scout.deactivate_read_only_guard()
            again = parser.parse_args(argv)
            self.assertEqual(int(again.func(again)), 0)
            self.assertTrue((root / "copies" / "short_h264_hevc" / "h264" / "720p" / "aaaaaaaaaaaaaaaa.mp4").exists())
            scout.deactivate_read_only_guard()


class PlaceTests(unittest.TestCase):
    """place는 원래 이름과 구조를 복사 폴더 안에만 만든다"""

    def _setup(self, base: Path) -> tuple[Path, Path, Path, Path]:
        root, out, src = base / "src", base / "out", base / "synth"
        copies = root / "copies"
        (src / "names").mkdir(parents=True)
        copies.mkdir(parents=True)
        out.mkdir()
        (src / "names" / "한글 이름.mp4").write_bytes(b"12345")
        (src / "top.mp4").write_bytes(b"1")
        (out / scout.META_NAME).write_text(json.dumps({"root": str(root)}), encoding="utf-8")
        return root, out, src, copies

    def test_places_names_and_structure_and_refuses_other_locations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, out, src, copies = self._setup(Path(tmp))
            self.addCleanup(scout.deactivate_read_only_guard)
            parser = scout.build_parser()
            base_args = ["place", "--out", str(out), "--src", str(src), "--within", str(copies)]
            for bad in (root / "elsewhere", root / "copies"):
                scout.deactivate_read_only_guard()
                refused = parser.parse_args([*base_args, "--dest", str(bad), "--execute"])
                if bad == root / "copies":
                    (copies / "x.bin").write_bytes(b"x")
                with self.assertRaises(SystemExit):
                    refused.func(refused)
                self.assertFalse((root / "elsewhere").exists())
            scout.deactivate_read_only_guard()
            (copies / "x.bin").unlink()
            plan = parser.parse_args([*base_args, "--dest", str(copies / "synthetic")])
            self.assertEqual(int(plan.func(plan)), 0)
            self.assertFalse((copies / "synthetic").exists())
            scout.deactivate_read_only_guard()
            run = parser.parse_args([*base_args, "--dest", str(copies / "synthetic"), "--execute"])
            self.assertEqual(int(run.func(run)), 0)
            self.assertEqual((copies / "synthetic" / "names" / "한글 이름.mp4").read_bytes(), b"12345")
            self.assertEqual((copies / "synthetic" / "top.mp4").read_bytes(), b"1")
            self.assertEqual(sorted(path.name for path in src.rglob("*") if path.is_file()), ["top.mp4", "한글 이름.mp4"])
            self.assertEqual(list(copies.rglob("*.part")), [])
            scout.deactivate_read_only_guard()

    def test_source_inside_the_root_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, out, _src, copies = self._setup(Path(tmp))
            self.addCleanup(scout.deactivate_read_only_guard)
            inside = root / "originals"
            inside.mkdir()
            args = scout.build_parser().parse_args(
                ["place", "--out", str(out), "--src", str(inside), "--within", str(copies), "--dest", str(copies / "s")]
            )
            with self.assertRaises(SystemExit):
                args.func(args)
            scout.deactivate_read_only_guard()


class CopyTests(unittest.TestCase):
    """복사는 원본을 읽기만 하고 해시 이름으로 덮어쓰기 없이 만든다"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(scout.deactivate_read_only_guard)
        base = Path(self._tmp.name)
        self.root = base / "src"
        self.out = base / "out"
        self.dest = base / "dest"
        (self.root / "sub").mkdir(parents=True)
        self.out.mkdir()
        self.rel = "sub/clip.mkv"
        (self.root / self.rel).write_bytes(b"0123456789")
        self.digest = scout.relative_hash(self.rel)
        (self.out / scout.META_NAME).write_text(json.dumps({"root": str(self.root)}), encoding="utf-8")
        (self.out / scout.MAP_NAME).write_text(json.dumps({"hash": self.digest, "rel": self.rel}) + "\n", encoding="utf-8")
        record = {"hash": self.digest, "ext": ".mkv", "size_bytes": 10, "tags": ["vfr"]}
        (self.out / scout.RECORDS_NAME).write_text(json.dumps(record) + "\n", encoding="utf-8")

    def _run(self, *extra: str) -> int:
        args = scout.build_parser().parse_args(["copy", "--out", str(self.out), "--dest", str(self.dest), *extra])
        return int(args.func(args))

    def test_dry_run_creates_nothing(self) -> None:
        self.assertEqual(self._run("--tag", "vfr"), 0)
        self.assertFalse(self.dest.exists())

    def test_execute_copies_under_the_hash_name_and_keeps_the_source(self) -> None:
        before = (self.root / self.rel).stat()
        self.assertEqual(self._run("--tag", "vfr", "--execute"), 0)
        copied = self.dest / f"{self.digest}.mkv"
        self.assertEqual(copied.read_bytes(), b"0123456789")
        self.assertEqual([path.name for path in self.dest.iterdir()], [copied.name])
        after = (self.root / self.rel).stat()
        self.assertEqual((before.st_size, before.st_mtime_ns), (after.st_size, after.st_mtime_ns))

    def test_existing_file_is_not_overwritten_and_changed_source_is_skipped(self) -> None:
        self.dest.mkdir()
        existing = self.dest / f"{self.digest}.mkv"
        existing.write_bytes(b"keep")
        self._run("--hash", self.digest, "--execute")
        self.assertEqual(existing.read_bytes(), b"keep")
        existing.unlink()
        scout.deactivate_read_only_guard()
        (self.root / self.rel).write_bytes(b"changed-size")
        self._run("--hash", self.digest, "--execute")
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_destination_inside_the_root_is_refused(self) -> None:
        self.dest = self.root / "inside"
        with self.assertRaises(SystemExit):
            self._run("--tag", "vfr", "--execute")
        self.assertFalse(self.dest.exists())

    def test_destination_under_the_root_needs_the_option_and_stays_one_new_folder(self) -> None:
        inside = self.root / "copies"
        with self.assertRaises(SystemExit):
            scout.check_copy_destination(self.root, inside, False)
        with self.assertRaises(SystemExit):
            scout.check_copy_destination(self.root, self.root / "a" / "b", True)
        with self.assertRaises(SystemExit):
            scout.check_copy_destination(self.root, self.root / "sub", True)
        scout.check_copy_destination(self.root, self.dest, False)

    def test_allowed_root_destination_writes_only_inside_that_folder(self) -> None:
        inside = self.root / "copies"
        scout.activate_read_only_guard(self.root)
        scout.check_copy_destination(self.root, inside, True)
        inside.mkdir()
        (inside / "ok.bin").write_bytes(b"x")
        with self.assertRaises(scout.ReadOnlyViolation):
            (self.root / "other.bin").write_bytes(b"x")
        with self.assertRaises(scout.ReadOnlyViolation):
            (self.root / self.rel).unlink()
        self.assertTrue((self.root / self.rel).exists())

    def test_hash_file_reads_unique_hashes_in_order(self) -> None:
        path = self.out / "list.txt"
        path.write_text("a: 0123456789abcdef, fedcba9876543210\n0123456789abcdef x nothex\n", encoding="utf-8")
        self.assertEqual(scout.read_hash_file(path), ["0123456789abcdef", "fedcba9876543210"])

    def test_summary_and_resolve_refuse_an_output_inside_the_root(self) -> None:
        inside = self.root / "out"
        inside.mkdir()
        shutil.copy(self.out / scout.META_NAME, inside / scout.META_NAME)
        for command in ("summary", "resolve"):
            extra = [self.digest] if command == "resolve" else []
            args = scout.build_parser().parse_args([command, "--out", str(inside), *extra])
            with self.subTest(command), self.assertRaises(SystemExit):
                args.func(args)


if __name__ == "__main__":
    unittest.main()

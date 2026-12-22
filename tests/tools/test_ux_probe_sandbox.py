"""실화면 UX 탐색 샌드박스 가드와 합성 영상 명령 구성 단위 테스트"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

import PyQt6.QtCore as QtCore
from scripts.ux_probe_sandbox import (
    SYNTHETIC_VIDEO_SPECS,
    build_synthetic_video_command,
    create_synthetic_videos,
    install_probe_sandbox,
    is_allowed_write_path,
    validate_out_dir,
)

from src.gui.controllers import frame_cache_loader
from tests._repo_root import REPO_ROOT


class ProbeSandboxTests(unittest.TestCase):
    """출력 폴더 검증과 쓰기/SQLite/QSettings/winreg 차단 가드 검증"""

    def test_validate_out_dir_rejects_repository_paths_and_allows_outside(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            outside = os.path.join(tmp, "probe_out")
            resolved = validate_out_dir(outside, str(REPO_ROOT))
            self.assertTrue(os.path.isdir(resolved))
            self.assertEqual(os.path.normcase(resolved), os.path.normcase(outside))

        inside = str(REPO_ROOT / "probe_out_never_created")
        with self.assertRaises(ValueError):
            validate_out_dir(inside, str(REPO_ROOT))
        self.assertFalse(os.path.exists(inside))

    def test_guard_blocks_writes_sqlite_qsettings_and_winreg_outside_allowed_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp_root = os.path.join(tmp, "run_root")
            out_dir = os.path.join(tmp, "out_root")
            os.makedirs(temp_root)
            os.makedirs(out_dir)
            outside = os.path.join(tempfile.gettempdir(), "ux_probe_outside_probe_guard.tmp")
            outside_db = os.path.join(tempfile.gettempdir(), "ux_probe_outside_probe_guard.sqlite3")
            sandbox = install_probe_sandbox(
                temp_root,
                out_dir,
                str(REPO_ROOT),
                patch_paths=False,
            )
            try:
                with open(os.path.join(temp_root, "inside.txt"), "w", encoding="utf-8") as handle:
                    handle.write("ok")
                with open(os.path.join(out_dir, "capture.txt"), "w", encoding="utf-8") as handle:
                    handle.write("ok")
                with (
                    self.assertRaises(PermissionError) as raised,
                    open(outside, "w", encoding="utf-8") as handle,
                ):
                    handle.write("blocked")
                self.assertIn("UX PROBE SANDBOX", str(raised.exception))
                self.assertFalse(os.path.exists(outside))

                connection = sqlite3.connect(os.path.join(temp_root, "inside.sqlite3"))
                try:
                    connection.execute("CREATE TABLE t (a INTEGER)")
                finally:
                    connection.close()
                with self.assertRaises(PermissionError) as raised_db:
                    sqlite3.connect(outside_db)
                self.assertIn("UX PROBE SANDBOX", str(raised_db.exception))
                self.assertFalse(os.path.exists(outside_db))

                with self.assertRaises(PermissionError) as raised_qsettings:
                    QtCore.QSettings("ProbeOrg", "ProbeApp")
                self.assertIn("UX PROBE SANDBOX", str(raised_qsettings.exception))

                if sys.platform == "win32":
                    import winreg

                    with self.assertRaises(PermissionError) as raised_reg:
                        winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\__UxProbeBlocked__")
                    self.assertIn("UX PROBE SANDBOX", str(raised_reg.exception))
            finally:
                sandbox.restore()
                for leftover in (outside, outside_db):
                    if os.path.exists(leftover):
                        os.remove(leftover)

    def test_app_work_directories_are_redirected_into_the_sandbox(self) -> None:
        """시스템 임시 폴더를 쓰는 앱 작업 폴더가 샌드박스 안으로 바뀌고 복원되는지 검증"""
        previous_work_dir = frame_cache_loader.FRAME_ANALYSIS_WORK_DIR
        previous_tempdir = tempfile.gettempdir()
        with tempfile.TemporaryDirectory() as tmp:
            temp_root = os.path.join(tmp, "root")
            sandbox = install_probe_sandbox(temp_root, os.path.join(tmp, "out"), str(REPO_ROOT))
            try:
                for path in (tempfile.gettempdir(), frame_cache_loader.FRAME_ANALYSIS_WORK_DIR):
                    self.assertTrue(is_allowed_write_path(path, (temp_root,)), path)
            finally:
                sandbox.restore()
        self.assertEqual(frame_cache_loader.FRAME_ANALYSIS_WORK_DIR, previous_work_dir)
        self.assertEqual(tempfile.gettempdir(), previous_tempdir)

    def test_is_allowed_write_path_respects_allowed_roots_and_repo_pycache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            allowed = (tmp,)
            self.assertTrue(is_allowed_write_path(os.path.join(tmp, "a.txt"), allowed))
            self.assertFalse(
                is_allowed_write_path(
                    os.path.join(tempfile.gettempdir(), "outside_probe_write_check.tmp"),
                    allowed,
                )
            )
            pyc = str(REPO_ROOT / "scripts" / "__pycache__" / "probe.pyc")
            self.assertTrue(is_allowed_write_path(pyc, allowed, repo_root=str(REPO_ROOT)))


class SyntheticVideoTests(unittest.TestCase):
    """FFmpeg lavfi 합성 영상 명령 구성과 실행 주입 검증"""

    def test_specs_cover_required_variants_and_command_construction(self) -> None:
        self.assertGreaterEqual(len(SYNTHETIC_VIDEO_SPECS), 3)
        names = [spec.name for spec in SYNTHETIC_VIDEO_SPECS]
        self.assertTrue(any(len(name) > 80 for name in names))
        self.assertTrue(any(any("\uac00" <= ch <= "\ud7a3" for ch in name) for name in names))

        landscape = SYNTHETIC_VIDEO_SPECS[0]
        command = build_synthetic_video_command("ffmpeg", landscape, "out.mp4")
        self.assertEqual(command[0], "ffmpeg")
        self.assertEqual(command[-1], "out.mp4")
        self.assertIn("-f", command)
        self.assertIn("lavfi", command)
        self.assertTrue(any(arg.startswith("testsrc2=size=1280x720:rate=30:duration=1") for arg in command))
        self.assertIn("-an", command)

        letterbox = next(spec for spec in SYNTHETIC_VIDEO_SPECS if spec.frame_height > spec.height)
        letterbox_command = build_synthetic_video_command("ffmpeg", letterbox, "letter.mp4")
        self.assertIn("-vf", letterbox_command)
        self.assertTrue(any(arg.startswith("pad=") for arg in letterbox_command))

    def test_create_synthetic_videos_uses_mocked_subprocess_and_records_failures(self) -> None:
        commands: list[list[str]] = []

        def fake_run(command: list[str], **kwargs: object) -> mock.Mock:
            self.assertIn("capture_output", kwargs)
            commands.append(command)
            with open(command[-1], "wb") as handle:
                handle.write(b"fake")
            result = mock.Mock()
            result.returncode = 0
            result.stderr = b""
            return result

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("scripts.ux_probe_sandbox.subprocess.run", side_effect=fake_run):
                result = create_synthetic_videos("ffmpeg", os.path.join(tmp, "videos"))
            self.assertEqual(result.errors, ())
            self.assertEqual(len(result.videos), len(SYNTHETIC_VIDEO_SPECS))
            self.assertEqual(len(commands), len(SYNTHETIC_VIDEO_SPECS))

        def failing_run(_command: list[str], **_kwargs: object) -> mock.Mock:
            result = mock.Mock()
            result.returncode = 1
            result.stderr = b"first line\nfatal encoder error\n"
            return result

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("scripts.ux_probe_sandbox.subprocess.run", side_effect=failing_run):
                failed = create_synthetic_videos("ffmpeg", os.path.join(tmp, "videos"))
            self.assertEqual(failed.videos, ())
            self.assertEqual(len(failed.errors), len(SYNTHETIC_VIDEO_SPECS))
            self.assertTrue(all("fatal encoder error" in error for error in failed.errors))


if __name__ == "__main__":
    unittest.main(verbosity=2)

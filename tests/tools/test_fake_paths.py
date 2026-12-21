import unittest

from tests import _fake_paths


class FakePathBuildersTest(unittest.TestCase):
    def test_default_root_uses_primary_drive_and_secondary_roots_use_other_drives(self) -> None:
        self.assertEqual(_fake_paths.FAKE_ROOT, _fake_paths.drive_letter(_fake_paths.FAKE_ROOT) + ":/work")
        self.assertEqual(_fake_paths.drive_letter(_fake_paths.FAKE_ROOT), "C")
        primary = _fake_paths.drive_letter(_fake_paths.FAKE_ROOT)
        for root in _fake_paths.SECONDARY_ROOTS:
            self.assertNotEqual(_fake_paths.drive_letter(root), primary)
            self.assertTrue(root.endswith(":/work"))
        self.assertEqual(
            [_fake_paths.drive_letter(root) for root in _fake_paths.SECONDARY_ROOTS],
            ["F", "D", "E", "Z"],
        )

    def test_join_builds_posix_and_windows_separator_variants(self) -> None:
        posix = _fake_paths.fake_path(_fake_paths.FAKE_ROOT, "a", "b")
        self.assertEqual(posix, _fake_paths.FAKE_ROOT + "/a/b")
        windows = _fake_paths.fake_windows_path(_fake_paths.FAKE_ROOT, "a", "b")
        expected_windows = _fake_paths.FAKE_ROOT.replace("/", _fake_paths.BACKSLASH)
        expected_windows += _fake_paths.BACKSLASH + "a" + _fake_paths.BACKSLASH + "b"
        self.assertEqual(windows, expected_windows)
        self.assertNotIn("/", windows)

    def test_join_handles_drive_root_and_preserves_trailing_root(self) -> None:
        drive = _fake_paths.FAKE_FIXED_ROOT
        root = _fake_paths.drive_root(drive)
        self.assertEqual(root, _fake_paths.drive_letter(drive) + ":" + _fake_paths.BACKSLASH)
        self.assertEqual(_fake_paths.fake_windows_path(root), root)
        child = _fake_paths.fake_windows_path(root, "videos", "sub")
        expected = _fake_paths.bare_drive(drive) + _fake_paths.BACKSLASH + "videos"
        expected += _fake_paths.BACKSLASH + "sub"
        self.assertEqual(child, expected)
        slash_root = _fake_paths.drive_root(drive, "/")
        self.assertEqual(slash_root, _fake_paths.bare_drive(drive) + "/")
        self.assertEqual(_fake_paths.fake_path(root, "videos"), _fake_paths.bare_drive(drive) + "/videos")

    def test_bare_drive_has_no_separator(self) -> None:
        drive = _fake_paths.FAKE_REMOVABLE_ROOT
        bare = _fake_paths.bare_drive(drive)
        self.assertEqual(bare, _fake_paths.drive_letter(drive) + ":")
        self.assertFalse(bare.endswith(_fake_paths.BACKSLASH))
        self.assertFalse(bare.endswith("/"))

    def test_won_sign_variant_uses_won_separator(self) -> None:
        self.assertEqual(_fake_paths.WON_SEPARATOR, chr(0x20A9))
        drive = _fake_paths.FAKE_FIXED_ROOT
        path = _fake_paths.fake_won_path(_fake_paths.bare_drive(drive), "gam")
        self.assertEqual(path, _fake_paths.bare_drive(drive) + _fake_paths.WON_SEPARATOR + "gam")
        self.assertIn(_fake_paths.WON_SEPARATOR, path)
        self.assertNotIn(_fake_paths.BACKSLASH, path)
        self.assertNotIn("/", path)

    def test_multi_folder_input_joins_specs_with_semicolon(self) -> None:
        first = _fake_paths.fake_windows_path(_fake_paths.FAKE_ROOT, "a")
        second = _fake_paths.fake_windows_path(_fake_paths.FAKE_FIXED_ROOT, "sub")
        joined = _fake_paths.join_folder_specs(first, second)
        self.assertEqual(joined, first + "; " + second)
        self.assertEqual(_fake_paths.join_folder_specs("A", "B", separator=";"), "A;B")

    def test_unc_share_root_has_unc_shape_and_appends_subfolder(self) -> None:
        root = _fake_paths.unc_share_root()
        self.assertEqual(root, _fake_paths.BACKSLASH * 2 + "server" + _fake_paths.BACKSLASH + "share")
        self.assertTrue(root.startswith(_fake_paths.BACKSLASH * 2))
        parts = [part for part in root.split(_fake_paths.BACKSLASH) if part]
        self.assertEqual(parts, ["server", "share"])
        custom = _fake_paths.unc_share_root("Server", "Share")
        self.assertEqual(
            custom,
            _fake_paths.BACKSLASH * 2 + "Server" + _fake_paths.BACKSLASH + "Share",
        )
        self.assertEqual(
            _fake_paths.fake_windows_path(root, "sub"),
            root + _fake_paths.BACKSLASH + "sub",
        )

    def test_module_docstring_states_disk_boundary(self) -> None:
        docstring = _fake_paths.__doc__ or ""
        self.assertIn("TemporaryDirectory", docstring)
        self.assertIn("디스크", docstring)


if __name__ == "__main__":
    unittest.main()

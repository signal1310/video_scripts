"""경로 자동완성 드롭다운 검증: 폴더 읽기 순수 함수, 상위 폴더 판정, 목록 표시, 키 조작"""

import os
import re
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QFocusEvent, QInputMethodEvent, QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit, QWidget

from src.core.workspace_paths import PATH_SPEC_JOIN
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from src.gui.styles.qss_widgets import build_widgets_qss
from src.gui.widgets import path_autocomplete as module
from src.gui.widgets.floating_popup import FloatingPopupFrame
from src.gui.widgets.path_autocomplete import (
    CONFIRM_WITHOUT_SELECTION_ACTION,
    KEY_HINT,
    PARENT_ROW_TEXT,
    PATH_AC_MAX_FOLDERS,
    READING_NOTICE,
    SELECTED_FOLDER_ACTION,
    TRUNCATED_NOTICE,
    FolderAutocompletePopup,
    FolderListing,
    FolderListLoader,
    PathAutocomplete,
    build_listing,
    parent_folder,
    read_folder_names,
    replace_last_folder_spec,
    resolve_listing_base,
    split_folder_input,
)
from tests._fake_paths import (
    BACKSLASH,
    FAKE_FIXED_ROOT,
    FAKE_ROOT,
    FAKE_SECOND_FIXED_ROOT,
    bare_drive,
    drive_root,
    fake_path,
    fake_windows_path,
    fake_won_path,
    join_folder_specs,
    unc_share_root,
)

_APP = QApplication.instance() or QApplication([])
_POLL_INTERVAL_SEC: float = 0.01
_POLL_TIMEOUT_SEC: float = 5.0
_FIXED_DRIVE: str = bare_drive(FAKE_FIXED_ROOT)
_FIXED_ROOT: str = drive_root(FAKE_FIXED_ROOT)
_UNC_SHARE_ROOT: str = unc_share_root()
_HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
_FOOTER_OBJECT_NAME: str = "PathAutocompleteFooter"
# - 폴더 읽기 워커 스레드 이름. 취소한 읽기가 끝났는지 확인할 때 그 스레드를 찾는 데 씀
_LOADER_THREAD_NAME: str = "path-autocomplete"


def _qss_rule(qss: str, selector: str) -> str:
    """선택자에 이어지는 첫 규칙 본문"""
    start = qss.index(selector + " {") + len(selector)
    return qss[start : qss.index("}", start)]


def _wait_until(predicate: Callable[[], bool]) -> bool:
    """조건이 참이 될 때까지 이벤트 루프를 돌리며 기다림"""
    deadline = time.monotonic() + _POLL_TIMEOUT_SEC
    while time.monotonic() < deadline:
        _APP.processEvents()
        if predicate():
            return True
        time.sleep(_POLL_INTERVAL_SEC)
    _APP.processEvents()
    return predicate()


def _make_tree(root: str) -> None:
    """폴더 네 개와 파일 하나를 담은 표본 폴더 생성"""
    for name in ("alpha", "Beta", "gamma10", "gamma2"):
        os.makedirs(os.path.join(root, name))
    with open(os.path.join(root, "note.txt"), "w", encoding="utf-8") as handle:
        handle.write("x")


def _key_event(key: Qt.Key) -> QKeyEvent:
    return QKeyEvent(QKeyEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)


def _item_text(popup: FolderAutocompletePopup, row: int) -> str:
    """목록 행의 표시 문구. 행이 없으면 단언 실패"""
    item = popup.list_folders.item(row)
    assert item is not None
    return item.text()


class SplitFolderInputTests(unittest.TestCase):
    """입력 경로를 상위 경로와 이름 접두어로 나누는지 검증"""

    def test_trailing_separator_lists_all_subfolders(self) -> None:
        self.assertEqual(split_folder_input(_FIXED_ROOT), (_FIXED_ROOT, ""))

    def test_partial_name_becomes_prefix(self) -> None:
        self.assertEqual(split_folder_input(fake_windows_path(_FIXED_DRIVE, "gam")), (_FIXED_ROOT, "gam"))

    def test_won_sign_is_normalized(self) -> None:
        self.assertEqual(split_folder_input(fake_won_path(_FIXED_DRIVE, "gam")), (_FIXED_ROOT, "gam"))

    def test_forward_slash_is_kept_as_separator(self) -> None:
        forward_slash = fake_path(bare_drive(FAKE_ROOT), "Users") + "/"
        self.assertEqual(split_folder_input(forward_slash), (forward_slash, ""))

    def test_last_spec_of_multi_folder_input_is_used(self) -> None:
        multi = join_folder_specs(
            fake_windows_path(bare_drive(FAKE_ROOT), "a"),
            fake_windows_path(bare_drive(FAKE_SECOND_FIXED_ROOT), "sub"),
        )
        self.assertEqual(
            split_folder_input(multi),
            (drive_root(FAKE_SECOND_FIXED_ROOT), "sub"),
        )

    def test_empty_input_has_no_base(self) -> None:
        self.assertEqual(split_folder_input("   "), ("", ""))

    def test_name_without_separator_has_no_base(self) -> None:
        self.assertEqual(split_folder_input("videos"), ("", "videos"))

    def test_bare_drive_lists_drive_root(self) -> None:
        """드라이브 문자만 입력하면 드라이브 루트의 하위 목록을 읽도록 올림을 검증"""
        self.assertEqual(split_folder_input(_FIXED_DRIVE), (_FIXED_ROOT, ""))

    def test_bare_drive_with_prefix_keeps_the_prefix(self) -> None:
        self.assertEqual(split_folder_input(fake_windows_path(_FIXED_DRIVE, "gam")), (_FIXED_ROOT, "gam"))

    def test_nested_path_keeps_its_base(self) -> None:
        self.assertEqual(
            split_folder_input(fake_windows_path(_FIXED_DRIVE, "videos", "sub")),
            (fake_windows_path(_FIXED_DRIVE, "videos") + BACKSLASH, "sub"),
        )

    def test_relative_name_is_not_read_as_a_drive(self) -> None:
        self.assertEqual(split_folder_input("ab"), ("", "ab"))

    def test_unc_share_root_keeps_its_base(self) -> None:
        share = f"{_UNC_SHARE_ROOT}{BACKSLASH}"
        self.assertEqual(split_folder_input(share), (share, ""))


class ReplaceLastFolderSpecTests(unittest.TestCase):
    """입력 경로의 마지막 폴더 항목만 바꾸는지 검증"""

    def test_keeps_the_separator_and_the_space_after_it(self) -> None:
        replacement = fake_path(bare_drive(FAKE_ROOT), "x")
        self.assertEqual(
            replace_last_folder_spec(join_folder_specs("A", "b"), replacement),
            join_folder_specs("A", replacement),
        )

    def test_keeps_a_separator_without_a_space(self) -> None:
        replacement = fake_path(bare_drive(FAKE_ROOT), "x")
        self.assertEqual(
            replace_last_folder_spec(join_folder_specs("A", "b", separator=";"), replacement),
            join_folder_specs("A", replacement, separator=";"),
        )

    def test_replaces_the_whole_input_without_a_separator(self) -> None:
        old_path = fake_path(bare_drive(FAKE_ROOT), "old")
        replacement = fake_path(bare_drive(FAKE_ROOT), "x")
        self.assertEqual(
            replace_last_folder_spec(old_path, replacement, os.sep),
            replacement + os.sep,
        )

    def test_keeps_every_leading_folder_of_a_long_input(self) -> None:
        replacement = fake_path(bare_drive(FAKE_ROOT), "x")
        long_input = f"A; B;  {bare_drive(FAKE_ROOT).lower()}"
        self.assertEqual(
            replace_last_folder_spec(long_input, replacement),
            f"A; B;  {replacement}",
        )


class MultiFolderAutocompleteTests(unittest.TestCase):
    """여러 작업 폴더 입력에서는 마지막 항목만 바꾸고 앞선 폴더와 구분자를 남기는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._dir_a = os.path.join(self._tmp.name, "dir_a")
        self._dir_b = os.path.join(self._tmp.name, "dir_b")
        self._target = os.path.join(self._dir_b, "target")
        for path in (self._dir_a, self._target):
            os.makedirs(path)
        self._host = QWidget()
        self.addCleanup(self._host.deleteLater)
        self._edit = QLineEdit(self._host)
        self._autocomplete = PathAutocomplete(self._edit, self._host)
        self.addCleanup(self._autocomplete.close)

    def _prefix(self) -> str:
        """앞선 작업 폴더와 구분자, 구분자 뒤 공백"""
        return f"{self._dir_a}{PATH_SPEC_JOIN}"

    def _open_with_target_selected(self) -> None:
        """두 번째 작업 폴더의 하위 목록을 열어 첫 하위 폴더를 고름"""
        self._edit.setText(f"{self._prefix()}{self._dir_b}{os.sep}")
        self._autocomplete._on_text_edited("")
        self.assertTrue(
            _wait_until(
                lambda: self._autocomplete.is_open
                and self._autocomplete.popup.list_folders.count() > 0
            )
        )
        self._autocomplete.popup.move_selection(1)
        self._autocomplete.popup.move_selection(1)
        self.assertEqual(self._autocomplete.popup.selected_folder(), self._target)

    def test_tab_keeps_the_preceding_folder_and_separator(self) -> None:
        self._open_with_target_selected()
        self.assertTrue(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Tab)))
        self.assertEqual(self._edit.text(), f"{self._prefix()}{self._target}{os.sep}")

    def test_enter_keeps_the_preceding_folder_and_separator(self) -> None:
        self._open_with_target_selected()
        self.assertTrue(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Return)))
        self.assertEqual(self._edit.text(), f"{self._prefix()}{self._target}{os.sep}")

    def test_item_activation_keeps_the_preceding_folder_and_confirms_it(self) -> None:
        submitted: list[str] = []
        self._edit.returnPressed.connect(lambda: submitted.append(self._edit.text()))
        self._edit.setText(f"{self._prefix()}{self._dir_b}{os.sep}")
        self._autocomplete._on_folder_activated(self._target)
        expected = f"{self._prefix()}{self._target}"
        self.assertEqual(self._edit.text(), expected)
        self.assertEqual(submitted, [expected])
        self.assertFalse(self._autocomplete.is_open)


class ParentFolderTests(unittest.TestCase):
    """상위 폴더가 있는 경로에만 상위 항목을 두는지 검증"""

    def test_drive_root_has_no_parent(self) -> None:
        self.assertIsNone(parent_folder(_FIXED_ROOT))

    def test_folder_under_drive_points_to_drive_root(self) -> None:
        self.assertEqual(parent_folder(fake_windows_path(_FIXED_DRIVE, "videos")), _FIXED_ROOT)

    def test_nested_folder_points_to_its_parent(self) -> None:
        self.assertEqual(
            parent_folder(fake_windows_path(_FIXED_DRIVE, "videos", "sub")),
            fake_windows_path(_FIXED_DRIVE, "videos"),
        )

    def test_unc_share_root_has_no_parent(self) -> None:
        self.assertIsNone(parent_folder(_UNC_SHARE_ROOT))

    def test_unc_share_subfolder_points_to_share(self) -> None:
        self.assertEqual(
            parent_folder(fake_windows_path(_UNC_SHARE_ROOT, "sub")), _UNC_SHARE_ROOT
        )

    def test_relative_name_has_no_parent(self) -> None:
        self.assertIsNone(parent_folder("videos"))


class ReadFolderNamesTests(unittest.TestCase):
    """하위 폴더만 이름순으로 읽고 상한에서 끊는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        _make_tree(self._tmp.name)

    def test_files_are_excluded_and_names_are_natural_sorted(self) -> None:
        names, truncated = read_folder_names(
            self._tmp.name, "", PATH_AC_MAX_FOLDERS, lambda: False
        )
        self.assertEqual(names, ("alpha", "Beta", "gamma2", "gamma10"))
        self.assertFalse(truncated)

    def test_prefix_filters_case_insensitively(self) -> None:
        names, _truncated = read_folder_names(
            self._tmp.name, "GAMMA", PATH_AC_MAX_FOLDERS, lambda: False
        )
        self.assertEqual(names, ("gamma2", "gamma10"))

    def test_limit_reports_more_entries(self) -> None:
        names, truncated = read_folder_names(self._tmp.name, "", 2, lambda: False)
        self.assertEqual(len(names), 2)
        self.assertTrue(truncated)

    def test_cancel_stops_reading(self) -> None:
        names, truncated = read_folder_names(
            self._tmp.name, "", PATH_AC_MAX_FOLDERS, lambda: True
        )
        self.assertEqual(names, ())
        self.assertFalse(truncated)

    def test_missing_directory_raises_os_error(self) -> None:
        with self.assertRaises(OSError):
            read_folder_names(
                os.path.join(self._tmp.name, "missing"), "", PATH_AC_MAX_FOLDERS, lambda: False
            )


class BuildListingTests(unittest.TestCase):
    """입력 경로에 대한 목록 결과와 실패 처리를 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        _make_tree(self._tmp.name)

    def test_listing_has_full_paths_and_parent(self) -> None:
        listing = build_listing(self._tmp.name + os.sep, PATH_AC_MAX_FOLDERS, lambda: False)
        assert listing is not None
        self.assertEqual(listing.count, 4)
        self.assertEqual(listing.base_dir, self._tmp.name + os.sep)
        self.assertEqual(listing.folders[0], os.path.join(self._tmp.name + os.sep, "alpha"))
        self.assertEqual(listing.parent, parent_folder(self._tmp.name + os.sep))
        self.assertFalse(listing.truncated)

    def test_prefix_narrows_listing(self) -> None:
        listing = build_listing(
            os.path.join(self._tmp.name, "gam"), PATH_AC_MAX_FOLDERS, lambda: False
        )
        assert listing is not None
        self.assertEqual(
            [os.path.basename(folder) for folder in listing.folders],
            ["gamma2", "gamma10"],
        )

    def test_existing_folder_without_separator_lists_its_children(self) -> None:
        sub = os.path.join(self._tmp.name, "alpha")
        os.makedirs(os.path.join(sub, "inner"))
        listing = build_listing(sub, PATH_AC_MAX_FOLDERS, lambda: False)
        assert listing is not None
        self.assertEqual(listing.base_dir, sub)
        self.assertEqual(listing.folders, (os.path.join(sub, "inner"),))
        self.assertEqual(listing.parent, self._tmp.name)

    def test_existing_folder_without_children_keeps_parent_only(self) -> None:
        sub = os.path.join(self._tmp.name, "alpha")
        listing = build_listing(sub, PATH_AC_MAX_FOLDERS, lambda: False)
        assert listing is not None
        self.assertEqual(listing.folders, ())
        self.assertEqual(listing.parent, self._tmp.name)

    def test_missing_directory_returns_none(self) -> None:
        self.assertIsNone(
            build_listing(
                os.path.join(self._tmp.name, "missing") + os.sep,
                PATH_AC_MAX_FOLDERS,
                lambda: False,
            )
        )

    def test_cancelled_build_returns_none(self) -> None:
        self.assertIsNone(
            build_listing(self._tmp.name + os.sep, PATH_AC_MAX_FOLDERS, lambda: True)
        )


class BareDriveListingTests(unittest.TestCase):
    """실제 드라이브 없이 드라이브 문자만 입력한 경우의 목록 경로 문자열을 검증"""

    def _fake_entry(self, name: str) -> mock.Mock:
        entry = mock.Mock()
        entry.name = name
        entry.is_dir.return_value = True
        return entry

    def test_bare_drive_resolves_to_the_drive_root(self) -> None:
        self.assertEqual(resolve_listing_base(_FIXED_DRIVE), (_FIXED_ROOT, ""))

    def test_listing_for_a_bare_drive_has_absolute_drive_root_children(self) -> None:
        """`F:` 입력의 하위 폴더가 드라이브 루트를 포함한 절대 경로로 만들어지는지 검증"""
        scandir = mock.MagicMock()
        scandir.return_value.__enter__.return_value = iter([self._fake_entry("subFolder")])
        with (
            mock.patch.object(module.os.path, "isdir", return_value=True),
            mock.patch.object(module.os, "scandir", scandir),
        ):
            listing = build_listing(_FIXED_DRIVE, PATH_AC_MAX_FOLDERS, lambda: False)
        assert listing is not None
        self.assertEqual(listing.base_dir, _FIXED_ROOT)
        self.assertEqual(
            listing.folders, (fake_windows_path(_FIXED_DRIVE, "subFolder"),)
        )
        self.assertIsNone(listing.parent)
        scandir.assert_called_once_with(_FIXED_ROOT)


    """워커 스레드 읽기 요청과 결과 전달을 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        _make_tree(self._tmp.name)

    def test_request_delivers_listing(self) -> None:
        loader = FolderListLoader()
        self.addCleanup(loader.deleteLater)
        received: list[tuple[int, object]] = []
        loader.finished.connect(
            lambda request_id, listing: received.append((request_id, listing))
        )
        request_id = loader.request(self._tmp.name + os.sep, PATH_AC_MAX_FOLDERS)
        self.assertTrue(_wait_until(lambda: bool(received)))
        self.assertEqual(received[0][0], request_id)
        self.assertIsInstance(received[0][1], FolderListing)

    def test_cancel_before_finish_drops_the_result(self) -> None:
        loader = FolderListLoader()
        self.addCleanup(loader.deleteLater)
        received: list[object] = []
        loader.finished.connect(lambda _request_id, listing: received.append(listing))
        gate = threading.Event()
        # - 읽기를 붙잡아 두어 취소가 결과 전달보다 먼저 일어나게 함
        with mock.patch.object(module, "build_listing", lambda *_args: gate.wait(5) and None):
            loader.request(self._tmp.name + os.sep, PATH_AC_MAX_FOLDERS)
            loader.cancel()
        gate.set()
        # - 고정 시간 대기 대신 읽기 워커가 끝날 때까지 기다려 결과 전달 여부가 확정된 뒤에 단정함
        for thread in threading.enumerate():
            if thread.name == _LOADER_THREAD_NAME:
                thread.join(_POLL_TIMEOUT_SEC)
        _APP.processEvents()
        self.assertEqual(received, [])


class FolderAutocompletePopupTests(unittest.TestCase):
    """드롭다운 표시 내용, 상위 항목, 개수와 잘림 안내를 검증"""

    def setUp(self) -> None:
        self._host = QWidget()
        self.addCleanup(self._host.deleteLater)
        self._popup = FolderAutocompletePopup(self._host)
        self.addCleanup(self._popup.deleteLater)
        self._anchor = QLineEdit(self._host)
        self._anchor.resize(240, 24)

    def _listing(self, *, parent: str | None, truncated: bool = False) -> FolderListing:
        return FolderListing(
            base_dir=_FIXED_ROOT,
            folders=(
                fake_windows_path(_FIXED_DRIVE, "alpha"),
                fake_windows_path(_FIXED_DRIVE, "beta"),
            ),
            parent=parent,
            truncated=truncated,
        )

    def test_popup_is_a_floating_popup_that_takes_no_focus(self) -> None:
        self.assertIsInstance(self._popup, FloatingPopupFrame)
        self.assertTrue(self._popup.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)

    def test_listing_puts_parent_row_first_and_selects_nothing(self) -> None:
        self._popup.show_listing(self._listing(parent=_FIXED_ROOT))
        self.assertEqual(self._popup.list_folders.count(), 3)
        self.assertEqual(_item_text(self._popup, 0), PARENT_ROW_TEXT)
        self.assertEqual(_item_text(self._popup, 1), "alpha")
        self.assertIsNone(self._popup.selected_folder())
        self.assertEqual(self._popup.count_text, "2개 폴더")

    def test_parent_row_absent_without_parent(self) -> None:
        self._popup.show_listing(self._listing(parent=None))
        self.assertEqual(self._popup.list_folders.count(), 2)
        self.assertEqual(_item_text(self._popup, 0), "alpha")

    def test_truncated_listing_shows_partial_notice(self) -> None:
        self._popup.show_listing(self._listing(parent=None, truncated=True))
        self.assertIn(TRUNCATED_NOTICE, self._popup.count_text)
        self.assertIn("2개 폴더", self._popup.count_text)

    def test_footer_shows_keycaps_for_the_list_keys(self) -> None:
        """하단 안내가 Up, Down 글자 대신 화살표와 키캡 배지로 그려짐을 검증"""
        keycaps = self._popup.findChildren(QLabel, "PathAutocompleteKeycap")
        texts = [label.text() for label in keycaps]
        for expected in ("↑", "↓", "Tab", "Enter"):
            self.assertIn(expected, texts)
        for unwanted in ("Up", "Down"):
            self.assertNotIn(unwanted, texts)
        self.assertNotIn("Up", KEY_HINT)
        self.assertNotIn("Down", KEY_HINT)

    def test_footer_spacing_separates_keycaps_from_the_action_text(self) -> None:
        """키캡 안은 좁게, 키캡과 설명 글, 키 묶음 사이는 더 넓게 띄우는지 검증"""
        key_row = self._popup._footer_layout
        self.assertEqual(key_row.spacing(), module._KEYCAP_GAP_PX)
        label_gaps: list[int] = []
        group_gaps: list[int] = []
        previous_was_label = False
        for index in range(key_row.count()):
            item = key_row.itemAt(index)
            assert item is not None
            widget = item.widget()
            if widget is not None:
                previous_was_label = widget.objectName() == _FOOTER_OBJECT_NAME
                continue
            # - 끝의 빈 stretch는 묶음 사이 간격이 아님
            spacer = item.spacerItem()
            if spacer is None or spacer.expandingDirections() & Qt.Orientation.Horizontal:
                continue
            if previous_was_label:
                group_gaps.append(item.sizeHint().width())
            else:
                label_gaps.append(item.sizeHint().width())
            previous_was_label = False
        self.assertEqual(label_gaps, [module._KEYCAP_LABEL_GAP_PX] * len(module.KEY_HINT_GROUPS))
        self.assertEqual(group_gaps, [module._KEY_GROUP_GAP_PX] * (len(module.KEY_HINT_GROUPS) - 1))
        self.assertLess(module._KEYCAP_GAP_PX, module._KEYCAP_LABEL_GAP_PX)
        self.assertLess(module._KEYCAP_LABEL_GAP_PX, module._KEY_GROUP_GAP_PX)

    def test_footer_width_keeps_the_key_hint_inside_the_popup(self) -> None:
        """앵커가 좁아도 하단 키 안내 폭만큼 팝업을 넓혀 잘리지 않게 함을 검증"""
        self._anchor.resize(40, 24)
        self._popup.show_for(self._anchor)
        footer = self._popup._footer_layout
        # - 표시 직후에는 배치가 확정되기 전이므로 폭이 안내 폭 이상이 될 때까지 기다림
        self.assertTrue(
            _wait_until(lambda: self._popup.width() >= footer.sizeHint().width())
        )
        self.assertGreaterEqual(self._popup.width(), footer.sizeHint().width())
        self._popup.close()

    def test_footer_labels_are_not_squeezed_under_narrow_anchor(self) -> None:
        """좁은 앵커에서도 하단 여백까지 더한 폭을 써서 키 안내 라벨이 눌리지 않는지 검증"""
        self._anchor.resize(40, 24)
        self._popup.show_for(self._anchor)
        self._popup.show_listing(self._listing(parent=None))
        _APP.processEvents()
        key_row = self._popup._footer_layout
        for index in range(key_row.count()):
            item = key_row.itemAt(index)
            widget = None if item is None else item.widget()
            if widget is not None:
                self.assertGreaterEqual(widget.width(), widget.sizeHint().width())
        self._popup.close()

    def test_reading_state_hides_list_and_shows_notice(self) -> None:
        self._popup.show_listing(self._listing(parent=None))
        self._popup.show_reading(self._anchor)
        self.assertFalse(self._popup.list_folders.isVisible())
        self.assertEqual(self._popup.count_text, READING_NOTICE)

    def test_show_reading_relocates_the_popup(self) -> None:
        other = QLineEdit(self._host)
        other.resize(200, 24)
        self._popup.show_for(self._anchor)
        self._popup.show_reading(other)
        # - 표시 직후에는 창이 아직 보이지 않을 수 있으므로 조건이 될 때까지 기다림
        self.assertTrue(_wait_until(self._popup.isVisible))
        self.assertTrue(self._popup.isVisible())
        self.assertEqual(self._popup.count_text, READING_NOTICE)
        self.assertIs(self._popup._anchor, other)
        self._popup.close()

    def test_popup_follows_the_anchor_field_inside_the_host_window(self) -> None:
        """앵커 입력 칸이 움직이면 팝업이 지금 칸 아래 좌표로 다시 놓이는지 검증"""
        self._host.setGeometry(100, 100, 700, 640)
        self._host.show()
        _APP.processEvents()
        popup = self._popup
        popup.show_for(self._anchor)
        # - 팝업 표시는 이벤트 처리를 거쳐 확정되므로 조건이 될 때까지 기다림
        self.assertTrue(_wait_until(popup.isVisible))
        self.assertTrue(popup.isVisible())
        self.addCleanup(popup.close)
        seen: list[QPoint] = []
        original = popup._fit_and_place
        patcher = mock.patch.object(popup, "_fit_and_place", side_effect=lambda point: (seen.append(point), original(point)))
        patcher.start()
        self.addCleanup(patcher.stop)
        start = self._anchor.pos()
        self._host.move(140, 130)
        _APP.processEvents()
        self.assertEqual(self._host.pos(), QPoint(140, 130))
        self.assertEqual(self._anchor.pos(), start)
        self.assertTrue(_wait_until(lambda: seen == [popup._anchor_point()]))
        self.assertEqual(seen, [popup._anchor_point()])

    def test_popup_keeps_width_and_rows_when_anchor_moves(self) -> None:
        self._host.setGeometry(100, 100, 500, 400)
        self._host.show()
        _APP.processEvents()
        self._popup.show_for(self._anchor)
        _APP.processEvents()
        self._popup.show_listing(self._listing(parent=None))
        # - 목록 표시와 재배치는 이벤트 처리를 거쳐 확정되므로 조건이 될 때까지 기다림
        self.assertTrue(
            _wait_until(
                lambda: self._popup.isVisible()
                and self._popup.list_folders.count() == 2
                and self._popup.count_text == "2개 폴더"
            )
        )
        self.assertTrue(self._popup.isVisible())
        self.addCleanup(self._popup.close)
        width = self._popup.width()
        before = self._popup._anchor_provider
        self._host.move(140, 130)
        _APP.processEvents()
        self.assertEqual(self._popup.width(), width)
        self.assertEqual(self._popup.count_text, "2개 폴더")
        self.assertEqual(self._popup.list_folders.count(), 2)
        self.assertIs(self._popup._anchor_provider, before)

    def test_deleted_anchor_closes_the_popup(self) -> None:
        anchor = QLineEdit(self._host)
        anchor.show()
        self._popup.show_for(anchor)
        self.assertTrue(_wait_until(self._popup.isVisible))
        self.assertTrue(self._popup.isVisible())
        QWidget.deleteLater(anchor)
        _APP.processEvents()
        sip.delete(anchor)
        self.assertTrue(sip.isdeleted(anchor))
        self.assertIsNone(self._popup._anchor_point())
        self.assertFalse(self._popup.reposition_to_anchor())
        self.assertFalse(self._popup.isVisible())
        self.assertIsNone(self._popup._anchor_provider)

    def test_move_selection_starts_at_ends_and_clamps(self) -> None:
        self._popup.show_listing(self._listing(parent=_FIXED_ROOT))
        self._popup.move_selection(1)
        self.assertEqual(self._popup.current_row_text(), PARENT_ROW_TEXT)
        self._popup.move_selection(100)
        self.assertEqual(self._popup.current_row_text(), "beta")
        self.assertEqual(
            self._popup.selected_folder(), fake_windows_path(_FIXED_DRIVE, "beta")
        )

    def test_move_selection_up_from_none_starts_at_last_row(self) -> None:
        self._popup.show_listing(self._listing(parent=None))
        self._popup.move_selection(-1)
        self.assertEqual(self._popup.current_row_text(), "beta")

    def test_move_selection_without_rows_does_nothing(self) -> None:
        self._popup.move_selection(1)
        self.assertIsNone(self._popup.selected_folder())

    def test_clicking_a_row_emits_its_folder(self) -> None:
        activated: list[str] = []
        self._popup.folder_activated.connect(activated.append)
        self._popup.show_listing(self._listing(parent=None))
        item = self._popup.list_folders.item(1)
        assert item is not None
        self._popup._on_item_clicked(item)
        self.assertEqual(activated, [fake_windows_path(_FIXED_DRIVE, "beta")])

    def test_escape_while_shown_closes_and_lets_the_edit_cancel(self) -> None:
        """목록이 열린 채 입력 칸에서 Esc를 누르면 닫기만 하고 이벤트는 넘기는지 검증"""
        self._popup.show_for(self._anchor)
        self.assertFalse(self._popup.eventFilter(self._anchor, _key_event(Qt.Key.Key_Escape)))
        self.assertFalse(self._popup.isVisible())

    def test_other_key_events_pass_through(self) -> None:
        self._popup.show_for(self._anchor)
        self.assertFalse(self._popup.eventFilter(self._anchor, _key_event(Qt.Key.Key_A)))
        self.assertTrue(self._popup.isVisible())

    def test_clicking_the_anchor_is_not_an_outside_click(self) -> None:
        self._popup.show_for(self._anchor)
        anchor_center = self._anchor.rect().center()
        event = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(self._popup.mapFromGlobal(self._anchor.mapToGlobal(anchor_center))),
            QPointF(self._anchor.mapToGlobal(anchor_center)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.assertFalse(self._popup.eventFilter(self._anchor, event))

    def test_escape_from_the_popup_itself_still_closes_it(self) -> None:
        self._popup.show_for(self._anchor)
        self.assertTrue(self._popup.eventFilter(self._popup, _key_event(Qt.Key.Key_Escape)))
        self.assertFalse(self._popup.isVisible())

    def test_theme_change_recolors_row_icons(self) -> None:
        self._popup.show_listing(self._listing(parent=None))
        self._popup.apply_theme(LIGHT_PALETTE)
        item = self._popup.list_folders.item(0)
        assert item is not None
        self.assertFalse(item.icon().isNull())

    def test_click_inside_the_popup_is_not_a_outside_click(self) -> None:
        self._popup.show_for(self._anchor)
        local = self._popup.rect().center()
        event = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(local),
            QPointF(self._popup.mapToGlobal(local)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.assertFalse(self._popup.eventFilter(self._popup, event))

    def test_empty_listing_with_parent_shows_only_the_parent_row(self) -> None:
        self._popup.show_listing(
            FolderListing(
                base_dir=fake_windows_path(_FIXED_DRIVE, "sub"),
                folders=(),
                parent=_FIXED_ROOT,
                truncated=False,
            )
        )
        self.assertEqual(self._popup.list_folders.count(), 1)
        self.assertEqual(_item_text(self._popup, 0), PARENT_ROW_TEXT)

    def test_hidden_popup_clears_selection(self) -> None:
        self._popup.show_listing(self._listing(parent=_FIXED_ROOT))
        self._popup.move_selection(1)
        self._popup._on_hidden()
        self.assertIsNone(self._popup.selected_folder())

    def test_footer_distinguishes_selected_and_unselected_enter(self) -> None:
        """하단 안내가 고른 폴더 탐색과 선택 없이 확정을 다른 문구로 구분하는지 검증"""
        labels = [
            label.text()
            for label in self._popup.findChildren(QLabel, _FOOTER_OBJECT_NAME)
        ]
        self.assertIn(SELECTED_FOLDER_ACTION, labels)
        self.assertIn(CONFIRM_WITHOUT_SELECTION_ACTION, labels)
        self.assertNotEqual(SELECTED_FOLDER_ACTION, CONFIRM_WITHOUT_SELECTION_ACTION)
        self.assertIn("탐색", SELECTED_FOLDER_ACTION)

    def test_footer_sizing_keeps_every_key_hint_inside_the_popup_after_listing(self) -> None:
        """읽는 중에서 목록으로 바뀌며 개수 문구가 길어져도 키 안내가 잘리지 않는지 검증"""
        self._anchor.resize(40, 24)
        self._popup.show_reading(self._anchor)
        self._popup.show_listing(
            FolderListing(
                base_dir=_FIXED_ROOT,
                folders=tuple(
                    fake_windows_path(_FIXED_DRIVE, f"folder{i}") for i in range(25)
                ),
                parent=None,
                truncated=True,
            )
        )
        _APP.processEvents()
        key_row = self._popup._footer_layout
        self.assertIn(TRUNCATED_NOTICE, self._popup.count_text)
        self.assertGreaterEqual(self._popup.width(), key_row.sizeHint().width())
        self.assertLessEqual(self._popup.lbl_count.geometry().right(), self._popup.width())
        for index in range(key_row.count()):
            item = key_row.itemAt(index)
            widget = None if item is None else item.widget()
            if widget is not None:
                self.assertLessEqual(widget.geometry().right(), self._popup.width())
                self.assertLessEqual(widget.geometry().bottom(), self._popup.height())
        self._popup.close()

    def test_footer_keycap_surface_and_raised_edge_use_palette_tokens(self) -> None:
        """키캡 표면과 아래, 오른쪽 입체 경계가 팔레트 토큰으로 그려지는지 검증"""
        selector = "QLabel#PathAutocompleteKeycap"
        for palette in (DARK_PALETTE, LIGHT_PALETTE):
            rule = _qss_rule(build_widgets_qss(palette), selector)
            self.assertIn(f"background-color: {palette.btn_bg};", rule)
            self.assertIn(f"border: 1px solid {palette.btn_border};", rule)
            self.assertIn(f"border-right: 1px solid {palette.border_focus};", rule)
            self.assertIn(f"border-bottom: 2px solid {palette.border_focus};", rule)
            # - 규칙의 색은 모두 팔레트 토큰 값이라 하드코딩 색이 섞이지 않음
            tokens = {
                palette.btn_bg,
                palette.text_secondary,
                palette.btn_border,
                palette.border_focus,
            }
            self.assertEqual(set(_HEX_COLOR.findall(rule)), tokens)


class PathAutocompleteTests(unittest.TestCase):
    """입력 칸의 디바운스 읽기와 목록 키 조작, 확정 동작을 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        _make_tree(self._tmp.name)
        self._host = QWidget()
        self.addCleanup(self._host.deleteLater)
        self._edit = QLineEdit(self._host)
        self._autocomplete = PathAutocomplete(self._edit, self._host)
        self.addCleanup(self._autocomplete.close)

    def _wait_open(self) -> None:
        self.assertTrue(
            _wait_until(
                lambda: self._autocomplete.is_open
                and self._autocomplete.popup.list_folders.count() > 0
            )
        )

    def _rows(self) -> list[str]:
        popup = self._autocomplete.popup
        return [_item_text(popup, i) for i in range(popup.list_folders.count())]

    def test_typing_reads_subfolders_after_the_debounce(self) -> None:
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        # - 실제 디바운스를 기다리는 대신 타이머가 발동한 것과 같은 자리에서 콜백을 실행해 시점을 고정함
        self.assertTrue(self._autocomplete._timer.isActive())
        self._autocomplete._timer.stop()
        self._autocomplete._timer.timeout.emit()
        self.assertEqual(self._autocomplete.request_id, 1)
        self._wait_open()
        self.assertEqual(_item_text(self._autocomplete.popup, 0), PARENT_ROW_TEXT)
        self.assertEqual(self._autocomplete.popup.count_text, "4개 폴더")

    def test_typing_a_prefix_narrows_the_list(self) -> None:
        self._edit.setText(os.path.join(self._tmp.name, "gam"))
        self._autocomplete._on_text_edited("gam")
        self._wait_open()
        rows = self._rows()
        self.assertIn("gamma10", rows)
        self.assertIn("gamma2", rows)
        self.assertNotIn("alpha", rows)

    def test_typing_an_existing_folder_lists_its_children(self) -> None:
        sub = os.path.join(self._tmp.name, "alpha")
        os.makedirs(os.path.join(sub, "inner"))
        self._edit.setText(sub)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        self.assertEqual(self._rows(), [PARENT_ROW_TEXT, "inner"])

    def test_typing_an_empty_existing_folder_shows_only_the_parent_row(self) -> None:
        self._edit.setText(os.path.join(self._tmp.name, "alpha"))
        self._autocomplete._on_text_edited("")
        self._wait_open()
        self.assertEqual(self._rows(), [PARENT_ROW_TEXT])

    def test_input_without_folder_keeps_the_dropdown_closed(self) -> None:
        self._autocomplete._start_reading()
        self.assertFalse(self._autocomplete.is_open)

    def test_down_and_up_move_the_selection(self) -> None:
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        self.assertTrue(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Down)))
        self.assertEqual(self._autocomplete.popup.current_row_text(), PARENT_ROW_TEXT)
        self.assertTrue(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Down)))
        self.assertEqual(self._autocomplete.popup.current_row_text(), "alpha")
        self.assertTrue(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Up)))
        self.assertEqual(self._autocomplete.popup.current_row_text(), PARENT_ROW_TEXT)

    def test_keys_are_not_intercepted_while_the_list_is_closed(self) -> None:
        self.assertFalse(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Down)))

    def test_other_widget_events_fall_through(self) -> None:
        self.assertFalse(self._autocomplete.eventFilter(self._host, _key_event(Qt.Key.Key_Down)))

    def test_other_event_types_fall_through(self) -> None:
        focus_in = QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.OtherFocusReason)
        self.assertFalse(self._autocomplete.eventFilter(self._edit, focus_in))

    def test_focus_loss_keeps_the_list_when_no_other_widget_takes_focus(self) -> None:
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        focus_out = QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.OtherFocusReason)
        # - 포커스 위젯은 프로세스 전역이라 앞선 테스트의 창이 남아 있으면 닫기 판정이 뒤집히므로
        #   "아무 위젯도 포커스를 받지 않은" 상태를 직접 만들어 검증 대상을 고정함
        with mock.patch.object(module.QApplication, "focusWidget", staticmethod(lambda: None)):
            self.assertFalse(self._autocomplete.eventFilter(self._edit, focus_out))
            _APP.processEvents()
        self.assertTrue(self._autocomplete.is_open)

    def test_moving_focus_to_another_widget_closes_the_list(self) -> None:
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        other = QLineEdit(self._host)
        self.addCleanup(other.deleteLater)
        # - 오프스크린에서는 창이 활성화되지 않아 실제 포커스가 옮겨 가지 않으므로 포커스 위젯을 바꿔 끼움
        with mock.patch.object(module.QApplication, "focusWidget", staticmethod(lambda: other)):
            self._autocomplete._close_if_focus_moved()
        self.assertFalse(self._autocomplete.is_open)

    def test_moving_focus_before_the_debounce_cancels_the_pending_read(self) -> None:
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        other = QLineEdit(self._host)
        self.addCleanup(other.deleteLater)
        with mock.patch.object(module.QApplication, "focusWidget", staticmethod(lambda: other)):
            self._autocomplete._close_if_focus_moved()
        self.assertFalse(self._autocomplete._timer.isActive())

    def _late_listing_for_current_request(self) -> tuple[int, FolderListing | None]:
        """지금 입력으로 읽기를 요청하고, 그 요청 번호와 같은 내용의 결과를 직접 만듦"""
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._start_reading()
        request_id = self._autocomplete.request_id
        listing = build_listing(self._tmp.name + os.sep, PATH_AC_MAX_FOLDERS, lambda: False)
        return request_id, listing

    def test_result_arriving_after_close_does_not_reopen_the_list(self) -> None:
        request_id, listing = self._late_listing_for_current_request()
        self._autocomplete.close()
        self._autocomplete._on_listing_ready(request_id, listing)
        self.assertFalse(self._autocomplete.is_open)

    def test_result_for_the_previous_text_is_dropped_after_editing(self) -> None:
        request_id, listing = self._late_listing_for_current_request()
        self._edit.setText(os.path.join(self._tmp.name, "zzzz"))
        self._autocomplete._on_text_edited("zzzz")
        self._autocomplete._on_listing_ready(request_id, listing)
        self.assertEqual(self._autocomplete.popup.list_folders.count(), 0)

    def test_fill_folder_does_not_repeat_a_trailing_separator(self) -> None:
        self._autocomplete._fill_folder(self._tmp.name + os.sep)
        self.assertEqual(self._edit.text(), self._tmp.name + os.sep)

    def test_enter_fills_the_selected_folder_and_keeps_reading(self) -> None:
        submitted: list[str] = []
        self._edit.returnPressed.connect(lambda: submitted.append(self._edit.text()))
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        self._autocomplete.popup.move_selection(1)
        self._autocomplete.popup.move_selection(1)
        self.assertTrue(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Return)))
        self.assertEqual(self._edit.text(), os.path.join(self._tmp.name, "alpha") + os.sep)
        self.assertEqual(submitted, [])
        self._wait_open()

    def test_numpad_enter_fills_the_selected_folder_like_tab(self) -> None:
        submitted: list[str] = []
        self._edit.returnPressed.connect(lambda: submitted.append(self._edit.text()))
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        self._autocomplete.popup.move_selection(1)
        self._autocomplete.popup.move_selection(1)
        self.assertTrue(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Enter)))
        self.assertEqual(self._edit.text(), os.path.join(self._tmp.name, "alpha") + os.sep)
        self.assertEqual(submitted, [])

    def test_enter_without_selection_falls_through_to_the_edit(self) -> None:
        submitted: list[str] = []
        self._edit.returnPressed.connect(lambda: submitted.append(self._edit.text()))
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        self.assertFalse(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Return)))
        self.assertFalse(self._autocomplete.is_open)
        # - 이벤트를 입력 칸에 그대로 넘기면 기본 처리로 확정 신호가 나감
        QApplication.sendEvent(self._edit, _key_event(Qt.Key.Key_Return))
        self.assertEqual(submitted, [self._tmp.name + os.sep])
        self.assertEqual(self._edit.text(), self._tmp.name + os.sep)

    def test_real_enter_key_press_fills_without_confirming(self) -> None:
        submitted: list[str] = []
        self._edit.returnPressed.connect(lambda: submitted.append(self._edit.text()))
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        self._autocomplete.popup.move_selection(1)
        self._autocomplete.popup.move_selection(1)
        QApplication.sendEvent(self._edit, _key_event(Qt.Key.Key_Return))
        self.assertEqual(submitted, [])
        self.assertEqual(self._edit.text(), os.path.join(self._tmp.name, "alpha") + os.sep)
        self.assertTrue(self._autocomplete.is_open)

    def test_shortcut_override_is_not_consumed(self) -> None:
        """키 입력 전에 오는 ShortcutOverride를 목록 조작으로 처리하지 않는지 검증"""
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        override = QKeyEvent(
            QEvent.Type.ShortcutOverride,
            Qt.Key.Key_Down,
            Qt.KeyboardModifier.NoModifier,
        )
        self.assertFalse(self._autocomplete.eventFilter(self._edit, override))
        self.assertEqual(self._autocomplete.popup.current_row_text(), "")

    def test_tab_fills_the_selected_folder_and_keeps_reading(self) -> None:
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        self._autocomplete.popup.move_selection(1)
        self._autocomplete.popup.move_selection(1)
        self.assertTrue(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Tab)))
        self.assertEqual(self._edit.text(), os.path.join(self._tmp.name, "alpha") + os.sep)
        self._wait_open()

    def test_tab_without_selection_falls_through(self) -> None:
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete._on_text_edited("")
        self._wait_open()
        self.assertFalse(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Tab)))

    def test_activating_a_folder_commits_it(self) -> None:
        submitted: list[str] = []
        self._edit.returnPressed.connect(lambda: submitted.append(self._edit.text()))
        self._autocomplete._on_folder_activated(os.path.join(self._tmp.name, "beta"))
        self.assertEqual(submitted, [os.path.join(self._tmp.name, "beta")])
        self.assertFalse(self._autocomplete.is_open)

    def test_theme_is_forwarded_to_the_popup(self) -> None:
        self._autocomplete.apply_theme(DARK_PALETTE)
        self.assertEqual(self._autocomplete.popup.theme_palette, DARK_PALETTE)

    def test_stale_listing_is_ignored(self) -> None:
        self._autocomplete._on_listing_ready(99, self._tmp.name + os.sep)
        self.assertFalse(self._autocomplete.is_open)

    def test_failed_listing_closes_the_dropdown(self) -> None:
        self._autocomplete._on_listing_ready(self._autocomplete.request_id, None)
        self.assertFalse(self._autocomplete.is_open)

    def test_empty_listing_closes_the_dropdown(self) -> None:
        listing = FolderListing(base_dir=_FIXED_ROOT, folders=(), parent=None, truncated=False)
        self._autocomplete._on_listing_ready(self._autocomplete.request_id, listing)
        self.assertFalse(self._autocomplete.is_open)

    def test_key_hint_mentions_the_list_keys(self) -> None:
        self.assertIn("Tab", KEY_HINT)
        self.assertIn("Enter", KEY_HINT)
        self.assertNotIn("Up", KEY_HINT)
        self.assertNotIn("Down", KEY_HINT)

    def test_max_folder_cap_is_the_agreed_value(self) -> None:
        self.assertEqual(PATH_AC_MAX_FOLDERS, 200)


def _preedit(text: str) -> QInputMethodEvent:
    """커서 위치에 조합 중 문자열만 담은 입력 메서드 이벤트"""
    return QInputMethodEvent(text, [])


def _commit(text: str) -> QInputMethodEvent:
    """조합을 끝내고 글자를 커서 위치에 확정하는 입력 메서드 이벤트"""
    event = QInputMethodEvent("", [])
    event.setCommitString(text, 0, 0)
    return event


class PathAutocompleteInputMethodTests(unittest.TestCase):
    """한글 조합 중 경로로 목록을 읽고 조합이 끝나면 확정 텍스트로 되돌리는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        # - 확정 텍스트만으로는 기존 폴더로 읽혀 하위 목록이 되고, 조합 글자까지 더해야 폴더 이름과 맞음
        os.makedirs(os.path.join(self._tmp.name, "새폴", "inner"))
        os.makedirs(os.path.join(self._tmp.name, "새폴더", "child"))
        self._host = QWidget()
        self.addCleanup(self._host.deleteLater)
        self._edit = QLineEdit(self._host)
        self._autocomplete = PathAutocomplete(self._edit, self._host)
        self.addCleanup(self._autocomplete.close)

    def _send(self, event: QInputMethodEvent) -> None:
        QApplication.sendEvent(self._edit, event)

    def _rows(self) -> list[str]:
        popup = self._autocomplete.popup
        return [_item_text(popup, i) for i in range(popup.list_folders.count())]

    def _wait_open(self) -> None:
        self.assertTrue(
            _wait_until(
                lambda: self._autocomplete.is_open
                and self._autocomplete.popup.list_folders.count() > 0
            )
        )

    def test_preedit_drives_suggestions_without_committing_the_text(self) -> None:
        """조합 중 문자열의 마지막 음절이 입력 칸 텍스트에 없어도 그 경로로 목록을 읽는지 검증"""
        committed = os.path.join(self._tmp.name, "새폴")
        self._edit.setText(committed)
        self._edit.setCursorPosition(len(committed))
        self._send(_preedit("더"))
        self._wait_open()
        # - 확정 텍스트(`새폴`)의 하위가 아니라 조합을 마친 `새폴더`의 하위를 읽어야 함
        self.assertEqual(self._rows(), [PARENT_ROW_TEXT, "child"])
        self.assertEqual(self._edit.text(), committed)

    def test_stale_preedit_result_is_dropped_after_commit(self) -> None:
        """조합 중 시작한 읽기 결과가 조합 확정 뒤 목록에 반영되지 않는지 검증"""
        committed = os.path.join(self._tmp.name, "새폴")
        self._edit.setText(committed)
        self._edit.setCursorPosition(len(committed))
        self._autocomplete._on_input_method(_preedit("더"))
        preedit_request = self._autocomplete.request_id
        self.assertGreater(preedit_request, 0)
        self._autocomplete._on_input_method(_commit("더"))
        # - 조합 확정 뒤에는 조합 중 요청 번호를 비워 늦게 온 결과를 버림
        self.assertEqual(self._autocomplete.request_id, 0)
        stale = FolderListing(
            base_dir=committed,
            folders=(os.path.join(committed, "stale"),),
            parent=None,
            truncated=False,
        )
        self._autocomplete._on_listing_ready(preedit_request, stale)
        # - 조합 중 결과는 반영하지 않고, 확정 글자가 입력 칸에 반영될 때까지 읽는 중 상태로 둠
        self.assertEqual(self._autocomplete.popup.list_folders.count(), 0)
        self.assertEqual(self._autocomplete.popup.count_text, READING_NOTICE)

    def test_commit_reads_the_committed_text(self) -> None:
        """조합을 확정하면 확정된 글자까지 반영한 경로로 목록을 읽는지 검증"""
        committed = os.path.join(self._tmp.name, "새폴")
        self._edit.setText(committed)
        self._edit.setCursorPosition(len(committed))
        self._send(_preedit("더"))
        self._send(_commit("더"))
        self._wait_open()
        self.assertEqual(self._edit.text(), os.path.join(self._tmp.name, "새폴더"))
        self.assertEqual(self._rows(), [PARENT_ROW_TEXT, "child"])

    def test_cancel_after_preedit_reverts_to_committed_text(self) -> None:
        """조합을 취소하면 조합 글자를 뺀 확정 텍스트 기준으로 다시 읽는지 검증"""
        committed = os.path.join(self._tmp.name, "새폴")
        self._edit.setText(committed)
        self._edit.setCursorPosition(len(committed))
        self._send(_preedit("더"))
        self._send(QInputMethodEvent("", []))
        self.assertEqual(self._edit.text(), committed)
        self._wait_open()
        self.assertEqual(self._rows(), [PARENT_ROW_TEXT, "inner"])

    def test_subsequent_typing_after_commit_reads_new_text(self) -> None:
        """조합 확정 뒤 이어 친 글자가 새 목록을 읽는지 검증"""
        committed = os.path.join(self._tmp.name, "새폴")
        self._edit.setText(committed)
        self._edit.setCursorPosition(len(committed))
        self._send(_preedit("더"))
        self._send(_commit("더"))
        self._wait_open()
        typing = os.path.join(self._tmp.name, "새폴더") + os.sep
        self._edit.setText(typing)
        self._autocomplete._on_text_edited(typing)
        # - 새 읽기가 끝나기 전에는 앞 목록이 그대로 남아 있으므로 새 목록이 반영될 때까지 기다림
        self.assertTrue(
            _wait_until(
                lambda: self._autocomplete.is_open
                and self._rows() == [PARENT_ROW_TEXT, "child"]
            )
        )
        self.assertEqual(self._rows(), [PARENT_ROW_TEXT, "child"])

    def test_enter_while_composing_is_not_consumed(self) -> None:
        """조합 중 Enter는 목록 확정으로 가로채지 않고 입력 칸에 넘기는지 검증"""
        committed = os.path.join(self._tmp.name, "새폴")
        self._edit.setText(committed)
        self._edit.setCursorPosition(len(committed))
        self._send(_preedit("더"))
        self._wait_open()
        self.assertFalse(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Return)))
        self.assertEqual(self._edit.text(), committed)

    def test_arrow_keys_during_composition_reach_the_input_context(self) -> None:
        """조합 중 방향키는 후보 선택을 위해 입력기가 처리하도록 가로채지 않는지 검증"""
        committed = os.path.join(self._tmp.name, "새폴")
        self._edit.setText(committed)
        self._edit.setCursorPosition(len(committed))
        self._send(_preedit("더"))
        self._wait_open()
        self.assertFalse(self._autocomplete.eventFilter(self._edit, _key_event(Qt.Key.Key_Down)))
        self.assertIsNone(self._autocomplete.popup.selected_folder())

    def test_input_method_event_passes_through(self) -> None:
        """조합 이벤트를 소비하지 않아 입력 칸의 네이티브 조합 처리가 유지되는지 검증"""
        self.assertFalse(self._autocomplete.eventFilter(self._edit, _preedit("가")))

    def test_request_children_starts_reading_without_debounce(self) -> None:
        """클릭 등으로 편집에 들어오면 디바운스를 기다리지 않고 하위 폴더를 바로 읽는지 검증"""
        self._edit.setText(self._tmp.name + os.sep)
        self._autocomplete.request_children()
        self.assertEqual(self._autocomplete.request_id, 1)
        self._wait_open()
        self.assertEqual(sorted(self._rows()), sorted([PARENT_ROW_TEXT, "새폴", "새폴더"]))

    def test_request_children_without_a_base_closes_the_popup(self) -> None:
        self._edit.setText("videos")
        self._autocomplete.request_children()
        self.assertFalse(self._autocomplete.is_open)
        self.assertEqual(self._autocomplete.request_id, 0)



"""세션 시작 경로 우선순위, 폴더 전환 선택 저장, 늦은 복원 결과 차단을 고정하는 특성화 테스트"""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.paths import set_root_dir
from src.core.workspace_paths import (
    format_root_dirs,
    normalize_root_spec,
    parse_root_dirs,
)
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.controllers.session_load import resolve_initial_directory
from src.gui.main_window import MainWindow
from src.gui.widgets.header_bar import HeaderBar
from src.service.analysis_probe import RestoreScope, StoredRows
from src.service.analysis_store import AnalysisStore, load_table_selection
from src.service.session import normalize_root_key
from tests._factories import make_eval, make_report, make_video
from tests._gui_helpers import isolate_app_state
from tests._gui_window_base import GuiWindowTestCase
from tests._session_helpers import build_session

_APP = QApplication.instance() or QApplication([])


def _report(root_dir: str, names: list[str]) -> object:
    """지정 루트와 파일명 목록으로 실제 요약 리포트 생성"""
    evaluations = [make_eval(video=make_video(filename=name)) for name in names]
    return make_report(evaluations, root_dir=root_dir)


def _stored(
    root_dir: str, *, recursive: bool = False, legacy: bool = False
) -> StoredRows:
    """파일 행 없이 작업 폴더와 하위 폴더 포함 여부만 담은 복원 판정 결과

    - legacy_names가 있으면 범위 검사를 지난 결과가 저장 행 설치와 재평가를 부르므로 차단 여부를 드러냄
    """
    return StoredRows(
        (),
        frozenset({"old.mp4"}) if legacy else frozenset(),
        False,
        (),
        (),
        RestoreScope(root_dir, recursive, ()),
    )


def _filter_bar_mock() -> mock.Mock:
    """예외 규칙 목록을 실제 리스트로 돌려주는 필터 바 대역"""
    filter_bar = mock.Mock()
    filter_bar.get_exception_tokens.return_value = []
    return filter_bar


def _apply_settings_mocks() -> tuple[mock.Mock, mock.Mock, mock.Mock, mock.Mock]:
    """설정 적용이 만지는 헤더, 필터, 표, 메뉴 자리 대역"""
    return mock.Mock(), _filter_bar_mock(), mock.Mock(), mock.Mock()


class _IsolatedStateCase(unittest.TestCase):
    """임시 설정 파일과 임시 분석 DB를 쓰는 세션 시작 테스트 기반"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        isolate_app_state(self, self.root)
        self.first = self._directory("first")
        self.second = self._directory("second")

    def _directory(self, name: str) -> str:
        """임시 루트 아래 폴더 생성"""
        path = os.path.join(self.root, name)
        os.makedirs(path, exist_ok=True)
        return path

    def _coordinator(
        self, classifier: object | None, initial_dir: str | None = None
    ) -> SessionCoordinator:
        """실제 상태 위에 지정 분류기를 그대로 쓰는 세션 조율자"""
        coordinator = SessionCoordinator(classifier, initial_dir)  # type: ignore[arg-type]
        self.addCleanup(coordinator.close)
        return coordinator


class InitialDirectoryPriorityTests(_IsolatedStateCase):
    """시작 경로가 외부 분류기, 명시 인자, data/rootdir.txt 순으로 정해지는지 검증"""

    def test_external_classifier_wins_over_initial_dir(self) -> None:
        """외부 분류기를 넘기면 initial_dir보다 그 분류기의 루트가 시작 경로가 되는지 검증"""
        clf = build_session(root_dir=self.first)
        coordinator = self._coordinator(clf, self.second)

        self.assertIs(coordinator.classifier, clf)
        self.assertEqual(coordinator.initial_dir, self.first)
        self.assertEqual(coordinator.load.current_root_dir("C:/fallback"), self.first)

    def test_valid_multi_roots_keep_their_order(self) -> None:
        """세미콜론으로 이은 유효한 여러 경로를 순서 그대로 시작 경로로 쓰는지 검증"""
        multi = format_root_dirs([self.second, self.first])

        resolved = resolve_initial_directory(None, multi)

        self.assertEqual(resolved, normalize_root_spec(multi))
        self.assertEqual(list(parse_root_dirs(resolved)), [self.second, self.first])

    def test_invalid_initial_dir_falls_back_to_rootdir_file(self) -> None:
        """명시 경로가 유효하지 않으면 data/rootdir.txt의 기록으로 대체하는지 검증"""
        set_root_dir(self.second)

        resolved = resolve_initial_directory(None, os.path.join(self.root, "missing"))

        self.assertEqual(resolved, normalize_root_spec(self.second))

    def test_empty_initial_dir_and_missing_rootdir_give_empty_path(self) -> None:
        """명시 경로가 없고 기록도 없으면 빈 경로를 돌려주는지 검증"""
        self.assertEqual(resolve_initial_directory(None, ""), "")

    def test_unusable_store_reads_fall_back_to_the_legacy_map(self) -> None:
        """DB를 열 수 없으면 설정 파일에 남은 옛 직접 지정 맵을 그대로 돌려주는지 검증"""
        blocker = os.path.join(self.root, "blocker")
        with open(blocker, "wb") as handle:
            handle.write(b"not a directory")
        legacy_key = normalize_root_key(self.first)
        legacy = {legacy_key: {"a.mp4": "720p"}}
        store = AnalysisStore(os.path.join(blocker, "video_cache.sqlite3"))
        self.addCleanup(store.close)

        self.assertEqual(store.read_manual_targets(legacy), legacy)


class ClassifierLifecycleTests(_IsolatedStateCase):
    """설정 적용이 이전 분류기를 닫는 횟수를 실제 인스턴스로 고정"""

    def test_clearing_the_path_closes_the_previous_classifier_once(self) -> None:
        """경로를 비우면 실제 이전 분류기의 close가 정확히 한 번 불리는지 검증"""
        clf = build_session(root_dir=self.first)
        coordinator = self._coordinator(clf, self.first)
        header, filter_bar, table, menu = _apply_settings_mocks()

        with mock.patch.object(clf, "close", wraps=clf.close) as closed:
            coordinator.apply_settings(
                coordinator.state.to_classifier_config(),
                "",
                header,
                filter_bar,
                table,
                menu,
                coordinator.state.ui.theme_mode,
            )

        closed.assert_called_once_with()
        self.assertIsNone(coordinator.classifier)

    def test_reusing_the_same_classifier_for_a_new_root_does_not_close_it(self) -> None:
        """같은 분류기를 새 루트에 그대로 쓰면 close를 부르지 않는지 검증"""
        clf = build_session(root_dir=self.first)
        coordinator = self._coordinator(clf, self.first)
        header, filter_bar, table, menu = _apply_settings_mocks()

        with mock.patch.object(clf, "close", wraps=clf.close) as closed:
            changed = coordinator.apply_settings(
                coordinator.state.to_classifier_config(),
                self.second,
                header,
                filter_bar,
                table,
                menu,
                coordinator.state.ui.theme_mode,
            )

        closed.assert_not_called()
        self.assertTrue(changed)
        self.assertIs(coordinator.classifier, clf)
        self.assertEqual(os.path.normpath(clf.root_dir), os.path.normpath(self.second))


class FolderSwitchChangeDetectionTests(_IsolatedStateCase):
    """폴더 전환 여부가 편집 중 텍스트가 아니라 확정 경로로 판정되는지 검증"""

    def test_edited_path_text_is_ignored_for_the_change_check(self) -> None:
        """입력창 글자만 다르고 확정 경로가 같으면 전환이 아니라고 보는지 검증"""
        header = HeaderBar()
        self.addCleanup(header.deleteLater)
        header.set_path(self.first)
        header.path_edit.setText(self.second)
        coordinator = self._coordinator(build_session(root_dir=self.first), self.first)
        filter_bar, table, menu = _filter_bar_mock(), mock.Mock(), mock.Mock()

        unchanged = coordinator.switch_directory(
            self.first, header, filter_bar, table, menu
        )
        changed = coordinator.switch_directory(
            self.second, header, filter_bar, table, menu
        )

        self.assertFalse(unchanged)
        self.assertTrue(changed)
        assert coordinator.classifier is not None
        self.assertEqual(
            os.path.normpath(coordinator.classifier.root_dir),
            os.path.normpath(self.second),
        )


class FolderSwitchSelectionTests(GuiWindowTestCase):
    """A 선택을 B로 전환한 뒤 저장해 두고 B 선택과 함께 A로 돌아오는지 검증"""

    def _window(self, root: str) -> MainWindow:
        """지정 루트에 바인딩하고 표시한 메인 창"""
        mw = MainWindow(classifier=build_session(root_dir=root))
        self.addCleanup(mw.close)
        mw.show()
        return mw

    def test_previous_selection_is_saved_under_the_previous_report_root(self) -> None:
        """전환이 끝나 분류기가 B를 가리켜도 이전 보고서의 루트 키로 A 선택을 저장하는지 검증

        - 화면 초기화는 `switch_directory` 뒤에 일어나므로 현재 보고서(A)와 분류기(B)의 루트가 다름
        """
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        isolate_app_state(self, work.name)
        dir_a = os.path.join(work.name, "a")
        dir_b = os.path.join(work.name, "b")
        os.makedirs(dir_a)
        os.makedirs(dir_b)
        mw = self._window(dir_a)
        report_a = _report(dir_a, ["a1.mp4", "a2.mp4"])
        report_b = _report(dir_b, ["b1.mp4", "b2.mp4"])
        mw.apply_report(report_a)  # type: ignore[arg-type]
        mw.table_view.select_filenames({"a2.mp4"})
        self.assertEqual(mw.table_view.get_selected_filenames(), {"a2.mp4"})

        mw.set_working_directory(dir_b)

        assert mw.classifier is not None
        self.assertEqual(os.path.normpath(mw.classifier.root_dir), os.path.normpath(dir_b))
        self.assertEqual(load_table_selection(normalize_root_key(dir_a)), {"a2.mp4"})
        self.assertIsNone(mw.current_report)

        mw.apply_report(report_b)  # type: ignore[arg-type]
        mw.table_view.select_filenames({"b1.mp4"})
        mw._session.persistence.flush_pending_selection()
        self.assertEqual(load_table_selection(normalize_root_key(dir_b)), {"b1.mp4"})

        mw.set_working_directory(dir_a)
        self.assertEqual(load_table_selection(normalize_root_key(dir_b)), {"b1.mp4"})
        mw.apply_report(report_a)  # type: ignore[arg-type]
        self.assertEqual(mw.table_view.get_selected_filenames(), {"a2.mp4"})

    def test_late_or_mismatched_restore_results_do_not_replace_the_current_screen(self) -> None:
        """B 화면에서 늦은 A 결과, 다른 recursive 결과, 실행 중 작업의 결과가 B 화면을 바꾸지 않는지 검증"""
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        isolate_app_state(self, work.name)
        dir_a = os.path.join(work.name, "a")
        dir_b = os.path.join(work.name, "b")
        os.makedirs(dir_a)
        os.makedirs(dir_b)
        mw = self._window(dir_a)
        report_b = _report(dir_b, ["b1.mp4", "b2.mp4"])
        mw.set_working_directory(dir_b)
        mw.apply_report(report_b)  # type: ignore[arg-type]

        with mock.patch.object(
            mw._session.load, "install_stored_rows", wraps=mw._session.load.install_stored_rows
        ) as install:
            mw._restore_flow.apply_resolved(_stored(dir_a, legacy=True))
            mw._restore_flow.apply_resolved(_stored(dir_b, recursive=True, legacy=True))
            with mock.patch.object(mw._tasks, "is_running", return_value=True):
                mw._restore_flow.apply_resolved(_stored(dir_b, legacy=True))

        install.assert_not_called()
        self.assertIs(mw.current_report, report_b)
        rows = [
            mw.table_model.get_evaluation_row(row)
            for row in range(mw.table_model.rowCount())
        ]
        self.assertEqual(
            [row.video.filename if row is not None else None for row in rows],
            ["b1.mp4", "b2.mp4"],
        )


if __name__ == "__main__":
    unittest.main()

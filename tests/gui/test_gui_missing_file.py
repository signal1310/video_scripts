"""창에서 파일이 사라진 행을 다룰 때 안내 문구, 목록 재확인, 삭제 반영 뒤 행 제거를 검증"""

import os
import tempfile
import threading
import time
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

from src.gui.controllers.external_resync import SCAN_THREAD_NAME
from src.gui.main_window import MainWindow
from src.gui.table.table_actions import MSG_MISSING_EXCLUDED, MSG_MISSING_REFRESH
from src.service.cache import DEFAULT_CACHE_REGISTRY, TableCache
from tests._factories import make_video
from tests._gui_helpers import GuiTestCase, isolate_app_state, isolate_clipboard
from tests._gui_window_base import settle_reevaluation
from tests.gui.controllers.test_external_resync import drain_scan_threads

_APP = QApplication.instance() or QApplication([])
_WAIT_SEC: float = 10.0


def _wait(predicate: Callable[[], bool], timeout: float = _WAIT_SEC) -> bool:
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > end:
            return False
        _APP.processEvents()
        time.sleep(0.01)
    return True


def _finish_missing_file_resync(mw: MainWindow) -> None:
    """없는 파일 안내가 시작한 점검 스레드와 그 결과로 시작된 재평가 적용을 결정적으로 끝냄"""
    deadline = time.monotonic() + _WAIT_SEC
    scans = [thread for thread in threading.enumerate() if thread.name == SCAN_THREAD_NAME]
    for scan in scans:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        scan.join(remaining)
    if any(scan.is_alive() for scan in scans):
        raise AssertionError("외부 파일 변경 점검 스레드가 제한 시간 안에 끝나지 않음")
    QCoreApplication.sendPostedEvents(mw._external_resync)
    _APP.processEvents()
    settle_reevaluation(mw)


class MissingFileWindowTests(GuiTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(drain_scan_threads)
        self.root = os.path.join(tmp.name, "work")
        os.makedirs(self.root)
        isolate_app_state(self, tmp.name)
        for name in ("a.mp4", "b.mp4"):
            with open(os.path.join(self.root, name), "wb") as f:
                f.write(b"v")
        self.videos = [make_video(filename="a.mp4"), make_video(filename="b.mp4")]
        # - 복사 동작이 실제 시스템 클립보드를 덮어쓰지 않도록 창 생성 전에 메모리 대역으로 바꿈
        self.clipboard = isolate_clipboard(self)
        self.mw = MainWindow(initial_dir=self.root)
        self.addCleanup(self.mw.close)
        self.mw.set_working_directory(self.root)
        DEFAULT_CACHE_REGISTRY.put(self.root, TableCache(self.root, list(self.videos), include_keyframe=False))
        clf = self.mw.ensure_classifier()
        assert clf is not None
        self.mw.apply_report(clf.get_summary_report(ensure_keyframe=False))

    def _remove_b(self) -> None:
        os.remove(os.path.join(self.root, "b.mp4"))

    def test_selecting_only_a_missing_row_says_so_and_rechecks_the_list(self) -> None:
        """없는 파일 행만 선택하면 목록 재확인 안내를 띄우고, 점검으로 그 행이 표에서 사라지는지 검증"""
        self._remove_b()
        self.mw.table_view.select_filenames({"b.mp4"})
        self.assertTrue(self.mw.table_view.notify_missing_selected())
        self.assertEqual(self.mw.footer_bar.lbl_status.text(), MSG_MISSING_REFRESH)
        report = self.mw.current_report
        assert report is not None
        _finish_missing_file_resync(self.mw)
        self.assertEqual(self._evaluation_names(), ["a.mp4"])

    def test_copy_with_some_missing_rows_excludes_them_and_says_how_many(self) -> None:
        """복사 대상 일부가 없으면 그 파일은 빼고 제외 건수를 알리는지 검증"""
        self._remove_b()
        self.mw.table_view.select_filenames({"a.mp4", "b.mp4"})
        copied = self.mw.table_view.copy_selected_paths()
        self.assertEqual(copied, 1)
        self.assertEqual(self.mw.footer_bar.lbl_status.text(), MSG_MISSING_EXCLUDED.format(count=1))

    def test_copy_of_the_remaining_paths_keeps_the_missing_file_notice(self) -> None:
        """메뉴의 전체 경로 복사에서 남은 경로를 복사해도 누락 안내가 성공 문구에 묻히지 않는지 검증"""
        self._remove_b()
        self.mw.table_view.select_filenames({"a.mp4", "b.mp4"})
        self.mw.menu.act_copy_paths.trigger()
        status = self.mw.footer_bar.lbl_status.text()
        self.assertIn("a.mp4", self.clipboard.text())
        self.assertIn(MSG_MISSING_EXCLUDED.format(count=1), status)
        self.assertIn("전체 경로를 클립보드에 복사했습니다", status)

    def _evaluation_names(self) -> list[str]:
        report = self.mw.current_report
        if report is None:
            return []
        return sorted(ev.video.filename for ev in report.evaluations)


class TopFileAfterRemovalTests(GuiTestCase):
    """맨 위에 보이던 파일이 위쪽 파일 삭제 뒤에도 맨 위에 남는지 검증"""

    def test_top_file_stays_at_top_after_a_file_above_is_removed(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(drain_scan_threads)
        root = os.path.join(tmp.name, "work")
        os.makedirs(root)
        isolate_app_state(self, tmp.name)
        names = [f"v{i:03d}.mp4" for i in range(60)]
        for name in names:
            with open(os.path.join(root, name), "wb") as f:
                f.write(name.encode("utf-8"))
        videos = [make_video(filename=name) for name in names]
        mw = MainWindow(initial_dir=root)
        self.addCleanup(mw.close)
        # - 스크롤과 뷰포트 맨 위 행은 창이 실제 크기로 배치되어야 계산되므로 보여 준 뒤 확인함
        mw.resize(1000, 600)
        mw.show()
        mw.set_working_directory(root)
        DEFAULT_CACHE_REGISTRY.put(root, TableCache(root, list(videos), include_keyframe=False))
        clf = mw.ensure_classifier()
        assert clf is not None
        mw.apply_report(clf.get_summary_report(ensure_keyframe=False))
        self.assertTrue(_wait(lambda: mw.table_view.proxy_model.rowCount() == len(names)))
        view = mw.table_view
        bar = view.verticalScrollBar()
        assert bar is not None
        self.assertTrue(_wait(lambda: bar.maximum() > 0), "표에 세로 스크롤 범위가 생기지 않음")
        view.scrollTo(view.group_model.index(30, 0), view.ScrollHint.PositionAtTop)
        # - 스크롤 값은 바로 정해지지만 뷰포트 맨 위 행은 레이아웃이 한 번 더 돌아야 바뀌므로
        #   고정 시간을 흘리는 대신 맨 위 행이 실제로 자리 잡았는지 기다림
        self.assertTrue(_wait(lambda: view.rowAt(0) == 30), "스크롤이 표에 반영되지 않음")
        before = view.top_visible_row_key()
        assert before is not None
        os.remove(os.path.join(root, "v002.mp4"))
        mw._external_resync.request(immediate=True)
        self.assertTrue(_wait(lambda: view.proxy_model.rowCount() == len(names) - 1))
        # - 기준을 먼저 놓아야 기준 영상 저장 값이 아니라 실제 뷰포트 맨 위를 확인할 수 있음
        view.top_restore.settle()
        expected_row = before[1] - 1
        # - 행이 빠진 뒤 기준 영상을 다시 맨 위에 놓는 스크롤도 이벤트 루프 뒤에 반영되므로
        #   고정 시간 대기 대신 실제 뷰포트 맨 위 행이 자리 잡을 때까지 기다림
        self.assertTrue(
            _wait(lambda: view.rowAt(0) == expected_row),
            f"뷰포트 맨 위 행이 {expected_row}가 아님: {view.rowAt(0)}",
        )
        self.assertEqual(view.rowAt(0), expected_row)
        after = view.top_visible_row_key()
        assert after is not None
        self.assertEqual(after[0], before[0])


if __name__ == "__main__":
    unittest.main()

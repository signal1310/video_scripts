"""시작 시 이전 분석 결과 판정이 워커 스레드에서 수행되고, 결과와 실패가 GUI 스레드 시그널로 전달되는지 검증"""

import os
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.gui.controllers import restore_resolver as restore_resolver_mod
from src.gui.controllers.restore_resolver import RestoreModeResolver
from src.service.analysis_probe import StoredRows
from tests._factories import make_video

_APP = QApplication.instance() or QApplication([])
_WAIT_SECONDS: float = 5.0


class RestoreModeResolverTests(unittest.TestCase):
    """판정 결과 전달, 워커 스레드 실행, 실패 시 복원 생략과 DB 연결 해제를 검증"""

    def _start_and_wait(self, resolver: RestoreModeResolver) -> list[object]:
        results: list[object] = []
        resolver.resolved.connect(results.append)
        resolver.start("C:/work", recursive=True)
        deadline = time.monotonic() + _WAIT_SECONDS
        while not results and time.monotonic() < deadline:
            _APP.processEvents()
            time.sleep(0.01)
        return results

    def test_result_is_emitted_from_worker_thread_with_call_arguments(self) -> None:
        """판정이 워커 스레드에서 호출 시점 인자로 실행되고 표시용 결과가 시그널로 전달되는지 검증"""
        store = MagicMock()
        payload = StoredRows((make_video(filename="a.mp4", keyframe_interval=1.0),), frozenset(), True)
        calls: list[tuple[threading.Thread, dict[str, object]]] = []

        def fake_load(_store: object, root: str, **kwargs: object) -> StoredRows:
            calls.append((threading.current_thread(), {"root": root, **kwargs}))
            return payload

        with (
            patch("src.gui.controllers.restore_resolver.open_default_store", return_value=store),
            patch("src.gui.controllers.restore_resolver.load_stored_rows", side_effect=fake_load),
        ):
            resolver = RestoreModeResolver()
            results = self._start_and_wait(resolver)

        self.assertEqual(results, [payload])
        worker, kwargs = calls[0]
        self.assertIsNot(worker, threading.main_thread())
        self.assertEqual(kwargs["root"], "C:/work")
        self.assertIs(kwargs["recursive"], True)
        store.close.assert_called_once()

    def test_excluded_dirnames_are_forwarded_to_the_row_loader(self) -> None:
        """판정이 분석과 같은 범위를 훑도록 제외 폴더 이름을 그대로 넘기는지 검증"""
        store = MagicMock()
        payload = StoredRows((make_video(filename="a.mp4"),), frozenset(), False)
        seen: list[dict[str, object]] = []

        def fake_load(_store: object, _root: str, **kwargs: object) -> StoredRows:
            seen.append(kwargs)
            return payload

        with (
            patch("src.gui.controllers.restore_resolver.open_default_store", return_value=store),
            patch("src.gui.controllers.restore_resolver.load_stored_rows", side_effect=fake_load),
        ):
            resolver = RestoreModeResolver()
            results: list[object] = []
            resolver.resolved.connect(results.append)
            resolver.start("C:/work", recursive=False, excluded_dirnames=("archive", "out"))
            deadline = time.monotonic() + _WAIT_SECONDS
            while not results and time.monotonic() < deadline:
                _APP.processEvents()
                time.sleep(0.01)

        self.assertEqual(results, [payload])
        self.assertEqual(seen[0]["excluded_dirnames"], ("archive", "out"))

    def test_empty_result_is_emitted_as_none(self) -> None:
        """복원할 행이 없으면 결과 없음(None)을 전달해 복원을 생략하는지 검증"""
        store = MagicMock()
        with (
            patch("src.gui.controllers.restore_resolver.open_default_store", return_value=store),
            patch("src.gui.controllers.restore_resolver.load_stored_rows", return_value=StoredRows((), frozenset(), False)),
        ):
            results = self._start_and_wait(RestoreModeResolver())
        self.assertEqual(results, [None])

    def test_progress_is_forwarded_with_done_and_total(self) -> None:
        """판정 진행이 확인 수와 전체 수를 함께 실은 시그널로 전달되는지 검증"""
        store = MagicMock()
        payload = StoredRows((make_video(filename="a.mp4"),), frozenset(), False)

        def fake_load(_store: object, _root: str, **kwargs: object) -> StoredRows:
            progress = kwargs["on_progress"]
            assert callable(progress)
            progress(2, 10)
            return payload

        with (
            patch("src.gui.controllers.restore_resolver.open_default_store", return_value=store),
            patch("src.gui.controllers.restore_resolver.load_stored_rows", side_effect=fake_load),
        ):
            resolver = RestoreModeResolver()
            seen: list[tuple[int, int]] = []
            resolver.progress.connect(lambda done, total: seen.append((done, total)))
            results = self._start_and_wait(resolver)

        self.assertEqual(seen, [(2, 10)])
        self.assertEqual(results, [payload])

    def test_failure_emits_none_logs_error_and_closes_store(self) -> None:
        """판정 중 예외가 나면 복원 생략(None)을 전달하고 오류를 기록하며 DB 연결을 닫는지 검증"""
        store = MagicMock()
        with (
            patch("src.gui.controllers.restore_resolver.open_default_store", return_value=store),
            patch("src.gui.controllers.restore_resolver.load_stored_rows", side_effect=OSError("디스크 읽기 실패")),
            self.assertLogs("src.gui.controllers.restore_resolver", level="ERROR"),
        ):
            resolver = RestoreModeResolver()
            results = self._start_and_wait(resolver)

        self.assertEqual(results, [None])
        store.close.assert_called_once()


class RestoreModeResolverProgressTests(unittest.TestCase):
    """판정 워커의 취소가 다음 묶음 경계에서 멈추는지 검증"""

    def test_cancel_sets_the_worker_event_so_the_next_chunk_stops(self) -> None:
        """취소가 워커 이벤트를 세워 다음 묶음 경계에서 결과 없음으로 끝나는지 검증"""
        store = MagicMock()
        payload = StoredRows((make_video(filename="a.mp4"),), frozenset(), False)
        holder: list[RestoreModeResolver] = []

        def fake_load(_store: object, _root: str, **kwargs: object) -> StoredRows | None:
            is_cancelled = kwargs["is_cancelled"]
            assert callable(is_cancelled)
            holder[0].cancel()
            return None if is_cancelled() else payload

        with (
            patch("src.gui.controllers.restore_resolver.open_default_store", return_value=store),
            patch("src.gui.controllers.restore_resolver.load_stored_rows", side_effect=fake_load),
        ):
            resolver = RestoreModeResolver()
            holder.append(resolver)
            results: list[object] = []
            resolver.resolved.connect(results.append)
            resolver.start("C:/work", recursive=False)
            deadline = time.monotonic() + _WAIT_SECONDS
            while not results and time.monotonic() < deadline:
                _APP.processEvents()
                time.sleep(0.01)

        self.assertEqual(results, [None])


class RestoreModeResolverGenerationTests(unittest.TestCase):
    """폴더 전환으로 판정이 겹칠 때 이전 세대의 진행과 결과를 버리는지 검증"""

    def test_start_cancels_the_previous_scan_and_bumps_the_generation(self) -> None:
        """새 판정을 시작하면 앞선 판정을 취소하고 세대를 올리는지 검증"""
        with patch.object(restore_resolver_mod.threading, "Thread") as thread_cls:
            resolver = RestoreModeResolver()
            resolver.start("C:/first", recursive=False)
            first_cancel, first_gen = thread_cls.call_args.kwargs["args"][3:]
            resolver.start("C:/second", recursive=False)
            second_cancel, second_gen = thread_cls.call_args.kwargs["args"][3:]

        self.assertTrue(first_cancel.is_set())
        self.assertFalse(second_cancel.is_set())
        self.assertEqual((first_gen, second_gen), (1, 2))

    def test_progress_from_an_older_generation_is_dropped(self) -> None:
        """이전 폴더의 판정 진행이 새 폴더의 막대로 새지 않는지 검증"""
        with patch.object(restore_resolver_mod.threading, "Thread"):
            resolver = RestoreModeResolver()
            resolver.start("C:/first", recursive=False)
            resolver.start("C:/second", recursive=False)
            seen: list[tuple[int, int]] = []
            resolver.progress.connect(lambda done, total: seen.append((done, total)))

            resolver._raw_progress.emit(1, 300, 300)
            resolver._raw_progress.emit(2, 10, 10)

        self.assertEqual(seen, [(10, 10)])

    def test_result_from_an_older_generation_is_dropped(self) -> None:
        """이전 폴더의 판정 결과가 새 폴더 화면을 덮지 않는지 검증"""
        with patch.object(restore_resolver_mod.threading, "Thread"):
            resolver = RestoreModeResolver()
            resolver.start("C:/first", recursive=False)
            resolver.start("C:/second", recursive=False)
            seen: list[object] = []
            resolver.resolved.connect(seen.append)

            resolver._raw_resolved.emit(1, "stale")
            resolver._raw_resolved.emit(2, "current")

        self.assertEqual(seen, ["current"])

    def test_cancel_keeps_the_generation_so_the_cancelled_result_is_forwarded(self) -> None:
        """취소는 세대를 올리지 않아 취소로 끝난 결과 없음 알림은 그대로 전달되는지 검증"""
        with patch.object(restore_resolver_mod.threading, "Thread"):
            resolver = RestoreModeResolver()
            resolver.start("C:/work", recursive=False)
            seen: list[object] = []
            resolver.resolved.connect(seen.append)
            resolver.cancel()
            resolver._raw_resolved.emit(1, None)

        self.assertEqual(seen, [None])

    def test_progress_after_cancel_is_not_forwarded(self) -> None:
        """취소 뒤 늦게 도착한 진행이 막대를 다시 움직이지 않는지 검증"""
        with patch.object(restore_resolver_mod.threading, "Thread"):
            resolver = RestoreModeResolver()
            resolver.start("C:/work", recursive=False)
            seen: list[tuple[int, int]] = []
            resolver.progress.connect(lambda done, total: seen.append((done, total)))
            resolver.cancel()
            resolver._raw_progress.emit(1, 5, 10)

        self.assertEqual(seen, [])

    def test_invalidate_drops_the_prior_generation_result(self) -> None:
        """무효화가 앞선 세대의 늦은 결과를 버리고 취소 이벤트를 세우는지 검증"""
        with patch.object(restore_resolver_mod.threading, "Thread"):
            resolver = RestoreModeResolver()
            resolver.start("C:/work", recursive=False)
            seen: list[object] = []
            resolver.resolved.connect(seen.append)
            resolver.invalidate()
            resolver._raw_resolved.emit(1, "stale")
            resolver._raw_resolved.emit(2, "current")

        self.assertTrue(resolver._cancel.is_set())
        self.assertEqual(seen, ["current"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

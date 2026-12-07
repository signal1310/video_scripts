"""지연 호출이 소유 객체 수명을 따르는지 검증. 창을 지운 뒤 예약된 호출이 죽은 객체에 닿지 않아야 함"""

import os
import sys
import tempfile
import unittest
from collections.abc import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QTimer
from PyQt6.QtWidgets import QApplication

from src.gui.constants import call_later
from src.gui.main_window import MainWindow
from tests._gui_helpers import isolate_app_state, wait_until

_APP = QApplication.instance() or QApplication([])
# - 지연 호출은 소유 객체의 자식 타이머로 예약되므로, 남은 타이머가 지워졌는지와 뒤에 예약한
#   표식 콜백의 실행 여부로 확인하고 고정 시간을 흘려보내지 않음
_WAIT_MS: int = 5000


def _fire_after_pending(owner: QObject) -> list[int]:
    """이미 예약된 타이머가 모두 처리된 뒤에 울리는 표식 타이머를 걸고 실행 여부 목록을 반환"""
    fired: list[int] = []
    marker = QTimer(owner)
    marker.setSingleShot(True)
    marker.timeout.connect(lambda: fired.append(1))
    marker.start(0)
    return fired


class CallLaterTests(unittest.TestCase):
    """소유 객체가 살아 있을 때만 한 번 실행되고, 지워지면 실행되지 않는지 검증"""

    def test_callback_runs_once_while_owner_is_alive(self) -> None:
        """소유 객체가 살아 있으면 콜백이 정확히 한 번 호출되는지 검증"""
        owner = QObject()
        self.addCleanup(owner.deleteLater)
        calls: list[int] = []
        call_later(owner, 0, lambda: calls.append(1))
        self.assertTrue(wait_until(lambda: calls == [1], timeout_ms=_WAIT_MS))
        # - 같은 타이머가 다시 울려도 중복 호출되지 않는지, 뒤에 건 표식이 실행된 시점에 확인
        fired = _fire_after_pending(owner)
        self.assertTrue(wait_until(lambda: fired == [1], timeout_ms=_WAIT_MS))
        self.assertEqual(calls, [1])

    def test_callback_skipped_when_owner_is_deleted_before_delay(self) -> None:
        """지연 전에 소유 객체가 지워지면 콜백이 호출되지 않는지 검증

        - 지연 호출 타이머는 소유 객체의 자식이므로 소유 객체를 지우면 함께 지워져 이후에 울릴 수 없음
        """
        owner = QObject()
        calls: list[int] = []
        call_later(owner, 50, lambda: calls.append(1))
        scheduled = owner.findChildren(QTimer)
        owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertTrue(sip.isdeleted(owner))
        self.assertTrue(scheduled)
        self.assertTrue(all(sip.isdeleted(timer) for timer in scheduled))
        self.assertEqual(calls, [])


class MainWindowDeferredCallTests(unittest.TestCase):
    """창을 만든 직후 지워도 예약된 지연 호출에서 슬롯 예외가 나지 않는지 검증"""

    def test_window_deleted_right_after_creation_raises_no_slot_error(self) -> None:
        """창 삭제 뒤 예약된 지연 호출이 모두 취소되어 슬롯 예외가 없는지 검증

        - 가장 긴 지연(설정 창 미리 만들기)을 기다리는 대신, 창이 지워지며 자식 타이머가 모두
          지워졌는지와 이후 표식 타이머가 정상 실행되는지를 확인
        """
        state_root = tempfile.TemporaryDirectory()
        self.addCleanup(state_root.cleanup)
        isolate_app_state(self, state_root.name)
        # - 예외를 목록에 모아 실패로 드러냄. 기본 훅이면 PyQt6가 qFatal로 프로세스를 끝냄
        errors: list[BaseException] = []
        original_hook: Callable[..., object] = sys.excepthook

        def record_exception(_exc_type: type[BaseException], exc: BaseException, _tb: object) -> None:
            errors.append(exc)

        sys.excepthook = record_exception
        self.addCleanup(setattr, sys, "excepthook", original_hook)

        window = MainWindow()
        scheduled = window.findChildren(QTimer)
        self.assertTrue(scheduled)
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertTrue(sip.isdeleted(window))
        self.assertTrue(all(sip.isdeleted(timer) for timer in scheduled))
        fired = _fire_after_pending(_APP)
        self.assertTrue(wait_until(lambda: fired == [1], timeout_ms=_WAIT_MS))
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()

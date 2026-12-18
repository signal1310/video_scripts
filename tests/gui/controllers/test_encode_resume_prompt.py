"""이어서 인코딩 확인 객체의 폴더 판정, 폴더당 한 번 묻기, 미룬 재확인의 조건을 직접 검증

- 확인 창과 정리 창은 가짜로 바꾸고, 이력은 임시 폴더의 DB에 실제 배치를 만들어 씀
"""

import os
import tempfile
import unittest
from typing import Any
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QWidget

from src.core.config import ClassifierConfig
from src.core.encode.encode_gate import GatePurpose
from src.core.workspace_paths import batch_in_roots
from src.gui.controllers import encode_resume_prompt as prompt_module
from src.gui.controllers.encode_resume_prompt import EncodeResumePrompt
from src.gui.encode.encode_resume_dialogs import ResumeChoice
from src.service.encode.encode_history import EncodeHistory, NewItem
from src.service.encode.encode_job import EncodeJob, EncodeSettings, job_to_json
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])
_CODEC: str = "libx264"


def _plan_job(path: str) -> EncodeJob:
    """이력 행의 계획 입력으로 쓸 작업 하나"""
    return EncodeJob(
        filename=os.path.basename(path),
        root_dir=os.path.dirname(path),
        source_path=path,
        source_size=2000,
        source_mtime_ns=1,
        source_duration_sec=60.0,
        source_ext="mp4",
        fps=30.0,
        quality=22.0,
        purpose=GatePurpose.SAVING,
        output_size=None,
        scale_filter=None,
        maxrate_kbps=None,
    )


class EncodeResumePromptTests(GuiTestCase):
    """재개 확인 하나의 폴더 판정과 확인 흐름을 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = self._tmp.name
        self.config = ClassifierConfig()
        self.config.encode.encode_codec = _CODEC
        self.history = EncodeHistory(os.path.join(self.root, "video_cache.sqlite3"))
        self.addCleanup(self.history.close)
        self.session = mock.Mock()
        self.session.load.current_root_dir.return_value = self.root
        self.cleanup = mock.Mock()
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.busy = False
        self.running = False
        self.resumed: list[Any] = []
        self.prompt = EncodeResumePrompt(
            self.parent,
            self.session,
            self.history,
            self.cleanup,
            lambda: self.busy,
            lambda: self.running,
            lambda: "결과 폴더",
            self.resumed.append,
        )

    def _resumable_batch(self, name: str) -> int:
        """이어서 인코딩 대상 배치 하나를 기록 DB에 만듦"""
        source = os.path.join(self.root, name)
        settings_json = EncodeSettings.from_config(self.config).to_json()
        return self.history.create_batch(
            self.root, settings_json, [NewItem(source, 4, 1, job_to_json(_plan_job(source)))]
        )

    def test_batch_folders_must_all_lie_inside_the_working_folders(self) -> None:
        """배치 폴더 판정은 모든 폴더가 작업 폴더 안에 있을 때만 참이고, 이름만 같은 접두 폴더는 안이 아님"""
        a = os.path.join(self.root, "a")
        ab = os.path.join(self.root, "ab")
        b = os.path.join(self.root, "b")
        self.assertTrue(batch_in_roots(f"{a};{b}", f"{a};{b};{ab}"))
        self.assertFalse(batch_in_roots(f"{a};{b}", a))
        self.assertTrue(batch_in_roots(os.path.join(a, "sub"), a))
        self.assertFalse(batch_in_roots(ab, a))
        self.assertFalse(batch_in_roots("", a))

    def test_check_asks_at_most_once_for_the_same_root(self) -> None:
        """같은 작업 폴더는 나중에 선택을 골라도 한 실행에서 두 번 묻지 않음"""
        self._resumable_batch("a.mp4")
        with mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.LATER) as ask:
            self.prompt.check(self.root)
            self.prompt.check(self.root)
        ask.assert_called_once()

    def test_running_encode_does_not_ask(self) -> None:
        """인코딩 배치가 실행 중이면 이어서 인코딩을 묻지 않음"""
        self._resumable_batch("a.mp4")
        self.running = True
        with mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.LATER) as ask:
            self.prompt.check(self.root)
        ask.assert_not_called()

    def test_deferred_retry_asks_only_while_the_window_is_still_current(self) -> None:
        """분석 중 미룬 확인은 그사이 작업 폴더가 바뀌었으면 묻지 않고, 같은 폴더면 한 번 묻음"""
        self._resumable_batch("a.mp4")
        other = os.path.join(self.root, "other")
        os.makedirs(other)
        self.busy = True
        deferred: list[Any] = []
        with (
            mock.patch.object(
                prompt_module,
                "call_later",
                side_effect=lambda _owner, _delay, callback: deferred.append(callback),
            ),
            mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.LATER) as ask,
        ):
            self.prompt.check(self.root)
            self.assertEqual(len(deferred), 1)
            self.busy = False
            self.session.load.current_root_dir.return_value = other
            deferred[0]()
            ask.assert_not_called()
            self.session.load.current_root_dir.return_value = self.root
            deferred[0]()
        ask.assert_called_once()

    def test_resume_choice_hands_the_batch_to_the_callback(self) -> None:
        """이어서 인코딩을 고르면 그 배치를 이어서 실행할 콜백에 넘김"""
        batch_id = self._resumable_batch("b.mp4")
        with mock.patch.object(prompt_module, "ask_resume", return_value=ResumeChoice.RESUME):
            self.prompt.check(self.root)
        self.assertEqual([batch.batch_id for batch in self.resumed], [batch_id])

    def test_cleanup_choice_opens_the_cleanup_with_the_output_dirname_and_asks_again(self) -> None:
        """임시 파일 정리를 고르면 결과 폴더 이름과 작업 폴더로 정리 창을 열고 같은 배치를 다시 묻음"""
        self._resumable_batch("c.mp4")
        with mock.patch.object(
            prompt_module, "ask_resume", side_effect=[ResumeChoice.CLEANUP, ResumeChoice.LATER]
        ) as ask:
            self.prompt.check(self.root)
        self.cleanup.open.assert_called_once_with(self.root, "결과 폴더")
        self.assertEqual(ask.call_count, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)

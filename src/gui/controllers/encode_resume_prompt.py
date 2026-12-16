"""이어서 인코딩 확인: 앱 시작과 작업 폴더 변경 때 같은 폴더의 미완료 배치를 찾아 묻는 흐름

- 작업 폴더마다 실행 중 한 번만 묻고, 분석이 도는 중이면 끝날 때까지 기다렸다가 그사이 폴더가 바뀌지 않았을 때만 다시 확인
- 이어서 실행과 이어 하지 않음 처리는 조정자가 넘긴 콜백에 맡기고, 정리 창 열기는 정리 객체에 맡김
- 지연 호출의 소유자는 창 수명에 묶으려고 메인 창(부모)을 씀
"""

import os
from collections.abc import Callable

from PyQt6.QtWidgets import QWidget

from src.core.workspace_paths import parse_root_dirs
from src.gui.constants import call_later
from src.gui.controllers.encode_cleanup import LeftoverCleanup
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.controllers.session_load import root_keys
from src.gui.encode.encode_resume_dialogs import ResumeChoice, ask_resume
from src.service.encode.encode_history import BatchRow, EncodeHistory
from src.service.encode.encode_job import EncodeSettings
from src.service.encode.encode_resume import count_resume, find_unrecorded_parts

RESUME_RETRY_MS: int = 1000


def _is_within(path: str, root: str) -> bool:
    """경로가 작업 폴더와 같거나 그 아래인지. 구분자와 대소문자 차이는 무시하고, 이름만 같은 접두 폴더는 안이 아님"""
    child = os.path.normcase(os.path.normpath(path))
    base = os.path.normcase(os.path.normpath(root))
    return child == base or child.startswith(base.rstrip(os.sep) + os.sep)


def batch_in_roots(batch_spec: str, root_spec: str) -> bool:
    """배치의 작업 폴더가 모두 현재 작업 폴더 안에 있는지. 여러 폴더는 세미콜론으로 구분된 문자열"""
    current = parse_root_dirs(root_spec)
    return all(any(_is_within(batch_root, root) for root in current) for batch_root in parse_root_dirs(batch_spec))


class EncodeResumePrompt:
    """미완료 배치를 찾아 이어서 인코딩을 묻고, 고른 결과를 호출자에게 넘기는 객체

    - 실행 중 여부와 분석 여부는 호출 시점의 값을 읽음(실행 컨트롤러와 분석 상태는 조정자의 소유)
    - 이어서 실행은 on_resume 콜백이, 이어 하지 않음과 정리 창 열기는 정리 객체가 맡음
    """

    def __init__(
        self,
        parent: QWidget,
        session: SessionCoordinator,
        history: EncodeHistory,
        cleanup: LeftoverCleanup,
        is_analysis_busy: Callable[[], bool],
        is_running: Callable[[], bool],
        get_output_dirname: Callable[[], str],
        on_resume: Callable[[BatchRow], None],
    ) -> None:
        self._parent: QWidget = parent
        self._session: SessionCoordinator = session
        self._history: EncodeHistory = history
        self._cleanup: LeftoverCleanup = cleanup
        self._is_analysis_busy: Callable[[], bool] = is_analysis_busy
        self._is_running: Callable[[], bool] = is_running
        self._get_output_dirname: Callable[[], str] = get_output_dirname
        self._on_resume: Callable[[BatchRow], None] = on_resume
        self._asked_roots: set[str] = set()

    def check(self, root_dir: str) -> None:
        """같은 폴더의 미완료 배치 중 가장 최근 것을 찾아 이어서 인코딩을 묻는다

        - 작업 폴더마다 실행 중 한 번만 묻고, 어떤 선택을 해도 같은 폴더의 다음 배치는 같은 실행에서 묻지 않음
        - 분석이 도는 중이면 끝날 때까지 기다렸다가, 그사이 작업 폴더가 바뀌지 않았을 때만 다시 확인
        """
        if self._is_running() or root_dir in self._asked_roots:
            return
        if self._is_analysis_busy():
            call_later(self._parent, RESUME_RETRY_MS, lambda: self._resume_if_current(root_dir))
            return
        candidates = [b for b in self._history.list_open_batches() if batch_in_roots(b.root_dir, root_dir)]
        batch = candidates[-1] if candidates else None
        if batch is None:
            return
        self._asked_roots.add(root_dir)
        choice = self._ask_batch(batch, root_dir)
        if choice is ResumeChoice.RESUME:
            self._on_resume(batch)
        elif choice is ResumeChoice.DISCARD:
            self._cleanup.discard_batch(batch.batch_id)

    def _resume_if_current(self, root_dir: str) -> None:
        """지연 확인 시점에 아직 같은 작업 폴더면 다시 확인. 다른 폴더로 바뀌었으면 그 폴더가 직접 확인함"""
        if root_keys(self._session.load.current_root_dir("")) != root_keys(root_dir):
            return
        self.check(root_dir)

    def _ask_batch(self, batch: BatchRow, root_dir: str) -> ResumeChoice:
        """이어서 인코딩 확인. 정리를 고르면 정리 창을 연 뒤 기록 밖 목록을 새로 읽어 다시 묻는다"""
        while True:
            unrecorded = find_unrecorded_parts(parse_root_dirs(batch.root_dir), self._history.recorded_part_paths())
            settings = EncodeSettings.from_json(batch.settings_json)
            choice = ask_resume(
                self._parent,
                count_resume(self._history, batch.batch_id, settings.args_revision),
                unrecorded,
            )
            if choice is not ResumeChoice.CLEANUP:
                return choice
            self._cleanup.open(root_dir, self._get_output_dirname())

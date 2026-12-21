"""시작 시 이전 분석 결과 복원의 판정 시작, 진행 안내, 결과 적용을 MainWindow에서 분리한 모듈

- 이전 결과가 없는 폴더는 아무 작업도 하지 않음. 분석을 처음부터 몰래 돌리지 않기 위함
- 이전 형식 행이 있으면 저장 결과만 표시하고, 다시 분석은 사용자가 시작함
- 복원은 사용자가 시작한 분석이 아니므로 영상별 결과 줄 대신 요약 한 줄만 남김
"""

import logging
import time
from collections.abc import Callable

from PyQt6.QtCore import QObject

from src.core.eta import (
    RESTORE_EVALUATION_RANGE,
    RESTORE_SCAN_RANGE,
    ProgressEstimator,
    format_progress_tooltip,
    format_remaining,
    scale_progress,
)
from src.core.messages import format_restore_finished, format_restore_progress
from src.gui.controllers.restore_resolver import RestoreModeResolver
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.controllers.task_runner import TaskRunner
from src.gui.controllers.worker import ClassifierWorker
from src.service.analysis_probe import StoredRows
from src.service.analysis_probe_repository import root_scope_key
from src.service.analyzed_dirs import is_analyzed_dir
from src.service.session import ClassifierSession

logger = logging.getLogger(__name__)

RESTORE_PENDING_STATUS: str = "이전 분석 결과 복원 진행 중..."
RESTORE_LABEL: str = "이전 분석 결과 복원"


class RestoreFlow:
    """판정 워커를 소유하고, 결과에 따라 표시용 결과 적용 또는 복원 분석 실행을 결정"""

    def __init__(
        self,
        session: SessionCoordinator,
        tasks: TaskRunner,
        parent: QObject,
        set_busy: Callable[[bool, str], None],
        set_status: Callable[[str, str], None],
        set_progress: Callable[[int, str, str], None],
        apply_filters: Callable[[ClassifierSession], None],
        re_evaluate: Callable[[], None],
        on_no_report: Callable[[], None] | None = None,
    ) -> None:
        self._session = session
        self._tasks = tasks
        self._set_busy = set_busy
        self._set_status = set_status
        self._apply_filters = apply_filters
        self._re_evaluate = re_evaluate
        self._on_no_report = on_no_report
        self._set_progress = set_progress
        self._estimator: ProgressEstimator = ProgressEstimator()
        self._last_pct: int = 0
        # - 폴더 전환으로 판정을 버릴 때 복원이 켠 바쁨 상태만 해제하도록 소유 여부를 기억
        self._restore_pending: bool = False
        self._resolver = RestoreModeResolver(parent)
        self._resolver.resolved.connect(self.apply_resolved)
        self._resolver.progress.connect(self._on_scan_progress)

    def _on_scan_progress(self, done: int, total: int) -> None:
        """판정 단계 진행을 확정 퍼센트와 남은 시간으로 표시(0..60% 구간)"""
        pct = max(scale_progress(done, total, RESTORE_SCAN_RANGE), self._last_pct)
        self._last_pct = pct
        estimate = self._estimator.estimate(done, total)
        tooltip = format_progress_tooltip(estimate)
        self._set_progress(pct, f"{pct}%, {format_remaining(estimate.remaining_sec)}", tooltip)
        # - 표본이 쌓이기 전에는 남은 시간을 붙이지 않아 상태 줄이 늘 흔들리지 않게 함
        remaining = (
            format_remaining(estimate.remaining_sec) if estimate.remaining_sec is not None else ""
        )
        self._set_status(format_restore_progress(done, remaining), tooltip)

    def start(self) -> None:
        """작업 폴더에 이전 분석 결과가 남아 있으면 판정을 백그라운드에서 시작"""
        clf = self._session.load.classifier
        # - 한 번도 분석되지 않은 폴더는 같은 이름, 크기, 수정 시각의 파일이 다른 폴더 기록과 겹쳐도 자동 분석하지 않음
        # - 폴더 판정은 볼륨 위치 기록으로 하므로 드라이브 문자나 상위 폴더가 바뀌어도 같은 기록을 찾음
        # - 화면이 하위 폴더를 포함하면 하위 폴더 포함 기록이 있어야 복원하므로 분석하지 않은 하위 폴더를 몰래 분석하지 않음
        if clf is None or self._tasks.is_running() or not is_analyzed_dir(clf.root_dir, recursive=clf.recursive):
            if not self._tasks.is_running():
                self._discard_pending_restore()
                self._notify_no_report()
            return
        # - 판정 대기 동안에도 진행 표시가 보이도록 먼저 바쁨 상태로 전환, 판정 결과가 복원 없음이면 해제
        self._estimator.start()
        self._last_pct = 0
        self._set_busy(True, RESTORE_PENDING_STATUS)
        self._restore_pending = True
        # - 목록을 나열하는 첫 알림 전까지도 확정 막대를 보여 무한 진행으로 멈추지 않게 함
        self._set_progress(0, f"0%, {format_remaining(None)}", "")
        # - 판정과 이어지는 분석이 같은 범위를 보도록 스캔 제외 폴더를 그대로 넘김
        self._resolver.start(
            clf.root_dir,
            recursive=clf.recursive,
            excluded_dirnames=clf.service.excluded_dirnames,
        )

    def _discard_pending_restore(self) -> None:
        """분석 기록이 없는 폴더로 옮겨 갔을 때 앞선 판정을 버리고 복원이 켠 바쁨 상태를 해제

        - 앞선 폴더의 판정 결과가 늦게 도착해 이 폴더 화면을 덮지 않도록 세대를 올려 무효화
        """
        self._resolver.invalidate()
        if self._restore_pending:
            self._restore_pending = False
            self._set_busy(False, "")

    def cancel(self) -> None:
        """진행 중인 판정 취소"""
        self._resolver.cancel()

    def apply_resolved(self, stored: object) -> None:
        """판정 결과를 적용: 이전 형식이 있으면 저장 결과 표시, 없으면 기존 방식으로 복원 분석"""
        # - 판정 대기 중 사용자가 시작한 작업이 있으면 그 작업이 바쁨 상태를 관리하므로 건드리지 않음
        if self._tasks.is_running():
            return
        clf = self._session.load.classifier
        if not isinstance(stored, StoredRows) or clf is None:
            self._clear_restore_state()
            return
        # - 폴더를 바꾼 뒤 늦게 도착한 다른 범위의 결과는 무시해 이 화면을 덮지 않음
        if not self._scope_matches(stored, clf):
            self._clear_restore_state()
            return
        if stored.legacy_names:
            # - 저장 결과만 보여 주고 다시 분석은 사용자가 시작(몰래 대량 재분석하지 않음)
            started = time.monotonic()
            notice = self._session.load.install_stored_rows(stored, self._session.state)
            self._restore_pending = False
            self._set_busy(False, "")
            self._set_status(notice.text, notice.tooltip)
            self._re_evaluate()
            logger.info("%s", format_restore_finished(len(stored.rows), time.monotonic() - started))
            return
        self._apply_filters(clf)
        task = ClassifierWorker.TASK_ANALYZE_FULL if stored.include_keyframe else ClassifierWorker.TASK_ANALYZE_FAST
        # - 판정 0..60% 다음 평가 60..100%로 이어 붙여 단일 흐름에서 막대가 뒤로 가지 않게 함
        self._tasks.launch(
            clf,
            task,
            label=RESTORE_LABEL,
            prescan=stored,
            restore=True,
            progress_range=RESTORE_EVALUATION_RANGE,
        )

    @staticmethod
    def _scope_matches(stored: StoredRows, clf: ClassifierSession) -> bool:
        """판정 결과의 범위가 지금 화면의 작업 폴더, 하위 폴더 포함 여부와 같은지 확인"""
        scope = stored.scope
        if scope is None:
            return True
        return (
            root_scope_key(scope.root_dir) == root_scope_key(clf.root_dir)
            and scope.recursive == clf.recursive
        )

    def _clear_restore_state(self) -> None:
        """복원 대기 상태(상태 문구, 복원이 켠 바쁨 표시)를 해제하고 복원 결과가 없음을 알림"""
        self._set_status("", "")
        self._restore_pending = False
        self._set_busy(False, "")
        self._notify_no_report()

    def _notify_no_report(self) -> None:
        """분석 리포트가 적용되지 않는 복원 종결을 호출자에게 알림"""
        if self._on_no_report is not None:
            self._on_no_report()

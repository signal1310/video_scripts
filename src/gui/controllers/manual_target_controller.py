"""선택 영상의 출력 해상도, 크기 조절 방식 직접 지정과 모두 해제 요청을 재평가, 저장, 되돌리기 기록에 연결하는 컨트롤러 모듈"""

from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtWidgets import QMessageBox, QWidget

from src.core.models import VideoEvaluation
from src.core.resolution_tiers import (
    BITRATE_FIT_KEY,
    ENCODE_DESIGNATION_KEY,
    ENCODE_EXCLUDE_KEY,
    RESOLUTION_TIER_BY_KEY,
    ResolutionTier,
)
from src.core.settings.undo_history import UndoableSnapshot
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.controllers.shortcuts_controller import manual_target_history_label, manual_target_label
from src.gui.menus.manual_target_menu import is_manual_target_blocked
from src.gui.menus.scale_algorithm_menu import scale_algorithm_history_label, scale_algorithm_label
from src.gui.table.video_table_view import VideoTableView

_CLEAR_ALL_HISTORY_LABEL: str = "직접 지정 모두 해제"
_FRAME_CANDIDATES_HISTORY_LABEL: str = "화질 분석 후보 적용"
_FRAME_CANDIDATES_NOTICE: str = "선택 {count}개 영상에 화질 분석 후보를 적용했습니다."
_FRAME_CANDIDATES_NONE: str = "선택한 영상에 화질 분석 축소 후보가 없습니다."
_CLEAR_CONFIRM_TITLE: str = "직접 지정 해제"
_APPLIED_NOTICE: str = "선택 {count}개 영상 출력 해상도 지정: {label}"
_SKIPPED_SUFFIX: str = " (제외 {skipped}개)"
# - 크기 조절 방식 지정은 예외, HDR 행에도 저장하므로 출력 해상도처럼 제외하지 않음
SCALE_ALGORITHM_APPLIED_NOTICE: str = "선택 {count}개 영상 크기 조절 방식 지정: {label}"


@dataclass(frozen=True)
class ManualTargetHost:
    """컨트롤러가 메인 창에서 받는 의존성 묶음, 되돌리기 기록은 지연 호출로 받아 순환 참조를 피함"""

    parent: QWidget
    session: SessionCoordinator
    table_view: VideoTableView
    is_busy: Callable[[], bool]
    re_evaluate: Callable[[Callable[[], None]], None]
    capture_state: Callable[[], UndoableSnapshot]
    record_change: Callable[[str, UndoableSnapshot], None]
    notify: Callable[[str], None]
    reload_frame_analysis: Callable[[], None]


def _pending_output_tiers(value: str | None, targets: list[str]) -> dict[str, ResolutionTier | None]:
    """직접 지정 값으로 바로 보여 줄 출력 해상도, 자동 판정과 비트레이트 맞춤은 재평가 결과를 기다리므로 빈 맵"""
    if value is None or value == BITRATE_FIT_KEY:
        return {}
    tier = RESOLUTION_TIER_BY_KEY.get(value)
    return {name: tier for name in targets}


class ManualTargetController:
    """출력 해상도 직접 지정 요청을 처리하는 컨트롤러, 메뉴, 우클릭 메뉴, 단축키가 같은 진입점을 거침"""

    def __init__(self, host: ManualTargetHost) -> None:
        self._host = host

    def request(self, evals: list[VideoEvaluation], value: str | None) -> bool:
        """선택 영상에 출력 해상도를 지정하거나 자동으로 되돌리고, 재분석 없이 다시 평가

        - 작업 중이거나 지정할 영상이 없으면 아무 것도 하지 않고 거짓
        - 인코딩 지정, 인코딩 제외는 토글로, 선택 행이 모두 그 값이면 해제 요청으로 바꿈
        """
        host = self._host
        # - 규격, 축소 안 함 지정은 예외, HDR 행에 저장하지 않아 나중에 예외를 풀어도 되살아나지 않게 함. 자동은 옛 값을 풀도록 모든 행에 적용
        targets = [
            ev.video.filename
            for ev in evals
            if value is None or not is_manual_target_blocked(ev)
        ]
        if host.is_busy() or not targets:
            return False
        if value in (ENCODE_DESIGNATION_KEY, ENCODE_EXCLUDE_KEY):
            open_evals = [ev for ev in evals if not is_manual_target_blocked(ev)]
            if open_evals and all(ev.manual_target == value for ev in open_evals):
                value = None
        selected = host.table_view.get_selected_filenames()
        before = host.capture_state()
        host.table_view.table_model.set_pending_output_tiers(_pending_output_tiers(value, targets))
        host.session.apply_manual_targets(targets, value)
        host.re_evaluate(lambda: host.table_view.select_filenames(selected))
        host.record_change(manual_target_history_label(value, len(targets)), before)
        notice = _APPLIED_NOTICE.format(count=len(evals), label=manual_target_label(value))
        skipped = len(evals) - len(targets)
        host.notify(notice + (_SKIPPED_SUFFIX.format(skipped=skipped) if skipped else ""))
        return True

    def set_frame_analysis_min_tier(self, min_tier: str) -> None:
        """헤더 팝업의 화질 분석 측정 대상 변경을 설정에 저장하고 되돌리기 기록에 남김"""
        host = self._host
        before = host.capture_state()
        host.session.apply_frame_min_tier(min_tier)
        host.record_change("화질 분석 대상 해상도", before)

    def request_scale_algorithm(self, evals: list[VideoEvaluation], value: str | None) -> bool:
        """선택 영상에 크기 조절 방식을 지정하거나 자동으로 되돌리고, 재분석 없이 다시 평가

        - 작업 중이거나 지정할 영상이 없으면 아무 것도 하지 않고 거짓
        - 지정은 예외, HDR 행에도 저장하고, 자동은 모든 행의 지정을 풀어 설정의 전역 방식으로 되돌림
        """
        host = self._host
        targets = [ev.video.filename for ev in evals]
        if host.is_busy() or not targets:
            return False
        selected = host.table_view.get_selected_filenames()
        before = host.capture_state()
        host.session.apply_scale_algorithm(targets, value)
        host.re_evaluate(lambda: host.table_view.select_filenames(selected))
        # - 지정이 바뀌면 그 영상의 화질 분석 캐시 버전이 달라지므로 표의 활성 화면과 축소 후보를 새 방식 측정값으로 다시 읽음
        host.reload_frame_analysis()
        host.record_change(scale_algorithm_history_label(value, len(targets)), before)
        notice = SCALE_ALGORITHM_APPLIED_NOTICE.format(
            count=len(targets), label=scale_algorithm_label(value)
        )
        host.notify(notice)
        return True

    def _designation_count(self) -> int:
        """현재 작업 폴더의 직접 지정 영상 수(출력 해상도 지정과 크기 조절 방식 지정의 합)"""
        classifier = self._host.session.classifier
        if classifier is None:
            return 0
        return len(classifier.manual_target_tiers) + len(classifier.scale_algorithms)

    def apply_candidates(self, evals: list[VideoEvaluation]) -> None:
        """선택 영상마다 화질 분석 축소 후보 규격을 개별 적용하고, 후보가 없거나 차단된 행은 건너뜀"""
        host = self._host
        if host.is_busy() or not evals:
            return
        candidates = host.table_view.table_model.frame_candidates(evals)
        targets = [
            ev
            for ev in evals
            if ev.video.filename in candidates and not is_manual_target_blocked(ev)
        ]
        if not targets:
            host.notify(_FRAME_CANDIDATES_NONE)
            return
        selected = host.table_view.get_selected_filenames()
        before = host.capture_state()
        pending = {
            ev.video.filename: RESOLUTION_TIER_BY_KEY.get(candidates[ev.video.filename])
            for ev in targets
        }
        host.table_view.table_model.set_pending_output_tiers(pending)
        groups: dict[str, list[str]] = {}
        for ev in targets:
            groups.setdefault(candidates[ev.video.filename], []).append(ev.video.filename)
        for value, names in groups.items():
            host.session.apply_manual_targets(names, value)
        host.re_evaluate(lambda: host.table_view.select_filenames(selected))
        host.record_change(_FRAME_CANDIDATES_HISTORY_LABEL, before)
        skipped = len(evals) - len(targets)
        host.notify(
            _FRAME_CANDIDATES_NOTICE.format(count=len(targets))
            + (_SKIPPED_SUFFIX.format(skipped=skipped) if skipped else "")
        )

    def clear(self) -> None:
        """현재 작업 폴더의 직접 지정과 크기 조절 방식 지정을 확인 후 모두 해제, 지정이 없으면 묻지 않고 종료"""
        host = self._host
        if host.is_busy():
            return
        count = self._designation_count()
        if count == 0 or not self._confirm_clear(count):
            return
        classifier = host.session.classifier
        has_scale = classifier is not None and bool(classifier.scale_algorithms)
        selected = host.table_view.get_selected_filenames()
        before = host.capture_state()
        host.table_view.table_model.set_pending_output_tiers({})
        host.session.clear_manual_targets()
        host.session.clear_scale_algorithms()
        host.re_evaluate(lambda: host.table_view.select_filenames(selected))
        # - 지운 방식 지정 영상은 화질 분석 캐시 버전이 전역 방식으로 돌아가므로 표를 다시 읽음
        if has_scale:
            host.reload_frame_analysis()
        host.record_change(_CLEAR_ALL_HISTORY_LABEL, before)

    def _confirm_clear(self, count: int) -> bool:
        answer = QMessageBox.question(
            self._host.parent,
            _CLEAR_CONFIRM_TITLE,
            f"현재 작업 폴더에서 직접 지정한 출력 해상도, 크기 조절 방식, 인코딩 지정, 인코딩 제외 {count}개를 모두 해제할까요?\n"
            "해제한 영상은 자동 판정과 설정의 크기 조절 방식으로 돌아갑니다. (되돌리기로 다시 복구할 수 있습니다.)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

"""화질 분석 결과의 표시 상태를 소유하는 협력 객체

- 캐시 스냅샷 교체와 비우기, 진행 결과 표시, 표시 집합 적용, 확인 전 고정 대상 계산을 맡음
- 표에 넘기는 스냅샷과 신호 순서는 컨트롤러가 조율하던 동작을 그대로 지킴
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Protocol

from src.core.analysis.frame_analysis_runner import FrameAnalysisResult
from src.core.config import ClassifierConfig
from src.core.models import ActiveFrame, SummaryReport
from src.gui.controllers.frame_cache_loader import FrameCacheSnapshot
from src.gui.table.frame_analysis_columns import ACK_MANUAL, ACK_RESET
from src.service.frame_analysis.frame_analysis_service import (
    CropReviewStatus,
    FrameAnalysisRequest,
)


class FrameResultModel(Protocol):
    """결과 상태가 표에 반영할 때 쓰는 최소 모델 인터페이스"""

    def apply_frame_snapshot(
        self,
        results: Mapping[str, FrameAnalysisResult] | None = None,
        *,
        manual_vr: Iterable[str] | None = None,
        crop_excluded: Iterable[str] | None = None,
        manual_frames: Mapping[str, ActiveFrame] | None = None,
        review_flagged: Iterable[str] | None = None,
        vary_flagged: Iterable[str] | None = None,
    ) -> None:
        """캐시 스냅샷 한 벌을 한 번에 반영"""
        ...

    def set_frame_analysis_results(self, results: Mapping[str, FrameAnalysisResult]) -> None:
        """화질 분석 결과 전체를 바꿈"""
        ...

    def update_frame_analysis_results(self, partial: Mapping[str, FrameAnalysisResult]) -> None:
        """도착한 화질 분석 결과만 병합"""
        ...


class ReviewFlags:
    """아직 확인하지 않은 여백 확인 필요, 구간별 여백 차이 파일명 집합"""

    def __init__(self) -> None:
        self.review: frozenset[str] = frozenset()
        self.vary: frozenset[str] = frozenset()

    def set(self, review: frozenset[str], vary: frozenset[str]) -> None:
        """표시 집합 두 개를 그대로 교체(적재한 캐시 스냅샷 반영)"""
        self.review = review
        self.vary = vary

    def clear(self) -> None:
        """표시 집합을 모두 비움"""
        self.review = frozenset()
        self.vary = frozenset()

    def replace(self, statuses: Mapping[str, CropReviewStatus]) -> None:
        """서비스가 돌려준 상태에서 두 표시 집합을 다시 가름"""
        self.review = frozenset(name for name, status in statuses.items() if status.flagged)
        self.vary = frozenset(name for name, status in statuses.items() if status.margins_vary)

    def pinned(self, filenames: Iterable[str], *, kind: str) -> dict[str, str]:
        """표시 대상이던 영상의 확인 방법만 골라 칩 필터 고정 목록을 만듦

        - 확인 처리 뒤에는 표시가 풀리므로, 바꾸기 전에 계산한 표시 집합을 기준으로 판단
        """
        return {
            name: kind
            for name in filenames
            if name in self.review or name in self.vary
        }


def acknowledgement_kind(frame: ActiveFrame | None) -> str:
    """사용자가 고른 조치의 확인 방법(직접 지정/자동 감지로 되돌리기)"""
    return ACK_RESET if frame is None else ACK_MANUAL


class FrameResultState:
    """표에 표시하는 화질 분석 결과와 여백 확인 표시의 소유자"""

    def __init__(
        self,
        *,
        model: FrameResultModel,
        add_sticky: Callable[[Mapping[str, str]], None],
        sticky_provider: Callable[[], Mapping[str, str]],
        show_columns: Callable[[bool], None],
        report_provider: Callable[[], SummaryReport | None],
        config_provider: Callable[[], ClassifierConfig],
        statuses_provider: Callable[
            [list[FrameAnalysisRequest], ClassifierConfig], Mapping[str, CropReviewStatus]
        ],
    ) -> None:
        self._model = model
        self._add_sticky = add_sticky
        self._sticky_provider = sticky_provider
        self._show_columns = show_columns
        self._report_provider = report_provider
        self._config_provider = config_provider
        self._statuses_provider = statuses_provider
        # - 여백 확인 표시를 셀 때 쓰는 리포트 전체 요청. 파일 식별 값 조회(os.stat)를 묶음 주기마다 되풀이하지 않도록 보관
        self.report_requests: list[FrameAnalysisRequest] = []
        # - 적재한 리포트 전체 요청의 작업 폴더. 다른 폴더의 요청을 실행 시작에 재사용하지 않으려고 기억
        self.report_root: str = ""
        self.results: dict[str, FrameAnalysisResult] = {}
        # - 마지막으로 계산한 여백 확인 필요와 구간별 여백 차이 표시
        self.flags = ReviewFlags()
        # - 마지막으로 표에 넘긴 표시 집합. 같은 값을 다시 넘겨 표를 헛되이 다시 그리지 않도록 비교
        self.applied_flags: tuple[frozenset[str], frozenset[str]] | None = None
        # - 이미 열을 보인 (작업 폴더, 감지 전용) 조합
        self.shown_roots: set[tuple[str, bool]] = set()

    def clear(self) -> None:
        """표에 반영했던 캐시 결과와 영상별 지정을 지움(칩 개수는 표 반영 뒤의 갱신에 맡김)"""
        self.report_requests = []
        self.report_root = ""
        self.results = {}
        self.flags.clear()
        self.applied_flags = None
        self._model.apply_frame_snapshot(
            {}, manual_vr=(), crop_excluded=(), manual_frames={}
        )

    def apply_snapshot(self, snapshot: FrameCacheSnapshot) -> list[FrameAnalysisRequest]:
        """캐시 적재 결과를 한 벌로 반영하고 실행 목록에 쓸 요청 사본을 돌려줌

        - 항목을 따로 반영하면 열마다 신호가 겹쳐 같은 행 구간을 다시 그리므로 스냅샷 한 벌로 묶어 넘김
        - 전체 요청과 실행 배치 요청이 같은 목록을 공유하지 않도록 사본을 돌려줌
        """
        self.report_requests = snapshot.requests
        self.report_root = snapshot.root_dir
        self.results = snapshot.results
        self.flags.set(snapshot.review_flagged, snapshot.vary_flagged)
        # - 표시 집합은 아래 `apply_review_flags`가 한 번만 넘기도록 여기서는 넣지 않음
        self._model.apply_frame_snapshot(
            snapshot.results,
            manual_vr=snapshot.manual_vr,
            crop_excluded=snapshot.crop_excluded,
            manual_frames=snapshot.manual_frames,
        )
        self.apply_review_flags()
        return list(snapshot.requests)

    def show_partial(self, partial: Mapping[str, FrameAnalysisResult]) -> None:
        """도착한 진행 결과만 표에 병합 표시"""
        self._model.update_frame_analysis_results(partial)

    def merge_finished(self, results: Mapping[str, FrameAnalysisResult]) -> None:
        """실행이 끝난 뒤 도착한 결과를 기존 결과에 합침"""
        merged = dict(self.results)
        merged.update(results)
        self.results = merged

    def remove(self, filename: str) -> None:
        """영상 한 개의 결과를 지움(다음 분석에서 다시 측정하도록)"""
        self.results.pop(filename, None)

    def result(self, filename: str) -> FrameAnalysisResult | None:
        """영상 한 개의 마지막 결과"""
        return self.results.get(filename)

    def apply_designations(
        self,
        *,
        manual_vr: Iterable[str] | None = None,
        crop_excluded: Iterable[str] | None = None,
        manual_frames: Mapping[str, ActiveFrame] | None = None,
    ) -> None:
        """영상별 지정(수동 VR 보호, 잘라내기 제외, 직접 지정 활성 화면)의 표 체크 상태를 반영"""
        self._model.apply_frame_snapshot(
            manual_vr=manual_vr,
            crop_excluded=crop_excluded,
            manual_frames=manual_frames,
        )

    def pin_for_acknowledgement(self, filenames: Iterable[str], *, kind: str) -> None:
        """칩 필터가 켜져 있으면 확인할 행을 확인 방법과 함께 먼저 고정

        - 아직 표시 집합에 남은 행과 이미 고정되어 표시 집합에서 빠진 행을 모두 다시 고정해
          두 단계 조치나 재조정에서도 확인 방법이 최신 조치를 따르게 함
        - 칩이 모두 꺼져 있으면 고정하지 않아 확인한 행이 바로 표에서 빠짐
        """
        names = list(filenames)
        targets = self.flags.pinned(names, kind=kind)
        sticky = self._sticky_provider()
        targets.update({name: kind for name in names if name and name in sticky})
        if targets:
            self._add_sticky(targets)

    def apply_results(self) -> None:
        """저장한 결과 전체와 표시 집합을 표에 반영"""
        self._model.set_frame_analysis_results(self.results)
        self.apply_review_flags()

    def apply_review_flags(self) -> None:
        """여백 확인 필요, 구간별 여백 차이 표시 집합을 마지막으로 계산한 값으로 반영

        - 표는 같은 집합이면 신호를 내지 않으므로 반복 적용이 다시 그리기를 일으키지 않음
        """
        current = (self.flags.review, self.flags.vary)
        if current != self.applied_flags:
            # - 표시 집합이 그대로면 표에 다시 넘기지 않아 같은 행 구간을 두 번 그리지 않음
            self.applied_flags = current
            self._model.apply_frame_snapshot(
                review_flagged=current[0], vary_flagged=current[1]
            )

    def refresh_review_flags(self) -> None:
        """여백 확인 필요와 구간별 여백 차이 표시를 지금 캐시와 설정으로 다시 계산

        - 적재한 요청의 내용 지문을 그대로 써 캐시 조회만 하고 파일을 다시 읽지 않음
        - 실행 대상이 일부만 분석돼도 표의 나머지 영상 표시가 사라지지 않도록 적재한 리포트 전체를 기준으로 셈
        - 확인 처리로 풀린 표시는 두 집합에서 함께 빠져 두 칩 개수가 같은 시점에 줄어듦
        """
        report = self._report_provider()
        if (
            report is None
            or not self.report_requests
            or report.root_dir != self.report_root
        ):
            self.flags.clear()
        else:
            statuses = self._statuses_provider(
                self.report_requests, self._config_provider()
            )
            self.flags.replace(statuses)
        self.apply_review_flags()

    def maybe_show_columns(self, crop_only: bool) -> None:
        """결과가 있고 아직 이 조합에서 열을 보이지 않았으면 결과 열을 한 번만 펼침"""
        report = self._report_provider()
        key = ("" if report is None else report.root_dir, crop_only)
        if not self.results or report is None or key in self.shown_roots:
            return
        self.shown_roots.add(key)
        self._show_columns(crop_only)

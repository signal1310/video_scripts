"""화질 분석 컨트롤러와 최소 규격 선택을 메인 창에 잇는 상태 없는 배선 모듈

- 실행 상태는 `frame_analysis_controller`가 소유하고 이 모듈은 창과 신호 연결만 맡음
- 두 곳이 같은 최소 규격 목록과 추정 문구를 써야 하므로 최소 규격 배선을 한 함수로 모음
- 규격이 바뀌면 수동 대상 컨트롤러에 먼저 알린 뒤 두 UI 표기를 맞춤
"""

from collections.abc import Callable
from typing import Protocol

from src.core.config import ClassifierConfig
from src.core.models import SummaryReport
from src.gui.controllers.frame_analysis_controller import (
    FrameAnalysisController,
    FrameAnalysisHost,
)
from src.gui.controllers.manual_target_controller import ManualTargetController
from src.gui.menus.menu_bar import MainMenuController
from src.gui.table.column_history import ColumnHistoryRecorder
from src.gui.table.frame_analysis_columns import (
    ACTIVE_FRAME_COLUMN,
    DOWNSCALE_CANDIDATE_COLUMN,
)
from src.gui.table.table_context_menu import set_row_frame_analysis_opener
from src.gui.table.video_table_view import VideoTableView
from src.gui.widgets.filter_bar import FilterTuningBar
from src.gui.widgets.footer_bar import FooterBar
from src.gui.widgets.header_bar import HeaderBar
from src.service.analysis_store import open_default_store
from src.service.frame_analysis.frame_analysis_store import FrameAnalysisStore
from src.service.session import ClassifierSession


class MinTierOverlay(Protocol):
    """빈 상태 안내가 제공하는 최소 규격 선택 인터페이스"""

    frame_min_tier_changed: object

    def set_estimate_provider(self, provider: Callable[[str], str]) -> None:
        """팝업 추정 문구 공급자 연결"""
        ...

    def set_min_tier_provider(self, provider: Callable[[], str]) -> None:
        """지금 최소 규격을 돌려줄 공급자 연결"""
        ...

    def set_frame_min_tier(self, tier_key: str) -> None:
        """최소 규격 표기 반영"""
        ...


def _min_tier_overlay(empty_overlay: object) -> MinTierOverlay | None:
    """빈 상태 안내 인터페이스를 갖춘 객체만 골라 반환

    - 표 위젯이 아직 빈 상태 안내를 만들지 않았으면 None
    - isinstance로 실제 위젯에 의존하지 않고 필요한 메서드와 신호를 갖췄는지로 판단
    """
    if empty_overlay is None:
        return None
    required = ("set_estimate_provider", "set_min_tier_provider", "set_frame_min_tier")
    if not all(hasattr(empty_overlay, name) for name in required):
        return None
    if not hasattr(empty_overlay, "frame_min_tier_changed"):
        return None
    return empty_overlay  # type: ignore[return-value]


def attach_frame_min_tier(
    header: HeaderBar,
    empty_overlay: object,
    manual_targets: ManualTargetController,
    *,
    config_tier: Callable[[], str],
    estimate_text: Callable[[str], str],
) -> None:
    """머리글과 빈 상태 안내의 최소 규격 선택을 수동 대상 컨트롤러와 같은 값으로 맞춤"""
    overlay = _min_tier_overlay(empty_overlay)

    def on_tier_changed(tier_key: str) -> None:
        manual_targets.set_frame_analysis_min_tier(tier_key)
        header.set_frame_min_tier(tier_key)
        if overlay is not None:
            overlay.set_frame_min_tier(tier_key)

    header.split_analyze.set_estimate_provider(estimate_text)
    header.set_min_tier_provider(config_tier)
    header.set_frame_min_tier(config_tier())
    header.frame_min_tier_changed.connect(on_tier_changed)
    if overlay is not None:
        overlay.set_estimate_provider(estimate_text)
        overlay.set_min_tier_provider(config_tier)
        overlay.set_frame_min_tier(config_tier())
        overlay.frame_min_tier_changed.connect(on_tier_changed)  # type: ignore[attr-defined]


class FrameAnalysisWindow(Protocol):
    """화질 분석 컨트롤러를 붙이는 메인 창의 공개 인터페이스"""

    table_view: VideoTableView
    footer_bar: FooterBar
    menu: MainMenuController
    manual_targets: ManualTargetController
    column_history: ColumnHistoryRecorder
    header_bar: HeaderBar
    filter_bar: FilterTuningBar

    @property
    def current_report(self) -> SummaryReport | None:
        """가장 최근에 적용한 요약 리포트"""
        ...

    @property
    def classifier(self) -> ClassifierSession | None:
        """현재 분류 세션"""
        ...

    def set_status_text(self, text: str, tooltip: str = "") -> None:
        """하단 상태 줄 문구 설정"""
        ...

    def start_analyze(self, include_keyframe: bool = True) -> None:
        """빠른 분석 또는 정밀 분석 백그라운드 작업 시작"""
        ...

    def sync_preset(self) -> None:
        """표의 숨김 열이 바뀐 뒤 필터 바 라벨과 보기 메뉴 열 프리셋 체크를 다시 맞춤"""
        ...


def attach_frame_analysis(
    window: FrameAnalysisWindow,
    re_evaluate: Callable[[Callable[[], None]], None],
    is_busy: Callable[[], bool],
    *,
    on_running_changed: Callable[[], None] | None = None,
) -> FrameAnalysisController:
    """메인 창에 화질 분석 컨트롤러를 만들어 메뉴, 하단 취소, 우클릭 요청을 연결"""
    default_store = open_default_store()
    try:
        store = FrameAnalysisStore(default_store.db_path)
    finally:
        default_store.close()

    def show_columns(crop_only: bool) -> None:
        # - 분석 결과에 따른 자동 표시는 사용자 열 표시 변경이 아니므로 실행 취소 기록을 남기지 않음
        columns = (ACTIVE_FRAME_COLUMN,) if crop_only else (ACTIVE_FRAME_COLUMN, DOWNSCALE_CANDIDATE_COLUMN)
        for col in columns:
            if window.table_view.isColumnHidden(col):
                window.table_view.setColumnHidden(col, False)
        # - 자동으로 연 열 때문에 프리셋 라벨과 보기 메뉴 체크가 어긋나지 않도록 다시 맞춤
        window.sync_preset()

    def config_provider() -> ClassifierConfig:
        classifier = window.classifier
        return classifier.config if classifier is not None else ClassifierConfig()

    def _start_meta_analysis(include_keyframe: bool) -> bool:
        window.start_analyze(include_keyframe=include_keyframe)
        return is_busy()

    host = FrameAnalysisHost(
        parent=window.table_view,
        table_view=window.table_view,
        footer=window.footer_bar,
        menu=window.menu,
        filter_bar=window.filter_bar,
        report_provider=lambda: window.current_report,
        config_provider=config_provider,
        classifier_provider=lambda: window.classifier,
        start_analysis=_start_meta_analysis,
        is_busy=is_busy,
        re_evaluate=re_evaluate,
        apply_candidates=window.manual_targets.apply_candidates,
        show_columns=show_columns,
        notify=window.set_status_text,
        on_running_changed=on_running_changed,
    )
    controller = FrameAnalysisController(host, store)
    host.table_view.table_model.set_frame_action_handlers(
        apply_candidates=controller.apply_candidates,
        toggle_vr=controller.toggle_manual_vr,
        toggle_crop_exclusion=controller.toggle_crop_exclusion,
        set_manual_active_frame=controller.set_manual_active_frame,
    )
    window.menu.act_frame_selected.triggered.connect(controller.analyze_selected)
    window.menu.act_frame_all.triggered.connect(controller.run_frame_mode)
    window.menu.act_crop_selected.triggered.connect(controller.detect_crop_selected)
    window.menu.act_crop_all.triggered.connect(controller.detect_crop_all)
    window.menu.act_cancel.triggered.connect(controller.cancel)
    attach_frame_min_tier(
        window.header_bar,
        getattr(window.table_view, "empty_overlay", None),
        window.manual_targets,
        config_tier=lambda: config_provider().encode.frame_analysis_min_tier,
        estimate_text=controller.analysis_estimate_text,
    )
    set_row_frame_analysis_opener(controller.analyze_evaluations)
    window.footer_bar.frame_analysis_cancel_requested.connect(controller.cancel)
    window.footer_bar.destroyed.connect(controller.shutdown)
    window.footer_bar.destroyed.connect(lambda: set_row_frame_analysis_opener(None))
    return controller


__all__ = [
    "FrameAnalysisWindow",
    "MinTierOverlay",
    "attach_frame_analysis",
    "attach_frame_min_tier",
]

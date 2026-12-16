"""인코딩 시작 준비: 판정 결과에서 대상을 고르고, 시작 전 브리핑 계획과 시작 항목 상태를 만드는 모듈

- 세션, 이력 저장소, 판정 결과 조회, 분석 여부 확인을 소유하고 호출 시점의 값을 읽음
- 이전 결과 폐기 기록과 원본이 같은 영상은 대상에서 빼고, FFmpeg 능력은 실행 파일 경로별로 한 번만 확인함
- 실행 중 여부와 배치 보유 여부는 호출자가 넘김(진행 창과 실행 컨트롤러는 조정자의 소유)
"""

import os
from collections.abc import Callable, Sequence

from src.core.config import ClassifierConfig
from src.core.encode.encode_impact import parse_stream_summary_layout, summarize_encode_impact
from src.core.encode.encode_start_state import StartState, evaluate_start_state
from src.core.encode.encoder_trial import SHARED_ENCODER_TRIAL_CACHE, check_encoder
from src.core.encode.ffmpeg_capability import FfmpegCapability, probe_ffmpeg_capability
from src.core.encoder_specs import get_encode_codec_family, get_encode_codec_label
from src.core.models import SummaryReport, VideoEvaluation
from src.core.workspace_paths import resolve_source_filepath, split_logical_filename
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.encode.encode_summary_view import EncodeStartPlan
from src.service.encode.encode_history import EncodeHistory
from src.service.encode.encode_job import EncodeSettings, settings_with_batch_dirname
from src.service.encode.encode_previous_discard import find_previous_discards
from src.service.frame_analysis.frame_analysis_store import FrameAnalysisStore


class EncodeStartPlanner:
    """인코딩 대상 선택, 시작 전 브리핑 계획, 시작 항목 상태 계산의 소유자

    - 이력 저장소는 이전 폐기 기록과 대상 제외 판정에만 쓰고, DB 파일 경로는 그 기록 존재 확인에 씀
    - 판정 결과 조회 함수는 메뉴 연결 때 set_report_source로 받으며, 등록 전에는 결과가 없는 것으로 봄
    """

    def __init__(
        self,
        session: SessionCoordinator,
        is_analysis_busy: Callable[[], bool],
        history: EncodeHistory,
        db_path: str,
    ) -> None:
        self._session: SessionCoordinator = session
        self._is_analysis_busy: Callable[[], bool] = is_analysis_busy
        self._history: EncodeHistory = history
        self._db_path: str = db_path
        self._get_report: Callable[[], SummaryReport | None] | None = None
        self._capability_cache: tuple[str, FfmpegCapability] | None = None

    @property
    def session(self) -> SessionCoordinator:
        """시작 준비가 읽는 세션. 실행 컨트롤러와 창 배선도 같은 세션을 씀"""
        return self._session

    @property
    def history(self) -> EncodeHistory:
        """이어서 인코딩과 완료 정리가 함께 쓰는 인코딩 이력 저장소"""
        return self._history

    @property
    def analysis_busy(self) -> bool:
        """분석이 실행 중인지. 시작 항목 상태와 이어서 인코딩 확인 연기 판단에 씀"""
        return self._is_analysis_busy()

    def set_report_source(self, get_report: Callable[[], SummaryReport | None]) -> None:
        """판정 결과 조회 함수를 등록. 등록 전에는 판정 결과가 없는 것으로 봄"""
        self._get_report = get_report

    def current_report(self) -> SummaryReport | None:
        """지금 판정 결과. 조회 함수를 등록하기 전에는 없음"""
        return self._get_report() if self._get_report is not None else None

    def previous_discard_paths(self, evaluations: Sequence[VideoEvaluation], root_dir: str) -> frozenset[str]:
        """이전 결과 폐기 기록과 원본이 같아 인코딩 대상에서 뺄 경로. 기록 DB 파일이 없으면 기록이 없는 것으로 봄"""
        if not os.path.exists(self._db_path):
            return frozenset()
        encoder = EncodeSettings.from_config(self._config()).encoder
        return find_previous_discards(evaluations, root_dir, self._history.discarded_facts(), encoder)

    def targets(self, report: SummaryReport) -> list[VideoEvaluation]:
        """인코딩 대상 판정. 이전 결과 폐기 기록과 원본이 같은 영상은 뺌"""
        candidates = [ev for ev in report.evaluations if ev.is_encode_target]
        excluded = self.previous_discard_paths(candidates, report.root_dir)
        return [
            ev
            for ev in candidates
            if resolve_source_filepath(report.root_dir, ev.video.filename) not in excluded
        ]

    def output_dirname(self) -> str:
        """별도 폴더에 저장할 때 쓸 결과 하위 폴더 이름(설정 값)"""
        return EncodeSettings.from_config(self._config()).output_dirname

    def scale_algorithm_for(self, filename: str) -> str:
        """영상 한 개의 축소 보간 방식. 영상별 지정이 없으면 전역 설정을 씀(배치와 같은 기준)"""
        classifier = self._session.classifier
        if classifier is None:
            return self._config().encode.scale_algorithm
        return classifier.effective_scale_algorithm(filename)

    def build_plan(
        self, report: SummaryReport, targets: Sequence[VideoEvaluation] | None = None
    ) -> EncodeStartPlan | None:
        """현재 판정 결과와 설정으로 시작 전 브리핑 값을 만듦. 대상이 없으면 None

        - targets를 주면 그 목록만 브리핑에 넣음(창에서 제외한 영상을 뺀 목록)
        """
        selected = list(self.targets(report)) if targets is None else list(targets)
        if not selected:
            return None
        config = self._config()
        # - 브리핑과 시작이 같은 배치 하위 폴더 이름을 쓰도록 여기서 한 번 정해 계획에 담음
        settings = settings_with_batch_dirname(
            EncodeSettings.from_config(config),
            batch_subdir=config.execution.batch_subdir,
            baseline_cq=config.encode.baseline_cq,
            root_dirs=(split_logical_filename(report.root_dir, ev.video.filename)[0] for ev in selected),
            exists=os.path.exists,
        )
        summary = summarize_encode_impact(
            selected,
            settings.container_policy,
            get_encode_codec_family(settings.encoder),
            self._vr_filenames(selected, report.root_dir),
        )
        return EncodeStartPlan(
            evaluations=tuple(selected),
            paths=tuple(resolve_source_filepath(report.root_dir, ev.video.filename) for ev in selected),
            summary=summary,
            settings=settings,
            root_dir=report.root_dir,
            target_codec_label=get_encode_codec_label(settings.encoder),
            baseline_quality=config.encode.baseline_cq,
        )

    def has_new_targets(self) -> bool:
        """지금 판정 결과에 새 인코딩 대상이 있는지"""
        report = self.current_report()
        return report is not None and bool(self.targets(report))

    def check(self, encode_running: bool, has_batch: bool) -> tuple[StartState, int]:
        """현재 조건의 시작 항목 상태와 그 계산에 쓴 인코딩 대상 수

        - FFmpeg 확인은 경로별로 한 번만 하고, 인코더는 공유 시험 캐시를 씀
        - 대상 수는 상태 계산에서 이미 세므로 호출자가 헤더 배지에 그대로 넘김
        """
        config = self._config()
        capability = self._capability(config.execution.ffmpeg_path)
        report = self.current_report()
        targets = self.targets(report) if report is not None else []
        encoder = (
            check_encoder(capability, config.encode.encode_codec, SHARED_ENCODER_TRIAL_CACHE)
            if capability.usable
            else None
        )
        state = evaluate_start_state(
            analysis_busy=self._is_analysis_busy(),
            encode_running=encode_running,
            has_targets=bool(targets),
            capability=capability,
            encoder=encoder,
            has_batch=has_batch,
        )
        return state, len(targets)

    def _config(self) -> ClassifierConfig:
        """호출 시점의 세션 설정"""
        return self._session.state.to_classifier_config()

    def _capability(self, path: str) -> FfmpegCapability:
        """FFmpeg 능력은 실행 파일 경로별로 한 번만 확인하고 같은 경로면 다시 실행하지 않음"""
        cached = self._capability_cache
        if cached is not None and cached[0] == path:
            return cached[1]
        capability = probe_ffmpeg_capability(path)
        self._capability_cache = (path, capability)
        return capability

    def _vr_filenames(self, targets: Sequence[VideoEvaluation], root_dir: str) -> frozenset[str]:
        """VR 부가 정보가 있거나 수동 보호한 영상 파일명 집합(MP4 출력 시 입체 정보 소실 안내용)"""
        store = FrameAnalysisStore(self._db_path)
        try:
            paths = [resolve_source_filepath(root_dir, ev.video.filename) for ev in targets]
            overrides = store.load_vr_overrides(paths)
        finally:
            store.close()
        names: set[str] = set()
        for ev, path in zip(targets, paths, strict=True):
            layout = parse_stream_summary_layout(ev.video.stream_summary)
            if (layout is not None and layout.is_vr) or path in overrides:
                names.add(ev.video.filename)
        return frozenset(names)

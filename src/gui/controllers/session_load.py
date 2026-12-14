"""시작 경로 결정과 분류 세션 생성, 경로 전환, 설정 교체 수명을 소유하는 모듈

- 시작 경로와 현재 분류 세션(initial_dir, classifier)의 유일한 소유자
- 설정 상태는 소유하지 않고 필요한 메서드가 AppState를 인자로 받음
- 외부 재동기화와 복원이 이 객체의 메서드에 묶여 폴더 전환 뒤에도 현재 분류기를 봄
"""

import logging
import os
from dataclasses import dataclass

from src.core.analysis.reanalysis_notice import build_reanalysis_notice_plan
from src.core.config import ClassifierConfig
from src.core.paths import set_root_dir
from src.core.settings.app_state import (
    AppState,
    load_app_state,
    record_recent_roots,
    resolve_effective_root_dir,
)
from src.core.workspace_paths import (
    are_all_valid_dirs,
    normalize_root_spec,
    parse_root_dirs,
)
from src.service.analysis_probe import StoredRows
from src.service.analysis_store import (
    load_manual_target_store,
    load_scale_algorithm_store,
    open_default_store,
)
from src.service.analysis_timing import MODE_FAST, MODE_FULL, average_seconds_per_item
from src.service.cache import DirSignature
from src.service.classifier_service import DirScanInputs
from src.service.session import ClassifierSession


def root_keys(spec: str) -> tuple[str, ...]:
    """작업 폴더 목록의 비교용 키(순서 포함)"""
    return tuple(os.path.normcase(os.path.abspath(path)) for path in parse_root_dirs(spec))


def resolve_initial_directory(
    classifier: ClassifierSession | None,
    initial_dir: str | None,
) -> str:
    """초기 분류기 인스턴스, 명시 인자, 또는 data/rootdir.txt 순으로 유효한 시작 경로를 결정"""
    if classifier is not None:
        return classifier.root_dir
    if initial_dir and are_all_valid_dirs(initial_dir):
        return normalize_root_spec(initial_dir)
    try:
        root = resolve_effective_root_dir()
        if root and are_all_valid_dirs(root):
            return normalize_root_spec(root)
    except Exception:
        logging.getLogger(__name__).debug("data/rootdir.txt 초기 경로 조회 생략", exc_info=True)
    return ""


def load_initial_state(classifier: ClassifierSession | None) -> AppState:
    """통합 설정 파일(data/config.json)을 로드하고, 기존 분류기 보유 시 해당 설정, 경로, 예외 규칙을 동기화"""
    state = load_app_state()
    # - 출력 해상도 직접 지정과 크기 조절 방식 지정은 전용 DB 테이블이 원본이며, 설정 파일의 옛 맵은 테이블 최초 생성 때만 옮김
    state.ui.manual_target_tiers = load_manual_target_store(state.ui.manual_target_tiers)
    state.ui.scale_algorithms = load_scale_algorithm_store()
    if classifier is not None:
        state.apply_classifier_config(classifier.config)
        state.paths.recent_dirs = record_recent_roots(
            state.paths.recent_dirs, classifier.root_dir
        )
        if classifier.exception_tokens:
            state.ui.exception_tokens = list(classifier.exception_tokens)
        if classifier.manual_target_store:
            state.ui.manual_target_tiers = classifier.manual_target_store
        if classifier.scale_algorithm_store:
            state.ui.scale_algorithms = classifier.scale_algorithm_store
    return state


def _build_classifier(
    root_dir: str,
    config: ClassifierConfig | None,
    exception_tokens: list[str] | None,
    *,
    recursive: bool = False,
) -> ClassifierSession:
    if config is None:
        state = load_app_state()
        cfg = state.to_classifier_config()
        tokens = exception_tokens if exception_tokens is not None else state.ui.exception_tokens
    else:
        cfg = config
        tokens = exception_tokens
    clf = ClassifierSession(root_dir=root_dir, config=cfg, store=open_default_store())
    if tokens is not None:
        clf.set_exception_tokens(tokens)
    clf.set_recursive(recursive)
    return clf


def bind_classifier_directory(
    current: ClassifierSession | None,
    target_dir: str,
    *,
    persist_rootdir: bool = False,
    config: ClassifierConfig | None = None,
    exception_tokens: list[str] | None = None,
    recursive: bool = False,
) -> tuple[ClassifierSession, bool]:
    """지정 경로(다중 경로 포함)에 맞는 분류 세션을 생성하거나 루트 경로를 전환하고 변경 여부를 반환"""
    norm_dir = normalize_root_spec(target_dir)

    if persist_rootdir:
        try:
            set_root_dir(norm_dir)
        except Exception:
            logging.getLogger(__name__).warning("data/rootdir.txt 경로 저장 실패", exc_info=True)

    if current is None:
        return _build_classifier(
            norm_dir, config, exception_tokens, recursive=recursive
        ), True

    changed = root_keys(current.root_dir) != root_keys(norm_dir)
    if changed:
        current.set_root_dir(norm_dir)
    return current, changed


def apply_settings_to_classifier(
    current: ClassifierSession | None,
    fallback_path: str,
    new_cfg: ClassifierConfig,
    new_root: str,
    *,
    exception_tokens: list[str] | None = None,
    recursive: bool = False,
) -> tuple[ClassifierSession | None, bool, str | None]:
    """환경설정 변경 사항(ClassifierConfig 및 작업 경로)을 분류기 세션에 반영

    (갱신된 분류기, 경로 변경 여부, 새 경로 문자열 또는 None) 반환
    """
    prev_root = current.root_dir if current is not None else fallback_path.strip()
    stripped_new = new_root.strip()
    if not stripped_new:
        root_cleared = bool(prev_root)
        return None, root_cleared, "" if root_cleared else None

    valid_new_root = normalize_root_spec(stripped_new) if are_all_valid_dirs(stripped_new) else None
    root_changed = bool(
        valid_new_root
        and (not prev_root or root_keys(prev_root) != root_keys(valid_new_root))
    )

    updated = current
    if updated is not None:
        # - 같은 작업 폴더면 디렉터리 시그니처를 다시 훑지 않음: 설정만 바꾼 편집에서 폴더를 다시 스캔하거나
        #   캐시를 잃어 재평가 결과가 사라지지 않게 함
        if valid_new_root is not None and root_keys(updated.root_dir) != root_keys(
            valid_new_root
        ):
            updated.set_root_dir(valid_new_root)
        updated.set_config(new_cfg)
    elif valid_new_root is not None:
        updated = _build_classifier(
            valid_new_root, new_cfg, exception_tokens, recursive=recursive
        )

    return updated, root_changed, valid_new_root


def create_initial_classifier(
    classifier: ClassifierSession | None,
    resolved_dir: str,
    app_state: AppState,
) -> ClassifierSession | None:
    """초기 분류기가 없고 유효한 시작 경로가 존재하면 상태 기반 분류 세션 인스턴스 생성"""
    if classifier is not None:
        return classifier
    if not resolved_dir or not are_all_valid_dirs(resolved_dir):
        return None
    return _build_classifier(
        resolved_dir,
        app_state.to_classifier_config(),
        app_state.ui.exception_tokens or None,
        recursive=app_state.ui.recursive_scan,
    )


@dataclass(frozen=True, slots=True)
class RestoreNotice:
    """복원 뒤 하단 안내 문구와 사유별 영상 수를 담은 툴팁 문구"""

    text: str
    tooltip: str


class SessionLoad:
    """시작 경로와 현재 분류 세션의 생성, 경로 전환, 설정 교체 수명을 소유"""

    def __init__(
        self,
        classifier: ClassifierSession | None,
        initial_dir: str | None,
    ) -> None:
        self.initial_dir: str = resolve_initial_directory(classifier, initial_dir)
        self.classifier: ClassifierSession | None = classifier

    def start(self, state: AppState) -> None:
        """초기 분류기를 준비하고 저장된 직접 지정 맵을 적용"""
        self.classifier = create_initial_classifier(self.classifier, self.initial_dir, state)
        self.attach_manual_targets(state)

    def attach_manual_targets(self, state: AppState) -> None:
        """저장된 출력 해상도 직접 지정 맵과 크기 조절 방식 지정 맵을 분류 세션에 적용"""
        if self.classifier is not None:
            self.classifier.set_manual_target_store(state.ui.manual_target_tiers)
            self.classifier.set_scale_algorithm_store(state.ui.scale_algorithms)

    def bind_directory(
        self, target_dir: str, *, persist_rootdir: bool, state: AppState
    ) -> bool:
        """지정 경로 기준으로 분류 세션을 준비하거나 루트를 전환하고 생성/전환 여부를 반환"""
        was_none = self.classifier is None
        self.classifier, changed = bind_classifier_directory(
            self.classifier,
            target_dir,
            persist_rootdir=persist_rootdir,
            config=state.to_classifier_config(),
            exception_tokens=state.ui.exception_tokens,
            recursive=state.ui.recursive_scan,
        )
        return was_none or changed

    def apply_settings(
        self,
        new_cfg: ClassifierConfig,
        new_root: str,
        fallback_path: str,
        state: AppState,
    ) -> tuple[bool, str | None]:
        """설정 확정 값을 분류 세션에 반영하고 바뀐 이전 인스턴스를 한 번만 닫음

        (경로 변경 여부, 새 경로 문자열 또는 None) 반환
        """
        previous = self.classifier
        self.classifier, root_changed, valid_new_root = apply_settings_to_classifier(
            previous,
            fallback_path,
            new_cfg,
            new_root,
            exception_tokens=state.ui.exception_tokens,
            recursive=state.ui.recursive_scan,
        )
        # - 분류기가 빠지거나 새로 만들어지면 이전 인스턴스의 DB 연결을 먼저 닫아 핸들이 남지 않게 함
        if previous is not None and previous is not self.classifier:
            previous.close()
        return root_changed, valid_new_root

    def external_scan_inputs(self) -> DirScanInputs | None:
        """외부 변경 점검 입력 복사본, 분류 세션이나 캐시가 없으면 None"""
        return self.classifier.service.external_scan_inputs() if self.classifier is not None else None

    def install_stored_rows(self, stored: StoredRows, state: AppState) -> RestoreNotice:
        """저장된 결과로 분류 캐시를 채우고(분석은 시작하지 않음) 분석 방식에 맞는 재분석 안내와 사유별 툴팁을 반환"""
        if self.classifier is None:
            return RestoreNotice("", "")
        self.classifier.service.install_stored_cache(stored)
        plan = build_reanalysis_notice_plan(
            stored.format_changed_count,
            stored.keyframe_missing_count,
            include_keyframe=(state.ui.analyze_mode == MODE_FULL),
            fast_sec_per_item=average_seconds_per_item(MODE_FAST),
            full_sec_per_item=average_seconds_per_item(MODE_FULL),
        )
        return RestoreNotice(plan.text, plan.tooltip)

    def prune_external(self, current: DirSignature) -> None:
        """삭제만 있는 외부 변경을 캐시에 반영"""
        if self.classifier is not None:
            self.classifier.service.prune_missing(current)

    def current_root_dir(self, fallback_path: str) -> str:
        """활성 분류기의 루트 경로 또는 fallback 경로 문자열 반환"""
        if self.classifier is not None:
            return self.classifier.root_dir
        return fallback_path.strip()

    def close(self) -> None:
        """분석 DB 연결을 닫아 창 종료 뒤 임시 폴더나 DB 파일 정리가 잠금에 막히지 않게 함"""
        if self.classifier is not None:
            self.classifier.close()

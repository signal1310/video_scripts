"""비-CUI 테스트와 스크립트가 쓰는 분류 세션 조립 도우미"""

from src.core.analysis.prober import CancelCheck, ProgressCallback
from src.core.config import ClassifierConfig
from src.core.exceptions import DomainFileNotFoundError, ErrorCode
from src.core.paths import get_rootdir_path
from src.core.settings.app_state import (
    AppState,
    ensure_default_config_files,
    resolve_effective_root_dir,
)
from src.service.analysis_store import (
    load_manual_target_store,
    load_scale_algorithm_store,
    open_default_store,
)
from src.service.session import ClassifierSession


def build_session(
    root_dir: str | None = None,
    config: ClassifierConfig | None = None,
    *,
    include_keyframe_interval: bool = False,
    on_progress: ProgressCallback = None,
    on_is_cancelled: CancelCheck = None,
    recursive: bool | None = None,
) -> ClassifierSession:
    """VideoClassifier와 같은 상태 파일 로드 규칙으로 분류 세션을 조립

    - root_dir가 없으면 data/rootdir.txt의 작업 폴더 기록을 쓰고, 없으면 도메인 예외 발생
    - config를 직접 넘기면 저장된 예외 토큰과 직접 지정, 크기 조절 방식 맵을 불러오지 않음
    """
    loaded_state: AppState | None = (
        ensure_default_config_files() if root_dir is None or config is None else None
    )
    if root_dir is not None:
        target_root = root_dir
    else:
        target_root = resolve_effective_root_dir()
        if not target_root:
            raise DomainFileNotFoundError(
                f"작업 폴더 경로가 지정되지 않았습니다: {get_rootdir_path()}",
                code=ErrorCode.ROOT_DIR_NOT_FOUND,
            )
    if config is not None:
        cfg = config
    elif loaded_state is not None:
        cfg = loaded_state.to_classifier_config()
    else:
        cfg = ClassifierConfig()
    session = ClassifierSession(
        target_root,
        cfg,
        on_progress=on_progress,
        on_is_cancelled=on_is_cancelled,
        store=open_default_store(),
    )
    session.service.include_keyframe = include_keyframe_interval
    if recursive is not None:
        session.set_recursive(recursive)
    elif loaded_state is not None:
        session.set_recursive(loaded_state.ui.recursive_scan)
    if config is None and loaded_state is not None:
        if loaded_state.ui.exception_tokens:
            session.set_exception_tokens(loaded_state.ui.exception_tokens)
        session.set_manual_target_store(load_manual_target_store(loaded_state.ui.manual_target_tiers))
        session.set_scale_algorithm_store(load_scale_algorithm_store())
    return session

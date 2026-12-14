"""데이터 정리의 저장 데이터 실행과 미리보기, 저장소 연결 수명

- 호출마다 기본 저장소와 두 이력 저장소를 열고 닫아 연결을 오래 붙들지 않음
- 미리보기는 아무것도 지우지 않고, 실행은 기존 `DataCleanupService`와 정리 순서를 그대로 씀
- 미리보기 워커에는 작업 폴더 경로 문자열만 넘겨 Qt 위젯을 읽지 않게 함
- 휴지통이 없는 드라이브의 임시 파일은 영구 삭제가 되므로 옮길 수 없는 것으로 판정
"""

from __future__ import annotations

import logging
from collections.abc import Generator, Sequence
from contextlib import contextmanager

from src.core.settings.app_state import get_state_path
from src.gui.controllers.encode_trash import move_to_trash, needs_permanent_confirm
from src.service.analysis_store import AnalysisStore, open_default_store
from src.service.data_cleanup_service import (
    STORAGE_CLEANUP_ITEM_KEYS,
    UI_RESET_CLEANUP_ITEM_KEYS,
    CleanupItemKey,
    CleanupItemPreview,
    CleanupPlanResult,
    CleanupScope,
    DataCleanupService,
    StoragePreviewFn,
)
from src.service.encode.encode_history import EncodeHistory
from src.service.encode.encode_output_history import EncodeOutputHistory
from src.service.frame_analysis.frame_analysis_store import FrameAnalysisStore

logger = logging.getLogger(__name__)


def movable_to_trash(path: str) -> bool:
    """휴지통으로 옮겨도 영구 삭제가 되지 않는 파일이면 참. 확인할 수 없는 드라이브는 거짓

    - 정리 창은 영구 삭제 확인을 받지 않으므로 휴지통이 없는 드라이브의 임시 파일은 남김
    """
    return not needs_permanent_confirm(path)


class CleanupStorage:
    """저장 데이터 정리의 미리보기와 실행을 호출 단위 저장소 연결로 수행"""

    @contextmanager
    def open_store(self) -> Generator[AnalysisStore, None, None]:
        """기본 저장소만 열고 닫는 연결

        - 화면 초기화처럼 두 이력 저장소가 필요 없는 호출이 씀
        - 저장소를 여는 책임을 이 클래스에 모아 두어 호출마다 연결을 오래 붙들지 않음
        """
        store = open_default_store()
        try:
            yield store
        finally:
            store.close()

    @contextmanager
    def connection(self) -> Generator[DataCleanupService, None, None]:
        """저장 데이터 정리 서비스

        - 연결을 오래 붙들지 않도록 호출마다 기본 저장소를 열고 닫음
        - 미리보기 워커가 부르면 그 스레드에서 열고 닫힘
        """
        store = open_default_store()
        frame_store = FrameAnalysisStore(store.db_path)
        history = EncodeHistory(store.db_path)
        output_history = EncodeOutputHistory(store.db_path)
        try:
            yield DataCleanupService(
                analysis_store=store,
                frame_store=frame_store,
                encode_history=history,
                output_history=output_history,
                state_files=self.state_files(),
                trash_fn=move_to_trash,
                movable_fn=movable_to_trash,
            )
        finally:
            output_history.close()
            history.close()
            frame_store.close()
            store.close()

    def state_files(self) -> dict[CleanupItemKey, str]:
        """화면과 설정 항목이 저장되는 config.json 경로"""
        path = get_state_path()
        return {key: path for key in UI_RESET_CLEANUP_ITEM_KEYS}

    def preview(self, scope: CleanupScope, root_spec: str) -> dict[CleanupItemKey, CleanupItemPreview]:
        """저장 데이터 항목의 미리보기. 범위가 현재인데 작업 폴더가 없으면 지울 것이 없는 것으로 봄

        - 작업 폴더 경로를 인자로 받아 미리보기 워커가 Qt 위젯을 읽지 않게 함
        """
        try:
            with self.connection() as service:
                previews = service.preview(scope, root_spec)
        except ValueError:
            logger.info("작업 폴더가 없어 현재 작업 폴더 범위의 저장 데이터 미리보기를 비웁니다")
            return {key: CleanupItemPreview(key, 0, 0, False) for key in STORAGE_CLEANUP_ITEM_KEYS}
        return {key: previews[key] for key in STORAGE_CLEANUP_ITEM_KEYS}

    def preview_fn(self, root_spec: str) -> StoragePreviewFn:
        """정리 창이 백그라운드에서 부를 저장 데이터 미리보기 함수

        - 작업 폴더 경로를 미리 받아 두어 워커가 Qt 위젯을 읽지 않게 함
        - 저장소 연결은 부르는 스레드에서 열고 닫음
        """

        def preview(scope: CleanupScope) -> dict[CleanupItemKey, CleanupItemPreview]:
            return self.preview(scope, root_spec)

        return preview

    def execute(self, keys: Sequence[CleanupItemKey], scope: CleanupScope, root_spec: str) -> CleanupPlanResult:
        """범주 1, 2 항목을 실제로 지우고 항목별 결과를 반환"""
        with self.connection() as service:
            return service.execute_storage_cleanup(keys, scope, root_spec)

"""UI 무관 분류 세션 모듈(GUI, 노트북 파사드 공용)"""

import logging
import threading
from collections.abc import Callable, Iterable, Sequence

from src.core.analysis.prober import CancelCheck, ProgressCallback
from src.core.config import ClassifierConfig
from src.core.eta import StageProgressCallback
from src.core.evaluation.classification_policy import ExceptionRule
from src.core.evaluation.exception_rules import validate_exception_token
from src.core.exceptions import DomainFileNotFoundError, DomainValueError, ErrorCode
from src.core.messages import format_invalid_root_dir_msg
from src.core.models import SummaryReport, VideoProps
from src.core.resolution_tiers import (
    SCALE_ALGORITHM_BY_VALUE,
    copy_manual_targets,
    is_valid_manual_target,
    normalize_scale_algorithm,
)
from src.core.workspace_paths import (
    are_all_valid_dirs,
    format_root_dirs,
    parse_root_dirs,
)
from src.core.workspace_paths import normalize_root_key as normalize_root_key
from src.service.analysis_probe import StoredRows
from src.service.analysis_store import AnalysisStore
from src.service.analysis_timing import (
    MODE_FAST,
    MODE_FULL,
    AnalysisEstimate,
    expected_analysis_seconds,
)
from src.service.cache import DEFAULT_CACHE_REGISTRY, CacheRegistry
from src.service.classifier_service import VideoClassifierService

logger = logging.getLogger(__name__)


class ClassifierSession:
    """작업 폴더, 분류 설정, 예외 규칙 상태를 보유하고 스캔, 평가 요청을 위임하는 세션"""

    def __init__(
        self,
        root_dir: str,
        config: ClassifierConfig,
        *,
        on_progress: ProgressCallback = None,
        on_is_cancelled: CancelCheck = None,
        registry: CacheRegistry = DEFAULT_CACHE_REGISTRY,
        store: AnalysisStore | None = None,
    ) -> None:
        self._service = VideoClassifierService(
            root_dir=root_dir,
            config=config,
            on_progress=on_progress,
            on_is_cancelled=on_is_cancelled,
            registry=registry,
            store=store,
        )
        self._custom_exception_rules: list[ExceptionRule] = []
        self._exception_tokens: list[str] = []
        # - 작업 폴더 경로 -> 파일명 -> 규격 키 또는 축소 안 함 값. 현재 작업 폴더 몫만 서비스에 동기화
        self._manual_target_store: dict[str, dict[str, str]] = {}
        # - 작업 폴더 경로 -> 파일명 -> 크기 조절 방식 값. 현재 작업 폴더 몫만 서비스에 동기화
        self._scale_algorithm_store: dict[str, dict[str, str]] = {}
        # - 표마다 따로 둔 낡음 표시. 한 표의 낡은 행이 다른 표의 지정을 막지 않게 함
        self._stale_manual_targets: frozenset[tuple[str, str]] = frozenset()
        self._stale_scale_algorithms: frozenset[tuple[str, str]] = frozenset()

    @property
    def service(self) -> VideoClassifierService:
        """내부 서비스 컨트롤러 인스턴스를 반환"""
        return self._service

    @property
    def config(self) -> ClassifierConfig:
        """현재 적용된 분류기 설정 객체 반환"""
        return self._service.config

    @property
    def root_dir(self) -> str:
        """현재 설정된 작업 폴더 루트 경로 반환(다중 폴더면 세미콜론 구분)"""
        return self._service.root_dir

    @property
    def root_dirs(self) -> tuple[str, ...]:
        """현재 작업 폴더 목록 반환(주 작업 폴더가 첫 번째)"""
        return self._service.root_dirs

    @property
    def recursive(self) -> bool:
        """하위 폴더 포함 분석 여부"""
        return self._service.recursive

    def set_recursive(self, flag: bool) -> None:
        """하위 폴더 포함 분석 여부를 바꾸고 캐시 범위를 동기화"""
        self._service.recursive = bool(flag)
        self._service.sync_cache_state()

    @property
    def include_keyframe(self) -> bool:
        """키프레임 정밀 분석을 포함하도록 요청된 상태인지 여부"""
        return self._service.include_keyframe

    @property
    def has_cache(self) -> bool:
        """메모리 내 스캔 캐시(TableCache)가 존재하는지 여부"""
        return self._service.cache is not None

    @property
    def exception_rules(self) -> list[ExceptionRule]:
        """등록된 사용자 정의 예외 규칙 함수 목록 반환"""
        return self._service.exception_rules

    @property
    def exception_tokens(self) -> list[str]:
        """문자열/표현식 토큰으로 등록된 예외 규칙 목록 반환"""
        return list(self._exception_tokens)

    def set_config(self, config: ClassifierConfig) -> None:
        """분류기 내부 설정(ClassifierConfig)을 갱신"""
        self._service.config = config

    def set_root_dir(self, root_dir: str) -> None:
        """대상 작업 폴더를 변경하고 캐시 상태를 동기화(세미콜론 구분 다중 경로 허용)"""
        if not root_dir:
            raise DomainValueError(
                "유효한 작업 폴더 경로를 지정해야 합니다.",
                code=ErrorCode.ROOT_DIR_INVALID,
            )
        if not are_all_valid_dirs(root_dir):
            raise DomainFileNotFoundError(
                format_invalid_root_dir_msg(root_dir),
                code=ErrorCode.ROOT_DIR_INVALID,
            )
        self._service.root_dir = root_dir
        self._service.sync_cache_state()
        self._sync_manual_targets()

    def set_root_dirs(self, paths: Sequence[str]) -> None:
        """작업 폴더 목록을 한 번에 바꿈(모든 경로가 실존 폴더여야 함)"""
        self.set_root_dir(format_root_dirs(parse_root_dirs(paths)))

    def add_root_dir(self, path: str) -> bool:
        """현재 작업 폴더를 유지한 채 새 작업 폴더를 목록 끝에 추가

        - 이미 등록된 폴더면 아무 것도 바꾸지 않고 False 반환
        """
        current = self.root_dirs
        merged = parse_root_dirs([*current, path])
        if len(merged) == len(current):
            return False
        self.set_root_dirs(merged)
        return True

    def set_callbacks(
        self,
        on_progress: ProgressCallback = None,
        on_is_cancelled: CancelCheck = None,
    ) -> None:
        """진행률 보고 및 작업 중단 확인용 콜백 함수 설정"""
        self._service.on_progress = on_progress
        self._service.on_is_cancelled = on_is_cancelled

    def invalidate_cache(self) -> None:
        """현재 작업 폴더의 인메모리 캐시를 초기화하여 다음 조회 시 디스크 재스캔을 유도"""
        self._service.invalidate_cache()

    def close(self) -> None:
        """분석 DB 연결을 닫음. 창이나 임시 폴더를 정리하기 전에 호출해 파일 잠금을 풂"""
        self._service.close()

    def _rebuild_exception_rules(self) -> None:
        token_rules: list[ExceptionRule] = []
        for token in self._exception_tokens:
            parsed, error = validate_exception_token(token)
            if parsed is not None:
                token_rules.append(parsed)
            elif error is not None:
                # - 무효 토큰은 보호 규칙 없이 분류가 진행될 수 있으므로 조용히 건너뛰지 않고 알림
                logger.warning("예외 규칙을 적용하지 못했습니다: %s", error)
        self._service.exception_rules = [*self._custom_exception_rules, *token_rules]

    def set_exception_tokens(self, tokens: list[str]) -> None:
        """문자열/조건식 토큰 리스트로 예외 규칙을 일괄 동기화 (함수형 커스텀 규칙 보존)"""
        self._exception_tokens = [tok.strip() for tok in tokens if tok.strip()]
        self._rebuild_exception_rules()

    def include_keyframe_interval(
        self, flag: bool = True, *, eager_prepare: bool = True
    ) -> None:
        """단순 조회(print) 시 키프레임 실측 포함 여부 지정"""
        self._service.include_keyframe = flag
        if eager_prepare and flag and self._service.cache is not None:
            self._service.prepare_cache(force_keyframe=True)

    def add_exception_rule(self, pred: Callable[[VideoProps], bool]) -> None:
        """인코딩 대상에서 제외하고 원본 보존할 사용자 정의 조건식(람다 함수)을 등록"""
        self._custom_exception_rules.append(pred)
        self._rebuild_exception_rules()

    def clear_exception_rules(self) -> None:
        """등록되어 있는 모든 예외 조건식을 초기화하여 기본 상태로 복귀"""
        self._custom_exception_rules.clear()
        self._exception_tokens.clear()
        self._service.exception_rules.clear()

    @property
    def manual_target_tiers(self) -> dict[str, str]:
        """현재 작업 폴더의 출력 해상도 직접 지정 맵(파일명 -> 규격 키 또는 축소 안 함) 사본 반환"""
        return dict(self._manual_target_store.get(normalize_root_key(self.root_dir), {}))

    @property
    def manual_target_store(self) -> dict[str, dict[str, str]]:
        """전체 작업 폴더의 출력 해상도 직접 지정 맵 사본 반환(저장용, 키는 정규화된 폴더 경로, 항목이 없는 폴더 제외)"""
        return copy_manual_targets(self._manual_target_store, drop_empty=True)

    def set_manual_target_store(self, store: dict[str, dict[str, str]]) -> None:
        """저장된 전체 작업 폴더의 직접 지정 맵을 적용하고 현재 작업 폴더 몫을 평가에 반영

        - 표기가 다른 옛 키(구분자, 대소문자 차이)가 같은 폴더면 한 항목으로 합침
        """
        merged: dict[str, dict[str, str]] = {}
        for root, entries in store.items():
            merged.setdefault(normalize_root_key(root), {}).update(entries)
        self._manual_target_store = {root: entries for root, entries in merged.items() if entries}
        # - 저장된 지정을 다시 불러왔으므로 이전 스캔의 낡음 표시는 더 이상 유효하지 않음
        self._stale_manual_targets = frozenset()
        self._sync_manual_targets()

    def set_manual_target_tier(self, filenames: Iterable[str], value: str | None) -> None:
        """현재 작업 폴더의 파일들에 출력 해상도 직접 지정을 설정하고, None이면 자동 판정으로 되돌림"""
        if value is not None and not is_valid_manual_target(value):
            raise DomainValueError(
                "출력 해상도 지정 값이 올바르지 않습니다.",
                code=ErrorCode.MANUAL_TARGET_INVALID,
            )
        entries = self._manual_target_store.setdefault(normalize_root_key(self.root_dir), {})
        key = normalize_root_key(self.root_dir)
        chosen: list[str] = []
        for name in filenames:
            if value is None:
                entries.pop(name, None)
            else:
                entries[name] = value
                chosen.append(name)
            # - 사용자가 지금 고른 지정은 내용이 바뀐 것으로 보지 않으므로 이전 낡음 표시를 지움
            self._stale_manual_targets = frozenset(
                item for item in self._stale_manual_targets if item != (key, name)
            )
        if chosen:
            # - 같은 경로의 내용이 바뀐 뒤 다시 지정한 값도 그 내용에 붙도록 저장된 내용 키를 지금 파일로 맞춤
            self._service.refresh_manual_target_identities(chosen)
        self._drop_empty_manual_targets()
        self._sync_manual_targets()

    def clear_manual_target_tiers(self) -> None:
        """현재 작업 폴더의 출력 해상도 직접 지정을 모두 해제"""
        key = normalize_root_key(self.root_dir)
        self._manual_target_store.pop(key, None)
        self._stale_manual_targets = frozenset(
            item for item in self._stale_manual_targets if item[0] != key
        )
        self._sync_manual_targets()

    def _prune_manual_target_tiers(self) -> None:
        """분석 시점에 작업 폴더에 없는 파일명의 직접 지정, 크기 조절 방식 지정 항목을 삭제"""
        key = normalize_root_key(self.root_dir)
        if not (
            self._manual_target_store.get(key) or self._scale_algorithm_store.get(key)
        ):
            return
        known = self._service.known_video_filenames()
        for store in (self._manual_target_store, self._scale_algorithm_store):
            entries = store.get(key)
            if not entries:
                continue
            for name in [name for name in entries if name not in known]:
                del entries[name]
            if not entries:
                del store[key]
        self._sync_manual_targets()

    @property
    def scale_algorithms(self) -> dict[str, str]:
        """현재 작업 폴더의 크기 조절 방식 지정 맵(파일명 -> 보간 방식) 사본 반환"""
        return dict(self._scale_algorithm_store.get(normalize_root_key(self.root_dir), {}))

    @property
    def scale_algorithm_store(self) -> dict[str, dict[str, str]]:
        """전체 작업 폴더의 크기 조절 방식 지정 맵 사본 반환(저장용, 항목이 없는 폴더 제외)"""
        return copy_manual_targets(self._scale_algorithm_store, drop_empty=True)

    def set_scale_algorithm_store(self, store: dict[str, dict[str, str]]) -> None:
        """저장된 전체 작업 폴더의 크기 조절 방식 지정 맵을 적용하고 현재 작업 폴더 몫을 평가에 반영

        - 모르는 보간 방식 값은 버려 전역 설정을 따르게 함
        """
        merged: dict[str, dict[str, str]] = {}
        for root, entries in store.items():
            merged.setdefault(normalize_root_key(root), {}).update(
                {
                    name: normalize_scale_algorithm(value)
                    for name, value in entries.items()
                    if value in SCALE_ALGORITHM_BY_VALUE
                }
            )
        self._scale_algorithm_store = {root: entries for root, entries in merged.items() if entries}
        # - 되돌리기와 백업 가져오기로 저장 값을 다시 불러왔으므로 이전 스캔의 낡음 표시는 더 이상 유효하지 않음
        self._stale_scale_algorithms = frozenset()
        self._sync_manual_targets()

    def effective_scale_algorithm(self, filename: str) -> str:
        """영상 한 개에 적용할 축소 보간 방식. 영상별 지정이 없으면 전역 설정을 따름"""
        return self._service.effective_scale_algorithm(filename)

    def scale_algorithm_override(self, filename: str) -> str | None:
        """영상 한 개의 크기 조절 방식 직접 지정 값. 지정이 없거나 이번 판정에서 빠진 낡은 지정이면 None"""
        return self._service.scale_algorithms.get(filename)

    def set_scale_algorithm(self, filenames: Iterable[str], value: str | None) -> None:
        """현재 작업 폴더의 파일들에 크기 조절 방식을 지정하고, None이면 전역 설정으로 되돌림

        - 바뀐 영상의 분석 캐시 버전이 달라지도록 그 영상 행의 내용 키를 지금 파일로 다시 읽음
        """
        if value is not None and value not in SCALE_ALGORITHM_BY_VALUE:
            raise DomainValueError(
                "크기 조절 방식 값이 올바르지 않습니다.",
                code=ErrorCode.MANUAL_TARGET_INVALID,
            )
        key = normalize_root_key(self.root_dir)
        entries = self._scale_algorithm_store.setdefault(key, {})
        chosen: list[str] = []
        for name in filenames:
            if value is None:
                entries.pop(name, None)
            else:
                entries[name] = value
                chosen.append(name)
            self._stale_scale_algorithms = frozenset(
                item for item in self._stale_scale_algorithms if item != (key, name)
            )
        if chosen:
            self._service.refresh_scale_algorithm_identities(chosen)
        if not entries:
            del self._scale_algorithm_store[key]
        self._sync_manual_targets()

    def clear_scale_algorithms(self) -> None:
        """현재 작업 폴더의 크기 조절 방식 지정을 모두 해제"""
        key = normalize_root_key(self.root_dir)
        self._scale_algorithm_store.pop(key, None)
        self._stale_scale_algorithms = frozenset(
            item for item in self._stale_scale_algorithms if item[0] != key
        )
        self._sync_manual_targets()

    def _drop_empty_manual_targets(self) -> None:
        """항목이 모두 해제된 작업 폴더를 저장소에서 제거"""
        key = normalize_root_key(self.root_dir)
        entries = self._manual_target_store.get(key)
        if entries is not None and not entries:
            del self._manual_target_store[key]

    def _sync_manual_targets(self) -> None:
        """현재 작업 폴더의 직접 지정 맵을 서비스에 복사해 전달(평가 경로가 세션 저장소를 직접 참조하지 않도록 함)

        - 같은 경로의 내용이 바뀐 지정은 행은 남기되 이번 판정에서만 빼서 다른 영상에 붙지 않게 함
        - 크기 조절 방식 지정도 표마다의 낡음 기준으로 따로 걸러 넘김
        """
        key = normalize_root_key(self.root_dir)
        stale_targets = {name for root, name in self._stale_manual_targets if root == key}
        stale_algorithms = {
            name for root, name in self._stale_scale_algorithms if root == key
        }
        self._service.manual_targets = {
            name: tier
            for name, tier in self._manual_target_store.get(key, {}).items()
            if name not in stale_targets
        }
        self._service.scale_algorithms = {
            name: algorithm
            for name, algorithm in self._scale_algorithm_store.get(key, {}).items()
            if name not in stale_algorithms
        }

    def sync_designations(self) -> bool:
        """스캔에서 찾은 내용으로 영상별 직접 지정(출력 해상도 지정, 크기 조절 방식 지정 포함)을 새 경로에 붙임

        - 옮긴 지정은 메모리 맵에서도 옛 이름을 지우고 새 이름으로 옮김
        - 복사한 지정은 원본을 그대로 두고 새 이름을 더함
        - 같은 경로의 내용이 바뀐 지정은 행을 남기고 이번 판정에서만 빼 둠
        """
        result = self._service.sync_designations()
        self._stale_manual_targets = result.targets.stale
        self._stale_scale_algorithms = result.algorithms.stale
        changed = self._apply_designation_moves(
            self._manual_target_store, result.targets.moved, result.targets.copied
        )
        changed = (
            self._apply_designation_moves(
                self._scale_algorithm_store, result.algorithms.moved, result.algorithms.copied
            )
            or changed
        )
        current = self._manual_target_store.setdefault(normalize_root_key(self.root_dir), {})
        # - 표마다 자기가 옮기고 복사한 이름을 따로 기억해, 다른 표의 이관이 이름 변경 처리를 막지 않게 함
        cache = self._service.cache
        renamed = cache.renamed_pairs if cache is not None else {}
        changed = (
            self._apply_renamed_pairs(
                current,
                renamed,
                {old[1] for old, _new in [*result.targets.moved, *result.targets.copied]},
            )
            or changed
        )
        current_algorithms = self._scale_algorithm_store.setdefault(
            normalize_root_key(self.root_dir), {}
        )
        changed = (
            self._apply_renamed_pairs(
                current_algorithms,
                renamed,
                {old[1] for old, _new in [*result.algorithms.moved, *result.algorithms.copied]},
            )
            or changed
        )
        if changed:
            self._manual_target_store = {
                root: kept for root, kept in self._manual_target_store.items() if kept
            }
            self._scale_algorithm_store = {
                root: kept for root, kept in self._scale_algorithm_store.items() if kept
            }
        self._sync_manual_targets()
        return changed or bool(result.targets.stale or result.algorithms.stale)

    def _apply_renamed_pairs(
        self,
        current: dict[str, str],
        renamed: dict[str, str],
        handled: set[str],
    ) -> bool:
        """아직 DB에 저장되지 않은 메모리 지정을 스캔이 지문으로 찾은 이름 변경 쌍으로 옮김

        - 스캔이 이미 옮기거나 복사한 이름은 다시 옮기지 않음
        - 옮길 지정이 없거나 새 이름에 이미 지정이 있으면 그대로 둠
        """
        changed = False
        for old_name, new_name in renamed.items():
            if old_name in handled or old_name not in current or new_name in current:
                continue
            current[new_name] = current.pop(old_name)
            changed = True
        return changed

    def _apply_designation_moves(
        self,
        store: dict[str, dict[str, str]],
        moved: Iterable[tuple[tuple[str, str], tuple[str, str]]],
        copied: Iterable[tuple[tuple[str, str], tuple[str, str]]],
    ) -> bool:
        """한 지정 저장소에 스캔이 찾은 옮김, 복사를 반영하고 바뀐 것이 있는지 반환

        - 지정이 없는 저장소(다른 종류의 지정만 있는 영상)는 그대로 둠
        """
        changed = False
        for old, new in moved:
            value = store.get(old[0], {}).pop(old[1], None)
            if value is None:
                continue
            store.setdefault(new[0], {})[new[1]] = value
            changed = True
        for old, new in copied:
            value = store.get(old[0], {}).get(old[1])
            if value is None:
                continue
            store.setdefault(new[0], {}).setdefault(new[1], value)
            changed = True
        return changed

    def get_summary_report(
        self,
        ensure_keyframe: bool = False,
        *,
        prescan: StoredRows | None = None,
        on_progress: Callable[[int, int], None] | None = None,
        on_stage_progress: StageProgressCallback | None = None,
    ) -> SummaryReport:
        """현재 작업 폴더에 대한 구조화된 종합 분석 리포트 객체(SummaryReport)를 반환

        prescan은 시작 복원 판정이 이미 읽은 파일 목록과 저장 행. 복원에 이어지는 분석만 넘김
        on_progress는 평가 묶음마다 (완료 수, 전체 수)를 알려 대량 목록에서도 진행률을 확정값으로 보여 줌
        on_stage_progress는 캐시/이력/화질 캐시/평가 하위 단계마다 (단계, 완료 수, 전체 수)를 알림
        """
        self._service.prepare_cache(
            force_keyframe=ensure_keyframe, prescan=prescan, on_stage_progress=on_stage_progress
        )
        self.sync_designations()
        self._prune_manual_target_tiers()
        return self._service.evaluate_all(
            ensure_keyframe=ensure_keyframe,
            prescan=prescan,
            on_progress=on_progress,
            on_stage_progress=on_stage_progress,
        )


    def cached_report_job(
        self,
        cancel_event: threading.Event | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> Callable[[], SummaryReport] | None:
        """캐시 기준 재평가를 백그라운드에서 실행할 작업, 캐시가 없으면 None

        on_progress는 화질 분석 캐시 확인과 평가를 한 흐름으로 합친 (완료 수, 전체 수)를 알림
        """
        return self._service.cached_report_job(cancel_event, on_progress)

    def get_cached_report(self) -> SummaryReport | None:
        """디스크 재스캔 없이 메모리 캐시 기준 리포트를 반환하고 캐시가 없으면 None 반환"""
        return self._service.evaluate_cached()

    def estimate_analysis(self, include_keyframe: bool) -> AnalysisEstimate:
        """분석 시작 전 대상 영상 수와 이력 기반 예상 소요 초를 반환"""
        count = self._service.pending_count(include_keyframe)
        mode = MODE_FULL if include_keyframe else MODE_FAST
        return AnalysisEstimate(count, expected_analysis_seconds(mode, count))

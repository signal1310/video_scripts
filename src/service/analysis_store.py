"""비디오 메타데이터의 영구 분석 캐시(SQLite) 저장소 모듈

- 내용 행, 파일명 조회 키, 위치 행은 `ProbeRepository`가 다루고 이 저장소는 공개 메서드로 위임
- 작업 기록(영상별 지정, 크기 조절 방식, 표 선택, 표 보기 상태)은 `WorkRecordRepository`가 같은 연결로 처리
- 연결 수명과 DB 오류 흡수는 연결 소유자(`AnalysisConnection`)가 맡음
"""

import logging
import os
from collections.abc import Iterable, Mapping, Sequence

from src.core.paths import get_data_dir
from src.service.analysis_connection import AnalysisConnection
from src.service.analysis_probe_repository import (
    ContentKey,
    FileKey,
    LocationKey,
    LocationRecord,
    ProbeRepository,
    StoredEntry,
)
from src.service.analysis_work_records import WorkRecordRepository, WorkValueRow, WorkValueSync
from src.service.designation_content import ContentIdentity

logger = logging.getLogger(__name__)

ANALYSIS_DB_FILENAME: str = "video_cache.sqlite3"


class AnalysisStore:
    """비디오 메타데이터 분석 결과를 SQLite 파일에 보관하는 저장소

    생성자는 디스크에 접근하지 않으며 첫 작업 시 연결과 스키마 검증을 수행
    연결 실패 또는 DB 오류 시 경고 로그를 남기고 빈 결과를 반환해 호출자가 인메모리로 계속하게 함
    """

    def __init__(self, db_path: str) -> None:
        self._connection: AnalysisConnection = AnalysisConnection(db_path, logger)
        self._probe: ProbeRepository = ProbeRepository(self._connection)
        self._work: WorkRecordRepository = WorkRecordRepository(self._connection)

    @property
    def db_path(self) -> str:
        """저장소 DB 파일 경로 반환"""
        return self._connection.db_path

    def fetch_by_names(self, filenames: Sequence[str]) -> list[StoredEntry]:
        """파일명 기준 일치 행을 조회하며 모든 측정 버전의 행을 반환(재사용 판정은 probe_version_rules에서)"""
        return self._probe.fetch_by_names(filenames)

    def fetch_by_sizes(self, sizes: Sequence[int]) -> list[StoredEntry]:
        """파일 크기 기준 일치 행을 조회하며 모든 측정 버전의 행을 반환(재사용 판정은 probe_version_rules에서)"""
        return self._probe.fetch_by_sizes(sizes)

    def fetch_by_contents(self, keys: Sequence[ContentKey]) -> list[StoredEntry]:
        """내용 키(크기, 내용 지문)에 해당하는 내용 행을 조회(없는 키는 결과에서 빠짐)"""
        return self._probe.fetch_by_contents(keys)

    def fetch_locations(self, keys: Sequence[LocationKey]) -> list[LocationRecord]:
        """볼륨 위치 키에 해당하는 위치 행을 조회(없는 키는 결과에서 빠짐)"""
        return self._probe.fetch_locations(keys)

    def record_locations(self, records: Sequence[LocationRecord]) -> None:
        """파일이 확인된 위치를 저장하며, 같은 경로의 행은 현재 크기, 수정 시각, 내용 지문으로 바꿈"""
        self._probe.record_locations(records)

    def remove_locations(self, keys: Sequence[LocationKey]) -> None:
        """지정한 위치 키의 위치 행을 지움(그 위치에 다른 파일이 놓였거나 파일이 옮겨진 경우)"""
        self._probe.remove_locations(keys)

    def apply(
        self, delete_keys: Sequence[FileKey], entries: Sequence[StoredEntry], root_dir: str | None = None
    ) -> None:
        """지정 파일명 키를 지우고 항목을 내용 행과 조회 키 행에 저장(같은 내용은 최신 측정 값만 유지)"""
        self._probe.apply(delete_keys, entries, root_dir)

    def count(self) -> int:
        """저장된 파일명 조회 키 수 반환(파일마다 한 행, 같은 내용이 여러 위치에 있으면 각각 셈)"""
        return self._probe.count()

    def count_contents(self) -> int:
        """저장된 내용 행 수 반환(내용이 같으면 위치나 이름이 달라도 하나)"""
        return self._probe.count_contents()

    def clear(self) -> int:
        """분석 결과 행, 파일명 조회 키, 위치 행을 모두 삭제하고 지운 캐시 행 수 반환"""
        return self._probe.clear()

    def count_for_roots(self, root_dirs: Sequence[str] | None = None) -> int:
        """영상 분석 캐시 행 수 반환(root_dirs를 주면 그 작업 폴더 소속만). 파일명 키가 없는 위치 행도 셈"""
        return self._probe.count_for_roots(root_dirs)

    def clear_for_roots(self, root_dirs: Sequence[str] | None = None, *, strict: bool = False) -> int:
        """영상 분석 캐시 행과 위치 행을 지우고 지운 행 수 반환(root_dirs를 주면 그 작업 폴더 소속만, strict면 오류를 올림)"""
        return self._probe.clear_for_roots(root_dirs, strict=strict)

    def count_manual_targets(self, root_dirs: Sequence[str] | None = None) -> int:
        """영상별 출력 해상도 직접 지정 건수. root_dirs를 주면 그 작업 폴더 키의 지정만 셈"""
        return self._work.count_manual_targets(root_dirs)

    def count_scale_algorithms(self, root_dirs: Sequence[str] | None = None) -> int:
        """영상별 크기 조절 방식 지정 건수. root_dirs를 주면 그 작업 폴더 키의 지정만 셈"""
        return self._work.count_scale_algorithms(root_dirs)

    def manual_target_sizes(self) -> set[int]:
        """출력 해상도 직접 지정 행이 남긴 파일 크기 집합(스캔 지문 대조 범위 축소용)"""
        return self._work.manual_target_sizes()

    def scale_algorithm_sizes(self) -> set[int]:
        """크기 조절 방식 지정 행이 남긴 파일 크기 집합(스캔 지문 대조 범위 축소용)"""
        return self._work.scale_algorithm_sizes()

    def sync_manual_target_designations(
        self, found: Mapping[str, ContentIdentity], root_dir: str
    ) -> WorkValueSync:
        """스캔이 확인한 내용 키로 출력 해상도 직접 지정을 새 경로(다른 작업 폴더 포함)에 붙임"""
        return self._work.sync_manual_target_designations(found, root_dir)

    def sync_scale_algorithm_designations(
        self, found: Mapping[str, ContentIdentity], root_dir: str
    ) -> WorkValueSync:
        """스캔이 확인한 내용 키로 크기 조절 방식 지정을 새 경로(다른 작업 폴더 포함)에 붙임"""
        return self._work.sync_scale_algorithm_designations(found, root_dir)

    def clear_manual_targets(
        self,
        root_dirs: Sequence[str] | None = None,
        filenames: Sequence[str] | None = None,
        *,
        strict: bool = False,
    ) -> int:
        """영상별 직접 지정을 지우고 지운 건수 반환

        - filenames를 주면 정리 범위 안에서 그 파일명 행만 지움(인코딩 완료 후 인코딩 지정 자동 해제)
        - strict면 DB 오류를 0건으로 바꾸지 않고 올림
        """
        return self._work.clear_manual_targets(root_dirs, filenames, strict=strict)

    def clear_scale_algorithms(
        self,
        root_dirs: Sequence[str] | None = None,
        filenames: Sequence[str] | None = None,
        *,
        strict: bool = False,
    ) -> int:
        """영상별 크기 조절 방식 지정을 지우고 지운 건수 반환

        - filenames를 주면 정리 범위 안에서 그 파일명 행만 지움
        - strict면 DB 오류를 0건으로 바꾸지 않고 올림
        """
        return self._work.clear_scale_algorithms(root_dirs, filenames, strict=strict)

    def count_table_selections(self, root_dirs: Sequence[str] | None = None) -> int:
        """표 선택 기억(작업 폴더별 선택 파일명) 건수. root_dirs를 주면 그 작업 폴더 키만 셈"""
        return self._work.count_table_selections(root_dirs)

    def clear_table_selections(self, root_dirs: Sequence[str] | None = None) -> int:
        """표 선택 기억을 지우고 지운 건수 반환"""
        return self._work.clear_table_selections(root_dirs)

    def count_table_view_states(self, root_dirs: Sequence[str] | None = None) -> int:
        """표 보기 상태 기억(작업 폴더별 사전) 건수. root_dirs를 주면 그 작업 폴더 키만 셈"""
        return self._work.count_table_view_states(root_dirs)

    def clear_table_view_states(self, root_dirs: Sequence[str] | None = None) -> int:
        """표 보기 상태 기억을 지우고 지운 건수 반환"""
        return self._work.clear_table_view_states(root_dirs)

    def clear_table_view_positions(self, root_dirs: Sequence[str] | None = None) -> int:
        """표 보기 상태에서 맨 위/포커스 행 위치 기록만 지우고 고친 건수 반환"""
        return self._work.clear_table_view_positions(root_dirs)

    def read_manual_targets(
        self, legacy: Mapping[str, Mapping[str, str]], *, strict: bool = False
    ) -> dict[str, dict[str, str]]:
        """작업 폴더별 출력 해상도 직접 지정 맵을 전용 테이블에서 읽음

        - 테이블을 처음 만드는 때만 설정 파일에 남은 옛 맵(legacy)을 옮김
        - DB를 쓸 수 없으면 legacy 사본을 반환해 현재 세션의 지정이 사라지지 않게 함
        - strict면 DB 오류를 기본값으로 바꾸지 않고 올림
        """
        return self._work.read_manual_targets(legacy, strict=strict)

    def read_scale_algorithms(self, *, strict: bool = False) -> dict[str, dict[str, str]]:
        """작업 폴더별 크기 조절 방식 지정 맵을 전용 테이블에서 읽음

        - 종전 설정 파일에만 있던 맵이 없으므로 옛 맵 이전 없이 표만 만듬
        - DB를 쓸 수 없으면 빈 맵을 반환해 영상별 지정 없이 전역 설정을 따르게 함
        - strict면 DB 오류를 기본값으로 바꾸지 않고 올림
        """
        return self._work.read_scale_algorithms(strict=strict)

    def write_manual_targets(self, store: Mapping[str, Mapping[str, str]]) -> None:
        """작업 폴더별 직접 지정 맵 전체를 전용 테이블에 한 트랜잭션으로 교체 저장"""
        self._work.write_manual_targets(store)

    def write_scale_algorithms(self, store: Mapping[str, Mapping[str, str]]) -> None:
        """작업 폴더별 크기 조절 방식 지정 맵 전체를 전용 테이블에 한 트랜잭션으로 교체 저장"""
        self._work.write_scale_algorithms(store)

    def refresh_manual_target_identities(
        self, root_dir: str, filenames: Iterable[str]
    ) -> int:
        """지정 행의 내용 키를 지금 파일에서 다시 읽어 채움. 채운 행 수 반환

        - 사용자가 그 영상에 지정을 새로 고를 때 불러, 같은 경로의 내용이 바뀐 뒤에도 새 지정이 붙게 함
        - 파일을 읽지 못하면 저장 값을 그대로 두어 다음 스캔이 그 내용의 새 경로를 찾게 함
        """
        return self._work.refresh_manual_target_identities(root_dir, filenames)

    def refresh_scale_algorithm_identities(self, root_dir: str, filenames: Iterable[str]) -> int:
        """크기 조절 방식 지정 행의 내용 키를 지금 파일에서 다시 읽어 채움. 채운 행 수 반환"""
        return self._work.refresh_scale_algorithm_identities(root_dir, filenames)

    def read_manual_target_rows(self) -> list[WorkValueRow]:
        """출력 해상도 직접 지정 행 전체를 저장 값 그대로 읽음. 백업에 씀"""
        return self._work.read_manual_target_rows()

    def read_scale_algorithm_rows(self) -> list[WorkValueRow]:
        """크기 조절 방식 지정 행 전체를 저장 값 그대로 읽음. 백업에 씀"""
        return self._work.read_scale_algorithm_rows()

    def read_table_selection(self, root_key: str) -> set[str]:
        """작업 폴더에 마지막으로 선택되어 있던 영상 파일명 집합을 전용 테이블에서 읽음"""
        return self._work.read_table_selection(root_key)

    def write_table_selection(self, root_key: str, filenames: Iterable[str]) -> None:
        """작업 폴더에 선택된 영상 파일명 집합을 전용 테이블에 한 트랜잭션으로 교체 저장"""
        self._work.write_table_selection(root_key, filenames)

    def read_table_view_state(self, root_key: str) -> dict[str, object]:
        """작업 폴더에 마지막으로 저장한 표 보기 상태 사전을 전용 테이블에서 읽음"""
        return self._work.read_table_view_state(root_key)

    def write_table_view_state(self, root_key: str, state: Mapping[str, object]) -> None:
        """작업 폴더의 표 보기 상태 사전에 값을 합쳐 저장(미상 키 보존)"""
        self._work.write_table_view_state(root_key, state)

    def close(self) -> None:
        """열려 있는 DB 연결을 닫으며 이후 작업 시 다시 연결"""
        self._connection.close()



def open_default_store() -> AnalysisStore:
    """data 폴더의 분석 캐시 DB를 가리키는 저장소 생성, 실제 연결은 첫 작업 시 수행"""
    return AnalysisStore(os.path.join(get_data_dir(), ANALYSIS_DB_FILENAME))


def load_manual_target_store(
    legacy: Mapping[str, Mapping[str, str]], *, strict: bool = False
) -> dict[str, dict[str, str]]:
    """기본 DB에서 출력 해상도 직접 지정 맵을 읽는 편의 함수, 옛 맵은 테이블 최초 생성 때만 사용

    - strict면 DB 오류를 기본값으로 바꾸지 않고 올림
    """
    store = open_default_store()
    try:
        return store.read_manual_targets(legacy, strict=strict)
    finally:
        store.close()


def save_manual_target_store(store: Mapping[str, Mapping[str, str]]) -> None:
    """기본 DB에 출력 해상도 직접 지정 맵 전체를 저장하는 편의 함수"""
    db = open_default_store()
    try:
        db.write_manual_targets(store)
    finally:
        db.close()


def load_scale_algorithm_store(*, strict: bool = False) -> dict[str, dict[str, str]]:
    """기본 DB에서 영상별 크기 조절 방식 지정 맵을 읽는 편의 함수(strict면 DB 오류를 올림)"""
    store = open_default_store()
    try:
        return store.read_scale_algorithms(strict=strict)
    finally:
        store.close()


def save_scale_algorithm_store(store: Mapping[str, Mapping[str, str]]) -> None:
    """기본 DB에 영상별 크기 조절 방식 지정 맵 전체를 저장하는 편의 함수"""
    db = open_default_store()
    try:
        db.write_scale_algorithms(store)
    finally:
        db.close()


def load_table_selection(root_key: str) -> set[str]:
    """기본 DB에서 작업 폴더의 저장된 테이블 선택 파일명 집합을 읽는 편의 함수"""
    if not root_key:
        return set()
    store = open_default_store()
    try:
        return store.read_table_selection(root_key)
    finally:
        store.close()


def save_table_selection(root_key: str, filenames: Iterable[str]) -> None:
    """기본 DB에 작업 폴더의 테이블 선택 파일명 집합을 저장하는 편의 함수"""
    if not root_key:
        return
    store = open_default_store()
    try:
        store.write_table_selection(root_key, filenames)
    finally:
        store.close()


def load_table_view_state(root_key: str) -> dict[str, object]:
    """기본 DB에서 작업 폴더의 표 보기 상태 사전을 읽는 편의 함수"""
    if not root_key:
        return {}
    store = open_default_store()
    try:
        return store.read_table_view_state(root_key)
    finally:
        store.close()


def save_table_view_state(root_key: str, state: Mapping[str, object]) -> None:
    """기본 DB에 작업 폴더의 표 보기 상태 사전 값을 합쳐 저장하는 편의 함수"""
    if not root_key:
        return
    store = open_default_store()
    try:
        store.write_table_view_state(root_key, state)
    finally:
        store.close()


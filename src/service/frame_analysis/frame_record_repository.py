"""화질 분석 결과의 내용 키 조회, 옛 행 승격, 저장과 범위 정리를 맡는 Repository

- 1단계 분석 캐시가 이미 아는 지문을 먼저 쓰고, 모르는 파일만 직접 지문을 계산함
- 조회 중 알게 된 지문은 옛 파일명 키 행에 채워 다음 조회가 이름과 무관하게 찾게 함
- 옛 행 승격은 채울 행이나 옮길 행이 있을 때만 시도해 평소 새로고침은 순수 SELECT로 끝남
"""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Mapping, Sequence

from src.core.analysis.file_manager import is_video_file
from src.core.workspace_paths import LogicalOwnerResolver
from src.service.analysis_probe_repository import ContentKey, FileKey
from src.service.designation_content import file_content_identity
from src.service.frame_analysis.frame_analysis_record import FrameAnalysisRecord, record_to_row, row_to_record
from src.service.frame_analysis.frame_analysis_schema import (
    CONTENT_KEY_COLUMN_NAMES,
    FRAME_ANALYSIS_LEGACY_TABLE,
    FRAME_ANALYSIS_TABLE,
    PLACEHOLDERS,
    SELECT_COLUMNS,
    computed_fingerprint,
    legacy_fingerprint_targets,
    legacy_rows_promotable,
    promote_legacy_rows,
    record_legacy_fingerprints,
    stored_fingerprint,
)
from src.service.frame_analysis.frame_store_connections import FrameStoreConnections
from src.service.sql_transaction import transaction

logger = logging.getLogger(__name__)

_LOOKUP_CHUNK_SIZE: int = 500


def _record_and_promote_best_effort(conn: sqlite3.Connection, found: Mapping[FileKey, str]) -> None:
    """조회 중 알게 된 지문을 옛 행에 채우고 내용 행으로 옮기는 쓰기를 시도하되 실패는 경고만 남김

    - 이 승격은 조회 결과를 좇아 하는 부수 작업이라, 읽기 전용 DB나 잠금 때문에 실패해도 지문은 그대로 돌려줌
    - 채울 행이나 옮길 행이 없으면 아무 쓰기도 하지 않아 평소 새로고침은 순수 SELECT로 끝남
    """
    targets = legacy_fingerprint_targets(conn, found)
    if not targets and not legacy_rows_promotable(conn):
        return
    begun = False
    try:
        with transaction(conn):
            begun = True
            if targets:
                record_legacy_fingerprints(conn, targets)
            if legacy_rows_promotable(conn):
                promote_legacy_rows(conn)
    except sqlite3.Error as error:
        message = (
            "화질 분석 옛 행 승격을 마치지 못했습니다. 다음 조회에서 다시 시도합니다: %s"
            if begun
            else "화질 분석 옛 행 승격을 시작하지 못했습니다. 다음 조회에서 다시 시도합니다: %s"
        )
        logger.warning(message, error)


def _current_file_keys(path: str) -> list[tuple[int, str]]:
    """폴더 아래 지금 있는 영상 파일의 내용 키(크기, 지문) 목록

    - 파일을 하나씩 읽어 지문을 계산하므로, 영상 N개 폴더 하나당 N번 파일 읽기가 듦
    - 같은 내용 키가 여러 개면 하나만 남김(소속 판정에는 집합으로 충분)
    """
    keys: list[tuple[int, str]] = []
    for dirpath, _dirnames, filenames in os.walk(path):
        for name in filenames:
            if not is_video_file(name):
                continue
            identity = file_content_identity(os.path.join(dirpath, name))
            if identity is not None:
                keys.append(identity)
    return keys


def _frame_cache_keys(
    conn: sqlite3.Connection,
    root_dirs: Sequence[str] | None,
    current_keys: set[ContentKey] | None = None,
) -> tuple[list[ContentKey], list[FileKey]]:
    """정리 범위에 드는 내용 행 키와 아직 옮기지 않은 옛 행 키 목록

    - 범위 판정기는 한 번만 만들어 행마다 폴더 파싱과 파일 존재 조회를 반복하지 않음
    - 내용 행의 파일명은 대표 값이라 이름으로 소속을 판정할 수 없으므로, 각 작업 폴더의 지금
      파일 내용 키(`current_keys`, DB 연결 밖에서 미리 구함)와 맞는 행을 해당 폴더 소속으로 봄
    - 지금 파일 내용 키와 맞지 않는 행은 저장된 대표 파일명이 작업 폴더 안에 속할 때만 그 폴더
      소속으로 봄. 폴더에서 지워진 영상의 행을 이 규칙이 지우나, 폴더 사이를 옮긴 영상의 행은
      옮기기 전 폴더의 대표 파일명이 그쪽을 가리켜 옮기기 전 폴더 정리에서도 셈(남는 잔여)
    - 옛 파일명 키 행은 경로를 그대로 지니므로 종전처럼 저장 파일명으로 판정
    """
    content_rows = conn.execute(
        f"SELECT {', '.join(CONTENT_KEY_COLUMN_NAMES)}, filename FROM {FRAME_ANALYSIS_TABLE}"
    ).fetchall()
    legacy_rows = conn.execute(
        f"SELECT filename, filesize_bytes, mtime_ns FROM {FRAME_ANALYSIS_LEGACY_TABLE}"
    ).fetchall()
    if root_dirs is None:
        return (
            [(int(row[0]), str(row[1])) for row in content_rows],
            [(str(row[0]), int(row[1]), int(row[2])) for row in legacy_rows],
        )
    resolver = LogicalOwnerResolver(root_dirs)
    keys: set[ContentKey] = set() if current_keys is None else current_keys

    def _owned(row: tuple[int, str, str]) -> bool:
        key = (row[0], row[1])
        return key in keys or (key not in keys and resolver.owner(row[2]) is not None)

    return (
        [(int(row[0]), str(row[1])) for row in content_rows if _owned(row)],
        [(str(row[0]), int(row[1]), int(row[2])) for row in legacy_rows if resolver.owner(str(row[0])) is not None],
    )

class FrameRecordRepository:
    """화질 분석 결과 캐시의 내용 키 조회, 승격, 저장, 범위 정리를 맡는 협력 객체

    - 연결 수명과 재시도는 주입받은 `FrameStoreConnections`가 맡고 이 객체는 행 입출력만 함
    - 영상 한 개를 마칠 때마다 `save()`가 불려 중단되어도 완료분이 남음
    """

    def __init__(self, connections: FrameStoreConnections) -> None:
        self._connections: FrameStoreConnections = connections

    def load_many(self, keys: Sequence[ContentKey]) -> dict[ContentKey, FrameAnalysisRecord]:
        """내용 키(크기, 내용 지문) 목록에 해당하는 캐시 행을 조회"""
        wanted = set(keys)
        if not wanted:
            return {}
        unique = list(dict.fromkeys(keys))

        def _select(conn: sqlite3.Connection) -> dict[ContentKey, FrameAnalysisRecord]:
            found: dict[ContentKey, FrameAnalysisRecord] = {}
            for start in range(0, len(unique), _LOOKUP_CHUNK_SIZE):
                chunk = unique[start : start + _LOOKUP_CHUNK_SIZE]
                pairs = ", ".join("(?, ?)" for _ in chunk)
                params = [value for key in chunk for value in key]
                rows = conn.execute(
                    f"SELECT {SELECT_COLUMNS} FROM {FRAME_ANALYSIS_TABLE} "
                    f"WHERE ({', '.join(CONTENT_KEY_COLUMN_NAMES)}) IN ({pairs})",
                    params,
                ).fetchall()
                for row in rows:
                    record = row_to_record(row)
                    if record.content_key in wanted:
                        found[record.content_key] = record
            return found

        return self._connections.run(_select)

    def resolve_content_keys(self, entries: Sequence[tuple[FileKey, str]]) -> dict[FileKey, str]:
        """파일별 내용 지문을 파일을 읽지 않고 확인할 수 있는 데까지 찾음

        - 조회 순서는 1단계 분석 캐시와 같음: 볼륨 위치 표 -> 파일명 키 표 -> 화질 분석 옛 행 -> 직접 계산
        - entries는 (파일명, 크기, 수정 시각)과 그 파일의 절대 경로. 경로가 없으면(NULL) 직접 계산을 건너뜀
        - 찾은 지문으로 옛 파일명 키 화질 분석 행을 내용 행으로 옮겨 다음 조회부터 이름과 무관하게 찾게 함
        - 승격 쓰기는 조회를 좇는 부수 작업이라 실패해도 지문은 그대로 돌려줌(읽기 전용 DB, 잠금)
        """
        wanted = dict(entries)
        if not wanted:
            return {}

        def _select(conn: sqlite3.Connection) -> dict[FileKey, str]:
            found: dict[FileKey, str] = {}
            for key, path in wanted.items():
                fingerprint = stored_fingerprint(conn, path, key)
                if fingerprint is not None:
                    found[key] = fingerprint
            for key, path in wanted.items():
                if key in found:
                    continue
                fingerprint = computed_fingerprint(path, key[1])
                if fingerprint is not None:
                    found[key] = fingerprint
            if found:
                _record_and_promote_best_effort(conn, found)
            return found

        return self._connections.run(_select)

    def save(self, record: FrameAnalysisRecord) -> None:
        """캐시 행을 저장하며 같은 내용 키가 있으면 덮어씀

        - 같은 파일의 옛 파일명 키 행은 내용 행으로 옮기므로 함께 지움
        """

        def _write(conn: sqlite3.Connection) -> None:
            with transaction(conn):
                conn.execute(
                    f"INSERT OR REPLACE INTO {FRAME_ANALYSIS_TABLE} ({SELECT_COLUMNS}) VALUES ({PLACEHOLDERS})",
                    record_to_row(record),
                )
                conn.execute(
                    f"DELETE FROM {FRAME_ANALYSIS_LEGACY_TABLE} "
                    "WHERE filename = ? AND filesize_bytes = ? AND mtime_ns = ?",
                    (record.filename, record.filesize_bytes, record.mtime_ns),
                )

        self._connections.run(_write)

    def count(self) -> int:
        """저장된 행 수 반환(옮기지 않은 옛 행 포함)"""

        def _count(conn: sqlite3.Connection) -> int:
            content = int(conn.execute(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_TABLE}").fetchone()[0])
            legacy = int(conn.execute(f"SELECT COUNT(*) FROM {FRAME_ANALYSIS_LEGACY_TABLE}").fetchone()[0])
            return content + legacy

        return self._connections.run(_count)

    def count_for_roots(self, root_dirs: Sequence[str] | None = None) -> int:
        """화질 분석 캐시 행 수. root_dirs를 주면 그 작업 폴더 소속 논리 파일명만 셈"""
        keys = self._keys_under_roots(root_dirs)

        def _count(conn: sqlite3.Connection) -> int:
            content, legacy = _frame_cache_keys(conn, root_dirs, keys)
            return len(content) + len(legacy)

        return self._connections.run(_count)

    def clear_for_roots(self, root_dirs: Sequence[str] | None = None) -> int:
        """화질 분석 캐시 행을 지우고 지운 행 수 반환

        - 조회와 삭제를 한 쓰기 트랜잭션에서 해, 조회 뒤 다른 연결이 지운 행은 세지 않음
        - 수동 VR 보호와 잘라내기 제외 지정은 별도 테이블이라 함께 지우지 않음
        """
        keys = self._keys_under_roots(root_dirs)

        def _delete(conn: sqlite3.Connection) -> int:
            deleted = 0
            with transaction(conn):
                content, legacy = _frame_cache_keys(conn, root_dirs, keys)
                for start in range(0, len(content), _LOOKUP_CHUNK_SIZE):
                    chunk = content[start : start + _LOOKUP_CHUNK_SIZE]
                    pairs = ", ".join("(?, ?)" for _ in chunk)
                    cursor = conn.execute(
                        f"DELETE FROM {FRAME_ANALYSIS_TABLE} "
                        f"WHERE ({', '.join(CONTENT_KEY_COLUMN_NAMES)}) IN ({pairs})",
                        [value for key in chunk for value in key],
                    )
                    deleted += cursor.rowcount
                for key in legacy:
                    cursor = conn.execute(
                        f"DELETE FROM {FRAME_ANALYSIS_LEGACY_TABLE} "
                        "WHERE filename = ? AND filesize_bytes = ? AND mtime_ns = ?",
                        key,
                    )
                    deleted += cursor.rowcount
            return deleted

        return self._connections.run(_delete)

    def _keys_under_roots(self, root_dirs: Sequence[str] | None) -> set[ContentKey]:
        """작업 폴더들의 지금 영상 파일 내용 키 집합. DB 연결 밖에서 미리 구함"""
        if root_dirs is None:
            return set()
        keys: set[ContentKey] = set()
        for root in root_dirs:
            keys.update(_current_file_keys(root))
        return keys


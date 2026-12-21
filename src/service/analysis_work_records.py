"""분석 캐시 DB의 작업 기록 테이블(영상별 지정, 표 선택 기억, 표 보기 상태) 저장 모듈

- 분석 캐시 스키마와 무관하게 유지되어 VideoProps 변경이나 캐시 비우기로 사라지지 않음
- 정리 범위(root_dirs)에 드는 행만 세거나 지워 다른 작업 폴더의 기록을 건드리지 않음
- 작업 폴더 키는 정규화된 폴더 목록 문자열이며, 범위 판정은 저장된 키의 모든 폴더가 범위 안일 때만 참
- 영상별 지정(출력 해상도 직접 지정, 크기 조절 방식 지정)은 경로(작업 폴더 키, 파일명)와 함께 내용 키
  (크기, 내용 지문)를 남겨, 파일을 옮기거나 복사해도 같은 지정을 찾고 내용이 다른 파일에는 붙이지 않음
- 표 보기 상태는 폴더별 JSON 사전 하나로 두고, 쓰기는 기존 사전에 값을 합쳐 미상 키를 보존함
"""

import json
import logging
import os
import sqlite3
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

from src.core.resolution_tiers import copy_manual_targets
from src.core.workspace_paths import (
    is_within_roots,
    logical_name_for_path,
    normalize_root_key,
    parse_root_dirs,
    resolve_source_filepath,
)
from src.service.analysis_connection import AnalysisConnection
from src.service.designation_content import (
    ContentIdentity,
    file_content_identity,
    optional_text,
    plan_content_moves,
)
from src.service.frame_override_rows import add_missing_columns, optional_int, table_exists
from src.service.sql_transaction import transaction

logger = logging.getLogger(__name__)

MANUAL_TARGET_TABLE_NAME: str = "manual_target"
SCALE_ALGORITHM_TABLE_NAME: str = "manual_scale_algorithm"


@dataclass(frozen=True, slots=True)
class WorkValueTable:
    """영상별 지정 값 표 하나(작업 폴더 키, 파일명, 값, 내용 키)

    - 출력 해상도 직접 지정과 크기 조절 방식 지정이 같은 표 모양을 써서 저장, 이관, 정리 규칙을 함께 씀
    - 값 열 이름만 달라 DDL과 갱신 SQL을 이 정의에서 만듬
    """

    name: str
    value_column: str

    @property
    def create_sql(self) -> str:
        """표를 만드는 DDL. 내용 키 열은 이 표를 만들기 전 DB에 없으므로 따로 덧붙임"""
        return (
            f"CREATE TABLE {self.name} (\n"
            "  root_key TEXT NOT NULL,\n"
            "  filename TEXT NOT NULL,\n"
            f"  {self.value_column} TEXT NOT NULL,\n"
            "  filesize_bytes INTEGER,\n"
            "  fingerprint TEXT,\n"
            "  PRIMARY KEY (root_key, filename)\n"
            ") WITHOUT ROWID"
        )

    @property
    def added_columns(self) -> tuple[tuple[str, str, str], ...]:
        """이 표를 만들기 전 DB에 덧붙일 내용 키 열"""
        return (
            (self.name, "filesize_bytes", "INTEGER"),
            (self.name, "fingerprint", "TEXT"),
        )

    @property
    def upsert_sql(self) -> str:
        """같은 키의 행이 있으면 값만 바꿔 남아 있던 내용 키를 지우지 않는 갱신 SQL"""
        return (
            f"INSERT INTO {self.name} (root_key, filename, {self.value_column}) VALUES (?, ?, ?)"
            f" ON CONFLICT (root_key, filename) DO UPDATE SET {self.value_column} = excluded.{self.value_column}"
        )

    def ensure(self, conn: sqlite3.Connection) -> bool:
        """표가 없으면 만들고 이번 호출에서 새로 만들었는지 반환"""
        if not table_exists(conn, self.name):
            conn.execute(self.create_sql)
            return True
        add_missing_columns(conn, self.added_columns)
        return False


# - 출력 해상도 직접 지정(규격 키 또는 축소 안 함) 표
MANUAL_TARGET_TABLE: WorkValueTable = WorkValueTable(MANUAL_TARGET_TABLE_NAME, "tier")
# - 영상별 크기 조절 방식 지정(보간 방식 값) 표
SCALE_ALGORITHM_TABLE: WorkValueTable = WorkValueTable(SCALE_ALGORITHM_TABLE_NAME, "algorithm")

# - 출력 해상도 지정 행의 식별자(작업 폴더 키, 논리 파일명)
TargetId = tuple[str, str]


class WorkValueRow(NamedTuple):
    """영상별 지정 값 행의 읽기 값(백업용, 경로와 저장 값 그대로)"""

    root_key: str
    filename: str
    value: str
    filesize_bytes: int | None
    fingerprint: str | None


@dataclass(frozen=True, slots=True)
class WorkValueSync:
    """영상별 지정 값을 내용 키로 새 경로에 붙인 결과

    - `moved`: 옛 경로의 파일이 사라져 지정을 옮긴 (옛 행, 새 행) 목록
    - `copied`: 옛 경로의 파일이 남아 있어 복사한 (옛 행, 새 행) 목록
    - `stale`: 저장한 뒤 같은 경로의 파일 내용이 바뀌어 판정에 쓰지 않을 행
    """

    moved: list[tuple[TargetId, TargetId]] = field(default_factory=list)
    copied: list[tuple[TargetId, TargetId]] = field(default_factory=list)
    stale: frozenset[TargetId] = frozenset()

    @property
    def changed(self) -> bool:
        """지정 행을 새 경로로 붙인 것이 있는지"""
        return bool(self.moved or self.copied)


@dataclass(frozen=True, slots=True)
class DesignationSyncs:
    """영상별 지정 표 두 개를 따로 동기화한 결과

    - 표마다 낡음 기준이 다르므로 결과를 합치지 않고 나눠 돌려줌
      (한 표의 낡은 행이 다른 표의 지정을 영구히 막지 않게)
    """

    targets: WorkValueSync = field(default_factory=WorkValueSync)
    algorithms: WorkValueSync = field(default_factory=WorkValueSync)


TABLE_SELECTION_TABLE_NAME: str = "table_selection"
_TABLE_SELECTION_TABLE_SQL: str = (
    f"CREATE TABLE IF NOT EXISTS {TABLE_SELECTION_TABLE_NAME} (\n"
    "  root_key TEXT NOT NULL,\n"
    "  filename TEXT NOT NULL,\n"
    "  PRIMARY KEY (root_key, filename)\n"
    ") WITHOUT ROWID"
)
_TABLE_SELECTION_INSERT_SQL: str = (
    f"INSERT OR IGNORE INTO {TABLE_SELECTION_TABLE_NAME} (root_key, filename) VALUES (?, ?)"
)

TABLE_VIEW_STATE_TABLE_NAME: str = "table_view_state"
TABLE_VIEW_STATE_CORRUPT_TABLE_NAME: str = "table_view_state_corrupt"
VIEW_STATE_SCHEMA_KEY: str = "schema_version"
VIEW_STATE_SCHEMA_VERSION: int = 2
VIEW_STATE_TOP_FILENAME_KEY: str = "top_filename"
VIEW_STATE_FOCUS_FILENAME_KEY: str = "focus_filename"
# - 폴더별 필터, 정렬, 행 묶기, 칩 상태. 설정 파일의 옛 ui.filters는 이 레코드로 한 번만 옮김
VIEW_STATE_VIEW_FILTERS_KEY: str = "view_filters"
VIEW_STATE_CHIP_FILTERS_KEY: str = "chip_filters"
_VIEW_STATE_TABLE_SQL: str = (
    f"CREATE TABLE IF NOT EXISTS {TABLE_VIEW_STATE_TABLE_NAME} (\n"
    "  root_key TEXT NOT NULL,\n"
    "  state_json TEXT NOT NULL,\n"
    "  PRIMARY KEY (root_key)\n"
    ") WITHOUT ROWID"
)
_VIEW_STATE_CORRUPT_TABLE_SQL: str = (
    f"CREATE TABLE IF NOT EXISTS {TABLE_VIEW_STATE_CORRUPT_TABLE_NAME} (\n"
    "  root_key TEXT NOT NULL,\n"
    "  corrupt_stamp TEXT NOT NULL,\n"
    "  state_json TEXT NOT NULL,\n"
    "  PRIMARY KEY (root_key, corrupt_stamp)\n"
    ") WITHOUT ROWID"
)


def _work_rows(store: Mapping[str, Mapping[str, str]]) -> list[tuple[str, str, str]]:
    return [(root, name, value) for root, entries in store.items() for name, value in entries.items()]


def read_manual_targets(
    conn: sqlite3.Connection,
    legacy: dict[str, dict[str, str]],
    *,
    table: WorkValueTable = MANUAL_TARGET_TABLE,
) -> dict[str, dict[str, str]]:
    """작업 폴더별 영상 지정 값 맵을 읽고, 테이블을 처음 만드는 때만 옛 맵(legacy)을 옮김

    - 표가 이미 있으면 쓰기 잠금(BEGIN IMMEDIATE) 없이 SELECT만 해, 인코딩 워커가 쓰는 동안에도 대기하지 않음
    - 표가 없을 때만 생성과 옛 맵 이전을 한 트랜잭션으로 묶어 중간 실패 시 이전이 반복되지 않게 함
    - 옛 설정 파일에만 있던 출력 해상도 직접 지정을 옮길 때 legacy를 주며, 새 표는 빈 맵으로 읽음
    """
    if not table_exists(conn, table.name):
        with transaction(conn):
            # - 확인과 생성 사이에 다른 연결이 먼저 만들었으면 ensure가 그 표를 그대로 두고 False를 돌려줌
            if table.ensure(conn):
                conn.executemany(table.upsert_sql, _work_rows(legacy))
    rows = conn.execute(
        f"SELECT root_key, filename, {table.value_column} FROM {table.name}"
    ).fetchall()
    result: dict[str, dict[str, str]] = {}
    for root, name, value in rows:
        result.setdefault(str(root), {})[str(name)] = str(value)
    return result


def write_manual_targets(
    conn: sqlite3.Connection,
    store: Mapping[str, Mapping[str, str]],
    *,
    table: WorkValueTable = MANUAL_TARGET_TABLE,
) -> None:
    """작업 폴더별 영상 지정 값 맵 전체를 한 트랜잭션으로 교체 저장

    - 저장되지 않은 행만 지우고 나머지는 값만 갱신해, 남는 지정의 내용 키를 잃지 않음
    - 내용 키가 없던 행은 지금 파일에서 읽어 채워, 파일을 옮기거나 복사해도 지정이 따라가게 함
    - 이미 내용 키가 있는 행은 그대로 둬, 같은 경로의 내용이 바뀐 행이 이 저장 때문에 다시 붙지 않게 함
      (사용자가 그 영상에 지정을 새로 고르면 `refresh_manual_target_identities`가 키를 다시 읽음)
    """
    rows = _work_rows(store)
    keep = {(root, name) for root, name, _value in rows}
    with transaction(conn):
        table.ensure(conn)
        existing = conn.execute(f"SELECT root_key, filename FROM {table.name}").fetchall()
        dropped = [(str(root), str(name)) for root, name in existing if (str(root), str(name)) not in keep]
        conn.executemany(
            f"DELETE FROM {table.name} WHERE root_key = ? AND filename = ?",
            dropped,
        )
        conn.executemany(table.upsert_sql, rows)
        fill_manual_target_identities(conn, table=table)


def read_table_selection(conn: sqlite3.Connection, root_key: str) -> set[str]:
    """작업 폴더에 마지막으로 선택되어 있던 영상 파일명 집합을 읽음"""
    with transaction(conn):
        conn.execute(_TABLE_SELECTION_TABLE_SQL)
        rows = conn.execute(
            f"SELECT filename FROM {TABLE_SELECTION_TABLE_NAME} WHERE root_key = ?",
            (root_key,),
        ).fetchall()
    return {str(row[0]) for row in rows}


def write_table_selection(conn: sqlite3.Connection, root_key: str, filenames: Iterable[str]) -> None:
    """작업 폴더에 선택된 영상 파일명 집합을 한 트랜잭션으로 교체 저장"""
    entries = [(root_key, name) for name in filenames if name]
    with transaction(conn):
        conn.execute(_TABLE_SELECTION_TABLE_SQL)
        conn.execute(
            f"DELETE FROM {TABLE_SELECTION_TABLE_NAME} WHERE root_key = ?",
            (root_key,),
        )
        if entries:
            conn.executemany(_TABLE_SELECTION_INSERT_SQL, entries)


def _root_key_in_scope(root_key: str, root_dirs: Sequence[str]) -> bool:
    """저장된 작업 폴더 키가 정리 범위 안인지. 키는 정규화된 폴더 목록 문자열"""
    keys = parse_root_dirs(root_key)
    return bool(keys) and all(is_within_roots(key, root_dirs) for key in keys)


def _manual_target_keys(
    conn: sqlite3.Connection,
    root_dirs: Sequence[str] | None,
    *,
    table: WorkValueTable = MANUAL_TARGET_TABLE,
) -> list[tuple[str, str]]:
    """정리 범위에 드는 영상별 지정 행의 (작업 폴더 키, 파일명) 목록"""
    table.ensure(conn)
    rows = conn.execute(f"SELECT root_key, filename FROM {table.name}").fetchall()
    return [
        (str(row[0]), str(row[1]))
        for row in rows
        if root_dirs is None or _root_key_in_scope(str(row[0]), root_dirs)
    ]


def _table_selection_keys(conn: sqlite3.Connection, root_dirs: Sequence[str] | None) -> list[tuple[str, str]]:
    """정리 범위에 드는 표 선택 행의 (작업 폴더 키, 파일명) 목록"""
    conn.execute(_TABLE_SELECTION_TABLE_SQL)
    rows = conn.execute(f"SELECT root_key, filename FROM {TABLE_SELECTION_TABLE_NAME}").fetchall()
    return [
        (str(row[0]), str(row[1]))
        for row in rows
        if root_dirs is None or _root_key_in_scope(str(row[0]), root_dirs)
    ]


def _parse_view_state(raw: object) -> dict[str, object] | None:
    """저장된 표 보기 상태 JSON을 사전으로 해석, 손상되거나 사전이 아니면 None"""
    if not isinstance(raw, str):
        return None
    try:
        decoded: object = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning("표 보기 상태 JSON이 손상되어 빈 값으로 처리합니다")
        return None
    if not isinstance(decoded, dict):
        return None
    state: dict[str, object] = {}
    for key, value in decoded.items():
        if isinstance(key, str):
            state[key] = value
    return state


def _decode_view_state(raw: object) -> dict[str, object]:
    """저장된 표 보기 상태 JSON을 사전으로 해석, 손상되거나 사전이 아니면 빈 사전"""
    parsed = _parse_view_state(raw)
    return {} if parsed is None else parsed


def _view_state_schema_version(raw: object) -> int | None:
    """저장된 스키마 버전 값이 양의 정수이면 그 값, 아니면 None"""
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        return None
    return raw


def _preserve_corrupt_view_state(conn: sqlite3.Connection, root_key: str, raw: object) -> None:
    """해석하지 못한 표 보기 상태 원문을 `.corrupt-<나노초>` 이름의 손상 기록으로 보존"""
    conn.execute(_VIEW_STATE_CORRUPT_TABLE_SQL)
    stamp = time.time_ns()
    corrupt_name = f".corrupt-{stamp}"
    while (
        conn.execute(
            f"SELECT 1 FROM {TABLE_VIEW_STATE_CORRUPT_TABLE_NAME}"
            " WHERE root_key = ? AND corrupt_stamp = ?",
            (root_key, corrupt_name),
        ).fetchone()
        is not None
    ):
        stamp += 1
        corrupt_name = f".corrupt-{stamp}"
    conn.execute(
        f"INSERT INTO {TABLE_VIEW_STATE_CORRUPT_TABLE_NAME} (root_key, corrupt_stamp, state_json)"
        " VALUES (?, ?, ?)",
        (root_key, corrupt_name, str(raw)),
    )


def read_table_view_state(conn: sqlite3.Connection, root_key: str) -> dict[str, object]:
    """작업 폴더에 마지막으로 저장한 표 보기 상태 사전을 읽음(없으면 빈 사전)"""
    with transaction(conn):
        conn.execute(_VIEW_STATE_TABLE_SQL)
        row = conn.execute(
            f"SELECT state_json FROM {TABLE_VIEW_STATE_TABLE_NAME} WHERE root_key = ?",
            (root_key,),
        ).fetchone()
    return {} if row is None else _decode_view_state(row[0])


def write_table_view_state(
    conn: sqlite3.Connection, root_key: str, state: Mapping[str, object]
) -> bool:
    """작업 폴더의 표 보기 상태 사전에 값을 합쳐 저장하고 성공 여부를 반환

    - 기존 JSON 사전의 미상 키와 이번에 넘기지 않은 키를 보존해 기능별 키 추가가 스키마 변경 없이 가능
    - 손상된 기존 행은 원문을 손상 기록으로 보존한 뒤 덮어씀
    - 더 높은 스키마 버전은 내리지 않아 미래 버전 레코드의 키를 지우지 않음
    - 맨 위/포커스 행과 필터 보기 상태가 서로의 키를 덮지 않도록 부분 갱신을 허용함
    """
    with transaction(conn):
        conn.execute(_VIEW_STATE_TABLE_SQL)
        row = conn.execute(
            f"SELECT state_json FROM {TABLE_VIEW_STATE_TABLE_NAME} WHERE root_key = ?",
            (root_key,),
        ).fetchone()
        existing = None if row is None else _parse_view_state(row[0])
        if row is not None and existing is None:
            _preserve_corrupt_view_state(conn, root_key, row[0])
        merged = dict(existing or {})
        versions = [VIEW_STATE_SCHEMA_VERSION]
        existing_version = _view_state_schema_version(merged.get(VIEW_STATE_SCHEMA_KEY))
        if existing_version is not None:
            versions.append(existing_version)
        supplied_version = _view_state_schema_version(state.get(VIEW_STATE_SCHEMA_KEY))
        if supplied_version is not None:
            versions.append(supplied_version)
        merged.update(state)
        merged[VIEW_STATE_SCHEMA_KEY] = max(versions)
        payload = json.dumps(merged, ensure_ascii=False, separators=(",", ":"))
        conn.execute(
            f"INSERT INTO {TABLE_VIEW_STATE_TABLE_NAME} (root_key, state_json) VALUES (?, ?)"
            " ON CONFLICT (root_key) DO UPDATE SET state_json = excluded.state_json",
            (root_key, payload),
        )
    return True


def manual_target_sizes(
    conn: sqlite3.Connection, *, table: WorkValueTable = MANUAL_TARGET_TABLE
) -> set[int]:
    """영상별 지정 행이 남긴 파일 크기 집합

    - 내용이 같은 파일은 크기도 같으므로, 스캔이 이 크기의 파일만 지문을 확인하게 좁힘
    - 내용 키가 없던 예전 행은 그 경로의 파일을 읽어 한 번 채워, 옛 지정도 새 경로를 따라가게 함
      (파일이 없거나 읽지 못한 행은 NULL로 남아 종전처럼 경로로만 적용)
    """
    table.ensure(conn)
    fill_manual_target_identities(conn, table=table)
    rows = conn.execute(
        f"SELECT DISTINCT filesize_bytes FROM {table.name} WHERE filesize_bytes IS NOT NULL"
    ).fetchall()
    return {int(str(row[0])) for row in rows}


def count_manual_targets(
    conn: sqlite3.Connection,
    root_dirs: Sequence[str] | None = None,
    *,
    table: WorkValueTable = MANUAL_TARGET_TABLE,
) -> int:
    """영상별 지정 건수. root_dirs를 주면 그 작업 폴더 키의 지정만 셈"""
    return len(_manual_target_keys(conn, root_dirs, table=table))


def read_manual_target_rows(
    conn: sqlite3.Connection, *, table: WorkValueTable = MANUAL_TARGET_TABLE
) -> list[WorkValueRow]:
    """영상별 지정 행 전체를 저장 값 그대로 읽음. 백업에 씀"""
    table.ensure(conn)
    rows = conn.execute(
        f"SELECT root_key, filename, {table.value_column}, filesize_bytes, fingerprint"
        f" FROM {table.name}"
    ).fetchall()
    return [
        WorkValueRow(str(row[0]), str(row[1]), str(row[2]), optional_int(row[3]), optional_text(row[4]))
        for row in rows
    ]


def clear_manual_targets(
    conn: sqlite3.Connection,
    root_dirs: Sequence[str] | None = None,
    filenames: Sequence[str] | None = None,
    *,
    table: WorkValueTable = MANUAL_TARGET_TABLE,
) -> int:
    """영상별 지정을 정리 범위에서 지우고 지운 건수 반환

    - filenames를 주면 정리 범위 안에서 그 파일명 행만 지움
    """
    keys = _manual_target_keys(conn, root_dirs, table=table)
    if filenames is not None:
        wanted = set(filenames)
        keys = [key for key in keys if key[1] in wanted]
    if not keys:
        return 0
    with transaction(conn):
        conn.executemany(
            f"DELETE FROM {table.name} WHERE root_key = ? AND filename = ?",
            keys,
        )
    return len(keys)


def _manual_target_path(root_key: str, filename: str) -> str | None:
    """저장된 (작업 폴더 키, 파일명)이 가리키는 절대 경로. 만들 수 없으면 None

    - 키는 정규화된 폴더 목록 문자열이라 작업 폴더가 하나면 그대로 잇고, 여럿이면 라벨 접두사를 다시 붙임
    """
    if not root_key or not filename:
        return None
    try:
        return resolve_source_filepath(root_key, filename)
    except (OSError, ValueError):
        return None


def _manual_target_identity(row: Sequence[object]) -> ContentIdentity | None:
    """영상별 지정 행의 (크기, 지문). 둘 중 하나라도 없으면 None"""
    size, fingerprint = row[3], row[4]
    if size is None or fingerprint is None:
        return None
    return (int(str(size)), str(fingerprint))


def refresh_manual_target_identities(
    conn: sqlite3.Connection,
    targets: Sequence[tuple[str, str]],
    *,
    table: WorkValueTable = MANUAL_TARGET_TABLE,
) -> int:
    """지정 행의 내용 키를 지금 파일에서 다시 읽어 채움. 채운 행 수 반환

    - 사용자가 지정을 저장할 때 반영해, 같은 경로의 내용이 바뀐 뒤에도 새 지정이 그 내용에 붙음
    - 파일을 읽지 못하는 행(지워졌거나 옮겨진 행)은 저장 값을 그대로 두어 다음 스캔이 새 경로를 찾게 함
    """
    updates: list[tuple[int, str, str, str]] = []
    for root_key, filename in targets:
        path = _manual_target_path(root_key, filename)
        if path is None:
            continue
        identity = file_content_identity(path)
        if identity is None:
            continue
        updates.append((identity[0], identity[1], root_key, filename))
    if not updates:
        return 0
    conn.executemany(
        f"UPDATE {table.name} SET filesize_bytes = ?, fingerprint = ?"
        " WHERE root_key = ? AND filename = ?",
        updates,
    )
    return len(updates)


def fill_manual_target_identities(
    conn: sqlite3.Connection,
    *,
    found: Mapping[str, ContentIdentity] | None = None,
    table: WorkValueTable = MANUAL_TARGET_TABLE,
) -> int:
    """내용 키가 없던 지정 행에 지금 파일의 (크기, 지문)을 채움. 채운 행 수 반환

    - 스캔이 그 경로의 내용 키를 확인했으면 파일을 읽지 않고 그 값을 씀
    - 파일을 읽지 못한 행은 NULL로 남겨 종전처럼 경로로만 적용
    """
    table.ensure(conn)
    rows = conn.execute(
        f"SELECT root_key, filename FROM {table.name} WHERE fingerprint IS NULL"
    ).fetchall()
    updates: list[tuple[int, str, str, str]] = []
    for root_key, filename in rows:
        path = _manual_target_path(str(root_key), str(filename))
        if path is None:
            continue
        identity = found.get(path) if found is not None else None
        if identity is None:
            identity = file_content_identity(path)
        if identity is None:
            continue
        updates.append((identity[0], identity[1], str(root_key), str(filename)))
    if not updates:
        return 0
    conn.executemany(
        f"UPDATE {table.name} SET filesize_bytes = ?, fingerprint = ?"
        " WHERE root_key = ? AND filename = ? AND fingerprint IS NULL",
        updates,
    )
    return len(updates)


def _scanned_targets(found: Mapping[str, ContentIdentity], root_spec: str) -> dict[TargetId, ContentIdentity]:
    """스캔이 확인한 경로를 현재 작업 폴더의 영상별 지정 행 식별자로 바꿈

    - 식별자는 저장 키와 같은 정규화 폴더 목록 문자열과 논리 파일명이라 저장 행과 그대로 비교됨
    - 작업 폴더 범위 밖 경로는 지정을 붙일 수 없으므로 빠짐
    """
    key = normalize_root_key(root_spec)
    targets: dict[TargetId, ContentIdentity] = {}
    for path, identity in found.items():
        located = logical_name_for_path(path, root_spec)
        if located is not None:
            targets[(key, located[1])] = identity
    return targets


def _sync_designations(
    conn: sqlite3.Connection,
    *,
    table: WorkValueTable,
    found: Mapping[str, ContentIdentity],
    root_spec: str,
) -> WorkValueSync:
    """영상별 지정 값을 내용 키로 새 경로(다른 작업 폴더 포함)에 옮기거나 복사

    - 옛 경로의 파일이 사라졌으면 그 행을 현재 작업 폴더의 새 행으로 옮김
    - 옛 경로의 파일이 남아 있으면(복사본) 원본 행은 그대로 두고 새 행을 만듬
    - 이미 지정이 있는 경로는 건드리지 않아 사용자가 고른 값을 덮지 않음
    - 저장한 뒤 같은 경로의 파일 내용이 바뀐 행은 옮기지 않고 `stale`로 알려 판정에서 뺌
    - 스캔이 확인한 내용이 없어도 `stale` 판정은 함(크기까지 바뀐 파일도 옛 지정을 쓰지 않게)
    """
    value_column = table.value_column
    if not found:
        with transaction(conn):
            table.ensure(conn)
            existing = conn.execute(
                f"SELECT root_key, filename, {value_column}, filesize_bytes, fingerprint"
                f" FROM {table.name}"
            ).fetchall()
            stale_only = _stale_targets(existing, root_spec)
        return WorkValueSync(stale=stale_only)
    scanned = _scanned_targets(found, root_spec)
    with transaction(conn):
        table.ensure(conn)
        fill_manual_target_identities(conn, found=found, table=table)
        rows = conn.execute(
            f"SELECT root_key, filename, {value_column}, filesize_bytes, fingerprint"
            f" FROM {table.name}"
        ).fetchall()
        values = {(str(row[0]), str(row[1])): str(row[2]) for row in rows}
        moves = plan_content_moves(
            [((str(row[0]), str(row[1])), _manual_target_identity(row)) for row in rows],
            sorted(
                (target, identity) for target, identity in scanned.items() if target not in values
            ),
            source_still_present=_source_present,
        )
        moved: list[tuple[TargetId, TargetId]] = []
        copied: list[tuple[TargetId, TargetId]] = []
        for move in moves:
            identity = scanned[move.target_id]
            if move.moved:
                conn.execute(
                    f"DELETE FROM {table.name} WHERE root_key = ? AND filename = ?",
                    move.source_id,
                )
                moved.append((move.source_id, move.target_id))
            else:
                copied.append((move.source_id, move.target_id))
            conn.execute(
                f"INSERT INTO {table.name}"
                f" (root_key, filename, {value_column}, filesize_bytes, fingerprint)"
                " VALUES (?, ?, ?, ?, ?)"
                f" ON CONFLICT (root_key, filename) DO UPDATE SET {value_column} = excluded.{value_column}",
                (*move.target_id, values[move.source_id], identity[0], identity[1]),
            )
        stale = _stale_targets(rows, root_spec)
    return WorkValueSync(moved=moved, copied=copied, stale=stale)


def sync_manual_target_designations(
    conn: sqlite3.Connection, *, found: Mapping[str, ContentIdentity], root_spec: str
) -> WorkValueSync:
    """출력 해상도 직접 지정을 내용 키로 새 경로에 옮기거나 복사"""
    return _sync_designations(conn, table=MANUAL_TARGET_TABLE, found=found, root_spec=root_spec)


def sync_scale_algorithm_designations(
    conn: sqlite3.Connection, *, found: Mapping[str, ContentIdentity], root_spec: str
) -> WorkValueSync:
    """영상별 크기 조절 방식 지정을 내용 키로 새 경로에 옮기거나 복사"""
    return _sync_designations(conn, table=SCALE_ALGORITHM_TABLE, found=found, root_spec=root_spec)


def _source_present(source: TargetId) -> bool:
    """옛 영상별 지정 행의 파일이 아직 있는지

    - 경로를 만들 수 없으면 지우지 않도록 있는 것으로 봄(모르는 상태에서 행을 잃지 않게)
    """
    path = _manual_target_path(*source)
    return True if path is None else os.path.exists(path)


def _stale_targets(rows: Sequence[Sequence[object]], root_spec: str) -> frozenset[TargetId]:
    """저장한 뒤 같은 경로의 파일 내용이 바뀐 현재 작업 폴더의 영상별 지정 행

    - 범위 밖 작업 폴더 행은 이번 판정에 쓰이지 않으므로 파일을 읽지 않음
    - 크기가 다르면 지문을 계산하지 않고 바뀐 것으로 봄(지정 영상마다 파일을 읽지 않게)
    """
    key = normalize_root_key(root_spec)
    stale: set[TargetId] = set()
    for row in rows:
        target = (str(row[0]), str(row[1]))
        identity = _manual_target_identity(row)
        if target[0] != key or identity is None:
            continue
        path = _manual_target_path(*target)
        if path is None:
            continue
        try:
            size = os.stat(path).st_size
        except OSError:
            continue
        if size == identity[0]:
            current = file_content_identity(path)
            if current is None or current[1] == identity[1]:
                continue
        logger.debug(
            "영상별 지정을 건너뜁니다. 같은 경로의 영상 내용이 바뀌었습니다: %s", path
        )
        stale.add(target)
    return frozenset(stale)


def count_table_selections(conn: sqlite3.Connection, root_dirs: Sequence[str] | None = None) -> int:
    """표 선택 기억(작업 폴더별 선택 파일명) 건수. root_dirs를 주면 그 작업 폴더 키만 셈"""
    return len(_table_selection_keys(conn, root_dirs))


def clear_table_selections(conn: sqlite3.Connection, root_dirs: Sequence[str] | None = None) -> int:
    """표 선택 기억을 정리 범위에서 지우고 지운 건수 반환"""
    keys = _table_selection_keys(conn, root_dirs)
    if not keys:
        return 0
    with transaction(conn):
        conn.executemany(
            f"DELETE FROM {TABLE_SELECTION_TABLE_NAME} WHERE root_key = ? AND filename = ?",
            keys,
        )
    return len(keys)


def clear_table_view_positions(conn: sqlite3.Connection, root_dirs: Sequence[str] | None = None) -> int:
    """표 보기 상태에서 맨 위 행과 포커스 행 위치 기록만 지우고 고친 레코드 수 반환

    - 폴더별 검색, 열 필터, 정렬, 묶기/접힘, 칩처럼 위치가 아닌 키는 그대로 둠
    - 위치 키가 없던 레코드는 건드리지 않고, 남는 키가 없으면 레코드 자체를 지움
    """
    with transaction(conn):
        conn.execute(_VIEW_STATE_TABLE_SQL)
        rows = conn.execute(
            f"SELECT root_key, state_json FROM {TABLE_VIEW_STATE_TABLE_NAME}"
        ).fetchall()
        position_keys = (VIEW_STATE_TOP_FILENAME_KEY, VIEW_STATE_FOCUS_FILENAME_KEY)
        changed = 0
        for row in rows:
            root_key = str(row[0])
            if root_dirs is not None and not _root_key_in_scope(root_key, root_dirs):
                continue
            state = _decode_view_state(row[1])
            if not any(key in state for key in position_keys):
                continue
            for key in position_keys:
                state.pop(key, None)
            if any(key != VIEW_STATE_SCHEMA_KEY for key in state):
                payload = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
                conn.execute(
                    f"UPDATE {TABLE_VIEW_STATE_TABLE_NAME} SET state_json = ? WHERE root_key = ?",
                    (payload, root_key),
                )
            else:
                conn.execute(
                    f"DELETE FROM {TABLE_VIEW_STATE_TABLE_NAME} WHERE root_key = ?",
                    (root_key,),
                )
            changed += 1
    return changed


class WorkRecordRepository:
    """영상별 지정, 크기 조절 방식, 표 선택 작업 기록을 공유 연결로 읽고 쓰는 저장소

    - 연결 수명과 DB 오류 흡수는 주입받은 `AnalysisConnection`이 맡음
    - 조회, 저장은 공유 연결을 쓰고, 한 번 부르는 판정(크기, 동기화, 새로 고침)은 호출 전용 연결로 수행
    """

    def __init__(self, connection: AnalysisConnection) -> None:
        self._connection: AnalysisConnection = connection

    def count_manual_targets(self, root_dirs: Sequence[str] | None = None) -> int:
        """영상별 출력 해상도 직접 지정 건수. root_dirs를 주면 그 작업 폴더 키의 지정만 셈"""
        return self._connection.run(lambda conn: count_manual_targets(conn, root_dirs), 0)

    def count_scale_algorithms(self, root_dirs: Sequence[str] | None = None) -> int:
        """영상별 크기 조절 방식 지정 건수. root_dirs를 주면 그 작업 폴더 키의 지정만 셈"""
        return self._connection.run(
            lambda conn: count_manual_targets(conn, root_dirs, table=SCALE_ALGORITHM_TABLE), 0
        )

    def manual_target_sizes(self) -> set[int]:
        """출력 해상도 직접 지정 행이 남긴 파일 크기 집합(스캔 지문 대조 범위 축소용)"""
        return self._connection.run_isolated(manual_target_sizes, set())

    def scale_algorithm_sizes(self) -> set[int]:
        """크기 조절 방식 지정 행이 남긴 파일 크기 집합(스캔 지문 대조 범위 축소용)"""
        return self._connection.run_isolated(
            lambda conn: manual_target_sizes(conn, table=SCALE_ALGORITHM_TABLE), set()
        )

    def sync_manual_target_designations(
        self, found: Mapping[str, ContentIdentity], root_dir: str
    ) -> WorkValueSync:
        """스캔이 확인한 내용 키로 출력 해상도 직접 지정을 새 경로(다른 작업 폴더 포함)에 붙임"""
        return self._connection.run_isolated(
            lambda conn: sync_manual_target_designations(conn, found=found, root_spec=root_dir),
            WorkValueSync(),
        )

    def sync_scale_algorithm_designations(
        self, found: Mapping[str, ContentIdentity], root_dir: str
    ) -> WorkValueSync:
        """스캔이 확인한 내용 키로 크기 조절 방식 지정을 새 경로(다른 작업 폴더 포함)에 붙임"""
        return self._connection.run_isolated(
            lambda conn: sync_scale_algorithm_designations(conn, found=found, root_spec=root_dir),
            WorkValueSync(),
        )

    def clear_manual_targets(
        self,
        root_dirs: Sequence[str] | None = None,
        filenames: Sequence[str] | None = None,
        *,
        strict: bool = False,
    ) -> int:
        """영상별 직접 지정을 지우고 지운 건수 반환(filenames를 주면 그 파일명 행만 지움, strict면 오류를 올림)"""
        if strict:
            return self._connection.run_strict(lambda conn: clear_manual_targets(conn, root_dirs, filenames))
        return self._connection.run(lambda conn: clear_manual_targets(conn, root_dirs, filenames), 0)

    def clear_scale_algorithms(
        self,
        root_dirs: Sequence[str] | None = None,
        filenames: Sequence[str] | None = None,
        *,
        strict: bool = False,
    ) -> int:
        """영상별 크기 조절 방식 지정을 지우고 지운 건수 반환(filenames를 주면 그 파일명 행만 지움, strict면 오류를 올림)"""
        if strict:
            return self._connection.run_strict(
                lambda conn: clear_manual_targets(conn, root_dirs, filenames, table=SCALE_ALGORITHM_TABLE)
            )
        return self._connection.run(
            lambda conn: clear_manual_targets(conn, root_dirs, filenames, table=SCALE_ALGORITHM_TABLE),
            0,
        )

    def count_table_selections(self, root_dirs: Sequence[str] | None = None) -> int:
        """표 선택 기억(작업 폴더별 선택 파일명) 건수. root_dirs를 주면 그 작업 폴더 키만 셈"""
        return self._connection.run(lambda conn: count_table_selections(conn, root_dirs), 0)

    def clear_table_selections(self, root_dirs: Sequence[str] | None = None) -> int:
        """표 선택 기억을 지우고 지운 건수 반환"""
        return self._connection.run(lambda conn: clear_table_selections(conn, root_dirs), 0)

    def clear_table_view_positions(self, root_dirs: Sequence[str] | None = None) -> int:
        """표 보기 상태에서 맨 위/포커스 행 위치 기록만 지우고 고친 건수 반환"""
        return self._connection.run(
            lambda conn: clear_table_view_positions(conn, root_dirs), 0
        )

    def read_manual_targets(
        self, legacy: Mapping[str, Mapping[str, str]], *, strict: bool = False
    ) -> dict[str, dict[str, str]]:
        """작업 폴더별 출력 해상도 직접 지정 맵을 전용 테이블에서 읽음

        - 테이블을 처음 만드는 때만 설정 파일에 남은 옛 맵(legacy)을 옮김
        - DB를 쓸 수 없으면 legacy 사본을 반환해 현재 세션의 지정이 사라지지 않게 함
        - strict면 DB 오류를 기본값으로 바꾸지 않고 올림
        """
        fallback = copy_manual_targets(legacy)
        if strict:
            return self._connection.run_strict(lambda conn: read_manual_targets(conn, fallback))
        return self._connection.run(lambda conn: read_manual_targets(conn, fallback), fallback)

    def read_scale_algorithms(self, *, strict: bool = False) -> dict[str, dict[str, str]]:
        """작업 폴더별 크기 조절 방식 지정 맵을 전용 테이블에서 읽음(옛 맵 이전 없음, strict면 오류를 올림)"""
        if strict:
            return self._connection.run_strict(
                lambda conn: read_manual_targets(conn, {}, table=SCALE_ALGORITHM_TABLE)
            )
        return self._connection.run(
            lambda conn: read_manual_targets(conn, {}, table=SCALE_ALGORITHM_TABLE), {}
        )

    def write_manual_targets(self, store: Mapping[str, Mapping[str, str]]) -> None:
        """작업 폴더별 직접 지정 맵 전체를 전용 테이블에 한 트랜잭션으로 교체 저장"""
        self._connection.run(lambda conn: write_manual_targets(conn, store), None)

    def write_scale_algorithms(self, store: Mapping[str, Mapping[str, str]]) -> None:
        """작업 폴더별 크기 조절 방식 지정 맵 전체를 전용 테이블에 한 트랜잭션으로 교체 저장"""
        self._connection.run(
            lambda conn: write_manual_targets(conn, store, table=SCALE_ALGORITHM_TABLE), None
        )

    def refresh_manual_target_identities(self, root_dir: str, filenames: Iterable[str]) -> int:
        """출력 해상도 직접 지정 행의 내용 키를 지금 파일에서 다시 읽어 채움. 채운 행 수 반환"""
        targets = _refresh_targets(root_dir, filenames)
        if not targets:
            return 0
        return self._connection.run_isolated(
            lambda conn: refresh_manual_target_identities(conn, targets), 0
        )

    def refresh_scale_algorithm_identities(self, root_dir: str, filenames: Iterable[str]) -> int:
        """크기 조절 방식 지정 행의 내용 키를 지금 파일에서 다시 읽어 채움. 채운 행 수 반환"""
        targets = _refresh_targets(root_dir, filenames)
        if not targets:
            return 0
        return self._connection.run_isolated(
            lambda conn: refresh_manual_target_identities(conn, targets, table=SCALE_ALGORITHM_TABLE),
            0,
        )

    def read_manual_target_rows(self) -> list[WorkValueRow]:
        """출력 해상도 직접 지정 행 전체를 저장 값 그대로 읽음. 백업에 씀"""
        return self._connection.run(read_manual_target_rows, [])

    def read_scale_algorithm_rows(self) -> list[WorkValueRow]:
        """크기 조절 방식 지정 행 전체를 저장 값 그대로 읽음. 백업에 씀"""
        return self._connection.run(
            lambda conn: read_manual_target_rows(conn, table=SCALE_ALGORITHM_TABLE), []
        )

    def read_table_selection(self, root_key: str) -> set[str]:
        """작업 폴더에 마지막으로 선택되어 있던 영상 파일명 집합을 전용 테이블에서 읽음"""
        if not root_key:
            return set()
        return self._connection.run(lambda conn: read_table_selection(conn, root_key), set())

    def write_table_selection(self, root_key: str, filenames: Iterable[str]) -> None:
        """작업 폴더에 선택된 영상 파일명 집합을 전용 테이블에 한 트랜잭션으로 교체 저장"""
        if not root_key:
            return
        names = list(dict.fromkeys(filenames))
        self._connection.run(lambda conn: write_table_selection(conn, root_key, names), None)

    def read_table_view_state(self, root_key: str) -> dict[str, object]:
        """작업 폴더에 마지막으로 저장한 표 보기 상태 사전을 전용 테이블에서 읽음"""
        if not root_key:
            return {}
        return self._connection.run(lambda conn: read_table_view_state(conn, root_key), {})

    def write_table_view_state(self, root_key: str, state: Mapping[str, object]) -> bool:
        """작업 폴더의 표 보기 상태 사전에 값을 합쳐 저장(미상 키 보존), 성공 여부 반환"""
        if not root_key:
            return False
        values = dict(state)
        return self._connection.run(
            lambda conn: write_table_view_state(conn, root_key, values), False
        )


def _refresh_targets(root_dir: str, filenames: Iterable[str]) -> list[tuple[str, str]]:
    """새로 고칠 지정 행의 (정규화 작업 폴더 키, 파일명). 빈 이름은 뺌

    - 파일명을 반복해 넘겨도 행 하나만 갱신하도록 중복을 없앰
    """
    key = normalize_root_key(root_dir)
    return [(key, name) for name in dict.fromkeys(filenames) if name]


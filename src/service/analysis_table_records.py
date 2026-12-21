"""분석 캐시 DB의 표 선택 기억과 표 보기 상태 저장 모듈

- 정리 범위(root_dirs)에 드는 행만 세거나 지워 다른 작업 폴더의 기록을 건드리지 않음
- 작업 폴더 키는 정규화된 폴더 목록 문자열이며, 범위 판정은 저장된 키의 모든 폴더가 범위 안일 때만 참
- 표 보기 상태는 폴더별 JSON 사전 하나로 두고, 쓰기는 기존 사전에 값을 합쳐 미상 키를 보존함
- 손상된 보기 상태 원문은 `.corrupt-<나노초>` 이름의 손상 기록으로 보존한 뒤 덮어씀
"""

import json
import logging
import sqlite3
import time
from collections.abc import Iterable, Mapping, Sequence

from src.service.analysis_connection import AnalysisConnection
from src.service.analysis_work_records import root_key_in_scope
from src.service.sql_transaction import transaction

logger = logging.getLogger(__name__)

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


def _table_selection_keys(conn: sqlite3.Connection, root_dirs: Sequence[str] | None) -> list[tuple[str, str]]:
    """정리 범위에 드는 표 선택 행의 (작업 폴더 키, 파일명) 목록"""
    conn.execute(_TABLE_SELECTION_TABLE_SQL)
    rows = conn.execute(f"SELECT root_key, filename FROM {TABLE_SELECTION_TABLE_NAME}").fetchall()
    return [
        (str(row[0]), str(row[1]))
        for row in rows
        if root_dirs is None or root_key_in_scope(str(row[0]), root_dirs)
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
            if root_dirs is not None and not root_key_in_scope(root_key, root_dirs):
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


class TableRecordRepository:
    """표 선택 기억과 표 보기 상태를 공유 연결로 읽고 쓰는 저장소

    - 연결 수명과 DB 오류 흡수는 주입받은 `AnalysisConnection`이 맡음
    """

    def __init__(self, connection: AnalysisConnection) -> None:
        self._connection: AnalysisConnection = connection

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

"""화질 분석 저장소의 영상별 지정 조회, 검증, 저장과 지정 이동을 맡는 Repository

- 수동 VR 보호, 잘라내기 제외, 사용자 지정 활성 화면, 여백 확인 표시 네 표의 범위 연산과 행 정리를 한 곳에 모음
- 저장 시점 파일 식별 값(크기, 수정 시각, 내용 지문)을 함께 남겨 같은 경로의 파일이 바뀌면 읽을 때 버림
- 조회가 걸러 낸 행 정리는 연결 소유자의 짧은 잠금 대기 연결로 시도하고 실패해도 조회 결과를 돌려줌
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from typing import NamedTuple, TypeVar

from src.core.analysis.frame_crop_region import ActiveRegion, normalize_manual_active_frame
from src.core.models import ActiveFrame
from src.core.workspace_paths import is_within_roots
from src.service.analysis_probe_repository import FileKey
from src.service.designation_content import (
    ContentIdentity,
    ContentMove,
    fill_missing_fingerprints,
    mismatched_paths,
    optional_text,
    sync_path_designations,
)
from src.service.frame_analysis.frame_analysis_schema import (
    CONTENT_KEY_COLUMN_NAMES,
    FRAME_ANALYSIS_CROP_TABLE,
    FRAME_ANALYSIS_LEGACY_TABLE,
    FRAME_ANALYSIS_MANUAL_FRAME_TABLE,
    FRAME_ANALYSIS_REVIEW_ACK_TABLE,
    FRAME_ANALYSIS_TABLE,
    FRAME_ANALYSIS_VR_TABLE,
    computed_fingerprint,
    stored_fingerprint,
)
from src.service.frame_analysis.frame_store_connections import FrameStoreConnections
from src.service.frame_override_rows import (
    MANUAL_FRAME_MATCH_COLUMNS,
    REVIEW_ACK_MATCH_COLUMNS,
    file_identity,
    identity_check,
    optional_int,
    review_region_box,
    validated_crop_exclusion_rows,
    validated_manual_rows,
    validated_review_ack_rows,
    write_row_changes,
)
from src.service.sql_transaction import transaction

_T = TypeVar("_T")


class VrOverrideRow(NamedTuple):
    """수동 VR 보호 지정 행의 읽기 값(백업용, 경로와 저장 값 그대로)"""

    source_path: str
    manual_vr: int
    filesize_bytes: int | None
    mtime_ns: int | None
    fingerprint: str | None


class CropExclusionRow(NamedTuple):
    """잘라내기 제외 지정 행의 읽기 값(백업용, 경로와 저장 값 그대로)"""

    source_path: str
    exclude_crop: int
    filesize_bytes: int | None
    mtime_ns: int | None
    fingerprint: str | None


class ManualActiveFrameRow(NamedTuple):
    """사용자 지정 활성 화면 행의 읽기 값(백업용, 경로와 저장 값 그대로)"""

    source_path: str
    manual_x: int
    manual_y: int
    manual_width: int
    manual_height: int
    filesize_bytes: int | None
    mtime_ns: int | None
    fingerprint: str | None


def _path_rows(conn: sqlite3.Connection, table: str, root_dirs: Sequence[str] | None) -> list[str]:
    """경로 열 하나만 가진 지정 테이블에서 정리 범위에 드는 경로 목록"""
    rows = conn.execute(f"SELECT source_path FROM {table}").fetchall()
    return [str(row[0]) for row in rows if root_dirs is None or is_within_roots(str(row[0]), root_dirs)]


def _delete_path_rows(conn: sqlite3.Connection, table: str, root_dirs: Sequence[str] | None) -> int:
    """경로 열 하나만 가진 지정 테이블의 범위 행을 지우고 지운 건수 반환"""
    paths = _path_rows(conn, table, root_dirs)
    if not paths:
        return 0
    with transaction(conn):
        conn.executemany(f"DELETE FROM {table} WHERE source_path = ?", [(path,) for path in paths])
    return len(paths)


def _scope_rows(
    conn: sqlite3.Connection,
    table: str,
    columns: Sequence[str],
    root_dirs: Sequence[str] | None,
    convert: Callable[[tuple[object, ...]], _T],
) -> list[_T]:
    """경로 지정 표에서 정리 범위에 드는 행을 지정한 형으로 읽음"""
    rows = conn.execute(f"SELECT {', '.join(columns)} FROM {table}").fetchall()
    return [convert(tuple(row)) for row in rows if root_dirs is None or is_within_roots(str(row[0]), root_dirs)]


def _vr_override_row(row: tuple[object, ...]) -> VrOverrideRow:
    """질의 행을 수동 VR 보호 읽기 값으로 바꿈"""
    return VrOverrideRow(str(row[0]), int(str(row[1])), optional_int(row[2]), optional_int(row[3]), optional_text(row[4]))


def _crop_exclusion_row(row: tuple[object, ...]) -> CropExclusionRow:
    """질의 행을 잘라내기 제외 읽기 값으로 바꿈"""
    return CropExclusionRow(str(row[0]), int(str(row[1])), optional_int(row[2]), optional_int(row[3]), optional_text(row[4]))


def _manual_active_frame_row(row: tuple[object, ...]) -> ManualActiveFrameRow:
    """질의 행을 사용자 지정 활성 화면 읽기 값으로 바꿈"""
    return ManualActiveFrameRow(
        str(row[0]),
        int(str(row[1])),
        int(str(row[2])),
        int(str(row[3])),
        int(str(row[4])),
        optional_int(row[5]),
        optional_int(row[6]),
        optional_text(row[7]),
    )


def _kept_with_matching_content(
    rows: Sequence[Sequence[object]],
    kept: Sequence[str],
    *,
    fingerprint_index: int,
    identity_overrides: Mapping[str, tuple[int, int]] | None,
) -> list[str]:
    """유지 목록에서 지금 파일 내용이 저장 지문과 다른 경로를 뺀 목록

    - 같은 이름, 크기, 수정 시각이어도 내용이 다르면 지정을 붙이지 않음
    - 다른 파일을 띄우는 조회(`identity_overrides`)의 경로는 그 파일의 지정일 수 있어 그대로 둠
    """
    overridden = set() if identity_overrides is None else set(identity_overrides)
    stored = {str(row[0]): optional_text(row[fingerprint_index]) for row in rows}
    bad = mismatched_paths([(path, stored.get(path)) for path in kept if path not in overridden])
    return [path for path in kept if path not in bad]


class FrameDesignationRepository:
    """화질 분석 저장소의 영상별 지정 조회, 저장, 범위 정리와 지정 이동을 맡는 협력 객체

    - 연결 수명과 잠금 재시도는 주입받은 `FrameStoreConnections`가 맡고 이 객체는 지정 행 입출력만 함
    - 저장 값의 유효성 판정은 `frame_override_rows`의 검증 함수를 그대로 재사용
    """

    def __init__(self, connections: FrameStoreConnections) -> None:
        self._connections: FrameStoreConnections = connections

    def count_crop_exclusions(self, root_dirs: Sequence[str] | None = None) -> int:
        """검은 여백 잘라내기 제외 지정 건수. root_dirs를 주면 그 범위 경로만 셈"""
        return self._connections.run(lambda conn: len(_path_rows(conn, FRAME_ANALYSIS_CROP_TABLE, root_dirs)))

    def clear_crop_exclusions(self, root_dirs: Sequence[str] | None = None) -> int:
        """검은 여백 잘라내기 제외 지정을 지우고 지운 건수 반환"""
        return self._connections.run(lambda conn: _delete_path_rows(conn, FRAME_ANALYSIS_CROP_TABLE, root_dirs))

    def count_manual_active_frames(self, root_dirs: Sequence[str] | None = None) -> int:
        """사용자 지정 활성 화면 건수. root_dirs를 주면 그 범위 경로만 셈"""
        return self._connections.run(lambda conn: len(_path_rows(conn, FRAME_ANALYSIS_MANUAL_FRAME_TABLE, root_dirs)))

    def clear_manual_active_frames(self, root_dirs: Sequence[str] | None = None) -> int:
        """사용자 지정 활성 화면을 지우고 지운 건수 반환"""
        return self._connections.run(lambda conn: _delete_path_rows(conn, FRAME_ANALYSIS_MANUAL_FRAME_TABLE, root_dirs))

    def count_vr_overrides(self, root_dirs: Sequence[str] | None = None) -> int:
        """수동 VR 보호 지정 건수. root_dirs를 주면 그 범위 경로만 셈"""
        return self._connections.run(lambda conn: len(_path_rows(conn, FRAME_ANALYSIS_VR_TABLE, root_dirs)))

    def count_crop_review_acks(self, root_dirs: Sequence[str] | None = None) -> int:
        """여백 확인 필요 표시를 확인한 기록 건수. root_dirs를 주면 그 범위 경로만 셈"""
        return self._connections.run(lambda conn: len(_path_rows(conn, FRAME_ANALYSIS_REVIEW_ACK_TABLE, root_dirs)))

    def clear_crop_review_acks(self, root_dirs: Sequence[str] | None = None) -> int:
        """여백 확인 표시 기록을 지워 분석 캐시를 지운 뒤에도 경고가 다시 뜨게 함"""
        return self._connections.run(lambda conn: _delete_path_rows(conn, FRAME_ANALYSIS_REVIEW_ACK_TABLE, root_dirs))

    def clear_vr_overrides(self, root_dirs: Sequence[str] | None = None) -> int:
        """수동 VR 보호 지정을 지우고 지운 건수 반환"""
        return self._connections.run(lambda conn: _delete_path_rows(conn, FRAME_ANALYSIS_VR_TABLE, root_dirs))


    def load_vr_overrides(
        self,
        paths: Sequence[str],
        *,
        identity_overrides: Mapping[str, tuple[int, int]] | None = None,
    ) -> frozenset[str]:
        """수동 VR 보호로 저장된 전체 경로 집합 조회

        - 저장 시점 내용 지문이 지금 파일과 다르면(같은 이름, 크기, 수정 시각이어도) 그 경로를 빼고 행은 남김
        - `identity_overrides`에 있는 경로는 그 파일 대신 지정한 (크기, 수정 시각)과 맞춰 보고, 맞지 않는
          행은 결과 파일용 지정일 수 있어 이번 조회에서만 건너뜀
        - 지문을 아직 모르는 행과 파일을 읽지 못한 행은 종전처럼 경로로만 판정
        """

        def _select(conn: sqlite3.Connection) -> frozenset[str]:
            keys = list(dict.fromkeys(path for path in paths if path))
            if not keys:
                return frozenset()
            placeholders = ", ".join("?" * len(keys))
            rows = conn.execute(
                f"SELECT source_path, filesize_bytes, mtime_ns, fingerprint"
                f" FROM {FRAME_ANALYSIS_VR_TABLE}"
                f" WHERE manual_vr = 1 AND source_path IN ({placeholders})",
                keys,
            ).fetchall()
            kept: list[str] = []
            for row in rows:
                path = str(row[0])
                override = (
                    None if identity_overrides is None else identity_overrides.get(path)
                )
                stale, _stamp, _readable = identity_check(
                    path, optional_int(row[1]), optional_int(row[2]), override
                )
                if not stale:
                    kept.append(path)
            return frozenset(
                _kept_with_matching_content(
                    rows,
                    kept,
                    fingerprint_index=3,
                    identity_overrides=identity_overrides,
                )
            )

        return self._connections.run(_select)

    def set_vr_override(self, *, source_path: str, filename: str, manual_vr: bool) -> None:
        """수동 VR 보호를 저장하고 그 영상의 캐시 결과를 지워 다시 분석하게 함

        - 보호 여부에 따라 활성 화면과 축소 후보가 달라지므로 낡은 측정 결과를 남기지 않음
        - 측정 행은 내용 키로 식별하므로 이름이 바뀐 영상도 지우려면 그 경로의 내용 키를 풀어 씀.
          지문을 확인하지 못하면 옛 파일명 키 행만 지움
        - 저장하는 지정 행에도 내용 키를 함께 남겨 파일을 옮기거나 복사해도 지정을 찾음
        """
        identity = file_identity(source_path)
        fingerprint: str | None = None
        if identity is not None:
            key: FileKey = (filename, identity[0], identity[1])
            fingerprint = self._connections.run(lambda conn: stored_fingerprint(conn, source_path, key))
            if fingerprint is None:
                fingerprint = computed_fingerprint(source_path, identity[0])

        def _write(conn: sqlite3.Connection) -> None:
            with transaction(conn):
                if manual_vr:
                    conn.execute(
                        f"INSERT OR REPLACE INTO {FRAME_ANALYSIS_VR_TABLE}"
                        " (source_path, manual_vr, filesize_bytes, mtime_ns, fingerprint)"
                        " VALUES (?, 1, ?, ?, ?)",
                        (
                            source_path,
                            None if identity is None else identity[0],
                            None if identity is None else identity[1],
                            fingerprint,
                        ),
                    )
                else:
                    conn.execute(
                        f"DELETE FROM {FRAME_ANALYSIS_VR_TABLE} WHERE source_path = ?",
                        (source_path,),
                    )
                if identity is not None and fingerprint is not None:
                    conn.execute(
                        f"DELETE FROM {FRAME_ANALYSIS_TABLE} "
                        f"WHERE {CONTENT_KEY_COLUMN_NAMES[0]} = ? AND {CONTENT_KEY_COLUMN_NAMES[1]} = ?",
                        (identity[0], fingerprint),
                    )
                conn.execute(f"DELETE FROM {FRAME_ANALYSIS_TABLE} WHERE filename = ?", (filename,))
                conn.execute(f"DELETE FROM {FRAME_ANALYSIS_LEGACY_TABLE} WHERE filename = ?", (filename,))

        self._connections.run(_write)


    def load_crop_exclusions(
        self,
        paths: Sequence[str],
        *,
        identity_overrides: Mapping[str, tuple[int, int]] | None = None,
    ) -> frozenset[str]:
        """영상별 검은 여백 잘라내기 제외로 저장된 전체 경로 집합 조회

        - 저장 시점의 파일 크기와 수정 시각이 지금 파일과 다르면 원본이 바뀐 행이라 그 경로를 빼고,
          행은 지우지 않음(원본 교체 인코딩 뒤 보관 원본 비교가 이 행을 씀)
        - `identity_overrides`에 있는 경로는 그 파일 대신 지정한 (크기, 수정 시각)과 맞춰 보고,
          맞지 않는 행은 지우지 않고 이번 조회에서만 건너뜀(결과 파일 경로의 지정일 수 있음)
        - 식별 값이 없던 행은 이 기회에 지금 값으로 채움
        """

        def _select(conn: sqlite3.Connection) -> frozenset[str]:
            keys = list(dict.fromkeys(path for path in paths if path))
            if not keys:
                return frozenset()
            placeholders = ", ".join("?" * len(keys))
            rows = conn.execute(
                f"SELECT source_path, exclude_crop, filesize_bytes, mtime_ns, fingerprint"
                f" FROM {FRAME_ANALYSIS_CROP_TABLE}"
                f" WHERE exclude_crop = 1 AND source_path IN ({placeholders})",
                keys,
            ).fetchall()
            kept, stamped = validated_crop_exclusion_rows(
                [row[:4] for row in rows], identity_overrides=identity_overrides
            )
            self._clean_rows_best_effort(
                table=FRAME_ANALYSIS_CROP_TABLE,
                stamped=stamped,
            )
            return frozenset(
                _kept_with_matching_content(
                    rows, kept, fingerprint_index=4, identity_overrides=identity_overrides
                )
            )

        return self._connections.run(_select)

    def set_crop_exclusion(self, source_path: str, excluded: bool) -> None:
        """영상별 검은 여백 잘라내기 제외를 저장. 분석 캐시는 지우지 않음

        - 활성 화면과 축소 후보는 그대로 유효하며 판정 입력에서만 잘라내기를 건너뜀
        - 저장 시점 파일 크기, 수정 시각, 내용 지문을 함께 남겨, 같은 경로의 파일이 바뀌면 읽을 때 버림
        """
        if not source_path:
            return
        identity = file_identity(source_path) if excluded else None
        fingerprint = None if identity is None else computed_fingerprint(source_path, identity[0])

        def _write(conn: sqlite3.Connection) -> None:
            with transaction(conn):
                if excluded:
                    conn.execute(
                        f"INSERT OR REPLACE INTO {FRAME_ANALYSIS_CROP_TABLE}"
                        " (source_path, exclude_crop, filesize_bytes, mtime_ns, fingerprint)"
                        " VALUES (?, 1, ?, ?, ?)",
                        (
                            source_path,
                            None if identity is None else identity[0],
                            None if identity is None else identity[1],
                            fingerprint,
                        ),
                    )
                else:
                    conn.execute(
                        f"DELETE FROM {FRAME_ANALYSIS_CROP_TABLE} WHERE source_path = ?",
                        (source_path,),
                    )

        self._connections.run(_write)


    def load_manual_active_frames(
        self,
        frame_sizes: Mapping[str, tuple[int, int]],
        *,
        identity_overrides: Mapping[str, tuple[int, int]] | None = None,
    ) -> dict[str, ActiveFrame]:
        """영상별 사용자 지정 활성 화면을 경로별로 조회

        - `frame_sizes`는 경로별 지금 프레임 (가로, 세로) 크기이며, 저장 값이 그 프레임을 벗어나면 버림
        - 저장 시점의 파일 크기와 수정 시각이 지금 파일과 다르면 원본이 바뀐 행이라 그 경로를 빼고,
          행은 지우지 않음(원본 교체 인코딩 뒤 보관 원본 비교가 이 행을 씀)
        - `identity_overrides`의 처리는 `load_crop_exclusions`와 같고, 지금 프레임을 벗어난 행은 지움
        - 식별 값이 없던 행은 이 기회에 지금 값으로 채움
        """

        def _select(conn: sqlite3.Connection) -> dict[str, ActiveFrame]:
            keys = list(dict.fromkeys(path for path in frame_sizes if path))
            if not keys:
                return {}
            placeholders = ", ".join("?" * len(keys))
            rows = conn.execute(
                f"SELECT source_path, manual_width, manual_height, manual_x, manual_y,"
                f" filesize_bytes, mtime_ns, fingerprint FROM {FRAME_ANALYSIS_MANUAL_FRAME_TABLE}"
                f" WHERE source_path IN ({placeholders})",
                keys,
            ).fetchall()
            frames, dropped, stamped = validated_manual_rows(
                [row[:7] for row in rows], frame_sizes, identity_overrides=identity_overrides
            )
            self._clean_rows_best_effort(
                table=FRAME_ANALYSIS_MANUAL_FRAME_TABLE,
                drop_columns=MANUAL_FRAME_MATCH_COLUMNS,
                dropped=dropped,
                stamped=stamped,
            )
            kept = _kept_with_matching_content(
                rows, list(frames), fingerprint_index=7, identity_overrides=identity_overrides
            )
            return {path: frames[path] for path in kept}

        return self._connections.run(_select)

    def set_manual_active_frame(
        self,
        source_path: str,
        frame: ActiveFrame | None,
        *,
        frame_width: int,
        frame_height: int,
    ) -> None:
        """영상별 사용자 지정 활성 화면을 저장. None이면 지워 자동 감지 결과로 되돌림

        - 저장 전 `normalize_manual_active_frame`으로 프레임 안의 짝수 크기와 좌표로 맞추고,
          전체 프레임과 같아지면 지움으로 처리
        - 저장 시점 파일 크기, 수정 시각, 내용 지문을 함께 남겨, 같은 경로의 파일이 바뀌면 읽을 때 버림
        - 분석 캐시는 지우지 않음. 활성 화면은 판정 입력에서만 바뀌고 측정 결과는 그대로 씀
        """
        if not source_path:
            return
        normalized = None if frame is None else normalize_manual_active_frame(frame, frame_width, frame_height)
        identity = None if normalized is None else file_identity(source_path)
        fingerprint = (
            None
            if identity is None
            else computed_fingerprint(source_path, identity[0])
        )

        def _write(conn: sqlite3.Connection) -> None:
            with transaction(conn):
                conn.execute(
                    f"DELETE FROM {FRAME_ANALYSIS_MANUAL_FRAME_TABLE} WHERE source_path = ?",
                    (source_path,),
                )
                if normalized is not None:
                    conn.execute(
                        f"INSERT OR REPLACE INTO {FRAME_ANALYSIS_MANUAL_FRAME_TABLE}"
                        " (source_path, manual_x, manual_y, manual_width, manual_height,"
                        " filesize_bytes, mtime_ns, fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            source_path,
                            normalized.x,
                            normalized.y,
                            normalized.width,
                            normalized.height,
                            None if identity is None else identity[0],
                            None if identity is None else identity[1],
                            fingerprint,
                        ),
                    )

        self._connections.run(_write)


    def read_vr_override_rows(self, root_dirs: Sequence[str] | None = None) -> list[VrOverrideRow]:
        """수동 VR 보호 지정 행을 정리 범위에서 읽음. 검증 없이 저장 값 그대로 돌려 백업에 씀"""

        def _select(conn: sqlite3.Connection) -> list[VrOverrideRow]:
            return _scope_rows(
                conn,
                FRAME_ANALYSIS_VR_TABLE,
                ("source_path", "manual_vr", "filesize_bytes", "mtime_ns", "fingerprint"),
                root_dirs,
                _vr_override_row,
            )

        return self._connections.run(_select)

    def read_crop_exclusion_rows(self, root_dirs: Sequence[str] | None = None) -> list[CropExclusionRow]:
        """잘라내기 제외 지정 행을 정리 범위에서 읽음. 검증 없이 저장 값 그대로 돌려 백업에 씀"""

        def _select(conn: sqlite3.Connection) -> list[CropExclusionRow]:
            return _scope_rows(
                conn,
                FRAME_ANALYSIS_CROP_TABLE,
                ("source_path", "exclude_crop", "filesize_bytes", "mtime_ns", "fingerprint"),
                root_dirs,
                _crop_exclusion_row,
            )

        return self._connections.run(_select)

    def read_manual_active_frame_rows(
        self, root_dirs: Sequence[str] | None = None
    ) -> list[ManualActiveFrameRow]:
        """사용자 지정 활성 화면 행을 정리 범위에서 읽음. 검증 없이 저장 값 그대로 돌려 백업에 씀"""

        def _select(conn: sqlite3.Connection) -> list[ManualActiveFrameRow]:
            return _scope_rows(
                conn,
                FRAME_ANALYSIS_MANUAL_FRAME_TABLE,
                (
                    "source_path",
                    "manual_x",
                    "manual_y",
                    "manual_width",
                    "manual_height",
                    "filesize_bytes",
                    "mtime_ns",
                    "fingerprint",
                ),
                root_dirs,
                _manual_active_frame_row,
            )

        return self._connections.run(_select)


    def load_crop_review_acknowledged(
        self,
        regions: Mapping[str, tuple[int, int, int, int]],
        *,
        identity_overrides: Mapping[str, tuple[int, int]] | None = None,
    ) -> frozenset[str]:
        """어두운 근거 무시 자동 크롭을 사용자가 확인한 경로 집합 조회

        - `regions`는 경로별 자동 감지 활성 화면 (너비, 높이, x, y)이며, 저장 값과 다르면 새 분석이 다른
          영역으로 같은 경고를 낸 것이므로 그 경로를 빼고 행을 지움
        - 저장 시점의 파일 크기와 수정 시각이 지금 파일과 다르면 원본이 바뀐 행이라 그 경로를 빼고 행을 지움
        - 영역을 모르는 경로는 비교할 수 없으므로 빼고 지움
        - `identity_overrides`의 처리는 `load_crop_exclusions`와 같음. 다른 파일을 띄우는 조회에서 식별 값이
          맞지 않는 행은 결과 파일용 확인 표시일 수 있어 지우지 않고 그 조회에서만 건너뜀
        """

        def _select(conn: sqlite3.Connection) -> frozenset[str]:
            keys = list(dict.fromkeys(path for path in regions if path))
            if not keys:
                return frozenset()
            placeholders = ", ".join("?" * len(keys))
            rows = conn.execute(
                f"SELECT source_path, region_width, region_height, region_x, region_y,"
                f" filesize_bytes, mtime_ns FROM {FRAME_ANALYSIS_REVIEW_ACK_TABLE}"
                f" WHERE source_path IN ({placeholders})",
                keys,
            ).fetchall()
            kept, dropped, stamped = validated_review_ack_rows(rows, regions, identity_overrides=identity_overrides)
            self._clean_rows_best_effort(
                table=FRAME_ANALYSIS_REVIEW_ACK_TABLE,
                drop_columns=REVIEW_ACK_MATCH_COLUMNS,
                dropped=dropped,
                stamped=stamped,
            )
            return frozenset(kept)

        return self._connections.run(_select)

    def set_crop_review_acknowledged(self, source_path: str, region: ActiveRegion | None) -> None:
        """영상의 여백 확인 필요 표시를 확인한 것으로 저장. None이면 지워 표시를 되살림

        - 자동 감지 영역을 함께 남겨, 다시 분석해 다른 영역이 나오면 그 표시를 지우고 경고를 되살림
        - 저장 시점 파일 크기와 수정 시각을 함께 남겨, 같은 경로의 파일이 바뀌면 읽을 때 버림
        - 분석 캐시는 지우지 않음. 확인 여부는 보류 판정 입력에서만 씀
        """
        if not source_path:
            return

        def _write(conn: sqlite3.Connection) -> None:
            with transaction(conn):
                conn.execute(
                    f"DELETE FROM {FRAME_ANALYSIS_REVIEW_ACK_TABLE} WHERE source_path = ?",
                    (source_path,),
                )
                if region is not None:
                    identity = file_identity(source_path)
                    box = review_region_box(region)
                    conn.execute(
                        f"INSERT OR REPLACE INTO {FRAME_ANALYSIS_REVIEW_ACK_TABLE}"
                        " (source_path, region_width, region_height, region_x, region_y,"
                        " filesize_bytes, mtime_ns) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            source_path,
                            box[0],
                            box[1],
                            box[2],
                            box[3],
                            None if identity is None else identity[0],
                            None if identity is None else identity[1],
                        ),
                    )

        self._connections.run(_write)

    def designation_sizes(self) -> set[int]:
        """경로 지정 행(수동 VR 보호, 잘라내기 제외, 사용자 지정 활성 화면)이 남긴 파일 크기 집합

        - 내용이 같은 파일은 크기도 같으므로, 스캔이 이 크기의 파일만 지문을 확인하게 좁힘
        - 내용 키가 없던 예전 행은 그 경로의 파일을 읽어 한 번 채워, 옛 지정도 새 경로를 따라가게 함
          (파일이 없거나 읽지 못한 행은 NULL로 남아 종전처럼 경로로만 적용)
        """
        tables = (FRAME_ANALYSIS_VR_TABLE, FRAME_ANALYSIS_CROP_TABLE, FRAME_ANALYSIS_MANUAL_FRAME_TABLE)

        def _select(conn: sqlite3.Connection) -> set[int]:
            sizes: set[int] = set()
            for table in tables:
                fill_missing_fingerprints(conn, table=table)
                rows = conn.execute(
                    f"SELECT DISTINCT filesize_bytes FROM {table} WHERE filesize_bytes IS NOT NULL"
                ).fetchall()
                sizes.update(int(str(row[0])) for row in rows)
            return sizes

        return self._connections.run(_select)

    def sync_designations(self, found: Mapping[str, ContentIdentity]) -> list[ContentMove[str]]:
        """스캔에서 찾은 내용 키로 경로 지정 행(수동 VR 보호, 잘라내기 제외, 사용자 지정 활성 화면)을 새 경로에 붙임

        - 옛 경로의 파일이 사라졌으면 그 행을 새 경로로 옮기고, 남아 있으면 복사(독립된 행)
        - 이미 지정이 있는 경로는 건드리지 않아 사용자가 새로 고른 값을 덮지 않음
        - 내용이 다른 파일에는 붙이지 않음(파일 크기와 지문이 모두 같은 행만 짝지음)
        """
        if not found:
            return []

        def _write(conn: sqlite3.Connection) -> list[ContentMove[str]]:
            moves: list[ContentMove[str]] = []
            with transaction(conn):
                for table in (FRAME_ANALYSIS_VR_TABLE, FRAME_ANALYSIS_CROP_TABLE, FRAME_ANALYSIS_MANUAL_FRAME_TABLE):
                    moves.extend(sync_path_designations(conn, table=table, found=found))
            return moves

        return self._connections.run(_write)

    def _clean_rows_best_effort(
        self,
        *,
        table: str,
        stamped: Sequence[tuple[int, int, str]],
        drop_columns: Sequence[str] = (),
        dropped: Sequence[Sequence[object]] = (),
    ) -> None:
        """조회가 걸러 낸 행 정리를 짧은 잠금 대기 연결로 시도하되 실패는 경고만 남김

        - 정리할 행이 없으면 연결을 열지 않아 깨끗한 조회는 주 연결만 씀
        - 정리되지 않은 행은 다음 조회에서 다시 걸러 내거나 채움
        """
        if not dropped and not stamped:
            return
        self._connections.run_cleanup(
            lambda conn: write_row_changes(
                conn,
                table=table,
                drop_columns=drop_columns,
                dropped=dropped,
                stamped=stamped,
            )
        )


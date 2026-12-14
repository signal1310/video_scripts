"""화질 분석 결과 캐시(SQLite) 저장소 모듈

- 캐시는 분석 캐시와 같은 `video_cache.sqlite3`의 독립 테이블 `frame_analysis_cache`에 두어 분석 캐시 비우기, 스키마 재생성과 무관하게 보존
- 캐시 행은 내용 키(파일 크기, 내용 지문)로 식별해 폴더를 옮기거나 이름을 바꿔도 같은 측정을 재사용
- 옛 파일명 키 행은 `frame_analysis_cache_legacy`에 남겨 두고, 지문을 알게 되는 조회에서 내용 행으로 옮김(표 구성과 승격은 `frame_analysis_schema.py`)
- 스레드별 연결, 잠금 재시도, `close()` 정리 방식은 `encode_output_history.py`와 같음
- 영상 한 개를 마칠 때마다 `save()`가 불려 중단되어도 완료분이 남고, 다른 테이블을 만들거나 지우지 않음
- 영상별 지정(수동 VR 보호, 잘라내기 제외, 사용자 지정 활성 화면, 여백 확인 표시)은 `FrameDesignationRepository`가 맡고 공개 메서드는 그대로 전달
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence

from src.core.analysis.frame_crop_region import ActiveRegion
from src.core.models import ActiveFrame
from src.service.analysis_probe_repository import ContentKey, FileKey
from src.service.designation_content import ContentIdentity, ContentMove
from src.service.frame_analysis.frame_analysis_record import FrameAnalysisRecord
from src.service.frame_analysis.frame_designation_repository import (
    CropExclusionRow,
    FrameDesignationRepository,
    ManualActiveFrameRow,
    VrOverrideRow,
)
from src.service.frame_analysis.frame_record_repository import FrameRecordRepository
from src.service.frame_analysis.frame_store_connections import FrameStoreConnections


class FrameAnalysisStore:
    """화질 분석 결과 캐시의 스레드 안전 SQLite 저장소

    - 연결과 잠금 재시도는 `FrameStoreConnections`, 내용 행 입출력은 `FrameRecordRepository`가 맡음
    - 영상별 지정은 `FrameDesignationRepository`가 맡고 공개 메서드는 그대로 전달
    - 다른 테이블을 만들거나 지우지 않아 분석 캐시 비우기, 재생성과 독립적
    """

    def __init__(self, db_path: str, *, sleep: Callable[[float], None] = time.sleep) -> None:
        self._connections: FrameStoreConnections = FrameStoreConnections(db_path, sleep=sleep)
        self._records: FrameRecordRepository = FrameRecordRepository(self._connections)
        self._designations: FrameDesignationRepository = FrameDesignationRepository(self._connections)

    @property
    def db_path(self) -> str:
        """저장소 DB 파일 경로 반환"""
        return self._connections.db_path

    def load_many(self, keys: Sequence[ContentKey]) -> dict[ContentKey, FrameAnalysisRecord]:
        """내용 키(크기, 내용 지문) 목록에 해당하는 캐시 행을 조회"""
        return self._records.load_many(keys)

    def resolve_content_keys(self, entries: Sequence[tuple[FileKey, str]]) -> dict[FileKey, str]:
        """파일별 내용 지문을 파일을 읽지 않고 확인할 수 있는 데까지 찾음

        - 조회 순서는 1단계 분석 캐시와 같음: 볼륨 위치 표 -> 파일명 키 표 -> 화질 분석 옛 행 -> 직접 계산
        - entries는 (파일명, 크기, 수정 시각)과 그 파일의 절대 경로. 경로가 없으면(NULL) 직접 계산을 건너뜀
        - 찾은 지문으로 옛 파일명 키 화질 분석 행을 내용 행으로 옮겨 다음 조회부터 이름과 무관하게 찾게 함
        - 승격 쓰기는 조회를 좇는 부수 작업이라 실패해도 지문은 그대로 돌려줌(읽기 전용 DB, 잠금)
        """
        return self._records.resolve_content_keys(entries)

    def save(self, record: FrameAnalysisRecord) -> None:
        """캐시 행을 저장하며 같은 내용 키가 있으면 덮어씀

        - 같은 파일의 옛 파일명 키 행은 내용 행으로 옮기므로 함께 지움
        """
        self._records.save(record)

    def count(self) -> int:
        """저장된 행 수 반환(옮기지 않은 옛 행 포함)"""
        return self._records.count()

    def count_for_roots(self, root_dirs: Sequence[str] | None = None) -> int:
        """화질 분석 캐시 행 수. root_dirs를 주면 그 작업 폴더 소속 논리 파일명만 셈"""
        return self._records.count_for_roots(root_dirs)

    def clear_for_roots(self, root_dirs: Sequence[str] | None = None) -> int:
        """화질 분석 캐시 행을 지우고 지운 행 수 반환

        - 수동 VR 보호와 잘라내기 제외 지정은 별도 테이블이라 함께 지우지 않음
        """
        return self._records.clear_for_roots(root_dirs)

    def count_crop_exclusions(self, root_dirs: Sequence[str] | None = None) -> int:
        """검은 여백 잘라내기 제외 지정 건수. root_dirs를 주면 그 범위 경로만 셈"""
        return self._designations.count_crop_exclusions(root_dirs)

    def clear_crop_exclusions(self, root_dirs: Sequence[str] | None = None) -> int:
        """검은 여백 잘라내기 제외 지정을 지우고 지운 건수 반환"""
        return self._designations.clear_crop_exclusions(root_dirs)

    def count_manual_active_frames(self, root_dirs: Sequence[str] | None = None) -> int:
        """사용자 지정 활성 화면 건수. root_dirs를 주면 그 범위 경로만 셈"""
        return self._designations.count_manual_active_frames(root_dirs)

    def clear_manual_active_frames(self, root_dirs: Sequence[str] | None = None) -> int:
        """사용자 지정 활성 화면을 지우고 지운 건수 반환"""
        return self._designations.clear_manual_active_frames(root_dirs)

    def count_vr_overrides(self, root_dirs: Sequence[str] | None = None) -> int:
        """수동 VR 보호 지정 건수. root_dirs를 주면 그 범위 경로만 셈"""
        return self._designations.count_vr_overrides(root_dirs)

    def count_crop_review_acks(self, root_dirs: Sequence[str] | None = None) -> int:
        """여백 확인 필요 표시를 확인한 기록 건수. root_dirs를 주면 그 범위 경로만 셈"""
        return self._designations.count_crop_review_acks(root_dirs)

    def clear_crop_review_acks(self, root_dirs: Sequence[str] | None = None) -> int:
        """여백 확인 표시 기록을 지워 분석 캐시를 지운 뒤에도 경고가 다시 뜨게 함"""
        return self._designations.clear_crop_review_acks(root_dirs)

    def clear_vr_overrides(self, root_dirs: Sequence[str] | None = None) -> int:
        """수동 VR 보호 지정을 지우고 지운 건수 반환"""
        return self._designations.clear_vr_overrides(root_dirs)

    def load_vr_overrides(
        self,
        paths: Sequence[str],
        *,
        identity_overrides: Mapping[str, tuple[int, int]] | None = None,
    ) -> frozenset[str]:
        """수동 VR 보호로 저장된 전체 경로 집합 조회"""
        return self._designations.load_vr_overrides(paths, identity_overrides=identity_overrides)

    def set_vr_override(self, *, source_path: str, filename: str, manual_vr: bool) -> None:
        """수동 VR 보호를 저장하고 그 영상의 캐시 결과를 지워 다시 분석하게 함"""
        self._designations.set_vr_override(source_path=source_path, filename=filename, manual_vr=manual_vr)

    def load_crop_exclusions(
        self,
        paths: Sequence[str],
        *,
        identity_overrides: Mapping[str, tuple[int, int]] | None = None,
    ) -> frozenset[str]:
        """영상별 검은 여백 잘라내기 제외로 저장된 전체 경로 집합 조회"""
        return self._designations.load_crop_exclusions(paths, identity_overrides=identity_overrides)

    def set_crop_exclusion(self, source_path: str, excluded: bool) -> None:
        """영상별 검은 여백 잘라내기 제외를 저장. 분석 캐시는 지우지 않음"""
        self._designations.set_crop_exclusion(source_path, excluded)

    def load_manual_active_frames(
        self,
        frame_sizes: Mapping[str, tuple[int, int]],
        *,
        identity_overrides: Mapping[str, tuple[int, int]] | None = None,
    ) -> dict[str, ActiveFrame]:
        """영상별 사용자 지정 활성 화면을 경로별로 조회"""
        return self._designations.load_manual_active_frames(frame_sizes, identity_overrides=identity_overrides)

    def set_manual_active_frame(
        self,
        source_path: str,
        frame: ActiveFrame | None,
        *,
        frame_width: int,
        frame_height: int,
    ) -> None:
        """영상별 사용자 지정 활성 화면을 저장. None이면 지워 자동 감지 결과로 되돌림"""
        self._designations.set_manual_active_frame(
            source_path, frame, frame_width=frame_width, frame_height=frame_height
        )

    def read_vr_override_rows(self, root_dirs: Sequence[str] | None = None) -> list[VrOverrideRow]:
        """수동 VR 보호 지정 행을 정리 범위에서 읽음"""
        return self._designations.read_vr_override_rows(root_dirs)

    def read_crop_exclusion_rows(self, root_dirs: Sequence[str] | None = None) -> list[CropExclusionRow]:
        """잘라내기 제외 지정 행을 정리 범위에서 읽음"""
        return self._designations.read_crop_exclusion_rows(root_dirs)

    def read_manual_active_frame_rows(
        self, root_dirs: Sequence[str] | None = None
    ) -> list[ManualActiveFrameRow]:
        """사용자 지정 활성 화면 행을 정리 범위에서 읽음"""
        return self._designations.read_manual_active_frame_rows(root_dirs)

    def load_crop_review_acknowledged(
        self,
        regions: Mapping[str, tuple[int, int, int, int]],
        *,
        identity_overrides: Mapping[str, tuple[int, int]] | None = None,
    ) -> frozenset[str]:
        """어두운 근거 무시 자동 크롭을 사용자가 확인한 경로 집합 조회"""
        return self._designations.load_crop_review_acknowledged(regions, identity_overrides=identity_overrides)

    def set_crop_review_acknowledged(self, source_path: str, region: ActiveRegion | None) -> None:
        """영상의 여백 확인 필요 표시를 확인한 것으로 저장. None이면 지워 표시를 되살림"""
        self._designations.set_crop_review_acknowledged(source_path, region)

    def designation_sizes(self) -> set[int]:
        """경로 지정 행(수동 VR 보호, 잘라내기 제외, 사용자 지정 활성 화면)이 남긴 파일 크기 집합"""
        return self._designations.designation_sizes()

    def sync_designations(self, found: Mapping[str, ContentIdentity]) -> list[ContentMove[str]]:
        """스캔에서 찾은 내용 키로 경로 지정 행(수동 VR 보호, 잘라내기 제외, 사용자 지정 활성 화면)을 새 경로에 붙임"""
        return self._designations.sync_designations(found)

    def close(self) -> None:
        """열려 있는 모든 스레드의 연결을 닫음"""
        self._connections.close()


"""테이블 행 대상 파일 실행, 탐색기 표시, 클립보드 복사, 예외 규칙 분리 동작 모듈"""

import ctypes
import os
import subprocess
from collections.abc import Sequence
from enum import Enum

from PyQt6.QtGui import QClipboard
from PyQt6.QtWidgets import QApplication, QMessageBox, QWidget

from src.core.analysis.file_manager import resolve_video_filepath
from src.core.models import VideoEvaluation
from src.core.workspace_paths import primary_root_dir

_COINIT_APARTMENTTHREADED: int = 0x2
_S_OK: int = 0
_S_FALSE: int = 1


def launch_video_file(root_dir: str, ev: VideoEvaluation) -> bool:
    """영상 파일을 기본 플레이어로 실행하고 실행 여부 반환"""
    return open_media_path(resolve_video_filepath(root_dir, ev.video))


def open_media_path(filepath: str) -> bool:
    """경로의 영상 파일을 기본 플레이어로 실행하고 실행 여부 반환. 파일이 없으면 거짓

    - 표 행과 인코딩 진행 창이 같은 동작을 쓰도록 경로 단위로 분리함
    """
    if os.path.isfile(filepath) and hasattr(os, "startfile"):
        os.startfile(filepath)
        return True
    return False


def reveal_video_file(root_dir: str, ev: VideoEvaluation) -> bool:
    """탐색기에서 영상 파일 위치를 선택 표시하고 실행 여부 반환"""
    return reveal_path(resolve_video_filepath(root_dir, ev.video))


def reveal_path(filepath: str) -> bool:
    """경로의 파일을 탐색기에서 선택 표시하고 실행 여부 반환. 파일이 없으면 거짓

    - 영상이 아닌 임시 결과 파일도 같은 방식으로 찾도록 경로 단위로 분리함
    """
    if not os.path.isfile(filepath):
        return False
    reveal_paths([filepath])
    return True


REVEAL_FOLDER_LIMIT: int = 5


def reveal_paths(paths: Sequence[str]) -> int:
    """여러 파일의 위치를 탐색기에서 선택 표시. 같은 폴더의 파일은 한 창에 함께 선택하고, 한 번에 여는 폴더 창 수는 상한을 따름

    - 상한을 넘어 열지 못한 폴더 수를 돌려줌
    """
    folders: dict[str, list[str]] = {}
    for path in paths:
        if not os.path.isfile(path):
            continue
        norm_path = os.path.abspath(os.path.normpath(path))
        folders.setdefault(os.path.dirname(norm_path), []).append(norm_path)
    for folder, files in list(folders.items())[:REVEAL_FOLDER_LIMIT]:
        _reveal_folder(folder, files)
    return max(0, len(folders) - REVEAL_FOLDER_LIMIT)


def _reveal_folder(folder: str, files: list[str]) -> None:
    """한 폴더의 파일들을 한 탐색기 창에서 선택 표시. Shell API가 없으면 첫 파일만 명령줄로 선택"""
    if os.name == "nt" and _reveal_windows_shell_many(folder, files):
        return
    subprocess.Popen(f'explorer.exe /select,"{files[0]}"')


def _reveal_windows_shell_many(folder: str, files: list[str]) -> bool:
    """Windows Shell API로 폴더 창을 열고 같은 폴더의 파일들을 함께 선택 표시"""
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return False
    shell32 = windll.shell32
    ole32 = windll.ole32
    shell32.ILCreateFromPathW.argtypes = [ctypes.c_wchar_p]
    shell32.ILCreateFromPathW.restype = ctypes.c_void_p
    shell32.ILFindLastID.argtypes = [ctypes.c_void_p]
    shell32.ILFindLastID.restype = ctypes.c_void_p
    shell32.ILFree.argtypes = [ctypes.c_void_p]
    shell32.ILFree.restype = None
    shell32.SHOpenFolderAndSelectItems.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_ulong,
    ]
    shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None

    folder_pidl = shell32.ILCreateFromPathW(folder)
    file_pidls = [shell32.ILCreateFromPathW(path) for path in files]
    try:
        if not folder_pidl or not all(file_pidls):
            return False
        # - 선택 목록은 폴더 기준 자식 항목이어야 하므로 각 파일 PIDL의 마지막 항목을 씀
        children = (ctypes.c_void_p * len(file_pidls))(*[shell32.ILFindLastID(pidl) for pidl in file_pidls])
        hr_com = int(ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED))
        try:
            hr = int(
                shell32.SHOpenFolderAndSelectItems(
                    folder_pidl, len(children), ctypes.cast(children, ctypes.c_void_p), 0
                )
            )
            return hr >= 0
        finally:
            if hr_com in (_S_OK, _S_FALSE):
                ole32.CoUninitialize()
    finally:
        for pidl in file_pidls:
            if pidl:
                shell32.ILFree(pidl)
        if folder_pidl:
            shell32.ILFree(folder_pidl)


def copy_lines_to_clipboard(lines: list[str]) -> int:
    """줄 목록을 줄바꿈 구분으로 클립보드에 복사하고 복사 건수 반환"""
    if not lines:
        return 0
    cb: QClipboard | None = QApplication.clipboard()
    if cb is None:
        return 0
    cb.setText("\n".join(lines))
    return len(lines)


def split_exception_stems(
    evals: list[VideoEvaluation], current_tokens: list[str]
) -> tuple[list[str], list[str]]:
    """파일명 줄기를 예외 규칙 추가 대상과 제거 대상으로 분리"""
    registered = {t.lower() for t in current_tokens}
    stems = [os.path.splitext(e.video.filename)[0] for e in evals]
    to_add = [s for s in stems if s.lower() not in registered]
    to_remove = [s for s in stems if s.lower() in registered]
    return to_add, to_remove


MSG_MISSING_REFRESH: str = "선택한 영상 파일을 찾을 수 없어 목록을 다시 확인합니다."
MSG_MISSING_EXCLUDED: str = "찾을 수 없는 영상 파일 {count}개를 제외했습니다."


class RowFileState(Enum):
    """표 행의 영상 파일 상태: 행이 없음, 파일 있음, 행은 있으나 파일이 없음"""

    NO_ROW = "no_row"
    PRESENT = "present"
    MISSING = "missing"


def row_file_state(root_dir: str, ev: VideoEvaluation | None) -> tuple[RowFileState, str | None]:
    """평가 항목의 영상 파일 상태와 절대 경로(파일이 있을 때만)"""
    if ev is None or not root_dir:
        return RowFileState.NO_ROW, None
    path = resolve_video_filepath(root_dir, ev.video)
    if os.path.isfile(path):
        return RowFileState.PRESENT, path
    return RowFileState.MISSING, None


def _comparison_path(root_dir: str, ev: VideoEvaluation) -> str:
    """평가 항목의 물리 경로를 대소문자와 구분자 차이를 없앤 비교 키로 변환"""
    return os.path.normcase(os.path.normpath(resolve_video_filepath(root_dir, ev.video)))


class EvaluationPathIndex:
    """평가 결과의 정규화 경로 색인. 반복 조회에서 행마다 경로를 다시 계산하지 않음

    - 작업 폴더 문자열 해석과 경로 계산은 구성할 때 한 번만 하고, 조회는 사전 조회 한 번으로 끝냄
    - 같은 경로의 항목이 여럿이면 목록에서 먼저 나온 항목을 남김
    """

    def __init__(self, root_dir: str, evals: Sequence[VideoEvaluation]) -> None:
        self._by_path: dict[str, VideoEvaluation] = {}
        for ev in evals:
            self._by_path.setdefault(_comparison_path(root_dir, ev), ev)

    def find(self, path: str) -> VideoEvaluation | None:
        """경로가 가리키는 평가 결과. 같은 파일이 없거나 빈 경로면 없음

        - 운영 체제 표기 차이(대소문자, 구분자)를 무시하고 비교함
        """
        if not path:
            return None
        return self._by_path.get(os.path.normcase(os.path.normpath(path)))


class EvaluationPathLookup:
    """같은 평가 목록을 반복 조회할 때 만든 경로 색인을 재사용하는 조회기

    - 작업 폴더 문자열이나 평가 목록 객체가 바뀌면 색인을 다시 만듦
    """

    __slots__ = ("_evals", "_index", "_root")

    def __init__(self) -> None:
        self._root: str = ""
        self._evals: Sequence[VideoEvaluation] | None = None
        self._index: EvaluationPathIndex | None = None

    def find(self, root_dir: str, evals: Sequence[VideoEvaluation], path: str) -> VideoEvaluation | None:
        """경로가 가리키는 평가 결과. 목록이 바뀌면 색인을 새로 만든 뒤 조회"""
        index = self._index
        if index is None or self._root != root_dir or self._evals is not evals:
            index = EvaluationPathIndex(root_dir, evals)
            self._root, self._evals, self._index = root_dir, evals, index
        return index.find(path)


def evaluation_at_path(
    root_dir: str,
    evals: Sequence[VideoEvaluation],
    path: str,
) -> VideoEvaluation | None:
    """절대 경로가 가리키는 영상의 평가 결과. 같은 파일이 없으면 없음

    - 한 번만 찾을 때 쓰고, 같은 목록을 반복 조회하면 EvaluationPathIndex를 재사용함
    """
    return EvaluationPathIndex(root_dir, evals).find(path)


def count_missing_video_files(root_dir: str, evals: Sequence[VideoEvaluation]) -> int:
    """선택 항목 중 영상 파일이 없는 항목 수"""
    return sum(1 for ev in evals if row_file_state(root_dir, ev)[0] is RowFileState.MISSING)


def existing_video_paths(root_dir: str, evals: Sequence[VideoEvaluation]) -> list[str]:
    """선택 항목 중 파일이 있는 절대 경로 목록(선택 순서 유지, 중복 제외)"""
    paths: list[str] = []
    seen: set[str] = set()
    for ev in evals:
        _state, path = row_file_state(root_dir, ev)
        if path is None:
            continue
        norm = os.path.normpath(path)
        if norm not in seen:
            seen.add(norm)
            paths.append(norm)
    return paths


def missing_notice(missing: int, total: int) -> str | None:
    """대상 중 파일이 없는 건수에 맞는 안내 문구, 없으면 None

    - 대상 전부가 없으면 목록 확인 안내, 일부만 없으면 제외 안내
    """
    if missing <= 0:
        return None
    if missing >= total:
        return MSG_MISSING_REFRESH
    return MSG_MISSING_EXCLUDED.format(count=missing)


def confirm_bulk_play(parent: QWidget, count: int, threshold: int) -> bool:
    """대량 재생 전 확인: 임계 이하이면 묻지 않고 참을 반환"""
    if count <= threshold:
        return True
    answer = QMessageBox.question(
        parent,
        "영상 일괄 재생",
        f"선택한 {count:,}개 영상을 모두 재생합니다. 계속하시겠습니까?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


def open_root_in_explorer(path_text: str) -> None:
    """작업 폴더 입력의 주 폴더를 탐색기로 엶. 폴더가 없으면 아무것도 하지 않음"""
    target = primary_root_dir(path_text)
    if target and os.path.isdir(target) and hasattr(os, "startfile"):
        os.startfile(target)

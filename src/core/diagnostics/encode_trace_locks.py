"""인코딩 추적 로그와 토큰 상태 파일의 앱 간 잠금

- 같은 프로세스 스레드 잠금과 다른 앱 인스턴스와 공유하는 OS 잠금을 함께 잡음
- Windows는 경로 해시로 이름 붙인 뮤텍스, 그 밖은 임시 폴더 잠금 파일의 배타 잠금을 씀
- 다른 앱이 잠금을 쥔 채 멈춰도 기한 안에 TraceLockTimeoutError로 돌아와 화면이 막히지 않음
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import os
import sys
import tempfile
import threading
import time
from collections.abc import Generator

# - 다른 앱이 잠금을 쥔 채 멈춰도 이 앱의 화면 스레드가 오래 막히지 않게 하는 대기 상한과, 실패 뒤 다시 시도를 미루는 시간
TRACE_LOCK_TIMEOUT_SEC: float = 1.0
TRACE_LOCK_BACKOFF_SEC: float = 30.0

_IS_WINDOWS: bool = sys.platform == "win32"


class TraceLockTimeoutError(TimeoutError):
    """추적 로그나 토큰 상태 파일의 앱 간 잠금을 기한 안에 얻지 못했음"""


# - 같은 프로세스 안의 핸들러 인스턴스끼리 파일 잠금 앞에서 한 번에 하나만 들어가게 함
_TRACE_WRITE_LOCK: threading.Lock = threading.Lock()
# - 토큰 상태 파일 잠금의 프로세스 안 짝. 추적 줄 쓰기 잠금과 겹쳐 쥐지 않으므로 순서 문제가 없음
_STATE_WRITE_LOCK: threading.Lock = threading.Lock()
_WAIT_OBJECT_0: int = 0
_WAIT_ABANDONED: int = 0x80
_WAIT_TIMEOUT: int = 0x102
_MS_PER_SEC: int = 1000
_LOG_LOCK_STEM: str = "encode_trace"
_STATE_LOCK_STEM: str = "encode_trace_tokens"
# - POSIX 잠금을 기다리는 동안 다시 시도하는 간격
_POSIX_LOCK_POLL_SEC: float = 0.01


def _trace_lock_digest(path: str) -> str:
    """추적 로그 경로를 정규화한 절대 경로의 해시 앞부분"""
    normalized = os.path.normcase(os.path.abspath(path))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


def _acquire_windows_mutex(name: str, timeout_sec: float) -> int:
    """다른 앱 인스턴스와 공유하는 이름 있는 뮤텍스 잠금 획득. 시간 안에 못 얻으면 TraceLockTimeoutError"""
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel32.ReleaseMutex.restype = ctypes.c_int
        kernel32.ReleaseMutex.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    except (AttributeError, TypeError) as error:
        raise OSError("Win32 잠금 함수를 준비하지 못했습니다") from error
    handle = kernel32.CreateMutexW(None, 0, name)
    if not handle:
        raise OSError(ctypes.get_last_error(), "추적 로그 잠금을 만들지 못했습니다")
    result = kernel32.WaitForSingleObject(handle, int(max(timeout_sec, 0.0) * _MS_PER_SEC))
    if result not in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
        code = ctypes.get_last_error()
        kernel32.CloseHandle(handle)
        if result == _WAIT_TIMEOUT:
            raise TraceLockTimeoutError("추적 로그 잠금을 기다리는 시간이 지났습니다")
        raise OSError(code, "추적 로그 잠금을 기다리지 못했습니다")
    return int(handle)


def _release_windows_mutex(handle: int) -> None:
    """이름 있는 뮤텍스 잠금 해제와 핸들 정리"""
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.ReleaseMutex.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    try:
        kernel32.ReleaseMutex(handle)
    finally:
        kernel32.CloseHandle(handle)


def _acquire_posix_lock(descriptor: int, deadline: float) -> None:
    """잠금 파일의 배타 잠금을 기한까지 다시 시도하며 얻음. 못 얻으면 TraceLockTimeoutError"""
    fcntl_module = importlib.import_module("fcntl")
    while True:
        try:
            fcntl_module.flock(descriptor, fcntl_module.LOCK_EX | fcntl_module.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise TraceLockTimeoutError("추적 로그 잠금을 기다리는 시간이 지났습니다") from None
            time.sleep(_POSIX_LOCK_POLL_SEC)


@contextlib.contextmanager
def _cross_process_lock(
    path: str, stem: str, local_lock: threading.Lock, timeout_sec: float
) -> Generator[None, None, None]:
    """경로마다 스레드와 앱 인스턴스를 한 번에 하나씩 들이는 잠금. 기한 안에 못 얻으면 TraceLockTimeoutError

    - Windows는 경로 해시로 이름 붙인 뮤텍스, 그 밖은 임시 폴더 잠금 파일의 배타 잠금
    - 다른 앱이 잠금을 쥔 채 멈춰도 무한정 기다리지 않아 호출한 화면 스레드가 막히지 않음
    """
    deadline = time.monotonic() + timeout_sec
    digest = _trace_lock_digest(path)
    if not local_lock.acquire(timeout=max(timeout_sec, 0.0)):
        raise TraceLockTimeoutError("추적 로그 잠금을 기다리는 시간이 지났습니다")
    try:
        remaining = max(deadline - time.monotonic(), 0.0)
        if _IS_WINDOWS:
            handle = _acquire_windows_mutex(f"Local\\video_scripts_{stem}_{digest}", remaining)
            try:
                yield
            finally:
                _release_windows_mutex(handle)
            return
        lock_path = os.path.join(tempfile.gettempdir(), f"video_scripts_{stem}_{digest}.lock")
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            _acquire_posix_lock(descriptor, deadline)
            try:
                yield
            finally:
                fcntl_module = importlib.import_module("fcntl")
                fcntl_module.flock(descriptor, fcntl_module.LOCK_UN)
        finally:
            os.close(descriptor)
    finally:
        local_lock.release()


def trace_log_lock(
    path: str, timeout_sec: float | None = None
) -> contextlib.AbstractContextManager[None]:
    """같은 추적 로그에 쓰는 스레드와 앱 인스턴스를 한 레코드씩 직렬화하는 잠금"""
    wait = TRACE_LOCK_TIMEOUT_SEC if timeout_sec is None else timeout_sec
    return _cross_process_lock(path, _LOG_LOCK_STEM, _TRACE_WRITE_LOCK, wait)


def state_file_lock(
    path: str, timeout_sec: float | None = None
) -> contextlib.AbstractContextManager[None]:
    """같은 토큰 상태 파일을 읽고 합치고 쓰는 스레드와 앱 인스턴스를 한 번에 하나씩 들이는 잠금"""
    wait = TRACE_LOCK_TIMEOUT_SEC if timeout_sec is None else timeout_sec
    return _cross_process_lock(path, _STATE_LOCK_STEM, _STATE_WRITE_LOCK, wait)

"""실화면 UX 자동 탐색 도구의 격리 샌드박스, 쓰기 가드, 합성 영상 생성 모듈

- 실제 `data/*`, 레지스트리, 사용자 미디어 폴더에 닿지 않도록 전용 임시 루트와
  사용자가 지정한 출력 폴더 밖의 파일 쓰기, SQLite 열기, QSettings/winreg 쓰기를 막음
- 합성 영상 명령은 목록으로 만들고 실행만 주입 가능하게 분리해 단위 테스트에서 FFmpeg 없이 검증
"""

from __future__ import annotations

import builtins
import contextlib
import io
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import wraps
from typing import Any

import PyQt6.QtCore as QtCore

DATA_DIR_NAME: str = "data"
CONFIG_FILENAME: str = "config.json"
ROOTDIR_FILENAME: str = "rootdir.txt"
WRITE_MODE_FLAGS: tuple[str, ...] = ("w", "a", "x", "+")
FFMPEG_TIMEOUT_SEC: float = 30.0
VIDEO_DURATION_SEC: int = 1
VIDEO_FPS: int = 30
X264_ARGS: tuple[str, ...] = ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-an")

_active_allowed_roots: tuple[str, ...] = ()
_active_repo_root: str | None = None


@dataclass(frozen=True)
class SyntheticVideoSpec:
    """합성 1초 영상 하나의 파일명, 내용 크기, 여백 포함 바깥 크기, 용도"""

    name: str
    width: int
    height: int
    frame_width: int
    frame_height: int
    purpose: str


SYNTHETIC_VIDEO_SPECS: tuple[SyntheticVideoSpec, ...] = (
    SyntheticVideoSpec("clip_landscape_1s.mp4", 1280, 720, 1280, 720, "가로 영상"),
    SyntheticVideoSpec("clip_portrait_1s.mp4", 180, 320, 180, 320, "세로 영상"),
    SyntheticVideoSpec("clip_letterbox_1s.mp4", 280, 120, 320, 240, "여백 있는 가로 영상"),
    SyntheticVideoSpec(
        "very_long_filename_" + "segment_" * 12 + "last_part_1s.mp4",
        320,
        180,
        320,
        180,
        "긴 파일명",
    ),
    SyntheticVideoSpec("한글_파일명_테스트_1s.mp4", 320, 180, 320, 180, "한글 파일명"),
)


@dataclass(frozen=True)
class VideoCreationResult:
    """합성 영상 생성 결과: 성공 경로 목록과 실패 사유 목록"""

    videos: tuple[str, ...]
    errors: tuple[str, ...]


def normalize_path(path: str | bytes | os.PathLike[str] | os.PathLike[bytes]) -> str:
    """경로를 소문자 규칙으로 정규화하고 심볼릭 링크를 해소한 절대 경로 문자열 반환"""
    return os.path.normcase(os.path.realpath(os.path.abspath(os.fsdecode(path))))


def is_within_dir(target_norm: str, base_norm: str) -> bool:
    """정규화된 대상 경로가 기준 디렉터리와 같거나 그 안인지 판별"""
    try:
        return os.path.commonpath([target_norm, base_norm]) == base_norm
    except ValueError:
        return False


def is_allowed_write_path(
    path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
    allowed_roots: tuple[str, ...],
    *,
    repo_root: str | None = None,
) -> bool:
    """허용 루트, 널 디바이스, 파이썬 __pycache__ 바이트코드만 쓰기 허용으로 판별"""
    target = normalize_path(path)
    if target == normalize_path(os.devnull):
        return True
    if any(is_within_dir(target, normalize_path(root)) for root in allowed_roots):
        return True
    if repo_root is not None:
        parent_name = os.path.basename(os.path.dirname(target))
        file_name = os.path.basename(target)
        return (
            is_within_dir(target, normalize_path(repo_root))
            and parent_name == "__pycache__"
            and ".pyc" in file_name
        )
    return False


def is_inside_repo(path: str, repo_root: str) -> bool:
    """지정 경로가 저장소 루트와 같거나 그 안인지 판별"""
    return is_within_dir(normalize_path(path), normalize_path(repo_root))


def validate_out_dir(
    out_arg: str | None,
    repo_root: str,
    *,
    temp_base_dir: str | None = None,
) -> str:
    """출력 폴더를 검증하고 생성해 절대 경로 반환. 저장소 안이면 거부"""
    if out_arg is None:
        target = tempfile.mkdtemp(prefix="ux_probe_out_", dir=temp_base_dir)
    else:
        target = os.path.abspath(os.path.expanduser(out_arg))
        if is_inside_repo(target, repo_root):
            raise ValueError(f"출력 폴더는 저장소 안에 둘 수 없습니다: {target}")
        os.makedirs(target, exist_ok=True)
        if is_inside_repo(target, repo_root):
            raise ValueError(f"출력 폴더는 저장소 안에 둘 수 없습니다: {target}")
    if is_inside_repo(target, repo_root):
        raise ValueError(f"출력 폴더는 저장소 안에 둘 수 없습니다: {target}")
    return target


def build_synthetic_video_command(
    ffmpeg_exe: str,
    spec: SyntheticVideoSpec,
    output_path: str,
) -> list[str]:
    """FFmpeg lavfi 1초 합성 영상 생성 명령 목록 구성"""
    filters: list[str] = []
    if (spec.width, spec.height) != (spec.frame_width, spec.frame_height):
        filters.extend(
            [
                "-vf",
                f"pad={spec.frame_width}:{spec.frame_height}:(ow-iw)/2:(oh-ih)/2:color=black",
            ]
        )
    source = f"testsrc2=size={spec.width}x{spec.height}:rate={VIDEO_FPS}:duration={VIDEO_DURATION_SEC}"
    return [
        ffmpeg_exe,
        "-hide_banner",
        "-v",
        "error",
        "-nostdin",
        "-n",
        "-f",
        "lavfi",
        "-i",
        source,
        *filters,
        *X264_ARGS,
        output_path,
    ]


def run_ffmpeg_command(command: list[str]) -> tuple[int, str]:
    """FFmpeg 명령을 실행하고 종료 코드와 오류 출력 끝부분 반환"""
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            timeout=FFMPEG_TIMEOUT_SEC,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return 1, f"{type(error).__name__}: {error}"
    stderr = completed.stderr.decode("utf-8", errors="replace").strip()
    lines = stderr.splitlines()
    return completed.returncode, lines[-1][:240] if lines else ""


def create_synthetic_videos(
    ffmpeg_exe: str,
    videos_dir: str,
    *,
    specs: tuple[SyntheticVideoSpec, ...] = SYNTHETIC_VIDEO_SPECS,
) -> VideoCreationResult:
    """합성 1초 영상 5개를 생성하고 성공 경로와 실패 사유 반환"""
    os.makedirs(videos_dir, exist_ok=True)
    videos: list[str] = []
    errors: list[str] = []
    for spec in specs:
        output_path = os.path.join(videos_dir, spec.name)
        command = build_synthetic_video_command(ffmpeg_exe, spec, output_path)
        returncode, error_tail = run_ffmpeg_command(command)
        if returncode != 0 or not os.path.isfile(output_path):
            detail = error_tail or f"exit {returncode}"
            errors.append(f"{spec.name}: {detail}")
            continue
        videos.append(output_path)
    return VideoCreationResult(tuple(videos), tuple(errors))


@dataclass
class ProbeSandbox:
    """프로세스 전역 쓰기 가드와 경로 패치의 설치 상태. restore로 원래 동작 복원"""

    root: str
    out_dir: str
    repo_root: str
    allowed_roots: tuple[str, ...]
    restorers: list[Callable[[], None]] = field(default_factory=list)
    installed: bool = False

    def restore(self) -> None:
        """설치한 가드와 경로 패치를 모두 원래 상태로 되돌림"""
        if not self.installed:
            return
        while self.restorers:
            restorer = self.restorers.pop()
            restorer()
        self.installed = False


def _assert_allowed_write(
    path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
    allowed_roots: tuple[str, ...],
    repo_root: str,
    *,
    op: str,
) -> None:
    """허용 영역 밖 쓰기면 PermissionError를 던짐"""
    if not is_allowed_write_path(path, allowed_roots, repo_root=repo_root):
        raise PermissionError(
            f"[UX PROBE SANDBOX] 격리 영역 외부 쓰기 작업이 차단되었습니다 ({op}): {os.fsdecode(path)}"
        )


def _patch_probe_paths(root: str, restorers: list[Callable[[], None]]) -> None:
    """경로 조회와 통합 설정 경로를 임시 샌드박스 루트 아래로 patch"""
    import src.core.paths as paths_mod
    import src.core.settings.app_state as app_state_mod

    data_dir = os.path.join(root, DATA_DIR_NAME)

    def sandbox_base_dir() -> str:
        return root

    def sandbox_data_dir() -> str:
        return data_dir

    def sandbox_rootdir_path() -> str:
        return os.path.join(data_dir, ROOTDIR_FILENAME)

    def sandbox_state_path() -> str:
        return os.path.join(data_dir, CONFIG_FILENAME)

    originals: dict[int, Callable[[], str]] = {}
    for original, replacement in (
        (paths_mod.get_app_base_dir, sandbox_base_dir),
        (paths_mod.get_data_dir, sandbox_data_dir),
        (paths_mod.get_rootdir_path, sandbox_rootdir_path),
        (app_state_mod.get_state_path, sandbox_state_path),
    ):
        originals[id(original)] = replacement
    app_state_data_dir = getattr(app_state_mod, "get_data_dir", None)
    if callable(app_state_data_dir):
        originals[id(app_state_data_dir)] = sandbox_data_dir

    names = ("get_app_base_dir", "get_data_dir", "get_rootdir_path", "get_state_path")
    for module_name, module in list(sys.modules.items()):
        if not (module_name == "src" or module_name.startswith("src.")):
            continue
        for attr_name in names:
            current = getattr(module, attr_name, None)
            if callable(current) and id(current) in originals:
                replacement = originals[id(current)]
                setattr(module, attr_name, replacement)

                def make_restorer(
                    target: object = module,
                    name: str = attr_name,
                    original: object = current,
                ) -> Callable[[], None]:
                    def restore() -> None:
                        with contextlib.suppress(AttributeError):
                            setattr(target, name, original)

                    return restore

                restorers.append(make_restorer())


def _patch_probe_temp(root: str, restorers: list[Callable[[], None]]) -> None:
    """시스템 임시 폴더에 만드는 앱 작업 파일을 샌드박스 안으로 돌림

    - 화질 분석 작업 폴더는 import 시점에 정해지므로 값을 가진 모듈마다 함께 바꿈
    """
    temp_dir = os.path.join(root, "tmp")
    os.makedirs(temp_dir, exist_ok=True)
    previous_tempdir = tempfile.tempdir
    tempfile.tempdir = temp_dir
    restorers.append(lambda: setattr(tempfile, "tempdir", previous_tempdir))
    name = "FRAME_ANALYSIS_WORK_DIR"
    for module_name, module in list(sys.modules.items()):
        current = getattr(module, name, None) if module_name.startswith("src.") else None
        if not isinstance(current, str):
            continue
        setattr(module, name, os.path.join(temp_dir, os.path.basename(current)))
        restorers.append(lambda target=module, value=current: setattr(target, name, value))


def _make_qsettings_guard(orig_cls: type[QtCore.QSettings]) -> type[QtCore.QSettings]:
    """IniFormat으로 허용 루트 안에만 쓰고 NativeFormat 레지스트리 접근을 막는 QSettings 래퍼 생성"""

    class _GuardedProbeQSettings(orig_cls):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            if (
                len(args) >= 2
                and args[1] == orig_cls.Format.IniFormat
                and isinstance(args[0], (str, os.PathLike))
            ):
                allowed = _active_allowed_roots
                repo_root = _active_repo_root
                if repo_root is not None and not is_allowed_write_path(
                    args[0], allowed, repo_root=repo_root
                ):
                    raise PermissionError(
                        f"[UX PROBE SANDBOX] 격리 외부 QSettings 접근이 차단되었습니다: {args[0]!r}"
                    )
                super().__init__(*args, **kwargs)
                return
            raise PermissionError(
                f"[UX PROBE SANDBOX] 레지스트리 QSettings 접근이 차단되었습니다: {args!r}"
            )

    return _GuardedProbeQSettings


def _install_filesystem_guards(  # noqa: C901
    allowed_roots: tuple[str, ...],
    repo_root: str,
    restorers: list[Callable[[], None]],
) -> None:
    """임시 루트와 출력 폴더 밖의 파일, 디렉터리, SQLite 쓰기 차단"""
    orig_builtins_open = builtins.open
    orig_io_open = io.open

    def guarded_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        mode = args[0] if args else kwargs.get("mode", "r")
        if (
            not isinstance(file, int)
            and isinstance(mode, str)
            and any(flag in mode for flag in WRITE_MODE_FLAGS)
        ):
            _assert_allowed_write(
                file, allowed_roots, repo_root, op=f"open(mode={mode!r})"
            )
        return orig_builtins_open(file, *args, **kwargs)

    builtins.open = guarded_open
    io.open = guarded_open
    restorers.append(lambda: setattr(builtins, "open", orig_builtins_open))
    restorers.append(lambda: setattr(io, "open", orig_io_open))

    def wrap_first_arg(fn: Callable[..., Any], op_name: str) -> Callable[..., Any]:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            target = args[0] if args else kwargs.get("path")
            if isinstance(target, (str, bytes, os.PathLike)):
                _assert_allowed_write(target, allowed_roots, repo_root, op=op_name)
            return fn(*args, **kwargs)

        return wrapper

    def wrap_two_paths(
        fn: Callable[..., Any], op_name: str, *, check_src: bool
    ) -> Callable[..., Any]:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            src = args[0] if len(args) >= 1 else kwargs.get("src")
            dst = args[1] if len(args) >= 2 else kwargs.get("dst")
            if check_src and isinstance(src, (str, bytes, os.PathLike)):
                _assert_allowed_write(src, allowed_roots, repo_root, op=f"{op_name}(src)")
            if isinstance(dst, (str, bytes, os.PathLike)):
                _assert_allowed_write(dst, allowed_roots, repo_root, op=f"{op_name}(dst)")
            return fn(*args, **kwargs)

        return wrapper

    for name in ("mkdir", "makedirs", "remove", "unlink", "rmdir"):
        orig_fn = getattr(os, name)
        setattr(os, name, wrap_first_arg(orig_fn, f"os.{name}"))
        restorers.append(lambda n=name, f=orig_fn: setattr(os, n, f))

    for name in ("rename", "replace"):
        orig_fn = getattr(os, name)
        setattr(
            os,
            name,
            wrap_two_paths(orig_fn, f"os.{name}", check_src=True),
        )
        restorers.append(lambda n=name, f=orig_fn: setattr(os, n, f))

    for name, check_src in (
        ("move", True),
        ("copy", False),
        ("copy2", False),
        ("copyfile", False),
        ("copytree", False),
    ):
        orig_fn = getattr(shutil, name)
        setattr(
            shutil,
            name,
            wrap_two_paths(orig_fn, f"shutil.{name}", check_src=check_src),
        )
        restorers.append(lambda n=name, f=orig_fn: setattr(shutil, n, f))

    orig_rmtree = shutil.rmtree
    shutil.rmtree = wrap_first_arg(orig_rmtree, "shutil.rmtree")
    restorers.append(lambda: setattr(shutil, "rmtree", orig_rmtree))

    orig_path_open = pathlib.Path.open

    @wraps(orig_path_open)
    def guarded_path_open(self: pathlib.Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if any(flag in mode for flag in WRITE_MODE_FLAGS):
            _assert_allowed_write(
                self, allowed_roots, repo_root, op=f"Path.open(mode={mode!r})"
            )
        return orig_path_open(self, mode, *args, **kwargs)

    pathlib.Path.open = guarded_path_open
    restorers.append(lambda: setattr(pathlib.Path, "open", orig_path_open))

    for method_name in ("mkdir", "unlink", "rmdir", "touch"):
        orig_method = getattr(pathlib.Path, method_name)

        def make_method(
            original: Callable[..., Any], op_name: str
        ) -> Callable[..., Any]:
            @wraps(original)
            def guarded(self: pathlib.Path, *args: Any, **kwargs: Any) -> Any:
                _assert_allowed_write(self, allowed_roots, repo_root, op=op_name)
                return original(self, *args, **kwargs)

            return guarded

        setattr(pathlib.Path, method_name, make_method(orig_method, f"Path.{method_name}"))
        restorers.append(
            lambda n=method_name, f=orig_method: setattr(pathlib.Path, n, f)
        )

    for method_name in ("rename", "replace"):
        orig_method = getattr(pathlib.Path, method_name)

        def make_move(
            original: Callable[..., Any], op_name: str
        ) -> Callable[..., Any]:
            @wraps(original)
            def guarded(
                self: pathlib.Path, target: str | os.PathLike[str]
            ) -> Any:
                _assert_allowed_write(self, allowed_roots, repo_root, op=f"{op_name}(src)")
                _assert_allowed_write(target, allowed_roots, repo_root, op=f"{op_name}(dst)")
                return original(self, target)

            return guarded

        setattr(pathlib.Path, method_name, make_move(orig_method, f"Path.{method_name}"))
        restorers.append(
            lambda n=method_name, f=orig_method: setattr(pathlib.Path, n, f)
        )

    orig_sqlite_connect = sqlite3.connect

    @wraps(orig_sqlite_connect)
    def guarded_sqlite_connect(
        database: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        *args: Any,
        **kwargs: Any,
    ) -> sqlite3.Connection:
        db_text = os.fsdecode(database)
        if db_text != ":memory:" and not db_text.startswith("file::memory:"):
            target = db_text[5:].split("?", 1)[0] if db_text.startswith("file:") else db_text
            _assert_allowed_write(target, allowed_roots, repo_root, op="sqlite3.connect")
        return orig_sqlite_connect(database, *args, **kwargs)

    sqlite3.connect = guarded_sqlite_connect
    restorers.append(lambda: setattr(sqlite3, "connect", orig_sqlite_connect))


def _install_registry_and_qsettings_guards(
    restorers: list[Callable[[], None]]
) -> None:
    """winreg 쓰기와 QSettings 레지스트리 접근 차단"""
    if sys.platform == "win32":
        import winreg

        for fn_name in (
            "CreateKey",
            "CreateKeyEx",
            "SetValue",
            "SetValueEx",
            "DeleteKey",
            "DeleteKeyEx",
            "DeleteValue",
            "SaveKey",
        ):
            if not hasattr(winreg, fn_name):
                continue
            orig_fn = getattr(winreg, fn_name)

            def make_blocked(op_name: str) -> Callable[..., Any]:
                def blocked(*_args: Any, **_kwargs: Any) -> Any:
                    raise PermissionError(
                        f"[UX PROBE SANDBOX] Windows 레지스트리 쓰기가 차단되었습니다: winreg.{op_name}"
                    )

                return blocked

            setattr(winreg, fn_name, make_blocked(fn_name))
            restorers.append(lambda n=fn_name, f=orig_fn: setattr(winreg, n, f))

    orig_qsettings = QtCore.QSettings
    guarded_cls = _make_qsettings_guard(orig_qsettings)
    QtCore.QSettings = guarded_cls
    restorers.append(lambda: setattr(QtCore, "QSettings", orig_qsettings))
    qsettings_attr = "QSettings"
    for module_name, module in list(sys.modules.items()):
        if not (module_name == "src" or module_name.startswith("src.")):
            continue
        if getattr(module, qsettings_attr, None) is orig_qsettings:
            setattr(module, qsettings_attr, guarded_cls)

            def make_qsettings_restorer(
                target: object = module,
                original: object = orig_qsettings,
                attr: str = qsettings_attr,
            ) -> Callable[[], None]:
                def restore() -> None:
                    with contextlib.suppress(AttributeError):
                        setattr(target, attr, original)

                return restore

            restorers.append(make_qsettings_restorer())


def install_probe_sandbox(
    temp_root: str,
    out_dir: str,
    repo_root: str,
    *,
    patch_paths: bool = True,
) -> ProbeSandbox:
    """프로브 격리 샌드박스 가드를 설치하고 restore용 핸들 반환"""
    global _active_allowed_roots, _active_repo_root
    os.makedirs(temp_root, exist_ok=True)
    os.makedirs(os.path.join(temp_root, DATA_DIR_NAME), exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    allowed = (temp_root, out_dir)
    sandbox = ProbeSandbox(
        root=temp_root,
        out_dir=out_dir,
        repo_root=repo_root,
        allowed_roots=allowed,
    )
    previous_allowed = _active_allowed_roots
    previous_repo = _active_repo_root
    _active_allowed_roots = allowed
    _active_repo_root = repo_root

    def restore_globals() -> None:
        global _active_allowed_roots, _active_repo_root
        _active_allowed_roots = previous_allowed
        _active_repo_root = previous_repo

    sandbox.restorers.append(restore_globals)
    if patch_paths:
        _patch_probe_paths(temp_root, sandbox.restorers)
        _patch_probe_temp(temp_root, sandbox.restorers)
    _install_filesystem_guards(allowed, repo_root, sandbox.restorers)
    _install_registry_and_qsettings_guards(sandbox.restorers)
    sandbox.installed = True
    return sandbox

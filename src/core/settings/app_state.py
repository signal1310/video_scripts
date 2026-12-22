"""통합 설정, 상태(data/*) 영속화, 기본 작업 경로 조회 모듈"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

import src.core.paths as paths_mod
from src.core.config import PathsConfig
from src.core.exceptions import DomainFileNotFoundError, DomainRuntimeError
from src.core.paths import DATA_DIR_NAME, DEFAULT_ROOT_DIR, get_data_dir
from src.core.settings.state_codec import (
    MAX_RECENT_DIRS,
    AppState,
    parse_state_mapping,
    render_state_jsonc,
    strip_jsonc_comments,
)
from src.core.settings.ui_state import DEFAULT_COLUMN_PRESET, UiLayoutState, UiState
from src.core.workspace_paths import parse_root_dirs

CONFIG_FILENAME = "config.json"

__all__ = [
    "CONFIG_FILENAME",
    "DATA_DIR_NAME",
    "MAX_RECENT_DIRS",
    "AppState",
    "ensure_default_config_files",
    "get_data_dir",
    "get_state_path",
    "load_app_state",
    "record_recent_dir",
    "record_recent_roots",
    "reset_app_state",
    "resolve_effective_root_dir",
    "save_app_state",
]


def get_state_path() -> str:
    """통합 설정, 상태 JSONC 파일(data/config.json) 절대 경로 반환"""
    return os.path.join(paths_mod.get_data_dir(), CONFIG_FILENAME)


def resolve_effective_root_dir() -> str:
    """data/rootdir.txt 기준 정의에서 유효한 기본 작업 폴더 경로 반환"""
    try:
        return paths_mod.get_root_dir().strip()
    except (DomainFileNotFoundError, DomainRuntimeError):
        logging.getLogger(__name__).debug("data/rootdir.txt 조회 실패로 빈 경로 반환")
    return ""


def record_recent_dir(
    recent_dirs: list[str],
    directory: str,
    max_items: int = MAX_RECENT_DIRS,
) -> list[str]:
    """최근 작업 폴더 목록 선두에 경로를 중복 없이 추가하고 최대 개수로 절단"""
    cleaned = directory.strip()
    if not cleaned:
        return list(recent_dirs[:max_items])
    normalized = os.path.normpath(cleaned)
    target_key = os.path.normcase(os.path.abspath(normalized))
    updated = [normalized]
    for item in recent_dirs:
        if not item.strip():
            continue
        norm_item = os.path.normpath(item.strip())
        if os.path.normcase(os.path.abspath(norm_item)) == target_key:
            continue
        updated.append(norm_item)
        if len(updated) >= max_items:
            break
    return updated


def record_recent_roots(recent_dirs: list[str], root_spec: str) -> list[str]:
    """작업 폴더 목록의 각 폴더를 최근 목록에 기록하고 주 작업 폴더가 맨 앞에 오도록 역순 기록"""
    updated = recent_dirs
    for path in reversed(parse_root_dirs(root_spec)):
        updated = record_recent_dir(updated, path)
    return updated


def _preserve_corrupt_state_json(state_path: str) -> str:
    """해석하지 못한 통합 설정 파일을 `.corrupt-<나노초>` 이름으로 옮겨 보존"""
    corrupted = f"{state_path}.corrupt-{time.time_ns()}"
    try:
        os.replace(state_path, corrupted)
    except OSError:
        logging.getLogger(__name__).warning(
            "손상된 통합 설정 파일을 보존하지 못했습니다: %s", state_path, exc_info=True
        )
        return ""
    return corrupted


def _read_raw_state_json(state_path: str) -> dict[str, Any] | None:
    if not os.path.isfile(state_path):
        return None
    try:
        with open(state_path, encoding="utf-8") as f:
            content = f.read()
    except UnicodeDecodeError:
        corrupted = _preserve_corrupt_state_json(state_path)
        logging.getLogger(__name__).warning(
            "통합 설정 파일을 UTF-8로 해독하지 못해 기본 상태를 사용합니다(보존: %s): %s",
            corrupted,
            state_path,
            exc_info=True,
        )
        return None
    except OSError:
        logging.getLogger(__name__).warning(
            "통합 설정 파일 읽기 실패로 기본 상태를 사용합니다: %s", state_path, exc_info=True
        )
        return None
    try:
        loaded = json.loads(strip_jsonc_comments(content))
    except ValueError:
        corrupted = _preserve_corrupt_state_json(state_path)
        logging.getLogger(__name__).warning(
            "통합 설정 파일 파싱 실패로 기본 상태를 사용합니다(보존: %s): %s",
            corrupted,
            state_path,
            exc_info=True,
        )
        return None
    if not isinstance(loaded, dict):
        corrupted = _preserve_corrupt_state_json(state_path)
        logging.getLogger(__name__).warning(
            "통합 설정 파일 최상위 값이 사전이 아니어서 기본 상태를 사용합니다(보존: %s): %s",
            corrupted,
            state_path,
        )
        return None
    return loaded


def ensure_default_config_files() -> AppState:
    """data/*가 없으면 기본값 파일로 자동 생성하고 현재 AppState 반환"""
    return load_app_state(create_missing=True)


def load_app_state(*, create_missing: bool = False) -> AppState:
    """통합 설정, 경로(data/*) 계층에서 유효한 AppState 로드"""
    if create_missing:
        paths_mod.ensure_default_rootdir_file()

    state_path = get_state_path()
    if not os.path.exists(state_path):
        initial_state = AppState()
        if create_missing:
            save_app_state(initial_state)
        return initial_state

    raw = _read_raw_state_json(state_path)
    if raw is None:
        return AppState()

    return parse_state_mapping(raw)


def save_app_state(
    state: AppState,
    *,
    root_dir: str | None = None,
) -> None:
    """통합 설정(data/config.json)을 저장하고 root_dir 지정 시 data/rootdir.txt를 함께 갱신"""
    if root_dir is not None:
        paths_mod.set_root_dir(root_dir)

    paths_mod.write_utf8_file(get_state_path(), render_state_jsonc(state))


def reset_app_state(
    *,
    preserve_root_dir: bool = True,
    preserve_recent_dirs: bool = False,
    preserve_layout: bool = True,
) -> AppState:
    """모든 분석 설정과 GUI 필터, 예외 상태를 기본값으로 복원하고 영구 저장"""
    current = load_app_state()
    fresh = AppState(
        paths=PathsConfig(
            recent_dirs=list(current.paths.recent_dirs) if preserve_recent_dirs else [],
        ),
        ui=UiState(
            layout=UiLayoutState(
                window_geometry=current.ui.layout.window_geometry if preserve_layout else "",
                table_header_state=(
                    current.ui.layout.table_header_state if preserve_layout else ""
                ),
                settings_tab=current.ui.layout.settings_tab if preserve_layout else 0,
                help_tab=current.ui.layout.help_tab if preserve_layout else 0,
                top_area_collapsed=(
                    current.ui.layout.top_area_collapsed if preserve_layout else False
                ),
                table_top_filename=(
                    current.ui.layout.table_top_filename if preserve_layout else ""
                ),
                table_top_row=current.ui.layout.table_top_row if preserve_layout else 0,
                table_left_scroll=(
                    current.ui.layout.table_left_scroll if preserve_layout else 0
                ),
                table_current_filename=(
                    current.ui.layout.table_current_filename if preserve_layout else ""
                ),
                column_preset=(
                    current.ui.layout.column_preset
                    if preserve_layout
                    else DEFAULT_COLUMN_PRESET
                ),
                column_preset_layouts=(
                    dict(current.ui.layout.column_preset_layouts) if preserve_layout else {}
                ),
            ),
        ),
    )
    save_app_state(
        fresh,
        root_dir=None if preserve_root_dir else DEFAULT_ROOT_DIR,
    )
    return fresh

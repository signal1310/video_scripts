"""실행 중 확인한 외부 도구 버전 상태를 공유하는 모듈

- FFmpeg 능력 확인(encode 영역)과 진단 표식(diagnostics 영역)이 같은 상태를 읽고 쓰도록 core 직속에 둠
- 확인된 버전을 관찰자에게 알리다 실패해도 버전 확인 자체는 막지 않음
"""

from __future__ import annotations

import logging
from collections.abc import Callable

# - 마지막으로 확인한 FFmpeg 버전 문자열: 진단 환경 줄과 표식 기록이 다시 실행하지 않고 읽음
_last_confirmed_ffmpeg_version: str = ""
# - 확인된 버전을 받을 관찰자(진단 표식 기록기). 진단 모듈이 한 방향으로 등록
_confirmed_version_hook: Callable[[str], None] | None = None
logger = logging.getLogger("src.diagnostics")


def last_confirmed_ffmpeg_version() -> str:
    """마지막으로 확인한 FFmpeg 버전 문자열 반환. 확인 기록이 없으면 빈 문자열"""
    return _last_confirmed_ffmpeg_version


def set_confirmed_version_hook(hook: Callable[[str], None] | None) -> None:
    """확인된 FFmpeg 버전을 받을 관찰자를 등록하거나 해제"""
    global _confirmed_version_hook
    _confirmed_version_hook = hook


def record_confirmed_ffmpeg_version(version_text: str) -> None:
    """비어 있지 않은 확인 FFmpeg 버전만 기록에 갱신하고 등록된 관찰자에게 알림"""
    global _last_confirmed_ffmpeg_version
    if not version_text:
        return
    _last_confirmed_ffmpeg_version = version_text
    hook = _confirmed_version_hook
    if hook is not None:
        try:
            hook(version_text)
        except Exception:
            logger.warning("확인한 FFmpeg 버전을 진단 표식에 알리지 못했습니다", exc_info=True)

"""내장 재생기가 화면을 표시하지 못할 때의 공용 판정 상태와 안내 문구

- 미리 보기와 전후 비교가 오류 신호와 무프레임 시간 초과를 같은 기준으로 판정
- Qt 재생기가 오류를 알리지 않은 채 프레임을 하나도 내지 않을 수 있어 재생 시작 뒤 유효 프레임 도착을 지켜봄
- 화면에는 실패 원인과 사용자가 실행할 수 있는 기본 플레이어 경로를 함께 안내
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# - 정상 파일의 첫 프레임은 재생 상태 진입 직후 오므로, 느린 로컬 읽기를 허용하면서도
#   프레임을 내지 않는 재생기는 짧은 시간 안에 멈춘 상태로 되돌리고 자리 잡음
NO_FRAME_TIMEOUT_MS: int = 2000
# - 재생기는 로드 신호도 오류도 내지 않은 채 멈춰 있을 수 있으므로, 로딩이 늦더라도 이 시간 안에
#   읽기나 재생 상태에 들어오지 않으면 재생 불가로 보고 검은 화면에 갇히지 않게 함
LOAD_STALL_TIMEOUT_MS: int = 10000


class PlaybackFailure(Enum):
    """내장 재생기가 화면을 표시하지 못한 사유"""

    ERROR = "error"
    NO_FRAMES = "no_frames"


_FAILURE_MESSAGES: dict[PlaybackFailure, str] = {
    PlaybackFailure.ERROR: (
        "영상을 열지 못했습니다. 파일이 손상되었거나 지원하지 않는 형식일 수 있습니다. "
        "메인 창의 파일 메뉴에서 선택 영상 재생을 실행해 기본 플레이어로 열어 보세요."
    ),
    PlaybackFailure.NO_FRAMES: (
        "재생기는 영상을 읽었지만 화면을 표시하지 못했습니다. 지원하지 않는 코덱일 수 있습니다. "
        "메인 창의 파일 메뉴에서 선택 영상 재생을 실행해 기본 플레이어로 열어 보세요."
    ),
}


def playback_failure_message(failure: PlaybackFailure) -> str:
    """실패 사유에 맞는 사용자 안내 문구"""
    return _FAILURE_MESSAGES[failure]


@dataclass
class PlaybackWatch:
    """재생 시작 뒤 유효 프레임이 오는지 지켜보는 상태

    - 재생을 시작할 때 `begin`, 사용자가 직접 멈추거나 소스를 놓을 때 `disarm` 또는 `reset`
    - 유효 프레임이 다 도착하면 `note_frame(complete=True)`로 성공 처리
    - 실패는 `take_failure`가 한 번만 참을 돌려줘 오류, 끝 상태, 시간 초과가 같은 안내를 거듭 내지 않게 함
    """

    armed: bool = False
    frames_seen: bool = False
    failed: bool = False

    def begin(self) -> None:
        """새 재생 시도를 지켜보기 시작"""
        self.armed = True
        self.frames_seen = False
        self.failed = False

    def disarm(self) -> None:
        """사용자가 재생을 멈추거나 소스를 비워 더 지켜보지 않음"""
        self.armed = False

    def reset(self) -> None:
        """다음 미디어를 위해 모든 상태를 비움"""
        self.armed = False
        self.frames_seen = False
        self.failed = False

    def note_frame(self, *, complete: bool = True) -> None:
        """유효 프레임 도착을 기록, 두 재생기 중 한쪽만 온 경우는 complete가 거짓"""
        if not self.armed or not complete:
            return
        self.frames_seen = True
        self.armed = False

    def take_failure(self, *, error: bool = False) -> bool:
        """이번 시도의 실패를 처음 보고하는 경우에만 참을 돌려줌

        - 오류는 재생 시작 전에도 보고하지만, 프레임 없음은 지켜보는 재생 중에만 판정
        - 이미 프레임을 받았으면 프레임 없음 실패로 보지 않음
        """
        if self.failed:
            return False
        if not error and (not self.armed or self.frames_seen):
            return False
        self.failed = True
        self.armed = False
        return True

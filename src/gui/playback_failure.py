"""내장 재생기가 화면을 표시하지 못할 때의 공용 판정 상태와 안내 문구

- 미리 보기와 전후 비교가 오류 신호와 무프레임, 로딩 지연 시간 초과를 같은 기준으로 판정
- Qt 재생기가 오류를 알리지 않은 채 프레임을 하나도 내지 않을 수 있어 재생 시작 뒤 유효 프레임 도착을 지켜봄
- 화면에는 실패 원인과 사용자가 실행할 수 있는 기본 플레이어 경로를 함께 안내
"""

from __future__ import annotations

from enum import Enum

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

# - 정상 파일의 첫 프레임은 재생 상태 진입 직후 오므로, 느린 로컬 읽기를 허용하면서도
#   프레임을 내지 않는 재생기는 짧은 시간 안에 멈춘 상태로 되돌리고 자리 잡음
NO_FRAME_TIMEOUT_MS: int = 2000
# - 재생기는 로드 신호도 오류도 내지 않은 채 멈춰 있을 수 있으므로, 로딩이 늦더라도 이 시간 안에
#   읽기나 재생 상태에 들어오지 않으면 재생 불가로 보고 검은 화면에 갇히지 않게 함
LOAD_STALL_TIMEOUT_MS: int = 10000
_PLAYER_SLOTS: int = 2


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


class PlaybackWatchdog(QObject):
    """재생기 오류와 무프레임, 로딩 지연 시간 초과를 지켜보는 공용 감시자

    - 엔진은 재생 시작/정지, 미디어 읽음, 유효 프레임 도착, 오류, 끝 도달만 알림
    - 쓰는 재생기가 둘이면 둘 다 미디어를 읽고 둘 다 유효 프레임을 보내야 성공으로 봄
    - 무프레임 시간은 미디어를 읽은 뒤부터 세어 느린 로딩을 프레임 없음 실패로 오판하지 않음
    - 실패는 한 번만 알리고, 미리 본 오류는 다음 재생 시작 때 알린 뒤 지움
    """

    failure_detected = pyqtSignal(object)

    def __init__(self, parent: QObject | None = None, *, report_errors_when_idle: bool = False) -> None:
        super().__init__(parent)
        self._report_errors_when_idle = report_errors_when_idle
        self._required_players: int = 1
        self._watching: bool = False
        self._armed: bool = False
        self._failed: bool = False
        self._frames_seen: bool = False
        self._loaded: list[bool] = [False] * _PLAYER_SLOTS
        self._frames: list[bool] = [False] * _PLAYER_SLOTS
        self._ended: list[bool] = [False] * _PLAYER_SLOTS
        self._pending_errors: list[bool] = [False] * _PLAYER_SLOTS
        self._reported_error_players: list[bool] = [False] * _PLAYER_SLOTS
        self._frame_timeout_armed: bool = False
        self._load_stall_armed: bool = False
        self._no_frame_timer = QTimer(self)
        self._no_frame_timer.setSingleShot(True)
        self._no_frame_timer.setInterval(NO_FRAME_TIMEOUT_MS)
        self._no_frame_timer.timeout.connect(self._on_no_frame_timeout)
        self._load_stall_timer = QTimer(self)
        self._load_stall_timer.setSingleShot(True)
        self._load_stall_timer.setInterval(LOAD_STALL_TIMEOUT_MS)
        self._load_stall_timer.timeout.connect(self._on_load_stall_timeout)

    @property
    def armed(self) -> bool:
        """이번 재생 시도가 아직 유효 프레임을 기다리는지"""
        return self._armed

    @property
    def failed(self) -> bool:
        """이번 시도에서 실패를 이미 알렸는지"""
        return self._failed

    @property
    def frames_seen(self) -> bool:
        """이번 시도에서 쓰는 재생기의 유효 프레임이 다 왔는지"""
        return self._frames_seen

    @property
    def no_frame_timer_active(self) -> bool:
        """무프레임 시간 초과 타이머가 도는지"""
        return self._no_frame_timer.isActive()

    @property
    def load_stall_timer_active(self) -> bool:
        """로딩 지연 시간 초과 타이머가 도는지"""
        return self._load_stall_timer.isActive()

    def start(self, *, players: int = 1) -> bool:
        """새 재생 시도를 지켜보기 시작, 시작 전에 본 오류가 있으면 알리고 거짓을 돌려줌"""
        self._required_players = players
        self._stop_timers()
        self._failed = False
        self._frames_seen = False
        self._frames = [False] * _PLAYER_SLOTS
        self._ended = [False] * _PLAYER_SLOTS
        self._reported_error_players = [False] * _PLAYER_SLOTS
        self._watching = True
        self._armed = True
        if any(self._pending_errors[:players]):
            pending_players = [index for index in range(players) if self._pending_errors[index]]
            self._pending_errors = [False] * _PLAYER_SLOTS
            for index in pending_players:
                self._reported_error_players[index] = True
            self._report_failure(PlaybackFailure.ERROR, error=True)
            return False
        if all(self._loaded[:players]):
            self._arm_no_frame_timeout()
        else:
            self._arm_load_stall_timeout()
        return True

    def stop(self) -> None:
        """재생 시도를 접고 타이머를 멈추되 미디어를 읽은 상태와 미리 본 오류는 남김"""
        self._watching = False
        self._armed = False
        self._stop_timers()

    def reset(self) -> None:
        """다음 미디어를 위해 감시 상태와 읽음, 오류, 프레임 기록을 모두 비움"""
        self._watching = False
        self._armed = False
        self._failed = False
        self._frames_seen = False
        self._frames = [False] * _PLAYER_SLOTS
        self._loaded = [False] * _PLAYER_SLOTS
        self._ended = [False] * _PLAYER_SLOTS
        self._pending_errors = [False] * _PLAYER_SLOTS
        self._reported_error_players = [False] * _PLAYER_SLOTS
        self._stop_timers()

    def media_loaded(self, player: int = 0) -> None:
        """재생기가 미디어를 읽었음을 기록, 쓰는 재생기가 모두 읽으면 무프레임 감시를 시작"""
        self._loaded[player] = True
        self._pending_errors[player] = False
        if not self._armed or not all(self._loaded[: self._required_players]):
            return
        self._load_stall_armed = False
        self._load_stall_timer.stop()
        self._arm_no_frame_timeout()

    def frame_arrived(self, player: int = 0) -> None:
        """유효 프레임 도착을 기록, 쓰는 재생기가 모두 보냈으면 감시를 성공으로 끝냄"""
        if not self._armed:
            return
        self._frames[player] = True
        if not all(self._frames[: self._required_players]):
            return
        self._frames_seen = True
        self._armed = False
        self._stop_timers()

    def end_player(self, player: int = 0) -> None:
        """재생기가 미디어 끝에 닿았음을 기록, 이번 시도의 재생기가 모두 끝나면 감시를 접음

        - 한 재생기만 끝난 동안에는 남은 재생기의 오류와 무프레임을 계속 지켜봄
        """
        self._ended[player] = True
        if not self._attempt_ended():
            return
        self._watching = False
        self._armed = False
        self._stop_timers()

    def error(self, player: int = 0) -> None:
        """재생기 오류를 기록, 재생 중이거나 즉시 보고 모드면 실패로 알리고 아니면 다음 시작 때 알림

        - 이미 끝난 시도의 오류는 즉시 보고 모드에서도 다음 시작 때 알리도록 남김
        - 다른 재생기가 아직 재생 중이어도 이미 끝난 재생기의 오류는 다음 시작 때 알리도록 남김
        - 이미 실패를 알린 시도에서 다른 재생기가 오류를 보내면 다음 시작 때 알리도록 남김
        - 같은 재생기의 거듭된 오류는 이미 보고한 실패에 포함되므로 남기지 않아 다음 시작을 막지 않음
        """
        if self._failed:
            if not self._reported_error_players[player]:
                self._pending_errors[player] = True
            return
        if self._attempt_ended() or self._ended[player] or (not self._report_errors_when_idle and not self._watching):
            self._pending_errors[player] = True
            return
        self._pending_errors[player] = False
        self._report_failure(PlaybackFailure.ERROR, error=True, player=player)

    def end_reached(self, player: int = 0) -> bool:
        """미디어 끝에 닿았을 때 해당 재생기가 프레임을 내지 않았으면 실패로 알리고 참을 돌려줌

        - 다른 재생기가 프레임을 냈어도 이 재생기의 프레임이 없으면 프레임 없음 실패로 봄
        - 이 재생기가 프레임을 냈으면 실패로 보지 않고 남은 재생기의 감시를 이어 감
        """
        if self._frames[player]:
            return False
        return self._report_failure(PlaybackFailure.NO_FRAMES)

    def _arm_no_frame_timeout(self) -> None:
        """미디어를 읽은 뒤부터 프레임 도착 제한 시간을 세기 시작"""
        if not self._armed or self._frame_timeout_armed or self._frames_seen:
            return
        self._frame_timeout_armed = True
        self._no_frame_timer.start()

    def _arm_load_stall_timeout(self) -> None:
        """재생 시작 뒤 미디어 읽기 신호를 기다리는 로딩 지연 감시를 시작"""
        self._load_stall_armed = True
        self._load_stall_timer.start()

    def _stop_timers(self) -> None:
        """프레임 도착과 로딩 지연 감시 타이머를 모두 멈춤"""
        self._frame_timeout_armed = False
        self._no_frame_timer.stop()
        self._load_stall_armed = False
        self._load_stall_timer.stop()

    def _on_no_frame_timeout(self) -> None:
        """재생 시작 뒤 정해진 시간 동안 유효 프레임이 없으면 실패로 알림"""
        if not self._frame_timeout_armed:
            return
        self._report_failure(PlaybackFailure.NO_FRAMES)

    def _on_load_stall_timeout(self) -> None:
        """재생 시작 뒤 정해진 시간 동안 읽기 신호가 없으면 실패로 알림"""
        if not self._load_stall_armed:
            return
        self._load_stall_armed = False
        self._load_stall_timer.stop()
        self._report_failure(PlaybackFailure.NO_FRAMES)

    def _attempt_ended(self) -> bool:
        """이번 시도에 쓰는 재생기가 모두 미디어 끝에 닿았는지"""
        return all(self._ended[: self._required_players])

    def _report_failure(
        self,
        failure: PlaybackFailure,
        *,
        error: bool = False,
        player: int | None = None,
    ) -> bool:
        """이번 시도의 실패를 처음 보고할 때만 감시를 멈추고 신호를 보냄

        - 오류는 재생 시작 전에도 알리지만, 프레임 없음은 지켜보는 재생 중에만 판정
        - 이미 프레임을 받았으면 프레임 없음 실패로 보지 않음
        - 신호 처리 중 재진입한 같은 재생기 오류가 다시 대기하지 않도록 보고 표시를 먼저 함
        """
        if self._failed:
            return False
        if not error and (not self._armed or self._frames_seen):
            return False
        self._failed = True
        self._armed = False
        self._watching = False
        self._stop_timers()
        if player is not None:
            self._reported_error_players[player] = True
        self.failure_detected.emit(failure)
        return True

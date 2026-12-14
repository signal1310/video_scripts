"""미리 보기 창과 컨트롤러가 공유하는 콜백 묶음 값 객체

- 창 생성 인자를 재생 환경, 창 표시, 비교 및 crop 편집 정책 세 묶음으로 나눔
- 읽기 함수는 실행할 때 호출하는 참조로 보관해 영상 전환마다 설정 사본을 만들지 않음
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from src.core.models import ActiveFrame, VideoEvaluation
from src.core.settings.ui_state import UiPreviewInfoState


@dataclass(frozen=True, slots=True)
class PlaybackEnvironment:
    """재생 시점, 음량, 배속, 단축키처럼 재생마다 다시 읽는 콜백 묶음"""

    get_seek_seconds: Callable[[], int]
    get_audio: Callable[[], tuple[int, bool]]
    set_audio: Callable[[int, bool], None]
    get_shortcuts: Callable[[], Mapping[str, str]]
    forward_key: Callable[[str], bool]
    get_playback_rate: Callable[[], float]
    set_playback_rate: Callable[[float], None]


@dataclass(frozen=True, slots=True)
class WindowPresentation:
    """정보 표시, 전체 화면, 항상 위, 무대 배경처럼 창 표시 상태를 읽고 저장하는 콜백 묶음

    - 무대 배경과 테두리, 배경 전환은 선택이며 없으면 창이 기본 표시를 고름
    """

    get_info_state: Callable[[], UiPreviewInfoState]
    on_info_changed: Callable[[], None]
    get_fullscreen: Callable[[], bool]
    on_fullscreen_changed: Callable[[bool], None]
    get_always_on_top: Callable[[], bool]
    on_always_on_top_changed: Callable[[bool], None]
    get_stage_background: Callable[[], str] | None = None
    get_frame_outline: Callable[[], bool] | None = None
    cycle_background: Callable[[], str] | None = None


@dataclass(frozen=True, slots=True)
class PreviewPolicy:
    """비교 뷰와 crop 편집이 저장 대상에 요청하는 선택 콜백 묶음

    - 창은 생성 때 이 값을 한 번 읽으므로, 생성 뒤 crop 대상 변경은 창의
      `set_crop_edit_targets`로만 반영함
    """

    get_compare_top_bar_collapsed: Callable[[], bool] | None = None
    on_compare_top_bar_collapsed_changed: Callable[[bool], None] | None = None
    get_magnify_filter: Callable[[], str] | None = None
    on_magnify_filter_changed: Callable[[str], None] | None = None
    apply_compare_manual_target: Callable[[VideoEvaluation, str | None], bool] | None = None
    apply_manual_active_frame: Callable[[VideoEvaluation, ActiveFrame | None], None] | None = None
    apply_crop_exclusion: Callable[[VideoEvaluation, bool], None] | None = None
    crop_enabled_provider: Callable[[], bool] | None = None

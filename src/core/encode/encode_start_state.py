"""인코딩 시작 메뉴 항목의 활성 여부와 비활성 사유를 계산하는 순수 함수 모듈

- 사유 문구는 docs/plans/done/direct-encoding/HISTORY.md 11.1절(PLAN.md 8절)의 승인 문구를 씀
- 항목은 숨기지 않고 비활성으로 두며, 사유는 메뉴 툴팁과 상태 표시줄에 표시됨
"""

from dataclasses import dataclass

from src.core.encode.encoder_trial import EncoderTrialResult
from src.core.encode.ffmpeg_capability import FfmpegCapability

ANALYSIS_BUSY_TEXT: str = "분석이 끝난 뒤 시작할 수 있습니다."
ENCODE_RUNNING_TEXT: str = "인코딩 창을 엽니다. 진행 중인 영상은 진행 탭에서 볼 수 있습니다."
NO_TARGET_TEXT: str = "인코딩할 영상이 없습니다."
BATCH_FINISHED_TEXT: str = "인코딩 결과를 확인합니다."
FFMPEG_UNUSABLE_PREFIX: str = "FFmpeg를 쓸 수 없어 시작할 수 없습니다: "
ENCODER_CHECKING_TEXT: str = "인코더를 확인하는 중입니다."


@dataclass(frozen=True, slots=True)
class StartState:
    """인코딩 시작 항목 상태. reason은 비활성일 때만 비어 있지 않고, pending이면 시험이 끝나지 않아 다시 확인해야 함"""

    enabled: bool
    reason: str
    pending: bool


def evaluate_start_state(
    *,
    analysis_busy: bool,
    encode_running: bool,
    has_targets: bool,
    capability: FfmpegCapability,
    encoder: EncoderTrialResult | None,
    has_batch: bool = False,
) -> StartState:
    """조건을 승인된 순서(분석, 진행, 대상, FFmpeg, 인코더)로 검사해 첫 사유를 돌려줌

    - encoder가 None이면 인코더 시험이 끝나지 않은 것으로 봄(pending)
    - 대상이 없어도 끝난 배치가 있으면 창을 다시 열 수 있게 활성으로 둠
    """
    if analysis_busy:
        return StartState(enabled=False, reason=ANALYSIS_BUSY_TEXT, pending=False)
    if encode_running:
        # - 진행 중에도 창을 열어 상태를 볼 수 있게 항목은 활성으로 두고 안내 문구만 보여 줌
        return StartState(enabled=True, reason=ENCODE_RUNNING_TEXT, pending=False)
    if not has_targets:
        if has_batch:
            return StartState(enabled=True, reason=BATCH_FINISHED_TEXT, pending=False)
        return StartState(enabled=False, reason=NO_TARGET_TEXT, pending=False)
    if not capability.usable:
        return StartState(enabled=False, reason=f"{FFMPEG_UNUSABLE_PREFIX}{capability.reason}", pending=False)
    if encoder is None:
        return StartState(enabled=False, reason=ENCODER_CHECKING_TEXT, pending=True)
    if not encoder.usable:
        return StartState(enabled=False, reason=encoder.reason, pending=False)
    return StartState(enabled=True, reason="", pending=False)

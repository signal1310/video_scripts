"""인코딩 탭의 FFmpeg 상태와 목표 인코딩 방식 상태 문구를 계산하는 모듈

- 객체 이름(오류 스타일 여부)과 문구를 짝으로 돌려주며, 위젯에 적용하는 일은 execution_sections.py가 맡음
"""

from dataclasses import dataclass

from src.core.config import ENCODE_CODEC_CHOICES
from src.core.encode.encoder_trial import EncoderTrialCache, check_encoder
from src.core.encode.ffmpeg_capability import FfmpegCapability
from src.gui.settings.execution_texts import CODEC_AVAILABLE_TEXT, CODEC_CHECKING_TEXT, CODEC_UNAVAILABLE_PREFIX

STATUS_OBJECT_ERROR: str = "ErrorHintLabel"
STATUS_OBJECT_NORMAL: str = "SettingDesc"
STATUS_TOOLTIP_ACTION: str = "FFmpeg 상태를 다시 확인하고 고급 설정을 엽니다."
_UNKNOWN_VERSION_TEXT: str = "버전을 확인하지 못해 그대로 사용합니다"
_UNKNOWN_VERSION_DETAIL: str = "확인하지 못함"
VMAF_SUPPORTED_TEXT: str = "VMAF 지원"
VMAF_MISSING_TEXT: str = "VMAF 미지원"
_VMAF_SUPPORTED_DETAIL: str = "화질 지표 VMAF를 잴 수 있습니다."
_VMAF_MISSING_DETAIL: str = "화질 지표 VMAF를 잴 수 없어 SSIM으로 대신 잽니다."


@dataclass(frozen=True, slots=True)
class CodecChoices:
    """화면에 보일 목표 인코딩 방식 선택지와, 아직 끝나지 않은 시험이 있는지 여부"""

    choices: tuple[tuple[str, str], ...]
    pending: bool


@dataclass(frozen=True, slots=True)
class CodecStatus:
    """목표 인코딩 방식 상태 줄. pending이면 시험이 끝나지 않아 다시 확인해야 함"""

    object_name: str
    text: str
    pending: bool


@dataclass(frozen=True, slots=True)
class FfmpegStatus:
    """FFmpeg 상태 배지의 객체 이름(오류 스타일 여부), 짧은 문구와 상세 툴팁"""

    object_name: str
    text: str
    tooltip: str


def _vmaf_detail(capability: FfmpegCapability) -> str:
    """VMAF 지원 여부의 툴팁 설명. 미지원이면 SSIM 대체를 함께 알림"""
    return _VMAF_SUPPORTED_DETAIL if capability.has_vmaf else _VMAF_MISSING_DETAIL


def _ffmpeg_tooltip(capability: FfmpegCapability) -> str:
    """실행 파일 경로, 버전, VMAF 지원, 인코더 수, 사유를 존댓말로 줄맞춰 안내"""
    version = capability.version_text or _UNKNOWN_VERSION_DETAIL
    vmaf = VMAF_SUPPORTED_TEXT if capability.has_vmaf else VMAF_MISSING_TEXT
    lines: list[str] = [
        f"실행 파일: {capability.executable}",
        f"버전: {version}",
        f"{vmaf}: {_vmaf_detail(capability)}",
        f"사용 가능 인코더 {len(capability.encoders)}개를 확인했습니다.",
    ]
    if capability.reason:
        lines.append(f"참고: {capability.reason}")
    lines.append(STATUS_TOOLTIP_ACTION)
    return "\n".join(lines)


def ffmpeg_status(capability: FfmpegCapability) -> FfmpegStatus:
    """FFmpeg 확인 결과를 상태 배지 값으로 돌려줌

    - 날짜형 빌드는 해석한 (주, 부) 값이 최소 버전으로 바뀌므로, 확인한 버전 문자열을 그대로 씀
    - 경로, 버전, VMAF 지원, 인코더 수, 사유는 툴팁에 담고, 사용할 수 없으면 사유를 오류 스타일로 둠
    """
    tooltip = _ffmpeg_tooltip(capability)
    if not capability.usable:
        return FfmpegStatus(STATUS_OBJECT_ERROR, f"사용할 수 없음: {capability.reason}", tooltip)
    if not capability.version_text:
        # - 버전을 읽지 못해도 VMAF 지원 여부는 툴팁에 남기고 배지 문구는 짧게 유지
        return FfmpegStatus(STATUS_OBJECT_NORMAL, f"사용 가능: {_UNKNOWN_VERSION_TEXT}", tooltip)
    vmaf = VMAF_SUPPORTED_TEXT if capability.has_vmaf else VMAF_MISSING_TEXT
    return FfmpegStatus(STATUS_OBJECT_NORMAL, f"사용 가능: FFmpeg {capability.version_text}, {vmaf}", tooltip)


def codec_status(capability: FfmpegCapability | None, codec: str, cache: EncoderTrialCache) -> CodecStatus:
    """목표 인코딩 방식을 이 PC에서 쓸 수 있는지 상태 줄로 돌려줌

    - 확인 전이면 문구가 빈 값이고, FFmpeg를 쓸 수 없으면 FFmpeg 사유를 따름
    - 인코더 목록 확인 뒤 시험 인코딩 결과를 쓰며, 시험이 끝나기 전에는 확인 중으로 두고 시험을 시작함
    """
    if capability is None:
        return CodecStatus(STATUS_OBJECT_NORMAL, "", pending=False)
    if not capability.usable:
        return CodecStatus(STATUS_OBJECT_ERROR, f"{CODEC_UNAVAILABLE_PREFIX}{capability.reason}", pending=False)
    result = check_encoder(capability, codec, cache)
    if result is None:
        return CodecStatus(STATUS_OBJECT_NORMAL, CODEC_CHECKING_TEXT, pending=True)
    if result.usable:
        return CodecStatus(STATUS_OBJECT_NORMAL, CODEC_AVAILABLE_TEXT, pending=False)
    return CodecStatus(STATUS_OBJECT_ERROR, f"{CODEC_UNAVAILABLE_PREFIX}{result.reason}", pending=False)


def codec_choices(
    capability: FfmpegCapability | None,
    cache: EncoderTrialCache,
    *,
    selected: str,
) -> CodecChoices:
    """이 PC에서 시험에 실패한 인코더를 뺀 목표 인코딩 방식 선택지를 돌려줌

    - 저장된 설정을 그대로 보여 줄 수 있도록 현재 선택 값은 시험 결과와 무관하게 남김
    - 현재 선택 값이 능력 시험에 실패해도 선택지에 남기고 저장 값을 바꾸지 않음(상태 줄이 사유를 보여 줌)
    - 시험이 끝나지 않은 인코더는 선택지에 두되 pending을 세워 다시 확인하게 함
    - FFmpeg 확인 전이거나 쓸 수 없으면 전체 선택지를 그대로 둠
    """
    if capability is None or not capability.usable:
        return CodecChoices(ENCODE_CODEC_CHOICES, False)
    visible: list[tuple[str, str]] = []
    pending = False
    for label, name in ENCODE_CODEC_CHOICES:
        if name == selected:
            visible.append((label, name))
            pending = pending or check_encoder(capability, name, cache) is None
            continue
        result = check_encoder(capability, name, cache)
        if result is None:
            pending = True
            visible.append((label, name))
        elif result.usable:
            visible.append((label, name))
    return CodecChoices(tuple(visible), pending)

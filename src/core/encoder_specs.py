"""인코더 정의의 단일 기준 모듈: 이름, 코덱 계열, 선택지 라벨, 품질 옵션, 기본 인자, 레벨 상한

- 설정 선택지(config), 계열 매핑(config), FFmpeg 인자 생성(ffmpeg_command), 레벨 상한 계산이 이 표를 공유
- 사용 불가(available=False) 인코더는 선택지에 나타나지 않으며, 저장된 설정 값도 기본 인코더로 대체됨
"""

import math
from dataclasses import dataclass

NVENC_BASE_ARGS: tuple[str, ...] = ("-preset:v", "p4", "-tune:v", "hq", "-rc", "vbr", "-level:v", "auto")
X265_BASE_ARGS: tuple[str, ...] = ("-preset:v", "medium")
X264_BASE_ARGS: tuple[str, ...] = ("-preset:v", "medium")
# - SVT-AV1 프리셋 4(medium). AV1 실측과 재검산이 이 프리셋 조건의 값(docs/policy/calibration.md 상수 실측 근거 요약)
SVT_AV1_BASE_ARGS: tuple[str, ...] = ("-preset:v", "4")
# - av1_nvenc의 `-profile` 타입은 정수이며, AV1 Main은 0(문자열 main은 파싱에서 거부됨)
AV1_NVENC_MAIN_PROFILE: str = "0"
DEFAULT_ENCODER_NAME: str = "hevc_nvenc"
# - 인코딩 인자 구성의 판. 올리면 옛 판으로 시작한 배치의 대기 항목을 이어서 인코딩하지 않고 제외
ENCODE_ARGS_REVISION: int = 0

MACROBLOCK_SIZE_PX: int = 16
# - (레벨 식별자 ffprobe 표기, MaxLumaPs, MaxLumaSr, Main 프로파일 MaxBR kbps)
#   NVENC 자동 레벨 선택을 1초 합성 클립으로 확인한 결과(4K60 -> 5.1, 1080p60 -> 4.1 등)와 일치
HEVC_LEVEL_LIMITS: tuple[tuple[int, int, int, int], ...] = (
    (31, 983_040, 33_177_600, 10_000),
    (40, 2_228_224, 66_846_720, 12_000),
    (41, 2_228_224, 133_693_440, 20_000),
    (50, 8_912_896, 267_386_880, 25_000),
    (51, 8_912_896, 534_773_760, 40_000),
    (52, 8_912_896, 1_069_547_520, 60_000),
    (60, 35_651_584, 4_278_190_080, 60_000),
)
# - (레벨 식별자, MaxFS(매크로블록), MaxMBPS, High 프로파일 MaxBR kbps)
H264_LEVEL_LIMITS: tuple[tuple[int, int, int, int], ...] = (
    (31, 3_600, 108_000, 17_500),
    (40, 8_192, 245_760, 25_000),
    (41, 8_192, 245_760, 62_500),
    (42, 8_704, 522_240, 62_500),
    (50, 22_080, 589_824, 168_750),
    (51, 36_864, 983_040, 300_000),
    (52, 36_864, 2_073_600, 300_000),
)


@dataclass(frozen=True, slots=True)
class EncoderSpec:
    """인코더 한 종의 정의. quality_option이 None이면 인자 구성이 미확정이라 선택지에서 제외"""

    name: str
    family: str
    label: str
    quality_option: str | None
    quality_min: float
    quality_max: float
    integer_scale: bool
    is_nvenc: bool
    base_args: tuple[str, ...]
    profile: str | None
    # - 10비트 SDR 유지 경로의 프로필. None이면 10비트 출력에도 -profile 인자를 붙이지 않음
    ten_bit_profile: str | None
    stage: int
    available: bool


ENCODER_SPECS: tuple[EncoderSpec, ...] = (
    EncoderSpec(
        "hevc_nvenc", "hevc", "HEVC (NVENC GPU, 기본)", "-cq:v", 0.0, 51.0, False, True,
        NVENC_BASE_ARGS, "main", "main10", 3, True,
    ),
    EncoderSpec(
        "libx265", "hevc", "HEVC (CPU x265)", "-crf:v", 0.0, 51.0, False, False,
        X265_BASE_ARGS, None, "main10", 3, True,
    ),
    EncoderSpec(
        "h264_nvenc", "h264", "H.264 (NVENC GPU)", "-cq:v", 0.0, 51.0, False, True,
        NVENC_BASE_ARGS, "high", None, 3, True,
    ),
    EncoderSpec(
        "libx264", "h264", "H.264 (CPU x264)", "-crf:v", 0.0, 51.0, False, False,
        X264_BASE_ARGS, None, None, 3, True,
    ),
    # - 아래 항목은 장치 확보와 인자 구성 확정 전까지 비활성
    EncoderSpec(
        "hevc_qsv", "hevc", "HEVC (Intel Quick Sync)", "-global_quality", 1.0, 51.0, True, False,
        (), None, None, 3, False,
    ),
    EncoderSpec(
        "hevc_amf", "hevc", "HEVC (AMD AMF)", None, 0.0, 51.0, True, False,
        (), None, None, 3, False,
    ),
    # - AV1 계열은 능력 시험을 통과한 인코더만 화면 선택지에 노출
    # - av1_nvenc의 프로파일 옵션은 정수만 받으므로 Main을 "0"으로 지정(AV1 프로파일 문법 확인)
    EncoderSpec(
        "av1_nvenc", "av1", "AV1 (NVENC GPU, RTX 40+)", "-cq:v", 0.0, 63.0, False, True,
        NVENC_BASE_ARGS, AV1_NVENC_MAIN_PROFILE, AV1_NVENC_MAIN_PROFILE, 5, True,
    ),
    # - libsvtav1은 10비트에도 -profile을 받지 않음(main10을 넘기면 인코더가 실패)
    EncoderSpec(
        "libsvtav1", "av1", "AV1 (CPU SVT-AV1)", "-crf", 0.0, 63.0, True, False,
        SVT_AV1_BASE_ARGS, None, None, 5, True,
    ),
)

ENCODER_BY_NAME: dict[str, EncoderSpec] = {spec.name: spec for spec in ENCODER_SPECS}
# - 설정 선택지와 예상 출력 목록이 함께 쓰는, 능력 시험을 통과해 고를 수 있는 인코더 이름(정의 순서)
AVAILABLE_ENCODER_NAMES: tuple[str, ...] = tuple(
    spec.name for spec in ENCODER_SPECS if spec.available
)
_ENCODE_CODEC_LABELS: dict[str, str] = {spec.name: spec.label for spec in ENCODER_SPECS}
# - 목표 인코더가 속한 코덱 그룹 별칭으로, CODEC_WEIGHT_GROUPS의 키와 동일한 이름 사용. 미활성 인코더도 계열은 판정에 필요
ENCODE_CODEC_FAMILY: dict[str, str] = {spec.name: spec.family for spec in ENCODER_SPECS}
ENCODE_REFERENCE_FAMILY: str = "h264"
ENCODE_FAMILY_LABELS: dict[str, str] = {"hevc": "HEVC", "h264": "H.264", "av1": "AV1"}
FAMILY_HEVC: str = "hevc"
FAMILY_H264: str = "h264"
FAMILY_AV1: str = "av1"
# - 자동 레벨 인자(-level:v auto)를 쓰는 코덱 계열. NVENC HEVC/H.264만 자동 레벨 비트레이트 상한이 걸림
AUTO_LEVEL_FAMILIES: frozenset[str] = frozenset({FAMILY_HEVC, FAMILY_H264})
# - 계열별로 코덱을 표준으로 담는 컨테이너 확장자(docs/policy/encoding.md 인코딩 계획과 명령 생성). None은 아직 확인하지 않은 계열
# - AV1은 MP4(`av01`)와 MKV를 표준으로 담고, MOV는 원본 형식을 유지하지 않고 MP4로 저장
FAMILY_STANDARD_CONTAINERS: dict[str, frozenset[str] | None] = {
    "h264": frozenset({"mp4", "mov", "mkv", "ts", "flv", "avi"}),
    "hevc": frozenset({"mp4", "mov", "mkv", "ts"}),
    "av1": frozenset({"mp4", "mkv"}),
}
# - 인코딩 태그를 기록할 수 있는 컨테이너 확장자
TAG_RECORDABLE_CONTAINERS: frozenset[str] = frozenset({"mp4", "mov", "mkv"})
_PENDING_CONTAINER_REASON: str = "출력 형식 규칙을 확인하지 않은 계열"


def keep_container_block_reason(ext: str, family: str) -> str | None:
    """원본 형식 유지 정책에서 확장자 원본이 MP4로 바뀌는 이유를 돌려주며, 원본 형식을 유지하면 None

    - 코덱 계열을 표준으로 담지 못하는 확장자는 코덱 사유, 태그를 기록할 수 없는 확장자는 태그 사유
    """
    standard = FAMILY_STANDARD_CONTAINERS.get(family)
    if standard is None:
        return _PENDING_CONTAINER_REASON
    if ext not in standard:
        return f"{ENCODE_FAMILY_LABELS.get(family, family)} 코덱을 표준으로 담지 못함"
    if ext not in TAG_RECORDABLE_CONTAINERS:
        return "인코딩 태그를 기록할 수 없음"
    return None


def keep_container_exts(family: str) -> frozenset[str] | None:
    """원본 형식을 유지하는 확장자 집합(계열 표준과 태그 기록 가능 형식의 교집합). 확인하지 않은 계열은 None"""
    standard = FAMILY_STANDARD_CONTAINERS.get(family)
    if standard is None:
        return None
    return standard & TAG_RECORDABLE_CONTAINERS


def get_encoder_spec(name: str) -> EncoderSpec | None:
    """인코더 이름에 대응하는 정의 반환, 미등록 이름은 None"""
    return ENCODER_BY_NAME.get(name)


def get_encode_codec_label(codec: str) -> str:
    """목표 인코딩 코덱 코드에 대응하는 사용자 표시 라벨 반환"""
    return _ENCODE_CODEC_LABELS.get(codec, codec)


def get_encode_codec_family(codec: str) -> str:
    """목표 인코딩 코덱이 속한 코덱 그룹 별칭 반환, 미등록 값은 기준 코덱(H.264)으로 간주"""
    return ENCODE_CODEC_FAMILY.get(codec, ENCODE_REFERENCE_FAMILY)


def keeps_ten_bit_output(family: str, is_10bit: bool, is_hdr: bool) -> bool:
    """10비트 SDR 원본을 HEVC나 AV1로 인코딩해 10비트 출력을 유지하는지

    - H.264는 재생기와 VR 기기 호환성을 위해 8비트로 내리고, HDR 원본은 이 규칙의 대상이 아님
    - 인코딩 계획과 영향 집계가 같은 판단을 쓰도록 기준을 한곳에 둠
    """
    return family in (FAMILY_HEVC, FAMILY_AV1) and is_10bit and not is_hdr


def _mb_count(width: int, height: int) -> int:
    """매크로블록 단위 프레임 크기(MaxFS 비교용) 계산"""
    return math.ceil(width / MACROBLOCK_SIZE_PX) * math.ceil(height / MACROBLOCK_SIZE_PX)


def _hevc_level_cap_kbps(width: int, height: int, fps: float) -> int | None:
    pixels = width * height
    luma_rate = pixels * fps
    for _level, max_ps, max_sr, max_br in HEVC_LEVEL_LIMITS:
        if pixels <= max_ps and luma_rate <= max_sr:
            return max_br
    return None


def _h264_level_cap_kbps(width: int, height: int, fps: float) -> int | None:
    frame_mbs = _mb_count(width, height)
    mb_rate = frame_mbs * fps
    for _level, max_fs, max_mbps, max_br in H264_LEVEL_LIMITS:
        if frame_mbs <= max_fs and mb_rate <= max_mbps:
            return max_br
    return None


def _has_auto_level(spec: EncoderSpec) -> bool:
    """자동 레벨 인자(-level:v auto)를 쓰는 NVENC HEVC/H.264 인코더인지, 자동 레벨 상한 대상"""
    return spec.is_nvenc and spec.family in AUTO_LEVEL_FAMILIES


def resolve_level_cap_kbps(
    encoder: str,
    width: int,
    height: int,
    fps: float,
) -> int | None:
    """인코더가 자동 레벨(-level:v auto)로 걸게 되는 레벨 비트레이트 상한(kbps), 없으면 None

    - 자동은 NVENC가 해상도와 fps에 맞춰 고르는 레벨의 최대 비트레이트이며, 명시 최대 비트레이트
      (-maxrate)가 없을 때 NVENC가 거는 출력 상한과 같음
    - NVENC가 아니거나 자동 레벨 인자를 쓰지 않는 인코더는 레벨 상한이 없으므로 항상 None
    """
    if width <= 0 or height <= 0 or fps <= 0:
        return None
    spec = get_encoder_spec(encoder)
    if spec is None or not _has_auto_level(spec):
        return None
    if spec.family == "hevc":
        return _hevc_level_cap_kbps(width, height, fps)
    return _h264_level_cap_kbps(width, height, fps)



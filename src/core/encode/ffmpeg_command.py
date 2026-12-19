"""인코딩 계획(EncodePlan)을 FFmpeg 인자 목록으로 변환하는 순수 함수 모듈

- 프로세스 실행은 담당하지 않음(encode_process 모듈 책임)
- 출력은 항상 `.part` 임시 파일에 `-f`로 형식을 명시해 쓰며, 기존 파일은 덮어쓰지 않음(-n)
- 화면 표시용 명령줄 문자열과 영상 인자 한 줄 요약도 같은 인자 빌더 결과에서 만듦
"""

from collections.abc import Sequence
from dataclasses import replace

from src.core.color_tags import encoder_color_value
from src.core.encode.encode_plan import (
    ACTION_COPY,
    ACTION_DROP,
    ACTION_ENCODE,
    ACTION_TRANSCODE_AAC,
    ACTION_TRANSCODE_MOV_TEXT,
    CONTAINER_MKV,
    CONTAINER_MP4,
    DecodeMode,
    EncodePlan,
)
from src.core.encode.encode_tag_plan import format_mkv_keywords
from src.core.encode.stream_layout import KIND_ATTACHMENT, KIND_AUDIO, KIND_SUBTITLE, KIND_VIDEO
from src.core.encode_tag import ENCODE_TAG_MODE_OFF
from src.core.encoder_specs import get_encoder_spec
from src.core.quality_target import format_cq_value, to_encoder_quality

FFMPEG_EXECUTABLE_DEFAULT: str = "ffmpeg"
HW_DECODE_SOURCE_CODECS: frozenset[str] = frozenset({"hevc", "av1"})
THREADS_ARG: str = "0"
THREAD_TYPE_ARG: str = "frame"
METADATA_KEY_MP4: str = "video_scripts_encode"
METADATA_KEY_MKV: str = "VIDEO_SCRIPTS_ENCODE"
METADATA_KEY_MKV_KEYWORDS: str = "KEYWORDS"
BUFSIZE_MULTIPLIER: int = 2
# - 진행 값은 stdout으로 기계 판독 형식을 내보내고, 사람이 읽는 통계 줄은 끔
PROGRESS_ARGS: tuple[str, ...] = ("-progress", "pipe:1", "-nostats")
CONTAINER_FORMAT_NAMES: dict[str, str] = {"mp4": "mp4", "mkv": "matroska", "mov": "mov"}
# - HEVC 출력은 mp4/mov에서 hvc1 태그를 써야 재생기가 인식
HEVC_MP4_TAG: str = "hvc1"


def _decode_args(plan: EncodePlan) -> list[str]:
    """입력 디코딩 옵션. 자동 구성은 HEVC와 AV1만 하드웨어 자동 디코딩, CPU 전용은 하드웨어 디코딩을 쓰지 않음"""
    args = ["-threads", THREADS_ARG, "-thread_type", THREAD_TYPE_ARG]
    if plan.decode_mode is DecodeMode.AUTO and plan.source_codec.lower() in HW_DECODE_SOURCE_CODECS:
        args += ["-hwaccel", "auto"]
    return args


def _quality_text(plan: EncodePlan, integer_scale: bool) -> str:
    """계획의 기준 척도 품질값을 인코더 척도로 옮긴 FFmpeg 인자 문자열

    - 판정과 탐색은 기준 인코더(hevc_nvenc) 척도로 하고, 명령줄 생성에서만 인코더 척도로 매핑
    """
    value = to_encoder_quality(
        plan.quality, encoder=plan.encoder, integer_scale=integer_scale
    )
    return str(int(value)) if integer_scale else format_cq_value(value)


def _vopt(flag: str, out_index: int) -> str:
    """영상 옵션 이름에 출력 영상 순번을 붙임

    - 순번이 없으면 커버 복사 스트림에도 적용되어 `-level:v auto` 등에서 인코딩이 실패함
    - 이미 영상 지정자가 있는 이름(`-preset:v`)은 순번만 덧붙임
    """
    return f"{flag}:{out_index}" if ":v" in flag else f"{flag}:v:{out_index}"


def _video_encode_args(plan: EncodePlan, out_index: int) -> list[str]:
    spec = get_encoder_spec(plan.encoder)
    if spec is None or spec.quality_option is None:
        raise ValueError(f"인자 구성이 확정되지 않은 인코더입니다: {plan.encoder}")
    args = ["-c:v:" + str(out_index), plan.encoder]
    base_args = spec.base_args
    args += [_vopt(token, out_index) if token.startswith("-") else token for token in base_args]
    if plan.profile is not None:
        args += [_vopt("-profile:v", out_index), plan.profile]
    args += [_vopt(spec.quality_option, out_index), _quality_text(plan, spec.integer_scale)]
    args += [_vopt("-pix_fmt", out_index), plan.pixel_format]
    filter_chain = ",".join(plan.video_filters)
    if filter_chain:
        args += ["-filter:v:" + str(out_index), filter_chain]
    if plan.maxrate_kbps is not None:
        args += [_vopt("-maxrate", out_index), f"{plan.maxrate_kbps}k"]
        # NVENC는 -rc vbr과 -cq에서 -b:v 0과 -bufsize를 무시하므로 붙이지 않음
        if not spec.is_nvenc:
            args += [
                _vopt("-bufsize", out_index),
                f"{plan.maxrate_kbps * BUFSIZE_MULTIPLIER}k",
            ]
    if spec.family == "hevc" and plan.container != CONTAINER_MKV:
        args += ["-tag:v:" + str(out_index), HEVC_MP4_TAG]
    args += [_vopt("-g", out_index), str(plan.gop_frames)]
    color = plan.color
    for flag, value in (
        ("-color_primaries", color.primaries),
        ("-color_trc", color.transfer),
        ("-colorspace", color.space),
        ("-color_range", color.range),
    ):
        encoder_value = encoder_color_value(flag, value)
        if encoder_value:
            args += [_vopt(flag, out_index), encoder_value]
    return args


IDENTITY_QUALITIES: tuple[float, ...] = (22.0, 30.0)


def video_identity_args(plan: EncodePlan) -> tuple[str, ...]:
    """계획의 실제 영상 인자 정체성. 캐시 키가 인코더 인자 변화를 따라가게 하는 입력

    - 디코딩 인자(`_decode_args`)를 그대로 넣어 원본 코덱과 디코딩 구성 변화를 반영
    - 인코딩 인자는 컨테이너를 MP4로 고정하고 품질값만 `IDENTITY_QUALITIES`의 고정값으로 바꿔 만듦
    - 품질값 자체는 키에서 빼되, 인코더 품질 매핑이나 척도가 바뀌면 고정 품질의 인자도 바뀌어 드러남
    """
    args: list[str] = list(_decode_args(plan))
    for quality in IDENTITY_QUALITIES:
        args += _video_encode_args(replace(plan, container=CONTAINER_MP4, quality=quality), 0)
    return tuple(args)


def _metadata_args(plan: EncodePlan) -> list[str]:
    """원본의 옛 표식을 항상 지우고, MKV는 KEYWORDS와 상세 값을 FFmpeg 인자로 기록

    - MP4와 MOV는 +use_metadata_tags를 쓰지 않으며 키워드와 상세 값을 FFmpeg 끝난 뒤 Xtra에 직접 씀
    """
    args = ["-metadata", f"{METADATA_KEY_MP4}="]
    if plan.container != CONTAINER_MKV:
        return args
    args += ["-metadata", f"{METADATA_KEY_MKV_KEYWORDS}={format_mkv_keywords(plan.tag_keywords)}"]
    if plan.tag_mode != ENCODE_TAG_MODE_OFF and plan.tag_value:
        args += ["-metadata", f"{METADATA_KEY_MKV}={plan.tag_value}"]
    return args


def resolve_ffmpeg_executable(configured_path: str) -> str:
    """설정 경로를 ffmpeg 실행 파일로 쓰고, 비어 있으면 PATH의 기본 이름을 사용"""
    stripped = configured_path.strip()
    return stripped if stripped else FFMPEG_EXECUTABLE_DEFAULT


def build_ffmpeg_args(plan: EncodePlan, ffmpeg_executable: str = FFMPEG_EXECUTABLE_DEFAULT) -> list[str]:
    """계획을 FFmpeg 인자 목록(실행 파일 포함)으로 변환"""
    args: list[str] = [
        ffmpeg_executable,
        "-hide_banner",
        "-nostdin",
        "-n",
        *PROGRESS_ARGS,
        *_decode_args(plan),
    ]
    args += ["-i", plan.source_path]

    counters = {KIND_VIDEO: 0, KIND_AUDIO: 0, KIND_SUBTITLE: 0, KIND_ATTACHMENT: 0}
    stream_args: list[str] = []
    for action in plan.streams:
        if action.action == ACTION_DROP:
            continue
        args += ["-map", f"0:{action.index}"]
        out = counters.get(action.kind, 0)
        if action.kind in counters:
            counters[action.kind] = out + 1
        if action.kind == KIND_VIDEO:
            if action.action == ACTION_ENCODE:
                stream_args += _video_encode_args(plan, out)
            else:
                stream_args += [f"-c:v:{out}", ACTION_COPY]
                if action.attached_pic:
                    stream_args += [f"-disposition:v:{out}", "attached_pic"]
        elif action.kind == KIND_AUDIO:
            codec = "aac" if action.action == ACTION_TRANSCODE_AAC else ACTION_COPY
            stream_args += [f"-c:a:{out}", codec]
        elif action.kind == KIND_SUBTITLE:
            codec = "mov_text" if action.action == ACTION_TRANSCODE_MOV_TEXT else ACTION_COPY
            stream_args += [f"-c:s:{out}", codec]
        elif action.kind == KIND_ATTACHMENT:
            stream_args += [f"-c:t:{out}", ACTION_COPY]
    args += stream_args

    args += ["-map_metadata", "0", "-map_chapters", "0"]
    # - MOV 입력의 타임코드 트랙(데이터 스트림)을 MP4, MOV muxer가 자동으로 되살리지 않도록 끔(스트림 제외 규칙)
    if plan.container != CONTAINER_MKV:
        args += ["-write_tmcd", "0"]
    args += _metadata_args(plan)
    args += ["-fps_mode", "passthrough"]
    args += ["-f", CONTAINER_FORMAT_NAMES[plan.container], plan.part_path]
    return args


def build_sample_ffmpeg_args(
    plan: EncodePlan,
    *,
    start_sec: float,
    duration_sec: float,
    part_path: str,
    quality: float,
    ffmpeg_executable: str = FFMPEG_EXECUTABLE_DEFAULT,
) -> list[str]:
    """주 영상 스트림만 잘라 시험 인코딩하는 FFmpeg 인자 목록. 본 인코딩 빌더를 그대로 재사용"""
    video_streams = tuple(
        action
        for action in plan.streams
        if action.kind == KIND_VIDEO and action.action == ACTION_ENCODE
    )
    sample_plan = replace(
        plan,
        part_path=part_path,
        output_path=part_path,
        container=CONTAINER_MP4,
        quality=quality,
        streams=video_streams,
        tag_mode=ENCODE_TAG_MODE_OFF,
        tag_value="",
        tag_keywords=(),
    )
    args = build_ffmpeg_args(sample_plan, ffmpeg_executable)
    input_idx = args.index("-i")
    # - -ss를 -i 앞에 두어 키프레임 빠른 탐색, -t는 입력 뒤에 두어 구간 길이 제한
    return [
        *args[:input_idx],
        "-ss",
        f"{max(0.0, start_sec):.3f}",
        "-i",
        plan.source_path,
        "-t",
        f"{max(0.1, duration_sec):.3f}",
        *args[input_idx + 2 :],
    ]


# - 공백이나 명령 해석에 쓰이는 문자가 든 인자는 큰따옴표로 감쌈(Windows CreateProcess 인용 규칙)
QUOTE_REQUIRED_CHARS: frozenset[str] = frozenset(' \t&|<>^()%!,;="\'')
QUOTE_CHAR: str = '"'
ESCAPED_QUOTE: str = '\\"'
ARG_SEPARATOR: str = " "
SUMMARY_PART_SEPARATOR: str = " / "
SUMMARY_VIDEO_STREAM_INDEX: int = 0


def _quote_arg(arg: str) -> str:
    r"""인자 하나를 명령줄에 넣을 문자열로 변환

    - 공백이나 `& | < > ^ ( ) % ! , ; = " '` 가 없으면 그대로 씀
    - 있으면 큰따옴표로 감싸고, 내부 큰따옴표는 역슬래시로 이스케이프하며, 닫는 따옴표 앞의 역슬래시는 두 번 씀
    """
    if arg and not any(char in QUOTE_REQUIRED_CHARS for char in arg):
        return arg
    body = arg.replace(QUOTE_CHAR, ESCAPED_QUOTE)
    trailing = len(body) - len(body.rstrip("\\"))
    trailing_backslashes = "\\" * trailing
    return f"{QUOTE_CHAR}{body}{trailing_backslashes}{QUOTE_CHAR}"


def format_command_line(args: Sequence[str]) -> str:
    """인자 목록을 붙여 넣어 실행할 수 있는 한 줄 명령 문자열로 만듦(Windows 인용 규칙)"""
    return ARG_SEPARATOR.join(_quote_arg(arg) for arg in args)


def _arg_value(args: Sequence[str], flag: str) -> str | None:
    """인자 목록에서 지정 옵션 바로 뒤의 값, 옵션이 없으면 None"""
    try:
        return args[args.index(flag) + 1]
    except (ValueError, IndexError):
        return None


def _quality_token(flag: str) -> str:
    """품질 옵션 이름(`-cq:v:0` -> `cq`)만 남김"""
    return flag.lstrip("-").split(":", 1)[0]


def summarize_video_args(plan: EncodePlan) -> str:
    """계획의 실제 FFmpeg 인자에서 영상 핵심 인자만 뽑아 한 줄로 요약

    - 필터(자르기, 축소), 인코더와 품질값, 최대 비트레이트, 키프레임 간격 순으로 붙임
    - `build_ffmpeg_args` 결과에서 읽으므로 실행 명령과 값이 어긋나지 않음
    """
    args = build_ffmpeg_args(plan)
    out = SUMMARY_VIDEO_STREAM_INDEX
    parts: list[str] = []
    filter_chain = _arg_value(args, f"-filter:v:{out}")
    if filter_chain:
        parts.append(filter_chain)
    encoder = _arg_value(args, f"-c:v:{out}")
    spec = get_encoder_spec(plan.encoder)
    if encoder and spec is not None and spec.quality_option is not None:
        quality_flag = _vopt(spec.quality_option, out)
        quality = _arg_value(args, quality_flag)
        if quality:
            parts.append(f"{encoder} {_quality_token(quality_flag)} {quality}")
    maxrate = _arg_value(args, _vopt("-maxrate", out))
    if maxrate:
        parts.append(f"maxrate {maxrate}")
    gop = _arg_value(args, _vopt("-g", out))
    if gop:
        parts.append(f"g {gop}")
    return SUMMARY_PART_SEPARATOR.join(parts)

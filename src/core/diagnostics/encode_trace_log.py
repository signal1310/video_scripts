"""인코딩 추적 줄을 영상 내용으로 가린 채 보관하는 진단 로그 모듈

- 추적 로거의 DEBUG 레코드 중 `extra["encode_trace"]`에 `TraceParts`를 실은 것만 파일로 씀
- 영상은 파일 내용 지문 앞 12자리 토큰으로 바꾸며, 같은 내용은 PC와 이름이 달라도 같은 토큰
- 등록되지 않은 이름은 프로세스마다 새로 만든 무작위 키 HMAC으로 가려 이름이 파일에 닿지 않음
- 허용 목록의 수치, 열거 필드만 남겨 경로, 사유 같은 자유 문구가 파일에 닿지 않게 함
- 문자열은 고정 어휘를 쓰는 열거 필드에서만 허용하고, 이름이나 경로를 담을 수 있는 필드는 수치만 남김
- 파일은 자체 순환 핸들러로 크기를 제한하고, 설정이 꺼져 있으면 핸들러와 파일을 만들지 않음
- 다른 앱과 함께 쓰는 로그와 토큰 상태 파일은 앱 간 잠금을 기한 안에서만 기다려, 멈춘 앱이 화면을 막지 않게 함
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from logging.handlers import RotatingFileHandler

from src.core.diagnostics import encode_trace_locks, encode_trace_tokens
from src.core.diagnostics.encode_trace_tokens import TraceTokenRegistry, fallback_token
from src.core.diagnostics.paths import diagnostics_file

ENCODE_TRACE_LOGGER_NAME: str = "src.service.encode.trace"
ENCODE_TRACE_FILE_NAME: str = "encode_trace.log"
ENCODE_TRACE_HANDLER_NAME: str = "video_scripts_encode_trace"
ENCODE_TRACE_MAX_BYTES: int = 3 * 1024 * 1024
ENCODE_TRACE_BACKUP_COUNT: int = 3
ENCODE_TRACE_FORMAT: str = "%(message)s"
TRACE_PREFIX: str = "[인코딩 추적]"
WALL_CLOCK_FORMAT: str = "%Y-%m-%dT%H:%M:%S"
WALL_CLOCK_OFFSET_FORMAT: str = "%z"
EMPTY_TOKEN: str = "-"
BATCH_FILENAME: str = "-"
SEC_KEY: str = "sec"
MAX_TOKEN_LENGTH: int = 48
# - 계시가 문자열로 넘긴 소요 시간("9.00")을 그대로 남기기 위한 ASCII 십진수 형식
# - \d는 Unicode 십진 숫자도 받으므로 숫자 범위를 [0-9]로 묶음
DECIMAL_RE = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")
# - 수치를 문자열로 받아도 되는 키: sec, pre_sec과 아래 NUMERIC_FIELD_PREFIXES의 키
NUMERIC_STRING_KEYS: frozenset[str] = frozenset({SEC_KEY, "pre_sec"})

# - 파일에 남길 필드만 고른 허용 목록. 경로(path, *_path), 필터 문자열, 사유(reason)는 넣지 않음
#   문자열 값은 아래 ENUM_FIELD_KEYS의 고정 어휘만 남기고, 나머지 필드는 수치나 참/거짓만 남김
ALLOWED_FIELD_KEYS: tuple[str, ...] = (
    "sec",
    "pos",
    "speed",
    "duration_sec",
    "fps",
    "speed_factor",
    "source_bytes",
    "output_bytes",
    "output_size",
    "source_res",
    "crop_size",
    "quality",
    "workers",
    "budget_sec",
    "encoder",
    "codec",
    "pix_fmt",
    "precise_tune",
    "attempt",
    "end",
    "hit",
    "action",
    "check",
    "applied",
    "display_sec",
    "raw_sec",
    "smooth_sec",
    "baseline_quality",
    "maxrate",
    "target_kbps",
    "projected",
    "bytes",
    "fraction",
    "rate",
    "work_rate",
    "busy",
    "scaled_rate",
    "tune_left",
    "pre_sec",
    "saved",
    "runs",
    "items",
    "targets",
    "resume",
    "resumed",
    "vmaf_min",
    "ssim_min",
    "delta_max",
    "early_margin",
    "manual_downscale",
    "designation",
    "candidate_quality",
    "candidate_vmaf",
    "candidate_kbps",
    "original_quality",
    "original_vmaf",
    "original_kbps",
    "pass_no",
    "target_bytes",
    "estimate",
    "estimate_bytes",
    "next_quality",
    "chosen",
    "previous",
    "retry_count",
    "target",
    "expected",
    "margin",
    "ratio",
    "use_downscale",
    "tag_exempt",
    "first_code",
    "progress",
    "streams",
    "purpose",
    "decode",
    "container",
    "source_codec",
    "pixel_format",
    "profile",
    "precise_mode",
    "result_policy",
    "name_conflict",
    "priority",
    "verdict",
    "downscale_decision",
)
# - 단계 누적 시간(sec_<이름>), 상태별 개수(n_<상태>)처럼 이름이 붙는 수치 필드의 접두사
NUMERIC_FIELD_PREFIXES: tuple[str, ...] = ("sec_", "n_")
# - 영상별 속도와 남은 초(v1_rate, v2_remain). 이름 자체(v1)는 아래 ITEM_INDEX_RE
NUMERIC_ITEM_RE = re.compile(r"^v[0-9]+_(?:rate|remain)$")
# - 남은 시간 줄의 영상 순번(v1, v2). 값은 파일 이름이므로 토큰으로 바꿔 남김
ITEM_INDEX_RE = re.compile(r"^v[0-9]+$")
# - 짧은 ASCII 토큰만 허용해 공백, 경로 구분자, 따옴표, 파일 확장자 점, 드라이브 콜론이 든 문구를 버림
PLAIN_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]+$")
# - 문자열 값을 받아도 되는 필드. 호출부가 코드 상수나 고정 어휘만 넣는 필드이며,
#   이름, 경로, 사유를 담을 수 있는 키는 여기에 넣지 않음
ENUM_FIELD_KEYS: frozenset[str] = frozenset(
    {
        "encoder",
        "codec",
        "pix_fmt",
        "end",
        "action",
        "check",
        "source_res",
        "crop_size",
        "output_size",
        "purpose",
        "decode",
        "container",
        "source_codec",
        "pixel_format",
        "profile",
        "precise_mode",
        "result_policy",
        "name_conflict",
        "priority",
        "verdict",
        "downscale_decision",
    }
)

logger = logging.getLogger("src.diagnostics")


@dataclass(frozen=True)
class TraceParts:
    """추적 한 줄을 토큰으로 바꿔 다시 조립할 때 쓰는 조각"""

    batch_id: int
    filename: str
    stage: str
    event: str
    fields: tuple[tuple[str, object], ...]


@dataclass
class EncodeTraceSession:
    """설치한 추적 보존 핸들러와 정리 때 되돌릴 로거 상태"""

    path: str
    handler: RotatingFileHandler | None
    directory: str | None = None
    previous_level: int | None = None
    previous_propagate: bool | None = None
    token_state_path: str | None = None


# - 설치한 핸들러와 최초 설치 전 상태: 세션을 잃어버려도 다음 설치가 새로 붙이고,
#   정리 때는 이미 올려 둔 값이 아니라 최초 값으로 되돌리도록 모듈에서 한 번만 기억함
_installed_handler: RotatingFileHandler | None = None
_saved_level: int | None = None
_saved_propagate: bool | None = None


def trace_path(directory: str | None = None) -> str:
    """추적 보존 로그 파일 경로 반환"""
    return diagnostics_file(ENCODE_TRACE_FILE_NAME, directory)


def trace_log_installed() -> bool:
    """추적 보존 핸들러가 지금 추적 로거에 붙어 있는지 여부"""
    target = logging.getLogger(ENCODE_TRACE_LOGGER_NAME)
    return any(handler.get_name() == ENCODE_TRACE_HANDLER_NAME for handler in target.handlers)


def _field_allowed(key: str) -> bool:
    """허용 목록이나 이름 붙는 수치 패턴에 맞는 필드 이름인지 여부"""
    if key in ALLOWED_FIELD_KEYS:
        return True
    if key.startswith(NUMERIC_FIELD_PREFIXES):
        return True
    if NUMERIC_ITEM_RE.fullmatch(key) is not None:
        return True
    return ITEM_INDEX_RE.fullmatch(key) is not None


def _format_value(key: str, value: object) -> str | None:
    """필드 값을 한 토큰으로 만듦. 자유 문구나 허용하지 않는 형식이면 None

    - 문자열은 고정 어휘 필드에서만 받아 경로나 이름이 문자열로 새지 않게 함
    - 수치, 참/거짓, 빈 값은 필드 종류와 관계없이 남김
    """
    if value is None:
        return EMPTY_TOKEN
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return f"{value:.2f}" if key == SEC_KEY else f"{value:.3f}"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        if key in NUMERIC_STRING_KEYS or key.startswith(NUMERIC_FIELD_PREFIXES):
            return text if DECIMAL_RE.fullmatch(text) is not None else None
        if key not in ENUM_FIELD_KEYS:
            return None
        if not text or len(text) > MAX_TOKEN_LENGTH or PLAIN_TOKEN_RE.fullmatch(text) is None:
            return None
        return text
    return None


def _format_identity_value(
    value: object, tokens: TraceTokenRegistry, batch_id: int
) -> str | None:
    """영상 순번(v1 등)의 논리 파일 이름 값을 v=와 같은 토큰으로 바꿈. 문자열이 아니면 버림"""
    if value is None:
        return EMPTY_TOKEN
    if not isinstance(value, str) or not value:
        return None
    if value == BATCH_FILENAME:
        return EMPTY_TOKEN
    registered = tokens.token_of(batch_id, value)
    return registered if registered is not None else fallback_token(value)


def wall_clock(created: float | None) -> str:
    """레코드 생성 시각(에폭 초)을 지역 벽시계와 숫자 UTC 오프셋 문자열로 바꿈. 없으면 지금 시각"""
    moment = datetime.fromtimestamp(time.time() if created is None else created).astimezone()
    offset = moment.strftime(WALL_CLOCK_OFFSET_FORMAT)
    return f"{moment.strftime(WALL_CLOCK_FORMAT)}{offset[:3]}:{offset[3:]}"


def format_trace_parts(
    parts: TraceParts,
    tokens: TraceTokenRegistry,
    relative_sec: float | None = None,
    created: float | None = None,
) -> str:
    """TraceParts를 내용 토큰과 허용 필드만 담은 추적 한 줄로 만듦

    - relative_sec를 주면 프로세스 시작 뒤 흐른 초를 t=로 적어 시간 순서를 다시 만들 수 있게 함
    - at=에는 레코드의 지역 벽시계 시각과 UTC 오프셋을 적어 지역을 드러내지 않고 실행 시각을 알 수 있게 함
    """
    # - 배치 단위 줄의 파일 이름 자리("-")는 이름이 아니므로 토큰으로 바꾸지 않고 그대로 남김
    token = EMPTY_TOKEN
    if parts.filename != BATCH_FILENAME:
        registered = tokens.token_of(parts.batch_id, parts.filename)
        token = registered if registered is not None else fallback_token(parts.filename)
    segments = [TRACE_PREFIX, f"b={parts.batch_id}"]
    if relative_sec is not None:
        segments.append(f"t={relative_sec:.3f}")
    segments.append(f"at={wall_clock(created)}")
    segments.extend(
        [
            f'v="{token}"',
            f"stage={parts.stage}",
            f"ev={parts.event}",
        ]
    )
    for key, value in parts.fields:
        if ITEM_INDEX_RE.fullmatch(key) is not None:
            rendered = _format_identity_value(value, tokens, parts.batch_id)
        elif _field_allowed(key):
            rendered = _format_value(key, value)
        else:
            rendered = None
        if rendered is None:
            continue
        segments.append(f"{key}={rendered}")
    return " ".join(segments)


class EncodeTraceFilter(logging.Filter):
    """`extra["encode_trace"]`에 TraceParts를 실은 레코드만 통과시키는 필터"""

    def filter(self, record: logging.LogRecord) -> bool:
        """TraceParts가 있는 레코드만 참"""
        return isinstance(getattr(record, "encode_trace", None), TraceParts)


class EncodeTraceFormatter(logging.Formatter):
    """TraceParts를 내용 토큰으로 바꾼 한 줄로 렌더링하는 포맷터"""

    def __init__(self, tokens: TraceTokenRegistry | None = None) -> None:
        super().__init__(ENCODE_TRACE_FORMAT)
        self._tokens = tokens if tokens is not None else encode_trace_tokens.TRACE_TOKENS

    def format(self, record: logging.LogRecord) -> str:
        """레코드의 TraceParts를 조립. 조립에 실패하면 조용히 빈 줄"""
        parts = getattr(record, "encode_trace", None)
        if not isinstance(parts, TraceParts):
            return ""
        try:
            return format_trace_parts(
                parts, self._tokens, record.relativeCreated / 1000.0, record.created
            )
        except (TypeError, ValueError):
            return ""


class EncodeTraceFileHandler(RotatingFileHandler):
    """여러 앱 인스턴스가 같은 추적 로그에 줄을 섞지 않게 직렬화하는 순환 파일 핸들러

    - 잠금 안에서 한 레코드를 순환 확인부터 기록, 닫기까지 마쳐 부분 줄이 섞이지 않게 함
    - 쓰기나 열기가 실패하면 다음 기록부터 시도하지 않고 조용히 버려 stderr를 더럽히지 않음
    """

    def __init__(self, filename: str, *, maxBytes: int, backupCount: int) -> None:
        super().__init__(
            filename,
            maxBytes=maxBytes,
            backupCount=backupCount,
            encoding="utf-8",
            delay=True,
        )
        self._write_failed: bool = False
        # - 이 시각(monotonic)까지는 잠금을 기다리지 않고 줄을 버림
        self._lock_retry_after: float = 0.0

    def emit(self, record: logging.LogRecord) -> None:
        """잠금 안에서 한 줄을 포맷하고 순환을 확인한 뒤 완전히 쓴다. 어떤 실패든 기록을 멈춤

        - 잠금을 기한 안에 못 얻으면 그 줄만 버리고 잠시 기다리지 않아, 멈춘 다른 앱 때문에 호출한 화면이 막히지 않음
        """
        if self._write_failed or time.monotonic() < self._lock_retry_after:
            return
        try:
            message = self.format(record)
            with encode_trace_locks.trace_log_lock(self.baseFilename):
                stream = self.stream
                if stream is None:
                    stream = self._open()
                    self.stream = stream
                if self.shouldRollover(record):
                    self.doRollover()
                    # - delay=True라 순환 뒤 스트림이 닫힌 채이므로 새 파일을 다시 엶
                    stream = self._open()
                    self.stream = stream
                stream.write(message + self.terminator)
                stream.flush()
                self._close_stream_quietly()
        except encode_trace_locks.TraceLockTimeoutError:
            self._lock_retry_after = time.monotonic() + encode_trace_locks.TRACE_LOCK_BACKOFF_SEC
        except Exception:
            self._write_failed = True
            self._close_stream_quietly()

    def _close_stream_quietly(self) -> None:
        """열린 스트림을 닫고 참조를 비움. 닫기 실패는 무시"""
        stream = self.stream
        self.stream = None
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.close()


def _create_handler(path: str, tokens: TraceTokenRegistry | None = None) -> EncodeTraceFileHandler | None:
    """추적 보존 순환 파일 핸들러 생성. 만들지 못하면 None

    - delay=True로 첫 기록 전에는 파일을 만들지 않아 설정만 켠 상태에서 빈 로그가 생기지 않게 함
    """
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        handler = EncodeTraceFileHandler(
            path,
            maxBytes=ENCODE_TRACE_MAX_BYTES,
            backupCount=ENCODE_TRACE_BACKUP_COUNT,
        )
    except OSError:
        logger.warning("인코딩 추적 보존 파일을 준비하지 못했습니다", exc_info=True)
        return None
    handler.set_name(ENCODE_TRACE_HANDLER_NAME)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(EncodeTraceFormatter(tokens))
    handler.addFilter(EncodeTraceFilter())
    return handler


def install_encode_trace_log(
    directory: str | None = None, *, developer_mode: bool = False
) -> EncodeTraceSession:
    """추적 로거에 토큰화 순환 핸들러를 붙이고 세션 반환

    - 개발자 모드가 꺼져 있으면 이 로거의 전파를 막아 원본 파일 이름이 든 DEBUG 줄이
      루트 핸들러(app.log, 콘솔, 브레드크럼)로 새지 않게 함
    - 최초 설치 전 레벨과 전파 값을 기억해 정리할 때 그대로 되돌림
    - 핸들러는 첫 기록 때 만들어, 설정만 켠 상태에서 빈 파일을 만들지 않음
    - 파일을 만들지 못해도 세션만 돌려주고 앱 시작을 막지 않음
    """
    global _installed_handler, _saved_level, _saved_propagate
    path = trace_path(directory)
    target = logging.getLogger(ENCODE_TRACE_LOGGER_NAME)
    if _installed_handler is not None:
        return EncodeTraceSession(path=path, handler=None, directory=directory)
    created = _create_handler(path)
    if created is None:
        return EncodeTraceSession(path=path, handler=None, directory=directory)
    # - 토큰 상태를 먼저 읽어 실패하면 로거 상태를 건드리기 전에 설치를 물림
    token_state_path = diagnostics_file(encode_trace_tokens.ENCODE_TRACE_TOKEN_STATE_NAME, directory)
    try:
        encode_trace_tokens.TRACE_TOKENS.configure_state(token_state_path)
    except (OSError, ValueError, TypeError):
        logger.warning("인코딩 추적 토큰 상태를 준비하지 못했습니다", exc_info=True)
        encode_trace_tokens.TRACE_TOKENS.configure_state(None)
        created.close()
        return EncodeTraceSession(path=path, handler=None, directory=directory)
    if _saved_level is None:
        _saved_level = target.level
    if _saved_propagate is None:
        _saved_propagate = target.propagate
    target.setLevel(logging.DEBUG)
    if not developer_mode:
        target.propagate = False
    target.addHandler(created)
    _installed_handler = created
    return EncodeTraceSession(
        path=path,
        handler=created,
        directory=directory,
        previous_level=_saved_level,
        previous_propagate=_saved_propagate,
        token_state_path=token_state_path,
    )


def remove_encode_trace_log(session: EncodeTraceSession | None) -> None:
    """추적 보존 핸들러를 떼고 로거 레벨과 전파 값을 되돌림. 중복 호출 안전"""
    global _installed_handler, _saved_level, _saved_propagate
    if session is None:
        return
    target = logging.getLogger(ENCODE_TRACE_LOGGER_NAME)
    if session.handler is not None:
        target.removeHandler(session.handler)
        session.handler.close()
        if _installed_handler is session.handler:
            _installed_handler = None
        session.handler = None
    if session.previous_level is not None:
        target.setLevel(session.previous_level)
        if _saved_level == session.previous_level:
            _saved_level = None
        session.previous_level = None
    if session.previous_propagate is not None:
        target.propagate = session.previous_propagate
        if _saved_propagate == session.previous_propagate:
            _saved_propagate = None
        session.previous_propagate = None
    if session.token_state_path is not None:
        encode_trace_tokens.TRACE_TOKENS.configure_state(None)
        session.token_state_path = None

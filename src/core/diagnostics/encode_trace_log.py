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
import hashlib
import hmac
import importlib
import json
import logging
import os
import re
import secrets
import sys
import tempfile
import threading
import time
from collections.abc import Generator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import RotatingFileHandler

from src.core.diagnostics.paths import diagnostics_file

ENCODE_TRACE_LOGGER_NAME: str = "src.service.encode.trace"
ENCODE_TRACE_FILE_NAME: str = "encode_trace.log"
ENCODE_TRACE_TOKEN_STATE_NAME: str = "encode_trace_tokens.json"
ENCODE_TRACE_HANDLER_NAME: str = "video_scripts_encode_trace"
ENCODE_TRACE_MAX_BYTES: int = 3 * 1024 * 1024
ENCODE_TRACE_BACKUP_COUNT: int = 3
ENCODE_TRACE_FORMAT: str = "%(message)s"
TRACE_PREFIX: str = "[인코딩 추적]"
TOKEN_PREFIX: str = "f-"
# - 32비트(8자리)는 영상 1만 개에서 1% 정도 충돌하므로 48비트로 넓혀 다른 영상이 섞이지 않게 함
TOKEN_HEX_LEN: int = 12
WALL_CLOCK_FORMAT: str = "%Y-%m-%dT%H:%M:%S"
WALL_CLOCK_OFFSET_FORMAT: str = "%z"
EMPTY_TOKEN: str = "-"
BATCH_FILENAME: str = "-"
SEC_KEY: str = "sec"
MAX_TOKEN_LENGTH: int = 48
# - 토큰 상태 파일의 항목 형식: 이름 해시(SHA-256 16진수), 내용 토큰과 중복 접미사, SQLite 정수 범위의 배치 번호
STATE_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
STATE_TOKEN_RE = re.compile(rf"^{TOKEN_PREFIX}[0-9a-f]{{{TOKEN_HEX_LEN}}}(?:-[0-9]{{1,6}})?$")
MAX_STATE_BATCH_ID: int = 2**63 - 1
# - 다른 앱이 잠금을 쥔 채 멈춰도 이 앱의 화면 스레드가 오래 막히지 않게 하는 대기 상한과, 실패 뒤 다시 시도를 미루는 시간
TRACE_LOCK_TIMEOUT_SEC: float = 1.0
TRACE_LOCK_BACKOFF_SEC: float = 30.0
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


def _name_digest(logical_name: str) -> str:
    """논리 파일 이름을 이름이 드러나지 않는 고정 길이 16진수로 바꿈"""
    return hashlib.sha256(logical_name.encode("utf-8")).hexdigest()


def _token_base(token: str) -> str:
    """토큰에서 중복 접미사를 뺀 내용 토큰 부분"""
    return token[: len(TOKEN_PREFIX) + TOKEN_HEX_LEN]


def _suffix_count(token: str) -> int:
    """토큰의 중복 접미사 수(-2는 2). 접미사가 없으면 1"""
    suffix = token[len(TOKEN_PREFIX) + TOKEN_HEX_LEN + 1 :]
    return int(suffix) if suffix.isdigit() else 1


def _file_signature(path: str) -> tuple[int, int, int] | None:
    """파일이 바뀌었는지 가리는 (수정 시각, 크기, 파일 번호). 파일이 없거나 읽지 못하면 None"""
    try:
        status = os.stat(path)
    except OSError:
        return None
    return (status.st_mtime_ns, status.st_size, status.st_ino)


@dataclass
class TraceTokenRegistry:
    """논리 파일 이름별 내용 지문 토큰 등록부

    - 같은 배치 안에서 같은 내용은 등록 순서대로 접미사(-2, -3)를 붙여 다른 토큰이 되게 함
    - 배치가 다르면 같은 내용이 같은 토큰이 되어 실행을 건너도 대조할 수 있음
    - 상태 파일을 주면 이름 대신 해시를 열쇠로 토큰 배정을 보존해 다시 시작해도 같은 파일이 같은 토큰을 씀
    """

    state_path: str | None = None
    _tokens: dict[tuple[int, str], str] = field(default_factory=dict, repr=False)
    _counts: dict[tuple[int, str], int] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _persist_failed: bool = field(default=False, repr=False)
    # - 마지막으로 읽거나 쓴 상태 파일의 (수정 시각, 크기, 파일 번호). 같으면 다시 읽지 않음
    _state_signature: tuple[int, int, int] | None = field(default=None, repr=False)
    # - 이 시각(monotonic)까지는 상태 파일 잠금을 다시 시도하지 않음
    _state_retry_after: float = field(default=0.0, repr=False)

    def __post_init__(self) -> None:
        """상태 파일 경로를 준 채 만들면 기존 배정을 읽어 들임"""
        if self.state_path is not None:
            with self._lock, self._state_guard_locked():
                pass

    def configure_state(self, state_path: str | None) -> None:
        """토큰 배정 상태 파일 경로를 바꾸고 기존 파일이 있으면 읽어 들임"""
        with self._lock:
            if state_path == self.state_path:
                return
            self.state_path = state_path
            self._persist_failed = False
            self._state_signature = None
            self._state_retry_after = 0.0
            if state_path is not None:
                with self._state_guard_locked():
                    pass

    def register(
        self,
        batch_id: int,
        logical_name: str,
        fingerprint: str,
        preferred: str | None = None,
    ) -> str:
        """논리 파일 이름에 내용 지문 토큰을 등록하고 그 토큰을 돌려줌. 이미 등록했으면 같은 토큰

        - preferred가 이 내용의 토큰 형식이고 같은 배치의 다른 영상이 쓰고 있지 않으면 그 토큰을 그대로 되살림
        - 상태 파일이 있으면 잠금 안에서 다른 앱의 배정을 먼저 합친 뒤 배정하고 저장해 서로의 토큰을 잃지 않음
        """
        key = (batch_id, _name_digest(logical_name))
        with self._lock:
            existing = self._tokens.get(key)
            if existing is not None:
                return existing
            with self._state_guard_locked() as persisted:
                existing = self._tokens.get(key)
                if existing is not None:
                    return existing
                token = self._assign_locked(batch_id, key, fingerprint, preferred)
                if persisted:
                    self._save_locked()
                return token

    def token_of(self, batch_id: int, logical_name: str) -> str | None:
        """등록된 토큰. 등록한 적이 없으면 None

        - 사전 한 번 조회라 잠금 없이 읽어, 다른 스레드가 상태 파일을 기다리는 동안 추적 줄 조립이 멈추지 않게 함
        """
        return self._tokens.get((batch_id, _name_digest(logical_name)))

    def release_except(self, batch_id: int) -> None:
        """지정한 배치를 제외한 모든 등록을 이 프로세스 기억에서 지움

        - 새 배치를 시작할 때 불러, 끝난 배치의 토큰이 프로세스 수명 내내 쌓이지 않게 함
        - 같은 배치의 토큰과 중복 접미사는 그대로 두어 진행 중인 줄이 같은 토큰을 씀
        - 상태 파일에서는 더 오래된 배치만 지워 다른 앱이 진행 중일 수 있는 더 새 배치의 배정은 남김
        - 지운 배치의 교체 대기 줄은 호출자가 기억한 토큰으로 `register`에서 같은 토큰을 되살림
        """
        with self._lock, self._state_guard_locked() as persisted:
            stale_tokens = [key for key in self._tokens if key[0] != batch_id]
            kept_on_disk = {key: self._tokens[key] for key in stale_tokens if key[0] > batch_id}
            for key in stale_tokens:
                del self._tokens[key]
            stale_counts = [key for key in self._counts if key[0] != batch_id]
            for key in stale_counts:
                del self._counts[key]
            if stale_tokens and persisted:
                self._save_locked(kept_on_disk)
                # - 파일에만 남긴 더 새 배치의 배정을 다음 작업이 다시 합치도록 기억한 파일 상태를 비움
                self._state_signature = None

    @contextlib.contextmanager
    def _state_guard_locked(self) -> Generator[bool, None, None]:
        """상태 파일의 앱 간 잠금을 잡고 파일의 배정을 합친 뒤 참을 내줌. 잠금을 못 잡으면 거짓

        - 거짓이면 이 프로세스 기억만 쓰고 파일은 읽거나 쓰지 않으며, 잠시 다시 시도하지 않아 화면이 멈추지 않게 함
        """
        path = self.state_path
        if path is None or time.monotonic() < self._state_retry_after:
            yield False
            return
        with contextlib.ExitStack() as stack:
            try:
                stack.enter_context(_state_file_lock(path))
            except (TraceLockTimeoutError, OSError):
                self._state_retry_after = time.monotonic() + TRACE_LOCK_BACKOFF_SEC
                yield False
                return
            self._merge_state_locked(path)
            yield True

    def _assign_locked(
        self, batch_id: int, key: tuple[int, str], fingerprint: str, preferred: str | None
    ) -> str:
        """내용별 접미사를 정해 토큰을 배정하고 기억에 넣음"""
        base = f"{TOKEN_PREFIX}{fingerprint[:TOKEN_HEX_LEN]}"
        content_key = (batch_id, base)
        if preferred is not None and self._preferred_usable_locked(batch_id, base, preferred):
            token = preferred
            self._counts[content_key] = max(self._counts.get(content_key, 0), _suffix_count(token))
        else:
            count = self._counts.get(content_key, 0) + 1
            self._counts[content_key] = count
            token = base if count == 1 else f"{base}-{count}"
        self._tokens[key] = token
        return token

    def _preferred_usable_locked(self, batch_id: int, base: str, preferred: str) -> bool:
        """되살리려는 토큰이 이 내용의 형식이고 같은 배치의 다른 영상이 쓰고 있지 않은지"""
        if STATE_TOKEN_RE.fullmatch(preferred) is None or not preferred.startswith(base):
            return False
        if _token_base(preferred) != base:
            return False
        return not any(
            owner_batch == batch_id and token == preferred
            for (owner_batch, _digest), token in self._tokens.items()
        )

    def _merge_state_locked(self, path: str) -> None:
        """상태 파일의 이름 해시별 토큰을 기억에 합치고 접미사 수를 다시 셈

        - 마지막으로 읽거나 쓴 뒤 파일이 바뀌지 않았으면 다시 읽지 않음
        - 같은 배치에서 이미 다른 영상이 쓰는 토큰이나 형식에 맞지 않는 항목은 버림
        """
        signature = _file_signature(path)
        if signature is None or signature == self._state_signature:
            return
        entries = self._read_state_entries_locked(path)
        if entries is None:
            return
        self._state_signature = signature
        taken = {(batch, token) for (batch, _digest), token in self._tokens.items()}
        for batch, digest, token in entries:
            if (batch, digest) in self._tokens or (batch, token) in taken:
                continue
            self._tokens[(batch, digest)] = token
            taken.add((batch, token))
        self._recount_locked()

    def _read_state_entries_locked(self, path: str) -> list[tuple[int, str, str]] | None:
        """상태 파일에서 형식에 맞는 항목만 읽음. 읽지 못하면 None

        - 해석하거나 문자로 바꾸지 못한 파일은 지우지 않고 손상 이름으로 옮겨 보존한 뒤 새로 시작함
        """
        try:
            with open(path, "rb") as handle:
                raw = handle.read()
        except OSError:
            return None
        try:
            payload: object = json.loads(raw.decode("utf-8"))
        except (ValueError, TypeError, RecursionError):
            self._preserve_corrupt_locked(path)
            return None
        if not isinstance(payload, dict):
            self._preserve_corrupt_locked(path)
            return None
        raw_entries = payload.get("tokens")
        if not isinstance(raw_entries, list):
            self._preserve_corrupt_locked(path)
            return None
        entries: list[tuple[int, str, str]] = []
        for entry in raw_entries:
            if not isinstance(entry, list) or len(entry) != 3:
                continue
            batch, digest, token = entry
            if (
                isinstance(batch, bool)
                or not isinstance(batch, int)
                or not 0 <= batch <= MAX_STATE_BATCH_ID
                or not isinstance(digest, str)
                or not isinstance(token, str)
                or STATE_DIGEST_RE.fullmatch(digest) is None
                or STATE_TOKEN_RE.fullmatch(token) is None
            ):
                continue
            entries.append((batch, digest, token))
        return entries

    def _preserve_corrupt_locked(self, path: str) -> None:
        """해석하지 못한 상태 파일을 손상 이름으로 옮겨 보존"""
        corrupted = f"{path}.corrupt-{time.time_ns()}"
        with contextlib.suppress(OSError):
            os.replace(path, corrupted)

    def _recount_locked(self) -> None:
        """등록된 토큰에서 내용별 중복 접미사 수를 다시 셈"""
        counts: dict[tuple[int, str], int] = {}
        for (batch_id, _digest), token in self._tokens.items():
            key = (batch_id, _token_base(token))
            count = _suffix_count(token)
            if count > counts.get(key, 0):
                counts[key] = count
        self._counts = counts

    def _save_locked(self, extra: Mapping[tuple[int, str], str] | None = None) -> None:
        """상태 파일에 이름 해시별 토큰을 원자적으로 저장. 실패해도 등록은 계속함

        - extra는 이 프로세스 기억에는 없지만 파일에 남겨 둘 항목(다른 앱이 쓰는 더 새 배치)
        """
        path = self.state_path
        if path is None:
            return
        merged = {**(extra or {}), **self._tokens}
        entries: list[list[object]] = [
            [batch_id, digest, token] for (batch_id, digest), token in sorted(merged.items())
        ]
        payload = {"version": 1, "tokens": entries}
        parent = os.path.dirname(path) or "."
        tmp_path: str | None = None
        try:
            os.makedirs(parent, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                dir=parent, prefix=".encode_trace_tokens_", suffix=".part"
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
            os.replace(tmp_path, path)
            self._state_signature = _file_signature(path)
            self._persist_failed = False
        except OSError:
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    os.remove(tmp_path)
            if not self._persist_failed:
                self._persist_failed = True
                logger.warning("추적 토큰 상태 파일을 저장하지 못했습니다", exc_info=True)


# - 설치한 핸들러와 최초 설치 전 상태: 세션을 잃어버려도 다음 설치가 새로 붙이고,
#   정리 때는 이미 올려 둔 값이 아니라 최초 값으로 되돌리도록 모듈에서 한 번만 기억함
_installed_handler: RotatingFileHandler | None = None
_saved_level: int | None = None
_saved_propagate: bool | None = None
# - 모든 추적 줄이 같은 등록부를 보도록 프로세스에 하나만 둠
TRACE_TOKENS: TraceTokenRegistry = TraceTokenRegistry()
# - 등록되지 않은 이름을 가리는 데 쓰는 프로세스 공용 무작위 키. 디스크에 저장하지 않음
_FALLBACK_KEY: bytes = secrets.token_bytes(32)


def trace_path(directory: str | None = None) -> str:
    """추적 보존 로그 파일 경로 반환"""
    return diagnostics_file(ENCODE_TRACE_FILE_NAME, directory)


def register_trace_token(
    batch_id: int, logical_name: str, fingerprint: str, preferred: str | None = None
) -> str:
    """프로세스 공용 등록부에 내용 지문 토큰을 등록. preferred가 쓸 수 있으면 그 토큰을 되살림"""
    return TRACE_TOKENS.register(batch_id, logical_name, fingerprint, preferred)


def trace_token_of(batch_id: int, logical_name: str) -> str | None:
    """프로세스 공용 등록부에 등록된 토큰. 없으면 None"""
    return TRACE_TOKENS.token_of(batch_id, logical_name)


def release_trace_tokens_except(batch_id: int) -> None:
    """프로세스 공용 등록부에서 지정한 배치를 제외한 지난 배치의 토큰을 해제"""
    TRACE_TOKENS.release_except(batch_id)


def trace_log_installed() -> bool:
    """추적 보존 핸들러가 지금 추적 로거에 붙어 있는지 여부"""
    target = logging.getLogger(ENCODE_TRACE_LOGGER_NAME)
    return any(handler.get_name() == ENCODE_TRACE_HANDLER_NAME for handler in target.handlers)


def fallback_token(filename: str) -> str:
    """등록되지 않은 이름을 프로세스 공용 무작위 키 HMAC 앞 12자리로 가림. 이름을 담지 않음"""
    digest = hmac.new(_FALLBACK_KEY, filename.encode("utf-8", "replace"), hashlib.sha256).hexdigest()
    return f"{TOKEN_PREFIX}{digest[:TOKEN_HEX_LEN]}"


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
        self._tokens = tokens if tokens is not None else TRACE_TOKENS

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


_IS_WINDOWS: bool = sys.platform == "win32"


class TraceLockTimeoutError(TimeoutError):
    """추적 로그나 토큰 상태 파일의 앱 간 잠금을 기한 안에 얻지 못했음"""


# - 같은 프로세스 안의 핸들러 인스턴스끼리 파일 잠금 앞에서 한 번에 하나만 들어가게 함
_TRACE_WRITE_LOCK: threading.Lock = threading.Lock()
# - 토큰 상태 파일 잠금의 프로세스 안 짝. 추적 줄 쓰기 잠금과 겹쳐 쥐지 않으므로 순서 문제가 없음
_STATE_WRITE_LOCK: threading.Lock = threading.Lock()
_WAIT_OBJECT_0: int = 0
_WAIT_ABANDONED: int = 0x80
_WAIT_TIMEOUT: int = 0x102
_MS_PER_SEC: int = 1000
_LOG_LOCK_STEM: str = "encode_trace"
_STATE_LOCK_STEM: str = "encode_trace_tokens"
# - POSIX 잠금을 기다리는 동안 다시 시도하는 간격
_POSIX_LOCK_POLL_SEC: float = 0.01


def _trace_lock_digest(path: str) -> str:
    """추적 로그 경로를 정규화한 절대 경로의 해시 앞부분"""
    normalized = os.path.normcase(os.path.abspath(path))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


def _acquire_windows_mutex(name: str, timeout_sec: float) -> int:
    """다른 앱 인스턴스와 공유하는 이름 있는 뮤텍스 잠금 획득. 시간 안에 못 얻으면 TraceLockTimeoutError"""
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel32.ReleaseMutex.restype = ctypes.c_int
        kernel32.ReleaseMutex.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    except (AttributeError, TypeError) as error:
        raise OSError("Win32 잠금 함수를 준비하지 못했습니다") from error
    handle = kernel32.CreateMutexW(None, 0, name)
    if not handle:
        raise OSError(ctypes.get_last_error(), "추적 로그 잠금을 만들지 못했습니다")
    result = kernel32.WaitForSingleObject(handle, int(max(timeout_sec, 0.0) * _MS_PER_SEC))
    if result not in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
        code = ctypes.get_last_error()
        kernel32.CloseHandle(handle)
        if result == _WAIT_TIMEOUT:
            raise TraceLockTimeoutError("추적 로그 잠금을 기다리는 시간이 지났습니다")
        raise OSError(code, "추적 로그 잠금을 기다리지 못했습니다")
    return int(handle)


def _release_windows_mutex(handle: int) -> None:
    """이름 있는 뮤텍스 잠금 해제와 핸들 정리"""
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.ReleaseMutex.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    try:
        kernel32.ReleaseMutex(handle)
    finally:
        kernel32.CloseHandle(handle)


def _acquire_posix_lock(descriptor: int, deadline: float) -> None:
    """잠금 파일의 배타 잠금을 기한까지 다시 시도하며 얻음. 못 얻으면 TraceLockTimeoutError"""
    fcntl_module = importlib.import_module("fcntl")
    while True:
        try:
            fcntl_module.flock(descriptor, fcntl_module.LOCK_EX | fcntl_module.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise TraceLockTimeoutError("추적 로그 잠금을 기다리는 시간이 지났습니다") from None
            time.sleep(_POSIX_LOCK_POLL_SEC)


@contextlib.contextmanager
def _cross_process_lock(
    path: str, stem: str, local_lock: threading.Lock, timeout_sec: float
) -> Generator[None, None, None]:
    """경로마다 스레드와 앱 인스턴스를 한 번에 하나씩 들이는 잠금. 기한 안에 못 얻으면 TraceLockTimeoutError

    - Windows는 경로 해시로 이름 붙인 뮤텍스, 그 밖은 임시 폴더 잠금 파일의 배타 잠금
    - 다른 앱이 잠금을 쥔 채 멈춰도 무한정 기다리지 않아 호출한 화면 스레드가 막히지 않음
    """
    deadline = time.monotonic() + timeout_sec
    digest = _trace_lock_digest(path)
    if not local_lock.acquire(timeout=max(timeout_sec, 0.0)):
        raise TraceLockTimeoutError("추적 로그 잠금을 기다리는 시간이 지났습니다")
    try:
        remaining = max(deadline - time.monotonic(), 0.0)
        if _IS_WINDOWS:
            handle = _acquire_windows_mutex(f"Local\\video_scripts_{stem}_{digest}", remaining)
            try:
                yield
            finally:
                _release_windows_mutex(handle)
            return
        lock_path = os.path.join(tempfile.gettempdir(), f"video_scripts_{stem}_{digest}.lock")
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            _acquire_posix_lock(descriptor, deadline)
            try:
                yield
            finally:
                fcntl_module = importlib.import_module("fcntl")
                fcntl_module.flock(descriptor, fcntl_module.LOCK_UN)
        finally:
            os.close(descriptor)
    finally:
        local_lock.release()


def _trace_log_lock(
    path: str, timeout_sec: float | None = None
) -> contextlib.AbstractContextManager[None]:
    """같은 추적 로그에 쓰는 스레드와 앱 인스턴스를 한 레코드씩 직렬화하는 잠금"""
    wait = TRACE_LOCK_TIMEOUT_SEC if timeout_sec is None else timeout_sec
    return _cross_process_lock(path, _LOG_LOCK_STEM, _TRACE_WRITE_LOCK, wait)


def _state_file_lock(
    path: str, timeout_sec: float | None = None
) -> contextlib.AbstractContextManager[None]:
    """같은 토큰 상태 파일을 읽고 합치고 쓰는 스레드와 앱 인스턴스를 한 번에 하나씩 들이는 잠금"""
    wait = TRACE_LOCK_TIMEOUT_SEC if timeout_sec is None else timeout_sec
    return _cross_process_lock(path, _STATE_LOCK_STEM, _STATE_WRITE_LOCK, wait)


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
            with _trace_log_lock(self.baseFilename):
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
        except TraceLockTimeoutError:
            self._lock_retry_after = time.monotonic() + TRACE_LOCK_BACKOFF_SEC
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
    token_state_path = diagnostics_file(ENCODE_TRACE_TOKEN_STATE_NAME, directory)
    try:
        TRACE_TOKENS.configure_state(token_state_path)
    except (OSError, ValueError, TypeError):
        logger.warning("인코딩 추적 토큰 상태를 준비하지 못했습니다", exc_info=True)
        TRACE_TOKENS.configure_state(None)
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
        TRACE_TOKENS.configure_state(None)
        session.token_state_path = None

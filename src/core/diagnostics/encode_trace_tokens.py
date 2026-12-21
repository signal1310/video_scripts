"""인코딩 추적 로그의 내용 지문 토큰과 토큰 상태 파일

- 같은 내용은 PC와 이름이 달라도 같은 토큰이 되도록 내용 지문 앞 12자리 토큰을 씀
- 등록되지 않은 이름은 프로세스마다 새로 만든 무작위 키 HMAC으로 가려 이름이 파일에 닿지 않음
- 배치가 다르면 같은 내용이 같은 토큰이 되고, 같은 배치의 같은 내용은 접미사로 구분
- 상태 파일은 앱 간 잠금 안에서 합치고 원자적으로 저장하며, 깨진 파일은 보존함
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
from collections.abc import Generator, Mapping
from dataclasses import dataclass, field

from src.core.diagnostics import encode_trace_locks

ENCODE_TRACE_TOKEN_STATE_NAME: str = "encode_trace_tokens.json"
TOKEN_PREFIX: str = "f-"
# - 32비트(8자리)는 영상 1만 개에서 1% 정도 충돌하므로 48비트로 넓혀 다른 영상이 섞이지 않게 함
TOKEN_HEX_LEN: int = 12
# - 토큰 상태 파일의 항목 형식: 이름 해시(SHA-256 16진수), 내용 토큰과 중복 접미사, SQLite 정수 범위의 배치 번호
STATE_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
STATE_TOKEN_RE = re.compile(rf"^{TOKEN_PREFIX}[0-9a-f]{{{TOKEN_HEX_LEN}}}(?:-[0-9]{{1,6}})?$")
MAX_STATE_BATCH_ID: int = 2**63 - 1

logger = logging.getLogger("src.diagnostics")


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
            if stale_tokens:
                if persisted:
                    self._save_locked(kept_on_disk)
                # - 잠금 실패로 저장하지 못했거나 파일에만 남긴 더 새 배치의 배정을 다음 작업이 다시 합치도록 기억한 파일 상태를 비움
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
                stack.enter_context(encode_trace_locks.state_file_lock(path))
            except (encode_trace_locks.TraceLockTimeoutError, OSError):
                self._state_retry_after = time.monotonic() + encode_trace_locks.TRACE_LOCK_BACKOFF_SEC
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


# - 모든 추적 줄이 같은 등록부를 보도록 프로세스에 하나만 둠
TRACE_TOKENS: TraceTokenRegistry = TraceTokenRegistry()
# - 등록되지 않은 이름을 가리는 데 쓰는 프로세스 공용 무작위 키. 디스크에 저장하지 않음
_FALLBACK_KEY: bytes = secrets.token_bytes(32)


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


def fallback_token(filename: str) -> str:
    """등록되지 않은 이름을 프로세스 공용 무작위 키 HMAC 앞 12자리로 가림. 이름을 담지 않음"""
    digest = hmac.new(_FALLBACK_KEY, filename.encode("utf-8", "replace"), hashlib.sha256).hexdigest()
    return f"{TOKEN_PREFIX}{digest[:TOKEN_HEX_LEN]}"

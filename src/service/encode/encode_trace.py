"""인코딩 추적 로그: 배치 하나가 영상마다 한 일과 이유, 단계별 소요 시간을 남기는 형식

- 줄 형식은 이 모듈 한 곳에서만 만들고, 모든 줄은 DEBUG로 남겨 개발자 모드의 dev.log에만 도달
- 영상 세 개가 병렬로 도므로 모든 줄에 배치 번호와 파일 이름을 함께 적음
- 기록이 실패해도 인코딩 흐름을 막지 않도록 문구 조립과 출력을 각각 감싸 예외를 삼킴
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from types import TracebackType

from src.core.analysis.file_fingerprint import compute_fingerprint
from src.core.diagnostics.encode_trace_log import (
    EMPTY_TOKEN,
    ENCODE_TRACE_LOGGER_NAME,
    SEC_KEY,
    TRACE_PREFIX,
    TraceParts,
    trace_log_installed,
)
from src.core.diagnostics.encode_trace_tokens import (
    register_trace_token,
    release_trace_tokens_except,
    trace_token_of,
)
from src.core.models import ActiveFrame
from src.service.encode.encode_events import EVENT_PROGRESS, EncodeEvent, EventSink

# - 개발자 모드의 dev.log와 보존 로그가 같은 로거를 보도록 이름과 토큰은 core 한 곳에서 가져옴
TRACE_LOGGER_NAME: str = ENCODE_TRACE_LOGGER_NAME
# - 진행과 남은 시간 줄은 이 주기로만 남겨 장시간 인코딩에서도 파일이 넘치지 않게 함
TRACE_INTERVAL_SEC: float = 5.0
EV_START: str = "start"
EV_END: str = "end"
EV_INFO: str = "info"
END_OK: str = "ok"
END_ERROR: str = "error"
# - 영상 한 개에 매이지 않는 배치 단위 줄의 파일 이름 자리
BATCH_SCOPE: str = "-"
QUOTE_ESCAPE: str = "'"

logger = logging.getLogger(TRACE_LOGGER_NAME)

# - 영상 표가 지난 배치 항목으로 무한히 커지지 않게 두는 상한. 넘으면 오래된 배치부터 버리고 현재 배치 항목은 남김
MAX_IDENTITY_ENTRIES: int = 4096
MAX_FINGERPRINT_ENTRIES: int = MAX_IDENTITY_ENTRIES


class TraceIdentityRegistry:
    """원본 경로별 논리 파일 이름 표. 스레드 안전하며 배치가 바뀌면 지난 배치 항목을 지움

    - 최근에 쓴 항목을 뒤로 옮기고 상한을 넘으면 현재 배치가 아닌 항목부터 지우며, 현재 배치 항목은 지우지 않음
    - 배치를 지정하지 않고 등록한 항목은 다음에 시작할 배치에 속한 것으로 옮겨 유지함
    """

    def __init__(self, max_entries: int = MAX_IDENTITY_ENTRIES) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._entries: OrderedDict[str, tuple[str, int | None]] = OrderedDict()
        self._current_batch: int | None = None
        self._max_entries: int = max(1, max_entries)

    def register(
        self, source_path: str, logical_name: str, batch_id: int | None = None
    ) -> None:
        """원본 경로와 논리 파일 이름을 짝지어 둠. 배치를 주지 않으면 다음 배치에 속할 항목으로 둠"""
        if not source_path or not logical_name:
            return
        key = os.path.normcase(source_path)
        with self._lock:
            self._entries[key] = (logical_name, batch_id)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                victim = self._eviction_victim_locked(key)
                if victim is None:
                    break
                del self._entries[victim]

    def _eviction_victim_locked(self, keep_key: str) -> str | None:
        """상한을 넘을 때 버릴 항목. 지난 배치 항목, 다음 배치 항목 순이며 현재 배치 항목은 버리지 않음

        - 현재 배치 항목을 버리면 제어, 튜닝, 남은 시간 줄이 항목 줄과 다른 이름을 쓰게 되므로 배치 크기만큼은 상한을 넘김
        """
        unassigned: str | None = None
        for entry_key, (_name, owner) in self._entries.items():
            if entry_key == keep_key:
                continue
            if owner is not None and owner != self._current_batch:
                return entry_key
            if owner is None and unassigned is None:
                unassigned = entry_key
        return unassigned

    def get(self, source_path: str) -> str | None:
        """원본 경로의 논리 파일 이름. 없으면 None"""
        key = os.path.normcase(source_path)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            self._entries.move_to_end(key)
            return entry[0]

    def begin_batch(self, batch_id: int) -> None:
        """지정한 배치가 아닌 항목을 지우고 남은 항목을 모두 지정한 배치로 표시

        - 같은 배치를 다시 시작하면 그 배치 항목과 상한 안의 최근 항목을 그대로 둠
        - 배치를 지정하지 않고 등록한 항목은 다음 배치의 항목으로 옮겨 유지함
        """
        with self._lock:
            stale = [
                key
                for key, (_name, owner) in self._entries.items()
                if owner is not None and owner != batch_id
            ]
            for key in stale:
                del self._entries[key]
            self._entries = OrderedDict(
                (key, (name, batch_id)) for key, (name, _owner) in self._entries.items()
            )
            self._current_batch = batch_id

    def clear(self) -> None:
        """등록된 항목과 현재 배치 기억을 모두 비움"""
        with self._lock:
            self._entries.clear()
            self._current_batch = None

    def __contains__(self, source_path: object) -> bool:
        """원본 경로가 등록되어 있는지 여부"""
        if not isinstance(source_path, str):
            return False
        with self._lock:
            return os.path.normcase(source_path) in self._entries

    def __len__(self) -> int:
        """등록된 항목 수"""
        with self._lock:
            return len(self._entries)


class FingerprintCache:
    """배치별 원본 내용 지문과 배정된 토큰 표. 워커가 읽은 값을 기억해 화면 스레드의 재등록을 돕음

    - 배치와 논리 이름별로 따로 기억해 새 배치가 지난 배치 토큰을 해제한 뒤에도 같은 지문과 토큰을 찾게 함
    - 같은 내용의 영상이 둘이면 접미사가 붙은 토큰을 그대로 되살려, 해제 뒤 재등록 순서가 달라도 토큰이 겹치지 않음
    - 최근에 쓴 항목을 뒤로 옮기고 상한을 넘으면 오래된 항목부터 버림
    """

    def __init__(self, max_entries: int = MAX_FINGERPRINT_ENTRIES) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._entries: OrderedDict[tuple[int, str], tuple[str, str | None]] = OrderedDict()
        self._max_entries: int = max(1, max_entries)

    def remember(self, batch_id: int, logical_name: str, fingerprint: str) -> None:
        """배치의 논리 이름에 해당하는 내용 지문을 기억. 지문이 바뀌면 배정된 토큰은 잊음"""
        if not logical_name or not fingerprint:
            return
        key = (batch_id, logical_name)
        with self._lock:
            previous = self._entries.get(key)
            token = previous[1] if previous is not None and previous[0] == fingerprint else None
            self._entries[key] = (fingerprint, token)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def remember_token(self, batch_id: int, logical_name: str, token: str) -> None:
        """내용 지문을 기억한 항목에 배정된 토큰을 붙임. 지문을 기억하지 않은 항목은 무시"""
        key = (batch_id, logical_name)
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries[key] = (entry[0], token)

    def get(self, batch_id: int, logical_name: str) -> str | None:
        """기억한 내용 지문. 없으면 None"""
        key = (batch_id, logical_name)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            self._entries.move_to_end(key)
            return entry[0]

    def token_of(self, batch_id: int, logical_name: str) -> str | None:
        """기억한 배정 토큰. 없으면 None"""
        with self._lock:
            entry = self._entries.get((batch_id, logical_name))
            return None if entry is None else entry[1]


# - 원본 경로에서 추적 줄에 쓰는 논리 파일 이름을 찾는 표. 작업을 만들 때 서비스가 채움
_IDENTITIES: TraceIdentityRegistry = TraceIdentityRegistry()
# - 워커가 읽은 내용 지문을 배치별로 기억하는 표. 화면 스레드에서 원본을 다시 읽지 않게 함
_FINGERPRINTS: FingerprintCache = FingerprintCache()


def filename_of(path: str) -> str:
    """추적 줄에 쓰는 파일 이름. 경로가 아닌 마지막 이름만 남김"""
    return os.path.basename(path) or path


def register_identity(
    source_path: str, logical_name: str, batch_id: int | None = None
) -> None:
    """원본 경로와 배치 안에서 유일한 논리 파일 이름을 짝지어 둠

    - 배치를 시작할 때 작업을 만들거나 배치 실행 중 항목 기록을 복원할 때 서비스가 채움
    - 제어 줄처럼 원본 경로만 아는 자리가 같은 영상의 같은 토큰을 만들 수 있게 함
    - batch_id를 주지 않으면 다음에 시작할 배치에 속한 것으로 기록함
    """
    _IDENTITIES.register(source_path, logical_name, batch_id)


def identity_of(source_path: str) -> str:
    """원본 경로의 논리 파일 이름. 등록된 적이 없으면 마지막 이름을 씀"""
    return _IDENTITIES.get(source_path) or filename_of(source_path)


def register_content_token(
    batch_id: int,
    source_path: str,
    logical_name: str,
    source_size: int,
    *,
    fingerprint: str | None = None,
    read_fingerprint: bool = True,
) -> None:
    """원본 내용 지문으로 추적 토큰을 등록. 이미 등록했으면 다시 읽지 않음

    - 워커 스레드에서 그 영상의 첫 추적 줄 전에 불러 보존 로그가 내용 기반 토큰을 쓰게 함
    - 보존 핸들러가 없거나 추적 로거가 DEBUG를 받지 않으면 소비자가 없으므로 파일을 읽기 전에 돌아감
    - read_fingerprint가 거짓이면 원본을 읽지 않고 이미 등록한 토큰이나 워커가 기억한 지문만 재사용
    - 해제된 배치를 다시 등록할 때는 기억해 둔 토큰을 되살려 같은 내용의 영상끼리 접미사가 바뀌지 않게 함
    - 읽지 못하면 등록하지 않아 보존 로그가 프로세스 공용 무작위 키 HMAC으로 이름을 가림
    """
    if not trace_log_installed() or not logger.isEnabledFor(logging.DEBUG):
        return
    if fingerprint is not None:
        _FINGERPRINTS.remember(batch_id, logical_name, fingerprint)
    registered = trace_token_of(batch_id, logical_name)
    if registered is not None:
        _FINGERPRINTS.remember_token(batch_id, logical_name, registered)
        return
    if fingerprint is None:
        fingerprint = _FINGERPRINTS.get(batch_id, logical_name)
    if fingerprint is None:
        if not read_fingerprint:
            return
        try:
            fingerprint = compute_fingerprint(source_path, source_size)
        except OSError:
            return
        _FINGERPRINTS.remember(batch_id, logical_name, fingerprint)
    token = register_trace_token(
        batch_id, logical_name, fingerprint, _FINGERPRINTS.token_of(batch_id, logical_name)
    )
    _FINGERPRINTS.remember_token(batch_id, logical_name, token)


def register_item_trace(
    batch_id: int,
    source_path: str,
    logical_name: str,
    source_size: int,
    *,
    read_fingerprint: bool = True,
) -> None:
    """원본 경로의 논리 이름과 내용 지문 토큰을 함께 등록

    - 다시 시작한 실행의 교체 줄도 그 영상의 항목 줄과 같은 토큰을 쓰게 함
    - read_fingerprint를 끄면 화면 스레드에서 원본 내용을 읽지 않고 기존 토큰이나 기억한 지문만 씀
    """
    # - 새 배치가 시작돼 표를 정리한 뒤에도 교체 재시도 줄이 같은 논리 이름을 찾도록 배치를 함께 적음
    register_identity(source_path, logical_name, batch_id)
    register_content_token(
        batch_id, source_path, logical_name, source_size, read_fingerprint=read_fingerprint
    )


def _quote(text: str) -> str:
    """따옴표 안에 넣을 문자열. 안쪽 큰따옴표는 한 줄을 깨지 않도록 바꿈"""
    return text.replace('"', QUOTE_ESCAPE)


def _one_line(text: str) -> str:
    """한 기록이 여러 줄로 쪼개지지 않도록 제어 문자를 공백으로 바꿈"""
    return "".join(" " if not character.isprintable() else character for character in text)


def _token(key: str, value: object) -> str:
    """필드 값을 한 토큰으로 적음. 공백이 있는 문구는 따옴표로 감싸 한 줄을 유지"""
    if value is None:
        return EMPTY_TOKEN
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        return f"{value:.2f}" if key == SEC_KEY else f"{value:.3f}"
    text = _one_line(str(value)).strip()
    if not text:
        return EMPTY_TOKEN
    if any(character.isspace() for character in text) or '"' in text:
        return f'"{_quote(text)}"'
    return text


def format_trace(
    batch_id: int,
    filename: str,
    stage: str,
    event: str = EV_INFO,
    fields: Mapping[str, object] | None = None,
) -> str:
    """추적 한 줄을 만듦. 형식은 `[인코딩 추적] b= v="" stage= ev= key=value ...`"""
    parts = [
        TRACE_PREFIX,
        f"b={batch_id}",
        f'v="{_quote(filename)}"',
        f"stage={stage}",
        f"ev={event}",
    ]
    for key, value in (fields or {}).items():
        parts.append(f"{key}={_token(key, value)}")
    return " ".join(parts)


def trace(
    batch_id: int,
    filename: str,
    stage: str,
    *,
    event: str = EV_INFO,
    **fields: object,
) -> None:
    """추적 한 줄을 DEBUG로 남김. 문구를 만들지 못해도 인코딩 흐름을 막지 않음

    - 같은 레코드에 토큰화 조각(TraceParts)을 실어 보존 로그 핸들러가 원본 이름 없이 파일로 씀
    - dev.log로 가는 message는 예전과 같이 원본 파일 이름을 담은 한 줄 그대로임
    """
    if not logger.isEnabledFor(logging.DEBUG):
        return
    try:
        message = format_trace(batch_id, filename, stage, event, fields)
        parts = TraceParts(
            batch_id=batch_id,
            filename=filename,
            stage=stage,
            event=event,
            fields=tuple(fields.items()),
        )
    except (TypeError, ValueError):
        return
    logger.debug(message, extra={"encode_trace": parts})


def trace_stage(
    batch_id: int,
    filename: str,
    stage: str,
    *,
    clock: Callable[[], float] = time.monotonic,
    on_end: Callable[[float], None] | None = None,
    **fields: object,
) -> TraceStage:
    """한 단계의 시작 줄과 끝 줄을 소요 시간과 함께 남기는 계시 도우미"""
    return TraceStage(batch_id, filename, stage, clock=clock, fields=fields, on_end=on_end)


class TraceStage:
    """단계 하나의 시작과 끝 줄을 남기는 문맥 관리자

    - 끝 줄은 정상 종료면 `end=ok`, 예외면 `end=error`이며 호출자가 `finish`로 skip, cancel, budget을 적음
    - 예외는 그대로 올려보내 인코딩 흐름의 판단을 바꾸지 않음
    """

    def __init__(
        self,
        batch_id: int,
        filename: str,
        stage: str,
        *,
        clock: Callable[[], float] = time.monotonic,
        fields: Mapping[str, object] | None = None,
        on_end: Callable[[float], None] | None = None,
    ) -> None:
        self._batch_id: int = batch_id
        self._filename: str = filename
        self._stage: str = stage
        self._clock: Callable[[], float] = clock
        self._fields: dict[str, object] = dict(fields or {})
        self._end_fields: dict[str, object] = {}
        self._on_end: Callable[[float], None] | None = on_end
        self._result: str = END_OK
        self._started: float = clock()

    @property
    def elapsed_sec(self) -> float:
        """단계를 시작한 뒤 흐른 시간(초)"""
        return max(self._clock() - self._started, 0.0)

    def add(self, **fields: object) -> None:
        """끝 줄에 덧붙일 값을 채움"""
        self._end_fields.update(fields)

    def finish(self, result: str) -> None:
        """끝 줄의 종료 사유를 적음(skip, fail, cancel, budget 등)"""
        self._result = result

    def __enter__(self) -> TraceStage:
        trace(self._batch_id, self._filename, self._stage, event=EV_START, **self._fields)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """끝 줄을 소요 시간과 종료 사유로 남김. 예외는 그대로 올려보냄"""
        seconds = round(self.elapsed_sec, 2)
        fields: dict[str, object] = dict(self._end_fields)
        fields[SEC_KEY] = seconds
        fields.setdefault("end", END_ERROR if exc_type is not None else self._result)
        trace(self._batch_id, self._filename, self._stage, event=EV_END, **fields)
        if self._on_end is not None:
            self._on_end(seconds)


class TraceThrottle:
    """같은 종류의 정보 줄을 주기마다 한 번만 남기게 하는 시각 기록

    - 첫 줄은 곧바로 남기고, 그 뒤로는 `interval_sec`이 지난 뒤에만 허용
    """

    def __init__(self, interval_sec: float = TRACE_INTERVAL_SEC) -> None:
        self._interval_sec: float = interval_sec
        self._last_at: float | None = None

    def allow(self, now: float) -> bool:
        """지금 줄을 남겨도 되면 참. 허용하면 다음 기준 시각을 옮김"""
        if self._last_at is not None and now - self._last_at < self._interval_sec:
            return False
        self._last_at = now
        return True


class ProgressTrace:
    """본 인코딩 진행 이벤트를 주기마다 한 줄로 남기는 필터

    - 영상 하나에 주기마다 한 줄만 남겨 장시간 인코딩에서도 dev.log가 넘치지 않게 함
    - 화면으로 보내는 이벤트는 그대로 흘려보내고 추적 줄만 덧붙임
    """

    def __init__(
        self, batch_id: int, filename: str, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._batch_id: int = batch_id
        self._filename: str = filename
        self._clock: Callable[[], float] = clock
        self._throttle: TraceThrottle = TraceThrottle()

    def wrap(self, sink: EventSink) -> EventSink:
        """진행 이벤트를 넘기면서 주기마다 추적 줄을 남기는 싱크"""

        def _wrapped(event: EncodeEvent) -> None:
            sink(event)
            self.feed(event)

        return _wrapped

    def feed(self, event: EncodeEvent) -> None:
        """진행 이벤트 하나를 받아 주기가 되면 위치, 속도, 크기, 예상 크기를 남김"""
        sample = event.sample
        if event.kind != EVENT_PROGRESS or sample is None:
            return
        if not self._throttle.allow(self._clock()):
            return
        trace(
            self._batch_id, self._filename, "progress", event=EV_INFO,
            pos=sample.out_time_sec, speed=sample.speed, bytes=sample.total_size_bytes,
            projected=event.projected_bytes,
        )


class RemainingTrace(TraceThrottle):
    """화면이 보여 주는 남은 시간 추정을 주기마다 한 줄로 남기는 기록 필터"""

    def feed(
        self,
        batch_id: int,
        *,
        clock: Callable[[], float],
        elapsed: float,
        fraction: float | None,
        batch_rate: float | None,
        remaining: str,
        items: Mapping[str, tuple[float | None, float | None]],
        work_rate: float | None = None,
        busy: float | None = None,
        scaled_rate: float | None = None,
        tuning_left_sec: float | None = None,
        raw_sec: float | None = None,
        smooth_sec: float | None = None,
    ) -> None:
        """경과, 진행 비율, 작업 속도, busy, 보정 속도, 남은 정밀 결정, 원본/평활 남은 초와 영상별 속도/남은 초를 남김"""
        if not self.allow(clock()):
            return
        fields: dict[str, object] = {
            SEC_KEY: round(elapsed, 2), "fraction": fraction, "rate": batch_rate,
            "work_rate": work_rate, "busy": busy, "scaled_rate": scaled_rate,
            "tune_left": tuning_left_sec, "raw_sec": raw_sec, "smooth_sec": smooth_sec,
            "remaining": remaining,
        }
        for index, (path, (rate, remain)) in enumerate(items.items(), start=1):
            # - 영상별 속도와 남은 초가 어느 영상 것인지 남기도록 논리 파일 이름을 함께 적음
            fields[f"v{index}"] = identity_of(path)
            fields[f"v{index}_rate"] = rate
            fields[f"v{index}_remain"] = remain
        trace(batch_id, BATCH_SCOPE, "remaining", event=EV_INFO, **fields)


def trace_replace(
    batch_id: int, source_path: str, *, action: str, end: str, reason: str = ""
) -> None:
    """교체 대기 항목의 재시도, 포기, 폐기, 그대로 교체 결과를 한 줄로 남김"""
    trace(
        batch_id, identity_of(source_path), "replace", event=EV_END,
        action=action, end=end, reason=reason,
    )


def size_text(size: tuple[int, int] | None) -> str:
    """추적 줄에 쓰는 화소 크기 문구. 모르면 빈 값 표식"""
    return EMPTY_TOKEN if size is None else f"{size[0]}x{size[1]}"


def item_start_fields(
    *,
    path: str,
    purpose: str,
    quality: float,
    fps: float,
    baseline_quality: float | None,
    precise_tune: bool,
    duration_sec: float,
    source_bytes: int,
    source_width: int | None,
    source_height: int | None,
    output_size: tuple[int, int] | None,
    scale_filter: str | None,
    crop_filter: str | None,
    maxrate_kbps: int | None,
    target_kbps: float | None,
    manual_downscale: bool,
    downscale_decision: str,
    designation: bool,
) -> dict[str, object]:
    """항목 시작 줄에 적는 계획 입력. 원본 전체 경로는 이 줄에만 적음

    - 크롭 크기는 필터 문자열 대신 활성 화면 크기만 남겨 보존 로그가 경로나 필터를 담지 않게 함
    """
    source_res = (source_width, source_height) if source_width and source_height else None
    crop_frame = ActiveFrame.from_crop_filter(crop_filter) if crop_filter else None
    crop_size = None if crop_frame is None else (crop_frame.width, crop_frame.height)
    return {
        "path": path, "purpose": purpose, "quality": quality, "fps": fps,
        "baseline_quality": baseline_quality,
        "precise_tune": precise_tune, "duration_sec": duration_sec, "source_bytes": source_bytes,
        "source_res": size_text(source_res), "output_size": size_text(output_size),
        "crop_size": size_text(crop_size),
        "scale_filter": scale_filter, "crop_filter": crop_filter, "maxrate": maxrate_kbps,
        "target_kbps": target_kbps, "manual_downscale": manual_downscale,
        "downscale_decision": downscale_decision, "designation": designation,
    }


def trace_batch_start(
    batch_id: int,
    *,
    encoder: str,
    workers: int,
    speed_factor: float,
    precise_mode: str,
    vmaf_min: float,
    ssim_min: float,
    delta_max: float,
    budget_sec: float,
    early_margin: float,
    result_policy: str,
    name_conflict: str,
    priority: str,
    targets: int,
    resumed: bool,
) -> None:
    """배치 시작 줄: 인코더, 동시 실행 수, 기준 배속, 품질 결정 기준, 결과 정책과 대상 수

    - 새 배치를 시작하면 지난 배치의 토큰 등록과 영상 이름 표를 정리해 배치 수만큼 커지지 않게 함
    - 이 배치의 토큰은 아직 없으므로 해제 뒤 등록되는 토큰은 그대로 유지됨
    """
    release_trace_tokens_except(batch_id)
    _IDENTITIES.begin_batch(batch_id)
    trace(
        batch_id,
        BATCH_SCOPE,
        "batch",
        event=EV_START,
        encoder=encoder,
        workers=workers,
        speed_factor=speed_factor,
        precise_mode=precise_mode,
        vmaf_min=vmaf_min,
        ssim_min=ssim_min,
        delta_max=delta_max,
        budget_sec=budget_sec,
        early_margin=early_margin,
        result_policy=result_policy,
        name_conflict=name_conflict,
        priority=priority,
        targets=targets,
        resume=resumed,
    )


def trace_batch_end(
    batch_id: int,
    *,
    sec: float,
    end: str,
    counts: Mapping[str, int],
) -> None:
    """배치 끝 줄: 전체 소요, 종료 사유, 최종 상태별 항목 수"""
    trace(
        batch_id,
        BATCH_SCOPE,
        "batch",
        event=EV_END,
        sec=round(sec, 2),
        end=end,
        items=sum(counts.values()),
        **{f"n_{state}": count for state, count in counts.items()},
    )


class ItemTrace:
    """영상 한 개의 추적 상태: 시작 시각, 단계별 소요, 본 인코딩 시도 횟수

    - 시작 줄에 원본 전체 경로를 한 번 적고, 끝 줄에 최종 상태와 사유, 결과 크기, 절약 비율을 적음
    - 단계 계시가 소요 시간을 쌓아 본 인코딩 시작 줄이 앞 단계 누적 시간을 함께 적음
    """

    def __init__(
        self,
        batch_id: int,
        filename: str,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._batch_id: int = batch_id
        self._filename: str = filename
        self._clock: Callable[[], float] = clock
        self._started: float = clock()
        self._stages: dict[str, float] = {}
        self.runs: int = 0

    @property
    def elapsed_sec(self) -> float:
        """항목 시작 뒤 흐른 시간(초)"""
        return max(self._clock() - self._started, 0.0)

    def start(self, **fields: object) -> ItemTrace:
        """항목 시작 줄을 남기고 이 추적을 돌려줌"""
        trace(self._batch_id, self._filename, "item", event=EV_START, **fields)
        return self

    def stage(self, name: str, **fields: object) -> TraceStage:
        """항목 단계 계시. 끝날 때 그 소요 시간을 이 항목 추적에 쌓음"""
        return TraceStage(
            self._batch_id,
            self._filename,
            name,
            clock=self._clock,
            fields=fields,
            on_end=lambda seconds: self._stages.__setitem__(name, seconds),
        )

    def main_start(
        self,
        *,
        quality: float,
        output_size: tuple[int, int] | None,
        scale_filter: str | None,
        maxrate_kbps: int | None,
        decode_mode: str,
        encoder: str,
    ) -> None:
        """본 인코딩 시작 줄: 최종 인자와 지금까지의 전체/단계별 소요"""
        self.runs += 1
        trace(
            self._batch_id,
            self._filename,
            "main_encode",
            event=EV_START,
            attempt=self.runs,
            quality=quality,
            output_size=size_text(output_size),
            scale_filter=scale_filter,
            maxrate=maxrate_kbps,
            decode=decode_mode,
            encoder=encoder,
            pre_sec=f"{self.elapsed_sec:.2f}",
            **{f"sec_{name}": f"{seconds:.2f}" for name, seconds in self._stages.items()},
        )

    def end(self, *, end: str, reason: str = "", output_bytes: int | None = None, source_bytes: int = 0) -> None:
        """항목 끝 줄: 최종 상태와 사유, 결과 크기, 절약 비율, 항목 전체 소요"""
        saved = None
        if output_bytes is not None and source_bytes > 0:
            saved = round(1 - output_bytes / source_bytes, 2)
        trace(
            self._batch_id,
            self._filename,
            "item",
            event=EV_END,
            sec=round(self.elapsed_sec, 2),
            end=end,
            reason=reason,
            output_bytes=output_bytes,
            saved=saved,
            runs=self.runs,
        )

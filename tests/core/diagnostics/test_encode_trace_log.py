"""인코딩 추적 보존 로그: 토큰화, 허용 목록, 설치와 정리, 개인정보 불변식 검증"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import multiprocessing
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from typing import TextIO
from unittest import mock

from src.core.diagnostics import encode_trace_locks as trace_locks_module
from src.core.diagnostics import encode_trace_log as trace_log_module
from src.core.diagnostics import encode_trace_tokens as trace_tokens_module
from src.core.diagnostics.encode_trace_locks import (
    TraceLockTimeoutError,
    trace_log_lock,
)
from src.core.diagnostics.encode_trace_log import (
    ENCODE_TRACE_BACKUP_COUNT,
    ENCODE_TRACE_HANDLER_NAME,
    ENCODE_TRACE_LOGGER_NAME,
    ENCODE_TRACE_MAX_BYTES,
    ENUM_FIELD_KEYS,
    EncodeTraceFileHandler,
    EncodeTraceFilter,
    EncodeTraceFormatter,
    TraceParts,
    _create_handler,
    format_trace_parts,
    install_encode_trace_log,
    remove_encode_trace_log,
    trace_log_installed,
    trace_path,
)
from src.core.diagnostics.encode_trace_tokens import (
    TraceTokenRegistry,
    _name_digest,
    fallback_token,
    register_trace_token,
)
from src.core.diagnostics.runtime import shutdown_diagnostics, start_diagnostics
from src.service.encode.encode_trace import (
    RemainingTrace,
    identity_of,
    item_start_fields,
    register_content_token,
    register_identity,
    register_item_trace,
    trace,
    trace_batch_start,
    trace_stage,
)

LOGGER = logging.getLogger(ENCODE_TRACE_LOGGER_NAME)
REAL_NAME = "sample_video_01.mp4"
_WHEN = datetime(2026, 12, 12, 9, 0, 0)
_FINGERPRINT = "0123456789abcdef0123456789abcdef"
_OTHER_NAME = "다른 영상.mp4"
_OTHER_FINGERPRINT = "fedcba9876543210fedcba9876543210"
_TOKEN = f"f-{_FINGERPRINT[:12]}"
_OTHER_TOKEN = f"f-{_OTHER_FINGERPRINT[:12]}"
_AT = 1_700_000_000.0
_CONCURRENT_LOCK_WAIT_SEC = 30.0
_CONCURRENT_PROCESS_WAIT_SEC = 60.0


def _register_concurrent_tokens(state_path: str, owner: str, count: int, start: threading.Barrier) -> None:
    """양쪽 등록부가 준비된 뒤 같은 파일에 등록"""
    # - 이 검사는 잠금 대기 정책과 별개로 프로세스 사이의 상태 병합을 검증
    with mock.patch.object(trace_locks_module, "TRACE_LOCK_TIMEOUT_SEC", _CONCURRENT_LOCK_WAIT_SEC):
        registry = TraceTokenRegistry(state_path=state_path)
        start.wait(timeout=_CONCURRENT_PROCESS_WAIT_SEC)
        for index in range(count):
            registry.register(7, f"{owner}-{index}.mp4", _FINGERPRINT)


def _tokens() -> TraceTokenRegistry:
    """테스트용 등록부. 같은 배치의 테스트 영상 두 개를 등록해 둠"""
    registry = TraceTokenRegistry()
    registry.register(7, REAL_NAME, _FINGERPRINT)
    registry.register(7, _OTHER_NAME, _OTHER_FINGERPRINT)
    return registry


_TOKENS = _tokens()


def _wall_clock(created: float) -> str:
    """테스트용 지역 벽시계와 숫자 UTC 오프셋 문자열 생성"""
    moment = datetime.fromtimestamp(created).astimezone()
    offset = moment.strftime("%z")
    return f"{moment.strftime('%Y-%m-%dT%H:%M:%S')}{offset[:3]}:{offset[3:]}"


def _parts(*fields: tuple[str, object]) -> TraceParts:
    """테스트용 TraceParts 생성"""
    return TraceParts(
        batch_id=7,
        filename=REAL_NAME,
        stage="item",
        event="start",
        fields=fields,
    )


def _emit(parts: TraceParts) -> None:
    """TraceParts를 실은 DEBUG 레코드를 추적 로거로 보냄"""
    LOGGER.debug("raw %s", parts.filename, extra={"encode_trace": parts})


def _record(parts: TraceParts) -> logging.LogRecord:
    """핸들러에 직접 넘길 TraceParts 실린 DEBUG 레코드 생성"""
    record = logging.LogRecord(ENCODE_TRACE_LOGGER_NAME, logging.DEBUG, __file__, 1, "raw", (), None)
    record.encode_trace = parts
    record.relativeCreated = 500.0
    record.created = _AT
    return record


def _read(path: str) -> str:
    """파일 내용을 UTF-8로 읽음"""
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class TokenRegistryTests(unittest.TestCase):
    """내용 지문 토큰의 안정성, PC 간 재현, 같은 배치의 중복 처리 검증"""

    def test_same_content_gives_the_same_token_across_registries_and_names(self) -> None:
        """다른 등록부, 다른 이름이라도 같은 내용이면 같은 토큰인지 검증"""
        first = _tokens().register(7, REAL_NAME, _FINGERPRINT)
        second = TraceTokenRegistry().register(3, "renamed_on_another_pc.mp4", _FINGERPRINT)
        self.assertEqual(first, second)
        self.assertEqual(first, _TOKEN)

    def test_different_content_gives_different_tokens(self) -> None:
        """내용 지문이 다르면 토큰도 다른지 검증"""
        registry = _tokens()
        self.assertNotEqual(registry.register(7, "a.mp4", _FINGERPRINT), registry.register(7, "b.mp4", "a" * 32))

    def test_duplicate_content_in_one_batch_gets_order_suffixes(self) -> None:
        """한 배치에 같은 내용이 둘이면 등록 순서대로 -2, -3 접미사가 붙는지 검증"""
        registry = TraceTokenRegistry()
        self.assertEqual(registry.register(7, "a.mp4", _FINGERPRINT), _TOKEN)
        self.assertEqual(registry.register(7, "b.mp4", _FINGERPRINT), f"{_TOKEN}-2")
        self.assertEqual(registry.register(7, "c.mp4", _FINGERPRINT), f"{_TOKEN}-3")

    def test_duplicate_content_tokens_stay_with_each_file_across_restart_and_order(self) -> None:
        """중복 내용 토큰이 등록부를 새로 만들어 다른 순서로 등록해도 파일별로 안정되고 겹치지 않는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "tokens.json")
            first = TraceTokenRegistry(state_path=state_path)
            a_first = first.register(7, "folder/a.mp4", _FINGERPRINT)
            b_first = first.register(7, "folder/b.mp4", _FINGERPRINT)
            self.assertEqual(a_first, _TOKEN)
            self.assertEqual(b_first, f"{_TOKEN}-2")
            restarted = TraceTokenRegistry(state_path=state_path)
            b_alone = restarted.register(7, "folder/b.mp4", _FINGERPRINT)
            a_second = restarted.register(7, "folder/a.mp4", _FINGERPRINT)
            c_second = restarted.register(7, "folder/c.mp4", _FINGERPRINT)
            self.assertEqual(b_alone, b_first)
            self.assertEqual(a_second, a_first)
            self.assertNotEqual(a_second, b_alone)
            self.assertEqual(c_second, f"{_TOKEN}-3")
            with open(state_path, encoding="utf-8") as handle:
                text = handle.read()
            for name in ("folder/a.mp4", "folder/b.mp4", "folder/c.mp4"):
                self.assertNotIn(name, text)

    def test_corrupt_token_state_is_preserved_and_registry_starts_fresh(self) -> None:
        """토큰 상태 파일이 깨져 있으면 지우지 않고 손상 이름으로 옮긴 뒤 새로 등록하는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "tokens.json")
            with open(state_path, "w", encoding="utf-8") as handle:
                handle.write("{broken")
            registry = TraceTokenRegistry(state_path=state_path)
            self.assertEqual(registry.register(7, "a.mp4", _FINGERPRINT), _TOKEN)
            names = os.listdir(tmp)
            self.assertTrue(any(name.startswith("tokens.json.corrupt-") for name in names))
            with open(state_path, encoding="utf-8") as handle:
                self.assertIn(_TOKEN, handle.read())

    def test_undecodable_token_state_is_preserved_and_registry_starts_fresh(self) -> None:
        """UTF-8로 풀 수 없는 상태 파일도 예외 없이 손상 이름으로 보존하고 새로 시작하는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "tokens.json")
            with open(state_path, "wb") as handle:
                handle.write(b'{"tokens": [\xff\xfe]}')
            registry = TraceTokenRegistry(state_path=state_path)
            self.assertEqual(registry.register(7, "a.mp4", _FINGERPRINT), _TOKEN)
            self.assertTrue(any(name.startswith("tokens.json.corrupt-") for name in os.listdir(tmp)))

    def test_malformed_token_state_entries_are_dropped_and_never_reach_the_log(self) -> None:
        """형식에 맞지 않는 토큰, 이름 해시, 배치 번호 항목은 버리고 올바른 항목만 읽는지 검증"""
        good_digest = _name_digest("good.mp4")
        entries: list[list[object]] = [
            [7, good_digest, _TOKEN],
            [7, _name_digest("path.mp4"), r"C:\media\clip.mp4"],
            [7, _name_digest("short.mp4"), "f-zz"],
            [7, _name_digest("suffix.mp4"), f"{_TOKEN}-x"],
            [7, _name_digest("long.mp4"), f"{_TOKEN}-{'9' * 40}"],
            [7, "not-a-digest", _OTHER_TOKEN],
            [-1, _name_digest("negative.mp4"), _OTHER_TOKEN],
            [2**70, _name_digest("huge.mp4"), _OTHER_TOKEN],
            [7, _name_digest("dup.mp4"), _TOKEN],
            ["7", _name_digest("text.mp4"), _OTHER_TOKEN],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "tokens.json")
            with open(state_path, "w", encoding="utf-8") as handle:
                json.dump({"version": 1, "tokens": entries}, handle)
            registry = TraceTokenRegistry(state_path=state_path)
        self.assertEqual(registry.token_of(7, "good.mp4"), _TOKEN)
        for name in ("path.mp4", "short.mp4", "suffix.mp4", "long.mp4", "negative.mp4", "huge.mp4", "dup.mp4", "text.mp4"):
            with self.subTest(name=name):
                self.assertIsNone(registry.token_of(7, name))
        self.assertEqual(registry.register(7, "dup.mp4", _FINGERPRINT), f"{_TOKEN}-2")

    def test_two_registries_sharing_a_state_file_keep_each_others_tokens(self) -> None:
        """한 상태 파일을 쓰는 두 등록부가 번갈아 등록해도 서로의 토큰을 잃지 않고 중복 접미사가 겹치지 않는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "tokens.json")
            first = TraceTokenRegistry(state_path=state_path)
            second = TraceTokenRegistry(state_path=state_path)
            a_token = first.register(7, "a.mp4", _FINGERPRINT)
            b_token = second.register(7, "b.mp4", _FINGERPRINT)
            c_token = first.register(7, "c.mp4", _OTHER_FINGERPRINT)
            d_token = second.register(7, "d.mp4", _FINGERPRINT)
            self.assertEqual(len({a_token, b_token, d_token}), 3)
            self.assertEqual(a_token, _TOKEN)
            self.assertEqual(b_token, f"{_TOKEN}-2")
            self.assertEqual(d_token, f"{_TOKEN}-3")
            restarted = TraceTokenRegistry(state_path=state_path)
            for name, token in (("a.mp4", a_token), ("b.mp4", b_token), ("c.mp4", c_token), ("d.mp4", d_token)):
                self.assertEqual(restarted.token_of(7, name), token, msg=name)

    def test_two_processes_registering_at_once_lose_no_tokens(self) -> None:
        """두 프로세스가 같은 상태 파일에 같은 내용을 동시에 등록해도 항목을 잃지 않고 토큰이 모두 다른지 검증"""
        count = 25
        context = multiprocessing.get_context("spawn")
        start = context.Barrier(2)
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "tokens.json")
            child = context.Process(
                target=_register_concurrent_tokens, args=(state_path, "child", count, start)
            )
            child.start()
            try:
                _register_concurrent_tokens(state_path, "parent", count, start)
                child.join(timeout=_CONCURRENT_PROCESS_WAIT_SEC)
                self.assertEqual(child.exitcode, 0)
            finally:
                if child.is_alive():
                    child.kill()
                    child.join(timeout=_CONCURRENT_LOCK_WAIT_SEC)
                child.close()
            restarted = TraceTokenRegistry(state_path=state_path)
            tokens = [
                restarted.token_of(7, f"{owner}-{index}.mp4")
                for owner in ("parent", "child")
                for index in range(count)
            ]
            self.assertNotIn(None, tokens)
            self.assertEqual(len(set(tokens)), 2 * count)

    def test_release_except_keeps_newer_batches_of_other_apps_on_disk(self) -> None:
        """새 배치 시작 때 상태 파일에서는 더 오래된 배치만 지우고 다른 앱이 쓰는 더 새 배치는 남기는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "tokens.json")
            other_app = TraceTokenRegistry(state_path=state_path)
            newer = other_app.register(9, "newer.mp4", _OTHER_FINGERPRINT)
            this_app = TraceTokenRegistry(state_path=state_path)
            this_app.register(7, "old.mp4", _FINGERPRINT)
            current = this_app.register(8, "current.mp4", _FINGERPRINT)
            this_app.release_except(8)
            self.assertIsNone(this_app.token_of(7, "old.mp4"))
            restarted = TraceTokenRegistry(state_path=state_path)
            self.assertIsNone(restarted.token_of(7, "old.mp4"))
            self.assertEqual(restarted.token_of(8, "current.mp4"), current)
            self.assertEqual(restarted.token_of(9, "newer.mp4"), newer)
            # - 파일에만 남은 더 새 배치를 이 앱의 다음 저장이 지우지 않음
            this_app.register(8, "second.mp4", _OTHER_FINGERPRINT)
            self.assertEqual(TraceTokenRegistry(state_path=state_path).token_of(9, "newer.mp4"), newer)

    def test_release_except_after_lock_failure_keeps_newer_batch_on_next_save(self) -> None:
        """해제 때 잠금에 실패해 저장을 건너뛰어도 다음 등록이 파일의 더 새 배치 토큰을 다시 합쳐 보존하는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "tokens.json")
            this_app = TraceTokenRegistry(state_path=state_path)
            other_app = TraceTokenRegistry(state_path=state_path)
            this_app.register(8, "current.mp4", _FINGERPRINT)
            newer = other_app.register(9, "newer.mp4", _OTHER_FINGERPRINT)
            this_app.register(8, "second.mp4", _FINGERPRINT)
            with mock.patch.object(
                trace_tokens_module.encode_trace_locks,
                "state_file_lock",
                side_effect=TraceLockTimeoutError("busy"),
            ):
                this_app.release_except(8)
            with mock.patch.object(this_app, "_state_retry_after", 0.0):
                this_app.register(8, "third.mp4", _OTHER_FINGERPRINT)
            restarted = TraceTokenRegistry(state_path=state_path)
            self.assertEqual(restarted.token_of(9, "newer.mp4"), newer)

    def test_preferred_token_is_restored_only_when_it_fits_the_content_and_is_free(self) -> None:
        """되살릴 토큰은 같은 내용 형식이고 같은 배치의 다른 영상이 안 쓸 때만 받는지 검증"""
        registry = TraceTokenRegistry()
        self.assertEqual(registry.register(7, "b.mp4", _FINGERPRINT, f"{_TOKEN}-2"), f"{_TOKEN}-2")
        self.assertEqual(registry.register(7, "a.mp4", _FINGERPRINT), f"{_TOKEN}-3")
        self.assertNotEqual(registry.register(7, "c.mp4", _FINGERPRINT, f"{_TOKEN}-2"), f"{_TOKEN}-2")
        self.assertEqual(registry.register(7, "d.mp4", _OTHER_FINGERPRINT, f"{_TOKEN}-2"), _OTHER_TOKEN)

    def test_token_has_prefix_length_and_never_contains_the_name(self) -> None:
        """토큰이 f- 접두사와 12자리 16진수이고 원래 이름을 담지 않는지 검증"""
        token = _tokens().register(7, REAL_NAME, _FINGERPRINT)
        self.assertTrue(token.startswith("f-"))
        self.assertEqual(len(token), 14)
        self.assertNotIn("sample", token)
        self.assertNotIn(REAL_NAME, token)

    def test_release_except_drops_finished_batches_and_keeps_the_current_one(self) -> None:
        """새 배치를 시작하면 지난 배치의 토큰과 중복 개수는 지우고 이 배치의 토큰과 접미사는 그대로 둠"""
        registry = TraceTokenRegistry()
        old = registry.register(7, REAL_NAME, _FINGERPRINT)
        registry.register(7, "same-in-old-batch.mp4", _FINGERPRINT)
        current = registry.register(8, REAL_NAME, _FINGERPRINT)
        registry.release_except(8)
        self.assertIsNone(registry.token_of(7, REAL_NAME))
        self.assertIsNone(registry.token_of(7, "same-in-old-batch.mp4"))
        self.assertEqual(registry.token_of(8, REAL_NAME), current)
        # - 지운 배치의 중복 개수가 남아 접미사가 밀리지 않고, 같은 배치의 다음 중복은 -2를 받음
        self.assertEqual(registry.register(8, "second-in-current-batch.mp4", _FINGERPRINT), f"{current}-2")
        self.assertEqual(registry.register(7, REAL_NAME, _FINGERPRINT), old)


class FormatTests(unittest.TestCase):
    """추적 한 줄 조립과 허용 목록 검증"""

    def test_line_keeps_the_existing_shape_and_formats_values(self) -> None:
        """기존 dev.log 줄 모양과 수치, 불리언, 토큰 문자열 서식을 지키는지 검증"""
        line = format_trace_parts(
            _parts(
                ("sec", 1.234),
                ("pos", 30.1234),
                ("precise_tune", True),
                ("quality", 30.0),
                ("source_res", "1920x1080"),
                ("end", "ok"),
            ),
            _TOKENS,
        )
        token = _TOKEN
        self.assertTrue(line.startswith("[인코딩 추적] b=7 "))
        self.assertIn(f'v="{token}"', line)
        self.assertIn("stage=item ev=start", line)
        self.assertIn("sec=1.23", line)
        self.assertIn("pos=30.123", line)
        self.assertIn("precise_tune=1", line)
        self.assertIn("quality=30.000", line)
        self.assertIn("source_res=1920x1080", line)
        self.assertIn("end=ok", line)

    def test_disallowed_keys_and_free_text_are_dropped_silently(self) -> None:
        """경로, 사유, 필터, 이름 필드와 공백이 든 값이 줄에 들어가지 않는지 검증"""
        line = format_trace_parts(
            _parts(
                ("path", "C:\\secret\\sample_video_01.mp4"),
                ("reason", "사용자 지정"),
                ("crop_filter", "crop=100:100:0:0"),
                ("custom", "x"),
                ("encoder", "lib x265"),
            ),
            _TOKENS,
        )
        self.assertNotIn("secret", line)
        self.assertNotIn("C:", line)
        self.assertNotIn("reason", line)
        self.assertNotIn("crop_filter", line)
        self.assertNotIn("custom", line)
        self.assertNotIn(REAL_NAME, line)
        self.assertNotIn("lib x265", line)
        self.assertNotIn("encoder=", line)

    def test_string_values_are_kept_only_for_fixed_vocabulary_keys(self) -> None:
        """고정 어휘 필드의 문자열은 남고, 이름이나 경로를 담을 수 있는 필드의 문자열은 버려지는지 검증"""
        line = format_trace_parts(
            _parts(
                ("end", "ok"),
                ("check", "name_conflict"),
                ("source_res", "1920x1080"),
                ("target", "sample_video_01.mp4"),
                ("chosen", "C:\\media\\sample_video_01.mp4"),
                ("previous", "sample_video_01.mp4"),
                ("expected", "sample_video_01.mp4"),
                ("first_code", "sample_video_01.mp4"),
                ("designation", "sample_video_01.mp4"),
            ),
            _TOKENS,
        )
        self.assertIn("end=ok", line)
        self.assertIn("check=name_conflict", line)
        self.assertIn("source_res=1920x1080", line)
        for key in ("target", "chosen", "previous", "expected", "first_code", "designation"):
            self.assertNotIn(f"{key}=", line)
        self.assertNotIn("sample_video", line)
        self.assertNotIn("C:", line)

    def test_item_index_values_are_pseudonymised_with_the_same_token(self) -> None:
        """남은 시간 줄의 v1 값이 같은 이름의 토큰으로 바뀌고 v1_rate/v1_remain은 수치로 남는지 검증"""
        line = format_trace_parts(
            _parts(
                ("v1", REAL_NAME),
                ("v1_rate", 1.2),
                ("v1_remain", 30.0),
                ("v2", "다른 영상.mp4"),
            ),
            _TOKENS,
        )
        self.assertIn(f"v1={_TOKEN}", line)
        self.assertIn("v1_rate=1.200", line)
        self.assertIn("v1_remain=30.000", line)
        self.assertIn(f"v2={_OTHER_TOKEN}", line)
        self.assertNotIn(REAL_NAME, line)
        self.assertNotIn("다른 영상", line)

    def test_dynamic_numeric_keys_are_kept_and_empty_values_use_placeholder(self) -> None:
        """sec_<단계>, n_<상태>, v<N>_rate 같은 수치 키와 빈 값 표식을 지키는지 검증"""
        line = format_trace_parts(
            _parts(
                ("sec_tune", 2.5),
                ("n_done", 3),
                ("v1_rate", 1.2),
                ("v1_remain", None),
                ("runs", None),
            ),
            _TOKENS,
        )
        self.assertIn("sec_tune=2.500", line)
        self.assertIn("n_done=3", line)
        self.assertIn("v1_rate=1.200", line)
        self.assertIn("v1_remain=-", line)
        self.assertIn("runs=-", line)

    def test_numeric_string_values_are_kept_for_timing_keys(self) -> None:
        """계시가 문자열로 넘긴 sec, pre_sec, sec_<단계>, n_<상태>의 십진수는 그대로 남는지 검증"""
        line = format_trace_parts(
            _parts(
                ("sec", "1.20"),
                ("pre_sec", "9.00"),
                ("sec_tune", "2.50"),
                ("n_done", "3"),
                ("sec_tune_text", "none"),
                ("pre_sec_extra", "8.00"),
            ),
            _TOKENS,
        )
        self.assertIn("sec=1.20", line)
        self.assertIn("pre_sec=9.00", line)
        self.assertIn("sec_tune=2.50", line)
        self.assertIn("n_done=3", line)
        self.assertNotIn("sec_tune_text=", line)
        self.assertNotIn("pre_sec_extra=", line)

    def test_fixed_vocabulary_keys_are_kept_but_names_and_paths_are_dropped(self) -> None:
        """새로 허용한 고정 어휘 필드는 값이 남고 경로, 공백, 이름은 버려지는지 검증"""
        keys = (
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
        for key in keys:
            kept = format_trace_parts(_parts((key, "saving")), _TOKENS)
            self.assertIn(f"{key}=saving", kept)
            for bad in (
                "C:\\media\\clip.mp4",
                "media/clip.mp4",
                "clip file.mp4",
                "clip.mp4",
                "sample_video_01.mp4",
                "C:clip.mp4",
                "x" * 49,
            ):
                dropped = format_trace_parts(_parts((key, bad)), _TOKENS)
                self.assertNotIn(f"{key}=", dropped)

    def test_every_fixed_vocabulary_field_drops_filename_like_values(self) -> None:
        """모든 고정 어휘 필드가 확장자 붙은 파일 이름과 경로를 버리고 일반 어휘만 남기는지 검증"""
        bad_values = (
            "sample_video_01.mp4",
            "clip.mkv",
            "C:clip.mp4",
            "C:\\media\\clip.mp4",
            "media/clip.mp4",
            "clip file.mp4",
        )
        for key in sorted(ENUM_FIELD_KEYS):
            kept = format_trace_parts(_parts((key, "saving")), _TOKENS)
            self.assertIn(f"{key}=saving", kept)
            for bad in bad_values:
                dropped = format_trace_parts(_parts((key, bad)), _TOKENS)
                self.assertNotIn(f"{key}=", dropped, msg=f"{key}={bad}")

    def test_numeric_string_fields_reject_unicode_digits(self) -> None:
        """수치 문자열 필드와 동적 수치 키가 아랍 인도 숫자와 전각 숫자를 버리는지 검증"""
        for key in ("sec", "pre_sec", "sec_tune", "n_done"):
            for bad in ("١٢.٥", "１２.５", "١٢", "１２"):
                line = format_trace_parts(_parts((key, bad)), _TOKENS)
                self.assertNotIn(f"{key}=", line, msg=f"{key}={bad}")

    def test_unicode_digit_item_keys_are_not_treated_as_numeric_fields(self) -> None:
        """v١, v１처럼 Unicode 숫자가 든 키는 영상 순번이나 수치 필드로 인정하지 않는지 검증"""
        line = format_trace_parts(
            _parts(
                ("v١", REAL_NAME),
                ("v١_rate", 1.0),
                ("v１", REAL_NAME),
                ("v１_remain", 30.0),
            ),
            _TOKENS,
        )
        for key in ("v١", "v١_rate", "v１", "v１_remain"):
            self.assertNotIn(f"{key}=", line)
        self.assertNotIn(REAL_NAME, line)

    def test_batch_scope_filename_renders_a_literal_dash(self) -> None:
        """배치 단위 줄의 파일 이름 자리("-")는 토큰으로 바꾸지 않고 그대로 남기는지 검증"""
        parts = TraceParts(
            batch_id=3,
            filename="-",
            stage="batch",
            event="start",
            fields=(("targets", 2),),
        )
        line = format_trace_parts(parts, _TOKENS)
        self.assertIn('v="-"', line)
        self.assertNotIn(fallback_token("-"), line)

    def test_relative_seconds_follow_the_batch_id_when_given(self) -> None:
        """상대 시각을 주면 배치 번호 바로 뒤에 t=와 시간대 표시가 붙은 at=가 차례로 적히는지 검증"""
        line = format_trace_parts(_parts(("quality", 22.0)), _TOKENS, 12.3456, _AT)
        expected = _wall_clock(_AT)
        self.assertTrue(line.startswith(f'[인코딩 추적] b=7 t=12.346 at={expected} v="'))

    def test_wall_clock_field_matches_the_record_time(self) -> None:
        """at=가 레코드 생성 시각의 지역 벽시계 값과 숫자 UTC 오프셋을 담는지 검증"""
        formatter = EncodeTraceFormatter(_TOKENS)
        record = logging.LogRecord("x", logging.DEBUG, __file__, 1, "raw", (), None)
        record.encode_trace = _parts(("quality", 22.0))
        record.created = _AT
        record.relativeCreated = 500.0
        line = formatter.format(record)
        expected = _wall_clock(_AT)
        self.assertIn(f"at={expected}", line)
        self.assertRegex(expected, r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2}$")
        self.assertIsNotNone(datetime.fromisoformat(expected).tzinfo)
        self.assertIn(" t=0.500 ", line)

    def test_formatter_writes_non_decreasing_relative_times(self) -> None:
        """포맷터가 레코드 상대 시각을 t=로 옮기고 순서대로 남기는지 검증"""
        formatter = EncodeTraceFormatter(_TOKENS)
        lines: list[str] = []
        for created_ms in (500.0, 1250.0):
            record = logging.LogRecord("x", logging.DEBUG, __file__, 1, "raw", (), None)
            record.encode_trace = _parts(("quality", 22.0))
            record.relativeCreated = created_ms
            lines.append(formatter.format(record))
        times = [float(line.split(" t=", 1)[1].split(" ", 1)[0]) for line in lines]
        self.assertEqual(times, [0.5, 1.25])
        self.assertLessEqual(times[0], times[1])

    def test_crop_size_replaces_the_crop_filter_text(self) -> None:
        """crop 필터는 활성 화면 크기만 남기고 필터 문자열 자체는 남기지 않는지 검증"""
        fields = item_start_fields(
            path=r"C:\media\sample_video_01.mp4",
            purpose="saving",
            quality=22.0,
            fps=29.97,
            baseline_quality=22.0,
            precise_tune=False,
            duration_sec=600.0,
            source_bytes=1024,
            source_width=1920,
            source_height=1080,
            output_size=None,
            scale_filter=None,
            crop_filter="crop=508:900:4:0",
            maxrate_kbps=None,
            target_kbps=None,
            manual_downscale=False,
            downscale_decision="",
            designation=False,
        )
        line = format_trace_parts(
            TraceParts(batch_id=7, filename=REAL_NAME, stage="item", event="start",
                       fields=tuple(fields.items())),
            _TOKENS,
        )
        self.assertIn("crop_size=508x900", line)
        self.assertIn("fps=29.970", line)
        self.assertNotIn("crop=", line)
        self.assertNotIn("crop_filter=", line)
        self.assertNotIn(REAL_NAME, line)
        self.assertNotIn("C:", line)

    def test_crop_size_uses_the_empty_placeholder_without_a_crop_filter(self) -> None:
        """잘라내기가 없으면 crop_size를 빈 값 표식으로 남기는지 검증"""
        fields = item_start_fields(
            path="clip.mp4",
            purpose="saving",
            quality=22.0,
            fps=30.0,
            baseline_quality=None,
            precise_tune=False,
            duration_sec=60.0,
            source_bytes=1024,
            source_width=None,
            source_height=None,
            output_size=None,
            scale_filter=None,
            crop_filter=None,
            maxrate_kbps=None,
            target_kbps=None,
            manual_downscale=False,
            downscale_decision="",
            designation=False,
        )
        line = format_trace_parts(
            TraceParts(batch_id=7, filename=REAL_NAME, stage="item", event="start",
                       fields=tuple(fields.items())),
            _TOKENS,
        )
        self.assertIn("crop_size=-", line)

    def test_filter_and_formatter_ignore_records_without_parts(self) -> None:
        """extra가 없는 레코드는 필터가 버리고 포맷터가 빈 줄을 돌려주는지 검증"""
        record = logging.LogRecord("x", logging.DEBUG, __file__, 1, "plain", (), None)
        self.assertFalse(EncodeTraceFilter().filter(record))
        self.assertEqual(EncodeTraceFormatter(_TOKENS).format(record), "")
        record.encode_trace = _parts(("sec", 1.0))
        self.assertTrue(EncodeTraceFilter().filter(record))
        self.assertIn("sec=1.00", EncodeTraceFormatter(_TOKENS).format(record))

    def test_trace_path_lives_in_the_diagnostics_directory(self) -> None:
        """추적 로그 경로가 요청한 진단 폴더 아래로 잡히는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(trace_path(tmp), os.path.join(tmp, "encode_trace.log"))


class InstallTests(unittest.TestCase):
    """추적 보존 핸들러 설치, 파일 기록, 무작위 키 대체 토큰, 정리 검증"""

    def tearDown(self) -> None:
        for handler in list(LOGGER.handlers):
            if handler.get_name() == ENCODE_TRACE_HANDLER_NAME:
                LOGGER.removeHandler(handler)
                handler.close()

    def test_install_writes_a_tokenized_line_without_creating_a_salt_file(self) -> None:
        """설치만으로는 파일을 만들지 않고 첫 기록 때 내용 토큰 줄을 만들며 소금 파일은 두지 않는지 검증"""
        register_trace_token(7, REAL_NAME, _FINGERPRINT)
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp)
            try:
                self.assertIsNotNone(session.handler)
                self.assertFalse(os.path.exists(trace_path(tmp)))
                _emit(_parts(("sec", 1.0), ("encoder", "libx265")))
                self.assertTrue(os.path.isfile(trace_path(tmp)))
                text = _read(session.path)
                self.assertIn(f'v="{_TOKEN}"', text)
                self.assertIn("at=", text)
                self.assertIn("encoder=libx265", text)
                self.assertNotIn(REAL_NAME, text)
                self.assertNotIn("sample_video", text)
            finally:
                remove_encode_trace_log(session)
            self.assertEqual(os.listdir(tmp), ["encode_trace.log"])

    def test_records_without_parts_are_not_written(self) -> None:
        """TraceParts가 없는 DEBUG 레코드는 파일을 만들지도 한 줄 남기지도 않는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp)
            try:
                LOGGER.debug("raw %s", REAL_NAME)
            finally:
                remove_encode_trace_log(session)
            self.assertFalse(os.path.exists(session.path))

    def test_registered_content_keeps_the_same_token_across_handler_restarts(self) -> None:
        """핸들러를 다시 설치해도 등록한 내용이 같은 토큰이 되는지 검증"""
        register_trace_token(7, REAL_NAME, _FINGERPRINT)
        with tempfile.TemporaryDirectory() as tmp:
            first = install_encode_trace_log(tmp)
            try:
                _emit(_parts(("sec", 1.0)))
            finally:
                remove_encode_trace_log(first)
            second = install_encode_trace_log(tmp)
            try:
                _emit(_parts(("sec", 1.0)))
            finally:
                remove_encode_trace_log(second)
            tokens = [
                line.split('v="', 1)[1].split('"', 1)[0]
                for line in _read(second.path).splitlines()
            ]
            self.assertEqual(len(tokens), 2)
            self.assertEqual(tokens[0], tokens[1])
            self.assertEqual(tokens[0], _TOKEN)

    def test_token_state_failure_rolls_back_the_install(self) -> None:
        """토큰 상태를 준비하지 못하면 핸들러를 붙이지 않고 로거 상태도 바꾸지 않는지 검증"""
        previous_level = LOGGER.level
        previous_propagate = LOGGER.propagate
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                trace_tokens_module.TRACE_TOKENS, "configure_state", side_effect=[OSError("state"), None]
            ):
                session = install_encode_trace_log(tmp)
            self.assertIsNone(session.handler)
            self.assertFalse(trace_log_installed())
            self.assertIsNone(trace_log_module._installed_handler)
            self.assertEqual(LOGGER.level, previous_level)
            self.assertEqual(LOGGER.propagate, previous_propagate)
            retry = install_encode_trace_log(tmp)
            try:
                self.assertIsNotNone(retry.handler)
            finally:
                remove_encode_trace_log(retry)

    def test_undecodable_token_state_does_not_break_install(self) -> None:
        """UTF-8로 풀 수 없는 토큰 상태 파일이 있어도 설치가 끝나고 손상 파일이 보존되는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "encode_trace_tokens.json")
            with open(state_path, "wb") as handle:
                handle.write(b"\xff\xfe\x00")
            session = install_encode_trace_log(tmp)
            try:
                self.assertIsNotNone(session.handler)
                self.assertTrue(trace_log_installed())
                self.assertTrue(any(".corrupt-" in name for name in os.listdir(tmp)))
            finally:
                remove_encode_trace_log(session)
            self.assertFalse(trace_log_installed())

    def test_cleanup_removes_handler_and_restores_level_and_propagation(self) -> None:
        """정리하면 핸들러가 떨어지고 로거 레벨과 전파 값이 설치 전으로 돌아가는지 검증"""
        original_level = LOGGER.level
        original_propagate = LOGGER.propagate
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp)
            self.assertEqual(LOGGER.level, logging.DEBUG)
            self.assertFalse(LOGGER.propagate)
            self.assertEqual(session.previous_level, original_level)
            remove_encode_trace_log(session)
            remove_encode_trace_log(session)
        self.assertEqual(LOGGER.level, original_level)
        self.assertEqual(LOGGER.propagate, original_propagate)
        self.assertEqual(
            [h for h in LOGGER.handlers if h.get_name() == ENCODE_TRACE_HANDLER_NAME], []
        )
        remove_encode_trace_log(None)

    def test_developer_mode_keeps_propagation_for_the_dev_log(self) -> None:
        """개발자 모드에서는 기존 dev.log 기록을 위해 전파를 막지 않는지 검증"""
        original_propagate = LOGGER.propagate
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp, developer_mode=True)
            try:
                self.assertEqual(LOGGER.propagate, original_propagate)
            finally:
                remove_encode_trace_log(session)
        self.assertEqual(LOGGER.propagate, original_propagate)

    def test_rotation_uses_its_own_cap(self) -> None:
        """추적 로그가 3MB, 백업 3개 상수로 자체 순환하는지 검증"""
        self.assertEqual(ENCODE_TRACE_MAX_BYTES, 3 * 1024 * 1024)
        self.assertEqual(ENCODE_TRACE_BACKUP_COUNT, 3)
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp)
            try:
                self.assertIsNotNone(session.handler)
                assert session.handler is not None
                self.assertEqual(session.handler.maxBytes, ENCODE_TRACE_MAX_BYTES)
                self.assertEqual(session.handler.backupCount, ENCODE_TRACE_BACKUP_COUNT)
            finally:
                remove_encode_trace_log(session)

    def test_unregistered_name_uses_a_keyed_fallback_and_never_appears(self) -> None:
        """등록하지 않은 이름은 무작위 키 HMAC 토큰으로만 남고 파일에 이름이 닿지 않는지 검증"""
        unregistered = "unregistered_clip.mp4"
        parts = TraceParts(
            batch_id=9, filename=unregistered, stage="item", event="start", fields=((("sec", 1.0)),)
        )
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp)
            try:
                _emit(parts)
            finally:
                remove_encode_trace_log(session)
            text = _read(session.path)
            self.assertNotIn(unregistered, text)
            self.assertNotIn("unregistered_clip", text)
            self.assertIn(f'v="{fallback_token(unregistered)}"', text)


class TraceFileHandlerTests(unittest.TestCase):
    """추적 파일 핸들러의 다중 인스턴스 직렬화, 순환 상한, 쓰기 실패 조용한 비활성화 검증"""

    def test_two_handler_instances_do_not_interleave_partial_lines(self) -> None:
        """한 핸들러가 줄을 반씩 쓰는 동안 다른 핸들러가 끼어들지 못하는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            path = trace_path(tmp)
            first = _create_handler(path, _TOKENS)
            second = _create_handler(path, _TOKENS)
            assert first is not None
            assert second is not None
            self.addCleanup(first.close)
            self.addCleanup(second.close)
            first_record = _record(_parts(("sec", 1.0), ("encoder", "libx265")))
            second_record = _record(_parts(("sec", 2.0), ("encoder", "libx264")))
            expected_first = EncodeTraceFormatter(_TOKENS).format(first_record)
            expected_second = EncodeTraceFormatter(_TOKENS).format(second_record)
            entered = threading.Event()
            release = threading.Event()

            class _SplittingStream:
                def __init__(self, inner: TextIO) -> None:
                    self._inner = inner

                def write(self, text: str) -> int:
                    middle = max(1, len(text) // 2)
                    self._inner.write(text[:middle])
                    self._inner.flush()
                    entered.set()
                    release.wait(2.0)
                    self._inner.write(text[middle:])
                    return len(text)

                def __getattr__(self, name: str) -> object:
                    return getattr(self._inner, name)

            first_open = first._open
            second_opened = threading.Event()
            second_open = second._open

            def open_second() -> TextIO:
                second_opened.set()
                return second_open()

            errors: list[BaseException] = []

            def emit_first() -> None:
                try:
                    first.handle(first_record)
                except BaseException as error:
                    errors.append(error)

            def emit_second() -> None:
                try:
                    second.handle(second_record)
                except BaseException as error:
                    errors.append(error)

            with (
                mock.patch.object(first, "_open", side_effect=lambda: _SplittingStream(first_open())),
                mock.patch.object(second, "_open", side_effect=open_second),
            ):
                thread_a = threading.Thread(target=emit_first)
                thread_b = threading.Thread(target=emit_second)
                thread_a.start()
                self.assertTrue(entered.wait(2.0))
                thread_b.start()
                self.assertFalse(second_opened.wait(0.2))
                release.set()
                thread_a.join(2.0)
                thread_b.join(2.0)
            self.assertEqual(errors, [])
            with open(path, encoding="utf-8") as handle:
                lines = handle.read().splitlines()
            self.assertEqual(lines, [expected_first, expected_second])

    def test_rotation_keeps_backup_cap_and_complete_lines(self) -> None:
        """작은 상한의 순환 핸들러도 백업 수를 지키고 완전한 줄만 남기는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            path = trace_path(tmp)
            handler = EncodeTraceFileHandler(path, maxBytes=220, backupCount=2)
            self.addCleanup(handler.close)
            handler.setFormatter(EncodeTraceFormatter(_TOKENS))
            handler.addFilter(EncodeTraceFilter())
            for index in range(8):
                handler.handle(_record(_parts(("sec", float(index)), ("encoder", "libx265"))))
            names = sorted(os.listdir(tmp))
            self.assertIn("encode_trace.log", names)
            self.assertIn("encode_trace.log.1", names)
            self.assertNotIn("encode_trace.log.3", names)
            self.assertLessEqual(len(names), 3)
            for name in names:
                with open(os.path.join(tmp, name), encoding="utf-8") as handle:
                    for line in handle.read().splitlines():
                        self.assertTrue(line.startswith("[인코딩 추적] "))
                        self.assertEqual(line.count("encoder="), 1)

    def test_unwritable_open_disables_handler_without_stderr_traceback(self) -> None:
        """열기가 OSError로 실패하면 한 번만 시도하고 조용히 멈춰 stderr 트레이스백이 없는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            handler = _create_handler(trace_path(tmp), _TOKENS)
            assert handler is not None
            self.addCleanup(handler.close)
            attempts: list[int] = []

            def fail_open() -> TextIO:
                attempts.append(1)
                raise OSError("disk full")

            stderr = io.StringIO()
            with mock.patch.object(handler, "_open", side_effect=fail_open), contextlib.redirect_stderr(stderr):
                for _ in range(4):
                    handler.handle(_record(_parts(("sec", 1.0))))
            self.assertEqual(len(attempts), 1)
            self.assertTrue(handler._write_failed)
            self.assertEqual(stderr.getvalue(), "")

    def test_path_becoming_unwritable_after_setup_sends_nothing_to_stderr(self) -> None:
        """설치 뒤 로그 경로가 쓰기 불가 폴더로 바뀌어도 기록마다 stderr 트레이스백을 내지 않는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp)
            self.assertIsNotNone(session.handler)
            try:
                os.mkdir(session.path)
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    for _ in range(3):
                        _emit(_parts(("sec", 1.0)))
                self.assertEqual(stderr.getvalue(), "")
                assert isinstance(session.handler, EncodeTraceFileHandler)
                self.assertTrue(session.handler._write_failed)
            finally:
                remove_encode_trace_log(session)

    def _assert_write_error_disables_handler(self, error: Exception) -> None:
        """지정한 예외를 내는 스트림에 기록해 조용히 비활성화되고 스트림을 닫는지 확인"""
        with tempfile.TemporaryDirectory() as tmp:
            handler = _create_handler(trace_path(tmp), _TOKENS)
            assert handler is not None
            self.addCleanup(handler.close)
            attempts: list[int] = []
            closed: list[bool] = []

            class _FailingStream:
                def write(self, _text: str) -> int:
                    attempts.append(1)
                    raise error

                def flush(self) -> None:
                    pass

                def seek(self, _offset: int, _whence: int = 0) -> int:
                    return 0

                def tell(self) -> int:
                    return 0

                def close(self) -> None:
                    closed.append(True)

            stream = _FailingStream()
            stderr = io.StringIO()
            with (
                mock.patch.object(handler, "_open", side_effect=lambda: stream),
                contextlib.redirect_stderr(stderr),
            ):
                for _ in range(3):
                    handler.handle(_record(_parts(("sec", 1.0))))
            self.assertEqual(len(attempts), 1)
            self.assertTrue(handler._write_failed)
            self.assertIsNone(handler.stream)
            self.assertEqual(closed, [True])
            self.assertEqual(stderr.getvalue(), "")

    def test_write_value_error_and_unicode_error_disable_handler_quietly(self) -> None:
        """스트림 쓰기가 ValueError나 UnicodeEncodeError를 내도 전파하지 않고 스트림을 닫으며 재시도하지 않는지 검증"""
        for error in (ValueError("bad write"), UnicodeEncodeError("ascii", "가", 0, 1, "bad")):
            with self.subTest(error=type(error).__name__):
                self._assert_write_error_disables_handler(error)

    def test_cross_process_lock_blocks_until_release(self) -> None:
        """다른 프로세스가 같은 추적 로그 잠금을 잡을 때 해제 전에는 얻지 못하고 해제 뒤에 얻는지 검증"""
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        script = (
            "import sys\n"
            "from src.core.diagnostics.encode_trace_locks import trace_log_lock\n"
            "path = sys.argv[1]\n"
            "print('ready', flush=True)\n"
            "with trace_log_lock(path):\n"
            "    print('acquired', flush=True)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = trace_path(tmp)
            with trace_log_lock(lock_path):
                child = subprocess.Popen(
                    [sys.executable, "-c", script, lock_path],
                    cwd=root,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )

                def stop_child() -> None:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=5.0)

                self.addCleanup(stop_child)
                assert child.stdout is not None
                self.assertEqual(child.stdout.readline().strip(), "ready")
                with self.assertRaises(subprocess.TimeoutExpired):
                    child.wait(timeout=0.5)
            remaining, stderr = child.communicate(timeout=10.0)
            self.assertEqual((remaining or "").strip(), "acquired", msg=stderr or "")
            self.assertEqual(child.returncode, 0)


    def _hold_lock_in_child(self, lock_path: str) -> subprocess.Popen[str]:
        """다른 프로세스가 추적 로그 잠금을 쥐고 표준 입력이 닫힐 때까지 놓지 않게 함"""
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
        script = (
            "import sys\n"
            "from src.core.diagnostics.encode_trace_locks import trace_log_lock\n"
            "with trace_log_lock(sys.argv[1], 30.0):\n"
            "    print('held', flush=True)\n"
            "    sys.stdin.read()\n"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", script, lock_path],
            cwd=root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        def stop_child() -> None:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5.0)

        self.addCleanup(stop_child)
        assert child.stdout is not None
        self.assertEqual(child.stdout.readline().strip(), "held")
        return child

    def test_lock_wait_is_bounded_in_process_and_across_processes(self) -> None:
        """잠금을 쥔 스레드나 다른 프로세스가 놓지 않아도 기한 뒤 TraceLockTimeoutError로 돌아오는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = trace_path(tmp)
            with trace_log_lock(lock_path):
                started = time.monotonic()
                with self.assertRaises(TraceLockTimeoutError), trace_log_lock(lock_path, 0.05):
                    pass
                self.assertLess(time.monotonic() - started, 5.0)
            child = self._hold_lock_in_child(lock_path)
            assert child.stdin is not None
            started = time.monotonic()
            with self.assertRaises(TraceLockTimeoutError), trace_log_lock(lock_path, 0.2):
                pass
            self.assertLess(time.monotonic() - started, 5.0)
            child.stdin.close()
            child.wait(timeout=10.0)
            with trace_log_lock(lock_path, 5.0):
                pass

    def test_posix_lock_polls_until_free_and_times_out_at_the_deadline(self) -> None:
        """POSIX 잠금이 풀릴 때까지 다시 시도하다 얻고, 기한이 지나면 TraceLockTimeoutError를 내는지 검증"""

        class _FakeFcntl:
            LOCK_EX = 2
            LOCK_NB = 4

            def __init__(self, busy_calls: int) -> None:
                self.busy_calls = busy_calls
                self.calls = 0

            def flock(self, _descriptor: int, _operation: int) -> None:
                self.calls += 1
                if self.calls <= self.busy_calls:
                    raise BlockingIOError

        freeing = _FakeFcntl(busy_calls=2)
        with mock.patch.object(trace_locks_module.importlib, "import_module", return_value=freeing):
            trace_locks_module._acquire_posix_lock(0, time.monotonic() + 5.0)
        self.assertEqual(freeing.calls, 3)
        stuck = _FakeFcntl(busy_calls=10**9)
        with (
            mock.patch.object(trace_locks_module.importlib, "import_module", return_value=stuck),
            self.assertRaises(TraceLockTimeoutError),
        ):
            trace_locks_module._acquire_posix_lock(0, time.monotonic() + 0.05)

    def test_stalled_lock_holder_drops_records_without_blocking_or_disabling_the_handler(self) -> None:
        """다른 앱이 잠금을 쥐고 멈추면 기록 호출이 기한 뒤 돌아오고, 잠시 줄만 버린 뒤 다시 기록하는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            handler = _create_handler(trace_path(tmp), _TOKENS)
            assert handler is not None
            self.addCleanup(handler.close)
            child = self._hold_lock_in_child(handler.baseFilename)
            assert child.stdin is not None
            with mock.patch.object(trace_locks_module, "TRACE_LOCK_TIMEOUT_SEC", 0.2):
                started = time.monotonic()
                handler.handle(_record(_parts(("sec", 1.0))))
                self.assertLess(time.monotonic() - started, 5.0)
            self.assertFalse(handler._write_failed)
            # - 물러나는 동안에는 잠금을 다시 기다리지 않고 바로 버림
            with mock.patch.object(trace_locks_module, "trace_log_lock", side_effect=AssertionError("잠금을 기다림")):
                handler.handle(_record(_parts(("sec", 2.0))))
            child.stdin.close()
            child.wait(timeout=10.0)
            self.assertFalse(os.path.exists(handler.baseFilename))
            handler._lock_retry_after = 0.0
            handler.handle(_record(_parts(("sec", 3.0))))
            text = _read(handler.baseFilename)
            self.assertIn("sec=3.00", text)
            self.assertNotIn("sec=1.00", text)
            self.assertNotIn("sec=2.00", text)


class _CollectingHandler(logging.Handler):
    """루트로 전파된 레코드 메시지를 모으는 테스트 핸들러"""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


class PrivacyTests(unittest.TestCase):
    """개발자 모드가 꺼진 상태에서 원본 이름이 다른 기록지로 새지 않는지 검증"""

    def test_raw_lines_do_not_reach_root_handlers_without_developer_mode(self) -> None:
        """개발자 모드 꺼짐이면 DEBUG 추적 줄이 루트 핸들러에 닿지 않는지 검증"""
        collector = _CollectingHandler()
        root = logging.getLogger("src")
        root.addHandler(collector)
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp)
            try:
                _emit(_parts(("sec", 1.0)))
            finally:
                remove_encode_trace_log(session)
            self.assertEqual(collector.messages, [])
            self.assertNotIn(REAL_NAME, _read(session.path))
        root.removeHandler(collector)

    def test_developer_mode_still_propagates_raw_lines(self) -> None:
        """개발자 모드에서는 기존대로 원본 줄이 루트 핸들러로 전파되는지 검증"""
        collector = _CollectingHandler()
        root = logging.getLogger("src")
        root.addHandler(collector)
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp, developer_mode=True)
            try:
                _emit(_parts(("sec", 1.0)))
            finally:
                remove_encode_trace_log(session)
            self.assertEqual(len(collector.messages), 1)
            self.assertIn(REAL_NAME, collector.messages[0])
        root.removeHandler(collector)


class RuntimeIntegrationTests(unittest.TestCase):
    """진단 런타임의 설정 스위치와 정리 연결 검증"""

    def tearDown(self) -> None:
        for handler in list(LOGGER.handlers):
            if handler.get_name() == ENCODE_TRACE_HANDLER_NAME:
                LOGGER.removeHandler(handler)
                handler.close()

    def test_setting_off_creates_no_trace_file(self) -> None:
        """설정이 꺼져 있으면 추적 로그 파일을 만들지 않는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            runtime = start_diagnostics(directory=tmp, now=_WHEN, pid=9871)
            try:
                self.assertIsNone(runtime.encode_trace)
                self.assertFalse(os.path.exists(trace_path(tmp)))
                self.assertFalse(os.path.exists(os.path.join(tmp, ".encode_trace_salt")))
            finally:
                shutdown_diagnostics(runtime, now=_WHEN)

    def test_setting_on_installs_and_shutdown_removes_the_handler(self) -> None:
        """설정이 켜져 있으면 설치하고 종료 정리에서 핸들러를 떼는지 검증"""
        original_level = LOGGER.level
        original_propagate = LOGGER.propagate
        with tempfile.TemporaryDirectory() as tmp:
            runtime = start_diagnostics(
                directory=tmp, encode_trace_keep=True, now=_WHEN, pid=9872
            )
            self.assertIsNotNone(runtime.encode_trace)
            self.assertTrue(
                any(
                    handler.get_name() == ENCODE_TRACE_HANDLER_NAME
                    for handler in LOGGER.handlers
                )
            )
            shutdown_diagnostics(runtime, now=_WHEN)
        self.assertEqual(LOGGER.level, original_level)
        self.assertEqual(LOGGER.propagate, original_propagate)
        self.assertFalse(
            any(
                handler.get_name() == ENCODE_TRACE_HANDLER_NAME for handler in LOGGER.handlers
            )
        )

    def test_developer_mode_without_preservation_does_not_read_fingerprints(self) -> None:
        """개발자 모드에서 보존이 꺼져 있으면 내용 토큰 등록이 원본 지문을 읽지 않는지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            runtime = start_diagnostics(
                directory=tmp, developer_mode=True, encode_trace_keep=False, now=_WHEN, pid=9873
            )
            try:
                self.assertIsNone(runtime.encode_trace)
                self.assertFalse(
                    any(
                        handler.get_name() == ENCODE_TRACE_HANDLER_NAME
                        for handler in LOGGER.handlers
                    )
                )
                with mock.patch("src.service.encode.encode_trace.compute_fingerprint") as fingerprint:
                    register_content_token(
                        77, r"C:\media\dev_mode_clip.mp4", "sub/dev_mode_clip.mp4", 10
                    )
                    register_item_trace(
                        77, r"C:\media\dev_mode_item.mp4", "sub/dev_mode_item.mp4", 10
                    )
                fingerprint.assert_not_called()
            finally:
                shutdown_diagnostics(runtime, now=_WHEN)


class ProducerEndToEndTests(unittest.TestCase):
    """실제 추적 생산자가 보존 로그에 토큰 줄만 남기는지 검증"""

    def tearDown(self) -> None:
        for handler in list(LOGGER.handlers):
            if handler.get_name() == ENCODE_TRACE_HANDLER_NAME:
                LOGGER.removeHandler(handler)
                handler.close()

    def test_real_producer_lines_are_written_without_name_or_path(self) -> None:
        """설치한 핸들러에 trace, trace_stage, RemainingTrace 줄이 토큰으로 남는지 검증"""
        source = r"C:\media\sample_folder\sample_video_01.mp4"
        logical = "sample_folder/sample_video_01.mp4"
        register_identity(source, logical)
        register_trace_token(11, logical, _FINGERPRINT)
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp)
            try:
                trace(11, identity_of(source), "item", event="start", path=source, quality=27.0)
                with trace_stage(11, identity_of(source), "main_encode"):
                    pass
                RemainingTrace().feed(
                    11,
                    clock=lambda: 100.0,
                    elapsed=12.0,
                    fraction=0.5,
                    batch_rate=1.2,
                    remaining="4분 남음",
                    items={source: (1.1, 120.0)},
                )
            finally:
                remove_encode_trace_log(session)
            text = _read(session.path)
        lines = text.splitlines()
        token = _TOKEN
        self.assertEqual(len(lines), 4)
        for line in lines[:3]:
            self.assertIn(f'v="{token}"', line)
        self.assertIn("stage=item ev=start", lines[0])
        self.assertIn("quality=27.000", lines[0])
        self.assertIn("stage=main_encode ev=end", lines[2])
        self.assertIn(f"v1={token}", lines[3])
        self.assertIn("v1_rate=1.100", lines[3])
        self.assertIn("v1_remain=120.000", lines[3])
        self.assertNotIn("sample_video", text)
        self.assertNotIn("sample_folder", text)
        self.assertNotIn("media", text)
        self.assertNotIn("C:", text)
        self.assertNotIn("남음", text)


class ReplayFieldEndToEndTests(unittest.TestCase):
    """재생 시험 도구가 쓰는 필드가 보존 로그에만 수치로 남는지 검증"""

    def tearDown(self) -> None:
        for handler in list(LOGGER.handlers):
            if handler.get_name() == ENCODE_TRACE_HANDLER_NAME:
                LOGGER.removeHandler(handler)
                handler.close()

    def test_item_and_batch_start_lines_carry_replay_fields_without_free_text(self) -> None:
        """항목/배치 시작 줄이 t, fps, crop_size, speed_factor를 담고 이름, 경로, 필터는 담지 않는지 검증"""
        source = r"C:\media\sample_folder\sample_video_01.mp4"
        with tempfile.TemporaryDirectory() as tmp:
            session = install_encode_trace_log(tmp)
            try:
                fields = item_start_fields(
                    path=source,
                    purpose="saving",
                    quality=22.0,
                    fps=29.97,
                    baseline_quality=22.0,
                    precise_tune=False,
                    duration_sec=600.0,
                    source_bytes=1024,
                    source_width=1920,
                    source_height=1080,
                    output_size=None,
                    scale_filter="scale=1600:900",
                    crop_filter="crop=508:900:4:0",
                    maxrate_kbps=None,
                    target_kbps=None,
                    manual_downscale=False,
                    downscale_decision="",
                    designation=False,
                )
                trace(21, identity_of(source), "item", event="start", **fields)
                trace_batch_start(
                    21, encoder="libx265", workers=2, speed_factor=1.5, precise_mode="off",
                    vmaf_min=95.0, ssim_min=0.99, delta_max=6.0, budget_sec=180.0,
                    early_margin=1.2, result_policy="separate", name_conflict="number",
                    priority="normal", targets=3, resumed=False,
                )
            finally:
                remove_encode_trace_log(session)
            text = _read(session.path)
        lines = text.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("t=", lines[0])
        self.assertIn("fps=29.970", lines[0])
        self.assertIn("crop_size=508x900", lines[0])
        self.assertIn("speed_factor=1.500", lines[1])
        self.assertIn("stage=batch ev=start", lines[1])
        for line in lines:
            self.assertNotIn("sample", line)
            self.assertNotIn("C:", line)
            self.assertNotIn("media", line)
            self.assertNotIn("crop=", line)
            self.assertNotIn("scale_filter=", line)
        self.assertIn("encoder=libx265", lines[1])
        self.assertNotIn("crop=508", text)
        self.assertNotIn("scale=1600", text)

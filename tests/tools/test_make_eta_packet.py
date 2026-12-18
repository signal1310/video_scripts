"""추적 로그를 재생 패킷으로 바꾸는 스크립트 검증: 구간, 항목 id, 화면 값, 토큰 비노출

- 보존 로그 줄은 실제 포맷터(`format_trace_parts`)로 고정 등록부를 써서 만듬
- 만든 패킷을 `normalise_packet`과 `replay_batch`에 그대로 넣어 시험 도구 호환을 확인
"""

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from scripts.make_eta_packet import PACKET_VERSION, _parse_float, _parse_size, convert_lines
from scripts.replay_encode_eta_replay import (
    batch_speed_factor,
    normalise_packet,
    replay_batch,
)

from src.core.diagnostics.encode_trace_log import (
    TraceParts,
    format_trace_parts,
)
from src.core.diagnostics.encode_trace_tokens import TraceTokenRegistry

TOKENS = TraceTokenRegistry()
_AT = 1_700_000_000.0


def _line(
    batch_id: int,
    filename: str,
    stage: str,
    event: str = "info",
    t: float | None = 0.0,
    **fields: object,
) -> str:
    """실제 포맷터로 추적 한 줄을 만듦. t가 None이면 시각 없는 예전 형식 줄"""
    parts = TraceParts(
        batch_id=batch_id,
        filename=filename,
        stage=stage,
        event=event,
        fields=tuple(fields.items()),
    )
    return format_trace_parts(parts, TOKENS, t, _AT)


def _item_fields(duration: float, *, precise_tune: bool = False) -> dict[str, object]:
    """항목 시작 줄의 계획 입력"""
    return {
        "quality": 22.0,
        "fps": 30.0,
        "precise_tune": precise_tune,
        "duration_sec": duration,
        "source_res": "1920x1080",
        "output_size": "1280x720",
        "crop_size": None,
    }


def _lines() -> list[str]:
    """두 항목 배치와 일시중지, 시각 없는 줄, 두 번째 배치를 담은 로그"""
    return [
        _line(78, "-", "batch", "start", 0.0, encoder="hevc_nvenc", workers=2, speed_factor=12.0, budget_sec=120.0),
        _line(78, "a.mp4", "item", "start", 0.5, **_item_fields(600.0)),
        _line(78, "b.mp4", "item", "start", 0.6, **_item_fields(300.0, precise_tune=True)),
        _line(78, "a.mp4", "main_encode", "start", 2.0, attempt=1),
        _line(78, "b.mp4", "main_encode", "start", 2.2, attempt=1),
        # - 본 인코딩 1.5초 뒤라 준비 조건(20초)을 못 넘어 화면 값은 비움
        _line(
            78,
            "-",
            "remaining",
            t=3.5,
            sec=3.5,
            fraction=0.01,
            smooth_sec=200.0,
            raw_sec=190.0,
            v1="a.mp4",
            v1_rate=2.5,
            v1_remain=400.0,
        ),
        _line(78, "-", "remaining", t=30.0, sec=29.5, fraction=0.25, smooth_sec=120.0, raw_sec=110.0),
        _line(78, "-", "control", t=50.0, action="pause_all"),
        _line(78, "-", "control", t=70.0, action="resume_all"),
        _line(78, "-", "remaining", t=71.0, sec=69.5, fraction=0.6, smooth_sec=80.0, raw_sec=75.0),
        _line(78, "a.mp4", "progress", t=72.0, pos=400.0, speed=2.5),
        _line(78, "-", "progress", t=None, pos=410.0, speed=2.5),
        _line(78, "a.mp4", "item", "end", 90.0, sec=40.0, end="done"),
        _line(78, "b.mp4", "item", "end", 95.0, sec=50.0, end="done"),
        _line(78, "-", "batch", "end", 100.0, sec=99.0, end="ok"),
        _line(81, "-", "batch", "start", 0.0, encoder="hevc_nvenc", workers=1, budget_sec=120.0),
        _line(81, "c.mp4", "item", "start", 0.5, **_item_fields(120.0)),
        _line(81, "-", "batch", "end", 20.0, sec=20.0, end="ok"),
    ]


class ConvertTests(unittest.TestCase):
    """패킷 구간, 계획 항목, 사건 시각, 토큰 비노출 검증"""

    def _converted(self) -> tuple[list[dict[str, Any]], int]:
        return convert_lines(_lines())

    def test_each_batch_start_opens_a_new_segment(self) -> None:
        batches, skipped = self._converted()
        self.assertEqual([batch["batch"] for batch in batches], [78, 81])
        self.assertEqual(skipped, 1)

    def test_plan_items_follow_first_item_start_order(self) -> None:
        batches, _skipped = self._converted()
        plan = batches[0]["plan_in_submission_order"]
        assert isinstance(plan, list)
        self.assertEqual([item["id"] for item in plan], [1, 2])
        self.assertEqual(plan[0]["source_duration_sec"], 600.0)
        self.assertEqual(plan[0]["source_width"], 1920)
        self.assertEqual(plan[0]["source_height"], 1080)
        self.assertEqual(plan[0]["output_size"], [1280, 720])
        self.assertIsNone(plan[0]["crop_size"])
        self.assertFalse(plan[0]["precise_tune"])
        self.assertTrue(plan[1]["precise_tune"])
        self.assertEqual(plan[0]["fps"], 30.0)
        self.assertEqual(plan[0]["quality"], 22.0)

    def test_events_use_segment_relative_time_and_item_ids(self) -> None:
        batches, _skipped = self._converted()
        events = batches[0]["events"]
        assert isinstance(events, list)
        self.assertEqual(events[0]["t"], 0.0)
        main = next(event for event in events if event["stage"] == "main_encode")
        self.assertEqual(main["t"], 2.0)
        self.assertEqual(main["id"], 1)
        second_main = [event for event in events if event["stage"] == "main_encode"][1]
        self.assertEqual(second_main["id"], 2)
        second = batches[1]["plan_in_submission_order"]
        assert isinstance(second, list)
        self.assertEqual([item["id"] for item in second], [1])

    def test_display_sec_is_gated_by_estimate_ready(self) -> None:
        batches, _skipped = self._converted()
        events = batches[0]["events"]
        remaining = [event for event in events if event["stage"] == "remaining"]
        self.assertIsNone(remaining[0]["display_sec"])
        self.assertEqual(remaining[1]["display_sec"], 120.0)
        self.assertEqual(remaining[2]["display_sec"], 80.0)
        self.assertEqual(remaining[1]["smooth_sec"], 120.0)

    def test_packet_never_contains_the_token_or_its_prefix(self) -> None:
        batches, _skipped = self._converted()
        text = json.dumps({"version": PACKET_VERSION, "batches": batches}, ensure_ascii=False)
        self.assertNotIn("f-", text)
        self.assertNotIn("a.mp4", text)
        self.assertNotRegex(text, r"\d{4}-\d{2}-\d{2}")

    def test_identity_fields_are_not_copied_as_values(self) -> None:
        batches, _skipped = self._converted()
        events = batches[0]["events"]
        remaining = next(event for event in events if event["stage"] == "remaining")
        self.assertNotIn("v1_rate", remaining)
        self.assertNotIn("v", remaining)


class InterleavedBatchTests(unittest.TestCase):
    """앱 둘의 줄이 섞여도 배치 번호별로 구간이 갈리는지 검증"""

    def test_interleaved_batches_keep_their_own_events_and_items(self) -> None:
        lines = [
            _line(10, "-", "batch", "start", 0.0, workers=1),
            _line(20, "-", "batch", "start", 100.0, workers=2),
            _line(10, "a.mp4", "item", "start", 5.0, **_item_fields(60.0)),
            _line(20, "b.mp4", "item", "start", 105.0, **_item_fields(90.0)),
            _line(10, "a.mp4", "main_encode", "start", 8.0, attempt=1),
            _line(20, "b.mp4", "main_encode", "start", 110.0, attempt=1),
            _line(10, "-", "batch", "end", 30.0, sec=30.0, end="ok"),
            _line(20, "-", "batch", "end", 150.0, sec=50.0, end="ok"),
        ]
        batches, _skipped = convert_lines(lines)
        self.assertEqual([batch["batch"] for batch in batches], [10, 20])
        first, second = batches
        self.assertEqual([item["source_duration_sec"] for item in first["plan_in_submission_order"]], [60.0])
        self.assertEqual([item["source_duration_sec"] for item in second["plan_in_submission_order"]], [90.0])
        self.assertEqual([event["t"] for event in first["events"]], [0.0, 5.0, 8.0, 30.0])
        self.assertEqual([event["t"] for event in second["events"]], [0.0, 5.0, 10.0, 50.0])

    def test_lines_without_a_batch_number_or_open_batch_are_dropped(self) -> None:
        lines = [
            '[인코딩 추적] t=1.000 v="-" stage=batch ev=start workers=1',
            _line(30, "a.mp4", "item", "start", 1.0, **_item_fields(60.0)),
            _line(40, "-", "batch", "start", 0.0),
        ]
        batches, _skipped = convert_lines(lines)
        self.assertEqual([batch["batch"] for batch in batches], [40])
        self.assertEqual(len(batches[0]["events"]), 1)


class HostileTraceLineTests(unittest.TestCase):
    """손상되거나 오래된 로그의 경로와 비유한 수치가 패킷에 닿지 않는지 검증"""

    def test_stage_and_event_names_must_be_plain_tokens(self) -> None:
        lines = [
            _line(78, "-", "batch", "start", 0.0, workers=1),
            '[인코딩 추적] b=78 t=1.000 v="-" stage=clip.mp4 ev=C:\\media\\clip.mp4 workers=1',
            '[인코딩 추적] b=78 t=2.000 v="-" stage=item ev=C:\\media\\clip.mp4 workers=1',
        ]
        batches, _skipped = convert_lines(lines)
        events = batches[0]["events"]
        self.assertEqual(len(events), 1)
        text = json.dumps({"version": PACKET_VERSION, "batches": batches}, ensure_ascii=False)
        self.assertNotIn("clip.mp4", text)
        self.assertNotIn("media", text)

    def test_dynamic_field_names_must_be_plain_tokens(self) -> None:
        lines = [
            '[인코딩 추적] b=78 t=0.000 v="-" stage=batch ev=start '
            "sec_C:\\media\\clip.mp4=1.5 n_clip.mp4=2 sec_prep=1.5 n_done=3",
        ]
        batches, _skipped = convert_lines(lines)
        event = batches[0]["events"][0]
        self.assertEqual(event["sec_prep"], 1.5)
        self.assertEqual(event["n_done"], 3.0)
        text = json.dumps(batches, ensure_ascii=False)
        self.assertNotIn("clip.mp4", text)
        self.assertNotIn("media", text)

    def test_non_finite_numbers_do_not_crash(self) -> None:
        lines = [
            '[인코딩 추적] b=1e999 t=0.000 v="-" stage=batch ev=start workers=1',
            '[인코딩 추적] b=78 t=0.000 v="-" stage=batch ev=start workers=1e999 fps=1e999',
            '[인코딩 추적] b=78 t=1e999 v="-" stage=batch ev=info workers=1',
        ]
        batches, skipped = convert_lines(lines)
        self.assertEqual([batch["batch"] for batch in batches], [78])
        self.assertEqual(skipped, 1)
        event = batches[0]["events"][0]
        self.assertNotIn("workers", event)
        self.assertNotIn("fps", event)
        self.assertIsNone(_parse_float("1e999"))


class UnicodeDigitTests(unittest.TestCase):
    """숫자 토큰 파싱이 ASCII 숫자, 부호, 지수만 받고 Unicode 숫자를 거부하는지 검증"""

    def test_parse_float_accepts_only_ascii_numbers(self) -> None:
        self.assertEqual(_parse_float("12.5"), 12.5)
        self.assertEqual(_parse_float("-3"), -3.0)
        self.assertEqual(_parse_float("+1.5e2"), 150.0)
        for bad in ("١٢.٥", "１２.５", "١٢", "１２", "١٢e٢", "１２e２", "1_0", "nan", "inf"):
            self.assertIsNone(_parse_float(bad), msg=bad)

    def test_parse_size_accepts_only_ascii_digits(self) -> None:
        self.assertEqual(_parse_size("1920x1080"), [1920, 1080])
        for bad in (
            "١٩٢٠x١٠٨٠",
            "１９２０x１０８０",
            "1920x١٠٨٠",
            "1920x",
            "x1080",
            "0x1080",
            "+10x20",
        ):
            self.assertIsNone(_parse_size(bad), msg=bad)

    def test_parse_size_rejects_tokens_too_long_for_int_conversion(self) -> None:
        """자릿수가 큰 화소 크기 토큰은 예외 없이 None을 돌려주는지 검증"""
        huge = "1" * 5000
        self.assertIsNone(_parse_size(f"{huge}x2"))
        self.assertIsNone(_parse_size(f"2x{huge}"))

    def test_path_and_filename_enum_values_are_not_copied_into_the_packet(self) -> None:
        """오래된 만들어진 로그의 경로나 파일 이름 같은 고정 어휘 값은 패킷에서 빠지고 정상 어휘는 남는지 검증"""
        lines = [
            '[인코딩 추적] b=78 t=0.000 at=2026-12-12T09:00:00+09:00 v="-" '
            "stage=batch ev=start encoder=C:clip.mp4 purpose=saving workers=1",
            '[인코딩 추적] b=78 t=0.500 at=2026-12-12T09:00:01+09:00 v="f-0123456789ab" '
            "stage=item ev=start duration_sec=120 fps=30 quality=22 "
            r"source_res=C:\media\clip.mp4 codec=clip.mp4 output_size=1280x720 precise_tune=0",
            '[인코딩 추적] b=78 t=1.000 at=2026-12-12T09:00:02+09:00 v="f-0123456789ab" '
            "stage=item ev=end sec=1.0 end=ok",
        ]
        batches, _skipped = convert_lines(lines)
        batch = batches[0]
        events = batch["events"]
        assert isinstance(events, list)
        batch_start = next(event for event in events if event["stage"] == "batch")
        self.assertNotIn("encoder", batch_start)
        self.assertEqual(batch_start.get("purpose"), "saving")
        item_start = next(
            event for event in events if event["stage"] == "item" and event["event"] == "start"
        )
        self.assertNotIn("source_res", item_start)
        self.assertNotIn("codec", item_start)
        item_end = next(
            event for event in events if event["stage"] == "item" and event["event"] == "end"
        )
        self.assertEqual(item_end.get("end"), "ok")
        plan = batch["plan_in_submission_order"][0]
        self.assertEqual(plan["source_width"], 0)
        self.assertEqual(plan["source_height"], 0)
        self.assertEqual(plan["output_size"], [1280, 720])
        text = json.dumps({"version": PACKET_VERSION, "batches": batches}, ensure_ascii=False)
        self.assertNotIn("clip.mp4", text)
        self.assertNotIn("C:", text)
        self.assertNotIn("media", text)

    def test_unicode_digit_trace_tokens_are_skipped_or_ignored(self) -> None:
        """Unicode 숫자로 된 시각 토큰은 줄을 건너뛰고 수치 필드는 값을 비우는지 검증"""
        skipped_line = (
            '[인코딩 추적] b=78 t=０.５ at=2026-12-12T09:00:00+09:00 v="f-0123456789ab" '
            'stage=batch ev=start workers=1 speed_factor=8.0'
        )
        batches, skipped = convert_lines([skipped_line])
        self.assertEqual(batches, [])
        self.assertEqual(skipped, 1)
        lines = [
            '[인코딩 추적] b=78 t=0.000 at=2026-12-12T09:00:00+09:00 v="-" '
            "stage=batch ev=start workers=1 speed_factor=8.0",
            '[인코딩 추적] b=78 t=0.500 at=2026-12-12T09:00:01+09:00 v="f-0123456789ab" '
            "stage=item ev=start duration_sec=١٢٠ fps=３０ quality=２٢ "
            "source_res=١٩٢٠x١٠٨٠ output_size=１２８０x７２０ precise_tune=0",
        ]
        converted, skipped = convert_lines(lines)
        self.assertEqual(skipped, 0)
        plan = converted[0]["plan_in_submission_order"][0]
        self.assertEqual(plan["source_duration_sec"], 0.0)
        self.assertIsNone(plan["fps"])
        self.assertEqual(plan["quality"], 0.0)
        self.assertEqual(plan["source_width"], 0)
        self.assertEqual(plan["source_height"], 0)
        self.assertIsNone(plan["output_size"])


class HarnessTests(unittest.TestCase):
    """만든 패킷을 실제 시험 도구가 받아들이는지와 배속 기본값"""

    def _write_packet(self) -> tuple[str, list[dict[str, Any]]]:
        batches, _skipped = convert_lines(_lines())
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "packet.json"
        path.write_text(
            json.dumps({"version": PACKET_VERSION, "batches": batches}, ensure_ascii=False),
            encoding="utf-8",
        )
        return str(path), batches

    def test_normalise_and_replay_accept_the_generated_packet(self) -> None:
        path, batches = self._write_packet()
        normalised = normalise_packet(path)
        self.assertEqual([batch["batch"] for batch, _packed in normalised], [78, 81])
        batch, packed = normalised[0]
        self.assertEqual(batch_speed_factor(packed), 12.0)
        rows, end_sec, slots, _solo = replay_batch(batch, packed, batch_speed_factor(packed), 30.0)
        self.assertTrue(rows)
        self.assertEqual(slots, 2)
        # - 일시중지 20초를 뺀 80초에 배치 끝 사건이 있음
        self.assertEqual(end_sec, 80.0)
        self.assertEqual(len(batches), 2)

    def test_batch_speed_factor_falls_back_when_missing(self) -> None:
        packed: list[tuple[float, dict[str, Any]]] = [(0.0, {"stage": "batch", "event": "start", "workers": 1.0})]
        self.assertEqual(batch_speed_factor(packed), 8.0)


if __name__ == "__main__":
    unittest.main()

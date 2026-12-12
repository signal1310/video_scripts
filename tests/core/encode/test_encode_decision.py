"""결정 기록 모듈(encode_decision) 검증: JSON 왕복, 깨진 항목 건너뜀, 단계별 기록 근거 값"""

import json
import unittest

from src.core.encode.encode_decision import (
    CAUSE_EARLY_STOP,
    CAUSE_SIZE_OK,
    RESULT_DISCARD,
    RESULT_OK,
    STAGE_MAIN_ENCODE,
    STAGE_SIZE_TRIAL,
    DecisionRecord,
    appended_decisions_json,
    decision,
    decisions_from_json,
    decisions_to_json,
    gate_result,
    gate_values,
    main_encode_early_stop,
)
from src.core.encode.encode_gate import GateVerdict
from src.core.encode.encode_progress import EarlyStopHit


class TestDecisionJsonRoundTrip(unittest.TestCase):
    """저장 문자열과 기록 목록의 왕복"""

    def test_round_trip_keeps_order_and_value_types(self) -> None:
        """순서, 정수, 실수, 참/거짓, 문자열 형식이 저장과 읽기에서 그대로 유지됨"""
        records = [
            decision(STAGE_SIZE_TRIAL, RESULT_OK, CAUSE_SIZE_OK,
                     {"segments": 5, "ratio": 0.75, "exceeds": False, "metric": "vmaf"}),
            decision(STAGE_MAIN_ENCODE, RESULT_DISCARD, CAUSE_EARLY_STOP,
                     {"progress": 0.25, "estimate_bytes": 1300}),
        ]
        loaded = decisions_from_json(decisions_to_json(records))
        self.assertEqual([r.stage for r in loaded], [STAGE_SIZE_TRIAL, STAGE_MAIN_ENCODE])
        self.assertEqual(loaded[0].values, {"segments": 5, "ratio": 0.75, "exceeds": False, "metric": "vmaf"})
        self.assertIs(loaded[0].values["exceeds"], False)
        self.assertIsInstance(loaded[0].values["segments"], int)
        self.assertIsInstance(loaded[0].values["ratio"], float)
        self.assertEqual(loaded[1].values["estimate_bytes"], 1300)

    def test_none_empty_and_broken_json_return_empty_list(self) -> None:
        """None, 빈 문자열, 깨진 JSON, 목록이 아닌 JSON은 예외 없이 빈 목록"""
        for text in (None, "", "not json", "{\"stage\": 1}", "[1, 2]"):
            self.assertEqual(decisions_from_json(text), [])
        self.assertEqual(decisions_to_json(None), "[]")

    def test_bad_entries_are_skipped_and_good_entries_kept(self) -> None:
        """알 수 없는 키, 빠진 필수 키, 잘못된 값 형식의 항목만 건너뛰고 나머지는 순서대로 읽음"""
        payload = [
            {"stage": "precheck", "result": "skip", "cause": "no_disk_space", "values": {"free_bytes": 1}},
            {"stage": "precheck", "result": "skip", "cause": "x", "values": {}, "extra": 1},
            {"result": "skip"},
            {"stage": "precheck", "result": "skip", "values": {"bad": None}},
            {"stage": "precheck", "result": "skip", "values": {"bad": [1]}},
            {"stage": "precheck", "result": "skip", "values": [1]},
            "entry",
            {"stage": 1, "result": "skip"},
            {"stage": "placement", "result": "ok", "values": {"done": True}},
        ]
        loaded = decisions_from_json(json.dumps(payload))
        self.assertEqual([r.stage for r in loaded], ["precheck", "placement"])
        self.assertEqual(loaded[0].cause, "no_disk_space")
        self.assertEqual(loaded[1].values, {"done": True})

    def test_records_without_values_round_trip_empty_mapping(self) -> None:
        """근거 값이 없는 기록은 빈 사전으로 저장되고 읽힘"""
        loaded = decisions_from_json(decisions_to_json([DecisionRecord("placement", "ok", "placed")]))
        self.assertEqual(loaded, [decision("placement", "ok", "placed")])
        self.assertEqual(loaded[0].values, {})

    def test_appended_decisions_keeps_existing_records_before_new_ones(self) -> None:
        """기존 저장 문자열 뒤에 새 기록을 덧붙이고 기존 항목은 순서와 값을 그대로 유지"""
        first = decision(STAGE_SIZE_TRIAL, RESULT_OK, CAUSE_SIZE_OK, {"segments": 5})
        merged = appended_decisions_json(decisions_to_json([first]), DecisionRecord("placement", "ok", "placed"))
        loaded = decisions_from_json(merged)
        self.assertEqual([record.stage for record in loaded], [STAGE_SIZE_TRIAL, "placement"])
        self.assertEqual(loaded[0], first)
        self.assertEqual(appended_decisions_json(None, first), decisions_to_json([first]))


class TestDecisionBuilders(unittest.TestCase):
    """단계별 기록 생성 도우미"""

    def test_early_stop_carries_progress_estimate_and_margin(self) -> None:
        """조기 중단 기록은 진행 비율, 추정 크기, 여유 배수를 담음"""
        record = main_encode_early_stop(EarlyStopHit(progress=0.2, estimate_bytes=1500), 1.2)
        self.assertEqual(record.stage, STAGE_MAIN_ENCODE)
        self.assertEqual(record.result, RESULT_DISCARD)
        self.assertEqual(record.cause, CAUSE_EARLY_STOP)
        self.assertEqual(record.values, {"progress": 0.2, "estimate_bytes": 1500, "margin": 1.2})

    def test_gate_result_maps_pass_discard_and_fail(self) -> None:
        """게이트 판정이 통과, 폐기, 실패 결과 코드로 바뀜"""
        self.assertEqual(gate_result(GateVerdict.PASS), RESULT_OK)
        self.assertEqual(gate_result(GateVerdict.PASS_SURGE), RESULT_OK)
        self.assertEqual(gate_result(GateVerdict.DISCARD_LARGER), RESULT_DISCARD)
        self.assertEqual(gate_result(GateVerdict.FAIL_TAG), "fail")
        self.assertEqual(gate_result(GateVerdict.FAIL_INTEGRITY), "fail")

    def test_gate_values_include_ratio_and_skip_unknown_streams(self) -> None:
        """결과 크기, 기대 스트림 수, 태그 면제와 비율을 담고 스트림 수를 모르면 뺌"""
        values = gate_values(
            source_size=1000, output_bytes=400, stream_count=None, expected_streams=2, tag_exempt=True
        )
        self.assertEqual(values, {"output_bytes": 400, "expected_streams": 2, "tag_exempt": True, "ratio": 0.4})
        self.assertEqual(
            gate_values(source_size=0, output_bytes=5, stream_count=3, expected_streams=3, tag_exempt=False),
            {"output_bytes": 5, "expected_streams": 3, "tag_exempt": False, "streams": 3},
        )


if __name__ == "__main__":
    unittest.main()

"""완료 시각 예측 일반화 하네스 검증: 민감도 조건, 이탈 파일 예측, 판정, 합성 기기

- 패킷 파일 없이 합성 입력만 씀
- 스크립트의 순수 도우미만 부르고 main은 다루지 않음
"""

import json
import tempfile
import unittest
from pathlib import Path

from scripts import replay_encode_eta_analysis as analysis
from scripts.replay_encode_eta_analysis import (
    SyntheticItem,
    _loo_rows,
    _loo_summary,
    _passes,
    _perturb_conditions,
    _simulate_synthetic,
    _synthetic_solo_sec,
)
from scripts.replay_encode_eta_replay import normalise_packet

from src.core.encode.encode_eta_forecast import (
    ETA_FRAME_WEIGHT,
    ETA_OUTPUT_PIXEL_WEIGHT,
    ETA_SOURCE_PIXEL_WEIGHT,
    RateObservation,
)

BASE_WEIGHTS = (ETA_SOURCE_PIXEL_WEIGHT, ETA_OUTPUT_PIXEL_WEIGHT, ETA_FRAME_WEIGHT)
SYNTHETIC_ITEMS = (
    SyntheticItem("a", 120.0, 30.0, (1920, 1080), (1280, 720), False),
    SyntheticItem("b", 300.0, 30.0, (3840, 2160), (1920, 1080), False),
    SyntheticItem("c", 200.0, 30.0, (1920, 1080), (1920, 1080), True),
    SyntheticItem("d", 150.0, 30.0, (1280, 720), None, False),
)


class NormalisePacketTests(unittest.TestCase):
    """일시중지 구간 사건의 배치 경과 초 환산과 단조 증가 검증"""

    def _packed_times(self, events: list[dict[str, object]]) -> list[float]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "packet.json"
            path.write_text(json.dumps({"batches": [{"batch": 1, "events": events}]}), encoding="utf-8")
            batches = normalise_packet(str(path))
        _batch, packed = batches[0]
        return [at for at, _event in packed]

    def test_events_inside_a_pause_window_use_the_paused_clock(self) -> None:
        events: list[dict[str, object]] = [
            {"t": 100.0, "stage": "control", "action": "pause_all"},
            {"t": 110.0, "stage": "remaining", "display_sec": 5.0},
            {"t": 120.0, "stage": "control", "action": "resume_all"},
            {"t": 121.0, "stage": "remaining", "display_sec": 4.0},
        ]
        # - 110초 사건은 멈춘 동안이라 100초로, 121초 사건은 일시중지 20초를 뺀 101초로 옴
        self.assertEqual(self._packed_times(events), [100.0, 100.0, 100.0, 101.0])

    def test_a_second_pause_does_not_reset_the_first(self) -> None:
        events: list[dict[str, object]] = [
            {"t": 100.0, "stage": "control", "action": "pause_all"},
            {"t": 105.0, "stage": "control", "action": "pause_all"},
            {"t": 110.0, "stage": "control", "action": "resume_all"},
            {"t": 111.0, "stage": "remaining", "display_sec": 4.0},
        ]
        # - 두 번째 pause_all을 첫 일시중지 시작(100)으로 유지해 101초에서 다시 흐름
        self.assertEqual(self._packed_times(events), [100.0, 100.0, 100.0, 101.0])


class PerturbConditionTests(unittest.TestCase):
    """민감도 조건 목록이 요구한 11개를 세 계수, 프로파일, 기준, 슬롯 계수로 채우는지"""

    def test_condition_list_has_every_required_label(self) -> None:
        labels = [condition.label for condition in _perturb_conditions()]
        self.assertEqual(len(labels), 11)
        for name in ("source", "output", "frame"):
            for scale in ("x0.5", "x2"):
                self.assertIn(f"{name} {scale}", labels)
        self.assertIn("cpu-like synthetic", labels)
        self.assertIn("decode-heavy synthetic", labels)
        self.assertIn("unperturbed", labels)
        self.assertIn("slot factor 0.35", labels)
        self.assertIn("slot factor 0.7", labels)

    def test_scale_conditions_change_exactly_one_weight(self) -> None:
        by_label = {condition.label: condition for condition in _perturb_conditions()}
        self.assertEqual(
            by_label["source x0.5"].weights, (BASE_WEIGHTS[0] * 0.5, BASE_WEIGHTS[1], BASE_WEIGHTS[2])
        )
        self.assertEqual(
            by_label["output x2"].weights, (BASE_WEIGHTS[0], BASE_WEIGHTS[1] * 2.0, BASE_WEIGHTS[2])
        )
        self.assertEqual(
            by_label["frame x0.5"].weights, (BASE_WEIGHTS[0], BASE_WEIGHTS[1], BASE_WEIGHTS[2] * 0.5)
        )
        self.assertEqual(by_label["cpu-like synthetic"].weights, (0.0, 1.0, 0.0))
        self.assertEqual(by_label["decode-heavy synthetic"].weights, (0.8, 0.3, 10.23))
        self.assertEqual(by_label["unperturbed"].weights, BASE_WEIGHTS)
        self.assertEqual(by_label["slot factor 0.35"].weights, None)
        self.assertEqual(by_label["slot factor 0.35"].slot_factor, 0.35)


class PassRuleTests(unittest.TestCase):
    """화면 기준선보다 평균 오차와 완료 시각 흔들림이 모두 작아야 통과"""

    def test_both_metrics_must_beat_the_screen(self) -> None:
        self.assertTrue(_passes(10.0, 5.0, 20.0, 10.0))
        self.assertFalse(_passes(25.0, 5.0, 20.0, 10.0))
        self.assertFalse(_passes(10.0, 15.0, 20.0, 10.0))
        self.assertFalse(_passes(25.0, 15.0, 20.0, 10.0))
        # - 같으면 통과가 아님
        self.assertFalse(_passes(20.0, 10.0, 20.0, 10.0))


class LooTests(unittest.TestCase):
    """손으로 만든 작은 관측 표에서 두 방법의 상대 오차를 계산하는지"""

    def _rows(self) -> list[analysis.LooRow]:
        observations = [
            RateObservation("a", 1, 100.0, 10.0),
            RateObservation("b", 1, 200.0, 10.0),
            RateObservation("c", 1, 300.0, 10.0),
            RateObservation("short", 1, 40.0, 2.0),
        ]
        return _loo_rows(observations, 1.0, 1)

    def test_files_below_the_observation_minimum_are_dropped(self) -> None:
        self.assertEqual([row.key for row in self._rows()], ["a", "b", "c"])

    def test_machine_rate_and_borrowed_median_relative_errors(self) -> None:
        by_key = {row.key: row for row in self._rows()}
        # - a: 다른 파일 b, c(20, 30/s)로 기기 공통 속도 13, 빌린 중앙값 25
        self.assertAlmostEqual(by_key["a"].machine, 13.0)
        self.assertAlmostEqual(by_key["a"].machine_rel or 0.0, abs(13.0 - 10.0) / 10.0)
        self.assertAlmostEqual(by_key["a"].median or 0.0, 25.0)
        self.assertAlmostEqual(by_key["a"].median_rel or 0.0, abs(25.0 - 10.0) / 10.0)
        # - c: 다른 파일 a, b(10, 20/s)로 기기 공통 속도 8, 빌린 중앙값 15
        self.assertAlmostEqual(by_key["c"].machine, 8.0)
        self.assertAlmostEqual(by_key["c"].machine_rel or 0.0, abs(8.0 - 30.0) / 30.0)

    def test_summary_averages_both_methods(self) -> None:
        summary = _loo_summary(self._rows())
        self.assertEqual(summary["count"], 3)
        self.assertAlmostEqual(float(summary["machine_mean"] or 0.0), (0.3 + 0.475 + 22.0 / 30.0) / 3.0)
        self.assertAlmostEqual(float(summary["median_mean"] or 0.0), (1.5 + 0.0 + 0.5) / 3.0)


class SyntheticTests(unittest.TestCase):
    """합성 기기 시뮬레이션의 결정성과 계수 표 속도 순서"""

    def test_cost_table_makes_a_heavier_file_slower(self) -> None:
        light = SyntheticItem("light", 60.0, 30.0, (1920, 1080), (1280, 720), False)
        heavy = SyntheticItem("heavy", 600.0, 30.0, (1920, 1080), (1280, 720), False)
        self.assertGreater(
            _synthetic_solo_sec(heavy, BASE_WEIGHTS), _synthetic_solo_sec(light, BASE_WEIGHTS)
        )
        # - 같은 길이라도 출력 화소가 크면 출력 비중 표에서 더 오래 걸림
        small_output = SyntheticItem("small", 60.0, 30.0, (1920, 1080), (640, 360), False)
        large_output = SyntheticItem("large", 60.0, 30.0, (1920, 1080), (1920, 1080), False)
        output_weights = (0.0, 1.0, 0.0)
        self.assertGreater(
            _synthetic_solo_sec(large_output, output_weights),
            _synthetic_solo_sec(small_output, output_weights),
        )

    def test_same_seed_repeats_and_a_different_seed_changes_the_result(self) -> None:
        first = _simulate_synthetic(SYNTHETIC_ITEMS, BASE_WEIGHTS, BASE_WEIGHTS, 7)
        again = _simulate_synthetic(SYNTHETIC_ITEMS, BASE_WEIGHTS, BASE_WEIGHTS, 7)
        other = _simulate_synthetic(SYNTHETIC_ITEMS, BASE_WEIGHTS, BASE_WEIGHTS, 8)
        self.assertEqual(first, again)
        self.assertNotEqual(first, other)

    def test_a_mismatched_cost_table_raises_the_error(self) -> None:
        # - 실제 기기가 출력형 표를 따르는데 모델이 기본 표로 예상하면 오차가 커짐
        matched = _simulate_synthetic(SYNTHETIC_ITEMS, BASE_WEIGHTS, BASE_WEIGHTS, 3)
        mismatched = _simulate_synthetic(SYNTHETIC_ITEMS, (0.0, 1.0, 0.0), BASE_WEIGHTS, 3)
        self.assertGreater(mismatched["mae"], matched["mae"])


class ModuleShapeTests(unittest.TestCase):
    """스크립트 모듈이 조건 결과 형식을 노출하는지"""

    def test_module_exposes_perturb_result(self) -> None:
        self.assertTrue(hasattr(analysis, "PerturbResult"))


if __name__ == "__main__":
    unittest.main()


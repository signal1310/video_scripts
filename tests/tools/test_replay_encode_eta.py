"""완료 시각 예측 일반화 하네스 검증: 민감도 조건, 이탈 파일 예측, 판정, 합성 기기, 종료 시각

- 패킷 파일 없이 합성 입력만 씀
- 스크립트의 순수 도우미만 부르고 main은 다루지 않음
"""

import argparse
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

from scripts import replay_encode_eta_analysis as analysis
from scripts.replay_encode_eta_analysis import (
    SyntheticItem,
    _loo_rows,
    _loo_summary,
    _passes,
    _perturb_conditions,
    _simulate_synthetic,
    _synthetic_solo_sec,
    run_analysis,
)
from scripts.replay_encode_eta_replay import (
    max_finish_drift,
    normalise_packet,
    replay_batch,
)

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
PLAN_ITEM: dict[str, Any] = {
    "id": 1,
    "source_duration_sec": 60.0,
    "source_width": 1920,
    "source_height": 1080,
    "fps": 30.0,
    "output_size": [1280, 720],
    "crop_size": None,
    "precise_tune": False,
    "quality": 22.0,
}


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
    """화면 기준선보다 평균 오차와 완료 시각 흔들림이 모두 크지 않아야 통과"""

    def test_both_metrics_must_not_exceed_the_screen(self) -> None:
        self.assertTrue(_passes(10.0, 5.0, 20.0, 10.0))
        self.assertFalse(_passes(25.0, 5.0, 20.0, 10.0))
        self.assertFalse(_passes(10.0, 15.0, 20.0, 10.0))
        self.assertFalse(_passes(25.0, 15.0, 20.0, 10.0))
        # - 같으면 통과(4.4절: 기준선 이하)
        self.assertTrue(_passes(20.0, 10.0, 20.0, 10.0))
        self.assertFalse(_passes(20.5, 10.0, 20.0, 10.0))
        self.assertFalse(_passes(20.0, 10.5, 20.0, 10.0))


class FinishDriftTests(unittest.TestCase):
    """완료 시각 흔들림은 이웃 표본이 아니라 모든 이동 60초 창의 폭으로 잼"""

    def test_a_slow_swing_inside_one_window_is_counted(self) -> None:
        # - 10초 간격 표본마다 완료 시각이 5초씩 밀려 이웃 차는 5초지만 창 전체 폭은 30초
        finishes = [(float(at), 100.0 + at * 0.5) for at in range(0, 61, 10)]
        self.assertEqual(max_finish_drift(finishes), 30.0)

    def test_samples_farther_apart_than_the_window_are_compared_separately(self) -> None:
        finishes = [(0.0, 100.0), (70.0, 200.0)]
        self.assertIsNone(max_finish_drift(finishes))
        self.assertEqual(max_finish_drift([(0.0, 100.0), (70.0, 200.0), (75.0, 180.0)]), 20.0)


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

    def test_the_synthetic_result_carries_the_screen_baseline_drift(self) -> None:
        run = _simulate_synthetic(SYNTHETIC_ITEMS, BASE_WEIGHTS, BASE_WEIGHTS, 7)
        self.assertGreater(run["screen_drift"], 0.0)


class SyntheticVerdictTests(unittest.TestCase):
    """합성 기기의 완료 시각 흔들림 판정과 요약 합계"""

    BATCHES: ClassVar[list[tuple[dict[str, Any], list[tuple[float, dict[str, Any]]]]]] = [
        ({"batch": 1, "plan_in_submission_order": [PLAN_ITEM]}, [])
    ]

    @staticmethod
    def _fake_run(
        _items: tuple[SyntheticItem, ...],
        true_weights: tuple[float, float, float],
        model_weights: tuple[float, float, float],
        _seed: int,
    ) -> dict[str, float]:
        """모델과 같은 계수 표만 화면 기준선보다 크게 흔들리고 나머지는 같은 결과"""
        drift = 2.0 if true_weights == model_weights else 1.0
        return {"mae": 0.0, "bias": 0.0, "drift": drift, "screen_drift": 1.0, "finish": 10.0}

    @contextlib.contextmanager
    def _faked(self) -> Any:
        with (
            mock.patch.object(analysis, "_simulate_synthetic", side_effect=self._fake_run),
            mock.patch.object(analysis, "SYNTHETIC_SEEDS", 2),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            yield out

    def test_drift_above_the_screen_drift_fails_and_an_equal_drift_passes(self) -> None:
        with self._faked():
            results = analysis._run_synthetic(self.BATCHES, 30.0)
        self.assertEqual([result.passed for result in results], [False, True, True])

    def test_the_summary_counts_the_synthetic_failures(self) -> None:
        with (
            self._faked() as out,
            mock.patch.object(analysis, "_run_perturb", return_value=([], 0)),
            mock.patch.object(analysis, "_run_loo"),
        ):
            analysis._run_matrix(self.BATCHES, 30.0, "frames")
        text = out.getvalue()
        self.assertIn("SUMMARY: 0 perturb + 3 synthetic conditions, 2 PASS, 1 FAIL", text)
        self.assertIn("FAIL batch 1 unperturbed (model): drift 2.0s vs screen 1.0s", text)


class ReplayEndTests(unittest.TestCase):
    """실제 배치 종료는 배치 끝 사건 시각이며, 끝 사건이 없으면 채점에서 빠짐"""

    def _replay(self, events: list[dict[str, Any]]) -> tuple[list[dict[str, float | None]], float | None]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "packet.json"
            packet = {
                "batches": [
                    {"batch": 1, "plan_in_submission_order": [PLAN_ITEM], "events": events}
                ]
            }
            path.write_text(json.dumps(packet), encoding="utf-8")
            batch, packed = normalise_packet(str(path))[0]
        rows, end_sec, _slots, _solo = replay_batch(batch, packed, 8.0, 30.0)
        return rows, end_sec

    def _events(self) -> list[dict[str, Any]]:
        return [
            {"t": 0.0, "stage": "batch", "event": "start", "workers": 1, "speed_factor": 8.0},
            {"t": 0.5, "stage": "item", "event": "start", "id": 1},
            {"t": 1.0, "stage": "main_encode", "event": "start", "id": 1},
            {"t": 10.0, "stage": "remaining", "event": "info", "display_sec": 50.0},
            {"t": 30.0, "stage": "progress", "event": "info", "id": 1, "pos": 30.0},
            {"t": 50.0, "stage": "item", "event": "end", "id": 1, "end": "done"},
            {"t": 50.0, "stage": "batch", "event": "end", "end": "ok"},
            # - 배치 끝 뒤에 들어온 실제 교체 재시도 줄(stage=replace)이 실제 종료를 늦추면 안 됨
            {"t": 75.0, "stage": "replace", "event": "end", "action": "retry", "end": "retry"},
        ]

    def test_the_batch_end_event_is_the_real_end(self) -> None:
        _rows, end_sec = self._replay(self._events())
        self.assertEqual(end_sec, 50.0)

    def test_a_log_without_a_batch_end_event_has_no_real_end(self) -> None:
        events = [event for event in self._events() if event["stage"] != "batch" or event["event"] != "end"]
        _rows, end_sec = self._replay(events)
        self.assertIsNone(end_sec)


class ExplicitFpsFillTests(unittest.TestCase):
    """fps 채우기는 패킷에 같은 영상 식별자가 없어 명시 지정 때만 함"""

    def _batches(self) -> list[tuple[dict[str, Any], list[tuple[float, dict[str, Any]]]]]:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "packet.json"
        plan = dict(PLAN_ITEM)
        plan["fps"] = None
        packet = {
            "batches": [
                {"batch": 78, "plan_in_submission_order": [plan], "events": []},
                {"batch": 81, "plan_in_submission_order": [dict(plan, fps=25.0)], "events": []},
            ]
        }
        path.write_text(json.dumps(packet), encoding="utf-8")
        return normalise_packet(str(path))

    def _args(self, **overrides: Any) -> argparse.Namespace:
        values: dict[str, Any] = {
            "batch": "all",
            "matrix": False,
            "perturb": False,
            "loo": False,
            "synthetic_machines": False,
            "fps_fallback": 30.0,
            "work_model": "new",
            "fps_from_batch": None,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_fps_is_left_to_the_fallback_without_an_explicit_source(self) -> None:
        batches = self._batches()
        run_analysis(self._args(), batches)
        self.assertIsNone(batches[0][0]["plan_in_submission_order"][0]["fps"])

    def test_the_named_batch_fills_fps_explicitly(self) -> None:
        batches = self._batches()
        run_analysis(self._args(fps_from_batch="81"), batches)
        self.assertEqual(batches[0][0]["plan_in_submission_order"][0]["fps"], 25.0)


class ModuleShapeTests(unittest.TestCase):
    """스크립트 모듈이 조건 결과 형식을 노출하는지"""

    def test_module_exposes_perturb_result(self) -> None:
        self.assertTrue(hasattr(analysis, "PerturbResult"))


if __name__ == "__main__":
    unittest.main()


"""출력 해상도 직접 지정 컨트롤러의 단일 지정, 후보 적용, 모두 해제 검증"""

import unittest
from typing import cast
from unittest import mock

from PyQt6.QtWidgets import QApplication, QMessageBox, QWidget

from src.core.config import ClassifierConfig
from src.core.models import VideoEvaluation
from src.core.resolution_tiers import ENCODE_EXCLUDE_KEY, RESOLUTION_TIER_BY_KEY
from src.core.settings.undo_history import UndoableSnapshot
from src.gui.controllers.manual_target_controller import (
    ManualTargetController,
    ManualTargetHost,
    _pending_output_tiers,
)
from src.gui.controllers.session_controller import SessionCoordinator
from src.gui.table.video_table_view import VideoTableView
from tests._factories import make_eval, make_video
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


class _Model:
    def __init__(self) -> None:
        self.pending: dict[str, object] = {}
        self.candidates: dict[str, str] = {"a.mp4": "720p", "b.mp4": "1080p"}

    def set_pending_output_tiers(self, tiers: dict[str, object]) -> None:
        self.pending = dict(tiers)

    def frame_candidates(self, evals: list[VideoEvaluation]) -> dict[str, str]:
        return {ev.video.filename: self.candidates[ev.video.filename] for ev in evals if ev.video.filename in self.candidates}


class _Table:
    def __init__(self) -> None:
        self.table_model = _Model()
        self.selected: set[str] = set()

    def get_selected_filenames(self) -> set[str]:
        return set(self.selected)

    def select_filenames(self, names: set[str]) -> None:
        self.selected = set(names)


class _Classifier:
    """지정 수를 세는 분류 세션 대역"""

    def __init__(self) -> None:
        self.manual_target_tiers: dict[str, str] = {"a.mp4": "720p"}
        self.scale_algorithms: dict[str, str] = {}


class _Session:
    def __init__(self) -> None:
        self.applied: list[tuple[list[str], str | None]] = []
        self.applied_scales: list[tuple[list[str], str | None]] = []
        self.cleared = 0
        self.cleared_scales = 0
        self.classifier = _Classifier()
        self.min_tiers: list[str] = []

    def apply_manual_targets(self, filenames: list[str], value: str | None) -> None:
        self.applied.append((list(filenames), value))

    def apply_scale_algorithm(self, filenames: list[str], value: str | None) -> None:
        self.applied_scales.append((list(filenames), value))

    def apply_frame_min_tier(self, min_tier: str) -> None:
        self.min_tiers.append(min_tier)

    def clear_manual_targets(self) -> None:
        self.cleared += 1

    def clear_scale_algorithms(self) -> None:
        self.cleared_scales += 1


def _snapshot() -> UndoableSnapshot:
    """되돌리기 기록에 넘길 기본 스냅샷"""
    return UndoableSnapshot(
        config=ClassifierConfig(),
        exception_tokens=(),
        disabled_exception_tokens=(),
        manual_target_tiers={},
    )


class ManualTargetControllerTests(GuiTestCase):
    """직접 지정 경로가 세션 저장, 재평가, 되돌리기 기록과 안내로 이어지는지 검증"""

    def setUp(self) -> None:
        self.parent = QWidget()
        self.table = _Table()
        self.session = _Session()
        self.notes: list[str] = []
        self.changes: list[str] = []
        self.reloads: list[bool] = []
        self.busy: bool = False
        session = mock.Mock(wraps=self.session, spec=["apply_manual_targets", "clear_manual_targets", "apply_frame_min_tier", "apply_scale_algorithm", "clear_scale_algorithms", "classifier"])
        session.classifier = self.session.classifier
        table_view = mock.Mock(wraps=self.table, spec=["get_selected_filenames", "select_filenames", "table_model"])
        table_view.table_model = self.table.table_model
        self.host = ManualTargetHost(
            parent=self.parent,
            session=cast("SessionCoordinator", session),
            table_view=cast("VideoTableView", table_view),
            is_busy=lambda: self.busy,
            re_evaluate=lambda done: done(),
            capture_state=_snapshot,
            record_change=lambda label, before: self.changes.append(label),
            notify=self.notes.append,
            reload_frame_analysis=lambda: self.reloads.append(True),
        )
        self.controller = ManualTargetController(self.host)
        self.evals = [make_eval(video=make_video(filename="a.mp4")), make_eval(video=make_video(filename="b.mp4"))]

    def test_request_applies_one_value_and_records_change(self) -> None:
        self.assertTrue(self.controller.request(self.evals, "720p"))
        self.assertEqual(self.session.applied, [(["a.mp4", "b.mp4"], "720p")])
        self.assertEqual(self.table.table_model.pending["a.mp4"], RESOLUTION_TIER_BY_KEY["720p"])
        self.assertEqual(self.changes, ["출력 해상도 지정 (720p, 2개)"])
        self.assertIn("선택 2개 영상", self.notes[-1])

    def test_bitrate_fit_request_waits_for_re_evaluation_and_reports_the_label(self) -> None:
        """비트레이트 맞춤 지정은 출력 크기를 미리 채우지 않고 재평가를 기다리며 안내와 되돌리기 라벨에 그 이름을 씀"""
        from src.core.resolution_tiers import BITRATE_FIT_KEY

        self.assertTrue(self.controller.request(self.evals, BITRATE_FIT_KEY))
        self.assertEqual(self.session.applied, [(["a.mp4", "b.mp4"], BITRATE_FIT_KEY)])
        self.assertEqual(self.table.table_model.pending, {})
        self.assertEqual(self.changes, ["출력 해상도 지정 (비트레이트 맞춤, 2개)"])
        self.assertIn("비트레이트 맞춤", self.notes[-1])

    def test_request_reports_false_when_busy_or_without_targets(self) -> None:
        """작업 중이거나 지정할 영상이 없으면 거짓을 돌려 저장하지 않는지 검증"""
        self.busy = True
        self.assertFalse(self.controller.request(self.evals, "720p"))
        self.assertEqual(self.session.applied, [])
        self.busy = False
        self.assertFalse(self.controller.request([], "720p"))

    def test_frame_min_tier_is_saved_with_history(self) -> None:
        """헤더 팝업의 측정 대상 변경을 설정에 저장하고 되돌리기 기록에 남김"""
        self.controller.set_frame_analysis_min_tier("720p")
        self.assertEqual(self.session.min_tiers, ["720p"])
        self.assertEqual(self.changes, ["화질 분석 대상 해상도"])

    def test_apply_candidates_groups_by_candidate_and_skips_missing(self) -> None:
        self.table.table_model.candidates = {"a.mp4": "720p", "b.mp4": "1080p"}
        third = make_eval(video=make_video(filename="c.mp4"))
        self.controller.apply_candidates([*self.evals, third])
        self.assertEqual(
            self.session.applied,
            [(["a.mp4"], "720p"), (["b.mp4"], "1080p")],
        )
        self.assertEqual(self.changes, ["화질 분석 후보 적용"])
        self.assertIn("제외 1개", self.notes[-1])

    def test_apply_candidates_without_candidates_only_notifies(self) -> None:
        self.table.table_model.candidates = {}
        self.controller.apply_candidates(self.evals)
        self.assertEqual(self.session.applied, [])
        self.assertIn("축소 후보가 없습니다", self.notes[-1])

    def test_encode_designation_toggles_all_and_undo_restores(self) -> None:
        """인코딩 지정 선택이 모든 선택 행에 지정되고, 이미 모두 지정됐으면 다시 눌렀을 때 해제됨"""
        from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY

        self.assertTrue(self.controller.request(self.evals, ENCODE_DESIGNATION_KEY))
        self.assertEqual(self.session.applied, [(["a.mp4", "b.mp4"], ENCODE_DESIGNATION_KEY)])
        self.assertEqual(self.changes, ["출력 해상도 지정 (인코딩 지정, 2개)"])

        self.session.applied.clear()
        self.changes.clear()
        designated = [
            make_eval(video=make_video(filename="a.mp4"), manual_target=ENCODE_DESIGNATION_KEY),
            make_eval(video=make_video(filename="b.mp4"), manual_target=ENCODE_DESIGNATION_KEY),
        ]
        self.assertTrue(self.controller.request(designated, ENCODE_DESIGNATION_KEY))
        self.assertEqual(self.session.applied, [(["a.mp4", "b.mp4"], None)])

    def test_encode_exclude_toggles_all_and_undo_restores(self) -> None:
        """인코딩 제외 선택이 모든 선택 행에 지정되고, 이미 모두 제외면 다시 눌렀을 때 해제되는지 검증"""
        self.assertTrue(self.controller.request(self.evals, ENCODE_EXCLUDE_KEY))
        self.assertEqual(self.session.applied, [(["a.mp4", "b.mp4"], ENCODE_EXCLUDE_KEY)])
        self.assertEqual(self.changes, ["출력 해상도 지정 (인코딩 제외, 2개)"])
        self.assertEqual(self.table.table_model.pending, {"a.mp4": None, "b.mp4": None})

        self.session.applied.clear()
        self.changes.clear()
        excluded = [
            make_eval(video=make_video(filename="a.mp4"), manual_target=ENCODE_EXCLUDE_KEY),
            make_eval(video=make_video(filename="b.mp4"), manual_target=ENCODE_EXCLUDE_KEY),
        ]
        self.assertTrue(self.controller.request(excluded, ENCODE_EXCLUDE_KEY))
        self.assertEqual(self.session.applied, [(["a.mp4", "b.mp4"], None)])

    def test_clear_asks_and_clears_when_confirmed(self) -> None:
        with mock.patch(
            "src.gui.controllers.manual_target_controller.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ) as ask:
            self.controller.clear()
        self.assertTrue(ask.called)
        # - 제목이 출력 해상도만이 아니라 두 종류의 직접 지정을 함께 이름 붙이는지 확인
        self.assertEqual(ask.call_args[0][1], "직접 지정 해제")
        self.assertNotIn("·", ask.call_args[0][1])
        self.assertIn("인코딩 지정", ask.call_args[0][2])
        self.assertIn("인코딩 제외", ask.call_args[0][2])
        self.assertEqual(self.session.cleared, 1)
        self.assertEqual(self.session.cleared_scales, 1)
        self.assertEqual(self.changes, ["직접 지정 모두 해제"])
        self.assertNotIn("·", self.changes[0])

    def test_clear_reloads_frame_analysis_only_when_scale_overrides_existed(self) -> None:
        """방식 지정을 지웠을 때만 화질 분석 캐시를 다시 읽고, 출력 해상도만 지웠을 때는 읽지 않는지 검증"""
        self.session.classifier.manual_target_tiers = {"a.mp4": "720p"}
        self.session.classifier.scale_algorithms = {}
        with mock.patch(
            "src.gui.controllers.manual_target_controller.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            self.controller.clear()
        self.assertEqual(self.reloads, [])

        self.session.classifier.scale_algorithms = {"a.mp4": "lanczos"}
        with mock.patch(
            "src.gui.controllers.manual_target_controller.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            self.controller.clear()
        self.assertEqual(self.reloads, [True])

    def test_clear_returns_without_records(self) -> None:
        self.session.classifier.manual_target_tiers = {}
        self.session.classifier.scale_algorithms = {}
        self.controller.clear()
        self.assertEqual(self.session.cleared, 0)
        self.assertEqual(self.session.cleared_scales, 0)
        self.assertEqual(_pending_output_tiers(None, ["a.mp4"]), {})

    def test_clear_runs_when_only_scale_overrides_exist(self) -> None:
        """출력 해상도 지정이 없어도 크기 조절 방식 지정이 있으면 확인 후 둘 다 해제하는지 검증"""
        self.session.classifier.manual_target_tiers = {}
        self.session.classifier.scale_algorithms = {"a.mp4": "area", "b.mp4": "sinc"}
        with mock.patch(
            "src.gui.controllers.manual_target_controller.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ) as ask:
            self.controller.clear()
        self.assertIn("출력 해상도, 크기 조절 방식, 인코딩 지정, 인코딩 제외 2개", ask.call_args[0][2])
        self.assertEqual((self.session.cleared, self.session.cleared_scales), (1, 1))

    def test_request_scale_algorithm_applies_and_records_history(self) -> None:
        """선택 영상에 방식을 지정하고 안내, 되돌리기 기록, 화질 분석 캐시 재적재를 남기는지 검증"""
        self.assertTrue(self.controller.request_scale_algorithm(self.evals, "lanczos"))
        self.assertEqual(self.session.applied_scales, [(["a.mp4", "b.mp4"], "lanczos")])
        self.assertEqual(self.changes, ["크기 조절 방식 지정 (란초스, 2개)"])
        self.assertEqual(self.notes[-1], "선택 2개 영상 크기 조절 방식 지정: 란초스")
        # - 방식이 바뀌면 표의 활성 화면과 축소 후보 값도 새 측정으로 바뀌어야 함
        self.assertEqual(self.reloads, [True])

    def test_request_scale_algorithm_label_reflects_value_and_count(self) -> None:
        """지정 값과 대상 개수가 모두 단계 라벨에 담기고, 다른 값은 다른 라벨이 되는지 검증"""
        evals = [
            make_eval(video=make_video(filename="a.mp4")),
            make_eval(video=make_video(filename="b.mp4")),
            make_eval(video=make_video(filename="c.mp4")),
        ]
        self.assertTrue(self.controller.request_scale_algorithm(evals, "area"))
        self.assertTrue(self.controller.request_scale_algorithm(evals[:1], "lanczos"))
        self.assertEqual(
            self.changes,
            ["크기 조절 방식 지정 (영역 평균, 3개)", "크기 조절 방식 지정 (란초스, 1개)"],
        )

    def test_request_scale_algorithm_clears_with_auto(self) -> None:
        """자동 선택이 대상 행의 지정을 풀고 설정값 문구로 안내하는지 검증"""
        self.assertTrue(self.controller.request_scale_algorithm(self.evals, None))
        self.assertEqual(self.session.applied_scales, [(["a.mp4", "b.mp4"], None)])
        self.assertEqual(self.notes[-1], "선택 2개 영상 크기 조절 방식 지정: 자동")

    def test_request_scale_algorithm_ignores_busy_and_empty_selection(self) -> None:
        """작업 중이거나 선택이 없으면 저장하지 않고 거짓을 돌려주는지 검증"""
        self.busy = True
        self.assertFalse(self.controller.request_scale_algorithm(self.evals, "area"))
        self.busy = False
        self.assertFalse(self.controller.request_scale_algorithm([], "area"))
        self.assertEqual(self.session.applied_scales, [])

    def test_all_manual_target_actions_are_rejected_while_busy(self) -> None:
        """작업 중에는 지정, 방식 지정, 후보 적용, 모두 해제가 세션과 되돌리기를 건드리지 않고 거절되는지 검증"""
        self.busy = True
        with mock.patch(
            "src.gui.controllers.manual_target_controller.QMessageBox.question"
        ) as ask:
            self.assertFalse(self.controller.request(self.evals, "720p"))
            self.assertFalse(self.controller.request_scale_algorithm(self.evals, "area"))
            self.controller.apply_candidates(self.evals)
            self.controller.clear()
        ask.assert_not_called()
        self.assertEqual(self.session.applied, [])
        self.assertEqual(self.session.applied_scales, [])
        self.assertEqual((self.session.cleared, self.session.cleared_scales), (0, 0))
        self.assertEqual(self.changes, [])
        self.assertEqual(self.notes, [])


if __name__ == "__main__":
    unittest.main()

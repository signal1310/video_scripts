"""보고서 반영이 첫 복원, 같은/다른 루트 갱신, 이름 변경, 선택 보호를 지키는지 고정하는 특성화 테스트"""

import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.models import SummaryReport
from src.gui.controllers.session_controller import (
    apply_report_preserving_selection,
    order_report_evaluations,
)
from src.gui.table.video_table_view import VideoTableView
from tests._factories import make_eval, make_report, make_video
from tests._gui_helpers import GuiTestCase

_APP = QApplication.instance() or QApplication([])


def _evals(names: list[str]) -> list[object]:
    """파일명 목록의 평가 결과"""
    return [make_eval(video=make_video(filename=name)) for name in names]


def _report(root_dir: str, names: list[str]) -> SummaryReport:
    """지정 루트와 파일명 목록의 요약 리포트"""
    return make_report(
        [make_eval(video=make_video(filename=name)) for name in names], root_dir=root_dir
    )


def _classifier(renamed: dict[str, str] | None = None) -> SimpleNamespace:
    """이름 변경 쌍만 가진 분류기 대역"""
    cache = SimpleNamespace(renamed_pairs=dict(renamed or {}))
    return SimpleNamespace(service=SimpleNamespace(cache=cache), config=None)


def _apply(
    view: VideoTableView,
    report: SummaryReport,
    previous: SummaryReport | None,
    classifier: object | None,
) -> None:
    """세션의 수명 계약만 흉내 내는 대역으로 보고서를 반영"""
    session = mock.Mock()
    session.classifier = classifier
    apply_report_preserving_selection(
        session,
        previous,
        report,
        view,
        view.table_model,
        order_report_evaluations(report),
    )


class FirstRestoreTests(GuiTestCase):
    """첫 보고서 반영이 예약된 선택을 한 번만 소비하는지 검증"""

    def test_pending_selection_is_applied_and_consumed(self) -> None:
        """예약된 시작 선택으로 행을 고르고 그 예약을 비우는지 검증"""
        view = VideoTableView()
        self.addCleanup(view.deleteLater)
        view.table_model.set_data_source(
            _evals(["a1.mp4", "a2.mp4"]),  # type: ignore[arg-type]
            root_dir="C:/a",
        )
        view.request_selection_restore({"a2.mp4"})
        report = _report("C:/a", ["a1.mp4", "a2.mp4"])

        _apply(view, report, None, None)

        self.assertEqual(view.get_selected_filenames(), {"a2.mp4"})
        self.assertIsNone(view.take_pending_selection())


class RootUpdateTests(GuiTestCase):
    """같은 루트 갱신은 선택을 유지하고 다른 루트 갱신은 버리는지 검증"""

    def _view(self) -> VideoTableView:
        view = VideoTableView()
        self.addCleanup(view.deleteLater)
        view.table_model.set_data_source(
            _evals(["a1.mp4", "a2.mp4"]),  # type: ignore[arg-type]
            root_dir="C:/a",
        )
        view.select_filenames({"a2.mp4"})
        self.assertEqual(view.get_selected_filenames(), {"a2.mp4"})
        return view

    def test_same_root_update_keeps_the_selected_file(self) -> None:
        """같은 루트의 다음 보고서에서 이전 선택을 새 행에 다시 적용하는지 검증"""
        view = self._view()
        previous = _report("C:/a", ["a1.mp4", "a2.mp4"])
        next_report = _report("C:/a", ["a1.mp4", "a2.mp4", "a3.mp4"])

        _apply(view, next_report, previous, None)

        self.assertEqual(view.get_selected_filenames(), {"a2.mp4"})

    def test_other_root_update_drops_the_selection(self) -> None:
        """루트가 다르면 이전 선택을 새 보고서에 적용하지 않는지 검증"""
        view = self._view()
        previous = _report("C:/a", ["a1.mp4", "a2.mp4"])
        next_report = _report("C:/b", ["a2.mp4"])

        _apply(view, next_report, previous, None)

        self.assertEqual(view.get_selected_filenames(), set())

    def test_renamed_file_keeps_the_selection_under_the_new_name(self) -> None:
        """이름이 바뀐 파일은 rename 쌍을 거쳐 새 이름으로 선택을 유지하는지 검증"""
        view = self._view()
        previous = _report("C:/a", ["a1.mp4", "a2.mp4"])
        next_report = _report("C:/a", ["a1.mp4", "a2 [보존].mp4"])

        _apply(view, next_report, previous, _classifier({"a2.mp4": "a2 [보존].mp4"}))

        self.assertEqual(view.get_selected_filenames(), {"a2 [보존].mp4"})

    def test_selection_missing_from_the_next_report_is_dropped(self) -> None:
        """필터 등으로 다음 보고서에 없는 선택 파일명은 선택으로 남기지 않는지 검증"""
        view = self._view()
        previous = _report("C:/a", ["a1.mp4", "a2.mp4"])
        next_report = _report("C:/a", ["a1.mp4"])

        _apply(view, next_report, previous, None)

        self.assertEqual(view.get_selected_filenames(), set())


class SelectionGuardTests(GuiTestCase):
    """보고서 반영의 선택 보호가 모델 재설정 중 저장을 막고 예외 뒤 풀리는지 검증"""

    def _view(self) -> VideoTableView:
        view = VideoTableView()
        self.addCleanup(view.deleteLater)
        view.table_model.set_data_source(
            _evals(["a1.mp4", "a2.mp4"]),  # type: ignore[arg-type]
            root_dir="C:/a",
        )
        return view

    def test_model_reset_runs_under_the_selection_guard(self) -> None:
        """모델 교체가 보호를 켠 채 일어나 선택 기록을 남기지 않고 끝나면 푸는지 검증"""
        view = self._view()
        view.select_filenames({"a1.mp4"})
        report = _report("C:/a", ["a1.mp4", "a2.mp4"])
        guarded_at_reset: list[bool] = []
        original_set = view.table_model.set_data_source

        def record_set(*args: object, **kwargs: object) -> None:
            guarded_at_reset.append(view.is_selection_syncing())
            original_set(*args, **kwargs)  # type: ignore[arg-type]

        with mock.patch.object(
            view.table_model, "set_data_source", side_effect=record_set
        ):
            _apply(view, report, _report("C:/a", ["a1.mp4"]), None)

        self.assertEqual(guarded_at_reset, [True])
        self.assertFalse(view.is_selection_syncing())
        self.assertFalse(view.can_restore_selection)

    def test_guard_is_released_when_the_model_reset_raises(self) -> None:
        """모델 교체가 예외로 끝나도 선택 보호가 풀린 채 예외가 전달되는지 검증"""
        view = self._view()
        report = _report("C:/a", ["a1.mp4"])

        with (
            mock.patch.object(
                view.table_model, "set_data_source", side_effect=RuntimeError("행 반영 실패")
            ),
            self.assertRaises(RuntimeError),
        ):
            _apply(view, report, None, None)

        self.assertFalse(view.is_selection_syncing())


class OrderAndTopTests(GuiTestCase):
    """자연 정렬과 최상단 복원 요청 시점을 고정"""

    def test_order_report_evaluations_uses_natural_filename_order(self) -> None:
        """파일명이 숫자 자연 순서로 정렬되는지 검증"""
        report = _report("C:/a", ["v10.mp4", "v2.mp4", "a1.mp4"])

        ordered = order_report_evaluations(report)

        self.assertEqual(
            [ev.video.filename for ev in ordered], ["a1.mp4", "v2.mp4", "v10.mp4"]
        )

    def test_top_file_is_requested_before_the_model_is_replaced(self) -> None:
        """이전 맨 위 파일을 모델 교체 전에 같은 키로 복원 요청하는지 검증"""
        view = VideoTableView()
        self.addCleanup(view.deleteLater)
        view.table_model.set_data_source(
            _evals(["a1.mp4", "a2.mp4"]),  # type: ignore[arg-type]
            root_dir="C:/a",
        )
        view.request_top_restore("a1.mp4", 0)
        trace: list[tuple[str, tuple[object, ...]]] = []
        original_request = view.request_top_restore
        original_set = view.table_model.set_data_source

        def record_request(*args: object) -> None:
            trace.append(("request", args))
            original_request(*args)  # type: ignore[arg-type]

        def record_set(*args: object, **kwargs: object) -> None:
            trace.append(("set", ()))
            original_set(*args, **kwargs)  # type: ignore[arg-type]

        with (
            mock.patch.object(view, "request_top_restore", side_effect=record_request),
            mock.patch.object(
                view.table_model, "set_data_source", side_effect=record_set
            ),
        ):
            _apply(
                view,
                _report("C:/a", ["a0.mp4", "a1.mp4", "a2.mp4"]),
                _report("C:/a", ["a1.mp4", "a2.mp4"]),
                None,
            )

        self.assertEqual(trace, [("request", ("a1.mp4", 0)), ("set", ())])


if __name__ == "__main__":
    unittest.main()


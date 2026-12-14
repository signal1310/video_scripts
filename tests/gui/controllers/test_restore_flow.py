"""시작 복원 흐름이 판정 범위를 넘기고, 영상별 줄 대신 요약 한 줄만 남기는지 검증"""

import os
import tempfile
import unittest
from unittest.mock import ANY, MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QApplication

from src.core.analysis.volume_identity import VolumeLocation
from src.core.eta import (
    RESTORE_EVALUATION_RANGE,
    RESTORE_SCAN_RANGE,
    STAGE_CACHE,
    STAGE_EVALUATE,
    STAGE_FRAME_CACHE,
    STAGE_LOCATE,
    scale_progress,
    stage_progress_range,
)
from src.gui.controllers import restore_flow as restore_flow_mod
from src.gui.controllers.restore_flow import (
    RESTORE_LABEL,
    RestoreFlow,
)
from src.gui.controllers.task_runner import TaskRunner
from src.gui.controllers.worker import ClassifierWorker
from src.service import analysis_probe as probe_mod
from src.service.analyzed_dirs import mark_analyzed_dir
from tests._factories import make_video

_APP = QApplication.instance() or QApplication([])


def _flow() -> tuple[RestoreFlow, MagicMock, MagicMock, MagicMock, dict[str, MagicMock]]:
    """세션과 작업 실행기를 대역으로 둔 복원 흐름 생성

    - 판정 워커는 실제 스레드를 띄우지 않도록 대역으로 바꿔 끼움
    - 콜백 대역은 흐름이 보관한 값이 아니라 만든 객체를 그대로 돌려 호출 여부를 확인
    """
    session = MagicMock()
    tasks = MagicMock()
    tasks.is_running.return_value = False
    callbacks: dict[str, MagicMock] = {
        name: MagicMock()
        for name in ("set_busy", "set_status", "set_progress", "apply_filters", "re_evaluate")
    }
    flow = RestoreFlow(
        session,
        tasks,
        QObject(),
        callbacks["set_busy"],
        callbacks["set_status"],
        callbacks["set_progress"],
        callbacks["apply_filters"],
        callbacks["re_evaluate"],
    )
    resolver = MagicMock()
    flow._resolver = resolver
    return flow, session, tasks, resolver, callbacks


def _stored(
    *, legacy: bool = False, include_keyframe: bool = False, root_dir: str = "C:/work", recursive: bool = False
) -> probe_mod.StoredRows:
    """행 3개(키프레임 없음)와 훑은 범위를 담은 판정 결과"""
    rows = tuple(make_video(filename=f"v{index}.mp4", keyframe_interval=None) for index in range(3))
    entries = tuple(probe_mod.FileEntry(f"v{index}.mp4", 10, index) for index in range(3))
    return probe_mod.StoredRows(
        rows,
        frozenset({"v0.mp4"}) if legacy else frozenset(),
        include_keyframe,
        entries,
        (),
        probe_mod.RestoreScope(root_dir, recursive, ("archive",)),
    )


class RestoreFlowStartTests(unittest.TestCase):
    """복원 시작이 판정에 작업 폴더와 스캔 제외 폴더를 그대로 넘기는지 검증"""

    def test_start_forwards_the_scan_scope_to_the_resolver(self) -> None:
        """판정과 이어지는 분석이 같은 범위를 보도록 제외 폴더를 넘기는지 검증"""
        flow, session, _tasks, resolver, _callbacks = _flow()
        clf = MagicMock(root_dir="C:/work", recursive=True)
        clf.service.excluded_dirnames = ("archive", "out")
        session.load.classifier = clf

        with (
            patch.object(restore_flow_mod, "is_analyzed_dir", return_value=True),
            patch.object(resolver, "start") as start,
        ):
            flow.start()

        start.assert_called_once_with(
            "C:/work", recursive=True, excluded_dirnames=("archive", "out")
        )

    def test_start_is_skipped_when_the_folder_was_never_analyzed(self) -> None:
        """한 번도 분석하지 않은 폴더는 판정을 시작하지 않는지 검증"""
        flow, session, _tasks, resolver, _callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="C:/work", recursive=False)
        with (
            patch.object(restore_flow_mod, "is_analyzed_dir", return_value=False),
            patch.object(resolver, "start") as start,
        ):
            flow.start()
        start.assert_not_called()


class RestoreFlowAnalyzedDirTests(unittest.TestCase):
    """분석 폴더 기록 판정이 드라이브 문자나 상위 폴더 변경을 흡수하는지 검증"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        data_dir = os.path.join(self._tmp.name, "data")
        os.makedirs(data_dir)
        patcher = patch("src.service.analyzed_dirs.get_data_dir", return_value=data_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_switching_to_a_subfolder_of_a_recursive_record_starts_restore(self) -> None:
        """F: 루트를 하위 폴더 포함으로 분석한 뒤 F:/sub 로 열어도 복원 판정이 시작되는지 검증

        - 볼륨 위치는 모킹해 실제 드라이브 구성과 무관하게 판정
        """
        flow, session, _tasks, resolver, _callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="F:/sub", recursive=False)
        with (
            patch(
                "src.service.analyzed_dirs.volume_location",
                side_effect=lambda path: VolumeLocation("vol:abc", path.strip("/").lower()),
            ),
            patch.object(resolver, "start") as start,
        ):
            mark_analyzed_dir("F:/", recursive=True)
            flow.start()

        start.assert_called_once_with("F:/sub", recursive=False, excluded_dirnames=ANY)

    def test_recursive_record_matches_a_nested_root_through_volume_locations(self) -> None:
        """모킹한 볼륨 위치로 상위 폴더 재귀 기록이 하위 폴더를 덮는지 검증"""
        with patch(
            "src.service.analyzed_dirs.volume_location",
            side_effect=lambda path: VolumeLocation("vol:abc", path.strip("/").lower()),
        ):
            mark_analyzed_dir("F:/", recursive=True)
            self.assertTrue(restore_flow_mod.is_analyzed_dir("F:/sub"))

    def test_recursive_view_without_a_recursive_record_does_not_start_restore(self) -> None:
        """하위 폴더를 분석하지 않은 폴더를 하위 폴더 포함 화면으로 열면 복원을 시작하지 않는지 검증"""
        flow, session, _tasks, resolver, _callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="F:/", recursive=True)
        with (
            patch(
                "src.service.analyzed_dirs.volume_location",
                side_effect=lambda path: VolumeLocation("vol:abc", path.strip("/").lower()),
            ),
            patch.object(resolver, "start") as start,
        ):
            mark_analyzed_dir("F:/")
            flow.start()

        start.assert_not_called()


class RestoreFlowStaleScopeTests(unittest.TestCase):
    """폴더 전환 뒤 늦게 도착한 다른 범위의 판정 결과가 화면을 덮지 않는지 검증"""

    def test_switching_to_an_unanalyzed_folder_invalidates_the_pending_scan(self) -> None:
        """분석하지 않은 폴더로 옮기면 앞선 판정을 무효화하고 복원의 바쁨 표시를 해제하는지 검증"""
        flow, session, _tasks, resolver, callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="C:/work", recursive=False)

        with (
            patch.object(restore_flow_mod, "is_analyzed_dir", return_value=True),
            patch.object(resolver, "start"),
        ):
            flow.start()

        session.load.classifier = MagicMock(root_dir="C:/other", recursive=False)
        with (
            patch.object(restore_flow_mod, "is_analyzed_dir", return_value=False),
            patch.object(resolver, "start") as start,
        ):
            flow.start()

        resolver.invalidate.assert_called_once_with()
        start.assert_not_called()
        self.assertEqual(callbacks["set_busy"].call_args.args, (False, ""))

    def test_stale_rows_from_the_previous_folder_are_not_applied(self) -> None:
        """이전 폴더의 판정 결과가 새 폴더에서 저장 결과 표시나 복원 분석을 시작하지 않는지 검증"""
        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                flow, session, tasks, _resolver, callbacks = _flow()
                session.load.classifier = MagicMock(root_dir="C:/work", recursive=False)

                with (
                    patch.object(restore_flow_mod, "is_analyzed_dir", return_value=True),
                    patch.object(flow._resolver, "start"),
                ):
                    flow.start()

                session.load.classifier = MagicMock(root_dir="C:/other", recursive=False)
                flow.apply_resolved(_stored(legacy=legacy, root_dir="C:/work"))

                session.load.install_stored_rows.assert_not_called()
                tasks.launch.assert_not_called()
                self.assertEqual(callbacks["set_busy"].call_args.args, (False, ""))

    def test_recursive_flag_mismatch_is_rejected(self) -> None:
        """판정 범위의 하위 폴더 포함 여부가 다르면 결과를 적용하지 않는지 검증"""
        flow, session, tasks, _resolver, callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="C:/work", recursive=False)

        flow.apply_resolved(_stored(recursive=True))

        session.load.install_stored_rows.assert_not_called()
        tasks.launch.assert_not_called()
        self.assertEqual(callbacks["set_busy"].call_args.args, (False, ""))


class RestoreFlowApplyTests(unittest.TestCase):
    """판정 결과 적용이 복원 분석 실행과 로그 한 줄 남기기를 지키는지 검증"""

    def test_restore_analysis_runs_with_prescan_rows_and_restore_flag(self) -> None:
        """복원 분석을 실행할 때 판정 결과와 복원 표시를 넘기는지 검증"""
        flow, session, tasks, _resolver, _callbacks = _flow()
        clf = MagicMock(root_dir="C:/work", recursive=False)
        session.load.classifier = clf
        stored = _stored()

        flow.apply_resolved(stored)

        tasks.launch.assert_called_once_with(
            clf,
            ClassifierWorker.TASK_ANALYZE_FAST,
            label=RESTORE_LABEL,
            prescan=stored,
            restore=True,
            progress_range=RESTORE_EVALUATION_RANGE,
        )

    def test_full_keyframe_rows_restore_in_full_mode(self) -> None:
        """판정 결과가 키프레임을 모두 가지면 정밀 분석으로 복원하는지 검증"""
        flow, session, tasks, _resolver, _callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="C:/work", recursive=False)

        flow.apply_resolved(_stored(include_keyframe=True))

        self.assertEqual(tasks.launch.call_args.args[1], ClassifierWorker.TASK_ANALYZE_FULL)

    def test_legacy_rows_log_one_summary_line_without_per_video_lines(self) -> None:
        """이전 형식 행만 있는 폴더는 저장 결과를 보여 주고 로그를 요약 한 줄로 끝내는지 검증"""
        flow, session, tasks, _resolver, callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="C:/work", recursive=False)
        notice = MagicMock(text="이 폴더의 영상 중 1개를 다시 분석해야 합니다.", tooltip="사유")
        session.load.install_stored_rows.return_value = notice
        stored = _stored(legacy=True)

        with self.assertLogs("src.gui.controllers.restore_flow", level="INFO") as logs:
            flow.apply_resolved(stored)

        tasks.launch.assert_not_called()
        session.load.install_stored_rows.assert_called_once_with(stored, session.state)
        self.assertFalse(any("영상 분석 결과" in line for line in logs.output))
        summary = [line for line in logs.output if "이전 분석 결과 복원" in line]
        self.assertEqual(len(summary), 1)
        self.assertIn("3개 영상", summary[0])
        callbacks["set_status"].assert_called_once_with(notice.text, notice.tooltip)
        callbacks["set_busy"].assert_called_once_with(False, "")
        callbacks["re_evaluate"].assert_called_once_with()

    def test_unrelated_result_clears_busy_state(self) -> None:
        """복원할 결과가 없으면 미리 켠 바쁨 상태를 해제하는지 검증"""
        flow, session, tasks, _resolver, callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="C:/work", recursive=False)

        flow.apply_resolved(None)

        callbacks["set_busy"].assert_called_once_with(False, "")
        callbacks["set_status"].assert_called_once_with("", "")
        tasks.launch.assert_not_called()

    def test_result_is_ignored_while_a_task_runs(self) -> None:
        """판정 대기 중 사용자가 시작한 작업이 있으면 상태를 건드리지 않는지 검증"""
        flow, session, tasks, _resolver, callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="C:/work", recursive=False)
        tasks.is_running.return_value = True

        flow.apply_resolved(_stored())

        tasks.launch.assert_not_called()
        callbacks["set_busy"].assert_not_called()
        callbacks["set_status"].assert_not_called()

    def test_cancel_forwards_to_the_resolver(self) -> None:
        """진행 중인 판정 취소가 판정 워커로 전달되는지 검증"""
        flow, _session, _tasks, resolver, _callbacks = _flow()

        flow.cancel()

        resolver.cancel.assert_called_once_with()


class RestoreFlowProgressTests(unittest.TestCase):
    """판정 단계가 무한 진행이 아니라 확정 퍼센트와 남은 시간을 내보내는지 검증"""

    def test_start_switches_the_bar_to_determinate_before_rows_are_listed(self) -> None:
        """목록 나열 전에도 확정 막대(0%)로 표시해 무한 진행에 머물지 않는지 검증"""
        flow, session, _tasks, _resolver, callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="C:/work", recursive=False)

        with (
            patch.object(restore_flow_mod, "is_analyzed_dir", return_value=True),
            patch.object(flow._resolver, "start"),
        ):
            flow.start()

        value, detail, _tooltip = callbacks["set_progress"].call_args.args
        self.assertEqual(value, 0)
        self.assertIn("0%", detail)
        self.assertIn("남은 시간", detail)

    def test_scan_progress_is_determinate_monotonic_and_shows_remaining_time(self) -> None:
        """판정 진행이 0..60% 구간에서 단조 증가하고 남은 시간 문구를 담는지 검증"""
        flow, _session, _tasks, _resolver, callbacks = _flow()

        for done, total in ((0, 100), (50, 100), (100, 100)):
            flow._on_scan_progress(done, total)

        values = [call.args[0] for call in callbacks["set_progress"].call_args_list]
        self.assertEqual(values, [0, 30, RESTORE_SCAN_RANGE[1]])
        for call in callbacks["set_progress"].call_args_list:
            self.assertIn("%", call.args[1])
            self.assertIn("남", call.args[1])

    def test_scan_progress_never_moves_backward(self) -> None:
        """늦게 도착한 작은 완료 수가 막대를 뒤로 돌리지 않는지 검증"""
        flow, _session, _tasks, _resolver, callbacks = _flow()

        flow._on_scan_progress(100, 100)
        flow._on_scan_progress(10, 100)

        values = [call.args[0] for call in callbacks["set_progress"].call_args_list]
        self.assertEqual(values, [RESTORE_SCAN_RANGE[1], RESTORE_SCAN_RANGE[1]])

    def test_legacy_restore_does_not_push_progress_after_busy_is_released(self) -> None:
        """판정만으로 끝나는 이전 형식 복원이 바쁨 해제로 곧 지워질 진행률을 밀지 않는지 검증

        - footer_bar.set_busy(False)가 막대를 숨기고 값을 0으로 되돌리므로 100%를 보내도 화면에 남지 않음
        """
        flow, session, _tasks, _resolver, callbacks = _flow()
        session.load.classifier = MagicMock(root_dir="C:/work", recursive=False)
        session.load.install_stored_rows.return_value = MagicMock(text="안내", tooltip="사유")

        flow.apply_resolved(_stored(legacy=True))

        callbacks["set_progress"].assert_not_called()
        callbacks["set_busy"].assert_called_once_with(False, "")


class RestoreFlowEndToEndProgressTests(unittest.TestCase):
    """복원 흐름과 작업 실행기를 실제로 이어 붙였을 때 막대가 확정값으로 단조 증가하는지 검증"""

    def test_restore_flow_advances_smoothly_from_scan_to_evaluation(self) -> None:
        """판정 0%에서 평가 100%까지 확정 퍼센트가 뒤로 가지 않고, 판정 뒤 무한 진행으로 되돌아가지 않는지 검증"""
        host = MagicMock()
        host.frame_analysis = MagicMock()
        host.active_worker = None
        tasks = TaskRunner(host)
        session = MagicMock()
        clf = MagicMock(root_dir="C:/work", recursive=False)
        session.load.classifier = clf
        flow = RestoreFlow(
            session, tasks, QObject(), host.set_busy_state, host.set_status_text,
            host.set_progress, MagicMock(), MagicMock(),
        )

        with (
            patch.object(restore_flow_mod, "is_analyzed_dir", return_value=True),
            patch.object(flow._resolver, "start"),
            patch("src.gui.controllers.task_runner.ClassifierWorker") as worker_cls,
            patch.object(TaskRunner, "_record_analyzed"),
        ):
            flow.start()
            host.set_progress_pending.reset_mock()
            flow._on_scan_progress(500, 1000)
            flow._on_scan_progress(1000, 1000)
            flow.apply_resolved(_stored())

            clf_worker = worker_cls.return_value
            evaluate_callback = clf_worker.evaluate_progress.connect.call_args.args[0]
            evaluate_callback(250, 1000)
            evaluate_callback(500, 1000)

        values = [call.args[0] for call in host.set_progress.call_args_list]
        evaluate_range = stage_progress_range(STAGE_EVALUATE, RESTORE_EVALUATION_RANGE)
        self.assertEqual(
            values,
            [
                0,
                30,
                RESTORE_SCAN_RANGE[1],
                scale_progress(250, 1000, evaluate_range),
                scale_progress(500, 1000, evaluate_range),
            ],
        )
        self.assertEqual(values, sorted(values))
        host.set_progress_pending.assert_not_called()
        for call in host.set_progress.call_args_list:
            self.assertIn("%", call.args[1])
            self.assertIn("남", call.args[1])

    def test_restore_flow_advances_through_hidden_phase2_stages(self) -> None:
        """판정 뒤 캐시/화질 확인 하위 단계 진행이 60%에 멈추지 않고 막대를 채우는지 검증"""
        host = MagicMock()
        host.frame_analysis = MagicMock()
        host.active_worker = None
        tasks = TaskRunner(host)
        session = MagicMock()
        clf = MagicMock(root_dir="C:/work", recursive=False)
        session.load.classifier = clf
        flow = RestoreFlow(
            session, tasks, QObject(), host.set_busy_state, host.set_status_text,
            host.set_progress, MagicMock(), MagicMock(),
        )

        with (
            patch.object(restore_flow_mod, "is_analyzed_dir", return_value=True),
            patch.object(flow._resolver, "start"),
            patch("src.gui.controllers.task_runner.ClassifierWorker") as worker_cls,
            patch.object(TaskRunner, "_record_analyzed"),
        ):
            flow.start()
            host.set_progress.reset_mock()
            flow._on_scan_progress(1000, 1000)
            flow.apply_resolved(_stored())

            clf_worker = worker_cls.return_value
            stage_callback = clf_worker.stage_progress.connect.call_args.args[0]
            stage_callback(STAGE_LOCATE, 100, 100)
            stage_callback(STAGE_CACHE, 100, 100)
            stage_callback(STAGE_FRAME_CACHE, 100, 100)

        values = [call.args[0] for call in host.set_progress.call_args_list]
        self.assertEqual(values, sorted(values))
        # 판정 끝 60%를 넘어 하위 단계가 각자 구간을 채우며 60%에 멈추지 않음
        locate_end = stage_progress_range(STAGE_LOCATE, RESTORE_EVALUATION_RANGE)
        cache_end = stage_progress_range(STAGE_CACHE, RESTORE_EVALUATION_RANGE)
        frame_cache_end = stage_progress_range(STAGE_FRAME_CACHE, RESTORE_EVALUATION_RANGE)
        self.assertEqual(
            values[-3:],
            [
                locate_end[0] + locate_end[1],
                cache_end[0] + cache_end[1],
                frame_cache_end[0] + frame_cache_end[1],
            ],
        )
        self.assertGreater(values[-1], RESTORE_SCAN_RANGE[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""작업 실행기(TaskRunner)의 완료 로그, 복원 요약 한 줄, 취소와 후속 단계 연결을 검증"""

import time
import unittest
from collections.abc import Callable
from unittest.mock import MagicMock, patch

from src.core.eta import (
    STAGE_CACHE,
    STAGE_EVALUATE,
    STAGE_FRAME_CACHE,
    STAGE_LOCATE,
    STAGE_PROBE,
    ProgressEstimate,
    ProgressEstimator,
    scale_progress,
    stage_progress_range,
)
from src.gui.controllers.task_runner import TaskRunner, format_completion_status
from src.gui.controllers.worker import ClassifierWorker
from src.gui.logging_bridge import GuiLogBridge
from tests._factories import make_eval, make_report, make_video


class _CountingEstimator(ProgressEstimator):
    """estimate 호출을 세어 파일 진행 추정기가 하위 단계에 쓰이는지 확인하는 추정기"""

    def __init__(self, clock: Callable[[], float]) -> None:
        super().__init__(clock)
        self.calls: int = 0

    def estimate(self, done: float, total: int) -> ProgressEstimate:
        """호출을 세고 상위 구현에 그대로 맡김"""
        self.calls += 1
        return super().estimate(done, total)


def _runner() -> tuple[TaskRunner, MagicMock]:
    """호스트 대역을 붙인 작업 실행기"""
    host = MagicMock()
    host.frame_analysis = MagicMock()
    host.active_worker = None
    return TaskRunner(host), host


class TaskRunnerLoggingTests(unittest.TestCase):
    """분석 완료 로그가 영상별 줄과 복원 요약 한 줄을 구분해 남기는지 검증"""

    def test_analysis_completion_logs_one_line_per_video(self) -> None:
        """빠른 분석 완료가 영상마다 권장 처리와 판정 사유를 한 줄로 기록하는지 검증"""
        runner, _host = _runner()
        evaluations = [
            make_eval(video=make_video(filename="a.mp4")),
            make_eval(video=make_video(filename="b.mp4")),
            make_eval(video=make_video(filename="c.mp4")),
        ]
        report = make_report(evaluations, root_dir="C:/dummy")
        with self.assertLogs("src.gui.controllers.task_runner", level="INFO") as logs:
            runner.handle_completed(ClassifierWorker.TASK_ANALYZE_FAST, report)
        expected = [
            f"INFO:src.gui.controllers.task_runner:영상 분석 결과: {ev.video.filename}, "
            f"{ev.action_label}, {ev.reason_label}"
            for ev in evaluations
        ]
        self.assertEqual([line for line in logs.output if line in expected], expected)

    def test_failed_or_missing_report_logs_no_video_lines(self) -> None:
        """실패했거나 리포트가 없으면 영상별 결과 줄을 남기지 않는지 검증"""
        runner, _host = _runner()
        with self.assertLogs("src.gui.controllers.task_runner", level="INFO") as logs:
            runner.handle_completed(ClassifierWorker.TASK_ANALYZE_FAST, None)
        self.assertFalse(any("영상 분석 결과" in line for line in logs.output))
        with patch("src.gui.controllers.task_runner.QMessageBox.critical"), self.assertLogs(
            "src.gui.controllers.task_runner", level="ERROR"
        ) as failed:
            runner.handle_failed("실패")
        self.assertFalse(any("영상 분석 결과" in line for line in failed.output))

    def test_volume_guard_keeps_the_log_bridge_fast_for_3000_lines(self) -> None:
        """영상 3000개를 빠른 분석으로 기록해도 로그 갱신이 1초 미만인지 검증"""
        runner, _host = _runner()
        evaluations = [
            make_eval(video=make_video(filename=f"v{index}.mp4")) for index in range(3000)
        ]
        report = make_report(evaluations, root_dir="C:/dummy")
        logs: list[str] = []
        bridge = GuiLogBridge(on_log=logs.append)
        bridge.attach("src")
        self.addCleanup(bridge.detach, "src")
        started = time.perf_counter()
        runner.handle_completed(ClassifierWorker.TASK_ANALYZE_FAST, report)
        self.assertLess(time.perf_counter() - started, 1.0)
        per_video = [line for line in logs if "영상 분석 결과" in line]
        self.assertEqual(len(per_video), 3000)

    def test_restore_completion_logs_one_summary_line_instead_of_per_video(self) -> None:
        """시작 복원 완료는 영상별 줄 대신 요약 한 줄만 남기는지 검증"""
        runner, host = _runner()
        evaluations = [
            make_eval(video=make_video(filename=f"v{index}.mp4")) for index in range(5)
        ]
        report = make_report(evaluations, root_dir="C:/dummy", encoded_count=3)
        with self.assertLogs("src.gui.controllers.task_runner", level="INFO") as logs:
            runner.handle_completed(ClassifierWorker.TASK_ANALYZE_FAST, report, restore=True)
        self.assertFalse(any("영상 분석 결과" in line for line in logs.output))
        summary = [line for line in logs.output if "이전 분석 결과 복원" in line]
        self.assertEqual(len(summary), 1)
        self.assertIn("5개 영상", summary[0])
        self.assertIn("인코딩 대상 3개", summary[0])
        host.apply_report.assert_called_once_with(report)

    def test_restore_completion_without_report_logs_no_video_lines(self) -> None:
        """복원 작업이 리포트 없이 끝나면 영상별 줄을 남기지 않는지 검증"""
        runner, _host = _runner()
        with self.assertLogs("src.gui.controllers.task_runner", level="INFO") as logs:
            runner.handle_completed(ClassifierWorker.TASK_ANALYZE_FAST, None, restore=True)
        self.assertFalse(any("영상 분석 결과" in line for line in logs.output))
        self.assertTrue(any("분석 완료: 총 0개 영상" in line for line in logs.output))

    def test_launch_restore_flag_is_forwarded_to_completion_handler(self) -> None:
        """복원 실행이 완료 처리에 복원 표시를 넘겨 요약 한 줄 경로를 타는지 검증"""
        runner, _host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        report = make_report([make_eval(video=make_video(filename="a.mp4"))])
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker") as worker_cls,
            patch.object(runner, "handle_completed") as completed,
            patch.object(runner, "_record_analyzed"),
            self.assertLogs("src.gui.controllers.task_runner", level="INFO"),
        ):
            runner.launch(clf, ClassifierWorker.TASK_ANALYZE_FAST, restore=True)
            clf_worker = worker_cls.return_value
            # - 시그널 연결 람다를 그대로 불러 완료 처리로 전달되는 값을 확인
            callback = clf_worker.task_completed.connect.call_args_list[0].args[0]
            callback(ClassifierWorker.TASK_ANALYZE_FAST, report)
        completed.assert_called_once_with(
            ClassifierWorker.TASK_ANALYZE_FAST, report, restore=True
        )
        clf_worker.start.assert_called_once_with()


class TaskRunnerLifecycleTests(unittest.TestCase):
    """취소 요청, 완료 상태 문구와 정밀 분석 뒤 후속 단계 연결을 검증"""

    def test_cancel_requests_stop_on_the_running_worker(self) -> None:
        """실행 중인 작업 취소가 워커에 중단을 요청하고 상태를 알리는지 검증"""
        runner, host = _runner()
        worker = MagicMock()
        worker.isRunning.return_value = True
        host.active_worker = worker

        runner.cancel()

        worker.cancel.assert_called_once_with()
        host.set_status_text.assert_called_once_with("작업 중단 요청 중...")

    def test_cancel_does_nothing_without_a_running_worker(self) -> None:
        """실행 중인 워커가 없으면 취소가 아무 상태도 바꾸지 않는지 검증"""
        runner, host = _runner()

        runner.cancel()

        host.set_status_text.assert_not_called()

    def test_format_completion_status_maps_builtin_task_types(self) -> None:
        """작업 유형별 완료 상태 문구를 검증"""
        self.assertEqual(
            format_completion_status(ClassifierWorker.TASK_ANALYZE_FAST, None),
            "분석 완료: 총 0개 영상",
        )

    def test_full_analysis_completion_runs_the_follow_up_stage(self) -> None:
        """정밀 분석 완료가 상태 줄 정리 뒤에 후속 단계를 부르고, 실패와 취소 시 후속 예약을 비우는지 검증"""
        runner, host = _runner()
        events: list[str] = []
        host.set_status_text.side_effect = lambda text, *_a: events.append(f"status:{text}")
        host.frame_analysis.on_analysis_finished.side_effect = lambda: events.append("followup")
        runner.handle_completed(ClassifierWorker.TASK_ANALYZE_FULL, MagicMock(total_count=1))
        host.frame_analysis.on_analysis_finished.assert_called_once_with()
        self.assertEqual(events, ["status:", "followup"])
        runner.handle_completed(ClassifierWorker.TASK_ANALYZE_FAST, MagicMock(total_count=1))
        self.assertEqual(host.frame_analysis.on_analysis_finished.call_count, 1)
        runner.handle_cancelled("작업이 중단되었습니다.")
        host.frame_analysis.clear_pending_followup.assert_called_once_with()
        with patch("src.gui.controllers.task_runner.QMessageBox.critical"):
            runner.handle_failed("오류")
        self.assertEqual(host.frame_analysis.clear_pending_followup.call_count, 2)


class TaskRunnerProgressTests(unittest.TestCase):
    """복원 2단계 진행이 무한 진행이 아니라 확정 퍼센트와 남은 시간으로 이어지는지 검증"""

    def test_restore_launch_does_not_revert_to_indeterminate_bar(self) -> None:
        """진행 구간을 넘긴 복원 실행이 무한 진행 막대로 되돌리지 않는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        host.set_progress_pending.assert_not_called()

    def test_normal_launch_still_shows_indeterminate_bar_until_ffprobe_reports(self) -> None:
        """일반 분석은 종전처럼 무한 진행 막대로 시작하는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(clf, ClassifierWorker.TASK_ANALYZE_FAST)

        host.set_progress_pending.assert_called_once_with()

    def test_evaluate_progress_maps_into_the_restore_range_and_shows_remaining_time(self) -> None:
        """평가 진행이 넘긴 구간 안 퍼센트로 이어지고 남은 시간 문구를 담는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        runner.handle_evaluate_progress(0, 100)
        runner.handle_evaluate_progress(100, 100)

        values = [call.args[0] for call in host.set_progress.call_args_list]
        evaluate_range = stage_progress_range(STAGE_EVALUATE, (60, 40))
        self.assertEqual(
            values,
            [
                scale_progress(0, 100, evaluate_range),
                scale_progress(100, 100, evaluate_range),
            ],
        )
        self.assertEqual(values[0], evaluate_range[0])
        running, finished = (call.args[1] for call in host.set_progress.call_args_list)
        self.assertIn("남은 시간", running)
        self.assertEqual(finished, "100%")

    def test_evaluate_progress_never_jumps_backward(self) -> None:
        """늦게 도착한 작은 완료 수가 진행률을 뒤로 돌리지 않는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        runner.handle_evaluate_progress(90, 100)
        runner.handle_evaluate_progress(10, 100)

        values = [call.args[0] for call in host.set_progress.call_args_list]
        evaluate_range = stage_progress_range(STAGE_EVALUATE, (60, 40))
        self.assertEqual(
            values,
            [scale_progress(90, 100, evaluate_range), scale_progress(90, 100, evaluate_range)],
        )

    def test_file_progress_without_range_still_reports_full_percent(self) -> None:
        """진행 구간을 넘기지 않은 일반 분석은 파일 진행을 0~100%로 계산하는지 검증"""
        runner, host = _runner()

        runner.handle_progress(3, 10, "clip.mp4")

        self.assertEqual(host.set_progress.call_args.args[0], 30)
        host.set_status_text.assert_called_once_with("[3/10] clip.mp4")

    def test_finished_progress_drops_the_remaining_time_text(self) -> None:
        """완료분이 한꺼번에 보고돼 추정 표본이 없어도 100%에는 남은 시간 문구를 붙이지 않는지 검증"""
        runner, host = _runner()

        runner.handle_progress(10, 10, "clip.mp4")

        self.assertEqual(host.set_progress.call_args.args[1], "100%")

    def test_stage_progress_advances_the_restore_bar_between_stages(self) -> None:
        """캐시/화질 확인 하위 단계 진행이 60%에서 멈추지 않고 각자 구간을 채우는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        runner.handle_stage_progress(STAGE_CACHE, 0, 100)
        runner.handle_stage_progress(STAGE_CACHE, 100, 100)
        runner.handle_stage_progress(STAGE_FRAME_CACHE, 100, 100)

        values = [call.args[0] for call in host.set_progress.call_args_list]
        cache_range = stage_progress_range(STAGE_CACHE, (60, 40))
        frame_cache_range = stage_progress_range(STAGE_FRAME_CACHE, (60, 40))
        self.assertEqual(values[0], cache_range[0])
        self.assertEqual(values[1], cache_range[0] + cache_range[1])
        self.assertEqual(values[2], frame_cache_range[0] + frame_cache_range[1])
        self.assertEqual(values, sorted(values))
        self.assertGreater(values[0], 60)

    def test_stage_progress_is_ignored_for_ordinary_analysis(self) -> None:
        """진행 구간이 없는 일반 분석은 하위 단계 진행을 표시하지 않는지 검증"""
        runner, host = _runner()

        runner.handle_stage_progress(STAGE_CACHE, 50, 100)

        host.set_progress.assert_not_called()

    def test_stage_progress_ignores_the_evaluation_stage(self) -> None:
        """평가 단계는 evaluate_progress가 그리므로 하위 단계 진행에서 건너뛰는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        runner.handle_stage_progress(STAGE_EVALUATE, 50, 100)

        host.set_progress.assert_not_called()

    def test_stage_progress_uses_a_separate_estimator(self) -> None:
        """하위 단계 진행이 파일 프로빙 추정기를 쓰지 않아 분석 이력 기록 표본이 유지되는지 검증"""
        runner, _host = _runner()
        now = [0.0]
        counting = _CountingEstimator(lambda: now[0])
        runner._estimator = counting
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        runner.handle_progress(10, 10, "a.mp4")
        runner.handle_progress(30, 30, "b.mp4")
        now[0] = 30.0
        seeded = runner._estimator.seconds_per_item(100)
        self.assertIsNotNone(seeded)
        probe_calls = counting.calls

        runner.handle_stage_progress(STAGE_CACHE, 50, 100)

        self.assertEqual(counting.calls, probe_calls)
        self.assertEqual(runner._estimator.seconds_per_item(100), seeded)

    def test_stage_change_restarts_the_stage_estimator(self) -> None:
        """단계가 바뀔 때만 하위 단계 추정을 새로 잡아 앞 단계 표본이 뒤 단계 ETA를 부풀리지 않게 하는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        with patch.object(runner._stage_estimator, "start") as restart:
            runner.handle_stage_progress(STAGE_LOCATE, 10, 100)
            runner.handle_stage_progress(STAGE_LOCATE, 20, 100)
            runner.handle_stage_progress(STAGE_CACHE, 5, 100)
            runner.handle_stage_progress(STAGE_CACHE, 6, 100)

        self.assertEqual(restart.call_count, 2)
        host.set_status_text.assert_called_with("이전 분석 캐시 확인 중 [6/100]")

    def test_probe_stage_keeps_the_current_file_status_line(self) -> None:
        """파일 프로빙 단계 진행이 파일명이 든 상태 줄을 덮어쓰지 않는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        runner.handle_progress(7, 300, "clip.mp4")
        host.set_status_text.reset_mock()

        runner.handle_stage_progress(STAGE_PROBE, 7, 300)

        host.set_status_text.assert_called_once_with("[7/300] clip.mp4")

    def test_stage_progress_ignores_an_unmapped_stage(self) -> None:
        """표에 없는 단계 이름은 전체 구간 폴백 없이 표시하지 않는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        host.set_progress.reset_mock()
        host.set_status_text.reset_mock()

        runner.handle_stage_progress("알 수 없는 단계", 5, 10)

        host.set_progress.assert_not_called()
        host.set_status_text.assert_not_called()


class TaskRunnerPhaseSplitTests(unittest.TestCase):
    """단계마다 전체 수가 바뀌어도 진행률이 100%로 고정되지 않는지 검증"""

    def test_restore_file_phase_reaching_full_does_not_pin_the_evaluation(self) -> None:
        """복원 파일 프로빙이 앞 절반 구간을 다 채워도 평가가 100%로 고정되지 않는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        runner.handle_progress(30, 60, "a.mp4")
        runner.handle_progress(60, 60, "b.mp4")
        runner.handle_evaluate_progress(250, 1500)
        runner.handle_evaluate_progress(1500, 1500)

        values = [call.args[0] for call in host.set_progress.call_args_list]
        # 파일 프로빙은 자기 하위 구간만, 평가는 마지막 하위 구간을 이어 받아 100% 핀 고정이 없음
        probe_range = stage_progress_range(STAGE_PROBE, (60, 40))
        evaluate_range = stage_progress_range(STAGE_EVALUATE, (60, 40))
        self.assertEqual(
            values,
            [
                scale_progress(30, 60, probe_range),
                scale_progress(60, 60, probe_range),
                scale_progress(250, 1500, evaluate_range),
                100,
            ],
        )
        self.assertEqual(values, sorted(values))

    def test_probe_total_change_resets_the_bar_for_ordinary_analysis(self) -> None:
        """일반 분석에서 carried_names 묶음으로 total이 바뀌면 진행률을 다시 계산하는지 검증"""
        runner, host = _runner()

        runner.handle_progress(30, 60, "a.mp4")
        runner.handle_progress(60, 60, "b.mp4")
        runner.handle_progress(1000, 3000, "c.mp4")
        runner.handle_progress(3000, 3000, "d.mp4")

        values = [call.args[0] for call in host.set_progress.call_args_list]
        self.assertEqual(values, [50, 100, 33, 100])

    def test_evaluation_phase_starts_a_fresh_estimate(self) -> None:
        """평가 첫 진입이 프로빙 경과 시간을 물려받지 않아 남은 시간을 새로 계산하는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        runner.handle_progress(60, 60, "a.mp4")
        host.set_progress.reset_mock()
        runner.handle_evaluate_progress(250, 3000)

        detail = host.set_progress.call_args.args[1]
        self.assertIn("남은 시간 계산 중", detail)

    def test_restore_evaluation_status_names_the_restore(self) -> None:
        """복원 평가 상태 줄이 일반 분석이 아니라 복원임을 드러내는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(
                clf,
                ClassifierWorker.TASK_ANALYZE_FAST,
                restore=True,
                progress_range=(60, 40),
            )

        runner.handle_evaluate_progress(250, 3000)

        self.assertEqual(host.set_status_text.call_args.args[0], "이전 분석 결과 복원 중 [250/3000]")

    def test_ordinary_evaluation_status_keeps_the_analysis_wording(self) -> None:
        """일반 분석 평가 상태 줄은 분석 중 문구를 유지하는지 검증"""
        runner, host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
        ):
            runner.launch(clf, ClassifierWorker.TASK_ANALYZE_FAST, progress_range=(60, 40))

        runner.handle_evaluate_progress(10, 100)

        self.assertEqual(host.set_status_text.call_args.args[0], "분석 중 [10/100]")

    def test_completion_records_the_probe_sample_not_the_evaluation(self) -> None:
        """완료 기록이 평가 건수와 프로빙 경과를 섞지 않고 프로빙 표본만 남기는지 검증"""
        runner, _host = _runner()
        clf = MagicMock(root_dir="C:/dummy", recursive=False)
        report = make_report([make_eval(video=make_video(filename="a.mp4"))])
        with (
            patch("src.gui.controllers.task_runner.ClassifierWorker"),
            patch.object(runner, "_record_analyzed"),
            patch("src.gui.controllers.task_runner.record_seconds_per_item") as record,
        ):
            runner.launch(clf, ClassifierWorker.TASK_ANALYZE_FAST)
            runner.handle_progress(60, 60, "a.mp4")
            runner.handle_evaluate_progress(3000, 3000)
            runner.handle_completed(ClassifierWorker.TASK_ANALYZE_FAST, report)

        record.assert_called_once()
        _mode, seconds_per_item = record.call_args.args
        self.assertIsNone(seconds_per_item)

    def test_completion_without_probing_records_nothing(self) -> None:
        """파일 프로빙 표본이 없으면 소요 시간 이력을 남기지 않는지 검증"""
        runner, _host = _runner()
        report = make_report([make_eval(video=make_video(filename="a.mp4"))])
        with patch("src.gui.controllers.task_runner.record_seconds_per_item") as record:
            runner.handle_completed(ClassifierWorker.TASK_ANALYZE_FAST, report)

        record.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)

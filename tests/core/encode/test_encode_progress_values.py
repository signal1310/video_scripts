"""인코딩 진행 창 수치 계산과 표기(encode_progress_values)의 단위 테스트"""

import os
import unittest

from src.core.encode.encode_discard_detail import DiscardReasons
from src.core.encode.encode_progress_values import (
    TONE_GREW,
    TONE_NONE,
    TONE_SAVED,
    DiscardRow,
    ResultLine,
    ResultRow,
    SizeChange,
    average_speed,
    batch_speed_values,
    bytes_to_mb,
    discard_change,
    display_fraction,
    expected_output_bytes,
    frames_text,
    mean_speed,
    original_kbps,
    quality_text,
    reached_position_sec,
    resolution_text,
    result_lines,
    result_path_text,
    saved_summary_text,
    saved_totals,
    size_change,
    size_text,
    speed_summary_text,
    total_size_change_text,
)
from src.core.encode.encode_state import EncodeState

MB_BYTES: int = 1024 * 1024


class TestFormatting(unittest.TestCase):
    """값 없음 표기와 자리수, 해상도 규격 표기"""

    def test_missing_values_show_no_value_text(self) -> None:
        """값이 없으면 모든 표기 함수가 정보 없음을 돌려주는지 검증"""
        self.assertEqual(size_text(None), "정보 없음")
        self.assertEqual(frames_text(None), "정보 없음")
        self.assertEqual(quality_text(None), "정보 없음")
        self.assertEqual(speed_summary_text(None, None), "현재 정보 없음, 평균 정보 없음")

    def test_values_are_formatted_with_separators_and_precision(self) -> None:
        """프레임 수는 천 단위 쉼표, 품질 값은 소수 한 자리, 용량은 자동 단위로 표기되는지 검증"""
        self.assertEqual(frames_text(90480), "90,480")
        self.assertEqual(quality_text(22.0), "22.0")
        self.assertEqual(size_text(1024.0 + 512.0), "1.5 GB")
        self.assertEqual(size_text(51.0), "51.0 MB")

    def test_resolution_text_uses_tier_display_or_no_scale(self) -> None:
        """축소하지 않으면 축소 안 함, 규격이 있으면 규격 표기를 쓰는지 검증"""
        self.assertEqual(resolution_text(None), "축소 안 함")
        self.assertEqual(resolution_text((1920, 1080)), "1080p")
        self.assertEqual(resolution_text((3840, 2160)), "4K")
        self.assertEqual(resolution_text((1280, 720)), "720p")

    def test_speed_summary_joins_current_and_average(self) -> None:
        """전체 속도 칸이 현재와 평균을 같은 형식으로 잇는지 검증"""
        self.assertEqual(speed_summary_text(2.11, 0.7), "현재 2.11배, 평균 0.70배")


class TestProgressMath(unittest.TestCase):
    """진행 비율, 평균 속도, 측정된 배속 평균 계산"""

    def test_display_fraction_prefers_out_time_then_frames(self) -> None:
        """진행 위치가 있으면 그 값으로, 없으면 프레임 수 기준으로, 둘 다 없으면 None으로 계산하는지 검증"""
        self.assertAlmostEqual(display_fraction(300.0, 9000, 600.0, 30.0) or 0.0, 0.5)
        self.assertAlmostEqual(display_fraction(None, 9000, 600.0, 30.0) or 0.0, 0.5)
        self.assertEqual(display_fraction(None, 99999, 600.0, 30.0), 1.0)
        self.assertIsNone(display_fraction(None, None, 600.0, 30.0))
        self.assertIsNone(display_fraction(None, 10, 0.0, 30.0))
        self.assertIsNone(display_fraction(None, 10, 600.0, 0.0))

    def test_average_speed_needs_positive_processed_and_elapsed(self) -> None:
        """처리한 길이와 경과 시간이 모두 양수일 때만 배속을 계산하는지 검증"""
        self.assertEqual(average_speed(600.0, 300.0), 2.0)
        self.assertIsNone(average_speed(0.0, 300.0))
        self.assertIsNone(average_speed(600.0, 0.0))

    def test_original_kbps_is_the_average_bitrate_of_the_source(self) -> None:
        """원본 크기와 길이로 평균 비트레이트를 구하고, 값을 모르면 None인지 검증"""
        self.assertEqual(original_kbps(1000 * 1000 // 8 * 10, 10.0), 1000.0)
        self.assertIsNone(original_kbps(0, 10.0))
        self.assertIsNone(original_kbps(100, 0.0))

    def test_mean_speed_skips_missing_values(self) -> None:
        """측정되지 않은 배속은 평균에서 빼고, 모두 없으면 None을 돌려주는지 검증"""
        self.assertEqual(mean_speed([1.0, None, 2.0]), 1.5)
        self.assertIsNone(mean_speed([None]))


class TestResults(unittest.TestCase):
    """결과 크기 변화, 결과 경로, 완료분 절약 합계"""

    def test_size_change_shows_both_sizes_and_percent(self) -> None:
        """결과가 있으면 원본에서 결과로 바뀐 크기와 변화율을, 없으면 빈 표시를 쓰는지 검증"""
        self.assertEqual(size_change(51 * MB_BYTES, None), SizeChange())
        self.assertEqual(
            size_change(100 * MB_BYTES, 44 * MB_BYTES),
            SizeChange("100.0 MB → 44.0 MB", "-56.0 MB (-56%)", TONE_SAVED),
        )
        self.assertEqual(size_change(0, 0), SizeChange("0.0 MB → 0.0 MB", "0.0 MB (+0%)", TONE_NONE))
        self.assertEqual(size_change(100 * MB_BYTES, 106 * MB_BYTES).tone, TONE_GREW)

    def test_result_path_is_relative_to_the_work_folder(self) -> None:
        """결과 경로가 작업 폴더 기준 상대 경로로 표시되는지 검증"""
        root = os.path.join("work", "root")
        output = os.path.join(root, "_인코딩결과", "clip.mp4")
        self.assertEqual(result_path_text(output, root), "결과: " + os.path.join("_인코딩결과", "clip.mp4"))

    def test_saved_totals_sum_completed_rows_only_where_values_exist(self) -> None:
        """완료분의 실제 절약 합계와 예상 절약 합계를 합치고, 예상 값이 없는 행은 예상 합계에서 빼는지 검증"""
        rows = [
            ResultRow("a", "a.out", 100 * MB_BYTES, 50 * MB_BYTES, 40.0),
            ResultRow("b", "b.out", 20 * MB_BYTES, 15 * MB_BYTES, None),
        ]
        actual, expected = saved_totals(rows)
        self.assertEqual(actual, 55.0)
        self.assertEqual(expected, 40.0)
        self.assertEqual(bytes_to_mb(MB_BYTES), 1.0)

    def test_rows_that_saved_nothing_are_left_out_of_totals(self) -> None:
        """절약으로 세지 않는 행은 절약 합계와 용량 변화 문구에서 모두 빠짐"""
        kept = ResultRow("a", "a.out", 100 * MB_BYTES, 50 * MB_BYTES, 40.0)
        forfeited = ResultRow("b", "b.out", 80 * MB_BYTES, 30 * MB_BYTES, 45.0, counts_as_saving=False)
        self.assertEqual(saved_totals([kept, forfeited]), (50.0, 40.0))
        self.assertEqual(total_size_change_text([kept, forfeited]), total_size_change_text([kept]))
        self.assertEqual(saved_totals([forfeited]), (None, None))
        self.assertEqual(total_size_change_text([forfeited]), "")

    def test_saved_totals_without_completed_rows_or_expected_values(self) -> None:
        """완료분이 없으면 둘 다 None이고, 예상 값이 전혀 없으면 예상만 None인지 검증"""
        self.assertEqual(saved_totals([]), (None, None))
        actual, expected = saved_totals([ResultRow("a", "a.out", 2 * MB_BYTES, MB_BYTES, None)])
        self.assertEqual(actual, 1.0)
        self.assertIsNone(expected)

    def test_saved_summary_text_shows_missing_side_as_no_value(self) -> None:
        """실제와 예상 문구가 같은 형식이며 없는 쪽은 정보 없음으로 나오는지 검증"""
        self.assertEqual(saved_summary_text(1.5 * 1024, None), "실제 1.5 GB, 예상 정보 없음")


class TestDiscardRows(unittest.TestCase):
    """폐기 행의 크기 문구: 예상 크기, 결과나 추정 크기, 원본보다 커진 정도를 크기 변화 칸에 씀"""

    def test_expected_output_is_the_source_minus_the_planned_saving(self) -> None:
        self.assertEqual(expected_output_bytes(100 * MB_BYTES, 40.0), 60 * MB_BYTES)
        self.assertEqual(expected_output_bytes(100 * MB_BYTES, -5.0), 105 * MB_BYTES)
        self.assertIsNone(expected_output_bytes(100 * MB_BYTES, None))

    def test_measured_result_shows_expected_size_and_how_much_larger_than_source(self) -> None:
        row = DiscardRow("a.mp4", 100 * MB_BYTES, 60 * MB_BYTES, 130 * MB_BYTES, estimated=False)
        self.assertEqual(
            discard_change(row), SizeChange("판정 예상 60.0 MB, 결과 130.0 MB", "(원본보다 30.0 MB 큼)", TONE_GREW)
        )

    def test_early_stop_marks_the_size_as_an_estimate(self) -> None:
        row = DiscardRow("a.mp4", 100 * MB_BYTES, 60 * MB_BYTES, 130 * MB_BYTES, estimated=True)
        self.assertEqual(discard_change(row).text, "판정 예상 60.0 MB, 추정 130.0 MB")

    def test_sample_prediction_uses_its_own_label(self) -> None:
        row = DiscardRow(
            "a.mp4", 100 * MB_BYTES, 60 * MB_BYTES, 130 * MB_BYTES, estimated=False, sample_predicted=True
        )
        self.assertEqual(discard_change(row).text, "판정 예상 60.0 MB, 사전 예측 130.0 MB")

    def test_missing_sizes_are_left_out_without_breaking_the_sentence(self) -> None:
        no_result = DiscardRow("a.mp4", 100 * MB_BYTES, 60 * MB_BYTES, None, estimated=False)
        self.assertEqual(discard_change(no_result), SizeChange("판정 예상 60.0 MB, 결과 크기 기록 없음"))
        no_expected = DiscardRow("a.mp4", 100 * MB_BYTES, None, 130 * MB_BYTES, estimated=False)
        self.assertEqual(discard_change(no_expected).text, "결과 130.0 MB")
        self.assertEqual(discard_change(no_expected).delta, "(원본보다 30.0 MB 큼)")

    def test_result_lines_take_the_discard_change_and_leave_the_path_out_of_the_name(self) -> None:
        root = os.path.join("work", "root")
        path = os.path.join(root, "a.mp4")
        discard = DiscardRow(path, 100 * MB_BYTES, 60 * MB_BYTES, 130 * MB_BYTES, estimated=False)
        lines = result_lines([(path, EncodeState.DISCARDED, "결과가 원본보다 큼")], {}, {path: root}, discards={path: discard})
        self.assertEqual(lines[0].change, "판정 예상 60.0 MB, 결과 130.0 MB")
        self.assertEqual((lines[0].delta, lines[0].tone), ("(원본보다 30.0 MB 큼)", TONE_GREW))
        self.assertEqual(lines[0].path_text, "")

    def test_only_discarded_lines_carry_a_detail(self) -> None:
        """폐기 줄만 내막을 담고 완료, 실패 줄은 그대로인지 검증"""
        root = os.path.join("work", "root")
        discarded = os.path.join(root, "a.mp4")
        done = os.path.join(root, "b.mp4")
        failed = os.path.join(root, "c.mp4")
        items = [
            (discarded, EncodeState.DISCARDED, "진행 중 중단(예상 크기 초과)"),
            (done, EncodeState.DONE, ""),
            (failed, EncodeState.FAILED, "인코딩 실패"),
        ]
        results = {done: ResultRow(done, os.path.join(root, "_인코딩결과", "b.mp4"), 100 * MB_BYTES, 40 * MB_BYTES, None)}
        discards = {discarded: DiscardRow(discarded, 100 * MB_BYTES, 60 * MB_BYTES, 130 * MB_BYTES, estimated=True)}
        lines = result_lines(items, results, {path: root for path in (discarded, done, failed)}, discards=discards)
        self.assertIsNotNone(lines[0].discard_detail)
        assert lines[0].discard_detail is not None
        self.assertEqual(lines[0].discard_detail.stage, "진행 중 판정")
        self.assertIsNone(lines[1].discard_detail)
        self.assertIsNone(lines[2].discard_detail)
        self.assertEqual((lines[1].change, lines[1].delta), ("100.0 MB → 40.0 MB", "-60.0 MB (-60%)"))

    def test_discard_detail_reads_the_reason_constants_passed_in(self) -> None:
        """사유 문구 묶음을 넘기면 사유만으로 단계를 가리고, 넘기지 않아도 줄은 만들림"""
        path = os.path.join("work", "root", "a.mp4")
        discards = {path: DiscardRow(path, 100 * MB_BYTES, 60 * MB_BYTES, 130 * MB_BYTES, estimated=False)}
        reasons = DiscardReasons(early_stop="조기 중단 사유")
        lines = result_lines(
            [(path, EncodeState.DISCARDED, "조기 중단 사유")],
            {},
            {},
            discards=discards,
            discard_reasons=reasons,
        )
        assert lines[0].discard_detail is not None
        self.assertEqual(lines[0].discard_detail.stage, "진행 중 판정")
        plain = result_lines([(path, EncodeState.DISCARDED, "조기 중단 사유")], {}, {}, discards=discards)
        assert plain[0].discard_detail is not None
        self.assertEqual(plain[0].discard_detail.stage, "사후 검사")

    def test_surge_done_line_is_flagged_for_the_caution_badge(self) -> None:
        """급증 상한을 넘고 배치된 완료 줄만 주의 배지 표시 플래그가 서는지 검증"""
        root = os.path.join("work", "root")
        surged = os.path.join(root, "a.mp4")
        plain = os.path.join(root, "b.mp4")
        items = [
            (surged, EncodeState.DONE, "원본 대비 +42% 급증"),
            (plain, EncodeState.DONE, ""),
        ]
        lines = result_lines(items, {}, {surged: root, plain: root})
        self.assertTrue(lines[0].surge_done)
        self.assertFalse(lines[1].surge_done)

    def test_surge_pending_line_is_flagged_for_the_replace_designated_button(self) -> None:
        """급증 상한을 넘어 보류한 교체 대기 줄만 그대로 교체 버튼 플래그가 서는지 검증"""
        root = os.path.join("work", "root")
        surged = os.path.join(root, "a.mp4")
        other = os.path.join(root, "b.mp4")
        items = [
            (surged, EncodeState.REPLACE_PENDING, "원본 대비 +42% 급증"),
            (other, EncodeState.REPLACE_PENDING, "교체 대기: 공유 위반"),
        ]
        lines = result_lines(items, {}, {surged: root, other: root})
        self.assertTrue(lines[0].surge_pending)
        self.assertFalse(lines[1].surge_pending)


class TestBatchLines(unittest.TestCase):
    """결과 줄 만들기와 전체 속도 문구: 끝난 항목만 줄로 만들고, 속도는 현재와 평균을 함께 계산"""

    def test_result_lines_skip_unfinished_items_and_fill_finished_ones(self) -> None:
        """대기와 진행 중 항목은 줄에서 빼고, 완료 결과는 결과 경로와 크기 변화를, 그 밖은 빈 표시를 쓰는지 검증"""
        root = os.path.join("work", "root")
        done = os.path.join(root, "a.mp4")
        items = [
            (done, EncodeState.DONE, ""),
            (os.path.join(root, "b.mp4"), EncodeState.PENDING, ""),
            (os.path.join(root, "c.mp4"), EncodeState.FAILED, "인코딩 실패"),
        ]
        output = os.path.join(root, "_인코딩결과", "a.mp4")
        lines = result_lines(items, {done: ResultRow(done, output, 100 * MB_BYTES, 40 * MB_BYTES, None)}, {done: root})
        self.assertEqual(
            lines,
            [
                ResultLine(
                    "a.mp4",
                    "결과: " + os.path.join("_인코딩결과", "a.mp4"),
                    "완료",
                    "100.0 MB → 40.0 MB",
                    "",
                    source_path=done,
                    delta="-60.0 MB (-60%)",
                    tone=TONE_SAVED,
                    compare_target=True,
                ),
                ResultLine("c.mp4", "", "실패", "", "인코딩 실패", source_path=os.path.join(root, "c.mp4")),
            ],
        )

    def test_replace_pending_line_is_marked_for_actions(self) -> None:
        """교체 대기 항목은 조작 버튼을 붙일 수 있도록 표시하고, 원본 경로를 함께 넘김"""
        root = os.path.join("work", "root")
        pending = os.path.join(root, "d.mp4")
        lines = result_lines(
            [(pending, EncodeState.REPLACE_PENDING, "교체 실패")],
            {pending: ResultRow(pending, os.path.join(root, "d.mp4.part"), 10 * MB_BYTES, 4 * MB_BYTES, None)},
            {pending: root},
        )
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].replace_pending)
        self.assertTrue(lines[0].compare_target)
        self.assertFalse(lines[0].compare_ready)
        self.assertEqual(lines[0].source_path, pending)

    def test_compare_ready_follows_the_result_row(self) -> None:
        """완료 결과 행이 비교 가능으로 표시되면 결과 줄도 비교 가능으로 표시함"""
        root = os.path.join("work", "root")
        done = os.path.join(root, "a.mp4")
        lines = result_lines(
            [(done, EncodeState.DONE, "")],
            {done: ResultRow(done, "out.mp4", 10, 4, None, compare_ready=True)},
            {done: root},
        )
        self.assertTrue(lines[0].compare_target)
        self.assertTrue(lines[0].compare_ready)

    def test_batch_speed_values_combine_running_and_processed_length(self) -> None:
        """현재 속도는 진행 중 영상의 배속 평균이고, 평균은 처리한 길이(완료와 진행 위치)를 경과 시간으로 나눈 값을 돌려줌"""
        current, average = batch_speed_values([1.25, None], [30.0], [600.0], 300.0)
        self.assertEqual(current, 1.25)
        assert average is not None
        self.assertAlmostEqual(average, 2.1, places=6)
        self.assertEqual(batch_speed_values([], [], [], 0.0), (None, None))

    def test_total_size_change_text_sums_completed_rows(self) -> None:
        """완료 결과의 원본 총합과 결과 총합을 화살표로 잇고, 완료분이 없으면 빈 문자열"""
        self.assertEqual(total_size_change_text([]), "")
        rows = [
            ResultRow("a", "a.out", 100 * MB_BYTES, 40 * MB_BYTES, None),
            ResultRow("b", "b.out", 200 * MB_BYTES, 110 * MB_BYTES, None),
        ]
        self.assertEqual(total_size_change_text(rows), "300.0 MB -> 150.0 MB")



class ResultLeftoverFlagTests(unittest.TestCase):
    """임시 파일이 남은 결과 줄은 위치 열기 대상이고, 같은 자리 임시 파일 실패 줄만 정리 대상"""

    def test_leftover_and_part_left_rows_are_flagged_and_done_rows_are_not(self) -> None:
        part_left = "임시 파일이 남아 있음(정리 필요)"
        items = [
            ("/r/a.mp4", EncodeState.REPLACE_PENDING, "교체"),
            ("/r/b.mp4", EncodeState.FAILED, part_left),
            ("/r/c.mp4", EncodeState.FAILED, "다른 실패"),
            ("/r/d.mp4", EncodeState.DONE, ""),
        ]
        results = {
            "/r/a.mp4": ResultRow("/r/a.mp4", "/r/_인코딩결과/a.mp4", 100, 50, None),
            "/r/c.mp4": ResultRow("/r/c.mp4", "/r/_인코딩결과/c.mp4", 100, 50, None),
        }
        flags = {line.name: (line.leftover, line.part_left) for line in result_lines(items, results, {}, part_left)}
        self.assertEqual(flags, {"a.mp4": (True, False), "b.mp4": (True, True), "c.mp4": (True, False), "d.mp4": (False, False)})


class ReachedPositionTests(unittest.TestCase):
    """처리한 길이 계산: 진행 위치가 있으면 그 값, 없으면 프레임 수를 초당 프레임으로 나눈 값, 둘 다 없으면 0, 원본 길이를 넘지 않음"""

    def test_out_time_wins_then_frames_divided_by_fps(self) -> None:
        self.assertEqual(reached_position_sec(40.0, 900, 60.0, 30.0), 40.0)
        self.assertEqual(reached_position_sec(None, 900, 60.0, 30.0), 30.0)

    def test_neither_position_nor_frames_gives_zero(self) -> None:
        self.assertEqual(reached_position_sec(None, None, 60.0, 30.0), 0.0)
        self.assertEqual(reached_position_sec(None, 900, 60.0, 0.0), 0.0)

    def test_position_never_exceeds_the_source_duration(self) -> None:
        self.assertEqual(reached_position_sec(90.0, None, 60.0, 30.0), 60.0)
        self.assertEqual(reached_position_sec(None, 2700, 60.0, 30.0), 60.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

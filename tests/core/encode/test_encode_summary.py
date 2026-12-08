"""인코딩 창 요약 탭의 순수 값 계산(encode_summary) 단위 테스트"""

import os
import unittest

from src.core.encode.encode_batch_book import (
    STATUS_DISCARDED,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_REPLACE_PENDING,
    STATUS_RUNNING,
    STATUS_SKIPPED,
)
from src.core.encode.encode_discard_detail import DiscardReasons
from src.core.encode.encode_progress_values import DiscardRow
from src.core.encode.encode_state import EncodeState
from src.core.encode.encode_summary import (
    NET_SAVED_EPSILON_MB,
    attention_box,
    attention_text,
    brief_summary_text,
    brief_values,
    delta_text,
    designation_caution_line,
    designation_counts,
    designation_saving_chip,
    designation_summary_line,
    designation_transform_chip,
    done_badge,
    done_count,
    final_speed_text,
    is_transform_target,
    net_saved_grew,
    net_saved_text,
    saving_text,
    status_chips,
    status_counts,
    target_count,
    target_line,
    transform_breakdown_tip,
    transform_surge_percent,
    transform_surge_text,
)
from src.core.resolution_tiers import ENCODE_DESIGNATION_KEY, ENCODE_EXCLUDE_KEY
from src.core.smart_action import SmartAction
from tests._factories import make_eval, make_video

MB_BYTES: int = 1024 * 1024


class EncodeSummaryTests(unittest.TestCase):
    """브리핑 카드, 상태 칩, 주의 안내, 성적표 문구를 검증"""

    def test_brief_values_use_targets_and_signed_savings(self) -> None:
        """대상 수와 현재, 예상 용량, 순 절약, 인코더 기준값, 결과 파일 처리를 한 번에 만듦"""
        evaluations = [
            make_eval(video=make_video(filename="a.mp4", vid_size_MB=100.0), expected_after_mb=50.0, expected_delta_mb=50.0),
            make_eval(video=make_video(filename="b.mp4", vid_size_MB=200.0), expected_after_mb=150.0, expected_delta_mb=50.0),
        ]
        values = brief_values(
            evaluations, baseline_quality=22.0, encoder_label="HEVC NVENC", result_policy_label="원본 보관 후 교체"
        )
        self.assertEqual(values.target, "2개")
        self.assertIn("->", values.size_change)
        self.assertEqual(values.net_saved, "100.0 MB 절약")
        self.assertEqual(values.encoder, "HEVC NVENC, 화질 기준값 22.0")
        self.assertEqual(values.result_policy, "원본 보관 후 교체")
        self.assertFalse(values.net_saved_grew)

    def test_brief_values_show_growth_or_no_change(self) -> None:
        """순 절약이 음수면 증가, 0에 가까우면 변화 없음으로 표기"""
        grew = brief_values(
            [make_eval(expected_delta_mb=-20.0)],
            baseline_quality=22.0,
            encoder_label="HEVC",
            result_policy_label="원본 교체",
        )
        same = brief_values(
            [make_eval(expected_delta_mb=0.0)],
            baseline_quality=22.0,
            encoder_label="HEVC",
            result_policy_label="원본 교체",
        )
        self.assertEqual(grew.net_saved, "20.0 MB 증가")
        self.assertEqual(same.net_saved, "변화 없음")
        self.assertTrue(grew.net_saved_grew)
        self.assertFalse(same.net_saved_grew)

    def test_delta_text_and_grew_flag_agree_on_the_epsilon_boundaries(self) -> None:
        """절약 문장과 색 판정이 같은 여유값에서 갈리고, 경계와 큰 값에서도 서로 어긋나지 않음"""
        epsilon = NET_SAVED_EPSILON_MB
        for delta, text, grew in (
            (epsilon, "변화 없음", False),
            (-epsilon, "변화 없음", False),
            (epsilon + 1.0, "1.1 MB 절약", False),
            (-epsilon - 1.0, "1.1 MB 증가", True),
            (0.0, "변화 없음", False),
            (5000.0, "4.9 GB 절약", False),
            (-5000.0, "4.9 GB 증가", True),
        ):
            with self.subTest(delta=delta):
                self.assertEqual(delta_text(delta), text)
                self.assertEqual(net_saved_grew(delta), grew)
        self.assertEqual(net_saved_text(100.0, 40.0), "60.0 MB 절약")
        self.assertEqual(net_saved_text(40.0, 100.0), "60.0 MB 증가")
        self.assertEqual(net_saved_text(100.0, 100.0), "변화 없음")
        self.assertFalse(net_saved_grew(100.0 - 40.0))
        self.assertTrue(net_saved_grew(40.0 - 100.0))

    def test_target_line_joins_the_count_and_the_size_change(self) -> None:
        """대상 줄은 대상 수와 예상 용량 변화를 쉼표로 이어 한 줄로 만듦"""
        self.assertEqual(target_line("12개", "24.8GB -> 21.7GB"), "대상 12개, 24.8GB -> 21.7GB")
        self.assertEqual(target_line("1/2개", "24.8GB -> 21.7GB"), "대상 1/2개, 24.8GB -> 21.7GB")

    def test_status_counts_and_chips_keep_a_fixed_order_with_nonzero_items_only(self) -> None:
        """상태별 개수를 세고 완료, 진행 중, 대기, 교체 대기, 폐기, 실패, 건너뜀 순서로 0개를 뺌"""
        items = [
            ("a", EncodeState.DONE, ""),
            ("b", EncodeState.DONE, ""),
            ("c", EncodeState.FAILED, "사유"),
            ("d", EncodeState.PENDING, ""),
        ]
        counts = status_counts(items)
        self.assertEqual(counts[STATUS_DONE], 2)
        self.assertEqual(counts[STATUS_FAILED], 1)
        self.assertEqual(
            status_chips(counts),
            ((STATUS_DONE, 2), (STATUS_PENDING, 1), (STATUS_FAILED, 1)),
        )
        self.assertEqual(done_count(items), 2)
        self.assertEqual(target_count(items), 4)
        self.assertEqual(done_badge(2, 4), "2/4개 완료")

    def test_all_status_labels_are_known(self) -> None:
        """일시중지와 무관한 모든 상태 코드가 상태 칩 순서에 들어가는지 검증"""
        items = [
            ("a", EncodeState.RUNNING, ""),
            ("b", EncodeState.DISCARDED, ""),
            ("c", EncodeState.REPLACE_PENDING, ""),
            ("d", EncodeState.SKIPPED, ""),
        ]
        counts = status_counts(items)
        statuses = [status for status, _count in status_chips(counts)]
        self.assertEqual(
            statuses,
            [STATUS_RUNNING, STATUS_REPLACE_PENDING, STATUS_DISCARDED, STATUS_SKIPPED],
        )

    def test_attention_text_lists_only_problem_states(self) -> None:
        """폐기, 실패, 교체 대기가 있을 때만 주의 안내를 만들고 없으면 빈 문자열"""
        self.assertEqual(attention_text({STATUS_DONE: 3}), "")
        text = attention_text({STATUS_DISCARDED: 1, STATUS_FAILED: 2, STATUS_DONE: 3})
        self.assertEqual(text, "주의가 필요한 영상 3개: 결과 폐기 1, 실패 2")

class AttentionBoxTests(unittest.TestCase):
    """완료 상자의 주의 줄: 0, 1, 3, 5개 항목과 세 상태, 한 줄 사유를 검증"""

    def test_no_attention_items_gives_an_empty_title_count(self) -> None:
        """주의 항목이 없으면 0개 제목에 줄도 안내도 없음"""
        box = attention_box([("a.mp4", EncodeState.DONE, "")])
        self.assertEqual(box.title, "주의가 필요한 영상 0개")
        self.assertEqual(box.items, ())
        self.assertEqual(box.more_text, "")
        self.assertEqual(box.total, 0)

    def test_one_item_keeps_every_field(self) -> None:
        """한 항목은 상태, 이름, 한 줄 사유를 그대로 담고 외 N개 줄은 없음"""
        box = attention_box([(os.path.join("root", "video6.mp4"), EncodeState.DISCARDED, "결과가 원본보다 큼")])
        self.assertEqual(box.title, "주의가 필요한 영상 1개")
        self.assertEqual(len(box.items), 1)
        item = box.items[0]
        self.assertEqual(item.status, STATUS_DISCARDED)
        self.assertEqual(item.name, "video6.mp4")
        self.assertEqual(item.reason, "결과가 원본보다 큼")
        self.assertEqual(item.source_path, os.path.join("root", "video6.mp4"))
        self.assertEqual(box.more_text, "")

    def test_three_items_are_all_shown_and_five_leave_two_in_the_more_row(self) -> None:
        """상한 세 줄까지 보이고, 넘는 항목은 외 N개 줄로 묶임"""
        for count, shown, more in ((3, 3, ""), (5, 3, "외 2개")):
            with self.subTest(count=count):
                items = [(f"v{index}.mp4", EncodeState.FAILED, "오류") for index in range(count)]
                box = attention_box(items)
                self.assertEqual(len(box.items), shown)
                self.assertEqual(box.total, count)
                self.assertEqual(box.title, f"주의가 필요한 영상 {count}개")
                self.assertEqual(box.more_text, more)

    def test_rows_follow_the_attention_status_order(self) -> None:
        """교체 대기, 실패, 결과 폐기가 섞여도 폐기, 실패, 교체 대기 순서로 놓임"""
        items = [
            ("p.mp4", EncodeState.REPLACE_PENDING, "교체 대기: 접근 거부"),
            ("f.mp4", EncodeState.FAILED, "인코딩 실패(종료 코드 1)"),
            ("d.mp4", EncodeState.DISCARDED, "결과가 원본보다 큼"),
        ]
        box = attention_box(items)
        self.assertEqual([item.status for item in box.items], [STATUS_DISCARDED, STATUS_FAILED, STATUS_REPLACE_PENDING])
        self.assertEqual(
            [item.name for item in box.items],
            ["d.mp4", "f.mp4", "p.mp4"],
        )

    def test_discarded_rows_use_the_discard_detail_summary(self) -> None:
        """결과 폐기 줄의 사유는 폐기 상세의 한 줄 요약이고, 실패는 넘어온 사유 첫 줄을 씀"""
        source = os.path.join("root", "d.mp4")
        discards = {
            source: DiscardRow(
                source_path=source,
                source_bytes=100 * MB_BYTES,
                expected_bytes=60 * MB_BYTES,
                measured_bytes=130 * MB_BYTES,
                estimated=True,
            )
        }
        reasons = DiscardReasons(early_stop="진행 중 중단, 예상 크기가 원본보다 큼")
        box = attention_box(
            [
                (source, EncodeState.DISCARDED, reasons.early_stop),
                ("f.mp4", EncodeState.FAILED, "인코딩 실패(종료 코드 1)\n두 번째 줄"),
            ],
            discards,
            reasons,
        )
        self.assertEqual(box.items[0].reason, "진행 중 판정, 추정 130.0 MB, 원본보다 30.0 MB 큼")
        self.assertEqual(box.items[1].reason, "인코딩 실패(종료 코드 1)")

    def test_brief_summary_line_joins_encoder_target_and_chips(self) -> None:
        """접힌 배치 요약은 인코더, 대상, 칩 문구를 쉼표로 잇고 빈 값은 뺌"""
        self.assertEqual(
            brief_summary_text("대상 16개, 5.1 GB -> 2.4 GB", "HEVC, 화질 기준값 28.5", "용량 절약 10개"),
            "HEVC, 화질 기준값 28.5, 대상 16개, 5.1 GB -> 2.4 GB, 용량 절약 10개",
        )
        self.assertEqual(brief_summary_text("대상 1개", "", ""), "대상 1개")

    def test_saving_and_speed_text_switch_between_live_and_final(self) -> None:
        """진행 중에는 완료분, 완료 후에는 최종 성적과 총 소요 시간을 씀

        - 완료 후 최종 성적에는 최종 용량 변화를 함께 넣고, 진행 중에는 넘겨도 쓰지 않음
        """
        self.assertTrue(saving_text(60.0, 80.0, finished=False).startswith("완료분 절약: 실제"))
        self.assertTrue(saving_text(60.0, 80.0, finished=True).startswith("최종 성적: 실제"))
        self.assertEqual(
            saving_text(60.0, 80.0, finished=True, size_change="160.0 MB -> 100.0 MB"),
            "최종 성적: 160.0 MB -> 100.0 MB, 실제 60.0 MB, 예상 80.0 MB",
        )
        self.assertEqual(
            saving_text(60.0, None, finished=False, size_change="160.0 MB -> 100.0 MB"),
            "완료분 절약: 실제 60.0 MB, 예상 정보 없음",
        )
        self.assertEqual(final_speed_text("02:30", "1.20배"), "총 소요 02:30, 평균 1.20배")


class DesignationCountTests(unittest.TestCase):
    """용량 절약과 변환 우선으로 나눈 대상 수와 시작 확인 창 요약 줄을 검증(제안 2.3절, 2.4절)"""

    def test_counts_split_saving_and_transform_targets(self) -> None:
        """절약 선별 대상과 직접 지정 대상을 나눠 세고, 직접 지정 중 인코딩 근거가 있는 영상을 함께 셈"""
        plain = make_eval(video=make_video(filename="a.mp4"))
        manual = make_eval(
            video=make_video(filename="b.mp4", has_encode_tag=False),
            smart_action=SmartAction.ENCODE_MANUAL,
        )
        manual_again = make_eval(
            video=make_video(filename="c.mp4", has_encode_tag=True),
            smart_action=SmartAction.ENCODE_MANUAL,
            encoded_evidence=True,
        )
        counts = designation_counts([plain, manual, manual_again])
        self.assertEqual(counts.total, 3)
        self.assertEqual(counts.saving, 1)
        self.assertEqual(counts.transform, 2)
        self.assertEqual(counts.already_designated, 1)

    def test_already_encoded_count_uses_keyword_evidence_too(self) -> None:
        """태그 상세는 없고 태그 이름 키워드만 있는 지정 영상도 이미 인코딩한 영상으로 셈(판정과 같은 근거)"""
        keyword_only = make_eval(
            video=make_video(filename="b.mp4", has_encode_tag=False, encode_keywords="re_encoded"),
            smart_action=SmartAction.ENCODE_MANUAL,
            encoded_evidence=True,
        )
        counts = designation_counts([keyword_only])
        self.assertEqual(counts.transform, 1)
        self.assertEqual(counts.already_designated, 1)

    def test_transform_count_follows_the_gate_purpose(self) -> None:
        """게이트 목적이 변환 우선인 키프레임 교정과 호환 인코딩도 직접 지정으로 셈(단일 기준)"""
        keyframe = make_eval(
            video=make_video(filename="k.mp4"),
            smart_action=SmartAction.ENCODE_OPT_KF,
            is_keyframe_exceeded=True,
        )
        compat = make_eval(video=make_video(filename="c.mp4"), smart_action=SmartAction.ENCODE_COMPAT)
        plain = make_eval(video=make_video(filename="p.mp4"))
        counts = designation_counts([keyframe, compat, plain])
        self.assertEqual(counts.transform, 2)
        self.assertEqual(counts.saving, 1)

    def test_exclude_designation_is_not_counted_as_transform(self) -> None:
        """인코딩 제외로 지정한 영상은 대상 목록에 섞여도 변환 우선으로 세지 않는지 검증"""
        excluded = make_eval(
            video=make_video(filename="x.mp4"),
            smart_action=SmartAction.PASS_MANUAL_EXCLUDE,
            manual_target=ENCODE_EXCLUDE_KEY,
        )
        self.assertFalse(is_transform_target(excluded))
        counts = designation_counts([excluded])
        self.assertEqual((counts.transform, counts.saving), (0, 1))
        self.assertEqual(transform_breakdown_tip(counts), "")
        self.assertEqual(counts.breakdown, ())

    def test_chips_show_the_split_the_designation_and_the_caution(self) -> None:
        """대상 줄과 두 목적 칩, 주의 줄 문구를 만들고 칩에는 개수와 상한만 담음"""
        counts = designation_counts(
            [
                make_eval(video=make_video(filename="a.mp4")),
                make_eval(video=make_video(filename="b.mp4"), smart_action=SmartAction.ENCODE_MANUAL),
            ]
        )
        self.assertEqual(designation_summary_line(counts), "전체 인코딩 대상: 2개 (용량 절약 1개, 변환 우선 1개)")
        self.assertEqual(designation_saving_chip(counts), "용량 절약 1개")
        self.assertEqual(designation_transform_chip(counts), "변환 우선 1개")
        self.assertEqual(transform_surge_text(transform_surge_percent()), "최대 +30%")
        self.assertEqual(designation_caution_line(counts), "")
        empty = designation_counts([])
        self.assertEqual(designation_summary_line(empty), "전체 인코딩 대상: 0개 (용량 절약 0개, 변환 우선 0개)")
        self.assertEqual(designation_saving_chip(empty), "용량 절약 0개")
        self.assertEqual(designation_transform_chip(empty), "변환 우선 0개")
        self.assertEqual(transform_breakdown_tip(empty), "")
        self.assertEqual(designation_caution_line(empty), "")
        designated = designation_counts(
            [
                make_eval(
                    video=make_video(filename="c.mp4", has_encode_tag=True),
                    smart_action=SmartAction.ENCODE_MANUAL,
                    encoded_evidence=True,
                )
            ]
        )
        self.assertEqual(
            designation_caution_line(designated),
            "⚠ 이미 인코딩한 영상 1개 포함 (직접 지정으로 대상에 들어감)",
        )
        # - 변환 우선만 있으면 용량 절약 칩은 0개로 남고, 보이는지는 화면이 정함
        self.assertEqual(designation_saving_chip(designated), "용량 절약 0개")
        self.assertEqual(designation_transform_chip(designated), "변환 우선 1개")

    def test_surge_percent_comes_from_the_gate_ratio(self) -> None:
        """변환 우선 칩의 상한 퍼센트를 게이트 상수에서 만드는지 검증"""
        from src.core.encode.encode_gate import TRANSFORM_SIZE_SURGE_RATIO

        counts = designation_counts(
            [make_eval(video=make_video(filename="m.mp4"), smart_action=SmartAction.ENCODE_MANUAL)]
        )
        percent = round((TRANSFORM_SIZE_SURGE_RATIO - 1) * 100)
        self.assertEqual(transform_surge_percent(), percent)
        self.assertEqual(transform_surge_text(percent), f"최대 +{percent}%")
        self.assertEqual(designation_transform_chip(counts), "변환 우선 1개")

    def test_breakdown_names_each_transform_purpose(self) -> None:
        """변환 우선 내역이 게이트 목적별 이름과 개수로 나뉘는지 검증"""
        designated = make_eval(
            video=make_video(filename="d.mp4"),
            smart_action=SmartAction.ENCODE_MANUAL,
            manual_target=ENCODE_DESIGNATION_KEY,
        )
        active_frame = make_eval(
            video=make_video(filename="a.mp4"),
            smart_action=SmartAction.ENCODE_DOWNSCALE,
            manual_active_frame_applied=True,
        )
        keyframe = make_eval(
            video=make_video(filename="k.mp4"),
            smart_action=SmartAction.ENCODE_OPT_KF,
            is_keyframe_exceeded=True,
        )
        compat = make_eval(
            video=make_video(filename="c.mp4"), smart_action=SmartAction.ENCODE_COMPAT
        )
        counts = designation_counts([designated, active_frame, keyframe, compat])
        self.assertEqual(counts.transform, 4)
        self.assertEqual(
            counts.breakdown,
            (
                ("인코딩 지정", 1),
                ("사용자 지정 활성 화면 자르기", 1),
                ("키프레임 교정", 1),
                ("코덱 호환", 1),
            ),
        )
        self.assertEqual(
            transform_breakdown_tip(counts),
            "변환 우선 4개 내역 (목적 기준)\n"
            "인코딩 지정 1개\n"
            "사용자 지정 활성 화면 자르기 1개\n"
            "키프레임 교정 1개\n"
            "코덱 호환 1개",
        )

    def test_breakdown_omits_zero_items_and_skips_excluded_rows(self) -> None:
        """0개 항목은 빼고, 인코딩 제외 행은 내역에 넣지 않는지 검증"""
        designated = make_eval(
            video=make_video(filename="d.mp4"),
            smart_action=SmartAction.ENCODE_MANUAL,
            manual_target=ENCODE_DESIGNATION_KEY,
        )
        excluded = make_eval(
            video=make_video(filename="x.mp4"),
            smart_action=SmartAction.PASS_MANUAL_EXCLUDE,
            manual_target=ENCODE_EXCLUDE_KEY,
        )
        counts = designation_counts([designated, excluded])
        self.assertEqual(counts.breakdown, (("인코딩 지정", 1),))
        self.assertEqual(
            transform_breakdown_tip(counts), "변환 우선 1개 내역 (목적 기준)\n인코딩 지정 1개"
        )

    def test_keyframe_exceeded_designation_counts_as_keyframe_fix(self) -> None:
        """키프레임이 초과된 인코딩 지정 행은 목적 함수의 키프레임 우선 규칙으로 키프레임 교정으로 셈"""
        exceeded = make_eval(
            video=make_video(filename="k.mp4"),
            smart_action=SmartAction.ENCODE_MANUAL,
            manual_target=ENCODE_DESIGNATION_KEY,
            is_keyframe_exceeded=True,
        )
        counts = designation_counts([exceeded])
        self.assertEqual(counts.breakdown, (("키프레임 교정", 1),))


if __name__ == "__main__":
    unittest.main(verbosity=2)

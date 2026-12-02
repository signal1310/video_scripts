"""내부 요소 영향 집계(encode_impact)와 mov_text 사유 기록 단위 테스트"""

import unittest
from typing import Any

from src.core.config import CONTAINER_POLICY_KEEP, CONTAINER_POLICY_MP4
from src.core.encode.encode_impact import (
    IMPACT_ATTACHMENT_DROPPED,
    IMPACT_AUDIO_AAC,
    IMPACT_BITMAP_SUB_MKV,
    IMPACT_CONTAINER_CHANGED,
    IMPACT_COVER_KEPT,
    IMPACT_CROP_BARS,
    IMPACT_DATA_DROPPED,
    IMPACT_DOWNSCALE_RESOLUTION,
    IMPACT_EXPLORER_TAGS_PRESERVED,
    IMPACT_EXTRA_VIDEO_DROPPED,
    IMPACT_LABELS,
    IMPACT_SUBTITLE_MOV_TEXT,
    IMPACT_TEN_BIT_TO_EIGHT,
    IMPACT_VR_STEREO_LOST,
    EncodeImpactSummary,
    ImpactBucket,
    impact_title,
    is_transform_impact,
    parse_stream_summary_layout,
    restrict_summary,
    summarize_encode_impact,
)
from src.core.encode.encode_plan import (
    ACTION_TRANSCODE_MOV_TEXT,
    TEN_BIT_H264_DOWNGRADE_REASON,
    choose_container,
    plan_stream_actions,
)
from src.core.models import ActiveFrame
from src.core.probe_parser import summarize_streams_from_probe
from src.core.resolution_tiers import RESOLUTION_TIERS
from tests._factories import make_eval, make_video


def _video_with_side_data(side_data_type: str) -> dict[str, Any]:
    """부가 정보 한 개를 가진 영상 스트림 원시 딕셔너리"""
    return {
        "codec_type": "video",
        "codec_name": "h264",
        "side_data_list": [{"side_data_type": side_data_type}],
    }


def _video_with_field_order(field_order: str) -> dict[str, object]:
    """필드 순서를 가진 영상 스트림 원시 딕셔너리"""
    return {"codec_type": "video", "codec_name": "h264", "field_order": field_order}


class TestEncodeImpact(unittest.TestCase):
    """합성 스트림 요약 항목별 집계, 빈 요약 건너뜀, 실제 인코딩 계획 일치를 검증"""

    def test_aggregates_all_impact_items_and_skips_missing_summary(self) -> None:
        mp4_summary = summarize_streams_from_probe({
            "streams": [
                {"codec_type": "video", "codec_name": "hevc"},
                {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
                {"codec_type": "video", "codec_name": "h264"},
                {"codec_type": "audio", "codec_name": "flac"},
                {"codec_type": "subtitle", "codec_name": "ass"},
                {"codec_type": "attachment", "codec_name": "ttf"},
                {"codec_type": "data", "codec_name": "bin_data"},
            ]
        })
        wmv_bitmap_summary = summarize_streams_from_probe({
            "streams": [
                {"codec_type": "video", "codec_name": "wmv2"},
                {"codec_type": "audio", "codec_name": "wmav2"},
                {"codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle"},
            ]
        })
        videos = [
            make_video(filename="rich.mp4", is_10bit=True, stream_summary=mp4_summary),
            make_video(filename="bitmap.wmv", is_10bit=False, stream_summary=wmv_bitmap_summary),
            make_video(filename="legacy.mp4", stream_summary=""),
        ]
        evaluations = [make_eval(video=video) for video in videos]
        summary = summarize_encode_impact(evaluations, CONTAINER_POLICY_MP4, "h264")
        self.assertEqual(summary.total_count, 3)
        self.assertEqual(summary.analyzed_count, 2)
        self.assertEqual(summary.unknown_count, 1)
        self.assertEqual(summary.unknown_filenames, ("legacy.mp4",))

        by_key = {b.key: b.filenames for b in summary.buckets}
        by_count = {b.key: b.count for b in summary.buckets}
        self.assertEqual(by_count[IMPACT_AUDIO_AAC], 2)
        self.assertEqual(by_key[IMPACT_COVER_KEPT], ("rich.mp4",))
        self.assertEqual(by_key[IMPACT_EXPLORER_TAGS_PRESERVED], ("rich.mp4",))
        self.assertEqual(by_key[IMPACT_SUBTITLE_MOV_TEXT], ("rich.mp4",))
        self.assertEqual(by_key[IMPACT_BITMAP_SUB_MKV], ("bitmap.wmv",))
        self.assertEqual(by_key[IMPACT_ATTACHMENT_DROPPED], ("rich.mp4",))
        self.assertEqual(by_key[IMPACT_EXTRA_VIDEO_DROPPED], ("rich.mp4",))
        self.assertEqual(by_key[IMPACT_DATA_DROPPED], ("rich.mp4",))
        self.assertEqual(by_key[IMPACT_AUDIO_AAC], ("rich.mp4", "bitmap.wmv"))
        self.assertEqual(by_key[IMPACT_CONTAINER_CHANGED], ("bitmap.wmv",))
        self.assertEqual(by_key[IMPACT_TEN_BIT_TO_EIGHT], ("rich.mp4",))

    def test_vr_stereo_lost_counts_side_data_and_manual_protection_in_mp4(self) -> None:
        """구면 투영 부가 정보나 수동 VR 보호가 있고 MP4로 출력하면 VR 입체 정보 소실로 집계"""
        vr_summary = summarize_streams_from_probe(
            {"streams": [_video_with_side_data("Spherical Mapping")]}
        )
        evaluations = [
            make_eval(video=make_video(filename="vr_meta.mp4", stream_summary=vr_summary)),
            make_eval(
                video=make_video(
                    filename="manual.mp4",
                    stream_summary=summarize_streams_from_probe({"streams": [{"codec_type": "video", "codec_name": "h264"}]}),
                )
            ),
        ]
        summary = summarize_encode_impact(
            evaluations, CONTAINER_POLICY_MP4, "h264", vr_filenames=frozenset({"manual.mp4"})
        )
        bucket = next(b for b in summary.buckets if b.key == IMPACT_VR_STEREO_LOST)
        self.assertEqual(bucket.filenames, ("vr_meta.mp4", "manual.mp4"))
        layout = parse_stream_summary_layout(vr_summary)
        self.assertIsNotNone(layout)
        assert layout is not None
        self.assertTrue(layout.is_vr)
        self.assertFalse(layout.is_interlaced)

    def test_stream_summary_layout_reports_interlaced_video(self) -> None:
        """저장된 스트림 요약의 필드 순서로 인터레이스 원본을 판정하는지 검증"""
        summary = summarize_streams_from_probe({"streams": [_video_with_field_order("tt")]})
        layout = parse_stream_summary_layout(summary)
        assert layout is not None
        self.assertTrue(layout.is_interlaced)
        progressive = summarize_streams_from_probe(
            {"streams": [_video_with_field_order("progressive")]}
        )
        progressive_layout = parse_stream_summary_layout(progressive)
        assert progressive_layout is not None
        self.assertFalse(progressive_layout.is_interlaced)

    def test_matches_real_encode_plan_and_records_mov_text_reason(self) -> None:
        """집계에 쓴 스트림 요약이 실제 choose_container, plan_stream_actions 결과와 같고 mov_text 사유가 기록됨을 검증"""
        raw_summary = summarize_streams_from_probe({
            "streams": [
                {"codec_type": "video", "codec_name": "h264"},
                {"codec_type": "audio", "codec_name": "aac"},
                {"codec_type": "subtitle", "codec_name": "srt"},
            ]
        })
        layout = parse_stream_summary_layout(raw_summary)
        assert layout is not None
        container = choose_container(".mp4", layout, CONTAINER_POLICY_KEEP, "h264")
        actions = plan_stream_actions(layout, container)
        sub_action = actions[2]
        self.assertEqual(sub_action.action, ACTION_TRANSCODE_MOV_TEXT)
        self.assertIn("서식 손실", sub_action.reason)

        self.assertIsNone(parse_stream_summary_layout("invalid-json"))
        self.assertIsNone(parse_stream_summary_layout("[]"))


class TestTransformImpacts(unittest.TestCase):
    """영상 변환 항목(화면 여백 잘라내기, 해상도 축소)의 집계와 표기 검증"""

    def test_crop_and_downscale_are_the_first_two_items_with_details(self) -> None:
        """활성 화면과 출력 크기가 있는 영상만 변환 항목에 들고, 제목은 해당/전체 개수로 씀"""
        cropped = make_eval(
            video=make_video(filename="crop.mp4", width=1920, height=1080),
            active_frame=ActiveFrame(width=1920, height=800, x=0, y=140),
        )
        scaled = make_eval(
            video=make_video(filename="scale.mp4", width=3840, height=2160),
            active_frame=ActiveFrame(width=3840, height=1600, x=0, y=280),
            target_width=2560,
            target_height=1440,
            target_tier=RESOLUTION_TIERS[6],
        )
        plain = make_eval(video=make_video(filename="plain.mp4"))

        summary = summarize_encode_impact([cropped, scaled, plain], CONTAINER_POLICY_KEEP, "h264")

        self.assertEqual([bucket.key for bucket in summary.buckets[:2]], [IMPACT_CROP_BARS, IMPACT_DOWNSCALE_RESOLUTION])
        crop_bucket = summary.buckets[0]
        self.assertEqual(crop_bucket.filenames, ("crop.mp4", "scale.mp4"))
        self.assertEqual(crop_bucket.detail_of("crop.mp4"), "1920x1080 -> 1920x800")
        self.assertEqual(crop_bucket.detail_of("scale.mp4"), "3840x2160 -> 3840x1600")
        self.assertEqual(crop_bucket.detail_of("plain.mp4"), "")
        self.assertEqual(impact_title(crop_bucket, summary.total_count), "화면 여백 잘라내기 (2/3개)")
        scale_bucket = summary.buckets[1]
        self.assertEqual(scale_bucket.filenames, ("scale.mp4",))
        self.assertEqual(scale_bucket.detail_of("scale.mp4"), "3840x1600 -> 2560x1440 (1440p)")
        self.assertEqual(impact_title(scale_bucket, summary.total_count), "해상도 축소 (1/3개)")

    def test_continuous_downscale_detail_omits_the_tier_name(self) -> None:
        """연속 배율 축소는 규격명 대신 실제 크기만 남겨 같은 크기를 두 번 쓰지 않음"""
        continuous = make_eval(
            video=make_video(filename="cont.mp4", width=1920, height=1080),
            target_width=1672,
            target_height=940,
            target_tier=RESOLUTION_TIERS[5],
            downscale_continuous=True,
        )
        summary = summarize_encode_impact([continuous], CONTAINER_POLICY_KEEP, "h264")
        bucket = summary.buckets[1]
        self.assertEqual(bucket.detail_of("cont.mp4"), "1920x1080 -> 1672x940")

    def test_transform_keys_and_other_item_titles(self) -> None:
        """변환 항목 판별과 일반 항목 제목 표기를 검증"""
        self.assertTrue(is_transform_impact(IMPACT_CROP_BARS))
        self.assertTrue(is_transform_impact(IMPACT_DOWNSCALE_RESOLUTION))
        self.assertFalse(is_transform_impact(IMPACT_COVER_KEPT))
        bucket = ImpactBucket(key=IMPACT_COVER_KEPT, label="커버 유지", filenames=("a.mp4",))
        self.assertEqual(impact_title(bucket, 3), "커버 유지 (1개)")
        empty = ImpactBucket(key=IMPACT_DOWNSCALE_RESOLUTION, label="해상도 축소", filenames=())
        self.assertEqual(impact_title(empty, 4), "해상도 축소 (0/4개)")


class TestRestrictSummary(unittest.TestCase):
    """시작 전 대기열에서 제외한 영상을 요약 집계에서 빼는 좁히기"""

    def test_restrict_summary_keeps_only_the_given_files(self) -> None:
        """남긴 영상만 항목, 변환 내역, 정보 없음 목록에 남고 전체 수가 줄어듦"""
        summary = EncodeImpactSummary(
            total_count=2,
            analyzed_count=2,
            unknown_filenames=("broken.mp4", "a.mp4"),
            buckets=(
                ImpactBucket(
                    IMPACT_CROP_BARS,
                    "화면 여백 잘라내기",
                    ("a.mp4", "b.mp4"),
                    (("a.mp4", "1920x1080 -> 1920x800"), ("b.mp4", "1280x720 -> 1280x640")),
                ),
                ImpactBucket(IMPACT_COVER_KEPT, "커버 유지", ("b.mp4",)),
            ),
        )
        narrowed = restrict_summary(summary, ["a.mp4"])
        self.assertEqual(narrowed.total_count, 1)
        self.assertEqual(narrowed.analyzed_count, 1)
        self.assertEqual(narrowed.unknown_filenames, ("a.mp4",))
        self.assertEqual(narrowed.buckets[0].filenames, ("a.mp4",))
        self.assertEqual(narrowed.buckets[0].details, (("a.mp4", "1920x1080 -> 1920x800"),))
        self.assertEqual(narrowed.buckets[1].filenames, ())

    def test_restrict_summary_with_no_files_keeps_every_bucket_empty(self) -> None:
        """남길 영상이 없으면 모든 항목이 비고 전체 수가 0이 됨"""
        summary = EncodeImpactSummary(
            total_count=1,
            analyzed_count=1,
            unknown_filenames=(),
            buckets=(ImpactBucket(IMPACT_COVER_KEPT, "커버 유지", ("a.mp4",)),),
        )
        narrowed = restrict_summary(summary, [])
        self.assertEqual(narrowed.total_count, 0)
        self.assertEqual(narrowed.buckets[0].count, 0)


class TestTenBitImpact(unittest.TestCase):
    """10비트 영향 항목이 결정 27의 유지/8비트 정책과 일치하는지 검증"""

    _SUMMARY = summarize_streams_from_probe(
        {"streams": [{"codec_type": "video", "codec_name": "hevc", "pix_fmt": "yuv420p10le"}]}
    )

    def _summary(self, family: str, *, is_hdr: bool = False) -> EncodeImpactSummary:
        ev = make_eval(
            video=make_video(filename="tenbit.mkv", is_10bit=True, is_hdr=is_hdr, stream_summary=self._SUMMARY)
        )
        return summarize_encode_impact([ev], CONTAINER_POLICY_KEEP, family)

    def test_hevc_keeps_ten_bit_and_never_enters_the_loss_bucket(self) -> None:
        """10비트 SDR 원본을 HEVC로 인코딩하면 10비트를 유지하므로 8비트 변환 항목이 비어 있음"""
        bucket = next(b for b in self._summary("hevc").buckets if b.key == IMPACT_TEN_BIT_TO_EIGHT)
        self.assertEqual(bucket.count, 0)
        self.assertEqual(bucket.details, ())

    def test_av1_keeps_ten_bit_and_never_enters_the_loss_bucket(self) -> None:
        """10비트 SDR 원본을 AV1로 인코딩해도 10비트를 유지하므로 8비트 변환 항목이 비어 있음"""
        bucket = next(b for b in self._summary("av1").buckets if b.key == IMPACT_TEN_BIT_TO_EIGHT)
        self.assertEqual(bucket.count, 0)
        self.assertEqual(bucket.details, ())

    def test_h264_on_ten_bit_sdr_records_one_loss_entry_with_playback_reason(self) -> None:
        """H.264를 고른 10비트 SDR 원본은 영상당 한 항목으로 집계하고 재생 호환성 사유를 함께 적음"""
        bucket = next(b for b in self._summary("h264").buckets if b.key == IMPACT_TEN_BIT_TO_EIGHT)
        self.assertEqual(bucket.filenames, ("tenbit.mkv",))
        self.assertEqual(bucket.count, 1)
        detail = bucket.detail_of("tenbit.mkv")
        self.assertEqual(detail, TEN_BIT_H264_DOWNGRADE_REASON)
        self.assertIn("재생 호환성", detail)
        self.assertNotIn("libx264", detail)

    def test_hdr_source_is_reported_as_loss_only_without_the_h264_reason(self) -> None:
        """HDR 원본은 판정에서 보존되며, 인코딩 대상으로 들어오면 HEVC와 AV1도 8비트 출력이라 손실로 셈"""
        bucket = next(b for b in self._summary("h264", is_hdr=True).buckets if b.key == IMPACT_TEN_BIT_TO_EIGHT)
        self.assertEqual(bucket.filenames, ("tenbit.mkv",))
        self.assertEqual(bucket.detail_of("tenbit.mkv"), "")
        hevc_bucket = next(b for b in self._summary("hevc", is_hdr=True).buckets if b.key == IMPACT_TEN_BIT_TO_EIGHT)
        self.assertEqual(hevc_bucket.filenames, ("tenbit.mkv",))
        av1_bucket = next(b for b in self._summary("av1", is_hdr=True).buckets if b.key == IMPACT_TEN_BIT_TO_EIGHT)
        self.assertEqual(av1_bucket.filenames, ("tenbit.mkv",))

    def test_eight_bit_source_does_not_enter_the_loss_bucket(self) -> None:
        """8비트 원본은 10비트에서 내리는 것이 아니므로 8비트 변환 항목에 들지 않음"""
        eight_bit = make_eval(
            video=make_video(
                filename="eight.mkv",
                is_10bit=False,
                stream_summary=summarize_streams_from_probe(
                    {"streams": [{"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p"}]}
                ),
            )
        )
        summary = summarize_encode_impact([eight_bit], CONTAINER_POLICY_KEEP, "h264")
        bucket = next(b for b in summary.buckets if b.key == IMPACT_TEN_BIT_TO_EIGHT)
        self.assertEqual(bucket.count, 0)


class TestImpactLabels(unittest.TestCase):
    """내부 요소 집계 항목 이름이 승인된 문구와 같은지 검증"""

    def test_labels_match_approved_wording(self) -> None:
        """인코딩 시작 확인 창에 쓰는 항목 이름이 승인 문구(11.1절)와 일치하는지 검증"""
        self.assertEqual(
            [label for _key, label in IMPACT_LABELS],
            [
                "화면 여백 잘라내기",
                "해상도 축소",
                "커버 유지",
                "탐색기 태그와 별점 보존 대상",
                "텍스트 자막 서식 손실",
                "비트맵 자막 때문에 MKV로 출력",
                "첨부 파일 제외",
                "추가 영상 스트림 제외",
                "데이터 스트림 제외",
                "오디오 AAC로 변환",
                "출력 형식 변경",
                "10비트를 8비트로 변환",
                "VR 입체 정보 소실",
            ],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

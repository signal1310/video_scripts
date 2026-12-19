"""전후 비교 순수 로직 검증: 비교 쌍 해석, 하위 규격, FFmpeg 인자, 시점과 배율 계산

- 파일 존재 확인은 임시 폴더에서만 수행
"""

import os
import tempfile
import unittest

from src.core.analysis.frame_compare import (
    DOWNSCALE_TIP_TEMPLATE,
    MISSING_ORIGINAL_REASON,
    NO_TARGET_REASON,
    RESULT_TARGET_KEY,
    RESULT_TARGET_LABEL,
    RESULT_TARGET_TIP,
    ZOOM_FIT,
    ZOOM_ONE_TO_ONE,
    ZOOM_TWO_HUNDRED,
    FrameSource,
    ViewTransform,
    analysis_score_text,
    build_downscale_pair_command,
    build_downscale_targets,
    build_frame_extract_command,
    build_nearest_downscale_target,
    choose_original_path,
    clamp_end_position_ms,
    clamp_offset,
    clamp_scale,
    clamp_time_sec,
    clamp_transform,
    default_target_key,
    device_ratio,
    end_margin_ms,
    fit_offset,
    fit_scale,
    fit_transform,
    format_percent,
    format_size_bytes,
    format_timecode,
    frame_step_seconds,
    is_readable_file,
    is_same_file_path,
    reached_video_end,
    representative_times,
    resolution_text,
    resolve_compare_plan,
    resolve_pending_paths,
    resolve_result_paths,
    result_target,
    roundtrip_filter,
    shift_time_sec,
    source_detail,
    split_ratio_for_x,
    step_zoom,
    to_display_scale,
    to_draw_scale,
    wheel_zoom_factor,
    zoom_around,
    zoom_preset_scale,
)
from src.core.color_tags import RESET_COLOR_TAGS_FILTER
from src.core.models import ActiveFrame
from src.core.resolution_tiers import RESOLUTION_TIER_BY_KEY


class _Files(unittest.TestCase):
    """임시 폴더에 비교용 파일을 만드는 기반"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def make(self, name: str) -> str:
        path = os.path.join(self.root, name)
        with open(path, "wb") as handle:
            handle.write(b"x")
        return path


class PairResolutionTests(_Files):
    """완료, 교체 대기 비교 쌍과 원본 선택 규칙"""

    def test_archive_preferred_then_source(self) -> None:
        archive = self.make("archive.mp4")
        source = self.make("source.mp4")
        self.assertEqual(choose_original_path(source, archive), archive)
        self.assertEqual(choose_original_path(source, None), source)
        self.assertIsNone(choose_original_path(os.path.join(self.root, "nope.mp4"), ""))

    def test_done_result_needs_original_and_output(self) -> None:
        output = self.make("out.mp4")
        source = self.make("source.mp4")
        self.assertEqual(resolve_result_paths(source, output, None), (source, output))
        self.assertIsNone(resolve_result_paths(source, os.path.join(self.root, "nope.mp4"), None))
        self.assertIsNone(resolve_result_paths(os.path.join(self.root, "gone.mp4"), output, None))

    def test_replace_original_same_path_is_not_a_comparable_pair(self) -> None:
        source = self.make("source.mp4")
        self.assertIsNone(resolve_result_paths(source, source, None))
        self.assertIsNone(resolve_result_paths(source, source.replace(os.sep, "/"), None))

    def test_no_target_reason_uses_the_approved_text(self) -> None:
        self.assertEqual(
            NO_TARGET_REASON,
            "비교할 대상이 없습니다. 이 영상보다 낮은 축소 규격이나 인코딩 결과가 없습니다.",
        )

    def test_pending_result_needs_source_and_part(self) -> None:
        source = self.make("source.mp4")
        part = self.make("source.part")
        self.assertEqual(resolve_pending_paths(source, part), (source, part))
        self.assertIsNone(resolve_pending_paths(source, ""))
        self.assertIsNone(resolve_pending_paths(os.path.join(self.root, "gone.mp4"), part))

    def test_readable_file_and_plan_keys(self) -> None:
        source = self.make("source.mp4")
        self.assertTrue(is_readable_file(source))
        self.assertFalse(is_readable_file(None))
        self.assertFalse(is_readable_file(self.root))


class DownscaleTargetTests(_Files):
    """하위 규격 목록과 기본 선택"""

    def test_four_k_lists_every_lower_tier_from_high_to_low(self) -> None:
        source = self.make("source.mp4")
        targets = build_downscale_targets(source, 3840, 2160)
        self.assertEqual([item.key for item in targets], ["1440p", "1080p", "900p", "720p", "540p", "480p", "360p"])
        first = targets[0]
        self.assertEqual(first.label, "1440p 축소 비교")
        self.assertEqual(first.detail, "2560x1440")
        self.assertEqual(first.tooltip, DOWNSCALE_TIP_TEMPLATE.format(tier="1440p"))
        self.assertTrue(first.tier is not None)
        self.assertEqual(first.path, source)

    def test_default_prefers_result_then_candidate_then_first(self) -> None:
        result = FrameSource(key=RESULT_TARGET_KEY, path="out.mp4", label=RESULT_TARGET_LABEL)
        targets = (result, FrameSource(key="1080p", path="s", label="a"), FrameSource(key="720p", path="s", label="b"))
        self.assertEqual(default_target_key(targets, "720p"), RESULT_TARGET_KEY)
        self.assertEqual(default_target_key(targets[1:], "720p"), "720p")
        self.assertEqual(default_target_key(targets[1:], "360p"), "1080p")
        self.assertIsNone(default_target_key((), "720p"))

    def test_plan_reports_missing_original_and_no_target(self) -> None:
        missing = resolve_compare_plan(
            source_path=os.path.join(self.root, "gone.mp4"), width=3840, height=2160, size_bytes=1
        )
        self.assertFalse(missing.can_compare)
        self.assertEqual(missing.reason, MISSING_ORIGINAL_REASON)
        self.assertEqual(missing.original.label, "원본")

        small = self.make("small.mp4")
        plan = resolve_compare_plan(source_path=small, width=640, height=360, size_bytes=10)
        self.assertFalse(plan.can_compare)
        self.assertEqual(plan.reason, NO_TARGET_REASON)
        self.assertIsNone(plan.target("anything"))

    def test_plan_puts_result_first_and_uses_candidate_default(self) -> None:
        source = self.make("source.mp4")
        result = result_target("out.mp4", width=1920, height=1080, size_bytes=580 * 1024 * 1024)
        plan = resolve_compare_plan(
            source_path=source,
            width=3840,
            height=2160,
            size_bytes=1024**3,
            result=result,
            candidate_tier="1080p",
        )
        self.assertTrue(plan.can_compare)
        self.assertEqual(plan.targets[0].key, RESULT_TARGET_KEY)
        self.assertEqual(plan.target(None), result)
        self.assertEqual(plan.default_key, RESULT_TARGET_KEY)
        downscale = plan.target("1080p")
        assert downscale is not None
        self.assertEqual(downscale.label, "1080p 축소 비교")
        self.assertEqual(result.detail, "1920x1080 580 MB")
        self.assertEqual(result.tooltip, RESULT_TARGET_TIP)

    def test_plan_offers_the_nearest_tier_when_no_meaningful_downscale_exists(self) -> None:
        """규격 박스를 조금 넘는 작은 원본은 결과가 없어도 가장 가까운 규격 하나로 비교하는지 검증"""
        source = self.make("small.mp4")
        self.assertEqual(build_downscale_targets(source, 644, 360), ())
        target = build_nearest_downscale_target(source, 644, 360)
        assert target is not None
        self.assertEqual(target.key, "360p")
        self.assertEqual(target.detail, "640x356")
        self.assertEqual(target.label, "360p 축소 비교")
        self.assertEqual(target.tooltip, DOWNSCALE_TIP_TEMPLATE.format(tier="360p"))
        self.assertEqual(target.path, source)

        plan = resolve_compare_plan(source_path=source, width=644, height=360, size_bytes=10)
        self.assertTrue(plan.can_compare)
        self.assertEqual([item.key for item in plan.targets], ["360p"])
        self.assertEqual(plan.default_key, "360p")
        self.assertEqual(plan.reason, "")

    def test_tiny_videos_get_no_nearest_target(self) -> None:
        """모든 규격 박스보다 작은 영상은 4의 배수 정렬만으로 줄어들 뿐이라 대상을 만들지 않는지 검증"""
        source = self.make("tiny.mp4")
        for width, height in ((242, 180), (320, 240)):
            self.assertEqual(build_downscale_targets(source, width, height), ())
            self.assertIsNone(build_nearest_downscale_target(source, width, height))
            plan = resolve_compare_plan(
                source_path=source, width=width, height=height, size_bytes=10
            )
            self.assertFalse(plan.can_compare)
            self.assertEqual(plan.targets, ())
            self.assertEqual(plan.reason, NO_TARGET_REASON)

    def test_nearest_target_uses_the_highest_box_that_really_shrinks(self) -> None:
        """의미 있는 축소 목록에 없는 규격도 박스가 원본을 실제로 줄이면 가장 높은 규격으로 쓰는지 검증"""
        source = self.make("slightly-above.mp4")
        target = build_nearest_downscale_target(source, 1930, 1090)
        assert target is not None
        self.assertEqual(target.key, "1080p")
        self.assertEqual(target.detail, "1912x1080")
        self.assertEqual(target.label, "1080p 축소 비교")

    def test_nearest_target_follows_the_portrait_box(self) -> None:
        """세로형 영상은 세로형 박스로 가장 가까운 규격을 고르고, 박스보다 작으면 None인지 검증"""
        source = self.make("portrait.mp4")
        target = build_nearest_downscale_target(source, 1090, 1930)
        assert target is not None
        self.assertEqual(target.key, "1080p")
        self.assertEqual(target.detail, "1080x1912")
        self.assertIsNone(build_nearest_downscale_target(source, 180, 242))
        plan = resolve_compare_plan(source_path=source, width=180, height=242, size_bytes=10)
        self.assertEqual(plan.reason, NO_TARGET_REASON)

    def test_result_and_four_k_plans_do_not_gain_the_weak_target(self) -> None:
        """결과가 있거나 정상 축소 목록이 있는 계획에는 약한 대상을 덧붙이지 않는지 검증"""
        source = self.make("source.mp4")
        result = result_target("out.mp4", width=1920, height=1080, size_bytes=1024)
        plan = resolve_compare_plan(
            source_path=source, width=3840, height=2160, size_bytes=1024**3, result=result
        )
        self.assertEqual(
            [item.key for item in plan.targets],
            [RESULT_TARGET_KEY, "1440p", "1080p", "900p", "720p", "540p", "480p", "360p"],
        )
        self.assertEqual(plan.default_key, RESULT_TARGET_KEY)
        self.assertIsNone(build_nearest_downscale_target(source, 640, 360))
        below = resolve_compare_plan(source_path=source, width=640, height=360, size_bytes=10)
        self.assertFalse(below.can_compare)
        self.assertEqual(below.reason, NO_TARGET_REASON)

    def test_active_frame_crop_drives_downscale_targets(self) -> None:
        """잘라내기 확정 영상은 활성 화면 크기로 축소 규격을 계산하고 대상을 그 영역으로 맞추는지 검증"""
        source = self.make("source.mp4")
        active = ActiveFrame(1600, 1000, 260, 40)
        targets = build_downscale_targets(source, 1600, 1000, active)
        self.assertEqual(targets[0].key, "900p")
        self.assertEqual(targets[0].crop, active)
        self.assertTrue(all(item.crop == active for item in targets))
        plan = resolve_compare_plan(
            source_path=source,
            width=1920,
            height=1080,
            size_bytes=1024,
            active_frame=active,
        )
        self.assertEqual(plan.original.detail, "1920x1080 1 KB")
        downscale = plan.target("720p")
        assert downscale is not None
        self.assertEqual(downscale.crop, active)
        self.assertEqual(downscale.detail, "1152x720")


class FormattingTests(unittest.TestCase):
    """용량, 해상도, 시점, 점수 문구"""

    def test_sizes_use_auto_unit_and_ascii_x(self) -> None:
        self.assertEqual(format_size_bytes(int(1.42 * 1024**3)), "1.42 GB")
        self.assertEqual(format_size_bytes(580 * 1024 * 1024), "580 MB")
        self.assertEqual(resolution_text(3840, 2160), "3840x2160")
        self.assertEqual(source_detail(1920, 1080, 100 * 1024 * 1024), "1920x1080 100 MB")

    def test_timecode_and_percent(self) -> None:
        self.assertEqual(format_timecode(83.4), "01:23.400")
        self.assertEqual(format_timecode(3723.5), "1:02:03.500")
        self.assertEqual(format_timecode(-1), "00:00.000")
        self.assertEqual(format_percent(1.0), "100%")
        self.assertEqual(format_percent(0.255), "26%")

    def test_analysis_score_lists_measured_metrics_only(self) -> None:
        self.assertEqual(analysis_score_text("1080p", 98.7, 0.9983), "화질 분석 1080p: VMAF 98.7, SSIM 0.9983")
        self.assertEqual(analysis_score_text("1080p", None, 0.998), "화질 분석 1080p: SSIM 0.9980")
        self.assertEqual(analysis_score_text("1080p", None, None), "")


class CommandTests(_Files):
    """FFmpeg 동일 시점 프레임 추출 인자"""

    def test_original_command_seeks_before_input_and_writes_one_bmp(self) -> None:
        source = FrameSource(key="original", path="in.mp4", label="원본")
        args = build_frame_extract_command(
            ffmpeg_executable="ffmpeg",
            source=source,
            time_sec=83.4,
            output_path="out.bmp",
            frame_width=3840,
            frame_height=2160,
        )
        self.assertEqual(args[:4], ["ffmpeg", "-hide_banner", "-nostdin", "-y"])
        self.assertEqual(args[args.index("-ss") + 1], "83.400")
        self.assertLess(args.index("-ss"), args.index("-i"))
        self.assertEqual(args[args.index("-vf") + 1], RESET_COLOR_TAGS_FILTER)
        self.assertEqual(
            args[-10:],
            ["-frames:v", "1", "-an", "-sn", "-dn", "-c:v", "bmp", "-f", "image2", "out.bmp"],
        )

    def test_downscale_command_adds_roundtrip_filter(self) -> None:
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        source = FrameSource(key="1080p", path="in.mp4", label="1080p 축소 비교", tier_key="1080p")
        args = build_frame_extract_command(
            ffmpeg_executable="ffmpeg",
            source=source,
            time_sec=-1,
            output_path="out.bmp",
            frame_width=3840,
            frame_height=2160,
        )
        self.assertEqual(args[args.index("-ss") + 1], "0.000")
        self.assertEqual(
            args[args.index("-vf") + 1], f"{RESET_COLOR_TAGS_FILTER},{roundtrip_filter(3840, 2160, tier)}"
        )
        self.assertEqual(
            roundtrip_filter(3840, 2160, tier),
            "scale=1920:1080:flags=bicubic,scale=3840:2160:flags=bicubic",
        )

    def test_roundtrip_filter_and_commands_use_the_configured_algorithm(self) -> None:
        """비교 프레임 왕복 필터와 두 명령이 지정한 보간 방식을 쓰는지 검증"""
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        source = FrameSource(key="1080p", path="in.mp4", label="1080p 축소 비교", tier_key="1080p")
        self.assertEqual(
            roundtrip_filter(3840, 2160, tier, algorithm="lanczos"),
            "scale=1920:1080:flags=lanczos,scale=3840:2160:flags=lanczos",
        )
        extract = build_frame_extract_command(
            ffmpeg_executable="ffmpeg",
            source=source,
            time_sec=0.0,
            output_path="out.bmp",
            frame_width=3840,
            frame_height=2160,
            algorithm="area",
        )
        self.assertIn("flags=area", extract[extract.index("-vf") + 1])
        pair = build_downscale_pair_command(
            ffmpeg_executable="ffmpeg",
            source=source,
            tier=tier,
            time_sec=1.0,
            original_output="a.bmp",
            compared_output="b.bmp",
            frame_width=3840,
            frame_height=2160,
            algorithm="area",
        )
        filter_value = pair[pair.index("-filter_complex") + 1]
        self.assertEqual(filter_value.count("flags=area"), 2)
        self.assertNotIn("flags=bicubic", filter_value)

    def test_downscale_pair_command_splits_one_decode_into_two_outputs(self) -> None:
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        source = FrameSource(key="1080p", path="in.mp4", label="1080p 축소 비교", tier_key="1080p")
        args = build_downscale_pair_command(
            ffmpeg_executable="ffmpeg",
            source=source,
            tier=tier,
            time_sec=1.0,
            original_output="a.bmp",
            compared_output="b.bmp",
            frame_width=3840,
            frame_height=2160,
        )
        self.assertEqual(args[args.index("-ss") + 1], "1.000")
        filter_value = args[args.index("-filter_complex") + 1]
        self.assertTrue(filter_value.startswith(f"{RESET_COLOR_TAGS_FILTER},split=2[base][down];"))
        self.assertIn(roundtrip_filter(3840, 2160, tier), filter_value)
        self.assertEqual(args.count("-map"), 2)
        self.assertEqual(args[args.index("[base]") + 10], "a.bmp")
        self.assertEqual(args[args.index("[rt]") + 10], "b.bmp")
        self.assertEqual(args.count("-c:v"), 2)

    def test_active_frame_crop_is_applied_before_the_split(self) -> None:
        """축소 비교의 원본과 왕복 프레임이 같은 활성 화면 크롭에서 시작하는지 검증"""
        tier = RESOLUTION_TIER_BY_KEY["720p"]
        active = ActiveFrame(1600, 1000, 260, 40)
        source = FrameSource(
            key="720p", path="in.mp4", label="720p 축소 비교", tier_key="720p", crop=active
        )
        args = build_downscale_pair_command(
            ffmpeg_executable="ffmpeg",
            source=source,
            tier=tier,
            time_sec=1.0,
            original_output="a.bmp",
            compared_output="b.bmp",
            frame_width=1600,
            frame_height=1000,
        )
        filter_value = args[args.index("-filter_complex") + 1]
        self.assertEqual(filter_value.count("crop="), 1)
        self.assertEqual(
            filter_value,
            f"{RESET_COLOR_TAGS_FILTER},crop=1600:1000:260:40,split=2[base][down];"
            "[down]scale=1152:720:flags=bicubic,scale=1600:1000:flags=bicubic[rt]",
        )
        self.assertEqual(
            roundtrip_filter(1600, 1000, tier),
            "scale=1152:720:flags=bicubic,scale=1600:1000:flags=bicubic",
        )

    def test_cropped_original_only_filter_is_used_for_result_comparison(self) -> None:
        """결과 파일 비교에서 원본만 활성 화면으로 잘라 결과와 같은 크기로 맞추는지 검증"""
        source = FrameSource(
            key="원본", path="in.mp4", label="원본", crop=ActiveFrame(1216, 2160, 1312, 0)
        )
        args = build_frame_extract_command(
            ffmpeg_executable="ffmpeg",
            source=source,
            time_sec=2.0,
            output_path="a.bmp",
            frame_width=3840,
            frame_height=2160,
        )
        self.assertEqual(
            args[args.index("-vf") + 1], f"{RESET_COLOR_TAGS_FILTER},crop=1216:2160:1312:0"
        )

    def test_full_frame_original_skips_the_crop_filter(self) -> None:
        """여백까지 보여 줄 때 원본 전체를 추출하고, 끄면 지금처럼 잘라내는지 검증"""
        crop = ActiveFrame(1216, 2160, 1312, 0)
        full = FrameSource(key="원본", path="in.mp4", label="원본", crop=crop, full_frame=True)
        args = build_frame_extract_command(
            ffmpeg_executable="ffmpeg",
            source=full,
            time_sec=2.0,
            output_path="a.bmp",
            frame_width=3840,
            frame_height=2160,
        )
        self.assertEqual(args[args.index("-vf") + 1], RESET_COLOR_TAGS_FILTER)
        self.assertIsNone(full.extract_crop)
        cropped = FrameSource(key="원본", path="in.mp4", label="원본", crop=crop)
        kept = build_frame_extract_command(
            ffmpeg_executable="ffmpeg",
            source=cropped,
            time_sec=2.0,
            output_path="a.bmp",
            frame_width=3840,
            frame_height=2160,
        )
        self.assertEqual(
            kept[kept.index("-vf") + 1], f"{RESET_COLOR_TAGS_FILTER},crop=1216:2160:1312:0"
        )

    def test_original_for_keeps_the_crop_only_for_full_frame_result_comparison(self) -> None:
        """결과 비교에서만 크롭을 화면 표시용으로 남긴 채 원본 전체 추출로 바꾸는지 검증"""
        result = result_target("out.mp4", width=1216, height=2160, size_bytes=1024)
        active = ActiveFrame(1216, 2160, 1312, 0)
        plan = resolve_compare_plan(
            source_path=self.make("source.mp4"),
            width=3840,
            height=2160,
            size_bytes=2048,
            result=result,
            active_frame=active,
            result_crop=active,
        )
        result_source = plan.target(RESULT_TARGET_KEY)
        assert result_source is not None
        old = plan.original_for(result_source)
        self.assertFalse(old.full_frame)
        self.assertEqual(old.extract_crop, active)
        full = plan.original_for(result_source, full_frame=True)
        self.assertTrue(full.full_frame)
        self.assertEqual(full.crop, active)
        self.assertIsNone(full.extract_crop)
        # - 축소 비교는 두 쪽을 같은 영역으로 맞춰야 하므로 원본 전체 추출로 바꾸지 않음
        downscale = plan.target("1080p")
        assert downscale is not None
        self.assertFalse(plan.original_for(downscale, full_frame=True).full_frame)

    def test_plan_keeps_the_result_crop_out_of_full_frame_downscale_originals(self) -> None:
        """결과 비교의 원본 크롭은 결과를 만든 계획에서 오고, 축소 비교는 활성 화면을 쓰는지 검증"""
        result = result_target("out.mp4", width=1216, height=2160, size_bytes=1024)
        active = ActiveFrame(1216, 2160, 1312, 0)
        source = self.make("source.mp4")
        plan = resolve_compare_plan(
            source_path=source,
            width=3840,
            height=2160,
            size_bytes=2048,
            result=result,
            active_frame=active,
            result_crop=active,
        )
        self.assertEqual(plan.original.crop, active)
        result_target_source = plan.target(RESULT_TARGET_KEY)
        assert result_target_source is not None
        self.assertEqual(plan.original_for(result_target_source).crop, active)
        downscale = plan.target("1080p")
        assert downscale is not None
        self.assertEqual(plan.original_for(downscale).crop, active)

        legacy = resolve_compare_plan(
            source_path=source,
            width=3840,
            height=2160,
            size_bytes=2048,
            result=result,
            active_frame=active,
        )
        self.assertIsNone(legacy.original.crop)
        legacy_result = legacy.target(RESULT_TARGET_KEY)
        assert legacy_result is not None
        self.assertIsNone(legacy.original_for(legacy_result).crop)
        legacy_downscale = legacy.target("1080p")
        assert legacy_downscale is not None
        self.assertEqual(legacy.original_for(legacy_downscale).crop, active)

    def test_same_file_path_ignores_case_and_separators(self) -> None:
        self.assertTrue(is_same_file_path("C:/videos/a.mp4", "c:/videos/a.mp4"))
        self.assertFalse(is_same_file_path("C:/videos/a.mp4", "C:/videos/b.mp4"))


class TimeTests(unittest.TestCase):
    """1프레임, 구간 이동과 대표 시점 계산"""

    def test_frame_step_falls_back_to_one_over_thirty(self) -> None:
        self.assertAlmostEqual(frame_step_seconds(30.0), 1 / 30)
        self.assertAlmostEqual(frame_step_seconds(0.0), 1 / 30)
        self.assertAlmostEqual(frame_step_seconds(-1.0), 1 / 30)

    def test_end_margin_is_one_frame_and_never_reaches_zero(self) -> None:
        self.assertEqual(end_margin_ms(30.0), 33)
        self.assertEqual(end_margin_ms(25.0), 40)
        self.assertEqual(end_margin_ms(0.0), 33)
        self.assertEqual(end_margin_ms(1_000_000.0), 1)

    def test_end_position_is_clamped_one_frame_before_the_duration(self) -> None:
        self.assertEqual(clamp_end_position_ms(10_000, 5000, 30.0), 4967)
        self.assertEqual(clamp_end_position_ms(-50, 5000, 30.0), 0)
        self.assertEqual(clamp_end_position_ms(1234, 5000, 25.0), 1234)
        self.assertEqual(clamp_end_position_ms(1234, 0, 30.0), 1234)

    def test_reached_video_end_includes_the_last_frame_margin(self) -> None:
        self.assertTrue(reached_video_end(5000, 5000, 30.0))
        self.assertTrue(reached_video_end(4967, 5000, 30.0))
        self.assertFalse(reached_video_end(4966, 5000, 30.0))
        self.assertFalse(reached_video_end(10, 0, 30.0))

    def test_shift_and_clamp(self) -> None:
        self.assertEqual(clamp_time_sec(-3, 100), 0.0)
        self.assertEqual(clamp_time_sec(120, 100), 100.0)
        self.assertEqual(shift_time_sec(95, 10, 100), 100.0)
        self.assertEqual(shift_time_sec(2, -10, 100), 0.0)

    def test_representative_times_span_ten_to_ninety_percent(self) -> None:
        times = representative_times(100.0)
        self.assertEqual(len(times), 9)
        self.assertAlmostEqual(times[0], 10.0)
        self.assertAlmostEqual(times[-1], 90.0)
        self.assertAlmostEqual(times[4], 50.0)
        self.assertEqual(representative_times(0.0), ())
        self.assertEqual(representative_times(100.0, 0), ())
        self.assertEqual(representative_times(100.0, 1), (10.0,))


class ZoomTests(unittest.TestCase):
    """맞춤, 배율 버튼, 커서 기준 확대와 팬 제한"""

    def test_fit_and_presets(self) -> None:
        self.assertEqual(fit_scale(960, 540, 3840, 2160), 0.25)
        self.assertEqual(fit_scale(0, 0, 3840, 2160), 1.0)
        self.assertEqual(fit_offset(960, 480), 240)
        self.assertEqual(zoom_preset_scale(ZOOM_FIT, 960, 540, 3840, 2160), 0.25)
        self.assertEqual(zoom_preset_scale(ZOOM_ONE_TO_ONE, 960, 540, 3840, 2160), 1.0)
        self.assertEqual(zoom_preset_scale(ZOOM_TWO_HUNDRED, 960, 540, 3840, 2160), 2.0)
        self.assertEqual(zoom_preset_scale("unknown", 960, 540, 3840, 2160), 1.0)

    def test_one_to_one_preset_divides_by_device_pixel_ratio(self) -> None:
        """1:1은 원본 화소 1개를 장치 화소 1개로 그리도록 화면 배율로 나눈 그리기 배율을 냄"""
        # - dpr 1.0이면 그리기 배율 그대로
        self.assertEqual(zoom_preset_scale(ZOOM_ONE_TO_ONE, 960, 540, 3840, 2160, 1.0), 1.0)
        # - dpr 1.5면 표시 배율 1.0을 1.5로 나눈 2/3
        self.assertAlmostEqual(zoom_preset_scale(ZOOM_ONE_TO_ONE, 960, 540, 3840, 2160, 1.5), 1.0 / 1.5)
        # - 200%, 400%도 장치 화소 기준 표시 배율을 유지하도록 함께 나눔
        self.assertAlmostEqual(zoom_preset_scale(ZOOM_TWO_HUNDRED, 960, 540, 3840, 2160, 1.5), 2.0 / 1.5)
        # - 맞춤은 화면 크기에 맞춘 그리기 배율이라 화면 배율과 무관
        self.assertEqual(zoom_preset_scale(ZOOM_FIT, 960, 540, 3840, 2160, 1.5), 0.25)
        self.assertEqual(zoom_preset_scale(ZOOM_FIT, 960, 540, 3840, 2160, 2.0), 0.25)

    def test_device_pixel_ratios_round_trip_and_clamp_low_values(self) -> None:
        """그리기 배율과 표시 배율 환산이 서로 되돌아오고, 화면 배율은 1 미만으로 내려가지 않음"""
        self.assertEqual(device_ratio(1.5), 1.5)
        self.assertEqual(device_ratio(2.0), 2.0)
        self.assertEqual(device_ratio(0.75), 1.0)
        self.assertEqual(device_ratio(1.0), 1.0)
        for dpr in (1.0, 1.5, 2.0):
            for display in (1.0, 2.0, 4.0):
                self.assertAlmostEqual(to_display_scale(to_draw_scale(display, dpr), dpr), display)
        # - 장치 화소 기준 100%는 그리기 배율 1/dpr
        self.assertAlmostEqual(to_draw_scale(1.0, 1.5), 1.0 / 1.5)
        self.assertEqual(to_display_scale(1.0 / 1.5, 1.5), 1.0)

    def test_step_zoom_respects_limits(self) -> None:
        self.assertAlmostEqual(step_zoom(1.0, 1), 1.25)
        self.assertAlmostEqual(step_zoom(1.0, -1), 0.8)
        self.assertEqual(step_zoom(100.0, 1), 8.0)
        self.assertEqual(step_zoom(0.001, -1), 0.05)
        self.assertEqual(clamp_scale(0.0), 0.05)

    def test_offsets_center_small_images_and_clamp_large(self) -> None:
        self.assertEqual(clamp_offset(50, 100, 300), 100)
        self.assertEqual(clamp_offset(-50, 1000, 300), -50)
        self.assertEqual(clamp_offset(-900, 1000, 300), -700)

    def test_zoom_around_keeps_the_cursor_pixel(self) -> None:
        transform = ViewTransform(scale=0.5, offset_x=0, offset_y=0)
        moved = zoom_around(
            transform,
            2.0,
            cursor_x=100,
            cursor_y=50,
            image_width=1000,
            image_height=1000,
            view_width=500,
            view_height=500,
        )
        self.assertAlmostEqual(moved.scale, 1.0)
        self.assertAlmostEqual((100 - moved.offset_x) / moved.scale, 200)
        self.assertAlmostEqual((50 - moved.offset_y) / moved.scale, 100)
        clamped = clamp_transform(
            ViewTransform(scale=1.0, offset_x=-2000, offset_y=-2000), 1000, 1000, 100, 100
        )
        self.assertEqual((clamped.offset_x, clamped.offset_y), (-900, -900))
        fitted = fit_transform(200, 100, 1000, 1000)
        self.assertEqual(fitted.scale, 0.1)
        self.assertAlmostEqual(fitted.offset_x, 50)

    def test_split_ratio_and_wheel_factor(self) -> None:
        self.assertAlmostEqual(split_ratio_for_x(50, 100), 0.5)
        self.assertAlmostEqual(split_ratio_for_x(-10, 100), 0.05)
        self.assertAlmostEqual(split_ratio_for_x(500, 100), 0.95)
        self.assertAlmostEqual(split_ratio_for_x(10, 0), 0.5)
        self.assertGreater(wheel_zoom_factor(120), 1.0)
        self.assertLess(wheel_zoom_factor(-120), 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

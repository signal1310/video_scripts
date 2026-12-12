"""인코딩 작업 입력(encode_job)의 설정 사본 왕복과 작업 직렬화 단위 테스트"""

import dataclasses
import json
import os
import tempfile
import unittest
from unittest import mock

from src.core import encoder_specs
from src.core.config import (
    DEFAULT_ENCODE_SPEED_FACTOR,
    RESULT_POLICY_SEPARATE,
    BitrateModelConfig,
    ClassifierConfig,
    EncodeConfig,
)
from src.core.encode.encode_gate import GatePurpose
from src.core.encode.stream_layout import parse_stream_layout
from src.core.encode_tag import ENCODE_TAG_MODE_HIDDEN
from src.core.evaluation.evaluator import VideoEvaluator
from src.core.evaluation.sample_tuner import DECISION_KEEP_ORIGINAL
from src.core.messages import KBPS_PER_MBPS, format_maxrate_detail
from src.core.models import ActiveFrame
from src.core.quality_target import (
    ROUNDTRIP_SSIM_THRESHOLD,
    ROUNDTRIP_VMAF_THRESHOLD,
    TUNE_TIME_BUDGET_SEC,
    encoder_size_factor,
)
from src.core.resolution_tiers import RESOLUTION_TIER_BY_KEY, build_output_scale_expression
from src.core.smart_action import DownscaleReason, SmartAction
from src.service.encode.encode_history import EncodeHistory
from src.service.encode.encode_job import (
    EncodeJob,
    EncodeSettings,
    create_batch,
    job_from_json,
    job_to_json,
    jobs_from_evaluations,
    settings_with_batch_dirname,
)
from src.service.encode.encode_tag_io import build_tagged_plan
from tests._factories import make_eval, make_video


class TestEncodeSettingsSnapshot(unittest.TestCase):
    """EncodeSettings의 from_config, to_json, from_json 왕복과 기본값 복원을 검증"""

    def test_from_config_and_json_round_trip_preserves_tag_settings(self) -> None:
        config = ClassifierConfig()
        config.execution.encode_tag_mode = ENCODE_TAG_MODE_HIDDEN
        config.execution.encode_tag_name = "custom_tag"
        settings = EncodeSettings.from_config(config)
        restored = EncodeSettings.from_json(settings.to_json())
        self.assertEqual(restored, settings)
        self.assertEqual(restored.encode_tag_mode, ENCODE_TAG_MODE_HIDDEN)
        self.assertEqual(restored.encode_tag_name, "custom_tag")

    def test_from_json_falls_back_when_tag_keys_are_absent(self) -> None:
        """이전 배치 JSON에 태그 키가 없어도 기본값으로 복원됨을 검증"""
        raw = EncodeSettings.from_config(ClassifierConfig()).to_json()
        payload = json.loads(raw)
        for key in ("encode_tag_mode", "encode_tag_name", "protect_cq_delta_max",
                    "sample_saving_discard_factor", "early_stop_margin"):
            del payload[key]
        restored = EncodeSettings.from_json(json.dumps(payload))
        self.assertEqual(restored.encode_tag_mode, "visible")
        self.assertEqual(restored.encode_tag_name, "re_encoded")
        self.assertEqual(restored.protect_cq_delta_max, 6.0)
        self.assertEqual(restored.sample_saving_discard_factor, 1.05)
        self.assertEqual(restored.early_stop_margin, 1.20)

    def test_from_json_ignores_the_removed_compat_level_key(self) -> None:
        """옛 기록 JSON의 compat_level(레벨 6.2 포함) 키를 무시해 키 없는 기록과 같은 계획을 만드는지 검증"""
        settings = EncodeSettings.from_config(ClassifierConfig())
        payload = json.loads(settings.to_json())
        layout = parse_stream_layout({"streams": [{"index": 0, "codec_type": "video", "codec_name": "hevc"}]})
        job = EncodeJob(
            filename="clip.mp4",
            root_dir="/root",
            source_path="/root/clip.mp4",
            source_size=1234,
            source_mtime_ns=5678,
            source_duration_sec=12.5,
            source_ext="mp4",
            fps=30.0,
            quality=22.0,
            purpose=GatePurpose.SAVING,
            output_size=None,
            scale_filter=None,
            maxrate_kbps=None,
        )
        plain = EncodeSettings.from_json(json.dumps(payload))
        for level in ("l62", "auto"):
            with self.subTest(compat_level=level):
                legacy = json.loads(json.dumps(payload))
                legacy["compat_level"] = level
                restored = EncodeSettings.from_json(json.dumps(legacy))
                self.assertEqual(restored, plain)
                self.assertEqual(
                    build_tagged_plan(
                        job=job, settings=restored, part_path="/root/clip.mp4.part",
                        output_path="/root/clip.mp4", layout=layout,
                    ),
                    build_tagged_plan(
                        job=job, settings=plain, part_path="/root/clip.mp4.part",
                        output_path="/root/clip.mp4", layout=layout,
                    ),
                )

    def test_from_json_drops_a_batch_dirname_that_leaves_the_output_folder(self) -> None:
        """기록의 배치 하위 폴더 이름이 출력 폴더 바로 아래 한 단계 이름이 아니면 빈 값으로 읽는지 검증"""
        payload = json.loads(EncodeSettings.from_config(ClassifierConfig()).to_json())
        payload["batch_dirname"] = "2026-12-11_1430_hevc_cq22"
        self.assertEqual(
            EncodeSettings.from_json(json.dumps(payload)).batch_dirname, "2026-12-11_1430_hevc_cq22"
        )
        for value in ("..\\..\\x", "../x", "..", ".", "C:\\work\\out", "/root/out", "a/b", "a\\b", "",
                      "folder.", "folder ", "a<b", 'a"b', "a|c", "a?b", "a*b"):
            with self.subTest(batch_dirname=value):
                payload["batch_dirname"] = value
                self.assertEqual(EncodeSettings.from_json(json.dumps(payload)).batch_dirname, "")

    def test_settings_with_batch_dirname_keeps_a_single_folder_name(self) -> None:
        """별도 폴더 + 배치별 하위 폴더일 때만 폴더 이름을 넣고, 이미 있으면 번호를 붙이는지 검증"""
        settings = EncodeSettings.from_config(ClassifierConfig())
        separate = dataclasses.replace(settings, result_policy=RESULT_POLICY_SEPARATE)
        folder = "2026-12-11_1430_hevc_cq22"
        with mock.patch("src.service.encode.encode_job.batch_subdir_for", return_value=folder):
            resolved = settings_with_batch_dirname(
                separate, batch_subdir=True, baseline_cq=22.0, root_dirs=["/root"],
                exists=lambda path: not path.endswith("_2"),
            )
            option_off = settings_with_batch_dirname(
                separate, batch_subdir=False, baseline_cq=22.0, root_dirs=["/root"],
                exists=lambda _path: False,
            )
            other_policy = settings_with_batch_dirname(
                settings, batch_subdir=True, baseline_cq=22.0, root_dirs=["/root"],
                exists=lambda _path: False,
            )
        self.assertEqual(resolved.batch_dirname, folder + "_2")
        self.assertIs(option_off, separate)
        self.assertIs(other_policy, settings)

    def test_from_config_copies_coefficient_settings(self) -> None:
        """품질값 자동 조절 한도와 중단 기준이 배치 설정 사본에 함께 담김을 검증"""
        config = ClassifierConfig()
        config.execution.protect_cq_delta_max = 4.0
        config.execution.sample_saving_discard_factor = 1.10
        config.execution.early_stop_margin = 1.30
        settings = EncodeSettings.from_config(config)
        self.assertEqual(settings.protect_cq_delta_max, 4.0)
        self.assertEqual(settings.sample_saving_discard_factor, 1.10)
        self.assertEqual(settings.early_stop_margin, 1.30)
        self.assertEqual(EncodeSettings.from_json(settings.to_json()), settings)


    def test_roundtrip_thresholds_round_trip_and_legacy_json_reads_defaults(self) -> None:
        """화질 기준값이 설정 사본을 왕복하고, 옛 기록 JSON에 없으면 공용 상수 기본값으로 읽히는지 검증"""
        config = ClassifierConfig()
        config.encode.roundtrip_vmaf_threshold = 99.0
        config.encode.roundtrip_ssim_threshold = 0.999
        settings = EncodeSettings.from_config(config)
        self.assertEqual(settings.roundtrip_vmaf_threshold, 99.0)
        self.assertEqual(settings.roundtrip_ssim_threshold, 0.999)
        self.assertEqual(EncodeSettings.from_json(settings.to_json()), settings)

        payload = json.loads(settings.to_json())
        del payload["roundtrip_vmaf_threshold"]
        del payload["roundtrip_ssim_threshold"]
        restored = EncodeSettings.from_json(json.dumps(payload))
        self.assertEqual(restored.roundtrip_vmaf_threshold, ROUNDTRIP_VMAF_THRESHOLD)
        self.assertEqual(restored.roundtrip_ssim_threshold, ROUNDTRIP_SSIM_THRESHOLD)

    def test_precise_tune_time_budget_round_trip_and_legacy_json_reads_default(self) -> None:
        """정밀 결정 제한 시간이 설정 사본을 왕복하고, 옛 기록 JSON에 없으면 기본값으로 읽히는지 검증"""
        config = ClassifierConfig()
        settings = EncodeSettings.from_config(config)
        self.assertEqual(settings.precise_tune_time_budget_sec, TUNE_TIME_BUDGET_SEC)
        self.assertEqual(EncodeSettings.from_json(settings.to_json()), settings)

        config.execution.precise_tune_time_budget_sec = 180.0
        custom = EncodeSettings.from_config(config)
        self.assertEqual(custom.precise_tune_time_budget_sec, 180.0)
        self.assertEqual(EncodeSettings.from_json(custom.to_json()), custom)

        payload = json.loads(custom.to_json())
        del payload["precise_tune_time_budget_sec"]
        restored = EncodeSettings.from_json(json.dumps(payload))
        self.assertEqual(restored.precise_tune_time_budget_sec, TUNE_TIME_BUDGET_SEC)


    def test_args_revision_round_trip_and_legacy_json_reads_zero(self) -> None:
        """인자 판이 설정 사본을 왕복하고, 옛 기록 JSON에 없으면 판 0으로 읽히는지 검증"""
        settings = EncodeSettings.from_config(ClassifierConfig())
        self.assertEqual(settings.args_revision, encoder_specs.ENCODE_ARGS_REVISION)
        self.assertEqual(EncodeSettings.from_json(settings.to_json()), settings)

        payload = json.loads(settings.to_json())
        del payload["args_revision"]
        self.assertEqual(EncodeSettings.from_json(json.dumps(payload)).args_revision, 0)

    def test_ten_bit_output_round_trip_and_legacy_json_reads_false(self) -> None:
        """10비트 출력 설정이 배치 사본을 왕복하고, 옛 작업 기록에 없으면 꺼짐으로 읽히는지 검증"""
        config = ClassifierConfig()
        self.assertFalse(EncodeSettings.from_config(config).ten_bit_output)
        config.execution.ten_bit_output = True
        settings = EncodeSettings.from_config(config)
        self.assertTrue(settings.ten_bit_output)
        self.assertEqual(EncodeSettings.from_json(settings.to_json()), settings)

        payload = json.loads(settings.to_json())
        del payload["ten_bit_output"]
        self.assertFalse(EncodeSettings.from_json(json.dumps(payload)).ten_bit_output)

    def test_from_config_reads_the_current_args_revision(self) -> None:
        """from_config가 현행 인자 판 상수를 그대로 담는지 검증"""
        with mock.patch.object(encoder_specs, "ENCODE_ARGS_REVISION", 3):
            settings = EncodeSettings.from_config(ClassifierConfig())
        self.assertEqual(settings.args_revision, 3)
        self.assertEqual(json.loads(settings.to_json())["args_revision"], 3)

    def test_batch_dirname_round_trips_and_legacy_json_saves_directly(self) -> None:
        """배치 폴더 이름이 설정 사본을 왕복하고, 이름이 없는 옛 기록은 출력 폴더에 바로 저장함"""
        settings = dataclasses.replace(
            EncodeSettings.from_config(ClassifierConfig()), batch_dirname="2026-12-11_1430_hevc_cq22"
        )
        self.assertEqual(EncodeSettings.from_json(settings.to_json()), settings)

        payload = json.loads(settings.to_json())
        del payload["batch_dirname"]
        self.assertEqual(EncodeSettings.from_json(json.dumps(payload)).batch_dirname, "")

    def test_legacy_settings_subdir_batch_json_loads_as_number_without_a_folder(self) -> None:
        """이전 배치 기록의 설정별 하위 폴더 선택은 번호 규칙으로 읽고 배치 폴더를 쓰지 않음"""
        payload = json.loads(EncodeSettings.from_config(ClassifierConfig()).to_json())
        payload["name_conflict"] = "settings_subdir"
        payload.pop("batch_dirname", None)
        restored = EncodeSettings.from_json(json.dumps(payload))
        self.assertEqual(restored.name_conflict, "number")
        self.assertEqual(restored.batch_dirname, "")


    def test_encode_speed_factor_round_trip_and_legacy_json_reads_default(self) -> None:
        """기준 배속이 설정 사본을 왕복하고, 옛 배치 JSON에 없으면 공용 기본값으로 읽히는지 검증"""
        config = ClassifierConfig()
        config.encode.encode_speed_factor = 2.5
        settings = EncodeSettings.from_config(config)
        self.assertEqual(settings.encode_speed_factor, 2.5)
        self.assertEqual(EncodeSettings.from_json(settings.to_json()), settings)

        payload = json.loads(settings.to_json())
        del payload["encode_speed_factor"]
        restored = EncodeSettings.from_json(json.dumps(payload))
        self.assertEqual(restored.encode_speed_factor, DEFAULT_ENCODE_SPEED_FACTOR)


class TestEncodeJobSerialization(unittest.TestCase):
    """EncodeJob 직렬화와 배치 생성을 검증"""

    def test_downscale_comparison_fields_round_trip_and_default(self) -> None:
        """축소 비교 입력과 확정 결과가 JSON 왕복에서 유지되고, 옛 기록은 안전한 기본값으로 읽힘"""
        job = EncodeJob(
            filename="clip.mp4",
            root_dir="/root",
            source_path="/root/clip.mp4",
            source_size=1234,
            source_mtime_ns=5678,
            source_duration_sec=12.5,
            source_ext="mp4",
            fps=30.0,
            quality=26.0,
            purpose=GatePurpose.SAVING,
            output_size=(1920, 1080),
            scale_filter="scale=1920:1080",
            maxrate_kbps=5400,
            corrected_target_kbps=3000.0,
            baseline_quality=22.0,
            precise_tune=True,
            source_width=3840,
            source_height=2160,
            original_target_kbps=4500.0,
            manual_downscale=True,
            downscale_decision=DECISION_KEEP_ORIGINAL,
        )
        restored = job_from_json(job_to_json(job))
        self.assertEqual(restored, job)
        legacy = json.loads(job_to_json(job))
        for key in (
            "source_width",
            "source_height",
            "original_target_kbps",
            "manual_downscale",
            "downscale_decision",
        ):
            del legacy[key]
        old = job_from_json(json.dumps(legacy))
        self.assertIsNone(old.source_width)
        self.assertIsNone(old.original_target_kbps)
        self.assertFalse(old.manual_downscale)
        self.assertEqual(old.downscale_decision, "")

    def test_downscale_job_carries_original_size_and_manual_flag(self) -> None:
        """축소 판정에서 원본(크롭) 화소 크기와 원본 목표 비트레이트, 직접 지정 여부를 남김"""
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            ev = make_eval(
                make_video(filename="clip.mp4", width=3840, height=2160),
                smart_action=SmartAction.ENCODE_DOWNSCALE,
                target_tier=tier,
                target_width=1600,
                target_height=900,
                target_optimal_kbps=1200,
                original_target_optimal_kbps=3600,
                manual_target="1080p",
            )
            job = jobs_from_evaluations([ev], tmp)[0]
        self.assertEqual((job.source_width, job.source_height), (3840, 2160))
        self.assertTrue(job.manual_downscale)
        self.assertEqual(job.downscale_decision, "")
        self.assertIsNotNone(job.original_target_kbps)

    def test_bitrate_fit_designation_sets_the_manual_flag_only_when_it_downscales(self) -> None:
        """비트레이트 맞춤 직접 지정은 실제 축소 판정일 때만 직접 축소로 남기고, 자동으로 처리된 행은 막지 않음"""
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            downscaled = make_eval(
                make_video(filename="clip.mp4", width=3840, height=2160),
                smart_action=SmartAction.ENCODE_DOWNSCALE,
                target_tier=tier,
                target_width=1920,
                target_height=1080,
                manual_target="bitrate_fit",
                downscale_reason=DownscaleReason.MANUAL,
            )
            fallback = make_eval(
                make_video(filename="clip.mp4", width=3840, height=2160),
                manual_target="bitrate_fit",
            )
            downscaled_job = jobs_from_evaluations([downscaled], tmp)[0]
            fallback_job = jobs_from_evaluations([fallback], tmp)[0]
        self.assertTrue(downscaled_job.manual_downscale)
        self.assertFalse(fallback_job.manual_downscale)

    def test_original_quality_survives_jobs_from_evaluations_and_json(self) -> None:
        """축소 후보가 출력 품질값을 덮어써도 축소 전 보호 품질값이 작업과 JSON 왕복에 남는지 검증"""
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            ev = make_eval(
                make_video(filename="clip.mp4", width=3840, height=2160),
                smart_action=SmartAction.ENCODE_DOWNSCALE,
                target_tier=tier,
                target_width=1600,
                target_height=900,
                output_cq=22.0,
                original_output_cq=26.0,
            )
            (job,) = jobs_from_evaluations([ev], tmp)
        self.assertEqual(job.quality, 22.0)
        self.assertEqual(job.original_quality, 26.0)
        self.assertEqual(job_from_json(job_to_json(job)).original_quality, 26.0)

    def test_original_quality_reads_none_from_legacy_json(self) -> None:
        """이전 기록 JSON에 축소 전 보호 품질값이 없으면 None으로 읽히는지 검증"""
        job = EncodeJob(
            filename="clip.mp4",
            root_dir="/root",
            source_path="/root/clip.mp4",
            source_size=1234,
            source_mtime_ns=5678,
            source_duration_sec=12.5,
            source_ext="mp4",
            fps=30.0,
            quality=22.0,
            purpose=GatePurpose.SAVING,
            output_size=None,
            scale_filter=None,
            maxrate_kbps=None,
            original_quality=26.0,
        )
        legacy = json.loads(job_to_json(job))
        del legacy["original_quality"]
        self.assertIsNone(job_from_json(json.dumps(legacy)).original_quality)

    def test_job_json_round_trip_and_create_batch(self) -> None:
        job = EncodeJob(
            filename="clip.mp4",
            root_dir="/root",
            source_path="/root/clip.mp4",
            source_size=1234,
            source_mtime_ns=5678,
            source_duration_sec=12.5,
            source_ext="mp4",
            fps=30.0,
            quality=22.0,
            purpose=GatePurpose.SAVING,
            output_size=(1280, 720),
            scale_filter="scale=1280:720",
            maxrate_kbps=4000,
        )
        self.assertEqual(job_from_json(job_to_json(job)), job)
        with tempfile.TemporaryDirectory() as tmp:
            history = EncodeHistory(f"{tmp}/h.sqlite3", sleep=lambda _s: None)
            try:
                batch_id = create_batch(history, EncodeSettings.from_config(ClassifierConfig()), "/root", [job])
                self.assertEqual(len(history.list_items(batch_id)), 1)
            finally:
                history.close()

    def test_crop_filter_round_trip_and_legacy_json_reads_none(self) -> None:
        """잘라내기 필터가 왕복하고, 이전 기록 JSON에 없으면 None으로 읽히는지 검증"""
        job = EncodeJob(
            filename="clip.mp4",
            root_dir="/root",
            source_path="/root/clip.mp4",
            source_size=1234,
            source_mtime_ns=5678,
            source_duration_sec=12.5,
            source_ext="mp4",
            fps=30.0,
            quality=22.0,
            purpose=GatePurpose.SAVING,
            output_size=None,
            scale_filter=None,
            maxrate_kbps=None,
            crop_filter="crop=1600:1000:260:40",
        )
        self.assertEqual(job_from_json(job_to_json(job)).crop_filter, "crop=1600:1000:260:40")
        legacy = json.loads(job_to_json(job))
        del legacy["crop_filter"]
        self.assertIsNone(job_from_json(json.dumps(legacy)).crop_filter)

    def test_jobs_carry_crop_filter_with_and_without_scale(self) -> None:
        """잘라내기 확정 영상은 축소 여부와 관계없이 crop 필터를 넘기고 축소 크기를 유지하는지 검증"""
        active = ActiveFrame(1600, 1000, 260, 40)
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            plain = make_eval(make_video(filename="clip.mp4"))
            crop_only = make_eval(make_video(filename="clip.mp4"), active_frame=active)
            downscaled = make_eval(
                make_video(filename="clip.mp4"),
                smart_action=SmartAction.ENCODE_DOWNSCALE,
                target_tier=tier,
                target_width=1600,
                target_height=1000,
                active_frame=active,
            )
            jobs = jobs_from_evaluations([plain, crop_only, downscaled], tmp)
        self.assertIsNone(jobs[0].crop_filter)
        self.assertEqual(jobs[1].crop_filter, "crop=1600:1000:260:40")
        self.assertIsNone(jobs[1].output_size)
        self.assertIsNone(jobs[1].scale_filter)
        self.assertEqual(jobs[2].crop_filter, "crop=1600:1000:260:40")
        self.assertEqual(jobs[2].output_size, (1600, 1000))
        self.assertEqual(jobs[2].scale_filter, build_output_scale_expression(1600, 1000))

    def test_scale_algorithm_reaches_the_encode_filter(self) -> None:
        """설정한 보간 방식이 축소 대상의 scale 필터 flags에 들어가는지 검증"""
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            downscaled = make_eval(
                make_video(filename="clip.mp4"),
                smart_action=SmartAction.ENCODE_DOWNSCALE,
                target_tier=tier,
                target_width=1600,
                target_height=1000,
            )
            (job,) = jobs_from_evaluations(
                [downscaled], tmp, scale_algorithm="lanczos"
            )
        assert job.scale_filter is not None
        self.assertTrue(job.scale_filter.endswith(":flags=lanczos"))
        self.assertEqual(job.scale_filter, build_output_scale_expression(1600, 1000, "lanczos"))

    def test_scale_algorithm_for_applies_per_video(self) -> None:
        """영상별 보간 방식이 있으면 그 영상 필터에만 쓰고 이웃은 전역 방식을 쓰는지 검증"""
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("a.mp4", "b.mp4"):
                with open(os.path.join(tmp, name), "wb") as handle:
                    handle.write(b"video")
            evaluations = [
                make_eval(
                    make_video(filename=name),
                    smart_action=SmartAction.ENCODE_DOWNSCALE,
                    target_tier=tier,
                    target_width=1600,
                    target_height=1000,
                )
                for name in ("a.mp4", "b.mp4")
            ]
            jobs = jobs_from_evaluations(
                evaluations,
                tmp,
                scale_algorithm="bicubic",
                scale_algorithm_for=lambda name: "lanczos" if name == "a.mp4" else "bicubic",
            )
        by_name = {job.filename: job for job in jobs}
        assert by_name["a.mp4"].scale_filter is not None
        assert by_name["b.mp4"].scale_filter is not None
        self.assertTrue(by_name["a.mp4"].scale_filter.endswith(":flags=lanczos"))
        self.assertTrue(by_name["b.mp4"].scale_filter.endswith(":flags=bicubic"))

    def test_continuous_downscale_passes_its_exact_size(self) -> None:
        """연속 배율 축소는 규격 박스 식이 아니라 판정이 정한 정확한 크기를 scale 필터로 넘김"""
        tier = RESOLUTION_TIER_BY_KEY["720p"]
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            continuous = make_eval(
                make_video(filename="clip.mp4", width=1920, height=1080),
                smart_action=SmartAction.ENCODE_DOWNSCALE,
                target_tier=tier,
                target_width=1276,
                target_height=716,
                downscale_continuous=True,
            )
            (job,) = jobs_from_evaluations([continuous], tmp)
        self.assertEqual(job.output_size, (1276, 716))
        self.assertEqual(job.scale_filter, "scale=1276:716:flags=bicubic")

    def test_corrected_target_and_maxrate_follow_encoder_factor(self) -> None:
        """계획 입력이 보정 목표 비트레이트와 규격 상한 이내의 여유 있는 최대 비트레이트를 OS 실측과 같은 정의로 담는지 검증"""
        tier = RESOLUTION_TIER_BY_KEY["720p"]
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            downscaled = make_eval(
                make_video(filename="clip.mp4"),
                smart_action=SmartAction.ENCODE_DOWNSCALE,
                target_tier=tier,
                target_width=1280,
                target_height=720,
                target_optimal_kbps=1500,
            )
            (job,) = jobs_from_evaluations([downscaled], tmp, encoder="hevc_nvenc")
            (plain,) = jobs_from_evaluations([downscaled], tmp)
        self.assertEqual(job.corrected_target_kbps, 1500.0 * encoder_size_factor("hevc_nvenc"))
        self.assertEqual(job.maxrate_kbps, tier.max_bitrate_kbps)
        # - 인코더를 주지 않으면 계수 1.0이므로 보정값이 모델 목표 그대로이고 여유 배수만 적용
        self.assertEqual(plain.corrected_target_kbps, 1500.0)
        self.assertEqual(plain.maxrate_kbps, 2300)

        restored = job_from_json(job_to_json(job))
        self.assertEqual(restored.corrected_target_kbps, 1500.0 * encoder_size_factor("hevc_nvenc"))
        legacy = json.loads(job_to_json(job))
        del legacy["corrected_target_kbps"]
        self.assertIsNone(job_from_json(json.dumps(legacy)).corrected_target_kbps)

    def test_maxrate_detail_shows_the_applied_value_below_the_tier_limit(self) -> None:
        """일반 최대 비트레이트가 규격 상한보다 작아도 안내가 실제 인코딩 인자와 같은 값을 표시"""
        tier = RESOLUTION_TIER_BY_KEY["720p"]
        config = ClassifierConfig(
            encode=EncodeConfig(max_resolution_tier=tier.key),
            # - 보정 목표에 여유 배수를 곱해도 720p 규격 상한 아래에 남는 기준 비트레이트
            bitrate_model=BitrateModelConfig(base_target_kbps=650),
        )
        video = make_video(
            filename="clip.mp4", width=1920, height=1080, vid_kbps=9000, vid_size_MB=500.0, duration=120.0
        )
        ev = VideoEvaluator.evaluate_video(video, config)
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            (job,) = jobs_from_evaluations([ev], tmp, encoder=config.encode.encode_codec)
        self.assertEqual(ev.smart_action, SmartAction.ENCODE_DOWNSCALE)
        assert job.maxrate_kbps is not None
        self.assertLess(job.maxrate_kbps, tier.max_bitrate_kbps)
        detail = format_maxrate_detail(ev)
        self.assertTrue(detail.startswith(f"최대 비트레이트 {job.maxrate_kbps / KBPS_PER_MBPS:.1f}Mbps"), detail)
        self.assertIn(f"여유 {job.maxrate_kbps / ev.target_optimal_kbps:.1f}배", detail)

    def test_expected_sizes_round_trip_and_missing_keys_read_as_none(self) -> None:
        """판정 예상 용량과 예상 절약이 왕복하고, 이전 기록 JSON에 없으면 None으로 읽히는지 검증"""
        job = EncodeJob(
            filename="clip.mp4",
            root_dir="/root",
            source_path="/root/clip.mp4",
            source_size=1234,
            source_mtime_ns=5678,
            source_duration_sec=12.5,
            source_ext="mp4",
            fps=30.0,
            quality=22.0,
            purpose=GatePurpose.SAVING,
            output_size=None,
            scale_filter=None,
            maxrate_kbps=None,
            expected_after_mb=398.5,
            expected_delta_mb=-12.25,
        )
        restored = job_from_json(job_to_json(job))
        self.assertEqual(restored.expected_after_mb, 398.5)
        self.assertEqual(restored.expected_delta_mb, -12.25)
        legacy = json.loads(job_to_json(job))
        del legacy["expected_after_mb"]
        del legacy["expected_delta_mb"]
        read_back = job_from_json(json.dumps(legacy))
        self.assertIsNone(read_back.expected_after_mb)
        self.assertIsNone(read_back.expected_delta_mb)

    def test_baseline_quality_round_trip_and_legacy_json_reads_none(self) -> None:
        """기준 품질값이 작업 기록을 왕복하고, 이전 기록 JSON에 없으면 None으로 읽히는지 검증"""
        job = EncodeJob(
            filename="clip.mp4",
            root_dir="/root",
            source_path="/root/clip.mp4",
            source_size=1234,
            source_mtime_ns=5678,
            source_duration_sec=12.5,
            source_ext="mp4",
            fps=30.0,
            quality=28.0,
            purpose=GatePurpose.SAVING,
            output_size=None,
            scale_filter=None,
            maxrate_kbps=None,
            baseline_quality=22.0,
        )
        restored = job_from_json(job_to_json(job))
        self.assertEqual(restored.baseline_quality, 22.0)
        self.assertEqual(restored.quality, 28.0)
        legacy = json.loads(job_to_json(job))
        del legacy["baseline_quality"]
        self.assertIsNone(job_from_json(json.dumps(legacy)).baseline_quality)

    def test_jobs_carry_configured_baseline_quality(self) -> None:
        """설정의 화질 기준값을 넘기면 작업마다 담기고, 넘기지 않으면 None인지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            evaluation = make_eval(make_video(filename="clip.mp4"))
            (configured,) = jobs_from_evaluations([evaluation], tmp, baseline_quality=22.0)
            (absent,) = jobs_from_evaluations([evaluation], tmp)
        self.assertEqual(configured.baseline_quality, 22.0)
        self.assertEqual(configured.quality, 22.0)
        self.assertIsNone(absent.baseline_quality)

    def test_precise_tune_flag_round_trip_and_legacy_json_reads_false(self) -> None:
        """정밀 결정 대상 여부가 작업 기록을 왕복하고, 이전 기록 JSON에 없으면 거짓으로 읽히는지 검증"""
        job = EncodeJob(
            filename="clip.mp4",
            root_dir="/root",
            source_path="/root/clip.mp4",
            source_size=1234,
            source_mtime_ns=5678,
            source_duration_sec=12.5,
            source_ext="mp4",
            fps=30.0,
            quality=22.0,
            purpose=GatePurpose.SAVING,
            output_size=None,
            scale_filter=None,
            maxrate_kbps=None,
            precise_tune=True,
        )
        self.assertTrue(job_from_json(job_to_json(job)).precise_tune)
        legacy = json.loads(job_to_json(job))
        del legacy["precise_tune"]
        self.assertFalse(job_from_json(json.dumps(legacy)).precise_tune)

    def test_jobs_carry_the_precise_tune_selection_from_the_config(self) -> None:
        """설정을 넘기면 적용 범위 판정 결과가 작업에 담기고, 넘기지 않으면 거짓인지 검증"""
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            evaluation = make_eval(make_video(filename="clip.mp4"), bitrate_ratio=1.3)
            (selected,) = jobs_from_evaluations([evaluation], tmp, config=ClassifierConfig())
            (off_config,) = jobs_from_evaluations(
                [evaluation], tmp, config=ClassifierConfig(encode=EncodeConfig(precise_quality_mode="off"))
            )
            (absent,) = jobs_from_evaluations([evaluation], tmp)
        self.assertTrue(selected.precise_tune)
        self.assertFalse(off_config.precise_tune)
        self.assertFalse(absent.precise_tune)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestPurposeByKeyframe(unittest.TestCase):
    """계획 입력의 게이트 목적: 키프레임 간격이 초과된 영상은 판정 종류와 무관하게 KF 교정, 정상이면 판정 종류대로"""

    def _purpose(self, action: SmartAction, keyframe_exceeded: bool) -> GatePurpose:
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            evaluation = make_eval(
                make_video(filename="clip.mp4"),
                smart_action=action,
                is_keyframe_exceeded=keyframe_exceeded,
            )
            (job,) = jobs_from_evaluations([evaluation], tmp)
        return job.purpose

    def test_size_judged_actions_become_keyframe_fix_when_the_keyframe_is_exceeded(self) -> None:
        """과화질, 축소, 코덱 전환은 키프레임 초과면 크기로 폐기하지 않도록 KF 교정 목적을 받음"""
        for action in (SmartAction.ENCODE_OVER, SmartAction.ENCODE_DOWNSCALE, SmartAction.ENCODE_CODEC_UPGRADE):
            with self.subTest(action=action):
                self.assertIs(self._purpose(action, True), GatePurpose.KEYFRAME_FIX)

    def test_normal_keyframe_keeps_the_saving_purpose_of_size_judged_actions(self) -> None:
        """키프레임이 정상이면 과화질, 축소, 코덱 전환은 절약 목적을 유지"""
        for action in (SmartAction.ENCODE_OVER, SmartAction.ENCODE_DOWNSCALE, SmartAction.ENCODE_CODEC_UPGRADE):
            with self.subTest(action=action):
                self.assertIs(self._purpose(action, False), GatePurpose.SAVING)

    def test_compatibility_target_is_keyframe_fix_only_when_exceeded(self) -> None:
        """호환 목적은 키프레임 초과일 때만 KF 교정이 되고, 정상이면 그대로 호환 목적"""
        self.assertIs(self._purpose(SmartAction.ENCODE_COMPAT, True), GatePurpose.KEYFRAME_FIX)
        self.assertIs(self._purpose(SmartAction.ENCODE_COMPAT, False), GatePurpose.COMPAT)

    def test_manual_encode_and_manual_active_frame_downscale_become_transform(self) -> None:
        """직접 지정 품질 인코딩과 사용자 지정 활성 화면이 적용된 축소 인코딩은 변환 우선 목적을 받음"""
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            video = make_video(filename="clip.mp4")
            for action, applied in (
                (SmartAction.ENCODE_MANUAL, True),
                (SmartAction.ENCODE_MANUAL, False),
                (SmartAction.ENCODE_DOWNSCALE, True),
            ):
                with self.subTest(action=action, applied=applied):
                    evaluation = make_eval(
                        video, smart_action=action, manual_active_frame_applied=applied
                    )
                    (job,) = jobs_from_evaluations([evaluation], tmp)
                    self.assertIs(job.purpose, GatePurpose.TRANSFORM)

    def test_manual_output_tier_downscale_keeps_saving_purpose(self) -> None:
        """사용자 지정 활성 화면이 적용되지 않은 축소 인코딩은 절약 목적 유지"""
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "clip.mp4"), "wb") as handle:
                handle.write(b"video")
            evaluation = make_eval(
                make_video(filename="clip.mp4"),
                smart_action=SmartAction.ENCODE_DOWNSCALE,
                manual_active_frame_applied=False,
            )
            (job,) = jobs_from_evaluations([evaluation], tmp)
        self.assertIs(job.purpose, GatePurpose.SAVING)

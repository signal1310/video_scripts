"""기준 비트레이트 쌍과 화질 등급 경계 단위 테스트

- 원본 기준(source)은 화질 기준값과 인코더에서 분리된 객관적 기준이고,
  목표 기준(target)은 선택 인코더와 화질 기준값을 반영한 모델 목표임을 검증
"""

import unittest

from src.core.config import ClassifierConfig, EncodeConfig
from src.core.evaluation.quality_metrics import (
    MIN_OPTIMAL_BITRATE_KBPS,
    calc_encode_workload_ratio,
    calc_optimal_bitrate,
    calc_optimal_pair,
    classify_quality_zone,
    reference_codec_weight,
    resolve_quality_zone,
)
from src.core.models import QualityZone, VideoProps
from src.core.quality_target import BASELINE_CQ_DEFAULT


def _vid(kbps: int = 9000, width: int = 1920, height: int = 1080) -> VideoProps:
    """판정 기준 비트레이트를 세울 1080p 30fps H.264 테스트 영상 생성"""
    size_mb = (kbps + 128) * 1000 * 600 / 8 / (1024 * 1024)
    return VideoProps(
        "clip.mp4", width, height, 0, 30.0, kbps, 128, size_mb, 600.0, "h264", 1.0
    )


def _cfg(baseline_cq: float = BASELINE_CQ_DEFAULT, codec: str = "hevc_nvenc") -> ClassifierConfig:
    """화질 기준값과 목표 인코더만 지정한 설정 생성"""
    return ClassifierConfig(encode=EncodeConfig(baseline_cq=baseline_cq, encode_codec=codec))


class TestCalcOptimalBitrate(unittest.TestCase):
    """해상도, FPS, 코덱 계수를 반영한 기준 비트레이트 산출 검증"""

    def test_default_reference_size_keeps_the_base_target(self) -> None:
        """기본 기준 크기와 FPS, H.264는 기준 비트레이트를 그대로 씀을 검증"""
        cfg = ClassifierConfig()
        self.assertEqual(
            calc_optimal_bitrate(1280, 720, cfg.bitrate_model, cfg.codec_weights),
            cfg.bitrate_model.base_target_kbps,
        )

    def test_bitrate_is_never_below_the_floor(self) -> None:
        """아주 작은 영상도 최소 비트레이트 아래로 내려가지 않음을 검증"""
        cfg = ClassifierConfig()
        self.assertEqual(
            calc_optimal_bitrate(16, 16, cfg.bitrate_model, cfg.codec_weights, fps=1.0),
            MIN_OPTIMAL_BITRATE_KBPS,
        )

    def test_encoder_changes_only_the_k_slope(self) -> None:
        """기본 화질 기준값에서는 인코더를 줘도 기준 비트레이트가 같음을 검증"""
        cfg = ClassifierConfig()
        plain = calc_optimal_bitrate(1920, 1080, cfg.bitrate_model, cfg.codec_weights)
        typed = calc_optimal_bitrate(
            1920, 1080, cfg.bitrate_model, cfg.codec_weights, encoder="libx265"
        )
        self.assertEqual(plain, typed)


class TestCalcOptimalPair(unittest.TestCase):
    """원본 저화질 판정 기준과 목표 인코딩 기준 비트레이트 쌍 검증"""

    def test_source_side_matches_the_objective_default_basis(self) -> None:
        """원본 기준은 기본 화질 기준값의 객관적 기준 비트레이트와 같음을 검증"""
        vid = _vid()
        cfg = _cfg()
        source_kbps, _ = calc_optimal_pair(vid, cfg)
        self.assertEqual(
            source_kbps,
            calc_optimal_bitrate(
                vid.width, vid.height, cfg.bitrate_model, cfg.codec_weights, vid.fps, vid.codec
            ),
        )

    def test_target_side_keeps_the_configured_baseline_and_encoder(self) -> None:
        """목표 기준은 설정 화질 기준값과 목표 인코더 계열로 계산함을 검증"""
        vid = _vid()
        cfg = _cfg(baseline_cq=26.0, codec="libx264")
        _, target_kbps = calc_optimal_pair(vid, cfg)
        self.assertEqual(
            target_kbps,
            calc_optimal_bitrate(
                vid.width,
                vid.height,
                cfg.bitrate_model,
                cfg.codec_weights,
                vid.fps,
                "h264",
                cfg.encode.baseline_cq,
                encoder="libx264",
            ),
        )

    def test_changing_baseline_cq_keeps_source_ratio_and_moves_target(self) -> None:
        """화질 기준값 22 -> 26에서 원본 기준과 r_src는 그대로이고 목표 기준만 내려감을 검증"""
        vid = _vid()
        source_22, target_22 = calc_optimal_pair(vid, _cfg(22.0))
        source_26, target_26 = calc_optimal_pair(vid, _cfg(26.0))
        self.assertEqual(source_22, source_26)
        self.assertAlmostEqual(vid.vid_kbps / source_22, vid.vid_kbps / source_26)
        self.assertLess(target_26, target_22)

    def test_default_baseline_keeps_the_previous_values(self) -> None:
        """기본 화질 기준값에서는 양쪽 기준이 화질 기준값을 쓰던 이전 값과 같음을 검증"""
        vid = _vid()
        cfg = _cfg()
        source_kbps, target_kbps = calc_optimal_pair(vid, cfg)
        self.assertEqual(
            source_kbps,
            calc_optimal_bitrate(
                vid.width,
                vid.height,
                cfg.bitrate_model,
                cfg.codec_weights,
                vid.fps,
                vid.codec,
                BASELINE_CQ_DEFAULT,
            ),
        )
        self.assertEqual(
            target_kbps,
            calc_optimal_bitrate(
                vid.width,
                vid.height,
                cfg.bitrate_model,
                cfg.codec_weights,
                vid.fps,
                "hevc",
                BASELINE_CQ_DEFAULT,
                encoder="hevc_nvenc",
            ),
        )


class TestReferenceCodecWeight(unittest.TestCase):
    """기준 코덱 이름에서 코덱 가중치를 읽는 규칙 검증"""

    def test_valid_names_return_the_configured_weight(self) -> None:
        """유효한 네 이름이 그 코덱 가중치 설정값을 그대로 돌려줌을 검증"""
        cfg = ClassifierConfig()
        self.assertEqual(reference_codec_weight(cfg.codec_weights, "h264"), 1.0)
        self.assertEqual(reference_codec_weight(cfg.codec_weights, "hevc_vp9"), 0.8)
        self.assertEqual(reference_codec_weight(cfg.codec_weights, "av1"), 0.65)
        self.assertEqual(reference_codec_weight(cfg.codec_weights, "legacy"), 1.3)

    def test_non_default_weights_follow_the_setting(self) -> None:
        """코덱 가중치를 바꾸면 기준 코덱 가중치도 그 값을 따라감을 검증"""
        cfg = ClassifierConfig()
        cfg.codec_weights.av1 = 0.55
        self.assertAlmostEqual(reference_codec_weight(cfg.codec_weights, "av1"), 0.55)

    def test_unknown_name_falls_back_to_one(self) -> None:
        """미등록 이름과 빈 값은 1.0을 돌려줌을 검증"""
        cfg = ClassifierConfig()
        for invalid in ("h265", "", "avc"):
            with self.subTest(invalid=invalid):
                self.assertEqual(reference_codec_weight(cfg.codec_weights, invalid), 1.0)


class TestQualityZone(unittest.TestCase):
    """비트레이트 비율의 화질 등급 판정과 저화질 우선 순서 검증"""

    def test_classify_uses_strict_thresholds(self) -> None:
        """저화질과 과화질 경계의 안쪽, 바깥쪽 판정이 엄밀함을 검증"""
        th = ClassifierConfig().thresholds
        self.assertEqual(classify_quality_zone(th.low_bitrate_ratio, th), QualityZone.OPTIMAL)
        self.assertEqual(
            classify_quality_zone(th.low_bitrate_ratio - 0.0001, th), QualityZone.LOW
        )
        self.assertEqual(classify_quality_zone(th.over_bitrate_ratio, th), QualityZone.OPTIMAL)
        self.assertEqual(
            classify_quality_zone(th.over_bitrate_ratio + 0.0001, th), QualityZone.OVER
        )

    def test_low_source_zone_wins_over_over_output_zone(self) -> None:
        """원본 기준 저화질이면 출력 기준 과화질이어도 저화질로 판정함을 검증"""
        th = ClassifierConfig().thresholds
        self.assertEqual(
            resolve_quality_zone(th.low_bitrate_ratio * 0.5, th.over_bitrate_ratio * 2, th),
            QualityZone.LOW,
        )

    def test_codec_upgrade_and_ten_bit_margins_raise_the_over_boundary(self) -> None:
        """동급 이상 코덱과 10비트 SDR 여유치는 과화질 경계를 넓힘을 검증"""
        th = ClassifierConfig().thresholds
        ratio = th.over_bitrate_ratio + 0.01
        self.assertEqual(resolve_quality_zone(1.0, ratio, th), QualityZone.OVER)
        self.assertEqual(
            resolve_quality_zone(1.0, ratio, th, source_weight=0.8, target_weight=0.8),
            QualityZone.OPTIMAL,
        )
        self.assertEqual(resolve_quality_zone(1.0, ratio, th, is_10bit=True), QualityZone.OPTIMAL)


class TestEncodeWorkload(unittest.TestCase):
    """1080p 30fps 대비 인코딩 작업량 배수 검증"""

    def test_reference_size_has_unit_workload(self) -> None:
        """1080p 30fps는 작업량 1.0배임을 검증"""
        self.assertAlmostEqual(calc_encode_workload_ratio(1920, 1080, 30.0), 1.0)

    def test_workload_scales_with_pixels_per_second(self) -> None:
        """화소 처리량이 4배인 영상은 작업량도 4임을 검증"""
        self.assertAlmostEqual(calc_encode_workload_ratio(3840, 2160, 30.0), 4.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

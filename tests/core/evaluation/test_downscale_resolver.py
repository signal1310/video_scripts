"""축소 후보 선택과 연속 배율 후보, 미세 축소 가드 판정 단위 테스트"""

import unittest

from src.core.config import ClassifierConfig, EncodeConfig, ThresholdsConfig
from src.core.evaluation import quality_metrics
from src.core.evaluation.downscale_resolver import (
    OutputCandidate,
    has_bitrate_fit_candidate,
    resolve_downscale,
    select_output_candidate,
)
from src.core.models import DownscaleSkipReason, VideoProps
from src.core.resolution_tiers import (
    BITRATE_FIT_KEY,
    ENCODE_DESIGNATION_KEY,
    ENCODE_EXCLUDE_KEY,
    KEEP_RESOLUTION_KEY,
    RESOLUTION_TIER_BY_KEY,
)
from src.core.smart_action import DownscaleReason
from tests._legacy_model import use_legacy_size_model


def _vid(kbps: int, width: int, height: int, duration: float = 600.0) -> VideoProps:
    """비디오 비트레이트와 길이에 맞춘 용량을 가진 테스트 영상 생성"""
    size_mb = (kbps + 128) * 1000 * duration / 8 / (1024 * 1024)
    return VideoProps(
        "clip.mp4", width, height, 0, 30.0, kbps, 128, size_mb, duration, "h264", 1.0
    )


def _source_ratio(vid: VideoProps, cfg: ClassifierConfig) -> float:
    """판정과 같은 원본 기준 최적 비트레이트로 r_src 산출"""
    optimal = quality_metrics.calc_optimal_bitrate(
        vid.width, vid.height, cfg.bitrate_model, cfg.codec_weights, vid.fps, vid.codec
    )
    return vid.vid_kbps / optimal


def _downscale_cfg(
    tier: str = "none",
    *,
    basis: str = "short_side",
    auto_fit: bool = True,
    **thresholds: float,
) -> ClassifierConfig:
    """최대 해상도와 기준, 비트레이트 맞춤만 지정한 설정 생성"""
    return ClassifierConfig(
        encode=EncodeConfig(
            max_resolution_tier=tier,
            max_resolution_basis=basis,
            auto_downscale_by_bitrate=auto_fit,
        ),
        thresholds=ThresholdsConfig(**thresholds),
    )


class TestOutputCandidate(unittest.TestCase):
    """후보 값의 화소 수와 기본 연속 배율 여부를 검증"""

    def test_pixels_and_default_flag(self) -> None:
        """화소 수는 출력 크기의 곱이고 연속 배율은 기본 거짓"""
        candidate = OutputCandidate(
            RESOLUTION_TIER_BY_KEY["720p"], DownscaleReason.BITRATE_FIT, (1276, 716)
        )
        self.assertEqual(candidate.pixels, 1276 * 716)
        self.assertFalse(candidate.continuous)


class TestSelectOutputCandidate(unittest.TestCase):
    """직접 지정, 상한, 연속 배율 후보의 선택과 같은 크기 우선순위를 검증"""

    def setUp(self) -> None:
        use_legacy_size_model(self)

    def test_keep_encode_and_exclude_designation_return_none(self) -> None:
        """축소 안 함, 인코딩 지정, 인코딩 제외는 다른 후보를 만들지 않음"""
        vid = _vid(9000, 1920, 1080)
        cfg = _downscale_cfg("720p")
        for target in (KEEP_RESOLUTION_KEY, ENCODE_DESIGNATION_KEY, ENCODE_EXCLUDE_KEY):
            with self.subTest(target=target):
                self.assertIsNone(
                    select_output_candidate(vid, cfg, _source_ratio(vid, cfg), target)
                )

    def test_manual_target_returns_its_own_size(self) -> None:
        """직접 지정 규격은 다른 후보보다 우선하고 그 규격의 실제 크기를 담음"""
        vid = _vid(9000, 1920, 1080)
        candidate = select_output_candidate(vid, _downscale_cfg("720p"), 2.0, "360p")
        assert candidate is not None
        self.assertEqual(candidate.reason, DownscaleReason.MANUAL)
        self.assertEqual(candidate.output_size, (640, 360))
        self.assertFalse(candidate.continuous)

    def test_bitrate_fit_designation_uses_the_fit_path_with_setting_off(self) -> None:
        """설정이 꺼져 있어도 비트레이트 맞춤 지정은 설정이 켜진 자동 판정과 같은 출력 크기를 직접 지정 사유로 씀"""
        vid = _vid(1200, 1920, 1080)
        auto = select_output_candidate(vid, _downscale_cfg(), _source_ratio(vid, _downscale_cfg()))
        assert auto is not None
        cfg_off = _downscale_cfg(auto_fit=False)
        candidate = select_output_candidate(
            vid, cfg_off, _source_ratio(vid, cfg_off), BITRATE_FIT_KEY
        )
        assert candidate is not None
        self.assertEqual(candidate.output_size, auto.output_size)
        self.assertEqual(candidate.output_size, (1276, 716))
        self.assertTrue(candidate.continuous)
        self.assertEqual(candidate.reason, DownscaleReason.MANUAL)

    def test_bitrate_fit_designation_without_candidate_falls_back_to_auto(self) -> None:
        """비트레이트 맞춤 후보가 없으면 직접 지정은 자동 판정과 같은 후보를 씀"""
        vid = _vid(9000, 3840, 2160)
        cfg = _downscale_cfg("720p", auto_fit=False)
        ratio = _source_ratio(vid, cfg)
        designated = select_output_candidate(vid, cfg, ratio, BITRATE_FIT_KEY)
        automatic = select_output_candidate(vid, cfg, ratio)
        self.assertEqual(designated, automatic)
        assert designated is not None
        self.assertEqual(designated.reason, DownscaleReason.MAX_RESOLUTION)

    def test_bitrate_fit_designation_without_any_candidate_returns_none(self) -> None:
        """저화질이 아니고 다른 후보도 없으면 직접 지정도 후보를 만들지 않음"""
        vid = _vid(9000, 1920, 1080)
        cfg = _downscale_cfg(auto_fit=False)
        self.assertIsNone(select_output_candidate(vid, cfg, _source_ratio(vid, cfg), BITRATE_FIT_KEY))

    def test_has_bitrate_fit_candidate_ignores_the_setting(self) -> None:
        """후보 유무 판정은 설정 스위치와 관계없이 저화질 원본에서 참"""
        low = _vid(1200, 1920, 1080)
        high = _vid(9000, 1920, 1080)
        cfg_off = _downscale_cfg(auto_fit=False)
        self.assertTrue(has_bitrate_fit_candidate(low, cfg_off, _source_ratio(low, cfg_off)))
        self.assertFalse(has_bitrate_fit_candidate(high, cfg_off, _source_ratio(high, cfg_off)))

    def test_basis_decides_the_max_resolution_size(self) -> None:
        """같은 원본이라도 최대 해상도 기준에 따라 후보 크기가 달라지고 짧은 변 기준은 상한 안으로 봄"""
        vid = _vid(9000, 2560, 1080)
        expected = {"pixel_area": (2216, 932), "box": (1920, 808)}
        for basis, size in expected.items():
            with self.subTest(basis=basis):
                cfg = _downscale_cfg("1080p", basis=basis)
                candidate = select_output_candidate(vid, cfg, _source_ratio(vid, cfg))
                assert candidate is not None
                self.assertEqual(candidate.output_size, size)
                self.assertEqual(candidate.reason, DownscaleReason.MAX_RESOLUTION)
        cfg = _downscale_cfg("1080p")
        self.assertIsNone(select_output_candidate(vid, cfg, _source_ratio(vid, cfg)))
        self.assertEqual(resolve_downscale(vid, cfg, _source_ratio(vid, cfg)), (None, None))

    def test_alignment_loss_at_tier_box_makes_no_candidate(self) -> None:
        """규격 상한에 맞는 원본은 정렬 내림 손실만으로 상한 후보나 거의 같은 크기 사유를 만들지 않음"""
        cases = (
            (854, 480, "480p", ("short_side", "pixel_area", "box")),
            (2560, 1080, "1080p", ("short_side",)),
            (1282, 720, "720p", ("short_side",)),
        )
        for width, height, tier_key, bases in cases:
            vid = _vid(9000, width, height)
            for basis in bases:
                with self.subTest(size=(width, height), tier=tier_key, basis=basis):
                    cfg = _downscale_cfg(tier_key, basis=basis)
                    self.assertIsNone(select_output_candidate(vid, cfg, _source_ratio(vid, cfg)))
                    self.assertEqual(resolve_downscale(vid, cfg, _source_ratio(vid, cfg)), (None, None))

    def test_continuous_candidate_beats_the_fixed_fit_tier(self) -> None:
        """저비트레이트 1080p는 고정 720p보다 작은 연속 크기를 비트레이트 맞춤 후보로 채택"""
        vid = _vid(1200, 1920, 1080)
        cfg = _downscale_cfg()
        candidate = select_output_candidate(vid, cfg, _source_ratio(vid, cfg))
        assert candidate is not None
        self.assertEqual(candidate.output_size, (1276, 716))
        self.assertTrue(candidate.continuous)
        self.assertEqual(candidate.reason, DownscaleReason.BITRATE_FIT)
        self.assertEqual(candidate.tier.key, "720p")

    def test_fixed_fit_tier_wins_when_continuous_is_larger(self) -> None:
        """연속 크기가 고정 규격보다 크면 고정 규격을 채택"""
        vid = _vid(3000, 3840, 2160)
        cfg = _downscale_cfg()
        candidate = select_output_candidate(vid, cfg, _source_ratio(vid, cfg))
        assert candidate is not None
        self.assertEqual(candidate.output_size, (1920, 1080))
        self.assertFalse(candidate.continuous)

    def test_tie_break_prefers_max_resolution(self) -> None:
        """같은 출력 크기면 최대 해상도 초과를 사유로 정함"""
        vid = _vid(1200, 3840, 2160)
        cfg = _downscale_cfg("720p")
        candidate = select_output_candidate(vid, cfg, _source_ratio(vid, cfg))
        assert candidate is not None
        self.assertEqual(candidate.output_size, (1280, 720))
        self.assertEqual(candidate.reason, DownscaleReason.MAX_RESOLUTION)

    def test_no_candidate_when_source_is_not_low_bitrate(self) -> None:
        """저화질이 아닌 원본은 비트레이트 맞춤 후보를 만들지 않음"""
        vid = _vid(9000, 3840, 2160)
        cfg = _downscale_cfg()
        self.assertIsNone(select_output_candidate(vid, cfg, _source_ratio(vid, cfg)))


class TestResolveDownscale(unittest.TestCase):
    """후보를 축소 추정으로 바꾸는 경로와 미세 축소 가드 사유를 검증"""

    def setUp(self) -> None:
        use_legacy_size_model(self)

    def test_continuous_estimate_uses_the_candidate_size(self) -> None:
        """연속 배율 후보가 채택되면 추정의 출력 크기와 연속 표시가 후보를 따름"""
        vid = _vid(1200, 1920, 1080)
        cfg = _downscale_cfg()
        estimate, skip_reason = resolve_downscale(vid, cfg, _source_ratio(vid, cfg))
        assert estimate is not None
        self.assertIsNone(skip_reason)
        self.assertEqual((estimate.target_width, estimate.target_height), (1276, 716))
        self.assertTrue(estimate.continuous)
        self.assertEqual(estimate.reason, DownscaleReason.BITRATE_FIT)

    def test_near_same_size_keeps_only_the_box_excess_reason(self) -> None:
        """박스를 조금 넘는 원본은 거의 같은 크기 사유를, 박스 안 원본은 사유 없이 None"""
        cfg = _downscale_cfg("1080p")
        outside = _vid(9000, 1920, 1088)
        estimate_out, skip_out = resolve_downscale(outside, cfg, _source_ratio(outside, cfg))
        self.assertIsNone(estimate_out)
        self.assertEqual(skip_out, DownscaleSkipReason.NEAR_SAME_SIZE)
        inside = _vid(9000, 1920, 1080)
        self.assertEqual(resolve_downscale(inside, cfg, _source_ratio(inside, cfg)), (None, None))

    def test_no_limit_returns_nothing(self) -> None:
        """상한과 비트레이트 맞춤 후보가 없으면 추정도 사유도 없음"""
        vid = _vid(9000, 1920, 1080)
        cfg = ClassifierConfig(encode=EncodeConfig())
        self.assertEqual(resolve_downscale(vid, cfg, _source_ratio(vid, cfg)), (None, None))


if __name__ == "__main__":
    unittest.main()


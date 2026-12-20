"""판정 원리 탭의 앵커 절과 내부 고정 기준값 안내 표 검증"""

import hashlib
import os
import re
import unittest
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.core.analysis.frame_analysis import (
    SSIM_CONFIRMED_FAIL_OFFSET,
    SSIM_CONFIRMED_PASS_OFFSET,
    VMAF_CONFIRMED_OFFSET,
    VMAF_SUBSAMPLE,
    VR_MIN_LONG_SIDE,
)
from src.core.analysis.frame_crop_region import EDGE_SNAP_MIN_PX, EDGE_SNAP_RATIO
from src.core.analysis.frame_scan import BLACK_FRAME_PIXEL_RATIO, BLACK_LUMA_THRESHOLD
from src.core.config import (
    PRECISE_QUALITY_MODE_SELECTIVE,
    ClassifierConfig,
    EncodeConfig,
    ThresholdsConfig,
)
from src.core.encode.encode_gate import DURATION_TOLERANCE_MIN_SEC, DURATION_TOLERANCE_RATIO
from src.core.encoder_specs import (
    get_encode_codec_family,
    get_encode_codec_label,
    resolve_level_cap_kbps,
)
from src.core.evaluation.classification_policy import CODEC_UPGRADE_MIN_GAIN_RATIO
from src.core.evaluation.evaluator import VideoEvaluator
from src.core.evaluation.quality_metrics import (
    calc_optimal_bitrate,
    calc_optimal_pair,
    reference_codec_weight,
)
from src.core.evaluation.size_estimator import (
    STATIC_SCREEN_RATIO_FLOOR,
    STATIC_SCREEN_RATIO_THRESHOLD,
    calc_stream_bitrate_factor,
    estimate_after_size_mb,
    estimate_video_stream_mb,
)
from src.core.models import BYTES_PER_MB
from src.core.precise_tune_policy import (
    PRECISE_TUNE_BOUNDARY_MARGIN,
    PRECISE_TUNE_COMPARE_TOLERANCE,
    should_precise_tune,
)
from src.core.probe_parser import BITS_PER_BYTE, BITS_PER_KBIT
from src.core.quality_target import (
    BASELINE_CQ_DEFAULT,
    BASELINE_CQ_MAX,
    BASELINE_CQ_MIN,
    ENCODER_SIZE_FACTORS,
    MAXRATE_HEADROOM_MULTIPLIER,
    MAXRATE_ROUND_KBPS,
    PROTECT_CQ_DELTA_MAX,
    SAME_OR_BETTER_CODEC_OVER_MARGIN,
    TEN_BIT_SDR_OVER_MARGIN,
    corrected_target_kbps,
    encoder_size_factor,
    expected_output_kbps_for_quality,
    format_cq_value,
    general_maxrate_kbps,
    protect_cq_upper_bound,
    protect_cq_value,
    quality_for_expected_output_kbps,
    reference_video_optimal_kbps,
    round_display_kbps,
)
from src.core.resolution_tiers import (
    RESOLUTION_TIER_BY_KEY,
    VALID_MAX_RESOLUTION_BASES,
    Orientation,
    max_resolution_dimensions,
)
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS
from src.core.smart_action import SmartAction
from src.gui.help import help_concepts_rules
from src.gui.help.help_concepts_page import (
    MEASURED_BASELINE_CQ_MAX,
    MEASURED_VMAF_AT_DEFAULT,
    MEASURED_VMAF_AT_MAX,
    build_concepts_html,
    example_video,
)
from src.gui.settings.base_bitrate_unit import base_target_display_kbps
from src.gui.settings.baseline_bitrate_link import (
    QUALITY_STEP,
    bitrate_range_for_encoder,
    format_range,
)
from src.gui.styles.palettes import DARK_PALETTE, LIGHT_PALETTE
from tests._factories import make_eval
from tests.tools._retired_terms import (
    SCOPE_HELP_HTML,
    find_forbidden_chars,
    find_term_hits,
    load_retired_terms,
    strip_html_tags,
)

_APP = QApplication.instance() or QApplication([])

# - 기본 설정 렌더링 결과를 동결: 절 분리는 HTML을 한 글자도 바꾸지 않아야 함
# - 인코더 크기 보정 계수와 그로 인한 예상 용량이 이 화면에 나오므로 계수를 다시 맞추면 해시도 함께 갱신
# - hevc_nvenc 계수를 3.25로 다시 탐색한 값에 맞춰 표시 배수와 예상 용량이 달라진 해시로 갱신
# - 화질 기준값과 예상 출력 비트레이트 짝 설명 문단이 들어간 렌더링 결과로 갱신
# - 기준 영상이 기준 영상 구역의 해상도와 FPS를 따른다는 설명 문단으로 갱신
# - 목표 비트레이트가 판정에 쓰이는 곳을 설명하는 하위 절이 들어간 렌더링 결과로 갱신
# - 기준 영상 구역을 따로 둔 이유와 세 값이 한 묶음으로 움직인다는 하위 절로 갱신
# - 해상도와 FPS별 최적 비트레이트 예 표가 들어간 렌더링 결과로 갱신
# - 화질 기준값 범위와 체감, 실측 범위 주의가 들어간 렌더링 결과로 갱신
# - 새 하위 절을 수식과 계산 예시 뒤로 옮긴 순서의 렌더링 결과로 갱신
# - 해상도 규격 상한 문구에서 규격 목록 나열을 덜어 낸 렌더링 결과로 갱신
# - 세 값의 방향 문구에서 판정 강약 표현을 덜어 낸 렌더링 결과로 갱신
# - 보호 값 절대 상한 40을 밝히는 6절 문장으로 갱신
# - 예상 출력 비트레이트를 10kbps 단위로 표기한 렌더링 결과로 갱신
# - 설정 구역 이름을 기준 영상으로 다듬은 문구에 맞춰 렌더링 결과로 갱신
# - 1절에 세 숫자 체계 단위 표와 목표 비트레이트가 판정용 잣대라는 짧은 짝 문단을 넣은 결과로 갱신
# - 기준 영상 구역이 접힌 채 시작한다는 문구로 갱신
# - 인코딩 예상 시간 카드 개편(동시 인코딩 및 품질 측정 시간 반영) 문구로 갱신
# - 예 표가 H.264 기준 목표 비트레이트를 쓴다고 밝힌 문구로 갱신
# - 개요와 절 문구에서 내부 결정 번호를 덜어 낸 렌더링 결과로 갱신
# - 6절 활성 화면 항목을 다른 항목처럼 간결한 명사구로 줄인 문구로 갱신
DARK_HTML_SHA256 = "b3a20eea3acbfc13d36a4d261152eee72e8db6f0ce86a31b81e6e6e7b1147df4"
LIGHT_HTML_SHA256 = "cedd689e8bfa36bcfebf219cecb3d94faa85c8c6350a5b2bed891cf19aab506a"


class TestHelpConceptsPage(unittest.TestCase):
    """판정 원리 탭의 절 앵커, 화질 분석 원리, 내부 기준값 표 검증"""

    def _html(self, cfg: ClassifierConfig | None = None) -> str:
        return build_concepts_html(
            LIGHT_PALETTE, cfg or ClassifierConfig(), DEFAULT_SHORTCUTS
        )

    def test_rendered_html_sha256_is_frozen(self) -> None:
        """절 분리 전후로 렌더링 결과가 한 글자도 바뀌지 않았는지 다크, 라이트 해시로 검증"""
        for palette, expected in (
            (DARK_PALETTE, DARK_HTML_SHA256),
            (LIGHT_PALETTE, LIGHT_HTML_SHA256),
        ):
            with self.subTest(palette=expected):
                rendered = build_concepts_html(palette, ClassifierConfig())
                self.assertEqual(
                    hashlib.sha256(rendered.encode("utf-8")).hexdigest(), expected
                )

    def test_rendered_html_has_no_internal_plan_numbers(self) -> None:
        """렌더링한 판정 원리 본문에 내부 결정 번호가 남지 않았는지 검증"""
        pattern = re.compile(r"결정\s*\d|\((?:5[a-d]|6[a-b])\)")
        for index, palette in enumerate((DARK_PALETTE, LIGHT_PALETTE)):
            html = build_concepts_html(palette, ClassifierConfig())
            with self.subTest(palette=index):
                self.assertIsNone(pattern.search(html))

    def test_section_anchors_exist_for_linked_cards(self) -> None:
        """설정 화면 카드의 물음표가 가리키는 앵커가 본문에 모두 있는지 검증"""
        html = self._html()
        for anchor in (
            "optimal-bitrate",
            "ratio",
            "size",
            "savings",
            "time",
            "order",
            "downscale",
            "frame-analysis",
            "internal-thresholds",
        ):
            with self.subTest(anchor=anchor):
                self.assertIn(f'<a name="{anchor}"></a>', html)

    def test_frame_analysis_section_uses_current_setting_values(self) -> None:
        """화질 분석 절이 현재 축소 후보 기준과 자동 적용 설정을 반영하는지 검증"""
        cfg = ClassifierConfig(
            encode=EncodeConfig(
                roundtrip_vmaf_threshold=97.5,
                roundtrip_ssim_threshold=0.994,
                active_area_no_bars_ratio=0.85,
                auto_apply_frame_target=False,
            )
        )
        html = self._html(cfg)
        self.assertIn("97.5점", html)
        self.assertIn("0.994", html)
        self.assertIn("85%", html)
        self.assertIn("화질 분석 축소 후보 자동 적용: 사용 안 함", html)

    def test_internal_thresholds_table_reads_core_constants(self) -> None:
        """내부 기준값 표가 코어 상수를 그대로 표시하는지 검증"""
        html = self._html()
        self.assertIn(f"평균 휘도 {BLACK_LUMA_THRESHOLD} 미만", html)
        self.assertIn(f"{BLACK_FRAME_PIXEL_RATIO:.0%}", html)
        self.assertIn(f"{EDGE_SNAP_RATIO:.0%} 또는 {EDGE_SNAP_MIN_PX}px", html)
        self.assertIn(f"장변 {VR_MIN_LONG_SIDE}px 이상", html)
        self.assertIn(f">{VMAF_SUBSAMPLE}<", html)
        self.assertIn(f"{DURATION_TOLERANCE_MIN_SEC:g}초", html)
        self.assertIn(f"{DURATION_TOLERANCE_RATIO:.1%}", html)
        self.assertIn("+2 FPS", html)

    def test_internal_thresholds_table_lists_encoder_slopes(self) -> None:
        """인코더별 기울기와 크기 보정 표가 코어 정의를 반영하는지 검증"""
        html = self._html()
        self.assertIn("hevc_nvenc", html)
        self.assertIn("크기 보정", html)
        self.assertIn("화질 기준값 비트레이트 기울기", html)

    def test_outline_counts_nine_steps(self) -> None:
        """개요가 본문 아홉 절과 1~9 번호를 그대로 안내하는지 검증"""
        html = self._html()
        self.assertIn("아홉 단계", html)
        self.assertNotIn("여덟 단계", html)
        for title in (
            "최적 비트레이트",
            "BR 비율",
            "예상 용량과 절약",
            "절약 선별",
            "예상 시간",
            "판정 순서",
            "최대 해상도 축소 인코딩 판정",
            "화질 분석과 화면 여백 감지 원리",
            "내부 고정 기준값 안내",
        ):
            with self.subTest(title=title):
                self.assertIn(f"<li><b>{title}</b>", html)
        for heading in (
            "7. 최대 해상도 축소 인코딩 판정",
            "8. 화질 분석과 화면 여백 감지 원리",
            "9. 내부 고정 기준값 안내",
        ):
            with self.subTest(heading=heading):
                self.assertIn(heading, html)

    def test_concepts_docstring_matches_nine_sections(self) -> None:
        """판정 원리 문서 문자열이 아홉 단계 구성을 설명하는지 검증"""
        self.assertIn("아홉 단계", build_concepts_html.__doc__ or "")

    def test_vr_protection_uses_the_long_side(self) -> None:
        """VR 자동 보호 기준이 단변이 아니라 장변 기준으로 표기되는지 검증"""
        html = self._html()
        self.assertIn(f"장변 {VR_MIN_LONG_SIDE}px 이상", html)
        self.assertNotIn(f"단변 {VR_MIN_LONG_SIDE}px", html)

    def test_ratio_and_order_sections_follow_current_settings(self) -> None:
        """판별 여유와 코덱 전환 최소 배수가 고정 상수 대신 현재 설정값으로 표시되는지 검증"""
        cfg = ClassifierConfig(
            thresholds=ThresholdsConfig(
                same_or_better_codec_over_margin=0.42,
                ten_bit_sdr_over_margin=0.37,
                codec_upgrade_min_gain_ratio=2.75,
            )
        )
        html = self._html(cfg)
        self.assertIn("+0.42", html)
        self.assertIn("+0.37", html)
        self.assertIn("<code>2.75배</code>", html)
        self.assertIn("≥ 2.75</code>", html)
        for constant in (
            f"+{SAME_OR_BETTER_CODEC_OVER_MARGIN:.2f}",
            f"+{TEN_BIT_SDR_OVER_MARGIN:.2f}",
            f"{CODEC_UPGRADE_MIN_GAIN_RATIO:.2f}배</code>",
            f"≥ {CODEC_UPGRADE_MIN_GAIN_RATIO:.2f}</code>",
        ):
            with self.subTest(constant=constant):
                self.assertNotIn(constant, html)

    def test_order_section_shows_the_continuous_protect_limit(self) -> None:
        """6절 보호 품질값 상한이 고정 보호값이 아니라 연속 규칙 상한(기본 28.0)인지 검증"""
        cfg = ClassifierConfig()
        html = self._html(cfg)
        limit = format_cq_value(cfg.encode.baseline_cq + PROTECT_CQ_DELTA_MAX)
        self.assertEqual(limit, "28.0")
        self.assertIn(f"상한은 {limit}입니다", html)
        self.assertIn(f"상한은 품질 {limit}입니다", html)
        self.assertNotIn(
            format_cq_value(protect_cq_value(cfg.encode.baseline_cq)),
            html,
        )

    def test_early_confirm_shows_both_ssim_offsets(self) -> None:
        """조기 확정 여유폭이 SSIM 통과, 탈락 오프셋을 모두 보여 주는지 검증"""
        html = self._html()
        self.assertIn(
            f"SSIM +{SSIM_CONFIRMED_PASS_OFFSET:.3f} / -{SSIM_CONFIRMED_FAIL_OFFSET:.3f}", html
        )
        self.assertIn(f"VMAF +{VMAF_CONFIRMED_OFFSET:.1f} / -{VMAF_CONFIRMED_OFFSET:.1f}", html)

    def test_maxrate_text_matches_applied_scope(self) -> None:
        """최대 비트레이트 적용 범위와 레벨 상한 한정 표기가 코드와 같은지 검증"""
        cfg = ClassifierConfig()
        html = self._html(cfg)
        self.assertIn("크기를 줄이지 않는 일반 인코딩은 명시 최대 비트레이트 없이 인코딩합니다", html)
        self.assertIn("최대 비트레이트가 있으면 영상 스트림 용량 = min", html)
        # - 레벨 상한은 NVENC 계열에만 있으므로 다른 인코더는 상한 없음으로 계산됨
        codec = cfg.encode.encode_codec
        self.assertIsNotNone(resolve_level_cap_kbps(codec, 3840, 2160, 60.0))
        self.assertIsNone(resolve_level_cap_kbps("libx265", 3840, 2160, 60.0))
        self.assertIn("NVENC 계열 인코더 레벨 상한", html)
        self.assertIn("NVENC 계열의 레벨 상한만 적용", html)

    def test_estimated_size_example_includes_the_maxrate_cap_term(self) -> None:
        """3절 예시가 상한 항을 포함해 항 최솟값으로 닫히고 평가 값과 같은지 검증"""
        cfg = ClassifierConfig()
        cfg.encode.max_resolution_tier = "1080p"
        html = self._html(cfg)
        video = example_video(cfg)
        evaluation = VideoEvaluator.evaluate_video(video, cfg)
        self.assertTrue(evaluation.is_downscaled)
        self.assertIn("위 4개 항 중 가장 작은 값", html)
        self.assertIn(f"<b>{evaluation.expected_after_mb:,.1f} MB</b>", html)
        self.assertNotIn("위 3개 항 중 가장 작은 값", html)

    def test_estimated_size_example_names_duration_and_fps(self) -> None:
        """3절 예시 첫 줄이 수준 상한의 길이와 증가율의 fps를 같은 입력으로 밝히는지 검증"""
        cfg = ClassifierConfig()
        video = example_video(cfg)
        html = self._html(cfg)
        self.assertIn(
            f"MB 영상({video.duration / 60.0:g}분, {video.fps:g}fps, 영상 스트림", html
        )

    def test_estimated_size_example_shows_computed_bitrate_factor(self) -> None:
        """factor_br 식 뒤에 세 항의 최솟값이 실제 계산값으로 붙는지 검증"""
        cfg = ClassifierConfig()
        video = example_video(cfg)
        evaluation = VideoEvaluator.evaluate_video(video, cfg)
        codec = cfg.encode.encode_codec
        codec_weight_ratio = cfg.get_codec_weight(
            get_encode_codec_family(codec)
        ) / cfg.get_codec_weight(video.codec)
        size_factor = encoder_size_factor(codec)
        ratio = evaluation.target_bitrate_ratio
        factor = calc_stream_bitrate_factor(
            ratio, codec_weight_ratio=codec_weight_ratio, encoder=codec
        )
        self.assertLess(factor, size_factor)
        html = self._html(cfg)
        self.assertIn(
            "C<sub>출력</sub>/C<sub>원본</sub> × E) "
            f"= <b>{factor:.4f}</b><br/>",
            html,
        )

    def test_estimated_size_example_shows_cap_stream_mb(self) -> None:
        """레벨 상한 항이 상한 비트레이트와 길이로 계산한 MB를 함께 보여 주는지 검증"""
        cfg = ClassifierConfig()
        video = example_video(cfg)
        html = self._html(cfg)
        cap_kbps = resolve_level_cap_kbps(
            cfg.encode.encode_codec, video.width, video.height, video.fps
        )
        assert cap_kbps is not None
        cap_stream_mb = (
            cap_kbps * BITS_PER_KBIT * video.duration / BITS_PER_BYTE / BYTES_PER_MB
        )
        self.assertIn(
            f"{cap_kbps:,} kbps × {video.duration / 60.0:g}분 = {cap_stream_mb:,.1f} MB)",
            html,
        )

    def test_static_screen_weight_text_includes_the_else_branch(self) -> None:
        """정적 화면 가중치 수식이 기준 미만이 아닐 때의 값 1을 함께 표기하는지 검증"""
        html = self._html()
        self.assertIn(
            f"W<sub>정적</sub> = {STATIC_SCREEN_RATIO_THRESHOLD:.2f} / "
            f"max(r<sub>원본</sub>, {STATIC_SCREEN_RATIO_FLOOR:.2f}) "
            f"(r<sub>원본</sub> &lt; {STATIC_SCREEN_RATIO_THRESHOLD:.2f}일 때, 아니면 1)",
            html,
        )

    def test_estimated_size_example_cap_term_arithmetic_adds_up(self) -> None:
        """상한 항의 인용 식이 실제 상한 전 영상 스트림으로 계산한 값과 일치하는지 검증"""
        cfg = ClassifierConfig()
        cfg.encode.max_resolution_tier = "1080p"
        video = example_video(cfg)
        evaluation = VideoEvaluator.evaluate_video(video, cfg)
        html = self._html(cfg)
        self.assertTrue(evaluation.is_downscaled)
        tier = evaluation.target_tier
        assert tier is not None
        other_mb = video.vid_size_MB - estimate_video_stream_mb(video)
        source_ratio = video.vid_kbps / calc_optimal_pair(
            replace(
                video,
                width=evaluation.target_width,
                height=evaluation.target_height,
            ),
            cfg,
        )[0]
        stream_after_mb = (
            estimate_after_size_mb(
                video,
                evaluation.target_bitrate_ratio,
                cfg.thresholds.keyframe_1s_increase_rate,
                cap_at_original=True,
                source_ratio=source_ratio,
                codec_weight_ratio=cfg.get_codec_weight("hevc")
                / cfg.get_codec_weight(video.codec),
                base_fps=cfg.bitrate_model.base_fps,
                output_delta_cq=(evaluation.output_cq or cfg.encode.baseline_cq)
                - cfg.encode.baseline_cq,
                encoder=cfg.encode.encode_codec,
            )
            - other_mb
        )
        cap_kbps = general_maxrate_kbps(
            corrected_target_kbps(
                evaluation.target_optimal_kbps, cfg.encode.encode_codec
            ),
            tier.max_bitrate_kbps,
        )
        cap_stream_mb = (
            cap_kbps * BITS_PER_KBIT * video.duration / BITS_PER_BYTE / BYTES_PER_MB
        )
        # - 인용 식과 표시 수치를 그대로 맞대어 상한 항이 실제 산술과 어긋나지 않는지 확인
        self.assertLess(cap_stream_mb, stream_after_mb)
        self.assertIn(f"min(상한 전 영상 스트림 {stream_after_mb:,.1f}, ", html)
        self.assertIn(
            f"= {other_mb + min(stream_after_mb, cap_stream_mb):,.1f} MB<br/>",
            html,
        )

    def test_passed_decision_example_separates_encoding_minimum(self) -> None:
        """원본 보존 판정이면 인코딩 최솟값과 판정 예상 용량을 원본 용량으로 구분하는지 검증"""
        cfg = ClassifierConfig()
        cfg.thresholds.keyframe_interval_sec = 20.0
        cfg.savings.min_saved_mb = 99999.0
        video = example_video(cfg)
        evaluation = VideoEvaluator.evaluate_video(video, cfg)
        self.assertFalse(evaluation.smart_action.is_encode)
        html = self._html(cfg)
        self.assertIn(f"판정 예상 용량 = <b>{video.vid_size_MB:,.1f} MB</b>", html)
        self.assertIn("(원본 보존 판정, 인코딩 예상은 참고값)", html)
        self.assertIn("절약 ΔS = <b>0.0 MB</b>", html)

    def test_cap_term_names_the_level_cap_without_explicit_maxrate(self) -> None:
        """명시 최대 비트레이트 없이 레벨 상한만 적용되면 상한 항 이름이 레벨 상한인지 검증"""
        cfg = ClassifierConfig()
        video = example_video(cfg)
        evaluation = VideoEvaluator.evaluate_video(video, cfg)
        self.assertIsNone(evaluation.target_tier)
        self.assertIsNotNone(
            resolve_level_cap_kbps(
                cfg.encode.encode_codec, video.width, video.height, video.fps
            )
        )
        html = self._html(cfg)
        self.assertIn("레벨 상한 = 60.0 + min(상한 전 영상 스트림", html)
        self.assertNotIn("최대 비트레이트 상한 = 60.0 + min(", html)

    def test_downscale_section_uses_the_headroom_constant(self) -> None:
        """해상도 되돌림 문구가 여유 배수를 상수에서 읽는지 검증"""
        html = self._html()
        self.assertIn(f"{MAXRATE_HEADROOM_MULTIPLIER:.1f}배 올림 중 작은 값", html)
        self.assertIn(
            f"(규격 상한이 없으면 {MAXRATE_HEADROOM_MULTIPLIER:.1f}배 올림 값)", html
        )
        # - 상수 값을 바꿨을 때 문구도 함께 바뀌어야 하드코딩이 아님을 확인
        with patch.object(help_concepts_rules, "MAXRATE_HEADROOM_MULTIPLIER", 1.7):
            patched = self._html()
        self.assertIn("1.7배 올림 중 작은 값", patched)
        self.assertIn("(규격 상한이 없으면 1.7배 올림 값)", patched)
        self.assertNotIn("1.5배 올림 중 작은 값", patched)

    def test_precise_tune_band_text_matches_should_precise_tune(self) -> None:
        """문서의 정밀 결정 비율 구간이 should_precise_tune 실제 경계와 일치하는지 검증"""
        cfg = ClassifierConfig()
        html = self._html(cfg)
        over = cfg.thresholds.over_bitrate_ratio
        low = cfg.thresholds.low_bitrate_ratio
        limit = PRECISE_TUNE_BOUNDARY_MARGIN + PRECISE_TUNE_COMPARE_TOLERANCE
        self.assertIn("원본 코덱 기준 비트레이트 비율", html)
        self.assertIn(f"과화질 {over:.2f}배, 저화질 {low:.2f}배", html)
        self.assertIn(f"(과화질은 {over + limit:.2f}배, ", html)
        self.assertIn(f"저화질은 {low - limit:.2f}배)", html)
        self.assertIn("유효 상한(동급 코덱, 10비트 여유를 더한 값)과는 별개", html)
        for ratio, action, expected in (
            (over + PRECISE_TUNE_BOUNDARY_MARGIN * 2.0, SmartAction.ENCODE_OVER, True),
            (over + 0.48, SmartAction.ENCODE_OVER, True),
            (over + limit, SmartAction.ENCODE_CODEC_UPGRADE, True),
            (over + PRECISE_TUNE_BOUNDARY_MARGIN * 2.0, SmartAction.ENCODE_CODEC_UPGRADE, False),
            (over + 0.48, SmartAction.ENCODE_CODEC_UPGRADE, False),
            (low - limit, SmartAction.ENCODE_CODEC_UPGRADE, True),
        ):
            ev = make_eval(smart_action=action, bitrate_ratio=ratio)
            with self.subTest(ratio=ratio, action=action):
                self.assertEqual(
                    should_precise_tune(ev, PRECISE_QUALITY_MODE_SELECTIVE, cfg), expected
                )

    def test_downscale_comparison_uses_the_distinct_term(self) -> None:
        """정밀 결정 뒤 해상도 비교가 전후 비교 창의 축소 비교와 구분되는지 검증"""
        html = self._html()
        self.assertIn("원본/축소 해상도 비교", html)
        self.assertNotIn("아직 판정에 연결하지 않았습니다", html)
        self.assertNotIn("비교하는 축소 비교를", html)

    def test_max_resolution_basis_example_matches_the_calculation(self) -> None:
        """최대 해상도 기준 설명의 2560x1080 예시 크기가 계산 함수 결과와 같은지 검증"""
        tier = RESOLUTION_TIER_BY_KEY["1080p"]
        html = self._html()
        self.assertIn("화면 여백을 잘라낸 뒤 실제로 보이는 그림", html)
        for basis in VALID_MAX_RESOLUTION_BASES:
            width, height = max_resolution_dimensions(2560, 1080, tier, basis)
            with self.subTest(basis=basis):
                self.assertIn(f"{width}x{height}", html)

    def test_max_resolution_basis_example_follows_the_shared_constants(self) -> None:
        """예시가 같은 계산 함수를 쓰므로 계산 결과를 바꾸면 문구도 바뀌는지 검증"""
        with patch.object(help_concepts_rules, "max_resolution_dimensions", return_value=(1111, 2222)):
            html = self._html()
        self.assertIn("1111x2222", html)
        self.assertNotIn("2216x932", html)

    def test_optimal_bitrate_section_explains_the_output_bitrate_pair(self) -> None:
        """1절이 화질 기준값과 예상 출력 비트레이트의 양방향 환산과 인코더 보정을 설명하는지 검증"""
        cfg = ClassifierConfig()
        codec = cfg.encode.encode_codec
        base_target = cfg.bitrate_model.base_target_kbps
        html = self._html(cfg)
        expected_kbps = round_display_kbps(
            expected_output_kbps_for_quality(cfg.encode.baseline_cq, codec, base_target)
        )
        self.assertIn("같은 설정을 두 단위로 보여 주는 짝", html)
        self.assertIn("<b>기준 영상</b>", html)
        self.assertIn("판정용 잣대입니다", html)
        self.assertIn("인코딩 명령에도 들어가지 않습니다", html)
        self.assertIn(
            "그 구역의 해상도와 FPS(1280x720, 30fps)를 지닌 기준 영상이 그 화질", html
        )
        self.assertIn(f"<b>{base_target:,} kbps</b>", html)
        self.assertIn(f"<b>{expected_kbps:,} kbps</b>", html)
        outputs = {
            name: expected_output_kbps_for_quality(
                cfg.encode.baseline_cq, name, base_target
            )
            for name in ENCODER_SIZE_FACTORS
        }
        self.assertIn(
            f"(인코더별 약 {round(min(outputs.values())):,} ~ "
            f"{round(max(outputs.values())):,} kbps)",
            html,
        )
        restated = format_cq_value(
            quality_for_expected_output_kbps(expected_kbps, codec, base_target)
        )
        self.assertIn(f"되돌리면 {restated}입니다", html)
        # - 화질 기준값을 바꾸면 함께 움직여야 하므로 고정 숫자가 아님을 확인
        cfg.encode.baseline_cq = 26.0
        other = self._html(cfg)
        other_kbps = round_display_kbps(
            expected_output_kbps_for_quality(
                cfg.encode.baseline_cq, codec, cfg.bitrate_model.base_target_kbps
            )
        )
        self.assertIn(f"<b>{other_kbps:,} kbps</b>", other)
        self.assertNotIn(f"<b>{expected_kbps:,} kbps</b>", other)

    def test_unit_table_lists_the_three_number_systems(self) -> None:
        """1절 단위 표가 세 숫자 체계와 현재 값을 코어 함수로 채우는지 검증"""
        cfg = ClassifierConfig()
        baseline = cfg.encode.baseline_cq
        codec = cfg.encode.encode_codec
        base_target = cfg.bitrate_model.base_target_kbps
        html = self._html(cfg)
        self.assertIn("이름", html)
        self.assertIn("지금 값", html)
        self.assertIn("무엇의 단위인가", html)
        self.assertIn("누가 정하나", html)
        self.assertIn("숫자의 단위가 세 가지입니다", html)
        self.assertIn("<b>품질 척도</b> 화질 기준값", html)
        self.assertIn("<b>H.264 환산</b> 목표 비트레이트", html)
        self.assertIn("<b>인코더 출력</b> 예상 출력 비트레이트", html)
        self.assertIn("사용자", html)
        self.assertIn("앱 기본값(기준 영상)", html)
        self.assertIn("계산 결과(입력하면 화질 기준값으로 환산)", html)
        target = round_display_kbps(
            reference_video_optimal_kbps(
                base_target,
                baseline,
                reference_codec_weight(cfg.codec_weights, cfg.bitrate_model.base_codec),
                encoder=codec,
            )
        )
        expected = round_display_kbps(
            expected_output_kbps_for_quality(baseline, codec, base_target)
        )
        self.assertIn(f"<b>{format_cq_value(baseline)}</b>", html)
        self.assertIn(f"<b>{target:,} kbps</b>", html)
        self.assertIn(f"<b>{expected:,} kbps</b>", html)
        self.assertIn(
            f"기준 영상이 이 화질(화질 기준값 {format_cq_value(baseline)})을 내기에 충분하다고 보는 양입니다",
            html,
        )
        self.assertIn(
            "인코더는 화질 눈금(화질 기준값)으로 인코딩하고, 나오는 kbps는 결과입니다. "
            "kbps로 정해지는 것은 아닙니다.",
            html,
        )

    def test_unit_table_follows_the_reference_codec_and_values(self) -> None:
        """기준 코덱과 화질 기준값을 바꾸면 단위 표의 칩 이름과 값이 함께 바뀌는지 검증"""
        cfg = ClassifierConfig()
        cfg.bitrate_model.base_codec = "av1"
        html = self._html(cfg)
        self.assertIn("<b>AV1 환산</b> 목표 비트레이트", html)
        self.assertNotIn("<b>H.264 환산</b> 목표 비트레이트", html)
        target = round_display_kbps(
            reference_video_optimal_kbps(
                cfg.bitrate_model.base_target_kbps,
                cfg.encode.baseline_cq,
                reference_codec_weight(cfg.codec_weights, "av1"),
                encoder=cfg.encode.encode_codec,
            )
        )
        self.assertIn(f"<b>{target:,} kbps</b>", html)

    def test_no_retired_terms_in_concepts_html(self) -> None:
        """판정 원리 본문에 레지스트리 폐기어와 금지 문자가 남지 않았는지 검증"""
        text = strip_html_tags(self._html())
        registry = load_retired_terms()
        offenders = [
            hit.describe("판정 원리")
            for hit in find_term_hits(
                text, registry.terms_for(SCOPE_HELP_HTML), registry.allow_contexts
            )
        ]
        offenders.extend(
            f"판정 원리 '{entry.label}' ({entry.codepoint})"
            for entry in find_forbidden_chars(text, registry.forbidden_chars)
        )
        self.assertEqual(offenders, [], "판정 원리 본문에 폐기어 또는 금지 문자 재유입")


class TestBitrateBasisHelp(unittest.TestCase):
    """목표 비트레이트, 기준 영상, 최적 비트레이트 예, 화질 기준값 범위 도움말 검증"""

    def _html(self, cfg: ClassifierConfig | None = None) -> str:
        return build_concepts_html(LIGHT_PALETTE, cfg or ClassifierConfig())

    def test_basis_usage_section_renders_current_values(self) -> None:
        """목표 비트레이트 용도 절이 현재 설정값과 코어 상수로 채워지는지 검증"""
        cfg = ClassifierConfig()
        html = self._html(cfg)
        self.assertIn("<h4>목표 비트레이트는 어디에 쓰이나</h4>", html)
        self.assertIn("인코더에 전달되지 않습니다", html)
        self.assertIn(f"목표 비트레이트({base_target_display_kbps(cfg):,} kbps)", html)
        self.assertIn(f"저화질은 이 비율이 {cfg.thresholds.low_bitrate_ratio:.2f}배 미만", html)
        self.assertIn(
            f"최대 {format_cq_value(PROTECT_CQ_DELTA_MAX)}만큼만 올리며, "
            f"상한은 {format_cq_value(protect_cq_upper_bound(cfg.encode.baseline_cq))}",
            html,
        )
        self.assertIn(
            f"보정 목표 비트레이트의 {MAXRATE_HEADROOM_MULTIPLIER:.1f}배를 "
            f"{MAXRATE_ROUND_KBPS}k 단위로 올린 값",
            html,
        )
        self.assertIn("해상도 규격 상한은 고정값", html)

    def test_basis_usage_follows_the_settings_screen_values(self) -> None:
        """기준 코덱 환산 목표 비트레이트와 36 화질 기준값의 보호 상한을 보여 주는지 검증"""
        cfg = ClassifierConfig()
        cfg.bitrate_model.base_codec = "hevc_vp9"
        cfg.encode.baseline_cq = 36.0
        html = self._html(cfg)
        self.assertIn(f"목표 비트레이트({base_target_display_kbps(cfg):,} kbps)", html)
        self.assertIn(
            f"상한은 {format_cq_value(protect_cq_upper_bound(cfg.encode.baseline_cq))}입니다",
            html,
        )
        self.assertIn("상한은 40.0입니다", html)

    def test_advanced_basis_section_explains_the_set(self) -> None:
        """기준 영상 절이 분리 이유와 세 값의 방향, 현재 기준 영상을 보여 주는지 검증"""
        cfg = ClassifierConfig()
        html = self._html(cfg)
        self.assertIn("<h4>왜 기준 영상을 따로 두었나</h4>", html)
        self.assertIn("출력 화질은 화질 기준값 하나로 정해집니다", html)
        self.assertIn("이 구역은 접힌 채 시작하고", html)
        self.assertIn("목표 비트레이트를 올리면 모든 영상의 최적 비트레이트가 함께 올라가", html)
        self.assertIn("해상도나 FPS만 올리면 같은 영상의 최적 비트레이트가 오히려 낮아집니다", html)
        self.assertIn("지금 기준은 1280x720, 30fps이며", html)
        # - 기준 영상 구역의 해상도와 FPS를 바꾸면 기준 영상 표기와 계산이 함께 따라가는지 확인
        cfg.bitrate_model.base_width = 1920
        cfg.bitrate_model.base_height = 1080
        cfg.bitrate_model.base_fps = 60.0
        resized = self._html(cfg)
        self.assertIn("지금 기준은 1920x1080, 60fps이며", resized)
        self.assertNotIn("지금 기준은 1280x720, 30fps이며", resized)

    def test_bitrate_example_table_matches_calc_optimal_bitrate(self) -> None:
        """최적 비트레이트 예 표의 다섯 행이 calc_optimal_bitrate 결과와 같은지 검증"""
        cfg = ClassifierConfig()
        html = self._html(cfg)
        self.assertIn("<h4>해상도와 FPS별 최적 비트레이트 예</h4>", html)
        for key, fps in (
            ("720p", 30.0),
            ("1080p", 30.0),
            ("1080p", 60.0),
            ("2160p", 30.0),
            ("2160p", 60.0),
        ):
            tier = RESOLUTION_TIER_BY_KEY[key]
            width, height = tier.box(Orientation.LANDSCAPE)
            optimal = calc_optimal_bitrate(
                width,
                height,
                cfg.bitrate_model,
                cfg.codec_weights,
                fps,
                "h264",
                cfg.encode.baseline_cq,
            )
            with self.subTest(key=key, fps=fps):
                self.assertIn(f"<b>{optimal:,} kbps</b>", html)
                self.assertIn(f"{tier.display}, {fps:g}fps", html)

    def test_bitrate_example_table_follows_the_settings(self) -> None:
        """목표 비트레이트와 화질 기준값을 바꾸면 예 표 숫자도 바뀌는지 검증"""
        cfg = ClassifierConfig()
        before_row = self._example_row(cfg)
        cfg.bitrate_model.base_target_kbps = 2000
        cfg.encode.baseline_cq = 26.0
        after = self._html(cfg)
        self.assertIn(self._example_row(cfg), after)
        self.assertNotIn(before_row, after)
        self.assertIn("현재 H.264 기준 목표 비트레이트(2,000 kbps)", after)
        self.assertIn("화질 기준값(26.0)", after)

    def _example_row(self, cfg: ClassifierConfig) -> str:
        """720p 30fps 행의 최적 비트레이트 표기 반환"""
        optimal = calc_optimal_bitrate(
            1280,
            720,
            cfg.bitrate_model,
            cfg.codec_weights,
            30.0,
            "h264",
            cfg.encode.baseline_cq,
        )
        return f"<b>{optimal:,} kbps</b>"

    def test_quality_range_section_reads_the_constants(self) -> None:
        """화질 기준값 범위 절이 코어 상수와 설정 창 범위 함수를 그대로 쓰는지 검증"""
        cfg = ClassifierConfig()
        codec = cfg.encode.encode_codec
        low, high = bitrate_range_for_encoder(codec, cfg.bitrate_model.base_target_kbps)
        html = self._html(cfg)
        self.assertIn("<h4>화질 기준값 범위와 체감</h4>", html)
        self.assertIn(
            f"화질 기준값은 {format_cq_value(BASELINE_CQ_MIN)}부터 "
            f"{format_cq_value(BASELINE_CQ_MAX)}까지",
            html,
        )
        self.assertIn(f"<b>{format_range(low, high)}</b>", html)
        self.assertIn(f"설정 행은 {QUALITY_STEP:g} 단위로 움직입니다", html)
        self.assertIn("표본 평균이며 영상마다 다릅니다", html)

    def test_quality_range_uses_the_encoder_specific_range(self) -> None:
        """목표 인코딩 방식을 바꾸면 예상 출력 비트레이트 범위와 라벨이 함께 바뀌는지 검증"""
        cfg = ClassifierConfig()
        other = ClassifierConfig()
        other.encode.encode_codec = "libx265"
        nvenc_low, nvenc_high = bitrate_range_for_encoder(
            cfg.encode.encode_codec, cfg.bitrate_model.base_target_kbps
        )
        x265_low, x265_high = bitrate_range_for_encoder(
            "libx265", other.bitrate_model.base_target_kbps
        )
        self.assertNotEqual((nvenc_low, nvenc_high), (x265_low, x265_high))
        html = self._html(other)
        self.assertIn(f"<b>{format_range(x265_low, x265_high)}</b>", html)
        self.assertNotIn(f"<b>{format_range(nvenc_low, nvenc_high)}</b>", html)
        self.assertIn(get_encode_codec_label("libx265"), html)

    def test_measured_quality_warning_uses_the_named_constants(self) -> None:
        """실측 경고가 마지막 측정값과 VMAF 상수를 그대로 쓰는지 검증"""
        html = self._html()
        self.assertIn(
            f"화질 기준값 {format_cq_value(MEASURED_BASELINE_CQ_MAX)}을 넘는 값은 실측하지 않았습니다",
            html,
        )
        self.assertIn(f"평균 VMAF는 약 {MEASURED_VMAF_AT_MAX:.0f}점", html)
        self.assertIn(f"에서는 약 {MEASURED_VMAF_AT_DEFAULT:.0f}점", html)
        self.assertIn(f"기본값 {format_cq_value(BASELINE_CQ_DEFAULT)}", html)

    def test_new_sections_avoid_fixed_720p_wording(self) -> None:
        """새 절과 예 표에 고정 720p 30fps 표기가 남지 않았는지 검증"""
        html = self._html()
        start = html.find("<h4>목표 비트레이트는 어디에 쓰이나</h4>")
        end = html.find("<h2>", start)
        self.assertNotEqual(start, -1)
        new_region = html[start:end] if end != -1 else html[start:]
        self.assertNotIn("720p 30fps", new_region)
        table_start = html.find("해상도와 FPS별 최적 비트레이트 예")
        table_end = html.find("<h4>", table_start)
        self.assertNotEqual(table_start, -1)
        table_region = html[table_start:table_end] if table_end != -1 else html[table_start:]
        self.assertNotIn("720p 30fps", table_region)


if __name__ == "__main__":
    unittest.main(verbosity=2)

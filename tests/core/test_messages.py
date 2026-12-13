"""판정 사유 머리글 툴팁이 분석 형식 변경 사유를 한 줄로 설명하는지 검증"""

import re
import unittest

from src.core.config import ClassifierConfig, EncodeConfig
from src.core.encoder_specs import get_encode_codec_family
from src.core.evaluation.quality_metrics import calc_optimal_bitrate
from src.core.messages import (
    format_action_tooltip,
    format_keyframe_tooltip,
    format_lookup_summary,
    format_over_bitrate_desc,
    format_reason_tooltip,
    format_restore_finished,
)
from src.core.quality_target import (
    BASELINE_CQ_DEFAULT,
    PROTECT_CQ_DELTA_MAX,
    format_cq_value,
    protect_cq_value,
)
from src.core.smart_action import (
    SMART_ACTION_LABELS,
    SMART_ACTION_REASONS,
    DownscaleReason,
    SmartAction,
)


class RestoreFinishedTextTests(unittest.TestCase):
    """이전 분석 결과 복원 한 번이 영상별 줄 대신 남기는 요약 문장을 검증"""

    def test_summary_reports_count_and_seconds_without_encode_targets(self) -> None:
        """판정까지만 끝난 복원은 건수와 소요 시간만 남기는지 검증"""
        self.assertEqual(
            format_restore_finished(5000, 1.25),
            "이전 분석 결과 복원: 5,000개 영상 (소요 1.2초)",
        )

    def test_summary_adds_encode_target_count_when_judged(self) -> None:
        """판정까지 끝나 인코딩 대상 수를 알면 그 수를 앞에 덧붙이는지 검증"""
        self.assertEqual(
            format_restore_finished(12, 3.0, 0),
            "이전 분석 결과 복원: 12개 영상 (인코딩 대상 0개, 소요 3.0초)",
        )
        self.assertEqual(
            format_restore_finished(12, 3.0, 1500),
            "이전 분석 결과 복원: 12개 영상 (인코딩 대상 1,500개, 소요 3.0초)",
        )


class LookupSummaryTextTests(unittest.TestCase):
    """분석 캐시 조회 단계별 재사용 건수 로그 문장을 검증"""

    def test_summary_lists_three_tiers_with_thousands_separators(self) -> None:
        """단계별 건수가 순서대로 천 단위 구분과 함께 나오는지 검증"""
        self.assertEqual(
            format_lookup_summary(location=1200, name=30, fingerprint=4),
            "캐시 조회: 위치 1,200, 이름 키 30, 지문 4",
        )

    def test_summary_shows_zero_counts(self) -> None:
        """캐시에서 얻지 못한 단계도 0으로 남기는지 검증"""
        self.assertEqual(
            format_lookup_summary(location=0, name=0, fingerprint=0),
            "캐시 조회: 위치 0, 이름 키 0, 지문 0",
        )


class ReasonTooltipTests(unittest.TestCase):
    """판정 사유 머리글 툴팁의 줄 구성을 검증"""

    def test_legacy_format_reason_has_a_one_line_description(self) -> None:
        """분석 형식 변경 사유가 표시 이름과 짧은 설명을 가진 한 줄로 나오는지 검증"""
        lines = format_reason_tooltip(ClassifierConfig()).split("\n")
        self.assertIn(
            f"• {SmartAction.LEGACY_FORMAT.reason_label}: "
            "분석 형식이 바뀌어 다시 분석하기 전까지 인코딩 대상에서 제외합니다.",
            lines,
        )

    def test_every_reason_filter_choice_has_a_bullet(self) -> None:
        """사유 열 필터 선택지마다 툴팁에 대응하는 설명 줄이 있는지 검증

        - 툴팁은 넉넉한 곳이므로 약어 KF를 풀네임으로 씀(docs/terminology/README.md 3절)
        """
        lines = format_reason_tooltip(ClassifierConfig()).split("\n")
        listed = {line.removeprefix("• ").split(": ", 1)[0] for line in lines[1:]}
        expected = {reason.replace("KF 초과", "키프레임 간격 초과") for reason in SMART_ACTION_REASONS}
        self.assertEqual(listed, expected)


class ActionTooltipTests(unittest.TestCase):
    """권장 처리 머리글 툴팁이 처리 방식 닫힌 집합을 빠짐없이 나열하는지 검증"""

    def test_every_action_label_the_formatter_can_produce_is_listed(self) -> None:
        """모든 판정의 권장 처리 명칭이 툴팁 줄로 나오고 조건 이름이 값처럼 섞이지 않는지 검증"""
        lines = format_action_tooltip(ClassifierConfig()).split("\n")
        bullets = [line.removeprefix("• ") for line in lines[1:]]
        listed = [bullet.split(": ", 1)[0] for bullet in bullets]
        self.assertEqual(set(listed), set(SMART_ACTION_LABELS))
        for action in SmartAction:
            with self.subTest(action=action):
                self.assertIn(action.action_label, listed)
        self.assertNotIn("저화질 프리셋 영상", listed)

    def test_downscale_description_names_every_downscale_reason(self) -> None:
        """축소 재인코딩 설명이 축소 사유 닫힌 집합의 표기를 모두 담는지 검증"""
        tip = format_action_tooltip(ClassifierConfig())
        for reason in DownscaleReason:
            with self.subTest(reason=reason):
                self.assertIn(reason.value, tip)

    def test_over_bitrate_tooltip_shows_the_continuous_upper_limit(self) -> None:
        """과화질 처리 설명이 고정 보호값이 아니라 연속 규칙 상한(기본 28.0)을 안내하는지 검증"""
        tip = format_action_tooltip(ClassifierConfig())
        self.assertIn(f"최대 {format_cq_value(BASELINE_CQ_DEFAULT + PROTECT_CQ_DELTA_MAX)}까지", tip)
        self.assertIn("28.0", tip)
        self.assertNotIn(format_cq_value(protect_cq_value(BASELINE_CQ_DEFAULT)), tip)


class OverBitrateDescTests(unittest.TestCase):
    """과화질 기준 문구가 판정과 같은 출력 인코더 기준으로 계산되는지 검증"""

    def _shown_kbps(self, cfg: ClassifierConfig) -> int:
        desc = format_over_bitrate_desc(cfg, cfg.thresholds.over_bitrate_ratio)
        match = re.search(r"> ([\d,]+) kbps", desc)
        if match is None:
            raise AssertionError(desc)
        return int(match.group(1).replace(",", ""))

    def test_over_bitrate_desc_uses_the_output_encoder_slope(self) -> None:
        """기준 품질값 26.0과 libx265 출력에서 판정과 같은 기울기의 과화질 kbps를 표시하는지 검증"""
        cfg = ClassifierConfig(encode=EncodeConfig(baseline_cq=26.0, encode_codec="libx265"))
        bm = cfg.bitrate_model
        judged_kbps = calc_optimal_bitrate(
            bm.base_width,
            bm.base_height,
            bm,
            cfg.codec_weights,
            fps=bm.base_fps,
            codec=get_encode_codec_family("libx265"),
            baseline_cq=cfg.encode.baseline_cq,
            encoder="libx265",
        )
        # 판정은 최적 비트레이트를 정수로 반올림한 뒤 배수를 곱하므로 표시값과 1 kbps 안쪽 차이만 허용
        self.assertAlmostEqual(
            self._shown_kbps(cfg), judged_kbps * cfg.thresholds.over_bitrate_ratio, delta=2.0
        )

    def test_over_bitrate_desc_differs_from_the_no_encoder_basis(self) -> None:
        """encoder를 넘기지 않은 H.264 기준값과 다른 kbps를 표시하는지 검증"""
        cfg = ClassifierConfig(encode=EncodeConfig(baseline_cq=26.0, encode_codec="libx265"))
        no_encoder_kbps = calc_optimal_bitrate(
            cfg.bitrate_model.base_width,
            cfg.bitrate_model.base_height,
            cfg.bitrate_model,
            cfg.codec_weights,
            fps=cfg.bitrate_model.base_fps,
            codec=get_encode_codec_family("libx265"),
            baseline_cq=cfg.encode.baseline_cq,
        )
        self.assertNotAlmostEqual(
            self._shown_kbps(cfg), no_encoder_kbps * cfg.thresholds.over_bitrate_ratio, delta=1.0
        )


class KeyframeTooltipTests(unittest.TestCase):
    """키프레임 간격 머리글 툴팁이 남은 경고 아이콘을 가리키는지 검증"""

    def test_tooltip_refers_to_the_warning_icon_not_a_glyph(self) -> None:
        """표 셀 문자열의 경고 기호가 사라졌으므로 툴팁은 아이콘을 안내함을 검증"""
        tip = format_keyframe_tooltip(ClassifierConfig().thresholds)
        self.assertIn("경고 아이콘", tip)
        self.assertNotIn("⚠", tip)
        self.assertIn("2.2초", tip)


if __name__ == "__main__":
    unittest.main(verbosity=2)

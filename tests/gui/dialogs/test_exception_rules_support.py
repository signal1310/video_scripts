"""예외 규칙 팝오버 보조 모듈(규칙 상태, 되돌리기 기록, 매칭 수) 단위 테스트"""

import unittest

from src.core.models import VideoProps
from src.gui.dialogs.exception_rules_support import (
    MODE_EXPRESSION,
    MODE_KEYWORD,
    RULE_HISTORY_LIMIT,
    MatchCounter,
    RuleEntry,
    RuleHistory,
    is_condition_expression,
    normalize_tokens,
    with_enabled,
)


def make_video(filename: str, duration: float, codec: str = "h264") -> VideoProps:
    """매칭 수 계산에 쓰는 최소 속성 영상"""
    return VideoProps(
        filename=filename,
        width=1920,
        height=1080,
        rotate_type=0,
        fps=30.0,
        vid_kbps=5000,
        aud_kbps=128,
        vid_size_MB=50.0,
        duration=duration,
        codec=codec,
        keyframe_interval=1.0,
    )


class TestRuleEntry(unittest.TestCase):
    """규칙 한 줄의 모드 판정과 켜짐 상태 변경 검증"""

    def test_condition_expression_detection(self) -> None:
        self.assertTrue(is_condition_expression("v.duration < 10"))
        self.assertTrue(is_condition_expression("v['duration'] < 10"))
        self.assertTrue(is_condition_expression("lambda x: x.fps > 60"))
        self.assertFalse(is_condition_expression("sample"))
        self.assertFalse(is_condition_expression("dev.mp4"))

    def test_mode_label_follows_token_kind(self) -> None:
        expr = RuleEntry("v.duration < 10")
        word = RuleEntry("sample")
        self.assertEqual(expr.mode, MODE_EXPRESSION)
        self.assertEqual(expr.mode_label, "조건식")
        self.assertEqual(word.mode, MODE_KEYWORD)
        self.assertEqual(word.mode_label, "단어")

    def test_with_enabled_keeps_token(self) -> None:
        entry = with_enabled(RuleEntry("sample"), False)
        self.assertEqual(entry.token, "sample")
        self.assertFalse(entry.enabled)


class TestNormalizeTokens(unittest.TestCase):
    """활성, 비활성 목록 합치기와 공백, 중복 정리 검증"""

    def test_merges_and_trims(self) -> None:
        entries = normalize_tokens([" alpha ", "", "beta"], ["gamma", "ALPHA"])
        self.assertEqual(
            [(entry.token, entry.enabled) for entry in entries],
            [("alpha", True), ("beta", True), ("gamma", False)],
        )


class TestRuleHistory(unittest.TestCase):
    """스냅샷 되돌리기, 다시 실행 스택 검증"""

    def test_undo_and_redo_round_trip(self) -> None:
        history = RuleHistory()
        first = (RuleEntry("a"),)
        second = (RuleEntry("b"),)
        self.assertFalse(history.can_undo)
        history.record(first)
        self.assertTrue(history.can_undo)
        self.assertEqual(history.undo(second), first)
        self.assertFalse(history.can_undo)
        self.assertTrue(history.can_redo)
        self.assertEqual(history.redo(first), second)

    def test_record_clears_redo_and_limits_length(self) -> None:
        history = RuleHistory(limit=2)
        for index in range(4):
            history.record((RuleEntry(str(index)),))
        self.assertEqual(history.undo((RuleEntry("x"),)), (RuleEntry("3"),))
        self.assertEqual(history.undo((RuleEntry("3"),)), (RuleEntry("2"),))
        history.record((RuleEntry("y"),))
        self.assertFalse(history.can_redo)

    def test_default_limit_is_forty(self) -> None:
        self.assertEqual(RULE_HISTORY_LIMIT, 40)

    def test_clear_empties_both_stacks(self) -> None:
        history = RuleHistory()
        history.record((RuleEntry("a"),))
        history.clear()
        self.assertFalse(history.can_undo)
        self.assertFalse(history.can_redo)


class TestMatchCounter(unittest.TestCase):
    """영상별 규칙, 합집합 매칭 수 검증"""

    def setUp(self) -> None:
        self.videos = [
            make_video("sample_a.mp4", 8.0),
            make_video("sample_b.mp4", 30.0),
            make_video("other.mp4", 5.0, codec="hevc"),
        ]

    def test_count_for_keyword_and_expression(self) -> None:
        counter = MatchCounter(self.videos)
        self.assertEqual(counter.count_for("sample"), 2)
        self.assertEqual(counter.count_for("v.duration < 10"), 2)
        self.assertEqual(counter.count_for("  "), 0)
        self.assertEqual(counter.count_for("v.duration <"), 0)

    def test_union_counts_only_enabled_rules(self) -> None:
        counter = MatchCounter(self.videos)
        entries = (RuleEntry("sample"), RuleEntry('v.codec == "hevc"', False))
        self.assertEqual(counter.union_count(entries), 2)
        self.assertEqual(
            counter.union_count((RuleEntry("sample"), RuleEntry('v.codec == "hevc"'))), 3
        )
        self.assertEqual(counter.union_count((RuleEntry("sample", False),)), 0)

    def test_set_videos_replaces_targets(self) -> None:
        counter = MatchCounter(self.videos)
        counter.set_videos([make_video("sample_z.mp4", 3.0)])
        self.assertEqual(counter.count_for("sample"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

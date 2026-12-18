"""예외 규칙 팝오버 보조 모듈(규칙 상태, 되돌리기 기록, 매칭 수) 단위 테스트"""

import unittest

from src.core.models import VideoProps
from src.gui.dialogs.exception_rules_support import (
    MODE_EXPRESSION,
    MODE_KEYWORD,
    RULE_HISTORY_LIMIT,
    MatchCounter,
    RuleChange,
    RuleEntry,
    RuleHistory,
    RuleListState,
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


def make_videos() -> list[VideoProps]:
    """규칙마다 매칭 수가 다르게 나오는 영상 세 개"""
    return [
        make_video("sample_a.mp4", 8.0),
        make_video("sample_b.mp4", 30.0),
        make_video("other.mp4", 5.0, codec="hevc"),
    ]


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


class TestRuleListState(unittest.TestCase):
    """규칙 목록, 되돌리기, 외부 교체 명령 검증"""

    def test_tokens_counts_and_flags(self) -> None:
        state = RuleListState(["sample"], ["v.codec == \"hevc\""], make_videos())
        self.assertEqual(state.tokens(), (["sample"], ['v.codec == "hevc"']))
        self.assertEqual(state.count_for("sample"), 2)
        self.assertEqual(state.union_count(), 2)
        self.assertTrue(state.has_entries)
        self.assertFalse(state.all_enabled)
        self.assertFalse(state.can_undo)
        self.assertFalse(state.can_redo)
        state.set_videos([make_video("sample_x.mp4", 3.0)])
        self.assertEqual(state.count_for("sample"), 1)
        self.assertEqual(state.entries[1].token, 'v.codec == "hevc"')

    def test_validation_error_reports_duplicate_and_syntax(self) -> None:
        state = RuleListState(["sample"])
        self.assertIsNone(state.validation_error("  "))
        self.assertIn("이미 동일한 예외 규칙", state.validation_error("SAMPLE") or "")
        self.assertIn("예외 규칙 오류", state.validation_error("v.duration <") or "")
        self.assertIsNone(state.validation_error("other"))

    def test_add_rejects_blank_duplicate_and_syntax(self) -> None:
        state = RuleListState(["sample"])
        for token in ("", "sample", "v.duration <"):
            with self.subTest(token=token):
                result = state.add(token)
                self.assertIs(result.status, RuleChange.REJECTED)
        self.assertEqual(state.entries, (RuleEntry("sample"),))
        self.assertFalse(state.can_undo)
        result = state.add("other", enabled=False)
        self.assertIs(result.status, RuleChange.CHANGED)
        self.assertIsNone(result.error)
        self.assertEqual(state.tokens(), (["sample"], ["other"]))
        self.assertTrue(state.can_undo)

    def test_remove_and_toggle_ignore_invalid_index(self) -> None:
        state = RuleListState(["a"], ["b"])
        self.assertIs(state.remove(5).status, RuleChange.SAME)
        self.assertIs(state.toggle(5, True).status, RuleChange.SAME)
        self.assertIs(state.toggle(0, True).status, RuleChange.SAME)
        self.assertIs(state.toggle(1, True).status, RuleChange.CHANGED)
        self.assertEqual(state.tokens(), (["a", "b"], []))
        self.assertIs(state.remove(1).status, RuleChange.CHANGED)
        self.assertEqual(state.tokens(), (["a"], []))

    def test_bulk_toggle_and_clear_are_single_changes(self) -> None:
        state = RuleListState(["a", "b"], ["c"])
        self.assertIs(state.set_all_enabled(True).status, RuleChange.CHANGED)
        self.assertTrue(state.all_enabled)
        self.assertIs(state.set_all_enabled(True).status, RuleChange.SAME)
        self.assertIs(state.clear().status, RuleChange.CHANGED)
        self.assertFalse(state.has_entries)
        self.assertIs(state.clear().status, RuleChange.SAME)
        empty = RuleListState([])
        self.assertIs(empty.set_all_enabled(False).status, RuleChange.SAME)
        self.assertIs(state.undo().status, RuleChange.CHANGED)
        self.assertEqual(state.tokens(), (["a", "b", "c"], []))

    def test_commit_edit_same_rejected_and_changed(self) -> None:
        state = RuleListState(["sample", "other"], ["off"])
        self.assertIs(state.commit_edit(9, "x").status, RuleChange.SAME)
        self.assertIs(state.commit_edit(0, "  ").status, RuleChange.SAME)
        self.assertIs(state.commit_edit(0, "sample").status, RuleChange.SAME)
        duplicate = state.commit_edit(0, "OTHER")
        self.assertIs(duplicate.status, RuleChange.REJECTED)
        self.assertIn("이미 동일한 예외 규칙", duplicate.error or "")
        syntax = state.commit_edit(0, "v.duration <")
        self.assertIs(syntax.status, RuleChange.REJECTED)
        self.assertIn("예외 규칙 오류", syntax.error or "")
        changed = state.commit_edit(0, "renamed")
        self.assertIs(changed.status, RuleChange.CHANGED)
        self.assertEqual(state.entries[0], RuleEntry("renamed"))

    def test_undo_and_redo_restore_snapshots(self) -> None:
        state = RuleListState(["a"])
        self.assertIs(state.undo().status, RuleChange.SAME)
        self.assertIs(state.redo().status, RuleChange.SAME)
        state.add("b")
        self.assertIs(state.undo().status, RuleChange.CHANGED)
        self.assertEqual(state.tokens(), (["a"], []))
        self.assertTrue(state.can_redo)
        self.assertIs(state.redo().status, RuleChange.CHANGED)
        self.assertEqual(state.tokens(), (["a", "b"], []))

    def test_external_replace_keeps_session_undo(self) -> None:
        state = RuleListState(["a"])
        state.add("b")
        state.apply_external(["x", "y"], ["z"])
        self.assertEqual(state.tokens(), (["x", "y"], ["z"]))
        self.assertTrue(state.can_undo)
        self.assertIs(state.undo().status, RuleChange.CHANGED)
        self.assertEqual(state.tokens(), (["a"], []))
        self.assertIs(state.redo().status, RuleChange.CHANGED)
        self.assertEqual(state.tokens(), (["x", "y"], ["z"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)

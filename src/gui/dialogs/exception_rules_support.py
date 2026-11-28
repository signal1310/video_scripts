"""예외 규칙 팝오버의 규칙 상태, 되돌리기 기록, 매칭 수 계산 보조 모듈

- 규칙 행 하나의 상태(문구, 켜짐)와 표시용 모드 이름을 한 값으로 묶음
- 되돌리기, 다시 실행은 규칙 목록 스냅샷만 다뤄 Qt 위젯과 분리함
- 매칭 수는 `validate_exception_token`이 돌려주는 판정 함수로 세고, 같은 문구는 한 번만 컴파일함
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from src.core.evaluation.exception_rules import validate_exception_token
from src.core.models import VideoProps

# - 되돌리기 기록 상한. 넘치면 가장 오래된 스냅샷부터 버림
RULE_HISTORY_LIMIT: int = 40
MODE_KEYWORD: str = "word"
MODE_EXPRESSION: str = "expr"
MODE_LABELS: dict[str, str] = {MODE_KEYWORD: "단어", MODE_EXPRESSION: "조건식"}
# - 파일명 키워드와 구분하도록 단어 경계 뒤 `v.속성` 또는 `v[` 형태만 조건식으로 봄
_EXPRESSION_PATTERN: re.Pattern[str] = re.compile(r"(?<![\w.])v(?:\.|\[)")


def is_condition_expression(token: str) -> bool:
    """규칙 문구가 조건식(람다, 속성 비교)인지 판정해 모드 표기를 정함"""
    expr = token.strip()
    return (
        expr.startswith("lambda ")
        or expr.startswith("lambda:")
        or _EXPRESSION_PATTERN.search(expr) is not None
    )


@dataclass(frozen=True)
class RuleEntry:
    """예외 규칙 한 줄의 문구와 켜짐 상태"""

    token: str
    enabled: bool = True

    @property
    def mode(self) -> str:
        """규칙 종류 키. 조건식이면 `expr`, 단어면 `word`"""
        return MODE_EXPRESSION if is_condition_expression(self.token) else MODE_KEYWORD

    @property
    def mode_label(self) -> str:
        """규칙 종류의 사용자 표시 문구"""
        return MODE_LABELS[self.mode]


def with_enabled(entry: RuleEntry, enabled: bool) -> RuleEntry:
    """규칙의 켜짐 상태만 바꾼 새 항목 반환"""
    return replace(entry, enabled=enabled)


def normalize_tokens(active_tokens: Sequence[str], disabled_tokens: Sequence[str]) -> tuple[RuleEntry, ...]:
    """활성, 비활성 문구 목록을 중복 없는 규칙 목록으로 합침. 앞뒤 공백은 버림"""
    entries: list[RuleEntry] = []
    seen: set[str] = set()
    for tokens, enabled in ((active_tokens, True), (disabled_tokens, False)):
        for token in tokens:
            clean = token.strip()
            if not clean:
                continue
            lowered = clean.lower()
            if lowered in seen:
                continue
            seen.add(lowered)
            entries.append(RuleEntry(clean, enabled))
    return tuple(entries)


class RuleHistory:
    """규칙 목록 스냅샷의 되돌리기, 다시 실행 스택"""

    def __init__(self, limit: int = RULE_HISTORY_LIMIT) -> None:
        self._limit = limit
        self._undo: list[tuple[RuleEntry, ...]] = []
        self._redo: list[tuple[RuleEntry, ...]] = []

    def record(self, entries: Sequence[RuleEntry]) -> None:
        """변경 직전 상태를 기록하고 다시 실행 스택을 비움"""
        self._undo.append(tuple(entries))
        if len(self._undo) > self._limit:
            del self._undo[0]
        self._redo.clear()

    def undo(self, current: Sequence[RuleEntry]) -> tuple[RuleEntry, ...] | None:
        """바로 앞 상태를 돌려주고 현재 상태를 다시 실행 스택에 넣음. 기록이 없으면 None"""
        if not self._undo:
            return None
        self._redo.append(tuple(current))
        return self._undo.pop()

    def redo(self, current: Sequence[RuleEntry]) -> tuple[RuleEntry, ...] | None:
        """되돌린 상태를 돌려주고 현재 상태를 되돌리기 스택에 넣음. 기록이 없으면 None"""
        if not self._redo:
            return None
        self._undo.append(tuple(current))
        return self._redo.pop()

    @property
    def can_undo(self) -> bool:
        """되돌릴 기록이 있는지"""
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        """다시 실행할 기록이 있는지"""
        return bool(self._redo)

    def clear(self) -> None:
        """되돌리기, 다시 실행 기록을 모두 버림"""
        self._undo.clear()
        self._redo.clear()


class MatchCounter:
    """불러온 영상 목록에 대한 규칙별, 합집합 매칭 수 계산기"""

    def __init__(self, videos: Sequence[VideoProps] = ()) -> None:
        self._videos: tuple[VideoProps, ...] = tuple(videos)
        self._predicates: dict[str, Callable[[VideoProps], bool] | None] = {}

    def set_videos(self, videos: Sequence[VideoProps]) -> None:
        """매칭 수를 셀 영상 목록을 교체"""
        self._videos = tuple(videos)

    def _predicate_for(self, token: str) -> Callable[[VideoProps], bool] | None:
        """문구의 판정 함수를 캐시에서 찾고, 없으면 검증해 만들어 둠"""
        if token not in self._predicates:
            predicate, err = validate_exception_token(token)
            self._predicates[token] = predicate if err is None else None
        return self._predicates[token]

    def count_for(self, token: str) -> int:
        """한 규칙 문구에 맞는 영상 수. 잘못된 문구는 0"""
        predicate = self._predicate_for(token.strip())
        if predicate is None:
            return 0
        return sum(1 for video in self._videos if predicate(video))

    def union_count(self, entries: Sequence[RuleEntry]) -> int:
        """켜진 규칙 중 하나라도 맞는 영상 수"""
        predicates = [
            predicate
            for predicate in (
                self._predicate_for(entry.token) for entry in entries if entry.enabled
            )
            if predicate is not None
        ]
        if not predicates:
            return 0
        return sum(1 for video in self._videos if any(check(video) for check in predicates))


__all__ = [
    "MODE_EXPRESSION",
    "MODE_KEYWORD",
    "MODE_LABELS",
    "RULE_HISTORY_LIMIT",
    "MatchCounter",
    "RuleEntry",
    "RuleHistory",
    "is_condition_expression",
    "normalize_tokens",
    "with_enabled",
]

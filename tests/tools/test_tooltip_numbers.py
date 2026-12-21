"""툴팁 문자열에 수치를 직접 적지 않는지 소스를 스캔해 검증

- 수치는 값을 정의한 상수나 설정에서 조립해야 한다는 규칙은 docs/terminology/README.md P7을 따름
- src의 .py는 ast로만 파싱하고 임포트하지 않음
"""

import ast
import pathlib
import re
import unittest

from tests._repo_root import REPO_ROOT as _REPO_ROOT

_NUMBER_UNIT_PATTERN: re.Pattern[str] = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:%|초|분|배속|배|개|회|MB|GB|kbps|fps)"
)

# - 기준 목록은 줄어들기만 해야 함. 툴팁을 상수 참조로 고치면 해당 항목을 삭제
KNOWN_OFFENDERS: dict[tuple[str, str], str] = {
    ("src/core/settings/ui_state.py", "COMPARE_MAGNIFY_FILTER_TIP"): "확대 배율 하한 100%를 직접 적음",
    ("src/gui/compare/frame_compare_layout.py", "ZOOM_BADGE_TIP"): "배율 입력 범위 10%~800%를 직접 적음",
    ("src/gui/encode/encode_progress_card.py", "SAMPLE_POSITION_TIP"): "대표 구간 5개 수를 직접 적음",
    ("src/gui/encode/encode_progress_card.py", "PRECISE_TUNE_TIP"): "소요 시간 1~3분을 직접 적음",
    ("src/gui/encode/encode_progress_card.py", "CALCULATING_TIP"): "진행 3%와 20초 기준을 직접 적음",
    ("src/gui/menus/manual_target_menu.py", "ENCODE_DESIGNATION_TIP"): "허용 증가율 30%를 직접 적음",
    ("src/gui/settings/execution_sections.py", "_TOOLTIP_SAMPLE_DISCARD"): "기본값 105 %를 직접 적음",
    ("src/gui/settings/execution_sections.py", "_TOOLTIP_EARLY_STOP"): "기본값 120 %를 직접 적음",
    ("src/gui/settings/execution_sections.py", "_TOOLTIP_PRECISE_MODE"): "소요 시간 1~3분을 직접 적음",
    ("src/gui/settings/execution_texts.py", "TOOLTIP_SPEED_DETECT"): "기준 1080p 30fps를 직접 적음",
    ("src/gui/settings/execution_texts.py", "TOOLTIP_TEN_BIT_OUTPUT"): "5~10%와 1.3배를 직접 적음",
}


def has_hardcoded_number(text: str) -> bool:
    """문자열에 단위가 붙은 수치나 수치 범위가 있는지 반환"""
    return _NUMBER_UNIT_PATTERN.search(text) is not None


def _is_tooltip_name(name: str) -> bool:
    """접미사 `_TIP`이나 `TOOLTIP` 표기를 쓰는 상수 이름인지 판별"""
    return name.endswith("_TIP") or "TOOLTIP" in name


def find_tooltip_number_offenders(root: pathlib.Path) -> set[tuple[str, str]]:
    """저장소의 src 아래 툴팁 문자열 상수 중 수치와 단위가 든 (상대 경로, 상수 이름) 집합을 반환"""
    found: set[tuple[str, str]] = set()
    for path in sorted((root / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        relative = path.relative_to(root).as_posix()
        for node in tree.body:
            if isinstance(node, ast.Assign):
                value = node.value
                names = [target.id for target in node.targets if isinstance(target, ast.Name)]
            elif isinstance(node, ast.AnnAssign):
                value = node.value
                names = [node.target.id] if isinstance(node.target, ast.Name) else []
            else:
                continue
            if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
                continue
            if not has_hardcoded_number(value.value):
                continue
            for name in names:
                if _is_tooltip_name(name):
                    found.add((relative, name))
    return found


class TestTooltipNumbers(unittest.TestCase):
    """툴팁 상수의 하드코딩된 수치와 기준 목록 동기화 검증"""

    def test_no_new_tooltip_number(self) -> None:
        """기준 목록에 없는 새 툴팁 수치 하드코딩을 실패로 검출"""
        found = find_tooltip_number_offenders(_REPO_ROOT)
        unexpected = sorted(found - set(KNOWN_OFFENDERS))
        if unexpected:
            details = "\n".join(f"- {path}: {name}" for path, name in unexpected)
            self.fail(
                "툴팁에 수치를 직접 적었습니다. 값을 정의한 상수에서 조립하세요"
                f"(docs/terminology/README.md P7).\n{details}"
            )

    def test_known_offenders_are_not_stale(self) -> None:
        """기준 목록의 항목이 여전히 검출되는지 확인해 목록이 줄어들도록 함"""
        found = find_tooltip_number_offenders(_REPO_ROOT)
        stale = sorted(set(KNOWN_OFFENDERS) - found)
        if stale:
            details = "\n".join(f"- {path}: {name}" for path, name in stale)
            self.fail(
                "KNOWN_OFFENDERS에서 더 이상 검출되지 않는 항목을 삭제하세요.\n" + details
            )

    def test_has_hardcoded_number(self) -> None:
        """수치와 단위가 붙은 문자열만 검출하고 수치가 없는 문자열은 통과"""
        for text in ("최대 30% 커도", "대표 구간 5개", "10%~800%", "20초", "1.3배속"):
            with self.subTest(text=text):
                self.assertTrue(has_hardcoded_number(text))
        for text in ("원본 보존", "100", "버전 1.0"):
            with self.subTest(text=text):
                self.assertFalse(has_hardcoded_number(text))

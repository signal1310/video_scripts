"""문서 전용 변경 판정과 문서를 읽는 테스트 모듈 목록

- `is_docs_only`는 변경 경로가 비어 있지 않고 모두 `.md`로 끝날 때만 True(대소문자 구분, 저장소 상대 경로 기준)
- `DOC_READING_TESTS`는 문서 경량 검증에서 실행할 테스트 모듈 이름의 단일 기준
- 목록 완전성은 `tests/tools/test_check_docs_only.py`의 계약 테스트가 지킴. 독스트링을 뺀 문자열 리터럴에서
  `docs/`나 `.md`를 찾는 휴리스틱이라 과잉 포함은 그대로 두고, 실패하면 빠진 모듈을 검토해 목록에 더함
- 이 목록에는 문서 경로를 입력값으로만 쓰는 모듈도 포함함(과잉 포함 허용)
- 이 모듈은 테스트 실행이나 Git 조회를 하지 않음. 변경 경로 수집과 지문 비교는 호출자가 맡음
"""

from __future__ import annotations

from collections.abc import Sequence

DOC_SUFFIX: str = ".md"

# - 저장소 문서를 읽거나 문서 경로를 계약으로 쓰는 테스트 모듈(알파벳 순서)
DOC_READING_TESTS: tuple[str, ...] = (
    "tests.tools.test_architecture",
    "tests.tools.test_check_docs_only",
    "tests.tools.test_check_meta_reminders",
    "tests.tools.test_check_targets",
    "tests.tools.test_check_verified",
    "tests.tools.test_command_guard",
    "tests.tools.test_doc_helpers",
    "tests.tools.test_hygiene",
    "tests.tools.test_meta_manifest",
    "tests.tools.test_metadata_sync",
    "tests.tools.test_plan_index_sync",
    "tests.tools.test_policy_sync",
    "tests.tools.test_report_module_health",
    "tests.tools.test_sync_skills",
    "tests.tools.test_terminology_sync",
    "tests.tools.test_tooltip_numbers",
)


def is_docs_only(changed: Sequence[str]) -> bool:
    """변경 경로가 비어 있지 않고 모두 `.md`로 끝나면 True"""
    if not changed:
        return False
    return all(path.endswith(DOC_SUFFIX) for path in changed)

"""문서 전용 변경 판정 규칙과 문서를 읽는 테스트 목록의 누락 계약 검증

- 목록 계약은 `ast` 문자열 리터럴 스캔 휴리스틱임(독스트링 제외). 과잉 포함은 허용하고, 실패하면 목록을 검토해 보충
"""

import ast
import pathlib
import unittest

from scripts.check_docs_only import DOC_READING_TESTS, is_docs_only

from tests._repo_root import REPO_ROOT

DOC_HINT_TOKENS: tuple[str, ...] = ("docs/", ".md")
TEST_MODULE_GLOB: str = "test_*.py"


def _docstring_ids(tree: ast.Module) -> set[int]:
    """모듈, 클래스, 함수 첫 문장 독스트링 노드의 식별자"""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = node.body
        if not body:
            continue
        first = body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            ids.add(id(first.value))
    return ids


def _mentions_documents(path: pathlib.Path) -> bool:
    """모듈이 문서 경로를 가리키는 문자열 리터럴을 쓰는지(독스트링 제외)"""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    docstrings = _docstring_ids(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        if id(node) in docstrings:
            continue
        if any(token in node.value for token in DOC_HINT_TOKENS):
            return True
    return False


def _test_module_names() -> dict[str, pathlib.Path]:
    """`tests/` 아래 테스트 모듈의 점 표기 이름과 파일 경로"""
    modules: dict[str, pathlib.Path] = {}
    for path in sorted((REPO_ROOT / "tests").rglob(TEST_MODULE_GLOB)):
        name = path.relative_to(REPO_ROOT).with_suffix("").as_posix().replace("/", ".")
        modules[name] = path
    return modules


class TestIsDocsOnly(unittest.TestCase):
    """변경 경로가 문서 전용인지 판정하는 규칙 검증"""

    def test_md_paths_only(self) -> None:
        """모두 `.md`인 변경만 문서 전용으로 판정"""
        self.assertTrue(is_docs_only(["README.md", "docs/architecture.md"]))
        self.assertTrue(is_docs_only(["docs/plans/index.md"]))

    def test_mixed_paths_are_not_docs_only(self) -> None:
        """문서와 코드가 섞이면 문서 전용이 아님"""
        self.assertFalse(is_docs_only(["README.md", "scripts/check_docs_only.py"]))
        self.assertFalse(is_docs_only(["docs/architecture.md", "pyproject.toml"]))

    def test_empty_input_is_not_docs_only(self) -> None:
        """변경이 없으면 문서 전용이 아님"""
        self.assertFalse(is_docs_only([]))

    def test_non_md_paths_are_not_docs_only(self) -> None:
        """`.md`가 아니거나 대소문자가 다른 확장자는 문서 전용이 아님"""
        self.assertFalse(is_docs_only(["src/gui/window.py"]))
        self.assertFalse(is_docs_only(["docs/notes.md.bak"]))
        self.assertFalse(is_docs_only(["README.MD"]))


class TestDocReadingListContract(unittest.TestCase):
    """저장소 문서를 읽는 테스트 모듈이 목록에서 빠지지 않는지 검증"""

    def test_doc_reading_modules_are_listed(self) -> None:
        """문서 경로 리터럴을 쓰는 테스트 모듈은 모두 목록에 있어야 함"""
        missing = [
            name
            for name, path in _test_module_names().items()
            if name not in DOC_READING_TESTS and _mentions_documents(path)
        ]
        self.assertEqual(missing, [], "문서를 읽는 테스트 모듈이 문서 경량 검증 목록에서 빠짐")

    def test_list_entries_exist(self) -> None:
        """목록 항목이 실제 테스트 모듈 파일과 일치하는지 검증"""
        existing = _test_module_names()
        for name in DOC_READING_TESTS:
            with self.subTest(name=name):
                self.assertIn(name, existing, f"테스트 모듈이 없음: {name}")


if __name__ == "__main__":
    unittest.main()

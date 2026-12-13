"""코드, 문서, IDE 설정, 에이전트 스킬 메타데이터 동기화 검증"""

import ast
import fnmatch
import json
import pathlib
import re
import unittest
from dataclasses import fields

from scripts.sync_skills import find_differences as find_skill_differences

from src.core.analysis.file_manager import VIDEO_EXTENSIONS
from src.core.config import CORE_SETTING_COUNT
from src.core.models import VideoProps
from src.core.settings.app_state import build_default_notebook_payload
from src.core.settings.shortcuts import DEFAULT_SHORTCUTS, REDO_SECONDARY_SHORTCUT
from src.gui.help.glossary_data import GLOSSARY_TERMS
from src.gui.table.table_model import VideoTableModel
from tests._repo_root import REPO_ROOT as _REPO_ROOT

_DOC_FILES = ("README.md", "ARCHITECTURE.md", "AGENTS.md", "TODO.md")
# 경로, 링크, 점 경로 참조 검사 대상. 폐기 용어 검사는 폐기어 표를 담은 TERMINOLOGY.md를 빼고 _DOC_FILES만 씀
_REFERENCE_DOC_FILES = (*_DOC_FILES, "CLAUDE.md", "TERMINOLOGY.md")


def _collect_module_top_symbols(py_path: pathlib.Path) -> set[str]:
    """AST 파싱으로 모듈 최상위 정의 및 re-export 심볼 이름 집합 수집"""
    tree = ast.parse(py_path.read_text(encoding="utf-8"))
    symbols: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    symbols.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            symbols.add(node.target.id)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                symbols.add(alias.asname or alias.name)
    return symbols


def _extract_string_collection(node: ast.AST) -> set[str]:
    """AST 상수 컨테이너(dict/set/frozenset 호출)에서 문자열 리터럴 집합 추출"""
    target = node
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "frozenset"
        and node.args
    ):
        target = node.args[0]

    values: set[str] = set()
    if isinstance(target, ast.Dict):
        for key in target.keys:
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                values.add(key.value)
    elif isinstance(target, (ast.Set, ast.List, ast.Tuple)):
        for elt in target.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                values.add(elt.value)
    return values


def _extract_exception_rule_whitelists() -> tuple[set[str], set[str], set[str]]:
    """exception_rules.py에서 허용 함수, 문자열 메서드, VideoProps 속성 집합 추출"""
    tree = ast.parse(
        (_REPO_ROOT / "src" / "core" / "evaluation" / "exception_rules.py").read_text(encoding="utf-8")
    )
    extracted: dict[str, set[str]] = {}
    targets = {"_SAFE_FUNCTIONS", "_SAFE_STR_METHODS", "_SAFE_VIDEO_ATTRS"}
    for node in tree.body:
        name: str | None = None
        value: ast.AST | None = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name = node.target.id
            value = node.value
        elif (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            name = node.targets[0].id
            value = node.value

        if name in targets and value is not None:
            extracted[name] = _extract_string_collection(value)

    return (
        extracted.get("_SAFE_FUNCTIONS", set()),
        extracted.get("_SAFE_STR_METHODS", set()),
        extracted.get("_SAFE_VIDEO_ATTRS", set()),
    )


def _resolves_to_module(dotted: str) -> bool:
    """점 경로가 저장소의 모듈이나 패키지를 가리키는지 판정. 모듈 뒤에 붙은 심볼 이름은 허용"""
    parts = dotted.split(".")
    for end in range(len(parts), 1, -1):
        base = _REPO_ROOT.joinpath(*parts[:end])
        if base.with_suffix(".py").is_file():
            return True
        init = base / "__init__.py"
        if init.is_file():
            return end == len(parts) or parts[end] in init.read_text(encoding="utf-8")
    return False


class TestMetadataSync(unittest.TestCase):
    """문서, 메타파일, IDE 설정과 실제 코드베이스 간 일관성을 자동 검증"""

    def test_default_configs_count_and_docs_match(self) -> None:
        """문서 내 기본 설정 키 개수 표기가 CORE_SETTING_COUNT와 일치하는지 검증"""
        expected_count_token = f"{CORE_SETTING_COUNT}개"
        for doc_name in ("README.md", "ARCHITECTURE.md"):
            doc_text = (_REPO_ROOT / doc_name).read_text(encoding="utf-8")
            self.assertIn(
                expected_count_token,
                doc_text,
                f"{doc_name}의 설정 키 개수 표기가 {expected_count_token}와 다름",
            )

    def test_resolution_terms_registered_in_terminology_and_glossary(self) -> None:
        """해상도 축소 용어 다섯 개가 TERMINOLOGY.md와 용어 사전 표준 데이터에 모두 등록되어 있는지 검증"""
        terminology = (_REPO_ROOT / "TERMINOLOGY.md").read_text(encoding="utf-8")
        glossary_terms = {term.term for term in GLOSSARY_TERMS}
        for term in ("해상도 규격", "출력 해상도", "축소 인코딩", "최대 해상도", "최대 비트레이트"):
            self.assertIn(term, terminology)
            self.assertIn(term, glossary_terms)

    def test_compare_feature_old_name_absent_from_gui_and_core_sources(self) -> None:
        """전후 비교로 개명한 창의 옛 이름이 src/gui, src/core 소스에 다시 들어오지 않는지 검증"""
        # - 검사 대상 문자열을 쪼개 두어 저장소 전체 옛 이름 검색에 이 테스트가 걸리지 않게 함
        banned = "화질 " + "비교"
        offenders: list[str] = []
        for package in ("gui", "core"):
            for path in sorted((_REPO_ROOT / "src" / package).rglob("*.py")):
                text = path.read_text(encoding="utf-8")
                if banned in text:
                    offenders.append(path.relative_to(_REPO_ROOT).as_posix())
        self.assertEqual(offenders, [], "옛 이름이 남은 모듈")

    def test_src_modules_documented_in_architecture_and_readme(self) -> None:
        """src 모듈과 ARCHITECTURE.md 양방향 일치 및 문서 전반 유령 모듈 참조 부재를 검증"""
        arch_text = (_REPO_ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
        readme_text = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")

        self.assertIn("ARCHITECTURE.md", readme_text)

        for py_path in sorted((_REPO_ROOT / "src").rglob("*.py")):
            rel_posix = py_path.relative_to(_REPO_ROOT).as_posix()
            if py_path.name == "__init__.py":
                continue

            with self.subTest(module=rel_posix):
                self.assertIn(
                    rel_posix,
                    arch_text,
                    f"ARCHITECTURE.md에 모듈 링크 누락: {rel_posix}",
                )

        # 문서 전반의 src, tests, scripts 아래 .py 참조가 삭제, 이동한 유령 경로가 아닌지 검증
        src_ref_re = re.compile(r"(?<![A-Za-z0-9_./])((?:src|tests|scripts)/[A-Za-z0-9_/]+\.py)\b")
        for doc_name in _REFERENCE_DOC_FILES:
            doc_text = (_REPO_ROOT / doc_name).read_text(encoding="utf-8")
            for rel_ref in set(src_ref_re.findall(doc_text)):
                with self.subTest(doc=doc_name, ghost_check=rel_ref):
                    self.assertTrue(
                        (_REPO_ROOT / rel_ref).is_file(),
                        f"{doc_name}에 존재하지 않는 모듈 참조 잔존: {rel_ref}",
                    )

    def test_architecture_module_symbols_exist_in_source(self) -> None:
        """ARCHITECTURE.md 모듈 맵에 기재된 주요 심볼이 실제 소스 AST에 존재하는지 검증"""
        arch_text = (_REPO_ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
        row_re = re.compile(r"^\| \[[^\]]+\]\((src/[^)]+\.py)\) \| ([^|]+) \|", re.M)

        for rel_path, symbols_cell in row_re.findall(arch_text):
            mod_path = _REPO_ROOT / rel_path
            self.assertTrue(mod_path.is_file(), f"존재하지 않는 모듈: {rel_path}")
            top_symbols = _collect_module_top_symbols(mod_path)
            tokens = re.findall(r"`([A-Za-z_][A-Za-z0-9_*]*)`", symbols_cell)
            for token in tokens:
                with self.subTest(module=rel_path, symbol=token):
                    matched = (
                        any(fnmatch.fnmatchcase(sym, token) for sym in top_symbols)
                        if "*" in token
                        else token in top_symbols
                    )
                    self.assertTrue(
                        matched,
                        f"ARCHITECTURE.md에 기재된 '{token}' 심볼이 {rel_path}에 없음",
                    )

    def test_markdown_local_links_resolve_to_existing_paths(self) -> None:
        """메타 문서(README, ARCHITECTURE, AGENTS, TODO, CLAUDE, TERMINOLOGY)의 상대 파일 링크가 실존 경로인지 검증"""
        link_re = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
        for doc_name in _REFERENCE_DOC_FILES:
            doc_text = (_REPO_ROOT / doc_name).read_text(encoding="utf-8")
            for target in link_re.findall(doc_text):
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                resolved = _REPO_ROOT / target
                with self.subTest(doc=doc_name, target=target):
                    self.assertTrue(
                        resolved.exists(),
                        f"{doc_name}의 링크 대상이 존재하지 않음: {target}",
                    )

    def test_dotted_module_references_resolve(self) -> None:
        """메타 문서와 스킬의 점 경로 모듈 이름(`tests.tools.test_x`, `src.core.x`)이 실존 모듈을 가리키는지 검증"""
        dotted_re = re.compile(r"(?<![A-Za-z0-9_./])((?:src|tests)(?:\.[A-Za-z_][A-Za-z0-9_]*)+)")
        doc_paths = [_REPO_ROOT / name for name in _REFERENCE_DOC_FILES]
        doc_paths += sorted((_REPO_ROOT / ".agents" / "skills").glob("*/SKILL.md"))
        missing: list[str] = []
        for doc_path in doc_paths:
            for dotted in sorted(set(dotted_re.findall(doc_path.read_text(encoding="utf-8")))):
                if not _resolves_to_module(dotted):
                    missing.append(f"{doc_path.relative_to(_REPO_ROOT).as_posix()}: {dotted}")
        self.assertEqual(missing, [], "문서가 가리키는 점 경로 모듈이 저장소에 없음")

    def test_deprecated_terms_absent_from_docs_and_default_notebook(self) -> None:
        """전체 문서 및 기본 생성 노트북 템플릿에 폐기된 구용어(소형 클립, 가분류)가 잔존하지 않는지 검증"""
        deprecated = (
            "소형 클립",
            "가분류",
            "예상후",
            "예상절감",
            "절감 효율",
            "화질 과다",
            "중과화질",
            "고도 과화질",
            "초과화질",
            "극저화질",
            "적정화질",
            "KF 불량",
            "키프레임 불량",
            "KF 교정",
            "키프레임 교정",
            "분류 복원",
            "폴더 분류 이동",
            "예외 목록",
            "이동 안 함",
            "이동 예정",
            "이동 완료",
            "인코딩 불필요",
            "예상 소요",
            "권장 작업",
            "시간 비효율",
            "절감 미미",
            "환경설정",
        )
        targets: list[tuple[str, str]] = [
            (doc_name, (_REPO_ROOT / doc_name).read_text(encoding="utf-8"))
            for doc_name in _DOC_FILES
        ]
        nb = build_default_notebook_payload()
        nb_text = "\n".join(
            "".join(cell.get("source", [])) for cell in nb.get("cells", [])
        )
        targets.append(("classify.ipynb (template)", nb_text))

        for label, content in targets:
            for term in deprecated:
                self.assertNotIn(
                    term,
                    content,
                    f"{label}에 폐기 용어 '{term}' 잔존",
                )

    def test_docs_match_code_contracts_and_ui_bindings(self) -> None:
        """README, ARCHITECTURE의 확장자, 열 수, 단축키, 예외 AST 허용 목록, 버튼명이 코드와 일치하는지 검증"""
        readme_text = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")
        arch_text = (_REPO_ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")

        # 1) 지원 비디오 확장자 목록 일치
        ext_match = re.search(r"\(지원 확장자: ([^)]+)\)", readme_text)
        self.assertIsNotNone(ext_match, "README.md에서 지원 확장자 목록을 찾을 수 없음")
        assert ext_match is not None
        listed_exts = set(re.findall(r"`(\.[a-z0-9]+)`", ext_match.group(1)))
        self.assertEqual(listed_exts, VIDEO_EXTENSIONS)

        # 2) 테이블 모델 열 수 일치
        expected_col_token = f"{len(VideoTableModel.HEADERS)}열"
        self.assertIn(expected_col_token, arch_text)

        # 3) README 주요 단축키 표와 DEFAULT_SHORTCUTS 기본 키, 다시 실행 보조 키의 양방향 일치
        code_shortcuts = {key for key in DEFAULT_SHORTCUTS.values() if key} | {REDO_SECONDARY_SHORTCUT}
        shortcut_section = re.search(
            r"### 주요 단축키\s*\n\| 단축키 \| 동작 \|\s*\n\| --- \| --- \|\s*\n((?:\| `[^`]+`(?: / `[^`]+`)* \|[^\n]*\n?)+)",
            readme_text,
        )
        self.assertIsNotNone(shortcut_section, "README.md 단축키 표를 찾을 수 없음")
        assert shortcut_section is not None
        doc_shortcuts = {
            key
            for row in shortcut_section.group(1).splitlines()
            for key in re.findall(r"`([^`]+)`", row.split("|")[1])
        }
        self.assertEqual(doc_shortcuts, code_shortcuts)

        # 4) 예외 규칙 AST 허용 심볼, VideoProps 속성 일치
        safe_funcs, safe_methods, safe_attrs = _extract_exception_rule_whitelists()
        video_props_names = {f.name for f in fields(VideoProps)} | {
            name
            for name, member in vars(VideoProps).items()
            if isinstance(member, property)
        }
        self.assertTrue(
            safe_attrs.issubset(video_props_names),
            f"exception_rules 허용 속성 중 VideoProps에 없는 항목: {safe_attrs - video_props_names}",
        )

        attrs_line = re.search(r"사용 가능한 `VideoProps` 속성[^\n]+", readme_text)
        self.assertIsNotNone(attrs_line)
        assert attrs_line is not None
        doc_attrs = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", attrs_line.group(0).split(":", 1)[1]))
        self.assertEqual(doc_attrs, safe_attrs)

        funcs_line = re.search(r"허용 함수, 메서드\*\*:\s*내장 함수([^\n]+)/\s*문자열 메서드([^\n]+)", readme_text)
        self.assertIsNotNone(funcs_line)
        assert funcs_line is not None
        doc_funcs = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", funcs_line.group(1)))
        doc_methods = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", funcs_line.group(2)))
        self.assertEqual(doc_funcs, safe_funcs)
        self.assertEqual(doc_methods, safe_methods)

        # 5) 푸터 바에 분류 이동, 복원 버튼이 남아 있지 않음
        footer_src = (_REPO_ROOT / "src" / "gui" / "widgets" / "footer_bar.py").read_text(
            encoding="utf-8"
        )
        for label in ("분류 폴더로 이동", "작업 폴더로 복원"):
            self.assertNotIn(label, footer_src)

    def test_pyproject_and_vscode_settings_stay_aligned(self) -> None:
        """pyproject.toml과 .vscode/settings.json의 엄격 타입, 린트 설정 일치를 검증"""
        pyproject_text = (_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertNotIn("[tool.pyright]", pyproject_text)
        self.assertIn('typeCheckingMode = "strict"', pyproject_text)

        vscode_settings = json.loads(
            (_REPO_ROOT / ".vscode" / "settings.json").read_text(encoding="utf-8")
        )
        self.assertEqual(vscode_settings.get("python.analysis.typeCheckingMode"), "strict")
        self.assertEqual(
            vscode_settings.get("basedpyright.analysis.typeCheckingMode"), "strict"
        )
        self.assertTrue(vscode_settings.get("ruff.enable"))
        self.assertTrue(vscode_settings.get("ruff.lint.enable"))

        overrides = vscode_settings.get("python.analysis.diagnosticSeverityOverrides", {})
        self.assertEqual(overrides.get("reportImportCycles"), "error")
        self.assertEqual(overrides.get("reportMissingParameterType"), "error")
        self.assertIs(vscode_settings.get("[markdown]", {}).get("editor.formatOnSave"), False)
        self.assertIs(vscode_settings.get("markdown.extension.tableFormatter.enabled"), False)

    def test_shared_pre_commit_hook_enforces_gates(self) -> None:
        """공유 pre-commit 훅이 린트, 타입, 위생, 메타 동기화 게이트를 모두 호출하는지 검증"""
        hook_path = _REPO_ROOT / "scripts" / "hooks" / "pre-commit"
        self.assertTrue(hook_path.is_file(), "scripts/hooks/pre-commit 파일이 없음")
        hook_text = hook_path.read_text(encoding="utf-8")
        for token in (
            "ruff",
            "basedpyright",
            "scripts/verify_hygiene.py --staged",
            "tests.tools.test_metadata_sync",
        ):
            self.assertIn(token, hook_text)

    def test_agent_skills_documented_in_readme_and_architecture(self) -> None:
        """프로젝트 에이전트 스킬(.agents/skills)의 프런트매터와 문서 목록 일치를 검증"""
        skills_dir = _REPO_ROOT / ".agents" / "skills"
        skill_files = sorted(skills_dir.glob("*/SKILL.md"))
        self.assertTrue(skill_files, ".agents/skills/*/SKILL.md 파일이 없음")

        skill_names: set[str] = set()
        for skill_file in skill_files:
            dir_name = skill_file.parent.name
            skill_names.add(dir_name)
            text = skill_file.read_text(encoding="utf-8")
            self.assertRegex(
                text,
                rf"(?ms)^---\r?\nname:\s*{re.escape(dir_name)}\r?\ndescription:\s*.+?\r?\n---",
                f"스킬 프런트매터 누락 또는 불일치: {skill_file}",
            )

        readme_text = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")
        arch_text = (_REPO_ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")

        readme_table = re.search(
            r"\| 스킬 \| 호출 상황 \| 주요 역할 \|\s*\r?\n\| --- \| --- \| --- \|\s*\r?\n((?:\| `[^`]+` \|[^\r\n]*(?:\r?\n|$))+)",
            readme_text,
        )
        self.assertIsNotNone(readme_table, "README.md 스킬 표를 찾을 수 없음")
        assert readme_table is not None
        documented_in_readme = set(
            re.findall(r"^\| `([^`]+)` \|", readme_table.group(1), re.M)
        )
        self.assertEqual(documented_in_readme, skill_names)

        for name in skill_names:
            self.assertIn(name, arch_text, f"ARCHITECTURE.md에 스킬명 누락: {name}")

    def test_agent_skills_references_exist(self) -> None:
        """스킬 본문이 가리키는 파일 경로와 상수 심볼이 저장소에 존재하는지 검증"""
        file_token = re.compile(r"^[\w./-]+(?:\.(?:py|md|json|ps1|toml)|/)$")
        constant_token = re.compile(r"^[A-Z][A-Z0-9_]{3,}$")
        search_roots = ("src", "tests", "scripts", ".agents", ".vscode")
        known_names = {path.name for path in _REPO_ROOT.glob("*") if path.is_file()}
        for root in search_roots:
            known_names.update(
                path.name for path in (_REPO_ROOT / root).rglob("*") if path.is_file()
            )
        source_text = "\n".join(
            path.read_text(encoding="utf-8")
            for root in ("src", "scripts")
            for path in (_REPO_ROOT / root).rglob("*.py")
        )

        missing: list[str] = []
        skills_dir = _REPO_ROOT / ".agents" / "skills"
        for skill_file in sorted(skills_dir.glob("*/SKILL.md")):
            text = skill_file.read_text(encoding="utf-8")
            for token in sorted(set(re.findall(r"`([^`\s]+)`", text))):
                if token.startswith("data/") or "*" in token:
                    continue
                if constant_token.match(token):
                    if token not in source_text:
                        missing.append(f"{skill_file.parent.name}: {token}")
                elif file_token.match(token):
                    exists = (
                        (_REPO_ROOT / token).exists() if "/" in token else token in known_names
                    )
                    if not exists:
                        missing.append(f"{skill_file.parent.name}: {token}")
        self.assertEqual(missing, [], "스킬이 가리키는 대상이 저장소에 없음")

    def test_claude_skills_mirror_matches_agents_skills(self) -> None:
        """`.claude/skills` 사본이 `.agents/skills` 원본과 일치하는지 검증"""
        self.assertEqual(find_skill_differences(_REPO_ROOT), [])

    def test_markdown_tables_have_no_alignment_padding(self) -> None:
        """모든 Markdown 표에 열 맞춤용 연속 공백과 4개 이상 대시가 없음을 검증"""
        ignored_dirs = {".git", ".venv", ".ruff_cache", "__pycache__", "data", "_ref"}
        fence_re = re.compile(r"^(`{3,}|~{3,})")
        sep_re = re.compile(r"^\s*\|(?:[\s:]*-+[\s:]*\|)+\s*$")
        pad_re = re.compile(r"\|\s{2,}[^|\s]|[^|\s]\s{2,}\||\|\s{3,}\|")
        long_dash_re = re.compile(r"-{4,}")
        offenders: list[str] = []

        for md_path in sorted(_REPO_ROOT.rglob("*.md")):
            if any(part in ignored_dirs for part in md_path.parts):
                continue
            in_fence = False
            fence_char = ""
            fence_len = 0
            for line_no, line in enumerate(md_path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                stripped = line.lstrip()
                fence_match = fence_re.match(stripped)
                if fence_match is not None:
                    marker = fence_match.group(1)
                    if not in_fence:
                        in_fence = True
                        fence_char = marker[0]
                        fence_len = len(marker)
                    elif marker[0] == fence_char and len(marker) >= fence_len and not stripped[len(marker) :].strip():
                        in_fence = False
                    continue
                if in_fence or not (stripped.startswith("|") and line.rstrip().endswith("|")):
                    continue
                if sep_re.match(line):
                    if long_dash_re.search(line):
                        offenders.append(f"{md_path.relative_to(_REPO_ROOT).as_posix()}:{line_no} (구분선 대시 초과)")
                elif pad_re.search(line):
                    offenders.append(f"{md_path.relative_to(_REPO_ROOT).as_posix()}:{line_no} (표 공백 패딩)")

        self.assertEqual(offenders, [], "Markdown 표에 불필요한 정렬 패딩이 있음")


if __name__ == "__main__":
    unittest.main(verbosity=2)

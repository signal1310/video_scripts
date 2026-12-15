"""코드, 문서, IDE 설정, 에이전트 스킬 메타데이터 동기화 검증"""

import ast
import json
import pathlib
import re
import unittest
from dataclasses import fields

from scripts.sync_skills import find_differences as find_skill_differences

from src.core.analysis.file_manager import VIDEO_EXTENSIONS
from src.core.config import CORE_SETTING_COUNT
from src.core.models import VideoProps
from src.core.settings.shortcuts import (
    DEFAULT_SHORTCUTS,
    REDO_SECONDARY_SHORTCUT,
    SHORTCUT_SPEC_BY_ID,
    SHORTCUT_SPECS,
    ShortcutSpec,
)
from src.gui.help.glossary_data import GLOSSARY_TERMS
from src.gui.table.table_model import VideoTableModel
from tests._repo_root import REPO_ROOT as _REPO_ROOT

_DOC_FILES = (
    "README.md",
    "ARCHITECTURE.md",
    "AGENTS.md",
    "TODO.md",
    "docs/USER_GUIDE.md",
    "docs/QA_CHECKLIST.md",
)
_TERMINOLOGY_FILES = (
    "docs/terminology/README.md",
    "docs/terminology/common.md",
    "docs/terminology/encode.md",
    "docs/terminology/frame_analysis.md",
    "docs/terminology/settings_dialogs.md",
)
# 경로, 링크, 점 경로 참조 검사 대상. 폐기 용어 검사는 쓰지 않음 열을 담은 docs/terminology/를 빼고 _DOC_FILES만 씀
_REFERENCE_DOC_FILES = (*_DOC_FILES, "CLAUDE.md", *_TERMINOLOGY_FILES)
_POLICY_DIR = _REPO_ROOT / "docs" / "policy"
# - 닫힌 계획의 임시 번호. 뒤에 숫자가 더 붙은 날짜(`결정 2026-12-15`)와 범위(`결정 5-1`)는 제외
_DECISION_NUMBER_PATTERN = re.compile(r"결정\s+[0-9]{1,2}(?!\d|-)")
# - 규칙 설명을 위해 금지 형태를 인용한 예시 구간(괄호 예시, 인용 예시)은 검사에서 뺌
_DECISION_EXAMPLE_PATTERNS = (
    re.compile(r"\(예[^)]*\)"),
    re.compile(r'예:\s*"[^"]*"'),
)
# - 상시 문서의 결정 번호 재유입 검사 대상. 계획 본문(`docs/plans/`)은 활성 계획이라 제외
_DECISION_GUARD_DOC_FILES = (*_REFERENCE_DOC_FILES, "REVIEW.md")
_POLICY_PATH_TOKEN_PREFIXES = ("src/", "tests/", "scripts/", "docs/", ".agents/")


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


_PLANS_DIR = _REPO_ROOT / "docs" / "plans"
_INDEX_PATH = _PLANS_DIR / "INDEX.md"
_APPLIED_SCOPE_HEADER = "적용 범위"


def _split_table_row(line: str) -> list[str]:
    """`| a | b |` 표 한 줄을 셀 목록으로 분해"""
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _first_backtick_value(text: str) -> str | None:
    """문자열에서 첫 번째 백틱 값을 추출"""
    match = re.search(r"`([^`]+)`", text)
    return match.group(1) if match else None


def _plan_folders() -> set[str]:
    """`docs/plans` 아래 모든 활성 계획 `PLAN.md`의 상대 경로"""
    return {
        plan_file.relative_to(_PLANS_DIR).as_posix()
        for plan_file in _PLANS_DIR.glob("*/PLAN.md")
    }


def _index_plan_rows(index_text: str | None = None) -> list[tuple[str, str | None, list[str]]]:
    """INDEX.md 처리 순서 표의 (PLAN.md 상대 경로, 상태 값, 적용 범위 글롭) 목록"""
    rows: list[tuple[str, str | None, list[str]]] = []
    header: list[str] = []
    data_lines: list[str] = []
    scope_idx: int | None = None
    if index_text is None:
        index_text = _INDEX_PATH.read_text(encoding="utf-8")
    lines = index_text.splitlines()
    for index, line in enumerate(lines):
        if line.strip().startswith("|") and _APPLIED_SCOPE_HEADER in line:
            header = _split_table_row(line)
            if _APPLIED_SCOPE_HEADER in header:
                scope_idx = header.index(_APPLIED_SCOPE_HEADER)
                data_lines = lines[index + 2 :]
                break
    if scope_idx is None:
        return rows
    for line in data_lines:
        stripped = line.strip()
        if not stripped.startswith("|"):
            break
        cells = _split_table_row(stripped)
        if len(cells) != len(header):
            # - 열 수가 다른 행을 조용히 건너뛰면 검사가 비게 되므로 실패로 드러냄
            raise ValueError(f"INDEX.md 적용 범위 표 행의 열 수 불일치: {stripped}")
        plan_rel: str | None = None
        link_idx: int | None = None
        for cell_index, cell in enumerate(cells):
            match = re.search(r"\[[^\]]+\]\(([^)]*PLAN\.md)\)", cell)
            if match:
                plan_rel = match.group(1)
                link_idx = cell_index
                break
        if plan_rel is None or link_idx is None:
            continue
        status = (
            _first_backtick_value(cells[link_idx + 1]) if link_idx + 1 < len(cells) else None
        )
        globs = re.findall(r"`([^`]+)`", cells[scope_idx])
        rows.append((plan_rel, status, globs))
    return rows


def _index_plan_links() -> list[tuple[str, str | None]]:
    """INDEX.md 모든 표 행의 (PLAN.md 상대 경로, 바로 뒤 셀 상태 값) 목록"""
    links: list[tuple[str, str | None]] = []
    for line in _INDEX_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = _split_table_row(line)
        for cell_index, cell in enumerate(cells):
            match = re.search(r"\[[^\]]+\]\(([^)]*PLAN\.md)\)", cell)
            if match:
                status = (
                    _first_backtick_value(cells[cell_index + 1]) if cell_index + 1 < len(cells) else None
                )
                links.append((match.group(1), status))
                break
    return links


def _glob_matches_existing(pattern: str) -> bool:
    """적용 범위 경로/글롭이 저장소에 하나 이상 존재하는지 판정"""
    try:
        return next(iter(_REPO_ROOT.glob(pattern)), None) is not None
    except (ValueError, NotImplementedError):
        return False


def _policy_markdown_files() -> list[pathlib.Path]:
    """`docs/policy` 아래 정책 문서 경로 목록"""
    return sorted(_POLICY_DIR.glob("*.md"))


def _decision_number_hits(text: str) -> list[str]:
    """본문에서 발견한 닫힌 계획 결정 번호의 줄 목록. 예시 인용 구간은 걷어내고 봄"""
    hits: list[str] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        stripped = line
        for pattern in _DECISION_EXAMPLE_PATTERNS:
            stripped = pattern.sub("", stripped)
        if _DECISION_NUMBER_PATTERN.search(stripped):
            hits.append(f"{line_number}: {line.strip()}")
    return hits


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
        """해상도 축소 용어 다섯 개가 docs/terminology/ 문서와 용어 사전 표준 데이터에 모두 등록되어 있는지 검증"""
        actual_files = {
            path.relative_to(_REPO_ROOT).as_posix()
            for path in sorted((_REPO_ROOT / "docs" / "terminology").glob("*.md"))
        }
        self.assertEqual(actual_files, set(_TERMINOLOGY_FILES))
        terminology = "\n".join(
            (_REPO_ROOT / doc_name).read_text(encoding="utf-8")
            for doc_name in _TERMINOLOGY_FILES
        )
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

    def test_readme_references_architecture_and_docs_have_no_ghost_module_paths(self) -> None:
        """README가 ARCHITECTURE.md를 가리키고, 문서 전반의 src, tests, scripts .py 참조가 실존 경로인지 검증"""
        readme_text = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")

        self.assertIn("ARCHITECTURE.md", readme_text)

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

    def test_markdown_local_links_resolve_to_existing_paths(self) -> None:
        """메타 문서(README, ARCHITECTURE, AGENTS, TODO, USER_GUIDE, QA_CHECKLIST, CLAUDE, docs/terminology)의 상대 파일 링크가 실존 경로인지 검증"""
        link_re = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
        for doc_name in _REFERENCE_DOC_FILES:
            doc_path = _REPO_ROOT / doc_name
            doc_text = doc_path.read_text(encoding="utf-8")
            for target in link_re.findall(doc_text):
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                resolved = doc_path.parent / target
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

    def test_deprecated_terms_absent_from_docs(self) -> None:
        """전체 문서에 회귀 위험이 큰 명확한 복합 금지어가 잔존하지 않는지 검증(문맥성 폐기어는 docs/terminology/ 쓰지 않음 열에서 관리)"""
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

        for label, content in targets:
            for term in deprecated:
                self.assertNotIn(
                    term,
                    content,
                    f"{label}에 폐기 용어 '{term}' 잔존",
                )

    def test_docs_match_code_contracts_and_ui_bindings(self) -> None:
        """USER_GUIDE, ARCHITECTURE의 확장자, 열 수, 단축키, 예외 AST 허용 목록, 버튼명이 코드와 일치하는지 검증"""
        user_guide_text = (_REPO_ROOT / "docs" / "USER_GUIDE.md").read_text(encoding="utf-8")
        arch_text = (_REPO_ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")

        # 1) 지원 비디오 확장자 목록 일치
        ext_match = re.search(r"\(지원 확장자: ([^)]+)\)", user_guide_text)
        self.assertIsNotNone(ext_match, "docs/USER_GUIDE.md에서 지원 확장자 목록을 찾을 수 없음")
        assert ext_match is not None
        listed_exts = set(re.findall(r"`(\.[a-z0-9]+)`", ext_match.group(1)))
        self.assertEqual(listed_exts, VIDEO_EXTENSIONS)

        # 2) 테이블 모델 열 수 일치
        expected_col_token = f"{len(VideoTableModel.HEADERS)}열"
        self.assertIn(expected_col_token, arch_text)

        # 3) USER_GUIDE 주요 단축키 표와 DEFAULT_SHORTCUTS 기본 키, 다시 실행 보조 키의 양방향 일치
        code_shortcuts = {key for key in DEFAULT_SHORTCUTS.values() if key} | {REDO_SECONDARY_SHORTCUT}
        shortcut_section = re.search(
            r"### 주요 단축키\s*\n\| 단축키 \| 동작 \|\s*\n\| --- \| --- \|\s*\n((?:\| `[^`]+`(?: / `[^`]+`)* \|[^\n]*\n?)+)",
            user_guide_text,
        )
        self.assertIsNotNone(shortcut_section, "docs/USER_GUIDE.md 단축키 표를 찾을 수 없음")
        assert shortcut_section is not None
        doc_shortcuts = {
            key
            for row in shortcut_section.group(1).splitlines()
            for key in re.findall(r"`([^`]+)`", row.split("|")[1])
        }
        self.assertEqual(doc_shortcuts, code_shortcuts)

        # 3-1) 각 행의 키에 배정된 모든 명령의 표시명이 동작 칸에 그대로 적혀 있는지 확인
        specs_by_key: dict[str, list[ShortcutSpec]] = {}
        for spec in SHORTCUT_SPECS:
            if spec.default_key:
                specs_by_key.setdefault(spec.default_key, []).append(spec)
        specs_by_key.setdefault(REDO_SECONDARY_SHORTCUT, []).append(
            SHORTCUT_SPEC_BY_ID["edit.redo"]
        )
        for row in shortcut_section.group(1).splitlines():
            cells = row.split("|")
            action_cell = cells[2] if len(cells) > 2 else ""
            for key in re.findall(r"`([^`]+)`", cells[1]):
                for spec in specs_by_key.get(key, ()):
                    self.assertIn(
                        spec.label,
                        action_cell,
                        f"단축키 '{key}'의 명령 '{spec.label}'이(가) 동작 칸에 없음: {row.strip()}",
                    )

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

        attrs_line = re.search(r"사용 가능한 `VideoProps` 속성[^\n]+", user_guide_text)
        self.assertIsNotNone(attrs_line)
        assert attrs_line is not None
        doc_attrs = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", attrs_line.group(0).split(":", 1)[1]))
        self.assertEqual(doc_attrs, safe_attrs)

        funcs_line = re.search(
            r"허용 함수, 메서드\*\*:\s*내장 함수([^\n]+)/\s*문자열 메서드([^\n]+)",
            user_guide_text,
        )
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


    # - PLAN.md 뼈대(0~8절) 절 이름 검사는 넣지 않음: TEMPLATE.md가 뼈대 이전 계획의 머리말 대응을
    #   허용하고, 기존 계획(encode-history, encode-eta-accuracy)이 0~8절 고정을 따르지 않아 현재 데이터에서 성립하지 않음
    def test_index_plan_folders_and_links_match(self) -> None:
        """INDEX.md 표의 계획 링크와 docs/plans의 PLAN.md 폴더가 양방향으로 일치하는지 검증"""
        plan_files = _plan_folders()
        linked = {plan_rel for plan_rel, _status in _index_plan_links()}
        self.assertEqual(plan_files - linked, set(), "INDEX.md에 없는 계획 폴더")
        self.assertEqual(linked - plan_files, set(), "INDEX.md가 가리키는 PLAN.md가 없음")

    def test_index_status_matches_plan_header(self) -> None:
        """INDEX.md 상태 값이 각 PLAN.md 머리말 상태와 일치하는지 검증"""
        for plan_rel, index_status in _index_plan_links():
            with self.subTest(plan=plan_rel):
                self.assertIsNotNone(index_status, f"INDEX.md 상태 값 누락: {plan_rel}")
                plan_text = (_PLANS_DIR / plan_rel).read_text(encoding="utf-8")
                # - 상태는 첫 `## ` 절 앞의 머리말 블록에서만 찾아 본문 오검출을 막음
                header_block = re.split(r"(?m)^## ", plan_text, maxsplit=1)[0]
                header_match = re.search(r"상태\s*`([^`]+)`", header_block)
                self.assertIsNotNone(header_match, f"{plan_rel}: PLAN.md 머리말 상태 값 없음")
                assert header_match is not None
                self.assertEqual(index_status, header_match.group(1), plan_rel)

    def test_index_applied_scope_paths_exist(self) -> None:
        """INDEX.md 적용 범위 열의 구체 경로와 글롭이 하나 이상 존재하는지 검증"""
        rows = _index_plan_rows()
        self.assertTrue(rows, "INDEX.md 적용 범위 표 행을 찾지 못함")
        missing: list[str] = []
        for plan_rel, status, globs in rows:
            if status != "idea":
                self.assertTrue(globs, f"{plan_rel}: 상태가 idea가 아니면 적용 범위 글롭이 필요함")
            for pattern in globs:
                if not _glob_matches_existing(pattern):
                    missing.append(f"{plan_rel}: {pattern}")
        self.assertEqual(missing, [], "INDEX.md 적용 범위 경로가 저장소에 없음")

    def test_index_applied_scope_row_with_wrong_column_count_raises(self) -> None:
        """INDEX 적용 범위 표의 열 수가 맞지 않는 행은 건너뛰지 않고 실패하는지 검증"""
        broken = (
            "| 순서 | 계획 | 상태 | 선행 계획 | 적용 범위 |\n"
            "|---|---|---|---|---|\n"
            "| 1 | [alpha](alpha/PLAN.md) | `running` | - | `src/**` |\n"
            "| 2 | [beta](beta/PLAN.md) | `running` |\n"
        )
        with self.assertRaises(ValueError):
            _index_plan_rows(broken)

    def test_policy_index_matches_policy_files(self) -> None:
        """docs/policy/README.md 색인과 docs/policy/*.md 문서가 양방향으로 일치하는지 검증"""
        index_path = _POLICY_DIR / "README.md"
        self.assertTrue(index_path.is_file(), "docs/policy/README.md 색인 파일이 없음")
        policy_files = {path.name for path in _policy_markdown_files()} - {index_path.name}
        self.assertTrue(policy_files, "docs/policy/*.md 정책 문서가 없음")
        link_re = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
        linked = {
            target
            for target in link_re.findall(index_path.read_text(encoding="utf-8"))
            if "/" not in target and target.endswith(".md")
        }
        self.assertEqual(policy_files - linked, set(), "docs/policy/README.md 색인에 빠진 정책 문서")
        self.assertEqual(linked - policy_files, set(), "docs/policy/README.md 색인이 가리키는 유령 문서")

    def test_policy_documents_have_no_ghost_links_or_paths(self) -> None:
        """docs/policy 문서의 상대 링크와 백틱 저장소 경로가 실존 대상만 가리키는지 검증"""
        link_re = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
        prefix_alternation = "|".join(
            re.escape(prefix) for prefix in _POLICY_PATH_TOKEN_PREFIXES
        )
        path_token_re = re.compile(r"`((?:" + prefix_alternation + r")[^`\s]+)`")
        offenders: list[str] = []
        for doc_path in _policy_markdown_files():
            doc_text = doc_path.read_text(encoding="utf-8")
            for target in link_re.findall(doc_text):
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                if not (doc_path.parent / target).exists():
                    offenders.append(f"{doc_path.name}: 링크 {target}")
            for token in sorted(set(path_token_re.findall(doc_text))):
                rel_path = token.split(":", 1)[0]
                if "*" in rel_path:
                    continue
                if not (_REPO_ROOT / rel_path).exists():
                    offenders.append(f"{doc_path.name}: 경로 {rel_path}")
        self.assertEqual(offenders, [], "docs/policy/ 문서의 유령 링크 또는 경로")

    def test_closed_plan_decision_numbers_absent_from_sources_and_standing_docs(self) -> None:
        """src/와 상시 문서에 닫힌 계획의 결정 번호(`결정 N`)가 다시 들어오지 않는지 검증"""
        targets = [path for path in sorted((_REPO_ROOT / "src").rglob("*.py"))]
        targets.extend(_REPO_ROOT / name for name in _DECISION_GUARD_DOC_FILES)
        targets.extend(_policy_markdown_files())
        offenders: list[str] = []
        for path in targets:
            rel_path = path.relative_to(_REPO_ROOT).as_posix()
            offenders.extend(
                f"{rel_path}: {hit}"
                for hit in _decision_number_hits(
                    path.read_text(encoding="utf-8", errors="replace")
                )
            )
        self.assertEqual(offenders, [], "닫힌 계획의 결정 번호가 코드나 상시 문서에 재유입됨")

    def test_done_plan_folder_absent_and_unreferenced(self) -> None:
        """docs/plans/done/ 폴더가 존재하지 않고 코드/상시 문서/활성 계획서에 참조되지 않는지 검증"""
        self.assertFalse((_PLANS_DIR / "done").exists(), "docs/plans/done/ 폴더는 폐지되어 없어야 함")
        targets = [
            *sorted((_REPO_ROOT / "src").rglob("*.py")),
            *sorted((_REPO_ROOT / "scripts").rglob("*.py")),
            *(_REPO_ROOT / name for name in _DECISION_GUARD_DOC_FILES if name not in {"AGENTS.md", "REVIEW.md"}),
            *_policy_markdown_files(),
        ]
        for plan_dir in sorted(_PLANS_DIR.iterdir()):
            if plan_dir.is_dir() and plan_dir.name != "policy-and-lifecycle":
                targets.extend(sorted(plan_dir.glob("*.md")))
        offenders: list[str] = []
        for path in targets:
            text = path.read_text(encoding="utf-8", errors="replace")
            for line_no, line in enumerate(text.splitlines(), 1):
                if "docs/plans/done/" in line or "plans/done/" in line:
                    offenders.append(f"{path.relative_to(_REPO_ROOT).as_posix()}:{line_no}")
        self.assertEqual(offenders, [], "폐지된 docs/plans/done/ 경로 참조가 남아 있음")


class TestDecisionNumberPattern(unittest.TestCase):
    """결정 번호 회귀 패턴이 날짜와 범위를 오탐하지 않는지 검증"""

    def test_pattern_matches_plan_decision_numbers(self) -> None:
        for text in ("결정 33", "결정  7 잔존", "결정 12절"):
            self.assertRegex(text, _DECISION_NUMBER_PATTERN)

    def test_pattern_ignores_dates_ranges_and_long_numbers(self) -> None:
        for text in ("결정 2026-12-15", "결정 5-1", "결정 123"):
            self.assertNotRegex(text, _DECISION_NUMBER_PATTERN)

    def test_hits_skip_example_lines(self) -> None:
        text = (
            "결정 12 잔존\n"
            "결정 표(예: 결정 23 진행 창) 대조\n"
            '예: "5e와 결정 33은 하지 않습니다"\n'
        )
        self.assertEqual(_decision_number_hits(text), ["1: 결정 12 잔존"])

    def test_hits_keep_number_outside_example_segment(self) -> None:
        text = '예: "결정 33은 제외" 뒤에 결정 12 잔존\n'
        self.assertEqual(_decision_number_hits(text), [f"1: {text.strip()}"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

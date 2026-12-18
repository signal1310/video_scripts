"""메타 문서 매니페스트, 위생 규칙 JSON, 아키텍처와 훅 동기화 검증"""

import json
import pathlib
import subprocess
import tempfile
import unittest
from collections.abc import Mapping

from scripts import check_meta_reminders, verify_hygiene
from scripts.hooks import command_guard

from src.core.config import CORE_SETTING_COUNT
from src.core.settings.shortcuts import SHORTCUT_SPECS
from src.gui.constants import COLUMN_PRESETS
from tests._repo_root import REPO_ROOT as _REPO_ROOT
from tests.tools import _meta_manifest as mm


def _write(path: pathlib.Path, text: str) -> None:
    """부모 폴더를 만들고 UTF-8로 파일을 씀"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestManifestAgainstRepository(unittest.TestCase):
    """실제 저장소의 메타 문서, 위생 규칙, 아키텍처와 검사 스크립트 정합성"""

    def setUp(self) -> None:
        self.meta_docs = mm.load_meta_docs(_REPO_ROOT)
        self.architecture_path = mm.path_for_role(self.meta_docs, "architecture")

    def test_meta_docs_schema_is_valid(self) -> None:
        """매니페스트 구조, 역할 태그, 문서 실존, 단일 역할 검사"""
        self.assertEqual(mm.meta_docs_schema_problems(_REPO_ROOT, self.meta_docs), [])

    def test_doc_map_matches_manifest_roles(self) -> None:
        """`AGENTS.md` 0.1절 문서 지도와 doc_map 역할 양방향 일치"""
        self.assertEqual(mm.doc_map_problems(_REPO_ROOT, self.meta_docs), [])

    def test_standing_doc_repository_paths_exist(self) -> None:
        """상시 문서의 백틱 `docs/`, `.agents/`, `.claude/` 경로 실존 검사"""
        self.assertEqual(mm.standing_path_problems(_REPO_ROOT, self.meta_docs), [])

    def test_python_versions_align_across_pyproject(self) -> None:
        """requires-python, Ruff target-version, BasedPyright pythonVersion 3자 일치"""
        self.assertEqual(mm.python_version_problems(_REPO_ROOT), [])

    def test_ide_settings_match_pyproject(self) -> None:
        """`.vscode/settings.json`의 exclude와 진단 수준이 pyproject와 일치"""
        self.assertEqual(mm.ide_settings_problems(_REPO_ROOT), [])

    def test_user_guide_setting_counts_match_core_settings(self) -> None:
        """`USER_GUIDE.md` 7.1절 코어 설정 수와 범주 합계 대조"""
        self.assertEqual(mm.user_guide_setting_problems(_REPO_ROOT, CORE_SETTING_COUNT), [])

    def test_user_guide_column_presets_match_code(self) -> None:
        """`USER_GUIDE.md` 2.3절 열 프리셋 목록과 코드 순서 대조"""
        self.assertEqual(mm.user_guide_preset_problems(_REPO_ROOT, list(COLUMN_PRESETS.values())), [])

    def test_architecture_entry_points_exist(self) -> None:
        """3절 표 `대표 진입점`의 짧은 `.py` 140종이 패키지 경로에 실존"""
        paths, problems = mm.architecture_entry_paths(_REPO_ROOT, self.architecture_path)
        self.assertEqual(problems, [])
        self.assertEqual(len(paths), 140)

    def test_sqlite_tables_match_service_constants(self) -> None:
        """5.2절 SQLite 테이블 18종과 `src/service/` `*_TABLE*` 상수 양방향 대조"""
        self.assertEqual(mm.sqlite_table_problems(_REPO_ROOT, self.architecture_path), [])

    def test_shortcut_count_matches_specs(self) -> None:
        """3.2절 단축키 수 표기와 `len(SHORTCUT_SPECS)` 일치"""
        self.assertEqual(
            mm.shortcut_count_problems(_REPO_ROOT, self.architecture_path, len(SHORTCUT_SPECS)), []
        )

    def test_skill_list_matches_skill_folders(self) -> None:
        """6절 스킬 목록과 `.agents/skills/` 폴더 양방향 일치"""
        self.assertEqual(mm.skill_list_problems(_REPO_ROOT, self.architecture_path), [])

    def test_review_and_skill_relative_links_exist(self) -> None:
        """`REVIEW.md`와 스킬 문서의 실제 상대 링크와 앵커 대상 실존"""
        targets = [
            "docs/review.md",
            *sorted(
                path.relative_to(_REPO_ROOT).as_posix()
                for path in (_REPO_ROOT / ".agents" / "skills").glob("*/SKILL.md")
            ),
        ]
        self.assertEqual(mm.markdown_link_problems(_REPO_ROOT, targets), [])

    def test_claude_hook_modes_align(self) -> None:
        """`CLAUDE.md`, `.claude/settings.json`, `command_guard.py` 모드 일치"""
        self.assertEqual(mm.claude_hook_problems(_REPO_ROOT), [])

    def test_pyright_threads_align(self) -> None:
        """`pre-commit` `--threads`와 `check_runner.py` `PYRIGHT_THREADS` 일치"""
        self.assertEqual(mm.pyright_threads_problems(_REPO_ROOT), [])

    def test_review_log_constraints_hold(self) -> None:
        """`REVIEW_LOG.md` 16건 상한, 해시 형식, 커밋 실존과 조상 단조성"""
        rel_path = mm.path_for_role(self.meta_docs, "review_log")
        self.assertEqual(mm.review_log_problems(_REPO_ROOT, rel_path, use_git=True), [])

    def test_non_ascii_baseline_has_no_regression(self) -> None:
        """전역 금지 비ASCII 문자 출현이 기준선을 넘지 않음"""
        baseline = self.meta_docs.get("non_ascii_baseline")
        assert isinstance(baseline, list)
        self.assertEqual(mm.non_ascii_problems(_REPO_ROOT, baseline), [])

    def test_hygiene_rules_schema_is_valid(self) -> None:
        """위생 규칙 JSON 구조와 정규식 형식 검사"""
        rules = mm.load_hygiene_rules(_REPO_ROOT)
        self.assertEqual(mm.hygiene_rules_schema_problems(_REPO_ROOT, rules), [])

    def test_gitignore_ignores_forbidden_samples(self) -> None:
        """`.gitignore`가 위생 규칙 대표 금지 경로를 모두 무시"""
        rules = mm.load_hygiene_rules(_REPO_ROOT)
        self.assertEqual(mm.gitignore_ignore_problems(_REPO_ROOT, rules, use_git=True), [])

    def test_command_guard_blocks_forbidden_samples(self) -> None:
        """`command_guard`의 `git add` 금지 패턴이 위생 규칙 대표 경로를 모두 차단"""
        rules = mm.load_hygiene_rules(_REPO_ROOT)
        for path in mm.forbidden_sample_paths(rules):
            with self.subTest(path=path):
                self.assertIsNotNone(command_guard.check_bash_command(f"git add {path}"))

    def test_hygiene_scripts_consume_hygiene_rules(self) -> None:
        """`verify_hygiene.py`와 `command_guard.py`가 같은 JSON 금지 경로를 씀"""
        rules = mm.load_hygiene_rules(_REPO_ROOT)
        self.assertEqual(
            set(verify_hygiene.FORBIDDEN_EXACT_NAMES), set(rules["forbidden_exact_names"])
        )
        self.assertEqual(
            set(verify_hygiene.FORBIDDEN_DIR_PARTS), set(rules["forbidden_dir_parts"])
        )
        self.assertEqual(verify_hygiene.FORBIDDEN_PREFIXES, tuple(rules["forbidden_prefixes"]))
        self.assertEqual(verify_hygiene.FORBIDDEN_SUFFIXES, tuple(rules["forbidden_suffixes"]))
        self.assertEqual(verify_hygiene.FORBIDDEN_SUBSTRINGS, tuple(rules["forbidden_substrings"]))
        for sample in mm.forbidden_sample_paths(rules):
            self.assertIsNotNone(command_guard.check_bash_command(f"git add {sample}"), sample)
            self.assertIsNotNone(verify_hygiene.is_forbidden_path(sample), sample)

    def test_check_meta_reminders_consumes_meta_docs(self) -> None:
        """알림 스크립트의 문서 예산과 색인/리뷰 기록 경로가 매니페스트에서 옴"""
        budgets = dict(check_meta_reminders.doc_budgets(self.meta_docs))
        self.assertEqual(budgets["AGENTS.md"], 20 * 1024)
        self.assertEqual(
            check_meta_reminders.INDEX_REL_PATH, mm.path_for_role(self.meta_docs, "index")
        )
        self.assertEqual(
            check_meta_reminders.REVIEW_LOG_REL_PATH,
            mm.path_for_role(self.meta_docs, "review_log"),
        )


def _meta_documents(*documents: Mapping[str, object]) -> dict[str, object]:
    """실패 검사용 최소 매니페스트"""
    return {
        "documents": list(documents),
        "doc_map": {"doc": "AGENTS.md", "heading": "0.1 문서 지도"},
        "directory_budgets_kb": {"docs/policy": 30},
        "non_ascii_baseline": [],
    }


def _git_commit(root: pathlib.Path, message: str) -> str:
    """임시 저장소에 빈 커밋을 만들고 해시를 반환"""
    subprocess.run(
        mm.git_command(
            root,
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "commit",
            "--allow-empty",
            "-m",
            message,
        ),
        cwd=str(root),
        env=mm.git_env(),
        check=True,
        capture_output=True,
    )
    result = subprocess.run(
        mm.git_command(root, "rev-parse", "HEAD"),
        cwd=str(root),
        env=mm.git_env(),
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


class TestManifestFailureBranches(unittest.TestCase):
    """검사별 실패 사례를 격리 임시 저장소로 재현"""

    def test_schema_reports_unknown_role_duplicate_and_single_role(self) -> None:
        """매니페스트 구조 오류(경로 중복, 알 수 없는 역할, 단일 역할 누락)를 검출"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / "README.md", "# 문서\n")
            documents = [
                {"path": "README.md", "roles": ["user_doc", "알 수 없음"], "size_budget_kb": 1},
                {"path": "README.md", "roles": ["user_doc"], "size_budget_kb": 0},
            ]
            meta = _meta_documents(*documents)
            _write(root / "scripts" / "meta_docs.json", json.dumps(meta, ensure_ascii=False))
            problems = mm.meta_docs_schema_problems(root, mm.load_meta_docs(root))
            joined = "\n".join(problems)
            self.assertIn("문서 경로 중복", joined)
            self.assertIn("알 수 없는 역할", joined)
            self.assertIn("size_budget_kb", joined)
            self.assertIn("역할 'index' 문서는 1개여야 함", joined)

    def test_doc_map_reports_missing_and_extra_entries(self) -> None:
        """문서 지도와 doc_map 역할의 양방향 누락을 검출"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root / "AGENTS.md",
                "### 0.1 문서 지도\n- `README.md`: 개요\n- `EXTRA.md`: 추가\n\n## 1. 다음\n",
            )
            _write(root / "README.md", "# 문서\n")
            _write(root / "EXTRA.md", "# 추가\n")
            _write(root / "TODO.md", "# 할 일\n")
            meta = _meta_documents(
                {"path": "README.md", "roles": ["doc_map"], "size_budget_kb": None},
                {"path": "TODO.md", "roles": ["doc_map"], "size_budget_kb": None},
            )
            joined = "\n".join(mm.doc_map_problems(root, meta))
            self.assertIn("TODO.md: 매니페스트 doc_map 역할에만", joined)
            self.assertIn("EXTRA.md: 문서 지도에만", joined)

    def test_standing_path_reports_missing_but_allows_rule_citation(self) -> None:
        """상시 문서의 없는 경로는 실패하고 닫힌 계획 경로 규칙 인용 한 줄은 통과"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root / "AGENTS.md",
                "## 0. 절\n- `docs/missing.md` 경로\n"
                "- 코드 주석에 닫힌 계획 경로(`docs/plans/done/`)를 남기지 않음\n",
            )
            meta = _meta_documents(
                {"path": "AGENTS.md", "roles": ["standing_doc"], "size_budget_kb": None}
            )
            problems = mm.standing_path_problems(root, meta)
            self.assertEqual(len(problems), 1)
            self.assertIn("docs/missing.md", problems[0])

    def test_schema_reports_uppercase_document_path(self) -> None:
        """매니페스트 문서 경로가 실제 파일과 대소문자가 다르면 실패"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / "docs" / "user_guide.md", "# 안내\n")
            meta = _meta_documents(
                {"path": "docs/USER_GUIDE.md", "roles": ["user_doc"], "size_budget_kb": None}
            )
            joined = "\n".join(mm.meta_docs_schema_problems(root, meta))
            self.assertIn("docs/USER_GUIDE.md: 문서 파일 없음", joined)

    def test_doc_map_requires_exact_case(self) -> None:
        """문서 지도 파일 경로가 대소문자까지 달라도 실패"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / "agents.md", "### 0.1 문서 지도\n- `README.md`: 개요\n")
            meta = _meta_documents(
                {"path": "README.md", "roles": ["doc_map"], "size_budget_kb": None}
            )
            meta["doc_map"] = {"doc": "AGENTS.md", "heading": "0.1 문서 지도"}
            problems = mm.doc_map_problems(root, meta)
            self.assertTrue(any("문서 지도 파일 없음" in problem for problem in problems))

    def test_standing_path_requires_exact_case(self) -> None:
        """상시 문서의 백틱 경로가 대소문자까지 일치해야 통과"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / "docs" / "user_guide.md", "# 안내\n")
            _write(root / "AGENTS.md", "## 0. 절\n- `docs/user_guide.md` 안내\n")
            meta = _meta_documents(
                {"path": "AGENTS.md", "roles": ["standing_doc"], "size_budget_kb": None}
            )
            self.assertEqual(mm.standing_path_problems(root, meta), [])
            _write(root / "AGENTS.md", "## 0. 절\n- `docs/USER_GUIDE.md` 안내\n")
            problems = mm.standing_path_problems(root, meta)
            self.assertTrue(any("docs/USER_GUIDE.md" in problem for problem in problems))

    def test_standing_doc_path_itself_requires_exact_case(self) -> None:
        """상시 문서 자체 경로도 대소문자까지 일치해야 통과"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / "agents.md", "## 0. 절\n")
            meta = _meta_documents(
                {"path": "AGENTS.md", "roles": ["standing_doc"], "size_budget_kb": None}
            )
            self.assertEqual(
                mm.standing_path_problems(root, meta), ["AGENTS.md: 상시 문서 없음"]
            )

    def test_architecture_entry_requires_exact_case(self) -> None:
        """대표 진입점 `.py` 경로가 대소문자까지 일치해야 통과"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / "src" / "core" / "sample.py", "VALUE = 1\n")
            _write(
                root / "ARCHITECTURE.md",
                "| 패키지 | 책임 | 대표 진입점 | 의존 방향 |\n| --- | --- | --- | --- |\n"
                "| `core/` 직속 | 모델 | `sample.py` | - |\n",
            )
            _paths, problems = mm.architecture_entry_paths(root, "ARCHITECTURE.md")
            self.assertEqual(problems, [])
            _write(
                root / "ARCHITECTURE.md",
                "| 패키지 | 책임 | 대표 진입점 | 의존 방향 |\n| --- | --- | --- | --- |\n"
                "| `core/` 직속 | 모델 | `Sample.py` | - |\n",
            )
            _paths, problems = mm.architecture_entry_paths(root, "ARCHITECTURE.md")
            self.assertTrue(any("src/core/Sample.py" in problem for problem in problems))

    def test_python_version_reports_mismatch(self) -> None:
        """requires-python, Ruff, BasedPyright 버전이 다르면 실패"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root / "pyproject.toml",
                '[project]\nrequires-python = ">=3.10"\n[tool.ruff]\ntarget-version = "py311"\n'
                '[tool.basedpyright]\npythonVersion = "3.10"\n',
            )
            self.assertIn("3자 불일치", "\n".join(mm.python_version_problems(root)))

    def test_ide_settings_report_exclude_and_severity_mismatch(self) -> None:
        """vscode exclude와 진단 수준이 pyproject와 다르면 실패"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root / "pyproject.toml",
                "[tool.basedpyright]\nexclude = [\".venv\"]\ntypeCheckingMode = \"strict\"\n"
                'reportImportCycles = "error"\nreportPrivateUsage = "error"\n',
            )
            settings = {
                "python.analysis.typeCheckingMode": "strict",
                "basedpyright.analysis.typeCheckingMode": "strict",
                "python.analysis.exclude": [".venv", "x"],
                "python.analysis.diagnosticSeverityOverrides": {
                    "reportImportCycles": "none",
                    "reportPrivateUsage": "error",
                    "reportUnknown": "none",
                },
            }
            _write(root / ".vscode" / "settings.json", json.dumps(settings))
            joined = "\n".join(mm.ide_settings_problems(root))
            self.assertIn("exclude", joined)
            self.assertIn("reportImportCycles", joined)
            self.assertIn("reportPrivateUsage", joined)

    def test_user_guide_setting_counts_report_mismatch(self) -> None:
        """7.1절 코어 설정 수와 합계가 코드와 다르면 실패"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root / "docs" / "user_guide.md",
                "### 7.1. 환경 설정\n- 코어 설정 7개\n- 합친 9개 항목\n"
                "  - `일반`(2개): a\n  - `해상도 및 분석`(2개): b\n"
                "  - `판별 기준`(2개): c\n  - `인코딩`(2개): d\n\n### 7.2. 다음\n",
            )
            joined = "\n".join(mm.user_guide_setting_problems(root, 5))
            self.assertIn("코어 설정 수", joined)
            self.assertIn("합계", joined)

    def test_user_guide_presets_report_mismatch(self) -> None:
        """2.3절 열 프리셋 목록이나 순서가 코드와 다르면 실패"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root / "docs" / "user_guide.md",
                "### 2.3. 열 프리셋\n- 열 프리셋(`기본`, `전체`)\n\n### 3. 다음\n",
            )
            self.assertTrue(mm.user_guide_preset_problems(root, ["기본", "전체", "인코딩"]))

    def test_architecture_entry_reports_missing_file(self) -> None:
        """3절 표 대표 진입점 파일이 없으면 실패"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root / "ARCHITECTURE.md",
                "| 패키지 | 책임 | 대표 진입점 | 의존 방향 |\n| --- | --- | --- | --- |\n"
                "| `core/` 직속 | 모델 | `missing.py` | - |\n",
            )
            paths, problems = mm.architecture_entry_paths(root, "ARCHITECTURE.md")
            self.assertEqual(paths, ["src/core/missing.py"])
            self.assertIn("대표 진입점 없음", "\n".join(problems))

    def test_sqlite_tables_report_both_directions(self) -> None:
        """5.2절 테이블과 서비스 상수의 양방향 누락을 검출"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root / "ARCHITECTURE.md",
                "### 5.2. 테이블\n| 영역 | 테이블 (총 1개) | 키 | 모듈 |\n| --- | --- | --- | --- |\n"
                "| 캐시 | `doc_table` | k | m |\n\n### 5.3. 다음\n",
            )
            _write(root / "src" / "service" / "sample.py", 'CODE_TABLE = "code_table"\n')
            joined = "\n".join(mm.sqlite_table_problems(root, "ARCHITECTURE.md"))
            self.assertIn("doc_table", joined)
            self.assertIn("code_table", joined)

    def test_shortcut_and_skill_lists_report_mismatch(self) -> None:
        """단축키 수와 6절 스킬 목록 불일치를 검출"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(
                root / "ARCHITECTURE.md",
                "- 5종 단축키\n"
                "[.agents/skills/](.agents/skills/) 원본(`alpha`, `missing`, `sync_skills.py`)\n",
            )
            (root / ".agents" / "skills" / "alpha").mkdir(parents=True)
            (root / ".agents" / "skills" / "beta").mkdir(parents=True)
            self.assertTrue(mm.shortcut_count_problems(root, "ARCHITECTURE.md", 6))
            joined = "\n".join(mm.skill_list_problems(root, "ARCHITECTURE.md"))
            self.assertIn("missing", joined)
            self.assertIn("beta", joined)

    def test_claude_hook_reports_mode_mismatch(self) -> None:
        """설정 모드가 `command_guard.py` 지원 모드에 없고 Cline 진입점이 없으면 실패"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / "AGENTS.md", "# 규칙\n")
            _write(root / "CLAUDE.md", "@AGENTS.md\ncommand_guard.py\n`PreToolUse(Bash)`\n")
            _write(root / "scripts" / "hooks" / "command_guard.py", 'if mode == "pre-bash":\n    pass\n')
            settings = {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python scripts/hooks/command_guard.py pre-agy",
                                }
                            ],
                        }
                    ]
                }
            }
            _write(root / ".claude" / "settings.json", json.dumps(settings))
            joined = "\n".join(mm.claude_hook_problems(root))
            self.assertIn("지원 모드 누락", joined)
            self.assertIn("check_cline_payload", joined)
            self.assertIn("설정 모드 미지원", joined)

    def test_pyright_threads_report_mismatch(self) -> None:
        """pre-commit `--threads`와 `PYRIGHT_THREADS`가 다르면 실패"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / "scripts" / "hooks" / "pre-commit", "basedpyright --threads 4\n")
            _write(root / "scripts" / "check_runner.py", "PYRIGHT_THREADS: int = 6\n")
            self.assertIn("!=", "\n".join(mm.pyright_threads_problems(root)))


    def test_review_log_reports_limit_format_and_order(self) -> None:
        """완료 구간 상한, 해시 형식, 조상 단조성 위반을 검출"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / "AGENTS.md", "# 규칙\n")
            entries = "\n".join(
                f"- **완료 구간**: `abcdef{index}` ~ `abcdef{index + 1}`"
                for index in range(17)
            )
            _write(
                root / "REVIEW_LOG.md",
                entries + "\n- **완료 구간**: `abcdef1` ~ `abcdef2`, 참고 `abcde`\n",
            )
            problems = mm.review_log_problems(root, "REVIEW_LOG.md", use_git=False)
            joined = "\n".join(problems)
            self.assertIn("상한 16건 초과", joined)
            self.assertIn("해시 길이 형식 오류: abcde", joined)

    def test_review_log_reports_non_monotonic_ranges_with_git(self) -> None:
        """커밋이 실존해도 완료 구간 순서가 조상 단조성을 어기면 실패"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            subprocess.run(
                mm.git_command(root, "init"),
                cwd=str(root),
                env=mm.git_env(),
                check=True,
                capture_output=True,
            )
            first = _git_commit(root, "first")
            second = _git_commit(root, "second")
            third = _git_commit(root, "third")
            _write(
                root / "REVIEW_LOG.md",
                f"- **완료 구간**: `{first}` ~ `{third}`\n"
                f"- **완료 구간**: `{first}` ~ `{second}`\n",
            )
            joined = "\n".join(mm.review_log_problems(root, "REVIEW_LOG.md", use_git=True))
            self.assertIn("조상 단조성 오류", joined)

    def test_non_ascii_reports_only_new_or_increased_violations(self) -> None:
        """기준선에 없는 금지 문자 출현은 실패하고 기준선 이내는 통과"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            registry = {
                "forbidden_chars": [{"label": "화살표", "char": "\u2192", "codepoint": "U+2192"}]
            }
            _write(
                root / "docs" / "terminology" / "retired_terms.json",
                json.dumps(registry, ensure_ascii=False),
            )
            _write(root / "docs" / "sample.md", "화살표 \u2192 문자\n")
            self.assertTrue(mm.non_ascii_problems(root, []))
            self.assertEqual(
                mm.non_ascii_problems(
                    root, [{"path": "docs/sample.md", "label": "화살표", "count": 1}]
                ),
                [],
            )

    def test_hygiene_rules_report_schema_and_gitignore_gaps(self) -> None:
        """위생 규칙 구조 오류와 `.gitignore`가 놓친 대표 금지 경로를 검출"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            subprocess.run(
                mm.git_command(root, "init"),
                cwd=str(root),
                env=mm.git_env(),
                check=True,
                capture_output=True,
            )
            _write(root / ".gitignore", "data/\n")
            bad_rules = {"forbidden_exact_names": [], "forbidden_substrings": [], "gitignore_samples": []}
            joined = "\n".join(mm.hygiene_rules_schema_problems(root, bad_rules))
            self.assertIn("forbidden_exact_names", joined)
            self.assertIn("forbidden_substrings", joined)
            self.assertIn("gitignore_samples", joined)
            rules = {
                "forbidden_exact_names": [".env"],
                "forbidden_dir_parts": ["data"],
                "forbidden_prefixes": [".video_cache"],
                "forbidden_suffixes": [".csv"],
                "forbidden_substrings": [".sqlite3"],
                "gitignore_samples": [
                    {"path": "data/config.json", "rule": "data"},
                    {"path": "keep.env", "rule": "env"},
                ],
            }
            joined = "\n".join(mm.gitignore_ignore_problems(root, rules, use_git=True))
            self.assertIn("keep.env", joined)
            self.assertNotIn("data/config.json", joined)

    def test_staging_snapshot_gitignore_checked_without_git(self) -> None:
        """`.git` 없는 스테이징 사본에서도 격리된 `.gitignore`로 대표 금지 경로를 검사"""
        rules = mm.load_hygiene_rules(_REPO_ROOT)
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / ".gitignore", (_REPO_ROOT / ".gitignore").read_text(encoding="utf-8"))
            self.assertEqual(mm.gitignore_ignore_problems(root, rules, use_git=True), [])
            _write(root / ".gitignore", "data/\n")
            joined = "\n".join(mm.gitignore_ignore_problems(root, rules, use_git=True))
            self.assertNotIn("data/config.json", joined)
            self.assertIn(".env", joined)

    def test_non_git_gitignore_fallback_honors_negation_and_anchoring(self) -> None:
        """비Git 대체 해석이 무효화, 디렉터리 전용, 루트 고정 패턴을 구분"""
        rules = {
            "gitignore_samples": [
                {"path": "data/config.json", "rule": "data"},
                {"path": "app.log", "rule": "log"},
                {"path": "important.log", "rule": "negated"},
                {"path": "build/out.txt", "rule": "anchored"},
                {"path": "nested/build/out.txt", "rule": "anchored nested"},
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            _write(root / ".gitignore", "data/\n*.log\n!important.log\n/build/\n")
            problems = mm.gitignore_ignore_problems(root, rules, use_git=True)
            self.assertEqual(
                problems,
                [
                    "important.log: .gitignore에서 무시되지 않음",
                    "nested/build/out.txt: .gitignore에서 무시되지 않음",
                ],
            )

    def test_check_meta_reminders_reads_budget_from_manifest(self) -> None:
        """알림 스크립트의 문서 예산이 대상 사본의 `meta_docs.json`을 따름"""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            documents = [{"path": "AGENTS.md", "roles": ["user_doc"], "size_budget_kb": 1}]
            _write(
                root / "scripts" / "meta_docs.json",
                json.dumps(_meta_documents(*documents), ensure_ascii=False),
            )
            _write(root / "AGENTS.md", "a" * (1024 + 1))
            joined = "\n".join(check_meta_reminders.collect_budget_findings(root))
            self.assertIn("AGENTS.md", joined)
            _write(
                root / "scripts" / "meta_docs.json",
                json.dumps(
                    _meta_documents(
                        {"path": "AGENTS.md", "roles": ["user_doc"], "size_budget_kb": 2}
                    ),
                    ensure_ascii=False,
                ),
            )
            self.assertEqual(check_meta_reminders.collect_budget_findings(root), [])

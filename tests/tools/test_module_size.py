import contextlib
import io
import json
import pathlib
import tempfile
import unittest

from scripts.verify_module_size import (
    EXCEPTIONS_REL_PATH,
    HARD_LIMIT,
    REVIEW_GROWTH_PERCENT,
    SOFT_LIMIT,
    Exceptions,
    ExemptEntry,
    check_sizes,
    collect_module_sizes,
    collect_src_importers,
    find_fragment_warnings,
    load_exceptions,
    main,
    ratchet_frozen,
    write_exceptions,
)

from tests._repo_root import REPO_ROOT as _REPO_ROOT

_ABOVE_SOFT = SOFT_LIMIT + 10
_FROZEN_CAP = SOFT_LIMIT + 50


def _exempt(lines: int) -> ExemptEntry:
    return ExemptEntry(category="declarative-data", reason="테스트용 등록 사유", lines=lines)


class TestModuleSize(unittest.TestCase):
    """모듈 줄 수 상한, 동결 기준선, 화이트리스트 검사 단위 테스트"""

    def test_under_soft_limit_passes_silently(self) -> None:
        report = check_sizes({"src/a.py": SOFT_LIMIT}, Exceptions())
        self.assertEqual((report.failures, report.warnings, report.stale), ([], [], []))

    def test_over_soft_limit_without_entry_only_warns(self) -> None:
        report = check_sizes({"src/a.py": _ABOVE_SOFT}, Exceptions())
        self.assertEqual(report.failures, [])
        self.assertEqual(len(report.warnings), 1)

    def test_over_hard_limit_without_exempt_entry_fails(self) -> None:
        report = check_sizes({"src/a.py": HARD_LIMIT + 1}, Exceptions())
        self.assertEqual(len(report.failures), 1)

    def test_exempt_entry_bypasses_hard_limit_and_passes_at_recorded_size(self) -> None:
        over_hard = HARD_LIMIT + 300
        report = check_sizes({"src/a.py": over_hard}, Exceptions(exempt={"src/a.py": _exempt(over_hard)}))
        self.assertEqual((report.failures, report.warnings), ([], []))

    def test_exempt_growth_beyond_review_percent_warns_for_review(self) -> None:
        recorded = HARD_LIMIT + 300
        allowed = recorded * (100 + REVIEW_GROWTH_PERCENT) // 100
        exceptions = Exceptions(exempt={"src/a.py": _exempt(recorded)})
        self.assertEqual(check_sizes({"src/a.py": allowed}, exceptions).warnings, [])
        report = check_sizes({"src/a.py": allowed + 1}, exceptions)
        self.assertEqual(report.failures, [])
        self.assertEqual(len(report.warnings), 1)

    def test_frozen_growth_fails_and_equal_size_passes(self) -> None:
        exceptions = Exceptions(frozen={"src/a.py": _FROZEN_CAP})
        self.assertEqual(check_sizes({"src/a.py": _FROZEN_CAP}, exceptions).failures, [])
        self.assertEqual(len(check_sizes({"src/a.py": _FROZEN_CAP + 1}, exceptions).failures), 1)

    def test_shrunk_or_missing_registered_entries_are_reported_as_stale(self) -> None:
        exceptions = Exceptions(
            frozen={"src/a.py": _FROZEN_CAP, "src/gone.py": _FROZEN_CAP},
            exempt={"src/b.py": _exempt(_ABOVE_SOFT)},
        )
        sizes = {"src/a.py": _FROZEN_CAP - 1, "src/b.py": SOFT_LIMIT}
        report = check_sizes(sizes, exceptions)
        self.assertEqual(report.failures, [])
        self.assertEqual(len(report.stale), 3)

    def test_ratchet_lowers_drops_missing_but_never_adds_or_raises(self) -> None:
        frozen = {"src/a.py": _FROZEN_CAP, "src/b.py": _FROZEN_CAP, "src/gone.py": _FROZEN_CAP}
        sizes = {"src/a.py": _FROZEN_CAP - 1, "src/b.py": SOFT_LIMIT, "src/new.py": _ABOVE_SOFT}
        self.assertEqual(
            ratchet_frozen(sizes, frozen),
            {"src/a.py": _FROZEN_CAP - 1, "src/b.py": SOFT_LIMIT},
        )
        self.assertEqual(
            ratchet_frozen({"src/a.py": _FROZEN_CAP + 1}, {"src/a.py": _FROZEN_CAP}),
            {"src/a.py": _FROZEN_CAP},
        )

    def test_load_rejects_exempt_entry_without_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "scripts").mkdir()
            payload = {"exempt": {"src/a.py": {"category": "declarative-data", "reason": " ", "lines": 900}}}
            (root / EXCEPTIONS_REL_PATH).write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_exceptions(root)

    def test_collect_and_exceptions_roundtrip_in_temp_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "src" / "__pycache__").mkdir(parents=True)
            (root / "scripts").mkdir()
            (root / "src" / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
            (root / "src" / "__pycache__" / "skip.py").write_text("z = 3\n", encoding="utf-8")

            self.assertEqual(collect_module_sizes(root), {"src/a.py": 2})
            self.assertEqual(load_exceptions(root), Exceptions())

            saved = Exceptions(frozen={"src/z.py": _FROZEN_CAP}, exempt={"src/a.py": _exempt(2)})
            write_exceptions(root, saved)
            self.assertEqual(load_exceptions(root), saved)

    def test_repository_modules_respect_limits_and_exceptions(self) -> None:
        report = check_sizes(collect_module_sizes(_REPO_ROOT), load_exceptions(_REPO_ROOT))
        self.assertEqual(report.failures, [], EXCEPTIONS_REL_PATH)


class TestFragmentWarnings(unittest.TestCase):
    """src/ 호출자 그래프 기반 미세 파편/미참조 소프트 경고 테스트"""

    def _write(self, root: pathlib.Path, rel: str, text: str) -> None:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def _warnings(self, root: pathlib.Path, *entry: str) -> list[str]:
        return find_fragment_warnings(root, Exceptions(), entry_modules=tuple(entry))

    def test_absolute_import_counts_single_caller_fragment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/target.py", "VALUE = 1\n")
            self._write(root, "src/consumer.py", "import src.target\n")
            warnings = self._warnings(root)
            self.assertTrue(any("src/target.py" in w and "1곳" in w for w in warnings), warnings)

    def test_relative_import_counts_caller(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/pkg/__init__.py", "")
            self._write(root, "src/pkg/target.py", "VALUE = 1\n")
            self._write(root, "src/pkg/consumer.py", "from . import target\n")
            warnings = self._warnings(root)
            self.assertTrue(any("src/pkg/target.py" in w and "1곳" in w for w in warnings), warnings)

    def test_from_package_import_submodule_counts_submodule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/pkg/__init__.py", "")
            self._write(root, "src/pkg/sub.py", "VALUE = 1\n")
            self._write(root, "src/consumer.py", "from src.pkg import sub\n")
            warnings = self._warnings(root)
            self.assertTrue(any("src/pkg/sub.py" in w and "1곳" in w for w in warnings), warnings)

    def test_zero_caller_reported_regardless_of_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/small.py", "VALUE = 1\n")
            self._write(root, "src/big.py", "VALUE = 1\n" * 200)
            warnings = self._warnings(root)
            self.assertTrue(any("src/small.py" in w and "0곳" in w for w in warnings), warnings)
            self.assertTrue(any("src/big.py" in w and "0곳" in w for w in warnings), warnings)

    def test_reexported_symbol_is_not_counted_as_init_caller(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            # - 패키지 __init__이 재수출만 하고 아무도 쓰지 않으면 정의 모듈은 미참조
            self._write(root, "src/pkg/__init__.py", "from .impl import VALUE\n")
            self._write(root, "src/pkg/impl.py", "VALUE = 1\n")
            warnings = self._warnings(root)
            self.assertTrue(any("src/pkg/impl.py" in w and "0곳" in w for w in warnings), warnings)

    def test_reexport_only_with_all_entry_is_not_counted_as_init_caller(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            # - 임포트와 __all__ 항목만 있는 순수 재수출은 호출이 아님
            self._write(
                root,
                "src/pkg/__init__.py",
                'from .impl import VALUE\n\n__all__ = ["VALUE"]\n',
            )
            self._write(root, "src/pkg/impl.py", "VALUE = 1\n")
            warnings = self._warnings(root)
            self.assertTrue(any("src/pkg/impl.py" in w and "0곳" in w for w in warnings), warnings)

    def test_init_function_body_use_counts_as_caller(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            # - __init__.py가 임포트한 이름을 함수 본문에서 쓰면 그 정의 모듈의 호출자
            self._write(
                root,
                "src/pkg/__init__.py",
                "from .impl import VALUE\n\n\ndef use() -> int:\n    return VALUE\n",
            )
            self._write(root, "src/pkg/impl.py", "VALUE = 1\n")
            warnings = self._warnings(root)
            self.assertTrue(any("src/pkg/impl.py" in w and "1곳" in w for w in warnings), warnings)

    def test_init_executed_statement_use_counts_as_caller(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/pkg/__init__.py", "from .impl import VALUE\n\nRESULT = VALUE + 1\n")
            self._write(root, "src/pkg/impl.py", "VALUE = 1\n")
            warnings = self._warnings(root)
            self.assertTrue(any("src/pkg/impl.py" in w and "1곳" in w for w in warnings), warnings)

    def test_init_body_use_keeps_reexport_attribution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            # - __init__ 본문 사용은 정의 모듈 호출로 남고, 소비자 재수출 임포트도 그대로 귀속
            self._write(
                root,
                "src/pkg/__init__.py",
                "from .impl import VALUE\n\n\ndef use() -> int:\n    return VALUE\n",
            )
            self._write(root, "src/pkg/impl.py", "VALUE = 1\n")
            self._write(root, "src/gui/consumer.py", "from src.pkg import VALUE\n")
            importers = collect_src_importers(root)
            self.assertEqual(
                importers.get("src/pkg/impl.py"),
                {"src/pkg/__init__.py", "src/gui/consumer.py"},
            )

    def test_cross_layer_single_caller_is_not_a_fragment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            # - core 모듈의 단일 호출자가 gui 계층이면 3계층 경계의 정상 분리
            self._write(root, "src/core/fragment.py", "VALUE = 1\n")
            self._write(root, "src/gui/consumer.py", "import src.core.fragment\n")
            warnings = self._warnings(root)
            self.assertFalse(any("src/core/fragment.py" in w for w in warnings), warnings)

    def test_same_layer_single_caller_is_still_a_fragment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/core/fragment.py", "VALUE = 1\n")
            self._write(root, "src/core/consumer.py", "import src.core.fragment\n")
            warnings = self._warnings(root)
            self.assertTrue(any("src/core/fragment.py" in w and "1곳" in w for w in warnings), warnings)

    def test_cross_layer_does_not_hide_zero_caller_modules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/core/orphan.py", "VALUE = 1\n")
            self._write(root, "src/gui/consumer.py", "VALUE = 1\n")
            warnings = self._warnings(root)
            self.assertTrue(any("src/core/orphan.py" in w and "0곳" in w for w in warnings), warnings)

    def test_symbol_imported_through_package_counts_consumers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/pkg/__init__.py", "from .impl import VALUE\n")
            self._write(root, "src/pkg/impl.py", "VALUE = 1\n")
            self._write(root, "src/a.py", "from src.pkg import VALUE\n")
            self._write(root, "src/b.py", "from src.pkg import VALUE\n")
            warnings = self._warnings(root)
            self.assertFalse(any("src/pkg/impl.py" in w for w in warnings), warnings)

    def test_reexport_hops_resolve_to_defining_module(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            # - 두 단계 재수출(pkg -> sub -> impl)을 정의 모듈까지 따라감
            self._write(root, "src/pkg/__init__.py", "from .sub import VALUE\n")
            self._write(root, "src/pkg/sub/__init__.py", "from .impl import VALUE\n")
            self._write(root, "src/pkg/sub/impl.py", "VALUE = 1\n")
            self._write(root, "src/a.py", "from src.pkg import VALUE\n")
            self._write(root, "src/b.py", "from src.pkg import VALUE\n")
            warnings = self._warnings(root)
            self.assertFalse(any("src/pkg/sub/impl.py" in w for w in warnings), warnings)

    def test_single_caller_above_fragment_limit_is_not_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/big_target.py", "VALUE = 1\n" * 100)
            self._write(root, "src/consumer.py", "import src.big_target\n")
            warnings = self._warnings(root)
            self.assertFalse(any("src/big_target.py" in w for w in warnings), warnings)

    def test_exclusions_skip_init_main_entry_and_exempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/__init__.py", "")
            self._write(root, "src/pkg/__main__.py", "VALUE = 1\n")
            self._write(root, "src/app_entry.py", "VALUE = 1\n")
            self._write(root, "src/exempted.py", "VALUE = 1\n")
            warnings = find_fragment_warnings(
                root,
                Exceptions(exempt={"src/exempted.py": _exempt(1)}),
                entry_modules=("src/app_entry.py",),
            )
            joined = "\n".join(warnings)
            for excluded in ("src/__init__.py", "src/pkg/__main__.py", "src/app_entry.py", "src/exempted.py"):
                self.assertNotIn(excluded, joined)

    def test_main_exit_code_zero_with_fragment_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self._write(root, "src/only.py", "VALUE = 1\n")
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                exit_code = main([], repo_root=root)
            self.assertEqual(exit_code, 0)
            self.assertIn("module-fragment WARN", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()

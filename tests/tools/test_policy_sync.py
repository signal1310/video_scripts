"""docs/policy/contracts.json 기반 정책 문서와 코드 계약 대조 테스트

- 값은 JSON에 복제하지 않고 문서 표의 값 열과 실제 코드 모듈을 직접 비교
- 표의 4열 실측 근거나 과거 실측 수치는 읽지 않아 그 값이 바뀌어도 통과
- 순서/키별 값, 경계 숫자, 활성 인코더 행 집합이 어긋나면 실패로 보고
"""

from __future__ import annotations

import importlib
import json
import math
import pathlib
import re
import unittest
from collections.abc import Mapping, Sequence
from types import ModuleType
from typing import Any
from unittest import mock

from tests._repo_root import REPO_ROOT as _REPO_ROOT
from tests.tools._doc_helpers import (
    Table,
    anchored_text,
    code_spans,
    criteria_compare_operators,
    criteria_tune_coverage_uses_mult,
    evaluate_constant_row,
    exists_exact_case,
    find_section,
    find_single_row,
    find_table,
    format_assignment,
    function_returns,
    missing_numbers,
    operator_segments,
    percent_values,
    policy_anchor_problems,
    reason_review_problems,
    reference_code_problems,
    strip_ticks,
    token_present,
)

_CONTRACTS_PATH = _REPO_ROOT / "docs" / "policy" / "contracts.json"
_KNOWN_KINDS = {
    "constant-table",
    "section-tokens",
    "verdict-table",
    "codec-weights",
    "resolution-tier-table",
    "function-sets",
    "encoder-table",
}
_MODULE_CACHE: dict[str, ModuleType] = {}

_BASE_KEYS = {"id", "kind", "policy_doc"}
_KIND_KEYS: dict[str, set[str]] = {
    "constant-table": {"section", "table_headers", "key_column", "value_column", "rows"},
    "section-tokens": {"section", "checks"},
    "verdict-table": {
        "section",
        "table_headers",
        "module",
        "function",
        "verdict_column",
        "reason_column",
        "threshold_checks",
    },
    "codec-weights": {
        "section",
        "table_headers",
        "alias_column",
        "weight_column",
        "module",
        "groups_symbol",
        "static_map_symbol",
        "config_module",
        "config_class",
        "config_method",
    },
    "resolution-tier-table": {
        "section",
        "table_headers",
        "module",
        "symbol",
        "key_column",
        "box_column",
        "bitrate_column",
    },
    "function-sets": {
        "section",
        "table_headers",
        "module",
        "function",
        "key_column",
        "value_column",
        "rows",
    },
    "encoder-table": {
        "section",
        "table_headers",
        "module",
        "symbol",
        "available_symbol",
        "key_column",
        "quality_column",
        "args_column",
        "profile_column",
    },
}

# - 계약 JSON에서 빠지면 그 문서 구간의 대조가 통째로 사라지므로 필수 항목으로 고정
_REQUIRED_CONTRACTS: dict[str, set[str]] = {
    "calibration-constant-summary": {
        "BASELINE_CQ_DEFAULT / MIN / MAX",
        "PROTECT_CQ_ABSOLUTE_MAX",
        "ENCODER_QUALITY_BITRATE_K, QUALITY_BITRATE_K",
        "ENCODER_QUALITY_MAPPINGS",
        "ENCODER_SIZE_FACTORS (E)",
        "TEN_BIT_OUTPUT_SIZE_FACTORS",
        "DEFAULT_SCALE_ALGORITHM, MIN_DOWNSCALE_AREA_RATIO",
        "AUTO_JOBS_HARDWARE / CPU",
        "EARLY_STOP_MIN_PROGRESS / MARGIN / RECHECK_SEC",
        "ROUNDTRIP_VMAF_THRESHOLD / SSIM_THRESHOLD, FOUR_K_MIN_LONG_SIDE, SSIM_DB_MAX",
    },
    "calibration-bdrate-constants": {"MIN_POINTS", "MIN_OVERLAP_RATIO", "TRAPEZOIDS"},
    "calibration-decide-order": {
        "min_tune_coverage",
        "min_bd_gain",
        "holdout_bad_bd",
        "holdout_bad_count",
        "time_ratio_max",
        "time_ratio_split",
        "strong_gain",
        "aux_bad_bd",
        "cambi_bad",
        "low5_bad",
    },
    "evaluation-downscale-guard": {"MIN_DOWNSCALE_AREA_RATIO"},
    "evaluation-codec-weights": set(),
    "evaluation-resolution-tiers": set(),
    "evaluation-exception-allowlist": {"영상 속성", "함수", "문자열 메서드"},
    "encoding-active-encoders": set(),
    "validation-constants": {
        "PYRIGHT_THREADS, SHARD_CORE_DIVISOR",
        "MAX_TESTS_PER_WORKER, DEFAULT_TIMES, DEFAULT_LOAD",
        "SOFT_LIMIT, HARD_LIMIT, REVIEW_GROWTH_PERCENT",
        "FRAGMENT_SOFT_LINE_LIMIT, FRAGMENT_MAX_CALLERS",
        "REVIEW_COMMIT_THRESHOLD, LONG_LINE_BYTES, REVIEW_LINE_THRESHOLD, REVIEW_GROWTH_LINES",
    },
}


def _load_contracts() -> list[dict[str, Any]]:
    """contracts.json을 읽어 계약 목록 반환하며 형식이 어긋난 항목은 건너뛰지 않고 실패"""
    data: object = json.loads(_CONTRACTS_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("contracts.json 최상위는 객체여야 함")
    contracts = data.get("contracts")
    if not isinstance(contracts, list):
        raise ValueError("contracts.json의 contracts는 배열이어야 함")
    items: list[dict[str, Any]] = []
    for index, item in enumerate(contracts):
        if not isinstance(item, dict):
            raise ValueError(f"contracts[{index}]가 객체가 아님")
        items.append(item)
    return items


def _contracts_of(kind: str) -> list[dict[str, Any]]:
    """특정 종류의 계약만 반환"""
    return [contract for contract in _load_contracts() if contract.get("kind") == kind]


def _declared_keys(contract: Mapping[str, Any]) -> set[str]:
    """계약이 선언한 행 키나 검사 심볼 집합"""
    kind = contract.get("kind")
    if kind in {"constant-table", "function-sets"}:
        return {str(row["row_key"]) for row in contract.get("rows", [])}
    if kind == "section-tokens":
        symbols: set[str] = set()
        for check in contract.get("checks", []):
            if check.get("format") == "ordered":
                symbols.update(str(entry["symbol"]) for entry in check["symbols"])
            else:
                symbols.add(str(check["symbol"]))
        return symbols
    if kind == "verdict-table":
        return {str(check["symbol"]) for check in contract.get("threshold_checks", [])}
    return set()


def _module(dotted: str) -> ModuleType:
    """모듈 점 경로를 임포트(캐시)"""
    if dotted not in _MODULE_CACHE:
        _MODULE_CACHE[dotted] = importlib.import_module(dotted)
    return _MODULE_CACHE[dotted]


def _resolve(module_name: str, symbol: str) -> Any:
    """모듈에서 심볼 값을 반환"""
    return getattr(_module(module_name), symbol)


def _read_doc(rel_path: str) -> str:
    """정책 문서 텍스트 읽기(대소문자까지 일치하는 경로만)"""
    if not exists_exact_case(_REPO_ROOT, rel_path):
        raise ValueError(f"{rel_path}: 대소문자까지 일치하는 문서 경로가 없음")
    return (_REPO_ROOT / rel_path).read_text(encoding="utf-8")


def _module_path(module_name: str) -> pathlib.Path:
    """모듈 점 경로에 대응하는 저장소 파일 경로"""
    return _REPO_ROOT / (module_name.replace(".", "/") + ".py")


def _locate(contract: Mapping[str, Any]) -> tuple[str, Table]:
    """계약의 문서와 표를 찾고 실패 시 계약 id와 문서 경로를 포함해 보고"""
    doc_path = str(contract["policy_doc"])
    contract_id = str(contract.get("id"))
    try:
        body, first_line = find_section(_read_doc(doc_path), str(contract["section"]))
    except ValueError as exc:
        raise ValueError(f"{contract_id} {doc_path}: {exc}") from exc
    headers = [str(header) for header in contract["table_headers"]]
    try:
        return doc_path, find_table(body, first_line, headers)
    except ValueError as exc:
        raise ValueError(f"{contract_id} {doc_path}: {exc}") from exc


class TestPolicyContractsStructure(unittest.TestCase):
    """contracts.json 구조와 선언된 모듈/심볼 해석 가능성 검증"""

    def test_contract_ids_unique_and_kinds_known(self) -> None:
        contract_ids = [str(contract.get("id")) for contract in _load_contracts()]
        self.assertEqual(len(contract_ids), len(set(contract_ids)), "contracts.json 계약 id 중복")
        for contract in _load_contracts():
            self.assertIn(
                contract.get("kind"), _KNOWN_KINDS, f"{contract.get('id')}: 알 수 없는 kind"
            )

    def test_required_contracts_and_items_present(self) -> None:
        contracts = {str(contract.get("id")): contract for contract in _load_contracts()}
        problems: list[str] = []
        for contract_id, required in _REQUIRED_CONTRACTS.items():
            contract = contracts.get(contract_id)
            if contract is None:
                problems.append(f"{_CONTRACTS_PATH.name}: 필수 계약 누락 '{contract_id}'")
                continue
            missing = required - _declared_keys(contract)
            if missing:
                problems.append(f"{contract_id}: 필수 항목 누락 {sorted(missing)}")
            if contract_id == "calibration-constants":
                declared_symbols: set[str] = set()
                for row in contract.get("rows", []):
                    for check in row.get("checks", []):
                        if "symbol" in check:
                            declared_symbols.add(str(check["symbol"]))
                        for nested in check.get("symbols", []):
                            declared_symbols.add(str(nested["symbol"]))
                for required_sym in ("DEFAULT_SCALE_ALGORITHM", "MIN_DOWNSCALE_AREA_RATIO"):
                    if required_sym not in declared_symbols:
                        problems.append(f"{contract_id}: 필수 심볼 누락 '{required_sym}'")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_contracts_have_required_fields(self) -> None:
        problems: list[str] = []
        for contract in _load_contracts():
            contract_id = str(contract.get("id"))
            kind = str(contract.get("kind"))
            required = {*_BASE_KEYS, *_KIND_KEYS.get(kind, set())}
            missing = required - set(contract)
            if missing:
                problems.append(f"{contract_id}: 필드 누락 {sorted(missing)}")
            if kind in {"constant-table", "section-tokens", "verdict-table", "function-sets"} and not (
                _declared_keys(contract)
            ):
                problems.append(f"{contract_id}: 검사 항목 없음")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_contract_paths_match_exact_case(self) -> None:
        """contracts.json의 정책 문서와 코드 모듈 경로가 대소문자까지 일치"""
        problems: list[str] = []
        for contract in _load_contracts():
            contract_id = str(contract.get("id"))
            doc_path = str(contract.get("policy_doc"))
            if not exists_exact_case(_REPO_ROOT, doc_path):
                problems.append(f"{contract_id}: 정책 문서 경로 불일치 {doc_path}")
            modules = [str(contract[key]) for key in ("module", "config_module") if key in contract]
            for check in contract.get("checks", []):
                entries = check["symbols"] if check.get("format") == "ordered" else [check]
                modules.extend(str(entry["module"]) for entry in entries if "module" in entry)
            for module in modules:
                rel_path = module.replace(".", "/") + ".py"
                if not exists_exact_case(_REPO_ROOT, rel_path):
                    problems.append(f"{contract_id}: 모듈 경로 불일치 {rel_path}")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_declared_modules_and_symbols_resolve(self) -> None:
        missing: list[str] = []
        for contract in _load_contracts():
            kind = contract.get("kind")
            for check in contract.get("checks", []):
                entries = check["symbols"] if check.get("format") == "ordered" else [check]
                for entry in entries:
                    try:
                        _resolve(str(entry["module"]), str(entry["symbol"]))
                    except (ImportError, AttributeError, KeyError) as exc:
                        missing.append(
                            f"{contract.get('id')}: {entry['module']}.{entry['symbol']} ({exc})"
                        )
            for key in ("module", "config_module"):
                if key in contract:
                    try:
                        _module(str(contract[key]))
                    except ImportError as exc:
                        missing.append(f"{contract.get('id')}: {contract[key]} ({exc})")
            if kind == "verdict-table":
                _resolve(str(contract["module"]), "Criteria")
            elif kind == "resolution-tier-table":
                _resolve(str(contract["module"]), str(contract["symbol"]))
            elif kind == "function-sets":
                _resolve(str(contract["module"]), str(contract["function"]))
            elif kind == "encoder-table":
                _resolve(str(contract["module"]), str(contract["symbol"]))
                _resolve(str(contract["module"]), str(contract["available_symbol"]))
            elif kind == "codec-weights":
                _resolve(str(contract["module"]), str(contract["static_map_symbol"]))
        self.assertEqual(missing, [], "\n".join(missing))



class TestPolicyConstantTables(unittest.TestCase):
    """상수 표의 값 열(3열)이 실제 코드 상수와 순서/키 대응까지 맞는지 검증"""

    def test_constant_summary_matches_code(self) -> None:
        contracts = _contracts_of("constant-table")
        self.assertTrue(contracts, "constant-table 계약이 없음")
        for contract in contracts:
            doc_path, table = _locate(contract)
            contract_id = str(contract["id"])
            key_column = int(contract["key_column"])
            value_column = int(contract["value_column"])
            problems: list[str] = []
            for row_spec in contract["rows"]:
                row = find_single_row(
                    problems, table, key_column, str(row_spec["row_key"]), doc_path, contract_id
                )
                if row is None:
                    continue
                for problem in evaluate_constant_row(
                    row.cells, value_column, row_spec["checks"], _resolve
                ):
                    problems.append(f"{doc_path}:{row.line_no} '{row_spec['row_key']}' {problem}")
            self.assertEqual(problems, [], "\n".join(problems))


class TestPolicySectionTokens(unittest.TestCase):
    """절 문장 안의 상수 대입/퍼센트 표기가 코드와 경계까지 맞는지 검증"""

    def test_section_tokens_match_code(self) -> None:
        contracts = _contracts_of("section-tokens")
        self.assertTrue(contracts, "section-tokens 계약이 없음")
        for contract in contracts:
            doc_path = str(contract["policy_doc"])
            contract_id = str(contract["id"])
            try:
                body, first_line = find_section(_read_doc(doc_path), str(contract["section"]))
            except ValueError as exc:
                raise ValueError(f"{contract_id} {doc_path}: {exc}") from exc
            problems: list[str] = []
            for check in contract["checks"]:
                symbol = str(check["symbol"])
                value = _resolve(str(check["module"]), symbol)
                fmt = str(check["format"])
                anchored = anchored_text(body, first_line, check.get("sentence"))
                if anchored is None:
                    problems.append(
                        f"{doc_path} ({contract_id}) {symbol}: 문장 '{check.get('sentence')}' 없음"
                    )
                    continue
                text, line_no = anchored
                if fmt == "assignment":
                    token = format_assignment(symbol, value)
                    if not token_present(text, token):
                        problems.append(f"{doc_path}:{line_no} {symbol}: '{token}' 표기 없음")
                elif fmt == "percent":
                    expected = round(float(value) * 100)
                    found = percent_values(text)
                    if not found or any(item != expected for item in found):
                        problems.append(
                            f"{doc_path}:{line_no} {symbol}: 퍼센트 표기 {found} != {expected}%"
                        )
                else:
                    problems.append(f"{doc_path} ({contract_id}) {symbol}: 알 수 없는 형식 '{fmt}'")
            self.assertEqual(problems, [], "\n".join(problems))



class TestPolicyVerdictTable(unittest.TestCase):
    """채택 판정 순서 표의 판정/사유 코드와 조건(연산자, 임계값, 표본 수)을 decide 코드와 대조"""

    def test_decide_order_and_thresholds_match_code(self) -> None:
        contracts = _contracts_of("verdict-table")
        self.assertTrue(contracts, "verdict-table 계약이 없음")
        for contract in contracts:
            doc_path, table = _locate(contract)
            contract_id = str(contract["id"])
            module_name = str(contract["module"])
            function_name = str(contract["function"])
            source = _module_path(module_name).read_text(encoding="utf-8")
            returns = function_returns(source, function_name)
            verdict_column = int(contract["verdict_column"])
            reason_column = int(contract["reason_column"])
            problems: list[str] = []
            if len(table.rows) != len(returns):
                problems.append(
                    f"{doc_path} ({contract_id}): 판정 행 {len(table.rows)}개"
                    f" != {function_name} 반환 {len(returns)}개"
                )
            for row, declared in zip(table.rows, returns, strict=False):
                row_key = strip_ticks(row.cells[0])
                doc_verdict = strip_ticks(row.cells[verdict_column])
                doc_reason = strip_ticks(row.cells[reason_column])
                if doc_verdict != declared[0]:
                    problems.append(
                        f"{doc_path}:{row.line_no} '{row_key}' 판정 '{doc_verdict}'"
                        f" != 코드 '{declared[0]}'"
                    )
                if doc_reason != declared[1]:
                    problems.append(
                        f"{doc_path}:{row.line_no} '{row_key}' 사유 '{doc_reason}'"
                        f" != 코드 '{declared[1]}'"
                    )
            declared_symbols = {str(check["symbol"]) for check in contract["threshold_checks"]}
            code_symbols = set(re.findall(r"criteria\.(\w+)", source))
            if declared_symbols != code_symbols:
                problems.append(
                    f"{doc_path} ({contract_id}) {module_name}: 코드 기준 기호 {sorted(code_symbols)}"
                    f" != 계약 {sorted(declared_symbols)}"
                )
            criteria = _resolve(module_name, "Criteria")()
            code_ops = criteria_compare_operators(source)
            if not criteria_tune_coverage_uses_mult(source, function_name):
                problems.append(
                    f"{doc_path} ({contract_id}) {module_name}:"
                    f" {function_name}의 min_tune_coverage * assigned 비교식 없음"
                )
            for check in contract["threshold_checks"]:
                row_key = str(check["row_key"])
                row = find_single_row(problems, table, 0, row_key, doc_path, contract_id)
                if row is None:
                    continue
                symbol = str(check["symbol"])
                operator = str(check["operator"])
                expected_code_op = ">" if row_key == "6" and symbol == "strong_gain" and operator == "<=" else operator
                actual_ops = code_ops.get(symbol, [])
                if set(actual_ops) != {expected_code_op}:
                    problems.append(
                        f"{doc_path}:{row.line_no} '{row_key}' ({symbol}): 코드 비교 연산자 "
                        f"{actual_ops} != ['{expected_code_op}']"
                    )
                value = float(getattr(criteria, symbol))
                label = f"{doc_path}:{row.line_no} '{row_key}' ({symbol} {operator} {value:g})"
                segments = operator_segments(row.cells[int(check["column"])], operator)
                if not segments:
                    problems.append(f"{label}: 연산자 '{operator}' 표기 없음")
                elif not any(not missing_numbers(segment, [value]) for segment in segments):
                    problems.append(f"{label}: 임계값 {value:g} 표기 없음")
            self.assertEqual(problems, [], "\n".join(problems))



class TestPolicyCodecWeights(unittest.TestCase):
    """코덱 가중치 표가 코드의 별칭 집합과 가중치에 양방향으로 정확히 맞는지 검증"""

    def test_codec_weights_match_code(self) -> None:
        contracts = _contracts_of("codec-weights")
        self.assertTrue(contracts, "codec-weights 계약이 없음")
        for contract in contracts:
            doc_path, table = _locate(contract)
            contract_id = str(contract["id"])
            alias_column = int(contract["alias_column"])
            weight_column = int(contract["weight_column"])
            config_class = _resolve(str(contract["config_module"]), str(contract["config_class"]))
            get_weight = getattr(config_class(), str(contract["config_method"]))
            groups = _resolve(str(contract["module"]), str(contract["groups_symbol"]))
            static = _resolve(str(contract["module"]), str(contract["static_map_symbol"]))
            expected: dict[str, float] = {}
            for aliases in groups.values():
                for alias in aliases:
                    expected[str(alias)] = float(get_weight(str(alias)))
            for alias, weight in static.items():
                expected[str(alias)] = float(weight)
            problems: list[str] = []
            documented: dict[str, tuple[float, int]] = {}
            for row in table.rows:
                aliases = code_spans(row.cells[alias_column])
                if not aliases:
                    problems.append(f"{doc_path}:{row.line_no} ({contract_id}) 코덱 목록 없음")
                    continue
                try:
                    doc_weight = float(strip_ticks(row.cells[weight_column]))
                except ValueError:
                    problems.append(f"{doc_path}:{row.line_no} ({contract_id}) 가중치 해석 불가")
                    continue
                for alias in aliases:
                    if alias in documented:
                        problems.append(
                            f"{doc_path}:{row.line_no} ({contract_id}) 코덱 중복 '{alias}'"
                        )
                        continue
                    documented[alias] = (doc_weight, row.line_no)
            for alias in sorted(set(documented) - set(expected)):
                problems.append(f"{doc_path} ({contract_id}): 문서에만 있는 별칭 '{alias}'")
            for alias in sorted(set(expected) - set(documented)):
                problems.append(f"{doc_path} ({contract_id}): 코드 별칭 '{alias}' 표 누락")
            for alias, (doc_weight, line_no) in documented.items():
                if alias not in expected:
                    continue
                if not math.isclose(expected[alias], doc_weight, rel_tol=1e-9, abs_tol=1e-12):
                    problems.append(
                        f"{doc_path}:{line_no} ({contract_id}) '{alias}':"
                        f" 문서 {doc_weight:g} != 코드 {expected[alias]:g}"
                    )
            self.assertEqual(problems, [], "\n".join(problems))



class TestPolicyResolutionTiers(unittest.TestCase):
    """해상도 규격 표의 박스/최대 비트레이트가 RESOLUTION_TIERS와 맞는지 검증"""

    def test_resolution_tiers_match_code(self) -> None:
        contracts = _contracts_of("resolution-tier-table")
        self.assertTrue(contracts, "resolution-tier-table 계약이 없음")
        for contract in contracts:
            doc_path, table = _locate(contract)
            contract_id = str(contract["id"])
            symbol = str(contract["symbol"])
            key_column = int(contract["key_column"])
            box_column = int(contract["box_column"])
            bitrate_column = int(contract["bitrate_column"])
            tiers = _resolve(str(contract["module"]), symbol)
            code_rows = {
                str(tier.display): (
                    f"{tier.long_side}x{tier.short_side}",
                    int(tier.max_bitrate_kbps),
                )
                for tier in tiers
            }
            problems: list[str] = []
            documented: list[str] = []
            for row in table.rows:
                key = strip_ticks(row.cells[key_column])
                documented.append(key)
                label = f"{doc_path}:{row.line_no} '{key}' ({symbol})"
                if key not in code_rows:
                    problems.append(f"{label}: 알 수 없는 규격")
                    continue
                box, bitrate = code_rows[key]
                if strip_ticks(row.cells[box_column]) != box:
                    problems.append(f"{label}: 박스 '{box}' 불일치")
                if missing_numbers(row.cells[bitrate_column], [float(bitrate)]):
                    problems.append(f"{label}: 최대 비트레이트 {bitrate} 누락")
            if len(documented) != len(set(documented)):
                problems.append(f"{doc_path} ({contract_id}) {symbol}: 규격 행 중복")
            for key in code_rows:
                if key not in documented:
                    problems.append(f"{doc_path} ({contract_id}) {symbol}: 규격 '{key}' 표 누락")
            self.assertEqual(problems, [], "\n".join(problems))


class TestPolicyFunctionSets(unittest.TestCase):
    """예외 규칙 허용 표의 집합이 exception_rules 기준 정의와 맞는지 검증"""

    def test_exception_allowlist_matches_code(self) -> None:
        contracts = _contracts_of("function-sets")
        self.assertTrue(contracts, "function-sets 계약이 없음")
        for contract in contracts:
            doc_path, table = _locate(contract)
            contract_id = str(contract["id"])
            function_name = str(contract["function"])
            key_column = int(contract["key_column"])
            value_column = int(contract["value_column"])
            reference = _resolve(str(contract["module"]), function_name)()
            problems: list[str] = []
            for row_spec in contract["rows"]:
                row_key = str(row_spec["row_key"])
                row = find_single_row(problems, table, key_column, row_key, doc_path, contract_id)
                if row is None:
                    continue
                expected = set(reference[int(row_spec["result_index"])])
                documented = set(code_spans(row.cells[value_column]))
                if documented != expected:
                    problems.append(
                        f"{doc_path}:{row.line_no} '{row_key}' ({function_name}):"
                        f" 문서에만 {sorted(documented - expected)},"
                        f" 코드에만 {sorted(expected - documented)}"
                    )
            self.assertEqual(problems, [], "\n".join(problems))



class TestPolicyEncoderTable(unittest.TestCase):
    """활성 인코더 표의 행 집합과 필드가 encoder_specs와 토큰 단위로 맞는지 검증"""

    def test_active_encoders_match_code(self) -> None:
        contracts = _contracts_of("encoder-table")
        self.assertTrue(contracts, "encoder-table 계약이 없음")
        for contract in contracts:
            doc_path, table = _locate(contract)
            contract_id = str(contract["id"])
            key_column = int(contract["key_column"])
            specs = _resolve(str(contract["module"]), str(contract["symbol"]))
            available = set(_resolve(str(contract["module"]), str(contract["available_symbol"])))
            problems: list[str] = []
            rows_by_name: dict[str, list[Any]] = {}
            for row in table.rows:
                spans = code_spans(row.cells[key_column])
                if len(spans) != 1:
                    problems.append(
                        f"{doc_path}:{row.line_no} ({contract_id}) 인코더 키 셀 코드 이름"
                        f" {spans} 하나가 아님"
                    )
                    continue
                rows_by_name.setdefault(spans[0], []).append(row)
            documented = set(rows_by_name)
            for name in sorted(documented - available):
                problems.append(f"{doc_path} ({contract_id}): 활성 목록에 없는 인코더 '{name}'")
            for name in sorted(available - documented):
                problems.append(f"{doc_path} ({contract_id}): 활성 인코더 '{name}' 행 누락")
            for spec in specs:
                if not spec.available:
                    continue
                rows = rows_by_name.get(spec.name, [])
                if len(rows) != 1:
                    problems.append(
                        f"{doc_path} ({contract_id}): 인코더 '{spec.name}' 행 {len(rows)}개"
                    )
                    continue
                problems.extend(
                    _encoder_row_problems(
                        rows[0],
                        spec,
                        doc_path,
                        contract_id,
                        int(contract["quality_column"]),
                        int(contract["args_column"]),
                        int(contract["profile_column"]),
                    )
                )
            self.assertEqual(problems, [], "\n".join(problems))


def _encoder_row_problems(
    row: Any,
    spec: Any,
    doc_path: str,
    contract_id: str,
    quality_column: int,
    args_column: int,
    profile_column: int,
) -> list[str]:
    """인코더 한 행의 품질 옵션, 범위, 기본 인자, 10비트 프로필 문제 목록"""
    problems: list[str] = []
    label = f"{doc_path}:{row.line_no} '{spec.name}' ({contract_id})"
    quality_cell = strip_ticks(row.cells[quality_column])
    if spec.quality_option is None or spec.quality_option not in code_spans(
        row.cells[quality_column]
    ):
        problems.append(f"{label}: 품질 옵션 {spec.quality_option} 표기 없음")
    for bound in (float(spec.quality_min), float(spec.quality_max)):
        if missing_numbers(quality_cell, [bound]):
            problems.append(f"{label}: 품질 범위 값 {bound:g} 표기 없음")
    scale_word = "정수" if spec.integer_scale else "소수"
    if scale_word not in quality_cell:
        problems.append(f"{label}: 척도 표기 '{scale_word}' 없음")
    expected_tokens = list(spec.base_args)
    if spec.profile is not None:
        expected_tokens.extend(["-profile:v", spec.profile])
    doc_tokens = strip_ticks(row.cells[args_column]).split()
    valid_orders = [expected_tokens]
    if spec.profile is not None and "-level:v" in spec.base_args:
        idx = spec.base_args.index("-level:v")
        valid_orders.append(
            [*spec.base_args[:idx], "-profile:v", spec.profile, *spec.base_args[idx:]]
        )
    if doc_tokens not in valid_orders:
        problems.append(f"{label}: 기본 인자 순서/내용 {doc_tokens} != {valid_orders[0]}")
    profile_cell = strip_ticks(row.cells[profile_column])
    if spec.ten_bit_profile is not None:
        if profile_cell != spec.ten_bit_profile:
            problems.append(f"{label}: 10비트 프로필 '{spec.ten_bit_profile}' != '{profile_cell}'")
    elif profile_cell not in {"8비트", "생략"}:
        problems.append(f"{label}: 10비트 미적용 표기 '{profile_cell}' 해석 불가")
    return problems


# - 스캔 대상이 비면 대조가 통째로 사라져도 통과하므로 실문서 최소 규모를 함께 고정
_MIN_REFERENCE_DOCS = 5
_MIN_REFERENCE_LINES = 44
_MIN_REFERENCE_ITEMS = 310
_MIN_ANCHOR_LINKS = 4
_MIN_REASON_REVIEW_ROWS = 37


class TestPolicyReferenceAnchors(unittest.TestCase):
    """도메인 정책 문서 기준 코드, 로컬 `#` 앵커, 선정 이유 확인 목록 양방향 대조"""

    def test_reference_code_files_and_symbols_exist(self) -> None:
        stats: dict[str, int] = {}
        problems = reference_code_problems(_REPO_ROOT, stats=stats)
        self.assertEqual(problems, [], "\n".join(problems))
        self.assertGreaterEqual(
            stats.get("documents", 0), _MIN_REFERENCE_DOCS, "기준 코드 문서를 읽지 않음"
        )
        self.assertGreaterEqual(
            stats.get("lines", 0), _MIN_REFERENCE_LINES, "기준 코드 줄을 스캔하지 않음"
        )
        self.assertGreaterEqual(
            stats.get("items", 0), _MIN_REFERENCE_ITEMS, "기준 코드 항목을 해석하지 않음"
        )

    def test_policy_local_anchors_resolve(self) -> None:
        stats: dict[str, int] = {}
        problems = policy_anchor_problems(_REPO_ROOT, stats=stats)
        self.assertEqual(problems, [], "\n".join(problems))
        self.assertGreaterEqual(
            stats.get("documents", 0), _MIN_REFERENCE_DOCS, "정책 문서를 읽지 않음"
        )
        self.assertGreaterEqual(
            stats.get("anchors", 0), _MIN_ANCHOR_LINKS, "`#` 앵커 링크를 검사하지 않음"
        )

    def test_reason_review_rows_match(self) -> None:
        stats: dict[str, int] = {}
        problems = reason_review_problems(_REPO_ROOT, stats=stats)
        self.assertEqual(problems, [], "\n".join(problems))
        self.assertGreaterEqual(
            stats.get("review_rows", 0), _MIN_REASON_REVIEW_ROWS, "reason-review 행을 읽지 않음"
        )



class TestContractDetectsMutations(unittest.TestCase):
    """실제 문서를 바꾼 변조 사례가 실패로 보고되는지 실제 대조 함수로 확인"""

    def _expect_doc_failure(
        self,
        case_type: type[unittest.TestCase],
        method: str,
        doc_path: str,
        replacements: Sequence[tuple[str, str]],
    ) -> None:
        original = _read_doc

        def fake_read(rel_path: str) -> str:
            text = original(rel_path)
            if rel_path != doc_path:
                return text
            for old, new in replacements:
                if old not in text:
                    raise LookupError(f"변조 대상 문자열 없음: {old}")
                text = text.replace(old, new)
            return text

        case = case_type(method)
        with mock.patch(f"{__name__}._read_doc", side_effect=fake_read), self.assertRaises(
            AssertionError
        ):
            getattr(case, method)()

    def test_hardware_cpu_swap_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicyConstantTables,
            "test_constant_summary_matches_code",
            "docs/policy/calibration.md",
            [("`3` / `2`", "`2` / `3`")],
        )

    def test_mapping_key_number_split_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicyConstantTables,
            "test_constant_summary_matches_code",
            "docs/policy/calibration.md",
            [("`hevc_nvenc 3.25`", "`hevc_nvenc` `3.25`")],
        )

    def test_overlap_ratio_boundary_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicySectionTokens,
            "test_section_tokens_match_code",
            "docs/policy/calibration.md",
            [("MIN_OVERLAP_RATIO = 0.5", "MIN_OVERLAP_RATIO = 0.51")],
        )

    def test_trapezoids_boundary_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicySectionTokens,
            "test_section_tokens_match_code",
            "docs/policy/calibration.md",
            [("TRAPEZOIDS = 400", "TRAPEZOIDS = 4000")],
        )

    def test_holdout_threshold_change_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicyVerdictTable,
            "test_decide_order_and_thresholds_match_code",
            "docs/policy/calibration.md",
            [("> `+2.0%`인 표본", "> `+9.0%`인 표본")],
        )

    def test_holdout_count_change_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicyVerdictTable,
            "test_decide_order_and_thresholds_match_code",
            "docs/policy/calibration.md",
            [("`>= 2`개", "`>= 3`개")],
        )

    def test_operator_change_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicyVerdictTable,
            "test_decide_order_and_thresholds_match_code",
            "docs/policy/calibration.md",
            [("조정용 중앙값 <= `-8.0%`", "조정용 중앙값 < `-8.0%`")],
        )

    def test_overlap_ratio_percent_change_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicySectionTokens,
            "test_section_tokens_match_code",
            "docs/policy/calibration.md",
            [("범위의 `50%`", "범위의 `51%`")],
        )

    def test_guard_percent_change_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicySectionTokens,
            "test_section_tokens_match_code",
            "docs/policy/evaluation.md",
            [("95% 초과면", "94% 초과면")],
        )

    def test_bogus_codec_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicyCodecWeights,
            "test_codec_weights_match_code",
            "docs/policy/evaluation.md",
            [("| 고정 | `mjpeg`, `prores`, `dnxhd` | 2.50 |", "| 고정 | `mjpeg`, `prores`, `dnxhd` | 2.50 |\n| 고정 | `bogus` | 1.00 |")],
        )

    def test_encoder_profile_suffix_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicyEncoderTable,
            "test_active_encoders_match_code",
            "docs/policy/encoding.md",
            [("main -level:v auto` | `main10`", "main -level:v auto` | `main100`")],
        )

    def test_encoder_args_token_fails(self) -> None:
        self._expect_doc_failure(
            TestPolicyEncoderTable,
            "test_active_encoders_match_code",
            "docs/policy/encoding.md",
            [("`-preset:v p4 -tune:v hq -rc vbr -profile:v main", "`-preset:v p40 -tune:v hq -rc vbr -profile:v main")],
        )
        self._expect_doc_failure(
            TestPolicyEncoderTable,
            "test_active_encoders_match_code",
            "docs/policy/encoding.md",
            [("`-preset:v medium`", "`medium -preset:v`")],
        )

    def test_ast_operator_and_mult_regressions_fail(self) -> None:
        source = (_REPO_ROOT / "scripts" / "policy_bdrate.py").read_text(encoding="utf-8")
        mutated_aux = source.replace("xpsnr > criteria.aux_bad_bd", "xpsnr >= criteria.aux_bad_bd", 1)
        self.assertEqual(set(criteria_compare_operators(mutated_aux)["aux_bad_bd"]), {">", ">="})
        mutated_mult = source.replace("criteria.min_tune_coverage * assigned", "criteria.min_tune_coverage + assigned", 1)
        self.assertFalse(criteria_tune_coverage_uses_mult(mutated_mult))

    def test_validation_constant_swap_and_change_fail(self) -> None:
        self._expect_doc_failure(
            TestPolicyConstantTables,
            "test_constant_summary_matches_code",
            "docs/policy/validation.md",
            [("`500` / `1000` / `20`", "`1000` / `500` / `20`")],
        )
        self._expect_doc_failure(
            TestPolicyConstantTables,
            "test_constant_summary_matches_code",
            "docs/policy/validation.md",
            [("`25` / `20` / `8`", "`30` / `20` / `8`")],
        )

    def test_empty_contract_list_fails(self) -> None:
        case = TestPolicyContractsStructure("test_required_contracts_and_items_present")
        with mock.patch(f"{__name__}._load_contracts", return_value=[]), self.assertRaises(
            AssertionError
        ):
            case.test_required_contracts_and_items_present()
        constant_case = TestPolicyConstantTables("test_constant_summary_matches_code")
        with mock.patch(f"{__name__}._load_contracts", return_value=[]), self.assertRaises(
            AssertionError
        ):
            constant_case.test_constant_summary_matches_code()


if __name__ == "__main__":
    unittest.main(verbosity=2)

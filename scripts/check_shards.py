"""검사 실행기의 샤드 배분, 실패 로그와 재실행 대상 해석 모듈

- `scripts/check_runner.py`가 실행 흐름(지문, 프로세스 실행, 종료 코드)을 맡고, 이 모듈은 순수 계산과 로그 파일 입출력만 맡음
- 샤드 배분은 이전 실행의 모듈별 시간 기록을 먼저 쓰고, 기록이 없으면 파일 크기로 추정
- 한 모듈이 샤드 하나를 지배하면 클래스, 테스트 메서드 단위로 나눠 여러 샤드에 흩어 담음
- 실패 판정과 재실행 대상 해석은 샤드 래퍼가 남기는 unittest 출력 형식을 기준으로 함
"""

from __future__ import annotations

import ast
import contextlib
import glob
import json
import os
import pathlib
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from scripts.check_verified import LOG_DIR_NAME, resolve_common_git_dir
from scripts.flaky_ledger import FAIL_ID_RE

SHARD_TIMEOUT_SEC: int = 300
# - 바깥 예비 제한 시간은 샤드 안쪽 faulthandler보다 길어야 스택이 먼저 남음
SHARD_KILL_MARGIN_SEC: int = 30
# - 실패한 샤드의 재실행 전체에 주는 제한 시간. 테스트가 다시 느려져도 검사가 끝나게 함
RETRY_TIMEOUT_SEC: int = 300
FAILURE_TAIL_LINES: int = 60
LOG_FILE_NAME: str = "last.log"
# - 로그 끝 표식. 쓰기가 중간에 끊긴 로그를 완전한 로그로 읽지 않도록 마지막 줄에 남김
LOG_END_MARKER: str = "--- end of log ---"
# - 실행기가 정적 검사 단계로 쓰고 재확인 모드가 같은 명령으로 다시 실행할 수 있는 라벨. 순서가 단계 번호와 같음
STATIC_STEP_LABELS: tuple[str, str, str] = (
    "[1/5] Running Ruff static linter...",
    "[2/5] Running BasedPyright strict type checker...",
    "[3/5] Running repository hygiene and local-leak check...",
)
# - 샤드 수는 논리 코어 수를 이 값으로 나눈 몫(최소 1). 물리 코어 기준은 측정에서 뚜렷이 빠르지 않아 쓰지 않음
SHARD_CORE_DIVISOR: int = 2
# - 한 실행 단위가 균형 목표(전체 시간/샤드 수)의 이 비율을 넘으면 샤드 하나를 지배한다고 보고 더 나눔
SHARD_SPLIT_TARGET_SHARE: float = 0.5
# - 이보다 짧은 모듈은 나눠도 배분이 나아지지 않고 이름 목록만 길어져 그대로 둠
SHARD_SPLIT_MIN_SEC: float = 30.0
# - 클래스 수준 픽스처를 쓰는 클래스는 메서드로 쪼개면 준비 비용이 샤드 수만큼 늘어 그대로 둠
CLASS_LEVEL_HOOK_NAMES: frozenset[str] = frozenset({"setUpClass", "tearDownClass"})
# - 모듈 수준 훅은 실행 범위나 준비를 클래스 밖에서 정하므로 모듈을 클래스로 쪼개지 않음
MODULE_LEVEL_HOOK_NAMES: frozenset[str] = frozenset({"load_tests", "setUpModule", "tearDownModule"})
# - 모듈별 시간은 다음 실행의 배분에 쓰도록 로그 디렉터리에 남김. 기록이 없으면 파일 크기로 배분
TIMINGS_FILE_NAME: str = "timings.json"
TIMINGS_RE: re.Pattern[str] = re.compile(r"TIMINGS_BEGIN (.*?) TIMINGS_END", re.DOTALL)
# - 실패 로그는 시각 순으로 정렬되는 이름을 써서 최근 것만 남길 때 이름 순서로 고를 수 있게 함
LOG_KEEP_COUNT: int = 10
FAILURE_LOG_PREFIX: str = "failure-"
FAILURE_LOG_TIME_FORMAT: str = "%Y%m%d-%H%M%S-%f"
FAILURE_LOG_RE: re.Pattern[str] = re.compile(re.escape(FAILURE_LOG_PREFIX) + r"\d{8}-\d{6}-\d{6}\.log")
UNSIGNED_MASK: int = 0xFFFFFFFF
TEST_SUMMARY_RE: re.Pattern[str] = re.compile(r"^Ran (\d+) tests?", re.MULTILINE)
FAULT_TIMEOUT_RE: re.Pattern[str] = re.compile(r"^Timeout \(\d+:\d{2}:\d{2}\)!", re.MULTILINE)
FAIL_LINE_RE: re.Pattern[str] = re.compile(r"^(?:FAIL|ERROR): .+$", re.MULTILINE)
# - 모듈별 실행이 끝날 때 남는 unittest 요약 줄. 샤드는 모듈을 하나씩 돌리므로 여러 줄일 수 있음
FAILED_SUMMARY_RE: re.Pattern[str] = re.compile(r"^FAILED \([^)\n]*\)\s*$", re.MULTILINE)
SUMMARY_COUNT_RE: re.Pattern[str] = re.compile(r"(?:failures|errors)=(\d+)")
# - 개별 재실행 대상이 될 수 없는 머리 줄. 픽스처 실패나 임포트 실패는 모듈 전체로만 재현됨
FIXTURE_LABELS: frozenset[str] = frozenset({"setUpClass", "tearDownClass", "setUpModule", "tearDownModule"})
LOADER_FAILED_CLASS: str = "unittest.loader._FailedTest"
EXIT_LABELS: dict[int, str] = {
    0x1: "테스트 실패 또는 처리되지 않은 예외",
    0xFFFFFFFF: "바깥에서 강제 종료되었을 수 있음(Stop-Process 등)",
    0xC0000005: "메모리 접근 위반",
    0xC0000409: "중단 호출(STATUS_STACK_BUFFER_OVERRUN)",
}
# - 제한 시간 스택은 샤드 프로세스 안에서 남아야 하므로 래퍼가 faulthandler 타이머를 건 뒤 모듈을 하나씩 실행
# - 모듈별 시간은 표준 출력의 구분 마커 사이 JSON으로 전달. 테스트 샌드박스가 샤드 안의 파일 쓰기를 막음
# - 상세 출력(-v)은 버퍼를 끄고 통과한 테스트의 출력도 남겨, 강제 종료 때 traceback을 잃지 않게 함
# - 환경 변수로 커버리지 데이터 경로를 받으면 src 줄 실행을 기록(함수 실행 검사용, 분기는 보지 않아 부담이 작음)
# - 데이터 경로는 시스템 임시 폴더 아래여야 테스트 샌드박스가 저장을 허용함
COVERAGE_ENV: str = "VIDEO_SCRIPTS_COVERAGE_FILE"
COVERAGE_DIR_NAME: str = "coverage"
COVERAGE_DATA_NAME: str = ".coverage"
# - 재실행은 실패한 테스트만 다시 돌리므로 커버리지도 샤드와 같은 병렬 디렉터리에 별도 파일로 남겨 합치기 대상에 넣음
RETRY_LABEL: str = "간헐 실패 재실행"
RETRY_WARNING_HEADER: str = "간헐 실패 통과(같은 트리에서 재실행 1회에 통과, 장부에 기록함):"
# - id를 뽑지 못해 모듈 전체로 재실행한 경우는 테스트 id가 없어 장부에 확정할 수 없음. 기록하지 않았다는 점을 헤더에 밝힘
RETRY_WARNING_HEADER_MODULES: str = "간헐 실패 통과(같은 트리에서 모듈 전체 재실행 1회에 통과, 장부에 기록하지 않음):"
RETRY_FAILED_NOTE: str = "재실행 1회를 시도했지만 아래 테스트가 계속 실패함"
SHARD_WRAPPER: str = (
    "import faulthandler, json, os, sys, time, unittest\n"
    "faulthandler.dump_traceback_later(float(sys.argv[1]), exit=True)\n"
    "unit_flag, *modules = sys.argv[2:]\n"
    "verbose = unit_flag == '-v'\n"
    f"coverage_file = os.environ.get('{COVERAGE_ENV}')\n"
    "cov = None\n"
    "if coverage_file:\n"
    "    import coverage\n"
    "    cov = coverage.Coverage(data_file=coverage_file, data_suffix=True, source=['src'], branch=False, config_file=False)\n"
    "    cov.start()\n"
    "timings = {}\n"
    "ok = True\n"
    "for name in modules:\n"
    "    started = time.monotonic()\n"
    "    suite = unittest.defaultTestLoader.loadTestsFromName(name)\n"
    "    result = unittest.TextTestRunner(verbosity=2 if verbose else 1, buffer=not verbose).run(suite)\n"
    "    timings[name] = time.monotonic() - started\n"
    "    ok = ok and result.wasSuccessful()\n"
    "if cov is not None:\n"
    "    cov.stop()\n"
    "    cov.save()\n"
    "sys.stdout.write('\\nTIMINGS_BEGIN ' + json.dumps(timings) + ' TIMINGS_END\\n')\n"
    "sys.stdout.flush()\n"
    "sys.exit(0 if ok else 1)\n"
)


@dataclass(frozen=True)
class CommandSpec:
    """실행할 명령, 표시 이름, 제한 시간(없으면 무제한), 샤드가 담은 모듈 목록"""

    label: str
    command: list[str]
    timeout_sec: float | None = None
    modules: tuple[str, ...] = ()


@dataclass(frozen=True)
class CommandResult:
    """명령 실행 결과. 바깥 제한 시간으로 끝났는지와 faulthandler 제한 시간 출력 여부를 구분"""

    spec: CommandSpec
    returncode: int
    output: str
    elapsed_sec: float
    timed_out: bool
    cancelled: bool = False

    @property
    def fault_timeout(self) -> bool:
        """faulthandler 제한 시간 출력이 있는지 여부"""
        return FAULT_TIMEOUT_RE.search(self.output) is not None

    @property
    def failed(self) -> bool:
        """바깥 제한 시간 또는 0이 아닌 종료 코드인지 여부. `-FailFast`로 취소된 실행은 실패로 보지 않음"""
        return not self.cancelled and (self.timed_out or self.returncode != 0)


@dataclass(frozen=True)
class TestClass:
    """테스트 모듈의 최상위 클래스 하나. 테스트 메서드 이름과 클래스 단위 유지 여부"""

    methods: tuple[str, ...]
    keep_whole: bool


def format_exit_code(code: int) -> str:
    """종료 코드를 부호 없는 10진수와 16진수로 표시"""
    value = code & UNSIGNED_MASK
    return f"{value} (0x{value:08X})"


def describe_failure(result: CommandResult) -> str:
    """실패 원인 한 줄. faulthandler 제한 시간 출력을 먼저 보고, 바깥 제한 시간을 따로 표시"""
    if result.fault_timeout:
        return f"제한 시간 초과(샤드 안에서 스택을 남기고 종료, 제한 {SHARD_TIMEOUT_SEC}초)"
    if result.timed_out:
        return "제한 시간 초과(바깥 예비 장치로 종료, 샤드 안쪽 스택 없음)"
    value = result.returncode & UNSIGNED_MASK
    label = EXIT_LABELS.get(value, "알 수 없는 종료 코드")
    return f"종료 코드 {format_exit_code(result.returncode)}, {label}"


def default_shard_count(cpu_count: int | None) -> int:
    """논리 코어 수를 나눈 샤드 수(최소 1). 코어 수를 알 수 없으면 1"""
    return max(1, (cpu_count or 1) // SHARD_CORE_DIVISOR)


def parse_timings(output: str) -> dict[str, float]:
    """샤드 출력의 구분 마커 사이 모듈별 시간. 마커가 없으면 빈 매핑"""
    match = TIMINGS_RE.search(output)
    if match is None:
        return {}
    raw: dict[str, float] = json.loads(match.group(1))
    return {name: float(seconds) for name, seconds in raw.items()}


def load_timings(path: pathlib.Path | None) -> dict[str, float]:
    """이전 실행의 모듈별 시간 기록. 없거나 읽을 수 없으면 빈 매핑"""
    if path is None:
        return {}
    try:
        raw: dict[str, float] = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {name: float(seconds) for name, seconds in raw.items()}


def module_name(root: str, path: str) -> str:
    """저장소 루트 기준 파일 경로를 점 경로 모듈 이름으로 바꿈(`tests/core/test_x.py`는 `tests.core.test_x`)"""
    relative = pathlib.PurePath(os.path.relpath(path, root)).with_suffix("")
    return ".".join(relative.parts)


def discover_test_modules(root: str) -> dict[str, str]:
    """`tests/` 아래 모든 깊이의 `test_*.py`를 점 경로 모듈 이름에서 파일 경로로 매핑. 도우미 모듈은 이름 규칙으로 제외됨"""
    found = glob.glob(os.path.join(root, "tests", "**", "test_*.py"), recursive=True)
    return {module_name(root, path): path for path in sorted(found)}


def module_seconds(name: str, records: Mapping[str, float]) -> float | None:
    """모듈의 기록 시간. 모듈을 클래스나 메서드 단위로 실행해 하위 단위 기록만 있으면 그 합계를 씀. 기록이 없으면 None"""
    if name in records:
        return records[name]
    prefix = name + "."
    nested = [seconds for unit, seconds in records.items() if unit.startswith(prefix)]
    return sum(nested) if nested else None


def estimate_weights(test_modules: Mapping[str, str], records: Mapping[str, float]) -> dict[str, float]:
    """모듈별 배분 가중치. 기록이 있으면 기록 시간, 없으면 기록된 초당 비율로 파일 크기에서 추정

    - 기록이 하나도 없으면 파일 크기 자체를 가중치로 씀(상대 순서만 쓰므로 단위는 무관)
    """
    sizes = {name: os.path.getsize(path) for name, path in test_modules.items()}
    measured = {name: seconds for name in sizes if (seconds := module_seconds(name, records)) is not None}
    if not measured:
        return {name: float(size) for name, size in sizes.items()}
    ratio = sum(measured.values()) / max(1, sum(sizes[name] for name in measured))
    return {name: measured.get(name, sizes[name] * ratio) for name in sizes}


def discover_test_classes(path: str) -> dict[str, TestClass]:
    """테스트 모듈 파일의 테스트 클래스별 테스트 메서드와 클래스 단위 유지 여부. 해석할 수 없으면 빈 매핑

    - `load_tests`, `setUpModule`, `tearDownModule`은 클래스 밖에서 실행 범위나 준비를 정하므로 클래스 단위로
      나누면 실행 범위가 달라지거나 준비 비용이 배로 들어 빈 매핑
    - 같은 파일 조상이 테스트 메서드를 정의한 클래스는 물려받은 테스트가 자식 문맥에서 돌아 실행 범위가 줄어드므로
      클래스 단위로 남김. 테스트 메서드가 없는 보조 기반 클래스만 상속한 클래스는 그대로 나눔
    """
    try:
        tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, SyntaxError, ValueError):
        return {}
    if any(isinstance(node, ast.FunctionDef) and node.name in MODULE_LEVEL_HOOK_NAMES for node in tree.body):
        return {}
    nodes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    whole = _whole_unit_classes(nodes)
    return {
        node.name: TestClass(
            methods=tuple(
                item.name for item in node.body if isinstance(item, ast.FunctionDef) and item.name.startswith("test")
            ),
            keep_whole=node.name in whole,
        )
        for node in _test_class_nodes(nodes)
    }


def _base_names(node: ast.ClassDef) -> list[str]:
    """클래스 정의의 기반 클래스 이름. `unittest.TestCase`처럼 점으로 붙인 이름은 마지막 이름만 씀"""
    return [base.id for base in node.bases if isinstance(base, ast.Name)] + [
        base.attr for base in node.bases if isinstance(base, ast.Attribute)
    ]


def _test_class_nodes(nodes: Sequence[ast.ClassDef]) -> list[ast.ClassDef]:
    """테스트를 담은 최상위 클래스. `unittest` 로더는 클래스를 인스턴스화하므로 테스트 클래스만 골라야 함

    - 이름이 `TestCase`로 끝나는 기반 클래스를 두었거나, 같은 파일에서 그런 클래스를 상속한 클래스만 테스트 클래스로 봄
    - 테스트 메서드만 정의한 일반 클래스는 로더가 인스턴스를 만들 때 TypeError를 내므로 제외
    """
    bases = {node.name: _base_names(node) for node in nodes}
    chosen = {name for name, names in bases.items() if any(base.endswith("TestCase") for base in names)}
    pending = list(chosen)
    while pending:
        current = pending.pop()
        for name, names in bases.items():
            if current in names and name not in chosen:
                chosen.add(name)
                pending.append(name)
    return [node for node in nodes if node.name in chosen]


def _file_ancestors(name: str, parents: Mapping[str, Sequence[str]]) -> set[str]:
    """같은 파일 안에서 이어지는 기반 클래스 이름(전이 상속 포함). 파일 밖 기반 클래스는 뺌"""
    found: set[str] = set()
    pending = [base for base in parents[name] if base in parents]
    while pending:
        current = pending.pop()
        if current in found:
            continue
        found.add(current)
        pending.extend(base for base in parents[current] if base in parents)
    return found


def _whole_unit_classes(nodes: Sequence[ast.ClassDef]) -> set[str]:
    """메서드 단위로 나누지 않고 클래스 단위로 실행할 클래스 이름

    - 클래스 수준 픽스처를 정의한 클래스와 같은 파일에서 그를 상속한 클래스는 메서드로 쪼개면 준비 비용이 샤드 수만큼 늘어남
    - 같은 파일 조상이 테스트 메서드를 정의한 클래스는 물려받은 테스트가 자식 문맥에서 돌아 메서드 단위로 나누면 그 실행이 빠짐
    - 테스트 메서드가 없는 보조 기반 클래스만 상속한 클래스는 물려받는 테스트가 없어 그대로 나눔
    """
    parents = {node.name: _base_names(node) for node in nodes}
    defining = {
        node.name
        for node in nodes
        if any(isinstance(item, ast.FunctionDef) and item.name.startswith("test") for item in node.body)
    }
    whole = {
        node.name
        for node in nodes
        if any(isinstance(item, ast.FunctionDef) and item.name in CLASS_LEVEL_HOOK_NAMES for item in node.body)
    }
    whole |= {name for name in parents if _file_ancestors(name, parents) & defining}
    pending = list(whole)
    while pending:
        current = pending.pop()
        for name, bases in parents.items():
            if current in bases and name not in whole:
                whole.add(name)
                pending.append(name)
    return whole


def split_threshold(total_weight: float, shard_count: int) -> float:
    """실행 단위를 더 나눌 가중치 기준. 균형 목표(전체 시간/샤드 수)의 절반과 최소값 중 큰 쪽"""
    return max(SHARD_SPLIT_MIN_SEC, total_weight / max(1, shard_count) * SHARD_SPLIT_TARGET_SHARE)


def _unit_children(
    unit: str,
    test_modules: Mapping[str, str],
    classes: dict[str, dict[str, TestClass]],
) -> dict[str, float]:
    """실행 단위를 한 단계 나눈 하위 단위와 테스트 메서드 수. 더 나눌 수 없으면 빈 매핑

    - 모듈은 최상위 클래스로, 클래스는 테스트 메서드로 나눔
    - 테스트 메서드가 없는 클래스도 단위로 남겨 상속받은 테스트를 빠뜨리지 않음
    - 클래스 수준 픽스처를 쓰거나 같은 파일 조상이 테스트 메서드를 정의한 클래스는 메서드로 나누지 않음
    """
    if unit in test_modules:
        found = classes.setdefault(unit, discover_test_classes(test_modules[unit]))
        return {f"{unit}.{name}": float(len(info.methods)) for name, info in found.items()}
    module, _, class_name = unit.rpartition(".")
    info = classes.get(module, {}).get(class_name)
    if info is None or info.keep_whole:
        return {}
    return {f"{unit}.{name}": 1.0 for name in info.methods}


def _plan_units(
    unit: str,
    weight: float,
    threshold: float,
    records: Mapping[str, float],
    test_modules: Mapping[str, str],
    classes: dict[str, dict[str, TestClass]],
) -> list[tuple[str, float]]:
    """실행 단위 하나를 기준 이하가 될 때까지 나눈 (단위 이름, 가중치) 목록

    - 하위 단위 기록이 모두 있으면 그 시간을, 아니면 테스트 메서드 수 비율로 부모 시간을 나눔
    """
    children = _unit_children(unit, test_modules, classes) if weight > threshold else {}
    counts = sum(children.values())
    if not children or counts <= 0.0:
        return [(unit, weight)]
    share = weight / counts
    return [
        part
        for child, count in children.items()
        for part in _plan_units(
            child,
            records[child] if child in records else count * share,
            threshold,
            records,
            test_modules,
            classes,
        )
    ]


def plan_shards(
    test_modules: Mapping[str, str],
    shard_count: int,
    records: Mapping[str, float] | None = None,
) -> list[list[str]]:
    """가중치 내림차순 탐욕 배분으로 테스트 실행 단위를 샤드에 나눔. 같은 가중치는 이름순으로 정해 재현 순서를 고정

    - 샤드 하나를 지배하는 큰 모듈은 클래스, 클래스도 크면 테스트 메서드 단위로 흩어 담음
    - 단위 이름은 샤드 래퍼가 `unittest` 로더에 그대로 넘기는 점 경로(`module.Class.method`)임
    """
    record_map = records or {}
    weights = estimate_weights(test_modules, record_map)
    threshold = split_threshold(sum(weights.values()), shard_count)
    classes: dict[str, dict[str, TestClass]] = {}
    units = [
        part
        for name, weight in weights.items()
        for part in _plan_units(name, weight, threshold, record_map, test_modules, classes)
    ]
    ordered = sorted(units, key=lambda item: (-item[1], item[0]))
    shards: list[list[str]] = [[] for _ in range(shard_count)]
    loads: list[float] = [0.0] * shard_count
    for name, weight in ordered:
        target = loads.index(min(loads))
        shards[target].append(name)
        loads[target] += weight
    return [shard for shard in shards if shard]


def shard_command(
    python_exe: str,
    modules: Sequence[str],
    unit_flag: str,
    timeout_sec: int = SHARD_TIMEOUT_SEC,
) -> list[str]:
    """faulthandler 래퍼로 단위 테스트 샤드 하나를 실행하는 명령. 단위 플래그(-b, -v)를 래퍼에 그대로 넘김"""
    return [python_exe, "-X", "faulthandler", "-c", SHARD_WRAPPER, str(timeout_sec), unit_flag, *modules]


def format_failure(result: CommandResult, log_text: str) -> str:
    """실패한 단계 또는 샤드의 원인, 시간, 출력 끝부분, 실패한 테스트 이름, 로그 위치"""
    lines: list[str] = [
        f"FAILED: {result.spec.label}",
        f"  원인: {describe_failure(result)}",
        f"  소요 시간: {result.elapsed_sec:.1f}s, 출력: {len(result.output.encode('utf-8'))} bytes",
    ]
    if result.spec.modules:
        lines.append("  모듈: " + ", ".join(result.spec.modules))
    if not result.output.strip():
        lines.append("  출력 없음")
    else:
        for match in FAIL_LINE_RE.finditer(result.output):
            lines.append("  " + match.group(0))
        tail = result.output.rstrip("\n").splitlines()[-FAILURE_TAIL_LINES:]
        lines.append(f"  출력 마지막 {len(tail)}줄:")
        lines.extend("    " + line for line in tail)
    lines.append(f"  전체 로그: {log_text}")
    return "\n".join(lines)


def render_log(results: Sequence[CommandResult], total_sec: float) -> str:
    """모든 단계와 샤드의 명령, 종료 코드, 플래그, 시간, 전체 출력을 한 파일 텍스트로 만듦

    - 마지막 줄에 로그 끝 표식을 남겨 읽는 쪽이 잘린 로그를 구분하게 함
    """
    lines: list[str] = [f"total time: {total_sec:.2f}s", ""]
    for res in results:
        command = ["<shard wrapper>" if arg == SHARD_WRAPPER else arg for arg in res.spec.command]
        lines.append(f"== {res.spec.label}")
        lines.append("command: " + " ".join(command))
        lines.append(f"exit: {format_exit_code(res.returncode)}")
        lines.append(f"flags: timed_out={res.timed_out}, cancelled={res.cancelled}, fault_timeout={res.fault_timeout}")
        lines.append(f"elapsed: {res.elapsed_sec:.2f}s, output bytes: {len(res.output.encode('utf-8'))}")
        if res.spec.modules:
            lines.append("modules: " + ", ".join(res.spec.modules))
        lines.append("--- output ---")
        lines.append(res.output.rstrip("\n"))
        lines.append("")
    lines.append(LOG_END_MARKER)
    return "\n".join(lines)


def write_log(path: pathlib.Path, text: str) -> None:
    """실행마다 이전 로그를 덮어씀"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def resolve_log_path(root: str) -> pathlib.Path | None:
    """Git 공용 디렉터리 아래 로그 경로. Git 저장소가 아니면 None"""
    common = resolve_common_git_dir(root)
    return common / LOG_DIR_NAME / LOG_FILE_NAME if common is not None else None


def failure_log_name(now: datetime) -> str:
    """실패 로그 파일 이름. 실행 시각을 마이크로초까지 붙여 같은 이름이 겹치지 않게 함"""
    return FAILURE_LOG_PREFIX + now.strftime(FAILURE_LOG_TIME_FORMAT) + ".log"


def failure_log_time(name: str) -> datetime:
    """실패 로그 파일 이름에 담긴 실행 시각"""
    stem = name.removeprefix(FAILURE_LOG_PREFIX).removesuffix(".log")
    return datetime.strptime(stem, FAILURE_LOG_TIME_FORMAT)


def list_failure_logs(log_dir: pathlib.Path) -> list[tuple[datetime, pathlib.Path]]:
    """로그 디렉터리의 실패 로그를 오래된 순으로. 디렉터리가 없으면 빈 목록"""
    if not log_dir.is_dir():
        return []
    names = sorted(entry.name for entry in log_dir.iterdir() if entry.is_file() and FAILURE_LOG_RE.fullmatch(entry.name))
    return [(failure_log_time(name), log_dir / name) for name in names]


def prune_failure_logs(log_dir: pathlib.Path) -> None:
    """실패 로그 이름 형식의 파일 중 최근 LOG_KEEP_COUNT개만 남기고 나머지 삭제. 다른 파일은 건드리지 않음"""
    names = sorted(
        entry.name for entry in log_dir.iterdir() if entry.is_file() and FAILURE_LOG_RE.fullmatch(entry.name)
    )
    for name in names[:-LOG_KEEP_COUNT]:
        with contextlib.suppress(OSError):
            (log_dir / name).unlink()


def save_run_logs(
    last_path: pathlib.Path | None,
    results: Sequence[CommandResult],
    total_sec: float,
    now: datetime,
) -> pathlib.Path | None:
    """전체 로그를 last.log에 덮어쓰고, 실패가 있으면 시각 이름의 실패 로그를 따로 남김. 실패 로그 경로를 반환"""
    if last_path is None:
        return None
    text = render_log(results, total_sec)
    write_log(last_path, text)
    if not any(res.failed for res in results):
        return None
    failure_path = last_path.parent / failure_log_name(now)
    write_log(failure_path, text)
    prune_failure_logs(last_path.parent)
    return failure_path


def _units_overlap(first: str, second: str) -> bool:
    """두 실행 단위의 실행 범위가 겹치는지. 같거나 한쪽이 다른 쪽의 상위 단위(모듈, 클래스)면 겹침"""
    return first == second or first.startswith(second + ".") or second.startswith(first + ".")


def save_timings(
    last_path: pathlib.Path | None,
    records: Mapping[str, float],
    results: Sequence[CommandResult],
    existing_modules: Collection[str],
) -> None:
    """이번 샤드 출력의 실행 단위 시간을 이전 기록에 덮어써 저장. 측정값이 없으면 아무것도 쓰지 않음

    - 이번에 측정한 단위와 실행 범위가 겹치는 옛 기록은 버림. 모듈을 나눠 측정했으면 옛 모듈 기록이,
      모듈 전체를 측정했으면 옛 하위 단위 기록이 남아 배분 가중치가 오래된 시간으로 계산되는 것을 막음
    - 이번에 측정하지 않은 다른 단위의 기록은 그대로 두고, 더 이상 존재하지 않는 모듈(개명, 삭제)의 기록은 버림
    """
    if last_path is None:
        return
    measured: dict[str, float] = {}
    for res in results:
        measured.update(parse_timings(res.output))
    if not measured:
        return
    superseded = {
        name
        for name in records
        if name not in measured and any(_units_overlap(name, unit) for unit in measured)
    }
    merged = {
        name: seconds
        for name, seconds in {**records, **measured}.items()
        if name in existing_modules and name not in superseded
    }
    write_log(last_path.parent / TIMINGS_FILE_NAME, json.dumps(merged, ensure_ascii=False, indent=1))


def failure_summary_count(output: str) -> int | None:
    """샤드 출력의 unittest 요약 줄(`FAILED (...)`)이 보고한 실패와 오류 수의 합. 샤드는 모듈을 하나씩 실행하므로 요약을 합산하고, 요약이 없으면 None"""
    summaries = FAILED_SUMMARY_RE.findall(output)
    return sum(int(count) for summary in summaries for count in SUMMARY_COUNT_RE.findall(summary)) if summaries else None


def test_id_from_line(line: str) -> str | None:
    """`FAIL:`/`ERROR:` 머리 줄 하나에서 개별 재실행할 수 있는 테스트 id. 픽스처 실패나 로더 실패는 None

    - `ERROR: setUpClass (pkg.mod.Class)`와 `unittest.loader._FailedTest`는 테스트 id가 아니라 재실행 대상이 될 수 없음
    """
    match = FAIL_ID_RE.match(line)
    if match is None:
        return None
    name, owner = match.group(1), match.group(2)
    return None if name in FIXTURE_LABELS or owner.endswith(LOADER_FAILED_CLASS) else f"{owner}.{name}"


def retryable_test_ids(result: CommandResult) -> list[str] | None:
    """샤드 하나를 실패 테스트 id만으로 재실행해도 되는지 판정. id 목록 또는 None(모듈 전체 재실행)

    - id로만 재실행하면 파싱에서 빠진 실패는 다시 돌지 않고, 재실행 통과만 보고 전체 통과로 처리되어 진짜 실패가 간헐 실패로 섞임
    - 요약의 `N+M`과 구분되는 `FAIL:`/`ERROR:` 머리 줄 수가 같고 모든 머리 줄이 실행 가능한 테스트 id일 때만 id 재실행
    - 픽스처/로더 실패 줄, 요약 없는 출력 잘림, 샤드 사망(`timed_out`, 샤드 안 제한 시간)은 모듈 전체로 재실행
    """
    if result.timed_out or result.fault_timeout or result.returncode != 1:
        return None
    reported = failure_summary_count(result.output)
    headers = list(dict.fromkeys(FAIL_LINE_RE.findall(result.output)))
    if reported is None or reported != len(headers):
        return None
    names = [test_id_from_line(header) for header in headers]
    return None if None in names else [name for name in names if name]


def retry_targets(failed_shards: Sequence[CommandResult]) -> tuple[list[str], list[str]]:
    """실패한 샤드의 재실행 대상. (실패 테스트 id, id만으로 재실행할 수 없어 모듈 목록으로 재실행할 샤드의 모듈)

    - 출력에서 실패한 테스트 id를 모두 뽑았고 샤드 요약의 실패 수와 일치하면 id로 재실행
    - 프로세스 강제 종료나 출력 잘림처럼 id를 다 뽑았는지 확인할 수 없으면 모듈 전체로 재실행
    - 샤드 사이 중복은 한 번만. 두 목록을 이어 하나의 프로세스로 실행
    """
    ids: list[str] = []
    modules: list[str] = []
    seen: set[str] = set()
    for res in failed_shards:
        found = retryable_test_ids(res)
        target = ids if found is not None else modules
        for name in found or list(res.spec.modules):
            if name not in seen:
                seen.add(name)
                target.append(name)
    return ids, modules


def can_record_retried(results: Sequence[CommandResult], retry_result: CommandResult) -> bool:
    """재실행으로 샤드 실패를 해소한 실행의 검증 기록 가능 여부. 재실행 통과와 원래, 재실행 결과의 스킵 없음이 조건"""
    if retry_result.failed or "skipped=" in retry_result.output:
        return False
    return not any("skipped=" in res.output for res in results)

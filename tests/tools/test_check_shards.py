"""샤드 배분이 큰 모듈을 클래스, 테스트 메서드 단위로 나누는지와 작은 모듈 배분이 그대로인지 검증"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence

from scripts.check_shards import (
    SHARD_SPLIT_MIN_SEC,
    TIMINGS_FILE_NAME,
    CommandResult,
    CommandSpec,
    discover_test_classes,
    estimate_weights,
    load_timings,
    module_seconds,
    parse_timings,
    plan_shards,
    save_timings,
    split_threshold,
)

_CLASS_SPLIT_SOURCE = """import unittest


class Alpha(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)

    def test_two(self):
        self.assertTrue(True)


class Beta(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)

    def test_two(self):
        self.assertTrue(True)


class Gamma(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)

    def test_two(self):
        self.assertTrue(True)
"""

_ONE_CLASS_SOURCE = """import unittest


class Huge(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)

    def test_two(self):
        self.assertTrue(True)

    def test_three(self):
        self.assertTrue(True)

    def test_four(self):
        self.assertTrue(True)
"""

_SHARED_FIXTURE_SOURCE = """import unittest


class Dialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

    def test_one(self):
        self.assertTrue(True)

    def test_two(self):
        self.assertTrue(True)

    def test_three(self):
        self.assertTrue(True)
"""

_LOAD_TESTS_SOURCE = """import unittest


class Loaded(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)


def load_tests(loader, tests, pattern):
    return tests
"""

_GRID_SOURCE = """import unittest


class Nav(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)


class Search(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)
"""

_HELPER_CLASS_SOURCE = """import unittest


class WorkerPool:
    def __init__(self, workers):
        self.workers = workers


class Feature(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)

    def test_two(self):
        self.assertTrue(True)
"""


_INHERITED_SOURCE = """import unittest


class Base(unittest.TestCase):
    def test_one(self):
        self.assertTrue(True)

    def test_two(self):
        self.assertTrue(True)


class Child(Base):
    def test_three(self):
        self.assertTrue(True)
"""

_MIXIN_SOURCE = """import unittest


class Mixin:
    def test_one(self):
        self.assertTrue(True)

    def test_two(self):
        self.assertTrue(True)


class TestAlpha(Mixin, unittest.TestCase):
    def test_three(self):
        self.assertTrue(True)
"""

_HELPER_BASE_SOURCE = """import unittest


class _Helper(unittest.TestCase):
    def setUp(self):
        self.value = 1


class TestX(_Helper):
    def test_one(self):
        self.assertEqual(self.value, 1)

    def test_two(self):
        self.assertEqual(self.value, 1)

    def test_three(self):
        self.assertEqual(self.value, 1)
"""

_MIDDLE_TESTS_SOURCE = """import unittest


class Root(unittest.TestCase):
    def setUp(self):
        self.value = 1


class Middle(Root):
    def test_one(self):
        self.assertEqual(self.value, 1)

    def test_two(self):
        self.assertEqual(self.value, 1)

    def test_three(self):
        self.assertEqual(self.value, 1)


class Leaf(Middle):
    def test_four(self):
        self.assertEqual(self.value, 1)
"""

_COLLECT_IDS_SCRIPT = """import json, sys, unittest

ids = []


def collect(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            collect(item)
        else:
            ids.append(item.id())


for name in sys.argv[1:]:
    collect(unittest.defaultTestLoader.loadTestsFromName(name))
print(json.dumps(sorted(ids)))
"""


class ShardPlanTestCase(unittest.TestCase):
    """임시 폴더에 테스트 모듈 원본을 만들고 합성 기록 시간으로 배분을 검증하는 기반"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.modules: dict[str, str] = {}

    def write_module(self, name: str, source: str) -> str:
        """점 경로 이름과 원본으로 테스트 모듈 파일을 만들고 경로를 등록해 반환"""
        path = os.path.join(self.root, name.rsplit(".", 1)[-1] + ".py")
        pathlib.Path(path).write_text(source, encoding="utf-8")
        self.modules["tests." + name] = path
        return path


class ClassSplitTests(ShardPlanTestCase):
    """균형 목표의 절반을 넘는 모듈이 최상위 클래스 단위로 흩어지는지와 실행 범위가 빠지지 않는지 검증"""

    def test_large_module_is_split_into_classes_across_shards(self) -> None:
        """한 모듈이 두 샤드에 걸쳐 나뉘고 클래스 단위 이름이 점 경로인지 검증"""
        self.write_module("test_big", _CLASS_SPLIT_SOURCE)
        self.write_module("test_small", _GRID_SOURCE)
        shards = plan_shards(self.modules, 2, {"tests.test_big": 90.0, "tests.test_small": 10.0})
        self.assertEqual(
            shards,
            [
                ["tests.test_big.Alpha", "tests.test_big.Gamma"],
                ["tests.test_big.Beta", "tests.test_small"],
            ],
        )

    def test_class_above_the_threshold_is_split_into_test_methods(self) -> None:
        """클래스 하나가 기준을 넘으면 테스트 메서드 단위까지 나누는지 검증"""
        self.write_module("test_huge", _ONE_CLASS_SOURCE)
        shards = plan_shards(self.modules, 2, {"tests.test_huge": 100.0})
        self.assertEqual(len(shards), 2)
        self.assertEqual(
            sorted(name for shard in shards for name in shard),
            sorted(f"tests.test_huge.Huge.test_{suffix}" for suffix in ("four", "one", "three", "two")),
        )

    def test_class_level_fixture_keeps_the_class_together(self) -> None:
        """클래스 수준 픽스처를 쓰는 클래스는 메서드로 나누지 않고 한 단위로 두는지 검증"""
        self.write_module("test_dialog", _SHARED_FIXTURE_SOURCE)
        self.assertEqual(
            plan_shards(self.modules, 2, {"tests.test_dialog": 100.0}),
            [["tests.test_dialog.Dialog"]],
        )

    def test_module_level_hook_keeps_the_module_together(self) -> None:
        """`load_tests`처럼 실행 범위를 직접 정하는 모듈은 쪼개지 않는지 검증"""
        self.write_module("test_loaded", _LOAD_TESTS_SOURCE)
        self.assertEqual(plan_shards(self.modules, 2, {"tests.test_loaded": 100.0}), [["tests.test_loaded"]])

    def test_unparsable_module_keeps_the_module_unit(self) -> None:
        """원본을 해석할 수 없으면 모듈 단위로 그대로 두는지 검증"""
        path = os.path.join(self.root, "test_broken.py")
        pathlib.Path(path).write_bytes(b"x" * 300)
        self.modules["tests.test_broken"] = path
        self.assertEqual(plan_shards(self.modules, 2, {"tests.test_broken": 100.0}), [["tests.test_broken"]])

    def test_helper_class_outside_the_unittest_hierarchy_is_not_a_unit(self) -> None:
        """인자를 받아 만드는 보조 클래스를 실행 단위로 만들지 않는지 검증(unittest 로더가 인스턴스화함)"""
        self.write_module("test_feature", _HELPER_CLASS_SOURCE)
        units = [name for shard in plan_shards(self.modules, 2, {"tests.test_feature": 100.0}) for name in shard]
        self.assertEqual(
            sorted(units),
            ["tests.test_feature.Feature.test_one", "tests.test_feature.Feature.test_two"],
        )

    def test_units_cover_every_test_once(self) -> None:
        """나눈 뒤에도 단위 이름이 겹치지 않고 모든 클래스가 한 번씩 남는지 검증"""
        self.write_module("test_big", _CLASS_SPLIT_SOURCE)
        self.write_module("test_huge", _ONE_CLASS_SOURCE)
        shards = plan_shards(self.modules, 3, {"tests.test_big": 90.0, "tests.test_huge": 100.0})
        units = [name for shard in shards for name in shard]
        self.assertEqual(len(units), len(set(units)))
        self.assertEqual(
            {name for name in units if name.startswith("tests.test_big.")},
            {"tests.test_big.Alpha", "tests.test_big.Beta", "tests.test_big.Gamma"},
        )


class ModuleSplitUnchangedTests(ShardPlanTestCase):
    """기준 이하 모듈은 이전처럼 모듈 단위로 배분되는지 검증"""

    def test_small_modules_stay_module_units(self) -> None:
        """기준보다 짧은 모듈은 클래스로 나누지 않고 기록 시간 순서로 배분하는지 검증"""
        self.write_module("test_a", _GRID_SOURCE)
        self.write_module("test_b", _CLASS_SPLIT_SOURCE)
        shards = plan_shards(self.modules, 2, {"tests.test_a": 9.0, "tests.test_b": 1.0})
        self.assertEqual(shards, [["tests.test_a"], ["tests.test_b"]])

    def test_split_threshold_uses_half_of_the_balanced_target_with_a_floor(self) -> None:
        """기준이 균형 목표의 절반과 최소값 중 큰 쪽인지 검증"""
        self.assertEqual(split_threshold(100.0, 2), SHARD_SPLIT_MIN_SEC)
        self.assertEqual(split_threshold(1000.0, 4), 125.0)


class ClassDiscoveryTests(ShardPlanTestCase):
    """클래스별 테스트 메서드와 픽스처 공유 표시를 읽는지 검증"""

    def test_classes_report_test_methods_and_shared_fixture(self) -> None:
        """테스트 메서드 이름만 모으고 픽스처를 정의한 클래스와 상속 클래스를 표시하는지 검증"""
        path = os.path.join(self.root, "test_inherit.py")
        pathlib.Path(path).write_text(
            "import unittest\n\n\n"
            "class Base(unittest.TestCase):\n"
            "    @classmethod\n"
            "    def setUpClass(cls):\n"
            "        super().setUpClass()\n\n\n"
            "class Child(Base):\n"
            "    def test_one(self):\n"
            "        self.assertTrue(True)\n\n\n"
            "class Free(unittest.TestCase):\n"
            "    def test_two(self):\n"
            "        self.assertTrue(True)\n\n\n"
            "class WorkerPool:\n"
            "    def __init__(self, workers):\n"
            "        self.workers = workers\n",
            encoding="utf-8",
        )
        found = discover_test_classes(path)
        self.assertEqual(found["Base"].methods, ())
        self.assertTrue(found["Base"].keep_whole)
        self.assertEqual(found["Child"].methods, ("test_one",))
        self.assertTrue(found["Child"].keep_whole)
        self.assertEqual(found["Free"].methods, ("test_two",))
        self.assertFalse(found["Free"].keep_whole)
        self.assertNotIn("WorkerPool", found)


class InheritedUnitTests(ShardPlanTestCase):
    """상속으로 테스트를 물려받은 클래스가 실행 범위를 잃지 않는지 검증"""

    def setUp(self) -> None:
        super().setUp()
        self.package = pathlib.Path(self.root, "sample")
        self.package.mkdir()
        self.package.joinpath("__init__.py").write_text("", encoding="utf-8")

    def write_package_module(self, name: str, source: str) -> None:
        """`sample` 패키지 안에 테스트 모듈 원본을 만듦"""
        self.package.joinpath(name + ".py").write_text(source, encoding="utf-8")

    def plan(self, module: str) -> list[str]:
        """합성 모듈을 두 샤드로 나눈 실행 단위 이름 목록"""
        path = str(self.package.joinpath(module + ".py"))
        shards = plan_shards({"sample." + module: path}, 2, {"sample." + module: 100.0})
        return [unit for shard in shards for unit in shard]

    def executed(self, units: Sequence[str]) -> list[str]:
        """단위를 로더에 넘겼을 때 실행될 테스트 id 목록. 로더가 오류를 내면 실패"""
        completed = subprocess.run(
            [sys.executable, "-c", _COLLECT_IDS_SCRIPT, *units],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        loaded = json.loads(completed.stdout)
        return [str(name) for name in loaded]

    def test_inherited_tests_keep_the_child_class_whole(self) -> None:
        """같은 파일 기반 클래스의 테스트를 물려받은 클래스는 메서드로 나누지 않고 실행 범위도 같은지 검증"""
        self.write_package_module("test_inherit", _INHERITED_SOURCE)
        units = self.plan("test_inherit")
        self.assertIn("sample.test_inherit.Base.test_one", units)
        self.assertIn("sample.test_inherit.Child", units)
        self.assertNotIn("sample.test_inherit.Child.test_three", units)
        self.assertEqual(self.executed(units), self.executed(["sample.test_inherit"]))

    def test_non_testcase_mixin_is_not_a_planned_unit(self) -> None:
        """`TestCase`를 상속하지 않은 기반 클래스는 실행 단위로 만들지 않고 자식 클래스를 통째로 두는지 검증"""
        self.write_package_module("test_mixin", _MIXIN_SOURCE)
        units = self.plan("test_mixin")
        self.assertEqual([unit for unit in units if unit.startswith("sample.test_mixin.Mixin")], [])
        self.assertIn("sample.test_mixin.TestAlpha", units)
        self.assertEqual(self.executed(units), self.executed(["sample.test_mixin"]))

    def test_helper_base_without_tests_is_split_into_methods(self) -> None:
        """테스트 메서드가 없는 보조 기반 클래스만 상속한 클래스는 메서드 단위로 나누는지 검증"""
        self.write_package_module("test_helper_base", _HELPER_BASE_SOURCE)
        units = self.plan("test_helper_base")
        self.assertNotIn("sample.test_helper_base.TestX", units)
        for method in ("test_one", "test_two", "test_three"):
            self.assertIn(f"sample.test_helper_base.TestX.{method}", units)
        self.assertEqual(self.executed(units), self.executed(["sample.test_helper_base"]))

    def test_leaf_of_a_chain_with_tests_in_the_middle_stays_whole(self) -> None:
        """중간 클래스만 테스트를 정의한 3단 상속에서 잎 클래스는 메서드로 나누지 않는지 검증"""
        self.write_package_module("test_middle", _MIDDLE_TESTS_SOURCE)
        found = discover_test_classes(str(self.package.joinpath("test_middle.py")))
        self.assertFalse(found["Root"].keep_whole)
        self.assertFalse(found["Middle"].keep_whole)
        self.assertTrue(found["Leaf"].keep_whole)
        units = self.plan("test_middle")
        self.assertIn("sample.test_middle.Middle.test_one", units)
        self.assertIn("sample.test_middle.Leaf", units)
        self.assertNotIn("sample.test_middle.Leaf.test_four", units)
        self.assertEqual(self.executed(units), self.executed(["sample.test_middle"]))


class TimingRecordTests(ShardPlanTestCase):
    """모듈을 쪼개 실행한 하위 단위 기록이 다음 배분의 모듈 시간으로 합쳐지는지 검증"""

    def test_child_records_are_summed_into_the_module_time(self) -> None:
        """모듈 기록이 없고 클래스 기록만 있으면 합계를 모듈 시간으로 쓰는지 검증"""
        self.write_module("test_big", _CLASS_SPLIT_SOURCE)
        records = {"tests.test_big.Alpha": 30.0, "tests.test_big.Beta": 40.0}
        self.assertEqual(module_seconds("tests.test_big", records), 70.0)
        self.assertIsNone(module_seconds("tests.test_other", records))
        self.assertEqual(estimate_weights(self.modules, records), {"tests.test_big": 70.0})

    def test_class_records_decide_which_class_is_split(self) -> None:
        """하위 단위 기록이 있으면 메서드 수가 같은 클래스라도 기록이 긴 클래스만 메서드로 나누는지 검증"""
        self.write_module("test_big", _CLASS_SPLIT_SOURCE)
        self.write_module("test_small", _GRID_SOURCE)
        records = {
            "tests.test_big": 90.0,
            "tests.test_small": 10.0,
            "tests.test_big.Alpha": 70.0,
            "tests.test_big.Beta": 10.0,
            "tests.test_big.Gamma": 10.0,
        }
        units = [name for shard in plan_shards(self.modules, 2, records) for name in shard]
        self.assertIn("tests.test_big.Alpha.test_one", units)
        self.assertIn("tests.test_big.Beta", units)
        self.assertNotIn("tests.test_big.Beta.test_one", units)


def _timed_result(measured: dict[str, float]) -> CommandResult:
    """측정 시간 기록을 담은 샤드 실행 결과. 출력은 `parse_timings`가 읽는 마커 형식"""
    output = "Ran 1 test\n\nOK\n" + f"TIMINGS_BEGIN {json.dumps(measured)} TIMINGS_END\n"
    assert parse_timings(output) == measured, "시간 기록 출력 형식이 parse_timings와 어긋남"
    return CommandResult(CommandSpec(label="shard 1/1", command=[sys.executable]), 0, output, 1.0, False)


class TimingSaveTests(ShardPlanTestCase):
    """측정한 실행 단위와 겹치는 옛 시간 기록이 저장 뒤에도 남지 않는지 검증"""

    def write_timings(self, previous: dict[str, float]) -> pathlib.Path:
        """이전 기록을 담은 시간 기록 파일을 임시 폴더에 만들고 경로를 반환"""
        path = pathlib.Path(self.root, TIMINGS_FILE_NAME)
        path.write_text(json.dumps(previous), encoding="utf-8")
        return path

    def save(self, path: pathlib.Path, measured: dict[str, float], previous: dict[str, float]) -> None:
        """옛 기록의 단위도 계획 단위에 넣어 저장해, 기록 제거가 계획 여부가 아니라 겹침 때문인지 확인"""
        planned = {*self.modules, *measured, *previous}
        save_timings(path, load_timings(path), [_timed_result(measured)], planned)

    def test_child_measurements_replace_the_stale_module_record(self) -> None:
        """모듈 200초 기록 뒤 하위 단위 30, 20초를 저장하면 모듈 시간이 50초가 되고 다른 모듈 기록은 남는지 검증"""
        self.write_module("test_big", _CLASS_SPLIT_SOURCE)
        self.write_module("test_small", _GRID_SOURCE)
        previous = {"tests.test_big": 200.0, "tests.test_small": 12.0}
        timings = self.write_timings(previous)
        measured = {"tests.test_big.Alpha": 30.0, "tests.test_big.Beta": 20.0}
        self.save(timings, measured, previous)
        saved = load_timings(timings)
        self.assertNotIn("tests.test_big", saved)
        self.assertEqual(module_seconds("tests.test_big", saved), 50.0)
        self.assertEqual(module_seconds("tests.test_small", saved), 12.0)

    def test_module_measurement_drops_older_child_records(self) -> None:
        """모듈 전체 200초를 저장하면 옛 하위 단위 기록이 사라지고 모듈 시간이 200초인지 검증"""
        self.write_module("test_big", _CLASS_SPLIT_SOURCE)
        previous = {"tests.test_big.Alpha": 150.0, "tests.test_big.Beta": 50.0}
        timings = self.write_timings(previous)
        measured = {"tests.test_big": 200.0}
        self.save(timings, measured, previous)
        saved = load_timings(timings)
        self.assertEqual(set(saved), {"tests.test_big"})
        self.assertEqual(module_seconds("tests.test_big", saved), 200.0)


class ShardUnitLoadableTests(unittest.TestCase):
    """나눈 단위 이름을 `unittest` 로더가 그대로 실행하는지 검증"""

    def test_class_and_method_ids_run_under_unittest(self) -> None:
        """클래스 id와 메서드 id를 넘겼을 때 해당 테스트만 실행되고 통과하는지 검증"""
        cases = (("sample.test_sample.Alpha", "Ran 2 tests"), ("sample.test_sample.Beta.test_one", "Ran 1 test"))
        with tempfile.TemporaryDirectory() as root:
            package = pathlib.Path(root, "sample")
            package.mkdir()
            package.joinpath("__init__.py").write_text("", encoding="utf-8")
            package.joinpath("test_sample.py").write_text(_CLASS_SPLIT_SOURCE, encoding="utf-8")
            for target, expected in cases:
                completed = subprocess.run(
                    [sys.executable, "-m", "unittest", "-b", target],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertIn(expected, completed.stderr)

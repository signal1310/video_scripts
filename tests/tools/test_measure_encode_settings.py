"""측정 스크립트가 만드는 배치 설정: 새 배치는 그 시점의 인자 판을 기록

- 인자 판 상수를 1로 올린 상태에서 설정을 만들면 0이 아니라 1이 기록되어야 이어서 인코딩이 대기 항목을 제외하지 않음
"""

import unittest
from unittest import mock

from scripts import measure_encode, measure_encode_scenarios

from src.core import encoder_specs


class MeasuredBatchRevisionTests(unittest.TestCase):
    """측정 도구가 만드는 배치 설정 사본의 인자 판"""

    def test_run_settings_records_the_current_revision(self) -> None:
        with mock.patch.object(encoder_specs, "ENCODE_ARGS_REVISION", 1):
            settings = measure_encode.run_settings(measure_encode.LABELS["nvenc_cq22"], "out_x", 1)
        self.assertEqual(settings.args_revision, 1)

    def test_scenario_settings_records_the_current_revision(self) -> None:
        with mock.patch.object(encoder_specs, "ENCODE_ARGS_REVISION", 1):
            settings = measure_encode_scenarios.settings(1)
        self.assertEqual(settings.args_revision, 1)

    def test_legacy_json_without_revision_still_reads_zero(self) -> None:
        """이전 판이 남긴 기록 JSON에는 인자 판 키가 없으므로 0으로 읽음"""
        settings = measure_encode_scenarios.settings(1)
        legacy = settings.to_json().replace(f'"args_revision": {settings.args_revision}, ', "")
        self.assertNotIn("args_revision", legacy)
        self.assertEqual(measure_encode.EncodeSettings.from_json(legacy).args_revision, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

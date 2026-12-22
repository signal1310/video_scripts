"""UX 탐색 report.json 스키마와 report.html 이스케이프 단위 테스트"""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from scripts.ux_probe_report import REPORT_SCHEMA, build_report_payload, render_report_html, write_reports
from scripts.ux_probe_rules import Finding


class ReportTests(unittest.TestCase):
    """리포트 페이로드 조립, JSON 저장, HTML 한국어 요약과 이스케이프 검증"""

    def _payload(self) -> dict[str, object]:
        finding = Finding(
            rule_id="R1_TEXT_CLIPPING",
            severity="error",
            detail='<script>alert("x")</script>& clipped',
            widget="label<1>",
            widget_class="QLabel",
            text="<b>text</b>",
            path="MainWindow/QLabel#label<1>",
            geometry="x=0,y=0,w=10,h=10",
            scenario="UC-01",
            step="main_window",
            capture="captures/uc01_&_main.png",
            condition="dark_pt13_900x600",
        )
        return build_report_payload(
            metadata={
                "seed": 5,
                "platform": "windows",
                "theme": "dark",
                "font_pt": 13,
                "size": "900x600",
                "duration_ms": 1234,
            },
            scenarios=[
                {
                    "condition": "dark_pt13_900x600",
                    "scenario_id": "UC-01",
                    "title": "UC-01 <title>",
                    "kind": "scenario",
                    "status": "partial",
                    "steps": [{"step_id": "main_window", "status": "ok"}],
                }
            ],
            steps=[{"scenario_id": "UC-01", "step_id": "main_window", "status": "ok"}],
            findings=[finding],
            captures=[
                {
                    "capture": "captures/uc01_&_main.png",
                    "scenario": "UC-01",
                    "step": "main_window",
                    "widget": "MainWindow",
                }
            ],
            errors=["<error> & detail"],
            fuzz={
                "seed": 5,
                "requested_steps": 150,
                "outcomes": [
                    {
                        "condition": "dark_pt13_900x600",
                        "executed_steps": 12,
                        "failed": True,
                        "failure_detail": "<boom>",
                        "repro_path": "repro_5.json",
                    }
                ],
            },
        )

    def test_write_reports_creates_json_schema_and_escaped_offline_html(self) -> None:
        payload = self._payload()
        with tempfile.TemporaryDirectory() as tmp:
            json_path, html_path = write_reports(tmp, payload)
            self.assertTrue(os.path.isfile(json_path))
            self.assertTrue(os.path.isfile(html_path))
            with open(json_path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            self.assertEqual(loaded["schema"], REPORT_SCHEMA)
            for key in ("metadata", "scenarios", "steps", "findings", "captures", "errors", "fuzz"):
                self.assertIn(key, loaded)
            self.assertEqual(loaded["findings"][0]["rule_id"], "R1_TEXT_CLIPPING")
            self.assertEqual(loaded["findings"][0]["condition"], "dark_pt13_900x600")
            self.assertEqual(loaded["metadata"]["font_pt"], 13)
            self.assertEqual(loaded["metadata"]["seed"], 5)

            html_text = render_report_html(payload)
            self.assertIn("실화면 UX 자동 탐색 리포트", html_text)
            self.assertIn("<th>조건</th>", html_text)
            self.assertIn("dark_pt13_900x600", html_text)
            self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&amp; clipped", html_text)
            self.assertNotIn("<script>alert", html_text)
            self.assertIn("&lt;title&gt;", html_text)
            self.assertIn("&lt;error&gt; &amp; detail", html_text)
            self.assertIn("captures/uc01_&amp;_main.png", html_text)
            self.assertIn('src="captures/uc01_&amp;_main.png"', html_text)
            self.assertIn("repro_5.json", html_text)
            self.assertIn("&lt;boom&gt;", html_text)
            self.assertNotIn("http://", html_text)
            self.assertNotIn("https://", html_text)

    def test_empty_report_has_placeholders(self) -> None:
        payload = build_report_payload(
            metadata={"seed": 1},
            scenarios=[],
            steps=[],
            findings=[],
            captures=[],
            errors=[],
        )
        html_text = render_report_html(payload)
        self.assertIn("발견된 문제가 없습니다.", html_text)
        self.assertIn("기록된 오류가 없습니다.", html_text)
        self.assertIn("저장된 캡처가 없습니다.", html_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)

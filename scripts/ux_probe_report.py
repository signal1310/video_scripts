"""실화면 UX 자동 탐색 리포트 JSON/HTML 생성 모듈

- report.json은 스키마, 메타데이터, 시나리오/단계, 발견 항목, 캡처, 오류를 담음
- report.html은 네트워크 없이 열리는 한국어 요약이며 모든 동적 문자열을 HTML 이스케이프함
"""

from __future__ import annotations

import html
import json
import os
from collections.abc import Mapping, Sequence
from typing import Any

from scripts.ux_probe_rules import Finding

REPORT_SCHEMA: str = "ux_probe_report/v1"
REPORT_JSON_NAME: str = "report.json"
REPORT_HTML_NAME: str = "report.html"
CAPTURES_DIR_NAME: str = "captures"

SEVERITY_LABELS: dict[str, str] = {
    "error": "오류",
    "warning": "경고",
    "info": "정보",
}
STATUS_LABELS: dict[str, str] = {
    "ok": "정상",
    "partial": "부분 완료",
    "unsupported": "지원 안 함",
    "error": "오류",
    "skipped": "건너뜀",
}


def _finding_dict(item: Finding | Mapping[str, Any]) -> dict[str, Any]:
    """Finding 또는 사전 항목을 JSON 직렬화 가능한 사전으로 변환"""
    if isinstance(item, Finding):
        return dict(item.to_dict())
    return {str(key): value for key, value in item.items()}


def _json_safe(value: Any) -> Any:
    """튜플 등 JSON 기본 변환을 사전/목록으로 정리"""
    if isinstance(value, Mapping):
        return {str(key): _json_safe(sub) for key, sub in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def build_report_payload(
    *,
    metadata: Mapping[str, Any],
    scenarios: Sequence[Mapping[str, Any]],
    steps: Sequence[Mapping[str, Any]],
    findings: Sequence[Finding | Mapping[str, Any]],
    captures: Sequence[Mapping[str, Any]],
    errors: Sequence[str | Mapping[str, Any]],
    fuzz: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """report.json 본문 사전 조립"""
    payload: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "metadata": _json_safe(metadata),
        "scenarios": _json_safe(list(scenarios)),
        "steps": _json_safe(list(steps)),
        "findings": [_json_safe(_finding_dict(item)) for item in findings],
        "captures": _json_safe(list(captures)),
        "errors": _json_safe(list(errors)),
    }
    if fuzz is not None:
        payload["fuzz"] = _json_safe(fuzz)
    return payload


def _esc(value: Any) -> str:
    """HTML 텍스트/속성용 이스케이프"""
    return html.escape("" if value is None else str(value), quote=True)


def _meta_rows(metadata: Mapping[str, Any]) -> str:
    """메타데이터 요약 표 행 생성"""
    labels: tuple[tuple[str, str], ...] = (
        ("seed", "시드"),
        ("platform", "플랫폼"),
        ("theme", "테마"),
        ("font_pt", "글꼴 크기(pt)"),
        ("size", "창 크기"),
        ("duration_ms", "소요 시간(ms)"),
        ("started_at", "실행 시각"),
    )
    rows: list[str] = []
    for key, label in labels:
        if key in metadata:
            rows.append(f"<tr><th>{_esc(label)}</th><td>{_esc(metadata[key])}</td></tr>")
    return "\n".join(rows)


def _findings_table(findings: Sequence[Mapping[str, Any]]) -> str:
    """발견 항목 표 생성"""
    if not findings:
        return '<p class="empty">발견된 문제가 없습니다.</p>'
    rows: list[str] = []
    for item in findings:
        severity = str(item.get("severity", ""))
        severity_label = SEVERITY_LABELS.get(severity, severity)
        capture = item.get("capture", "")
        capture_cell = f'<a href="{_esc(capture)}">{_esc(capture)}</a>' if capture else ""
        rows.append(
            "<tr>"
            f"<td>{_esc(item.get('condition', ''))}</td>"
            f"<td>{_esc(item.get('rule_id', ''))}</td>"
            f"<td>{_esc(severity_label)}</td>"
            f"<td>{_esc(item.get('scenario', ''))}</td>"
            f"<td>{_esc(item.get('step', ''))}</td>"
            f"<td>{_esc(item.get('widget', ''))}</td>"
            f"<td>{_esc(item.get('widget_class', ''))}</td>"
            f"<td class=\"detail\">{_esc(item.get('detail', ''))}</td>"
            f"<td>{capture_cell}</td>"
            "</tr>"
        )
    return (
        "<table><thead><tr>"
        "<th>조건</th><th>규칙</th><th>심각도</th><th>시나리오</th><th>단계</th>"
        "<th>위젯</th><th>클래스</th><th>내용</th><th>캡처</th>"
        "</tr></thead><tbody>\n"
        + "\n".join(rows)
        + "\n</tbody></table>"
    )


def _scenarios_table(scenarios: Sequence[Mapping[str, Any]]) -> str:
    """시나리오 실행 요약 표 생성"""
    rows: list[str] = []
    for scenario in scenarios:
        steps = scenario.get("steps", [])
        step_count = len(steps) if isinstance(steps, (list, tuple)) else 0
        status = str(scenario.get("status", ""))
        title = str(scenario.get("title", ""))
        rows.append(
            "<tr>"
            f"<td>{_esc(scenario.get('condition', ''))}</td>"
            f"<td>{_esc(scenario.get('scenario_id', ''))}</td>"
            f"<td>{_esc(title)}</td>"
            f"<td>{_esc(scenario.get('kind', ''))}</td>"
            f"<td>{_esc(STATUS_LABELS.get(status, status))}</td>"
            f"<td>{_esc(step_count)}</td>"
            "</tr>"
        )
    return (
        "<table><thead><tr>"
        "<th>조건</th><th>시나리오</th><th>제목</th><th>구분</th><th>상태</th><th>단계 수</th>"
        "</tr></thead><tbody>\n"
        + ("\n".join(rows) if rows else '<tr><td colspan="6">실행한 시나리오가 없습니다.</td></tr>')
        + "\n</tbody></table>"
    )


def _captures_section(captures: Sequence[Mapping[str, Any]]) -> str:
    """캡처 이미지 모음 생성"""
    if not captures:
        return '<p class="empty">저장된 캡처가 없습니다.</p>'
    items: list[str] = []
    for capture in captures:
        path = str(capture.get("capture", ""))
        if not path:
            continue
        cond = str(capture.get("condition", ""))
        prefix = f"{cond} / " if cond else ""
        caption = f"{prefix}{capture.get('scenario', '')} / {capture.get('step', '')} / {capture.get('widget', '')}"
        items.append(
            "<figure>"
            f'<a href="{_esc(path)}"><img src="{_esc(path)}" alt="{_esc(caption)}"></a>'
            f"<figcaption>{_esc(caption)}</figcaption>"
            "</figure>"
        )
    return "\n".join(items)


def _errors_section(errors: Sequence[Any]) -> str:
    """오류 목록 생성"""
    if not errors:
        return '<p class="empty">기록된 오류가 없습니다.</p>'
    items: list[str] = []
    for error in errors:
        if isinstance(error, Mapping):
            text = " / ".join(f"{key}: {value}" for key, value in error.items())
        else:
            text = str(error)
        items.append(f"<li>{_esc(text)}</li>")
    return "<ul>" + "".join(items) + "</ul>"


def _fuzz_section(fuzz: Mapping[str, Any]) -> str:
    """시드 퍼징 요약 HTML 생성"""
    summary_rows = (
        f"<tr><th>시드</th><td>{_esc(fuzz.get('seed', ''))}</td></tr>"
        f"<tr><th>요청 단계 수</th><td>{_esc(fuzz.get('requested_steps', ''))}</td></tr>"
    )
    outcomes = fuzz.get("outcomes", [])
    outcome_table = ""
    if isinstance(outcomes, list) and outcomes:
        rows: list[str] = []
        for item in outcomes:
            if not isinstance(item, Mapping):
                continue
            status_text = "실패" if item.get("failed") else "통과"
            repro = str(item.get("repro_path", ""))
            repro_cell = f'<a href="{_esc(repro)}">{_esc(repro)}</a>' if repro else ""
            rows.append(
                "<tr>"
                f"<td>{_esc(item.get('condition', ''))}</td>"
                f"<td>{_esc(item.get('executed_steps', ''))}</td>"
                f"<td>{_esc(status_text)}</td>"
                f"<td class=\"detail\">{_esc(item.get('failure_detail', ''))}</td>"
                f"<td>{repro_cell}</td>"
                "</tr>"
            )
        outcome_table = (
            "<table><thead><tr>"
            "<th>조건</th><th>실행 단계</th><th>결과</th><th>실패 내용</th><th>재현 파일</th>"
            "</tr></thead><tbody>\n"
            + "\n".join(rows)
            + "\n</tbody></table>"
        )
    return f"<h2>시드 퍼징</h2><table>{summary_rows}</table>{outcome_table}"


def render_report_html(payload: Mapping[str, Any]) -> str:
    """오프라인 한국어 요약 HTML 생성. 모든 문자열은 이스케이프"""
    metadata = payload.get("metadata", {})
    meta = metadata if isinstance(metadata, Mapping) else {}
    scenarios = payload.get("scenarios", [])
    scenario_list = scenarios if isinstance(scenarios, list) else []
    findings = payload.get("findings", [])
    finding_list = findings if isinstance(findings, list) else []
    captures = payload.get("captures", [])
    capture_list = captures if isinstance(captures, list) else []
    errors = payload.get("errors", [])
    error_list = errors if isinstance(errors, list) else []
    fuzz = payload.get("fuzz")
    fuzz_html = _fuzz_section(fuzz) if isinstance(fuzz, Mapping) else ""

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>실화면 UX 자동 탐색 리포트</title>
<style>
body {{ font-family: "Malgun Gothic", "Segoe UI", sans-serif; margin: 24px; color: #1f2328; background: #ffffff; }}
h1 {{ font-size: 22px; }}
h2 {{ font-size: 17px; margin-top: 28px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ border: 1px solid #d0d7de; padding: 6px 8px; text-align: left; vertical-align: top; }}
th {{ background: #f6f8fa; }}
td.detail {{ white-space: pre-wrap; word-break: break-word; }}
.empty {{ color: #57606a; }}
figure {{ display: inline-block; margin: 8px 12px 8px 0; vertical-align: top; }}
figure img {{ max-width: 420px; border: 1px solid #d0d7de; }}
figcaption {{ font-size: 12px; color: #57606a; }}
</style>
</head>
<body>
<h1>실화면 UX 자동 탐색 리포트</h1>
<h2>실행 정보</h2>
<table>{_meta_rows(meta)}</table>
<h2>발견 항목 ({len(finding_list)}건)</h2>
{_findings_table(finding_list)}
<h2>오류 ({len(error_list)}건)</h2>
{_errors_section(error_list)}
{fuzz_html}
<h2>시나리오</h2>
{_scenarios_table(scenario_list)}
<h2>캡처</h2>
{_captures_section(capture_list)}
</body>
</html>
"""


def write_reports(out_dir: str, payload: Mapping[str, Any]) -> tuple[str, str]:
    """report.json과 report.html을 출력 폴더에 저장하고 두 경로 반환"""
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, REPORT_JSON_NAME)
    html_path = os.path.join(out_dir, REPORT_HTML_NAME)
    with open(json_path, "w", encoding="utf-8") as json_file:
        json.dump(payload, json_file, ensure_ascii=False, indent=2)
        json_file.write("\n")
    with open(html_path, "w", encoding="utf-8") as html_file:
        html_file.write(render_report_html(payload))
    return json_path, html_path

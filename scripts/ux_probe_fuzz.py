"""시드 고정 무작위 UI 조작 계획과 재현 파일 생성 모듈

- 같은 시드와 단계 수는 항상 같은 허용 조작 순서를 만듦
- 예외나 규칙 위반이 나면 시드, 단계 수, 실패 내용, 직전 30단계 동작 로그를 repro_<seed>.json으로 저장
"""

from __future__ import annotations

import json
import os
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from scripts.ux_probe_rules import Finding

DEFAULT_FUZZ_STEPS: int = 150
REPRO_LOG_TAIL_LIMIT: int = 30
REPRO_PREFIX: str = "repro_"

FUZZ_TAB_COUNT: int = 5
FUZZ_COLUMN_PRESETS: tuple[str, ...] = (
    "default",
    "quality",
    "specs",
    "encode",
    "structure",
    "all",
)
FUZZ_SEARCH_QUERIES: tuple[str, ...] = ("clip", "가나다", "zzz", "1s", "영상")
FUZZ_POPUP_KINDS: tuple[str, ...] = (
    "settings",
    "exceptions",
    "shortcut_guide",
    "column_filter",
    "header_menu",
    "row_menu",
)
FUZZ_THEMES: tuple[str, ...] = ("dark", "light")
FUZZ_WINDOW_SIZES: tuple[tuple[int, int], ...] = (
    (900, 600),
    (1280, 800),
    (1024, 700),
    (800, 600),
)
FUZZ_PREVIEW_MODES: tuple[str, ...] = ("preview", "compare", "roundtrip")
FUZZ_SORT_COLUMNS: tuple[int, ...] = (0, 1, 2, 3, 4)

FUZZ_ACTION_TITLES: dict[str, str] = {
    "tab_switch": "탭 이동",
    "search": "검색어 입력",
    "clear_search": "검색어 지움",
    "column_preset": "열 프리셋 전환",
    "compact_toggle": "좁게 보기 전환",
    "group_collapse": "행 묶기/그룹 접힘 전환",
    "sort": "정렬 전환",
    "popup_open_esc": "팝업 열기와 Esc 닫기",
    "theme_switch": "테마 전환",
    "window_resize": "창 크기 변경",
    "window_maximize": "창 최대화 전환",
    "window_fullscreen": "전체화면 전환",
    "preview_compare_toggle": "미리 보기와 전후 비교 전환",
}


@dataclass(frozen=True)
class FuzzAction:
    """퍼징 단계 하나의 허용된 상태 전환"""

    name: str
    params: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """직렬화용 사전"""
        return {"action": self.name, "params": dict(self.params), "title": FUZZ_ACTION_TITLES.get(self.name, self.name)}


def _make_action(rng: random.Random) -> FuzzAction:
    """난수 생성기로 허용 조작 하나 선택"""
    name = rng.choice(tuple(FUZZ_ACTION_TITLES))
    if name == "tab_switch":
        return FuzzAction(name, {"index": rng.randrange(FUZZ_TAB_COUNT)})
    if name == "search":
        return FuzzAction(name, {"query": rng.choice(FUZZ_SEARCH_QUERIES)})
    if name == "clear_search":
        return FuzzAction(name, {})
    if name == "column_preset":
        return FuzzAction(name, {"preset": rng.choice(FUZZ_COLUMN_PRESETS)})
    if name == "compact_toggle":
        return FuzzAction(name, {})
    if name == "group_collapse":
        return FuzzAction(name, {"collapse": rng.choice((True, False))})
    if name == "sort":
        return FuzzAction(
            name,
            {"column": rng.choice(FUZZ_SORT_COLUMNS), "ascending": rng.choice((True, False))},
        )
    if name == "popup_open_esc":
        return FuzzAction(name, {"kind": rng.choice(FUZZ_POPUP_KINDS)})
    if name == "theme_switch":
        return FuzzAction(name, {"theme": rng.choice(FUZZ_THEMES)})
    if name == "window_resize":
        width, height = rng.choice(FUZZ_WINDOW_SIZES)
        return FuzzAction(name, {"width": width, "height": height})
    if name == "window_maximize":
        return FuzzAction(name, {"maximize": rng.choice((True, False))})
    if name == "window_fullscreen":
        return FuzzAction(name, {"fullscreen": rng.choice((True, False))})
    return FuzzAction(name, {"mode": rng.choice(FUZZ_PREVIEW_MODES)})


def generate_fuzz_plan(seed: int, steps: int = DEFAULT_FUZZ_STEPS) -> list[FuzzAction]:
    """시드와 단계 수로 결정적인 허용 조작 계획 생성"""
    if steps < 0:
        raise ValueError("단계 수는 0 이상이어야 합니다")
    rng = random.Random(seed)
    return [_make_action(rng) for _ in range(steps)]


def tail_action_log(
    entries: Sequence[Mapping[str, Any]],
    *,
    limit: int = REPRO_LOG_TAIL_LIMIT,
) -> list[dict[str, Any]]:
    """동작 로그의 마지막 limit개 항목을 사전 목록으로 복사"""
    if limit <= 0:
        return []
    return [{str(key): value for key, value in entry.items()} for entry in list(entries)[-limit:]]


def _finding_baseline_key(item: Finding | Mapping[str, Any]) -> tuple[str, str, str, str]:
    """퍼징 기준선 비교용 안정 키(단계, 캡처, 미세 좌표 제외)"""
    data = item.to_dict() if isinstance(item, Finding) else item
    return (
        str(data.get("rule_id", "")),
        str(data.get("widget_class", "")),
        str(data.get("path", "")),
        str(data.get("detail", "")),
    )


def _is_blocking_severity(severity: str) -> bool:
    """퍼징을 즉시 중단해야 하는 심각도(error/critical)인지 판별"""
    return severity.lower() in ("error", "critical")


def build_repro_payload(
    *,
    seed: int,
    failed_step: int,
    failure_detail: str,
    action_log: Sequence[Mapping[str, Any]],
    tail_limit: int = REPRO_LOG_TAIL_LIMIT,
    condition: str = "",
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """재현 파일 JSON에 담을 내용 조립"""
    payload: dict[str, Any] = {
        "condition": condition,
        "seed": seed,
        "failed_step": failed_step,
        "step_count": failed_step,
        "failure_detail": failure_detail,
        "action_log": tail_action_log(action_log, limit=tail_limit),
    }
    if metadata:
        for key in ("mode", "theme", "font_pt", "size"):
            if key in metadata:
                payload[key] = metadata[key]
    return payload


def write_repro_json(out_dir: str, payload: Mapping[str, Any]) -> str:
    """출력 폴더에 조건별 repro JSON 저장하고 경로 반환"""
    os.makedirs(out_dir, exist_ok=True)
    condition = str(payload.get("condition", "")).strip()
    seed = payload.get("seed", 0)
    filename = f"{REPRO_PREFIX}{condition}_seed{seed}.json" if condition else f"{REPRO_PREFIX}{seed}.json"
    path = os.path.join(out_dir, filename)
    with open(path, "w", encoding="utf-8") as repro_file:
        json.dump(payload, repro_file, ensure_ascii=False, indent=2)
        repro_file.write("\n")
    return path


@dataclass
class FuzzOutcome:
    """퍼징 실행 결과 요약"""

    seed: int
    requested_steps: int
    executed_steps: int
    action_log: list[dict[str, Any]] = field(default_factory=list)
    failure_detail: str = ""
    repro_path: str = ""
    findings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        """실패가 있었는지 여부"""
        return bool(self.failure_detail)


def run_fuzz_plan(
    *,
    seed: int,
    steps: int,
    apply_action: Callable[[FuzzAction, int], None],
    collect_findings: Callable[[FuzzAction, int], Sequence[Finding | Mapping[str, Any]]],
    out_dir: str | None = None,
    tail_limit: int = REPRO_LOG_TAIL_LIMIT,
    baseline_findings: Sequence[Finding | Mapping[str, Any]] = (),
    condition: str = "",
    repro_metadata: Mapping[str, Any] | None = None,
) -> FuzzOutcome:
    """생성한 계획을 순서대로 실행하고 예외나 신규 오류(error/critical)에서만 중단"""
    plan = generate_fuzz_plan(seed, steps)
    outcome = FuzzOutcome(seed=seed, requested_steps=steps, executed_steps=0)
    baseline_keys = {_finding_baseline_key(item) for item in baseline_findings}

    def save_repro(step_index: int) -> None:
        if out_dir is None:
            return
        payload = build_repro_payload(
            seed=seed,
            failed_step=step_index,
            failure_detail=outcome.failure_detail,
            action_log=outcome.action_log,
            tail_limit=tail_limit,
            condition=condition,
            metadata=repro_metadata,
        )
        outcome.repro_path = write_repro_json(out_dir, payload)

    for step_index, action in enumerate(plan, 1):
        entry: dict[str, Any] = {
            "step": step_index,
            "action": action.name,
            "params": dict(action.params),
            "ok": True,
        }
        outcome.action_log.append(entry)
        outcome.executed_steps = step_index
        try:
            apply_action(action, step_index)
        except Exception as error:  # - 탐색 도구가 단계 예외를 기록으로 남김
            entry["ok"] = False
            entry["error"] = f"{type(error).__name__}: {error}"
            outcome.failure_detail = f"단계 {step_index} 예외({action.name}): {type(error).__name__}: {error}"
            save_repro(step_index)
            break
        try:
            raw_findings = list(collect_findings(action, step_index))
        except Exception as error:  # - 검사기 예외도 실패 기록으로 남김
            entry["ok"] = False
            entry["error"] = f"검사기 예외: {type(error).__name__}: {error}"
            outcome.failure_detail = f"단계 {step_index} 검사기 예외({action.name}): {error}"
            save_repro(step_index)
            break
        new_dicts: list[dict[str, Any]] = []
        for item in raw_findings:
            if _finding_baseline_key(item) in baseline_keys:
                continue
            item_dict = item.to_dict() if isinstance(item, Finding) else dict(item)
            if condition and not item_dict.get("condition"):
                item_dict["condition"] = condition
            new_dicts.append(item_dict)
        if not new_dicts:
            continue
        outcome.findings.extend(new_dicts)
        entry["findings"] = [str(item.get("rule_id", "")) for item in new_dicts]
        blocking = [item for item in new_dicts if _is_blocking_severity(str(item.get("severity", "")))]
        if blocking:
            entry["ok"] = False
            first = blocking[0]
            outcome.failure_detail = (
                f"단계 {step_index} 규칙 위반({action.name}): "
                f"{first.get('rule_id', '')} {first.get('detail', '')}"
            )
            save_repro(step_index)
            break
    return outcome

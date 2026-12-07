---
name: flaky-sweep
description: >-
  Use this skill for the reviewer-driven routine that clears the open confirmed flaky-test backlog in one batch
  ("간헐 실패 정리", "간헐 실패 청소", "flaky-sweep"). Lists the backlog, characterizes each group with
  repeated runs, writes worker briefs, queues one low-priority test-only worker per group, and resolves each
  test in the ledger after its fix is merged. Started only when the user asks for it, never automatically.
---

# 간헐 실패 정리 루틴 (`flaky-sweep`)

목적: 간헐 실패 장부에 스스로 쌓인 열린 확정 테스트를 한 번에 정리한다. 기능 작업은 이미 막히지 않으므로(재실행 경고 통과) 이 루틴은 백로그를 비우는 도구다. 사용자가 "간헐 실패 정리"처럼 요청할 때만 시작하고, 자동으로 돌리지 않는다.

## 0. 준비

1. 장부와 스크립트는 `scripts/flaky_ledger.py`, `scripts/flaky_backlog.py`, `scripts/flaky_repeat.py`, `scripts/flaky_worker_rules.md`를 쓴다. 장부 경로는 검사 실행기와 같은 `resolve_log_path` 기준(로그 디렉터리의 `flaky-ledger.jsonl`)이다.
2. 워커는 브리지 규칙을 따르고, 정리 자체는 테스트만 고친다(`src/` 수정 금지, 단언 약화 금지).

## 1. 백로그 보기

```powershell
.venv\Scripts\python.exe scripts/flaky_backlog.py list
```

- 열린 확정 테스트를 관련 모듈(부모 패키지) 그룹으로 묶어 실패 횟수, 확정 횟수, 마지막 시각, 확정 계기(`auto-retry` 또는 수동)를 보여 준다
- 마지막 줄의 권장 워커 수를 배치 크기로 쓴다(그룹당 하나, 워커당 최대 25개)

## 2. 그룹마다 성격 파악

그룹마다 `scripts/flaky_repeat.py`로 재현을 확인하고, 원인을 순서 오염, 실제 타이밍 경쟁, 환경 문제로 나눈다.

1. 단독으로 `--times 20 --load 8` 실행
2. 순서 의존이 의심되면 장부가 보여 주는 앞 모듈을 앞에 두고 함께 실행(같은 줄에 모듈을 순서대로 적음)
3. 결과를 그룹마다 한 줄로 적는다: 매번 실패면 실제 경합, 섞이면 타이밍 경합, 통과만 하면 환경 문제다

## 3. 브리프 만들고 워커 큐에 넣기

```powershell
.venv\Scripts\python.exe scripts/flaky_backlog.py brief --out <브리프 폴더>
```

- 브리프 파일은 그룹마다 하나이고, 테스트 id, 횟수, 재현 줄(단독과 앞 모듈), 강화 규칙(`flaky_worker_rules.md`), `allowed_paths` 제안을 담는다. 브리지는 부르지 않고 파일만 만든다
- `worker-brief` 스킬로 그룹마다 워커 하나를 큐에 넣는다(우선순위는 낮게, 테스트 전용 수정, 단언 약화 금지)

## 4. 병합 뒤 재검증과 정리

1. 워커 병합 뒤 고친 테스트를 `scripts/flaky_repeat.py`로 20회, 부하를 걸어 돌려 0 실패를 확인한다
2. 통과하면 장부에서 그 테스트를 닫는다

```powershell
.venv\Scripts\python.exe scripts/flaky_backlog.py resolve <테스트 id...> --note <커밋 해시>
```

- 닫은 뒤 다시 실패하거나 확정되면 장부가 자동으로 다시 연다

## 5. 마무리

- 무엇을 고쳤는지 짧은 사람 확인(`add_human_check`)을 남긴다: 그룹, 고친 테스트, 바꾼 방식, 재검증 결과
- 닫지 못한 테스트(원인 미확정, 소스 경계 필요)는 이유와 함께 남긴다

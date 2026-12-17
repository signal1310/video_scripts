---
name: plan-close
description: >-
  Use this skill when closing a completed plan after all stages are merged
  ("계획 마감", "상시 문서 이관", "계획 완료 정리", "plan-close"). Graduates rules and
  measurements into docs/policy/, removes closed-plan traces and one-off scripts,
  records the preservation commit in INDEX.md, and deletes the plan folder.
---

# 계획 마감과 상시 문서 이관 (`plan-close`)

마감 기준과 이관 대상 분류는 [`docs/policy/README.md`](../../../docs/policy/README.md)의 "계획 마감 기준"을 정본으로 두고, 이 스킬은 실행 절차와 검증만 담는다. 운영 모드(`자동`/`확인`)와 관계없이 어떠한 경우라도 자동으로 진행하지 않으며, 실행 전과 폴더 삭제 전 반드시 사용자의 명시적 허락을 받는다.

## 1. 착수 전 확인

하나라도 미충족이면 중단하고 사유를 보고한다.

- 대상 계획 `docs/plans/<이름>/plan.md` `6.1`절 단계표의 모든 단계가 `병합` 또는 `완료`(혹은 명시적 보류/이관 확정) 상태임
- 미해결 감사 지적, 미처리 사용자 확인(`add_human_check`), 마감 정기 통합 리뷰(`docs/review.md` 8절) 누락이 없음(마감 직전 마지막 정기 리뷰는 Sonnet high 이상 급 모델의 서브 에이전트가 수행하고, 그 지적 수정도 같은 서브 에이전트가 직접 수행하며 워커나 다른 에이전트에 위임하지 않음)
- `git status -s`에 이번 마감과 무관한 미커밋 코드 변경이 섞여 있지 않음

## 2. 실행 절차 (7단계)

1. **마감 분류표 작성**: 대상 계획 폴더(`docs/plans/<이름>/` 아래 plan.md, HISTORY.md, measurements.md, refs 등)의 모든 절을 아래 4가지로 빠짐없이 분류해 사용자에게 요약 제시한다.
   - `(가)` 현행 도메인 동작 규칙, 경계, 예외 -> `docs/policy/<도메인>.md`
   - `(나)` 현행 상수 실측 근거, 채택/판정 기준, 기각된 대안과 재검토 조건 -> `docs/policy/calibration.md`
   - `(다)` 남은 후속 과제, 실기 확인, 용어, 구조 -> `docs/todo.md`, `docs/qa_checklist.md`, `docs/terminology/`, `docs/architecture.md`
   - `(라)` 일회성 기록(단계표, 작업 카드, 진행 기록, 커밋 목록, 폐지 절차) -> 삭제 대상
2. **영구 문서 이관 및 크기 기준 확인**: `(가)`~`(다)` 항목을 영구 문서에 반영한다. `docs/policy/`에는 현행 규칙, 설계 근거/기각 대안, 기준 코드 경로만 적고 구현 상세는 옮기지 않는다. 반영 후 파일이 30KB를 넘을 전망이면 주제별 분할안을 함께 제안한다.
3. **임시 계획/결정 번호 흔적 전수 청소**: `git grep`으로 저장소 전체(`src/`, `tests/`, `scripts/`, 상시 문서, 활성 계획서)에서 해당 계획 폴더명, `결정 <숫자>`, 계획 전용 단계/세션 ID 참조를 검색해 도메인 개념명 또는 `docs/policy/` 절 참조로 바꾼다. `src/`/`tests/` 수정이 필요하면 별도 정리 작업으로 먼저 병합하고 `check.ps1` 통과를 확인한다.
4. **계획 전용 1회성 `scripts/` 정리**: 해당 계획에서 만든 측정/조사 스크립트가 있으면 "상시 재사용 도구"와 "1회성 실험 스크립트"로 분류해 사용자 합의(`AGENTS.md` 7.1절) 뒤 1회성 스크립트와 연결 테스트/문서 참조를 함께 삭제한다(해당 없으면 건너뜀).
5. **`docs/plans/index.md` 완료 표 전환 및 폴더 삭제**:
   - `docs/plans/index.md`의 처리 순서 표에서 해당 계획 행을 제거한다. 완료 표에 `| <계획> | <완료일> | <보존 기준 커밋> | <마감 요약> |` 1줄을 추가한다. 보존 기준 커밋은 **폴더 삭제 직전 `HEAD` 커밋 해시**이며 `git show <해시>:docs/plans/<이름>/plan.md`와 `git show <해시>:docs/plans/<이름>/scope.json`으로 본문과 적용 범위를 복원한다.
   - 완료 표 열 구성은 `docs/plans/index.md`의 4열(`계획`, `완료일`, `보존 기준 커밋`, `마감 요약`)을 따른다.
   - 다른 활성 계획의 `선행 계획`, `대기 사유`에 이 계획이 남아 있으면 해제하거나 다음 선행으로 갱신한다.
   - `docs/plans/<이름>/` 폴더를 삭제한다.
6. **회귀 및 동기화 검증**: 아래 명령을 실행한다(코드/스크립트 변경이 있었으면 `check.ps1` 통과 확인).

```powershell
.venv\Scripts\python.exe scripts\verify_hygiene.py
cmd /c ".venv\Scripts\python.exe -m unittest -b tests.tools.test_metadata_sync tests.tools.test_check_meta_reminders 2>&1"
.venv\Scripts\python.exe scripts\check_meta_reminders.py
```

7. **마감 보고 및 커밋 대기**: 이관한 문서/절 목록, 삭제한 폴더와 스크립트, 이관한 후속 과제, 검증 결과를 보고하고 사용자의 `"커밋"` 지시 뒤에 마감 커밋을 만든다.

## 3. 금지 사항

- 운영 모드와 무관하게 사용자 허락 없이 자동으로 `plan-close`를 시작하거나 폴더를 삭제하지 않는다.
- 마감 분류표 확인 없이 `docs/plans/<이름>/` 폴더를 먼저 삭제하지 않는다.
- `docs/policy/`에 일회성 작업 경과, 커밋 해시 나열, 함수 시그니처 나열을 옮기지 않는다.
- 코드/스크립트 삭제나 메타 문서 마감을 사용자 합의 없이 임의로 커밋하지 않는다.

---
name: plan-new
description: >-
  Use this skill when creating a new plan or reordering plans under docs/plans/
  ("새 계획", "계획서 작성", "계획 추가", "plan-new"). Checks existing docs/policy/,
  writes docs/plans/<name>/plan.md from TEMPLATE.md, registers INDEX.md, and
  synchronizes dependent plans and TODO.md before waiting for user commit.
---

# 새 계획 작성과 등록 (`plan-new`)

단일 커밋으로 끝나는 소폭 버그 수정이나 단순 아이디어 메모에는 쓰지 않는다. 계획 단계 선택, 브리프 작성, 브리지 큐 투입은 하지 않는다(후속 `docs/review.md` 10절 계획 단계 진행 범위).

## 1. 사전 입력 확인

- 계획 슬러그(`kebab-case`, 기존 `docs/plans/` 폴더와 비중복)
- 목표와 비목표, 초기 상태(`idea`/`deciding`/`ready`/`hold`)
- 선행 계획과 적용 범위 글롭 후보

## 2. 실행 절차 (7단계)

1. **기존 정책 및 기각 대안 대조**: `docs/policy/README.md` 색인에서 대상 도메인 문서를 골라 현행 규칙, `AGENTS.md` 5절 불변식, `docs/policy/calibration.md`의 기각 대안과 재검토 조건을 먼저 확인한다. 기존 정책을 바꾸거나 기각 대안을 다시 꺼내는 항목은 계획서 `2.2`절(결정 대기)에 사유와 함께 명시한다.
2. **진행 중 계획 및 `docs/todo.md` 관계 파악**: `docs/plans/index.md`의 처리 순서 표, 계획별 `docs/plans/<이름>/scope.json`, `docs/todo.md`를 읽어 선행 관계, 적용 범위 겹침, 타 계획 역참조 필요 대상을 정리한다.
3. **`docs/plans/template.md` 뼈대 작성**: `docs/plans/<이름>/plan.md`를 `docs/plans/template.md`에서 복사해 `0`~`8`절 고정 구조로 채운다. 머리말 표(계획 경로, 절 안내, 표기, 개정), `한눈에 보기`(목표/배경/진행 상황/다음 작업, 단계 요약, 결정 대기), 단계표 필수/선택 열, 60KB 초과 시 분할과 `docs/plans/<이름>/refs/` 배치까지 `docs/plans/template.md`를 따른다. 기준 커밋 해시는 `3`절("현재 상태")에 적고, `2.1` 승인 표에는 사용자가 실제로 승인한 결정만 넣으며 미승인 항목은 `2.2`로 분리한다.
4. **`docs/plans/index.md` 등록 및 순서 조정**: 처리 순서 표의 원하는 위치에 `계획`, `상태`, `선행 계획`, `대기 사유`를 채우고 `상태`를 계획 본문 머리말과 맞춘다. 적용 범위는 `docs/plans/<이름>/scope.json`에 저장소 기준 상대 경로와 글롭의 JSON 문자열 배열로 저장하고 본문 규칙 절에서 링크한다. 범위가 미정인 `idea`는 `[]`를 쓴다. 글롭은 실제 경로에 매칭되어야 하며, 아직 만들지 않은 경로는 존재하는 상위 경로의 글롭으로 적는다(예: `docs/**`).
5. **연관 계획 및 `docs/todo.md` 역참조 동기화**: 뒤로 밀리거나 선행 조건이 바뀐 후속 계획의 `계획 경로`, `진행 상황`, `다음 작업`, `6.1` 선행, `부록. 개정 이력`을 갱신하고 `docs/todo.md` 관련 항목에 링크를 연결한다.
6. **서식 확인(수동)과 자동 검증**: LF 줄바꿈, 한글 외 ASCII 밖 문자 0건, 최소 공백 표는 자동 검사가 없으므로 직접 확인한 뒤 아래 명령을 실행한다.

```powershell
.venv\Scripts\python.exe scripts\verify_hygiene.py
cmd /c ".venv\Scripts\python.exe -m unittest -b tests.tools.test_metadata_sync tests.tools.test_check_meta_reminders 2>&1"
.venv\Scripts\python.exe scripts\check_meta_reminders.py
```

7. **보고 및 커밋 대기**: 신설 경로, `docs/plans/index.md` 순서 변경, 결정 대기 항목을 간결히 보고하고 `docs/review.md` 4절에 따라 사용자가 `"커밋"`이라고 답하기 전까지 커밋하지 않는다.

## 3. 금지 사항

- 기존 계획의 `2.1` 승인 표와 `"승인"` 표기를 임의로 수정하지 않는다.
- 계획서 작성 턴에서 앱 코드(`src/`, `tests/`)를 수정하거나 구현 워커를 시작하지 않는다.
- 계획 단계 선택, 브리프 작성, 브리지 큐 투입은 하지 않는다.
- 상시 문서에 전체 파일 수/줄 수 같은 변동 수치를 쓰지 않는다(실측 근거는 계획서 `3`절 기준 커밋 표기와 함께만 기재).

# 프로그램 동작 정책 기준화 및 계획 수명 주기 개편

> **상태 `ready`** | 영구 프로그램 정책 문서(`docs/policy/`) 전수 구축, 계획 입구/출구 스킬(`plan-new`, `plan-close`) 신설, 닫힌 계획 흔적(코드, 도움말, 문서, 1회성 스크립트) 정리와 `docs/plans/done/` 폐지 계획 | 4판 (2026-12-15)

| 항목 | 내용 |
|---|---|
| 위치 | `docs/plans/policy-and-lifecycle/PLAN.md` (선행 계획: `docs/plans/done/codebase-cleanup/PLAN.md`, 후속 계획: `docs/plans/module-health-and-extensibility/PLAN.md`, 관련 문서: `AGENTS.md`, `REVIEW.md`, `docs/plans/INDEX.md`, `docs/plans/TEMPLATE.md`, `TODO.md`, `docs/QA_CHECKLIST.md`) |
| 문서 위치(`TEMPLATE.md` 뼈대) | 규칙 절 0절, 승인 표 2.1절, 단계표 6.1절, 진행 기록 8절 |
| 표기 | `확인`은 `a19e547` 기준 저장소 실측 사실. `미확인`은 전수 조사(`1-1`)와 스크립트 분류(`2-3`) 시 확정할 사항 |
| 개정 | 판 변경 내용은 문서 끝 "부록. 개정 이력" |

---

## 한눈에 보기

> 완료된 계획서에 섞여 있는 영구 동작 정책과 실측 근거를 프로그램 전체 코드 분석과 함께 `docs/policy/`로 졸업시키고, 계획서가 끝나면 정책 반영 뒤 폴더째 삭제하는 순환 수명 주기(`plan-new` -> 실행 -> `plan-close`)로 전환한다.

| | |
|---|---|
| **무엇을** | 영구 도메인 정책 문서(`docs/policy/` 5개 도메인 + `README.md` 색인) 1판 전수 구축(`0-1`~`1-2`), 사용자 도움말 UI 3곳과 코드/테스트/상시 문서/1회성 옛 `scripts/`의 닫힌 계획 흔적 정리(`2-1a`~`2-3`), `plan-new`/`plan-close` 스킬 신설과 기존 스킬/메타문서/자동 검사 동기화 및 `docs/plans/done/` 폐지(`3-1`~`3-3`) |
| **왜** | `docs/plans/done/`(5개 파일, 약 887KB)에 일회성 작업 기록과 영구 프로그램 정책/실측 근거가 혼재되어 `결정 N`, `12.N절` 같은 임시 번호가 `src/`(48개 파일 90줄)와 사용자 도움말 UI(3곳)까지 퍼졌고, 닫힌 계획을 삭제할 판단 기준과 1회성 `scripts/` 정리 절차도 없기 때문 |
| **지금 어디** | `1-2` 정책 1판 5개 도메인 작성 및 교차 검토 완료, `2단계`(`2-1a`, `2-1b`, `2-2`) 착수 |
| **다음 한 걸음** | `2-1a`/`2-1b` 워커 정리 + `2-2` 상시 문서 정리(`2-3` 전 `P6` 합의) |

**단계 로드맵**

| 묶음 | 단계 | 사용자가 얻는 것 | 조건 |
|---|---|---|---|
| **0단계** 정책 체계 확정 | `0-1` | `docs/policy/` 입주 기준, 문서 5축 경계, 계획 졸업 체크리스트 기준 확정 | `codebase-cleanup` 마감 완료 |
| **1단계** 전수 조사 및 `docs/policy/` 1판 구축 | `1-1`~`1-2` | 프로그램 전체 도메인의 동작 규칙, 설계 의도, 기각 대안, 상수 실측 근거를 담은 단일 영구 기준 문서 확보 | 0단계 완료, `P5` 사용자 확인 |
| **2단계** 닫힌 계획 흔적 및 1회성 잔재 정리 | `2-1a`~`2-3` | 도움말 UI의 내부 번호 노출 제거, 코드/테스트/문서의 `결정 N`/`12.N절` 제거, `TODO.md` 슬림화, `QA_CHECKLIST.md` 상시화, 1회성 옛 `scripts/` 정리 | 1단계 완료(`2-3`은 `P6` 사용자 합의) |
| **3단계** 스킬, 메타문서, 자동 검사 및 `done/` 폐지 | `3-1`~`3-3` | `plan-new`/`plan-close` 순환 수명 주기 정착, 예산 감시와 회귀 방지 자동화, `docs/plans/done/` 원자적 폐지 | 2단계 완료 |

**결정 대기**: `P6`(`scripts/` 1회성 실험 스크립트 삭제 대상 목록, `2-3` 전), `P7`(저장소 밖 전역 브리지 스킬 동기화 여부, `3-1`).

---

## 0. 작업 규칙

전역 규칙(`AGENTS.md`, `REVIEW.md`) 위에 이 계획에만 적용하는 규칙을 둔다.

1. **앱 동작 불변 경계**:
   - 이 계획은 문서, 스킬, 코드 주석/독스트링, 사용자 도움말 UI 문구(내부 번호 `결정 33`/`결정 18` 제거), 도구/메타 테스트, 합의된 1회성 옛 측정 스크립트 정리에 한정한다.
   - 앱의 판정/분석/인코딩/저장소 로직, 설정 JSONC 키, SQLite 스키마, GUI 위젯 배치는 바꾸지 않는다.
2. **과거 설계 의도(Why) 추정 금지**:
   - `1-1`~`1-2`에서 프로그램 전체 코드를 분석해 `docs/policy/` 1판을 작성할 때, 코드로 직접 확인한 현행 동작 규칙과 경계는 사실대로 적되 배경 기록이 없는 설계 의도(Why)는 추정해 지어내지 않는다.
   - 코드 주석, 기존 문서, Git 기록에 근거가 확인된 Why와 기각 대안만 기록한다. 선정 이유가 확인되지 않은 정책과 수치는 현행 값을 기록하고 별도 목록에 모아 추후 사용자 검토를 받는다(`P5`).
3. **상시 문서 5축 경계(중복 금지)**:
   - 개발/검토/검증 규칙: `AGENTS.md`, `REVIEW.md`
   - 계층/패키지/실행 흐름/저장소 구조: `ARCHITECTURE.md`
   - 사용자 노출 용어/표기/코드 식별자 명명: `docs/terminology/`
   - 사용자 조작법/단축키/예외 규칙 문법: `docs/USER_GUIDE.md`
   - 프로그램 동작 규칙/경계/설계 의도/기각 대안/상수 실측 근거: `docs/policy/`
   - `docs/policy/`에는 함수 시그니처 나열, 위젯 배치 상세, 단순 버그 수정 경위, 파일 수/줄 수 같은 변동 수치를 쓰지 않고 기준 코드 경로만 가리킨다.
4. **도메인 개념명 참조 규칙**:
   - `docs/policy/` 제목과 코드 주석, 테스트 독스트링, 도움말 문구, 상시 문서에는 `결정 N`, `12.N절`, `P3-A-D2`, `E2-3` 같은 임시 계획/세션 번호를 쓰지 않는다.
   - 항상 도메인 개념명(예: `키프레임 교정 품질 자동 조정`, `스트림 매핑 규칙`, `10비트 SDR 유지 정책`)을 쓰고, 여러 모듈에 걸치는 정책이나 실측 상수 근거만 `docs/policy/<파일>.md` 절을 가리킨다.
5. **1회성 `scripts/` 대량 제거 안전 규칙**:
   - `AGENTS.md` 7.1절(대량 제거 사전 합의)에 따라 `2-3`에서는 먼저 `scripts/` 전체를 "상시 유지 도구"와 "완료된 옛 계획 1회성 스크립트"로 나눈 표를 사용자에게 제시해 삭제 범위를 확정(`P6`)한다.
   - 삭제 대상과 연결된 테스트(`tests/tools/`)와 문서 참조를 함께 확인하고 정리한다.
6. **서식, 스킬 동기화, 메타 커밋 규칙**:
   - 모든 문서, 스킬, 주석은 `AGENTS.md` 4절(한글 외 ASCII 밖 문자 금지, 최소 공백 표 서식)을 지킨다.
   - `.agents/skills/`를 추가/수정한 단계에서는 반드시 `python scripts/sync_skills.py --write`로 `.claude/skills/` 사본을 재생성하고 `README.md` 스킬 표, `ARCHITECTURE.md` 스킬 목록을 함께 갱신한다.
   - 메타 문서 커밋은 `REVIEW.md` 4절에 따라 사용자의 "커밋" 지시 뒤에만 수행한다.

---

## 1. 배경과 목표

### 1.1 출발점 (`a19e547` 기준 실측)

1. **`docs/plans/done/`의 수명 혼재와 비대화**:
   - 완료된 2개 계획(`direct-encoding`, `video-engineering-policy`)의 5개 파일이 총 5,535줄(약 887KB)로 작업 트리에 남아 있다.
   - 일회성 작업 기록(`HISTORY.md` 300KB, `REVIEW_6B.md` 174KB, 작업 카드 등 전체의 약 90%)과 영구 동작 정책/상수 실측 근거(약 10%)가 한 폴더에 묶여 있어, 아까운 정보와 버려도 되는 정보를 가르기 어렵고 폴더를 삭제하지 못하고 있다.
2. **임시 계획/결정 번호의 저장소 전역 침투**:
   - `src/`: 48개 파일 90줄에 `결정 N`, `12.N절`, `docs/plans/done/...` 참조가 남아 있으며, 그중 **사용자 노출 도움말 UI 3곳**(`src/gui/help/help_concepts_cost.py`, `src/gui/help/help_concepts_rules.py`, `src/gui/help/glossary_data.py`)에 `결정 33`, `결정 18`이 직접 노출되어 있다.
   - `tests/` 23개 파일 36줄, `scripts/` 9개 파일 14줄(`policy_bdrate.py`의 `video-engineering-policy/PLAN.md` 4.3절 직접 참조 포함), `TODO.md` 23줄, `docs/QA_CHECKLIST.md` 39줄, `docs/terminology/` 2개 파일 5줄, `REVIEW.md` 2줄, 활성 계획서 9줄에 닫힌 계획 흔적이 남아 있다.
3. **초기 도메인 정책의 무문서화와 부수 메타 드리프트**:
   - `done/` 두 계획은 최근 인코딩/화질 분석 중심이라 초기부터 존재한 핵심 도메인(판정 정책 체인, 예외 규칙 AST 보안 경계, 4단계 프로빙/캐시, 설정 키 승계, 데이터 정리/진단, 전역 UX 보호 동작)의 정책 문서가 없다.
   - `scripts/` 루트에 상시 도구와 옛 계획 1회성 실험 스크립트(`measure_5d_*.py`, `measure_e2e_6b.py`, `investigate_*.py` 등)가 구분 없이 섞여 있고, `docs/plans/REVIEW_LOG.md`의 순환 규칙, `check_meta_reminders.py`의 `REVIEW.md`/`TODO.md`/`REVIEW_LOG.md` 예산 감시, `.agents/skills/setting/SKILL.md`의 설정 경로(`src/gui/dialogs/` -> `src/gui/settings/`) 갱신이 비어 있다.

### 1.2 목표

1. **프로그램 전체 동작 정책의 영구 단일 기준(`docs/policy/`) 확립**: 전수 코드 분석과 `docs/plans/done/` 졸업을 함께 수행해, 어떤 후속 기능이 와도 도메인 단위로 수평 확장되는 1판 정책 기준선을 만든다.
2. **일회성 계획서의 완결된 수명 주기 정착**: `plan-new`(입구) -> 실행 -> `plan-close`(정책 졸업, 흔적 청소, 1회성 스크립트 정리, 폴더 삭제) 순환 구조를 스킬, 메타문서, 자동 검사로 고정하고 `docs/plans/done/`을 폐지한다.
3. **후속 리팩터링(`module-health-and-extensibility`) 이전 잔재 청소**: 코드, 도움말 UI, 테스트, 상시 문서, 1회성 스크립트의 닫힌 계획 흔적을 먼저 걷어내어 이후 워커들이 낡은 번호를 복제하지 않게 한다.

---

## 2. 결정

### 2.1 확정한 결정 (승인 표)

| 번호 | 결정 | 승인일 |
|---|---|---|
| **P1** | `codebase-cleanup` 마감 뒤 `module-health-and-extensibility`보다 먼저 프로그램 동작 정책 기준화 및 계획 수명 주기 개편(`policy-and-lifecycle`)을 배치해 수행한다 | 2026-12-15 |
| **P2** | 영구 프로그램 동작 정책 문서(`docs/policy/` 5개 도메인 + `README.md` 색인)를 프로그램 전체 코드 분석과 `docs/plans/done/` 졸업을 함께 수행해 1판으로 구축하고, 별도 `docs/adr/`와 `CHANGELOG.md`는 신설하지 않는다 | 2026-12-15 |
| **P3** | 완료된 계획서는 `docs/plans/done/`에 보관하지 않고 졸업 체크리스트 통과 후 폴더를 삭제하며, `docs/plans/INDEX.md` 완료 표에 완료일, 마감 커밋(또는 태그), 졸업 요약 1줄만 남긴다 | 2026-12-15 |
| **P4** | 계획 수명 주기 스킬(`plan-new`, `plan-close`)을 신설하고 기존 스킬(`sync`, `review`, `periodic-review`, `setting`)과 메타문서(`AGENTS.md`, `REVIEW.md`, `README.md`, `ARCHITECTURE.md`, `TODO.md`, `docs/QA_CHECKLIST.md`, `REVIEW_LOG.md`), 자동 검사(`check_meta_reminders.py`, `test_metadata_sync.py`)를 이에 맞춘다 | 2026-12-15 |
| **P5** | 선정 이유가 확인되지 않은 기존 정책과 수치도 현행 정책에 기록하고, 이유가 없는 항목을 별도 목록으로 모아 사용자가 추후 검토한다 | 2026-12-15 |
| **P8** | `codebase-cleanup` 마감본을 이번 계획의 졸업 대상에 포함하고 `3-3`에서 `done/`과 함께 삭제한다 | 2026-12-15 |

### 2.2 결정 상태

| 번호 | 항목 | 상태 | 설명 |
|---|---|---|---|
| **P6** | `scripts/` 1회성 옛 계획 실험 스크립트 삭제 범위 | 미결정(`2-3` 전 확정) | 상시 도구 vs 1회성 실험 스크립트 전수 분류 표를 제시하고 삭제 목록 합의(`AGENTS.md` 7.1절) |
| **P7** | 저장소 밖 전역 브리지 스킬 동기화 여부 | 미결정(`3-1` 시 선택) | 전역 `worker-brief`, `bridge-loop` 스킬에 `docs/policy/` 참조 및 `plan-close` 호출 안내 반영 여부 |

---

## 3. 현재 상태 (확인)

기준 커밋: `a19e547`.

- **`docs/plans/done/` 현황 (5개 파일, 5,535줄, 약 887KB)**:
  - `direct-encoding/PLAN.md`(677줄, 78.1KB): 3절/8절에 현행 유효 정책 일부 포함, 나머지 절은 이미 반영 완료되었거나 일회성 계획 기록.
  - `direct-encoding/HISTORY.md`(1,192줄, 300.1KB): 완료 단계 기록, 구버전 원문, 폐지 절차/샤나 근거. 승인 용어는 이미 `docs/terminology/`로 졸업 완료.
  - `direct-encoding/MEASUREMENTS.md`(1,676줄, 235.6KB): `12.15`~`12.17`, `12.19`, `12.21`~`12.23`, `12.25`, `12.31`~`12.39`, `12.43`~`12.44절`이 현재 코드 상수 근거 및 기각 실험을 담고 있음(`12.45절`은 `encode-eta-accuracy`로 이관 완료).
  - `direct-encoding/REVIEW_6B.md`(1,013줄, 173.7KB): 21개 세션 검토 기록. 미확인 실기 항목은 `docs/QA_CHECKLIST.md`, 남은 테스트 공백은 `TODO.md`에 이미 이관 완료.
  - `video-engineering-policy/PLAN.md`(977줄, 99.9KB): 4절(표본, 지표, 4.3절 채택/판정 표)이 `scripts/policy_bdrate.py`의 기준이며 나머지는 완료된 실행 계획/작업 카드(7절 450줄).
- **저장소 전역 닫힌 계획 흔적**:
  - `src/`: 48개 파일 90줄. 사용자 노출 도움말 문자열 3곳 포함(`src/gui/help/help_concepts_cost.py`, `src/gui/help/help_concepts_rules.py`, `src/gui/help/glossary_data.py`).
  - `tests/`: 23개 파일 36줄. `scripts/`: 9개 파일 14줄.
  - 상시 문서: `TODO.md` 23줄, `docs/QA_CHECKLIST.md` 39줄, `docs/terminology/` 5줄(`encode.md` 2줄, `settings_dialogs.md` 3줄), `REVIEW.md` 2줄.
  - `AGENTS.md`, `ARCHITECTURE.md`, `README.md`, `CLAUDE.md`, `docs/USER_GUIDE.md`: 0건.
- **메타 도구 및 스킬 현황**:
  - `.agents/skills/setting/SKILL.md` 13줄이 이전 경로 `src/gui/dialogs/`를 가리킴(실제 경로 `src/gui/settings/`).
  - `scripts/check_meta_reminders.py`는 `AGENTS.md`(20KB), `ARCHITECTURE.md`(30KB), `README.md`(20KB), `docs/terminology/*.md`(30KB)만 크기 예산을 감시하고 `REVIEW.md`, `TODO.md`, `docs/plans/REVIEW_LOG.md`는 누락.
  - `tests/tools/test_metadata_sync.py`의 `_plan_folders()`와 `test_index_status_matches_plan_header`가 `docs/plans/done/` 존재를 전제함.
  - `TODO.md` 9절의 `next-plan` 스킬 항목은 `plan-new`/`plan-close` 설계와 이름, 범위, 신설 시점이 겹치며 두 문서가 서로를 참조하지 않는다. 같은 절의 `AGENTS.md` 0.1 문서 지도 추가 지시는 이미 반영되어 있음(`AGENTS.md` 0.1절).

---

## 4. 설계

### 4.1 `docs/policy/` 구조 및 입주 기준

`docs/terminology/`와 같은 1단계 도메인 문서 구조로 6개 파일을 두고, 새 도메인이 생기면 수평 파일 1개 추가와 `README.md` 색인 1행 추가로 확장한다.

| 파일 | 다루는 범위 (항상 현행 진실만 유지) |
|---|---|
| `docs/policy/README.md` | 도메인 색인, 입주 기준(넣을 것/빼야 할 것), 상시 문서 5축 경계, 파일 크기 예산(30KB)과 수평 분할 기준, 변경/졸업 절차 |
| `docs/policy/evaluation.md` | `B_opt` 화질 등급 경계, 정책 체인 우선순위, 용량 추정 모델과 보정 규칙, 축소(규격 vs 연속 배율, 미세 축소 가드), 예외 규칙 문법과 AST 화이트리스트 보안 경계 |
| `docs/policy/analysis.md` | 파일 탐색/지문/4단계 프로빙 전략, 분석 캐시 보존과 무효화 규칙, 화질 분석(검은 띠/비검은 평탄 여백/활성 화면 90% 경계/구간별 차이, 9지점 왕복 측정, 조기 종료, HDR/VR/인터레이스 보호), 전후 비교(동기화, 1:1 물리 픽셀) |
| `docs/policy/encoding.md` | 인코딩 계획(스트림 매핑/제외, 컨테이너, 디코딩 기본값과 CPU 폴백, 10비트 SDR 유지/선택), 사후 게이트 목적별 기준과 비파괴 배치, 품질 제어(키프레임 교정 자동 조정, 정밀 결정, 사전 예측, 조기 중단), 배치 실행(동시 수, 일시중지/재개, 절전, 임시 파일, 재인코딩 태그/이력, 완료 시각 예측) |
| `docs/policy/app-data-and-ux.md` | 설정 키 승계와 하위 호환/폐기 기준, SQLite 저장소 손상 보존과 재생성 캐시 구분, 데이터 정리/백업 보호 범위, 진단/비정상 종료/로그 순환, 전역 UX 동작 정책(공유 핸들 잠금 해제, 창 활성화 외부 변경 점검, 재생 중 파일 삭제/이름바꾸기 보호, 되돌리기) |
| `docs/policy/calibration.md` | 현재 코드 상수의 실측 근거 요약표(상수명, 코드 위치, 근거 요약/측정일, 한계/재측정 조건 - `AGENTS.md` 7.1절 근거 동기화 단일 대상), `measure_policy.py`/`policy_bdrate.py` 표본 구성과 BD-Rate 채택/판정 규칙, 기각된 실험과 재검토 조건 |

- **도메인별 소유 매핑(`1-1` 5분할 전수 조사 기준)**: 단일 세션 컨텍스트 한계와 도메인 간 중복을 막기 위해 `1-1` 조사를 아래 5개 묶음으로 나눠 읽기 전용 초안을 모으고 `1-2`에서 교차 중복을 제거한다.
- `codebase-cleanup` 마감본도 졸업 분류 대상으로 조사하고 해당 도메인과 상시 문서에 반영한다(`P8`).

| 정책 파일 | 소유 `src/` 패키지 및 모듈 범위 | `done/` 추출 원천 |
|---|---|---|
| `docs/policy/evaluation.md` | `src/core/evaluation/`, `src/core/` 직속(`smart_action.py`, `resolution_tiers.py`, `models.py` 판정 어휘) | `direct-encoding/PLAN.md` 3절/8절(결정 2~6, 15, 19, 25 등 판정 축) |
| `docs/policy/analysis.md` | `src/core/analysis/`, `src/service/` 직속(프로빙, 분석 저장소, 캐시), `src/service/frame_analysis/`, `src/gui/compare/`, `src/gui/preview/`(비교/여백 동작 정책) | `direct-encoding/PLAN.md` 3절/8절(결정 19, 20, 27 VR/HDR, 30, 34) |
| `docs/policy/encoding.md` | `src/core/encode/`, `src/core/` 직속(`encoder_specs.py`, `precise_tune_policy.py`, `sample_points.py`, `mp4_*`), `src/service/encode/` | `direct-encoding/PLAN.md` 3절/8절(결정 7~11, 14, 16~18, 22~24, 27~29, 33) |
| `docs/policy/app-data-and-ux.md` | `src/core/settings/`, `src/core/diagnostics/`, `src/core/config.py`, `src/service/data_cleanup_service.py`, `src/service/analysis_connection.py`, `src/gui/` 전역 UX 동작(공유 핸들, 외부 변경 점검, 삭제 보호, 되돌리기) | `direct-encoding/PLAN.md` 3절/8절(결정 24, 31, 32) 및 현행 코드 전수 조사 |
| `docs/policy/calibration.md` | `src/core/quality_target.py`, `src/core/encode/quality_tuning.py`, `src/core/analysis/frame_analysis.py`/`frame_scan.py`/`frame_margins.py` 상수, `scripts/policy_bdrate.py`, `scripts/measure_policy.py` | `direct-encoding/MEASUREMENTS.md` 12.15~12.44절 핵심 실측, `video-engineering-policy/PLAN.md` 4절(4.1~4.3절), `TODO.md` 실측 메모 |

- **정책 항목 표준 뼈대(`evaluation.md`, `analysis.md`, `encoding.md`, `app-data-and-ux.md` 공통)**:

````markdown
## <도메인 개념명>

- **현행 규칙**: <동작, 우선순위, 경계 조건, 예외/건너뜀 기준을 2~5줄 개조식으로 기술>
- **설계 근거와 기각 대안**: <확인된 Why, 기각한 대안과 재검토 조건. 선정 이유가 확인되지 않은 항목은 별도 목록에 기록>
- **기준 코드**: `<대표 모듈 경로>` (필요 시 관련 상수/테스트 경로)
````

- **`calibration.md` 3개 섹션 스키마**:
  1. **상수 실측 근거 요약표**: `| 상수 / 설정 | 코드 위치 | 현행 값과 역할 | 실측 근거(표본, 날짜, 핵심 수치) | 한계 및 재측정 조건 |`
  2. **인코딩 정책 채택/판정 규칙**: 표본 배정 원칙, BD-Rate 계산/지표, `scripts/policy_bdrate.py` 판정 순서 표
  3. **기각된 대안 및 재검토 조건 표**: `| 항목 | 시험 조건과 결과 요약 | 기각/보류 사유 | 재검토 조건 |`
- **비대화 방지**: 파일당 30KB를 상한 예산으로 두고(`check_meta_reminders.py` 감시), 초과 시 기능 단위 1단계 수평 분할(예: `encoding-pipeline.md`, `encoding-batch.md`)을 검토한다.

### 4.2 계획 수명 주기와 `docs/plans/done/` 폐지 설계

1. **입구(`plan-new` 스킬)**: 새 계획 작성 시 (1) `docs/policy/` 기존 규칙/기각 대안 사전 대조, (2) `TEMPLATE.md` 0~8절 뼈대 작성, (3) `INDEX.md` 순서/선행/적용 범위 등록 및 겹침 확인, (4) 타 계획 선행/역참조와 `TODO.md` 링크 동기화, (5) `verify_hygiene.py`, `test_metadata_sync`, `check_meta_reminders.py` 검증을 표준 절차로 수행한다.
2. **출구(`plan-close` 스킬)**: 계획의 모든 단계가 병합된 뒤 (1) 완료 조건 확인, (2) 4단계 졸업 분류(동작 규칙 -> `docs/policy/`, 상수 근거/기각 대안 -> `docs/policy/calibration.md`, 용어 -> `docs/terminology/`, 남은 후속/실기 -> `TODO.md`/`docs/QA_CHECKLIST.md`), (3) 코드/테스트/도움말/문서에서 해당 계획의 임시 번호 잔재 0건 확인, (4) 계획 전용 1회성 `scripts/` 정리, (5) `INDEX.md` 완료 표에 `| 계획 | 완료일 | 보존 기준 커밋 | 졸업 요약 |` 1줄 기록 후 `docs/plans/<이름>/` 폴더 삭제를 한 흐름으로 수행한다.
   - **보존 기준 커밋 규칙**: 삭제 커밋 자신의 해시는 커밋 전에 알 수 없고 삭제 후 원문도 없으므로, 완료 표에는 반드시 **폴더 삭제 직전 `HEAD` 커밋 해시**를 적는다(`git show <해시>:docs/plans/<이름>/PLAN.md`로 삭제 직전 최종본 즉시 조회 가능).
3. **`INDEX.md`와 `TEMPLATE.md` 개정**: `done/` 이동 규칙을 "졸업 체크리스트 통과 후 폴더 삭제"로 교체하고, `TEMPLATE.md`에는 졸업 기준 정본(`docs/policy/README.md`의 "계획 졸업 기준")을 가리키는 1줄만 추가해 절차를 복제하지 않으며, 옛 계획(`direct-encoding`, `video-engineering-policy`) 예외 문구를 제거한다.

### 4.3 코드, 도움말 UI, 상시 문서, `scripts/` 정리 설계

- **코드/테스트/도움말/유지 스크립트 정리 2분할(단일 워커 70파일 과대 방지)**:
  - **`2-1a` (코어 + 유지 스크립트)**: `src/core/`, `tests/core/`, 유지 대상 `scripts/`(예: `scripts/policy_bdrate.py`가 `docs/policy/calibration.md`를 가리키게 수정)의 `결정 N`, `12.N절`, `docs/plans/done/` 주석을 도메인 개념명 또는 `docs/policy/` 절 이름으로 교체.
  - **`2-1b` (서비스 + GUI + 도움말 UI 3곳)**: `src/service/`, `src/gui/`, `tests/service/`, `tests/gui/`의 주석 정리와 함께 사용자 노출 도움말 UI 3곳(`help_concepts_cost.py`, `help_concepts_rules.py`의 `결정 33`, `glossary_data.py`의 `결정 18` 검색어)을 `docs/terminology/encode.md` 표준어(`품질값 자동 조정`, `키프레임 교정`)로 정리. `AGENTS.md` 3.1절에 따라 완료 보고에 **도움말 변경 전후 문구 전문**을 기재하고 대응 GUI 도움말 테스트를 갱신한다.
  - 국소적 Why는 주석만으로 자립시키고, 여러 모듈에 걸치는 교차 정책이나 상수 실측 근거만 `docs/policy/<파일>.md` 절 이름을 가리킨다.
- **상시 문서 정돈**:
  - `TODO.md`: 완료된 실측 관찰과 기각 실험 메모(`no-sao`, `libsvtav1` q18, 화질 34/38/42, VMAF 스레드 기각 등)를 `docs/policy/calibration.md`로 이관하고 남은 과제 백로그와 보류 사유만 남긴다. 9절의 `next-plan` 항목은 계획 추가 역할을 `plan-new`로 넘기고 흡수되지 않는 실행 역할(다음 계획 선택, 브리프 작성, 큐 투입, 병합 뒤 상태 갱신)만 후속 과제로 남기며, `done/` 이동을 현행 규칙으로 적은 서술과 이미 반영된 `AGENTS.md` 0.1 지시 문구를 지운다.
  - `docs/QA_CHECKLIST.md`: `6b` 이벤트 종속 제목과 세션 ID(`X2-a`~`X4-c`, `P1`~`P6-B`) 및 `done/` 링크를 제거하고 기능 영역별 상시 실기 회귀 체크리스트로 전환한다.
  - `docs/terminology/`: `encode.md`, `settings_dialogs.md`의 `HISTORY.md` 원본 기록 포인터 5줄을 제거한다(이미 `docs/terminology/` 자체가 기준 정의).
  - `docs/plans/REVIEW_LOG.md`: "마지막 리뷰 기준선 + 최근 15건 유지, 이전 기록은 Git 히스토리 위임" 순환 규칙을 머리말에 명시한다.
  - 활성 계획서(`encode-history`, `encode-eta-accuracy`, `module-health-and-extensibility`): `docs/plans/done/` 참조를 `docs/policy/` 또는 자립 서술로 교체한다.
- **`scripts/` 분류 및 정리**: 영구 운영/검증/재측정/재생 도구와 옛 계획 1회성 실험 스크립트를 전수 분류해 `P6` 사용자 합의 뒤 삭제 대상과 연결 테스트/문서 참조를 정리한다.

### 4.4 스킬 상세 설계

#### 4.4.1 스킬 간 역할 경계(중복 방지)

| 시점 / 작업 | 호출 스킬 | 다루는 핵심 범위 |
|---|---|---|
| 새 계획 기획, 작성, 순서 재배치(입구) | `plan-new` (신설) | `docs/policy/` 사전 대조, `TEMPLATE.md` 뼈대 작성, `INDEX.md`/후속 계획/`TODO.md` 동기화 |
| 진행 중 코드, 모듈, 소규모 정책/상수 동기화 | `sync` (갱신) | export, `ARCHITECTURE.md`, `README.md`, `docs/USER_GUIDE.md`, `docs/policy/`, `TODO.md`, IDE 설정 |
| 설정 키 추가, 변경, 승계 규칙 변경 | `setting` (갱신) | `config.py`, JSONC, `src/gui/settings/`, `docs/policy/app-data-and-ux.md`, 테스트, 문서 키 수 |
| 커밋 전 작업 트리 diff 감수 | `review` (갱신) | `AGENTS.md` 대조, `docs/policy/` 동기화, 코드/UI의 닫힌 계획 번호 유입 차단 |
| 병합 5건 누적 또는 단계 종료 통합 리뷰 | `periodic-review` (갱신) | 누적 diff 영역별 검토, `docs/policy/` 및 활성 계획과 코드 불일치, `REVIEW_LOG.md` 순환 유지 |
| 계획 전체 병합 완료 후 마감 및 삭제 | `plan-close` (신설) | 4단계 정책 졸업, 임시 번호 흔적 전수 청소, 1회성 `scripts/` 정리, `INDEX.md` 완료 전환 후 폴더 삭제 |
| 계획 단계 선택, 브리프 작성, 큐 투입, 병합 뒤 상태 갱신 | `next-plan` (후속, 보류) | `INDEX.md`의 `ready` 계획 선택, 막힌 이유/결정 대기/시안/모델 등급 점검, `worker-brief`로 브리지 큐 투입, 병합 뒤 `PLAN.md` 단계 상태와 `INDEX.md` 갱신 |

- `plan-new`/`plan-close`는 계획의 입구와 출구만 맡고 단계 실행은 다루지 않는다. `TODO.md` 9절의 `next-plan` 항목은 실행 역할만 남기고 계획 추가 역할은 `plan-new`가 대신한다.

#### 4.4.2 신설 스킬 1: `plan-new` (`.agents/skills/plan-new/SKILL.md`)

- **호출 조건(frontmatter)**: 사용자가 새 계획을 세우거나 `docs/plans/<이름>/PLAN.md`를 신설, 재배치할 때(`"새 계획"`, `"계획서 작성"`, `"계획 추가"`, `"plan-new"`). 단일 커밋으로 끝나는 소폭 버그 수정이나 단순 아이디어 메모에는 쓰지 않는다(계획 폴더 남발 방지). frontmatter는 `name: plan-new`로 두고 디렉터리 이름과 같게 유지한다(`tests.tools.test_metadata_sync` 검사).
- **사전 입력 확인**: 계획 슬러그(`kebab-case`, 기존 폴더와 비중복), 목표와 비목표, 초기 상태(`idea`/`deciding`/`ready`/`hold`), 선행 계획, 적용 범위 글롭 후보.
- **실행 절차 (7단계)**:
  1. **기존 정책 및 기각 대안 대조**: `docs/policy/README.md` 색인에서 대상 도메인 문서를 골라 현행 규칙, `AGENTS.md` 5절 불변식, `docs/policy/calibration.md`의 기각 대안과 재검토 조건을 먼저 확인한다. 기존 정책을 바꾸거나 기각 대안을 다시 꺼내는 항목은 계획서 2.2절(결정 대기)에 사유와 함께 명시한다.
  2. **진행 중 계획 및 `TODO.md` 관계 파악**: `docs/plans/INDEX.md` 처리 순서 표와 `TODO.md`를 읽어 선행 관계, 적용 범위 겹침, 타 계획 역참조 필요 대상을 정리한다.
  3. **`TEMPLATE.md` 뼈대 작성**: `docs/plans/<이름>/PLAN.md`를 `TEMPLATE.md`에서 복사해 0~8절 고정 구조로 채운다. 머리말 표(위치, 문서 위치, 표기, 개정), `한눈에 보기`(무엇을/왜/지금 어디/다음 한 걸음, 단계 로드맵, 결정 대기), 단계표 필수/선택 열, 60KB 초과 시 분할과 `refs/` 배치까지 `TEMPLATE.md`를 따른다. 기준 커밋 해시는 3절("현재 상태")에 적고, `2.1` 승인 표에는 사용자가 실제로 승인한 결정만 넣으며 미승인 항목은 `2.2`로 분리한다.
  4. **`INDEX.md` 등록 및 순서 조정**: 처리 순서 표에 `순서`, `계획`, `상태`, `선행 계획`, `적용 범위`, `막힌 이유`, `모델 등급`, `다음 한 걸음` 8열을 모두 채워 행을 넣는다. 상태 값은 `PLAN.md` 머리말과 같게 적고(`tests.tools.test_metadata_sync`의 `test_index_status_matches_plan_header`가 검사), 적용 범위 열의 모든 글롭이 현재 저장소에 존재하는 경로에 매칭되는지 확인한다(아직 만들지 않은 폴더/파일 경로는 직접 적지 않고 상위 존재 경로 예: `docs/**`로 적음).
  5. **연관 계획 및 `TODO.md` 역참조 동기화**: 뒤로 밀리거나 선행 조건이 바뀐 후속 계획의 `위치`, `지금 어디`, `다음 한 걸음`, `6.1` 선행, `부록. 개정 이력`을 갱신하고 `TODO.md` 관련 항목에 링크를 연결한다.
  6. **서식 확인(수동)과 자동 검증**: LF 줄바꿈, 한글 외 ASCII 밖 문자 0건, 최소 공백 표는 자동 검사가 없으므로 직접 확인한다. 이어서 아래 명령을 실행한다.
     - `.venv\Scripts\python.exe scripts\verify_hygiene.py`
     - `cmd /c ".venv\Scripts\python.exe -m unittest -b tests.tools.test_metadata_sync tests.tools.test_check_meta_reminders 2>&1"`
     - `.venv\Scripts\python.exe scripts\check_meta_reminders.py`
  7. **보고 및 커밋 대기**: 신설 경로, `INDEX.md` 순서 변경, 결정 대기 항목을 간결히 보고하고 `REVIEW.md` 4절에 따라 사용자가 `"커밋"`이라고 답하기 전까지 커밋하지 않는다.
- **금지 사항(가드레일)**:
  - 기존 계획의 `2.1` 승인 표와 `"승인"` 표기를 임의로 수정하지 않는다.
  - 계획서 작성 턴에서 앱 코드(`src/`, `tests/`)를 수정하거나 구현 워커를 시작하지 않는다.
  - 계획 단계 선택, 브리프 작성, 브리지 큐 투입은 하지 않는다(후속 `next-plan` 범위).
  - 상시 문서에 전체 파일 수/줄 수 같은 변동 수치를 쓰지 않는다(실측 근거는 계획서 3절 기준 커밋 표기와 함께만 기재).

#### 4.4.3 신설 스킬 2: `plan-close` (`.agents/skills/plan-close/SKILL.md`)

졸업 기준과 이관 대상 분류는 `docs/policy/README.md`의 "계획 졸업 기준"을 정본으로 두고, 이 스킬은 실행 절차와 검증만 적는다. 아래 단계는 이 기준 5항을 실행 순서로 풀어 쓴 것이므로, 기준이 바뀌면 `docs/policy/README.md`를 먼저 고치고 이 스킬을 맞춘다.

- **호출 조건(frontmatter)**: 계획의 모든 단계가 병합되어 마감하고 정책을 졸업시킬 때(`"계획 마감"`, `"정책 졸업"`, `"계획 완료 정리"`, `"plan-close"`). 사용자가 명시 요청하거나 계획 최종 단계 마감 검토 시에만 실행하며 자동으로 실행하지 않는다. frontmatter는 `name: plan-close`로 두고 디렉터리 이름과 같게 유지한다(`tests.tools.test_metadata_sync` 검사).
- **착수 사전 게이트(하나라도 미충족 시 중단하고 사유 보고)**:
  - 대상 계획 `PLAN.md` 6.1절 단계표의 모든 단계가 `병합`(또는 명시적 보류/이관 확정) 상태임.
  - 미해결 감사 지적, 미처리 사람 확인(`add_human_check`), 마감 정기 통합 리뷰(`REVIEW.md` 8절) 누락이 없음.
  - `git status -s`에 이번 마감과 무관한 미커밋 코드 변경이 섞여 있지 않음.
- **실행 절차 (7단계)**:
  1. **4단계 졸업 분류표 작성**: 대상 계획 폴더(`PLAN.md`, `HISTORY.md`, `MEASUREMENTS.md`, `refs/` 등)의 모든 절을 아래 4가지로 빠짐없이 분류해 사용자에게 요약 제시한다.
     - `(가)` 현행 도메인 동작 규칙, 경계, 예외 -> `docs/policy/<도메인>.md`
     - `(나)` 현행 상수 실측 근거, 채택/판정 기준, 기각된 대안과 재검토 조건 -> `docs/policy/calibration.md`
     - `(다)` 남은 후속 과제, 실기 확인, 용어, 구조 -> `TODO.md`, `docs/QA_CHECKLIST.md`, `docs/terminology/`, `ARCHITECTURE.md`
     - `(라)` 일회성 기록(단계표, 작업 카드, 진행 기록, 커밋 목록, 폐지 절차) -> 삭제 대상
  2. **영구 문서 이관 및 예산 확인**: `(가)`~`(다)` 항목을 영구 문서에 반영한다. `docs/policy/`에는 현행 진실, 설계 근거/기각 대안, 기준 코드 경로만 적고 구현 상세는 옮기지 않는다. 반영 후 파일이 30KB를 넘을 전망이면 수평 분할안을 함께 제안한다.
  3. **임시 계획/결정 번호 흔적 전수 청소**: `git grep`으로 저장소 전체(`src/`, `tests/`, `scripts/`, 상시 문서, 활성 계획서)에서 해당 계획 폴더명, `결정 <숫자>`, 계획 전용 단계/세션 ID 참조를 검색해 도메인 개념명 또는 `docs/policy/` 절 참조로 바꾼다. `src/`/`tests/` 수정이 필요하면 별도 정리 작업으로 먼저 병합하고 `check.ps1` 통과를 확인한다.
  4. **계획 전용 1회성 `scripts/` 정리**: 해당 계획에서 만든 측정/조사 스크립트가 있으면 "상시 재사용 도구"와 "1회성 실험 스크립트"로 분류해 사용자 합의(`AGENTS.md` 7.1절) 뒤 1회성 스크립트와 연결 테스트/문서 참조를 함께 삭제한다(해당 없으면 건너뜀).
  5. **`INDEX.md` 완료 표 전환 및 폴더 삭제**:
     - `INDEX.md` 처리 순서 표에서 해당 계획 행을 제거하고, 완료 표에 `| <계획> | <완료일> | <삭제 직전 HEAD 커밋 해시> | <졸업 문서 요약> |` 1줄을 추가한다(`git show <해시>:docs/plans/<이름>/PLAN.md`로 삭제 직전 원문 복원 가능).
     - 완료 표 열 구성은 `INDEX.md` 현행 표를 따르고, `3-3` 원자적 전환 뒤에는 `계획`, `완료일`, `보존 기준 커밋`, `졸업 요약` 4열을 쓴다.
     - 다른 활성 계획의 `선행 계획`, `막힌 이유`에 이 계획이 남아 있으면 해제하거나 다음 선행으로 갱신한다.
     - `docs/plans/<이름>/` 폴더를 삭제한다.
  6. **회귀 및 동기화 검증**: `verify_hygiene.py`, `unittest -b tests.tools.test_metadata_sync tests.tools.test_check_meta_reminders`, `check_meta_reminders.py`를 실행한다(코드/스크립트 변경이 있었으면 `check.ps1` 통과 확인).
  7. **마감 보고 및 커밋 대기**: 졸업한 문서/절 목록, 삭제한 폴더와 스크립트, 이관한 후속 과제, 검증 결과를 보고하고 사용자의 `"커밋"` 지시 뒤에 마감 커밋을 만든다.
- **금지 사항(가드레일)**:
  - 4단계 졸업 분류표 확인 없이 `docs/plans/<이름>/` 폴더를 먼저 삭제하지 않는다.
  - `docs/policy/`에 일회성 작업 경과, 커밋 해시 나열, 함수 시그니처 나열을 옮기지 않는다.
  - 코드/스크립트 삭제나 메타 문서 마감을 사용자 합의 없이 임의로 커밋하지 않는다.

#### 4.4.4 기존 스킬 4개 구체 개편 명세

| 스킬 파일 | 변경 위치 | 구체 변경 내용 |
|---|---|---|
| `.agents/skills/sync/SKILL.md` | frontmatter `description`, `2. 문서`, `6. 검증` | 동작 정책/보정 상수 변경 트리거 추가 / `2. 문서`에 `docs/policy/`(규칙, 경계, 기각 대안)와 `docs/policy/calibration.md`(상수 실측 근거 - `AGENTS.md` 7.1절) 동기화 추가 / `6. 검증`에 `tests.tools.test_check_meta_reminders` 안내 병기 |
| `.agents/skills/review/SKILL.md` | `2. 대조` 4절, 5절 항목 | 4절 점검에 "코드 주석, 테스트, UI 문자열에 닫힌 계획 경로(`docs/plans/done/`)와 `결정 N`/단계 번호 유입 여부" 추가 / 5절 점검에 "동작 정책, 상수 변경에 대응하는 `docs/policy/` 갱신 여부" 추가 |
| `.agents/skills/periodic-review/SKILL.md` | `2. 영역별로 읽기`, `3. 보고` | `"계획서 결정과 코드의 불일치"` -> `"docs/policy/ 및 활성 계획서와 코드의 불일치"`로 확대 / `3. 보고`의 `REVIEW_LOG.md` 갱신 줄에 "최근 15건 순환 유지 규칙 준수" 추가 |
| `.agents/skills/setting/SKILL.md` | `3. GUI`, `4. 문서` | 낡은 경로 `src/gui/dialogs/` -> `src/gui/settings/` 정정 / `4. 문서`에 "설정 동작 정책이나 이전 키 승계/폐기 규칙 변경 시 `docs/policy/app-data-and-ux.md` 동기화" 추가 |

- **스킬 변경 공통 마감 절차**: 위 6개 스킬(`.agents/skills/`)을 작성/수정한 뒤 frontmatter `name`을 디렉터리 이름과 같게 유지하고 `python scripts/sync_skills.py --write`로 `.claude/skills/` 사본을 재생성하며, `README.md` 5.1절 스킬 표와 `ARCHITECTURE.md` 6절 스킬 목록을 갱신한 뒤 `tests.tools.test_sync_skills`와 `tests.tools.test_metadata_sync` 통과를 확인한다.
- **선택 연동(`P7`, 저장소 밖)**: 사용자가 동의하면 전역 브리지 스킬(`worker-brief`, `bridge-loop`)에 도메인 정책 변경 시 `docs/policy/` 사전 읽기 지시와 계획 마감 시 `plan-close` 호출 안내를 반영한다.

### 4.5 메타문서 및 자동 검증 설계 (워커/검토 경계 및 원자적 전환)

브리지 `forbiddenFiles`가 워커의 `docs/plans/**` 수정을 막고, `done/` 삭제 전 `done/` 부재 테스트를 먼저 넣으면 중간에 실패하므로 자동 검사와 메타문서 개편을 아래 3단계로 나눈다.

1. **`3-2a` (워커 전용 - 자동 검사 1차 코드 확장)**:
   - `scripts/check_meta_reminders.py`: `POLICY_DIR = "docs/policy"`, `POLICY_BUDGET = 30 * KILOBYTE` 추가, `DOC_BUDGETS`에 `REVIEW.md`(25KB), `TODO.md`(25KB), `docs/plans/REVIEW_LOG.md`(20KB) 추가. `INDEX.md` 완료 표에서 `[계획](done/.../PLAN.md)` 링크가 없는 행이 들어와도 파서가 오류 없이 동작함을 확인하고 `tests/tools/test_check_meta_reminders.py`에 단위 테스트 추가.
   - `tests/tools/test_metadata_sync.py`: `docs/policy/README.md` 색인과 `docs/policy/*.md` 양방향 일치 및 `docs/policy/` 내 유령 경로 검증 추가, `src/`와 상시 문서(`AGENTS.md`, `REVIEW.md`, `README.md`, `ARCHITECTURE.md`, `TODO.md`, `docs/USER_GUIDE.md`, `docs/QA_CHECKLIST.md`, `docs/terminology/`) 내 `결정 <숫자>` 회귀 방지 검사 추가(활성 계획서 본문 제외). 이 단계에서는 `done/`이 아직 남아 있으므로 `done/` 전제 코드는 유지한다.
2. **`3-2b` (검토 담당 전용 - 메타문서 개편)**:
   - `AGENTS.md`(0.1 문서 지도, 4절 계획 번호 금지, 7.1 근거 동기화 대상), `REVIEW.md`(1절 정책 편집 주체, 2~3절 옛 예시 정리 및 브리프 `docs/policy/` 참조), `docs/plans/TEMPLATE.md`(`docs/policy/README.md` 졸업 기준 참조 1줄 추가, 옛 계획 예외 문구 제거) 개편. (`README.md`/`ARCHITECTURE.md` 문서 지도와 3절 상세 경계 링크는 `3-1`에서 함께 반영.)
3. **`3-3` (원자적 `done/` 폐지 전환)**:
   - `docs/plans/done/` 폴더 삭제(`codebase-cleanup` 포함) + `docs/plans/INDEX.md` 완료 표를 `보존 기준 커밋`(삭제 직전 `HEAD` 커밋 해시) 형식으로 전환 + `tests/tools/test_metadata_sync.py`의 `done/` 전제 해제 및 `docs/plans/done/` 부재/경로 참조 금지 검사 활성화를 **같은 전환 단위**로 묶어 중간 실패 없이 `check.ps1` 통과를 확인한다.
   - 마지막으로 이 계획(`policy-and-lifecycle`) 자체를 `plan-close` 절차로 마감한다.

---

## 5. 범위 밖과 리스크

### 5.1 범위 밖

- 앱의 판정/분석/인코딩/저장소 동작 로직 변경, 설정 키/SQLite 스키마 변경, GUI 화면 배치 변경.
- 별도 `docs/adr/`, `CHANGELOG.md`, `docs/DATA_SCHEMA.md`, `policy-update` 소형 스킬 신설.
- `docs/plans/REVIEW_LOG.md` 파일 경로 이동.
- `module-health-and-extensibility` 대상 구조 리팩터링(`EncodeCoordinator`, `exception_rules`, `EncodePlan` 등).

### 5.2 리스크

| 리스크 | 영향 | 대응 |
|---|---|---|
| 초기 코드 전수 분석 중 기록 없는 설계 의도(Why)를 추정 기재 | 잘못된 배경이 영구 정책으로 고정되어 이후 판단 왜곡 | 확인된 현행 규칙을 적고 선정 이유가 없는 항목은 `P5` 목록으로 분리해 추후 사용자 검토 |
| `docs/policy/`가 구현 세부사항까지 흡수해 비대화/드리프트 | 유지 비용 증가 및 코드와 문서 불일치 | 입주 기준 3요소 고정, `check_meta_reminders.py` 30KB 예산 감시, `sync`/`review` 체크리스트 연동 |
| `scripts/` 1회성 스크립트 정리 중 재사용 도구 오삭제 | 향후 재측정/회귀 검증 수단 유실 | `P6` 전수 분류 표 사용자 합의 + `tests/tools/`와 문서 참조 전수 검색 후 삭제 |
| 도움말 UI 문구 변경으로 테스트 단언 또는 용어 규칙 충돌 | GUI 도움말 테스트 실패 또는 용어 불일치 | `docs/terminology/encode.md` 표준어 대조 후 수정 및 도움말 단위 테스트 통과 확인 |
| `test_metadata_sync.py`의 `결정 N` 회귀 검사 오탐 | 정상 한국어 문장(예: "결정 2026-12-15") 차단 | 패턴을 `docs/plans/done/` 및 `결정\s+[0-9]{1,2}(?!\d|-)` 형태로 정밀 한정하고 테스트로 경계 검증 |

---

## 6. 단계

### 6.1 단계표

- 상태 값: `미착수`, `진행`, `병합`, `보류`
- 선행 계획: `codebase-cleanup` 마감 완료 후 착수.

| 단계 | 내용 | 주체 | 상태 | 선행 | 근거 | 모델 | 사용자가 얻는 변화 |
|---|---|---|---|---|---|---|---|
| `0-1` | `docs/policy/README.md` 입주 기준, 문서 5축 경계, 졸업 체크리스트 확정 및 `P8` 확인 | 검토 | `병합` | `codebase-cleanup` 마감 | 4.1절, 4.2절, P2, P3, P8 | Sonnet | 정책 문서 기준선과 졸업 범위 확정 |
| `1-1` | 5개 도메인 묶음별(`evaluation`, `analysis`, `encoding`, `app-data-and-ux`, `calibration`) 전체 코드 전수 분석 + `docs/plans/done/` 유효 정책/실측 추출 조사(읽기 전용) 및 미확인 Why 목록(`P5`) 보고 | 조사 + 검토 | `병합` | `0-1` | 0절 2항, 4.1절, P2, P5 | Opus / Neon high | 빠짐없는 전체 도메인 정책 초안 근거 확보 |
| `1-2` | 5개 도메인 초안 교차 중복 제거 및 `docs/policy/` 5개 파일 1판 작성, 사용자 검토 확정 | 검토 | `병합` | `1-1`, `P5` 확정 | 4.1절, P2 | Opus / Sonnet | 프로그램 전체 동작 정책과 실측 근거의 단일 기준 문서 완성 |
| `2-1a` | `src/core/`, `tests/core/`, 유지 대상 `scripts/`의 닫힌 계획/결정 번호 흔적 정리 | 워커 | `미착수` | `1-2` | 0절 4항, 4.3절 | Sonnet | 코어 및 유지 스크립트 주석의 도메인 개념화 |
| `2-1b` | `src/service/`, `src/gui/`(사용자 도움말 UI 3곳 포함, 전후 문구 전문 보고), `tests/service/`, `tests/gui/`의 닫힌 계획/결정 번호 흔적 정리 | 워커 | `미착수` | `1-2` | 0절 4항, 4.3절 | Sonnet | 도움말 UI 내부 번호 제거 및 서비스/GUI 주석 개념화 |
| `2-2` | 상시 문서 정리(`TODO.md` 슬림화와 9절 `next-plan` 대체, `docs/QA_CHECKLIST.md` 상시화, `docs/terminology/` 포인터 제거, `REVIEW_LOG.md` 순환 규칙, 활성 계획서 `done/` 참조 정리) | 검토 | `미착수` | `1-2` | 4.3절, P4 | Sonnet | 상시 문서에서 닫힌 계획 의존과 스킬 서술 중복 제거 |
| `2-3` | `scripts/` 1회성 옛 계획 실험 스크립트 분류 표 작성(`P6` 합의) 및 합의 항목과 대응 테스트/참조 정리 | 검토 + 워커 | `미착수` | `1-2`, `P6` 확정 | 0절 5항, 4.3절, P6 | Sonnet | `scripts/`에 상시 도구만 유지 |
| `3-1` | 스킬 구축 및 현행화(`plan-new`, `plan-close` 신설, `sync`/`review`/`periodic-review`/`setting` 갱신, 역할 경계는 4.4.1, `TODO.md` 9절 `next-plan`은 실행 역할만 유지, `sync_skills.py --write`, `README.md`/`ARCHITECTURE.md` 동기화, 선택 `P7`) | 검토 | `미착수` | `2-2` | 4.2절, 4.4절, P4, P7 | Sonnet | 계획 입구/출구 스킬 정착과 단계 실행 역할 분리 |
| `3-2a` | 자동 검사 1차 코드 확장(`check_meta_reminders.py` 예산/무링크 완료 표 호환, `test_check_meta_reminders.py`, `test_metadata_sync.py`의 `docs/policy/` 동기화/유령 경로/`결정 N` 회귀 검사) | 워커 | `미착수` | `2-1a`, `2-1b`, `2-2`, `2-3`, `3-1` | 4.5절 1항, P4 | Sonnet | 정책 문서 비대화 및 `결정 N` 재유입 자동 차단 |
| `3-2b` | 메타문서 개편(`AGENTS.md`, `REVIEW.md`, `TEMPLATE.md`) | 검토 | `미착수` | `3-2a` | 4.2절, 4.5절 2항, P3, P4 | Sonnet | 전역 규칙과 계획서 뼈대에 새 정책/졸업 체계 반영 |
| `3-3` | 원자적 `done/` 폐지 전환(`docs/plans/done/` 삭제(`P8` 반영) + `INDEX.md` 완료 표 보존 기준 커밋 전환 + `test_metadata_sync.py` `done/` 해제/부재 검사 활성화) 및 `check.ps1` 통과 후 이 계획을 `plan-close`로 마감 | 검토 + 워커 | `미착수` | `3-2b` | 4.2절, 4.5절 3항, P3, P8 | Sonnet | `done/` 폴더 완전 폐지 및 새 수명 주기 첫 실전 검증 |

### 6.2 다음 순서

1. `codebase-cleanup`의 마감 정기 리뷰와 종료가 끝나면 이 계획의 상태를 `hold`에서 `ready`로 전환한다.
2. `0-1`, `1-1`(5도메인 분할 조사), `1-2`로 프로그램 전체 동작 정책과 실측 근거를 `docs/policy/` 1판으로 확정한다.
3. `2-1a`, `2-1b`, `2-2`, `2-3`으로 코어/서비스/도움말 UI, 상시 문서, 1회성 `scripts/`의 닫힌 계획 흔적을 정리한다(`2-1a`, `2-1b`, `2-2`는 경로가 겹치지 않으므로 병렬 진행 가능).
4. `3-1`로 스킬을 구축하고 `3-2a`(워커 코드) -> `3-2b`(검토 메타문서) -> `3-3`(원자적 `done/` 폐지 전환 및 `plan-close` 마감) 순서로 마무리한다.
5. 이후 `docs/plans/INDEX.md` 순서에 따라 `module-health-and-extensibility`에 착수한다.

---

## 7. 수용 기준

1. `docs/policy/` 6개 파일(`README.md`, `evaluation.md`, `analysis.md`, `encoding.md`, `app-data-and-ux.md`, `calibration.md`)이 존재하고 각 파일이 30KB 이하이며, `docs/policy/README.md` 색인과 양방향 일치한다.
2. `docs/plans/done/` 폴더가 저장소에 존재하지 않으며, 완료된 계획의 보존 기준 커밋(삭제 직전 `HEAD` 해시)과 졸업 요약이 `docs/plans/INDEX.md` 완료 표에 기록된다.
3. `src/`(사용자 도움말 UI 3곳 포함), `tests/`, `scripts/`, 상시 문서(`AGENTS.md`, `REVIEW.md`, `README.md`, `ARCHITECTURE.md`, `TODO.md`, `docs/USER_GUIDE.md`, `docs/QA_CHECKLIST.md`, `docs/terminology/`)에 닫힌 계획 경로(`docs/plans/done/`)와 `결정 N`/`12.N절` 잔재가 0건이다.
4. `.agents/skills/`와 `.claude/skills/`에 `plan-new`, `plan-close`가 추가되고 `sync`, `review`, `periodic-review`, `setting`이 갱신되어 `scripts/sync_skills.py` 검사에서 불일치 0건이다.
5. `scripts/check_meta_reminders.py`가 `docs/policy/*.md`, `REVIEW.md`, `TODO.md`, `docs/plans/REVIEW_LOG.md` 예산을 감시하고, `tests/tools/test_metadata_sync.py`가 `docs/policy/` 동기화, 유령 경로, 닫힌 계획 흔적 회귀 방지를 검증한다.
6. `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts\check.ps1`이 오류 및 필수 검사 스킵 없이 통과한다.
7. `.agents/skills/plan-new/SKILL.md`와 `.agents/skills/plan-close/SKILL.md`의 frontmatter `name`이 디렉터리 이름과 같고 `README.md` 스킬 표와 `ARCHITECTURE.md` 스킬 목록에 등재된다. `TODO.md` 9절은 계획 추가 역할을 `plan-new`로 넘기고 실행 역할(`next-plan`)만 남겨 두 스킬과 모순되지 않는다.

---

## 8. 진행 기록

- `0-1` 기준 확정(`b4fac65`). `1-1` 조사와 검토 자료는 `refs/`에 보존한다.
- `1-1` 전수 조사 완료: `src` 426개와 `docs/plans/done` 8개(합계 434개) 전수 열람 대장(`refs/coverage-manifest.md`, 완료 400 + 범위 밖 34)과 GUI 보완 조사 4종(`refs/survey-gui-*.md`) 작성.
- `1-2` 1판 완료: `docs/policy/` 5개 도메인(`evaluation.md`, `analysis.md`, `encoding.md`, `app-data-and-ux.md`, `calibration.md`) 및 `README.md`, `reason-review.md` 작성 후 Neon medium 교차 검토(`refs/review-policy-1st.md`, 사용자 전환 승인)의 필수 4건, 경미 4건 반영 완료. (`P5` 미확인 목록은 `reason-review.md`에 분리 보관.)
- `P6` 분류표 초안 준비: `refs/scripts-classification.md`에 `scripts/` 46개 전수 분류(유지 29, 이관/조건부 유지 3, 삭제 후보 14) 정리.
- 사용자 결정: 현재 실사용이 없으므로 조사에서 발견한 결함은 이 계획 이후 후속 작업으로 처리한다. 확인된 항목과 추가 검증 대상은 `TODO.md`에 남긴다.

---

## 부록. 개정 이력

| 판 | 날짜 | 변경 내용 |
|---|---|---|
| 1판 | 2026-12-15 | 최초 작성 (`a19e547` 기준 `docs/plans/done/` 및 저장소 전역 닫힌 계획 흔적 실측, 추천안 P1~P4 반영) |
| 2판 | 2026-12-15 | `4.4절` 스킬 상세 설계 보강(`plan-new`/`plan-close` 호출 조건, 사전 게이트, 7단계 절차, 가드레일 및 기존 4개 스킬 변경 명세 분리, `4.5절` 분리) |
| 3판 | 2026-12-15 | 실행 시뮬레이션 보강 5건 반영(`src/` -> `docs/policy/` 매핑 표와 표준 뼈대/`calibration.md` 스키마, `1-1` 5도메인 분할, `2-1a`/`2-1b` 분할 및 도움말 전문 보고, `INDEX.md` 보존 기준 커밋 기준 명확화, `3-2a`/`3-2b`/`3-3` 워커-검토 경계와 원자적 `done/` 폐지 전환) |
| 4판 | 2026-12-15 | `plan-new` 명세와 `TODO.md` 9절 `next-plan` 대조 결과 반영(`4.4.1`에 단계 실행 역할 분리, `plan-new` 3/4/6단계 보강과 frontmatter `name` 규약, `plan-close`의 `docs/policy/README.md` 졸업 기준 정본화와 완료 표 전환 시점 명시, `2-2`/`3-1` 범위에 `next-plan` 대체 추가, `TEMPLATE.md` 개정의 절차 복제 금지, 수용 기준 7 추가) |

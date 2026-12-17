# 모듈 건강 및 확장 기반 정비

> **상태 `ready`** | 대청소(`codebase-cleanup`)와 정책 기준화(`policy-and-lifecycle`) 완료 뒤 `encode-history` 전에 착수하는 동작 불변 진단 리포트, 잔여 허브/복잡도 해소, TODO 확장 축 OCP 경계 정비 계획 | 2판 (2026-12-15)

| 항목 | 내용 |
|---|---|
| 계획 경로 | `docs/plans/module-health-and-extensibility/plan.md` (선행 완료 계획: `codebase-cleanup`, `policy-and-lifecycle`, 후속 계획: `docs/plans/encode-history/plan.md`, 관련 계획: `docs/plans/encode-eta-accuracy/plan.md`, `docs/todo.md`) |
| 절 안내(`TEMPLATE.md` 뼈대) | 규칙 절 0절, 승인 표 2.1절, 단계표 6.1절, 진행 기록 8절 |
| 표기 | `확인`은 `c41154e` 기준 코드, AST, Ruff 실측 사실. `미확인`은 각 단계 설계 시 확정할 사항 |
| 개정 | 판 변경 내용은 문서 끝 "부록. 개정 이력" |

---

## 한눈에 보기

> `codebase-cleanup`이 남긴 D12 보류 항목(결합도, 핫스팟 진단 리포트와 테스트 비공개 접근 감시), 잔여 대형 허브(`EncodeCoordinator`), 극단 복잡도/파편 정리, 그리고 `docs/todo.md` 확정 확장 축을 위한 최소 OCP 경계를 기능 추가 없이 선행 정비한다.

| | |
|---|---|
| **목표** | 정기 리뷰용 모듈 건강 리포트와 감사 체크(`0-1`\~`0-2`), `EncodeCoordinator` 분리, 예외 규칙 AST 핸들러 테이블화, 잔여 고복잡도 함수/실제 파편/디미터 체인 정리(`1-1`\~`1-4`), `EncodePlan`/`ffmpeg_command`/`encode_gate` 확장 경계 및 `EncodeState`/`batch_subdir_for` 안전장치 정비(`2-1`\~`2-2`) |
| **배경** | `EncodeCoordinator`(742줄, `src` 임포트 42개 1위, 필드 32개)와 `encode_plan`/`ffmpeg_command`/`encode_gate`의 고정 분기가 앞으로 진행할 `encode-history`와 `docs/todo.md` 1.2절(예외 규칙 문법 확장), 2절(비절약 인코딩 8종)의 핵심 병목이자 수정 집중 지점이기 때문 |
| **진행 상황** | `codebase-cleanup`과 `policy-and-lifecycle` 완료, `0-1`~`2-2` 병합 |
| **다음 작업** | 최종 정기 리뷰와 `plan-close`(사용자 허락 필요) |

**단계 요약**

| 묶음 | 단계 | 얻는 효과 | 조건 |
|---|---|---|---|
| **0단계** 진단, 감사 체계 | `0-1`~`0-2` | 정기 리뷰 시 OOP 결합도, Git 핫스팟, `tests/` 비공개 접근 추세를 자동 가시화하고 `4-5a`~`4-5d` 이후 기준선을 확정 | `codebase-cleanup`, `policy-and-lifecycle` 완료 |
| **1단계** 잔여 허브, 복잡도, 파편 정리 | `1-1`~`1-4` | `EncodeCoordinator` 결합도 해소, 예외 규칙 AST 테이블화, 고복잡도 상위 함수와 확인된 파편 2건/디미터 1위 정리(동작 불변) | 0단계 완료 |
| **2단계** TODO 확장 축 OCP 경계 준비 | `2-1`~`2-2` | 비절약 인코딩 8종과 하위 폴더 이름 지정이 기존 코어를 뜯어고치지 않고 얹힐 최소 경계와 `EncodeState` 완전성 검사 확보(동작 불변) | 1단계 완료 |

**결정 대기**: 없음. `M2`~`M5`(리포트 출력 임계값, `EncodeCoordinator` 분리 경계, `C901` 15 하향 여부, `EncodePlan` 필터 체인과 사후 검증 크기 규칙 형태)는 2.2절에서 확정함.

---

## 0. 작업 규칙

전역 규칙(`AGENTS.md`, `docs/review.md`) 위에 이 계획에만 적용하는 규칙을 둔다. 경로는 [적용 범위](scope.json)를 따른다.

1. **동작 불변 경계(전 구간 `0-1`~`2-2`)**:
   - PyQt6 데스크톱 앱의 외부 동작, UI 배치, 설정 JSONC 직렬화 형식, SQLite 스키마, 비파괴 인코딩 및 재처리 방지 불변식(`AGENTS.md` 5절), 1입력 1출력 계약을 바꾸지 않는다.
   - 실제 기능 추가(예외 규칙 새 연산자/함수 추가, 비절약 인코딩 8종 구현, 배치 하위 폴더 이름 설정 UI, 구간별 여백 분할 워크플로)는 본 계획 범위 밖이며 후속 기능 계획에서 구현한다.
2. **`codebase-cleanup` `4-5a`~`4-5d`와의 역할 분담**:
   - `verify_module_size.py` 오탐 보정(`4-5a`), `check_meta_reminders.py` 증분 알림(`4-5b`), Ruff `C901 = 18` 1차 도입(`4-5c`), `test_architecture.py` `service/` 무순환 검사(`4-5d`)는 `codebase-cleanup`이 완료한다.
   - 본 계획은 그 결과 위에 D12 보류 항목(리포트 스크립트, 테스트 비공개 접근 감사)과 잔여 허브, 심화 복잡도, 확장 경계 정비를 수행한다.
3. **`encode-eta-accuracy` 겹침 규칙(`src/core/encode/encode_eta_forecast.py`)**:
   - `1-3`에서 `forecast_finish`를 추가로 손대야 할 경우 `docs/plans/encode-eta-accuracy/plan.md` 0절(시험 도구 `--matrix` 전후 비교)을 지켜 모든 조건의 출력과 점수가 100% 일치함을 확인하거나 `# noqa: C901` 유지를 먼저 검토한다.
4. **OOP, 테스트 결합, 동작 유지 확인**:
   - 허브 분리(`1-1`) 전에는 특성화 테스트를 먼저 고정하고 `tests/`의 비공개(`._`) 결합을 먼저 푼다(대청소 단계의 비공개 접근 완화 원칙과 동일).
   - `2-1` 병합 전에는 기존 FFmpeg 명령 인자 목록과 사후 검증 판정 결과의 전후 100% 동치를 단위 테스트로 고정하고, 필요 시 `scripts/measure_encode_scenarios.py`로 합성 시나리오 동치를 확인한다.
   - 신규/수정 테스트가 `src/` 비공개(`._`) 속성에 새로 결합하지 않도록 감시한다.

---

## 1. 배경과 목표

### 1.1 출발점

`codebase-cleanup`으로 900줄+ 병목과 미세 파편 대다수를 정리하고 `4-5a`~`4-5d`로 기본 크기/복잡도 검사를 세운 뒤에도 세 가지 구조적 과제가 남는다.

1. **줄 수 상한 아래 숨어 있는 결합도와 테스트 마찰**: `EncodeCoordinator`(742줄)는 1000줄 상한 미만이라 대청소 대상에서 빠졌지만 `src` 임포트 42개(전체 1위), `__init__` 필드 32개, 메서드 45개, 최근 300커밋 중 10회 변경이 몰린 핵심 허브다. `tests/`의 비-`self` 비공개(`._`) 접근도 2,623건(123개 테스트 파일) 누적되어 리팩터링 비용을 키우고 있다.
2. **함수 내부 분기 복잡도와 확인된 잔여 파편**: `exception_rules.py`의 `_validate_expr_ast`와 `_eval_expr_ast`(Ruff `C901=24`), `summarize_encode_impact`(Ruff `C901=16`), `merge_crop_union`(AST McCabe 37) 등 단일 함수 분기 쏠림과, 전수 검토에서 확인된 실제 파편 2건(`frame_analysis_min_tier.py` 76줄, `table_command_actions.py` 79줄), 디미터 체인 1위(`session_persistence.py` 10건)가 남아 있다.
3. **`docs/todo.md` 확정 확장 축 앞의 닫힌 분기**: `docs/todo.md` 1.2절(예외 규칙 문법 확장, 배치 하위 폴더 이름 지정)과 2절(비절약 인코딩 8종)이 확정되어 있으나, `EncodePlan`/`ffmpeg_command.py`가 `crop_filter`/`scale_filter` 2개 고정 조합에 묶여 있고 `encode_gate.py`가 `SAVING`/`TRANSFORM` 2분기로 닫혀 있다.

### 1.2 목표

1. **부작용 없는 지속 감시 체계(`0단계`)**: 강제 차단 검사를 늘려 억지 우회(dict 포장, 주석 삭제)를 유발하는 대신, 정기 통합 리뷰(`docs/review.md` 8절)가 매번 보는 읽기 전용 건강 리포트와 감사 체크로 결합도/핫스팟/테스트 결합 추세를 통제한다.
2. **핵심 허브와 극단 복잡도 마무리(`1단계`)**: `encode-history`와 비절약 인코딩 확장에서 가장 먼저 부딪힐 `EncodeCoordinator`와 `exception_rules.py`, 고복잡도 상위 함수, 확인된 실제 파편 2건을 동작 불변으로 정리한다.
3. **실용적 OCP 경계 선행 확보(`2단계`)**: `docs/todo.md`의 확정 확장 축만 겨냥해 필터 파이프라인, 사후 검증 정책, `EncodeState` 정적 완전성 검사, 하위 폴더 이름 토큰 맵 경계를 열어 후속 기능 계획의 수정 범위를 최소화한다.

---

## 2. 결정

### 2.1 확정한 결정 (승인 표)

| 번호 | 결정 | 승인일 |
|---|---|---|
| **M1** | `codebase-cleanup` 완료 뒤 `encode-history`보다 먼저 동작 불변의 구조 건강화 및 확장 기반 계획(`module-health-and-extensibility`)을 배치해 수행한다 | 2026-12-14 |

### 2.2 결정 상태

| 번호 | 항목 | 상태 | 설명 |
|---|---|---|---|
| **M2** | 건강 리포트 기준선과 출력 형식 | 결정(0-1 구현) | Git 핫스팟은 최근 300커밋(20파일 이상 변경은 대량 변경으로 제외), 출력 기준은 `Ce` 25 이상, 메서드 50 이상, `__init__` 필드 25 이상, 디미터 체인 4 이상이고 각 항목 상위 10개 |
| **M3** | `EncodeCoordinator` 분리 경계 | 결정(1-1 설계: 협력 객체 4개) | `EncodeStartPlanner`(시작 준비), `EncodeResumePrompt`(재개 확인), `EncodeWindowWiring`(창 배선과 메인 표 보기), `EncodeRunTracker`(실행 이벤트와 `ProgressWindowAccess` Protocol), 부모는 자원 소유와 닫기 순서 유지 |
| **M4** | Ruff `C901` 상한 18 -> 15 하향 여부 | 결정(1-3: 15로 하향) | 핫패스/스캐너/타 계획 소유 함수 등 `src/` 5건은 사유 주석과 함께 `# noqa: C901`을 유지하고 나머지는 분해함 |
| **M5** | `EncodePlan`/`ffmpeg_command`/`encode_gate` OCP 경계 | 결정(2-1: `GatePolicy` 인터페이스 대신 크기 규칙 표로 축소) | `EncodePlan.video_filters`(`crop_filter`, `scale_filter`에서 파생하는 `tuple[str, ...]` 속성)를 `ffmpeg_command`가 쓰고, `encode_gate.GATE_SIZE_RULES`(`GatePurpose` -> 크기 규칙 함수 표)가 `judge_result`의 목적별 크기 분기를 대체함. 무결성과 태그 검사는 `judge_result`에 그대로 둠 |

---

## 3. 현재 상태 (확인)

기준 커밋: `c41154e` (모듈 크기 검토 실측 `4f2c8f6` + 대청소 `4-2a`/`4-3b` 부분 병합 반영).

- **대청소 잔여와의 경계**: `codebase-cleanup`에서 `4-1a`\~`4-3b`, `4-5a`\~`4-5d`, `X1-b-D6`이 진행/대기 중이며 `4-5a`\~`4-5d`가 `verify_module_size.py` 보정, `check_meta_reminders.py` 증분 알림, Ruff `C901 = 18` 1차 도입, `service/` 순환 검사를 처리한다.
- **잔여 대형 허브 지표(`4f2c8f6` 실측, `c41154e` 기준 줄 수 동일)**:
  - `src/gui/controllers/encode_coordinator.py`: 742줄, `src` 임포트 42개(전체 1위), `__init__` 필드 32개, 메서드 45개.
  - `src/gui/controllers/session_persistence.py`: 316줄, 디미터 체인(`self.a.b.c.d`) 10건(전체 1위).
- **확인된 실제 파편 2건(`4f2c8f6` 전수 열람, `c41154e` 줄 수 동일)**:
  - `src/gui/controllers/frame_analysis_min_tier.py`(76줄): `frame_analysis_controller.py`(954줄) 단일 호출자 배선 함수.
  - `src/gui/table/table_command_actions.py`(79줄): `table_context_menu.py` 단일 호출자 명령 복사 도우미.
- **함수 복잡도 분포(`c41154e` Ruff `C901` 실측)**:
  - `max-complexity = 18` 위반 5건(`check_runner._run_checks` 27, `exception_rules._validate_expr_ast` 24, `exception_rules._eval_expr_ast` 24, `encode_eta_forecast.forecast_finish` 23, `classifier_service._resolve_frame_cache_for` 23)은 `codebase-cleanup` `4-5c` 대상.
  - `max-complexity = 15` 기준 추가 위반 4건(`encode_impact.summarize_encode_impact` 16, `state_codec._scan_jsonc` 16, `table_model.data` 17, `frame_analysis_service.analyze_batch` 17). `frame_crop_region.merge_crop_union`(99줄)은 AST 확장 McCabe 37.
- **테스트 비공개 접근(`4f2c8f6` 실측)**: `tests/` 전체 비-`self` `._` 참조 2,623건(123개 파일).
- **확장 경계 현황(`c41154e` 확인)**:
  - `src/core/encode/encode_plan.py`(287줄)와 `src/core/encode/ffmpeg_command.py`(301줄): 비디오 필터를 `crop_filter`, `scale_filter` 2개 고정 필드로 조합.
  - `src/core/encode/encode_gate.py`(165줄): `judge_result()`가 `GatePurpose.SAVING`과 `TRANSFORM`(1.30배 급증) 2분기 및 원본 길이 일치 고정 검사 수행.
  - `src/core/encode/encode_paths.py`(193줄): `batch_subdir_for()`가 `날짜_시각_코덱_품질` 문자열 포맷 고정.
  - `EncodeState.*` 참조 4회 이상 모듈이 12개 파일에 분포.

---

## 4. 설계

### 4.1 0단계: 진단 리포트와 테스트 결합 감시 체계 (`0-1`~`0-2`)

- **`0-1` 정기 통합 리뷰용 모듈 건강 리포트 (`scripts/report_module_health.py`)**
  - `check.ps1`에는 넣지 않는 읽기 전용 CLI 스크립트(표준 라이브러리 `ast`, `git log`만 사용).
  - 출력 항목(상위 10개): (1) Git 핫스팟(최근 비-대량이동 커밋 수 x `sum_cc`), (2) `src` Fan-Out 상위(`Ce >= 25`), (3) 클래스 메서드 수(`>= 50`) 및 `__init__` 필드 수(`>= 25`), (4) 디미터 체인(`>= 4`), (5) `tests/` 비-`self` `._` 접근 상위 `src/` 대상 모듈.
  - `.agents/skills/periodic-review/SKILL.md` 리뷰 시작 절차에 리포트 실행 안내 1줄을 추가하고 `python scripts/sync_skills.py --write`로 `.claude/skills/`를 동기화한다.
- **`0-2` 감사 체크 보강 및 `4-5a`\~`4-5d` 이후 기준선 검증**
  - `docs/review.md` 7.2절 감사 확인 목록에 "신규/수정 테스트가 `src/` 객체의 비공개(`_`) 메서드/속성에 새로 결합하지 않았는지" 1줄을 추가한다.
  - `codebase-cleanup` `4-5a`\~`4-5d` 완료 상태의 저장소에서 `report_module_health.py` 초기 기준선과 `C901 = 15` 기준 위반 목록을 측정해 1단계(`1-1`\~`1-4`) 브리프 입력으로 확정한다.

### 4.2 1단계: 잔여 허브, 복잡도, 파편, 디미터 체인 정리 (`1-1`~`1-4`, 동작 불변)

- **`1-1` `EncodeCoordinator` 결합도 해소 (`src/gui/controllers/encode_coordinator.py`)**
  - 사전 확인: `tests/`에서 `EncodeCoordinator` 비공개 속성에 결합한 참조를 먼저 공개 동작 기준으로 풀고 특성화 테스트를 보강한다.
  - 분리 방향(M3 설계 시 확정): 현재 742줄/`Ce=42`/필드 32/메서드 45를 상태와 수명 경계로 분할한다(예: 창 열기/종료 확인/재개 조율, FFmpeg 능력/인코더 시험 준비, 진행/완료/이력 이벤트 연결). 부모 `EncodeCoordinator`의 `src` 임포트, 필드, 메서드 수 전후 감소를 기록한다.
- **`1-2` `exception_rules.py` AST 핸들러 테이블화 (`src/core/evaluation/exception_rules.py`)**
  - `_validate_expr_ast`와 `_eval_expr_ast`의 `isinstance` 체인을 AST 노드 타입 -> 검증기/평가기 매핑 테이블(`dict[type[ast.AST], ...]`)로 전환하고, `VideoProps` 파생 속성(`ext` 등 향후 확장에 대응할 훅) 조회 경계를 분리한다.
  - `4-5c`에서 `# noqa: C901`로 남았든 부분 분해되었든, 이 단계에서 테이블 기반으로 정리해 `# noqa: C901`을 제거하고 `docs/todo.md` 1.2절 문법 확장(`any`/`all`/`sum`, 컴프리헨션, `regex`)이 기존 노드 핸들러를 최소 수정으로 확장할 수 있게 만든다.
  - 기존 보안 상한(`_MAX_EXPR_AST_DEPTH`, `_MAX_POW_EXPONENT`, `_MAX_POW_BASE`, `_MAX_SEQ_REPEAT`)과 `Domain*Error` 오류 코드/메시지를 100% 동일하게 유지한다.
- **`1-3` 잔여 고복잡도 상위 함수 정리 및 `C901` 15 하향 검토 (`pyproject.toml` 외)**
  - `0-2` 실측 결과를 바탕으로 `summarize_encode_impact`, `merge_crop_union` 등 분기가 엉킨 상위 함수를 단계별 순수 함수로 분해한다.
  - `table_model.data`(핫 패스 1홉 조회), `state_codec._scan_jsonc`(상태 머신 문자 스캐너), `encode_eta_forecast.forecast_finish`(`encode-eta-accuracy` 소유)처럼 분해가 오히려 성능이나 가독성, 타 계획 계약을 해치는 함수는 `# noqa: C901` + 한국어 사유 주석을 유지하고, 정리 가능 비용이 작으면 `pyproject.toml` `[tool.ruff.lint.mccabe] max-complexity = 15`로 하향 및 `.vscode/settings.json` 동기화(M4).
- **`1-4` 확인된 실제 파편 2건 및 디미터 체인 1위 정리**
  - `src/gui/controllers/frame_analysis_min_tier.py`(76줄): `frame_analysis_controller.py`(954줄, `4-1c`에서 분리 예정)의 배선 책임을 컨트롤러 협력 객체로 흡수할지, `4-1c` 결과에 맞춰 통합할지 확인해 단일 호출자 파편을 해소한다.
  - `src/gui/table/table_command_actions.py`(79줄): `table_actions.py` 또는 유일 호출자 `table_context_menu.py`와의 통합 여부를 검토해 파편을 정리하고 `docs/architecture.md` 등 경로 참조를 동기화한다.
  - `src/gui/controllers/session_persistence.py`(316줄, 디미터 체인 10건): `self.state.ui.*` 접근 등을 협력자 메서드/좁은 값 전달로 줄여 디미터 체인 밀집도를 낮춘다.

### 4.3 2단계: `docs/todo.md` 확정 확장 축의 실용적 OCP 경계 준비 (`2-1`~`2-2`, 동작 불변)

- **`2-1` 인코딩 필터 파이프라인 및 목적별 사후 검증 정책 경계 (`encode_plan.py`, `ffmpeg_command.py`, `encode_gate.py`)**
  - `EncodePlan` & `ffmpeg_command.py`: `crop_filter`, `scale_filter` 2개 고정 필드 직접 결합 외에, 순서가 고정된 필터 체인(`video_filters: tuple[str, ...]`)과 향후 오디오 필터/구간/메타 옵션 기여 지점을 깔끔히 수용하도록 빌더를 정리한다(기존 `crop_filter`, `scale_filter` 호출부와 생성 FFmpeg 인자 목록 100% 동일 유지).
  - `encode_gate.py`: `judge_result()`의 `SAVING`/`TRANSFORM` 분기를 목적별 크기 규칙 표(`GATE_SIZE_RULES`, 무결성과 태그 검사는 공통 유지)로 분리해, 향후 "앞뒤 구간 자르기"(길이 허용 완화)나 "절대 용량 상한"(목표 용량 비교)을 추가할 때 기존 `SAVING`/`TRANSFORM` 규칙을 건드리지 않게 연다.
  - 1입력 1출력 비파괴 불변식은 그대로 유지하며, 1:N 분할 워크플로 일반화는 넣지 않는다.
- **`2-2` `EncodeState` 정적 완전성 검사 및 `batch_subdir_for` 토큰 리졸버 구조**
  - 공용 `assert_never(value: NoReturn) -> NoReturn` 유틸을 두고, `encode_batch_book.py`, `encode_item_execution.py`, `encode_resume.py` 등 핵심 `EncodeState` 분기에 적용해 새 상태 추가 시 `basedpyright strict`가 누락 분기를 컴파일 타임에 잡게 한다.
  - `src/core/encode/encode_paths.py::batch_subdir_for`: 날짜, 시각, 코덱, 품질 등 토큰 -> 문자열 변환기 매핑 구조로 내부를 정리해 `docs/todo.md` 1.2절 "배치별 하위 폴더 이름 지정" 착수 시 템플릿 문자열만 연결하면 되게 준비한다(기본 출력 `YYYY-MM-DD_HHMM_<코덱>_<품질>` 100% 동일 유지).

---

## 5. 범위 밖과 리스크

### 5.1 하지 않을 것 (과설계 및 회피 방지)

1. **줄 수 측정에서 주석/독스트링 제외**(`codebase-cleanup` D10 유지: 전체 461파일 137,901줄 중 주석 1.4%, 독스트링 11.6%로 물리 줄 500/900/1000과 구조 일치).
2. **파편 기준 `120/1`, `200/1`, `200/3` 강화**(`codebase-cleanup` D11 유지: 표본 실측에서 `120/1`은 90%, `200/1`과 `200/3`은 100% 오탐으로 확인).
3. **`PLR0913`(인자 수), `PLR0915`(문장 수), 클래스 메서드 수/필드 수 강제 차단 검사 도입**: Qt 위젯/DI 오탐 및 `dict` 포장 등 형식적 우회 유발.
4. **`main_window.py`, `filter_bar.py`, `video_table_view.py` 즉시 2차 분할**: 방금 3단계 재편 완료. 900줄 선제 검토 및 증분 알림으로 관리.
5. **`tests/` 기존 비공개(`._`) 접근 2,623건 일괄 제거**: 감사 체크로 신규 증가만 억제하고 해당 모듈 수정 시 점진 해소.
6. **표 특수 열 미리 일반화 / 설정 위젯 동적 어댑터화 / 1:1 파이프라인의 1:N 일반화**: 표 특수 열은 `encode-history` `2-0` 조사에서 실제 요구에 맞춰 설계하고, 구간별 여백 분할은 별도 1:N 워크플로 계획으로 분리한다.

### 5.2 리스크와 대응

| 리스크 | 영향 | 대응 |
|---|---|---|
| `codebase-cleanup` `4-1a`~`4-5d`에서 일부 파일 구조가 달라짐 | 1~2단계 설계 전제와 실제 코드 차이 | 0-2 단계에서 최신 `main` 기준으로 `report_module_health.py`와 `C901` 실측을 다시 수행한 뒤 `1-1`~`2-2` 브리프를 확정 |
| `1-1` `EncodeCoordinator` 분리 중 인코딩 종료/재개 수명 회귀 | 배치 중단, 이력 누락, 창 닫기 오류 | 분리 전 특성화 테스트 선행 고정 + 0절의 `measure_encode_scenarios.py` 전후 비교 |
| `2-1` `EncodePlan`/`ffmpeg_command` 필터 체인 변경 시 `video_identity_args` 캐시 키 변동 | 기존 화질/샘플 튜너 캐시 무효화 | 기존 `crop_filter`/`scale_filter` 입력에서 생성되는 FFmpeg 인자 순서와 `video_identity_args` 튜플이 바이트 단위로 동일함을 테스트로 고정 |
| `1-3` `C901` 15 하향 시 억지 1회용 헬퍼 분해 유인 | 코드 가독성 저하 및 미세 파편 증가 | 핫패스/스캐너/타 계획 파일은 `# noqa: C901` + 사유 주석을 허용하고 억지 분해를 감사에서 기각 |

---

## 6. 단계

### 6.1 단계표

- 상태 값: `미착수`, `진행`, `병합`, `보류`
- 선행 계획: `codebase-cleanup` 마감 및 `policy-and-lifecycle` 완료 후 착수.

| 단계 | 내용 | 주체 | 상태 | 선행 | 근거 | 모델 | 기대 효과 |
|---|---|---|---|---|---|---|---|
| `0-1` | `scripts/report_module_health.py` 신설(OOP 결합도, 핫스팟, 디미터, `tests/` 비공개 접근 리포트) 및 `periodic-review` 스킬 연동 | 워커 + 검토(스킬 동기화) | `병합` | - | 4.1절 1항, M1, M2 | Sonnet | 정기 리뷰 시 구조 부채 집중 지점 자동 파악 |
| `0-2` | `docs/review.md` 7.2절 테스트 비공개 접근 감사 체크 추가 + `report_module_health.py` 초기 기준선 및 `C901 = 15` 실측 | 검토 | `완료` | `0-1` | 4.1절 2항, M4 | Sonnet/Opus | `1-1`~`1-4` 브리프 입력 기준선 확정 |
| `1-1` | `EncodeCoordinator` 특성화 테스트 고정 및 협력 객체 분리(OOP 지표 감축) | 워커 | `완료` | `0-2` | 4.2절 1항, M3 | Opus 설계 + Sonnet | `Ce=42` -> `31`, 줄 수 742 -> 470(S0~S5 병합) |
| `1-2` | `exception_rules.py` AST 노드별 검증/평가 핸들러 테이블화 및 파생 속성 경계 분리 | 워커 | `완료` | `0-2` | 4.2절 2항 | Sonnet | AST 복잡도 해소 및 문법 확장 OCP 기반 확보 |
| `1-3` | 고복잡도 상위 함수(`summarize_encode_impact`, `merge_crop_union` 등) 정리 및 `C901` 15 하향 검토/적용 | 워커 | `완료` | `1-2` | 4.2절 3항, M4 | Sonnet | 단일 함수 분기 과다 차단 및 `C901` 잠금 강화 |
| `1-4` | 실제 파편 2건(`frame_analysis_min_tier`, `table_command_actions`) 통합 및 `session_persistence` 디미터 체인 완화 | 워커 | `완료` | `0-2` | 4.2절 4항 | Sonnet | 확인된 실제 파편 0건화 및 체인 결합 완화 |
| `2-1` | `EncodePlan`/`ffmpeg_command` 필터 파이프라인과 `encode_gate` 크기 규칙 표(`GATE_SIZE_RULES`) 경계 분리(인자/판정 100% 동치) | 워커 | `완료` | `1-1` | 4.3절 1항, M5 | Opus 설계 + Sonnet | 비절약 인코딩 8종 확장 기반 확보 |
| `2-2` | `EncodeState` `assert_never` 정적 완전성 검사 적용 및 `batch_subdir_for` 토큰 리졸버 구조 정리 | 워커 | `완료` | `2-1` | 4.3절 2항 | Sonnet | 상태 누락 정적 차단 및 폴더 형식 지정 준비 |

### 6.2 다음 순서

1. `codebase-cleanup` 마감과 `policy-and-lifecycle` 완료 뒤, 이 계획의 상태를 `hold`에서 `ready`로 전환한다.
2. `0-1`, `0-2`로 진단 리포트와 감사 체크를 세우고 최신 기준선을 측정한다.
3. `1-1`~`1-4`를 완료해 잔여 허브와 복잡도, 파편을 정리한다(`1-1`과 `1-2`/`1-4`는 범위가 겹치지 않으면 병렬 또는 순차 진행).
4. `2-1`, `2-2`를 완료해 확장 경계를 연 뒤, 정기 통합 리뷰(`docs/review.md` 8절) 1회를 마치고 `plan-close` 절차로 마감한다.
5. 이후 `docs/plans/index.md` 순서에 따라 `encode-history` 1단계 및 `2-0` 조사(또는 필요 시 `docs/todo.md` 6.5절 인메모리 캐시 개편)에 착수한다.

---

## 7. 수용 기준

1. `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts\check.ps1`이 오류 및 필수 검사 스킵 없이 통과한다.
2. `tests/tools/test_architecture.py`와 `tests/tools/test_metadata_sync.py`가 모두 통과한다.
3. 전 구간(`0-1`~`2-2`)에서 앱 외부 동작, UI 배치, 설정 JSONC 호환, SQLite 스키마, 비파괴 인코딩 및 재처리 방지 불변식이 바뀌지 않는다.
4. `1-1` 완료 시 `EncodeCoordinator`의 `src` 임포트 수(Fan-Out), `__init__` 필드 수, 메서드 수의 전후 감소 실측이 보고에 기록된다.
5. `1-2`, `2-1`, `2-2` 완료 시 기존 조건식 평가, FFmpeg 인자 생성 및 `video_identity_args`, 사후 검증 판정, `batch_subdir_for` 기본 출력이 전후 100% 동일함을 단위 테스트(및 `2-1`의 `measure_encode_scenarios.py`)로 확인한다.
6. `0-1` 완료 후 정기 통합 리뷰(`docs/review.md` 8절) 1회에서 `scripts/report_module_health.py` 출력 기준선을 확인하고 `docs/plans/review_log.md`를 갱신한다.

---

## 8. 진행 기록

- `0-1` 병합: 구현 `830d195`, 감사 지적 보정 `8ebcccc`(main 병합 `48fa532`, squash), 문서 경량 검증 목록 보정 `cf77da6`(main 병합 `41837b5`). main 전체 `check.ps1` 통과(검증 트리 `7441eb2c1d`)
- 편차(승인 전 보정): 문서 경량 검증 목록(`scripts/check_docs_only.py`의 `DOC_READING_TESTS`)에 신규 테스트 모듈이 빠져 main 검사가 실패했고, 한 줄 추가로 보정함. 계획 범위 밖 파일이지만 0-1 병합의 필수 동기화임
- `0-2` 측정(Opus medium 읽기 전용 하위 에이전트): `C901` 15 기준 위반 14건(그중 `noqa: C901` 5건, 15 하향 시 새로 걸리는 9건은 src 4건, scripts 1건, tests 4건). 기준선 대조는 `EncodeCoordinator` Ce 42, 메서드 45, 필드 32 일치, tests 비공개 접근 2,623건 일치, 디미터 1위는 `cleanup_ui_resets.py`(14건)로 확인됨(계획서는 `session_persistence` 10건을 1위로 적었으나 10건은 2위)
- `1-1` 병합: S0~S5(`4f2efcd`, `183e4a5`, `200ea85`, `4aa45f3`), 각 main 전체 `check.ps1` 통과. `EncodeCoordinator` `Ce` 42 -> 31, 메서드 45 -> 28, `__init__` 필드 32 -> 25, 줄 수 742 -> 470
- `1-2` 병합: `f8e590e`, 노드별 핸들러 테이블 전환, 식 34개 차분 실행으로 동등성 확인
- 정기 통합 리뷰: `3705c06` ~ `2f40bb7`(결과는 `docs/plans/review_log.md`)
- `1-3` 병합: `ca3d375`, Ruff `C901` 상한 15 하향, `frame_analysis_service.analyze_batch` 취소 검사 `_check_cancel` 추출, 해당 복잡도 함수 5건은 사유 주석과 함께 `# noqa: C901` 유지
- `1-4` 병합: `f624008`, `table_command_actions.py`를 `table_context_menu.py`로 통합, `session_persistence.py` 디미터 체인 완화, `docs/policy/encoding.md` 참조 동기화. 다른 파편 `frame_analysis_min_tier.py`는 이 병합에서 처리하지 않고 뒤의 `9b95565`에서 처리함
- 정기 리뷰 지적 보정: `d67b477`, `EncodeCoordinator` 배치 정보 계산 `_batch_info` 통합과 `verify_module_size.py` 공개 이름 정리
- `2-1` 병합: 특성화 `2c1678c`, 구현 `17b5f2d`(`EncodePlan.video_filters`, `encode_gate` 크기 규칙 경계 분리)
- `2-2` 병합: `4e2ebad`, 공용 `assert_never` 추가와 상태 표기/문장/재개 분류 완전 분기(`encode_item_execution.py`은 전체 상태 분기가 없어 유지), `batch_subdir_for` 토큰 변환기 구조. 빠른 검사 시간 초과는 워크트리 `check.ps1 -Force` 통과 뒤 `allow_with_violations`로 병합, main 전체 `check.ps1` 통과(검증 트리 `696ce67959`)
- 전범위 리뷰 지적 보정 4건(`7796482..d9a9dad` 리뷰 결과, main 전체 `check.ps1` 통과, 검증 트리 `59dd65620e`): `c91c542`(`EncodeCoordinator`가 이력 저장소와 세션을 직접 소유하고 `EncodeStartPlanner`의 `session`/`history` 노출 제거), `4a2a197`(`command_guard`의 중첩 셸 안 전경 `wait-run.mjs` 차단, `report_module_health` 저장소 루트 상수 재사용), `9b95565`(화질 분석 상태 없는 배선을 `frame_analysis_wiring.py`로 모으고 `frame_analysis_min_tier.py` 흡수, 1-4가 남긴 파편 해소), `4bc3410`(`encode_paths`의 도달하지 않는 파일 이름 치환 제거, 예외 규칙 오류 코드 테스트와 빈 필터 단언 보강)

---

## 부록. 개정 이력

| 판 | 날짜 | 변경 내용 |
|---|---|---|
| 1판 | 2026-12-14 | 최초 작성 (`c41154e` 실측 및 `codebase-cleanup` D10~D12 역할 분담 반영) |
| 2판 | 2026-12-15 | 선행 계획 `policy-and-lifecycle` 신설 반영 및 순서 조정(2번 -> 3번) |

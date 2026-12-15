# 메타 문서, 정책, 용어 검증 보강

> **상태 `running`** | 정책과 용어의 코드 계약 및 메타 문서 참조를 자동 대조하고 공용 JSON 기준 정의와 문서 경로 정리 | 6판 (2026-12-15)

| 항목 | 내용 |
|---|---|
| 계획 경로 | `docs/plans/metadata-validation/plan.md`, 선행 완료 계획 `policy-and-lifecycle`, 후속 필수 의존 계획 없음 |
| 절 안내(`TEMPLATE.md` 뼈대) | 규칙 절 0절, 승인 표 2.1절, 단계표 6.1절, 진행 기록 8절 |
| 표기 | 확인은 3절 기준 커밋의 문서와 코드에서 직접 대조한 사실, 제안은 구현 전 검토할 설계 |
| 개정 | 판 변경 내용은 문서 끝 "부록. 개정 이력" |

---

## 한눈에 보기

> 현행 코드와 직접 비교할 수 있는 정책 값, 계약 표, 용어 표, 아키텍처와 메타 문서 참조를 기존 검사에 추가하고 문서 경로를 정리한다.

| | |
|---|---|
| **목표** | 남은 용어 불일치를 정정하고 공용 JSON 기준 정의 4종(`contracts.json`, `retired_terms.json`, `meta_docs.json`, `hygiene_rules.json`)을 바탕으로 정책, 용어, 아키텍처, 리뷰 기록, 메타 문서와 계획 색인의 회귀 검사를 보강한 뒤 문서 경로와 파일명 정리 |
| **배경** | 링크와 파일이 남아 있으면 현행 값이나 계약 표가 바뀌어도 기존 검사가 통과할 수 있고, 메타 문서 경로, 폐기어, 금지 경로 규칙이 여러 테스트와 스크립트에 중복 하드코딩되어 있음 |
| **진행 상황** | `0-1`~`4-1` 전 단계 완료 및 정기 통합 리뷰(`Sol medium`) 지적 직접 수정 완료(`plan-close` 마감 대기) |
| **다음 작업** | 사용자 허락 후 `plan-close`로 `metadata-validation` 마감 |

**단계 요약**

| 묶음 | 단계 | 결과 | 조건 |
|---|---|---|---|
| 기준선 정리 | `0-1` | `common.md` 누락 열/판정 사유 행과 `encode.md` 설명 줄 폐기어 정정 | 완료 |
| 정책 | `1-1`~`1-2` | `contracts.json` 기반 상수/1:1 계약 표, 기준 코드, 절 앵커, `reason-review` 양방향 대조 | 기준선 정리 |
| 용어 | `2-1`~`2-2` | 용어 색인, 코드 기준 표 생성과 계약 표 대조, `retired_terms.json` 기반 F1/UI 폐기어 회귀 방지 | 기준선 정리 |
| 메타 문서와 계획 색인 | `3-1`~`3-2` | `meta_docs.json`/`hygiene_rules.json`, 문서 지도/경로/`.gitignore`/IDE/아키텍처/훅/리뷰 기록/색인/보존 커밋 검사 및 `pre-commit` 연동 | 기준선 정리 |
| 문서 경로와 파일명 | `3-3` | `meta_docs.json` 기반 루트 문서 편입, 소문자화, 대소문자 정확 검사, 스킬/타 계획/브리지 전환 | `3-1`, `3-2` 병합 및 같은 경로를 쓰는 진행 중 작업 정리 |
| 통합 확인 | `4-1` | 검사, 문서 경로 전환, `module-health-and-extensibility` 및 검토 책임 경계 확인 | 앞 단계 병합 |

**결정 대기**: 없음(6판 공용 JSON 기준 정의, 테스트 모듈 분할과 `pre-commit` 연동, 제외 경계는 0절, 2.2절, 4.5절, 5절에 명시).

---

## 0. 작업 규칙

- [적용 범위](scope.json)
- 테스트 모듈 분할과 `pre-commit` 연동: `tests/tools/test_metadata_sync.py`(기준선 693줄)에 모든 검사를 누적하지 않고, 공용 파서/대소문자/앵커 도우미(`tests/tools/_doc_helpers.py`)와 도메인별 동기화 테스트 모듈(`test_metadata_sync.py` 메타/문서/아키텍처/훅/IDE, `test_policy_sync.py` 정책 `1-1`\~`1-2`, `test_terminology_sync.py` 용어/표/폐기어 `2-1`\~`2-2`, `test_plan_index_sync.py` 색인/리뷰 기록/보존 커밋 `3-2`)로 분리해 병합 충돌과 비대화를 막는다. 분리된 순수 파이썬 동기화 테스트 모듈은 `scripts/hooks/pre-commit`과 `test_shared_pre_commit_hook_enforces_gates`에 모두 연결한다(Qt 렌더링이 필요한 `tests/gui/help/`는 기존대로 `check.ps1` 전담).
- 스크립트 크기 경계: `scripts/check_meta_reminders.py`(기준선 590줄), `scripts/verify_hygiene.py`, `scripts/hooks/command_guard.py`(기준선 845줄)는 `verify_module_size.py` 대상(`SCAN_DIRS`)이므로 900줄 선제 검토선과 1000줄 상한을 넘지 않게 유지한다(`check_meta_reminders.py`가 비대해지면 공용 JSON 로더나 색인 파서를 응집 단위로 분리). `2-1` 표 생성 스크립트는 `scripts/sync_terminology_tables.py`로 둔다.
- 공용 JSON 기준 정의 4종(`docs/policy/contracts.json`, `docs/terminology/retired_terms.json`, `scripts/meta_docs.json`, `scripts/hygiene_rules.json`)은 코드의 기준 값 자체를 복제하지 않고 연결, 목록, 규칙만 담는다. `scripts/` 아래 새 JSON 파일은 `3-1` 생성 시 `scope.json`에 함께 등록한다.
- 역할 분담(`docs/review.md` 1절, 7.1절): 서술형 메타 문서(`docs/plans/**`, `docs/policy/*.md`, `docs/terminology/*.md`, `docs/todo.md`, `docs/review.md`)는 워커가 임의 수정하지 않고 검토 담당이 편집한다. 반면 공용 JSON 기준 정의 4종은 검증/알림 스크립트와 테스트가 소비하는 기계 판독 선언 파일이므로 승인된 스키마 범위 안에서 해당 단계 워커가 `allowed_paths`로 생성/갱신할 수 있다. `3-3`의 문서 이동, 타 계획 `scope.json`, 저장소 밖 브리지 설정(`forbiddenFiles`, `crlfFiles`) 전환은 검토 담당이 직접 수행하거나 코드/테스트 동기화만 좁혀 분리한다.
- `src/`와 측정 스크립트는 비교 기준으로 읽는다. 앱 동작, 설정 기본값, 불변식, 실측 채택 기준은 유지한다(`3-3`의 주석 내 문서 경로 동기화 4곳은 4.6절에 명시). 테스트는 실제 `data/`, 레지스트리, 미디어를 쓰지 않는다.
- 공통 검사가 읽는 형식은 대상을 좁혀 정의한다. 변경 근거와 기대값은 코드의 기준 정의를 가리키고, 실패에는 문서 경로, 줄 또는 행, 관련 심볼을 표시한다.
- 파일 이동과 경로 동기화(`3-3`)는 검사 보강(`1-1`~`3-2`)과 분리해 병합한다.

---

## 1. 배경과 목표

### 1.1 출발점

- 정책 문서는 색인, 상대 링크, 결정 번호, 폐지 경로 흔적을 검사한다. 현행 상수, 코드와 1:1 계약인 표, `기준 코드` 심볼, 로컬 `#` 앵커, `reason-review.md` 행 대조는 검사 범위 밖이다.
- 용어 문서는 고정 파일 목록과 일부 용어의 본문 포함을 보며, `README.md` 도메인 색인 양방향 대조, 코드 기준 표 생성, `QualityZone`/`SmartAction`/`EncodeState`/식별자 표 대조, F1 외 UI 문구와 용어집 자체 본문의 폐기어 검사가 빠져 있다.
- 아키텍처, 가이드, 훅, 리뷰 기록에서는 `AGENTS.md` 0.1절 문서 지도와 `meta_docs.json` 대조, 상시 문서의 비-`.py` 저장소 경로(`docs/`, `.agents/`, `.claude/`), `.gitignore`와 금지 경로 교차 검증, `pyproject.toml`/`.vscode/settings.json` 전체 공통 규칙 및 Python 버전 3자 일치, `docs/architecture.md` 3절 표 짧은 `.py`/SQLite 18테이블/6절 스킬 목록 양방향 일치, `USER_GUIDE.md` 설정 수와 열 프리셋, `docs/review.md` 상대 링크, `.claude/settings.json`과 `command_guard.py` 모드, `PYRIGHT_THREADS` 동기화, `REVIEW_LOG.md` 보존/조상 단조성, `AGENTS.md` 4절 전역 금지 문자의 자동 검사가 비어 있다.
- 계획 색인은 `parse_plan_scopes`가 처리 순서 표의 헤더, 열 수, 링크, 표 내 중복, `scope.json` 기본 구조를 검증한다. 활성 상태 허용값, 완료 표 중복, 선행 계획, 단계표 상태, 보존 기준 커밋의 Git 트리 원문 복원은 별도 구조 검사가 필요하다.

### 1.2 목표와 사용 시나리오

- 코드의 상수, 규격 표, 열 이름, 테이블 목록, 심볼을 바꾸고 정책, 용어, 아키텍처 문서를 갱신하지 않으면 해당 행과 코드 심볼을 지목해 실패한다.
- 파일, 심볼, `#` 앵커, 훅 진입점, `REVIEW_LOG.md` 해시, 계획 선행 관계나 `reason-review.md` 짝이 어긋나면 검출한다.
- 사용자 노출 화면(F1 도움말 4탭과 GUI 메시지)과 문서에서 폐기 문구 및 `AGENTS.md` 4절 금지 문자가 되살아나면 실패한다. 검색 전용 별칭과 승인된 문맥 표기는 유지한다.
- 이동한 문서는 문서 지도에서 찾을 수 있고, 경로를 읽는 검사와 도구가 대소문자까지 정확히 대조하며, 완료 계획 원문은 3세대 보존 커밋 경로 모두에서 복원된다.

---

## 2. 결정

### 2.1 확정한 결정 (승인 표)

| 번호 | 결정 | 승인일 |
|---|---|---|
| M1 | 기준 커밋을 `add472b`로 두고 확인된 문서 불일치와 정책, 용어, 메타 문서 및 계획 색인의 기계적 검증을 보강 | 2026-12-15 |
| M2 | 용어 자연스러움, 아키텍처 책임 설명, 과제 완료 및 보류 판단, 실측 및 실기 유효성은 정기 리뷰 범위로 유지 | 2026-12-15 |
| M3 | `3-1`, `3-2` 병합 뒤 루트 메타 문서의 `docs/` 편입과 Markdown 파일명의 일괄 소문자화를 별도 작업으로 등록 | 2026-12-15 |

### 2.2 결정 상태

- 확정 범위는 2.1절을 따른다. [정책 색인](../../policy/README.md), [판정 정책](../../policy/evaluation.md), [실측 근거와 기각 대안](../../policy/calibration.md), `AGENTS.md` 5절을 대조했다. 현행 정책과 기각 대안의 재검토 조건은 유지한다.
- **4판 기준선 및 범위 보완(`5a5a685` 대조)**:
  - **기해소 정리**: `docs/todo.md` 8절 검사 주체(`0604b68`), `test_metadata_sync.py`의 `policy-and-lifecycle` 예외 분기(`5a5a685`), `parse_plan_scopes` 기본 구조 검증(`0604b68`), F1 판정 원리/용어 사전 기본 폐기어 테스트(`6d15fef`)는 기준선에 이미 반영되어 제외한다.
  - **구체화 및 고효율 보강**: `1-1`(상수 셀 경계 고정 + 정책 1:1 코드 계약 표), `1-2`(4개 도메인 문서 `기준 코드` 파싱, 클래스 멤버 AST, GFM `#` 앵커, `reason-review.md` 양방향 대조), `2-1`(`DEFAULT_COL_ORDER`+`COL_INDEX_TO_ID` 전환, 생성 CLI/마커, 계약 용어 표/식별자 대조), `2-2`(F1 4탭/검색 별칭/승인 문맥 구분/비-도움말 UI 금지어), `3-1`(`CLAUDE.md` `pre-bash` 전제 교정, `docs/architecture.md` 짧은 `.py`/SQLite 18테이블/단축키 수, `USER_GUIDE.md` 설정 수/열 프리셋, `PYRIGHT_THREADS`, `REVIEW_LOG.md` 연속성, `AGENTS.md` 4절 전역 금지 문자), `3-2`(이력 환경 판별, 보존 커밋 3세대 경로, 선행/상태 규칙), `3-3`(역할 분담, 스킬 단독 백틱 경로화, 타 계획 `scope.json`/코드 주석/보조 문서 전수 전환, `_exists_exact_case`)를 4절에 구체화했다.
- **5판 공용 JSON 기준 정의 도입 및 제외 경계**:
  - **도입(4종)**: 2곳 이상에 중복 하드코딩되거나 문서-코드 연결을 선언적으로 공유하는 영역만 JSON 기준 정의로 추출한다: (1) `docs/policy/contracts.json`(정책 절/행 <-> 코드 심볼 연결, 값 복제 금지), (2) `docs/terminology/retired_terms.json`(폐기어, 금지 비ASCII 문자 코드포인트, 적용 범위, 승인 문맥), (3) `scripts/meta_docs.json`(메타 문서 경로, 문서 크기 기준, 문서 지도 포함 여부, 역할 태그), (4) `scripts/hygiene_rules.json`(위생 검사와 `command_guard.py` 공용 금지 경로 규칙).
  - **과설계 제외(4종)**: 제품 코드 상수/규격/인코더/설정 스키마(파이썬 정적 타입 유지), 제품 코드 UI 문자열/열/상태/사유/용어 사전(다국어 착수 전까지 코드 기준 정의 유지), `INDEX.md`의 JSON 생성(`scope.json` 분리와 구조 검사로 충분), 용어 문서 본문 전체의 JSON 생성은 도입하지 않는다(4.5절, 5절).
- **6판 정합성 교정 및 미고려 영역 보강**:
  - **정합성 교정**: (1) `0절`/`6.1절` 서술 `.md` vs 기계 판독 JSON 역할 경계 일치, (2) 실측 확인된 `common.md` 7.2절 `PASS_MANUAL_EXCLUDE` 누락 행을 `0-1`에 추가하고 `_SMART_ACTION_META` 17종으로 정정, (3) `common.md` 6.1절 생성 표를 `| 열 | full | short | 기본 표시 |` 단일 4열 규칙으로 확정, (4) `docs/architecture.md` 3절 표 `대표 진입점` 행별 패키지 결합(140종)과 `src/service/` 테이블 상수 18종 대조로 교정, (5) `REVIEW_LOG.md` 현행 다중 범위 줄을 반영해 조상 단조성(`git merge-base --is-ancestor`)으로 교정, (6) `module-health-and-extensibility`(`ready` 상태의 후속 결정 대기)와 `encode-eta-accuracy`(무백틱 상태 셀)를 반영해 `3-2` 규칙과 동적 `상태` 열 파싱 교정, (7) `3-3`에 브리지 `crlfFiles`, `AGENTS.md` 0.1절 문서 지도, `README.md`/`QA_CHECKLIST.md`/`reason-review.md`/`REVIEW_LOG.md`/`docs/terminology/README.md` 전환 반영.
  - **신규 보강**: (1) `tests/tools/` 도메인별 테스트 모듈 분리와 `scripts/hooks/pre-commit` 연동, (2) `AGENTS.md` 0.1절 문서 지도 <-> `meta_docs.json` 양방향 검증, (3) 상시 문서(`docs/todo.md` 제외)의 비-`.py` 저장소 경로(`docs/`, `.agents/`, `.claude/`) 실존 검사, (4) `.gitignore` <-> `hygiene_rules.json` 금지 경로 샘플 `git check-ignore` 교차 검증, (5) `pyproject.toml`/`.vscode/settings.json` 전체 공통 규칙 및 Python 버전 3자 일치, `docs/architecture.md` 6절 스킬 목록 양방향 일치.
- 결정 대기 없음. 구현 중 정책 변경이나 기각 대안 재검토가 필요해지면 사유를 이 절에 먼저 올린다.

---

## 3. 현재 상태

기준 커밋 `5a5a685` (`0604b68`, `c9ad259`, `5a5a685` 반영).

| 확인 항목 | 기준선 | 근거 |
|---|---|---|
| 용어 문서 불일치 | (1) `출력 해상도`가 `common.md` 6.1절 열 명세에 빠져 있음(6.2절에만 존재). (2) `_SMART_ACTION_META`는 17종이나 `common.md` 7.2절 표에 `PASS_MANUAL_EXCLUDE`(`보존` / `인코딩 제외`) 행이 빠져 16행뿐(표 아래 불릿에만 존재). (3) `encode.md` 7줄에 폐기어 `프레임레이트` 1건이 남아 있음(`DEFAULT_HIDDEN_COLS`는 9개 열이며 `키프레임 교정`은 `encode_summary.py`의 `KEYFRAME_FIX` 목적 표기 문맥이 별도 존재) | `docs/terminology/common.md` 6.1~6.2절, 7.2절, `docs/terminology/encode.md` 7줄, `src/core/messages.py` `COLUMN_LABELS`, `src/core/smart_action.py` `_SMART_ACTION_META`, `src/gui/table/column_sizing.py` `DEFAULT_COL_ORDER`/`DEFAULT_HIDDEN_COLS`, `src/gui/table/column_layout_state.py` `COL_INDEX_TO_ID` |
| 기해소된 기준선 항목 | `docs/todo.md` 8절은 이미 `test_metadata_sync.py`와 `check_meta_reminders.py` 역할을 구분해 적고 있고, `test_metadata_sync.py`의 `policy-and-lifecycle` 예외도 `5a5a685`에서 제거됨. `parse_plan_scopes`는 헤더, 열 수, 링크, 활성 표 중복, `scope.json` 구조를 이미 검증함 | `docs/todo.md` 8절, `tests/tools/test_metadata_sync.py` 656줄, `scripts/check_meta_reminders.py` 140~176줄 |
| 정책과 기준 코드 | 정책 파일 색인, 경로, 결정 번호 검사는 있으나 상수 셀/계약 표 대조가 없음. 도메인 4개 문서 `- **기준 코드**:` 37줄 중 `is_keyframe_exceeded`, `_rebuild_exception_rules`는 클래스 멤버이고, 로컬 `#` 링크는 4개 파일 `#선정-이유-미확인-항목`이 있음. `reason-review.md` 37행과 도메인 4문서 표 행 이름 33행(이 중 4개 행은 `calibration.md` 등 분산) 간 양방향 검사가 없음 | `docs/policy/*.md`, `src/core/evaluation/evaluator.py` 94줄, `src/service/session.py` 175줄, `tests/tools/test_metadata_sync.py` 593~629줄 |
| 용어 표와 노출 문구 | `docs/terminology/`는 고정 6파일 목록만 검사하고 `README.md` 색인과 하위 파일을 양방향 비교하지 않음. `test_help_concepts_page.py`, `test_glossary_data.py`, `test_glossary_view.py`에 기본 폐기어 검사가 이미 있으나 F1 안내/단축키 탭과 비-도움말 UI 문구, `QualityZone`/`SmartAction`/`EncodeState` 표 대조는 비어 있음. `docs/terminology/README.md` 5~7절은 `test_metadata_sync.py` 수동 목록을 가리킴 | `docs/terminology/README.md` 5\~7절, `tests/gui/help/test_help_concepts_page.py` 618\~623줄, `test_glossary_data.py` 119\~125줄, `test_glossary_view.py` 15\~38줄 |
| 메타, 아키텍처, 훅, 리뷰 로그 | `AGENTS.md` 0.1절 문서 지도(11종)와 상시 문서의 `docs/`/`.agents/` 백틱 경로, `.gitignore` 교차 검증, `pyproject.toml`/`.vscode/settings.json` 전체 공통 규칙 및 Python 버전 3자 일치가 미검사. `CLAUDE.md`에는 `PreToolUse(Bash\|PowerShell)`과 `scripts/hooks/command_guard.py`만 있고 `pre-bash` 토큰은 `.claude/settings.json`에만 있음. `docs/architecture.md` 3절 표 `대표 진입점` 짧은 `.py` 140종(본문 114줄 `test_architecture.py` 별도)/SQLite 18테이블 상수/`89종` 단축키/6절 스킬 목록 양방향, `USER_GUIDE.md` 5범주 중 4범주 설정 수(`69`/`71`)/열 프리셋, `docs/review.md` 링크, `REVIEW_LOG.md` 16건(기준선 1+15건, 9줄은 2범위 기재로 조상 단조성 성립), `AGENTS.md` 4절 전역 금지 문자는 미검사(현재 `.md`와 `src/` 위반 0건) | `AGENTS.md` 0.1절, `CLAUDE.md`, `.claude/settings.json`, `pyproject.toml`, `.vscode/settings.json`, `docs/architecture.md` 3절/5.2절/6절, `docs/user_guide.md` 7.1절, `docs/plans/review_log.md` 8\~10줄, `tests/gui/help/test_help_sync_text.py` 23\~32줄 |
| 계획 색인과 보존 커밋 | `INDEX.md` 완료 표 보존 커밋 중 `1b013e2` 3건은 구 완료 하위 폴더에 있고 `scope.json`이 없으며, `c9ad259` 1건은 `docs/plans/policy-and-lifecycle/`에 있음. 현행 `module-health-and-extensibility`는 `ready` 상태이나 후속 결정 대기가 기재되어 있고, `encode-eta-accuracy` 6.1절 단계표는 상태 셀에 백틱이 없으며 계획마다 `상태` 열 위치가 다름. `pre-commit`은 `.git/precommit-stage`에서 실행되어 `GIT_DIR`을 상속하며 현재 `test_metadata_sync` 하나만 호출함 | `docs/plans/index.md` 54\~59줄, `docs/plans/module-health-and-extensibility/plan.md` 33줄, `docs/plans/encode-eta-accuracy/plan.md` 172\~186줄, `scripts/hooks/pre-commit` 21\~40줄, `tests/tools/test_metadata_sync.py` 650\~665줄 |
| `3-3` 연동과 계획 겹침 | `test_agent_skills_references_exist`의 `search_roots`에 `docs`가 없어 스킬 내 `docs/todo.md`/`docs/review.md`/`docs/architecture.md` 단독 백틱이 `3-3` 시 실패함. `module-health-and-extensibility`와 `docs/review.md`, `periodic-review/SKILL.md`가 겹치고, `src/`/`tests/` 4곳에 이동 대상 문서 주석/문자열이 있으며, 브리지 `config.json`의 `forbiddenFiles`(`docs/todo.md`, 구 `POSTHOC_REVIEW.md`)와 `crlfFiles`(`docs/todo.md`, 마감된 `direct-encoding/plan.md`) 동기화가 필요함 | `tests/tools/test_metadata_sync.py` 482~514줄, `docs/plans/module-health-and-extensibility/scope.json`, `src/core/messages.py` 361줄, `src/core/evaluation/size_estimator.py` 19줄, `tests/core/test_messages.py` 86줄, `tests/tools/test_command_guard.py` 165줄 |

---

## 4. 설계

### 4.1 확인된 문서 불일치 정리 (`0-1`)

- `docs/terminology/common.md` 6.1절에 `출력 해상도` 행을 추가하고 `full`과 `short`를 `COLUMN_LABELS`(`출력 해상도`, `출력 해상도`)와 맞춘다(추후 `2-1` 표 생성 규칙 전환 전 기준선 정정).
- `docs/terminology/common.md` 7.2절 `권장 처리와 판정 사유` 표에 누락된 `PASS_MANUAL_EXCLUDE`(`보존` / `인코딩 제외`) 행을 추가해 `_SMART_ACTION_META` 17종과 맞춘다.
- `docs/terminology/encode.md` 7줄의 폐기어 `프레임레이트`를 `FPS`로 정정한다.
- `docs/todo.md` 8절과 `policy-and-lifecycle` 예외 분기는 `5a5a685` 기준 이미 해소됨을 확인하고 건드리지 않는다.

### 4.2 정책 값, 계약 표, 기준 참조와 `reason-review` 정합성 (`1-1`~`1-2`)

#### 1) 현행 상수와 1:1 계약 표 대조 (`1-1`)

| 문서 경로 | 대상 절/열 | 코드 기준 | 비교 단위 |
|---|---|---|---|
| `calibration.md` | `상수 실측 근거 요약` 표 3열(`현행 값과 역할`) | `src/core/quality_target.py` (`BASELINE_CQ_*`, `PROTECT_CQ_ABSOLUTE_MAX`, `ENCODER_QUALITY_BITRATE_K`, `QUALITY_BITRATE_K`, `ENCODER_QUALITY_MAPPINGS`, `ENCODER_SIZE_FACTORS`, `TEN_BIT_OUTPUT_SIZE_FACTORS`, `ROUNDTRIP_*`), `src/core/resolution_tiers.py` (`MIN_DOWNSCALE_AREA_RATIO`), `src/core/encode_concurrency.py` (`AUTO_JOBS_*`), `src/core/encode/encode_progress.py` (`EARLY_STOP_*`) | 지정 행의 3열 현행 값(4열 실측 근거, 5열, 기각 대안 제외) |
| `calibration.md` | `사전 걸러내기, 곡선 측정과 BD-Rate 계산` 절 | `scripts/policy_bdrate.py` (`MIN_POINTS`, `MIN_OVERLAP_RATIO`, `TRAPEZOIDS`) | 최소 점 `4`, 겹침 비율 `50%`와 `0.5`, 적분 구간 `400` |
| `calibration.md` | `채택 판정 순서` 8행 표 | `scripts/policy_bdrate.py` (`decide`) | 판정 순서, 임계값 경계, 판정, 사유 코드 |
| `evaluation.md` | `축소 후보 선택, 가드와 최대 비트레이트` `가드와 화질 보호` 문장 | `src/core/resolution_tiers.py` (`MIN_DOWNSCALE_AREA_RATIO`) | 지정 현행 문장의 퍼센트(`95%`) |
| `evaluation.md` | `코덱 가중치` 표, `해상도 규격과 출력 크기` 8규격 표, `예외 규칙의 평가와 보안 경계` 허용 표 | `src/core/codec_groups.py`/`CodecWeightsConfig`, `src/core/resolution_tiers.py` (`RESOLUTION_TIERS`), `src/core/evaluation/exception_rules.py` | 코덱 목록과 기본 가중치, 8규격 이름/박스/최대 비트레이트, 허용 속성/함수/메서드 집합 |
| `encoding.md` | `인코딩 계획과 명령 생성` 활성 인코더 6종 표 | `src/core/encoder_specs.py` | 인코더 키, 품질 옵션, 척도 범위, 기본 인자, 10비트 프로필 |

- 표 셀은 3열(`현행 값과 역할`) 또는 계약 열만 읽고 4열 과거 실측 표본값, 날짜, 기각 대안 수치는 검증에서 제외한다. 백틱과 단위를 정규화하고 누락, 중복, 해석 불가, 값 불일치를 각각 드러낸다.
- **정책-코드 바인딩 맵(`docs/policy/contracts.json`)**: 상수 값 자체는 절대 JSON에 복제하지 않고 `policy_doc`, `section`, `row_key`, `module`, `symbols`, `format` 연결 선언만 저장한다. `1-1` 테스트(`tests/tools/test_policy_sync.py`)는 이 JSON을 읽어 실제 코드 모듈을 import해 문서와 대조하고, `scripts/check_meta_reminders.py`도 같은 JSON을 읽어 `src/` 기준 상수 파일이 작업 트리에서 바뀔 때 관련 정책 문서 동기화 안내를 출력한다.

#### 2) 기준 코드, `#` 앵커와 `reason-review` 양방향 대조 (`1-2`)

- **기준 코드 파싱 범위**: 도메인 4개 정책 문서(`evaluation.md`, `analysis.md`, `encoding.md`, `app-data-and-ux.md`)의 `- **기준 코드**:` 줄만 대상으로 고정한다(`reason-review.md` 표 1열 축약 표기는 별도 형식이라 제외).
- 디렉터리 그룹(예: `` `src/core/analysis/`(`file_manager.py`, `file_fingerprint.py`) ``)과 단일 파일 경로를 결합해 실존 파일 여부를 검사한다.
- 파일 뒤 괄호 속 심볼은 해당 파일 AST에서 모듈 최상위 정의(`FunctionDef`, `AsyncFunctionDef`, `ClassDef`, `Assign`, `AnnAssign`)와 최상위 `ClassDef` 직계 메서드/속성(`is_keyframe_exceeded`, `_rebuild_exception_rules` 등)을 확인한다.
- 로컬 Markdown `#` 절 링크(`doc.md#anchor`, 같은 파일 `#anchor`)는 대상 파일과 헤딩에서 생성한 GFM 앵커(코드 펜스 제외, 구두점 제거, 공백 -> `-`, 한글/소문자 유지, 중복 헤딩 `-1`/`-2` 접미사)를 함께 확인한다. 외부 `http(s)` 링크는 제외하고, 고정 단위 테스트 예제로 공백, 한글, 중복 제목을 검증한다.
- **미확인 목록 양방향 대조**: `reason-review.md`의 4개 절 표 행 이름(1열 `(` 앞 제목)과 4개 도메인 문서 `## 선정 이유 미확인 항목` 표의 행 이름(1열)을 양방향 대조한다(기존 합산 구조인 4개 행은 명시 매핑으로 허용).

### 4.3 용어 표, 생성 구간과 노출 문구 (`2-1`~`2-2`)

#### 1) 용어 색인, 코드 기준 표 생성과 계약 표 대조 (`2-1`)

- `docs/terminology/README.md`의 `## 도메인 문서 색인` 표에 있는 링크와 `README.md` 자신을 제외한 직접 하위 용어 문서를 양방향 비교한다. 다른 절의 링크가 빠진 색인 행을 대신하지 못하게 한다.
- `common.md` 6.1절 `표 열 명세`는 `src/gui/table/column_sizing.py`의 `DEFAULT_COL_ORDER` 순서와 `src/gui/table/column_layout_state.py`의 `COL_INDEX_TO_ID`를 거쳐 `src/core/messages.py`의 `COLUMN_LABELS`와 `src/gui/table/table_columns.py`의 `COL_DEFS`를 대조해 생성한다.
  - `ColumnId`, `COLUMN_LABELS`, `COL_INDEX_TO_ID`, `COL_DEFS`, `DEFAULT_COL_ORDER` 간 열 ID 누락과 중복 0건을 검사한다.
  - 표 형식은 `| 열 | full | short | 기본 표시 |` 4열 단일 규칙으로 확정한다(`열`은 `short`, `기본 표시`는 `DEFAULT_HIDDEN_COLS` 9개 열이면 `숨김`, 그 외 `표시`로 코드에서 직접 산출해 특례 표기 제거). `<!-- BEGIN GENERATED: table-columns -->` / `<!-- END GENERATED: table-columns -->` 마커 사이만 `scripts/sync_terminology_tables.py --write`가 갱신하며, 기존 파일의 줄바꿈(`LF`/`CRLF`)을 `newline=""`로 감지해 그대로 보존하고 표 패딩 금지를 유지한다.
  - `tests/tools/test_terminology_sync.py`는 메모리에서 생성한 표 문자열과 체크인된 마커 구간이 일치하는지 읽기 전용으로 비교한다.
- **추가 코드 계약 용어 대조**:
  - `common.md` 7.1절(`QualityZone` 화질 등급 3종), 7.2절(`_SMART_ACTION_META` 권장 처리/판정 사유 17종: 내부 판정 키 집합 일치, `권장 처리`는 `action_label` 접두 일치로 괄호 부기 허용, `판정 사유`는 `/` 분리 항목에 `reason_label` 포함 검사), `encode.md` 2절(`src/core/encode/encode_state.py` `EncodeState` / `src/core/encode/encode_batch_book.py` 상태 표기/툴팁)과 3절(`src/service/encode/encode_reasons.py` 사유), `docs/terminology/README.md` 5절 기준 정의 표와 8절 코드 식별자 표의 심볼 실존 여부를 검사한다.

#### 2) 노출 문구 및 용어집/UI 폐기어 회귀 검사 (`2-2`)

- **공용 레지스트리(`docs/terminology/retired_terms.json`)**: `test_metadata_sync.py`(`deprecated`, `plan_terms`, `화질 비교`), `test_glossary_view.py`(`_RETIRED_LABELS`), `test_help_concepts_page.py`, `test_glossary_data.py`, `test_help_sync_text.py`(`_FORBIDDEN_CHARS`) 5곳에 중복 하드코딩된 폐기어, 금지 비ASCII 문자 코드포인트, 적용 범위(`scopes`: `user_docs`, `operating_docs`, `help_html`, `gui_strings`, `terminology_body`), 승인 문맥(`allow_contexts`: `단축키`, `제외된 과화질`, `탐색기`, `선택 폴더 탐색`, `KEYFRAME_FIX`)을 단일 JSON으로 통합한다. `docs/terminology/README.md` 5~7절의 `test_metadata_sync.py` 수동 참조 문구도 `retired_terms.json` 기준으로 갱신한다(검토 담당).
- 기존 `test_help_concepts_page.py`, `test_glossary_data.py`, `test_glossary_view.py`를 기준선으로 삼고, F1 도움말 4개 렌더링 함수(`build_guide_html`, `build_concepts_html`, `build_syntax_shortcuts_html`, `build_glossary_html`)의 `_strip_tags` 출력 전체에 `retired_terms.json` 기반 화면별 금지어 검사를 적용한다. `GLOSSARY_TERMS`의 중복 `term` 및 빈 설명 금지도 함께 확인한다.
- `glossary_data.py`의 `keywords` 검색 별칭(`프레임레이트`, `소요`, `단축`, `재귀 탐색`)은 `filter_glossary_terms` 검색을 통과하되 `build_glossary_html` 가시 본문에는 나오지 않음을 검증한다.
- 승인된 문맥(`단축키`, `제외된 과화질` 카드의 `단축`, `탐색기`, `선택 폴더 탐색`, `KEYFRAME_FIX` 목적 문맥 `키프레임 교정`)을 통과 사례로 두고, 도움말 밖 `src/core/messages.py`와 `src/gui/` 사용자 노출 문자열 및 `docs/terminology/` 본문(`쓰지 않음` 열 제외)에서 `retired_terms.json`의 명확한 복합 금지어 재유입을 검출한다.

### 4.4 메타 문서, 아키텍처, 훅, 리뷰 기록, 전역 문자와 계획 색인 (`3-1`~`3-2`)

#### 1) 메타 문서, 아키텍처, 훅, IDE, 리뷰 기록, 전역 금지 문자 (`3-1`)

- **메타 문서 매니페스트(`scripts/meta_docs.json`)**: `test_metadata_sync.py`(`_DOC_FILES`, `_TERMINOLOGY_FILES`, `_REFERENCE_DOC_FILES`, `_DECISION_GUARD_DOC_FILES`, `_INDEX_PATH`), `check_meta_reminders.py`(`DOC_BUDGETS`, `REVIEW_LOG_REL_PATH`, `INDEX_REL_PATH`), `test_architecture.py`(`docs/architecture.md`) 3곳의 문서 경로, 문서 크기 기준(KB, 예산 비대상 문서는 `null`), `AGENTS.md` 0.1절 문서 지도 포함 여부(`in_doc_map`), 역할 태그를 단일 JSON으로 통합한다.
- **저장소 위생/훅 금지 경로 규칙(`scripts/hygiene_rules.json`)**: `scripts/verify_hygiene.py`(`FORBIDDEN_*`)와 `scripts/hooks/command_guard.py`(`FORBIDDEN_ADD_PATTERNS`)의 중복 금지 경로 목록을 단일 JSON으로 통합한다(`command_guard.py`는 외부 에이전트 전역 훅에서도 호출되므로 `sys.path` 의존 없이 `Path(__file__).resolve().parents[1] / "hygiene_rules.json"` 상대 경로로 읽음). `.git` 존재 환경에서는 `hygiene_rules.json`의 금지 파일/디렉터리 대표 샘플 경로들이 `.gitignore`에서 `git check-ignore`로 모두 무시되는지 교차 검증한다.
- **`AGENTS.md` 0.1절 문서 지도 및 상시 문서 저장소 경로**: `AGENTS.md` 0.1절 문서 지도 목록과 `meta_docs.json`의 `in_doc_map` 대상이 양방향 일치하는지 검사한다. 또한 상시 문서(`README.md`, `docs/architecture.md`, `AGENTS.md`, `docs/review.md`, `CLAUDE.md`, `docs/user_guide.md`, `docs/qa_checklist.md`, `docs/terminology/*.md`; 미래 예정 경로를 적는 `docs/todo.md` 제외)의 백틱 `docs/`, `.agents/`, `.claude/` 경로도 실존 여부를 검사한다(규칙 인용 1곳 예외는 좁게 유지).
- **`pyproject.toml`과 `.vscode/settings.json` 전체 동기화**: `pyproject.toml`의 `requires-python`, Ruff `target-version`, BasedPyright `pythonVersion` 3자 버전 일치와, `.vscode/settings.json`의 `exclude` 및 `diagnosticSeverityOverrides` 공통 규칙 전체(테스트 편의 예외인 `reportPrivateUsage`만 명시 허용) 일치를 검증한다.
- `docs/user_guide.md` 7.1절에서 `코어 설정 (\d+)개`와 합계(`(\d+)개 항목`) 및 5개 범주 중 항목 수가 적힌 4개 범주(`일반`, `해상도 및 분석`, `판별 기준`, `인코딩`) 항목 수 합이 `CORE_SETTING_COUNT`(+2)와 일치하는지 추출 검사한다(다른 절 숫자의 우연 일치 차단). `USER_GUIDE.md` 2.3절 열 프리셋 5종 목록과 순서도 `src/gui/table/column_presets.py`와 대조한다.
- `docs/architecture.md` 3절 표(`패키지 | 책임 | 대표 진입점 | 의존 방향`)의 `대표 진입점` 열 짧은 `.py`(기준선 140종)를 해당 행 `패키지` 경로와 결합해 `src/<패키지>/<파일>.py` 실존 여부를 검사한다(본문 114줄 `test_architecture.py` 오탐 차단). 5.2절 SQLite 18개 테이블 이름은 `src/service/` 6개 스키마/저장소 모듈의 `*_TABLE*` 상수 집합과 양방향 대조하고, 3.2절 단축키 수가 `len(SHORTCUT_SPECS)`와 일치하는지, 6절 스킬 목록 행의 스킬 집합이 `.agents/skills/`와 양방향 일치하는지 검사한다.
- `docs/review.md`와 `.agents/skills/*/SKILL.md`의 실제 상대 링크를 검사한다(`docs/review.md`를 `_REFERENCE_DOC_FILES` 또는 전용 링크 검사에 편입).
- `test_done_plan_folder_absent_and_unreferenced`에서 불필요한 `docs/review.md` 예외를 제거하고, `AGENTS.md`는 규칙 인용 문맥 1곳만 좁게 허용하며, `docs/plans/*.md`와 `.agents/skills/*/SKILL.md`를 스캔 대상에 포함한다.
- `CLAUDE.md`의 `@AGENTS.md` 대상 파일, `PreToolUse(Bash|PowerShell)`, `scripts/hooks/command_guard.py`가 `.claude/settings.json`과 일치하는지 검증하고, `.claude/settings.json`의 `pre-bash` 인자가 `command_guard.py`의 실제 지원 모드(`pre-bash`, `pre-agy`, `check_cline_payload` 공용)인지 함께 확인한다. `scripts/hooks/pre-commit`의 `--threads` 값과 `scripts/check_runner.py` `PYRIGHT_THREADS` 일치 및 분리된 동기화 테스트 모듈(`test_metadata_sync`, `test_policy_sync`, `test_terminology_sync`, `test_plan_index_sync`) 전체 호출을 함께 확인한다.
- `docs/plans/review_log.md`의 `완료 구간` 기록이 보존 규칙(기준선 1건 + 최근 15건 = 16건 이하)과 해시 형식을 지키는지 검사하고, `.git` 이력 환경에서는 각 해시의 커밋 실존, 항목별 `start <= end`, 연속 항목 간 `prev_end <= next_start` 조상 단조성(`git merge-base --is-ancestor`, 9줄처럼 본문 내 재감사 범위가 함께 적힌 기존 기록 호환)을 확인한다.
- `AGENTS.md` 4절 금지 비ASCII 문자(가운뎃점, 화살표, 역화살표, 겹화살표, 절 기호, 줄표, 반각 줄표, 꺾쇠)를 `docs/terminology/retired_terms.json`에서 읽어 모든 `.md` 문서(승인 배지 특수 기호 제외)와 `src/**/*.py`에 들어오지 않도록 전역 회귀 검사를 추가한다.

#### 2) 계획 색인과 보존 커밋 복원 (`3-2`)

- `scripts/check_meta_reminders.py`의 `parse_plan_scopes`가 이미 처리하는 헤더, 열 수, 계획 링크, 활성 표 중복, `scope.json` 구조 검증 위에 다음을 보강한다(`tests/tools/test_plan_index_sync.py` 및 `test_check_meta_reminders.py`).
  - 활성 표 상태 허용값(`idea`, `deciding`, `ready`, `running`, `hold`), `hold` 시 `대기 사유 != "-"`, 모든 활성 `PLAN.md` `한눈에 보기`에 `**결정 대기**` 줄 존재 여부(`deciding` 상태일 때는 `없음`으로 시작 금지, `ready`/`running`은 후속 단계 보류 결정 기재 허용), `PLAN.md` 단계표(헤더에서 `상태` 열 인덱스를 동적으로 찾고 선택적 백틱을 제거)의 상태 값이 허용값(`미착수`, `진행`, `병합`, `보류`)만 쓰는지 확인한다.
  - `## 완료` 표 파싱: 완료 표 내부 계획명 중복 및 활성-완료 간 중복 금지, `완료일`(`YYYY-MM-DD`)과 `보존 기준 커밋`(`[0-9a-f]{7,40}`) 형식 검사.
  - `선행 계획` 셀 파싱(`-` 제외, 쉼표 분리): 활성 또는 완료 표에 실존하는 계획명인지, 자기 참조나 순환 참조가 없는지, 미완료 선행 계획이 남아 있을 때 `ready`/`running` 상태가 아닌지 확인한다.
- **보존 기준 커밋 복원과 스테이징 환경 분리**:
  - `(_REPO_ROOT / ".git").exists()`로 Git 이력 접근 환경을 판별한다(공유 `pre-commit` 훅은 `.git/precommit-stage`에서 실행되며 `GIT_DIR` 환경변수를 상속하므로 단순 `git rev-parse` 대신 `.git` 존재 여부와 `GIT_DIR` 영향 배제로 스테이징 사본을 정확히 구분).
  - 이력 환경에서는 보존 기준 커밋을 커밋 객체로 해석한 뒤 `git ls-tree -r --name-only <해시> -- docs/plans` 결과에서 해당 계획의 원문(`/<이름>/plan.md`, `/<이름>/plan.md`, `1b013e2` 시점 구 완료 하위 폴더 포함)을 찾아 읽는다(`scope.json`은 `c9ad259` 이후 완료 계획에만 필수 요구). `tests/tools/test_plan_index_sync.py`에 이 로직을 두고 `"docs/plans/"` + `"done/"` 직접 리터럴을 쓰지 않아 `scripts/` 폐지 경로 검사와 충돌하지 않게 한다.
  - `.git` 없는 스테이징 사본에서는 해시 형식과 표 구조 검사만 수행하고, 이력 환경에서 커밋 해석이나 원문 읽기에 실패하면 검증 실패로 보고한다. 격리된 임시 Git 저장소 단위 테스트로 두 환경과 실패 분기를 검증한다.

### 4.5 구조화 원본(JSON 기준 정의)과 제외 경계

| 대상 | 이번 계획의 처리 | 제외 사유 / 후속 조건 |
|---|---|---|
| 정책 <-> 코드 바인딩(`docs/policy/contracts.json`) | `1-1` 도입: 문서 절/행과 코드 심볼의 연결만 선언(값 복제 금지), `test_metadata_sync`와 `check_meta_reminders` 공용 | 기준 값 자체는 `src/` 파이썬 코드에 유지 |
| 폐기어/금지 문자/승인 문맥(`docs/terminology/retired_terms.json`) | `2-2` 도입: 5곳 중복 목록 통합, `test_metadata_sync`/`tests/gui/help/`/UI 검사 공용 | 용어 본문 전체의 JSON 생성은 서술 편집성 저하로 제외 |
| 메타 문서 매니페스트(`scripts/meta_docs.json`) | `3-1` 도입: 경로, 크기 기준, `in_doc_map`, 역할 태그 통합, `3-3` 단일 전환 지점 | 문서 본문 서술은 Markdown 유지 |
| 위생/훅 금지 경로(`scripts/hygiene_rules.json`) | `3-1` 도입: `verify_hygiene.py`와 `command_guard.py` 공용(`sys.path` 무의존 상대 경로 로드) + `.gitignore` `git check-ignore` 교차 검증 | `.gitignore` 파일 생성 자체는 Git 고유 문법이라 제외 |
| 제품 코드 상수, 규격, 인코더, 설정 스키마 | 도입 제외(`src/` 파이썬 코드가 영구 기준 정의) | `Fraction`/`Enum`/`dataclass`/`basedpyright strict` 정적 타입 보호 |
| 제품 코드 UI 문자열, 열, 상태, 사유, 용어 사전 | 도입 제외(`common.md` 6.1절만 코드 -> 문서 생성) | `docs/todo.md` 5절 다국어(i18n) 카탈로그 착수 시 `locales/*.json` 검토 |
| 계획 색인(`INDEX.md`) 편집 원본 JSON 생성 | 도입 제외(`scope.json` 분리 + `3-2` 구조 검사 유지) | 활성 계획 수가 소수여서 생성 파이프라인 대비 편집 마찰이 큼 |

- 명시적 재생성(`sync_terminology_tables.py --write`)과 읽기 전용 불일치 검사를 분리하고, 생성 결과와 JSON 원본은 Git에 함께 남긴다.

### 4.6 루트 문서 편입, 파일명 소문자화와 대소문자 정확 검사 (`3-3`)

| 대상 | 전환 전 | 전환 후 |
|---|---|---|
| 루트 일반 메타 문서(3종) | `docs/architecture.md`, `docs/review.md`, `docs/todo.md` | `docs/architecture.md`, `docs/review.md`, `docs/todo.md` |
| `docs/` 직속 문서(2종) | `docs/user_guide.md`, `docs/qa_checklist.md` | `docs/user_guide.md`, `docs/qa_checklist.md` |
| `docs/policy/`, `docs/terminology/` | `README.md` (유지) | `docs/policy/README.md`, `docs/terminology/README.md` |
| `docs/plans/` 공통 및 활성 계획 | `INDEX.md`, `REVIEW_LOG.md`, `TEMPLATE.md`, `*/plan.md`, `encode-history/eval_dependencies.md`, `encode-eta-accuracy/measurements.md` | `index.md`, `review_log.md`, `template.md`, `*/plan.md`, `encode-history/eval_dependencies.md`, `encode-eta-accuracy/measurements.md` |
| 고정 진입점과 유지 이름 | 루트 `README.md`, `AGENTS.md`, `CLAUDE.md`, `.agents/skills/*/SKILL.md`, `.claude/skills/*/SKILL.md`, `scripts/flaky_worker_rules.md`, `docs/plans/*/scope.json` | 현재 이름과 위치 유지 |

- **사전 확인과 역할 분담**: 착수 시 추적 중인 Markdown 파일의 옛 경로와 새 경로 충돌, 진행 중 작업 겹침을 확인하고 대량 이동/개명 범위를 사용자와 합의한다(`AGENTS.md` 7.1절). `docs/**`와 브리지 `forbiddenFiles`/`crlfFiles` 전환은 검토 담당이 직접 처리한다.
- **스킬 및 검사 파괴 방지**:
  - `test_agent_skills_references_exist`는 `docs/`를 검색 루트에 포함하지 않으므로, `.agents/skills/*/SKILL.md`(7개: `gui-design`, `perf`, `periodic-review`, `plan-close`, `plan-new`, `setting`, `sync`)에서 이동 대상 단독 백틱(`docs/todo.md`, `docs/review.md`, `docs/architecture.md`)을 저장소 기준 상대 경로(`docs/todo.md`, `docs/review.md`, `docs/architecture.md`, `docs/policy/readme.md`, `docs/terminology/readme.md`)로 함께 바꾼 뒤 `scripts/sync_skills.py --write`를 실행한다. `plan-close/SKILL.md`의 `PLAN.md` 보존 커밋 복원 안내도 `plan.md` 및 이전 판 공존으로 맞춘다.
- **상시 문서, 타 계획, 코드 주석, 도구 동기화 목록**:
  - 상시 문서 내부 경로: `AGENTS.md` 0.1절 문서 지도(11종) 및 본문 참조, `README.md` 링크/백틱, `docs/qa_checklist.md`(3줄 `docs/todo.md`), `docs/policy/reason-review.md`(74줄 `docs/todo.md`), `docs/policy/readme.md`, `docs/plans/review_log.md`(3줄 `docs/review.md`), `docs/terminology/readme.md`(5~7절).
  - 타 계획: `docs/plans/module-health-and-extensibility/scope.json`(`"REVIEW.md"` -> `"docs/review.md"`), `docs/plans/metadata-validation/scope.json`(루트 3종 제거), `docs/plans/encode-history/plan.md`, `docs/plans/encode-eta-accuracy/plan.md`, `docs/plans/module-health-and-extensibility/plan.md`, `docs/plans/index.md`, `docs/plans/template.md`, `docs/terminology/plan_policy.md`.
  - 코드/테스트 주석 및 문자열: `src/core/messages.py`(361줄), `src/core/evaluation/size_estimator.py`(19줄), `tests/core/test_messages.py`(86줄), `tests/tools/test_command_guard.py`(165줄).
  - 도구 및 메타 테스트: `scripts/meta_docs.json`(단일 경로 전환 지점), `docs/policy/contracts.json`, `scripts/check_meta_reminders.py`, `scripts/sync_terminology_tables.py`, `tests/tools/_doc_helpers.py`, `tests/tools/test_check_meta_reminders.py`, `tests/tools/test_metadata_sync.py`, `tests/tools/test_policy_sync.py`, `tests/tools/test_terminology_sync.py`, `tests/tools/test_plan_index_sync.py`, `tests/tools/test_architecture.py`.
- **Windows 대소문자 전환과 정확 일치 검사**:
  - 대소문자만 바뀌는 파일은 `git mv` 임시 이름을 거쳐 전환하고 `git ls-files`의 실제 철자/대소문자를 확인한다.
  - 공용 헬퍼 `exists_exact_case(base, rel_path)`(`os.listdir`/`Path.iterdir`로 세그먼트별 실제 파일명 대소문자 대조, `tests/tools/_doc_helpers.py`)를 도입해 로컬 링크, 정책 경로, 스킬 참조, `scope.json` 경로, `.py` 경로 검사에 모두 적용하고, 옛 대소문자 표기 실패 단위 테스트를 추가한다(Git 없는 스테이징 사본도 동일 동작).
- **저장소 밖 브리지 및 완료 계획 복원**:
  - 전환 전에 저장소 밖 브리지 `~/.cline-bridge/config.json`의 `forbiddenFiles`에 `docs/todo.md`를 먼저 추가해(`docs/todo.md` 병행 유지로 타 저장소 호환, 낡은 `POSTHOC_REVIEW.md` 점검) 새 TODO 경로 편집을 차단하고, `crlfFiles`(`docs/todo.md` -> `docs/todo.md`, 이미 마감 삭제된 `docs/plans/direct-encoding/plan.md` 정리)와 전역 안내도 함께 동기화한다.
  - 기존 완료 계획(`1b013e2`, `c9ad259`)과 전환 후 완료 계획 양쪽 모두 보존 커밋 트리 원문 복원이 통과하는지 확인한다.

---

## 5. 범위 밖과 리스크

- 정기 리뷰 담당 범위는 용어의 자연스러움과 문맥별 어휘, 아키텍처 책임 설명과 흐름, `docs/todo.md` 완료 및 보류 판단, 실측의 대표성과 재측정 필요성, 실제 장치와 앱에서의 실기 확인이다.
- 프로그램 정책 변경, 설정 기본값 조정, 제품 코드 상수/설정/UI 문자열의 런타임 JSON화, `INDEX.md`/용어 본문 전체의 JSON 생성은 범위 밖이다(4.5절).

| 리스크 | 영향 | 대응 |
|---|---|---|
| 실측 과거 값과 현행 값을 같은 숫자로 취급 | 의도한 이력까지 실패 | 3열(`현행 값과 역할`)과 현행 문장만 비교하고 과거 값이 남아도 통과하는 사례 검증 |
| 짧은 코드 참조, 클래스 멤버, 앵커 표기 차이 | 정상 참조 오탐 또는 누락 | 도메인 4문서 `- **기준 코드**:`로 한정하고 클래스 멤버 AST, GFM 앵커 예제 고정 |
| 승인 문맥어(`키프레임 교정`, `단축`, `탐색`)와 검색 별칭 오탐 | 정상 문구 수정 압력 | 렌더링된 노출 영역 중심으로 검사하고 승인 문맥과 검색 별칭 통과 사례 검증 |
| `pre-commit` 스테이징 사본과 `GIT_DIR` 상속 | 복원 검증 실패 또는 스테이징 오판 | `(_REPO_ROOT / ".git").exists()` 기반 분리, 격리 임시 저장소로 두 환경 검증 |
| `scripts/` 안의 코드에 구 완료 하위 폴더 문자열 직접 표기 | `test_done_plan_folder_absent_and_unreferenced` 자가 실패 | 보존 커밋 복원 로직을 `tests/tools/`에 두고 동적 `ls-tree` 접미사 매칭 사용 |
| Windows에서 예전 대소문자로도 `Path.exists()` 통과 | 대소문자 구분 환경에서 링크나 검색 실패 | `exists_exact_case`로 실제 엔트리 이름 대조 및 옛 대소문자 실패 사례 검증 |
| `3-3` 중 스킬 단독 백틱 및 타 계획 `scope.json` 누락 | `test_agent_skills_references_exist`, `test_index_applied_scope_paths_exist` 실패 | 4.6절 전수 목록을 같은 변경에서 일괄 전환하고 `sync_skills.py --write` 실행 |
| `tests/tools/` 분리 뒤 `pre-commit` 게이트 누락 | 새 정책/용어/계획 색인 검사가 커밋 전 실행되지 않음 | 분리된 순수 파이썬 동기화 테스트 모듈을 `scripts/hooks/pre-commit`과 `test_shared_pre_commit_hook_enforces_gates`에 모두 등록 |
| `scripts/check_meta_reminders.py` 비대화 | 900줄 선제 검토선 초과 및 유지보수 저하 | 공용 JSON 로더/색인 파서를 응집 분리하고 `verify_module_size.py` 기준 준수 |
| 저장소 밖 브리지에 옛 문서 경로만 남음 | `docs/todo.md` 워커 편집 차단 누락 및 `crlfFiles` 불일치 | 전환 직전 `forbiddenFiles`/`crlfFiles`에 `docs/todo.md` 선반영 및 낡은 항목 정리, 전역 안내 동기화 |

---

## 6. 단계

### 6.1 단계표

| 단계 | 내용 | 주체 | 상태 | 선행 | 근거 | 모델 |
|---|---|---|---|---|---|---|
| `0-1` | `common.md` 열 명세/`PASS_MANUAL_EXCLUDE` 누락 행과 `encode.md` 설명 줄 폐기어 정정 | 검토 | `완료` | - | 3절, 4.1절 | Sonnet |
| `1-1` | `docs/policy/contracts.json` 신설, `test_policy_sync.py` 상수 3열 셀/1:1 계약 표 대조, `check_meta_reminders` 정책 알림 연동 | 워커 | `완료` | `0-1` | 0절, 4.2절 1항, 4.5절 | Sonnet |
| `1-2` | `test_policy_sync.py` + `_doc_helpers.py` 도메인 정책 기준 코드 파일/심볼(클래스 멤버 포함), `#` 앵커, `reason-review` 양방향 대조 | 워커 | `완료` | `1-1` | 0절, 4.2절 2항 | Sonnet |
| `2-1` | `test_terminology_sync.py` 용어 색인 양방향, 4열 `common.md` 생성 CLI(`sync_terminology_tables.py`) 및 계약 용어 표(17종)/식별자 대조 | 워커 + 검토(`common.md`) | `완료` | `0-1` | 0절, 4.3절 1항, 4.5절 | Sonnet |
| `2-2` | `docs/terminology/retired_terms.json` 신설, F1 4탭/비-도움말 UI 폐기어 회귀, 검색 별칭/승인 문맥 통과 검사, 용어집 `README.md` 안내 갱신 | 워커 + 검토(`docs/terminology/README.md`) | `완료` | `2-1` | 0절, 4.3절 2항, 4.5절 | Sonnet |
| `3-1` | `scripts/meta_docs.json`/`hygiene_rules.json`, 문서 지도/비-`.py` 경로/`.gitignore`/IDE/`USER_GUIDE`/`ARCHITECTURE`/`REVIEW`/스킬/`CLAUDE`/훅/`pre-commit` 연동/`REVIEW_LOG`/전역 금지 문자 검사 | 워커 | `완료` | `1-2`, `2-2` | 0절, 4.4절 1항, 4.5절 | Sonnet |
| `3-2` | `test_plan_index_sync.py` `INDEX` 상태/중복/선행/단계표 동적 파싱, `STAGE_DIR` 분리 및 보존 커밋 3세대 복원 검사, `pre-commit` 등록 | 워커 | `완료` | `3-1` | 0절, 4.4절 2항 | Sonnet |
| `3-3` | `meta_docs.json` 기반 루트 문서 편입, 문서 소문자화, `exists_exact_case`, 상시 문서/스킬/타 계획/주석/브리지(`forbiddenFiles`, `crlfFiles`) 전환 | 검토(+코드/테스트 분리 가능) | `완료` | `3-1`, `3-2` 병합 | 4.6절, 7절 | Sonnet |
| `4-1` | 통합 검증으로 검사 범위, `module-health-and-extensibility` 및 정기 리뷰 경계 확인 | 검토 | `완료` | `1-1`~`3-3` 병합 | 5절, 7절 | Sonnet |

이 계획은 `module-health-and-extensibility`의 필수 선행이 아니며, 기존 계획 간 선행 관계를 바꾸지 않는다.

### 6.2 다음 순서

1. `0-1`에서 남은 용어 문서 불일치 3건을 정정하고 기준선을 고정한다.
2. `1-1`->`1-2`(정책 축)와 `2-1`->`2-2`(용어 축)는 도메인별 테스트 파일이 분리되어 있어 비중복 병렬 진행이 가능하다.
3. `3-1`과 `3-2`에서 `meta_docs.json`, `hygiene_rules.json`, 분리된 테스트 모듈의 `pre-commit` 연동, 계획 색인/보존 커밋 검사를 마무리하고 기존 경로에서 전체 검사 통과를 확인한다.
4. 같은 경로를 쓰는 진행 중 작업과 브리지 `forbiddenFiles`/`crlfFiles` 선반영을 확인한 뒤 `3-3`을 별도 변경으로 진행한다.
5. `4-1` 통합 검증에서 양방향 누락, 대소문자 불일치, 승인 문맥, Git 없는 스테이징 사본 사례를 확인하고 정기 통합 리뷰 뒤 `plan-close`로 마감한다.

---

## 7. 수용 기준

1. `common.md` 6.1절 `출력 해상도` 행이 `COLUMN_LABELS`와 같고, 7.2절 표에 `PASS_MANUAL_EXCLUDE`(`보존` / `인코딩 제외`) 행이 추가되어 17종이 되며, `encode.md` 7줄에서 `프레임레이트`가 `FPS`로 정정된다.
2. `docs/policy/contracts.json`에 값 복제 없이 문서-코드 연결이 선언되고, 정책 현행 값이나 1:1 계약 표(`codec_groups`, `RESOLUTION_TIERS`, `exception_rules`, `encoder_specs`, `decide`)를 코드와 어긋나게 바꾸면 `test_policy_sync.py`가 실패하며 과거 실측 근거 수치에는 반응하지 않는다. 존재하지 않는 기준 코드 파일, 심볼(클래스 멤버 포함), `#` 앵커 및 `reason-review.md` 행 불일치는 각각 실패한다.
3. 용어 색인 누락, `COLUMN_LABELS`/`COL_DEFS`/`DEFAULT_COL_ORDER`/`DEFAULT_HIDDEN_COLS` 불일치, 4열 생성 구간 수동 편집은 읽기 전용 검사(`test_terminology_sync.py`)에서 실패하고 `sync_terminology_tables.py --write`가 줄바꿈을 보존하며 멱등 재생성한다. `docs/terminology/retired_terms.json`이 5곳의 중복 금지어/금지 문자 목록을 통합하고, `QualityZone`/`SmartAction`(17종)/`EncodeState`/`encode_reasons`/8절 식별자 불일치 및 대상 화면/UI 폐기어 재유입은 실패하며 승인 문맥과 검색 전용 별칭은 통과한다.
4. `scripts/meta_docs.json`과 `scripts/hygiene_rules.json`이 메타 문서 경로/크기 기준/문서 지도 및 위생/훅 금지 경로의 단일 기준 정의로 동작한다. `AGENTS.md` 0.1절 문서 지도, 상시 문서의 비-`.py` 저장소 경로, `.gitignore` `git check-ignore`, `pyproject.toml`/`.vscode/settings.json` 공통 규칙과 Python 버전 3자 일치, `USER_GUIDE.md` 설정 수/프리셋, `docs/architecture.md` 3절 표 짧은 `.py`(140종)/SQLite 18테이블/단축키 수/6절 스킬 목록, `docs/review.md`/스킬 링크, `CLAUDE.md`/`.claude/settings.json`/`command_guard.py`, `PYRIGHT_THREADS`, `pre-commit` 분리 모듈 전체 호출, `REVIEW_LOG.md` 16건 상한 및 조상 단조성, 전역 비ASCII 금지 문자 위반에 대응하는 실패 사례가 있다.
5. 잘못된 활성/단계표 상태(동적 열 위치 및 무백틱 상태 지원), 중복 행, `deciding` 시 `결정 대기` 누락, 순환/미완료 선행 모순, 원문 복원이 불가능한 보존 커밋을 `test_plan_index_sync.py`가 검출한다. `.git` 없는 스테이징 사본에서는 구조 검사만 유지한다.
6. 편입 문서와 소문자 파일이 대소문자까지 정확히 기록되고 고정 진입점이 해석된다. `AGENTS.md` 0.1절 문서 지도, 상대 링크, 스킬 원본과 사본, 타 계획 `scope.json`과 주석 참조, 문서 크기 기준과 리뷰 기록이 새 경로에서 일치하고 `exists_exact_case`가 옛 대소문자를 실패시킨다. 브리지 `forbiddenFiles`/`crlfFiles`가 `docs/todo.md`를 반영하고, 3세대 완료 계획 원문 모두 보존 커밋에서 복원된다.
7. 구현 단계별 타깃 테스트, 병합 뒤 `check.ps1` 통합 검증(모듈 크기 상한 포함), 정기 통합 리뷰를 완료한다. 검증은 임시 자료로 격리하고 정책 값과 앱 동작은 유지한다.

---

## 8. 진행 기록

- `2026-12-15` `0-1` 완료: `docs/terminology/common.md` 6.1절 `출력 해상도` 행 및 7.2절 `PASS_MANUAL_EXCLUDE` 행 추가, `docs/terminology/encode.md` 7줄 `프레임레이트` -> `FPS` 정정.
- `2026-12-15` `1-1` 완료(`4cb6669`): `docs/policy/contracts.json` 신설, `tests/tools/_doc_helpers.py` 및 `tests/tools/test_policy_sync.py` 추가, `scripts/check_meta_reminders.py` 정책 알림 연동, `scripts/hooks/pre-commit` 게이트 등록.
- `2026-12-15` `1-2` 완료(`7b97790`): 도메인 4문서 `- **기준 코드**:` AST/클래스 멤버 검사, 로컬 `#` 앵커(GFM), `reason-review.md` 양방향 대조(실측 37행 vs 37행 1:1 일치) 추가, `tests/tools/test_doc_helpers.py` 및 `pre-commit` 게이트 등록.
- `2026-12-15` `2-1` 완료(`93d9f10`): `scripts/sync_terminology_tables.py` 신설 및 `common.md` 6.1절 4열 생성 표 전환, `tests/tools/test_terminology_sync.py` 추가(용어 색인, 17종, `EncodeState`, `encode_reasons`, `README.md` 5/8절 대조), `pre-commit` 게이트 등록.
- `2026-12-15` `2-2` 완료(`4dcd152`): `docs/terminology/retired_terms.json` 공용 레지스트리 신설 및 5곳 테스트 통합, F1 4탭/검색 별칭/비-도움말 UI/용어집 본문 폐기어 회귀 검사 추가, `docs/terminology/README.md` 5~7절 안내 갱신.
- `2026-12-15` `3-1` 완료(`639cfb7`): `scripts/meta_docs.json`, `scripts/hygiene_rules.json` 신설 및 소비자 통합, `tests/tools/_meta_manifest.py`/`test_meta_manifest.py` 추가(문서 지도, `.gitignore`, IDE, `USER_GUIDE`/`ARCHITECTURE`/`REVIEW`/`CLAUDE`/훅/`REVIEW_LOG`/전역 금지 문자 검사), `pre-commit` 게이트 등록. `scope.json` 및 `docs/architecture.md` 동기화.
- `2026-12-16` `3-2` 완료(`0651f75`): `tests/tools/test_plan_index_sync.py` 신설(`INDEX.md` 활성/완료 표, 선행/순환/동적 단계표, `(_REPO_ROOT / ".git").exists()` 기반 스테이징 사본 분리 및 보존 커밋 3세대 복원 검사), `pre-commit` 등록. `TEMPLATE.md` 단계 상태 값(`완료`) 및 `docs/architecture.md` 동기화.
- `2026-12-16` `3-3` 완료(`9af1b46` + 전환 커밋): `exists_exact_case` 대소문자 정확 검사 도입, 루트 3종 `docs/` 편입 및 12종 소문자화(`docs/policy/README.md`, `docs/terminology/README.md`는 대문자 유지 확정), 상시 문서/스킬/타 계획 `scope.json`/주석/도구/`meta_docs.json`/브리지 `config.json` 일괄 전환.
- `2026-12-16` `4-1` 및 정기 통합 리뷰 완료(`f2ee2da` + 직접 수정): `Sol medium` 정기 리뷰 지적(중간 5건 및 `scope.json` 소속, `deciding` 빈 줄, `sample_tuner.py` 조사)을 직접 수정하고 `docs/plans/review_log.md` 갱신.

---

## 부록. 개정 이력

| 판 | 날짜 | 변경 내용 |
|---|---|---|
| 1판 | 2026-12-15 | 기준 커밋 `add472b`에서 확인한 문서 불일치와 검사 보강 범위를 등록 |
| 2판 | 2026-12-15 | 코드 기준 열 명세 생성과 용어 및 계획 색인 JSON의 재검토 조건을 추가 |
| 3판 | 2026-12-15 | 문서 편입과 파일명 소문자화 단계, 고정 진입점 예외, 기존 완료 계획 복원 및 경로 전환 검증을 추가 |
| 4판 | 2026-12-15 | 기준 커밋 `5a5a685` 반영, 기해소 항목 정리, 단계별 경계/파싱 구체화, 전역 금지 문자/정책 표/아키텍처/리뷰 로그 및 `3-3` 연동 범위 보강 |
| 5판 | 2026-12-15 | 공용 JSON 기준 정의 4종(`contracts.json`, `retired_terms.json`, `meta_docs.json`, `hygiene_rules.json`) 도입과 과설계 제외 경계 반영 |
| 6판 | 2026-12-15 | 실측 기준 정합성 교정(`PASS_MANUAL_EXCLUDE` 17종, 4열 생성 표, 3절 표 140종/SQLite 18상수, `REVIEW_LOG` 조상 단조성, `ready` 후속 결정 및 무백틱 단계표, 브리지 `crlfFiles`, JSON 역할 경계) 및 `tests/tools/` 분리+`pre-commit` 연동, `AGENTS.md` 문서 지도, 비-`.py` 경로, `.gitignore`, IDE/Python 버전 3자 일치 보강 |

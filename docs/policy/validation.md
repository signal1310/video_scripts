# 검증 및 메타 동기화 정책

개발 검증 도구, 메타 문서/정책/용어 동기화, 계획 색인 검증, 저장소 위생 및 커밋 훅의 현행 동작 정책과 구조 경계를 다룬다.

- 이 문서는 개발 검증 도구의 동작 규칙과 JSON 경계를 정의하며, 최상위 작업/검토 규칙은 [AGENTS.md](../../AGENTS.md)와 [검토 규칙](../review.md), 도구 목록은 [아키텍처 6절](../architecture.md#6-자동-검증과-개발-도구), 용어 표준은 [용어 컨벤션](../terminology/README.md)에 둔다.
- 상세 옵션과 실행 인자는 각 스크립트 독스트링이 단일 기준이며, 이 문서는 도메인 정책 문서 중 선정 이유 미확인 상수 목록([선정 이유 확인 목록](reason-review.md)) 대상에는 포함하지 않는다.

## 공용 레지스트리와 제외 경계

공용으로 참조되는 기계 판독 JSON 레지스트리는 아래 네 가지이며, 계획별 적용 범위(`docs/plans/*/scope.json`)와 도구별 예외 파일([module_size_exceptions.json](../../scripts/module_size_exceptions.json), [test_coverage_exceptions.json](../../scripts/test_coverage_exceptions.json))은 별도 역할로 분리한다. 각각의 역할 밖으로 상수 값이나 서술 본문을 복제하지 않는다.

| 파일 | 기준 역할 | 공용 소비자 | 제외 경계 |
|---|---|---|---|
| [contracts.json](contracts.json) | 정책 절/행/값 열과 코드 심볼 연결 선언 | `tests/tools/test_policy_sync.py`, `scripts/check_meta_reminders.py` | 상수/규격/계수 값 복제 금지(`src/`와 `scripts/policy_bdrate.py`가 기준) |
| [retired_terms.json](../terminology/retired_terms.json) | 폐기어, 금지 비ASCII 문자, 5개 적용 범위, `phrase`/`line` 승인 문맥 | `tests/tools/_retired_terms.py` (문서/도움말/UI 검사 공용) | 용어 사전 서술 본문의 JSON 생성 제외 |
| [meta_docs.json](../../scripts/meta_docs.json) | 상시 메타 문서 경로, 역할 태그, 크기 예산, `non_ascii_baseline` | `tests/tools/_meta_manifest.py`, `scripts/check_meta_reminders.py` | 문서 본문 서술은 Markdown 유지 |
| [hygiene_rules.json](../../scripts/hygiene_rules.json) | 금지 정확 이름, 디렉터리 요소, 접두/접미/부분 문자열(`.sqlite3`), `.gitignore` 표본 | `scripts/verify_hygiene.py`, `scripts/hooks/command_guard.py`, `tests/tools/test_meta_manifest.py` | `.gitignore` 파일 자동 생성 제외(Git 고유 문법 유지) |

- **기각된 대안(과설계 제외)**:
  - **제품 코드 상수/규격/인코더/설정 스키마의 런타임 JSON화**: `src/` 파이썬 코드가 영구 기준 정의이며 `Fraction`, `Enum`, `dataclass`, `basedpyright` `strict` 타입 보호를 유지하기 위해 제외했다.
  - **UI 문자열, 열, 상태, 사유, 용어집 전체의 JSON 생성**: 서술 편집성 저하를 막기 위해 제외하고 [common.md](../terminology/common.md) 표 열 명세 구간만 코드 기준 생성을 적용한다. 다국어 카탈로그는 [TODO 5절](../todo.md) 범위에서 별도 검토한다.
  - **계획 색인(`docs/plans/index.md`) 편집 원본 JSON 생성**: 활성 계획 수가 소수여서 생성 파이프라인 대비 편집 마찰이 크므로 제외하고 `scope.json` 분리와 구조 검사를 쓴다.
  - **문장 의미/완료 여부 자동 판정과 암묵적 자동 편집**: 책임 설명 문장과 계획 완료 여부 자동 판정은 정확도가 낮아 신뢰를 떨어뜨리므로 하지 않고 정기 통합 리뷰([docs/todo.md](../todo.md) 8절)에 맡긴다. `pre-commit`은 검증만 수행하고, `check.ps1`은 Ruff 안전 자동 수정 외에는 파일을 편집하지 않고 메타문서를 암묵적으로 덮어쓰지 않으며, 생성/축소는 명시적 `--write` 명령으로만 실행한다.
  - **기준 코드**: `docs/policy/contracts.json`, `docs/terminology/retired_terms.json`, `scripts/meta_docs.json`, `scripts/hygiene_rules.json`

## 정책, 용어, 메타 문서 동기화

### 정책 문서와 코드 계약 대조

- **대상과 비대상**: 도메인 4개 문서([evaluation.md](evaluation.md), [analysis.md](analysis.md), [encoding.md](encoding.md), [app-data-and-ux.md](app-data-and-ux.md))의 `- **기준 코드**:` 줄과 `reason-review.md` 양방향 매칭을 검사한다. 로컬 `#` 앵커 검사는 `docs/policy/*.md` 전체에 적용하며, [calibration.md](calibration.md)는 상수 실측 근거와 BD-Rate 판정 표 계약으로 대조한다. 이 문서([validation.md](validation.md))와 [README.md](README.md)는 링크/경로/색인/앵커 검사만 적용한다.
- **계약 검사 정밀도**:
  - 표 계약은 값 열(예: 3열 `현행 값과 역할`)과 계약 열만 읽고 4열 과거 실측 표본/날짜와 기각 대안 수치는 제외한다.
  - 순서 있는 값과 매핑 키별 값 대응, 코덱 집합 양방향 일치, 활성 인코더 인자 순서 토큰, 지정 문장 퍼센트, `decide` 분기별 비교 연산자와 피연산자 AST까지 검증한다.
  - `- **기준 코드**:`는 파일 실존과 모듈 최상위 정의 및 최상위 클래스 직계 멤버 AST를 확인한다. 로컬 `#` 앵커는 GFM 규칙(코드 펜스 제외, 구두점 제거, 중복 접미사)으로 대조한다.
  - [README.md](README.md) 링크 목록과 `docs/policy/*.md` 파일 집합, `reason-review.md` 4개 절과 도메인 문서 `선정 이유 미확인 항목` 표 행 이름은 양방향 일치해야 한다.
- **기준 코드**: `tests/tools/test_policy_sync.py` (`TestPolicyContractsStructure`, `TestPolicyConstantTables`), `tests/tools/_doc_helpers.py` (`reference_code_problems`, `policy_anchor_problems`), `tests/tools/test_metadata_sync.py`, `docs/policy/contracts.json`

### 용어 표 생성과 폐기어 검사

- **용어 색인과 코드 기준 표 생성**: `docs/terminology/README.md`의 `도메인 문서 색인` 표 링크와 `docs/terminology/*.md` 파일 집합은 양방향 일치해야 한다. `common.md`의 `표 열 명세`는 `DEFAULT_COL_ORDER` -> `COL_INDEX_TO_ID` -> `COLUMN_LABELS`/`COL_DEFS`/`DEFAULT_HIDDEN_COLS` 순으로 대조해 열 ID 누락/중복 0건을 확인한 뒤 4열 표를 생성한다.
- **생성 실행과 보존**: `scripts/sync_terminology_tables.py --write`는 `<!-- BEGIN GENERATED: table-columns -->`와 종료 마커 사이만 교체하고 기존 줄바꿈(`LF`/`CRLF`)과 최소 공백 표 서식을 보존한다. `tests/tools/test_terminology_sync.py`는 메모리 렌더링 결과와 체크인 본문, `QualityZone`, `_SMART_ACTION_META`, `EncodeState`, `encode_reasons` 계약을 읽기 전용으로 대조한다.
- **폐기어와 승인 문맥**: `tests/tools/_retired_terms.py`가 `retired_terms.json`을 읽어 사용자 문서, 운영 문서, F1 도움말 4개 탭 HTML, 비-도움말 GUI 문자열, 용어집 본문을 검사한다. HTML 문자 참조를 풀어 평문으로 만든 뒤 검색 별칭과 등록된 `phrase`/`line` 승인 문맥만 허용한다.
- **기준 코드**: `scripts/sync_terminology_tables.py` (`render_column_table`), `tests/tools/test_terminology_sync.py`, `tests/tools/_retired_terms.py` (`load_retired_terms`), `tests/gui/help/test_help_retired_terms.py`, `docs/terminology/retired_terms.json`

### 대소문자 정확 경로 검사와 메타 매니페스트

- **대소문자 정확 경로 검사**: Windows의 대소문자 무감각 파일시스템에서 경로 오기를 막기 위해 `_doc_helpers.py`의 `exists_exact_case`로 모든 경로 세그먼트의 실제 엔트리 이름을 대조한다. 정책/상시 문서 링크, 백틱 저장소 경로, 점 경로, 스킬 참조, 계획 `scope.json` 글롭 모두 같은 함수를 사용한다.
- **스킬 사본 동기화**: `scripts/sync_skills.py`와 `test_metadata_sync.py`가 `.agents/skills` 원본과 `.claude/skills` 사본의 파일 집합 및 줄바꿈 정규화 본문을 읽기 전용으로 비교한다. `--write` 실행 시 사본 트리 전체를 재생성한다.
- **메타 매니페스트와 IDE/문서 일관성**: `scripts/meta_docs.json`이 [AGENTS.md](../../AGENTS.md) 0.1절 문서 지도와 양방향 일치해야 하며, `docs/architecture.md`의 3절 대표 진입점/SQLite 테이블 상수/단축키 수/6절 스킬 목록, `docs/user_guide.md` 설정/단축키, `pyproject.toml`과 `.vscode/settings.json` 공통 규칙/Python 버전, 스캔 대상(`.md`와 `src/**/*.py`, 무시 폴더 제외) 내 금지 비ASCII 문자(`non_ascii_baseline` 기준선 이하)를 검사한다.
- **기준 코드**: `tests/tools/test_meta_manifest.py`, `tests/tools/_meta_manifest.py` (`load_meta_docs`, `non_ascii_problems`), `tests/tools/test_metadata_sync.py`, `tests/tools/_doc_helpers.py` (`exists_exact_case`), `scripts/sync_skills.py` (`find_differences`)

## 계획 색인과 보존 커밋 검사

- **색인 구조와 선행 규칙**: `scripts/check_meta_reminders.py`의 `parse_plan_scopes`가 `docs/plans/index.md`의 `처리 순서` 표와 활성 `scope.json`을 읽고, `test_metadata_sync.py`가 머리말 `상태` 일치와 `scope.json` 글롭 실존을 검증하며, `tests/tools/test_plan_index_sync.py`가 `완료` 표, 활성/완료 중복 금지, `hold` 대기 사유 필수, 미완료 선행 계획 시 `ready`/`running` 금지, 순환 참조 금지, `단계표` 상태 열 일치를 검사한다.
- **환경 분리와 보존 커밋 복원**: `test_plan_index_sync.py`는 `(_REPO_ROOT / ".git").exists()`로 Git 이력 환경과 `.git` 없는 스테이징 사본을 분리하고, 보존 복원용 `git` 호출에서 `GIT_*` 환경변수를 지우고 `safe.directory`를 지정한다. 이력 환경에서는 `보존 기준 커밋`에서 `git ls-tree -r --name-only`로 계획 원문(`plan.md` 및 `c9ad259` 이후 `scope.json`) 복원을 확인하며, `.git` 없는 스테이징 사본에서도 선행/활성 계획 본문과 해시 형식 검사는 유지한다.
- **기준 코드**: `tests/tools/test_plan_index_sync.py`, `tests/tools/test_metadata_sync.py` (`_index_plan_scopes`), `scripts/check_meta_reminders.py` (`parse_plan_scopes`)

## 위생, 커밋 훅과 명령 가드

- **저장소 위생 검사**: `scripts/verify_hygiene.py`는 작업 트리 모드에서 `git ls-files -z`와 `--others --exclude-standard`를 합치고, `--staged` 모드에서 `git diff --cached --name-only -z --diff-filter=ACMRT` 목록을 수집한다. `hygiene_rules.json`의 금지 정확 이름, 디렉터리 요소, 접두어, 접미어, 부분 문자열(`.sqlite3`)로 차단하며, 스캔 대상 텍스트 확장자의 본문에서 홈 절대 경로, 임의 드라이브 경로(테스트 폴더 제외), UNC 경로, 사설 IPv4, `ThreadPoolExecutor`/`ProcessPoolExecutor`의 `max_workers` 정수 하드코딩을 탐지한다. 줄에 `hygiene: ignore`가 있으면 해당 줄의 **본문 검사 전체**를 생략하지만 금지 경로 판정은 별도로 적용한다.
- **스테이징 스냅샷 `pre-commit` 훅**: `scripts/hooks/pre-commit`은 로컬 또는 공용 저장소 `.venv`를 탐색한 뒤, 먼저 `scripts/check_verified.py --staged`(`git write-tree`와 실행 환경 해시가 `verified/`와 같으면 즉시 종료 `0`)로 캐시 재사용 여부를 확인한다. 미적중 시 `scripts/verify_hygiene.py`, `scripts/hygiene_rules.json`, 스테이징 `ACMRT` 경로만 먼저 내보내 `verify_hygiene.py --staged --content-root "$STAGE_DIR"`를 최우선 실행한다. 위생 통과 뒤 `--staged-plan`으로 삭제와 이름 변경 양쪽(`--no-renames`)을 포함한 커밋 경로/상태를 분류(`classify_staged_paths`, `classify_staged_changes`: `.py`/`.pyi`/`pyproject.toml`은 정적 검사, `.md`/설정/메타/`tests/_repo_root.py`/`requirements*.txt`/`docs/`/`.agents/`/`.claude/`/`src/`/`scripts/`/`tests/tools/` 또는 삭제(`D`)는 동기화 테스트)해 둘 다 해당 없으면 전체 인덱스 내보내기를 생략하고 종료한다. 하나라도 해당하면 `git checkout-index -f -a`로 전체 인덱스 사본을 만들어 해당 검사만(Ruff `--no-cache`/BasedPyright `--threads 4`, 순수 파이썬 동기화 테스트 6종 `test_metadata_sync`, `test_meta_manifest`, `test_policy_sync`, `test_terminology_sync`, `test_plan_index_sync`, `test_doc_helpers`) 실행한다. 규칙과 본문 모두 스냅샷에서 읽어 작업 트리나 부분 스테이징 혼입을 차단한다.
- **명령 가드와 규칙 공유**: `scripts/hooks/command_guard.py`는 중첩 셸(`cmd /c`, `pwsh -c`, `bash -c` 등)까지 풀어 훅 우회(`--no-verify`, `core.hooksPath`, `SKIP`), 강제 푸시, 비대상 스테이징(`git add .`/`-A`), `hygiene_rules.json` 금지 파일 직접 스테이징, 강제 워크트리 삭제, 입력 대기 Git, 새 창 실행, `cmd set` 공백 함정, 별도 Ruff `--fix`, 링크 폴더 재귀 삭제, 프로세스 종료 제한(`node.exe` 등)을 차단한다. 대화형 페이저는 `pre-bash`에서 읽기 전용이면 `updatedInput`으로 자동 대체하고, 그 밖과 `pre-agy`/Cline에서는 대체 명령 안내와 함께 차단한다. `command_guard.py`는 `sys.path` 없이 상대 경로로 JSON을 직접 읽는다.
- **기준 코드**: `scripts/verify_hygiene.py` (`collect_target_paths`, `run_hygiene_check`), `scripts/check_verified.py` (`check_staged_verified`, `staged_tree_hash`, `classify_staged_paths`, `classify_staged_changes`, `staged_changed_statuses`), `scripts/hooks/pre-commit`, `scripts/hooks/command_guard.py` (`check_cline_payload`), `scripts/hygiene_rules.json`, `tests/tools/test_hygiene.py`

## 통합 검증, 간헐 실패, 구조 검사, 알림과 수동 도구

- **통합 검증(`check.ps1`)과 `verified/` 재사용**: `scripts/check_runner.py`는 Ruff 안전 자동 수정을 먼저 적용한 뒤 지문을 조회한다. 지문은 임시 Git 인덱스(`working_tree_hash`, 추적 파일 + 무시되지 않은 새 파일)와 Python 버전/`site-packages` `.dist-info` 목록 해시로 구성되며, FFmpeg 버전, 환경 변수(`POLICY_REAL_FFMPEG_TESTS` 등), 재시도 옵션 변경은 지문에 포함하지 않는다. `-Force`가 없고 이전 `verified/` 기록(비객체 JSON 무시)과 일치하면 정적 검사/테스트/커버리지를 생략하고 즉시 통과한다. 미적중 시 Ruff 린트와 `verify_hygiene.py`를 선행 게이트로 먼저 병렬 실행하고(실패하면 BasedPyright, 샤드, 커버리지를 시작하지 않음), 게이트를 통과하면 BasedPyright `strict`와 병렬 `unittest` 샤드를 실행한다. `--fail-fast`(`check.ps1 -FailFast`)는 첫 실패 뒤 실행 중인 형제 명령(Ruff, 위생 검사, BasedPyright, 샤드)의 프로세스 트리를 모두 종료하고 자동 재시도를 생략하며, 취소된 결과는 실패, 간헐 실패 장부, 소요 시간 기록에서 제외하고 `verified/`를 저장하지 않는다. 모두 통과하면 `coverage combine`과 `verify_test_coverage.py`를 순차 실행한다. 원래 검사 결과 또는 간헐 실패 재실행 통과 결과에 `skipped=`가 없고, 저장 직전 재계산한 지문도 시작 지문과 같을 때만 `verified/` 기록을 임시 파일을 거쳐 원자적으로 저장한다(스킵 또는 검증 중 변경으로 생략되면 안내 출력). `scripts/check.ps1`은 러너 성공 때만 `check_meta_reminders.py`를 호출하며 알림 결과는 종료 코드에 영향을 주지 않는다.
- **샤드 배분과 흐름 테스트 경량 대역**: `scripts/check_shards.py`는 직전 실행이 남긴 모듈별 실측 시간(`timings.json`)으로 샤드를 나눈다. 샤드 수는 논리 코어 수를 `SHARD_CORE_DIVISOR`로 나눈 값(최소 1)이다. 한 모듈의 시간이 균형 목표(전체 시간 / 샤드 수)에 `SHARD_SPLIT_TARGET_SHARE`를 곱한 값과 `SHARD_SPLIT_MIN_SEC` 중 큰 쪽을 넘으면 클래스, 메서드 단위로 재귀 분할한다. 같은 파일 조상이 `test*` 메서드를 정의하거나 클래스 수준 픽스처(`setUpClass`/`tearDownClass`)를 가진 클래스는 물려받은 테스트와 픽스처 준비 비용을 지키려고 클래스 전체를 한 단위로 둔다. 테스트 메서드가 없는 보조 기반 클래스만 상속한 클래스는 분할 대상이다. 화질 분석 흐름 테스트(실행기, 서비스)는 `tests/_frame_analysis_fakes.py`의 캐시된 가짜 평면과 경량 스캔 결과를 주입하고, 픽셀 스캔 자체를 검증하는 단위 테스트는 실제 스캔 경로를 유지한다.
- **워커 빠른 검사와 재확인 모드**: `check.ps1 -Quick`(`--quick`)은 워커 완료 때 쓰는 빠른 검사다. 파이썬 변경이면 Ruff, 변경한 `.py` 파일의 BasedPyright, 위생 검사, `scripts/check_targets.py`가 고른 타깃 `unittest -b` 모듈을 실행하고, 문서만 바뀌었으면 위생 검사, Ruff, `scripts/check_docs_only.py`의 문서 읽기 테스트만 실행한다. 타깃 테스트는 직전 전체 검사의 시간 기록(`timings.json`)이 있으면 모듈별 예상 합계가 150초(`QUICK_SHARD_TARGET_SEC`)를 넘을 때 `check_shards.plan_shards`로 여러 샤드를 나눠 병렬 실행하고, 각 샤드는 기존 300초 제한을 따로 받는다(단일 샤드가 되면 기존처럼 한 프로세스로 묶는다). 기록이 없으면 코어 수 기준 샤드 수로 나누되 한 모듈은 그대로 둔다. 빠른 검사와 `-RerunFailed`(직전 `last.log`의 실패 대상만 재실행)는 `verified/` 기록, 간헐 실패 장부, 실패 로그를 남기지 않는다. 빠른 검사는 실제 FFmpeg 테스트(`POLICY_REAL_FFMPEG_TESTS`)를 끈 상태로 실행하며, 변경 경로를 얻지 못하면 검사 없이 종료 코드 1로 끝난다. 재실행 모드는 끝 표식이 없는 잘린 로그와 선택할 수 없는 실패 구역을 종료 코드 1로 거부한다. 단계 완료와 공용 코어 계약 변경의 전체 검증은 `main`에서 `check.ps1`을 실행한다.
- **간헐 실패 장부, 재실행과 백로그 정리**: 정적 검사가 모두 통과하고 `--no-retry`가 꺼졌을 때만 실패 샤드를 1회 재실행한다. 샤드 요약 수와 실행 가능한 `FAIL:`/`ERROR:` 테스트 ID가 1:1 일치하면 테스트 ID로 재실행해 `auto-retry` 확정을 남기며, 픽스처/로더 실패, 출력 잘림, 타임아웃 시에는 샤드 모듈 전체로 재실행하고 `auto-retry` 확정은 남기지 않는다. Git 공용 디렉터리의 추가 기록형 `flaky-ledger.jsonl`(`flaky_ledger.py`)은 `(시각, 테스트)` 중복 방지 키로 `fail`을 적재하고, 같은 트리 전체 통과 시 해당 트리 기존 `fail`을 `confirmed`로 확정한다(트리 미상 과거 실패는 확정 제외). `resolved` 이후 다시 `fail`/`confirmed`가 오면 자동으로 다시 열린다. `scripts/flaky_backlog.py`는 열린 확정만 그룹당 브리프 파일(`brief`)로 내보내고(25건당 워커 산정, 브리지 직접 호출 없음) `resolve --note`로 종결 사건을 추가하며, `scripts/flaky_repeat.py`는 인자 순서대로 한 프로세스에서 반복 실행하고 타임아웃을 실패로 집계하며 자신이 띄운 부하 프로세스만 정리한다.
- **계층, 모듈 크기와 함수 실행 커버리지**: `tests/tools/test_architecture.py`는 `gui -> service -> core` 3계층 단방향, `core`/`service` PyQt6 격리, 1단계 패키지 깊이, `docs/architecture.md` 패키지 목록 일치를 검사한다(`src/` 직속 `__init__.py` 무재수출은 `AGENTS.md` 1절 규칙). `scripts/verify_module_size.py`는 `src/`와 `scripts/` `.py` 파일을 검사해 소프트 500줄 경고, 하드 1000줄 상한, `frozen` 상한 초과 실패, `exempt` 기록 대비 20% 초과 경고를 내고, `src/` 안에서 0호출자 모듈은 줄 수 무관하게, 1호출자 모듈은 80줄 미만일 때(타 계층 호출자, 진입점, `__init__.py`, `exempt` 제외) 파편 후보로 본다(`--write`는 `frozen` 하향/삭제만 허용). Ruff `C901` 상한은 `pyproject.toml`의 `max-complexity = 15`이며, 핫패스나 스캐너, 타 계획 소유 등 분해가 가독성/성능/계약을 해치는 함수는 사유 주석과 함께 `# noqa: C901`을 유지한다(`src/` 5건, `scripts/` 2건, `tests/` 4건). `scripts/verify_test_coverage.py`는 커버리지상 `src/` 함수 본문 1줄 이상 실행(`abstractmethod`/`overload` 스텁 제외)을 검사하며 미실행 함수와 해소된 예외 잔존을 모두 실패로 처리한다(`--write`는 해소/소멸 예외만 제거하고 `baseline_total` 보존).
- **메타 알림(`check_meta_reminders.py`)**: 항상 종료 코드 0을 반환하며 `docs/plans/review_log.md` 마지막 완료 구간 뒤 `git log <끝 해시>..HEAD -- src` 기준 `src` 변경 커밋 5건, `contracts.json` 연결 모듈 경로 변경(값 변동 무관), 활성 계획 `scope.json` 경로 겹침, 문서 크기 예산/1,500바이트 초과 줄/다중 H1, 변경 모듈 900줄 진입 및 HEAD 대비 +20줄 증가, HEAD 대비 신규 파편/화이트리스트 증가를 한 줄씩 안내한다(조상 단조성은 `test_meta_manifest.py` 담당). git이 없거나 저장소 밖이면 해당 알림을 생략하고, git 호출 시간 초과나 알림 수집 예외는 한 줄 안내를 출력한다.
- **모듈 건강 리포트(`scripts/report_module_health.py`)**: 정기 통합 리뷰 시작 시 실행하는 읽기 전용 CLI로 표준 라이브러리 `ast`와 `git log`만 사용한다. 최근 300커밋 중 20파일 이상 변경은 대량 변경으로 제외한 Git 핫스팟, `Ce` 25 이상 Fan-Out, 메서드 50 이상 또는 `__init__` 필드 25 이상 클래스, 속성 체인 4 이상 디미터, `tests/`의 비-`self` `._` 접근을 각 상위 10개까지 출력한다(비공개 접근은 객체 이름 토큰 일치로 추정하고 별칭이나 폴더 변환 객체 등 의도된 간접 사용은 제외). 임계값이나 출력 형식을 바꾸면 정기 리뷰 기준선과 이 문서를 함께 갱신한다.
- **수동 검증 및 진단 도구의 입출력 경계**: `scripts/verify_frame_analysis_synthetic.py`는 실행별 새 임시 폴더에 합성 영상과 SQLite를 만들어 해당 폴더만 정리하고, `scripts/measure_encode.py`와 `scripts/measure_encode_scenarios.py`는 사본을 써서 지정 작업 폴더의 기존 결과를 정리하며 시나리오 도구는 지정 시 실물 표본을 복사할 수 있다. `scripts/measure_compare_playback.py`는 실제 전후 비교 창에서 사본 재생 비용을 재며, `scripts/check_hw_decode_edges.py`와 `scripts/stall_native_dump.py`의 실행 옵션은 각 독스트링에 위임한다. `scripts/make_eta_packet.py`는 가장 오래된 추적 로그부터 읽어 `b=` 배치 번호별 최신 구간에 줄을 붙여 앱 간 줄이 섞여도 배치를 섞지 않으며, 배치 번호, 단계, 사건 이름이 형식에 맞지 않거나 시각이 없는 줄은 건너뛴다. 숫자는 ASCII 형식의 유한한 값만, 고정 어휘 값은 짧은 ASCII 토큰만 받아 경로 문자열과 비유한 값(`1e999` 포함)을 버린다. `scripts/ux_probe.py`는 전용 임시 폴더와 `lavfi` 합성 영상으로 앱을 격리 실행하고, 캡처와 보고서를 저장소 밖 `--out` 폴더에만 저장하며, `check.ps1`에는 넣지 않는다.
- **실제 FFmpeg E2E**: `tests/service/encode/test_encode_e2e_real.py`는 `POLICY_REAL_FFMPEG_TESTS=1`일 때만 실행하고, 켰는데 FFmpeg가 없으면 건너뛰지 않고 실패한다. 영상, DB, 앱 기준 경로는 모두 임시 폴더를 쓴다.
- **기준 코드**: `scripts/check.ps1`, `scripts/check_runner.py` (`working_tree_hash`, `can_record`), `scripts/check_shards.py` (`plan_shards`, `CommandResult`), `scripts/check_verified.py` (`find_verified`, `save_verified`), `scripts/flaky_ledger.py` (`confirm_passed_tree`, `confirm_retried_tests`), `scripts/flaky_backlog.py` (`needed_workers`, `write_briefs`), `scripts/flaky_repeat.py`, `scripts/verify_module_size.py` (`check_sizes`, `find_fragment_warnings`), `scripts/verify_test_coverage.py` (`check_coverage`, `shrink_exceptions`), `scripts/check_meta_reminders.py` (`collect_budget_findings`), `scripts/report_module_health.py` (`build_fan_out`, `build_class_shapes`, `build_demeter_chains`, `build_private_access`), `scripts/make_eta_packet.py`, `scripts/ux_probe.py`, `tests/service/encode/test_encode_e2e_real.py`, `tests/tools/test_architecture.py`

## 검증 기준 상수 요약

이 표의 `현행 값과 역할` 열은 [contracts.json](contracts.json)을 통해 해당 스크립트 상수와 자동 대조한다.

| 상수 | 코드 위치 | 현행 값과 역할 |
|---|---|---|
| `PYRIGHT_THREADS`, `SHARD_CORE_DIVISOR` | `scripts/check_runner.py` | `4` / `2` (`basedpyright` 스레드 수, 논리 코어 샤드 제수) |
| `MAX_TESTS_PER_WORKER`, `DEFAULT_TIMES`, `DEFAULT_LOAD` | `scripts/flaky_backlog.py` | `25` / `20` / `8` (워커당 최대 테스트 수, 기본 반복 횟수, CPU 부하 수) |
| `SOFT_LIMIT`, `HARD_LIMIT`, `REVIEW_GROWTH_PERCENT` | `scripts/verify_module_size.py` | `500` / `1000` / `20` (소프트 경고 줄 수, 하드 상한 줄 수, 예외 증가 경고율 `%`) |
| `FRAGMENT_SOFT_LINE_LIMIT`, `FRAGMENT_MAX_CALLERS` | `scripts/verify_module_size.py` | `80` / `1` (단일 호출자 파편 기준 줄 수 미만, 파편 기준 최대 호출자 수) |
| `REVIEW_COMMIT_THRESHOLD`, `LONG_LINE_BYTES`, `REVIEW_LINE_THRESHOLD`, `REVIEW_GROWTH_LINES` | `scripts/check_meta_reminders.py` | `5` / `1500` / `900` / `20` (정기 리뷰 `src` 커밋 주기, 긴 줄 바이트, 900줄 선제 기준, HEAD 대비 증가 줄 수) |

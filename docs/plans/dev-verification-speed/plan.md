# 개발 검증 및 커밋 속도 개선

> **상태 `running`** | 스마트 `pre-commit`, 워커 2단 검증 주기(커밋별 정적/타깃 + 단계별 전체 `check.ps1`), `check.ps1` 실패 루프 단축, 느린 테스트 병목 해소 및 런타임 고속화 계획 | 4판 (2026-12-16)

| 항목 | 내용 |
|---|---|
| 계획 경로 | `docs/plans/dev-verification-speed/plan.md` (선행 완료 계획: `metadata-validation`, 관련 항목: `docs/todo.md` 6.2절) |
| 절 안내(`TEMPLATE.md` 뼈대) | 규칙 절 0절, 승인 표 2.1절, 단계표 6.1절, 진행 기록 8절 |
| 표기 | `확인`은 `0651f75` 기준 코드, `docs/review.md` 및 `.git/video-scripts-check/` 최근 실측 로그에서 직접 확인한 사실. `제안`은 각 단계 설계 및 결정 시 확정할 사항 |
| 개정 | 판 변경 내용은 문서 끝 "부록. 개정 이력" |

---

## 한눈에 보기

> 파이썬을 컴파일러처럼 쓰는 정적 검사(Ruff, BasedPyright)는 매 커밋 스마트하게 유지하되, 무거운 전체 `check.ps1`(약 4.5분)은 워커 건별이 아니라 계획의 단계 완료 시점(계획당 3~6회)으로 집중하고 1회 실행 시간 자체도 절반 이하로 줄인다.

| | |
|---|---|
| **목표** | `pre-commit` 검증 캐시 재사용 및 변경 경로별 조건부 실행(`1-1`\~`1-2`), `check.ps1` 선행 게이트/Fail-Fast/실패 재실행, 만성 간헐 실패 해소, 워커 2단 검증 주기 전환, 문서 변경 경량 검증(`2-1`\~`2-3`), 느린 테스트 병목 해소(`3-1`\~`3-3`), Python 3.12+ 커버리지 고속화 및 개발 보조 도구 검토(`4-1`\~`4-2`) |
| **배경** | 워커 1건(15\~35분)마다 워크트리 `integration_check`에서 `check.ps1`이 돌고 병합 사이 `main`이 움직이면 통합 트리에서 한 번 더 돌며, `check.ps1` 내부는 4K/FHD 가짜 PGM 프레임을 매번 생성하고 스캔하는 단일 테스트 2개가 283초/224초를 점유해 shard 제한 시간(300초)에 근접하고, 같은 GUI 테스트 1건이 거의 매 실행 간헐 실패해 재시도되며, 문서만 바꾼 트리도 전체 `check.ps1`(288초)을 다시 돎 |
| **진행 상황** | `V1\~V8` 결정 확정. `1단계` 및 정기 리뷰 수정(`fb9d7ab`) 완료. 2단계 `2-1`\~`2-3c`, 3단계 `3-1`\~`3-3`(3-1 후속 흐름 주입 `3cbc699` 포함) 병합 완료. `main` 전체 실행 벽시계 148.3초(`0850ec7857`, 8429 테스트 통과)로 3단계 목표 150초 이하 달성, 130초대 지향은 미달. 4-1 1단계 커버리지 측정 결과 약 4%로 기준 15% 미만, 4-1은 no-go로 종료, 4-2는 기각 또는 보류 |
| **다음 작업** | 계획 마감(`plan-close`)은 사용자 허락 전에는 하지 않음. 4-2 워처는 사용자가 직접 편집 루프에서 필요하다고 확인할 때만 검토 |

**단계 요약**

| 묶음 | 단계 | 얻는 효과 | 조건 |
|---|---|---|---|
| **1단계** `pre-commit` 스마트화 | `1-1`~`1-2` | 매 커밋 Ruff/BasedPyright 컴파일러 역할 유지, `check.ps1` 통과 직후 단일 커밋 0초대 통과, 문서 커밋 2\~3초 단축, 위생 실패 1\~3초 감지 | `metadata-validation` 완료 |
| **2단계** 검증 주기 2단화 및 실패 루프 단축 | `2-1`~`2-3c` | 린트/위생 실패 3초 내 차단, `--rerun-failed` 1\~5초 재검증, 만성 간헐 실패 제거, 워커 완료는 스마트 정적+타깃 테스트로 전환하고 전체 `check.ps1`은 단계 완료 시(계획당 3\~6회) 실행, 문서만 바꾼 트리는 경량 검증 | `1단계` 완료 |
| **3단계** 테스트 병목 직접 해소 | `3-1`~`3-3` | `check.ps1` 1회 실행 시간을 288초대에서 130초대 이하로 단축, GUI/FFmpeg 테스트 부담 분리 | `1단계` 완료, `3-3`은 `2-2a` 병합 뒤 |
| **4단계** 런타임, 도구 고속화(선택) | `4-1`~`4-2` | Python 3.12+ `sys.monitoring` 커버리지 가속 및 저장 시 자동 미러 테스트/증분 타입 검사 검토 | `3단계` 완료 후 실측 보고 조건부 착수 |

**결정 대기**: 없음(`V1~V8` 확정, 2.1절 참조).

---

## 0. 작업 규칙

전역 규칙(`AGENTS.md`, `docs/review.md`)과 검증 정책(`docs/policy/validation.md`) 위에 이 계획에만 적용하는 규칙을 둔다. 경로는 [적용 범위](scope.json)를 따른다. 훅/검증 동작이 바뀌면 `docs/policy/validation.md`를 같은 변경에서 갱신한다.

1. **검증 무결성 불변식**:
   - Git 훅 우회(`--no-verify`, `core.hooksPath` 변경, `SKIP`)나 정적/타입/위생/커버리지 기준 완화는 도입하지 않는다.
   - 파이썬 코드 변경 커밋에서는 Ruff와 BasedPyright strict 검사가 매 커밋 반드시 통과해야 한다. `pre-commit`의 `verified/` 캐시 재사용은 `git write-tree`(스테이징 트리 해시)와 실행 환경 해시가 `check.ps1` 통과 기록과 정확히 일치할 때만 허용하며, 분할 커밋의 중간 커밋처럼 트리 해시가 다르면 정상 검사를 수행한다.
   - 워커 2단 검증 주기(`2-3`)에서도 워커 자체 보고만으로 병합하지 않으며, 브리지/검토측이 변경 파일 대응 타깃 `unittest -b`와 스마트 정적 검사를 강제 검증한다. `AGENTS.md` 5절 불변식 또는 공용 코어 계약을 변경하는 파급 큰 워커는 예외적으로 병합 직후 `check.ps1`을 실행한다.
   - `check.ps1`의 `--rerun-failed`와 타깃 테스트 모드는 중간 확인 전용이며, 최종 검증 기록(`verified/`) 저장은 전체 샤드와 함수 실행 커버리지(`verify_test_coverage.py`)가 스킵 없이 통과했을 때만 남긴다. `V8` 문서 경량 검증도 `verified/`를 저장하지 않는다.
2. **`scripts/check_runner.py` 모듈 크기 상한 준수**:
   - `scripts/check_runner.py`는 `0651f75`에서 1000줄 하드 상한에 도달했고 `1-1` 분리 뒤에도 890줄이므로(`AGENTS.md` 1절), `2-1`에서 기능을 추가하기 전에 응집 단위(검증 지문/캐시, 샤드 배분/재실행, 타깃 매핑)를 별도 모듈로 분리해 900줄 미만으로 낮춘다.
3. **`metadata-validation`과의 겹침 및 브리지 설정 경계**:
   - `docs/review.md`, `AGENTS.md`, `scripts/hooks/pre-commit`, `scripts/check_runner.py`, `tests/tools/test_metadata_sync.py`가 선행 완료된 `metadata-validation` 적용 범위와 겹쳤으나 마감 완료되었으므로 착수 가능하며, `test_shared_pre_commit_hook_enforces_gates` 등 훅 계약을 함께 동기화한다.
   - 저장소 밖 브리지 설정(`~/.cline-bridge`의 `integration_check` 설정 등) 전환은 `docs/review.md` 1절 역할 분담에 따라 검토 담당이 직접 동기화한다.
4. **앱 동작 불변**:
   - 본 계획은 검증 도구, 훅, 테스트 실행 구조, 검토/워커 검증 주기와 개발 환경만 다루며 `src/`의 프로덕션 앱 동작, 설정 스키마, 5절 불변식은 변경하지 않는다.
5. **병렬 작업**:
   - 동시에 도는 구현 워커는 `3-1` 병합 전에는 2개, 뒤에는 브리지 상한(`maxParallel` 4)까지 둔다. 워커마다 `integration_check`가 전체 `check.ps1`을 돌리고 가장 긴 샤드가 제한 300초 중 283초를 써서, 동시 실행이 늘면 시간 초과가 날 수 있다(추정).
   - 브리지는 경로 겹침을 허용(`allowOverlappingPaths`)해 겹침을 막지 않으므로, 검토 담당이 6.2절 소유 경로대로 `allowed_paths`를 나눈다.
   - `2-1` 이후의 병렬 단계 워커는 `docs/architecture.md`와 `docs/policy/validation.md`를 고치지 않고, 검토 담당이 병합 뒤 반영한다(훅/검증 동작 갱신 의무 포함).
   - 병합은 한 건씩 한다. 실행 시간 실측(`2-2c`, `3-1`, `3-2`, `3-3`, `4-1`)은 다른 워커가 없을 때 `main`에서 잰다.

---

## 1. 배경과 목표

### 1.1 출발점

기능 개발과 워커 위임 과정에서 품질 게이트(`pre-commit`, `check.ps1`)가 안전망 역할을 하고 있으나, 다음 구조적 비효율로 개발 및 병합 루프의 대기 시간이 크게 누적되고 있다.

1. **워커 건별 `check.ps1` 대기**: `docs/review.md` 7.3절 기준 워커 1건(15\~35분 작업) 완료 시마다 브리지 워크트리에서 `check.ps1`을 1회 돌리고, 병합 후 통합 트리에서 1회를 더 요구한다. 병합 사이 `main`이 움직이지 않았으면 트리와 환경 지문이 같아 두 번째 실행은 `verified/` 캐시로 생략되므로(코드 기준), 비용의 대부분은 첫 실행과 `main`이 움직인 경우의 재실행이다.
2. **`check.ps1` 단일 테스트 꼬리 병목**: 10개 병렬 샤드 중 8개는 126~134초에 끝나지만, 단일 테스트 파일 2개(`test_frame_analysis_runner.py` 273.2초, `test_frame_analysis_service.py` 220.3초)가 각각 샤드 1개를 통째로 잡아 전체 소요 시간이 274초로 고정된다.
3. **실패-수정 루프의 중복 대기**: `check_runner.py`의 `run_all`이 정적 검사와 10개 샤드를 동시에 띄우고 전부 끝날 때까지 기다려, Ruff(0.17초)나 Hygiene(3.1초) 실패도 274초 뒤에 보고되며, 실패 수정 뒤에도 실패 항목만 먼저 재검증하는 내장 경로가 없다.
4. **`pre-commit`의 무조건 전체 재실행**: `check.ps1`을 방금 통과한 동일 트리나 `.md`/스킬 전용 커밋에서도 매번 1,000+ 파일을 임시 폴더로 복사(`git checkout-index -a`)하고 BasedPyright(단독 약 20초, 경합 시 53.6초)와 동기화 테스트 5종을 처음부터 실행한다.
5. **구버전 런타임과 자원 경합**: `.venv`가 Python 3.10.11이라 `coverage`가 `sys.settrace` 기반으로 동작하며, `check.ps1`이 `basedpyright --threads 4`와 테스트 샤드 10개를 동시 실행해 CPU 과포화와 GUI 테스트 간헐 실패를 유발한다.

### 1.2 목표

1. **컴파일러 수준의 빠른 커밋 게이트**: 파이썬 코드 커밋마다 Ruff와 BasedPyright를 스마트하게 유지하되, `check.ps1` 통과 직후 단일 커밋은 0초대, 문서/스킬 커밋은 2\~3초대, 위생 실수는 1\~3초 내 감지한다.
2. **워커/단계 2단 검증 주기 확립**: 워커 건별 완료 검증은 스마트 정적 검사 + 변경 대응 타깃 `unittest -b`(수 초\~20초)로 경량화하고, 전체 `check.ps1`은 계획의 한 단계 완료 시점(계획당 3\~6회)으로 집중한다.
3. **수정-재검증 루프 압축**: 3초 선행 게이트, Fail-Fast, `--rerun-failed`로 실패 확인과 수정 재검증을 수 초대로 줄인다.
4. **전체 `check.ps1` 1회 시간 절반 이하 단축**: 가짜 프레임 생성 병목 해소, 샤딩 균형화, GUI/FFmpeg 테스트 다이어트와 선택적 Python 3.12+ 전환으로 최종 1회 실행 시간 자체를 130초대 이하로 낮춘다.

---

## 2. 결정

### 2.1 확정한 결정 (승인 표)

| 번호 | 결정 | 승인일 |
|---|---|---|
| **V1** | `pre-commit`은 `verify_hygiene.py --staged`를 최우선 실행하고, 비-`.py`/`pyproject.toml` 커밋 시 Ruff/BasedPyright 생략, 메타/문서/설정 무관 시 동기화 테스트 5종 생략, `git write-tree`와 환경 해시가 `verified/` 기록과 일치 시 즉시 통과, 불필요 시 `checkout-index` 생략을 적용한다 | 2026-12-16 |
| **V2** | `check.ps1`은 Ruff+Hygiene 3초 선행 게이트를 기본 적용하고, BasedPyright/샤드 실패 시 잔여 샤드 조기 중단은 `-FailFast` 옵션으로 제공한다 | 2026-12-16 |
| **V3** | 워커 검증을 2단으로 전환한다: 워커 완료 시 브리지 `integration_check`는 전체 `check.ps1` 대신 스마트 정적 검사+변경 대응 타깃 `unittest -b`(`-Quick`/`--changed`)를 강제 실행하고, 전체 `check.ps1`은 계획의 한 단계(묶음) 완료 시 `main`에서 1회 실행한다(`docs/review.md` 7.3절 및 브리지 설정 반영). 단, `AGENTS.md` 5절 불변식 또는 공용 코어 계약(`src/core/config.py`, `src/core/models.py` 등) 변경 워커는 예외적으로 병합 직후 `check.ps1`을 실행한다 | 2026-12-16 |
| **V4** | 1차로 `tests/_frame_analysis_fakes.py`의 `_gray_plane`/`_pgm_bytes` `lru_cache`를 적용해 실측하고, 목표(130초대 이하) 미달 시 흐름 테스트 경량 주입 및 대형 모듈 분할/`TestCase` 단위 샤딩까지 단계적으로 확장한다 | 2026-12-16 |
| **V5** | `POLICY_REAL_FFMPEG_TESTS`는 단계 완료 전체 `check.ps1`에 기본 포함을 유지하고, 워커 1단 경량 검증(`-Quick`)에서는 제외한다 | 2026-12-16 |
| **V6** | Python 3.12+ 업그레이드 및 `coverage` `sys.monitoring` 전환은 3단계 완료 뒤 실측 시간을 보고 별도 임시 가상 환경에서 PyQt6/의존성 호환성과 속도 향상 폭을 검증한 뒤 적용 여부를 확정한다(`4-1` 조건부 착수) | 2026-12-16 |
| **V7** | 개발 중 보조 도구는 3단계 완료 뒤 체감 대기 잔여분을 보고 `tests/` 미러 워처와 `basedpyright --watch`를 우선 검토하고, Rust 타입 체커(`ty`/`pyrefly`) 및 백그라운드 worktree/CI는 필요 시 후속 검토한다(`4-2` 조건부 착수) | 2026-12-16 |
| **V8** | `check.ps1`은 마지막 전체 검증 트리와 현재 작업 트리의 차이가 문서(`.md`)뿐이고 환경 지문이 같으면 문서 경량 검증(위생 검사, Ruff, 문서를 읽는 테스트 모듈)으로 갈음한다. 이 경로는 `verified/`를 저장하지 않고 `-Force`는 전체 검증을 실행한다(`2-3`) | 2026-12-16 |

### 2.2 결정 상태

| 번호 | 항목 | 상태 | 설명 |
|---|---|---|---|
| **V1** | `pre-commit` 조건부 생략 및 `verified/` 재사용 범위 | 확정 | 2.1절 참조 |
| **V2** | `check.ps1` Fail-Fast 기본 동작 여부 | 확정 | 2.1절 참조 |
| **V3** | 워커 2단 검증 주기 및 예외 기준 | 확정 | 2.1절 참조 |
| **V4** | 느린 화질 분석 테스트 경량화 방식 | 확정 | 2.1절 참조 |
| **V5** | `POLICY_REAL_FFMPEG_TESTS` 스위트 분리 여부 | 확정 | 2.1절 참조 |
| **V6** | Python 3.12+ 업그레이드 및 `sys.monitoring` 전환 | 확정(조건부) | 3단계 완료 후 실측 검증 결과에 따라 `4-1` 착수 |
| **V7** | 개발 중 보조 도구(미러 워처, Rust 타입 체커, 백그라운드 검증) | 확정(조건부) | 3단계 완료 후 실측 결과에 따라 `4-2` 착수 |
| **V8** | 문서만 바꾼 트리의 `check.ps1` 경량 경로 | 확정 | 2.1절 참조 |

---

## 3. 현재 상태 (확인)

기준 커밋: `0651f75`, 측정 출처: `docs/review.md` 7.3절 및 `.git/video-scripts-check/last.log`, `timings.json`(2026-12-16 00:35 실행 기록).

- **실행 환경**: `.venv`는 `Python 3.10.11`. 원격 GitHub Actions CI 없음. `git config core.hooksPath`는 `scripts/hooks`.
- **워커 검증 주기(`docs/review.md` 7.3절)**:
  - 워커 `completed` 시 브리지가 워크트리에서 `check.ps1` 실행(`integration_check`), 누락 시 검토 담당이 즉시 실행.
  - `main` 스쿼시 병합 직후 통합 트리에서 `check.ps1` 1회 추가 실행(워커 1건당 사실상 `check.ps1` 2회).
  - 반면 정기 통합 리뷰(`docs/review.md` 8절)는 병합 5건 누적 또는 계획 하위 단계 1개 종료 시 주기로 운영 중.
- **`pre-commit` 구성(`scripts/hooks/pre-commit`, 40줄)**:
  1. `git checkout-index -a --prefix="$STAGE_DIR/"`로 매 커밋 전체 저장소 복사
  2. `ruff check --no-cache`
  3. `basedpyright --threads 4 --pythonpath "$PYTHON"` (가장 느린 단계가 2번째에 위치)
  4. `scripts/verify_hygiene.py --staged` (작업 트리 스크립트 호출)
  5. `unittest` 동기화 테스트 5종(`test_metadata_sync`, `test_meta_manifest`, `test_policy_sync`, `test_terminology_sync`, `test_doc_helpers`)
- **`check.ps1` 최근 단계별 실측 시간**:
  - `[1/5] Ruff`: `0.17s`
  - `[2/5] BasedPyright --threads 4`: `53.59s` (`check_runner.py` 주석 기준 단독 약 20초, 10개 샤드와 CPU 경합으로 지연)
  - `[3/5] verify_hygiene.py`: `3.09s` (1,010개 파일)
  - `[4/5] 단위 테스트 10개 샤드`: 전체 440개 모듈 합산 `1511.5s`. shard 1 `274.16s`, shard 2 `221.28s`, shard 3\~10 `125.81s`\~`134.06s`
  - `[5/5] coverage combine` + `verify_test_coverage.py`: `0.53s` + `1.58s`
- **상위 느린 테스트 모듈(`timings.json`)**:
  - `tests.core.analysis.test_frame_analysis_runner`: `273.17s` (670줄, 50개 테스트, 기본 3840x2160 PGM 생성/디스크 쓰기/스캔)
  - `tests.service.frame_analysis.test_frame_analysis_service`: `220.28s` (1,107줄, 58개 테스트, 기본 1920x1080 PGM 생성/디스크 쓰기/스캔)
  - `tests.gui.settings.test_gui_settings_dialog`: `100.97s`
  - `tests.gui.test_gui_window_workflow`: `78.56s`
  - `tests.gui.test_undo_preferences_and_columns`: `69.81s`
  - `tests.service.encode.test_encode_service`: `60.00s`
- **제약**: `scripts/check_runner.py`가 정확히 1,000줄로 `verify_module_size.py` 하드 상한에 도달해 있음.
- **갱신(`c6ca5fa`, 2026-12-16 12:07 실행)**:
  - `check_runner.py` 890줄. 전체 288초, 가장 긴 샤드 283.17초(제한 300초), 다음 샤드 224.16초, 세 번째 136.77초, BasedPyright 54.31초.
  - `tests.gui.test_gui_window_workflow`의 `test_concurrency_and_encoder_settings_refresh_the_estimate_report`가 간헐 실패 원장에 `confirmed` 56건, 해결 기록 0건. 2026-12-16 12:01까지의 최근 실패 로그 10개가 모두 이 테스트.
  - 문서 4개만 바꾼 `c6ca5fa` 트리에서 전체 `check.ps1`이 다시 실행됨(직전 검증 트리는 `fb9d7ab`).

---

## 4. 설계

### 4.1 `pre-commit` 스마트화 (`1단계`)

1. **검증 캐시(`verified/`) 조회 헬퍼**:
   - `check_runner.py`가 저장하는 `Fingerprint(tree, env)` 판정 로직을 공용 Python 진입점(예: `scripts/check_verified.py --staged`)으로 노출한다.
   - `pre-commit` 시작 직후 `git write-tree`와 현재 `.venv` 환경 해시를 `verified/` 기록과 대조해 일치하면 즉시 종료(`0`)한다.
2. **변경 경로 기반 조건부 실행**:
   - `git diff --cached --name-only`를 분류해 실행 대상을 결정한다.
   - `verify_hygiene.py --staged`는 항상 **최우선(1~3초)** 실행해 금지 파일/로컬 유출을 즉시 차단한다.
   - `.py`, `pyproject.toml` 변경이 있을 때만 `ruff`와 `basedpyright`를 실행한다(파이썬 코드 커밋에서는 컴파일러처럼 항상 검증).
   - 문서, 정책, 용어, 메타 매니페스트, 스킬, 설정 키 관련 경로 변경이 있을 때만 동기화 `unittest` 5종을 실행한다.
   - 위 조건에서 `STAGE_DIR`이 필요한 검사가 하나도 없으면 `git checkout-index -a` 복사를 생략한다.
3. **워크트리 `.venv` 폴백**:
   - 현재 루트에 `.venv`가 없으면 `git rev-parse --git-common-dir` 상위 저장소의 `.venv`를 탐색한다.

### 4.2 `check.ps1` 실패 루프 단축 및 워커 2단 검증 주기 (`2단계`)

1. **`check_runner.py` 응집 분리**:
   - 검증 지문/기록 관리, 샤드 배분/실행, 실패 로그 파싱, 변경 파일 대응 타깃 테스트 매핑을 별도 모듈로 분리해 `check_runner.py`를 900줄 미만으로 유지한다.
2. **선행 게이트와 Fail-Fast**:
   - `Ruff`(0.17초)와 `verify_hygiene.py`(3초)를 테스트 샤드 시작 전 1차 게이트로 선행 실행한다.
   - Fail-Fast 활성 시 `BasedPyright` 또는 테스트 샤드 중 하나가 실패하면 실행 중인 나머지 하위 프로세스를 즉시 종료하고 실패 요약을 출력한다.
3. **`--rerun-failed` 모드와 자원 경합 완화**:
   - `.git/video-scripts-check/last.log`에서 직전 실행의 실패 단계와 테스트 ID/모듈을 추출해 해당 대상만 1~5초 내 재실행한다(`verified/` 기록 미갱신).
   - `BasedPyright`와 테스트 샤드 동시 실행 시의 CPU 경합 및 GUI 샤드 간헐 실패 발생률을 비교 측정해 샤드 수를 실측해 확정한다(`PYRIGHT_THREADS`와 GUI 샤드 분리는 임계 경로 밖이거나 만성 실패 해소로 범위에서 제외).
4. **워커/단계 2단 검증 주기 (`2-3`)**:
   - **1단(매 워커 완료 및 매 커밋)**: 브리지 `integration_check`가 전체 `check.ps1` 대신 경량 검증 진입점(예: `check.ps1 -Quick` 또는 `--changed`)을 실행한다. 포함 항목은 `Ruff` + `BasedPyright` + `verify_hygiene.py` + **변경된 `src/`/`tests/`에 대응하는 타깃 `unittest -b`**이다. 대상은 직접 수정한 테스트 모듈, 패키지 미러 모듈, 변경 모듈을 직접 또는 간접으로 import하는 테스트 모듈(AST import 역추적, `tests/_*.py` 도우미 경유 포함)이며, `src/` 변경에는 `test_architecture`를 더한다. 문자열 patch 등 import에 드러나지 않는 의존은 2단 전체 검증이 잡는다. 워커 자체 보고에 의존하지 않으면서도 수 초\~20초대에 끝난다.
   - **2단(계획의 한 단계/묶음 완료 시, 계획당 3\~6회)**: 해당 단계의 마지막 워커 병합 뒤(정기 통합 리뷰 `docs/review.md` 8절 시점과 동기화) `main`에서 전체 `check.ps1`(전체 샤드 + 실제 FFmpeg + `verify_test_coverage.py`)을 1회 실행한다.
   - **예외**: `AGENTS.md` 5절 불변식 또는 공용 코어 계약(`src/core/config.py`, `src/core/models.py` 등)을 변경하는 워커는 병합 직후 즉시 전체 `check.ps1`을 실행한다.
   - `docs/review.md` 7.3절과 `AGENTS.md` 7.2절, 저장소 밖 브리지 설정의 `integration_check` 규칙을 새 2단 주기에 맞춰 동기화한다.
5. **만성 간헐 실패 해소 (`2-2`)**:
   - 3절의 간헐 실패 테스트 원인을 고치고 `scripts/flaky_repeat.py` 반복 실행으로 확인한 뒤 원장에 해결 기록을 남긴다. `-FailFast`는 이 테스트 1건에도 전체를 중단하므로 선행 정리가 필요하다.
   - 원인이 `src/`에 있으면 0절 4항에 따라 이 계획에서 고치지 않고 별도 작업으로 올린다.
6. **문서 경량 검증 (`2-3`, `V8`)**:
   - 현재 환경 지문과 같은 가장 최근 `verified/` 트리를 기준으로 `git diff --name-only --no-renames <기준 트리> <현재 트리>`를 본다. 경로가 모두 `.md`일 때만 적용하고, 기준 기록이나 트리 객체가 없으면 전체 검증한다.
   - 실행 항목은 `verify_hygiene.py`, Ruff, 문서를 읽는 테스트 모듈(`pre-commit` 동기화 테스트, `test_architecture`, `test_sync_skills` 등)이다. 목록은 상수 하나로 두고, 저장소 문서를 읽는 테스트가 목록에서 빠지면 실패하는 계약 테스트를 함께 둔다.
   - 출력에 경량 검증임과 기준 트리, 현재 트리 해시를 표시한다. `verified/`는 저장하지 않으므로 문서 변경이 이어져도 기준은 마지막 전체 검증 트리다.

### 4.3 테스트 병목 직접 해소 (`3단계`)

1. **화질 분석 대역 경량화 (`3-1`은 캐시만, 선행 착수)**:
   - `tests/_frame_analysis_fakes.py`의 `_gray_plane` / `_pgm_bytes` 결과를 `(frame_size, box, black)` 키로 캐시하고, 픽셀 스캔 로직 자체를 검증하지 않는 흐름 테스트는 작은 해상도 또는 경량 스캔 결과를 주입하도록 정리한다.
   - 개선 후에도 `test_frame_analysis_runner.py`와 `test_frame_analysis_service.py`의 단언과 `verify_test_coverage.py` 함수 실행 커버리지가 100% 유지되어야 한다.
2. **샤드 균형 개선 (`3-3`, `3-1` 실측으로 필요할 때)**:
   - 단일 모듈 집중이 남을 경우 대형 테스트 모듈 분할 또는 `check_runner.py`의 `TestCase` 클래스 단위 샤딩을 도입한다.
3. **GUI/FFmpeg 테스트 다이어트**:
   - 상위 느린 GUI 테스트(`test_gui_settings_dialog` 등)에서 불필요한 창/스타일시트 반복 생성을 줄이고, `V5` 결정에 따라 실제 FFmpeg 테스트의 기본 포함 여부를 정리한다.

### 4.4 런타임 및 개발 보조 도구 (`4단계`, 선택)

1. **Python 3.12+ 전환 실측**:
   - 별도 임시 가상 환경에서 Python 3.12+로 `check.ps1`을 1회 측정해 `coverage` `sys.monitoring` 효과와 PyQt6/의존성 호환성을 대조한다.
2. **보조 도구 검토**:
   - `src/` 저장 시 대응 `tests/` 미러 모듈만 자동 실행하는 초경량 워처, `basedpyright --watch` / Rust 타입 체커(`ty`, `pyrefly`) 호환성, 백그라운드 worktree 또는 GitHub Actions 오프로딩 중 채택 항목만 구현한다.

---

## 5. 범위 밖과 리스크

### 범위 밖

- Git 훅 우회(`--no-verify`)나 정적/타입/위생/커버리지 기준 자체의 완화
- `src/` 프로덕션 앱 기능 변경이나 정책/상수 변경
- `docs/todo.md` 7절의 함수 실행 예외 목록(기준선 122건) 전체 해소(단, 본 계획으로 신규 예외가 늘어나지 않게 유지)

### 리스크

| 리스크 | 영향 | 대응 |
|---|---|---|
| `pre-commit` 조건부 생략의 경로 매칭 누락 | 문서/설정 동기화 깨짐이 커밋 시점에 통과될 수 있음 | 경로 분류표를 보수적으로 유지하고, `test_metadata_sync.py`에 경로 분류 단위 테스트 추가 + 단계 종료 전체 `check.ps1` 유지 |
| `verified/` 캐시 오판 | 미검증 인덱스가 캐시 히트로 오인될 위험 | `git write-tree`(스테이징 트리 해시)와 Python/패키지 환경 해시 둘 다 정확히 일치할 때만 히트 인정 |
| 2단 검증 주기에서 단계 내 교차 모듈 회귀 누적 | 단계 끝 `check.ps1`에서 실패 시 3~5개 워커 커밋 중 원인 추적 필요, 후속 워커가 깨진 `main`을 잠시 참조할 수 있음 | 매 워커마다 스마트 Ruff+BasedPyright+타깃 테스트를 브리지가 강제 실행하고, 공용 코어/5절 불변식 변경 워커는 예외적으로 즉시 `check.ps1` 실행 |
| 2단 검증 주기의 단계 중간 병합 커밋에는 `verified/` 기록이 없음 | `pre-commit`이 BasedPyright 전체를 실행(실측 20~54초) | 허용 비용으로 두고 `2-3`에서 전후 대기 시간을 비교 |
| 문서 경량 검증의 테스트 목록 누락 | 문서를 읽는 테스트가 실행되지 않아 깨진 문서가 통과 | 목록 누락 계약 테스트, `.md` 외 경로가 하나라도 있으면 전체 검증, 단계 종료 전체 검증 유지 |
| 가짜 프레임 경량화로 실제 스캔 회귀 놓침 | `frame_scan.py` 관련 테스트 커버리지나 검증력 약화 | 픽셀 스캔 자체를 검증하는 단위 테스트는 원본 경로 유지, `verify_test_coverage.py` 예외 증가 0건 강제 |
| Python 3.12+ 업그레이드 시 서드파티 호환성 문제 | PyQt6, `coverage`, 타입 스텁 동작 차이 발생 가능 | `4-1`에서 별도 가상 환경으로 `check.ps1` 전체 통과와 실기 확인 전까지 기존 3.10 환경 유지 |

---

## 6. 단계

### 6.1 단계표

| 단계 | 내용 | 상태 | 선행 | 근거 | 모델 | 사용자가 보는 변화 |
|---|---|---|---|---|---|---|
| `1-1` | `pre-commit` 위생 선행, `verified/` 트리 해시 재사용, 워크트리 `.venv` 폴백 | `병합` | `metadata-validation` 완료 | 0절, 4.1절, V1 | Sonnet | `check.ps1` 통과 직후 커밋 0초대 통과, 위생 위반 1\~3초 감지 |
| `1-2` | `pre-commit` 변경 경로 기반 조건부 생략 및 훅 테스트 동기화 | `병합` | `1-1` | 0절, 4.1절, V1 | Sonnet | 문서/스킬 커밋 2\~3초 단축, 파이썬 커밋은 컴파일러 수준 유지 |
| `2-1` | `check_runner.py` 응집 분리(900줄 미만), Ruff/Hygiene 3초 선행 게이트, `-FailFast` | `완료` | `1-2` | 0절, 4.2절, V2 | Sonnet | 린트/위생 실패를 274초 대신 3초 만에 확인 |
| `2-2a` | `check.ps1` `--rerun-failed` 모드 | `완료` | `2-1` | 4.2절 | Sonnet | 실패 수정 중 1\~5초 재검증 |
| `2-2b` | 만성 간헐 실패 해소와 같은 모듈의 초기화 최적화 | `완료` | `3-1` | 4.2절, 4.3절 | Sonnet | 매 실행 반복되던 간헐 실패 제거 |
| `2-2c` | 샤드 수 실측과 동시성 결정(단독 실행). 범위 축소: `PYRIGHT_THREADS`와 GUI 샤드 분리는 BasedPyright가 임계 경로 밖이고 만성 GUI 실패가 `2-2b`로 해소돼 제외 | `완료` | `2-2a`, `3-1` | 4.2절 | Sonnet | 샤드 수 10 대 20 실측(편차 안, 20샤드는 GUI 간헐 실패 동반)으로 현행 10 유지. 간헐 실패 감소는 `2-2b` 효과 |
| `2-3a` | 변경 파일에서 타깃 테스트를 고르는 모듈(import 역추적, 순수 로직) | `완료` | `3-1` | 4.2절, V3 | Sonnet | 없음(`2-3c`에서 연결) |
| `2-3b` | 문서 전용 변경 판정 모듈, 문서를 읽는 테스트 목록과 누락 계약 테스트 | `완료` | `3-1` | 4.2절, V8 | Sonnet | 없음(`2-3c`에서 연결) |
| `2-3c` | `-Quick`/`--changed`와 문서 경량 검증 연결, 워커 2단 검증 주기(`docs/review.md` 7.3절, 브리지 설정) 전환, 실제 FFmpeg 제외 경계 확인 | `완료` | `2-2a`, `2-2b`, `2-3a`, `2-3b` | 0절, 4.2절, V3, V5, V8 | Sonnet | 워커 1건마다 돌던 `check.ps1`을 계획 단계당 1회(계획당 3\~6회)로 단축, 문서만 바꾸면 전체 검증 생략 |
| `3-1` | `_frame_analysis_fakes.py` `_gray_plane`/`_pgm_bytes` 캐시 적용과 실측 | `완료` | `1-2` | 3절, 4.3절, V4 | Sonnet | 가장 긴 샤드 단축(폭은 실측으로 확인) |
| `3-2` | 상위 느린 GUI 테스트 2개 모듈(설정 대화상자, 되돌리기와 열) 초기화 최적화 | `완료` | `3-1` | 3절, 4.3절 | Sonnet | GUI 테스트 시간 절감 |
| `3-3` | 샤드 균형 개선(필요 시) | `완료` | `2-2a`, `3-1`, `3-2` | 4.3절, V4 | Sonnet | `check.ps1` 1회 실행 시간 150초 이하(최종 실측 148.3초, 3-1 후속 뒤) |
| `4-1` | Python 3.12+ 및 `coverage` `sys.monitoring` 전환 실측 및 적용(조건부) | `완료` | `3-2`, `3-3` | 4.4절, V6 | Sonnet | 1단계 측정(현행 3.10, 커버리지 약 4%)이 기준 15% 미만이라 3.12 전환 이득 상한이 낮아 no-go 판정, 3.10 유지 |
| `4-2` | 개발 워처, 증분/Rust 타입 체커, 백그라운드/CI 오프로딩 검토 및 적용(조건부) | `보류` | `3-2`, `3-3` | 4.4절, V7 | Sonnet | 채택 후보는 저장 시 미러 테스트 워처 1건뿐이며 사용자가 필요하다고 확인할 때만 진행. 나머지는 기각 |

- `4-1`, `4-2` 보류 사유: `V6`, `V7` 결정에 따라 3단계 완료 뒤 실측 시간을 보고 조건부 착수.

### 6.2 병렬 실행 순서

같은 묶음의 단계는 동시에 실행한다. 새로 만드는 파일은 병합 뒤 `scope.json`에 추가한다.

| 묶음 | 단계: 소유 경로 | 시작 조건 |
|---|---|---|
| A | `2-1`: `check_runner.py`, `check_shards.py`, `check.ps1`, `test_check_runner.py` / `3-1`: `tests/_frame_analysis_fakes.py`, 화질 분석 테스트 2개 | 지금 |
| B | `2-2b`: `tests/gui/test_gui_window_workflow.py` / `2-3a`: 새 `scripts/check_targets.py`와 테스트 / `2-3b`: 새 `scripts/check_docs_only.py`와 테스트 / `3-2`: `test_gui_settings_dialog.py`, `test_undo_preferences_and_columns.py` | `3-1` 병합 |
| B와 병행 | `2-2a`: A의 `2-1` 경로 | `2-1` 병합 뒤 빈 자리가 나면 |
| C | `2-3c`: `check_runner.py`, `check.ps1`, `docs/review.md`, `AGENTS.md`, 브리지 설정 / `3-3`: `check_shards.py`와 새 `test_check_shards.py`(`check_runner.py`가 필요하면 `2-3c` 뒤) | 6.1절 선행 병합 |
| 단독 | `2-2c`: 실측 | 다른 워커 없음 |
| D | `4-1`, `4-2` | 3단계 완료 |

`2-1` 병합 검토에서 확인: `-FailFast`에서는 자동 재시도 없음, 중단(`cancelled`) 결과는 간헐 실패 원장과 소요 시간 기록에서 제외, 실패 시 `verified/` 미저장, 프로세스 종료 로직이 `docs/todo.md`의 `test_fault_timeout_dumps_stack_inside_shard` 간헐 실패에 주는 영향

---

## 7. 수용 기준

- **전 단계 공통**:
  - `check.ps1` 전체 통과(Ruff, BasedPyright strict, `verify_hygiene.py`, 전체 단위 테스트, `verify_test_coverage.py` 신규 예외 0건)
  - `scripts/verify_module_size.py` 하드 상한 위반 0건
  - `AGENTS.md` 5절 불변식 및 `pre-commit` 무결성(부분 커밋 시 누락 검출) 유지
- **단계별 통과 기준**:
  - `1단계`: `check.ps1` 통과 직후 동일 트리 커밋이 `basedpyright` 재실행 없이 통과하고, `.md` 전용 커밋이 5초 이내 완료되며, 부분 스테이징된 타입 오류 커밋은 정상 차단됨
  - `2단계`: Ruff/Hygiene 오류 주입 시 5초 이내 실패 보고, `--rerun-failed`와 `-Quick`/`--changed`, 문서 경량 검증이 `verified/`를 오염시키지 않고, 3절의 만성 간헐 실패가 반복 실행에서 0건이며, `.md`만 다른 트리의 `check.ps1`은 전체 샤드 없이 30초 이내에 끝나고(`2-3`에서 실측 확인), 워커 완료 시 변경 대응 타깃 테스트 + 스마트 정적 검사가 강제 실행되고 계획 단계 종료 시 전체 `check.ps1`이 1회 실행됨
  - `3단계`: `check.ps1` 1회 전체 시간 150초 이하(목표 130초대), 가장 긴 샤드 150초 이하(제한 300초의 50%), `verify_test_coverage.py` 신규 예외 0건
  - `4단계`: 채택 시 전후 벤치마크 수치와 호환성 확인 결과를 기록

---

## 8. 진행 기록

| 날짜 | 단계 | 커밋 | 요약 |
|---|---|---|---|
| 2026-12-16 | `1-1` | `da43ef2` | `scripts/check_verified.py` 지문/기록/CLI 분리, `pre-commit` `verified/` 재사용과 위생 선행(`-f -a`), 워크트리 `.venv` 폴백, 훅 테스트 및 `docs/architecture.md`/`docs/policy/validation.md` 동기화 (`8,307` 테스트, 트리 `332758b3b5` 통과; 선행 내보내기 `-f` 누락은 `fix`로 수정) |
| 2026-12-16 | `1-2` | `4dd90ba` | `scripts/check_verified.py` 보수적 경로 분류(`classify_staged_paths`, `--staged-plan`), `pre-commit` 비파이썬 Ruff/BasedPyright 생략 및 무관 경로 `checkout-index` 생략, `TestStagedPathClassification`/훅 테스트 및 `docs/architecture.md`/`docs/policy/validation.md` 동기화 (`8,317` 테스트, 트리 `41d8bfafed` 통과) |
| 2026-12-16 | `1단계 정기 리뷰` | `fb9d7ab` | `f2ee2da..9f507b3` 정기 통합 리뷰 지적 반영(`check_runner.py` `verified/` 저장 직전 지문 재확인/스킵 안내/미사용 `__all__` 제거, `check_verified.py` `--no-renames`/`D` 분류/비객체 JSON 방어/원자 저장, `--diff-filter=ACMRT`, `test_gui_settings_panels.py` 포커스 `skipTest` 제거 및 회귀 테스트, `8,324` 테스트, 트리 `20c59797a0` 통과) |
| 2026-12-16 | `2-1` | `7493555` | `check_runner.py` 응집 분리 `check_shards.py`(900줄 미만), Ruff/Hygiene 선행 게이트, `--fail-fast`/`check.ps1 -FailFast`, 취소 결과의 실패/장부/기록 제외, 감사 low 1건(`check_runner.py` 413-414 주석 문구) 미반영(`8,329` 테스트, 트리 `4a8cdeaead` 통과) |
| 2026-12-16 | `3-1` | `3f33d75` | `_gray_plane`/`_pgm_bytes` `lru_cache` 적용과 회귀 테스트 `TestFakePlaneCache`. 실측 절감 작음(runner 116.5초 -> 115.3초, service 63.3초 -> 60.8초), 3단계 목표는 미달이라 흐름 테스트 해상도 축소를 다음 단계로 넘김. 워커는 중단(`aborted`)으로 끝나 위반 1건은 `allow_with_violations`로 받음(`8,330` 테스트, 트리 `c93a2d66db` 통과) |
| 2026-12-16 | `2-2b` | `12f77ae` | `test_concurrency_and_encoder_settings_refresh_the_estimate_report` 간헐 실패 원인(벽시계 대기) 제거, 재평가를 같은 흐름에서 실행. 수정 전 주입 2회 중 2회 실패, 수정 후 반복 6회와 부하 6회 실패 0회. 원장 해결 기록 완료 (`8,330` 테스트, 트리 `59e1a3e1d7` 통과 기록) |
| 2026-12-16 | `2-3a` | `b6ec089` | `scripts/check_targets.py` 타깃 테스트 선택(자기 모듈, 미러, import 역추적, `src` 변경 시 `test_architecture`). 감사 지적 5건 수정 후 병합 (`8,365` 테스트, 트리 `072bb8afb8` 통과) |
| 2026-12-16 | `2-3b` | `4498ff4` | `scripts/check_docs_only.py` 문서 전용 판정과 `DOC_READING_TESTS` 계약 테스트. 계약 휴리스틱 과잉 매칭으로 `main` 검증이 실패해 `31869d0`에서 목록에 `test_check_targets`를 추가 (`8,365` 테스트, 트리 `072bb8afb8` 통과) |
| 2026-12-16 | `2-2a` | `6442ecd` | `check.ps1 -RerunFailed`(`--rerun-failed`)는 직전 `last.log`의 실패 정적 단계와 테스트 id 또는 모듈만 다시 실행하고, `verified/`와 간헐 실패 원장을 쓰지 않음. 선택할 수 없는 실패 구역은 종료 코드 1로 중단, 끝 표식이 없는 잘린 로그는 거부. 감사 지적 3건 수정 후 병합 (`8,387` 테스트, 트리 `a6688c7810` 통과) |
| 2026-12-16 | `2-3c` | `190539d` | `check.ps1 -Quick`(`--quick`) 워커 빠른 검사 연결: 변경 파일 타깃 테스트, 문서 전용 판정, 위생 검사와 Ruff, 검증 기록과 원장 미기록, 실제 FFmpeg 제외. 삭제 파일의 BasedPyright 대상 제외와 Git 실패 시 종료 코드 1 보정 후 병합. 브리지 `integrationCheck`를 `-Quick`으로 전환(저장소 밖 설정). `docs/review.md` 7.3절과 `AGENTS.md` 7.2절 갱신 (`8,409` 테스트, 트리 `0ac7b4e9d7` 통과) |
| 2026-12-16 | `3-2` | `6a55cc8` | 설정 대화상자 읽기 전용 테스트를 클래스 수준 공유 창으로 바꾸고 되돌리기 테스트 생성 비용 축소. 단언과 테스트 수 동일 (`8,365` 테스트, 트리 `2295633edf` 통과) |
| 2026-12-16 | `3-3` | `c39f4b5` | 기준(전체 시간/샤드 수 x 0.5, 최소 30초)을 넘는 모듈을 클래스, 메서드 단위로 재귀 분할해 샤드 배분. 클래스 수준 픽스처 클래스는 나누지 않음. 감사 low 1건(분할 전 옛 모듈 시간 기록 잔존)을 같은 브랜치에서 수정하고 medium 1건은 상속 테스트 누락이 아님을 확인해 기각(human-check). 하위 에이전트 감사(200줄 이하) 결함 없음. `main` 전체 실행 벽시계 195.2초(테스트 191.0초), 목표 150초 미달, `2-2c`에서 이어 측정 (`8,424` 테스트, 트리 `9267ade477` 통과) |
| 2026-12-16 | `3-1` 후속 | `3cbc699` | 흐름 테스트의 4K 픽셀 스캔을 경량 대역으로 대체(실행기 13개, 서비스 20개). 단언, 해상도, 가짜 프레임 크기 무변경, 픽셀 경로 테스트는 실제 스캔 유지. 감사 결함 없음. `main` 벽시계 148.3초(테스트 145.1초), 3단계 목표 150초 이하 달성 (`8,429` 테스트, 트리 `0850ec7857` 통과) |
| 2026-12-16 | `4-1` 1단계 | (측정만, 커밋 없음) | 현행 3.10 `.venv`, 모듈 `tests.gui.table.test_gui_table`을 커버리지 없이와 있음으로 번갈아 3회 측정. 커버리지 비용 약 3.7%(실행 간 편차 큼). 기준 15% 미만이라 3.12 전환 미실행(no-go). 측정 방식은 프로세스 밖 `coverage run`이 테스트 샌드박스에 막혀 프로세스 안 `coverage` API로 대체 |
| 2026-12-16 | `2-2c` | (측정만, 커밋 없음) | `main` 단독 실측. 10샤드 기준선 195.2초(1차)와 178.1초(2차, 트리 `ddfe3d8ac0` 통과). 20샤드(`SHARD_CORE_DIVISOR` 1) 168.7초와 175.5초는 기대값 테스트 2건 실패 상태로 측정(변경 미채택). 차이가 기준선 편차 안이라 샤드 수는 현행 유지. `PYRIGHT_THREADS`와 GUI 샤드 분리는 범위에서 제외(BasedPyright는 임계 경로 밖, 만성 GUI 실패는 `2-2b`로 해소). 20샤드 실행에서 GUI 간헐 실패가 각 1건 있었음 |

---

## 부록. 개정 이력

| 판 | 날짜 | 변경 요약 |
|---|---|---|
| 1판 | 2026-12-16 | 초안 작성(`0651f75` 실측 기준, 스마트 `pre-commit`, 워커 2단 검증 주기, `check.ps1` 실패 루프 단축, 테스트 병목 해소, 런타임 고속화 4단계 구성) |
| 2판 | 2026-12-16 | `V1~V7` 사용자 승인 반영(2.1절 승인 표 기록, 상태 `deciding` -> `hold`) |
| 3판 | 2026-12-16 | `V8`(문서 경량 검증) 승인 반영, `3-1`을 캐시 적용으로 좁혀 선행화, `2-2`에 만성 간헐 실패 해소 추가, `2-3` 타깃 선택을 import 역추적으로 구체화, 3단계 수용 기준 수치화, 현황 수치 갱신 |
| 4판 | 2026-12-16 | 병렬 실행용 단계 분할(`2-2a`\~`c`, `2-3a`\~`c`, `3-2`/`3-3`), 소유 경로와 묶음 순서, 병렬 작업 규칙(0절 5항) 추가 |

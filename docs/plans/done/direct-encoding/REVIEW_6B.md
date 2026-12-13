# `video_scripts` 6단계 구현계획서 대조 검토 계획서

> 상태(2026-12-12 완료, `docs/plans/done/direct-encoding/` 보관): `6b` 점검과 수정 병합은 2026-12-03 종료(9.3.1절), 후속 `E0`~`E5`와 `U4`까지 모두 마감됨 | 작성 기준일: 2026-11-30 (`main` `ce83dc4` 기준). 세션마다 시작할 때의 `HEAD`를 기록판에 적고 그 커밋의 파일만 읽음 | 역할: 큐 에이전트가 지휘하고 점검 하위 에이전트가 읽기 전용으로 대조함(0.1절). 점검 하위 에이전트는 브리지 큐, 워커, 병합, 코드 수정에 관여하지 않음

---

## 0. 지휘 방법

이 문서는 지휘하는 에이전트가 범위를 새로 정하지 않고 그대로 돌리도록 씀. 각 세션의 범위, 읽을 파일, 확인 항목, 보고 양식이 모두 여기 있음.

### 0.1 역할과 띄우는 법

- 사용자는 세션 하나만 띄움. 그 세션이 **큐 에이전트**이며 `REVIEW.md`의 "검토 담당", `docs/plans/done/video-engineering-policy/PLAN.md`의 "지휘 에이전트"와 같음
- 읽기 전용 점검은 세션 ID 하나마다 **점검 하위 에이전트**에 맡김. 기본 절차는 **수동**이며, 사용자가 원하면 세션마다 자동을 선택할 수 있음
  - 수동(기본): 큐 에이전트가 다음 세션의 0.3절 지시문을 실제 값으로 채워 채팅으로 주고, 사용자가 원하는 에이전트(Claude가 아니어도 됨)의 새 대화에 붙여 넣어 실행함. 특정 세션을 지정하려면 "`<세션 ID>` 지시문 줘"라고 하면 됨
  - 자동(선택): 사용자가 자동 실행을 요청한 세션만 큐 에이전트가 Agent 도구로 띄움(종류 `general-purpose`, 백그라운드). Explore와 Plan 종류는 보고서 파일을 쓸 수 없어 쓰지 않음
- 사용자 지시(2026-12-01): 6B 점검은 **수동 실행이 기본 절차**임. 큐 에이전트는 점검 하위 에이전트를 자동으로 띄우지 않고 다음 세션의 0.3절 지시문을 채워 사용자에게 제공하며, 모델 등급은 아래 표를 따름
- 브리지 워커는 점검에 쓰지 않음(제한 시간 40분 안에 모듈 20~30개를 읽지 못하고, 근거 없는 `PASS` 위험이 큼)

| 일 | 담당 | 쓰는 것 |
| --- | --- | --- |
| 점검 세션 20회(`X1`~`X3`는 a, b로, `X4`는 a~c로 나눔) | 점검 하위 에이전트 | 0.3절 지시문 |
| 결함 확정, 기록판, 핸드오프 | 큐 에이전트 | 0.4절 |
| `E2E-0` 측정 스크립트 | 브리지 워커 1회 | 8.1절 카드 |
| `E2E-1` 실행 검증 | 큐 에이전트 | 8.2절 절차 |
| 결함 수정 | 브리지 워커(`mode: fix`) | 2.7절 핸드오프 양식 |
| `6b-1`, `6b-2` | 브리지 워커 | 9절 카드 |
| `6b-3`, 메타 문서 | 큐 에이전트 | 9.3절 |

세션별 모델과 에포트 기준. 기본인 수동 방식에서는 같은 줄의 Opus를 그 도구의 최상위 추론 모델, Sonnet을 그다음 등급에 대응시키고, 자동 방식에서는 표의 모델과 에포트를 그대로 씀

| 대상 | 모델 | 에포트 | 이유 |
| --- | --- | --- | --- |
| 큐 에이전트(사용자가 띄움) | Opus | high | 감사 지적 기각, 병합, 멈춤 판단. 큐 루프만 돌 때는 Sonnet high도 되나 결함 확정과 사용자 질문 준비는 Opus |
| `P2`, `P3-A`, `P4-A`, `P5-A`, `P5-B`, `P6-A` | Opus | high | 비파괴 불변식, 결과 배치, 수식, 상수, 캐시 무효화 대조 |
| `P3-B`, `P4-B`, `P5-C`, `P6-B`, `X2-a`, `X2-b`, `X3-a`, `X3-b`, `X4-a`, `X4-b`, `X4-c` | Sonnet | high | GUI 계약과 목록형 확인. 빠짐없이 읽는 것이 중요 |
| `P1`, `X1-a`, `X1-b` | Sonnet | medium | 심볼 검색과 왕복 확인 위주 |

- Haiku는 근거 없는 `PASS` 위험 때문에, max는 비용과 시간 초과 전례(`REVIEW.md` 7.2절) 때문에 쓰지 않음
- 동시에 띄우는 점검 하위 에이전트는 2개까지. 같은 파일을 고치는 브리지 작업이 실행 중이면 그 파일이 든 세션은 병합 뒤로 미룸(`tasks.md`의 `allowed_paths`로 확인)
- 큐 파일, 사람 확인 항목, 병합은 큐 에이전트의 일. 점검 하위 에이전트는 보고서 파일만 씀

### 0.2 지금 할 세션 찾기

1. 7절 기록판에서 상태가 `대기`이고 `queue/refs/review-6b/<세션 ID>.md` 보고서가 아직 없는 첫 줄(3절 표의 순서, `X1`~`X3`는 a 다음 b)
2. 그 세션의 대상 파일이 실행 중인 브리지 작업의 `allowed_paths`에 들면 건너뛰고 다음 줄
3. 트랙 B(`P3-B` 이후)는 `docs/plans/done/direct-encoding/PLAN.md` 13.5절 순서 4(`E0-B`)가 병합된 뒤에만 시작. 트랙 A의 `P3-A`, `P5-B`, `P6-A`도 `D1`, `D2`, `E0-B`가 고치는 파일(`encode_plan.py`, `encode_job.py`, `sample_tuner_service.py`와 호환성 기준 코드)을 읽으므로 `E0-B` 병합 뒤로 미룸. 그러면 호환성 기준 항목(`P5B-06`, `P6A-04`의 일부)이 `EVOLVED`로 바로 정리되고 읽기도 한 번으로 끝남. 그 전에는 `P1`, `P2`, `P4-A`, `P5-A`, `X1-a`, `X1-b`만 진행
4. 모든 읽기 전용 세션이 끝나면 `E2E-0` -> `E2E-1` -> `6b-3`

### 0.3 점검 하위 에이전트 지시문(`<>`만 채움)

- 수동(기본): 큐 에이전트가 `<>`를 모두 실제 값(저장소와 브리지 폴더의 절대 경로 포함)으로 채운 전문을 채팅으로 사용자에게 주고, 사용자가 원하는 도구의 새 대화에 그대로 붙여 넣음. 채운 경로는 이 문서에 적지 않음
- 수동 방식에서 도구가 저장소 밖에 쓸 수 없으면 지시문 4번 대신 보고서 전문을 답으로 내고, 사용자가 그 답을 큐 에이전트에게 붙여 넣으면 큐 에이전트가 보고서 파일로 저장함
- 자동(선택, 사용자 요청 시): Agent 도구의 prompt로 씀. `subagent_type: general-purpose`, `model`과 `effort`는 0.1절 표, `description`은 `6B <세션 ID> 점검`, 백그라운드 실행

```
video_scripts 저장소(<저장소 경로>)의 읽기 전용 점검 세션 <세션 ID>를 맡습니다. 시작 HEAD는 <hash>입니다.
0. 이 대화에는 다른 맥락이 없습니다. 필요한 규칙과 범위는 아래 파일에 모두 있으니 추측하지 말고 읽습니다.
1. AGENTS.md, docs/plans/done/direct-encoding/REVIEW_6B.md 2절(판정 태그, 절차, 실행 규칙), 2.7절(보고서 양식)과 <세션 절 번호>절을 읽습니다.
2. <hash> 커밋의 파일만 읽습니다. 저장소 파일, 큐, 설정을 고치지 않고, 커밋, check.ps1, 앱 실행, 워커 시작, 하위 에이전트 시작을 하지 않습니다. 쓰는 파일은 보고서 하나뿐입니다.
3. 체크리스트 ID마다 판정 태그 하나와 근거(파일:줄, 테스트 이름)를 적습니다. 근거를 찾지 못하면 PASS로 적지 않고 "미확인"으로 적습니다.
4. 지적은 확인하는 즉시 보고서 파일 <브리지 폴더>/queue/refs/review-6b/<세션 ID>.md에 덧붙입니다.
5. 끝나면 보고서 끝에 "열지 않은 파일" 표와 건수 요약을 적고, 최종 답에는 보고서 경로, 건수, high/medium 목록만 씁니다.
```

### 0.4 점검이 끝난 뒤 큐 에이전트가 할 일

1. 수동 방식은 사용자의 "끝남" 한마디나 답 붙여넣기(자동 방식은 완료 알림)를 받으면 보고서가 2.7절 양식을 지켰는지 봄. 수동 방식에서 보고서가 답으로만 왔으면 파일로 저장하고 기록판에 "수동, <도구 이름>"을 적음. "열지 않은 파일" 표가 없거나 `PASS`에 근거가 없으면 그 ID만 다시 맡김
2. `high`, `medium` 지적은 큐 에이전트가 코드를 직접 읽어 확정하고, 확정한 것만 수정 큐 항목으로 넣음(`worker-brief` 스킬)
3. 7절 기록판에 시작 HEAD, 건수, 보고서 경로를 적음(메타 문서라 커밋은 사용자의 "커밋" 뒤에 모아서)
4. 같은 결함이 이미 넘어갔으면 ID만 참조(2.5절)

### 0.5 멈추는 조건

- `high` 확정(원본 손실, 이중 처리, 크래시, 잘못된 결과 배치): 다른 세션을 멈추지 않지만 그 수정이 병합될 때까지 `E2E-1`을 시작하지 않음
- 점검 하위 에이전트가 보고서 밖 파일을 고침: `git status`로 확인하고, 변경이 있으면 되돌리지 말고 사용자에게 보고
- 체크리스트 전제가 코드와 다름(심볼이 없음): 그 ID만 `DOC_DRIFT`로 적고 계속

---

## 1. 검토 목적, 역할 경계 및 기준선

### 1.1 목적과 역할 경계

- **목적**: 직접 인코딩 구현계획서(1단계 ~ 6단계, 결정 1 ~ 34)의 요구 사항, 도메인 불변식, 실측 확정 상수, 수용 기준이 실제 코드(`src/`)와 테스트(`tests/`), 사용자 노출 문구(`TERMINOLOGY.md`, F1 도움말)에 누락이나 모순 없이 반영되었는지 단계별로 검증함.
- **역할 경계**:
  - 이 검토는 **읽기 전용**으로 수행하며, 브리지 큐(`tasks.md`, `queue/`, `checks/`), 구현 워커 구동, 브랜치 병합, 제품 코드 수정은 큐 에이전트가 담당함(단, `E2E-1` 실행 검증의 임시 폴더 인코딩은 2.5절 예외 적용).
  - 발견한 코드 결함은 큐 에이전트가 즉시 수정 큐 브리프로 옮길 수 있는 표준 형식(심각도, `파일:줄`, 재현 근거, 기대 동작)으로 정리함.
  - 문서 노후 항목은 최종 메타 문서 커밋 후보 목록으로 누적함.

### 1.2 기준선 스냅샷 (`97bad47` 측정, 착수 시 스크립트 출력이 기준)

- **코드 규모**: `src/` 342개 모듈(패키지 초기화 파일 제외, 약 98,000줄), `tests/` 대응 테스트 스위트.
- **구현 현황**: 1 ~ 4단계, 5단계(`5f`, `5a`, `5b`, `5c`, `5d-1` ~ `5d-6`, `5e`), 6단계 `6a`와 `6b` 1차 F1 갱신(`5db49e8`)까지 `main` 병합 완료. 이 문장은 계획 수립 시점(2026-11-30)의 기록이며 `6b` 최종 점검은 2026-12-03에 끝남(9.3절 종료 기록).
- **모듈 크기 현황** (`scripts/verify_module_size.py`):
  - 하드 상한(1000줄) 초과 0건, 소프트 상한(500줄) 초과 보고 66건.
  - 1000줄 경계 임박 5건: [`video_preview_window.py`](../../../../src/gui/preview/video_preview_window.py) (**1000줄, 여유 0**), [`table_model.py`](../../../../src/gui/table/table_model.py) (**1000줄, 여유 0**), [`video_table_view.py`](../../../../src/gui/table/video_table_view.py) (999줄), `settings_dialog.py` (996줄), `help_concepts_page.py` (992줄).
  - 화이트리스트 20% 초과 경고 2건: [`config.py`](../../../../src/core/config.py) (836줄 / 기록 644줄), [`glossary_data.py`](../../../../src/gui/help/glossary_data.py) (744줄 / 기록 530줄).
- **테스트 대응 예외 현황** ([`test_coverage_exceptions.json`](../../../../scripts/test_coverage_exceptions.json)):
  - 기준선 234건 -> 잔여 **104건** (`modules_without_test` 51건, `unexecuted_functions` 52건, `nondeterministic_functions` 1건).

### 1.3 기준 문서 5종 역할

| 문서 | 대조 시 역할 |
| --- | --- |
| [`docs/plans/done/direct-encoding/PLAN.md`](PLAN.md) | 활성 결정(4, 5, 6, 8, 22, 25, 27), 아키텍처/인코더 표/데이터 형식(4절), 1/2/`5d`/6단계 명세(5절), 수용 기준(6절), 결정 요약 표(8절), 유효 규칙과 열린 항목(13.2, 13.4절) |
| [`docs/plans/done/direct-encoding/HISTORY.md`](HISTORY.md) | 완료 결정 원문(결정 1 ~ 3, 7, 9 ~ 21, 23, 24, 26, 28 ~ 34), 3단계/4단계/5단계 완료 하위 단계 명세(5.3 ~ 5.5절), 용어 승인 기록(11절) |
| [`docs/plans/done/direct-encoding/MEASUREMENTS.md`](MEASUREMENTS.md) | 12.1 ~ 12.27절 실측 수치와 확정 상수 근거 (`K`, 크기 보정 계수, VMAF/SSIM 경계, 평탄 여백, 5d-1 스케일러/연속축소/10비트/AV1/레벨 6.2) |
| [`TERMINOLOGY.md`](../../../../docs/terminology/README.md) | 사용자 노출 문구, 열 이름, 표 값, 결과 사유, 금지어, 폭별 표기(BR/KF) 단일 기준 |
| [`ARCHITECTURE.md`](../../../../ARCHITECTURE.md) / [`AGENTS.md`](../../../../AGENTS.md) | 3계층 단방향 의존성, 패키지 배치, 5절 도메인 불변식, 정적/테스트/위생 규칙 |

---

## 2. 검토 방법론 및 판정 기준

### 2.1 판정 태그 (6종)

모든 체크리스트 항목은 아래 6가지 중 하나로 판정하며, 추정 없이 실제 코드 `파일:줄`과 테스트 이름을 근거로 적음.

| 태그 | 의미 | 후속 조치 |
| --- | --- | --- |
| `PASS` | 계획서 요구/불변식/상수와 실제 코드, 테스트가 일치 | 근거(`파일:줄`, 테스트명) 기록 후 종결 |
| `DEFECT` | 계획서 요구 누락, 수식/상수 불일치, 불변식 위반, 논리 버그 (`high` / `medium` / `low`) | 큐 에이전트용 결함 핸드오프 목록에 등록 |
| `EVOLVED` | 앞단계 명세가 뒷단계의 승인된 결정으로 의도적 교체/확장됨 | 뒷단계 세션 체크리스트로 검증 책임 이관 |
| `DOC_DRIFT` | 코드는 최신 승인 방향대로 정상 동작하나 계획서/도움말/문서가 낡음 | 메타 문서 또는 `6b` F1 갱신 목록에 등록 |
| `POLICY_PENDING` | 코드는 현재 계획과 맞지만 `docs/plans/done/video-engineering-policy/PLAN.md`가 바꾸거나 없앨 예정인 항목 | 현재 동작의 안전(원본 보존, 오류, 크래시)만 확인하고 수치와 문구는 깊이 대조하지 않음(2.4절) |
| `MANUAL_CHECK` | 실제 FFmpeg/NVENC/VR 기기, 휴지통/전원, 라이트/다크 육안 등 코드만으로 판정 불가 | 실기 확인 체크리스트에 모아 사용자에게 보고 |

### 2.2 앞단계 -> 뒷단계 진화 매핑표 (오탐 방지 기준)

1 ~ 4단계 명세 중 5 ~ 6단계에서 의도적으로 교체된 항목은 앞단계 검토 시 `EVOLVED`로 표시하고 최종 구현 단계에서 검증함.

| 원래 명세 (단계/결정) | 진화된 최종 형태 (검증 세션) |
| --- | --- |
| 2단계 초기값 `K=6.0`, `+4.0` 고정 보호 품질값 (결정 2, 4) | 4단계 인코더별 실측 `K`/크기 보정(`P4-A`), 5단계 연속 보호 품질값 식(`P5-B`) |
| 3단계 고정 8규격 + 16:9 박스 + 고정 `-maxrate` (결정 5, 6) | 5단계 연속 배율 + `최대 해상도 기준` 3모드 + 일반화 `-maxrate` + 방안 B 0초 상향(`P5-B`) |
| 3단계 8-bit `main` 고정, H.264/HEVC 4종 활성, `-level:v auto` 고정 (결정 22, 25, 27) | 5단계 10-bit SDR 유지(`p010le`/`yuv420p10le`/`main10`), AV1 2종 시험 기반 활성(레벨 호환성 설정은 `E0-B`에서 제거, `auto` 고정)(`P5-B`) |
| 3단계 커밋 4 `+use_metadata_tags` 표식 및 MP4 커버 제외 (결정 9) | 3단계 커밋 4b `Xtra`/`KEYWORDS` 3단계 기록 + 이력 + 커버 유지(결정 28, `P3-A`) |
| 3단계 커밋 5 별도 진행 창 + 기존 설정 탭 (결정 23, 24) | 5단계 `5c-4` 단일 통합 인코딩 창(요약/진행/결과 3탭), `5c-5` 5범주 환경 설정(`P5-C`) |
| 4단계 `4b`/`4d` 9구간 전체 `blackdetect`/`cropdetect` + 후보 표시만 (결정 19, 20) | 5단계 `5a` PyAV 9지점 키프레임/적응형 `split` SSIM, `5b` 4면 비대칭 크롭/평탄 여백/보류, `5c` 축소 후보 기본 자동 반영(`P5-A`, `P5-C`) |
| 4단계 `4e` 별도 화질 비교 창 + PNG 임시 파일 추출 (결정 34) | 5단계 `5f` 미리 보기 창 단일 OS 창 통합 + PyAV 메모리 디코더 + BMP/`split` 폴백(`P5-C`) |

### 2.3 세션별 표준 검토 절차

1. **체크리스트 고정**: 해당 세션의 계획서 절, 결정 원문, 실측 상수 표를 먼저 읽고 체크리스트 항목을 확정.
2. **소스 정독**: 대상 `src/` 모듈의 진입점, 상수, 분기 조건, 예외 처리, 호출처를 직접 읽고 줄 번호 기록.
3. **테스트 대조**: 대응 `tests/` 모듈의 테스트 이름과 단언 범위를 확인(핵심 경계값/회귀 테스트가 비어 있으면 `low`/`medium` 보강 제안).
4. **보고서 작성(2.7절 양식)**: 판정표(전체 체크리스트 ID의 태그, 근거 `파일:줄`, 대응 테스트), 코드 결함(`DEFECT`, 심각도/위치/현상/근거/기대 동작/재현 테스트 조건), 문서 노후(`DOC_DRIFT`), 실기 확인(`MANUAL_CHECK`), 열지 않은 파일, 건수 요약을 2.7절 양식에 맞춰 기록.

### 2.4 정책 전환과 겹치는 항목(`POLICY_PENDING`)

곧 바뀔 값을 샤나 기준으로 정밀 대조하는 낭비를 막고, 전환 뒤에도 남는 안전 규칙은 빠뜨리지 않기 위한 표.

| 체크리스트 | 줄이는 것 | 그래도 확인하는 것 |
| --- | --- | --- |
| `P3A-03` | 샤나 기본 디코딩 구성의 근거 | CPU 1회 재시도, 취소 중 재시도 금지, 인터레이스 건너뜀 |
| `P4A-01`, `P2-03` | 상수 값의 최적성 | 같은 상수를 판정, 예측, 인코딩이 함께 쓰는지(기준 정의 하나) |
| `P5B-01`, `P5B-03` | 규격 상한과 연속 배율의 적정성 | 겹침 우선순위, 표시 값과 실제 명령 값의 일치 |
| `P5B-06` | 레벨 6.2 보정의 정확도 | 실패, 취소 때 기준 품질값으로 끝나는지 |
| `P6A-03` | 원본 채택 때의 최대 비트레이트 값 | 이어 하기에서 같은 비교를 반복하지 않는지 |

### 2.5 실행 규칙

- 보고서는 브리지 `queue/refs/review-6b/<세션 ID>.md`에 하나씩 쓰고, 지적은 확인 즉시 적음(중단되어도 남게). 이 문서의 7절 기록판에는 건수와 경로만 적음
- 읽기 전용: 워커 시작, 큐, 병합, 코드와 문서 수정, 커밋, `check.ps1`, 실제 앱 실행 금지. 대상 파일을 고치는 브리지 작업이 있으면 그 파일은 병합 뒤로 미루고 기록판에 적음
- 예외 `E2E-1`: 검토 담당이 직접 인코딩을 실행함. 입력은 합성 영상과 `_ref/clips` 사본, 출력과 작업 DB, 설정은 임시 폴더만 쓰고, 실제 `data/*`와 원본 변경, 제품 코드와 문서 수정, 큐, 병합, 커밋 금지는 똑같이 적용
- 심각도: `high`(원본 손실, 이중 처리, 크래시, 잘못된 결과 배치), `medium`(잘못된 판정이나 표시, 설정 무시, 캐시 오재사용), `low`(문구, 중복, 테스트 공백)
- 확정: 검토 담당이 코드를 직접 읽어 확정한 `DEFECT`만 수정 큐로 보냄. `high`는 즉시, `medium`은 트랙이 끝날 때 영역별 묶음, `low`는 `TODO.md` 후보
- 앞 세션에서 나온 결함이 뒤 세션에서 다시 나오면 ID만 참조

### 2.6 `6b` 완료 조건

1. 전 세션 보고서가 있고 `high` 0건, `medium` 0건(또는 사용자가 보류를 승인)
2. `E2E-1`(실행 검증, 8.2절) 통과
3. 정기 리뷰 미리뷰 구간이 3.1절대로 정리됨
4. `F1` 도움말에 현재 동작과 다른 문장 0건(전환 뒤 바뀔 수식의 상세 보강은 `E5`로 미룸)
5. 사람 확인 항목의 변경 요청이 모두 처리됨(병합 또는 큐 항목)
6. 깨끗한 `main`에서 `check.ps1` 통과, 트리 해시 기록, 메타 문서 커밋(사용자 "커밋" 뒤)

### 2.7 보고서 양식과 증거 요건

- 파일: 브리지 `queue/refs/review-6b/<세션 ID>.md`. 세션 하나에 하나
- 증거: `PASS`는 구현 `파일:줄`과 그 동작을 단언하는 테스트 이름이 **둘 다** 있어야 함. 테스트가 없으면 `PASS`가 아니라 `DEFECT low`(테스트 공백). 줄 번호는 시작 HEAD 기준
- 심각도 예: `high` 보관 폴더의 기존 파일을 덮어씀, 원본 교체가 사후 게이트 전에 일어남, 재처리 방지 태그가 있는 결과가 다시 대상이 됨 / `medium` 설정이 저장은 되나 실행에 반영되지 않음, 캐시가 다른 설정의 결과를 재사용함, 표시 값과 명령 값이 다름 / `low` 문구, 중복 코드, 테스트 공백, 낡은 주석

```
# <세션 ID> 검토 보고(시작 HEAD <hash>, <날짜>)

## 1. 판정표
| ID | 태그 | 근거(파일:줄) | 테스트 | 메모 |

## 2. 결함
### [<심각도>] <세션 ID>-D<번호> <한 줄 제목>
- 위치: <파일:줄>
- 현상: <앱에서 무엇이 잘못되는가>
- 근거: <읽은 코드 흐름, 호출 순서>
- 기대 동작: <계획서 절 또는 AGENTS.md 절>
- 재현 테스트 조건: <입력과 기대 결과>

## 3. 문서 노후
| 문서 | 위치 | 낡은 내용 | 정정 방향 |

## 4. 실기 확인
| 항목 | 이유 | 확인 방법 |

## 5. 열지 않은 파일
| 파일 | 이유(범위 밖, 실행 중 작업이 고치는 중 등) |

## 6. 요약
PASS n / DEFECT high n, medium n, low n / EVOLVED n / DOC_DRIFT n / POLICY_PENDING n / MANUAL_CHECK n / 미확인 n
```

- 핸드오프(큐 에이전트가 수정 큐 항목을 만들 때): 결함 절을 그대로 쓰고, 머리말 후보로 `allowed_paths`(지적 파일과 대응 테스트)와 `allow_gui`(GUI 파일이면 true)를 덧붙임. 브리프 본문은 큐 에이전트가 `worker-brief` 스킬로 영어로 씀

---

## 3. 전체 검토 로드맵 (21개 세션: 계획서 대조 11, 추가 범위 9(`X1`~`X3`를 a, b로, `X4`를 a~c로 나눔), 실행 검증 1)

다른 에이전트가 브리지 큐에서 GUI/설정/F1 도움말(`src/gui/settings/**`, `src/gui/dialogs/exception_rules_dialog.py`, `src/gui/widgets/path_autocomplete.py`, `src/gui/preview/**`, `src/gui/help/**`)을 수정 중이므로, **트랙 A(안정된 코어/서비스 1 ~ 6단계)**를 먼저 완주하고 **트랙 B(GUI/F1/메타 문서)**를 이어서 진행하는 순서를 권장함.

```mermaid
flowchart LR
    subgraph TrackA["트랙 A: 코어 및 서비스 안정 영역 (1~6단계)"]
        direction LR
        P1["P1: 1단계 분류 제거"] --> P2["P2: 2단계 판정 모델"]
        P2 --> P3A["P3-A: 3단계 실행/불변식"]
        P3A --> P4A["P4-A: 4단계 상수/측정/예측"]
        P4A --> P5A["P5-A: 5a/5b 고속화/크롭"]
        P5A --> P5B["P5-B: 5d/5e 화질/명령"]
        P5B --> P6A["P6-A: 6a 정밀 결정"]
        P6A --> X1["X1: 기반과 저장"]
    end
    subgraph TrackB["트랙 B: GUI, F1 도움말, 최종 문서"]
        direction LR
        P3B["P3-B: 3단계 GUI/설정/갱신"] --> P4B["P4-B: 4단계 분석/비교 GUI"]
        P4B --> P5C["P5-C: 5c/5f UX/비교통합"]
        P5C --> X2["X2: 앱 틀과 컨트롤러"] --> X3["X3: 위젯, 스타일, 진단"]
        X3 --> P6B["P6-B: 6b F1/용어/최종점검"] --> E2E["E2E-1: 실행 검증"]
    end
    X1 --> P3B
```

| 순서(권장) | 세션 ID | 페이즈 | 핵심 영역 | 관련 결정 | 예상 소요 | 상태 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | **P1** | 1단계 | 분류 실행 경로 제거, 스캔 제외, 불변식 문구 | 결정 1, 21 | 10 ~ 15분 | [x] |
| 2 | **P2** | 2단계 | 판정 모델, 기준 품질, 용량 추정, 예외 규칙 | 결정 2, 3, 4 | 15 ~ 20분 | [x] |
| 3 | **P3-A** | 3단계(코어/서비스) | 직접 인코딩 실행, 게이트, 배치, 태그/이력, 조기중단, KF 탐색, 캐시/잠금 | 결정 7 ~ 11, 14 ~ 17, 22, 24, 28, 29 A, 30, 31, 33 | 30 ~ 35분 | [x] |
| 4 | **P4-A** | 4단계(코어/서비스) | 4a 실측 상수 대조, 공통 샘플 부품, 화질 분석 코어/캐시, 결정 29 B 예측 | 결정 19, 20, 27, 29 B/C | 25 ~ 30분 | [x] |
| 5 | **P5-A** | 5단계(`5a`, `5b`) | 화질 분석 3모드 고속화, PyAV 9지점, 평탄 여백/보류, 4면 자동 크롭 | 결정 19, 20, 27 / 5.7절 | 25 ~ 30분 | [x] |
| 6 | **P5-B** | 5단계(`5d`, `5e`) | 방안 A+B, 연속 축소, 최대 해상도 기준, 10비트 SDR, AV1, 호환성 기준, FFmpeg 명령 | 결정 4, 5, 6, 8, 22, 25, 27 | 30 ~ 35분 | [x] |
| 7 | **P6-A** | 6단계(`6a`) | 품질값 정밀 결정 정책, 이진 탐색, 축소 비교, 정밀 결정 캐시 | 결정 18 | 20 ~ 25분 | [x] |
| 8 | **X1** | 추가(코어/서비스) | 기반 모듈, 설정, 저장, 분석과 배치 기록(3.1절) | 5절 불변식 | 2회로 나눔 | [x] |
| 9 | **P3-B** | 3단계(GUI) | 인코딩 설정/진행 창 계약, 종료/재개/교체 확인, 외부 변경 갱신 | 결정 11, 16, 17, 23, 24, 32 | 25 ~ 30분 | [x] |
| 10 | **P4-B** | 4단계(GUI) | 화질 분석 3열/CSV/VR 토글, 화질 비교 뷰어 기본 계약 | 결정 19, 20, 27, 34 | 20 ~ 25분 | [x] |
| 11 | **P5-C** | 5단계(`5c`, `5f`) | 축소 자동 반영 UX, 5범주 설정, 단일 인코딩 창, 데이터 정리, 미리 보기-비교 통합 | 결정 5, 19, 20, 23, 28, 34 | 30 ~ 35분 | [x] |
| 12 | **X2** | 추가(GUI) | 앱 틀, 컨트롤러, 메뉴(3.1절) | 2절 런타임 안전 | 2회로 나눔 | [x] |
| 13 | **X3** | 추가(GUI) | 위젯, 스타일, 진단(3.1절) | 3절 UI, 6절 위생 | 2회로 나눔 | [x] |
| 14 | **P6-B** | 6단계(`6b`) | F1 도움말 4개 탭, 동기화 테스트, 용어/CUI/노트북, 메타 문서/품질 최종 점검 | 결정 12, 13 / 5.6, 6.1 ~ 6.2절 | 30 ~ 40분 | [x] |
| 15 | **E2E-1** | 실행 검증 | 게이트 목적 4종 x 결과 정책 3종, 이름 충돌 4종, 디스크 부족, 중단과 재개, 원본 무변경(8절. 선행 `E2E-0`) | 5절 불변식 | 60분 | [x] |

> [!TIP]
> 페이즈 순차 진행(`P1 -> P2 -> P3-A -> P3-B -> P4-A -> P4-B -> P5-A -> P5-B -> P5-C -> P6-A -> X1 -> X2 -> X3 -> P6-B -> E2E-1`)을 원하면 같은 체크리스트를 그대로 순차 적용하며, 트랙 B 구간에는 대조 시점의 `HEAD` 커밋 해시를 명시함.

---

### 3.1 추가 범위(`X1`~`X3`)와 실행 검증(`E2E-1`)

계획서 대조 11개 세션은 계획서 항목 기준이라, 이름이나 폴더로 지정되지 않은 모듈이 **128개(약 31,500줄, 전체의 약 3분의 1)** 남음. 이를 빈틈없이 덮기 위해 추가 범위 3개 세션(`X1`~`X3`)과 정적 대조로 잡을 수 없는 동작을 확인하는 실행 검증(`E2E-1`)을 함께 편성함.

| 순서 | 세션 ID | 범위 | 핵심 확인 | 분할 |
| --- | --- | --- | --- | --- |
| 트랙 A 끝 | **X1** 기반과 저장(4.7절) | `core` 직속, `core/analysis` 나머지, `core/settings`, `core/encode`의 진행/요약/배치 기록, `service` 직속과 `service/encode` 나머지(`analysis_probe`, `classifier_service`, `designations_backup`, `analysis_work_records` 등) | DB 동시 접근과 연결 닫기, 손상 보존, 설정 왕복과 잘못된 값 정규화, 되돌리기 기록, 내용 식별 키, 취소 이벤트 | `core` / `service` 2회 |
| 트랙 B | **X2** 앱 틀과 컨트롤러(4.7절) | `gui` 직속, `gui/controllers`, `gui/menus` | 워커와 Qt 객체 경계, 창 종료 순서, `QThread` 취소와 대기, 실행 중 설정 변경, 신호 중복 연결, 실패 때 버튼 상태 복구 | 직속과 메뉴 / 컨트롤러 2회 |
| 트랙 B | **X3** 위젯과 스타일, 진단(4.7절) | `gui/widgets`, `gui/styles`, `core/diagnostics` | 하드코딩 색, 임시 문구, 접근성 이름, 키보드 경로, 로그에 개인 경로나 파일 이름이 남는 범위 | 위젯 / 나머지 2회 |
| 트랙 B(사용자 결정 2026-12-02) | **X4** `gui` 하위 패키지 보조 모듈(4.7절) | `P5-C`가 열지 않은 소스 103개(`gui/table` 40, `gui/dialogs` 32, `gui/preview` 14, `gui/settings` 17). 계획서 세션이 이름으로 지정하지 않았고 `X2`, `X3`도 맡지 않은 모듈 | 보조 모듈 단독 계약(상태 복원, 경계 입력, 신호 연결, 문구와 접근성, 위젯 수명) | 표 / 대화상자 / 미리 보기와 설정 3회 |
| 마지막 | **E2E-1** 실행 검증 | 깨끗한 `main`, 합성 영상과 `_ref/clips` 사본 | `measure_encode_scenarios.py`와 새 `measure_e2e_6b.py`(`E2E-0`)로 게이트 목적 4종(절약, 변환, 키프레임 교정, 호환. 축소는 목적이 아니라 절약이나 변환에 속함), 3개 결과 정책, 일시중지, 즉시 중지, 이어 하기, 디스크 부족, 이름 충돌을 실행하고 원본 해시 무변경 확인(8절) | - |

- `E2E-1`은 검토 담당이 직접 실행하며 원본이 아닌 작업 폴더 사본만 씀. 정적 대조로 잡을 수 없는 항목을 맡음
- **정기 리뷰 미리뷰 구간**: 계획서 13.5절 기록으로는 `eccf941` 이후 약 330개 커밋이 미리뷰이고, 브리지 `queue/refs/`에는 `2240d38~95fa4b4`, `bec64ad..7d10142` 보고서가 있음. 커밋 순으로 모두 읽는 대신 이 세션들(현재 코드 전수)로 갈음하고, 전 세션이 끝나면 13.5절에 기준 커밋을 기록함(2026-11-30 사용자 확정, 정책 문서 `U6`)

### 3.2 `6b` 후속 작업 구성

`6b` F1 도움말 정리와 마감은 워커 제한 시간과 역할 경계(워커는 `TODO.md`, 정기 리뷰, 사람 확인을 다루지 않음)에 맞춰 다음 3건으로 나눠 진행함.

| 항목 | 담당 | 내용 |
| --- | --- | --- |
| `6b-1` | 워커(구조만) | `help_concepts_page.py`를 절 묶음 단위 모듈로 분리. 화면 HTML 무변화를 테스트로 고정. `E0-B` 병합 뒤(9.1절 카드) |
| `6b-2` | 워커 | 6절의 사실 오류(8비트 문구, 기능 표 누락)와 `test_help_sync`의 `5d` 단언. 호환성 기준 설명은 새로 쓰지 않음(제거 예정. 9.2절 카드) |
| `6b-3` | 검토 담당 | 정기 리뷰 기록, 사람 확인 정리, `TODO.md`, 메타 문서(9.3절) |

- 여유가 0인 `video_preview_window.py`, `table_model.py`는 결함 수정이 그 파일에 닿을 때 응집 단위로 먼저 분리(줄 수만 맞추는 분리 금지). 닿지 않으면 그대로 둠

---

## 4. 페이즈별 상세 대조 체크리스트 (1단계 ~ 6단계)

### 4.1 1단계 (`P1`): 분류 실행 경로 제거

- **기준 문서**: `docs/plans/done/direct-encoding/PLAN.md` 5.1절, 10절, `docs/plans/done/direct-encoding/HISTORY.md` 3절 결정 1, 21.
- **대조 대상**: `src/` 전체 심볼 검색, [`config.py`](../../../../src/core/config.py), [`file_fingerprint.py`](../../../../src/core/analysis/file_fingerprint.py), [`file_manager.py`](../../../../src/core/analysis/file_manager.py), [`encode_paths.py`](../../../../src/core/encode/encode_paths.py), [`AGENTS.md`](../../../../AGENTS.md) 5절.

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P1-01` | 제거 대상 심볼 잔여 참조 0건 | `pseudo_classify_mode`, `classify_manifest`, `shana_presets`, `dir_standard_cq22`, `dir_low_quality_keyframe`, `dir_downscale_prefix`, 실제 분류 이동/복원 함수 및 메뉴/단축키가 `src/`와 `tests/`에 남아 있지 않은지 검색 확인 |
| `P1-02` | 유지 대상 기능 및 판정 식별자 보존 | 분석, 판정, 권장 처리, 예상 용량, 예외 규칙, 출력 해상도 지정, 미리 보기 유지; `ClassifierConfig`, `ClassifierSession`, `VideoClassifier`, `classification_policy.py` 의도적 유지 확인 |
| `P1-03` | 지문 분리 및 스캔 제외 인터페이스 연결 | `file_fingerprint.py` 분리 유지, `file_manager.py`의 `excluded_dirnames`가 `encode_paths.excluded_folder_names`(보관/별도 출력 폴더)와 연결되어 재스캔을 막는지 확인 |
| `P1-04` | `AGENTS.md` 10절 승인 문구 반영 | 비파괴 인코딩(별도 폴더 덮어쓰기 예외 포함), 재처리 방지(결정 28), 계약 유지(노트북 템플릿 기준), 테스트 격리(로컬 표본 금지) 문구 일치 확인 |

---

### 4.2 2단계 (`P2`): 판정 모델 정비

- **기준 문서**: `docs/plans/done/direct-encoding/PLAN.md` 5.2절, 3절 결정 4, `docs/plans/done/direct-encoding/HISTORY.md` 3절 결정 2, 3.
- **대조 대상**: [`config.py`](../../../../src/core/config.py), [`models.py`](../../../../src/core/models.py), [`smart_action.py`](../../../../src/core/smart_action.py), [`quality_target.py`](../../../../src/core/quality_target.py), [`evaluator.py`](../../../../src/core/evaluation/evaluator.py), [`quality_metrics.py`](../../../../src/core/evaluation/quality_metrics.py), [`size_estimator.py`](../../../../src/core/evaluation/size_estimator.py), [`classification_policy.py`](../../../../src/core/evaluation/classification_policy.py), [`exception_rules.py`](../../../../src/core/evaluation/exception_rules.py).

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P2-01` | `baseline_cq` 설정 계약 | `analysis.encode.baseline_cq` 기본 `22.0`, 경계 `16.0 ~ 30.0`, `from_dict`/`to_dict`/`collect_setting_bounds` 일관성 |
| `P2-02` | 기준 비트레이트 $B_{\text{base}}(Q)$ 수식 | $B_{\text{ref}} \times 2^{(22.0 - Q)/K}$ 구현 확인, 코덱 가중치(`codec_weights`)와 척도 매핑의 이중 보정 없음 확인 |
| `P2-03` | 목표 품질값 반영 용량 추정(결정 3) | 영상 스트림 예상 용량 $\times 2^{-\Delta/K}$ ($\Delta = Q_{\text{out}} - Q_{\text{base}}$)이 보호 경로, 기준 변경, 정밀 결정에 공통 적용되는지, 오디오 스트림은 품질 계수에서 제외되는지 확인 |
| `P2-04` | 소수 품질값 규칙(결정 4 승인 조건) | 판정 척도와 소수 가능 인코더(`hevc_nvenc`, `h264_nvenc`, `av1_nvenc`, `libx265`, `libx264`)는 중간 반올림 없이 유지하고, 정수 인코더(`libsvtav1` 등)만 매핑 마지막에 반올림하는지, 표시가 소수 첫째 자리인지 확인 |
| `P2-05` | 역할 기반 식별자와 판정 우선순위 | `ENCODE_OVER`, `ENCODE_OPT_KF` 등 22/26 하드코딩 없는 역할 식별자; 예외 규칙 -> 이미 인코딩(직접 지정 제외) -> HDR 보존 -> 판정 정책 체인 순서 확인 |
| `P2-06` | `active_frame` 입력 및 예외 조건식 보안 | `VideoEvaluator.evaluate_video`/`evaluate_all`의 `active_frame` 기본값(전체 프레임) 및 AST 화이트리스트 보안 경계(`exception_rules.py`) 확인 |

---

### 4.3 3단계 (`P3-A`, `P3-B`): 직접 인코딩 및 샤나 동치 재현

#### 세션 `P3-A`: 3단계 코어/서비스 및 도메인 불변식

- **기준 문서**: `docs/plans/done/direct-encoding/HISTORY.md` 3절 결정 7, 9, 10, 11, 14, 15, 16, 17, 24, 28, 29 A, 30, 31, 33, 5.3절, `docs/plans/done/direct-encoding/PLAN.md` 3절 결정 8, 4.4 ~ 4.5절, 13.2절, `AGENTS.md` 5절.
- **대조 대상**:
  - `src/core/`: [`encode_tag.py`](../../../../src/core/encode_tag.py), [`app_version.py`](../../../../src/core/app_version.py), [`mp4_boxes.py`](../../../../src/core/mp4_boxes.py), [`mp4_xtra.py`](../../../../src/core/mp4_xtra.py), [`encode_fingerprint.py`](../../../../src/core/encode_fingerprint.py), [`file_sharing.py`](../../../../src/core/file_sharing.py), [`probe_parser.py`](../../../../src/core/probe_parser.py)
  - `src/core/encode/`: `stream_layout.py`, `encode_plan.py`, `encode_tag_plan.py`, `ffmpeg_command.py`, `ffmpeg_capability.py`, `encode_progress.py`, `encode_state.py`, `encode_paths.py`, `encode_gate.py`, `encode_previous_discard.py`, `encode_concurrency.py`, `power_state.py`, `encode_process.py`, `quality_tuning.py`, `encode_leftovers.py`
  - `src/service/encode/`: `encode_service.py`, `encode_placement.py`, `encode_resume.py`, `encode_history.py`, `encode_output_history.py`, `encode_tag_io.py`, `encode_early_stop.py`, `encode_quality_tuner.py`, `encode_path_claims.py`, `encode_pause.py`, `encode_outcome.py`, `encode_job.py`, `encode_reasons.py`
  - `src/service/`: `analysis_store.py`, `analysis_store_schema.py`

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P3A-01` | **비파괴 불변식(`AGENTS.md` 5절, 결정 9)** | `.part` 임시 파일 생성 -> 사후 게이트 통과 전 원본 무변경 -> `move_without_overwrite` 배치(실패 시 롤백 후 `replace_pending`, 원본/결과 동시 보존) -> 별도 폴더 덮어쓰기 예외가 `separate_output` + 명시 선택 + 게이트 통과 뒤에만 허용되고 보관 폴더는 절대 예외 없음 확인 |
| `P3A-02` | 별도 출력 상대 경로 및 타임스탬프/여유공간 | `separate_output` 하위 폴더 계층 재현, `os.utime` 원본 수정 시각 보존, 여유 공간 `< 원본 x 1.1` 건너뜀, 경로 예약 충돌(`encode_path_claims.py`) 건너뜀 확인 |
| `P3A-03` | 키프레임, 타이밍, 디코딩, 인터레이스(결정 7, 14, 15) | `-g round(fps)`(시간 기반 `-force_key_frames` 미사용), `-fps_mode passthrough`, `DecodeMode.SHANA_DEFAULT`(HEVC/AV1 HW 자동, 나머지 SW, `-threads 0 -thread_type frame`) + CPU 1회 재시도, `field_order` in `{tt, bb, tb, bt}` 건너뜀 |
| `P3A-04` | 컨테이너, 스트림 매핑, 색/커버(결정 8, 27) | 원본 유지 우선(`.mp4`/`.mkv`/`.mov`) 및 "항상 MP4" 정책, 명시 `-map 0:<idx>`, 커버 `attached_pic` 유지, 비호환 오디오 `aac`, MP4 텍스트 자막 `mov_text`, 비트맵 자막 `.mkv`, `-write_tmcd 0`, `-map_metadata 0`/`-map_chapters 0`, 색 정보 4종 명시, HEVC MP4/MOV `-tag:v hvc1` |
| `P3A-05` | 사후 게이트(결정 10) | 출력 `ffprobe` 성공, 데이터 스트림 제외 스트림 수 일치, 영상 스트림 우선 길이 차 `<= max(0.5s, 0.5%)`, 절약 목적 크기 `>= 원본` 시 `discarded`, **키프레임 초과 영상은 게이트 목적 우선(크기 폐기/조기 중단 제외)**, `encode_tag_mode`별 출력 태그 확인 누락 시 `failed` |
| `P3A-06` | 재인코딩 태그와 이력 3중 방어(결정 28) | MKV(`KEYWORDS` + `VIDEO_SCRIPTS_ENCODE`), MP4/MOV(`moov/udta/Xtra` `WM/Category` + `VideoScripts/Encode`, `moov` 끝 아닐 때 예외 처리), 원본 키워드/별점 보존, `encode_tag_mode` 3단계(`visible`/`hidden`/`off`), 태그 이름 검증(빈 값/`;`/제어문자/64자), `encode_output` 이력 항상 기록 + `mdat` 앞뒤 1MiB `blake2b` 지문, 캐시 비우기/재생성 시 이력/태그 이력 보존 |
| `P3A-07` | 중단, `psutil` 일시중지, 재개, 동시성(결정 16, 17, 24, 4.5절) | `PausableClock` 일시중지 시간 제외 및 10분 장시간 안내, 즉시 중지 `.part` 삭제 및 `pending` 복귀, 보관 후 중단 시 재개에서 결과 보존(`replace_pending`), 기록 밖 `.part` 미삭제, `AUTO_JOBS_HARDWARE=3`/`AUTO_JOBS_CPU=2`, 배치 시작 설정 사본 고정, `prevent_sleep`/`process_priority` 5단계/`CompletionCountdown`(30초) |
| `P3A-08` | 조기 중단(결정 29 A) 및 KF 품질값 탐색(결정 33) | `EarlyStopJudge`(절약 목적만, 최소 진행 `0.10`, 여유 `1.20`, 재확인 `1.0s`, 일시중지 제외), 결정 33(KF 초과 대상, 목표 = 원본 + KF 증가분, 5구간 샘플 탐색, 조기 중단 추정 1회 보정, 상한 `+6.0`에서도 배치) |
| `P3A-09` | FFmpeg 능력, 캐시 보존, 공유 핸들(결정 11, 30, 31) | 최소 FFmpeg 5.1 검증, DB 손상 시 `.corrupt-<ns>` 보존(작업 기록 보호), `PROBE_VERSION` 업그레이드 규칙(`probe_version_rules.py`), `file_sharing.py` Windows 삭제 허용 공유 읽기 핸들 |

#### 세션 `P3-B`: 3단계 GUI, 설정, 외부 갱신 계약

- **기준 문서**: `docs/plans/done/direct-encoding/HISTORY.md` 3절 결정 11, 16, 17, 23, 24, 32, 5.3절 커밋 5, `docs/plans/done/direct-encoding/PLAN.md` 13.2절.
- **대조 대상**: [`execution_sections.py`](../../../../src/gui/settings/execution_sections.py), [`encode_coordinator.py`](../../../../src/gui/controllers/encode_coordinator.py), [`encode_controller.py`](../../../../src/gui/controllers/encode_controller.py), [`external_resync.py`](../../../../src/gui/controllers/external_resync.py), [`encode_close.py`](../../../../src/core/encode/encode_close.py), `src/gui/dialogs/encode_*` (진행 창, 확인/재개/카운트다운/영향 트리).

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P3B-01` | 결정 24 설정 키 13종 UI 왕복 | `ffmpeg_path`, `ffprobe_path`, `result_policy`, `archive_dirname`, `output_dirname`, `container_policy`, `concurrent_jobs`, `prevent_sleep`, `after_complete`, `process_priority`, `name_conflict`, `encode_tag_mode`, `encode_tag_name` 화면 연결 및 저장/복원 왕복 확인 |
| `P3B-02` | 결정 11 FFmpeg 상태/비활성 사유 | 설정 FFmpeg 상태 영역(경로, 버전, 인코더, `libvmaf`, 사유), FFmpeg 미달 시 시작 비활성 + 툴팁, HW->CPU 재시도 표시 확인 |
| `P3B-03` | 결정 23 진행 화면 정보 항목 체크리스트 | 파일별(이름, 프레임, q, 현재 BR, 진행/길이, 속도/경과/남은시간, 현재/예상최종/판정예상 크기, 실시간 BR 그래프+기준선+maxrate선, 목표품질/해상도/인코더/디코딩방식*, 일시중지/즉시중지) 및 전체 패널 항목 대조 (*디코딩방식 미표시는 `TODO.md` 7절 편차와 대조) |
| `P3B-04` | 되돌릴 수 없는 동작 및 종료/재개 확인 | 원본 교체 재확인(색+아이콘+경고+대화상자), 앱 종료 3분기(즉시중지/현재후중지/계속), 미완료 배치 재개 대화상자, `replace_pending` 수동 재시도/포기, 10분 장시간 일시중지 전환 동작 |
| `P3B-05` | 결정 32 외부 변경 갱신 및 지연 호출 규칙 | 창 활성화 백그라운드 점검, 없는 파일 안내(선택 없음과 구분), `QTimer.singleShot` 대신 `call_later` 수명 결합 준수 |

---

### 4.4 4단계 (`P4-A`, `P4-B`): 측정 엔진, 화질 분석, 모델 보정, 화질 비교 뷰어

#### 세션 `P4-A`: 4단계 실측 상수, 측정 엔진, 화질 분석 코어, 결정 29 B 샘플 예측

- **기준 문서**: `docs/plans/done/direct-encoding/HISTORY.md` 3절 결정 19, 20, 29 B/C, 5.4절, `docs/plans/done/direct-encoding/MEASUREMENTS.md` 12.16 ~ 12.18절, `docs/plans/done/direct-encoding/PLAN.md` 3절 결정 27.
- **대조 대상**: [`quality_target.py`](../../../../src/core/quality_target.py), [`quality_metrics.py`](../../../../src/core/evaluation/quality_metrics.py), [`size_estimator.py`](../../../../src/core/evaluation/size_estimator.py), [`sample_points.py`](../../../../src/core/sample_points.py), [`quality_probe.py`](../../../../src/core/quality_probe.py), [`frame_analysis.py`](../../../../src/core/analysis/frame_analysis.py), [`frame_analysis_store.py`](../../../../src/service/frame_analysis_store.py), [`frame_analysis_service.py`](../../../../src/service/frame_analysis_service.py), [`encode_sample_engine.py`](../../../../src/service/encode/encode_sample_engine.py), [`encode_sample_predict.py`](../../../../src/service/encode/encode_sample_predict.py).

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P4A-01` | 12.16 ~ 12.17절 실측 상수 코드 대조 | `ENCODER_QUALITY_BITRATE_K`, `ENCODER_SIZE_FACTORS`, 동일 VMAF 인코더 매핑 식(`to_encoder_quality`), `ROUNDTRIP_VMAF_THRESHOLD`(98.0), `ROUNDTRIP_SSIM_THRESHOLD`(0.996)가 실측 승인 수치와 1:1 일치하는지 확인. 10-bit SDR 여유치는 실측값이 아닌 정책값(`config.py`, `quality_metrics.py`의 "미실측")이라 실측 일치가 아니라 정책 문서와의 일치만 봄. AV1(`libsvtav1`) 상수는 12.25절 재검산값이 기준이며 `P5-B`가 대조 |
| `P4A-02` | 공통 구간 배치 및 무효 구간 규칙(결정 19) | `sample_points.py`의 10 ~ 90% 균등 배치, 20초 미만 1구간, 겹침 회피, 검은 화면 50% 이상 제외, 최저 규격 40dB(단색) 제외, 유효 구간 중앙값 및 0건 시 측정 불가 처리 확인 |
| `P4A-03` | VMAF/SSIM 명령 및 대체, 단일 빌더 재사용 | 4K(`vmaf_4k_v0.6.1`) vs 일반(`vmaf_v0.6.1`) 모델 선택, `libvmaf` 부재 시 SSIM 대체, 샘플 인코딩이 `build_encode_plan` + `build_sample_ffmpeg_args`를 단일 재사용하는지 확인 |
| `P4A-04` | 결정 29 B 샘플 5구간 크기 예측 | `encode_sample_predict.py`가 절약 목적 영상의 사전 예측 크기 초과 시 본 인코딩 건너뛰고 `discarded`("사전 예측, 예상 크기가 원본보다 큼")로 처리하는지, KF 초과 영상은 제외하는지 확인 |
| `P4A-05` | VR 감지 및 보호(결정 27), FFT 제거 확인 | `Spherical Mapping`/`Stereo 3D` 스트림 부가 정보 감지, 2:1 고해상도 추정 보호, 캐시 재사용 판정(`frame_analysis_service.py`의 `_is_reusable`이 `is_vr_protected` 일치를 봄, `frame_analysis_store`는 열 저장과 수동 토글 삭제만 담당) 확인; 미채택 2D FFT/numpy 의존성 잔존 0건 확인 |

#### 세션 `P4-B`: 4단계 화질 분석 및 화질 비교 GUI 계약

- **기준 문서**: `docs/plans/done/direct-encoding/HISTORY.md` 3절 결정 19, 34, 5.4절 `4d`/`4e`, `docs/plans/done/direct-encoding/PLAN.md` 13.2절 `4d`/`4e` 편차.
- **대조 대상**: [`frame_analysis_columns.py`](../../../../src/gui/table/frame_analysis_columns.py), [`frame_analysis_cells.py`](../../../../src/gui/table/frame_analysis_cells.py), [`frame_analysis_controller.py`](../../../../src/gui/controllers/frame_analysis_controller.py), `src/gui/dialogs/frame_compare*.py`, [`exporters.py`](../../../../src/gui/dialogs/exporters.py).

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P4B-01` | 화질 분석 3열, CSV, 캐시 복원 규칙 | 활성 화면/축소 후보/측정 지표 열 표시, CSV 내보내기 포함, 화질 분석 완료 시에만 열 자동 표시(캐시 복원 시 숨김 설정 보존), 미리 보기 정보 표시 제외(13.2절 편차) 확인 |
| `P4B-02` | 수동 VR 보호 토글 및 시작 확인 VR 경고 | 수동 VR 보호 토글 시 해당 영상 캐시 삭제 후 재분석, 시작 확인 창 VR 경고 표시 확인 |
| `P4B-03` | 화질 비교 뷰어 3모드 및 동기화 확대(결정 34) | 분할선/즉시 전환/좌우 비교 3모드, 1:1 ~ 400% 동기화 확대/팬, 세 진입점(미리 보기 창, 메인 표 우클릭, 인코딩 결과 목록), 원본 교체 비교 및 보관 원본 해석 확인 |

---

### 4.5 5단계 (`P5-A`, `P5-B`, `P5-C`): 고속화, 크롭, `5d` 화질 고도화, `5e` 명령, `5c`/`5f` UX 통합

#### 세션 `P5-A`: `5a`, `5b`, `5b-2` 화질 분석 고속화 및 4면 여백/크롭 일원화

- **기준 문서**: `docs/plans/done/direct-encoding/HISTORY.md` 3절 결정 19, 20, 5.5절 `5a-1` ~ `5b-2`, `docs/plans/done/direct-encoding/PLAN.md` 5.7절(`PyAV` vs `ffmpeg.exe`), `docs/plans/done/direct-encoding/MEASUREMENTS.md` 12.19, 12.21 ~ 12.23절.
- **대조 대상**: [`frame_analysis.py`](../../../../src/core/analysis/frame_analysis.py), [`frame_scan.py`](../../../../src/core/analysis/frame_scan.py), [`frame_margins.py`](../../../../src/core/analysis/frame_margins.py), [`hdr_tone_map.py`](../../../../src/core/analysis/hdr_tone_map.py), [`frame_fast_metrics.py`](../../../../src/core/analysis/frame_fast_metrics.py), [`frame_analysis_runner.py`](../../../../src/core/analysis/frame_analysis_runner.py), [`frame_analysis_service.py`](../../../../src/service/frame_analysis_service.py).

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P5A-01` | 화질 분석 3모드 및 적응형 라운드(`5a-2`) | 1패스 `split` SSIM 공통 모집단(같은 화면 `inf` 제외 규칙), 적응형 지점 확장(조기 확정/경계 확장), 최저 통과 후보 단 1개 VMAF(`n_subsample=2`) 검증 및 실패 시 바로 윗 규격 역상승 확인 |
| `P5A-02` | PyAV 9지점 스캔 및 `5.7절` 역할 분담 | `frame_scan.py`의 PyAV 1회 오픈 Y평면 스캔, 표시 회전 좌표 전치, 실패/실행기 주입 시 CLI 폴백, `failed_points`와 검은 화면 구분, `crop_only`(`5b-2`) 단독 실행 확인 |
| `P5A-03` | 4면 비대칭 합집합, 평탄 여백, 보류 규칙(`5b`, 12.21/12.23) | 상하좌우 독립 합집합, 면별 2%(또는 8px) 스냅, 짝수 정렬, 90% 경계(`ACTIVE_AREA_NO_BARS_RATIO`), 비검은 평탄 여백 9중 7지점 합의(`frame_margins.py`), 반화소 혼합 경계/밝은 과충격 1줄 보정, 어두운 근거 제외 시 `여백 확인 필요` 자동 크롭 보류, `구간별 여백 차이` 감지 확인 |
| `P5A-04` | 활성 화면 기준 5곳 파이프라인 일원화(결정 20) | 확정 `ActiveFrame(w, h, x, y)`가 (1) `B_opt`/화질등급, (2) 하위 규격 탐색/축소 계산, (3) 예상 용량/시간, (4) `ffmpeg_command.py` `-vf crop=...,scale=...` 순서, (5) `frame_compare.py` 원본-비교 크롭에 일관되게 쓰이는지 확인 |
| `P5A-05` | HDR 톤매핑 분석 및 VR/전역/개별 제어 | `hdr_tone_map.py` 필터 부재 시 사유 처리, VR 보호 시 자동 크롭 금지, 전역 크롭 토글 및 영상별 크롭 제외/사용자 지정 활성 화면 우선순위 확인 |

#### 세션 `P5-B`: `5d-1` ~ `5d-6` 화질 고도화 및 `5e` FFmpeg 명령 조회

- **기준 문서**: `docs/plans/done/direct-encoding/PLAN.md` 3절 결정 4, 5, 6, 8, 22, 25, 27, 4.3 ~ 4.4절, 5.5절 `5d` 잔여 재수립, `docs/plans/done/direct-encoding/HISTORY.md` 5.5절 `5e`, `docs/plans/done/direct-encoding/MEASUREMENTS.md` 12.25절.
- **대조 대상**: [`resolution_tiers.py`](../../../../src/core/resolution_tiers.py), [`downscale_resolver.py`](../../../../src/core/evaluation/downscale_resolver.py), [`encoder_specs.py`](../../../../src/core/encoder_specs.py), [`encode_plan.py`](../../../../src/core/encode/encode_plan.py), [`ffmpeg_command.py`](../../../../src/core/encode/ffmpeg_command.py), `compat_level.py`, [`encoder_trial.py`](../../../../src/core/encode/encoder_trial.py), `encode_compat_level.py`, [`encode_sample_predict.py`](../../../../src/service/encode/encode_sample_predict.py), [`command_history.py`](../../../../src/core/command_history.py).

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P5B-01` | `5d-2` 방안 A(일반화 `maxrate` + 연속 보호 품질값) | `corrected_target_kbps x 1.4~1.5` 100k 올림 + 규격 상한 캡핑(`-bufsize` 2배), 축소 경로(및 정밀 결정 원본 선택)에만 적용, $Q_{\text{protect}} = \text{clamp}(Q_{\text{base}} + K \log_2(1/r_{\text{target}}),\ Q_{\text{base}},\ Q_{\text{base}} + 6.0)$ 확인 |
| `P5B-02` | `5d-2` 방안 B(0초 품질값 자동 상향) | 샘플 5구간 예측 비트레이트가 목표(`corrected_target_kbps x 1.15`) 초과 시 추가 샘플 없이 $\Delta Q = K \log_2(\text{예측}/\text{목표})$로 상향(상한 `Q_base + 6.0`), 진행 창과 결과 사유 기록 확인 |
| `P5B-03` | `5d-3` 연속 배율 축소, `최대 해상도 기준`, 겹침 규칙(결정 5) | $s = (r_{\text{src}}/r_{\text{low}})^{1/(2\alpha)}$, `OUTPUT_DIM_ALIGN`(4) 내림, 95% 미세 축소 가드, `max_resolution_basis`(`short_side` 기본 / `pixel_area` / `box`), 겹침 우선순위(직접 지정 > 화질 분석/최대해상도/비트레이트맞춤 중 가장 작은 크기)와 동률 사유 표시 순서(최대 해상도 > 화질 분석 > 비트레이트 맞춤), 스케일러 기본값이 12.25절 확정안과 일치하는지 확인 |
| `P5B-04` | `5d-4` 10-bit SDR 유지 파이프라인(결정 27) | `is_10bit and not is_hdr` 원본에서 HEVC CPU `yuv420p10le`/NVENC `p010le` + `main10` 프로필 적용, 디코딩->필터(`crop`, `scale`)->인코딩 구간에 8-bit 중간 변환 없음, H.264 선택 시 8-bit 유지 및 사유 안내(`ten_bit_downgrade_reason`), 예상 용량 10-bit 계수 확인 |
| `P5B-05` | `5d-5` AV1 활성화(결정 22, 12.25절) | `av1_nvenc`(`-profile:v 0`, `-cq:v` 0 ~ 63 소수)와 `libsvtav1`(`-preset:v 4`, `-crf` 0 ~ 63 정수)가 `encoder_specs.py`에서 활성, `encoder_trial.py` 실패 시 선택지 숨김, 컨테이너 규칙(MP4/MKV 유지, MOV 등 MP4 전환), 샘플 예측/탐색/정밀결정/태그/용량 계수 연동 확인 |
| `P5B-06` | `5d-6` 레벨 상한(`E0-B` 이후) | `E0-B`로 `compat_level` 설정 제거 뒤 `-level:v auto` 및 예상 용량 레벨 상한 반영, VR 영상 포함 일관 동작 확인 |
| `P5B-07` | `5e` FFmpeg 명령 조회 및 기록 | `command_history.py` 링 버퍼(최대 2000건, 비영속, 원본 영상 경로 보존), `ffmpeg_command.py` 한 줄 명령/영상 인자 요약, 표 `인자` 열(기본 숨김)/복사/작업 기록 탭 연결 확인 |

#### 세션 `P5-C`: `5c` UX/설정 개편 및 `5f` 미리 보기/비교 통합

- **기준 문서**: `docs/plans/done/direct-encoding/HISTORY.md` 5.5절 `5c-1` ~ `5c-6d`, `5f`, `docs/plans/done/direct-encoding/PLAN.md` 0.4절, 5.5절(2026-11-25 설정 UI 노출 합의), 13.2절 `5f` 편차.
- **대조 대상**: `src/gui/settings/`, `src/gui/table/`, `src/gui/dialogs/`(통합 인코딩 창, 데이터 정리, 예외 규칙), `src/gui/preview/`, [`frame_compare_decoder.py`](../../../../src/service/frame_compare_decoder.py), [`frame_compare_service.py`](../../../../src/service/frame_compare_service.py), [`data_cleanup_service.py`](../../../../src/service/data_cleanup_service.py).

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P5C-01` | `5c-1` 축소 후보 기본 자동 반영 및 3단계 안전망 | `auto_apply_frame_target` 기본 켬, 전용 판정 사유 분리, 비교 창 1클릭 확정(`축소 안 함`/`이 규격으로 지정`) + `Ctrl+Z` 되돌리기 연동 확인 |
| `P5C-02` | `5c-4`, `5c-5`, `5c-6` 화면 통합 및 설정 노출 범위 | 단일 통합 인코딩 창(요약/진행/결과 3탭, 캡슐 제어 바), 5범주 좌측 사이드바 설정(2026-11-25 합의: AV1/`최대 해상도 기준` 노출, 10비트/연속축소/일반화 maxrate/샘플 배수는 내부 고정), 데이터 정리 범위 판정 및 휴지통 없는 드라이브 `.part` 보존, 표 그룹 묶기/열 프리셋/경로 자동완성/예외 규칙 팝오버 확인 |
| `P5C-03` | `5f` 미리 보기-화질 비교 단일 창 통합 및 하이브리드 재생 | 단일 OS 창 전환(`preview_modes.py`), PyAV `PersistentFrameDecoder` 정지 시크/1프레임 이동 + 표시 회전/실패 시 BMP `split` 폴백, 실시간 재생 `QMediaPlayer`+`QVideoSink` 유지(5.7절 원칙), 세션 내 영상별 재생 위치 기억 확인 |
| `P5C-04` | 사용자 지정 활성 화면 우선순위 및 여백 미리 보기 | `B` 단축키 여백 미리 보기, 손잡이 편집/되돌리기, 우선순위(VR 보호 > 사용자 지정 활성 화면 > 자동 감지/전역 잘라내기 설정)가 판정/인코딩/비교에 일관 반영되는지 확인 |

---

### 4.6 6단계 (`P6-A`, `P6-B`): 품질값 정밀 결정 및 프로젝트 최종 점검

#### 세션 `P6-A`: `6a` 품질값 정밀 결정

- **기준 문서**: `docs/plans/done/direct-encoding/PLAN.md` 5.6절 `6a`, `docs/plans/done/direct-encoding/HISTORY.md` 3절 결정 18.
- **대조 대상**: [`precise_tune_policy.py`](../../../../src/core/precise_tune_policy.py), [`sample_tuner.py`](../../../../src/core/evaluation/sample_tuner.py), [`sample_tuner_service.py`](../../../../src/service/sample_tuner_service.py), [`sample_tuner_cache.py`](../../../../src/service/sample_tuner_cache.py), [`encode_precise_tune.py`](../../../../src/service/encode/encode_precise_tune.py).

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P6A-01` | 결정 18 적용 범위 정책 | 설정 `precise_quality_mode`(`selective` 기본 / `all` / `off`), `selective` 조건(절약 목적 + 과화질 / `r` 경계 `+-0.15` / 축소 후보)이 `precise_tune_policy.py`에 정확히 구현됐는지 확인 |
| `P6A-02` | 이진 탐색 수렴, 시간 상한, VMAF 대체 | 복잡 패턴 -> 낮은 품질값, 정적 패턴 -> 높은 품질값 수렴, 3 ~ 4회 탐색 및 시간 상한, `libvmaf` 부재 시 SSIM 대체 및 결과 표시 확인 |
| `P6A-03` | 축소 비교 및 원본 선택 시 `maxrate` | `[원본(크롭) 해상도 + 보호 품질값]` vs `[축소 해상도 + 기준 품질값]` 원본 크기 업스케일 비교(직접 지정/미확정 제외), 원본 해상도 채택 시 `original_resolution_maxrate_kbps` 적용 확인 |
| `P6A-04` | 정밀 결정 캐시 무효화 및 `5d` 연동 | 파일 지문/인코더/기준 품질/크롭/스케일러/호환성 기준 변경 시 정밀 결정 캐시 키가 충돌하지 않고 안전하게 무효화되는지 확인 |

#### 세션 `P6-B`: `6b` F1 도움말, 용어, CUI/노트북, 최종 점검

- **기준 문서**: `docs/plans/done/direct-encoding/PLAN.md` 5.6절 `6b`, 6.1 ~ 6.2절, 13.2절, 13.4절, `TERMINOLOGY.md`, `AGENTS.md` 1 ~ 6절.
- **대조 대상**: `src/gui/help/`(6모듈), `tests/gui/help/`(7모듈), `src/cui/`(3모듈), [`classifier.py`](../../../../src/classifier.py), [`TERMINOLOGY.md`](../../../../docs/terminology/README.md), [`ARCHITECTURE.md`](../../../../ARCHITECTURE.md), [`README.md`](../../../../README.md), [`docs/plans/done/direct-encoding/PLAN.md`](PLAN.md), [`TODO.md`](../../../../TODO.md).

| ID | 대조 항목 | 기대 기준 / 확인 포인트 |
| --- | --- | --- |
| `P6B-01` | `프로그램 안내` 탭([`help_guide_pages.py`](../../../../src/gui/help/help_guide_pages.py)) | 4단계 작업 흐름, 판정표, FAQ(8비트 낡은 문구 정정), 주요 기능 표에 `5d-3` ~ `5d-5` 반영(`5d-6` 호환성 기준은 `E0-B` 제거 대상이라 제외), `205` 설정 설명과 모순 없음 확인 |
| `P6B-02` | `판정 원리` 탭([`help_concepts_page.py`](../../../../src/gui/help/help_concepts_page.py)) | 1000줄 상한 여유 확보(`6b-1` 분리 결과 확인, 기준선 992줄), 1 ~ 7절 수식/예시가 실제 `VideoEvaluator`/`estimate_after_size_mb`/`5d` 연속축소, 10비트, AV1과 일치하고 제거된 `호환성 기준`(레벨 6.2) 잔여 문구가 없는지 확인 |
| `P6B-03` | `용어 사전`/`고급 활용` 탭 및 동기화 테스트 | [`glossary_data.py`](../../../../src/gui/help/glossary_data.py) 자리표시자/신규 용어/금지 문자 검사, 창 전용 단축키 표 누락 없음, [`test_help_sync.py`](../../../../tests/gui/help/test_help_sync.py)에 `5d` 항목 단언 포함 여부 확인 |
| `P6B-04` | `TERMINOLOGY.md` 전수 대조 및 CUI/노트북 계약 | 금지어(스캔, 프리뷰, 절감, 탐색, 검은 띠, 가운뎃점 등) 잔존 검색, `from src import *` 노트북 템플릿 계약, CUI 표 헤더/정렬 일치 확인 |
| `P6B-05` | `docs/plans/done/direct-encoding/PLAN.md` 및 `TODO.md` 정합성 | `0.4절`/`5.5절`/`13.2절`/`13.5절`의 `5d`/AV1 노후 표기 목록, `13.4절` 열린 항목 재분류(해소 vs 미해소 vs 실기 확인), 메타 문서 커밋 후보 정리 |

### 4.7 추가 범위 (`X1`, `X2`, `X3`): 계획서 항목 밖 모듈

- 기준 문서: `AGENTS.md` 1~3절, 5절, `ARCHITECTURE.md`의 해당 행. 계획서 결정과 대조하지 않으므로 아래 확인 포인트가 기준
- 세션마다 a, b 두 번으로 나눔. 한 번에 모듈 30개를 넘기지 않음
- 대응 테스트는 `tests/<같은 경로>/test_<모듈>.py`. 없으면 `scripts/test_coverage_exceptions.json`의 `modules_without_test` 항목인지 확인하고 그대로 적음

#### 세션 `X1-a`: `core` 기반 모듈

- 대상: `src/core/` 직속 `workspace_paths`, `logging_setup`, `paths`, `formatting`, `eta`, `exceptions`, `sorting`, `codec_groups` / `src/core/analysis/` `prober`, `volume_identity`, `system_probe`, `reanalysis_notice` / `src/core/encode/` `encode_progress_values`, `encode_impact`, `encode_batch_book`, `encode_summary`, `encode_progress_view`, `encode_start_state`, `encode_progress_run` / `src/core/evaluation/reanalysis_display` / `src/core/settings/` `state_codec`, `ui_state`, `shortcuts`, `app_state`, `undo_history`, `preview_info`

| ID | 대조 항목 | 확인 포인트 |
| --- | --- | --- |
| `X1-01` | 설정과 화면 상태 왕복 | `state_codec`, `ui_state`, `app_state`: 알 수 없는 키 무시, 형이 틀린 값과 범위 밖 값이 기본값으로 정규화, 저장 -> 읽기 왕복이 같은 값 |
| `X1-02` | 되돌리기 기록 | `undo_history`: 상한을 넘을 때 가장 오래된 것부터 버림, 되돌린 뒤 새 동작이 다시 하기 기록을 지움 |
| `X1-03` | 단축키 | `shortcuts`: 중복 키 검출, 사용자 변경이 기본값을 덮는 순서, 빈 값 처리 |
| `X1-04` | 경로와 로그 위치 | `workspace_paths`, `paths`, `logging_setup`: 데이터 폴더를 저장소 기준 상대로 정함, 홈 절대 경로 하드코딩 없음, 로그 회전과 같은 파일 핸들러 중복 등록 없음 |
| `X1-05` | 외부 프로세스 취소 | `prober`: `threading.Event`로 실행 중 `ffprobe`를 kill, 시간 초과, 출력이 JSON이 아닐 때 예외 종류 |
| `X1-06` | 볼륨 식별 | `volume_identity`: `\\?\`, `\\.\` 장치 경로와 UNC가 같은 볼륨의 일반 경로와 같은 id가 되는지(2026-11-26 감사의 미확인 의심점), 실패 때 내용 식별이 경로 기준으로 물러나는지 |
| `X1-07` | 진행과 남은 시간 | `encode_progress_*`, `eta`, `encode_batch_book`: 0으로 나누기, 일시중지 시간 제외, 항목이 0개인 배치, 건너뜀/실패가 전체 진행률에 들어가는 방식 |
| `X1-08` | 요약과 시작 상태 | `encode_summary`, `encode_start_state`, `encode_impact`: 시작 버튼 비활성 사유가 모든 분기에 있음, 영향 확인 집계가 계획 빌더와 같은 함수를 씀 |
| `X1-09` | 잡다한 순수 함수 | `formatting`, `sorting`, `codec_groups`, `exceptions`, `reanalysis_*`, `system_probe`, `preview_info`: 경계 입력(0, 음수, NaN, 빈 문자열)과 사용되지 않는 공개 함수 |

#### 세션 `X1-b`: `service` 기반 모듈

- 대상: `src/service/` 직속 `analysis_probe`, `classifier_service`, `analysis_work_records`, `frame_analysis_schema`, `designations_backup`, `session`, `frame_override_rows`, `cache`, `frame_analysis_record`, `designation_content`, `analyzed_dirs`, `analysis_timing`, `sql_transaction` / `src/service/encode/` `encode_preview`, `encode_events`, `encode_ports`

| ID | 대조 항목 | 확인 포인트 |
| --- | --- | --- |
| `X1-10` | 트랜잭션과 연결 | `sql_transaction`, `cache`: 예외 때 롤백, 연결을 닫는 경로가 모든 반환에 있음, 다른 스레드에서 같은 연결을 쓰지 않음 |
| `X1-11` | 스키마와 손상 | `frame_analysis_schema`, `frame_analysis_record`, `analysis_work_records`: 버전 올림 규칙, 옛 행을 읽을 때 기본값, 손상 DB 보존(`.corrupt-<ns>`)과 작업 기록 보호 |
| `X1-12` | 분석 실행 | `analysis_probe`, `classifier_service`, `analysis_timing`, `analyzed_dirs`: 취소 전파, 부분 실패 때 나머지 결과 보존, 제외 폴더(`excluded_folder_names`) 적용 |
| `X1-13` | 직접 지정과 백업 | `designations_backup`, `designation_content`, `session`, `frame_override_rows`: 내용 식별 키로 이름이 바뀐 파일을 다시 찾음, 백업 복원이 기존 지정을 덮지 않음, 지정 해제가 백업에 남지 않음 |
| `X1-14` | 인코딩 미리 보기와 이벤트 | `encode_preview`, `encode_events`, `encode_ports`: 미리 보기 경로가 실제 실행과 같은 경로 함수(`resolve_output_path`)를 씀, 이벤트가 워커 스레드에서 Qt 객체를 만지지 않음 |

#### 세션 `X2-a`: `gui` 직속과 메뉴

- 대상: `src/gui/` 직속 11개 `main_window`, `theme`, `diagnostics_qt`, `constants`, `footer_summary`, `frame_analysis_skip`, `crash_notice_bar`, `media_stage`, `logging_bridge`, `shared_file_handle`, `log_file` / `src/gui/menus/` 11개 `menu_bar`, `manual_target_menu`, `menu_view`, `menu_analysis`, `menu_file`, `menu_edit`, `dynamic_menus`, `menu_selection`, `menu_encode`, `menu_base`, `menu_callbacks`

| ID | 대조 항목 | 확인 포인트 |
| --- | --- | --- |
| `X2-01` | 창 종료 순서 | `main_window`의 `closeEvent`: 인코딩 확인 -> 워커 취소와 대기 -> DB 닫기 순서, 종료 중 신호가 파괴된 위젯을 부르지 않음 |
| `X2-02` | 로그 다리 | `logging_bridge`, `log_file`, `shared_file_handle`: 워커 스레드 로그가 큐드 신호로만 화면에 감, 파일 핸들 닫기 |
| `X2-03` | 테마와 상수 | `theme`, `constants`: 다크, 라이트, 시스템 전환에서 팔레트 토큰만 씀(3절), 하드코딩 색 0건 |
| `X2-04` | 메뉴 연결 | `menus/*`: 같은 동작의 단축키 중복, 실행 중 비활성 조건, 신호를 한 번만 연결(재생성 때 중복 연결 없음), 기능 이름 문구가 `TERMINOLOGY.md`와 같음 |
| `X2-05` | 직속 잔여 | `footer_summary`, `frame_analysis_skip`, `crash_notice_bar`, `media_stage`, `diagnostics_qt`: 근거 없는 초기 문구, 미연결 장식 컨트롤(3.1절) |

#### 세션 `X2-b`: 컨트롤러

- 대상: `src/gui/controllers/` 29개 중 계획서 세션이 다루지 않는 `session_controller`, `data_cleanup_controller`, `dialog_coordinator`, `shortcuts_controller`, `frame_compare_controller`, `task_runner`, `frame_cache_loader`, `encode_item_actions`, `manual_target_controller`, `frame_analysis_worker`, `worker`, `frame_analysis_targets`, `frame_progress_buffer`, `restore_flow`, `encode_cleanup`, `restore_resolver`, `encode_result_feed`, `frame_analysis_min_tier`, `report_evaluator`, `frame_analysis_events`, `encode_completion`, `encode_worker`, `frame_review_flags`, `encode_trash`, `chip_filter_sync`

| ID | 대조 항목 | 확인 포인트 |
| --- | --- | --- |
| `X2-06` | 스레드 경계 | `worker`, `task_runner`, `frame_analysis_worker`, `encode_worker`, `report_evaluator`: `run()` 안에서 Qt 위젯 접근 0건, `InterruptedError` 취소, 종료 때 `wait()`, 예외가 신호로 화면에 옴 |
| `X2-07` | 실패 뒤 상태 복구 | 같은 모듈과 `session_controller`: 실패, 취소 뒤 버튼과 메뉴 활성 상태가 원래대로 돌아옴 |
| `X2-08` | 실행 중 설정 변경 | `report_evaluator`, `frame_analysis_targets`, `frame_analysis_min_tier`: 실행 중에 바뀐 설정이 진행 중 작업에 섞이지 않음(시작 때 사본) |
| `X2-09` | 인코딩 후처리 | `encode_item_actions`, `encode_cleanup`, `encode_completion`, `encode_result_feed`, `encode_trash`: 휴지통 실패 때 파일을 지우지 않고 안내, 결과 목록 중복 기록 없음, 원본 교체 재확인(3.1절) |
| `X2-10` | 복원과 정리 | `restore_flow`, `restore_resolver`, `data_cleanup_controller`, `dialog_coordinator`: 되돌릴 수 없는 동작 재확인, 대화상자 이중 열림 방지 |
| `X2-11` | 화질 분석과 비교 | `frame_compare_controller`, `frame_cache_loader`, `frame_progress_buffer`, `frame_analysis_events`, `frame_review_flags`, `manual_target_controller`, `chip_filter_sync`, `shortcuts_controller`: 캐시 로더가 다른 영상의 결과를 붙이지 않음, 진행 버퍼 비우기 시점 |

#### 세션 `X3-a`: 위젯

- 대상: `src/gui/widgets/` 19개 `filter_bar`, `header_bar`, `footer_bar`, `custom_spinbox`, `header_encode_button`, `collapsible_top_area`, `bento_dashboard`, `row_group_menu`, `analyze_mode_popup`, `shortcut_guide_popover`, `floating_popup`, `bitrate_graph`, `folder_path_button`, `filter_bar_chips`, `edge_fade_overlay`, `eliding_label`, `progress_fill_bar`, `track_slider`, `window_layout`(`path_autocomplete`는 `P5-C`가 봄)

| ID | 대조 항목 | 확인 포인트 |
| --- | --- | --- |
| `X3-01` | 버튼과 접근성 | 아이콘 버튼마다 접근성 이름(명사구)과 툴팁(존댓말), 텍스트 버튼 잔존 목록(3.1절) |
| `X3-02` | 키보드 경로 | `custom_spinbox`, `filter_bar`, `filter_bar_chips`, `track_slider`, 팝업 4종: 탭 이동, Esc 닫기, Enter 확정 |
| `X3-03` | 팝업 위치 | `floating_popup`, `shortcut_guide_popover`, `analyze_mode_popup`, `row_group_menu`: 작은 화면과 다중 모니터에서 화면 밖으로 나가지 않는 계산 |
| `X3-04` | 표시 위젯 | `bitrate_graph`, `bento_dashboard`, `progress_fill_bar`, `eliding_label`, `edge_fade_overlay`, `header_*`, `footer_bar`, `collapsible_top_area`, `window_layout`: 0, 음수, 큰 값, 빈 데이터 표시, 초기 더미 문구 |

#### 세션 `X3-b`: 스타일과 진단

- 대상: `src/gui/styles/` 7개 `qss_dialogs`, `qss_widgets`, `stylesheet`, `icons`, `palettes`, `qss_table`, `qss_preview` / `src/core/diagnostics/` 13개 `session`, `report`, `runtime`, `dev_logging`, `hooks`, `paths`, `dev_report`, `breadcrumbs`, `watchdog`, `native_log`, `settings`, `timings`, `events`

| ID | 대조 항목 | 확인 포인트 |
| --- | --- | --- |
| `X3-05` | 색 토큰 | `qss_*`, `stylesheet`: 색 리터럴은 `palettes`에만, 다크와 라이트 양쪽 대비 |
| `X3-06` | 아이콘 지연 생성 | `icons`: import 시점 디스크 쓰기 없음, 테마 전환 때 다시 그림 |
| `X3-07` | 진단 기록의 개인 정보 | `report`, `dev_report`, `breadcrumbs`, `native_log`, `events`: 홈 경로, 파일 이름, 장치 이름이 보고서와 로그에 남는 범위와 가리기 |
| `X3-08` | 진단 파일과 훅 | `paths`, `settings`, `hooks`, `watchdog`, `runtime`, `timings`, `session`, `dev_logging`: 파일 크기 상한과 오래된 파일 정리, 예외 훅 중복 설치, 감시 스레드 종료 |

#### 세션 `X4-a`, `X4-b`, `X4-c`: `gui` 하위 패키지 보조 모듈(2026-12-02 사용자 결정으로 추가)

- 배경: `P5-C`가 대상 245개 중 211개를 열지 않았고 이유가 일괄 문구였음. 그중 소스 103개는 `X2`, `X3`의 대상도 아님. 이름을 지정한 모듈은 이미 `P3-B`, `P4-B`, `P5-C`가 읽었으므로 이 세션은 **아래 목록의 모듈을 하나도 빠짐없이 열어** 읽음. 테스트는 판정에 필요한 만큼만 대조
- 모듈 목록은 `queue/refs/review-6b/P5-C.md` 5절 "열지 않은 파일" 표의 `src` 항목이 기준(`__init__.py` 제외)
- 한 세션 30개 상한을 표(40개)가 넘지만 표 모듈은 대부분 50~150줄의 작은 파일이라 한 세션으로 둠. 시간 초과면 `X4-a`를 앞뒤로 나눔
- 이미 확정된 지적은 ID만 참조(7.1절, 7.2절)

| ID | 세션 | 대조 항목 | 확인 포인트 |
| --- | --- | --- | --- |
| `X4-01` | a | 모델과 정렬, 필터 | `table_model`, `proxy_model`, `row_spans`, `numeric_buckets`, `table_value_collection`, `column_filters`, `column_filter_values`, `column_filter_popover`, `filter_checklist_widget`, `filter_header_view`: 빈 값, `NaN`, 0, 음수, 같은 값 정렬 안정성, 필터 해제 뒤 원래 순서와 선택 유지, 키보드 조작 |
| `X4-02` | a | 열 상태 왕복 | `column_layout_state`, `column_sizing`, `column_history`, `table_column_resize`, `table_columns`, `group_collapse_state`: 저장 -> 복원 같은 값, 알 수 없는 열 무시, 되돌리기 기록, 숨긴 열이 정렬과 그룹에 남는 방식 |
| `X4-03` | a | 표시 문구와 접근성 | `table_display_values`, `table_cell_tooltips`, `table_tooltips`, `table_column_formats`, `frame_analysis_cells`, `frame_analysis_columns`, `delegates`, `table_cell_fonts`, `table_column_styles`, `reanalysis_blur_delegate`, `table_empty_overlay`, `table_overlay_layout`: 하드코딩 색 0건(팔레트 토큰), `TERMINOLOGY.md` 표준어, 영상 행 상세 정보 툴팁(3.1절), 근거 없는 초기 문구 |
| `X4-04` | a | 상호작용과 수명 | `video_table_view`, `table_actions`, `table_command_actions`, `table_context_menu`, `table_drag`, `table_selection_keeper`, `table_top_restore`, `table_viewport_restore`, `table_relayout`, `table_state_sync`, `table_search_highlight`, `table_grouping`: 신호 한 번만 연결, 없는 파일 처리, 지연 호출은 `call_later`(수명 결합), 더블클릭 재생과 스페이스바 미리 보기 |
| `X4-05` | b | 확인과 되돌릴 수 없는 동작 | `encode_confirm_dialogs`, `encode_resume_dialogs`, `encode_countdown_dialog`, `encode_cleanup_window`, `log_dialog`: 색만으로 알리지 않음(아이콘, 경고 영역, 재확인), 기본 버튼이 안전한 쪽, 취소 경로 |
| `X4-06` | b | 인코딩 진행 부품 | `encode_progress_card`, `encode_progress_chips`, `encode_progress_panels`, `encode_progress_banner`, `encode_graph_legend`, `encode_summary_view`, `encode_impact_tree`, `encode_pending_list`, `encode_flow_layout`, `command_history_panel`: 0, 큰 값, 빈 데이터, 초기 더미 문구, 선과 범례 값 일치, 접근성 이름 |
| `X4-07` | b | 화질 비교 창 부품 | `frame_compare_canvas`, `frame_compare_gl`, `frame_compare_layout`, `frame_compare_meta`, `frame_compare_playback_rules`, `frame_compare_player`, `frame_compare_shortcuts`, `frame_compare_status`, `frame_compare_styles`, `frame_compare_worker`: 워커 취소와 종료 대기, 창 수명, 단축키 중복, 팔레트 토큰, 재생기 소스 정리 |
| `X4-08` | b | 규칙, 내보내기, 정리 | `exception_rule_completer`, `exception_rule_helpers`, `exception_rule_row`, `exception_rules_support`, `export_panel`, `exporters`, `data_cleanup_preview_loader`: 잘못된 규칙식 입력, 내보내기 파일명과 덮어쓰기, 로더 취소 |
| `X4-09` | c | 미리 보기 부품 | `stage`, `video_preview_controls`, `video_preview_overlay`, `preview_keys`, `preview_playback`, `preview_controller`, `preview_window_owner`, `preview_info_items`, `preview_info_presenter`, `preview_settings_panel`, `crop_edit`, `crop_hud`, `crop_overlay`, `crop_resize_guard`: 재생기 소스 해제와 창 파괴 순서, 키 경로, 정보 항목이 `preview_info` 설정 키와 일치(`test_info_keys_match_table_column_ids` 기준), 크롭 편집 경계(영상 밖, 최소 크기) |
| `X4-10` | c | 설정 화면 부품 | `setting_row`, `setting_controls`, `settings_field_bindings`, `settings_form_fields`, `settings_group_card`, `collapsible_section`, `settings_nav`, `settings_search`, `settings_search_controller`, `settings_search_view`, `shortcut_row`, `shortcuts_panel`, `criteria_tuner_panel`, `tuner_slider_row`, `diagnostics_card`, `execution_status`, `execution_texts`: 설정 키 변경 때 동기화 대상(`AGENTS.md` 5절), 범위 경계와 잘못된 입력, 검색 결과가 모든 설정 행을 덮음, 단축키 중복 검출 |

---

## 5. 전 페이즈 공통 횡단 점검

각 페이즈 대조 중 아래 4가지 횡단 규칙을 함께 점검하고 `P6-B`에서 최종 집계함.

1. **계층 및 의존성 (`AGENTS.md` 1절)**:
   - `gui`/`cui` -> `service` -> `core` 단방향 유지, `core` 영역 간 직접 import 금지.
   - 기존 알려진 과제([`TODO.md`](../../../../TODO.md#L106)): [`messages.py`](../../../../src/core/messages.py)의 `storage_probe.py` 역참조 외 신규 역참조가 생겼는지 확인.
2. **모듈 크기 및 구조 건전성 (`AGENTS.md` 1절)**:
   - 1000줄 경계 임박 5건(`video_preview_window.py` 1000, `table_model.py` 1000, `video_table_view.py` 999, `settings_dialog.py` 996, `help_concepts_page.py` 992)과 화이트리스트 20% 초과 2건(`config.py` 836, `glossary_data.py` 744)의 책임 분리 또는 기록 갱신 필요 여부 판정.
3. **테스트 품질 및 커버리지 (`AGENTS.md` 3.2절, 결정 12)**:
   - `check.ps1` 단위 테스트가 FFmpeg 없이 결정적으로 동작하는지, 실제 `data/`, `_ref/`, 레지스트리 비접촉 격리가 유지되는지, Qt 미디어 소스 `release_media_sources` 정리 누락이 없는지 확인.
   - [`test_coverage_exceptions.json`](../../../../scripts/test_coverage_exceptions.json) 잔여 104건 중 이미 해소되었거나 죽은 코드로 제거 가능한 항목 분류.
4. **열린 항목 및 실기 확인 대장 (`docs/plans/done/direct-encoding/PLAN.md` 13.4절)**:
   - 코드만으로 검증할 수 없는 항목(휴지통 없는 드라이브 `QFile.moveToTrash`, 탐색기 다중 선택, 실제 절전/종료 카운트다운, 인코딩 중 메인 창 닫기, 진행 창/F1 라이트와 다크 고DPI 레이아웃, 전체 남은 시간 추정 안정성, 한국어 Windows 태그 칸 및 `moov` 선두 MP4 편집)의 최신 확인 상태를 정리.

---

## 6. 착수 전 사전 확인된 이슈 (이미 발견한 `DOC_DRIFT` / `DEFECT` 후보)

계획 수립 과정에서 실제 코드와 문서를 읽어 이미 확인한 항목임. 도움말과 문서 항목은 9절 카드 및 해당 세션에서 최종 확인하고, 코드로 확정한 결함(`D1`~`D3`)은 검토 세션에서 중복 탐색하지 않고 선행 수정으로 넘김.

1. **`[DEFECT / low]` [`help_guide_pages.py`](../../../../src/gui/help/help_guide_pages.py#L161-L163)**: HDR FAQ에 `"현재 인코딩 설정은 8비트 main 프로파일이라"` 낡은 문구 잔존(`5d-4` 10비트 SDR 유지 반영 필요, 9.2절 `6b-2`).
2. **`[DEFECT / medium]` [`help_guide_pages.py`](../../../../src/gui/help/help_guide_pages.py#L197-L251), [`test_help_sync.py`](../../../../tests/gui/help/test_help_sync.py)**: 주요 기능 표에 `5d-3` ~ `5d-5` 누락(`5d-6` 호환성 기준은 `E0-B`에서 제거하므로 제외), 동기화 테스트에 `5d` 검증 단언 없음(9.2절 `6b-2`와 진행 중인 `205` 병합 결과를 합쳐 `P6-B`에서 최종 판정).
3. **`[DEFECT / medium]` [`help_concepts_page.py`](../../../../src/gui/help/help_concepts_page.py) (992줄)**: 1000줄 하드 상한까지 8줄 여유뿐이어서 `6b` 보강 전 섹션 분리가 선행되어야 함(9.1절 `6b-1`).
4. **`[DOC_DRIFT]` [`docs/plans/done/direct-encoding/PLAN.md`](PLAN.md)**: `4.4절` 설정 표의 세부 반영 상태는 `P1`~`P5-A`에서 대조.
5. **`[DOC_DRIFT]`** `docs/plans/done/direct-encoding/PLAN.md`의 NVENC 축소 설명: CQ 모드에서 `-b:v 0`과 `-bufsize`는 효과가 없음(실행 확인). `E0-A`에서 정리.

코드 대조로 이미 확정한 결함과 보류 항목(검토 세션에서 다시 찾지 않음. `D1`~`D3` 수정 명세는 `docs/plans/done/video-engineering-policy/PLAN.md` 5.1절):

6. **`[DEFECT / medium]` `D1` [`sample_tuner_service.py`](../../../../src/service/sample_tuner_service.py#L100-L111)**: 정밀 결정 캐시의 `plan_signature`에 호환성 기준, 인코더 인자, 프로필, GOP가 없고 목표 키에도 없음. 호환성 기준을 바꿔도 옛 결과를 재사용(`P6A-04`).
7. **`[DEFECT / medium]` `D2` [`encode_plan.py`](../../../../src/core/encode/encode_plan.py)**: AV1로 10비트 SDR 원본을 인코딩하면 8비트로 내려가고, 영향 확인 목록의 사유는 빈 문자열(`P5B-04`, `P5B-05`).
8. **`[DEFECT / low]` `D3` [`messages.py`](../../../../src/core/messages.py#L344), [`models.py`](../../../../src/core/models.py#L209)**: 최대 비트레이트 안내와 여유 배수가 실제 적용 값이 아니라 규격 상한으로 계산됨(`P5B-01`).
9. **`[POLICY_PENDING]`** [`encode_service.py`](../../../../src/service/encode/encode_service.py#L344): 레벨 6.2에서 정밀 결정이 고른 품질값을 크기 추종 보정이 다시 덮어씀. 고치지 않고 `E0-B` 제거로 해소.

---

## 7. 검토 진행 기록판

| 세션 | 대조 기준 커밋 | 판정 요약 (`PASS` / `DEFECT` / `EVOLVED` / `DOC_DRIFT` / `POLICY_PENDING` / `MANUAL_CHECK`) | 주요 발견 및 핸드오프 |
| --- | --- | --- | --- |
| `P1` | `dc0e2d4` | `PASS` 3 / `DEFECT` low 3 / `DOC_DRIFT` 1 / `MANUAL_CHECK` 1 | `high`, `medium` 0. `low`: 빈 테스트 클래스(`tests/cui/test_classifier.py:222`), 로컬 노트북(추적 밖), 지문 모듈 테스트 공백. `ARCHITECTURE.md` 5줄 "분류 트랜잭션". 보고서 `queue/refs/review-6b/P1.md`(수동). 수정 큐 없음, `6b-3`에서 `TODO.md`로 |
| `P2` | `dc0e2d4` | `DEFECT` medium 4, low 3 / `DOC_DRIFT` 2 | `medium` 4건 큐 에이전트 확정(7.2절, 트랙 A 끝 묶음 대기). `low` 3건과 문서 노후 2건은 7.1절. 보고서 `queue/refs/review-6b/P2.md`(수동) |
| `P3-A` | `b1241c4` | `PASS` 2 / `DEFECT` medium 3, low 4(보고서의 high 1건을 큐 에이전트가 medium으로 낮춤) / `DOC_DRIFT` 2 / `MANUAL_CHECK` 3 | `E0-B` 전 앞당김 실행, 호환성 기준 경로는 `EVOLVED`로 제외. `P3-A-D1`(교체 대기 재시도 완료 때 인코딩 지정 미해제)은 누락이 맞지만, 다음 분석의 `sync_designations`(`session.py:348`)가 내용이 바뀐 지정을 `stale`로 판정에서 빼고(`analysis_work_records.py:434-462`), 배치 시작의 `_unchanged`도 크기, 수정 시각이 바뀐 항목을 막아 이중 재인코딩까지 가지 않음 -> `medium`. `medium` 3건은 7.2절, `low` 4건과 문서 노후 2건은 7.1절. 실기 확인 3건(절전 방지와 완료 후 동작, MP4/MOV 탐색기 태그와 재생 중 배치, NVENC 10분 일시중지)은 `6b-3`으로. 보고서 `queue/refs/review-6b/P3-A.md`(수동) |
| `P4-A` | `dc0e2d4` | `PASS` 4 / `DEFECT` low 4 / `POLICY_PENDING` 1 / `DOC_DRIFT` 2 / `MANUAL_CHECK` 3 | `high`, `medium` 0. `low`: 기준값 이중 정의(D1, `config.py`와 `quality_target.py`/`quality_metrics.py`), `sample_points.py` 낡은 주석(D2), `encode_sample_predict.py` 떠도는 주석과 단위 상수 중복(D3), 수동 VR 토글이 같은 파일명의 다른 영상 캐시까지 삭제(D4, `frame_analysis_store.py:568`, 확인함). `POLICY_PENDING`: `libsvtav1` 상수는 12.25절 재검산값으로 승인된 진화(`P5-B`). 넘김: 정밀 결정이 축소 후보 기준 설정을 따르지 않음 -> `P6-A`, `frame_cache_loader.py:54` has_vmaf -> `P4-B`. 보고서 `queue/refs/review-6b/P4-A.md`(수동) |
| `P5-A` | `dc0e2d4` | `PASS` 2 / `DEFECT` medium 2, low 1 / 문서 노후 4 / 실기 확인 4 | `medium` 2건 큐 에이전트 확정(7.2절). `low` 1건과 문서 노후 4건은 7.1절. 실기 확인 4건(PyAV와 CLI 폴백 일치, 회전 휴대폰 영상, HDR 톤 매핑, 20초 미만 로고 시작 영상)은 `6b-3`에서 사람 확인으로. 보고서 `queue/refs/review-6b/P5-A.md`(수동) |
| `P5-B` | `6f5a30e` | `PASS` 1 / `DEFECT` medium 2, low 1(보고서의 medium 4건 중 1건을 low로, 1건을 문서 노후로 바꿈) / `EVOLVED` 2 / `DOC_DRIFT` 4 / `MANUAL_CHECK` 1 | `E0-B`, `D2` 병합 뒤 실행, `P5B-06`(호환성 기준)과 `P5B-04`(AV1 10비트 유지)는 `EVOLVED`. `P5-B-D3`(방안 A, B가 목표에 인코더 크기 계수를 곱함)은 코드가 `corrected_target_kbps`를 최대 비트레이트, 사전 예측, 표시에 한결같이 쓰고 계수는 12.17절 확정값(실제 출력/모델 예측 중앙값)이라 모델 목표에 그대로 1.5를 곱하면 실제 출력 척도와 어긋남 -> 결정 6 서술이 낡은 것으로 보고 `P5-B-DD4`. `P5-B-D4`(연속 배율 분수 근사로 4픽셀 경계 초과)는 산술은 맞지만 경계 바로 아래 배율에서만 4픽셀 큰 후보가 생기고 원본, 배치 영향 없음 -> `low`. `medium` 2건은 7.2절, `low` 1건과 문서 노후 4건은 7.1절. 실기 확인 1건(AV1 10비트 출력의 필터 협상과 최종 스트림)은 `6b-3`으로. 10비트 전용 용량 계수 승인값은 근거 미확인 1건(U5 답변대로 현행값 유지). 보고서 `queue/refs/review-6b/P5-B.md`(수동) |
| `P6-A` | `4876083` | `DEFECT` medium 8, low 2(보고서의 medium 1건을 low로 낮춤) / 이관 `PASS` 1 / `EVOLVED` 1 / 실기 확인 1 | 체크리스트 4개 모두 `DEFECT`. 이관 항목 중 최대 해상도 기준에 따른 후보 크기 선정은 `PASS`, 축소 후보 VMAF/SSIM 기준은 `P6-A-D8`. 호환성 기준 무효화는 `EVOLVED`. `P6-A-D4`(비교 캐시가 후보 품질을 구별하지 않음)는 축소 경로의 `job.quality`가 기준 품질(`evaluator.py:246-250`)이라 기준 품질 변경은 비교 키(`original_quality`)도 바꿈. 같은 기준 품질에서 후보 프로브가 달라지는 경우는 탐색 입력이 키에 없는 `D3`에서만 생김 -> `D3`과 같은 원인으로 `low`, `D3` 수정에 함께 넣음. `medium` 8건은 7.2절, `low` 2건은 7.1절. 실기 확인 1건(합성 패턴의 실제 수렴과 경과 시간)은 `6b-3`으로. 보고서 `queue/refs/review-6b/P6-A.md`(수동) |
| `X1-a` | `b1241c4` | `PASS` 4 / `DEFECT` low 7(보고서의 medium 1건을 큐 에이전트가 low로 낮춤) | `X1-a-D4`(`\\?\`, `\\.\` 경로를 UNC로 오분류)는 코드 확인 결과 앱이 이런 경로를 만들지 않고(`src`에 생성 코드 없음, 폴더 선택은 일반 경로), 사용자가 직접 입력해도 결과는 분석 캐시 미스(재측정)뿐이며 위치 기록은 크기, 수정 시각, 지문으로도 대조하므로 오재사용 없음 -> `low`. 7건 모두 7.1절. 보고서 `queue/refs/review-6b/X1-a.md`(수동) |
| `X1-b` | `b1241c4` | `PASS` 2 / `DEFECT` low 6 | `high`, `medium` 0. `low` 6건은 7.1절. 문서 노후, 실기 확인 없음. 보고서 `queue/refs/review-6b/X1-b.md`(수동) |
| `P3-B` | `3a9ed4c` | `PASS` 1 / `DEFECT` high 1, medium 6, low 1(보고서의 medium 1건을 low로 낮춤) / `EVOLVED` 1 / 실기 확인 3 | `P3-B-D08`(수동 교체 재시도 중 앱 종료)은 `high` 유지: `EncodeController.is_running`과 `shutdown()`이 `_worker`만 보고 `_retry_worker`(`ReplaceRetryWorker`, 자식 `QThread`)를 보지 않아(`encode_controller.py:153-157,293-306`) 조정자가 곧바로 이력, 분석 DB를 닫고(`encode_coordinator.py:523-529`) 창이 닫힘. 실행 중인 `QThread`가 파괴되면 앱이 비정상 종료되고, 원본 보관 정책에서는 원본 이동과 결과 이동 사이(`encode_placement.py:50-57`)에서 끊길 수 있음. 원본은 보관 폴더, 결과는 `.part`로 남고 기록은 교체 대기 그대로라 다음 재시도로 복구되므로 원본 손실은 아님(크래시와 종료 대기 누락으로 `high`). `E2E-1` 전 병합 필수. `P3-B-D06`(열린 창의 시작 버튼이 FFmpeg 미달을 반영하지 않음)은 누르면 `_start_from_window`가 다시 확인해 사유를 알리고 막으므로(`encode_coordinator.py:300-310`) `low`. `medium` 6건은 7.2절, `low` 1건은 7.1절. 실기 확인 3건(FFmpeg 상태와 CPU 재시도 표시, 진행 카드와 그래프, 종료와 교체 재시도)은 `6b-3`으로. 보고서 `queue/refs/review-6b/P3-B.md`(수동) |
| `P4-B` | `3a9ed4c` | `DEFECT` medium 1, low 3(보고서의 medium 2건을 low로 낮춤) / 실기 확인 1 | `P4-B-D2`(새 결과 없는 중단에도 숨긴 열 자동 표시)는 `_maybe_show_columns`가 캐시 결과만으로도 열을 엶을 확인했으나(`frame_analysis_controller.py:767-777,848-860`) 사용자가 다시 숨길 수 있는 열 표시뿐이라 `low`. `P4-B-D4`(스트림 요약이 빈 수동 VR 보호 영상의 MP4 경고 누락)는 `encode_impact.py:246-249`에서 정보 없음으로 넘어감을 확인했으나, 요약이 비는 경우는 저장된 프로브 원문이 없을 때뿐이고 그 영상은 요약의 정보 없음 항목으로 이미 표시되므로 `low`. 이관 항목 `has_vmaf`는 테스트 공백 `low`(`P4-B-D1`). 기존 `P4-A-D4`는 재확인만 하고 중복 집계하지 않음. 실기 확인 1건(150%, 200% 화면 배율의 1:1)은 `6b-3`으로. 보고서 `queue/refs/review-6b/P4-B.md`(수동) |
| `P5-C` | `4876083` | `PASS` 1 / `DEFECT` medium 4, low 1 / `EVOLVED` 1 / 실기 확인 3 | medium 4건 모두 코드로 확인해 유지(7.2절). `low` 1건은 7.1절. 중복 제외: `P3-B-D06`, `P4-B-D2`, `P4-B-D3`. **범위 대비 얕음**: 대상 245개 중 211개를 열지 않았고 이유가 일괄 문구라 PASS(`P5C-01`)와 DEFECT 행의 정상 경로는 읽은 구간에 한함. `gui/table`, `gui/settings`, `gui/dialogs`, `gui/preview` 보조 모듈은 다른 세션의 정독 대상도 아니므로 보충 여부를 사용자가 정함. 실기 확인 3건(단일 창과 테마, 하이브리드 재생과 회전, 휴지통 없는 드라이브)은 `6b-3`으로. 보고서 `queue/refs/review-6b/P5-C.md`(수동) |
| `X2-a` | `dc35afb` | `DEFECT` low 10 / `DOC_DRIFT` 2 / 실기 확인 5 / 미확인 3 | `high`, `medium` 0. 체크리스트 5개 모두 하위 항목에 테스트 공백 등 `low`가 걸려 상위 `PASS` 없음(하위 항목 `PASS` 16). 시작 커밋이 닫은 `P3-B-D01`, `P3-B-D07`은 코드와 테스트로 수정 확인. `X2-a-D1`(메뉴 문구와 `TERMINOLOGY.md` 금지어 불일치)은 코드와 문서 중 어느 쪽이 기준인지 사용자 판단 필요(표가 낡았을 수 있음). `X2-a-D3`(`qInstallMessageHandler`가 처음 설치에서 `None`을 돌려줘 Qt 경고가 터미널 stderr로 안 나감)는 빈 인터프리터 호출로만 확인된 것이라 큐 에이전트가 코드 확인 뒤 판단. 미확인 3건(종료 때 지연 저장 타이머와 DB 닫기 순서, `open_osfhandle` 예외 때 핸들 누수, `shortcuts_controller` 실제 바인딩 중복)은 `X2-b` 결과와 함께 대조. `low` 10건과 문서 노후 2건은 7.1절. 실기 확인 5건(테마 전환, 재생 중 이름 바꾸기, Qt 경고 콘솔 출력, 외부 변경 점검 중 창 닫기, 비정상 종료 막대 가독성)은 `6b-3`으로. 보고서 `queue/refs/review-6b/X2-a.md`(수동) |
| `X2-b` | `dc35afb` | `PASS` 2 / `DEFECT` medium 2, low 8 / `DOC_DRIFT` 1 / 실기 확인 3 / 미확인 2 | medium 2건 모두 코드로 확인해 유지(7.2절). `X2-b-D1`: `set_working_directory`(`main_window.py:709-718`)는 `_restore_flow.start()`만 부르고, `start()`가 미분석 폴더에서 조기 반환할 때(`restore_flow.py:83-84`) 판정기를 취소하지도 세대를 올리지도 않아(`restore_resolver.py:51-52,62-67,75-79`) 앞 폴더 결과가 그대로 전달되고, `apply_resolved`(`restore_flow.py:102-131`)는 결과 폴더를 현재 분류 세션과 대조하지 않음. `add_working_directory`, `_on_recursive_toggled`(688, 693)도 같은 경로. `X2-b-D2`: `build_session`이 `os.path.basename(source_path)`(`frame_compare_controller.py:184`)로 `_find_evaluation`(232-239)을 찾는데 `ev.video.filename`은 논리 상대 경로라, 하위 폴더, 다중 작업 폴더에서 판정을 못 찾거나 같은 이름의 최상위 영상에 붙음. 열기 쪽(`open_row`, 456)은 `resolve_source_filepath`로 짝을 지으므로 같은 함수로 대조 가능. 출력 해상도 지정이 다른 영상에 걸리는 경로(462). `X2-b-D6`(그대로 교체 무확인)은 `TERMINOLOGY.md:200` 승인과 `AGENTS.md` 3.1절 재확인 요구의 충돌이라 사용자 판단 필요. `X2-a` 미확인 중 `shortcuts_controller` 바인딩 중복은 이 보고서도 테스트 공백(`X2-b-D8`)으로만 남김. `low` 8건과 문서 노후 1건은 7.1절. 실기 확인 3건(휴지통 없는 드라이브, 복원 판정 중 폴더 전환, 화질 비교 열기 지연)은 `6b-3`으로. 보고서 `queue/refs/review-6b/X2-b.md`(수동) |
| `X3-a` | `88f5eb1` | `DEFECT` low 10 / `EVOLVED` 1 / 실기 확인 6 | `high`, `medium` 0. 19개 모듈 모두 열람, `X3-01`~`X3-04` 모두 low. 기존 `X2-a-D2`는 ID만. `X3-a-D6`(저장된 `window_geometry`가 ASCII가 아니면 `restore_window_ui_state`의 `.encode("ascii")`가 `MainWindow` 생성 중 `UnicodeEncodeError`)은 코드 확인함(`window_layout.py:330-331`, `main_window.py:205`, 둘레에 `try` 없음, `state_codec.py:586`이 `str()`로만 받음). 크래시이지만 앱이 쓰는 값은 항상 Base64(`session_controller.py:853`)라 정상 사용에서는 나오지 않고 설정 파일을 손으로 고치거나 값이 손상됐을 때만 생기며(`X1-a-D4`와 같은 기준) `X1-a-D1`과 같은 뿌리라 `low` 유지. 다만 한 번 생기면 시작할 때마다 되풀이되므로 low 일괄 처리 때 우선 후보. `X3-a-D5`(분석 전 대시보드 카드의 `0.00 GB 절약` 등 0 표시와 음수 순 절약 문구)는 0을 의도로 볼지 사용자 결정 필요. `low` 10건은 7.1절. 실기 확인 6건(글자 가독성, 팝업 키보드 조작, 스핀박스 Tab 정지 횟수, 다중 모니터 팝업 위치, 라이트/다크 대비, 단축키 안내 팝오버 호버 전용)은 `6b-3`으로. 보고서 `queue/refs/review-6b/X3-a.md`(수동) |
| `X3-b` | `88f5eb1` | `PASS` 1 / `DEFECT` low 9 / `DOC_DRIFT` 2 / 실기 확인 2 | `high`, `medium` 0. 20개 모듈 모두 열람. `X3-06`(아이콘 지연 생성, 테마 전환 다시 그림)은 `PASS`, `X3-05`, `X3-07`, `X3-08`은 low. 기존 `X2-a-D2`, `X2-a-D3`는 ID만. 코드 확인: `X3-b-D9`(`dev.log`가 `app.log`와 같은 `src` DEBUG를 이중 기록)는 `ensure_file_logging()`이 개발자 모드와 무관하게 앱 시작에서 불려(`src/gui/__init__.py:89`) 전제가 맞음. `X3-b-D3`(`search-dark.svg`, `search-light.svg`)은 저장소 텍스트 검색에서 참조 0건. `X3-b-D1`(낮은 대비 8곳, 다크 2.94 등)은 표시 문제(읽을 수는 있음)라 `low` 유지, 색 조정은 사용자 확인이 필요한 디자인 결정. 호스트 이름과 사용자 이름은 어디에도 기록하지 않음. `low` 9건과 문서 노후 2건은 7.1절. 실기 확인 2건(두 테마 8곳 가독성, 개발자 모드 두 인스턴스의 `dev.log` 순환)은 `6b-3`으로. 보고서 `queue/refs/review-6b/X3-b.md`(수동) |
| `X4-a` | `66defe5` | `PASS` 2 / `DEFECT` low 7 / `DOC_DRIFT` 2 / 실기 확인 3 / 미확인 3 | `high`, `medium` 0. 40개 모듈 모두 열람. `X4-01`, `X4-03`은 low(테스트 공백과 접근성 이름 부재), `X4-02`, `X4-04`는 `PASS`. `X4-a-D5`(활성 화면 "전체" 값이 코드는 `-`)는 코드 확인 결과 `6e0ef9c`(2026-11-25 "활성 화면 전체를 -로 표시")의 의도된 변경이고 `TERMINOLOGY.md` 608, 661줄만 `전체`로 낡음 -> 문서 노후로 바꿈. `X4-a-D6`(`table_model.py` 997줄, `video_table_view.py` 999줄, `table_grouping.py` 969줄)은 줄 수 확인함: 하드 상한 1000줄 이하라 위반은 아니나 예외 등재가 없어 이 세 파일을 고치는 작업은 먼저 응집 단위 분리가 필요(현재 확정 큐 묶음은 이 파일들을 건드리지 않음). `low` 7건과 문서 노후는 7.1절. 실기 확인 3건(열 머리글 필터 버튼, 재분석 블러 표현, 12px 겹침 아이콘 배치)은 `6b-3`으로. 보고서 `queue/refs/review-6b/X4-a.md`(수동) |
| `X4-b` | `66defe5` | 모듈 `PASS` 13 / `DEFECT` medium 1, low 18(보고서의 medium 1건을 low로 낮춤) / `EVOLVED` 1 / 실기 확인 9 | 32개 모듈 모두 열람. `X4-b-D2`(시점 A를 불러온 뒤 B를 요청하고 끝나기 전에 A로 돌아오면 B 프레임이 남음)는 `medium` 유지: `request`가 `_is_loaded(A)`면 거짓만 돌려주고 `_pending`, 디바운스, 실행 중 워커를 건드리지 않으며(`frame_compare_worker.py:193-194`), B 결과는 최신 `request_id`라 반영되고 `_loaded`가 B가 됨(256-265). 화면 위치와 다른 프레임으로 화질을 판단하게 됨(결정 34). `X4-b-D1`(진행 카드의 일시중지, 중지, 범례 안내 아이콘이 테마 전환 뒤 옛 색)은 코드 확인함: 아이콘은 만들 때 활성 팔레트 `text_primary`로 한 번 그려지고(`encode_progress_card.py:350-351,380`, `icons.py:178-193`) `JobCard.apply_palette`(483-497)는 다시 그리지 않음. 다만 인코딩 창을 연 채 테마를 바꾼 경우의 현재 카드 아이콘 대비뿐이고, 버튼은 동작하며 툴팁과 접근성 이름이 있고 다음 카드는 새 색으로 만들어지므로 `low`. 해석이 필요한 low(`D3` 이어 하지 않음 재확인, `D11` 명령 기록 영상 열 동작, `D18` 스위치 키보드 조작)는 low 일괄 결정 때 함께. 기존 확정 지적과 같은 것은 ID만(`P5-B-D1`, `P4-B-D3`, `P5-C-D4`, `P2-D7`, `P3-B-D02`). `low` 18건은 7.1절, 실기 확인 9건은 `6b-3`으로. 보고서 `queue/refs/review-6b/X4-b.md`(수동) |
| `X4-c` | `66defe5` | `DEFECT` medium 2, low 5 / `DOC_DRIFT` 2 / 실기 확인 4 / 미확인 2 | 31개 모듈 모두 열람(하위 확인 25개 중 `PASS` 18). medium 2건 모두 코드로 확인해 유지(7.2절). `X4-c-D1`: `NAME_CONFLICT_CHOICES`가 `번호 붙여 저장 (기본)`(`execution_texts.py:139`)인데 기본값은 `DEFAULT_NAME_CONFLICT_POLICY = NAME_CONFLICT_SKIP`(`config.py:446`). 사용자가 같은 이름 결과를 번호로 남긴다고 알지만 실제로는 건너뜀. `X4-c-D2`: `restore_defaults`(`criteria_tuner_panel.py:359-385`)가 표준 입력 행까지 되돌리지만 `criteria_changed`만 내보내고, 설정 창은 `criteria_changed`를 먼저 보낸 뒤 `_auto_save(notify=False)`(`settings_dialog.py:759-765`)라 `settings_applied`가 없음. 메인 창 `apply_criteria`(`session_controller.py:559-577`)는 판별 기준 6개만 합치고 `persist()`하므로 표준 행 값은 실행에 반영되지 않고, 다음 메인 창 저장 때 옛 값이 파일에 다시 쓰임. 보고서가 지적한 `P3-B-D03` 해소는 확인함: `48418a6`(squash)이 `P3-B-D02`, `D03`, `D05`를 함께 병합(7.2절 표시). `low` 5건과 문서 노후 2건은 7.1절. 실기 확인 4건(판별 기준 스핀박스 직접 입력 재평가, 여백 편집 중 창 크기 조절, 겹침 글자와 팝업 대비, 소유 창 소멸 뒤 파괴)은 `6b-3`으로. 보고서 `queue/refs/review-6b/X4-c.md`(수동) |
| `P6-B` | `88f5eb1` | `DEFECT` medium 3, low 5 / `EVOLVED` 2 / `DOC_DRIFT` 6 / 실기 확인 1 | 28개 파일 모두 열람. `P6B-01`, `P6B-02`, `P6B-04`는 low, `P6B-03`은 medium, `P6B-05`는 문서 노후. 호환성 기준 잔여 문구 0건은 `EVOLVED`(`E0-B`). `6b-1` 분할(234+80+420+351줄)은 응집 양호. medium 3건 모두 `glossary_data.py`에서 코드로 확인해 유지(7.2절): 사용자가 보는 용어 사전이 실제 동작이나 위치와 다르게 안내함(`X4-c-D1`과 같은 기준). `P6-B-D1`(`HDR 보존` 사유가 8비트 고정, `:165`)은 `f1d4e08`이 FAQ만 고쳐 남음. `P6-B-D2`(`활성 화면` 값 `전체`, `:650-651`)는 표 셀 `-`(`6e0ef9c`)와 다르고 `X4-a`의 `TERMINOLOGY.md:608,661` 문서 노후와 같은 뿌리. `P6-B-D3`(`where`의 `첫 번째 탭`, `두 번째 탭`, `:504,574,584,607,617`)은 `NAV_CATEGORIES`(`settings_nav.py:54-60`) 5범주와 다르고 같은 파일 다른 항목은 범주 이름을 씀. `P6-B-D4`의 `10비트 SDR 과화질 여유` 문구(`:693`, 설정 UI `settings_advanced_cards.py:422`도 같음)는 `D1`과 같은 오해를 주지만 보고서 low 유지. 기존 지적(`P1-D1`, `P2-D1`/`D4`, `P2-DD1`, `P3-A-DD1`/`DD2`, `P5-B-DD1`/`DD2`/`DD4`)은 ID만. `low` 5건과 문서 노후 6건은 7.1절. 실기 확인 1건(도움말 4탭 두 테마 가독성과 앵커 위치)은 `6b-3`으로. 보고서 `queue/refs/review-6b/P6-B.md`(수동) |
| `E2E-1` | `4abb4b4` | 표 13개 항목 모두 합격 / `DEFECT` low 1 / `DOC_DRIFT` 1 / 실기 확인 2 | `high` 0건. 새 스크립트 `all` 34초와 `video7` 실물 1건 8초, 기존 시나리오 `tracks`, `tags`, `pause`, `failures` 약 50초(`all`은 `manual` 단계 `EOFError`로 개별 실행). 모든 행 `.part` 0개, 실패와 건너뜀 행 원본 sha256 무변경, `archive_original` x 4가지 정책 모두 `failed`(`보관 폴더에 같은 이름의 파일이 있음`), 10비트 SDR 출력 10비트 유지. 급증 행은 관측되지 않아 해당 없음. `tracks`, `pause`, `failures`는 12.x절에 기대값 기록이 없어 불변식 기준으로 판정. `preview`, `manual`은 사람 확인. 보고서 `queue/refs/review-6b/E2E-1.md` |

### 7.1 `low` 누적 목록

- 사용자 결정(2026-12-02): `low`는 수정하지 않고 보고서마다 빠짐없이 아래에 쌓음. 처리 방식(정리 카드 묶음, `TODO.md` 이관, 기존 카드에 합치기)은 점검이 끝난 뒤 사용자가 한 번에 정함(9.3절 4번 전에)
- 세션이 끝나면 큐 에이전트가 보고서의 `low` 결함과 문서 노후를 이 표에 옮김. ID는 보고서의 것을 그대로 씀

| 출처 | ID | 한 줄 요약 | 위치 |
| --- | --- | --- | --- |
| `P1` | `P1-D1` | 내용 없는 테스트 클래스 `TestDownscaleClassification` | `tests/cui/test_classifier.py:222` |
| `P1` | `P1-D2` | 추적 밖 로컬 `classify.ipynb`가 제거된 `pseudo_classify_mode()` 호출(저장소 수정 불필요) | `classify.ipynb:24` |
| `P1` | `P1-D3` | 지문 모듈 전용 테스트 없음, 서비스 `excluded_dirnames` 값 단언 없음 | `src/core/analysis/file_fingerprint.py:11`, `src/service/classifier_service.py:301` |
| `P1` | `P1-DD1` | `ARCHITECTURE.md` 5줄 "분류 트랜잭션" 낡음 | `ARCHITECTURE.md:5` |
| `P4-A` | `P4-A-D1` | 기준값이 상수와 `config.py` 기본값 리터럴로 이중 정의(98.0/0.996, 여유 0.15/0.10), `quality_metrics.py`의 두 여유 상수는 `src`에서 미사용 | `src/core/config.py:121-128,249-256`, `src/core/quality_target.py:54-55`, `src/core/evaluation/quality_metrics.py:26-28` |
| `P4-A` | `P4-A-D2` | `sample_points.py` 주석이 확정 임계값을 "초기값, 4단계 보정 대상"으로 적음 | `src/core/sample_points.py:4,19,21,67` |
| `P4-A` | `P4-A-D3` | 폐기 배수 주석이 엉뚱한 상수 위에 있고 단위 상수(`BITS_PER_KBIT` 등) 중복 정의 | `src/service/encode/encode_sample_predict.py:35-38` |
| `P4-A` | `P4-A-D4` | 수동 VR 토글이 같은 파일명의 다른 영상 캐시까지 삭제(재측정 비용만, 사용자가 `medium` 승격 여부 판단), 테스트 독스트링과 단언이 반대 | `src/service/frame_analysis_store.py:568`, `tests/service/test_frame_analysis_store.py:347` |
| `P4-A` | `P4-A-DD1`, `DD2` | 이 문서 4.4절의 `P4A-05`(재사용 판정은 `frame_analysis_service`), `P4A-01`(10비트 여유는 정책값, AV1 상수는 12.25절) 설명이 낡음(4.4절을 고쳐 해소함) | `docs/plans/done/direct-encoding/REVIEW_6B.md` 4.4절 |
| `P2` | `P2-D5` | `collect_setting_bounds()["baseline_cq"]` 경계 단언 없음, `quality_metrics.py` 전용 테스트 없음(기존 예외) | `tests/core/test_config.py:248-279` |
| `P2` | `P2-D6` | `evaluator.py` 지역 변수 `use_cq26` 잔존, 예외/이미 인코딩/HDR 동시 성립 우선순위 테스트 없음 | `src/core/evaluation/evaluator.py:146`, `tests/core/evaluation/test_classification_policy.py:66` |
| `P2` | `P2-D7` | 예외 조건식 `_SAFE_PREDICATE_ERRORS`에 `OverflowError` 없음(`10**420`급 식을 일부러 써야 발생해 `low` 유지) | `src/core/evaluation/exception_rules.py:426` |
| `P2` | `P2-DD1` | `docs/plans/done/direct-encoding/PLAN.md` 결정 4(170줄), 5.2절(464줄)의 `CQ23.9 재인코딩` 표기가 5c 뒤 처리 종류와 품질값 열 분리와 어긋남 | `docs/plans/done/direct-encoding/PLAN.md` |
| `P2` | `P2-DD2` | `protect_cq_value` 독스트링이 연속 규칙 상한 표시에도 쓰이는 것처럼 읽힘(`P2-D4`와 함께 정리) | `src/core/quality_target.py:131-136` |
| `P5-A` | `P5-A-D3` | HDR 지표 명령의 아무 실패나 stderr에 `zscale`이 있으면 "톤 매핑 필터 없음"으로 분류(`Stream mapping:` 줄에 늘 들어감). HDR은 항상 보존이라 인코딩 영향 없음 | `src/core/analysis/hdr_tone_map.py:72-78`, `src/core/analysis/frame_analysis_runner.py:287-290,337-340` |
| `P5-A` | `P5-A-DD1` | `docs/plans/done/direct-encoding/HISTORY.md` 5.5절 `5a-2` 1항의 CLI 폴백이 `blackframe,cropdetect`로 적힘. 실제는 PGM 회색조 1장과 `luma_frame_stats` | `docs/plans/done/direct-encoding/HISTORY.md:755` |
| `P5-A` | `P5-A-DD2` | 결정 20, `5b` 1항의 합집합이 순수 `min/max`로 적힘. 실제는 3/4 다수 두께와 어두운 근거 규칙, `여백 확인 필요` 보류 | `docs/plans/done/direct-encoding/HISTORY.md` 결정 20, `src/core/analysis/frame_analysis.py:473-511` |
| `P5-A` | `P5-A-DD3` | 결정 19 3항의 VMAF 역상승이 "바로 윗 규격 1개"로 적힘. 실제는 통과할 때까지 한 규격씩 위로 | `docs/plans/done/direct-encoding/HISTORY.md:178`, `src/core/analysis/frame_analysis_runner.py:681-711` |
| `X1-b` | `X1-b-D1` | `cached_report_job`이 `_resolve_encoded_evidence_for`에 취소를 넘기지 않아 취소가 지연됨(잘못된 결과는 없음) | `src/service/classifier_service.py:738-740` |
| `X1-b` | `X1-b-D2` | 본문 없는 빈 테스트 메서드 `test_crop_review_hold_applies_only_to_original_replacement` | `tests/service/test_classifier_service.py:750-751` |
| `X1-b` | `X1-b-D3` | 지정 해제 뒤 `export_designations`에서 빠지는지 검증하는 테스트 없음 | `tests/service/test_designations_backup.py:59-175` |
| `X1-b` | `X1-b-D4` | `designations_backup.py`에 프로덕션 호출처가 없고, `import_designations`의 `_current_videos`가 제외 폴더를 건너뛰지 않음(UI 연결 때 함께 검토) | `src/service/designations_backup.py:66-120,174-202` |
| `X1-b` | `X1-b-D5` | `encode_ports.py` 전용 테스트 없음(기존 예외) | `src/service/encode/encode_ports.py:50-61` |
| `X1-b` | `X1-b-D6` | `frame_analysis_schema.py`, `frame_override_rows.py`가 공용 `transaction()` 대신 `BEGIN IMMEDIATE`를 중복 작성 | `src/service/frame_analysis_schema.py:455-461`, `src/service/frame_override_rows.py:306-323` |
| `P5-A` | `P5-A-DD4` | 결정 19, 12.19절이 검은 여백 스캔을 늘 9지점으로 전제. 실제는 측정 구간과 같아 20초 미만 1지점(`P5-A-D2` 수정과 함께 갱신) | `docs/plans/done/direct-encoding/HISTORY.md`, `docs/plans/done/direct-encoding/MEASUREMENTS.md` 12.19절 |
| `X1-a` | `X1-a-D1` | `ui.filters.search`, `window_geometry`, `table_header_state`가 비문자열 값을 기본값 대신 `str()`로 받아들임 | `src/core/settings/state_codec.py:577,586-587` |
| `X1-a` | `X1-a-D2` | `ui_state.py` 메타데이터 설명 낡음(`settings_tab` 0..3, `help_tab` 0..2, `analyze_mode`에 `frame` 누락), 대응 테스트 없음(기존 예외) | `src/core/settings/ui_state.py:64-80,174,178,264` |
| `X1-a` | `X1-a-D3` | `run_ffprobe`가 비 JSON 출력에서 `DomainRuntimeError(PROBE_INVALID_OUTPUT)` 대신 `JSONDecodeError`를 올림(호출처가 잡아 크래시 없음) | `src/core/analysis/prober.py:170-175` |
| `X1-a` | `X1-a-D4` | 장치, 확장 길이 접두사(`?`, `.` 접두사 경로)를 일반 UNC로 오분류해 다른 `volume_id` 생성(보고서 medium, 큐 에이전트가 low로 낮춤: 앱이 만들지 않는 경로이고 결과는 캐시 미스뿐) | `src/core/analysis/volume_identity.py:136-147,285-290` |
| `X1-a` | `X1-a-D5` | `default_log_file_path`가 테스트에서 실행되지 않음(기존 예외) | `src/core/logging_setup.py:121-123` |
| `X1-a` | `X1-a-D6` | `compare_natural_order`, `compare_natural_tokens`가 `src`에서 미사용, `sorting.py`, `exceptions.py` 대응 테스트 없음(기존 예외) | `src/core/sorting.py:36-56` |
| `X1-a` | `X1-a-D7` | 시간 포맷터가 `NaN`/`Inf`에서 `ValueError`, `format_duration_seconds`, `format_size_header` 테스트 없음 | `src/core/formatting.py:52-78,107-118`, `src/core/eta.py:151-159` |
| `P3-A` | `P3-A-D4` | [7.2절 `P5-B-D2` 묶음으로 이관] 정밀 결정, 사전 예측 상향으로 품질값이 바뀌어도 `plan.tag_value`의 `q=`를 갱신하지 않아 출력 태그 상세 값이 실제 품질값, 이력과 다름(`encode_quality_tuner.py:326,374`는 `with_tag_quality`로 갱신함) | `src/service/encode/encode_service.py:328-332,388-390` |
| `P3-A` | `P3-A-D5` | [7.2절 `P5-B-D2` 묶음으로 이관] 완료 사유 결합에서 `tag_notice or tuning_reason`으로 조정 사유가 사라지고, `PASS_SURGE`는 `tag_notice`, `downgrade_reason`을 빠뜨림(`_join_reasons` 미사용) | `src/service/encode/encode_service.py:587,610-614` |
| `P3-A` | `P3-A-D6` | 테스트 공백: 취소 중 HW 실패 때 CPU 재시도 금지, `prevent_sleep(True)` 상태 플래그와 복원, `process_priority` 5단계 중 3단계 | `tests/service/encode/test_encode_service.py:613-621`, `tests/core/encode/test_power_state.py:155-161`, `tests/core/encode/test_encode_process.py:81-86` |
| `P3-A` | `P3-A-D7` | 테스트 공백: `-map_metadata 0`, `-map_chapters 0`, `-color_trc`, `-colorspace` 단언 없음 | `tests/core/encode/test_encode_command.py:146-246` |
| `P3-A` | `P3-A-DD1` | `docs/plans/done/direct-encoding/PLAN.md` 4.4절의 `output_dirname` 기본값이 `_재인코딩결과`로 적힘. 코드 기본값은 `_인코딩결과` | `docs/plans/done/direct-encoding/PLAN.md` 4.4절, `src/core/config.py:457,459` |
| `P3-A` | `P3-A-DD2` | `docs/plans/done/direct-encoding/PLAN.md` 4.4절 `EncodePlan` 설명의 "5단계 추가 예정: `crop`, 10-bit 프로필 값"이 미완료 표현으로 남음 | `docs/plans/done/direct-encoding/PLAN.md` 4.4절 |
| `P5-B` | `P5-B-D4` | 연속 배율을 분모 10000 이하 분수(`limit_denominator`)로 근사한 뒤 4의 배수로 내려, 경계 바로 아래 배율이 경계값으로 올라감(1920x1080, 배율 0.899999 -> 1724x968이어야 할 후보가 1728x972). 보고서 medium, 큐 에이전트가 low로 낮춤: 4픽셀 큰 후보뿐이고 원본, 배치 영향 없음 | `src/core/resolution_tiers.py:16,212-220` |
| `P5-B` | `P5-B-DD1` | E0-B 뒤에도 auto/l62 선택, 보정 실패 경로, 삭제 모듈을 현행 점검 대상으로 적음 | `docs/plans/done/direct-encoding/PLAN.md:272,286,498,601`, `docs/plans/done/direct-encoding/REVIEW_6B.md:137,159,410,419` |
| `P5-B` | `P5-B-DD2` | 5d 요약이 lanczos 계열과 12.21절을 안내. 실제는 12.25절 확정표의 bicubic 유지 | `docs/plans/done/direct-encoding/PLAN.md:178,483,488` |
| `P5-B` | `P5-B-DD3` | 5e 완료 명세가 원본 보존 행의 명령도 복사한다고 적음. 현행은 인코딩 대상만 예정 명령 제공 | `docs/plans/done/direct-encoding/HISTORY.md:869` |
| `P5-B` | `P5-B-DD4` | 결정 6 방안 A, B와 4.5절 점검식이 `target_optimal_kbps`에 1.5, 1.15를 곱한다고 적음. 코드와 도움말은 보정 목표(`corrected_target_kbps`, 12.17절 인코더 크기 계수)에 곱함(보고서 `P5-B-D3` medium을 문서 노후로 바꿈) | `docs/plans/done/direct-encoding/PLAN.md:189-190`, `docs/plans/done/direct-encoding/REVIEW_6B.md:414-415` |
| `P3-B` | `P3-B-D06` | 열린 인코딩 창의 시작 버튼이 대상 수만 보고 FFmpeg 미달을 반영하지 않음(누르면 조정자가 다시 확인해 사유를 알리고 막음). 보고서 medium, 큐 에이전트가 low로 낮춤 | `src/gui/controllers/encode_coordinator.py:300-310`, `src/gui/dialogs/encode_progress_window.py:253-256,512-533` |
| `P4-B` | `P4-B-D1` | SSIM 대체 캐시가 GUI 캐시 복원(`frame_cache_loader`) 뒤에도 같은 지표로 표시되는지 단언하는 테스트 없음(동작은 저장된 `metric_used`를 씀) | `src/gui/controllers/frame_cache_loader.py:47-57,127-132` |
| `P4-B` | `P4-B-D2` | 기존 캐시만 있고 새 결과 없이 첫 화질 분석을 중단해도 숨긴 활성 화면, 축소 후보 열을 자동 표시하고 폴더별 자동 표시 기회를 써 버림. 보고서 medium, 큐 에이전트가 low로 낮춤(열 표시뿐) | `src/gui/controllers/frame_analysis_controller.py:767-777,848-860` |
| `P6-A` | `P6-A-D4` | 축소 비교 캐시 키가 원본 품질과 두 계획 서명만 쓰고 후보 프로브 품질을 넣지 않음. 기준 품질이 바뀌면 원본 품질도 바뀌어 키가 달라지므로 실제로는 `D3`(탐색 입력 누락)에서만 생김. 보고서 medium, 큐 에이전트가 low로 낮추고 `D3` 수정 묶음에 함께 넣음 | `src/service/sample_tuner_service.py:106-116,594-620` |
| `P6-A` | `P6-A-D10` | 캐시 판 회귀 테스트가 5판을 4판으로 되돌려도 통과(4판 행을 현재 키로 조회해 미적중을 단언하는 테스트 없음) | `tests/service/test_sample_tuner_service.py:683-713` |
| `P5-C` | `P5-C-D4` | BMP 폴백의 두 FFmpeg 추출에서 비교 대상 쪽이 먼저 실패해도 원본 추출의 `result()`를 먼저 기다려 취소와 오류 안내가 늦음(반대 순서 테스트 없음) | `src/service/frame_compare_service.py:470-496` |
| `P4-B` | `P4-B-D4` | 스트림 요약이 빈 영상은 영향 집계에서 정보 없음으로 넘어가 수동 VR 보호를 지정해도 MP4 입체 정보 소실 경고가 없음. 보고서 medium, 큐 에이전트가 low로 낮춤(요약이 비는 경우가 드물고 정보 없음으로 이미 표시) | `src/core/encode/encode_impact.py:246-249,284-285` |
| `X2-a` | `X2-a-D1` | 메뉴 문구가 `TERMINOLOGY.md` 금지어와 같음("시스템 설정 따라가기", "기본 정렬로 복원", "검색 포커스", "예외 규칙 편집기...", "정밀 분석 (키프레임 포함)", "작업 폴더 열기..."). 코드와 문서 중 어느 쪽이 기준인지 사용자 결정 필요, 같은 문구가 단축키 설정과 우클릭 메뉴에도 있음 | `src/gui/menus/menu_view.py:88,140`, `menu_edit.py:38,52`, `menu_analysis.py:14,66`, `menu_file.py:39` |
| `X2-a` | `X2-a-D2` | 팔레트 밖 색 리터럴 `ON_ACCENT_COLOR`(`#FFFFFF`), 헤더 아이콘이 팔레트 `text_on_accent` 대신 이 상수를 직접 씀 | `src/gui/constants.py:69`, `src/gui/widgets/header_bar.py:874`, `src/gui/styles/palettes.py:5,107` |
| `X2-a` | `X2-a-D3` | `qInstallMessageHandler`가 처음 설치에서 `None`을 돌려줘 이전 핸들러가 없으면 Qt 경고가 stderr로 안 나감(독스트링은 그대로 넘긴다고 적음). 빈 인터프리터 호출로만 확인 | `src/gui/diagnostics_qt.py:152,156-166` |
| `X2-a` | `X2-a-D4` | 창 종료가 외부 변경 점검 스레드를 취소하지 않음(`_external_resync.reset()` 미호출). 큰 폴더 점검 중 종료에서만, 크래시는 코드만으로 확정 못 함 | `src/gui/main_window.py:936-957`, `src/gui/controllers/external_resync.py:129-163` |
| `X2-a` | `X2-a-D5` | `closeEvent`의 `can_close` 거절, 종료 순서, 이벤트 필터 해제를 단언하는 `MainWindow` 수준 테스트 없음 | `tests/gui/test_gui_window_workflow.py:322-384` |
| `X2-a` | `X2-a-D6` | 쓰이지 않는 콜백 필드 `on_frame_analysis_selected`, `on_frame_analysis_all`과 빈 람다 슬롯(실제 핸들러는 컨트롤러가 따로 연결) | `src/gui/menus/menu_callbacks.py:60-61`, `menu_analysis.py:89-110`, `frame_analysis_controller.py:949-952` |
| `X2-a` | `X2-a-D7` | 최근 폴더 메뉴(현재 폴더 비활성, 다중 폴더, 작업 중 전체 비활성, 빈 목록)와 `action_id` 중복 덮어쓰기를 단언하는 테스트 없음 | `src/gui/menus/dynamic_menus.py:47-89`, `menu_base.py:73` |
| `X2-a` | `X2-a-D8` | `CARD_BORDER_PX` 사용처 0건, `browse_directory` 테스트 없음(기존 예외) | `src/gui/constants.py:59,122,185-190` |
| `X2-a` | `X2-a-D9` | `open_log_file`의 `openUrl` 실패 경고 분기에 테스트 없음 | `src/gui/log_file.py:22-27` |
| `X2-a` | `X2-a-D10` | 아이콘 갱신이 최근 목록 비우기 항목을 문구 문자열 비교로 고름(`is` 비교로 대체 가능) | `src/gui/menus/menu_bar.py:189-194`, `menu_file.py:60` |
| `X2-a` | `X2-a-DD1` | `TERMINOLOGY.md` 656-657줄이 폐기된 "검은 여백 감지" 메뉴 이름을 적음(현행은 "선택 영상 여백 감지") | `TERMINOLOGY.md:656-657` |
| `X2-a` | `X2-a-DD2` | `X2-a-D1` 기준 결정 뒤 `TERMINOLOGY.md` 93, 111, 116, 117줄 갱신 필요(660줄 "정밀 분석 (키프레임 + 검은 여백)"도 93줄과 서로 다름) | `TERMINOLOGY.md:93,111,116,117,660` |
| `X2-b` | `X2-b-D3` | 메시지 없는 예외(`RuntimeError()` 등)로 끝난 인코딩 배치가 `BatchFinished.error == ""`라 정상 종료로 처리되어 완료 후 동작이 실행됨(화질 분석 워커는 `type(error).__name__`으로 막음) | `src/gui/controllers/encode_worker.py:44-49`, `encode_controller.py:113-115` |
| `X2-b` | `X2-b-D4` | 창 종료가 복원 판정(`_restore_flow.cancel()`)을 취소하지 않음(daemon 스레드, 실사용 영향 작음) | `src/gui/main_window.py:936-957`, `src/gui/controllers/restore_resolver.py:55-60` |
| `X2-b` | `X2-b-D5` | 진행 창의 휴지통 이동, 이어 하지 않음에서 옮기기 실패가 작업 기록에만 남고 화면 안내 없음(파일은 지워지지 않음) | `src/gui/controllers/encode_cleanup.py:55-67,81-88`, `encode_item_actions.py:141-152` |
| `X2-b` | `X2-b-D6` | `그대로 교체`가 재확인 없이 배치. `TERMINOLOGY.md:200` 승인 동작과 `AGENTS.md` 3.1절 재확인 요구가 충돌, 사용자 결정 필요 | `src/gui/controllers/encode_item_actions.py:101-110` |
| `X2-b` | `X2-b-D7` | `ClassifierWorker.run()` 취소, 알 수 없는 작업, 예외 분기와 `TaskRunner.shutdown()` 시간 초과 폴백, `handle_cancelled` 호스트 호출 단언 없음 | `tests/gui/controllers/test_worker.py`, `test_task_runner.py` |
| `X2-b` | `X2-b-D8` | 대화상자 재사용, 팝오버 토글, `ResultFeed.record` 중복 방지 단언 없음, `shortcuts_controller.py` 전용 테스트 없음(기존 예외) | `tests/gui/controllers/test_dialog_coordinator.py`, `test_encode_result_feed.py`, `src/gui/controllers/shortcuts_controller.py` |
| `X2-b` | `X2-b-D9` | 작업 폴더를 비우면 버려지는 분류 세션의 `close()`가 불리지 않음(DB 연결을 가비지 수집에 맡김) | `src/gui/controllers/session_controller.py:188-192` |
| `X2-b` | `X2-b-D10` | 데이터 정리 `busy_reason()`이 `EncodeController.is_running`(`_worker`만)을 봐 수동 교체 재시도 중에도 정리를 열 수 있음(`P3-B-D08` 잔여, DB 경합 범위 미확인) | `src/gui/controllers/data_cleanup_controller.py:275-284`, `encode_controller.py:154-157` |
| `X2-b` | `X2-b-DD1` | `TERMINOLOGY.md` 6.17절 `5a` 행이 폐기된 "검은 여백 확인"을 적음(코드는 "여백 확인"). `docs/plans/done/direct-encoding/HISTORY.md:180,757,937`은 승인 기록이라 원문 보존 여부 사용자 판단 | `TERMINOLOGY.md:652` |
| `X4-a` | `X4-a-D1` | `comparable_sort_key`가 NaN을 막지 않아 정렬 순서가 불안정해질 수 있음(NaN이 모델 값으로 실제 나오는지 미확인), NaN과 빈 값 정렬 테스트 없음 | `src/gui/table/table_display_values.py:76-85` |
| `X4-a` | `X4-a-D2` | 팝오버, 헤더, 그룹 표, 표 뷰의 키보드 조작 단언 테스트 없음(Return 처리만 `test_video_table_view.py:81,91`) | `tests/gui/table/` |
| `X4-a` | `X4-a-D3` | 전용 테스트가 없는 모듈 7개(`filter_checklist_widget`, `numeric_buckets`, `table_column_styles`, `table_drag`, `table_empty_overlay`, `table_overlay_layout`, `table_tooltips`), 모두 기존 예외 | `scripts/test_coverage_exceptions.json:38-44` |
| `X4-a` | `X4-a-D4` | 이름 열의 확인 아이콘과 여백 확인 경고 아이콘에 접근성 이름이 없고 툴팁으로만 안내(접근성 이름은 활성 화면 열만), 단언 테스트 없음 | `src/gui/table/frame_analysis_cells.py:108-146` |
| `X4-a` | `X4-a-D6` | `table_model.py` 997줄, `video_table_view.py` 999줄, `table_grouping.py` 969줄로 하드 상한 1000줄에 근접, 예외 등재 없음. 한 줄만 늘어도 `verify_module_size.py`가 막음 | `src/gui/table/table_model.py`, `video_table_view.py`, `table_grouping.py` |
| `X4-a` | `X4-a-D7` | `os.startfile` 실패(`OSError`) 경로 테스트 없음 | `tests/gui/table/test_table_actions.py:196-201`, `src/gui/table/table_actions.py:26-34` |
| `X4-a` | `X4-a-DD1` | `TERMINOLOGY.md` 608, 661줄이 활성 화면 열의 전체 프레임 값을 `전체`로 적음. 코드는 `-`(`6e0ef9c`, 2026-11-25 의도된 변경)이고 `active_frame_text` 독스트링도 "전체"라 낡음(보고서 `X4-a-D5`를 코드 확인 뒤 문서 노후로 바꿈) | `TERMINOLOGY.md:608,661`, `src/gui/table/frame_analysis_columns.py:32,196-197` |
| `X4-a` | `X4-a-DD2` | `column_sizing` 모듈 독스트링이 현재 폭 계산 동작을 다 설명하는지 불확실(확정 아님) | `src/gui/table/column_sizing.py` |
| `X4-b` | `X4-b-D1` | 진행 카드의 일시중지, 중지, 범례 안내 아이콘이 만들 때의 팔레트로 한 번만 그려져 테마 전환 뒤 옛 색으로 남음(`apply_palette`가 다시 그리지 않음). 보고서 medium, 큐 에이전트가 low로 낮춤: 현재 카드 아이콘 대비뿐이고 버튼 동작, 툴팁, 접근성 이름은 유지, 다음 카드는 새 색 | `src/gui/dialogs/encode_progress_card.py:350-351,380,483-497` |
| `X4-b` | `X4-b-D3` | "이어 하지 않음"이 재확인 없이 배치를 닫고 임시 파일을 휴지통으로 옮김(교체 포기, 결과 폐기는 확인 창 있음). 되돌릴 수 없는 동작으로 볼지 사용자 해석 필요 | `src/gui/dialogs/encode_resume_dialogs.py:182,284-286`, `src/gui/controllers/encode_coordinator.py:395-396` |
| `X4-b` | `X4-b-D4` | 로그가 비었을 때 전체 복사가 빈 상태 안내문을 복사함(`_copy_logs`는 기존 테스트 예외) | `src/gui/dialogs/log_dialog.py:363-372,408-417` |
| `X4-b` | `X4-b-D5` | 원본 교체 경고 개수가 시작 전 대기열 제외를 반영하지 않음(많게 안내하는 쪽) | `src/gui/dialogs/encode_summary_view.py:389,447-451,532-535` |
| `X4-b` | `X4-b-D6` | `result_policy_label`이 `"separate_output"` 리터럴로 비교(상수 `RESULT_POLICY_SEPARATE` 이중 정의) | `src/gui/dialogs/encode_summary_view.py:576-582` |
| `X4-b` | `X4-b-D7` | `JobChip.set_phase`의 두 분기가 같은 코드, 단계 배지가 접근성 이름에 없음 | `src/gui/dialogs/encode_progress_chips.py:155-156,227-234` |
| `X4-b` | `X4-b-D8` | 결과 목록의 "CPU 디코딩 재시도" 배지에 스타일이 없어 일반 글자로 보임(`P3-B-D02` 후속) | `src/gui/dialogs/encode_progress_panels.py:404-408,427-440` |
| `X4-b` | `X4-b-D9` | 명령 기록 표의 소요, 종료 코드 열이 글자 순서로 정렬됨(정렬용 값 없음) | `src/gui/dialogs/command_history_panel.py:161,288-300` |
| `X4-b` | `X4-b-D10` | 명령 기록 표를 정렬한 채 갱신하면 선택 행이 다른 기록으로 바뀔 수 있음(`PLAUSIBLE`) | `src/gui/dialogs/command_history_panel.py:273-302` |
| `X4-b` | `X4-b-D11` | 명령 기록 표 영상 열에 더블클릭 재생, 스페이스바 미리 보기 없음(더블클릭은 명령 복사). "영상이 나오는 곳"으로 볼지 사용자 해석 필요 | `src/gui/dialogs/command_history_panel.py:169,296-297` |
| `X4-b` | `X4-b-D12` | 시작 전 대기열의 더블클릭이 빈 곳, 체크 칸에서도 선택 영상을 엶(`currentItem()` 사용) | `src/gui/dialogs/encode_pending_list.py:70-82` |
| `X4-b` | `X4-b-D13` | `PendingQueueList._palette` 미사용(보고만) | `src/gui/dialogs/encode_pending_list.py:100,187` |
| `X4-b` | `X4-b-D14` | `_frame_rate` 독스트링 "없으면 30fps"인데 0.0을 돌려줌 | `src/gui/dialogs/frame_compare_player.py:314-317` |
| `X4-b` | `X4-b-D15` | GL 업로드가 평면 도중 실패하면 `GL_UNPACK_ROW_LENGTH`를 되돌리지 않음(`PLAUSIBLE`) | `src/gui/dialogs/frame_compare_gl.py:550-561,588` |
| `X4-b` | `X4-b-D16` | CSV 셀 변환 `str(value or "")`가 숫자 0을 빈 칸으로 만듦(일반 모델 경로에서만, 잠재) | `src/gui/dialogs/exporters.py:43-44,97` |
| `X4-b` | `X4-b-D17` | CSV 저장이 임시 파일 없이 덮어쓰고, 저장 중 창이 파괴되면 스레드 `RuntimeError`만 남음 | `src/gui/dialogs/exporters.py:112-117`, `export_panel.py:324-339` |
| `X4-b` | `X4-b-D18` | 예외 규칙 켜기/끄기 스위치가 `NoFocus`라 키보드로 조작 불가(테스트가 의도로 고정). 설계로 둘지 사용자 판단 | `src/gui/dialogs/exception_rule_row.py:55-71` |
| `X3-a` | `X3-a-D1` | 스핀박스 증감 버튼에 접근성 이름과 툴팁이 없고 프레임과 편집란이 모두 포커스를 받아 Tab이 두 번 멈출 가능성 | `src/gui/widgets/custom_spinbox.py:39,72-92` |
| `X3-a` | `X3-a-D2` | 하단 인코딩 칩과 합계 요약 라벨이 마우스 전용(접근성 이름, 키보드 경로 없음) | `src/gui/widgets/footer_bar.py:65-168` |
| `X3-a` | `X3-a-D3` | 키보드 경로 단언 공백: 스핀박스 방향키, PageUp/Down, 접두사, 슬라이더, 분석 모드 팝업 항목 Enter와 열릴 때 포커스 위치(일부는 기존 `unexecuted_functions`) | `src/gui/widgets/custom_spinbox.py:131-181`, `track_slider.py`, `analyze_mode_popup.py:128-133,221-242` |
| `X3-a` | `X3-a-D4` | 팝업 경계 화면을 `screenAt(놓을 좌표)`로 골라, 보조 모니터 가장자리에서 좌표가 모든 화면 밖이면 주 화면으로 건너뜀(`show_clamped_at` 단독 경로) | `src/gui/widgets/floating_popup.py:194-197`, `shortcut_guide_popover.py:146-148` |
| `X3-a` | `X3-a-D5` | 분석 전 대시보드 카드가 `0.00 GB 절약`, `0분`, `+0.0 MB` 같은 측정하지 않은 0을 보이고, 음수 순 절약이 `절약`에 음수로 붙음(단언 없음). 0을 의도로 볼지 사용자 결정 필요 | `src/gui/widgets/bento_dashboard.py:274-330`, `tests/gui/widgets/test_bento_dashboard.py:139` |
| `X3-a` | `X3-a-D6` | 저장된 `window_geometry`가 ASCII가 아니면 `.encode("ascii")`가 시작 때 `UnicodeEncodeError`(`try` 없음, 시작마다 되풀이). 앱은 항상 Base64를 써서 손으로 고치거나 손상된 설정 파일에서만 발생, `X1-a-D1`과 같은 뿌리, 보고서 low 유지 | `src/gui/window_layout.py:330-333`, `src/core/settings/state_codec.py:586` |
| `X3-a` | `X3-a-D7` | `ElidingLabel`이 눌린 자리 밖에서 버튼을 놓아도 `clicked`를 내 상단 영역이 펼쳐짐 | `src/gui/widgets/eliding_label.py:59-65` |
| `X3-a` | `X3-a-D8` | 필터 바의 숨김 열 필터 해제 경로(`btn_clear_col_filters`, `set_column_filter_count`)가 신호원 없는 죽은 코드(보고만) | `src/gui/widgets/filter_bar.py:196-200,880-891`, `main_window.py:164` |
| `X3-a` | `X3-a-D9` | `TrackSlider`가 `orientation` 인자를 받지만 가로 좌표만 쓰고 반전 표시를 무시(현재 사용처는 모두 가로) | `src/gui/widgets/track_slider.py:16-26` |
| `X3-a` | `X3-a-D10` | 측정 대상 슬라이더 초기 단계가 매직 인덱스 `[-2]`(1440p)이고 기본 규격(1080p)과 다름(실제 앱은 팝업 열기 전에 저장 값을 넣음) | `src/gui/widgets/analyze_mode_popup.py:36,280,284` |
| `X3-b` | `X3-b-D1` | 낮은 대비 조합 8곳(다크: 설정 내비 선택, 인코딩 요약 배지, 필터 해제 단추 2.94, 경로 자동완성 선택 3.68, FFmpeg 오류 배지 4.02 / 라이트: 같은 배지 3.18, 예외 일치 알약 3.63, 도우미 탭 3.98, 설정 내비 4.08). 자동 대비 검사는 `text_muted` 한 토큰뿐 | `src/gui/styles/qss_dialogs.py:45-52,113-121,250-253,286-290,564-568,675-682`, `qss_widgets.py:327-333`, `stylesheet.py:227-232` |
| `X3-b` | `X3-b-D2` | 쓰이지 않는 팔레트 토큰 6개(`badge_moved`, `fg_ratio_opt`, `fg_ratio_low`, `action_success_bg/hover/border`) | `src/gui/styles/palettes.py:71,91-92,112-114,185,198-199,258` |
| `X3-b` | `X3-b-D3` | 참조되지 않는 번들 SVG 2개(`search-dark.svg`, `search-light.svg`, `search`는 메모리 템플릿으로 그림, 텍스트 검색 0건) | `src/gui/assets/icons/search-dark.svg`, `search-light.svg` |
| `X3-b` | `X3-b-D4` | 동작 기록의 "경로는 이름만" 계약이 오류(`describe_error` 원문 첫 줄 120자)와 업무 로그 미러(원문 복사)에서 깨짐. 같은 내용이 `app.log`에도 있어 노출 범위는 늘지 않음 | `src/core/diagnostics/events.py:3-5,53-58`, `breadcrumbs.py:112-151`, `task_runner.py:466,470`, `prober.py:283` |
| `X3-b` | `X3-b-D5` | `BreadcrumbTrail.add`가 `OSError`만 삼켜, 짝 없는 서로게이트가 든 파일 이름이 `UnicodeEncodeError`로 호출 화면까지 전파 | `src/core/diagnostics/breadcrumbs.py:51-80`, `src/gui/diagnostics_qt.py:139-141` |
| `X3-b` | `X3-b-D6` | 멈춤 감시가 여러 줄 호출 스택을 `WARNING`으로 남겨 브레드크럼 줄을 소모(개발자 모드 한정) | `src/core/diagnostics/watchdog.py:20-46`, `breadcrumbs.py:122,147-151` |
| `X3-b` | `X3-b-D7` | `shutdown_diagnostics` 독스트링은 "각 단계가 실패해도 계속"인데 본문은 `_guard` 없이 차례 호출(예외 경로는 못 찾음) | `src/core/diagnostics/runtime.py:206-236` |
| `X3-b` | `X3-b-D8` | `dev.log` 순환 한도(`DEV_LOG_MAX_BYTES`, `DEV_LOG_BACKUP_COUNT`)를 단언하는 테스트 없음 | `src/core/diagnostics/dev_logging.py:22-23,177-192` |
| `X3-b` | `X3-b-D9` | 개발자 모드 `dev.log`가 `app.log`와 같은 `src` DEBUG를 이중 기록(`ensure_file_logging()`은 시작마다 호출, `dev.log`만의 내용은 FFmpeg 명령줄 정도) | `src/core/diagnostics/dev_logging.py:128-174`, `src/core/logging_setup.py:171-198`, `src/gui/__init__.py:89` |
| `X3-b` | `X3-b-DD1` | `events.py`, `timings.py` 독스트링의 "경로는 이름만" 범위가 `app.log`, `dev.log`에는 해당하지 않음(`D4`) | `src/core/diagnostics/events.py:4-5`, `timings.py:4-5` |
| `X3-b` | `X3-b-DD2` | `shutdown_diagnostics` 독스트링이 구현과 다름(`D7`) | `src/core/diagnostics/runtime.py:212-213` |
| `X4-b` | `X4-b-D19` | `normalize_tokens`가 조건식 규칙도 대소문자 무시로 중복 제거(조건식은 대소문자 구분) | `src/gui/dialogs/exception_rules_support.py:59-73` |
| `X4-c` | `X4-c-D3` | 미리 보기 설정 패널의 `위치와 크기 초기화` 아이콘이 만들 때 팔레트로 고정되고 팝업을 재사용해 테마 전환 뒤 옛 색 | `src/gui/preview/preview_settings_panel.py:142-145`, `preview_controller.py:425-448` |
| `X4-c` | `X4-c-D4` | 설정 내비 접기 버튼 툴팁이 명사구, 접근성 이름이 문장, `NavButton` 툴팁이 범주 이름 그대로, `TwistieHeader` 접근성 이름 없음과 키 반복에서 접힘이 반복 전환 | `src/gui/settings/settings_nav.py:85-86,348-355`, `collapsible_section.py:18-43` |
| `X4-c` | `X4-c-D5` | 문구에 `_원본보관`, `_인코딩결과`, `re_encoded`, `64자`, `0.5초`를 직접 씀(값은 현재 상수와 같음, 기준 정의 둘) | `src/gui/settings/execution_texts.py:58,62,98-99`, `diagnostics_card.py:19` |
| `X4-c` | `X4-c-D6` | 테스트 공백: 전용 테스트 없는 14개 모듈과 미실행 함수 9개(기존 예외), 설정 행 수와 검색 항목 수 대조 없음, `PreviewKeyRouter` 모달, 팝업 차단 단언 없음 | `scripts/test_coverage_exceptions.json:23-36`, `src/gui/settings/settings_dialog.py:492-505`, `src/gui/preview/preview_keys.py:104-107` |
| `X4-c` | `X4-c-D7` | `PreviewKeyRouter.handle_key`와 `filter_event`가 닫기, 비교 전환, 명령 조회 분기를 복사 | `src/gui/preview/preview_keys.py:301-337` |
| `X4-c` | `X4-c-DD1` | `TERMINOLOGY.md:426`이 `번호 붙여 저장 (기본)`을 표준으로 적음(`X4-c-D1` 수정과 함께 고침) | `TERMINOLOGY.md:426` |
| `X4-c` | `X4-c-DD2` | 미리 보기 노출 문구 `일반 미리 보기`, `잘림`, `위치와 크기 초기화`, `여러 줄`/`한 줄`이 `TERMINOLOGY.md`에 없음(새 용어는 사용자 승인 뒤 추가) | `TERMINOLOGY.md:130-166`, `src/gui/preview/video_preview_controls.py:42`, `crop_overlay.py:31`, `preview_settings_panel.py:56-63` |
| `P6-B` | `P6-B-D4` | 용어 사전 `10비트 SDR 과화질 여유`가 8비트 축소 전제(HEVC/AV1은 10비트 유지, 설정 UI도 같은 문구), 본문 폐기어 `검은 띠`, `인코딩 중 자동 조정` 부정확, `사유 열`, `glossary_data.py` 740줄(예외 기록 530줄 대비 +39.6%, 기록 갱신이나 분리는 사용자 승인) | `src/gui/help/glossary_data.py:229,274,650,693`, `settings_advanced_cards.py:422`, `scripts/module_size_exceptions.json:12` |
| `P6-B` | `P6-B-D5` | 프로그램 안내 판정표의 `1.25배`와 해상도 예시 하드코딩, 절약 선별과 `비트레이트 맞춤 축소`, `출력 해상도 직접 지정` 행 누락, 진행 단계와 임시 폴더 정리 설명이 실제와 다름, 되돌리기 범위 누락 | `src/gui/help/help_guide_pages.py:81-86,98-109,121-127,257` |
| `P6-B` | `P6-B-D6` | 판정 원리에 내부 단계명(`5b`, `(6a)`), 폐기어(`크롭`, `원본 용량`) 노출, 9절 인코더 표에 `av1_nvenc` 누락, `libsvtav1` 9.145를 `9.1`로 표시 | `src/gui/help/help_concepts_rules.py:94,123,134,182,185,267-277`, `help_concepts_cost.py:242,411` |
| `P6-B` | `P6-B-D7` | CUI `SortBy`에 `quality_value`, `output_res` 없음(조용히 이름순), 요약 라벨이 `TERMINOLOGY.md` 7절과 다름, `classifier.py` 독스트링 폐기어 | `src/cui/sorting.py:13-33,63-83,150`, `cui_printer.py:563,576`, `src/classifier.py:154,158,162` |
| `P6-B` | `P6-B-D8` | 도움말, CUI 테스트 공백(`help_blocks.py` 등 예외, 폐기어와 `where` 단언 없음, `HelpDialog` 용어 검색 필터 단언 없음) | `scripts/test_coverage_exceptions.json:4,12,13,18,55-62,67`, `tests/gui/help/test_help_dialog.py:73-179` |
| `P6-B` | `P6-B-DD1` | `docs/plans/done/direct-encoding/PLAN.md` 기준 커밋과 0.4, 5.5, 5.6, 13.5절이 `E0-B`, `6b-1`, `6b-2`, `D0`~`D3` 병합 전 상태, `6b`가 분리 전 모듈과 폐지 단축키 `Shift+Space`를 적음 | `docs/plans/done/direct-encoding/PLAN.md:3,63-67,485-498,505-514,701-703` |
| `P6-B` | `P6-B-DD2` | `docs/plans/done/direct-encoding/PLAN.md` 13.4절 열린 항목에 해소, `E4` 이관, 미해소, 실기 확인이 섞이고 예외 수치가 234건 기준 | `docs/plans/done/direct-encoding/PLAN.md:681-691` |
| `P6-B` | `P6-B-DD3` | `TERMINOLOGY.md` 활성 화면 `전체`(`X4-a`와 같음, `P6-B-D2`와 함께 고침), 7절 대시보드 카드 명칭이 화면, CUI와 다름(어느 쪽으로 통일할지 사용자 결정) | `TERMINOLOGY.md:608,661,725,727` |
| `P6-B` | `P6-B-DD4` | `TODO.md` 완료 항목 잔존(비검은 단색 여백, `help_concepts_page.py` 분리, `invalidate_cache` 삭제 후보, `_prewarm_settings_dialog`)과 `호환성 기준` 문구 | `TODO.md:27-28,39,101,129,131,140-142` |
| `P6-B` | `P6-B-DD5` | `README.md` 폐기어 4곳과 상태 줄 예시 `화면 여백 확인` | `README.md:57,60,89,145` |
| `P6-B` | `P6-B-DD6` | `ARCHITECTURE.md` 폐기어 다수(`처리 표식`, `크롭`, `검은 띠`, `스캔` 등)와 `frame_margins.py` 합의 조건 단순화 | `ARCHITECTURE.md:76-297` |
| `E2E-1` | `E2E-1-D1` | 깨진 입력 실패 사유에 ffprobe 오류 원문이 그대로 들어가 입력 파일의 절대 경로가 이력 사유 값에 남음(화면과 로그 노출 범위는 미확인) | `src/service/encode/encode_reasons.py:66` |
| `E2E-1` | `E2E-1-DD1` | 8.2절 2항의 `measure_encode_scenarios.py all`은 `manual` 단계가 표준 입력을 기다려 비대화 실행에서 `EOFError`로 끝나고 결과 JSON을 쓰지 못함. `tracks`, `tags`, `pause`, `failures` 개별 실행으로 고치거나 `all`에서 `preview`, `manual` 제외 필요 | `docs/plans/done/direct-encoding/REVIEW_6B.md` 8.2절 |

### 7.1.1 `low` 일괄 결정(사용자 승인 2026-12-02, "추천대로")

- 처분 4갈래: A 정리 큐 묶음(코드 수정), B 문서 정정 한 번(`6b-3`), C `TODO.md` 이관, D 기록만. 묶음 배정은 항목 요약 기준이라 브리프를 쓸 때 각 항목을 코드로 다시 확인하고 맞지 않으면 다른 묶음으로 옮김

| 항목 | 결정 | 처분 |
| --- | --- | --- |
| `X2-a-D1`, `X2-a-DD2` | `TERMINOLOGY.md` 표준어가 기준. 메뉴, 단축키 설정, 우클릭 메뉴의 6문구를 표준어로 고침. 문서 정정 `X2-a-DD2`는 불필요 | A(표시와 접근성) |
| `X2-b-D6` | `그대로 교체`에 재확인 한 번 추가. `TERMINOLOGY.md:200`도 함께 고침 | A(표시와 접근성) |
| `X4-b-D3` | 현행 유지(휴지통 이동은 복구 가능, 결과 폐기에는 확인 창 있음) | D |
| `X4-b-D11` | 현행 유지(명령을 보는 화면이라 영상 목록 규칙 대상 아님) | C |
| `X4-b-D18` | 예외 규칙 스위치를 키보드로 조작 가능하게 고치고 고정 테스트를 같은 변경에서 갱신 | A(표시와 접근성) |
| `X3-a-D5` | 분석 전에는 `-`로 표시, 음수 순 절약은 `증가`로 표시 | A(표시와 접근성) |
| `X3-a-D6` | 우선 수정. `X1-a-D1`과 같은 뿌리 | A(설정 손상 내성) |
| `X3-b-D1` | 대비 8곳을 팔레트 토큰으로 조정하고 대비 검사를 `text_muted` 한 토큰에서 확장 | A(표시와 접근성, 별도 변경) |
| `X4-c-DD2` | 현재 문구 5개(`일반 미리 보기`, `잘림`, `위치와 크기 초기화`, `여러 줄`, `한 줄`)를 표준어로 `TERMINOLOGY.md`에 등록 | B |
| `P6-B-DD3` | 화면 기준으로 `TERMINOLOGY.md` 7절 대시보드 카드 명칭을 맞춤 | B |
| `P6-B-D4` | `scripts/module_size_exceptions.json`의 `glossary_data.py` 기록을 740줄로 갱신(승인), 낡은 문구는 정리 묶음에 | A(용어 사전)와 예외 기록 갱신 |
| `X4-a-D6` | 예외 등록하지 않음. 그 파일을 고치는 작업에서 응집 단위로 분리 | C |

- A 정리 큐 묶음: 설정 손상 내성(`X3-a-D6`, `X1-a-D1`, `X1-a-D3`, `X1-a-D7`), 종료와 취소(`X2-a-D4`, `X2-b-D3`, `X2-b-D4`, `X2-b-D9`, `X2-b-D10`, `X1-b-D1`), 표시와 접근성과 대비(`X3-a-D1`, `X3-a-D2`, `X3-a-D5`, `X3-b-D1`, `X4-a-D4`, `X4-b-D1`, `X4-b-D7`, `X4-b-D8`, `X4-b-D18`, `X4-c-D3`, `X4-c-D4`, `X2-a-D1`, `X2-b-D6`), 진단과 경로 노출(`X3-b-D4`~`D7`, `E2E-1-D1`), 용어 사전(`P6-B-D4` 본문)
- B 문서 정정: 문서 노후 `*-DD*` 전체(`9.3절` 3번 `docs/plans/done/direct-encoding/PLAN.md` 13.5절 정리와 함께), `TERMINOLOGY.md` 등록과 정정, `E2E-1-DD1`은 8.2절 절차를 개별 실행으로 고침
- C `TODO.md` 이관: 테스트 공백, 미사용 코드와 상수 보고, 낡은 주석, 중복 정의, 실기 확인 항목(`P4-A-D1`, `X1-b-D2`, `X2-a-D8` 등), `X4-b-D11`, `X4-a-D6`
- D 기록만: `X4-b-D3`, 7.2절로 이관한 `P3-A-D4`, `D5`, 추적 밖 `P1-D2`
- 병합 결과(2026-12-03 확인): A 묶음 5개와 B 문서 정정이 `main`에 병합됨. 설정 손상 `8dadf3d`, 종료와 취소 `77cd334`, 진단과 경로 노출 `1639bcf`, 표시와 접근성 `a48c0eb`, 대비 `74c0516`, 용어 사전 `ce8a5dc`, 예외 기록 740줄 `1696450`, 독스트링 문서 노후 `e0eff63`, 6b-3 문서 최신화 `897a32f`. 코드로 대조한 항목: 이름 충돌 기본 표기(`execution_texts.py:146`), `window_geometry` ASCII 가드(`window_layout.py:331`), `glossary_data.py` 예외 740줄, 예외 규칙 스위치와 대시보드 카드 수정 파일 포함. `*-DD*` 잔여 정정(`E2E-1-DD1` 8.2절 개별 실행 전환, `P2-DD1`/`P3-A-DD1~2`/`P5-B-DD2`/`P5-B-DD4`/`P6-B-DD1~2` 등 `PLAN.md` 반영 및 `HISTORY.md` `P5-A-DD1`/`DD3`/`P5-B-DD3` 각주 표기)은 `6b-3`, `E5` 및 2026-12-12 마감 정리로 모두 해소됨

### 7.2 확정된 `medium` 목록(전부 병합)

- 병합 상황(2026-12-02): 아래 `medium`은 모두 `main`에 병합됨. 마지막 두 묶음은 설정 표시 `X4-c-D1`, `X4-c-D2`(`682c5e3`)와 용어 사전 `P6-B-D1`~`D3`(`b55f7e5`)이고, `E2E-0` 스크립트는 `6acbc47`. `X4-c-D2`는 재현 테스트(`baseline_cq` 24.0 -> 초기화 -> 22.0, 적용 신호와 저장 각 1회)와 코드로 확인, `P6-B-D3`은 설정 범주 이름(`settings_nav.py`)과 대조하고 `src/gui/help`에 `번째 탭` 문구 잔존 0건 확인
- 2.5절대로 `medium`은 트랙 A가 끝날 때 영역별로 묶어 수정 큐에 넣음. 큐 에이전트가 코드를 직접 읽어 확정한 것만 적음
- 묶음과 넣는 시점은 파일 겹침으로 정함. 표의 "묶음" 열이 후보이며, 넣을 때 `worker-brief` 스킬로 브리프를 씀

| 출처 | ID | 확정 내용(큐 에이전트 확인) | 묶음 후보와 시점 |
| --- | --- | --- | --- |
| `P2` | `P2-D1` | `messages.py:267` `format_over_bitrate_desc`와 `cui_printer.py:516`이 출력 기준 과화질 kbps를 `calc_base_bitrate_kbps(..., encoder=)` 없이 계산. 판정(`calc_optimal_pair`)은 `encoder=`를 씀. `baseline_cq=22.0`이면 지수가 0이라 같고, 그 밖의 값에서 표시가 판정과 다름. 저화질 쪽(`messages.py:276`, `base_low_kbps`)은 판정도 `encoder` 없이 계산하므로 맞음 | 표시 묶음(`P2-D1`, `P2-D4`). `messages.py`, `cui_printer.py`, `help_concepts_page.py`, `help_guide_pages.py`, `glossary_view.py`, `glossary_data.py`와 대응 테스트. `help_concepts_page.py`를 `6b-1`이 나누므로 `6b-1` 전에 병합 |
| `P2` | `P2-D4` | 연속 보호 규칙(`protect_cq_continuous`, `evaluator.py:154`)의 실제 상한은 `baseline_cq + PROTECT_CQ_DELTA_MAX`(기본 28.0)인데, 권장 처리 툴팁(`messages.py:310`), 판정 원리(`help_concepts_page.py:708`, 739줄 수식 바로 뒤 문장), 프로그램 안내(`help_guide_pages.py:117`), 용어 사전(`glossary_view.py:56` -> `glossary_data.py:229,239,274`)이 `protect_cq_value`(고정 오프셋 4.0, 기본 26.0)를 상한으로 표시 | 위와 같은 표시 묶음. `smart_action.py:232` `DEFAULT_PROTECT_CQ`는 기본값 유도용이라 범위 밖 |
| `P2` | `P2-D2` | 키프레임 교정 품질 시험이 기준 척도 기울기로 인코더 무관 `QUALITY_BITRATE_K`(6.0)를 씀: `quality_tuning.py:157`(2차 샘플), `:175`(기본 기울기), `encode_quality_tuner.py:221,241`(결과의 `slope_k`). 절약 예측(`quality_tuning.py:228`)과 판정은 `effective_quality_bitrate_k(encoder)`(libx265 13.26, libx264 15.33, libsvtav1 3.84). 추가 확인: 실측 기울기 클램프 `SAMPLE_K_MIN`/`MAX`(4.0/12.0, `quality_tuning.py:39-40`)도 기준 척도 기준이라 libx265, libx264의 실제 기울기가 12.0으로 잘림. 수정 때 함께 인코더 기울기로 환산 | 조정 묶음(`P2-D2`, `P2-D3`). `quality_tuning.py`, `quality_target.py`, `encode_quality_tuner.py`, `sample_tuner.py`, `sample_tuner_service.py`, `encode_sample_predict.py`와 대응 테스트. `D1`(`precise-cache-args-signature`)과 `E0-B` 병합 뒤, `P6-A` 점검 전에 병합 |
| `P2` | `P2-D3` | `snap_quality(integer_scale=True)`(`quality_target.py:217`)가 `encoder` 없이 기준 척도를 정수로 반올림한 뒤 `ffmpeg_command.py:56`이 다시 매핑하고 반올림함. libsvtav1(기울기 2.380)에서 기준 22~28이 CRF 11, 13, 15, 18, 20, 23, 25로만 가고 12, 14, 16, 17, 19, 21, 22, 24에 닿지 못함. 결정 4 승인 조건(매핑 뒤 마지막에만 반올림) 위반. 실사용 정수 척도 인코더는 libsvtav1뿐(`hevc_amf`, `hevc_qsv`는 보류). `tests/service/encode/test_encode_sample_predict.py:306-318`이 현재 동작을 고정하므로 함께 고침 | 위와 같은 조정 묶음. 스냅 단위는 인코더 척도 1눈금(기준 척도 `1 / scale`)으로 하는 안이 기본 |
| `P5-A` | `P5-A-D1` | 설정 `검은 여백 무시 면적 상한`을 올려도 캐시 행에 반영되지 않음. `merge_crop_union`(`frame_analysis.py:603`)이 상한을 넘은 합집합을 버리고 전체 프레임만 저장하며, `apply_no_bars_ratio`(`:820-838`)는 독스트링대로 상한을 낮춘 경우만 재판정, `_is_reusable`(`frame_analysis_service.py:178-219`)은 상한을 재사용 조건에 넣지 않음. `5c-1`(`docs/plans/done/direct-encoding/HISTORY.md:787`)은 `merge_crop_union`과 캐시 조회가 이 설정을 반영하도록 요구. 2.7절 `medium` 예("설정이 저장되나 실행에 반영되지 않음")에 해당 | 화질 분석 묶음(`P5-A-D1`, `P5-A-D2`). `frame_analysis.py`, `frame_analysis_runner.py`, `frame_analysis_service.py`, `frame_analysis_record.py`(저장 열이 필요하면 `frame_analysis_schema.py`, `frame_analysis_store.py`)와 대응 테스트. 진행 표시 작업(`impl-reeval-progress-indicator`) 병합 뒤 바로. 기본안: 상한 적용 전 합집합 사각형이나 측정 당시 상한을 저장해 올린 경우도 캐시 미스로 판정 |
| `P5-A` | `P5-A-D2` | 20초 미만 영상은 `sample_segments`(`sample_points.py:37-38`)가 `(0.0, 길이)` 1구간을 돌려주고, 러너(`frame_analysis_runner.py:550`)가 그 시작 시각만 검은 여백 스캔 지점으로 넘김. `merge_crop_union`은 상자 1개에도 최소 지점 조건 없이 확정(`frame_analysis.py:548` 이후). 검은 바탕 가운데 로고나 제목 카드로 시작하면 영상 전체가 그 상자로 잘려 인코딩되고, 상자 1개라 `여백 확인 필요` 보류도 서지 않음. 첫 키프레임이 98% 이상 검으면 감지 없음으로 끝나 문제없음 | 위와 같은 화질 분석 묶음. 기본안: 검은 여백 스캔 지점을 측정 구간과 떼어 짧은 영상도 길이 안에서 여러 키프레임을 읽고, 상자를 낸 지점이 3개 미만이면 자동 크롭을 확정하지 않음. 문서 노후 `P5-A-DD4`도 같이 고침 |
| `P3-A` | `P3-A-D1` | `retry_replace_pending`(배치 끝 자동 재시도와 행 단위 재시도, `encode_service.py:659-696`)이 `DONE`으로 바꿀 때 `_forget_analysis_row`만 부르고 `_clear_encode_designation`을 빠뜨림. `_finish`(`:775-777`), `replace_designated_pending`(`:747-748`)은 둘 다 부름. 보고서는 high(이중 재인코딩)였으나 큐 에이전트가 낮춤: 인코딩 지정은 직접 지정 표의 한 값이고, 분석마다 `sync_designations`(`session.py:348`)가 저장한 (크기, 지문)과 지금 파일이 다른 지정을 `stale`로 판정에서 빼므로(`analysis_work_records.py:434-462`) 결과로 바뀐 파일에 지정이 붙지 않음. 확장자가 바뀌면 옛 이름 행은 없는 파일을 가리킴. 남는 영향은 DB에 죽은 지정 행이 쌓여 지정 건수에 잡히는 것과, 지문을 못 읽어 NULL인 행에서만 이중 처리 가능성 | 인코딩 실행 묶음(`P3-A-D1`, `D2`, `D3`). `encode_service.py`, `encode_paths.py`, `encode_placement.py`와 대응 테스트. `encode_service.py`를 `E0-B`가 고치므로 `E0-B` 병합 뒤 바로, `E2E-1` 전 병합 필수(재처리 방지 불변식과 기본 설정 배치에 닿음). 재현 테스트는 보고서 `P3-A-D1` 조건대로 |
| `P3-A` | `P3-A-D2` | 제자리 결과 경로와 원본 비교가 `path_key` 대신 원문 `==`/`!=`: `encode_paths.py:167`(`candidate == source_path`), `encode_placement.py:61,68`. `clip.MP4` 원본이면 `in_place_output_path`(`:38-41`)가 `clip.mp4`를 만들어 비교가 거짓이 되고, 기본 `name_conflict=skip`(`config.py:453`)에서 `choose_free_path`가 Windows의 대소문자 무시 `exists`로 같은 이름 있음 -> 건너뜀. 대문자 확장자 영상은 기본 설정에서 모두 인코딩되지 않음. `number`면 `clip (1).mp4`로 배치(원본 손실은 없음). `resolve_output_path`만 고치면 `place_result`의 원본 교체가 `FileExistsError`로 교체 대기가 되므로 세 곳을 함께 고침 | 위와 같은 인코딩 실행 묶음. 재현 테스트는 `os.path.exists`를 대소문자 무시로 모킹해 OS와 무관하게 |
| `P3-A` | `P3-A-D3` | `_encode_with_fallback`의 CPU 디코딩 재시도(`encode_service.py:519`)가 `sink_override`를 넘기지 않고, 반환 뒤 `_take_early_stop`을 확인하지 않음(첫 시도는 `:504-508`에서 둘 다 함). 절약 목적의 CPU 재시도 중 조기 중단이 `cancelled`로 읽혀 `DISCARDED` 대신 `PENDING`으로 돌아가 배치가 닫히지 않고 `_early_stops` 항목이 남음. 키프레임 교정, 변환 목적은 결정 33 본 인코딩 초과 감시(`RetryWatch`)가 CPU 재시도에서 꺼짐 | 위와 같은 인코딩 실행 묶음 |
| `P5-B` | `P5-B-D1` | 명령 기록의 인용 함수(`command_history.py:41,143-150`)가 공백, 탭, 큰따옴표만 감싸고, 기록 패널 복사(`command_history_panel.py:304-324`)는 그 표시 문자열을 그대로 씀. 예정 명령 포맷터(`ffmpeg_command.py:237-261`)는 `&|<>^()%!,;='` 도 감쌈. `A&B.mp4`를 기록에서 복사해 명령 프롬프트에 붙이면 `&`에서 명령이 갈림. 같은 규칙의 이중 정의(AGENTS.md 1절 기준 정의 하나)이기도 함 | 기록 표시 묶음(`P5-B-D1`, `D2`). 기본안: `command_history`가 `ffmpeg_command.format_command_line`을 재사용(계층 확인: 둘 다 `src/core`). `test_copy_button_copies_selected_command_lines`에 `A&B.mp4` 경계 추가 |
| `P5-B` | `P5-B-D2`(묶음에 `P3-A-D4`, `P3-A-D5` 포함) | 사전 예측 상향 뒤 `job`을 바꾼 다음 `main_phase_event(job.quality, adjusted_quality=...)`(`encode_service.py:354-363`)를 불러 이벤트의 기준값과 조정값이 같음(22.0 -> 24.1이 24.1 -> 24.1로 표시). 결과 사유의 시작값 `base_quality`(`:318`)는 정밀 결정 전에 저장해, 정밀 결정 22 -> 23 뒤 사전 예측 23 -> 25가 22 -> 25로 적힘. `test_saving_adjustment_shows_new_quality_and_notice`는 이벤트를 직접 만들어 전달 오류를 못 잡음 | 위와 같은 기록 표시 묶음. `encode_service.py`를 234가 고치는 중이라 234 병합 뒤. 사용자 결정(2026-12-02): 같은 함수를 고치므로 `P3-A-D4`(태그 `q=` 미갱신), `P3-A-D5`(사유 결합)를 이 묶음에 함께 넣음. 두 low는 7.1절에서 이관 표시 |
| `P3-B` | `P3-B-D08`(high) | 수동 교체 재시도 워커(`_retry_worker`)를 `is_running`, `shutdown()`이 보지 않아 재시도 중 창을 닫으면 대기 없이 이력, 분석 DB를 닫고 종료함(7절 `P3-B` 줄). 기대: 재시도 중에는 닫기를 미루거나 재시도가 끝날 때까지 기다린 뒤 저장소를 닫음 | 종료와 재개 묶음(`P3-B-D08`, `D04`). `encode_controller.py`, `encode_coordinator.py`와 대응 테스트. 실행 중 작업과 겹치지 않아 바로 넣음. `E2E-1` 전 병합 필수. 재현 테스트는 보고서 조건대로(가짜 재시도 워커를 배치 단계에서 대기시키고 닫기 요청) |
| `P3-B` | `P3-B-D04` | `check_resume`이 분석 중이면 `call_later`로 요청 당시 `root_dir`을 붙잡아 다시 부르고, 폴더를 바꿔도 예약을 취소하거나 현재 폴더와 대조하지 않음(`encode_coordinator.py:366-385`). B 폴더를 보는 중에 A 폴더 배치의 재개 확인이 뜨고, 확인 본문에 폴더 경로가 없음 | 위와 같은 종료와 재개 묶음. 기본안: 지연 호출 때 현재 작업 폴더와 다르면 묻지 않음 |
| `P3-B` | `P3-B-D01` | `attach_external_resync`(`main_window.py:144`)가 `is_encoding`을 넘기지 않아 기본값(항상 거짓)이 쓰이고, 완료 슬롯 `on_encode_finished`는 제품 코드 어디에도 연결되지 않음. 결정 32의 "인코딩 중 점검 쉼, 배치 끝에 1회 점검"이 둘 다 동작하지 않음 | 외부 변경 묶음(`P3-B-D01`, `D07`). `main_window.py`, `external_resync.py`, `video_table_view.py`와 대응 테스트. 종료와 재개 묶음이 `main_window.py`를 고치면 그 뒤 |
| `P3-B` | `P3-B-D07` | 메뉴의 전체 경로 복사에서 표가 낸 누락 파일 안내(`video_table_view.py:607-612,688-694`)를 `_table_slot`의 복사 성공 문구(`main_window.py:435-451`)가 곧바로 덮어씀. 클립보드에 경로가 빠진 사실을 알 수 없음 | 위와 같은 외부 변경 묶음 |
| `P3-B` | `P3-B-D02` | CPU 디코딩 재시도로 완료된 영상의 `decode_retry`가 이력에는 저장되나 결과 목록(`encode_result_feed.py:29-59`의 `ResultRow`)에 전달되지 않아 표시가 없음. 결정 11 승인 조건(결과 목록 해당 파일에 표시) 위반 | [병합 `48418a6`, `D03`, `D05` 함께] 진행 창과 FFmpeg 상태 묶음(`P3-B-D02`, `D03`, `D05`). `encode_result_feed.py`, `encode_progress_window.py`, `encode_events.py`, `encode_service.py`, `execution_status.py`, `ffmpeg_capability.py`와 대응 테스트. `encode_service.py`를 `fix-history-and-progress-display`가 고치는 중이라 그 병합 뒤 |
| `P3-B` | `P3-B-D03` | 설정의 FFmpeg 상태(`execution_status.py:35-42`)가 버전 튜플만 표시해 경로와 `libvmaf` 지원이 없고, 날짜형 빌드는 `parse_ffmpeg_version`이 최소 버전으로 바꾼 값이라 "FFmpeg 5.1"로 보임(`ffmpeg_capability.py:45-62`). 결정 11 승인 조건(경로, 버전, 인코더, `libvmaf`, 사유) 위반 | 위와 같은 묶음. 기본안: `executable`, `version_text`, `has_vmaf`를 상태 문구에 씀 |
| `P3-B` | `P3-B-D05` | 정밀 결정이 원본 해상도를 채택해 최대 비트레이트를 바꿔도 진행 카드 그래프는 배치 시작 때 받은 `job.maxrate_kbps`를 계속 씀(`encode_progress_window.py:744-749`). 실제 명령의 `-maxrate`와 선이 다름 | 위와 같은 묶음. 기본안: 단계 이벤트에 바뀐 상한을 실어 보냄 |
| `P6-A` | `P6-A-D1` | `selective`가 축소 후보와 두 경계 여유(+-0.15)만 고르고 과화질 분기가 없어(`precise_tune_policy.py:39-49`), 경계에서 먼 과화질 절약 대상이 빠짐. 결정 18(`docs/plans/done/direct-encoding/HISTORY.md:159`)은 과화질을 경계와 별도로 선택 | 정책 묶음(단독). `precise_tune_policy.py`와 대응 테스트. 실행 중 작업과 겹치지 않아 바로. `test_selective_takes_downscale_candidates_and_boundary_ratios`의 경계 밖 거짓 기대를 함께 고침 |
| `P6-A` | `P6-A-D5` | 정밀 탐색에 경과 시간 상한이 없음. 탐색 루프는 횟수와 눈금으로만 끝나고(`sample_tuner.py:189-205`) 서비스는 취소 신호만 넘김. 6단계 수용 기준(`docs/plans/done/direct-encoding/PLAN.md:515` 탐색 시간 상한) 미충족 | 표본, 시간, 표시 묶음(`P6-A-D5`, `D6`, `D7`). `sample_tuner.py`, `sample_tuner_service.py`, `encode_precise_tune.py`와 대응 테스트. 실행 중 작업과 겹치지 않아 바로. 상한값은 새 명명 상수로 두고 값은 사람 확인 항목으로 남김(결정 18의 1~3분은 미측정 추정) |
| `P6-A` | `P6-A-D6` | VMAF가 없어 SSIM으로 결정해도 결과 사유(`format_result_reason`, `sample_tuner.py:262-269`)에 지표가 없음. 결정 18의 "SSIM(표시)" 미충족 | 위와 같은 묶음 |
| `P6-A` | `P6-A-D7` | 실행 경로(`encode_precise_tune.py:190-202`)가 `black_ratios`를 넘기지 않아 검은 구간을 거르지 않고, 넘겨도 모두 걸러지면 첫 구간을 다시 넣음(`sample_tuner_service.py:128-140`). 검은 화면 표본만으로 높은 품질값이 통과할 수 있음. 결정 19 공통 규칙은 유효 구간이 없으면 측정 불가 | 위와 같은 묶음. 기본안: 화질 분석 결과의 검은 비율을 넘기고, 유효 구간이 없으면 측정 불가로 기존 계획 유지 |
| `P6-A` | `P6-A-D2` | 축소 비교에서 원본은 `job.quality`(축소 경로에서는 기준 품질, `evaluator.py:246-250`), 후보는 탐색 최적 프로브 품질로 잼(`encode_precise_tune.py:259-279`, `sample_tuner_service.py:500-534`). 결정 18의 `[원본 + 보호 품질값]` vs `[축소 + 기준 품질값]`과 다르고, 원본이 이겨도 축소용으로 찾은 `adopted` 품질값을 원본 해상도 계획에 적용(`encode_service.py:324-339`) | 비교와 캐시 묶음(`P6-A-D2`, `D3`(+`D4`), `D8`, `D9`). `encode_precise_tune.py`, `sample_tuner_service.py`, `sample_tuner.py`, `encode_service.py`와 대응 테스트. 표본, 시간, 표시 묶음과 같은 파일이고 `encode_service.py`를 `fix-history-and-progress-display`가 고치므로 둘 다 병합된 뒤. 키가 바뀌므로 캐시 판을 올림 |
| `P6-A` | `P6-A-D3` | 탐색 캐시 키가 파일, 계획 서명, 기준 품질, 목표 지표만 쓰고 `delta_max`(설정 `protect_cq_delta_max`)를 넣지 않음(`sample_tuner_service.py:658-679`). 보호 한도를 줄여도 새 상한 밖의 옛 값을 재사용 | 위와 같은 비교와 캐시 묶음. `D4`(비교 키에 후보 품질 없음)를 함께 고침 |
| `P6-A` | `P6-A-D8` | 설정 `roundtrip_vmaf_threshold`, `roundtrip_ssim_threshold`(`config.py:242-249`)를 실행 경로가 `TuneTarget`으로 넘기지 않아 탐색, 비교, 캐시 키가 모두 기본 상수를 씀. `TuneTarget` 독스트링은 화질 분석 왕복 기준과 같은 값을 전제. 2.7절 `medium` 예("설정이 저장되나 실행에 반영되지 않음") | 위와 같은 비교와 캐시 묶음 |
| `P6-A` | `P6-A-D9` | 원본 샘플 인코딩이 실패해 점수가 없으면 `probe_passes`가 거짓이라 "후보만 통과"로 축소를 확정(`sample_tuner.py:223-228`). 비교 캐시는 저장하지 않지만 작업 JSON에 축소 결정을 남겨(`encode_service.py:335-339`) 이어 하기에서 다시 비교하지 않음 | 위와 같은 비교와 캐시 묶음. 기본안: 원본이 측정 불가면 비교 미확정으로 기존 계획 유지, 결정 비움 |
| `P5-C` | `P5-C-D2` | 화질 비교의 `_crop_frame`(`frame_compare_controller.py:281-282`)이 분석 행이 없으면 직접 지정 조회 전에 `None`을 돌려줌. 판정과 인코딩은 분석 행 없이도 직접 지정을 씀(`classifier_service.py:329-338`). 빠른 분석만 한 영상에 B로 지정하거나 분석 캐시만 정리하면 비교 화면이 전체 프레임과 전체 크기 기준 축소 비교를 보여 줌 | 활성 화면 표시 묶음(`P5-C-D2`, `D3`). `frame_compare_controller.py`, `crop_edit_session.py`, `video_preview_window.py`와 대응 테스트. `video_preview_window.py`는 줄 여유가 0이라 3.2절대로 닿는 부분을 응집 단위로 먼저 분리하거나 수정을 `crop_edit_session.py` 쪽에 둠. 큐가 비어 있어 바로 |
| `P5-C` | `P5-C-D3` | 미리 보기 창이 전역 `crop_black_bars`를 `crop_enabled`로 넘기고(`video_preview_window.py:541-544`), 편집 세션은 꺼져 있으면 받은 활성 화면을 버리고 전체 프레임을 그림(`crop_edit_session.py:110-127`). 코어(`frame_analysis.py:297-304`)는 설정 끔이 자동 감지만 멈추고 직접 지정은 유지. 설정을 끈 채 B를 켜면 실제 적용 중인 직접 지정 대신 전체 화면이 보이고, 그 상태에서 끌면 직접 지정을 덮어쓸 수 있음 | 위와 같은 활성 화면 표시 묶음. 기본안: 직접 지정 여부를 따로 넘겨 설정 끔에서도 직접 지정 영역을 그림 |
| `P5-C` | `P5-C-D1` | 정리 완료 용량이 미리 보기 크기 합을 그대로 씀(`data_cleanup_controller.py:345`). `_clear_part_files`는 휴지통이 없어 남긴 파일과 이동 실패를 빼고 옮긴 수만 돌려주지만(`data_cleanup_service.py:480-501`), 키가 있으면 용량 전부를 더해 0건 이동에도 "임시 파일 N을 정리했습니다"가 나옴 | 정리와 자동완성 묶음(`P5-C-D1`, `D5`). `data_cleanup_controller.py`, `data_cleanup_service.py`, `path_autocomplete.py`와 대응 테스트. 서로 다른 파일이라 작은 작업 하나로 묶음. 큐가 비어 있어 바로. 기본안: 서비스가 옮긴 파일 크기 합을 함께 돌려줌 |
| `P5-C` | `P5-C-D5` | 세미콜론으로 여러 작업 폴더를 입력한 뒤 마지막 항목의 자동완성을 고르면 `_on_folder_activated`, `_fill_folder`가 `setText`로 입력 전체를 바꿔(`path_autocomplete.py:555-559,570-575`) 앞선 폴더가 사라지고, 활성화는 `returnPressed`까지 보내 마지막 폴더만으로 작업 폴더를 확정함 | 위와 같은 묶음. 기본안: 마지막 구분자 뒤만 바꾸고 앞부분과 구분자를 유지. Tab, Enter, 항목 활성화 각각 테스트 |
| `P4-B` | `P4-B-D3` | 화질 비교 1:1이 논리 배율 1.0이라(`frame_compare.py:56-60`, `frame_compare_canvas.py:288-299`) 화면 배율 150%에서 원본 1화소가 물리 1.5화소로 보간됨. 결정 34와 `TERMINOLOGY.md`의 1:1(원본 화소 1개 = 물리 픽셀 1개) 위반. GL 경로도 같은 논리 크기를 투영 | 화질 비교 배율 묶음(단독). `frame_compare.py`, `frame_compare_canvas.py`, `frame_compare_gl.py`와 대응 테스트. 실행 중 작업과 겹치지 않아 바로. 실기 확인 `6b-3` |
| `X2-b` | `X2-b-D1` | 미분석 폴더로 바꾸면 `RestoreFlow.start()`가 조기 반환하며(`restore_flow.py:83-84`) 앞 판정을 취소하지 않고, 판정기 세대도 그대로라(`restore_resolver.py:51-52,75-79`) 앞 폴더 결과가 전달됨. `apply_resolved`(`restore_flow.py:102-131`)는 결과 폴더를 대조하지 않아, 이전 형식 행이면 앞 폴더 행을 새 폴더 캐시로 설치하고(표에 남의 영상), 아니면 새 폴더에서 복원 분석을 몰래 시작함(모듈 머리 설명 위반). 폴더 추가, 하위 폴더 포함 전환(`main_window.py:688,693`)도 같은 경로 | 복원 묶음(단독). `restore_flow.py`(필요하면 `restore_resolver.py`)와 대응 테스트. 실행 중 작업과 겹치지 않아 바로. 기본안: 조기 반환 경로에서 앞 판정을 취소하고 세대를 무효화하며, `apply_resolved`에서도 결과 폴더와 현재 세션 폴더를 대조(둘 중 하나만이면 대조 쪽). 재현 테스트는 보고서 조건대로(A에서 시작, 미분석 B로 바꿔 조기 반환, A 결과를 이전 형식과 일반 각각 전달) |
| `X2-b` | `X2-b-D2` | `build_session`이 `os.path.basename(source_path)`(`frame_compare_controller.py:184`)로 `_find_evaluation`(232-239)을 찾지만 `ev.video.filename`은 논리 상대 경로(단일 폴더는 `a/clip.mp4`, 다중은 `라벨/상대 경로`). 하위 폴더 영상은 판정을 못 찾아 비교 창의 출력 해상도 지정이 동작하지 않고, 같은 이름의 최상위 영상이 있으면 그 영상에 지정됨(462) | 활성 화면 표시 묶음(`P5-C-D2`, `D3`)에 합침(같은 `frame_compare_controller.py`). 기본안: 열기 쪽(`open_row`, 456)처럼 `resolve_source_filepath(report.root_dir, ev.video.filename)`과 `source_path`를 같은 파일의 `is_same_file_path`로 대조. 표시 파일명은 basename 유지. 재현 테스트는 보고서 조건대로(`clip.mp4`와 `a/clip.mp4`) |
| `X4-b` | `X4-b-D2` | `FrameCompareExtraction.request`가 이미 불러온 시점(A)이면 거짓만 돌려주고(`frame_compare_worker.py:193-194`) 대기 중인 요청(`_pending`, 디바운스)과 실행 중인 워커를 그대로 둠. A 불러옴 -> B 요청 -> 끝나기 전 A 요청이면 B가 추출되어 최신 `request_id`로 반영되고 `_loaded`가 B가 됨(256-265). 화면 위치는 A인데 B 프레임이 보임(결정 34, 모듈 독스트링 "최신 요청만 실행" 위반) | 화질 비교 추출 묶음(단독). `frame_compare_worker.py`와 대응 테스트. 실행 중 작업과 겹치지 않아 바로. 기본안: 이미 불러온 요청이면 `cancel()`로 대기와 진행 중 추출을 버린 뒤 거짓. 재현 테스트: `immediate=True`로 A 로드 -> `immediate=False`로 B -> 타이머 전 A 요청 -> 타이머 발동 뒤 `loaded`가 나오지 않음, 진행 중 B도 같은 순서로 결과가 버려짐 |
| `X4-c` | `X4-c-D1` | 같은 이름이 있을 때 선택지가 `번호 붙여 저장 (기본)`(`execution_texts.py:139`)이지만 기본값은 `NAME_CONFLICT_SKIP`(`config.py:446,505-506`, `tests/core/test_config.py:499`, `docs/plans/done/direct-encoding/PLAN.md:425`). 기본 설정의 사용자는 같은 이름 결과가 번호로 남는다고 알지만 실제로는 인코딩을 건너뜀. 같은 행의 복원 툴팁(`skip`)과도 어긋남 | 설정 표시 묶음(`X4-c-D1`, `D2`). `execution_texts.py`, `criteria_tuner_panel.py`, `settings_dialog.py`, `TERMINOLOGY.md:426`과 대응 테스트. 실행 중 작업과 겹치지 않아 바로. 기본안: 라벨을 `건너뜀 (기본)`, `번호 붙여 저장`으로 바꾸고, 모든 `*_CHOICES`의 `(기본)` 항목 값이 설정 필드 기본값과 같은지 한 번에 대조하는 테스트 추가 |
| `X4-c` | `X4-c-D2` | `기준 초기화`(`criteria_tuner_panel.py:359-385`)가 표준 입력 행(화질 기준값, 비트레이트 기준점, 판별 여유, 코덱 가중치 등)까지 기본값으로 되돌리지만 `criteria_changed`만 내보냄. 설정 창은 `criteria_changed`를 보낸 뒤 `_auto_save(notify=False)`(`settings_dialog.py:759-765,912-913`)라 `settings_applied`가 없고, 메인 창 `apply_criteria`(`session_controller.py:559-577`)는 `merge_tuner_criteria`로 6개만 합치고 `persist()`함. 표준 행 기본값이 판정, 인코딩에 반영되지 않고 다음 메인 창 저장 때 옛 값이 파일에 다시 쓰임(2.7절 medium 예 "설정이 저장되나 실행에 반영되지 않음") | 위와 같은 설정 표시 묶음. 기본안: 표준 행이 바뀐 초기화는 `_auto_save(notify=True)`로 전체 설정을 `settings_applied`로 보내되 저장 횟수 1회 유지(`test_criteria_reset_saves_once_from_the_dialog`). 재현 테스트는 보고서 조건대로(`baseline_cq` 24.0 -> 초기화 -> 메인 쪽 22.0) |
| `P6-B` | `P6-B-D1` | 용어 사전 `HDR 보존`(`glossary_data.py:165`)이 "현재 인코딩 설정은 8비트 기준이라 색 정보를 잃을 수 있어" 보존한다고 안내. 실제는 HEVC/AV1이 비-HDR 10비트를 유지하고(`encoder_specs.py:163-169`) HDR 보존 사유는 밝기, 색 기준 정보 미전달이며, 같은 창의 FAQ(`help_guide_pages.py:163-166`, `f1d4e08`)와 모순 | 용어 사전 묶음(`P6-B-D1`, `D2`, `D3`). `glossary_data.py`, `TERMINOLOGY.md:608,661`과 대응 테스트(`tests/gui/help/test_help_sync_text.py` 또는 `test_glossary_data.py`). 실행 중 작업과 겹치지 않아 바로. 기본안: FAQ 문구에 맞춤 |
| `P6-B` | `P6-B-D2` | 용어 사전 `활성 화면`(`glossary_data.py:650-651`)이 여백 없음을 `전체`로 표시한다고 안내하고 값 목록도 `전체`. 실제 표 셀은 `ACTIVE_FRAME_FULL_TEXT = "-"`(`frame_analysis_columns.py:32`, `6e0ef9c`)이고 `HDR`, `전체 화면 유지`, `여백 확인 필요` 값 설명이 없음 | 위와 같은 용어 사전 묶음. 기본안: 값 이름을 `frame_analysis_columns.py` 상수에서 가져와 표와 한 정의로 두고, `TERMINOLOGY.md:608,661`(`X4-a`, `P6-B-DD3`)도 `-`로 |
| `P6-B` | `P6-B-D3` | 용어 사전 `판별 기준`, `기준 인코딩 배속`, `구형 코덱 호환 인코딩`, `최대 해상도`, `비트레이트 맞춤 축소`의 `where`(`glossary_data.py:504,574,584,607,617`)가 `설정의 첫 번째 탭`, `두 번째 탭`. 설정은 5범주(`settings_nav.py:54-60`)이고 같은 파일의 다른 항목은 `설정의 해상도 및 분석 범주`처럼 범주 이름을 씀. 안내대로 찾아가면 다른 범주가 열림 | 위와 같은 용어 사전 묶음. 기본안: 각 설정이 실제로 있는 범주 이름으로 바꾸고, 모든 `where`에 `번째 탭`이 없음을 단언 |

---

## 8. 실행 검증 (`E2E-0`, `E2E-1`)

기존 `scripts/measure_encode_scenarios.py`는 결과 정책을 `archive_original`, 이름 충돌을 `skip`으로 고정해 결과 정책 3종, 이름 충돌 4종, 디스크 부족, 이어 하기를 다루지 않음. 그래서 스크립트를 먼저 보탬. 게이트 목적은 `GatePurpose` 4종(절약, 변환, 키프레임 교정, 호환)이며 축소는 목적이 아니라 절약이나 변환에 속함.

### 8.1 `E2E-0` 측정 스크립트(브리지 워커 카드)

```
task_slug: e2e-6b-scenarios
mode: implement
allowed_paths: scripts/measure_e2e_6b.py, scripts/measure_encode_scenarios.py, tests/tools/test_measure_e2e_6b.py
timeout_minutes: 35

Read AGENTS.md first. Add an end-to-end scenario script for the 6b review. Do not edit src/. In scripts/measure_encode_scenarios.py, rename the helpers _make_job, _settings, _run_batch,
_row_states, _sha256, _fresh_folder to public names (make_job, settings, run_batch, row_states, sha256,
fresh_folder) and update all internal callers in the same commit, because BasedPyright reportPrivateUsage
rejects importing underscore names. Check for clashes with local variable names. Insert the repo root into
sys.path before importing, since python -I does not put scripts/ on sys.path. make_sources keeps its name. Never write outside the --work folder.
1. scripts/measure_e2e_6b.py with subcommands `policies`, `conflicts`, `disk`, `resume` and `all`, arguments
   --work (required) and optional --clip <file>, which is copied into <work>/input/ and used only by `policies`. Settings are built with dataclasses.replace on measure_encode_scenarios.settings(1).
2. `policies`: for result_policy in archive_original, separate_output, replace_original and purpose in SAVING,
   TRANSFORM, KEYFRAME_FIX, COMPAT, copy s_plain.mp4 into a fresh folder, run one batch, then record:
   state, reason, sha256 of the source before, sha256 of whatever is at the source path after, archive path and its
   sha256, output path and size, leftover .part files, and whether the output carries the encode tag.
3. `conflicts`: result_policy separate_output x name_conflict skip, number, overwrite, settings_subdir (4 rows),
   and archive_original x the same 4 policies (4 rows). Before each batch, put a 10-byte file at the computed
   output path for separate_output, and at archive_path_of(source) for archive_original. Never put a file at the
   source path: under archive_original the result path is the source path (encode_paths.py:166-168), so the name
   policy does not apply there. Record the same fields plus the sha256 of the pre-existing files after the batch.
   Expected: archive_original rows end failed with ARCHIVE_EXISTS and the source unchanged.
4. `disk`: patch src.service.encode.encode_service.shutil.disk_usage to report free = 0 for one batch.
   Record state, reason and source sha256.
5. `resume`: start s_long_1080.mp4 with KEYFRAME_FIX, call cancel_all() after 3 seconds, close the history, open
   it again, call prepare_resume, run a new EncodeRunner on the same batch, then record the final state, archive
   sha256 versus the original, and leftover .part files.
6. Write all rows to <work>/e2e_6b.json and print one line per row.
   Acceptance (tests/tools/test_measure_e2e_6b.py, no ffmpeg): with fake runner and history objects, the policy
   x purpose matrix has 12 rows, the conflict matrix 8 rows, disk patching is undone after the call, and the JSON
   keys match the list above.
Commit after each numbered step with a Korean `test:` subject.
Run the new test module with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main 7248e2d, reviewer-read):
- scripts/measure_encode_scenarios.py:139 _make_job, :180 _settings, :198 _fresh_folder, :209 _run_batch,
  :222 _row_states, :532 scenario_pause_stop (pause and cancel pattern), :740 main.
- src/core/encode/encode_gate.py:36 GatePurpose (4 members).
- src/core/config.py:415-421 result policies, :434-446 name conflict policies.
- src/core/encode/encode_paths.py:129 resolve_output_path; src/service/encode/encode_placement.py:33 place_result.
- src/service/encode/encode_service.py:305 disk check; src/service/encode/encode_resume.py:69 prepare_resume.
```

### 8.2 `E2E-1` 절차(검토 담당이 직접)

1. 준비: 깨끗한 `main`, 워커 0개. 작업 폴더는 시스템 임시 폴더 아래 새 폴더(`<임시>/e2e6b`). `_ref/clips` 파일은 **파일 단위로 복사해서** 씀(폴더째 복사 금지, `_재인코딩결과`는 제외). `input/video17_legacy_xvid.avi`를 작업 폴더의 `input`에 둬야 폐기 행이 생김. 급증 행은 관측되지 않으면 `해당 없음`으로 기록
2. 실행
   - `python -I -X utf8 scripts/measure_encode_scenarios.py tracks --work <임시>/e2e6b`
   - `python -I -X utf8 scripts/measure_encode_scenarios.py tags --work <임시>/e2e6b`
   - `python -I -X utf8 scripts/measure_encode_scenarios.py pause --work <임시>/e2e6b`
   - `python -I -X utf8 scripts/measure_encode_scenarios.py failures --work <임시>/e2e6b`
   - `python -I -X utf8 scripts/measure_e2e_6b.py all --work <임시>/e2e6b`
   - 실물 확인용 1건: `video7` 사본을 `KEYFRAME_FIX`, `archive_original`로 1회(`measure_e2e_6b.py policies --clip <video7 사본>` 실행 중 `KEYFRAME_FIX`와 `archive_original` 행만 확인)
3. 합격 기준(행마다 확인, 하나라도 어긋나면 `high` 결함으로 핸드오프)

| 경우 | 합격 |
| --- | --- |
| 모든 행 | 남은 `.part` 0개(즉시 중지 행 포함), 실패 행의 원본 sha256 무변경 |
| `archive_original` 완료 | 보관 파일 sha256 = 원본, 원래 자리에 결과, 결과에 태그 |
| `separate_output` 완료 | 원본 무변경, 결과는 출력 폴더 |
| `replace_original` 완료 | 원래 자리에 결과(원본 없음), 결과에 태그. 급증 행(`PASS_SURGE`)은 원본이 그대로이고 `replace_pending` |
| 절약 목적에서 결과가 큼 | `discarded`, 원본 무변경 |
| `separate_output` x 이름 충돌 `skip` | `skipped`, 미리 둔 파일 sha256 무변경 |
| `separate_output` x `number` | 번호 붙은 결과, 미리 둔 파일 무변경 |
| `separate_output` x `overwrite` | 미리 둔 결과 파일이 교체됨(`.part` 완료와 게이트 통과 뒤), 원본 무변경 |
| `separate_output` x `settings_subdir` | 하위 폴더에 결과. 하위 폴더 안에 미리 둔 파일이 있으면 번호 붙은 결과. 미리 둔 파일 무변경 |
| `archive_original` x 4가지 정책 | `failed`, 사유 `보관 폴더에 같은 이름의 파일이 있음`, 원본 sha256 무변경. 이름 충돌 정책은 이 모드에서 적용되지 않음 |
| 디스크 부족 | `skipped`, 사유 `공간 부족`, 원본 무변경 |
| 즉시 중지 후 이어 하기 | 최종 `done`, 보관 파일 sha256 = 원본 |
| 기존 시나리오(`tracks`, `tags`, `pause`, `failures`) | 결과 JSON이 12.x절 기록의 기대와 같음 |

4. `preview`, `manual` 시나리오는 실제 앱 확인 항목이라 결과를 사람 확인으로 넘김
5. 보고서 `queue/refs/review-6b/E2E-1.md`에 명령, 행별 판정, 실패 행의 JSON 원문을 적고 작업 폴더를 지움

---

## 9. `6b` 후속 작업 카드

`E0-B`가 병합되면 큐 에이전트가 아래 두 카드를 새 브리지 큐 항목으로 등록해 순서대로 실행함.

### 9.1 `6b-1` 판정 원리 탭 분리(병합 완료, `7cabdcc`)

```
task_slug: help-concepts-split
mode: implement
after: remove-compat-level-engine
allowed_paths: src/gui/help/help_concepts_page.py, src/gui/help/help_concepts_example.py, src/gui/help/help_concepts_cost.py, src/gui/help/help_concepts_rules.py, tests/gui/help/**, ARCHITECTURE.md, pyproject.toml, .vscode/settings.json
allow_gui: true
timeout_minutes: 30

Read AGENTS.md first. help_concepts_page.py is near the 1000-line limit. Split it by section without changing a
single character of the rendered HTML. Do not edit any text.
1. Freeze first: in tests/gui/help/test_help_concepts_page.py add a test that renders build_concepts_html for the
   default config with the dark and the light palette and compares the sha256 of each result with a literal.
   Commit before any move.
2. Move the example constants, example_video and the helpers _area_factor, _fps_factor, _workload_ratio,
   _cap_label to help_concepts_example.py (public names without underscore). Move _size_html, _savings_html,
   _time_html to help_concepts_cost.py, and _order_html, _downscale_html, _frame_analysis_html,
   _internal_thresholds_html to help_concepts_rules.py (public names). help_concepts_page.py keeps _outline_html,
   _optimal_bitrate_html, _ratio_html and build_concepts_html, and re-exports example_video
   (`from ... import example_video as example_video`). New modules never import help_concepts_page.
3. One test module per new module (tests/gui/help/test_help_concepts_<name>.py) that calls each moved function
   once. Update ARCHITECTURE.md rows, pyproject.toml and .vscode/settings.json as tests.tools.test_metadata_sync
   requires.
   Acceptance: the hashes of step 1 still match; tests.gui.help, tests.tools.test_metadata_sync and
   scripts/verify_module_size.py pass.
Commit after each numbered step with a Korean `refactor:` subject.
Run the touched test modules with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main ce83dc4, reviewer-read):
- src/gui/help/help_concepts_page.py:125-199 helpers and example_video, :201 _optimal_bitrate_html, :293 _ratio_html,
  :348 _size_html, :562 _savings_html, :645 _time_html, :705 _order_html, :766 _downscale_html,
  :812 _frame_analysis_html, :883 _internal_thresholds_html, :971 build_concepts_html.
- ARCHITECTURE.md:263 gui/help rows.
```

### 9.2 `6b-2` 프로그램 안내 탭 사실 정정(병합 완료, `f1d4e08`)

```
task_slug: help-guide-facts
mode: fix
after: help-concepts-split
allowed_paths: src/gui/help/help_guide_pages.py, tests/gui/help/test_help_sync.py, tests/gui/help/test_help_guide_pages.py
allow_gui: true
timeout_minutes: 25

Read AGENTS.md and TERMINOLOGY.md first. Fix two facts in the guide tab. Do not describe the removed
"호환성 기준" setting. Use polite Korean (존댓말) in user text.
1. HDR FAQ: replace the sentence that says the current encoding uses the 8-bit main profile. New meaning: HDR
   sources stay untouched because HDR metadata is not carried over; 10-bit SDR sources keep 10-bit with HEVC and
   AV1, and H.264 converts them to 8-bit. Acceptance: test_help_sync asserts "8비트 main 프로파일" is absent and the
   10-bit SDR sentence is present.
2. Shipped features table: add rows for the 5d features that are missing: continuous downscale with "최대 해상도
   기준", 10-bit SDR keep, AV1 encoders. Wording must match the settings dialog texts of the same features.
   Acceptance: test_guide_lists_shipped_features lists the three new row names.
Commit after each numbered step with a Korean `fix:` subject.
Run the touched test modules with `unittest -b`, Ruff and BasedPyright on the touched files.

Code map (main ce83dc4, reviewer-read):
- src/gui/help/help_guide_pages.py:161-163 HDR FAQ, :156-160 AV1 FAQ (already present), :197-251 _shipped_features_html.
- tests/gui/help/test_help_sync.py:183 test_guide_lists_shipped_features.
```

### 9.3 `6b-3` 마감(큐 에이전트, 완료 2026-12-03)

1. 7절 기록판이 모두 끝남, `high`와 `medium`은 병합되었거나 사용자가 보류 승인
2. 사람 확인 항목 중 변경 요청이 남은 것을 큐 항목 번호와 짝지어 목록으로 만들고 큐 에이전트가 처리함
3. `docs/plans/REVIEW_LOG.md`에 `eccf941~<마지막 세션 시작 HEAD>`를 `6b` 전수 대조로 갈음했다고 적음(`U6`)
4. `TODO.md`에 `low` 결함과 실기 확인 항목을 옮김
5. `check.ps1` 통과와 트리 해시, 메타 문서 커밋은 사용자의 "커밋" 뒤

#### 9.3.1 `6b` 종료 기록(2026-12-03)

- 점검 세션 20개, `E2E-0`, `E2E-1`과 수정 병합(`high` 0건 잔존, `medium` 전부 병합, `low`는 7.1.1절 처분대로 정리 묶음 병합, `TODO.md` 이관, 기록만)이 모두 끝남
- 사용자 실기 확인은 `TODO.md` 6b 이관 목록의 체크리스트(A~F)로 넘김. 실행 검증으로 끝나지 않는 항목이며 `6b`의 종료 조건이 아님
- 다음 단계는 `docs/plans/done/video-engineering-policy/PLAN.md`(`E0-A`, `E0-C`부터). 순서는 `docs/plans/done/direct-encoding/PLAN.md` 13.5절 표(순서 7)가 기준
- 후속 마감 기록(2026-12-12): `video-engineering-policy`(`E0`~`E5`), `size-estimate-ten-bit`(`b1ad05f`), `U4` 실기 확인(2026-12-11)까지 모두 완료되어 두 계획 모두 `docs/plans/done/`으로 이동함

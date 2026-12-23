# 계획 색인

계획서를 처리할 순서와 상태의 기준. 다음 일은 처리 순서 표에서 고르고, 계획 본문은 각 폴더의 `plan.md`에서 읽음.

## 폴더 규칙

- 계획 하나가 `docs/plans/<이름>/` 폴더 하나. 필수 파일은 `plan.md`(결정, 단계표)와 `scope.json`(적용 경로). 새 계획 본문은 `docs/plans/template.md`를 복사해 만듦. 선택 파일은 `HISTORY.md`(끝난 단계의 구현 기록), `measurements.md`(실측), `refs/`(조사 결과, 시안 경로)
- 상태는 폴더를 옮겨 바꾸지 않고 이 표와 `plan.md` 머리말에서 바꿈. 모든 단계가 병합된 계획은 [`docs/policy/README.md`](../policy/README.md)의 "계획 마감 기준"과 `plan-close` 스킬 절차로 상시 문서에 이관한 뒤 완료 표에 보존 기준 커밋과 요약을 남기고 폴더를 삭제함
- 단계는 `plan.md`의 단계 번호(예: `2-1`)로 부르고, 브리지 브리프 본문에 `Plan: <이름> <단계 번호>` 줄을 적어 잇는다
- 고치는 파일이 계획의 [적용 범위](#적용-범위)에 걸리면 해당 `plan.md`의 규칙 절을 먼저 읽고, 브리프에는 `Plan:` 줄과 함께 규칙 절을 먼저 읽으라고 적음
- 규칙이 둘 이상의 계획에 쓰이면 `AGENTS.md`나 `docs/review.md`의 전역 규칙으로 올리고 계획서에는 올렸다는 참조만 남김
- 정기 리뷰 기록은 계획 하나에 속하지 않으므로 `docs/plans/review_log.md`에 둠
- 계획서는 메타 문서이므로 워커가 고치지 않고(브리지 `forbiddenFiles`가 `docs/plans/**`를 막음) 검토 담당이 편집함. 한글을 제외한 ASCII 밖 문자를 쓰지 않고 커밋은 사용자의 "커밋" 지시 뒤에만 함

## plan.md 뼈대

새 계획은 `template.md`의 뼈대(0~8절 고정)로 만들어 절 번호가 계획마다 같음(2절은 항상 결정). 뼈대 이전의 계획은 번호를 바꾸지 않고 머리말에 뼈대 대응을 적음. 메타 문서가 절 번호 대신 이름으로 부를 수 있도록 `plan.md` 머리말에 아래 네 가지의 위치를 한 줄로 적음. 해당 없는 항목은 "없음"으로 적음.

- 규칙 절: 그 계획에만 적용되는 작업 규칙
- 승인 표: 사용자가 승인한 결정과 문구. 수정 금지
- 단계표: 단계 번호, 상태, 선행 조건, 순서
- 진행 기록: 완료 커밋과 승인된 편차

## 상태 값

| 값 | 뜻 |
|---|---|
| `idea` | 아이디어만 있음. 범위가 정해지지 않음 |
| `deciding` | 사용자 결정이나 시안 확인이 남음 |
| `ready` | 결정이 끝나 브리프로 만들 수 있음 |
| `running` | 단계 일부가 큐나 작업 중 |
| `hold` | 선행 조건 때문에 대기. 대기 사유 칸에 적음 |
| `done` | 모든 단계 병합 완료 및 상시 문서 이관 후 폴더 삭제(완료 표에 보존 기준 커밋 기록) |

## 처리 순서

위에서 아래로 처리하되 `hold`는 대기 사유가 풀릴 때까지 건너뜀. 순서를 바꿀 때는 표의 줄을 옮김. 작업 경로는 [적용 범위](#적용-범위) 절에서 확인함.

| 계획 | 상태 | 선행 계획 | 대기 사유 |
|---|---|---|---|
| [ux-audit-fixes](ux-audit-fixes/plan.md) | `deciding` | - | 1-1과 1-3의 새 문구, 1-4의 과화질 상한 처리, 3-1의 화면 규칙 결정 필요 |
| [encode-history](encode-history/plan.md) | `hold` | ux-audit-fixes | 0-4는 `ux-audit-fixes` 1-1과 2-1 병합 대기, 2단계 화면 구현 전 2-0 조사와 E2, E3 시안 확정 필요 |
| [encode-eta-accuracy](encode-eta-accuracy/plan.md) | `hold` | - | 화면 연결은 다른 PC나 구성의 기록 2배치 이상과 4.4절 판정 통과 대기 |

다음 작업은 각 계획의 `한눈에 보기`, 필요한 모델은 단계표에서 확인함.

## 적용 범위

각 계획의 `scope.json`을 해당 `PLAN.md`의 규칙 절에서 열 수 있음. 파일에는 저장소 기준 상대 경로와 글롭을 문자열 배열로 적음. 범위가 미정인 `idea`에는 `[]`를 적고, 여러 계획에 걸리는 경로는 각 계획에 기록함.

## 완료

| 계획 | 완료일 | 보존 기준 커밋 | 마감 요약 |
|---|---|---|---|
| ux-qa-and-reliability | 2026-12-23 | `aaf0007` | 유즈케이스 24건 상시 문서(`docs/use_cases.md`), 실화면 자동 탐색 도구(`scripts/ux_probe.py`), 손상 설정과 인코딩 기록 보호, 비정상 종료 보고서 보강, 실제 FFmpeg E2E 테스트, 간헐 실패 정리. 보류 항목은 `todo.md`, 남은 확인은 `ux-audit-fixes` 6.3절, 기각 근거는 `calibration.md`로 이관 |
| module-health-and-extensibility | 2026-12-18 | `20456e1` | 모듈 건강 리포트와 테스트 비공개 접근 감사 체크, `EncodeCoordinator` 협력 객체 분리, `exception_rules` AST 핸들러 테이블과 `C901` 15 하향, 잔여 파편 통합, `EncodePlan.video_filters`/`GATE_SIZE_RULES`/`assert_never`/`batch_subdir_for` 토큰 변환기, 정책/규정 이관 |
| dev-verification-speed | 2026-12-16 | `3705c06` | `pre-commit` 스마트화와 `verified/` 재사용, `check.ps1` 실패 단축(`-FailFast`, `-RerunFailed`, `-Quick`)과 워커 2단 검증, 흐름 테스트 경량 대역과 샤드 분할로 전체 실행 벽시계 150초 이하 달성(130초대 목표 미달). Python 3.12 전환은 no-go, 개발 보조 도구는 보류. 정책은 `validation.md`와 `calibration.md`, 잔여 과제는 `todo.md`로 이관 |
| metadata-validation | 2026-12-16 | `a88b70f` | 정책/용어/메타/색인 JSON 계약 및 AST/위생 스냅샷 검증, 루트 문서 `docs/` 편입과 소문자화, `validation.md` 및 상수 계약 이관 |
| policy-and-lifecycle | 2026-12-15 | `c9ad259` | 5개 도메인 정책 1판(`docs/policy/`), 미확인 목록(`reason-review.md`), `plan-new`/`plan-close` 신설, 상시 문서/도움말/`scripts` 11종 정리 및 `done/` 폐지 |
| codebase-cleanup | 2026-12-15 | `1b013e2` | 900줄+ 허브 분리, 표 계층 재편(`eval_dependencies.md` `encode-history` 이관), 크기/복잡도 검사, 핫패스 무할당/실측 기각 근거 이관 |
| direct-encoding | 2026-12-12 | `1b013e2` | 직접 인코딩, 사후 검증, 재인코딩 태그, 진행 창 규칙과 `QA_CHECKLIST.md` 상시 항목을 `docs/policy/` 및 상시 문서로 이관 |
| video-engineering-policy | 2026-12-12 | `1b013e2` | 인코더/화질/보정 기준선, BD-Rate 판정 규칙 및 기각 대안을 `docs/policy/calibration.md`로 이관 |

## 열 설명

- 선행 계획: 먼저 끝나거나 순서 기준이 되는 계획의 폴더 이름. 없으면 `-`
- 대기 사유: 없으면 `-`. 있으면 풀리는 조건을 적음

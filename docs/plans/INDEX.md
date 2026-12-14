# 계획 색인

계획서를 처리할 순서와 상태의 유일한 기준. 본문은 계획 폴더의 `PLAN.md`에 있고, 세션은 이 표만 읽고 다음 일을 정함.

## 폴더 규칙

- 계획 하나가 `docs/plans/<이름>/` 폴더 하나. 새 계획은 `docs/plans/TEMPLATE.md`를 복사해 만듦. `PLAN.md`(결정, 범위, 단계표), 선택으로 `HISTORY.md`(끝난 단계의 구현 기록), `MEASUREMENTS.md`(실측), `refs/`(조사 결과, 시안 경로)
- 상태는 폴더를 옮겨 바꾸지 않고 이 표와 `PLAN.md` 머리말에서 바꿈. 끝난 계획만 `docs/plans/done/`으로 폴더째 옮김
- 단계는 `PLAN.md`의 단계 번호(예: `2-1`)로 부르고, 브리지 브리프 본문에 `Plan: <이름> <단계 번호>` 줄을 적어 잇는다
- 계획 고유 규칙은 그 계획의 규칙 절에만 둠. 적용 범위 열의 경로에 걸리는 파일을 고치면 그 계획 `PLAN.md`의 규칙 절을 먼저 읽고, 브리프에는 `Plan:` 줄과 함께 규칙 절을 먼저 읽으라고 적음
- 규칙이 둘 이상의 계획에 쓰이면 `AGENTS.md`나 `REVIEW.md`의 전역 규칙으로 올리고 계획서에는 올렸다는 포인터만 남김
- 정기 리뷰 기록은 계획 하나에 속하지 않으므로 `docs/plans/REVIEW_LOG.md`에 둠
- 계획서는 메타 문서이므로 워커가 고치지 않고(브리지 `forbiddenFiles`가 `docs/plans/**`를 막음) 검토 담당이 편집함. 한글을 제외한 ASCII 밖 문자를 쓰지 않고 커밋은 사용자의 "커밋" 지시 뒤에만 함

## PLAN.md 뼈대

새 계획은 `TEMPLATE.md`의 뼈대(0~8절 고정)로 만들어 절 번호가 계획마다 같음(2절은 항상 결정). 뼈대 이전의 계획은 번호를 바꾸지 않고 머리말에 뼈대 대응을 적음. 메타 문서가 절 번호 대신 이름으로 부를 수 있도록 `PLAN.md` 머리말에 아래 네 가지의 위치를 한 줄로 적음. 해당 없는 항목은 "없음"으로 적음.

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
| `hold` | 선행 조건 때문에 대기. 막힌 이유 칸에 적음 |
| `done` | 모든 단계 병합 완료. `done/`으로 이동 |

## 처리 순서

위에서 아래로 처리하되 `hold`는 막힌 이유가 풀릴 때까지 건너뜀. 순서를 바꿀 때는 표의 줄을 옮김.

| 순서 | 계획 | 상태 | 선행 계획 | 적용 범위 | 막힌 이유 | 모델 등급 | 다음 한 걸음 |
|---|---|---|---|---|---|---|---|
| 1 | [codebase-cleanup](codebase-cleanup/PLAN.md) | `running` | - | `AGENTS.md`, `REVIEW.md`, `ARCHITECTURE.md`, `README.md`, `TODO.md`, `docs/**`, `pyproject.toml`, `requirements.txt`, `scripts/verify_*.py`, `scripts/check_meta_reminders.py`, `scripts/check_runner.py`, `scripts/check*.ps1`, `tests/tools/test_*.py`, `src/**`, `tests/**` | - | 구현 Sonnet, 0-0 리뷰와 0-4a/3-1a/3-1b/4-2a 설계 Opus, 0-3a 설계 Neon high | 전 단계 병합. 마감 정기 리뷰 처리 뒤 사용자 확인으로 `done/` 이동 |
| 2 | [policy-and-lifecycle](policy-and-lifecycle/PLAN.md) | `hold` | codebase-cleanup | `AGENTS.md`, `REVIEW.md`, `ARCHITECTURE.md`, `README.md`, `TODO.md`, `docs/**`, `.agents/skills/**`, `.claude/skills/**`, `scripts/check_meta_reminders.py`, `scripts/measure_*.py`, `scripts/investigate_*.py`, `scripts/policy_*.py`, `tests/tools/test_metadata_sync.py`, `tests/tools/test_check_meta_reminders.py`, `src/gui/help/**`, `src/**`, `tests/**` | `codebase-cleanup` 마감 정기 리뷰 처리 및 종료 완료 뒤 착수(2026-12-15 신설) | 구현 Sonnet, 1-1/1-2 전수 조사 및 정책 작성 Opus/Neon high | `codebase-cleanup` 마감 대기 후 `0-1` |
| 3 | [module-health-and-extensibility](module-health-and-extensibility/PLAN.md) | `hold` | codebase-cleanup, policy-and-lifecycle | `REVIEW.md`, `.agents/skills/periodic-review/SKILL.md`, `pyproject.toml`, `.vscode/settings.json`, `src/gui/controllers/encode_coordinator.py`, `src/gui/controllers/session_persistence.py`, `src/gui/controllers/frame_analysis_min_tier.py`, `src/gui/table/table_command_actions.py`, `src/core/evaluation/exception_rules.py`, `src/core/encode/encode_impact.py`, `src/core/analysis/frame_crop_region.py`, `src/core/encode/encode_plan.py`, `src/core/encode/ffmpeg_command.py`, `src/core/encode/encode_gate.py`, `src/core/encode/encode_paths.py`, `src/core/encode/encode_batch_book.py`, `src/service/encode/encode_item_execution.py`, `src/service/encode/encode_resume.py`, `src/core/encode/encode_eta_forecast.py` | `codebase-cleanup` 마감 및 `policy-and-lifecycle` 완료 뒤 착수(2026-12-15 순서 조정) | 구현 Sonnet, 1-1/2-1 설계 Opus | `policy-and-lifecycle` 완료 대기 후 `0-1` |
| 4 | [encode-history](encode-history/PLAN.md) | `hold` | codebase-cleanup, module-health-and-extensibility | 0단계: `src/core/encode/encode_decision.py`, `src/service/encode/encode_history.py`, `src/service/encode/encode_quality_stage.py`. 2단계 범위는 2-0 조사 뒤 정함 | `module-health-and-extensibility` 완료 뒤 1단계, 2단계 착수(2026-12-14 순서 조정). 2단계: E2, E3 시안 확정, 2-0 조사는 선행 계획 병합 뒤 | 구현 Sonnet, 2-0 조사 Opus | 0단계 병합, `1-2` 시안 확정. 선행 계획 완료 대기 |
| 5 | [encode-eta-accuracy](encode-eta-accuracy/PLAN.md) | `hold` | - | `src/core/encode/encode_eta_forecast.py`, `scripts/replay_encode_eta*.py`, `scripts/make_eta_packet.py`, `src/core/diagnostics/encode_trace_log.py`, `src/service/encode/encode_trace.py` | 다른 PC나 구성의 배치 기록 2배치 이상이 모여 4.4절 판정을 통과해야 화면 연결(5-1) 착수. 우선순위 낮음(사용자 2026-12-12) | 구현 Sonnet, 4-2와 4-3 판정 Opus | 3-3 병합. 순서 재배치(6-1)는 승인받으면 바로 착수 가능, 나머지는 다른 PC 기록이 모일 때까지 대기 |

## 완료 (`done/`)

| 계획 | 상태 | 선행 계획 | 완료일 | 비고 |
|---|---|---|---|---|
| [direct-encoding](done/direct-encoding/PLAN.md) | `done` | - | 2026-12-12 | 1~6단계, `6b`(`REVIEW_6B.md`), `E0`~`E5`, `E2-3`, `size-estimate-ten-bit`, `U4` 실기 확인 종료(2026-12-11) |
| [video-engineering-policy](done/video-engineering-policy/PLAN.md) | `done` | direct-encoding | 2026-12-12 | `D0`~`D3`, `E0`~`E5`, `size-estimate-ten-bit`, `U4` 실기 확인 종료(2026-12-11) |

## 열 설명

- 선행 계획: 먼저 끝나거나 순서 기준이 되는 계획의 폴더 이름. 없으면 `-`
- 적용 범위: 이 계획의 규칙 절이 적용되는 경로. 계획이 겹치는 경로는 둘 다 적고, 병합 때 보정함
- 막힌 이유: 없으면 `-`. 있으면 풀리는 조건을 적음
- 모델 등급: 구현은 Sonnet, 해석과 설계 조사가 큰 단계는 Opus. Opus가 필요해지거나 불필요해지면 사용자에게 먼저 알림
- 다음 한 걸음: 시작하면 바로 할 일을 한 줄로

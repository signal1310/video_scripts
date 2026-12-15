# `scripts/` 전수 분류 (`P6` 합의용)

2026-12-15 기준 `git ls-files -- scripts` 46개 전체와 대응 `tests/tools/` 및 활성 계획서 참조를 대조한 분류다. `GPT-6.2-Sol (medium)` 재평가 후 사용자 `A`안 합의로 **유지 35개(상시 29 + 재측정 5 + 조건부 유지 1), 이관 후 삭제 11개**를 확정했다.

## 요약

| 구분 | 개수 | 처리 방향 | 비고 |
|---|---:|---|---|
| 상시 유지 (운영/검증/정책/진단/활성 계획) | 29 | 유지 | CI/훅/위생/정책 재측정/`encode-eta-accuracy` 도구 |
| 재측정 유지 (`Sol medium` 재평가 + `A`안 합의) | 5 | 유지 | `check_hw_decode_edges.py`, `measure_compare_playback*.py` 3종(+ 테스트), `measure_encode.py` |
| 조건부 유지 (활성 후속 계획 검증) | 1 | 유지 | `measure_encode_scenarios.py`(`module-health-and-extensibility` `1-1`/`2-1` 마감까지) |
| 이관/정리 후 삭제 (`A`안 확정) | 11 | 삭제 | 공용 심볼 이관 2종(`measure_5d_quality.py`, `measure_5d_level.py`) + 완료 계획 1회성 9종(`test_measure_e2e_6b.py` 포함) |

## 1. 상시 유지 대상 (29개)

| 파일 | 분류 | 근거 / 연결 |
|---|---|---|
| `scripts/check.ps1` | 검증 진입점 | 통합 검증 실행 스크립트 |
| `scripts/check_runner.py` | 검증 실행기 | `check.ps1`, `tests/tools/test_check_runner.py`, `test_check_verified.py` |
| `scripts/check_meta_reminders.py` | 메타 검증 | 문서 예산/모듈 크기/계획 겹침 안내, `test_check_meta_reminders.py` |
| `scripts/verify_hygiene.py` | 위생 검증 | `test_hygiene.py` |
| `scripts/verify_module_size.py` | 크기 검증 | `test_module_size.py` |
| `scripts/verify_test_coverage.py` | 커버리지 검증 | `test_verify_test_coverage.py` |
| `scripts/verify_frame_analysis_synthetic.py` | 통합 검증 | 합성 `lavfi` 화질 분석 검증(`AGENTS.md` 3.2절), `test_verify_frame_analysis_synthetic.py` |
| `scripts/sync_skills.py` | 스킬 동기화 | `test_sync_skills.py`, `test_metadata_sync.py` |
| `scripts/module_size_exceptions.json` | 검증 설정 | 모듈 크기 예외 목록 |
| `scripts/test_coverage_exceptions.json` | 검증 설정 | 함수 실행 예외 목록 |
| `scripts/flaky_backlog.py` | 간헐 실패 도구 | `flaky-sweep` 스킬, `test_flaky_backlog.py` |
| `scripts/flaky_ledger.py` | 간헐 실패 도구 | `check_runner.py`, `test_flaky_ledger.py` |
| `scripts/flaky_repeat.py` | 간헐 실패 도구 | `test_flaky_repeat.py` |
| `scripts/flaky_worker_rules.md` | 간헐 실패 규칙 | 간헐 실패 워커 공통 규칙 |
| `scripts/hooks/command_guard.py` | 에이전트 가드 | `test_command_guard.py` |
| `scripts/hooks/pre-commit` | Git 훅 | 커밋 전 검증 훅 |
| `scripts/stall_native_dump.py` | 수동 진단 | 화면 멈춤 GIL 덤프(`TODO.md` 3절) |
| `scripts/frame_analysis_common.py` | 공용 기반 | `measure_policy.py`, `policy_alloc.py`, `policy_cache.py`, `policy_modes.py`가 import |
| `scripts/measure_policy.py` | 상시 정책 재측정 | `calibration.md` BD-Rate 재측정, `test_measure_policy.py` |
| `scripts/policy_alloc.py` | 상시 정책 재측정 | `test_policy_alloc.py` |
| `scripts/policy_bdrate.py` | 상시 정책 재측정 | `test_policy_bdrate.py` |
| `scripts/policy_cache.py` | 상시 정책 재측정 | `test_policy_cache.py` |
| `scripts/policy_metrics.py` | 상시 정책 재측정 | `measure_policy.py` 순수 지표 계산 |
| `scripts/policy_modes.py` | 상시 정책 재측정 | `test_policy_modes.py` |
| `scripts/policy_reference.py` | 상시 정책 재측정 | `test_policy_reference.py` |
| `scripts/make_eta_packet.py` | 활성 계획 도구 | `encode-eta-accuracy`, `test_make_eta_packet.py` |
| `scripts/replay_encode_eta.py` | 활성 계획 도구 | `encode-eta-accuracy` |
| `scripts/replay_encode_eta_analysis.py` | 활성 계획 도구 | `encode-eta-accuracy`, `test_replay_encode_eta.py` |
| `scripts/replay_encode_eta_replay.py` | 활성 계획 도구 | `encode-eta-accuracy` |

## 2. 이관 또는 조건부 유지 필요 (3개)

| 파일 | 현재 참조처 | 처리 선택지 |
|---|---|---|
| `scripts/measure_5d_quality.py` | `measure_policy.py`, `policy_metrics.py`, `policy_modes.py`, `tests/tools/test_policy_modes.py`가 `SEGMENT_SEC`, `SEGMENT_START_SEC`, `drop_overwrite_flags`, `set_video_option`을 import | **추천**: 공용 상수/함수 4개를 `policy_metrics.py`/`frame_analysis_common.py`로 이관한 뒤 `measure_5d_quality.py` 삭제 |
| `scripts/measure_5d_level.py` | `policy_modes.py`가 `format_level_idc`를 import | **추천**: `format_level_idc`를 `policy_modes.py`로 이관한 뒤 `measure_5d_level.py` 삭제 |
| `scripts/measure_encode_scenarios.py` | 활성 계획 `docs/plans/module-health-and-extensibility/PLAN.md` 0절/3절/7절이 `2-1` 전후 E2E 검증 도구로 지정, `tests/tools/test_measure_encode_settings.py`가 import | **추천**: `module-health-and-extensibility` `2-1` 마감까지 유지(추후 해당 계획 `plan-close` 시 삭제) |

## 3. 완료 계획 1회성 삭제 후보 (14개)

| 삭제 후보 스크립트 | 원래 용도 (근거 이관 상태) | 함께 정리할 테스트 / 참조 |
|---|---|---|
| `scripts/check_hw_decode_edges.py` | 전후 비교 HW 디코딩 하단 깨짐 확인(`calibration.md` 이관) | 없음 |
| `scripts/investigate_crop_edges.py` | 여백 경계/합집합 조사(`calibration.md` 이관) | 없음 |
| `scripts/investigate_hdr_frame_analysis.py` | HDR 화질 분석 재현(`calibration.md` 이관) | 없음 |
| `scripts/investigate_non_black_margins.py` | 비검은 평탄 여백 조사(`calibration.md` 이관) | 없음 |
| `scripts/measure_5d_av1.py` | AV1 활성화 사전 실측(`calibration.md` 이관) | 없음 |
| `scripts/measure_5d_tenbit.py` | 10비트 SDR 사전 실측(`calibration.md` 이관) | 없음 |
| `scripts/measure_compare_playback.py` | 전후 비교 재생 실측(`calibration.md` 이관) | 아래 두 모듈과 함께 삭제 |
| `scripts/measure_compare_playback_cost.py` | 전후 비교 그리기 비용 실측 | `measure_compare_playback.py` 전용 |
| `scripts/measure_compare_playback_stats.py` | 전후 비교 동기화 통계 실측 | `tests/tools/test_measure_compare_playback_stats.py` 삭제 |
| `scripts/measure_e2e_6b.py` | `6b` E2E 검증 스크립트(`QA_CHECKLIST.md` 이관) | `tests/tools/test_measure_e2e_6b.py` 삭제 |
| `scripts/measure_encode.py` | 초기 인코딩 바이트/시간 측정(`calibration.md` 이관) | `tests/tools/test_measure_encode_settings.py`의 `measure_encode` 테스트 분리 제거 |
| `scripts/measure_frame_analysis.py` | 화질 분석 고속화/FFT 실측(`calibration.md` 이관) | 없음 |
| `scripts/measure_model_calibration.py` | 초기 모델 계수 보정 실측(`calibration.md` 이관) | 없음 |
| `scripts/measure_threshold_change.py` | 임계값 변경 영향 측정(완료 계획 `direct-encoding`) | 없음 |

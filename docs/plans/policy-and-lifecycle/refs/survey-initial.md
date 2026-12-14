# `1-1` 전수 조사 1차 보고 (확보 완료 범위)

- **기준 커밋**: `6e4f979` (읽기 전용 조사, 파일 변경/커밋 0건)
- **참조 기준 문서**: `AGENTS.md`, `policy-and-lifecycle/PLAN.md`, `docs/policy/README.md`

---

## 0. 조사 범위 현황 (완료 vs 미완료)

### 완료 범위 (본 보고에 수록)
1. **`docs/plans/done/` 3개 계획(8개 파일) 전수 졸업 감사 (100%)**:
   - `codebase-cleanup/`: `PLAN.md`(1~478줄), `MEASUREMENTS.md`(1~185줄), `EVAL_DEPENDENCIES.md`(1~26줄) 전문
   - `video-engineering-policy/PLAN.md`(1~977줄) 전문
   - `direct-encoding/`: `PLAN.md`(1~677줄) 전문, `MEASUREMENTS.md`(1~1676줄, 12.1~12.45절 전체), `HISTORY.md`(목차 + 1~410줄, 739~955줄, 1118~1192줄; 411~738줄/956~1117줄 일회성 과거 기록 축약), `REVIEW_6B.md`(목차 + 1~265줄, 567~1013줄; 266~566줄 세션별 대조표 축약)
2. **`calibration` 도메인 (`docs/policy/calibration.md` 대상, 100%)**:
   - `src/core/quality_target.py`, `src/core/encoder_specs.py`, `src/core/config.py`, `src/core/resolution_tiers.py`, `src/core/codec_groups.py`, `src/core/sample_points.py`, `src/core/encode_concurrency.py`, `src/core/precise_tune_policy.py`, `src/core/quality_probe.py`
   - `src/core/encode/`(`quality_tuning.py`, `encode_gate.py`, `encode_progress.py`, `encode_progress_estimate.py`, `encode_eta_forecast.py`)
   - `src/core/analysis/`(`frame_analysis.py`, `frame_scan.py`, `frame_margins.py`, `frame_fast_metrics.py`, `frame_metric_stages.py`, `frame_crop_region.py`, `hdr_tone_map.py`)
   - `src/core/evaluation/`(`quality_metrics.py`, `size_estimator.py`, `downscale_resolver.py`, `classification_policy.py`, `sample_tuner.py`)
   - `scripts/policy_bdrate.py`, `measure_policy.py`, `policy_metrics.py`, `policy_modes.py`, `policy_alloc.py`, `TODO.md`, `docs/plans/encode-eta-accuracy/MEASUREMENTS.md`
3. **`analysis` 도메인 (`docs/policy/analysis.md` 대상, 100%)**:
   - `src/core/analysis/` 17개 전체 + `src/core/probe_parser.py`, `sample_points.py`
   - `src/service/` 직속 12개(`analysis_probe.py`, `analysis_probe_repository.py`, `analysis_store.py`, `analysis_store_schema.py`, `analysis_timing.py`, `analysis_work_records.py`, `analyzed_dirs.py`, `cache.py`, `classifier_service.py`, `designation_content.py`, `frame_override_rows.py`, `session.py`)
   - `src/service/frame_analysis/` 9개 전체
   - `src/gui/compare/` 8개, `src/gui/preview/` 8개, `src/gui/frame_analysis_skip.py`, `src/gui/controllers/` 4개 (단, 800행 초과 GUI 4개 파일 말미 24~80행과 순수 UI 위젯/스타일 파일은 미열람)
4. **`encoding` 도메인 (`docs/policy/encoding.md` 대상, 부분 완료: 1~4.2절 초반)**:
   - 완료: 1.1 인코더/FFmpeg 능력/시험/시작 조건, 1.2 스트림/컨테이너/키프레임/최대 비트레이트, 1.3 디코딩/CPU 폴백, 1.4 10비트 SDR 유지/선택, 2.1 사후 게이트, 2.2 비파괴 배치/충돌/배치 하위 폴더/교체 대기, 2.3 `.part` 임시 파일 정리, 3.1~3.5 품질 제어(샘플, 키프레임 교정 자동 조정, 정밀 결정, 사전 예측, 조기 중단), 4.1 동시 실행/사전 검사/경로 점유/이전 폐기, 4.2 일시중지/재개/중지/이어서 인코딩/창 닫기 현행 규칙

### 미완료 범위 (별도 재개 지시 대기)
1. **`encoding` 도메인 말미(4.2절 기준 코드 이후 ~ 끝)**: 절전 방지/완료 후 동작(`power_state.py`), 재인코딩 태그/MP4 `Xtra`/이력(`encode_tag.py`, `encode_tag_plan.py`, `encode_tag_io.py`, `mp4_boxes.py`, `mp4_xtra.py`, `encode_fingerprint.py`, `encode_output_history.py`, `encode_history.py`), 진행률/추적/요약/완료 시각 예측(`encode_progress_*.py`, `encode_eta_forecast.py`, `eta.py`, `encode_decision.py`, `encode_trace.py`, `encode_snapshot.py`, `encode_summary.py`, `encode_batch_book.py`), `encoding` 측 P5 요약 및 읽은 파일 목록.
2. **`evaluation` 도메인 (`docs/policy/evaluation.md` 대상, 0%)**: `src/core/evaluation/` 7개 전체 + `src/core/` 직속(`smart_action.py`, `resolution_tiers.py`, `models.py`, `codec_groups.py`) + `direct-encoding/PLAN.md` 판정 축.
3. **`app-data-and-ux` 도메인 (`docs/policy/app-data-and-ux.md` 대상, 0%)**: `src/core/settings/` 6개, `src/core/diagnostics/` 14개, `src/core/` 직속(`config.py`, `command_history.py`, `file_sharing.py`, `logging_setup.py`, `paths.py`, `workspace_paths.py`, `exceptions.py`, `app_version.py`), `src/service/`(`data_cleanup_service.py`, `analysis_connection.py`, `sql_transaction.py`, `designations_backup.py` 등), `src/gui/` 전역 UX 보호 동작(`shared_file_handle.py`, `external_resync.py`, `restore_*`, `data_cleanup_*`, `encode_trash.py`, `table_actions.py`, `theme.py` 등).

---

## 1. `docs/plans/done/` 3개 계획 전수 졸업 분류 및 필수 선행 조치

### 1.1 `docs/plans/done/codebase-cleanup/` (`P8` 포함, 3개 파일)

| 분류 | 출처 | 핵심 내용 | 목표 매핑 | 반영 상태 |
|---|---|---|---|---|
| `(가)` | `PLAN.md` 0절 1항, 4.1절 4항, R5 | 구 `"cui"` 섹션 `data/config.json` 하위 호환 무시(`test_state_codec.py`), `DisplayConfig.duration_decimals` 제거 | `docs/policy/app-data-and-ux.md` | 미반영 |
| `(가)` | `PLAN.md` 8절 (`X1-b-D6`) | SQLite 공용 `transaction()`의 `COMMIT` 실패 시 `ROLLBACK` 보장(`analysis_connection.py`, 프레임 저장소 공유) | `docs/policy/app-data-and-ux.md` | 미반영 |
| `(가)` | `PLAN.md` 0절 3항 (R7) | 파이썬 핫 패스 가드: `VideoTableModel.data()`/`SortFilterProxyModel`/`delegates.paint()` 셀 단위 임시 `dataclass` 할당 금지, `frame_analysis`/`frame_scan`/`frame_margins` 픽셀 루프 내 새 호출/임시 할당 금지 | `docs/policy/analysis.md` 및 `AGENTS.md`/`app-data-and-ux.md` | 미반영 |
| `(나)` | `PLAN.md` 2.1절 D10~D12, `MEASUREMENTS.md` 3.11절 | 개발 게이트 실측/기각: (1) 물리 줄 수 유지(주석/빈줄 제외 기각), (2) 파편 기준 `80줄 미만 / 같은 계층 호출자 1곳 이하` 유지(`120/1`, `200/1`, `200/3` 표본 오탐 90~100%로 기각), (3) Ruff `C901=18` 도입(`PLR0913`/`PLR0915` 오탐 기각), (4) 계층 교차 단일 호출자 제외 | 앱 도메인 상수가 아닌 개발 게이트 근거 -> `REVIEW.md` 또는 `scripts/verify_module_size.py` 독스트링/`module-health-and-extensibility/PLAN.md` 이관 권장 | 코드는 반영, 기각 사유 문서만 `done/` 잔존 |
| `(다)` | `EVAL_DEPENDENCIES.md` 전체 | 표 계층 `VideoEvaluation` 의존성 표 + `gui/table` 10개 모듈 유지/통합 근거. **`encode-history/PLAN.md`가 `2-0` 출발점으로 직접 참조 중** | `docs/plans/encode-history/EVAL_DEPENDENCIES.md` 이관(또는 `encode-history/PLAN.md` 흡수) | **미반영 (`done/` 삭제 전 이관 필수)** |
| `(다)` | `PLAN.md` 5.1절, 7~8절 | D5 캐시 개편, R8 `terminology-i18n-catalog`, D12 보류, `filter_bar`/`frame_analysis_controller`, `designations_backup`, `size_estimator` 중복 곱셈, 선택 복원 회귀 -> `TODO.md`/`module-health-and-extensibility/PLAN.md` 반영 완료. 단 `TODO.md` 8~9절(181~182, 198~199줄)에 완료된 `0-4a`/`0-4b` 4건 잔존 | `TODO.md` (`2-2` 청소 대상) | 대부분 반영 / 완료 잔여 4건 청소 필요 |
| `(다)` | `PLAN.md` 0절 6항 (D8) | 구조 재편 시 테스트 비공개 결합 선행 해소. **`module-health-and-extensibility/PLAN.md`가 `done/codebase-cleanup/PLAN.md` 직접 참조 중** | 자립 문장으로 교체(`2-2`) | 미반영 |
| `(라)` | `PLAN.md` 1, 3, 4.1~4.3, 5.2, 6~8절 / `MEASUREMENTS.md` 3.1~3.10절 | 기준 커밋 줄 수/과밀/OOP/파편 스냅샷, `2-2` 합성 시나리오, 단계표/진행 기록/커밋 목록 | 삭제 대상 | - |

### 1.2 `docs/plans/done/video-engineering-policy/PLAN.md` (1개 파일)

| 분류 | 출처 | 핵심 내용 | 목표 매핑 | 반영 상태 |
|---|---|---|---|---|
| `(가)` | 1.2~1.3, 3.1(`E0-B`), 3.5~3.6(`E0-A`), 5.1(`D1`~`D3`), 5.4(`E2-0`/`E2-3`), 3.8(`E3-4`) | 탈샤나 실측 단일화, `-level:v auto` 고정 및 `compat_level` 제거/구 키 무시, NVENC 무효 `-b:v 0`/`-bufsize` 제거, AV1 10비트 SDR 유지(`D2`), `execution.ten_bit_output` 선택 설정(`E2-3`), `ENCODE_ARGS_REVISION` 재개 격리(`E2-0`), `video_identity_args` 정밀 결정 캐시 서명(`D1`), `target_maxrate_kbps` 단일화(`D3`), `source_opt_kbps`와 `target_opt_kbps` 분리 및 설정창 양방향 연동(`E3-4`) | `encoding.md`, `evaluation.md`, `app-data-and-ux.md` | 미반영 |
| `(나)` | 2.1절(사전 확인 14건), 4.1~4.3절(표본/지표/채택 및 `policy_bdrate` 판정 순서 1~8), 5.3절(조합 +1.0%p) | 영구 재측정/BD-Rate 채택 단일 기준(`scripts/policy_bdrate.py`가 4.3절 직접 참조 중) | `docs/policy/calibration.md` | 미반영 (`2-1a`에서 스크립트 참조 교체) |
| `(다)` | 3.6절(`+faststart`, 5.1/7.1 오디오), 6.5절(`U3` 표준/고화질, `U4`), 8절(`E3-4a` 중복 곱셈) | `+faststart`/`E3-4a`는 `TODO.md` 2절 반영 완료, `U4` 종료 완료. **미반영 2건**: 5.1/7.1 오디오 변환 비트레이트 규칙(`E5`), 설정창 표준/고화질 선택지(`U3`) | `TODO.md` 또는 `calibration.md` 재검토 조건 | 2건 소항목 확인 필요 |
| `(라)` | 0, 2.2, 4.4, 5.2~5.8, 6.1~6.4, 7(작업 카드 450줄), 8절 | 일회성 실행 계획, 질문 카드, 워커 브리프, 진행 기록 | 삭제 대상 | - |

### 1.3 `docs/plans/done/direct-encoding/` (4개 파일)

- **`PLAN.md` 8절 결정 1~34 + 부가 2행 매핑**:
  - `evaluation.md`(+`calibration.md`): 결정 2(기준 품질/판정 모델, `E3-4` 개정), 3(용량 추정, `E2-S`/`b1ad05f` 개정), 4(저화질 보호 연속식, `cf0b6c2` 상한 40), 5(해상도 축소/95% 가드/`bicubic`), 6(`maxrate` 방안 A+B), 25(NVENC 레벨 상한 모델 반영)
  - `analysis.md`(+`calibration.md`): 결정 19(9지점 왕복 축소/고속화/3모드/2D FFT 기각), 20(검은 띠/4면 비대칭 크롭/90% 경계/비검은 여백), 27(VR 보호), 30(분석 캐시 보존/버전 승격/복원 표시), 34(프레임 정밀 비교/미리 보기 단일 창 통합), 5.7절(`PyAV` vs `ffmpeg.exe` 역할 분담 원칙)
  - `encoding.md`(+`calibration.md`): 결정 1(직접 인코딩 단일 경로), 4/6/7(1초 키프레임/`-fps_mode passthrough`), 8(컨테이너/스트림/커버/자막/`-write_tmcd 0`), 9(결과 정책 3종/`.part`), 10(사후 게이트/태그/KF 우선), 11(FFmpeg 5.1+/능력 시험), 14(디코딩 `AUTO`/CPU 폴백), 15(인터레이스 건너뜀), 16(중지/일시중지/이어 하기/`E2-0`), 17(인코딩 중 병행/미리 보기), 18(정밀 결정), 22(인코더 단일 표 `ENCODER_SPECS`), 23(진행 화면 동작 경계), 24(절전/완료 후 동작/우선순위/충돌/`batch_subdir`), 25(`-level:v auto` 고정), 27(`hvc1`/10비트 SDR 유지 및 선택), 28(재인코딩 태그/MP4 `Xtra`/이력), 29(조기 중단/사전 예측/상수 보정), 33(키프레임 교정 품질 자동 조정), 4.5절(동시 실행 수 3/2)
  - `app-data-and-ux.md`(+`calibration.md`): 결정 17/24/30/31(내장 미리 보기 Windows 공유 핸들 잠금 해제), 32(창 활성화 외부 변경 점검/없는 파일 안내), 13.2절 승인 편차 + `HISTORY.md` 5.5절 `5c-6c`/`5c-6d`(데이터 정리 보호 규칙, 열 숨김 시 행 그룹 유지, 유휴 시 메인 창 연동 닫힘)
  - 이미 전역 승격 또는 폐기(`(다)`/`(라)`): 결정 12(`AGENTS.md` 3.2절), 13(`docs/terminology/`), 21(순서 일회성), 26(HTML 시안 `AGENTS.md` 3.1절), 6.1절(샤나 바이트 일치 폐지)
- **`MEASUREMENTS.md` (12.1~12.45절)**:
  - 현행 유효(`(나)` `calibration.md` 졸업): `12.6`(배경), `12.7`(NVENC 레벨 14건), `12.8`(MP4 `Xtra`/`mdat` 지문), `12.9`(동시 3/2, `DecodeMode.AUTO`, x265 비결정성), `12.10`(공유 핸들 탐색 지연), `12.13`~`12.23`(조기 중단, 결정 33, K/GOP/95%, VMAF 매핑/왕복/VR, 2D FFT 기각, 화질 분석 고속화, 비교 동기화, 반화소 혼합/HDR 톤매핑/비검은 여백), `12.25`(SVT-AV1 프리셋 4, `av1_nvenc` 프로파일 `0`, 10비트 유지, 연속 배율), `12.27`~`12.44`(Qt HW 디코더 기각, 비교 게이트, `B0`, `E1-A`~`E1-I`, `E4`, 스케일러 4점, 3회 시간 재측정, 화질 분석 프로파일링/VMAF 스레드 기각, 기준값 34/38/42 및 보호 상한 40)
  - 이관/폐기(`(라)` 삭제 대상): `12.1`~`12.5`(샤나 기준선), `12.11`~`12.12`(일회성 통합 확인; 단 원본 응답 넓은 조회 기각 1줄 참고), `12.24`/`12.26`(`12.28`~`12.30`으로 대체), `12.45`(`docs/plans/encode-eta-accuracy/` 이관 완료)
- **`HISTORY.md` & `REVIEW_6B.md` 누락 검증**:
  - `HISTORY.md` 11절 승인 용어는 `docs/terminology/` 졸업 완료(`encode.md` 2줄, `settings_dialogs.md` 3줄의 `HISTORY.md` 포인터만 `2-2`에서 제거). `5c-6c`/`5c-6d` 데이터 정리/그룹 유지/창 닫힘 정책만 `app-data-and-ux.md`로 졸업 필요.
  - `REVIEW_6B.md`: 실기 항목 A~F(`QA_CHECKLIST.md`), 테스트 공백 17묶음(`TODO.md` 7절), 용어(`terminology/`) 이관 완료. **미반영 발견**:
    1. 영구 UX 유지 결정 `X4-b-D3`("이어 하지 않음"이 재확인 없이 배치 닫고 `.part`를 휴지통으로 이동 - 휴지통 복구 가능 근거) + `X4-b-D11`(명령 기록 더블클릭 = 명령 복사 유지) -> `app-data-and-ux.md`/`encoding.md` 졸업 권장.
    2. `REVIEW_6B.md` 7.1절 `low` 중 `TODO.md`에도 누락된 미처분 잔여 항목들(`P4-A-D4`, `P5-A-D3`, `P5-B-D4`, `P3-B-D06`, `P4-B-D2`, `P4-B-D4`, `X2-b-D5`, `X3-a-D7`/`D9`/`D10`, `X3-b-D9`, `X4-b-D4`/`D5`/`D9`/`D10`/`D12`/`D15`~`D17`/`D19`, `P6-B-D5`/`D6`)은 `done/` 폐지 전 해소 여부 확인 또는 선별 이관 판단 필요.

### 1.4 `docs/plans/done/` 폐지(`3-3`) 전 필수 선행 조치
1. `docs/plans/done/codebase-cleanup/EVAL_DEPENDENCIES.md`를 `encode-history` 측으로 이관(`encode-history/PLAN.md:490` 직접 참조).
2. 활성 계획서 역참조 자립화(`2-2`): `module-health-and-extensibility/PLAN.md:50`, `encode-eta-accuracy/PLAN.md:7` & `MEASUREMENTS.md:3`, `encode-history/PLAN.md`.
3. `direct-encoding/PLAN.md` 13.4절 미이관 항목 2건 반영: `12.8절` 미확인 2건(한국어판 Windows 탐색기 태그 칸 이름, `moov` 선두 MP4 Windows 편집 동작) -> `docs/QA_CHECKLIST.md`, `12.40절` `E4` 조기 중단 건수 미비교 한계 -> `docs/policy/calibration.md`.
4. `TODO.md` 완료 잔여 청소(`2-2`): 8~9절 `0-4a`/`0-4b` 4건 삭제, 3절 106~108줄 보호 상한 40 완료 메모 삭제, 2~3절 실측/기각 메모(`no-sao`, `libsvtav1` q18, VMAF 스레드 기각) `calibration.md` 이관.

---

## 2. `calibration` 도메인 (`docs/policy/calibration.md` 대상, 100% 완료)

### 2.1 상수 실측 근거 요약 (현행 코드 대조 완료)

| 상수 / 설정 | 기준 코드 | 현행 값과 역할 | 실측 근거 (표본, 날짜, 핵심 수치, 출처) | 한계 및 재측정 조건 |
|---|---|---|---|---|
| `BASELINE_CQ_DEFAULT` / `MIN` / `MAX` | `quality_target.py` | `22.0` / `16.0` / `36.0` | `22.0`: `hevc_nvenc` 평균 VMAF 97.46 / NEG 96.42(17편, 2026-12-03, 12.31절 `B0`). `36.0`: q34/38/42 측정(17편, 2026-12-05, 12.44절) 평균 VMAF 90.67/85.16/77.68, 최악 82.29/72.47/59.58로 38 이상 확대 근거 없음. `16.0` 미실측 | q36 직접 측정 및 CPU 30 초과 미측정. 기본 인자 변경 시 `B0` q22 VMAF-NEG 기준 재조정 |
| `PROTECT_CQ_ABSOLUTE_MAX` | `quality_target.py` | `40.0` (보호/자동 조정 절대 상한) | 2026-12-05(12.44절, 17편): q42 평균 77.68, 최악 59.58, 하위 5% 46.5로 40 상한 확정(`cf0b6c2`) | `hevc_nvenc` 6초 구간 기준, 육안 미검증 |
| `ENCODER_QUALITY_BITRATE_K` / `QUALITY_BITRATE_K` | `quality_target.py` | `hevc_nvenc 5.8`, `libx265 5.7`, `h264_nvenc 6.2`, `libx264 6.9`, `libsvtav1 9.145`, 기본 `6.0` | 4종: 2026-11-22(12.16절, 1080p 2편 중앙값). `libsvtav1`: 2026-11-29(12.25절 프리셋 4 CRF 7~27 중앙값 `9.145`). 2026-12-04(12.38절) 유지 | 1080p 2편 기준. `av1_nvenc` 미측정(6.0). 프리셋/인자 변경 시 재측정 |
| `ENCODER_QUALITY_MAPPINGS` | `quality_target.py` | `libx265 (0.43, 8.8)`, `libx264 (0.45, 9.45)`, `h264_nvenc (0.93, 2.95)`, `libsvtav1 (2.380, -41.675)` | 3종: 2026-11-22(12.17절, 1080p 2편 q22/q26 동일 VMAF 적합). `libsvtav1`: 2026-11-29(12.25절 프리셋 4, VMAF 오차 <=0.07). 12.38절 유지 | `libx265` q22 VMAF -1.21 미달, `libsvtav1` q18 -> CRF 약 1(예상의 7.37배), `av1_nvenc` 미측정 |
| `ENCODER_SIZE_FACTORS` | `quality_target.py` | `hevc_nvenc 3.25`, `h264_nvenc 2.41`, `libx265 2.56`, `libx264 2.32`, `libsvtav1 4.305` | `h264_nvenc`: 12.17/12.38절. CPU 3종: 2026-12-04(12.38절 `E1-I`, 5+3편). `hevc_nvenc`: 12.39절 제품 모델 재탐색 2.75->3.25(조정 11편 `|비-1|` 0.261->0.205, 검증 6편 0.138->0.109; 12.40절 `E4` 합격) | q22 단일 점 기준(품질값별 기울기 편차 잔존), `av1_nvenc` 미측정(1.0). `baseline` 격자 탐색 필요 |
| `TEN_BIT_OUTPUT_SIZE_FACTORS` | `quality_target.py` | `hevc_nvenc 0.945`, `libx265 0.902`, `libsvtav1 0.953` | 2026-12-04(12.35절 `E1-E`, 8비트 10/5편): BD-Rate 중앙값 -5.45% / -9.8% / -4.7%(`b1ad05f`) | 선형 보간 산출, `video8` `libsvtav1` +5.5% 역전, 실제 10비트 원본 미검증, `av1_nvenc` 미측정 |
| `NVENC`/`X265`/`X264`/`SVT_AV1_BASE_ARGS` | `encoder_specs.py` | NVENC `p4/hq/vbr/level auto`, x265/x264 `medium`, SVT-AV1 `preset 4` | 12.25절(SVT-AV1 프리셋 4), 2026-12-04 12.32절(NVENC 14/11변형 0건 채택), 12.33절(CPU 8변형 0건 채택) | 6초 구간, PC 1대, FFmpeg 2024-12 기준 |
| `HEVC_LEVEL_LIMITS` / `H264_LEVEL_LIMITS` | `encoder_specs.py` | HEVC Main(3.1~6.0), H.264 High(3.1~5.2) 자동 레벨 상한 | 2026-11-18(12.7절, 14건 레벨 일치), 2026-12-04(12.36절 4K60 3편 `-maxrate` 해제 시 +86~+207% 폭증) | 4K60 고움직임 `hevc_nvenc` 5.1 Main(40Mbps) 포화(VMAF-NEG ~96.2) 한계 |
| `keyframe_1s_increase_rate` | `config.py` | 기본 `0.06` (`0.00~0.50`) | 2026-11-22(12.16절 12편 중앙값 0.051), 12.34/12.38절 유지 | 움직임 의존성 큼(정적 최대 0.265) |
| `AUTO_JOBS_HARDWARE` / `CPU` | `encode_concurrency.py` | `3` / `2` | 2026-11-18(12.9절 16/2편): NVENC 1~3 편차 내, x265 메모리 여유 위해 2 | PC 1대 기준 |
| `DEFAULT_SCALE_ALGORITHM` | `resolution_tiers.py` | `"bicubic"` | 12.25/12.37/12.41절(축소 6+4편 4점 BD-Rate): `spline` `KEEP`, `lanczos` `SPLIT`(SSIM +2.54%/+2.02% 반대) | CPU 미측정. 변경 시 18편 화질 분석 대조 및 `analysis_version` 상승 필요 |
| `MIN_DOWNSCALE_AREA_RATIO` | `resolution_tiers.py` | `Fraction(95, 100)` | 12.16/12.25절 18편 모두 차단 0건(미분리 유지) | 95~100% 경계 표본 부재 |
| 샘플/키프레임 교정 10개 상수 | `sample_points.py`, `quality_tuning.py` | `5x2s`, `3`워커, `1.00`/`0.95`/`1.5`/`[4.0, 12.0]`, 재시도 `0.25`/`1.10`/`0.4`/`1` | 2026-11-21(12.15절 6+3편): `5x2s` 중앙 오차 14.1%, 3워커 35~48% 단축, 6편 중 4편 샘플 적중, `0.25/1.10`에서 `video1` 포착/`video2` 미개입 | `out_time` 없는 MKV/커버 MP4 감시 제외 |
| `EARLY_STOP_MIN_PROGRESS` / `MARGIN` / `RECHECK_SEC` | `encode_progress.py` | `0.10` / `1.20` / `1.0`초 | 2026-11-19(12.13절 96격자 53궤적, 12.14절): 오중단 0건 중 폐기 19/24(79%) 포착, 시간 36.8% 단축 | `video8` 1.156까지 상승(여유 4%), `E4` 이후 건수 미재검증 |
| `VMAF_THREADS` / `FOUR_K_MIN_LONG_SIDE` / `SSIM_DB_MAX` | `quality_probe.py` | `4` / `3840` / `100.0` dB | `VMAF_THREADS=4`: 2026-12-05(12.43절 17편 4영상 동시 분석 74.7~81.2s vs 5/8스레드 79.2~82.3s, 산포 이내). `3840`/`100.0`: 12.17절 | 단독 직렬에서만 8스레드 3~23% 단축 |
| 화질 분석/여백/HDR/비교 상수 | `frame_analysis.py`, `frame_scan.py`, `frame_margins.py`, `hdr_tone_map.py`, `frame_compare_playback_rules.py` | 왕복 `98.0`/`0.996`, 조기 마진 `+0.002/-0.001/+-1.5`, `VMAF_SUBSAMPLE=2`, 3모드 `0.5/1.0/2.0s`, VR `1.95~2.05/2560`, 검은 화면 `26/0.98/24.0`, 혼합 `0.5~0.7`, 비검은 여백 8상수, HDR `hable:desat=0`, 비교 `1`프레임/`60`fps/`1.4`배 | 12.17절(왕복/VR), 12.19절(고속화 23/23 일치 6.3배 단축, PyAV 22배 단축, 3모드), 12.20/12.28/12.30절(비교 동기화/게이트), 12.21절(41편 혼합 열), 12.22절(HDR `video12`), 12.23절(42편 비검은 여백) | HDR 표본 1편, 혼합 열 사례 1편, VR 2:1 일반 영화 오탐 존재(`TODO.md` 1.2절), 비교 4K60 5x 한계 |
| 배치 ETA 예측(화면 미연결/보류) | `encode_eta_forecast.py` | 가중치 `0.24`/`0.76`/`10.23`, 슬롯 `0.5`, 귀속 `0.75` | 12.45절 & `encode-eta-accuracy/MEASUREMENTS.md` 1절(배치 78/81, `--matrix` 16/22 통과) | 화면 미연결. 독립 PC 2배치+ 수집 후 전 조건 통과 시 연결 |

### 2.2 인코딩 정책 채택/판정 규칙 (`scripts/policy_bdrate.py`, `scripts/measure_policy.py`)
- **표본 배정(`scripts/policy_alloc.py`, 고정/변경 금지)**: 조정용 11편(`video1,2,3,6,7,9,10,13,14,16,17`), 검증용 6편(`video4,5,8,11,15,18`), CPU 조정용 5편(`7,9,13,14,17`), CPU 검증용 3편(`8,15,18`), 제외 5편(`12,19,20,21,24`), 실행 확인 2편(`22,23`). 구간 10초~6초.
- **측정/BD-Rate(`policy_metrics.py`, `policy_bdrate.py`)**: 사전 `noop` MD5 걸러내기(q22/q30) -> 기본 4점 `(18,22,26,30)`(+부족 시 `34,38`) -> 주 지표 VMAF-NEG + 보조 5종(VMAF, XPSNR-Y, SSIM, CAMBI, VMAF 하위 5%) + 패킷 크기 합 기반 `kbps` -> Fritsch-Carlson PCHIP 보간(`MIN_POINTS=4`, 겹침 `>=50%`, `TRAPEZOIDS=400`).
- **판정 순서 (`policy_bdrate.decide`, 1~8번)**:
  1. 조정용 측정 수 < 배정 x `0.70` -> `KEEP` (`sample-shortage`)
  2. 조정용 BD-Rate 중앙값 > `-3.0%` -> `KEEP` (`gain-too-small`)
  3. 검증용 BD-Rate > `+2.0%` 표본 `>= 2` -> `KEEP` (`holdout-regression`)
  4. 시간 비율 > `2.00` -> `KEEP` (`too-slow`)
  5. 시간 비율 > `1.30` & 중앙값 > `-8.0%` -> `KEEP` (`slower-small-gain`)
  6. 시간 비율 > `1.30` & 중앙값 <= `-8.0%` -> `SPLIT` (`slower-big-gain`)
  7. 보조 지표 중앙값 중 하나라도 반대(XPSNR/SSIM > `+2.0%`, CAMBI > `+0.5`, 하위 5% VMAF < `-0.5`) -> `SPLIT` (`aux-conflict`)
  8. 그 외 -> `ADOPT` (`ok`)
- **문서 추가 특례(코드 밖 규칙)**: 10비트 승격(BD-Rate <= `-3.0%` 또는 CAMBI <= `-0.5`, 시간 상한 `1.25`), 2초 GOP(`-4%` & VFR 최대 간격 초과 0건), 레벨 상한 해제(동일 크기 VMAF `+0.5` & 검증 크기 `+10%` 초과 0건), 연속 배율(`fit_tier` 대비 `-2%`), 복수 `ADOPT` 타이브레이커(중앙값 -> `0.5%p` 이내 속도 -> 옵션 수), 조합 추가 이득 `>= 1.0%p`.

### 2.3 기각된 대안 및 재검토 조건 (핵심 14건)
1. **2D FFT 방사형 스펙트럼 + `numpy`**(12.17~12.18절): 대조군 6/10 오판, 모션블러 오염, 순이득 0 -> 시간축/비등방성 보정 입증 시 재검토.
2. **NVENC `-b_ref_mode middle` 및 무효 `-bufsize`/`-b:v 0`**(`video-engineering-policy` 2.1절): CQ 모드 바이트 동일 무효 -> SDK/FFmpeg 동작 변경 시.
3. **NVENC 옵션 14/11종**(`p5~p7`, `multipass`, `aq`, `uhq`, `tf_level`, 12.32절): 전부 `KEEP`(최고 `p7` -1.91%/2.14x) -> 차세대 GPU/SDK 시.
4. **CPU 옵션 8종**(`libx265 slow` -18.24%/2.436x `too-slow`, `no-sao` -2.71% 미달, `libsvtav1 preset 6` +11.98%, 12.33/12.42절): 전부 `KEEP` -> 고화질/속도 프리셋 선택지 또는 표본 확대 시.
5. **2초 GOP 선택지**(12.34절): `h264_nvenc`만 -4.79%, VFR 최대 2.628s 초과 -> 탐색 요구 완화 시.
6. **8비트 원본의 10비트 기본 활성화**(12.35/12.42절): 선택 설정(`ten_bit_output`, 기본 `False`)으로 확정, `libsvtav1` 1.355x `KEEP` -> 기기 호환 확보 시.
7. **4K60 NVENC 레벨 상한 해제**(`l62` 및 `-maxrate` 60~120M, 12.17/12.25/12.36절): 용량 +86~+207% 폭증, 이득 미입증 -> High Tier + 방안 B 곡선 입증 시.
8. **축소 보간 기본값 `lanczos`/`spline` 및 `accurate_rnd`**(12.37/12.41절): `accurate_rnd` 무효과, `spline` `KEEP`, `lanczos` SSIM 반대 `SPLIT` -> 실화면 합의 + 18편 판정 확인 시.
9. **연속 배율 단독 승격 및 규격 상한 제거**(12.25/12.37절): `fit_tier` 대비 +45~+49% 열위, 규격 상한 제거 시 과투입 위험.
10. **조기 중단 `frame` 기반 진행률 대체**(12.14절): MKV 오중단 2건 -> 컨테이너 고정 바이트 분리 검증 시.
11. **화질 분석 GPU 디코딩(`-hwaccel auto`/`cuda`) 및 `VMAF_THREADS` 상향**(12.19/12.43절): 일반 표본 느림 또는 동시 실행 산포 내 차이 없음.
12. **전 코덱 GPU 디코딩/GPU 스케일 인코딩**(12.9/12.33절): 속도 열위 및 WMV/커버 실패 -> `DecodeMode.AUTO` 유지.
13. **화질 비교 Qt HW 디코딩(`d3d11va`/`d3d12va`)**(12.27절): `d3d12va` 39GB 폭증 `0xC0000409` 크래시, 5x 미개선 -> `none` 유지.
14. **배치 ETA 온라인 가중치 적합 & 즉시 연결, `sys.setswitchinterval`, MP4 `+faststart`, `libsvtav1` q18 보정**(12.31/12.38/12.45절, `TODO.md` 2~3절): 일반화 실패/성능 저하/오프셋 위험 -> 각 재검토 조건 충족 시.

### 2.4 코드 대 문서 불일치 발견
1. `TODO.md` 3절 106~108줄: `PROTECT_CQ_ABSOLUTE_MAX = 40.0`이 이미 코드(`cf0b6c2`)에 반영되었으나 미구현처럼 잔존.
2. `help_concepts_page.py` (`MEASURED_BASELINE_CQ_MAX = 30.0`): 12.44절에서 `hevc_nvenc` 34/38/42가 추가 실측됨(타 4종 인코더는 30까지라 기준 명확화 필요).
3. `frame_compare_playback_rules.py` 대 12.20절: 코드의 `PAIR_BUFFER_FRAMES=24`, 쿨다운 `1.0s` 등이 12.20절(`6`, `0.2s`)에서 갱신됐으나 문서 미동기화.
4. `policy_metrics.py`는 `VMAF_THREADS=4` 사용(`video-engineering-policy/PLAN.md` 4.2절 예시는 `8`).

---

## 3. `analysis` 도메인 (`docs/policy/analysis.md` 대상, 100% 완료)

### 3.1 파일 탐색, 지문, 볼륨/저장 장치 레인 제어
- **현행 규칙**:
  - 지원 확장자 19종(`VIDEO_EXTENSIONS`), `os.scandir` 단일 순회로 크기/`mtime_ns` 동시 수집. 재귀 탐색 시 숨김(`.`), 심볼릭 링크, `excluded_dirnames`(보관/출력 폴더) 진입 금지.
  - 내용 지문: `blake2b(16B)`에 `filesize_bytes(8B LE)` + 파일 `<=128KiB` 전체 / 초과 시 앞뒤 각 `64KiB` (`mtime` 제외).
  - 볼륨 식별: Windows `vol:<시리얼>` / `unc:<공유루트>` / 폴백 `path:<루트>`(캐시 TTL 60초, 마운트 루트 캐시 4096), POSIX `dev:<st_dev>:<루트>`.
  - 저장 장치 레인: Windows 접근 권한 `0` + 읽기 전용 `ALLOWED_IOCTL_CODES` 2종만 허용, 물리 `disk_number` 우선 레인 묶기. `SSD`/`HDD`/`UNKNOWN` 상한 무제한(`None`), `NETWORK`만 `max(1, min(32, cpu+4)//2)`.
- **기준 코드**: `file_manager.py`, `file_fingerprint.py`, `volume_identity.py`, `storage_probe.py`, `prober.py`, `cache.py`
- **확인된 근거**: 단일 `scandir` 네트워크 비용 절감, 지문+볼륨 ID 기반 이동/개명 재사용(`b6f6ece`, `40c90bf`), 권한 0 IOCTL 안전 경계(`ffcae06`), 외장 HDD 실측에서 동시 상한 축소 시 처리량 저하로 `HDD_LANE_LIMIT=None` 확정(`c3050a1`).

### 3.2 프로빙 파싱, 4단계 조회, 분석 캐시 보존/복원, 분석 이력/배속 추천
- **현행 규칙**:
  - `PROBE_VERSION = 6`, `KEYFRAME_MEASURE_VERSION = 1`. 커버(`attached_pic=1`) 제외 첫 비디오 선택, 길이 우선순위(`영상 스트림 -> 스트림 태그 -> 컨테이너`), 비트레이트 미상 시 오디오 차감(최소 영상 점유 `0.85`), 90/270도 회전 시 가로/세로 교환, 10비트/HDR(`smpte2084`/`arib-std-b67`/`dovi`)/VR(`Spherical Mapping`, `Stereo 3D`)/인터레이스 추출. MP4 계열 `Xtra`/`mdat` 보강. 정밀 분석은 `-show_packets -read_intervals %+10.5` 단일 호출(창 `2.5/5.5/10.0s`, `<=1.0s` 짧은 영상은 길이 그대로, 타임아웃 30s, 취소 시 프로세스 종료, `probe_raw` zlib level 6 보관).
  - 4단계 조회: (1) 볼륨 위치+크기+mtime -> (2) 레거시 파일명+크기+mtime+`root_scope` -> (3) 동일 크기 후보만 병렬 지문 -> (4) `ffprobe`(기존 유효 키프레임 버전 승계).
  - 버전 호환(`probe_version_rules.py`): v3~v6 재사용(v4->v5는 `.mkv`/`.webm`만 `probe_raw` 재파싱, v5->v6 `stream_summary` 보완), `<3` 또는 `>6`은 `ROW_LEGACY` -> `재분석 필요` 블러 및 인코딩 제외. `CONTENT_UPSERT_SQL`은 더 낮은 `probe_version`/`keyframe_version` 덮어쓰기 금지(빠른 분석이 정밀 키프레임 보존).
  - `load_stored_rows`는 DB 쓰기/지문 계산/`ffprobe` 금지(1~2단계만). 스키마 DDL 해시 기반 `SCHEMA_VERSION`, 읽기 전용 확인, `REBUILD_DISK_MARGIN=2.0` 안전 마이그레이션, 손상 시 `.corrupt-<나노초>` 보존.
  - 분석 완료 폴더(`analyzed_dirs.json`) 없는 새 폴더는 자동 분석 금지(`recursive=False`로 `True` 미승격). 소요 시간 예측은 최근 `10`회 실측 평균(이력 없으면 미표시). 시스템 배속 추천은 CPU/GPU 세대 x 코덱 배율 표 사용.
  - 영상별 지정 7개 테이블은 분석 캐시 비우기/재구축과 독립 보존, 내용 키로 이동(이관)/복사(복제) 추적, 파일 변경 시 미적용하되 원본 교체 후 비교를 위해 즉시 삭제하지 않음.
- **기준 코드**: `probe_parser.py`, `probe_version_rules.py`, `reanalysis_notice.py`, `analysis_probe.py`, `analysis_probe_repository.py`, `analysis_store_schema.py`, `analyzed_dirs.py`, `analysis_timing.py`, `system_probe.py`, `designation_content.py`, `frame_override_rows.py`
- **확인된 근거**: 결정 10(영상 길이 우선 `ee26e52`), 단일 `ffprobe` 통합(`6b0400d`), 결정 30(캐시 보존/무프로빙 승격), 읽기 전용 스키마 확인(`8644972`), 미분석 폴더 자동 실행 차단(`079a8e5`, `18a56ed`), 내용 키 지정 이관(`81053ec`, `b6f6ece`).

### 3.3 화질 분석 (여백/크롭, 9지점 왕복 SSIM/VMAF, HDR/VR/건너뜀)
- **현행 규칙**:
  - 1단계 9지점 스캔: 10~90% 9지점(20초 미만도 9지점), PyAV 키프레임 Y 평면 직접 스캔(배치 spawn 풀) + CLI PGM 폴백. 검은 화면(`Y<26` 98%+), 검은 띠(`평균<=24.0`, `편차<=8.0`, `계단>=6.0`, 완만한 어두운 경계, 반화소 혼합 열 `0.5~0.7`, 잔여 3줄, 자막 섬 건너뛰기, 밝은 첫 줄 과충격 `>2.0`), 비검은 평탄 여백(`절사편차<=3.0`, 6줄+, 계단 `>=6.0`, 밝기차 `<=2.0`, 3/4 합의).
  - 4면 합집합(최소 3상자, 3/4 합의 허용폭 `max(8px, 2%)`, 어두운 근거 바깥 지점 무시 시 `needs_crop_review` 자동 크롭 보류), 짝수 정렬, 활성 화면 `> 90%`이면 검은 띠 없음, 구간별 여백 차이(`margins_vary`)는 안내 플래그만. 크롭 우선순위: VR 보호 > 수동 활성 화면 > 전역 끔/제외/확인 보류/검은 띠 없음.
  - 2~3단계 왕복 측정: 3모드(`fast` 0.5s v557 / `balanced` 기본 1.0s v558 / `precise` 2.0s v559, 보간별 stride 10), 1패스 `split` SSIM + 적응형 4라운드 `(4,)->(2,6)->(0,8)->(1,3,5,7)` + 정지/평탄(`>=40dB`) 제외 + 조기 확정 마진(`+0.002/-0.001`, `+-1.5`) -> SSIM 통과 최저 규격부터 역순 `VMAF_SUBSAMPLE=2` 검증(4K `vmaf_4k_v0.6.1`). 배치 4워커 / 내부 `1편:4, 2~3편:2, 4편+:1`, 1편 완료 즉시 캐시 저장. 임계값 변경 시 저장된 `tier_scores`로 무재측정 재판정.
  - HDR: `zscale`+`tonemap=hable:desat=0`->`bt709` 선행(PyAV 미지원 시 CLI, 둘 다 미지원 시 `unmeasurable` 차단). VR: 메타데이터/수동/2:1(`1.95~2.05`, 긴 변 `>=2560`) 보호. 자동 배치 건너뜀: `PASS_EXCEPTION`, `PASS_ALREADY_ENCODED`, 인터레이스, `PASS_HDR`, `manual_target`(자동 여백 감지는 `manual_target` 미제외); 강제 실행은 무시. 최소 규격 미만은 여백 감지만.
- **기준 코드**: `frame_scan.py`, `frame_margins.py`, `frame_crop_region.py`, `frame_analysis.py`, `frame_fast_metrics.py`, `frame_metric_stages.py`, `hdr_tone_map.py`, `frame_analysis_service.py`, `frame_analysis_skip.py`
- **확인된 근거**: 결정 19/20/27, `MEASUREMENTS.md` 12.17~12.19/12.21~12.23절, 열린 매트/확인 보류(`d080680`, `e8d3ed4`), 구간별 차이 안내 전용(`9241281`), HDR 미지원 측정 차단(`e3dbb79`).

### 3.4 전후 비교 및 크롭 수동 편집/미리 보기 정책
- **현행 규칙**:
  - 비교 대상: 최근 `DONE`/`REPLACE_PENDING` 결과 최상단 + 활성 화면 하위 규격. 기본 선택: 인코딩 결과 > 화질 분석 후보 > 첫 규격. 원본은 `_원본보관` 우선. `crop_filter` 복원해 1:1 정렬.
  - 추출 하이브리드: PyAV 상주 `PersistentFrameDecoder`(Windows 공유 핸들, 1초 이내 순차 디코딩, `decode_nearest`로 VFR 1프레임 어긋남 방지) + 미지원/비직각 회전 시 FFmpeg BMP 폴백. 시크 디바운스 `120ms`.
  - 실시간 재생: 두 파일은 주(오디오)+종(무음) `QMediaPlayer`, 버퍼 `24`장, 짝 허용 `1`프레임, `200ms` 동기화(2프레임 초과 시 `+-4%` 미세 조정, 고배속 연속 지연 시 양측 동시 감속 하한 35%, 강제 시크 `0.5~2.0s` & 쿨다운 `1.0s`), 화면 갱신 게이트(`60fps` + 비용 평활 `0.3` x `1.4`). SW 디코딩(`none`) 유지.
  - 3모드(`split` 0.05~0.95 / `toggle` / `side`), 1:1 물리 픽셀(`draw_scale = 1/dpr`, 범위 `0.05~8.0`), OpenGL 2.0 3-plane YUV420P/NV12 셰이더(크롭 경계 UV 클램핑, 확대 필터 4종 기본 `bicubic`).
  - 수동 크롭 편집: 일반 미리 보기에서만 활성, 창 열기/숨김 시 꺼짐 초기화. 8방향 손잡이 `8px`, 최소 `32px`, 짝수 정렬, 되돌리기 `20`단계, Windows `WM_NCHITTEST` `HTCLIENT` 보호 + `20px` 편집 여백. 미리 보기 위치 기억은 시작 `<0.5s` / 끝 `<=1.0s`에서 삭제.
- **기준 코드**: `frame_compare.py`, `frame_compare_decoder.py`, `frame_compare_playback_rules.py`, `frame_compare_gl.py`, `crop_edit.py`, `crop_resize_guard.py`, `preview_playback.py`
- **확인된 근거**: 결정 34, 12.24/12.27~12.30절, GPU YUV/동기화 커밋(`ff718e9`, `5e2abe2`, `4a9e4bd`, `122e36f`), `WM_NCHITTEST` 보호(`3b8b37b`), 확인 표시 연동(`e8d3ed4`).

---

## 4. `encoding` 도메인 (`docs/policy/encoding.md` 대상, 부분 완료: 1~4.2절 초반)

### 4.1 인코더/FFmpeg 능력, 스트림/컨테이너/디코딩/10비트
- **현행 규칙**:
  - `ENCODER_SPECS`: 활성 6종(`hevc_nvenc` 기본, `libx265`, `h264_nvenc`, `libx264`, `av1_nvenc`, `libsvtav1`), 보류 2종(`hevc_qsv`, `hevc_amf`). 판정/탐색은 기준 척도(`hevc_nvenc -cq`), 명령 생성 시 `to_encoder_quality` 선형 매핑 후 정수 인코더 마지막 반올림.
  - FFmpeg 최소 `5.1`(날짜 빌드 `2023-02` 이후), `libvmaf` 확인, 타임아웃 `10s`. 인코더는 `1280x720` 1프레임 `lavfi testsrc2` 시험 인코딩(타임아웃 `20s`, 데몬 스레드, `(exe, version, encoder)` 캐시). 시작 상태 우선순위: 분석 중 -> 인코딩 중 -> 대상 없음 -> FFmpeg 불가 -> 시험 중 -> 인코더 불가 -> 활성. `ENCODE_ARGS_REVISION = 0`.
  - 스트림 매핑: 명시 `-map 0:<idx>`. 커버(`attached_pic=1`) 복사 유지 + 모든 영상 옵션에 `:v:<out>` 부착. 비호환 오디오 `aac`, 텍스트 자막 MP4/MOV는 `mov_text`, 비트맵 자막은 MKV 강제, 데이터 스트림 제외 + MP4/MOV `-write_tmcd 0`, 메타/챕터/색 정보/자동 회전/`hvc1` 적용. `keep` 컨테이너 정책은 `FAMILY_STANDARD_CONTAINERS`와 `TAG_RECORDABLE_CONTAINERS`(`mp4,mov,mkv`) 교집합일 때만 유지.
  - 키프레임/타이밍/최대 비트레이트: `-g round(fps)`, `-fps_mode passthrough`, `-force_key_frames` 미사용. `general_maxrate_kbps = min(tier_max, ceil(corrected * 1.5 / 100) * 100)`. NVENC는 `-maxrate` 단독, CPU는 `-bufsize = 2 * maxrate` 병기. 인터레이스(`tt/bb/tb/bt`) 인코딩 전 건너뜀.
  - 디코딩: `-threads 0 -thread_type frame`, `DecodeMode.AUTO`(HEVC/AV1만 `-hwaccel auto`, 나머지 CPU) 고정. 본 인코딩 비취소/비조기중단 실패 시 `CPU_ONLY` 1회 자동 재시도(`decode_retry=True`).
  - 10비트 SDR: 10비트 SDR 원본은 HEVC/AV1에서 10비트 유지(`p010le`/`yuv420p10le`, `av1_nvenc -profile:v 0`, `libsvtav1` 프로파일 생략), H.264는 8비트 강등+사유 기록. 8비트 SDR 원본은 `execution.ten_bit_output=True`(기본 `False`)일 때만 HEVC/AV1 10비트 승격(H.264/HDR 제외).
- **기준 코드**: `encoder_specs.py`, `ffmpeg_capability.py`, `encoder_trial.py`, `encode_start_state.py`, `stream_layout.py`, `encode_plan.py`, `ffmpeg_command.py`, `encode_item_execution.py`
- **확인된 근거**: 결정 6/7/8/11/14/15/22/25/27, `MEASUREMENTS.md` 12.5/12.9/12.25/12.32~12.37절, `a40a2c5`(720p 시험 인코딩), `815ca1f`(NVENC 무효 인자 제거), `e4dc884`/`0aa609f`/`b1ad05f`(10비트 SDR), `48418a6`(CPU 재시도 배지).

### 4.2 사후 게이트, 비파괴 배치, 교체 대기, `.part` 정리
- **현행 규칙**:
  - 게이트 목적(`GatePurpose`): `keyframe_exceeded`이면 판정 무관 `KEYFRAME_FIX` 최우선 -> `COMPAT` -> `TRANSFORM`(직접 지정/수동 활성 화면) -> `SAVING`.
  - 검사 순서: (1) 무결성(`ffprobe`, 데이터 제외 스트림 수 일치, 영상 길이 오차 `<= max(0.5s, 0.5%)`) -> (2) 처리 표식(`hidden`: 상세 값, `visible`: 상세 값+키워드) -> (3) 크기(`SAVING`은 `>=원본` 폐기; `TRANSFORM`/`KEYFRAME_FIX`/`COMPAT`는 `>1.30x` 정수 비교 시 `PASS_SURGE`, 원본 교체 모드에서는 `REPLACE_PENDING` 보류).
  - 배치 정책 3종: `archive_original`(기본, 같은 폴더 `_원본보관` 이동 후 배치, 실패 시 롤백->`REPLACE_PENDING`), `separate_output`(계층 유지, 선택적 `batch_subdir` 1회 생성), `replace_original`(동일 경로 `os.replace`, 확장자 변경 시 무덮어쓰기 이동 후 원본 삭제). 완료 시 `os.utime` 원본 `mtime_ns` 동기화, 결과 이력 기록, 분석 캐시 원본 행 삭제, 인코딩 지정 자동 해제(`separate_output` 설정 유지 예외).
  - 충돌 정책: `skip`(기본), `number`(최대 999), `overwrite`(**`separate_output` 결과만 한정**, 배치 내 중복은 `number` 폴백; 타 정책에서는 `number` 강제). 구 `settings_subdir`은 복원 시 `number` 전환.
  - 교체 대기(`REPLACE_PENDING`): 배치 끝 자동 1회 재시도하되 급증 보류는 제외(사용자 명시 조작만). `.part` 부재 시 기록된 `output_size`와 최종 파일 크기 일치할 때만 마무리 인정(`e6582f5`). 사용자 직접 폐기(`DISCARDED_BY_USER`)는 이전 폐기 제외 대상에서 빠짐(`a65377b`).
  - `.part` 정리: `BLOCKED`(교체 대기/포기, 열린 배치 `RUNNING`/`PENDING`, 최근 10분 수정) 선택 불가, `RECORDED`/`OWN_RESULT`/`UNKNOWN` 분류. 영구 삭제 대신 휴지통 이동(직전 `stat` 재확인), 기록 밖 `.part` 자동 삭제 금지.
- **기준 코드**: `smart_action.py`, `encode_gate.py`, `encode_paths.py`, `encode_placement.py`, `encode_replace_pending.py`, `encode_leftovers.py`
- **확인된 근거**: 결정 9/10/16, `a2b7712`(`TRANSFORM`/급증 보류), `1bd025f`(`overwrite` 한정), `50e57bd`(`batch_subdir`), `e6582f5`/`4cc5cb1`(크기 검증), `4874466`(`.part` 보호).

### 4.3 품질 제어 (샘플, 키프레임 교정 자동 조정, 정밀 결정, 사전 예측, 조기 중단)
- **현행 규칙**:
  - 샘플 구간: 20초 미만 1구간, 이상은 10~90% 균등(화질 분석 9x2s, 교정/예측 5x2s 병렬 3워커, 정밀 결정 3지점+검은 화면 `>=50%` 제외). 본 인코딩 인자 빌더 재사용, `SampleGroupProcess`로 일시중지/우선순위 전파.
  - 키프레임 교정/변환/호환 자동 조정: 비영상 분리 목표 `V_orig*(1+r_kf)`, 범위 `[job.quality, min(Q+delta_max, max(Q, 40.0))]`, 1~2차 5x2s 샘플(통과 1.00, 안전 0.95, 최소 간격 1.5, 기울기 `[4.0, 12.0]/scale`) + 본 인코딩 감시(`>=0.25`, `>1.10x`, 상향 `>=0.4`, 최대 1회 재시도, `out_time` 없는 MKV/커버 MP4 제외).
  - 정밀 결정(`SAVING` 전용): `selective`(기본: 축소, `ENCODE_OVER`, 경계 `+-0.15`)/`all`/`off`. 목표 VMAF `98.0`/SSIM `0.996`(VMAF 불가 시 SSIM 대체), 게이트 프로브 선행(최대 5회) + 상한 점프 + 지역 시간 예산(기본 120s, 10~600s) + 정수 격자 스냅. 자동 축소 후보는 `[원본+보호Q]` vs `[축소+기준Q]` 비교(동률 원본 유지, 수동 축소 제외). 캐시 `sample_tuner_cache`(v7, 내용 지문+`video_identity_args` 해시, 취소/예산 미수렴 미저장).
  - 절약 사전 예측: 5x2s 실행(불완전 구간은 예측 불신->본 인코딩 진행) -> `> corrected_target * 1.15` 시 추가 시간 0초 품질 상향(`>=0.4`) -> `>= source * 1.05` 시 즉시 `DISCARDED`.
  - 진행 중 조기 중단(`SAVING` 전용): `out_time` 기반 1.0s 간격, 진행 `>=0.10` & 추정 `>= source * 1.20` 시 중단->`DISCARDED`(MKV/커버 MP4 제외, CPU 재시도 없음, 종료 코드 0이면 일반 게이트).
- **기준 코드**: `sample_points.py`, `quality_tuning.py`, `precise_tune_policy.py`, `sample_tuner.py`, `encode_sample_predict.py`, `encode_early_stop.py`
- **확인된 근거**: 결정 6/18/29/33, 12.13~12.15/12.17/12.43~12.44절, `653a917`(게이트 프로브/표본화 1.65x, 구간 동시 실행 8.8% 기각), `88f5eb1`(`ENCODE_OVER` 포함), `4889fb4`(0초 상향), `cf0b6c2`(상한 40).

### 4.4 배치 실행 (동시성, 사전 검사, 경로 점유, 이전 폐기, 일시중지/재개/중지/창 닫기 - 4.2절 초반까지)
- **현행 규칙**:
  - 동시 수: `0`(자동) = NVENC `3`/CPU `2`(CPU 코어 수 캡핑), 지정 시 `CONCURRENT_JOBS_MAX = 4` 상한. 배치 시작 시 설정/작업 SQLite 고정 및 대기 항목 지문 검증(변경 시 캐시 삭제+`SKIPPED`).
  - 항목 사전 검사: 원본 `stat`, 디스크 여유 `1.1x`, `ffprobe`/인터레이스, 충돌 `skip`, 보관 경로 존재, `.part` 잔존(미기록), `ResultPathClaims` 경로 점유(`PATH_IN_USE`). 이전 폐기(`DISCARDED_BY_USER` 제외)는 크기/mtime/인코더/품질 일치 시 제외(직접 지정/`keyframe_exceeded` 예외). 프로세스 우선순위 5단계 본 인코딩+샘플 전파.
  - 일시중지(`psutil`, 중복 suspend 방지, `PausableClock` 일시중지 제외, 10분 장시간 안내/자동 중지 없음), 현재 후 중지/즉시 중지/개별 중지, 이어서 인코딩(보관 후 중단 `.part`는 `REPLACE_PENDING` 보존, `ENCODE_ARGS_REVISION` 불일치/원본 변경 제외, 기록된 `.part`만 삭제), 창 닫기(`CLOSE_NOW`/`WAIT`/`ASK`).
- **기준 코드**: `encode_concurrency.py`, `encode_batch_control.py`, `encode_path_claims.py`, `encode_previous_discard.py`, `encode_pause.py`, `encode_resume.py`, `encode_close.py`
- **확인된 근거**: 결정 9/16/17/24, 12.9절, `f4771c4`/`0f7298f`/`a65377b`(이전 폐기), `a4751e0`(샘플 우선순위).

---

## 5. 미확인 Why (`P5` 후보) 통합 목록 - 확보 범위 기준

코드/문서/Git 이력에서 현행 값과 동작은 확인되었으나 설계 의도나 수치 선정 근거가 확인되지 않은 항목입니다.

### A. 판정/용량 추정/품질 기준 초기 상수 (`calibration` 조사에서 검출, `evaluation` 재개 시 Git 정밀 대조 필요)
1. `config.py`: `over_bitrate_ratio=1.2`, `low_bitrate_ratio=0.8`, `keyframe_interval_sec=2.2`, `codec_upgrade_min_gain_ratio=1.25`, `area_scaling_exponent=0.82`, `fps_scaling_exponent=0.60`, `base_target_kbps=1500`, `CodecWeightsConfig(0.65/0.80/1.30)`, `SavingsConfig(5.0/3.0/50.0)`, `encode_speed_factor=1.0`.
2. `codec_groups.py`/`classification_policy.py`/`quality_metrics.py`: `_STATIC_CODEC_WEIGHTS(1.60/2.50)`, `MIN_OPTIMAL_BITRATE_KBPS=100`, `FPS_HYSTERESIS_TOLERANCE=2.0`, `MIN_ENCODE_SPEED_FACTOR=0.01`, `LEGACY_BLOCK_NOISE_MIN_WEIGHT=1.30`, `LEGACY_BLOCK_NOISE_MAX_RATIO=0.90`, `INTRA_CODEC_MIN_WEIGHT=2.0`.
3. `resolution_tiers.py`: 8개 `max_bitrate_kbps`(900~16600), `MAXRATE_HEADROOM_WARN_RATIO=1.5`, `MIN_DOWNSCALE_AREA_RATIO=95/100`(실측 차단 0건).
4. `quality_target.py`: `BASELINE_CQ_MIN=16.0`, `PROTECT_CQ_OFFSET=4.0`, `PROTECT_CQ_DELTA_MAX=6.0`, `SAME_OR_BETTER_CODEC_OVER_MARGIN=0.15`, `TEN_BIT_SDR_OVER_MARGIN=0.10`, `MAXRATE_HEADROOM_MULTIPLIER=1.5`, `MAXRATE_ROUND_KBPS=100`, `TUNE_TIME_BUDGET_SEC=120.0(10~600)`, `DEFAULT_TUNE_ESTIMATE_SEC=45.0`.
5. `size_estimator.py`: `KF_CLAMP_MIN/MAX(1.0/10.0)`, `DEFAULT_UNKNOWN_KF_SEC=5.0`, `FPS_KF_CORRECTION_EXPONENT=0.5`, `FPS_KF_FACTOR_MIN/MAX(0.5/1.5)`, `STATIC_SCREEN_RATIO_THRESHOLD=0.35`, `STATIC_SCREEN_RATIO_FLOOR=0.15`(주석에 명시적 미실측 추정치).

### B. `analysis` 도메인 미확인 Why
1. 파일/지문/볼륨/장치: `FINGERPRINT_CHUNK_BYTES=64KiB`, `FINGERPRINT_DIGEST_BYTES=16`, `VIDEO_EXTENSIONS` 19종 기준, `_VOLUME_ID_CACHE_TTL_SECONDS=60.0`, `_VOLUME_ROOT_CACHE_MAX_ENTRIES=4096`, `_NETWORK_LANE_DIVISOR=2`.
2. 프로빙/캐시/이력: `MIN_VIDEO_BITRATE_SHARE=0.85`, `KEYFRAME_PROBE_WINDOWS_SEC=(2.5, 5.5, 10.0)`, `SHORT_SMALL_FOOTAGE_DURATION_SEC=1.0`, `-read_intervals %+10.5`, `FFPROBE_TIMEOUT_SEC=30.0`, `PROBE_RESPONSE_ZLIB_LEVEL=6`, `MAX_FAILURE_LOG_LINES=20`, `REBUILD_DISK_MARGIN=2.0`, `LOOKUP_CHUNK_SIZE=500`, `HISTORY_LIMIT=10`, `run_cleanup` 잠금 대기 `0.2s`.
3. `system_probe.py`: CPU 코덱 계수(`0.12`/`0.24`/`0.08`), clamp `[0.4, 5.0]`, GPU 세대 배속(`6.0`/`4.5`/`4.0`/`3.0`, Arc `4.0`), 코덱 배율(`1.0`/`1.25`/`0.85`).
4. 화질 분석/여백/HDR: 검은 화면(`Y<26`, `98%`) 및 초기 검은 띠 임계(`24.0`/`8.0`/`6.0`), 완만한 어두운 경계(`0.06`/`6줄`/`20.0`/`1.5`/`4.0`/`3.0`), 자막 섬(`5%`/`2줄`/`3배`), 잔여 여백(`3줄`/`32.0`/`2.0`), `ACTIVE_AREA_NO_BARS_RATIO=0.90`, `EDGE_SNAP_RATIO=0.02`/`8px`, `margins_vary` 추가폭 `5%`, `FLAT_ROUNDTRIP_SSIM_DB=40.0`, 조기 확정 오프셋(`+0.002/-0.001`, `+-1.5`), 라운드 순서 `(4,)->(2,6)->(0,8)->(1,3,5,7)`, `VIDEO_ANALYSIS_WORKERS=4` 및 내부 분배(`4/2/1`), HDR `npl=100`/`desat=0`, 자동 여백 감지의 `manual_target` 미제외 명시 근거.
5. 전후 비교/편집: `PAIR_BUFFER_FRAMES` `12->24` 상향 근거, 동기화 후속 상수(`SYNC_HARD_SEEK_MIN/MAX`, `COOLDOWN 1.0s`, `NUDGE 4%`, 고배속 하한 `35%`, 비용 평활 `0.3`), 시크 디바운스 `120ms`, 휠 계수 `0.0015`, 배율 단계 `1.25x`, 수동 크롭 최소 `32px`, 되돌리기 `20`단계, 위치 기억 제외 구간(`0.5s`/`1.0s`).

### C. `encoding` 도메인 미확인 Why (1~4.2절 초반 범위)
1. 타임아웃/버전: `FFMPEG_PROBE_TIMEOUT_SEC=10.0`, `ENCODER_TRIAL_TIMEOUT_SEC=20.0`, `DATE_BUILD_MIN_YEAR_MONTH=(2023, 2)`(주석 "5.1 공개 시점"과 실제 5.1 릴리스 2022-07 불일치 확인 필요), `PROCESS_WAIT_TIMEOUT_SEC=10.0`, `STDERR_TAIL_LINES=40`.
2. 스트림/디코딩: `MP4_AUDIO_CODECS`와 MKV `WMA_AUDIO_CODECS` 선정 기준, `-threads 0 -thread_type frame`의 탈샤나 이후 비교 근거, `BUFSIZE_MULTIPLIER=2`.
3. 게이트/배치/정리: `DURATION_TOLERANCE_MIN_SEC=0.5`, `DURATION_TOLERANCE_RATIO=0.005`, `TRANSFORM_SIZE_SURGE_RATIO=1.30`(주석의 "제안 2.3절" 문서 저장소 부재), `MAX_NUMBERED_CANDIDATES=999`, `RECENT_WRITE_SEC=600`, `DISK_SPACE_RATIO=1.1`, `CONCURRENT_JOBS_MAX=4`.
4. 품질 제어: `SAMPLE_SHORT_VIDEO_THRESHOLD_SEC=20.0`, `SAMPLE_RANGE_START/END(0.10/0.90)`, `TUNABLE_SEGMENT_COUNT=3`, `TUNE_MAX_PROBES=4`, `PRECISE_TUNE_BOUNDARY_MARGIN=0.15`, `SAMPLE_SAVING_DISCARD_FACTOR=1.05`, `SAMPLE_TARGET_TOLERANCE=1.15`, `early_stop_margin` 범위 `1.0~2.0`, 현재 화면 ETA 추정 상수(`encode_progress_estimate.py`의 `45.0s`/`240`/`0.03`/`20.0s`/`0.5`/`10.0s`/`3.0s`).

---

## 6. 미완료 범위 요약 (별도 재개 지시 대기)

아래 3개 묶음은 미완료이며, 별도 지시 전까지 재개하지 않고 대기합니다:
1. **`encoding` 도메인 말미(4.2절 후반~끝)**: 절전/완료 후 동작, 재인코딩 태그/MP4 `Xtra`/이력, 진행률/추적/요약/완료 시각 예측.
2. **`evaluation` 도메인 전체 (`docs/policy/evaluation.md`)**: `src/core/evaluation/` 7개 + `src/core/` 직속(`smart_action.py`, `resolution_tiers.py`, `models.py`, `codec_groups.py`).
3. **`app-data-and-ux` 도메인 전체 (`docs/policy/app-data-and-ux.md`)**: `src/core/settings/` 6개, `src/core/diagnostics/` 14개, `src/core/config.py` 등 직속 8개, `src/service/` 저장소/정리/백업, `src/gui/` 전역 UX 보호 동작.

# `docs/policy/` 1판 교차 검토 보고서

2026-12-15, `docs/policy/` 1판 전체 7개 파일(`README.md`, `evaluation.md`, `analysis.md`, `encoding.md`, `app-data-and-ux.md`, `calibration.md`, `reason-review.md`)을 `docs/plans/policy-and-lifecycle/PLAN.md` 0절/4.1절, 대응 소스 코드, `refs/` 조사 문서 및 `docs/plans/done/` 원문과 교차 대조했다. `docs/policy/*.md`는 수정하지 않았다(검토 전용).

## 1. 확정된 수정 필요 지적

### 필수 수정 (높음 / 중간)

| 번호 | 심각도 | 위치 | 문제 | 수정 방향 | 근거 |
|---|---|---|---|---|---|
| 1 | 높음 | `docs/policy/reason-review.md:7,11,29,44,59` | 영구 정책 폴더(`docs/policy/`) 문서에 삭제 예정인 임시 계획 경로 `docs/plans/policy-and-lifecycle/refs/...`(`p5-candidates.md`, `survey-*.md`, `review-*.md`) 5줄이 남아 있다. `3-3`에서 계획 폴더 삭제 시 유령 경로가 되어 `test_metadata_sync.py`(`3-2a`) 검사에 걸린다 | 임시 `refs/` 경로 나열 5줄을 제거하고, 각 절은 대응 도메인 정책 문서(`evaluation.md`, `analysis.md`, `encoding.md`, `app-data-and-ux.md`)의 해당 절만 가리키게 정리한다 | `docs/plans/policy-and-lifecycle/PLAN.md:55-57,275,279` |
| 2 | 높음 | `docs/policy/reason-review.md:7,11,74` | 에이전트 작업 보고서 원문 문체(존댓말 "남기면 됩니다", "기준입니다", "기준으로 합니다")와 실행 면책 문구("문서와 소스만 직접 읽었으며 파일 수정, 실제 데이터 접근, 위임은 없었습니다.")가 상시 문서 본문에 그대로 남아 있다 | 상시 정책 문서 문체(서술형)로 다듬고, 7행의 작업 지시문과 74행의 조사 수행 면책 문장을 제거한다 | `docs/policy/README.md:10`, `docs/plans/policy-and-lifecycle/PLAN.md:48-54` |
| 3 | 중간 | `docs/policy/reason-review.md:34,64,70` | 코드 위치 표기 3곳이 실제 경로와 어긋나거나 상위 디렉터리를 오인하게 적혀 있다: (1) 34행 `src/core/analysis/`의 `probe_parser.py`(실제는 `src/core/probe_parser.py`), (2) 64행 `src/core/settings/app_state.py, analyzed_dirs.py`(실제는 `src/service/analyzed_dirs.py`), (3) 70행 `src/gui/constants.py, table_actions.py`(실제는 `src/gui/table/table_actions.py`) | 34행은 `src/core/probe_parser.py`를 `src/core/analysis/` 밖으로 분리하고, 64행은 `src/service/analyzed_dirs.py`, 70행은 `src/gui/table/table_actions.py`로 실제 소속 경로를 명시한다 | `src/core/probe_parser.py:1`, `src/service/analyzed_dirs.py:1`, `src/gui/table/table_actions.py:1` |
| 4 | 중간 | `docs/policy/reason-review.md:55,70`, `docs/policy/app-data-and-ux.md:112` | `이어 하기 재확인 1초`(`src/gui/controllers/encode_coordinator.py`)가 `reason-review.md` 3절(55행 `인코딩 GUI 주기/표시 상수`: `분석 중 재개 재확인 1000ms`)과 4절(70행 `표/재개/종료`: `이어 하기 재확인 1초`)에 중복 등재되어 있다. 반면 `app-data-and-ux.md:112` 요약 열에서는 이미 빠졌으나 항목명 `표/재개/종료`에 `재개`가 남아 있다 | `reason-review.md:70`에서 `encode_coordinator.py`와 `이어 하기 재확인 1초`를 제거해 3절(55행)로 단일화하고, `reason-review.md:70`과 `app-data-and-ux.md:112`의 항목명을 `표/종료`로 맞춘다 | `docs/policy/encoding.md:136`, `docs/policy/app-data-and-ux.md:112`, `docs/policy/reason-review.md:55,70` |

### 경미 / 참고 사항

| 번호 | 심각도 | 위치 | 문제 | 수정 방향 | 근거 |
|---|---|---|---|---|---|
| 5 | 낮음 | `docs/policy/README.md:27-35` | `reason-review.md`가 `## 도메인 구성` 표(29~35행) 밖 본문(27행)에만 링크되어 있다. `3-2a`에서 `test_metadata_sync.py`가 표 행만 파싱해 `docs/policy/*.md`와 양방향 일치 검사를 하면 누락 오탐이 날 수 있다 | `reason-review.md`를 색인 표에 보조 목록 행으로 추가하거나, `3-2a` 검사 구현 시 `README.md` 내 모든 상대 `.md` 링크를 인정하도록 맞춘다 | `docs/plans/policy-and-lifecycle/PLAN.md:275,338` |
| 6 | 낮음 | `docs/policy/analysis.md:116` | 기본 건너뜀 사유 4종 중 하나를 `출력 해상도 직접 지정`으로 적었으나, 실제 코드는 `ev.manual_target` 비공백 전체(출력 해상도 규격 외 `encode`, `exclude`, `keep`, `bitrate_fit` 포함)를 `SkipKind.MANUAL_TARGET`으로 건너뛴다 | `출력 해상도 직접 지정`을 `영상별 직접 지정`으로 표기해 코드 조건(`if ev.manual_target`)과 정확히 맞춘다 | `src/gui/frame_analysis_skip.py:82-83`, `src/core/resolution_tiers.py:97-108` |
| 7 | 낮음 | `docs/policy/encoding.md:50` | 정밀 결정 제한 시간에서 캐시 키 생성/조회 시간 차감은 적었으나, 앞선 검은 화면 스캔과 뒤의 축소 비교가 이 제한 시간 밖이라는 경계(`refs/coverage-manifest.md:36`)는 생략되어 있다 | 필요 시 50행에 `앞선 검은 화면 스캔과 뒤의 축소 비교는 예산 밖` 1구를 보충한다(선택) | `docs/plans/policy-and-lifecycle/refs/coverage-manifest.md:36` |
| 8 | 참고 | `docs/policy/evaluation.md:245`, `docs/policy/reason-review.md:19` | `reason-review.md:19`에는 `품질 하한 16`이 함께 적혀 있으나 `evaluation.md:245` 요약 열에는 `올림 폭 6, 고정 보호값 4, ...`만 적혀 있다(`calibration.md:12`에는 `16.0 미실측` 명시) | `evaluation.md:245` 요약 열에 `품질 하한 16`을 보충하면 두 문서 요약이 완전히 일치한다 | `src/core/quality_target.py:17`, `docs/policy/calibration.md:12` |
| 9 | 참고 | `docs/policy/analysis.md`, `docs/policy/app-data-and-ux.md` | 두 파일이 30KB(30,720B) 예산의 95.1%(여유 1,512B), 94.1%(여유 1,809B)에 도달해 있다. 후속 기능 정책을 1~2절만 더해도 30KB를 넘길 수 있다 | 1판은 예산 이내이므로 유지하되, 다음 정책 추가 시 `analysis.md`(프로빙/캐시 vs 화질 분석/비교)와 `app-data-and-ux.md`(데이터/진단 vs 표/전역 UX)의 1단계 수평 분할을 선제 검토한다 | `docs/plans/policy-and-lifecycle/PLAN.md:174` |

## 2. 교차 정합성 및 예산/형식 점검표

### 파일별 예산 및 형식 점검 (30KB = 30,720B 기준)

| 파일 | 크기(B) | 예산 대비 | 여유(B) | LF | 비ASCII(한글 외) | 최소 공백 표 | 임시 번호/경로 | 유령 코드 경로 |
|---|---|---|---|---|---|---|---|---|
| `README.md` | 3,446 | 11.2% | 27,274 | 정상 | 0건 | 정상 | 0건 | 0건 |
| `evaluation.md` | 27,847 | 90.6% | 2,873 | 정상 | 0건 | 정상 | 0건 | 0건 |
| `analysis.md` | 29,208 | 95.1% | 1,512 | 정상 | 0건 | 정상 | 0건 | 0건 |
| `encoding.md` | 27,870 | 90.7% | 2,850 | 정상 | 0건 | 정상 | 0건 | 0건 |
| `app-data-and-ux.md` | 28,911 | 94.1% | 1,809 | 정상 | 0건 | 정상 | 0건 | 0건 |
| `calibration.md` | 27,926 | 90.9% | 2,794 | 정상 | 0건 | 정상 | 0건 | 0건 |
| `reason-review.md` | 25,568 | 83.2% | 5,152 | 정상 | 0건 | 정상 | 5줄(`refs/` 경로) | 3건(약식 경로 오기) |

### 도메인 간 교차 정합성 점검

| 점검 축 | 결과 | 세부 확인 내용 |
|---|---|---|
| 표준 뼈대(`PLAN.md` 4.1절) | 통과 | 4개 도메인 문서가 `현행 규칙 / 설계 근거와 기각 대안 / 기준 코드` 3요소를 일관 유지하고, `calibration.md`가 3개 섹션 스키마(상수 근거 표, 정책 채택/판정 규칙, 기각 대안 표)를 정확히 따름 |
| 상시 문서 5축 경계 | 통과 | 함수 시그니처 나열, 위젯 배치 상세, 변동 파일/줄 수 없음. 예외 규칙 작성법은 `USER_GUIDE.md`, 최상위 불변식은 `AGENTS.md`, 실측 수치는 `calibration.md`로 분리 |
| 과거 Why 추정 금지 | 통과 | 실측/문서/주석으로 확인된 근거만 기재하고, 미확인 항목은 `선정 이유 미확인 항목`과 `reason-review.md`로 분리 |
| `reason-review.md` 1:1 양방향 일치 | 항목명 일치 / 내용 1건 중복 | 4개 도메인 항목 수(11 / 8 / 8 / 10, 합 37건)와 항목명 순서 100% 일치. 단 `이어 하기 재확인 1초` 중복(지적 4번) 수정 필요 |
| 도메인 간 중복 및 모순 | 통과 | 판정(`evaluation.md`), 분석/비교(`analysis.md`), 인코딩(`encoding.md`), 데이터/전역 UX(`app-data-and-ux.md`), 실측(`calibration.md`) 간 상호 링크로 중복을 줄이고 수치 모순 없음 |

## 3. 기각 / 정상 확인 항목 요약

- **`evaluation.md` 사실 대조 정상**: `B_opt` 식(`quality_metrics.py:59-83,147-174`), 화질 등급 및 과화질 여유 `+0.15`/`+0.10`(`quality_metrics.py:117-144`, `quality_target.py:29-31`), 정책 체인 0~11번 순서(`classification_policy.py:390-402`), 저화질 보호 품질값 연속식과 상한 `min(Q+6, max(Q, 40))`(`quality_target.py:327-354`), 결과 검사 목적 표(`smart_action.py:255-290`), 예상 용량/키프레임 증가율/상한 순서(`size_estimator.py:50-151`, `evaluator.py:177-208`), 해상도 규격 8종/3기준/95% 가드/연속 배율/최대 비트레이트(`resolution_tiers.py:9-270`, `downscale_resolver.py:45-326`), 예외 규칙 AST 허용 목록/자원 상한(`exception_rules.py:20-250`) 모두 코드와 일치한다.
- **`analysis.md` 사실 대조 및 기존 6건 반영 정상**:
  1. `probe_version_rules.py:22-37`: 버전 5(모든 확장자, `.mkv`/`.webm` 포함) 일반 승격, 버전 3~4 `.mkv`/`.webm`만 재파싱/재프로빙 반영 일치.
  2. `prober.py:66-86,199-267`: `extract_keyframe_interval`의 `<= 1.0초` `ffprobe` 생략과 `extract_video_probe`의 `-show_packets -read_intervals %+10.5` 통합 호출 후 패킷 계산 생략 구분 일치, `FFPROBE_STREAM_FORMAT_ENTRY_SPEC`의 `field_order` 미포함 명시 일치.
  3. `sample_points.py:25-68`: 20초 이상 겹침 회피(20초 8지점, 22.5초 이상 9지점) 및 20초 미만 여백 스캔 9지점 독립 배치 / 왕복 측정 1구간 구분 일치.
  4. `frame_analysis.py:85-150`, `frame_scan.py:71-116`, `frame_margins.py:24-38`: `crop_scan_failed` 대 `unmeasurable` 분리, 3모드 버전(557/558/559, 보간 간격 10, 감지 전용 337), 여백/과충격 상수 모두 일치.
  5. `storage_probe.py:18-327`: 접근 권한 `0`, IOCTL 2종 화이트리스트, `HDD_LANE_LIMIT = None`, 네트워크 제수 `2` 일치.
  6. `refs/survey-gui-compare-preview.md`: 긴 변 `>= 1280px` BT.709 추론, 상단 바 배율 입력 `10~800%` 대 캔버스 `5~800%`, OpenGL 2.0 셰이더 8비트 짝수 `YUV420P`/`NV12`, 확대 필터 `>= 1.0`, 여백 표시 모드, 동기화/되감기/고배속 감속/소유자/수명/키 우선순위 모두 정확히 반영됨.
- **`encoding.md` 사실 대조 및 `REVIEW_6B.md` 대조 정상**: `encoder_specs.py` 활성 6종/보류 2종/컨테이너/10비트/자동 레벨 상한, `ffmpeg_capability.py` 최소 `5.1`/날짜형 `2023-02`/10초, `quality_tuning.py` 및 `encode_quality_tuner.py:199-200`의 `job.quality`(계획값) 기준 상한 계산, `encode_gate.py:34-143`의 무결성 -> 처리 표식 -> 크기 순서와 정수 1.30배 급증 비교, `refs/coverage-manifest.md:25-43`(`REVIEW_6B.md` 266~566행)의 목적/처리 구분, 옛 출력 폴더 제외, CPU 1회 폴백, `sample_tuner_cache` 경계 모두 일치한다.
- **`app-data-and-ux.md` 사실 대조 정상**: `analysis_connection.py:20-152`의 `OperationalError` 전파 vs `DatabaseError` `.corrupt-<나노초>` 보존, `frame_store_connections.py:106`의 `run_cleanup` 0.2초 타임아웃, `data_cleanup_service.py:30-120`의 4범주/6프리셋/보호 범위, `refs/review-data-preservation.md`와 `refs/review-reset-and-persistence.md`의 확정 결함 경계(분석 중 전체 초기화 불일치, 지정 DB 쓰기 실패 `None` 흡수, 미리 보기 실패 0건 표시, 기록 밖 `.part` 범위, 손상 `config.json` 후속 덮어쓰기)가 과장이나 누락 없이 정확히 기술됨.
- **`calibration.md` 사실 대조 정상**: `scripts/policy_bdrate.py:17-220`의 `MIN_POINTS=4`, `MIN_OVERLAP_RATIO=0.5`, `TRAPEZOIDS=400`, `decide` 1~8번 판정 순서와 사유 코드, `scripts/policy_alloc.py` 표본 배정(조정 11/검증 6/CPU 5+3), `scripts/measure_policy.py`와 `scripts/policy_metrics.py`의 격자 `(18, 22, 26, 30)` + `(34, 38)`, 6종 지표, `VMAF_THREADS=4`, `docs/plans/done/direct-encoding/MEASUREMENTS.md` 핵심 실측 수치 58건 전수 대조 일치(`50,875`는 원문 `50875`의 천 단위 쉼표 표기).

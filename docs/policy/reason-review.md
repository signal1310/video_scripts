# 선정 이유 확인 목록

현행 정책과 수치 중 선정 이유를 확인하지 못한 항목을 추후 검토한다. 확인된 근거와 미확인 부분을 구분하며 현행 값은 각 도메인 정책에도 기록한다.

---

현행 동작과 수치는 각 도메인 정책에 함께 기록하고, 이 문서는 선정 이유를 확인하지 못한 항목의 사유 열만 모아 추후 검토한다. 미확인은 대조한 원천 자료에서 선정 이유를 확인하지 못했다는 뜻이다.

## 1. 판정/용량/해상도

코드 위치의 `evaluation/`은 `src/core/evaluation/`, 그 밖의 짧은 이름은 `src/core/` 기준이며 GUI 경로는 전체 경로로 적는다. 정책 본문은 [판정 정책](evaluation.md)에 둔다.

| 항목과 코드 | 현행 값/동작 | 확인된 근거 | 별도 검토에 남길 이유 |
|---|---|---|---|
| 기준 비트레이트와 FPS (`config.py`, `evaluation/quality_metrics.py`) | H.264 720p 30fps 기준 1500kbps, 면적 지수 0.82, FPS 지수 0.60, 하한 100kbps. FPS 불감대 2, 낮은 FPS의 계수는 1.0 미만으로 내리지 않음 | 픽셀/프레임 중복성 때문에 비선형으로 계산. 불감대는 29.97/30 차이, 하한은 초저해상도의 비현실적 추정 방지 | 각 수치의 선정 근거와 낮은 FPS에서 계수를 1.0으로 유지하는 이유 |
| 화질 등급과 키프레임 (`config.py`, `evaluation/quality_metrics.py`) | 저화질 0.8, 과화질 1.2, 키프레임 상한 2.2초 | 원본 저화질을 먼저 보호. 키프레임 초과 시 1초 교정을 절약 선별보다 우선한다는 사용자 결정 있음 | 등급 경계 두 값과 허용 상한을 2.2초로 정한 이유 |
| 코덱 가중치와 호환 (`codec_groups.py`, `config.py`, `evaluation/classification_policy.py`) | 가중치 0.65/0.80/1.30, 정적 가중치 1.60/2.50, 인트라 경계 2.0. 구형 호환 목록 12종 | 전환 경계 **1.25**는 기본 H.264/HEVC 가중치 `1.00/0.80`에 해당하며 적정 H.264도 후보에 포함하려는 값 | 기초 가중치 자체, 인트라 경계, 호환 목록의 포함/제외 기준. 특히 `vp8` 포함과 `mpeg4`/`mpeg2video` 제외 |
| 절약 선별과 보호 프리셋 (`config.py`, `evaluation/classification_policy.py`) | 최소 5MB, 분당 3MB, 대용량 예외 50MB. `encode` 기준에는 대용량 예외 미적용. 구형 블록 노이즈 경계 1.30/0.90, 정적 화면 경계 0.35 | 누적 소형 영상 방식에서 총절약량/분당 효율 방식으로 전환한 이력 있음 | 세 절약값, `encode`에서만 예외를 적용하지 않는 이유, 보호 프리셋의 세 임계값 |
| 보호 품질과 과화질 여유 (`quality_target.py`, `evaluation/quality_metrics.py`) | 품질 하한 16, 보호 오프셋 4, 최대 차이 6. 동급 이상 코덱 여유 +0.15, 10비트 SDR +0.10 | +0.15는 세대 손실 방어, +0.10은 8비트 출력 때 밴딩 방어용 정책 기본값. 기본 품질 22와 보호 상한 40은 실측 근거가 있고, 설정 상한 36은 인접 값 측정으로 정함 | 16/4/6과 두 여유 폭의 정확한 선정 이유. 특히 HEVC/AV1 10비트 유지 도입 뒤에도 +0.10을 그대로 적용하는 이유 |
| 키프레임/정적 화면 용량 보정 (`evaluation/size_estimator.py`) | 간격 1\~10초, 미측정 시 5초. FPS 지수 0.5, 계수 0.5\~1.5, 정적 화면 경계/하한 0.35/0.15 | 복사되는 비영상 스트림을 분리하고 영상에만 보정. FPS/정적 화면 보정은 코드에 미실측 추정치로 명시. 별개인 1초화 증가율 기본값 0.06은 실측과 비교 후 유지한 기록이 있음 | 간격 범위와 대체값, 추정 지수/경계/하한의 정확한 선정 이유 |
| 표시용 시간 (`config.py`, `evaluation/evaluator.py`, `evaluation/quality_metrics.py`) | 인코딩 배속 기본 1.0, 하한 0.01. 저화질 프리셋 배수 0.85, 디코딩 부하 계수 1.15/1.10/1.05 | 미실측 부하 계수가 절약 선별에 영향을 주지 않도록 표시 시간에만 반영 | 각 값의 산정 기준 |
| 해상도 규격과 최대 비트레이트 (`resolution_tiers.py`, `quality_target.py`) | 360/480/540/720/900/1080/1440/2160p에 각각 900/1500/1800/2800/4000/5400/8600/16600kbps. 여유 1.5배, 100kbps 단위 올림. 여유 경고 비율도 1.5 | 규격표는 기본 HEVC 60fps 최적값에서 산출. 일반화 식과 규격 상한 중 작은 값을 쓰는 것은 상한이 사실상 사라져 용량이 급증하는 것을 막기 위함 | 8개 규격의 구성, 특히 540p/900p 포함 기준, 1.5배/100kbps 단위/경고 비율의 선정 근거. **표의 여덟 값을 각각 출처 불명으로 남길 필요는 없음** |
| 축소 정렬/가드/판정 순서 (`resolution_tiers.py`, `evaluation/downscale_resolver.py`, `evaluation/classification_policy.py`) | 출력 4px 정렬, 미세 축소 가드 95%. 짧은 변/면적 기준에서도 `NEAR_SAME_SIZE` 사유는 16:9 박스 초과로 판별. 자동 축소가 절약 미달이면 원본 해상도로 재판정하지 않으며 구형 호환보다 축소 분기가 먼저임 | 짧은 변 기본값은 초광각 과축소 방지. 정렬 손실만으로 생기는 축소 오탐 차단도 근거 있음. 95% 유지 결정과 표본에서 차단 0건까지 확인 | 크롭의 2px와 달리 출력은 4px인 이유, 95%의 최초 선정 이유, 박스 기준 사유 표시/비폴백/구형 호환과의 우선순위 |
| 예외식 (`evaluation/exception_rules.py`) | AST 깊이 32, 거듭제곱 밑 10000000/지수 20, 시퀀스 반복 1000. `~` 허용, 비트 이항 연산 차단, 사전 인덱싱 허용, 일부 평가 오류 시 `False` | 허용 목록 직접 해석은 임의 코드 실행 차단, 자원 상한은 과도한 계산 방지 | 상한의 정확한 값, 연산자/인덱싱 허용 범위, 일부 오류를 조용히 불일치로 처리하는 이유 |
| 판별 기준/예외 편집/표 표시 (`src/gui/dialogs/exception_rules_support.py`, `src/gui/settings/criteria_tuner_panel.py`, `base_bitrate_unit.py`, `src/gui/table/reanalysis_blur_delegate.py`, `src/gui/constants.py`) | 예외 규칙 되돌리기 상한 40건(`RULE_HISTORY_LIMIT`), 판별 기준 튜너 드래그 디바운스 120ms(`_TUNER_DEBOUNCE_MS`), 기준 목표 비트레이트 스핀 단계 50kbps(`TARGET_KBPS_STEP`), 재분석 필요 파생 열 블러 배율 0.32/불투명도 0.75, 절약 부호 강조 경계 0.05MB(`SAVED_COLOR_THRESHOLD_MB`) | 실시간 편집 되돌리기, 드래그 변경 묶음, 코덱 단위 환산 표시, 재분석 필요 구분 동작은 확인 | 각 상한, 디바운스, 스핀 단계, 블러 강도, 강조 경계의 정확한 수치 선정 이유 |

## 2. 분석/화질 측정/미리 보기

정책 본문은 [분석 정책](analysis.md)에 둔다.

| 항목과 코드 | 현행 값/동작 | 확인된 근거 | 별도 검토에 남길 이유 |
|---|---|---|---|
| 탐색/분석 지문/장치 (`src/core/analysis/`의 `file_manager.py`, `file_fingerprint.py`, `volume_identity.py`, `storage_probe.py`) | 확장자 19종. 파일 크기와 앞뒤 각 64KiB로 16바이트 BLAKE2b 지문 생성, 128KiB 이하는 전체 사용. 볼륨 캐시 60초/4096개, 네트워크 동시성 제수 2 | 단일 순회는 네트워크 비용 절감, 지문과 볼륨 ID는 이동/개명 재사용. HDD 상한을 두지 않은 것은 처리량 실측 결과 | 확장자 구성, 지문 구간/길이, 캐시 한도, 네트워크에 적용한 제수 |
| 프로빙/캐시/시간 이력 (`src/core/probe_parser.py`, `src/core/analysis/prober.py`, `src/service/analysis_probe_repository.py`, `analysis_store_schema.py`, `analysis_timing.py`) | 영상 비트레이트 최소 몫 0.85. 키프레임 창 2.5/5.5/10초, 짧은 영상 기준 1초, 읽기 10.5초, 제한 30초. 응답 zlib 6, 실패 로그 20줄, 조회 500건, 소요 시간 최근 10회 | 단일 프로브 통합, 빠른 분석 시 기존 정밀 키프레임 보존, 미분석 하위 폴더 자동 실행 방지 근거 있음 | 비율/창/시간 제한/압축 수준/로그 및 조회량/평균 구간의 선정 이유 |
| 장치 배속 추천 (`src/core/analysis/system_probe.py`) | CPU 계수 0.12/0.24/0.08, 범위 0.4~5.0. GPU 세대별 6/4.5/4/3, Arc 4. 코덱 배율 1/1.25/0.85 | CPU/GPU와 코덱을 나눠 추천한다는 동작 확인 | 각 계수와 범위를 도출한 표본 또는 선정 기록 |
| 검은 화면/여백 (`src/core/analysis/`의 `frame_scan.py`, `frame_margins.py`, `frame_crop_region.py`) | 검은 화면 `Y<26` 98%, 검은 띠 평균/편차/계단 24/8/6. 완만한 경계 0.06/6줄/20/1.5/4/3, 자막 섬 5%/2줄/3배, 잔여 여백 3줄/32/2. 활성 화면 90%, 경계 합의 허용폭 2%/8px, 구간 차이 추가폭 5% | 열린 매트 등 경계가 불확실하면 자동 크롭을 보류하고, 구간별 차이는 안내에만 쓰는 근거가 있음 | 각 검출/합의 문턱의 정확한 선정 이유 |
| 왕복 화질 측정/HDR (`src/core/analysis/`의 `frame_analysis.py`, `frame_metric_stages.py`, `hdr_tone_map.py`, `src/service/frame_analysis/`, `src/gui/frame_analysis_skip.py`) | 평탄 제외 40dB, 조기 확정 여유 +0.002/-0.001 및 +-1.5. 지점 순서 `(4) -> (2,6) -> (0,8) -> (1,3,5,7)`. 외부 워커 4, 내부 분배 4/2/1. HDR `npl=100`, `desat=0`. 자동 여백 감지에서는 `manual_target` 미제외 | 단계별 왕복 측정과 HDR 변환 미지원 시 측정 차단은 결정/실측 기록이 있음. 자동 여백 감지의 직접 지정 포함은 직접 지정 판정을 덮어쓰지 않는다는 코드 주석 확인 | 정확한 문턱/지점 순서/동시성 배분/HDR 인자, 자동 여백 감지에서 수동 지정 영상을 계속 포함할지 여부 |
| 전후 비교/편집/재생 (`src/gui/compare/frame_compare_playback_rules.py`, `src/gui/compare/`, `src/gui/preview/`) | 짝 버퍼 12->24장, 강제 시크 0.5~2초/대기 1초, 속도 보정 +-4%, 고배속 하한 35%, 비용 평활 0.3. 시크 지연 120ms, 휠 계수 0.0015, 배율 단계 1.25배. 수동 크롭 최소 32px/되돌리기 20단계, 위치 기억 제외 시작 0.5초/종료 1초. FPS는 분석값->재생기 메타데이터->30 | 두 영상의 동기화와 프레임 정렬 목적, FPS 조회 순서는 확인됨 | 버퍼를 24장으로 늘린 근거, 동기화/편집/위치 기억의 수치, 최종 대체값 30fps의 선정 이유 |
| 화질 분석 GUI 대상/진행 상수 (`src/gui/widgets/analyze_mode_popup.py`, `src/gui/frame_analysis_skip.py`, `src/gui/controllers/frame_analysis_controller.py`, `frame_analysis_progress.py`, `frame_progress_buffer.py`) | `frame_analysis_min_tier` 8단계(전체, 480p\~4K 이상, 360p 제외, 미상 시 기본 1080p), 인터레이스 판정 LRU 캐시 4096건, 결과/단계 묶음 갱신 300ms, 감지 전용 남은 시간 최소 대상 3개, 세부 단계 구간(스캔 0.0\~0.15, SSIM 0.15\~0.60, VMAF 0.60\~0.98, 감지 전용 0.0\~0.98, 상한 0.99) | 화질 분석 대상 선별, 묶음 갱신, 단조 진행 구간 배분 동작은 확인 | 360p를 제외하고 480p부터 8단계를 둔 기준, 캐시 상한, 갱신 주기, 최소 대상 수, 세부 단계 비율의 선정 이유 |
| 전후 비교/미리 보기 GUI 상수 (`src/gui/compare/`, `src/gui/preview/`) | 비교 동기화 점검 200ms/미세 보정 오차 2프레임/고배속 감속(2틱, 0.5초, 재감속 0.25초, 폭 0.25/0.5배)/갱신 상한 60fps, 추출 동일 시점 오차 0.001초, 색공간 미기재 긴 변 1280px, 배율 입력 하한 10%, 로딩 알약 250ms, 상단 바 핫존 44px/숨김 600ms, 위치 기억 LRU 500건, 손잡이/창 테두리 8px/편집 여백 20px, 정보 표시 250ms/FPS 1.0초, 토스트 2500ms/피드백 1200ms, 단축키 안내 호버 120ms/260ms | 재생 동기화, 셰이더 색공간 추론, 오버레이와 편집 상호작용 동작은 확인(갱신 여유 1.4배는 별도 실측 근거 있음) | 각 동기화 임계, 추출/표시 지연, 픽셀 폭, LRU 상한, 호버/토스트 시간의 정확한 선정 이유 |

## 3. 인코딩/진행/이력

정책 본문은 [인코딩 정책](encoding.md)에 둔다.

| 항목과 코드 | 현행 값/동작 | 확인된 근거 | 별도 검토에 남길 이유 |
|---|---|---|---|
| FFmpeg 능력 확인/종료 (`src/core/encode/ffmpeg_capability.py`, `encode_process.py`) | 최소 버전 5.1, 날짜 빌드 경계 2023-02, 능력 조회 10초, 인코더 시험 20초, 프로세스 종료 대기 10초, stderr 끝 40줄 | 720p 시험 인코딩으로 실제 인코더 가용성을 확인하는 변경 기록 있음 | 날짜 경계와 각 시간/줄 수. 버전 주석만으로 날짜 경계의 유래를 확정할 수 없음 |
| 스트림/디코딩 (`src/core/encode/encode_plan.py`, `src/core/resolution_tiers.py`) | MP4 오디오 복사 후보 `aac/mp3/ac3/eac3/alac/mp2`, MKV에서 `wmav1/wmav2/wmapro/wmavoice` 제외. `-threads 0 -thread_type frame`, 버퍼 배수 2 | 컨테이너별 스트림 매핑과 디코딩 경로는 완료 계획에 기록됨 | 두 목록의 구성 기준, 샤나 동치 재현 이후에도 같은 스레드 인자를 쓰는 비교 근거, 버퍼 배수 |
| 사후 검증/배치 (`src/core/encode/encode_gate.py`, `encode_paths.py`, `encode_leftovers.py`, `src/core/encode_concurrency.py`, `src/service/encode/`) | 길이 허용 오차 `max(0.5초, 0.5%)`, 변환 결과 급증 1.30배, 번호 후보 999, 최근 수정 보호 600초, 디스크 여유 1.1배, 동시 작업 상한 4 | 원본/결과 보존, 덮어쓰기 방지, 최근 파일을 다른 프로그램이 사용 중일 수 있어 보호하는 이유가 있음 | 허용 오차/급증 배율과 각 한도의 정확한 값. 1.30배 주석이 가리키는 제안 원문은 조사에서 찾지 못함 |
| 샘플/정밀 결정/조기 중단 (`src/core/sample_points.py`, `quality_target.py`, `evaluation/sample_tuner.py`, `src/service/encode/encode_precise_tune.py`, `encode_early_stop.py`) | 짧은 영상 20초, 표집 범위 10\~90%, 정밀 시험 3지점, `TUNE_MAX_PROBES=4`, 선택 경계 +-0.15. 폐기 계수 1.05, 목표 허용 1.15, 조기 중단 여유 설정 1.0\~2.0. 정밀 결정 예산 기본 120초/범위 10\~600초, 기본 예상 45초 | 이진 탐색, 원본/축소 비교, 시간 예산을 두는 방식은 결정 기록이 있음. 최대 시험 4회와 선행 시험을 포함한 실행 횟수는 구별됨 | 표집/횟수/여유/예산의 정확한 값 |
| 화면 ETA/추적 (`src/core/encode/encode_progress_estimate.py`, `src/core/diagnostics/encode_trace_log.py`, `src/service/encode/encode_trace.py`) | 최근 45초/240표본, 표시 경계 3%/20초, `MIN_BUSY=0.5`, 평활 10초, 캐시 적중 예상/오래된 표본 기준 각 3초, 추적 시계열 120구간 | 길이 x 출력 화소 x FPS로 작업량 가중. 로그 토큰은 다른 PC에서도 같은 파일을 식별하기 위함. 속도 창은 과거 10초였고 별도 예측 모델의 화면 연결은 보류됨 | 45초로 바꾼 이유와 나머지 창/용량/표시/평활 수치. 정밀 결정의 기본 예상 45초와 별도 항목 |
| 결과 지문/태그 (`src/core/encode/encode_fingerprint.py`, `src/core/encode_tag.py`, `src/service/encode/encode_output_history.py`) | MP4 계열은 `mdat` 크기와 양 끝 각 1MiB, 그 밖은 파일 크기와 양 끝 각 1MiB. 인코딩 태그 이름 최대 64자 | 재처리 방지는 세대 손실 방지 목적. 보이는 태그에 버전을 넣지 않는 것은 탐색기에서 같은 이름으로 묶기 위함. 64자는 확정 기록이 있음 | **1MiB와 64자 자체**의 선정 이유. 분석 지문의 64KiB/16바이트와 구분 |
| 전원/완료 후 동작 (`src/core/encode/power_state.py`, `src/service/encode/encode_batch_control.py`, `src/gui/controllers/encode_coordinator.py`, `src/gui/controllers/encode_run_tracker.py`) | 배치 중 절전 방지 기본 켬, 화면 끄기 허용. 완료 후 동작 카운트다운 30초. 개별 항목이 모두 실패해도 배치 자체가 오류/중지 없이 끝나면 실행 가능 | 기본값과 화면 끄기 허용은 과거 결정에 명시. 앱 종료도 카운트다운을 거치는 것과 정상 배치 종료 조건도 기록됨 | 화면 끄기를 허용한 배경, 30초의 선정 이유, 개별 항목 전부 실패를 배치 정상 종료와 함께 취급한 의도 |
| 인코딩 GUI 주기/표시 상수 (`src/gui/controllers/encode_controller.py`, `encode_coordinator.py`, `encode_resume_prompt.py`, `src/gui/settings/execution_sections.py`, `src/gui/encode/encode_progress_window.py`, `encode_impact_tree.py`, `bitrate_graph.py`, `encode_progress_card.py`) | 이벤트 큐 배출 100ms, 분석 중 재개 재확인 1000ms, 인코더 시험 폴링 200ms, 진행 창 갱신 1000ms, 변환 트리 기본 펼침 상위 2개, 순간 비트레이트 그래프 Y축 최소 1000kbps/여유 1.1배/올림 500kbps/호버 반경 3.0px, 진행 막대 1000단계, 탭 이름 20자, 카드 제목 28자 | 화면 스레드 큐 배출, 비동기 시험 재확인, 요약/그래프/카드 표시 동작은 확인 | 각 갱신/폴링 주기, 기본 펼침 개수, 그래프 축/히트 반경, 진행 막대 분해능, 제목 글자 수 상한의 선정 이유 |

## 4. 설정/저장/진단/UX

정책 본문은 [앱 데이터와 전역 UX 정책](app-data-and-ux.md)에 둔다.

| 항목과 코드 | 현행 값/동작 | 확인된 근거 | 별도 검토에 남길 이유 |
|---|---|---|---|
| 설정 승계 (`src/core/config.py`, `src/core/settings/state_codec.py`, `ui_state.py`) | `analysis.efficiency`, `keyframe_1s_overhead_rate`, `ui.scan_mode`, `name_conflict="settings_subdir"` 승계 경로 유지 | 과거 계획에는 실사용자 부재로 하위 호환을 고려하지 않는다는 기록도 있음 | 이 네 승계 경로를 남긴 개별 배경과 유지 기한 |
| JSON/SQLite 손상 (`src/core/settings/app_state.py`, `src/service/analyzed_dirs.py`, `src/service/analysis_connection.py`, `analysis_store_schema.py`) | 설정 읽기 실패 시 기본값, 분석 폴더 기록 실패 시 빈 목록. 이후 저장이 옛 JSON을 교체할 수 있음. 분석 DB는 열기/초기화 중 해당 오류에서 손상본을 옮기고, 사용 중 오류와 같은 DB의 직접 연결은 다른 경로를 탐 | 같은 DB의 작업 기록/지정을 보존하는 이유와 분석 스키마 이전 시 사용자 표를 유지하는 원칙은 명시됨 | JSON 종류별 보존 차이, 일시적 읽기 실패 뒤에도 저장을 허용하는 배경. 사용 중 오류를 개방 시 오류와 다르게 취급한 배경. 복구 구현의 소유권은 별개 |
| 명시적 정리/초기화 (`src/service/data_cleanup_service.py`, `src/gui/dialogs/data_cleanup_dialog.py`, `src/gui/settings/settings_dialog.py`, `src/gui/main_window.py`) | 설정 범주는 경고와 재확인. 완료 이력/해상도 지정/크기 조절 지정은 재확인. 여백 제외/사용자 지정 활성 화면/수동 VR 보호만 고르면 추가 확인 없음. 설정 창 전체 초기화에는 해상도/크기 조절 지정과 단축키가 포함되고 같은 실행 중 되돌리기 가능 | 선택 항목별 실제 확인 경계와 두 초기화 경로의 차이는 검토로 확인됨 | 지정 종류별 경고 수준, 전체 초기화 포함 범위, 정리 경로와 설정 창의 되돌리기 차이를 선택한 이유 |
| 기록 밖 `.part`/완료 이력 정리 (`src/service/data_cleanup_service.py`, `src/core/encode/encode_leftovers.py`, `src/service/encode/encode_output_history.py`) | 현재 작업 폴더의 명시적 정리는 하위 폴더의 기록 밖 `.part`도 후보로 삼음. 완료 이력 정리는 결과 지문과 완료 행을 지우며 파일 표식은 유지 | 과거 결정은 타 프로그램도 쓰는 `.part`의 **자동 삭제** 금지. 배치 실패 결과 보존 원칙도 명시됨. 과거에는 이력 비우기 메뉴를 만들지 않는다는 기록이 있음 | 명시적 정리에서 출처 확인 범위가 달라진 배경, 완료 이력 정리가 통합 허브에 들어온 경위. 지문 실패 뒤 완료 가능한 경로는 기존 불변식과의 차이로 기록하며 승인된 예외로 간주하지 않음 |
| 저장 한도/재시도 (`src/core/settings/ui_state.py`, `src/service/analysis_connection.py`, `analysis_store_schema.py`) | 최근 폴더 10, 접힌 그룹 라벨 500. SQLite 대기 5초, 쓰기 재시도 5회/0.05초, 행 정리 잠금 0.2초, 재구축 여유 2배 | 사용자 기록을 보존하며 재구축하는 목적은 확인됨 | 개별 보관량/시간/횟수/공간 배수 |
| 로그/진단 (`src/core/diagnostics/`, `src/core/command_history.py`) | 앱 로그 2MiB/백업 3, 개발 로그 2MiB/백업 2, 인코딩 추적 3MiB/백업 3. 네이티브 로그 1MiB, 동작 기록 256KiB/200건/꼬리 50줄, 보고서 10/진단 ZIP 5/꼬리 400줄, 명령 기록 2000건. 멈춤 감시 0.5초/하트비트 100ms | 사고 감지를 표식 정리보다 먼저 하는 이유는 미보고 로그 보호. 보존 추적 로그의 지문 토큰과 개발 로그의 전체 경로도 용도가 구분됨 | 각 용량/세대 수/건수/꼬리 길이/감시 주기의 선정 근거 |
| 되돌리기/저장/외부 점검 (`src/core/settings/undo_history.py`, `src/gui/controllers/session_persistence.py`, `external_resync.py`) | 되돌리기 50단계/800ms 병합, 세션 저장 500ms 모음, 외부 점검 최소 2초/드래그 후 150ms | 인코딩 종료 뒤 한 번 점검하는 이유와 임시 보기 중 평소 화면 상태를 보존하는 동작은 확인. **2초는 기록상 초기값** | 각 수치의 선정 이유. 특히 2초가 적절하다는 실측 근거는 확인되지 않음 |
| 표/종료 (`src/gui/table/video_table_view.py`, `src/gui/table/table_actions.py`, `src/gui/controllers/task_runner.py`, `src/gui/constants.py`) | 대량 재생 확인 기준 10, 선택 기록 20, 탐색기 창 최대 5, 분석 워커 종료 대기 3초/후속 대기 1초 | 탐색기 창 5개는 **추천값**으로 기록. 인코딩 워커에 분석 워커의 강제 종료 방식을 쓰지 않기로 한 결정은 확인 | 각 개수/시간의 정확한 선정 이유. 워커 종류별 종료 정책 자체는 재검토 목록에서 제외 |
| 설정/대화상자/위젯 주기 및 상한 (`src/gui/main_window.py`, `src/gui/constants.py`, `src/gui/settings/settings_nav.py`, `src/gui/dialogs/command_history_panel.py`, `export_panel.py`, `src/gui/widgets/filter_bar.py`, `path_autocomplete.py`, `bento_dashboard.py`, `custom_spinbox.py`) | 설정 사전 생성 1000ms, 사이드바 자동 레일 620px 미만/52px, 필터 입력 디바운스 250ms, 필터 바 검색 디바운스 150ms/최소 폭 220px->140px/안전 여유 6px, 경로 자동완성 250ms/200개, 명령 기록 표 갱신 200ms, 로그 버퍼 2000줄, CSV 미리 보기 100행/150ms, 대시보드 재계산 불투명도 0.55/제외 단축 없음 1.0초, 스핀박스 PageUp/Down 10배/자동 반복 시작 350ms/간격 60ms | 첫 열기 지연 완화, 좁은 창 레일 축소, 입력/렌더 부하 완화, 재계산 시각 피드백 동작은 확인 | 각 지연 시간, 픽셀 폭, 상한 건수, 불투명도와 반복 간격의 정확한 수치 선정 이유 |
| 표 표시/필터/복원 상수 (`src/gui/table/cell_background.py`, `column_sizing.py`, `video_table_view.py`, `table_top_restore.py`, `table_viewport_restore.py`, `filter_header_view.py`, `column_filter_popover.py`, `numeric_buckets.py`) | 행 강조 호버 글자색 혼합 0.06, 내용 폭 표본 400행, 파일명 폭 104\~360px, 행 높이 34px(초기)/32px(일반)/26px(좁게), 폭 캐시 50,000문자/8글꼴, 최소 열 폭 36px, 가로 스크롤 20px, 복원 대기 5000ms(맨 위 행/포커스)/1500ms(가로 스크롤), 헤더 최소 폰트 7.5pt(0.5pt 단위)/필터 버튼 최소 폭 38px/좁은 열 56px/리사이즈 그립 6px, 필터 팝오버 폭 280\~440px/체크리스트 최대 높이 230px(범주)/196px(수치), 수치 열 11종 도메인 버킷 경계(키프레임 주의 상한 `<= 4.5초` 시 5.0초/초과 시 2배 포함) | 표 폭 측정 비용 제한, 복원 정착 대기, 좁은 열 조작성 확보, 도메인 구간 필터 제공 동작은 확인 | 각 표본 수, 픽셀/폰트 크기, 캐시 상한, 복원 대기 시간, 11종 수치 버킷 경계값의 선정 이유 |

이 목록은 선정 이유가 확인되지 않은 항목을 기준으로 하며, 산식/사용자 결정/기각 대안이 남아 있는 근거는 보존했다. 조사에서 확인된 구현 결함(분석 중 초기화, 지정 DB 저장 실패, 정리 미리보기 실패, 배치 후 이력 쓰기 실패, 카운트다운 충돌 등)은 `docs/todo.md` 후속 과제로 분리했다.

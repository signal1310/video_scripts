# 정책 조사 파일별 열람 대장

**전수 열람 완료.** 2026-12-15, 최초 조사 `65e25eb`와 후속 조사 `ad7ebd8`에서 동일한 `git ls-files -- src docs/plans/done`의 경로를 한 번씩 기재했고, 보완 조사를 거쳐 전수 열람을 마쳤다. 부분과 미확인 표의 0개가 남았다.

| 대상 | 완료 | 부분 | 미확인 | 범위 밖 | 전체 |
|---|---|---|---|---|---|
| src | 392 | 0 | 0 | 34 | 426 |
| docs/plans/done | 8 | 0 | 0 | 0 | 8 |
| 합계 | 400 | 0 | 0 | 34 | 434 |

## 읽는 법과 근거

- 표 제목은 이번 판정이고 가운데 열은 [기존 감사](coverage-audit.md)의 판정이다. 감사의 확인됨 117개 중 85개만 완료로 승계했다. 첫 조사 당시 나머지 32개는 단순 조사 목록, 주제별 본문 또는 일부 동작만 확인되어 부분으로 남겼다.
- 첫 조사에서 core 직속 15개, core/encode 20개, GUI 진입점 1개와 완료 계획의 빠진 301행을 직접 읽었다. 후속 조사에서는 src/service 직속 11개와 src/service/encode 30개를 추가로 읽었다(직전 부분 23개, 미확인 18개). 직접 표기는 양 끝을 포함한 전체 행 구간이다. 기존 감사 열은 최초 판정을 유지한다.
- [진입점, core와 GUI 보완 조사](survey-gui-core-gap.md)에서 진입점 1개, core 15개, 도움말 9개, 메뉴 12개, 아이콘 1개를 직접 읽었다(직전 부분 18개, 미확인 20개).
- [전후 비교와 미리 보기 보완 조사](survey-gui-compare-preview.md)에서 `src/gui/compare` 13개와 `src/gui/preview` 22개를 직접 읽었다(직전 부분 7개, 미확인 28개).
- [GUI 직속과 컨트롤러 보완 조사](survey-gui-controllers.md)에서 `src/gui` 직속 11개와 `src/gui/controllers` 27개를 직접 읽었다(직전 부분 9개, 미확인 29개).
- [대화상자와 인코딩 UI 보완 조사](survey-gui-dialogs-encode.md)에서 `src/gui/dialogs` 11개와 `src/gui/encode` 21개를 직접 읽었다(직전 부분 11개, 미확인 21개).
- [설정과 위젯 보완 조사](survey-gui-settings-widgets.md)에서 `src/gui/settings` 27개와 `src/gui/widgets` 19개를 직접 읽었다(직전 부분 2개, 미확인 44개).
- [표 보완 조사](survey-gui-table.md)에서 `src/gui/table` 48개를 직접 읽었다(직전 부분 3개, 미확인 45개). 이로써 추적 대상 전수 열람을 완료했다.
- 기존 기록은 파일별 직접 열람 완료 명시, 전수 선언과 일치하는 명단/전체 집합, 처음부터 끝까지 이어지는 구간만 인정했다. 전체 집합은 초기화 파일을 제외한 직속 추적 파일과 대조했다. 당시 파일과 현재 파일의 내용 동일성이나 실행 결과까지 입증하지는 않는다.
- 미확인은 파일별 증거가 없는 경우다. 짧은 동명 참조, 미완료 목록, 일부 GUI 파일의 개수만으로 경로를 추정하지 않았다. 범위 밖은 계획 0절과 4.1절 및 기존 감사의 제외 목록에 따른다. 실행 동작이 있는 GUI나 디스크 캐시를 다루는 아이콘 모듈은 일괄 제외하지 않았다.
- 근거 기호 뒤 숫자는 해당 보고서 행이다. I는 [1차 조사](survey-initial.md), A는 [앱 데이터 조사](survey-app-data.md), E는 [판정 조사](survey-evaluation.md), R은 [잔여 조사](survey-remaining.md), U는 [미열람 후속 조사](survey-unread-followup.md), 감사는 [파일별 대조](coverage-audit.md)다. 근거 안의 구간은 대상 파일 행이다.

## REVIEW_6B.md 266~566행 직접 대조

[과거 검토표](../../done/direct-encoding/REVIEW_6B.md)의 기대 기준과 실기 계획은 조사 단서다. 해당 표에 등장한 소스의 열람이나 실행 성공으로 집계하지 않았다.

| 행 | 정책에 남길 내용과 현행 대조 |
|---|---|
| 266~294 | 목적 네 가지와 결과 처리 세 가지를 구분한다. 축소는 독립 목적이 아니다. 중지, 재개, 디스크 부족, 이름 충돌 때 원본 해시 보존은 실기 검증 항목이다. 세션 배정과 도움말 분할 이력은 제외한다. |
| 295~326 | 보관/출력 폴더 재탐색 제외는 encode_paths에서 옛 기본 출력 폴더까지 포함한다. 과거 화질 기준값 상한 30은 현재 36이다. quality_target의 지수는 K/scale이며 표시도 0.25 눈금 중 반 단위가 아닌 값은 두 자리다. |
| 327~364 | 무결성 -> 재처리 표식 -> 크기 순서다. 챕터 재생성 때문에 데이터 트랙은 세지 않는다. visible은 상세 값과 키워드 모두 필요하고 off/면제는 생략한다. 급증 판정과 실제 교체 보류는 구분한다. place_result는 별도 출력의 명시적 덮어쓰기만 기존 결과에 허용하며 보관 뒤 배치 실패 시 원본 복귀를 시도한다. encode_item_execution은 AUTO에서 HEVC/AV1 본 인코딩 실패 시 조기 중단과 취소를 제외하고 원인 구분 없이 CPU 디코딩으로 1회 재시도한다. |
| 365~392 | 기준 영상과 결과의 구도와 화소 수를 맞춘 뒤 비교한다. SSIM의 프레임별 dB 평균은 정지 화면이 손실을 가려 쓰지 않는다. 왕복 기준 VMAF 98, SSIM 0.996과 10비트 SDR 미실측 여유 0.10을 구별한다. VR 수동 변경과 비교 동기화는 별도 확인 대상이다. |
| 393~436 | 활성 화면을 판정, 축소, 추정, 필터, 비교에 일관되게 적용하는지 대조한다. 여백 합의와 자동 자르기 보류, VR 보호와 사용자 지정 우선순위를 추적한다. 현행 ffmpeg_command는 NVENC가 무시하는 버퍼 옵션을 생략한다. 10비트 원본 유지와 8비트 SDR 선택 승격을 구별한다. |
| 437~463 | 정밀 결정 all도 절약 대상에 한정한다. 직접 지정 축소는 원본 비교에서 제외한다. encode_job의 배치별 탐색 예산은 기본 120초(quality_target.py 102행)다. sample_tuner_service는 지문과 캐시 조회 시간을 차감한다. 앞선 검은 화면 스캔과 뒤의 축소 비교는 이 제한 밖이다. 예산 자체는 캐시 키에 없으며 키 구성과 저장 예외는 아래 두 sample_tuner 모듈에 기록했다. 옛 도움말, CUI, 노트북 점검표는 현행 동작의 증거로 쓰지 않는다. |
| 464~566 | 저장소 손상 보존, 지정 백업, 취소와 종료 순서, 설정 사본, 실패 후 복구, 진단 개인정보, 표 선택 복원, 재생기 수명, 휴지통 실패 보호는 동작 조사 대상이다. 배치와 색상만 다루는 세부 사항은 제외한다. |

### 수치 근거를 옮길 때

- [측정 기록](../../done/direct-encoding/MEASUREMENTS.md)과 코드 주석의 연결을 유지한다. 디코딩 기본값은 12.9절, 키프레임 표본 초기값은 12.15절, 인코더 K와 왕복 기준은 12.16~12.17절, SVT-AV1은 프리셋 4 재검산인 12.25절을 가리킨다.
- quality_target의 8비트 SDR -> 10비트 출력 크기 계수는 12.35절 BD-Rate 중앙값에서 옮긴 0.945/0.902/0.953(hevc_nvenc/libx265/libsvtav1)이다. 미등록은 1이다. 일반 크기 보정은 12.38절과 레벨 상한을 반영해 다시 맞춘 12.39절을 구분한다. 보호 절대 상한 40은 12.44절의 초과 구간 화질 저하와 연결된다.
- 이번에는 코드에 적힌 근거를 추적했다. 측정 재실행은 하지 않았다. 동시 수 3/2는 변경 근거가 없어 유지한 값이다. 급증 1.30과 최근 쓰기 600초의 정확한 선정 근거는 이번 열람으로 확정하지 않았다.

## 완료 (400)

| 추적 경로 | 기존 감사 | 열람 근거와 대조 내용 |
|---|---|---|
| `docs/plans/done/codebase-cleanup/EVAL_DEPENDENCIES.md` | 확인됨 | I12 전문 1~26 |
| `docs/plans/done/codebase-cleanup/MEASUREMENTS.md` | 확인됨 | I12 전문 1~185 |
| `docs/plans/done/codebase-cleanup/PLAN.md` | 확인됨 | I12 전문 1~478 |
| `docs/plans/done/direct-encoding/HISTORY.md` | 확인됨 | I14 1~410, 739~955, 1118~1192 + U3 411~738, 956~1117(긴 행 끝 포함) |
| `docs/plans/done/direct-encoding/MEASUREMENTS.md` | 확인됨 | I14 전문 1~1676 |
| `docs/plans/done/direct-encoding/PLAN.md` | 확인됨 | I14 전문 1~677 |
| `docs/plans/done/direct-encoding/REVIEW_6B.md` | 부분 | I14 1~265, 567~1013 + 이번 직접 266~566(아래 대조) |
| `docs/plans/done/video-engineering-policy/PLAN.md` | 확인됨 | I13 전문 1~977 |
| `src/__main__.py` | 미확인 | 직접 1~10 / python -m src 진입점. 직접 실행 때 run_gui 반환값을 종료 코드로 전달 |
| `src/core/analysis/file_fingerprint.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/file_manager.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/frame_analysis.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/frame_analysis_runner.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/frame_compare.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/frame_crop_region.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/frame_fast_metrics.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/frame_margins.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/frame_metric_stages.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/frame_scan.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/hdr_tone_map.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/probe_version_rules.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/prober.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/reanalysis_notice.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/storage_probe.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/system_probe.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/analysis/volume_identity.py` | 확인됨 | I22 초기화 제외 전체 17개 |
| `src/core/app_version.py` | 미확인 | 직접 1~7 / 인코딩 상세 값과 이력의 APP_VERSION은 0.1.0. 소스 실행 환경이라 설치 메타데이터 대신 프로젝트 버전과 대조 |
| `src/core/codec_groups.py` | 부분 | 직접 1~50 / HEVC와 VP9은 같은 별칭 그룹. MPEG-1/2와 WMV1/2 고정 1.60, MJPEG/ProRes/DNxHD 2.50, 미등록 고정값 1.00 |
| `src/core/command_history.py` | 미확인 | 직접 1~249 / 명령과 원본 경로는 메모리에 최신 2000건만 보관. 표시 이름은 경로를 빼고 예외 종료도 finally에서 마감 |
| `src/core/config.py` | 확인됨 | A13 |
| `src/core/diagnostics/breadcrumbs.py` | 확인됨 | A14 |
| `src/core/diagnostics/dev_logging.py` | 확인됨 | A14 |
| `src/core/diagnostics/dev_report.py` | 확인됨 | A14 |
| `src/core/diagnostics/encode_trace_log.py` | 확인됨 | A14 |
| `src/core/diagnostics/events.py` | 확인됨 | A14 |
| `src/core/diagnostics/hooks.py` | 확인됨 | A14 |
| `src/core/diagnostics/native_log.py` | 확인됨 | A14 |
| `src/core/diagnostics/paths.py` | 확인됨 | A14 |
| `src/core/diagnostics/report.py` | 확인됨 | A14 |
| `src/core/diagnostics/runtime.py` | 확인됨 | A14 |
| `src/core/diagnostics/session.py` | 확인됨 | A14 |
| `src/core/diagnostics/settings.py` | 확인됨 | A14 |
| `src/core/diagnostics/timings.py` | 확인됨 | A14 |
| `src/core/diagnostics/watchdog.py` | 확인됨 | A14 |
| `src/core/encode/encode_batch_book.py` | 미확인 | 직접 1~286 / 새 배치에서 경로별 상태 초기화. 교체 대기와 건너뜀도 처리 수에 포함하되 속도 집합에서 건너뜀 제외. 전체 재개는 개별 정지도 해제 |
| `src/core/encode/encode_close.py` | 부분 | 직접 1~32 / 실행 중에만 종료 확인. 이미 종료 예약이면 재질문 없이 대기 |
| `src/core/encode/encode_decision.py` | 미확인 | 직접 1~200 / 단계/결과/원인과 스칼라 근거만 기록하는 계약. 깨진 JSON은 빈 목록, 키나 형식 오류는 해당 항목만 제외. 급증 통과도 ok |
| `src/core/encode/encode_discard_detail.py` | 미확인 | 직접 1~226 / 사전 예측, 진행 중 추정, 사후 실측 순으로 분류. 측정값 없으면 차이 생략, 사용자 폐기는 이전 폐기 안내 생략 |
| `src/core/encode/encode_eta_forecast.py` | 확인됨 | 직접 1~701 / forecast_finish는 대기 순서대로 빈 슬롯에 준비와 본 인코딩을 배정. 기기와 파일 속도를 관측 시간으로 가중하며 마지막 슬롯 완료 시각은 평활하지 않음 |
| `src/core/encode/encode_fingerprint.py` | 확인됨 | 직접 1~73 / 첫 상자가 ftyp이면 mdat 크기와 본문 지문 사용. mdat 부재는 오류. 그 외는 파일 전체 기준. 길이와 앞뒤 각 1MiB를 해시하고 2MiB 이하는 전부 사용 |
| `src/core/encode/encode_gate.py` | 부분 | 직접 1~165 / 데이터 제외 스트림 수와 길이 차 max(0.5초,0.5%) 이내 확인 후 태그, 크기 순. 절약은 원본 이상 폐기, 그 외 원본 양수이고 130% 초과만 PASS_SURGE |
| `src/core/encode/encode_impact.py` | 미확인 | 직접 1~301 / 자르기/축소는 스트림 요약이 없어도 집계. 해석 실패는 정보 없음. 나머지는 실행과 같은 컨테이너/스트림 규칙, VR의 MP4 입체 정보 손실 표시 |
| `src/core/encode/encode_leftovers.py` | 부분 | 직접 1~112 / 교체 대기/포기 결과, 열린 배치 진행/대기, 변경 후 600초 미만 순으로 선택 차단. 나머지는 기록, 결과 모양, 출처 불명 순 |
| `src/core/encode/encode_paths.py` | 부분 | 직접 1~193 / 별도 출력은 상대 경로 유지. 명시 덮어쓰기도 배치 예약 경로나 별도 출력 외에는 번호 방식(1~999). 검색에서 보관, 출력, 옛 기본 출력 폴더 제외 |
| `src/core/encode/encode_plan.py` | 부분 | 직접 1~287 / 비트맵 자막의 MKV가 항상 MP4보다 우선. 주 영상만 인코딩, 커버 복사, 추가 영상/데이터 제외, 비호환 음성 AAC. HEVC/AV1 SDR 10비트 유지 또는 선택 승격 |
| `src/core/encode/encode_previous_discard.py` | 미확인 | 직접 1~45 / 크기, 수정 시각(ns), 인코더, 품질값 모두 같아야 이전 폐기 적용. 직접 지정 또는 키프레임 초과는 예외 |
| `src/core/encode/encode_process.py` | 미확인 | 직접 1~141 / 자식만 일시중지/재개/우선순위 조절. 취소 신호 후 실행 중이면 강제 종료. stderr 끝 40줄 보관 |
| `src/core/encode/encode_progress.py` | 확인됨 | 직접 1~229 / progress 블록 파싱. 절약 조기 중단 기본값은 진행 10% 이상, 예상 크기 원본의 1.2배 이상. 출력 시각이 없으면 판정 생략. 연속 일시중지 600초 초과 시 안내 |
| `src/core/encode/encode_progress_estimate.py` | 확인됨 | 직접 1~489 / 길이 x 출력 화소 x fps로 가중. 모르는 길이는 평균, 작업량은 알려진 초당 작업량으로 보충. 표시 비율 후퇴 방지. 남은 시간 표시 준비는 3% 또는 20초 이상 |
| `src/core/encode/encode_progress_run.py` | 확인됨 | 직접 1~61 / RunScope는 시작 시 대기와 진행만 고정. 건너뜀, 개별 중지, 위치가 있는 대기와 위치 없는 인코딩 종료 항목은 활성 범위에서 제외 |
| `src/core/encode/encode_progress_series.py` | 확인됨 | 직접 1~128 / 저장용 시계열은 두 위치의 중점이 속한 구간에 증가량과 시간을 누적해 최대 120점 구성. 길이 미상은 평균 속도와 마지막 프레임만 수집 |
| `src/core/encode/encode_progress_values.py` | 확인됨 | 직접 1~351 / 표시용 위치는 출력 시각이 없으면 프레임으로 대체. 대기와 진행은 결과에서 제외. 급증 교체 대기를 구별하고 완료분의 예상 값은 기록이 있는 것만 합산 |
| `src/core/encode/encode_progress_view.py` | 확인됨 | 직접 1~104 / 표시용 그래프는 연속 일시중지 점을 합치고 이동평균 창을 비움. 미측정 점은 선만 끊고 창을 유지. 통계는 값이 있는 점만 사용 |
| `src/core/encode/encode_snapshot.py` | 미확인 | 직접 1~170 / 경로, 제목 제외. 평균 FPS가 무효면 r_frame_rate 사용. 앱/FFmpeg 버전, 인코더와 인자/표본 결정 판을 별도 기록 |
| `src/core/encode/encode_start_state.py` | 부분 | 직접 1~58 / 분석 중 차단 우선. 인코딩 중에는 진행 창, 대상 없이 기존 배치가 있으면 결과 창 허용. 새 실행은 FFmpeg 다음 인코더 시험 확인 |
| `src/core/encode/encode_state.py` | 미확인 | 직접 1~23 / 미완료 집합은 pending/running뿐. replace_pending은 별도 상태 |
| `src/core/encode/encode_summary.py` | 확인됨 | 직접 1~412 / 표시용 요약은 절약 차이 절댓값 0.05MB 이하를 변화 없음으로 처리. 변환 우선은 게이트 목적 기준. 폐기, 실패, 교체 대기 순으로 처음 3개 안내 |
| `src/core/encode/encode_tag_plan.py` | 미확인 | 직접 1~86 / 현재/이전 태그와 중복을 대소문자 무시해 제거. visible은 현재 이름과 상세 값, hidden은 상세 값만, off는 둘 다 추가하지 않음 |
| `src/core/encode/encoder_trial.py` | 부분 | 직접 1~153 / 목록만으로 장치 지원을 보장할 수 없어 1280x720 합성 1프레임 시험. 20초 제한, 종료 코드 0만 통과. 실행 파일/버전/인코더별 캐시 |
| `src/core/encode/ffmpeg_capability.py` | 부분 | 직접 1~158 / fps_mode 때문에 최소 5.1, 날짜형은 2023-02부터. 버전 문자열 누락은 차단, 문자열이 있으나 해석 불가하면 사유와 함께 허용 |
| `src/core/encode/ffmpeg_command.py` | 부분 | 직접 1~301 / AUTO의 HEVC/AV1 입력만 하드웨어 자동. 자르기 후 축소, GOP 최소 1과 반올림 FPS, 비NVENC만 최대 BR의 2배 버퍼. 본 출력은 -n과 .part, 표본은 주 영상만 MP4 |
| `src/core/encode/power_state.py` | 확인됨 | 직접 1~175 / 절전 방지는 호출 스레드의 시스템 절전만 억제하고 종료 시 해제. 취소된 카운트다운은 실행 신호 없음. 시스템 명령과 앱 종료 콜백 분리 |
| `src/core/encode/quality_tuning.py` | 부분 | 직접 1~306 / 영상분에만 키프레임 증가율 적용. 1차 목표 초과 시 95% 지향, 실측 K는 4~12를 척도 환산. 재시도는 목표 1.10배 초과, 절약 품질 조정은 1.15배 초과, 둘 다 증가폭 0.4 미만 제외 |
| `src/core/encode/stream_layout.py` | 부분 | 직접 1~203 / 인덱스순 첫 비커버 영상 기준. tt/bb/tb/bt는 인터레이스. PQ/HLG 또는 Dolby Vision은 HDR. 회전 부가 정보가 태그보다 우선 |
| `src/core/encode_concurrency.py` | 부분 | 직접 1~35 / 양수 지정은 설정 상한 적용. 자동은 하드웨어 3, CPU 2를 논리 코어 수로 제한하고 최소 1. 먼저 비는 슬롯에 순서대로 배정 |
| `src/core/encode_tag.py` | 확인됨 | 직접 1~128 / 상세 키만 있어도 표식 인정. 버전 해석 실패는 0. 보이는 이름은 공백 제거 후 빈 값, 세미콜론, 제어 문자, 64자 초과 거부. 이전 이름도 대소문자 무시 |
| `src/core/encoder_specs.py` | 부분 | 직접 1~227 / 기본 hevc_nvenc. 자동 레벨 상한 추정은 NVENC HEVC/H.264만. AV1은 MP4/MKV 유지, SVT 프리셋 4와 정수 CRF 사용 |
| `src/core/eta.py` | 미확인 | 직접 1~195 / 복원 목록 60%, 평가 40%. 최초 일괄 완료분 제외 후 2초 이상, 정수 3개 또는 소수 진행 0.1 이상 증가해야 누적 평균 추정 |
| `src/core/evaluation/__init__.py` | 확인됨 | E3~5 |
| `src/core/evaluation/classification_policy.py` | 확인됨 | E3~5 |
| `src/core/evaluation/downscale_resolver.py` | 확인됨 | E3~5 |
| `src/core/evaluation/evaluator.py` | 확인됨 | E3~5 |
| `src/core/evaluation/exception_rules.py` | 확인됨 | E3~5 |
| `src/core/evaluation/quality_metrics.py` | 확인됨 | E3~5 |
| `src/core/evaluation/sample_tuner.py` | 확인됨 | E3~5 |
| `src/core/evaluation/size_estimator.py` | 확인됨 | E3~5 |
| `src/core/exceptions.py` | 미확인 | 직접 1~101 / 오류 메시지가 비면 예외명 사용. 도메인 개별 안내 우선, 기본 안내와 권한/OS 오류 안내는 중복 없이 추가 |
| `src/core/file_sharing.py` | 확인됨 | A16 |
| `src/core/formatting.py` | 미확인 | 직접 1~152 / 소수 0~4자리, 키프레임 없음/음수는 미측정. 표시 단위와 반올림은 판정 수치와 구분 |
| `src/core/logging_setup.py` | 확인됨 | A14 |
| `src/core/messages.py` | 미확인 | 직접 1~393 / 재분석 사유에서 0건 생략. 빠른 분석과 키프레임 미측정 안내 구분. 품질값은 계획값이며 실제 자동 조정과 구별 |
| `src/core/models.py` | 확인됨 | E3~6 |
| `src/core/mp4_boxes.py` | 미확인 | 직접 1~88 / 본문을 건너뛰며 같은 깊이만 탐색. 크기 1은 64비트 확장, 0은 상위 끝. 잘림과 범위 이탈은 ValueError |
| `src/core/mp4_xtra.py` | 확인됨 | 직접 1~278 / Xtra 병합은 미지정 항목을 보존하고 빈 값 목록으로 삭제. moov가 끝에 있을 때만 쓰며 없거나 뒤에 다른 상자가 있으면 미적용 사유 반환 |
| `src/core/paths.py` | 확인됨 | 직접 1~189 / 실행 기준 폴더 아래 작업 경로 설정을 매번 다시 읽음. 따옴표 밖 주석 처리, 환경변수와 홈 확장, 복수 경로 파싱. 파일 없음과 읽기 오류 구분 |
| `src/core/precise_tune_policy.py` | 부분 | 직접 1~83 / 절약 대상에만 적용. selective는 축소, 과화질 또는 양 경계 거리 0.15 이내(오차 1e-9). 직접 축소나 기결정은 원본 비교 제외 |
| `src/core/probe_parser.py` | 확인됨 | 직접 1~517 / 커버 외 첫 영상 우선. 길이는 스트림, DURATION 태그, 컨테이너 순. 오디오 일부 미상 시 역산 영상 비중 하한 85%. 압축 응답에서 패킷 제외 |
| `src/core/quality_probe.py` | 부분 | 직접 1~382 / 긴 변 3840부터 4K VMAF, 필터 없으면 SSIM. 기준은 크롭하고 축소본은 복원. inf는 평균에 1, 프레임별로 None. 평균 후 dB 환산(상한 100) |
| `src/core/quality_target.py` | 부분 | 직접 1~464 / 기준 22, 범위 16~36, 비유한 값은 22. 유효 K는 K/척도 기울기. 보호 기본 상한 min(기준+6,40). 최대 BR은 보정 목표 1.5배를 100kbps 단위 올림 후 규격 제한 |
| `src/core/resolution_tiers.py` | 확인됨 | E3~6 |
| `src/core/sample_points.py` | 확인됨 | 직접 1~104 / 20초 미만은 측정 1구간이나 여백은 여러 지점 확인. 일반 측정은 겹치면 구간 수 축소. 검은 비율 50% 이상 또는 왕복 SSIM 40dB 이상 제외 후 중앙값 |
| `src/core/settings/app_state.py` | 확인됨 | A13 |
| `src/core/settings/preview_info.py` | 확인됨 | A13 |
| `src/core/settings/shortcuts.py` | 확인됨 | A13 |
| `src/core/settings/state_codec.py` | 확인됨 | A13 |
| `src/core/settings/ui_state.py` | 확인됨 | A13 |
| `src/core/settings/undo_history.py` | 확인됨 | A13 |
| `src/core/smart_action.py` | 확인됨 | E3~6 |
| `src/core/sorting.py` | 미확인 | 직접 1~32 / 숫자열은 정수, 나머지는 소문자로 자연 정렬. 혼합형 비교는 숫자 토큰 우선 |
| `src/core/workspace_paths.py` | 미확인 | 직접 1~363 / 전체가 실존 폴더면 세미콜론 유지. 정규화 중복은 첫 경로 우선. 다중 루트는 라벨/상대 경로, 미상 라벨 해석은 첫 루트로 대체하되 소유 판정은 별도 |
| `src/gui/__init__.py` | 미확인 | 직접 1~117 / Windows에서 사용자 환경 지정이 없으면 영상 깨짐 방지를 위해 소프트웨어 디코딩. 앱 생성 전 로그/진단, 창 준비 후 멈춤 감시 |
| `src/gui/__main__.py` | 미확인 | 직접 1~8 / python -m src.gui 진입점. 직접 실행 때 run_gui 반환값을 종료 코드로 전달 |
| `src/gui/compare/frame_compare_canvas.py` | 미확인 | 직접 1~828 / 분할선, 즉시 전환, 좌우 비교 3모드 캔버스. YUV420P/NV12는 OpenGL 셰이더 우선, 미지원과 정지 이미지는 QPainter 폴백. 100% 이상 확대 필터와 여백 표시 모드, 새 프레임 그리기 비용 측정 지원 |
| `src/gui/compare/frame_compare_gl.py` | 부분 | 직접 1~880 / OpenGL 2.0 3평면 YUV420P/NV12 셰이더 렌더러. 짝수 크기만 지원, 2슬롯 세대 캐시, 긴 변 1280px 기준 BT.709/BT.601 추론, 100% 미만 선형 고정, 100% 이상 4종 필터(Catmull-Rom 4x4, Lanczos 6x6, 반 텍셀 클램핑) |
| `src/gui/compare/frame_compare_layout.py` | 미확인 | 직접 1~235 / 표시와 배치 전용. 전후 비교 캔버스, 오버레이, 로딩 알약 배치와 문구 상수, 배율 입력 10~800%, 창 명령 우선순위 목록 정의 |
| `src/gui/compare/frame_compare_meta.py` | 미확인 | 직접 1~161 / 표시와 배치 전용. CompareSession 데이터 모델, 메타 줄/점수 칩 위젯 생성, RGB24/BMP 이미지 변환과 시점/대상 라벨 동기화 |
| `src/gui/compare/frame_compare_playback_rules.py` | 부분 | 직접 1~300 / 비교 재생 순수 규칙. 짝 버퍼 24장, 1프레임 허용, 종 통과 주 프레임 우선(되감기 예외), 2프레임 초과 +-4% 보정, 고배속 2틱/0.5초/0.25초 감속(하한 35%)과 수렴 유지, 강제 시크 0.5~2초/쿨다운 1초, 갱신 60fps/여유 1.4/평활 0.3, Qt 빠른 변환은 fast_bilinear/neighbor만 |
| `src/gui/compare/frame_compare_player.py` | 부분 | 직접 1~686 / 주(오디오)/종(무음) QMediaPlayer 재생 엔진. 공유 파일 핸들 우선, 200ms 동기화(고배속 시크는 양쪽 동시 이동), 두 파일 비교는 QVideoFrame 직접 전달과 캔버스 그리기 비용 반영, 축소 비교는 실시간 왕복 변환 |
| `src/gui/compare/frame_compare_shortcuts.py` | 미확인 | 직접 1~308 / 전후 비교 단축키 해석과 실행 결과 알림. compare.*가 preview.*보다 우선, Space/Esc(Shift 제외)는 메뉴 -> 안내 -> 전체화면 -> 창 순 닫기, 배율 입력 포커스 시 가로채기 중단 |
| `src/gui/compare/frame_compare_status.py` | 미확인 | 직접 1~82 / 표시와 배치 전용. 기존 프레임 있으면 250ms 뒤 로딩 알약만 표시, 없거나 오류/계획 불가면 전체 오버레이 표시 및 토스트 상단 여백 계산 |
| `src/gui/compare/frame_compare_styles.py` | 미확인 | 직접 1~125 / 표시와 배치 전용. 다크 시네마 전후 비교 전용 QSS 규칙 생성 |
| `src/gui/compare/frame_compare_top_bar.py` | 미확인 | 직접 1~692 / 상단 2줄 조작 바. 펼침 도킹과 접힘 44px 상단 핫존 반투명 오버레이(600ms 자동 숨김, 메뉴/입력/안내 열림 시 보류), 배율 입력과 확대 표시 방식/비교/출력 메뉴 구성 |
| `src/gui/compare/frame_compare_view.py` | 미확인 | 직접 1~848 / 임베디드 전후 비교 뷰. 정밀 추출과 실시간 재생 전환, 일시중지 시 마지막 원본 프레임 실제 시각 안착, 영상 테두리 켜짐 시 결과 비교 여백 표시 모드, 출력 해상도 1클릭 직접 지정과 표 동기화 |
| `src/gui/compare/frame_compare_viewport.py` | 미확인 | 직접 1~339 / 캔버스 변환 상태. 맞춤/배율/오프셋/분할 비율 관리, 좌우 비교 동기화, 여백 표시 모드에서 원본 전체 크기로 이동 제한과 최소 배율 확장 |
| `src/gui/compare/frame_compare_worker.py` | 미확인 | 직접 1~272 / 프레임 쌍 추출 워커와 조율자. 120ms 디바운스, 0.001초 이내 동일 요청 생략, 취소 시 결과 무시, 파일 부재와 실행 오류 구분, 실행 중 스레드 수명 보호 |
| `src/gui/constants.py` | 부분 | 직접 1~228 / GUI 공용 타이포그래피, 모서리 둥글기, 타이머/대기/제한 상수(워커 대기 3000ms/강제 종료 1000ms, 로그 2000줄, 필터 디바운스 250ms), 열 프리셋, 창 수명 묶음 지연 호출 call_later 정의 |
| `src/gui/controllers/batch_view_controller.py` | 미확인 | 직접 1~373 / 이번 인코딩 배치 임시 보기 조율자. 평소 보기 스냅샷 저장 후 세션 저장 잠금, 인코딩 프리셋/상태 오름차순 적용, 복원 또는 작업 폴더 전환 시 폐기 |
| `src/gui/controllers/cleanup_storage.py` | 확인됨 | A15 |
| `src/gui/controllers/cleanup_ui_resets.py` | 확인됨 | A15 |
| `src/gui/controllers/data_cleanup_controller.py` | 확인됨 | A15 |
| `src/gui/controllers/dialog_coordinator.py` | 미확인 | 직접 1~514 / 비모달 독립 창(설정, 작업 기록, 도움말)과 예외 규칙 팝오버 수명 조율 및 인스턴스 재사용. 설정 사전 생성, 로그 2000줄 버퍼, 단축키 리스너 동기화 |
| `src/gui/controllers/encode_cleanup.py` | 미확인 | 직접 1~88 / 임시 파일 정리 화면 흐름. 휴지통 미지원/확인 불가 드라이브는 영구 삭제 확인 후 분기(거절 시 건너뜀), 이어 하지 않음은 휴지통 이동 가능 파일만 처리 |
| `src/gui/controllers/encode_completion.py` | 부분 | 직접 1~63 / 정상 종료 배치의 완료 후 동작 카운트다운(AFTER_COMPLETE_COUNTDOWN_SEC)과 실행 흐름. 절전 최대절전 폴백 여부 판정 후 예약 |
| `src/gui/controllers/encode_controller.py` | 미확인 | 직접 1~414 / 인코딩 배치 생성, 추적 로그, 워커/교체 대기 재시도 스레드 실행과 100ms 큐 배출 제어. 실행/재시도 중 교체 대기 조작 차단, 종료 시 즉시 중지 후 스레드 대기 |
| `src/gui/controllers/encode_coordinator.py` | 부분 | 직접 1~742 / 인코딩 이력/실행/재개/진행 창/완료 후 동작/임시 보기 소유자. 경로별 FFmpeg 능력 캐시, 이전 폐기 제외, 교체/덮어쓰기 재확인, 폴더당 1회 재개 확인(분석 중 1000ms 재시도), 실행 중 창 닫기 보류와 제목 진행률 동기화 |
| `src/gui/controllers/encode_item_actions.py` | 미확인 | 직접 1~164 / 진행 창 항목 조작(재생, 미리 보기, 전후 비교, 교체 대기 재시도/포기/그대로 교체/폐기, 임시 파일 열기/휴지통 이동). 확인 창과 실행 중 차단 안내 |
| `src/gui/controllers/encode_result_feed.py` | 미확인 | 직접 1~79 / 완료, 교체 대기, 실패, 폐기 항목의 결과/임시 파일 크기, 비교 가능 여부, 폐기 측정/추정 사유를 이력 DB에서 읽어 진행 창에 전달 |
| `src/gui/controllers/encode_trash.py` | 확인됨 | A15 |
| `src/gui/controllers/encode_worker.py` | 미확인 | 직접 1~71 / 인코딩 배치 전용 QThread 워커와 BatchFinished 큐 항목. Qt 객체 접근 없이 큐에만 이벤트 전달, 예외는 오류 문구로 감싸 종료 항목 송신 |
| `src/gui/controllers/external_resync.py` | 확인됨 | A16 |
| `src/gui/controllers/frame_analysis_controller.py` | 미확인 | 직접 1~954 / 화질 분석과 여백 감지 실행, 연쇄 분석(정밀 -> 여백/화질), 300ms 묶음 표 갱신, 수동 VR 보호(캐시 삭제), 잘라내기 제외/수동 활성 화면(캐시 유지, 확인 표시 및 칩 고정) 조율 |
| `src/gui/controllers/frame_analysis_events.py` | 미확인 | 직접 1~71 / 화질 분석 진행/단계/종료 이벤트 값 객체와 완료 상태 줄 포맷터(캐시 재사용, 감지 실패, 건너뜀 사유 조합) |
| `src/gui/controllers/frame_analysis_min_tier.py` | 미확인 | 직접 1~76 / 헤더 분할 버튼과 빈 상태 안내의 화질 분석 최소 규격 선택과 추정 문구를 수동 대상 컨트롤러에 배선 |
| `src/gui/controllers/frame_analysis_targets.py` | 미확인 | 직접 1~112 / 화질 분석 최소 규격 미만 판정, 팝업 대상 수 문구, 파일 지문 재사용과 취소 확인을 포함한 FrameAnalysisRequest 목록 생성 |
| `src/gui/controllers/frame_analysis_worker.py` | 미확인 | 직접 1~132 / 화질 분석 배치 전용 QThread 워커와 run_frame_analysis_body. 취소 예외 흡수 후 완료분 캐시 재조회, DB 오류 포함 종료 이벤트 전달 |
| `src/gui/controllers/frame_cache_loader.py` | 미확인 | 직접 1~288 / 화질 분석 캐시, 파일 지문, 영상별 지정, 여백 확인 표시를 워커 스레드에서 적재하고 최신 토큰 스냅샷만 화면 스레드에 전달 |
| `src/gui/controllers/frame_compare_controller.py` | 미확인 | 직접 1~518 / 전후 비교 세션 구성과 추출 조율. 원본 교체 시 보관 원본 프로빙 및 식별 값 대조, 현재 설정/보간 방식 기준 후보/크롭 보류 재판정, 완료 이력 crop_filter 복원 |
| `src/gui/controllers/frame_progress_buffer.py` | 미확인 | 직접 1~182 / 화질 분석 세부 단계 문구, 단조 증가 소수 진행 계산(스캔/SSIM/VMAF 구간, 상한 0.99), 300ms 묶음 타이머와 개발자 모드 단계 소요 기록 |
| `src/gui/controllers/frame_result_state.py` | 미확인 | 직접 1~242 / 표 표시용 화질 분석 결과, 여백 확인/구간별 차이 플래그, 칩 필터 확인 행 고정, 폴더/감지 전용 조합별 결과 열 최초 1회 자동 표시 소유 |
| `src/gui/controllers/manual_target_controller.py` | 미확인 | 직접 1~194 / 출력 해상도/크기 조절 방식 직접 지정, 화질 분석 후보 적용, 모두 해제 확인 조율. 출력 해상도는 예외/HDR 제외(자동 해제는 전체) 및 인코딩 지정/제외 토글, 보간 방식 변경 시 화질 캐시 재적재 |
| `src/gui/controllers/manual_target_reload.py` | 미확인 | 직접 1~167 / 인코딩 DONE 이벤트마다 데몬 스레드에서 두 지정 맵을 DB에서 다시 읽고, 읽는 동안 사용자 변경이 없을 때만 최신 토큰 결과 반영(변경 시 재읽기) |
| `src/gui/controllers/report_evaluator.py` | 미확인 | 직접 1~309 / 단일 백그라운드 스레드 캐시 재평가기. 최신 요청만 유지하고 대체/종료 시 cancel_event 설정, 최신 세대 진행과 결과만 GUI 스레드에 전달 |
| `src/gui/controllers/restore_flow.py` | 확인됨 | A16 |
| `src/gui/controllers/restore_resolver.py` | 확인됨 | A16 |
| `src/gui/controllers/session_controller.py` | 미확인 | 직접 1~548 / GUI 세션 상태, 분류 세션, 위젯/메뉴 동기화, 폴더 전환/추가, 예외/기준/설정 적용, 재평가 시 같은 폴더 선택과 맨 위 행 유지 및 외부 이름 변경 매핑 |
| `src/gui/controllers/session_load.py` | 미확인 | 직접 1~282 / 시작 경로 결정(분류기 -> 인자 -> data/rootdir.txt), 초기 상태/직접 지정 DB 로드, 분류 세션 생성/전환/설정 교체와 이전 인스턴스 닫기 소유 |
| `src/gui/controllers/session_persistence.py` | 확인됨 | 직접 1~316 / AppState, 직접 지정/보간 DB 변경분 저장, 필터/정렬/미리 보기/표 선택 500ms 디바운스 저장, 임시 보기 저장 잠금, 종료 시 창/표 상태 직렬화 소유 |
| `src/gui/controllers/session_reevaluation.py` | 미확인 | 직접 1~137 / 캐시 재평가 요청 제출과 상단 카드 배지/하단 단조 진행 막대(이전 퍼센트 이어 그리기) 연동 |
| `src/gui/controllers/shortcuts_controller.py` | 확인됨 | A16 1~420 + R132 421행부터 끝 |
| `src/gui/controllers/task_runner.py` | 부분 | 직접 1~467 / ClassifierWorker 실행, 단계/평가/파일 진행과 ETA 분리 추정, 완료 시 분석 폴더 기록과 빠른 분석 키프레임 미측정 안내, 정밀 완료 후속 연쇄, 종료 시 3000ms 대기 후 강제 종료 |
| `src/gui/controllers/worker.py` | 미확인 | 직접 1~164 / 빠른/정밀 분석 실행 QThread 워커. 진행/평가/단계 콜백마다 취소 플래그 확인해 InterruptedError로 중단, 실패 시 format_user_error 전달 |
| `src/gui/crash_notice_bar.py` | 확인됨 | A14 |
| `src/gui/diagnostics_qt.py` | 확인됨 | A14 |
| `src/gui/dialogs/command_history_panel.py` | 부분 | 직접 1~340 / FFmpeg 명령 기록 표, 단계 필터, 대소문자 무시 검색, 더블클릭/버튼 복사, weakref 리스너 + 200ms 묶음 갱신과 시그니처 비교, source_path 우선 영상 이름 표시와 전체 경로 툴팁 |
| `src/gui/dialogs/data_cleanup_dialog.py` | 부분 | 직접 1~733 / 통합 데이터 정리 대화상자. 현재 폴더/전체 범위(폴더 없으면 전체 고정), 6종 프리셋과 4범주 접이식 목록, 백그라운드 저장 미리보기 중 실행 잠금, 설정 범주 경고와 위험 스타일, 설정/완료 이력/직접 지정 실행 전 재확인 |
| `src/gui/dialogs/data_cleanup_preview_loader.py` | 확인됨 | 직접 1~102 / 저장 데이터 미리보기 백그라운드 QThread 로더. 세대 번호로 최신 결과만 전달하고 창 닫기 시 대기 없이 폐기, 모듈 _LIVE_THREADS로 수거 방지, 조회 오류 시 failed 알림 |
| `src/gui/dialogs/exception_rule_completer.py` | 미확인 | 직접 1~474 / 예외 규칙 입력 칸 문맥 자동완성 드롭다운. v. 뒤 속성과 문자열 속성/메서드 체인 뒤 메서드 제안, Up/Down 순환 이동, Tab/Enter 제안 확정, Esc 닫기 |
| `src/gui/dialogs/exception_rule_helpers.py` | 미확인 | 직접 1~510 / 예외 규칙 4탭 도우미 칩(예시 10종, 속성, 메서드, 함수)과 순수 삽입 규칙. 허용 목록은 코어에서 조회하며 토큰 분할 방지, 문자열 수신자 뒤 메서드 제한, 인자 메서드 따옴표 안 커서 이동 |
| `src/gui/dialogs/exception_rule_row.py` | 미확인 | 직접 1~369 / 표시와 배치 전용. 예외 규칙 한 줄의 가로 on/off 스위치(RuleSwitch), 모드 알약, 클릭 인라인 편집(Enter/포커스 아웃 확정, Esc 취소), 매칭 배지, 삭제 버튼 |
| `src/gui/dialogs/exception_rules_dialog.py` | 미확인 | 직접 1~884 / 실시간 예외 규칙 편집 팝오버. 변경마다 rules_applied 즉시 발신, 작업 중 입력/스트립 잠금, 모두 삭제 확인 후 팝오버 복원, Esc 우선순위(자동완성 -> 인라인 편집 -> 팝오버), 입력/편집 외 Ctrl+Z/Y 규칙 되돌리기 |
| `src/gui/dialogs/exception_rules_support.py` | 미확인 | 직접 1~370 / Qt 비의존 예외 규칙 목록 상태, 40단계 스냅샷 되돌리기(RuleHistory), 규칙별/합집합 매칭 수 계산기(MatchCounter), 대소문자 무시 중복과 구문 검증, 외부 교체 시 undo 유지 |
| `src/gui/dialogs/export_panel.py` | 미확인 | 직접 1~227 / 작업 기록 창 CSV 내보내기 탭. 표/CSV 원문 미리보기(100행 제한, 150ms 디바운스), 분석 중/저장 중/0행 차단, 데몬 스레드 파일 저장과 완료/오류 안내 |
| `src/gui/dialogs/exporters.py` | 미확인 | 직접 1~128 / CSV 스냅샷과 UTF-8 BOM(utf-8-sig) 파일 저장. VideoSortFilterProxyModel은 GUI 스레드에서 표시 행과 모델 상태 셀만 복사해 워커 스레드에서 렌더링/저장 |
| `src/gui/dialogs/log_dialog.py` | 부분 | 직접 1~216 / 비모달 3탭 작업 기록 창(로그, FFmpeg 명령 기록, 내보내기). 로그 패널 증분 추가와 상한 회전 시 첫 줄만 제거, 화면 로그 비우기(파일 유지), 전체 복사, 파일 열기 |
| `src/gui/encode/batch_view_banner.py` | 미확인 | 직접 1~108 / 표시와 배치 전용. 메인 표 위 이번 배치 임시 보기 안내 막대(대상 수, 상태 요약, 이전 보기 복원 버튼) |
| `src/gui/encode/bitrate_graph.py` | 부분 | 직접 1~293 / 순간 비트레이트 그래프 위젯. 최근 구간 이동평균/최고/평균 계산, 기준선(원본/최대/최고/평균)과 일시중지 빗금, Y축 최소 1000kbps(여유 1.1배, 500kbps 올림), 마우스 호버 툴팁 |
| `src/gui/encode/encode_attention_box.py` | 미확인 | 직접 1~216 / 표시와 배치 전용. 완료 요약 주의 상자(최대 ATTENTION_ROW_LIMIT줄 재사용, 상태별 배지 색, 결과 탭/필터 이동 버튼) |
| `src/gui/encode/encode_cleanup_window.py` | 미확인 | 직접 1~266 / 임시 파일 정리 창과 확인 대화상자(휴지통 이동, 영구 삭제, 단일 .part 이동, 모두 기본 취소). 4그룹 트리 중 RECORDED/OWN_RESULT만 기본 선택, BLOCKED 체크 차단과 사유 툴팁, 탐색기 한도/건너뜀 안내 |
| `src/gui/encode/encode_confirm_dialogs.py` | 미확인 | 직접 1~50 / 인코딩 중지 확인(ask_stop, 기본 취소)과 앱 종료 확인(ask_close, 일시중지 여부에 따라 본문 분기, 기본 버튼과 Esc는 계속) 대화상자 |
| `src/gui/encode/encode_countdown_dialog.py` | 부분 | 직접 1~97 / 완료 후 동작(절전/시스템 종료/앱 종료) 비모달 1초 카운트다운 창. 절전 최대절전 폴백 안내 추가, 취소/Esc/닫기 모두 취소 처리 및 중복 신호 차단 |
| `src/gui/encode/encode_discard_panel.py` | 미확인 | 직접 1~106 / 표시와 배치 전용. 결과 폐기 행 펼침 패널(3단계 칩 강조와 이름/값 상세 격자) |
| `src/gui/encode/encode_graph_legend.py` | 미확인 | 직접 1~115 / 표시와 배치 전용. 비트레이트 그래프 범례 줄(기준선 표본 선과 흐름 배치, 항목 수 동일 시 위젯 재사용) |
| `src/gui/encode/encode_impact_tree.py` | 부분 | 직접 1~412 / 요약 탭 영상 변환 트리. 0개 항목 숨김, 영상 변환 상위 2개 기본 펼침, 분류 배지 3종과 정보 없음 그룹, 영상 행 더블클릭 재생/스페이스바 미리 보기/전후 비교 단축키 및 파일 부재 안내 |
| `src/gui/encode/encode_pending_list.py` | 미확인 | 직접 1~208 / 시작 전 대기열 목록. 체크 해제로 이번 배치 제외 신호 발신, 상대 경로와 상세 툴팁, 더블클릭 재생/스페이스바 미리 보기/전후 비교 단축키 및 파일 부재 안내 |
| `src/gui/encode/encode_progress_banner.py` | 미확인 | 직접 1~50 / 표시와 배치 전용. 진행 창 종료 예약 배너(즉시 중지 전환과 종료 예약 취소 신호 발신) |
| `src/gui/encode/encode_progress_card.py` | 부분 | 직접 1~607 / 진행 창 영상 카드와 단계 반영. 13개 수치 칸, 준비 단계 주황 막대, 정밀 결정 원본 해상도 유지/자동 조정/재시도 안내, 장시간 일시중지 현재 영상 후 중지 링크, 더블클릭 재생과 스페이스바 미리 보기 |
| `src/gui/encode/encode_progress_chips.py` | 미확인 | 직접 1~404 / 표시와 배치 전용. 결과 상태 필터 칩(FilterChip), 진행/결과 전환 막대(SegmentSwitch), 진행 중 영상 칩과 카드 스택(JobChip, CardChips, 동시 1개 시 칩 줄 숨김) |
| `src/gui/encode/encode_progress_layout.py` | 미확인 | 직접 1~464 / 표시와 배치 전용. 진행 창 위젯 트리 조립(상단 3버튼 캡슐, 접기/펼치기, 표에서 보기, 요약/진행/결과 3탭)과 진행 창 전용 QSS 생성 |
| `src/gui/encode/encode_progress_panels.py` | 부분 | 직접 1~707 / 진행 창 전체 속도/완료분 절약 패널(TotalsPanel)과 결과 목록(ResultList). 상태 칩 고정 순서, 행별 조작 버튼(비교, 재시도, 급증 그대로 교체, 포기, 폐기, 위치 열기, 휴지통), 폐기 상세 펼침 유지 |
| `src/gui/encode/encode_progress_state.py` | 부분 | 직접 1~389 / Qt 비의존 진행 집계와 상태 전이. DONE/REPLACE_PENDING만 전체 작업량 인정, 단조 위치/진행률 유지, 활성 시계 기반 남은 시간/속도, 개별 중지 실행 범위 제외, 본 인코딩 maxrate 갱신 |
| `src/gui/encode/encode_progress_window.py` | 부분 | 직접 1~809 / 비모달 인코딩 진행 창(닫기는 숨김). 시작 전 브리핑/대기열 제외 반영, 원본 교체/덮어쓰기 재확인, 1초 주기 갱신과 5초 남은 시간 추적 로그, 전체/개별 일시중지와 중지 확인, 완료 시 요약 탭 전환, 완료 행 결과 파일 우선 열기 |
| `src/gui/encode/encode_resume_dialogs.py` | 미확인 | 직접 1~218 / 이어서 인코딩 확인 대화상자(RESUME/LATER/DISCARD/CLEANUP, 닫기/Esc는 LATER, 기록 밖 임시 파일 자동 삭제 안 함)와 교체 포기/결과 폐기/원본 교체 확인 창(모두 기본 취소) |
| `src/gui/encode/encode_summary_brief.py` | 미확인 | 직접 1~408 / 표시와 배치 전용. 요약 탭 시작 전 브리핑 카드(순 절약 타일, 대상/인코더 줄, 변환 우선 시 목적 칩과 급증 상한, 설정 링크 툴팁, 완료 후 한 줄 요약 접기) |
| `src/gui/encode/encode_summary_cards.py` | 미확인 | 직접 1~147 / 표시와 배치 전용. 요약 탭 공용 순 절약 강조 타일(NetSavedTile)과 완료 성적 카드(EncodeResultCard) |
| `src/gui/encode/encode_summary_view.py` | 미확인 | 직접 1~509 / 요약 탭 통합 뷰. 시작 전 브리핑/원본 교체 경고/태그 안내(3방식)/변환 트리, 재개 배치 브리핑 생략, 진행 중 상태 칩/주의 배너, 완료 후 성적 카드/주의 상자 상단 배치와 브리핑 1회 자동 접기 |
| `src/gui/footer_summary.py` | 미확인 | 직접 1~177 / 표시와 집계 전용. 필터 또는 선택이 있을 때만 표시 행과 선택 행의 용량, 길이, 예상 절약, 예상 시간, 분당 절약 툴팁 명세 생성 |
| `src/gui/frame_analysis_skip.py` | 부분 | 직접 1~163 / 화질 분석/여백 감지 건너뜀 사유 5종(예외, 이미 인코딩, HDR, 인터레이스 LRU 4096, 직접 지정) 판정과 자동/수동(강제) 대상 선택, 완료 상태 사유 문구 |
| `src/gui/help/glossary_data.py` | 미확인 | 직접 1~750 / 표시용 용어와 검색어 자료. 키프레임 간격을 최장 시간으로 설명해 파서의 구간 평균과 다름. 결정 18은 검색어에 포함 |
| `src/gui/help/glossary_view.py` | 미확인 | 직접 1~100 / 검색은 분류와 대소문자 무시 부분 일치를 함께 적용. 설명, 예시, 값, 숨은 검색어를 설정값 치환 전에 검색하고 결과는 정의 순으로 표시 |
| `src/gui/help/help_blocks.py` | 미확인 | 직접 1~160 / 표시와 배치 전용. Qt 리치 텍스트 제약을 표와 공백으로 보완. 단축키가 비었으면 이름만 표시 |
| `src/gui/help/help_concepts_cost.py` | 부분 | 직접 1~424 / 표시용 용량과 시간 예시. 영상 외 용량 고정, 비트레이트 상한과 키프레임 비용 설명. 재생 시간 기준의 대용량 예외가 예시 판정식에서 빠짐 |
| `src/gui/help/help_concepts_example.py` | 미확인 | 직접 1~80 / 도움말 계산 예시 전용. 현재 원본 최적 비트레이트의 3배인 4K 60fps H.264 표본을 구성. 두 상한이 같으면 레벨 상한으로 표기 |
| `src/gui/help/help_concepts_page.py` | 부분 | 직접 1~488 / 표시용 판정 원리 9개 절 조립. 화질 기준값과 예상 출력의 환산, 원본과 출력 비율을 구분. 30은 실측 끝값으로 안내 |
| `src/gui/help/help_concepts_rules.py` | 부분 | 직접 1~362 / 표시용 판정 순서, 축소 비교와 여백 우선순위, 내부 상수 설명. 5b, 6a, 결정 33이 본문에 노출 |
| `src/gui/help/help_dialog.py` | 미확인 | 직접 1~250 / 설정과 단축키 사본으로 비모달 도움말 갱신. 허용 밖 탭은 첫 탭으로 복귀. 링크 열기 차단. 숨은 동안 앵커 이동 보류 |
| `src/gui/help/help_guide_pages.py` | 미확인 | 직접 1~429 / 표시용 작업 흐름, 되돌리기 범위, 예외 규칙 안내. 허용 문법은 코어에서 조회하고 단축키 표는 미리 보기와 전후 비교 등 창 전용 그룹만 표시 |
| `src/gui/logging_bridge.py` | 미확인 | 직접 1~85 / 표준 logging 레코드를 weakref 기반 QObject 시그널로 GUI 메인 스레드에 전달하고 창 종료 후 파괴된 QObject의 RuntimeError 무시 |
| `src/gui/main_window.py` | 확인됨 | 직접 1~929 / 메인 창 조합과 이벤트 라우팅. 시작 0ms 복원/인코딩 재개/포커스와 1000ms 설정 사전 생성, 화질 분석/일반 분석/인코딩 배타 잠금, Esc 취소, 다중 폴더 교체 확인, 드롭 전환/추가, 종료 승인 위임 |
| `src/gui/media_stage.py` | 미확인 | 직접 1~92 / 표시와 배치 전용. 미리 보기와 전후 비교 공용 영상 뒤 배경 색(검정/회색/흰색 순환) 팔레트 변환과 1 장치 픽셀 바깥 경계 점선 계산 |
| `src/gui/menus/dynamic_menus.py` | 미확인 | 직접 1~89 / 잠긴 열과 마지막 표시 열은 끌 수 없음. 단일 현재 폴더와 작업 중 최근 폴더 선택을 막고 복수 루트에서는 개별 전환 허용 |
| `src/gui/menus/manual_target_menu.py` | 미확인 | 직접 1~403 / 예외와 HDR은 지정 대상에서 제외하고 선택이 있으면 자동 해제 허용. 규격은 활성 화면 기준으로 하나라도 의미 있게 줄어야 활성. 해당 행 모두 같은 값일 때 체크 |
| `src/gui/menus/menu_analysis.py` | 미확인 | 직접 1~168 / 분석 메뉴 조립. 빠른 분석, 정밀 분석, 화질 분석 중 기본 모드는 단일 선택. 화질과 여백은 선택과 전체 명령을 분리하며 중단은 처음에 비활성 |
| `src/gui/menus/menu_bar.py` | 미확인 | 직접 1~461 / 작업, 선택, 이력과 메뉴 상태 동기화. 화질 분석과 여백 감지는 서로 잠금. 인코더 시험 대기는 창 소유 타이머로 재확인하고 시작 상태를 헤더에도 전달 |
| `src/gui/menus/menu_base.py` | 미확인 | 직접 1~74 / 메뉴 공용 연결. 창 소유 액션을 명령 ID로 등록해 단축키와 공유. 하위 메뉴까지 툴팁을 켜고 아이콘 갱신 대상 등록 |
| `src/gui/menus/menu_callbacks.py` | 미확인 | 직접 1~169 / 콜백 계약과 표 명령 처리. 유휴 필수 명령은 작업 중 차단. 반환값 없음은 상태 유지, 성공 시 마지막 누락 안내를 덧붙일 수 있고 임시 연결은 항상 해제 |
| `src/gui/menus/menu_edit.py` | 미확인 | 직접 1~153 / 편집 메뉴 조립. 편집 되돌리기와 다중 선택 복원은 별개 명령. 판별 기준 조정과 단축키 설정은 액션만 만들고 메뉴에는 넣지 않음 |
| `src/gui/menus/menu_encode.py` | 미확인 | 직접 1~72 / 시작 전과 진행 중 창 열기를 한 명령으로 연결. StartState의 활성 여부와 사유 반영. 인코딩 설정은 메뉴에 추가하지 않고 명령만 등록 |
| `src/gui/menus/menu_file.py` | 미확인 | 직접 1~193 / 파일 메뉴 연결. 작업 폴더 교체와 추가 구분. 최근 목록 비우기는 창 소유로 유지. 일반 설정, 미리 보기 설정, 데이터 정리 명령 분리 |
| `src/gui/menus/menu_selection.py` | 미확인 | 직접 1~157 / 지정과 제외는 같은 콜백에 다른 값을 전달. 해상도와 보간 메뉴는 열 때 갱신. 모두 해제는 두 메뉴 밖에 배치하고 작업 중 잠금 사유 우선 |
| `src/gui/menus/menu_view.py` | 미확인 | 직접 1~198 / 보기 메뉴 조립. 테마와 열 프리셋은 각각 단일 선택. 현재 프리셋 복원과 전체 열 초기화 구별. 작업 기록 액션은 도움말 메뉴에서 사용 |
| `src/gui/menus/scale_algorithm_menu.py` | 미확인 | 직접 1~113 / 보간 지정이 모두 같으면 해당 값만 체크. 모두 미지정이면 자동, 혼합이면 체크 없음. 선택이 없으면 모든 항목 비활성 |
| `src/gui/preview/choice_menu.py` | 미확인 | 직접 1~338 / 표시와 배치 전용. 최대 8행 스크롤 단일 선택 드롭다운 메뉴(키보드/휠 탐색과 선택 막대 그리기) |
| `src/gui/preview/crop_actions.py` | 미확인 | 직접 1~75 / 표시와 배치 전용. 여백 편집 HUD의 자동 감지로 되돌리기, 전체 화면 유지 아이콘 버튼 묶음 |
| `src/gui/preview/crop_edit.py` | 부분 | 직접 1~264 / 수동 여백 편집 순수 계산. 8방향 손잡이 8px, 창 테두리 8px/편집 여백 20px, 최소 32px, 짝수 내림 정렬, 종횡비 미고정, 20단계 되돌리기 스택 |
| `src/gui/preview/crop_edit_session.py` | 미확인 | 직접 1~289 / 영상 위젯 마우스 끌기 편집 세션과 우클릭 메뉴. 영상 변경 시 되돌리기 초기화, 확인 보류 영역 표시 분리, 끌기 완료 시 저장 요청, Esc 끌기 취소 |
| `src/gui/preview/crop_hud.py` | 미확인 | 직접 1~108 / 표시와 배치 전용. 비활성 투명 도구 창으로 유지 영역 크기와 되돌리기/전체 유지 버튼을 영상 상단 가운데에 배치 |
| `src/gui/preview/crop_overlay.py` | 미확인 | 직접 1~345 / 표시와 배치 전용. 입력 통과 투명 도구 창으로 잘릴 여백 사선/경고색, 유지 영역 테두리/8손잡이/크기 라벨, HUD 회피 잘림 알약 표시 |
| `src/gui/preview/crop_resize_guard.py` | 부분 | 직접 1~103 / Windows WM_NCHITTEST 판정. 여백 편집 중 영상 영역과 유지 영역 손잡이 띠 안의 누름을 HTCLIENT로 돌려 창 크기 조절 가로채기 방지 |
| `src/gui/preview/preview_bindings.py` | 미확인 | 직접 1~62 / 미리 보기 창 생성용 콜백 묶음 값 객체(PlaybackEnvironment, WindowPresentation, PreviewPolicy) 정의 |
| `src/gui/preview/preview_controller.py` | 부분 | 직접 1~604 / 미리 보기 컨트롤러. 500건 인메모리 LRU 위치 기억, 앱 범위 항상 위 소유 창 전환과 메인 창 최소화/복원 연동, 표 포커스/비교 모드/설정 팝업 동기화 |
| `src/gui/preview/preview_crop_editor.py` | 미확인 | 직접 1~302 / 여백 편집 수명 조율. 일반 모드에서 크기만 알면 편집 허용, 편집 중 20px 여백 적용, Esc 끌기 취소/Ctrl+Z 되돌리기, 자동 감지 복귀와 전체 화면 유지 저장 연동 |
| `src/gui/preview/preview_info_items.py` | 미확인 | 직접 1~216 / 표시 전용. 표 열 정의와 재생기 스냅샷으로 미리 보기 정보 항목 이름, 값, 상태 색 생성 |
| `src/gui/preview/preview_info_presenter.py` | 미확인 | 직접 1~206 / 정보 표시 오버레이와 토스트 조율. 비교 모드 숨김, 250ms 주기 갱신, 최근 1초 실측 FPS 계산, 끔/요약/상세 순환과 위치/크기 비율 저장 |
| `src/gui/preview/preview_keys.py` | 미확인 | 직접 1~404 / 미리 보기 키 라우터와 재생 명령. 팝업/모달/텍스트 입력 시 차단, Space/Esc(Shift 제외) 닫기, 끝 1프레임 안쪽 제한, FPS 표 -> 메타 -> 30fps 순, 피드백 1200ms |
| `src/gui/preview/preview_modes.py` | 미확인 | 직접 1~465 / 일반/비교 모드 전환과 오디오/배속 동기화. 비교 뷰 지연 생성 시 QOpenGLWidget 합성 hideEvent 보호, 하단 바/정보 표시/전체화면/항상 위 연동 |
| `src/gui/preview/preview_playback.py` | 확인됨 | A16 |
| `src/gui/preview/preview_settings_panel.py` | 미확인 | 직접 1~428 / 미리 보기 설정 패널과 팝업. 구간 이동, 배경 색, 영상 테두리, 확대 표시 방식, 정보 표시 항목/순서/크기/위치 초기화 UI와 즉시 저장 |
| `src/gui/preview/preview_window_owner.py` | 미확인 | 직접 1~123 / 미리 보기 창 소유자 전환과 보호. 소유 창 소멸 직전 부모 해제, 전환 중 숨김 보호, 숨김 후 가시 소유 창 올리기(종료 시 억제) |
| `src/gui/preview/shortcut_guide_popover.py` | 미확인 | 직접 1~309 / 표시와 배치 전용. 호버 120ms 열림/260ms 닫힘 2열 키캡 단축키 안내 버튼과 팝오버 |
| `src/gui/preview/stage.py` | 미확인 | 직접 1~90 / 표시와 배치 전용. QVideoWidget을 영상비로 가운데 배치하고 바깥 배경 색과 영상 경계 점선을 그리는 무대 위젯 |
| `src/gui/preview/track_slider.py` | 미확인 | 직접 1~78 / 표시와 배치 전용. 트랙 클릭 시 누른 지점으로 즉시 이동하고 끌기를 이어 가는 공용 슬라이더 |
| `src/gui/preview/video_preview_controls.py` | 미확인 | 직접 1~555 / 공용 하단 재생 바. 재생/프레임 이동/시크/배속/볼륨/음소거/비교/여백/설정/핀/전체화면/단축키 안내와 비교 모드 밀리초 표기 전환 |
| `src/gui/preview/video_preview_overlay.py` | 미확인 | 직접 1~386 / 표시와 배치 전용. 투명 도구 창 기반 정보 표시(드래그 이동, 가장자리 상자 크기 조절, 휠 글자 크기)와 2500ms 토스트 |
| `src/gui/preview/video_preview_window.py` | 부분 | 직접 1~824 / 일반/비교 통합 미리 보기 창. 위치 기억 0.5초 미만/끝 1초 이내/EndOfMedia 삭제, 최소화/자발 숨김 일시중지와 명시 숨김 정리, 창 열기/숨김 시 여백 편집 초기화, WM_NCHITTEST 보호 |
| `src/gui/settings/base_bitrate_unit.py` | 미확인 | 직접 1~424 / 기준 영상 목표 비트레이트의 코덱 중립 저장과 기준 코덱 단위 표시 환산(50kbps 단계, 위쪽 반올림, 왕복 보정 안내) 및 구역 헤더 요약 갱신 |
| `src/gui/settings/baseline_bitrate_link.py` | 미확인 | 직접 1~373 / 화질 기준값(0.25 눈금)과 표시 전용 예상 출력 비트레이트 양방향 동기화. 증감은 CQ 눈금(부호 반전), 직접 입력은 확정 시 반영하며 인코더 변경 시 허용 범위 안내 |
| `src/gui/settings/bitrate_explainer.py` | 미확인 | 직접 1~433 / 표시와 배치 전용. 품질 척도, 코덱 환산 목표 비트레이트, 인코더 출력 3체계 해설 상자(explain_content)와 목적별 입력칸 포커스 이동 안내(IntentGuide) |
| `src/gui/settings/collapsible_section.py` | 미확인 | 직접 1~200 / 표시와 배치 전용. 클릭과 Space/Enter(토글 키 자동 반복 무시)로 접고 펼치는 아코디언 섹션과 헤더 요약 문장 위젯 |
| `src/gui/settings/criteria_tuner_panel.py` | 미확인 | 직접 1~660 / 판별 기준 범주 페이지. 6개 튜너 슬라이더(120ms 디바운스, 직접 확정/초기화 즉시 반영)와 기준점/고급 카드, 비트레이트 연동, 작업 중 잠금 소유 |
| `src/gui/settings/diagnostics_card.py` | 확인됨 | 직접 1~131 / 일반 고급 설정 진단 카드. 개발자 모드(다음 실행 적용, 멈춤 감시 안내), 인코딩 진행 기록 보존 토글, 진단 폴더 열기/보고서 만들기 아이콘 버튼 조립 |
| `src/gui/settings/execution_ffmpeg_probe.py` | 미확인 | 직접 1~131 / FFmpeg 상태 확인 비동기 QThread 로더와 (probe, path) 공유 캐시. 세대 번호로 최신 결과만 반영, 예외 시 사용 불가 결과 반환, _LIVE_THREADS로 수거 방지 |
| `src/gui/settings/execution_sections.py` | 미확인 | 직접 1~841 / 인코딩 범주 페이지. 가시화/경로 변경 시 FFmpeg 배경 확인(불가 시 고급 설정 펼침), 시험 실패 인코더 제외(현재 선택 유지), 코덱 변경 시 추천 배속 자동 반영, 결과 처리별 행 숨김과 덮어쓰기 경고, 태그 이름 검증 실패 시 이전 정상 값 유지 |
| `src/gui/settings/execution_status.py` | 미확인 | 직접 1~133 / FFmpeg 상태 배지(사용 가능/VMAF 지원 여부/버전 미확인/오류)와 목표 인코더 사용 가능 상태 줄, 시험 실패 인코더 제외 선택지(현재 선택 유지) 순수 계산 |
| `src/gui/settings/execution_texts.py` | 미확인 | 직접 1~226 / 표시용 문구 전용. 인코딩 탭 툴팁/선택지 상수와 encoder_specs 계열 표 기반 출력 형식 설명 생성(build_container_desc) |
| `src/gui/settings/resolution_pair_editor.py` | 미확인 | 직접 1~191 / 기준 영상 해상도 너비/높이 한 줄 복합 입력과 숨김 높이 캐리어 행. 두 키 분리 저장을 유지하며 변경/기본값 비교/복원을 한 행으로 묶음 |
| `src/gui/settings/setting_controls.py` | 미확인 | 직접 1~220 / 표시와 배치 전용. 비포커스 휠 차단 슬라이더/실수 스핀/콤보박스, 스크롤 페이지 셸, 도움말/복원 버튼 빌더와 툴팁 포맷터 |
| `src/gui/settings/setting_row.py` | 미확인 | 직접 1~593 / 단일 설정 행 위젯과 데이터클래스 메타데이터(기본값/bounds) 기반 정수/실수/퍼센트(x100)/텍스트/콤보 생성기. 좁은 폭 제목 쌓기, 기본값 비교와 복원 버튼 표시 |
| `src/gui/settings/settings_advanced_cards.py` | 미확인 | 직접 1~684 / 표시와 배치 전용. 표 서식, 보간 방식, 최대 해상도 기준, 화질/여백 기준, 비트레이트 기준점, 판별 여유, 코덱 가중치, 스케일링 카드 조립 |
| `src/gui/settings/settings_dialog.py` | 부분 | 직접 1~766 / 5범주 통합 설정 대화상자. 자동 저장(유효 작업 폴더만 저장), 전체 초기화 확인(작업 폴더/최근 목록 유지), 실행 중 개발자 모드 변경 로그 격리, 앱 범위 항상 위 소유자 전환, 되돌리기/다시 실행/F1 액션, 좁은 폭 자동 아이콘 레일 |
| `src/gui/settings/settings_field_bindings.py` | 미확인 | 직접 1~139 / 계층 설정 키와 ClassifierConfig 섹션 필드 간 읽기/쓰기 매핑. 실수 4자리 반올림, settingScale 퍼센트 변환, 빈 문자열 필드는 기본값으로 복원 |
| `src/gui/settings/settings_group_card.py` | 미확인 | 직접 1~141 / 표시와 배치 전용. 아이콘, 제목, 부제, 사용 가이드 앵커 도움말 버튼과 첫/마지막 행 스타일 속성을 관리하는 그룹 카드 컨테이너 |
| `src/gui/settings/settings_nav.py` | 미확인 | 직접 1~370 / 표시와 배치 전용. 5범주 + 검색 전체 결과 좌측 사이드바, 620px 미만 자동 아이콘 레일과 수동 접기, 검색 일치 개수 배지 |
| `src/gui/settings/settings_pages.py` | 미확인 | 직접 1~318 / 5범주 페이지와 전체 결과 페이지 조립, 행/카드/접힘 구역/스크롤 영역 매핑, 검색 색인(제목, 설명, 카드명, 범주명) 수집 소유 |
| `src/gui/settings/settings_scroll_memory.py` | 미확인 | 직접 1~102 / 설정 대화상자 범주별 세로 스크롤 위치 실행 중 기억/복원. 닫기/전환 시 기록, 열기/진입 시 현재 범위로 보정, 배치 전 0 덮어쓰기 방지 |
| `src/gui/settings/settings_search.py` | 미확인 | 직접 1~42 / Qt 비의존 설정 검색 순수 규칙. 앞뒤 공백 제거/소문자 부분 일치 필터링과 범주별 일치 개수 집계 |
| `src/gui/settings/settings_search_controller.py` | 미확인 | 직접 1~168 / 통합 검색 화면 반영 조율자. 정책 숨김 행(forced_hidden) 제외, 일치 없는 카드/범주 숨김, 접힌 고급 구역 자동 펼침 및 검색 해제 시 원래 범주/접힘 상태 복원 |
| `src/gui/settings/settings_search_view.py` | 미확인 | 직접 1~112 / 표시와 배치 전용. 통합 검색 전체 결과 목록 페이지와 항목/단축키 클릭 이동 시그널 |
| `src/gui/settings/settings_sections.py` | 미확인 | 직접 1~319 / 일반(테마, 작업 폴더, 용량 단위, 파일명 정렬, 표 서식, 진단)과 해상도 및 분석 페이지 카드/행 조립 |
| `src/gui/settings/shortcut_row.py` | 미확인 | 직접 1~259 / 단축키 캡처 버튼(ShortcutOverride 가로채기, 수식키 단독 무시, Enter -> Return 정규화, 포커스 이탈/외부 클릭 취소)과 명령 행(해제/복원 슬롯 유지) |
| `src/gui/settings/shortcuts_panel.py` | 미확인 | 직접 1~305 / 단축키 설정 탭. 중복 확인 대화상자(기본 No, 승인 시 기존 명령 해제), 개별/전체 초기화 확인, 그룹/명령/키 검색 필터링과 최소 오버라이드 발신 |
| `src/gui/settings/tuner_slider_row.py` | 미확인 | 직접 1~365 / 슬라이더-스핀박스 연동 튜너 행. 선택 적용 체크박스(끄면 0 반환, 직전 활성값 기억), 드래그 중 디바운스/릴리스 및 스핀 변경 즉시 커밋, 실시간 기준 예시 갱신 |
| `src/gui/shared_file_handle.py` | 확인됨 | A16 |
| `src/gui/shortcut_keys.py` | 미확인 | 직접 1~56 / 키 이벤트에서 Shift 기호(=/+, -/_)와 Shift+Space(넘패드/그룹 전환 무시) 단축키 후보를 정규화해 설정 단축키와 비교(빈 설정 불일치) |
| `src/gui/styles/icons.py` | 미확인 | 직접 1~351 / 픽스맵은 이름, 색, 크기, 여백, 선 굵기별 재사용. QSS는 번들 내용이 다르거나 없을 때 사용자 캐시에 지연 생성. 캐시 입출력 오류는 기존 번들 또는 빈 경로 반환 |
| `src/gui/table/cell_background.py` | 미확인 | 직접 1~53 / 표시 전용. 인코딩 진행/일시중지 등 행 강조 배경 위에 글자색 6%를 섞어 호버색을 만들고, 선택 셀은 기본 선택색 유지 |
| `src/gui/table/column_filter_popover.py` | 미확인 | 직접 1~482 / 열 데이터 타입별 동적 필터 팝오버(체크리스트, 수치 범위/구간 버킷/미측정 모드 4종, 문자열 4모드). 250ms 디바운스와 닫기 시 미반영 입력 즉시 확정, 헤더 섹션 앵커 추적 |
| `src/gui/table/column_filter_values.py` | 미확인 | 직접 1~196 / 열 필터 선택 값 유효성 정리. 예전 표기(`-` -> `전체`) 이관, 닫힌 값 집합과 현재 설정 수치 버킷 키 밖의 값 제거(수치 범위/미측정 조건은 유지), 잘라내기 꺼짐 시 전체 화면 유지 값 제거 |
| `src/gui/table/column_filters.py` | 미확인 | 직접 1~215 / 열 데이터 타입(ENUM/CATEGORY/NUMBER/TEXT), ColumnSpec, ColumnFilterRule 일치 판정과 요약 문구, 저장 스냅샷 변환(선택 값 정렬) |
| `src/gui/table/column_history.py` | 미확인 | 직접 1~92 / 헤더 마우스 조작과 열 메뉴 명령을 단일 되돌리기 단위로 기록(표시 -> 순서 -> 너비 순 라벨 판정). 임시 보기 중에는 화면만 바꾸고 기록 중단 |
| `src/gui/table/column_layout_state.py` | 미확인 | 직접 1~236 / 열 순서, 폭, 숨김을 ColumnId 키 JSON v2로 직렬화/복원. 알 수 없는 키 무시, 숨긴 열 폭 보존, 프리셋 저장은 폭 0 기록, 복원 시 이름 열 마지막 적용과 정렬 초기화 선택 |
| `src/gui/table/column_presets.py` | 미확인 | 직접 1~194 / 5종 열 프리셋(기본, 화질, 사양, 인코딩, 전체)의 표시 열과 전체 순서 정의. 프리셋별 사용자 배치는 순서와 표시만 저장(공용 폭 유지)하고 기본 배치와 같으면 사용자 배치 키 삭제 |
| `src/gui/table/column_sizing.py` | 미확인 | 직접 1~428 / 기본 열 순서/숨김/최소 폭, 표본 400행과 배지/아이콘/알약 폭 기반 내용 폭 계산(파일명 열 104~360px), 1회 열 너비 맞춤, 좁게 보기(행 높이 32/26px, 셀 여백 24/16px) 적용 |
| `src/gui/table/delegates.py` | 미확인 | 직접 1~658 / 표시 전용. 채운 알약, 색 점, 일반 글자, 테두리 칩, 왼쪽 아이콘, 활성 화면 알약, 말줄임 없는 파일명+진행 행 왼쪽 4px 띠 델리게이트와 검색어 강조 연동 |
| `src/gui/table/filter_checklist_widget.py` | 미확인 | 직접 1~199 / 표시와 입력 전용. 필터 팝오버 내 항목 검색, 표시 항목 기준 모두 선택/해제, 선택 개수 라벨을 제공하는 다중 체크리스트 |
| `src/gui/table/filter_header_view.py` | 미확인 | 직접 1~506 / 줄바꿈 중앙 정렬 헤더와 호버 시 우하단 반투명 필터 버튼, 비호버 활성 필터 우상단 점과 하단 강조 막대 렌더링. 리사이즈 그립 우선, 헤더 편집 시작/종료 시그널 발행 |
| `src/gui/table/frame_analysis_cells.py` | 미확인 | 직접 1~214 / 이름/활성 화면 셀의 확인, 여백 확인 필요, 구간별 여백 차이, 사용자 지정, 전체 화면 유지 아이콘/배경/접근성 이름/툴팁 판정(여백 확인 필요가 구간별 차이보다 우선) |
| `src/gui/table/frame_analysis_columns.py` | 미확인 | 직접 1~823 / 화질 분석 3열(활성 화면, 축소 후보, 측정 지표) 문구, 정렬 순위, 필터 값(여백 확인 필요 중복 포함과 구간별 차이 특수 항목), 툴팁, 잘라내기 꺼짐 취소선/흐림 및 캐시 스냅샷 반영 |
| `src/gui/table/group_header_delegate.py` | 미확인 | 직접 1~126 / 표시 전용. 그룹 머리글 행의 접기/펼치기 화살표와 굵은 이름 렌더링(선택/포커스 배경 제거)과 영상 행의 파일명 델리게이트 위임 |
| `src/gui/table/group_row_state.py` | 미확인 | 직접 1~304 / Qt 비의존 그룹 구성, 표시 행 색인, 예상 절약 합계, 접힘 상태와 지연 복원 예약 소유. 접힘 저장 상한 적용과 데이터 변경 시 합계 차분 갱신 |
| `src/gui/table/numeric_buckets.py` | 미확인 | 직접 1~459 / 수치형 열 11종의 도메인 구간 버킷 정의와 설정 연동 동적 생성(해상도 17구간, FPS, 재생 시간, 용량, 비트레이트, 비율, 키프레임, 절약/분당 절약) 및 설정 키 LRU 캐시 |
| `src/gui/table/planned_commands.py` | 미확인 | 직접 1~51 / 영상별 예정 FFmpeg 명령 행별 캐시. 보간 방식은 영상별 지정 공급자 우선(없으면 전역 설정)으로 계산하고 결과(None 포함) 재사용 |
| `src/gui/table/proxy_model.py` | 미확인 | 직접 1~388 / 임시 배치 경로 범위, 검색어, 여백 칩 필터(OR + 확인 행 고정), 열 필터(AND) 프록시. 정렬은 원본 모델에 위임하고 설정 변경 시 낡은 필터 값 정리, 재평가 묶음 시그널 발행 |
| `src/gui/table/reanalysis_blur_delegate.py` | 미확인 | 직접 1~336 / 재분석 필요 행(이전 형식, 키프레임 미측정)의 5개 파생 열 오프스크린 축소/확대 블러(배율 0.32, 불투명도 0.75)와 행 호버 추적기(호버 시 블러 해제), 표 전체 델리게이트 설치 |
| `src/gui/table/row_spans.py` | 미확인 | 직접 1~29 / 행 번호 집합을 정렬해 연속 구간 `(첫 행, 끝 행)` 목록으로 묶는 공용 도우미 |
| `src/gui/table/table_actions.py` | 확인됨 | A16 |
| `src/gui/table/table_cell_tooltips.py` | 미확인 | 직접 1~218 / 파일명 제외 각 열의 영상 맞춤 툴팁, 원본 보존 참고값 안내, 재분석 블러 사유, 예정 FFmpeg 인자 줄과 전체 명령줄 툴팁 생성 |
| `src/gui/table/table_cell_visuals.py` | 미확인 | 직접 1~313 / 표 모델의 배지, 글자색, 단일/겹침 아이콘, 글꼴(취소선 포함), 배경, 왼쪽 띠, 툴팁 해석과 색/아이콘/글꼴 캐시 소유 |
| `src/gui/table/table_clear_all_hook.py` | 미확인 | 직접 1~55 / 표 우클릭 메뉴의 직접 지정 모두 해제 콜백과 표시 단축키를 뷰별 WeakKeyDictionary로 보관 |
| `src/gui/table/table_column_formats.py` | 미확인 | 직접 1~248 / 표시 문자열, 배지 색, 회전/키프레임/완료 아이콘, 출력 해상도 필터/정렬(크기 -> 전체), 인코딩 상태 배지/글자색 순수 포맷 |
| `src/gui/table/table_column_resize.py` | 미확인 | 직접 1~20 / 표시와 배치 전용. 헤더 마지막 열 자동 늘림 해제, 모든 열 Interactive 모드와 초기 폭 일괄 설정 |
| `src/gui/table/table_column_styles.py` | 미확인 | 직접 1~79 / 표시 전용. 키프레임, 예상 용량, 부호 있는 절약/분당 절약, 예상 시간, 출력 해상도의 전경색과 폰트 굵기 규칙 |
| `src/gui/table/table_column_widths.py` | 미확인 | 직접 1~255 / 열 폭 상태, 숨긴 열 폭 기억/복원, 0ms 지연 내용 폭 재계산, 사용자 조절 열 보호, 이름 열 뷰포트 자동 채움과 열 초기화 소유 |
| `src/gui/table/table_columns.py` | 미확인 | 직접 1~593 / 28개 열의 단일 스키마(TableColumnDef), 헤더/툴팁/정렬/필터/배지/스타일 매핑, 인코딩 상태 정렬 순위(문제/진행 -> 완료/폐기 -> 대상 -> 빈칸) 정의 |
| `src/gui/table/table_command_actions.py` | 미확인 | 직접 1~79 / 선택 영상의 예정 FFmpeg 명령줄 중복 제거 복사(복사할 명령 없으면 클립보드 미변경)와 최상위 창 하단 상태 줄 건수 안내 |
| `src/gui/table/table_context_menu.py` | 미확인 | 직접 1~433 / 헤더 우클릭(열 필터, 파일명/마지막 열 잠금 열 표시 토글, 정렬/열 초기화 + 편집 묶음)과 행 우클릭(재생, 비교, 화질/여백 분석, 탐색기, 복사 3종, 예외 제거, 인코딩 지정/제외, 해상도/보간 지정, 모두 해제, VR 보호, 잘라내기 제외 + 작업 중 잠금) |
| `src/gui/table/table_display_values.py` | 미확인 | 직접 1~83 / Qt 비의존 셀 표시 값(재평가 전 임시 출력 해상도 반영), 글자색 해석, None 우선과 자연 정렬 토큰 타입 안전 정렬 키 생성 |
| `src/gui/table/table_drag.py` | 부분 | 직접 1~160 / 선택 행의 실존 로컬 파일 중복 제거 추출, CopyAction 전용(이동 금지) 외부 file:// 드래그, 이미 선택된 행의 지연 단일 선택 전환 |
| `src/gui/table/table_empty_overlay.py` | 미확인 | 직접 1~197 / 표시와 배치 전용. 데이터 없음(3단계 안내 카드 + 분할 분석 버튼)과 필터 결과 없음(필터 초기화 버튼) 빈 상태 오버레이 |
| `src/gui/table/table_encode_labels.py` | 미확인 | 직접 1~141 / 인코딩 상태 표기 우선순위(배치 상태 -> 이전 폐기 -> 대상 -> 빈칸), 행 강조 색(진행/일시중지), 정렬 순위, 변경 행 연속 구간 계산 |
| `src/gui/table/table_grouping.py` | 미확인 | 직접 1~772 / 필터 프록시 위 그룹 머리글 프록시(폴더와 범주형 열 묶기, 합계/접힘, 선택 불가, 레이아웃 변경 위임), 머리글 병합 동기화, 키보드/포커스 그룹 행 건너뛰기와 맨 위/가장 가까운 영상 행 탐색 |
| `src/gui/table/table_grouping_coordinator.py` | 미확인 | 직접 1~175 / 행 묶기 드롭다운, 그룹 프록시, 저장 상태(키별 접힘 목록) 동기화. 임시 보기 중 저장 차단, 폴더 전환 시 접힘 초기화, 메뉴 열기 직전 지연 그룹 수 집계 |
| `src/gui/table/table_model.py` | 미확인 | 직접 1~782 / 28열 VideoTableModel. 동일 폴더/파일명 제자리 갱신과 레이아웃 변경 재정렬, 화질 분석/인코딩 배치/예정 명령/임시 출력 해상도 반영, 필터 값 집계와 역할별 데이터 제공 |
| `src/gui/table/table_overlay_layout.py` | 미확인 | 직접 1~96 / 표시와 배치 전용. 빈 상태 오버레이와 뷰포트/헤더 가로 끝 페이드 오버레이 생성, 뷰포트 리사이즈/스크롤 기하 동기화 |
| `src/gui/table/table_relayout.py` | 미확인 | 직접 1~143 / 그룹 프록시 재정렬과 필터 재평가 묶음 시 모델 초기화 대신 파일명/그룹명 기반 영구 인덱스 이전(layoutChanged)으로 선택과 포커스 보존 |
| `src/gui/table/table_row_store.py` | 미확인 | 직접 1~215 / Qt 비의존 행 순서, 다중 열 안정 정렬(인코딩 상태/활성 화면은 내림차순도 빈칸 마지막), 정렬 키/순위 캐시, 소문자 검색 문자열 생성 소유 |
| `src/gui/table/table_search_highlight.py` | 미확인 | 직접 1~290 / 표시 전용. 뷰의 검색어 속성으로 셀 텍스트 대소문자 무시 일치 구간 강조, 아이콘 왼쪽 배치와 기본 열 검색 강조 델리게이트 |
| `src/gui/table/table_selection_keeper.py` | 부분 | 직접 1~268 / 다중 선택(2개 이상) 되돌리기/다시 실행 스택(SelectionHistory), 모델 초기화 전후 파일명 기반 선택/포커스 유지(SelectionKeeper), 시작/폴더 전환 예약 선택 복원(PendingSelectionRestore) |
| `src/gui/table/table_state_sync.py` | 미확인 | 직접 1~103 / 열 필터와 다중 정렬 스택의 열 ID 키 스냅샷 변환, 복원 시 낡은 선택 값 정리와 변경분 반환, 주 정렬 헤더 화살표 신호 없는 복원 |
| `src/gui/table/table_tooltips.py` | 미확인 | 직접 1~212 / 분당 절약/예상 시간 헤더 툴팁, 출력 해상도 셀 툴팁(여백 잘라내기/축소/건너뜀 사유), 파일명 셀 종합 행 툴팁(직접 지정 보간 방식 포함) 생성 |
| `src/gui/table/table_top_restore.py` | 미확인 | 직접 1~150 / 저장한 맨 위 영상 행을 재구성마다 세로 스크롤만 옮겨 재고정(가로 스크롤 유지). 사용자 스크롤/탐색 키/폴더 비움/5000ms 정착 후 기준 해제 |
| `src/gui/table/table_value_collection.py` | 미확인 | 직접 1~103 / Qt 비의존 열 필터 팝오버 집계(열거형/범주형 고유 값 수, 특수 항목 수, 수치 최소/최대/미측정 수, 비어 있지 않은 구간 버킷 수) |
| `src/gui/table/table_viewport_restore.py` | 미확인 | 직접 1~194 / 저장한 가로 스크롤 위치(1500ms 대기)와 포커스 행 파일명(5000ms 정착 대기, 선택 미변경) 복원. 포커스 이동 뒤 가로 스크롤 적용, 사용자 조작 시 예약 폐기 |
| `src/gui/table/video_table_view.py` | 확인됨 | 직접 1~786 / 메인 비디오 QTableView. 그룹/필터/원본 모델과 델리게이트/헤더/오버레이 조합, 더블클릭/Enter 재생(10개 이상 확인), 빈 영역 클릭 선택 해제, 외부 드래그, 다중 선택 20단계 복원, 헤더/행 컨텍스트 메뉴, 필터 팝오버 단일 유지 |
| `src/gui/theme.py` | 부분 | 직접 1~326 / ThemeManager 싱글톤(system/dark/light)과 OS 테마 감지(Qt styleHints -> Windows 레지스트리 -> 기본 다크), 네이티브 팔레트, Windows DWM 제목 표시줄 동기화, 메뉴 체크 그림 갱신 |
| `src/gui/widgets/analyze_mode_popup.py` | 미확인 | 직접 1~309 / 분할 분석 버튼 모드 선택 팝업(빠른/정밀/화질)과 화질 분석 측정 대상 8단계 슬라이더(전체, 480p~4K 이상). 화질 선택 시 팝업 유지 후 슬라이더 펼침, 모드별 예상 문구 표시 |
| `src/gui/widgets/bento_dashboard.py` | 미확인 | 직접 1~445 / 상단 4개 핵심 지표 카드 대시보드(인코딩 대상, 예상 순 용량 절약, 인코딩 예상 시간, 제외된 과화질). 재계산 중 배지/흐림(0.55), 음수 절약 증가 표기, 휠/드래그 가로 스크롤 |
| `src/gui/widgets/collapsible_top_area.py` | 미확인 | 직접 1~339 / 상단 영역 접기/펼치기 전환 위젯. 접힌 줄에 펼치기 버튼/폴더 요약/영역 탭 표시, 접힌 상태에서 탭 클릭 시 해당 영역을 테이블 위 플로팅 팝업으로 열고 닫히면 원래 자리 복원 |
| `src/gui/widgets/custom_spinbox.py` | 미확인 | 직접 1~476 / 커스텀 정수 스핀(lenient_input, 대체 스텝 핸들러, 포커스 휠 옵션)과 빈 값(None) 지원 실수 스핀(default_anchor, C 로케일, Up/Down/PageUp/Down 10배, 연속 증감) |
| `src/gui/widgets/edge_fade_overlay.py` | 미확인 | 직접 1~105 / 표시와 배치 전용. 가로 스크롤 가능 경계에 테마 배경색 다단 그라디언트 페이드(64px)를 그리는 입력 통과 오버레이 |
| `src/gui/widgets/eliding_button.py` | 미확인 | 직접 1~112 / 표시와 배치 전용. 폭에 맞춰 글자를 오른쪽 말줄임하고, 줄었을 때 원본 문구를 툴팁 앞에 덧붙이는 누름 버튼 |
| `src/gui/widgets/eliding_label.py` | 미확인 | 직접 1~89 / 표시와 배치 전용. 오른쪽 말줄임을 직접 그리고 좌클릭 시 clicked 시그널을 내는 라벨(pin_width 지원) |
| `src/gui/widgets/filter_bar.py` | 미확인 | 직접 1~909 / 메인 표 필터 바. 150ms 검색 디바운스(비우면 즉시), 2단계 폭 반응형 접힘(칩 -> 드롭다운), 통합 초기화 개수 배지/툴팁, 여백 칩 0건 자동 해제, 열 프리셋/행 묶기/열 너비 맞춤/좁게 보기 |
| `src/gui/widgets/filter_bar_chips.py` | 미확인 | 직접 1~115 / 표시와 배치 전용. 여백 확인 필요/구간별 여백 차이 필터 칩 명세와 접힌 칩/초기화/행 묶기 공용 개수 배지 위젯 |
| `src/gui/widgets/floating_popup.py` | 미확인 | 직접 1~302 / 마우스 그랩 없는 Tool 팝업 공통 기반. 외부 클릭/Esc/앱 비활성화 닫기, 토글 영역 클릭 소비, 자식 팝업 보호, 호스트 창 이동/크기 추적과 화면+창 교차 경계 보정 |
| `src/gui/widgets/flow_layout.py` | 미확인 | 직접 1~84 / 표시와 배치 전용. 가로 배치 후 폭 초과 시 다음 줄로 넘기는 heightForWidth 흐름 레이아웃 |
| `src/gui/widgets/folder_path_button.py` | 미확인 | 직접 1~213 / 표시와 배치 전용. 작업 폴더 경로를 꺾쇠 구분자와 굵은 리프 폴더로 그리고 폭 부족 시 앞쪽 생략, 다중 루트는 외 N개 표기 |
| `src/gui/widgets/footer_bar.py` | 미확인 | 직접 1~614 / 하단 상태/진행 표시줄. 표시/선택 합계 전환 라벨, 일반/화질/재계산 진행 막대 중재(바쁨/화질 분석 우선, 이전 상태 문구 복원), 소수 1000분율 진행, 인코딩 상태 칩과 작업 기록 버튼 |
| `src/gui/widgets/header_bar.py` | 미확인 | 직접 1~884 / 상단 툴바. 경로 버튼/편집 전환(유효성 검사, 실패 시 입력 보존+오류 안내, Esc 복원), 다중 폴더/탐색기/재귀/예외 규칙 배지, 분할 분석 <-> 중단 인플레이스 전환, 화질 분석 중단 라벨 |
| `src/gui/widgets/header_encode_button.py` | 미확인 | 직접 1~346 / 표시와 배치 전용. 인코딩 상태 배색(준비 완료 강조, 진행/일시중지 채움 막대), 대상 수 알약 배지, 장식 화살표 라벨 |
| `src/gui/widgets/label_value_button.py` | 미확인 | 직접 1~137 / 표시와 배치 전용. 흐린 라벨, 세로 구분선, 현재 값을 한 줄에 담는 메뉴 드롭다운 버튼 |
| `src/gui/widgets/path_autocomplete.py` | 미확인 | 직접 1~628 / 작업 경로 입력 하위 폴더 자동완성. 백그라운드 데몬 스레드 읽기(200개 상한, 자연 정렬, 상위 .., 세미콜론 다중 경로 마지막 항목, 드라이브 루트 보정, IME 조합 대응, 250ms 디바운스) |
| `src/gui/widgets/progress_fill_bar.py` | 미확인 | 직접 1~84 / 표시와 배치 전용. 단색 평면 진행 막대(무한 진행 25% 고정 채움, 채움/빈 트랙 영역별 글자색 클리핑 대비) |
| `src/gui/widgets/row_group_menu.py` | 미확인 | 직접 1~592 / 행 묶기 드롭다운 버튼과 메뉴. 열기 직전 menu_opening 발행, 항목별 그룹 수 알약과 정렬 슬롯, 선택 왼쪽 막대, 없음 시 전체 펼치기/접기 비활성화 |
| `src/gui/window_composition.py` | 부분 | 직접 1~512 / 메인 창 콜백/호스트/단축키/메뉴 조립과 승인된 창 종료의 고정 해제 순서(필터 -> 테마 -> 저장 -> 재동기화/복원/워커/미리 보기/화질/비교/인코딩/재평가/세션 -> 전역 공급자 -> 로그 -> 대화상자) |
| `src/gui/window_layout.py` | 미확인 | 직접 1~779 / 메인 창 위젯 트리 조립, 창 제목 인코딩 [N%] 접두사, 레이아웃/열 프리셋 복원, 외부 로컬 폴더 드롭(Shift/Ctrl 추가 모드), 임시 보기 중 저장 차단 포함한 TableDisplayCoordinator |
| `src/service/analysis_connection.py` | 확인됨 | A15 |
| `src/service/analysis_probe.py` | 확인됨 | 직접 1~863 / 위치 -> 범위 내 이름 -> 같은 크기의 지문 -> ffprobe 순. load_stored_rows는 앞 두 단계만 조회하고 쓰지 않음. 재분석 때 목록은 다시 읽고 측정 판이 맞는 키프레임은 승계 |
| `src/service/analysis_probe_repository.py` | 확인됨 | 직접 1~576 / scope_matches는 폴더 하나라도 일치하면 참. 옛 상대 경로는 끝 구성 요소 비교. CONTENT_UPSERT_SQL은 최신 키프레임을 보호하고 이름과 위치 양쪽 참조가 사라져야 고아 내용 삭제 |
| `src/service/analysis_store.py` | 확인됨 | 직접 1~274 / AnalysisStore는 분석과 작업 기록 연결을 공유하되 clear는 프로빙 자료만 삭제. 기본 저장소는 첫 작업에 연결하고 편의 함수는 finally에서 닫음 |
| `src/service/analysis_store_schema.py` | 확인됨 | A15 1~250 + R132 251행부터 끝 |
| `src/service/analysis_timing.py` | 확인됨 | A15 |
| `src/service/analysis_work_records.py` | 확인됨 | 직접 1~718 / _root_key_in_scope는 저장 키의 모든 폴더가 범위 안이어야 함. 해상도 옛 맵은 표 최초 생성 때만 이전. 일반 저장은 기존 지문 유지, 재지정 시 갱신 |
| `src/service/analyzed_dirs.py` | 확인됨 | 직접 1~178 / is_analyzed_dir는 모든 루트가 분석 기록에 포함되어야 함. 미분석 하위 폴더의 자동 분석을 막으려고 재귀 요청은 재귀 기록만 인정. 읽기 실패는 빈 목록, 미연결 옛 키는 변환 유예 |
| `src/service/cache.py` | 확인됨 | 직접 1~342 / CacheRegistry는 정규화한 루트 목록과 재귀 여부별로 시그니처가 달라지면 무효화. TableCache.update_keyframe은 미측정분만 보강하고 저장 |
| `src/service/classifier_service.py` | 확인됨 | 직접 1~855 / _resolve_frame_cache_for는 영상별 보간 방식에 따른 판과 현재 임계값으로 재판정. 사용자 지정 활성 화면은 분석 행 없이도 적용하되 VR 보호 우선. cached_report_job은 이력과 화질 캐시도 조회 |
| `src/service/data_cleanup_service.py` | 확인됨 | A15 |
| `src/service/designation_content.py` | 확인됨 | 직접 1~247 / plan_content_moves는 크기와 지문으로 일대일 대응. 사라진 경로 우선 이관, 남았으면 복사. 기존 지정은 제외하고 지문 미상은 경로 기준 유지 |
| `src/service/designations_backup.py` | 확인됨 | A15 |
| `src/service/encode/encode_batch_control.py` | 부분 | 직접 1~269 / _drop_content_changed는 저장 지문이 있으면 현재 지문 불일치(읽기 실패 포함) 때 캐시 키와 위치를 제거하고 건너뜀. 즉시 중지가 아니면 자동 교체 재시도. 대기/진행이 없으면 배치 종료 |
| `src/service/encode/encode_early_stop.py` | 부분 | 직접 1~53 / EarlyStopWatch는 진행 이벤트를 먼저 전달하고 표본과 경과 시간으로 판정. 중단 요청 수락 후 판정 종료, 거절되면 다음 확인 때 재판정 |
| `src/service/encode/encode_events.py` | 미확인 | 직접 1~167 / ProgressRelay.feed는 전달 주기 제한 전에 모든 표본을 시계열에 수집. 본 인코딩 시작 이벤트는 정밀 결정 해상도와 실제 최대 비트레이트를 전달 |
| `src/service/encode/encode_gate_placement.py` | 미확인 | 직접 1~274 / gate_and_place는 태그 기록 후 결과 검사. PASS_SURGE에서 원본 교체는 사용자 판단까지 대기, 원본 보존 방식은 급증 사유와 함께 배치. 배치 오류는 결과 크기를 남겨 재시도 |
| `src/service/encode/encode_history.py` | 부분 | 직접 1~708 / 작업 기록은 스레드별 WAL 연결, 잠금은 총 5회까지 지수 간격 시도. discarded_facts는 사용자 폐기를 제외한 경로별 최신 폐기만 사용. 완료 정리는 해당 시계열과 이번에 빈 배치만 함께 삭제 |
| `src/service/encode/encode_item_execution.py` | 부분 | 직접 1~584 / _encode_item은 원본 변경, 원본 폴더 여유가 원본의 1.1배 미만, 인터레이스는 건너뜀. 주 영상 없음, 보관 충돌, 기존 .part는 실패. AUTO HEVC/AV1 실패 시 CPU 디코딩 1회 재시도. 절약 조기 중단 요청도 종료 코드 0이면 게이트 검사 |
| `src/service/encode/encode_job.py` | 미확인 | 직접 1~486 / jobs_from_evaluations는 원본 조회 실패도 건너뜀 사유를 남기려 크기/시각 0으로 등록. 별도 출력 배치 폴더는 시작 시 고정. from_json은 옛 settings_subdir를 번호 방식으로 읽고 잘못된 하위 경로는 비움 |
| `src/service/encode/encode_leftovers.py` | 미확인 | 직접 1~166 / trash_leftovers는 선택 가능 여부와 크기/시각 재검사. 이어 하지 않음은 진행/대기의 기록된 임시 파일만 처리하고 휴지통 미확인이나 이동 실패 시 경로를 남긴 채 배치 종료 |
| `src/service/encode/encode_outcome.py` | 미확인 | 직접 1~86 / build_finish_fields는 대기 복귀 시 시작 시각, 임시 경로, 결정, 원본/결과 스냅샷과 환경을 비움. 그 외 종료 시각과 결정을 기록하고 완료 시 임시 경로 해제 |
| `src/service/encode/encode_output_history.py` | 확인됨 | 직접 1~334 / record_done_output은 태그 방식과 무관하게 지문 기록 시도. 계산 실패는 경고 후 성공 유지로 이력이 빠질 수 있음. visible 이름은 별도 기록하고 결과 이력 정리 때도 보존 |
| `src/service/encode/encode_path_claims.py` | 부분 | 직접 1~34 / ResultPathClaims는 잠금 안에서 경로를 정규화해 하나라도 점유 중이면 묶음 전체 거절. 원본 경로별로 해제 |
| `src/service/encode/encode_pause.py` | 부분 | 직접 1~207 / PauseControl은 Windows 중지 횟수 누적을 막아 중복 중지하지 않음. 전체 중지 중 개별 재개 불가, 전체 재개는 개별 중지도 해제. 경과 시간에서 중지 시간 제외 |
| `src/service/encode/encode_placement.py` | 부분 | 직접 1~91 / place_result는 보관 후 배치 실패 시 원본 복귀 시도. 같은 경로 원본 교체 또는 별도 출력 명시 덮어쓰기만 os.replace. 임시 파일 없는 재시도는 최종 파일 크기 일치 필수 |
| `src/service/encode/encode_ports.py` | 미확인 | 직접 1~77 / LAYOUT_PROBE_ARGS는 원본과 결과에 같은 스트림/형식/챕터 조회 사용. 기본 프로빙에 취소 이벤트 전달. 도메인 실행/시간/중단 오류와 OS/값 오류는 항목별 회복 대상 |
| `src/service/encode/encode_precise_tune.py` | 미확인 | 직접 1~401 / PreciseQualityTuner는 미수렴 시 계획값 유지. 축소 비교는 수렴하고 측정 가능한 경우만 진행하며 기준 품질값과 같은 표본만 재사용. 비교 불가면 축소 계획을 유지하고 원본 승리 시 크롭을 남겨 보호 품질값과 원본 규격 상한 적용 |
| `src/service/encode/encode_preview.py` | 미확인 | 직접 1~180 / planned_command_for_evaluation은 대상만 외부 도구 실행 없이 계산. 요약 부재 시 주 영상 하나로 근사하고 옛 요약은 10비트 SDR 보완. 경로 충돌은 빈 명령과 사유 반환 |
| `src/service/encode/encode_previous_discard.py` | 미확인 | 직접 1~60 / find_previous_discards는 직접 지정과 키프레임 초과를 제외하고 인코더와 적용 품질값 일치 후 크기와 수정 시각 확인. 원본 조회 실패는 이전 폐기로 제외하지 않음 |
| `src/service/encode/encode_quality_stage.py` | 미확인 | 직접 1~286 / run_quality_stage는 절약 목적에서 정밀 결정 뒤 크기를 예측. 취소는 대기, 기준 이상은 본 인코딩 전 폐기. 해상도 확정은 재개용으로 기록하고 품질값 변경은 태그에도 반영. 불완전 예측은 크기와 배수 생략 |
| `src/service/encode/encode_quality_tuner.py` | 미확인 | 직접 1~423 / 키프레임 교정은 1~2차 시험의 바이트 합으로 계산하며 첫 합이 0이면 계획값 유지. RetryWatch는 진행률 하한 뒤 예상 크기를 감시하고 중단 승인 및 배치 미취소 시 .part를 지워 품질값과 태그를 바꿔 1회 재시도 |
| `src/service/encode/encode_reasons.py` | 미확인 | 직접 1~136 / replace_pending_after_retry는 급증 접두사를 보존해 다음 자동 재시도를 차단. 오류 사유는 경로를 줄이고 게이트 크기 폐기와 태그/무결성 실패를 구분 |
| `src/service/encode/encode_replace_pending.py` | 부분 | 직접 1~218 / retry_replace_pending은 자동일 때 급증 보류 제외. 실패하면 대기 유지. 포기는 파일을 남기고 실패, 사용자 폐기는 임시 결과 제거 성공 후 폐기. 성공 시 이력 기록과 지정 해제 |
| `src/service/encode/encode_resume.py` | 부분 | 직접 1~212 / count_resume은 읽기 전용. prepare_resume은 보관 뒤 중단을 교체 대기로 먼저 보호. 인자 판 변경은 기록된 임시 파일 삭제 후 제외, 원본 상태 변경만 있으면 삭제 없이 제외 |
| `src/service/encode/encode_sample_engine.py` | 미확인 | 직접 1~312 / run_sample_pass는 병렬 구간에 일시중지와 우선순위를 전파. 취소 시 묶음을 중단하고 실패 구간은 완료 수에만 포함. 기본 임시 폴더는 정리하고 지정 폴더의 결과는 지표 측정용으로 남김 |
| `src/service/encode/encode_sample_predict.py` | 부분 | 직접 1~214 / predict_saving_size는 한 구간이라도 부족하면 폐기하지 않음. 전부 성공하면 추가 측정 없이 품질 보정 후 영상 외 용량을 합쳐 round(원본 크기 x 폐기 배수) 이상인지 판정. 보정 목표가 없으면 조정 생략 |
| `src/service/encode/encode_service.py` | 미확인 | 직접 1~263 / _clear_encode_designation은 인코딩 지정 완료 시 해상도와 보간 지정을 함께 해제하되 별도 출력 유지 설정은 예외. 기록용 FFmpeg 버전 조회 실패는 빈 값으로 진행 |
| `src/service/encode/encode_tag_io.py` | 미확인 | 직접 1~165 / write_result_tags는 MP4/MOV 임시 결과에 Xtra를 병합. moov 위치 등으로 적용되지 않으면 안내와 태그 검사 면제. 원본 Xtra 읽기 오류는 경고 후 빈 목록 사용 |
| `src/service/encode/encode_trace.py` | 확인됨 | 직접 1~554 / trace는 개발 로그에 논리 이름과 항목 시작 원본 경로를 포함하고 보존 로그용 토큰화 자료를 별도 전달. 진행/남은 시간은 첫 줄 즉시 이후 5초 간격으로 제한 |
| `src/service/encode/sample_probe_measurement.py` | 미확인 | 직접 1~374 / measure_probe는 모든 구간 인코딩 성공 후 크롭 기준으로 축소 영상을 복원해 유효 VMAF 중앙값 사용. 유효값이 하나도 없을 때만 SSIM 대체. 도중 중단은 점수 없이 종료하며 임시 폴더 정리 |
| `src/service/encode/sample_tuner_cache.py` | 부분 | 직접 1~433 / tune_cache_key는 크기와 내용 지문, 인코더, 기준 품질값, 계획 해시, 목표 키, 판 번호로 식별. 지문 읽기 실패 시 캐시 생략. 열 구성이 다르면 해당 표만 트랜잭션 안에서 재생성. 표 준비는 1회 재시도 후 이번 연결만 생략 |
| `src/service/encode/sample_tuner_service.py` | 미확인 | 직접 1~662 / tune_quality_cached는 키 생성과 조회 시간을 탐색 예산에서 차감. 취소, 측정 불가, 예산 소진 미수렴은 저장하지 않음. 계획 인자와 출력 크기, 목표, 탐색 폭과 횟수, 지표, 대표 구간이 키에 반영됨. 비교는 양쪽 계획과 품질값을 구별하고 원본 측정이 필요 |
| `src/service/frame_analysis/frame_analysis_record.py` | 확인됨 | I24 초기화 제외 전체 9개 |
| `src/service/frame_analysis/frame_analysis_schema.py` | 확인됨 | I24 초기화 제외 전체 9개 |
| `src/service/frame_analysis/frame_analysis_service.py` | 확인됨 | I24 초기화 제외 전체 9개 |
| `src/service/frame_analysis/frame_analysis_store.py` | 확인됨 | I24 초기화 제외 전체 9개 |
| `src/service/frame_analysis/frame_compare_decoder.py` | 확인됨 | I24 초기화 제외 전체 9개 |
| `src/service/frame_analysis/frame_compare_service.py` | 확인됨 | I24 초기화 제외 전체 9개 |
| `src/service/frame_analysis/frame_designation_repository.py` | 확인됨 | I24 초기화 제외 전체 9개 |
| `src/service/frame_analysis/frame_record_repository.py` | 확인됨 | I24 초기화 제외 전체 9개 |
| `src/service/frame_analysis/frame_store_connections.py` | 확인됨 | I24 초기화 제외 전체 9개 |
| `src/service/frame_override_rows.py` | 확인됨 | 직접 1~327 / validated_manual_rows는 보관 원본 비교를 위해 식별 불일치 행을 보존. 여백 확인은 파일이나 영역 변경 시 해제. 다른 파일 비교는 삭제와 식별값 채우기 모두 금지 |
| `src/service/session.py` | 확인됨 | 직접 1~531 / sync_designations는 해상도와 보간 방식의 낡은 지정을 따로 걸러 평가에 전달. 보고서 생성 전 이동/복사를 반영한 뒤 현재 목록에 없는 지정을 정리. 무효 예외식은 경고 |
| `src/service/sql_transaction.py` | 미확인 | 직접 1~46 / BEGIN IMMEDIATE 성공 후에만 소유. 본문 오류 또는 COMMIT 실패 시 남은 트랜잭션을 롤백하고 롤백 실패는 원래 오류를 가리지 않도록 경고 |

## 부분 (0)

없음

## 미확인 (0)

없음

## 범위 밖 (34)

| 추적 경로 | 기존 감사 | 제외 이유 |
|---|---|---|
| `src/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/core/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/core/analysis/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/core/diagnostics/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/core/encode/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/core/settings/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/assets/icons/check-dark.svg` | 범위 밖 | 표시 전용 SVG |
| `src/gui/assets/icons/check-light.svg` | 범위 밖 | 표시 전용 SVG |
| `src/gui/assets/icons/chevron-down-dark.svg` | 범위 밖 | 표시 전용 SVG |
| `src/gui/assets/icons/chevron-down-light.svg` | 범위 밖 | 표시 전용 SVG |
| `src/gui/assets/icons/chevron-up-dark.svg` | 범위 밖 | 표시 전용 SVG |
| `src/gui/assets/icons/chevron-up-light.svg` | 범위 밖 | 표시 전용 SVG |
| `src/gui/compare/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/controllers/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/dialogs/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/encode/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/help/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/menus/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/preview/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/settings/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/styles/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/styles/choice_marker.py` | 범위 밖 | 색상/스타일 표현 전용 |
| `src/gui/styles/menu_indicators.py` | 범위 밖 | 색상/스타일 표현 전용 |
| `src/gui/styles/palettes.py` | 범위 밖 | 색상/스타일 표현 전용 |
| `src/gui/styles/qss_dialogs.py` | 범위 밖 | 색상/스타일 표현 전용 |
| `src/gui/styles/qss_preview.py` | 범위 밖 | 색상/스타일 표현 전용 |
| `src/gui/styles/qss_table.py` | 범위 밖 | 색상/스타일 표현 전용 |
| `src/gui/styles/qss_widgets.py` | 범위 밖 | 색상/스타일 표현 전용 |
| `src/gui/styles/stylesheet.py` | 범위 밖 | 색상/스타일 표현 전용 |
| `src/gui/table/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/gui/widgets/__init__.py` | 범위 밖 | 패키지 선언/재수출 |
| `src/service/__init__.py` | 범위 밖 | 직접 확인. ClassifierSession, TableCache, VideoClassifierService 재수출만 하며 별도 정책 없음 |
| `src/service/encode/__init__.py` | 범위 밖 | 직접 확인. 패키지 설명만 있고 실행 코드 없음 |
| `src/service/frame_analysis/__init__.py` | 범위 밖 | 패키지 선언/재수출 |

# GUI 직속과 컨트롤러 보완 조사

2026-12-15, `src/gui/` 직속 11개와 `src/gui/controllers/` 27개(총 38개)를 1행부터 끝 행까지 직접 열람해 정리했다. `docs/policy/analysis.md`는 수정하지 않고 반영할 정책과 경계, 닫힌 계획 흔적, 결함 후보, 미확인 수치를 기록했다.

## 1. 정책 문서별 반영 대상

### 1.1 `docs/policy/analysis.md` 반영 대상

- **화질 분석, 여백 감지 건너뜀 사유와 자동/수동 차이**:
  - 수동 판정(`skip_reason_for_frame_analysis`)은 예외 규칙(`PASS_EXCEPTION`), 이미 인코딩(`PASS_ALREADY_ENCODED`), 인터레이스(스트림 요약 필드 순서, LRU 4096 캐시), 출력 해상도 직접 지정(`manual_target`) 4종을 건너뜀 사유로 분류한다. 단, 표 우클릭과 선택 영상 실행은 `force=True`로 사유를 무시하고 모두 측정한다(`src/gui/frame_analysis_skip.py` 22, 69~84, 149~163행, `src/gui/controllers/frame_analysis_controller.py` 278~296행).
  - 자동 전체 화질 분석은 위 4종에 HDR 보존(`PASS_HDR`)을 더해 건너뛰고, 자동 여백 감지는 HDR은 건너뛰되 직접 지정 영상은 판정을 덮어쓰지 않으므로 감지 대상에 포함한다(`src/gui/frame_analysis_skip.py` 87~115행).
  - 자동 화질 분석에서 원본 해상도 등급이 `frame_analysis_min_tier` 미만(또는 등급 미상)인 영상은 `crop_only_names`로 분류해 여백 감지만 실행한다(`src/gui/controllers/frame_analysis_targets.py` 30~42행, `src/gui/controllers/frame_analysis_controller.py` 566~573행).
  - 완료 상태 줄은 `캐시 재사용 N개`, `감지 실패 N개`, `건너뜀 N개(처음 나타난 사유 순)`를 조합해 표시한다(`src/gui/controllers/frame_analysis_events.py` 57~71행, `src/gui/frame_analysis_skip.py` 124~138행).
- **연쇄 분석과 배타 잠금**:
  - 정밀 분석 완료 시 `crop_black_bars`가 켜져 있으면 전체 여백 감지를 이어서 실행한다. 화질 분석 모드 실행 시 리포트가 없거나 키프레임 미측정 영상이 있으면 정밀 분석을 먼저 실행하고 완료 뒤 전체 화질 분석으로 이어간다. 정밀 분석 취소나 실패 시 예약된 후속 단계를 비운다(`src/gui/controllers/frame_analysis_controller.py` 312~345행, `src/gui/controllers/task_runner.py` 442~457행).
  - 화질 분석/여백 감지가 실행 중이거나 캐시 적재 완료를 기다리는 준비 중(`_pending_start`)이면 일반 분석(`start_analyze`)과 인코딩 시작을 차단한다(`src/gui/main_window.py` 404~417, 833~836행, `src/gui/controllers/frame_analysis_controller.py` 173~178행). 단, 인코딩 배치가 이미 실행 중이면 화질 분석이 겹쳐도 인코딩 메뉴는 진행 창 열기 상태를 유지한다(`src/gui/main_window.py` 409~413행).
- **화질 분석 캐시 적재, 진행 표시, 영상별 지정**:
  - `FrameCacheLoader`가 워커 스레드에서 파일 지문 계산과 SQLite 조회를 수행하고 최신 토큰 결과만 표에 반영한다. 적재 중 분석 시작을 요청하면 적재 완료 뒤 지문 요청을 재사용해 시작한다(`src/gui/controllers/frame_cache_loader.py` 110~156, 233~287행, `src/gui/controllers/frame_analysis_controller.py` 522~536행).
  - 실시간 결과 반영과 세부 단계 진행 표시는 300ms 묶음 타이머(`FRAME_ANALYSIS_FLUSH_MS`)를 쓴다. 세부 단계 진행 구간은 전체 실행 시 스캔 `0.0~0.15`, SSIM `0.15~0.60`, VMAF `0.60~0.98`, 감지 전용은 스캔 `0.0~0.98`, 영상 완료 전 상한 오프셋 `0.99`다. 감지 전용은 대상 3개(`CROP_SCAN_REMAINING_MIN_TOTAL`) 이상일 때만 남은 시간을 표시한다(`src/gui/controllers/frame_analysis_controller.py` 100~102, 752~757행, `src/gui/controllers/frame_progress_buffer.py` 24~31, 105~127행).
  - 수동 VR 보호 전환은 캐시 결과를 제거해 다음 분석에서 재측정하게 하고, 잘라내기 제외와 사용자 지정 활성 화면은 캐시를 유지한 채 즉시 재평가만 요청하며 실행 취소 기록을 남기지 않는다. 사용자 지정 활성 화면 저장/초기화는 자동 감지 영역이 확인 대상이었으면 확인 표시(`set_crop_review_acknowledged`)를 함께 남기고 칩 필터 활성 시 확인 행을 표에 고정한다(`src/gui/controllers/frame_analysis_controller.py` 379~476, 807~822행, `src/gui/controllers/frame_result_state.py` 70~84, 183~194행).
  - 화질 분석 결과 열(`ACTIVE_FRAME_COLUMN`, `DOWNSCALE_CANDIDATE_COLUMN`)은 `(작업 폴더, 감지 전용)` 조합별 최초 1회만 자동 표시하며 실행 취소 기록을 남기지 않는다(`src/gui/controllers/frame_result_state.py` 118, 235~242행, `src/gui/controllers/frame_analysis_controller.py` 897~904행).
- **전후 비교 세션 구성 경계**:
  - 원본 교체 정책에서 `source_path`가 결과 파일이면 보관 원본을 먼저 프로빙해 기준 해상도/크기로 쓰고, 영상별 지정(잘라내기 제외, 수동 활성 화면, VR 보호, 확인 표시)도 결과 파일이 아닌 보관 원본의 `(size_bytes, mtime_ns)` 식별 값으로 대조한다(`src/gui/controllers/frame_compare_controller.py` 182~225, 292~353행).
  - 축소 후보, 검은 여백 무시 면적 상한, 자동 크롭 확인 보류는 현재 설정과 영상별 보간 방식 버전 기준으로 재판정하며, 결과 비교 시 최근 완료 이력의 `crop_filter`에서 원본 적용 활성 화면을 복원한다(`src/gui/controllers/frame_compare_controller.py` 93~118, 275~290, 399~434행).
- **직접 지정과 캐시 재평가**:
  - 출력 해상도 지정(규격, 축소 안 함, 인코딩 지정/제외)은 예외/HDR 행을 제외하고 저장하되 자동 해제(`None`)는 모든 행에 적용한다. 인코딩 지정/제외는 차단 제외 선택 행이 모두 같은 값이면 토글 해제한다. 크기 조절 방식 지정은 예외/HDR 행에도 저장하며 변경 시 화질 분석 캐시를 다시 읽는다(`src/gui/controllers/manual_target_controller.py` 63~121행).
  - 직접 지정 모두 해제는 출력 해상도와 크기 조절 방식 지정 수 합계가 1 이상일 때 확인 대화상자를 거친다(`src/gui/controllers/manual_target_controller.py` 123~128, 164~194행).
  - `ReportEvaluator`는 단일 워커 스레드로 최신 요청만 유지하고 앞선 실행 중 작업은 `cancel_event`로 중단한다. `ReevaluationProgress`는 진행 막대를 단조 증가시키며 진행 중인 재평가 퍼센트에서 이어 그린다(`src/gui/controllers/report_evaluator.py` 56~62, 132~193, 240~283행, `src/gui/controllers/session_reevaluation.py` 48~66행).

### 1.2 `docs/policy/encoding.md` 반영 대상

- **배치 시작, 큐 배출, 완료 뒤 지정 재적재**:
  - FFmpeg 능력 조회는 실행 파일 경로별로 1회 캐시하며, 시작 대상에서 이전 결과 폐기 기록과 원본이 일치하는 경로를 제외한다. 원본 교체(`replace`) 정책 또는 별도 출력 + 덮어쓰기(`separate` + `overwrite`) 정책은 시작 직전 재확인 대화상자를 거친다(`src/gui/controllers/encode_coordinator.py` 252~263, 358~392, 634~641행).
  - `EncodeWorker`는 Qt 객체에 접근하지 않고 큐에만 이벤트를 넣으며, 화면 스레드가 100ms(`EVENT_DRAIN_INTERVAL_MS`) 간격으로 배출한다(`src/gui/controllers/encode_controller.py` 32, 395~405행, `src/gui/controllers/encode_worker.py` 46~57행).
  - 항목 `DONE` 이벤트마다 `ManualTargetReloader`가 데몬 스레드에서 DB의 두 지정 맵을 다시 읽어, 읽는 사이 사용자 변경이 없었을 때만 상태/저장 기준/분류 세션에 반영하고 사용자 변경이 있었으면 다시 읽는다(`src/gui/controllers/encode_coordinator.py` 691~694행, `src/gui/controllers/manual_target_reload.py` 83~167행).
  - 장시간 일시중지 이벤트(`EVENT_LONG_PAUSE`)는 `LONG_RUN_NOTICE_SEC // 60`분 경과와 현재 영상 후 중지 권장 문구를 로그에 남긴다(`src/gui/controllers/encode_coordinator.py` 84~89, 696~699행).
- **이어서 인코딩과 임시 파일 정리 보호**:
  - 앱 시작과 작업 폴더 전환 시 현재 폴더 안(`batch_in_roots`)의 열린 배치 중 최신 1건에 대해 실행 중 폴더당 1회만 재개 여부를 묻는다. 분석 중이면 1000ms(`RESUME_RETRY_MS`) 뒤 같은 폴더일 때만 재확인한다(`src/gui/controllers/encode_coordinator.py` 83, 93~103, 436~474행).
  - `LeftoverCleanup`은 휴지통이 없거나 확인 불가한 드라이브 파일에 영구 삭제 확인(`ask_permanent`)을 따로 받으며, 거절 시 그 파일만 건너뛰고 로컬 파일만 휴지통으로 옮긴다. 이어 하지 않음(`discard_batch`)은 휴지통 이동 가능 파일만 처리한다(`src/gui/controllers/encode_cleanup.py` 38~80행).
- **교체 대기 항목 조작과 결과 공급**:
  - 교체 대기 재시도는 별도 `ReplaceRetryWorker` 스레드에서 실행한다. 배치나 재시도 워커가 실행 중이면 재시도, 포기, 그대로 교체, 폐기를 모두 막고 안내한다. 포기, 그대로 교체, 폐기는 각각 확인 대화상자를 거친다(`src/gui/controllers/encode_controller.py` 104~127, 275~308행, `src/gui/controllers/encode_item_actions.py` 83~133행).
  - `ResultFeed`는 `DONE`, `REPLACE_PENDING`, `FAILED`, `DISCARDED` 항목을 이력 DB에서 읽어 결과/임시 파일 크기, 비교 가능 여부, 폐기 사유(샘플 예측, 조기 중단 추정, 게이트 실측, 사용자 폐기)를 진행 창에 넘긴다(`src/gui/controllers/encode_result_feed.py` 18~79행).
- **인코딩 중 창 닫기, 완료 후 동작, 외부 변경 점검 연동**:
  - 인코딩 실행 중 메인 창 닫기 시 `ask_close`로 유지, 즉시 중지, 현재 영상 후 중지를 고른다. 일시중지 상태에서 현재 영상 후 중지를 고르면 `resume_all()` 후 대기한다. 종료 예약 중에는 재질문 없이 닫기를 보류하고 배치 완료 시 `on_ready_to_close()`를 호출한다(`src/gui/controllers/encode_coordinator.py` 549~585, 660~665행).
  - 완료 후 동작(`CompletionFlow`)은 오류와 중지 요청이 없는 정상 종료 배치에서만 `AFTER_COMPLETE_COUNTDOWN_SEC` 카운트다운 뒤 실행한다(`src/gui/controllers/encode_coordinator.py` 669~675행, `src/gui/controllers/encode_completion.py` 47~63행).
  - 인코딩 중에는 외부 변경 점검을 쉬고 배치 종료 시 1회 재실행한다(`src/gui/main_window.py` 183, 236행, `src/gui/controllers/encode_coordinator.py` 666~668행).
- **이번 배치 임시 보기(`BatchViewCoordinator`)**:
  - 평소 보기의 열 배치, 검색, 열 필터, 정렬, 선택, 스크롤, 행 묶기, 칩 필터, 좁게 보기를 스냅샷으로 저장하고 `set_view_override(True)`로 표시/선택 설정 저장을 잠근다. `PRESET_ENCODE`와 인코딩 상태 오름차순 정렬로 전환하며, 작업 폴더 전환 시 스냅샷을 버리고 열 필터만 비운 채 평소 설정으로 복귀한다(`src/gui/controllers/batch_view_controller.py` 120~240행, `src/gui/window_layout.py` 557~688행, `src/gui/controllers/session_persistence.py` 125~154, 225~227, 267~268, 300~302행).

### 1.3 `docs/policy/app-data-and-ux.md` 반영 대상

- **작업 워커 수명, 취소, 시작/종료 순서**:
  - `ClassifierWorker`는 진행/평가/단계 콜백마다 취소 플래그를 확인해 `InterruptedError`로 중단한다. `TaskRunner.shutdown`은 `WORKER_CANCEL_WAIT_MS`(3000ms) 대기 후 미종료 시 `terminate()`와 `WORKER_TERMINATE_WAIT_MS`(1000ms) 대기를 수행한다(`src/gui/controllers/worker.py` 113~128, 150~157행, `src/gui/controllers/task_runner.py` 296~303행, `src/gui/constants.py` 62~63행).
  - 승인된 메인 창 종료 순서는 앱 이벤트 필터 해제 -> 테마 신호 해제 -> 레이아웃/선택 저장 -> 외부 변경 점검 리셋 -> 복원 취소 -> 분석 워커 종료 -> 미리 보기 창 닫기 -> 화질 분석 종료 -> 전후 비교 종료 -> 인코딩 종료(진행 창 숨김, 재적재 닫기, 워커/재시도 대기, DB 닫기) -> 재평가기 종료 -> 세션 DB 닫기 -> 전역 표 공급자 해제 -> 로그 브리지 분리 -> 비모달 대화상자 닫기다(`src/gui/window_composition.py` 163~193행, `src/gui/controllers/encode_coordinator.py` 625~632행).
  - 앱 시작 직후 0ms 지연으로 복원 시작, 미완료 인코딩 재개 확인, 표 포커스 설정을 예약하고 1000ms(`_SETTINGS_PREWARM_DELAY_MS`) 뒤 설정 대화상자를 숨김 사전 생성한다(`src/gui/main_window.py` 87, 348~353행).
- **세션 로드, 영속화, 폴더 전환, 드래그 앤 드롭**:
  - 시작 경로 우선순위는 주입된 분류기 -> 유효한 명시 인자 -> `data/rootdir.txt`다(`src/gui/controllers/session_load.py` 42~57행).
  - 검색, 열 필터, 정렬, 미리 보기 설정과 표 선택 저장은 500ms(`FILTER_PERSIST_DEBOUNCE_MS`) 디바운스를 쓴다. 설정 저장 실패 경고는 진단 경로용 고정 로거 이름(`src.gui.controllers.session_controller`)으로 기록한다(`src/gui/controllers/session_persistence.py` 45~52, 78~81, 194~201, 221~242행).
  - 같은 작업 폴더 재평가/재분석 시 기존 선택과 맨 위 표시 행을 유지하며 외부 이름 변경(`renamed_pairs`)도 새 이름으로 매핑한다(`src/gui/controllers/session_controller.py` 486~548행).
  - 작업 폴더 전환 시 이전 선택 저장, 편집/선택 이력과 열 필터, 대시보드 초기화, 새 폴더 선택 복원 예약, 인코딩 재개 확인을 수행한다. 다중 작업 폴더에서 단일 폴더 교체 시 확인 대화상자를 띄운다(`src/gui/main_window.py` 629~650, 671~694행).
  - 폴더 드래그 앤 드롭은 유휴 상태이고 외부 소스인 유효 로컬 폴더만 허용하며, `Shift` 또는 `Ctrl`을 누른 채 놓으면 추가 모드로 동작한다(`src/gui/window_layout.py` 450~494행, `src/gui/main_window.py` 888~907행).
- **단축키, 로그, 비모달 대화상자, 테마, 상태 표시**:
  - 메인 창에서 `Esc`는 일반 분석 또는 화질 분석 실행 중일 때 즉시 취소를 요청한다(`src/gui/main_window.py` 870~880행).
  - `shortcut_keys.py`는 `=`/`+`, `-`/`_`, `Shift+Space`(넘패드/그룹 전환 플래그 무시) 후보를 정규화해 비교하며 빈 설정은 불일치로 처리한다(`src/gui/shortcut_keys.py` 22~56행).
  - GUI 로그 버퍼 상한은 2000줄(`MAX_LOG_HISTORY`)이고 로그 브리지는 `weakref`로 파괴된 `QObject`의 `RuntimeError`를 무시한다. 비모달 독립 창(설정, 작업 기록, 도움말)과 예외 규칙 팝오버는 세션 동안 인스턴스를 재사용한다(`src/gui/constants.py` 64행, `src/gui/logging_bridge.py` 25~37행, `src/gui/controllers/dialog_coordinator.py` 131~176, 282~288, 300~372, 444~483행).
  - `ThemeManager` 싱글톤은 `system`/`dark`/`light`를 관리하며 Qt `styleHints.colorScheme` -> Windows 레지스트리 `AppsUseLightTheme` -> 기본 다크 순으로 판정하고, Windows 최상위 창 제목 표시줄은 DWM 속성 20/19로 동기화한다(`src/gui/theme.py` 21~86, 123~300행).
  - 푸터 요약은 필터 또는 선택이 있을 때만 표시하고, 인코딩 진행 중(일시중지 포함)에는 메인 창 제목 앞에 `[N%] `를 붙인다(`src/gui/footer_summary.py` 134~148행, `src/gui/window_layout.py` 145~188행, `src/gui/controllers/encode_coordinator.py` 734~742행).

## 2. 닫힌 계획 흔적

`결정 N`, `12.N절`, `done/` 참조는 이번 38개 파일에서 확인되지 않았다. 과거 설계 쟁점 표기는 아래 2곳에 남아 있다.

| 파일 | 줄 | 남아 있는 흔적 |
|---|---|---|
| `src/gui/controllers/encode_controller.py` | 3 | `화면 스레드 타이머가 주기적으로 비움(쟁점 C)` |
| `src/gui/controllers/encode_worker.py` | 1 | `전용 워커 스레드와 큐 항목 값(쟁점 C)` |

## 3. 후속 결함 후보 (`TODO.md`용)

| 파일 | 줄 | 현상과 확인 근거 |
|---|---|---|
| `src/gui/controllers/encode_item_actions.py`, `src/gui/controllers/encode_controller.py` | `encode_item_actions.py` 31, 105~116 / `encode_controller.py` 284~288 | `REPLACE_FAILED_TEXT` 상수가 미사용이며, `replace_designated`가 실행 중 거부와 실제 파일 교체 실패를 모두 `False`로 반환해 유휴 상태에서 교체가 실패해도 `REPLACE_BUSY_TEXT`("인코딩이 끝난 뒤 그대로 교체할 수 있습니다.")를 안내함 |
| `src/gui/controllers/frame_analysis_controller.py`, `src/gui/controllers/frame_compare_controller.py` | `frame_analysis_controller.py` 906~908 / `frame_compare_controller.py` 481~483 | `config_provider()`가 `window.classifier is None`일 때 `MainWindow._effective_config()`처럼 저장된 `AppState` 대신 기본 `ClassifierConfig()`를 반환해, 폴더 미바인딩 시 화질 분석 최소 규격 초기 표시나 진행 창 기반 전후 비교에서 사용자 설정이 빠짐 |

## 4. 선정 이유 미확인 수치와 정책 후보 (`reason-review.md`용)

| 영역 | 현행 값과 정책 | 근거 |
|---|---|---|
| GUI 타이머/대기/제한 | `FILTER_DEBOUNCE_MS` 250ms, `CSV_PREVIEW_REFRESH_DEBOUNCE_MS` 150ms, `CSV_PREVIEW_ROW_LIMIT` 100행, `MAX_LOG_HISTORY` 2000줄, `WORKER_CANCEL_WAIT_MS` 3000ms, `WORKER_TERMINATE_WAIT_MS` 1000ms, `SAVED_COLOR_THRESHOLD_MB` 0.05MB | `src/gui/constants.py` 61~67행 |
| 시작 사전 생성과 저장 디바운스 | 설정 대화상자 사전 생성 지연 1000ms(`_SETTINGS_PREWARM_DELAY_MS`), 필터/선택/미리 보기 설정 저장 디바운스 500ms(`FILTER_PERSIST_DEBOUNCE_MS`) | `src/gui/main_window.py` 87행, `src/gui/controllers/session_persistence.py` 45행 |
| 인코딩 조율 주기 | 이벤트 큐 배출 주기 100ms(`EVENT_DRAIN_INTERVAL_MS`), 분석 중 재개 확인 재시도 간격 1000ms(`RESUME_RETRY_MS`) | `src/gui/controllers/encode_controller.py` 32행, `src/gui/controllers/encode_coordinator.py` 83행 |
| 화질 분석/여백 감지 캐시와 진행 구간 | 인터레이스 판정 LRU 캐시 4096건(`STREAM_LAYOUT_CACHE_SIZE`), 결과/단계 묶음 주기 300ms(`FRAME_ANALYSIS_FLUSH_MS`), 감지 전용 남은 시간 최소 대상 3개(`CROP_SCAN_REMAINING_MIN_TOTAL`), 세부 단계 구간 스캔 0.0~0.15 / SSIM 0.15~0.60 / VMAF 0.60~0.98 / 감지 전용 0.0~0.98 / 상한 오프셋 0.99 | `src/gui/frame_analysis_skip.py` 22행, `src/gui/controllers/frame_analysis_controller.py` 100, 102행, `src/gui/controllers/frame_progress_buffer.py` 24~29행 |

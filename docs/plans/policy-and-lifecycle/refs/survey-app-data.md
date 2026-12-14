`1-1` 중 `app-data-and-ux` 범위의 읽기 전용 전수 조사 결과입니다. 파일 변경과 커밋은 수행하지 않았으며, 코드와 문서에서 직접 확인한 사실만 구분해 정리했습니다.

---

## 1. 조사 범위, 전체 파일 목록 및 읽지 못한 범위

### 1.1 완료 범위 (직접 열람 완료)

| 구분 | 읽은 파일 |
|---|---|
| 기준 문서 | `PLAN.md` (1~359줄), `README.md` (전체), `ARCHITECTURE.md` (150~250줄) |
| 완료 계획(`done/`) | `direct-encoding/PLAN.md` (1~250, 450~520줄), `direct-encoding/HISTORY.md` (245~380줄, 결정 24/28/29/30/31/32/33 원문), `codebase-cleanup/PLAN.md` (1~252줄) |
| 설정/상태 (`core`) | `config.py`, `app_state.py`, `state_codec.py`, `ui_state.py`, `shortcuts.py`, `preview_info.py`, `undo_history.py` |
| 진단/로그 (`core`, `gui`) | `logging_setup.py`, `paths.py`, `settings.py`, `session.py`, `runtime.py`, `hooks.py`, `breadcrumbs.py`, `dev_logging.py`, `dev_report.py`, `encode_trace_log.py`, `events.py`, `native_log.py`, `report.py`, `timings.py`, `watchdog.py`, `diagnostics_qt.py`, `crash_notice_bar.py` |
| 저장소/정리/백업 (`service`, `gui`) | `analysis_connection.py`, `analysis_store_schema.py` (1~250줄), `frame_store_connections.py`, `encode_history.py` (1~120줄), `encode_output_history.py` (1~100줄), `sample_tuner_cache.py` (1~100줄), `analyzed_dirs.py` (1~120줄), `analysis_timing.py`, `data_cleanup_service.py`, `designations_backup.py`, `data_cleanup_controller.py`, `cleanup_storage.py`, `cleanup_ui_resets.py`, `encode_trash.py` |
| 전역 UX (`core`, `gui`) | `file_sharing.py`, `shared_file_handle.py`, `preview_playback.py`, `frame_compare_player.py` (370~430줄), `external_resync.py`, `shortcuts_controller.py` (1~420줄), `table_actions.py`, `table_drag.py` (1~120줄), `table_selection_keeper.py` (1~100줄), `restore_flow.py`, `restore_resolver.py`, `preview_controller.py` (540~580줄) |

### 1.2 읽지 못한 범위 (잔여/부분 열람)

- **미열람 주변 GUI 파일**:
  - `data_cleanup_dialog.py`, `data_cleanup_preview_loader.py` (정리 대화상자 내 `IRREVERSIBLE_CATEGORY` 경고 표시 상세)
  - `main_window.py`, `window_composition.py`, `session_persistence.py` (`git grep`으로 `WindowActivate`/외부 변경 점검 연결 줄만 확인, 창 종료 저장/복원 순서 본문 미열람)
  - `video_table_view.py` (없는 파일 `file_notice` 방출 호출부 상세 미열람)
  - `diagnostics_card.py` (설정 화면의 진단 카드 UI 연결)
  - `paths.py` (`write_utf8_file` 원자적 쓰기 구현 및 `rootdir.txt` 파싱 세부)
- **부분 열람 파일**:
  - `shortcuts_controller.py` (421~556줄: 위젯 갱신/텍스트 입력 위임 세부)
  - `analysis_store_schema.py` (251~455줄: 실제 테이블 재구성/마이그레이션 실행 본문)
  - `codebase-cleanup/PLAN.md` (253~478줄: 4-4b 이후 단계표와 부록), `direct-encoding/PLAN.md` (251~449, 521~677줄: 8절 승인 표 및 13절 진행 기록)
- **기타 비소유 `src/gui/` 파일**: `gui/encode/`, `gui/compare/`, `gui/preview/`, `gui/table/`, `gui/settings/`, `gui/help/`, `gui/menus/`, `gui/styles/`, `gui/widgets/`의 나머지 위젯/화면 구현은 도메인 동작 정책 범위 밖이거나 타 도메인(`analysis`, `encoding`) 소유로 미열람.

---

## 2. 영역별 현행 동작, 기준 코드, 확인된 설계 근거

### 2.1 설정 키 승계와 하위 호환/폐기 기준

- **현행 동작**:
  - 통합 설정은 `data/config.json`(JSONC: `//`, `/* */` 주석과 후행 쉼표 허용), 작업 폴더 목록은 `data/rootdir.txt`로 분리 저장한다.
  - 파일 파싱 실패 시 기존 파일을 덮어쓰지 않고 메모리 기본값(`AppState()`)으로 폴백한다. `create_missing=True`이고 파일이 없을 때만 기본 파일을 생성한다.
  - 이전 키/값 승계(새 키가 없을 때만 적용):
    - `analysis.efficiency` -> `analysis.savings` 및 `analysis.encode`
    - `analysis.thresholds.keyframe_1s_overhead_rate` -> `keyframe_1s_increase_rate`
    - `execution.name_conflict == "settings_subdir"` -> `name_conflict = "number"` + `batch_subdir = True`
    - `ui.scan_mode` -> `ui.analyze_mode`
    - 폐기된 구 `"cui"` 섹션 및 알 수 없는 키/섹션은 오류 없이 무시하고 로드한다.
    - `PREVIOUS_OUTPUT_DIRNAME = "_재인코딩결과"`는 재귀 스캔 제외 호환용 상수로 유지한다.
  - 타입/범위 정규화: bool 문자열(`true/1/yes/on`, `false/0/no/off`) 해석, float 소수 4자리 반올림, 열거형 불일치 시 기본값 폴백, `baseline_cq`/`concurrent_jobs`(0~4)/`precise_tune_time_budget_sec` 클램핑, `archive_dirname`/`output_dirname`의 경로 구분자(`/`, `\`, `:`) 및 `.`/`..` 차단, `encode_tag_name` 정규화 실패 시 기본값 복원.
  - `metadata={"storage": "db"}` 필드(`ui.manual_target_tiers`, `ui.scale_algorithms`)는 `config.json` 직렬화에서 제외한다.
  - `ui.shortcuts`는 기본값과 다른 항목만 최소 저장하며, 중복 키는 먼저 등장한 항목 우선, `Enter` -> `Return` 및 `Shift+숫자` 기호 정규화(`shifted_symbol_variant`)를 적용한다. `WINDOW_SHORTCUT_GROUPS`(`preview`, `compare`)는 앱 전역으로 바인딩하지 않는다.
  - `reset_app_state()`는 `preserve_root_dir=True`, `preserve_recent_dirs=False`, `preserve_layout=True` 기본 정책으로 부분 초기화를 지원한다.
- **확인된 설계 근거**:
  - `settings_subdir` 승계: 예전 '설정별 하위 폴더에 저장'이 배치별 하위 폴더를 켠 번호 규칙과 같은 동작이었음(`config.py`).
  - 구 `"cui"` 섹션 무오류 로드: CUI/노트북 폐지(`codebase-cleanup` R5, `0-2c`) 시 기존 사용자 설정 파일이 깨지지 않게 보장(`codebase-cleanup/PLAN.md`).
  - `storage: "db"` 제외: 전용 SQLite 테이블이 단일 원본(`ui_state.py`).
  - `MAX_COLLAPSED_GROUP_LABELS = 500`: 그룹 수가 많은 폴더에서 상태 파일 비대화 방지(`ui_state.py`).
  - `PREVIOUS_OUTPUT_DIRNAME`: 예전 기본 출력 폴더에 남은 결과가 재귀 스캔에 다시 잡히지 않게 함(`config.py`).
- **기준 코드**: `config.py`, `app_state.py`, `state_codec.py`, `ui_state.py`, `shortcuts.py`, `preview_info.py`

### 2.2 SQLite 저장소 손상 보존과 재생성 캐시 구분

- **현행 동작**:
  - 단일 SQLite 파일 `data/video_cache.sqlite3`에 18개 테이블(프로빙 캐시 3, 작업 기록/지정 3, 화질 분석 6, 정밀 결정 1, 인코딩 배치 3, 완료 이력 2)이 공존하며 WAL 모드, `synchronous = NORMAL`, `SQLITE_BUSY_TIMEOUT_SEC = 5.0`을 사용한다.
  - **손상 보존(`AnalysisConnection`)**:
    - `sqlite3.OperationalError`(잠금, 경로 오류, 스키마 변환 디스크 여유 부족)는 파일 손상이 아니므로 보존/삭제하지 않고 상위로 전파해 저장소를 비활성화한다.
    - `sqlite3.DatabaseError`일 때만 DB 본체와 `-wal`, `-shm` 보조 파일을 `.corrupt-<time.time_ns()>`로 `os.replace` 보존한 뒤 새 DB를 만든다.
    - `git grep corrupt src/` 실측 기준 `.corrupt-<나노초>` 복구 로직은 `AnalysisConnection`에만 있으며, `FrameStoreConnections`, `EncodeHistory`, `EncodeOutputHistory`, `SampleTunerCache`에는 개별 손상 복구 경로가 없다(같은 DB 파일을 공유).
  - **연결 안전성과 잠금 재시도**:
    - `AnalysisConnection._discard_stale_connection()`과 `FrameStoreConnections._discard_dirty()`는 COMMIT/ROLLBACK 실패로 트랜잭션이 남은 연결을 폐기해 다음 호출이 새 연결을 열도록 한다.
    - `AnalysisConnection.run_isolated()`는 단발 조회에 장기 핸들을 남기지 않는다.
    - `FrameStoreConnections.run_cleanup()`은 UI 스레드 조회 중 행 정리에 짧은 타임아웃(`0.2`초) 별도 연결을 써서 실패 시 경고만 남기고 건너뛴다.
    - `FrameStoreConnections`, `EncodeHistory`, `EncodeOutputHistory`는 스레드별 연결 + `locked`/`busy` 오류 시 5회 지수 백오프(`0.05 * 2^attempt`초) 재시도를 수행한다.
  - **스키마 변경 시 보존**: `analysis_store_schema.py`는 테이블을 `DROP`하지 않고 `ALTER TABLE ADD COLUMN` 또는 공통 열 복사 재구성을 수행한다. 재구성 전 디스크 여유가 DB 크기의 2배(`REBUILD_DISK_MARGIN = 2.0`) 미만이면 `OperationalError`로 중단한다.
  - **보존 성격 구분**:
    - 재생성 가능 캐시: `video_props*`, `video_location`, `frame_analysis_cache*`, `sample_tuner_cache`, `data/analysis_timing.json`(최근 10회, 읽기 실패 시 빈 이력).
    - 사용자 기록/이력: `manual_target`, `manual_scale_algorithm`, `table_selection`, `frame_analysis_*` 지정 4종, `encode_batch`/`encode_item`/`encode_progress`, `encode_output`/`encode_tag_name_history`, `data/analyzed_dirs.json`(볼륨 ID + 상대 경로 + `recursive`, 미연결 드라이브 옛 문자열 키 보존).
- **확인된 설계 근거**:
  - `AGENTS.md` 5절(손상 데이터 보존 불변식), `direct-encoding/HISTORY.md` 결정 28(캐시 비우기/배치 삭제가 완료 이력과 태그 이름 이력을 지우지 않음) 및 `HISTORY.md` 결정 30(스키마 불일치 시 테이블 `DROP` 금지, 실패 시에만 `.corrupt-<나노초>` 보존).
  - `OperationalError` 제외 사유: 잠금, 경로 오류, 디스크 부족은 손상이 아니므로 원본을 옮기지 않음(`analysis_connection.py`, `analysis_store_schema.py`).
- **기준 코드**: `analysis_connection.py`, `analysis_store_schema.py`, `frame_store_connections.py`, `encode_history.py`, `encode_output_history.py`, `sample_tuner_cache.py`, `analyzed_dirs.py`, `analysis_timing.py`

### 2.3 데이터 정리 및 영상별 지정 백업 보호 범위

- **현행 동작**:
  - **통합 데이터 정리(`DataCleanupService` + `DataCleanupController`)**:
    - 4범주 22개 항목(`encode` 3, `analysis` 8, `layout` 6, `settings` 5)과 6개 프리셋(`part_only`, `retry_encode`, `frame_only`, `reanalyze_fresh`, `reset_layout`, `reset_all`)을 제공한다.
    - 정리 범위는 `current`(현재 작업 폴더만, 경로 미지정 시 거부)와 `all`(전체 저장 데이터, 기록에 남은 경로만 대상이며 드라이브 전체를 훑지 않음)로 나뉜다.
    - **원본/진행중 보호**: 원본 영상은 어떤 항목에서도 삭제하지 않는다. `.part` 정리는 보호 대상(`is_protected_part`: 교체 대기, 교체 포기 실패, 열린 배치 진행 중)과 `.part` 접미사 아닌 경로를 제외하고 휴지통 함수(`QFile.moveToTrash`, 비-Qt 기본 `send2trash`)로만 옮긴다. 휴지통을 확인할 수 없는 드라이브(`DRIVE_UNKNOWN`, `DRIVE_REMOVABLE`, `DRIVE_REMOTE`)의 `.part`는 영구 삭제 위험 때문에 지우지 않고 남긴 뒤 개수를 안내한다.
    - **비생성/부분실패/실행중 차단**: DB 파일이 없으면 미리보기/실행 시 열어 빈 파일을 만들지 않는다. 한 항목이 실패해도 나머지를 계속 수행하고 사유를 집계한다. 영상 분석, 화질 분석, 인코딩 배치(교체 대기 재시도 포함) 실행 중이면 대화상자 열기와 실행 확정 직전에 2중 차단한다.
    - 실행 순서: 저장 데이터 실행 -> 분석/인코딩 메모리 재동기화 -> 화면/설정 초기화 -> 1회 저장 -> 상태 줄 표시.
  - **영상별 지정 백업(`designations_backup.py`)**:
    - 5종 지정(출력 해상도 직접 지정, 크기 조절 방식, 사용자 지정 활성 화면, 잘라내기 제외, 수동 VR 보호)을 `format = "video_scripts_designations"`, `version = 1` JSON으로 내보내고 불러온다.
    - 내보내기는 같은 폴더 `.part` 임시 파일에 쓴 뒤 `os.replace`로 원자적 교체한다.
    - 불러오기는 원본을 읽기 전용으로만 접근해 `(filesize_bytes, fingerprint)` 내용 키를 먼저 찾고(이름 변경 추적), 없으면 `(normcase(path), filesize_bytes)`로 매칭한다. 형식/버전 불일치는 `DomainValueError`로 거절하고, 개별 항목 미매칭/무효는 `unmatched`/`skipped_invalid`로 집계하며 나머지를 계속 적용한다. 다른 작업 폴더의 기존 지정은 보존하며 병합한다.
- **확인된 설계 근거**:
  - 휴지통 없는 드라이브 `.part` 보존: 정리 창은 영구 삭제 확인을 받지 않으므로 영구 삭제가 될 수 있는 파일은 남김(`cleanup_storage.py`, `data_cleanup_service.py`).
  - 기록 밖 `.part` 자동 삭제 금지: `.part`는 타 프로그램도 쓰는 확장자(`direct-encoding/HISTORY.md`).
  - 백업 형식 버전 1 유지: `scale_algorithm`은 같은 버전에 추가된 종류로 이전 백업 파일과 호환 유지(`designations_backup.py`).
- **기준 코드**: `data_cleanup_service.py`, `designations_backup.py`, `data_cleanup_controller.py`, `cleanup_storage.py`, `cleanup_ui_resets.py`, `encode_trash.py`

### 2.4 진단, 비정상 종료 감지, 로그 순환

- **현행 동작**:
  - **비차단 원칙**: 진단 준비/종료의 모든 단계는 `_guard()`로 예외를 흡수해 앱 시작과 종료를 막지 않는다. 시작 도중 실패하면 `_abort_startup()`으로 이미 설치한 자원만 원복한다(중복 설치로 빌려 온 훅은 `hooks_owned=False`로 원복 금지).
  - **순환 파일 로그 및 큐 격리**:
    - `data/logs/app.log`: `2 MiB` x 백업 3개, `FlushingQueueListener` 전용 스레드 기록(종료 시 최대 5초 대기).
    - `data/logs/dev.log`(개발자 모드): `2 MiB` x 백업 2개, `src.*` DEBUG + FFmpeg 명령 링 버퍼 O(1) 미러링.
    - `data/logs/encode_trace.log`(`encode_trace_keep`, 기본 켬): `3 MiB` x 백업 3개, `delay=True`. 영상 파일명은 내용 지문 앞 12자리(`f-<12hex>`, 48비트, 같은 배치 중복 시 `-2`) 또는 프로세스 무작위 32바이트 키 HMAC 앞 12자리로 가린다. 허용 필드 화이트리스트(`ALLOWED_FIELD_KEYS`, `ENUM_FIELD_KEYS`) 외 경로/사유/자유 문자열은 버린다. 개발자 모드 꺼짐 시 `propagate = False`로 원본 파일명 누출을 차단한다.
  - **비정상 종료 감지 및 보고서 조립**:
    - 인스턴스별 표식(`session-<pid>.json`)과 네이티브 로그(`native_crash-<pid>.log`, `faulthandler`, 상한 `1 MiB`)를 PID 단위로 분리해 동시 실행 덮어쓰기를 막는다(구 단일 `session.json` 호환 읽기 포함).
    - 다음 시작 시 `state != "clean"`이고 PID가 죽은 표식(Windows `OpenProcess` + `STILL_ACTIVE=259`, `ERROR_ACCESS_DENIED=5`는 생존 간주)을 감지하면 `crash_YYYYMMDD-HHMMSS/` 폴더에 `report.txt`, `previous_session.json`, `app_tail.log`(400줄), `native_crash_tail.log`(세션 오프셋 기준 최대 `256 KiB`), `breadcrumbs_tail.log`(최근 200건)을 조립하고 `CrashNoticeBar` 비차단 상단 막대로 알린다.
    - 보관 상한: 사고 폴더 최대 10개(`MAX_KEPT_REPORTS`), 사용자 요청 진단 zip(`diagnostic_YYYYMMDD-HHMMSS.zip`) 최대 5개(`MAX_KEPT_ARCHIVES`).
    - 정상 종료는 `atexit`에서 실행해 Qt 창 정리 중 네이티브 크래시도 포착하며, `faulthandler`를 닫은 뒤 자기 PID 소유 표식만 `clean`으로 쓰고 마지막에 파일 로그 큐를 비운다.
  - **브레드크럼, 멈춤 감시, 예외 훅**:
    - 브레드크럼: 메모리 링 버퍼 200건 + `breadcrumbs.log`(상한 `256 KiB`, 50줄마다 크기 검사, 시작 시 초과면 절반 꼬리 유지). 화이트리스트 로거 4개는 INFO 이상, 그 외는 WARNING 이상 미러링. 경로는 파일명만 남기고 오류 문구는 120자 1줄 절단.
    - 멈춤 감시: 개발자 모드(`configured` 또는 `VIDEO_SCRIPTS_DEV`)이고 `QApplication` 준비 뒤 시작. `100ms` 하트비트, `0.5초` 초과 시 메인 스레드 스택 + 타 스레드 최대 32개 x 마지막 6프레임을 1회 경고. 외부 도구용 `VIDEO_SCRIPTS_STALL_BEAT_FILE` 지원.
    - 예외 훅: `sys.excepthook`(`KeyboardInterrupt` 제외), `threading.excepthook`(`SystemExit` 제외), `sys.unraisablehook`, `qInstallMessageHandler` 설치 후 원본 체인 유지 및 즉시 flush.
- **확인된 설계 근거**:
  - 큐 리스너 분리: GUI 스레드에서 `os.stat`/`seek` 순환 검사 시 GIL 경합으로 화면 멈춤 발생(`logging_setup.py`).
  - `atexit` 종료 및 `faulthandler` 선종료 순서: Qt 창 정리 중 네이티브 크래시 포착과 미보고 스택 유실 방지(`diagnostics_qt.py`, `runtime.py`).
  - 48비트(12자리) 추적 토큰: 32비트(8자리)는 영상 1만 개에서 ~1% 충돌(`encode_trace_log.py`).
  - 멈춤 감시 타 스레드 스택 포함: 메인 스택이 `app.exec()`에서 얕게 끝나면 GIL 점유 스레드를 파악할 수 없음(`watchdog.py`).
- **기준 코드**: `logging_setup.py`, `src/core/diagnostics/` 14개 모듈, `diagnostics_qt.py`, `crash_notice_bar.py`

### 2.5 전역 UX 동작 정책

- **공유 핸들 잠금 해제(재생 중 파일 삭제/이름바꾸기 보호)**:
  - **현행 동작**: Windows에서 `CreateFileW`에 `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE`를 요청한 읽기 전용 핸들을 연다. GUI 재생기(`PreviewPlayback`, `FrameComparePlayer`)는 `open_shared_read_file()` -> `QFile(AutoCloseHandle)` + `QMediaPlayer.setSourceDevice()`로 넘기고, 소스를 비운(`setSource(QUrl())`) 뒤에만 `QFile.close()`한다. 프레임 스캔/비교 디코더(`frame_scan.py`, `frame_compare_decoder.py`)는 `open_shared_binary()`를 사용한다. 비-Windows나 열기 실패 시 기존 경로 열기로 대체한다.
  - **확인된 설계 근거**: 기본 열기가 삭제 공유를 막아 재생 중 인코딩 배치가 `WinError 32`로 `교체 대기`에 남는 문제 해결, 탐색 지연 동등 확인(`direct-encoding/HISTORY.md`, 결정 31).
  - **기준 코드**: `file_sharing.py`, `shared_file_handle.py`, `preview_playback.py`, `frame_compare_player.py`
- **창 활성화 외부 변경 점검 및 없는 파일 안내**:
  - **현행 동작**: 메인 창 `WindowActivate` 시 최소 `2.0`초 간격(`CHECK_MIN_INTERVAL_SEC`)으로 백그라운드 스레드에서 폴더 시그니처를 계산하고 GUI 스레드에서 비교/적용한다. 외부 드래그 완료(`150ms` 뒤), 없는 파일 안내, 인코딩 배치 종료 시에는 간격 없이 즉시 실행한다. 실행 중 추가 요청은 1회 대기하고, 인코딩 중에는 요청을 버린 뒤 배치 종료 시 1회 실행한다. 삭제만 있으면 `prune`(디스크 재프로빙 없이 행 제거 + 시그니처 갱신 + 재평가), 추가/변경이 있으면 기존 키프레임 포함 여부를 유지한 재분석을 실행한다. 없는 파일은 전체 누락 시 목록 재확인 안내, 일부 누락 시 제외 건수 안내를 띄운다. 외부 드래그는 `CopyAction` 전용이다.
  - **확인된 설계 근거**: 파일 감시 부재로 인한 유령 행/오안내 해소, 인코딩 중 충돌 방지(`direct-encoding/HISTORY.md`, 결정 32), `MoveAction` 제외로 원본 이동 및 매니페스트 불일치 방지(`table_drag.py`).
  - **기준 코드**: `external_resync.py`, `table_actions.py`, `table_drag.py`, `main_window.py`
- **다단계 되돌리기/다시 실행 및 선택 복원**:
  - **현행 동작**: `UndoHistory`는 최대 50단계(`MAX_UNDO_STEPS = 50`), 같은 `coalesce_key` 내 `800ms`(`UNDO_COALESCE_WINDOW_MS`) 연속 변경 병합(최종 상태가 `before`와 같으면 단계 제거)을 수행한다. 스냅샷은 설정, 예외/비활성 예외, 직접 지정(해상도/크기 조절 방식), 단축키, 테마, 분석 모드, 하위 폴더 포함, 설정 힌트, 검색어, 열 배치/프리셋/프리셋별 배치를 포함하며 `selected_filenames`는 비교에서 제외한다. 적용 시 반대편 스냅샷과 달라진 항목만 차분 반영한다. 일반 텍스트 입력창(`QAbstractSpinBox` 내부 제외)은 입력창 Undo/Redo로 위임하고, 작업 중이거나 임시 배치 보기(`view_override_active`) 중 표 화면을 바꾸는 단계는 차단한다. 작업 폴더 전환 시 스택을 비운다. 별도로 `SelectionHistory`(`Alt+Z`/`Alt+Y`)는 2개 이상 다중 선택이 해제/축소될 때만 기록하고 내부 동기화 중 변경은 무시한다.
  - **확인된 설계 근거**: 임시 보기 중 표 배치 불일치 방지, 자동 열 너비 변화의 타 단계 오염 방지(`undo_history.py`, `shortcuts_controller.py`).
  - **기준 코드**: `undo_history.py`, `shortcuts_controller.py`, `table_selection_keeper.py`
- **기타 완료 계획 졸업 분류 확인 (`P8`, 결정 24)**:
  - `codebase-cleanup/PLAN.md`의 영구 앱 동작 정책은 위 2.1절의 구 `"cui"` 섹션 무오류 로드(R5/`0-2c`)가 해당하며, 나머지 결정(R0~R8, D1~D12)은 개발 규칙(`AGENTS.md`, `REVIEW.md`), 구조 지도(`ARCHITECTURE.md`), 자동 검사 도구에 이미 반영되어 있다.
  - `direct-encoding` 결정 24(절전 방지, 완료 후 동작 카운트다운, 프로세스 우선순위, 같은 이름 처리)는 설정 스키마/승계는 `app-data-and-ux`에 걸치나 실제 실행 규칙은 `encoding.md`와 겹치므로 `1-2` 교차 중복 제거 시 경계 정리가 필요하다.

---

## 3. 미확인 Why 목록 (`P5` 사용자 확인 후보)

아래 항목은 현행 코드 동작은 확인되었으나 코드 주석, 기존 문서, 완료 계획서에서 설계 의도(Why) 또는 정책 정합성 근거가 확인되지 않아 `P5` 확인이 필요합니다.

| 번호 | 항목 | 현행 코드 동작 | 확인이 필요한 점 |
|---|---|---|---|
| **P5-AU-1** | 구 설정 키 승계 유지 정책 | `analysis.efficiency`, `keyframe_1s_overhead_rate`, `ui.scan_mode`, `name_conflict == "settings_subdir"` 승계 코드 유지 | `direct-encoding/PLAN.md` 2.3절("실사용자 0명, 하위 호환 불고려")과 달리 남아 있는 승계 코드를 영구 유지할지, 폐기 기준(예: 정식 릴리스 전 정리)을 둘지 |
| **P5-AU-2** | `config.json` 및 `analyzed_dirs.json` 손상 시 동작 | 파싱 실패 시 `.corrupt-<나노초>` 보존 없이 경고 로그 + 빈/기본값 폴백(파일 미덮어쓰기) | SQLite와 달리 JSON 설정/폴더 기록은 파일을 건드리지 않고 기본값 폴백만 두는 것이 의도된 정책인지 |
| **P5-AU-3** | 인코딩 완료 이력(`encode_output_history`) 정리 허용 | `DataCleanupService`에 `encode_output_history` 정리 항목 제공 | `direct-encoding/HISTORY.md` 결정 28 원문에는 "이력 비우기 메뉴는 만들지 않음"으로 기록됨. 통합 데이터 정리 허브 도입으로 이 방침이 대체(허용)된 것이 맞는지 |
| **P5-AU-4** | `IRREVERSIBLE_CATEGORY` 범위 | `data_cleanup_service.py`에서 `settings` 범주만 비가역 범주로 지정 | 범주 2의 영상별 지정 6종(`manual_targets`, `vr_overrides` 등)도 되돌릴 수 없는 사용자 데이터인데 `settings`만 별도 지정한 의도(`data_cleanup_dialog.py` 미열람분 포함 확인 필요) |
| **P5-AU-5** | `.corrupt-<나노초>` 복구의 단일 진입점 | `AnalysisConnection`에만 손상 보존 복구가 구현되어 있고 `FrameStoreConnections`/`EncodeHistory`/`EncodeOutputHistory`/`SampleTunerCache`에는 없음 | 같은 `video_cache.sqlite3`를 `AnalysisStore`가 먼저 연다는 전제로 단일 진입점만 둔 것인지, 독립 오픈 경로에서도 보존이 필요한지 |
| **P5-AU-6** | 주요 상수 수치의 근거 | `MAX_RECENT_DIRS=10`, `MAX_COLLAPSED_GROUP_LABELS=500`, `SQLITE_BUSY_TIMEOUT_SEC=5.0`, `WRITE_RETRY_ATTEMPTS=5`/`0.05s`, `ROW_CLEANUP_BUSY_TIMEOUT_SEC=0.2`, `REBUILD_DISK_MARGIN=2.0`, 로그 상한(`app` 2MiBx3, `dev` 2MiBx2, `encode_trace` 3MiBx3, `native_crash` 1MiB, `breadcrumbs` 256KiB/200건/50줄), 보고서 보관(사고 10개, 진단 zip 5개, 꼬리 400줄), `STALL_THRESHOLD_SEC=0.5`, `WATCHDOG_HEARTBEAT_MS=100`, `MAX_UNDO_STEPS=50`, `UNDO_COALESCE_WINDOW_MS=800`, `CHECK_MIN_INTERVAL_SEC=2.0`, `DRAG_SYNC_DELAY_MS=150`, `REVEAL_FOLDER_LIMIT=5` | 실측/경험치 기반인지 단순 초기 기본값인지(초기 기본값이면 정책 문서에 별도 Why 없이 현행 기준값으로만 기술) |

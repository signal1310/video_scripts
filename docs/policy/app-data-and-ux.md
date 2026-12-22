# 앱 데이터와 전역 UX 정책

설정 저장과 구 키 승계, SQLite 손상 보존과 지정 백업, 통합 데이터 정리 보호 범위, 진단과 로그 순환, 전역 UX 동작 경계를 다룬다.

- 수치는 설정 기본값 또는 코드 상수이며 설정 가능 항목은 `(설정)`으로 표시한다.
- 선정 이유 미확인 항목은 [마지막 절](#선정-이유-미확인-항목)에 모으며, 결함 후속 항목은 현행 경계만 사실대로 적고 불변식 위반을 승인 예외로 보지 않는다.
- 인접 문서: 판정/축소/예외 [판정 정책](evaluation.md), 프로빙/화질 분석/비교/미리 보기 편집 [분석 정책](analysis.md), 인코딩 실행/임시 파일 정리 창/태그와 이력 [인코딩 정책](encoding.md), 실측 근거 [실측 근거](calibration.md), 조작/단축키 [사용 가이드](../user_guide.md).

## 설정 저장, 키 승계와 설정 대화상자

- **현행 규칙**:
  - **저장과 JSONC 코덱**: 통합 설정 `data/config.json`(JSONC: `//`, `/* */`, 후행 쉼표 허용, 문자열 내부 보존)과 작업 폴더 `data/rootdir.txt`(다중 경로, 따옴표 밖 주석, 환경변수/홈 확장)를 임시 파일 교체로 원자적 저장한다. 저장 시 메타데이터 주석만 재생성해 미상 키와 수동 주석은 다음 저장에서 사라진다. `storage: "db"` 필드(`ui.manual_target_tiers`, `ui.scale_algorithms`)는 직렬화에서 빼고 SQLite를 단일 원본으로 쓴다.
  - **구 키 승계와 폐기 호환**: 새 키가 없을 때만 4종을 승계한다(`analysis.efficiency` -> `analysis.savings`/`analysis.encode`, `analysis.thresholds.keyframe_1s_overhead_rate` -> `keyframe_1s_increase_rate`, `execution.name_conflict == "settings_subdir"` -> `name_conflict = "number"` + `batch_subdir = True`, `ui.scan_mode` -> `ui.analyze_mode`). 폐기된 `"cui"` 섹션과 미상 키는 무오류 무시하고 옛 기본 출력 폴더(`_재인코딩결과`)는 재귀 스캔 제외 상수로 유지한다.
  - **정규화와 UI 상태**: 불리언 문자열 해석, 실수 4자리 반올림, 열거형 불일치 기본값 복원. 범위 클램핑은 `baseline_cq`, `concurrent_jobs`(0~4), `precise_tune_time_budget_sec` 3종이며 폴더명은 `/`, `\`, `:`, `.`, `..`를 차단하고 `encode_tag_name` 실패 시 기본값을 복원한다. `ui_state`는 최근 폴더 10개(주 폴더 선두, 중복 제거), 접힌 그룹 라벨 500개, 열 프리셋(`column_preset`, `column_preset_layouts`)을 유지한다. `ui.shortcuts`는 변경분만 저장하며 중복은 앞 항목 우선, `Enter` -> `Return`, `Shift+숫자` 기호 정규화를 적용하고 창 전용 그룹(`preview`, `compare`)은 전역에 바인딩하지 않는다.
  - **설정 대화상자 자동 저장과 초기화**: 5범주+검색 전체 결과로 입력마다 즉시 저장한다(퍼센트 역변환, 빈 문자열 기본값 복원; 작업 폴더는 비었거나 전부 실존하고 변경 시만 저장 후 최근 목록 갱신). 재표시/미리 보기 동기화 시 내부 `AppState` 사본을 최신화해 옛 값 덮어쓰기를 막고 항상 위는 소유자 전환으로 적용한다(판별 기준 [판정 정책](evaluation.md), 인코딩 탭 [인코딩 정책](encoding.md)).
  - **전체 초기화 경계**: 기본 `No` 확인 뒤 작업 폴더/최근 목록/레이아웃을 유지해 복원한다(`preserve_root_dir`/`recent_dirs`/`layout`). 현재 폴더의 검색/열 필터/정렬/행 묶기/접힘/칩 상태도 기본값으로 비워 현재 폴더 레코드에 기본값을 기록한다. 유휴 시 확인 문구에 없는 전체 폴더 DB 해상도/크기 조절 지정과 단축키까지 초기화되며 같은 실행 중 `Ctrl+Z` 복원 가능하다. 백그라운드 작업 중에는 판별 기준 패널과 함께 전체 초기화가 잠기고, 확인 창을 띄운 사이 작업이 시작되면 승인해도 `config.json` 변경과 신호 방출 전에 중단한다. 작업이 끝나면 열려 있는 설정 창의 전체 초기화를 다시 쓸 수 있다.
  - **검색, 레일, 스크롤, 단축키 캡처**: 검색은 공백 제거/소문자 부분 일치로 설정과 단축키를 찾고 정책 숨김 행을 빼며 일치 항목의 접힌 고급 구역을 펼친 뒤 해제 시 원래 범주/접힘을 복원한다. 폭 620px 미만에서 52px 아이콘 레일로 축소하며 범주별 스크롤을 기억하되 배치 전 최대 범위 0 상태는 덮지 않는다. 단축키 캡처는 `ShortcutOverride` 가로채기, 수식키 단독 무시, `Enter`->`Return`, 포커스 이탈/외부 클릭 취소를 적용하고 중복 시 확인(기본 `No`) 후 기존 명령을 해제한다.
- **설계 근거와 기각 대안**:
  - 임시 파일 교체는 강제 종료 손상 방지, `storage: "db"` 제외는 SQLite 단일 원본 유지용이다. `settings_subdir` 승계는 배치별 하위 폴더+번호 규칙 동치, `"cui"` 무오류 로드는 CUI 폐기 호환, `_재인코딩결과`는 옛 결과 재탐색 방지, 접힌 라벨 500은 파일 비대화 방지용이며 4종 승계 기한은 미확정이다.
- **기준 코드**: `src/core/`(`config.py`, `paths.py`, `workspace_paths.py`), `src/core/settings/`(`app_state.py`, `state_codec.py`, `ui_state.py`, `shortcuts.py`), `src/gui/settings/`(`settings_dialog.py`, `settings_field_bindings.py`, `settings_search_controller.py`, `settings_nav.py`, `settings_scroll_memory.py`, `shortcut_row.py`, `shortcuts_panel.py`)

## SQLite 저장소 손상 보존, 트랜잭션과 지정 백업

- **현행 규칙**:
  - **단일 DB 공존과 보존 구분**: `data/video_cache.sqlite3`(WAL, `synchronous = NORMAL`, 대기 5.0초)에 재생성 캐시(프로빙 내용/조회/위치, 화질 분석 캐시, 정밀 결정 캐시)와 사용자 기록/이력(해상도/크기 조절 지정, 표 선택, 표 보기 위치, 화질 분석 지정 4종, 인코딩 배치/항목/시계열, 완료/태그 이름 이력)이 공존한다. JSON 중 `data/analysis_timing.json`(최근 10회)은 캐시, `data/analyzed_dirs.json`(볼륨 ID+상대 경로+`recursive`, 미연결 드라이브 옛 키 보존)은 분석 완료 기록이다. 표 보기 상태는 `table_view_state`에 폴더별 JSON 사전(스키마 버전, 맨 위/포커스 파일명, 검색/열 필터/정렬/행 묶기/접힘/칩 상태, 미상 키 보존)으로 두고, 손상 행은 빈 사전으로 읽되 덮어쓰기 전에 원문을 `table_view_state_corrupt`에 `.corrupt-<나노초>` 이름(`corrupt_stamp`)으로 보존하며 더 높은 스키마 버전은 내리지 않는다.
  - **손상 보존과 스키마 이전**: `AnalysisConnection`은 열기/초기화 중 `OperationalError`(잠금, 경로, 디스크 부족)를 상위로 전파해 저장소를 비활성화하고, 그 밖의 `DatabaseError`만 DB 본체와 존재하는 `-wal`/`-shm`/`-journal`을 `.corrupt-<나노초>`로 `os.replace` 보존한 뒤 새 DB를 만든다. 분석 스키마 이전은 `DROP` 없이 `ALTER TABLE ADD COLUMN` 또는 공통 열 복사 재구성(DB 크기 2.0배 여유 부족 시 `OperationalError` 중단)을 쓰며 작업 기록과 지정 표를 건드리지 않는다(캐시 재사용/승격 [분석 정책](analysis.md) 참조).
  - **트랜잭션과 잠금 재시도**: `AnalysisConnection`/`FrameStoreConnections`는 COMMIT/ROLLBACK 실패로 트랜잭션이 남은 연결을 폐기한다. `EncodeHistory`/`EncodeOutputHistory`는 쓰기를 공용 `sql_transaction.transaction`으로 감싸고, 작업이 예외로 끝난 뒤 현재 스레드 연결이 `in_transaction`이면 그 스레드 연결을 맵에서 빼고 닫아 다음 작업이 새 연결을 쓰게 한다. 단발 조회는 `run_isolated`, UI 스레드 행 정리(`run_cleanup`)는 0.2초 타임아웃(실패 시 경고 후 건너뜀)을 쓴다. `FrameStoreConnections`, `EncodeHistory`, `EncodeOutputHistory`는 스레드별 연결과 `locked`/`busy` 5회 지수 백오프(`0.05 * 2^attempt`초) 재시도를 쓴다.
  - **현행 예외와 JSON 읽기 실패 경계**:
    - 이미 열린 연결의 사용 중 오류는 경고와 기본값으로 처리하며 그 시점에 `.corrupt-*`로 옮기지 않는다. 같은 DB를 직접 여는 `FrameStoreConnections`/`EncodeHistory`/`EncodeOutputHistory`/`SampleTunerCache`에는 개별 손상 보존 경로가 없다. 표 보기 상태 저장(`write_table_view_state`/`save_table_view_state`)과 직접 지정/크기 조절 방식 맵 저장(`write_manual_targets`/`write_scale_algorithms`, `save_manual_target_store`/`save_scale_algorithm_store`)은 성공 여부를 참/거짓으로 반환한다. 맵 저장이 거짓이면 `SessionPersistence`는 경고 로그를 남기고 `saved_manual_targets`/`saved_scale_algorithms` 저장 기준을 갱신하지 않아 다음 저장에서 다시 쓰며, 그 밖의 일반 저장/조회 지정 DB 쓰기 실패(`sqlite3.Error`/`OSError`)는 연결 계층이 경고 후 기본값을 반환해 상위 계층이 실패를 구분하지 못할 수 있다(전용 안내 없음). 데이터 정리의 저장 데이터 삭제는 `run_strict`로 오류를 올려 실패 항목으로 집계한다.
    - `data/config.json`과 `data/analyzed_dirs.json`은 파일 파싱 실패(`ValueError`) 또는 최상위 값 형식 불일치(`config.json`은 사전, `analyzed_dirs.json`은 목록이 아님) 시 원본을 `os.replace`로 `<원본>.corrupt-<나노초>` 이름에 옮겨 보존한 뒤 기본 `AppState()`/빈 목록으로 폴백해 후속 저장이 손상 원본을 덮지 않게 한다. 파일 존재 확인은 `os.stat`으로 하며 부재(`FileNotFoundError`)만 부재로 보고 그 밖의 `OSError`는 확인 불가로 보아 저장을 막는다. 옮긴 보존본을 다시 읽어 유효한 내용이면 원본 경로가 비어 있을 때 되돌리고 저장을 막으며, 손상임을 확인한 경우에만 차단을 푼다. 보존 `os.replace`가 `OSError`로 실패하거나 기존 파일 읽기 또는 상태 확인이 `OSError`로 실패하면 그 경로의 저장을 막아 원본 바이트를 유지한다. 차단 중 저장은 현재 파일 내용을 다시 확인해 부재면 차단을 풀고 기록하고, 유효한 내용이면 손상 파일로 옮기거나 덮지 않고 차단을 유지한 채 건너뛰며, 손상이면 보존을 다시 시도해 성공하면 그때 기록하고, 확인할 수 없으면 차단을 유지한 채 건너뛴다. 이후 유효한 파일을 읽거나 파일이 없어지면 차단을 푼다. 읽기나 상태 확인 `OSError`에서도 원본을 옮기지 않고 경고 로그와 함께 저장 차단을 건다.
  - **영상별 지정 백업**: `designations_backup.py`는 5종 지정(출력 해상도, 크기 조절, 수동 활성 화면, 여백 제외, 수동 VR)을 v1 JSON(`video_scripts_designations`, `.part` -> `os.replace`)으로 내보낸다. 불러오기는 원본 읽기 전용으로 `(filesize_bytes, fingerprint)` 우선 매칭(개명 추적) 후 `(normcase(path), filesize_bytes)`로 대체하며 형식/버전 불일치 거절, 미매칭/무효 건 집계 후 나머지를 병합(타 폴더 보존)한다. 현재 GUI 미연결이다.
- **설계 근거와 기각 대안**:
  - 작업 기록과 지정이 캐시와 같은 DB에 있어 손상 시 `.corrupt-<나노초>` 보존과 스키마 이전 `DROP` 금지를 둔다. `OperationalError` 제외는 잠금/경로/디스크 부족으로 정상 DB를 옮기는 사고 방지, 백업 버전 1은 기존 백업 호환용이다.
- **기준 코드**: `src/service/`(`analysis_connection.py`, `analysis_store_schema.py`, `analysis_work_records.py`, `analysis_table_records.py`, `analyzed_dirs.py`, `analysis_timing.py`, `designations_backup.py`), `src/service/frame_analysis/frame_store_connections.py`, `src/service/encode/`(`encode_history.py`, `encode_output_history.py`, `sample_tuner_cache.py`), `src/gui/controllers/session_persistence.py`

## 통합 데이터 정리와 보호 범위

- **현행 규칙**:
  - **범주, 프리셋과 범위**: 4범주(인코딩, 분석, 화면 배치, 설정)와 6종 프리셋을 제공한다. 범위는 `현재 작업 폴더`(미지정 시 비활성, 전체 고정)와 `전체 저장 데이터`(기록 경로만 대상, 드라이브 미순회)다.
  - **보호와 실행 순서**: 원본 영상과 인코딩 결과 파일은 삭제하지 않는다. DB 부재 시 빈 DB를 만들지 않으며 부분 실패 시 사유를 집계해 나머지를 계속 수행하되, 실패 항목은 지운 건수에서 빼고 결과 창에 실패 사유를 안내한다. 일반/화질 분석, 인코딩 배치(교체 대기 재시도 포함) 중에는 창 열기와 실행 직전 2중 차단한다. 실행 순서는 `저장 데이터 -> 메모리 재동기화 -> 화면/설정 초기화 -> 1회 저장 -> 상태 줄`이며 되돌리기 이력에 기록하지 않는다. 화면 갱신은 실제로 지운 항목만 반영하고 폐기 표시는 정리 범위의 폐기 기록만 해제한다.
  - **비동기 미리 보기와 실행 경계**: 화면/설정은 UI 스레드 즉시 계산, 저장 데이터 미리보기는 백그라운드 `QThread`가 세대 번호로 최신 결과만 반영한다(로딩 중 실행 잠금, 창 닫기 시 대기 없이 폐기, 실행 중 스레드 수거 보호). 저장 데이터 실행도 화면 밖 `QThread`에서 수행하고 창은 실행 중 안내를 보이는 닫기 불가 상태로 두며 중복 요청과 충돌 대화상자 동작을 막는다. 작업이 끝나면 화면 스레드에서 재동기화, 화면/설정 초기화, 1회 저장, 상태 줄, 결과 안내 순서로 반영하고 예상치 못한 실행 오류는 실행 상태를 풀고 오류 안내로 보여 준다. 종료 시 실행 중 정리 스레드는 완료만 기다리고 결과를 반영하지 않는다. 미리 보기의 저장소 조회 오류(`ValueError`, `OSError`, `sqlite3.Error`)만 0건으로 표시하고 실행 잠금을 해제한다.

| 선택 항목 | 경고 / 위험 버튼 | 확인 창(기본 `No`) |
|---|---|---|
| 설정 범주(`IRREVERSIBLE_CATEGORY`) | 있음 | 있음 |
| 완료 이력, 출력 해상도 지정, 크기 조절 지정 | 없음 | 있음 |
| 여백 제외, 수동 활성 화면, 수동 VR 지정 | 없음 | 없음 |
| 그 밖의 항목(`.part`, 캐시, 폐기 기록, 확인 표시, 화면 배치) | 없음 | 없음 |

  - **`.part`와 완료 이력 정리 경계**: `.part` 정리는 보호 대상(교체 대기, 교체 포기 실패, 열린 배치 진행 중)과 `.part` 외 경로를 빼고 휴지통(`QFile.moveToTrash`/`send2trash`)으로만 옮기며 미확인 드라이브(알 수 없음/이동식/네트워크)는 영구 삭제 위험으로 남기고 개수를 안내한다. `현재 작업 폴더` 범위는 하위 폴더의 기록 밖 `.part`도 이름 끝만으로 후보에 포함하므로([인코딩 정책](encoding.md)), 타 프로그램 파일이나 DB 재생성 뒤 보호 행이 없는 교체 대기 `.part`도 들 수 있다. 완료 이력 정리는 결과 지문과 완료 행만 지우며 파일 태그와 과거 태그 이름 이력은 유지한다([판정 정책](evaluation.md), [인코딩 정책](encoding.md)).
- **설계 근거와 기각 대안**:
  - 원본/결과 불가침, 휴지통 이동, 비동기 미리 보기와 드라이브 미순회 제한이 명시 근거다. 휴지통 미지원 드라이브 `.part` 보존은 영구 삭제 확인을 받지 않기 때문이다. 기록 밖 `.part` 자동 삭제 금지는 타 프로그램 확장자 충돌 방지 근거가 있으며, 명시적 정리의 출처 확인 범위와 완료 이력 정리 도입 배경은 별도 검토 대상이다.
- **기준 코드**: `src/service/data_cleanup_service.py`, `src/gui/dialogs/`(`data_cleanup_dialog.py`, `data_cleanup_preview_loader.py`), `src/gui/controllers/`(`data_cleanup_controller.py`, `cleanup_storage.py`, `cleanup_ui_resets.py`, `encode_trash.py`)

## 진단, 비정상 종료 감지와 로그 순환

- **현행 규칙**:
  - **비차단 원칙과 순환 로그(`data/logs/`)**: 진단 준비/종료 전 단계는 예외를 흡수해 시작/종료를 막지 않으며, 시작 실패 시 자신이 설치한 자원만 원복한다(빌려 온 훅 원복 금지).

| 로그 파일 | 상한 | 기록 방식과 내용 경계 |
|---|---|---|
| `app.log` | 2MiB x 3 | 전용 큐 리스너 스레드(종료 시 최대 5초 대기) |
| `dev.log` | 2MiB x 2 | 개발자 모드, `src.*` DEBUG + FFmpeg 명령 링 버퍼(전체 경로 포함) |
| `encode_trace.log` | 3MiB x 3 | `encode_trace_keep`(기본 켬), `delay=True`, 지문/HMAC 12자리(`f-<12hex>`, 중복 `-2`), 허용 필드 외 폐기, 개발자 모드 끔 시 전파 차단([인코딩 정책](encoding.md) 참조) |
| `native_crash-<pid>.log` | 1MiB | `faulthandler` PID별 분리 기록 |
| `breadcrumbs.log` | 256KiB / 200건 | 50줄마다 검사, 초과 시 절반 꼬리 유지, 허용 로거 4개 INFO+/외 WARNING+, 파일명만/오류 120자 1줄 절단 |

  - **추적 토큰 상태(`data/logs/encode_trace_tokens.json`)**: 이름 해시별 배치 토큰을 `.part` -> `os.replace`로 보존한다. 읽거나 해석하지 못한 파일은 `.corrupt-<나노초>`로 옮긴 뒤 새로 시작하고, 형식이 잘못된 항목만 버린다([인코딩 정책](encoding.md) 참조).
  - **비정상 종료 감지, 보고서와 진단 ZIP**: PID별 표식(`session-<pid>.json`, 구 `session.json` 호환)에 짧은 커밋 해시를 함께 기록하며 다음 시작 시 표식 정리보다 사고 감지를 먼저 실행한다. `state != "clean"`이고 PID가 죽은 표식(Windows `OpenProcess` 생존 확인, 접근 거부 생존 간주)이 있으면 `crash_YYYYMMDD-HHMMSS/`(최대 10개)에 보고서, 이전 표식, `app`(400줄)/`native`(오프셋 256KiB)/`breadcrumbs`(200건) 꼬리를 조립한다. 표식에는 실행 중 PyAV와 마지막으로 확인한 FFmpeg 버전이 알려지면 원자적으로 함께 기록하고, 기록 실패는 시작과 정상 동작을 막지 않는다. 보고서 본문에는 이전 실행 커밋 해시와 이전 표식에 기록된 PyAV/FFmpeg 버전(`[이전 실행 도구 환경]`)을 따로 싣고, `[실행 환경]`(앱 버전, 커밋, Python, 운영체제, 명령줄, 적재된 PyAV와 마지막으로 확인한 FFmpeg 버전)은 보고서를 만든 다시 시작한 프로세스의 환경임을 명시한다. 옛 표식에 없는 버전 필드는 빈 값으로 읽는다. 여러 건이면 최근 1건만 `CrashNoticeBar`로 알리고 보고한 표식/네이티브 로그를 지운다. 정상 종료는 `atexit`에서 `faulthandler` 종료 -> 자기 PID 표식 `clean` -> 로그 큐 비우기 순이다. 사용자 진단 ZIP(`diagnostic_YYYYMMDD-HHMMSS.zip`, 최대 5개)은 원본 로그를 자르지 않고 400줄 꼬리, 표식, 실행 환경을 묶으며 로컬 경로/환경 포함 가능성을 머리글에 안내한다.
  - **개발자 모드 격리, 멈춤 감시, 예외 훅**: 개발자 모드 `(설정, 기본 끔)`와 인코딩 진행 기록 보존 `(설정, 기본 켬)`은 다음 실행부터 적용하며 실행 중 설정 변경 로그는 `running_developer_mode` 기준으로 격리한다. 멈춤 감시는 개발자 모드(`configured` 또는 `VIDEO_SCRIPTS_DEV`)에서 `QApplication` 준비 뒤 100ms 하트비트/0.5초 초과 시 메인 스레드와 타 스레드 최대 32개 x 6프레임을 1회 경고한다(`VIDEO_SCRIPTS_STALL_BEAT_FILE` 지원). 예외 훅(`sys`/`threading`/`unraisable`/Qt 메시지 훅, `KeyboardInterrupt`/`SystemExit` 제외)은 원본 체인 유지 후 즉시 flush한다.
  - **작업 기록 창 3탭**: 비모달 `LogDialog`는 로그, FFmpeg 명령 기록, CSV 내보내기 3탭이다. 로그 탭은 최대 2000줄을 `weakref` 브리지로 받아 증분 추가/회전 시 첫 줄만 제거하며 화면 비우기는 파일을 유지한다. 명령 기록 탭은 코어 링 버퍼(2000건)를 `weakref` 구독해 200ms 묶음 갱신/시그니처 비교 생략을 적용하고 `source_path` 우선 파일명/전체 경로 툴팁과 영상 열 더블클릭 시 명령 복사 유지를 둔다. CSV 내보내기는 미리 보기(100행, 150ms)와 저장이 같은 스냅샷을 쓰며 GUI 스레드에서 표시 행/설정/상태 셀만 복사해 데몬 스레드에서 UTF-8 BOM(`utf-8-sig`) 저장한다(분석/저장 중, 0행 차단).
- **설계 근거와 기각 대안**:
  - 큐 리스너 분리는 GUI 스레드 순환 검사 GIL 멈춤 방지, `atexit`/`faulthandler` 선종료는 Qt 정리 중 네이티브 크래시 포착과 스택 유실 방지용이다. 사고 감지 선행은 PID 재사용 시 미보고 로그 삭제 방지, PID별 분리는 동시 실행 덮어쓰기 방지, 48비트(12자리) 토큰은 32비트의 1만 편 약 1% 충돌 회피, 타 스레드 스택은 GIL 점유 스레드 식별용이다.
- **기준 코드**: `src/core/`(`logging_setup.py`, `command_history.py`), `src/core/diagnostics/`(`paths.py`, `session.py`, `runtime.py`, `hooks.py`, `breadcrumbs.py`, `dev_logging.py`, `dev_report.py`, `encode_trace_log.py`, `encode_trace_tokens.py`, `encode_trace_locks.py`, `report.py`, `watchdog.py`), `src/gui/`(`diagnostics_qt.py`, `crash_notice_bar.py`, `logging_bridge.py`), `src/gui/settings/diagnostics_card.py`, `src/gui/dialogs/`(`log_dialog.py`, `command_history_panel.py`, `export_panel.py`, `exporters.py`)

## 공유 핸들 보호, 외부 변경 점검과 앱 수명 주기

- **현행 규칙**:
  - **Windows 공유 핸들 잠금 해제**: Windows에서 `CreateFileW`로 `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE` 읽기 전용 핸들을 연다. 재생기는 `open_shared_read_file` -> `QFile(AutoCloseHandle)` + `QMediaPlayer.setSourceDevice`로 넘기고 `setSource(QUrl())` 뒤에만 `QFile.close`로 해제한다. 프레임 스캔/비교 디코더는 `open_shared_binary`를 쓰며 비-Windows나 실패 시 경로 열기로 대체한다([분석 정책](analysis.md) 참조).
  - **외부 변경 점검과 없는 파일 안내**: 메인 창 `WindowActivate` 시 최소 2.0초 간격으로 백그라운드 폴더 시그니처를 계산해 화면 스레드에서 적용한다. 외부 드래그 150ms 뒤, 없는 파일 안내, 인코딩 종료 시 즉시 실행한다. 실행 중 추가 요청은 1회 대기, 분석 중 버림, 인코딩 중 버린 뒤 종료 시 1회 실행한다. 삭제만 있으면 재프로빙 없이 `prune`(행 제거+시그니처 갱신+재평가), 추가/변경은 기존 키프레임 포함을 유지해 재분석한다. 없는 파일은 전체 누락 시 목록 재확인, 일부 누락(복사/드래그) 시 제외 건수를 안내한다.
  - **시작/종료 순서와 워커 취소**: 시작 경로는 `주입 분류기 -> 유효 명시 인자 -> data/rootdir.txt` 순이다. 시작 직후 0ms로 복원/인코딩 재개 확인/표 포커스를 예약하고 1000ms 뒤 설정 창을 숨김 사전 생성한다. 메인 창 `Esc`는 일반/화질 분석을 즉시 취소하며, 분석 워커는 콜백마다 취소 확인해 `InterruptedError`로 중단하고 종료 시 3000ms 대기 후 미종료 시 `terminate()`와 1000ms 추가 대기한다(인코딩 워커 강제 종료 미사용, [인코딩 정책](encoding.md) 참조). 종료 순서는 `이벤트 필터 -> 테마 -> 레이아웃/선택 저장 -> 외부 점검 리셋 -> 복원 취소 -> 분석 워커 -> 미리 보기 -> 화질 분석 -> 전후 비교 -> 인코딩 -> 재평가기 -> 데이터 정리 -> 세션 DB -> 전역 표 공급자 -> 로그 브리지 -> 비모달 창`이다.
  - **세션 저장, 폴더 전환, 드래그 앤 드롭과 보조 UX**: 검색/필터/정렬/미리 보기/선택 저장은 500ms 디바운스를 쓰며 인코딩 임시 보기 중 평소 표시/선택/보기 위치/폴더 보기 상태 저장을 잠근다([인코딩 정책](encoding.md) 참조). 폴더 전환 시 이전 폴더의 선택/보기 위치와 검색/열 필터/정렬/행 묶기/접힘/칩 상태를 저장하고 편집/선택 이력과 대시보드는 초기화하며, 새 폴더의 저장된 보기 상태(처음 보는 폴더는 기본값)와 새 선택/보기 위치 복원 예약, 인코딩 재개 확인을 수행하며 다중 폴더에서 단일 교체 시 확인한다. 업그레이드 첫 실행에서는 설정 파일의 옛 `ui.filters`를 현재 폴더 레코드로 한 번만 옮기고 설정 쪽은 비운다. 폴더 드롭은 유휴 외부 로컬 폴더만 허용(`Shift`/`Ctrl` 추가). 경로 입력은 미변경/빈 값 원복, 미존재 시 입력 유지+오류 안내, 자동완성은 250ms 디바운스(시작 즉시) 뒤 데몬 스레드에서 하위 폴더 최대 200개를 자연 정렬한다(세미콜론 마지막 항목, 드라이브 루트 보정, IME 대응).
  - **비모달 창, 도움말, 테마/아이콘과 공용 제어**: 설정/작업 기록/도움말 창과 예외 규칙 팝오버는 세션 동안 재사용한다. 비모달 도움말(`help_dialog.py`)은 설정/단축키 사본으로 갱신하며 허용 밖 탭 첫 탭 복귀, 외부 링크 차단, 숨김 중 앵커 보류를 적용한다. 설정, 단축키, 테마 변경으로 다시 그릴 때 각 탭의 스크롤 위치를 유지하며 대기 중인 앵커가 있으면 앵커가 우선한다. `ThemeManager`는 Qt `colorScheme`->Windows `AppsUseLightTheme`->기본 다크 순 판정과 DWM 20/19 제목 표시줄 동기화를 수행한다. `icons.py`는 픽스맵을 재사용하고 QSS 아이콘은 내용 불일치/부재 시 사용자 캐시에 지연 생성하며 오류 시 기존 번들/빈 경로로 폴백한다. 대시보드는 재계산 중 흐림(0.55)으로 이전 값을 유지(제외 단축 1초 미만 `단축 없음`), 접이식 상단은 접힌 탭을 팝업 후 원위치 복원, `FloatingPopupFrame`은 무그랩으로 외부 클릭/`Esc`/비활성화 시 닫히며 창 경계 내 보정한다. 하단 바는 표시/선택 합계 전환과 진행 막대 중재(일반/화질 우선)를 맡는다.
- **설계 근거와 기각 대안**:
  - 공유 핸들은 삭제 공유 차단으로 재생 중 인코딩 배치가 `WinError 32` 교체 대기에 남던 문제를 해소하며 탐색 지연 동등을 확인했다. 외부 변경 점검은 삭제된 파일 행/오안내 해소와 인코딩 충돌 방지, 종료 시 외부 점검 선리셋은 종료 중 DB 재개방 방지, 설정 창 사전 생성은 첫 열기 지연 방지용이다.
- **기준 코드**: `src/core/file_sharing.py`, `src/gui/`(`shared_file_handle.py`, `main_window.py`, `window_composition.py`, `window_layout.py`, `theme.py`, `constants.py`, `shortcut_keys.py`), `src/gui/help/help_dialog.py`, `src/gui/styles/icons.py`, `src/gui/controllers/`(`external_resync.py`, `session_load.py`, `session_controller.py`, `session_persistence.py`, `task_runner.py`, `worker.py`, `dialog_coordinator.py`), `src/gui/widgets/`(`header_bar.py`, `path_autocomplete.py`, `bento_dashboard.py`, `collapsible_top_area.py`, `footer_bar.py`, `floating_popup.py`)

## 표 조작, 되돌리기, 필터와 상태 복원

- **현행 규칙**:
  - **행 조작, 외부 드래그와 메뉴**: 더블클릭 1개 재생, `Return`/`Enter` 선택 일괄 재생(10개 이상 확인), 빈 영역 선택 해제, 탐색기 열기 최대 5창. 외부 드래그는 실존 로컬 파일 중복 제거 `CopyAction` 전용(`MoveAction` 제외), 선택 행 비드래그 클릭 시 단일 선택 전환. 행 우클릭은 선택 포함 시 전체 선택, 아니면 클릭 행만 대상(비교/탐색기 1개)이다. 헤더 우클릭과 상단 메뉴(`menus/`)는 잠긴(파일명) 열/마지막 표시 열 숨김, 단일 현재 폴더 및 작업(일반 분석, 화질 분석, 인코딩 배치) 중 최근 폴더 선택/유휴 필수 명령/직접 지정(인코딩 지정, 인코딩 제외, 출력 해상도 지정, 크기 조절 방식 지정)과 직접 지정 모두 해제를 사유 툴팁(`작업 중에는 직접 지정을 변경할 수 없습니다.`)과 함께 차단하며(해상도/보간 메뉴는 열 때 갱신, 예외/HDR 지정 제외하되 자동 해제 허용), 행 우클릭 메뉴와 같은 잠금을 쓰고 직접 지정 컨트롤러도 같은 작업 상태에서 요청을 거절한다. 단축키 직접 지정 팝업과 되돌리기/다시 실행도 같은 작업 상태에서 직접 지정 변경을 막는다. 헤더 조작은 단일 열 편집으로 묶는다. 헤더 우클릭 메뉴는 클릭한 열의 필터 항목(열 클릭 때만), `열 표시`(화면 높이 안에서 스크롤), `열 프리셋`, `정렬 초기화`, `기본 열 너비, 표시, 순서 복원` 순으로 고정하고, `열 프리셋`은 보기 메뉴와 같은 적용 경로를 쓰며 지금 프리셋을 체크하고(직접 바꿔도 유지), 그 하위 메뉴의 `이 프리셋을 기본 배치로 되돌리기`는 바꾼 배치가 있을 때만 켠다. `기본 열 너비, 표시, 순서 복원`은 보기 메뉴와 같이 `기본` 프리셋으로 바꾸며 되돌린다.
  - **열 프리셋, 저장과 폭**: 6종 프리셋(기본, 화질, 사양, 인코딩, 구성, 전체)이 열 순서와 표시 집합을 정의한다. 열 상태는 `ColumnId` JSON v2로 미상 키 무시, 숨긴 열 폭 기억/복원(파일명 열 마지막 적용)을 수행하며 프리셋 사용자 배치는 폭 제외(`0`)로 공용 폭을 유지하고 기본 일치 시 키를 지운다. 0ms 지연 내용 폭 측정(표본 400행)은 파일명 열을 104~360px/뷰포트 남는 폭으로 채우고 사용자 조절/복원 열은 자동 축소하지 않으며 1회 열 너비 맞춤은 값 폭/최소 폭 기준이다. 좁게 보기는 행 높이(일반 32px/좁게 26px, 초기 34px)를 전환한다.
  - **다단계 되돌리기와 열 이력**: `UndoHistory`는 메모리 전용(파일 작업 미대상) 50단계, 같은 `coalesce_key` 800ms 병합(`before`와 같으면 제거) 후 차분 반영한다(`selected_filenames` 제외). 일반 텍스트 입력창(`QAbstractSpinBox` 제외)은 입력창 되돌리기로 위임하고 작업 중/임시 보기 중 표 변경을 차단하며 폴더 전환 시 비운다. `ColumnHistoryRecorder`는 헤더 조작과 열 메뉴를 `표시 -> 순서 -> 너비` 단일 단위로 기록하고 임시 보기 중 중단한다.
  - **필터, 검색 강조, 정렬과 행 묶기**: 필터 팝오버는 최대 1개이며 ENUM/CATEGORY 체크리스트, NUMBER 범위/미측정 4모드/구간 버킷, TEXT 4모드와 250ms 디바운스(닫기 시 확정)를 제공한다. 복원/설정 변경 시 `-`->`전체` 이관과 닫힌 값/버킷 밖 선택 값을 정리한다(수치 범위/미측정 유지). 검색은 150ms 디바운스(비우면 즉시)로 대소문자 무시 부분 일치/강조를 적용한다. 다중 정렬은 최근 클릭 열 우선 안정 정렬 스택이며 동일 폴더/파일명 재평가는 제자리 갱신 또는 영구 인덱스 이전(`layoutChanged`)으로 선택/포커스를 유지한다. 행 묶기(`VideoGroupProxyModel`)는 선택/탐색 불가 머리글 행을 삽입해 클릭 접힘과 키별 접힘(500건) 저장/지연 복원을 수행한다. 검색어, 열 필터, 정렬 스택, 행 묶기/접힘, 두 칩 상태는 폴더별 `table_view_state` 레코드에 저장해 폴더 전환과 앱 재시작 때 복원하고 처음 보는 폴더는 기본값으로 시작하며, 인코딩 임시 보기 동안에는 기록을 읽거나 쓰지 않는다([분석 정책](analysis.md), [인코딩 정책](encoding.md), [판정 정책](evaluation.md)).
  - **선택, 스크롤과 포커스 복원**: `SelectionHistory`(`Alt+Z`/`Alt+Y`)는 2개 이상 선택이 해제/축소될 때만 20단계 기록하며 내부 동기화 중 무시한다. `SelectionKeeper`는 모델 초기화 전후 파일명 선택/포커스와 외부 개명(`renamed_pairs`)을 매핑하며, 포커스 복원의 자동 스크롤이 스크롤 위치를 바꾸지 않도록 세로/가로 스크롤 값을 복원 전후에 보존한다. `PendingSelectionRestore`는 폴더 전환 시 1회 복원한다. 맨 위 행 복원은 재구성마다 세로 스크롤만 재고정(사용자 조작/표 비움/5000ms 해제), 뷰포트 복원은 포커스(5000ms, 선택 미변경) 뒤 가로 스크롤(1500ms)을 적용하며 맨 위 기준이 살아 있는 동안 포커스 복원이 스크롤 위치를 덮어쓰지 않는다. 포커스 정착 시간은 영상 행이 보이는 동안에만 흐르고 모든 그룹이 접힌 동안에는 예약을 유지해 펼칠 때 저장한 영상을 복원한다. 마지막으로 실제 영상 행이 포커스를 받은 파일명은 행 표시 여부와 무관하게 기억해 모든 그룹이 접힌 채 저장해도 설정과 폴더 표 보기 기록에 남기고, 그런 포커스가 없으면 이전 저장값을 유지한다. 폴더별 맨 위 행과 포커스 행 파일명은 `table_view_state`의 JSON 레코드에 기록해 폴더 전환 복원에 쓰고(사라진 파일명은 맨 위 행으로 대체), 열 프리셋/배치처럼 앱 재시작에 전역으로 쓰는 표시 값은 `config.json`을 유지한다.
- **설계 근거와 기각 대안**:
  - 외부 드래그 `MoveAction` 제외는 원본 이동과 매니페스트 불일치 방지, 임시 보기 중 열 이력/행 묶기 저장 차단과 자동 폭 변화 격리는 평소 표 설정 보호용이다. `VideoTableModel.data()`, `SortFilterProxyModel`, `delegates.paint()` 핫 패스에서는 임시 객체 할당이나 불필요한 호출을 피한다.
- **기준 코드**: `src/core/settings/undo_history.py`, `src/gui/controllers/shortcuts_controller.py`, `src/gui/menus/`(`dynamic_menus.py`, `menu_bar.py`, `menu_callbacks.py`, `manual_target_menu.py`, `menu_selection.py`), `src/gui/table/`(`video_table_view.py`, `table_actions.py`, `table_drag.py`, `table_context_menu.py`, `column_presets.py`, `column_layout_state.py`, `column_sizing.py`, `column_history.py`, `column_filter_popover.py`, `column_filter_values.py`, `proxy_model.py`, `table_model.py`, `table_grouping.py`, `table_selection_keeper.py`, `table_top_restore.py`, `table_viewport_restore.py`), `src/gui/widgets/`(`filter_bar.py`, `row_group_menu.py`)

## 선정 이유 미확인 항목

아래 항목은 현행 동작만 확인했다. 확인된 근거와 질문은 [선정 이유 확인 목록](reason-review.md) 4절의 같은 이름 행에서 검토한다.

| 확인 목록의 항목 | 이 문서의 절 | 이유를 확인하지 못한 내용 |
|---|---|---|
| 설정 승계 | 설정 저장 | 4종 구 키 승계 배경과 유지 기한 |
| JSON/SQLite 손상 | SQLite 저장소 손상 보존 | JSON 보존 차이, 읽기 실패 뒤 저장 허용, SQLite 사용 중 오류와 직접 개방 저장소 취급 차이 |
| 명시적 정리/초기화 | 설정 저장, 통합 데이터 정리 | 지정별 경고/확인 수준, 전체 초기화 포함 범위, 정리 창과 설정 창의 되돌리기 차이 |
| 기록 밖 `.part`/완료 이력 정리 | 통합 데이터 정리 | 기록 밖 `.part` 출처 확인 범위 변경 배경, 완료 이력 정리의 통합 창 편입 경위 |
| 저장 한도/재시도 | 설정 저장, SQLite 저장소 | 최근 폴더 10, 접힌 라벨 500, SQLite 대기 5초, 재시도 5회/0.05초, 행 정리 0.2초, 재구축 2배 |
| 로그/진단 | 진단, 비정상 종료와 로그 | 로그 상한(`app` 2MiBx3, `dev` 2MiBx2, `encode_trace` 3MiBx3, `native` 1MiB), 동작 기록 256KiB/200건/50줄, 보고서 10/ZIP 5/꼬리 400줄, 명령 2000건, 멈춤 0.5초/100ms |
| 되돌리기/저장/외부 점검 | 공유 핸들 보호, 표 조작 | 되돌리기 50단계/800ms, 세션 저장 500ms, 외부 점검 2초/드래그 뒤 150ms |
| 표/종료 | 공유 핸들 보호, 표 조작 | 대량 재생 10, 선택 기록 20, 탐색기 5창, 분석 워커 대기 3초/1초 |
| 설정/대화상자/위젯 주기 및 상한 | 설정, 진단, 공유 핸들, 표 | 설정 사전 생성 1000ms, 사이드바 620px/52px, 필터 250ms, 필터 바 150ms/220->140px/6px, 자동완성 250ms/200개, 명령 기록 200ms, 로그 2000줄, CSV 100행/150ms, 대시보드 0.55/1.0초, 스핀박스 10배/350ms/60ms |
| 표 표시/필터/복원 상수 | 표 조작, 되돌리기, 복원 | 호버 0.06, 표본 400행, 파일명 104\~360px, 행 높이 34/32/26px, 폭 캐시 5만자/8글꼴, 최소 열 폭 36px, 가로 스크롤 20px, 복원 5000ms/1500ms, 헤더 7.5pt/38px/56px/6px, 팝오버 280\~440px/230/196px, 수치 버킷 11종 |

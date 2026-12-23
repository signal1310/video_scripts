# 프로젝트 구조 및 아키텍처 (`docs/architecture.md`)

`video_scripts`의 **계층 경계**, **패키지 지도**, **핵심 실행 흐름**, **데이터 저장소**, **자동 검증** 기준 문서입니다. PyQt6 데스크톱 GUI(`src/gui/`)가 UI 무관 세션(`ClassifierSession`)과 서비스(`src/service/`), 순수 도메인(`src/core/`)을 단방향 호출하는 순수 3계층 구조이며, 개별 모듈 상세는 각 모듈 독스트링에 위임합니다.

---

## 1. 핵심 설계 원칙

1. **순수 3계층 단방향 의존성 (`gui` -> `service` -> `core`)**
   - `src/core/`: 도메인 모델, 설정, 프로빙 파싱, 판정 정책, 화질 분석, 인코딩 계획/사후 검증, 진단. 상위 계층과 PyQt6 임포트 금지.
   - `src/service/`: 캐시, SQLite 저장소, `ClassifierSession`, 화질 분석/전후 비교/정밀 결정/인코딩 조율. `gui`와 PyQt6 임포트 금지.
   - `src/gui/`: PyQt6 UI, 표, 미리 보기/비교, 설정/도움말/인코딩 대화상자, 컨트롤러와 워커.
   - 임포트 방향과 PyQt6 비의존은 `tests/tools/test_architecture.py`가 자동 검증합니다.

2. **1단계 도메인 패키지 기준과 테스트 미러**
   - `src/<계층>/` 아래는 기능 영역별 하위 패키지 한 단계까지만 둡니다. `core` 영역끼리 임포트 금지(공용 어휘만 `core/` 직속), `gui` 영역 간 순환 금지.
   - 영역 패키지: `core/analysis`, `core/diagnostics`, `core/encode`, `core/evaluation`, `core/settings`, `service/encode`, `service/frame_analysis`, `gui/compare`, `gui/controllers`, `gui/encode`, `gui/help`, `gui/menus`, `gui/preview`, `gui/settings`, `gui/table`. 공용 패키지는 `gui/widgets`(범용 위젯), `gui/dialogs`(대화상자), `gui/styles`(테마 자원).
   - `tests/`는 `src/` 패키지 구조를 따르며(`tests/tools/`는 구조/메타/위생 검증 전용), 공용 도우미는 `tests/` 직속에 둡니다.

3. **4대 도메인 불변식과 병렬 중단**
   - **비파괴 분석/인코딩**: 분석은 원본을 변경하지 않습니다. 인코딩은 `.part` 출력과 사후 검증 통과 뒤에만 배치하고 기존 파일 덮어쓰기를 금지합니다(별도 폴더 저장에서 덮어쓰기를 명시 선택한 경우에만 사후 검증 통과 후 원자적 교체 허용, 보관 폴더 예외 없음). 배치 실패 시 원본과 결과를 모두 보존합니다.
   - **재처리 방지**: 완료 결과는 `encode_output` 이력에 기록하고 설정에 따라 재인코딩 태그(키워드, 상세 값 `video_scripts_encode`)를 남깁니다. 태그, 상세 값, 이력 중 하나라도 일치하면 직접 지정 없이 재인코딩 대상에 넣지 않습니다.
   - **손상 데이터 보존**: 사용자 기록 저장소가 손상되면 `.corrupt-<나노초>`로 보존 후 새로 만듭니다(재생성 가능한 캐시 제외).
   - **건너뜀 사유와 중단 제어**: 지원 범위 밖이나 근거 부족 영상은 사유를 남기고 건너뜁니다. 워커는 Qt 객체에 접근하지 않으며 `threading.Event`로 `ffprobe`/`ffmpeg` 프로세스를 즉시 회수합니다.

---

## 2. 전체 시스템 구성도

```mermaid
flowchart TD
    ENTRY["진입점 (python -m src / src.gui)"] --> MW["MainWindow (src/gui/main_window.py)"]

    subgraph GUI["src/gui/ (PyQt6)"]
        MW --> UI["화면 (widgets, menus, styles, table, settings, help, preview, compare, dialogs)"]
        MW --> CTRL["컨트롤러 (Session, TaskRunner, ReportEvaluator, FrameAnalysis, FrameCompare, Encode, DataCleanup)"]
    end

    subgraph SERVICE["src/service/ (오케스트레이션, 저장소)"]
        SESS["ClassifierSession / VideoClassifierService / TableCache"]
        STORES["SQLite 저장소 (Analysis, FrameAnalysis, SampleTuner, EncodeHistory, EncodeOutput)"]
        FRAME["FrameAnalysisService / FrameCompareService (service/frame_analysis)"]
        ENC["EncodeRunner / SampleTunerService (service/encode)"]
        CLEAN["DataCleanupService / analyzed_dirs / analysis_timing"]
    end

    subgraph CORE["src/core/ (순수 도메인)"]
        CBASE["공용 어휘 (models, config, smart_action, resolution_tiers, encoder_specs, quality_target)"]
        CSUB["영역 (analysis, evaluation, encode, settings, diagnostics)"]
    end

    subgraph EXT["외부 도구, OS, 데이터"]
        FF["ffprobe / ffmpeg"]
        OS["PyAV / psutil / Windows API (볼륨, 절전, 공유 핸들, MP4 Xtra)"]
        DATA["data/ (config.json, rootdir.txt, video_cache.sqlite3, json, logs/)"]
    end

    CTRL --> SESS
    CTRL --> FRAME
    CTRL --> ENC
    CTRL --> CLEAN
    SESS --> STORES
    FRAME --> STORES
    ENC --> STORES
    CLEAN --> STORES
    SESS --> CSUB
    FRAME --> CSUB
    ENC --> CSUB
    GUI --> CBASE
    GUI --> CSUB
    CSUB --> FF
    CSUB --> OS
    FRAME --> OS
    STORES --> DATA
    CLEAN --> DATA
    CSUB --> DATA
```

---

## 3. 계층별 도메인 패키지 지도

### 3.1. 진입점

| 경로 | 책임 | 비고 |
| --- | --- | --- |
| [src/__init__.py](../src/__init__.py) | 최상위 패키지 초기화 | 재수출 없음 |
| [src/__main__.py](../src/__main__.py) | `python -m src` 진입점 | `src.gui.run_gui()` 호출 |
| [src/gui/__main__.py](../src/gui/__main__.py) | `python -m src.gui` 진입점 | `src.gui.run_gui()` 호출 |

### 3.2. `src/core/`

`core/` 하위 영역끼리는 임포트하지 않습니다(`core/` 직속의 `__init__.py`, `command_history.py`, `messages.py`, `quality_probe.py`만 일부 하위 영역 참조).

| 패키지 | 책임 | 대표 진입점 | 의존 방향 |
| --- | --- | --- | --- |
| `core/` 직속 | 모델, 코어 설정 69개(`CORE_SETTING_COUNT`), 판정 어휘, 코덱 가중치, 해상도 규격/보간, FFmpeg가 거부하는 원본 색 태그 보정, 인코더 명세, 화질 기준값/샘플 구간, MP4 `Xtra`, 경로, 공유 핸들, 확인한 외부 도구 버전 공유 상태, 포맷/ETA/정렬/로깅/명령 기록 | `models.py`, `config.py`, `smart_action.py`, `resolution_tiers.py`, `color_tags.py`, `encoder_specs.py`, `quality_target.py`, `probe_parser.py`, `runtime_tools.py` | stdlib, 일부 `core/*` |
| `core/analysis/` | 병렬 `ffprobe`/취소 회수, 파일 탐색/지문/볼륨/저장 장치, 화질 분석 규칙/9지점 휘도/평탄 여백/HDR 톤 매핑/다중 규격 `split` SSIM, 전후 비교 기하/명령 | `prober.py`, `file_manager.py`, `storage_probe.py`, `frame_analysis.py`, `frame_crop_region.py`, `frame_analysis_runner.py`, `frame_metric_stages.py`, `frame_compare.py` | `core/` 직속, `ffprobe`/`ffmpeg`, `PyAV`, WinAPI |
| `core/evaluation/` | 정책 체인 판정, `B_opt` 화질 등급, 출력 해상도 후보 선택, 예상 용량, AST 예외 규칙, 품질값 정밀 결정 순수 탐색 | `evaluator.py`, `classification_policy.py`, `downscale_resolver.py`, `size_estimator.py`, `exception_rules.py`, `sample_tuner.py` | `core/` 직속 |
| `core/encode/` | 스트림 배치, 인코딩 계획/FFmpeg 인자, 인코더 시험, 진행 파싱/조기 중단/ETA 예측, 사후 검증/결정 기록/임시 파일 판정, 결과 지문, 프로세스/절전 제어 | `encode_plan.py`, `ffmpeg_command.py`, `encode_gate.py`, `encode_process.py`, `encode_paths.py`, `encode_fingerprint.py`, `power_state.py` | `core/` 직속, `ffmpeg`, `psutil`, WinAPI |
| `core/settings/` | GUI 상태(`UiState`, `UiFilterState`, `UiLayoutState`, `UiPreviewInfoState`), 미리 보기 정보, 89종 단축키, 되돌리기, `config.json` JSONC 입출력 | `app_state.py`, `state_codec.py`, `ui_state.py`, `shortcuts.py`, `undo_history.py` | `core/` 직속 |
| `core/diagnostics/` | 인스턴스별 세션 표식, 비정상 종료 보고서, 네이티브 로그, 브레드크럼, `dev.log`/`encode_trace.log`, 멈춤 감시, 진단 zip | `runtime.py`, `report.py`, `dev_logging.py`, `encode_trace_log.py`, `encode_trace_locks.py`, `encode_trace_tokens.py`, `watchdog.py`, `dev_report.py` | `core/` 직속 |

### 3.3. `src/service/`

| 패키지 | 책임 | 대표 진입점 | 의존 방향 |
| --- | --- | --- | --- |
| `service/` 직속 | 분류 세션, 폴더 캐시(`TableCache`), 4단계 프로빙, 영구 분석 SQLite 저장소, 내용 키 지정 이관/백업, 데이터 정리 | `session.py`, `classifier_service.py`, `analysis_store.py`, `analysis_connection.py`, `analysis_probe_repository.py`, `analysis_work_records.py`, `analysis_probe.py`, `data_cleanup_service.py` | `core/*`, `service/encode`, `service/frame_analysis` |
| `service/frame_analysis/` | 화질 분석 배치(spawn 풀)와 캐시 재사용 판정, 화질 결과 SQLite 저장소와 스키마, 연결 소유/내용 행 입출력/영상별 지정, 전후 비교 디코더와 프레임 추출 실행 | `frame_analysis_service.py`, `frame_analysis_store.py`, `frame_store_connections.py`, `frame_record_repository.py`, `frame_designation_repository.py`, `frame_analysis_schema.py`, `frame_compare_service.py`, `frame_compare_decoder.py` | `core/*`, `service/` 직속, `service/encode` |
| `service/encode/` | 배치/항목/진행 시계열/완료 지문 이력, 이어서 인코딩, 정밀 결정 실행과 결과 캐시/크기 예측/자동 품질 단계, 배치 제어와 항목 실행, 사후 검증과 비파괴 배치/교체 대기 재시도와 행 조정, 동시 실행/일시중지/조기 중단/경로 예약/태그 입출력, 예정 명령, 임시 파일 정리 | `encode_service.py` (`EncodeRunner`), `encode_batch_control.py`, `encode_item_execution.py`, `encode_gate_placement.py`, `encode_history.py`, `encode_output_history.py`, `encode_quality_stage.py`, `encode_precise_tune.py`, `sample_probe_measurement.py`, `encode_placement.py`, `encode_preview.py`, `sample_tuner_service.py` | `core/*`, `service/` 직속 |

표 선택 기억과 표 보기 상태(JSON 병합, 위치 정리, 손상 원문 보존)는 `analysis_table_records.py`의 `TableRecordRepository`가 맡고, `analysis_work_records.py`는 영상별 지정 저장만 맡습니다.

### 3.4. `src/gui/`

`gui/` 하위 패키지 간 순환은 금지됩니다(`test_architecture.py`). 인코딩 화면은 `gui/encode/`, 전후 비교 창은 `gui/compare/`에 모여 있고, `gui/dialogs/`에는 공용 대화상자가 배치되어 있습니다.

| 패키지 | 책임 | 대표 진입점 | 의존 방향 |
| --- | --- | --- | --- |
| `gui/` 직속 | `QApplication` 부트스트랩, `MainWindow` 런타임/호스트와 메뉴 명령과 표 표시 조립, 창 생존 외부 연결(테마 신호, 로그 브리지, 앱 이벤트 필터, 표 툴팁/우클릭 공급자, 헤더 우클릭 열 프리셋 적용/복원/활성 키 공급자)의 등록과 승인된 종료 해제, 표와 미리 보기 배선, 열 표시 조율, 테마, `call_later`, Qt 로그/진단 어댑터, 비정상 종료 막대, 무대 배경/건너뜀 규칙, 내장 재생기 실패 판정과 안내 문구 | `__init__.py` (`run_gui`), `main_window.py`, `window_composition.py`, `window_layout.py`, `theme.py`, `constants.py`, `playback_failure.py` | `core/*`, `service/` 직속, `gui/*` |
| `gui/controllers/` | 세션/시작 로드/상태 저장/되돌리기, 시작 복원, `QThread` 분석/재평가/외부 재동기화, 화질 분석/직접 지정/단축키, 인코딩 워커/결과 조작, 진행 창과 메인 표 임시 보기 배선, 전후 비교 라우팅, 대화상자/정리 조율 | `session_controller.py`, `session_load.py`, `session_persistence.py`, `task_runner.py`, `report_evaluator.py`, `frame_analysis_controller.py`, `frame_result_state.py`, `frame_compare_controller.py`, `encode_coordinator.py`, `encode_controller.py`, `data_cleanup_controller.py`, `cleanup_storage.py`, `cleanup_ui_resets.py` | `core/*`, `service/*`, `gui/*` |
| `gui/table/` | 42열 모델/스키마/포맷/툴팁/예정 인자 캐시, 검색/자연 정렬/필터/행 묶기 프록시, 열 프리셋/맞춤/좁게 보기/되돌리기, 델리게이트, 우클릭/드래그/복원, 헤더 우클릭 메뉴(필터, 스크롤 열 표시와 열 프리셋 하위 메뉴) | `table_model.py`, `video_table_view.py`, `proxy_model.py`, `table_grouping.py`, `column_presets.py`, `table_context_menu.py` | `core/*`, `service/encode`, `gui/` 직속, `menus`, `styles`, `widgets` |
| `gui/menus/` | 메인 메뉴바(`파일`, `편집`, `보기`, `분석`, `인코딩`, `도움말`), 동적 최근 폴더/열 표시, 출력 해상도/크기 조절 방식 지정 메뉴 | `menu_bar.py` (`MainMenuController`), `menu_callbacks.py`, `manual_target_menu.py`, `scale_algorithm_menu.py` | `core/*`, `gui/` 직속, `styles`, `widgets` |
| `gui/preview/` | 내장 미리 보기 창 수명 관리, 일반/전후 비교 단일 창 전환, 공용 재생 바와 접은 전후 비교의 재생 바 겹침, 영상 위 정보 표시, 여백 미리 보기/활성 화면 직접 편집, 설정 패널, 전용 선택 목록/단축키 안내/재생 위치 슬라이더 | `preview_controller.py`, `video_preview_window.py`, `preview_modes.py`, `preview_crop_editor.py`, `preview_bindings.py`, `crop_overlay.py`, `preview_settings_panel.py`, `choice_menu.py`, `shortcut_guide_popover.py`, `track_slider.py` | `core/*`, `gui/` 직속, `compare`, `styles`, `table`, `widgets` |
| `gui/settings/` | 5범주 설정 창, 통합 검색, 비모달 판별 기준 튜너, 비트레이트 기준점 연동/해설, FFmpeg/인코더 상태, 단축키 캡처, 진단 카드 | `settings_dialog.py`, `settings_pages.py`, `criteria_tuner_panel.py`, `shortcuts_panel.py`, `execution_sections.py`, `baseline_bitrate_link.py` | `core/*`, `gui/` 직속, `styles`, `widgets` |
| `gui/help/` | 4탭 사용 가이드(`프로그램 안내`, `판정 원리`, `고급 활용`, `용어 사전`), 설정값 기반 동적 예시, 용어 사전 데이터 | `help_dialog.py`, `help_concepts_page.py`, `glossary_data.py` | `core/*`, `gui/` 직속, `settings`, `styles`, `table` |
| `gui/encode/` | 3탭 인코딩 진행 창, 진행 집계/상태 전이, 요약 탭과 시작 전 브리핑/완료 성적 카드, 영향 트리/대기열, 확인/재개/카운트다운/정리 대화상자, 실시간 비트레이트 그래프, 배치 보기 띠 | `encode_progress_window.py`, `encode_progress_state.py`, `encode_summary_view.py`, `encode_summary_brief.py`, `encode_summary_cards.py`, `encode_progress_layout.py`, `encode_cleanup_window.py`, `bitrate_graph.py`, `batch_view_banner.py` | `core/*`, `service/encode`, `gui/` 직속, `styles`, `table`, `widgets` |
| `gui/compare/` | 전후 비교 뷰/상단 바/상태 표시, OpenGL 셰이더 캔버스, 화면 변환 상태(맞춤/이동/확대/분할), 재생 엔진과 재생 규칙, 프레임 추출 워커, 비교 메타/스타일/단축키/배치 | `frame_compare_view.py`, `frame_compare_canvas.py`, `frame_compare_viewport.py`, `frame_compare_top_bar.py`, `frame_compare_player.py`, `frame_compare_worker.py` | `core/*`, `service/frame_analysis`, `gui/` 직속, `menus`, `styles`, `widgets` |
| `gui/dialogs/` | 실시간 예외 규칙 팝오버와 규칙 목록 조작 줄, 작업 기록/FFmpeg 명령 기록/CSV 내보내기, 데이터 정리 창 | `exception_rules_dialog.py`, `log_dialog.py`, `data_cleanup_dialog.py` | `core/*`, `service/` 직속, `gui/` 직속, `settings`, `styles`, `table`, `widgets` |
| `gui/widgets/` | 헤더 바/경로 자동완성/분석/인코딩 버튼, 4카드 대시보드, 필터 바/칩/접힘, 접히는 상단, 푸터 바, 공용 팝업, 가로 흐름 배치 | `header_bar.py`, `bento_dashboard.py`, `filter_bar.py`, `filter_bar_collapse.py`, `footer_bar.py`, `flow_layout.py` | `core/*`, `gui/` 직속, `styles` |
| `gui/styles/` | 다크/라이트 팔레트 토큰, 영역별 QSS 조립, 메뉴 표시기, SVG 아이콘 지연 색칠 캐시(`src/gui/assets/icons/`) | `palettes.py`, `stylesheet.py`, `icons.py` | `gui/` 직속 |

`gui/controllers/encode_start_planner.py`는 인코딩 시작 준비(대상 선택, 브리핑 계획, 시작 항목 상태)를 `EncodeCoordinator`에서 나눠 맡습니다. `gui/controllers/encode_resume_prompt.py`는 이어서 인코딩 확인(폴더 안 미완료 배치 찾기, 폴더당 한 번 묻기, 분석 중 재확인 연기)을 나눠 맡고, 이어서 실행은 `EncodeCoordinator`가 콜백으로 받습니다. `gui/controllers/encode_window_wiring.py`는 진행 창과 메인 표 임시 보기의 생성, 표시, 전후 비교 소유자 전달을 나눠 맡습니다. `gui/controllers/encode_run_tracker.py`는 실행 이벤트(상태, 배치 종료, 일시중지, 교체 대기 사용자 동작 결과)를 배치 상태 저장소, 진행 창의 행, 결과 목록으로 옮기는 일을 나눠 맡고, 진행 창은 `ProgressWindowAccess` 프로토콜로만 다룹니다. `gui/controllers/frame_analysis_wiring.py`는 화질 분석 컨트롤러와 메인 창, 최소 규격 팝업 오버레이 배선을 상태 없이 연결합니다. `gui/controllers/frame_analysis_progress.py`는 화질 분석 실행별 진행 표시와 실시간 결과 묶음 반영을 `FrameAnalysisProgressPresenter`로 나눠 맡고, 컨트롤러가 현재 실행 여부와 부분 결과 반영 콜백을 넘깁니다. `window_layout.py`의 `attach_table_display`는 헤더 우클릭 메뉴의 `열 프리셋` 항목이 보기 메뉴와 같은 `TableDisplayCoordinator.apply_preset` 경로를 쓰도록 열 프리셋 적용/판정 공급자를 등록하고, 창 종료 시 `window_composition.py`가 해제합니다. `gui/controllers/settings_change_controller.py`는 설정 대화상자, 미리 보기, 예외 규칙 신호를 세션과 화면에 반영하고 전체 초기화, 초기화 직전 스냅샷, 되돌리기 기록을 조율합니다.

---

## 4. 3대 핵심 실행 흐름

### 4.1. 프로빙, 평가, 실시간 재평가

```mermaid
sequenceDiagram
    participant UI as "MainWindow / TaskRunner"
    participant Session as "ClassifierSession"
    participant Probe as "analysis_probe + AnalysisStore"
    participant Prober as "prober + probe_parser"
    participant Eval as "VideoEvaluator"

    UI->>Session: get_summary_report(ensure_keyframe)
    Session->>Probe: probe_directory_with_store()
    Probe->>Probe: 1~3단계 SQLite 조회 (위치 -> 파일명 -> 내용 지문)
    alt 미적중 또는 키프레임 미측정
        Probe->>Prober: probe_files() (병렬 ffprobe, 취소 감시)
        Prober-->>Probe: video_props / video_location 저장
    end
    Session->>Session: sync_designations()
    Session->>Eval: evaluate_batch(props, config, rules, active_frames, encoded_evidence)
    Eval-->>UI: SummaryReport -> VideoTableModel / BentoDashboard
```

- **4단계 캐시와 복원**: 볼륨 위치 -> 파일명 -> 내용 지문 순 재사용 후 미적중 파일만 `ffprobe` 실행. 시작 복원(`RestoreModeResolver`)은 `analyzed_dirs.json` 확인 뒤 앞 두 단계만 읽기 전용 조회합니다.
- **실시간 재평가**: 기준/예외/직접 지정 변경 시 `ReportEvaluator`가 백그라운드에서 `cached_report_job()`으로 `ffprobe` 없이 `evaluate_batch()`만 재실행합니다.

### 4.2. 화질 분석 및 전후 비교

```mermaid
sequenceDiagram
    participant UI as "FrameAnalysis / FrameCompare Controller"
    participant FASvc as "FrameAnalysisService"
    participant FAStore as "FrameAnalysisStore"
    participant Runner as "analyze_frames"
    participant FCSvc as "FrameCompareService"
    participant View as "VideoPreviewWindow / FrameCompareView"

    UI->>FASvc: 화질 분석 또는 여백 감지 배치
    FASvc->>FAStore: 내용 키 + 버전 캐시 조회
    alt 미적중
        FASvc->>Runner: 1단계 9지점 키프레임 스캔 (spawn 풀 픽셀 판정)
        opt 전체 화질 분석 (crop_only 아님)
            Runner->>Runner: 2단계 1패스 split SSIM -> 3단계 VMAF (SSIM 대체)
        end
        FASvc->>FAStore: 건별 즉시 저장 (취소 시 완료분 보존)
    end
    FASvc-->>UI: 표 재평가 (활성 화면, 축소 후보, 측정 지표)

    UI->>FCSvc: 전후 비교 (인코딩 결과 또는 축소 왕복)
    FCSvc-->>View: PyAV 메모리 디코더 (회전/미지원 시 FFmpeg BMP) -> OpenGL 셰이더 캔버스
```

- **GIL 격리와 단일 창 왕복**: 픽셀 여백 판정(`frame_scan.py`, `frame_margins.py`)은 배치 수명 `spawn` 프로세스 풀로 분리합니다. 미리 보기와 비교 창은 시점/재생/배속/음량/배경을 이어받으며 100% 이상 확대는 `frame_compare_gl.py` 셰이더로 그립니다.

### 4.3. 직접 인코딩, 정밀 결정, 사후 검증, 이력

```mermaid
sequenceDiagram
    participant UI as "EncodeCoordinator / EncodeProgressWindow"
    participant Runner as "EncodeRunner"
    participant Hist as "EncodeHistory / EncodeOutputHistory"
    participant Stage as "run_quality_stage / PreciseQualityTuner"
    participant Proc as "EncodeProcess (FFmpeg)"
    participant Gate as "tag_io + encode_gate + encode_placement"

    UI->>Hist: create_batch() 또는 prepare_resume()
    UI->>Runner: 배치 시작 또는 이어서 인코딩
    Runner->>Stage: 정밀 결정 / 축소 비교 / 샘플 크기 예측
    alt 본 인코딩 진행
        Runner->>Proc: build_encode_plan() + build_ffmpeg_args() -> .part
        Proc-->>UI: 0.5초 진행 이벤트 (EarlyStopWatch 감시)
        Runner->>Gate: write_result_tags() -> judge_result()
        alt 사후 검증 통과
            Runner->>Gate: place_result() (잠금 시 replace_pending)
            Runner->>Hist: 완료 지문/태그 이력 및 진행 시계열 기록
        else 실패 또는 폐기
            Runner->>Hist: 사유와 결정 기록 저장 (.part 정리, 원본 보존)
        end
    end
```

- `ResultPathClaims`(경로 예약), `PauseControl`(일시중지/장시간 안내), `power_state.prevent_sleep`(절전 방지)이 함께 동작하며, 원본 잠금 시 `.part`와 원본을 보존한 채 `replace_pending`으로 재시도합니다.

---

## 5. 데이터 저장소와 UI 상태 저장

### 5.1. 로컬 저장소(`data/`)

런타임 데이터는 `data/` 아래에 포터블로 보관하며 커밋 금지 대상입니다(`verify_hygiene.py`).

| 경로 | 용도 | 주요 모듈 |
| --- | --- | --- |
| `data/config.json` | 코어 설정 69개(`ClassifierConfig`)와 UI 상태(`UiState`) JSONC | [app_state.py](../src/core/settings/app_state.py), [state_codec.py](../src/core/settings/state_codec.py) |
| `data/rootdir.txt` | 작업 비디오 폴더 목록(다중 경로) | [paths.py](../src/core/paths.py) |
| `data/video_cache.sqlite3` | 프로빙/지정/화질/정밀 결정/인코딩 테이블 DB | [analysis_store.py](../src/service/analysis_store.py), [analysis_connection.py](../src/service/analysis_connection.py), [frame_analysis_store.py](../src/service/frame_analysis/frame_analysis_store.py), [encode_history.py](../src/service/encode/encode_history.py) |
| `data/analyzed_dirs.json` | 분석 완료 폴더의 볼륨/상대 경로/하위 폴더 기록 | [analyzed_dirs.py](../src/service/analyzed_dirs.py) |
| `data/analysis_timing.json` | 모드별 항목당 소요 최근 10회 이력(예상 분석 시간 추정) | [analysis_timing.py](../src/service/analysis_timing.py) |
| `data/logs/` | `app.log`, `dev.log`, `encode_trace.log`, `breadcrumbs.log`, 세션/네이티브 로그, `crash_*`, `diagnostic_*.zip` | [logging_setup.py](../src/core/logging_setup.py), [paths.py](../src/core/diagnostics/paths.py), [dev_report.py](../src/core/diagnostics/dev_report.py) |

### 5.2. `data/video_cache.sqlite3` 테이블

캐시와 사용자 지정/이력을 분리해 캐시 비우기나 스키마 재생성이 지정과 이력을 지우지 않게 합니다(정리는 [data_cleanup_service.py](../src/service/data_cleanup_service.py)).

| 영역 | 테이블 | 키와 보존 성격 | 소유 모듈 |
| --- | --- | --- | --- |
| 프로빙 캐시 (3) | `video_props`, `video_props_legacy`, `video_location` | 내용 키(크기, 지문), 옛 파일명 키, 볼륨 위치 키 | [analysis_store_schema.py](../src/service/analysis_store_schema.py) |
| 작업 기록/지정 (5) | `manual_target`, `manual_scale_algorithm`, `table_selection`, `table_view_state`, `table_view_state_corrupt` | 폴더 키 + 파일명(+ 내용 키 이관), 폴더 키 + JSON 보기 상태, 손상 보기 상태 원문 보존. 캐시와 독립 보존 | [analysis_work_records.py](../src/service/analysis_work_records.py), [analysis_table_records.py](../src/service/analysis_table_records.py) |
| 화질 분석 (6) | `frame_analysis_cache`, `frame_analysis_cache_legacy`, `frame_analysis_vr_override`, `frame_analysis_crop_exclude`, `frame_analysis_manual_active_frame`, `frame_analysis_crop_review_ack` | 측정 캐시는 내용 키, 지정 4종은 경로 + 내용 키/식별 검증 | [frame_analysis_schema.py](../src/service/frame_analysis/frame_analysis_schema.py) |
| 정밀 결정 (1) | `sample_tuner_cache` | 원본 내용 키, 인코더, 품질값, 계획 해시, 목표, 판 번호 | [sample_tuner_cache.py](../src/service/encode/sample_tuner_cache.py) |
| 인코딩 배치 (3) | `encode_batch`, `encode_item`, `encode_progress` | 배치/항목 상태, 결정 기록, 진행 시계열(동반 삭제) | [encode_history.py](../src/service/encode/encode_history.py) |
| 완료 이력 (2) | `encode_output`, `encode_tag_name_history` | 완료 결과 내용 지문과 태그 이름 이력(재처리 방지) | [encode_output_history.py](../src/service/encode/encode_output_history.py) |

### 5.3. UI 상태 저장 범위와 복원 순서

복원 순서: **창 배치(`restore_window_ui_state`) -> 표 데이터 반영(선택 행 예약) -> 맨 위 영상/가로 스크롤/포커스 행**. 폴더 전환은 전역 `config.json` 대신 `table_view_state`의 폴더별 검색/열 필터/정렬/행 묶기/접힘/칩 상태와 맨 위/포커스 파일명을 같은 복원 경로로 예약합니다.

| 구분 | 저장 | 위치 | 비고 |
| --- | --- | --- | --- |
| 창 크기/위치/최대화, 상단 접힘, 열 프리셋/배치 | 예 | `config.json` (`ui.layout`) | 창 생성 직후 복원 |
| 검색어, 열 필터, 정렬, 행 묶기/접힘, 두 칩 | 예 | `video_cache.sqlite3` (`table_view_state`) | 폴더별 기록/복원, 임시 보기 제외, 옛 `ui.filters`는 첫 폴더로 1회 이전 |
| 예외 규칙 | 예 | `config.json` (`ui`) | 위젯 동기화/표 반영 때 |
| 맨 위 영상/행, 가로 스크롤, 포커스 행 | 예 | `config.json` (`ui.layout`) | 앱 재시작 복원 |
| 폴더별 표 선택 행 | 예 | `video_cache.sqlite3` (`table_selection`) | 표 반영 전 예약 |
| 폴더별 맨 위/포커스 행 | 예 | `video_cache.sqlite3` (`table_view_state`) | 폴더 전환 때 기록/복원, 임시 보기 제외 |
| 테마, 분석 모드, 하위 폴더, 좁게 보기, 단축키, 최근 폴더 | 예 | `config.json`, `rootdir.txt` | 초기화 및 시작 경로 결정 |
| 미리 보기/비교 옵션(음량, 배속, 전체화면, 항상 위, 배경, 테두리, 정보 표시, 확대 방식, 상단 바 접힘) | 예 | `config.json` (`ui`, `ui.preview_info`) | 미리 보기/비교 창 생성 때 |
| 미리 보기 창 위치(960x540), 작업 기록 창(760x520), FFmpeg 명령 기록(2000건), 표 글꼴 | 아니요 | 메모리/고정값 | 오프스크린/탭/테마 일관성 |

---

## 6. 자동 검증과 개발 도구

상세 옵션과 구현은 각 스크립트 독스트링에 위임합니다.

| 경로 | 역할 |
| --- | --- |
| [requirements.txt](../requirements.txt), [requirements-dev.txt](../requirements-dev.txt) | 앱 의존성(`PyQt6`, `psutil`, `av`) 및 개발 도구(`ruff`, `basedpyright`, `coverage`) |
| [pyproject.toml](../pyproject.toml) | Ruff, BasedPyright `strict` 설정(`.vscode/settings.json` 동기화) |
| [scripts/check.ps1](../scripts/check.ps1), [scripts/check_runner.py](../scripts/check_runner.py), [scripts/check_shards.py](../scripts/check_shards.py), [scripts/check_verified.py](../scripts/check_verified.py), [scripts/check_rerun.py](../scripts/check_rerun.py), [scripts/check_quick.py](../scripts/check_quick.py), [scripts/check_targets.py](../scripts/check_targets.py), [scripts/check_docs_only.py](../scripts/check_docs_only.py) | 통합 검증(Ruff 자동 수정 -> 지문 캐시 조회 -> Ruff/위생 선행 게이트 -> 정적 검사와 병렬 `unittest` 실행, `--fail-fast`는 첫 실패에서 남은 실행을 중단 -> 커버리지 순차 검증 -> 실패 재실행/`flaky_ledger.py`/`verified/` 기록)과 커밋 훅의 `verified/` 지문 재사용(`--staged`), 스테이징 경로별 검사 선택(`--staged-plan`), 샤드 배분/실패 로그, `-RerunFailed` 재확인 대상 해석(`check_rerun.py`), `-Quick` 워커 빠른 검사와 기록 기반 타깃 테스트 샤드 병렬 실행, 변경 파일 타깃 테스트 선택(`check_quick.py`, `check_targets.py`), 문서 전용 판정(`check_docs_only.py`) |
| [scripts/verify_hygiene.py](../scripts/verify_hygiene.py), [scripts/hygiene_rules.json](../scripts/hygiene_rules.json) | 공용 금지 경로/위생 규칙 기반 차단 및 로컬 경로/사설 IP/`max_workers` 탐지 |
| [scripts/verify_module_size.py](../scripts/verify_module_size.py), [scripts/verify_test_coverage.py](../scripts/verify_test_coverage.py), [scripts/report_module_health.py](../scripts/report_module_health.py) | 모듈 줄 수(500/1000), `src/` 전 함수 실행 커버리지 검사(예외 JSON 관리), 정기 리뷰용 읽기 전용 모듈 건강 리포트(Git 핫스팟, Fan-Out, 클래스 형태, 디미터 체인, 테스트 비공개 접근) |
| [scripts/check_meta_reminders.py](../scripts/check_meta_reminders.py), [scripts/meta_docs.json](../scripts/meta_docs.json), [scripts/sync_terminology_tables.py](../scripts/sync_terminology_tables.py), [docs/policy/contracts.json](policy/contracts.json), [docs/terminology/retired_terms.json](terminology/retired_terms.json) | 정기 리뷰 주기, 공용 메타 매니페스트/정책 계약/폐기어 레지스트리, 색인과 계획별 `scope.json` 작업 경로 겹침, 문서 크기 안내 및 용어 표 코드 기준 생성(`--write`) |
| [tests/tools/test_architecture.py](../tests/tools/test_architecture.py), [tests/tools/test_metadata_sync.py](../tests/tools/test_metadata_sync.py), [tests/tools/test_meta_manifest.py](../tests/tools/test_meta_manifest.py), [tests/tools/test_policy_sync.py](../tests/tools/test_policy_sync.py), [tests/tools/test_terminology_sync.py](../tests/tools/test_terminology_sync.py), [tests/tools/test_plan_index_sync.py](../tests/tools/test_plan_index_sync.py), [tests/tools/_doc_helpers.py](../tests/tools/_doc_helpers.py) | 3계층/패키지/PyQt6 격리, 정책 계약/기준 코드, 용어 표/폐기어, 문서 경로/링크/설정/단축키/스킬/매니페스트/계획 색인 검증 |
| [scripts/hooks/pre-commit](../scripts/hooks/pre-commit), [scripts/hooks/command_guard.py](../scripts/hooks/command_guard.py) | 공유 Git `pre-commit` 훅 및 금지 셸 패턴 가드 |
| [scripts/flaky_ledger.py](../scripts/flaky_ledger.py), [scripts/flaky_backlog.py](../scripts/flaky_backlog.py), [scripts/flaky_repeat.py](../scripts/flaky_repeat.py), [scripts/flaky_worker_rules.md](../scripts/flaky_worker_rules.md) | 간헐 실패 장부, 백로그 브리프 생성, CPU 부하 반복 재현 |
| [scripts/stall_native_dump.py](../scripts/stall_native_dump.py), `scripts/measure_*.py`, [scripts/check_hw_decode_edges.py](../scripts/check_hw_decode_edges.py), [scripts/verify_frame_analysis_synthetic.py](../scripts/verify_frame_analysis_synthetic.py) | 멈춤 `py-spy` 덤프, 로컬/합성 사본 실측 도구, Qt HW 디코더 진단 및 합성 `lavfi` 화질 검증 |
| [scripts/ux_probe.py](../scripts/ux_probe.py), `scripts/ux_probe_*.py` | 합성 영상과 격리 데이터로 실제 Windows 화면을 자동 탐색하는 수동 도구(잘림, 겹침, 대비, 닫기, 멈춤 검사) |
| [tests/service/encode/test_encode_e2e_real.py](../tests/service/encode/test_encode_e2e_real.py) | 합성 영상으로 실제 FFmpeg 인코딩, 배치, 재개, 재처리 방지를 검증(`POLICY_REAL_FFMPEG_TESTS=1`에서만 실행) |
| [AGENTS.md](../AGENTS.md), [docs/review.md](review.md), [docs/policy/](policy/README.md) ([검증 정책](policy/validation.md)), [docs/terminology/](terminology/README.md), [README.md](../README.md), [docs/user_guide.md](user_guide.md), [docs/todo.md](todo.md), [docs/qa_checklist.md](qa_checklist.md) | 작업/검토 규칙, 동작/검증 정책/실측 근거, 용어 표준, 개요/사용 가이드, 로드맵/실기 체크리스트 |
| [.agents/skills/](../.agents/skills/), [.claude/skills/](../.claude/skills/), [scripts/sync_skills.py](../scripts/sync_skills.py) | 에이전트 스킬 원본(`setting`, `test`, `sync`, `perf`, `refactor`, `gui-design`, `review`, `adhd-mode`, `commit`, `periodic-review`, `flaky-sweep`, `handoff-prompt`, `plan-new`, `plan-close`)과 사본 동기화 |

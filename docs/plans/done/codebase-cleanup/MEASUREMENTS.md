# 대청소 리팩터링: 실측

[`PLAN.md`](PLAN.md) 3절의 실측 본문. 절 번호는 계획서의 3절 번호를 그대로 씀. 3.1~3.5의 기준 커밋은 `698b79e`, 3.6~3.8은 `5b2374f`, 3.9는 `2e5fe3c`, 3.11은 `35c2874`.

---

## 3. 현재 상태

**기준 커밋**: `698b79e` (`docs: encode-history 0단계 병합 상태 기록`, 2026-12-13 실측).

### 3.1 전체 규모와 줄 수 분포 (`src/`)

- 전체 `.py`: `src/` 404개(`__init__.py` 20개 제외 **384개**, 116,244줄, 평균 305.1줄, 중앙값 218줄), `tests/` 458개(`test_*.py` 429개), `scripts/` 40개(`scripts/check_runner.py` 1000줄).
- `src/` 줄 수 분포: 0~49줄 21개(5.5%), 50~99줄 59개(15.5%) -> **100줄 미만 80개(21.0%, 그중 단일 호출자 34개)** / 100~499줄 236개(62.0%) / 500~899줄 47개(12.3%) / **900~1000줄 18개(4.7%)**.
- `verify_module_size.py`: 444개 검사, 소프트 경고 78건(`src/` 64, `scripts/` 14), 화이트리스트 2건(`src/core/config.py` 885 vs 644 +37% 경고, `src/gui/help/glossary_data.py` 750 vs 740 정상), `frozen` 0건.

### 3.2 디렉터리별 현황과 과밀 지점

| 디렉터리 | 파일 수 | 총 줄 수 | 중앙값 | 100줄 미만 | 900줄+ | 핵심 진단 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `src/gui/table` | 48 | 12,675 | 196 | 15 | 3 | 최다 파일, `table_model`/`video_table_view` 주변 미세 파편 집중 |
| `src/gui/dialogs` | 40 | 15,823 | 300 | 5 | 4 | 최대 줄 수, `encode_*`(17개, 5,628줄) + `frame_compare_*`(12개, 5,419줄) 혼재 |
| `src/gui/controllers` | 33 | 9,176 | 168 | 11 | 2 | `encode_*`(8), `frame_*`(9), 일반(16) 혼재, 순환 제약으로 1단계 유지 |
| `src/core/encode` | 29 | 6,077 | 175 | 6 | 0 | 양호 (`encode_eta_forecast.py` 687줄은 `encode-eta-accuracy` 연결 대기) |
| `src/core` (직속) | 27 | 6,370 | 195 | 8 | 0 | 대부분 공용 어휘, `encode_fingerprint.py`(73줄)는 `service/encode` 단독 참조 |
| `src/gui/settings` | 27 | 8,572 | 220 | 2 | 1 | 양호 (`settings_dialog.py` 997줄, `settings_form_fields.py` 17줄) |
| `src/service/encode` | 24 | 6,459 | 207 | 6 | 1 | `encode_service.py`(969줄) 주변 34~74줄 단일 호출자 3개 |
| `src/gui/widgets` | 23 | 7,715 | 309 | 3 | 1 | 범용 6~7개와 메인 창 전용 12개, `preview` 전용 3개, `encode` 전용 2개 혼재 |
| `src/service` (직속) | 22 | 11,335 | 458 | 2 | 3 | 하위 패키지 부족(평균 515줄), `sample_tuner_*` 2개 오배치, `frame_*` 6개 + `frame_override_rows` 혼재 |
| `src/gui/preview` | 18 | 5,770 | 289 | 2 | 1 | `gui/dialogs/frame_compare_*`를 10곳 임포트 (`frame_compare_view` 유일 호출자) |
| `src/core/analysis` | 15 | 5,862 | 348 | 4 | 1 | `frame_analysis.py`(962줄) 1개 한계 근접 |
| `src/core/diagnostics` | 14 | 2,913 | 198 | 3 | 0 | 균형 양호 |
| `src/gui` (직속) | 14 | 3,353 | 163 | 6 | 1 | `main_window.py`(999줄) + 18~27줄 배선(`main_window_menu_wiring`, `log_file`) |
| 기타 6개 패키지 | 각 3~12 | - | - | - | 0 | `core/evaluation`, `core/settings`, `gui/menus`, `gui/help`, `gui/styles` 양호 / `cui`(3파일, `0-2b` 폐지) |

### 3.3 900줄 이상 파일 18개 목록 (`698b79e` 실측)

| 구분 | 파일 | 줄 수 | 비고 | 배치 단계 |
|---|---|---:|---|---|
| 990줄+ | `src/gui/table/video_table_view.py` | 1000 | `encode-history` 2단계, 주변 조각 5개 | `3-1b` |
| 990줄+ | `src/gui/dialogs/encode_progress_window.py` | 999 | `encode-history` 1단계 직접 차단 | `2-1a` |
| 990줄+ | `src/gui/main_window.py` | 999 | `encode-history` 2단계 | `3-2a` |
| 990줄+ | `src/gui/preview/video_preview_window.py` | 999 | 미리 보기 본체 (`__init__` 25인자) | `4-1a` (보류) |
| 990줄+ | `src/service/frame_analysis_store.py` | 998 | 화질 분석 저장소 (`1-4` 이동) | `4-2a` (보류) |
| 990줄+ | `src/gui/settings/settings_dialog.py` | 997 | 설정 대화상자 본체 | `4-1b` (보류) |
| 990줄+ | `src/gui/controllers/session_controller.py` | 995 | `encode-history` 2단계, 미실행 예외 4건 + 불안정 1건 | `3-3` |
| 990줄+ | `src/service/sample_tuner_service.py` | 995 | `service/encode/` 이동(`1-3`), 15~18인자 4개 | `4-2b` (보류) |
| 990줄+ | `src/gui/controllers/frame_analysis_controller.py` | 994 | 화질 분석 컨트롤러 | `4-1c` (보류) |
| 900~989 | `src/gui/table/table_model.py` | 987 | `encode-history` 2단계, 조각 7개(합 478줄) | `3-1a` |
| 900~989 | `src/gui/dialogs/frame_compare_canvas.py` | 986 | 전후 비교 캔버스 (`1-2` 이동) | `4-3a` (보류) |
| 900~989 | `src/service/analysis_store.py` | 981 | 분석 캐시 핵심 저장소(22곳 참조) | `4-2a` (보류) |
| 900~989 | `src/gui/table/table_grouping.py` | 980 | `encode-history` 2단계, 그룹 프록시 | `3-1c` |
| 900~989 | `src/gui/dialogs/exception_rules_dialog.py` | 978 | 예외 규칙 대화상자 (`call_later` 후보 인접) | `4-3a` (보류) |
| 900~989 | `src/gui/widgets/filter_bar.py` | 974 | `encode-history` 2단계 (`__init__` 199줄) | `3-2b` |
| 900~989 | `src/service/encode/encode_service.py` | 969 | 인코딩 실행기, 소형 조각 3개 | `2-2` |
| 900~989 | `src/core/analysis/frame_analysis.py` | 962 | 화질 분석 순수 규칙 | `4-3b` (보류) |
| 900~989 | `src/gui/dialogs/encode_summary_view.py` | 954 | `encode-history` 1단계 직접 연관 | `2-1b` |

### 3.4 미세 파편, 구조 위생, 메타 문서와 폐지 대상 실측

- **미세 파편(80줄 미만 단일 호출자 26개 중심)**:
  - `gui/table/` 80줄 미만 조사 대상: `table_encode_changes`(28), `table_sort_keys`(37), `planned_commands`(51), `table_cell_fonts`(53), `table_column_resize`(20), `row_spans`(29), `group_collapse_state`(48), `table_drag`(58), `table_overlay_layout`(59). 호출자와 통합 여부는 3.8절 및 `PLAN.md` 0절 참조.
  - `gui/`와 `controllers/`: `main_window_menu_wiring`(18), `log_file`(27), `chip_filter_sync`(41), `frame_review_flags`(53), `reevaluation_progress`(66), `view_persistence`(75).
  - `service/encode/`와 기타: `encode_path_claims`(34), `encode_early_stop`(53), `encode_placement`(74), `core/evaluation/reanalysis_display`(12), `gui/settings/settings_form_fields`(17), `gui/dialogs/encode_progress_banner`(50).
- **구조 위생/결합 누수**: `core/messages.py -> core/analysis/storage_probe.py` 역참조, `encode_flow_layout.py`(타 대화상자 공용), `frame_compare_shortcuts.py::compare_shortcut_pressed`(`encode_*` 4곳 참조), `exception_rule_row.py` `QTimer.singleShot`, `REFERENCE_OUTPUT_TARGET_KBPS`(1500) 중복, `TODO.md` 6.4절/7절 미사용 메서드와 `6b` 잔여. `service/designations_backup.py`(457줄)는 호출자가 없지만 화면 연결 전의 지정 백업 기능이라 삭제 대상이 아님(5.1절)
- **폐지 대상 CUI/노트북 및 실측 참조처**:
  - 본체: `src/cui/**`(975줄), `src/classifier.py`(276줄), `src/__init__.py`(95줄 재수출), `src/__main__.py`(CLI 분기), `src/core/__init__.py`(`CuiConfig` 및 노트북 3함수 재수출), `CuiConfig`(약 20줄, `config.py` 885 -> ~865줄), `DisplayConfig` 380줄 `(CUI)` 메타데이터 문구, `state_codec.py`, `app_state.py` 노트북 생성, `requirements.txt`의 `tabulate==0.9.0`, `pyproject.toml` 4줄 `(CUI/GUI)` 설명(제거 시 `test_coverage_exceptions.json` 예외 12건 소멸).
  - GUI/컨트롤러 참조: `src/gui/controllers/data_cleanup_controller.py`(515/631줄 `state.cui`), `src/gui/settings/settings_advanced_cards.py`(`build_console_card`), `settings_sections.py`(191줄), `settings_field_bindings.py`(42줄 `"cui": CuiConfig`).
  - 테스트/스크립트 참조: `tests/_gui_window_base.py`와 GUI 테스트 14개+, `scripts/measure_threshold_change.py`의 `VideoClassifier` -> `ClassifierSession` 교체, `tests/cui/test_e2e_classifier.py`의 비-CUI E2E 검증 -> `tests/service/` 이관, `tests/_sandbox.py`와 `tests/tools/test_sandbox_guard.py`의 `NOTEBOOK_FILENAME` 가드 정리, `tests/gui/settings/test_settings_advanced_cards.py`(`build_console_card`)와 `test_gui_settings_dialog.py` 정리.
- **메타 문서 현황(합계 545.6KB + 스킬 34.3KB)**: `TERMINOLOGY.md`(134.4KB, 6.6~6.24절 날짜 일지 70KB+ 및 8절 62행 폐기어), `ARCHITECTURE.md`(129.8KB, 3절 116.2KB 및 최대 1줄 6,341B), `README.md`(50.9KB, H1 6개, 5절 누락, 최대 1줄 6,400B), `TODO.md`(48.8KB, `6b` 실기 체크리스트 47줄 혼재), `REVIEW.md`(28.2KB, 최대 1줄 956B), `AGENTS.md`(16.6KB, 문서 지도 누락), `REVIEW_LOG.md`(2026-12-05 이후 미갱신).

### 3.5 핵심 거대 클래스 OOP 지표와 AST 결함 (`698b79e` 실측)

| 클래스 | 파일 | 메서드 수 | `__init__` 필드 수 | `src` 임포트 수 | 핵심 OOP 결함 |
|---|---|---:|---:|---:|---|
| `MainWindow` | `src/gui/main_window.py` | 79 | 30 | 42 | God Object, 조립과 런타임 제어 혼재 |
| `VideoTableView` | `src/gui/table/video_table_view.py` | 90 | 31 | 19 | God View(선택/드래그/오버레이/열폭/복원 혼재) |
| `VideoTableModel` | `src/gui/table/table_model.py` | 78 | 26 | 27 | God Model(정렬/표시/인코딩/화질/명령 캐시 혼재) |
| `EncodeProgressWindow` | `src/gui/dialogs/encode_progress_window.py` | 63 | 42 | 28 | QWidget에 가변 상태 42개 직접 보유 |
| `EncodeRunner` | `src/service/encode/encode_service.py` | 50 | 26 | 37 | 실행기/상태기계/배치 제어/경로/이력 강결합 |
| `SessionCoordinator` | `src/gui/controllers/session_controller.py` | 51 | 11 | 29 | 로드/재평가/영속화/UI 복원 혼재 |
| `FrameAnalysisController` | `src/gui/controllers/frame_analysis_controller.py` | 47 | 25 | 30 | 캐시/진행 버퍼/리뷰 플래그/워커 수명 혼재 |
| `AnalysisStore` | `src/service/analysis_store.py` | 39 | 4 | 12 | 단일 거대 Repository(모듈 함수 32개 포함) |
| `FrameAnalysisStore` | `src/service/frame_analysis_store.py` | 33 | 4 | 9 | 단일 거대 Repository(모듈 함수 12개 포함) |

추가 AST 구조 결함 (`src/` 전수):

- **거대 매개변수(8개 이상)**: **96개 함수** (`window_layout.py::build_menu_callbacks` 31, `video_preview_window.py::__init__` 25, `frame_analysis_runner.py::analyze_frames` 22, `sample_tuner_service.py` 15~18인자 4개, `encode_plan.py::build_encode_plan` 18, `preview_modes.py::__init__` 18 등).
- **긴 함수(90줄 이상)**: **56개** (QSS/HTML 제외: `analyze_frames` 247, `filter_bar.__init__` 199, `header_bar.__init__` 192, `execution_sections._build_ui` 187, `evaluator._evaluate_precomputed` 183, `video_preview_window.__init__` 171, `show_row_context_menu` 161, `_resolve_frame_cache_for` 157).
- **깊은 중첩(6단계 이상)**: **9개** (`preview_keys._run` 14, `exception_rules._validate_expr_ast` 13, `read_mp4_probe_info` 7, `_probe_windows_gpu_names` 7 등).
- **디미터 법칙 위반(`self.a.b.c.d` 깊이 4+)**: **58곳** (`data_cleanup_controller` 10, `frame_analysis_controller` 9, `main_window` 9, `settings_dialog` 5, `session_controller` 4 등).
- **전역 가변 상태**: 비상수 모듈 전역 변수는 0건이나 대문자 싱글턴(`CacheRegistry`, `SHARED_ENCODER_TRIAL_CACHE`, `command_history`)을 직접 임포트함.

### 3.6 정기 통합 리뷰 밀림 (2026-12-13 실측)

- 마지막 리뷰 끝 커밋 `d0730ce`(2026-12-05) 뒤 `src` 커밋 101개: `src` 213개 파일 +15,799/-2,244줄, `tests` 232개 파일 +24,457/-1,661줄.

### 3.7 테스트의 비공개 이름 결합 (2~3단계 대상 클래스)

- 그 클래스에만 있는 비공개 이름(`_` 접두 메서드, 속성)을 `tests/`가 참조한 횟수. 이름 일치 검색이라 근사값.

| 클래스 | 참조 횟수 | 테스트 파일 수 |
|---|---:|---:|
| `EncodeProgressWindow` | 203 | 6 |
| `EncodeRunner` | 156 | 3 |
| `FilterTuningBar` | 96 | 5 |
| `MainWindow` | 86 | 11 |
| `SessionCoordinator` | 25 | 2 |
| `VideoTableView` | 23 | 6 |
| `VideoTableModel` | 11 | 1 |
| `EncodeSummaryView` | 10 | 1 |

### 3.8 `gui/table` 파편의 실제 호출자

- `table_model.py` 전용 7개: `table_encode_changes`, `table_sort_keys`, `planned_commands`, `table_cell_fonts`, `table_display_values`(83줄), `table_value_collection`(103줄), `table_encode_labels`(123줄). 이 목록은 호출 관계 실측이다. 통합 여부는 `PLAN.md` `3-1a`의 상태와 갱신 조건에 따라 정한다.
- `video_table_view.py` 전용 2개: `table_drag`, `table_overlay_layout`.
- 뷰 전용이 아닌 것: `table_column_resize`(`command_history_panel`, `encode_cleanup_window`), `row_spans`(`table_encode_changes`, `table_grouping`, `table_model`), `group_collapse_state`(`table_grouping_coordinator`).

### 3.9 `2-2` 합성 인코딩 시나리오 기준 결과 (2026-12-13 실측)

- `scripts/measure_encode_scenarios.py`를 저장소 사본에서 `make`, `tracks`, `tags`, `pause`, `failures`, `preview` 순으로 실행. FFmpeg `2024-12-26-git-fe04b93afa`, `hevc_nvenc`, 품질값 22.0, 실행 시간 합계 약 70초.
- `tracks` 8건 모두 `done`, 스트림 보존과 표시 크기 검사 통과. `tags` 모든 항목 `done`, 이동/편집 뒤 재인코딩 판정 유지.
- `pause_resume`: 일시중지 중 `stopped`, 최종 `done`, 보관 원본 일치. `immediate_stop`: `pending`, `.part`와 FFmpeg 잔존 없음, 원본 유지.
- `failures`: `broken_input`, `fail_tag`, `fail_integrity`는 `failed`(각각 입력 분석 실패, 태그 누락, 손상 검사 실패), 원본 유지와 `.part` 없음. `long_audio_gate`는 `done`. `discard_larger`는 별도 표본을 써서 합성 실행에서 제외(`skipped_missing_sample`)했고, 같은 목적의 `test_larger_result_is_discarded_and_original_kept`는 통과. `manual`은 실행하지 않음.
- `preview`: `replace_pending`에서 원본과 `.part` 보존, 잠금 해제 뒤 `done`, 보관 원본 일치.
- 전후 판정 조건은 `PLAN.md` 4.3절 `2-2`. 전 상태는 `2-2` 착수 시점에 다시 실행함.

### 3.10 파편/미참조 경고 검토 기준선 (2026-12-13, `eb6486e`)

- `scripts/verify_module_size.py`의 경고 28건. 이후 새로 뜨는 항목만 `AGENTS.md` 1절 파편 판정 기준으로 검토
- 호출자 0곳 3건의 판정: `core/encode/encode_eta_forecast.py`는 `scripts/` 재생, 측정 도구만 사용. `service/designations_backup.py`는 화면 미연결 기능(`TODO.md`). `gui/main_window.py`는 오탐(`src/gui/__init__.py`의 `run_gui`가 직접 쓰는데 `__init__.py`를 호출자로 세지 않음)

| 모듈(`src/` 기준) | 줄 | 호출자 |
|---|---|---|
| `core/encode/encode_eta_forecast.py` | 701 | 0 |
| `core/encode/encode_progress_run.py` | 61 | 1 |
| `core/encode_fingerprint.py` | 73 | 1 |
| `gui/controllers/chip_filter_sync.py` | 41 | 1 |
| `gui/controllers/encode_completion.py` | 63 | 1 |
| `gui/controllers/encode_result_feed.py` | 77 | 1 |
| `gui/controllers/frame_analysis_min_tier.py` | 76 | 1 |
| `gui/controllers/frame_review_flags.py` | 53 | 1 |
| `gui/controllers/reevaluation_progress.py` | 66 | 1 |
| `gui/controllers/view_persistence.py` | 75 | 1 |
| `gui/dialogs/encode_progress_banner.py` | 50 | 1 |
| `gui/log_file.py` | 27 | 1 |
| `gui/main_window.py` | 1000 | 0 |
| `gui/main_window_menu_wiring.py` | 18 | 1 |
| `gui/menus/menu_encode.py` | 72 | 1 |
| `gui/table/group_collapse_state.py` | 48 | 1 |
| `gui/table/planned_commands.py` | 51 | 1 |
| `gui/table/table_cell_fonts.py` | 53 | 1 |
| `gui/table/table_command_actions.py` | 79 | 1 |
| `gui/table/table_drag.py` | 58 | 1 |
| `gui/table/table_encode_changes.py` | 28 | 1 |
| `gui/table/table_overlay_layout.py` | 59 | 1 |
| `gui/table/table_sort_keys.py` | 37 | 1 |
| `gui/widgets/track_slider.py` | 78 | 1 |
| `service/designations_backup.py` | 457 | 0 |
| `service/encode/encode_early_stop.py` | 53 | 1 |
| `service/encode/encode_path_claims.py` | 34 | 1 |
| `service/encode/encode_previous_discard.py` | 60 | 1 |

### 3.11 모듈 크기 정책 검토 실측 (2026-12-14, `35c2874`)

- 결정 D10~D12의 근거. 대상은 `src/`와 `scripts/`의 461개 파일, 137,901줄
- 줄 구성: `#` 전용 주석 1,886줄(1.4%), 독스트링 16,006줄(11.6%), 빈 줄 15,810줄(11.5%)

| 경계를 넘는 파일 수 | 물리 줄(현행) | `#` 주석 제외 | 주석, 독스트링 제외 | 주석, 독스트링, 빈 줄 제외 |
|---|---|---|---|---|
| 500줄 초과 | 80 | 80 | 64 | 49 |
| 900줄 초과 | 9 | 6 | 1 | 0 |
| 1000줄 초과 | 0 | 0 | 0 | 0 |

- 파편 검사 대상(`src/`에서 `__init__.py`, `__main__.py`, 화이트리스트 제외) 394개 중 호출자 0곳 3개, 1곳 이하 132개, 3곳 이하 246개

| 파편 기준별 경고 모듈 수(호출자 0곳 포함) | 호출자 1곳 이하 | 2곳 이하 | 3곳 이하 |
|---|---|---|---|
| 80줄 미만(현행) | 15 | 26 | 35 |
| 120줄 이하 | 34 | 56 | 70 |
| 200줄 이하 | 65 | 99 | 123 |

- 기준 강화 구간의 표본 직접 확인(검토 에이전트 Neon high, `4f2c8f6`, 구간당 10개 표본이며 전수 아님): 80~120줄 / 호출자 1곳은 오탐 9, 경계 1. 121~200줄 / 호출자 1곳과 200줄 이하 / 호출자 2~3곳은 오탐 10
- 현행 기준의 경고 15건 전수 확인(같은 검토): 호출자 0곳 3건은 모두 오탐, 80줄 미만 12건은 실제 파편 2, 경계 2, 오탐 8
- Ruff `C901` 위반: `max-complexity` 18에서 5건, 15에서 10건

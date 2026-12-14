---

**조사 기록만으로 `1-1`의 전수 열람 완료를 확인할 수 없습니다.** 작업 트리의 `git ls-files -- src docs/plans/done` 기준으로 추적 파일은 434개입니다. `src`에서는 224개에 대해 어느 파일의 어느 동작을 읽었는지 특정할 근거가 부족합니다. 완료 계획에서는 8개 모두에 열람 근거가 있지만, `direct-encoding/REVIEW_6B.md`의 266~566행은 전문 열람 근거가 없습니다.

| 대상 | 확인됨 | 부분 | 미확인 | 정책 범위 밖 | 합계 |
|---|---:|---:|---:|---:|---:|
| `src` | 110 | 58 | 224 | 34 | 426 |
| `docs/plans/done` | 7 | 1 | 0 | 0 | 8 |
| **합계** | **117** | **59** | **224** | **34** | **434** |

**확인됨**은 조사자가 해당 파일을 완료 목록에 넣었거나, 전체로 명시한 파일 집합을 추적 목록과 대조할 수 있거나, 후속 열람이 앞선 공백을 채운 경우입니다. **부분**은 특정 동작, 상수, 참조 용도 또는 행 구간까지만 근거가 있는 경우입니다. **미확인**은 실제로 읽지 않았다는 단정이 아니라, 기록으로 파일별 열람을 입증할 수 없다는 뜻입니다. **정책 범위 밖**은 패키지 선언/재수출 또는 순수 표현으로 구분할 근거가 있는 파일에 한정했습니다. 계획 0절은 위젯 배치를 제외하지만, 4.1절은 GUI 안의 전후 비교, 재생 보호, 되돌리기 등 동작을 명시적으로 포함합니다. `계획 0절 및 4.1절`

### 완료 계획 8개의 열람 구간

| `docs/plans/done/` 아래 파일 | 판정 | 기록과 현재 파일 끝을 대조한 결과 |
|---|---|---|
| `codebase-cleanup/EVAL_DEPENDENCIES.md` | 확인됨 | 1~26행 전문, 현재 26행 |
| `codebase-cleanup/MEASUREMENTS.md` | 확인됨 | 1~185행 전문, 현재 185행 |
| `codebase-cleanup/PLAN.md` | 확인됨 | 1~478행 전문, 현재 478행. 앱 데이터 조사 단독으로는 1~252행이지만 1차 조사에서 전문을 명시 |
| `video-engineering-policy/PLAN.md` | 확인됨 | 1~977행 전문, 현재 977행 |
| `direct-encoding/PLAN.md` | 확인됨 | 1~677행 전문, 현재 677행. 판정 조사도 별도로 전문 열람을 명시 |
| `direct-encoding/MEASUREMENTS.md` | 확인됨 | 1~1676행, 12.1~12.45절 전체, 현재 1676행 |
| `direct-encoding/HISTORY.md` | 확인됨 | 1차에서 1~410, 739~955, 1118~1192행. 마지막 후속 조사에서 411~738, 956~1117행을 긴 행의 끝까지 확인했다고 명시. 합집합이 현재 1~1192행 전체 |
| `direct-encoding/REVIEW_6B.md` | **부분** | 1~265, 567~1013행을 명시. **266~566행, 양 끝 포함 301행**은 “세션별 대조표 축약”으로 기록. 후속 기록에서 이 구간의 전문 열람을 확인할 수 없음 |

`REVIEW_6B.md`에서 실기 항목, 테스트 공백, 미처분 항목을 추출한 기록은 있습니다. 그것은 해당 항목을 검토했다는 근거입니다. 중간 301행 전체를 읽었다는 근거까지 되지는 않습니다. 반면 `HISTORY.md`는 같은 형태의 초기 공백에 대해 후속 보고가 **파일명, 두 행 구간, 긴 행의 끝**을 모두 명시했습니다. `1차 보고 12~14행` / `이관 항목 검토` / `후속 구간 확인`

### `src` 파일별 대조 목록

아래 표는 **미확인 목록을 차집합으로 표시**합니다. 각 행은 해당 디렉터리 **직속 추적 파일**만 가리킵니다. `확인됨`, `부분`, 아래의 `정책 범위 밖` 목록을 빼고 남는 파일이 그 행의 미확인 파일 전부입니다. 파일명에서 `.py`를 생략했습니다.

| `src/` 아래 디렉터리 | 확인됨 | 부분 | 미확인 수 |
|---|---|---|---:|
| 직속 | 없음 | 없음 | 1 |
| `core` | `config`, `encode_tag`, `file_sharing`, `logging_setup`, `models`, `mp4_xtra`, `paths`, `probe_parser`, `resolution_tiers`, `sample_points`, `smart_action` | `codec_groups`, `encode_concurrency`, `encoder_specs`, `precise_tune_policy`, `quality_probe`, `quality_target` | 9 |
| `core/analysis` | `__init__` 외 17개 | 없음 | 0 |
| `core/diagnostics` | `__init__` 외 14개 | 없음 | 0 |
| `core/encode` | `encode_eta_forecast`, `encode_fingerprint`, `encode_progress`, `encode_progress_estimate`, `encode_progress_run`, `encode_progress_series`, `encode_progress_values`, `encode_progress_view`, `encode_summary`, `power_state` | `encode_close`, `encode_gate`, `encode_leftovers`, `encode_paths`, `encode_plan`, `encode_start_state`, `encoder_trial`, `ffmpeg_capability`, `ffmpeg_command`, `quality_tuning`, `stream_layout` | 9 |
| `core/evaluation` | `__init__` 포함 8개 전부 | 없음 | 0 |
| `core/settings` | `__init__` 외 6개 | 없음 | 0 |
| `gui` | `crash_notice_bar`, `diagnostics_qt`, `main_window`, `shared_file_handle` | `constants`, `frame_analysis_skip`, `theme`, `window_composition` | 7 |
| `gui/assets/icons` | 없음 | 없음 | 0 |
| `gui/compare` | 없음 | `frame_compare_gl`, `frame_compare_playback_rules`, `frame_compare_player` | 10 |
| `gui/controllers` | `cleanup_storage`, `cleanup_ui_resets`, `data_cleanup_controller`, `encode_trash`, `external_resync`, `restore_flow`, `restore_resolver`, `session_persistence`, `shortcuts_controller` | `encode_completion`, `encode_coordinator`, `task_runner` | 23 |
| `gui/dialogs` | `data_cleanup_preview_loader` | `command_history_panel`, `data_cleanup_dialog`, `log_dialog` | 7 |
| `gui/encode` | 없음 | `bitrate_graph`, `encode_countdown_dialog`, `encode_impact_tree`, `encode_progress_card`, `encode_progress_panels`, `encode_progress_state`, `encode_progress_window` | 14 |
| `gui/help` | 없음 | `help_concepts_cost`, `help_concepts_page`, `help_concepts_rules` | 6 |
| `gui/menus` | 없음 | 없음 | 12 |
| `gui/preview` | `preview_playback` | `crop_edit`, `crop_resize_guard`, `preview_controller`, `video_preview_window` | 18 |
| `gui/settings` | `diagnostics_card` | `settings_dialog` | 25 |
| `gui/styles` | 없음 | 없음 | 1 |
| `gui/table` | `table_actions`, `video_table_view` | `table_drag`, `table_selection_keeper` | 45 |
| `gui/widgets` | 없음 | 없음 | 19 |
| `service` | `__init__`, `sql_transaction` 외 15개 | 없음 | 1 |
| `service/encode` | `encode_output_history`, `encode_trace` | `encode_batch_control`, `encode_early_stop`, `encode_history`, `encode_item_execution`, `encode_path_claims`, `encode_pause`, `encode_placement`, `encode_replace_pending`, `encode_resume`, `encode_sample_predict`, `sample_tuner_cache` | 17 |
| `service/frame_analysis` | `__init__` 외 9개 | 없음 | 0 |

**정책 범위 밖 34개**는 다음과 같습니다. 이미 직접 열람이 명시된 `core/evaluation/__init__.py`는 확인됨에 한 번만 집계했습니다.

- **패키지 파일 20개**. 추적된 `__init__.py` 중 `core/evaluation/__init__.py`, `gui/__init__.py`를 제외한 파일입니다. `gui/__init__.py`에는 멀티미디어 환경과 진단 시작을 다루는 코드가 있어 미확인에 남겼습니다. `GUI 패키지 진입점`
- **표현 자산 6개**. `gui/assets/icons/`의 `check`, `chevron-down`, `chevron-up` 각각의 `dark`와 `light` SVG입니다.
- **스타일 모듈 8개**. `gui/styles/`의 `choice_marker`, `menu_indicators`, `palettes`, `qss_dialogs`, `qss_preview`, `qss_table`, `qss_widgets`, `stylesheet`입니다. 같은 디렉터리의 **`icons.py`는 미확인**입니다. 디스크 캐시 경로와 QSS 아이콘 경로 처리까지 있어 그리기만 한다는 근거로 제외할 수 없습니다. `표현 제외 기준` / `아이콘 캐시 경로 처리`

### 판정을 가른 근거와 한계

- **패키지 수량만으로 파일을 특정할 수 있는 경우와 없는 경우가 다릅니다.** 1차 기록의 `core/analysis` “17개 전체”, `service/frame_analysis` “9개 전체”는 현재 각 디렉터리의 초기화 파일 제외 추적 목록과 일치합니다. 반면 `gui/compare` 8개, `gui/preview` 8개, `gui/controllers` 4개는 현재 초기화 파일 제외 각각 13개, 23개, 35개 중 어느 파일인지 그 문장만으로 복원할 수 없습니다. 기록은 큰 GUI 파일 4개의 끝 24~80행을 읽지 않았다고도 명시합니다. 따라서 이 세 디렉터리는 별도 파일별 근거가 있는 항목만 인정했습니다. `1차 조사 범위와 예외`
- **소유 코드와 수식 대조용 참조를 구분했습니다.** 판정 보고는 `core/evaluation` 8개와 직속 소유 코드 3개를 지정하고 전수 확인 완료라고 적었습니다. 바로 다음 줄의 `codec_groups`, `quality_target`, `precise_tune_policy`는 기본값/수식 대조용입니다. 1차 보고에 상수와 값도 있지만 이 근거로는 해당 파일 전체를 확인했다고 판정하지 않았습니다. `판정 조사 3~12행` / `상수 대조 기록`
- **직접 열람 목록 안에서도 행 제한을 적용했습니다.** `table_drag`는 1~120행, `table_selection_keeper`는 1~100행, `preview_controller`는 540~580행, `sample_tuner_cache`는 1~100행입니다. `shortcuts_controller`와 `analysis_store_schema`는 최초 기록의 1~420행과 1~250행에 더해 후속 기록이 각각 421행 이후와 251행 이후를 명시합니다. `window_composition`은 종료 순서 외 콜백을 읽지 않았다는 기록이 남습니다. `최초 파일별 범위` / `후속 본문 및 잔여 범위`
- **후속 보고가 앞선 미열람을 해소한 범위까지만 인정했습니다.** `encode_progress_state`는 잔여 보고에서 미열람이지만 후속 보고가 329행의 중지 시 진행률을 대조했습니다. `encode_progress_window`는 중지 예약과 대기열 재계산, `encode_progress_panels`는 결과 선택 유지와 교체 대기 버튼 조건, `command_history_panel`은 검색과 복사 순서를 확인했습니다. 마지막 보고의 완료 선언은 “이번에 지정한 이력 구간과 정책 관련 분기”로 제한돼 있어 이 파일들은 부분입니다. `진행 상태 329행 대조` / `진행 창과 그래프의 확인 분기` / `패널과 명령 기록의 확인 분기`
- **같은 파일명과 미완료 목록은 열람 증거로 쓰지 않았습니다.** `encode_previous_discard.py`는 `core/encode`와 `service/encode` 양쪽에 있습니다. 1차 보고의 기준 코드에는 짧은 파일명만 있어 두 경로에 각각 실적을 부여하지 않았습니다. `encode_leftovers.py`도 두 곳에 있지만 후속 보고는 `src/core/encode/encode_leftovers.py`를 정확히 지정하므로 그쪽만 부분입니다. `mp4_boxes`, `encode_tag_plan`, `encode_tag_io`, `encode_batch_book` 등은 1차 보고의 **미완료 목록**에 이름이 있고, 후속 보고의 “태그, Xtra, ... 진행”이라는 주제명만으로는 각 파일 열람을 특정할 수 없습니다. `1차 미완료 목록` / `동명 파일의 짧은 참조` / `정리 코드의 전체 경로`
- **조사 기록끼리도 시점 차이가 있습니다.** `survey-followup.md`는 `survey-app-data.md`에 한도 초과 문구만 있었다고 적었지만, 현재 파일에는 직접 열람 목록과 구간이 있습니다. 이번 집계는 현재 남은 7개 기록의 합집합입니다. 과거 세션의 도구 호출 원장이나 파일별 당시 blob 해시가 없어, 조사자의 열람 진술을 독립적으로 재현하거나 현재 내용과 당시 내용이 줄 단위로 동일하다고 보증할 수 없습니다. `후속 보고의 당시 설명` / `현재 앱 데이터 조사 목록`

대조 시점의 `HEAD`는 `65e25eb`입니다. 미확인 224개는 모두 정책 문서에 넣어야 한다는 뜻이 아니며, **기존 기록만으로 열람 또는 정책 제외를 확정할 수 없는 파일 수**입니다. 이번 작업은 직접 읽기 전용으로 수행했고 앱/테스트 실행, 실제 데이터 접근, 파일 수정, 커밋, 위임은 없었습니다.

# UX 자동 검증, 유즈케이스 정비 및 데이터 신뢰성 계획

> **상태 `running`** | 유즈케이스 24건, 실화면 UX 버그 자동 탐색, 데이터 보호 수정, 실제 FFmpeg E2E, 간헐 실패 정리 | 1판 (2026-12-22)

| 항목 | 내용 |
|---|---|
| 계획 경로 | `docs/plans/ux-qa-and-reliability/plan.md`. 순서와 상태는 `docs/plans/index.md` 기준. 관련 보류 계획: `encode-history`, `encode-eta-accuracy` |
| 절 안내(`template.md` 뼈대) | 규칙 0절, 승인 표 2절, 단계표 6절, 진행 기록 8절. 전체 유즈케이스 24건 상세는 [docs/use_cases.md](../../use_cases.md) |
| 표기 | "확인"은 커밋 `7d01edd` 코드와 스크립트 출력으로 직접 확인한 사실, "미확인"은 실화면/실기기 미실행 항목 |
| 개정 | 판 변경 내용은 문서 끝 "부록. 개정 이력" |

---

## 한눈에 보기

> 사용자가 앱을 직접 눌러 찾지 않아도 실제 UX 버그를 자동으로 찾아내고, 데이터 손실 구멍과 테스트 공백을 하나의 계획으로 묶어 정리한다.

| | |
|---|---|
| **목표** | 1) 전체 기능 유즈케이스 24건 기준선, 2) 실화면 UX 버그 자동 탐색 도구와 발견 결함 수정, 3) 데이터 보호/트랜잭션/정기 리뷰 결함 수정, 4) 실제 FFmpeg 전 과정 자동 테스트, 5) 간헐 실패 8건 해소 |
| **배경** | 최근 코드 수정의 다수가 오프스크린 테스트로 잡히지 않는 실화면 GUI 결함이었고, 설정 손상 미보존/DB 트랜잭션 누락/실제 FFmpeg E2E 부재/간헐 실패 8건이 따로 흩어져 있음(1.1절) |
| **진행 상황** | 모든 단계 완료: `1-1` 병합(`bdd71f8`), `1-3` 병합(`4b4df3e`), `1-2` 병합(`65e898c`), 정기 리뷰 수정 병합(`e0b5828`, `f831684`, `d2008d2`, `56bd4aa`), `2-1` UX 자동 탐색 도구 병합(`3438d16`), `2-2` 실화면 유즈케이스 점검과 결함 수정 병합(`1958792`), `2-3` 유즈케이스 상시 문서 승격 완료(`2d4931d`), `3-1` 실제 FFmpeg E2E 테스트 병합(`fc57f5f`), `4-1` 간헐 실패 10건 테스트 결정화와 장부 정리(`1b2f2ce`, `aecb556`, 열린 확정 0건). 결정 5건 승인(2.1절), 다른 모델의 실화면 점검 가능 여부 시험 완료(3.4절) |
| **다음 작업** | 모든 단계 완료. 마지막 정기 리뷰와 `plan-close`(상시 문서 이관과 계획 폴더 삭제)는 사용자 지시 대기 |

**단계 요약** (단계별 상태는 6.1절 표가 유일한 기준)

| 묶음 | 단계 | 사용자가 얻는 것 | 조건 |
|---|---|---|---|
| **1단계** 데이터 보호와 확인된 결함 수정 | `1-1`~`1-3` | 설정/분석 폴더 손상 보존, 인코딩 기록 트랜잭션 안전화, 지정 저장 실패 감지, 크래시 보고서 추적성, 포커스 덮어쓰기 및 정기 리뷰 수정 | - |
| **2단계** UX 버그 자동 탐색 | `2-1`~`2-3` | 실제 Windows 화면에서 시나리오 캡처, 무작위 조작, 규칙 검사(잘림/겹침/이탈/Esc/멈춤)로 UX 버그 자동 발견과 수정, 사람 체크리스트 경량화, 유즈케이스 목록 상시 문서화 | 1단계 뒤, 실제 `data/*` 완전 격리 |
| **3단계** 실제 FFmpeg 전 과정 테스트 | `3-1` | 1초 합성 영상으로 프로빙부터 실제 인코딩, 태그, 배치, 재처리 방지까지 5~10초 안에 자동 검증 | `1-1` 뒤 |
| **4단계** 간헐 실패 정리 | `4-1` | 반복 간헐 실패 8건 해소로 테스트 신뢰도 회복 | - |

**결정 대기** 없음(확정 내용은 2.1절)

---

## 0. 작업 규칙

이 계획에만 적용하는 규칙(전역 규칙은 `AGENTS.md`, `docs/review.md`). 변경 대상 경로는 [적용 범위](scope.json)에 둔다.

- **실제 데이터 절대 보호**: 2단계 실화면 자동 탐색과 3단계 실제 FFmpeg E2E 테스트는 전용 `TemporaryDirectory`와 합성 영상 사본만 쓰며, 실행 시작 시 `src.core.paths.get_app_base_dir` 패치와 `tests/_sandbox.py` 동등 쓰기 가드로 실제 `data/*`, 레지스트리, 사용자 미디어 폴더 접근을 원천 차단한다.
- **연결 통합 제외**: `1-1` 인코딩 기록 트랜잭션 수정은 공용 `src/service/sql_transaction.py` 적용과 더티 연결 폐기만 수행하고, 5개 SQLite 저장소의 연결 풀 통합은 하지 않는다.
- **화면 캡처 범위**: 자동 탐색과 검증 에이전트는 앱 창의 위젯만 캡처하고(`QWidget.grab()`), 바탕화면, 화면 영역, 다른 창은 캡처하지 않는다. 에이전트에 맡길 때는 지시문에도 같은 제한을 적는다. 위젯 캡처로 확인할 수 없는 화면 문제는 사람 확인 항목으로 둔다.
- **점검 에이전트 운용**: `auto` 모드로 띄워도 실행 허가를 묻고 멈추는 경우가 있으므로 허가 대기를 확인하고, 허가하기 전에 실행할 스크립트를 읽는다. 요청한 모델과 실제 실행된 모델이 다를 수 있으므로 띄운 뒤 확인한다. 지적은 검토 담당이 코드로 확인한 것만 결함으로 올린다.
- **시안 선행**: 새 화면이나 설정 항목이 생기면 UI 구현 전 HTML 시안을 먼저 확인한다(`AGENTS.md` 3.1절).
- **보류 계획 경계**: `encode-history`(`encode_history.py`, `encode_output_history.py`, `encode_result_feed.py`)와 `encode-eta-accuracy`(`encode_eta_forecast.py`)는 현재 `hold` 상태이므로 스키마나 공개 계약을 깨지 않는 최소 수정만 하고 변경 시 해당 `plan.md` 참조를 맞춘다.
- **모델**: UX 자동 탐색 오라클 설계와 초기 판정(`2-1`)은 Opus급, 구현과 테스트(`1-1`~`1-3`, `2-2`, `2-3`, `3-1`, `4-1`)는 Sonnet급을 기준으로 한다(`docs/review.md` 11절).
- **메타 문서 자동 커밋**: 이 계획(`ux-qa-and-reliability`)의 메타 문서 갱신은 검토 담당이 사용자 확인을 따로 받지 않고 검증 뒤 자동으로 커밋한다.

---

## 1. 배경과 목표

### 1.1 출발점

- **실화면 UX 결함의 반복**: `QT_QPA_PLATFORM=offscreen`은 한글 글꼴, Win32 전체화면과 팝업 Z-order, OpenGL, 실제 DWM 테두리를 검증할 수 없다. 최근 `fix:` 커밋의 상당수가 실화면에서 나온 GUI 결함이었다(전체화면 팝업/영상 미표시, 1px 테두리, OpenGL 텍스처 삭제 오류, 드롭다운 가림, 긴 사유 잘림 등).
- **데이터 손실과 신뢰성 구멍**: 설정 파일(`config.json`)과 분석 폴더 기록(`analyzed_dirs.json`)이 손상 시 `.corrupt-*`로 보존되지 않고 덮어쓰기될 수 있으며, 인코딩 기록(`encode_history.py`) DB의 COMMIT 실패 시 미롤백 트랜잭션 잔류와 사용자 지정 DB 저장 실패 묵살이 확인되었다.
- **통합 검증 공백과 간헐 실패 누적**: 단위 테스트가 9,000건 이상이지만 실제 FFmpeg로 `프로빙 -> 평가 -> 인코딩 -> 태그 -> 비파괴 배치 -> 재처리 방지`를 관통하는 자동 테스트가 0건이고, 열린 확정 간헐 실패가 8건(상위 4건은 8~10회 반복) 쌓여 있다.
- **과제 분산 해소**: 소프트웨어공학 검토와 정기 리뷰 결과가 여러 곳에 흩어져 있어, 유즈케이스를 뼈대로 삼아 한 계획으로 묶어 실행 순서를 단순화한다.

### 1.2 목표와 사용 시나리오

- **목표 1 (유즈케이스 기준선)**: 앱 전체 사용자 흐름 24건(UC-01~UC-24)의 정상/예외 흐름, 정책, 검증 분담을 [docs/use_cases.md](../../use_cases.md)에 고정한다.
- **목표 2 (UX 버그 자동 탐색)**: 실제 Windows 화면에서 24개 유즈케이스의 핵심 화면을 자동으로 열어 조작하고, 규칙 검사(잘림, 겹침, 화면 이탈, Esc 닫기, 긴 멈춤, 테마 대비)와 시드 고정 무작위 조작으로 사람이 누르기 전에 버그를 잡는다.
- **목표 3 (확정 결함 즉시 해소)**: 데이터 보호, 트랜잭션, 크래시 보고서, 포커스 보존, 정기 리뷰 확인 항목을 1단계에서 먼저 고친다.
- **목표 4 (E2E와 테스트 신뢰도 회복)**: 합성 영상 실제 FFmpeg E2E 테스트를 편입하고, 간헐 실패 8건을 정리한다.

**유즈케이스 6개 영역 요약** (정상/예외 흐름, 검증 분담, 관련 정책 전문은 [docs/use_cases.md](../../use_cases.md))

| 영역 | 번호 | 핵심 기능 | 주 검증 수단 |
|---|---|---|---|
| A. 폴더와 분석 | UC-01~05 | 폴더 지정/자동완성/드롭, 3단계 분석/여백 감지/중단, 외부 점검, 비정상 종료/진단 | 자동 테스트 + 실화면 자동 |
| B. 탐색과 표 | UC-06~10 | 검색/열 필터/칩, 정렬/행 묶기/폴더 복원, 열 프리셋/좁게 보기, 행 조작/드래그, 되돌리기/선택 복원 | 자동 테스트 + 실화면 자동 |
| C. 판정과 지정 | UC-11~13 | 실시간 판별 기준/비트레이트 기준점, 실시간 예외 규칙(키워드/AST), 영상별 직접 지정 6종 | 자동 테스트 + 실화면 자동 |
| D. 미리 보기와 비교 | UC-14~16 | 내장 미리 보기/전체화면/정보 표시, 여백 미리 보기/직접 편집, 전후 비교/OpenGL 확대/왕복 | 실화면 자동 + 사람(화질/고DPI) |
| E. 직접 인코딩 | UC-17~20 | 3탭 브리핑/대기열/배치 실행, 일시중지/임시 보기/완료 후 동작, 교체 대기 처리, 중단 배치 재개 | 실제 FFmpeg E2E + 실화면 자동 + 사람(NVENC/절전) |
| F. 설정과 관리 | UC-21~24 | 5범주 설정/검색/테마/초기화, 단축키/안내 팝오버, 통합 데이터 정리, 작업 기록/CSV/도움말 | 자동 테스트 + 실화면 자동 + 사람(엑셀/드라이브) |

### 1.3 이 문서의 용어

- **실화면 자동 탐색**: `offscreen`이 아닌 실제 Windows GUI 플랫폼(`windows`)에서 격리된 임시 데이터로 앱 화면을 띄워 자동 조작, 캡처, 규칙 검사를 수행하는 수동 실행 스크립트
- **규칙 검사(오라클)**: 사람 눈 없이 위젯 지오메트리, 글꼴 크기, 화면 경계, 응답 시간, Qt/OpenGL 로그만으로 UI 이상을 판정하는 자동 규칙
- **시드 퍼징**: 고정 시드(`--seed`)로 허용된 UI 조작을 무작위 순서로 반복해 상태 꼬임, 크래시, 규칙 위반을 찾고 재현 순서를 기록하는 기법

---

## 2. 결정

### 2.1 확정한 결정

| 번호 | 결정 | 승인일 |
|---|---|---|
| D1 | 교체 대기(`REPLACE_PENDING`) 항목은 절약 합계에서 뺌 | 2026-12-22 |
| D2 | 통합 데이터 백업 버튼은 보류 | 2026-12-22 |
| D3 | 미연결 코드 2개(`designations_backup.py`, `encode_eta_forecast.py`)는 그대로 둠. D2와 `encode-eta-accuracy` 계획이 정해진 뒤 다시 봄 | 2026-12-22 |
| D4 | 신규 메타 검증 규칙 추가는 당분간 멈춤(기존 계약이 어긋난 것을 고치는 일은 허용) | 2026-12-22 |
| D5 | 유즈케이스 목록은 실화면 점검(`2-2`) 뒤 `docs/use_cases.md`로 승격. 정상/예외 흐름, 검증 방법, 관련 정책을 남기고 코드 줄 번호와 확인 상태는 뺌 | 2026-12-22 |

### 2.2 결정 상태

결정 대기 없음. 1단계 수정 7건(3.1절)과 정기 리뷰 low 수정/정리 3건(3.2절)을 진행하고, 실화면 확인 2건(3.2절)은 `2-2` 시나리오에 넣음.

---

## 3. 현재 상태

기준 커밋: `7d01edd` (2026-12-22). 아래 항목은 모두 코드와 스크립트 출력으로 직접 확인했다.

### 3.1 1단계 수정 대상 7건 (코드 확인)

1. **설정/분석 폴더 손상 미보존**: `src/core/settings/app_state.py:92-104` (`_read_raw_state_json`)와 `src/service/analyzed_dirs.py:106-115` (`_load_items`)가 파싱 실패 시 `.corrupt-<나노초>` 원본 보존 없이 기본값/빈 목록으로 폴백한다. 이후 자동 저장이 깨진 원본을 덮어쓴다(`docs/policy/app-data-and-ux.md:30` 현행 경계).
2. **인코딩 기록 COMMIT 실패 미롤백**: `src/service/encode/encode_history.py:589-601`의 자체 `_Transaction`은 COMMIT이 실패하면 ROLLBACK 하지 않는다. 공용 `src/service/sql_transaction.py:12-46` (`transaction`)은 이미 COMMIT 실패 롤백을 구현하고 있다. `encode_output_history.py`의 인라인 트랜잭션은 COMMIT 실패도 롤백하므로 결함이 아니라 중복 정리 대상이다.
3. **사용자 지정 DB 저장 실패 묵살**: `src/service/analysis_work_records.py:617-627` (`write_manual_targets`, `write_scale_algorithms`)이 `self._connection.run(..., None)`으로 실패를 삼켜 `src/gui/controllers/session_persistence.py:148-165`가 `saved_manual_targets`/`saved_scale_algorithms` 기준을 성공한 것처럼 갱신한다.
4. **비정상 종료 보고서 추적 정보 누락**: `src/core/diagnostics/report.py:155-171` (`build_report_text`)에 `environment_lines()`와 커밋 해시가 빠져 있고, `src/core/diagnostics/session.py:354-379` (`environment_lines`)에 `av`(PyAV)와 FFmpeg 버전이 없다.
5. **문서의 SQLite 테이블 수 불일치**: `README.md:28` ("19개 SQLite 테이블")과 `docs/policy/validation.md:49` ("19개 SQLite 상수")가 `docs/architecture.md:233,239` ("20개 테이블")과 어긋나며 `AGENTS.md` 4절 변동 수치 금지 원칙과도 충돌한다.
6. **종료 시 접힌 그룹의 포커스 덮어쓰기**: `src/gui/controllers/session_persistence.py:654-655` (`save_window_state`)가 `save_current_view_state()`(555-562줄)와 달리 `has_video_row` 검사 없이 `record_table_viewport(left, current)`를 호출해, 모든 그룹이 접힌 채 종료하면 `config.json`의 `table_current_filename`이 빈 문자열로 덮인다.
7. **테스트 메서드 섞임**: `tests/core/analysis/test_prober.py:434-472`의 `test_stream_format_entry_spec_requests_every_stream_summary_key` 안에 기존 `populate_keyframes` 조기 반환 검증(453-471줄)이 그대로 끼어 있다.

### 3.2 정기 리뷰 low 5건과 D1 대상 (코드 확인)

- **D1 확인**: `src/gui/controllers/encode_result_feed.py:61`이 `counts_as_saving=row.state is not EncodeState.FAILED`로 되어 있어 `REPLACE_PENDING`이 절약 합계에 포함된다.
- **최대화 상태에서 전체화면 해제 복원 누락**: `src/gui/preview/video_preview_window.py:109,836-851`이 진입 전 `isMaximized()`를 기억하지 않고 `showNormal()`만 호출해 최대화가 풀리며, 전체화면으로 바로 시작하면 `_windowed_geometry`가 비어 있다.
- **코드 정리 2건**:
  1. `src/gui/table/table_context_menu.py:362-371` (`_build_presets_submenu`): 지역 `palette` 대신 `get_active_palette()`를 다시 조회한다.
  2. `src/gui/preview/fullscreen_border.py:72-77` (`paint_fullscreen_frame`): `WM_NCPAINT`마다 `windll.user32`/`gdi32` `argtypes`/`restype`을 반복 대입하고 `GetStockObject.argtypes`가 빠져 있다.
- **실화면 확인 2건(미확인)**:
  1. `src/gui/menus/menu_base.py:36`: `label.setFixedWidth(MENU_INTRO_MIN_WIDTH_PX)`(240px)가 큰 글꼴(13pt 이상)이나 긴 항목 메뉴에서 오른쪽 빈 공간을 만드는지 실화면 확인 필요.
  2. `src/gui/compare/frame_compare_gl.py:707`: 실제 GPU OpenGL 컨텍스트에서 `glDeleteTextures(len(all_ids), all_ids)`가 `list[int]`를 예외 없이 받는지 실화면 확인 필요.

### 3.3 테스트 공백과 간헐 실패 백로그 (확인)

- **실제 FFmpeg E2E 0건**: `POLICY_REAL_FFMPEG_TESTS` 테스트는 미리 보기 미디어(`tests/gui/preview/test_preview_media.py`)와 측정 도구(`tests/tools/test_measure_policy.py`)에만 있으며, 프로빙부터 비파괴 배치와 재처리 방지까지 관통하는 자동 테스트가 없다.
- **열린 확정 간헐 실패 8건** (`scripts/flaky_backlog.py list`, 기준 커밋 `7d01edd`, 8개 그룹):

| 그룹 | 테스트 | 실패/확정 | 우선 |
|---|---|---|---|
| `tests.tools` | `test_check_runner.ShardProcessTests.test_fault_timeout_dumps_stack_inside_shard` | 10 / 9 | 높음 |
| `tests.gui.dialogs` | `test_exception_rules_dialog.ExceptionRulesPopoverTests.test_acceptance_enter_keeps_popover_open` | 10 / 8 | 높음 |
| `tests.gui.widgets` | `test_row_group_menu.TestRowGroupMenuInFilterBar.test_keyboard_navigation_highlights_the_active_row` | 9 / 9 | 높음 |
| `tests.gui.preview` | `test_preview_media.PreviewEndOfMediaTests.test_end_holds_last_frame_seek_back_works_and_play_restarts` | 9 / 8 | 높음 |
| `tests.gui.table` | `test_table_window_lifetime.TableChildWidgetLifetimeTests.test_context_menus_do_not_accumulate_after_repeated_opens` | 3 / 1 | 일반 |
| `tests.gui` | `test_gui_window_workflow.TestGUIWindowWorkflow.test_criteria_change_applies_report_only_after_background_eval` | 1 / 1 | 일반 |
| `tests.gui.controllers` | `test_encode_coordinator.EncodeCoordinatorTests.test_accepted_start_marks_targets_pending_and_shows_the_chip` | 1 / 1 | 일반 |
| `tests.gui.styles` | `test_qss_preview.CropActionPaintTests.test_rendered_background_alpha_is_zero_for_both_buttons` | 1 / 1 | 일반 |

### 3.4 다른 모델의 실화면 점검 시험 (확인)

2026-12-22에 결함 5개(버튼 글자 잘림, 문구 겹침, 낮은 대비, 선택 개수 미갱신, `Esc`로 닫히지 않는 창)를 심은 시험용 창을 만들고, 서로 다른 제공자의 Sonnet급 모델 4종이 소스 없이 직접 조작하고 캡처해 점검했다.

- 4종 모두 캡처 이미지를 직접 읽었고 심은 결함 5개를 모두 찾음. 심지 않았지만 사실인 지적(버튼 무반응, 생략 경로의 툴팁 없음)도 나옴
- 시험용 자료 때문에 생긴 오탐, 실행 허가 대기, 바탕화면 캡처가 각각 일부 모델에서 있었음(0절 운용 규칙의 근거)
- 시험용 창에 앱 글꼴을 지정하지 않아 굴림으로 그려졌는데 4종 모두 지적하지 않음. 의도를 알아야 판단하는 어색함은 AI 판독에 맡길 수 없음
- 한계: 작은 창에 눈에 띄는 결함을 넣은 쉬운 시험이므로 실제 앱에서의 탐지율은 `2-2`에서 확인해야 함

---

## 4. 설계

### 4.1 유즈케이스 색인과 검증 분담

- 24개 유즈케이스([docs/use_cases.md](../../use_cases.md))를 기준으로 모든 검증을 3개 층으로 나눈다.
  1. **자동 테스트(`unittest`)**: 비즈니스 규칙, 예외 흐름, DB/설정 저장, 오프스크린 상태 전이.
  2. **실화면 자동 탐색(`scripts/ux_probe.py`)**: 글꼴 렌더링, 잘림, 겹침, 팝업 위치, `Esc` 닫기, 테마 전환 대비, OpenGL 컨텍스트, 전체화면/최대화 전환, 긴 멈춤.
  3. **사람 확인(`docs/qa_checklist.md`)**: 자동 탐색으로 판정할 수 없는 OS/하드웨어/주관 화질 항목만 남긴다.

### 4.2 UX 버그 자동 탐색 도구 설계

목표는 사용자가 수동으로 눌러 보지 않아도 실제 Windows 화면의 배치, 입력, 테마, 팝업, OpenGL 결함을 한 번의 명령으로 최대한 잡아내는 것이다.

- **배치 경로**: `scripts/ux_probe.py`(진입 CLI)와 필요 시 보조 모듈(`scripts/ux_probe_rules.py`, `scripts/ux_probe_scenarios.py`). 수동 실행 도구이며 `check.ps1` 기본 실행에는 넣지 않는다(실화면 창이 뜨므로).
- **실제 `data/*`와 사용자 미디어 격리**:
  - 실행마다 전용 `TemporaryDirectory`를 만들어 `data/`와 FFmpeg `lavfi` 1초 합성 영상 3~5개(가로, 세로, 여백 있음, 긴 파일명, 한글 파일명)만 넣는다.
  - 앱 위젯을 만들기 전에 `src.core.paths.get_app_base_dir`를 임시 폴더로 패치하고, `tests/_sandbox.py`와 같은 경로 쓰기 가드(임시 폴더와 지정 출력 폴더 밖 파일 쓰기, SQLite 열기, `QSettings` 레지스트리 쓰기 차단)를 켠다.
  - 캡처 PNG와 탐지 리포트(`report.json`, 요약 `report.html`)는 `--out <임시 또는 지정 폴더>`에만 저장하고 저장소 안에는 남기지 않는다.
- **탐색 모드 3가지**:
  1. **시나리오 자동 조작과 캡처**: UC-01~UC-24의 핵심 화면(메인 창, 필터 바 3단계 접힘, 헤더/행 우클릭 메뉴, 열 필터 팝오버, 예외 규칙 팝오버, 설정 5범주 + 620px 아이콘 레일, 단축키 안내 팝오버, 데이터 정리 창, 작업 기록 3탭, 도움말 4탭, 미리 보기 + 정보 표시 + 여백 편집 + 설정 팝업 + 전체화면, 전후 비교 OpenGL + 미리 보기 왕복, 인코딩 3탭 + 최소 크기)을 `QTest`와 이벤트 루프로 순서대로 열고 캡처한다.
  2. **규칙 검사 오라클 6종**: 매 시나리오 단계와 퍼징 단계마다 위젯 트리를 검사한다.
     - **글자 잘림**: 가시 `QLabel`, `QAbstractButton`, `QTabBar`, `QCheckBox`의 `fontMetrics` 필요 폭/높이가 표시 영역을 넘고 의도된 말줄임(`ElidingButton`, 파일명 열 등 화이트리스트)이 아닌 경우
     - **위젯 겹침**: 같은 부모의 가시 형제 위젯 `geometry()` 교집합이 임계 면적을 넘는 경우(의도된 오버레이, 토스트, 도크, 플로팅 팝업 화이트리스트 제외)
     - **화면 밖 팝업/메뉴/창**: 가시 최상위 창, 팝업, `QMenu`가 속한 화면 `availableGeometry()` 밖으로 나가는 경우
     - **Esc 닫기와 창 누수**: 팝업/대화상자/미리 보기에 `Esc`를 보낸 뒤 닫히지 않거나 비가시 고아 창/모달 잠금이 남는 경우
     - **긴 멈춤과 런타임 오류**: 단일 조작 응답 시간이 500ms를 넘거나 처리되지 않은 파이썬 예외, Qt `Warning`/`Critical`, OpenGL 오류가 발생한 경우
     - **테마 전환 일관성**: 다크 <-> 라이트 전환 뒤 가시 텍스트의 전경/배경 명도 대비가 기준(예: 3.0:1 이상)에 미달하거나 스타일/아이콘 갱신이 누락된 경우
  3. **시드 고정 무작위 조작(퍼징)**: `--seed <정수> --steps <N>`(기본 150단계)으로 허용된 상태 전환(탭 이동, 검색/지움, 열 프리셋/좁게 보기/행 묶기/접힘 전환, 정렬, 팝업 열기/`Esc` 닫기, 테마 전환, 창 크기/최대화/전체화면 토글, 미리 보기/비교 전환)을 무작위 조합 실행한다. 예외나 규칙 위반이 나오면 시드와 직전 30단계 동작 로그를 `repro_<seed>.json`으로 저장해 그대로 재현한다.
- **앱과 같은 화면 조건**: 앱 시작 경로의 글꼴(`make_ui_font()`), 테마, 스타일시트를 그대로 적용해 띄운다. 빠뜨리면 Qt 기본 글꼴(한글 Windows는 굴림)로 그려져 글자 폭과 잘림 판정이 실제와 달라진다. 적용한 상태에서도 굴림으로 그려지는 글자는 결함으로 올린다.
- **키 입력 전달**: 자식 위젯에 직접 보낸 시험 키 입력은 실제 키보드와 전달 경로가 다를 수 있으므로 창 핸들(`windowHandle()`)로 보내고, `2-1`에서 실제 동작과 일치하는지 확인한다.
- **조건 조합 행렬**:
  - 테마: `dark`, `light`
  - 글꼴 크기: 앱 기본(10pt), 큰 글꼴(13pt)
  - 창 크기: 최소 근접(메인 900x600, 설정 580x500 레일 경계, 인코딩 380x440), 일반(1280x800), 최대화
  - 화면 상태: 일반 <-> 전체화면, 최대화 <-> 전체화면, 미리 보기 <-> 전후 비교 왕복
  - 정기 리뷰 실화면 미확인 2건(`menu_base.py` 13pt 설명 줄 폭, `frame_compare_gl.py` `glDeleteTextures` 컨텍스트 재생성/종료)을 시나리오에 직접 포함한다.
- **자동 탐색으로 잡지 못하는 사람 확인 항목 (명시적 분리)**:
  - 다중 모니터(100%/150%/200% 서로 다른 DPI) 간 창 이동과 팝업 모니터 소속, 1:1 물리 픽셀 육안 확인
  - Windows 탐색기 태그/별점 표시, 재생 중 외부 이름 변경/삭제, 휴지통 없는 USB/네트워크 드라이브 `.part` 처리
  - 시스템 절전 방지 및 완료 후 실제 절전/종료 카운트다운, 개발자 모드 앱 2개 동시 실행 `dev.log` 순환
  - 10분 NVENC 일시중지/재개, AV1 10비트 재생, 실제 HDR/VR(`sv3d`) 표본 화질, 고배속 두 영상 동기화 체감, 엑셀 CSV 열기
  - 캡처에 찍히지 않는 화면 출력 문제(전체화면이 검게 나오는 경우 등), 의도를 알아야 판단하는 모양의 어색함
  - `2-2`에서 `docs/qa_checklist.md`를 자동 탐색 대체 항목과 사람 전용 잔여 항목으로 정리한다.

### 4.3 1단계 데이터 보호 및 결함 수정 설계

- **설정/분석 폴더 손상 보존 (`1-1`)**:
  - `app_state.py` `_read_raw_state_json`과 `analyzed_dirs.py` `_load_items`에서 JSON 파싱 실패(`ValueError`) 또는 최상위 타입 불일치(`dict`/`list` 아님)가 나면 `os.replace`로 `<원본>.corrupt-<time.time_ns()>`에 옮겨 보존한 뒤 기본값/빈 목록을 반환한다.
  - 파일 부재나 `OSError`(잠금/접근 거부)에서는 원본을 옮기지 않아 정상 파일을 실수로 이동하는 사고를 막는다(`AnalysisConnection` 원칙 준용). `docs/policy/app-data-and-ux.md`의 현행 경계 절을 함께 갱신한다.
- **인코딩 기록 트랜잭션 (`1-1`)**:
  - `encode_history.py`의 자체 `_Transaction`과 `encode_output_history.py`의 인라인 `BEGIN IMMEDIATE/COMMIT/ROLLBACK`을 공용 `src/service/sql_transaction.py`의 `transaction`으로 바꾼다.
  - 실행 예외 뒤 `conn.in_transaction`이 남으면 해당 스레드 연결을 맵에서 빼고 닫아 다음 쓰기의 연쇄 실패를 막는다.
- **사용자 지정 저장 실패 전파 (`1-1`)**:
  - `WorkRecordRepository.write_manual_targets`/`write_scale_algorithms`가 성공 여부(`bool`)를 반환하도록 바꾸고(`table_view_state`와 동일 패턴), `SessionPersistence`는 저장 실패 시 `saved_manual_targets`/`saved_scale_algorithms` 기준을 갱신하지 않고 경고 로그와 재시도 가능 상태를 유지한다.
- **크래시 보고서, 포커스, 테스트, 문서 (`1-2`)**:
  - `SessionInfo`에 짧은 커밋 해시(`git_short_hash()`)를 저장하고, `report.py` `build_report_text()`에 `environment_lines()` 섹션을 추가하며, `session.py` `environment_lines()`에 이미 로드된 `av.__version__`과 마지막 확인 FFmpeg 버전(있으면)을 1줄 추가한다.
  - `session_persistence.py` `save_window_state()`에서도 `has_video_row`가 거짓이면 `table_current_filename` 기존 값을 유지한다.
  - `tests/core/analysis/test_prober.py:453-471`을 독립 테스트 메서드로 분리한다.
  - `README.md:28`과 `docs/policy/validation.md:49`에서 고정 숫자 `"19개"`를 제거해 `docs/architecture.md`와의 드리프트를 없앤다.
- **정기 리뷰 low 수정/정리 및 D1 (`1-3`)**:
  - `video_preview_window.py`: 전체화면 진입 전 `isMaximized()` 상태를 함께 기록해 해제 시 최대화였으면 `showMaximized()`로 복원하고, 전체화면 바로 시작 때도 기본 일반 크기가 비지 않게 보정한다.
  - `table_context_menu.py`: `_build_presets_submenu()`에 `palette` 인자를 넘겨 전역 재조회를 없앤다.
  - `fullscreen_border.py`: `windll.user32`/`gdi32` `argtypes`/`restype` 설정(`GetStockObject.argtypes` 포함)을 모듈 수준 1회 초기화 헬퍼로 추출한다.
  - D1에 따라 `encode_result_feed.py:61`을 `counts_as_saving=row.state is EncodeState.DONE`으로 고치고 관련 테스트를 맞춘다.

### 4.4 실제 FFmpeg 합성 영상 E2E 테스트 설계 (`3-1`)

- **파일**: `tests/service/encode/test_encode_e2e_real.py` (기존 `POLICY_REAL_FFMPEG_TESTS=1` 환경변수로 활성화, FFmpeg/ffprobe 부재 시 스킵하지 않고 환경변수 켜진 경우 명시 안내).
- **입력**: 테스트 `TemporaryDirectory` 안에서 FFmpeg `lavfi`로 생성하는 1초 합성 영상 3종(일반 H.264 MP4, 커버 이미지 포함 MP4, MKV).
- **검증 경로**: `prober` -> 평가 -> `EncodeRunner`(`archive_original`, `separate_output`, `replace_original` 3종 정책) -> Xtra/MKV 태그 기록 확인 -> 사후 검증 통과 -> 비파괴 배치(보관 원본 해시 일치, `.part` 잔존 0건) -> `EncodeOutputHistory` 기록 -> 재프로빙 시 이미 인코딩 판정으로 재처리 방지 확인 + 중단 후 재개 1건.
- **성능 목표**: 전체 5~10초 이내(1초 저해상도 합성 입력 + 빠른 CPU 프리셋).

### 4.5 간헐 실패 8건 정리 설계 (`4-1`)

- `flaky-sweep` 스킬 절차를 따른다.
- 8~10회 반복 확정된 상위 4건(`test_fault_timeout_dumps_stack_inside_shard`, `test_acceptance_enter_keeps_popover_open`, `test_keyboard_navigation_highlights_the_active_row`, `test_end_holds_last_frame_seek_back_works_and_play_restarts`)을 먼저 `scripts/flaky_repeat.py --times 20 --load 8`로 재현하고 원인을 수정한 뒤 나머지 4건을 정리한다.
- 테스트 코드만 수정해 타이밍/포커스/비동기 대기를 결정적으로 고치며 단언을 약화하지 않는다. 병합 후 `scripts/flaky_backlog.py resolve --note ...`로 장부를 닫는다.

### 4.6 유즈케이스 상시 문서 승격 (`2-3`)

- `refs/use_cases.md`를 `2-2`에서 확인한 내용으로 고친 뒤 `docs/use_cases.md`로 옮김. 코드 줄 번호와 확인 상태는 금방 낡으므로 빼고 정상/예외 흐름, 검증 방법, 관련 정책만 남김
- `AGENTS.md` 0.1절 문서 지도와 `scripts/meta_docs.json`에 함께 등록함(두 곳의 일치를 기존 검사가 확인하므로 새 검증 규칙은 만들지 않음, D4)

---

## 5. 범위 밖과 리스크

### 5.1 보류 항목 (계획 밖, 마감 때 `docs/todo.md`로 옮김)

| 항목 | 보류 이유 | 다시 꺼낼 조건 |
|---|---|---|
| 통합 데이터 백업 버튼(D2) | 1단계 손상 보존이 먼저 | PC 이전이나 DB 손상 대비가 필요할 때 |
| 불변식과 테스트 연결 표(`contracts.json` 매핑) | D4 메타 규칙 동결과 맞지 않으며 3단계 E2E가 직접 회귀를 막아 줌 | 불변식 회귀가 테스트 누락으로 재발할 때 |
| 의존성 잠금(`requirements-lock.txt`, Python 상한, `bootstrap.ps1`) | 현재 로컬 단일 환경에서 급하지 않음 | PC 교체, `.venv` 재생성 장애, Python/PyQt6 업그레이드 시 |
| 스키마 이전 전 자동 백업(`data/backups/pre-migrate-*`) | 1단계 손상 보존이 우선 | 스키마 파괴적 변경 또는 롤백이 필요한 대형 이관 작업 전 |
| DB 크기 관리(`VACUUM`, `wal_checkpoint`, `quick_check`, 보존 정책) | 현 사용량에서 지연이 확인되지 않음 | `encode-history` 활성화 뒤 DB 비대화나 정리 후 용량 미회수 체감 시 |
| 큰 GUI 클래스 분리(`main_window.py`, `video_preview_window.py`, `frame_compare_view.py`) | 기능/UX 버그 수정 대비 리팩터링 범위가 큼 | 해당 파일이 900줄 선제 검토선을 넘거나 2단계에서 상태 꼬임 버그가 집중 발견될 때 |
| 인메모리 캐시 개편(`CacheRegistry` -> 단일 폴더 스냅샷) | 이미 `docs/todo.md` 6.5절 별도 후속 계획으로 분리됨 | 다중 폴더 전환 메모리 누적이나 재평가 I/O 지연이 문제될 때 |
| 커버리지 설정 불일치(`pyproject.toml` `branch = true` vs `check_shards.py` `branch=False`) | 동작 버그가 아니라 설정 표기 불일치 | 검증 스크립트(`check_shards.py`)를 손볼 때 함께 정리 |

### 5.2 기각 항목

| 항목 | 기각 이유 |
|---|---|
| `SampleTunerCache`의 WAL 누락이 잠금 문제를 만든다는 지적 | SQLite WAL 모드는 연결별 임시 속성이 아니라 DB 파일에 영구 저장되는 설정이며, 같은 `video_cache.sqlite3`을 여는 다른 저장소가 이미 WAL을 설정한다. (단, 필요 시 무음 예외 로깅만 별도 소폭 점검) |
| 테스트 비공개(`._`) 접근 래칫(순증가 차단 게이트) | 1인 프로젝트에서 리팩터링/테스트 작성 마찰 대비 이득이 작다. `docs/policy/calibration.md`의 기존 기각 취지(모듈 수정 시 점진 해소, 정기 리포트 관찰)를 유지한다. |
| 클린 환경 검증 스크립트(`verify_clean_venv.ps1`) | 로컬 개인 앱에서 별도 가상환경 생성 검증 스크립트를 유지할 실익이 작다. |

### 5.3 리스크 표

| 리스크 | 영향 | 대응 |
|---|---|---|
| 실화면 규칙 검사의 오탐 과다(의도된 말줄임, 오버레이, 토스트) | 진짜 UX 버그가 오탐에 묻혀 도구를 안 쓰게 됨 | `2-1`에서 의도된 말줄임/오버레이 화이트리스트를 명시하고, 초기 실행으로 오탐 0건 기준선을 맞춘 뒤 `2-2` 퍼징에 들어감 |
| 실화면 탐색 중 실제 `data/*` 또는 레지스트리 오염 | 사용자 설정, 지정, 이력 손상 | 시작 시 `get_app_base_dir` 패치 + `_sandbox.py` 쓰기 가드를 강제하고, 가드 동작 자체를 단위 테스트로 먼저 검증 |
| 실제 FFmpeg E2E 실행 시간 증가 | `check.ps1` 검증 루프 지연 | 1초 저해상도 합성 입력 + 고속 프리셋으로 5~10초 이내를 유지하고 기존 `POLICY_REAL_FFMPEG_TESTS=1`에 편입 |
| `hold` 상태 계획(`encode-history`, `encode-eta-accuracy`)과 파일 겹침 | 후속 계획 착수 시 충돌 | 1단계 수정은 트랜잭션/결과 집계 최소 변경으로 제한하고 스키마나 공개 계약을 바꾸지 않음 |
| 점검 에이전트가 바탕화면을 캡처해 사용자 화면이 외부 모델로 전송됨 | 개인 정보 노출, 되돌릴 수 없음 | 0절 화면 캡처 범위를 지시문에 반드시 적고, 실행 뒤 캡처 크기를 확인함 |

---

## 6. 단계

### 6.1 단계표

| 단계 | 내용 | 선행 | 근거 | 모델 | 사용자가 보는 변화 | 상태 |
|---|---|---|---|---|---|---|
| `1-1` | 설정/분석 폴더 손상 보존 + 인코딩 기록 공용 `sql_transaction` 및 더티 연결 폐기 + 사용자 지정 저장 실패 전파 | - | 3.1절(1~3), 4.3절 | Sonnet급 | 파일 손상 시 원본 보존, 인코딩 기록 연쇄 실패와 지정 저장 유실 방지 | `병합` |
| `1-2` | 비정상 종료 보고서 커밋/환경 정보 + 종료 시 접힌 그룹 포커스 덮어쓰기 수정 + `test_prober.py` 분리 + 문서 SQLite 테이블 수 정리 | - | 3.1절(4~7), 4.3절 | Sonnet급 | 크래시 보고서에 버전/커밋/PyAV/FFmpeg 포함, 그룹 접은 종료 뒤 포커스 유지 | `병합` |
| `1-3` | 정기 리뷰 low 수정/정리 3건(미리 보기 최대화 복원, 헤더 메뉴 팔레트, 전체화면 테두리 1회 초기화) + 교체 대기 절약 합계 제외 | - | 2.1절(D1), 3.2절, 4.3절 | Sonnet급 | 최대화 -> 전체화면 -> 해제 시 최대화 유지, 정확한 절약 합계 | `병합` |
| `2-1` | 실화면 UX 자동 탐색 도구 구축(격리 샌드박스, 시나리오 캡처, 규칙 검사 6종, 시드 퍼징, 조건 조합) | `1-1`, `1-2`, `1-3` | 4.1절, 4.2절, `docs/use_cases.md` | Opus급 | 한 명령으로 실제 Windows 화면의 UI 잘림, 겹침, 이탈, 멈춤을 자동 탐지 | `병합` |
| `2-2` | 24개 유즈케이스 실화면 시나리오/퍼징 실행, 정기 리뷰 실화면 2건(`menu_base.py` 13pt, `frame_compare_gl.py` `glDeleteTextures`) 확인, 발견 UX 버그 수정과 `docs/qa_checklist.md` 경량화 | `2-1` | 3.2절, 4.2절, `docs/use_cases.md` | Sonnet급 | 실화면 UX 버그 사전 수정, 사람이 직접 눌러 볼 체크리스트 대폭 축소 | `병합` |
| `2-3` | 유즈케이스 목록을 `docs/use_cases.md`로 승격하고 문서 지도에 등록 | `2-2` | 2.1절(D5), 4.6절 | Sonnet급 | 계획이 끝난 뒤에도 기능 목록과 확인 방법이 남음 | `완료` |
| `3-1` | 합성 `lavfi` 1초 영상 3종 실제 FFmpeg 전 과정 E2E 테스트 추가 및 `POLICY_REAL_FFMPEG_TESTS=1` 편입 | `1-1` | 3.3절, 4.4절 | Sonnet급 | 실제 FFmpeg 인코딩, 태그, 배치, 재처리 방지 회귀를 자동 차단 | `병합` |
| `4-1` | 간헐 실패 백로그 10건(계획 초안 8건에서 2건 추가 확인) 해소(`flaky-sweep`, 상위 4건 우선) 및 장부 `resolve` | - | 3.3절, 4.5절 | Sonnet급 | `check.ps1` 반복 간헐 실패 제거 | `병합` |


### 6.2 다음 순서

1. `1-1`, `1-2`, `1-3`을 순서대로 병합해 확인된 데이터/UX 결함을 먼저 정리한다.
2. `2-1`로 실화면 UX 자동 탐색 도구를 만들고 `2-2`에서 실행해 발견한 실제 UX 버그와 정기 리뷰 실화면 2건을 처리한 뒤 `2-3`에서 유즈케이스를 승격한다.
3. `3-1`(실제 FFmpeg E2E)과 `4-1`(간헐 실패 8건 정리)을 마무리한다.

### 6.3 단계별 작업 카드

- **`1-1` (데이터 보호/트랜잭션)**: `app_state.py`, `analyzed_dirs.py`, `encode_history.py`, `encode_output_history.py`, `analysis_work_records.py`, `analysis_store.py`, `session_persistence.py`, `docs/policy/app-data-and-ux.md` + 대응 테스트. 손상 파일 보존과 COMMIT 실패 롤백/더티 연결 폐기, 지정 쓰기 실패 시 저장 기준 미갱신을 단위 테스트로 검증.
- **`1-2` (진단/포커스/문서)**: `session.py`, `report.py`, `session_persistence.py`, `tests/core/analysis/test_prober.py`, `README.md`, `docs/policy/validation.md` + 대응 테스트.
- **`1-3` (정기 리뷰 low + D1)**: `video_preview_window.py`, `table_context_menu.py`, `fullscreen_border.py`, `encode_result_feed.py` + 대응 테스트.
- **`2-1` (UX 자동 탐색 엔진)**: `scripts/ux_probe*.py`, `tests/tools/test_ux_probe*.py`(격리 가드, 규칙 검사 6종, 시나리오, 퍼징, 리포트, CLI 단위 검증).
- **`2-2` (실화면 탐색 실행과 수정)**: `scripts/ux_probe.py` 실행(다크/라이트, 기본/13pt, 창 크기/전체화면, 퍼징), `menu_base.py` 13pt와 `frame_compare_gl.py` `glDeleteTextures` 확인, 발견 결함 수정 + `docs/qa_checklist.md` 경량화 + 유즈케이스 진입점(`파일:줄`)과 흐름을 코드와 대조.
- **`2-3` (유즈케이스 승격)**: `docs/use_cases.md` 신설, `AGENTS.md` 0.1절, `scripts/meta_docs.json`. 메타 문서이므로 검토 담당이 편집함.
- **`3-1` (실제 FFmpeg E2E)**: `tests/service/encode/test_encode_e2e_real.py` 추가, `POLICY_REAL_FFMPEG_TESTS=1` 실행 시간과 결과 확인.
- **`4-1` (간헐 실패 8건)**: `flaky-sweep` 절차로 상위 4건 -> 나머지 4건 해소 후 `scripts/flaky_backlog.py list` 0건 확인.

---

## 7. 수용 기준

### 7.1 전 단계 공통 조건

- `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts\check.ps1` 통과(0 errors, 0 warnings, 0 skips).
- 실행 과정에서 실제 `data/*`, 레지스트리, 사용자 미디어 폴더에 어떤 쓰기도 발생하지 않음.
- 동작이나 경계가 바뀐 항목은 `docs/policy/`와 `docs/qa_checklist.md`에 같은 변경에서 동기화함.

### 7.2 단계별 통과 조건

- **1단계 (`1-1`~`1-3`)**: 손상된 `config.json`/`analyzed_dirs.json` 로드 시 `.corrupt-<나노초>` 보존 테스트 통과, COMMIT 실패 뒤 같은 스레드 재쓰기 성공 테스트 통과, 지정 DB 실패 시 저장 기준 미갱신 테스트 통과, 크래시 보고서에 커밋 해시와 `environment_lines()` 포함, 접힌 그룹 종료 시 포커스 파일명 유지, `test_prober.py` 2개 테스트 분리, 최대화 -> 전체화면 -> 해제 시 최대화 복원 확인.
- **2단계 (`2-1`~`2-3`)**: `scripts/ux_probe.py`가 임시 폴더 격리 가드 아래 다크/라이트 x 기본/13pt x 창 크기/전체화면 시나리오와 시드 퍼징을 오류 없이 완주하고 리포트/캡처를 생성함. 정기 리뷰 실화면 2건(`menu_base.py` 13pt, `frame_compare_gl.py` `glDeleteTextures`)과 자동 탐색에서 나온 유효 UX 버그가 수정되거나 원인/대응이 기록됨. `docs/qa_checklist.md`에서 자동 대체 항목과 사람 전용 항목이 구분됨. `docs/use_cases.md`가 문서 지도에 등록되고 메타 동기화 검사를 통과함.
- **3단계 (`3-1`)**: `POLICY_REAL_FFMPEG_TESTS=1` 환경에서 `tests/service/encode/test_encode_e2e_real.py`가 10초 내외로 통과하고, 3종 배치 정책의 원본 보존/태그/이력/재처리 방지/중단 재개를 모두 검증함.
- **4단계 (`4-1`)**: `scripts/flaky_backlog.py list`가 열린 확정 0건을 출력하고, 8건 모두 `flaky_repeat.py --times 20 --load 8`에서 20/20 통과함.

---

## 8. 진행 기록

- `1-1`: 구현 `2e3db3b`, 감사 지적 수정 `555e957`, 병합 `bdd71f8`. 설정/분석 폴더 JSON 손상 원본을 `.corrupt-<나노초>`로 보존하고, 인코딩 기록 트랜잭션을 공용 `sql_transaction`으로 통일해 더티 연결을 폐기하며, 직접 지정/크기 조절 맵 저장 실패를 전파해 저장 기준을 유지. 자동 감사 high(잘못된 UTF-8 해독 실패)와 low(잠금 재시도 중 더러운 연결)를 수정했고, 보존 `os.replace` 실패 시 덮어쓰기 방지 low 1건은 사람 확인 123번으로 남김. `check.ps1` 통과(트리 `4373a1cf00`).
- `1-3`: 구현 `3ef65e3`, 감사 지적 수정 `a4d50b8`, `54c1ef4`, 병합 `4b4df3e`. 미리 보기 전체화면 복원(최대화 유지와 일반 창 자리/크기 보존, 바로 시작 위치 비강제), 헤더 프리셋 팔레트 재사용, 전체화면 테두리 Win32 서명 1회 초기화, 교체 대기 절약 합계 제외(D1). Sol medium 감사의 지적을 수정한 뒤 No findings(감사 기록 `20261222-162159-reviewer-audit`).
- `1-2`: 구현 `018a81f`, 감사 지적 수정 `250314a`, `ab40e66`, `81fa410`, 병합 `65e898c`. 비정상 종료 보고서에 이전 실행 도구 환경과 현재 실행 환경을 구분하고 커밋 해시, PyAV, 마지막 확인 FFmpeg 버전을 포함했으며, 모든 그룹이 접힌 상태에서도 최근 포커스 파일명을 유지해 복원하도록 수정. 프로버 테스트 분리와 SQLite 테이블 수 표기 문서 정리, 공용 도구 버전 상태를 core 직속 `runtime_tools.py`로 이동. Sol medium 감사 뒤 core 영역 교차 임포트와 저수준 지적을 정리했고, 마지막 Sonnet medium 감사에서 high/medium 0건과 low 2건(현재 행이 바뀌지 않은 누름의 포커스 기억, 아키텍처 문서 문장)은 사람 확인 124번으로 남김(감사 기록 `20261222-170408-reviewer-audit`).
- 정기 리뷰 `7d01edd`~`65e898c` 지적 수정: low 정리 `e0b5828`(인코딩 이력 더티 연결 판정 공용화, 보고서 환경 테스트 보강), 인코딩 임시 보기 복원 시 평소 포커스와 현재 영상 행 보존 `f831684`, 손상 설정 보존 실패 뒤 후속 저장의 원본 덮어쓰기 차단과 경합 처리 `d2008d2`(감사 기록 `20261222-175725-reviewer-audit`), 배경 지정 재읽기 병합과 정리 삭제 반영 및 시작 저장 기준 초기화 `56bd4aa`. 각 수정은 검토 담당이 코드로 확인해 병합.
- `2-1`: 구현 `673941c`, Neon medium 감사 수정과 Opus high 재감사 지적 수정 `a4588cc`, 병합 `3438d16`. `scripts/ux_probe*.py`에 임시 폴더 격리 샌드박스, FFmpeg `lavfi` 합성 영상, UC-01~UC-24 및 실화면 2건 시나리오, 규칙 검사 6종(글자 잘림/대체 글꼴, 겹침, 화면 이탈, Esc/창 누수, 멈춤/Qt 경고/OpenGL, 테마 대비/잔존 스타일), 조건 행렬(다크/라이트 x 10/13pt x 900x600/1280x800/maximized), 시드 퍼징, 오프라인 JSON/HTML 리포트를 구현. Opus high 감사에서 캡처 시점 규칙 검사 누락, 행 우클릭 13pt 설명 라벨 미표시, 720p 미만 합성 영상으로 OpenGL 비교 화면 빈 상태, 퍼징 조기 중단, 조건별 재현 파일 덮어쓰기, 대기 시간 과다 제외, 글리프 대체 글꼴 미탐지, 조건 정보 누락, 숨은 QMenu 누수 미탐지를 확인해 수정. 실제 Windows 스모크로 `REVIEW-MENU-13PT`, `REVIEW-GL-DELETE-TEXTURES`, 퍼징을 확인했고, 앱 쪽 R3/R4/R5 후보는 `2-2` 처리 대상으로 남김. `check.ps1` 통과(트리 `f66bfdce7c`).
- `2-2`: Claude Sonnet 5.6으로 UC-01부터 UC-12까지 시험하고 한도에 따라 Codex Sol medium으로 UC-13부터 UC-24까지 이어서 진행, 워크트리 구현 `dcfc7c3`, 병합 `1958792`. 24개 유즈케이스를 하나씩 정상/예외 흐름과 실화면 캡처로 확인해 `docs/plans/ux-qa-and-reliability/refs/use_cases.md`와 `docs/qa_checklist.md`(자동 점검 범위와 사람 전용 항목 구분)를 갱신. 실제 앱 결함으로 행 더블클릭 재생 불가, 재시작 뒤 현재 행과 첫 묶음 머리글 유실, 셀 밖 글자 그리기, 표준 버튼 영문 표시, 드롭 안내 겹침, 100% 남은 시간 표시, 분석 모드 팝업 키보드 접근, 자동완성 안내 폭, 표 메뉴 닫기 Qt 활성화 경고를 수정하고 회귀 테스트를 추가. 프로브의 캡처 시점과 실제 크기, GL 텍스처 해제 검사, 메뉴 실행 대기, 창 누수와 경고 분류, 시나리오도 보강. 최종 실화면 시나리오 36건, 캡처 126건과 퍼징 600단계에서 오류 0건, `check.ps1` 통과(트리 `db6b1071af`, 9193 tests). 실제 미디어, 탐색기, 외부 끌어 놓기, 장치/DPI, Excel 열기와 단축키 안내 키보드 열기는 사람 확인으로 남김. 사용자 결정 대기: 설정 창 뒤에 가려지는 진단 보고서 실패 문구의 창 안 표시 여부, 예외 규칙 팝오버를 열 때 입력 칸 포커스, 설정 창 미리 생성(계측 632ms와 639ms)과 시작 응답성/첫 열기 지연의 균형.
- `2-3`: 검토 담당이 `docs/plans/ux-qa-and-reliability/refs/use_cases.md`를 `2-2` 확인 내용에 맞춰 `docs/use_cases.md`로 승격, 커밋 `2d4931d`. 코드 줄 번호, 입증 상태, 시점별 점검 기록을 빼고 UC-01부터 UC-24까지 정상/예외 흐름, 검증 방법(자동 테스트, 실화면 자동, 실제 FFmpeg E2E, 사람), 관련 정책만 남겼다. `AGENTS.md` 0.1 문서 지도, `scripts/meta_docs.json`, `README.md` 문서 표에 등록하고 `docs/qa_checklist.md`와 계획의 참조를 `docs/use_cases.md`로 맞췄다. 위생 검사와 `tests.tools.test_metadata_sync`, `tests.tools.test_meta_manifest` 통과(78 tests), 커밋 훅의 메타 동기화 검사 191 tests 통과.
- `3-1`: Claude Sonnet 5.6 medium 에이전트로 실제 FFmpeg E2E 모듈 추가, 워크트리 구현 `dd9701c`, 병합 `fc57f5f`, `scripts/test_coverage_exceptions.json`에서 해소 함수 3건 제거. `tests/service/encode/test_encode_e2e_real.py`가 160x90 15fps 1초 합성 영상 3종(일반 MP4, 커버 MP4, MKV)으로 보관/별도 폴더/원본 교체 3종 정책의 원본 보존, 태그(MP4 Xtra/MKV), 결과 이력 지문, `.part` 0건, 재처리 방지(재프로빙 뒤 `PASS_ALREADY_ENCODED`와 직접 지정 예외), 강제 종료 뒤 `.part` 정리와 재개를 검증. `POLICY_REAL_FFMPEG_TESTS=1`일 때만 실행하고 꺼지면 건너뛰며, 켠 상태에서 도구가 없으면 오류로 안내. 실행 9.27초, 9.88초, 9.38초, 직접 확인 9.73초(파이썬 시작 포함 10.38초), `check.ps1` 통과(트리 `4022783905`, 9197 tests, 171.3초). 범위 밖 기존 관찰: `EncodeProcess`의 stdout/stderr 파이프 미닫힘 ResourceWarning. 별도 폴더 이름 번호/덮어쓰기 조합, 변환 우선, 사용자 즉시 중지 경로는 자동 E2E 밖.
- `4-1`: Claude Sonnet 5.6이 9개 그룹 기준선(20회/부하 8회)을 먼저 실행한 뒤 5시간 한도로 중단하고, Codex Sol medium이 같은 워크트리에서 이어서 5개 테스트 모듈을 결정화, 병합 `1b2f2ce`와 `aecb556`. `tests/tools/test_check_runner.py`(샤드 타이머 전 `slow_probe` 사전 로드), `tests/core/diagnostics/test_encode_trace_log.py`(두 프로세스 준비 장벽과 잠금 대기 상한 재정의, 기본 상한 타임아웃 검사는 기존 별도 테스트 유지), `tests/gui/test_gui_window_workflow.py`(고정 보고서로 실제 평가기 스레드와 GUI 전달을 확인하고 슬라이더 제출 횟수는 동기 호출에서 확인), `tests/gui/preview/test_preview_media.py`(로드/탐색/첫 프레임 준비 뒤 재생, 종료와 재시작 신호를 실제 조건으로 대기), `tests/gui/table/test_table_window_lifetime.py`(전역 열 프리셋 공급자를 공개 setter로 비움). 나머지 4개 모듈은 현재 코드에서 수정할 경쟁 조건을 특정하지 못해 유지했고 기준선 20/20을 확인. 검토 담당이 장부 10개 테스트를 대상으로 그룹별 20회/부하 8회를 다시 실행해 모두 20/20을 확인했으며, 미리 보기 EOF 테스트가 초기 보완 뒤에도 1회 실패해 로드 준비 뒤 재생하도록 한 번 더 보완한 뒤 단독 30/30과 미리 보기 4개 조합 20/20을 확인. 최종 `check.ps1` 통과(트리 `e7ee9b5155`, 9197 tests, 192.2초), `flaky_backlog.py resolve`로 열린 확정 10건을 닫아 장부 열린 확정 0건. 남은 관찰: 잠금 대기 상한 재정의와 삭제 창의 열 프리셋 공급자 잔존 가능성은 제품 경계 밖 테스트 대응으로 남김.

---

## 부록. 개정 이력

| 판 | 날짜 | 주요 변경 |
|---|---|---|
| 1판 | 2026-12-22 | 초안 작성(기준 커밋 `7d01edd`). 24개 유즈케이스(`refs/use_cases.md`), 실화면 UX 자동 탐색, 1단계 확정 수정 7건, 결정 5건(D1~D5) 승인, 다른 모델의 실화면 점검 시험(3.4절), 실제 FFmpeg E2E, 간헐 실패 8건, 정기 리뷰 low 5건, 보류 7건과 기각 3건 통합 정리 |

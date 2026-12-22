# 시스템 유즈케이스 목록 (UC-01 ~ UC-24)

기준 커밋: `7d01edd` (2026-12-22). 메뉴바(`src/gui/menus/`), 상단/필터 바(`src/gui/widgets/`), 표와 우클릭 메뉴(`src/gui/table/`), 컨트롤러와 대화상자(`src/gui/controllers/`, `src/gui/dialogs/`, `src/gui/settings/`, `src/gui/preview/`, `src/gui/compare/`, `src/gui/encode/`, `src/gui/help/`)를 훑어 정리했다.

- 표기: **확인**은 커밋 `7d01edd` 코드와 테스트 파일 존재를 직접 확인한 사실, **미확인**은 실제 화면, 실제 FFmpeg, 실기기 동작을 확인하지 않은 상태
- 검증 방법 구분: `자동 테스트`(기존 `unittest` 오프스크린/단위), `실화면 자동`(2단계 Windows 실화면 시나리오/규칙 검사/퍼징), `사람`(캡처나 자동 조작으로 판정할 수 없는 실기 확인)

---

## A. 폴더 선택과 3단계 분석

### UC-01. 작업 폴더 지정, 추가, 드래그 앤 드롭과 경로 자동완성
- **진입점**: `src/gui/menus/menu_file.py:43` (`build_file_menu`, `Ctrl+O`/`Ctrl+Shift+O`), `src/gui/widgets/header_bar.py:317` (`HeaderBar`, `Alt+D`), `src/gui/widgets/path_autocomplete.py:440` (`PathAutocomplete`), `src/gui/window_layout.py:477` (`handle_drop_dirs_event`), `src/gui/main_window.py:681` (`MainWindow.set_working_directory`)
- **정상 흐름**: 폴더 선택, 최근 폴더, 드롭, 또는 직접 입력(하위 폴더 자동완성 200개, `Tab`/`Enter`)으로 작업 폴더를 지정하면 기존 폴더 보기 상태를 저장하고 새 폴더 캐시를 복원하거나 빈 상태를 표시한다.
- **예외 흐름**: 없는 경로 입력 시 원복 대신 입력 유지와 오류 안내, 없는 최근 폴더 선택 시 목록 제거 경고, 다중 폴더에서 단일 교체 시 확인, 작업 중 폴더 전환/드롭 차단.
- **관련 정책**: `docs/policy/app-data-and-ux.md` (공유 핸들 보호, 외부 변경 점검과 앱 수명 주기)
- **검증 방법**: `자동 테스트`(경로 파싱/자동완성/전환) + `실화면 자동`(팝업 화면 밖 이탈, IME/긴 경로 잘림, Esc 닫기) + `사람`(실제 Windows 탐색기 외부 드롭, 네트워크 경로 지연)
- **현재 상태**: 오프스크린 단위 테스트 존재 확인, 큰 글꼴/다중 모니터 자동완성 팝업 배치는 미확인.

### UC-02. 빠른 분석과 정밀 분석 실행 및 중단
- **진입점**: `src/gui/widgets/header_bar.py:112` (`SplitAnalyzeButton`), `src/gui/menus/menu_analysis.py:43` (`build_analysis_menu`, `F5`/`Esc`), `src/gui/controllers/task_runner.py:193` (`TaskRunner.start_analyze`), `src/gui/controllers/task_runner.py:288` (`TaskRunner.cancel`)
- **정상 흐름**: 빠른 분석(기본 메타데이터) 또는 정밀 분석(키프레임 간격 실측 포함)을 시작하면 진행률과 남은 시간을 하단에 표시하고, 완료 시 표와 대시보드를 갱신하며 정밀 분석 뒤 여백 잘라내기가 켜져 있으면 전체 여백 감지를 이어 실행한다.
- **예외 흐름**: `Esc` 또는 중단 버튼으로 실행 중인 `ffprobe`를 즉시 종료하고 완료분을 유지한다. 작업 중 폴더 전환, 설정 초기화, 직접 지정은 차단된다.
- **관련 정책**: `docs/policy/analysis.md` (탐색, 프로빙, 캐시), `docs/policy/app-data-and-ux.md` (시작/종료 순서와 워커 취소)
- **검증 방법**: `자동 테스트`(가짜 프로세스/취소) + `실화면 자동`(진행 막대/흐림 효과/중단 버튼 전환) + `사람`(대용량 실제 폴더/네트워크 드라이브 중단 반응)
- **현재 상태**: 단위/흐름 테스트 존재 확인, 실화면 진행 중 UI 멈춤 및 재분석 블러 가독성은 미확인.

### UC-03. 화질 분석과 여백 감지 실행 및 중단
- **진입점**: `src/gui/menus/menu_analysis.py:43` (`build_analysis_menu`), `src/gui/table/table_context_menu.py:512` (`show_row_context_menu`), `src/gui/controllers/frame_analysis_controller.py:305` (`FrameAnalysisController.run_mode`), `src/gui/controllers/frame_analysis_controller.py:300` (`detect_crop_all`)
- **정상 흐름**: 전체 또는 선택 영상에 화질 분석(여백 감지 + 축소 후보 측정 + VMAF/SSIM 확인)이나 여백 감지 단독 실행을 돌려 `활성 화면`, `축소 후보` 열을 자동 표시하고 건별로 캐시에 저장한다. 키프레임이 없으면 정밀 분석을 먼저 실행한다.
- **예외 흐름**: 예외 규칙, 이미 인코딩, HDR, 인터레이스, 해상도 직접 지정 영상은 자동 건너뜀 사유를 표시하고, 수동 선택 시에는 HDR만 건너뛴다. `Esc`/중단 시 완료된 영상 캐시는 보존한다.
- **관련 정책**: `docs/policy/analysis.md` (화질 분석과 여백 감지)
- **검증 방법**: `자동 테스트`(경량 대역 흐름/건너뜀 사유) + `실화면 자동`(분석 모드 팝업 슬라이더, 상태 줄 단계 전환, 12px 아이콘 겹침) + `사람`(실제 PyAV vs CLI, 회전/HDR/libvmaf 부재 환경)
- **현재 상태**: 가짜 평면 테스트 존재 확인, 실화면 팝업 키보드 이동과 아이콘 겹침은 미확인.

### UC-04. 외부 파일 변경 자동 점검과 수동 새로고침
- **진입점**: `src/gui/controllers/external_resync.py:109` (`ExternalResyncCoordinator.request`), `src/gui/main_window.py:692` (`MainWindow.refresh_current_folder`, `Ctrl+R`)
- **정상 흐름**: 창 활성화(최소 2초 간격), 외부 드래그 뒤(150ms), 인코딩 종료 시 폴더 변경을 점검해 삭제만 있으면 재프로빙 없이 행을 빼고, 추가/변경이면 기존 키프레임 포함을 유지해 재분석한다.
- **예외 흐름**: 분석/인코딩 중 점검은 충돌을 막기 위해 미루거나 버린 뒤 인코딩 종료 시 1회 실행한다. 없는 파일 조작 시 제외 건수 안내 또는 목록 재확인을 수행한다.
- **관련 정책**: `docs/policy/app-data-and-ux.md` (외부 변경 점검과 없는 파일 안내)
- **검증 방법**: `자동 테스트`(시그니처 비교/prune/재분석 분기) + `실화면 자동`(새로고침 후 스크롤/선택 유지) + `사람`(큰 폴더 점검 중 창 닫기 안전성)
- **현재 상태**: 컨트롤러 테스트 존재 확인, 큰 폴더 점검 중 창 종료 실기 동작은 미확인.

### UC-05. 비정상 종료 복구 안내와 진단 보고서 만들기
- **진입점**: `src/gui/crash_notice_bar.py:113` (`attach_pending_crash_notice`), `src/gui/settings/diagnostics_card.py:74` (`build_diagnostics_card`), `src/gui/controllers/dialog_coordinator.py:131` (`DialogCoordinator.open_settings`)
- **정상 흐름**: 이전 실행이 정상 종료 표식 없이 끝났으면 다음 시작 때 `crash_*` 보고서를 만들고 상단 안내 막대로 알리며, 설정의 진단 카드에서 진단 폴더 열기와 진단 ZIP 생성을 제공한다.
- **예외 흐름**: 진단 준비/종료 예외는 앱 시작과 종료를 막지 않는다. 현재 비정상 종료 보고서에 커밋 해시와 환경 정보(`environment_lines`)가 빠져 있다(1단계 수정 대상).
- **관련 정책**: `docs/policy/app-data-and-ux.md` (진단, 비정상 종료 감지와 로그 순환)
- **검증 방법**: `자동 테스트`(보고서 조립/ZIP/표식) + `실화면 자동`(안내 막대 줄바꿈, 다크/라이트 가독성, 닫기 버튼) + `사람`(개발자 모드 동시 실행 `dev.log` 순환)
- **현재 상태**: 보고서 커밋 해시/환경 정보 누락을 코드로 확인(`src/core/diagnostics/report.py:155-171`), 실화면 안내 막대 줄바꿈은 미확인.

---

## B. 탐색, 필터, 표 배치와 상태 복원

### UC-06. 검색, 열별 필터, 여백 확인 칩과 필터 초기화
- **진입점**: `src/gui/widgets/filter_bar.py:168` (`FilterTuningBar`, `Ctrl+F`/`Ctrl+Shift+F`), `src/gui/table/column_filter_popover.py:406` (`ColumnFilterPopover.popup_at_section`)
- **정상 흐름**: 검색어 입력(150ms 디바운스)으로 표시 열 일치 구간을 강조하고, 열 헤더 필터 팝오버(열거/범주/수치 범위/미측정/문자열)와 `여백 확인 필요`/`구간별 여백 차이` 칩(합집합)으로 행을 좁힌다. `필터 초기화`로 한 번에 해제한다.
- **예외 흐름**: 칩을 켠 채 확인 처리한 영상은 사라지지 않고 흐린 확인 표시로 고정된다. 좁은 창 폭에서 필터 바는 3단계로 접히고 접힌 컨트롤은 팝업으로 조작한다.
- **관련 정책**: `docs/policy/app-data-and-ux.md` (필터, 검색 강조, 정렬과 행 묶기)
- **검증 방법**: `자동 테스트`(프록시 모델/필터 규칙/칩 고정) + `실화면 자동`(필터 바 3단계 접힘 잘림, 팝오버 화면 경계/Esc 닫기, 테마별 강조 대비) + `사람`(없음, 실화면 자동으로 대체 목표)
- **현재 상태**: 단위 테스트 존재 확인, 필터 바 3단계 접힘과 13pt 글꼴 잘림은 미확인.

### UC-07. 정렬, 행 묶기와 그룹 접힘, 폴더별 보기 상태 복원
- **진입점**: `src/gui/table/table_grouping_coordinator.py:57` (`RowGroupingCoordinator.apply_group_by`), `src/gui/controllers/session_persistence.py:217` (`load_folder_view_state`), `src/gui/controllers/session_persistence.py:625` (`save_window_state`)
- **정상 흐름**: 다중 안정 정렬과 행 묶기/그룹 접힘을 적용하고, 폴더를 전환하거나 앱을 재시작하면 폴더별 검색/필터/정렬/묶기/접힘/칩과 맨 위/포커스 행을 복원한다. 처음 여는 폴더는 기본값으로 시작한다.
- **예외 흐름**: 인코딩 임시 보기 중 변경은 평소 보기 상태에 저장하지 않는다. 손상된 `table_view_state` JSON은 `table_view_state_corrupt`에 보존한다. 현재 종료 시 모든 그룹이 접혀 있으면 `config.json`의 포커스 파일명이 빈 값으로 덮이는 결함이 있다(1단계 수정 대상).
- **관련 정책**: `docs/policy/app-data-and-ux.md` (표 조작, 되돌리기, 필터와 상태 복원)
- **검증 방법**: `자동 테스트`(저장/복원/손상 보존) + `실화면 자동`(그룹 접힘/펼침, 키보드 이동, 폴더 전환 복원) + `사람`(없음)
- **현재 상태**: `save_window_state` 포커스 덮어쓰기 결함 확인(`src/gui/controllers/session_persistence.py:654-655`), 간헐 실패 `test_keyboard_navigation_highlights_the_active_row` 9회 반복 확인.

### UC-08. 열 프리셋, 열 표시/순서/너비 조절과 좁게 보기
- **진입점**: `src/gui/window_layout.py:519` (`TableDisplayCoordinator`), `src/gui/menus/menu_view.py:87` (`build_view_menu`), `src/gui/table/table_context_menu.py:375` (`show_header_context_menu`)
- **정상 흐름**: 6종 열 프리셋(`기본`, `화질, 해상도`, `기술 사양`, `인코딩`, `구성`, `전체`) 전환, 열 표시/순서/너비 조절, 모든 열 너비 맞춤, 좁게 보기 토글을 수행하며 프리셋별 사용자 배치를 기억한다.
- **예외 흐름**: `이름` 열과 마지막 표시 열은 숨길 수 없다. 헤더 우클릭 `열 표시` 하위 메뉴는 화면 높이 안에서 스크롤된다. 헤더 메뉴 설명 줄의 큰 글꼴 정렬은 실화면 미확인이다.
- **관련 정책**: `docs/policy/app-data-and-ux.md` (열 프리셋, 저장과 폭)
- **검증 방법**: `자동 테스트`(프리셋/직렬화/되돌리기) + `실화면 자동`(헤더 우클릭 스크롤, 열 제목 2줄 겹침, 다크/라이트 체크/라디오 구분, 큰 글꼴 메뉴 설명 줄) + `사람`(없음)
- **현재 상태**: 단위 테스트 존재 확인, `_build_presets_submenu` 팔레트 재조회 확인(`src/gui/table/table_context_menu.py:362-371`), 실화면 스크롤/체크 가시성 미확인.

### UC-09. 표 행 조작(재생, 탐색기 열기, 복사, 외부 드래그)
- **진입점**: `src/gui/table/table_context_menu.py:512` (`show_row_context_menu`), `src/gui/table/table_actions.py:21` (`launch_video_file`, `Return`), `src/gui/table/table_drag.py:61` (`TableDragController`)
- **정상 흐름**: 더블클릭/`Enter`로 기본 플레이어 재생, 탐색기에서 위치 열기(`Ctrl+Shift+R`), 파일명/전체 경로/예정 FFmpeg 명령 복사, 외부 앱으로 복사 전용 드래그를 수행한다.
- **예외 흐름**: 10개 이상 일괄 재생 시 확인, 탐색기 열기 최대 5창 제한, 원본 보존/재분석 필요 행만 선택해 명령 복사 시 안내 후 클립보드 유지, 외부 드래그에서 `MoveAction` 차단.
- **관련 정책**: `docs/policy/app-data-and-ux.md` (행 조작, 외부 드래그와 메뉴)
- **검증 방법**: `자동 테스트`(액션/명령 복사/드래그 MIME) + `실화면 자동`(우클릭 메뉴 위치/Esc 닫기/반복 열기 누수) + `사람`(실제 기본 플레이어 실행, 재생 중 이름 변경/삭제)
- **현재 상태**: 단위 테스트 존재 확인, 간헐 실패 `test_context_menus_do_not_accumulate_after_repeated_opens` 3회 확인.

### UC-10. 다단계 되돌리기/다시 실행과 선택 복원
- **진입점**: `src/gui/controllers/shortcuts_controller.py:244` (`ShortcutsController.trigger_undo`, `Ctrl+Z`/`Ctrl+Y`), `src/gui/table/table_selection_keeper.py:19` (`SelectionHistory`, `Alt+Z`/`Alt+Y`)
- **정상 흐름**: 설정, 판별 기준, 예외 규칙, 직접 지정, 단축키, 전체 초기화, 열 배치를 최대 50단계 되돌리고 다시 실행한다(연속 조정 800ms 병합). 2개 이상 선택 축소/해제는 최대 20단계 선택 복원한다.
- **예외 흐름**: 텍스트 입력창에 포커스가 있으면 입력창 되돌리기를 우선한다. 작업 중이거나 인코딩 임시 보기 중에는 표/직접 지정 되돌리기를 차단하고 사유를 알린다.
- **관련 정책**: `docs/policy/app-data-and-ux.md` (다단계 되돌리기와 열 이력, 선택/스크롤/포커스 복원)
- **검증 방법**: `자동 테스트`(스냅샷/병합/차단) + `실화면 자동`(연속 슬라이더/열 변경 뒤 `Ctrl+Z`/`Ctrl+Y` 화면 일관성) + `사람`(없음)
- **현재 상태**: 단위 테스트 존재 확인, 실화면 복합 창(설정/도움말/표 동시 열린 상태) 되돌리기 반영은 미확인.

---

## C. 실시간 판정 튜닝, 예외 규칙, 직접 지정

### UC-11. 실시간 판별 기준 튜닝과 비트레이트 기준점 조정
- **진입점**: `src/gui/controllers/dialog_coordinator.py:221` (`DialogCoordinator.open_tuner`, `Ctrl+T`), `src/gui/controllers/settings_change_controller.py:113` (`on_criteria_changed`)
- **정상 흐름**: 화질 상한/하한, 키프레임 상한, 절약 기준, `화질 기준값`과 양방향 연동된 `예상 출력 비트레이트`를 조정하면 `ffprobe` 재실행 없이 대시보드와 표를 즉시 재평가한다.
- **예외 흐름**: 분석/인코딩 작업 중에는 판별 기준 편집을 잠근다. 스핀박스 직접 입력 중에도 값이 정상 반영되어야 하며 `Shift`/방향키 및 `Tab` 이동이 한 칸씩 움직여야 한다.
- **관련 정책**: `docs/policy/evaluation.md` (판정, 용량 추정), `docs/policy/app-data-and-ux.md` (설정 대화상자 자동 저장)
- **검증 방법**: `자동 테스트`(평가기/양방향 연동) + `실화면 자동`(스핀박스 직접 입력/Tab 이동/대시보드 갱신/다크-라이트 그래프와 칩 가독성) + `사람`(없음)
- **현재 상태**: 단위 테스트 존재 확인, 간헐 실패 `test_criteria_change_applies_report_only_after_background_eval` 1회 확인, 실화면 스핀박스 입력과 칩 줄바꿈은 미확인.

### UC-12. 실시간 예외 규칙 편집(키워드, AST 조건식)
- **진입점**: `src/gui/controllers/dialog_coordinator.py:338` (`DialogCoordinator.open_exception_editor`, `Ctrl+Shift+E`), `src/gui/dialogs/exception_rules_dialog.py:101` (`ExceptionRulesDialog`), `src/gui/menus/menu_edit.py:40` (`build_edit_menu`, `Delete`/`Shift+Delete`)
- **정상 흐름**: 예외 규칙 팝오버에서 키워드나 AST 안전 조건식(`v.*`, `lambda v:`)을 추가/수정/삭제/토글하면 즉시 표와 매칭 수에 반영되고, 팝오버 내부 `Ctrl+Z`/`Ctrl+Y`와 비활성 규칙 보존을 지원한다.
- **예외 흐름**: 허용되지 않은 AST 구문/오류 식은 안전하게 차단하고 안내한다. 작업 중에는 편집을 잠그고, 상단 영역이 접힌 상태에서는 창 가운데로 팝오버를 띄운다.
- **관련 정책**: `docs/policy/evaluation.md` (예외 규칙), `docs/policy/app-data-and-ux.md` (비모달 창)
- **검증 방법**: `자동 테스트`(AST 화이트리스트/팝오버/매칭 수) + `실화면 자동`(자동완성 드롭다운 위치, Tab/Space 스위치 조작, 창 끝에서 화면 밖 이탈 방지, Esc 닫기) + `사람`(없음)
- **현재 상태**: 단위 테스트 존재 확인, 간헐 실패 `test_acceptance_enter_keeps_popover_open` 10회 반복 확인.

### UC-13. 영상별 직접 지정(인코딩 지정/제외, 해상도, 보간, VR, 여백 제외)
- **진입점**: `src/gui/controllers/manual_target_controller.py:63` (`ManualTargetController.request`, `Ctrl+0`~`Ctrl+9`/`Ctrl+Shift+0`), `src/gui/controllers/manual_target_controller.py:100` (`request_scale_algorithm`), `src/gui/menus/menu_selection.py:73` (`build_selection_actions`)
- **정상 흐름**: 선택 영상에 인코딩 지정(변환 우선), 인코딩 제외, 출력 해상도(규격/축소 안 함/비트레이트 맞춤/후보 적용), 크기 조절 방식 11종, VR 보호, 여백 제외를 지정하고 DB에 저장한 뒤 즉시 재평가한다.
- **예외 흐름**: 작업 중에는 메뉴/단축키/컨트롤러 모두 차단한다. 예외/HDR 영상에는 해상도 지정을 막되 자동 해제는 허용한다. 현재 DB 저장 실패 시 상위 저장 기준이 갱신되어 실패가 묻히는 결함이 있다(1단계 수정 대상).
- **관련 정책**: `docs/policy/evaluation.md` (직접 지정 우선순위), `docs/policy/app-data-and-ux.md` (SQLite 저장소)
- **검증 방법**: `자동 테스트`(우선순위/차단/DB 실패 전파) + `실화면 자동`(메뉴 활성 조건/툴팁/단축키 피드백) + `사람`(없음)
- **현재 상태**: DB 쓰기 실패 묵살 확인(`src/service/analysis_work_records.py:617-627`, `src/gui/controllers/session_persistence.py:148-165`).

---

## D. 내장 미리 보기, 여백 편집, 전후 비교

### UC-14. 내장 미리 보기 재생, 탐색, 전체화면, 정보 표시, 설정 팝업
- **진입점**: `src/gui/preview/preview_controller.py:319` (`PreviewController.preview_selected`, `Space`), `src/gui/preview/video_preview_window.py:410` (`VideoPreviewWindow.show_path`)
- **정상 흐름**: 선택한 영상을 내장 창에서 재생하고 재생/일시중지(`K`), 구간 이동(`Left`/`Right`, `Shift` 6배), 1프레임 이동(`,`/`.`), 배속(`[`, `]`, `\`), 이전/다음 영상(`Up`/`Down`), 전체화면(`F`), 정보 표시(`I`, 드래그/리사이즈/휠), 배경 색(`Shift+B`), 설정 팝업을 조작한다.
- **예외 흐름**: 재생 중에도 Windows 공유 핸들로 인코딩 배치 잠금을 피한다. 현재 최대화 상태에서 전체화면 진입 후 해제 시 최대화가 풀리고, 전체화면 바로 시작 시 `_windowed_geometry`가 비는 문제가 있다(1단계 정기 리뷰 low 확인 대상).
- **관련 정책**: `docs/policy/analysis.md` (내장 미리 보기), `docs/policy/app-data-and-ux.md` (Windows 공유 핸들 잠금 해제)
- **검증 방법**: `자동 테스트`(키 입력/정보 표시/재생기 상태) + `실화면 자동`(전체화면 진입-해제-최대화 복원, 1px 테두리, 정보 상자/설정 팝업/단축키 안내 가독성과 Esc 닫기) + `사람`(실제 재생 중 인코딩 잠금, 150%/200% 고DPI, 소유 창 닫기 크래시 없음)
- **현재 상태**: 최대화 해제 문제 코드 확인(`src/gui/preview/video_preview_window.py:836-851`), 간헐 실패 `test_end_holds_last_frame_seek_back_works_and_play_restarts` 9회 반복 확인.

### UC-15. 여백 미리 보기와 활성 화면 직접 편집
- **진입점**: `src/gui/preview/preview_crop_editor.py:177` (`PreviewCropEditor.toggle_preview`, `B`)
- **정상 흐름**: 잘라낼 여백을 경고색/사선 오버레이로 표시하고, 남길 영역 이동과 8방향 손잡이 크기 조절, 상단 좌표 HUD, `Ctrl+Z` 20단계 되돌리기, `자동 감지로 되돌리기`/`전체 화면 유지` 버튼으로 수동 활성 화면을 저장해 재평가한다.
- **예외 흐름**: 크기 미확인 영상은 비활성 사유 툴팁 표시. 끌기 중 `Esc`는 끌기만 취소. 창 테두리 리사이즈가 편집 손잡이를 가로채지 않아야 한다.
- **관련 정책**: `docs/policy/analysis.md` (여백 미리 보기와 수동 활성 화면)
- **검증 방법**: `자동 테스트`(좌표 변환/히스토리/가드) + `실화면 자동`(오버레이/잘림 알약/편집 도구 모음 가독성, 좁은 폭 잘림, Esc 취소) + `사람`(창 테두리 끌기와 손잡이 경합 체감)
- **현재 상태**: 단위 테스트 존재 확인, 간헐 실패 `test_rendered_background_alpha_is_zero_for_both_buttons` 1회 확인, 실화면 오버레이 대비는 미확인.

### UC-16. 전후 비교(인코딩 결과/축소 비교, 확대, 미리 보기 왕복)
- **진입점**: `src/gui/controllers/frame_compare_controller.py:158` (`FrameCompareController.open_path`, `Shift+Space`), `src/gui/compare/frame_compare_view.py:308` (`FrameCompareView.load_session`)
- **정상 흐름**: 단일 창에서 인코딩 결과 또는 축소 비교 프레임을 분할선(`1`), 즉시 전환(`2`/`C`), 좌우 비교(`3`), 확대(`10%~800%`, 확대 표시 방식 4종), 상하 바 접기(`H`)로 비교하며 `Shift+Space`로 미리 보기와 시점/재생/배속/음량/배경을 유지해 왕복한다.
- **예외 흐름**: PyAV 미지원/회전 영상은 FFmpeg 폴백 디코딩, 0.25초 초과 시점 전환만 작은 로딩 배지 표시. 실제 GPU 컨텍스트에서 `glDeleteTextures` 호출 오류 여부는 실화면 확인이 필요하다.
- **관련 정책**: `docs/policy/analysis.md` (전후 비교)
- **검증 방법**: `자동 테스트`(비교 세션/레이아웃/단축키) + `실화면 자동`(OpenGL 컨텍스트 생성-종료-재열기 오류 0건, 미리 보기 왕복 Z-order, 좁은 폭 잘림, 상단 바 자동 숨김) + `사람`(고배속 두 파일 동기화, 1:1 물리 픽셀 선명도, 회전/폴백 표본 화질)
- **현재 상태**: `glDeleteTextures` 실 GPU 호출 미확인(`src/gui/compare/frame_compare_gl.py:707`), 실화면 왕복/좁은 폭 잘림은 미확인.

---

## E. 직접 인코딩, 배치 제어, 결과 처리

### UC-17. 인코딩 브리핑, 대기열 선택과 배치 실행
- **진입점**: `src/gui/controllers/encode_coordinator.py:260` (`EncodeCoordinator.start_from_menu`, `Ctrl+G`), `src/gui/encode/encode_progress_window.py:273` (`EncodeProgressWindow.start_batch`)
- **정상 흐름**: 단일 3탭(`요약`, `진행`, `결과`) 창을 `요약` 브리핑에서 열어 예상 절약, 원본 교체 경고, 변환 트리를 확인하고, `진행` 탭 대기열에서 제외할 영상을 체크 해제한 뒤 배치를 시작한다. 정밀 결정/샘플 예측/본 인코딩/사후 검증/`.part` 비파괴 배치/태그와 이력 기록 순으로 진행한다.
- **예외 흐름**: FFmpeg 미설치/대상 없음 시 시작 비활성 사유 표시. 원본 교체 시 재확인, 인코딩 실패/폐기 시 원본을 건드리지 않고 사유를 기록한다. 현재 `EncodeHistory`/`EncodeOutputHistory`의 COMMIT 실패 시 트랜잭션 잔류 결함이 있다(1단계 수정 대상).
- **관련 정책**: `docs/policy/encoding.md` (인코딩 계획, 품질 제어, 사후 검증, 배치 실행)
- **검증 방법**: `자동 테스트`(가짜 프로세스 서비스) + `실화면 자동`(3탭/브리핑 카드/최소 크기 380x440 잘림/테마 전환 아이콘 갱신) + `실제 FFmpeg E2E`(3단계 3종 정책 x 합성 영상 전 과정) + `사람`(NVENC 10분 일시중지/재개, AV1 10비트, 탐색기 태그)
- **현재 상태**: 가짜 프로세스 테스트 존재, 실제 FFmpeg E2E 0건 확인, COMMIT 실패 미롤백 확인(`src/service/encode/encode_history.py:589-601`, `encode_output_history.py:106-119`), 간헐 실패 `test_accepted_start_marks_targets_pending_and_shows_the_chip` 1회 확인.

### UC-18. 인코딩 진행 중 제어, 메인 표 임시 보기, 완료 후 동작
- **진입점**: `src/gui/encode/encode_progress_window.py:172` (`EncodeProgressWindow`), `src/gui/controllers/batch_view_controller.py:120` (`BatchViewCoordinator.show`), `src/gui/controllers/encode_completion.py:47` (`CompletionFlow.start`)
- **정상 흐름**: 일시중지/재개, 현재 영상 후 중지, 전체 중지로 배치를 제어하고, `메인 표에서 보기`로 이번 배치 영상만 임시 보기로 본 뒤 `이전 보기 복원`으로 평소 필터/선택/스크롤로 돌아온다. 완료 후 절전/종료 카운트다운을 제공한다.
- **예외 흐름**: 실행 중 창 닫기 시 확인과 안전한 종료 대기, 임시 보기 중 평소 폴더 보기 상태/열 배치 저장 잠금.
- **관련 정책**: `docs/policy/encoding.md` (배치 실행, 임시 보기, 완료 후 동작)
- **검증 방법**: `자동 테스트`(배치 제어/임시 보기/카운트다운) + `실화면 자동`(진행 카드/비트레이트 그래프/임시 보기 배너/최소 크기 겹침) + `사람`(Windows 절전 방지 및 실제 절전/종료 카운트다운)
- **현재 상태**: 단위 테스트 존재 확인, 실화면 그래프 선 겹침과 실제 절전/종료는 미확인.

### UC-19. 교체 대기 항목 처리와 남은 파일 정리
- **진입점**: `src/gui/controllers/encode_item_actions.py:82` (`EncodeItemActions.retry_replace`), `src/gui/encode/encode_progress_window.py:569` (`confirm_replace`)
- **정상 흐름**: 원본 파일 잠금이나 크기 급증 상한 초과로 `교체 대기`에 남은 항목을 결과 탭에서 전후 비교한 뒤 재시도, 포기, 지정 영상 교체, 또는 폐기로 처리한다.
- **예외 흐름**: 교체 실패 시 원본과 `.part`를 모두 보존한다. 현재 `REPLACE_PENDING`이 `counts_as_saving=True`로 들어가 완료 요약 절약 합계에 포함되는 문제가 있다(D1 결정 대기).
- **관련 정책**: `docs/policy/encoding.md` (사후 검증과 배치, 교체 대기)
- **검증 방법**: `자동 테스트`(재시도/포기/합계 집계) + `실화면 자동`(결과 목록 줄바꿈/배지/버튼 가독성) + `사람`(재생 중 파일 잠금 교체 재시도와 앱 재시작 복구)
- **현재 상태**: `REPLACE_PENDING` 절약 합계 포함 코드 확인(`src/gui/controllers/encode_result_feed.py:61`).

### UC-20. 중단된 배치 재개 확인과 이어서 인코딩
- **진입점**: `src/gui/controllers/encode_resume_prompt.py:53` (`EncodeResumePrompt.check`), `src/gui/controllers/encode_coordinator.py:336` (`EncodeCoordinator.check_resume`)
- **정상 흐름**: 시작 시 또는 폴더 전환 시 가장 최근 열린 배치가 있으면 재개 확인 대화상자를 띄워 이어서 인코딩, 배치 닫기(남은 `.part` 휴지통 정리), 또는 나중에 결정을 선택하게 한다.
- **예외 흐름**: 휴지통이 없는 드라이브에서는 영구 삭제 확인을 거치거나 `.part`를 보존한다.
- **관련 정책**: `docs/policy/encoding.md` (중단과 재개)
- **검증 방법**: `자동 테스트`(재개 판단/대화상자) + `실화면 자동`(재개 대화상자 줄바꿈/버튼/Esc 처리) + `실제 FFmpeg E2E`(3단계 중단/재개 검증) + `사람`(USB/네트워크 드라이브 휴지통 분기)
- **현재 상태**: 단위 테스트 존재 확인, 실제 FFmpeg 중단/재개 자동 E2E는 미구축.

---

## F. 환경 설정, 단축키, 데이터 정리, 기록과 도움말

### UC-21. 환경 설정 검색, 테마 전환, 항상 위와 전체 초기화
- **진입점**: `src/gui/controllers/dialog_coordinator.py:131` (`DialogCoordinator.open_settings`, `Ctrl+,`), `src/gui/settings/settings_dialog.py:87` (`SettingsDialog`), `src/gui/menus/menu_view.py:87` (`build_view_menu`)
- **정상 흐름**: 5범주 71개 설정을 검색/편집하면 즉시 `data/config.json`에 저장하고 표/창에 반영한다. 다크/라이트/시스템 테마 전환, 항상 위 고정, 폭 620px 미만 52px 아이콘 레일 자동 축소, 전체 초기화(`Ctrl+Z` 복원 가능)를 지원한다.
- **예외 흐름**: 작업 중 전체 초기화와 판별 기준 편집 차단. 현재 `data/config.json` 파싱 실패 시 `.corrupt-<나노초>` 보존 없이 폴백되어 후속 자동 저장이 원본을 덮어쓸 수 있다(1단계 수정 대상).
- **관련 정책**: `docs/policy/app-data-and-ux.md` (설정 저장, 키 승계와 설정 대화상자)
- **검증 방법**: `자동 테스트`(직렬화/검색/초기화/손상 보존) + `실화면 자동`(다크/라이트 전환, 620px 레일 축소, 13pt 글꼴 잘림, 항상 위 소유자 전환, Esc 닫기) + `사람`(Windows 시스템 테마 연동, 파일 대화상자/제목 표시줄)
- **현재 상태**: `config.json` 손상 미보존 확인(`src/core/settings/app_state.py:92-104`), 실화면 레일/13pt 가독성 미확인.

### UC-22. 단축키 조회, 변경, 충돌 확인과 안내 팝오버
- **진입점**: `src/gui/settings/settings_dialog.py:87` (`SettingsDialog`, `Ctrl+K`), `src/gui/controllers/shortcuts_controller.py:196` (`apply_shortcuts`), `src/gui/preview/shortcut_guide_popover.py:186` (`ShortcutGuideButton`)
- **정상 흐름**: 명령별 단축키를 캡처해 변경/해제/초기화하면 메뉴, 툴팁, 도움말, 미리 보기/비교 창과 단축키 안내 팝오버에 즉시 반영한다.
- **예외 흐름**: 수식키 단독 무시, 중복 시 확인 후 기존 명령 해제, 창 전용 그룹(`preview`, `compare`)은 전역에 바인딩하지 않는다.
- **관련 정책**: `docs/policy/app-data-and-ux.md` (단축키 캡처), `docs/user_guide.md` (9절 단축키 목록)
- **검증 방법**: `자동 테스트`(정규화/충돌/바인딩) + `실화면 자동`(단축키 안내 팝오버 2열 키캡 잘림/모니터 경계/키보드 열기와 Esc 닫기) + `사람`(다중 모니터 팝오버 위치)
- **현재 상태**: 단위 테스트 존재 확인, 실화면 팝오버 대비/키보드 열기는 미확인.

### UC-23. 통합 데이터 정리와 초기화
- **진입점**: `src/gui/controllers/data_cleanup_controller.py:320` (`DataCleanupController.open_dialog`), `src/gui/dialogs/data_cleanup_dialog.py:238` (`DataCleanupDialog`)
- **정상 흐름**: 4범주(인코딩, 분석, 화면 배치, 설정)와 6종 프리셋, 범위(`현재 작업 폴더`/`전체 저장 데이터`)를 선택해 비동기 미리 보기로 건수/용량을 확인한 뒤 정리한다. 원본 영상과 인코딩 결과는 건드리지 않는다.
- **예외 흐름**: 일반/화질 분석 또는 인코딩 중에는 열기와 실행 직전 2중 차단. 실행 중 창 닫기 불가, 부분 실패 시 사유 집계, 미확인 드라이브 `.part`는 영구 삭제 위험으로 보존.
- **관련 정책**: `docs/policy/app-data-and-ux.md` (통합 데이터 정리와 보호 범위)
- **검증 방법**: `자동 테스트`(정리 서비스/미리 보기/실행 스레드) + `실화면 자동`(범주/프리셋 전환, 경고 배지 가독성, 좁은 폭 잘림) + `사람`(휴지통 없는 드라이브 `.part` 보존)
- **현재 상태**: 단위 테스트 존재 확인, 실화면 경고/줄바꿈 가독성 미확인.

### UC-24. 작업 기록(로그, FFmpeg 명령 기록, CSV 내보내기)과 사용 가이드
- **진입점**: `src/gui/controllers/dialog_coordinator.py:300` (`show_log_dialog`, `Ctrl+L`), `src/gui/dialogs/export_panel.py:54` (`ExportPanel`, `Ctrl+E`), `src/gui/controllers/dialog_coordinator.py:444` (`show_help_dialog`, `F1`)
- **정상 흐름**: 작업 기록 창에서 실행 로그, 최근 2000건 FFmpeg 명령 기록(단계 필터/검색/더블클릭 복사), CSV 미리 보기/UTF-8 BOM 저장을 사용한다. 사용 가이드 4탭(프로그램 안내, 판정 원리, 고급 활용, 용어 사전)은 설정/단축키 변경을 즉시 반영하고 앵커 이동을 지원한다.
- **예외 흐름**: 분석/저장 중이거나 0행이면 CSV 내보내기 차단. 도움말 외부 링크 차단, 설정/테마 변경 뒤 각 탭 스크롤 위치 유지.
- **관련 정책**: `docs/policy/app-data-and-ux.md` (작업 기록 창 3탭, 비모달 창/도움말)
- **검증 방법**: `자동 테스트`(로그/명령 기록/CSV 수식 이스케이프/도움말 폐기어) + `실화면 자동`(도움말 4탭 수식/표 줄바꿈/앵커 위치, 다크-라이트 대비, 작업 기록 탭 전환) + `사람`(엑셀에서 내보낸 CSV 한글 및 `-`/`=` 파일명 열기)
- **현재 상태**: 단위 테스트 존재 확인, 실화면 도움말 4탭 줄바꿈/앵커와 엑셀 CSV 열기는 미확인.

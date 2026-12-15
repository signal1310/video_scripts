# 표 보완 조사

2026-12-15, `src/gui/table/` 48개를 1행부터 끝 행까지 직접 열람해 정리했다. `docs/policy/*.md`는 수정하지 않고 반영할 정책과 경계, 닫힌 계획 흔적, 결함 후보, 미확인 수치를 기록했다.

## 1. 정책 문서별 반영 대상

### 1.1 `docs/policy/evaluation.md` 반영 대상

- **재분석 필요 행의 파생 열 블러와 호버 해제**:
  - `is_reanalysis_blurred(ev)`에 해당하는 행(이전 형식, 키프레임 미측정)은 5개 파생 열(`COL_ZONE`, `COL_SAVED_SIZE`, `COL_SAVED_PER_MIN`, `COL_EST_ENCODE_TIME`, `COL_QUALITY_VALUE`)을 비호버 상태에서 축소 배율 0.32, 불투명도 0.75로 블러 처리한다(`src/gui/table/reanalysis_blur_delegate.py` 26~41, 44~72, 167~245행).
  - `RowHoverTracker`가 마우스 이동, 휠, 이탈, 스크롤, 모델 재설정/레이아웃 변경 시 현재 호버 행을 추적해 해당 행의 블러를 즉시 해제한다(`src/gui/table/reanalysis_blur_delegate.py` 75~138행).
  - 파생 열 툴팁은 이전 형식(`LEGACY_FORMAT`)과 빠른 분석 키프레임 미측정의 블러 사유를 구분해 마지막 줄에 덧붙인다(`src/gui/table/table_cell_tooltips.py` 18~23, 37~46, 100~160행).
- **원본 보존 행 참고값 표시와 부호 강조 규칙**:
  - 예상 용량, 예상 절약, 분당 절약, 예상 시간은 원본 보존 행에서도 인코딩을 가정한 참고값을 회색 일반체로 표시하고 툴팁에 참고값 안내를 붙인다. 인코딩 대상 행의 절약/분당 절약은 절댓값이 `SAVED_COLOR_THRESHOLD_MB`를 넘을 때만 긍정/부정 색과 굵은 글꼴을 쓴다(`src/gui/table/table_column_styles.py` 21~75행, `src/gui/table/table_cell_tooltips.py` 15, 32~34, 119~136행, `src/gui/table/table_tooltips.py` 182~198행).
- **출력 해상도 열 표시, 정렬, 필터, 재평가 전 임시 표시**:
  - 축소 시 최종 픽셀(`target_width x target_height`), 여백만 잘라내면 활성 화면 픽셀, 둘 다 아니면 `전체`를 표시한다. 필터는 연속 배율 축소를 `연속 배율`로 묶고 비축소는 `전체`로 묶으며, 정렬은 크기 묶음(화소 수) 뒤에 `전체` 묶음(원본 면적)을 둔다(`src/gui/table/table_column_formats.py` 39~48, 155~195행).
  - `set_pending_output_tiers`는 재평가 결과 도착 전에 출력 해상도 열 표시만 먼저 바꾸고 다음 `set_data_source`에서 비운다(`src/gui/table/table_model.py` 281, 425~433행, `src/gui/table/table_display_values.py` 63~65행).
  - 출력 해상도 셀 툴팁은 최대 비트레이트 근접 경고, 여백 잘라내기 전후 크기, 축소/직접 유지/인코딩 제외/근사 동일 크기/화질 보호/절약 미달 사유를 안내한다(`src/gui/table/table_tooltips.py` 86~142행).

### 1.2 `docs/policy/analysis.md` 반영 대상

- **화질 분석 3열 표시, 우선순위, 정렬, 필터 규칙**:
  - 활성 화면 열은 VR 보호가 사용자 지정 활성 화면보다 우선하며(`manual_applies`), 잘라내기 설정이 켜져 있고 영상별 제외(`is_crop_excluded`)가 적용된 검은 띠 영상은 `전체 화면 유지` 알약으로 표시한다. 자동 배치가 건너뛴 HDR 행은 측정 결과가 없을 때 `HDR` 알약을 보이고, 우클릭 분석 결과가 있으면 그 결과를 우선 표시한다(`src/gui/table/frame_analysis_cells.py` 85~94행, `src/gui/table/frame_analysis_columns.py` 206~223, 626~678행, `src/gui/table/delegates.py` 513~540행).
  - 잘라내기 설정이 꺼져 있으면 검은 띠가 감지된 자동 감지 활성 화면 셀은 취소선과 비활성 색으로 표시하되 사용자 지정 활성 화면과 `전체` 행은 취소선을 긋지 않는다(`src/gui/table/frame_analysis_columns.py` 785~818행).
  - 활성 화면 정렬 묶음은 `여백 확인 필요 -> 감지 실패 -> 크기(표시 면적) -> 전체 화면 유지 -> VR 보호 -> HDR -> 전체 -> 빈칸` 순서이며, 빈칸은 내림차순에서도 마지막에 남긴다(`src/gui/table/frame_analysis_columns.py` 54~61, 281~305행, `src/gui/table/table_row_store.py` 25~43, 141~152행).
  - 활성 화면 열 필터는 여백 확인 필요 행에 크기 문구와 `여백 확인 필요` 값을 함께 부여해 어느 쪽으로 골라도 일치시키며, 구간별 여백 차이 행은 셀 값 목록과 분리된 특수 항목(`구간별 여백 차이 존재`)으로 팝오버 맨 뒤에 붙여 집계한다(`src/gui/table/frame_analysis_columns.py` 687~720행, `src/gui/table/column_filter_popover.py` 70~71, 100~102행).
  - 축소 후보 열은 자동 배치 건너뜀 사유(HDR 제외)가 있으면 옛 측정 결과가 있어도 `건너뜀`을 표시하고 정렬도 미측정과 같은 순위에 두며, 측정 불가/유지/규격 순으로 정렬한다. 툴팁은 규격별 VMAF/SSIM 점수, 유효 구간 수, SSIM 대체 안내를 포함한다(`src/gui/table/frame_analysis_columns.py` 307~418행).
- **여백 확인 필요, 구간별 여백 차이, 칩 필터 확인 행 고정**:
  - 이름 열과 활성 화면 열에서 `여백 확인 필요`가 `구간별 여백 차이`보다 배경색과 접근성 이름 우선순위가 높다. 이름 열은 두 플래그가 겹치면 여백 확인 필요 아이콘만, 활성 화면 열은 두 아이콘을 나란히 그린다(`src/gui/table/frame_analysis_cells.py` 109~178행).
  - 칩 필터(`review_only` / `vary_only`)는 두 칩이 함께 켜지면 OR로 결합한다. 칩 필터가 켜진 동안 확인 처리한 행은 `add_sticky`로 표에 고정하고 흐린 확인 아이콘과 확인 방법 툴팁(`manual`/`reset`/`full`)을 표시하며, 칩을 모두 끄거나 폴더 전환 또는 파일명 목록 변경 시 고정을 해제한다(`src/gui/table/proxy_model.py` 47~133, 218~235, 368~378행, `src/gui/table/frame_analysis_cells.py` 96~107, 138~144, 187~192행).
- **화질 분석 스냅샷과 부분 결과 반영**:
  - `apply_frame_snapshot`은 이전 값과 비교해 실제로 바뀐 항목만 다시 그리고 관련 열의 정렬 캐시만 비운다. `update_frame_analysis_results`는 도착한 파일명 행만 연속 구간으로 묶어 다시 그리며 화질 분석 열로 정렬 중이면 재정렬한다(`src/gui/table/frame_analysis_columns.py` 449~477, 536~577행, `src/gui/table/table_model.py` 439~503행).

### 1.3 `docs/policy/encoding.md` 반영 대상

- **인코딩 상태 열 우선순위, 정렬, 행 강조**:
  - 인코딩 상태 표기는 `배치 저장소 상태 -> 이전 폐기 -> 인코딩 대상 -> 빈칸` 순서로 결정하며, 캐시에 당시 `is_encode` 판정을 함께 기록해 판정 변경 시 자동 갱신한다(`src/gui/table/table_encode_labels.py` 78~96행).
  - 정렬 순위는 `교체 대기 -> 실패 -> 급증 완료 배지 -> 진행 중 -> 일시중지 -> 대기 -> 완료 -> 폐기 -> 건너뜀 -> 대상 -> 이전 폐기 -> 빈칸`이며, 빈칸은 내림차순에서도 마지막에 둔다(`src/gui/table/table_columns.py` 136~154행, `src/gui/table/table_row_store.py` 20~43, 141~152행).
  - 진행 중과 일시중지 행만 행 전체 배경 강조와 파일명 열 왼쪽 4px 띠(`ACCENT_ROLE`)를 표시한다. 화질 분석 플래그 배경이 인코딩 행 배경보다 우선하며, 호버 시 행 강조 배경에 글자색 6%를 섞어 강조를 유지한다(`src/gui/table/table_encode_labels.py` 25~29, 114~118행, `src/gui/table/table_cell_visuals.py` 212~223행, `src/gui/table/cell_background.py` 15~53행, `src/gui/table/delegates.py` 643~656행).
  - 배치 이벤트 반영(`set_encode_book`)은 표기가 바뀐 행만 연속 구간으로 묶어 전 열을 다시 그린다(`src/gui/table/table_encode_labels.py` 126~139행, `src/gui/table/table_model.py` 627~638행).
- **예정 FFmpeg 명령 캐시, 인자 열, 명령 복사**:
  - `PlannedCommandCache`는 영상별 보간 방식 지정(`scale_algorithm_provider`)을 우선 적용해 파일명당 1회만 예정 명령을 계산하고, 데이터/설정/보간 공급자/배치 변경 시 비운다(`src/gui/table/planned_commands.py` 16~51행, `src/gui/table/table_model.py` 217, 291, 619~647행).
  - 권장 처리와 출력 해상도 셀 툴팁 끝에 예정 FFmpeg 인자 한 줄을 덧붙이고, 인자 열 셀 툴팁은 붙여 넣어 실행할 전체 명령줄(또는 불가 사유)을 보여 준다(`src/gui/table/table_cell_tooltips.py` 187~218행, `src/gui/table/table_cell_visuals.py` 246~265행).
  - 행 우클릭 `FFmpeg 명령 복사`는 메뉴를 열 때 파일 존재 확인을 하지 않고 복사 실행 시 계산/캐시 재사용하며, 중복 명령을 제거해 줄바꿈 복사하고 복사할 명령이 없으면 클립보드를 건드리지 않은 채 하단 상태 줄에 건수 또는 없음을 알린다(`src/gui/table/table_context_menu.py` 330~341행, `src/gui/table/table_command_actions.py` 25~76행).
- **임시 배치 보기 경로 범위와 저장/기록 잠금**:
  - `VideoSortFilterProxyModel.set_path_scope`는 검색어, 칩 필터, 열 필터와 별개로 이번 배치 원본 경로만 남긴다(`src/gui/table/proxy_model.py` 45~46, 330~359행).
  - 임시 보기 중에는 `ColumnHistoryRecorder`가 열 되돌리기 기록을 중단하고, `RowGroupingCoordinator`가 행 묶기/접힘 저장을 건드리지 않는다(`src/gui/table/column_history.py` 59~92행, `src/gui/table/table_grouping_coordinator.py` 38~39, 66~69, 92~95행).

### 1.4 `docs/policy/app-data-and-ux.md` 반영 대상

- **행 조작, 재생, 복사, 외부 드래그, 컨텍스트 메뉴**:
  - 행 더블클릭은 클릭한 영상 1개를 바로 재생하며, `Return`/`Enter`(기본 재생 단축키일 때)는 선택 영상을 일괄 재생한다. 10개(`BULK_PLAY_CONFIRM_THRESHOLD`) 이상 일괄 재생은 확인 후 실행하고, 누락 파일은 `file_notice`로 알린다. 빈 영역 좌클릭은 선택을 해제한다(`src/gui/table/video_table_view.py` 111, 132~133, 465~489, 720~736, 750~774행).
  - 외부 파일 드래그는 실존 로컬 파일만 중복 제거해 `CopyAction` 전용으로 수행한다(원본 이동과 매니페스트 불일치 방지를 위해 `MoveAction` 제외). 이미 선택된 행을 좌클릭해 끌지 않고 놓으면 단일 선택으로 전환한다(`src/gui/table/table_drag.py` 14~58, 97~152행).
  - 헤더 우클릭은 열 필터/해제/초기화, 열 표시 토글(파일명 열과 마지막 표시 열은 끌 수 없음), 정렬 초기화, 열 초기화를 제공하며 메뉴 실행 전후를 단일 열 편집(`layout_edit_started`/`finished`)으로 묶는다(`src/gui/table/table_context_menu.py` 183~249행).
  - 행 우클릭은 클릭 행이 현재 선택에 포함되면 전체 선택 행을, 아니면 클릭 행만 대상으로 삼는다(단, 전후 비교와 탐색기 열기는 클릭 행 1개). 재생, 전후 비교, 선택 화질 분석/여백 감지, 탐색기 열기, 파일명/전체 경로/FFmpeg 명령 복사, 예외 규칙 제거, 인코딩 지정/제외, 출력 해상도 지정, 크기 조절 방식 지정, 직접 지정 모두 해제(`ClearAllHook`), VR 보호, 여백 잘라내기 제외를 제공한다. 백그라운드 작업 중에는 인코딩 지정/제외, 출력 해상도, 크기 조절 방식, 모두 해제를 비활성화하고 사유 툴팁을 표시한다(`src/gui/table/video_table_view.py` 776~786행, `src/gui/table/table_context_menu.py` 264~433행, `src/gui/table/table_clear_all_hook.py` 9~55행).
- **열 프리셋, 열 상태 저장/복원, 열 되돌리기, 열 폭과 좁게 보기**:
  - 5종 열 프리셋(기본, 화질, 사양, 인코딩, 전체)은 각각 28개 열의 전체 순서와 표시 열 집합을 가진다. 프리셋별 사용자 배치는 열 폭을 빼고(`NO_STORED_WIDTH=0`) 순서와 표시만 저장해 공용 열 폭을 유지하며, 프리셋 기본 배치와 같으면 사용자 배치 키를 삭제한다(`src/gui/table/column_presets.py` 31~193행, `src/gui/table/column_layout_state.py` 11~13, 74~93, 157~210행).
  - 열 상태는 `ColumnId` 키 기반 JSON v2로 저장해 열 추가/삭제 후에도 알 수 없는 키를 무시하고 나머지를 복원한다. 숨긴 열은 Qt가 폭을 0으로 보고하므로 숨기기 전 폭을 따로 기억해 저장/재표시 시 복원하며, 복원 시 이름 열은 마지막에 적용하고 자동 채움 플래그를 푼다(`src/gui/table/column_layout_state.py` 15~135, 196~228행, `src/gui/table/table_column_widths.py` 70~134, 252~255행).
  - `ColumnHistoryRecorder`는 헤더 마우스 조작과 열 메뉴 명령을 단일 되돌리기 단위로 기록하며, 전후 비교에서 `표시 -> 순서 -> 너비` 순으로 라벨을 결정한다(`src/gui/table/column_history.py` 23~92행, `src/gui/table/filter_header_view.py` 483~506행).
  - 내용 폭 측정은 0ms 지연 타이머로 수행하며 표본 400행과 고정 값 열/배지/아이콘/알약 폭을 반영한다. 파일명 열은 전체 행 기준으로 104~360px과 뷰포트 남는 폭 중 큰 값으로 자동 채움한다. 사용자가 조절하거나 복원한 열은 자동 축소하지 않으며, 1회 열 너비 맞춤(`auto_fit_visible_columns`)은 열 제목 폭을 세지 않고 값 폭과 최소 폭으로 맞춘다. 좁게 보기는 `compact` QSS 속성과 세로 헤더 행 높이(32px/26px)를 전환한다(`src/gui/table/column_sizing.py` 32~45, 219~268, 365~428행, `src/gui/table/table_column_widths.py` 78~241행).
- **열 필터, 검색어 강조, 다중 정렬, 행 묶기**:
  - `FilterHeaderView`는 열 폭 38px 이상에서 호버 시에만 우하단 반투명 필터 버튼을 그리고(리사이즈 그립 6px 우선), 비호버 활성 필터 열은 우상단 점과 하단 2px 막대로 알린다. `VideoTableView`는 필터 팝오버를 최대 1개만 유지한다(`src/gui/table/filter_header_view.py` 35~42, 151~225, 372~448행, `src/gui/table/video_table_view.py` 362~400행).
  - `ColumnFilterPopover`는 ENUM/CATEGORY 체크리스트, NUMBER 최소/최대/미측정 4모드(기본/포함/측정된 항목만/미측정만)/도메인 구간 버킷, TEXT 4모드(포함/제외/시작 문자/끝 문자)를 제공하며, 250ms 디바운스 입력을 닫기/숨김 시 즉시 확정한다(`src/gui/table/column_filter_popover.py` 96~128, 255~397, 438~482행, `src/gui/table/column_filters.py` 20~184행).
  - `column_filter_values`와 `table_state_sync`는 저장 필터 복원 및 설정 변경 시 예전 표기(`-` -> `전체`)를 옮기고 닫힌 값 집합이나 현재 설정 버킷 키에서 사라진 선택 값을 버려 표가 비는 것을 막는다(함께 저장된 수치 범위나 미측정 조건은 유지)(`src/gui/table/column_filter_values.py` 62~161행, `src/gui/table/table_state_sync.py` 44~72행, `src/gui/table/proxy_model.py` 236~246행).
  - 검색어는 `filename`, `codec`, `action_label`, `reason_label`, `option_label`, `planned_cq`의 소문자 결합 문자열에 대소문자 무시 부분 일치하며, 표 셀 텍스트에서 일치 구간을 팔레트 강조 색으로 표시한다(`src/gui/table/table_row_store.py` 200~206행, `src/gui/table/table_search_highlight.py` 50~158, 264~286행).
  - 다중 정렬은 최근 클릭 열이 주 정렬이 되는 엑셀식 안정 정렬 스택이며, `TableRowStore`가 적재 순서 기반 순위 정수로 계산한다. 같은 폴더/같은 파일명 목록의 재평가는 제자리 갱신 또는 `layoutChanged`(영구 인덱스 이전)로 처리해 선택과 포커스를 유지한다(`src/gui/table/proxy_model.py` 181~199행, `src/gui/table/table_model.py` 228~268, 326~353행, `src/gui/table/table_row_store.py` 93~173행).
  - 행 묶기(`VideoGroupProxyModel`)는 필터 프록시 위에 폴더 또는 범주형/열거형 열(숨김 열 포함) 기준 그룹 머리글 행을 삽입한다. 머리글 행은 선택 불가이며 키보드 이동과 `move_current_row`에서 건너뛰고 클릭 시 접힘을 토글한다. 접힌 그룹 이름은 묶기 키별로 `MAX_COLLAPSED_GROUP_LABELS` 상한까지 저장하고 아직 도착하지 않은 그룹은 예약(`_pending_collapsed`)으로 유지하며, 폴더 전환 시 접힘을 초기화한다(`src/gui/table/table_grouping.py` 99~215, 487~528, 620~761행, `src/gui/table/group_row_state.py` 79~206, 290~304행, `src/gui/table/table_grouping_coordinator.py` 59~165행, `src/gui/table/table_relayout.py` 19~143행).
- **선택, 맨 위 행, 가로 스크롤, 포커스 복원**:
  - `SelectionHistory`는 이전 선택이 2개 이상이고 현재 선택에 포함되지 않게 바뀔 때만 최대 20단계(`MAX_SELECTION_HISTORY`) 되돌리기/다시 실행 스택에 기록하며, 내부 동기화 보호(`set_selection_sync_guard`) 중에는 기록과 미리 보기 포커스 알림을 막는다(`src/gui/table/table_selection_keeper.py` 17~126행, `src/gui/table/video_table_view.py` 112, 427~442, 599~656행).
  - `SelectionKeeper`는 모델 초기화 전후로 파일명 기준 선택/포커스를 이어 주고(폴더 전환 시 `drop`), `PendingSelectionRestore`는 시작/폴더 전환 시 예약된 선택 파일명을 행이 채워질 때 1회 복원한다(`src/gui/table/table_selection_keeper.py` 128~268행).
  - `TableTopRestoreController`는 저장한 맨 위 영상 행을 재구성마다 세로 스크롤만 옮겨 재고정(가로 스크롤 유지)하고, 사용자 스크롤, 탐색 키 입력, 적용 후 표 비움, 마지막 재구성 뒤 5000ms(`ANCHOR_SETTLE_MS`) 경과 시 기준을 해제한다(`src/gui/table/table_top_restore.py` 17~148행).
  - `TableViewportRestoreController`는 저장한 포커스 행 파일명(선택 미변경, 미발견 시 5000ms 정착 대기)을 먼저 적용한 뒤 가로 스크롤 위치(스크롤 범위 생성까지 최대 1500ms 대기)를 복원하며, 사용자 조작 시 남은 예약을 버린다(`src/gui/table/table_viewport_restore.py` 15~172행).

## 2. 닫힌 계획 흔적

| 파일 | 줄 | 흔적 |
|---|---|---|
| `src/gui/table/table_encode_labels.py` | 81 | 독스트링에 설계안 선택지 표기 `급증 상한을 넘고 배치된 완료 항목은 주의 배지 글자로 바꿔 씀(안 A)`가 남아 있음 |

그 외 47개 파일에서는 `결정 N`, `12.N절`, `done/`, `6a`, `5b` 등 닫힌 계획 흔적이 확인되지 않았다.

## 3. 후속 결함 후보 (`TODO.md`용)

| 파일 | 줄 | 현상과 확인 근거 |
|---|---|---|
| `src/gui/table/column_filter_values.py` | 48~57 | `_ACTIVE_FRAME_VALUE_SET`에 `ACTIVE_FRAME_HDR_TEXT`(`"HDR"`, `frame_analysis_columns.py` 34, 213~214행)가 빠져 있어, 활성 화면 열 필터에서 `"HDR"`을 선택해 저장/복원하거나 설정을 바꿀 때 `prune_stale_values`가 유효한 값인 `"HDR"`을 낡은 값으로 제거함 |
| `src/gui/table/video_table_view.py`, `src/gui/table/column_sizing.py` | 85, 43 | 표 초기 생성 시 세로 헤더 기본 행 높이는 `_DEFAULT_ROW_HEIGHT = 34`px(`video_table_view.py` 85, 182행)이지만, 좁게 보기 해제 시 `apply_compact_mode`가 `NORMAL_ROW_HEIGHT_PX = 32`px(`column_sizing.py` 43, 267행)를 적용해 초기 행 높이와 일반 모드 행 높이가 2px 다름 |
| `src/gui/table/column_sizing.py`, `src/gui/table/table_column_formats.py` | 149, 239~241 | `column_sizing.py` 149행의 `BADGE_ICON_LABELS`에 `DONE_SURGE_BADGE`가 포함되어 아이콘 폭을 확보하지만, 실제 `encode_state_icon_name`은 `STATUS_DONE`일 때만 `"check"` 아이콘을 반환함 |
| `src/gui/table/frame_analysis_columns.py` | 207 | `active_frame_text` 독스트링이 여백 없음 표기를 예전 `-(여백 없음)`으로 적고 있으나 실제 반환 상수 `ACTIVE_FRAME_FULL_TEXT`는 `LABEL_FULL_FRAME_CELL`(`전체`)임 |
| `src/gui/table/planned_commands.py` | 24 | `clear` 독스트링에 오타 `"모든 행의 계획을 버럼"`(`버림`)이 있음 |

## 4. 선정 이유 미확인 수치와 정책 후보 (`reason-review.md`용)

| 영역 | 현행 값과 정책 | 근거 |
|---|---|---|
| 행 강조 호버 혼합 비율 | 행 강조 배경 위 호버 시 글자색 혼합 비율 0.06(`HOVER_TINT_TEXT_SHARE`) | `src/gui/table/cell_background.py` 15행 |
| 열 폭 측정 표본과 상한 | 표본 행 상한 400행(`CONTENT_SAMPLE_ROWS`), 파일명 열 기본/최대 폭 104~360px, 행 높이 34px(초기)/32px(일반)/26px(좁게), 폭 캐시 상한 50,000문자/8글꼴 | `src/gui/table/column_sizing.py` 37~44, 274, 299행, `src/gui/table/video_table_view.py` 85행 |
| 대량 재생 확인과 선택 이력 상한 | 일괄 재생 확인 임계값 10개(`BULK_PLAY_CONFIRM_THRESHOLD`), 다중 선택 복원 스택 상한 20단계(`MAX_SELECTION_HISTORY`), 최소 열 폭 36px, 가로 스크롤 단위 20px | `src/gui/table/video_table_view.py` 86~87, 111~112행 |
| 재분석 파생 열 블러 강도 | 축소 배율 0.32(`BLUR_SCALE_FACTOR`), 불투명도 0.75(`BLUR_OPACITY`) | `src/gui/table/reanalysis_blur_delegate.py` 26~27행 |
| 복원 정착 대기 시간 | 맨 위 행 복원 정착 5000ms(`ANCHOR_SETTLE_MS`), 가로 스크롤 대기 1500ms(`VIEWPORT_RESTORE_DEADLINE_MS`), 포커스 행 정착 5000ms(`FOCUS_RESTORE_SETTLE_MS`) | `src/gui/table/table_top_restore.py` 19행, `src/gui/table/table_viewport_restore.py` 17, 20행 |
| 헤더 필터 버튼과 폰트 축소 경계 | 헤더 최소 축소 폰트 7.5pt(0.5pt 단위), 필터 버튼 표시 최소 열 폭 38px, 좁은 열 경계 56px, 리사이즈 그립 여백 6px | `src/gui/table/filter_header_view.py` 31~37행 |
| 필터 팝오버 크기 제한 | 팝오버 폭 280~440px, 체크리스트 최대 높이 230px(범주)/196px(수치 구간) | `src/gui/table/column_filter_popover.py` 31~34행 |
| 수치 열 도메인 버킷 경계 | FPS/재생 시간/용량/분당 절약/비트레이트/BR 비율/키프레임 주의 상한(`<=4.5초` 시 5.0초, 초과 시 2배) 구간 경계 | `src/gui/table/numeric_buckets.py` 19~60, 293~306행 |

# 대화상자와 인코딩 UI 보완 조사

2026-12-15, `src/gui/dialogs/` 11개와 `src/gui/encode/` 21개(총 32개)를 1행부터 끝 행까지 직접 열람해 정리했다. `docs/policy/*.md`는 수정하지 않고 반영할 정책과 경계, 닫힌 계획 흔적, 결함 후보, 미확인 수치를 기록했다.

## 1. 정책 문서별 반영 대상

### 1.1 `docs/policy/evaluation.md` 반영 대상

- **예외 규칙 분류, 정규화, 검증, 매칭 미리보기**:
  - `is_condition_expression`은 `lambda `, `lambda:`, 단어 경계 뒤 `v.`/`v[` 형태를 조건식(`expr`, `"조건식"`)으로, 나머지를 단어(`word`, `"단어"`)로 분류한다. `normalize_tokens`는 앞뒤 공백과 빈 값을 버리고 대소문자 무시로 중복을 제거하며 활성 규칙을 우선한다(`src/gui/dialogs/exception_rules_support.py` 20~24, 32~39, 65~79행).
  - `RuleListState`는 중복 검사(대소문자 무시, 인라인 편집 시 자기 줄 제외) 후 `validate_exception_token`으로 구문을 검증하며, 실제 변경이 있을 때만 직전 스냅샷을 `RuleHistory`(상한 40건)에 기록한다. 외부 동기화(`apply_external`)는 기록을 남기지 않고 세션 되돌리기 기록을 유지한다(`src/gui/dialogs/exception_rules_support.py` 19, 82~125, 182~351행).
  - `MatchCounter`는 컴파일된 판정 함수를 캐시해 현재 불러온 영상 목록에 대한 규칙별 매칭 수와 켜진 규칙의 합집합 매칭 수를 계산한다(`src/gui/dialogs/exception_rules_support.py` 127~164행).
- **예외 규칙 도우미 칩과 문맥 자동완성**:
  - 4탭 도우미 칩(예시 10종, 속성, 메서드, 함수)과 자동완성 드롭다운은 허용 이름 목록을 `get_exception_syntax_reference()`에서 그대로 읽는다(`src/gui/dialogs/exception_rule_helpers.py` 100~143, 233~245행, `src/gui/dialogs/exception_rule_completer.py` 98~117행).
  - 순수 삽입 함수(`insert_attribute`, `insert_method`, `insert_builtin`)는 이름이나 문자열 토큰(닫히지 않은 따옴표 포함)을 가르는 위치의 삽입을 보류하며, 메서드는 문자열 속성(`filename`, `codec`)과 문자열 메서드 체인 뒤에서만 허용하고, 인자 메서드(`startswith`, `endswith`)는 빈 따옴표를 넣어 커서를 따옴표 안(-2)으로 옮긴다(`src/gui/dialogs/exception_rule_helpers.py` 44~47, 146~231행).
  - 자동완성 드롭다운은 `v.` 뒤 속성, 문자열 속성이나 메서드 호출 뒤 `.`에서 메서드를 제안하며, 열린 동안 `Up`/`Down` 순환 이동, `Tab`/`Enter` 제안 확정(규칙 추가 아님), `Esc` 닫기를 가로챈다(`src/gui/dialogs/exception_rule_completer.py` 39~42, 81~125, 398~417행).
- **실시간 팝오버 적용, 인라인 편집, 되돌리기 보호**:
  - 입력, 토글, 인라인 편집, 삭제, 일괄 켜기/끄기, 모두 삭제, 되돌리기마다 `rules_applied`를 즉시 발신한다. 모두 삭제는 확인 대화상자 후 단일 스냅샷 변경으로 지워 `Ctrl+Z` 한 번으로 복원할 수 있으며, 확인 대화상자로 닫힌 팝오버를 기존 앵커나 전역 위치에 다시 띄운다(`src/gui/dialogs/exception_rules_dialog.py` 565~583, 685~726행).
  - 인라인 편집은 한 번에 한 줄만 열며 다른 줄을 누르면 열린 편집을 확정(중복/구문 오류/빈 값은 원복)한 뒤 새 편집을 연다. `Esc`는 자동완성 닫기 -> 인라인 편집 취소 -> 팝오버 닫기 순으로 처리하고, `Ctrl+Z`/`Ctrl+Y`/`Ctrl+Shift+Z`는 입력 칸에 글자가 있거나 인라인 편집 중이면 위젯 기본 텍스트 되돌리기를 우선한다(`src/gui/dialogs/exception_rules_dialog.py` 757~875행, `src/gui/dialogs/exception_rule_row.py` 268~343행).

### 1.2 `docs/policy/encoding.md` 반영 대상

- **시작 전 브리핑, 대기열 제외, 재확인 보호**:
  - 시작 전 대기열(`PendingQueueList`)에서 체크를 해제한 영상은 이번 배치에서 제외하며, 체크 변경마다 요약 탭의 대상 수(`포함/전체`), 예상 용량, 원본 교체 경고 대상 수, 영상 변환 트리를 즉시 재계산하고 포함 대상이 0개면 시작을 차단한다(`src/gui/encode/encode_pending_list.py` 120~175행, `src/gui/encode/encode_progress_window.py` 119, 416~454행).
  - 원본 교체(`REPLACE_CONFIRM_TEMPLATE`)와 별도 출력 덮어쓰기(`OVERWRITE_CONFIRM_TEMPLATE`)는 시작 직전 기본 선택이 취소인 재확인 창을 거친다(`src/gui/encode/encode_progress_window.py` 107~114, 140~149, 560~566행).
  - 요약 탭은 시작 전에 브리핑 카드(예상 순 절약 타일, 대상/인코더 줄, 변환 우선이 있을 때만 목적 칩과 급증 상한 표시), 원본 교체 경고 상자(`RESULT_POLICY_REPLACE`일 때만), 인코딩 태그 안내(visible/hidden/off 3방식), 영상 변환 트리(0개 항목 숨김, 영상 변환 상위 2개 기본 펼침, 분류 배지 3종, 정보 없음 마지막)를 보여 준다. 재개 배치(`set_resumed`)는 시작 전 브리핑/경고/태그/트리를 생략한다(`src/gui/encode/encode_summary_view.py` 60~80, 287~331, 465~480행, `src/gui/encode/encode_summary_brief.py` 255~386행, `src/gui/encode/encode_impact_tree.py` 61~91, 291~316행).
  - 배치 완료 시 요약 탭으로 자동 전환해 성적 카드와 주의 상자를 상단에 배치하고 시작 전 브리핑 카드를 한 줄 요약으로 접으며, 원본 교체 경고와 태그 문장을 숨긴다(태그 안내는 트리 제목 툴팁에 유지). 완료 뒤 결과 재시도로 갱신되어도 사용자가 펼친 카드는 다시 접지 않는다(`src/gui/encode/encode_progress_window.py` 660~666행, `src/gui/encode/encode_summary_view.py` 171~205, 358~403, 466~475행).
- **진행 중 제어, 집계 상태, 중지/종료 확인, 완료 후 카운트다운**:
  - 진행 창은 비모달이며 창 닫기(`closeEvent`)는 숨김으로 처리해 배치를 계속 실행한다. 첫 버튼은 대기/완료 시 시작, 진행 중 전체 일시중지, 일시중지 중 전체 재개이며, 전체 일시중지 중에는 카드별 개별 일시중지/재개 버튼을 비활성화한다(`src/gui/encode/encode_progress_window.py` 313~317, 515~553, 647~658행).
  - 개별 중지(`ITEM_STOP_CONFIRM_TEXT`)와 전체 즉시 중지(`ALL_STOP_CONFIRM_TEXT`)는 기본 선택이 취소인 확인 창(`ask_stop`)을 거친다. 현재 영상 후 중지는 일시중지된 영상이 있으면 전체 재개 후 대기한다. 앱 종료 확인(`ask_close`)은 일시중지 여부에 따라 본문을 달리하며 기본 버튼과 `Esc`는 계속(`CloseChoice.KEEP`)이다. 종료 예약 배너(`CloseBanner`)는 즉시 중지 전환과 예약 취소를 제공한다(`src/gui/encode/encode_progress_window.py` 105~106, 677~694행, `src/gui/encode/encode_confirm_dialogs.py` 11~50행, `src/gui/encode/encode_progress_banner.py` 13~50행).
  - `EncodeProgressState`는 `DONE`과 `REPLACE_PENDING`만 계획 길이 전체를 처리량으로 집계하고 폐기/실패는 실제 도달 위치만 반영하며, 재시작으로 위치가 줄어도 단조 위치와 진행률을 유지한다. 경과 시간은 배치 종료 시 고정하고, 작업 속도/남은 시간은 일시중지를 뺀 활성 시계(`PausableClock`)와 첫 진행 이벤트 이후 인코딩 경과를 쓴다. 개별 중지로 대기로 돌아간 항목은 이번 실행 범위에서 제외하고, `PHASE_MAIN`에서 바뀐 `maxrate_kbps`를 그래프 기준선에 반영한다(`src/gui/encode/encode_progress_state.py` 38, 223~368행).
  - 진행 창은 1000ms(`REFRESH_INTERVAL_MS`)마다 화면을 갱신하고 남은 시간 추정을 5초 간격 추적 로그로 기록한다(`src/gui/encode/encode_progress_window.py` 100, 224~226, 735~758행).
  - 진행 카드는 본 인코딩 전 준비 단계(`PHASE_PRECISE_TUNE`, `PHASE_SAMPLE_PREDICT`, `PHASE_SAMPLING`, `PHASE_RETRY`)의 진행 막대를 주황색으로 구분하고, 정밀 결정이 원본 해상도를 유지(`DECISION_KEEP_ORIGINAL`)하면 출력 해상도 칸에 `"원본 해상도 유지 (정밀 결정)"`을 표시하며, 장시간 일시중지 안내에 `"현재 영상 후 중지로 전환"` 링크를 둔다(`src/gui/encode/encode_progress_card.py` 69~74, 128~133, 146~147, 294~302, 543~607행).
  - 완료 후 동작 카운트다운(`CountdownPrompt`)은 비모달 1초 타이머로 절전/시스템 종료/앱 종료를 안내하고, 절전 시 최대 절전 폴백 가능하면 안내 문구를 덧붙인다. 취소 버튼, `Esc`, 창 닫기는 모두 취소로 처리하며 종료 뒤 중복 신호를 막는다(`src/gui/encode/encode_countdown_dialog.py` 18~97행).
- **이어서 인코딩, 임시 파일 정리, 결과 목록/폐기 상세/교체 대기 보호**:
  - 이어서 인코딩 확인(`ResumeDialog`)은 `RESUME`/`LATER`/`DISCARD`/`CLEANUP` 4선택을 제공하며 기본 버튼은 이어서 인코딩, 닫기와 `Esc`는 `LATER`(배치 유지)다. 기록에 없는 임시 파일은 자동 삭제하지 않고 목록, 위치 열기, 정리 창 이동(`CLEANUP`)만 제공한다(`src/gui/encode/encode_resume_dialogs.py` 42~46, 66~174행).
  - 교체 포기(`ask_forfeit`), 결과 폐기(`ask_discard_replace`), 급증 결과 그대로 교체(`ask_replace_designated`)와 임시 파일 정리 창의 휴지통 이동(`ask_trash`), 영구 삭제(`ask_permanent`), 단일 `.part` 휴지통 이동(`ask_part_trash`)은 모두 기본 포커스와 `Esc`가 취소인 확인 창을 거친다(`src/gui/encode/encode_resume_dialogs.py` 177~218행, `src/gui/encode/encode_cleanup_window.py` 85~113행).
  - 임시 파일 정리 창(`CleanupWindow`)은 `RECORDED`, `OWN_RESULT`, `UNKNOWN`, `BLOCKED` 4그룹으로 나누어 선택 가능 그룹 중 `RECORDED`와 `OWN_RESULT`만 기본 체크하고, `BLOCKED`(교체 대기 결과, 이어서 인코딩 대상, 최근 10분 이내 변경)는 체크를 차단하고 사유를 툴팁으로 표시한다(`src/gui/encode/encode_cleanup_window.py` 46~68, 182~232행).
  - 결과 목록(`ResultList`)의 상태 필터 칩 순서는 교체 대기 -> 실패 -> 결과 폐기 -> 완료 -> 건너뜀으로 고정한다. 행별 조작 버튼은 전후 비교(원본 없으면 비활성 + 사유 툴팁), 교체 대기(재시도, 급증 보류 시 그대로 교체, 교체 포기, 결과 폐기), 임시 파일 잔존(위치 열기), 같은 자리 `.part` 실패(휴지통 이동)를 제공하며, 결과 폐기 행은 3단계 칩과 상세 격자 펼침 패널(`DiscardDetailPanel`)을 갱신 중에도 유지한다(`src/gui/encode/encode_progress_panels.py` 62~92, 460~682행, `src/gui/encode/encode_discard_panel.py` 26~106행).
  - 요약 트리, 시작 전 대기열, 진행 카드, 결과 목록의 영상 행은 더블클릭 재생, 스페이스바 미리 보기, 전후 비교 단축키를 지원한다. 진행 창 결과 행은 임시 파일이 남았으면 탐색기 위치 열기를 우선하고, 완료 항목은 결과 파일이 있으면 결과 파일을 우선 연다(`src/gui/encode/encode_impact_tree.py` 147~178, 318~408행, `src/gui/encode/encode_pending_list.py` 47~84, 196~204행, `src/gui/encode/encode_progress_card.py` 439~457행, `src/gui/encode/encode_progress_window.py` 319~343, 794~809행).

### 1.3 `docs/policy/app-data-and-ux.md` 반영 대상

- **통합 데이터 정리 대화상자와 비동기 미리보기**:
  - `DataCleanupDialog`는 범주와 6종 프리셋 순서/구성을 `data_cleanup_service`에서 그대로 따르며, 작업 폴더가 없으면 현재 폴더 범위 라디오를 비활성화하고 전체 범위로 고정한다(`src/gui/dialogs/data_cleanup_dialog.py` 130~132, 269, 280, 345~347, 528~539행).
  - 화면/설정 미리보기는 화면 스레드에서 즉시 채우고, 저장 데이터 미리보기는 `PreviewLoader` 백그라운드 `QThread`에서 읽어 세대 번호(`_generation`)로 최신 결과만 반영한다. 읽는 동안 실행 버튼을 잠그고(`_loading`), 창을 닫으면(`done`) 스레드를 기다리지 않고 결과만 버리며 모듈 `_LIVE_THREADS`로 실행 중 스레드 수거를 막는다. 저장소 조회 오류(`ValueError`, `OSError`, `sqlite3.Error`) 시 0건으로 표시하고 잠금을 해제한다(`src/gui/dialogs/data_cleanup_dialog.py` 561~599, 661행, `src/gui/dialogs/data_cleanup_preview_loader.py` 26~42, 60~102행).
  - 되돌릴 수 없는 설정 범주(`IRREVERSIBLE_CATEGORY`)를 고르면 경고 상자와 위험 버튼 스타일(`DangerButton`)을 표시한다. 실행 전 확인 창(기본 No)은 설정 범주에 더해 `encode_output_history`, `manual_targets`, `scale_algorithms` 선택 시 띄운다. 원본 영상과 결과 파일은 삭제하지 않고 `.part`만 휴지통 이동(휴지통 없는 드라이브는 남김)하는 안전 안내를 상시 표시한다(`src/gui/dialogs/data_cleanup_dialog.py` 102~123, 193~214, 654~711행).
- **작업 기록 창(로그, FFmpeg 명령 기록, CSV 내보내기)**:
  - `LogDialog`는 비모달 3탭 창(로그, FFmpeg 명령 기록, 내보내기)이다. `LogPanel`은 앞부분이 같으면 새 줄만 덧붙이고 보관 상한 회전 시 첫 줄만 제거해 전체 재작성을 피하며, "로그 비우기"는 화면 로그만 비우고 파일은 유지한다(`src/gui/dialogs/log_dialog.py` 31, 56~152, 154~216행).
  - `CommandHistoryPanel`은 코어 링 버퍼(`COMMAND_HISTORY_LIMIT`)를 `weakref` 리스너로 구독해 200ms(`REFRESH_INTERVAL_MS`) 타이머로 묶어 갱신하고, `(seq, exit_code, elapsed_sec)` 시그니처가 같으면 표 재구성을 건너뛴다. 영상 열은 `source_path`를 우선하고 없으면 첫 영상 입력 경로(`is_video_file`)의 파일명만 표시하며 전체 경로는 툴팁에 둔다(`src/gui/dialogs/command_history_panel.py` 65, 69~119, 178~197, 242~303행).
  - `ExportPanel`과 `exporters.py`는 미리보기(표/CSV 원문 탭, `CSV_PREVIEW_ROW_LIMIT`행 제한, `CSV_PREVIEW_REFRESH_DEBOUNCE_MS` 디바운스)와 파일 저장에 같은 `snapshot_table_rows` 경로를 쓴다. `VideoSortFilterProxyModel`일 때 GUI 스레드에서 표시 순서 평가 객체, 설정 참조, 모델 상태 셀(화질 분석 3열, 인코딩 상태, 예정 FFmpeg 인자)만 복사하고, 실제 문자열 생성과 UTF-8 BOM(`utf-8-sig`) 파일 쓰기는 데몬 스레드에서 수행한다. 분석 중, 저장 중, 0행일 때는 내보내기를 막는다(`src/gui/dialogs/export_panel.py` 38, 123~227행, `src/gui/dialogs/exporters.py` 20~128행).

## 2. 닫힌 계획 흔적

| 파일 | 줄 | 남아 있는 흔적 |
|---|---|---|
| `src/gui/dialogs/exception_rules_dialog.py` | 48 | `팝오버 폭은 프로토타입 v11의 520px를 그대로 씀` |
| `src/gui/encode/encode_progress_card.py` | 92 | `docs/plans/done/direct-encoding/HISTORY.md 11.1절 풀이를 재사용한 항목별 기본 툴팁` |
| `src/gui/encode/encode_progress_card.py` | 118 | `품질값 정밀 결정(결정 18) 단계와 결과 안내` |
| `src/gui/encode/encode_progress_card.py` | 127 | `축소 후보 비교(6a-3) 결과 안내` |
| `src/gui/encode/encode_progress_window.py` | 5 | `중지 확인 문구는 계획서 승인 문구를 그대로 쓴다` |

## 3. 후속 결함 후보 (`TODO.md`용)

| 파일 | 줄 | 현상과 확인 근거 |
|---|---|---|
| `src/gui/dialogs/exception_rules_dialog.py` | 508~529, 602~609, 731~774 | `set_busy(True)`가 입력 칸, 도우미 칩, 추가/일괄/지우기/되돌리기 버튼은 잠그지만 기존 `RuleRow` 위젯과 `_on_row_toggled`, `_on_row_delete`, `_on_row_edit_requested`에는 `self._busy` 차단이나 비활성화가 없어 작업 중에도 개별 규칙 토글, 인라인 편집, 삭제가 가능함 |
| `src/gui/dialogs/data_cleanup_dialog.py` | 3, 146~172, 245 | 모듈과 클래스 독스트링이 `"4범주 20개 항목"`으로 남아 있으나 실제 `ITEM_TOOLTIPS`에는 22개 항목(`scale_algorithms`, `crop_review_acks` 포함)이 정의되어 있음 |

## 4. 선정 이유 미확인 수치와 정책 후보 (`reason-review.md`용)

| 영역 | 현행 값과 정책 | 근거 |
|---|---|---|
| 데이터 정리 실행 전 재확인 범위 | 설정 범주(`IRREVERSIBLE_CATEGORY`) 외 `encode_output_history`, `manual_targets`, `scale_algorithms` 3개만 재확인하고 `crop_exclusions`, `manual_active_frames`, `vr_overrides`는 재확인 대상에 없는 기준 | `src/gui/dialogs/data_cleanup_dialog.py` 119~123, 198~200행 |
| 예외 규칙 되돌리기 상한 | 스냅샷 되돌리기 상한 40건(`RULE_HISTORY_LIMIT`) | `src/gui/dialogs/exception_rules_support.py` 19행 |
| 명령 기록 표 갱신 주기 | 변경 알림 묶음 타이머 200ms(`REFRESH_INTERVAL_MS`) | `src/gui/dialogs/command_history_panel.py` 65행 |
| 인코딩 진행 창 갱신과 변환 트리 기본 펼침 | 진행 창 갱신 주기 1000ms(`REFRESH_INTERVAL_MS`), 영상 변환 항목 상위 2개만 기본 펼침(`TRANSFORM_AUTO_EXPAND_COUNT`) | `src/gui/encode/encode_progress_window.py` 100행, `src/gui/encode/encode_impact_tree.py` 64, 311~314행 |
| 순간 비트레이트 그래프 축과 히트 반경 | Y축 최소 눈금 1000kbps(`MIN_SCALE_KBPS`), 상단 여유 1.1배(`HEADROOM_RATIO`), 올림 단위 500kbps(`SCALE_STEP_KBPS`), 기준선 호버 허용 거리 3.0px(`LINE_HIT_PX`) | `src/gui/encode/bitrate_graph.py` 27~29, 37행 |
| 진행 카드 표시 상수 | 진행 막대 분해능 1000(`PROGRESS_STEPS`), 탭 이름 20자(`TAB_NAME_MAX_CHARS`), 카드 제목 28자(`CARD_TITLE_MAX_CHARS`) | `src/gui/encode/encode_progress_card.py` 59, 75~76행 |
